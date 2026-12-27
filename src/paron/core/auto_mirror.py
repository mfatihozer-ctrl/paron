"""Çoklu hedefli, hardlink destekli ve kalıcı Otomatik Aynalama çekirdek servisi."""

from __future__ import annotations

import json, logging, os, threading, time, uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from paron.core.archive_browser import _collect_mirror_files, _copy_atomic_with_mtime
from paron.core.db import Database, utc_now_iso
from paron.core.profiles import ProfileService
from paron.i18n import _

logger = logging.getLogger(__name__)
SETTINGS_KEY = "auto_mirror_config"


@dataclass(frozen=True, slots=True)
class MirrorTarget:
    """Kalıcı otomatik aynalama hedefi yapılandırması ve son durum bilgisi."""
    id: str
    path: str
    enabled: bool = True
    use_hardlinks: bool = True
    delete_removed: bool = False
    last_sync_at: str | None = None
    last_status: str = ""
    last_summary: str = ""


@dataclass(frozen=True, slots=True)
class MirrorConfig:
    """Otomatik aynalama zamanlama ve hedef listesi yapılandırması."""
    interval_minutes: int = 0
    sync_on_backup: bool = True
    targets: tuple[MirrorTarget, ...] = ()


@dataclass(frozen=True, slots=True)
class MirrorSyncOutcome:
    """Tek bir hedef için aynalama koşusunun sonucu."""
    target_id: str
    target_path: str
    status: str
    copied: int
    hardlinked: int
    skipped: int
    deleted: int
    errors: int
    bytes_copied: int


def _resolve_path(path: Path | str) -> Path:
    raw = Path(path).expanduser()
    try: return raw.resolve(strict=False)
    except OSError: return Path(os.path.abspath(str(raw)))


def _link_atomic(src_file: Path, dest_file: Path) -> None:
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = dest_file.parent / f".{uuid.uuid4().hex}.paron.tmp"
    try:
        os.link(src_file, tmp_link)
        os.replace(tmp_link, dest_file)
    finally:
        tmp_link.unlink(missing_ok=True)


def _is_same_file(src_file: Path, dest_file: Path, src_stat: os.stat_result) -> bool:
    if dest_file.is_symlink() or not dest_file.is_file():
        return False
    try:
        if os.path.samefile(src_file, dest_file):
            return True
    except OSError:
        pass
    try:
        dst_stat = dest_file.stat()
    except OSError:
        return False
    return dst_stat.st_size == src_stat.st_size and int(dst_stat.st_mtime) == int(src_stat.st_mtime)


def _remove_extras(
    dst_resolved: Path, src_resolved: Path, expected_rel: set[Path], cancel_event: threading.Event | None,
) -> tuple[int, int, bool]:
    deleted = errors = 0
    for dirpath, _dirnames, filenames in os.walk(dst_resolved, topdown=False, followlinks=False):
        if cancel_event is not None and cancel_event.is_set():
            return deleted, errors, True
        current_dir = Path(dirpath)
        for filename in sorted(filenames):
            if cancel_event is not None and cancel_event.is_set():
                return deleted, errors, True
            if filename.endswith(".paron.tmp"):
                continue
            candidate = current_dir / filename
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if candidate.relative_to(dst_resolved) in expected_rel or _resolve_path(candidate).is_relative_to(src_resolved):
                continue
            try: candidate.unlink(); deleted += 1
            except OSError: errors += 1
        if current_dir != dst_resolved and not current_dir.is_symlink():
            try:
                if not any(current_dir.iterdir()): current_dir.rmdir()
            except OSError:
                pass
    return deleted, errors, False


def _outcome(target: MirrorTarget, path: str, status: str, errors: int = 0) -> MirrorSyncOutcome:
    return MirrorSyncOutcome(target.id, path, status, 0, 0, 0, 0, errors, 0)


