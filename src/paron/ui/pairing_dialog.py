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
from paron.engines.wireless_adb import (
    adb_connect_wireless, adb_pair_and_connect, discover_kdeconnect_peer_ips, discover_mdns_pairing_endpoints,
)
from paron.i18n import _
from paron.ui.pairing_guides import (
    STEP_TITLES, StepIndicator, build_guest_empty_state, build_status_band, build_step1_guides,
    build_step2_guide_card, build_step3_guide_card, build_step3_widgets, build_step4_guide_card,
    build_step4_widgets, build_step5_summary_card, configure_wrap, device_key, device_title,
    dim_label, find_identity, format_channels, hbox, is_paired_state, is_reachable_state, pack_box,
    poll_step3_state, run_step3_auto_pair, sep_header, set_bold, set_msg, set_status_band,
    update_step5_summary, vbox, wrap_scroll,
)

_STEP_ORDER: tuple[str, ...] = ("step1", "step2", "step3", "step4", "step5")
_AUTO_PAIR_WAIT_MSG = _(
    "📱 Eşleştirme isteği telefonunuza otomatik gönderildi — telefon ekranında 'Kabul Et'e dokunun. Onayladığınızda Paron otomatik algılayacaktır."
)
_TIMER_ATTRS: tuple[str, ...] = ("_ip_timer", "_kde_timer", "_step3_poll_timer", "_step4_poll_timer")


