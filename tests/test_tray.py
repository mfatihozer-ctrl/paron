import unittest
from pathlib import Path
from unittest.mock import patch

from paron.core.paths import resolve_logo_path
from paron.engines.tray import StatusNotifierTray, _ITEM_QUIT, _ITEM_SHOW, _ITEM_STATUS, render_icon_pixmap


class TrayTests(unittest.TestCase):
    def test_unavailable_bus(self):
        tray = StatusNotifierTray()
        with patch("paron.engines.tray.Gio.bus_get_sync", side_effect=RuntimeError("no bus")):
            self.assertFalse(tray.start())
        self.assertFalse(tray.available)

    def test_menu_and_callbacks(self):
        calls = []
        tray = StatusNotifierTray(
            on_show=lambda: calls.append("show"),
            on_quit=lambda: calls.append("quit"),
            on_select_device=lambda i: calls.append(i),
        )
        tray.update_state(2, [("id1", "Phone"), ("id2", "Tablet")])
        self.assertEqual(tray._menu_order, [_ITEM_SHOW, _ITEM_STATUS, 3, 100, 101, 4, _ITEM_QUIT])
        self.assertEqual(tray._menu_props[_ITEM_STATUS]["label"].unpack(), "Bağlı Cihaz: 2")
        tray._dispatch_menu_click(_ITEM_SHOW)
        tray._dispatch_menu_click(100)
        tray._dispatch_menu_click(_ITEM_QUIT)
        self.assertEqual(calls, ["show", "id1", "quit"])

    def test_render_icon_pixmap_and_sni_icon_name(self):
        logo_path = resolve_logo_path()
        self.assertIsNotNone(logo_path)
        assert logo_path is not None

        for size in (24, 48):
            pixmap = render_icon_pixmap(logo_path, size)
            self.assertIsNotNone(pixmap)
            assert pixmap is not None
            width, height, raw_bytes = pixmap
            self.assertEqual((width, height), (size, size))
            self.assertEqual(len(raw_bytes), size * size * 4)

        tray = StatusNotifierTray(icon_path=logo_path)
        self.assertEqual(len(tray._icon_pixmaps), 2)
        self.assertEqual(tray._sni_icon_name(), "")

    def test_missing_logo_fallback(self):
        self.assertIsNone(render_icon_pixmap(Path("/missing/paron.svg"), 24))
        tray = StatusNotifierTray(icon_path="/missing/paron.svg")
        self.assertEqual(tray._icon_pixmaps, [])
        self.assertEqual(tray._sni_icon_name(), "phone-symbolic")
