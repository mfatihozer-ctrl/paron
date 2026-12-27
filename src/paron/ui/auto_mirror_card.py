"""Arşiv İşlemleri sekmesi için çoklu hedefli Otomatik Aynalama GTK 3.0 kartı."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango

from paron.core.auto_mirror import AutoMirrorCoordinator, MirrorTarget
from paron.i18n import _
from paron.ui.archive_browser_tab import _box, _frame_wrap, _sep_header
from paron.ui.dedup_tab import _bold, _dim, _pad
from paron.ui.theme import make_icon_button

_INTERVAL_OPTIONS: tuple[tuple[str, str], ...] = (
    ("0", _("Yalnızca yedek sonrası")),
    ("15", _("Her 15 dakika")),
    ("30", _("Her 30 dakika")),
    ("60", _("Her 60 dakika")),
)


def _fmt_sync_time(raw: str | None) -> str:
    if not raw: return ""
    text = f"{raw.strip()[:-1]}+00:00" if raw.strip().endswith("Z") else raw.strip()
    try: dt = datetime.fromisoformat(text)
    except ValueError: return ""
    local_dt = (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).astimezone()
    return local_dt.strftime("%H:%M") if local_dt.date() == datetime.now().astimezone().date() else local_dt.strftime("%d.%m %H:%M")


def _status_display(target: MirrorTarget) -> tuple[str, str, bool]:
    st = target.last_status
    if st == "ok":
        ts = _fmt_sync_time(target.last_sync_at)
        label = _("Güncel ✓ • {ts}").format(ts=ts) if ts else _("Güncel ✓")
        return label, target.last_summary or label, False
    if st == "unavailable": return _("Erişilemiyor"), target.last_summary or _("Hedef klasör erişilemiyor"), True
    if st == "error": return _("Hata"), target.last_summary or _("Aynalama hatası"), True
    if st == "cancelled": return _("İptal edildi"), target.last_summary or _("İptal edildi"), True
    return _("Henüz aynalanmadı"), "", True


def _flat_icon_btn(icon: str, tip: str, cb: Any, *, sensitive: bool = True) -> Gtk.Button:
    btn = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    btn.set_relief(Gtk.ReliefStyle.NONE); btn.set_valign(Gtk.Align.CENTER)
    btn.set_tooltip_text(tip); btn.set_sensitive(sensitive); btn.connect("clicked", cb)
    return btn


class AutoMirrorCard(Gtk.Box):
    """Çoklu hedefli, hardlink destekli ve kalıcı Otomatik Aynalama yönetim kartı."""

    def __init__(
        self, coordinator: AutoMirrorCoordinator,
        on_toast: Callable[[str], None] | None = None, on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._coordinator, self._on_toast, self._on_changed = coordinator, on_toast, on_changed
        self._updating = self._destroyed = False
        self._file_chooser: Gtk.FileChooserNative | None = None

        self.pack_start(_bold(_("Otomatik Aynalama"), xalign=0.0), False, False, 0)
        card = _box(False, 10, 12, 12)
        card.pack_start(
            _dim(_("Arşivinizi harici disk, NAS veya bulut senkron klasörü gibi bir veya birden fazla konumla otomatik güncel tutun."), xalign=0.0, wrap=True),
            False, False, 0,
        )

        controls = _box(True, 8)
        self._interval_combo = Gtk.ComboBoxText()
        for key, label in _INTERVAL_OPTIONS: self._interval_combo.append(key, label)
        self._interval_combo.connect("changed", self._on_interval_changed)
        self._on_backup_chk = Gtk.CheckButton(label=_("Yedek sonrası otomatik"))
        self._on_backup_chk.connect("toggled", self._on_sync_on_backup_toggled)
        self._add_btn = make_icon_button(_("Hedef Ekle"), "list-add-symbolic", lambda _b: self._on_add_clicked())
        self._sync_all_btn = make_icon_button(_("Tümünü Aynala"), "view-refresh-symbolic", lambda _b: self._on_sync_all_clicked())
        controls.pack_start(self._interval_combo, False, False, 0)
        controls.pack_start(self._on_backup_chk, False, False, 0)
        controls.pack_end(self._sync_all_btn, False, False, 0)
        controls.pack_end(self._add_btn, False, False, 0)
        card.pack_start(controls, False, False, 0)

        self._target_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._target_list.get_style_context().add_class("paron-card")
        self._target_list.set_header_func(_sep_header, None)
        card.pack_start(_frame_wrap(self._target_list), False, False, 0)
        self.pack_start(_frame_wrap(card), False, False, 0)
        self.connect("destroy", self._on_destroy)
        self.refresh()

    def refresh(self) -> None:
        """Veritabanından güncel ayarları, hedefleri ve durum özetlerini yeniler."""
        if self._destroyed: return
        cfg, running = self._coordinator.load_config(), self._coordinator.is_running()
        self._updating = True
        try:
            if not self._interval_combo.set_active_id(str(cfg.interval_minutes)):
                self._interval_combo.set_active_id("0")
            self._on_backup_chk.set_active(cfg.sync_on_backup)
            self._sync_all_btn.set_sensitive(not running and any(t.enabled for t in cfg.targets))
            for child in self._target_list.get_children(): self._target_list.remove(child)
            if not cfg.targets:
                row = Gtk.ListBoxRow(activatable=False, selectable=False)
                lbl = _dim(_("Henüz ayna hedefi eklenmedi. 'Hedef Ekle' ile harici disk, NAS veya bulut klasörü tanımlayın."), xalign=0.0, wrap=True)
                _pad(lbl, 12, 12); row.add(lbl); self._target_list.add(row)
            else:
                for target in cfg.targets: self._target_list.add(self._build_target_row(target, running))
            self._target_list.show_all()
        finally:
            self._updating = False

    def _make_flag_chk(self, label: str, active: bool, target_id: str, field: str, tip: str = "") -> Gtk.CheckButton:
        chk = Gtk.CheckButton(label=label)
        chk.set_active(active)
        if tip: chk.set_tooltip_text(tip)
        chk.connect("toggled", self._on_flag_toggled, target_id, field)
        return chk

    def _build_target_row(self, target: MirrorTarget, running: bool) -> Gtk.ListBoxRow:
        row, outer, top, bottom = Gtk.ListBoxRow(activatable=False, selectable=False), _box(False, 6, 8, 10), _box(True, 8), _box(True, 10)
        path_lbl = _bold(target.path, xalign=0.0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        path_lbl.set_tooltip_text(target.path)
        status_text, status_tip, is_dim = _status_display(target)
        status_lbl = _dim(status_text, xalign=1.0) if is_dim else Gtk.Label(label=status_text, xalign=1.0)
        if status_tip: status_lbl.set_tooltip_text(status_tip)
        top.pack_start(path_lbl, True, True, 0); top.pack_end(status_lbl, False, False, 0)

        for chk in (
            self._make_flag_chk(_("Etkin"), target.enabled, target.id, "enabled"),
            self._make_flag_chk(_("Hardlink"), target.use_hardlinks, target.id, "use_hardlinks", _("Aynı disk bölümünde ekstra yer kaplamadan bağlar; farklı diskte otomatik kopyalar")),
            self._make_flag_chk(_("Silinenleri kaldır"), target.delete_removed, target.id, "delete_removed", _("Kaynak arşivden silinen dosyaları hedeften de kaldırır")),
        ):
            bottom.pack_start(chk, False, False, 0)
        bottom.pack_end(_flat_icon_btn("user-trash-symbolic", _("Kaldır"), lambda _b, tid=target.id: self._on_remove_target(tid)), False, False, 0)
        bottom.pack_end(_flat_icon_btn("view-refresh-symbolic", _("Şimdi Aynala"), lambda _b, tid=target.id: self._on_sync_one(tid), sensitive=not running), False, False, 0)
        outer.pack_start(top, False, False, 0); outer.pack_start(bottom, False, False, 0)
        row.add(outer)
        return row

    def _on_interval_changed(self, combo: Gtk.ComboBoxText) -> None:
        if self._updating or self._destroyed or (raw := combo.get_active_id()) is None: return
        try: self._coordinator.set_schedule(interval_minutes=int(raw))
        except ValueError as exc: self._notify(str(exc))
        self._notify_changed()

    def _on_sync_on_backup_toggled(self, chk: Gtk.CheckButton) -> None:
        if self._updating or self._destroyed: return
        self._coordinator.set_schedule(sync_on_backup=chk.get_active()); self._notify_changed()

    def _on_flag_toggled(self, chk: Gtk.CheckButton, target_id: str, field: str) -> None:
        if self._updating or self._destroyed: return
        try: self._coordinator.update_target(target_id, **{field: chk.get_active()})
        except KeyError: self.refresh(); return
        if field == "enabled":
            cfg = self._coordinator.load_config()
            self._sync_all_btn.set_sensitive(not self._coordinator.is_running() and any(t.enabled for t in cfg.targets))
        self._notify_changed()

    def _on_add_clicked(self) -> None:
        if self._file_chooser is not None: self._file_chooser.destroy(); self._file_chooser = None
        parent = self.get_toplevel()
        chooser = Gtk.FileChooserNative.new(_("Ayna Hedef Klasörünü Seçin"), parent if isinstance(parent, Gtk.Window) else None, Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), _("İptal"))
        chooser.set_modal(True); self._file_chooser = chooser
        chooser.connect("response", self._on_folder_response); chooser.show()

    def _on_folder_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        path = chooser.get_filename() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else None
        chooser.destroy(); self._file_chooser = None
        if not path or self._destroyed: return
        try: self._coordinator.add_target(path)
        except ValueError as exc: self._notify(str(exc)); return
        self.refresh(); self._notify_changed()
        self._notify(_("Ayna hedefi eklendi: {path}").format(path=path))

    def _start_sync(self, target_id: str | None = None) -> None:
        if not self._coordinator.trigger_sync(target_id=target_id, reason="manual"):
            return self._notify(_("Aynalama başlatılamadı veya zaten çalışıyor."))
        self.refresh(); self._notify_changed()

    def _on_sync_all_clicked(self) -> None: self._start_sync(None)
    def _on_sync_one(self, target_id: str) -> None: self._start_sync(target_id)

    def _on_remove_target(self, target_id: str) -> None:
        if self._coordinator.remove_target(target_id):
            self.refresh(); self._notify_changed(); self._notify(_("Ayna hedefi kaldırıldı."))

    def _notify(self, msg: str) -> None:
        if self._on_toast is not None and not self._destroyed: self._on_toast(msg)

    def _notify_changed(self) -> None:
        if self._on_changed is not None and not self._destroyed: self._on_changed()

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        if self._file_chooser is not None: self._file_chooser.destroy(); self._file_chooser = None


__all__ = ["AutoMirrorCard"]
