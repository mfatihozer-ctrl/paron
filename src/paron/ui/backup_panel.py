"""Seçili cihaz için Pardus 25 native GTK 3.0 canlı yedekleme, geçmiş ve APK/veri yedekleme paneli."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

import gi; gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron.core.backup_service import BackupProgress, BackupService, BackupSummary
from paron.core.ledger import BackupLedger, BackupRunRecord
from paron.core.models import DetectedDevice, DeviceRecord, ProfileSettings
from paron.core.profiles import ProfileService
from paron.engines.adb_tools import AdbDeviceTools, InstalledApp
from paron.engines.kdeconnect_bridge import KdeConnectBridge
from paron.engines.transfer_factory import create_transfer_engine
from paron.i18n import _
from paron.ui.profile_editor import DEDUP_OPTIONS, TRANSPORT_OPTIONS
from paron.ui.theme import make_icon_button

_T = TypeVar("_T")
_DEDUP_LABELS, _TRANSPORT_LABELS = dict(DEDUP_OPTIONS), dict(TRANSPORT_OPTIONS)
_STATUS_LABELS = {"completed": _("Tamamlandı"), "cancelled": _("İptal Edildi"), "failed": _("Hata"), "running": _("Çalışıyor")}
_IDLE_COUNTERS = _("Taranan: 0 • Kopyalanan: 0 • Atlanan: 0 • Boşaltılan: 0 • Hata: 0")

def _pad(w: Gtk.Widget, tb: int, lr: int) -> None: w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)
def _sep_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _d: Any) -> None:
    if before is not None and row.get_header() is None: sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.show(); row.set_header(sep)
def _dim(text: str = "", **kw: Any) -> Gtk.Label: lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl
def _fmt_bytes(size: int) -> str:
    val = float(max(0, int(size)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024 or unit == "TB": return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024
    return "0 B"
def _fmt_ts(raw: str | None) -> str:
    try: return datetime.fromisoformat(raw).astimezone().strftime("%d.%m.%Y %H:%M") if raw else _("Bilinmiyor")
    except ValueError: return raw or _("Bilinmiyor")
def _resolve_adb_serial(detected: DetectedDevice | None) -> str:
    return next((i.value.strip() for i in detected.identities if i.kind == "adb_serial" and i.value.strip()), "") if (detected and detected.adb_authorized) else ""
def _resolve_kde_id(device: DeviceRecord | None, detected: DetectedDevice | None) -> str:
    return next((i.value.strip() for s in (detected.identities if detected else (), device.identities if device else ()) for i in s if i.kind == "kdeconnect_id" and i.value.strip()), "")


def _explain_unavailable(detected: DetectedDevice | None, profile: ProfileSettings) -> str:
    if detected is None: return _("Cihaz çevrimdışı — Önizleme veya yedekleme için cihazı USB veya Wi-Fi ile bağlayın.")
    pref = (profile.preferred_transport or "auto").strip().lower()
    if "adb" in detected.channels and not detected.adb_authorized and pref in ("adb", "auto"):
        return _("ADB yetkilendirmesi bekleniyor — Telefon ekranındaki USB hata ayıklama onayını verin.")
    if pref == "adb": return _("Profil yalnızca ADB kanalını istiyor, ancak yetkili ADB bağlantısı bulunamadı.")
    if pref == "mtp": return _("Profil yalnızca MTP kanalını istiyor, ancak cihazda MTP depolama erişimi bulunamadı.")
    if pref == "wifi":
        return _(
            "Profil yalnızca Wi-Fi kanalını istiyor, ancak KDE Connect SFTP erişimi bulunamadı. "
            "Telefonda F-Droid KDE Connect → Dosya Sistemi Erişimi iznini açın."
        )
    return _("Seçili taşıma tercihi ({transport}) için kullanılabilir bir aktarım kanalı yok.").format(transport=_TRANSPORT_LABELS.get(pref, profile.preferred_transport))

class BackupPanel(Gtk.Box):
    """Cihaz yedekleme özeti, canlı ilerleme, koşu geçmişi ve APK/veri yedekleme paneli."""

    def __init__(
        self, profile_service: ProfileService, ledger: BackupLedger, backup_service: BackupService,
        on_toast: Callable[[str], None] | None = None, bridge: KdeConnectBridge | None = None,
        adb_tools: AdbDeviceTools | None = None,
        on_backup_completed: Callable[[], None] | None = None,
        on_connect_wireless_adb: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._profiles, self._ledger, self._backup_service, self._on_toast = profile_service, ledger, backup_service, on_toast
        self._bridge, self._adb_tools = bridge, adb_tools if adb_tools is not None else AdbDeviceTools()
        self._on_backup_completed = on_backup_completed
        self._on_connect_wireless_adb = on_connect_wireless_adb
        self._device: DeviceRecord | None = None; self._detected: DetectedDevice | None = None
        self._profile: ProfileSettings | None = None; self._adb_serial = ""; self._kde_id = ""
        self._running, self._cancel_event, self._pulse_timer, self._destroyed = False, None, 0, False
        self._show_all_history = False; self._contacts_btn: Gtk.Button | None = None
        self._contacts_tip = _("Rehberi vCard (.vcf) olarak yedekle")
        self._file_chooser: Gtk.FileChooserNative | None = None; self._clear_dlg: Gtk.Dialog | None = None
        self._apps_dlg: Gtk.Dialog | None = None; self._apps_dlg_list: Gtk.ListBox | None = None
        self._apps_dlg_search: Gtk.SearchEntry | None = None; self._apps_dlg_status: Gtk.Label | None = None
        self._apps_dlg_entries: list[InstalledApp] = []; self._apps_dlg_loading = False
        self._summary_values: dict[str, Gtk.Label] = {}; self._adb_btns: list[tuple[Gtk.Button, str]] = []

        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12); _pad(self._content, 16, 18); self._content.set_margin_top(9)
        scrolled.add(self._content); self.pack_start(scrolled, True, True, 0)

        self._build_summary_card(); self._build_action_bar(); self._build_progress_card()
        self._build_history_card(); self.connect("destroy", self._on_destroy); self._refresh_adb_controls()

    def _add_section(self, title: str, extra: Gtk.Widget | None = None) -> Gtk.Frame:
        sec, hdr = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(xalign=0.0, valign=Gtk.Align.CENTER); lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>"); hdr.pack_start(lbl, True, True, 0)
        if extra is not None: hdr.pack_end(extra, False, False, 0)
        frame = Gtk.Frame(); frame.get_style_context().add_class("paron-card")
        sec.pack_start(hdr, False, False, 0); sec.pack_start(frame, False, False, 0); self._content.pack_start(sec, False, False, 0); return frame

    def _build_history_card(self) -> None:
        self._clear_history_btn = make_icon_button(_("Geçmişi Temizle"), "edit-clear-symbolic", self._on_clear_history_clicked); self._clear_history_btn.set_sensitive(False)
        self._history_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE); self._history_list.get_style_context().add_class("paron-card"); self._history_list.set_header_func(_sep_header, None)
        frame = self._add_section(_("Yedekleme Geçmişi"), self._clear_history_btn); frame.add(self._history_list)
        self._toggle_history_btn = Gtk.Button(halign=Gtk.Align.CENTER, no_show_all=True); self._toggle_history_btn.connect("clicked", self._on_toggle_history_clicked)
        frame.get_parent().pack_start(self._toggle_history_btn, False, False, 0)

    def _build_summary_card(self) -> None:
        def _item(icon_name: str, label_text: str, ellipsize: Pango.EllipsizeMode, expand: bool = False) -> tuple[Gtk.Box, Gtk.Label]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.pack_start(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU), False, False, 0); row.pack_start(Gtk.Label(label=label_text, xalign=0.0), False, False, 0)
            val = _dim("-", xalign=0.0, ellipsize=ellipsize, hexpand=expand); row.pack_start(val, expand, expand, 0); return row, val
        stats_pill = Gtk.Label(label="-", xalign=0.0, valign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.END); stats_pill.get_style_context().add_class("paron-pill"); self._summary_values["stats"] = stats_pill
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16); _pad(box, 8, 12)
        target_row, self._summary_values["target"] = _item("folder-symbolic", _("Hedef:"), Pango.EllipsizeMode.MIDDLE, True)
        self._channel_badge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5, valign=Gtk.Align.CENTER)
        self._channel_badge.get_style_context().add_class("paron-badge-offline")
        self._channel_icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic", Gtk.IconSize.MENU)
        self._channel_lbl = Gtk.Label(label=_("Cihaz seçilmedi"), xalign=0.0)
        self._channel_badge.pack_start(self._channel_icon, False, False, 0)
        self._channel_badge.pack_start(self._channel_lbl, False, False, 0)
        self._wireless_adb_btn = Gtk.Button(label=_("ADB Bağla"), no_show_all=True, valign=Gtk.Align.CENTER)
        self._wireless_adb_btn.set_tooltip_text(_("Kablosuz ADB bağlantısı kur"))
        self._wireless_adb_btn.connect("clicked", lambda _b: self._on_connect_wireless_adb() if self._on_connect_wireless_adb is not None else None)
        self._wireless_adb_btn.hide()
        top.pack_start(target_row, True, True, 0)
        top.pack_end(self._channel_badge, False, False, 0)
        top.pack_end(self._wireless_adb_btn, False, False, 0)
        policy_row, self._summary_values["policy"] = _item("emblem-synchronizing-symbolic", _("Politika:"), Pango.EllipsizeMode.END, True)
        offload_row, self._summary_values["offload"] = _item("security-high-symbolic", _("Boşaltma:"), Pango.EllipsizeMode.END, False)
        bottom.pack_start(policy_row, True, True, 0); bottom.pack_start(offload_row, False, False, 0); box.pack_start(top, False, False, 0); box.pack_start(bottom, False, False, 0)
        self._add_section(_("Etkin Profil ve Yedek Özeti"), stats_pill).add(box)

    def _build_action_bar(self) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._preview_btn = make_icon_button(_("Önizle"), "edit-find-symbolic", lambda _b: self._start_run(dry_run=True))
        self._preview_btn.set_tooltip_text(_("Önizle (Kuru Çalıştırma)"))
        self._backup_btn = make_icon_button(_("Şimdi Yedekle"), "document-save-symbolic", lambda _b: self._start_run(dry_run=False))
        self._cancel_btn = make_icon_button(_("İptal Et"), "process-stop-symbolic", self._on_cancel_clicked); self._cancel_btn.set_sensitive(False)
        for btn in (self._preview_btn, self._backup_btn, self._cancel_btn): row.pack_start(btn, False, False, 0)
        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL); sep.set_margin_top(2); sep.set_margin_bottom(2)
        row.pack_start(sep, False, False, 2)
        for key, label, icon, cb, tip in (
            ("apps", _("Uygulamalar"), "view-list-symbolic", self._on_list_apps_clicked, _("Yüklü kullanıcı uygulamalarını listele ve APK yedeği al")),
            ("apk", _("APK Kur"), "system-software-install-symbolic", self._on_install_apk_clicked, _("PC'den cihaza APK kur")),
            ("vcf", _("Rehber (.vcf)"), "contact-new-symbolic", self._on_export_contacts_clicked, self._contacts_tip),
            ("sms", _("SMS (.json)"), "document-save-as-symbolic", self._on_export_sms_clicked, _("SMS mesajlarını JSON olarak yedekle")),
        ):
            btn = make_icon_button(label, icon, cb); btn.set_tooltip_text(tip); row.pack_start(btn, False, False, 0)
            if key == "vcf": self._contacts_btn = btn
            else: self._adb_btns.append((btn, tip))
        self._content.pack_start(row, False, False, 0)

    def _build_progress_card(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); _pad(box, 10, 12)
        self._progress_bar = Gtk.ProgressBar(show_text=True, text=_("Hazır")); self._progress_bar.get_style_context().add_class("paron-storage")
        self._current_file_lbl = _dim(_("Henüz işlem başlatılmadı."), xalign=0.0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self._counters_lbl, self._result_lbl = Gtk.Label(label=_IDLE_COUNTERS, xalign=0.0, wrap=True), Gtk.Label(label="", xalign=0.0, wrap=True, no_show_all=True)
        for w in (self._progress_bar, self._current_file_lbl, self._counters_lbl, self._result_lbl): box.pack_start(w, False, False, 0)
        self._add_section(_("Canlı İlerleme ve Sonuç")).add(box)

    def set_device(self, device: DeviceRecord, detected: DetectedDevice | None) -> None:
        """Seçili cihazı ve canlı bağlantı durumunu panele yükler."""
        changed = self._device is None or self._device.id != device.id
        self._device, self._detected = device, detected
        self._profile = self._profiles.get_effective_profile(device.id).settings
        self._adb_serial = _resolve_adb_serial(detected); self._kde_id = _resolve_kde_id(device, detected)
        if changed:
            self._show_all_history = False
            self._close_apps_dialog()
            if not self._running:
                self._progress_bar.set_fraction(0); self._progress_bar.set_text(_("Hazır"))
                self._current_file_lbl.set_text(_("Henüz işlem başlatılmadı.")); self._counters_lbl.set_text(_IDLE_COUNTERS); self._result_lbl.hide()
        elif self._apps_dlg is not None and not self._apps_dlg_loading:
            self._render_apps_dialog_list()
        self._refresh_summary_card(); self._refresh_controls(); self._refresh_adb_controls(); self._refresh_history()
    def _refresh_summary_card(self) -> None:
        if self._device is None or self._profile is None: return
        s, stats = self._profile, self._ledger.get_device_stats(self._device.id)
        target_txt, policy_txt = f"{s.backup_root}  •  {s.folder_template}", f"{_DEDUP_LABELS.get(s.dedup_mode, s.dedup_mode)}  •  {_TRANSPORT_LABELS.get(s.preferred_transport, s.preferred_transport)}"
        offload_txt, offload_tip = (_("Açık ({days} gün)").format(days=s.offload_keep_recent_days), _("Açık (Son {days} gün telefonda korunur)").format(days=s.offload_keep_recent_days)) if s.offload_after_backup else (_("Kapalı"), _("Kapalı (Telefondan dosya silinmez)"))
        stats_txt = _("{files} dosya • {size} • {offloaded} boşaltıldı").format(files=stats["total_files"], size=_fmt_bytes(stats["total_bytes"]), offloaded=stats["offloaded_files"])
        for k, txt, tip in (("target", target_txt, target_txt), ("policy", policy_txt, policy_txt), ("offload", offload_txt, offload_tip), ("stats", stats_txt, stats_txt)):
            lbl = self._summary_values[k]; lbl.set_text(txt); lbl.set_tooltip_text(tip)
    def _set_controls_state(
        self, can_run: bool, can_cancel: bool, badge_text: str, tooltip: str, *, icon_name: str, online: bool,
    ) -> None:
        self._preview_btn.set_sensitive(can_run); self._backup_btn.set_sensitive(can_run)
        self._cancel_btn.set_sensitive(can_cancel)
        self._channel_icon.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
        self._channel_lbl.set_text(badge_text)
        self._channel_badge.set_tooltip_text(tooltip)
        ctx = self._channel_badge.get_style_context()
        ctx.add_class("paron-badge-online" if online else "paron-badge-offline")
        ctx.remove_class("paron-badge-offline" if online else "paron-badge-online")
    def _refresh_controls(self) -> None:
        if self._running:
            return self._set_controls_state(
                False, True, _("İşlem Sürüyor"), _("Aktif yedekleme veya önizleme işlemi sürüyor..."),
                icon_name="emblem-synchronizing-symbolic", online=True,
            )
        if self._device is None or self._profile is None:
            return self._set_controls_state(
                False, False, _("Cihaz Seçilmedi"), _("Cihaz seçilmedi."),
                icon_name="dialog-information-symbolic", online=False,
            )
        engine = create_transfer_engine(self._detected, self._profile.preferred_transport, bridge=self._bridge) if self._detected else None
        if engine is not None:
            ch = engine.name.upper()
            icon = {"wifi": "network-wireless-symbolic", "mtp": "drive-removable-media-symbolic"}.get(engine.name.lower(), "emblem-ok-symbolic")
            return self._set_controls_state(
                True, False, _("{channel} Hazır").format(channel=ch), _("Aktarım kanalı hazır: {channel}").format(channel=ch),
                icon_name=icon, online=True,
            )
        tooltip = _explain_unavailable(self._detected, self._profile)
        if self._detected is None:
            badge_text, icon = _("Çevrimdışı"), "network-offline-symbolic"
        elif "adb" in self._detected.channels and not self._detected.adb_authorized and (self._profile.preferred_transport or "auto").strip().lower() in ("adb", "auto"):
            badge_text, icon = _("ADB Onayı Bekliyor"), "dialog-password-symbolic"
        else:
            badge_text, icon = _("Kanal Hazır Değil"), "dialog-warning-symbolic"
        self._set_controls_state(False, False, badge_text, tooltip, icon_name=icon, online=False)
    def _is_kde_ready(self) -> bool:
        if not self._kde_id or self._bridge is None: return False
        if callable(cached_fn := getattr(self._bridge, "get_cached_device_state", None)):
            if (st := cached_fn(self._kde_id)) is not None: return bool(st.is_reachable and st.is_paired)
        return self._detected is not None and "wifi" in self._detected.channels
    def _refresh_adb_controls(self) -> None:
        adb_ok = bool(self._adb_serial) and self._adb_tools.is_available()
        kde_ok = self._is_kde_ready() and callable(getattr(self._bridge, "export_contacts_vcf", None))
        for btn, normal_tip in self._adb_btns:
            btn.set_sensitive(adb_ok)
            btn.set_tooltip_text(normal_tip if adb_ok else _("Yetkili ADB bağlantısı gerekir."))
        if self._contacts_btn is not None:
            can_contacts = adb_ok or kde_ok
            self._contacts_btn.set_sensitive(can_contacts)
            self._contacts_btn.set_tooltip_text(self._contacts_tip if can_contacts else _("KDE Connect veya yetkili ADB bağlantısı gerekir."))
        self._wireless_adb_btn.set_visible(
            self._device is not None and not self._adb_serial and self._on_connect_wireless_adb is not None
        )
    def refresh_history(self) -> None:
        """Yedekleme geçmişi ve özet istatistiklerini yeniler."""
        self._refresh_summary_card(); self._refresh_history()
    def is_busy_for(self, device_id: str) -> bool:
        """Seçili cihaz için aktif yedekleme veya önizleme çalışıp çalışmadığını döner."""
        return bool(self._running and self._device is not None and self._device.id == device_id)
    def _refresh_history(self) -> None:
        for child in self._history_list.get_children(): self._history_list.remove(child)
        if self._device is None: self._clear_history_btn.set_sensitive(False); self._toggle_history_btn.hide(); return
        runs = self._ledger.list_runs(self._device.id, limit=100)
        self._clear_history_btn.set_sensitive(bool(runs))
        visible = runs if self._show_all_history else runs[:5]
        if not runs:
            row, lbl = Gtk.ListBoxRow(activatable=False, selectable=False), _dim(_("Bu cihaz için henüz yedekleme veya önizleme kaydı yok."), xalign=0.0)
            _pad(lbl, 10, 12); row.add(lbl); self._history_list.add(row)
        else:
            for run in visible: self._history_list.add(self._build_history_row(run))
        self._history_list.show_all()
        if len(runs) > 5:
            self._toggle_history_btn.set_label(_("İlk 5 Kaydı Göster") if self._show_all_history else _("Tümünü Göster ({count})").format(count=len(runs)))
            self._toggle_history_btn.show()
        else: self._toggle_history_btn.hide()
    def _on_toggle_history_clicked(self, _btn: Gtk.Button) -> None:
        self._show_all_history = not self._show_all_history; self._refresh_history()
    def _on_clear_history_clicked(self, _btn: Gtk.Button) -> None:
        if self._device is None: return
        if self._clear_dlg is not None: self._clear_dlg.destroy(); self._clear_dlg = None
        dev_id, top = self._device.id, self.get_toplevel()
        dlg = Gtk.MessageDialog(transient_for=top if isinstance(top, Gtk.Window) else None, modal=True, message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.NONE, text=_("Yedekleme geçmişi temizlensin mi?"))
        dlg.format_secondary_text(_("Yalnızca bu cihazın geçmiş kayıt listesi silinir; yedeklenmiş dosyalarınız ve artımlı kayıt defteri korunur."))
        dlg.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Temizle"), Gtk.ResponseType.OK)
        dlg.connect("response", self._on_clear_history_response, dev_id); dlg.connect("destroy", lambda _d: setattr(self, "_clear_dlg", None))
        self._clear_dlg = dlg; dlg.show_all()
    def _on_clear_history_response(self, dlg: Gtk.MessageDialog, response: int, dev_id: str) -> None:
        dlg.destroy(); self._clear_dlg = None
        if response != Gtk.ResponseType.OK or self._destroyed: return
        deleted = self._ledger.clear_runs(dev_id); self._show_all_history = False
        if self._device is not None and self._device.id == dev_id: self._refresh_history()
        self._toast(_("{count} geçmiş kaydı temizlendi.").format(count=deleted))
    def _build_history_row(self, run: BackupRunRecord) -> Gtk.ListBoxRow:
        row, vb = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2); _pad(vb, 8, 12)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        mode_txt = _("Önizleme") if run.dry_run else (_("Otomatik Yedek") if bool(getattr(run, "is_auto", False)) else _("Yedek"))
        status_txt = _STATUS_LABELS.get(run.status, run.status)
        title_lbl = Gtk.Label(xalign=0.0); title_lbl.set_markup(f"<b>{GLib.markup_escape_text(_fmt_ts(run.started_at))}</b>  •  {GLib.markup_escape_text(mode_txt)} ({GLib.markup_escape_text(run.transport.upper())})")
        status_lbl = Gtk.Label(label=status_txt, valign=Gtk.Align.CENTER)
        if run.status != "completed": status_lbl.get_style_context().add_class("dim-label")
        top.pack_start(title_lbl, True, True, 0); top.pack_end(status_lbl, False, False, 0)
        sub_txt = _("{copy_lbl}: {copied} • Atlanan: {skipped} • Boşaltılan: {offloaded} • Hata: {errors} • {size}").format(
            copy_lbl=_("Kopyalanacak") if run.dry_run else _("Kopyalanan"), copied=run.copied_count,
            skipped=run.skipped_count, offloaded=run.offloaded_count, errors=run.error_count, size=_fmt_bytes(run.bytes_copied))
        vb.pack_start(top, False, False, 0); vb.pack_start(_dim(sub_txt, xalign=0.0, wrap=True), False, False, 0)
        row.add(vb); return row
    def _start_run(self, *, dry_run: bool) -> None:
        if self._running or self._device is None or self._detected is None or self._profile is None: return
        is_dev_running = getattr(self._backup_service, "is_device_running", None)
        if callable(is_dev_running) and is_dev_running(self._device.id):
            self._toast(_("Bu cihaz için zaten aktif bir yedekleme çalışıyor."))
            return
        engine = create_transfer_engine(self._detected, self._profile.preferred_transport, bridge=self._bridge)
        if engine is None: return self._refresh_controls()
        device, cancel_event = self._device, threading.Event()
        self._cancel_event, self._running = cancel_event, True; self._result_lbl.hide()
        self._progress_bar.set_fraction(0); self._progress_bar.set_text(_("Taranıyor..."))
        self._current_file_lbl.set_text(_("Cihaz dosyaları taranıyor...")); self._counters_lbl.set_text(_IDLE_COUNTERS)
        self._stop_pulse(); self._pulse_timer = GLib.timeout_add(120, self._on_pulse_tick); self._refresh_controls()

        def _worker() -> None:
            summary, err_msg = None, None
            try: summary = self._backup_service.run_backup(device, engine, dry_run=dry_run, cancel_event=cancel_event, on_progress=lambda prog: GLib.idle_add(self._apply_progress, prog))
            except Exception as exc: err_msg = str(exc)
            finally: GLib.idle_add(self._on_run_finished, summary, err_msg)

        threading.Thread(target=_worker, name="paron-backup", daemon=True).start()
    def _on_cancel_clicked(self, _btn: Gtk.Button) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set(); self._cancel_btn.set_sensitive(False); self._current_file_lbl.set_text(_("İptal ediliyor, mevcut dosya tamamlanıyor..."))
    def _stop_pulse(self) -> None:
        if self._pulse_timer: GLib.source_remove(self._pulse_timer); self._pulse_timer = 0
    def _on_pulse_tick(self) -> bool:
        if self._destroyed or not self._running: self._pulse_timer = 0; return GLib.SOURCE_REMOVE
        self._progress_bar.pulse(); return GLib.SOURCE_CONTINUE
    def _apply_progress(self, progress: BackupProgress) -> bool:
        if self._destroyed or not self._running: return GLib.SOURCE_REMOVE
        if progress.total > 0:
            self._stop_pulse(); self._progress_bar.set_fraction(progress.fraction)
            self._progress_bar.set_text(f"{progress.processed}/{progress.total} ({int(progress.fraction * 100)}%)")
        if progress.current_file: self._current_file_lbl.set_text(progress.current_file)
        elif progress.phase == "scanning": self._current_file_lbl.set_text(_("Kaynak klasörler taranıyor..."))
        self._counters_lbl.set_text(_("{copy_lbl}: {copied} • Atlanan: {skipped} • Boşaltılan: {offloaded} • Hata: {errors} • Taranan: {total}").format(copy_lbl=_("Kopyalanacak") if progress.dry_run else _("Kopyalanan"), copied=progress.copied_count, skipped=progress.skipped_count, offloaded=progress.offloaded_count, errors=progress.error_count, total=progress.total))
        return GLib.SOURCE_REMOVE
    def _on_run_finished(self, summary: BackupSummary | None, error_text: str | None) -> bool:
        if self._destroyed: return GLib.SOURCE_REMOVE
        self._stop_pulse(); self._running, self._cancel_event = False, None
        if error_text is not None or summary is None:
            msg = error_text or _("Bilinmeyen bir hata oluştu.")
            self._progress_bar.set_fraction(0); self._progress_bar.set_text(_("Hata")); self._current_file_lbl.set_text(msg)
            text = _("İşlem başarısız: {err}").format(err=msg)
        else:
            if summary.status == "completed": self._progress_bar.set_fraction(1)
            status_txt = _STATUS_LABELS.get(summary.status, summary.status)
            self._progress_bar.set_text(status_txt); self._current_file_lbl.set_text(_("Tamamlandı") if summary.status == "completed" else status_txt)
            tpl = _("Önizleme ({status}): {copied} dosya kopyalanacak ({size}), {skipped} dosya atlanacak, {offloaded} dosya boşaltma adayı.") if summary.dry_run else _("Sonuç ({status}): {copied} dosya kopyalandı ({size}), {skipped} dosya atlandı, {offloaded} dosya boşaltıldı, {errors} hata.")
            text = tpl.format(status=status_txt, copied=summary.copied_count, size=_fmt_bytes(summary.bytes_copied), skipped=summary.skipped_count, offloaded=summary.offloaded_count, errors=summary.error_count)
            if not summary.dry_run and summary.errors: text = f"{text}\n{_('İlk hata:')} {summary.errors[0]}"
        self._result_lbl.set_text(text); self._result_lbl.show(); self._toast(text.splitlines()[0])
        self._refresh_summary_card(); self._refresh_controls(); self._refresh_history()
        if error_text is None and summary is not None and not summary.dry_run and summary.status == "completed" and self._on_backup_completed is not None:
            self._on_backup_completed()
        return GLib.SOURCE_REMOVE

    def _toast(self, msg: str) -> None:
        if self._on_toast is not None and not self._destroyed: self._on_toast(msg)
    def _run_bg(self, work: Callable[[], _T], done: Callable[[_T], None]) -> None:
        threading.Thread(target=lambda: GLib.idle_add(self._finish_bg, done, work()), name="paron-backup-adb", daemon=True).start()
    def _finish_bg(self, done: Callable[[Any], None], result: Any) -> bool:
        if not self._destroyed: done(result)
        return GLib.SOURCE_REMOVE
    def _choose_run(
        self, title: str, action: Gtk.FileChooserAction, accept_lbl: str,
        work_fn: Callable[[Path], tuple[bool, str]], *, default_name: str = "", pattern: str = "",
        parent: Gtk.Window | None = None,
    ) -> None:
        if self._file_chooser is not None: self._file_chooser.destroy(); self._file_chooser = None
        top = parent if isinstance(parent, Gtk.Window) else self.get_toplevel()
        chooser = Gtk.FileChooserNative.new(title, top if isinstance(top, Gtk.Window) else None, action, accept_lbl, _("İptal")); chooser.set_modal(True)
        if default_name and action == Gtk.FileChooserAction.SAVE: chooser.set_current_name(default_name)
        if pattern: flt = Gtk.FileFilter(); flt.set_name(pattern); flt.add_pattern(pattern); chooser.add_filter(flt)
        self._file_chooser = chooser; chooser.connect("response", self._on_chooser_response, work_fn); chooser.show()
    def _on_chooser_response(self, dlg: Gtk.FileChooserNative, response: int, work_fn: Callable[[Path], tuple[bool, str]]) -> None:
        path = dlg.get_filename() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else None; dlg.destroy(); self._file_chooser = None
        if path: self._run_bg(lambda: work_fn(Path(path)), lambda r: self._toast(r[1]))
    def _clear_apps_dialog_refs(self) -> None:
        self._apps_dlg = self._apps_dlg_list = self._apps_dlg_search = self._apps_dlg_status = None
        self._apps_dlg_entries = []; self._apps_dlg_loading = False
    def _close_apps_dialog(self) -> None:
        if (dlg := self._apps_dlg) is not None: self._clear_apps_dialog_refs(); dlg.destroy()
    def _set_apps_dlg_placeholder(self, text: str) -> None:
        if self._apps_dlg_list is None: return
        for child in self._apps_dlg_list.get_children(): self._apps_dlg_list.remove(child)
        row, lbl = Gtk.ListBoxRow(activatable=False, selectable=False), _dim(text, xalign=0.0, wrap=True); _pad(lbl, 10, 12)
        row.add(lbl); self._apps_dlg_list.add(row); self._apps_dlg_list.show_all()
    def _on_list_apps_clicked(self, _btn: Gtk.Button) -> None:
        serial = self._adb_serial
        if not serial: return
        self._close_apps_dialog()
        top = self.get_toplevel()
        dlg = Gtk.Dialog(title=_("Yüklü Kullanıcı Uygulamaları (APK)"), transient_for=top if isinstance(top, Gtk.Window) else None, destroy_with_parent=True)
        dlg.set_default_size(540, 440); dlg.add_button(_("Kapat"), Gtk.ResponseType.CLOSE)
        dlg.connect("response", lambda d, _r: d.destroy()); dlg.connect("destroy", lambda _d: self._clear_apps_dialog_refs())
        content = dlg.get_content_area(); content.set_spacing(8); _pad(content, 10, 12)
        hdr, search = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8), Gtk.SearchEntry()
        search.set_placeholder_text(_("Paket adına göre filtrele..."))
        search.connect("changed", lambda _e: self._render_apps_dialog_list())
        status_lbl = _dim(_("Listeleniyor..."), xalign=1.0)
        hdr.pack_start(search, True, True, 0); hdr.pack_end(status_lbl, False, False, 0)
        apps_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        apps_list.get_style_context().add_class("paron-card"); apps_list.set_header_func(_sep_header, None)
        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC); scrolled.add(apps_list)
        content.pack_start(hdr, False, False, 0); content.pack_start(scrolled, True, True, 0)
        self._apps_dlg, self._apps_dlg_list, self._apps_dlg_search, self._apps_dlg_status = dlg, apps_list, search, status_lbl
        self._apps_dlg_entries, self._apps_dlg_loading = [], True
        self._set_apps_dlg_placeholder(_("Kullanıcı uygulamaları listeleniyor..."))
        dlg.show_all()
        self._run_bg(lambda: self._adb_tools.list_user_apps(serial), lambda apps: self._apply_apps_list(serial, apps))
    def _apply_apps_list(self, serial: str, apps: list[InstalledApp]) -> None:
        if self._apps_dlg is None or self._apps_dlg_list is None or serial != self._adb_serial: return
        self._apps_dlg_loading = False; self._apps_dlg_entries = list(apps); self._render_apps_dialog_list()
    def _render_apps_dialog_list(self) -> None:
        if self._apps_dlg is None or self._apps_dlg_list is None or self._apps_dlg_loading: return
        total = len(self._apps_dlg_entries)
        query = self._apps_dlg_search.get_text().strip().lower() if self._apps_dlg_search is not None else ""
        if total == 0:
            if self._apps_dlg_status is not None: self._apps_dlg_status.set_text(_("0 uygulama"))
            return self._set_apps_dlg_placeholder(_("Yüklü üçüncü parti kullanıcı uygulaması bulunamadı."))
        filtered = [a for a in self._apps_dlg_entries if not query or query in a.package_name.lower()]
        if self._apps_dlg_status is not None:
            self._apps_dlg_status.set_text(_("{shown}/{total} uygulama").format(shown=len(filtered), total=total) if query else _("{count} uygulama").format(count=total))
        if not filtered: return self._set_apps_dlg_placeholder(_("Aramayla eşleşen uygulama bulunamadı."))
        for child in self._apps_dlg_list.get_children(): self._apps_dlg_list.remove(child)
        can_adb = bool(self._adb_serial) and self._adb_tools.is_available()
        for app in filtered:
            row, hbox = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8); _pad(hbox, 6, 10)
            btn = Gtk.Button(label=_("APK Yedeği Al"), sensitive=can_adb); btn.connect("clicked", lambda _b, a=app: self._on_backup_apk_clicked(a))
            hbox.pack_start(Gtk.Label(label=app.package_name, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), True, True, 0); hbox.pack_end(btn, False, False, 0); row.add(hbox); self._apps_dlg_list.add(row)
        self._apps_dlg_list.show_all()
    def _on_backup_apk_clicked(self, app: InstalledApp) -> None:
        if serial := self._adb_serial: self._choose_run(_("APK Yedeği İçin Klasör Seçin"), Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), lambda d: self._adb_tools.backup_apk(serial, app, d), parent=self._apps_dlg)
    def _on_install_apk_clicked(self, _btn: Gtk.Button) -> None:
        if serial := self._adb_serial: self._choose_run(_("Cihaza Kurulacak APK Dosyasını Seçin"), Gtk.FileChooserAction.OPEN, _("Kur"), lambda p: self._adb_tools.install_apk(serial, p), pattern="*.apk")
    def _on_export_contacts_clicked(self, _btn: Gtk.Button) -> None:
        kde_id, serial = (self._kde_id if self._is_kde_ready() else ""), (self._adb_serial if (self._adb_serial and self._adb_tools.is_available()) else "")
        if kde_id or serial: self._choose_run(_("Rehberi vCard Olarak Kaydet"), Gtk.FileChooserAction.SAVE, _("Kaydet"), lambda p: self._export_contacts(p, kde_id, serial), default_name="rehber.vcf", pattern="*.vcf")
    def _export_contacts(self, output_path: Path, kde_id: str, serial: str) -> tuple[bool, str]:
        kde_err = ""
        if kde_id and callable(fn := getattr(self._bridge, "export_contacts_vcf", None)):
            try: ok, msg = fn(kde_id, output_path)
            except Exception as exc: ok, msg = False, str(exc)
            if ok: return True, msg
            kde_err = msg
        if serial: return self._adb_tools.export_contacts_vcf(serial, output_path)
        return False, kde_err or _("Rehber yedeklenemedi.")
    def _on_export_sms_clicked(self, _btn: Gtk.Button) -> None:
        if serial := self._adb_serial: self._choose_run(_("SMS Mesajlarını JSON Olarak Kaydet"), Gtk.FileChooserAction.SAVE, _("Kaydet"), lambda p: self._adb_tools.export_sms_json(serial, p), default_name="sms.json", pattern="*.json")
    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True; self._stop_pulse()
        if self._cancel_event is not None: self._cancel_event.set()
        self._close_apps_dialog()
        for attr in ("_file_chooser", "_clear_dlg"):
            if (w := getattr(self, attr)) is not None: w.destroy(); setattr(self, attr, None)

__all__ = ["BackupPanel"]
