"""Paron entegre 3. sütun gömülü telefon ekran yansıtma paneli (GTK 3.0)."""

from __future__ import annotations

import threading, time
from collections.abc import Callable
from typing import Any

import gi; gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from paron.core.models import DeviceRecord
from paron.core.profiles import ProfileService
from paron.engines import scrcpy_protocol as proto
from paron.engines.embedded_scrcpy import EmbeddedScrcpyClient
from paron.i18n import _
from paron.ui.theme import make_icon_button

_TOUCH_BTN_PRIMARY = proto.AMOTION_EVENT_BUTTON_PRIMARY
_SCROLL_MAP = {Gdk.ScrollDirection.UP: (0.0, 1.0), Gdk.ScrollDirection.DOWN: (0.0, -1.0),
               Gdk.ScrollDirection.LEFT: (1.0, 0.0), Gdk.ScrollDirection.RIGHT: (-1.0, 0.0)}
_KEY_MAP = {
    Gdk.KEY_Return: proto.KEYCODE_ENTER, Gdk.KEY_KP_Enter: proto.KEYCODE_ENTER,
    Gdk.KEY_BackSpace: proto.KEYCODE_DEL, Gdk.KEY_Escape: proto.KEYCODE_BACK,
    **{getattr(Gdk, f"KEY_{d}"): kc for d, kc in proto.DIGIT_KEYCODES.items()},
    **{getattr(Gdk, f"KEY_KP_{d}"): kc for d, kc in proto.DIGIT_KEYCODES.items()},
}
_MOD_MASK = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
_NAV_CSS = Gtk.CssProvider()
_NAV_CSS.load_from_data(b"button { min-width: 22px; min-height: 24px; padding: 2px 5px; }")


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)


