"""ADB üzerinden gerçek marka/model, Wi-Fi ve hücresel şebeke telemetrisi."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

_CELL_TYPE_MAP = {
    "Nr": "5G",
    "Lte": "4G",
    "Wcdma": "3G",
    "Tdscdma": "3G",
    "Gsm": "2G",
    "Cdma": "2G",
}

_WIFI_SSID_RE = re.compile(r"SSID:\s*([^,\r\n]+)")
_WIFI_RSSI_RE = re.compile(r"RSSI:\s*(-?\d+)")
_PRIMARY_CELL_RE = re.compile(r"primary=CellSignalStrength(Nr|Lte|Wcdma|Tdscdma|Gsm|Cdma)\b")
_REGISTERED_ALPHA_RE = re.compile(
    r"mRegistered=YES\b.*?\bmAlphaLong=([^\r\n}]*?)(?=\s+m[A-Z][A-Za-z0-9_]*=|\s*})"
)
_SHELL_SEP = "__PARON_TELEMETRY_SEP__"


@dataclass(frozen=True, slots=True)
class DeviceTelemetry:
    """ADB üzerinden okunan cihaz donanım ve ağ sinyali özeti."""

    manufacturer: str = ""
    model: str = ""
    market_name: str = ""
    wifi_ssid: str = ""
    wifi_rssi: int | None = None
    wifi_level: int | None = None
    cell_level: int | None = None
    cell_type: str = ""
    carrier: str = ""
    sim_signals: tuple[tuple[int, str, str], ...] = ()
    bluetooth_on: bool = False
    nfc_on: bool = False
    location_on: bool = False

    @property
    def display_brand_model(self) -> str:
        """Pazarlama adı öncelikli, temiz marka/model metnini döner."""
        mfg = self.manufacturer.strip()
        mdl = self.model.strip()
        mkt = self.market_name.strip()
        if mkt:
            if mfg and mfg.casefold() not in mkt.casefold():
                return f"{mfg} {mkt}".strip()
            return mkt
        return f"{mfg} {mdl}".strip()


def rssi_to_level(rssi: int | None) -> int | None:
    """Wi-Fi RSSI (dBm) değerini 0..4 sinyal seviyesine dönüştürür."""
    if rssi is None or rssi <= -120:
        return None
    if rssi >= -55:
        return 4
    if rssi >= -67:
        return 3
    if rssi >= -78:
        return 2
    if rssi >= -88:
        return 1
    return 0


def parse_wifi_signal(stdout: str) -> tuple[str, int | None, int | None]:
    """`dumpsys wifi` çıktısından bağlı Wi-Fi SSID, RSSI ve seviyesini ayrıştırır."""
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if "mWifiInfo" not in line or "Supplicant state: COMPLETED" not in line:
            continue
        ssid = ""
        if ssid_match := _WIFI_SSID_RE.search(line):
            raw_ssid = ssid_match.group(1).strip()
            if len(raw_ssid) >= 2 and raw_ssid[0] == '"' and raw_ssid[-1] == '"':
                raw_ssid = raw_ssid[1:-1].strip()
            if raw_ssid.lower() != "<unknown ssid>":
                ssid = raw_ssid
        rssi: int | None = None
        if rssi_match := _WIFI_RSSI_RE.search(line):
            try:
                rssi = int(rssi_match.group(1))
            except ValueError:
                rssi = None
        return ssid, rssi, rssi_to_level(rssi)
    return "", None, None


def _extract_primary_cell(line: str) -> tuple[int | None, str]:
    primary_match = _PRIMARY_CELL_RE.search(line)
    if not primary_match:
        return None, ""
    raw_kind = primary_match.group(1)
    cell_type = _CELL_TYPE_MAP.get(raw_kind, "")
    block_match = re.search(
        rf"CellSignalStrength{raw_kind}\b(.*?)(?=,m[A-Z][A-Za-z0-9_]*=|,\s*primary=|\}}|$)",
        line,
    )
    if not block_match:
        return None, cell_type
    lvl_match = re.search(r"\b(?:mLevel|level)\s*=\s*(\d+)", block_match.group(1))
    if not lvl_match:
        return None, cell_type
    level = int(lvl_match.group(1))
    return (level if 0 <= level <= 4 else None), cell_type


def parse_telephony_signal(stdout: str) -> tuple[int | None, str, str]:
    """`dumpsys telephony.registry` çıktısından şebeke seviyesi, tipi ve operatörü okur."""
    cell_level: int | None = None
    cell_type = ""
    carrier = ""

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if "mSignalStrength" in line and (not cell_type or not cell_level):
            lvl, ctype = _extract_primary_cell(line)
            if ctype and (not cell_type or (lvl is not None and lvl > (cell_level or 0))):
                cell_level, cell_type = lvl, ctype
        if not carrier and "mRegistered=YES" in line:
            if alpha_match := _REGISTERED_ALPHA_RE.search(line):
                candidate = alpha_match.group(1).strip()
                if candidate and candidate.lower() != "null":
                    carrier = candidate

    return cell_level, cell_type, carrier


def parse_all_sim_signals(stdout: str) -> tuple[tuple[int, str, str], ...]:
    """`dumpsys telephony.registry` çıktısındaki tüm aktif SIM hatlarını ayrıştırır."""
    signals: list[tuple[int, str]] = []
    cell_info_matches: list[list[str]] = []
    fallback_carriers: list[str] = []

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if "mSignalStrength" in line:
            lvl, ctype = _extract_primary_cell(line)
            if ctype or lvl is not None:
                signals.append((lvl if lvl is not None else 0, ctype))
        if "mCellInfo" in line:
            found = [
                c.strip()
                for c in _REGISTERED_ALPHA_RE.findall(line)
                if c.strip() and c.strip().lower() != "null"
            ]
            cell_info_matches.append(found)
        elif "mRegistered=YES" in line:
            for c in _REGISTERED_ALPHA_RE.findall(line):
                cleaned = c.strip()
                if cleaned and cleaned.lower() != "null":
                    fallback_carriers.append(cleaned)

    if not signals:
        return ()

    if len(cell_info_matches) == 1 and len(signals) > 1 and len(cell_info_matches[0]) > 1:
        carriers = cell_info_matches[0]
    elif cell_info_matches:
        carriers = [items[0] if items else "" for items in cell_info_matches]
    else:
        carriers = fallback_carriers

    return tuple(
        (lvl, ctype, carriers[idx] if idx < len(carriers) else "")
        for idx, (lvl, ctype) in enumerate(signals)
    )


def parse_system_toggles(bt_raw: str, loc_raw: str, nfc_raw: str) -> tuple[bool, bool, bool]:
    """Bluetooth, Konum ve NFC durum çıktılarını `(bluetooth_on, location_on, nfc_on)` olarak döner."""
    bluetooth_on = (bt_raw or "").strip() == "1"

    loc_clean = (loc_raw or "").strip()
    try:
        location_on = int(loc_clean) > 0
    except ValueError:
        location_on = False

    nfc_clean = (nfc_raw or "").strip()
    nfc_val = nfc_clean.split("=", 1)[-1].strip().casefold() if "=" in nfc_clean else nfc_clean.casefold()
    nfc_on = nfc_val in ("state_on", "on") or "state_on" in nfc_clean.casefold()
    return bluetooth_on, location_on, nfc_on


def fetch_adb_telemetry(serial: str, timeout: float = 6.0) -> DeviceTelemetry | None:
    """Tek `adb shell` çağrısıyla cihaz donanım, Wi-Fi, şebeke ve bağlantı durumlarını toplar."""
    cleaned_serial = serial.strip()
    if not cleaned_serial:
        return None

    shell_script = (
        f"getprop ro.product.manufacturer; echo '{_SHELL_SEP}'; "
        f"getprop ro.product.model; echo '{_SHELL_SEP}'; "
        f"getprop ro.product.marketname; echo '{_SHELL_SEP}'; "
        f"getprop ro.vendor.oplus.market.name; echo '{_SHELL_SEP}'; "
        f"dumpsys wifi 2>/dev/null | grep -m 3 -E 'mWifiInfo|RSSI:'; echo '{_SHELL_SEP}'; "
        f"dumpsys telephony.registry 2>/dev/null | grep -m 6 -E 'mSignalStrength|mCellInfo'; echo '{_SHELL_SEP}'; "
        f"settings get global bluetooth_on 2>/dev/null; echo '{_SHELL_SEP}'; "
        f"settings get secure location_mode 2>/dev/null; echo '{_SHELL_SEP}'; "
        "dumpsys nfc 2>/dev/null | grep -m 1 mState=; true"
    )
    try:
        proc = subprocess.run(
            ["adb", "-s", cleaned_serial, "shell", shell_script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None

    if proc.returncode != 0:
        return None

    parts = proc.stdout.split(_SHELL_SEP)
    if len(parts) < 6:
        return None

    manufacturer = parts[0].strip()
    model = parts[1].strip()
    market_name = parts[2].strip() or parts[3].strip()
    wifi_ssid, wifi_rssi, wifi_level = parse_wifi_signal(parts[4])
    cell_level, cell_type, carrier = parse_telephony_signal(parts[5])
    sim_signals = parse_all_sim_signals(parts[5])
    bt_raw = parts[6] if len(parts) > 6 else ""
    loc_raw = parts[7] if len(parts) > 7 else ""
    nfc_raw = parts[8] if len(parts) > 8 else ""
    bluetooth_on, location_on, nfc_on = parse_system_toggles(bt_raw, loc_raw, nfc_raw)

    return DeviceTelemetry(
        manufacturer=manufacturer,
        model=model,
        market_name=market_name,
        wifi_ssid=wifi_ssid,
        wifi_rssi=wifi_rssi,
        wifi_level=wifi_level,
        cell_level=cell_level,
        cell_type=cell_type,
        carrier=carrier,
        sim_signals=sim_signals,
        bluetooth_on=bluetooth_on,
        nfc_on=nfc_on,
        location_on=location_on,
    )


__all__ = [
    "DeviceTelemetry",
    "fetch_adb_telemetry",
    "parse_all_sim_signals",
    "parse_system_toggles",
    "parse_telephony_signal",
    "parse_wifi_signal",
    "rssi_to_level",
]
