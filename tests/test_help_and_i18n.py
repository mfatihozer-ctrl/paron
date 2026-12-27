import unittest
from pathlib import Path

from paron.i18n import _, get_active_language, setup_i18n
from paron.ui.help_content import filter_help_topics, fold_turkish, get_help_topics


class HelpAndI18nTests(unittest.TestCase):
    def tearDown(self):
        setup_i18n("tr")

    def test_help_topics_structure_and_turkish_search(self):
        setup_i18n("tr")
        topics = get_help_topics()
        self.assertGreaterEqual(len(topics), 9)
        self.assertEqual(len({topic.id for topic in topics}), len(topics))
        for topic in topics:
            self.assertTrue(topic.title.strip())
            self.assertTrue(topic.summary.strip())
            self.assertGreaterEqual(len(topic.sections), 1)
        self.assertEqual(fold_turkish("İÇE AKTAR"), "içe aktar")
        expected = {
            "f-droid": "fdroid-kdeconnect",
            "EŞLEŞTİRME": "getting-started",
            "İÇE AKTAR": "archive-browser",
            "hardlink": "deduplication",
            "webcam": "mirror-webcam",
            "sha-256 boşaltma": "backup-offload",
        }
        for query, topic_id in expected.items():
            with self.subTest(query=query):
                self.assertIn(topic_id, {topic.id for topic in filter_help_topics(topics, query)})
        self.assertEqual(filter_help_topics(topics, "asdasd anlamsızxyz"), [])

    def test_english_catalog_loads_and_translates_key_strings(self):
        setup_i18n("en")
        self.assertEqual(get_active_language(), "en")
        for source in ("Tanınan Cihazlar", "Yeni Cihaz Ekle", "Paron Yardım Merkezi", "Otomatik Aynalama", "Arşiv İşlemleri"):
            with self.subTest(source=source):
                translated = _(source)
                self.assertTrue(translated.strip())
                self.assertNotEqual(translated, source)
        topics = get_help_topics()
        self.assertTrue(topics)
        self.assertTrue(all(topic.title and topic.title != topic.id for topic in topics))
        self.assertTrue(any("Getting Started" in topic.title or "Pairing" in topic.title for topic in topics))

    def test_english_po_has_no_empty_or_fuzzy_entries(self):
        root = Path(__file__).resolve().parents[1]
        po_path = root / "data/locale/en/LC_MESSAGES/paron.po"
        mo_path = root / "data/locale/en/LC_MESSAGES/paron.mo"
        self.assertTrue(po_path.is_file())
        self.assertTrue(mo_path.is_file())
        content = po_path.read_text(encoding="utf-8")
        self.assertNotIn("#, fuzzy", content)
        blocks = content.split("\n\n")
        for block in blocks:
            if 'msgid ""' in block:
                continue
            if "msgid " in block:
                self.assertNotRegex(block, r'(?m)^msgstr ""\s*$')


if __name__ == "__main__":
    unittest.main()
