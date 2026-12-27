"""Gio.DBus tabanlı saf StatusNotifierItem (SNI) ve dbusmenu sistem tepsisi adaptörü."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

from paron.core.paths import resolve_logo_path

try:
    from paron.i18n import _
except ImportError:  # pragma: no cover - bağımsız test yedeği
    def _(text: str) -> str:
        return text

logger = logging.getLogger(__name__)

_SNI_PATH = "/StatusNotifierItem"
_SNI_IFACE = "org.kde.StatusNotifierItem"
_MENU_PATH = "/MenuBar"
_MENU_IFACE = "com.canonical.dbusmenu"
_WATCHER_NAME = "org.kde.StatusNotifierWatcher"
_WATCHER_PATH = "/StatusNotifierWatcher"

_ITEM_SHOW = 1
_ITEM_STATUS = 2
_ITEM_SEP_TOP = 3
_ITEM_SEP_BOTTOM = 4
_ITEM_QUIT = 5
_DEVICE_ITEM_BASE = 100

_SNI_XML = """<node><interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/><property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/><property name="IconName" type="s" access="read"/><property name="IconPixmap" type="a(iiay)" access="read"/>
  <property name="OverlayIconName" type="s" access="read"/><property name="AttentionIconName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/><property name="Menu" type="o" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/><property name="WindowId" type="u" access="read"/>
  <method name="Activate"><arg type="i" name="x" direction="in"/><arg type="i" name="y" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" name="x" direction="in"/><arg type="i" name="y" direction="in"/></method>
  <method name="ContextMenu"><arg type="i" name="x" direction="in"/><arg type="i" name="y" direction="in"/></method>
  <method name="Scroll"><arg type="i" name="delta" direction="in"/><arg type="s" name="orientation" direction="in"/></method>
  <signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewStatus"><arg type="s" name="status"/></signal><signal name="NewToolTip"/>
</interface></node>"""

_DBUSMENU_XML = """<node><interface name="com.canonical.dbusmenu">
  <property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout"><arg type="i" name="parentId" direction="in"/><arg type="i" name="recursionDepth" direction="in"/><arg type="as" name="propertyNames" direction="in"/><arg type="u" name="revision" direction="out"/><arg type="(ia{sv}av)" name="layout" direction="out"/></method>
  <method name="GetGroupProperties"><arg type="ai" name="ids" direction="in"/><arg type="as" name="propertyNames" direction="in"/><arg type="a(ia{sv})" name="properties" direction="out"/></method>
  <method name="GetProperty"><arg type="i" name="id" direction="in"/><arg type="s" name="name" direction="in"/><arg type="v" name="value" direction="out"/></method>
  <method name="Event"><arg type="i" name="id" direction="in"/><arg type="s" name="eventId" direction="in"/><arg type="v" name="data" direction="in"/><arg type="u" name="timestamp" direction="in"/></method>
  <method name="EventGroup"><arg type="a(isvu)" name="events" direction="in"/><arg type="ai" name="idErrors" direction="out"/></method>
  <method name="AboutToShow"><arg type="i" name="id" direction="in"/><arg type="b" name="needUpdate" direction="out"/></method>
  <method name="AboutToShowGroup"><arg type="ai" name="ids" direction="in"/><arg type="ai" name="updatesNeeded" direction="out"/><arg type="ai" name="idErrors" direction="out"/></method>
  <signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})" name="updatedProps"/><arg type="a(ias)" name="removedProps"/></signal>
  <signal name="LayoutUpdated"><arg type="u" name="revision"/><arg type="i" name="parent"/></signal>
  <signal name="ItemActivationRequested"><arg type="i" name="id"/><arg type="u" name="timestamp"/></signal>
