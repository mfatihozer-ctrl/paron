"""Seçili cihazın canlı bildirimlerini Cihaz Bilgi Kartı içinde gösteren kompakt GTK 3.0 bölümü."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import gi; gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from paron.engines.kdeconnect_bridge import KdeNotification
from paron.i18n import _


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)

def _dim(text: str = "", **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl

def _sep_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _d: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.show(); row.set_header(sep)

def _icon_btn(icon_name: str, tip: str, on_clicked: Callable[[Gtk.Button], None], *, no_show_all: bool = False) -> tuple[Gtk.Button, Gtk.Image]:
    img = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU); img.show()
    btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE, valign=Gtk.Align.CENTER, no_show_all=no_show_all)
    btn.set_image(img); btn.set_tooltip_text(tip); btn.connect("clicked", on_clicked); return btn, img


class NotificationsSection(Gtk.Box):
    """Cihaz Bilgi Kartı içinde yer alan kompakt Canlı Bildirimler bileşeni."""

    def __init__(self, bridge: Any, *, on_toast: Callable[[str], None] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._bridge, self._on_toast = bridge, on_toast
        self._kde_id = ""; self._wifi_ready = False; self._show_all = False
        self._destroyed = False; self._gen = 0
        self._items: list[KdeNotification] = []; self._reply_dlg: Gtk.Dialog | None = None

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._title_lbl = Gtk.Label(xalign=0.0, valign=Gtk.Align.CENTER)
        self._refresh_btn, _r_img = _icon_btn("view-refresh-symbolic", _("Bildirimleri Yenile"), lambda _b: self.refresh(notify=True))
        self._toggle_btn, self._toggle_img = _icon_btn("pan-down-symbolic", _("Tüm Bildirimleri Göster"), self._on_toggle_clicked, no_show_all=True)
        self._clear_btn, _c_img = _icon_btn("edit-clear-symbolic", _("Tüm Bildirimleri Temizle"), self._on_clear_all)
        self._refresh_btn.set_sensitive(False); self._toggle_btn.set_visible(False); self._clear_btn.set_sensitive(False)
        hdr.pack_start(self._title_lbl, True, True, 0)
        for btn in (self._clear_btn, self._toggle_btn, self._refresh_btn): hdr.pack_end(btn, False, False, 0)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.get_style_context().add_class("paron-card"); self._list.set_header_func(_sep_header, None)
        self.pack_start(hdr, False, False, 0); self.pack_start(self._list, False, False, 0)
        self.connect("destroy", self._on_destroy)
        self._update_header(); self._set_placeholder(_("Bildirimleri görmek için Wi-Fi köprüsünün bağlı olması gerekir."))

    def set_connection(self, kde_id: str, wifi_ready: bool) -> None:
        """Köprü bağlantısı veya cihaz değiştiğinde görünümü sıfırlar ve günceller."""
        clean_id, ready = (kde_id or "").strip(), bool(wifi_ready and (kde_id or "").strip())
        if clean_id != self._kde_id or ready != self._wifi_ready: self._show_all = False
        self._kde_id, self._wifi_ready = clean_id, ready
        self._refresh_btn.set_sensitive(ready)
        if ready: self.refresh(notify=False); return
        self._gen += 1
        self._items = []; self._update_header(); self._toggle_btn.set_visible(False); self._clear_btn.set_sensitive(False)
        self._set_placeholder(_("Bildirimleri görmek için Wi-Fi köprüsünün bağlı olması gerekir."))

    def refresh(self, *, notify: bool = False) -> None:
        """Aktif bildirim listesini köprüden arka planda yeniler."""
        if self._destroyed or not (self._wifi_ready and self._kde_id): return
        self._gen += 1; gen, kid = self._gen, self._kde_id
        def _worker() -> None:
            try: items = list(self._bridge.list_notifications(kid) or [])
            except Exception: items = []
            GLib.idle_add(self._apply_notifications, gen, kid, items, notify)
        threading.Thread(target=_worker, name="paron-notif-refresh", daemon=True).start()

    def _apply_notifications(self, gen: int, kid: str, items: list[KdeNotification], notify: bool) -> bool:
        if self._destroyed or gen != self._gen or kid != self._kde_id: return GLib.SOURCE_REMOVE
        self._items = items
        if len(self._items) <= 2: self._show_all = False
        self._render_items()
        if notify: self._toast(_("{count} aktif bildirim yüklendi.").format(count=len(self._items)))
        return GLib.SOURCE_REMOVE

    def _toast(self, message: str) -> None:
        if self._on_toast is not None: self._on_toast(message)

    def _update_header(self) -> None:
        title = _("Bildirimler ({count})").format(count=len(self._items)) if self._items else _("Bildirimler")
        self._title_lbl.set_markup(f"<small><b>{GLib.markup_escape_text(title)}</b></small>")

    def _set_placeholder(self, text: str) -> None:
        for c in self._list.get_children(): self._list.remove(c)
        row, lbl = Gtk.ListBoxRow(activatable=False, selectable=False), _dim(text, xalign=0.0, wrap=True)
        _pad(lbl, 6, 8); row.add(lbl); self._list.add(row); self._list.show_all()

    def _render_items(self) -> None:
        self._update_header(); self._clear_btn.set_sensitive(self._wifi_ready and bool(self._items))
        self._toggle_btn.set_visible(len(self._items) > 2)
        self._toggle_img.set_from_icon_name("pan-up-symbolic" if self._show_all else "pan-down-symbolic", Gtk.IconSize.MENU)
        self._toggle_btn.set_tooltip_text(_("İlk 2 Bildirimi Göster") if self._show_all else _("Tüm Bildirimleri Göster"))
        if not self._items: self._set_placeholder(_("Aktif bildirim yok.")); return
        for c in self._list.get_children(): self._list.remove(c)
        for item in (self._items if self._show_all else self._items[:2]): self._list.add(self._build_row(item))
        self._list.show_all()

    def _build_row(self, notif: KdeNotification) -> Gtk.ListBoxRow:
        row, hbox = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8); _pad(hbox, 6, 8)
        tb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        hdr = f"{notif.app_name} — {notif.title}" if (notif.app_name and notif.title) else (notif.title or notif.app_name or _("Bildirim"))
        t_lbl = Gtk.Label(xalign=0.0, wrap=True); t_lbl.set_markup(f"<b>{GLib.markup_escape_text(hdr)}</b>"); tb.pack_start(t_lbl, False, False, 0)
        if notif.text: tb.pack_start(_dim(notif.text, xalign=0.0, wrap=True), False, False, 0)
        acts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        if notif.reply_id:
            rb = Gtk.Button(label=_("Yanıtla")); rb.connect("clicked", lambda _b, n=notif: self._prompt_reply(n)); acts.pack_start(rb, False, False, 0)
        db = Gtk.Button(label=_("Kapat")); db.connect("clicked", lambda _b, nid=notif.notification_id: self._dismiss_notif(nid)); acts.pack_start(db, False, False, 0)
        hbox.pack_start(tb, True, True, 0); hbox.pack_end(acts, False, False, 0); row.add(hbox); return row

    def _on_toggle_clicked(self, _btn: Gtk.Button) -> None: self._show_all = not self._show_all; self._render_items()

    def _on_action_done(self, kid: str, message: str, should_refresh: bool) -> bool:
        if self._destroyed or kid != self._kde_id: return GLib.SOURCE_REMOVE
        self._toast(message)
        if should_refresh: self.refresh(notify=False)
        else: self._clear_btn.set_sensitive(self._wifi_ready and bool(self._items))
        return GLib.SOURCE_REMOVE

    def _run_action_bg(self, name: str, kid: str, fn: Callable[[], tuple[bool, str]], err_msg: str) -> None:
        def _worker() -> None:
            try: ok, msg = fn()
            except Exception: ok, msg = False, err_msg
            GLib.idle_add(self._on_action_done, kid, msg, ok)
        threading.Thread(target=_worker, name=name, daemon=True).start()

    def _safe_dismiss(self, kid: str, nid: str) -> bool:
        try: return bool(self._bridge.dismiss_notification(kid, nid))
        except Exception: return False

    def _on_clear_all(self, _btn: Gtk.Button) -> None:
        nids, kid = [n.notification_id for n in self._items if n.notification_id], self._kde_id
        if self._destroyed or not (kid and nids): return
        self._clear_btn.set_sensitive(False)
        def _task() -> tuple[bool, str]:
            done = sum(1 for nid in nids if self._safe_dismiss(kid, nid))
            msg = _("Tüm bildirimler temizlendi.") if done == len(nids) else (_("{done}/{total} bildirim temizlendi.").format(done=done, total=len(nids)) if done > 0 else _("Bildirimler temizlenemedi."))
            return done > 0, msg
        self._run_action_bg("paron-notif-clear", kid, _task, _("Bildirimler temizlenemedi."))

    def _dismiss_notif(self, notification_id: str) -> None:
        if self._destroyed or not (self._kde_id and notification_id): return
        kid = self._kde_id
        self._run_action_bg("paron-notif-dismiss", kid, lambda: ((ok := self._safe_dismiss(kid, notification_id)), _("Bildirim kapatıldı.") if ok else _("Bildirim kapatılamadı.")), _("Bildirim kapatılamadı."))

    def _prompt_reply(self, notif: KdeNotification) -> None:
        if not (self._kde_id and notif.reply_id): return
        if self._reply_dlg is not None: self._reply_dlg.destroy()
        top = self.get_toplevel(); dlg = Gtk.Dialog(title=_("Bildirimi Yanıtla"), transient_for=top if isinstance(top, Gtk.Window) else None, modal=True)
        dlg.set_default_size(360, -1); dlg.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Gönder"), Gtk.ResponseType.OK); dlg.set_default_response(Gtk.ResponseType.OK)
        area = dlg.get_content_area(); area.set_spacing(8); _pad(area, 12, 12)
        area.pack_start(Gtk.Label(label=f"{notif.app_name}: {notif.title}".strip(": "), xalign=0.0, wrap=True), False, False, 0)
        entry = Gtk.Entry(activates_default=True, placeholder_text=_("Yanıtınızı yazın...")); area.pack_start(entry, False, False, 0)
        self._reply_dlg = dlg; dlg.connect("response", self._on_reply_response, notif.reply_id, entry); dlg.show_all(); dlg.present()

    def _on_reply_response(self, dlg: Gtk.Dialog, response: int, reply_id: str, entry: Gtk.Entry) -> None:
        msg = entry.get_text().strip(); dlg.destroy(); self._reply_dlg = None; kid = self._kde_id
        if response == Gtk.ResponseType.OK and msg and kid and not self._destroyed:
            self._run_action_bg("paron-notif-reply", kid, lambda: ((ok := bool(self._bridge.reply_notification(kid, reply_id, msg))), _("Yanıt gönderildi.") if ok else _("Yanıt gönderilemedi.")), _("Yanıt gönderilemedi."))

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True; self._gen += 1
        if self._reply_dlg is not None: self._reply_dlg.destroy(); self._reply_dlg = None


__all__ = ["NotificationsSection"]