class PairingDialog(Gtk.Dialog):
    """5 adımlı rehberli cihaz kurulum ve eşleştirme sihirbazı."""

    def __init__(
        self, guests: Sequence[DetectedDevice], on_rescan: Callable[[], None],
        on_pair: Callable[[DetectedDevice, str], None], parent: Gtk.Window | None = None,
        bridge: KdeConnectBridge | None = None, registry: DeviceRegistry | None = None,
        trusted_devices: Sequence[DeviceRecord] = (), on_attach: Callable[[str, DetectedDevice], None] | None = None,
    ) -> None:
        super().__init__(title=_("Yeni Cihaz Ekle"), transient_for=parent, modal=parent is not None)
        self.set_default_size(640, 580)
        self.set_size_request(560, 520)
        self._on_rescan, self._on_pair, self._bridge, self._registry, self._on_attach = on_rescan, on_pair, bridge, registry, on_attach
        self._trusted: list[DeviceRecord] = list(trusted_devices) or (registry.list_trusted_devices() if registry is not None else [])
        self._guests: list[DetectedDevice] = []; self._active_guest: DetectedDevice | None = None
        self._selected_index, self._step, self._wireless_adb_serial = 0, "step1", ""
        self._updating_name = self._destroyed = self._saved = self._wifi_paired = False
        self._ip_timer = self._kde_timer = self._step3_poll_timer = self._step4_poll_timer = 0
        self._step3_gen = self._step4_gen = 0
        self._step3_poll_inflight = self._step4_discovery_done = False
        self._step3_auto_sent_for = ""
        self._step4_peer_ips: list[str] = []
        self._radios: list[Gtk.RadioButton] = []

        header = Gtk.HeaderBar(show_close_button=True, title=_("Yeni Cihaz Ekle"))
        rescan_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        rescan_btn.set_tooltip_text(_("Yeniden Tara")); rescan_btn.connect("clicked", lambda _b: self._on_rescan())
        header.pack_end(rescan_btn); self.set_titlebar(header)

        self._step_indicator = StepIndicator()
        self._step_title_lbl = configure_wrap(Gtk.Label(xalign=0.0, margin_top=2, margin_bottom=10, margin_start=16, margin_end=16))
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
        status_card, self._step1_status_lbl, self._step1_detail_lbl, info_card, self._prep_check = build_step1_guides()
        self._prep_check.connect("toggled", lambda _b: self._sync_nav())
        return pack_box(vbox(12, margin=(12, 16)), status_card, info_card, self._prep_check)

    def _build_step2(self) -> Gtk.Widget:
        outer, top_row = vbox(8, margin=(10, 16)), hbox(8)
        status_card, self._step2_status_lbl, self._step2_detail_lbl = build_status_band()
        rescan_btn = Gtk.Button(label=_("Yeniden Tara")); rescan_btn.connect("clicked", lambda _b: self._on_rescan())
        top_row.pack_start(dim_label(_("Aynı Wi-Fi ağında görülen cihazı seçin, IP ile ekleyin veya dilerseniz USB kablo kullanın."), xalign=0.0, wrap=True), True, True, 0)
        top_row.pack_end(rescan_btn, False, False, 0)

        self._guest_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        sc = Gtk.ScrolledWindow(); sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC); sc.set_shadow_type(Gtk.ShadowType.IN)
        sc.set_min_content_height(120); sc.set_propagate_natural_height(True); sc.set_max_content_height(200)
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
        self._name_entry = Gtk.Entry(placeholder_text=_("Cihaz Adı")); self._name_entry.connect("changed", lambda _e: self._on_name_changed())
        self._merge_box = vbox(6, no_show_all=True)
        self._merge_mode_radio = Gtk.RadioButton.new_with_label_from_widget(self._new_mode_radio, _("Mevcut Cihaza Bağla (USB + Wi-Fi Birleştir)")); self._merge_mode_radio.connect("toggled", lambda _b: self._sync_mode_ui())
        if isinstance(radio_lbl := self._merge_mode_radio.get_child(), Gtk.Label):
            configure_wrap(radio_lbl)
        self._merge_combo = Gtk.ComboBoxText(); self._merge_combo.connect("changed", lambda _c: self._on_merge_changed())
        for w in (self._merge_mode_radio, self._merge_combo): w.show(); self._merge_box.pack_start(w, False, False, 0)
        pack_box(mode_box, self._new_mode_radio, self._name_entry, self._merge_box)
        pack_box(outer, status_card, build_step2_guide_card(), top_row)
        outer.pack_start(self._guest_stack, True, True, 0)
        return pack_box(outer, self._ip_box, mode_box)

    def _build_step3(self) -> Gtk.Widget:
        (self._step3_dev_lbl, status_card, self._step3_status_lbl, self._step3_hint_lbl,
         self._step3_actions_box, self._step3_retry_btn, self._step3_feedback_lbl, self._skip_wifi_check) = build_step3_widgets(
            self._on_kde_retry_clicked, lambda _b: self._sync_nav(),
        )
        return pack_box(vbox(12, margin=(12, 16)), self._step3_dev_lbl, status_card, build_step3_guide_card(), self._skip_wifi_check)

    def _build_step4(self) -> Gtk.Widget:
        (self._step4_dev_lbl, status_card, self._step4_status_lbl, self._step4_detail_lbl,
         self._step4_form_box, self._adb_pair_addr, self._adb_pair_code, self._adb_pair_btn,
         self._step4_feedback_lbl, self._adb_manual_expander, self._adb_conn_addr, self._adb_conn_btn) = build_step4_widgets(
            self._on_adb_pair_clicked, self._on_adb_connect_clicked, lambda _b: self._on_rescan(),
        )
        return pack_box(vbox(10, margin=(10, 16)), self._step4_dev_lbl, status_card, build_step4_guide_card(), self._step4_form_box)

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

    def _cancel_timer(self, attr: str) -> None:
        if tid := getattr(self, attr, 0): GLib.source_remove(tid); setattr(self, attr, 0)

    def _stop_all_timers(self) -> None:
        for attr in _TIMER_ATTRS: self._cancel_timer(attr)
        self._step3_gen += 1; self._step4_gen += 1; self._step3_poll_inflight = False

    def _start_poll(self, attr: str, interval_ms: int, cb: Callable[[], bool]) -> None:
        self._cancel_timer(attr)
        if self._destroyed: return
        holder = [0]
        def _tick() -> bool:
            if self._destroyed or getattr(self, attr, 0) != holder[0]: return GLib.SOURCE_REMOVE
            if not cb():
                if getattr(self, attr, 0) == holder[0]: setattr(self, attr, 0)
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        holder[0] = GLib.timeout_add(interval_ms, _tick); setattr(self, attr, holder[0])

    def _go_step(self, step: str) -> None:
        self._stop_all_timers()
        self._step = step; self._step_indicator.set_active_step(step)
        set_bold(self._step_title_lbl, STEP_TITLES[step]); self._stack.set_visible_child_name(step); self._refresh_active_step()

    def _refresh_active_step(self) -> None:
        if self._step == "step1":
            has_guest = bool(self._guests)
            if has_guest:
                set_status_band(self._step1_status_lbl, self._step1_detail_lbl, _("✓ Bir cihaz şimdiden algılandı"), _("Doğrudan 'İleri'ye basıp cihazınızı seçebilirsiniz."), ok=True)
            else:
                set_status_band(self._step1_status_lbl, self._step1_detail_lbl, _("○ Hazırlık bekleniyor"), _("Aşağıdaki adımları tamamlayıp alttaki onay kutusunu işaretleyin."))
            self._prep_check.set_visible(not has_guest)
        elif fn := {"step2": self._refresh_step2, "step3": self._refresh_step3, "step4": self._refresh_step4, "step5": self._refresh_step5}.get(self._step):
            fn()
        self._sync_nav()

    def _refresh_step2(self) -> None:
        if not self._guests:
            set_status_band(self._step2_status_lbl, self._step2_detail_lbl, _("○ Yeni cihaz algılanmadı"), _("Telefonun aynı Wi-Fi ağında ve KDE Connect'in açık olduğundan emin olun ya da Wi-Fi IP adresini aşağıdan ekleyin."))
        elif self._is_step2_valid():
            is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
            detail = _("Mevcut cihaza birleştirilecek: {name}").format(name=self._merge_combo.get_active_text() or "-") if is_merge else _("Seçili: {name}").format(name=self._name_entry.get_text().strip())
            set_status_band(self._step2_status_lbl, self._step2_detail_lbl, _("✓ {count} cihaz algılandı").format(count=len(self._guests)), detail, ok=True)
        else:
            set_status_band(self._step2_status_lbl, self._step2_detail_lbl, _("● Cihaz seçildi, bilgi bekleniyor"), _("Devam etmek için bir cihaz adı yazın veya mevcut cihaz seçin."))

    def _is_step2_valid(self) -> bool:
        if self._current_device() is None: return False
        is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
        return bool(self._merge_combo.get_active_id()) if is_merge else bool(self._name_entry.get_text().strip())

    def _on_name_changed(self) -> None:
        if self._updating_name: return
        if self._step == "step2": self._refresh_step2()
        self._sync_nav()

    def _on_merge_changed(self) -> None:
        if self._step == "step2": self._refresh_step2()
        self._sync_nav()

    def _adb_serial(self) -> str:
        dev = self._current_device()
        return self._wireless_adb_serial or (find_identity(dev, "adb_serial") if dev and dev.adb_authorized else "")

    def _sync_nav(self) -> None:
        dev, step2_ok = self._current_device(), self._is_step2_valid()
        has_wifi = dev is not None and "wifi" in dev.channels
        gates = {"step1": bool(self._guests) or self._prep_check.get_active(), "step2": step2_ok, "step3": (not has_wifi) or self._wifi_paired or self._skip_wifi_check.get_active(), "step4": True}
        self._back_btn.set_visible(self._step != "step1"); self._next_btn.set_visible(self._step != "step5")
        self._next_btn.set_label(_("ADB Olmadan İleri") if self._step == "step4" and not self._adb_serial() else _("İleri"))
        self._next_btn.set_sensitive(gates.get(self._step, True))
        self._finish_btn.set_visible(self._step == "step5"); self._finish_btn.set_sensitive(step2_ok)

    def _current_device(self) -> DetectedDevice | None:
        return self._guests[self._selected_index] if 0 <= self._selected_index < len(self._guests) else self._active_guest

    def _reset_guest_state(self, *, active: DetectedDevice | None = None) -> None:
        self._step3_gen += 1; self._step4_gen += 1; self._step3_poll_inflight = False
        self._cancel_timer("_step3_poll_timer"); self._cancel_timer("_step4_poll_timer")
        self._active_guest, self._wifi_paired, self._step3_auto_sent_for = active, False, ""
        self._step4_discovery_done, self._step4_peer_ips, self._wireless_adb_serial = False, [], ""

    def update_guests(self, guests: Sequence[DetectedDevice]) -> None:
        """Misafir cihaz listesini ve mevcut adım durumunu anlık günceller."""
        prev_keys = device_key(self._active_guest); self._guests, self._radios = list(guests), []
        for child in self._guest_list.get_children(): self._guest_list.remove(child)
        if not self._guests:
            self._reset_guest_state(); self._guest_stack.set_visible_child_name("empty"); self._refresh_trusted_combo(); self._refresh_active_step(); return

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
        if button.get_active():
            if idx != self._selected_index:
                self._step3_gen += 1; self._step4_gen += 1; self._step3_poll_inflight = False
            self._selected_index = idx; self._apply_selected_device(preserve_name=False)

    def _apply_selected_device(self, *, preserve_name: bool) -> None:
        if not (0 <= self._selected_index < len(self._guests)): return
        dev = self._guests[self._selected_index]
        prev_keys, new_keys = device_key(self._active_guest), device_key(dev)
        if prev_keys and not (new_keys & prev_keys): self._reset_guest_state(active=dev)
        else: self._active_guest = dev
        if not preserve_name or not self._name_entry.get_text().strip():
            self._updating_name = True
            try: self._name_entry.set_text(device_title(dev))
            finally: self._updating_name = False
        if self._step == "step2": self._refresh_step2()
        self._sync_nav()

    def _sync_mode_ui(self) -> None:
        is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
        self._name_entry.set_sensitive(not is_merge); self._merge_combo.set_sensitive(is_merge)
        if self._step == "step2": self._refresh_step2()
        self._sync_nav()

    def _same_guest(self, keys: set[str]) -> bool:
        return not keys or bool(device_key(self._current_device()) & keys)

    def _run_bg(self, name: str, work: Callable[[], Any], on_done: Callable[[Any], None], on_error: Callable[[Exception], None] | None = None) -> None:
        def _worker() -> None:
            try: res = work()
            except Exception as exc:
                if on_error is not None: GLib.idle_add(lambda e=exc: (on_error(e) if not self._destroyed else None, GLib.SOURCE_REMOVE)[1])
                return
            GLib.idle_add(lambda r=res: (on_done(r) if not self._destroyed else None, GLib.SOURCE_REMOVE)[1])
        threading.Thread(target=_worker, name=name, daemon=True).start()

    def _set_step3_msg(self, status: str, hint: str, *, show_actions: bool, show_skip: bool) -> None:
        set_bold(self._step3_status_lbl, status); self._step3_hint_lbl.set_text(hint)
        self._step3_actions_box.set_visible(show_actions); self._skip_wifi_check.set_visible(show_skip)

    def _apply_step3_state(self, state: Any) -> None:
        was_paired, paired = self._wifi_paired, is_paired_state(state)
        self._wifi_paired = paired
        if paired:
            self._cancel_timer("_step3_poll_timer")
            self._step3_status_lbl.set_markup(f"<span foreground='#1f8a5b' size='large'><b>{GLib.markup_escape_text(_('✓ Wi-Fi Köprüsü Doğrulandı'))}</b></span>")
            self._step3_hint_lbl.set_text(_("KDE Connect Wi-Fi köprüsü hazır. 'İleri' ile devam edebilirsiniz."))
            self._step3_actions_box.hide(); self._skip_wifi_check.hide(); self._step3_feedback_lbl.hide()
            if not was_paired: self._on_rescan()
        elif not is_reachable_state(state):
            self._set_step3_msg(_("Cihaza şu anda erişilemiyor"), _("Telefon ve bilgisayarın aynı Wi-Fi ağında olduğundan emin olun; bağlantı gelince tekrar deneyin."), show_actions=True, show_skip=True)
        else:
            self._set_step3_msg(_("Onay Bekleniyor"), _AUTO_PAIR_WAIT_MSG, show_actions=True, show_skip=True)
        self._sync_nav()

    def _ensure_step3_poll(self, kde_id: str) -> None:
        if self._step == "step3" and not self._wifi_paired and self._bridge is not None and kde_id and not self._step3_poll_timer:
            self._start_poll("_step3_poll_timer", 2000, lambda: self._poll_step3_once(kde_id))

    def _auto_step3_pair(self, kde_id: str, *, force: bool = False) -> None:
        if self._bridge is None or not kde_id or self._step != "step3" or self._destroyed: return
        if not force and self._step3_auto_sent_for == kde_id: return
        self._step3_auto_sent_for = kde_id; self._step3_gen += 1; self._step3_poll_inflight = False
        gen, bridge, dev_keys = self._step3_gen, self._bridge, device_key(self._current_device())
        self._step3_retry_btn.set_sensitive(False); self._step3_feedback_lbl.hide()
        self._set_step3_msg(_("Otomatik eşleştirme hazırlanıyor..."), _AUTO_PAIR_WAIT_MSG, show_actions=True, show_skip=True)

        def _done(res: tuple[str, Any]) -> None:
            self._step3_retry_btn.set_sensitive(True)
            if gen != self._step3_gen or self._step != "step3" or self._destroyed or not self._same_guest(dev_keys): return
            action, state = res
            if action == "already_paired" or is_paired_state(state): self._apply_step3_state(state)
            elif action == "accepted":
                self._apply_step3_state(state)
                if not self._wifi_paired: set_msg(self._step3_feedback_lbl, _("Gelen eşleştirme isteği otomatik onaylandı; durum doğrulanıyor...")); self._ensure_step3_poll(kde_id)
            elif action == "requested":
                self._set_step3_msg(_("Onay Bekleniyor"), _AUTO_PAIR_WAIT_MSG, show_actions=True, show_skip=True); self._ensure_step3_poll(kde_id)
            elif action == "unreachable":
                self._set_step3_msg(_("Cihaza şu anda erişilemiyor"), _("Telefon ve bilgisayarın aynı Wi-Fi ağında olduğundan emin olun; bağlantı gelince tekrar deneyin."), show_actions=True, show_skip=True); self._ensure_step3_poll(kde_id)
            else:
                msg = _("Gelen eşleştirme isteği otomatik onaylanamadı. Tekrar deneyebilirsiniz.") if action == "accept_failed" else _("Eşleştirme isteği gönderilemedi. Telefon ekranını kontrol edip 'Tekrar İstek Gönder'e basın.")
                set_msg(self._step3_feedback_lbl, msg); self._ensure_step3_poll(kde_id)
            self._sync_nav()

        self._run_bg("paron-pair-kde-auto", lambda: run_step3_auto_pair(bridge, kde_id), _done, lambda _e: _done(("failed", None)))

    def _poll_step3_once(self, kde_id: str) -> bool:
        if self._step != "step3" or self._wifi_paired or self._bridge is None or not kde_id: return False
        if self._step3_poll_inflight: return True
        self._step3_poll_inflight = True; gen, bridge, dev_keys = self._step3_gen, self._bridge, device_key(self._current_device())

        def _done(state: Any) -> None:
            if gen != self._step3_gen or self._step != "step3" or self._destroyed or not self._same_guest(dev_keys): return
            self._step3_poll_inflight = False
            if state is not None or is_paired_state(state): self._apply_step3_state(state)

        self._run_bg("paron-pair-kde-poll", lambda: poll_step3_state(bridge, kde_id), _done, lambda _e: setattr(self, "_step3_poll_inflight", False) if gen == self._step3_gen else None)
        return True

    def _refresh_step3(self) -> None:
        dev, kde_id = self._current_device(), find_identity(self._current_device(), "kdeconnect_id")
        set_bold(self._step3_dev_lbl, device_title(dev) if dev else _("Seçili Cihaz"))
        if not dev or "wifi" not in dev.channels:
            self._step3_gen += 1; self._wifi_paired = False; self._cancel_timer("_step3_poll_timer")
            self._set_step3_msg(_("Wi-Fi (KDE Connect) kanalı algılanmadı."), _("Bu cihaz yalnızca USB ile bağlı görünüyor; doğrudan 'İleri' ile devam edebilirsiniz."), show_actions=False, show_skip=False); return
        if self._bridge is None or not kde_id:
            self._step3_gen += 1; self._wifi_paired = False; self._cancel_timer("_step3_poll_timer")
            self._set_step3_msg(_("KDE Connect kimliği veya servisi henüz hazır değil"), _("İsterseniz 'Wi-Fi eşleştirmeyi şimdilik atla' kutusunu işaretleyip devam edebilirsiniz."), show_actions=False, show_skip=True); return
        cached_fn = getattr(self._bridge, "get_cached_device_state", None)
        if (cached := cached_fn(kde_id) if callable(cached_fn) else None) is not None: self._apply_step3_state(cached)
        if self._wifi_paired: return
        if self._step3_auto_sent_for != kde_id: self._auto_step3_pair(kde_id)
        else: self._ensure_step3_poll(kde_id)

    def _complete_adb_link(self, serial: str) -> None:
        self._wireless_adb_serial = serial; self._cancel_timer("_step4_poll_timer")
        self._on_rescan(); self._refresh_step4(); self._sync_nav()

    def _refresh_step4(self) -> None:
        dev, adb_serial = self._current_device(), self._adb_serial()
        set_bold(self._step4_dev_lbl, device_title(dev) if dev else _("Seçili Cihaz"))
        if adb_serial:
            self._cancel_timer("_step4_poll_timer")
            set_status_band(self._step4_status_lbl, self._step4_detail_lbl, _("{ok} ({serial})").format(ok=_("✓ ADB Bağlantısı Doğrulandı"), serial=adb_serial), _("Ekran yansıtma, webcam ve hızlı yedekleme kullanıma hazır."), ok=True)
            self._step4_form_box.hide(); return
        if dev and "adb" in dev.channels and not dev.adb_authorized:
            set_status_band(self._step4_status_lbl, self._step4_detail_lbl, _("USB Algılandı — Telefon Onayı Bekleniyor"), _("Telefonda 'USB hata ayıklamaya izin verilsin mi?' istemine izin verin. Paron 3 saniyede bir otomatik algılar."))
        else:
            set_status_band(self._step4_status_lbl, self._step4_detail_lbl, _("ADB Bağlantısı Kurulmadı (İsteğe Bağlı)"), _("USB Hata Ayıklama'yı açın veya aşağıdan kablosuz eşleyin. Paron bağlantıyı 3 saniyede bir otomatik izler."))
        self._step4_form_box.show()
        if self._step == "step4":
            if not self._step4_poll_timer: self._start_poll("_step4_poll_timer", 3000, self._poll_step4_once)
            if not self._step4_discovery_done: self._start_step4_discovery()

    def _poll_step4_once(self) -> bool:
        if self._step != "step4" or self._adb_serial(): return False
        self._on_rescan(); return self._step == "step4" and not self._adb_serial()

    def _start_step4_discovery(self) -> None:
        self._step4_discovery_done = True; gen, dev_keys = self._step4_gen, device_key(self._current_device())
        def _safe(fn: Callable[[], Any]) -> list[str]:
            try: return list(fn() or [])
            except Exception: return []
        def _work() -> tuple[list[str], list[str]]:
            mdns = _safe(discover_mdns_pairing_endpoints)
            return mdns, ([] if mdns else _safe(discover_kdeconnect_peer_ips))
        def _done(res: tuple[list[str], list[str]]) -> None:
            if gen != self._step4_gen or self._step != "step4" or self._destroyed or self._adb_serial() or not self._same_guest(dev_keys): return
            mdns, ips = res; self._step4_peer_ips = list(ips)
            if self._adb_pair_addr.get_text().strip(): return
            if mdns: self._adb_pair_addr.set_text(mdns[0]); set_msg(self._step4_feedback_lbl, _("Kablosuz eşleme adresi otomatik algılandı. 6 haneli kodu girip 'Eşle ve Bağlan'a basın."))
            elif ips: self._adb_pair_addr.set_text(f"{ips[0]}:"); set_msg(self._step4_feedback_lbl, _("Cihaz IP'si KDE Connect üzerinden ön-dolduruldu. Eşleme portunu ve 6 haneli kodu girin."))
        self._run_bg("paron-pair-adb-discover", _work, _done)

    def _refresh_step5(self) -> None:
        dev = self._current_device(); is_merge = bool(self._trusted) and self._merge_mode_radio.get_active()
        target = (self._merge_combo.get_active_text() or "") if is_merge else self._name_entry.get_text().strip()
        update_step5_summary(self._sum_target_lbl, self._sum_wifi_lbl, self._sum_adb_lbl, is_merge=is_merge, target=target, wifi_ok=bool(dev and "wifi" in dev.channels and self._wifi_paired), adb_ok=bool(self._adb_serial()))

    def _start_timer(self, attr: str, cb: Callable[[], None]) -> None:
        self._cancel_timer(attr)
        setattr(self, attr, GLib.timeout_add(2500, lambda: (setattr(self, attr, 0), cb(), GLib.SOURCE_REMOVE)[2]))

    def _on_add_ip_clicked(self, _widget: Gtk.Widget | None = None) -> None:
        if self._bridge is None: return
        ip_text, bridge = self._ip_entry.get_text(), self._bridge
        self._ip_btn.set_sensitive(False); set_msg(self._ip_status_lbl, _("IP ekleniyor..."))
        self._run_bg(
            "paron-pair-ip", lambda: bridge.add_custom_device_ip(ip_text),
            lambda ok: (self._ip_btn.set_sensitive(True), (set_msg(self._ip_status_lbl, _("IP eklendi, cihaz aranıyor...")), self._start_timer("_ip_timer", self._on_rescan)) if ok else set_msg(self._ip_status_lbl, _("Geçerli bir IP adresi veya sunucu adı girin."))),
            lambda exc: (self._ip_btn.set_sensitive(True), set_msg(self._ip_status_lbl, _("IP eklenemedi: {err}").format(err=exc))),
        )

    def _on_kde_retry_clicked(self, _btn: Gtk.Button) -> None:
        if kde_id := find_identity(self._current_device(), "kdeconnect_id"): self._auto_step3_pair(kde_id, force=True)

    def _on_adb_bg_error(self, btn: Gtk.Button, gen: int, dev_keys: set[str], msg: str) -> None:
        btn.set_sensitive(True)
        if gen == self._step4_gen and not self._destroyed and self._same_guest(dev_keys): set_msg(self._step4_feedback_lbl, msg)

    def _on_adb_pair_clicked(self, _btn: Gtk.Button) -> None:
        addr, code = self._adb_pair_addr.get_text().strip(), self._adb_pair_code.get_text().strip()
        fallback_ips, gen, dev_keys = tuple(self._step4_peer_ips), self._step4_gen, device_key(self._current_device())
        self._adb_pair_btn.set_sensitive(False); set_msg(self._step4_feedback_lbl, _("Kablosuz ADB eşleştiriliyor ve bağlanıyor..."))
        def _done(res: tuple[bool, str, str]) -> None:
            self._adb_pair_btn.set_sensitive(True)
            if gen != self._step4_gen or self._destroyed or not self._same_guest(dev_keys): return
            ok, serial, msg = res; set_msg(self._step4_feedback_lbl, msg)
            if ok and serial: self._complete_adb_link(serial)
            elif ok:
                self._adb_manual_expander.set_expanded(True)
                if (host := addr.rpartition(":")[0].strip()) and not self._adb_conn_addr.get_text().strip():
                    self._adb_conn_addr.set_text(f"{host}:")
        self._run_bg("paron-pair-adb", lambda: adb_pair_and_connect(addr, code, fallback_ips=fallback_ips), _done, lambda exc: self._on_adb_bg_error(self._adb_pair_btn, gen, dev_keys, _("Kablosuz ADB eşleştirme başarısız: {err}").format(err=exc)))

    def _on_adb_connect_clicked(self, _btn: Gtk.Button) -> None:
        addr, gen, dev_keys = self._adb_conn_addr.get_text().strip(), self._step4_gen, device_key(self._current_device())
        self._adb_conn_btn.set_sensitive(False); set_msg(self._step4_feedback_lbl, _("Kablosuz ADB bağlanıyor..."))
        def _done(res: tuple[bool, str]) -> None:
            self._adb_conn_btn.set_sensitive(True)
            if gen != self._step4_gen or self._destroyed or not self._same_guest(dev_keys): return
            ok, msg = res; set_msg(self._step4_feedback_lbl, msg)
            if ok: self._complete_adb_link(addr)
        self._run_bg("paron-pair-adb-conn", lambda: adb_connect_wireless(addr), _done, lambda exc: self._on_adb_bg_error(self._adb_conn_btn, gen, dev_keys, _("Kablosuz ADB bağlantısı başarısız: {err}").format(err=exc)))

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
        self._destroyed = True; self._stop_all_timers()
