import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from paron.engines.hybrid_bridge import HybridKdeConnectBridge


class HybridBridgeTests(unittest.TestCase):
    def _make_bridge(self, *, dbus_available: bool, native_available: bool = True):
        dbus = Mock()
        dbus.name = "kdeconnectd"
        dbus.is_available.return_value = dbus_available
        native = Mock()
        native.name = "paron-native"
        native.is_available.return_value = native_available
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bridge = HybridKdeConnectBridge(Path(tmp.name), dbus_bridge=dbus, native_engine=native)
        return bridge, dbus, native

    def test_prefers_dbus_without_starting_native(self):
        bridge, dbus, native = self._make_bridge(dbus_available=True)
        cb = lambda: None
        bridge.start_monitoring(cb)

        self.assertEqual(bridge.active_mode, "dbus")
        self.assertEqual(bridge.active_backend_name, "kdeconnectd (D-Bus)")
        self.assertEqual(bridge.name, "kdeconnectd")
        self.assertTrue(bridge.is_available())
        dbus.start_monitoring.assert_called_once_with(cb)
        native.start_monitoring.assert_not_called()

        dbus.ring_device.return_value = True
        self.assertTrue(bridge.ring_device("dev-1"))
        dbus.ring_device.assert_called_once_with("dev-1")
        native.ring_device.assert_not_called()

        bridge.stop_monitoring()
        dbus.stop_monitoring.assert_called_once()
        native.start_monitoring.assert_not_called()
        native.stop_monitoring.assert_called()

    def test_has_incoming_pair_request_delegates(self):
        for dbus_available, backend_name in ((True, "dbus"), (False, "native")):
            bridge, dbus, native = self._make_bridge(dbus_available=dbus_available)
            backend = dbus if backend_name == "dbus" else native
            backend.has_incoming_pair_request.return_value = True
            self.assertTrue(bridge.has_incoming_pair_request("kde-id"))
            backend.has_incoming_pair_request.assert_called_once_with("kde-id")

    def test_native_fallback_delegates_all_calls(self):
        bridge, dbus, native = self._make_bridge(dbus_available=False)
        cb = lambda: None
        bridge.start_monitoring(cb)

        self.assertEqual(bridge.active_mode, "native")
        self.assertEqual(bridge.active_backend_name, "Paron Gömülü Motor (LAN)")
        self.assertEqual(bridge.name, "paron-native")
        self.assertTrue(bridge.is_available())
        native.start_monitoring.assert_called_once_with(cb)
        dbus.start_monitoring.assert_not_called()

        native.scan_devices.return_value = ["dev"]
        native.scan_as_detected.return_value = ["det"]
        native.list_paired_devices.return_value = ["paired"]
        native.get_device_state.return_value = "state"
        native.force_refresh.return_value = True
        native.get_custom_device_ips.return_value = ["10.0.0.5"]
        native.add_custom_device_ip.return_value = True
        native.request_pairing.return_value = True
        native.accept_pairing.return_value = True
        native.unpair.return_value = True
        native.ring_device.return_value = True
        native.send_ping.return_value = True
        native.share_url.return_value = True
        native.share_file.return_value = True
        native.share_text.return_value = True
        native.send_clipboard.return_value = True
        native.list_notifications.return_value = ["notif"]
        native.dismiss_notification.return_value = True
        native.reply_notification.return_value = True
        native.ensure_sftp_mounted.return_value = None

        self.assertEqual(bridge.scan_devices(), ["dev"])
        self.assertEqual(bridge.scan_as_detected(), ["det"])
        self.assertEqual(bridge.list_paired_devices(), ["paired"])
        self.assertEqual(bridge.get_device_state("id-1"), "state")
        self.assertTrue(bridge.force_refresh())
        self.assertEqual(bridge.get_custom_device_ips(), ["10.0.0.5"])
        self.assertTrue(bridge.add_custom_device_ip("10.0.0.5"))
        self.assertTrue(bridge.request_pairing("id-1"))
        self.assertTrue(bridge.accept_pairing("id-1"))
        self.assertTrue(bridge.unpair("id-1"))
        self.assertTrue(bridge.ring_device("id-1"))
        self.assertTrue(bridge.send_ping("id-1", "hi"))
        self.assertTrue(bridge.share_url("id-1", "https://example.test"))
        self.assertTrue(bridge.share_file("id-1", Path("dosya.txt")))
        self.assertTrue(bridge.share_text("id-1", "merhaba"))
        self.assertTrue(bridge.send_clipboard("id-1"))
        self.assertEqual(bridge.list_notifications("id-1"), ["notif"])
        self.assertTrue(bridge.dismiss_notification("id-1", "n-1"))
        self.assertTrue(bridge.reply_notification("id-1", "r-1", "yanıt"))
        self.assertIsNone(bridge.ensure_sftp_mounted("id-1"))

        native.scan_devices.assert_called_once()
        native.ring_device.assert_called_once_with("id-1")
        native.share_file.assert_called_once_with("id-1", Path("dosya.txt"))
        native.add_custom_device_ip.assert_called_once_with("10.0.0.5")
        native.reply_notification.assert_called_once_with("id-1", "r-1", "yanıt")
        native.dismiss_notification.assert_called_once_with("id-1", "n-1")

        bridge.stop_monitoring()
        native.stop_monitoring.assert_called_once()

    def test_runtime_switching_between_dbus_and_native_and_stop_cleanup(self):
        bridge, dbus, native = self._make_bridge(dbus_available=True, native_available=False)
        cb = lambda: None
        bridge.start_monitoring(cb)
        self.assertEqual(bridge.active_mode, "dbus")
        native.start_monitoring.assert_not_called()

        # D-Bus drops at runtime -> stop dbus, start native
        def _start_native(_cb):
            native.is_available.return_value = True

        native.start_monitoring.side_effect = _start_native
        dbus.is_available.return_value = False
        self.assertEqual(bridge.active_mode, "native")
        self.assertEqual(bridge.active_backend_name, "Paron Gömülü Motor (LAN)")
        dbus.stop_monitoring.assert_called_once()
        native.start_monitoring.assert_called_once_with(cb)

        # D-Bus comes back at runtime -> stop native, restart dbus
        native.stop_monitoring.reset_mock()
        dbus.is_available.return_value = True
        self.assertEqual(bridge.active_mode, "dbus")
        self.assertEqual(bridge.active_backend_name, "kdeconnectd (D-Bus)")
        native.stop_monitoring.assert_called_once()
        self.assertEqual(dbus.start_monitoring.call_count, 2)

        # Clean stop
        dbus.is_available.return_value = False
        native.is_available.return_value = False
        bridge.stop_monitoring()
        self.assertFalse(bridge._monitoring)
        self.assertEqual(bridge.active_mode, "none")
        self.assertEqual(bridge.active_backend_name, "Devre Dışı")
        self.assertFalse(bridge.is_available())


if __name__ == "__main__":
    unittest.main()
