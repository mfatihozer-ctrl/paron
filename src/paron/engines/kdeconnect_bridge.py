"""KDE Connect D-Bus köprü motoru (`org.kde.kdeconnect` Session Bus adaptörü)."""

from __future__ import annotations

import ipaddress
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from paron.core.models import DetectedDevice, DeviceIdentity
from paron.engines.adb_tools import DeviceStorageInfo
from paron.engines.base import BridgeDeviceInfo
from paron.engines.kdeconnect_extra import export_kde_contacts_vcf, launch_kdeconnectd, read_dbus_connectivity, read_sftp_storage_info, send_kde_sms

logger = logging.getLogger(__name__)

_KDE_BUS, _DAEMON_PATH, _DAEMON_IFACE = "org.kde.kdeconnect", "/modules/kdeconnect", "org.kde.kdeconnect.daemon"
_DEVICE_IFACE, _PROPS_IFACE = "org.kde.kdeconnect.device", "org.freedesktop.DBus.Properties"
_DAEMON_SIGNALS, _SENTINEL = ("deviceAdded", "deviceRemoved", "deviceVisibilityChanged"), object()
_NON_MOBILE_TYPES = frozenset({"desktop", "laptop", "tv"})


def _is_mobile_device_type(device_type: str) -> bool:
    """Bilgisayar ve TV türlerini eleyerek mobil/tablet cihazları geçirir."""
    return (device_type or "").strip().lower() not in _NON_MOBILE_TYPES


@dataclass(frozen=True, slots=True)
class KdeNotification:
    """KDE Connect üzerinden alınan telefon bildirimi özeti."""
    notification_id: str
    app_name: str
    title: str
    text: str
    reply_id: str = ""
    silent: bool = False

@dataclass(frozen=True, slots=True)
class KdeDeviceState:
    """KDE Connect üzerindeki bir cihazın anlık durum özeti."""
    device_id: str
    name: str
    device_type: str
    is_reachable: bool
    is_paired: bool
    battery_level: int | None = None
    is_charging: bool = False
    plugins: tuple[str, ...] = ()


_HOST_PART_RE = re.compile(r"^[A-Za-z0-9-]+$")


def _valid_segment(value: str) -> str:
    cleaned = value.strip()
    return "" if (not cleaned or "/" in cleaned or ".." in cleaned) else cleaned


def _valid_host_or_ip(value: str) -> str:
    if not (cleaned := value.strip()) or any(c.isspace() for c in cleaned) or "/" in cleaned:
        return ""
    try:
        ipaddress.ip_address(cleaned)
        return cleaned
    except ValueError:
        parts = cleaned.split(".")
        ok = len(cleaned) <= 253 and not all(p.isdigit() for p in parts) and all(
            p and len(p) <= 63 and _HOST_PART_RE.match(p) and not p.startswith("-") and not p.endswith("-") for p in parts
        )
        return cleaned if ok else ""


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError): return True
    if not isinstance(exc, GLib.Error): return False
    return (exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)
            or exc.matches(Gio.dbus_error_quark(), Gio.DBusError.TIMED_OUT)
            or exc.matches(Gio.dbus_error_quark(), Gio.DBusError.NO_REPLY)
            or any(tok in exc.message.lower() for tok in ("timeout", "timed out")))

def _unwrap_single(result: Any) -> Any:
    value = result.unpack() if isinstance(result, GLib.Variant) else result
    return value[0] if isinstance(value, tuple) and len(value) == 1 else value


