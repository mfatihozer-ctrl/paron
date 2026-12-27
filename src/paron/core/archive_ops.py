"""Çoklu-cihaz arşiv birleştirme, kök klasör taşıma ve güvenli silme servisi."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from paron.core.db import Database
from paron.core.organizer import sanitize_device_segment
from paron.core.profiles import ProfileService


@dataclass(frozen=True, slots=True)
class ArchiveMergeResult:
    """İki cihaz arşivinin birleştirme sonucu."""
    moved_files: int
    deduped_entries: int
    updated_entries: int
    bytes_freed: int


@dataclass(frozen=True, slots=True)
class ArchiveMoveResult:
    """Bir cihazın arşiv kök dizininin taşınma sonucu."""
    moved_files: int
    updated_entries: int
    new_root: str


@dataclass(frozen=True, slots=True)
class ArchivePurgeResult:
    """Bir cihazın arşiv kayıtlarının ve disk dosyalarının silinme sonucu."""
    removed_entries: int
    removed_files: int
    bytes_freed: int


def _resolve_path(path: Path | str) -> str:
    raw = Path(path).expanduser()
    try:
        return str(raw.resolve())
    except OSError:
        return os.path.abspath(str(raw))


def _unique_dest_path(candidate: Path) -> Path:
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem, suffix, parent, counter = candidate.stem, candidate.suffix, candidate.parent, 1
    while True:
        alt = parent / f"{stem}_{counter}{suffix}"
        if not alt.exists() and not alt.is_symlink():
            return alt
        counter += 1


def _relative_under(path: Path, base_dir: Path) -> Path | None:
    for candidate in (path.expanduser(), Path(_resolve_path(path))):
        try:
            rel = candidate.relative_to(base_dir)
            return None if rel == Path(".") else rel
        except ValueError:
            continue
    return None


def _file_size(path: Path, fallback: int) -> int:
    try:
        return max(0, int(path.stat().st_size))
    except OSError:
        return max(0, int(fallback))


def _protected_paths(conn: sqlite3.Connection, exclude_device_id: str) -> set[str]:
    rows = conn.execute("SELECT local_path FROM backup_ledger WHERE device_id != ?;", (exclude_device_id,)).fetchall()
    return {_resolve_path(str(r["local_path"])) for r in rows}


def _cleanup_empty_dirs(root_dir: Path) -> None:
    if not root_dir.is_dir() or root_dir.is_symlink():
        return
    for dirpath, _dn, _fn in os.walk(root_dir, topdown=False, followlinks=False):
        dir_path = Path(dirpath)
        if dir_path.is_symlink():
            continue
        try:
            if not any(dir_path.iterdir()):
                dir_path.rmdir()
        except OSError:
            pass


def _cleanup_parent_chain(parent_dirs: set[Path]) -> None:
    home_dir = Path.home().resolve()
    for start_dir in sorted(parent_dirs, key=lambda p: len(p.parts), reverse=True):
        current = start_dir
        for _ in range(4):
            try:
                resolved = current.resolve()
            except OSError:
                break
            if resolved == home_dir or len(resolved.parts) <= 1 or resolved.name == "ParonArsiv":
                break
            try:
                if current.is_dir() and not current.is_symlink() and not any(current.iterdir()):
                    current.rmdir()
                else:
                    break
            except OSError:
                break
            current = current.parent


def _get_device_name(db: Database, device_id: str) -> str:
    with db.connection() as conn:
        row = conn.execute("SELECT display_name FROM devices WHERE id = ?;", (device_id,)).fetchone()
    if row is None:
        raise ValueError(f"Cihaz bulunamadı: '{device_id}'")
    return str(row["display_name"])


def _merge_fallback_rel(src_path: Path, captured_at: str | None, category: str | None) -> Path:
    if captured_at:
        m = re.match(r"^(\d{4})-(\d{2})", str(captured_at).strip())
        if m:
            return Path(m.group(1)) / m.group(2) / src_path.name
    return Path(sanitize_device_segment(str(category or "other"))) / src_path.name


def _transfer_file(src_path: Path, dest_path: Path, *, copy_only: bool) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if copy_only:
        shutil.copy2(src_path, dest_path)
    else:
        shutil.move(str(src_path), str(dest_path))


def merge_device_archives(
    db: Database, profiles: ProfileService, source_device_id: str, target_device_id: str,
) -> ArchiveMergeResult:
    """Kaynak cihazın arşiv kayıtlarını ve dosyalarını hedef cihaza tekilleştirerek birleştirir."""
    if source_device_id == target_device_id:
        raise ValueError("Kaynak ve hedef cihaz aynı olamaz.")

    source_name = _get_device_name(db, source_device_id)
    target_name = _get_device_name(db, target_device_id)
    source_root = Path(profiles.get_effective_profile(source_device_id).settings.backup_root).expanduser().resolve()
    target_root = Path(profiles.get_effective_profile(target_device_id).settings.backup_root).expanduser().resolve()
    source_base = source_root / sanitize_device_segment(source_name)
    target_base = target_root / sanitize_device_segment(target_name)
    moved_files = deduped_entries = updated_entries = bytes_freed = 0

    with db.transaction() as conn:
        source_rows = conn.execute(
            "SELECT id, content_hash, file_size, local_path, category, captured_at "
            "FROM backup_ledger WHERE device_id = ? ORDER BY id ASC;",
            (source_device_id,),
        ).fetchall()
        target_hashes = {
            str(r["content_hash"])
            for r in conn.execute("SELECT content_hash FROM backup_ledger WHERE device_id = ?;", (target_device_id,)).fetchall()
        }
        protected = _protected_paths(conn, source_device_id)

        for row in source_rows:
            entry_id = int(row["id"])
            content_hash = str(row["content_hash"])
            local_path_str = str(row["local_path"])
            src_path = Path(local_path_str)
            resolved_src = _resolve_path(src_path)

            if content_hash in target_hashes:
                if src_path.is_file() and resolved_src not in protected:
                    bytes_freed += _file_size(src_path, int(row["file_size"]))
                    src_path.unlink(missing_ok=True)
                conn.execute("DELETE FROM backup_ledger WHERE id = ?;", (entry_id,))
                deduped_entries += 1
                continue

            final_dest_str = local_path_str
            if src_path.is_file():
                rel = _relative_under(src_path, source_base) or _merge_fallback_rel(src_path, row["captured_at"], row["category"])
                final_dest = _unique_dest_path(target_base / rel)
                if resolved_src != _resolve_path(final_dest):
                    _transfer_file(src_path, final_dest, copy_only=resolved_src in protected)
                    moved_files += 1
                final_dest_str = str(final_dest)

            conn.execute("UPDATE backup_ledger SET device_id = ?, local_path = ? WHERE id = ?;", (target_device_id, final_dest_str, entry_id))
            updated_entries += 1
            target_hashes.add(content_hash)

    _cleanup_empty_dirs(source_base)
    return ArchiveMergeResult(moved_files=moved_files, deduped_entries=deduped_entries, updated_entries=updated_entries, bytes_freed=bytes_freed)


def move_device_archive(
    db: Database, profiles: ProfileService, device_id: str, new_root: str | Path,
) -> ArchiveMoveResult:
    """Cihazın arşiv dosyalarını ve profil kökünü yeni klasöre taşır."""
    device_name = _get_device_name(db, device_id)
    dest_root = Path(new_root).expanduser().resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    old_root = Path(profiles.get_effective_profile(device_id).settings.backup_root).expanduser().resolve()
    if old_root == dest_root:
        return ArchiveMoveResult(moved_files=0, updated_entries=0, new_root=str(dest_root))

    dev_seg = sanitize_device_segment(device_name)
    moved_files = updated_entries = 0

    with db.transaction() as conn:
        rows = conn.execute("SELECT id, local_path FROM backup_ledger WHERE device_id = ? ORDER BY id ASC;", (device_id,)).fetchall()
        protected = _protected_paths(conn, device_id)

        for row in rows:
            src_path = Path(str(row["local_path"]))
            if not src_path.is_file():
                continue
            resolved_src = _resolve_path(src_path)
            rel = _relative_under(src_path, old_root) or (Path(dev_seg) / src_path.name)
            final_dest = _unique_dest_path(dest_root / rel)
            if resolved_src != _resolve_path(final_dest):
                _transfer_file(src_path, final_dest, copy_only=resolved_src in protected)
                moved_files += 1
            cur = conn.execute("UPDATE backup_ledger SET local_path = ? WHERE id = ?;", (str(final_dest), int(row["id"])))
            updated_entries += cur.rowcount if cur.rowcount >= 0 else 1

    profiles.set_device_override(device_id, "backup_root", str(dest_root))
    _cleanup_empty_dirs(old_root / dev_seg)
    return ArchiveMoveResult(moved_files=moved_files, updated_entries=updated_entries, new_root=str(dest_root))


def purge_device_archive(db: Database, device_id: str, *, delete_files: bool = True) -> ArchivePurgeResult:
    """Cihazın yedek defteri kayıtlarını ve başka cihazca paylaşılmayan dosyalarını siler."""
    removed_files = bytes_freed = 0
    parent_dirs: set[Path] = set()

    with db.transaction() as conn:
        rows = conn.execute("SELECT id, local_path, file_size FROM backup_ledger WHERE device_id = ?;", (device_id,)).fetchall()
        if not rows:
            return ArchivePurgeResult(removed_entries=0, removed_files=0, bytes_freed=0)

        if delete_files:
            protected = _protected_paths(conn, device_id)
            unlinked: set[str] = set()
            for row in rows:
                src_path = Path(str(row["local_path"]))
                resolved = _resolve_path(src_path)
                if resolved in protected or resolved in unlinked or not src_path.is_file():
                    continue
                bytes_freed += _file_size(src_path, int(row["file_size"]))
                src_path.unlink(missing_ok=True)
                unlinked.add(resolved)
                parent_dirs.add(src_path.parent)
                removed_files += 1

        cursor = conn.execute("DELETE FROM backup_ledger WHERE device_id = ?;", (device_id,))
        removed_entries = cursor.rowcount if cursor.rowcount >= 0 else len(rows)

    if delete_files and parent_dirs:
        _cleanup_parent_chain(parent_dirs)
    return ArchivePurgeResult(removed_entries=int(removed_entries), removed_files=removed_files, bytes_freed=bytes_freed)


__all__ = [
    "ArchiveMergeResult", "ArchiveMoveResult", "ArchivePurgeResult",
    "merge_device_archives", "move_device_archive", "purge_device_archive",
]
