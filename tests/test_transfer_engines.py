import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from paron.core.models import DetectedDevice, DeviceIdentity
from paron.engines.adb_transfer import AdbTransferEngine, parse_adb_file_listing
from paron.engines.mtp_transfer import MtpTransferEngine, parse_gio_list_output
from paron.engines.transfer_factory import create_transfer_engine


class TransferEngineTests(unittest.TestCase):
    def test_parse_adb_listing(self):
        raw = (
            "3\tbad\t/sdcard/DCIM/a file.jpg\r\n"
            "120\t1740000000\t/sdcard/DCIM/Camera/ok.jpg\r\n"
            "4\t1\t/sdcard/DCIM/../secret\r\n"
            "x\t2\t/sdcard/x\r\n"
        )
        rows = parse_adb_file_listing(raw, "/sdcard")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].remote_path, "DCIM/a file.jpg")
        self.assertIsNone(rows[0].mtime)
        self.assertEqual(rows[1].remote_path, "DCIM/Camera/ok.jpg")
        self.assertEqual(rows[1].size, 120)
        self.assertEqual(rows[1].mtime, 1740000000.0)

    @patch("paron.engines.adb_transfer.subprocess.run")
    def test_adb_available_and_commands(self, run):
        eng = AdbTransferEngine("serial-1")
        run.return_value = CompletedProcess([], 0, "device\n", "")
        self.assertTrue(eng.is_available())
        run.return_value = CompletedProcess([], 0, "unauthorized\n", "")
        self.assertFalse(eng.is_available())
        run.side_effect = FileNotFoundError("no adb")
        self.assertFalse(eng.is_available())
        run.side_effect = subprocess.TimeoutExpired(["adb"], 10)
        self.assertFalse(eng.is_available())
        run.side_effect = None

        run.return_value = CompletedProcess([], 0, "42\t1700000000\t/sdcard/DCIM/pic 1.jpg\n", "")
        listed = eng.list_files(["DCIM"])
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].remote_path, "DCIM/pic 1.jpg")
        self.assertEqual(run.call_args.args[0][:4], ["adb", "-s", "serial-1", "shell"])

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "sub" / "pic 1.jpg"
            run.return_value = CompletedProcess([], 0, "", "")
            eng.pull_file("DCIM/pic 1.jpg", dest)
            self.assertEqual(run.call_args.args[0], ["adb", "-s", "serial-1", "pull", "/sdcard/DCIM/pic 1.jpg", str(dest)])

        target = "DCIM/my 'photo' 1.jpg"
        run.return_value = CompletedProcess([], 0, "", "")
        eng.remove_file(target)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:4], ["adb", "-s", "serial-1", "shell"])
        self.assertEqual(cmd[4], f"rm -f {shlex.quote('/sdcard/' + target)}")

    def test_parse_gio_list_output(self):
        stdout = (
            "DCIM\t0\t(directory)\tstandard::type=directory\n"
            "photo 1.jpg\t1024\t(regular)\tstandard::size=1024\ttime::modified=1740000000\n"
            "link.jpg\t0\t(symlink)\n"
        )
        parsed = parse_gio_list_output(stdout, "DCIM")
        self.assertEqual(
            parsed,
            [
                ("DCIM/DCIM", "directory", 0, None),
                ("DCIM/photo 1.jpg", "regular", 1024, 1740000000.0),
                ("DCIM/link.jpg", "symlink", 0, None),
            ],
        )

    @patch("paron.engines.mtp_transfer.subprocess.run")
    def test_mtp_turkish_english_roots_recursive_scan_pull_and_remove(self, run):
        base_uri = "mtp://Phone_01"

        def fake_gio(cmd, **_kwargs):
            action = cmd[1]
            if action == "list":
                uri = cmd[-1]
                if uri == base_uri:
                    return CompletedProcess(cmd, 0, "SD Card\t0\t(directory)\nDahili paylaşılan depolama\t0\t(directory)\n", "")
                if uri.endswith("/Dahili%20payla%C5%9F%C4%B1lan%20depolama/DCIM"):
                    return CompletedProcess(cmd, 0, "Camera\t0\t(directory)\ntop.jpg\t10\t(regular)\ttime::modified=1700000000\n", "")
                if uri.endswith("/Camera"):
                    return CompletedProcess(cmd, 0, "sub.jpg\t20\t(regular)\ttime::modified=1700000100\n", "")
                return CompletedProcess(cmd, 1, "", "not found")
            if action == "copy":
                Path(cmd[-1]).write_bytes(b"mtp-data")
                return CompletedProcess(cmd, 0, "", "")
            if action == "remove":
                return CompletedProcess(cmd, 0, "", "")
            return CompletedProcess(cmd, 1, "", "unsupported")

        run.side_effect = fake_gio
        eng = MtpTransferEngine(base_uri)
        files = eng.list_files(["DCIM"])
        self.assertEqual([f.remote_path for f in files], ["DCIM/top.jpg", "DCIM/Camera/sub.jpg"])
        self.assertEqual(eng._storage_roots[0], "Dahili paylaşılan depolama")

        # Also check English root ordering
        eng_en = MtpTransferEngine(base_uri)
        run.side_effect = lambda cmd, **_kw: CompletedProcess(cmd, 0, "SD\t0\t(directory)\nInternal shared storage\t0\t(directory)\n", "")
        self.assertEqual(eng_en._discover_storage_roots()[0], "Internal shared storage")

        run.side_effect = fake_gio
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out.jpg"
            eng.pull_file("DCIM/Camera/sub.jpg", dest)
            self.assertEqual(dest.read_bytes(), b"mtp-data")
        eng.remove_file("DCIM/Camera/sub.jpg")
        self.assertNotIn("DCIM/Camera/sub.jpg", eng._uri_cache)

    def test_factory_transport_choices(self):
        unauth = DetectedDevice(
            (DeviceIdentity("adb_serial", "s"), DeviceIdentity("mtp_uri", "mtp://x")),
            "phone",
            adb_authorized=False,
        )
        self.assertIsNone(create_transfer_engine(unauth, "adb"))
        self.assertEqual(create_transfer_engine(unauth, "auto").name, "mtp")
        self.assertEqual(create_transfer_engine(unauth, "mtp").name, "mtp")
        self.assertIsNone(create_transfer_engine(unauth, "wifi"))

        auth = DetectedDevice(
            (DeviceIdentity("adb_serial", "s"), DeviceIdentity("mtp_uri", "mtp://x")),
            "phone",
            adb_authorized=True,
        )
        self.assertEqual(create_transfer_engine(auth, "adb").name, "adb")
        self.assertEqual(create_transfer_engine(auth, "auto").name, "adb")
        self.assertEqual(create_transfer_engine(auth, "mtp").name, "mtp")

    def test_factory_auto_priority_and_adb_wifi_fallback(self):
        from paron.core.models import DetectedDevice, DeviceIdentity
        from paron.engines.transfer_factory import create_transfer_engine

        bridge = object()
        both_usb = DetectedDevice((DeviceIdentity("adb_serial", "usb"), DeviceIdentity("mtp_uri", "mtp://phone"), DeviceIdentity("adb_serial", "192.168.1.8:5555"), DeviceIdentity("kdeconnect_id", "kde")), "phone", adb_authorized=True)
        self.assertEqual(create_transfer_engine(both_usb, bridge=bridge).name, "adb")
        mtp_and_wifi_adb = DetectedDevice((DeviceIdentity("mtp_uri", "mtp://phone"), DeviceIdentity("adb_serial", "192.168.1.8:5555"), DeviceIdentity("kdeconnect_id", "kde")), "phone", adb_authorized=True)
        self.assertEqual(create_transfer_engine(mtp_and_wifi_adb, bridge=bridge).name, "mtp")
        wifi_adb_and_sftp = DetectedDevice((DeviceIdentity("adb_serial", "192.168.1.8:5555"), DeviceIdentity("kdeconnect_id", "kde")), "phone", adb_authorized=True)
        self.assertEqual(create_transfer_engine(wifi_adb_and_sftp, bridge=bridge).name, "adb")
        self.assertEqual(create_transfer_engine(wifi_adb_and_sftp, "adb").serial, "192.168.1.8:5555")
        sftp_only = DetectedDevice((DeviceIdentity("kdeconnect_id", "kde"),), "phone")
        self.assertEqual(create_transfer_engine(sftp_only, bridge=bridge).name, "wifi")