def sync_target(
    source_root: Path, target: MirrorTarget, *, cancel_event: threading.Event | None = None,
) -> MirrorSyncOutcome:
    """Kaynak arşiv kökünü tek bir ayna hedefine hardlink veya atomik kopyayla eşitler."""
    raw_target = (target.path or "").strip()
    if not raw_target:
        return _outcome(target, target.path, "error", 1)
    src, dst = Path(source_root).expanduser(), Path(raw_target).expanduser()
    if not src.exists() or not src.is_dir():
        return _outcome(target, str(dst), "error", 1)
    try:
        if not dst.exists(): return _outcome(target, str(dst), "unavailable")
        if not dst.is_dir(): return _outcome(target, str(dst), "error", 1)
    except OSError:
        return _outcome(target, str(dst), "unavailable")

    src_resolved, dst_resolved = _resolve_path(src), _resolve_path(dst)
    if dst_resolved == src_resolved or dst_resolved.is_relative_to(src_resolved):
        return _outcome(target, str(dst), "error", 1)

    copied = hardlinked = skipped = deleted = errors = bytes_copied = 0
    cancelled = False
    expected_rel: set[Path] = set()
    for src_file, rel_path in _collect_mirror_files(src_resolved):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True; break
        expected_rel.add(rel_path)
        dest_file = dst_resolved / rel_path
        try:
            src_stat = src_file.stat()
            if _is_same_file(src_file, dest_file, src_stat):
                skipped += 1; continue
            if target.use_hardlinks:
                try: _link_atomic(src_file, dest_file); hardlinked += 1; continue
                except OSError: pass
            _copy_atomic_with_mtime(src_file, dest_file, src_stat)
            copied += 1; bytes_copied += int(src_stat.st_size)
        except Exception:
            errors += 1

    status = "cancelled" if cancelled else ("error" if errors > 0 else "ok")
    if target.delete_removed and status == "ok":
        deleted, del_errors, del_cancelled = _remove_extras(dst_resolved, src_resolved, expected_rel, cancel_event)
        errors += del_errors
        if del_cancelled: status = "cancelled"
        elif del_errors > 0: status = "error"
    return MirrorSyncOutcome(target.id, str(dst), status, copied, hardlinked, skipped, deleted, errors, bytes_copied)


def _format_outcome_summary(o: MirrorSyncOutcome) -> str:
    if o.status == "unavailable": return _("Hedef klasör erişilemiyor")
    if o.status == "cancelled": return _("İptal edildi")
    if o.status == "error":
        if not (o.copied or o.hardlinked or o.skipped or o.deleted): return _("Aynalama hatası")
        return _("{err} hata • {copied} kopya, {link} bağ").format(err=o.errors, copied=o.copied, link=o.hardlinked)
    if not (o.copied or o.hardlinked or o.deleted): return _("Güncel ({skip} dosya)").format(skip=o.skipped)
    parts = [(f"{val} " + lbl) for val, lbl in ((o.copied, _("kopya")), (o.hardlinked, _("bağ")), (o.deleted, _("silindi")), (o.skipped, _("atlandı"))) if val]
    return ", ".join(parts)


def _format_batch_event(outcomes: list[MirrorSyncOutcome]) -> str:
    total, ok_cnt = len(outcomes), sum(1 for o in outcomes if o.status == "ok")
    unavail = sum(1 for o in outcomes if o.status == "unavailable")
    err_cnt = sum(1 for o in outcomes if o.status == "error")
    if any(o.status == "cancelled" for o in outcomes): return _("Aynalama iptal edildi.")
    if err_cnt: return _("Aynalama tamamlandı: {ok}/{total} başarılı, {err} hata.").format(ok=ok_cnt, total=total, err=err_cnt)
    if unavail and ok_cnt == 0: return _("Aynalama atlandı: {n} hedef erişilemiyor.").format(n=unavail)
    copied, linked, deleted = sum(o.copied for o in outcomes), sum(o.hardlinked for o in outcomes), sum(o.deleted for o in outcomes)
    if unavail: return _("Aynalama: {ok} güncel, {unavail} erişilemiyor ({copied} kopya, {link} bağ).").format(ok=ok_cnt, unavail=unavail, copied=copied, link=linked)
    if not (copied or linked or deleted): return _("Aynalama güncel ({n} hedef).").format(n=ok_cnt)
    return _("Aynalama tamamlandı: {copied} kopya, {link} hardlink, {deleted} silindi.").format(copied=copied, link=linked, deleted=deleted)


