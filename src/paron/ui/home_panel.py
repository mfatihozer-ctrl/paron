"""Seçili cihaz için kompakt Pardus 25 native GTK 3.0 Ev paneli."""

from __future__ import annotations

import math, threading, time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any

import gi; gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from paron.core.ledger import BackupLedger
from paron.core.models import DetectedDevice, DeviceRecord
from paron.core.registry import DeviceRegistry
from paron.engines.adb_telemetry import DeviceTelemetry, fetch_adb_telemetry
from paron.engines.adb_tools import AdbDeviceTools, BatteryHealthInfo, DeviceStorageInfo
from paron.engines.hybrid_bridge import HybridKdeConnectBridge
from paron.engines.kdeconnect_bridge import KdeConnectBridge, KdeDeviceState
from paron.engines.kdeconnect_extra import open_path_in_file_manager
from paron.i18n import _
from paron.ui.notif_section import NotificationsSection
from paron.ui.sms_section import SmsSection; from paron.ui.theme import make_icon_button, set_normalized_icon

_FAKE_HW = frozenset({"kde connect", "kdeconnect", "phone", "paron", "legacyarchive", "legacy archive", "unknown", "android"})
_SIGNAL_TIERS = ("none", "weak", "ok", "good", "excellent")

def _safe_call(obj: Any, attr: str, *args: Any) -> Any:
    if not callable(fn := getattr(obj, attr, None)): return None
    try: return fn(*args)
    except Exception: return None
def _safe_storage(bridge: Any, kde_id: str, auto_mount: bool) -> Any:
    if not callable(fn := getattr(bridge, "get_storage_info", None)): return None
    try: return fn(kde_id, auto_mount=auto_mount)
    except TypeError: return _safe_call(bridge, "get_storage_info", kde_id)
    except Exception: return None
def _pad(w: Gtk.Widget, tb: int, lr: int) -> None: w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)
def _bold(text: str, **kw: Any) -> Gtk.Label: lbl = Gtk.Label(**kw); lbl.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>"); return lbl
def _dim(text: str = "", **kw: Any) -> Gtk.Label: lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl
def _fmt_bytes(size: int) -> str:
    val = float(max(0, int(size)))
    for u in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024 or u == "TB": return f"{int(val)} B" if u == "B" else f"{val:.1f} {u}"
        val /= 1024
    return "0 B"
def _is_real_hw(value: str) -> bool: return bool(c := value.strip()) and c.casefold() not in _FAKE_HW
def _format_hw(mfg: str, mdl: str, market: str = "") -> str:
    c_mfg, c_tgt = (mfg.strip() if _is_real_hw(mfg) else ""), (market.strip() if _is_real_hw(market) else "") or (mdl.strip() if _is_real_hw(mdl) else "")
    return (f"{c_mfg} {c_tgt}".strip() if (c_mfg and c_mfg.casefold() not in c_tgt.casefold()) else c_tgt) if c_tgt else c_mfg
def _find_id(kind: str, device: DeviceRecord | None, detected: DetectedDevice | None) -> str:
    return next((i.value.strip() for s in (detected.identities if detected else (), device.identities if device else ()) for i in s if i.kind == kind and i.value.strip()), "")
