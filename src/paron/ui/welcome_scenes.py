"""Karşılama turu için önbellekli stüdyo arka planı, 3D projeksiyon ve 6 donanım sahnesi."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cairo

from paron.i18n import _

SCENE_W, SCENE_H = 680.0, 240.0
_RGB = tuple[float, float, float]
_PT = tuple[float, float]

# Ortak titanyum / gümüş / grafit endüstriyel paleti
_TI_BRIGHT: _RGB = (0.83, 0.86, 0.90)
_TI_MID: _RGB = (0.44, 0.47, 0.52)
_TI_DARK: _RGB = (0.14, 0.16, 0.19)
_TI_SIDE: _RGB = (0.24, 0.27, 0.31)
_OLED_BLK: _RGB = (0.024, 0.027, 0.035)
_STUDIO_SPOT: _RGB = (0.055, 0.071, 0.094)  # #0e1218


@dataclass(frozen=True)
class SlideSpec:
    key: str; badge: str; title: str; desc: str; chips: tuple[str, str, str]; accent: _RGB


def build_slides() -> tuple[SlideSpec, ...]:
    """Düşük doygunluklu tek vurgulu 6 profesyonel slayt tanımını döndürür."""
    return (
        SlideSpec("overview", _("Genel Bakış"), _("Paron — Telefonunuz ve Pardus, Tek Çatıda"),
                  _("USB ve Wi-Fi üzerinden Android cihazlarınızı doğal Pardus deneyimiyle yönetin; yedekleme, ekran yansıtma ve canlı köprü tek yerde."),
                  (_("Pardus 25 Native GTK 3"), _("Çoklu Cihaz Profilleri"), _("Tek Seferlik Eşleştirme")), (0.62, 0.71, 0.82)),
        SlideSpec("backup", _("Akıllı Yedekleme"), _("Akıllı & Doğrulamalı Yedekleme"),
                  _("Yeni çekilen fotoğraf ve dosyaları otomatik algılayıp düzenli klasörlere yedekler; SHA-256 doğrulaması olmadan telefonunuzdan tek dosya silmez."),
                  (_("Artımlı Akıllı Yedek"), _("%100 SHA-256 Güvenli Boşaltma"), _("Otomatik Bağlanınca Yedekle")), (0.24, 0.56, 0.47)),
        SlideSpec("dedup", _("Tekilleştirme & Arşiv"), _("Tekilleştirme ve Çevrimdışı Arşiv"),
                  _("Birebir kopyaları Hardlink ile diskte tek yer kaplayacak şekilde saklar; WhatsApp veya seri çekim benzerlerini dHash görsel benzerlik motoruyla yakalar."),
                  (_("Hardlink ile Yer Kazan"), _("dHash Görsel Benzerlik"), _("Çevrimdışı Arşiv Gezgini")), (0.44, 0.61, 0.76)),
        SlideSpec("bridge", _("Canlı Wi-Fi Köprüsü"), _("Canlı Wi-Fi Köprüsü, SMS ve Pano"),
                  _("Telefonunuzu elinize almadan bildirimleri görün, SMS yanıtlayın, dosya sürükleyip bırakın ve bilgisayar–telefon panosunu anında paylaşın."),
                  (_("KDE Connect Köprüsü"), _("Anlık Pano & Bildirim"), _("PC'den SMS & Dosya Paylaşımı")), (0.69, 0.63, 0.53)),
        SlideSpec("mirror", _("Ekran & Sanal Kamera"), _("Gömülü Ekran Yansıtma ve Sanal Webcam"),
                  _("Telefon ekranınızı Paron içinde canlı kontrol edin veya yüksek kaliteli arka/ön telefon kameranızı toplantılarda sanal webcam olarak kullanın."),
                  (_("Gömülü Canlı Ekran"), _("Fare & Klavye Kontrolü"), _("Sanal Webcam (v4l2)")), (0.42, 0.55, 0.74)),
        SlideSpec("howto", _("Hızlı Başlangıç"), _("3 Adımda Hemen Başlayın"),
                  _("1) USB veya Wi-Fi ile bağlayıp tek seferde eşleştirin, 2) İsterseniz cihaza özel profil kuralları belirleyin, 3) Yedekleme ve canlı köprünün keyfini çıkarın."),
                  (_("1. Cihazı Eşleştir"), _("2. Profilini Özelleştir"), _("3. Tek Tıkla Yönet")), (0.68, 0.72, 0.78)),
    )


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float: return lo if v < lo else hi if v > hi else v
def lerp(a: float, b: float, t: float) -> float: return a + (b - a) * t
def mix(a: _RGB, b: _RGB, t: float) -> _RGB: return (lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t))
def ease_out(t: float) -> float: return 1.0 - (1.0 - clamp(t)) ** 3
def _bez(p0: _PT, p1: _PT, p2: _PT, t: float) -> _PT: u = 1.0 - t; return (u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0], u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1])


def _rot(x: float, y: float, z: float, rx: float, ry: float, rz: float = 0.0) -> tuple[float, float, float]:
    if rz: cz, sz = math.cos(rz), math.sin(rz); x, y = x * cz - y * sz, x * sz + y * cz
    cy, sy = math.cos(ry), math.sin(ry); x, z = x * cy + z * sy, -x * sy + z * cy
    cx, sx = math.cos(rx), math.sin(rx); return x, y * cx - z * sx, y * sx + z * cx


def _proj_raw(x: float, y: float, z: float, tx: float, ty: float, fov: float = 720.0) -> _PT:
    px, py, pz = _rot(x, y, z, ty * 0.11, tx * 0.17); k = fov / max(160.0, fov + pz); return px * k, py * k


class _Plane3D:
    """Yerel cihaz koordinatlarını tek trig hesabıyla 2D ekran düzlemine yansıtır."""
    __slots__ = ("_o", "_u", "_v", "_n", "_fov")

    def __init__(self, cx: float, cy: float, cz: float, rx: float, ry: float, tx: float, ty: float, rz: float = 0.0, fov: float = 720.0) -> None:
        crx, cry = ty * 0.11, tx * 0.17; self._fov = fov
        self._o = _rot(cx, cy, cz, crx, cry)
        self._u = _rot(*_rot(1.0, 0.0, 0.0, rx, ry, rz), crx, cry)
        self._v = _rot(*_rot(0.0, 1.0, 0.0, rx, ry, rz), crx, cry)
        self._n = _rot(*_rot(0.0, 0.0, 1.0, rx, ry, rz), crx, cry)

    def pt(self, lx: float, ly: float, lz: float = 0.0) -> _PT:
        ox, oy, oz = self._o; ux, uy, uz = self._u; vx, vy, vz = self._v; nx, ny, nz = self._n
        px, py, pz = ox + lx * ux + ly * vx + lz * nx, oy + lx * uy + ly * vy + lz * ny, oz + lx * uz + ly * vz + lz * nz
        k = self._fov / max(160.0, self._fov + pz); return px * k, py * k

    def rect(self, x0: float, y0: float, x1: float, y1: float, lz: float = 0.0) -> list[_PT]:
        return [self.pt(x0, y0, lz), self.pt(x1, y0, lz), self.pt(x1, y1, lz), self.pt(x0, y1, lz)]


def _rpoly(cr: cairo.Context, pts: list[_PT], rad: float = 5.0) -> None:
    n = len(pts); cr.new_path()
    for i in range(n):
        p0, p1, p2 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
        v1x, v1y, v2x, v2y = p0[0] - p1[0], p0[1] - p1[1], p2[0] - p1[0], p2[1] - p1[1]
        l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y); r = min(rad, l1 * 0.42, l2 * 0.42)
        if r < 0.4 or l1 < 0.1 or l2 < 0.1: cr.line_to(*p1) if i else cr.move_to(*p1); continue
        ax, ay, bx, by = p1[0] + v1x * r / l1, p1[1] + v1y * r / l1, p1[0] + v2x * r / l2, p1[1] + v2y * r / l2
        cr.line_to(ax, ay) if i else cr.move_to(ax, ay); cr.curve_to(p1[0], p1[1], p1[0], p1[1], bx, by)
    cr.close_path()


def _bounds(pts: list[_PT]) -> tuple[float, float, float, float]:
    x0 = x1 = pts[0][0]; y0 = y1 = pts[0][1]
    for x, y in pts[1:]:
        if x < x0: x0 = x
        elif x > x1: x1 = x
        if y < y0: y0 = y
        elif y > y1: y1 = y
    return x0, y0, x1, y1


class _Ctx:
    """`push_group` kullanmadan alfa kontrollü hızlı Cairo çizim sarmalayıcısı."""
    __slots__ = ("cr", "tx", "ty", "a")

    def __init__(self, cr: cairo.Context, tx: float, ty: float, alpha: float = 1.0) -> None:
        self.cr, self.tx, self.ty, self.a = cr, tx, ty, clamp(alpha)

    def plane(self, cx: float, cy: float, cz: float, rx: float, ry: float, rz: float = 0.0) -> _Plane3D:
        return _Plane3D(cx, cy, cz, rx, ry, self.tx, self.ty, rz)

    def glow(self, x: float, y: float, r: float, col: _RGB, alpha: float) -> None:
        rr, a = max(1.0, r), clamp(alpha * self.a); g = cairo.RadialGradient(x, y, 0.0, x, y, rr)
        g.add_color_stop_rgba(0.0, *col, a); g.add_color_stop_rgba(0.5, *col, a * 0.28); g.add_color_stop_rgba(1.0, *col, 0.0)
        self.cr.set_source(g); self.cr.arc(x, y, rr, 0.0, math.tau); self.cr.fill()

    def circ(self, x: float, y: float, r: float, col: _RGB, alpha: float = 1.0, lw: float = 0.0) -> None:
        self.cr.new_sub_path(); self.cr.arc(x, y, r, 0.0, math.tau); self.cr.set_source_rgba(*col, alpha * self.a)
        if lw > 0.0: self.cr.set_line_width(lw); self.cr.stroke()
        else: self.cr.fill()

    def shadow(self, x: float, y: float, rx: float, ry: float, alpha: float = 0.54) -> None:
        cr = self.cr; cr.save(); cr.translate(x, y); cr.scale(1.0, ry / max(1.0, rx))
        cr.arc(0.0, 0.0, rx, 0.0, math.tau); cr.set_source_rgba(0.0, 0.0, 0.0, alpha * self.a); cr.fill(); cr.restore()

    def text(self, txt: str, x: float, y: float, size: float, col: _RGB, alpha: float = 1.0, bold: bool = False) -> None:
        cr = self.cr; cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(size); ext = cr.text_extents(txt); cr.set_source_rgba(*col, alpha * self.a)
        cr.move_to(x - ext.width * 0.5 - ext.x_bearing, y - ext.height * 0.5 - ext.y_bearing); cr.show_text(txt)

    def quad(self, pts: list[_PT], top: _RGB, bot: _RGB, fill_a: float = 1.0, rad: float = 4.0, rim: _RGB | None = None, rim_a: float = 0.45, lw: float = 0.9) -> None:
        cr = self.cr; _rpoly(cr, pts, rad); x0, y0, x1, y1 = _bounds(pts)
        g = cairo.LinearGradient(x0, y0, x1, y1); g.add_color_stop_rgba(0.0, *top, fill_a * self.a); g.add_color_stop_rgba(1.0, *bot, fill_a * self.a)
        cr.set_source(g)
        if rim is not None: cr.fill_preserve(); cr.set_source_rgba(*rim, rim_a * self.a); cr.set_line_width(lw); cr.stroke()
        else: cr.fill()

    def glare(self, pts: list[_PT], rad: float = 4.0, strength: float = 0.085) -> None:
        cr = self.cr; x0, y0, x1, y1 = _bounds(pts); cr.save(); _rpoly(cr, pts, rad); cr.clip()
        g = cairo.LinearGradient(x0, y0, x1, y0 + (y1 - y0) * 0.55)
        g.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, strength * self.a)
        g.add_color_stop_rgba(0.38, 1.0, 1.0, 1.0, strength * 0.24 * self.a)
        g.add_color_stop_rgba(0.56, 1.0, 1.0, 1.0, 0.0)
        cr.set_source(g); cr.rectangle(x0, y0, x1 - x0, y1 - y0); cr.fill(); cr.restore()

    def seg(self, p0: _PT, p1: _PT, col: _RGB, alpha: float = 0.8, lw: float = 1.0) -> None:
        self.cr.new_path(); self.cr.move_to(*p0); self.cr.line_to(*p1)
        self.cr.set_source_rgba(*col, alpha * self.a); self.cr.set_line_width(lw); self.cr.stroke()

    def conduit(self, p0: _PT, p1: _PT, p2: _PT, col: _RGB, t: float, pulses: int = 1, lw: float = 1.0, alpha: float = 0.26) -> None:
        self.cr.new_path(); self.cr.move_to(*p0); self.cr.curve_to(*p1, *p1, *p2)
        self.cr.set_source_rgba(*col, alpha * self.a); self.cr.set_line_width(lw); self.cr.stroke()
        for i in range(pulses):
            u = (t * 0.26 + i / max(1, pulses)) % 1.0
            self.circ(*_bez(p0, p1, p2, u), 2.0, _TI_BRIGHT, 0.90 * math.sin(u * math.pi))


class BackdropCache:
    """`(width, height, slide_index)` anahtarıyla en fazla 2 statik arka plan yüzeyini önbellekler."""

    def __init__(self) -> None:
        self._dim: tuple[int, int] = (0, 0); self._items: dict[int, cairo.ImageSurface] = {}; self._order: list[int] = []

    def get(self, width: int, height: int, slide_idx: int, accent: _RGB) -> cairo.ImageSurface:
        w, h = max(1, int(width)), max(1, int(height))
        if (w, h) != self._dim: self._dim = (w, h); self._items.clear(); self._order.clear()
        if slide_idx in self._items: return self._items[slide_idx]
        surf = render_backdrop_surface(w, h, accent)
        if len(self._order) >= 2: self._items.pop(self._order.pop(0), None)
        self._items[slide_idx] = surf; self._order.append(slide_idx); return surf


def render_backdrop_surface(width: int, height: int, accent: _RGB) -> cairo.ImageSurface:
    """Tam siyah (#000000) dış kenarlı, düşük doygunluklu stüdyo spotu ve silik mimari ızgara."""
    w, h = float(width), float(height); surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height); cr = cairo.Context(surf)
    cr.set_source_rgb(0.0, 0.0, 0.0); cr.paint()
    cy = h * lerp(0.50, 0.36, clamp((h - 280.0) / 160.0)); spot_cy = cy + h * 0.04
    rx, ry = min(w * 0.46, h * 0.72), min(spot_cy, h - spot_cy, h * 0.48)
    center = mix(_STUDIO_SPOT, accent, 0.10)
    cr.save(); cr.translate(w * 0.5, spot_cy); cr.scale(1.0, ry / max(1.0, rx))
    sg = cairo.RadialGradient(0.0, 0.0, 0.0, 0.0, 0.0, rx)
    sg.add_color_stop_rgba(0.0, *center, 1.0); sg.add_color_stop_rgba(0.52, center[0] * 0.36, center[1] * 0.36, center[2] * 0.36, 0.90); sg.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
    cr.set_source(sg); cr.arc(0.0, 0.0, rx, 0.0, math.tau); cr.fill(); cr.restore()
    hy, floor_h = cy + h * 0.21, max(1.0, h - (cy + h * 0.21)); fr = min(w * 0.40, 340.0)
    cr.save(); cr.translate(w * 0.5, hy); cr.scale(1.0, 0.12)
    fg = cairo.RadialGradient(0.0, 0.0, 0.0, 0.0, 0.0, fr)
    fg.add_color_stop_rgba(0.0, *mix(_TI_MID, accent, 0.25), 0.12); fg.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
    cr.set_source(fg); cr.arc(0.0, 0.0, fr, 0.0, math.tau); cr.fill(); cr.restore()
    hl = cairo.LinearGradient(w * 0.12, hy, w * 0.88, hy)
    hl.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.0); hl.add_color_stop_rgba(0.5, *_TI_BRIGHT, 0.10); hl.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
    cr.set_source(hl); cr.set_line_width(0.8); cr.move_to(w * 0.12, hy); cr.line_to(w * 0.88, hy); cr.stroke()
    vg = cairo.LinearGradient(0.0, hy, 0.0, h)
    vg.add_color_stop_rgba(0.0, *_TI_BRIGHT, 0.0); vg.add_color_stop_rgba(0.28, *_TI_BRIGHT, 0.048); vg.add_color_stop_rgba(0.88, *_TI_BRIGHT, 0.0)
    cr.set_source(vg); cr.set_line_width(0.65)
    for i in range(-7, 8): cr.move_to(w * 0.5, hy); cr.line_to(w * 0.5 + i * (w * 1.5 / 14.0), h)
    cr.stroke()
    for j in range(1, 7):
        p = j / 7.0; yy = hy + floor_h * (p ** 2.05)
        cr.set_source_rgba(*_TI_BRIGHT, 0.045 * math.sin(p * math.pi)); cr.move_to(0.0, yy); cr.line_to(w, yy); cr.stroke()
    fx, fy = w * 0.14, h * 0.10
    for pts in ((0, 0, fx, 0), (w, 0, w - fx, 0), (0, 0, 0, fy), (0, h, 0, h - fy * 1.25)):
        g = cairo.LinearGradient(*pts); g.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 1.0); g.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
        cr.set_source(g); cr.paint()
    return surf


