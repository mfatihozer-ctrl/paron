"""XDG standartlarına uygun uygulama dosya ve dizin yolları."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "paron"
DB_FILENAME = "paron.db"
BACKUP_DIR_NAME = "ParonArsiv"


def _xdg_dir(env_var: str, fallback: Path) -> Path:
    raw = os.environ.get(env_var, "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if candidate.is_absolute():
            return candidate / APP_DIR_NAME
    return fallback / APP_DIR_NAME


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Paron uygulamasının XDG veri, yapılandırma, önbellek ve yedek yolları."""

    data_dir: Path
    db_path: Path
    config_dir: Path
    cache_dir: Path
    default_backup_root: Path

    @classmethod
    def from_env(cls, base_override: Path | None = None) -> AppPaths:
        """Ortam değişkenlerinden veya testler için `base_override` kökünden yolları kurar."""
        if base_override is not None:
            root = Path(base_override).expanduser().resolve()
            data_dir = root / "data"
            return cls(
                data_dir=data_dir,
                db_path=data_dir / DB_FILENAME,
                config_dir=root / "config",
                cache_dir=root / "cache",
                default_backup_root=root / BACKUP_DIR_NAME,
            )

        home = Path.home()
        data_dir = _xdg_dir("XDG_DATA_HOME", home / ".local" / "share")
        config_dir = _xdg_dir("XDG_CONFIG_HOME", home / ".config")
        cache_dir = _xdg_dir("XDG_CACHE_HOME", home / ".cache")
        return cls(
            data_dir=data_dir,
            db_path=data_dir / DB_FILENAME,
            config_dir=config_dir,
            cache_dir=cache_dir,
            default_backup_root=home / BACKUP_DIR_NAME,
        )

    def ensure_dirs(self, include_backup_root: bool = False) -> AppPaths:
        """Gerekli uygulama dizinlerini yoksa oluşturur."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if include_backup_root:
            self.default_backup_root.mkdir(parents=True, exist_ok=True)
        return self


def resolve_logo_path() -> Path | None:
    """Uygulama logosunun dosya sistemindeki ilk geçerli SVG yolunu döndürür."""
    project_root = Path(__file__).resolve().parents[3]
    candidates = (
        project_root / "assets" / "paron-logo.svg",
        project_root / "data" / "icons" / "hicolor" / "scalable" / "apps" / "org.paron.App.svg",
        Path("/usr/share/paron/assets/paron-logo.svg"),
        Path("/usr/share/icons/hicolor/scalable/apps/org.paron.App.svg"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_tray_icon_path() -> Path | None:
    """Sistem tepsisi ikonunun ilk geçerli SVG yolunu, yoksa uygulama logosunu döndürür."""
    project_root = Path(__file__).resolve().parents[3]
    candidates = (
        project_root / "assets" / "paron-tray.svg",
        Path("/usr/share/paron/assets/paron-tray.svg"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return resolve_logo_path()


__all__ = ["AppPaths", "resolve_logo_path", "resolve_tray_icon_path"]
