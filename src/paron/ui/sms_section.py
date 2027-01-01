"""Seçili cihazın son SMS mesajlarını gösteren kompakt GTK 3.0 bölümü."""

from __future__ import annotations

import shutil, subprocess, threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

import gi; gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from paron.engines.adb_tools import AdbDeviceTools
from paron.i18n import _
from paron.ui.dependency_dialog import show_missing_dependency_dialog

_DIR_LABELS = {"1": "Gelen", "inbox": "Gelen", "incoming": "Gelen", "gelen": "Gelen", "2": "Giden", "sent": "Giden", "outgoing": "Giden", "giden": "Giden"}


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)


def _sep_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _d: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.show(); row.set_header(sep)


def _format_sms_date(raw: str) -> str:
    val = raw.strip()
    if not val or not val.isdigit(): return val
    try:
        ts = int(val)
        return datetime.fromtimestamp(ts / 1000.0 if ts >= 100_000_000_000 else float(ts)).strftime("%d.%m.%Y %H:%M")
    except (OSError, OverflowError, ValueError):
        return val


class SmsSection(Gtk.Frame):
    """Ev sekmesinde kompakt SMS Aksiyonları ve hızlı KDE Connect SMS bileşeni."""

    def __init__(self, adb_tools: AdbDeviceTools, on_toast: Callable[[str], None] | None = None, bridge: Any = None) -> None:
        super().__init__()
        self.get_style_context().add_class("paron-card")
        self._adb_tools, self._on_toast, self._bridge = adb_tools, on_toast, bridge
        self._adb_serial = self._kde_id = ""
        self._inflight = self._sending = self._destroyed = False
        self._fetch_seq = 0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        send_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4); _pad(send_box, 8, 12)
        send_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._phone_entry = Gtk.Entry(placeholder_text=_("Numara"), width_chars=15, sensitive=False)
        self._msg_entry = Gtk.Entry(placeholder_text=_("KDE Connect ile hızlı SMS yazın..."), sensitive=False)
        self._send_btn = Gtk.Button(label=_("Gönder"), sensitive=False)
        self._kde_sms_btn = Gtk.Button(label=_("SMS Uygulaması"), no_show_all=True, valign=Gtk.Align.CENTER)
        self._kde_sms_btn.set_tooltip_text(_("KDE Connect SMS uygulamasını aç"))
        self._kde_sms_btn.connect("clicked", self._on_open_kde_sms)
        self._refresh_btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE, valign=Gtk.Align.CENTER, sensitive=False)
        ref_img = Gtk.Image.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON); ref_img.show()
        self._refresh_btn.set_image(ref_img); self._refresh_btn.set_tooltip_text(_("SMS'leri Yenile"))
        self._refresh_btn.connect("clicked", self._on_refresh_clicked)
        self._msg_entry.connect("activate", self._on_send_clicked); self._send_btn.connect("clicked", self._on_send_clicked)
        for w, exp in ((self._phone_entry, False), (self._msg_entry, True), (self._send_btn, False),
                       (self._kde_sms_btn, False), (self._refresh_btn, False)):
            send_row.pack_start(w, exp, exp, 0)
        self._send_status_lbl = Gtk.Label(xalign=0.0, wrap=True, no_show_all=True)
        self._send_status_lbl.get_style_context().add_class("dim-label")
        send_box.pack_start(send_row, False, False, 0); send_box.pack_start(self._send_status_lbl, False, False, 0)

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_propagate_natural_height(True); self._scroll.set_max_content_height(260)
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.get_style_context().add_class("paron-card")
        self._list.set_header_func(_sep_header, None); self._scroll.add(self._list)

        for w, exp in ((send_box, False), (Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False), (self._scroll, True)):
            root.pack_start(w, exp, exp, 0)
        self.add(root); self.connect("destroy", self._on_destroy)
        self._set_placeholder(_("SMS mesajlarını görmek için yetkili ADB bağlantısı, anlık SMS göndermek için KDE Connect gerekir."))

    def _can_send_kde(self) -> bool:
        if not self._kde_id or self._bridge is None or not callable(getattr(self._bridge, "send_sms", None)):
            return False
        cached_fn = getattr(self._bridge, "get_cached_device_state", None)
        if callable(cached_fn) and (st := cached_fn(self._kde_id)) is not None:
            return bool(st.is_reachable and st.is_paired)
        return True

    def _refresh_send_controls(self) -> None:
        can = self._can_send_kde() and not self._sending
        for w in (self._phone_entry, self._msg_entry, self._send_btn): w.set_sensitive(can)

    def set_device(self, adb_serial: str | None, kde_id: str | None) -> None:
        """Seçili cihazın ADB/KDE kimliklerini günceller ve gerekirse son SMS'leri çeker."""
        new_serial, new_kde = (adb_serial or "").strip(), (kde_id or "").strip()
        serial_changed = new_serial != self._adb_serial
        if serial_changed or new_kde != self._kde_id: self._send_status_lbl.hide()
        self._adb_serial, self._kde_id = new_serial, new_kde
        self._kde_sms_btn.set_visible(bool(self._kde_id))
        self._refresh_btn.set_sensitive(bool(self._adb_serial) and not self._inflight)
        self._refresh_send_controls()
        if not self._adb_serial:
            self._fetch_seq += 1; self._inflight = False
            msg = _("KDE Connect ile anlık SMS gönderebilir veya 'SMS Uygulaması' ile tüm konuşmaları açabilirsiniz.") if self._kde_id else _("SMS mesajlarını görmek için yetkili ADB bağlantısı, anlık SMS göndermek için KDE Connect gerekir.")
            self._set_placeholder(msg); return
        if serial_changed:
            self._start_fetch(notify=False)

    def _notify_send(self, text: str, *, toast: bool = True) -> None:
        self._send_status_lbl.set_text(text); self._send_status_lbl.show()
        if toast and self._on_toast: self._on_toast(text)

    def _on_send_clicked(self, _widget: Gtk.Widget) -> None:
        if self._sending or not self._can_send_kde(): return
        num, msg = self._phone_entry.get_text().strip(), self._msg_entry.get_text().strip()
        if not num or not msg: return self._notify_send(_("Lütfen telefon numarası ve mesaj metni girin."))
        if not callable(send_fn := getattr(self._bridge, "send_sms", None)): return self._notify_send(_("Bu köprü motoru doğrudan SMS göndermeyi desteklemiyor."))
        self._sending = True; self._refresh_send_controls(); self._notify_send(_("SMS gönderiliyor..."), toast=False)
        threading.Thread(target=self._send_worker, args=(self._kde_id, num, msg, send_fn), daemon=True).start()

    def _send_worker(self, kde_id: str, num: str, msg: str, send_fn: Callable[..., Any]) -> None:
        try:
            res = send_fn(kde_id, num, msg)
            ok, info = (bool(res[0]), str(res[1] or "")) if isinstance(res, tuple) and len(res) >= 2 else (bool(res), "")
        except Exception as exc: ok, info = False, str(exc)
        GLib.idle_add(self._on_send_done, ok, info)

    def _on_send_done(self, ok: bool, info: str) -> bool:
        if self._destroyed: return GLib.SOURCE_REMOVE
        self._sending = False; self._refresh_send_controls()
        if ok: self._msg_entry.set_text("")
        self._notify_send(info.strip() or (_("SMS gönderildi.") if ok else _("SMS gönderilemedi.")))
        return GLib.SOURCE_REMOVE

    def _on_refresh_clicked(self, _btn: Gtk.Button) -> None:
        if self._adb_serial and not self._inflight: self._start_fetch(notify=True)

    def _start_fetch(self, *, notify: bool) -> None:
        list_fn = getattr(self._adb_tools, "list_recent_sms", None)
        if list_fn is None:
            self._set_placeholder(_("SMS okuma özelliği bu motor sürümünde henüz etkin değil.")); return
        self._fetch_seq += 1; seq, serial = self._fetch_seq, self._adb_serial
        self._inflight = True; self._refresh_btn.set_sensitive(False)
        self._set_placeholder(_("Son SMS mesajları yükleniyor..."))
        threading.Thread(target=self._fetch_worker, args=(seq, serial, list_fn, notify), daemon=True).start()

    def _fetch_worker(self, seq: int, serial: str, list_fn: Callable[..., tuple[bool, list[dict[str, str]], str]], notify: bool) -> None:
        try: ok, rows, msg = list_fn(serial, limit=12)
        except Exception as exc: ok, rows, msg = False, [], str(exc)
        GLib.idle_add(self._on_fetch_done, seq, ok, rows, msg, notify)

    def _on_fetch_done(self, seq: int, ok: bool, rows: list[dict[str, str]], msg: str, notify: bool) -> bool:
        if self._destroyed or seq != self._fetch_seq: return GLib.SOURCE_REMOVE
        self._inflight = False; self._refresh_btn.set_sensitive(bool(self._adb_serial))
        if not ok:
            err = (msg or "").strip() or _("SMS okunamadı veya cihazda SMS okuma izni kısıtlı.")
            self._set_placeholder(err)
            if notify and self._on_toast: self._on_toast(err)
            return GLib.SOURCE_REMOVE
        if not rows:
            empty = (msg or "").strip() or _("Cihazda görüntülenecek SMS mesajı bulunamadı.")
            self._set_placeholder(empty)
            if notify and self._on_toast: self._on_toast(empty)
            return GLib.SOURCE_REMOVE
        for child in self._list.get_children(): self._list.remove(child)
        for item in rows: self._list.add(self._build_sms_row(item))
        self._list.show_all()
        if notify and self._on_toast: self._on_toast(_("{count} SMS mesajı yüklendi.").format(count=len(rows)))
        return GLib.SOURCE_REMOVE

    def _build_sms_row(self, item: dict[str, str]) -> Gtk.ListBoxRow:
        row, vbox = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        _pad(vbox, 8, 12); top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sender = (item.get("address") or item.get("sender") or _("Bilinmeyen")).strip()
        s_lbl = Gtk.Label(xalign=0.0); s_lbl.set_markup(f"<b>{GLib.markup_escape_text(sender)}</b>")
        raw_type = str(item.get("type") or item.get("direction") or "").strip().lower()
        dir_txt = _(_DIR_LABELS[raw_type]) if raw_type in _DIR_LABELS else ""
        meta_txt = " • ".join(p for p in (dir_txt, _format_sms_date(str(item.get("date") or ""))) if p)
        m_lbl = Gtk.Label(label=meta_txt, xalign=1.0); m_lbl.get_style_context().add_class("dim-label")
        top.pack_start(s_lbl, True, True, 0); top.pack_end(m_lbl, False, False, 0); vbox.pack_start(top, False, False, 0)
        if body := (item.get("body") or item.get("text") or "").strip():
            vbox.pack_start(Gtk.Label(label=body, xalign=0.0, wrap=True), False, False, 0)
        row.add(vbox); return row

    def _set_placeholder(self, text: str) -> None:
        for child in self._list.get_children(): self._list.remove(child)
        row, lbl = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Label(label=text, xalign=0.0, wrap=True)
        lbl.get_style_context().add_class("dim-label"); _pad(lbl, 10, 12)
        row.add(lbl); self._list.add(row); self._list.show_all()

    def _on_open_kde_sms(self, _btn: Gtk.Button) -> None:
        if not (exe := shutil.which("kdeconnect-sms")):
            top = self.get_toplevel()
            show_missing_dependency_dialog(
                top if isinstance(top, Gtk.Window) else None,
                "kdeconnect",
                on_toast=self._on_toast,
            )
            return
        try: subprocess.Popen([exe, "--device", self._kde_id] if self._kde_id else [exe], start_new_session=True)
        except OSError as exc:
            if self._on_toast: self._on_toast(_("SMS uygulaması başlatılamadı: {err}").format(err=exc))

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True


__all__ = ["SmsSection"]
