"""Karşılama ekranı: VSync senkronlu, önbellekli 3D Cairo sahneli 6 slaytlık Paron turu."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

from paron.i18n import _
from paron.ui.theme import make_icon_button
from paron.ui.welcome_scenes import SCENE_H, SCENE_W, BackdropCache, SlideSpec, build_slides, clamp, ease_out, lerp, render_scene_frame

_FALLBACK_MS, _AUTO_MS, _TRANS_SEC, _SLIDE_DX = 33, 7000, 0.42, 72.0


class _TourSceneCanvas(Gtk.DrawingArea):
    """Arka plan önbellekli, VSync senkronlu ve fare paralaks tepkili 3D animasyon sahnesi."""

    def __init__(self, slides: tuple[SlideSpec, ...], logo_path: Path | None) -> None:
        super().__init__()
        self._slides, self._logo, self._bg_cache = slides, self._load_logo(logo_path), BackdropCache()
        self._cur = self._prev = 0; self._trans = 1.0; self._dir = 1; self._phase = 0.0
        self._tx = self._ty = self._ttx = self._tty = 0.0
        self._tick_id = self._fallback_id = self._last_frame_us = 0
        self.set_size_request(420, 320); self.set_hexpand(True); self.set_vexpand(True)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self._on_draw); self.connect("motion-notify-event", self._on_motion); self.connect("leave-notify-event", self._on_leave)
        self.connect("map", self._on_map); self.connect("unmap", self._on_unmap); self.connect("destroy", self._on_destroy)

    def _load_logo(self, logo_path: Path | None) -> cairo.ImageSurface | None:
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(logo_path), 128, 128, True) if logo_path else None
            return Gdk.cairo_surface_create_from_pixbuf(pb, 1, None) if pb is not None else None
        except Exception:
            return None

    def start_animation(self) -> None:
        if self._tick_id or self._fallback_id: return
        self._last_frame_us = 0
        if self.get_frame_clock() is not None: self._tick_id = self.add_tick_callback(self._on_tick)
        else: self._fallback_id = GLib.timeout_add(_FALLBACK_MS, self._on_fallback_tick)

    def stop_animation(self) -> None:
        if self._tick_id: self.remove_tick_callback(self._tick_id); self._tick_id = 0
        if self._fallback_id: GLib.source_remove(self._fallback_id); self._fallback_id = 0
        self._last_frame_us = 0

    def set_slide(self, index: int) -> None:
        if index == self._cur: return
        self._dir = 1 if index > self._cur else -1; self._prev, self._cur, self._trans = self._cur, index, 0.0; self.queue_draw()

    def set_parallax_target(self, tx: float, ty: float) -> None:
        self._ttx, self._tty = clamp(tx, -1.0, 1.0), clamp(ty, -1.0, 1.0)

    def advance_tick(self, dt: float) -> None:
        step = max(0.0, min(dt, 0.05)); self._phase += step; k = 1.0 - math.exp(-7.5 * step)
        self._tx = lerp(self._tx, self._ttx, k); self._ty = lerp(self._ty, self._tty, k)
        if self._trans < 1.0: self._trans = min(1.0, self._trans + step / _TRANS_SEC)
        self.queue_draw()

    def _on_map(self, _w: Gtk.Widget) -> None: self.start_animation()
    def _on_unmap(self, _w: Gtk.Widget) -> None: self.stop_animation()
    def _on_destroy(self, _w: Gtk.Widget) -> None: self.stop_animation()

    def _on_tick(self, _w: Gtk.Widget, frame_clock: Gdk.FrameClock) -> bool:
        now = frame_clock.get_frame_time()
        dt = (now - self._last_frame_us) / 1_000_000.0 if self._last_frame_us else 0.0
        self._last_frame_us = now; self.advance_tick(dt); return GLib.SOURCE_CONTINUE

    def _on_fallback_tick(self) -> bool: self.advance_tick(_FALLBACK_MS / 1000.0); return GLib.SOURCE_CONTINUE

    def _on_motion(self, _w: Gtk.Widget, ev: Gdk.EventMotion) -> bool:
        a = self.get_allocation()
        if a.width > 0 and a.height > 0: self.set_parallax_target(ev.x / a.width * 2 - 1, ev.y / a.height * 2 - 1)
        return False

    def _on_leave(self, _w: Gtk.Widget, ev: Gdk.EventCrossing) -> bool:
        a = self.get_allocation()
        if ev.detail != Gdk.NotifyType.INFERIOR and not (0.0 < ev.x < a.width and 0.0 < ev.y < a.height): self._ttx = self._tty = 0.0
        return False

    def _on_draw(self, _w: Gtk.Widget, cr: cairo.Context) -> bool:
        a = self.get_allocation(); self.render_to_context(cr, max(1, a.width), max(1, a.height)); return False

    def render_to_context(self, cr: cairo.Context, width: int, height: int, index: int | None = None, phase: float | None = None) -> None:
        """Önbellekli arka planı ve sahneyi `push_group` olmadan tek geçişte çizer."""
        w_i, h_i = max(1, int(width)), max(1, int(height)); w, h = float(w_i), float(h_i)
        t = self._phase if phase is None else phase; cur_i = self._cur if index is None else (index % len(self._slides))
        e = 1.0 if index is not None else ease_out(self._trans); ratio = clamp((h - 280.0) / 160.0)
        cy = h * lerp(0.50, 0.36, ratio); scale = min((w * lerp(0.96, 0.90, ratio)) / SCENE_W, (h * lerp(0.96, 0.46, ratio)) / SCENE_H)
        cr.save(); cr.rectangle(0.0, 0.0, w, h); cr.clip()
        cur_bg = self._bg_cache.get(w_i, h_i, cur_i, self._slides[cur_i].accent)
        if e < 1.0:
            prev_bg = self._bg_cache.get(w_i, h_i, self._prev, self._slides[self._prev].accent)
            cr.set_source_surface(prev_bg, 0.0, 0.0); cr.paint(); cr.set_source_surface(cur_bg, 0.0, 0.0); cr.paint_with_alpha(e)
            self._paint_scene(cr, w, cy, scale, self._prev, t, -self._dir * _SLIDE_DX * e, (1.0 - e) ** 1.35)
            self._paint_scene(cr, w, cy, scale, cur_i, t, self._dir * _SLIDE_DX * (1.0 - e), e)
        else:
            cr.set_source_surface(cur_bg, 0.0, 0.0); cr.paint(); self._paint_scene(cr, w, cy, scale, cur_i, t, 0.0, 1.0)
        cr.restore()

    def _paint_scene(self, cr: cairo.Context, w: float, cy: float, scale: float, idx: int, t: float, dx: float, alpha: float) -> None:
        if alpha <= 0.005: return
        cr.save(); cr.translate(w * 0.5 + dx, cy); cr.scale(scale, scale)
        render_scene_frame(cr, self._slides, idx, t, self._tx, self._ty, alpha, self._logo); cr.restore()


class WelcomeTourView(Gtk.Overlay):
    """Tam siyah dış kenarlı 3D stüdyo sahneli ve koyu cam panelli 6 slaytlık karşılama turu."""

    def __init__(self, logo_path: Path | None, *, on_add_device: Callable[[], object] | None = None,
                 on_rescan: Callable[[], object] | None = None, on_open_archive: Callable[[], object] | None = None) -> None:
        super().__init__(hexpand=True, vexpand=True, margin=0)
        self._slides, self._index, self._playing, self._auto_id, self._dots = build_slides(), 0, True, 0, []
        self._stage = _TourSceneCanvas(self._slides, logo_path); self.add(self._stage)
        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=260)
        self._stack.set_vhomogeneous(True); self._stack.set_hhomogeneous(True)
        for slide in self._slides: page = self._build_slide_text(slide); page.show_all(); self._stack.add_named(page, slide.key)
        hud = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10); hud.get_style_context().add_class("paron-tour-hud")
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.get_style_context().add_class("paron-tour-sep")
        for w in (self._stack, self._build_nav_bar(), sep, self._build_actions(on_add_device, on_rescan, on_open_archive)): hud.pack_start(w, False, False, 0)
        hud_wrap = Gtk.EventBox(above_child=False, visible_window=False, halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=26, margin_start=24, margin_end=24)
        hud_wrap.add_events(Gdk.EventMask.POINTER_MOTION_MASK); hud_wrap.connect("motion-notify-event", self._on_hud_motion)
        hud_wrap.add(hud); hud_wrap.show_all(); self.add_overlay(hud_wrap)
        self.connect("map", self._on_map); self.connect("unmap", self._on_unmap); self.connect("destroy", self._on_destroy); self._sync_nav()

    @property
    def current_index(self) -> int: return self._index
    @property
    def slide_count(self) -> int: return len(self._slides)
    @property
    def is_playing(self) -> bool: return self._playing

    def _on_hud_motion(self, w: Gtk.Widget, ev: Gdk.EventMotion) -> bool:
        pos, a = w.translate_coordinates(self._stage, int(ev.x), int(ev.y)), self._stage.get_allocation()
        if pos is not None and a.width > 0 and a.height > 0: self._stage.set_parallax_target(pos[0] / a.width * 2 - 1, pos[1] / a.height * 2 - 1)
        return False

    def _build_slide_text(self, s: SlideSpec) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        badge = Gtk.Label(label=s.badge.upper(), halign=Gtk.Align.CENTER); badge.get_style_context().add_class("paron-tour-badge")
        title = Gtk.Label(label=s.title, justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=48); title.get_style_context().add_class("paron-tour-title")
        desc = Gtk.Label(label=s.desc, justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=74)
        desc.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR); desc.get_style_context().add_class("paron-tour-desc")
        chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.CENTER); chips.set_margin_top(2)
        for text in s.chips:
            lbl = Gtk.Label(label=text, ellipsize=Pango.EllipsizeMode.END); lbl.get_style_context().add_class("paron-tour-chip"); chips.pack_start(lbl, False, False, 0)
        for w in (badge, title, desc, chips): box.pack_start(w, False, False, 0)
        return box

    def _build_nav_bar(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.CENTER)
        self._prev_btn = self._nav_btn("go-previous-symbolic", _("Önceki slayt"), lambda _b: self.prev_slide())
        dots_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7, valign=Gtk.Align.CENTER)
        for idx, slide in enumerate(self._slides):
            dot = Gtk.Button(tooltip_text=slide.title, valign=Gtk.Align.CENTER); dot.get_style_context().add_class("paron-tour-dot")
            dot.connect("clicked", lambda _b, i=idx: self.go_to(i)); self._dots.append(dot); dots_box.pack_start(dot, False, False, 0)
        self._play_btn = self._nav_btn("media-playback-pause-symbolic", _("Otomatik oynatmayı duraklat"), lambda _b: self.toggle_autoplay())
        self._next_btn = self._nav_btn("go-next-symbolic", _("Sonraki slayt"), lambda _b: self.next_slide())
        self._counter = Gtk.Label(); self._counter.get_style_context().add_class("paron-tour-counter")
        for w in (self._prev_btn, dots_box, self._play_btn, self._next_btn, self._counter): bar.pack_start(w, False, False, 0)
        return bar

    def _nav_btn(self, icon: str, tip: str, cb: Callable[[Gtk.Button], object]) -> Gtk.Button:
        btn = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON); btn.set_tooltip_text(tip)
        ctx = btn.get_style_context(); ctx.add_class("paron-tour-ghost-btn"); ctx.add_class("paron-tour-nav-btn"); btn.connect("clicked", cb); return btn

    def _build_actions(self, on_add: Callable[[], object] | None, on_rescan: Callable[[], object] | None, on_archive: Callable[[], object] | None) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, halign=Gtk.Align.CENTER)
        add_btn = make_icon_button(_("Yeni Cihaz Ekle"), "list-add-symbolic", lambda _b: on_add() if on_add else None)
        add_btn.get_style_context().add_class("paron-tour-primary-btn"); row.pack_start(add_btn, False, False, 0)
        for label, icon, cb in ((_("Yeniden Tara"), "view-refresh-symbolic", on_rescan), (_("Arşiv ve Tekilleştirme"), "folder-saved-search-symbolic", on_archive)):
            btn = make_icon_button(label, icon, lambda _b, fn=cb: fn() if fn else None)
            btn.get_style_context().add_class("paron-tour-ghost-btn"); row.pack_start(btn, False, False, 0)
        return row

    def go_to(self, index: int, *, reset_timer: bool = True) -> None:
        self._index = index % len(self._slides); self._stack.set_visible_child_name(self._slides[self._index].key)
        self._stage.set_slide(self._index); self._sync_nav()
        if reset_timer and self._playing and self.get_mapped(): self._restart_auto()

    def next_slide(self) -> None: self.go_to(self._index + 1)
    def prev_slide(self) -> None: self.go_to(self._index - 1)
    def toggle_autoplay(self) -> None: self.set_autoplay(not self._playing)

    def set_autoplay(self, enabled: bool) -> None:
        self._playing = bool(enabled); self._sync_nav()
        self._restart_auto() if self._playing and self.get_mapped() else self._stop_auto()

    def render_slide_to_context(self, cr: cairo.Context, width: int, height: int, index: int | None = None, phase: float = 0.0) -> None:
        """Verilen slaytı belirtilen Cairo bağlamına doğrudan çizer."""
        self._stage.render_to_context(cr, width, height, index=index, phase=phase)

    def _sync_nav(self) -> None:
        for i, dot in enumerate(self._dots):
            ctx = dot.get_style_context(); ctx.add_class("active") if i == self._index else ctx.remove_class("active")
        icon = "media-playback-pause-symbolic" if self._playing else "media-playback-start-symbolic"
        self._play_btn.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        self._play_btn.set_tooltip_text(_("Otomatik oynatmayı duraklat") if self._playing else _("Otomatik oynatmayı başlat"))
        self._counter.set_text(f"{self._index + 1} / {len(self._slides)}")

    def _on_map(self, _w: Gtk.Widget) -> None:
        if self._playing: self._restart_auto()
    def _on_unmap(self, _w: Gtk.Widget) -> None: self._stage.stop_animation(); self._stop_auto()
    def _on_destroy(self, _w: Gtk.Widget) -> None: self._stage.stop_animation(); self._stop_auto()
    def _on_auto_tick(self) -> bool: self.go_to(self._index + 1, reset_timer=False); return GLib.SOURCE_CONTINUE
    def _restart_auto(self) -> None: self._stop_auto(); self._auto_id = GLib.timeout_add(_AUTO_MS, self._on_auto_tick)
    def _stop_auto(self) -> None:
        if self._auto_id: GLib.source_remove(self._auto_id); self._auto_id = 0


__all__ = ["WelcomeTourView"]
