"""Bağlanınca otomatik yedekleme koordinatörü."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from paron.core.backup_service import BackupService, BackupSummary
from paron.core.models import DeviceRecord, DeviceSnapshot, ProfileSettings
from paron.core.profiles import ProfileService
from paron.engines.base import TransferEngine
from paron.engines.transfer_factory import create_transfer_engine

logger = logging.getLogger(__name__)


class AutoBackupCoordinator:
    """Güvenilen cihaz bağlandığında otomatik yedeklemeyi koordine eder."""

    def __init__(
        self,
        profiles: ProfileService,
        backup_service: BackupService,
        bridge: Any = None,
        *,
        cooldown_seconds: float = 300.0,
        on_event: Callable[[str, DeviceRecord, str, BackupSummary | None], None] | None = None,
        is_device_busy: Callable[[str], bool] | None = None,
        ledger: Any = None,
    ) -> None:
        self._profiles = profiles
        self._backup_service = backup_service
        self._bridge = bridge
        self._ledger = ledger if ledger is not None else getattr(backup_service, "_ledger", None)
        self._cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._on_event = on_event
        self._is_device_busy = is_device_busy
        self._lock = threading.Lock()
        self._connected_ids: set[str] = set()
        self._active: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._last_attempt_ts: dict[str, float] = {}

    def is_running(self, device_id: str) -> bool:
        """Belirtilen cihaz için aktif otomatik yedekleme çalışıp çalışmadığını döner."""
        with self._lock:
            return device_id in self._active

    def cancel_all(self, *, wait: bool = False, timeout: float = 2.5) -> None:
        """Aktif tüm otomatik yedekleme görevlerini iptal eder; istenirse bitmelerini bekler."""
        with self._lock:
            events = list(self._active.values())
            threads = list(self._threads.values())
        for event in events:
            event.set()
        if not wait or not threads:
            return
        deadline = time.monotonic() + max(0.0, float(timeout))
        current = threading.current_thread()
        for thread in threads:
            if thread is current or not thread.is_alive():
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(timeout=remaining)

    def _resolve_settings(self, device_id: str) -> ProfileSettings:
        if hasattr(self._profiles, "get_effective_profile"):
            return self._profiles.get_effective_profile(device_id).settings
        return self._profiles.resolve_effective_profile(device_id).settings

    def _has_completed_auto_backup_today(self, device_id: str) -> bool:
        """Bugün (yerel takvim günü) cihaz için tamamlanmış otomatik yedek varsa True döner."""
        ledger = self._ledger
        list_runs = getattr(ledger, "list_runs", None)
        if ledger is None or not callable(list_runs):
            return False

        today = datetime.now().astimezone().date()
        try:
            runs = list_runs(device_id, limit=25)
        except Exception:
            logger.debug("Bugünkü otomatik yedek geçmişi okunamadı: %s", device_id, exc_info=True)
            return False

        for run in runs:
            if (
                getattr(run, "dry_run", False)
                or not getattr(run, "is_auto", False)
                or getattr(run, "status", "") != "completed"
            ):
                continue
            ts_raw = (getattr(run, "finished_at", "") or getattr(run, "started_at", "") or "").strip()
            if not ts_raw:
                continue
            if ts_raw.endswith("Z"):
                ts_raw = f"{ts_raw[:-1]}+00:00"
            try:
                parsed_dt = datetime.fromisoformat(ts_raw)
            except ValueError:
                continue
            if parsed_dt.tzinfo is None:
                parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
            if parsed_dt.astimezone().date() == today:
                return True
        return False

    def _emit(
        self,
        event_name: str,
        device: DeviceRecord,
        transport: str,
        summary: BackupSummary | None,
    ) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(event_name, device, transport, summary)
        except Exception:
            logger.exception("on_event geri çağrısı hata verdi (%s, %s)", event_name, device.id)

    def _run_worker(
        self,
        device: DeviceRecord,
        engine: TransferEngine,
        cancel_event: threading.Event,
    ) -> None:
        summary: BackupSummary | None = None
        self._emit("started", device, engine.name, None)
        try:
            summary = self._backup_service.run_backup(
                device,
                engine,
                dry_run=False,
                trigger="auto",
                cancel_event=cancel_event,
            )
        except Exception:
            logger.exception("Otomatik yedekleme sırasında beklenmeyen hata: %s", device.id)
            summary = None
        finally:
            with self._lock:
                self._active.pop(device.id, None)
                self._threads.pop(device.id, None)
            self._emit("finished", device, engine.name, summary)

    def on_snapshot(self, snapshot: DeviceSnapshot) -> list[str]:
        """Yeni bağlanan cihazları değerlendirir ve uygun olanlar için yedekleme başlatır."""
        connected_ids = {conn.device.id for conn in snapshot.trusted_connected}
        with self._lock:
            self._connected_ids &= connected_ids
            candidates = [
                conn for conn in snapshot.trusted_connected if conn.device.id not in self._connected_ids
            ]

        triggered: list[str] = []
        for conn in candidates:
            dev = conn.device
            settings = self._resolve_settings(dev.id)
            if not settings.auto_backup_on_connect:
                with self._lock:
                    self._connected_ids.add(dev.id)
                continue

            is_busy = self._is_device_busy is not None and self._is_device_busy(dev.id)
            if self.is_running(dev.id) or is_busy:
                continue

            now = time.monotonic()
            with self._lock:
                last_ts = self._last_attempt_ts.get(dev.id)
                if last_ts is not None and now - last_ts < self._cooldown_seconds:
                    continue

            if self._has_completed_auto_backup_today(dev.id):
                with self._lock:
                    self._connected_ids.add(dev.id)
                continue

            engine = create_transfer_engine(
                conn.detected,
                preferred_transport=settings.preferred_transport,
                bridge=self._bridge,
            )
            if engine is None:
                continue

            cancel_event = threading.Event()
            thread = threading.Thread(
                target=self._run_worker,
                args=(dev, engine, cancel_event),
                name=f"paron-auto-backup-{dev.id}",
                daemon=True,
            )
            with self._lock:
                if dev.id in self._active:
                    continue
                self._connected_ids.add(dev.id)
                self._last_attempt_ts[dev.id] = now
                self._active[dev.id] = cancel_event
                self._threads[dev.id] = thread

            thread.start()
            triggered.append(dev.id)

        return triggered


__all__ = ["AutoBackupCoordinator"]
