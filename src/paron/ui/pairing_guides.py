"""5 adımlı cihaz kurulum sihirbazı için rehber kartları, adım çubuğu ve kapsayıcı yardımcıları."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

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


def configure_wrap(lbl: Gtk.Label, max_width_chars: int = 58) -> Gtk.Label:
    """Etiketin doğal genişliği taşırmadan kelime/karakter sınırından sarmasını sağlar."""
    lbl.set_line_wrap(True)
    lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    lbl.set_max_width_chars(max_width_chars)
    return lbl


def dim_label(text: str = "", **kw: Any) -> Gtk.Label:
    if kw.get("wrap"):
        kw.setdefault("max_width_chars", 58)
    lbl = Gtk.Label(label=text, **kw)
    if kw.get("wrap"):
        configure_wrap(lbl, int(kw["max_width_chars"]))
    lbl.get_style_context().add_class("dim-label")
    return lbl


def set_bold(lbl: Gtk.Label, text: str, suffix: str = "") -> None:
    lbl.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>{suffix}")


def set_msg(lbl: Gtk.Label, text: str) -> None:
    lbl.set_text(text); lbl.show()


def markup_label(markup: str, *, dim: bool = False, **kw: Any) -> Gtk.Label:
    kw.setdefault("max_width_chars", 58)
    lbl = configure_wrap(Gtk.Label(xalign=0.0, **kw), int(kw["max_width_chars"]))
    lbl.set_markup(markup); lbl.set_track_visited_links(False)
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
    inner = vbox(6, margin=(10, 12)); title_lbl = configure_wrap(Gtk.Label(xalign=0.0)); set_bold(title_lbl, title)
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


def build_status_band(title: str | None = None) -> tuple[Gtk.Frame, Gtk.Label, Gtk.Label]:
    """Her adımda canlı güncellenen 'Mevcut Durum' kart bandını oluşturur."""
    status_lbl = configure_wrap(Gtk.Label(xalign=0.0))
    detail_lbl = dim_label("", xalign=0.0, wrap=True, no_show_all=True)
    card = make_card(title or _("Mevcut Durum"), (status_lbl, detail_lbl))
    return card, status_lbl, detail_lbl


def set_status_band(
    status_lbl: Gtk.Label, detail_lbl: Gtk.Label, text: str, detail: str = "", *, ok: bool = False, large: bool = False,
) -> None:
    """'Mevcut Durum' bandındaki başlık ve açıklama satırını güvenli markup ile günceller."""
    esc = GLib.markup_escape_text(text)
    if ok:
        size_attr = " size='large'" if large else ""
        status_lbl.set_markup(f"<span foreground='#1f8a5b'{size_attr}><b>{esc}</b></span>")
    else:
        set_bold(status_lbl, text)
    if detail:
        detail_lbl.set_text(detail)
        detail_lbl.show()
    else:
        detail_lbl.hide()


def build_step_info_card(
    how_markup: str,
    loss_markup: str,
    *,
    how_title: str | None = None,
    loss_title: str | None = None,
    tip_markup: str = "",
) -> Gtk.Frame:
    """Standart 'Nasıl Yapılır?' ve 'Bu Adımı Atlarsanız Ne Kaybedersiniz?' kartını oluşturur."""
    frame = Gtk.Frame()
    frame.get_style_context().add_class("paron-card")
    inner = vbox(6, margin=(10, 12))
    how_hdr = configure_wrap(Gtk.Label(xalign=0.0))
    set_bold(how_hdr, how_title or _("Nasıl Yapılır?"))
    loss_hdr = configure_wrap(Gtk.Label(xalign=0.0))
    set_bold(loss_hdr, loss_title or _("Bu Adımı Atlarsanız Ne Kaybedersiniz?"))
    rows: list[Gtk.Widget] = [
        how_hdr,
        markup_label(how_markup),
        Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
        loss_hdr,
        markup_label(loss_markup),
    ]
    if tip_markup:
        rows.append(markup_label(tip_markup, dim=True))
    pack_box(inner, *rows)
    frame.add(inner)
    return frame


def build_step1_guides() -> tuple[Gtk.Frame, Gtk.Label, Gtk.Label, Gtk.Frame, Gtk.CheckButton]:
    """Adım 1/5 'Mevcut Durum' bandı, 3'lü rehber kartı ve onay kutusunu döner."""
    fdroid_home, fdroid_app = GLib.markup_escape_text(FDROID_HOME_URL), GLib.markup_escape_text(FDROID_KDECONNECT_URL)
    status_card, status_lbl, detail_lbl = build_status_band()
    info_card = build_step_info_card(
        _(
            "1. Telefonda <a href=\"{home}\">f-droid.org</a> adresinden F-Droid'i kurun ve içinden <a href=\"{app}\">KDE Connect</a> uygulamasını yükleyin (Google Play sürümü dosya ve SMS erişimini kısıtlar).\n"
            "2. Telefonu bilgisayarla aynı Wi-Fi ağına bağlayıp KDE Connect içinde <i>Dosya Sistemi Erişimi</i> ve <i>Bildirim</i> izinlerini açın."
        ).format(home=fdroid_home, app=fdroid_app),
        _("Bu hazırlık tamamlanmadan Paron telefonunuzu Wi-Fi ağında bulamaz; sonraki adımlarda eşleştirme, bildirimler, SMS ve kablosuz yedekleme başlatılamaz."),
        tip_markup=_("Not: USB kablosu gerekmez — ekran yansıtma, webcam ve yedekleme dahil tüm özellikler tamamen kablosuz çalışır. Dilerseniz alternatif olarak USB kabloyla (Dosya Aktarımı) da bağlanabilirsiniz."),
    )
    prep_check = Gtk.CheckButton(label=_("Hazırlığı tamamladım (F-Droid KDE Connect kurdum ve aynı Wi-Fi ağına bağlandım)"), no_show_all=True)
    if isinstance(prep_child := prep_check.get_child(), Gtk.Label):
        configure_wrap(prep_child)
    return status_card, status_lbl, detail_lbl, info_card, prep_check


