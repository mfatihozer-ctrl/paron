import tempfile, threading, unittest
from pathlib import Path
from PIL import Image
from paron.core.db import Database
from paron.core.ledger import BackupLedger
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry
from paron.core.legacy_importer import LegacyImporter

class LegacyImporterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = Database(self.root / "db")
        self.ledger = BackupLedger(self.db)
        self.registry = DeviceRegistry(self.db)
        self.profiles = ProfileService(self.db, self.root / "archive")
        self.imp = LegacyImporter(self.db, self.profiles, self.ledger, self.registry)
        self.dev = self.imp.ensure_legacy_device()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_import_paths(self):
        self.assertEqual(self.imp.ensure_legacy_device().id, self.dev.id)

        src = self.root / "src"
        src.mkdir()
        wa_img = src / "IMG-20250102-WA0001.jpg"
        Image.new("RGB", (50, 40), "red").save(wa_img)
        (src / "copy.jpg").write_bytes(wa_img.read_bytes())

        exif_img = src / "exif_photo.jpg"
        im = Image.new("RGB", (60, 45), "green")
        exif = im.getexif()
        exif[36867] = "2023:07:14 09:30:00"
        im.save(exif_img, exif=exif)

        before = set(src.iterdir())
        dry = self.imp.import_folder(src, self.dev, dry_run=True)
        self.assertEqual(dry.imported_count, 2)
        self.assertEqual(set(src.iterdir()), before)
        self.assertEqual(self.ledger.list_all_entries(), [])

        out = self.imp.import_folder(src, self.dev)
        self.assertEqual(out.imported_count, 2)
        self.assertEqual(out.duplicates_skipped, 1)
        self.assertEqual(out.bytes_saved, (src / "copy.jpg").stat().st_size)

        entries = self.ledger.list_all_entries()
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(e.phash for e in entries))
        captured_dates = {e.captured_at[:10] for e in entries}
        self.assertEqual(captured_dates, {"2025-01-02", "2023-07-14"})

        again = self.imp.import_folder(src, self.dev)
        self.assertEqual(again.duplicates_skipped, 3)

        moving = self.root / "moving"
        moving.mkdir()
        Image.new("RGB", (10, 10), "blue").save(moving / "photo.jpg")
        self.imp.import_folder(moving, self.dev, move_files=True)
        self.assertFalse((moving / "photo.jpg").exists())

        cancel = threading.Event()
        cancel.set()
        summary = self.imp.import_folder(src, self.dev, cancel_event=cancel)
        self.assertEqual(summary.status, "cancelled")
        self.assertEqual(summary.scanned_count, 0)

        with self.assertRaises(ValueError):
            self.imp.import_folder(self.root / "absent", self.dev)
