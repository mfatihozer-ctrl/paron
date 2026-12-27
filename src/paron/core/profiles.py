"""Genel uygulama tercihleri ve cihaz bazlı miras/override profil motoru."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import fields
from pathlib import Path
from typing import Any

from paron.core.db import Database, utc_now_iso
from paron.core.models import (
    VALID_DEDUP_MODES,
    VALID_LANGUAGES,
    VALID_TRANSPORTS,
    VALID_WEBCAM_FACINGS,
    VALID_WEBCAM_RESOLUTIONS,
    AppPreferences,
    ProfileSettings,
    ResolvedProfile,
)

_PREF_KEYS: frozenset[str] = frozenset({f.name for f in fields(AppPreferences)})
_PROFILE_KEYS: frozenset[str] = frozenset({f.name for f in fields(ProfileSettings)})
_PROFILE_BOOL_KEYS: frozenset[str] = frozenset(
    {
        "auto_backup_on_connect",
        "near_duplicate_check",
        "offload_after_backup",
        "scrcpy_turn_screen_off",
        "scrcpy_audio_enabled",
        "clipboard_sync_enabled",
        "notification_sync_enabled",
    }
)
_PROFILE_INT_KEYS: frozenset[str] = frozenset(
    {"offload_keep_recent_days", "scrcpy_max_size"}
)
_PROFILE_LIST_KEYS: frozenset[str] = frozenset(
    {
        "source_folders",
        "excluded_folders",
        "include_extensions",
        "exclude_extensions",
    }
)
_PROFILE_ENUMS: dict[str, frozenset[str]] = {
    "preferred_transport": VALID_TRANSPORTS,
    "dedup_mode": VALID_DEDUP_MODES,
    "webcam_camera_facing": VALID_WEBCAM_FACINGS,
    "webcam_resolution": VALID_WEBCAM_RESOLUTIONS,
}


def _validate_bool(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{key}' alanı bool olmalıdır.")
    return value


def _validate_non_empty_str(key: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{key}' alanı boş olmayan bir metin olmalıdır.")
    return value.strip()


def _validate_str_list(key: str, value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"'{key}' alanı metin listesi olmalıdır.")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"'{key}' içindeki her öğe boş olmayan metin olmalıdır.")
        normalized.append(item.strip())
    return normalized


def _validate_preference_field(key: str, value: Any) -> Any:
    if key not in _PREF_KEYS:
        raise ValueError(f"Bilinmeyen uygulama tercihi anahtarı: '{key}'")
    if key == "language":
        if not isinstance(value, str) or value not in VALID_LANGUAGES:
            allowed = ", ".join(sorted(VALID_LANGUAGES))
            raise ValueError(f"Geçersiz dil değeri '{value}'. İzin verilenler: {allowed}")
        return value
    return _validate_bool(key, value)


def _validate_webcam_video_device(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("'webcam_video_device' alanı metin olmalıdır.")
    cleaned = value.strip()
    if not cleaned:
        return ""
    suffix = cleaned[len("/dev/video"):]
    if not cleaned.startswith("/dev/video") or not suffix or "/" in suffix or any(ch.isspace() for ch in cleaned):
        raise ValueError("'webcam_video_device' alanı boş veya '/dev/video...' ile başlayan geçerli bir yol olmalıdır.")
    return cleaned


def _validate_profile_field(key: str, value: Any) -> Any:
    if key not in _PROFILE_KEYS:
        raise ValueError(f"Bilinmeyen profil anahtarı: '{key}'")
    if key in _PROFILE_BOOL_KEYS:
        return _validate_bool(key, value)
    if key in _PROFILE_INT_KEYS:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"'{key}' alanı 0 veya büyük bir tam sayı olmalıdır.")
        return value
    if key in _PROFILE_LIST_KEYS:
        return _validate_str_list(key, value)
    if key in _PROFILE_ENUMS:
        allowed = _PROFILE_ENUMS[key]
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(
                f"'{key}' için geçersiz değer '{value}'. "
                f"İzin verilenler: {', '.join(sorted(allowed))}"
            )
        return value
    if key == "webcam_video_device":
        return _validate_webcam_video_device(value)
    return _validate_non_empty_str(key, value)


class ProfileService:
    """Genel tercihleri, varsayılan profili ve cihaz override kurallarını yönetir."""

    def __init__(
        self,
        db: Database,
        default_backup_root: str | Path | None = None,
    ) -> None:
        self._db = db
        self._default_backup_root = (
            str(default_backup_root) if default_backup_root is not None else None
        )

    def _read_setting(self, key: str) -> Any | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?;",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["value_json"])

    def _write_settings(self, items: Mapping[str, Any]) -> None:
        now = utc_now_iso()
        with self._db.transaction() as conn:
            for key, value in items.items():
                conn.execute(
                    "INSERT INTO app_settings(key, value_json, updated_at) "
                    "VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET "
                    "value_json = excluded.value_json, "
                    "updated_at = excluded.updated_at;",
                    (key, json.dumps(value, ensure_ascii=False), now),
                )

    def _ensure_device_exists(self, device_id: str) -> None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM devices WHERE id = ?;",
                (device_id,),
            ).fetchone()
        if row is None:
            raise ValueError(f"Kayıtlı cihaz bulunamadı: '{device_id}'")

    def get_app_preferences(self) -> AppPreferences:
        """Veritabanındaki genel uygulama tercihlerini varsayılanlarla tamamlayarak döner."""
        defaults = AppPreferences().to_dict()
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT key, value_json FROM app_settings "
                "WHERE key IN ('close_to_tray', 'start_minimized', 'notifications_enabled', 'language');"
            ).fetchall()
        merged = dict(defaults)
        for row in rows:
            merged[row["key"]] = json.loads(row["value_json"])
        return AppPreferences.from_dict(merged)

    def update_app_preferences(
        self,
        preferences: AppPreferences | Mapping[str, Any] | None = None,
        **changes: Any,
    ) -> AppPreferences:
        """Genel uygulama tercihlerini doğrular ve veritabanına kaydeder."""
        current = self.get_app_preferences().to_dict()
        incoming: dict[str, Any] = {}
        if isinstance(preferences, AppPreferences):
            incoming.update(preferences.to_dict())
        elif isinstance(preferences, Mapping):
            incoming.update(preferences)
        elif preferences is not None:
            raise ValueError("preferences parametresi AppPreferences veya dict olmalıdır.")
        incoming.update(changes)

        validated: dict[str, Any] = {}
        for key, value in incoming.items():
            validated[key] = _validate_preference_field(key, value)

        current.update(validated)
        self._write_settings(current)
        return AppPreferences.from_dict(current)

    def get_default_profile(self) -> ProfileSettings:
        """Genel varsayılan profil şablonunu döner."""
        base = ProfileSettings.default(backup_root=self._default_backup_root).to_dict()
        stored_root = self._read_setting("default_backup_root")
        if isinstance(stored_root, str) and stored_root.strip():
            base["backup_root"] = stored_root
        stored_profile = self._read_setting("default_profile")
        if isinstance(stored_profile, Mapping):
            for key, value in stored_profile.items():
                if key in _PROFILE_KEYS:
                    base[key] = value
        return ProfileSettings.from_dict(base, backup_root=self._default_backup_root)

    def update_default_profile(
        self,
        profile: ProfileSettings | Mapping[str, Any] | None = None,
        **changes: Any,
    ) -> ProfileSettings:
        """Genel varsayılan profil şablonunu doğrular ve günceller."""
        current = self.get_default_profile().to_dict()
        incoming: dict[str, Any] = {}
        if isinstance(profile, ProfileSettings):
            incoming.update(profile.to_dict())
        elif isinstance(profile, Mapping):
            incoming.update(profile)
        elif profile is not None:
            raise ValueError("profile parametresi ProfileSettings veya dict olmalıdır.")
        incoming.update(changes)

        for key, value in incoming.items():
            current[key] = _validate_profile_field(key, value)

        self._write_settings(
            {
                "default_profile": current,
                "default_backup_root": current["backup_root"],
            }
        )
        return ProfileSettings.from_dict(current, backup_root=self._default_backup_root)

    def get_device_overrides(self, device_id: str) -> dict[str, Any]:
        """Belirtilen cihaz için yalnızca geçersiz kılınmış anahtarları döner."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT overrides_json FROM device_profiles WHERE device_id = ?;",
                (device_id,),
            ).fetchone()
        if row is None:
            return {}
        raw = json.loads(row["overrides_json"])
        if not isinstance(raw, dict):
            return {}
        return {k: v for k, v in raw.items() if k in _PROFILE_KEYS}

    def get_effective_profile(self, device_id: str) -> ResolvedProfile:
        """Genel varsayılan profili cihaz override sözlüğü ile birleştirerek çözümler."""
        default_dict = self.get_default_profile().to_dict()
        overrides = self.get_device_overrides(device_id)
        merged = dict(default_dict)
        merged.update(overrides)
        settings = ProfileSettings.from_dict(merged, backup_root=self._default_backup_root)
        return ResolvedProfile(
            settings=settings,
            overridden_keys=frozenset(overrides.keys()),
        )

    def _save_device_overrides(self, device_id: str, overrides: dict[str, Any]) -> None:
        now = utc_now_iso()
        payload = json.dumps(overrides, ensure_ascii=False)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO device_profiles(device_id, overrides_json, updated_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(device_id) DO UPDATE SET "
                "overrides_json = excluded.overrides_json, "
                "updated_at = excluded.updated_at;",
                (device_id, payload, now),
            )

    def set_device_override(
        self,
        device_id: str,
        key: str,
        value: Any,
    ) -> ResolvedProfile:
        """Tek bir profil alanını cihaz özelinde geçersiz kılar."""
        clean_value = _validate_profile_field(key, value)
        self._ensure_device_exists(device_id)
        overrides = self.get_device_overrides(device_id)
        overrides[key] = clean_value
        self._save_device_overrides(device_id, overrides)
        return self.get_effective_profile(device_id)

    def reset_device_override(self, device_id: str, key: str) -> ResolvedProfile:
        """Belirtilen alanın cihaz özel geçersiz kılmasını kaldırıp varsayılana döndürür."""
        if key not in _PROFILE_KEYS:
            raise ValueError(f"Bilinmeyen profil anahtarı: '{key}'")
        self._ensure_device_exists(device_id)
        overrides = self.get_device_overrides(device_id)
        if key in overrides:
            overrides.pop(key)
            self._save_device_overrides(device_id, overrides)
        return self.get_effective_profile(device_id)

    def reset_all_overrides(self, device_id: str) -> ResolvedProfile:
        """Cihazın tüm profil geçersiz kılmalarını sıfırlar."""
        self._ensure_device_exists(device_id)
        self._save_device_overrides(device_id, {})
        return self.get_effective_profile(device_id)


__all__ = ["ProfileService"]