def build_step2_guide_card() -> Gtk.Frame:
    """Adım 2/5 cihaz bulma ve adlandırma rehber kartını oluşturur."""
    return build_step_info_card(
        _(
            "1. Aşağıdaki listeden telefonunuzu seçin (görünmüyorsa <b>Yeniden Tara</b>'ya basın veya Wi-Fi IP'sini girip <b>IP Ekle</b> deyin).\n"
            "2. Yeni cihaz olarak anlaşılır bir ad verin veya mevcut bir cihazla USB + Wi-Fi kanalını birleştirin."
        ),
        _("Bu adım atlanamaz: hangi telefonun ekleneceği ve cihaz profilinin nasıl adlandırılacağı burada belirlenir."),
    )


def build_step3_guide_card() -> Gtk.Frame:
    """Adım 3/5 Wi-Fi köprüsü eşleştirme rehber kartını oluşturur."""
    fdroid_app = GLib.markup_escape_text(FDROID_KDECONNECT_URL)
    return build_step_info_card(
        _(
            "1. Bu adıma geçtiğinizde Paron eşleştirme isteğini telefonunuza otomatik gönderir (telefondan istek varsa kendiliğinden kabul eder).\n"
            "2. Telefon ekranındaki bildirimden <b>'Kabul Et'</b>e dokunun.\n"
            "3. Onayladığınızda Paron bağlantıyı 2 saniyede bir kontrol edip otomatik algılar."
        ),
        _(
            "• Anlık telefon bildirimleri ve hızlı yanıt\n"
            "• Kablosuz SMS gönderimi ve rehber (.vcf) aktarımı\n"
            "• Pano paylaşımı, Telefonumu Bul ve kablosuz dosya gönderimi\n"
            "• Wi-Fi üzerinden kablosuz yedekleme (SFTP) ve ADB IP keşfi"
        ),
        tip_markup=_("İpucu: Dosya aktarımı için <a href=\"{url}\">F-Droid KDE Connect</a> içinde <i>Dosya sistemi erişimi</i> izninin açık olduğundan emin olun.").format(url=fdroid_app),
    )