def _make_btn(tip: str, cb: Callable[[Gtk.Button], None], *, label: str = "", icon: str = "", compact: bool = False) -> Gtk.Button:
    btn = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON) if icon else Gtk.Button(label=label)
    if compact: btn.get_style_context().add_provider(_NAV_CSS, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    btn.set_tooltip_text(tip); btn.set_focus_on_click(False); btn.connect("clicked", cb); return btn


class MirrorPane(Gtk.Box):
    """Ana pencerenin sağında açılan entegre telefon ekran yansıtma sütunu."""

    def __init__(
        self, profile_service: ProfileService, on_hide: Callable[[], None] | None = None,
        on_detach: Callable[..., None] | None = None, on_stopped: Callable[[], None] | None = None,
        on_toast: Callable[[str], None] | None = None, client: EmbeddedScrcpyClient | None = None,
        on_redock: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_size_request(300, -1)
        self._aspect_ratio: float = 9.0 / 20.0
        self._last_target_w: int = 300
        self._profiles, self._on_hide, self._on_detach, self._on_redock = profile_service, on_hide, on_detach, on_redock
        self._on_stopped, self._on_toast = on_stopped, on_toast
        self._custom_client = client
        self._client: EmbeddedScrcpyClient | None = client if client is not None else EmbeddedScrcpyClient()
        self._device: DeviceRecord | None = None; self._serial = ""
        self._active = self._destroyed = self._pointer_down = self._detached = False
        self._screen_on, self._generation = True, 0
        self._video_widget: Gtk.Widget | None = None; self._stop_threads: list[threading.Thread] = []

        self._build_top_bar()
        self.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        self._build_video_area()
        self.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        self._build_nav_bar()

        for child in self.get_children(): child.show_all()
        self.connect("destroy", self._on_destroy)

    @property
    def is_active(self) -> bool:
        """Gömülü ekran yansıtma oturumunun aktif olup olmadığını döner."""
        return self._active or (self._client is not None and self._client.is_running)

    @property
    def device_name(self) -> str:
        """Yansıtılan cihazın görünen adını döner."""
        return self._device.display_name if self._device is not None else _("Telefon Ekranı")

    def _build_top_bar(self) -> None:
        bar = self.top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.set_margin_top(0); bar.set_margin_bottom(0); bar.set_margin_start(8); bar.set_margin_end(8)
        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, valign=Gtk.Align.CENTER)
        self._title_lbl = Gtk.Label(label=_("Telefon Ekranı"), xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        self._title_lbl.set_markup(f"<b>{GLib.markup_escape_text(_('Telefon Ekranı'))}</b>")
        self._status_lbl = Gtk.Label(label=_("Hazır"), xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        self._status_lbl.get_style_context().add_class("dim-label")
        info_box.pack_start(self._title_lbl, False, False, 0); info_box.pack_start(self._status_lbl, False, False, 0)
        bar.pack_start(info_box, True, True, 0)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
        self._detach_btn = make_icon_button(_("Ayır"), "window-new-symbolic", self._on_detach_clicked)
        self._detach_btn.set_tooltip_text(_("Bağımsız pencereye ayır")); self._detach_btn.set_focus_on_click(False)
        btn_box.pack_start(self._detach_btn, False, False, 0)
        bar.pack_end(btn_box, False, False, 0)
        self.pack_start(bar, False, False, 0)

    def _build_video_area(self) -> None:
        eb = self._event_box = Gtk.EventBox(); eb.set_can_focus(True); eb.set_visible_window(True); eb.set_above_child(True)
        eb.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.VISIBILITY_NOTIFY_MASK)
        for sig, fn in (
            ("button-press-event", self._on_button_press), ("button-release-event", self._on_button_release),
            ("motion-notify-event", self._on_motion), ("scroll-event", self._on_scroll),
            ("key-press-event", self._on_key_press), ("map", self._on_redraw_signal),
            ("visibility-notify-event", self._on_redraw_event), ("size-allocate", self._on_video_allocate),
        ): eb.connect(sig, fn)
        self._placeholder = Gtk.Label(label=_("Ekran yansıtma başlatılıyor…"), wrap=True, justify=Gtk.Justification.CENTER, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self._placeholder.get_style_context().add_class("dim-label"); eb.add(self._placeholder); self.pack_start(eb, True, True, 0)

    def _build_nav_bar(self) -> None:
        nav = self._nav_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, halign=Gtk.Align.CENTER)
        _pad(nav, 6, 4)
        for lbl, tip, code in ((_("◀"), _("Geri"), proto.KEYCODE_BACK), (_("●"), _("Ana Ekran"), proto.KEYCODE_HOME), (_("■"), _("Son Uygulamalar"), proto.KEYCODE_APP_SWITCH)):
            nav.pack_start(_make_btn(tip, lambda _b, kc=code: self._send_keycode(kc), label=lbl, compact=True), False, False, 0)
        self._screen_btn = _make_btn(_("Telefon Ekranını Aç / Kapat"), self._on_screen_toggle_clicked, icon="display-brightness-symbolic", compact=True)
        self._sync_screen_btn()
        nav.pack_start(self._screen_btn, False, False, 0)
        nav.pack_start(_make_btn(_("Sesi Azalt"), lambda _b: self._send_keycode(proto.KEYCODE_VOLUME_DOWN), icon="audio-volume-low-symbolic", compact=True), False, False, 0)
        nav.pack_start(_make_btn(_("Sesi Artır"), lambda _b: self._send_keycode(proto.KEYCODE_VOLUME_UP), icon="audio-volume-high-symbolic", compact=True), False, False, 0)
        self.pack_start(nav, False, False, 0)

    def start_mirror(self, device: DeviceRecord, serial: str) -> None:
        """Seçili cihaz için arka planda gömülü `scrcpy` yansıtmasını başlatır."""
        if not (clean_serial := serial.strip()):
            self._toast(_("Geçerli bir cihaz seri numarası bulunamadı.")); self._notify_stopped(); return
        self.stop_mirror(notify=False)
        self._generation += 1; gen = self._generation
        client = self._client = self._custom_client if self._custom_client is not None else EmbeddedScrcpyClient()
        self._device, self._serial, self._active, self._pointer_down = device, clean_serial, True, False
        profile = self._profiles.get_effective_profile(device.id).settings
        max_size = profile.scrcpy_max_size if profile.scrcpy_max_size > 0 else 1024
        turn_screen_off = bool(profile.scrcpy_turn_screen_off)
        self._screen_on = not turn_screen_off; self._sync_screen_btn()
        self._title_lbl.set_markup(f"<b>{GLib.markup_escape_text(device.display_name)}</b>")
        self._status_lbl.set_text(_("Bağlanıyor..."))
        self._set_video_widget(None, _("Telefon ekranına bağlanılıyor…"))

        def worker() -> None:
            if self._destroyed or gen != self._generation: return
            kw: dict[str, Any] = {
                "max_size": max_size, "turn_screen_off": turn_screen_off, "auto_play": False,
                "on_state_change": lambda st, m, g=gen: GLib.idle_add(self._on_client_state, g, st, m),
                "on_resolution": lambda w, h, g=gen: GLib.idle_add(self._on_client_resolution, g, w, h),
            }
            try: ok, widget, msg = client.start(clean_serial, create_pipeline=False, **kw)
            except TypeError: ok, widget, msg = client.start(clean_serial, **kw)
            if self._destroyed or gen != self._generation: client.stop(); return
            GLib.idle_add(self._on_start_finished, gen, client, ok, widget, msg)

        self._track_thread(worker, f"paron-mirror-{clean_serial}")

    def _track_thread(self, target: Callable[[], Any], name: str) -> None:
        self._stop_threads = [t for t in self._stop_threads if t.is_alive()]
        t = threading.Thread(target=target, name=name, daemon=True); self._stop_threads.append(t); t.start()

    def _stop_client_bg(self, client: EmbeddedScrcpyClient | None) -> None:
        if client is not None: self._track_thread(client.stop, "paron-mirror-stop")

    def wait_for_cleanup(self, timeout: float = 2.0) -> None:
        """Arka planda çalışan scrcpy durdurma thread'lerinin bitmesini bütçe dahilinde bekler."""
        deadline = time.monotonic() + max(0.0, timeout)
        for t in list(self._stop_threads):
            if t.is_alive() and (rem := deadline - time.monotonic()) > 0: t.join(timeout=rem)
        self._stop_threads = [t for t in self._stop_threads if t.is_alive()]

    def stop_mirror(self, notify: bool = True) -> None:
        """Aktif gömülü yansıtmayı sonlandırır ve video alanını temizler."""
        self._generation += 1; self._active = False; self._pointer_down = False
        client, self._client = self._client, None
        self._set_video_widget(None, _("Ekran yansıtma durduruldu."))
        self._status_lbl.set_text(_("Durduruldu")); self._device = None; self._serial = ""
        if notify and not self._destroyed: self._notify_stopped()
        self._stop_client_bg(client)

    def _update_live_status(self) -> None:
        vw, vh = self._client.video_size if self._client is not None else (0, 0)
        self._status_lbl.set_text(_("Canlı {w}x{h}").format(w=vw, h=vh) if vw > 0 and vh > 0 else _("Canlı"))

    def _on_start_finished(self, gen: int, client: EmbeddedScrcpyClient, ok: bool, widget: Any, msg: str) -> bool:
        if self._destroyed or gen != self._generation or self._client is not client:
            if ok: self._stop_client_bg(client)
            return GLib.SOURCE_REMOVE
        if ok and widget is None and getattr(client, "video_widget", None) is None and callable(getattr(client, "create_video_widget", None)):
            ok2, msg2 = client.create_video_widget()
            if not ok2: ok, msg = False, msg2 or _("GStreamer video hattı başlatılamadı.")
        if ok and widget is None: widget = getattr(client, "video_widget", None)
        if ok and isinstance(widget, Gtk.Widget):
            self._set_video_widget(widget, "")
            if client.start_playback():
                self._active = True; self._update_live_status(); self._event_box.grab_focus(); return GLib.SOURCE_REMOVE
            msg = _("GStreamer video hattı başlatılamadı.")
        if ok:
            self._client = None; self._stop_client_bg(client)
            msg = msg or _("GStreamer video widget'ı oluşturulamadı.")
            self._set_video_widget(None, msg)
        self._active = False; self._pointer_down = False
        self._status_lbl.set_text(msg or _("Bağlantı başarısız."))
        self._toast(msg or _("Ekran yansıtma başlatılamadı.")); self._notify_stopped()
        return GLib.SOURCE_REMOVE

    def _on_client_state(self, gen: int, state: str, message: str) -> bool:
        if self._destroyed or gen != self._generation: return GLib.SOURCE_REMOVE
        if state == "connecting": self._status_lbl.set_text(_("Bağlanıyor..."))
        elif state == "running": self._update_live_status()
        elif state == "disconnected":
            self._active = False; self._pointer_down = False
            self._set_video_widget(None, message or _("Bağlantı sonlandı."))
            self._status_lbl.set_text(_("Bağlantı kesildi"))
            if message: self._toast(message)
            self._notify_stopped()
        elif state in ("stopped", "error"): self._active = False; self._pointer_down = False
        return GLib.SOURCE_REMOVE

    def _on_client_resolution(self, gen: int, width: int, height: int) -> bool:
        if not self._destroyed and gen == self._generation and width > 0 and height > 0:
            self._status_lbl.set_text(_("Canlı {w}x{h}").format(w=width, h=height))
            self._aspect_ratio = width / height
            self._sync_pane_width()
        return GLib.SOURCE_REMOVE

    def _on_video_allocate(self, _widget: Gtk.Widget, alloc: Gdk.Rectangle) -> None:
        self._sync_pane_width(alloc.height)

    def _sync_pane_width(self, height: int | None = None) -> int:
        if self._detached or self._destroyed: return self._last_target_w
        h = height if height is not None else self._event_box.get_allocation().height
        if h <= 100: return self._last_target_w
        target_w = max(230, min(520, round(h * self._aspect_ratio)))
        if abs(target_w - self._last_target_w) >= 3:
            self._last_target_w = target_w; GLib.idle_add(self._apply_target_width, target_w)
        return target_w

    def _apply_target_width(self, target_w: int) -> bool:
        if not self._destroyed and not self._detached: self.set_size_request(target_w, -1)
        return GLib.SOURCE_REMOVE

    def _set_video_widget(self, widget: Gtk.Widget | None, placeholder_text: str) -> None:
        for child in self._event_box.get_children(): self._event_box.remove(child)
        self._video_widget = widget
        if widget is not None:
            widget.add_events(Gdk.EventMask.VISIBILITY_NOTIFY_MASK)
            if not getattr(widget, "_paron_redraw_bound", False):
                widget.connect("map", self._on_redraw_signal); widget.connect("visibility-notify-event", self._on_redraw_event)
                widget._paron_redraw_bound = True
            self._event_box.add(widget); widget.show()
        else:
            self._placeholder.set_text(placeholder_text); self._event_box.add(self._placeholder)
        self._event_box.show_all()

    def set_detached_mode(self, detached: bool) -> None:
        """Panelin ana pencereye birleşik veya ayrılmış pencere modunu günceller."""
        self._detached = bool(detached)
        theme = Gtk.IconTheme.get_default()
        redock_icon = "view-restore-symbolic" if (theme is not None and theme.has_icon("view-restore-symbolic")) else "go-previous-symbolic"
        lbl, tip, icon = (_("Birleştir"), _("Paron penceresine geri birleştir"), redock_icon) if self._detached else (_("Ayır"), _("Bağımsız pencereye ayır"), "window-new-symbolic")
        self._detach_btn.set_label(lbl); self._detach_btn.set_tooltip_text(tip)
        self._detach_btn.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        if not self._detached: self._sync_pane_width()

    def _on_detach_clicked(self, _btn: Gtk.Button) -> None:
        cb = self._on_redock if self._detached else self._on_detach
        if cb is not None: cb()

    def _on_screen_toggle_clicked(self, _btn: Gtk.Button) -> None:
        if not self.is_active or self._client is None: return
        self._screen_on = not self._screen_on
        self._client.set_screen_power(self._screen_on); self._sync_screen_btn()

    def _sync_screen_btn(self) -> None:
        icon_name = "display-brightness-symbolic" if self._screen_on else "video-display-symbolic"
        self._screen_btn.set_image(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON))
        state = _("Açık") if self._screen_on else _("Kapalı")
        self._screen_btn.set_tooltip_text(_("Telefon Ekranını Aç / Kapat ({state})").format(state=state))

    def _send_keycode(self, keycode: int) -> None:
        if self.is_active and self._client is not None: self._client.send_keycode(keycode)

    def _send_touch(self, action: int, wx: float, wy: float) -> None:
        if self._client is None: return
        alloc = self._event_box.get_allocation()
        self._client.send_touch(action, wx, wy, alloc.width, alloc.height, _TOUCH_BTN_PRIMARY)

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        self._event_box.grab_focus()
        if not self.is_active or self._client is None: return False
        if event.button == 3: self._client.send_keycode(proto.KEYCODE_BACK); return True
        if event.button == 2: self._client.send_keycode(proto.KEYCODE_HOME); return True
        if event.button == 1:
            self._pointer_down = True; self._send_touch(proto.AMOTION_EVENT_ACTION_DOWN, event.x, event.y); return True
        return False

    def _on_button_release(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 1 and self._pointer_down:
            self._pointer_down = False
            if self.is_active: self._send_touch(proto.AMOTION_EVENT_ACTION_UP, event.x, event.y)
            return True
        return False

    def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        if self._pointer_down and self.is_active:
            self._send_touch(proto.AMOTION_EVENT_ACTION_MOVE, event.x, event.y); return True
        return False

    def _on_scroll(self, _widget: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if not self.is_active or self._client is None: return False
        if event.direction in _SCROLL_MAP:
            hx, vy = _SCROLL_MAP[event.direction]
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            ok_d, dx, dy = event.get_scroll_deltas()
            if not ok_d: return False
            hx, vy = max(-1.0, min(1.0, float(-dx))), max(-1.0, min(1.0, float(-dy)))
        else:
            return False
        alloc = self._event_box.get_allocation()
        self._client.send_scroll(event.x, event.y, alloc.width, alloc.height, hx, vy)
        return True

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if not self.is_active or self._client is None or (event.state & _MOD_MASK):
            return False
        if (kc := _KEY_MAP.get(event.keyval)) is not None:
            self._client.send_keycode(kc); return True
        if (cp := Gdk.keyval_to_unicode(event.keyval)) >= 32 and (ch := chr(cp)).isprintable():
            self._client.send_text(ch); return True
        return False

    def _on_redraw_signal(self, _widget: Gtk.Widget) -> None:
        self._event_box.queue_draw()
        if self._video_widget is not None: self._video_widget.queue_draw()

    def _on_redraw_event(self, widget: Gtk.Widget, _event: Any) -> bool:
        self._on_redraw_signal(widget); return False

    def _notify_stopped(self) -> None:
        if self._on_stopped is not None and not self._destroyed: self._on_stopped()

    def _toast(self, message: str) -> None:
        if self._on_toast is not None and not self._destroyed: self._on_toast(message)

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True; self._generation += 1; self._active = False
        client, self._client = self._client, None
        self._stop_client_bg(client)

__all__ = ["MirrorPane"]