def _draw_phone(d: _Ctx, cx: float, cy: float, cz: float, w: float, h: float, ry: float, accent: _RGB, mode: str = "home") -> _Plane3D:
    """Titanyum çerçeveli, yan düğmeli, OLED camlı ve minimal arayüzlü gerçekçi telefon."""
    hw, hh, side = w * 0.5, h * 0.5, 4.4; p = d.plane(cx, cy, cz, -0.04, ry); cr = d.cr
    d.shadow(*p.pt(0.0, hh + 12.0, 0.0), w * 0.56, 6.8, 0.50)
    xs = -hw if ry >= 0 else hw
    d.quad([p.pt(xs, -hh, 0.0), p.pt(xs, -hh, side), p.pt(xs, hh, side), p.pt(xs, hh, 0.0)], _TI_SIDE, _TI_DARK, 0.98, 2.0, _TI_BRIGHT, 0.30, 0.6)
    bx = hw + 0.55 if ry < 0 else -hw - 0.55
    for y0, y1 in ((-22.0, -10.0), (-4.0, 6.0)): d.seg(p.pt(bx, y0, 1.6), p.pt(bx, y1, 1.6), _TI_BRIGHT, 0.62, 1.6)
    d.quad(p.rect(-hw, -hh, hw, hh, 0.0), _TI_MID, _TI_DARK, 1.0, 9.0, _TI_BRIGHT, 0.54, 0.95)
    scr = p.rect(-hw + 3.2, -hh + 3.6, hw - 3.2, hh - 3.6, -0.5)
    d.quad(scr, (0.04, 0.05, 0.07), _OLED_BLK, 1.0, 6.2, (0.0, 0.0, 0.0), 0.7, 0.5)
    d.circ(*p.pt(0.0, -hh + 8.0, -0.6), 1.5, (0.01, 0.01, 0.02), 1.0); d.circ(*p.pt(0.4, -hh + 7.8, -0.6), 0.5, accent, 0.55)
    d.seg(p.pt(-hw + 9.0, -hh + 8.0, -0.6), p.pt(-hw + 16.0, -hh + 8.0, -0.6), _TI_BRIGHT, 0.50, 0.9)
    d.seg(p.pt(hw - 15.0, -hh + 8.0, -0.6), p.pt(hw - 9.0, -hh + 8.0, -0.6), _TI_BRIGHT, 0.50, 1.1)
    if mode == "home":
        d.quad(p.rect(-hw + 5.5, -hh + 20.0, hw - 5.5, hh - 20.0, -0.55), mix(_TI_DARK, accent, 0.22), _OLED_BLK, 0.65, 3.0)
        d.text("09:41", *p.pt(0.0, -hh + 27.0, -0.6), 9.5, _TI_BRIGHT, 0.90)
        d.seg(p.pt(-10.0, -hh + 34.0, -0.6), p.pt(10.0, -hh + 34.0, -0.6), _TI_BRIGHT, 0.28, 0.8)
        for i in range(4): d.circ(*p.pt(-hw + 11.5 + i * ((w - 23.0) / 3.0), hh - 14.0, -0.6), 2.4, mix(_TI_MID, accent, 0.30 if i == 0 else 0.05), 0.72)
    elif mode == "backup":
        c0 = p.pt(0.0, -14.0, -0.6); d.circ(*c0, 10.5, _TI_MID, 0.28, 1.4)
        cr.new_path(); cr.arc(*c0, 10.5, -math.pi * 0.5, math.pi * 0.75); cr.set_source_rgba(*accent, 0.90 * d.a); cr.set_line_width(1.6); cr.stroke()
        for r in range(2):
            for c in range(2):
                x0, y0 = -hw + 8.5 + c * ((w - 20.0) * 0.52), 3.0 + r * 16.0
                d.quad(p.rect(x0, y0, x0 + (w - 23.0) * 0.46, y0 + 13.0, -0.6), mix(_TI_DARK, accent, 0.14 if r + c == 0 else 0.04), (0.04, 0.05, 0.06), 0.92, 1.8, _TI_BRIGHT, 0.15, 0.4)
        d.seg(p.pt(-hw + 9.0, hh - 13.0, -0.6), p.pt(hw - 16.0, hh - 13.0, -0.6), accent, 0.82, 1.4)
    elif mode == "bridge":
        for k, ny in enumerate((-22.0, -4.0, 14.0)):
            d.quad(p.rect(-hw + 6.5, ny, hw - 6.5, ny + 13.0, -0.6), (0.12, 0.14, 0.17), (0.06, 0.07, 0.09), 0.92, 2.5, _TI_BRIGHT, 0.20, 0.5)
            d.circ(*p.pt(-hw + 11.5, ny + 6.5, -0.65), 1.8, accent if k == 0 else _TI_MID, 0.88)
            d.seg(p.pt(-hw + 16.0, ny + 5.2, -0.65), p.pt(hw - 12.0 - k * 4.0, ny + 5.2, -0.65), _TI_BRIGHT, 0.55, 0.9)
            d.seg(p.pt(-hw + 16.0, ny + 8.6, -0.65), p.pt(hw - 19.0, ny + 8.6, -0.65), _TI_MID, 0.48, 0.8)
    d.seg(p.pt(-11.0, hh - 7.5, -0.6), p.pt(11.0, hh - 7.5, -0.6), _TI_BRIGHT, 0.48, 1.2)
    d.glare(scr, 6.2, 0.095); return p