def build_step4_guide_card() -> Gtk.Frame:
    """Adım 4/5 ADB geliştirici seçenekleri rehber kartını oluşturur."""
    return build_step_info_card(
        _(
            "1. Telefonda <b>Ayarlar → Telefon Hakkında → Derleme Numarası</b>'na 7 kez dokunup <b>Geliştirici Seçenekleri</b>'ni açın.\n"
            "2. <b>Kablosuz ile (önerilen):</b> <i>Kablosuz Hata Ayıklama</i> yazısına dokunup <i>\"Eşleme koduyla cihaz eşle\"</i> penceresini açın; adres otomatik dolmazsa <b>IP:Port</b>'u, ardından <b>6 haneli kodu</b> girip <b>Eşle ve Bağlan</b>'a basın.\n"
            "3. <b>İsteğe bağlı (USB ile):</b> Kablo kullanmak isterseniz <i>USB Hata Ayıklama</i>'yı açıp telefondaki onaya izin verin; Paron otomatik algılar."
        ),
        _(
            "• Gömülü ekran yansıtma ve dokunmatik kontrol (scrcpy)\n"
            "• Telefon kamerasını bilgisayarda sanal webcam olarak kullanma\n"
            "• Ekran görüntüsü/video kaydı ve APK uygulaması yedekleme\n"
            "• En yüksek hızda USB/kablosuz ADB dosya yedekleme"
        ),
    )


