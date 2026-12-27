"""Seçili cihaz için Pardus 25 native GTK 3.0 canlı KDE Connect Wi-Fi köprü paneli."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from paron.core.models import DetectedDevice, DeviceRecord, ProfileSettings
from paron.core.profiles import ProfileService
from paron.engines.hybrid_bridge import HybridKdeConnectBridge
from paron.engines.kdeconnect_bridge import KdeConnectBridge, KdeDeviceState, KdeNotification
from paron.i18n import _


def _sep_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _d: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.show()
        row.set_header(sep)


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)


def _dim(text: str = "", **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(label=text, **kw)
    lbl.get_style_context().add_class("dim-label")
    return lbl


def _find_kdeconnect_id(device: DeviceRecord | None, detected: DetectedDevice | None) -> str:
    for src in (detected.identities if detected is not None else (), device.identities if device is not None else ()):
        for ident in src:
            if ident.kind == "kdeconnect_id" and ident.value.strip():
                return ident.value.strip()
    return ""


class BridgePanel(Gtk.Box):
    """Canlı Wi-Fi durumu, hızlı köprü eylemleri, paylaşım ve bildirim yönetim paneli."""

    def __init__(self, bridge: KdeConnectBridge | HybridKdeConnectBridge, profile_service: ProfileService,
                 on_toast: Callable[[str], None] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._bridge, self._profiles, self._on_toast = bridge, profile_service, on_toast
        self._device: DeviceRecord | None = None; self._detected: DetectedDevice | None = None; self._profile: ProfileSettings | None = None
        self._kde_id, self._pair_timer = "", 0
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._status_labels: dict[str, Gtk.Label] = {}; self._action_widgets: list[Gtk.Widget] = []

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        _pad(self._content, 16, 18)
        scrolled.add(self._content)
        self.pack_start(scrolled, True, True, 0)

        for build in (self._build_status_card, self._build_actions_card, self._build_share_row, self._build_notifications_card): build()
        self.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 0)], Gdk.DragAction.COPY)
        self.connect("drag-data-received", self._on_drag_data_received)
        self.connect("destroy", self._on_destroy)

    def _add_section(self, title: str, extra: Gtk.Widget | None = None) -> Gtk.Frame:
        sec = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(xalign=0.0)
        lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        hdr.pack_start(lbl, True, True, 0)
        if extra is not None:
            hdr.pack_end(extra, False, False, 0)
        frame = Gtk.Frame()
        sec.pack_start(hdr, False, False, 0)
        sec.pack_start(frame, False, False, 0)
        self._content.pack_start(sec, False, False, 0)
        return frame

    def _build_status_card(self) -> None:
        rescan_btn = Gtk.Button(label=_("Ağı Yeniden Tara"))
        rescan_btn.connect("clicked", self._on_rescan_clicked)
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lb.set_header_func(_sep_header, None)
        for key, title in (("service", _("Wi-Fi Köprü Motoru")), ("wifi", _("Wi-Fi Bağlantı Durumu")), ("battery", _("Pil ve Şarj Durumu"))):
            row = Gtk.ListBoxRow(activatable=False, selectable=False)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            _pad(vb, 8, 12)
            val = _dim("-", xalign=0.0, wrap=True, ellipsize=Pango.EllipsizeMode.END)
            vb.pack_start(Gtk.Label(label=title, xalign=0.0), False, False, 0)
            vb.pack_start(val, False, False, 0)
            row.add(vb)
            lb.add(row)
            self._status_labels[key] = val
        self._guide_lbl = _dim("", xalign=0.0, wrap=True)
        self._pair_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, no_show_all=True)
        for label, cb in ((_("Eşleştirme İsteği Gönder"), self._on_request_pair_clicked), (_("Gelen İsteği Onayla"), self._on_accept_pair_clicked)):
            btn = Gtk.Button(label=label); btn.connect("clicked", cb); btn.show()
            self._pair_box.pack_start(btn, False, False, 0)
        self._add_section(_("Bağlantı ve Pil Durumu"), rescan_btn).add(lb)
        self._content.pack_start(self._guide_lbl, False, False, 0); self._content.pack_start(self._pair_box, False, False, 0)

    def _build_actions_card(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); _pad(box, 10, 12)
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions = (
            (_("Telefonumu Bul"), lambda _b: self._run_kde_action(self._bridge.ring_device, _("Telefon çaldırma sinyali gönderildi."), _("Telefon çaldırılamadı."))),
            (_("Ping Gönder"), lambda _b: self._run_kde_action(self._bridge.send_ping, _("Cihaza ping gönderildi."), _("Ping gönderilemedi."))),
            (_("Panoyu Gönder"), lambda _b: self._run_kde_action(self._bridge.send_clipboard, _("Bilgisayar panosu cihaza gönderildi."), _("Pano gönderilemedi."))),
            (_("Dosya Gönder"), self._on_send_file_clicked),
        )
        for label, cb in actions:
            btn = Gtk.Button(label=label); btn.connect("clicked", cb)
            btn_row.pack_start(btn, False, False, 0); self._action_widgets.append(btn)
        box.pack_start(btn_row, False, False, 0)
        box.pack_start(_dim(_("İpucu: Dosyaları bu panelin üzerine sürükleyip bırakarak da gönderebilirsiniz."), xalign=0.0, wrap=True), False, False, 0)
        self._add_section(_("Hızlı Köprü Aksiyonları")).add(box)

    def _build_share_row(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        _pad(box, 10, 12)
        self._share_entry = Gtk.Entry(placeholder_text=_("Paylaşılacak metin veya https://... bağlantısı yazın"))
        self._share_entry.connect("activate", lambda _e: self._on_share_submit(None))
        self._share_btn = Gtk.Button(label=_("Gönder"))
        self._share_btn.connect("clicked", self._on_share_submit)
        box.pack_start(self._share_entry, True, True, 0)
        box.pack_start(self._share_btn, False, False, 0)
        self._action_widgets.extend([self._share_entry, self._share_btn])
        self._add_section(_("Metin veya URL Gönder")).add(box)

    def _build_notifications_card(self) -> None:
        self._notif_refresh_btn = Gtk.Button(label=_("Bildirimleri Yenile"))
        self._notif_refresh_btn.connect("clicked", lambda _b: self._refresh_notifications(notify=True))
        self._action_widgets.append(self._notif_refresh_btn)
        self._notif_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._notif_list.set_header_func(_sep_header, None)
        self._add_section(_("Canlı Telefon Bildirimleri"), self._notif_refresh_btn).add(self._notif_list)

    def set_device(self, device: DeviceRecord, detected: DetectedDevice | None) -> None:
        """Seçili cihazın `kdeconnect_id` kimliğini bulup canlı Wi-Fi durumunu günceller."""
        self._device, self._detected = device, detected
        self._profile = self._profiles.get_effective_profile(device.id).settings
        self._kde_id = _find_kdeconnect_id(device, detected)
        self._refresh_state()

    def _refresh_state(self) -> None:
        available = self._bridge.is_available()
        state: KdeDeviceState | None = self._bridge.get_device_state(self._kde_id) if (available and self._kde_id) else None
        wifi_ready = self._update_status_labels(available, state)
        for widget in self._action_widgets: widget.set_sensitive(wifi_ready)
        self._refresh_notifications(notify=False) if wifi_ready else self._set_notif_placeholder(_("Bildirimleri görmek için Wi-Fi köprüsünün bağlı olması gerekir."))

    def _update_status_labels(self, available: bool, state: KdeDeviceState | None) -> bool:
        backend_name = getattr(self._bridge, "active_backend_name", None)
        svc_ok = _("Çalışıyor ({backend})").format(backend=backend_name) if backend_name else _("Çalışıyor (org.kde.kdeconnect)")
        self._status_labels["service"].set_text(svc_ok if available else _("Kullanılamıyor — kdeconnectd çalışmıyor"))
        wifi_detected = self._detected is not None and "wifi" in self._detected.channels
        reachable = state.is_reachable if state is not None else wifi_detected
        paired = state.is_paired if state is not None else (self._detected.adb_authorized if self._detected is not None else False)
        bat = state.battery_level if (state is not None and state.battery_level is not None) else (self._detected.battery_level if self._detected is not None else None)
        if bat is not None:
            charge_txt = _("Şarj oluyor") if (state is not None and state.is_charging) else _("Pilde")
            self._status_labels["battery"].set_text(f"%{bat} ({charge_txt})")
        else:
            self._status_labels["battery"].set_text(_("Bilinmiyor"))
        self._pair_box.set_visible(available and bool(self._kde_id) and reachable and not paired)
        for cond, wifi_txt, guide_txt in (
            (not available, _("Servis bekleniyor"), _("Sistemde KDE Connect servisi etkin değil. `kdeconnect` paketinin kurulu ve çalışır olduğundan emin olun.")),
            (not self._kde_id, _("KDE Connect kimliği bağlı değil"), _("Bu cihaza henüz bir Wi-Fi (KDE Connect) kimliği bağlanmamış. '+ Yeni Cihaz Ekle' üzerinden mevcut cihazla birleştirin.")),
            (not reachable, _("Çevrimdışı"), _("Telefonunuz aynı Wi-Fi ağında erişilebilir değil. Telefon ve bilgisayarın aynı ağda olduğunu doğrulayıp 'Ağı Yeniden Tara'ya tıklayın.")),
            (not paired, _("Çevrimiçi — Eşleştirme Onayı Bekleniyor"), _("Cihaz Wi-Fi ağında görüldü ancak KDE Connect eşleştirmesi tamamlanmamış. Telefonunuzdan eşleştirme isteğini onaylayın.")),
        ):
            if cond:
                self._status_labels["wifi"].set_text(wifi_txt)
                self._guide_lbl.set_text(guide_txt)
                return False
        sync_info = f" • {_('Profilde bazı eşitlemeler kapalı')}" if (self._profile is not None and (not self._profile.clipboard_sync_enabled or not self._profile.notification_sync_enabled)) else ""
        self._status_labels["wifi"].set_text(_("Çevrimiçi ve Eşleşmiş") + sync_info)
        self._guide_lbl.set_text("")
        return True

    def _toast(self, message: str) -> None:
        if self._on_toast is not None:
            self._on_toast(message)

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        if self._pair_timer: GLib.source_remove(self._pair_timer); self._pair_timer = 0
        if self._file_chooser is not None: self._file_chooser.destroy(); self._file_chooser = None

    def _on_pair_refresh_timeout(self) -> bool:
        self._pair_timer = 0
        self._refresh_state()
        return GLib.SOURCE_REMOVE

    def _on_request_pair_clicked(self, _btn: Gtk.Button) -> None:
        if not self._kde_id or not self._bridge.request_pairing(self._kde_id):
            self._toast(_("Eşleştirme isteği gönderilemedi."))
            return
        self._toast(_("Telefonunuza eşleştirme isteği gönderildi; telefon ekranından onaylayın."))
        if self._pair_timer:
            GLib.source_remove(self._pair_timer)
        self._pair_timer = GLib.timeout_add(3000, self._on_pair_refresh_timeout)

    def _on_accept_pair_clicked(self, _btn: Gtk.Button) -> None:
        if not self._kde_id or not self._bridge.accept_pairing(self._kde_id):
            self._toast(_("Gelen eşleştirme isteği onaylanamadı."))
            return
        self._toast(_("Eşleştirme onaylandı."))
        self._refresh_state()

    def _on_rescan_clicked(self, _btn: Gtk.Button) -> None:
        self._bridge.force_refresh()
        self._refresh_state()
        self._toast(_("KDE Connect ağı yeniden tarandı."))

    def _run_kde_action(self, action: Callable[[str], bool], ok_msg: str, err_msg: str) -> None:
        self._toast(ok_msg if (bool(self._kde_id) and action(self._kde_id)) else err_msg)

    def _on_send_file_clicked(self, _btn: Gtk.Button) -> None:
        if not self._kde_id:
            return
        top = self.get_toplevel()
        chooser = Gtk.FileChooserNative.new(
            _("Telefona Gönderilecek Dosyaları Seçin"), top if isinstance(top, Gtk.Window) else None,
            Gtk.FileChooserAction.OPEN, _("Gönder"), _("İptal"),
        )
        chooser.set_select_multiple(True); chooser.set_modal(True)
        self._file_chooser = chooser
        chooser.connect("response", self._on_file_dialog_response); chooser.show()

    def _on_file_dialog_response(self, dlg: Gtk.FileChooserNative, response: int) -> None:
        paths = dlg.get_filenames() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else []
        dlg.destroy(); self._file_chooser = None
        if paths:
            self._send_file_list(paths)

    def _on_drag_data_received(self, _w: Gtk.Widget, context: Gdk.DragContext, _x: int, _y: int, data: Gtk.SelectionData, _info: int, time: int) -> None:
        uris = [u for u in (data.get_uris() or []) if u.strip()]
        ok = bool(uris and self._kde_id)
        if ok:
            self._send_file_list(uris)
        elif not self._kde_id:
            self._toast(_("Dosya göndermek için cihazın Wi-Fi köprüsü bağlı olmalıdır."))
        Gtk.drag_finish(context, ok, False, time)

    def _send_file_list(self, items: list[str]) -> None:
        if not self._kde_id:
            return
        sent = sum(1 for item in items if self._bridge.share_file(self._kde_id, item))
        if sent == len(items):
            self._toast(_("{count} dosya cihaza gönderildi.").format(count=sent))
        elif sent > 0:
            self._toast(_("{sent}/{total} dosya gönderildi.").format(sent=sent, total=len(items)))
        else:
            self._toast(_("Dosya gönderimi başarısız oldu."))

    def _on_share_submit(self, _btn: Gtk.Button | None) -> None:
        text = self._share_entry.get_text().strip()
        if not text or not self._kde_id:
            return
        is_url = text.startswith(("http://", "https://"))
        ok = self._bridge.share_url(self._kde_id, text) if is_url else self._bridge.share_text(self._kde_id, text)
        if ok:
            self._share_entry.set_text("")
        self._toast((_("Bağlantı cihaza gönderildi.") if is_url else _("Metin cihaza gönderildi.")) if ok else _("Paylaşım gönderilemedi."))

    def _set_notif_placeholder(self, text: str) -> None:
        for child in self._notif_list.get_children():
            self._notif_list.remove(child)
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        lbl = _dim(text, xalign=0.0, wrap=True); _pad(lbl, 10, 12)
        row.add(lbl); self._notif_list.add(row); self._notif_list.show_all()

    def _refresh_notifications(self, *, notify: bool) -> None:
        if not self._kde_id:
            return
        items = self._bridge.list_notifications(self._kde_id)
        if not items:
            self._set_notif_placeholder(_("Aktif telefon bildirimi yok."))
        else:
            for child in self._notif_list.get_children():
                self._notif_list.remove(child)
            for item in items:
                self._notif_list.add(self._build_notif_row(item))
            self._notif_list.show_all()
        if notify:
            self._toast(_("{count} aktif bildirim yüklendi.").format(count=len(items)))

    def _build_notif_row(self, notif: KdeNotification) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10); _pad(hbox, 8, 12)
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        hdr = f"{notif.app_name} — {notif.title}" if (notif.app_name and notif.title) else (notif.title or notif.app_name or _("Bildirim"))
        t_lbl = Gtk.Label(xalign=0.0, wrap=True); t_lbl.set_markup(f"<b>{GLib.markup_escape_text(hdr)}</b>")
        text_box.pack_start(t_lbl, False, False, 0)
        if notif.text:
            text_box.pack_start(_dim(notif.text, xalign=0.0, wrap=True), False, False, 0)
        hbox.pack_start(text_box, True, True, 0)
        acts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        if notif.reply_id:
            reply_btn = Gtk.Button(label=_("Yanıtla"))
            reply_btn.connect("clicked", lambda _b, n=notif: self._prompt_reply(n))
            acts.pack_start(reply_btn, False, False, 0)
        dismiss_btn = Gtk.Button(label=_("Kapat"))
        dismiss_btn.connect("clicked", lambda _b, nid=notif.notification_id: self._dismiss_notif(nid))
        acts.pack_start(dismiss_btn, False, False, 0)
        hbox.pack_end(acts, False, False, 0); row.add(hbox)
        return row

    def _dismiss_notif(self, notification_id: str) -> None:
        if self._kde_id and self._bridge.dismiss_notification(self._kde_id, notification_id):
            self._toast(_("Bildirim kapatıldı.")); self._refresh_notifications(notify=False)
        else:
            self._toast(_("Bildirim kapatılamadı."))

    def _prompt_reply(self, notif: KdeNotification) -> None:
        if not self._kde_id or not notif.reply_id:
            return
        top = self.get_toplevel()
        dlg = Gtk.Dialog(title=_("Bildirimi Yanıtla"), transient_for=top if isinstance(top, Gtk.Window) else None, modal=True)
        dlg.set_default_size(360, -1)
        dlg.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Gönder"), Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        area = dlg.get_content_area(); area.set_spacing(8); _pad(area, 12, 12)
        area.pack_start(Gtk.Label(label=f"{notif.app_name}: {notif.title}".strip(": "), xalign=0.0, wrap=True), False, False, 0)
        entry = Gtk.Entry(activates_default=True, placeholder_text=_("Yanıtınızı yazın..."))
        area.pack_start(entry, False, False, 0)
        dlg.connect("response", self._on_reply_response, notif.reply_id, entry)
        dlg.show_all(); dlg.present()

    def _on_reply_response(self, dlg: Gtk.Dialog, response: int, reply_id: str, entry: Gtk.Entry) -> None:
        msg = entry.get_text().strip()
        dlg.destroy()
        if response == Gtk.ResponseType.OK and msg and self._kde_id:
            ok = self._bridge.reply_notification(self._kde_id, reply_id, msg)
            self._toast(_("Yanıt gönderildi.") if ok else _("Yanıt gönderilemedi."))
            if ok:
                self._refresh_notifications(notify=False)


__all__ = ["BridgePanel"]