def _draw_monitor(d: _Ctx, cx: float, cy: float, cz: float, w: float, h: float, ry: float, accent: _RGB, mode: str = "desktop") -> _Plane3D:
    """İnce çerçeveli profesyonel monitör, metalik çene ve paralel alüminyum L-stant ayağı."""
    hw, hh = w * 0.5, h * 0.5; p = d.plane(cx, cy, cz, 0.03, ry)
    bw, y_back, y_front, zb, zf = 28.0, hh + 16.0, hh + 25.0, 22.0, -11.0
    d.shadow(*p.pt(0.0, y_front + 2.5, 4.0), w * 0.44, 6.2, 0.58)
    # Alüminyum L-stant ayağı (ekranla aynı yaw düzleminde tam paralel)
    base = [p.pt(-bw, y_back, zb), p.pt(bw, y_back, zb), p.pt(bw, y_front, zf), p.pt(-bw, y_front, zf)]
    lip = [p.pt(-bw, y_front, zf), p.pt(bw, y_front, zf), p.pt(bw, y_front + 2.6, zf), p.pt(-bw, y_front + 2.6, zf)]
    d.quad(base, _TI_MID, (0.20, 0.22, 0.26), 1.0, 2.0, _TI_BRIGHT, 0.36, 0.7)
    d.quad(lip, _TI_BRIGHT, _TI_DARK, 1.0, 0.8, _TI_BRIGHT, 0.30, 0.4)
    d.quad([p.pt(-8.5, hh - 1.0, 5.0), p.pt(8.5, hh - 1.0, 5.0), p.pt(8.5, y_back + 4.5, 14.0), p.pt(-8.5, y_back + 4.5, 14.0)], _TI_BRIGHT, _TI_DARK, 0.98, 1.0, _TI_BRIGHT, 0.28, 0.5)
    d.quad(p.rect(-hw, -hh, hw, hh, 0.0), _TI_MID, _TI_DARK, 1.0, 4.5, _TI_BRIGHT, 0.48, 0.85)
    d.quad(p.rect(-hw + 1.0, hh - 9.0, hw - 1.0, hh, -0.3), (0.20, 0.22, 0.26), (0.10, 0.11, 0.13), 1.0, 2.0, _TI_BRIGHT, 0.22, 0.5)
    d.circ(*p.pt(hw - 10.0, hh - 4.5, -0.5), 1.0, accent, 0.78)
    scr = p.rect(-hw + 3.2, -hh + 3.2, hw - 3.2, hh - 10.2, -0.5)
    d.quad(scr, (0.048, 0.056, 0.072), _OLED_BLK, 1.0, 2.2, (0.0, 0.0, 0.0), 0.8, 0.5)
    d.quad(p.rect(-hw + 3.5, -hh + 3.5, hw - 3.5, -hh + 9.0, -0.6), (0.10, 0.11, 0.14), (0.06, 0.07, 0.09), 0.96, 0.8)
    d.seg(p.pt(-8.0, -hh + 6.3, -0.7), p.pt(8.0, -hh + 6.3, -0.7), _TI_BRIGHT, 0.45, 1.0)
    if mode == "desktop":
        d.quad(p.rect(-hw + 8.0, -hh + 13.0, -hw + 42.0, hh - 14.5, -0.6), (0.08, 0.095, 0.12), (0.05, 0.06, 0.08), 0.94, 2.0, _TI_BRIGHT, 0.14, 0.5)
        for i in range(3):
            yy = -hh + 21.0 + i * 13.0
            d.circ(*p.pt(-hw + 14.0, yy, -0.7), 1.6, accent if i == 0 else _TI_MID, 0.82)
            d.seg(p.pt(-hw + 19.0, yy, -0.7), p.pt(-hw + 36.0 - i * 4.0, yy, -0.7), _TI_BRIGHT, 0.48 if i == 0 else 0.25, 1.1)
        d.quad(p.rect(-hw + 47.0, -hh + 13.0, hw - 8.5, hh - 14.5, -0.6), (0.075, 0.088, 0.11), (0.04, 0.048, 0.062), 0.94, 2.2, _TI_BRIGHT, 0.16, 0.5)
        d.seg(p.pt(-hw + 55.0, -hh + 23.0, -0.7), p.pt(-hw + 86.0, -hh + 23.0, -0.7), _TI_BRIGHT, 0.55, 1.6)
        d.seg(p.pt(-hw + 55.0, -hh + 33.0, -0.7), p.pt(hw - 20.0, -hh + 33.0, -0.7), accent, 0.65, 2.2)
        for c in range(3):
            x0 = -hw + 55.0 + c * 28.0
            d.quad(p.rect(x0, -hh + 42.0, x0 + 22.0, hh - 20.5, -0.7), (0.11, 0.12, 0.15), (0.06, 0.07, 0.09), 0.9, 1.8, _TI_BRIGHT, 0.12, 0.4)
    elif mode == "mirror":
        d.quad(p.rect(-24.0, -hh + 14.0, 24.0, hh - 14.0, -0.65), (0.16, 0.18, 0.21), (0.08, 0.09, 0.11), 0.98, 4.5, _TI_BRIGHT, 0.36, 0.7)
        d.quad(p.rect(-21.0, -hh + 17.0, 21.0, hh - 17.0, -0.7), mix(_TI_DARK, accent, 0.18), _OLED_BLK, 0.98, 3.0)
        for r in range(3):
            for c in range(3):
                ix, iy = -12.0 + c * 12.0, -10.0 + r * 14.0
                d.quad(p.rect(ix - 3.8, iy - 3.8, ix + 3.8, iy + 3.8, -0.75), _TI_MID if (r + c) % 2 else mix(_TI_MID, accent, 0.35), _TI_DARK, 0.78, 1.5)
        for k in range(3): d.circ(*p.pt(hw - 15.0, -14.0 + k * 11.0, -0.65), 1.8, _TI_BRIGHT, 0.38)
    d.glare(scr, 2.2, 0.07); return p


