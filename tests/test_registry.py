import tempfile
import unittest
from pathlib import Path
from paron.core.db import Database
from paron.core.registry import DeviceRegistry
from paron.core.models import DetectedDevice, DeviceIdentity

class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Database(Path(self.tmp.name)/"x.db"); self.r=DeviceRegistry(self.db)
    def tearDown(self): self.db.close(); self.tmp.cleanup()
    def detected(self, *ids): return DetectedDevice(tuple(DeviceIdentity(k,v) for k,v in ids), "Phone", channels=frozenset({"adb"}))
    def test_guest_pair_connect_offline_and_count(self):
        guest=self.detected(("adb_serial","one")); snap=self.r.classify_detected([guest])
        self.assertEqual(snap.guest_detected, (guest,)); self.assertFalse(snap.trusted_connected)
        device=self.r.pair_device(guest)
        snap=self.r.classify_detected([guest]); self.assertEqual(snap.connected_count,1); self.assertEqual(snap.trusted_connected[0].device.id,device.id)
        snap=self.r.classify_detected([]); self.assertEqual(len(snap.trusted_offline),1)
    def test_identity_collision_edit_and_forget_cascade(self):
        a=self.r.pair_device(self.detected(("adb_serial","a")))
        b=self.r.pair_device(self.detected(("adb_serial","b")))
        a=self.r.attach_identity(a.id,DeviceIdentity("mtp_uri","mtp://a/")); self.assertEqual(len(a.identities),2)
        with self.assertRaises(ValueError): self.r.attach_identity(b.id,DeviceIdentity("adb_serial","a"))
        self.assertEqual(self.r.rename_device(a.id,"Renamed").display_name,"Renamed")
        self.assertEqual(self.r.update_notes(a.id,"note").notes,"note")
        self.assertTrue(self.r.forget_device(a.id))
        with self.db.connection() as c:
            self.assertEqual(c.execute("select count(*) from device_profiles where device_id=?",(a.id,)).fetchone()[0],0)
            self.assertEqual(c.execute("select count(*) from device_identities where device_id=?",(a.id,)).fetchone()[0],0)
        self.assertEqual(len(self.r.classify_detected([self.detected(("adb_serial","a"))]).guest_detected),1)
