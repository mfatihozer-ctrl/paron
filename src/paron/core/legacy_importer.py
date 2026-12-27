"""Eski karmaşık klasörleri tekilleştirerek Paron arşivine içe aktarma servisi."""

from __future__ import annotations

import os
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from paron.core.db import Database
from paron.core.ledger import BackupLedger, compute_file_sha256
from paron.core.models import DetectedDevice, DeviceIdentity, DeviceRecord, ProfileSettings
from paron.core.organizer import (
    extract_capture_datetime,
    infer_category,
    matches_profile_filters,
    resolve_destination_path,
)
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry

_LEGACY_IDENTITY_KIND = "legacy_archive"
_LEGACY_IDENTITY_VALUE = "local-legacy-archive"
_DEFAULT_LEGACY_DEVICE_NAME = "Eski Arşiv (İçe Aktarılan)"


@dataclass(frozen=True, slots=True)
class LegacyImportProgress:
    """Eski klasör içe aktarma işlemi sırasında canlı ilerleme bildirimi."""

    scanned: int
    total: int
    imported: int
    duplicates_skipped: int
    errors: int
    current_file: str = ""


@dataclass(frozen=True, slots=True)
class LegacyImportSummary:
    """Tamamlanan veya iptal edilen eski arşiv içe aktarma koşusu özeti."""

    source_dir: str
    target_device_id: str
    dry_run: bool
    move_files: bool
    status: str
    scanned_count: int
    imported_count: int
    duplicates_skipped: int
    error_count: int
    bytes_imported: int
    bytes_saved: int


def _is_same_or_child(path: Path, parent: Path) -> bool:
    return path == parent or path.is_relative_to(parent)


def _safe_compute_dhash(image_path: Path) -> str | None:
    try:
        from paron.core.dedup import compute_dhash
    except ImportError:
        return None
    try:
        return compute_dhash(image_path)
    except Exception:
        return None


def _collect_candidate_files(
    source_root: Path,
    backup_root: Path,
    profile: ProfileSettings,
) -> list[tuple[Path, str]]:
    if _is_same_or_child(source_root, backup_root):
        return []

    candidates: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(source_root, followlinks=False):
        current_dir = Path(dirpath).resolve()
        if _is_same_or_child(current_dir, backup_root):
            dirnames[:] = []
            continue

        dirnames[:] = sorted(
            name
            for name in dirnames
            if not (current_dir / name).is_symlink()
            and not _is_same_or_child((current_dir / name).resolve(), backup_root)
        )

        for filename in sorted(filenames):
            if filename.endswith(".paron.tmp"):
                continue
            file_path = current_dir / filename
            if file_path.is_symlink() or not file_path.is_file():
                continue
            rel_path = file_path.relative_to(source_root).as_posix()
            if matches_profile_filters(rel_path, profile):
                candidates.append((file_path, rel_path))

    return candidates


def _copy_atomic(src_file: Path, dest_path: Path) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.parent / f".{uuid.uuid4().hex}.paron.tmp"
    try:
        shutil.copy2(src_file, tmp_path)
        os.replace(tmp_path, dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)