def _draw_nas_drive(d: _Ctx, cx: float, cy: float, cz: float, w: float, h: float, depth: float, ry: float, accent: _RGB) -> _PT:
    hw, hh, hd = w * 0.5, h * 0.5, depth * 0.5; p = d.plane(cx, cy, cz, 0.16, ry)
    d.shadow(*p.pt(0.0, hh + 16.0, 0.0), w * 0.65, 8.8, 0.58)
    d.quad([p.pt(-hw, -hh, -hd), p.pt(hw, -hh, -hd), p.pt(hw, -hh, hd), p.pt(-hw, -hh, hd)], _TI_MID, (0.20, 0.22, 0.26), 1.0, 3.0, _TI_BRIGHT, 0.42, 0.7)
    d.quad([p.pt(-hw, -hh, hd), p.pt(-hw, -hh, -hd), p.pt(-hw, hh, -hd), p.pt(-hw, hh, hd)], (0.12, 0.13, 0.16), (0.06, 0.07, 0.09), 1.0, 2.5, _TI_BRIGHT, 0.18, 0.6)
    d.quad(p.rect(-hw, -hh, hw, hh, -hd), (0.20, 0.22, 0.26), (0.08, 0.09, 0.11), 1.0, 4.0, _TI_BRIGHT, 0.44, 0.85)
    for k in range(3):
        yy = -hh + 14.0 + k * 16.0
        d.seg(p.pt(-hw + 10.0, yy, -hd - 0.3), p.pt(hw - 10.0, yy, -hd - 0.3), (0.03, 0.035, 0.04), 0.85, 1.8)
        d.seg(p.pt(-hw + 10.0, yy + 1.0, -hd - 0.3), p.pt(hw - 10.0, yy + 1.0, -hd - 0.3), _TI_BRIGHT, 0.16, 0.6)
    led = p.pt(hw - 12.0, hh - 9.0, -hd - 0.4); d.glow(*led, 12.0, accent, 0.62); d.circ(*led, 1.8, (0.78, 0.96, 0.88), 0.96)
    return p.pt(0.0, -hh, -hd)


