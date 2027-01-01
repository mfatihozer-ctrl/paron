"""Pardus 25 GTK 3.0 tema-uyumlu görsel cila ve ortak ikonlu düğme yardımcıları."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gtk

_INSTALLED = False

_UI_POLISH_CSS = """
frame.paron-card, frame.paron-card > border, list.paron-card { border-radius: 8px; }
button.paron-icon-btn image { margin-right: 5px; }
.paron-badge-online { border-radius: 10px; padding: 1px 8px; font-size: 0.82em; font-weight: 600; background-color: #1f8a5b; color: #ffffff; border: 1px solid rgba(255, 255, 255, 0.88); }
.paron-badge-offline { border-radius: 10px; padding: 1px 8px; font-size: 0.82em; font-weight: 500; background-color: #555961; color: #ffffff; border: 1px solid rgba(255, 255, 255, 0.72); }
.paron-pill {
    border-radius: 6px;
    padding: 2px 8px;
    background-color: alpha(currentColor, 0.07);
    font-size: 0.92em;
}
progressbar.paron-storage trough, progressbar.paron-storage progress {
    min-height: 7px;
    border-radius: 4px;
}
.paron-dropzone { border: 2px dashed alpha(currentColor, 0.30); border-radius: 8px; background-color: alpha(currentColor, 0.03); padding: 14px 16px; }
list.paron-sidebar-list row { border-radius: 6px; margin: 2px 6px; }
row.paron-setting-row { border-left: 3px solid transparent; }
row.paron-setting-row.paron-row-override { border-left: 3px solid @theme_selected_bg_color; }
.paron-pill-override { border-radius: 10px; padding: 1px 8px; font-size: 0.82em; font-weight: 600; background-color: @theme_selected_bg_color; color: #ffffff; border: 1px solid rgba(255, 255, 255, 0.88); }
.paron-tour-hud {
    background-color: rgba(8, 10, 14, 0.72);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 16px;
    box-shadow: none;
    padding: 16px 24px 16px 24px;
    color: #f2f4f8;
}
.paron-tour-badge,
.paron-tour-badge:backdrop {
    border-radius: 999px;
    padding: 3px 12px;
    font-size: 0.74em;
    font-weight: 700;
    letter-spacing: 0.7px;
    background-color: rgba(255, 255, 255, 0.08);
    color: rgba(220, 226, 235, 0.90);
    border: 1px solid rgba(255, 255, 255, 0.16);
    text-shadow: none;
}
.paron-tour-title,
.paron-tour-title:backdrop {
    font-size: 1.32em;
    font-weight: 700;
    color: #f5f7fa;
    text-shadow: none;
}
.paron-tour-desc,
.paron-tour-desc:backdrop {
    font-size: 0.94em;
    color: rgba(205, 213, 224, 0.84);
    text-shadow: none;
}
.paron-tour-chip,
.paron-tour-chip:backdrop {
    border-radius: 999px;
    padding: 3px 11px;
    font-size: 0.80em;
    font-weight: 600;
    color: rgba(226, 231, 238, 0.88);
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
}
separator.paron-tour-sep {
    background-color: rgba(255, 255, 255, 0.10);
    min-height: 1px;
    border: none;
}
button.paron-tour-primary-btn,
button.paron-tour-primary-btn:backdrop {
    background-image: none;
    background-color: #e6eaf0;
    color: #0b0e13;
    border: 1px solid rgba(255, 255, 255, 0.32);
    border-radius: 8px;
    font-weight: 600;
    padding: 6px 14px;
    box-shadow: none;
    text-shadow: none;
}
button.paron-tour-primary-btn:hover {
    background-color: #ffffff;
    border-color: #ffffff;
}
button.paron-tour-primary-btn:active {
    background-color: #d3d9e2;
}
button.paron-tour-primary-btn label,
button.paron-tour-primary-btn image,
button.paron-tour-primary-btn:backdrop label,
button.paron-tour-primary-btn:backdrop image {
    color: #0b0e13;
    -gtk-icon-shadow: none;
    text-shadow: none;
}
button.paron-tour-ghost-btn,
button.paron-tour-ghost-btn:backdrop {
    background-image: none;
    background-color: rgba(255, 255, 255, 0.07);
    color: rgba(235, 239, 245, 0.92);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    font-weight: 500;
    padding: 6px 12px;
    box-shadow: none;
    text-shadow: none;
}
button.paron-tour-ghost-btn:hover {
    background-color: rgba(255, 255, 255, 0.14);
    border-color: rgba(255, 255, 255, 0.24);
}
button.paron-tour-ghost-btn:active {
    background-color: rgba(255, 255, 255, 0.20);
}
button.paron-tour-ghost-btn label,
button.paron-tour-ghost-btn image,
button.paron-tour-ghost-btn:backdrop label,
button.paron-tour-ghost-btn:backdrop image {
    color: rgba(235, 239, 245, 0.92);
    -gtk-icon-shadow: none;
    text-shadow: none;
}
button.paron-tour-nav-btn {
    border-radius: 999px;
    min-width: 32px;
    min-height: 32px;
    padding: 0;
}
button.paron-tour-dot,
button.paron-tour-dot:backdrop {
    min-width: 10px;
    min-height: 10px;
    padding: 0;
    margin: 0;
    border-radius: 999px;
    border: none;
    background-image: none;
    background-color: rgba(255, 255, 255, 0.22);
    box-shadow: none;
    transition: background-color 160ms ease;
}
button.paron-tour-dot:hover { background-color: rgba(255, 255, 255, 0.44); }
button.paron-tour-dot.active,
button.paron-tour-dot.active:backdrop {
    min-width: 26px;
    background-color: rgba(232, 237, 245, 0.92);
    border: 1px solid rgba(255, 255, 255, 0.30);
}
.paron-tour-counter,
.paron-tour-counter:backdrop { font-size: 0.80em; color: rgba(198, 206, 218, 0.78); font-weight: 600; }
""".strip()


def install_ui_polish() -> None:
    """Sistem temasına uyumlu mikro-cila CSS kurallarını ekrana bir kez yükler."""
    global _INSTALLED
    if _INSTALLED:
        return
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_UI_POLISH_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _INSTALLED = True


def make_icon_button(label: str, icon_name: str, on_clicked: Callable[..., Any]) -> Gtk.Button:
    """Sembolik ikonlu standart GTK 3 düğmesi oluşturur."""
    btn = Gtk.Button(label=label)
    if (atk := btn.get_accessible()) is not None:
        atk.set_name(label)
    btn.get_style_context().add_class("paron-icon-btn")
    btn.set_image(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON))
    btn.set_always_show_image(True)
    btn.connect("clicked", on_clicked)
    return btn


def load_sharp_logo(logo_path: Path | None, size: int = 160, scale_factor: int = 2) -> Gtk.Image:
    """SVG/ikon logosunu HiDPI keskin yüzey olarak yükler; başarısız olursa sembolik ikona düşer."""
    scale = max(2, int(scale_factor or 1))
    if logo_path is not None:
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                str(logo_path), size * scale, size * scale, True
            )
            if pixbuf is not None:
                surface = Gdk.cairo_surface_create_from_pixbuf(pixbuf, scale, None)
                return Gtk.Image.new_from_surface(surface)
        except Exception:
            pass
    icon = Gtk.Image.new_from_icon_name("phone-symbolic", Gtk.IconSize.DIALOG)
    icon.set_pixel_size(min(size, 128))
    return icon


def set_normalized_icon(
    img: Gtk.Image,
    icon_name: str,
    target_h: int = 17,
    max_w: int = 24,
    scale_factor: int = 2,
) -> None:
    """Sembolik ikonu görünür alfa sınırlarına göre kırpıp hedef yüksekliğe normalleştirir."""
    try:
        theme = Gtk.IconTheme.get_default()
        if theme is None:
            img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
            return
        scale = max(2, int(scale_factor or 1))
        info = theme.lookup_icon(icon_name, 64, Gtk.IconLookupFlags.FORCE_SVG) or theme.lookup_icon(icon_name, 64, 0)
        if info is None:
            img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
            return
        pb, _ = info.load_symbolic_for_context(img.get_style_context())
        if pb is None:
            img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
            return
        w, h, nc, rs = pb.get_width(), pb.get_height(), pb.get_n_channels(), pb.get_rowstride()
        if nc == 4:
            px = pb.get_pixels()
            x0, y0, x1, y1 = w, h, -1, -1
            for y in range(h):
                base = y * rs + 3
                for x in range(w):
                    if px[base + x * 4] > 20:
                        if x < x0: x0 = x
                        if x > x1: x1 = x
                        if y < y0: y0 = y
                        if y > y1: y1 = y
            if x1 < x0 or y1 < y0:
                img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
                return
            bw, bh = x1 - x0 + 1, y1 - y0 + 1
        elif w > 0 and h > 0:
            x0, y0, bw, bh = 0, 0, w, h
        else:
            img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
            return
        cropped = pb.new_subpixbuf(x0, y0, bw, bh)
        th, mw = target_h * scale, max_w * scale
        ratio = min(th / bh, mw / bw)
        nw, nh = max(1, round(bw * ratio)), max(1, round(bh * ratio))
        scaled = cropped.scale_simple(nw, nh, GdkPixbuf.InterpType.HYPER)
        if scaled is None:
            img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
            return
        img.set_from_surface(Gdk.cairo_surface_create_from_pixbuf(scaled, scale, None))
    except Exception:
        img.set_from_icon_name(icon_name, Gtk.IconSize.MENU)


def load_device_icon(
    is_online: bool,
    is_tablet: bool = False,
    size: int = 38,
    scale_factor: int = 2,
) -> Gtk.Image:
    """Aktif GTK ikon temasından gerçekçi telefon/tablet ikonunu yükler (çevrimdışıyken gri tonlamalı)."""
    scale = max(2, int(scale_factor or 1))
    names = ("tablet", "phone", "smartphone") if is_tablet else ("phone", "smartphone")
    theme = Gtk.IconTheme.get_default()
    if theme is not None:
        for name in names:
            try:
                pb = theme.load_icon(name, size * scale, Gtk.IconLookupFlags.FORCE_SIZE)
            except Exception:
                pb = None
            if pb is None:
                continue
            if not is_online:
                pb = pb.copy() or pb
                pb.saturate_and_pixelate(pb, 0.0, False)
            surface = Gdk.cairo_surface_create_from_pixbuf(pb, scale, None)
            img = Gtk.Image.new_from_surface(surface)
            if not is_online:
                img.set_opacity(0.68)
            return img
    icon = Gtk.Image.new_from_icon_name("phone-symbolic", Gtk.IconSize.DIALOG)
    icon.set_pixel_size(size)
    if not is_online:
        icon.set_opacity(0.68)
    return icon


__all__ = [
    "install_ui_polish",
    "load_device_icon",
    "load_sharp_logo",
    "make_icon_button",
    "set_normalized_icon",
]
