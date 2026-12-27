"""Gömülü KDE Connect motoru için eklenti paketleri ve sistem SFTP/Rehber yardımcıları."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_NETWORK_TYPE_MAP: dict[str, str] = {
    "5G": "5G", "NR": "5G", "LTE": "4G", "4G": "4G",
    "3G": "3G", "HSPA": "3G", "HSPA+": "3G", "HSDPA": "3G", "HSUPA": "3G", "UMTS": "3G",
    "2G": "2G", "EDGE": "2G", "GPRS": "2G", "GSM": "2G",
}
_CONTACTS_META_KEYS = frozenset({"uids", "error", "errorMessage", "message", "status", "timestamp", "lastUpdated"})
_NO_CONTACTS_MSG = "KDE Connect rehber verisi bulunamadı (telefonda KDE Connect → Kişiler iznini açın)."


def _make_packet(packet_type: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": int(time.time() * 1000), "type": packet_type, "body": {} if body is None else dict(body)}


def _clean_peer_id(peer_id: str) -> str:
    cleaned = peer_id.strip()
    return "" if (not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned) else cleaned


def _normalize_network_type(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw).strip()
    upper = text.upper()
    return "" if (not upper or upper in ("NONE", "UNKNOWN")) else _NETWORK_TYPE_MAP.get(upper, text)


def parse_connectivity_packet(body: dict[str, Any]) -> tuple[int | None, str]:
    """`kdeconnect.connectivity_report` paketinden en güçlü sinyali (0..4) ve şebeke türünü döner."""
    if not isinstance(body, dict) or not isinstance(strengths := body.get("signalStrengths"), dict):
        return None, ""
    best_strength: int | None = None
    best_type = fallback_type = ""
    for info in strengths.values():
        if not isinstance(info, dict):
            continue
        norm_type = _normalize_network_type(info.get("networkType"))
        if not fallback_type and norm_type:
            fallback_type = norm_type
        raw = info.get("signalStrength")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and int(raw) >= 0:
            clamped = max(0, min(4, int(raw)))
            if best_strength is None or clamped > best_strength:
                best_strength, best_type = clamped, norm_type
    return (best_strength, best_type) if best_strength is not None else (None, fallback_type)


def make_sms_send_packet(phone_number: str, message: str) -> dict[str, Any]:
    """Hızlı SMS göndermek için `kdeconnect.sms.request` paketi üretir."""
    return _make_packet("kdeconnect.sms.request", {"sendSms": True, "phoneNumber": phone_number.strip(), "messageBody": message})


def make_contacts_uids_packet() -> dict[str, Any]:
    """Tüm kişi UID listesini isteyen paketi üretir."""
    return _make_packet("kdeconnect.contacts.request_all_uids_timestamps", {})


def make_contacts_vcards_packet(uids: list[str]) -> dict[str, Any]:
    """Verilen UID listesi için vCard kartlarını isteyen paketi üretir."""
    return _make_packet("kdeconnect.contacts.request_vcards_by_uid", {"uids": list(uids)})


def extract_uids_from_packet(body: dict[str, Any]) -> list[str]:
    """`response_uids_timestamps` gövdesinden kişi UID listesini çıkarır."""
    if not isinstance(body, dict):
        return []
    seen: set[str] = set()
    uids: list[str] = []
    if isinstance(raw_uids := body.get("uids"), list):
        for item in raw_uids:
            if (uid := str(item).strip()) and uid not in seen:
                seen.add(uid); uids.append(uid)
        return uids
    for key, val in body.items():
        if key not in _CONTACTS_META_KEYS and isinstance(val, (int, float)) and not isinstance(val, bool):
            if (uid := str(key).strip()) and uid not in seen:
                seen.add(uid); uids.append(uid)
    return uids


def extract_vcards_from_packet(body: dict[str, Any]) -> list[str]:
    """`response_vcards` gövdesinden geçerli vCard metinlerini toplar."""
    if not isinstance(body, dict):
        return []
    return [val.strip() for key, val in body.items() if key != "uids" and isinstance(val, str) and "BEGIN:VCARD" in val]


class NativeSftpManager:
    """Telefondan gelen SFTP bağlantı bilgisiyle sistem `sshfs` mount yaşam döngüsünü yönetir."""

    def __init__(self, data_dir: Path) -> None:
        self._base_dir = Path(data_dir) / "sftp"
        self._lock = threading.Lock()
        self._mounts: dict[str, Path] = {}
        self._waiters: dict[str, threading.Event] = {}
        self._responses: dict[str, dict[str, Any]] = {}

    @staticmethod
    def make_sftp_request_packet() -> dict[str, Any]:
        """Karşı cihazdan SFTP sunucu bilgilerini isteyen paketi üretir."""
        return _make_packet("kdeconnect.sftp.request", {"startBrowsing": True})

    def handle_sftp_packet(self, peer_id: str, body: dict[str, Any]) -> None:
        """Gelen `kdeconnect.sftp` paketini bekleyen `mount()` çağrısına iletir."""
        if not (clean_id := _clean_peer_id(peer_id)) or not isinstance(body, dict):
            return
        with self._lock:
            self._responses[clean_id] = dict(body)
            if (ev := self._waiters.get(clean_id)) is not None:
                ev.set()

    @staticmethod
    def _is_active_mount(mount_dir: Path) -> bool:
        if not mount_dir.is_dir() or not os.path.ismount(mount_dir):
            return False
        try: mount_dir.stat(); return True
        except OSError: return False

    @staticmethod
    def _unmount_path(path: Path) -> None:
        if not (umount := shutil.which("fusermount3") or shutil.which("fusermount")):
            return
        try: subprocess.run([umount, "-u", str(path)], shell=False, capture_output=True, timeout=3.0, check=False)
        except (OSError, subprocess.SubprocessError): logger.debug("SFTP unmount başarısız: %s", path, exc_info=True)

    def mount(self, peer_id: str, send_fn: Callable[[dict[str, Any]], bool], timeout: float = 8.0, *, auto_mount: bool = True) -> Path | None:
        """Cihaz SFTP paylaşımını `sshfs` ile bağlar ve yerel dizin yolunu döner."""
        if not (clean_id := _clean_peer_id(peer_id)):
            return None
        mount_dir = self._base_dir / clean_id
        if self._is_active_mount(mount_dir):
            with self._lock: self._mounts[clean_id] = mount_dir
            return mount_dir
        if os.path.ismount(mount_dir):
            self._unmount_path(mount_dir)
        if not auto_mount or not shutil.which("sshfs"):
            return None
        ev = threading.Event()
        with self._lock:
            self._responses.pop(clean_id, None); self._waiters[clean_id] = ev
        try:
            if not send_fn(self.make_sftp_request_packet()) or not ev.wait(timeout=max(0.1, float(timeout))):
                return None
            with self._lock: body = self._responses.pop(clean_id, None)
        finally:
            with self._lock: self._waiters.pop(clean_id, None)
        if not isinstance(body, dict) or body.get("errorMessage"):
            return None
        ip, user, password, raw_port = str(body.get("ip") or "").strip(), str(body.get("user") or "").strip(), body.get("password"), body.get("port")
        port = int(raw_port) if isinstance(raw_port, int) and not isinstance(raw_port, bool) else 0
        if not ip or not user or not isinstance(password, str) or not password or not (1 <= port <= 65535):
            return None
        if any(c.isspace() for c in ip) or ip.startswith("-") or any(c.isspace() for c in user) or user.startswith("-"):
            return None
        raw_path = body.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            multi = body.get("multiPaths")
            raw_path = multi[0] if isinstance(multi, list) and multi and isinstance(multi[0], str) else "/"
        remote_path = raw_path.strip() or "/"
        self._base_dir.mkdir(parents=True, exist_ok=True); mount_dir.mkdir(parents=True, exist_ok=True); os.chmod(mount_dir, 0o700)
        cmd = ["sshfs", f"{user}@{ip}:{remote_path}", str(mount_dir), "-p", str(port), "-o", "password_stdin", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "reconnect"]
        try:
            proc = subprocess.run(cmd, input=f"{password}\n", text=True, capture_output=True, timeout=max(1.0, float(timeout)), shell=False, check=False)
        except (OSError, subprocess.SubprocessError):
            logger.debug("sshfs başlatılamadı (%s).", clean_id, exc_info=True); return None
        if proc.returncode != 0:
            logger.debug("sshfs çıkış kodu %s (%s): %s", proc.returncode, clean_id, proc.stderr.strip()); return None
        with self._lock: self._mounts[clean_id] = mount_dir
        return mount_dir

    def unmount_all(self) -> None:
        """Tüm aktif SFTP mount noktalarını `fusermount3 -u` / `fusermount -u` ile ayırır."""
        with self._lock: paths = set(self._mounts.values()); self._mounts.clear()
        if self._base_dir.is_dir():
            paths.update(entry for entry in self._base_dir.iterdir() if entry.is_dir() and os.path.ismount(entry))
        for path in sorted(paths):
            self._unmount_path(path)


class NativeContactsManager:
    """KDE Connect rehber UID + vCard yanıtlarını bekleyip `.vcf` dosyasına yazar."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._waiters: dict[str, dict[str, Any]] = {}

    def handle_packet(self, peer_id: str, pkt_type: str, body: dict[str, Any]) -> None:
        """Gelen `response_uids_timestamps` veya `response_vcards` paketini işler."""
        with self._lock:
            if (st := self._waiters.get(peer_id)) is None:
                return
            if pkt_type == "kdeconnect.contacts.response_uids_timestamps":
                st["uids"] = extract_uids_from_packet(body); st["uids_ev"].set()
            elif pkt_type == "kdeconnect.contacts.response_vcards":
                st["vcards"].extend(extract_vcards_from_packet(body))
                st["pending"] -= {k for k in body if k != "uids"}
                if not st["pending"] or len(st["vcards"]) >= len(st["uids"]):
                    st["vcards_ev"].set()

    def export_vcf(self, peer_id: str, output_path: Path, send_fn: Callable[[dict[str, Any]], bool], timeout: float = 10.0) -> tuple[bool, str]:
        """Telefondan kişileri isteyip tek bir UTF-8 `.vcf` dosyasına kaydeder."""
        if not (clean_id := _clean_peer_id(peer_id)):
            return False, "Geçerli bir cihaz kimliği belirtilmedi."
        st: dict[str, Any] = {"uids_ev": threading.Event(), "vcards_ev": threading.Event(), "uids": [], "vcards": [], "pending": set()}
        deadline = time.monotonic() + max(0.2, float(timeout))
        with self._lock: self._waiters[clean_id] = st
        try:
            if not send_fn(make_contacts_uids_packet()):
                return False, "Cihaz bağlı veya eşleştirilmiş değil."
            st["uids_ev"].wait(timeout=max(0.1, min(deadline - time.monotonic(), float(timeout) / 2.0)))
            with self._lock:
                uids = list(st["uids"]); st["pending"] = set(uids)
            if not uids:
                return False, _NO_CONTACTS_MSG
            if not send_fn(make_contacts_vcards_packet(uids)):
                return False, "Telefondan vCard verileri istenemedi."
            if (rem := deadline - time.monotonic()) > 0:
                st["vcards_ev"].wait(timeout=rem)
            with self._lock: vcards = list(st["vcards"])
        finally:
            with self._lock: self._waiters.pop(clean_id, None)
        if not vcards:
            return False, _NO_CONTACTS_MSG
        out = Path(output_path)
        try:
            out.parent.mkdir(parents=True, exist_ok=True); out.write_text("\n".join(vcards) + "\n", encoding="utf-8")
        except OSError as exc:
            return False, f"vCard dosyası yazılamadı: {exc}"
        return True, f"{len(vcards)} kişi vCard olarak dışa aktarıldı."


__all__ = [
    "NativeContactsManager", "NativeSftpManager", "extract_uids_from_packet", "extract_vcards_from_packet",
    "make_contacts_uids_packet", "make_contacts_vcards_packet", "make_sms_send_packet", "parse_connectivity_packet",
]
