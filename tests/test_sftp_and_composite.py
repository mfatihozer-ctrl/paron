import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from paron.core.backup_service import BackupService
from paron.core.db import Database
from paron.core.ledger import BackupLedger
from paron.core.models import DetectedDevice, DeviceIdentity, DeviceRecord, ProfileSettings
from paron.core.profiles import ProfileService
from paron.engines.composite_detector import CompositeDeviceDetector
from paron.engines.sftp_transfer import SftpTransferEngine
from paron.engines.transfer_factory import create_transfer_engine


class SftpTests(unittest.TestCase):
    def test_roots_scan_copy_remove_and_traversal(self):
        for rootname in ("primary", "storage/emulated/0"):
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                outside = tmp_path / "outside_secret.txt"
                outside.write_text("secret", encoding="utf-8")

                mount = tmp_path / "mount"
                root = mount / rootname
                dcim = root / "DCIM"
                dcim.mkdir(parents=True)
                f = dcim / "a.jpg"
                f.write_bytes(b"photo")
                escape_link = dcim / "escape.txt"
                escape_link.symlink_to(outside)

                eng = SftpTransferEngine("id", mount_point_override=mount)
                self.assertEqual([x.remote_path for x in eng.list_files(["DCIM"])], ["DCIM/a.jpg"])

                dest = tmp_path / "copy.jpg"
                eng.pull_file("DCIM/a.jpg", dest)
                self.assertEqual(dest.read_bytes(), b"photo")

                for unsafe in ("../secret", "DCIM\\secret", "DCIM/escape.txt"):
                    with self.assertRaises(ValueError):
                        eng.pull_file(unsafe, dest)
                    with self.assertRaises(ValueError):
                        eng.remove_file(unsafe)

                eng.remove_file("DCIM/a.jpg")
                self.assertFalse(f.exists())

    def test_composite_scan_debounce_and_factory(self):
        usb, wifi = Mock(), Mock()
        usb_dev = DetectedDevice(
            (DeviceIdentity("adb_serial", "SER123"), DeviceIdentity("kdeconnect_id", "kde1")),
            "Phone USB",
            channels=frozenset({"usb"}),
        )
        wifi_same = DetectedDevice(
            (DeviceIdentity("kdeconnect_id", "kde1"),),
            "Phone WiFi",
            channels=frozenset({"wifi"}),
        )
        wifi_other = DetectedDevice(
            (DeviceIdentity("kdeconnect_id", "kde2"),),
            "Tablet WiFi",
            channels=frozenset({"wifi"}),
        )
        usb.scan_once.return_value = [usb_dev]
        wifi.scan_as_detected.return_value = [wifi_same, wifi_other]

        det = CompositeDeviceDetector(usb, wifi, debounce_seconds=0.03)
        merged = det.scan_once()
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0].channels, frozenset({"usb", "wifi"}))
        self.assertEqual(merged[1].channels, frozenset({"wifi"}))

        events = []
        done = threading.Event()

        def on_change(devs):
            events.append(devs)
            done.set()

        det.start(on_change)
        usb_cb = usb.start.call_args.args[0]
        wifi_cb = wifi.start_monitoring.call_args.args[0]
        usb_cb([usb_dev])
        wifi_cb()
        self.assertTrue(done.wait(timeout=1.0))
        self.assertEqual(len(events), 1)

        # Schedule a debounce timer and immediately stop() to verify clean cancellation
        wifi.scan_as_detected.return_value = [wifi_other]
        wifi_cb()
        det.stop()
        time.sleep(0.06)
        self.assertEqual(len(events), 1)
        usb.stop.assert_called()
        wifi.stop_monitoring.assert_called()

        dev = DetectedDevice((DeviceIdentity("kdeconnect_id", "phone"),), "Phone")
        self.assertIsInstance(create_transfer_engine(dev, "wifi", wifi), SftpTransferEngine)
        self.assertIsInstance(create_transfer_engine(dev, "auto", wifi), SftpTransferEngine)
        self.assertIsNone(create_transfer_engine(dev, "auto", None))

    def test_backup_incremental_verified_offload(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "mount" / "primary" / "DCIM"
            base.mkdir(parents=True)
            file = base / "IMG_20200101_120000.jpg"
            file.write_bytes(b"original")
            db = Database(Path(tmp) / "db.sqlite")
            profiles = ProfileService(db)
            with db.transaction() as conn:
                conn.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d','Phone','now')")
            profiles.update_default_profile(
                ProfileSettings(
                    backup_root=str(Path(tmp) / "archive"),
                    source_folders=["DCIM"],
                    excluded_folders=[],
                    offload_after_backup=True,
                    offload_keep_recent_days=1,
                )
            )
            ledger = BackupLedger(db)
            svc = BackupService(db, profiles, ledger)
            dev = DeviceRecord(id="d", display_name="Phone")
            engine = SftpTransferEngine("id", mount_point_override=Path(tmp) / "mount")
            now = datetime(2025, 1, 1, tzinfo=timezone.utc)
            first = svc.run_backup(dev, engine, now=now)
            self.assertEqual(first.copied_count, 1)
            self.assertEqual(first.offloaded_count, 1)
            self.assertFalse(file.exists())
            again = svc.run_backup(dev, engine, now=now)
            self.assertEqual(again.copied_count, 0)
            db.close()


if __name__ == "__main__":
    unittest.main()
