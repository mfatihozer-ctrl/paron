"""Çevrimdışı arşiv gezgini, depolama analizi ve harici disk/NAS artımlı aynalama servisi."""

from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from paron.core.db import Database
from paron.core.ledger import BackupLedger
from paron.core.organizer import sanitize_device_segment

_SORT_CLAUSES: dict[str, str] = {
    "captured_desc": "COALESCE(bl.captured_at, bl.backed_up_at) DESC, bl.id DESC",
    "captured_asc": "COALESCE(bl.captured_at, bl.backed_up_at) ASC, bl.id ASC",
    "size_desc": "bl.file_size DESC, bl.id DESC",
    "size_asc": "bl.file_size ASC, bl.id ASC",
    "name_asc": "LOWER(bl.local_path) ASC, bl.id ASC",
}


@dataclass(frozen=True, slots=True)
class ArchiveQuery:
    """Çevrimdışı arşiv arama ve filtreleme parametreleri."""

    device_id: str | None = None
    category: str | None = None
    search_text: str = ""
    date_from: str | None = None
    date_to: str | None = None
    min_size: int = 0
    sort_by: str = "captured_desc"
    limit: int = 200
    offset: int = 0


@dataclass(frozen=True, slots=True)
class ArchiveItem:
    """Arşiv gezgininde listelenen tekil yedeklenmiş dosya kaydı."""

    entry_id: int
    device_id: str
    device_name: str
    file_name: str
    remote_path: str
    local_path: str
    category: str
    file_size: int
    captured_at: str | None
    backed_up_at: str
    offloaded: bool
    exists_on_disk: bool


@dataclass(frozen=True, slots=True)
class DeviceStorageStat:
    """Tek bir cihazın arşiv depolama özeti."""

    device_id: str
    device_name: str
    file_count: int
    total_bytes: int
    offloaded_count: int


@dataclass(frozen=True, slots=True)
class StorageAnalytics:
    """Tüm arşivin toplam, cihaz bazlı, kategori bazlı ve en büyük dosya istatistikleri."""

    total_files: int
    total_bytes: int
    offloaded_files: int
    by_device: tuple[DeviceStorageStat, ...]
    by_category: dict[str, tuple[int, int]]
    largest_items: tuple[ArchiveItem, ...]


@dataclass(frozen=True, slots=True)
class MirrorSummary:
    """Harici disk veya NAS artımlı aynalama koşusu özeti."""

    source_root: str
    target_dir: str
    dry_run: bool
    status: str
    scanned_count: int
    copied_count: int
    skipped_count: int
    error_count: int
    bytes_copied: int


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _resolve_path(path: Path | str) -> str:
    raw = Path(path)
    try:
        return str(raw.resolve())
    except OSError:
        return os.path.abspath(str(raw))


def _row_to_archive_item(row: sqlite3.Row) -> ArchiveItem:
    local_path = str(row["local_path"])
    remote_path = str(row["remote_path"])
    file_name = Path(local_path).name or Path(remote_path.replace("\\", "/")).name
    return ArchiveItem(
        entry_id=int(row["entry_id"]),
        device_id=str(row["device_id"]),
        device_name=str(row["device_name"]),
        file_name=file_name,
        remote_path=remote_path,
        local_path=local_path,
        category=str(row["category"]),
        file_size=int(row["file_size"]),
        captured_at=row["captured_at"],
        backed_up_at=str(row["backed_up_at"]),
        offloaded=bool(row["offloaded"]),
        exists_on_disk=Path(local_path).is_file(),
    )


def _collect_mirror_files(source_root: Path) -> list[tuple[Path, Path]]:
    files: list[tuple[Path, Path]] = []
    for dirpath, dirnames, filenames in os.walk(source_root, followlinks=False):
        current_dir = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not (current_dir / d).is_symlink())
        for filename in sorted(filenames):
            if filename.endswith(".paron.tmp"):
                continue
            src_file = current_dir / filename
            if src_file.is_symlink() or not src_file.is_file():
                continue
            files.append((src_file, src_file.relative_to(source_root)))
    return files


def _copy_atomic_with_mtime(src_file: Path, dest_file: Path, src_stat: os.stat_result) -> None:
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_file.parent / f".{uuid.uuid4().hex}.paron.tmp"
    try:
        shutil.copyfile(src_file, tmp_path)
        try:
            shutil.copystat(src_file, tmp_path)
        except OSError:
            os.utime(tmp_path, (src_stat.st_atime, src_stat.st_mtime))
        os.replace(tmp_path, dest_file)
    finally:
        tmp_path.unlink(missing_ok=True)


