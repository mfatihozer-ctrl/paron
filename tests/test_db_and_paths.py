import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from paron.core.db import Database
from paron.core.paths import AppPaths, resolve_logo_path
from paron import i18n


class PathsTests(unittest.TestCase):
    def test_base_override_and_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.from_env(Path(tmp) / "root")
            self.assertEqual(paths.data_dir, Path(tmp) / "root/data")
            self.assertEqual(paths.db_path.name, "paron.db")
            self.assertIs(paths.ensure_dirs(include_backup_root=True), paths)
            for p in (paths.data_dir, paths.config_dir, paths.cache_dir, paths.default_backup_root):
                self.assertTrue(p.is_dir())

    def test_xdg_absolute_and_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"XDG_DATA_HOME": str(Path(tmp)/"data"), "XDG_CONFIG_HOME":"relative", "XDG_CACHE_HOME":str(Path(tmp)/"cache")}):
                paths = AppPaths.from_env()
            self.assertEqual(paths.data_dir, Path(tmp)/"data/paron")
            self.assertEqual(paths.cache_dir, Path(tmp)/"cache/paron")
            self.assertEqual(paths.config_dir, Path.home()/".config/paron")


class DatabaseTests(unittest.TestCase):
    def test_schema_pragmas_idempotency_and_cascade(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp)/"db.sqlite")
            with db.connection() as c:
                self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(c.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], 3)
                self.assertEqual(db.schema_version(), 3)
                self.assertIn("phash", {r[1] for r in c.execute("PRAGMA table_info(backup_ledger)")})
                self.assertIsNotNone(c.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='idx_ledger_phash'").fetchone())
                for table in ("backup_ledger", "backup_runs"):
                    self.assertIsNotNone(c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())
            db.initialize()
            with db.connection() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], 3)
            with db.transaction() as c:
                c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d','D','now')")
                c.execute("INSERT INTO device_profiles(device_id,updated_at) VALUES('d','now')")
                c.execute("INSERT INTO device_identities(device_id,kind,value,first_seen_at,last_seen_at) VALUES('d','adb_serial','s','n','n')")
                c.execute("INSERT INTO backup_ledger(device_id,content_hash,file_size,remote_path,local_path,backed_up_at) VALUES('d','h',1,'r','l','n')")
                c.execute("INSERT INTO backup_runs(id,device_id,started_at,status,transport) VALUES('r','d','n','running','adb')")
                c.execute("DELETE FROM devices WHERE id='d'")
                self.assertEqual(c.execute("SELECT count(*) FROM device_profiles").fetchone()[0], 0)
                self.assertEqual(c.execute("SELECT count(*) FROM device_identities").fetchone()[0], 0)
                self.assertEqual(c.execute("SELECT count(*) FROM backup_ledger").fetchone()[0], 0)
                self.assertEqual(c.execute("SELECT count(*) FROM backup_runs").fetchone()[0], 0)
            db.close()

    def test_v1_migrates_atomically_to_v3_preserving_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite"
            old = Database(path)
            # Create a v1-shaped database directly, then reopen after downgrading version metadata.
            with old.transaction() as c:
                c.execute("DELETE FROM backup_ledger"); c.execute("DELETE FROM backup_runs")
                c.execute("DELETE FROM schema_migrations WHERE version>1")
                c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('legacy','Legacy','yesterday')")
            old.close()
            conn = __import__('sqlite3').connect(path)
            try:
                with conn:
                    conn.execute("DROP TABLE backup_ledger")
                    conn.execute("DROP TABLE backup_runs")
            finally:
                conn.close()
            db = Database(path)
            with db.connection() as c:
                self.assertEqual(db.schema_version(), 3)
                self.assertEqual(c.execute("SELECT display_name FROM devices WHERE id='legacy'").fetchone()[0], "Legacy")
                self.assertEqual(c.execute("SELECT count(*) FROM backup_ledger").fetchone()[0], 0)
                self.assertEqual(c.execute("SELECT count(*) FROM backup_runs").fetchone()[0], 0)
                self.assertIn("phash", {r[1] for r in c.execute("PRAGMA table_info(backup_ledger)")})
            db.close()

    def test_v2_migrates_atomically_to_v3_preserving_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v2.sqlite"
            db = Database(path)
            with db.transaction() as c:
                c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d','D','now')")
                c.execute("INSERT INTO backup_ledger(device_id,content_hash,file_size,remote_path,local_path,backed_up_at) VALUES('d','hash',12,'r','l','now')")
                c.execute("DELETE FROM schema_migrations WHERE version=3")
            with db.connection() as c:
                c.execute("DROP INDEX idx_ledger_phash")
                c.execute("ALTER TABLE backup_ledger DROP COLUMN phash")
            db.initialize()
            with db.connection() as c:
                self.assertEqual(db.schema_version(), 3)
                self.assertEqual(c.execute("SELECT content_hash FROM backup_ledger").fetchone()[0], "hash")
                self.assertIn("phash", {r[1] for r in c.execute("PRAGMA table_info(backup_ledger)")})
                self.assertEqual(c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], 3)
            db.close()

    def test_logo_resolution_priority_order(self):
        repo_root = Path(__file__).resolve().parents[1]
        asset_logo = repo_root / "assets" / "paron-logo.svg"
        hicolor_logo = repo_root / "data" / "icons" / "hicolor" / "scalable" / "apps" / "org.paron.App.svg"
        usr_asset = Path("/usr/share/paron/assets/paron-logo.svg")
        usr_hicolor = Path("/usr/share/icons/hicolor/scalable/apps/org.paron.App.svg")

        self.assertEqual(resolve_logo_path(), asset_logo)

        with patch.object(Path, "is_file", autospec=True, side_effect=lambda p: p in {hicolor_logo, usr_asset, usr_hicolor}):
            self.assertEqual(resolve_logo_path(), hicolor_logo)
        with patch.object(Path, "is_file", autospec=True, side_effect=lambda p: p in {usr_asset, usr_hicolor}):
            self.assertEqual(resolve_logo_path(), usr_asset)
        with patch.object(Path, "is_file", autospec=True, side_effect=lambda p: p == usr_hicolor):
            self.assertEqual(resolve_logo_path(), usr_hicolor)
        with patch.object(Path, "is_file", autospec=True, return_value=False):
            self.assertIsNone(resolve_logo_path())

    def test_concurrent_thread_access(self):
        db = Database(":memory:")
        errors = []
        def work(i):
            try:
                with db.transaction() as c:
                    c.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?)", (str(i), "1", "n"))
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(errors, [])
        with db.connection() as c: self.assertEqual(c.execute("SELECT count(*) FROM app_settings").fetchone()[0], 12)
        db.close()

    def test_i18n_fallback(self):
        tr = i18n.setup_i18n("en", Path("/missing/locale"))
        self.assertEqual(i18n._("metin"), "metin")
        self.assertIsNotNone(tr)
        i18n.setup_i18n("tr")

