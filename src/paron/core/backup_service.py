"""Yedekleme orkestrasyonu, kuru çalıştırma ve %100 hash doğrulamalı güvenli boşaltma."""

from __future__ import annotations

import os
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Literal

from paron.core.db import Database
from paron.core.dedup import compute_dhash
from paron.core.ledger import BackupLedger, LedgerEntry, compute_file_sha256
from paron.core.models import DeviceRecord, ProfileSettings
from paron.core.organizer import (
    detect_extension_from_magic,
    extract_capture_datetime,
    infer_category,
    matches_profile_filters,
    resolve_destination_path,
)
from paron.core.profiles import ProfileService
from paron.engines.base import RemoteFileEntry, TransferEngine

PlannedAction = Literal["copy", "skip_known", "offload_only"]
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif"})


@dataclass(frozen=True, slots=True)
class BackupProgress:
    """Canlı yedekleme ilerleme bildirimi modeli."""

    run_id: str
    phase: str
    current_file: str = ""
    processed: int = 0
    total: int = 0
    copied_count: int = 0
    skipped_count: int = 0
    offloaded_count: int = 0
    error_count: int = 0
    bytes_copied: int = 0
    dry_run: bool = False

    @property
    def fraction(self) -> float:
        """0.0 ile 1.0 arasında ilerleme oranını döner."""
        return min(1.0, max(0.0, self.processed / self.total)) if self.total > 0 else 0.0


@dataclass(frozen=True, slots=True)
class BackupSummary:
    """Tamamlanan, iptal edilen veya hatalı biten yedekleme koşusu özeti."""

    run_id: str
    device_id: str
    status: str
    dry_run: bool
    transport: str
    scanned_count: int = 0
    copied_count: int = 0
    skipped_count: int = 0
    offloaded_count: int = 0
    error_count: int = 0
    bytes_copied: int = 0
    errors: tuple[str, ...] = ()
    planned_actions: tuple[tuple[str, PlannedAction], ...] = ()


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _entry_remote_path(entry: RemoteFileEntry) -> str:
    remote = getattr(entry, "remote_path", None)
    return remote if isinstance(remote, str) and remote else str(entry.path)


def _parse_iso_or_extract(captured_iso: str | None, remote_path: str, mtime: float | None) -> datetime:
    if captured_iso:
        try:
            return _ensure_utc(datetime.fromisoformat(captured_iso))
        except ValueError:
            pass
    return extract_capture_datetime(None, remote_path, mtime)


def _is_age_eligible(captured_at: datetime, reference_now: datetime, keep_recent_days: int) -> bool:
    return (reference_now - _ensure_utc(captured_at)).days >= keep_recent_days


def _verify_local_archive_file(entry: LedgerEntry) -> bool:
    local_file = Path(entry.local_path)
    if not local_file.is_file():
        return False
    try:
        return local_file.stat().st_size == entry.file_size and compute_file_sha256(local_file) == entry.content_hash
    except OSError:
        return False


def _is_missing_local_archive(entry: LedgerEntry | None) -> bool:
    return entry is not None and bool(entry.local_path) and not Path(entry.local_path).is_file()


