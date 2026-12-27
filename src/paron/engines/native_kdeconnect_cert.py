"""Gömülü KDE Connect motoru için X.509 sertifika, güven deposu ve TLS soket yardımcıları."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import socket
import ssl
import subprocess
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

logger = logging.getLogger(__name__)
_CERT_VALID_DAYS = 3650
MAX_LINE_BYTES = 65536
_FILE_CHUNK_SIZE = 65536


def is_valid_peer_id(peer_id: str) -> bool:
    """Eş cihaz kimliğinin yol enjeksiyonuna karşı güvenli olup olmadığını doğrular."""
    cleaned = peer_id.strip()
    return bool(cleaned and "/" not in cleaned and "\\" not in cleaned and ".." not in cleaned and "\x00" not in cleaned)


def close_quietly(sock: socket.socket | None) -> None:
    """Soketi hata fırlatmadan kapatır."""
    if sock is None:
        return
    for fn in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
        try:
            fn()
        except OSError:
            pass


def recv_identity_line(sock: socket.socket) -> bytes | None:
    """TLS yükseltmesi öncesi düz metin satırını bayt tüketmeden okur."""
    buf = bytearray()
    while len(buf) < MAX_LINE_BYTES:
        if not (chunk := sock.recv(1)):
            return None
        if chunk == b"\n":
            return bytes(buf)
        buf.extend(chunk)
    return None


def bind_tcp_in_range(bind_host: str, port_range: tuple[int, int]) -> socket.socket:
    """Verilen port aralığında (veya `(0, 0)` rastgele portta) TCP dinleyici açar."""
    low, high = int(port_range[0]), int(port_range[1])
    ports = [0] if (low == 0 and high == 0) else list(range(min(low, high), max(low, high) + 1))
    last_err: OSError | None = None
    for port in ports:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind((bind_host, port))
            srv.listen(16)
            srv.settimeout(0.5)
            return srv
        except OSError as exc:
            last_err = exc
            srv.close()
    raise last_err or OSError("Kullanılabilir TCP portu bulunamadı.")


def bind_udp_socket(bind_host: str, udp_port: int) -> socket.socket | None:
    """Broadcast destekli UDP keşif soketi açar; başarısızsa `None` döner."""
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        udp.bind((bind_host, int(udp_port)))
        udp.settimeout(0.5)
        return udp
    except OSError:
        logger.warning("UDP keşif soketi bağlanamadı (port=%s); TCP sürüyor.", udp_port)
        udp.close()
        return None


def _write_file(path: Path, data: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, mode)


def _generate_cert_with_cryptography(device_id: str) -> tuple[bytes, bytes]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, device_id)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(issuer).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=_CERT_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return (
        cert.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()),
    )


def _generate_cert_with_openssl(device_id: str, cert_path: Path, key_path: Path) -> None:
    cmd = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key_path), "-out", str(cert_path), "-days", str(_CERT_VALID_DAYS), "-subj", f"/CN={device_id}"]
    subprocess.run(cmd, check=True, capture_output=True, timeout=30)
    os.chmod(key_path, 0o600)
    os.chmod(cert_path, 0o644)


class CertificateStore:
    """Yerel RSA-2048 cihaz kimliği, özel IP listesi ve eş sertifika parmak izi deposu."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = Path(base_dir)
        self._trusted_dir = self._base_dir / "trusted"
        self._device_id_path = self._base_dir / "device_id.txt"
        self._cert_path = self._base_dir / "certificate.pem"
        self._key_path = self._base_dir / "privateKey.pem"
        self._custom_ips_path = self._base_dir / "custom_ips.json"

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def _trusted_path(self, peer_id: str) -> Path | None:
        if not is_valid_peer_id(peer_id):
            return None
        candidate = (self._trusted_dir / f"{peer_id.strip()}.pem").resolve()
        try:
            candidate.relative_to(self._trusted_dir.resolve())
        except ValueError:
            return None
        return candidate

    def ensure_identity(self) -> tuple[str, Path, Path]:
        """Kalıcı cihaz kimliği ile self-signed RSA-2048 sertifika çiftini hazırlar."""
        self._base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._trusted_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        device_id = self._device_id_path.read_text(encoding="utf-8").strip() if self._device_id_path.is_file() else ""
        if not is_valid_peer_id(device_id):
            device_id = uuid.uuid4().hex
            _write_file(self._device_id_path, device_id.encode("ascii"), 0o644)
        need_cert = not (self._cert_path.is_file() and self._key_path.is_file() and self._cert_path.stat().st_size and self._key_path.stat().st_size)
        if need_cert:
            try:
                cert_pem, key_pem = _generate_cert_with_cryptography(device_id)
                _write_file(self._key_path, key_pem, 0o600)
                _write_file(self._cert_path, cert_pem, 0o644)
            except ImportError:
                logger.debug("cryptography bulunamadı; openssl CLI fallback kullanılıyor.")
                _generate_cert_with_openssl(device_id, self._cert_path, self._key_path)
        else:
            os.chmod(self._key_path, 0o600)
        return device_id, self._cert_path, self._key_path

    def list_trusted_ids(self) -> list[str]:
        return sorted(p.stem for p in self._trusted_dir.glob("*.pem") if is_valid_peer_id(p.stem)) if self._trusted_dir.is_dir() else []

    def is_trusted(self, peer_id: str) -> bool:
        path = self._trusted_path(peer_id)
        return bool(path is not None and path.is_file() and path.stat().st_size > 0)

    def get_trusted_cert_pem(self, peer_id: str) -> bytes | None:
        path = self._trusted_path(peer_id)
        if path is None or not path.is_file():
            return None
        try:
            data = path.read_bytes()
            return data if data.strip() else None
        except OSError:
            return None

    def save_trusted_cert(self, peer_id: str, cert_der: bytes) -> None:
        if (path := self._trusted_path(peer_id)) is None:
            raise ValueError(f"Geçersiz peer_id: {peer_id!r}")
        if not cert_der:
            raise ValueError("Kaydedilecek sertifika verisi boş olamaz.")
        self._trusted_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_file(path, ssl.DER_cert_to_PEM_cert(bytes(cert_der)).encode("ascii"), 0o644)

    def remove_trusted_cert(self, peer_id: str) -> None:
        if (path := self._trusted_path(peer_id)) is None:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def verify_peer_cert(self, peer_id: str, cert_der: bytes) -> bool:
        """Sunulan DER sertifikayı kayıtlı SHA-256 parmak iziyle sabit-zamanlı doğrular."""
        if not cert_der or (stored_pem := self.get_trusted_cert_pem(peer_id)) is None:
            return False
        try:
            stored_der = ssl.PEM_cert_to_DER_cert(stored_pem.decode("ascii"))
        except Exception:
            return False
        return hmac.compare_digest(hashlib.sha256(stored_der).digest(), hashlib.sha256(cert_der).digest())

    def load_custom_ips(self) -> list[str]:
        if not self._custom_ips_path.is_file():
            return []
        try:
            raw = json.loads(self._custom_ips_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return [str(item).strip() for item in raw if str(item).strip()] if isinstance(raw, list) else []

    def save_custom_ips(self, ips: list[str]) -> None:
        self._base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        cleaned: list[str] = []
        for entry in ips:
            if not (item := str(entry).strip()) or item in cleaned:
                continue
            try:
                ipaddress.ip_address(item)
            except ValueError:
                pass
            cleaned.append(item)
        _write_file(self._custom_ips_path, json.dumps(cleaned, ensure_ascii=False, indent=2).encode("utf-8"), 0o644)

    def build_ssl_context(self, server_side: bool, peer_id: str | None = None) -> ssl.SSLContext:
        """TLS 1.2+ bağlamı oluşturur; güvenilen eşlerde `CERT_REQUIRED` pinning uygular."""
        _, cert_path, key_path = self.ensure_identity()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server_side else ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version, ctx.check_hostname = ssl.TLSVersion.TLSv1_2, False
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        if (trusted_pem := self.get_trusted_cert_pem(peer_id) if peer_id else None) is not None:
            ctx.load_verify_locations(cadata=trusted_pem.decode("ascii"))
            ctx.verify_mode = ssl.CERT_REQUIRED
            if verify_strict := getattr(ssl, "VERIFY_X509_STRICT", 0):
                ctx.verify_flags &= ~verify_strict
        else:
            # Eşleşme öncesi bilinmeyen self-signed sertifikada stdlib `ssl` handshake reddetmesin;
            # istemci (`server_side=False`) yine `getpeercert(binary_form=True)` döner.
            ctx.verify_mode = ssl.CERT_NONE
        return ctx


def probe_reverse_cert(cert_store: CertificateStore, host: str, tcp_port: int, identity_bytes: bytes) -> None:
    """Eşleşme öncesi karşı tarafın `server_side=False` olarak gerçek TLS sertifikasını almasını sağlar."""
    raw = tls_sock = None
    try:
        raw = socket.create_connection((host, tcp_port), timeout=3.0)
        raw.settimeout(3.0)
        raw.sendall(identity_bytes)
        if not recv_identity_line(raw):
            return
        tls_sock = cert_store.build_ssl_context(True).wrap_socket(raw, server_side=True)
        tls_sock.settimeout(0.5)
        tls_sock.recv(1)
    except OSError:
        pass
    finally:
        close_quietly(tls_sock or raw)


def iter_socket_lines(sock: ssl.SSLSocket, stop_event: threading.Event) -> Iterator[bytes]:
    """TLS soketinden `\\n` ayrımlı satırları boyut sınırıyla güvenli üretir."""
    buf = bytearray()
    while not stop_event.is_set():
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            continue
        if not chunk:
            break
        buf.extend(chunk)
        while (nl := buf.find(b"\n")) != -1:
            yield bytes(buf[:nl])
            del buf[: nl + 1]
        if len(buf) > MAX_LINE_BYTES:
            break


def open_payload_server(bind_host: str) -> tuple[socket.socket, int]:
    """Dosya aktarımı için geçici TCP sunucu soketi açıp `(socket, port)` döner."""
    psrv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    psrv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        psrv.bind((bind_host, 0))
        psrv.listen(1)
        psrv.settimeout(30.0)
        return psrv, int(psrv.getsockname()[1])
    except OSError:
        psrv.close()
        raise


def serve_tls_payload(
    cert_store: CertificateStore,
    psrv: socket.socket,
    path: Path,
    peer_id: str,
    stop_event: threading.Event,
    on_done: object | None = None,
) -> None:
    """Güvenilen eş cihaza geçici TLS sunucusu üzerinden dosyayı akışlı gönderir."""
    conn = tls_conn = None
    try:
        conn, _ = psrv.accept()
        conn.settimeout(15.0)
        tls_conn = cert_store.build_ssl_context(True, peer_id).wrap_socket(conn, server_side=True)
        peer_der = tls_conn.getpeercert(binary_form=True)
        if not peer_der or not cert_store.verify_peer_cert(peer_id, peer_der):
            return
        with path.open("rb") as handle:
            while not stop_event.is_set() and (chunk := handle.read(_FILE_CHUNK_SIZE)):
                tls_conn.sendall(chunk)
    except (OSError, ssl.SSLError):
        logger.debug("Dosya payload aktarımı tamamlanamadı (%s).", path.name, exc_info=True)
    finally:
        if callable(on_done):
            on_done(psrv)
        close_quietly(tls_conn or conn)
        close_quietly(psrv)


__all__ = [
    "MAX_LINE_BYTES",
    "CertificateStore",
    "bind_tcp_in_range",
    "bind_udp_socket",
    "close_quietly",
    "is_valid_peer_id",
    "iter_socket_lines",
    "open_payload_server",
    "probe_reverse_cert",
    "recv_identity_line",
    "serve_tls_payload",
]
