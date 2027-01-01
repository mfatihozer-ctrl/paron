"""Pardus 25 native GTK 3.0 iki kademeli tekilleştirme ve görsel benzerlik paneli."""

from __future__ import annotations

import subprocess, threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gtk, Pango

from paron.core.dedup import (
    ExactDuplicateGroup, NearCandidate, NearDuplicateGroup, ensure_phashes,
    find_exact_duplicates, find_near_duplicates, remove_duplicate_files, similarity_percent,
)
from paron.core.folder_dedup import scan_folder_duplicates
from paron.core.ledger import BackupLedger, LedgerEntry
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry
from paron.i18n import _
from paron.ui.theme import make_icon_button

_UNIT_STEP, _DEFAULT_MAX_DISTANCE, _THUMB_SIZE = 1024, 8, 160


def _fmt_bytes(size: int) -> str:
    val = float(max(0, int(size)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < _UNIT_STEP or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= _UNIT_STEP
    return "0 B"


def _pad(w: Gtk.Widget, tb: int, lr: int) -> None:
    w.set_margin_top(tb); w.set_margin_bottom(tb); w.set_margin_start(lr); w.set_margin_end(lr)

def _dim(text: str = "", **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(label=text, **kw); lbl.get_style_context().add_class("dim-label"); return lbl

def _bold(text: str, **kw: Any) -> Gtk.Label:
    lbl = Gtk.Label(**kw); lbl.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>"); return lbl

def _load_thumb(path_str: str) -> Gtk.Image:
    try:
        pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path_str, _THUMB_SIZE, _THUMB_SIZE, True)
        if pix is not None:
            return Gtk.Image.new_from_pixbuf((pix.apply_embedded_orientation() or pix) if hasattr(pix, "apply_embedded_orientation") else pix)
    except Exception: pass
    img = Gtk.Image.new_from_icon_name("image-missing-symbolic", Gtk.IconSize.DIALOG); img.set_pixel_size(64); return img

def _open_file(path_str: str) -> None:
    try:
        if Gio.AppInfo.launch_default_for_uri(Path(path_str).resolve().as_uri(), None): return
    except Exception: pass
    try: subprocess.Popen(["xdg-open", path_str], start_new_session=True)
    except Exception: pass

def _make_open_btn(child: Gtk.Widget, path_str: str, tooltip: str) -> Gtk.Button:
    btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE); btn.add(child); btn.set_tooltip_text(tooltip)
    btn.connect("clicked", lambda _b, p=path_str: _open_file(p)); return btn

def _bind_selection(checks: list[tuple[Any, Gtk.CheckButton]], btn: Gtk.Button, total: int) -> None:
    def _refresh(*_a: Any) -> None: btn.set_sensitive(0 < sum(1 for _i, c in checks if c.get_active()) < total)
    for _i, chk in checks: chk.connect("toggled", _refresh)
    _refresh()

def _card_shell(title_widget: Gtk.Widget, spacing: int, pad_tb: int) -> tuple[Gtk.Frame, Gtk.Box, Gtk.Button]:
    frame, outer = Gtk.Frame(), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing); _pad(outer, pad_tb, 12)
    frame.get_style_context().add_class("paron-card")
    hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10); hdr.pack_start(title_widget, True, True, 0)
    clean_btn = Gtk.Button(label=_("Seçilenleri Sil"), valign=Gtk.Align.CENTER)
    clean_btn.set_image(Gtk.Image.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)); clean_btn.set_always_show_image(True)
    hdr.pack_end(clean_btn, False, False, 0); outer.pack_start(hdr, False, False, 0); frame.add(outer)
    return frame, outer, clean_btn


