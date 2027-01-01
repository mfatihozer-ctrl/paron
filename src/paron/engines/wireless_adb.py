"""Kablosuz ADB (`adb pair`, `adb connect`, `adb disconnect`) yardımcı motoru."""

from __future__ import annotations

import ipaddress
import socket
import subprocess
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

from paron.engines.wireless_adb_discovery import (
    discover_dynamic_adb_endpoints,
    discover_kdeconnect_peer_ips,
)
from paron.i18n import _

_ADB_UNAVAILABLE_MSG = "adb komutu sistemde bulunamadı. Lütfen android-tools/adb paketini kurun."


def validate_host_port(host_port: str) -> str:
    """`IP:PORT` biçimini doğrular; boşluksuz ve port `1..65535` aralığında olmalıdır."""
    if not isinstance(host_port, str) or not host_port or any(ch.isspace() for ch in host_port):
        raise ValueError("Geçerli bir IP:PORT adresi girin (boşluk içeremez).")

    host, sep, port_str = host_port.rpartition(":")
    if not sep or not host or not port_str:
        raise ValueError("Adres IP:PORT biçiminde olmalıdır (ör. 192.168.1.42:5555).")

    if host.startswith("[") and host.endswith("]"):
        ip_text = host[1:-1]
    elif ":" in host:
        raise ValueError("IPv6 adresleri köşeli parantez içinde yazılmalıdır (ör. [::1]:5555).")
    else:
        ip_text = host

    try:
        ipaddress.ip_address(ip_text)
    except ValueError as exc:
        raise ValueError(f"Geçersiz IP adresi: {ip_text}") from exc

    if not port_str.isascii() or not port_str.isdigit():
        raise ValueError(f"Geçersiz port numarası: {port_str}")

    port = int(port_str)
    if not 1 <= port <= 65535:
        raise ValueError(f"Port numarası 1 ile 65535 arasında olmalıdır: {port}")

    return host_port


