import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from PIL import Image

from paron.core.backup_service import BackupService
from paron.core.db import Database
from paron.core.ledger import BackupLedger
from paron.core.models import DeviceRecord, ProfileSettings
from paron.core.profiles import ProfileService
from paron.engines.base import RemoteFileEntry


class FakeTransferEngine:
    name = "fake"

    def __init__(self, files, cancel_after_pulls=None, cancel_event=None):
        self.files = files
        self.removed = []
        self.pulled = []
        self._cancel_after_pulls = cancel_after_pulls
        self._cancel_event = cancel_event

    def is_available(self):
        return True

    def list_files(self, source_folders):
        return [RemoteFileEntry(p, len(b), mtime) for p, (b, mtime) in self.files.items()]

    def pull_file(self, remote_path, local_destination):
        local_destination.parent.mkdir(parents=True, exist_ok=True)
        local_destination.write_bytes(self.files[remote_path][0])
        self.pulled.append(remote_path)
        if self._cancel_after_pulls is not None and self._cancel_event is not None:
            if len(self.pulled) >= self._cancel_after_pulls:
                self._cancel_event.set()

    def remove_file(self, remote_path):
        self.removed.append(remote_path)
        return True


class BackupServiceTests(unittest.TestCase):
    def setup_service(self, tmp, **profile_args):
        db = Database(Path(tmp) / "db.sqlite")
        with db.transaction() as c:
            c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d','Phone','n')")
        profiles = ProfileService(db)
        profiles.update_default_profile(
            ProfileSettings(
                backup_root=str(Path(tmp) / "archive"),
                source_folders=["DCIM"],
                excluded_folders=[],
                **profile_args,
            )
        )
        return db, profiles, BackupLedger(db), BackupService(db, profiles, BackupLedger(db)), DeviceRecord(id="d", display_name="Phone")

    def test_extensionless_remote_file_gets_magic_extension_and_stays_incremental(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, ledger, svc, dev = self.setup_service(tmp, near_duplicate_check=True)
            image = Path(tmp) / "input.png"
            Image.new("RGB", (12, 8), color="green").save(image)
            remote_path = "DCIM/Camera/IMG_NOEXT"
            eng = FakeTransferEngine({remote_path: (image.read_bytes(), 1740000000)})

            first = svc.run_backup(dev, eng)
            entry = ledger.find_by_remote("d", remote_path)
            self.assertEqual(first.copied_count, 1)
            self.assertTrue(entry.local_path.endswith(".png"))
            self.assertTrue(Path(entry.local_path).is_file())
            self.assertEqual(entry.remote_path, remote_path)
            self.assertRegex(entry.phash or "", r"^[0-9a-fA-F]{16}$")

            second = svc.run_backup(dev, eng)
            self.assertEqual(second.copied_count, 0)
            self.assertEqual(second.skipped_count, 1)
            db.close()

    def test_near_duplicate_check_enabled_records_phash_for_images_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, ledger, svc, dev = self.setup_service(tmp, near_duplicate_check=True)
            image = Path(tmp) / "input.png"
            Image.new("RGB", (12, 8), color="red").save(image)
            eng = FakeTransferEngine({"DCIM/photo.png": (image.read_bytes(), 1740000000), "DCIM/note.txt": (b"hello", 1740000000)})
            svc.run_backup(dev, eng)
            photo = ledger.find_by_remote("d", "DCIM/photo.png")
            note = ledger.find_by_remote("d", "DCIM/note.txt")
            self.assertRegex(photo.phash or "", r"^[0-9a-fA-F]{16}$")
            self.assertIsNone(note.phash)
            db.close()

    def test_near_duplicate_check_disabled_skips_phash(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, ledger, svc, dev = self.setup_service(tmp, near_duplicate_check=False)
            image = Path(tmp) / "input.png"
            Image.new("RGB", (12, 8), color="blue").save(image)
            eng = FakeTransferEngine({"DCIM/photo.png": (image.read_bytes(), 1740000000)})
            with patch("paron.core.backup_service.compute_dhash") as compute:
                svc.run_backup(dev, eng)
            self.assertIsNone(ledger.find_by_remote("d", "DCIM/photo.png").phash)
            compute.assert_not_called()
            db.close()

    def test_dry_run_and_incremental(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, _ledger, svc, dev = self.setup_service(tmp)
            eng = FakeTransferEngine({"DCIM/a.jpg": (b"a", 1740000000)})
            plan = svc.run_backup(dev, eng, dry_run=True)
            self.assertEqual((plan.copied_count, plan.planned_actions[0][1]), (1, "copy"))
            self.assertFalse((Path(tmp) / "archive").exists())
            self.assertEqual(eng.pulled, [])
            self.assertEqual(eng.removed, [])
            with db.connection() as c:
                self.assertEqual(c.execute("SELECT dry_run FROM backup_runs").fetchone()[0], 1)

            first = svc.run_backup(dev, eng)
            self.assertEqual(first.copied_count, 1)
            second = svc.run_backup(dev, eng)
            self.assertEqual(second.copied_count, 0)
            self.assertEqual(second.skipped_count, 1)
            db.close()

    def test_dedup_skip_exact_across_folders_and_devices(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, _ledger, svc, dev1 = self.setup_service(tmp, dedup_mode="skip_exact")
            with db.transaction() as c:
                c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d2','Tablet','n')")
            dev2 = DeviceRecord(id="d2", display_name="Tablet")

            eng1 = FakeTransferEngine({"DCIM/a.jpg": (b"same-bytes", 1740000000), "DCIM/sub/b.jpg": (b"same-bytes", 1740000000)})
            res1 = svc.run_backup(dev1, eng1)
            self.assertEqual(res1.copied_count, 1)
            self.assertEqual(res1.skipped_count, 1)

            eng2 = FakeTransferEngine({"DCIM/other.jpg": (b"same-bytes", 1740000000)})
            res2 = svc.run_backup(dev2, eng2)
            self.assertEqual(res2.copied_count, 0)
            self.assertEqual(res2.skipped_count, 1)
            db.close()

    def test_dedup_hardlink_and_oserror_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, ledger, svc, dev = self.setup_service(tmp, dedup_mode="hardlink")
            eng = FakeTransferEngine({
                "DCIM/IMG_20250412_100000.jpg": (b"hardlink-payload", 1744452000),
                "DCIM/sub/IMG_20250412_100001.jpg": (b"hardlink-payload", 1744452001),
            })
            res = svc.run_backup(dev, eng)
            self.assertEqual(res.copied_count, 2)
            e1 = ledger.find_by_remote("d", "DCIM/IMG_20250412_100000.jpg")
            e2 = ledger.find_by_remote("d", "DCIM/sub/IMG_20250412_100001.jpg")
            self.assertIsNotNone(e1)
            self.assertIsNotNone(e2)
            p1, p2 = Path(e1.local_path), Path(e2.local_path)
            self.assertNotEqual(p1, p2)
            self.assertEqual(os.stat(p1).st_ino, os.stat(p2).st_ino)

            eng_fallback = FakeTransferEngine({"DCIM/sub2/IMG_20250412_100002.jpg": (b"hardlink-payload", 1744452002)})
            with patch("paron.core.backup_service.os.link", side_effect=OSError("cross-device link")):
                res_fb = svc.run_backup(dev, eng_fallback)
            self.assertEqual(res_fb.copied_count, 1)
            e3 = ledger.find_by_remote("d", "DCIM/sub2/IMG_20250412_100002.jpg")
            p3 = Path(e3.local_path)
            self.assertEqual(p3.read_bytes(), b"hardlink-payload")
            self.assertNotEqual(os.stat(p1).st_ino, os.stat(p3).st_ino)
            db.close()

    def test_dedup_keep_all_writes_both_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, ledger, svc, dev = self.setup_service(tmp, dedup_mode="keep_all")
            eng = FakeTransferEngine({
                "DCIM/IMG_20250412_100000.jpg": (b"dup-payload", 1744452000),
                "DCIM/sub/IMG_20250412_100001.jpg": (b"dup-payload", 1744452001),
            })
            res = svc.run_backup(dev, eng)
            self.assertEqual(res.copied_count, 2)
            self.assertEqual(res.skipped_count, 0)
            e1 = ledger.find_by_remote("d", "DCIM/IMG_20250412_100000.jpg")
            e2 = ledger.find_by_remote("d", "DCIM/sub/IMG_20250412_100001.jpg")
            self.assertNotEqual(e1.local_path, e2.local_path)
            self.assertTrue(Path(e1.local_path).is_file() and Path(e2.local_path).is_file())
            db.close()

    def test_offload_disabled_never_deletes_old_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, _ledger, svc, dev = self.setup_service(tmp, offload_after_backup=False, offload_keep_recent_days=1)
            old_ts = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
            eng = FakeTransferEngine({"DCIM/old.jpg": (b"data", old_ts)})
            res = svc.run_backup(dev, eng, now=datetime(2025, 1, 1, tzinfo=timezone.utc))
            self.assertEqual(res.offloaded_count, 0)
            self.assertEqual(eng.removed, [])
            db.close()

    def test_verified_offload_respects_age_and_marks_offloaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, ledger, svc, dev = self.setup_service(
                tmp, offload_after_backup=True, offload_keep_recent_days=30
            )
            now = datetime(2025, 5, 1, 12, 0, tzinfo=timezone.utc)
            recent_ts = (now - timedelta(days=10)).timestamp()
            old_ts = (now - timedelta(days=45)).timestamp()
            eng = FakeTransferEngine({
                "DCIM/recent.jpg": (b"recent-data", recent_ts),
                "DCIM/old.jpg": (b"old-data", old_ts),
            })
            res = svc.run_backup(dev, eng, now=now)
            self.assertEqual(res.copied_count, 2)
            self.assertEqual(res.offloaded_count, 1)
            self.assertEqual(eng.removed, ["DCIM/old.jpg"])
            self.assertEqual(ledger.find_by_remote("d", "DCIM/recent.jpg").offloaded, False)
            self.assertEqual(ledger.find_by_remote("d", "DCIM/old.jpg").offloaded, True)
            db.close()

    def test_verified_offload_never_deletes_when_local_archive_corrupted_or_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, profiles, ledger, svc, dev = self.setup_service(
                tmp, offload_after_backup=False, offload_keep_recent_days=30
            )
            now = datetime(2025, 5, 1, 12, 0, tzinfo=timezone.utc)
            old_ts = (now - timedelta(days=45)).timestamp()
            eng = FakeTransferEngine({
                "DCIM/corrupted.jpg": (b"12345678", old_ts),
                "DCIM/deleted.jpg": (b"abcdefgh", old_ts),
            })
            svc.run_backup(dev, eng, now=now)

            corrupted_entry = ledger.find_by_remote("d", "DCIM/corrupted.jpg")
            deleted_entry = ledger.find_by_remote("d", "DCIM/deleted.jpg")
            # Corrupt local archive with same byte length (hash mismatch) and delete the other file
            Path(corrupted_entry.local_path).write_bytes(b"XXXXXXXX")
            Path(deleted_entry.local_path).unlink()

            profiles.update_default_profile(
                ProfileSettings(
                    backup_root=str(Path(tmp) / "archive"),
                    source_folders=["DCIM"],
                    excluded_folders=[],
                    offload_after_backup=True,
                    offload_keep_recent_days=30,
                )
            )
            res = svc.run_backup(dev, eng, now=now)
            self.assertEqual(eng.removed, [])
            self.assertEqual(res.offloaded_count, 0)
            self.assertFalse(ledger.find_by_remote("d", "DCIM/corrupted.jpg").offloaded)
            self.assertFalse(ledger.find_by_remote("d", "DCIM/deleted.jpg").offloaded)
            db.close()

    def test_cancel_event_mid_run_leaves_no_tmp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _profiles, _ledger, svc, dev = self.setup_service(tmp)
            event = threading.Event()
            eng = FakeTransferEngine(
                {"DCIM/1.jpg": (b"one", 1740000000), "DCIM/2.jpg": (b"two", 1740000001)},
                cancel_after_pulls=1,
                cancel_event=event,
            )
            res = svc.run_backup(dev, eng, cancel_event=event)
            self.assertEqual(res.status, "cancelled")
            self.assertEqual(len(eng.pulled), 1)
            self.assertEqual(list((Path(tmp) / "archive").rglob("*.paron.tmp")), [])
            db.close()
