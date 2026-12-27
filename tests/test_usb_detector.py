import subprocess
import unittest
from unittest.mock import patch
from paron.engines.usb_detector import parse_adb_devices_output, parse_gio_mount_output, merge_detected_devices, UsbDeviceDetector
from paron.core.models import DetectedDevice, DeviceIdentity

class UsbTests(unittest.TestCase):
    def test_adb_parse(self):
        rows=parse_adb_devices_output("* daemon started successfully\nList of devices attached\na device model:Pixel_8 device:husky\nb unauthorized model:Foo\nc offline model:Skip\n")
        self.assertEqual(len(rows),2); self.assertEqual(rows[0].model,"Pixel 8"); self.assertEqual(rows[0].suggested_name,"Pixel 8"); self.assertFalse(rows[1].adb_authorized)
    def test_gio_parse_and_deduplicate(self):
        rows=parse_gio_mount_output("Phone -> mtp://[usb:001,002]/\nPhone -> mtp://[usb:001,002]/\n")
        self.assertEqual(len(rows),1); self.assertEqual(rows[0].suggested_name,"Phone")
    def test_merge_sources(self):
        adb=DetectedDevice((DeviceIdentity("adb_serial","SER1234"),),"SER1234",channels=frozenset({"adb"}),adb_authorized=False)
        mtp=DetectedDevice((DeviceIdentity("mtp_uri","mtp://SER1234/"),),"Phone",channels=frozenset({"mtp"}))
        usb=DetectedDevice((DeviceIdentity("usb_serial","SER1234"),),"Phone",channels=frozenset({"usb"}))
        other=DetectedDevice((DeviceIdentity("adb_serial","other"),),"Other")
        merged=merge_detected_devices([[adb],[mtp,other],[usb]])
        self.assertEqual(len(merged),2); self.assertEqual(len(merged[0].identities),3); self.assertFalse(merged[0].adb_authorized)
    def test_scan_command_failures(self):
        detector=UsbDeviceDetector()
        for exc in (FileNotFoundError(),subprocess.TimeoutExpired("adb",1)):
            with patch("paron.engines.usb_detector.subprocess.run",side_effect=exc): self.assertEqual(detector.scan_once(),[])