def _signal_icon(prefix: str, level: int | None, fallback_ok: bool = False) -> str: return f"{prefix}-{('good' if fallback_ok else 'none') if level is None else _SIGNAL_TIERS[max(0, min(4, level))]}-symbolic"
def _status_icon(icon_name: str, tip: str) -> Gtk.Image: img = Gtk.Image(valign=Gtk.Align.CENTER, no_show_all=True); img.set_tooltip_text(tip); set_normalized_icon(img, icon_name, target_h=17, max_w=24); return img
def _battery_icon(level: int | None, charging: bool) -> str:
    if level is None: return "battery-missing-symbolic"
    r10 = max(0, min(100, ((level + 5) // 10) * 10)); cand = "battery-level-100-charged-symbolic" if r10 == 100 else f"battery-level-{r10}-charging-symbolic"
    return cand if (charging and Gtk.IconTheme.get_default().has_icon(cand)) else f"battery-level-{r10}-symbolic"

class HomePanel(Gtk.Box):
    """Kompakt durum şeridi, depolama/pil sağlığı, hızlı köprü eylemleri, bildirimler ve SMS."""

    def __init__(self, bridge: KdeConnectBridge | HybridKdeConnectBridge, adb_tools: AdbDeviceTools,
                 registry: DeviceRegistry | None = None, on_toast: Callable[[str], None] | None = None,
                 tools_panel: Gtk.Widget | None = None, ledger: BackupLedger | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._bridge, self._adb_tools, self._registry, self._on_toast = bridge, adb_tools, registry, on_toast
        self._tools_panel = tools_panel
        self._ledger = ledger
        self._device: DeviceRecord | None = None; self._detected: DetectedDevice | None = None
        self._kde_id = ""; self._adb_serial = ""; self._is_online = False; self._wifi_ready = False
        self._pair_timer = 0; self._poll_timer = 0; self._bridge_gen = 0; self._destroyed = False
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._action_widgets: list[Gtk.Widget] = []; self._last_state: KdeDeviceState | None = None
        self._cache: dict[str, tuple[DeviceStorageInfo | None, str, BatteryHealthInfo | None, DeviceTelemetry | None]] = {}
        self._last_health_ts: dict[str, float] = {}; self._inflight: set[str] = set(); self._sftp_mount_failed: set[str] = set()
        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12); _pad(self._content, 16, 18); self._content.set_margin_top(9)
        scrolled.add(self._content); self.pack_start(scrolled, True, True, 0)
        self._build_status_card()
        if tools_panel is not None: self._content.pack_start(tools_panel, False, False, 0)
        for build in (self._build_pair_box, self._build_actions_card): build()
        sms_sec = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6); sms_sec.pack_start(_bold(_("SMS İşlemleri"), xalign=0.0), False, False, 0)
        self._sms_section = SmsSection(self._adb_tools, on_toast=self._toast, bridge=self._bridge)
        sms_sec.pack_start(self._sms_section, False, False, 0); self._content.pack_start(sms_sec, False, False, 0)
        self._bind_drop_target(self); self.connect("destroy", self._on_destroy)
    def _bind_drop_target(self, widget: Gtk.Widget) -> None:
        widget.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 0)], Gdk.DragAction.COPY); widget.connect("drag-data-received", self._on_drag_data_received)
    def _add_section(self, title: str, extra: Gtk.Widget | None = None) -> Gtk.Frame:
        sec, hdr = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr.pack_start(_bold(title, xalign=0.0), True, True, 0)
        if extra is not None: hdr.pack_end(extra, False, False, 0)
        frame = Gtk.Frame(); frame.get_style_context().add_class("paron-card"); sec.pack_start(hdr, False, False, 0); sec.pack_start(frame, False, False, 0); self._content.pack_start(sec, False, False, 0); return frame
    def _build_status_card(self) -> None:
        frame, card = self._add_section(_("Cihaz Durumu")), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); _pad(card, 10, 12)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, valign=Gtk.Align.CENTER)
        self._led = Gtk.DrawingArea(valign=Gtk.Align.CENTER); self._led.set_size_request(21, 21); self._led.connect("draw", self._on_draw_led)
        self._title_lbl = Gtk.Label(xalign=0.0, valign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.END)
        self._hw_lbl = _dim("", xalign=0.0, valign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.END, no_show_all=True)
        self._chan_lbl = _dim(_("Çevrimdışı"), xalign=0.0, valign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.END)
        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        self._bt_icon, self._loc_icon = _status_icon("bluetooth-active-symbolic", _("Bluetooth Açık")), _status_icon("mark-location-symbolic", _("Konum Açık"))
        self._nfc_icon = _status_icon("nfc-symbolic" if Gtk.IconTheme.get_default().has_icon("nfc-symbolic") else "network-wireless-hotspot-symbolic", _("NFC Açık"))
        self._wifi_icon, self._bat_icon, self._bat_lbl = Gtk.Image(valign=Gtk.Align.CENTER), Gtk.Image(valign=Gtk.Align.CENTER), Gtk.Label(valign=Gtk.Align.CENTER, no_show_all=True)
        self._sim1_icon, self._sim1_lbl, self._sim2_icon, self._sim2_lbl = Gtk.Image(valign=Gtk.Align.CENTER), _dim("", valign=Gtk.Align.CENTER, no_show_all=True), Gtk.Image(valign=Gtk.Align.CENTER), _dim("", valign=Gtk.Align.CENTER, no_show_all=True)
        for ic, name in ((self._wifi_icon, "network-wireless-signal-none-symbolic"), (self._sim1_icon, "network-cellular-signal-none-symbolic"), (self._sim2_icon, "network-cellular-signal-none-symbolic"), (self._bat_icon, "battery-missing-symbolic")): set_normalized_icon(ic, name, target_h=17, max_w=24)
        sim1_box, self._sim2_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3, no_show_all=True)
        for box, ic, lb in ((sim1_box, self._sim1_icon, self._sim1_lbl), (self._sim2_box, self._sim2_icon, self._sim2_lbl)): box.pack_start(ic, False, False, 0); box.pack_start(lb, False, False, 0)
        self._sim2_icon.show(); bat_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4); bat_box.pack_start(self._bat_icon, False, False, 0); bat_box.pack_start(self._bat_lbl, False, False, 0)
        self._tel_refresh_btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE); _ref_img = Gtk.Image(valign=Gtk.Align.CENTER); set_normalized_icon(_ref_img, "view-refresh-symbolic", target_h=17, max_w=24); self._tel_refresh_btn.set_image(_ref_img)
        self._tel_refresh_btn.set_tooltip_text(_("Depolama ve Telemetriyi Yenile")); self._tel_refresh_btn.connect("clicked", self._on_refresh_telemetry_clicked)
        for w in (self._bt_icon, self._loc_icon, self._nfc_icon, self._wifi_icon, sim1_box, self._sim2_box, bat_box, self._tel_refresh_btn): right.pack_start(w, False, False, 0)
        for w in (self._led, self._title_lbl, self._hw_lbl): top.pack_start(w, False, False, 0)
        top.pack_start(self._chan_lbl, True, True, 0); top.pack_end(right, False, False, 0)
        self._storage_bar = Gtk.ProgressBar(show_text=False); self._storage_bar.get_style_context().add_class("paron-storage")
        self._health_lbl = _dim(_("Depolama ve pil sağlığı için Wi-Fi veya ADB bağlantısı bekleniyor."), hexpand=True, xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        self._last_backup_lbl = _dim("", xalign=1.0, ellipsize=Pango.EllipsizeMode.END)
        health_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        health_row.pack_start(self._health_lbl, True, True, 0); health_row.pack_end(self._last_backup_lbl, False, False, 0)
        health = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4); health.pack_start(self._storage_bar, False, False, 0); health.pack_start(health_row, False, False, 0)
        self._notif_section = NotificationsSection(self._bridge, on_toast=self._toast)
        for w in (top, Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), health, Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), self._notif_section):
            card.pack_start(w, False, False, 0)
        frame.add(card)
    def _build_pair_box(self) -> None:
        self._pair_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, no_show_all=True)
        for label, cb in ((_("Eşleştirme İsteği Gönder"), self._on_request_pair), (_("Gelen İsteği Onayla"), self._on_accept_pair)):
            btn = Gtk.Button(label=label); btn.connect("clicked", cb); btn.show(); self._pair_box.pack_start(btn, False, False, 0)
        self._content.pack_start(self._pair_box, False, False, 0)
    def _build_actions_card(self) -> None:
        box, row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8); _pad(box, 10, 12)
        acts = ((_("Telefonumu Bul"), "system-search-symbolic", lambda _b: self._run_kde(self._bridge.ring_device, _("Telefon çaldırma sinyali gönderildi."), _("Telefon çaldırılamadı."))),
                (_("Ping Gönder"), "network-transmit-receive-symbolic", lambda _b: self._run_kde(self._bridge.send_ping, _("Cihaza ping gönderildi."), _("Ping gönderilemedi."))),
                (_("Panoyu Gönder"), "edit-paste-symbolic", lambda _b: self._run_kde(self._bridge.send_clipboard, _("Bilgisayar panosu cihaza gönderildi."), _("Pano gönderilemedi."))),
                (_("Dosya Gönder"), "document-send-symbolic", self._on_send_file_clicked), (_("Dosyalara Göz At"), "folder-open-symbolic", self._on_browse_files_clicked))
        for label, icon, cb in acts: btn = make_icon_button(label, icon, cb); row.pack_start(btn, False, False, 0); self._action_widgets.append(btn)
        share_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._share_entry = Gtk.Entry(placeholder_text=_("Paylaşılacak metin veya https://... bağlantısı yazın")); self._share_entry.connect("activate", lambda _e: self._on_share_submit(None))
        share_btn = Gtk.Button(label=_("Gönder")); share_btn.connect("clicked", self._on_share_submit)
        share_row.pack_start(self._share_entry, True, True, 0); share_row.pack_start(share_btn, False, False, 0); self._action_widgets.extend([self._share_entry, share_btn])
        drop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, halign=Gtk.Align.FILL); drop_box.get_style_context().add_class("paron-dropzone"); drop_box.set_size_request(-1, 64)
        drop_icon = Gtk.Image.new_from_icon_name("document-send-symbolic", Gtk.IconSize.BUTTON); drop_icon.set_pixel_size(20); drop_icon.set_halign(Gtk.Align.CENTER)
        drop_lbl = _dim(_("Dosyaları telefona göndermek için buraya sürükleyip bırakın"), halign=Gtk.Align.CENTER, justify=Gtk.Justification.CENTER, wrap=True)
        drop_box.pack_start(drop_icon, False, False, 0); drop_box.pack_start(drop_lbl, False, False, 0)
        for w in (row, share_row, drop_box): box.pack_start(w, False, False, 0)
        frame = self._add_section(_("Köprü İşlemleri")); frame.add(box)
        self._bind_drop_target(frame); self._bind_drop_target(drop_box)
    def _on_draw_led(self, widget: Gtk.DrawingArea, cr: Any) -> bool:
        alloc = widget.get_allocation(); r = min(alloc.width, alloc.height) / 2.0 - 1.0
        if r <= 0: return False
        cr.arc(alloc.width / 2.0, alloc.height / 2.0, r, 0.0, 2.0 * math.pi); cr.set_source_rgb(*(0x2E / 255.0, 0xC2 / 255.0, 0x7E / 255.0) if self._is_online else (0x68 / 255.0, 0x68 / 255.0, 0x6C / 255.0)); cr.fill(); return False

    def open_wireless_adb_dialog(self) -> None:
        """Bağlı araç paneli üzerinden Kablosuz ADB bağlantı diyaloğunu açar."""
        if self._tools_panel is not None and callable(fn := getattr(self._tools_panel, "open_wireless_adb_dialog", None)):
            fn()

    def set_device(self, device: DeviceRecord, detected: DetectedDevice | None) -> None:
        """Seçili cihazı yükler; köprü durumunu, telemetriyi ve SMS görünümünü günceller."""
        prev_dev_id, prev_adb, prev_wifi = (self._device.id if self._device is not None else ""), self._adb_serial, self._wifi_ready
        self._device, self._detected = device, detected
        self._kde_id = _find_id("kdeconnect_id", device, detected)
        new_adb = _find_id("adb_serial", device, detected) if (detected and detected.adb_authorized) else ""
        self._adb_serial = new_adb; self._refresh_bridge_state(); self._apply_health(); self.refresh_last_backup()
        if self._adb_serial or self._wifi_ready:
            if prev_adb != new_adb or prev_dev_id != device.id or (self._wifi_ready and not prev_wifi): self._last_health_ts.pop(device.id, None); self._refresh_health(silent=True)
            elif device.id not in self._inflight and (time.monotonic() - self._last_health_ts.get(device.id, 0.0)) >= 20.0: self._refresh_health(silent=True)
            if not self._poll_timer: self._poll_timer = GLib.timeout_add_seconds(30, self._on_poll_timeout)
        elif self._poll_timer: GLib.source_remove(self._poll_timer); self._poll_timer = 0

    def refresh_last_backup(self) -> None:
        """Seçili cihazın son başarılı yedekleme bilgisini durum kartında günceller."""
        if self._device is None or self._ledger is None:
            self._last_backup_lbl.set_text(""); self._last_backup_lbl.set_tooltip_text(None); return
        runs = self._ledger.list_runs(self._device.id, limit=30)
        run = next((r for r in runs if not r.dry_run and r.status == "completed"), None)
        if run is None:
            self._last_backup_lbl.set_text(_("Son yedek: Henüz yapılmadı")); self._last_backup_lbl.set_tooltip_text(None); return
        raw_ts = run.finished_at or run.started_at
        ts = _("Bilinmiyor")
        if raw_ts:
            try: ts = datetime.fromisoformat(raw_ts).astimezone().strftime("%d.%m.%Y %H:%M")
            except (ValueError, TypeError): ts = str(raw_ts)
        mode = _("Otomatik") if bool(getattr(run, "is_auto", False)) else _("Elle")
        self._last_backup_lbl.set_text(_("Son yedek: {ts} ({mode})").format(ts=ts, mode=mode))
        self._last_backup_lbl.set_tooltip_text(_("{copied} dosya kopyalandı • {size} • {transport}").format(copied=run.copied_count, size=_fmt_bytes(run.bytes_copied), transport=(run.transport or "").upper()))
    def _refresh_bridge_state(self) -> None:
        self._bridge_gen += 1; gen, kid = self._bridge_gen, self._kde_id
        cached_fn = getattr(self._bridge, "get_cached_device_state", None)
        cached = cached_fn(kid) if (kid and callable(cached_fn)) else None
        has_wifi = bool(self._detected and "wifi" in self._detected.channels and kid)
        self._apply_bridge_state(cached, avail=True if cached is not None else has_wifi, optimistic_paired=has_wifi)
        if kid: self._refresh_bridge_state_bg(kid, gen)
    def _apply_bridge_state(self, state: KdeDeviceState | None, *, avail: bool, optimistic_paired: bool = False) -> None:
        self._last_state = state
        reachable = state.is_reachable if state is not None else (self._detected is not None and "wifi" in self._detected.channels)
        paired = state.is_paired if state is not None else optimistic_paired
        wifi_ready = avail and bool(self._kde_id) and reachable and paired; self._wifi_ready = wifi_ready
        self._pair_box.set_visible(state is not None and avail and bool(self._kde_id) and reachable and not paired)
        for w in self._action_widgets: w.set_sensitive(wifi_ready)
        self._update_top_strip(state); self._sms_section.set_device(self._adb_serial or None, self._kde_id if wifi_ready else None)
        self._notif_section.set_connection(self._kde_id if wifi_ready else "", wifi_ready)
    def _refresh_bridge_state_bg(self, kde_id: str, gen: int) -> None:
        def _fetch() -> tuple[bool, KdeDeviceState | None]:
            avail = bool(_safe_call(self._bridge, "is_available"))
            return avail, (_safe_call(self._bridge, "get_device_state", kde_id) if avail else None)
        self._run_bg(_fetch, lambda res: self._on_bridge_state_loaded(gen, kde_id, *(res or (False, None))), "paron-bridge-state")
    def _on_bridge_state_loaded(self, gen: int, kde_id: str, avail: bool, state: KdeDeviceState | None) -> None:
        if self._destroyed or gen != self._bridge_gen or kde_id != self._kde_id: return
        prev_wifi = self._wifi_ready; self._apply_bridge_state(state, avail=avail); self._apply_health()
        if self._wifi_ready and not prev_wifi:
            self._refresh_health(silent=True)
            if not self._poll_timer: self._poll_timer = GLib.timeout_add_seconds(30, self._on_poll_timeout)
    def _apply_sim_slot(self, icon_w: Gtk.Image, lbl_w: Gtk.Label, level: int | None, ctype: str, carrier: str, prefix: str = "") -> None:
        set_normalized_icon(icon_w, _signal_icon("network-cellular-signal", level, bool(ctype or carrier)), target_h=17, max_w=24)
        detail = " ".join(p for p in (carrier, ctype) if p) or _("Mobil şebeke")
        icon_w.set_tooltip_text(f"{prefix}{detail}"); lbl_w.set_text(ctype); lbl_w.set_visible(bool(ctype))
    def _update_top_strip(self, state: KdeDeviceState | None) -> None:
        if self._device is None: return
        bat_info, tel = self._cache.get(self._device.id, (None, "", None, None))[2:]
        self._is_online = self._detected is not None or (state is not None and state.is_reachable); self._led.queue_draw()
        self._title_lbl.set_markup(f"<b>{GLib.markup_escape_text(self._device.display_name)}</b>")
        hw = _format_hw(tel.manufacturer, tel.model, tel.market_name) if (tel and _is_real_hw(tel.display_brand_model)) else ""
        hw = hw or _format_hw(self._device.manufacturer, self._device.model) or (_format_hw(self._detected.manufacturer, self._detected.model) if self._detected else "")
        self._hw_lbl.set_text(hw); self._hw_lbl.set_visible(bool(hw))
        if self._detected is not None:
            chans = [_("Wi-Fi") if ch == "wifi" else ch.upper() for ch in sorted(self._detected.channels)]
            chan_txt = " • ".join(chans) if chans else _("Çevrimiçi")
            if "adb" in self._detected.channels and not self._detected.adb_authorized: chan_txt = f"{chan_txt} • {_('ADB Yetkisi Bekleniyor')}"
            self._chan_lbl.set_text(f"•  {chan_txt}")
        else: self._chan_lbl.set_text(f"•  {_('Wi-Fi')}" if self._is_online else f"•  {_('Çevrimdışı')}")
        self._bt_icon.set_visible(bool(tel and getattr(tel, "bluetooth_on", False))); self._loc_icon.set_visible(bool(tel and getattr(tel, "location_on", False))); self._nfc_icon.set_visible(bool(tel and getattr(tel, "nfc_on", False)))
        wifi_on = self._is_online and ((self._detected is not None and "wifi" in self._detected.channels) or (state is not None and state.is_reachable))
        if tel is not None and tel.wifi_level is not None:
            set_normalized_icon(self._wifi_icon, _signal_icon("network-wireless-signal", tel.wifi_level), target_h=17, max_w=24)
            self._wifi_icon.set_tooltip_text(f"Wi-Fi: {tel.wifi_ssid or _('Bağlı')}" + (f" ({tel.wifi_rssi} dBm)" if tel.wifi_rssi is not None else ""))
        else:
            set_normalized_icon(self._wifi_icon, _signal_icon("network-wireless-signal", None, wifi_on), target_h=17, max_w=24)
            self._wifi_icon.set_tooltip_text(_("Wi-Fi bağlı") if wifi_on else _("Wi-Fi bağlı değil"))
        sims = tuple(getattr(tel, "sim_signals", ()) or ()) if tel is not None else ()
        if len(sims) >= 2:
            self._apply_sim_slot(self._sim1_icon, self._sim1_lbl, *sims[0], prefix="SIM 1: ")
            self._apply_sim_slot(self._sim2_icon, self._sim2_lbl, *sims[1], prefix="SIM 2: "); self._sim2_box.show()
        elif len(sims) == 1: self._apply_sim_slot(self._sim1_icon, self._sim1_lbl, *sims[0], prefix="SIM 1: "); self._sim2_box.hide()
        elif tel is not None and (tel.cell_level is not None or tel.cell_type or tel.carrier):
            self._apply_sim_slot(self._sim1_icon, self._sim1_lbl, tel.cell_level, tel.cell_type, tel.carrier); self._sim2_box.hide()
        else:
            set_normalized_icon(self._sim1_icon, "network-cellular-signal-none-symbolic", target_h=17, max_w=24)
            self._sim1_icon.set_tooltip_text(_("Mobil şebeke bilgisi yok")); self._sim1_lbl.hide(); self._sim2_box.hide()
        bat_lvl = bat_info.level if (bat_info and bat_info.level is not None) else (state.battery_level if (state and state.battery_level is not None) else (self._detected.battery_level if self._detected else None))
        charging = (bat_info.status in ("Şarj Oluyor", "Dolu")) if bat_info else bool(state and state.is_charging)
        set_normalized_icon(self._bat_icon, _battery_icon(bat_lvl, charging), target_h=17, max_w=24)
        if bat_lvl is not None:
            self._bat_lbl.set_text(f"%{bat_lvl}"); self._bat_lbl.show()
            self._bat_icon.set_tooltip_text(f"{_('Pil')}: %{bat_lvl}" + (f" ({_('Şarj oluyor')})" if charging else ""))
        else: self._bat_lbl.hide(); self._bat_icon.set_tooltip_text(_("Pil bilgisi yok"))
    def _apply_health(self) -> None:
        dev_id = self._device.id if self._device else ""
        self._tel_refresh_btn.set_sensitive((bool(self._adb_serial) or self._wifi_ready) and dev_id not in self._inflight)
        storage, src, bat_info, _tel = self._cache.get(dev_id, (None, "", None, None)) if dev_id else (None, "", None, None)
        parts: list[str] = []
        if storage is not None:
            self._storage_bar.set_fraction(max(0.0, min(1.0, storage.percent_used / 100.0)))
            self._storage_bar.set_tooltip_text(_("{used} / {total} (%{pct:.0f} dolu • {free} boş)").format(used=_fmt_bytes(storage.used_bytes), total=_fmt_bytes(storage.total_bytes), pct=storage.percent_used, free=_fmt_bytes(storage.free_bytes)))
            parts.append(f"{_('Depolama')}: {_fmt_bytes(storage.used_bytes)} / {_fmt_bytes(storage.total_bytes)}" + (" (KDE Connect)" if src == "kde" else ""))
        else: self._storage_bar.set_fraction(0.0); self._storage_bar.set_tooltip_text("")
        if bat_info is not None:
            parts.append(f"{_('Pil')}: {bat_info.health}")
            if bat_info.temperature_c is not None: parts.append(f"{bat_info.temperature_c:.1f} °C")
        if parts: self._health_lbl.set_text(" • ".join(parts))
        elif self._adb_serial: self._health_lbl.set_text(_("Depolama bilgisi okunamadı."))
        elif self._wifi_ready: self._health_lbl.set_text(_("Gerçek depolama ve pil sağlığı için ADB bağlantısı gerekir."))
        else: self._health_lbl.set_text(_("Depolama ve pil sağlığı için Wi-Fi veya ADB bağlantısı bekleniyor."))
    def _on_poll_timeout(self) -> bool:
        if self._destroyed or self._device is None or (not self._adb_serial and not self._wifi_ready): self._poll_timer = 0; return GLib.SOURCE_REMOVE
        if (self._adb_serial or self._wifi_ready) and self._device.id not in self._inflight: self._refresh_health(silent=True)
        if self._wifi_ready: self._notif_section.refresh(notify=False)
        return GLib.SOURCE_CONTINUE
    def _on_refresh_telemetry_clicked(self, _btn: Gtk.Button) -> None: self._refresh_health(silent=False)
    def _refresh_health(self, *, silent: bool = True) -> None:
        if self._device is not None and (self._adb_serial or self._wifi_ready) and self._device.id not in self._inflight:
            self._start_telemetry_fetch(self._device.id, self._adb_serial, self._kde_id if self._wifi_ready else "", notify=not silent)
    def _start_telemetry_fetch(self, device_id: str, serial: str, kde_id: str, *, notify: bool) -> None:
        cleaned, kid = serial.strip(), kde_id.strip()
        if not (cleaned or kid): return
        self._inflight.add(device_id); self._tel_refresh_btn.set_sensitive(False)
        threading.Thread(target=self._telemetry_worker, args=(device_id, cleaned, kid, notify), daemon=True).start()
    def _telemetry_worker(self, device_id: str, serial: str, kde_id: str, notify: bool) -> None:
        rep = _safe_call(self._bridge, "get_connectivity_report", kde_id) if kde_id else None
        kde_lvl, kde_type = (rep[0], str(rep[1] or "")) if isinstance(rep, tuple) and len(rep) == 2 else (None, "")
        if notify: self._sftp_mount_failed.discard(device_id)
        auto_mount = notify or (device_id not in self._sftp_mount_failed)
        kde_st = _safe_storage(self._bridge, kde_id, auto_mount) if kde_id else None
        if kde_id and kde_st is not None: self._sftp_mount_failed.discard(device_id)
        elif kde_id and auto_mount: self._sftp_mount_failed.add(device_id)
        storage, src = (kde_st, "kde") if kde_st is not None else ((self._adb_tools.get_storage_info(serial), "adb") if serial else (None, ""))
        if storage is None: src = ""
        bat, tel = (self._adb_tools.get_battery_health(serial) if serial else None), (fetch_adb_telemetry(serial) if serial else None)
        if tel is None and (kde_lvl is not None or kde_type): tel = DeviceTelemetry(cell_level=kde_lvl, cell_type=kde_type)
        elif tel is not None and tel.cell_level is None and not tel.cell_type and (kde_lvl is not None or kde_type): tel = replace(tel, cell_level=kde_lvl, cell_type=kde_type)
        GLib.idle_add(self._on_telemetry_done, device_id, serial, kde_id, storage, src, bat, tel, notify)
    def _on_telemetry_done(self, device_id: str, serial: str, kde_id: str, storage: DeviceStorageInfo | None, src: str, bat: BatteryHealthInfo | None, tel: DeviceTelemetry | None, notify: bool) -> bool:
        self._inflight.discard(device_id)
        if self._destroyed: return GLib.SOURCE_REMOVE
        if (serial or kde_id) and (storage is not None or bat is not None or tel is not None): self._last_health_ts[device_id] = time.monotonic()
        self._cache[device_id] = (storage, src, bat, tel)
        if tel is not None and self._registry is not None:
            mfg = tel.manufacturer.strip() if _is_real_hw(tel.manufacturer) else ""
            raw_mdl = tel.market_name or tel.model; mdl = raw_mdl.strip() if _is_real_hw(raw_mdl) else ""
            if mfg or mdl: self._registry.update_hardware_info(device_id, mfg, mdl)
        if self._device is not None and self._device.id == device_id: self._apply_health(); self._update_top_strip(self._last_state)
        if notify: self._toast(_("Depolama ve cihaz telemetrisi güncellendi.") if (storage or bat or tel) else _("Telemetri okunamadı."))
        return GLib.SOURCE_REMOVE
    def _toast(self, message: str) -> None:
        if not self._destroyed and self._on_toast is not None: self._on_toast(message)
    def _run_bg(self, work: Callable[[], Any], done: Callable[[Any], None], name: str = "paron-kde") -> None:
        def _worker() -> None:
            try: res = work()
            except Exception: res = None
            GLib.idle_add(lambda: (not self._destroyed and done(res), GLib.SOURCE_REMOVE)[1])
        threading.Thread(target=_worker, name=name, daemon=True).start()
    def _on_request_pair(self, _btn: Gtk.Button) -> None:
        if not (kid := self._kde_id): return self._toast(_("Eşleştirme isteği gönderilemedi."))
        def _done(ok: Any) -> None:
            if not ok: return self._toast(_("Eşleştirme isteği gönderilemedi."))
            self._toast(_("Telefonunuza eşleştirme isteği gönderildi; telefon ekranından onaylayın."))
            if self._pair_timer: GLib.source_remove(self._pair_timer)
            self._pair_timer = GLib.timeout_add(3000, self._on_pair_timeout)
        self._run_bg(lambda: bool(self._bridge.request_pairing(kid)), _done, "paron-kde-pair")
    def _sync_after_pair(self) -> None:
        prev = self._wifi_ready; self._refresh_bridge_state(); self._apply_health()
        if self._wifi_ready and not prev: self._refresh_health(silent=True)
    def _on_pair_timeout(self) -> bool: self._pair_timer = 0; self._sync_after_pair(); return GLib.SOURCE_REMOVE
    def _on_accept_pair(self, _btn: Gtk.Button) -> None:
        if not (kid := self._kde_id): return self._toast(_("Gelen eşleştirme isteği onaylanamadı."))
        self._run_bg(lambda: bool(self._bridge.accept_pairing(kid)), lambda ok: (self._toast(_("Eşleştirme onaylandı.")), self._sync_after_pair()) if ok else self._toast(_("Gelen eşleştirme isteği onaylanamadı.")), "paron-kde-accept")
    def _run_kde(self, action: Callable[[str], bool], ok_msg: str, err_msg: str) -> None:
        if not (kid := self._kde_id): return self._toast(err_msg)
        self._run_bg(lambda: bool(action(kid)), lambda ok: self._toast(ok_msg if ok else err_msg), "paron-kde-action")
    def _on_browse_files_clicked(self, btn: Gtk.Button) -> None:
        if not (kid := self._kde_id): return
        dev_id = self._device.id if self._device is not None else ""; btn.set_sensitive(False)
        def finish(mount_path: Any) -> None:
            btn.set_sensitive(self._wifi_ready)
            if mount_path is not None:
                if dev_id: self._sftp_mount_failed.discard(dev_id)
                self._toast(open_path_in_file_manager(mount_path)[1])
            else: self._toast(_("Telefon dosyaları açılamadı. Wi-Fi erişimi için F-Droid KDE Connect kurup 'Dosya sistemi erişimi' iznini açın."))
        self._run_bg(lambda: _safe_call(self._bridge, "ensure_sftp_mounted", kid), finish, "paron-browse-files")
    def _on_send_file_clicked(self, _btn: Gtk.Button) -> None:
        if not self._kde_id: return
        top = self.get_toplevel(); chooser = Gtk.FileChooserNative.new(_("Telefona Gönderilecek Dosyaları Seçin"), top if isinstance(top, Gtk.Window) else None, Gtk.FileChooserAction.OPEN, _("Gönder"), _("İptal"))
        chooser.set_select_multiple(True); chooser.set_modal(True); self._file_chooser = chooser; chooser.connect("response", self._on_file_response); chooser.show()
    def _on_file_response(self, dlg: Gtk.FileChooserNative, response: int) -> None:
        paths = dlg.get_filenames() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else []; dlg.destroy(); self._file_chooser = None
        if paths: self._send_files(paths)
    def _on_drag_data_received(self, _w: Gtk.Widget, ctx: Gdk.DragContext, _x: int, _y: int, data: Gtk.SelectionData, _i: int, time_ms: int) -> None:
        uris = [u for u in (data.get_uris() or []) if u.strip()]; ok = bool(uris and self._kde_id)
        self._send_files(uris) if ok else (self._toast(_("Dosya göndermek için cihazın Wi-Fi köprüsü bağlı olmalıdır.")) if not self._kde_id else None)
        Gtk.drag_finish(ctx, ok, False, time_ms)
    def _send_files(self, items: list[str]) -> None:
        if not (kid := self._kde_id) or not (files := list(items)): return
        def _done(res: Any) -> None:
            sent = int(res or 0)
            self._toast(_("{count} dosya cihaza gönderildi.").format(count=sent) if sent == len(files) else (_("{sent}/{total} dosya gönderildi.").format(sent=sent, total=len(files)) if sent > 0 else _("Dosya gönderimi başarısız oldu.")))
        self._run_bg(lambda: sum(1 for item in files if self._bridge.share_file(kid, item)), _done, "paron-kde-files")
    def _on_share_submit(self, _btn: Gtk.Button | None) -> None:
        if not (text := self._share_entry.get_text().strip()) or not (kid := self._kde_id): return
        is_url = text.startswith(("http://", "https://"))
        def _done(ok: Any) -> None:
            if ok and self._share_entry.get_text().strip() == text: self._share_entry.set_text("")
            self._toast((_("Bağlantı cihaza gönderildi.") if is_url else _("Metin cihaza gönderildi.")) if ok else _("Paylaşım gönderilemedi."))
        self._run_bg(lambda: bool(self._bridge.share_url(kid, text) if is_url else self._bridge.share_text(kid, text)), _done, "paron-kde-share")
    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        for attr in ("_pair_timer", "_poll_timer"): (GLib.source_remove(tid), setattr(self, attr, 0)) if (tid := getattr(self, attr)) else None
        if self._file_chooser is not None: self._file_chooser.destroy(); self._file_chooser = None
__all__ = ["HomePanel"]
