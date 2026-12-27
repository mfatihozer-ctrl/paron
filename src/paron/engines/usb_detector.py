"""USB, ADB ve MTP (GIO) kaynaklarından Android cihaz algılama motoru."""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any
from urllib.parse import unquote

from paron.core.models import DetectedDevice, DeviceIdentity
from paron.engines.wireless_adb import get_adb_hardware_serial

try:
    import pyudev
except ImportError:  # pragma: no cover - pyudev opsiyonel bağımlılık
    pyudev = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_ADB_IGNORED_STATES = frozenset({"offline"})
_ADB_UNAUTHORIZED_STATES = frozenset({"unauthorized", "authorizing", "no"})
_GIO_MOUNT_RE = re.compile(r"^(?:Mount\(\d+\):\s*)?(?P<name>.+?)\s*->\s*(?P<uri>mtp://\S+)\s*$")
_SERIAL_KINDS = frozenset({"adb_serial", "usb_serial"})
_HW_SERIAL_CACHE_TTL = 300.0
_ANDROID_VENDOR_IDS = frozenset({"04e8", "05c6", "0bb4", "0e8d", "0fce", "1004", "12d1", "18d1", "22b8", "22d9", "2717", "2a70"})


def _clean_tag(value: str) -> str:
    return value.replace("_", " ").strip()


