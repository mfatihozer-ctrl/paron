"""mDNS engelli ağlarda KDE Connect üzerinden dinamik kablosuz ADB port keşfi."""

from __future__ import annotations

from contextlib import suppress
import errno
import ipaddress
import re
import selectors
import socket
import subprocess
import time

_KDECONNECT_MOUNT_RE = re.compile(r"kdeconnect@([^\s:/@]+):")
_KDECONNECT_PORT_RANGE = range(1714, 1765)


def _normalize_lan_ipv4(candidate: str) -> str | None:
    """Aday metni geçerli özel/LAN IPv4 adresine dönüştürür; uygun değilse `None` döner."""
    text = candidate.strip() if isinstance(candidate, str) else ""
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    text = text.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.version != 4 or addr.is_loopback or addr.is_multicast or addr.is_unspecified:
        return None
    return str(addr)


def _split_host_port(token: str) -> tuple[str, int] | None:
    host, sep, port_str = token.rpartition(":")
    if not sep or not host or not port_str.isascii() or not port_str.isdigit():
        return None
    port = int(port_str)
    return (host, port) if 1 <= port <= 65535 else None


def discover_kdeconnect_peer_ips() -> list[str]:
    """Bağlı KDE Connect cihazlarının LAN IPv4 adreslerini (`/proc/mounts` + `ss`) toplar."""
    ips: list[str] = []
    seen: set[str] = set()

    def _add(raw_ip: str) -> None:
        ip = _normalize_lan_ipv4(raw_ip)
        if ip and ip not in seen:
            seen.add(ip)
            ips.append(ip)

    with suppress(OSError):
        with open("/proc/mounts", "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                for match in _KDECONNECT_MOUNT_RE.finditer(line):
                    _add(match.group(1))

    try:
        proc = subprocess.run(
            ["ss", "-tnH", "state", "established"],
            capture_output=True, text=True, timeout=1.5, check=False, shell=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return ips
    if getattr(proc, "returncode", 1) != 0:
        return ips

    for raw_line in (proc.stdout or "").splitlines():
        tokens = raw_line.strip().split()
        if len(tokens) < 4:
            continue
        local, remote = _split_host_port(tokens[2]), _split_host_port(tokens[3])
        if local and remote and (local[1] in _KDECONNECT_PORT_RANGE or remote[1] in _KDECONNECT_PORT_RANGE):
            _add(remote[0])
    return ips


def _close_sock(sel: selectors.BaseSelector, sock: socket.socket, inflight: dict[socket.socket, float]) -> None:
    inflight.pop(sock, None)
    with suppress(Exception):
        sel.unregister(sock)
    with suppress(OSError):
        sock.close()


def scan_open_tcp_ports(
    ip: str, start_port: int = 30000, end_port: int = 49999,
    *, max_inflight: int = 256, per_port_timeout: float = 0.25, max_total_seconds: float = 6.0,
    max_open_ports: int = 8, deadline: float | None = None,
) -> list[int]:
    """Non-blocking `selectors` penceresiyle hedef IPv4 üzerindeki açık TCP portlarını tarar."""
    try:
        addr = ipaddress.ip_address(ip.strip() if isinstance(ip, str) else "")
    except ValueError:
        return []
    start, end = max(1, int(start_port)), min(65535, int(end_port))
    open_limit = max(0, int(max_open_ports))
    if addr.version != 4 or start > end or open_limit == 0:
        return []

    now = time.monotonic()
    if deadline is not None and (deadline - now) <= 0.1:
        return []

    window, port_timeout = max(1, int(max_inflight)), max(0.01, float(per_port_timeout))
    overall_deadline = now + max(0.05, float(max_total_seconds))
    if deadline is not None:
        overall_deadline = min(overall_deadline, deadline)
    target_ip = str(addr)
    sel = selectors.DefaultSelector()
    inflight: dict[socket.socket, float] = {}
    open_ports: list[int] = []
    next_port = start

    try:
        while (next_port <= end or inflight) and len(open_ports) < open_limit:
            now = time.monotonic()
            if now >= overall_deadline or (deadline is not None and (deadline - now) <= 0.1):
                break
            while next_port <= end and len(inflight) < window and len(open_ports) < open_limit:
                now = time.monotonic()
                if now >= overall_deadline:
                    break
                if deadline is not None:
                    remaining = deadline - now
                    if remaining <= 0.1:
                        break
                    effective_timeout = min(port_timeout, max(0.05, remaining))
                else:
                    effective_timeout = port_timeout
                port = next_port
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                except OSError:
                    if not inflight:
                        next_port = end + 1
                    break
                next_port += 1
                try:
                    sock.setblocking(False)
                    err = sock.connect_ex((target_ip, port))
                    if err == 0:
                        open_ports.append(port)
                        sock.close()
                        if len(open_ports) >= open_limit:
                            break
                    elif err in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EAGAIN):
                        sel.register(sock, selectors.EVENT_WRITE, port)
                        inflight[sock] = now + effective_timeout
                    else:
                        sock.close()
                except OSError:
                    with suppress(OSError):
                        sock.close()

            if len(open_ports) >= open_limit or not inflight:
                continue

            now = time.monotonic()
            if now >= overall_deadline or (deadline is not None and (deadline - now) <= 0.1):
                break
            wait_s = max(0.0, min(min(inflight.values()), overall_deadline) - now)
            if deadline is not None:
                wait_s = min(wait_s, max(0.0, deadline - now - 0.1))
            for key, _mask in sel.select(timeout=wait_s):
                sock, port = key.fileobj, key.data
                try:
                    if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                        open_ports.append(port)
                except OSError:
                    pass
                finally:
                    _close_sock(sel, sock, inflight)
                if len(open_ports) >= open_limit:
                    break

            now = time.monotonic()
            for sock in [s for s, dl in inflight.items() if now >= dl]:
                _close_sock(sel, sock, inflight)
    finally:
        for sock in list(inflight):
            _close_sock(sel, sock, inflight)
        sel.close()

    return sorted(set(open_ports))[:open_limit]


def discover_dynamic_adb_endpoints(
    target_ips: list[str], *, max_ips: int = 4, start_port: int = 30000, end_port: int = 49999,
    deadline: float | None = None,
) -> list[str]:
    """Hedef LAN IPv4 listesinde açık dinamik kablosuz ADB uç noktalarını (`IP:PORT`) bulur."""
    limit = max(0, int(max_ips))
    if limit == 0 or not target_ips:
        return []
    unique_ips: list[str] = []
    seen: set[str] = set()
    for raw_ip in target_ips:
        ip = _normalize_lan_ipv4(raw_ip)
        if ip and ip not in seen:
            seen.add(ip)
            unique_ips.append(ip)
            if len(unique_ips) >= limit:
                break
    endpoints: list[str] = []
    for ip in unique_ips:
        if deadline is not None and (deadline - time.monotonic()) <= 0.1:
            break
        for port in scan_open_tcp_ports(ip, start_port, end_port, deadline=deadline):
            endpoints.append(f"{ip}:{port}")
    return endpoints


__all__ = ["discover_dynamic_adb_endpoints", "discover_kdeconnect_peer_ips", "scan_open_tcp_ports"]
