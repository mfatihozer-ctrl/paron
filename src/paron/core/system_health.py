"""Paron harici sistem araçları, GStreamer eklentileri ve çekirdek modülü sağlık denetimi."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from paron.engines.scrcpy_engine import detect_v4l2_devices, is_v4l2loopback_loaded
from paron.i18n import _

COMPONENT_KEYS: tuple[str, ...] = (
    "adb",
    "scrcpy",
    "gstreamer",
    "v4l2loopback",
    "kdeconnect",
    "gio",
)

_REQUIRED_GST: tuple[str, ...] = ("appsrc", "h264parse", "videoconvert", "gtksink")
_H264_DECODERS: tuple[str, ...] = ("avdec_h264", "vah264dec", "vaapih264dec", "nvh264dec")
_GST_ALL_PACKAGES: tuple[str, ...] = (
    "gir1.2-gstreamer-1.0",
    "gstreamer1.0-gtk3",
    "gstreamer1.0-libav",
    "gstreamer1.0-plugins-good",
    "gstreamer1.0-plugins-bad",
)
_V4L2_MODPROBE_CMD = (
    'sudo modprobe v4l2loopback devices=1 video_nr=10 card_label="Paron Webcam" exclusive_caps=1'
)
_V4L2_FULL_CMD = f"sudo apt update && sudo apt install -y v4l2loopback-dkms && {_V4L2_MODPROBE_CMD}"


@dataclass(frozen=True, slots=True)
class ComponentCheck:
    """Tek bir sistem bileşeninin kurulum, durum ve çözüm önerisi özeti."""

    key: str
    name: str
    available: bool
    optional: bool
    status_text: str
    purpose: str
    install_cmd: str
    extra_note: str = ""
    packages: tuple[str, ...] = ()


def _apt_install_cmd(packages: Sequence[str]) -> str:
    unique = tuple(dict.fromkeys(pkg for pkg in packages if pkg))
    if not unique:
        return ""
    return f"sudo apt update && sudo apt install -y {' '.join(unique)}"


def _default_gst_check() -> tuple[bool, tuple[str, ...]]:
    try:
        import gi

        gi.require_version("Gst", "1.0")
        from gi.repository import Gst

        Gst.init(None)
    except (ImportError, ValueError):
        return False, ("gi_gst",)

    missing = [elem for elem in _REQUIRED_GST if not Gst.ElementFactory.find(elem)]
    if not any(Gst.ElementFactory.find(dec) for dec in _H264_DECODERS):
        missing.append("h264_decoder")
    return len(missing) == 0, tuple(missing)


def _gst_packages_for_missing(missing: Sequence[str]) -> tuple[str, ...]:
    if not missing or "gi_gst" in missing:
        return _GST_ALL_PACKAGES
    pkgs: list[str] = []
    if "gtksink" in missing:
        pkgs.append("gstreamer1.0-gtk3")
    if "h264_decoder" in missing:
        pkgs.append("gstreamer1.0-libav")
    if "h264parse" in missing:
        pkgs.append("gstreamer1.0-plugins-bad")
    if "appsrc" in missing or "videoconvert" in missing:
        pkgs.append("gstreamer1.0-plugins-good")
    return tuple(dict.fromkeys(pkgs)) if pkgs else _GST_ALL_PACKAGES


def _default_modinfo(module: str) -> bool:
    modinfo_bin = shutil.which("modinfo")
    if modinfo_bin is None:
        for candidate in ("/sbin/modinfo", "/usr/sbin/modinfo"):
            if Path(candidate).is_file():
                modinfo_bin = candidate
                break
    if modinfo_bin is None:
        return False
    try:
        res = subprocess.run([modinfo_bin, module], capture_output=True, timeout=3.0, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def _check_v4l2loopback(
    v4l2_loaded_fn: Callable[[], bool],
    v4l2_devices_fn: Callable[[], list[str]],
    modinfo_fn: Callable[[str], bool],
) -> ComponentCheck:
    loaded = bool(v4l2_loaded_fn())
    devices = v4l2_devices_fn()
    note = _(
        "Secure Boot açık sistemlerde çekirdek modülü için ek imza onayı gerekebilir. "
        "Kalıcı yükleme için /etc/modules-load.d/v4l2loopback.conf dosyası eklenebilir."
    )
    purpose = _("Telefon kamerasını Linux uygulamalarına sanal webcam (/dev/video*) olarak sunar.")

    if loaded and devices:
        return ComponentCheck(
            key="v4l2loopback",
            name=_("v4l2loopback (Sanal Webcam)"),
            available=True,
            optional=True,
            status_text=_("Hazır"),
            purpose=purpose,
            install_cmd=_V4L2_MODPROBE_CMD,
            extra_note=note,
            packages=(),
        )

    if loaded or modinfo_fn("v4l2loopback"):
        status = (
            _("Modül yüklü ancak /dev/video* aygıtı bulunamadı")
            if loaded
            else _("Paket kurulu ancak çekirdek modülü yüklü değil")
        )
        return ComponentCheck(
            key="v4l2loopback",
            name=_("v4l2loopback (Sanal Webcam)"),
            available=False,
            optional=True,
            status_text=status,
            purpose=purpose,
            install_cmd=_V4L2_MODPROBE_CMD,
            extra_note=note,
            packages=(),
        )

    return ComponentCheck(
        key="v4l2loopback",
        name=_("v4l2loopback (Sanal Webcam)"),
        available=False,
        optional=True,
        status_text=_("Kurulu değil (İsteğe bağlı)"),
        purpose=purpose,
        install_cmd=_V4L2_FULL_CMD,
        extra_note=note,
        packages=("v4l2loopback-dkms",),
    )


def check_component(
    key: str,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    v4l2_loaded_fn: Callable[[], bool] = is_v4l2loopback_loaded,
    v4l2_devices_fn: Callable[[], list[str]] = detect_v4l2_devices,
    gst_check_fn: Callable[[], tuple[bool, Sequence[str]]] | None = None,
    modinfo_fn: Callable[[str], bool] | None = None,
) -> ComponentCheck:
    """Belirtilen sistem bileşeninin kullanılabilirlik durumunu denetler."""
    if key == "adb":
        ok = bool(which_fn("adb"))
        pkgs = ("adb",)
        return ComponentCheck(
            key="adb",
            name=_("ADB (Android Debug Bridge)"),
            available=ok,
            optional=False,
            status_text=_("Hazır") if ok else _("Kurulu değil"),
            purpose=_("USB ve kablosuz ADB üzerinden yüksek hızlı yedekleme, ekran yansıtma ve cihaz yönetimi sağlar."),
            install_cmd=_apt_install_cmd(pkgs),
            packages=pkgs,
        )

    if key == "scrcpy":
        ok = bool(which_fn("scrcpy"))
        pkgs = ("scrcpy",)
        return ComponentCheck(
            key="scrcpy",
            name=_("scrcpy"),
            available=ok,
            optional=True,
            status_text=_("Hazır") if ok else _("Kurulu değil (İsteğe bağlı)"),
            purpose=_("Ekran videosu ve webcam modu için gerekli (gömülü ekran yansıtma yerleşik scrcpy-server ile ek kurulum olmadan çalışır)."),
            install_cmd=_apt_install_cmd(pkgs),
            extra_note=_(
                "Not: Pardus 25 deposunda scrcpy yoksa resmi GitHub sürümünden (github.com/Genymobile/scrcpy) veya backports/Flatpak üzerinden kurabilirsiniz."
            ),
            packages=pkgs,
        )

    if key == "gstreamer":
        ok, missing = (gst_check_fn or _default_gst_check)()
        pkgs = () if ok else _gst_packages_for_missing(missing)
        if ok:
            status = _("Hazır")
        elif "gi_gst" in missing:
            status = _("GStreamer Python bağları eksik")
        elif missing:
            status = _("Eksik eklenti: {items}").format(items=", ".join(missing))
        else:
            status = _("Gerekli GStreamer eklentileri eksik")
        return ComponentCheck(
            key="gstreamer",
            name=_("GStreamer (Gömülü Ekran Yansıtma)"),
            available=ok,
            optional=False,
            status_text=status,
            purpose=_("Gömülü ekran yansıtma penceresinde H.264 video çözme ve GTK 3 video çizimini yürütür."),
            install_cmd=_apt_install_cmd(_GST_ALL_PACKAGES if ok else pkgs),
            packages=pkgs,
        )

    if key == "v4l2loopback":
        return _check_v4l2loopback(v4l2_loaded_fn, v4l2_devices_fn, modinfo_fn or _default_modinfo)

    if key == "kdeconnect":
        ok = bool(which_fn("kdeconnect-cli") or which_fn("kdeconnectd") or which_fn("kdeconnect-sms"))
        pkgs = ("kdeconnect",)
        return ComponentCheck(
            key="kdeconnect",
            name=_("KDE Connect"),
            available=ok,
            optional=False,
            status_text=_("Hazır") if ok else _("Kurulu değil"),
            purpose=_("Aynı Wi-Fi ağında kablosuz bildirim, pano, SMS, dosya gönderimi ve SFTP köprüsü sağlar."),
            install_cmd=_apt_install_cmd(pkgs),
            packages=pkgs,
        )

    if key == "gio":
        ok = bool(which_fn("gio"))
        pkgs = ("libglib2.0-bin", "gvfs-backends")
        return ComponentCheck(
            key="gio",
            name=_("GIO / GVfs (MTP Dosya Erişimi)"),
            available=ok,
            optional=True,
            status_text=_("Hazır") if ok else _("Kurulu değil (İsteğe bağlı)"),
            purpose=_("USB Hata Ayıklama açmadan MTP protokolüyle telefon dosyalarına tak-çalıştır erişim sunar."),
            install_cmd=_apt_install_cmd(pkgs),
            packages=pkgs,
        )

    raise ValueError(f"Bilinmeyen sistem bileşeni anahtarı: {key}")


def check_all_components(
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    v4l2_loaded_fn: Callable[[], bool] = is_v4l2loopback_loaded,
    v4l2_devices_fn: Callable[[], list[str]] = detect_v4l2_devices,
    gst_check_fn: Callable[[], tuple[bool, Sequence[str]]] | None = None,
    modinfo_fn: Callable[[str], bool] | None = None,
) -> list[ComponentCheck]:
    """Paron için tanımlı tüm sistem bileşenlerini sırayla denetler."""
    return [
        check_component(
            key,
            which_fn=which_fn,
            v4l2_loaded_fn=v4l2_loaded_fn,
            v4l2_devices_fn=v4l2_devices_fn,
            gst_check_fn=gst_check_fn,
            modinfo_fn=modinfo_fn,
        )
        for key in COMPONENT_KEYS
    ]


def build_combined_install_command(
    checks: Sequence[ComponentCheck],
    *,
    include_optional: bool = False,
) -> str:
    """Eksik bileşenlerin tekilleştirilmiş APT paketlerinden tek kurulum komutu üretir."""
    packages: list[str] = []
    for item in checks:
        if item.available:
            continue
        if item.optional and not include_optional:
            continue
        packages.extend(item.packages)
    return _apt_install_cmd(packages)


__all__ = [
    "COMPONENT_KEYS",
    "ComponentCheck",
    "build_combined_install_command",
    "check_all_components",
    "check_component",
]
