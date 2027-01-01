"""Seçili cihaz için Pardus 25 native GTK 3.0 Ekran & Araçlar (scrcpy + Kablosuz ADB) paneli."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

import gi; gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from paron.core.models import DetectedDevice, DeviceRecord, ProfileSettings
from paron.core.profiles import ProfileService
from paron.engines.adb_tools import AdbDeviceTools
from paron.engines.scrcpy_engine import ScrcpyOptions, ScrcpySessionManager, detect_v4l2_devices, is_v4l2loopback_loaded
from paron.engines.wireless_adb import adb_connect_wireless, adb_enable_tcpip, adb_pair_wireless
from paron.i18n import _
from paron.ui.dependency_dialog import show_missing_dependency_dialog
from paron.ui.theme import make_icon_button

_T = TypeVar("_T")


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)


def _dim(text: str = "", **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl


def _resolve_adb_serial(detected: DetectedDevice | None) -> tuple[str, str]:
    if detected is None:
        return "", _("Cihaz çevrimdışı — Ekran yansıtma ve ADB araçları için cihazı USB veya Wi-Fi ADB ile bağlayın.")
    serial = next((i.value.strip() for i in detected.identities if i.kind == "adb_serial" and i.value.strip()), "")
    if not serial:
        return "", _("Yetkili ADB bağlantısı bulunamadı (USB hata ayıklama kapalı veya yalnızca MTP/Wi-Fi bağlı).")
    if not detected.adb_authorized:
        return "", _("ADB yetkilendirmesi bekleniyor — Telefon ekranındaki 'USB Hata Ayıklamaya İzin Ver' istemini onaylayın.")
    return serial, ""


class ToolsPanel(Gtk.Box):
    """Cihaz ekran yansıtma, kayıt, webcam modu ve kablosuz ADB bağlantı paneli."""

    def __init__(
        self, profile_service: ProfileService, scrcpy_manager: ScrcpySessionManager,
        adb_tools: AdbDeviceTools | None = None, on_toast: Callable[[str], None] | None = None,
        on_open_embedded_mirror: Callable[[DeviceRecord, str], None] | None = None,
        scrollable: bool = False, on_open_mirror: Callable[[DeviceRecord, str], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0 if scrollable else 8)
        self._profiles, self._scrcpy = profile_service, scrcpy_manager
        self._adb_tools = adb_tools if adb_tools is not None else AdbDeviceTools()
        self._on_toast, self._on_open_embedded_mirror, self._on_open_mirror = on_toast, on_open_embedded_mirror, on_open_mirror
        self._device: DeviceRecord | None = None; self._detected: DetectedDevice | None = None
        self._profile: ProfileSettings | None = None; self._adb_serial = ""; self._destroyed = False
        self._recording_serial = ""; self._webcam_serial = ""; self._session_poll_timer = 0
        self._file_chooser: Gtk.FileChooserNative | None = None; self._wireless_dlg: Gtk.Dialog | None = None
        self._scrcpy_btns: list[Gtk.Widget] = []; self._adb_btns: list[Gtk.Widget] = []

        if scrollable:
            scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12); _pad(self._content, 16, 18)
            scrolled.add(self._content); self.pack_start(scrolled, True, True, 0)
        else:
            self._content = self

        self._status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, no_show_all=True)
        self._status_lbl = _dim("", xalign=0.0, wrap=True, no_show_all=True)
        self._guide_btn = Gtk.Button(label=_("Nasıl Kurulur?"), no_show_all=True, valign=Gtk.Align.CENTER)
        self._guide_btn.connect("clicked", self._on_guide_clicked)
        self._wireless_btn = Gtk.Button(label=_("Kablosuz ADB Bağla"), no_show_all=True, valign=Gtk.Align.CENTER)
        self._wireless_btn.connect("clicked", self._on_wireless_adb_clicked)
        self._pin_port_btn = Gtk.Button(label=_("Portu Sabitle (5555)"), no_show_all=True, valign=Gtk.Align.CENTER)
        self._pin_port_btn.connect("clicked", self._on_pin_port_clicked)
        self._status_row.pack_start(self._status_lbl, True, True, 0)
        self._status_row.pack_end(self._guide_btn, False, False, 0)
        self._status_row.pack_end(self._wireless_btn, False, False, 0); self._status_row.pack_end(self._pin_port_btn, False, False, 0)
        self._content.pack_start(self._status_row, False, False, 0)

        self._build_actions_card()
        self.connect("destroy", self._on_destroy); self._update_controls()

    def _add_section(self, title: str) -> Gtk.Frame:
        sec = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        lbl = Gtk.Label(xalign=0.0); lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        frame = Gtk.Frame(); frame.get_style_context().add_class("paron-card")
        sec.pack_start(lbl, False, False, 0); sec.pack_start(frame, False, False, 0)
        self._content.pack_start(sec, False, False, 0); return frame

    def _btn(self, label: str, icon_name: str, cb: Callable[[Gtk.Button], None], group: list[Gtk.Widget]) -> Gtk.Button:
        btn = make_icon_button(label, icon_name, cb); group.append(btn); return btn

    def _build_actions_card(self) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8); _pad(row, 8, 10)
        self._screenshot_btn = self._btn(_("Ekran Görüntüsü"), "camera-photo-symbolic", self._on_screenshot_clicked, self._adb_btns)
        self._record_btn = self._btn(_("Ekran Videosu"), "media-record-symbolic", self._on_record_clicked, self._scrcpy_btns)
        self._camera_combo = Gtk.ComboBoxText(); self._camera_combo.append("back", _("Arka")); self._camera_combo.append("front", _("Ön"))
        self._camera_combo.set_active_id("back"); self._camera_combo.set_tooltip_text(_("Webcam Kamerası"))
        self._video_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, no_show_all=True)
        self._video_combo, refresh_video = Gtk.ComboBoxText(), Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh_video.set_tooltip_text(_("Video aygıtlarını yenile")); refresh_video.connect("clicked", lambda _b: self._refresh_video_devices())
        self._video_box.pack_start(self._video_combo, False, False, 0); self._video_box.pack_start(refresh_video, False, False, 0)
        self._webcam_btn = make_icon_button(_("Webcam"), "camera-web-symbolic", self._on_webcam_clicked)
        for w in (self._screenshot_btn, self._record_btn, Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), _dim(_("Webcam Modu:"), valign=Gtk.Align.CENTER), self._camera_combo, self._video_box, self._webcam_btn):
            row.pack_start(w, False, False, 0)
        self._add_section(_("Ekran & Kamera İşlemleri")).add(row)

    def set_device(self, device: DeviceRecord, detected: DetectedDevice | None) -> None:
        """Seçili cihaz ve canlı algılama bilgisine göre Ekran & Araçlar panelini günceller."""
        self._device, self._detected = device, detected
        self._profile = self._profiles.get_effective_profile(device.id).settings
        self._camera_combo.set_active_id(self._profile.webcam_camera_facing if self._profile.webcam_camera_facing in ("back", "front") else "back")
        self._adb_serial, _unused = _resolve_adb_serial(detected)
        self._update_controls(prefer_profile_video=True)

    def _update_controls(self, prefer_profile_video: bool = False) -> None:
        _unused, adb_msg = _resolve_adb_serial(self._detected)
        adb_avail = self._adb_tools.is_available()
        scrcpy_avail = self._scrcpy.is_available()
        has_serial = bool(self._adb_serial)
        adb_ok = has_serial and adb_avail
        scrcpy_ok = has_serial and scrcpy_avail
        for w in self._adb_btns: w.set_sensitive(adb_ok)
        self._record_btn.set_sensitive(has_serial)
        self._record_btn.set_tooltip_text(
            _("scrcpy kurulu değil — kurulum adımları için tıklayın") if (has_serial and not scrcpy_avail) else None
        )
        self._sync_session_buttons()
        warns = [adb_msg] if adb_msg else ([] if adb_avail else [_("Sistemde 'adb' komutu bulunamadı.")])
        if has_serial and not scrcpy_avail:
            warns.append(_("Sistemde 'scrcpy' komutu bulunamadı."))
        missing_dep = (not adb_avail) or (not scrcpy_avail)
        pin_ok = has_serial and ":" in self._adb_serial and not self._adb_serial.endswith(":5555")
        self._status_lbl.set_text(" ".join(warns)); self._status_lbl.set_visible(bool(warns))
        self._wireless_btn.set_visible(not self._adb_serial); self._pin_port_btn.set_visible(pin_ok)
        self._guide_btn.set_visible(missing_dep)
        self._status_row.set_visible(bool(warns) or not self._adb_serial or pin_ok or missing_dep)
        self._refresh_video_devices(scrcpy_ok, prefer_profile=prefer_profile_video)

    def _open_dep_guide(self, key: str) -> None:
        top = self.get_toplevel()
        show_missing_dependency_dialog(
            top if isinstance(top, Gtk.Window) else None,
            key,
            on_recheck=self._update_controls,
            on_toast=self._toast,
        )

    def _on_guide_clicked(self, _btn: Gtk.Button) -> None:
        self._open_dep_guide("adb" if not self._adb_tools.is_available() else "scrcpy")

    def _refresh_video_devices(self, scrcpy_ok: bool | None = None, prefer_profile: bool = False) -> None:
        scrcpy_avail = self._scrcpy.is_available() if scrcpy_ok is None else (bool(scrcpy_ok) or self._scrcpy.is_available())
        has_serial = bool(self._adb_serial)
        loaded, devs, prev = is_v4l2loopback_loaded(), detect_v4l2_devices(), self._video_combo.get_active_id()
        pref_dev = self._profile.webcam_video_device if self._profile else ""
        self._video_combo.remove_all()
        for dev in devs: self._video_combo.append(dev, dev)
        target = "" if prefer_profile else (prev if prev and prev in devs else "")
        if not target: target = pref_dev if pref_dev and pref_dev in devs else (devs[0] if devs else "")
        if target: self._video_combo.set_active_id(target)
        (self._video_box.foreach(lambda w: w.show_all()), self._video_box.show()) if len(devs) > 1 else self._video_box.hide()
        if not scrcpy_avail:
            tip = _("scrcpy kurulu değil — kurulum adımları için tıklayın")
        elif not loaded or not devs:
            tip = _("Sanal kamera kurulumu gerekiyor — kurulum adımları için tıklayın")
        else:
            tip = _("Webcam Başlat")
        cam_active = bool(self._webcam_serial and self._adb_serial == self._webcam_serial)
        self._webcam_btn.set_tooltip_text(tip); self._webcam_btn.set_sensitive(cam_active or has_serial)

    def _toast(self, msg: str) -> None:
        if self._on_toast is not None and not self._destroyed: self._on_toast(msg)

    def _run_bg(self, work: Callable[[], _T], done: Callable[[_T], None]) -> None:
        threading.Thread(target=lambda: GLib.idle_add(lambda r: (not self._destroyed and done(r), GLib.SOURCE_REMOVE)[1], work()), name="paron-tools-bg", daemon=True).start()

    def _build_scrcpy_opts(self, *, record_path: Path | None = None, camera_mode: bool = False, camera_facing: str = "back", v4l2_sink: str | None = None, camera_size: str | None = None) -> ScrcpyOptions:
        p, title = self._profile or ProfileSettings(), f"Paron — {self._device.display_name}" if self._device else "Paron — Ekran Yansıtma"
        return ScrcpyOptions(serial=self._adb_serial, turn_screen_off=p.scrcpy_turn_screen_off, max_size=p.scrcpy_max_size, audio_enabled=p.scrcpy_audio_enabled,
                             record_path=record_path, window_title=title, camera_mode=camera_mode, camera_facing=camera_facing, v4l2_sink=v4l2_sink, camera_size=camera_size or p.webcam_resolution)

    def _choose_run(self, title: str, action: Gtk.FileChooserAction, accept_lbl: str, work_fn: Callable[[Path], tuple[bool, str]], *, default_name: str = "", pattern: str = "", ok_fmt: str = "", on_done: Callable[[tuple[bool, str]], None] | None = None) -> None:
        top = self.get_toplevel(); chooser = Gtk.FileChooserNative.new(title, top if isinstance(top, Gtk.Window) else None, action, accept_lbl, _("İptal")); chooser.set_modal(True)
        if default_name and action == Gtk.FileChooserAction.SAVE: chooser.set_current_name(default_name)
        if pattern: flt = Gtk.FileFilter(); flt.set_name(pattern); flt.add_pattern(pattern); chooser.add_filter(flt)
        self._file_chooser = chooser; chooser.connect("response", self._on_chooser_response, work_fn, ok_fmt, on_done); chooser.show()

    def _on_chooser_response(self, dlg: Gtk.FileChooserNative, response: int, work_fn: Callable[[Path], tuple[bool, str]], ok_fmt: str, on_done: Callable[[tuple[bool, str]], None] | None) -> None:
        path = dlg.get_filename() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else None; dlg.destroy(); self._file_chooser = None
        if path:
            self._run_bg(lambda: work_fn(Path(path)), lambda r: (on_done(r) if on_done is not None else None, self._toast(ok_fmt.format(path=r[1], target=path) if ok_fmt and r[0] else r[1])))

    def _sync_btn(self, btn: Gtk.Button, serial_attr: str, active_lbl: str, idle_lbl: str, idle_icon: str) -> bool:
        serial = getattr(self, serial_attr)
        if serial and not self._scrcpy.is_running(serial): setattr(self, serial_attr, ""); serial = ""
        active = bool(serial and self._adb_serial == serial)
        btn.set_label(active_lbl if active else idle_lbl)
        btn.set_image(Gtk.Image.new_from_icon_name("media-playback-stop-symbolic" if active else idle_icon, Gtk.IconSize.BUTTON))
        return active

    def _sync_session_buttons(self) -> None:
        self._sync_btn(self._record_btn, "_recording_serial", _("Kaydı Durdur"), _("Ekran Videosu"), "media-record-symbolic")
        if self._sync_btn(self._webcam_btn, "_webcam_serial", _("Webcam Durdur"), _("Webcam"), "camera-web-symbolic"):
            self._webcam_btn.set_sensitive(True)

    def _poll_sessions(self) -> bool:
        if self._destroyed: self._session_poll_timer = 0; return GLib.SOURCE_REMOVE
        was_cam = bool(self._webcam_serial); self._sync_session_buttons()
        if was_cam and not self._webcam_serial: self._refresh_video_devices()
        if not (self._recording_serial or self._webcam_serial): self._session_poll_timer = 0; return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _activate_session(self, serial: str, attr: str) -> None:
        self._recording_serial, self._webcam_serial = (serial, "") if attr == "_recording_serial" else ("", serial)
        self._sync_session_buttons(); self._refresh_video_devices()
        if not self._session_poll_timer: self._session_poll_timer = GLib.timeout_add(1000, self._poll_sessions)

    def _stop_active(self, serial: str, attr: str, ok_msg: str, none_msg: str) -> bool:
        if getattr(self, attr) != serial or not self._scrcpy.is_running(serial): return False
        setattr(self, attr, ""); self._sync_session_buttons(); self._refresh_video_devices()
        self._run_bg(lambda: self._scrcpy.stop_session(serial), lambda stopped: self._toast(ok_msg if stopped else none_msg))
        return True

    def _on_screenshot_clicked(self, _btn: Gtk.Button) -> None:
        if serial := self._adb_serial:
            self._choose_run(_("Ekran Görüntüsünü Kaydet"), Gtk.FileChooserAction.SAVE, _("Kaydet"), lambda p: self._scrcpy.capture_screenshot(serial, p), default_name=f"paron-ekran-{datetime.now():%Y%m%d-%H%M%S}.png", pattern="*.png", ok_fmt=_("Ekran görüntüsü kaydedildi: {path}"))

    def _on_record_clicked(self, _btn: Gtk.Button) -> None:
        if not (serial := self._adb_serial) or self._stop_active(serial, "_recording_serial", _("Ekran kaydı durduruldu."), _("Aktif kayıt bulunamadı.")): return
        if not self._scrcpy.is_available():
            self._open_dep_guide("scrcpy")
            return
        self._choose_run(_("Ekran Videosunu Kaydet"), Gtk.FileChooserAction.SAVE, _("Kaydet"), lambda p: self._scrcpy.start_session(self._build_scrcpy_opts(record_path=p)), default_name=f"paron-kayit-{datetime.now():%Y%m%d-%H%M%S}.mp4", pattern="*.mp4", ok_fmt=_("Kayıt başlatıldı: {target}"), on_done=lambda r: self._activate_session(serial, "_recording_serial") if r[0] else None)

    def _on_webcam_clicked(self, _btn: Gtk.Button) -> None:
        if not (serial := self._adb_serial) or self._stop_active(serial, "_webcam_serial", _("Webcam durduruldu."), _("Aktif webcam oturumu bulunamadı.")): return
        if not self._scrcpy.is_available():
            self._open_dep_guide("scrcpy")
            return
        devs = detect_v4l2_devices()
        if not is_v4l2loopback_loaded() or not devs:
            self._open_dep_guide("v4l2loopback")
            return
        settings = self._profiles.get_effective_profile(self._device.id).settings if self._device else (self._profile or ProfileSettings())
        self._profile = settings; combo_dev = self._video_combo.get_active_id() or ""
        sink = combo_dev if (combo_dev and combo_dev in devs) else (settings.webcam_video_device if settings.webcam_video_device in devs else (devs[0] if devs else ""))
        facing = self._camera_combo.get_active_id() or settings.webcam_camera_facing or "back"
        opts = self._build_scrcpy_opts(camera_mode=True, camera_facing=facing, v4l2_sink=sink, camera_size=settings.webcam_resolution)
        self._run_bg(lambda: self._scrcpy.start_session(opts), lambda r: (self._activate_session(serial, "_webcam_serial") if r[0] else None, self._toast(_("Webcam modu başlatıldı ({sink}).").format(sink=sink) if r[0] else r[1])))

    def _last_wireless_ip(self) -> str:
        for src in (self._detected.identities if self._detected else (), self._device.identities if self._device else ()):
            for ident in src:
                if ident.kind == "adb_serial" and ":" in ident.value: return ident.value.rpartition(":")[0].strip()
        return ""

    def _on_pin_port_clicked(self, _btn: Gtk.Button) -> None:
        if not (serial := self._adb_serial) or ":" not in serial: return
        self._pin_port_btn.set_sensitive(False)
        self._run_bg(lambda: self._pin_and_connect_5555(serial, wait_sec=0.5),
                     lambda res: (self._pin_port_btn.set_sensitive(True), self._toast(_("Kablosuz ADB 5555 portuna sabitlendi") if res[0] else res[1])))

    @staticmethod
    def _pin_and_connect_5555(serial: str, wait_sec: float = 1.0) -> tuple[bool, str]:
        host = serial.rpartition(":")[0]
        if not host: return False, _("Geçersiz kablosuz ADB adresi.")
        ok, msg = adb_enable_tcpip(serial, 5555)
        if not ok: return False, msg
        time.sleep(wait_sec); target = f"{host}:5555"; ok2, msg2 = adb_connect_wireless(target)
        if not ok2: time.sleep(0.8); ok2, msg2 = adb_connect_wireless(target)
        return ok2, msg2

    def _on_wireless_adb_clicked(self, _btn: Gtk.Button) -> None:
        self.open_wireless_adb_dialog()

    def open_wireless_adb_dialog(self) -> None:
        """Kablosuz ADB eşleştirme ve bağlantı diyaloğunu açar veya öne getirir."""
        if self._wireless_dlg is not None: self._wireless_dlg.present(); return
        top = self.get_toplevel()
        dlg = Gtk.Dialog(title=_("Kablosuz ADB Bağla"), transient_for=top if isinstance(top, Gtk.Window) else None, modal=True)
        dlg.set_default_size(470, -1); dlg.set_titlebar(Gtk.HeaderBar(show_close_button=True, title=_("Kablosuz ADB Bağla")))
        box, pair_row, conn_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8); _pad(box, 14, 16)
        guide = _dim(_("Geliştirici Seçenekleri → Kablosuz Hata Ayıklama'yı açın. Eşleme (kod) yalnızca ilk seferde gerekir; daha önce eşlediyseniz sadece güncel Bağlantı IP:Port'u yazıp Bağla'ya basın."), xalign=0.0, wrap=True)
        pair_addr, pair_code = Gtk.Entry(placeholder_text=_("Eşleme IP:Port (192.168.1.35:37123)")), Gtk.Entry(placeholder_text=_("6 Haneli Kod"), max_length=12, width_chars=12)
        pair_btn, conn_addr, conn_btn = Gtk.Button(label=_("Eşle")), Gtk.Entry(placeholder_text=_("Bağlantı IP:Port (192.168.1.35:41235)")), Gtk.Button(label=_("Bağla"))
        pin_chk = Gtk.CheckButton(label=_("Bağlanınca portu 5555'e sabitle (önerilen)"), active=True)
        if last_ip := self._last_wireless_ip(): conn_addr.set_text(f"{last_ip}:")
        status, close_btn = _dim("", xalign=0.0, wrap=True, no_show_all=True), Gtk.Button(label=_("Kapat"), halign=Gtk.Align.END); close_btn.connect("clicked", lambda _b: dlg.destroy())
        for w, exp in ((pair_addr, True), (pair_code, False), (pair_btn, False)): pair_row.pack_start(w, exp, exp, 0)
        conn_row.pack_start(conn_addr, True, True, 0); conn_row.pack_start(conn_btn, False, False, 0)
        for w in (guide, Gtk.Label(label=_("Tek Seferlik Eşleme:"), xalign=0.0), pair_row, Gtk.Label(label=_("Kablosuz Bağlantı:"), xalign=0.0), conn_row, pin_chk, status, close_btn): box.pack_start(w, False, False, 0)
        dlg.get_content_area().add(box)

        def run_pair(_b: Gtk.Button) -> None:
            pair_btn.set_sensitive(False); status.set_text(_("Kablosuz ADB eşleştiriliyor...")); status.show()
            a, c = pair_addr.get_text().strip(), pair_code.get_text().strip()
            self._run_bg(lambda: adb_pair_wireless(a, c), lambda res: (pair_btn.set_sensitive(True), status.set_text(_("Eşleme başarılı. Şimdi alttan bağlanın.") if res[0] else res[1]), status.show()) if self._wireless_dlg is dlg else None)

        def run_conn(_b: Gtk.Button) -> None:
            conn_btn.set_sensitive(False); status.set_text(_("Kablosuz ADB bağlanıyor...")); status.show()
            addr, want_pin = conn_addr.get_text().strip(), pin_chk.get_active()
            def work() -> tuple[bool, str]:
                ok, msg = adb_connect_wireless(addr)
                if not ok: return False, msg
                if want_pin and not addr.endswith(":5555"):
                    ok_pin, msg_pin = self._pin_and_connect_5555(addr, wait_sec=1.0)
                    return True, _("Kablosuz ADB bağlandı ve 5555 portuna sabitlendi") if ok_pin else _("Kablosuz ADB bağlandı ({addr}), ancak 5555 portuna sabitlenemedi: {err}").format(addr=addr, err=msg_pin)
                return True, _("Kablosuz ADB bağlandı: {addr}. Kanal otomatik algılanacak.").format(addr=addr)
            self._run_bg(work, lambda res: (conn_btn.set_sensitive(True), status.set_text(res[1]), status.show(), (self._toast(res[1]), dlg.destroy()) if res[0] else None) if self._wireless_dlg is dlg else None)

        pair_btn.connect("clicked", run_pair); conn_btn.connect("clicked", run_conn)
        dlg.connect("response", lambda d, _r: d.destroy()); dlg.connect("destroy", lambda _d: setattr(self, "_wireless_dlg", None))
        self._wireless_dlg = dlg; dlg.show_all(); dlg.present()
        if last_ip: conn_addr.set_position(-1)

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        if self._session_poll_timer: GLib.source_remove(self._session_poll_timer); self._session_poll_timer = 0
        for attr in ("_file_chooser", "_wireless_dlg"):
            if (w := getattr(self, attr)) is not None: w.destroy(); setattr(self, attr, None)


__all__ = ["ToolsPanel"]
