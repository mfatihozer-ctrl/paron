"""Paketleme, masaüstü entegrasyonu, metainfo ve yeni i18n anahtarı doğrulama testleri."""

from __future__ import annotations

import configparser
import hashlib
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from paron.i18n import _, setup_i18n


def _load_build_deb_module():
    script_path = REPO_ROOT / "scripts" / "build_deb.py"
    spec = importlib.util.spec_from_file_location("paron_build_deb", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"build_deb modülü yüklenemedi: {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_pyproject_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


class TestPackagingAndRelease(unittest.TestCase):
    """Paketleme, AppStream/Desktop ve yerelleştirme regresyon testleri."""

    def test_desktop_entry_fields_and_validate(self) -> None:
        desktop_path = REPO_ROOT / "data" / "org.paron.App.desktop"
        self.assertTrue(desktop_path.is_file(), "Desktop dosyası bulunamadı.")

        parser = configparser.RawConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read(desktop_path, encoding="utf-8")

        self.assertTrue(parser.has_section("Desktop Entry"))
        entry = parser["Desktop Entry"]

        self.assertEqual(entry.get("Name"), "Paron")
        self.assertEqual(entry.get("Exec"), "paron")
        self.assertEqual(entry.get("Icon"), "org.paron.App")
        self.assertEqual(entry.get("Categories"), "Utility;FileTools;")
        self.assertTrue(entry.get("GenericName[en]"))
        self.assertTrue(entry.get("Comment[en]"))
        self.assertTrue(entry.get("Keywords[en]"))

        validator = shutil.which("desktop-file-validate")
        if validator:
            result = subprocess.run(
                [validator, str(desktop_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertEqual(result.stdout.strip(), "")
            self.assertEqual(result.stderr.strip(), "")

    def test_appstream_metainfo_and_validate(self) -> None:
        metainfo_path = REPO_ROOT / "data" / "org.paron.App.metainfo.xml"
        self.assertTrue(metainfo_path.is_file(), "Metainfo XML dosyası bulunamadı.")

        tree = ET.parse(metainfo_path)
        root = tree.getroot()

        self.assertEqual(root.findtext("id"), "org.paron.App")
        self.assertEqual(root.findtext("metadata_license"), "CC0-1.0")
        self.assertEqual(root.findtext("project_license"), "GPL-3.0-or-later")

        content_rating = root.find("content_rating")
        self.assertIsNotNone(content_rating)
        self.assertEqual(content_rating.attrib.get("type"), "oars-1.1")

        first_release = root.find("./releases/release")
        self.assertIsNotNone(first_release)
        self.assertEqual(first_release.attrib.get("version"), _read_pyproject_version())

        appstreamcli = shutil.which("appstreamcli")
        if appstreamcli:
            result = subprocess.run(
                [appstreamcli, "validate", "--no-net", str(metainfo_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)

    def test_svg_logo_equality_and_debian_metadata(self) -> None:
        assets_svg = REPO_ROOT / "assets" / "paron-logo.svg"
        hicolor_svg = (
            REPO_ROOT / "data" / "icons" / "hicolor" / "scalable" / "apps" / "org.paron.App.svg"
        )
        self.assertTrue(assets_svg.is_file())
        self.assertTrue(hicolor_svg.is_file())

        assets_bytes = assets_svg.read_bytes()
        hicolor_bytes = hicolor_svg.read_bytes()
        self.assertEqual(
            hashlib.sha256(assets_bytes).hexdigest(),
            hashlib.sha256(hicolor_bytes).hexdigest(),
        )
        self.assertEqual(assets_bytes, hicolor_bytes)

        expected_version = _read_pyproject_version()
        first_changelog_line = (
            (REPO_ROOT / "debian" / "changelog").read_text(encoding="utf-8").splitlines()[0]
        )
        match = re.match(r"^paron \(([^)]+)\)", first_changelog_line)
        self.assertIsNotNone(match, f"Beklenmeyen changelog başlığı: {first_changelog_line}")
        self.assertEqual(match.group(1), f"{expected_version}-1")

        control_text = (REPO_ROOT / "debian" / "control").read_text(encoding="utf-8")
        depends_match = re.search(r"^Depends:\s*(.+)$", control_text, flags=re.MULTILINE)
        self.assertIsNotNone(depends_match, "debian/control içinde Depends alanı bulunamadı.")
        depends_value = depends_match.group(1)

        for dep in ("python3-gi", "gir1.2-gtk-3.0", "kdeconnect", "adb", "gvfs-backends"):
            self.assertRegex(
                depends_value,
                rf"(?:^|,\s*){re.escape(dep)}(?:\s*\([^)]*\))?(?:\s*,|$)",
                msg=f"Zorunlu bağımlılık eksik: {dep}",
            )

    def test_deb_build_contents_and_zero_markdown_leak(self) -> None:
        build_deb_module = _load_build_deb_module()

        with tempfile.TemporaryDirectory(prefix="paron-test-deb-") as tmp_dir:
            deb_path = build_deb_module.build_deb(output_dir=Path(tmp_dir), repo_root=REPO_ROOT)
            self.assertTrue(deb_path.is_file(), f".deb dosyası üretilemedi: {deb_path}")

            result = subprocess.run(
                ["dpkg-deb", "-c", str(deb_path)],
                capture_output=True,
                text=True,
                check=True,
            )

        archived_paths: list[str] = []
        for line in result.stdout.splitlines():
            parts = line.split(maxsplit=5)
            if len(parts) == 6:
                raw_path = parts[5].split(" -> ", 1)[0]
                normalized = raw_path.lstrip("./").rstrip("/")
                if normalized:
                    archived_paths.append(normalized)

        md_files = [path for path in archived_paths if path.lower().endswith(".md")]
        self.assertEqual(md_files, [], msg=f".deb içinde .md sızıntısı bulundu: {md_files}")

        required_paths = (
            "usr/share/locale/en/LC_MESSAGES/paron.mo",
            "usr/share/applications/org.paron.App.desktop",
            "usr/share/metainfo/org.paron.App.metainfo.xml",
            "usr/share/paron/scrcpy-server",
            "etc/modprobe.d/paron-v4l2loopback.conf",
            "etc/modules-load.d/paron-v4l2loopback.conf",
        )
        archived_set = set(archived_paths)
        for req_path in required_paths:
            self.assertIn(req_path, archived_set, msg=f".deb içeriğinde eksik dosya: {req_path}")


class TestReleaseLocalizationKeys(unittest.TestCase):
    """Yeni eklenen yerelleştirme anahtarlarının İngilizce çeviri doğrulaması."""

    def tearDown(self) -> None:
        setup_i18n("tr")

    def test_new_device_and_folder_keys_translated_to_english(self) -> None:
        setup_i18n("en")
        self.assertEqual(_("Cihaz: {name}"), "Device: {name}")
        self.assertEqual(_("Klasör: {name}"), "Folder: {name}")


if __name__ == "__main__":
    unittest.main()
