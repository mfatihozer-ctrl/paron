"""Pardus 25 native GTK 3.0 önizlemeli, çoklu seçimli ve bağlam menülü Arşiv Gezgini sekmesi."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
import subprocess
import threading
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

from paron.core.archive_browser import ArchiveBrowser, ArchiveItem, ArchiveQuery
from paron.core.registry import DeviceRegistry
from paron.i18n import _
from paron.ui.dedup_tab import _bold, _dim, _fmt_bytes, _pad
from paron.ui.theme import make_icon_button

_THUMB_SIZE, _THUMB_CACHE_MAX = 44, 300
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"})
_EXT_ICONS: tuple[tuple[frozenset[str], str], ...] = (
    (_IMAGE_EXTS, "image-x-generic-symbolic"),
    (frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm", ".3gp", ".m4v"}), "video-x-generic-symbolic"),
    (frozenset({".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus"}), "audio-x-generic-symbolic"),
    (frozenset({".pdf", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp", ".rtf", ".csv"}), "x-office-document-symbolic"),
)
_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("camera", _("Kamera")), ("screenshot", _("Ekran Görüntüsü")), ("whatsapp", _("WhatsApp")), ("telegram", _("Telegram")),
    ("recording", _("Ses Kaydı")), ("download", _("İndirilenler")), ("document", _("Belgeler")), ("other", _("Diğer")),
)
_CATEGORY_MAP = dict(_CATEGORIES)


def _fmt_ts(raw: str | None) -> str:
    try: return datetime.fromisoformat(raw).astimezone().strftime("%d.%m.%Y %H:%M") if raw else _("Bilinmiyor")
    except ValueError: return raw or _("Bilinmiyor")


def _box(horiz: bool = False, spacing: int = 8, tb: int = 0, lr: int = 0) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL if horiz else Gtk.Orientation.VERTICAL, spacing=spacing)
    if tb or lr: _pad(b, tb, lr)
    return b


def _frame_wrap(child: Gtk.Widget) -> Gtk.Frame:
    f = Gtk.Frame(); f.get_style_context().add_class("paron-card"); f.add(child); return f


def _sep_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _d: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.show(); row.set_header(sep)


def _icon_for_item(item: ArchiveItem) -> str:
    if not item.exists_on_disk: return "dialog-warning-symbolic"
    ext = Path(item.local_path).suffix.lower()
    return next((icon for exts, icon in _EXT_ICONS if ext in exts), "text-x-generic-symbolic")


class ArchiveBrowserTab(Gtk.Box):
    """Önizlemeli, çoklu seçim ve sağ tık bağlam menüsü destekli Arşiv Gezgini sekmesi."""

    def __init__(
        self, browser: ArchiveBrowser, registry: DeviceRegistry, bridge: Any = None,
        on_toast: Callable[[str], None] | None = None, on_mirror_clicked: Callable[[], None] | None = None,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        _pad(self, 12, 16)
        self._browser, self._registry, self._bridge = browser, registry, bridge
        self._on_toast, self._on_mirror_clicked, self._on_changed = on_toast, on_mirror_clicked, on_changed
        self._wifi_targets: list[tuple[str, str]] = []; self._items: list[ArchiveItem] = []
        self._row_checks: dict[int, Gtk.CheckButton] = {}; self._selected_ids: set[int] = set()
        self._thumb_cache: OrderedDict[str, GdkPixbuf.Pixbuf] = OrderedDict()
        self._thumb_gen = 0; self._toggling_bulk = self._destroyed = False
        self._delete_dlg: Gtk.MessageDialog | None = None; self._ctx_menu: Gtk.Menu | None = None
        self._build_ui(); self.connect("destroy", self._on_destroy)

    def _build_ui(self) -> None:
        self._analytics_lbl = _bold(_("Toplam: 0 dosya • 0 B • Boşaltılan: 0"), xalign=0.0, wrap=True)
        sum_box = _box(False, 0, 8, 12); sum_box.pack_start(self._analytics_lbl, False, False, 0)
        self.pack_start(_frame_wrap(sum_box), False, False, 0)

        filters = _box(True, 8)
        self._device_combo, self._cat_combo = Gtk.ComboBoxText(), Gtk.ComboBoxText()
        self._cat_combo.append("__all__", _("Tüm Kategoriler"))
        for key, label in _CATEGORIES: self._cat_combo.append(key, label)
        self._cat_combo.set_active_id("__all__")
        self._search_entry = Gtk.SearchEntry(placeholder_text=_("Dosya veya klasör ara..."))
        self._search_entry.connect("activate", lambda _e: self._run_search())
        search_btn = make_icon_button(_("Ara/Yenile"), "edit-find-symbolic", lambda _b: self._run_search())
        for w, exp in ((self._device_combo, False), (self._cat_combo, False), (self._search_entry, True), (search_btn, False)):
            filters.pack_start(w, exp, exp, 0)
        self.pack_start(filters, False, False, 0)

        bulk = _box(True, 8)
        self._select_all_btn = make_icon_button(_("Tümünü Seç"), "edit-select-all-symbolic", lambda _b: self._set_all_selected(True))
        self._clear_sel_btn = make_icon_button(_("Seçimi Temizle"), "edit-clear-symbolic", lambda _b: self._set_all_selected(False))
        self._send_sel_btn = make_icon_button(_("Seçilenleri Telefona Gönder"), "document-send-symbolic", lambda _b: self._run_on_selected(self._send_items_async))
        self._delete_sel_btn = make_icon_button(_("Seçilenleri Sil"), "user-trash-symbolic", lambda _b: self._run_on_selected(self._confirm_delete))
        self._selection_lbl = _dim("", xalign=1.0)
        for btn in (self._select_all_btn, self._clear_sel_btn, self._send_sel_btn, self._delete_sel_btn):
            bulk.pack_start(btn, False, False, 0)
        bulk.pack_end(self._selection_lbl, False, False, 0); self.pack_start(bulk, False, False, 0)

        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._results_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._results_list.get_style_context().add_class("paron-card"); self._results_list.set_header_func(_sep_header, None)
        scrolled.add(_frame_wrap(self._results_list)); self.pack_start(scrolled, True, True, 0)

        mirror_bar = _box(True, 10)
        self._mirror_btn = make_icon_button(_("Harici Diske / NAS'a Aynala"), "drive-harddisk-symbolic",
                                            lambda _b: self._on_mirror_clicked() if self._on_mirror_clicked else None)
        self._mirror_lbl = _dim(_("Arşivi harici USB disk veya bağlı NAS klasörüne artımlı kopyalayın."), xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        mirror_bar.pack_start(self._mirror_btn, False, False, 0); mirror_bar.pack_start(self._mirror_lbl, True, True, 0)
        self.pack_start(mirror_bar, False, False, 0); self._update_bulk_actions()

    def update_wifi_targets(self, targets: list[tuple[str, str]]) -> None:
        """Bağlı Wi-Fi cihaz listesini güncelleyip toplu gönderim butonunu yeniler."""
        self._wifi_targets = list(targets); self._update_bulk_actions()

    def set_mirror_state(self, busy: bool, status_text: str | None = None) -> None:
        """Harici disk/NAS aynalama çubuğunun durumunu günceller."""
        if self._destroyed: return
        self._mirror_btn.set_sensitive(not busy)
        if status_text is not None: self._mirror_lbl.set_text(status_text)

    def refresh_data(self) -> None:
        """Cihaz filtresini, arşiv özetini ve arama sonuçlarını yeniler."""
        if self._destroyed: return
        prev = self._device_combo.get_active_id() or "__all__"
        self._device_combo.remove_all(); self._device_combo.append("__all__", _("Tüm Cihazlar"))
        for dev in self._registry.list_trusted_devices(): self._device_combo.append(dev.id, dev.display_name)
        if not self._device_combo.set_active_id(prev): self._device_combo.set_active_id("__all__")
        st = self._browser.get_storage_analytics()
        summary_txt = _("{files} dosya • {size} toplam boyut • {off} cihazdan boşaltılmış").format(
            files=st.total_files, size=_fmt_bytes(st.total_bytes), off=st.offloaded_files)
        self._analytics_lbl.set_markup(f"<b>{GLib.markup_escape_text(_('Arşiv Özeti:'))}</b> {GLib.markup_escape_text(summary_txt)}")
        self._run_search()

    def _run_search(self) -> None:
        dev_id, cat = self._device_combo.get_active_id(), self._cat_combo.get_active_id()
        items = self._browser.search(ArchiveQuery(
            device_id=None if not dev_id or dev_id == "__all__" else dev_id,
            category=None if not cat or cat == "__all__" else cat,
            search_text=self._search_entry.get_text(), limit=150,
        ))
        self._items = items
        self._selected_ids.intersection_update({item.entry_id for item in items})
        self._row_checks.clear(); self._thumb_gen += 1
        for child in self._results_list.get_children(): self._results_list.remove(child)
        pending_thumbs: list[tuple[Gtk.Image, str]] = []
        if items:
            for item in items:
                row, thumb_target = self._build_item_row(item); self._results_list.add(row)
                if thumb_target is not None: pending_thumbs.append(thumb_target)
        else:
            row = Gtk.ListBoxRow(activatable=False, selectable=False)
            lbl = _dim(_("Eşleşen arşiv kaydı bulunamadı.")); _pad(lbl, 16, 0); row.add(lbl); self._results_list.add(row)
        self._results_list.show_all(); self._update_bulk_actions()
        if pending_thumbs:
            threading.Thread(target=self._load_thumbs_worker, args=(self._thumb_gen, pending_thumbs), name="paron-archive-thumbs", daemon=True).start()

    def _build_item_row(self, item: ArchiveItem) -> tuple[Gtk.ListBoxRow, tuple[Gtk.Image, str] | None]:
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        event_box = Gtk.EventBox(visible_window=False); event_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        box, chk = _box(True, 10, 6, 10), Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self._toggling_bulk = True
        try: chk.set_active(item.entry_id in self._selected_ids)
        finally: self._toggling_bulk = False
        chk.connect("toggled", self._on_row_toggled, item.entry_id)
        self._row_checks[item.entry_id] = chk; box.pack_start(chk, False, False, 0)

        img = Gtk.Image(); img.set_size_request(_THUMB_SIZE, _THUMB_SIZE)
        thumb_target: tuple[Gtk.Image, str] | None = None
        is_image = item.exists_on_disk and Path(item.local_path).suffix.lower() in _IMAGE_EXTS
        cached = self._thumb_cache.get(item.local_path) if is_image else None
        if cached is not None:
            self._thumb_cache.move_to_end(item.local_path); img.set_from_pixbuf(cached)
        else:
            img.set_from_icon_name(_icon_for_item(item), Gtk.IconSize.DND); img.set_pixel_size(32)
            if is_image: thumb_target = (img, item.local_path)
        box.pack_start(img, False, False, 0)

        info = _box(False, 2)
        meta = f"{item.device_name} • {_CATEGORY_MAP.get(item.category, item.category)} • {_fmt_bytes(item.file_size)} • {_fmt_ts(item.captured_at or item.backed_up_at)}"
        if not item.exists_on_disk: meta = f"{meta} • {_('Diskte yok')}"
        info.pack_start(_bold(item.file_name, xalign=0.0, ellipsize=Pango.EllipsizeMode.MIDDLE), False, False, 0)
        info.pack_start(_dim(meta, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), False, False, 0)
        box.pack_start(info, True, True, 0); event_box.add(box)
        event_box.connect("button-press-event", self._on_row_button_press, item, chk)
        row.add(event_box); return row, thumb_target

    def _load_thumbs_worker(self, gen: int, targets: list[tuple[Gtk.Image, str]]) -> None:
        for img, path in targets:
            if self._destroyed or gen != self._thumb_gen: return
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, _THUMB_SIZE, _THUMB_SIZE, True)
                if pb is not None and hasattr(pb, "apply_embedded_orientation"): pb = pb.apply_embedded_orientation() or pb
            except Exception: pb = None
            if pb is not None and not self._destroyed and gen == self._thumb_gen:
                GLib.idle_add(self._apply_thumb, gen, img, path, pb)

    def _apply_thumb(self, gen: int, img: Gtk.Image, path: str, pb: GdkPixbuf.Pixbuf) -> bool:
        if self._destroyed or gen != self._thumb_gen: return GLib.SOURCE_REMOVE
        self._thumb_cache[path] = pb; self._thumb_cache.move_to_end(path)
        while len(self._thumb_cache) > _THUMB_CACHE_MAX: self._thumb_cache.popitem(last=False)
        img.set_from_pixbuf(pb); return GLib.SOURCE_REMOVE

    def _on_row_toggled(self, chk: Gtk.CheckButton, entry_id: int) -> None:
        if self._toggling_bulk: return
        self._selected_ids.add(entry_id) if chk.get_active() else self._selected_ids.discard(entry_id)
        self._update_bulk_actions()

    def _set_all_selected(self, selected: bool) -> None:
        self._toggling_bulk = True
        try:
            for eid, chk in self._row_checks.items():
                chk.set_active(selected)
                self._selected_ids.add(eid) if selected else self._selected_ids.discard(eid)
            if not selected: self._selected_ids.clear()
        finally: self._toggling_bulk = False
        self._update_bulk_actions()

    def _update_bulk_actions(self) -> None:
        count = len(self._selected_ids); has_sel = count > 0
        has_wifi = bool(self._wifi_targets) and self._bridge is not None
        self._select_all_btn.set_sensitive(bool(self._items))
        self._clear_sel_btn.set_sensitive(has_sel)
        self._send_sel_btn.set_sensitive(has_sel and has_wifi)
        self._delete_sel_btn.set_sensitive(has_sel)
        self._selection_lbl.set_text(_("{count} seçili").format(count=count) if has_sel else "")

    def _run_on_selected(self, action: Callable[[list[ArchiveItem]], None]) -> None:
        if items := [it for it in self._items if it.entry_id in self._selected_ids]:
            action(items)

    def _on_row_button_press(self, _w: Gtk.Widget, ev: Gdk.EventButton, item: ArchiveItem, chk: Gtk.CheckButton) -> bool:
        if ev.button == 3 and ev.type == Gdk.EventType.BUTTON_PRESS:
            self._show_context_menu(ev, item); return True
        if ev.button == 1 and ev.type == Gdk.EventType._2BUTTON_PRESS:
            alloc = chk.get_allocation()
            if alloc.x <= ev.x <= alloc.x + alloc.width and alloc.y <= ev.y <= alloc.y + alloc.height: return False
            if item.exists_on_disk: self._open_path(item.local_path, is_folder=False)
            return True
        return False

    def _show_context_menu(self, event: Gdk.EventButton, item: ArchiveItem) -> None:
        self._dispose_widget("_ctx_menu"); menu = Gtk.Menu()
        has_wifi = bool(self._wifi_targets) and self._bridge is not None
        send_lbl = _("Telefona Gönder ({name})").format(name=self._wifi_targets[0][1]) if self._wifi_targets else _("Telefona Gönder")
        send_mi = Gtk.MenuItem(label=send_lbl); send_mi.set_sensitive(has_wifi and item.exists_on_disk)
        send_mi.connect("activate", lambda _m, it=item: self._send_items_async([it]))
        folder_mi = Gtk.MenuItem(label=_("Klasörde Göster")); folder_mi.connect("activate", lambda _m, p=item.local_path: self._open_path(p, is_folder=True))
        del_mi = Gtk.MenuItem(label=_("Sil")); del_mi.connect("activate", lambda _m, it=item: self._confirm_delete([it]))
        for mi in (send_mi, folder_mi, Gtk.SeparatorMenuItem(), del_mi): menu.append(mi)
        menu.show_all(); self._ctx_menu = menu; menu.popup_at_pointer(event)

    def _open_path(self, local_path: str, *, is_folder: bool) -> None:
        target = Path(local_path).parent if is_folder else Path(local_path)
        if not target.exists():
            self._notify((_("Klasör diskte bulunamadı: {path}") if is_folder else _("Dosya diskte bulunamadı: {path}")).format(path=target)); return
        try: subprocess.Popen(["xdg-open", str(target)], start_new_session=True)
        except Exception as exc:
            self._notify((_("Klasör açılamadı: {err}") if is_folder else _("Dosya açılamadı: {err}")).format(err=exc))

    def _send_items_async(self, items: list[ArchiveItem]) -> None:
        if not self._wifi_targets or self._bridge is None: self._notify(_("Bağlı Wi-Fi cihaz bulunamadı.")); return
        sendable = [it for it in items if it.exists_on_disk]
        if not sendable: self._notify(_("Gönderilecek dosya diskte bulunamadı.")); return
        kde_id, dev_name = self._wifi_targets[0]
        threading.Thread(target=self._send_worker, args=(kde_id, dev_name, sendable), name="paron-archive-send", daemon=True).start()

    def _send_worker(self, kde_id: str, dev_name: str, items: list[ArchiveItem]) -> None:
        sent = 0
        for item in items:
            try:
                if self._bridge.share_file(kde_id, item.local_path): sent += 1
            except Exception: pass
        msg = (_("'{name}' cihazına gönderildi.").format(name=dev_name) if sent == 1 else _("Dosya gönderilemedi.")) if len(items) == 1 else \
            _("{sent}/{total} dosya '{name}' cihazına gönderildi.").format(sent=sent, total=len(items), name=dev_name)
        GLib.idle_add(self._notify_idle, msg)

    def _notify_idle(self, msg: str) -> bool:
        if not self._destroyed and self._on_toast is not None: self._on_toast(msg)
        return GLib.SOURCE_REMOVE

    def _confirm_delete(self, items: list[ArchiveItem]) -> None:
        if not items or self._destroyed: return
        self._dispose_widget("_delete_dlg"); parent = self.get_toplevel()
        dlg = Gtk.MessageDialog(
            transient_for=parent if isinstance(parent, Gtk.Window) else None, modal=True,
            message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.YES_NO,
            text=_("{count} dosya arşivden ve diskten kalıcı olarak silinsin mi?").format(count=len(items)),
        )
        dlg.format_secondary_text(items[0].file_name if len(items) == 1 else _("{count} seçili öğe kalıcı olarak kaldırılacak.").format(count=len(items)))
        self._delete_dlg = dlg; dlg.connect("response", self._on_delete_response, items); dlg.show_all(); dlg.present()

    def _on_delete_response(self, dlg: Gtk.MessageDialog, response: int, items: list[ArchiveItem]) -> None:
        dlg.destroy(); self._delete_dlg = None
        if response == Gtk.ResponseType.YES and not self._destroyed: self._execute_delete(items)

    def _execute_delete(self, items: list[ArchiveItem]) -> None:
        entry_ids = [it.entry_id for it in items]
        try: removed_entries, removed_files, bytes_reclaimed = self._browser.delete_items(entry_ids)
        except Exception as exc: self._notify(_("Silme hatası: {err}").format(err=exc)); return
        for it in items: self._thumb_cache.pop(it.local_path, None)
        self._selected_ids.difference_update(entry_ids)
        self._notify(_("{entries} kayıt silindi ({files} dosya, {size} alan kurtarıldı).").format(
            entries=removed_entries, files=removed_files, size=_fmt_bytes(bytes_reclaimed)))
        self.refresh_data()
        if self._on_changed is not None: self._on_changed()

    def _notify(self, msg: str) -> None:
        if self._on_toast is not None: self._on_toast(msg)

    def _dispose_widget(self, attr: str) -> None:
        if (w := getattr(self, attr, None)) is not None:
            w.destroy(); setattr(self, attr, None)

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True; self._thumb_gen += 1
        self._dispose_widget("_delete_dlg"); self._dispose_widget("_ctx_menu")
