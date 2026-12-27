"""İki kademeli arşiv tekilleştirme motoru: kesin kopyalar ve Pillow dHash görsel benzerlik."""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from paron.core.ledger import BackupLedger, LedgerEntry


@dataclass(frozen=True, slots=True)
class ExactDuplicateGroup:
    """Aynı SHA-256 özetine ve diskte farklı dosyalara sahip kesin kopya grubu."""

    content_hash: str
    entries: tuple[LedgerEntry, ...]
    reclaimable_bytes: int


@dataclass(frozen=True, slots=True)
class NearCandidate:
    """Görsel benzerlik kümesindeki tek bir aday dosya ve kalite metrikleri."""

    entry: LedgerEntry
    phash: str
    width: int
    height: int
    file_size: int


@dataclass(frozen=True, slots=True)
class NearDuplicateGroup:
    """Algısal özet (dHash) ile kümelenmiş benzer görsel grubu."""

    candidates: tuple[NearCandidate, ...]
    recommended_keep: NearCandidate
    min_similarity: float
    reclaimable_bytes: int


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """Tekilleştirme temizliği sonrasında oluşan disk ve defter özeti."""

    removed_files: int
    bytes_reclaimed: int
    updated_entries: int


def _resolve_path(path: Path | str) -> str:
    raw = Path(path)
    try:
        return str(raw.resolve())
    except OSError:
        return os.path.abspath(str(raw))


def _safe_file_size(path: Path, fallback: int = 0) -> int:
    try:
        return max(0, int(path.stat().st_size))
    except OSError:
        return max(0, int(fallback))