def _bool_field(item: dict[str, Any], key: str, default: bool) -> bool:
    val = item.get(key)
    return val if isinstance(val, bool) else default


def _parse_config(raw_json: str | None) -> MirrorConfig:
    if not raw_json: return MirrorConfig()
    try: data = json.loads(raw_json)
    except (TypeError, ValueError): return MirrorConfig()
    if not isinstance(data, dict): return MirrorConfig()
    raw_int = data.get("interval_minutes", 0)
    interval = raw_int if (not isinstance(raw_int, bool) and isinstance(raw_int, int) and raw_int >= 0) else 0
    targets: list[MirrorTarget] = []
    for item in data.get("targets", ()):
        if not isinstance(item, dict): continue
        tid, tpath = str(item.get("id", "")).strip(), str(item.get("path", "")).strip()
        if not tid or not tpath: continue
        last_sync = item.get("last_sync_at")
        targets.append(MirrorTarget(
            id=tid, path=tpath, enabled=_bool_field(item, "enabled", True),
            use_hardlinks=_bool_field(item, "use_hardlinks", True), delete_removed=_bool_field(item, "delete_removed", False),
            last_sync_at=str(last_sync) if last_sync else None, last_status=str(item.get("last_status", "")), last_summary=str(item.get("last_summary", "")),
        ))
    return MirrorConfig(interval_minutes=interval, sync_on_backup=_bool_field(data, "sync_on_backup", True), targets=tuple(targets))


def _serialize_config(cfg: MirrorConfig) -> str:
    return json.dumps({
        "interval_minutes": max(0, int(cfg.interval_minutes)),
        "sync_on_backup": bool(cfg.sync_on_backup),
        "targets": [
            {"id": t.id, "path": t.path, "enabled": bool(t.enabled), "use_hardlinks": bool(t.use_hardlinks),
             "delete_removed": bool(t.delete_removed), "last_sync_at": t.last_sync_at, "last_status": t.last_status, "last_summary": t.last_summary}
            for t in cfg.targets
        ],
    }, ensure_ascii=False)


