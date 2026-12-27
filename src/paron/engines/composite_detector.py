"""USB (`UsbDeviceDetector`) ve Wi-Fi (`KdeConnectBridge`) kanallarını birleştiren algılayıcı."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from paron.core.models import DetectedDevice
from paron.engines.base import DeviceDetector
from paron.engines.kdeconnect_bridge import KdeConnectBridge
from paron.engines.usb_detector import merge_detected_devices

logger = logging.getLogger(__name__)


def _devices_signature(devices: list[DetectedDevice]) -> tuple[tuple[object, ...], ...]:
    """Cihaz listesinden kimlik, kanal, ADB yetkisi ve pil odaklı değişim imzası üretir."""
    items: list[tuple[object, ...]] = []
    for device in devices:
        identities = tuple(sorted((ident.kind, ident.value) for ident in device.identities))
        channels = tuple(sorted(device.channels))
        has_battery = device.battery_level is not None
        battery_value = device.battery_level if device.battery_level is not None else -1
        items.append((identities, channels, bool(device.adb_authorized), has_battery, battery_value))
    items.sort()
    return tuple(items)


class CompositeDeviceDetector:
    """USB ve KDE Connect Wi-Fi cihaz algılamasını tek `DeviceDetector` altında birleştirir."""

    def __init__(
        self,
        usb_detector: DeviceDetector,
        wifi_bridge: KdeConnectBridge,
        debounce_seconds: float = 0.2,
        poll_interval_seconds: float = 3.0,
    ) -> None:
        self._usb_detector = usb_detector
        self._wifi_bridge = wifi_bridge
        self._debounce_seconds = max(0.0, float(debounce_seconds))
        self._poll_interval = max(0.0, float(poll_interval_seconds))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._debounce_timer: threading.Timer | None = None
        self._poll_thread: threading.Thread | None = None
        self._on_change: Callable[[list[DetectedDevice]], None] | None = None
        self._last_signature: tuple[tuple[object, ...], ...] | None = None

    def scan_once(self) -> list[DetectedDevice]:
        """USB ve Wi-Fi kaynaklarını anlık tarayıp birleşik cihaz listesini döner."""
        try:
            usb_devices = self._usb_detector.scan_once()
        except Exception:
            logger.debug("USB taraması hata verdi; boş liste ile devam ediliyor.", exc_info=True)
            usb_devices = []

        try:
            wifi_devices = self._wifi_bridge.scan_as_detected()
        except Exception:
            logger.debug("Wi-Fi köprü taraması hata verdi; boş liste ile devam ediliyor.", exc_info=True)
            wifi_devices = []

        return merge_detected_devices([usb_devices, wifi_devices])

    def _emit_scan(self) -> None:
        if self._stop_event.is_set():
            return
        devices = self.scan_once()
        signature = _devices_signature(devices)
        with self._lock:
            if self._stop_event.is_set() or signature == self._last_signature:
                return
            self._last_signature = signature
            callback = self._on_change
        if callback is not None:
            try:
                callback(devices)
            except Exception:
                logger.exception("CompositeDeviceDetector on_change geri çağrısı hata verdi.")

    def _poll_loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            self._emit_scan()

    def _schedule_debounced_scan(self) -> None:
        if self._debounce_seconds <= 0.0:
            if not self._stop_event.is_set():
                self._emit_scan()
            return

        with self._lock:
            if self._stop_event.is_set():
                return
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            timer = threading.Timer(self._debounce_seconds, self._emit_scan)
            timer.daemon = True
            self._debounce_timer = timer
            timer.start()

    def _on_usb_change(self, _devices: list[DetectedDevice]) -> None:
        self._schedule_debounced_scan()

    def _on_wifi_change(self) -> None:
        self._schedule_debounced_scan()

    def start(self, on_change: Callable[[list[DetectedDevice]], None]) -> None:
        """USB, KDE Connect D-Bus ve periyodik tazeleme dinleyicilerini başlatır."""
        self.stop()
        with self._lock:
            self._stop_event.clear()
            self._on_change = on_change
            self._last_signature = None

        try:
            self._usb_detector.start(self._on_usb_change)
        except Exception:
            logger.exception("Birleşik algılayıcıda USB dinleyicisi başlatılamadı.")

        try:
            self._wifi_bridge.start_monitoring(self._on_wifi_change)
        except Exception:
            logger.exception("Birleşik algılayıcıda Wi-Fi dinleyicisi başlatılamadı.")

        if self._poll_interval > 0.0:
            poll_thread = threading.Thread(
                target=self._poll_loop,
                name="paron-detector-poll",
                daemon=True,
            )
            with self._lock:
                if not self._stop_event.is_set():
                    self._poll_thread = poll_thread
                    poll_thread.start()

    def stop(self) -> None:
        """USB, Wi-Fi dinleyicileri, periyodik iş parçacığı ve zamanlayıcıları durdurur."""
        with self._lock:
            self._stop_event.set()
            timer = self._debounce_timer
            self._debounce_timer = None
            poll_thread = self._poll_thread
            self._poll_thread = None
            self._on_change = None

        if timer is not None:
            timer.cancel()

        if poll_thread is not None and poll_thread is not threading.current_thread():
            poll_thread.join(timeout=0.1)

        try:
            self._usb_detector.stop()
        except Exception:
            logger.debug("USB dinleyicisi durdurulurken hata yoksayıldı.", exc_info=True)

        try:
            self._wifi_bridge.stop_monitoring()
        except Exception:
            logger.debug("Wi-Fi dinleyicisi durdurulurken hata yoksayıldı.", exc_info=True)


__all__ = ["CompositeDeviceDetector"]