def _run_adb_command(args: list[str], timeout: float) -> tuple[bool, int | None, str]:
    try:
        proc = subprocess.run(
            ["adb", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except FileNotFoundError:
        return False, None, _ADB_UNAVAILABLE_MSG
    except subprocess.TimeoutExpired:
        return False, None, f"adb komutu zaman aşımına uğradı ({timeout:.0f} sn)."
    except OSError as exc:
        return False, None, f"adb komutu çalıştırılamadı: {exc}"

    parts = [part.strip() for part in (proc.stdout, proc.stderr) if part and part.strip()]
    output = "\n".join(parts)
    returncode = proc.returncode if isinstance(getattr(proc, "returncode", None), int) else 0
    return True, returncode, output


def adb_pair_wireless(
    host_port: str,
    pairing_code: str,
    timeout: float = 20.0,
) -> tuple[bool, str]:
    """`adb pair <host:port> <code>` ile Android kablosuz hata ayıklama eşleştirmesi yapar."""
    try:
        validated = validate_host_port(host_port)
    except ValueError as exc:
        return False, str(exc)

    if not isinstance(pairing_code, str) or not pairing_code.strip() or any(
        ch.isspace() for ch in pairing_code.strip()
    ):
        return False, "Geçerli bir kablosuz eşleştirme kodu girin."

    code = pairing_code.strip()
    executed, _rc, output = _run_adb_command(["pair", validated, code], timeout=timeout)
    if not executed:
        return False, output

    if "successfully paired" in output.lower():
        return True, output
    return False, output or f"{validated} ile eşleştirme başarısız oldu."


def adb_connect_wireless(host_port: str, timeout: float = 15.0) -> tuple[bool, str]:
    """`adb connect <host:port>` ile cihaza kablosuz ADB bağlantısı kurar."""
    try:
        validated = validate_host_port(host_port)
    except ValueError as exc:
        return False, str(exc)

    executed, _rc, output = _run_adb_command(["connect", validated], timeout=timeout)
    if not executed:
        return False, output

    lowered = output.lower()
    if "connected to" in lowered or "already connected" in lowered:
        return True, output
    return False, output or f"{validated} adresine bağlanılamadı."


def adb_disconnect_wireless(host_port: str, timeout: float = 10.0) -> tuple[bool, str]:
    """`adb disconnect <host:port>` ile kablosuz ADB bağlantısını sonlandırır."""
    try:
        validated = validate_host_port(host_port)
    except ValueError as exc:
        return False, str(exc)

    executed, rc, output = _run_adb_command(["disconnect", validated], timeout=timeout)
    if not executed:
        return False, output

    lowered = output.lower()
    has_error = any(token in lowered for token in ("error", "no such device", "cannot", "failed"))
    if not has_error and ("disconnected" in lowered or rc == 0):
        return True, output or f"{validated} kablosuz ADB bağlantısı kesildi."
    return False, output or f"{validated} bağlantısı kesilemedi."


def _parse_mdns_service_type(stdout: str, service_type: str) -> list[str]:
    if not isinstance(stdout, str) or not stdout.strip():
        return []
    endpoints: list[str] = []
    seen: set[str] = set()
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of discovered"):
            continue
        parts = line.split()
        if not any(part.rstrip(".") == service_type for part in parts):
            continue
        for token in reversed(parts):
            try:
                endpoint = validate_host_port(token)
            except ValueError:
                continue
            if endpoint not in seen:
                seen.add(endpoint)
                endpoints.append(endpoint)
            break
    return endpoints


def parse_mdns_services(stdout: str) -> list[str]:
    """`adb mdns services` çıktısındaki `_adb-tls-connect._tcp` uç noktalarını çıkarır."""
    return _parse_mdns_service_type(stdout, "_adb-tls-connect._tcp")


def parse_mdns_pairing_services(stdout: str) -> list[str]:
    """`adb mdns services` çıktısındaki `_adb-tls-pairing._tcp` uç noktalarını çıkarır."""
    return _parse_mdns_service_type(stdout, "_adb-tls-pairing._tcp")


def discover_mdns_adb_endpoints(timeout: float = 3.0) -> list[str]:
    """`adb mdns services` çıktısından kablosuz ADB uç noktalarını keşfeder."""
    try:
        executed, rc, output = _run_adb_command(["mdns", "services"], timeout=timeout)
    except Exception:
        return []
    if not executed or rc != 0:
        return []
    return parse_mdns_services(output)


def discover_mdns_pairing_endpoints(timeout: float = 3.0) -> list[str]:
    """`adb mdns services` çıktısından kablosuz ADB eşleme (`_adb-tls-pairing._tcp`) uç noktalarını keşfeder."""
    try:
        executed, rc, output = _run_adb_command(["mdns", "services"], timeout=timeout)
    except Exception:
        return []
    if not executed or rc != 0:
        return []
    return parse_mdns_pairing_services(output)


def get_adb_hardware_serial(serial: str, timeout: float = 3.0) -> str | None:
    """`adb -s <serial> shell getprop ro.serialno` ile donanım seri numarasını okur."""
    clean_serial = serial.strip() if isinstance(serial, str) else ""
    if not clean_serial:
        return None
    try:
        proc = subprocess.run(
            ["adb", "-s", clean_serial, "shell", "getprop", "ro.serialno"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    raw = (proc.stdout or "").strip()
    if not raw:
        return None
    hw_serial = raw.splitlines()[0].strip()
    if not hw_serial or hw_serial.lower() == "unknown" or hw_serial.lower().startswith("error:"):
        return None
    return hw_serial


def adb_enable_tcpip(serial: str, port: int = 5555, timeout: float = 10.0) -> tuple[bool, str]:
    """`adb -s <serial> tcpip <port>` ile cihazın kablosuz ADB portunu sabitler."""
    clean_serial = serial.strip() if isinstance(serial, str) else ""
    if not clean_serial:
        return False, "Geçerli bir ADB seri numarası gerekli."
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        return False, f"Port numarası 1 ile 65535 arasında olmalıdır: {port}"

    executed, rc, output = _run_adb_command(["-s", clean_serial, "tcpip", str(port)], timeout=timeout)
    if not executed:
        return False, output

    lowered = output.lower()
    has_error = any(token in lowered for token in ("error:", "cannot", "failed", "offline", "unauthorized", "not found"))
    if "restarting in tcp mode" in lowered or (rc == 0 and not has_error):
        return True, output or f"ADB {port} portuna sabitlendi."
    return False, output or f"ADB {port} portuna sabitlenemedi."


def _parse_neigh_ipv4(stdout: str) -> list[str]:
    ips: list[str] = []
    seen: set[str] = set()
    for raw_line in stdout.splitlines():
        tokens = raw_line.strip().split()
        if not tokens or "FAILED" in tokens:
            continue
        candidate = tokens[0]
        try:
            addr = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if addr.version != 4 or addr.is_loopback or addr.is_multicast or addr.is_unspecified:
            continue
        if candidate not in seen:
            seen.add(candidate)
            ips.append(candidate)
    return ips


def discover_lan_adb_5555_endpoints(timeout: float = 0.4) -> list[str]:
    """`ip -4 neigh show` yerel IPv4 komşularında 5555 portunu paralel yoklar."""
    try:
        proc = subprocess.run(
            ["ip", "-4", "neigh", "show"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            shell=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return []
    if getattr(proc, "returncode", 1) != 0:
        return []

    ips = _parse_neigh_ipv4(proc.stdout or "")
    if not ips:
        return []

    probe_timeout = max(0.0, float(timeout))

    def _probe(ip: str) -> str | None:
        try:
            with socket.create_connection((ip, 5555), timeout=probe_timeout):
                return f"{ip}:5555"
        except OSError:
            return None

    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            return [ep for ep in pool.map(_probe, ips) if ep]
    except Exception:
        return []


def _extract_ipv4_hosts(endpoints: list[str]) -> list[str]:
    hosts: list[str] = []
    for raw in endpoints or []:
        ep = raw.strip() if isinstance(raw, str) else ""
        host, sep, _port = ep.rpartition(":")
        candidate = host[1:-1] if (sep and host.startswith("[") and host.endswith("]")) else (host if sep else ep)
        try:
            addr = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if addr.version == 6 and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if addr.version == 4 and not addr.is_loopback and not addr.is_multicast and not addr.is_unspecified:
            hosts.append(str(addr))
    return hosts


def auto_reconnect_wireless(known_endpoints: list[str], timeout: float = 2.0) -> list[str]:
    """mDNS, LAN 5555, bilinen uç noktalar ve dinamik KDE Connect fallback ile bağlanmayı dener."""
    try:
        candidates: list[str] = []
        seen: set[str] = set()
        discovered = [
            *discover_mdns_adb_endpoints(timeout=timeout),
            *discover_lan_adb_5555_endpoints(),
            *(known_endpoints or []),
        ]
        for raw in discovered:
            ep = raw.strip() if isinstance(raw, str) else ""
            if ep and ep not in seen:
                seen.add(ep)
                candidates.append(ep)

        connected: list[str] = []
        for ep in candidates:
            ok, _msg = adb_connect_wireless(ep, timeout=timeout)
            if ok:
                connected.append(ep)
        if connected:
            return connected

        target_ips = [*discover_kdeconnect_peer_ips(), *_extract_ipv4_hosts(known_endpoints)]
        dynamic_candidates = [ep for ep in discover_dynamic_adb_endpoints(target_ips) if ep not in seen][:8]
        connected_hosts: set[str] = set()
        for ep in dynamic_candidates:
            host = ep.rpartition(":")[0]
            if host and host in connected_hosts:
                continue
            seen.add(ep)
            ok, _msg = adb_connect_wireless(ep, timeout=timeout)
            if ok:
                connected.append(ep)
                if host:
                    connected_hosts.add(host)
        return connected
    except Exception:
        return []


def _extract_endpoint_host(endpoint: str) -> str:
    """`host:port`, `[IPv6]:port` veya hostname biçimindeki uç noktadan host bilgisini ayıklar."""
    text = endpoint.strip() if isinstance(endpoint, str) else ""
    if not text:
        return ""
    if text.startswith("["):
        end_bracket = text.find("]")
        candidate = text[1:end_bracket].strip() if end_bracket != -1 else text
    else:
        host, sep, _port = text.rpartition(":")
        candidate = host if (sep and ":" not in host) else text
    try:
        addr = ipaddress.ip_address(candidate)
        if addr.version == 6 and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        return str(addr)
    except ValueError:
        return candidate.lower() if candidate else ""


def adb_pair_and_connect(
    pair_host_port: str,
    pairing_code: str,
    *,
    fallback_ips: Sequence[str] = (),
    timeout: float = 15.0,
    total_timeout: float = 12.0,
) -> tuple[bool, str, str]:
    """Kablosuz ADB eşlemesini yapıp mDNS veya hedef/KDE Connect IP dinamik port keşfiyle otomatik bağlanır."""
    deadline = time.monotonic() + max(1.0, float(total_timeout))
    remaining = deadline - time.monotonic()
    ok, msg = adb_pair_wireless(
        pair_host_port,
        pairing_code,
        timeout=min(float(timeout), max(0.5, remaining)),
    )
    if not ok:
        return False, "", msg

    clean_pair = pair_host_port.strip()
    target_host = _extract_endpoint_host(clean_pair)
    extracted = _extract_ipv4_hosts([clean_pair])
    target_ip = extracted[0] if extracted else ""
    connect_timeout = min(max(float(timeout), 2.0), 8.0)
    mdns_timeout = min(max(float(timeout), 1.0), 3.0)
    not_found_msg = _("Eşleme başarılı. Bağlantı portu otomatik bulunamadıysa aşağıdan elle bağlanabilirsiniz.")
    timeout_msg = _("Eşleme başarılı. Otomatik bağlantı zaman aşımına uğradı; aşağıdan elle bağlanabilirsiniz.")

    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            return True, "", timeout_msg

        seen: set[str] = set()
        mdns_endpoints: list[str] = []
        for raw in discover_mdns_adb_endpoints(timeout=min(mdns_timeout, remaining)):
            ep = raw.strip() if isinstance(raw, str) else ""
            if not ep or ep in seen:
                continue
            if target_host and _extract_endpoint_host(ep) != target_host:
                continue
            seen.add(ep)
            mdns_endpoints.append(ep)
        mdns_endpoints = mdns_endpoints[:8]

        for ep in mdns_endpoints:
            remaining = deadline - time.monotonic()
            if remaining <= 0.2:
                return True, "", timeout_msg
            conn_ok, _conn_msg = adb_connect_wireless(ep, timeout=min(connect_timeout, remaining))
            if conn_ok:
                return True, ep, _("Kablosuz ADB eşlendi ve otomatik bağlandı: {ep}").format(ep=ep)

        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            return True, "", timeout_msg

        if target_ip:
            peer_ips = [target_ip]
        elif target_host:
            peer_ips = []
        else:
            peer_ips = []
            for ip in (
                *_extract_ipv4_hosts(list(fallback_ips)),
                *discover_kdeconnect_peer_ips(),
            ):
                if ip not in peer_ips:
                    peer_ips.append(ip)

        dynamic_candidates = discover_dynamic_adb_endpoints(peer_ips, deadline=deadline) if peer_ips else []
        dynamic_endpoints = [
            ep for ep in dynamic_candidates
            if ep and ep not in seen and ep != clean_pair
            and (not target_host or _extract_endpoint_host(ep) == target_host)
        ][:8]
        for ep in dynamic_endpoints:
            remaining = deadline - time.monotonic()
            if remaining <= 0.2:
                return True, "", timeout_msg
            seen.add(ep)
            conn_ok, _conn_msg = adb_connect_wireless(ep, timeout=min(connect_timeout, remaining))
            if conn_ok:
                return True, ep, _("Kablosuz ADB eşlendi ve otomatik bağlandı: {ep}").format(ep=ep)
    except Exception:
        return True, "", not_found_msg

    return True, "", not_found_msg


__all__ = [
    "adb_connect_wireless",
    "adb_disconnect_wireless",
    "adb_enable_tcpip",
    "adb_pair_and_connect",
    "adb_pair_wireless",
    "auto_reconnect_wireless",
    "discover_dynamic_adb_endpoints",
    "discover_kdeconnect_peer_ips",
    "discover_lan_adb_5555_endpoints",
    "discover_mdns_adb_endpoints",
    "discover_mdns_pairing_endpoints",
    "get_adb_hardware_serial",
    "parse_mdns_pairing_services",
    "parse_mdns_services",
    "validate_host_port",
]