class KdeConnectBridge:
    """Sistemdeki `kdeconnectd` servisiyle çakışmasız konuşan `Gio.DBus` köprüsü."""

    def __init__(self, bus: Gio.DBusConnection | None = None, timeout_ms: int = 8000) -> None:
        self._bus, self._timeout_ms = bus, timeout_ms
        self._sub_ids: list[int] = []
        self._lock = threading.Lock()
        self._last_devices: dict[str, KdeDeviceState] = {}
        self._any_timeout = False

    @property
    def name(self) -> str:
        """Köprü motorunun tanımlayıcı adı."""
        return "kdeconnect"

    def _get_bus(self) -> Any | None:
        if self._bus is not None: return self._bus
        try: return Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception: return logger.debug("Session D-Bus bağlantısı alınamadı.", exc_info=True) or None

    def _call(self, bus_name: str, path: str, iface: str, method: str, params: GLib.Variant | None = None) -> Any:
        if (bus := self._get_bus()) is None: return _SENTINEL
        try:
            return _unwrap_single(bus.call_sync(bus_name, path, iface, method, params, None, Gio.DBusCallFlags.NONE, self._timeout_ms, None))
        except Exception as exc:
            if _is_timeout_error(exc): self._any_timeout = True
            logger.debug("D-Bus çağrısı başarısız: %s %s.%s", path, iface, method, exc_info=True)
            return _SENTINEL

    def _call_kde(self, path: str, iface: str, method: str, params: GLib.Variant | None = None) -> Any:
        return self._call(_KDE_BUS, path, iface, method, params)
    def _get_all_props(self, path: str, iface: str) -> dict[str, Any] | None:
        res = self._call_kde(path, _PROPS_IFACE, "GetAll", GLib.Variant("(s)", (iface,)))
        return res if isinstance(res, dict) else None
    def _read_member(self, path: str, iface: str, member: str, props: dict[str, Any] | None = None, *, prefer_method: bool = False) -> Any:
        if props is not None and member in props: return props[member]
        if prefer_method and (val := self._call_kde(path, iface, member)) is not _SENTINEL: return val
        if (prop_val := self._call_kde(path, _PROPS_IFACE, "Get", GLib.Variant("(ss)", (iface, member)))) is not _SENTINEL: return prop_val
        return self._call_kde(path, iface, member) if not prefer_method else _SENTINEL
    def _device_path(self, kde_id: str, suffix: str = "") -> str | None:
        return f"{_DAEMON_PATH}/devices/{clean_id}{suffix}" if (clean_id := _valid_segment(kde_id)) else None
    def is_available(self) -> bool:
        """Session D-Bus üzerinde `org.kde.kdeconnect` servisinin aktif olup olmadığını döner."""
        res = self._call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", (_KDE_BUS,)))
        return False if res is _SENTINEL else bool(res)
    def _cached_list(self) -> list[KdeDeviceState]:
        with self._lock: return list(self._last_devices.values()) if isinstance(self._last_devices, dict) else list(self._last_devices)

    def get_cached_device_state(self, kde_id: str) -> KdeDeviceState | None:
        """Son taramadan bellekte tutulan cihaz durumunu D-Bus çağrısı yapmadan döner."""
        if not (clean_id := _valid_segment(kde_id)): return None
        with self._lock:
            if isinstance(self._last_devices, dict): return self._last_devices.get(clean_id)
            return next((d for d in self._last_devices if d.device_id == clean_id), None)

    def get_device_state(self, kde_id: str) -> KdeDeviceState | None:
        """Tek bir KDE Connect cihazının durum, eklenti ve pil bilgilerini okur."""
        if (dev_path := self._device_path(kde_id)) is None: return None
        clean_id, props = kde_id.strip(), self._get_all_props(dev_path, _DEVICE_IFACE)
        vals = {k: self._read_member(dev_path, _DEVICE_IFACE, k, props) for k in ("name", "type", "isReachable", "isPaired")}
        plugins_val = self._read_member(dev_path, _DEVICE_IFACE, "loadedPlugins", props, prefer_method=True)
        if props is None and plugins_val is _SENTINEL and all(v is _SENTINEL for v in vals.values()): return None
        plugins = tuple(str(p) for p in plugins_val) if isinstance(plugins_val, (list, tuple)) else ()
        battery_level, is_charging = None, False
        if not plugins or "kdeconnect_battery" in plugins:
            bat_path, bat_iface = f"{dev_path}/battery", f"{_DEVICE_IFACE}.battery"
            bat_props = self._get_all_props(bat_path, bat_iface)
            charge_val, charging_val = self._read_member(bat_path, bat_iface, "charge", bat_props), self._read_member(bat_path, bat_iface, "isCharging", bat_props)
            if isinstance(charge_val, (int, float)) and not isinstance(charge_val, bool) and int(charge_val) >= 0: battery_level = int(charge_val)
            is_charging = False if charging_val is _SENTINEL else bool(charging_val)
        state = KdeDeviceState(
            clean_id, clean_id if vals["name"] in (_SENTINEL, None, "") else str(vals["name"]),
            "phone" if vals["type"] in (_SENTINEL, None, "") else str(vals["type"]),
            False if vals["isReachable"] is _SENTINEL else bool(vals["isReachable"]),
            False if vals["isPaired"] is _SENTINEL else bool(vals["isPaired"]), battery_level, is_charging, plugins,
        )
        with self._lock:
            if isinstance(self._last_devices, dict): self._last_devices[clean_id] = state
        return state

    def scan_devices(self) -> list[KdeDeviceState]:
        """KDE Connect daemon üzerindeki tüm bilinen/ulaşılabilir cihazları tarar."""
        if not self.is_available():
            with self._lock: self._last_devices = {}
            return []
        self._any_timeout = False
        ids_raw = self._call_kde(_DAEMON_PATH, _DAEMON_IFACE, "devices", GLib.Variant("(bb)", (False, False)))
        if self._any_timeout: return self._cached_list()
        if not isinstance(ids_raw, (list, tuple)): return []
        devices: list[KdeDeviceState] = []
        for dev_id in ids_raw:
            self._any_timeout = False
            state = self.get_device_state(str(dev_id))
            if self._any_timeout: return self._cached_list() or devices
            if state is not None: devices.append(state)
        with self._lock: self._last_devices = {d.device_id: d for d in devices}
        return devices

    def scan_as_detected(self) -> list[DetectedDevice]:
        """Yalnızca ulaşılabilir ve mobil/tablet türündeki cihazları `DetectedDevice` olarak döner."""
        return [
            DetectedDevice((DeviceIdentity("kdeconnect_id", d.device_id),), d.name or d.device_id, "", "", frozenset({"wifi"}), d.is_paired, d.battery_level)
            for d in self.scan_devices() if d.is_reachable and _is_mobile_device_type(d.device_type)
        ]

    def list_paired_devices(self) -> list[BridgeDeviceInfo]:
        """`BridgeEngine` sözleşmesi gereği eşleştirilmiş cihaz özetlerini döner."""
        return [BridgeDeviceInfo(d.device_id, d.name or d.device_id, d.is_reachable, d.is_paired, d.battery_level) for d in self.scan_devices() if d.is_paired]

    def start_monitoring(self, on_change: Callable[[], None]) -> None:
        """KDE Connect D-Bus cihaz ekleme/kaldırma/görünürlük sinyallerine abone olur."""
        self.stop_monitoring()
        if self._bus is None and not self.is_available():
            launch_kdeconnectd()
        if (bus := self._get_bus()) is None:
            return
        def _on_signal(*_args: Any) -> None:
            try:
                on_change()
            except Exception:
                logger.exception("KDE Connect sinyal geri çağrısı hata verdi.")
        for signal_name in _DAEMON_SIGNALS:
            try:
                if (sub_id := bus.signal_subscribe(_KDE_BUS, _DAEMON_IFACE, signal_name, _DAEMON_PATH, None, Gio.DBusSignalFlags.NONE, _on_signal, None)):
                    self._sub_ids.append(int(sub_id))
            except Exception:
                logger.debug("D-Bus sinyaline abone olunamadı: %s", signal_name, exc_info=True)

    def stop_monitoring(self) -> None:
        """Aktif KDE Connect D-Bus sinyal aboneliklerini temizce kaldırır."""
        sub_ids, self._sub_ids = self._sub_ids, []
        if (bus := self._get_bus()) is None:
            return
        for sub_id in sub_ids:
            try:
                bus.signal_unsubscribe(sub_id)
            except Exception:
                logger.debug("D-Bus aboneliği kaldırılamadı: %s", sub_id, exc_info=True)

    def force_refresh(self) -> bool:
        """KDE Connect ağ keşfini (`forceOnNetworkChange`) asenkron olarak yeniden tetikler."""
        if (bus := self._get_bus()) is None:
            return False
        if callable(getattr(bus, "call", None)):
            try:
                bus.call(_KDE_BUS, _DAEMON_PATH, _DAEMON_IFACE, "forceOnNetworkChange", None, None, Gio.DBusCallFlags.NONE, self._timeout_ms, None, callback=None)
                return True
            except Exception:
                logger.debug("Asenkron forceOnNetworkChange çağrısı başarısız.", exc_info=True)
                return False
        return self._call_kde(_DAEMON_PATH, _DAEMON_IFACE, "forceOnNetworkChange") is not _SENTINEL

    def get_custom_device_ips(self) -> list[str]:
        """KDE Connect daemon `customDevices` IP/sunucu listesini döner."""
        res = self._call_kde(_DAEMON_PATH, _PROPS_IFACE, "Get", GLib.Variant("(ss)", (_DAEMON_IFACE, "customDevices")))
        return [str(item).strip() for item in res if str(item).strip()] if isinstance(res, (list, tuple)) else []

    def add_custom_device_ip(self, ip_address: str) -> bool:
        """Doğrulanmış IP/sunucuyu `customDevices` listesine ekleyip ağ keşfini tetikler."""
        if not (cleaned := _valid_host_or_ip(ip_address)):
            return False
        current = self.get_custom_device_ips()
        if cleaned not in current:
            variant = GLib.Variant("(ssv)", (_DAEMON_IFACE, "customDevices", GLib.Variant("as", [*current, cleaned])))
            if self._call_kde(_DAEMON_PATH, _PROPS_IFACE, "Set", variant) is _SENTINEL:
                return False
        self.force_refresh()
        return True

    def _call_device_bool(self, kde_id: str, suffix: str, iface: str, method: str, params: GLib.Variant | None = None) -> bool:
        if (path := self._device_path(kde_id, suffix)) is None:
            return False
        res = self._call_kde(path, iface, method, params)
        return False if res is _SENTINEL else (res if isinstance(res, bool) else True)

    def has_incoming_pair_request(self, kde_id: str) -> bool:
        """Hedef cihazdan gelen bekleyen KDE Connect eşleştirme isteği olup olmadığını döner."""
        if (dev_path := self._device_path(kde_id)) is None:
            return False
        for member in ("isPairRequestedByPeer", "hasPairingRequests"):
            val = self._read_member(dev_path, _DEVICE_IFACE, member)
            if val is not _SENTINEL and val is not None:
                return bool(val)
        return False

    def request_pairing(self, kde_id: str) -> bool:
        """Hedef cihaza KDE Connect eşleştirme isteği gönderir."""
        return self._call_device_bool(kde_id, "", _DEVICE_IFACE, "requestPairing")
    def accept_pairing(self, kde_id: str) -> bool:
        """Gelen KDE Connect eşleştirme isteğini kabul eder."""
        return self._call_device_bool(kde_id, "", _DEVICE_IFACE, "acceptPairing")
    def unpair(self, kde_id: str) -> bool:
        """Hedef cihazın KDE Connect eşleştirmesini kaldırır."""
        return self._call_device_bool(kde_id, "", _DEVICE_IFACE, "unpair")
    def ring_device(self, kde_id: str) -> bool:
        """Telefonumu Bul eklentisi üzerinden cihazı çaldırır."""
        return self._call_device_bool(kde_id, "/findmyphone", f"{_DEVICE_IFACE}.findmyphone", "ring")
    def send_ping(self, kde_id: str, message: str = "") -> bool:
        """Cihaza ping veya özel mesajlı ping gönderir."""
        return self._call_device_bool(kde_id, "/ping", f"{_DEVICE_IFACE}.ping", "sendPing", GLib.Variant("(s)", (message,)))
    def share_url(self, kde_id: str, url: str) -> bool:
        """Cihaza URL veya `file://` dosya paylaşır."""
        return bool(c := url.strip()) and self._call_device_bool(kde_id, "/share", f"{_DEVICE_IFACE}.share", "shareUrl", GLib.Variant("(s)", (c,)))
    def share_file(self, kde_id: str, file_path: Path | str) -> bool:
        """Yerel dosyayı `file://` URI'sine çevirip cihaza gönderir."""
        return bool(raw := str(file_path).strip()) and self.share_url(kde_id, raw if raw.startswith("file://") else Path(raw).expanduser().resolve().as_uri())
    def share_text(self, kde_id: str, text: str) -> bool:
        """Cihaza düz metin paylaşır."""
        return self._call_device_bool(kde_id, "/share", f"{_DEVICE_IFACE}.share", "shareText", GLib.Variant("(s)", (text,)))
    def send_clipboard(self, kde_id: str) -> bool:
        """Bilgisayar panosunun içeriğini cihaza gönderir."""
        return self._call_device_bool(kde_id, "/clipboard", f"{_DEVICE_IFACE}.clipboard", "sendClipboard")

    def list_notifications(self, kde_id: str) -> list[KdeNotification]:
        """Cihazdaki aktif KDE Connect bildirimlerini listeler."""
        notif_root = self._device_path(kde_id, "/notifications")
        notifs_iface, item_iface = f"{_DEVICE_IFACE}.notifications", f"{_DEVICE_IFACE}.notifications.notification"
        ids_raw = self._call_kde(notif_root, notifs_iface, "activeNotifications") if notif_root else None
        if not isinstance(ids_raw, (list, tuple)):
            return []
        items: list[KdeNotification] = []
        for raw_nid in ids_raw:
            if not (nid := _valid_segment(str(raw_nid))):
                continue
            item_path, props = f"{notif_root}/{nid}", self._get_all_props(f"{notif_root}/{nid}", item_iface)
            v = {k: self._read_member(item_path, item_iface, k, props) for k in ("appName", "title", "text", "replyId", "silent")}
            s = lambda key: "" if v[key] in (_SENTINEL, None) else str(v[key])
            items.append(KdeNotification(nid, s("appName"), s("title"), s("text"), s("replyId"), False if v["silent"] is _SENTINEL else bool(v["silent"])))
        return items

    def dismiss_notification(self, kde_id: str, notification_id: str) -> bool:
        """Belirtilen aktif bildirimi telefondan kapatır."""
        return bool(nid := _valid_segment(notification_id)) and self._call_device_bool(kde_id, f"/notifications/{nid}", f"{_DEVICE_IFACE}.notifications.notification", "dismiss")
    def reply_notification(self, kde_id: str, reply_id: str, message: str) -> bool:
        """Yanıtlanabilir bir bildirime hızlı yanıt gönderir."""
        return bool(rid := reply_id.strip()) and self._call_device_bool(kde_id, "/notifications", f"{_DEVICE_IFACE}.notifications", "sendReply", GLib.Variant("(ss)", (rid, message)))
    def ensure_sftp_mounted(self, kde_id: str, *, auto_mount: bool = True) -> Path | None:
        """Cihazın SFTP dosya sistemini gerekirse bağlayıp yerel mount yolunu döner."""
        sftp_path, sftp_iface = self._device_path(kde_id, "/sftp"), f"{_DEVICE_IFACE}.sftp"
        if sftp_path is None or (mounted := self._read_member(sftp_path, sftp_iface, "isMounted", prefer_method=True)) is _SENTINEL:
            return None
        if not bool(mounted):
            if not auto_mount or (mount_ok := self._call_kde(sftp_path, sftp_iface, "mountAndWait")) is _SENTINEL or not bool(mount_ok):
                return None
        point = self._read_member(sftp_path, sftp_iface, "mountPoint", prefer_method=True)
        return Path(point.strip()) if isinstance(point, str) and point.strip() else None
    def get_connectivity_report(self, kde_id: str) -> tuple[int | None, str]:
        """Cihazın hücresel sinyal gücünü (0-4) ve şebeke türünü (5G/4G vb.) döner."""
        if not (clean_id := _valid_segment(kde_id)) or (bus := self._get_bus()) is None:
            return None, ""
        return read_dbus_connectivity(bus, clean_id, self._timeout_ms)
    def get_storage_info(self, kde_id: str, *, auto_mount: bool = True) -> DeviceStorageInfo | None:
        """SFTP ile bağlanan cihazın depolama kullanım bilgisini döner."""
        return read_sftp_storage_info(self.ensure_sftp_mounted(kde_id, auto_mount=auto_mount))
    def send_sms(self, kde_id: str, phone_number: str, message: str) -> tuple[bool, str]:
        """`kdeconnect-cli` aracılığıyla telefondan SMS gönderir."""
        return (False, "Geçerli bir cihaz kimliği belirtilmedi.") if not (clean_id := _valid_segment(kde_id)) else send_kde_sms(clean_id, phone_number, message)
    def export_contacts_vcf(self, kde_id: str, output_path: Path) -> tuple[bool, str]:
        """KDE Connect vCard önbelleğini tek bir UTF-8 `.vcf` dosyasına aktarır."""
        return (False, "Geçerli bir cihaz kimliği belirtilmedi.") if not (clean_id := _valid_segment(kde_id)) else export_kde_contacts_vcf(clean_id, output_path)

__all__ = ["KdeConnectBridge", "KdeDeviceState", "KdeNotification"]
