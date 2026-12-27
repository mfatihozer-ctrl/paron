"""5 adımlı cihaz kurulum sihirbazı için rehber kartları, adım çubuğu ve kapsayıcı yardımcıları."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from paron.core.models import DetectedDevice
from paron.engines.kdeconnect_extra import FDROID_KDECONNECT_URL
from paron.i18n import _

FDROID_HOME_URL = "https://f-droid.org"
WIZARD_STEPS: tuple[tuple[str, str, str], ...] = (
    ("step1", "1", _("Hazırlık")), ("step2", "2", _("Cihaz Bul")),
    ("step3", "3", _("Wi-Fi Köprü")), ("step4", "4", _("ADB")), ("step5", "5", _("Özet")),
)
STEP_TITLES: dict[str, str] = {
    "step1": _("Adım 1/5 — Hazırlık: Ne Yapacağız ve Neden?"),
    "step2": _("Adım 2/5 — Cihazı Bul, Seç ve Adlandır"),
    "step3": _("Adım 3/5 — Wi-Fi Köprüsü Eşleştirme & Doğrulama"),
    "step4": _("Adım 4/5 — Ekran Yansıtma, Webcam & Hızlı Aktarım (ADB)"),
    "step5": _("Adım 5/5 — Kurulum Özeti & Tamamla"),
}


def _box(orient: Gtk.Orientation, spacing: int, margin: tuple[int, int] | None, **kw: Any) -> Gtk.Box:
    if margin is not None:
        v, h = margin
        kw.setdefault("margin_top", v); kw.setdefault("margin_bottom", v)
        kw.setdefault("margin_start", h); kw.setdefault("margin_end", h)
    return Gtk.Box(orientation=orient, spacing=spacing, **kw)


def vbox(spacing: int = 8, margin: tuple[int, int] | None = None, **kw: Any) -> Gtk.Box:
    return _box(Gtk.Orientation.VERTICAL, spacing, margin, **kw)


def hbox(spacing: int = 8, margin: tuple[int, int] | None = None, **kw: Any) -> Gtk.Box:
    return _box(Gtk.Orientation.HORIZONTAL, spacing, margin, **kw)


def dim_label(text: str = "", **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl


def set_bold(lbl: Gtk.Label, text: str, suffix: str = "") -> None:
    lbl.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>{suffix}")


def set_msg(lbl: Gtk.Label, text: str) -> None:
    lbl.set_text(text); lbl.show()


def markup_label(markup: str, *, dim: bool = False, **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(xalign=0.0, wrap=True, **kw); lbl.set_markup(markup); lbl.set_track_visited_links(False)
    if dim: lbl.get_style_context().add_class("dim-label")
    return lbl


def pack_box(box: Gtk.Box, *widgets: Gtk.Widget) -> Gtk.Box:
    for w in widgets: box.pack_start(w, False, False, 0)
    return box


def wrap_scroll(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    """Küçük ekranlarda kırpılmayı önlemek için dikey kaydırılabilir sarmalayıcı oluşturur."""
    sc = Gtk.ScrolledWindow(); sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    sc.set_shadow_type(Gtk.ShadowType.NONE); sc.add(child); return sc


def make_card(title: str, rows: Sequence[Gtk.Widget]) -> Gtk.Frame:
    """Paron standart kart çerçevesi (`paron-card`) oluşturur."""
    frame = Gtk.Frame(); frame.get_style_context().add_class("paron-card")
    inner = vbox(6, margin=(10, 12)); title_lbl = Gtk.Label(xalign=0.0, wrap=True); set_bold(title_lbl, title)
    inner.pack_start(title_lbl, False, False, 0); pack_box(inner, *rows); frame.add(inner); return frame


def format_channels(device: DetectedDevice) -> str:
    parts = [", ".join(_("Wi-Fi") if ch == "wifi" else ch.upper() for ch in sorted(device.channels)) or _("USB")]
    if "adb" in device.channels and not device.adb_authorized: parts.append(_("ADB Yetkisi Bekleniyor"))
    elif "wifi" in device.channels and not device.adb_authorized: parts.append(_("KDE Connect"))
    if device.battery_level is not None: parts.append(f"%{device.battery_level}")
    return " • ".join(parts)


def find_identity(device: DetectedDevice | None, kind: str) -> str:
    return "" if device is None else next((i.value.strip() for i in device.identities if i.kind == kind and i.value.strip()), "")


def device_title(device: DetectedDevice) -> str:
    return device.suggested_name or f"{device.manufacturer} {device.model}".strip() or _("Android Cihaz")


def device_key(device: DetectedDevice | None) -> frozenset[tuple[str, str]]:
    return frozenset() if device is None else frozenset((i.kind, i.value.strip()) for i in device.identities)


def sep_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _data: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.show(); row.set_header(sep)


class StepIndicator(Gtk.Box):
    """Üst kısımda 5 adımlı görsel ilerleme çubuğu."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, margin_top=10, margin_bottom=8, margin_start=16, margin_end=16)
        self._items: dict[str, tuple[Gtk.Label, str, str]] = {}
        for idx, (key, num, title) in enumerate(WIZARD_STEPS):
            if idx > 0: self.pack_start(dim_label("→"), False, False, 0)
            lbl = Gtk.Label(); self._items[key] = (lbl, num, title); self.pack_start(lbl, False, False, 0)

    def set_active_step(self, active_key: str) -> None:
        active_idx = next((i for i, (k, _n, _t) in enumerate(WIZARD_STEPS) if k == active_key), 0)
        for idx, (key, _n, _t) in enumerate(WIZARD_STEPS):
            lbl, num, title = self._items[key]; ctx = lbl.get_style_context()
            for cls in ("paron-badge-online", "paron-pill", "dim-label"): ctx.remove_class(cls)
            esc = GLib.markup_escape_text(title)
            if idx < active_idx:
                lbl.set_markup(f"<span foreground='#1f8a5b'><b>✓ {esc}</b></span>"); ctx.add_class("paron-pill")
            elif idx == active_idx:
                lbl.set_markup(f"<b>{num}. {esc}</b>"); ctx.add_class("paron-badge-online")
            else:
                lbl.set_text(f"{num}. {title}"); ctx.add_class("dim-label")


