"""5 adımlı rehberli cihaz kurulum, KDE Connect ve ADB doğrulama sihirbazı."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import gi; gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron.core.models import DetectedDevice, DeviceIdentity, DeviceRecord
from paron.core.registry import DeviceRegistry
from paron.engines.kdeconnect_bridge import KdeConnectBridge
from paron.engines.wireless_adb import adb_connect_wireless, adb_pair_wireless
from paron.i18n import _
from paron.ui.pairing_guides import (
    STEP_TITLES, StepIndicator, build_guest_empty_state, build_step1_guides, build_step3_guide_card,
    build_step4_guide_card, build_step5_summary_card, device_key, device_title, dim_label, find_identity,
    format_channels, hbox, make_card, pack_box, sep_header, set_bold, set_msg, update_step5_summary, vbox, wrap_scroll,
)

_STEP_ORDER: tuple[str, ...] = ("step1", "step2", "step3", "step4", "step5")

class PairingDialog(Gtk.Dialog):
    """5 adımlı rehberli cihaz kurulum ve eşleştirme sihirbazı."""

    def __init__(
        self, guests: Sequence[DetectedDevice], on_rescan: Callable[[], None],
        on_pair: Callable[[DetectedDevice, str], None], parent: Gtk.Window | None = None,
        bridge: KdeConnectBridge | None = None, registry: DeviceRegistry | None = None,
        trusted_devices: Sequence[DeviceRecord] = (), on_attach: Callable[[str, DetectedDevice], None] | None = None,
    ) -> None:
        super().__init__(title=_("Yeni Cihaz Ekle"), transient_for=parent, modal=parent is not None)
        self.set_default_size(640, 620)
        self._on_rescan, self._on_pair, self._bridge, self._registry, self._on_attach = on_rescan, on_pair, bridge, registry, on_attach
        self._trusted: list[DeviceRecord] = list(trusted_devices) or (registry.list_trusted_devices() if registry is not None else [])
        self._guests: list[DetectedDevice] = []; self._active_guest: DetectedDevice | None = None
        self._selected_index, self._step, self._wireless_adb_serial = 0, "step1", ""
        self._updating_name = self._destroyed = self._saved = self._wifi_paired = False
        self._ip_timer = self._kde_timer = self._step3_gen = 0
        self._radios: list[Gtk.RadioButton] = []

        header = Gtk.HeaderBar(show_close_button=True, title=_("Yeni Cihaz Ekle"))
        rescan_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        rescan_btn.set_tooltip_text(_("Yeniden Tara")); rescan_btn.connect("clicked", lambda _b: self._on_rescan())
        header.pack_end(rescan_btn); self.set_titlebar(header)

        self._step_indicator = StepIndicator()
        self._step_title_lbl = Gtk.Label(xalign=0.0, margin_top=2, margin_bottom=10, margin_start=16, margin_end=16)
        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        for name, widget in (("step1", self._build_step1()), ("step2", self._build_step2()), ("step3", self._build_step3()), ("step4", self._build_step4()), ("step5", self._build_step5())):
            page = wrap_scroll(widget); page.show_all(); self._stack.add_named(page, name)

        area = self.get_content_area(); area.set_border_width(0)
        pack_box(area, self._step_indicator, self._step_title_lbl, Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        area.pack_start(self._stack, True, True, 0)
        pack_box(area, Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), self._build_footer())
        self.connect("response", lambda _d, _r: self.destroy()); self.connect("destroy", self._on_destroy)
        self.update_guests(guests); self._go_step("step1")

    def _build_step1(self) -> Gtk.Widget:
        wifi_card, usb_card, self._step1_ready_card, self._prep_check = build_step1_guides()
        self._prep_check.connect("toggled", lambda _b: self._sync_nav())
        return pack_box(vbox(12, margin=(12, 16)), wifi_card, usb_card, self._step1_ready_card, self._prep_check)

    def _build_step2(self) -> Gtk.Widget:
        outer, top_row = vbox(10, margin=(12, 16)), hbox(8)
        rescan_btn = Gtk.Button(label=_("Yeniden Tara")); rescan_btn.connect("clicked", lambda _b: self._on_rescan())
        top_row.pack_start(dim_label(_("USB veya Wi-Fi ile görülen cihazı seçin ya da IP ile ekleyin."), xalign=0.0, wrap=True), True, True, 0)
        top_row.pack_end(rescan_btn, False, False, 0)

        self._guest_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        sc = Gtk.ScrolledWindow(); sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC); sc.set_shadow_type(Gtk.ShadowType.IN)
        sc.set_min_content_height(130); sc.set_propagate_natural_height(True); sc.set_max_content_height(220)
        self._guest_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self._guest_list.set_header_func(sep_header, None); self._guest_list.connect("row-selected", self._on_row_selected)
        sc.add(self._guest_list); sc.show_all(); self._guest_stack.add_named(build_guest_empty_state(self._on_rescan), "empty"); self._guest_stack.add_named(sc, "list")

        self._ip_box, ip_row = vbox(4, no_show_all=True), hbox(8)
        self._ip_entry = Gtk.Entry(placeholder_text=_("Wi-Fi IP ile Bul (örn. 192.168.1.35)")); self._ip_entry.connect("activate", self._on_add_ip_clicked)
        self._ip_btn = Gtk.Button(label=_("IP Ekle")); self._ip_btn.connect("clicked", self._on_add_ip_clicked)
        ip_row.pack_start(self._ip_entry, True, True, 0); ip_row.pack_start(self._ip_btn, False, False, 0); ip_row.show_all()
        ip_hint = dim_label(_("Otomatik bulunmazsa telefonda Ayarlar → Wi-Fi → bağlı ağ ayrıntılarından IP adresini girin."), xalign=0.0, wrap=True); ip_hint.show()
        self._ip_status_lbl = dim_label("", xalign=0.0, wrap=True, no_show_all=True)
        pack_box(self._ip_box, ip_row, ip_hint, self._ip_status_lbl)
        if self._bridge is not None: self._ip_box.show()

        mode_box = vbox(6)
        self._new_mode_radio = Gtk.RadioButton.new_with_label(None, _("Yeni Cihaz Olarak Ekle")); self._new_mode_radio.connect("toggled", lambda _b: self._sync_mode_ui())
        self._name_entry = Gtk.Entry(placeholder_text=_("Cihaz Adı")); self._name_entry.connect("changed", lambda _e: self._sync_nav() if not self._updating_name else None)
        self._merge_box = vbox(6, no_show_all=True)
        self._merge_mode_radio = Gtk.RadioButton.new_with_label_from_widget(self._new_mode_radio, _("Mevcut Cihaza Bağla (USB + Wi-Fi Birleştir)")); self._merge_mode_radio.connect("toggled", lambda _b: self._sync_mode_ui())
        self._merge_combo = Gtk.ComboBoxText(); self._merge_combo.connect("changed", lambda _c: self._sync_nav())
        for w in (self._merge_mode_radio, self._merge_combo): w.show(); self._merge_box.pack_start(w, False, False, 0)
        pack_box(mode_box, self._new_mode_radio, self._name_entry, self._merge_box)
        outer.pack_start(top_row, False, False, 0); outer.pack_start(self._guest_stack, True, True, 0)
        return pack_box(outer, self._ip_box, mode_box)

    def _build_step3(self) -> Gtk.Widget:
        self._step3_dev_lbl, self._step3_status_lbl = Gtk.Label(xalign=0.0, wrap=True), Gtk.Label(xalign=0.0, wrap=True)
        self._step3_hint_lbl, self._step3_feedback_lbl = dim_label("", xalign=0.0, wrap=True), dim_label("", xalign=0.0, wrap=True, no_show_all=True)
        self._step3_actions_box = hbox(8, no_show_all=True)
        for label, cb in ((_("Eşleştirme İsteği Gönder"), lambda _b: self._on_kde_action(True)), (_("Gelen İsteği Onayla"), lambda _b: self._on_kde_action(False)), (_("Durumu Kontrol Et"), self._on_kde_check_clicked)):
            b = Gtk.Button(label=label); b.connect("clicked", cb); b.show(); self._step3_actions_box.pack_start(b, False, False, 0)
        self._skip_wifi_check = Gtk.CheckButton(label=_("Wi-Fi eşleştirmeyi şimdilik atla"), no_show_all=True); self._skip_wifi_check.connect("toggled", lambda _b: self._sync_nav())
        return pack_box(vbox(12, margin=(12, 16)), self._step3_dev_lbl, build_step3_guide_card(), make_card(_("Canlı Eşleştirme Durumu"), (self._step3_status_lbl, self._step3_hint_lbl, self._step3_actions_box, self._step3_feedback_lbl)), self._skip_wifi_check)

    def _build_step4(self) -> Gtk.Widget:
        self._step4_dev_lbl, self._step4_ready_lbl = Gtk.Label(xalign=0.0, wrap=True), Gtk.Label(xalign=0.0, wrap=True)
        self._step4_ready_card = make_card(_("ADB Durumu"), (self._step4_ready_lbl,)); self._step4_ready_card.set_no_show_all(True)
        self._step4_form_box = vbox(10, no_show_all=True)
        usb_btn = Gtk.Button(label=_("USB ADB Durumunu Kontrol Et"), halign=Gtk.Align.START); usb_btn.connect("clicked", lambda _b: self._on_rescan())
        self._step4_usb_hint_lbl = dim_label(_("USB kablosu algılandı. Telefondaki 'USB hata ayıklamaya izin verilsin mi?' istemini onaylayın."), xalign=0.0, wrap=True, no_show_all=True)
        row_a, row_b = hbox(8), hbox(8)
        self._adb_pair_addr, self._adb_pair_code = Gtk.Entry(placeholder_text=_("Eşleme IP:Port (ör. 192.168.1.35:37123)")), Gtk.Entry(placeholder_text=_("6 Haneli Kod"), max_length=12, width_chars=12)
        self._adb_pair_btn = Gtk.Button(label=_("Eşle")); self._adb_pair_btn.connect("clicked", self._on_adb_pair_clicked)
        row_a.pack_start(self._adb_pair_addr, True, True, 0); pack_box(row_a, self._adb_pair_code, self._adb_pair_btn)
        self._adb_conn_addr, self._adb_conn_btn = Gtk.Entry(placeholder_text=_("Bağlantı IP:Port (ör. 192.168.1.35:41235)")), Gtk.Button(label=_("Bağla"))
        self._adb_conn_btn.connect("clicked", self._on_adb_connect_clicked)
        row_b.pack_start(self._adb_conn_addr, True, True, 0); row_b.pack_start(self._adb_conn_btn, False, False, 0)
        self._skip_adb_check = Gtk.CheckButton(label=_("ADB kurulumunu şimdilik atla (sonra eklenebilir)")); self._skip_adb_check.connect("toggled", lambda _b: self._sync_nav())
        pack_box(self._step4_form_box, usb_btn, self._step4_usb_hint_lbl, Gtk.Label(label=_("Kablosuz ADB — Satır A (Tek Seferlik Eşleme):"), xalign=0.0), row_a, Gtk.Label(label=_("Kablosuz ADB — Satır B (Bağlantı):"), xalign=0.0), row_b, self._skip_adb_check).show_all()
        self._step4_usb_hint_lbl.hide(); self._step4_status_lbl = dim_label("", xalign=0.0, wrap=True, no_show_all=True)
        return pack_box(vbox(12, margin=(12, 16)), self._step4_dev_lbl, build_step4_guide_card(), self._step4_ready_card, self._step4_form_box, self._step4_status_lbl)

    def _build_step5(self) -> Gtk.Widget:
        card, self._sum_target_lbl, self._sum_wifi_lbl, self._sum_adb_lbl, note, self._step5_error_lbl = build_step5_summary_card()
        return pack_box(vbox(12, margin=(12, 16)), card, note, self._step5_error_lbl)

    def _build_footer(self) -> Gtk.Box:
        bar = hbox(8, margin=(10, 16)); cancel_btn = Gtk.Button(label=_("İptal")); cancel_btn.connect("clicked", lambda _b: self.destroy())
        self._back_btn, self._next_btn, self._finish_btn = Gtk.Button(label=_("Geri"), no_show_all=True), Gtk.Button(label=_("İleri"), no_show_all=True), Gtk.Button(label=_("Tamamla"), no_show_all=True)
        self._back_btn.connect("clicked", lambda _b: self._go_step(_STEP_ORDER[max(0, _STEP_ORDER.index(self._step) - 1)]))
        self._next_btn.connect("clicked", lambda _b: self._go_step(_STEP_ORDER[min(len(_STEP_ORDER) - 1, _STEP_ORDER.index(self._step) + 1)]))
        self._finish_btn.connect("clicked", self._on_finish_clicked)
        bar.pack_start(cancel_btn, False, False, 0)
        for b in (self._finish_btn, self._next_btn, self._back_btn): bar.pack_end(b, False, False, 0)
        return bar

    def _go_step(self, step: str) -> None:
        self._step = step; self._step_indicator.set_active_step(step)
        set_bold(self._step_title_lbl, STEP_TITLES[step]); self._stack.set_visible_child_name(step); self._refresh_active_step()

    def _refresh_active_step(self) -> None:
        if self._step == "step1":
            has_guest = bool(self._guests)
            self._step1_ready_card.set_visible(has_guest); self._prep_check.set_visible(not has_guest)
        elif fn := {"step3": self._refresh_step3, "step4": self._refresh_step4, "step5": self._refresh_step5}.get(self._step):
            fn()
        self._sync_nav()

    def _is_step2_valid(self) -> bool:
        if self._current_device() is None: return False
        is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
        return bool(self._merge_combo.get_active_id()) if is_merge else bool(self._name_entry.get_text().strip())

    def _adb_serial(self) -> str:
        dev = self._current_device()
        return self._wireless_adb_serial or (find_identity(dev, "adb_serial") if dev and dev.adb_authorized else "")

    def _sync_nav(self) -> None:
        dev, step2_ok = self._current_device(), self._is_step2_valid()
        has_wifi = dev is not None and "wifi" in dev.channels
        gates = {"step1": bool(self._guests) or self._prep_check.get_active(), "step2": step2_ok,
                 "step3": (not has_wifi) or self._wifi_paired or self._skip_wifi_check.get_active(),
                 "step4": bool(self._adb_serial()) or self._skip_adb_check.get_active()}
        self._back_btn.set_visible(self._step != "step1"); self._next_btn.set_visible(self._step != "step5")
        self._next_btn.set_sensitive(gates.get(self._step, True))
        self._finish_btn.set_visible(self._step == "step5"); self._finish_btn.set_sensitive(step2_ok)

    def _current_device(self) -> DetectedDevice | None:
        return self._guests[self._selected_index] if 0 <= self._selected_index < len(self._guests) else self._active_guest

    def update_guests(self, guests: Sequence[DetectedDevice]) -> None:
        """Misafir cihaz listesini ve mevcut adım durumunu anlık günceller."""
        prev_keys = device_key(self._active_guest); self._guests, self._radios = list(guests), []
        for child in self._guest_list.get_children(): self._guest_list.remove(child)
        if not self._guests:
            self._active_guest, self._wifi_paired = None, False
            self._guest_stack.set_visible_child_name("empty"); self._refresh_trusted_combo(); self._refresh_active_step(); return

        matched = next((idx for idx, d in enumerate(self._guests) if device_key(d) & prev_keys), None)
        self._selected_index = matched if matched is not None else min(self._selected_index, len(self._guests) - 1)
        first_radio: Gtk.RadioButton | None = None
        for idx, dev in enumerate(self._guests):
            row, row_box = Gtk.ListBoxRow(), hbox(10, margin=(8, 10))
            radio = Gtk.RadioButton.new_from_widget(first_radio); first_radio = radio if first_radio is None else first_radio
            radio.set_active(idx == self._selected_index); radio.connect("toggled", self._on_radio_toggled, idx); self._radios.append(radio)
            t_lbl = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END); set_bold(t_lbl, device_title(dev))
            meta = " ".join(p for p in (dev.manufacturer, dev.model) if p)
            info_box = pack_box(vbox(2), t_lbl, dim_label(f"{meta} • {format_channels(dev)}" if meta else format_channels(dev), xalign=0.0, ellipsize=Pango.EllipsizeMode.END))
            row_box.pack_start(radio, False, False, 0); row_box.pack_start(info_box, True, True, 0)
            row.add(row_box); row.show_all(); self._guest_list.add(row)
            if idx == self._selected_index: self._guest_list.select_row(row)

        self._guest_stack.set_visible_child_name("list"); self._refresh_trusted_combo()
        self._apply_selected_device(preserve_name=self._step != "step2"); self._refresh_active_step()

    def _refresh_trusted_combo(self) -> None:
        if self._registry is not None: self._trusted = self._registry.list_trusted_devices()
        prev_id = self._merge_combo.get_active_id(); self._merge_combo.remove_all()
        for rec in self._trusted: self._merge_combo.append(rec.id, rec.display_name)
        if self._trusted:
            self._merge_combo.set_active_id(prev_id)
            if self._merge_combo.get_active_id() is None: self._merge_combo.set_active(0)
            self._merge_box.show()
        else:
            self._new_mode_radio.set_active(True); self._merge_box.hide()
        self._sync_mode_ui()

    def _on_row_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is not None and 0 <= (idx := row.get_index()) < len(self._radios): self._radios[idx].set_active(True)

    def _on_radio_toggled(self, button: Gtk.RadioButton, idx: int) -> None:
        if button.get_active(): self._selected_index = idx; self._apply_selected_device(preserve_name=False)

    def _apply_selected_device(self, *, preserve_name: bool) -> None:
        if not (0 <= self._selected_index < len(self._guests)): return
        dev = self._guests[self._selected_index]
        if device_key(dev) != device_key(self._active_guest): self._wifi_paired = False
        self._active_guest = dev
        if not preserve_name or not self._name_entry.get_text().strip():
            self._updating_name = True
            try: self._name_entry.set_text(device_title(dev))
            finally: self._updating_name = False
        self._sync_nav()

    def _sync_mode_ui(self) -> None:
        is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
        self._name_entry.set_sensitive(not is_merge); self._merge_combo.set_sensitive(is_merge); self._sync_nav()

    def _run_bg(self, name: str, work: Callable[[], Any], on_done: Callable[[Any], None]) -> None:
        threading.Thread(target=lambda: GLib.idle_add(lambda r: (on_done(r) if not self._destroyed else None, GLib.SOURCE_REMOVE)[1], work()), name=name, daemon=True).start()

    def _set_step3_msg(self, status: str, hint: str, *, show_actions: bool, show_skip: bool) -> None:
        self._step3_status_lbl.set_text(status); self._step3_hint_lbl.set_text(hint)
        self._step3_actions_box.set_visible(show_actions); self._skip_wifi_check.set_visible(show_skip)

    def _apply_step3_state(self, state: Any) -> None:
        paired = bool(state is not None and getattr(state, "is_paired", getattr(state, "paired", False)))
        self._wifi_paired = paired
        if paired:
            self._step3_status_lbl.set_markup(f"<span foreground='#1f8a5b'><b>{GLib.markup_escape_text(_('Eşleşti ✓'))}</b></span>")
            self._step3_hint_lbl.set_text(_("KDE Connect Wi-Fi köprüsü hazır. 'İleri' ile devam edebilirsiniz."))
            self._step3_actions_box.show(); self._skip_wifi_check.hide()
        elif state is not None and not getattr(state, "is_reachable", getattr(state, "reachable", True)):
            self._set_step3_msg(_("Durum: Cihaza şu anda erişilemiyor"), _("Telefon ve bilgisayarın aynı Wi-Fi ağında olduğundan emin olup 'Durumu Kontrol Et'e tıklayın."), show_actions=True, show_skip=True)
        else:
            self._set_step3_msg(_("Durum: Onay Bekleniyor"), _("Eşleştirme isteği gönderip telefonunuzdan onaylayın veya telefondan gelen isteği onaylayın."), show_actions=True, show_skip=True)
        self._sync_nav()

    def _refresh_step3(self) -> None:
        dev, kde_id = self._current_device(), find_identity(self._current_device(), "kdeconnect_id")
        set_bold(self._step3_dev_lbl, device_title(dev) if dev else _("Seçili Cihaz"))
        if not dev or "wifi" not in dev.channels:
            self._step3_gen += 1; self._wifi_paired = False
            self._set_step3_msg(_("Wi-Fi (KDE Connect) kanalı algılanmadı."), _("Bu cihaz yalnızca USB ile bağlı görünüyor; doğrudan 'İleri' ile devam edebilirsiniz."), show_actions=False, show_skip=False); return
        if self._bridge is None or not kde_id:
            self._step3_gen += 1; self._wifi_paired = False
            self._set_step3_msg(_("Durum: KDE Connect kimliği veya servisi henüz hazır değil"), _("İsterseniz 'Wi-Fi eşleştirmeyi şimdilik atla' kutusunu işaretleyip devam edebilirsiniz."), show_actions=False, show_skip=True); return
        cached_fn = getattr(self._bridge, "get_cached_device_state", None)
        self._apply_step3_state(cached_fn(kde_id) if callable(cached_fn) else None)
        self._step3_gen += 1; gen, bridge = self._step3_gen, self._bridge
        self._run_bg("paron-pair-kde-state", lambda: bridge.get_device_state(kde_id), lambda st: self._apply_step3_state(st) if gen == self._step3_gen else None)

    def _refresh_step4(self) -> None:
        dev, adb_serial = self._current_device(), self._adb_serial()
        set_bold(self._step4_dev_lbl, device_title(dev) if dev else _("Seçili Cihaz"))
        self._step4_ready_card.set_visible(bool(adb_serial)); self._step4_form_box.set_visible(not adb_serial)
        if adb_serial:
            self._step4_ready_lbl.set_markup(f"<span foreground='#1f8a5b'><b>{GLib.markup_escape_text(_('✓ ADB Bağlantısı Doğrulandı'))}</b></span> ({GLib.markup_escape_text(adb_serial)})")
        else:
            self._step4_usb_hint_lbl.set_visible(bool(dev and "adb" in dev.channels and not dev.adb_authorized))

    def _refresh_step5(self) -> None:
        dev = self._current_device(); is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
        target = (self._merge_combo.get_active_text() or "") if is_merge else self._name_entry.get_text().strip()
        update_step5_summary(self._sum_target_lbl, self._sum_wifi_lbl, self._sum_adb_lbl, is_merge=is_merge, target=target, wifi_ok=bool(dev and "wifi" in dev.channels and self._wifi_paired), adb_ok=bool(self._adb_serial()))

    def _start_timer(self, attr: str, cb: Callable[[], None]) -> None:
        if prev := getattr(self, attr): GLib.source_remove(prev)
        setattr(self, attr, GLib.timeout_add(2500, lambda: (setattr(self, attr, 0), cb(), GLib.SOURCE_REMOVE)[2]))

    def _on_add_ip_clicked(self, _widget: Gtk.Widget | None = None) -> None:
        if self._bridge is None: return
        ip_text, bridge = self._ip_entry.get_text(), self._bridge
        self._ip_btn.set_sensitive(False); set_msg(self._ip_status_lbl, _("IP ekleniyor..."))
        self._run_bg("paron-pair-ip", lambda: bridge.add_custom_device_ip(ip_text), lambda ok: (self._ip_btn.set_sensitive(True), (set_msg(self._ip_status_lbl, _("IP eklendi, cihaz aranıyor...")), self._start_timer("_ip_timer", self._on_rescan)) if ok else set_msg(self._ip_status_lbl, _("Geçerli bir IP adresi veya sunucu adı girin."))))

    def _on_kde_action(self, request: bool) -> None:
        if self._bridge is None or not (kde_id := find_identity(self._current_device(), "kdeconnect_id")): return
        fn = self._bridge.request_pairing if request else self._bridge.accept_pairing
        self._step3_actions_box.set_sensitive(False)
        set_msg(self._step3_feedback_lbl, _("Eşleştirme isteği gönderiliyor...") if request else _("Eşleştirme isteği onaylanıyor..."))
        def done(ok: bool) -> None:
            self._step3_actions_box.set_sensitive(True)
            msg = (_("Eşleştirme isteği gönderildi; telefonunuzdan onaylayın.") if ok else _("Eşleştirme isteği gönderilemedi.")) if request else (_("Gelen eşleştirme isteği onaylandı.") if ok else _("Gelen eşleştirme isteği onaylanamadı."))
            set_msg(self._step3_feedback_lbl, msg)
            if request and ok: self._start_timer("_kde_timer", lambda: (self._on_rescan(), self._refresh_step3()))
            elif not request: self._refresh_step3()
        self._run_bg("paron-pair-kde-act", lambda: fn(kde_id), done)

    def _on_kde_check_clicked(self, _btn: Gtk.Button) -> None:
        if self._bridge is not None: self._run_bg("paron-pair-kde-chk", self._bridge.force_refresh, lambda _ok: (self._on_rescan(), self._refresh_step3()))
        else: self._on_rescan(); self._refresh_step3()

    def _run_adb_bg(self, btn: Gtk.Button, busy: str, work: Callable[[], tuple[bool, str]], on_done: Callable[[bool, str], None]) -> None:
        btn.set_sensitive(False); set_msg(self._step4_status_lbl, busy)
        self._run_bg("paron-pair-adb", work, lambda res: (btn.set_sensitive(True), on_done(res[0], res[1])))

    def _on_adb_pair_clicked(self, _btn: Gtk.Button) -> None:
        addr, code = self._adb_pair_addr.get_text().strip(), self._adb_pair_code.get_text().strip()
        self._run_adb_bg(self._adb_pair_btn, _("Kablosuz ADB eşleştiriliyor..."), lambda: adb_pair_wireless(addr, code), lambda ok, msg: set_msg(self._step4_status_lbl, _("Eşleme başarılı. Şimdi Satır B ile bağlanın.") if ok else msg))

    def _on_adb_connect_clicked(self, _btn: Gtk.Button) -> None:
        addr = self._adb_conn_addr.get_text().strip()
        def done(ok: bool, msg: str) -> None:
            set_msg(self._step4_status_lbl, msg)
            if ok: self._wireless_adb_serial = addr; self._on_rescan(); self._refresh_step4(); self._sync_nav()
        self._run_adb_bg(self._adb_conn_btn, _("Kablosuz ADB bağlanıyor..."), lambda: adb_connect_wireless(addr), done)

    def _with_wireless_adb(self, dev: DetectedDevice) -> DetectedDevice:
        if not self._wireless_adb_serial: return dev
        ids = dev.identities
        if not any(i.kind == "adb_serial" and i.value.strip() == self._wireless_adb_serial for i in ids):
            ids = (*ids, DeviceIdentity("adb_serial", self._wireless_adb_serial))
        channels = dev.channels if "adb" in dev.channels else frozenset({*dev.channels, "adb"})
        return replace(dev, identities=ids, channels=channels, adb_authorized=True)

    def _on_finish_clicked(self, _btn: Gtk.Button) -> None:
        if self._saved or (dev := self._current_device()) is None: return
        final_dev = self._with_wireless_adb(dev)
        if bool(self._trusted) and self._merge_mode_radio.get_active():
            if not (target_id := self._merge_combo.get_active_id()): return
            try:
                if self._on_attach is not None: self._on_attach(target_id, final_dev)
                elif self._registry is not None:
                    for ident in final_dev.identities: self._registry.attach_identity(target_id, ident)
            except ValueError as exc:
                set_msg(self._step5_error_lbl, str(exc)); return
            self._saved = True; self.destroy(); return
        if name := self._name_entry.get_text().strip():
            self._saved = True; self._on_pair(final_dev, name); self.destroy()

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        for attr in ("_ip_timer", "_kde_timer"):
            if tid := getattr(self, attr): GLib.source_remove(tid); setattr(self, attr, 0)