class AutoMirrorCoordinator:
    """Kalıcı ayna hedeflerini yöneten ve arka plan aynalama koşularını koordine eden servis."""

    def __init__(
        self, db: Database, profiles: ProfileService,
        on_event: Callable[[str], None] | None = None, on_state_changed: Callable[[], None] | None = None,
    ) -> None:
        self._db, self._profiles = db, profiles
        self._on_event, self._on_state_changed = on_event, on_state_changed
        self._config_lock, self._state_lock = threading.Lock(), threading.Lock()
        self._cancel_event, self._wake_event = threading.Event(), threading.Event()
        self._running = self._stopped = False
        self._worker_thread: threading.Thread | None = None
        self._scheduler_thread: threading.Thread | None = None

    def _source_root(self) -> Path:
        return Path(self._profiles.get_default_profile().backup_root).expanduser()

    def _load_locked(self) -> MirrorConfig:
        with self._db.connection() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = ?;", (SETTINGS_KEY,)).fetchone()
        return _parse_config(str(row["value_json"]) if row is not None else None)

    def _save_locked(self, cfg: MirrorConfig) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at;",
                (SETTINGS_KEY, _serialize_config(cfg), utc_now_iso()),
            )

    def _emit(self, cb: Callable[..., None] | None, *args: Any) -> None:
        if cb is None: return
        try: cb(*args)
        except Exception: logger.exception("AutoMirror geri çağrısı hata verdi.")

    def is_running(self) -> bool:
        """Aktif bir arka plan aynalama koşusu olup olmadığını döner."""
        with self._state_lock: return self._running

    def load_config(self) -> MirrorConfig:
        """Kalıcı otomatik aynalama yapılandırmasını veritabanından okur."""
        with self._config_lock: return self._load_locked()

    def save_config(self, cfg: MirrorConfig) -> None:
        """Verilen otomatik aynalama yapılandırmasını veritabanına kaydeder."""
        with self._config_lock: self._save_locked(cfg)
        self._wake_event.set()
        self._emit(self._on_state_changed)

    def add_target(self, path: str, *, use_hardlinks: bool = True, delete_removed: bool = False) -> MirrorTarget:
        """Yeni bir ayna hedefi ekler; mükerrer veya kaynak içindeki yolları reddeder."""
        cleaned = (path or "").strip()
        if not cleaned: raise ValueError(_("Hedef klasör yolu boş olamaz."))
        abs_path = os.path.abspath(str(Path(cleaned).expanduser()))
        dst_res, src_res = _resolve_path(abs_path), _resolve_path(self._source_root())
        if dst_res == src_res or dst_res.is_relative_to(src_res):
            raise ValueError(_("Ayna hedefi kaynak arşiv klasörünün kendisi veya içinde olamaz."))
        with self._config_lock:
            cfg = self._load_locked()
            if any(_resolve_path(t.path) == dst_res for t in cfg.targets):
                raise ValueError(_("Bu hedef klasör zaten listede bulunuyor."))
            target = MirrorTarget(uuid.uuid4().hex[:12], abs_path, True, bool(use_hardlinks), bool(delete_removed))
            self._save_locked(replace(cfg, targets=(*cfg.targets, target)))
        self._emit(self._on_state_changed)
        return target

    def update_target(
        self, target_id: str, *, enabled: bool | None = None,
        use_hardlinks: bool | None = None, delete_removed: bool | None = None,
    ) -> MirrorTarget:
        """Kayıtlı bir ayna hedefinin bayraklarını günceller."""
        with self._config_lock:
            cfg, updated, items = self._load_locked(), None, []
            for t in cfg.targets:
                if t.id == target_id:
                    updated = replace(
                        t, enabled=t.enabled if enabled is None else bool(enabled),
                        use_hardlinks=t.use_hardlinks if use_hardlinks is None else bool(use_hardlinks),
                        delete_removed=t.delete_removed if delete_removed is None else bool(delete_removed),
                    )
                    items.append(updated)
                else:
                    items.append(t)
            if updated is None: raise KeyError(f"Ayna hedefi bulunamadı: '{target_id}'")
            self._save_locked(replace(cfg, targets=tuple(items)))
        self._emit(self._on_state_changed)
        return updated

    def remove_target(self, target_id: str) -> bool:
        """Verilen kimliğe sahip ayna hedefini yapılandırmadan kaldırır."""
        with self._config_lock:
            cfg = self._load_locked()
            remaining = tuple(t for t in cfg.targets if t.id != target_id)
            if len(remaining) == len(cfg.targets): return False
            self._save_locked(replace(cfg, targets=remaining))
        self._emit(self._on_state_changed)
        return True

    def set_schedule(self, *, interval_minutes: int | None = None, sync_on_backup: bool | None = None) -> MirrorConfig:
        """Periyodik zamanlama ve yedek sonrası otomatik aynalama ayarlarını günceller."""
        if interval_minutes is not None and (isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int) or interval_minutes < 0):
            raise ValueError(_("Aynalama periyodu 0 veya pozitif bir tam sayı olmalıdır."))
        with self._config_lock:
            cfg = self._load_locked()
            new_cfg = replace(
                cfg, interval_minutes=cfg.interval_minutes if interval_minutes is None else interval_minutes,
                sync_on_backup=cfg.sync_on_backup if sync_on_backup is None else bool(sync_on_backup),
            )
            self._save_locked(new_cfg)
        self._wake_event.set()
        self._emit(self._on_state_changed)
        return new_cfg

    def _run_targets(self, target_id: str | None, only_enabled: bool, *, notify: bool) -> list[MirrorSyncOutcome]:
        selected = [t for t in self.load_config().targets if (target_id is None or t.id == target_id) and (not only_enabled or t.enabled)]
        if not selected: return []
        src_root = self._source_root()
        outcomes = [sync_target(src_root, t, cancel_event=self._cancel_event) for t in selected]
        by_id, stamp = {o.target_id: o for o in outcomes}, utc_now_iso()
        with self._config_lock:
            cfg = self._load_locked()
            updated = tuple(replace(t, last_sync_at=stamp, last_status=by_id[t.id].status, last_summary=_format_outcome_summary(by_id[t.id])) if t.id in by_id else t for t in cfg.targets)
            self._save_locked(replace(cfg, targets=updated))
        if notify: self._emit(self._on_state_changed)
        return outcomes

    def sync_all_now(self, target_id: str | None = None, *, only_enabled: bool = True) -> list[MirrorSyncOutcome]:
        """Seçili hedefleri senkron biçimde aynalar ve son durumları veritabanına kaydeder."""
        return self._run_targets(target_id, only_enabled, notify=True)

    def trigger_sync(self, target_id: str | None = None, *, reason: str = "manual") -> bool:
        """Arka plan thread'inde tek kilitli aynalama koşusu başlatır."""
        _ = reason
        if not any((target_id is None or t.id == target_id) and (target_id is not None or t.enabled) for t in self.load_config().targets):
            return False
        with self._state_lock:
            if self._stopped or self._running: return False
            self._cancel_event.clear(); self._running = True
            worker = threading.Thread(target=self._sync_worker, args=(target_id,), name="paron-auto-mirror", daemon=True)
            self._worker_thread = worker
        self._emit(self._on_state_changed); worker.start()
        return True

    def _sync_worker(self, target_id: str | None) -> None:
        outcomes, error_msg = [], ""
        try: outcomes = self._run_targets(target_id, only_enabled=(target_id is None), notify=False)
        except Exception as exc: logger.exception("Otomatik aynalama koşusu sırasında hata."); error_msg = str(exc)
        finally:
            with self._state_lock: self._running = False; self._worker_thread = None
            if error_msg: self._emit(self._on_event, _("Aynalama hatası: {err}").format(err=error_msg))
            elif outcomes: self._emit(self._on_event, _format_batch_event(outcomes))
            self._emit(self._on_state_changed)

    def notify_backup_completed(self) -> None:
        """Yedekleme veya arşiv değişikliği sonrası uygunsa otomatik aynalamayı tetikler."""
        with self._state_lock:
            if self._stopped: return
        cfg = self.load_config()
        if cfg.sync_on_backup and any(t.enabled for t in cfg.targets): self.trigger_sync(reason="backup")

    def start_scheduler(self) -> None:
        """Periyodik arka plan zamanlayıcısını idempotent biçimde başlatır."""
        with self._state_lock:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive(): return
            self._stopped = False; self._cancel_event.clear(); self._wake_event.clear()
            thread = threading.Thread(target=self._scheduler_loop, name="paron-auto-mirror-sched", daemon=True)
            self._scheduler_thread = thread
        thread.start()

    def _scheduler_loop(self) -> None:
        next_run_at, last_interval = None, -1
        while True:
            with self._state_lock:
                if self._stopped: return
            try: cfg = self.load_config()
            except Exception: logger.debug("Aynalama zamanlayıcısı ayarları okuyamadı.", exc_info=True); return
            if cfg.interval_minutes <= 0:
                last_interval, next_run_at = 0, None
                self._wake_event.wait(timeout=60.0); self._wake_event.clear(); continue
            interval_sec, now = float(cfg.interval_minutes) * 60.0, time.monotonic()
            if cfg.interval_minutes != last_interval or next_run_at is None:
                last_interval, next_run_at = cfg.interval_minutes, now + interval_sec
            if (remaining := next_run_at - now) <= 0:
                next_run_at = now + interval_sec
                if any(t.enabled for t in cfg.targets): self.trigger_sync(reason="schedule")
                continue
            self._wake_event.wait(timeout=min(remaining, 60.0)); self._wake_event.clear()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Zamanlayıcıyı ve aktif aynalama iş parçacığını güvenle durdurur."""
        with self._state_lock:
            self._stopped = True; self._cancel_event.set(); self._wake_event.set()
            threads = [t for t in (self._scheduler_thread, self._worker_thread) if t is not None]
        deadline, current = time.monotonic() + max(0.0, float(timeout)), threading.current_thread()
        for thread in threads:
            if thread is current or not thread.is_alive(): continue
            if (remaining := deadline - time.monotonic()) <= 0: break
            thread.join(timeout=remaining)


__all__ = ["AutoMirrorCoordinator", "MirrorConfig", "MirrorSyncOutcome", "MirrorTarget", "SETTINGS_KEY", "sync_target"]