class BackupService:
    """Cihaz profilleri ve hash defteri üzerinden yedekleme ve güvenli boşaltmayı yürütür."""

    def __init__(self, db: Database, profile_service: ProfileService, ledger: BackupLedger) -> None:
        self._db = db
        self._profile_service = profile_service
        self._ledger = ledger
        self._active_lock = threading.Lock()
        self._active_devices: set[str] = set()

    def is_device_running(self, device_id: str) -> bool:
        """Belirtilen cihaz için aktif bir yedekleme koşusu olup olmadığını döner."""
        with self._active_lock:
            return device_id in self._active_devices

    def run_backup(
        self,
        device: DeviceRecord,
        engine: TransferEngine,
        *,
        dry_run: bool = False,
        trigger: str = "manual",
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[BackupProgress], None] | None = None,
        now: datetime | None = None,
    ) -> BackupSummary:
        """Cihaz için tam veya kuru (dry-run) yedekleme koşusu yürütür."""
        clean_trigger = (trigger or "manual").strip() or "manual"
        reference_now = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        transport = (getattr(engine, "name", "custom") or "custom").strip() or "custom"
        with self._active_lock:
            if device.id in self._active_devices:
                return BackupSummary(
                    run_id="", device_id=device.id, status="failed", dry_run=dry_run,
                    transport=transport, error_count=1,
                    errors=("Bu cihaz için zaten aktif bir yedekleme çalışıyor.",),
                )
            self._active_devices.add(device.id)
        try:
            profile = self._profile_service.get_effective_profile(device.id).settings
            run = self._ledger.create_run(device.id, transport=transport, dry_run=dry_run)

            def emit(phase: str, current_file: str = "", processed: int = 0, total: int = 0,
                     copied: int = 0, skipped: int = 0, offloaded: int = 0,
                     errors: int = 0, bytes_copied: int = 0) -> None:
                if on_progress is not None:
                    on_progress(BackupProgress(
                        run_id=run.id, phase=phase, current_file=current_file, processed=processed,
                        total=total, copied_count=copied, skipped_count=skipped,
                        offloaded_count=offloaded, error_count=errors, bytes_copied=bytes_copied,
                        dry_run=dry_run,
                    ))

            emit("scanning")
            try:
                raw_entries = engine.list_files(list(profile.source_folders))
            except Exception as exc:
                err_msg = f"Tarama hatası: {exc}"
                self._ledger.finish_run(run.id, "failed", 0, 0, 0, 0, 1, 0, {"errors": [err_msg], "trigger": clean_trigger})
                emit("failed", errors=1)
                return BackupSummary(run_id=run.id, device_id=device.id, status="failed", dry_run=dry_run, transport=transport, error_count=1, errors=(err_msg,))

            filtered: list[RemoteFileEntry] = []
            seen_paths: set[str] = set()
            for item in raw_entries:
                if item.is_dir:
                    continue
                rpath = _entry_remote_path(item).lstrip("/")
                if rpath and rpath not in seen_paths:
                    seen_paths.add(rpath)
                    if matches_profile_filters(rpath, profile):
                        filtered.append(item)

            if dry_run:
                return self._execute_dry_run(run.id, device, transport, profile, filtered, reference_now, cancel_event, emit, clean_trigger)
            return self._execute_live_run(run.id, device, engine, transport, profile, filtered, reference_now, cancel_event, emit, clean_trigger)
        finally:
            with self._active_lock:
                self._active_devices.discard(device.id)

    def _execute_dry_run(
        self, run_id: str, device: DeviceRecord, transport: str, profile: ProfileSettings,
        entries: list[RemoteFileEntry], reference_now: datetime,
        cancel_event: threading.Event | None, emit: Callable[..., None], trigger: str = "manual",
    ) -> BackupSummary:
        total = len(entries)
        copied = skipped = offloaded = bytes_copied = 0
        planned: list[tuple[str, PlannedAction]] = []
        status = "completed"

        for idx, item in enumerate(entries, start=1):
            if cancel_event is not None and cancel_event.is_set():
                status = "cancelled"
                break
            rpath = _entry_remote_path(item).lstrip("/")
            existing = self._ledger.find_by_remote(device.id, rpath, file_size=item.size)
            if existing is not None and not _is_missing_local_archive(existing):
                skipped += 1
                captured = _parse_iso_or_extract(existing.captured_at, rpath, item.mtime)
                can_offload = (
                    profile.offload_after_backup and not existing.offloaded
                    and _is_age_eligible(captured, reference_now, profile.offload_keep_recent_days)
                    and _verify_local_archive_file(existing)
                )
                offloaded += int(can_offload)
                planned.append((rpath, "offload_only" if can_offload else "skip_known"))
            else:
                copied += 1
                bytes_copied += max(0, int(item.size))
                planned.append((rpath, "copy"))
                if profile.offload_after_backup:
                    captured = extract_capture_datetime(None, rpath, item.mtime)
                    if _is_age_eligible(captured, reference_now, profile.offload_keep_recent_days):
                        offloaded += 1
            emit("planning", rpath, idx, total, copied, skipped, offloaded, 0, bytes_copied)

        self._ledger.finish_run(run_id, status, total, copied, skipped, offloaded, 0, bytes_copied, {"dry_run": True, "trigger": trigger})
        emit(status, processed=len(planned), total=total, copied=copied, skipped=skipped, offloaded=offloaded, bytes_copied=bytes_copied)
        return BackupSummary(
            run_id=run_id, device_id=device.id, status=status, dry_run=True, transport=transport,
            scanned_count=total, copied_count=copied, skipped_count=skipped,
            offloaded_count=offloaded, bytes_copied=bytes_copied, planned_actions=tuple(planned),
        )

    def _execute_live_run(
        self, run_id: str, device: DeviceRecord, engine: TransferEngine, transport: str,
        profile: ProfileSettings, entries: list[RemoteFileEntry], reference_now: datetime,
        cancel_event: threading.Event | None, emit: Callable[..., None], trigger: str = "manual",
    ) -> BackupSummary:
        total = len(entries)
        copied = skipped = offloaded = error_count = bytes_copied = 0
        errors: list[str] = []
        status = "completed"
        backup_root = Path(profile.backup_root).expanduser().resolve()

        for idx, item in enumerate(entries, start=1):
            if cancel_event is not None and cancel_event.is_set():
                status = "cancelled"
                break
            rpath = _entry_remote_path(item).lstrip("/")
            emit("transferring", rpath, idx - 1, total, copied, skipped, offloaded, error_count, bytes_copied)
            try:
                c_inc, s_inc, o_inc, b_inc, was_cancelled = self._process_single_file(
                    device, engine, profile, backup_root, item, rpath, reference_now, cancel_event
                )
                copied, skipped, offloaded, bytes_copied = copied + c_inc, skipped + s_inc, offloaded + o_inc, bytes_copied + b_inc
                if was_cancelled:
                    status = "cancelled"
                    break
            except Exception as exc:
                error_count += 1
                errors.append(f"{rpath}: {exc}")
            emit("transferring", rpath, idx, total, copied, skipped, offloaded, error_count, bytes_copied)

        self._ledger.finish_run(
            run_id, status, total, copied, skipped, offloaded, error_count, bytes_copied,
            {"errors": errors, "trigger": trigger} if errors else {"trigger": trigger},
        )
        processed = total if status == "completed" else copied + skipped + error_count
        emit(status, processed=processed, total=total, copied=copied, skipped=skipped, offloaded=offloaded, errors=error_count, bytes_copied=bytes_copied)
        return BackupSummary(
            run_id=run_id, device_id=device.id, status=status, dry_run=False, transport=transport,
            scanned_count=total, copied_count=copied, skipped_count=skipped, offloaded_count=offloaded,
            error_count=error_count, bytes_copied=bytes_copied, errors=tuple(errors),
        )

    def _process_single_file(
        self, device: DeviceRecord, engine: TransferEngine, profile: ProfileSettings,
        backup_root: Path, item: RemoteFileEntry, rpath: str, reference_now: datetime,
        cancel_event: threading.Event | None,
    ) -> tuple[int, int, int, int, bool]:
        existing = self._ledger.find_by_remote(device.id, rpath, file_size=item.size)
        is_repair = _is_missing_local_archive(existing)
        if existing is not None and not is_repair:
            offloaded = 0
            if profile.offload_after_backup and not existing.offloaded:
                captured = _parse_iso_or_extract(existing.captured_at, rpath, item.mtime)
                if self._try_verified_offload(engine, existing, captured, profile, reference_now):
                    offloaded = 1
            return (0, 1, offloaded, 0, False)

        backup_root.mkdir(parents=True, exist_ok=True)
        tmp_path = backup_root / f".{uuid.uuid4().hex}.paron.tmp"
        try:
            engine.pull_file(rpath, tmp_path)
            if not tmp_path.is_file():
                raise FileNotFoundError(f"Geçici aktarım dosyası oluşmadı: {tmp_path}")
            if cancel_event is not None and cancel_event.is_set():
                return (0, 0, 0, 0, True)

            dest_rpath = rpath
            if not PurePosixPath(rpath.replace("\\", "/")).suffix:
                inferred_ext = detect_extension_from_magic(tmp_path)
                if inferred_ext:
                    dest_rpath = f"{rpath}{inferred_ext}"

            digest = compute_file_sha256(tmp_path)
            actual_size = tmp_path.stat().st_size
            captured_at = extract_capture_datetime(tmp_path, rpath, item.mtime)
            category = infer_category(dest_rpath)

            if profile.dedup_mode == "skip_exact":
                dup = self._ledger.find_by_hash(digest)
                if dup is not None and (not dup.local_path or Path(dup.local_path).is_file()):
                    saved = self._ledger.record_backup(device.id, digest, actual_size, rpath, dup.local_path, category, captured_at)
                    self._maybe_record_phash(saved, profile)
                    off = 0 if is_repair else int(self._try_verified_offload(engine, saved, captured_at, profile, reference_now))
                    return (0, 1, off, 0, False)

            dest_path = resolve_destination_path(profile, device.display_name, dest_rpath, captured_at)
            dest_path.parent.mkdir(parents=True, exist_ok=True)

            linked = False
            if profile.dedup_mode == "hardlink":
                dup = self._ledger.find_by_hash(digest)
                if dup is not None and Path(dup.local_path).is_file():
                    try:
                        os.link(dup.local_path, dest_path)
                        linked = True
                    except OSError:
                        linked = False

            if not linked:
                os.replace(tmp_path, dest_path)

            saved = self._ledger.record_backup(device.id, digest, actual_size, rpath, str(dest_path), category, captured_at)
            self._maybe_record_phash(saved, profile)
            off = 0 if is_repair else int(self._try_verified_offload(engine, saved, captured_at, profile, reference_now))
            return (1, 0, off, actual_size, False)
        finally:
            tmp_path.unlink(missing_ok=True)

    def _maybe_record_phash(self, saved: LedgerEntry, profile: ProfileSettings) -> None:
        if not profile.near_duplicate_check or saved.phash or not saved.local_path:
            return
        local_file = Path(saved.local_path)
        if local_file.suffix.lower() not in _IMAGE_EXTS or not local_file.is_file():
            return
        phash = compute_dhash(local_file)
        if phash is not None:
            self._ledger.update_phash(saved.id, phash)

    def _try_verified_offload(
        self, engine: TransferEngine, entry: LedgerEntry, captured_at: datetime,
        profile: ProfileSettings, reference_now: datetime,
    ) -> bool:
        if not profile.offload_after_backup:
            return False
        if not _is_age_eligible(captured_at, reference_now, profile.offload_keep_recent_days):
            return False
        if not _verify_local_archive_file(entry):
            return False
        if engine.remove_file(entry.remote_path) is False:
            return False
        self._ledger.mark_offloaded(entry.id)
        return True


__all__ = ["BackupProgress", "BackupService", "BackupSummary", "PlannedAction"]
