"""KDE Connect ek veri kaynakları ve yardımcıları (şebeke raporu, SFTP depolama, SMS, vCard)."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from paron.engines.adb_tools import DeviceStorageInfo

logger = logging.getLogger(__name__)

_KDE_BUS, _PROPS_IFACE = "org.kde.kdeconnect", "org.freedesktop.DBus.Properties"
_CONN_IFACE = "org.kde.kdeconnect.device.connectivity_report"
FDROID_KDECONNECT_URL = "https://f-droid.org/packages/org.kde.kdeconnect_tp/"
_NO_CONTACTS_MSG = "KDE Connect rehber verisi bulunamadı (telefonda KDE Connect → Kişiler iznini açın)."
_NETWORK_TYPE_MAP = {
    "5G": "5G", "NR": "5G", "LTE": "4G", "4G": "4G",
    "3G": "3G", "HSPA": "3G", "HSPA+": "3G", "HSDPA": "3G", "HSUPA": "3G", "UMTS": "3G",
    "2G": "2G", "EDGE": "2G", "GPRS": "2G", "GSM": "2G",
}


def _valid_id(kde_id: str) -> str:
    cleaned = kde_id.strip()
    return "" if (not cleaned or "/" in cleaned or ".." in cleaned) else cleaned


def _normalize_network_type(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw).strip()
    upper = text.upper()
    return "" if (not upper or upper in ("NONE", "UNKNOWN")) else _NETWORK_TYPE_MAP.get(upper, text)


def read_dbus_connectivity(bus: Any, kde_id: str, timeout_ms: int = 3000) -> tuple[int | None, str]:
    """KDE Connect `connectivity_report` D-Bus arayüzünden sinyal gücü ve ağ türünü okur."""
    clean_id = _valid_id(kde_id)
    if bus is None or not clean_id:
        return None, ""
    path = f"/modules/kdeconnect/devices/{clean_id}/connectivity_report"
    try:
        res = bus.call_sync(
            _KDE_BUS, path, _PROPS_IFACE, "GetAll",
            GLib.Variant("(s)", (_CONN_IFACE,)), None, Gio.DBusCallFlags.NONE, timeout_ms, None,
        )
        val = res.unpack() if isinstance(res, GLib.Variant) else res
        if isinstance(val, tuple) and len(val) == 1:
            val = val[0]
        if not isinstance(val, dict):
            return None, ""
        raw_strength = val.get("cellularNetworkStrength")
        strength: int | None = None
        if isinstance(raw_strength, (int, float)) and not isinstance(raw_strength, bool):
            parsed = int(raw_strength)
            strength = None if parsed < 0 else max(0, min(4, parsed))
        return strength, _normalize_network_type(val.get("cellularNetworkType"))
    except Exception:
        logger.debug("connectivity_report okunamadı: %s", clean_id, exc_info=True)
        return None, ""


def read_sftp_storage_info(mount_path: Path | None) -> DeviceStorageInfo | None:
    """Bağlı KDE Connect SFTP dizini için `os.statvfs` tabanlı depolama özeti döner."""
    if mount_path is None:
        return None
    path = Path(mount_path)
    try:
        if not path.is_dir():
            return None
        st = os.statvfs(path)
        blocks = int(st.f_blocks)
        bavail = int(st.f_bavail)
        total = int(st.f_frsize) * blocks
        if total <= 0:
            return None
        free = max(0, int(st.f_frsize) * bavail)
        used = max(0, total - free)
        if used == 0 and (
            total == 1000 * (1024 ** 3)
            or (blocks == 262144000 and bavail == blocks)
            or (free == total and total >= 999_000_000_000)
        ):
            logger.debug("SFTP sahte sshfs depolama bilgisi filtrelendi: %s (total=%s)", path, total)
            return None
        return DeviceStorageInfo(
            total_bytes=total, used_bytes=used, free_bytes=free,
            percent_used=used / total * 100.0, mount_point=str(path),
        )
    except OSError:
        logger.debug("SFTP depolama bilgisi okunamadı: %s", path, exc_info=True)
        return None


def send_kde_sms(kde_id: str, phone_number: str, message: str, timeout: float = 10.0) -> tuple[bool, str]:
    """`kdeconnect-cli` üzerinden telefona SMS gönderim isteği iletir."""
    clean_num = phone_number.strip()
    if not clean_num or not message or not message.strip():
        return False, "Numara ve mesaj boş olamaz."
    clean_id = _valid_id(kde_id)
    if not clean_id:
        return False, "Geçerli bir cihaz kimliği belirtilmedi."
    cmd = ["kdeconnect-cli", "--device", clean_id, "--send-sms", message, "--destination", clean_num]
    try:
        proc = subprocess.run(cmd, shell=False, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return False, "kdeconnect-cli bulunamadı."
    except subprocess.TimeoutExpired:
        return False, "SMS gönderimi zaman aşımına uğradı."
    except OSError as exc:
        return False, str(exc) or "SMS gönderilemedi."
    if proc.returncode == 0:
        return True, "SMS gönderildi."
    return False, (proc.stderr or proc.stdout or "").strip() or f"kdeconnect-cli çıkış kodu: {proc.returncode}"


def export_kde_contacts_vcf(
    kde_id: str, output_path: Path, kpeople_dir: Path | None = None,
) -> tuple[bool, str]:
    """`kpeoplevcard` önbelleğindeki vCard dosyalarını tek bir UTF-8 `.vcf` dosyasında birleştirir."""
    clean_id = _valid_id(kde_id)
    if not clean_id:
        return False, "Geçerli bir cihaz kimliği belirtilmedi."
    base = Path(kpeople_dir) if kpeople_dir is not None else (Path.home() / ".local/share/kpeoplevcard")
    vcard_dir = base / f"kdeconnect-{clean_id}"
    if not vcard_dir.is_dir():
        return False, _NO_CONTACTS_MSG
    chunks: list[str] = []
    for vcf_path in sorted(p for p in vcard_dir.glob("*.vcf") if p.is_file()):
        try:
            text = vcf_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            logger.debug("vCard okunamadı: %s", vcf_path, exc_info=True)
            continue
        if text:
            chunks.append(text)
    if not chunks:
        return False, _NO_CONTACTS_MSG
    out = Path(output_path)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(chunks) + "\n", encoding="utf-8")
    except OSError as exc:
        return False, f"vCard dosyası yazılamadı: {exc}"
    return True, f"{len(chunks)} kişi vCard olarak dışa aktarıldı."


def open_path_in_file_manager(path: Path | str) -> tuple[bool, str]:
    """Verilen dizini sistem dosya yöneticisinde (GIO veya xdg-open fallback) açar."""
    raw = str(path).strip()
    target = Path(raw) if raw else None
    if target is None or not target.is_dir():
        return False, "Telefon dosya dizini bulunamadı."
    try:
        if Gio.AppInfo.launch_default_for_uri(target.resolve().as_uri(), None):
            return True, "Telefon dosyaları dosya yöneticisinde açıldı."
    except Exception:
        logger.debug("Gio.AppInfo.launch_default_for_uri başarısız: %s", target, exc_info=True)
    try:
        subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, "Telefon dosyaları dosya yöneticisinde açıldı."
    except FileNotFoundError:
        return False, "Sistem dosya yöneticisi açılamadı (xdg-open bulunamadı)."
    except OSError as exc:
        return False, f"Dosya yöneticisi açılamadı: {exc}"


def launch_kdeconnectd() -> bool:
    """Sistemdeki `kdeconnectd` arka plan servisini (GNOME/XFCE dahil) başlatır."""
    candidates = [
        shutil.which("kdeconnectd") or "",
        "/usr/bin/kdeconnectd",
        "/usr/libexec/kdeconnectd",
        "/usr/lib/x86_64-linux-gnu/libexec/kdeconnectd",
    ]
    seen: set[str] = set()
    for candidate in candidates:
        exe = candidate.strip()
        if not exe or exe in seen:
            continue
        seen.add(exe)
        if os.path.isfile(exe) and os.access(exe, os.X_OK):
            try:
                subprocess.Popen(
                    [exe],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                logger.debug("kdeconnectd başlatılamadı: %s", exe, exc_info=True)
                return False
    return False


__all__ = [
    "FDROID_KDECONNECT_URL",
    "export_kde_contacts_vcf",
    "launch_kdeconnectd",
    "open_path_in_file_manager",
    "read_dbus_connectivity",
    "read_sftp_storage_info",
    "send_kde_sms",
]
