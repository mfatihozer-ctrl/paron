import hashlib
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from paron.core.db import Database
from paron.core.ledger import BackupLedger, compute_file_sha256
from paron.core.models import ProfileSettings
from paron.core.organizer import detect_extension_from_magic, extract_capture_datetime, infer_category, matches_profile_filters, resolve_destination_path


class LedgerOrganizerTests(unittest.TestCase):
    def test_detect_extension_from_magic_ftyp_brands(self):
        brands = {
            b"avif": ".avif", b"avis": ".avif", b"qt  ": ".mov",
            b"3gp4": ".3gp", b"3g2a": ".3gp", b"M4A ": ".m4a",
            b"isom": ".mp4", b"mp42": ".mp4", b"avc1": ".mp4",
            b"heic": ".heic", b"xxxx": "",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for brand, expected in brands.items():
                path = Path(tmp) / brand.decode("ascii").replace(" ", "_")
                path.write_bytes(b"\x00\x00\x00\x18ftyp" + brand)
                with self.subTest(brand=brand):
                    self.assertEqual(detect_extension_from_magic(path), expected)
            short = Path(tmp) / "short-ftyp"
            short.write_bytes(b"\x00\x00\x00\x18ftyp")
            self.assertEqual(detect_extension_from_magic(short), "")

    def test_detect_extension_from_magic_signatures(self):
        signatures = {
            "jpeg": (b"\xff\xd8\xff\xe0...", ".jpg"),
            "png": (b"\x89PNG\r\n\x1a\n...", ".png"),
            "gif": (b"GIF89a...", ".gif"),
            "webp": (b"RIFF\x00\x00\x00\x00WEBP...", ".webp"),
            "pdf": (b"%PDF-1.7...", ".pdf"),
            "mp4": (b"\x00\x00\x00\x18ftypisom...", ".mp4"),
            "heic": (b"\x00\x00\x00\x18ftypheic...", ".heic"),
            "unknown": (b"unknown bytes", ""),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, (content, expected) in signatures.items():
                path = Path(tmp) / name
                path.write_bytes(content)
                with self.subTest(name=name):
                    self.assertEqual(detect_extension_from_magic(path), expected)
            self.assertEqual(detect_extension_from_magic(Path(tmp) / "missing"), "")

    def test_hash_streaming_and_ledger_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "blob"; f.write_bytes(b"abcdef" * 100)
            self.assertEqual(compute_file_sha256(f, chunk_size=7), hashlib.sha256(f.read_bytes()).hexdigest())
            db = Database(Path(tmp) / "db.sqlite")
            with db.transaction() as c: c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d','D','n')")
            ledger = BackupLedger(db)
            e = ledger.record_backup("d", "ABC", 3, "/a", f, "camera")
            self.assertEqual(ledger.find_by_hash("abc").id, e.id)
            self.assertEqual(ledger.find_by_remote("d", "/a", 3).id, e.id)
            ledger.mark_offloaded(e.id)
            run = ledger.create_run("d", "adb")
            done = ledger.finish_run(run.id, "completed", 1, 1, 0, 1, 0, 3)
            self.assertEqual(ledger.list_runs("d")[0].status, "completed")
            self.assertEqual(done.copied_count, 1)
            auto = ledger.create_run("d", "adb")
            self.assertTrue(ledger.finish_run(auto.id, "completed", 0, 0, 0, 0, 0, 0, {"trigger": "auto"}).is_auto)
            manual = ledger.create_run("d", "adb")
            self.assertFalse(ledger.finish_run(manual.id, "completed", 0, 0, 0, 0, 0, 0, {"trigger": "manual"}).is_auto)
            empty = ledger.create_run("d", "adb")
            self.assertFalse(ledger.finish_run(empty.id, "completed", 0, 0, 0, 0, 0, 0, "").is_auto)
            broken = ledger.create_run("d", "adb")
            self.assertFalse(ledger.finish_run(broken.id, "completed", 0, 0, 0, 0, 0, 0, "{").is_auto)
            self.assertEqual(ledger.get_device_stats("d"), {"total_files": 1, "total_bytes": 3, "offloaded_files": 1})
            db.close()

    def test_clear_runs_only_removes_target_device_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite")
            with db.transaction() as c:
                c.executemany("INSERT INTO devices(id,display_name,created_at) VALUES(?,?,?)", [("a", "A", "n"), ("b", "B", "n")])
            ledger = BackupLedger(db)
            entry_a = ledger.record_backup("a", "a" * 64, 1, "/a", "/tmp/a")
            entry_b = ledger.record_backup("b", "b" * 64, 1, "/b", "/tmp/b")
            for device in ("a", "a", "b"):
                ledger.create_run(device, "adb")
            self.assertEqual(ledger.clear_runs("a"), 2)
            self.assertEqual([run.device_id for run in ledger.list_runs("a")], [])
            self.assertEqual([run.device_id for run in ledger.list_runs("b")], ["b"])
            self.assertEqual([entry.id for entry in ledger.list_all_entries()], [entry_a.id, entry_b.id])
            db.close()

    def test_capture_dates_categories_filters_and_destination_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); from PIL import Image
            jpg = root / "photo.jpg"; im = Image.new("RGB", (2, 2)); exif = Image.Exif(); exif[36867] = "2024:02:03 04:05:06"; im.save(jpg, exif=exif)
            self.assertEqual(extract_capture_datetime(jpg, "IMG-20250412-WA0003.jpg").year, 2024)
            tests = {"IMG-20250412-WA0003.jpg": (2025, 4, 12), "VID-20250412-WA0001.mp4": (2025, 4, 12), "IMG_20250412_143022.jpg": (2025, 4, 12), "PXL_20250412_143022123.jpg": (2025, 4, 12), "Screenshot_2025-04-12-14-30-22.png": (2025, 4, 12)}
            for name, expected in tests.items(): self.assertEqual(tuple(getattr(extract_capture_datetime(None, name), x) for x in ("year", "month", "day")), expected)
            broken = root / "bad.jpg"; broken.write_bytes(b"bad")
            self.assertEqual(extract_capture_datetime(broken, "IMG-20250412-WA0003.jpg").month, 4)
            self.assertEqual(extract_capture_datetime(None, "x.bin", 0).year, 1970)
            self.assertEqual(infer_category("DCIM/Camera/a.jpg"), "camera")
            self.assertEqual(infer_category("Pictures/Screenshots/s.png"), "screenshot")
            self.assertEqual(infer_category("WhatsApp/Media/WhatsApp Images/w.jpg"), "whatsapp")
            self.assertEqual(infer_category("Download/file.pdf"), "download")
            p = ProfileSettings(excluded_folders=[".thumbnails"], include_extensions=["JPG"], exclude_extensions=["NoMeDiA"])
            self.assertFalse(matches_profile_filters("DCIM/.thumbnails/a.jpg", p)); self.assertFalse(matches_profile_filters("DCIM/a.nomedia", p)); self.assertTrue(matches_profile_filters("DCIM/a.jpg", p))
            p = ProfileSettings(backup_root=str(root), folder_template="{device}/{year}/{month}/{day}/{category}/{source_dir}")
            dest = resolve_destination_path(p, "Phone", "/DCIM/Camera/a.jpg", datetime(2025, 4, 12, tzinfo=timezone.utc))
            self.assertIn("Phone/2025/04/12/camera/DCIM/Camera", str(dest))
            self.assertEqual(resolve_destination_path(p, "Phone", "/DCIM/Camera/a.jpg", datetime(2025,4,12,tzinfo=timezone.utc), lambda x: x.name == "a.jpg").name, "a_1.jpg")
            self.assertEqual(resolve_destination_path(p, "Phone", "/DCIM/Camera/a.jpg", datetime(2025,4,12,tzinfo=timezone.utc), lambda x: x.name in ("a.jpg", "a_1.jpg")).name, "a_2.jpg")
            for template in ("../escape", "/absolute"):
                with self.assertRaises(ValueError): resolve_destination_path(ProfileSettings(backup_root=str(root), folder_template=template), "d", "a", datetime.now(timezone.utc))
