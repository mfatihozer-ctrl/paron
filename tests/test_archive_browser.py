import tempfile, unittest, os
from pathlib import Path
from paron.core.db import Database
from paron.core.ledger import BackupLedger
from paron.core.archive_browser import ArchiveBrowser, ArchiveQuery, migrate_device_archive_folder

class ArchiveBrowserTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name); self.db=Database(self.root/'db'); self.ledger=BackupLedger(self.db)
  with self.db.transaction() as c:
   c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('a','Alpha','n')"); c.execute("INSERT INTO devices(id,display_name,created_at) VALUES('b','Beta','n')")
  self.browser=ArchiveBrowser(self.db,self.ledger)
  self.add('a','DCIM/Camera/one.jpg','camera',100,'2024-02-01T10:00:00')
  self.add('b','Pictures/two_%.png','screenshot',300,'2024-03-01T10:00:00')
  self.add('a','Download/three.txt','download',200,'2023-12-31T10:00:00')
 def tearDown(self): self.db.close(); self.tmp.cleanup()
 def add(self,dev,name,cat,size,date):
  p=self.root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b'x'*size)
  return self.ledger.record_backup(dev,str(size)+name,size,name,p,cat,date)
 def test_search_filters_and_allowlist(self):
  self.assertEqual(len(self.browser.search(ArchiveQuery(device_id='a'))),2)
  self.assertEqual(len(self.browser.search(ArchiveQuery(category='camera'))),1)
  self.assertEqual(len(self.browser.search(ArchiveQuery(search_text='alpha'))),2)
  self.assertEqual(self.browser.search(ArchiveQuery(search_text='%'))[0].category,'screenshot')
  self.assertEqual(len(self.browser.search(ArchiveQuery(search_text='two_'))), 1)
  self.assertEqual(len(self.browser.search(ArchiveQuery(search_text='one_'))), 0)
  self.assertEqual(len(self.browser.search(ArchiveQuery(date_from='2024-01-01',date_to='2024-02-01'))),1)
  self.assertEqual(len(self.browser.search(ArchiveQuery(min_size=200))),2)
  for key in ('captured_desc','captured_asc','size_desc','size_asc','name_asc'): self.assertTrue(self.browser.search(ArchiveQuery(sort_by=key)))
  with self.assertRaises(ValueError): self.browser.search(ArchiveQuery(sort_by='file_size; DROP TABLE devices'))
 def test_analytics_and_mirror(self):
  stats=self.browser.get_storage_analytics(); self.assertEqual(stats.total_files,3); self.assertEqual(stats.total_bytes,600)
  self.assertEqual(stats.by_category['camera'],(1,100)); self.assertEqual(stats.by_device[0].total_bytes,300); self.assertEqual(stats.largest_items[0].file_size,300)
  src=self.root/'source'; src.mkdir(); (src/'f').write_bytes(b'abc'); os.utime(src/'f',(1000000000,1000000000)); dst=self.root/'mirror'
  dry=self.browser.mirror_archive(src,dst,dry_run=True); self.assertEqual(dry.copied_count,1); self.assertFalse(dst.exists())
  first=self.browser.mirror_archive(src,dst); self.assertEqual(first.copied_count,1)
  second=self.browser.mirror_archive(src,dst); self.assertEqual(second.skipped_count,1)
  with self.assertRaises(ValueError): self.browser.mirror_archive(src,src/'inside')
 def test_delete_items_shared_path_missing_file_and_dedup_ids(self):
  self.assertEqual(self.browser.delete_items([]),(0,0,0))
  self.assertEqual(self.browser.delete_items([99999]),(0,0,0))

  shared=self.root/'shared.bin'; shared.write_bytes(b'shared payload')
  e1=self.ledger.record_backup('a','hash-a',shared.stat().st_size,'remote/a',shared,'other')
  e2=self.ledger.record_backup('b','hash-b',shared.stat().st_size,'remote/b',shared,'other')
  self.assertEqual(self.browser.delete_items([e1.id]),(1,0,0))
  self.assertTrue(shared.is_file())
  size=shared.stat().st_size
  self.assertEqual(self.browser.delete_items([e2.id,e2.id]),(1,1,size))
  self.assertFalse(shared.exists())

  missing_path=self.root/'already-missing.bin'
  missing=self.ledger.record_backup('a','hash-missing',17,'remote/missing',missing_path,'other')
  self.assertEqual(self.browser.delete_items([missing.id]),(1,0,0))
  self.assertIsNone(self.ledger.find_by_remote('a','remote/missing'))

 def test_migrate_device_archive_atomic_rename_updates_shared_ledger(self):
  backup_root=self.root/'backup'; old=backup_root/'realme 12+ 5G'/'2026'/'a.jpg'
  old.parent.mkdir(parents=True); old.write_bytes(b'photo')
  first=self.ledger.record_backup('a','shared-hash',5,'DCIM/a.jpg',old,'camera')
  second=self.ledger.record_backup('b','shared-hash',5,'DCIM/a.jpg',old,'camera')

  self.assertEqual(migrate_device_archive_folder(self.db,backup_root,'dev-a','realme 12+ 5G','Benim Telefon'),(1,2))
  new=backup_root/'Benim Telefon'/'2026'/'a.jpg'
  self.assertFalse((backup_root/'realme 12+ 5G').exists())
  self.assertTrue(new.is_file())
  with self.db.connection() as conn:
   paths={row['id']:row['local_path'] for row in conn.execute('SELECT id,local_path FROM backup_ledger WHERE id IN (?,?)',(first.id,second.id))}
  self.assertEqual(paths[first.id],str(new))
  self.assertEqual(paths[second.id],str(new))
  self.assertEqual(migrate_device_archive_folder(self.db,backup_root,'dev-a','Benim Telefon','Benim Telefon'),(0,0))

 def test_migrate_device_archive_merges_existing_target_without_overwrite(self):
  backup_root=self.root/'backup'; old_file=backup_root/'Eski Ad'/'2026'/'foto.jpg'
  target_file=backup_root/'Yeni Ad'/'2026'/'foto.jpg'; unique=backup_root/'Eski Ad'/'2026'/'tekil.jpg'
  old_file.parent.mkdir(parents=True); old_file.write_bytes(b'eski')
  target_file.parent.mkdir(parents=True); target_file.write_bytes(b'yeni')
  unique.write_bytes(b'tekil')
  old_entry=self.ledger.record_backup('a','old-photo',4,'foto.jpg',old_file,'camera')
  unique_entry=self.ledger.record_backup('a','unique-photo',5,'tekil.jpg',unique,'camera')

  moved,updated=migrate_device_archive_folder(self.db,backup_root,'dev-a','Eski Ad','Yeni Ad')
  renamed=backup_root/'Yeni Ad'/'2026'/'foto_1.jpg'; moved_unique=backup_root/'Yeni Ad'/'2026'/'tekil.jpg'
  self.assertEqual((moved,updated),(2,2))
  self.assertEqual(target_file.read_bytes(),b'yeni')
  self.assertEqual(renamed.read_bytes(),b'eski')
  self.assertTrue(moved_unique.is_file())
  with self.db.connection() as conn:
   paths={row['id']:row['local_path'] for row in conn.execute('SELECT id,local_path FROM backup_ledger WHERE id IN (?,?)',(old_entry.id,unique_entry.id))}
  self.assertEqual(paths[old_entry.id],str(renamed))
  self.assertEqual(paths[unique_entry.id],str(moved_unique))
  self.assertFalse((backup_root/'Eski Ad').exists())
