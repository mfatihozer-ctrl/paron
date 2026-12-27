import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageDraw
from paron.core.db import Database
from paron.core.ledger import BackupLedger
from paron.core.dedup import (compute_dhash, hamming_distance, similarity_percent,
    ensure_phashes, find_exact_duplicates, find_near_duplicates, remove_duplicate_files)

class DedupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.db = Database(self.root/'db'); self.ledger = BackupLedger(self.db)
        with self.db.transaction() as c: c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('d','D','n')")
    def tearDown(self): self.db.close(); self.tmp.cleanup()
    def image(self, name, size=(1200, 800), mode="gradient"):
        p = self.root / name
        im = Image.new("RGB", size)
        draw = ImageDraw.Draw(im)
        if mode == "gradient":
            for x in range(0, size[0], 10):
                shade = int((x / max(1, size[0] - 1)) * 255)
                draw.rectangle((x, 0, x + 9, size[1] - 1), fill=(shade, 80, 255 - shade))
            draw.ellipse((size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4), fill=(220, 200, 40))
        else:
            for y in range(0, size[1], 40):
                for x in range(0, size[0], 40):
                    fill = "white" if ((x // 40) + (y // 40)) % 2 == 0 else "black"
                    draw.rectangle((x, y, x + 39, y + 39), fill=fill)
        im.save(p)
        return p

    def add(self, path, digest, phash=None):
        return self.ledger.record_backup("d", digest, path.stat().st_size, str(path), path, phash=phash)

    def test_allowed_device_ids_filters_phashes_and_near_duplicates(self):
        with self.db.transaction() as c:
            c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('dev-a','A','n')")
            c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('dev-b','B','n')")
        a = self.image("allowed-a1.png", mode="gradient")
        b = self.image("allowed-a2.png", size=(160, 107), mode="gradient")
        c = self.image("allowed-b1.png", mode="gradient")
        d = self.image("allowed-b2.png", size=(160, 107), mode="gradient")
        entries = []
        for device, path, digest in (("dev-a", a, "a1"), ("dev-a", b, "a2"), ("dev-b", c, "b1"), ("dev-b", d, "b2")):
            entries.append(self.ledger.record_backup(device, digest, path.stat().st_size, str(path), path))
        self.assertEqual(ensure_phashes(self.ledger, allowed_device_ids=set()), 0)
        self.assertTrue(all(entry.phash is None for entry in self.ledger.list_all_entries()))
        self.assertEqual(ensure_phashes(self.ledger, allowed_device_ids={"dev-a"}), 2)
        self.assertTrue(all(next(x for x in self.ledger.list_all_entries() if x.id == e.id).phash for e in entries[:2]))
        self.assertTrue(all(next(x for x in self.ledger.list_all_entries() if x.id == e.id).phash is None for e in entries[2:]))
        self.assertEqual(ensure_phashes(self.ledger), 2)
        groups = find_near_duplicates(self.ledger, allowed_device_ids={"dev-a"})
        self.assertEqual(len(groups), 1)
        self.assertEqual({cand.entry.device_id for cand in groups[0].candidates}, {"dev-a"})
        self.assertEqual(len(groups[0].candidates), 2)
        self.assertEqual(find_near_duplicates(self.ledger, allowed_device_ids=set()), [])

    def test_hash_similarity_and_invalid(self):
        a = self.image("large.png", size=(1200, 800), mode="gradient")
        b = self.root / "small.jpg"
        Image.open(a).resize((160, 107)).save(b, quality=25)
        c = self.image("different.png", size=(1200, 800), mode="checker")

        ha, hb, hc = compute_dhash(a), compute_dhash(b), compute_dhash(c)
        self.assertIsNotNone(ha)
        self.assertNotEqual(ha, "0" * 16)
        self.assertGreaterEqual(similarity_percent(ha, hb), 85.0)
        self.assertLess(similarity_percent(ha, hc), 75.0)

        bad = self.root / "bad"
        bad.write_text("not image")
        self.assertIsNone(compute_dhash(bad))
        self.assertIsNone(compute_dhash(self.root / "missing"))
        self.assertEqual(hamming_distance("0", "f"), 4)

    def test_phashes_exact_near_and_cleanup(self):
        a = self.image("a.png", size=(1200, 800), mode="gradient")
        b = self.root / "b.jpg"
        Image.open(a).resize((160, 107)).save(b, quality=30)
        c = self.image("c.png", size=(1200, 800), mode="checker")
        ea=self.add(a,'same'); self.add(a,'same') # same path must not form an exact group
        eb=self.add(b,'same'); ec=self.add(c,'other')
        groups=find_exact_duplicates(self.ledger); self.assertEqual(len(groups),1); self.assertEqual(len(groups[0].entries),2)
        progress=[]; self.assertEqual(ensure_phashes(self.ledger,lambda i,n: progress.append((i,n))),4); self.assertEqual(progress[-1],(4,4))
        # Pair distinct hashes explicitly to exercise near grouping.
        self.ledger.update_phash(ea.id,compute_dhash(a)); self.ledger.update_phash(eb.id,compute_dhash(b))
        # Near-duplicate candidate must have a distinct content hash; same-content records are excluded.
        near_file=self.root/'near.png'; Image.open(b).save(near_file)
        en=self.add(near_file,'different-content',compute_dhash(near_file))
        self.ledger.update_phash(ec.id,'ffffffffffffffff')
        near=find_near_duplicates(self.ledger); self.assertTrue(near); self.assertEqual(near[0].recommended_keep.entry.id,ea.id)
        missing=self.root/'missing'; fake=self.ledger.record_backup('d','fake',1,'x',missing)
        with self.assertRaises(ValueError): remove_duplicate_files(fake,[ea],self.ledger)
        self.assertTrue(a.exists())
        shared=self.add(a,'shared'); result=remove_duplicate_files(ea,[eb,shared],self.ledger)
        self.assertEqual(result.updated_entries,2); self.assertTrue(a.exists()); self.assertFalse(b.exists())
