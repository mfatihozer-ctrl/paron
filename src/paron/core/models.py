"""Paron çekirdek veri modelleri ve sabit değer tanımları."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_LANGUAGES: frozenset[str] = frozenset({"tr", "en"})
VALID_TRANSPORTS: frozenset[str] = frozenset({"auto", "adb", "mtp", "wifi"})
VALID_DEDUP_MODES: frozenset[str] = frozenset({"skip_exact", "hardlink", "keep_all"})
VALID_IDENTITY_KINDS: frozenset[str] = frozenset(
    {"adb_serial", "usb_serial", "mtp_uri", "kdeconnect_id", "legacy_archive"}
)
VALID_CHANNELS: frozenset[str] = frozenset({"adb", "mtp", "usb", "wifi"})
VALID_WEBCAM_FACINGS: frozenset[str] = frozenset({"back", "front"})
VALID_WEBCAM_RESOLUTIONS: frozenset[str] = frozenset({"640x480", "1280x720", "1920x1080"})

DEFAULT_SOURCE_FOLDERS: tuple[str, ...] = (
    "DCIM/Camera",
    "Pictures/Screenshots",
    "Android/media/com.whatsapp/WhatsApp/Media",
    "Download",
    "Recordings",
)
DEFAULT_EXCLUDED_FOLDERS: tuple[str, ...] = (".thumbnails", "WhatsApp/Media/.Statuses")
DEFAULT_EXCLUDE_EXTENSIONS: tuple[str, ...] = (".tmp", ".part", ".nomedia")


def _default_backup_root_str() -> str:
    return str(Path.home() / "ParonArsiv")


@dataclass(frozen=True, slots=True)
class AppPreferences:
    """Genel uygulama davranış tercihleri."""

    close_to_tray: bool = True
    start_minimized: bool = False
    notifications_enabled: bool = True
    language: str = "tr"

    def to_dict(self) -> dict[str, Any]:
        return {
            "close_to_tray": self.close_to_tray,
            "start_minimized": self.start_minimized,
            "notifications_enabled": self.notifications_enabled,
            "language": self.language,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AppPreferences:
        d = cls()
        return cls(
            close_to_tray=bool(data.get("close_to_tray", d.close_to_tray)),
            start_minimized=bool(data.get("start_minimized", d.start_minimized)),
            notifications_enabled=bool(data.get("notifications_enabled", d.notifications_enabled)),
            language=str(data.get("language", d.language)),
        )


@dataclass(frozen=True, slots=True)
class ProfileSettings:
    """Cihaz bazlı özelleştirilebilir yedekleme, boşaltma ve köprü politikası."""

    backup_root: str = field(default_factory=_default_backup_root_str)
    folder_template: str = "{device}/{year}/{month}"
    source_folders: list[str] = field(default_factory=lambda: list(DEFAULT_SOURCE_FOLDERS))
    excluded_folders: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_FOLDERS))
    include_extensions: list[str] = field(default_factory=list)
    exclude_extensions: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_EXTENSIONS))
    preferred_transport: str = "auto"
    auto_backup_on_connect: bool = False
    dedup_mode: str = "skip_exact"
    near_duplicate_check: bool = True
    offload_after_backup: bool = False
    offload_keep_recent_days: int = 30
    scrcpy_turn_screen_off: bool = False
    scrcpy_max_size: int = 0
    scrcpy_audio_enabled: bool = True
    clipboard_sync_enabled: bool = True
    notification_sync_enabled: bool = True
    webcam_camera_facing: str = "back"
    webcam_resolution: str = "1280x720"
    webcam_video_device: str = ""

    @classmethod
    def default(cls, backup_root: str | None = None) -> ProfileSettings:
        """Dayatmayan ürün varsayılanlarıyla bir `ProfileSettings` örneği döner."""
        return cls(backup_root=str(backup_root) if backup_root is not None else _default_backup_root_str())

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_root": self.backup_root,
            "folder_template": self.folder_template,
            "source_folders": list(self.source_folders),
            "excluded_folders": list(self.excluded_folders),
            "include_extensions": list(self.include_extensions),
            "exclude_extensions": list(self.exclude_extensions),
            "preferred_transport": self.preferred_transport,
            "auto_backup_on_connect": self.auto_backup_on_connect,
            "dedup_mode": self.dedup_mode,
            "near_duplicate_check": self.near_duplicate_check,
            "offload_after_backup": self.offload_after_backup,
            "offload_keep_recent_days": self.offload_keep_recent_days,
            "scrcpy_turn_screen_off": self.scrcpy_turn_screen_off,
            "scrcpy_max_size": self.scrcpy_max_size,
            "scrcpy_audio_enabled": self.scrcpy_audio_enabled,
            "clipboard_sync_enabled": self.clipboard_sync_enabled,
            "notification_sync_enabled": self.notification_sync_enabled,
            "webcam_camera_facing": self.webcam_camera_facing,
            "webcam_resolution": self.webcam_resolution,
            "webcam_video_device": self.webcam_video_device,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], backup_root: str | None = None) -> ProfileSettings:
        d = cls.default(backup_root=backup_root)
        raw_vdev = data.get("webcam_video_device", d.webcam_video_device)
        return cls(
            backup_root=str(data.get("backup_root", d.backup_root)),
            folder_template=str(data.get("folder_template", d.folder_template)),
            source_folders=list(data.get("source_folders", d.source_folders)),
            excluded_folders=list(data.get("excluded_folders", d.excluded_folders)),
            include_extensions=list(data.get("include_extensions", d.include_extensions)),
            exclude_extensions=list(data.get("exclude_extensions", d.exclude_extensions)),
            preferred_transport=str(data.get("preferred_transport", d.preferred_transport)),
            auto_backup_on_connect=bool(data.get("auto_backup_on_connect", d.auto_backup_on_connect)),
            dedup_mode=str(data.get("dedup_mode", d.dedup_mode)),
            near_duplicate_check=bool(data.get("near_duplicate_check", d.near_duplicate_check)),
            offload_after_backup=bool(data.get("offload_after_backup", d.offload_after_backup)),
            offload_keep_recent_days=int(data.get("offload_keep_recent_days", d.offload_keep_recent_days)),
            scrcpy_turn_screen_off=bool(data.get("scrcpy_turn_screen_off", d.scrcpy_turn_screen_off)),
            scrcpy_max_size=int(data.get("scrcpy_max_size", d.scrcpy_max_size)),
            scrcpy_audio_enabled=bool(data.get("scrcpy_audio_enabled", d.scrcpy_audio_enabled)),
            clipboard_sync_enabled=bool(data.get("clipboard_sync_enabled", d.clipboard_sync_enabled)),
            notification_sync_enabled=bool(data.get("notification_sync_enabled", d.notification_sync_enabled)),
            webcam_camera_facing=str(data.get("webcam_camera_facing", d.webcam_camera_facing)),
            webcam_resolution=str(data.get("webcam_resolution", d.webcam_resolution)),
            webcam_video_device="" if raw_vdev is None else str(raw_vdev),
        )


@dataclass(frozen=True, slots=True)
class ResolvedProfile:
    """Genel varsayılan + cihaz override birleşimiyle çözümlenmiş profil."""

    settings: ProfileSettings
    overridden_keys: frozenset[str] = frozenset()

    def is_overridden(self, key: str) -> bool:
        """Verilen anahtarın bu cihaz için geçersiz kılınıp kılınmadığını döner."""
        return key in self.overridden_keys

    def to_dict(self) -> dict[str, Any]:
        return {"settings": self.settings.to_dict(), "overridden_keys": sorted(self.overridden_keys)}


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    """Bir fiziksel cihaza ait taşıma/protokol kimliği."""

    kind: str
    value: str
    first_seen_at: str | None = None
    last_seen_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "value": self.value,
            "first_seen_at": self.first_seen_at,
            "last_seen_at": self.last_seen_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DeviceIdentity:
        return cls(
            kind=str(data["kind"]),
            value=str(data["value"]),
            first_seen_at=data.get("first_seen_at"),
            last_seen_at=data.get("last_seen_at"),
        )


def _coerce_identities(raw: Any) -> tuple[DeviceIdentity, ...]:
    return tuple(
        item if isinstance(item, DeviceIdentity) else DeviceIdentity.from_dict(item)
        for item in raw
    )


@dataclass(frozen=True, slots=True)
class DeviceRecord:
    """Veritabanında kayıtlı tanınan cihaz kaydı."""

    id: str
    display_name: str
    manufacturer: str = ""
    model: str = ""
    trusted: bool = True
    created_at: str = ""
    last_seen_at: str | None = None
    notes: str = ""
    identities: tuple[DeviceIdentity, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "trusted": self.trusted,
            "created_at": self.created_at,
            "last_seen_at": self.last_seen_at,
            "notes": self.notes,
            "identities": [item.to_dict() for item in self.identities],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DeviceRecord:
        return cls(
            id=str(data["id"]),
            display_name=str(data["display_name"]),
            manufacturer=str(data.get("manufacturer", "")),
            model=str(data.get("model", "")),
            trusted=bool(data.get("trusted", True)),
            created_at=str(data.get("created_at", "")),
            last_seen_at=data.get("last_seen_at"),
            notes=str(data.get("notes", "")),
            identities=_coerce_identities(data.get("identities", ())),
        )


@dataclass(frozen=True, slots=True)
class DetectedDevice:
    """Sistemde (USB/ADB/MTP/Wi-Fi) anlık olarak algılanan cihaz."""

    identities: tuple[DeviceIdentity, ...]
    suggested_name: str
    manufacturer: str = ""
    model: str = ""
    channels: frozenset[str] = frozenset()
    adb_authorized: bool = True
    battery_level: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "identities": [item.to_dict() for item in self.identities],
            "suggested_name": self.suggested_name,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "channels": sorted(self.channels),
            "adb_authorized": self.adb_authorized,
            "battery_level": self.battery_level,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DetectedDevice:
        return cls(
            identities=_coerce_identities(data.get("identities", ())),
            suggested_name=str(data.get("suggested_name", "")),
            manufacturer=str(data.get("manufacturer", "")),
            model=str(data.get("model", "")),
            channels=frozenset(str(ch) for ch in data.get("channels", ())),
            adb_authorized=bool(data.get("adb_authorized", True)),
            battery_level=data.get("battery_level"),
        )


@dataclass(frozen=True, slots=True)
class ConnectedDevice:
    """Veritabanındaki tanınan cihaz ile anlık algılanan bağlantının birleşimi."""

    device: DeviceRecord
    detected: DetectedDevice

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device.to_dict(), "detected": self.detected.to_dict()}


@dataclass(frozen=True, slots=True)
class DeviceSnapshot:
    """Anlık cihaz görünümü: bağlı tanınanlar, çevrimdışı tanınanlar ve misafirler."""

    trusted_connected: tuple[ConnectedDevice, ...] = ()
    trusted_offline: tuple[DeviceRecord, ...] = ()
    guest_detected: tuple[DetectedDevice, ...] = ()

    @property
    def connected_count(self) -> int:
        """Şu anda bağlı olan tanınan cihaz sayısını döner."""
        return len(self.trusted_connected)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trusted_connected": [item.to_dict() for item in self.trusted_connected],
            "trusted_offline": [item.to_dict() for item in self.trusted_offline],
            "guest_detected": [item.to_dict() for item in self.guest_detected],
            "connected_count": self.connected_count,
        }


__all__ = [
    "AppPreferences",
    "ConnectedDevice",
    "DEFAULT_EXCLUDED_FOLDERS",
    "DEFAULT_EXCLUDE_EXTENSIONS",
    "DEFAULT_SOURCE_FOLDERS",
    "DetectedDevice",
    "DeviceIdentity",
    "DeviceRecord",
    "DeviceSnapshot",
    "ProfileSettings",
    "ResolvedProfile",
    "VALID_CHANNELS",
    "VALID_DEDUP_MODES",
    "VALID_IDENTITY_KINDS",
    "VALID_LANGUAGES",
    "VALID_TRANSPORTS",
    "VALID_WEBCAM_FACINGS",
    "VALID_WEBCAM_RESOLUTIONS",
]
