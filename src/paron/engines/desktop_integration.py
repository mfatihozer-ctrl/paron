"""Dosya yöneticisi (KDE Dolphin ve GNOME Files/Nautilus) sağ tık menü entegrasyonu."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from paron.core.paths import resolve_logo_path

_APP_DESKTOP_REL_PATH = Path(".local/share/applications/org.paron.App.desktop")
_DOLPHIN_REL_PATH = Path(".local/share/kio/servicemenus/paron-send.desktop")
_NAUTILUS_REL_PATH = Path(".local/share/nautilus/scripts/Paron ile Gönder")


@dataclass(frozen=True)
class IntegrationStatus:
    """Kullanıcı ev dizinindeki sağ tık menüsü kurulum durumu."""

    dolphin_installed: bool
    nautilus_installed: bool
    dolphin_path: Path
    nautilus_path: Path


def _resolve_home_dir(home_dir: Path | None = None) -> Path:
    return (home_dir if home_dir is not None else Path.home()).expanduser()


def _quote_arg(value: str) -> str:
    """Hem XDG `.desktop` Exec hem POSIX sh uyumlu argüman kaçışlaması yapar."""
    if value and all(ch.isalnum() or ch in "/._-:@" for ch in value):
        return value
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
    )
    return f'"{escaped}"'


def _resolve_exec_command(exec_cmd: str | None = None) -> str:
    if exec_cmd and exec_cmd.strip():
        return exec_cmd.strip()

    if shutil.which("paron"):
        return "paron"

    src_dir = Path(__file__).resolve().parents[2]
    return f"env PYTHONPATH={_quote_arg(str(src_dir))} {_quote_arg(sys.executable)} -m paron"


def _build_dolphin_desktop(command: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Service\n"
        "MimeType=application/octet-stream;all/allfiles;\n"
        "Actions=SendToPhone;\n"
        "X-KDE-Priority=TopLevel\n"
        "\n"
        "[Desktop Action SendToPhone]\n"
        "Name=Paron ile Telefona Gönder\n"
        "Icon=org.paron.App\n"
        f"Exec={command} --send %F\n"
    )


def _build_nautilus_script(command: str) -> str:
    return (
        "#!/bin/sh\n"
        "set -eu\n"
        "\n"
        'if [ -n "${NAUTILUS_SCRIPT_SELECTED_FILE_PATHS:-}" ]; then\n'
        "    set -f\n"
        '    OLD_IFS="$IFS"\n'
        "    IFS='\n"
        "'\n"
        "    set --\n"
        "    for path in $NAUTILUS_SCRIPT_SELECTED_FILE_PATHS; do\n"
        '        [ -n "$path" ] && set -- "$@" "$path"\n'
        "    done\n"
        '    IFS="$OLD_IFS"\n'
        "    set +f\n"
        "fi\n"
        "\n"
        'if [ "$#" -gt 0 ]; then\n'
        f'    exec {command} --send "$@"\n'
        "fi\n"
    )


def get_integration_status(home_dir: Path | None = None) -> IntegrationStatus:
    """Kullanıcı ev dizininde Dolphin ve Nautilus entegrasyon durumunu döndürür."""
    home = _resolve_home_dir(home_dir)
    dolphin_path = home / _DOLPHIN_REL_PATH
    nautilus_path = home / _NAUTILUS_REL_PATH
    return IntegrationStatus(
        dolphin_installed=dolphin_path.is_file(),
        nautilus_installed=nautilus_path.is_file(),
        dolphin_path=dolphin_path,
        nautilus_path=nautilus_path,
    )


def install_file_manager_menus(
    home_dir: Path | None = None,
    exec_cmd: str | None = None,
) -> IntegrationStatus:
    """KDE Dolphin ve GNOME Files (Nautilus) sağ tık menülerini kullanıcı dizinine kurar."""
    status = get_integration_status(home_dir)
    command = _resolve_exec_command(exec_cmd)

    files_to_write = (
        (status.dolphin_path, _build_dolphin_desktop(command)),
        (status.nautilus_path, _build_nautilus_script(command)),
    )
    for target_path, content in files_to_write:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(content, encoding="utf-8")
        os.chmod(target_path, 0o755)

    return get_integration_status(home_dir)


def uninstall_file_manager_menus(home_dir: Path | None = None) -> IntegrationStatus:
    """Kurulu Dolphin ve Nautilus sağ tık menü dosyalarını güvenle kaldırır."""
    status = get_integration_status(home_dir)
    for target_path in (status.dolphin_path, status.nautilus_path):
        if target_path.is_file() or target_path.is_symlink():
            target_path.unlink()
    return get_integration_status(home_dir)


def _build_wayland_app_desktop(command: str, icon_value: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Paron\n"
        "GenericName=Telefon Köprüsü ve Yedekleme Yöneticisi\n"
        "GenericName[en]=Phone Bridge and Backup Manager\n"
        "Comment=Pardus ve Android cihazlarınız için akıllı yedekleme, arşiv yönetimi ve canlı telefon köprüsü\n"
        "Comment[en]=Smart backup, archive management and live phone bridge for Pardus and Android\n"
        f"Exec={command}\n"
        f"Icon={icon_value}\n"
        "StartupWMClass=org.paron.App\n"
        "Terminal=false\n"
        "NoDisplay=false\n"
        "Categories=Utility;System;FileTools;\n"
        "StartupNotify=true\n"
    )


def ensure_wayland_app_desktop(
    home_dir: Path | None = None,
    exec_cmd: str | None = None,
) -> Path:
    """Wayland/X11 görev çubuğunun `org.paron.App` ikonu eşleştirmesi için `.desktop` dosyası yazar."""
    home = _resolve_home_dir(home_dir)
    target_path = home / _APP_DESKTOP_REL_PATH
    command = _resolve_exec_command(exec_cmd)
    logo_path = resolve_logo_path()
    icon_value = str(logo_path) if logo_path is not None else "org.paron.App"
    content = _build_wayland_app_desktop(command, icon_value)

    if target_path.is_file():
        try:
            if target_path.read_text(encoding="utf-8") == content:
                return target_path
        except OSError:
            pass

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(content, encoding="utf-8")
    return target_path
