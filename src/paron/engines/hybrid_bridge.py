"""Sistemdeki `kdeconnectd` durumuna göre D-Bus veya gömülü LAN motorunu seçen hibrit köprü."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from paron.core.models import DetectedDevice
from paron.engines.adb_tools import DeviceStorageInfo
from paron.engines.base import BridgeDeviceInfo
from paron.engines.kdeconnect_bridge import KdeConnectBridge, KdeDeviceState, KdeNotification
from paron.engines.native_kdeconnect import NativeKdeConnectEngine

logger = logging.getLogger(__name__)

_BACKEND_LABELS = {
    "dbus": "kdeconnectd (D-Bus)",
    "native": "Paron Gömülü Motor (LAN)",
    "none": "Devre Dışı",
}


class HybridKdeConnectBridge:
    """`kdeconnectd` varsa D-Bus üzerinden, yoksa gömülü `NativeKdeConnectEngine` ile çalışır."""

    def __init__(
        self,
        data_dir: Path,
        dbus_bridge: KdeConnectBridge | None = None,
        native_engine: NativeKdeConnectEngine | None = None,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._dbus: KdeConnectBridge = dbus_bridge if dbus_bridge is not None else KdeConnectBridge()
        self._native: NativeKdeConnectEngine | None = native_engine
        self._lock = threading.Lock()
        self._monitoring = False
        self._on_change: Callable[[], None] | None = None
        self._mode = "none"

    def _dbus_available(self) -> bool:
        try:
            return bool(self._dbus.is_available())
        except Exception:
            logger.debug("D-Bus KDE Connect kullanılabilirlik kontrolü başarısız.", exc_info=True)
            return False

    def _ensure_native(self) -> NativeKdeConnectEngine:
        if self._native is None:
            self._native = NativeKdeConnectEngine(data_dir=self._data_dir)
        return self._native

    def _select_backend(self, *, allow_start: bool = False) -> Any | None:
        with self._lock:
            monitoring = self._monitoring
            on_change = self._on_change
            native = self._native
            prev_mode = self._mode

        if self._dbus_available():
            if prev_mode == "native" and native is not None:
                try:
                    native.stop_monitoring()
                except Exception:
                    logger.debug("Native motor durdurulurken hata yoksayıldı.", exc_info=True)
                if monitoring and on_change is not None:
                    self._dbus.start_monitoring(on_change)
            with self._lock:
                self._mode = "dbus"
            return self._dbus

        if prev_mode == "dbus" and monitoring:
            try:
                self._dbus.stop_monitoring()
            except Exception:
                logger.debug("D-Bus dinleyici durdurulurken hata yoksayıldı.", exc_info=True)

        if allow_start or (monitoring and prev_mode == "dbus"):
            with self._lock:
                native = self._ensure_native()
            if not native.is_available():
                native.start_monitoring(on_change or (lambda: None))
            if native.is_available():
                with self._lock:
                    self._mode = "native"
                return native
            with self._lock:
                self._mode = "none"
            return None

        if native is not None and native.is_available():
            with self._lock:
                self._mode = "native"
            return native

        with self._lock:
            self._mode = "none"
        return None

    @property
    def active_mode(self) -> str:
        """Etkin arka uç modu: `'dbus'`, `'native'` veya `'none'`."""
        self._select_backend(allow_start=False)
        with self._lock:
            return self._mode

    @property
    def active_backend_name(self) -> str:
        """Kullanıcı arayüzünde gösterilecek etkin arka uç adı."""
        return _BACKEND_LABELS.get(self.active_mode, _BACKEND_LABELS["none"])

    @property
    def name(self) -> str:
        """Etkin arka ucun kısa motor kimliği."""
        backend = self._select_backend(allow_start=False)
        return str(backend.name) if backend is not None else "hybrid-none"

    def is_available(self) -> bool:
        return self._select_backend(allow_start=False) is not None

    def start_monitoring(self, on_change: Callable[[], None]) -> None:
        """Uygun arka ucu seçerek (D-Bus varsa port 1716 çakışması olmadan) izlemeyi başlatır."""
        with self._lock:
            self._monitoring = True
            self._on_change = on_change
        if self._dbus_available():
            with self._lock:
                native = self._native
                self._mode = "dbus"
            if native is not None:
                try:
                    native.stop_monitoring()
                except Exception:
                    logger.debug("Native motor durdurulurken hata yoksayıldı.", exc_info=True)
            self._dbus.start_monitoring(on_change)
            return

        with self._lock:
            native = self._ensure_native()
        native.start_monitoring(on_change)
        with self._lock:
            self._mode = "native" if native.is_available() else "none"

    def stop_monitoring(self) -> None:
        """Etkin ve başlatılmış arka uç izlemelerini temizce kapatır."""
        with self._lock:
            self._monitoring = False
            self._on_change = None
            native = self._native
            self._mode = "none"
        try:
            self._dbus.stop_monitoring()
        except Exception:
            logger.debug("D-Bus izleme durdurulurken hata yoksayıldı.", exc_info=True)
        if native is not None:
            try:
                native.stop_monitoring()
            except Exception:
                logger.debug("Native motor durdurulurken hata yoksayıldı.", exc_info=True)

    def _delegate(self, method: str, default: Any, *args: Any, **kwargs: Any) -> Any:
        backend = self._select_backend(allow_start=False)
        if backend is None or not callable(fn := getattr(backend, method, None)):
            return default
        return fn(*args, **kwargs)

    def get_device_state(self, kde_id: str) -> KdeDeviceState | None:
        return self._delegate("get_device_state", None, kde_id)

    def scan_devices(self) -> list[KdeDeviceState]:
        return self._delegate("scan_devices", [])

    def scan_as_detected(self) -> list[DetectedDevice]:
        return self._delegate("scan_as_detected", [])

    def list_paired_devices(self) -> list[BridgeDeviceInfo]:
        return self._delegate("list_paired_devices", [])

    def force_refresh(self) -> bool:
        return bool(self._delegate("force_refresh", False))

    def get_custom_device_ips(self) -> list[str]:
        return self._delegate("get_custom_device_ips", [])

    def add_custom_device_ip(self, ip_address: str) -> bool:
        return bool(self._delegate("add_custom_device_ip", False, ip_address))

    def has_incoming_pair_request(self, kde_id: str) -> bool:
        return bool(self._delegate("has_incoming_pair_request", False, kde_id))

    def request_pairing(self, kde_id: str) -> bool:
        return bool(self._delegate("request_pairing", False, kde_id))

    def accept_pairing(self, kde_id: str) -> bool:
        return bool(self._delegate("accept_pairing", False, kde_id))

    def unpair(self, kde_id: str) -> bool:
        return bool(self._delegate("unpair", False, kde_id))

    def ring_device(self, kde_id: str) -> bool:
        return bool(self._delegate("ring_device", False, kde_id))

    def send_ping(self, kde_id: str, message: str = "") -> bool:
        return bool(self._delegate("send_ping", False, kde_id, message))

    def share_url(self, kde_id: str, url: str) -> bool:
        return bool(self._delegate("share_url", False, kde_id, url))

    def share_file(self, kde_id: str, file_path: Path | str) -> bool:
        return bool(self._delegate("share_file", False, kde_id, file_path))

    def share_text(self, kde_id: str, text: str) -> bool:
        return bool(self._delegate("share_text", False, kde_id, text))

    def send_clipboard(self, kde_id: str) -> bool:
        return bool(self._delegate("send_clipboard", False, kde_id))

    def list_notifications(self, kde_id: str) -> list[KdeNotification]:
        return self._delegate("list_notifications", [], kde_id)

    def dismiss_notification(self, kde_id: str, notification_id: str) -> bool:
        return bool(self._delegate("dismiss_notification", False, kde_id, notification_id))

    def reply_notification(self, kde_id: str, reply_id: str, message: str) -> bool:
        return bool(self._delegate("reply_notification", False, kde_id, reply_id, message))

    def ensure_sftp_mounted(self, kde_id: str) -> Path | None:
        return self._delegate("ensure_sftp_mounted", None, kde_id)

    def get_connectivity_report(self, kde_id: str) -> tuple[int | None, str]:
        return self._delegate("get_connectivity_report", (None, ""), kde_id)

    def get_storage_info(self, kde_id: str, *, auto_mount: bool = True) -> DeviceStorageInfo | None:
        backend = self._select_backend(allow_start=False)
        if backend is None or not callable(fn := getattr(backend, "get_storage_info", None)):
            return None
        try:
            return fn(kde_id, auto_mount=auto_mount)
        except TypeError:
            return fn(kde_id)

    def send_sms(self, kde_id: str, phone_number: str, message: str) -> tuple[bool, str]:
        return self._delegate("send_sms", (False, "Bu arka uçta SMS gönderimi desteklenmiyor."), kde_id, phone_number, message)

    def export_contacts_vcf(self, kde_id: str, output_path: Path) -> tuple[bool, str]:
        return self._delegate("export_contacts_vcf", (False, "Bu arka uçta rehber dışa aktarma desteklenmiyor."), kde_id, output_path)


__all__ = ["HybridKdeConnectBridge"]
