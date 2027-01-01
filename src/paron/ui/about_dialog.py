"""Tam künyeli, 3 sekmeli Paron Hakkında (AboutDialog) GTK 3.0 penceresi."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron import APP_NAME, __version__
from paron.i18n import _
from paron.ui.theme import install_ui_polish, load_sharp_logo

_GPL_URL = "https://www.gnu.org/licenses/gpl-3.0.html"
_FORUM_URL = "https://forum.pardus.org.tr/t/paron-telefon-eslikcisi/"

_CREDITS: tuple[tuple[str, str, str, tuple[tuple[str, str], ...]], ...] = (
    ("KDE Connect", "GPL-2.0+", _("Kablosuz bildirim, SMS, pano, dosya paylaşımı ve SFTP köprüsü"),
     (("kdeconnect.kde.org", "https://kdeconnect.kde.org"),)),
    ("scrcpy", "Apache-2.0", _("Düşük gecikmeli gömülü/harici ekran yansıtma ve kamera akışı"),
     (("github.com/Genymobile/scrcpy", "https://github.com/Genymobile/scrcpy"),)),
    ("Android Debug Bridge (ADB)", "Apache-2.0", _("Yüksek hızlı dosya aktarımı, APK/SMS/rehber yedekleme ve kablosuz hata ayıklama"),
     (("developer.android.com/tools/adb", "https://developer.android.com/tools/adb"),)),
    ("v4l2loopback", "GPL-2.0", _("Telefon kamerasını Linux uygulamalarına sanal webcam olarak sunan çekirdek modülü"),
     (("github.com/umlaeute/v4l2loopback", "https://github.com/umlaeute/v4l2loopback"),)),
    ("GStreamer", "LGPL-2.1+", _("Gömülü ekran yansıtma video işleme boru hattı (gtksink)"),
     (("gstreamer.freedesktop.org", "https://gstreamer.freedesktop.org"),)),
    ("GVfs / GIO (MTP)", "LGPL-2.0+", _("USB Hata Ayıklama gerektirmeyen tak-çalıştır MTP dosya erişimi"),
     (("wiki.gnome.org/Projects/gvfs", "https://wiki.gnome.org/Projects/gvfs"),)),
    ("GTK 3 & PyGObject", "LGPL-2.1+", _("Pardus 25 sistem temalarına uyumlu native arayüz"),
     (("gtk.org", "https://www.gtk.org"),)),
    ("Pillow & pyudev & SQLite", "HPND / LGPL / Public Domain", _("dHash görsel benzerlik motoru, canlı USB izleme ve WAL yedek defteri"),
     (("Pillow", "https://python-pillow.org"), ("pyudev", "https://pyudev.readthedocs.io"), ("SQLite", "https://www.sqlite.org"))),
)


def _esc(text: str) -> str:
    return GLib.markup_escape_text(text)


def _markup_label(markup: str, *, dim: bool = False, selectable: bool = True, xalign: float = 0.0) -> Gtk.Label:
    lbl = Gtk.Label(xalign=xalign, wrap=True, selectable=selectable)
    lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if dim:
        lbl.get_style_context().add_class("dim-label")
    lbl.set_markup(markup)
    return lbl


def _card_frame(spacing: int = 10) -> tuple[Gtk.Frame, Gtk.Box]:
    frame = Gtk.Frame()
    frame.get_style_context().add_class("paron-card")
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=spacing,
        margin_top=14, margin_bottom=14, margin_start=16, margin_end=16,
    )
    frame.add(box)
    return frame, box


def _page_scroll(inner: Gtk.Widget) -> Gtk.ScrolledWindow:
    scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(inner)
    return scroll


class AboutDialog(Gtk.Dialog):
    """Üst başlık bandı ve 3 sekmeli tam künyeli Paron Hakkında penceresi."""

    def __init__(self, logo_path: Path | None = None, parent: Gtk.Window | None = None) -> None:
        super().__init__(title=_("Paron Hakkında"), transient_for=parent, modal=False)
        install_ui_polish()
        self.set_default_size(620, 520)
        self.set_titlebar(Gtk.HeaderBar(show_close_button=True, title=_("Paron Hakkında")))

        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self._stack.add_titled(self._build_general_tab(), "general", _("Genel & Künye"))
        self._stack.add_titled(self._build_credits_tab(), "credits", _("Bileşenler & Kaynaklar"))
        self._stack.add_titled(self._build_license_tab(), "license", _("Lisans & Koşullar"))

        switcher = Gtk.StackSwitcher(stack=self._stack, halign=Gtk.Align.CENTER, margin_top=2, margin_bottom=10)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.pack_start(self._build_hero(logo_path), False, False, 0)
        root.pack_start(switcher, False, False, 0)
        root.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        root.pack_start(self._stack, True, True, 0)

        area = self.get_content_area()
        area.set_border_width(0)
        area.pack_start(root, True, True, 0)
        self.connect("response", lambda _d, _r: self.destroy())

    def _build_hero(self, logo_path: Path | None) -> Gtk.Box:
        hero = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=16,
            margin_top=18, margin_bottom=12, margin_start=22, margin_end=22,
        )
        logo = load_sharp_logo(logo_path, 68, self.get_scale_factor())
        logo.set_valign(Gtk.Align.CENTER)

        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_row.pack_start(_markup_label(f'<span size="xx-large"><b>{_esc(APP_NAME)}</b></span>', selectable=False), False, False, 0)
        ver_pill = Gtk.Label(label=f"v{__version__}", valign=Gtk.Align.CENTER)
        ver_pill.get_style_context().add_class("paron-pill")
        title_row.pack_start(ver_pill, False, False, 0)

        slogan = _markup_label(
            _esc(_("Pardus ekosistemi için bütünleşik Android köprüsü, akıllı yedekleme ve arşiv yöneticisi")),
            dim=True, selectable=False,
        )
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        info.pack_start(title_row, False, False, 0)
        info.pack_start(slogan, False, False, 0)

        hero.pack_start(logo, False, False, 0)
        hero.pack_start(info, True, True, 0)
        return hero

    def _build_general_tab(self) -> Gtk.ScrolledWindow:
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=20, margin_start=20, margin_end=20)
        frame, card = _card_frame(spacing=12)
        grid = Gtk.Grid(column_spacing=18, row_spacing=12)

        rows: tuple[tuple[str, str], ...] = (
            (_("Geliştirici"), f"<b>{_esc('Muammer Fatih Özer')}</b>"),
            (_("İletişim"), '<a href="mailto:mfatihozer@gmail.com">mfatihozer@gmail.com</a>'),
            (_("Pardus Forum"), f'<a href="{_FORUM_URL}">forum.pardus.org.tr/t/paron-telefon-eslikcisi/</a>'),
            (_("Platform"), _esc(_("Pardus 25+ (Debian 13) • Python 3 • GTK 3.0 • SQLite (WAL)"))),
            (_("Lisans"), f'<a href="{_GPL_URL}">{_esc(_("GNU GPL v3.0 veya sonrası (GPL-3.0-or-later)"))}</a>'),
            (_("Bağlantılar"), f'<a href="{_GPL_URL}">{_esc(_("Lisans ve Kullanım Koşulları (GNU GPL v3.0)"))}</a>'),
        )
        for idx, (label, markup) in enumerate(rows):
            key_lbl = _markup_label(f"<b>{_esc(label)}</b>", selectable=False)
            key_lbl.set_valign(Gtk.Align.START)
            val_lbl = _markup_label(markup)
            val_lbl.set_hexpand(True)
            grid.attach(key_lbl, 0, idx, 1, 1)
            grid.attach(val_lbl, 1, idx, 1, 1)

        card.pack_start(grid, False, False, 0)
        wrap.pack_start(frame, False, False, 0)

        thanks_frame, thanks_card = _card_frame(spacing=6)
        thanks_card.pack_start(_markup_label(f"<b>{_esc(_('Teşekkürler'))}</b>", selectable=False), False, False, 0)
        thanks_card.pack_start(
            _markup_label(_esc(_("Sayın Sadi Yumuşak ve Shampuan'a katkıları için teşekkür ederiz."))),
            False, False, 0,
        )
        wrap.pack_start(thanks_frame, False, False, 0)
        return _page_scroll(wrap)

    def _build_credits_tab(self) -> Gtk.ScrolledWindow:
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=20, margin_start=20, margin_end=20)
        intro = _markup_label(_esc(_("Paron, aşağıdaki olgun açık kaynak motor ve kütüphanelerin üzerine kurulmuştur:")), dim=True, selectable=False)
        wrap.pack_start(intro, False, False, 0)

        frame, card = _card_frame(spacing=10)
        for idx, (name, lic, role, links) in enumerate(_CREDITS):
            if idx > 0:
                card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            head.pack_start(_markup_label(f"<b>{_esc(name)}</b>", selectable=False), False, False, 0)
            lic_pill = Gtk.Label(label=lic, valign=Gtk.Align.CENTER)
            lic_pill.get_style_context().add_class("paron-pill")
            head.pack_end(lic_pill, False, False, 0)

            link_markup = "  •  ".join(f'<a href="{url}">{_esc(label)}</a>' for label, url in links)
            row.pack_start(head, False, False, 0)
            row.pack_start(_markup_label(_esc(role), dim=True), False, False, 0)
            row.pack_start(_markup_label(link_markup), False, False, 0)
            card.pack_start(row, False, False, 0)

        wrap.pack_start(frame, False, False, 0)
        return _page_scroll(wrap)

    def _build_license_tab(self) -> Gtk.ScrolledWindow:
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=20, margin_start=20, margin_end=20)
        frame, card = _card_frame(spacing=10)

        sections: tuple[tuple[str, str], ...] = (
            (_("Özgür Yazılım Özeti (GPL-3.0-or-later)"),
             _("Paron bir özgür yazılımdır. Özgür Yazılım Vakfı (FSF) tarafından yayımlanan GNU Genel Kamu Lisansı'nın 3. sürümü veya isteğinize bağlı olarak daha yeni bir sürümü koşulları altında yeniden dağıtabilir ve/veya değiştirebilirsiniz.")),
            (_("Kullanım Haklarınız"),
             _("• Kullanma: Yazılımı dilediğiniz amaçla sınırsızca çalıştırabilirsiniz.\n"
               "• İnceleme: Kaynak kodunu inceleyebilir ve nasıl çalıştığını doğrulayabilirsiniz.\n"
               "• Değiştirme: Kodu kendi gereksinimlerinize göre uyarlayabilirsiniz.\n"
               "• Paylaşma: Özgün veya değiştirdiğiniz sürümleri aynı GPL v3.0 özgürlüklerini koruyarak paylaşabilirsiniz.")),
            (_('Garanti Reddi ("OLDUĞU GİBİ" / AS-IS)'),
             _('Bu program faydalı olması umuduyla dağıtılmaktadır, ancak HERHANGİ BİR GARANTİ VERİLMEZ; zımni SATILABİLİRLİK veya BELİRLİ BİR AMACA UYGUNLUK garantisi dahi içermez. Tüm risk kullanıcıya aittir ("OLDUĞU GİBİ" / AS-IS).')),
        )
        for idx, (heading, body) in enumerate(sections):
            if idx > 0:
                card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
            card.pack_start(_markup_label(f"<b>{_esc(heading)}</b>", selectable=False), False, False, 0)
            card.pack_start(_markup_label(_esc(body), dim=(idx == 2)), False, False, 0)

        card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        card.pack_start(_markup_label(f'<a href="{_GPL_URL}">{_esc(_("GNU GPL v3.0 Tam Lisans Metnini Görüntüle"))}</a>'), False, False, 0)

        wrap.pack_start(frame, False, False, 0)
        return _page_scroll(wrap)


__all__ = ["AboutDialog"]