class LegacyImporter:
    """Eski disk klasörlerini SHA-256 tekilleştirme ve EXIF sınıflandırmayla arşive aktarır."""

    def __init__(
        self,
        db: Database,
        profile_service: ProfileService,
        ledger: BackupLedger,
        registry: DeviceRegistry,
    ) -> None:
        self._db = db
        self._profile_service = profile_service
        self._ledger = ledger
        self._registry = registry

    def ensure_legacy_device(self, name: str = _DEFAULT_LEGACY_DEVICE_NAME) -> DeviceRecord:
        """İçe aktarılan eski arşivler için tekil sanal cihaz kaydını döner veya oluşturur."""
        identity = DeviceIdentity(kind=_LEGACY_IDENTITY_KIND, value=_LEGACY_IDENTITY_VALUE)
        existing = self._registry.find_by_identities([identity])
        if existing is not None:
            return existing

        clean_name = name.strip() or _DEFAULT_LEGACY_DEVICE_NAME
        detected = DetectedDevice(
            identities=(identity,),
            suggested_name=clean_name,
            manufacturer="Paron",
            model="LegacyArchive",
            channels=frozenset(),
        )
        return self._registry.pair_device(detected, display_name=clean_name)

    def import_folder(
        self,
        source_dir: Path,
        target_device: DeviceRecord,
        *,
        dry_run: bool = False,
        move_files: bool = False,
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[LegacyImportProgress], None] | None = None,
    ) -> LegacyImportSummary:
        """Kaynak klasörü tarar, kopyaları atlar ve yeni dosyaları Paron arşivine aktarır."""
        source_path = Path(source_dir).expanduser()
        if not source_path.exists() or not source_path.is_dir():
            raise ValueError(f"Kaynak klasör bulunamadı veya dizin değil: '{source_dir}'")

        source_resolved = source_path.resolve()
        profile = self._profile_service.get_effective_profile(target_device.id).settings
        backup_root = Path(profile.backup_root).expanduser().resolve()
        candidates = _collect_candidate_files(source_resolved, backup_root, profile)

        total = len(candidates)
        scanned = imported = duplicates_skipped = errors = 0
        bytes_imported = bytes_saved = 0
        seen_hashes: set[str] = set()
        status = "completed"

        for src_file, rel_path in candidates:
            if cancel_event is not None and cancel_event.is_set():
                status = "cancelled"
                break

            scanned += 1
            try:
                inc_imp, inc_dup, b_imp, b_sav = self._process_candidate(
                    src_file=src_file,
                    rel_path=rel_path,
                    target_device=target_device,
                    profile=profile,
                    dry_run=dry_run,
                    move_files=move_files,
                    seen_hashes=seen_hashes,
                )
                imported += inc_imp
                duplicates_skipped += inc_dup
                bytes_imported += b_imp
                bytes_saved += b_sav
            except Exception:
                errors += 1

            if on_progress is not None:
                on_progress(
                    LegacyImportProgress(
                        scanned=scanned,
                        total=total,
                        imported=imported,
                        duplicates_skipped=duplicates_skipped,
                        errors=errors,
                        current_file=rel_path,
                    )
                )

        if total == 0 and on_progress is not None:
            on_progress(
                LegacyImportProgress(
                    scanned=0,
                    total=0,
                    imported=0,
                    duplicates_skipped=0,
                    errors=0,
                    current_file="",
                )
            )

        return LegacyImportSummary(
            source_dir=str(source_resolved),
            target_device_id=target_device.id,
            dry_run=dry_run,
            move_files=move_files,
            status=status,
            scanned_count=scanned,
            imported_count=imported,
            duplicates_skipped=duplicates_skipped,
            error_count=errors,
            bytes_imported=bytes_imported,
            bytes_saved=bytes_saved,
        )

    def _process_candidate(
        self,
        *,
        src_file: Path,
        rel_path: str,
        target_device: DeviceRecord,
        profile: ProfileSettings,
        dry_run: bool,
        move_files: bool,
        seen_hashes: set[str],
    ) -> tuple[int, int, int, int]:
        src_stat = src_file.stat()
        file_size = int(src_stat.st_size)
        digest = compute_file_sha256(src_file)

        if digest in seen_hashes or self._ledger.find_by_hash(digest) is not None:
            seen_hashes.add(digest)
            return (0, 1, 0, file_size)

        if dry_run:
            seen_hashes.add(digest)
            return (1, 0, file_size, 0)

        captured_at = extract_capture_datetime(
            src_file,
            rel_path,
            fallback_mtime=src_stat.st_mtime,
        )
        category = infer_category(rel_path)
        dest_path = resolve_destination_path(
            profile,
            target_device.display_name,
            rel_path,
            captured_at,
        )
        _copy_atomic(src_file, dest_path)

        if move_files:
            dest_digest = compute_file_sha256(dest_path)
            if dest_digest != digest:
                dest_path.unlink(missing_ok=True)
                raise RuntimeError(
                    f"Taşıma doğrulama hatası (SHA-256 uyuşmazlığı): '{src_file}'"
                )

        dest_size = int(dest_path.stat().st_size)
        phash = _safe_compute_dhash(dest_path)
        self._ledger.record_backup(
            target_device.id,
            digest,
            dest_size,
            rel_path,
            str(dest_path),
            category,
            captured_at,
            phash=phash,
        )
        if move_files:
            os.unlink(src_file)

        seen_hashes.add(digest)
        return (1, 0, dest_size, 0)


__all__ = [
    "LegacyImportProgress",
    "LegacyImportSummary",
    "LegacyImporter",
]
