"""KDE Connect v7/v8 JSON paket oluşturucuları ve ayrıştırıcısı."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from paron.engines.kdeconnect_bridge import KdeDeviceState, KdeNotification
from paron.engines.native_kdeconnect_plugins import parse_connectivity_packet

CAP_PLUGIN_MAP: dict[str, str] = {
    "kdeconnect.battery": "kdeconnect_battery",
    "kdeconnect.ping": "kdeconnect_ping",
    "kdeconnect.findmyphone.request": "kdeconnect_findmyphone",
    "kdeconnect.notification": "kdeconnect_notifications",
    "kdeconnect.clipboard": "kdeconnect_clipboard",
    "kdeconnect.share.request": "kdeconnect_share",
    "kdeconnect.connectivity_report": "kdeconnect_connectivity_report",
    "kdeconnect.sftp": "kdeconnect_sftp",
    "kdeconnect.sms.request": "kdeconnect_sms",
    "kdeconnect.contacts.response_uids_timestamps": "kdeconnect_contacts",
}


@dataclass
class PeerSession:
    """Bağlı veya bilinen bir KDE Connect eş cihazının çalışma zamanı durumu."""

    device_id: str
    name: str
    device_type: str = "phone"
    ip: str = ""
    tcp_port: int = 0
    sock: Any = None
    send_lock: threading.Lock = field(default_factory=threading.Lock)
    is_reachable: bool = False
    is_paired: bool = False
    battery_level: int | None = None
    is_charging: bool = False
    cell_level: int | None = None
    cell_type: str = ""
    plugins: tuple[str, ...] = ()
    notifications: dict[str, KdeNotification] = field(default_factory=dict)
    peer_der: bytes | None = None
    pair_requested_by_peer: bool = False
    pair_requested_by_us: bool = False
    last_ping_message: str = ""
    last_clipboard: str = ""
    received_shares: list[dict[str, Any]] = field(default_factory=list)


def plugins_from_identity_body(body: dict[str, Any]) -> tuple[str, ...]:
    """Identity paketindeki yeteneklerden KDE Connect eklenti adlarını çıkarır."""
    caps = set(body.get("incomingCapabilities") or []) | set(body.get("outgoingCapabilities") or [])
    return tuple(sorted({CAP_PLUGIN_MAP[c] for c in caps if c in CAP_PLUGIN_MAP}))


def resolve_local_file(file_path: Path | str) -> Path | None:
    """Yerel yol veya `file://` URI değerini `Path` nesnesine çevirir."""
    raw = str(file_path).strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        return Path(unquote(parsed.path)) if parsed.scheme == "file" else None
    return Path(raw).expanduser().resolve()


def apply_peer_packet(peer: PeerSession, pkt: dict[str, Any]) -> str | bool | None:
    """Gelen paketi `PeerSession` üzerine işler; durum olayını döner."""
    pkt_type, body = pkt["type"], pkt["body"]
    if pkt_type == "kdeconnect.pair":
        return "pair_true" if bool(body.get("pair", False)) else "pair_false"
    if pkt_type == "kdeconnect.battery":
        charge = body.get("currentCharge")
        if isinstance(charge, int) and not isinstance(charge, bool) and charge >= 0:
            peer.battery_level = charge
        if "isCharging" in body:
            peer.is_charging = bool(body.get("isCharging"))
        return "changed"
    if pkt_type == "kdeconnect.connectivity_report":
        peer.cell_level, peer.cell_type = parse_connectivity_packet(body)
        return True
    if pkt_type == "kdeconnect.notification":
        nid = str(body.get("id") or "").strip()
        if not nid:
            return None
        if body.get("isCancel"):
            peer.notifications.pop(nid, None)
        else:
            peer.notifications[nid] = KdeNotification(
                nid,
                str(body.get("appName") or ""),
                str(body.get("title") or ""),
                str(body.get("text") or ""),
                str(body.get("requestReplyId") or ""),
                bool(body.get("silent", False)),
            )
        return "changed"
    if pkt_type == "kdeconnect.ping":
        peer.last_ping_message = str(body.get("message") or "")
    elif pkt_type == "kdeconnect.clipboard":
        peer.last_clipboard = str(body.get("content") or "")
    elif pkt_type == "kdeconnect.share.request":
        peer.received_shares.append(dict(pkt))
    return None

INCOMING_CAPABILITIES: tuple[str, ...] = (
    "kdeconnect.battery", "kdeconnect.ping", "kdeconnect.findmyphone.request",
    "kdeconnect.notification", "kdeconnect.clipboard", "kdeconnect.clipboard.connect",
    "kdeconnect.share.request", "kdeconnect.connectivity_report", "kdeconnect.sftp",
    "kdeconnect.contacts.response_uids_timestamps", "kdeconnect.contacts.response_vcards",
)

OUTGOING_CAPABILITIES: tuple[str, ...] = (
    "kdeconnect.battery", "kdeconnect.battery.request", "kdeconnect.ping",
    "kdeconnect.findmyphone.request", "kdeconnect.notification", "kdeconnect.notification.request",
    "kdeconnect.notification.reply", "kdeconnect.clipboard", "kdeconnect.clipboard.connect",
    "kdeconnect.share.request", "kdeconnect.sftp.request", "kdeconnect.sms.request",
    "kdeconnect.contacts.request_all_uids_timestamps", "kdeconnect.contacts.request_vcards_by_uid",
)


def _now_ms() -> int:
    return int(time.time() * 1000)


def make_packet(packet_type: str, body: dict[str, Any] | None = None, packet_id: int | None = None) -> dict[str, Any]:
    """Standart KDE Connect JSON paket sözlüğünü oluşturur."""
    return {
        "id": _now_ms() if packet_id is None else int(packet_id),
        "type": packet_type,
        "body": {} if body is None else dict(body),
    }


def make_identity_packet(
    device_id: str,
    device_name: str,
    tcp_port: int,
    protocol_version: int = 7,
    device_type: str = "desktop",
) -> dict[str, Any]:
    """Cihaz keşif ve el sıkışma için `kdeconnect.identity` paketini üretir."""
    return make_packet(
        "kdeconnect.identity",
        {
            "deviceId": device_id,
            "deviceName": device_name,
            "deviceType": device_type,
            "protocolVersion": int(protocol_version),
            "tcpPort": int(tcp_port),
            "incomingCapabilities": list(INCOMING_CAPABILITIES),
            "outgoingCapabilities": list(OUTGOING_CAPABILITIES),
        },
    )


def make_pair_packet(pair: bool) -> dict[str, Any]:
    """Eşleştirme isteği/onayı (`True`) veya eşleştirme kaldırma (`False`) paketi üretir."""
    return make_packet("kdeconnect.pair", {"pair": bool(pair)})


def make_ping_packet(message: str = "") -> dict[str, Any]:
    """İsteğe bağlı mesaj içeren `kdeconnect.ping` paketi üretir."""
    body: dict[str, Any] = {"message": message} if message else {}
    return make_packet("kdeconnect.ping", body)


def make_findmyphone_packet() -> dict[str, Any]:
    """Telefonu çaldırmak için `kdeconnect.findmyphone.request` paketi üretir."""
    return make_packet("kdeconnect.findmyphone.request", {})


def make_clipboard_packet(content: str) -> dict[str, Any]:
    """Pano içeriğini paylaşan `kdeconnect.clipboard` paketi üretir."""
    return make_packet("kdeconnect.clipboard", {"content": content})


def make_notification_dismiss_packet(notification_id: str) -> dict[str, Any]:
    """Telefondaki aktif bildirimi kapatan paket üretir."""
    return make_packet("kdeconnect.notification.request", {"cancel": notification_id})


def make_notification_reply_packet(reply_id: str, message: str) -> dict[str, Any]:
    """Yanıtlanabilir bildirime hızlı yanıt gönderen paket üretir."""
    return make_packet("kdeconnect.notification.reply", {"requestReplyId": reply_id, "message": message})


def make_share_url_packet(url: str) -> dict[str, Any]:
    """Karşı cihaza URL paylaşan `kdeconnect.share.request` paketi üretir."""
    return make_packet("kdeconnect.share.request", {"url": url})


def make_share_text_packet(text: str) -> dict[str, Any]:
    """Karşı cihaza düz metin paylaşan `kdeconnect.share.request` paketi üretir."""
    return make_packet("kdeconnect.share.request", {"text": text})


def make_share_file_packet(filename: str, payload_size: int, port: int) -> dict[str, Any]:
    """TCP payload aktarımı için dosya paylaşım paketi üretir."""
    packet = make_packet("kdeconnect.share.request", {"filename": filename})
    packet["payloadSize"] = int(payload_size)
    packet["payloadTransferInfo"] = {"port": int(port)}
    return packet


def serialize_packet(packet: dict[str, Any]) -> bytes:
    """Paket sözlüğünü satır sonlu (`\\n`) UTF-8 JSON baytlarına çevirir."""
    return (json.dumps(packet, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def parse_packet_line(raw: bytes | str) -> dict[str, Any] | None:
    """Satır biçimindeki UTF-8 JSON paketini güvenli şekilde ayrıştırır."""
    if isinstance(raw, (bytes, bytearray)):
        try:
            text = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return None
    elif isinstance(raw, str):
        text = raw.strip()
    else:
        return None
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    pkt_type = parsed.get("type")
    body = parsed.get("body")
    if not isinstance(pkt_type, str) or not pkt_type.strip() or not isinstance(body, dict):
        return None
    return parsed


def parse_identity_packet(raw: bytes | str, own_device_id: str) -> tuple[str, int, dict[str, Any]] | None:
    """Identity paketini doğrular; `(peer_id, tcp_port, body)` veya `None` döner."""
    pkt = parse_packet_line(raw)
    if not pkt or pkt.get("type") != "kdeconnect.identity":
        return None
    body = pkt["body"]
    peer_id = str(body.get("deviceId") or "").strip()
    if not peer_id or peer_id == own_device_id or "/" in peer_id or "\\" in peer_id or ".." in peer_id or "\x00" in peer_id:
        return None
    tcp_port = body.get("tcpPort")
    port_num = tcp_port if isinstance(tcp_port, int) and not isinstance(tcp_port, bool) and 1 <= tcp_port <= 65535 else 0
    return peer_id, port_num, body


def serialize_identity(
    device_id: str,
    device_name: str,
    tcp_port: int,
    *,
    tls_reverse: bool = False,
    cert_probe: bool = False,
) -> bytes:
    """Identity paketini isteğe bağlı TLS keşif bayraklarıyla bayt olarak üretir."""
    pkt = make_identity_packet(device_id, device_name, tcp_port)
    if tls_reverse:
        pkt["body"]["_paron_tls_reverse"] = True
    if cert_probe:
        pkt["body"]["_paron_cert_probe"] = True
    return serialize_packet(pkt)


def peer_to_state(peer: PeerSession, trusted: bool) -> KdeDeviceState:
    """`PeerSession` durumunu ortak `KdeDeviceState` veri modeline dönüştürür."""
    return KdeDeviceState(
        peer.device_id,
        peer.name or peer.device_id,
        peer.device_type or "phone",
        peer.is_reachable,
        peer.is_paired or trusted,
        peer.battery_level,
        peer.is_charging,
        peer.plugins,
    )


def update_peer_from_identity(
    peer: PeerSession, body: dict[str, Any], ip: str, tcp_port: int, sock: Any, trusted: bool, cert_der: bytes | None,
) -> Any:
    """Kimlik el sıkışması sonrası `PeerSession` alanlarını günceller; eski soketi döner."""
    old_sock, peer.sock = peer.sock, sock
    peer.name = str(body.get("deviceName") or peer.name or peer.device_id)
    peer.device_type = str(body.get("deviceType") or peer.device_type or "phone")
    peer.ip, peer.tcp_port, peer.is_reachable, peer.is_paired = ip, tcp_port, True, trusted
    peer.plugins = plugins_from_identity_body(body) or peer.plugins
    peer.peer_der = cert_der or peer.peer_der
    return old_sock


__all__ = [
    "CAP_PLUGIN_MAP",
    "INCOMING_CAPABILITIES",
    "OUTGOING_CAPABILITIES",
    "KdeDeviceState",
    "KdeNotification",
    "PeerSession",
    "apply_peer_packet",
    "make_clipboard_packet",
    "make_findmyphone_packet",
    "make_identity_packet",
    "make_notification_dismiss_packet",
    "make_notification_reply_packet",
    "make_packet",
    "make_pair_packet",
    "make_ping_packet",
    "make_share_file_packet",
    "make_share_text_packet",
    "make_share_url_packet",
    "parse_identity_packet",
    "parse_packet_line",
    "peer_to_state",
    "plugins_from_identity_body",
    "resolve_local_file",
    "serialize_identity",
    "serialize_packet",
    "update_peer_from_identity",
]