def build_step1_guides() -> tuple[Gtk.Frame, Gtk.Frame, Gtk.Frame, Gtk.CheckButton]:
    """Adım 1/5 hazırlık kartlarını, hazır durum bandını ve onay kutusunu döner."""
    fdroid_home, fdroid_app = GLib.markup_escape_text(FDROID_HOME_URL), GLib.markup_escape_text(FDROID_KDECONNECT_URL)
    wifi_card = make_card(_("Kablosuz Bağlantı (F-Droid KDE Connect)"), (
        markup_label(_("<b>Neden gerekli?</b> Bildirimler, SMS, pano paylaşımı, kablosuz dosya gönderimi ve Wi-Fi yedekleme için.")),
        markup_label(_("<b>Neden Google Play yerine F-Droid?</b> Google Play politikaları dosya sistemi (SFTP) ve SMS/rehber erişimini kısıtlar. Açık kaynaklı resmi F-Droid sürümünde bu kısıtlamalar yoktur.")),
        markup_label(_("<b>Nasıl kurulur?</b>\n1. Telefonunuzda <a href=\"{home}\">f-droid.org</a> adresini açın.\n2. F-Droid uygulamasını indirip kurun.\n3. F-Droid içinden <a href=\"{app}\">KDE Connect</a> uygulamasını kurun.\n4. Bilgisayarla aynı Wi-Fi ağına bağlanıp <i>Dosya Sistemi Erişimi</i> ve <i>Bildirim</i> izinlerini açın.").format(home=fdroid_home, app=fdroid_app)),
    ))
    usb_card = make_card(_("USB Kablo (İsteğe Bağlı / Hızlı Yol)"), (
        markup_label(_("<b>Neden faydalı?</b> Büyük fotoğraf yedeklerinde en yüksek hız ve ekran yansıtma/webcam için en kararlı bağlantı.")),
        markup_label(_("<b>Nasıl?</b> USB ile takıp telefon bildiriminden <i>\"Dosya Aktarımı\"</i> seçin.")),
    ))
    ready_lbl = markup_label(f"<span foreground='#1f8a5b'><b>{GLib.markup_escape_text(_('✓ Bir cihaz şimdiden algılandı, doğrudan devam edebilirsiniz.'))}</b></span>")
    ready_card = Gtk.Frame(no_show_all=True); ready_card.get_style_context().add_class("paron-card")
    ready_box = hbox(8, margin=(8, 12)); ready_box.pack_start(ready_lbl, True, True, 0); ready_box.show_all(); ready_card.add(ready_box)
    prep_check = Gtk.CheckButton(label=_("Hazırlığı tamamladım (F-Droid KDE Connect kurdum veya USB bağladım)"), no_show_all=True)
    prep_check.get_child().set_line_wrap(True)
    return wifi_card, usb_card, ready_card, prep_check


