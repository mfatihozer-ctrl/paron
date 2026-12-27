"""SQLite WAL veritabanı bağlantısı ve şema sürümleme (migration) katmanı."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 3

_SCHEMA_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS devices (
        id TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        manufacturer TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        trusted INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        last_seen_at TEXT,
        notes TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS device_identities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        value TEXT NOT NULL,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        UNIQUE(kind, value)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_device_identities_device_id
        ON device_identities(device_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS device_profiles (
        device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
        overrides_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL
    )
    """,
)

_SCHEMA_V2_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS backup_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
        content_hash TEXT NOT NULL,
        file_size INTEGER NOT NULL,
        remote_path TEXT NOT NULL,
        local_path TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'other',
        captured_at TEXT,
        backed_up_at TEXT NOT NULL,
        offloaded INTEGER NOT NULL DEFAULT 0,
        offloaded_at TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_ledger_hash
        ON backup_ledger(content_hash)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_ledger_device_remote
        ON backup_ledger(device_id, remote_path)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_ledger_device_hash
        ON backup_ledger(device_id, content_hash)
    """,
    """
    CREATE TABLE IF NOT EXISTS backup_runs (
        id TEXT PRIMARY KEY,
        device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL,
        dry_run INTEGER NOT NULL DEFAULT 0,
        transport TEXT NOT NULL,
        scanned_count INTEGER NOT NULL DEFAULT 0,
        copied_count INTEGER NOT NULL DEFAULT 0,
        skipped_count INTEGER NOT NULL DEFAULT 0,
        offloaded_count INTEGER NOT NULL DEFAULT 0,
        error_count INTEGER NOT NULL DEFAULT 0,
        bytes_copied INTEGER NOT NULL DEFAULT 0,
        summary_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
)


def utc_now_iso() -> str:
    """UTC zamanını ISO-8601 metni olarak döndürür."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe, WAL modlu ve şema sürümlemeli SQLite veritabanı yöneticisi."""

    def __init__(self, db_path: Path | str) -> None:
        self._raw_path = str(db_path)
        self.db_path = Path(db_path)
        self._is_memory = self._raw_path == ":memory:" or self._raw_path.startswith("file::memory:")
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        if not self._is_memory:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            self._raw_path if self._is_memory else str(self.db_path),
            timeout=5.0,
            check_same_thread=False,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        if not self._is_memory:
            conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _get_connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def initialize(self) -> None:
        """Veritabanı bağlantısını açar ve eksik şema sürümlerini uygular."""
        with self._lock:
            conn = self._get_connection()
            current_version = self._read_schema_version(conn)
            if current_version < 1:
                self._apply_migration(conn, 1, _SCHEMA_V1_STATEMENTS)
                current_version = 1
            if current_version < 2:
                self._apply_migration(conn, 2, _SCHEMA_V2_STATEMENTS)
                current_version = 2
            if current_version < 3:
                self._apply_v3_migration(conn)

    def _apply_v3_migration(self, conn: sqlite3.Connection) -> None:
        """backup_ledger tablosuna idempotent ve atomik biçimde phash sütunu ve indeksini ekler."""
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(backup_ledger);").fetchall()
            }
            if "phash" not in cols:
                conn.execute("ALTER TABLE backup_ledger ADD COLUMN phash TEXT;")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ledger_phash ON backup_ledger(phash);"
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
                "VALUES (?, ?);",
                (3, utc_now_iso()),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def _apply_migration(
        self,
        conn: sqlite3.Connection,
        version: int,
        statements: tuple[str, ...],
    ) -> None:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
                "VALUES (?, ?);",
                (version, utc_now_iso()),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def _read_schema_version(self, conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations';"
        ).fetchone()
        if row is None:
            return 0
        ver_row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS ver FROM schema_migrations;"
        ).fetchone()
        return int(ver_row["ver"]) if ver_row is not None else 0

    def schema_version(self) -> int:
        """Uygulanmış en yüksek şema sürümünü döner."""
        with self._lock:
            return self._read_schema_version(self._get_connection())

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Thread-safe okuma/sorgu bağlantısı sağlar."""
        with self._lock:
            yield self._get_connection()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Atomik yazma işlemleri için kilitli SQLite transaction context manager."""
        with self._lock:
            conn = self._get_connection()
            nested = conn.in_transaction
            if not nested:
                conn.execute("BEGIN IMMEDIATE;")
            try:
                yield conn
                if not nested:
                    conn.execute("COMMIT;")
            except Exception:
                if not nested and conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def close(self) -> None:
        """Açık veritabanı bağlantısını kapatır."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> Database:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()


__all__ = ["Database", "SCHEMA_VERSION", "utc_now_iso"]