def _draw_photo_frame(d: _Ctx, cx: float, cy: float, cz: float, w: float, h: float, ry: float, rz: float, accent: _RGB, highlight: float = 0.0) -> _Plane3D:
    """Ölçüye oranlı ince gümüş çerçeveli ve sade manzara siluetli fotoğraf kartı."""
    hw, hh = w * 0.5, h * 0.5; p = d.plane(cx, cy, cz, 0.04, ry, rz)
    pad = max(1.6, min(3.4, w * 0.06)); bot = max(3.2, min(10.0, h * 0.13))
    d.quad(p.rect(-hw, -hh, hw, hh, 0.0), (0.86, 0.88, 0.91), (0.58, 0.62, 0.67), 0.96, max(1.8, pad), mix(_TI_BRIGHT, accent, highlight), 0.62, 0.75)
    ix0, iy0, ix1, iy1 = -hw + pad, -hh + pad, hw - pad, hh - bot; ih = iy1 - iy0
    pic = p.rect(ix0, iy0, ix1, iy1, -0.4); d.quad(pic, mix((0.12, 0.14, 0.18), accent, 0.24), (0.04, 0.05, 0.07), 1.0, 1.0)
    d.circ(*p.pt(ix0 + (ix1 - ix0) * 0.24, iy0 + ih * 0.26, -0.5), max(1.3, min(3.2, w * 0.05)), _TI_BRIGHT, 0.52)
    cr = d.cr; cr.new_path()
    for fx, fy in ((0.0, 1.0), (0.30, 0.52), (0.56, 0.74), (0.78, 0.44), (1.0, 1.0)):
        cr.line_to(*p.pt(ix0 + (ix1 - ix0) * fx, iy0 + ih * fy, -0.5))
    cr.close_path(); cr.set_source_rgba(0.055, 0.07, 0.095, 0.92 * d.a); cr.fill(); d.glare(pic, 1.0, 0.07); return p


