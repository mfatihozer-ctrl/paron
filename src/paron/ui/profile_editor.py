"""Seçili cihazın miras/override profil ayarlarını ve cihaz yönetimini sunan GTK 3.0 bileşeni."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import gi; gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron.core.models import DeviceRecord, ResolvedProfile
from paron.core.profiles import ProfileService
from paron.engines.scrcpy_engine import detect_v4l2_devices
from paron.i18n import _
from paron.ui.theme import make_icon_button

TRANSPORT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", _("Otomatik (En Uygun Kanal)")), ("adb", _("ADB (USB Hata Ayıklama)")),
    ("mtp", _("MTP (Dosya Aktarımı)")), ("wifi", _("Wi-Fi (KDE Connect Köprüsü)")),
)
DEDUP_OPTIONS: tuple[tuple[str, str], ...] = (
    ("skip_exact", _("Kesin Kopyaları Atla")), ("hardlink", _("Hardlink ile Yer Kazan")), ("keep_all", _("Tüm Dosyaları Koru")),
)
WEBCAM_FACING_OPTIONS: tuple[tuple[str, str], ...] = (
    ("back", _("Arka Kamera")), ("front", _("Ön Kamera")),
)
WEBCAM_RESOLUTION_OPTIONS: tuple[tuple[str, str], ...] = (
    ("640x480", _("640×480 (SD)")), ("1280x720", _("1280×720 (HD)")), ("1920x1080", _("1920×1080 (Full HD)")),
)
FOLDER_TEMPLATE_PRESETS: tuple[tuple[str, str], ...] = (
    ("{device}/{year}/{month}", _("Kronolojik ({device}/{year}/{month})")),
    ("{device}/{source_dir}", _("Telefon Düzeni — Orijinal Klasörler ({device}/{source_dir})")),
    ("{device}/{category}/{year}-{month}", _("Kategori + Tarih ({device}/{category}/{year}-{month})")),
    ("__custom__", _("Özel Şablon")),
)


def create_folder_template_control(
    on_commit: Callable[[str], None],
    is_updating: Callable[[], bool],
    presets: tuple[tuple[str, str], ...] = FOLDER_TEMPLATE_PRESETS,
) -> tuple[Gtk.Box, Callable[[str], None]]:
    """Önayar seçici ve serbest giriş alanını senkronize eden klasör şablonu kontrolü."""
    preset_ids = frozenset(code for code, _ in presets if code != "__custom__")
    container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    combo = Gtk.ComboBoxText()
    for code, label in presets:
        combo.append(code, label)

    entry_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    entry = Gtk.Entry(width_chars=24)
    apply_btn = Gtk.Button.new_from_icon_name("object-select-symbolic", Gtk.IconSize.BUTTON)
    apply_btn.set_tooltip_text(_("Uygula"))
    entry_row.pack_start(entry, True, True, 0)
    entry_row.pack_start(apply_btn, False, False, 0)
    container.pack_start(combo, False, False, 0)
    container.pack_start(entry_row, False, False, 0)

    syncing = False

    def set_value(value: str) -> None:
        nonlocal syncing
        text = str(value)
        syncing = True
        try:
            entry.set_text(text)
            stripped = text.strip()
            combo.set_active_id(stripped if stripped in preset_ids else "__custom__")
        finally:
            syncing = False

    def on_combo_changed(_c: Gtk.ComboBoxText) -> None:
        nonlocal syncing
        if syncing or is_updating():
            return
        active_id = combo.get_active_id()
        if not active_id or active_id == "__custom__":
            return
        syncing = True
        try:
            entry.set_text(active_id)
        finally:
            syncing = False
        on_commit(active_id)

    def on_entry_changed(_e: Gtk.Entry) -> None:
        nonlocal syncing
        if syncing or is_updating():
            return
        current = entry.get_text().strip()
        target = current if current in preset_ids else "__custom__"
        if combo.get_active_id() != target:
            syncing = True
            try:
                combo.set_active_id(target)
            finally:
                syncing = False

    combo.connect("changed", on_combo_changed)
    entry.connect("changed", on_entry_changed)
    entry.connect("activate", lambda _e: on_commit(entry.get_text().strip()))
    apply_btn.connect("clicked", lambda _b: on_commit(entry.get_text().strip()))
    return container, set_value


@dataclass(slots=True)
class _FieldBinding:
    key: str; row: Gtk.ListBoxRow; badge: Gtk.Label; reset_btn: Gtk.Button; apply_value: Callable[[Any], None]


def _parse_csv_list(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _separator_header(row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None, _data: Any) -> None:
    if before is not None and row.get_header() is None:
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL); sep.show(); row.set_header(sep)


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)


class ProfileEditor(Gtk.Box):
    """Cihaz bazlı profil ayarlarını ve cihaz yönetimi (ad değiştir/unut) aksiyonlarını sunar."""

    def __init__(
        self, profiles: ProfileService, on_toast: Callable[[str], None] | None = None,
        on_profile_changed: Callable[[ResolvedProfile], None] | None = None,
        on_rename: Callable[[str, str], None] | None = None, on_forget: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._profiles, self._on_toast, self._on_profile_changed = profiles, on_toast, on_profile_changed
        self._on_rename, self._on_forget = on_rename, on_forget
        self._device: DeviceRecord | None = None; self._device_id: str | None = None; self._display_name = ""
        self._updating = False; self._file_chooser: Gtk.FileChooserNative | None = None; self._active_dlg: Gtk.Dialog | None = None
        self._bindings: dict[str, _FieldBinding] = {}

        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12); _pad(self._content, 16, 18); self._content.set_margin_top(9)
        scrolled.add(self._content); self.pack_start(scrolled, True, True, 0)

        self._reset_all_btn = make_icon_button(_("Tüm Ayarları Varsayılana Sıfırla"), "edit-undo-symbolic", self._on_reset_all_clicked)
        self._reset_all_btn.set_valign(Gtk.Align.CENTER)
        self._build_groups(); self.connect("destroy", self._on_destroy); self._sync_mgmt_buttons()

    def _build_groups(self) -> None:
        top, title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_lbl = Gtk.Label(xalign=0.0); title_lbl.set_markup(f"<b>{GLib.markup_escape_text(_('Cihaz Profili Politikası'))}</b>")
        sub_lbl = Gtk.Label(label=_("Değiştirilmeyen ayarlar Genel Varsayılan şablonu otomatik miras alır."), xalign=0.0, wrap=True)
        sub_lbl.get_style_context().add_class("dim-label")
        title_box.pack_start(title_lbl, False, False, 0); title_box.pack_start(sub_lbl, False, False, 0)
        top.pack_start(title_box, True, True, 0); top.pack_end(self._reset_all_btn, False, False, 0)
        self._content.pack_start(top, False, False, 0)

        backup = self._create_group(_("Yedekleme ve Klasörler"))
        self._add_entry_row(backup, "backup_root", _("Yedekleme Kök Klasörü"), is_folder=True)
        self._add_folder_template_row(backup, "folder_template", _("Klasör Şablonu"))
        self._add_entry_row(backup, "source_folders", _("Kaynak Klasörler (virgülle)"), is_list=True)
        self._add_entry_row(backup, "excluded_folders", _("Hariç Tutulan Klasörler"), is_list=True)
        self._add_entry_row(backup, "include_extensions", _("Dahil Edilen Uzantılar (boş = tümü)"), is_list=True)
        self._add_entry_row(backup, "exclude_extensions", _("Hariç Tutulan Uzantılar"), is_list=True)

        dedup = self._create_group(_("Tekilleştirme ve Güvenli Boşaltma"))
        self._add_combo_row(dedup, "dedup_mode", _("Tekilleştirme Modu"), DEDUP_OPTIONS)
        self._add_switch_row(dedup, "near_duplicate_check", _("Görsel Benzerlik Kontrolü"))
        self._add_switch_row(dedup, "offload_after_backup", _("Doğrulamalı Güvenli Boşaltma"), _("Yalnızca %100 hash doğrulaması sonrası eski dosyaları telefondan kaldırır"))
        self._add_spin_row(dedup, "offload_keep_recent_days", _("Telefonda Tutulacak Son Gün"), _("Boşaltma sırasında son X günün dosyaları cihazda bırakılır"), 0, 3650, 1)
        self._add_switch_row(dedup, "auto_backup_on_connect", _("Bağlanınca Otomatik Yedekle"))

        bridge = self._create_group(_("Bağlantı ve Ekran Yansıtma"))
        self._add_combo_row(bridge, "preferred_transport", _("Tercih Edilen Bağlantı Kanalı"), TRANSPORT_OPTIONS)
        self._add_switch_row(bridge, "scrcpy_turn_screen_off", _("Yansıtırken Telefon Ekranını Kapat"))
        self._add_spin_row(bridge, "scrcpy_max_size", _("Maksimum Çözünürlük (px)"), _("0 değeri orijinal cihaz çözünürlüğünü korur"), 0, 4096, 120)
        self._add_switch_row(bridge, "scrcpy_audio_enabled", _("Ses Yönlendirmeyi Etkinleştir"))
        self._add_switch_row(bridge, "clipboard_sync_enabled", _("Çift Yönlü Pano Eşitleme"))
        self._add_switch_row(bridge, "notification_sync_enabled", _("Bildirim Eşitleme"))

        webcam = self._create_group(_("Webcam (Sanal Kamera)"))
        self._add_combo_row(webcam, "webcam_camera_facing", _("Varsayılan Webcam Kamerası"), WEBCAM_FACING_OPTIONS)
        self._add_combo_row(webcam, "webcam_resolution", _("Webcam Çözünürlüğü"), WEBCAM_RESOLUTION_OPTIONS)
        self._add_video_device_row(webcam, "webcam_video_device", _("Webcam Video Aygıtı"))

        mgmt = self._create_group(_("Cihaz Yönetimi"))
        self._rename_btn = self._add_action_row(mgmt, _("Cihazı Yeniden Adlandır"), _("Sol kenar çubuğu ve yedek klasörlerinde görünen adı değiştirir"), _("Yeniden Adlandır"), "document-edit-symbolic", self._prompt_rename)
        self._forget_btn = self._add_action_row(mgmt, _("Cihazı Unut / Kaldır"), _("Cihaz tanınanlar listesinden silinir ve yeniden misafir statüsüne düşer"), _("Unut"), "user-trash-symbolic", self._prompt_forget)

    def _create_group(self, title: str) -> Gtk.ListBox:
        section, lbl = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), Gtk.Label(xalign=0.0)
        lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        frame, listbox = Gtk.Frame(), Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        frame.get_style_context().add_class("paron-card"); listbox.get_style_context().add_class("paron-card")
        listbox.set_header_func(_separator_header, None); frame.add(listbox)
        section.pack_start(lbl, False, False, 0); section.pack_start(frame, False, False, 0)
        self._content.pack_start(section, False, False, 0); return listbox

    def _add_action_row(self, listbox: Gtk.ListBox, title: str, subtitle: str, btn_label: str, icon_name: str, cb: Callable[[], None]) -> Gtk.Button:
        row, hbox = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12); _pad(hbox, 8, 12)
        tb, sub = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2), Gtk.Label(label=subtitle, xalign=0.0, wrap=True); sub.get_style_context().add_class("dim-label")
        tb.pack_start(Gtk.Label(label=title, xalign=0.0), False, False, 0); tb.pack_start(sub, False, False, 0)
        btn = make_icon_button(btn_label, icon_name, lambda _b: cb()); btn.set_valign(Gtk.Align.CENTER)
        hbox.pack_start(tb, True, True, 0); hbox.pack_end(btn, False, False, 0); row.add(hbox); listbox.add(row); return btn

    def _make_row(self, listbox: Gtk.ListBox, key: str, title: str, subtitle: str = "") -> tuple[Gtk.ListBoxRow, Gtk.Box, Gtk.Label, Gtk.Button]:
        row, hbox = Gtk.ListBoxRow(activatable=False, selectable=False), Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10); _pad(hbox, 8, 12)
        row.get_style_context().add_class("paron-setting-row")
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        text_box.pack_start(Gtk.Label(label=title, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), False, False, 0)
        if subtitle:
            sub_lbl = Gtk.Label(label=subtitle, xalign=0.0, wrap=True); sub_lbl.get_style_context().add_class("dim-label")
            text_box.pack_start(sub_lbl, False, False, 0)
        hbox.pack_start(text_box, True, True, 0)
        ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        badge = Gtk.Label(label=_("Özel"), valign=Gtk.Align.CENTER, no_show_all=True)
        badge.get_style_context().add_class("paron-pill-override")
        badge.set_tooltip_text(_("Bu cihaza özel ayarlandı")); badge.hide()
        reset_btn = Gtk.Button.new_from_icon_name("view-restore-symbolic", Gtk.IconSize.BUTTON)
        reset_btn.set_tooltip_text(_("Genel varsayılana sıfırla")); reset_btn.get_style_context().add_class("flat")
        reset_btn.set_no_show_all(True); reset_btn.hide(); reset_btn.connect("clicked", lambda _b, k=key: self._reset_single(k))
        ctrl_box.pack_end(reset_btn, False, False, 0); ctrl_box.pack_end(badge, False, False, 0)
        hbox.pack_end(ctrl_box, False, False, 0); row.add(hbox); listbox.add(row)
        return row, ctrl_box, badge, reset_btn

    def _add_entry_row(self, listbox: Gtk.ListBox, key: str, title: str, is_list: bool = False, is_folder: bool = False) -> None:
        row, ctrl_box, badge, reset_btn = self._make_row(listbox, key, title)
        entry = Gtk.Entry(width_chars=22); entry.connect("activate", lambda e, k=key, lst=is_list: self._on_entry_apply(e, k, lst))
        apply_btn = Gtk.Button.new_from_icon_name("object-select-symbolic", Gtk.IconSize.BUTTON); apply_btn.set_tooltip_text(_("Uygula"))
        apply_btn.connect("clicked", lambda _b, e=entry, k=key, lst=is_list: self._on_entry_apply(e, k, lst))
        ctrl_box.pack_start(entry, False, False, 0)
        if is_folder:
            pick_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.BUTTON); pick_btn.set_tooltip_text(_("Klasör Seç"))
            pick_btn.connect("clicked", lambda _b, e=entry, k=key: self._pick_folder(e, k)); ctrl_box.pack_start(pick_btn, False, False, 0)
        ctrl_box.pack_start(apply_btn, False, False, 0)
        self._bindings[key] = _FieldBinding(key=key, row=row, badge=badge, reset_btn=reset_btn, apply_value=lambda val, e=entry, lst=is_list: e.set_text(", ".join(val) if lst else str(val)))

    def _add_folder_template_row(self, listbox: Gtk.ListBox, key: str, title: str) -> None:
        row, ctrl_box, badge, reset_btn = self._make_row(listbox, key, title)
        control, set_value = create_folder_template_control(
            lambda val, k=key: self._save_override(k, val),
            lambda: self._updating,
        )
        ctrl_box.pack_start(control, False, False, 0)
        self._bindings[key] = _FieldBinding(key=key, row=row, badge=badge, reset_btn=reset_btn, apply_value=lambda val: set_value(str(val)))

    def _add_switch_row(self, listbox: Gtk.ListBox, key: str, title: str, subtitle: str = "") -> None:
        row, ctrl_box, badge, reset_btn = self._make_row(listbox, key, title, subtitle)
        sw = Gtk.Switch(valign=Gtk.Align.CENTER); sw.connect("notify::active", lambda s, _p, k=key: self._save_override(k, s.get_active()))
        ctrl_box.pack_start(sw, False, False, 0)
        self._bindings[key] = _FieldBinding(key=key, row=row, badge=badge, reset_btn=reset_btn, apply_value=lambda v, s=sw: s.set_active(bool(v)))

    def _add_spin_row(self, listbox: Gtk.ListBox, key: str, title: str, subtitle: str, low: int, high: int, step: int) -> None:
        row, ctrl_box, badge, reset_btn = self._make_row(listbox, key, title, subtitle)
        adj = Gtk.Adjustment(value=float(low), lower=low, upper=high, step_increment=step, page_increment=step * 5)
        spin = Gtk.SpinButton(adjustment=adj, climb_rate=1.0, digits=0, numeric=True)
        spin.connect("value-changed", lambda s, k=key: self._save_override(k, int(s.get_value()))); ctrl_box.pack_start(spin, False, False, 0)
        self._bindings[key] = _FieldBinding(key=key, row=row, badge=badge, reset_btn=reset_btn, apply_value=lambda v, s=spin: s.set_value(float(v)))

    def _add_combo_row(self, listbox: Gtk.ListBox, key: str, title: str, options: tuple[tuple[str, str], ...]) -> None:
        row, ctrl_box, badge, reset_btn = self._make_row(listbox, key, title)
        combo = Gtk.ComboBoxText()
        for code, label in options: combo.append(code, label)
        combo.connect("changed", lambda c, k=key: self._on_combo_changed(c, k)); ctrl_box.pack_start(combo, False, False, 0)
        self._bindings[key] = _FieldBinding(key=key, row=row, badge=badge, reset_btn=reset_btn, apply_value=lambda v, c=combo: c.set_active_id(str(v)))

    def _add_video_device_row(self, listbox: Gtk.ListBox, key: str, title: str) -> None:
        row, ctrl_box, badge, reset_btn = self._make_row(listbox, key, title)
        combo = Gtk.ComboBoxText()
        combo.connect("changed", lambda c, k=key: self._on_combo_changed(c, k)); ctrl_box.pack_start(combo, False, False, 0)

        def apply_video_dev(val: Any) -> None:
            combo.remove_all(); combo.append("", _("Otomatik (İlk Uygun)"))
            devs = detect_v4l2_devices()
            for dev in devs: combo.append(dev, dev)
            current = "" if val is None else str(val).strip()
            if current and current not in devs: combo.append(current, f"{current} ({_('Mevcut değil')})")
            combo.set_active_id(current)

        self._bindings[key] = _FieldBinding(key=key, row=row, badge=badge, reset_btn=reset_btn, apply_value=apply_video_dev)

    def set_device(self, device_or_id: DeviceRecord | str | None, display_name: str = "") -> None:
        """Düzenlenecek aktif cihazı (DeviceRecord veya device_id) ayarlar ve profili yükler."""
        if isinstance(device_or_id, DeviceRecord):
            self._device, self._device_id, self._display_name = device_or_id, device_or_id.id, device_or_id.display_name
        else:
            self._device, self._device_id, self._display_name = None, device_or_id, (display_name or (device_or_id or ""))
        self._sync_mgmt_buttons(); self.reload()

    def _sync_mgmt_buttons(self) -> None:
        has_dev = bool(self._device_id)
        self._rename_btn.set_sensitive(has_dev and self._on_rename is not None)
        self._forget_btn.set_sensitive(has_dev and self._on_forget is not None)

    def reload(self) -> None:
        """Etkin cihaz profilini veritabanından yeniden yükleyip arayüze yansıtır."""
        if self._device_id: self._apply_resolved(self._profiles.get_effective_profile(self._device_id))

    def _apply_resolved(self, resolved: ResolvedProfile) -> None:
        self._updating = True
        try:
            values = resolved.settings.to_dict()
            for key, binding in self._bindings.items():
                if key in values: binding.apply_value(values[key])
                self._update_badge(binding, resolved.is_overridden(key))
            count = len(resolved.overridden_keys)
            self._reset_all_btn.set_sensitive(count > 0)
            self._reset_all_btn.set_label(
                _("Varsayılana Sıfırla ({count})").format(count=count)
                if count > 0
                else _("Tüm Ayarları Varsayılana Sıfırla")
            )
        finally:
            self._updating = False

    def _update_badge(self, binding: _FieldBinding, is_overridden: bool) -> None:
        binding.badge.set_visible(is_overridden)
        binding.reset_btn.set_visible(is_overridden)
        ctx = binding.row.get_style_context()
        if is_overridden:
            ctx.add_class("paron-row-override")
        else:
            ctx.remove_class("paron-row-override")

    def _on_entry_apply(self, entry: Gtk.Entry, key: str, is_list: bool) -> None:
        raw = entry.get_text(); self._save_override(key, _parse_csv_list(raw) if is_list else raw.strip())

    def _on_combo_changed(self, combo: Gtk.ComboBoxText, key: str) -> None:
        if (active_id := combo.get_active_id()) is not None: self._save_override(key, active_id)

    def _parent_win(self) -> Gtk.Window | None:
        top = self.get_toplevel(); return top if isinstance(top, Gtk.Window) else None

    def _pick_folder(self, entry: Gtk.Entry, key: str) -> None:
        chooser = Gtk.FileChooserNative.new(_("Yedekleme Klasörü Seçin"), self._parent_win(), Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), _("İptal"))
        chooser.set_modal(True); current = entry.get_text().strip()
        if current and (folder := Path(current).expanduser()).is_dir(): chooser.set_current_folder(str(folder))
        self._file_chooser = chooser; chooser.connect("response", self._on_folder_response, entry, key); chooser.show()

    def _on_folder_response(self, chooser: Gtk.FileChooserNative, response: int, entry: Gtk.Entry, key: str) -> None:
        if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) and (path := chooser.get_filename()):
            entry.set_text(path); self._save_override(key, path)
        chooser.destroy(); self._file_chooser = None

    def _save_override(self, key: str, value: Any) -> None:
        if self._updating or not self._device_id: return
        try: resolved = self._profiles.set_device_override(self._device_id, key, value)
        except ValueError as exc: self._notify(str(exc)); self.reload(); return
        self._apply_resolved(resolved)
        if self._on_profile_changed is not None: self._on_profile_changed(resolved)

    def _reset_single(self, key: str) -> None:
        if not self._device_id: return
        resolved = self._profiles.reset_device_override(self._device_id, key)
        self._apply_resolved(resolved); self._notify(_("Ayar genel varsayılana döndürüldü."))
        if self._on_profile_changed is not None: self._on_profile_changed(resolved)

    def _on_reset_all_clicked(self, _button: Gtk.Button) -> None:
        if not self._device_id: return
        resolved = self._profiles.reset_all_overrides(self._device_id)
        self._apply_resolved(resolved); self._notify(_("Tüm cihaz ayarları genel varsayılana sıfırlandı."))
        if self._on_profile_changed is not None: self._on_profile_changed(resolved)

    def _current_name(self) -> str:
        return self._device.display_name if self._device is not None else (self._display_name or self._device_id or "")

    def _prompt_rename(self) -> None:
        if not self._device_id or self._on_rename is None: return
        dlg = Gtk.Dialog(title=_("Cihazı Yeniden Adlandır"), transient_for=self._parent_win(), modal=True); dlg.set_default_size(360, -1)
        dlg.add_buttons(_("İptal"), Gtk.ResponseType.CANCEL, _("Kaydet"), Gtk.ResponseType.OK); dlg.set_default_response(Gtk.ResponseType.OK)
        area = dlg.get_content_area(); area.set_spacing(8); _pad(area, 12, 12)
        entry = Gtk.Entry(activates_default=True, text=self._current_name())
        area.pack_start(Gtk.Label(label=_("Cihaz için yeni bir görünen ad girin:"), xalign=0.0), False, False, 0)
        area.pack_start(entry, False, False, 0)
        dlg.connect("response", self._on_rename_response, entry); dlg.connect("destroy", lambda _d: setattr(self, "_active_dlg", None))
        self._active_dlg = dlg; dlg.show_all(); dlg.present()

    def _on_rename_response(self, dlg: Gtk.Dialog, response: int, entry: Gtk.Entry) -> None:
        if response == Gtk.ResponseType.OK and self._device_id and self._on_rename is not None:
            new_name = entry.get_text().strip()
            if new_name: self._display_name = new_name; self._on_rename(self._device_id, new_name)
            else: self._notify(_("Cihaz adı boş olamaz."))
        dlg.destroy()

    def _prompt_forget(self) -> None:
        if not self._device_id or self._on_forget is None: return
        dlg = Gtk.MessageDialog(transient_for=self._parent_win(), modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE, text=_("Cihazı Unut"))
        dlg.format_secondary_text(_("'{name}' cihazını tanınan cihazlar listesinden kaldırmak istiyor musunuz? Bu cihaza özel profil ayarları da silinecektir.").format(name=self._current_name()))
        dlg.add_buttons(_("Vazgeç"), Gtk.ResponseType.CANCEL, _("Cihazı Unut"), Gtk.ResponseType.YES)
        dlg.connect("response", self._on_forget_response); dlg.connect("destroy", lambda _d: setattr(self, "_active_dlg", None))
        self._active_dlg = dlg; dlg.show_all(); dlg.present()

    def _on_forget_response(self, dlg: Gtk.MessageDialog, response: int) -> None:
        if response == Gtk.ResponseType.YES and self._device_id and self._on_forget is not None: self._on_forget(self._device_id)
        dlg.destroy()

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        for attr in ("_file_chooser", "_active_dlg"):
            if (w := getattr(self, attr)) is not None: w.destroy(); setattr(self, attr, None)

    def _notify(self, message: str) -> None:
        if self._on_toast is not None: self._on_toast(message)
