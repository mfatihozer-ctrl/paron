"""EXIF ve dosya adından tarih çözümleme, kategori çıkarımı, filtreleme ve güvenli hedef yol üretimi."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from string import Formatter

from paron.core.models import ProfileSettings

_EXIF_DATE_TAGS: tuple[int, ...] = (36867, 36868, 306)
_ALLOWED_TEMPLATE_FIELDS: frozenset[str] = frozenset(
    {"device", "year", "month", "day", "category", "source_dir"}
)

_FILENAME_DATE_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    # WhatsApp: IMG-20260512-WA0001.jpg, VID-20260512-WA0002.mp4, AUD-20260512-WA0003.opus
    (re.compile(r"(?:IMG|VID|AUD)-(\d{4})(\d{2})(\d{2})-WA", re.IGNORECASE), False),
    # Android / Pixel kamera: IMG_20260512_101500.jpg, PXL_20260512_101500123.jpg
    (
        re.compile(
            r"(?:IMG|VID|PXL)_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})",
            re.IGNORECASE,
        ),
        True,
    ),
    # Ekran görüntüsü: Screenshot_2026-05-12-10-15-00.png
    (
        re.compile(
            r"Screenshot_(\d{4})-(\d{2})-(\d{2})[-_](\d{2})-(\d{2})-(\d{2})",
            re.IGNORECASE,
        ),
        True,
    ),
    # Genel tarih_saat: 20260512_101500
    (
        re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?!\d)"),
        True,
    ),
)

_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".m4a", ".aac", ".ogg", ".opus", ".wav", ".mp3", ".amr", ".flac"}
)
_DOCUMENT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".txt",
        ".odt",
        ".ods",
        ".odp",
        ".csv",
        ".md",
        ".rtf",
    }
)


def _parse_exif_datetime(raw: object) -> datetime | None:
    if raw is None:
        return None
    text = str(raw).strip().rstrip("\x00").strip()
    if len(text) < 19:
        return None
    try:
        parsed = datetime.strptime(text[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc)


def _extract_exif_datetime(local_file: Path) -> datetime | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(local_file) as img:
            exif = img.getexif()
            if not exif:
                return None
            for tag_id in _EXIF_DATE_TAGS:
                dt = _parse_exif_datetime(exif.get(tag_id))
                if dt is not None:
                    return dt
    except Exception:
        return None
    return None


def _extract_filename_datetime(filename: str) -> datetime | None:
    for pattern, has_time in _FILENAME_DATE_PATTERNS:
        match = pattern.search(filename)
        if not match:
            continue
        groups = [int(g) for g in match.groups()]
        year, month, day = groups[0], groups[1], groups[2]
        if not (1970 <= year <= 2100):
            continue
        hour, minute, second = (groups[3], groups[4], groups[5]) if has_time else (0, 0, 0)
        try:
            return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def extract_capture_datetime(
    local_file: Path | None,
    remote_path: str,
    fallback_mtime: float | None = None,
) -> datetime:
    """EXIF, dosya adı deseni ve mtime sırasıyla yakalama zamanını (UTC) çözer."""
    if local_file is not None:
        candidate = Path(local_file)
        if candidate.is_file():
            exif_dt = _extract_exif_datetime(candidate)
            if exif_dt is not None:
                return exif_dt

    filename = PurePosixPath(remote_path.replace("\\", "/")).name
    if filename:
        name_dt = _extract_filename_datetime(filename)
        if name_dt is not None:
            return name_dt

    if fallback_mtime is not None:
        try:
            return datetime.fromtimestamp(float(fallback_mtime), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            pass

    return datetime.now(timezone.utc)


def infer_category(remote_path: str) -> str:
    """Uzak dosya yolu ve adına göre arşiv kategorisini belirler."""
    posix = PurePosixPath(remote_path.replace("\\", "/").strip("/"))
    parts = [p.lower() for p in posix.parts if p not in ("", ".")]
    folder_parts = parts[:-1]
    filename = posix.name.lower()
    ext = posix.suffix.lower()

    if any("screenshot" in part for part in parts):
        return "screenshot"
    if any("whatsapp" in part for part in folder_parts) or "-wa" in filename:
        return "whatsapp"
    if any("telegram" in part for part in folder_parts):
        return "telegram"
    if any(part in ("dcim", "camera") for part in folder_parts):
        return "camera"
    if any(
        part in ("recordings", "recording", "voice recorder", "soundrecorder", "callrecordings")
        for part in folder_parts
    ):
        return "recording"
    if any(part in ("download", "downloads") for part in folder_parts):
        return "download"
    if any(part in ("document", "documents") for part in folder_parts):
        return "document"
    if ext in _AUDIO_EXTENSIONS:
        return "recording"
    if ext in _DOCUMENT_EXTENSIONS:
        return "document"
    return "other"


def _normalize_ext(ext: str) -> str:
    cleaned = ext.strip().lower()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(".") else f".{cleaned}"


def _contains_subsequence(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    limit = len(haystack) - len(needle) + 1
    return any(haystack[i : i + len(needle)] == needle for i in range(limit))


def matches_profile_filters(remote_path: str, profile: ProfileSettings) -> bool:
    """Dosyanın profildeki klasör ve uzantı filtrelerinden geçip geçmediğini döner."""
    normalized = remote_path.replace("\\", "/").strip("/")
    if not normalized:
        return False
    posix = PurePosixPath(normalized)
    folder_parts = [p.lower() for p in posix.parts[:-1] if p not in ("", ".")]

    for excluded in profile.excluded_folders:
        rule_parts = [
            p.lower()
            for p in excluded.replace("\\", "/").strip("/").split("/")
            if p and p != "."
        ]
        if _contains_subsequence(folder_parts, rule_parts):
            return False

    ext = posix.suffix.lower()
    if not ext and posix.name.startswith(".") and posix.name not in (".", ".."):
        ext = posix.name.lower()
    excluded_exts = {
        e for e in (_normalize_ext(item) for item in profile.exclude_extensions) if e
    }
    if ext and ext in excluded_exts:
        return False

    included_exts = {
        e for e in (_normalize_ext(item) for item in profile.include_extensions) if e
    }
    if included_exts and ext not in included_exts:
        return False

    return True


def _sanitize_segment(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[/\\\x00-\x1f]+", "_", value).strip()
    cleaned = cleaned.replace("..", "_")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


def sanitize_device_segment(device_name: str) -> str:
    """Cihaz adını dosya sistemi klasör segmenti olarak güvenli hale getirir."""
    return _sanitize_segment(device_name, "device")


def _safe_source_dir(remote_posix: PurePosixPath) -> str:
    safe_parts: list[str] = []
    for part in remote_posix.parent.parts:
        if part in ("", ".", "..", "/"):
            continue
        safe_parts.append(_sanitize_segment(part, "dir"))
    return "/".join(safe_parts)


def resolve_destination_path(
    profile: ProfileSettings,
    device_name: str,
    remote_path: str,
    captured_at: datetime,
    exists_fn: Callable[[Path], bool] | None = None,
) -> Path:
    """Profil şablonuna göre traversal-güvenli ve çakışmasız hedef dosya yolunu çözer."""
    backup_root = Path(profile.backup_root).expanduser().resolve()
    dt = (
        captured_at.astimezone(timezone.utc)
        if captured_at.tzinfo is not None
        else captured_at.replace(tzinfo=timezone.utc)
    )
    remote_posix = PurePosixPath(remote_path.replace("\\", "/").lstrip("/"))
    safe_filename = _sanitize_segment(remote_posix.name, "file")

    template = profile.folder_template or "{device}/{year}/{month}"
    for _, field_name, _, _ in Formatter().parse(template):
        if field_name is not None and field_name not in _ALLOWED_TEMPLATE_FIELDS:
            raise ValueError(f"Desteklenmeyen şablon yer tutucusu: '{field_name}'")

    rendered_folder = template.format(
        device=sanitize_device_segment(device_name),
        year=f"{dt.year:04d}",
        month=f"{dt.month:02d}",
        day=f"{dt.day:02d}",
        category=_sanitize_segment(infer_category(remote_path), "other"),
        source_dir=_safe_source_dir(remote_posix),
    )

    normalized_template = rendered_folder.replace("\\", "/").strip()
    if normalized_template.startswith("/"):
        raise ValueError("Klasör şablonu mutlak yol içeremez.")

    folder_parts: list[str] = []
    for part in normalized_template.split("/"):
        stripped = part.strip()
        if not stripped or stripped == ".":
            continue
        if stripped == "..":
            raise ValueError("Güvenlik ihlali: klasör şablonunda '..' kullanılamaz.")
        folder_parts.append(_sanitize_segment(stripped, "dir"))

    target_dir = backup_root.joinpath(*folder_parts) if folder_parts else backup_root
    candidate = target_dir / safe_filename
    resolved = candidate.resolve()
    if not resolved.is_relative_to(backup_root) or resolved == backup_root:
        raise ValueError("Güvenlik ihlali: hedef yol backup_root dışına çıkamaz.")

    check_exists = exists_fn if exists_fn is not None else Path.exists
    if not check_exists(resolved):
        return resolved

    stem = resolved.stem
    suffix = resolved.suffix
    parent = resolved.parent
    counter = 1
    while True:
        alt = (parent / f"{stem}_{counter}{suffix}").resolve()
        if not alt.is_relative_to(backup_root) or alt == backup_root:
            raise ValueError("Güvenlik ihlali: hedef yol backup_root dışına çıkamaz.")
        if not check_exists(alt):
            return alt
        counter += 1


_FTYP_BRAND_EXTENSIONS: dict[bytes, str] = {
    b"heic": ".heic",
    b"heix": ".heic",
    b"mif1": ".heic",
    b"msf1": ".heic",
    b"avif": ".avif",
    b"avis": ".avif",
    b"qt  ": ".mov",
    b"M4A ": ".m4a",
    b"isom": ".mp4",
    b"iso2": ".mp4",
    b"mp41": ".mp4",
    b"mp42": ".mp4",
    b"avc1": ".mp4",
    b"M4V ": ".mp4",
    b"mp71": ".mp4",
}


def detect_extension_from_magic(file_path: Path | str) -> str:
    """Dosyanın ilk 16 baytındaki magic byte imzasına göre uzantı (ör. '.jpg') döner."""
    try:
        with Path(file_path).open("rb") as fh:
            head = fh.read(16)
    except OSError:
        return ""

    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head[:2] == b"BM":
        return ".bmp"
    if head[:5] == b"%PDF-":
        return ".pdf"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _FTYP_BRAND_EXTENSIONS:
            return _FTYP_BRAND_EXTENSIONS[brand]
        if brand.startswith((b"3gp", b"3g2")):
            return ".3gp"
        return ""
    if head[:4] == b"OggS":
        return ".ogg"
    if head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return ".mp3"
    if head[:4] == b"PK\x03\x04":
        return ".zip"
    return ""


__all__ = [
    "detect_extension_from_magic",
    "extract_capture_datetime",
    "infer_category",
    "matches_profile_filters",
    "resolve_destination_path",
    "sanitize_device_segment",
]