class ArchiveBrowser:
    """Çevrimdışı arşiv sorgulama, depolama analizi ve artımlı dışa aynalama servisi."""

    def __init__(self, db: Database, ledger: BackupLedger) -> None:
        self._db = db
        self._ledger = ledger

    def search(self, query: ArchiveQuery | None = None) -> list[ArchiveItem]:
        """Parametre korumalı SQL sorgusuyla çevrimdışı arşivi filtreler ve sıralar."""
        q = query or ArchiveQuery()
        order_clause = _SORT_CLAUSES.get(q.sort_by)
        if order_clause is None:
            allowed = ", ".join(sorted(_SORT_CLAUSES))
            raise ValueError(f"Geçersiz sıralama anahtarı '{q.sort_by}'. İzin verilenler: {allowed}")

        conditions: list[str] = []
        params: list[object] = []

        if q.device_id:
            conditions.append("bl.device_id = ?")
            params.append(q.device_id)
        if q.category:
            conditions.append("bl.category = ?")
            params.append(q.category)

        clean_search = q.search_text.strip().lower()
        if clean_search:
            pattern = f"%{_escape_like(clean_search)}%"
            conditions.append(
                "(LOWER(bl.local_path) LIKE ? ESCAPE '\\' "
                "OR LOWER(bl.remote_path) LIKE ? ESCAPE '\\' "
                "OR LOWER(d.display_name) LIKE ? ESCAPE '\\')"
            )
            params.extend((pattern, pattern, pattern))

        if q.date_from:
            conditions.append("COALESCE(bl.captured_at, bl.backed_up_at) >= ?")
            params.append(q.date_from.strip())
        if q.date_to:
            end_bound = q.date_to.strip()
            if len(end_bound) == 10:
                end_bound = f"{end_bound}\uffff"
            conditions.append("COALESCE(bl.captured_at, bl.backed_up_at) <= ?")
            params.append(end_bound)

        if q.min_size > 0:
            conditions.append("bl.file_size >= ?")
            params.append(int(q.min_size))

        where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        limit = max(1, int(q.limit))
        offset = max(0, int(q.offset))

        sql = (
            "SELECT "
            "bl.id AS entry_id, bl.device_id, d.display_name AS device_name, "
            "bl.remote_path, bl.local_path, bl.category, bl.file_size, "
            "bl.captured_at, bl.backed_up_at, bl.offloaded "
            "FROM backup_ledger bl "
            "JOIN devices d ON d.id = bl.device_id "
            f"{where_sql} "
            f"ORDER BY {order_clause} "
            "LIMIT ? OFFSET ?;"
        )
        params.extend((limit, offset))

        with self._db.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [_row_to_archive_item(row) for row in rows]

    def get_storage_analytics(self) -> StorageAnalytics:
        """Arşivdeki toplam, cihaz bazlı, kategori bazlı ve en büyük 10 dosya analizini döner."""
        with self._db.connection() as conn:
            totals_row = conn.execute(
                "SELECT "
                "COUNT(*) AS total_files, "
                "COALESCE(SUM(file_size), 0) AS total_bytes, "
                "COALESCE(SUM(CASE WHEN offloaded = 1 THEN 1 ELSE 0 END), 0) AS offloaded_files "
                "FROM backup_ledger;"
            ).fetchone()

            device_rows = conn.execute(
                "SELECT "
                "d.id AS device_id, d.display_name AS device_name, "
                "COUNT(bl.id) AS file_count, "
                "COALESCE(SUM(bl.file_size), 0) AS total_bytes, "
                "COALESCE(SUM(CASE WHEN bl.offloaded = 1 THEN 1 ELSE 0 END), 0) AS offloaded_count "
                "FROM backup_ledger bl "
                "JOIN devices d ON d.id = bl.device_id "
                "GROUP BY d.id, d.display_name "
                "ORDER BY total_bytes DESC, LOWER(d.display_name) ASC;"
            ).fetchall()

            category_rows = conn.execute(
                "SELECT category, COUNT(*) AS file_count, COALESCE(SUM(file_size), 0) AS total_bytes "
                "FROM backup_ledger "
                "GROUP BY category "
                "ORDER BY total_bytes DESC, category ASC;"
            ).fetchall()

        total_files = int(totals_row["total_files"]) if totals_row is not None else 0
        total_bytes = int(totals_row["total_bytes"]) if totals_row is not None else 0
        offloaded_files = int(totals_row["offloaded_files"]) if totals_row is not None else 0
        by_device = tuple(
            DeviceStorageStat(
                device_id=str(row["device_id"]),
                device_name=str(row["device_name"]),
                file_count=int(row["file_count"]),
                total_bytes=int(row["total_bytes"]),
                offloaded_count=int(row["offloaded_count"]),
            )
            for row in device_rows
        )
        by_category: dict[str, tuple[int, int]] = {
            str(row["category"]): (int(row["file_count"]), int(row["total_bytes"]))
            for row in category_rows
        }
        largest_items = tuple(self.search(ArchiveQuery(sort_by="size_desc", limit=10, offset=0)))
        return StorageAnalytics(
            total_files=total_files,
            total_bytes=total_bytes,
            offloaded_files=offloaded_files,
            by_device=by_device,
            by_category=by_category,
            largest_items=largest_items,
        )

    def mirror_archive(
        self,
        source_root: Path,
        target_dir: Path,
        *,
        dry_run: bool = False,
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> MirrorSummary:
        """Arşiv kök dizinini harici disk veya NAS mount hedefine artımlı olarak aynalar."""
        src_path = Path(source_root).expanduser()
        if not src_path.exists() or not src_path.is_dir():
            raise ValueError(f"Kaynak arşiv dizini bulunamadı veya dizin değil: '{source_root}'")
        src_resolved = src_path.resolve()
        dst_resolved = Path(target_dir).expanduser().resolve()
        if dst_resolved == src_resolved or dst_resolved.is_relative_to(src_resolved):
            raise ValueError("Hedef dizin kaynak arşiv dizininin içinde veya kendisi olamaz.")

        files = _collect_mirror_files(src_resolved)
        total = len(files)
        scanned = copied = skipped = errors = bytes_copied = 0
        status = "completed"

        for src_file, rel_path in files:
            if cancel_event is not None and cancel_event.is_set():
                status = "cancelled"
                break
            scanned += 1
            rel_str = rel_path.as_posix()
            try:
                src_stat = src_file.stat()
                dest_file = dst_resolved / rel_path
                dst_stat = dest_file.stat() if dest_file.is_file() else None
                if (
                    dst_stat is not None
                    and dst_stat.st_size == src_stat.st_size
                    and int(dst_stat.st_mtime) == int(src_stat.st_mtime)
                ):
                    skipped += 1
                else:
                    if not dry_run:
                        _copy_atomic_with_mtime(src_file, dest_file, src_stat)
                    copied += 1
                    bytes_copied += int(src_stat.st_size)
            except Exception:
                errors += 1
            if on_progress is not None:
                on_progress(scanned, total, rel_str)

        if total == 0 and on_progress is not None:
            on_progress(0, 0, "")
        return MirrorSummary(
            source_root=str(src_resolved),
            target_dir=str(dst_resolved),
            dry_run=dry_run,
            status=status,
            scanned_count=scanned,
            copied_count=copied,
            skipped_count=skipped,
            error_count=errors,
            bytes_copied=bytes_copied,
        )

    def delete_items(self, entry_ids: Sequence[int]) -> tuple[int, int, int]:
        """Seçili yedek defteri kayıtlarını ve başka kayda bağlı olmayan disk dosyalarını siler."""
        clean_ids = list(dict.fromkeys(int(eid) for eid in entry_ids))
        if not clean_ids:
            return (0, 0, 0)

        placeholders = ",".join("?" for _ in clean_ids)
        with self._db.transaction() as conn:
            target_rows = conn.execute(
                f"SELECT id, local_path, file_size FROM backup_ledger WHERE id IN ({placeholders});",
                tuple(clean_ids),
            ).fetchall()
            if not target_rows:
                return (0, 0, 0)

            matched_ids = [int(row["id"]) for row in target_rows]
            matched_ph = ",".join("?" for _ in matched_ids)
            other_rows = conn.execute(
                f"SELECT local_path FROM backup_ledger WHERE id NOT IN ({matched_ph});",
                tuple(matched_ids),
            ).fetchall()
            protected_paths = {_resolve_path(str(row["local_path"])) for row in other_rows}

            unlinked_paths: set[str] = set()
            removed_files = 0
            bytes_reclaimed = 0
            for row in target_rows:
                local_path = str(row["local_path"])
                resolved = _resolve_path(local_path)
                if resolved in protected_paths or resolved in unlinked_paths:
                    continue
                file_path = Path(local_path)
                if not file_path.is_file():
                    continue
                try:
                    file_size = max(0, int(file_path.stat().st_size))
                except OSError:
                    file_size = max(0, int(row["file_size"]))
                file_path.unlink(missing_ok=True)
                unlinked_paths.add(resolved)
                removed_files += 1
                bytes_reclaimed += file_size

            cursor = conn.execute(
                f"DELETE FROM backup_ledger WHERE id IN ({matched_ph});",
                tuple(matched_ids),
            )
            removed_entries = cursor.rowcount if cursor.rowcount >= 0 else len(matched_ids)
        return (int(removed_entries), int(removed_files), int(bytes_reclaimed))


def _unique_dest_path(candidate: Path) -> Path:
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem, suffix, parent, counter = candidate.stem, candidate.suffix, candidate.parent, 1
    while True:
        alt = parent / f"{stem}_{counter}{suffix}"
        if not alt.exists() and not alt.is_symlink():
            return alt
        counter += 1


def _relative_under_dir(local_path: str, base_dir: Path) -> Path | None:
    if not local_path:
        return None
    candidate = Path(local_path).expanduser()
    for path_obj in (candidate, Path(_resolve_path(candidate))):
        try:
            rel = path_obj.relative_to(base_dir)
            return None if rel == Path(".") else rel
        except ValueError:
            continue
    return None


def _merge_device_dirs(old_dir: Path, new_dir: Path) -> tuple[int, dict[str, str]]:
    if new_dir.is_symlink() or not new_dir.is_dir():
        raise OSError(f"Hedef arşiv yolu bir klasör değil: '{new_dir}'")
    moved, path_map = 0, {}
    for dirpath, dirnames, filenames in os.walk(old_dir, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not (current_dir / d).is_symlink())
        for filename in sorted(filenames):
            src_file = current_dir / filename
            if src_file.is_symlink() or not src_file.is_file():
                continue
            final_dest = _unique_dest_path(new_dir / src_file.relative_to(old_dir))
            final_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_file), str(final_dest))
            path_map[str(src_file)] = str(final_dest)
            moved += 1
    for dirpath, _dirnames, _filenames in os.walk(old_dir, topdown=False, followlinks=False):
        dir_path = Path(dirpath)
        if not dir_path.is_symlink():
            try:
                if not any(dir_path.iterdir()):
                    dir_path.rmdir()
            except OSError:
                pass
    return moved, path_map