def _parse_hex_hash(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(value.strip(), 16)
    except ValueError:
        return None


def _read_image_info(path: Path, fallback_size: int) -> tuple[int, int, int]:
    file_size = _safe_file_size(path, fallback_size)
    try:
        with Image.open(path) as img:
            width, height = img.size
            if img.getexif().get(274, 1) in (5, 6, 7, 8):
                width, height = height, width
            return int(width), int(height), file_size
    except Exception:
        return 0, 0, file_size


def compute_dhash(image_path: Path | str, hash_size: int = 8) -> str | None:
    """Görselin algısal yatay gradyan özetini (dHash) 16 haneli hex olarak hesaplar."""
    if hash_size <= 0:
        raise ValueError("hash_size pozitif bir tam sayı olmalıdır.")
    path = Path(image_path)
    if not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            transposed = ImageOps.exif_transpose(img)
            gray = transposed.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
            pixels = gray.tobytes()
    except Exception:
        return None

    row_width = hash_size + 1
    digest = 0
    for y in range(hash_size):
        row_offset = y * row_width
        for x in range(hash_size):
            digest = (digest << 1) | (1 if pixels[row_offset + x + 1] > pixels[row_offset + x] else 0)
    hex_digits = (hash_size * hash_size + 3) // 4
    return f"{digest:0{hex_digits}x}"


def hamming_distance(hash_a: str, hash_b: str) -> int:
    """İki hex algısal özet arasındaki Hamming bit uzaklığını döner."""
    return (int(hash_a.strip(), 16) ^ int(hash_b.strip(), 16)).bit_count()


def similarity_percent(hash_a: str, hash_b: str, bits: int = 64) -> float:
    """İki algısal özet arasındaki yüzde benzerliği [0.0, 100.0] aralığında döner."""
    if bits <= 0:
        raise ValueError("bits pozitif bir tam sayı olmalıdır.")
    return max(0.0, (1.0 - hamming_distance(hash_a, hash_b) / bits) * 100.0)


def ensure_phashes(
    ledger: BackupLedger,
    on_progress: Callable[[int, int], None] | None = None,
    device_id: str | None = None,
    allowed_device_ids: Iterable[str] | None = None,
) -> int:
    """phash değeri eksik ve diskte mevcut görsellerin dHash özetini hesaplayıp kaydeder."""
    allowed_set = set(allowed_device_ids) if allowed_device_ids is not None else None
    if allowed_set is not None and not allowed_set:
        return 0
    if device_id is not None:
        if allowed_set is not None and device_id not in allowed_set:
            return 0
        missing = [entry for entry in ledger.list_all_entries() if entry.device_id == device_id and not entry.phash]
    elif allowed_set is not None:
        missing = [entry for entry in ledger.list_all_entries() if entry.device_id in allowed_set and not entry.phash]
    else:
        missing = ledger.list_entries_missing_phash()
        if len(missing) >= 500:
            missing = [entry for entry in ledger.list_all_entries() if not entry.phash]
    candidates = [entry for entry in missing if Path(entry.local_path).is_file()]
    total = len(candidates)
    computed = 0
    for idx, entry in enumerate(candidates, start=1):
        digest = compute_dhash(Path(entry.local_path))
        if digest is not None:
            ledger.update_phash(entry.id, digest)
            computed += 1
        if on_progress is not None:
            on_progress(idx, total)
    return computed


def group_exact_entries(
    entries: Iterable[LedgerEntry],
    device_id: str | None = None,
) -> list[ExactDuplicateGroup]:
    """Verilen kayıtlardan aynı content_hash ve farklı disk yoluna sahip kesin kopyaları gruplar."""
    by_hash: dict[str, dict[str, LedgerEntry]] = defaultdict(dict)
    for entry in entries:
        if device_id is not None and entry.device_id != device_id:
            continue
        content_hash = entry.content_hash.strip().lower()
        if not content_hash:
            continue
        local_file = Path(entry.local_path)
        if not local_file.is_file():
            continue
        resolved = _resolve_path(local_file)
        if resolved not in by_hash[content_hash]:
            by_hash[content_hash][resolved] = entry

    groups: list[ExactDuplicateGroup] = []
    for content_hash, path_map in by_hash.items():
        if len(path_map) < 2:
            continue
        group_entries = tuple(path_map.values())
        sizes = [_safe_file_size(Path(item.local_path), item.file_size) for item in group_entries]
        groups.append(
            ExactDuplicateGroup(
                content_hash=content_hash,
                entries=group_entries,
                reclaimable_bytes=sum(sizes) - max(sizes),
            )
        )
    groups.sort(key=lambda g: (-g.reclaimable_bytes, g.content_hash))
    return groups


def find_exact_duplicates(ledger: BackupLedger, device_id: str | None = None) -> list[ExactDuplicateGroup]:
    """Aynı content_hash'e sahip ve diskte farklı mevcut dosyalara işaret eden grupları döner."""
    return group_exact_entries(ledger.list_all_entries(), device_id=device_id)


def cluster_near_entries(
    entries: Iterable[LedgerEntry],
    max_distance: int = 8,
    device_id: str | None = None,
    allowed_device_ids: Iterable[str] | None = None,
) -> list[NearDuplicateGroup]:
    """Farklı content_hash'e sahip benzer görsel kayıtlarını Union-Find ile gruplar."""
    if max_distance < 0:
        raise ValueError("max_distance negatif olamaz.")
    allowed_set = set(allowed_device_ids) if allowed_device_ids is not None else None
    if allowed_set is not None and not allowed_set:
        return []
    by_hash: dict[str, tuple[LedgerEntry, str, int]] = {}
    seen_paths: set[str] = set()
    for entry in entries:
        if device_id is not None and entry.device_id != device_id:
            continue
        if allowed_set is not None and entry.device_id not in allowed_set:
            continue
        parsed = _parse_hex_hash(entry.phash)
        if parsed is None or not entry.phash:
            continue
        local_file = Path(entry.local_path)
        if not local_file.is_file():
            continue
        resolved, content_hash = _resolve_path(local_file), entry.content_hash.strip().lower()
        if resolved in seen_paths or content_hash in by_hash:
            continue
        seen_paths.add(resolved)
        by_hash[content_hash] = (entry, entry.phash.strip().lower(), parsed)

    items = list(by_hash.values())
    count = len(items)
    if count < 2:
        return []
    parent = list(range(count))

    def find_root(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for i in range(count):
        hash_i = items[i][2]
        for j in range(i + 1, count):
            if (hash_i ^ items[j][2]).bit_count() <= max_distance:
                ra, rb = find_root(i), find_root(j)
                if ra != rb:
                    parent[rb] = ra

    components: dict[int, list[tuple[LedgerEntry, str]]] = defaultdict(list)
    for idx, (entry, phash_str, _) in enumerate(items):
        components[find_root(idx)].append((entry, phash_str))

    groups: list[NearDuplicateGroup] = []
    for member_list in components.values():
        if len(member_list) < 2:
            continue
        candidates_list = [
            NearCandidate(entry, phash_str, *_read_image_info(Path(entry.local_path), entry.file_size))
            for entry, phash_str in member_list
        ]
        candidates_list.sort(key=lambda c: (-(c.width * c.height), -c.file_size, c.entry.id))
        recommended = candidates_list[0]
        min_sim = min(
            similarity_percent(candidates_list[i].phash, candidates_list[j].phash)
            for i in range(len(candidates_list))
            for j in range(i + 1, len(candidates_list))
        )
        groups.append(
            NearDuplicateGroup(
                candidates=tuple(candidates_list),
                recommended_keep=recommended,
                min_similarity=min_sim,
                reclaimable_bytes=sum(c.file_size for c in candidates_list) - recommended.file_size,
            )
        )
    groups.sort(key=lambda g: (-g.reclaimable_bytes, -g.min_similarity))
    return groups


def find_near_duplicates(
    ledger: BackupLedger,
    max_distance: int = 8,
    device_id: str | None = None,
    allowed_device_ids: Iterable[str] | None = None,
) -> list[NearDuplicateGroup]:
    """Farklı content_hash'e sahip benzer görselleri Union-Find ile gruplar."""
    return cluster_near_entries(
        ledger.list_all_entries(),
        max_distance=max_distance,
        device_id=device_id,
        allowed_device_ids=allowed_device_ids,
    )


def remove_duplicate_files(
    keep_entry: LedgerEntry,
    remove_entries: Sequence[LedgerEntry],
    ledger: BackupLedger | None = None,
) -> CleanupResult:
    """Korunacak dosya diskte doğrulandıktan sonra kopya dosyaları (ve varsa defter kayıtlarını) temizler."""
    keep_path = Path(keep_entry.local_path)
    if not keep_path.is_file():
        raise ValueError(f"Korunacak dosya diskte bulunamadı: {keep_entry.local_path}")

    resolved_keep = _resolve_path(keep_path)
    seen_ids: set[int] = set()
    targets: list[LedgerEntry] = []
    for entry in remove_entries:
        if entry.id == keep_entry.id or entry.id in seen_ids:
            continue
        seen_ids.add(entry.id)
        targets.append(entry)

    if not targets:
        return CleanupResult(removed_files=0, bytes_reclaimed=0, updated_entries=0)

    remove_ids = {entry.id for entry in targets}
    protected_paths = (
        {
            _resolve_path(entry.local_path)
            for entry in ledger.list_all_entries()
            if entry.id not in remove_ids
        }
        if ledger is not None
        else set()
    )
    protected_paths.add(resolved_keep)

    unlinked_paths: set[str] = set()
    removed_files = 0
    bytes_reclaimed = 0
    updated_entries = 0

    for entry in targets:
        target_path = Path(entry.local_path)
        resolved_target = _resolve_path(target_path)
        if resolved_target not in protected_paths and resolved_target not in unlinked_paths and target_path.is_file():
            size = _safe_file_size(target_path, entry.file_size)
            target_path.unlink()
            unlinked_paths.add(resolved_target)
            removed_files += 1
            bytes_reclaimed += size
        if ledger is not None:
            ledger.delete_entry(entry.id)
            updated_entries += 1

    return CleanupResult(removed_files=removed_files, bytes_reclaimed=bytes_reclaimed, updated_entries=updated_entries)


__all__ = [
    "CleanupResult",
    "ExactDuplicateGroup",
    "NearCandidate",
    "NearDuplicateGroup",
    "cluster_near_entries",
    "compute_dhash",
    "ensure_phashes",
    "find_exact_duplicates",
    "find_near_duplicates",
    "group_exact_entries",
    "hamming_distance",
    "remove_duplicate_files",
    "similarity_percent",
]
