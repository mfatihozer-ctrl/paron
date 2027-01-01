"""Genel uygulama tercihleri ve varsayılan cihaz şablonu GTK 3.0 diyalogu."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron.core.profiles import ProfileService
from paron.engines.desktop_integration import (
    IntegrationStatus,
    get_integration_status,
    install_file_manager_menus,
    uninstall_file_manager_menus,
)
from paron.i18n import _, setup_i18n
from paron.ui.dependency_dialog import SystemHealthView
from paron.ui.profile_editor import (
    DEDUP_OPTIONS,
    FOLDER_TEMPLATE_PRESETS,
    TRANSPORT_OPTIONS,
    create_folder_template_control,
)

_LANGUAGE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("tr", _("Türkçe")),
    ("en", _("English")),
)


def _separator_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _data: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.show()
        row.set_header(sep)


def _parse_csv(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb)
    w.set_margin_bottom(tb)
    w.set_margin_start(lr)
    w.set_margin_end(lr)


class PreferencesDialog(Gtk.Dialog):
    """Genel uygulama ayarları ile tüm cihazlara miras verilen varsayılan şablonu yönetir."""

    def __init__(
        self,
        profiles: ProfileService,
        on_defaults_changed: Callable[[], None] | None = None,
        on_preferences_changed: Callable[[], None] | None = None,
        parent: Gtk.Window | None = None,
    ) -> None:
        super().__init__(title=_("Genel Tercihler"), transient_for=parent, modal=parent is not None)
        self.set_default_size(640, 560)
        self._profiles = profiles
        self._on_defaults_changed = on_defaults_changed
        self._on_preferences_changed = on_preferences_changed
        self._updating: bool = True
        self._notice_timer: int = 0
        self._file_chooser: Gtk.FileChooserNative | None = None

        header = Gtk.HeaderBar(show_close_button=True, title=_("Genel Tercihler"))
        self.set_titlebar(header)

        self._notice_label = Gtk.Label(xalign=0.0)
        self._notice_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        notice_bar = Gtk.InfoBar(message_type=Gtk.MessageType.INFO)
        notice_bar.get_content_area().pack_start(self._notice_label, True, True, 0)
        self._notice_revealer.add(notice_bar)

        notebook = Gtk.Notebook()
        notebook.append_page(self._build_general_page(), Gtk.Label(label=_("Genel Uygulama")))
        notebook.append_page(self._build_template_page(), Gtk.Label(label=_("Varsayılan Cihaz Şablonu")))
        self._health_view = SystemHealthView(on_toast=self._show_notice)
        notebook.append_page(self._wrap_page(self._health_view), Gtk.Label(label=_("Sistem Bileşenleri")))

        area = self.get_content_area()
        area.set_border_width(0)
        area.pack_start(self._notice_revealer, False, False, 0)
        area.pack_start(notebook, True, True, 0)

        self.connect("response", lambda _d, _r: self.destroy())
        self.connect("destroy", self._on_destroy)
        self._updating = False

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        if self._notice_timer:
            GLib.source_remove(self._notice_timer)
            self._notice_timer = 0
        if self._file_chooser is not None:
            self._file_chooser.destroy()
            self._file_chooser = None

    def _show_notice(self, message: str) -> None:
        self._notice_label.set_text(message)
        self._notice_revealer.set_reveal_child(True)
        if self._notice_timer:
            GLib.source_remove(self._notice_timer)
        self._notice_timer = GLib.timeout_add_seconds(3, self._hide_notice)

    def _hide_notice(self) -> bool:
        self._notice_timer = 0
        self._notice_revealer.set_reveal_child(False)
        return GLib.SOURCE_REMOVE

    def _wrap_page(self, content: Gtk.Box) -> Gtk.ScrolledWindow:
        _pad(content, 14, 16)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(content)
        return scrolled

    def _create_group(self, container: Gtk.Box, title: str, subtitle: str = "") -> Gtk.ListBox:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        lbl = Gtk.Label(xalign=0.0)
        lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        section.pack_start(lbl, False, False, 0)
        if subtitle:
            sub = Gtk.Label(label=subtitle, xalign=0.0)
            sub.set_line_wrap(True)
            sub.get_style_context().add_class("dim-label")
            section.pack_start(sub, False, False, 0)

        frame = Gtk.Frame()
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.set_header_func(_separator_header, None)
        frame.add(listbox)
        section.pack_start(frame, False, False, 0)
        container.pack_start(section, False, False, 0)
        return listbox

    def _add_row(self, listbox: Gtk.ListBox, title: str, subtitle: str, control: Gtk.Widget) -> Gtk.Label | None:
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        _pad(hbox, 8, 12)
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        t_lbl = Gtk.Label(label=title, xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        text_box.pack_start(t_lbl, False, False, 0)
        s_lbl: Gtk.Label | None = None
        if subtitle:
            s_lbl = Gtk.Label(label=subtitle, xalign=0.0, wrap=True)
            s_lbl.get_style_context().add_class("dim-label")
            text_box.pack_start(s_lbl, False, False, 0)
        hbox.pack_start(text_box, True, True, 0)
        control.set_valign(Gtk.Align.CENTER)
        hbox.pack_end(control, False, False, 0)
        row.add(hbox)
        listbox.add(row)
        return s_lbl

    def _build_general_page(self) -> Gtk.Widget:
        prefs = self._profiles.get_app_preferences()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        behavior = self._create_group(box, _("Pencere ve Sistem Tepsisi"))
        self._add_switch(behavior, _("Pencere kapatıldığında tepside çalışmaya devam et"),
                         _("Kapat düğmesine basıldığında uygulama arka planda cihazları izlemeyi sürdürür"),
                         prefs.close_to_tray, lambda val: self._save_pref("close_to_tray", val))
        self._add_switch(behavior, _("Başlangıçta sistem tepsisinde küçültülmüş başlat"), "",
                         prefs.start_minimized, lambda val: self._save_pref("start_minimized", val))
        self._add_switch(behavior, _("Tanınan cihaz bağlandığında masaüstü bildirimi göster"), "",
                         prefs.notifications_enabled, lambda val: self._save_pref("notifications_enabled", val))

        lang_grp = self._create_group(box, _("Dil ve Yerelleştirme"), _("Dil değişikliği yeni açılan pencerelerde tam olarak etkinleşir."))
        lang_combo = Gtk.ComboBoxText()
        for code, label in _LANGUAGE_OPTIONS:
            lang_combo.append(code, label)
        lang_combo.set_active_id(prefs.language)
        lang_combo.connect("changed", self._on_language_changed)
        self._add_row(lang_grp, _("Arayüz Dili"), "", lang_combo)

        integ_grp = self._create_group(box, _("Dosya Yöneticisi Entegrasyonu"))
        self._menu_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self._menu_btn.connect("clicked", self._on_toggle_file_menus)
        self._menu_status_lbl = self._add_row(integ_grp, _("Dosya Yöneticisi Sağ Tık Menüsü (Dolphin / Nautilus)"), " ", self._menu_btn)
        self._refresh_file_menu_status(get_integration_status())
        return self._wrap_page(box)

    def _refresh_file_menu_status(self, status: IntegrationStatus) -> None:
        self._menu_installed = status.dolphin_installed and status.nautilus_installed
        if self._menu_installed:
            txt = _("Kurulu — Dolphin ve Nautilus sağ tık menüleri etkin.")
        elif status.dolphin_installed or status.nautilus_installed:
            txt = _("Kısmen kurulu (Dolphin: {d}, Nautilus: {n}).").format(
                d=_("Kurulu") if status.dolphin_installed else _("Kurulu değil"),
                n=_("Kurulu") if status.nautilus_installed else _("Kurulu değil"),
            )
        else:
            txt = _("Kurulu değil — Dosyalara sağ tıklayıp doğrudan telefona göndermek için kurun.")
        if self._menu_status_lbl is not None:
            self._menu_status_lbl.set_text(txt)
        self._menu_btn.set_label(_("Kaldır") if self._menu_installed else _("Kur"))

    def _on_toggle_file_menus(self, _btn: Gtk.Button) -> None:
        status = uninstall_file_manager_menus() if self._menu_installed else install_file_manager_menus()
        self._show_notice(_("Dosya yöneticisi sağ tık menüleri kaldırıldı.") if self._menu_installed else _("Dolphin ve Nautilus sağ tık menüleri kuruldu."))
        self._refresh_file_menu_status(status)

    def _build_template_page(self) -> Gtk.Widget:
        d = self._profiles.get_default_profile()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        folders = self._create_group(
            box, _("Yedekleme ve Klasörler"),
            _("Özel ayar yapılmamış tüm tanınan cihazlar bu varsayılanları miras alır."),
        )
        self._add_entry(folders, "backup_root", _("Varsayılan Yedekleme Kök Klasörü"), d.backup_root, is_folder=True)
        self._add_folder_template(folders, _("Varsayılan Klasör Şablonu"), d.folder_template)
        self._add_entry(folders, "source_folders", _("Kaynak Klasörler (virgülle)"), ", ".join(d.source_folders), is_list=True)
        self._add_entry(folders, "excluded_folders", _("Hariç Tutulan Klasörler"), ", ".join(d.excluded_folders), is_list=True)
        self._add_entry(folders, "include_extensions", _("Dahil Edilen Uzantılar"), ", ".join(d.include_extensions), is_list=True)
        self._add_entry(folders, "exclude_extensions", _("Hariç Tutulan Uzantılar"), ", ".join(d.exclude_extensions), is_list=True)

        dedup = self._create_group(box, _("Tekilleştirme ve Güvenli Boşaltma"))
        self._add_combo(dedup, "dedup_mode", _("Tekilleştirme Modu"), DEDUP_OPTIONS, d.dedup_mode)
        self._add_switch(dedup, _("Görsel Benzerlik Kontrolü"), "", d.near_duplicate_check,
                         lambda v: self._update_default("near_duplicate_check", v))
        self._add_switch(dedup, _("Doğrulamalı Güvenli Boşaltma"), "", d.offload_after_backup,
                         lambda v: self._update_default("offload_after_backup", v))
        self._add_spin(dedup, "offload_keep_recent_days", _("Telefonda Tutulacak Son Gün"), 0, 3650, 1, d.offload_keep_recent_days)
        self._add_switch(dedup, _("Bağlanınca Otomatik Yedekle"), "", d.auto_backup_on_connect,
                         lambda v: self._update_default("auto_backup_on_connect", v))

        bridge = self._create_group(box, _("Bağlantı ve Ekran Yansıtma"))
        self._add_combo(bridge, "preferred_transport", _("Tercih Edilen Bağlantı Kanalı"), TRANSPORT_OPTIONS, d.preferred_transport)
        self._add_switch(bridge, _("Yansıtırken Telefon Ekranını Kapat"), "", d.scrcpy_turn_screen_off,
                         lambda v: self._update_default("scrcpy_turn_screen_off", v))
        self._add_spin(bridge, "scrcpy_max_size", _("Maksimum Çözünürlük (px)"), 0, 4096, 120, d.scrcpy_max_size)
        self._add_switch(bridge, _("Ses Yönlendirmeyi Etkinleştir"), "", d.scrcpy_audio_enabled,
                         lambda v: self._update_default("scrcpy_audio_enabled", v))
        self._add_switch(bridge, _("Çift Yönlü Pano Eşitleme"), "", d.clipboard_sync_enabled,
                         lambda v: self._update_default("clipboard_sync_enabled", v))
        self._add_switch(bridge, _("Bildirim Eşitleme"), "", d.notification_sync_enabled,
                         lambda v: self._update_default("notification_sync_enabled", v))
        return self._wrap_page(box)

    def _add_switch(
        self, listbox: Gtk.ListBox, title: str, subtitle: str, initial: bool, on_change: Callable[[bool], None]
    ) -> None:
        sw = Gtk.Switch()
        sw.set_active(initial)
        sw.connect("notify::active", lambda s, _p: on_change(s.get_active()))
        self._add_row(listbox, title, subtitle, sw)

    def _add_spin(
        self, listbox: Gtk.ListBox, key: str, title: str, low: int, high: int, step: int, initial: int
    ) -> None:
        adj = Gtk.Adjustment(value=float(initial), lower=low, upper=high, step_increment=step, page_increment=step * 5)
        spin = Gtk.SpinButton(adjustment=adj, climb_rate=1.0, digits=0, numeric=True)
        spin.connect("value-changed", lambda s: self._update_default(key, int(s.get_value())))
        self._add_row(listbox, title, "", spin)

    def _add_combo(
        self, listbox: Gtk.ListBox, key: str, title: str, options: tuple[tuple[str, str], ...], initial: str
    ) -> None:
        combo = Gtk.ComboBoxText()
        for code, label in options:
            combo.append(code, label)
        combo.set_active_id(initial)
        combo.connect("changed", lambda c: self._on_default_combo(c, key))
        self._add_row(listbox, title, "", combo)

    def _add_entry(
        self, listbox: Gtk.ListBox, key: str, title: str, initial: str, is_list: bool = False, is_folder: bool = False
    ) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        entry = Gtk.Entry(width_chars=24)
        entry.set_text(initial)

        def _commit() -> None:
            raw = entry.get_text()
            self._update_default(key, _parse_csv(raw) if is_list else raw.strip())

        entry.connect("activate", lambda _e: _commit())
        box.pack_start(entry, False, False, 0)
        if is_folder:
            pick_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.BUTTON)
            pick_btn.set_tooltip_text(_("Klasör Seç"))
            pick_btn.connect("clicked", lambda _b: self._pick_backup_root(entry))
            box.pack_start(pick_btn, False, False, 0)

        apply_btn = Gtk.Button.new_from_icon_name("object-select-symbolic", Gtk.IconSize.BUTTON)
        apply_btn.set_tooltip_text(_("Uygula"))
        apply_btn.connect("clicked", lambda _b: _commit())
        box.pack_start(apply_btn, False, False, 0)
        self._add_row(listbox, title, "", box)

    def _add_folder_template(self, listbox: Gtk.ListBox, title: str, initial: str) -> None:
        control, set_value = create_folder_template_control(
            lambda val: self._update_default("folder_template", val),
            lambda: self._updating,
            presets=FOLDER_TEMPLATE_PRESETS,
        )
        set_value(initial)
        self._add_row(listbox, title, "", control)

    def _pick_backup_root(self, entry: Gtk.Entry) -> None:
        chooser = Gtk.FileChooserNative.new(
            _("Varsayılan Yedekleme Klasörü Seçin"), self, Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), _("İptal")
        )
        chooser.set_modal(True)
        current = entry.get_text().strip()
        if current and (folder := Path(current).expanduser()).is_dir():
            chooser.set_current_folder(str(folder))
        self._file_chooser = chooser
        chooser.connect("response", self._on_folder_response, entry)
        chooser.show()

    def _on_folder_response(self, chooser: Gtk.FileChooserNative, response: int, entry: Gtk.Entry) -> None:
        if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK):
            path = chooser.get_filename()
            if path:
                entry.set_text(path)
                self._update_default("backup_root", path)
        chooser.destroy()
        self._file_chooser = None

    def _save_pref(self, key: str, value: Any) -> None:
        if self._updating:
            return
        self._profiles.update_app_preferences(**{key: value})
        if self._on_preferences_changed is not None:
            self._on_preferences_changed()

    def _on_language_changed(self, combo: Gtk.ComboBoxText) -> None:
        if self._updating:
            return
        lang = combo.get_active_id()
        if not lang:
            return
        self._profiles.update_app_preferences(language=lang)
        setup_i18n(language=lang)
        self._show_notice(_("Dil tercihi kaydedildi."))
        if self._on_preferences_changed is not None:
            self._on_preferences_changed()

    def _on_default_combo(self, combo: Gtk.ComboBoxText, key: str) -> None:
        val = combo.get_active_id()
        if val is not None:
            self._update_default(key, val)

    def _update_default(self, key: str, value: Any) -> None:
        if self._updating:
            return
        try:
            self._profiles.update_default_profile(**{key: value})
        except ValueError as exc:
            self._show_notice(str(exc))
            return
        if self._on_defaults_changed is not None:
            self._on_defaults_changed()