def parse_adb_devices_output(stdout: str) -> list[DetectedDevice]:
    """`adb devices -l` çıktısını ayrıştırıp `DetectedDevice` listesi döner."""
    devices: list[DetectedDevice] = []
    seen_serials: set[str] = set()

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("*") or line.lower().startswith("list of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue

        serial, state = parts[0], parts[1].lower()
        if state in _ADB_IGNORED_STATES or serial in seen_serials:
            continue
        seen_serials.add(serial)

        tags: dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                key, val = token.split(":", 1)
                tags[key] = val

        model = _clean_tag(tags.get("model", ""))
        device_code = _clean_tag(tags.get("device", ""))
        product = _clean_tag(tags.get("product", ""))
        suggested_name = model or device_code or product or serial
        adb_authorized = state not in _ADB_UNAUTHORIZED_STATES

        devices.append(DetectedDevice(
            identities=(DeviceIdentity(kind="adb_serial", value=serial),),
            suggested_name=suggested_name, manufacturer="", model=model or device_code,
            channels=frozenset({"adb"}), adb_authorized=adb_authorized, battery_level=None,
        ))
    return devices


def parse_gio_mount_output(stdout: str) -> list[DetectedDevice]:
    """`gio mount -l` çıktısındaki `mtp://` bağlama noktalarını ayrıştırır."""
    devices: list[DetectedDevice] = []
    seen_uris: set[str] = set()

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if "mtp://" not in line:
            continue
        match = _GIO_MOUNT_RE.match(line)
        if not match:
            continue

        name, uri = match.group("name").strip(), match.group("uri").strip()
        if uri in seen_uris:
            continue
        seen_uris.add(uri)

        if not name:
            name = unquote(uri.removeprefix("mtp://").strip("/")) or uri

        devices.append(DetectedDevice(
            identities=(DeviceIdentity(kind="mtp_uri", value=uri),),
            suggested_name=name, manufacturer="", model="",
            channels=frozenset({"mtp"}), adb_authorized=True, battery_level=None,
        ))
    return devices


def _extract_mtp_host(uri: str) -> str:
    return unquote(uri.removeprefix("mtp://").strip("/"))


def _devices_match(left: DetectedDevice, right: DetectedDevice) -> bool:
    left_pairs = {(i.kind, i.value) for i in left.identities}
    right_pairs = {(i.kind, i.value) for i in right.identities}
    if left_pairs & right_pairs:
        return True

    left_serials = {i.value for i in left.identities if i.kind in _SERIAL_KINDS and i.value}
    right_serials = {i.value for i in right.identities if i.kind in _SERIAL_KINDS and i.value}
    if left_serials & right_serials:
        return True

    left_hosts = [_extract_mtp_host(i.value) for i in left.identities if i.kind == "mtp_uri"]
    right_hosts = [_extract_mtp_host(i.value) for i in right.identities if i.kind == "mtp_uri"]
    return any(
        len(s) >= 4 and any(h == s or h.endswith(f"_{s}") for h in hosts)
        for serials, hosts in ((left_serials, right_hosts), (right_serials, left_hosts))
        for s in serials
    )


def _merge_cluster(cluster: list[DetectedDevice]) -> DetectedDevice:
    identities: list[DeviceIdentity] = []
    seen_ids: set[tuple[str, str]] = set()
    channels: set[str] = set()
    serial_values: set[str] = set()
    manufacturer = model = ""
    battery_level: int | None = None
    adb_authorized = True

    for dev in cluster:
        channels.update(dev.channels)
        adb_authorized = adb_authorized and dev.adb_authorized
        manufacturer, model = manufacturer or dev.manufacturer, model or dev.model
        if battery_level is None:
            battery_level = dev.battery_level
        for identity in dev.identities:
            key = (identity.kind, identity.value)
            if identity.kind in _SERIAL_KINDS:
                serial_values.add(identity.value)
            if key not in seen_ids:
                seen_ids.add(key)
                identities.append(identity)

    human = [d.suggested_name for d in cluster if d.suggested_name and d.suggested_name not in serial_values and not d.suggested_name.startswith("mtp://")]
    fallback = [d.suggested_name for d in cluster if d.suggested_name]
    suggested_name = (human[0] if human else "") or model or (fallback[0] if fallback else "") or (identities[0].value if identities else "")
    return DetectedDevice(
        identities=tuple(identities), suggested_name=suggested_name,
        manufacturer=manufacturer, model=model, channels=frozenset(channels),
        adb_authorized=adb_authorized, battery_level=battery_level,
    )


def merge_detected_devices(groups: list[list[DetectedDevice]]) -> list[DetectedDevice]:
    """Farklı kanallardan (ADB/MTP/udev) gelen cihaz kayıtlarını ortak kimlikle birleştirir."""
    flat = [dev for group in groups for dev in group]
    if not flat:
        return []
    parent = list(range(len(flat)))

    def find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            if _devices_match(flat[i], flat[j]):
                ra, rb = find(i), find(j)
                if ra != rb:
                    parent[rb] = ra

    clusters: dict[int, list[DetectedDevice]] = {}
    for idx, dev in enumerate(flat):
        clusters.setdefault(find(idx), []).append(dev)
    return [_merge_cluster(cluster) for cluster in clusters.values()]


def _udev_props_to_device(props: Mapping[str, str]) -> DetectedDevice | None:
    """Bir udev USB aygıt özelliğini Android/MTP adayı ise `DetectedDevice` yapar."""
    interfaces = props.get("ID_USB_INTERFACES", "").lower()
    vendor_id = props.get("ID_VENDOR_ID", "").lower()
    is_mtp = props.get("ID_MTP_DEVICE") == "1"
    is_adb = ":ff4201:" in interfaces
    is_vendor_ptp = vendor_id in _ANDROID_VENDOR_IDS and ":060101:" in interfaces and ":080650:" not in interfaces
    if not (is_mtp or is_adb or is_vendor_ptp):
        return None
    serial = (props.get("ID_SERIAL_SHORT") or "").strip()
    if not serial:
        return None
    manufacturer = (props.get("ID_VENDOR_FROM_DATABASE") or _clean_tag(props.get("ID_VENDOR", ""))).strip()
    model = (props.get("ID_MODEL_FROM_DATABASE") or _clean_tag(props.get("ID_MODEL", ""))).strip()
    return DetectedDevice(
        identities=(DeviceIdentity(kind="usb_serial", value=serial),),
        suggested_name=model or serial, manufacturer=manufacturer, model=model,
        channels=frozenset({"usb"}), adb_authorized=True, battery_level=None,
    )


class UsbDeviceDetector:
    """USB (`pyudev`), `adb` ve `gio` (MTP) kanallarını birleştiren cihaz algılayıcı."""

    def __init__(self, debounce_seconds: float = 0.5, command_timeout: float = 3.0, poll_interval: float = 3.0) -> None:
        self._debounce_seconds, self._command_timeout, self._poll_interval = debounce_seconds, command_timeout, poll_interval
        self._lock, self._stop_event = threading.Lock(), threading.Event()
        self._observer: Any = None
        self._poll_thread: threading.Thread | None = None
        self._debounce_timer: threading.Timer | None = None
        self._on_change: Callable[[list[DetectedDevice]], None] | None = None
        self._last_snapshot: list[DetectedDevice] | None = None
        self._hw_serial_cache: dict[str, tuple[float, str]] = {}

    def _run_command(self, cmd: list[str]) -> str:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self._command_timeout, check=False)
            return proc.stdout or ""
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return ""

    def _resolve_wireless_hw_serial(self, serial: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            cached = self._hw_serial_cache.get(serial)
            if cached is not None and (now - cached[0]) < _HW_SERIAL_CACHE_TTL:
                return cached[1]
        hw_serial = get_adb_hardware_serial(serial, timeout=self._command_timeout)
        if hw_serial:
            with self._lock:
                self._hw_serial_cache[serial] = (now, hw_serial)
        return hw_serial

    def _enrich_wireless_adb_devices(self, devices: list[DetectedDevice]) -> list[DetectedDevice]:
        enriched: list[DetectedDevice] = []
        for dev in devices:
            serial = next((i.value for i in dev.identities if i.kind == "adb_serial"), "")
            if ":" in serial and dev.adb_authorized:
                hw_serial = self._resolve_wireless_hw_serial(serial)
                if hw_serial and not any(i.kind == "usb_serial" and i.value == hw_serial for i in dev.identities):
                    dev = replace(dev, identities=(*dev.identities, DeviceIdentity(kind="usb_serial", value=hw_serial)))
            enriched.append(dev)
        return enriched

    def _scan_pyudev(self) -> list[DetectedDevice]:
        if pyudev is None:
            return []
        devices: list[DetectedDevice] = []
        try:
            for dev in pyudev.Context().list_devices(subsystem="usb", DEVTYPE="usb_device"):
                if (parsed := _udev_props_to_device(dev.properties)) is not None:
                    devices.append(parsed)
        except Exception:
            logger.debug("pyudev taraması atlandı.", exc_info=True)
        return devices

    def scan_once(self) -> list[DetectedDevice]:
        """ADB, GIO MTP ve pyudev kaynaklarını tarayıp birleştirilmiş liste döner."""
        adb_devices = self._enrich_wireless_adb_devices(
            parse_adb_devices_output(self._run_command(["adb", "devices", "-l"]))
        )
        gio_devices = parse_gio_mount_output(self._run_command(["gio", "mount", "-l"]))
        udev_devices = self._scan_pyudev()
        return merge_detected_devices([adb_devices, gio_devices, udev_devices])

    def _emit_scan(self) -> None:
        if self._stop_event.is_set() or self._on_change is None:
            return
        devices = self.scan_once()
        with self._lock:
            if self._stop_event.is_set() or devices == self._last_snapshot:
                return
            self._last_snapshot = devices
            callback = self._on_change
        if callback is not None:
            try:
                callback(devices)
            except Exception:
                logger.exception("on_change geri çağrısı hata verdi.")

    def _schedule_debounced_scan(self) -> None:
        with self._lock:
            if self._stop_event.is_set():
                return
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            timer = threading.Timer(self._debounce_seconds, self._emit_scan)
            timer.daemon = True
            self._debounce_timer = timer
            timer.start()

    def _on_udev_event(self, device: Any) -> None:
        if getattr(device, "action", None) in ("add", "remove", "change"):
            self._schedule_debounced_scan()

    def _poll_loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            self._emit_scan()

    def start(self, on_change: Callable[[list[DetectedDevice]], None]) -> None:
        """USB tak/çıkar olaylarını arka planda dinlemeye başlar."""
        self.stop()
        with self._lock:
            self._stop_event.clear(); self._on_change = on_change; self._last_snapshot = None

        if pyudev is not None:
            try:
                monitor = pyudev.Monitor.from_netlink(pyudev.Context()); monitor.filter_by(subsystem="usb")
                observer = pyudev.MonitorObserver(monitor, callback=self._on_udev_event, name="paron-usb-monitor")
                observer.daemon = True; observer.start()
                with self._lock: self._observer = observer
                return
            except Exception:
                logger.debug("pyudev MonitorObserver başlatılamadı; periyodik yedek izlemeye geçiliyor.", exc_info=True)

        poll_thread = threading.Thread(target=self._poll_loop, name="paron-usb-poll", daemon=True)
        with self._lock: self._poll_thread = poll_thread
        poll_thread.start()

    def stop(self) -> None:
        """Arka plan dinleyicisini ve bekleyen zamanlayıcıları durdurur."""
        with self._lock:
            self._stop_event.set(); self._on_change = None
            timer, self._debounce_timer = self._debounce_timer, None
            observer, self._observer = self._observer, None
            poll_thread, self._poll_thread = self._poll_thread, None
        if timer is not None: timer.cancel()
        if observer is not None:
            try:
                if observer.is_alive(): observer.stop()
            except Exception:
                logger.debug("MonitorObserver durdurulurken hata yoksayıldı.", exc_info=True)
        if poll_thread is not None and poll_thread.is_alive() and poll_thread is not threading.current_thread():
            poll_thread.join(timeout=1.5)
