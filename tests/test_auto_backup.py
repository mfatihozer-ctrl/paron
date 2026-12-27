import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from paron.core.auto_backup import AutoBackupCoordinator
from paron.core.backup_service import BackupService
from paron.core.db import Database
from paron.core.ledger import BackupLedger, BackupRunRecord
from paron.core.models import DeviceRecord, DeviceSnapshot, DetectedDevice, DeviceIdentity, ProfileSettings
from paron.engines.base import RemoteFileEntry


class AutoBackupTests(unittest.TestCase):
    def setUp(self):
        self.device = DeviceRecord("dev", "Phone")
        self.detected = DetectedDevice((DeviceIdentity("adb_serial", "serial"),), "Phone", adb_authorized=True)
        self.conn = SimpleNamespace(device=self.device, detected=self.detected)
        self.snapshot = DeviceSnapshot(trusted_connected=[self.conn])
        self.profile = SimpleNamespace(get_effective_profile=lambda _id: SimpleNamespace(settings=ProfileSettings(auto_backup_on_connect=True)))
        self.ledger = Mock()
        self.ledger.list_runs.return_value = []
        self.service = Mock()
        self.service._ledger = self.ledger
        self.service.run_backup.side_effect = lambda *a, **k: SimpleNamespace(status="completed")

    def coordinator(self, **kwargs):
        return AutoBackupCoordinator(self.profile, self.service, ledger=self.ledger, **kwargs)

    def test_disabled_and_completed_today_survive_new_coordinator(self):
        self.profile.get_effective_profile = lambda _id: SimpleNamespace(settings=ProfileSettings(auto_backup_on_connect=False))
        self.assertEqual(self.coordinator().on_snapshot(self.snapshot), [])
        self.profile.get_effective_profile = lambda _id: SimpleNamespace(settings=ProfileSettings(auto_backup_on_connect=True))
        now = datetime.now().astimezone().isoformat()
        self.ledger.list_runs.return_value = [BackupRunRecord("r", "dev", now, now, "completed", False, summary_json='{"trigger":"auto"}')]
        self.assertEqual(self.coordinator().on_snapshot(self.snapshot), [])

    def test_old_failed_manual_and_dry_run_records_do_not_suppress(self):
        today = datetime.now().astimezone().isoformat()
        yesterday = (datetime.now().astimezone() - timedelta(days=1)).isoformat()
        self.ledger.list_runs.return_value = [
            BackupRunRecord("old", "dev", yesterday, yesterday, "completed", summary_json='{"trigger":"auto"}'),
            BackupRunRecord("failed", "dev", today, today, "failed", summary_json='{"trigger":"auto"}'),
            BackupRunRecord("manual", "dev", today, today, "completed", summary_json='{"trigger":"manual"}'),
            BackupRunRecord("dry", "dev", today, today, "completed", True, summary_json='{"trigger":"auto"}'),
        ]
        self.assertEqual(self.coordinator().on_snapshot(self.snapshot), ["dev"])

    def test_busy_and_cooldown_do_not_consume_connection(self):
        busy = [True]
        c = self.coordinator(is_device_busy=lambda _id: busy[0], cooldown_seconds=0.05)
        self.assertEqual(c.on_snapshot(self.snapshot), [])
        busy[0] = False
        self.assertEqual(c.on_snapshot(self.snapshot), ["dev"])

    def test_cancel_all_wait_joins_worker(self):
        started, release = threading.Event(), threading.Event()
        self.service.run_backup.side_effect = lambda *a, **k: (started.set(), release.wait(1), SimpleNamespace(status="cancelled"))[-1]
        c = self.coordinator()
        c.on_snapshot(self.snapshot)
        self.assertTrue(started.wait(1))
        release.set()
        c.cancel_all(wait=True, timeout=2.0)
        self.assertFalse(c.is_running("dev"))
        self.assertFalse(any(t.is_alive() for t in c._threads.values()))

    def test_auto_trigger_persists_is_auto_run_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite")
            with db.transaction() as conn:
                conn.execute("INSERT INTO devices(id,display_name,created_at) VALUES('dev','Phone','n')")
            ledger = BackupLedger(db)
            profiles = SimpleNamespace(
                get_effective_profile=lambda _id: SimpleNamespace(
                    settings=ProfileSettings(auto_backup_on_connect=True, backup_root=str(Path(tmp) / "archive"))
                )
            )
            service = BackupService(db, profiles, ledger)
            fake_engine = SimpleNamespace(name="adb", list_files=lambda _dirs: [], pull_file=lambda *a: None, remove_file=lambda *a: True)
            done = threading.Event()
            c = AutoBackupCoordinator(
                profiles,
                service,
                ledger=ledger,
                on_event=lambda event, *_a: done.set() if event == "finished" else None,
            )
            with patch("paron.core.auto_backup.create_transfer_engine", return_value=fake_engine):
                self.assertEqual(c.on_snapshot(self.snapshot), ["dev"])
                self.assertTrue(done.wait(2.0))
                c.cancel_all(wait=True, timeout=2.0)
            runs = ledger.list_runs("dev")
            self.assertEqual(len(runs), 1)
            self.assertTrue(runs[0].is_auto)
            self.assertEqual(runs[0].status, "completed")
            db.close()

    def test_backup_service_device_lock_and_missing_local_archive_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive_root = Path(tmp) / "archive"
            db = Database(Path(tmp) / "db.sqlite")
            with db.transaction() as conn:
                conn.execute("INSERT INTO devices(id,display_name,created_at) VALUES('dev','Phone','n')")
            ledger = BackupLedger(db)
            profiles = SimpleNamespace(
                get_effective_profile=lambda _id: SimpleNamespace(
                    settings=ProfileSettings(
                        backup_root=str(archive_root),
                        source_folders=["DCIM/Camera"],
                        folder_template="{device}/{category}",
                    )
                )
            )
            service = BackupService(db, profiles, ledger)

            entered, release = threading.Event(), threading.Event()

            class BlockingEngine:
                name = "adb"

                def list_files(self, _folders):
                    entered.set()
                    release.wait(2.0)
                    return []

                def pull_file(self, _remote, _dest):
                    return None

                def remove_file(self, _remote):
                    return True

            first_result = []
            t = threading.Thread(target=lambda: first_result.append(service.run_backup(self.device, BlockingEngine())))
            t.start()
            self.assertTrue(entered.wait(2.0))
            self.assertTrue(service.is_device_running("dev"))
            rejected = service.run_backup(self.device, BlockingEngine())
            self.assertEqual(rejected.status, "failed")
            self.assertEqual(rejected.error_count, 1)
            release.set()
            t.join(timeout=2.0)
            self.assertFalse(service.is_device_running("dev"))
            self.assertEqual(first_result[0].status, "completed")

            payload = b"photo-bytes"

            class FileEngine:
                name = "adb"

                def list_files(self, _folders):
                    return [RemoteFileEntry("DCIM/Camera/IMG_20250412_120000.jpg", len(payload), 1744459200.0)]

                def pull_file(self, _remote, dest):
                    Path(dest).write_bytes(payload)

                def remove_file(self, _remote):
                    return True

            first = service.run_backup(self.device, FileEngine())
            self.assertEqual(first.copied_count, 1)
            entry = ledger.find_by_remote("dev", "DCIM/Camera/IMG_20250412_120000.jpg", len(payload))
            self.assertIsNotNone(entry)
            local_file = Path(entry.local_path)
            self.assertTrue(local_file.is_file())

            local_file.unlink()
            dry = service.run_backup(self.device, FileEngine(), dry_run=True)
            self.assertEqual(dry.copied_count, 1)
            self.assertEqual(dry.planned_actions, (("DCIM/Camera/IMG_20250412_120000.jpg", "copy"),))

            repaired = service.run_backup(self.device, FileEngine())
            self.assertEqual(repaired.copied_count, 1)
            self.assertEqual(repaired.skipped_count, 0)
            self.assertTrue(local_file.is_file())
            db.close()


if __name__ == "__main__":
    unittest.main()
