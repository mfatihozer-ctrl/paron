import unittest
from pathlib import Path
from unittest.mock import Mock

from paron.engines.kdeconnect_bridge import KdeConnectBridge, KdeDeviceState


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.bus = Mock()
        self.bridge = KdeConnectBridge(self.bus)

    def test_availability_owner_false_and_error(self):
        self.bus.call_sync.return_value = (True,)
        self.assertTrue(self.bridge.is_available())
        self.bus.call_sync.return_value = (False,)
        self.assertFalse(self.bridge.is_available())
        self.bus.call_sync.side_effect = RuntimeError("dbus down")
        self.assertFalse(self.bridge.is_available())

    def test_scan_devices_properties_and_method_fallback(self):
        def call(_name, path, iface, method, params, *_args):
            if method == "NameHasOwner":
                return (True,)
            if method == "devices":
                return (["phone_props", "phone_fallback"],)
            if path.endswith("/devices/phone_props") and method == "GetAll":
                return (
                    {
                        "name": "Pixel",
                        "type": "phone",
                        "isReachable": True,
                        "isPaired": True,
                        "loadedPlugins": ["kdeconnect_battery"],
                    },
                )
            if path.endswith("/devices/phone_props/battery") and method == "GetAll":
                return ({"charge": -1, "isCharging": True},)
            if path.endswith("/devices/phone_fallback"):
                if method in ("GetAll", "Get"):
                    raise RuntimeError("no properties")
                return {
                    "name": ("Galaxy",),
                    "type": ("tablet",),
                    "isReachable": (False,),
                    "isPaired": (True,),
                    "loadedPlugins": (["kdeconnect_battery"],),
                }[method]
            if path.endswith("/devices/phone_fallback/battery"):
                if method in ("GetAll", "Get"):
                    raise RuntimeError("no battery properties")
                return {"charge": (84,), "isCharging": (True,)}[method]
            return ()

        self.bus.call_sync.side_effect = call
        devices = self.bridge.scan_devices()
        self.assertEqual(len(devices), 2)
        self.assertEqual(self.bus.call_sync.call_args_list[1].args[3], "devices")
        self.assertEqual(self.bus.call_sync.call_args_list[1].args[4].unpack(), (False, False))

        first, second = devices
        self.assertEqual(first.device_id, "phone_props")
        self.assertIsNone(first.battery_level)
        self.assertTrue(first.is_charging)

        self.assertEqual(second.device_id, "phone_fallback")
        self.assertEqual(second.name, "Galaxy")
        self.assertEqual(second.device_type, "tablet")
        self.assertFalse(second.is_reachable)
        self.assertEqual(second.battery_level, 84)
        self.assertTrue(second.is_charging)

        detected = self.bridge.scan_as_detected()
        self.assertEqual(len(detected), 1)
        self.assertEqual(detected[0].channels, frozenset({"wifi"}))
        self.assertEqual(detected[0].identities[0].kind, "kdeconnect_id")
        self.assertEqual(detected[0].identities[0].value, "phone_props")

    def test_scan_as_detected_filters_non_mobile_device_types(self):
        items = (
            ("dev-phone", "phone"),
            ("dev-tablet", "tablet"),
            ("dev-empty", ""),
            ("dev-desktop", "desktop"),
            ("dev-laptop", " Laptop "),
            ("dev-tv", "TV"),
        )
        self.bridge.scan_devices = Mock(
            return_value=[KdeDeviceState(dev_id, dev_id, kind, True, False) for dev_id, kind in items]
        )
        detected = self.bridge.scan_as_detected()
        self.assertEqual([d.identities[0].value for d in detected], ["dev-phone", "dev-tablet", "dev-empty"])

    def test_actions_notifications_and_monitor_lifecycle(self):
        def call(_name, path, _iface, method, *_args):
            if method == "activeNotifications":
                return (["n1"],)
            if path.endswith("/notifications/n1") and method == "GetAll":
                return (
                    {
                        "appName": "Mesajlar",
                        "title": "Selam",
                        "text": "Merhaba",
                        "replyId": "r1",
                        "silent": False,
                    },
                )
            return (True,)

        self.bus.call_sync.side_effect = call
        for result in (
            self.bridge.ring_device("id1"),
            self.bridge.send_ping("id1", "ping"),
            self.bridge.share_text("id1", "merhaba"),
            self.bridge.send_clipboard("id1"),
            self.bridge.request_pairing("id1"),
            self.bridge.accept_pairing("id1"),
            self.bridge.unpair("id1"),
            self.bridge.share_url("id1", "https://example.test"),
            self.bridge.share_file("id1", Path("/tmp/test.txt")),
            self.bridge.dismiss_notification("id1", "n1"),
            self.bridge.reply_notification("id1", "r1", "ok"),
        ):
            self.assertTrue(result)

        notifications = self.bridge.list_notifications("id1")
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0].notification_id, "n1")
        self.assertEqual(notifications[0].app_name, "Mesajlar")
        self.assertEqual(notifications[0].reply_id, "r1")

        self.bus.signal_subscribe.side_effect = [10, 11, 12]
        triggered = []
        self.bridge.start_monitoring(lambda: triggered.append(True))
        self.assertEqual(self.bus.signal_subscribe.call_count, 3)
        callback = self.bus.signal_subscribe.call_args_list[0].args[6]
        callback(None, "sender", "/modules/kdeconnect", "org.kde.kdeconnect.daemon", "deviceAdded", None)
        self.assertEqual(triggered, [True])
        self.bridge.stop_monitoring()
        self.assertEqual([c.args[0] for c in self.bus.signal_unsubscribe.call_args_list], [10, 11, 12])

    def test_sftp_mount_and_error(self):
        calls = []

        def mount_flow(_name, path, iface, method, *_args):
            calls.append((path, iface, method))
            if method == "isMounted":
                return (False,)
            if method == "mountAndWait":
                return (True,)
            if method == "mountPoint":
                return ("/run/user/1000/kdeconnect/id1",)
            return ()

        self.bus.call_sync.side_effect = mount_flow
        self.assertEqual(
            self.bridge.ensure_sftp_mounted("id1"),
            Path("/run/user/1000/kdeconnect/id1"),
        )
        self.assertEqual(
            [m for _, _, m in calls],
            ["isMounted", "mountAndWait", "mountPoint"],
        )

        calls.clear()
        self.bus.call_sync.side_effect = lambda _n, _p, _i, method, *_a: {"isMounted": (False,), "mountPoint": ("/mnt/device",)}.get(method, ())
        self.assertIsNone(self.bridge.ensure_sftp_mounted("id1", auto_mount=False))
        self.assertEqual([m for _, _, m in calls], [])
        calls.clear()
        self.bus.call_sync.side_effect = lambda _n, _p, _i, method, *_a: {"isMounted": (True,), "mountPoint": ("/mnt/device",)}.get(method, ())
        self.assertEqual(self.bridge.ensure_sftp_mounted("id1", auto_mount=False), Path("/mnt/device"))

        self.bus.call_sync.side_effect = RuntimeError("sftp error")
        self.assertIsNone(self.bridge.ensure_sftp_mounted("id1"))

    def test_kdeconnect_extra_helpers(self):
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from subprocess import CompletedProcess
        from paron.engines import kdeconnect_extra as extra

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stat = SimpleNamespace(f_blocks=262144000, f_bavail=262144000, f_frsize=4096)
            with patch.object(extra.os, "statvfs", return_value=stat):
                self.assertIsNone(extra.read_sftp_storage_info(root))
            with patch.object(extra.os, "statvfs", return_value=SimpleNamespace(f_blocks=100, f_bavail=40, f_frsize=4096)):
                info = extra.read_sftp_storage_info(root)
                self.assertIsNotNone(info)
                self.assertGreater(info.used_bytes, 0)
            cache = root / "people" / "kdeconnect-id1"
            cache.mkdir(parents=True)
            (cache / "b.vcf").write_text("BEGIN:VCARD\nFN:Bee\nEND:VCARD\n", encoding="utf-8")
            (cache / "a.vcf").write_text("BEGIN:VCARD\nFN:A\nEND:VCARD\n", encoding="utf-8")
            output = root / "merged.vcf"
            self.assertTrue(extra.export_kde_contacts_vcf("id1", output, root / "people")[0])
            self.assertEqual(output.read_text().count("BEGIN:VCARD"), 2)

        self.assertFalse(extra.send_kde_sms("id1", "", "hello")[0])
        with patch.object(extra.subprocess, "run", return_value=CompletedProcess([], 0, "", "")):
            self.assertTrue(extra.send_kde_sms("id1", "123", "hello")[0])
        with patch.object(extra.subprocess, "run", return_value=CompletedProcess([], 1, "", "failed")):
            self.assertEqual(extra.send_kde_sms("id1", "123", "hello"), (False, "failed"))
        with patch.object(extra.shutil, "which", return_value="/bin/kdeconnectd"), patch.object(extra.os.path, "isfile", return_value=True), patch.object(extra.os, "access", return_value=True), patch.object(extra.subprocess, "Popen") as popen:
            self.assertTrue(extra.launch_kdeconnectd())
            popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
