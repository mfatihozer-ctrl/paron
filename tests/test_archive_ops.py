import tempfile
import unittest
from pathlib import Path

from paron.core.archive_ops import (
    merge_device_archives,
    move_device_archive,
    purge_device_archive,
)
from paron.core.db import Database, utc_now_iso
from paron.core.models import DetectedDevice, DeviceIdentity
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry


class ArchiveOpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.db = Database(self.base / "db.sqlite")
        self.profiles = ProfileService(self.db, self.base / "archives")
        registry = DeviceRegistry(self.db)
        self.dev_a = registry.pair_device(DetectedDevice((DeviceIdentity("adb_serial", "A"),), "Eski Arşiv"))
        self.dev_b = registry.pair_device(DetectedDevice((DeviceIdentity("adb_serial", "B"),), "Benim Telefon"))
        self.dev_c = registry.pair_device(DetectedDevice((DeviceIdentity("adb_serial", "C"),), "Üçüncü"))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add_entry(self, device, path, content_hash, payload=b"archive"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO backup_ledger(device_id,content_hash,file_size,remote_path,local_path,category,backed_up_at) VALUES(?,?,?,?,?,?,?)",
                (device.id, content_hash, len(payload), "/remote/" + path.name, str(path), "photo", utc_now_iso()),
            )
        return path

    def ledger(self, device_id):
        with self.db.connection() as conn:
            return conn.execute("SELECT * FROM backup_ledger WHERE device_id=? ORDER BY id", (device_id,)).fetchall()

    def test_merge_device_archives_dedup_move_and_validation(self):
        with self.assertRaises(ValueError):
            merge_device_archives(self.db, self.profiles, self.dev_a.id, self.dev_a.id)
        with self.assertRaises(ValueError):
            merge_device_archives(self.db, self.profiles, self.dev_a.id, "missing")
        source_root = Path(self.profiles.get_effective_profile(self.dev_a.id).settings.backup_root) / "Eski Arşiv"
        target_root = Path(self.profiles.get_effective_profile(self.dev_b.id).settings.backup_root) / "Benim Telefon"
        dup = self.add_entry(self.dev_a, source_root / "2024" / "01" / "dup.jpg", "dup", b"duplicate source")
        self.add_entry(self.dev_b, target_root / "2024" / "01" / "existing.jpg", "dup", b"target")
        self.add_entry(self.dev_a, source_root / "2024" / "01" / "unique.jpg", "unique", b"unique")
        result = merge_device_archives(self.db, self.profiles, self.dev_a.id, self.dev_b.id)
        self.assertEqual((result.moved_files, result.deduped_entries, result.updated_entries), (1, 1, 1))
        self.assertGreater(result.bytes_freed, 0)
        self.assertFalse(dup.exists())
        rows = self.ledger(self.dev_b.id)
        moved = next(r for r in rows if r["content_hash"] == "unique")
        self.assertEqual(moved["device_id"], self.dev_b.id)
        self.assertTrue(Path(moved["local_path"]).is_file())
        self.assertTrue(Path(moved["local_path"]).resolve().is_relative_to(target_root.resolve()))
        self.assertFalse(self.ledger(self.dev_a.id))
        self.assertFalse(source_root.exists())

    def test_merge_protects_third_device_shared_path(self):
        root = Path(self.profiles.get_effective_profile(self.dev_a.id).settings.backup_root) / "Eski Arşiv"
        target_root = Path(self.profiles.get_effective_profile(self.dev_b.id).settings.backup_root) / "Benim Telefon"
        shared = self.add_entry(self.dev_a, root / "shared.jpg", "same", b"shared")
        self.add_entry(self.dev_b, target_root / "existing.jpg", "same", b"shared")
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO backup_ledger(device_id,content_hash,file_size,remote_path,local_path,category,backed_up_at) VALUES(?,?,?,?,?,?,?)",
                (self.dev_c.id, "same", 6, "/c/shared.jpg", str(shared), "photo", utc_now_iso()),
            )
        result = merge_device_archives(self.db, self.profiles, self.dev_a.id, self.dev_b.id)
        self.assertEqual(result.deduped_entries, 1)
        self.assertEqual(result.bytes_freed, 0)
        self.assertTrue(shared.is_file())

    def test_move_device_archive_relocates_files_and_updates_profile(self):
        root = Path(self.profiles.get_effective_profile(self.dev_a.id).settings.backup_root)
        old = self.add_entry(self.dev_a, root / "Eski Arşiv" / "2024" / "photo.jpg", "move")
        new_root = self.base / "new-root"
        result = move_device_archive(self.db, self.profiles, self.dev_a.id, new_root)
        self.assertEqual((result.moved_files, result.updated_entries), (1, 1))
        self.assertFalse(old.exists())
        row = self.ledger(self.dev_a.id)[0]
        self.assertTrue(Path(row["local_path"]).is_file())
        self.assertTrue(Path(row["local_path"]).is_relative_to(new_root.resolve()))
        self.assertEqual(self.profiles.get_effective_profile(self.dev_a.id).settings.backup_root, str(new_root.resolve()))
        noop = move_device_archive(self.db, self.profiles, self.dev_a.id, new_root)
        self.assertEqual((noop.moved_files, noop.updated_entries), (0, 0))

    def test_purge_device_archive_delete_files_and_protect_shared(self):
        root = self.base / "purge"
        keep = self.add_entry(self.dev_a, root / "keep.jpg", "keep")
        result = purge_device_archive(self.db, self.dev_a.id, delete_files=False)
        self.assertEqual(result.removed_entries, 1)
        self.assertEqual(result.removed_files, 0)
        self.assertFalse(self.ledger(self.dev_a.id))
        self.assertTrue(keep.exists())
        own = self.add_entry(self.dev_a, root / "own.jpg", "own")
        shared = self.add_entry(self.dev_a, root / "shared.jpg", "shared")
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO backup_ledger(device_id,content_hash,file_size,remote_path,local_path,category,backed_up_at) VALUES(?,?,?,?,?,?,?)",
                (self.dev_b.id, "shared", 7, "/b", str(shared), "photo", utc_now_iso()),
            )
        result = purge_device_archive(self.db, self.dev_a.id, delete_files=True)
        self.assertEqual(result.removed_entries, 2)
        self.assertEqual(result.removed_files, 1)
        self.assertFalse(own.exists())
        self.assertTrue(shared.exists())
        empty = purge_device_archive(self.db, self.dev_c.id)
        self.assertEqual((empty.removed_entries, empty.removed_files, empty.bytes_freed), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