def _scene_overview(d: _Ctx, s: SlideSpec, t: float, logo: cairo.ImageSurface | None) -> None:
    bob = math.sin(t * 1.2) * 3.0
    _draw_monitor(d, -148.0, -2.0 + bob * 0.6, 14.0, 152.0, 96.0, 0.30, s.accent, "desktop")
    _draw_phone(d, 156.0, 6.0 - bob * 0.6, 10.0, 56.0, 104.0, -0.34, s.accent, "home")
    d.conduit((-72.0, -2.0), (-44.0, -24.0), (-29.0, -2.0), s.accent, t)
    d.conduit((128.0, 4.0), (80.0, 26.0), (29.0, -2.0), s.accent, t + 0.5)
    d.glow(0.0, -2.0, 54.0, s.accent, 0.24)
    d.circ(0.0, -2.0, 29.0, _TI_DARK, 0.96); d.circ(0.0, -2.0, 29.0, _TI_BRIGHT, 0.55, 1.1); d.circ(0.0, -2.0, 25.5, s.accent, 0.26, 0.7)
    if logo is not None:
        cr = d.cr; cr.save(); cr.arc(0.0, -2.0, 23.0, 0.0, math.tau); cr.clip()
        lw, lh = logo.get_width(), logo.get_height(); sc = 46.0 / max(1, lw, lh)
        cr.translate(0.0, -2.0); cr.scale(sc, sc); cr.set_source_surface(logo, -lw * 0.5, -lh * 0.5); cr.paint_with_alpha(d.a); cr.restore()
    else:
        d.text("P", 0.0, -2.0, 22.0, _TI_BRIGHT, 0.94, True)


def _scene_backup(d: _Ctx, s: SlideSpec, t: float, _logo: cairo.ImageSurface | None) -> None:
    bob = math.sin(t * 1.15) * 2.4
    _draw_phone(d, -160.0, 4.0 + bob, 14.0, 58.0, 108.0, 0.34, s.accent, "backup")
    top_nas = _draw_nas_drive(d, 134.0, 18.0, 16.0, 104.0, 56.0, 74.0, -0.38, s.accent)
    d.conduit((-126.0, -6.0), (-8.0, -82.0), (90.0, -18.0), s.accent, t, 2)
    for i in range(3):
        u = (t * 0.22 + i / 3.0) % 1.0; arc_fade = math.sin(u * math.pi)
        px, py = _bez((-126.0, -6.0), (-8.0, -82.0), (90.0, -18.0), u); sc = 0.58 + 0.42 * arc_fade
        if sc > 0.62: _draw_photo_frame(d, px, py, 10.0, 30.0 * sc, 25.0 * sc, (u - 0.5) * 0.42, (u - 0.5) * 0.14, s.accent, 0.3)
    sx, sy = top_nas[0] + 18.0, top_nas[1] - 46.0 - bob * 0.3; cr = d.cr; cr.save(); cr.translate(sx, sy)
    cr.move_to(0.0, -16.0); cr.line_to(13.0, -10.0); cr.curve_to(13.0, 4.0, 7.0, 12.0, 0.0, 17.0)
    cr.curve_to(-7.0, 12.0, -13.0, 4.0, -13.0, -10.0); cr.close_path()
    cr.set_source_rgba(*mix(_TI_DARK, s.accent, 0.38), 0.96 * d.a); cr.fill_preserve()
    cr.set_source_rgba(*mix(_TI_BRIGHT, s.accent, 0.42), 0.85 * d.a); cr.set_line_width(1.1); cr.stroke()
    cr.move_to(-5.2, 0.4); cr.line_to(-1.2, 4.6); cr.line_to(6.2, -4.4)
    cr.set_source_rgba(*_TI_BRIGHT, 0.96 * d.a); cr.set_line_width(1.8); cr.set_line_cap(cairo.LINE_CAP_ROUND); cr.stroke(); cr.restore()
    d.text("SHA-256", sx, sy + 26.0, 8.2, _TI_BRIGHT, 0.86, True)


