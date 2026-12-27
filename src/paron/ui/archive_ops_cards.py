"""Arşiv İşlemleri sekmesi için cihaz bazlı birleştirme, taşıma ve silme kartları."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from paron.core.archive_ops import (
    ArchiveMergeResult,
    ArchiveMoveResult,
    ArchivePurgeResult,
    merge_device_archives,
    move_device_archive,
    purge_device_archive,
)
from paron.core.db import Database
from paron.core.models import DeviceRecord
from paron.core.profiles import ProfileService
from paron.i18n import _
from paron.ui.archive_browser_tab import _box, _frame_wrap
from paron.ui.dedup_tab import _bold, _dim, _fmt_bytes
from paron.ui.theme import make_icon_button


def _sync_combo(combo: Gtk.ComboBoxText, devices: list[DeviceRecord], diff_from: str | None = None) -> None:
    prev = combo.get_active_id()
    combo.remove_all()
    for dev in devices:
        combo.append(dev.id, dev.display_name)
    if prev and combo.set_active_id(prev):
        return
    if diff_from and (alt := next((d.id for d in devices if d.id != diff_from), None)) and combo.set_active_id(alt):
        return
    if devices:
        combo.set_active(0)


class ArchiveOpsCards(Gtk.Box):
    """Arşiv birleştirme, başka klasöre taşıma ve kalıcı silme işlem kartları."""

    def __init__(
        self, db: Database, profiles: ProfileService | None,
        on_toast: Callable[[str], None] | None = None, on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._db, self._profiles, self._on_toast, self._on_changed = db, profiles, on_toast, on_changed
        self._devices: list[DeviceRecord] = []
        self._busy = self._destroyed = False
        self._active_dlg: Gtk.MessageDialog | None = None
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._action_buttons: list[Gtk.Button] = []

        for builder in (self._build_merge_card, self._build_move_card, self._build_purge_card):
            self.pack_start(builder(), False, False, 0)
        self.connect("destroy", self._on_destroy)
        self._update_sensitive()

    def _row(self, label_text: str, widget: Gtk.Widget) -> Gtk.Box:
        row = _box(True, 8)
        lbl = Gtk.Label(label=label_text, xalign=0.0)
        lbl.set_size_request(120, -1)
        row.pack_start(lbl, False, False, 0)
        row.pack_start(widget, True, True, 0)
        return row

    def _section(self, title: str, content: Gtk.Widget) -> Gtk.Box:
        sec = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sec.pack_start(_bold(title, xalign=0.0), False, False, 0)
        sec.pack_start(_frame_wrap(content), False, False, 0)
        return sec

    def _build_merge_card(self) -> Gtk.Box:
        box = _box(False, 8, 12, 12)
        box.pack_start(_dim(_("Kaynak cihazın veya Eski Arşiv'in dosyalarını hedef cihaza taşır; aynı SHA-256 kopyaları otomatik temizler."), xalign=0.0, wrap=True), False, False, 0)
        self._merge_src_combo, self._merge_dst_combo = Gtk.ComboBoxText(), Gtk.ComboBoxText()
        box.pack_start(self._row(_("Kaynak Arşiv:"), self._merge_src_combo), False, False, 0)
        box.pack_start(self._row(_("Hedef Cihaz:"), self._merge_dst_combo), False, False, 0)
        self._merge_btn = make_icon_button(_("Arşivleri Birleştir"), "object-select-symbolic", lambda _b: self._on_merge_clicked())
        self._action_buttons.append(self._merge_btn)
        act = _box(True, 8)
        act.pack_start(self._merge_btn, False, False, 0)
        box.pack_start(act, False, False, 0)
        return self._section(_("Arşiv Birleştirme"), box)

    def _build_move_card(self) -> Gtk.Box:
        box = _box(False, 8, 12, 12)
        box.pack_start(_dim(_("Seçili cihazın arşiv dosyalarını ve profil kök dizinini yeni bir klasöre veya diske taşır."), xalign=0.0, wrap=True), False, False, 0)
        self._move_dev_combo = Gtk.ComboBoxText()
        box.pack_start(self._row(_("Cihaz:"), self._move_dev_combo), False, False, 0)
        dir_row = _box(True, 8)
        self._move_dir_entry = Gtk.Entry(editable=False, placeholder_text=_("Hedef arşiv kök klasörü seçilmedi..."))
        self._pick_move_btn = make_icon_button(_("Klasör Seç..."), "folder-open-symbolic", lambda _b: self._pick_move_dir())
        dir_row.pack_start(self._move_dir_entry, True, True, 0)
        dir_row.pack_start(self._pick_move_btn, False, False, 0)
        box.pack_start(self._row(_("Hedef Klasör:"), dir_row), False, False, 0)
        self._move_btn = make_icon_button(_("Arşivi Taşı"), "folder-symbolic", lambda _b: self._on_move_clicked())
        self._action_buttons.extend((self._pick_move_btn, self._move_btn))
        act = _box(True, 8)
        act.pack_start(self._move_btn, False, False, 0)
        box.pack_start(act, False, False, 0)
        return self._section(_("Arşivi Başka Klasöre Taşı"), box)

    def _build_purge_card(self) -> Gtk.Box:
        box = _box(False, 8, 12, 12)
        box.pack_start(_dim(_("Seçili cihazın yedek defteri kayıtlarını ve isteğe bağlı olarak diskteki dosyalarını kalıcı siler."), xalign=0.0, wrap=True), False, False, 0)
        self._purge_dev_combo = Gtk.ComboBoxText()
        box.pack_start(self._row(_("Cihaz:"), self._purge_dev_combo), False, False, 0)
        self._purge_files_chk = Gtk.CheckButton(label=_("Diskteki dosyaları da kalıcı olarak sil"))
        self._purge_files_chk.set_active(True)
        box.pack_start(self._purge_files_chk, False, False, 0)
        self._purge_btn = make_icon_button(_("Arşivi Sil"), "user-trash-symbolic", lambda _b: self._on_purge_clicked())
        self._purge_btn.get_style_context().add_class("destructive-action")
        self._action_buttons.append(self._purge_btn)
        act = _box(True, 8)
        act.pack_start(self._purge_btn, False, False, 0)
        box.pack_start(act, False, False, 0)
        return self._section(_("Cihaz Arşivini Sil"), box)

    def refresh_devices(self, devices: list[DeviceRecord]) -> None:
        """Tüm işlem kartlarındaki cihaz listelerini önceki seçimleri koruyarak yeniler."""
        if self._destroyed:
            return
        self._devices = list(devices)
        _sync_combo(self._merge_src_combo, self._devices)
        _sync_combo(self._merge_dst_combo, self._devices, diff_from=self._merge_src_combo.get_active_id())
        _sync_combo(self._move_dev_combo, self._devices)
        _sync_combo(self._purge_dev_combo, self._devices)
        self._update_sensitive()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_sensitive()

    def _update_sensitive(self) -> None:
        has_devs = bool(self._devices) and not self._busy
        for btn in self._action_buttons:
            btn.set_sensitive(has_devs)
        if has_devs and self._profiles is None:
            self._move_btn.set_sensitive(False)
        self._merge_btn.set_sensitive(has_devs and self._profiles is not None and len(self._devices) >= 2)

    def _dev_name(self, device_id: str) -> str:
        return next((d.display_name for d in self._devices if d.id == device_id), device_id)

    def _notify(self, msg: str) -> None:
        if self._on_toast is not None and not self._destroyed:
            self._on_toast(msg)

    def _confirm(self, msg_type: Gtk.MessageType, title: str, detail: str, ok_label: str, on_ok: Callable[[], None]) -> None:
        if self._active_dlg is not None:
            self._active_dlg.destroy()
        parent = self.get_toplevel()
        dlg = Gtk.MessageDialog(
            transient_for=parent if isinstance(parent, Gtk.Window) else None,
            modal=True, message_type=msg_type, buttons=Gtk.ButtonsType.NONE, text=title,
        )
        dlg.format_secondary_text(detail)
        dlg.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, ok_label, Gtk.ResponseType.YES)
        self._active_dlg = dlg
        dlg.connect("response", self._on_dlg_response, on_ok)
        dlg.connect("destroy", lambda _d: setattr(self, "_active_dlg", None))
        dlg.show_all()
        dlg.present()

    def _on_dlg_response(self, dlg: Gtk.MessageDialog, response: int, on_ok: Callable[[], None]) -> None:
        dlg.destroy()
        self._active_dlg = None
        if response == Gtk.ResponseType.YES and not self._destroyed and not self._busy:
            on_ok()

    def _pick_move_dir(self) -> None:
        if self._busy:
            return
        parent = self.get_toplevel()
        chooser = Gtk.FileChooserNative.new(
            _("Yeni Arşiv Kök Klasörünü Seçin"),
            parent if isinstance(parent, Gtk.Window) else None,
            Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), _("İptal"),
        )
        chooser.set_modal(True)
        self._file_chooser = chooser
        chooser.connect("response", self._on_chooser_response)
        chooser.show()

    def _on_chooser_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        path = chooser.get_filename() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else None
        chooser.destroy()
        self._file_chooser = None
        if path and not self._destroyed:
            self._move_dir_entry.set_text(path)

    def _on_merge_clicked(self) -> None:
        if self._busy or self._profiles is None:
            return
        src_id, dst_id = self._merge_src_combo.get_active_id(), self._merge_dst_combo.get_active_id()
        if not src_id or not dst_id:
            return self._notify(_("Lütfen kaynak ve hedef cihazları seçin."))
        if src_id == dst_id:
            return self._notify(_("Kaynak ve hedef cihaz aynı olamaz."))
        detail = _("'{src}' arşivi '{dst}' arşivine aktarılacak; hedef cihazda zaten bulunan kopyalar kaldırılacak.").format(
            src=self._dev_name(src_id), dst=self._dev_name(dst_id)
        )
        self._confirm(Gtk.MessageType.QUESTION, _("Arşivler birleştirilsin mi?"), detail, _("Birleştir"), lambda: self._run_worker(
            "paron-archive-merge", lambda: merge_device_archives(self._db, self._profiles, src_id, dst_id), self._on_merge_done  # type: ignore[arg-type]
        ))

    def _on_move_clicked(self) -> None:
        if self._busy or self._profiles is None:
            return
        dev_id, new_root = self._move_dev_combo.get_active_id(), self._move_dir_entry.get_text().strip()
        if not dev_id:
            return self._notify(_("Lütfen taşınacak cihazı seçin."))
        if not new_root:
            return self._notify(_("Lütfen önce hedef klasörü seçin."))
        detail = _("'{name}' cihazının arşivi '{path}' konumuna taşınacak ve cihaz profili güncellenecek.").format(
            name=self._dev_name(dev_id), path=new_root
        )
        self._confirm(Gtk.MessageType.QUESTION, _("Arşiv taşınsın mı?"), detail, _("Taşı"), lambda: self._run_worker(
            "paron-archive-move", lambda: move_device_archive(self._db, self._profiles, dev_id, new_root), self._on_move_done  # type: ignore[arg-type]
        ))

    def _on_purge_clicked(self) -> None:
        if self._busy:
            return
        dev_id = self._purge_dev_combo.get_active_id()
        if not dev_id:
            return self._notify(_("Lütfen arşivi silinecek cihazı seçin."))
        delete_files = self._purge_files_chk.get_active()
        detail = (
            _("'{name}' cihazının tüm arşiv kayıtları ve diskteki dosyaları kalıcı olarak silinecek!").format(name=self._dev_name(dev_id))
            if delete_files
            else _("'{name}' cihazının yalnızca yedek defteri kayıtları silinecek; diskteki dosyalar korunacak.").format(name=self._dev_name(dev_id))
        )
        self._confirm(Gtk.MessageType.WARNING, _("Cihaz arşivi silinsin mi?"), detail, _("Kalıcı Olarak Sil"), lambda: self._run_worker(
            "paron-archive-purge", lambda: purge_device_archive(self._db, dev_id, delete_files=delete_files), self._on_purge_done
        ))

    def _run_worker(self, name: str, fn: Callable[[], Any], on_done: Callable[[Any, str | None], bool]) -> None:
        self._set_busy(True)

        def _worker() -> None:
            try:
                GLib.idle_add(on_done, fn(), None)
            except Exception as exc:
                GLib.idle_add(on_done, None, str(exc))

        threading.Thread(target=_worker, name=name, daemon=True).start()

    def _finish(self, msg: str | None, error: str | None) -> None:
        self._set_busy(False)
        if error:
            return self._notify(_("İşlem başarısız: {err}").format(err=error))
        if msg:
            self._notify(msg)
        if self._on_changed is not None:
            self._on_changed()

    def _on_merge_done(self, res: ArchiveMergeResult | None, error: str | None) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        msg = _("Birleştirme tamamlandı: {moved} taşındı, {dedup} kopya temizlendi ({size} kazanıldı).").format(
            moved=res.moved_files, dedup=res.deduped_entries, size=_fmt_bytes(res.bytes_freed)
        ) if res is not None else None
        self._finish(msg, error)
        return GLib.SOURCE_REMOVE

    def _on_move_done(self, res: ArchiveMoveResult | None, error: str | None) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        msg = _("Arşiv taşındı: {moved} dosya ({upd} kayıt) → {root}").format(
            moved=res.moved_files, upd=res.updated_entries, root=res.new_root
        ) if res is not None else None
        self._finish(msg, error)
        return GLib.SOURCE_REMOVE

    def _on_purge_done(self, res: ArchivePurgeResult | None, error: str | None) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        msg = _("Arşiv silindi: {entries} kayıt, {files} dosya kaldırıldı ({size} boşaltıldı).").format(
            entries=res.removed_entries, files=res.removed_files, size=_fmt_bytes(res.bytes_freed)
        ) if res is not None else None
        self._finish(msg, error)
        return GLib.SOURCE_REMOVE

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        for attr in ("_active_dlg", "_file_chooser"):
            if (w := getattr(self, attr)) is not None:
                w.destroy()
                setattr(self, attr, None)
