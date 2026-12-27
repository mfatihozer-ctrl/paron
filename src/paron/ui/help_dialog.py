"""Aramalı Paron Yardım Merkezi GTK 3.0 penceresi."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron.i18n import _
from paron.ui.help_content import HelpTopic, filter_help_topics, fold_turkish, get_help_topics


def _markup_label(markup: str, *, dim: bool = False, selectable: bool = True, justify: Gtk.Justification = Gtk.Justification.LEFT) -> Gtk.Label:
    lbl = Gtk.Label(xalign=0.0 if justify == Gtk.Justification.LEFT else 0.5, wrap=True, selectable=selectable, justify=justify)
    lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if dim:
        lbl.get_style_context().add_class("dim-label")
    lbl.set_markup(markup)
    return lbl


def _highlight_markup(text: str, tokens: list[str]) -> str:
    """Metni Pango markup için güvenli kaçırır ve eşleşen arama kelimelerini vurgular."""
    if not tokens or not text:
        return GLib.markup_escape_text(text)
    folded_parts, char_map = [], []
    for idx, ch in enumerate(text):
        for f_ch in fold_turkish(ch):
            folded_parts.append(f_ch)
            char_map.append(idx)
    haystack = "".join(folded_parts)
    spans: list[tuple[int, int]] = []
    for tok in tokens:
        pos = 0
        while (pos := haystack.find(tok, pos)) != -1:
            if pos < len(char_map) and (end_f := pos + len(tok) - 1) < len(char_map):
                spans.append((char_map[pos], char_map[end_f] + 1))
            pos += len(tok)
    if not spans:
        return GLib.markup_escape_text(text)
    merged: list[list[int]] = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    out, cursor = [], 0
    for s, e in merged:
        if s > cursor:
            out.append(GLib.markup_escape_text(text[cursor:s]))
        out.append(f'<span background="#fde68a" foreground="#111827"><b>{GLib.markup_escape_text(text[s:e])}</b></span>')
        cursor = e
    return "".join(out) + (GLib.markup_escape_text(text[cursor:]) if cursor < len(text) else "")


class _TopicRow(Gtk.ListBoxRow):
    """Sol konu listesindeki tek bir yardım konusu satırı."""

    def __init__(self, topic: HelpTopic) -> None:
        super().__init__()
        self.topic = topic
        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
        icon = Gtk.Image.new_from_icon_name(topic.icon_name, Gtk.IconSize.MENU)
        icon.set_valign(Gtk.Align.CENTER)
        lbl = Gtk.Label(label=topic.title, xalign=0.0, wrap=True)
        lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        row_box.pack_start(icon, False, False, 0)
        row_box.pack_start(lbl, True, True, 0)
        self.add(row_box)


class HelpDialog(Gtk.Dialog):
    """Sol konu listesi, anlık arama ve sağ okuma alanından oluşan Yardım Merkezi."""

    def __init__(self, parent: Gtk.Window | None = None) -> None:
        super().__init__(title=_("Paron Yardım Merkezi"), transient_for=parent, modal=False)
        self.set_default_size(840, 580)
        self.set_titlebar(Gtk.HeaderBar(show_close_button=True, title=_("Paron Yardım Merkezi")))

        self._all_topics: list[HelpTopic] = get_help_topics()
        self._filtered_topics: list[HelpTopic] = list(self._all_topics)
        self._selected_id: str | None = self._all_topics[0].id if self._all_topics else None
        self._rebuilding: bool = False

        paned = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        paned.pack_start(self._build_left_panel(), False, False, 0)
        paned.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
        paned.pack_start(self._build_right_panel(), True, True, 0)

        area = self.get_content_area()
        area.set_border_width(0); area.pack_start(paned, True, True, 0)
        self.connect("response", lambda _d, _r: self.destroy())
        self._rebuild_topic_list(); self._search_entry.grab_focus()

    def _build_left_panel(self) -> Gtk.Box:
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        left.set_size_request(264, -1)
        left.get_style_context().add_class("sidebar")

        search_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=10, margin_bottom=4, margin_start=10, margin_end=10)
        self._search_entry = Gtk.SearchEntry(placeholder_text=_("Konularda ve içerikte ara..."))
        self._search_entry.connect("changed", self._on_search_changed)
        self._search_entry.connect("stop-search", self._on_stop_search)
        self._status_lbl = Gtk.Label(xalign=0.0, no_show_all=True)
        self._status_lbl.get_style_context().add_class("dim-label")
        search_box.pack_start(self._search_entry, False, False, 0)
        search_box.pack_start(self._status_lbl, False, False, 0)

        self._topic_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self._topic_list.get_style_context().add_class("paron-sidebar-list")
        self._topic_list.connect("row-selected", self._on_topic_selected)

        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC); scrolled.add(self._topic_list)
        for w, exp in ((search_box, False), (Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False), (scrolled, True)):
            left.pack_start(w, exp, exp, 0)
        return left

    def _build_right_panel(self) -> Gtk.ScrolledWindow:
        self._detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=20, margin_bottom=24, margin_start=24, margin_end=24)
        self._detail_scroll = Gtk.ScrolledWindow(hexpand=True)
        self._detail_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._detail_scroll.add(self._detail_box)
        return self._detail_scroll

    def _query_tokens(self) -> list[str]:
        return [fold_turkish(part) for part in self._search_entry.get_text().split() if part.strip()]

    def _on_search_changed(self, _entry: Gtk.SearchEntry) -> None:
        query = self._search_entry.get_text()
        self._filtered_topics = filter_help_topics(self._all_topics, query)
        if query.strip():
            count = len(self._filtered_topics)
            self._status_lbl.set_text(_("{count} konu eşleşti").format(count=count) if count else _("Eşleşen konu yok"))
            self._status_lbl.show()
        else:
            self._status_lbl.hide()
        self._rebuild_topic_list()

    def _on_stop_search(self, _entry: Gtk.SearchEntry) -> None:
        self._search_entry.set_text("") if self._search_entry.get_text() else self.response(Gtk.ResponseType.CLOSE)

    def _rebuild_topic_list(self) -> None:
        self._rebuilding = True
        try:
            for child in self._topic_list.get_children():
                self._topic_list.remove(child)
            target_row: _TopicRow | None = None
            for topic in self._filtered_topics:
                row = _TopicRow(topic)
                row.show_all()
                self._topic_list.add(row)
                if topic.id == self._selected_id:
                    target_row = row
            if target_row is None and self._filtered_topics:
                first = self._topic_list.get_row_at_index(0)
                target_row = first if isinstance(first, _TopicRow) else None
            self._selected_id = target_row.topic.id if target_row is not None else None
            if target_row is not None:
                self._topic_list.select_row(target_row)
        finally:
            self._rebuilding = False
        self._render_selected_topic()

    def _on_topic_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if not self._rebuilding and isinstance(row, _TopicRow):
            self._selected_id = row.topic.id
            self._render_selected_topic()

    def _render_selected_topic(self) -> None:
        for child in self._detail_box.get_children():
            self._detail_box.remove(child)
        topic = next((t for t in self._filtered_topics if t.id == self._selected_id), None)
        if topic is None:
            self._render_empty_state()
            self._detail_box.show_all()
            return

        tokens = self._query_tokens()
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        icon = Gtk.Image.new_from_icon_name(topic.icon_name, Gtk.IconSize.DIALOG)
        icon.set_pixel_size(36)
        icon.set_valign(Gtk.Align.START)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_box.pack_start(_markup_label(f'<span size="x-large"><b>{_highlight_markup(topic.title, tokens)}</b></span>'), False, False, 0)
        title_box.pack_start(_markup_label(_highlight_markup(topic.summary, tokens), dim=True), False, False, 0)
        header.pack_start(icon, False, False, 0)
        header.pack_start(title_box, True, True, 0)
        self._detail_box.pack_start(header, False, False, 0)

        for sec_title, sec_body in topic.sections:
            frame = Gtk.Frame()
            frame.get_style_context().add_class("paron-card")
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=14, margin_start=14, margin_end=14)
            card.pack_start(_markup_label(f"<b>{_highlight_markup(sec_title, tokens)}</b>"), False, False, 0)
            card.pack_start(_markup_label(_highlight_markup(sec_body, tokens)), False, False, 0)
            frame.add(card)
            self._detail_box.pack_start(frame, False, False, 0)

        self._detail_box.show_all()
        if (vadj := self._detail_scroll.get_vadjustment()) is not None:
            vadj.set_value(0)

    def _render_empty_state(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, margin_top=48, margin_bottom=24, margin_start=24, margin_end=24)
        icon = Gtk.Image.new_from_icon_name("edit-find-symbolic", Gtk.IconSize.DIALOG)
        icon.set_pixel_size(48)
        msg = _markup_label(f"<b>{GLib.markup_escape_text(_('Aramanızla eşleşen yardım konusu bulunamadı.'))}</b>", selectable=False, justify=Gtk.Justification.CENTER)
        clear_btn = Gtk.Button(label=_("Aramayı Temizle"), halign=Gtk.Align.CENTER)
        clear_btn.connect("clicked", lambda _b: self._search_entry.set_text(""))
        for w in (icon, msg, clear_btn):
            box.pack_start(w, False, False, 0)
        self._detail_box.pack_start(box, True, True, 0)


__all__ = ["HelpDialog"]
