import tempfile
import unittest
from pathlib import Path

from paron.core.db import Database
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry
from paron.core.models import DetectedDevice, DeviceIdentity, ProfileSettings


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name)/"db.sqlite")
        self.service = ProfileService(self.db, Path(self.tmp.name)/"backup")
        self.registry = DeviceRegistry(self.db)
        self.a = self.registry.pair_device(DetectedDevice((DeviceIdentity("adb_serial", "A"),), "A"))
        self.b = self.registry.pair_device(DetectedDevice((DeviceIdentity("adb_serial", "B"),), "B"))
    def tearDown(self): self.db.close(); self.tmp.cleanup()

    def test_preferences_validation_and_defaults(self):
        self.assertEqual(self.service.get_app_preferences().language, "tr")
        prefs = self.service.update_app_preferences(language="en", start_minimized=True)
        self.assertEqual((prefs.language, prefs.start_minimized), ("en", True))
        for changes in ({"language":"fr"}, {"start_minimized":1}, {"bad":True}):
            with self.assertRaises(ValueError): self.service.update_app_preferences(changes)
        defaults = ProfileSettings()
        self.assertFalse(defaults.auto_backup_on_connect)
        self.assertFalse(defaults.offload_after_backup)
        self.assertEqual(defaults.offload_keep_recent_days, 30)

    def test_inheritance_isolation_and_resets(self):
        self.service.set_device_override(self.a.id, "folder_template", "A/{year}")
        self.service.update_default_profile(folder_template="global/{month}", preferred_transport="mtp")
        a = self.service.get_effective_profile(self.a.id)
        b = self.service.get_effective_profile(self.b.id)
        self.assertEqual(a.settings.folder_template, "A/{year}")
        self.assertEqual(a.settings.preferred_transport, "mtp")
        self.assertEqual(b.settings.folder_template, "global/{month}")
        self.assertEqual(a.overridden_keys, frozenset({"folder_template"}))
        self.service.reset_device_override(self.a.id, "folder_template")
        self.assertEqual(self.service.get_effective_profile(self.a.id).settings.folder_template, "global/{month}")
        self.service.set_device_override(self.a.id, "folder_template", "custom")
        self.service.reset_all_overrides(self.a.id)
        self.assertFalse(self.service.get_effective_profile(self.a.id).overridden_keys)

    def test_override_validation(self):
        for key, value in (("unknown", 1), ("auto_backup_on_connect", 1), ("scrcpy_max_size", True), ("preferred_transport", "bad"), ("offload_keep_recent_days", -1)):
            with self.subTest(key=key), self.assertRaises(ValueError): self.service.set_device_override(self.a.id, key, value)

