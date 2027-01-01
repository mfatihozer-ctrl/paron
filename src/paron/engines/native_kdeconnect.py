"""Gömülü saf Python + OpenSSL/TLS KDE Connect v7/v8 protokol motoru."""

from __future__ import annotations

import logging
import shutil
import socket
import ssl
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from paron.core.models import DetectedDevice, DeviceIdentity
from paron.engines import native_kdeconnect_cert as _tls
from paron.engines import native_kdeconnect_plugins as _plugins
from paron.engines import native_kdeconnect_proto as _proto
from paron.engines.base import BridgeDeviceInfo
from paron.engines.kdeconnect_bridge import KdeDeviceState, KdeNotification, _is_mobile_device_type, _valid_host_or_ip, _valid_segment

logger = logging.getLogger(__name__)


def _read_system_clipboard() -> str | None:
    for cmd in (("wl-paste", "--no-newline"), ("xclip", "-selection", "clipboard", "-o"), ("xsel", "-ob")):
        if not shutil.which(cmd[0]): continue
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=2.0, check=False)
            if res.returncode == 0: return res.stdout
        except (OSError, subprocess.SubprocessError): continue
    return None


class NativeKdeConnectEngine:
    """Sistemde `kdeconnectd` yokken çalışan gömülü KDE Connect v7/v8 motoru."""

    def __init__(self, data_dir: Path, device_name: str | None = None, udp_port: int = 1716, tcp_port_range: tuple[int, int] = (1716, 1764), bind_host: str = "0.0.0.0") -> None:
        self._cert_store = _tls.CertificateStore(Path(data_dir) / "kdeconnect")
        self._device_id, _, _ = self._cert_store.ensure_identity()
        self._device_name = (device_name or socket.gethostname() or "Paron").strip() or "Paron"
        self._configured_udp_port, self._bind_host = int(udp_port), bind_host
        self._tcp_port_range = (int(tcp_port_range[0]), int(tcp_port_range[1]))
        self._lock, self._stop_event = threading.Lock(), threading.Event()
        self._running, self._on_change = False, None
        self._tcp_sock: socket.socket | None = None; self._udp_sock: socket.socket | None = None
        self._bound_tcp_port = self._bound_udp_port = 0
        self._peers: dict[str, _proto.PeerSession] = {}; self._peer_certs: dict[str, bytes] = {}
        self._peer_cert_events: dict[str, threading.Event] = {}; self._payload_servers: set[socket.socket] = set()
        self._threads: list[threading.Thread] = []
        self._sftp, self._contacts = _plugins.NativeSftpManager(Path(data_dir)), _plugins.NativeContactsManager()

    @property
    def name(self) -> str: return "paron-native"
    @property
    def device_id(self) -> str: return self._device_id
    @property
    def tcp_port(self) -> int: return self._bound_tcp_port
    @property
    def udp_port(self) -> int: return self._bound_udp_port or self._configured_udp_port
    def is_available(self) -> bool: return bool(self._running and self._tcp_sock is not None)
    def _spawn(self, target: Callable[..., Any], *args: Any, name: str) -> None:
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            t = threading.Thread(target=target, args=args, name=name, daemon=True)
            self._threads.append(t)
        t.start()
    def _emit_change(self) -> None:
        with self._lock: cb = self._on_change
        if cb is not None and not self._stop_event.is_set():
            try: cb()
            except Exception: logger.exception("NativeKdeConnectEngine on_change geri çağrısı hata verdi.")
    def _identity(self, *, tls_reverse: bool = False, cert_probe: bool = False) -> bytes:
        return _proto.serialize_identity(self._device_id, self._device_name, self._bound_tcp_port, tls_reverse=tls_reverse, cert_probe=cert_probe)

    def start_monitoring(self, on_change: Callable[[], None] | None = None) -> None:
        """TCP sunucusunu ve UDP keşif dinleyicisini başlatır."""
        self.stop_monitoring()
        self._stop_event.clear()
        with self._lock: self._on_change = on_change
        try: tcp_sock = _tls.bind_tcp_in_range(self._bind_host, self._tcp_port_range)
        except OSError: return logger.exception("Gömülü KDE Connect TCP soketi başlatılamadı.") or None
        udp_sock = _tls.bind_udp_socket(self._bind_host, self._configured_udp_port)
        with self._lock:
            self._tcp_sock, self._udp_sock, self._running = tcp_sock, udp_sock, True
            self._bound_tcp_port = int(tcp_sock.getsockname()[1])
            self._bound_udp_port = int(udp_sock.getsockname()[1]) if udp_sock is not None else 0
        self._spawn(self._tcp_accept_loop, tcp_sock, name="paron-kde-tcp")
        if udp_sock is not None: self._spawn(self._udp_listen_loop, udp_sock, name="paron-kde-udp")
        if self._configured_udp_port > 0: self.force_refresh()

    def stop_monitoring(self) -> None:
        """Tüm ağ soketlerini ve arka plan iş parçacıklarını temizce kapatır."""
        self._stop_event.set()
        with self._lock:
            self._running, self._on_change = False, None
            tcp_sock, udp_sock = self._tcp_sock, self._udp_sock
            self._tcp_sock = self._udp_sock = None
            self._bound_tcp_port = self._bound_udp_port = 0
            peer_socks = [p.sock for p in self._peers.values() if p.sock is not None]
            for peer in self._peers.values(): peer.sock, peer.is_reachable = None, False
            payload_srvs, threads = list(self._payload_servers), list(self._threads)
            self._payload_servers.clear(); self._threads.clear()
        for sock in (tcp_sock, udp_sock, *payload_srvs, *peer_socks): _tls.close_quietly(sock)
        current = threading.current_thread()
        for thread in threads:
            if thread is not current and thread.is_alive(): thread.join(timeout=1.5)
        self._sftp.unmount_all()

    def _send_udp_identity(self, host: str, port: int) -> None:
        with self._lock: udp_sock, tcp_port = self._udp_sock, self._bound_tcp_port
        if udp_sock is not None and port > 0 and tcp_port > 0:
            try: udp_sock.sendto(self._identity(), (host, port))
            except OSError: logger.debug("UDP identity gönderilemedi: %s:%s", host, port)

    def force_refresh(self) -> bool:
        """UDP broadcast ve kayıtlı özel IP adreslerine identity paketi yollar."""
        if not self.is_available() or self._udp_sock is None: return False
        target_udp = self._configured_udp_port
        if target_udp > 0: self._send_udp_identity("255.255.255.255", target_udp)
        for ip in self._cert_store.load_custom_ips():
            self._send_udp_identity(ip, target_udp if target_udp > 0 else 1716)
            with self._lock: connected = any(p.is_reachable and p.ip == ip for p in self._peers.values())
            if not connected: self._spawn(self.connect_to_peer, ip, 1716, name=f"paron-kde-ip-{ip}")
        return True

    def _tcp_accept_loop(self, srv: socket.socket) -> None:
        while not self._stop_event.is_set():
            try: conn, addr = srv.accept()
            except socket.timeout: continue
            except OSError: break
            self._spawn(self._handle_connection, conn, addr[0], True, name="paron-kde-in")

    def _udp_listen_loop(self, udp: socket.socket) -> None:
        while not self._stop_event.is_set():
            try: data, addr = udp.recvfrom(_tls.MAX_LINE_BYTES)
            except socket.timeout: continue
            except OSError: break
            info = _proto.parse_identity_packet(data, self._device_id)
            if not info or info[1] == 0: continue
            peer_id, tcp_port, _ = info
            with self._lock: already_up = peer_id in self._peers and self._peers[peer_id].is_reachable
            if not already_up: self._spawn(self.connect_to_peer, addr[0], tcp_port, name=f"paron-kde-out-{peer_id[:8]}")

    def connect_to_peer(self, host: str, port: int) -> bool:
        """Belirtilen adres ve TCP portuna bağlanıp KDE Connect TLS oturumu açar."""
        if not self._running or port <= 0: return False
        try: raw = socket.create_connection((host, int(port)), timeout=2.0)
        except OSError: return False
        return self._handle_connection(raw, host, False, spawn_reader=True)

    def _record_peer_cert(self, peer_id: str, cert_der: bytes) -> None:
        with self._lock:
            self._peer_certs[peer_id] = cert_der
            ev = self._peer_cert_events.setdefault(peer_id, threading.Event())
            if (peer := self._peers.get(peer_id)) is not None: peer.peer_der = cert_der
        ev.set()

    def _get_or_wait_peer_cert(self, peer_id: str, timeout: float = 1.5) -> bytes | None:
        with self._lock:
            if (p := self._peers.get(peer_id)) is not None and p.peer_der: return p.peer_der
            if cached := self._peer_certs.get(peer_id): return cached
            ev = self._peer_cert_events.setdefault(peer_id, threading.Event())
        ev.wait(timeout=timeout)
        with self._lock:
            p = self._peers.get(peer_id)
            return (p.peer_der if p and p.peer_der else None) or self._peer_certs.get(peer_id)

    def _set_paired(self, peer_id: str, paired: bool, cert_der: bytes | None = None) -> None:
        if paired and cert_der: self._cert_store.save_trusted_cert(peer_id, cert_der)
        elif not paired: self._cert_store.remove_trusted_cert(peer_id)
        with self._lock:
            if (p := self._peers.get(peer_id)) is not None:
                p.is_paired, p.pair_requested_by_peer, p.pair_requested_by_us = paired, False, False
                if cert_der: p.peer_der = cert_der
        self._emit_change()

    def _handle_connection(self, raw: socket.socket, peer_ip: str, incoming: bool, *, spawn_reader: bool = False) -> bool:
        tls_sock = None
        try:
            raw.settimeout(5.0)
            if not incoming: raw.sendall(self._identity(tls_reverse=True))
            info = _proto.parse_identity_packet(line, self._device_id) if (line := _tls.recv_identity_line(raw)) else None
            if not info: return _tls.close_quietly(raw) or False
            peer_id, peer_tcp, body = info
            if incoming: raw.sendall(self._identity())
            is_probe, trusted = incoming and bool(body.get("_paron_cert_probe")), self._cert_store.is_trusted(peer_id)
            if is_probe and trusted: return _tls.close_quietly(raw) or False
            # KDE Connect TLS rolü: TCP kabul eden -> TLS Client; başlatan -> TLS Server
            server_side = not incoming
            tls_sock = self._cert_store.build_ssl_context(server_side, peer_id if trusted else None).wrap_socket(raw, server_side=server_side)
            peer_der = tls_sock.getpeercert(binary_form=True)
            if is_probe:
                if peer_der: self._record_peer_cert(peer_id, peer_der)
                _tls.close_quietly(tls_sock)
                return bool(peer_der)
            if trusted and (not peer_der or not self._cert_store.verify_peer_cert(peer_id, peer_der)):
                logger.warning("MITM koruması: %s sertifika parmak izi uyuşmadı.", peer_id)
                return _tls.close_quietly(tls_sock) or False
            if peer_der: self._record_peer_cert(peer_id, peer_der)
            if incoming and not trusted and body.get("_paron_tls_reverse") and peer_tcp > 0:
                self._spawn(_tls.probe_reverse_cert, self._cert_store, peer_ip, peer_tcp, self._identity(cert_probe=True), name=f"paron-kde-probe-{peer_id[:8]}")
            elif not incoming and not trusted and not peer_der and self._configured_udp_port > 0:
                self._send_udp_identity(peer_ip, self._configured_udp_port)
            tls_sock.settimeout(0.5)
            with self._lock:
                peer = self._peers.setdefault(peer_id, _proto.PeerSession(peer_id, str(body.get("deviceName") or peer_id)))
                old_sock = _proto.update_peer_from_identity(peer, body, peer_ip, peer_tcp, tls_sock, trusted, peer_der or self._peer_certs.get(peer_id))
            if old_sock is not None and old_sock is not tls_sock: _tls.close_quietly(old_sock)
            self._emit_change()
            self._spawn(self._read_loop, peer_id, tls_sock, name=f"paron-kde-rx-{peer_id[:8]}") if spawn_reader else self._read_loop(peer_id, tls_sock)
            return True
        except (OSError, ssl.SSLError, ValueError):
            logger.debug("Eş bağlantı/TLS hatası (%s).", peer_ip, exc_info=True)
            _tls.close_quietly(tls_sock or raw)
            return False

    def _read_loop(self, peer_id: str, sock: ssl.SSLSocket) -> None:
        try:
            for line in _tls.iter_socket_lines(sock, self._stop_event):
                if pkt := _proto.parse_packet_line(line): self._handle_packet(peer_id, pkt)
        except (OSError, ssl.SSLError): pass
        finally:
            _tls.close_quietly(sock)
            with self._lock:
                peer = self._peers.get(peer_id)
                if changed := bool(peer is not None and peer.sock is sock): peer.sock, peer.is_reachable = None, False
            if changed: self._emit_change()

    def _handle_packet(self, peer_id: str, pkt: dict[str, Any]) -> None:
        pkt_type, body = pkt.get("type"), pkt.get("body") or {}
        if pkt_type == "kdeconnect.sftp": return self._sftp.handle_sftp_packet(peer_id, body)
        if pkt_type in ("kdeconnect.contacts.response_uids_timestamps", "kdeconnect.contacts.response_vcards"):
            return self._contacts.handle_packet(peer_id, pkt_type, body)
        with self._lock:
            peer = self._peers.get(peer_id)
            event = _proto.apply_peer_packet(peer, pkt) if peer is not None else None
            we_req = bool(peer and (peer.pair_requested_by_us or peer.is_paired))
        if event == "pair_true" and we_req:
            if cert_der := self._get_or_wait_peer_cert(peer_id, timeout=1.5): self._set_paired(peer_id, True, cert_der)
        elif event == "pair_true":
            with self._lock:
                if (p := self._peers.get(peer_id)) is not None: p.pair_requested_by_peer = True
            self._emit_change()
        elif event == "pair_false": self._set_paired(peer_id, False)
        elif event == "changed" or event is True: self._emit_change()

    def _send_packet(self, kde_id: str, packet: dict[str, Any], *, require_paired: bool = True) -> bool:
        with self._lock:
            peer = self._peers.get(kde_id.strip())
            if peer is None or peer.sock is None or not peer.is_reachable or (require_paired and not peer.is_paired): return False
            sock, send_lock = peer.sock, peer.send_lock
        try:
            with send_lock: sock.sendall(_proto.serialize_packet(packet))
            return True
        except OSError: return False

    def get_device_state(self, kde_id: str) -> KdeDeviceState | None:
        if not _tls.is_valid_peer_id(clean_id := kde_id.strip()): return None
        with self._lock:
            if (peer := self._peers.get(clean_id)) is not None: return _proto.peer_to_state(peer, self._cert_store.is_trusted(clean_id))
        return KdeDeviceState(clean_id, clean_id, "phone", False, True) if self._cert_store.is_trusted(clean_id) else None
    def scan_devices(self) -> list[KdeDeviceState]:
        with self._lock: items = {pid: _proto.peer_to_state(p, self._cert_store.is_trusted(pid)) for pid, p in self._peers.items()}
        for tid in self._cert_store.list_trusted_ids(): items.setdefault(tid, KdeDeviceState(tid, tid, "phone", False, True))
        return list(items.values())
    def scan_as_detected(self) -> list[DetectedDevice]:
        return [DetectedDevice((DeviceIdentity("kdeconnect_id", d.device_id),), d.name or d.device_id, "Paron LAN", d.device_type, frozenset({"wifi"}), d.is_paired, d.battery_level) for d in self.scan_devices() if d.is_reachable and _is_mobile_device_type(d.device_type)]
    def list_paired_devices(self) -> list[BridgeDeviceInfo]:
        return [BridgeDeviceInfo(d.device_id, d.name or d.device_id, d.is_reachable, d.is_paired, d.battery_level) for d in self.scan_devices() if d.is_paired]
    def get_custom_device_ips(self) -> list[str]: return self._cert_store.load_custom_ips()
    def add_custom_device_ip(self, ip_address: str) -> bool:
        if not (cleaned := _valid_host_or_ip(ip_address)): return False
        if cleaned not in (current := self._cert_store.load_custom_ips()): self._cert_store.save_custom_ips([*current, cleaned])
        self.force_refresh(); return True

    def has_incoming_pair_request(self, kde_id: str) -> bool:
        """Hedef eş cihazdan gelen bekleyen eşleştirme isteği olup olmadığını döner."""
        if not (clean_id := kde_id.strip()):
            return False
        with self._lock:
            peer = self._peers.get(clean_id)
            return bool(peer is not None and peer.is_reachable and getattr(peer, "pair_requested_by_peer", False))

    def request_pairing(self, kde_id: str) -> bool:
        clean_id = kde_id.strip()
        with self._lock:
            peer = self._peers.get(clean_id)
            if peer is None or not peer.is_reachable: return False
            peer.pair_requested_by_us, peer_asked = True, peer.pair_requested_by_peer
        if peer_asked: return self.accept_pairing(clean_id)
        if self._send_packet(clean_id, _proto.make_pair_packet(True), require_paired=False): return True
        with self._lock:
            if (p := self._peers.get(clean_id)) is not None: p.pair_requested_by_us = False
        return False

    def accept_pairing(self, kde_id: str) -> bool:
        clean_id = kde_id.strip()
        if not (cert_der := self._get_or_wait_peer_cert(clean_id, timeout=1.5)) or not self._send_packet(clean_id, _proto.make_pair_packet(True), require_paired=False): return False
        self._set_paired(clean_id, True, cert_der)
        return True

    def unpair(self, kde_id: str) -> bool:
        if not _tls.is_valid_peer_id(clean_id := kde_id.strip()): return False
        self._send_packet(clean_id, _proto.make_pair_packet(False), require_paired=False)
        self._set_paired(clean_id, False)
        return True

    def ring_device(self, kde_id: str) -> bool: return self._send_packet(kde_id, _proto.make_findmyphone_packet())
    def send_ping(self, kde_id: str, message: str = "") -> bool: return self._send_packet(kde_id, _proto.make_ping_packet(message))
    def share_url(self, kde_id: str, url: str) -> bool: return bool(cleaned := url.strip()) and self._send_packet(kde_id, _proto.make_share_url_packet(cleaned))
    def share_text(self, kde_id: str, text: str) -> bool: return self._send_packet(kde_id, _proto.make_share_text_packet(text))
    def send_clipboard(self, kde_id: str) -> bool: return (content := _read_system_clipboard()) is not None and self._send_packet(kde_id, _proto.make_clipboard_packet(content))
    def reply_notification(self, kde_id: str, reply_id: str, message: str) -> bool: return bool(rid := reply_id.strip()) and self._send_packet(kde_id, _proto.make_notification_reply_packet(rid, message))

    def get_connectivity_report(self, kde_id: str) -> tuple[int | None, str]:
        if not (clean_id := _valid_segment(kde_id)): return None, ""
        with self._lock: peer = self._peers.get(clean_id)
        return (peer.cell_level, peer.cell_type) if peer is not None else (None, "")
    def ensure_sftp_mounted(self, kde_id: str, *, auto_mount: bool = True) -> Path | None:
        return self._sftp.mount(clean_id, lambda pkt: self._send_packet(clean_id, pkt), auto_mount=auto_mount) if (clean_id := _valid_segment(kde_id)) else None
    def get_storage_info(self, kde_id: str, *, auto_mount: bool = True) -> None: return None
    def send_sms(self, kde_id: str, phone_number: str, message: str) -> tuple[bool, str]:
        if not (clean_id := _valid_segment(kde_id)): return False, "Geçerli bir cihaz kimliği belirtilmedi."
        if not (clean_num := phone_number.strip()) or not message or not message.strip(): return False, "Numara ve mesaj boş olamaz."
        ok = self._send_packet(clean_id, _plugins.make_sms_send_packet(clean_num, message))
        return (True, "SMS gönderim isteği telefona iletildi.") if ok else (False, "Cihaz bağlı veya eşleştirilmiş değil.")
    def export_contacts_vcf(self, kde_id: str, output_path: Path, timeout: float = 10.0) -> tuple[bool, str]:
        if not (clean_id := _valid_segment(kde_id)): return False, "Geçerli bir cihaz kimliği belirtilmedi."
        return self._contacts.export_vcf(clean_id, output_path, lambda pkt: self._send_packet(clean_id, pkt), timeout=timeout)
    def list_notifications(self, kde_id: str) -> list[KdeNotification]:
        with self._lock: return list(p.notifications.values()) if (p := self._peers.get(kde_id.strip())) is not None else []
    def dismiss_notification(self, kde_id: str, notification_id: str) -> bool:
        if not (nid := _valid_segment(notification_id)) or not self._send_packet(kde_id, _proto.make_notification_dismiss_packet(nid)): return False
        with self._lock:
            if (p := self._peers.get(kde_id.strip())) is not None: p.notifications.pop(nid, None)
        self._emit_change(); return True
    def share_file(self, kde_id: str, file_path: Path | str) -> bool:
        clean_id, path = kde_id.strip(), _proto.resolve_local_file(file_path)
        if path is None or not path.is_file() or not self._cert_store.is_trusted(clean_id): return False
        try: psrv, payload_port = _tls.open_payload_server(self._bind_host)
        except OSError: return False
        def _discard(srv: socket.socket) -> None:
            with self._lock: self._payload_servers.discard(srv)
        with self._lock: self._payload_servers.add(psrv)
        self._spawn(_tls.serve_tls_payload, self._cert_store, psrv, path, clean_id, self._stop_event, _discard, name=f"paron-kde-tx-{payload_port}")
        if not self._send_packet(clean_id, _proto.make_share_file_packet(path.name, path.stat().st_size, payload_port)):
            _discard(psrv); _tls.close_quietly(psrv); return False
        return True


__all__ = ["NativeKdeConnectEngine"]
