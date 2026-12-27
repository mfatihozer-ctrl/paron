"""ADB üzerinden cihaz sağlığı, depolama, APK ve rehber/SMS yardımcıları."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$")
_CONTENT_ROW_RE = re.compile(r"^Row:\s+\d+\s*(.*)$")
_CONTENT_FIELD_SPLIT_RE = re.compile(r",\s*(?=[A-Za-z_][A-Za-z0-9_]*=)")

_BATTERY_HEALTH_MAP = {
    "2": "İyi", "3": "Aşırı Isınmış", "4": "Ölü", "5": "Yüksek Voltaj", "7": "Soğuk",
}
_BATTERY_STATUS_MAP = {"2": "Şarj Oluyor", "3": "Deşarj", "4": "Şarj Olmuyor", "5": "Dolu"}
_PERMISSION_MARKERS = (
    "securityexception", "permission denial", "requires android.permission",
    "not allowed to query", "access denied",
)
_PHONE_MIMETYPE = "vnd.android.cursor.item/phone_v2"
_EMAIL_MIMETYPE = "vnd.android.cursor.item/email_v2"


@dataclass(frozen=True)
class DeviceStorageInfo:
    """Android cihaz depolama bölümünün kullanım özeti."""
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent_used: float
    mount_point: str

@dataclass(frozen=True)
class BatteryHealthInfo:
    """Android cihaz pil sağlığı ve şarj durumu özeti."""
    level: int | None
    temperature_c: float | None
    voltage_mv: int | None
    health: str
    status: str
    technology: str

@dataclass(frozen=True)
class InstalledApp:
    """Cihazda kurulu kullanıcı uygulaması paketi ve APK yolu."""
    package_name: str
    apk_path: str

def _to_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None

def _clean_field(value: str | None) -> str:
    return "" if not value or value == "NULL" else value

def _vcard_escape(value: str) -> str:
    return value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").strip()


def parse_df_output(stdout: str) -> DeviceStorageInfo | None:
    """`adb shell df -k` çıktısından 1K blokları bayta çevirerek `DeviceStorageInfo` üretir."""
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not lines:
        return None

    candidates: list[list[str]] = []
    pending_fs = False
    for line in lines:
        if line.startswith("Filesystem"):
            pending_fs = False
            continue
        parts = line.split()
        if len(parts) >= 6:
            candidates.append(parts[-5:])
            pending_fs = False
        elif len(parts) == 1:
            pending_fs = True
        elif pending_fs and len(parts) == 5:
            candidates.append(parts)
            pending_fs = False
        else:
            pending_fs = False

    for total_raw, used_raw, free_raw, pct_raw, mount_point in candidates:
        total_kb, used_kb, free_kb = _to_int(total_raw), _to_int(used_raw), _to_int(free_raw)
        if total_kb is None or used_kb is None or free_kb is None:
            continue
        if total_kb < 0 or used_kb < 0 or free_kb < 0:
            continue
        total_bytes, used_bytes, free_bytes = total_kb * 1024, used_kb * 1024, free_kb * 1024
        try:
            percent_used = float(pct_raw.rstrip("%").strip())
        except ValueError:
            percent_used = round((used_bytes / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
        return DeviceStorageInfo(
            total_bytes=total_bytes, used_bytes=used_bytes, free_bytes=free_bytes,
            percent_used=percent_used, mount_point=mount_point,
        )
    return None


def parse_dumpsys_battery(stdout: str) -> BatteryHealthInfo:
    """`adb shell dumpsys battery` çıktısını `BatteryHealthInfo` modeline ayrıştırır."""
    fields: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip().lower()] = value.strip()

    temp_raw = _to_int(fields.get("temperature"))
    return BatteryHealthInfo(
        level=_to_int(fields.get("level")),
        temperature_c=round(temp_raw / 10.0, 1) if temp_raw is not None else None,
        voltage_mv=_to_int(fields.get("voltage")),
        health=_BATTERY_HEALTH_MAP.get(fields.get("health", ""), "Bilinmiyor"),
        status=_BATTERY_STATUS_MAP.get(fields.get("status", ""), "Bilinmiyor"),
        technology=fields.get("technology", ""),
    )


def parse_pm_packages(stdout: str) -> list[InstalledApp]:
    """`pm list packages -3 -f` çıktısını paket adına göre sıralı `InstalledApp` listesine çevirir."""
    apps: list[InstalledApp] = []
    seen: set[str] = set()
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("package:"):
            continue
        payload = line[len("package:") :]
        if "=" not in payload:
            continue
        apk_path, package_name = payload.rsplit("=", 1)
        apk_path, package_name = apk_path.strip(), package_name.strip()
        if not apk_path or not package_name or package_name in seen:
            continue
        seen.add(package_name)
        apps.append(InstalledApp(package_name=package_name, apk_path=apk_path))
    return sorted(apps, key=lambda app: app.package_name)


def parse_content_rows(stdout: str) -> list[dict[str, str]]:
    """`adb shell content query` satırlarını anahtar-değer sözlük listesine ayrıştırır."""
    raw_records: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line.strip() or line.strip() == "No result found.":
            continue
        match = _CONTENT_ROW_RE.match(line.lstrip())
        if match:
            raw_records.append(match.group(1))
        elif raw_records:
            raw_records[-1] = f"{raw_records[-1]}\n{line}"

    rows: list[dict[str, str]] = []
    for record in raw_records:
        if not record.strip():
            continue
        row: dict[str, str] = {}
        for part in _CONTENT_FIELD_SPLIT_RE.split(record):
            key, sep, val = part.partition("=")
            if sep:
                row[key.strip()] = val.strip()
        if row:
            rows.append(row)
    return rows


class AdbDeviceTools:
    """ADB üzerinden cihaz sağlığı, depolama, APK ve veri dışa aktarma yardımcıları."""

    def __init__(self, timeout: float = 30.0) -> None:
        self._timeout = timeout

    def is_available(self) -> bool:
        """Sistemde `adb` komutunun kurulu olup olmadığını döner."""
        return shutil.which("adb") is not None

    def _run_adb(self, serial: str, args: list[str]) -> tuple[bool, str, str]:
        cleaned_serial = serial.strip()
        if not cleaned_serial:
            return False, "", "ADB seri numarası boş olamaz."
        cmd = ["adb", "-s", cleaned_serial, *args]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self._timeout, check=False, shell=False
            )
        except FileNotFoundError:
            return False, "", "Sistemde `adb` komutu bulunamadı."
        except subprocess.TimeoutExpired:
            return False, "", "ADB komutu zaman aşımına uğradı."
        except OSError as exc:
            return False, "", f"ADB komutu çalıştırılamadı: {exc}"

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
            return False, proc.stdout, detail
        return True, proc.stdout, proc.stderr

    def _query_content(
        self, serial: str, uri: str, projection: str, label: str
    ) -> tuple[bool, list[dict[str, str]], str]:
        ok, stdout, detail = self._run_adb(
            serial, ["shell", "content", "query", "--uri", uri, "--projection", projection]
        )
        lowered = f"{stdout}\n{detail}".lower()
        if any(marker in lowered for marker in _PERMISSION_MARKERS):
            return False, [], (
                f"{label} verilerine erişilemedi: Android izin kısıtı veya cihaz kilidi nedeniyle okunamadı."
            )
        if not ok:
            return False, [], f"{label} sorgulanamadı: {detail}"
        rows = parse_content_rows(stdout)
        if not rows:
            return False, [], f"Dışa aktarılacak {label.lower()} kaydı bulunamadı (liste boş veya erişim yok)."
        return True, rows, ""

    def get_storage_info(self, serial: str) -> DeviceStorageInfo | None:
        """Cihazın `/data` (veya başarısızsa `/sdcard`) depolama bilgisini döner."""
        for mount in ("/data", "/sdcard"):
            ok, stdout, _ = self._run_adb(serial, ["shell", "df", "-k", mount])
            if ok:
                info = parse_df_output(stdout)
                if info is not None:
                    return info
        return None

    def get_battery_health(self, serial: str) -> BatteryHealthInfo | None:
        """Cihazın pil sağlığı ve şarj bilgilerini döner."""
        ok, stdout, _ = self._run_adb(serial, ["shell", "dumpsys", "battery"])
        if not ok or not stdout.strip():
            return None
        return parse_dumpsys_battery(stdout)

    def list_user_apps(self, serial: str) -> list[InstalledApp]:
        """Cihazda kurulu üçüncü parti kullanıcı uygulamalarını listeler."""
        ok, stdout, _ = self._run_adb(serial, ["shell", "pm", "list", "packages", "-3", "-f"])
        return parse_pm_packages(stdout) if ok else []

    def backup_apk(self, serial: str, app: InstalledApp, dest_dir: Path) -> tuple[bool, str]:
        """Seçili uygulamanın APK dosyasını güvenli dosya adıyla yerel dizine çeker."""
        pkg = app.package_name.strip()
        if not _PACKAGE_NAME_RE.match(pkg):
            return False, f"Geçersiz veya güvensiz paket adı: {app.package_name!r}"
        apk_remote = app.apk_path.strip()
        if not apk_remote or any(ch in apk_remote for ch in ("\n", "\r", "\0")):
            return False, "Geçersiz APK yolu."

        target_dir = Path(dest_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / f"{pkg}.apk"
        if target_file.resolve().parent != target_dir.resolve():
            return False, "Güvensiz hedef dosya yolu."

        ok, _, detail = self._run_adb(serial, ["pull", apk_remote, str(target_file)])
        if not ok:
            return False, f"APK yedeklenemedi ({pkg}): {detail}"
        return True, f"APK yedeklendi: {target_file}"

    def install_apk(self, serial: str, apk_path: Path) -> tuple[bool, str]:
        """Yerel `.apk` dosyasını hedef Android cihaza kurar/günceller."""
        apk_file = Path(apk_path)
        if not apk_file.is_file():
            return False, f"APK dosyası bulunamadı: {apk_file}"
        if apk_file.suffix.lower() != ".apk":
            return False, f"Geçerli bir .apk dosyası seçilmelidir: {apk_file.name}"

        ok, stdout, detail = self._run_adb(serial, ["install", "-r", str(apk_file)])
        combined = f"{stdout}\n{detail}".strip()
        if not ok or "Failure" in combined:
            return False, f"APK kurulamadı: {combined or detail or 'Bilinmeyen kurulum hatası'}"
        return True, f"APK başarıyla kuruldu: {apk_file.name}"

    def export_contacts_vcf(self, serial: str, output_path: Path) -> tuple[bool, str]:
        """Cihaz rehberini vCard 3.0 (`.vcf`) biçiminde dışa aktarır."""
        ok, rows, message = self._query_content(
            serial, "content://com.android.contacts/data", "display_name:mimetype:data1", "Rehber"
        )
        if not ok:
            return False, message

        contacts: dict[str, dict[str, list[str]]] = {}
        for row in rows:
            name = _vcard_escape(_clean_field(row.get("display_name")))
            if not name:
                continue
            entry = contacts.setdefault(name, {"phones": [], "emails": []})
            mimetype = row.get("mimetype", "").strip()
            data1 = _vcard_escape(_clean_field(row.get("data1")))
            if not data1:
                continue
            if mimetype == _PHONE_MIMETYPE and data1 not in entry["phones"]:
                entry["phones"].append(data1)
            elif mimetype == _EMAIL_MIMETYPE and data1 not in entry["emails"]:
                entry["emails"].append(data1)

        if not contacts:
            return False, "Geçerli kişi kaydı bulunamadı."

        blocks = [
            "\n".join(["BEGIN:VCARD", "VERSION:3.0", f"FN:{name}",
                       *(f"TEL:{p}" for p in info["phones"]),
                       *(f"EMAIL:{e}" for e in info["emails"]), "END:VCARD"])
            for name, info in contacts.items()
        ]
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("\n".join(blocks) + "\n", encoding="utf-8")
        return True, f"{len(contacts)} kişi vCard dosyasına aktarıldı: {dest}"

    def _query_sms_messages(self, serial: str) -> tuple[bool, list[dict[str, str]], str]:
        ok, rows, message = self._query_content(serial, "content://sms", "address:date:type:body", "SMS")
        if not ok:
            return False, [], message
        return True, [
            {field: _clean_field(row.get(field)) for field in ("address", "date", "type", "body")}
            for row in rows
        ], ""

    def list_recent_sms(self, serial: str, limit: int = 15) -> tuple[bool, list[dict[str, str]], str]:
        """Cihazdaki son SMS mesajlarını tarihe göre en yeniden eskiye en fazla `limit` kayıt döner."""
        ok, messages, message = self._query_sms_messages(serial)
        if not ok:
            return False, [], message
        messages.sort(key=lambda msg: _to_int(msg.get("date")) or 0, reverse=True)
        return True, messages[:max(0, limit)], ""

    def export_sms_json(self, serial: str, output_path: Path) -> tuple[bool, str]:
        """Cihaz SMS mesajlarını UTF-8 JSON dosyası olarak dışa aktarır."""
        ok, messages, message = self._query_sms_messages(serial)
        if not ok:
            return False, message
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
        return True, f"{len(messages)} SMS mesajı JSON dosyasına aktarıldı: {dest}"


__all__ = [
    "AdbDeviceTools", "BatteryHealthInfo", "DeviceStorageInfo", "InstalledApp",
    "parse_content_rows", "parse_df_output", "parse_dumpsys_battery", "parse_pm_packages",
]
