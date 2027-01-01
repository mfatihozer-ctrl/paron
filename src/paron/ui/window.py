"""Paron ana penceresi: Pardus 25 native GTK 3.0 kenar çubuğu, cihaz sayacı ve tek tık geçiş."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from paron import APP_ID, APP_NAME
from paron.core.archive_browser import ArchiveBrowser
from paron.core.auto_backup import AutoBackupCoordinator
from paron.core.backup_service import BackupService
from paron.core.ledger import BackupLedger
from paron.core.legacy_importer import LegacyImporter
from paron.core.models import ConnectedDevice, DetectedDevice, DeviceRecord, DeviceSnapshot
from paron.core.paths import resolve_logo_path
from paron.engines.adb_tools import AdbDeviceTools
from paron.engines.kdeconnect_bridge import KdeConnectBridge
from paron.engines.scrcpy_engine import ScrcpySessionManager
from paron.i18n import _
from paron.ui.about_dialog import AboutDialog
from paron.ui.archive_view import ArchiveView
from paron.ui.device_view import DeviceView
from paron.ui.help_dialog import HelpDialog
from paron.ui.mirror_dock import MirrorDockManager
from paron.ui.pairing_dialog import PairingDialog
from paron.ui.preferences_dialog import PreferencesDialog
from paron.ui.theme import install_ui_polish, load_device_icon, load_sharp_logo, make_icon_button
from paron.ui.welcome_tour import WelcomeTourView

if TYPE_CHECKING:
    from paron.ui.app import ParonApplication


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None: w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)
def _dim_label(text: str, **kw: Any) -> Gtk.Label: lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl
def _bold_label(text: str, *, big: bool = False, **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(**kw); esc = GLib.markup_escape_text(text)
    lbl.set_markup(f"<big><b>{esc}</b></big>" if big else f"<b>{esc}</b>"); return lbl
_BRAND_BTN_CSS_INSTALLED = False


def _install_brand_btn_css() -> None:
    global _BRAND_BTN_CSS_INSTALLED
    if _BRAND_BTN_CSS_INSTALLED:
        return
    if (screen := Gdk.Screen.get_default()) is not None:
        provider = Gtk.CssProvider()
        provider.load_from_data(b"button.paron-brand-btn, button.paron-brand-btn.image-button, button.paron-brand-btn.flat { min-width: 22px; min-height: 24px; padding: 2px 2px; margin: 0; }")
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        _BRAND_BTN_CSS_INSTALLED = True


def _icon_btn(icon: str, tip: str, cb: object) -> Gtk.Button:
    btn = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    btn.set_relief(Gtk.ReliefStyle.NONE)
    btn.set_valign(Gtk.Align.CENTER)
    btn.set_tooltip_text(tip)
    if (atk := btn.get_accessible()) is not None:
        atk.set_name(tip)
    btn.get_style_context().add_class("paron-brand-btn")
    btn.connect("clicked", cb)
    return btn
def _apply_window_icon(win: Gtk.Window, logo_path: Path | None) -> None:
    try: win.set_icon_from_file(str(logo_path)) if logo_path else win.set_icon_name(APP_ID)
    except Exception: win.set_icon_name(APP_ID)

_FAKE_HW = frozenset({"kde connect", "kdeconnect", "phone", "paron", "legacyarchive", "legacy archive", "unknown", "android"})

def _clean_hw_text(manufacturer: str, model: str) -> str:
    parts = [p for p in (manufacturer.strip(), model.strip()) if p and p.casefold() not in _FAKE_HW]
    return parts[1] if len(parts) == 2 and parts[0].casefold() in parts[1].casefold() else " ".join(parts)

def _is_legacy_archive(rec: DeviceRecord) -> bool:
    return rec.model.strip().casefold() == "legacyarchive" or any(i.kind == "legacy_archive" for i in rec.identities)


class _DeviceRow(Gtk.ListBoxRow):
    """Sol kenar çubuğundaki tek bir tanınan cihaz satırı."""

    def __init__(self, record: DeviceRecord, connected: ConnectedDevice | None) -> None:
        super().__init__()
        self.device_id = record.id
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        _pad(outer, 8, 10)
        is_tablet = any(t in f"{record.display_name} {record.model}".casefold() for t in ("tablet", "ipad", "tab ", "pad "))
        icon = load_device_icon(connected is not None, is_tablet=is_tablet, size=38)
        icon.set_valign(Gtk.Align.CENTER)
        outer.pack_start(icon, False, False, 0)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        top.pack_start(_bold_label(record.display_name, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), True, True, 0)
        state_lbl = Gtk.Label(label=_("Çevrimiçi") if connected is not None else _("Çevrimdışı"))
        state_lbl.set_valign(Gtk.Align.CENTER)
        state_lbl.get_style_context().add_class("paron-badge-online" if connected is not None else "paron-badge-offline")
        top.pack_end(state_lbl, False, False, 0)
        info.pack_start(top, False, False, 0)
        if (hw := _clean_hw_text(record.manufacturer, record.model)):
            info.pack_start(_dim_label(hw, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), False, False, 0)
        outer.pack_start(info, True, True, 0)
        self.add(outer)


class ParonWindow(Gtk.ApplicationWindow):
    """Pardus 25 native GTK 3.0 Paron ana penceresi."""

    def __init__(
        self, application: ParonApplication, ledger: BackupLedger, backup_service: BackupService,
        archive_browser: ArchiveBrowser, legacy_importer: LegacyImporter, bridge: KdeConnectBridge | None = None,
        scrcpy_manager: ScrcpySessionManager | None = None, adb_tools: AdbDeviceTools | None = None,
    ) -> None:
        super().__init__(application=application, title=APP_NAME)
        install_ui_polish(); _install_brand_btn_css(); self.set_default_size(1200, 880); self._logo_path = resolve_logo_path()
        _apply_window_icon(self, self._logo_path)

        self._app = application
        self._bridge = bridge if bridge is not None else KdeConnectBridge()
        self._scrcpy = scrcpy_manager if scrcpy_manager is not None else ScrcpySessionManager()
        self._snapshot, self._selected_device_id, self._showing_archive = DeviceSnapshot(), None, False
        self._updating_list = self._destroyed = False
        self._pairing_dialog, self._help_dialog, self._about_dialog, self._toast_timer, self._rescan_timer = None, None, None, 0, 0
        self._count_badge = _dim_label(_("{count} cihaz bağlı").format(count=0), xalign=0.0, ellipsize=Pango.EllipsizeMode.END)

        self._build_headerbar()
        self._guest_banner, self._guest_label = self._build_guest_infobar()
        self._device_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self._device_list.get_style_context().add_class("paron-sidebar-list")
        self._device_list.connect("row-selected", self._on_device_row_selected)
        self._device_list.set_placeholder(self._build_empty_list_placeholder())

        self._toast_revealer, self._toast_label = self._build_toast_revealer()
        self._content_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self._device_view = DeviceView(
            self._app.profiles, ledger, backup_service, self._handle_rename, self._handle_forget, self.show_toast,
            bridge=self._bridge, scrcpy_manager=self._scrcpy, adb_tools=adb_tools, on_open_embedded_mirror=self.start_embedded_mirror,
            registry=self._app.registry, on_backup_completed=self._app.auto_mirror.notify_backup_completed,
        )
        self._auto_backup = AutoBackupCoordinator(
            self._app.profiles, backup_service, bridge=self._bridge,
            on_event=self._on_auto_backup_event, is_device_busy=self._device_view.is_backup_busy,
        )
        self._archive_view = ArchiveView(
            archive_browser, legacy_importer, ledger, self._app.registry, self._bridge,
            on_toast=self.show_toast, profiles=self._app.profiles, auto_mirror=self._app.auto_mirror,
        )
        for page, name in ((self._build_welcome_page(), "welcome"), (self._device_view, "device"), (self._archive_view, "archive")):
            page.show_all(); self._content_stack.add_named(page, name)

        self._top_bar_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
        self._device_view.mirror_toggle_btn.connect("toggled", self._on_mirror_toggle_btn)
        self._mirror_dock = MirrorDockManager(
            self._app.profiles, self._device_view.mirror_toggle_btn, lambda: self._selected_device_id,
            on_toast=self.show_toast, logo_path=self._logo_path, top_bar_group=self._top_bar_group,
            on_connect_wireless_adb=self._device_view.open_wireless_adb_dialog,
        )

        right_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, hexpand=True)
        right_area.pack_start(self._toast_revealer, False, False, 0); right_area.pack_start(self._content_stack, True, True, 0)
        self._main_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        for w, exp in ((self._build_sidebar(), False), (Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False),
                       (right_area, True), (self._mirror_dock.separator, False)):
            self._main_box.pack_start(w, exp, exp, 0)
        self._main_box.pack_end(self._mirror_dock.stack, False, False, 0)
        for w in (self._brand_bar, self._device_view.top_bar): self._top_bar_group.add_widget(w)
        self.add(self._main_box)
        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._app.on_window_delete_event); self.connect("destroy", self._on_destroy)

    @property
    def selected_device_id(self) -> str | None:
        """Seçili tanınan cihazın kimliğini döner."""
        return self._selected_device_id

    def _on_rescan_clicked(self) -> None:
        self._bridge.force_refresh(); self._app.trigger_rescan()
        if self._rescan_timer: GLib.source_remove(self._rescan_timer)
        self._rescan_timer = GLib.timeout_add(2500, self._on_followup_rescan)
    def _on_followup_rescan(self) -> bool:
        self._rescan_timer = 0; self._app.trigger_rescan(); return GLib.SOURCE_REMOVE

    def _build_headerbar(self) -> None:
        self.set_titlebar(Gtk.HeaderBar(show_close_button=True, title=APP_NAME))

    def _build_guest_infobar(self) -> tuple[Gtk.Box, Gtk.Label]:
        bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=6, hexpand=False,
            margin_start=8, margin_end=8, margin_top=6, margin_bottom=4,
        )
        bar.get_style_context().add_class("paron-pill")
        lbl = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=18)
        pair_btn = Gtk.Button(label=_("Eşleştir"), valign=Gtk.Align.CENTER)
        pair_btn.connect("clicked", lambda _b: self.open_pairing_dialog())
        bar.pack_start(lbl, True, True, 0)
        bar.pack_end(pair_btn, False, False, 0)
        lbl.show()
        pair_btn.show()
        bar.set_no_show_all(True)
        bar.hide()
        return bar, lbl

    def _build_empty_list_placeholder(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER); _pad(box, 20, 14)
        icon = Gtk.Image.new_from_icon_name("phone-symbolic", Gtk.IconSize.DIALOG); icon.set_pixel_size(36)
        desc = _dim_label(_("Yeni cihaz eklemek için '+' düğmesini kullanın."), wrap=True, justify=Gtk.Justification.CENTER)
        for w in (icon, _bold_label(_("Tanınan Cihaz Yok")), desc): box.pack_start(w, False, False, 0)
        box.show_all(); return box

    def _build_sidebar(self) -> Gtk.Box:
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, hexpand=False); sidebar.set_size_request(256, -1)
        sidebar.get_style_context().add_class("sidebar")
        brand = self._brand_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2, hexpand=False); _pad(brand, 10, 6)
        brand_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, valign=Gtk.Align.CENTER)
        brand_info.pack_start(_bold_label(APP_NAME, big=True, xalign=0.0), False, False, 0)
        brand_info.pack_start(self._count_badge, False, False, 0)
        brand_home = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        brand_home.pack_start(load_sharp_logo(self._logo_path, 34, self.get_scale_factor()), False, False, 0)
        brand_home.pack_start(brand_info, True, True, 0)
        brand_event = Gtk.EventBox(visible_window=False, hexpand=False)
        brand_event.set_tooltip_text(_("Karşılama Ekranına Dön"))
        brand_event.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        brand_event.connect("button-press-event", self._on_brand_press)
        brand_event.connect("enter-notify-event", lambda w, _e: self._set_brand_cursor(w, "pointer"))
        brand_event.connect("leave-notify-event", lambda w, _e: self._set_brand_cursor(w, None))
        brand_event.add(brand_home)
        brand.pack_start(brand_event, True, True, 0)
        brand.pack_end(_icon_btn("preferences-system-symbolic", _("Genel Tercihler"), lambda _b: self.open_preferences_dialog()), False, False, 0)
        brand.pack_end(_icon_btn("view-refresh-symbolic", _("Cihazları Yeniden Tara"), lambda _b: self._on_rescan_clicked()), False, False, 0)
        brand.pack_end(_icon_btn("help-browser-symbolic", _("Yardım ve Kullanım Rehberi (F1)"), lambda _b: self.open_help_dialog()), False, False, 0)
        brand.pack_end(_icon_btn("emblem-important-symbolic", _("Paron Hakkında"), lambda _b: self.open_about_dialog()), False, False, 0)
        title_lbl = _bold_label(_("Tanınan Cihazlar"), xalign=0.0); _pad(title_lbl, 9, 12)
        if (atk := self._device_list.get_accessible()) is not None:
            atk.set_name(_("Tanınan Cihazlar"))
        scrolled = Gtk.ScrolledWindow(hexpand=False); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC); scrolled.add(self._device_list)
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6); _pad(footer, 6, 8)
        for label, icon, cb in ((_("Arşiv ve Tekilleştirme"), "folder-saved-search-symbolic", lambda _b: self.open_archive_view()),
                                (_("Yeni Cihaz Ekle"), "list-add-symbolic", lambda _b: self.open_pairing_dialog())):
            footer.pack_start(make_icon_button(label, icon, cb), False, False, 0)
        for w, exp in ((brand, False), (Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False),
                       (title_lbl, False), (Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False),
                       (self._guest_banner, False), (scrolled, True), (Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False), (footer, False)):
            sidebar.pack_start(w, exp, exp, 0)
        return sidebar

    def _build_toast_revealer(self) -> tuple[Gtk.Revealer, Gtk.Label]:
        revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        bar, lbl = Gtk.InfoBar(message_type=Gtk.MessageType.INFO, show_close_button=True), Gtk.Label(xalign=0.0, wrap=True)
        bar.get_content_area().pack_start(lbl, True, True, 0); bar.connect("response", lambda _b, _r: revealer.set_reveal_child(False))
        revealer.add(bar); return revealer, lbl

    def _build_welcome_page(self) -> Gtk.Widget:
        return WelcomeTourView(
            self._logo_path,
            on_add_device=self.open_pairing_dialog,
            on_rescan=self._on_rescan_clicked,
            on_open_archive=self.open_archive_view,
        )

    def update_snapshot(self, snapshot: DeviceSnapshot) -> None:
        """Güncel `DeviceSnapshot` verisini sol liste, sayaç, bilgi bandı ve sağ panele yansıtır."""
        self._snapshot = snapshot; count = snapshot.connected_count
        self._count_badge.set_text(_("{count} cihaz bağlı").format(count=count))
        ctx = self._count_badge.get_style_context()
        ctx.remove_class("dim-label") if count > 0 else ctx.add_class("dim-label")
        if (guest_count := len(snapshot.guest_detected)) > 0:
            self._guest_label.set_text(_("{count} yeni cihaz algılandı").format(count=guest_count)); self._guest_banner.show()
        else:
            self._guest_banner.hide()
        if self._pairing_dialog is not None: self._pairing_dialog.update_guests(snapshot.guest_detected)
        self._archive_view.update_snapshot(snapshot); self._rebuild_device_list(snapshot)
        self._auto_backup.on_snapshot(snapshot)

    def _all_trusted_entries(self) -> list[tuple[DeviceRecord, ConnectedDevice | None]]:
        entries = [(c.device, c) for c in self._snapshot.trusted_connected] + [(r, None) for r in self._snapshot.trusted_offline]
        return [(r, c) for r, c in entries if not _is_legacy_archive(r)]

    def _rebuild_device_list(self, _snapshot: DeviceSnapshot) -> None:
        self._updating_list = True
        try:
            for child in self._device_list.get_children(): self._device_list.remove(child)
            row_to_select: _DeviceRow | None = None
            for record, conn in self._all_trusted_entries():
                row = _DeviceRow(record, conn); row.show_all(); self._device_list.add(row)
                if record.id == self._selected_device_id: row_to_select = row
            self._device_list.select_row(row_to_select) if row_to_select is not None else setattr(self, "_selected_device_id", None)
        finally:
            self._updating_list = False
        self._sync_right_panel()

    def _on_device_row_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if self._updating_list: return
        self._showing_archive, self._selected_device_id = (False, row.device_id) if isinstance(row, _DeviceRow) else (self._showing_archive, None)
        self._sync_right_panel()

    def _sync_right_panel(self) -> None:
        if self._selected_device_id:
            for record, conn in self._all_trusted_entries():
                if record.id == self._selected_device_id:
                    self._device_view.show_device(record, conn)
                    self._content_stack.set_visible_child_name("device")
                    self._mirror_dock.set_active_device(record, conn.detected if conn is not None else None)
                    return
        self._selected_device_id = None
        self._content_stack.set_visible_child_name("archive" if self._showing_archive else "welcome")
        self._mirror_dock.set_active_device(None, None)

    def _on_brand_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 1:
            self.show_welcome_view()
            return True
        return False

    def _set_brand_cursor(self, widget: Gtk.Widget, name: str | None) -> bool:
        if (win := widget.get_window()) is not None:
            win.set_cursor(Gdk.Cursor.new_from_name(win.get_display(), name) if name else None)
        return False

    def show_welcome_view(self) -> None:
        """Sol cihaz seçimini temizleyip sağ paneli Karşılama ekranına döndürür."""
        self._showing_archive, self._updating_list, self._selected_device_id = False, True, None
        try: self._device_list.unselect_all()
        finally: self._updating_list = False
        self._content_stack.set_visible_child_name("welcome")
        self._mirror_dock.set_active_device(None, None)

    def open_archive_view(self) -> None:
        """Sol cihaz seçimini temizleyip sağ paneli Merkezi Arşiv görünümüne geçirir."""
        self._showing_archive, self._updating_list, self._selected_device_id = True, True, None
        try: self._device_list.unselect_all()
        finally: self._updating_list = False
        self._archive_view.refresh_data(); self._content_stack.set_visible_child_name("archive")
        self._mirror_dock.set_active_device(None, None)

    def select_device(self, device_id: str) -> None:
        """Verilen cihaz kimliğini listede seçip sağ paneli açar."""
        self._showing_archive, self._selected_device_id = False, device_id; self._rebuild_device_list(self._snapshot)

    def open_pairing_dialog(self) -> None:
        """Misafir cihaz eşleştirme diyalogunu açar."""
        if self._pairing_dialog is not None: self._pairing_dialog.present(); return
        trusted = [r for r in (self._app.registry.list_trusted_devices() if self._app.registry is not None else []) if not _is_legacy_archive(r)]
        dlg = PairingDialog(self._snapshot.guest_detected, self._on_rescan_clicked, self._handle_pair, parent=self, bridge=self._bridge, registry=self._app.registry, trusted_devices=trusted, on_attach=self._handle_attach)
        dlg.connect("destroy", lambda _d: setattr(self, "_pairing_dialog", None))
        self._pairing_dialog = dlg; dlg.show_all(); dlg.present()

    def _handle_attach(self, device_id: str, detected: DetectedDevice) -> None:
        if (record := self._app.attach_device_identities(device_id, detected)) is not None:
            self.select_device(record.id); self.show_toast(_("Yeni kanal kimliği '{name}' cihazına bağlandı.").format(name=record.display_name))

    def open_preferences_dialog(self) -> None:
        """Genel Uygulama ve Varsayılan Cihaz Şablonu diyalogunu açar."""
        dlg = PreferencesDialog(self._app.profiles, self._sync_right_panel, self._app.on_preferences_updated, parent=self); dlg.show_all(); dlg.present()

    def open_help_dialog(self) -> None:
        """Aramalı Paron Yardım Merkezi penceresini açar veya öne getirir."""
        if self._help_dialog is not None:
            self._help_dialog.present()
            return
        dlg = HelpDialog(parent=self)
        dlg.connect("destroy", lambda _d: setattr(self, "_help_dialog", None))
        self._help_dialog = dlg
        dlg.show_all()
        dlg.present()

    def open_about_dialog(self) -> None:
        """Tam künyeli Paron Hakkında penceresini açar veya öne getirir."""
        if self._about_dialog is not None:
            self._about_dialog.present()
            return
        dlg = AboutDialog(logo_path=self._logo_path, parent=self)
        dlg.connect("destroy", lambda _d: setattr(self, "_about_dialog", None))
        self._about_dialog = dlg
        dlg.show_all()
        dlg.present()

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_F1:
            self.open_help_dialog()
            return True
        if event.keyval == Gdk.KEY_F5:
            self._on_rescan_clicked()
            return True
        if (event.state & Gdk.ModifierType.CONTROL_MASK) and event.keyval == Gdk.KEY_comma:
            self.open_preferences_dialog()
            return True
        return False

    def _handle_pair(self, detected: object, display_name: str) -> None:
        if (record := self._app.pair_device(detected, display_name)) is not None:  # type: ignore[arg-type]
            self.select_device(record.id); self.show_toast(_("'{name}' tanınan cihazlara eklendi.").format(name=record.display_name))

    def _handle_rename(self, device_id: str, new_name: str) -> None:
        if self._app.rename_device(device_id, new_name): self.show_toast(_("Cihaz adı '{name}' olarak güncellendi.").format(name=new_name))

    def _handle_forget(self, device_id: str) -> None:
        if self._app.forget_device(device_id):
            self._mirror_dock.stop_device(device_id)
            if self._selected_device_id == device_id: self._selected_device_id = None
            self.show_toast(_("Cihaz tanınan cihazlardan kaldırıldı."))

    def show_toast(self, message: str) -> None:
        """Pencere üstünde kısa süreli bilgi bandı gösterir."""
        self._toast_label.set_text(message); self._toast_revealer.set_reveal_child(True)
        if self._toast_timer: GLib.source_remove(self._toast_timer)
        self._toast_timer = GLib.timeout_add_seconds(4, self._hide_toast)
    def _hide_toast(self) -> bool:
        self._toast_timer = 0; self._toast_revealer.set_reveal_child(False); return GLib.SOURCE_REMOVE

    def start_embedded_mirror(self, device: DeviceRecord, serial: str) -> None:
        """Sağdaki 3. sütunda seçili cihaza özel entegre telefon ekran yansıtmasını başlatır."""
        self._mirror_dock.open_mirror(device, serial)

    def _on_mirror_toggle_btn(self, btn: Gtk.ToggleButton) -> None:
        self._mirror_dock.on_toggle_button(btn.get_active())

    def stop_mirror_if_running(self) -> None:
        """Pencere/uygulama kapanışında tüm aktif gömülü yansıtmaları güvenle durdurur."""
        self._mirror_dock.stop_all()

    def refresh_auto_mirror(self) -> None:
        """Otomatik aynalama kartı ve arşiv alt çubuğu durumunu yeniler."""
        if not self._destroyed:
            self._archive_view.refresh_mirror_state()

    def _on_auto_backup_event(self, event: str, device: DeviceRecord, transport: str, summary: Any) -> None:
        if not self._destroyed and event == "finished" and summary is not None and getattr(summary, "status", "") == "completed":
            self._app.auto_mirror.notify_backup_completed()
        GLib.idle_add(self._handle_auto_backup_ui, event, device, transport, summary)

    def _handle_auto_backup_ui(self, event: str, device: DeviceRecord, transport: str, summary: Any) -> bool:
        if self._destroyed: return GLib.SOURCE_REMOVE
        if event == "started":
            self.show_toast(_("{name}: Otomatik yedekleme başladı ({transport})...").format(name=device.display_name, transport=transport.upper()))
        elif event == "finished":
            self._device_view.refresh_backup_history()
            if summary is None or getattr(summary, "status", "") == "failed":
                msg = _("{name}: Otomatik yedekleme başarısız oldu.").format(name=device.display_name)
            else:
                state = _("iptal edildi") if getattr(summary, "status", "") == "cancelled" else _("tamamlandı")
                msg = _("{name}: Otomatik yedekleme {state} ({copied} kopyalandı, {skipped} atlandı, {errors} hata).").format(
                    name=device.display_name, state=state, copied=summary.copied_count, skipped=summary.skipped_count, errors=summary.error_count)
            self.show_toast(msg)
        return GLib.SOURCE_REMOVE

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True; self._auto_backup.cancel_all(); self.stop_mirror_if_running()
        if self._help_dialog is not None:
            self._help_dialog.destroy()
            self._help_dialog = None
        if self._about_dialog is not None:
            self._about_dialog.destroy()
            self._about_dialog = None
        for attr in ("_toast_timer", "_rescan_timer"):
            if (tid := getattr(self, attr)): GLib.source_remove(tid); setattr(self, attr, 0)