def _scene_dedup(d: _Ctx, s: SlideSpec, t: float, _logo: cairo.ImageSurface | None) -> None:
    bob = math.sin(t * 1.1) * 2.4
    for i in range(4): _draw_photo_frame(d, -146.0 + i * 21.0, 10.0 - i * 6.0 + bob * 0.4, 24.0 - i * 8.0, 62.0, 78.0, 0.28, -0.09 + i * 0.06, s.accent, 0.1 * i)
    scan_x = -168.0 + (0.5 + 0.5 * math.sin(t * 1.35)) * 116.0; cr = d.cr
    g = cairo.LinearGradient(scan_x - 22.0, 0.0, scan_x, 0.0)
    g.add_color_stop_rgba(0.0, *s.accent, 0.0); g.add_color_stop_rgba(1.0, *s.accent, 0.26 * d.a)
    cr.set_source(g); cr.rectangle(scan_x - 22.0, -52.0, 22.0, 104.0); cr.fill()
    sl = cairo.LinearGradient(scan_x, -56.0, scan_x, 56.0)
    sl.add_color_stop_rgba(0.0, *_TI_BRIGHT, 0.0); sl.add_color_stop_rgba(0.18, *_TI_BRIGHT, 0.86 * d.a); sl.add_color_stop_rgba(0.82, *_TI_BRIGHT, 0.86 * d.a); sl.add_color_stop_rgba(1.0, *_TI_BRIGHT, 0.0)
    cr.set_source(sl); cr.set_line_width(1.2); cr.move_to(scan_x, -56.0); cr.line_to(scan_x, 56.0); cr.stroke()
    for y_off in (-22.0, 0.0, 22.0): d.conduit((-44.0, y_off), (34.0, y_off * 0.25), (90.0, -2.0), s.accent, t + y_off * 0.01, 1, 0.9)
    d.glow(142.0, -4.0, 62.0, s.accent, 0.22)
    hp = _draw_photo_frame(d, 142.0, -4.0 - bob * 0.5, -10.0, 82.0, 100.0, -0.22, 0.0, s.accent, 0.55)
    bx, by = hp.pt(0.0, 43.0, -1.0)
    d.quad([(bx - 21.0, by - 8.5), (bx + 21.0, by - 8.5), (bx + 21.0, by + 8.5), (bx - 21.0, by + 8.5)], (0.14, 0.17, 0.21), (0.06, 0.08, 0.10), 0.96, 8.0, mix(_TI_BRIGHT, s.accent, 0.4), 0.72, 0.85)
    d.text("1×", bx, by, 9.5, _TI_BRIGHT, 0.96, True)


def _scene_bridge(d: _Ctx, s: SlideSpec, t: float, _logo: cairo.ImageSurface | None) -> None:
    bob = math.sin(t * 1.15) * 2.4; ph = _draw_phone(d, -148.0, 4.0 + bob, 14.0, 58.0, 108.0, 0.34, s.accent, "bridge")
    ox, oy = ph.pt(30.0, -6.0, -0.5); cr = d.cr
    for k in range(3):
        u = (t * 0.32 + k / 3.0) % 1.0
        cr.save(); cr.translate(ox, oy); cr.scale(1.0, 0.72); cr.new_path(); cr.arc(0.0, 0.0, 18.0 + u * 108.0, -0.60, 0.60)
        cr.set_source_rgba(*mix(_TI_BRIGHT, s.accent, 0.35), (1.0 - u) * 0.56 * d.a); cr.set_line_width(1.1); cr.stroke(); cr.restore()
    for cx, cy, cz, cw, ch, lbl, kind in (
        (92.0, -46.0 + math.sin(t * 1.3) * 2.0, -10.0, 152.0, 36.0, _("Bildirim"), "notif"),
        (116.0, 2.0 + math.sin(t * 1.2 + 1.0) * 2.2, -18.0, 156.0, 38.0, "SMS", "sms"),
        (86.0, 50.0 + math.sin(t * 1.25 + 2.0) * 2.0, -6.0, 148.0, 34.0, _("Pano"), "clip"),
    ):
        p = d.plane(cx, cy, cz, 0.03, -0.20)
        d.quad(p.rect(-cw * 0.5, -ch * 0.5, cw * 0.5, ch * 0.5), (0.11, 0.125, 0.15), (0.045, 0.052, 0.065), 0.90, 6.0, _TI_BRIGHT, 0.24, 0.8)
        d.circ(*p.pt(-cw * 0.5 + 15.0, 0.0, -0.4), 5.0, s.accent if kind == "sms" else _TI_MID, 0.85)
        if kind == "sms":
            for j in range(3): d.circ(*p.pt(-cw * 0.5 + 31.0 + j * 9.0, 0.0, -0.4), 1.9, _TI_BRIGHT, 0.32 + 0.62 * (0.5 + 0.5 * math.sin(t * 4.0 - j * 0.9)))
        else:
            d.seg(p.pt(-cw * 0.5 + 28.0, -3.5, -0.4), p.pt(4.0, -3.5, -0.4), _TI_BRIGHT, 0.62, 1.3)
            d.seg(p.pt(-cw * 0.5 + 28.0, 3.8, -0.4), p.pt(-8.0, 3.8, -0.4), _TI_MID, 0.55, 1.1)
        d.text(lbl, *p.pt(cw * 0.5 - 29.0, 0.0, -0.4), 8.6, _TI_BRIGHT, 0.88, True)