def build_step3_guide_card() -> Gtk.Frame:
    """Adım 3/5 Wi-Fi köprüsü açıklama kartını oluşturur."""
    fdroid_app = GLib.markup_escape_text(FDROID_KDECONNECT_URL)
    return make_card(_("Wi-Fi Köprüsü Eşleştirme Rehberi"), (
        markup_label(_("<b>Neden gerekli?</b> Şifreli karşılıklı onay; aynı ağdaki yabancı cihazların verilerinize erişmesini önler.")),
        markup_label(_("<b>Nasıl?</b> Aşağıdan \"Eşleştirme İsteği Gönder\"e basın → telefonda \"Kabul Et\"e dokunun → Paron otomatik doğrular.")),
        markup_label(_("İpucu: Dosya aktarımı için <a href=\"{url}\">F-Droid KDE Connect</a> içinde <i>Dosya sistemi erişimi</i> izninin açık olduğundan emin olun.").format(url=fdroid_app), dim=True),
    ))


def build_step4_guide_card() -> Gtk.Frame:
    """Adım 4/5 ADB geliştirici seçenekleri rehber kartını oluşturur."""
    return make_card(_("ADB Neden Gerekli ve Nasıl Açılır?"), (
        markup_label(_("<b>Neden gerekli? (İsteğe Bağlı)</b> Gömülü ekran yansıtma, sanal webcam, APK/SMS yedekleme ve en hızlı yedekleme için.")),
        markup_label(_("<b>Geliştirici Seçenekleri Nasıl Açılır?</b>\n1. Telefonda <i>Ayarlar → Telefon Hakkında</i> menüsüne girin.\n2. <i>Derleme Numarası</i>'na 7 kez dokunun.\n3. <i>Geliştirici Seçenekleri</i>'ni açın.\n4. <i>USB Hata Ayıklama</i> veya <i>Kablosuz Hata Ayıklama</i>'yı etkinleştirin.")),
    ))


def build_guest_empty_state(on_rescan: Callable[[], None]) -> Gtk.Box:
    """Adım 2/5 boş misafir listesi durumunu oluşturur."""
    empty = vbox(10, margin=(16, 0), valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    icon = Gtk.Image.new_from_icon_name("phone-symbolic", Gtk.IconSize.DIALOG); icon.set_pixel_size(42)
    title = Gtk.Label(); set_bold(title, _("Yeni Cihaz Algılanmadı"))
    desc = dim_label(_("USB'de 'Dosya Aktarımı / USB Hata Ayıklama'yı veya Wi-Fi'de F-Droid KDE Connect'i açıp tarayın."), wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=46)
    btn = Gtk.Button(label=_("Yeniden Tara"), halign=Gtk.Align.CENTER); btn.connect("clicked", lambda _b: on_rescan())
    pack_box(empty, icon, title, desc, btn); empty.show_all(); return empty


def build_step5_summary_card() -> tuple[Gtk.Frame, Gtk.Label, Gtk.Label, Gtk.Label, Gtk.Label, Gtk.Label]:
    """Adım 5/5 kurulum özet kartı ve alt bileşenlerini oluşturur."""
    target_lbl, wifi_lbl, adb_lbl = Gtk.Label(xalign=0.0, wrap=True), Gtk.Label(xalign=0.0, wrap=True), Gtk.Label(xalign=0.0, wrap=True)
    card = make_card(_("Seçim ve Bağlantı Özeti"), (target_lbl, wifi_lbl, adb_lbl))
    note = dim_label(_("Tamamla'ya bastığınızda cihazınız sol listede açılır."), xalign=0.0, wrap=True)
    err_lbl = dim_label("", xalign=0.0, wrap=True, no_show_all=True)
    return card, target_lbl, wifi_lbl, adb_lbl, note, err_lbl


def update_step5_summary(
    target_lbl: Gtk.Label, wifi_lbl: Gtk.Label, adb_lbl: Gtk.Label,
    *, is_merge: bool, target: str, wifi_ok: bool, adb_ok: bool,
) -> None:
    """Adım 5/5 özet etiketlerini güncel durumlarla doldurur."""
    prefix = _("Birleştirilecek Mevcut Cihaz") if is_merge else _("Yeni Cihaz Adı")
    target_lbl.set_markup(f"<b>{GLib.markup_escape_text(prefix)}:</b> {GLib.markup_escape_text(target or '-')}")
    ok_html = f"<span foreground='#1f8a5b'><b>{GLib.markup_escape_text(_('✓ Doğrulandı'))}</b></span>"
    later_html = GLib.markup_escape_text(_("○ Sonra kurulacak"))
    wifi_lbl.set_markup(f"<b>{GLib.markup_escape_text(_('Wi-Fi Köprüsü'))}:</b> {ok_html if wifi_ok else later_html}")
    adb_lbl.set_markup(f"<b>{GLib.markup_escape_text(_('ADB Bağlantısı'))}:</b> {ok_html if adb_ok else later_html}")