</interface></node>"""


def render_icon_pixmap(icon_path: Path, size: int) -> tuple[int, int, bytes] | None:
    """SVG/ikon dosyasını SNI `IconPixmap` için ARGB32 network-byte-order baytlarına dönüştürür."""
    if not icon_path.is_file():
        return None
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon_path), size, size, True)
        if pixbuf is None:
            return None
        if not pixbuf.get_has_alpha():
            pixbuf = pixbuf.add_alpha(False, 0, 0, 0)
        width, height, rowstride = pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_rowstride()
        if width <= 0 or height <= 0 or pixbuf.get_n_channels() != 4:
            return None
        pixels = pixbuf.get_pixels()
        row_bytes = width * 4
        out = bytearray(height * row_bytes)
        for y in range(height):
            src_off = y * rowstride
            dst_off = y * row_bytes
            row = pixels[src_off : src_off + row_bytes]
            out[dst_off : dst_off + row_bytes : 4] = row[3::4]
            out[dst_off + 1 : dst_off + row_bytes : 4] = row[0::4]
            out[dst_off + 2 : dst_off + row_bytes : 4] = row[1::4]
            out[dst_off + 3 : dst_off + row_bytes : 4] = row[2::4]
        return (width, height, bytes(out))
    except Exception:
        logger.debug("Tepsi ikonu pixmap olarak yüklenemedi: %s (%dpx)", icon_path, size, exc_info=True)
        return None


def _menu_item(label: str, enabled: bool = True) -> dict[str, GLib.Variant]:
    return {
        "type": GLib.Variant("s", "standard"),
        "label": GLib.Variant("s", label),
        "enabled": GLib.Variant("b", enabled),
        "visible": GLib.Variant("b", True),
    }


def _menu_sep() -> dict[str, GLib.Variant]:
    return {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}


class StatusNotifierTray:
    """GTK 3 gerektirmeyen saf `Gio.DBus` StatusNotifierItem sistem tepsisi adaptörü."""

    def __init__(
        self,
        app_id: str = "org.paron.App",
        on_show: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
        on_select_device: Callable[[str], None] | None = None,
        icon_name: str | None = None,
        icon_path: Path | str | None = None,
    ) -> None:
        self._app_id = app_id
        self._icon_name = icon_name or "phone-symbolic"
        resolved_icon = Path(icon_path) if icon_path is not None else resolve_logo_path()
        self._icon_pixmaps: list[tuple[int, int, bytes]] = []
        if resolved_icon is not None:
            for size in (24, 48):
                pixmap = render_icon_pixmap(resolved_icon, size)
                if pixmap is not None:
                    self._icon_pixmaps.append(pixmap)

        self._on_show = on_show
        self._on_quit = on_quit
        self._on_select_device = on_select_device

        self.available: bool = False
        self._bus: Gio.DBusConnection | None = None
        self._sni_reg_id: int = 0
        self._menu_reg_id: int = 0

        self._connected_count: int = 0
        self._connected_devices: list[tuple[str, str]] = []
        self._title: str = "Paron"
        self._tooltip_description: str = _("Bağlı Cihaz: {count}").format(count=0)
        self._revision: int = 1
        self._menu_order: list[int] = []
        self._menu_props: dict[int, dict[str, GLib.Variant]] = {}
        self._device_id_map: dict[int, str] = {}
        self._rebuild_menu()

    def _sni_icon_name(self) -> str:
        return "" if self._icon_pixmaps else self._icon_name

    def _rebuild_menu(self) -> None:
        order: list[int] = [_ITEM_SHOW, _ITEM_STATUS, _ITEM_SEP_TOP]
        props: dict[int, dict[str, GLib.Variant]] = {
            0: {"children-display": GLib.Variant("s", "submenu")},
            _ITEM_SHOW: _menu_item(_("Paron Penceresini Aç")),
            _ITEM_STATUS: _menu_item(_("Bağlı Cihaz: {count}").format(count=self._connected_count), enabled=False),
            _ITEM_SEP_TOP: _menu_sep(),
        }
        device_map: dict[int, str] = {}

        for idx, (device_id, device_name) in enumerate(self._connected_devices):
            item_id = _DEVICE_ITEM_BASE + idx
            order.append(item_id)
            device_map[item_id] = device_id
            props[item_id] = _menu_item(device_name or device_id)

        if self._connected_devices:
            order.append(_ITEM_SEP_BOTTOM)
            props[_ITEM_SEP_BOTTOM] = _menu_sep()

        order.append(_ITEM_QUIT)
        props[_ITEM_QUIT] = _menu_item(_("Çıkış"))

        self._menu_order = order
        self._menu_props = props
        self._device_id_map = device_map

    def start(self) -> bool:
        """Session D-Bus üzerinde SNI ve dbusmenu nesnelerini yayınlayıp kaydeder."""
        if self.available and self._bus is not None:
            return True
        self.stop()

        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            sni_info = Gio.DBusNodeInfo.new_for_xml(_SNI_XML)
            menu_info = Gio.DBusNodeInfo.new_for_xml(_DBUSMENU_XML)

            self._bus = bus
            self._sni_reg_id = bus.register_object(
                _SNI_PATH, sni_info.interfaces[0],
                self._on_sni_method_call, self._on_sni_get_property, None,
            )
            self._menu_reg_id = bus.register_object(
                _MENU_PATH, menu_info.interfaces[0],
                self._on_menu_method_call, self._on_menu_get_property, None,
            )

            unique_name = bus.get_unique_name() or self._app_id
            bus.call_sync(
                _WATCHER_NAME, _WATCHER_PATH, _WATCHER_NAME, "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (unique_name,)), None, Gio.DBusCallFlags.NONE, 1500, None,
            )
            self.available = True
            return True
        except Exception:
            logger.debug("StatusNotifierWatcher kullanılamıyor; sistem tepsisi devre dışı.", exc_info=True)
            self.stop()
            return False

    def stop(self) -> None:
        """D-Bus nesne kayıtlarını temizce kaldırır."""
        bus = self._bus
        if bus is not None:
            for reg_id in (self._sni_reg_id, self._menu_reg_id):
                if reg_id:
                    try:
                        bus.unregister_object(reg_id)
                    except Exception:
                        pass
        self._sni_reg_id = self._menu_reg_id = 0
        self._bus = None
        self.available = False

    def update_state(self, connected_count: int, connected_devices: Sequence[tuple[str, str]]) -> None:
        """Bağlı cihaz sayacını, tooltip'i ve tepsi menüsünü günceller."""
        self._connected_count = max(0, int(connected_count))
        self._connected_devices = list(connected_devices)
        self._title = f"Paron ({self._connected_count})" if self._connected_count > 0 else "Paron"
        self._tooltip_description = _("Bağlı Cihaz: {count}").format(count=self._connected_count)
        self._revision += 1
        self._rebuild_menu()

        if self._bus is None or not self.available:
            return
        try:
            self._bus.emit_signal(None, _SNI_PATH, _SNI_IFACE, "NewTitle", None)
            self._bus.emit_signal(None, _SNI_PATH, _SNI_IFACE, "NewToolTip", None)
            self._bus.emit_signal(
                None, _MENU_PATH, _MENU_IFACE, "LayoutUpdated", GLib.Variant("(ui)", (self._revision, 0))
            )
        except Exception:
            logger.debug("Tepsi D-Bus güncelleme sinyali gönderilemedi.", exc_info=True)

    def _dispatch_menu_click(self, item_id: int) -> None:
        if item_id == _ITEM_SHOW and self._on_show is not None:
            self._on_show()
        elif item_id == _ITEM_QUIT and self._on_quit is not None:
            self._on_quit()
        elif item_id in self._device_id_map and self._on_select_device is not None:
            self._on_select_device(self._device_id_map[item_id])

    def _on_sni_get_property(
        self, _conn: Gio.DBusConnection, _sender: str, _path: str, _iface: str, prop: str
    ) -> GLib.Variant | None:
        icon_name = self._sni_icon_name()
        builders: dict[str, tuple[str, Any]] = {
            "Category": ("s", "ApplicationStatus"),
            "Id": ("s", self._app_id),
            "Title": ("s", self._title),
            "Status": ("s", "Active"),
            "IconName": ("s", icon_name),
            "IconPixmap": ("a(iiay)", self._icon_pixmaps),
            "OverlayIconName": ("s", ""),
            "AttentionIconName": ("s", ""),
            "ToolTip": ("(sa(iiay)ss)", (icon_name, self._icon_pixmaps, self._title, self._tooltip_description)),
            "Menu": ("o", _MENU_PATH),
            "ItemIsMenu": ("b", False),
            "WindowId": ("u", 0),
        }
        spec = builders.get(prop)
        return GLib.Variant(spec[0], spec[1]) if spec is not None else None

    def _on_sni_method_call(
        self, _conn: Gio.DBusConnection, _sender: str, _path: str, _iface: str,
        method: str, _params: GLib.Variant, invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method in ("Activate", "SecondaryActivate"):
            if self._on_show is not None:
                self._on_show()
            invocation.return_value(None)
        elif method in ("ContextMenu", "Scroll"):
            invocation.return_value(None)
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", f"Bilinmeyen metot: {method}")

    def _on_menu_get_property(
        self, _conn: Gio.DBusConnection, _sender: str, _path: str, _iface: str, prop: str
    ) -> GLib.Variant | None:
        return {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", []),
        }.get(prop)

    def _filter_props(self, item_id: int, prop_names: Sequence[str]) -> dict[str, GLib.Variant]:
        raw = self._menu_props.get(item_id, {})
        if not prop_names:
            return dict(raw)
        wanted = set(prop_names)
        return {k: v for k, v in raw.items() if k in wanted}

    def _build_layout_node(self, parent_id: int, depth: int, prop_names: Sequence[str]) -> tuple[Any, ...]:
        props = self._filter_props(parent_id, prop_names)
        children: list[GLib.Variant] = []
        if parent_id == 0 and depth != 0:
            for item_id in self._menu_order:
                children.append(GLib.Variant("(ia{sv}av)", (item_id, self._filter_props(item_id, prop_names), [])))
        return (parent_id, props, children)

    def _on_menu_method_call(
        self, _conn: Gio.DBusConnection, _sender: str, _path: str, _iface: str,
        method: str, params: GLib.Variant, invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method == "GetLayout":
            parent_id, depth, prop_names = params.unpack()
            layout = self._build_layout_node(parent_id, depth, prop_names)
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, layout)))
        elif method == "GetGroupProperties":
            ids, prop_names = params.unpack()
            res = [(i, self._filter_props(i, prop_names)) for i in ids if i in self._menu_props]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
        elif method == "GetProperty":
            item_id, name = params.unpack()
            val = self._menu_props.get(item_id, {}).get(name)
            if val is None:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", f"Özellik yok: {item_id}.{name}")
            else:
                invocation.return_value(GLib.Variant("(v)", (val,)))
        elif method == "Event":
            item_id, event_id, _data, _ts = params.unpack()
            if event_id == "clicked":
                self._dispatch_menu_click(item_id)
            invocation.return_value(None)
        elif method == "EventGroup":
            for item_id, event_id, _data, _ts in params.unpack()[0]:
                if event_id == "clicked":
                    self._dispatch_menu_click(item_id)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", f"Bilinmeyen metot: {method}")
