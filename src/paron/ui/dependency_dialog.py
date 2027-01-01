"""Eksik sistem bileşeni yönlendirme diyaloğu ve Genel Tercihler sağlık görünümü."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from paron.core.system_health import (
    ComponentCheck,
    build_combined_install_command,
    check_all_components,
    check_component,
)
from paron.i18n import _
from paron.ui.theme import install_ui_polish

_MONO_CSS = b"entry { font-family: monospace; }"


def _wrap_label(text: str = "", *, dim: bool = False, max_chars: int = 56, xalign: float = 0.0) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=xalign, wrap=True)
    lbl.set_line_wrap(True)
    lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    lbl.set_max_width_chars(max_chars)
    if dim:
        lbl.get_style_context().add_class("dim-label")
    return lbl


def _mono_entry(text: str = "") -> Gtk.Entry:
    entry = Gtk.Entry(editable=False, can_focus=True, hexpand=True)
    entry.set_text(text)
    provider = Gtk.CssProvider()
    provider.load_from_data(_MONO_CSS)
    entry.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return entry


def _separator_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _data: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.show()
        row.set_header(sep)


def _copy_command(text: str, feedback_lbl: Gtk.Label, on_toast: Callable[[str], None] | None) -> None:
    if not text:
        return
    Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
    feedback_lbl.set_text(_("Komut panoya kopyalandı."))
    feedback_lbl.show()
    if on_toast is not None:
        on_toast(_("Kurulum komutu panoya kopyalandı."))


def show_missing_dependency_dialog(
    parent: Gtk.Window | None,
    key: str,
    *,
    on_recheck: Callable[[], None] | None = None,
    on_toast: Callable[[str], None] | None = None,
) -> Gtk.Dialog:
    """Eksik veya devre dışı sistem bileşeni için yönlendirme ve kopyalanabilir kurulum diyaloğu açar."""
    install_ui_polish()
    check = check_component(key)
    dlg = Gtk.Dialog(title=check.name, transient_for=parent, modal=parent is not None)
    dlg.set_default_size(520, 320)
    header = Gtk.HeaderBar(show_close_button=True, title=check.name)
    dlg.set_titlebar(header)

    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=10,
        margin_top=14,
        margin_bottom=14,
        margin_start=16,
        margin_end=16,
    )
    status_lbl = _wrap_label()
    why_hdr = _wrap_label()
    why_hdr.set_markup(f"<b>{GLib.markup_escape_text(_('Neden Gerekli?'))}</b>")
    why_lbl = _wrap_label(dim=True)

    how_hdr = _wrap_label()
    how_hdr.set_markup(f"<b>{GLib.markup_escape_text(_('Nasıl Kurulur / Etkinleştirilir?'))}</b>")
    cmd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    cmd_entry = _mono_entry()
    copy_btn = Gtk.Button(label=_("Komutu Kopyala"))
    cmd_row.pack_start(cmd_entry, True, True, 0)
    cmd_row.pack_end(copy_btn, False, False, 0)

    copied_lbl = _wrap_label(dim=True)
    copied_lbl.set_no_show_all(True)
    copied_lbl.hide()

    note_lbl = _wrap_label(dim=True)
    note_lbl.set_no_show_all(True)

    def _apply(current: ComponentCheck) -> None:
        header.set_title(current.name)
        if current.available:
            ready_txt = GLib.markup_escape_text(_("Hazır — Artık kullanabilirsiniz!"))
            status_lbl.set_markup(f'<span weight="bold" foreground="#1f8a5b">✓ {ready_txt}</span>')
        else:
            status_lbl.set_markup(
                f'<span weight="bold" foreground="#c63b3b">✕ {GLib.markup_escape_text(current.status_text)}</span>'
            )
        why_lbl.set_text(current.purpose)
        cmd_entry.set_text(current.install_cmd)
        copy_btn.set_sensitive(bool(current.install_cmd))
        copied_lbl.hide()
        if current.extra_note:
            note_lbl.set_text(current.extra_note)
            note_lbl.show()
        else:
            note_lbl.hide()

    _apply(check)
    copy_btn.connect("clicked", lambda _b: _copy_command(cmd_entry.get_text().strip(), copied_lbl, on_toast))

    actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin_top=6)
    recheck_btn = Gtk.Button(label=_("Tekrar Kontrol Et"))
    close_btn = Gtk.Button(label=_("Kapat"))

    def _on_recheck_click(_btn: Gtk.Button) -> None:
        _apply(check_component(key))
        if on_recheck is not None:
            on_recheck()

    recheck_btn.connect("clicked", _on_recheck_click)
    close_btn.connect("clicked", lambda _b: dlg.response(Gtk.ResponseType.CLOSE))
    actions.pack_end(close_btn, False, False, 0)
    actions.pack_end(recheck_btn, False, False, 0)

    for widget in (status_lbl, why_hdr, why_lbl, how_hdr, cmd_row, copied_lbl, note_lbl):
        box.pack_start(widget, False, False, 0)
    box.pack_end(actions, False, False, 0)

    area = dlg.get_content_area()
    area.set_border_width(0)
    area.pack_start(box, True, True, 0)
    dlg.connect("response", lambda _d, _r: dlg.destroy())
    dlg.show_all()
    return dlg


class SystemHealthView(Gtk.Box):
    """Genel Tercihler içinde sistem araçları ve eklentilerin durumunu gösteren sekme."""

    def __init__(self, *, on_toast: Callable[[str], None] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        install_ui_polish()
        self._on_toast = on_toast
        self._checks: list[ComponentCheck] = []

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        intro = _wrap_label(
            _("Paron'un harici sistem araçları, GStreamer eklentileri ve çekirdek modüllerinin durumunu denetleyin."),
            dim=True,
            max_chars=64,
        )
        refresh_btn = Gtk.Button(label=_("Yeniden Denetle"), valign=Gtk.Align.CENTER)
        refresh_btn.connect("clicked", lambda _b: self.refresh())
        top_row.pack_start(intro, True, True, 0)
        top_row.pack_end(refresh_btn, False, False, 0)
        self.pack_start(top_row, False, False, 0)

        frame = Gtk.Frame()
        frame.get_style_context().add_class("paron-card")
        self._listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._listbox.get_style_context().add_class("paron-card")
        self._listbox.set_header_func(_separator_header, None)
        frame.add(self._listbox)
        self.pack_start(frame, False, False, 0)

        self._summary_lbl = _wrap_label(max_chars=64)
        self._summary_lbl.set_no_show_all(True)
        self.pack_start(self._summary_lbl, False, False, 0)

        self._combined_frame = Gtk.Frame()
        self._combined_frame.get_style_context().add_class("paron-card")
        self._combined_frame.set_no_show_all(True)
        cbox = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=10,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )
        hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        comb_hdr = _wrap_label()
        comb_hdr.set_markup(f"<b>{GLib.markup_escape_text(_('Toplu Kurulum Komutu'))}</b>")
        self._include_opt_chk = Gtk.CheckButton(label=_("İsteğe bağlıları dahil et"))
        self._include_opt_chk.connect("toggled", lambda _b: self._sync_combined_bar())
        hdr_row.pack_start(comb_hdr, True, True, 0)
        hdr_row.pack_end(self._include_opt_chk, False, False, 0)

        cmd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._combined_entry = _mono_entry()
        self._combined_copy_btn = Gtk.Button(label=_("Komutu Kopyala"))
        self._combined_copied_lbl = _wrap_label(dim=True)
        self._combined_copied_lbl.set_no_show_all(True)
        self._combined_copied_lbl.hide()
        self._combined_copy_btn.connect(
            "clicked",
            lambda _b: _copy_command(
                self._combined_entry.get_text().strip(),
                self._combined_copied_lbl,
                self._on_toast,
            ),
        )
        cmd_row.pack_start(self._combined_entry, True, True, 0)
        cmd_row.pack_end(self._combined_copy_btn, False, False, 0)

        cbox.pack_start(hdr_row, False, False, 0)
        cbox.pack_start(cmd_row, False, False, 0)
        cbox.pack_start(self._combined_copied_lbl, False, False, 0)
        cbox.show_all()
        self._combined_copied_lbl.hide()
        self._combined_frame.add(cbox)
        self.pack_start(self._combined_frame, False, False, 0)

        self.refresh()

    def _open_guide(self, key: str) -> None:
        toplevel = self.get_toplevel()
        parent = toplevel if isinstance(toplevel, Gtk.Window) else None
        dlg = show_missing_dependency_dialog(parent, key, on_recheck=self.refresh, on_toast=self._on_toast)
        dlg.present()

    def _sync_combined_bar(self) -> None:
        all_ready = all(item.available for item in self._checks)
        all_cmd = build_combined_install_command(self._checks, include_optional=True)
        if all_ready:
            ready_txt = GLib.markup_escape_text(_("✓ Tüm sistem bileşenleri hazır ve çalışır durumda."))
            self._summary_lbl.set_markup(f'<span weight="600" foreground="#1f8a5b">{ready_txt}</span>')
            self._summary_lbl.show()
            self._combined_frame.hide()
            return

        if not all_cmd:
            note_txt = GLib.markup_escape_text(
                _("✓ Gerekli tüm APT paketleri kurulu; yalnızca çekirdek modülü etkinleştirme adımı kaldı.")
            )
            self._summary_lbl.set_markup(f'<span weight="600" foreground="#1f8a5b">{note_txt}</span>')
            self._summary_lbl.show()
            self._combined_frame.hide()
            return

        self._summary_lbl.hide()
        cmd = build_combined_install_command(self._checks, include_optional=self._include_opt_chk.get_active())
        self._combined_entry.set_text(cmd)
        self._combined_copy_btn.set_sensitive(bool(cmd))
        self._combined_copied_lbl.hide()
        self._combined_frame.show()

    def refresh(self) -> None:
        """Tüm sistem bileşenlerini yeniden denetler ve listeyi günceller."""
        for child in self._listbox.get_children():
            self._listbox.remove(child)
        self._checks = check_all_components()

        for item in self._checks:
            row = Gtk.ListBoxRow(activatable=False, selectable=False)
            hbox = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=12,
                margin_top=8,
                margin_bottom=8,
                margin_start=12,
                margin_end=12,
            )
            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
            name_lbl = _wrap_label(item.name, max_chars=48)
            purpose_lbl = _wrap_label(item.purpose, dim=True, max_chars=56)
            text_box.pack_start(name_lbl, False, False, 0)
            text_box.pack_start(purpose_lbl, False, False, 0)
            hbox.pack_start(text_box, True, True, 0)

            right_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
            badge = Gtk.Label(xalign=1.0)
            if item.available:
                badge.set_markup(f'<span weight="600" foreground="#1f8a5b">✓ {GLib.markup_escape_text(_("Hazır"))}</span>')
            elif item.optional:
                badge.set_markup(
                    f'<span weight="600" foreground="#c87d1a">○ {GLib.markup_escape_text(_("İsteğe Bağlı"))}</span>'
                )
            else:
                badge.set_markup(
                    f'<span weight="600" foreground="#c63b3b">✕ {GLib.markup_escape_text(_("Eksik"))}</span>'
                )
            right_box.pack_start(badge, False, False, 0)

            if not item.available:
                btn = Gtk.Button(label=_("Nasıl Kurulur?"))
                btn.connect("clicked", lambda _b, comp_key=item.key: self._open_guide(comp_key))
                right_box.pack_start(btn, False, False, 0)

            hbox.pack_end(right_box, False, False, 0)
            row.add(hbox)
            row.show_all()
            self._listbox.add(row)

        req_cmd = build_combined_install_command(self._checks, include_optional=False)
        all_cmd = build_combined_install_command(self._checks, include_optional=True)
        if not req_cmd and all_cmd and not self._include_opt_chk.get_active():
            self._include_opt_chk.set_active(True)
        self._sync_combined_bar()


__all__ = ["SystemHealthView", "show_missing_dependency_dialog"]