class DedupTab(Gtk.Box):
    """Kademe 1 (Kesin Kopyalar) ve Kademe 2 (Görsel Benzerlik Avcısı) sekmesi."""

    def __init__(self, ledger: BackupLedger, registry: DeviceRegistry | None = None,
                 on_toast: Callable[[str], None] | None = None, on_changed: Callable[[], None] | None = None,
                 profiles: ProfileService | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._ledger, self._registry, self._profiles = ledger, registry, profiles
        self._on_toast, self._on_changed = on_toast, on_changed
        self._scanning = self._destroyed = self._updating_scope = self._scan_is_folder = self._near_disabled = False
        self._selected_folder: Path | None = None; self._prev_scope_id = "__all__"
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._exact_groups: list[ExactDuplicateGroup] = []; self._near_groups: list[NearDuplicateGroup] = []
        self._exact_cards: list[Gtk.Frame] = []; self._near_cards: list[Gtk.Frame] = []
        self._exact_hdr: Gtk.Label | None = None; self._near_hdr: Gtk.Label | None = None

        self._build_toolbar()
        self.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        scrolled = Gtk.ScrolledWindow(); scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._results_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12); _pad(self._results_box, 14, 16)
        scrolled.add(self._results_box); self.pack_start(scrolled, True, True, 0)
        self._render_placeholder(_("Kesin kopyaları ve benzer görselleri bulmak için kapsam seçip 'Arşivi Tara' düğmesine basın."))
        self.connect("destroy", self._on_destroy)

    def _build_toolbar(self) -> None:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10); _pad(bar, 10, 14)
        self._scan_btn = make_icon_button(_("Arşivi Tara"), "edit-find-symbolic", lambda _b: self.start_scan())
        self._scope_combo = Gtk.ComboBoxText(); self._scope_combo.connect("changed", self._on_scope_changed); self.refresh_scopes()
        adj = Gtk.Adjustment(value=_DEFAULT_MAX_DISTANCE, lower=0, upper=24, step_increment=1, page_increment=4)
        self._dist_spin = Gtk.SpinButton(adjustment=adj, climb_rate=1, digits=0)
        self._dist_spin.set_tooltip_text(_("0: birebir görsel, 8: yaklaşık %87.5 ve üzeri benzerlik"))
        self._dist_spin.connect("value-changed", self._on_threshold_changed)
        self._pct_lbl = _dim(""); self._on_threshold_changed(self._dist_spin)
        self._status_lbl = _dim(_("Tarama bekleniyor"), xalign=1.0, ellipsize=Pango.EllipsizeMode.END)
        for w in (self._scan_btn, self._scope_combo, Gtk.Label(label=_("Benzerlik Eşiği (Hamming):")), self._dist_spin, self._pct_lbl):
            bar.pack_start(w, False, False, 0)
        bar.pack_end(self._status_lbl, True, True, 0); self.pack_start(bar, False, False, 0)

    def refresh_scopes(self) -> None:
        """Kapsam seçici cihaz listesini yeniler ve mevcut seçimi korur."""
        if self._destroyed: return
        cur = self._scope_combo.get_active_id()
        desired = self._prev_scope_id if (cur in (None, "__pick_folder__") or (cur == "__folder__" and self._selected_folder is None)) else cur
        self._updating_scope = True
        try:
            self._scope_combo.remove_all(); self._scope_combo.append("__all__", _("Tüm Paron Arşivi"))
            if self._registry is not None:
                for dev in self._registry.list_trusted_devices(): self._scope_combo.append(dev.id, _("Cihaz: {name}").format(name=dev.display_name))
            self._scope_combo.append("__folder__", _("Klasör: {name}").format(name=self._selected_folder.name) if self._selected_folder else _("Özel Klasör Seç..."))
            if self._selected_folder is not None: self._scope_combo.append("__pick_folder__", _("Başka Klasör Seç..."))
            if not self._scope_combo.set_active_id(desired): self._scope_combo.set_active_id("__all__")
            self._prev_scope_id = self._scope_combo.get_active_id() or "__all__"
            self._scope_combo.set_tooltip_text(str(self._selected_folder) if self._prev_scope_id == "__folder__" and self._selected_folder else None)
        finally:
            self._updating_scope = False

    def _on_scope_changed(self, combo: Gtk.ComboBoxText) -> None:
        if self._updating_scope or self._destroyed: return
        active = combo.get_active_id() or "__all__"
        if active == "__pick_folder__" or (active == "__folder__" and self._selected_folder is None):
            self._pick_custom_folder(); return
        self._prev_scope_id = active
        combo.set_tooltip_text(str(self._selected_folder) if active == "__folder__" and self._selected_folder else None)

    def _pick_custom_folder(self) -> None:
        parent = self.get_toplevel()
        chooser = Gtk.FileChooserNative.new(_("Tekilleştirilecek Klasörü Seçin"), parent if isinstance(parent, Gtk.Window) else None,
                                            Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), _("İptal"))
        chooser.set_modal(True); self._file_chooser = chooser

        def _on_resp(dlg: Gtk.FileChooserNative, resp: int) -> None:
            path = dlg.get_filename() if resp in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else None
            dlg.destroy(); self._file_chooser = None
            if self._destroyed: return
            if path:
                self._selected_folder = Path(path); self._prev_scope_id = "__folder__"
                self._updating_scope = True
                try: self._scope_combo.set_active_id("__all__")
                finally: self._updating_scope = False
            self.refresh_scopes()
        chooser.connect("response", _on_resp); chooser.show()

    def _on_threshold_changed(self, spin: Gtk.SpinButton) -> None:
        self._pct_lbl.set_text(f"(≈ %{max(0.0, (1 - int(spin.get_value()) / 64) * 100):.1f})")

    def start_scan(self) -> None:
        """Seçili kapsamı arka plan thread'inde tarar ve sonuçları listeler."""
        if self._scanning or self._destroyed: return
        scope = self._scope_combo.get_active_id() or "__all__"
        if scope == "__folder__" and self._selected_folder is None: self._pick_custom_folder(); return
        folder_path = self._selected_folder if scope == "__folder__" else None
        device_id = None if scope in ("__all__", "__folder__") else scope
        self._scanning = True; self._scan_btn.set_sensitive(False); self._scope_combo.set_sensitive(False)
        self._set_status(_("Klasör taranıyor...") if folder_path else _("Görsel özetler (dHash) hazırlanıyor..."))
        threading.Thread(target=self._scan_worker, args=(int(self._dist_spin.get_value()), device_id, folder_path), name="paron-dedup-scan", daemon=True).start()

    def _resolve_near_scope(self, device_id: str | None) -> tuple[bool, set[str] | None]:
        if self._profiles is None:
            return True, None
        if device_id is not None:
            return self._profiles.get_effective_profile(device_id).settings.near_duplicate_check, None
        ids = {entry.device_id for entry in self._ledger.list_all_entries() if entry.device_id}
        if self._registry is not None:
            ids.update(dev.id for dev in self._registry.list_trusted_devices())
        allowed = {did for did in ids if self._profiles.get_effective_profile(did).settings.near_duplicate_check}
        return bool(allowed), allowed

    def _scan_worker(self, max_dist: int, device_id: str | None, folder_path: Path | None) -> None:
        near_disabled = False
        try:
            if folder_path is not None:
                exact, near = scan_folder_duplicates(folder_path, max_distance=max_dist,
                    on_progress=lambda d, t: GLib.idle_add(self._set_status, _("Klasör taranıyor: {done}/{total}").format(done=d, total=t)))
            else:
                near_enabled, allowed_ids = self._resolve_near_scope(device_id)
                near_disabled = not near_enabled
                if near_enabled:
                    ensure_phashes(self._ledger, device_id=device_id, allowed_device_ids=allowed_ids,
                        on_progress=lambda d, t: GLib.idle_add(self._set_status, _("Görsel özetler hesaplanıyor: {done}/{total}").format(done=d, total=t)))
                    GLib.idle_add(self._set_status, _("Kesin ve görsel benzer kopyalar aranıyor..."))
                else:
                    GLib.idle_add(self._set_status, _("Kesin kopyalar aranıyor..."))
                exact = find_exact_duplicates(self._ledger, device_id=device_id)
                near = find_near_duplicates(self._ledger, max_distance=max_dist, device_id=device_id, allowed_device_ids=allowed_ids) if near_enabled else []
            GLib.idle_add(self._on_scan_finished, exact, near, folder_path is not None, None, near_disabled)
        except Exception as exc:
            GLib.idle_add(self._on_scan_finished, [], [], folder_path is not None, str(exc), near_disabled)

    def _set_status(self, text: str) -> bool:
        if not self._destroyed: self._status_lbl.set_text(text)
        return GLib.SOURCE_REMOVE

    def _update_summary_label(self) -> None:
        total_reclaim = sum(g.reclaimable_bytes for g in self._exact_groups) + sum(g.reclaimable_bytes for g in self._near_groups)
        if self._near_disabled:
            self._status_lbl.set_text(_("{exact} kesin grup • Görsel benzerlik kapalı • {size} kurtarılabilir").format(
                exact=len(self._exact_groups), size=_fmt_bytes(total_reclaim)))
        else:
            self._status_lbl.set_text(_("{exact} kesin grup • {near} benzer grup • {size} kurtarılabilir").format(
                exact=len(self._exact_groups), near=len(self._near_groups), size=_fmt_bytes(total_reclaim)))

    def _empty_message(self) -> str:
        if self._near_disabled:
            return _("Seçili kapsamda kesin kopya bulunamadı (görsel benzerlik kontrolü kapalı).")
        return _("Harika! Seçili kapsamda kesin kopya veya eşik altında benzer görsel bulunamadı.")

    def _on_scan_finished(self, exact: list[ExactDuplicateGroup], near: list[NearDuplicateGroup], is_folder: bool, error: str | None, near_disabled: bool = False) -> bool:
        if self._destroyed: return GLib.SOURCE_REMOVE
        self._scanning = False; self._scan_btn.set_sensitive(True); self._scope_combo.set_sensitive(True)
        if error:
            self._status_lbl.set_text(_("Tarama hatası")); self._notify(_("Tekilleştirme taraması başarısız: {err}").format(err=error))
            return GLib.SOURCE_REMOVE
        self._scan_is_folder, self._exact_groups, self._near_groups, self._near_disabled = is_folder, exact, near, near_disabled
        self._update_summary_label(); self._render_results(); return GLib.SOURCE_REMOVE

    def _clear_results(self) -> None:
        self._exact_cards.clear(); self._near_cards.clear(); self._exact_hdr = self._near_hdr = None
        for child in self._results_box.get_children(): self._results_box.remove(child)

    def _render_placeholder(self, message: str) -> None:
        self._clear_results()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER); _pad(box, 24, 16)
        box.pack_start(_dim(message, wrap=True, justify=Gtk.Justification.CENTER), False, False, 0)
        self._results_box.pack_start(box, False, False, 0); self._results_box.show_all()

    def _render_results(self) -> None:
        if not self._exact_groups and not self._near_groups:
            self._render_placeholder(self._empty_message()); return
        self._clear_results()
        if self._exact_groups:
            self._exact_hdr = _bold(_("Kademe 1 — Kesin Kopyalar ({count} grup)").format(count=len(self._exact_groups)), xalign=0.0)
            self._results_box.pack_start(self._exact_hdr, False, False, 0)
            for grp in self._exact_groups:
                card = self._build_exact_card(grp); self._exact_cards.append(card); self._results_box.pack_start(card, False, False, 0)
        if self._near_groups:
            self._near_hdr = _bold(_("Kademe 2 — Görsel Benzerlik Avcısı ({count} grup)").format(count=len(self._near_groups)), xalign=0.0)
            self._results_box.pack_start(self._near_hdr, False, False, 0)
            for grp in self._near_groups:
                card = self._build_near_card(grp); self._near_cards.append(card); self._results_box.pack_start(card, False, False, 0)
        self._results_box.show_all()

    def _build_exact_card(self, group: ExactDuplicateGroup) -> Gtk.Frame:
        tbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        tbox.pack_start(_bold(Path(group.entries[0].local_path).name, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), False, False, 0)
        tbox.pack_start(_dim(_("{count} kopya • Kurtarılabilir: {size}").format(count=len(group.entries), size=_fmt_bytes(group.reclaimable_bytes)), xalign=0.0), False, False, 0)
        frame, outer, clean_btn = _card_shell(tbox, 6, 8); checks: list[tuple[LedgerEntry, Gtk.CheckButton]] = []
        for idx, entry in enumerate(group.entries):
            row, chk = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6), Gtk.CheckButton(); chk.set_active(idx > 0)
            checks.append((entry, chk)); row.pack_start(chk, False, False, 0)
            pbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            pbox.pack_start(Gtk.Image.new_from_icon_name("image-x-generic-symbolic", Gtk.IconSize.MENU), False, False, 0)
            pbox.pack_start(_dim(entry.local_path, xalign=0.0, ellipsize=Pango.EllipsizeMode.MIDDLE), True, True, 0)
            row.pack_start(_make_open_btn(pbox, entry.local_path, _("Varsayılan uygulamada açmak için tıklayın")), True, True, 0)
            outer.pack_start(row, False, False, 0)
        _bind_selection(checks, clean_btn, len(group.entries)); clean_btn.connect("clicked", lambda _b, c=checks: self._confirm_selected(c, False))
        return frame

    def _build_near_card(self, group: NearDuplicateGroup) -> Gtk.Frame:
        title = _("{count} benzer görsel • En düşük benzerlik: %{sim:.1f} • Kurtarılabilir: {size}").format(
            count=len(group.candidates), sim=group.min_similarity, size=_fmt_bytes(group.reclaimable_bytes))
        frame, outer, clean_btn = _card_shell(_bold(title, xalign=0.0, ellipsize=Pango.EllipsizeMode.END), 8, 10)
        scroller = Gtk.ScrolledWindow(); scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10); keep_hash, checks = group.recommended_keep.phash, []
        for cand in group.candidates:
            tile, chk = self._build_candidate_tile(cand, keep_hash, cand.entry.id == group.recommended_keep.entry.id)
            checks.append((cand, chk)); strip.pack_start(tile, False, False, 0)
        scroller.add(strip); outer.pack_start(scroller, False, False, 0)
        _bind_selection(checks, clean_btn, len(group.candidates)); clean_btn.connect("clicked", lambda _b, c=checks: self._confirm_selected(c, True))
        return frame

    def _build_candidate_tile(self, cand: NearCandidate, keep_hash: str, is_keep: bool) -> tuple[Gtk.Frame, Gtk.CheckButton]:
        tile, box = Gtk.Frame(), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4); tile.get_style_context().add_class("paron-card"); _pad(box, 6, 8); box.set_size_request(180, -1)
        res_txt = f"{cand.width}x{cand.height}" if cand.width > 0 and cand.height > 0 else _("Çözünürlük yok")
        thumb_btn = _make_open_btn(_load_thumb(cand.entry.local_path), cand.entry.local_path, _("Varsayılan görüntüleyicide tam boy açmak için tıklayın"))
        chk = Gtk.CheckButton(label=_("Sil"), halign=Gtk.Align.CENTER); chk.set_active(not is_keep)
        for w in (_bold(_("Önerilen")) if is_keep else _dim(_("Benzer")), thumb_btn,
                  _bold(Path(cand.entry.local_path).name, xalign=0.5, ellipsize=Pango.EllipsizeMode.MIDDLE),
                  _dim(f"{res_txt} • {_fmt_bytes(cand.file_size)}", xalign=0.5),
                  _dim(_("Benzerlik: %{sim:.1f}").format(sim=similarity_percent(cand.phash, keep_hash)), xalign=0.5), chk):
            box.pack_start(w, False, False, 0)
        tile.add(box); return tile, chk

    def _ask_confirm(self, heading: str, detail: str, on_confirmed: Callable[[], None]) -> None:
        parent = self.get_toplevel()
        dlg = Gtk.MessageDialog(transient_for=parent if isinstance(parent, Gtk.Window) else None, modal=True,
                                message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.YES_NO, text=heading)
        dlg.format_secondary_text(detail)
        dlg.connect("response", lambda d, r: (d.destroy(), on_confirmed() if r == Gtk.ResponseType.YES and not self._destroyed else None))
        dlg.show_all(); dlg.present()

    def _confirm_selected(self, checks: list[tuple[Any, Gtk.CheckButton]], is_near: bool) -> None:
        kept, removed = [i for i, c in checks if not c.get_active()], [i for i, c in checks if c.get_active()]
        if not kept or not removed: return
        keep = kept[0].entry if is_near else kept[0]; remove_entries = [c.entry for c in removed] if is_near else removed
        reclaim = sum(c.file_size for c in removed) if is_near else sum(e.file_size for e in removed)
        heading = _("Benzer görseller temizlensin mi?") if is_near else _("Kesin kopyalar temizlensin mi?")
        detail = _("'{name}' dosyası korunacak, seçilen {count} dosya silinip {size} alan kurtarılacak.").format(
            name=Path(keep.local_path).name if is_near else keep.local_path, count=len(remove_entries), size=_fmt_bytes(reclaim))
        self._ask_confirm(heading, detail, lambda: self._execute_cleanup(keep, remove_entries))

    def _execute_cleanup(self, keep: LedgerEntry, others: list[LedgerEntry]) -> None:
        try:
            res = remove_duplicate_files(keep, others, None if self._scan_is_folder else self._ledger)
        except Exception as exc:
            self._notify(_("Temizlik hatası: {err}").format(err=exc)); return
        self._notify(_("{files} dosya silindi, {size} alan kurtarıldı.").format(files=res.removed_files, size=_fmt_bytes(res.bytes_reclaimed)))
        self._apply_cleanup_diff(others)
        if self._on_changed is not None: self._on_changed()

    def _swap_card(self, old_card: Gtk.Frame, new_card: Gtk.Frame | None) -> None:
        if new_card is None: self._results_box.remove(old_card); old_card.destroy(); return
        pos = self._results_box.get_children().index(old_card); self._results_box.remove(old_card); old_card.destroy()
        self._results_box.pack_start(new_card, False, False, 0); self._results_box.reorder_child(new_card, pos); new_card.show_all()

    def _sync_header(self, attr: str, count: int, template: str) -> None:
        hdr: Gtk.Label | None = getattr(self, attr)
        if hdr is None: return
        if count == 0: self._results_box.remove(hdr); hdr.destroy(); setattr(self, attr, None)
        else: hdr.set_markup(f"<b>{GLib.markup_escape_text(template.format(count=count))}</b>")

    def _prune_group_list(self, groups: list[Any], cards: list[Gtk.Frame], prune_fn: Callable[[Any], Any], build_fn: Callable[[Any], Gtk.Frame]) -> tuple[list[Any], list[Gtk.Frame]]:
        new_g, new_c = [], []
        for grp, card in zip(groups, cards):
            updated = prune_fn(grp)
            if updated is grp: new_g.append(grp); new_c.append(card)
            elif updated is not None:
                nc = build_fn(updated); self._swap_card(card, nc); new_g.append(updated); new_c.append(nc)
            else: self._swap_card(card, None)
        return new_g, new_c

    def _apply_cleanup_diff(self, removed: list[LedgerEntry]) -> None:
        keys, paths = {(e.id, e.local_path) for e in removed}, {e.local_path for e in removed}
        gone = lambda e: (e.id, e.local_path) in keys or (e.local_path in paths and not Path(e.local_path).is_file())
        def _prune_exact(grp: ExactDuplicateGroup) -> ExactDuplicateGroup | None:
            kept = tuple(e for e in grp.entries if not gone(e))
            if len(kept) == len(grp.entries): return grp
            return None if len(kept) < 2 else ExactDuplicateGroup(grp.content_hash, kept, sum(max(0, e.file_size) for e in kept) - max(max(0, e.file_size) for e in kept))
        def _prune_near(grp: NearDuplicateGroup) -> NearDuplicateGroup | None:
            cands = tuple(c for c in grp.candidates if not gone(c.entry))
            if len(cands) == len(grp.candidates): return grp
            if len(cands) < 2: return None
            rec = grp.recommended_keep if grp.recommended_keep in cands else cands[0]
            min_sim = min(similarity_percent(cands[i].phash, cands[j].phash) for i in range(len(cands)) for j in range(i + 1, len(cands)))
            return NearDuplicateGroup(cands, rec, min_sim, sum(c.file_size for c in cands) - rec.file_size)
        self._exact_groups, self._exact_cards = self._prune_group_list(self._exact_groups, self._exact_cards, _prune_exact, self._build_exact_card)
        self._near_groups, self._near_cards = self._prune_group_list(self._near_groups, self._near_cards, _prune_near, self._build_near_card)
        self._sync_header("_exact_hdr", len(self._exact_groups), _("Kademe 1 — Kesin Kopyalar ({count} grup)"))
        self._sync_header("_near_hdr", len(self._near_groups), _("Kademe 2 — Görsel Benzerlik Avcısı ({count} grup)"))
        self._update_summary_label()
        if not self._exact_groups and not self._near_groups:
            self._render_placeholder(self._empty_message())

    def _notify(self, msg: str) -> None:
        if self._on_toast is not None: self._on_toast(msg)

    def _on_destroy(self, _w: Gtk.Widget) -> None:
        self._destroyed = True
        if self._file_chooser is not None: self._file_chooser.destroy(); self._file_chooser = None
