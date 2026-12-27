import tempfile
import unittest
from pathlib import Path

from paron.engines.desktop_integration import install_file_manager_menus, get_integration_status, uninstall_file_manager_menus
from paron.__main__ import _build_parser


class DesktopIntegrationTests(unittest.TestCase):
    def test_install_status_permissions_content_and_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp); status=get_integration_status(home)
            self.assertFalse(status.dolphin_installed)
            installed=install_file_manager_menus(home, exec_cmd="paron")
            self.assertTrue(installed.dolphin_installed and installed.nautilus_installed)
            self.assertEqual(installed.dolphin_path.stat().st_mode & 0o777,0o755)
            self.assertEqual(installed.nautilus_path.stat().st_mode & 0o777,0o755)
            self.assertIn("[Desktop Entry]",installed.dolphin_path.read_text())
            self.assertIn("--send %F",installed.dolphin_path.read_text())
            self.assertIn("NAUTILUS_SCRIPT_SELECTED_FILE_PATHS",installed.nautilus_path.read_text())
            self.assertFalse(uninstall_file_manager_menus(home).dolphin_installed)

    def test_cli_arguments(self):
        args=_build_parser().parse_args(["--send","a.jpg","b.jpg","--minimized","--version"])
        self.assertEqual(args.send,["a.jpg","b.jpg"]); self.assertTrue(args.minimized); self.assertTrue(args.version)


if __name__ == "__main__": unittest.main()