def build_guest_empty_state(on_rescan: Callable[[], None]) -> Gtk.Box:
    """Adım 2/5 boş misafir listesi durumunu oluşturur."""
    empty = vbox(10, margin=(16, 0), valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    icon = Gtk.Image.new_from_icon_name("phone-symbolic", Gtk.IconSize.DIALOG); icon.set_pixel_size(42)
    title = Gtk.Label(); set_bold(title, _("Yeni Cihaz Algılanmadı"))
    desc = dim_label(_("Aynı Wi-Fi ağında F-Droid KDE Connect'in açık olduğundan emin olun (veya isterseniz USB kablo takın) ve yeniden tarayın."), wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=58)
    btn = Gtk.Button(label=_("Yeniden Tara"), halign=Gtk.Align.CENTER); btn.connect("clicked", lambda _b: on_rescan())
    pack_box(empty, icon, title, desc, btn); empty.show_all(); return empty


def build_step5_summary_card() -> tuple[Gtk.Frame, Gtk.Label, Gtk.Label, Gtk.Label, Gtk.Label, Gtk.Label]:
    """Adım 5/5 kurulum özet kartı ve alt bileşenlerini oluşturur."""
    target_lbl, wifi_lbl, adb_lbl = (configure_wrap(Gtk.Label(xalign=0.0)) for _ in range(3))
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


def is_paired_state(state: Any) -> bool:
    """KDE Connect durum nesnesinde eşleştirmenin tamamlanıp tamamlanmadığını döner."""
    return bool(state is not None and getattr(state, "is_paired", getattr(state, "paired", False)))


def is_reachable_state(state: Any) -> bool:
    """KDE Connect durum nesnesinde cihazın ulaşılabilir olup olmadığını döner."""
    return bool(state is None or getattr(state, "is_reachable", getattr(state, "reachable", True)))


def check_incoming_pair(bridge: Any, kde_id: str) -> bool:
    """Köprüde bekleyen gelen eşleştirme isteğini güvenli biçimde sorgular."""
    fn = getattr(bridge, "has_incoming_pair_request", None)
    if not callable(fn):
        return False
    try:
        return bool(fn(kde_id))
    except Exception:
        return False


def run_step3_auto_pair(bridge: Any, kde_id: str) -> tuple[str, Any]:
    """Adım 3 otomatik KDE Connect eşleştirme/onay akışını arka planda çalıştırır."""
    try:
        state = bridge.get_device_state(kde_id)
        if is_paired_state(state):
            return "already_paired", state
        if state is not None and not is_reachable_state(state):
            return "unreachable", state
        if check_incoming_pair(bridge, kde_id):
            ok = bool(bridge.accept_pairing(kde_id))
            return ("accepted" if ok else "accept_failed"), (bridge.get_device_state(kde_id) if ok else state)
        ok = bool(bridge.request_pairing(kde_id))
        return ("requested" if ok else "request_failed"), state
    except Exception:
        return "request_failed", None


def poll_step3_state(bridge: Any, kde_id: str) -> Any:
    """Canlı yoklamada eşleşmeyi ve sonradan gelen eşleştirme isteğini kontrol eder."""
    try:
        state = bridge.get_device_state(kde_id)
        if not is_paired_state(state) and check_incoming_pair(bridge, kde_id):
            if bridge.accept_pairing(kde_id):
                state = bridge.get_device_state(kde_id)
        return state
    except Exception:
        return None


def build_step3_widgets(
    on_retry: Callable[[Gtk.Button], None], on_skip_toggle: Callable[[Gtk.ToggleButton], None],
) -> tuple[Gtk.Label, Gtk.Frame, Gtk.Label, Gtk.Label, Gtk.Box, Gtk.Button, Gtk.Label, Gtk.CheckButton]:
    """Adım 3/5 durum kartı, tek yedek yeniden gönderme düğmesi ve atlama kutusunu üretir."""
    dev_lbl, status_lbl = configure_wrap(Gtk.Label(xalign=0.0)), configure_wrap(Gtk.Label(xalign=0.0))
    hint_lbl, feedback_lbl = dim_label("", xalign=0.0, wrap=True), dim_label("", xalign=0.0, wrap=True, no_show_all=True)
    actions_box = vbox(6, no_show_all=True)
    retry_btn = Gtk.Button(label=_("Tekrar İstek Gönder"), halign=Gtk.Align.START)
    retry_btn.connect("clicked", on_retry); retry_btn.show()
    actions_box.pack_start(retry_btn, False, False, 0)
    skip_check = Gtk.CheckButton(label=_("Wi-Fi eşleştirmeyi şimdilik atla"), no_show_all=True)
    skip_check.connect("toggled", on_skip_toggle)
    if isinstance(skip_lbl := skip_check.get_child(), Gtk.Label):
        configure_wrap(skip_lbl)
    status_card = make_card(_("Mevcut Durum"), (status_lbl, hint_lbl, actions_box, feedback_lbl))
    return dev_lbl, status_card, status_lbl, hint_lbl, actions_box, retry_btn, feedback_lbl, skip_check


def build_step4_widgets(
    on_pair: Callable[[Gtk.Button], None], on_connect: Callable[[Gtk.Button], None], on_usb_check: Callable[[Gtk.Button], None],
) -> tuple[Gtk.Label, Gtk.Frame, Gtk.Label, Gtk.Label, Gtk.Box, Gtk.Entry, Gtk.Entry, Gtk.Button, Gtk.Label, Gtk.Expander, Gtk.Entry, Gtk.Button]:
    """Adım 4/5 'Mevcut Durum' bandı ve tek tuş 'Eşle ve Bağlan' + katlanabilir elle bağlanma formunu üretir."""
    dev_lbl = configure_wrap(Gtk.Label(xalign=0.0))
    status_card, status_lbl, detail_lbl = build_status_band()
    form_box = vbox(8, no_show_all=True)
    lbl_a = configure_wrap(Gtk.Label(label=_("Kablosuz ADB — Eşle ve Bağlan:"), xalign=0.0))
    row_a, row_b = hbox(8), hbox(8)
    pair_addr = Gtk.Entry(placeholder_text=_("Eşleme IP:Port (ör. 192.168.1.35:37123)"))
    pair_code = Gtk.Entry(placeholder_text=_("6 Haneli Kod"), max_length=12, width_chars=12)
    pair_btn = Gtk.Button(label=_("Eşle ve Bağlan")); pair_btn.connect("clicked", on_pair)
    row_a.pack_start(pair_addr, True, True, 0); pack_box(row_a, pair_code, pair_btn)
    feedback_lbl = dim_label("", xalign=0.0, wrap=True, no_show_all=True)
    manual_expander = Gtk.Expander(label=_("Gelişmiş: Bağlantı Portunu Elle Gir"))
    exp_box = vbox(6, margin=(6, 0))
    exp_hint = dim_label(_("Otomatik bağlanma portu bulunamazsa Kablosuz Hata Ayıklama ana ekranındaki IP:Port değerini girin."), xalign=0.0, wrap=True)
    conn_addr = Gtk.Entry(placeholder_text=_("Bağlantı IP:Port (ör. 192.168.1.35:41235)"))
    conn_btn = Gtk.Button(label=_("Bağla")); conn_btn.connect("clicked", on_connect)
    row_b.pack_start(conn_addr, True, True, 0); row_b.pack_start(conn_btn, False, False, 0)
    pack_box(exp_box, exp_hint, row_b); manual_expander.add(exp_box)
    usb_btn = Gtk.Button(label=_("USB ADB Durumunu Kontrol Et"), halign=Gtk.Align.START)
    usb_btn.connect("clicked", on_usb_check)
    pack_box(form_box, lbl_a, row_a, feedback_lbl, manual_expander, usb_btn).show_all()
    feedback_lbl.hide(); manual_expander.set_expanded(False)
    return dev_lbl, status_card, status_lbl, detail_lbl, form_box, pair_addr, pair_code, pair_btn, feedback_lbl, manual_expander, conn_addr, conn_btn