def migrate_device_archive_folder(
    db: Database, backup_root: str | Path, device_id: str, old_name: str, new_name: str,
) -> tuple[int, int]:
    """Cihaz adı değiştiğinde arşiv klasörünü ve backup_ledger yollarını atomik taşır/birleştirir."""
    _ = device_id
    old_seg, new_seg = sanitize_device_segment(old_name), sanitize_device_segment(new_name)
    if old_seg == new_seg:
        return (0, 0)
    root = Path(backup_root).expanduser().resolve()
    old_dir, new_dir = root / old_seg, root / new_seg
    if old_dir.parent != root or new_dir.parent != root:
        raise ValueError("Güvenlik ihlali: cihaz arşiv yolu backup_root dışına çıkamaz.")

    moved, renamed_whole_dir, path_map = 0, False, {}
    if old_dir.is_dir() and not old_dir.is_symlink():
        if not new_dir.exists() and not new_dir.is_symlink():
            old_dir.rename(new_dir)
            moved, renamed_whole_dir = 1, True
        else:
            moved, path_map = _merge_device_dirs(old_dir, new_dir)
    elif not (new_dir.is_dir() and not new_dir.is_symlink()):
        return (0, 0)

    updated_rows = 0
    with db.transaction() as conn:
        for row in conn.execute("SELECT id, local_path FROM backup_ledger;").fetchall():
            rel = _relative_under_dir(str(row["local_path"]), old_dir)
            if rel is None:
                continue
            old_canonical = str(old_dir / rel)
            if old_canonical in path_map:
                new_local = path_map[old_canonical]
            elif renamed_whole_dir or (new_dir / rel).is_file():
                new_local = str(new_dir / rel)
            else:
                continue
            cur = conn.execute("UPDATE backup_ledger SET local_path = ? WHERE id = ?;", (new_local, int(row["id"])))
            updated_rows += cur.rowcount if cur.rowcount >= 0 else 1
    return (moved, updated_rows)


__all__ = [
    "ArchiveBrowser", "ArchiveItem", "ArchiveQuery",
    "DeviceStorageStat", "MirrorSummary", "StorageAnalytics",
    "migrate_device_archive_folder",
]
