"""SHA-256 parmak izi hesaplama, artımlı yedek defteri (ledger) ve koşu geçmişi."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from paron.core.db import Database, utc_now_iso

VALID_RUN_STATUSES: frozenset[str] = frozenset({"running", "completed", "cancelled", "failed"})

def compute_file_sha256(path: Path | str, chunk_size: int = 1024 * 1024) -> str:
    """Dosyayı akışlı okuyarak küçük harfli SHA-256 hex özeti üretir."""
    if chunk_size <= 0:
        raise ValueError("chunk_size pozitif bir tam sayı olmalıdır.")
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest().lower()

@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """Yedek defterindeki (backup_ledger) tekil dosya kaydı."""

    id: int
    device_id: str
    content_hash: str
    file_size: int
    remote_path: str
    local_path: str
    category: str = "other"
    captured_at: str | None = None
    backed_up_at: str = ""
    offloaded: bool = False
    offloaded_at: str | None = None
    phash: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> LedgerEntry:
        keys = row.keys()
        return cls(
            id=int(row["id"]),
            device_id=str(row["device_id"]),
            content_hash=str(row["content_hash"]),
            file_size=int(row["file_size"]),
            remote_path=str(row["remote_path"]),
            local_path=str(row["local_path"]),
            category=str(row["category"]),
            captured_at=row["captured_at"],
            backed_up_at=str(row["backed_up_at"]),
            offloaded=bool(row["offloaded"]),
            offloaded_at=row["offloaded_at"],
            phash=row["phash"] if "phash" in keys else None,
        )


@dataclass(frozen=True, slots=True)
class BackupRunRecord:
    """Tek bir yedekleme veya kuru çalıştırma koşusunun (backup_runs) özeti."""

    id: str
    device_id: str
    started_at: str
    finished_at: str | None = None
    status: str = "running"
    dry_run: bool = False
    transport: str = "custom"
    scanned_count: int = 0
    copied_count: int = 0
    skipped_count: int = 0
    offloaded_count: int = 0
    error_count: int = 0
    bytes_copied: int = 0
    summary_json: str = "{}"

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> BackupRunRecord:
        return cls(
            id=str(row["id"]),
            device_id=str(row["device_id"]),
            started_at=str(row["started_at"]),
            finished_at=row["finished_at"],
            status=str(row["status"]),
            dry_run=bool(row["dry_run"]),
            transport=str(row["transport"]),
            scanned_count=int(row["scanned_count"]),
            copied_count=int(row["copied_count"]),
            skipped_count=int(row["skipped_count"]),
            offloaded_count=int(row["offloaded_count"]),
            error_count=int(row["error_count"]),
            bytes_copied=int(row["bytes_copied"]),
            summary_json=str(row["summary_json"]),
        )

    @property
    def is_auto(self) -> bool:
        """Koşunun otomatik tetiklenip tetiklenmediğini döner."""
        if not self.summary_json:
            return False
        try:
            data = json.loads(self.summary_json)
        except (TypeError, ValueError):
            return False
        return isinstance(data, dict) and data.get("trigger") == "auto"

def _format_captured_at(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    return value.isoformat() if isinstance(value, datetime) else str(value)


def _serialize_summary(summary: Mapping[str, Any] | str | None) -> str:
    if summary is None:
        return "{}"
    return summary if isinstance(summary, str) else json.dumps(dict(summary), ensure_ascii=False)


def _normalize_phash(phash: str | None) -> str | None:
    if phash is None:
        return None
    return phash.strip().lower() or None

class BackupLedger:
    """SQLite tabanlı artımlı yedekleme hash defteri ve koşu yöneticisi."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def find_by_hash(self, content_hash: str, device_id: str | None = None) -> LedgerEntry | None:
        """İçerik özetine göre en güncel yedek kaydını döner."""
        normalized_hash = content_hash.strip().lower()
        if not normalized_hash:
            return None
        with self._db.connection() as conn:
            if device_id is not None:
                row = conn.execute(
                    "SELECT * FROM backup_ledger WHERE device_id = ? AND content_hash = ? ORDER BY id DESC LIMIT 1;",
                    (device_id, normalized_hash),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM backup_ledger WHERE content_hash = ? ORDER BY id DESC LIMIT 1;",
                    (normalized_hash,),
                ).fetchone()
        return LedgerEntry.from_row(row) if row is not None else None

    def find_by_remote(self, device_id: str, remote_path: str, file_size: int | None = None) -> LedgerEntry | None:
        """Cihaz ve uzak yol (ve opsiyonel boyut) eşleşen en güncel kaydı döner."""
        with self._db.connection() as conn:
            if file_size is not None:
                row = conn.execute(
                    "SELECT * FROM backup_ledger WHERE device_id = ? AND remote_path = ? AND file_size = ? ORDER BY id DESC LIMIT 1;",
                    (device_id, remote_path, int(file_size)),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM backup_ledger WHERE device_id = ? AND remote_path = ? ORDER BY id DESC LIMIT 1;",
                    (device_id, remote_path),
                ).fetchone()
        return LedgerEntry.from_row(row) if row is not None else None

    def record_backup(
        self,
        device_id: str,
        content_hash: str,
        file_size: int,
        remote_path: str,
        local_path: str | Path,
        category: str = "other",
        captured_at: datetime | str | None = None,
        phash: str | None = None,
    ) -> LedgerEntry:
        """Yeni yedeklenen veya tekilleştirilen dosya kaydını deftere yazar."""
        normalized_hash = content_hash.strip().lower()
        captured_iso = _format_captured_at(captured_at)
        backed_up_at = utc_now_iso()
        local_path_str = str(local_path)
        clean_category = category or "other"
        clean_phash = _normalize_phash(phash)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO backup_ledger(device_id, content_hash, file_size, remote_path, local_path, "
                "category, captured_at, backed_up_at, offloaded, offloaded_at, phash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?);",
                (
                    device_id, normalized_hash, int(file_size), remote_path,
                    local_path_str, clean_category, captured_iso, backed_up_at, clean_phash,
                ),
            )
            entry_id = int(cursor.lastrowid)
        return LedgerEntry(
            id=entry_id, device_id=device_id, content_hash=normalized_hash,
            file_size=int(file_size), remote_path=remote_path, local_path=local_path_str,
            category=clean_category, captured_at=captured_iso, backed_up_at=backed_up_at,
            offloaded=False, offloaded_at=None, phash=clean_phash,
        )

    def mark_offloaded(self, entry_id: int) -> None:
        """Doğrulama sonrası telefondan silinen kaydı boşaltılmış olarak işaretler."""
        now = utc_now_iso()
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE backup_ledger SET offloaded = 1, offloaded_at = ? WHERE id = ?;",
                (now, int(entry_id)),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"Ledger kaydı bulunamadı: {entry_id}")

    def update_phash(self, entry_id: int, phash: str) -> None:
        """Ledger kaydının algısal görsel özetini (phash) günceller."""
        clean_phash = _normalize_phash(phash)
        if not clean_phash:
            raise ValueError("phash boş olamaz.")
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE backup_ledger SET phash = ? WHERE id = ?;",
                (clean_phash, int(entry_id)),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"Ledger kaydı bulunamadı: {entry_id}")

    def list_entries_missing_phash(self, limit: int = 500) -> list[LedgerEntry]:
        """Henüz phash değeri hesaplanmamış yedek kayıtlarını listeler."""
        safe_limit = max(1, int(limit))
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM backup_ledger WHERE phash IS NULL OR phash = '' ORDER BY id ASC LIMIT ?;",
                (safe_limit,),
            ).fetchall()
        return [LedgerEntry.from_row(row) for row in rows]

    def list_all_entries(self) -> list[LedgerEntry]:
        """Defterdeki tüm yedek kayıtlarını eklenme sırasıyla listeler."""
        with self._db.connection() as conn:
            rows = conn.execute("SELECT * FROM backup_ledger ORDER BY id ASC;").fetchall()
        return [LedgerEntry.from_row(row) for row in rows]

    def update_local_path(self, entry_id: int, new_local_path: str | Path) -> None:
        """Ledger kaydının yerel dosya yolunu günceller."""
        path_str = str(new_local_path).strip()
        if not path_str:
            raise ValueError("new_local_path boş olamaz.")
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE backup_ledger SET local_path = ? WHERE id = ?;",
                (path_str, int(entry_id)),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"Ledger kaydı bulunamadı: {entry_id}")

    def delete_entry(self, entry_id: int) -> None:
        """Belirtilen ledger kaydını defterden siler."""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM backup_ledger WHERE id = ?;", (int(entry_id),))

    def create_run(self, device_id: str, transport: str, dry_run: bool = False) -> BackupRunRecord:
        """Yeni bir yedekleme veya önizleme koşusu başlatır."""
        run_id = str(uuid.uuid4())
        started_at = utc_now_iso()
        clean_transport = (transport or "custom").strip() or "custom"
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO backup_runs(id, device_id, started_at, status, dry_run, transport) "
                "VALUES (?, ?, ?, 'running', ?, ?);",
                (run_id, device_id, started_at, 1 if dry_run else 0, clean_transport),
            )
        return BackupRunRecord(
            id=run_id, device_id=device_id, started_at=started_at,
            status="running", dry_run=bool(dry_run), transport=clean_transport,
        )

    def finish_run(
        self,
        run_id: str,
        status: str,
        scanned_count: int,
        copied_count: int,
        skipped_count: int,
        offloaded_count: int,
        error_count: int,
        bytes_copied: int,
        summary: Mapping[str, Any] | str | None = None,
    ) -> BackupRunRecord:
        """Çalışan bir yedekleme koşusunu istatistiklerle sonlandırır."""
        if status not in VALID_RUN_STATUSES:
            raise ValueError(f"Geçersiz koşu durumu: '{status}'")
        finished_at = utc_now_iso()
        summary_json = _serialize_summary(summary)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE backup_runs SET finished_at = ?, status = ?, scanned_count = ?, "
                "copied_count = ?, skipped_count = ?, offloaded_count = ?, error_count = ?, "
                "bytes_copied = ?, summary_json = ? WHERE id = ?;",
                (
                    finished_at, status, int(scanned_count), int(copied_count),
                    int(skipped_count), int(offloaded_count), int(error_count),
                    int(bytes_copied), summary_json, run_id,
                ),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"Yedekleme koşusu bulunamadı: '{run_id}'")
            row = conn.execute("SELECT * FROM backup_runs WHERE id = ?;", (run_id,)).fetchone()
        assert row is not None
        return BackupRunRecord.from_row(row)

    def list_runs(self, device_id: str, limit: int = 20) -> list[BackupRunRecord]:
        """Belirtilen cihazın en yeni yedekleme koşularını listeler."""
        safe_limit = max(1, int(limit))
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM backup_runs WHERE device_id = ? ORDER BY started_at DESC, rowid DESC LIMIT ?;",
                (device_id, safe_limit),
            ).fetchall()
        return [BackupRunRecord.from_row(row) for row in rows]

    def clear_runs(self, device_id: str) -> int:
        """Belirtilen cihazın yalnızca koşu geçmişini (backup_runs) siler."""
        with self._db.transaction() as conn:
            cur = conn.execute("DELETE FROM backup_runs WHERE device_id = ?;", (device_id,))
            return max(0, int(cur.rowcount))

    def get_device_stats(self, device_id: str) -> dict[str, int]:
        """Cihazın toplam yedeklenen dosya, bayt ve boşaltılan dosya sayısını döner."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total_files, COALESCE(SUM(file_size), 0) AS total_bytes, "
                "COALESCE(SUM(CASE WHEN offloaded = 1 THEN 1 ELSE 0 END), 0) AS offloaded_files "
                "FROM backup_ledger WHERE device_id = ?;",
                (device_id,),
            ).fetchone()
        if row is None:
            return {"total_files": 0, "total_bytes": 0, "offloaded_files": 0}
        return {
            "total_files": int(row["total_files"]),
            "total_bytes": int(row["total_bytes"]),
            "offloaded_files": int(row["offloaded_files"]),
        }


__all__ = ["BackupLedger", "BackupRunRecord", "LedgerEntry", "VALID_RUN_STATUSES", "compute_file_sha256"]
