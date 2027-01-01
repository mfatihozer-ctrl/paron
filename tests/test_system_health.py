import unittest

from paron.core.system_health import (
    COMPONENT_KEYS,
    build_combined_install_command,
    check_all_components,
    check_component,
)


class CheckComponentTests(unittest.TestCase):
    def test_command_components_installed_and_missing(self):
        cases = {
            "adb": ("adb", False, ("adb",)),
            "scrcpy": ("scrcpy", True, ("scrcpy",)),
            "kdeconnect": ("kdeconnect-cli", False, ("kdeconnect",)),
            "gio": ("gio", True, ("libglib2.0-bin", "gvfs-backends")),
        }
        for key, (binary, optional, packages) in cases.items():
            with self.subTest(key=key, installed=True):
                result = check_component(key, which_fn=lambda name, binary=binary: "/usr/bin/" + name if name == binary else None)
                self.assertTrue(result.available)
                self.assertEqual(result.optional, optional)
                self.assertEqual(result.packages, packages)
            with self.subTest(key=key, installed=False):
                result = check_component(key, which_fn=lambda _name: None)
                self.assertFalse(result.available)
                self.assertEqual(result.optional, optional)
                self.assertEqual(result.packages, packages)
                self.assertIn("apt install", result.install_cmd)

    def test_v4l2loopback_states(self):
        ready = check_component("v4l2loopback", v4l2_loaded_fn=lambda: True, v4l2_devices_fn=lambda: ["/dev/video10"], modinfo_fn=lambda _: True)
        self.assertTrue(ready.available)
        self.assertTrue(ready.optional)
        self.assertEqual(ready.packages, ())

        installed = check_component("v4l2loopback", v4l2_loaded_fn=lambda: False, v4l2_devices_fn=lambda: [], modinfo_fn=lambda _: True)
        self.assertFalse(installed.available)
        self.assertIn("sudo modprobe v4l2loopback", installed.install_cmd)
        self.assertNotIn("apt install", installed.install_cmd)
        self.assertEqual(installed.packages, ())

        missing = check_component("v4l2loopback", v4l2_loaded_fn=lambda: False, v4l2_devices_fn=lambda: [], modinfo_fn=lambda _: False)
        self.assertFalse(missing.available)
        self.assertEqual(missing.packages, ("v4l2loopback-dkms",))
        self.assertIn("v4l2loopback-dkms", missing.install_cmd)
        self.assertIn("modprobe", missing.install_cmd)

    def test_gstreamer_states(self):
        ready = check_component("gstreamer", gst_check_fn=lambda: (True, ()))
        self.assertTrue(ready.available)
        self.assertEqual(ready.packages, ())
        missing = check_component("gstreamer", gst_check_fn=lambda: (False, ("gtksink", "h264_decoder")))
        self.assertFalse(missing.available)
        self.assertIn("gstreamer1.0-gtk3", missing.packages)
        self.assertIn("gstreamer1.0-libav", missing.packages)
        unavailable = check_component("gstreamer", gst_check_fn=lambda: (False, ("gi_gst",)))
        self.assertFalse(unavailable.available)
        self.assertTrue(unavailable.packages)

    def test_unknown_component_raises_value_error(self):
        with self.assertRaises(ValueError):
            check_component("unknown")


class CombinedChecksTests(unittest.TestCase):
    def test_all_components_order(self):
        checks = check_all_components(which_fn=lambda _: None, v4l2_loaded_fn=lambda: False, v4l2_devices_fn=lambda: [], modinfo_fn=lambda _: False, gst_check_fn=lambda: (False, ("gi_gst",)))
        self.assertEqual([item.key for item in checks], list(COMPONENT_KEYS))
        self.assertEqual(list(COMPONENT_KEYS), ["adb", "scrcpy", "gstreamer", "v4l2loopback", "kdeconnect", "gio"])

    def test_combined_install_commands(self):
        checks = check_all_components(which_fn=lambda _: None, v4l2_loaded_fn=lambda: False, v4l2_devices_fn=lambda: [], modinfo_fn=lambda _: False, gst_check_fn=lambda: (False, ("gi_gst",)))
        required = build_combined_install_command(checks)
        self.assertIn("adb", required)
        self.assertNotIn("scrcpy", required)
        self.assertNotIn("v4l2loopback-dkms", required)
        self.assertNotIn("gvfs-backends", required)
        self.assertEqual(required.count("sudo apt update"), 1)

        all_packages = build_combined_install_command(checks, include_optional=True)
        self.assertIn("scrcpy", all_packages)
        self.assertIn("v4l2loopback-dkms", all_packages)
        self.assertIn("gvfs-backends", all_packages)
        self.assertEqual(all_packages.count("sudo apt update"), 1)
        self.assertEqual(all_packages.count("adb"), 1)

        ready = check_all_components(which_fn=lambda _: "/bin/tool", v4l2_loaded_fn=lambda: True, v4l2_devices_fn=lambda: ["/dev/video10"], modinfo_fn=lambda _: True, gst_check_fn=lambda: (True, ()))
        self.assertEqual(build_combined_install_command(ready, include_optional=True), "")


if __name__ == "__main__":
    unittest.main()
