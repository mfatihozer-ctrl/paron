"""Paron veritabanından bağımsız herhangi bir yerel klasörde iki kademeli tekilleştirme taraması."""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from paron.core.dedup import (
    ExactDuplicateGroup,
    NearDuplicateGroup,
    cluster_near_entries,
    compute_dhash,
    group_exact_entries,
)
from paron.core.ledger import LedgerEntry, compute_file_sha256


def _collect_files(folder: Path) -> list[tuple[Path, int]]:
    """Klasördeki sembolik olmayan tüm normal dosyaları (yol, bayt) olarak toplar."""
    collected: list[tuple[Path, int]] = []
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(name for name in dirnames if not (current / name).is_symlink())
        for filename in sorted(filenames):
            if filename.endswith(".paron.tmp"):
                continue
            file_path = current / filename
            if file_path.is_symlink():
                continue
            try:
                if not file_path.is_file():
                    continue
                size = max(0, int(file_path.stat().st_size))
            except OSError:
                continue
            collected.append((file_path, size))
    return collected


def scan_folder_duplicates(
    folder: Path | str,
    max_distance: int = 8,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[list[ExactDuplicateGroup], list[NearDuplicateGroup]]:
    """Verilen yerel klasörü özyinelemeli tarayıp kesin ve görsel benzer kopya gruplarını döner."""
    if max_distance < 0:
        raise ValueError("max_distance negatif olamaz.")
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(f"Taranacak klasör bulunamadı: {folder}")

    files = _collect_files(root)
    total = len(files)
    if total == 0:
        return [], []

    size_counts: dict[int, int] = defaultdict(int)
    for _path, size in files:
        size_counts[size] += 1

    entries: list[LedgerEntry] = []
    dhash_by_content: dict[str, str | None] = {}

    for idx, (file_path, size) in enumerate(files, start=1):
        if size_counts[size] >= 2:
            try:
                content_hash = compute_file_sha256(file_path)
            except OSError:
                if on_progress is not None:
                    on_progress(idx, total)
                continue
        else:
            content_hash = f"unique:{idx}"

        if content_hash in dhash_by_content:
            phash = dhash_by_content[content_hash]
        else:
            phash = compute_dhash(file_path)
            dhash_by_content[content_hash] = phash

        path_str = str(file_path)
        entries.append(
            LedgerEntry(
                id=-idx,
                device_id="__folder__",
                content_hash=content_hash,
                file_size=size,
                remote_path=path_str,
                local_path=path_str,
                phash=phash,
            )
        )
        if on_progress is not None:
            on_progress(idx, total)

    return group_exact_entries(entries), cluster_near_entries(entries, max_distance=max_distance)


__all__ = ["scan_folder_duplicates"]
