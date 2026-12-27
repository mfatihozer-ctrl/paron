import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from paron.engines.scrcpy_engine import (
    ScrcpyOptions, ScrcpySessionManager, build_scrcpy_command,
    detect_v4l2_devices, is_v4l2loopback_loaded,
)
from paron.engines.adb_tools import (
    AdbDeviceTools, InstalledApp, parse_content_rows, parse_df_output,
    parse_dumpsys_battery, parse_pm_packages,
)


class ScrcpyTests(unittest.TestCase):
    def test_build_commands(self):
        base = ScrcpyOptions(serial="S")
        self.assertEqual(build_scrcpy_command(base), ["scrcpy", "-s", "S", "--window-title", "Paron — Ekran Yansıtma"])
        self.assertIn("--turn-screen-off", build_scrcpy_command(ScrcpyOptions(serial="S", turn_screen_off=True)))
        opts = ScrcpyOptions(serial="S", max_size=1280, max_fps=60, audio_enabled=False, record_path=Path("x.mkv"))
        cmd = build_scrcpy_command(opts)
        for arg in ("--max-size=1280", "--max-fps=60", "--no-audio", "--record=x.mkv"):
            self.assertIn(arg, cmd)
        camera = build_scrcpy_command(ScrcpyOptions(serial="S", camera_mode=True, turn_screen_off=True, camera_facing="bad", v4l2_sink="/dev/video2"))
        self.assertIn("--no-window", camera)
        self.assertNotIn("--window-title", camera)
        self.assertIn("--video-source=camera", camera)
        self.assertIn("--camera-facing=back", camera)
        self.assertIn("--camera-size=1280x720", camera)
        self.assertIn("--v4l2-sink=/dev/video2", camera)
        self.assertIn("--no-video-playback", camera)
        self.assertNotIn("--turn-screen-off", camera)
        sink_only = build_scrcpy_command(ScrcpyOptions(serial="S", v4l2_sink="/dev/video3"))
        self.assertIn("--no-window", sink_only)
        self.assertNotIn("--window-title", sink_only)

    def test_v4l2_temp_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "video10").touch(); (root / "video2").touch(); (root / "notvideo").touch()
            self.assertEqual(detect_v4l2_devices(root), [str(root / "video10"), str(root / "video2")])
            module = root / "module"; self.assertFalse(is_v4l2loopback_loaded(module))
            module.touch(); self.assertTrue(is_v4l2loopback_loaded(module))

    @patch("paron.engines.scrcpy_engine.shutil.which", return_value=None)
    def test_unavailable(self, _which):
        ok, _ = ScrcpySessionManager().start_session(ScrcpyOptions(serial="S"))
        self.assertFalse(ok)

    @patch("paron.engines.scrcpy_engine.shutil.which", return_value="/usr/bin/scrcpy")
    @patch("paron.engines.scrcpy_engine.subprocess.Popen")
    def test_sessions(self, popen, _which):
        manager = ScrcpySessionManager()
        p1, p2 = MagicMock(), MagicMock()
        p1.poll.return_value = None; p2.poll.return_value = None
        popen.side_effect = [p1, p2]
        self.assertTrue(manager.start_session(ScrcpyOptions(serial="S"))[0])
        self.assertTrue(manager.is_running("S"))
        self.assertTrue(manager.start_session(ScrcpyOptions(serial="S"))[0])
        p1.terminate.assert_called_once()
        self.assertTrue(manager.stop_session("S"))
        manager.stop_all()

    @patch("paron.engines.scrcpy_engine.shutil.which", return_value="/usr/bin/scrcpy")
    @patch("paron.engines.scrcpy_engine.subprocess.Popen")
    def test_terminate_timeout_and_screenshot(self, popen, _which):
        manager = ScrcpySessionManager()
        proc = MagicMock(); proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("scrcpy", 2), None]
        popen.return_value = proc
        self.assertTrue(manager.start_session(ScrcpyOptions(serial="S"))[0])
        self.assertTrue(manager.stop_session("S"))
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "sub" / "shot.png"
            with patch("paron.engines.scrcpy_engine.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"\x89PNGdata", b"")):
                self.assertTrue(manager.capture_screenshot("S", dest)[0]); self.assertTrue(dest.read_bytes().startswith(b"\x89PNG"))
            with patch("paron.engines.scrcpy_engine.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"bad", b"")):
                self.assertFalse(manager.capture_screenshot("S", dest)[0])
            with patch("paron.engines.scrcpy_engine.subprocess.run", side_effect=FileNotFoundError):
                self.assertFalse(manager.capture_screenshot("S", dest)[0])


class AdbParsingTests(unittest.TestCase):
    def test_parsers(self):
        info = parse_df_output("Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/a 100 40 60 40% /data")
        self.assertEqual(info.mount_point, "/data"); self.assertEqual(info.total_bytes, 102400)
        wrapped = parse_df_output("Filesystem\n/dev/a\n100 40 60 40% /sdcard")
        self.assertEqual(wrapped.mount_point, "/sdcard")
        self.assertIsNone(parse_df_output("")); self.assertIsNone(parse_df_output("nonsense"))
        bat = parse_dumpsys_battery("level: 80\ntemperature: 253\nvoltage: 4000\nhealth: 2\nstatus: 5")
        self.assertEqual((bat.level, bat.temperature_c, bat.voltage_mv), (80, 25.3, 4000))
        self.assertEqual((bat.health, bat.status), ("İyi", "Dolu"))
        apps = parse_pm_packages("package:/a=b==x.apk=z.pkg\npackage:/b.apk=a.pkg")
        self.assertEqual([a.package_name for a in apps], ["a.pkg", "z.pkg"])
        self.assertEqual(apps[1].apk_path, "/a=b==x.apk")
        rows = parse_content_rows("Row: 0 address=1,2, date=3, body=hello, world\ncontinued\nRow: 1 body=next")
        self.assertEqual(rows[0]["address"], "1,2"); self.assertEqual(rows[0]["body"], "hello, world\ncontinued")
        self.assertEqual(parse_content_rows("No result found."), [])


class AdbToolsTests(unittest.TestCase):
    @patch("paron.engines.adb_tools.subprocess.run")
    def test_device_operations(self, run):
        tools = AdbDeviceTools()
        def df(cmd, **kwargs):
            if cmd[-1] == "/data": return subprocess.CompletedProcess(cmd, 1, "", "bad")
            return subprocess.CompletedProcess(cmd, 0, "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/a 10 4 6 40% /sdcard", "")
        run.side_effect = df
        self.assertEqual(tools.get_storage_info("S").mount_point, "/sdcard")
        run.return_value = subprocess.CompletedProcess([], 0, "level: 50\nhealth: 2", "")
        run.side_effect = None
        self.assertEqual(tools.get_battery_health("S").level, 50)
        run.return_value = subprocess.CompletedProcess([], 0, "package:/a.apk=z.pkg", "")
        self.assertEqual(tools.list_user_apps("S")[0].package_name, "z.pkg")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(tools.backup_apk("S", InstalledApp("../bad", "/a.apk"), Path(tmp))[0])
            apk = Path(tmp) / "app.apk"; apk.touch()
            txt = Path(tmp) / "app.txt"; txt.touch()
            self.assertFalse(tools.install_apk("S", Path(tmp) / "missing.apk")[0])
            self.assertFalse(tools.install_apk("S", txt)[0])
            run.return_value = subprocess.CompletedProcess([], 0, "", "Failure [bad]")
            self.assertFalse(tools.install_apk("S", apk)[0])
            rows = "Row: 0 display_name=Ayşe, Yılmaz, mimetype=vnd.android.cursor.item/phone_v2, data1=123"
            run.return_value = subprocess.CompletedProcess([], 0, rows, "")
            vcf = Path(tmp) / "contacts.vcf"
            self.assertTrue(tools.export_contacts_vcf("S", vcf)[0]); self.assertIn("VERSION:3.0", vcf.read_text())
            run.return_value = subprocess.CompletedProcess([], 0, "", "SecurityException")
            self.assertFalse(tools.export_contacts_vcf("S", vcf)[0])
            run.return_value = subprocess.CompletedProcess([], 0, "Row: 0 address=1, date=2, type=1, body=özel mesaj", "")
            sms = Path(tmp) / "sms.json"
            self.assertTrue(tools.export_sms_json("S", sms)[0]); self.assertEqual(json.loads(sms.read_text(encoding="utf-8"))[0]["body"], "özel mesaj")
            run.side_effect = subprocess.TimeoutExpired("adb", 1)
            self.assertFalse(tools.export_sms_json("S", sms)[0])


if __name__ == "__main__":
    unittest.main()