def _scene_mirror(d: _Ctx, s: SlideSpec, t: float, _logo: cairo.ImageSurface | None) -> None:
    bob = math.sin(t * 1.1) * 2.2
    mp = _draw_monitor(d, -70.0, 0.0 + bob * 0.5, 10.0, 198.0, 122.0, 0.20, s.accent, "mirror")
    targets = ((-12.0, -10.0), (12.0, 4.0), (0.0, 18.0)); seg = (t * 0.52) % 3.0; idx, frac = int(seg), seg - int(seg)
    rx, ry = mp.pt(targets[idx][0], targets[idx][1], -0.8); d.circ(rx, ry, 3.5 + frac * 15.0, s.accent, (1.0 - frac) * 0.72, 1.2)
    cr = d.cr; cr.save(); cr.translate(rx, ry); cr.move_to(0.0, 0.0); cr.line_to(0.0, 10.5); cr.line_to(3.4, 7.8); cr.line_to(7.8, 7.6); cr.close_path()
    cr.set_source_rgba(*_TI_BRIGHT, 0.94 * d.a); cr.fill(); cr.restore()
    lx, ly = _proj_raw(144.0, -4.0 - bob * 0.3, -8.0, d.tx, d.ty); d.shadow(lx, ly + 52.0, 38.0, 6.0, 0.52)
    cr.save(); cr.translate(lx, ly); d.circ(0.0, 0.0, 46.0, (0.08, 0.09, 0.11), 1.0); d.circ(0.0, 0.0, 46.0, _TI_BRIGHT, 0.36, 1.0)
    cr.set_source_rgba(*_TI_BRIGHT, 0.20 * d.a); cr.set_line_width(1.0)
    for k in range(36):
        ang = k * math.tau / 36.0; cr.move_to(math.cos(ang) * 39.5, math.sin(ang) * 39.5); cr.line_to(math.cos(ang) * 43.2, math.sin(ang) * 43.2)
    cr.stroke()
    for rad, col, lw in ((37.0, _TI_SIDE, 2.8), (31.0, (0.035, 0.04, 0.05), 8.5), (24.0, _TI_BRIGHT, 0.8), (19.0, (0.06, 0.075, 0.095), 4.5)):
        d.circ(0.0, 0.0, rad, col, 0.98, lw)
    cr.set_source_rgba(*_TI_MID, 0.40 * d.a); cr.set_line_width(0.8)
    for k in range(7):
        a0 = k * math.tau / 7.0 + t * 0.08
        cr.move_to(math.cos(a0) * 16.5, math.sin(a0) * 16.5); cr.line_to(math.cos(a0 + 0.58) * 11.2, math.sin(a0 + 0.58) * 11.2)
    cr.stroke()
    lg = cairo.RadialGradient(-5.0, -6.0, 1.0, 0.0, 0.0, 16.8)
    lg.add_color_stop_rgba(0.0, *mix(_TI_BRIGHT, s.accent, 0.45), 0.72 * d.a); lg.add_color_stop_rgba(0.45, 0.08, 0.18, 0.16, 0.92 * d.a)
    lg.add_color_stop_rgba(0.80, 0.03, 0.05, 0.09, 0.98 * d.a); lg.add_color_stop_rgba(1.0, 0.01, 0.015, 0.025, 1.0 * d.a)
    cr.set_source(lg); cr.arc(0.0, 0.0, 16.8, 0.0, math.tau); cr.fill()
    cr.new_path(); cr.arc(0.0, 0.0, 11.5, -2.5, -1.65); cr.set_source_rgba(0.92, 0.96, 1.0, 0.42 * d.a); cr.set_line_width(1.5); cr.stroke()
    d.circ(32.0, -32.0, 2.5, (0.28, 0.62, 0.48), 0.65 + 0.30 * math.sin(t * 2.5))
    d.text("v4l2", 0.0, 68.0, 8.8, _TI_BRIGHT, 0.76, True); cr.restore()


def _scene_howto(d: _Ctx, s: SlideSpec, t: float, _logo: cairo.ImageSurface | None) -> None:
    pulse = (t * 0.28) % 1.0; d.conduit((-152.0, -14.0), (0.0, -56.0), (152.0, -14.0), s.accent, t, 2, 1.1, 0.32)
    for i, (sx, sy, sz, num, label, ry) in enumerate(((-152.0, 14.0, 14.0, "01", _("Eşleştir"), 0.24), (0.0, 0.0, 0.0, "02", _("Profil"), 0.14), (152.0, -14.0, -12.0, "03", _("Yönet"), -0.22))):
        bob = math.sin(t * 1.15 + i * 0.9) * 2.0; active = math.exp(-((pulse - i * 0.42) ** 2) * 16.0)
        p = d.plane(sx, sy + bob, sz, 0.05, ry); d.shadow(*p.pt(0.0, 44.0, 0.0), 46.0, 6.2, 0.50)
        side_x = -46.0 if ry >= 0 else 46.0
        d.quad([p.pt(side_x, -38.0, 0.0), p.pt(side_x, -38.0, 5.0), p.pt(side_x, 38.0, 5.0), p.pt(side_x, 38.0, 0.0)], _TI_SIDE, _TI_DARK, 0.96, 1.5)
        card = p.rect(-46.0, -38.0, 46.0, 38.0, 0.0)
        d.quad(card, (0.12 + 0.04 * active, 0.135 + 0.04 * active, 0.16 + 0.04 * active), (0.048, 0.054, 0.066), 0.95, 7.0, mix(_TI_BRIGHT, s.accent, 0.4 * active), 0.34 + 0.42 * active, 0.9)
        if active > 0.35: d.glow(*p.pt(0.0, -6.0, -0.4), 34.0, s.accent, 0.20 * active)
        d.text(num, *p.pt(0.0, -8.0, -0.5), 22.0, _TI_BRIGHT, 0.86 + 0.14 * active, True)
        d.text(label, *p.pt(0.0, 17.0, -0.5), 9.6, _TI_BRIGHT, 0.72 + 0.22 * active)
        d.seg(p.pt(-22.0, 29.0, -0.5), p.pt(22.0, 29.0, -0.5), mix(_TI_MID, s.accent, active), 0.42 + 0.50 * active, 1.3); d.glare(card, 7.0, 0.065)


_SCENE_FUNCS = (_scene_overview, _scene_backup, _scene_dedup, _scene_bridge, _scene_mirror, _scene_howto)


def render_scene_frame(cr: cairo.Context, slides: tuple[SlideSpec, ...], idx: int, phase: float, tx: float, ty: float, alpha: float, logo: cairo.ImageSurface | None) -> None:
    """Seçili sahneyi doğrudan aktif Cairo bağlamına çizer (`push_group` kullanmaz)."""
    _SCENE_FUNCS[idx](_Ctx(cr, tx, ty, alpha), slides[idx], phase, logo)


__all__ = ["BackdropCache", "SCENE_H", "SCENE_W", "SlideSpec", "build_slides", "clamp", "ease_out", "lerp", "render_backdrop_surface", "render_scene_frame"]
