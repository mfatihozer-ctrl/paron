import errno
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from paron.core.auto_mirror import AutoMirrorCoordinator, MirrorTarget, sync_target
from paron.core.db import Database
from paron.core.profiles import ProfileService


class AutoMirrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "archive"
        self.source.mkdir()
        self.db = Database(self.root / "db.sqlite")
        self.profiles = ProfileService(self.db, self.source)
        self.coordinator = AutoMirrorCoordinator(self.db, self.profiles)

    def tearDown(self):
        self.coordinator.stop()
        self.db.close()
        self.tmp.cleanup()

    def test_config_persistence_and_target_crud(self):
        dst = self.root / "target"
        target = self.coordinator.add_target(str(dst))
        updated = self.coordinator.update_target(target.id, enabled=False, use_hardlinks=False, delete_removed=True)
        self.assertFalse(updated.enabled)
        cfg = self.coordinator.set_schedule(interval_minutes=17, sync_on_backup=False)
        self.assertEqual((cfg.interval_minutes, cfg.sync_on_backup), (17, False))
        reloaded = AutoMirrorCoordinator(self.db, self.profiles).load_config()
        self.assertEqual(reloaded, cfg)
        self.assertTrue(self.coordinator.remove_target(target.id))
        self.assertEqual(AutoMirrorCoordinator(self.db, self.profiles).load_config().targets, ())
        self.coordinator.add_target(str(dst))
        for path in ("", str(dst), str(self.source), str(self.source / "inside")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.coordinator.add_target(path)

    def test_sync_target_hardlink_samefile_and_oserror_fallback(self):
        src = self.source / "file"; src.write_bytes(b"payload")
        dst = self.root / "mounted"; dst.mkdir()
        target = MirrorTarget("x", str(dst), use_hardlinks=True)
        first = sync_target(self.source, target)
        self.assertEqual((first.hardlinked, first.copied), (1, 0))
        self.assertTrue(__import__("os").path.samefile(src, dst / "file"))
        self.assertEqual(sync_target(self.source, target).skipped, 1)
        fallback = self.root / "fallback"; fallback.mkdir()
        with patch("os.link", side_effect=OSError(errno.EXDEV, "cross-device")):
            outcome = sync_target(self.source, MirrorTarget("y", str(fallback), use_hardlinks=True))
        self.assertEqual((outcome.copied, outcome.hardlinked), (1, 0))
        self.assertEqual((fallback / "file").read_bytes(), b"payload")
        self.assertEqual(list(fallback.rglob("*.paron.tmp")), [])

    def test_sync_target_unavailable_mount_does_not_create_dir(self):
        dst = self.root / "unmounted_usb" / "Paron"
        outcome = sync_target(self.source, MirrorTarget("x", str(dst)))
        self.assertEqual(outcome.status, "unavailable")
        self.assertFalse(dst.exists())

    def test_sync_target_delete_removed_and_protection(self):
        (self.source / "nested").mkdir(); (self.source / "nested" / "f").write_text("x")
        dst = self.root / "target"; dst.mkdir()
        self.assertEqual(sync_target(self.source, MirrorTarget("a", str(dst))).status, "ok")
        (self.source / "nested" / "f").unlink(); (self.source / "nested").rmdir()
        sync_target(self.source, MirrorTarget("a", str(dst), delete_removed=False))
        self.assertTrue((dst / "nested" / "f").exists())
        outcome = sync_target(self.source, MirrorTarget("a", str(dst), delete_removed=True))
        self.assertEqual(outcome.deleted, 1)
        self.assertFalse((dst / "nested").exists())
        self.assertTrue(dst.exists())

    def test_coordinator_notify_backup_and_scheduler_lifecycle(self):
        dst = self.root / "target"; dst.mkdir()
        target = self.coordinator.add_target(str(dst))
        self.coordinator.set_schedule(sync_on_backup=False)
        self.coordinator.notify_backup_completed()
        self.assertIsNone(self.coordinator.load_config().targets[0].last_sync_at)
        (self.source / "f").write_text("data")
        self.coordinator.set_schedule(sync_on_backup=True)
        self.coordinator.notify_backup_completed()
        deadline = time.time() + 3
        while self.coordinator.is_running() and time.time() < deadline:
            time.sleep(0.01)
        saved = self.coordinator.load_config().targets[0]
        self.assertEqual(saved.last_status, "ok")
        self.assertTrue(saved.last_sync_at)
        self.coordinator.start_scheduler(); self.coordinator.start_scheduler(); self.coordinator.stop()
        self.assertFalse(self.coordinator.is_running())


if __name__ == "__main__":
    unittest.main()
