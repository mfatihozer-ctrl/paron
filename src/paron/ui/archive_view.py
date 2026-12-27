"""Pardus 25 native GTK 3.0 Merkezi Arşiv Gezgini, Tekilleştirme ve Arşiv İşlemleri görünümü."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from paron.core.archive_browser import ArchiveBrowser, MirrorSummary
from paron.core.auto_mirror import AutoMirrorCoordinator
from paron.core.ledger import BackupLedger
from paron.core.legacy_importer import LegacyImporter, LegacyImportProgress, LegacyImportSummary
from paron.core.models import DeviceRecord, DeviceSnapshot
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry
from paron.i18n import _
from paron.ui.archive_browser_tab import ArchiveBrowserTab, _box, _frame_wrap
from paron.ui.archive_ops_cards import ArchiveOpsCards
from paron.ui.auto_mirror_card import AutoMirrorCard
from paron.ui.dedup_tab import DedupTab, _bold, _dim, _fmt_bytes
from paron.ui.theme import make_icon_button


def _btn(label: str, cb: Any, *, icon: str = "", sensitive: bool = True) -> Gtk.Button:
    b = make_icon_button(label, icon, cb) if icon else Gtk.Button(label=label)
    if not icon:
        b.connect("clicked", cb)
    b.set_sensitive(sensitive)
    return b


def _is_legacy_archive(dev: DeviceRecord) -> bool:
    """Cihazın sanal eski arşiv kaydı olup olmadığını döndürür."""
    return dev.model.strip().casefold() == "legacyarchive" or any(i.kind == "legacy_archive" for i in dev.identities)


class ArchiveView(Gtk.Box):
    """Arşiv Gezgini, Tekilleştirme ve Arşiv İşlemleri sekmelerini barındıran merkezi görünüm."""

    def __init__(self, archive_browser: ArchiveBrowser, legacy_importer: LegacyImporter, ledger: BackupLedger,
                 registry: DeviceRegistry, bridge: Any = None, on_toast: Callable[[str], None] | None = None,
                 profiles: ProfileService | None = None, auto_mirror: AutoMirrorCoordinator | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._browser, self._importer, self._ledger, self._registry = archive_browser, legacy_importer, ledger, registry
        self._profiles = profiles if profiles is not None else getattr(legacy_importer, "_profile_service", None)
        self._auto_mirror = auto_mirror
        self._auto_mirror_card: AutoMirrorCard | None = None
        self._on_toast = on_toast
        self._devices: list[DeviceRecord] = []
        self._wifi_targets: list[tuple[str, str]] = []
        self._import_cancel: threading.Event | None = None
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._importing = self._mirroring = self._destroyed = False

        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        switcher_bar = _box(True, 0, 8, 12)
        switcher_bar.pack_start(Gtk.StackSwitcher(stack=self._stack, halign=Gtk.Align.CENTER), True, False, 0)
        self._browser_tab = ArchiveBrowserTab(
            archive_browser, registry, bridge=bridge, on_toast=on_toast,
            on_mirror_clicked=self._on_mirror_clicked, on_changed=self._on_browser_changed,
        )
        self._dedup_tab = DedupTab(ledger, registry=self._registry, on_toast=on_toast, on_changed=self.refresh_data, profiles=self._profiles)
        self._stack.add_titled(self._browser_tab, "browser", _("Arşiv Gezgini"))
        self._stack.add_titled(self._dedup_tab, "dedup", _("Tekilleştirme"))
        self._stack.add_titled(self._build_import_tab(), "import", _("Arşiv İşlemleri"))

        self.pack_start(switcher_bar, False, False, 0)
        self.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        self.pack_start(self._stack, True, True, 0)
        self.connect("destroy", self._on_destroy)
        self.refresh_data()

    def _build_import_tab(self) -> Gtk.ScrolledWindow:
        tab = _box(False, 12, 14, 16)
        import_card = _box(False, 10, 12, 12)
        import_card.pack_start(_bold(_("Dağınık Eski Telefon Yedeklerini İçe Aktar"), xalign=0.0), False, False, 0)
        import_card.pack_start(_dim(_("Mevcut arşivdeki SHA-256 kopyaları otomatik atlanır; yeni dosyalar tarih ve kategoriye göre düzenlenir."), xalign=0.0, wrap=True), False, False, 0)

        src_row, dev_row = _box(True, 8), _box(True, 8)
        self._import_dir_entry = Gtk.Entry(editable=False, placeholder_text=_("Kaynak klasör seçilmedi..."))
        src_row.pack_start(Gtk.Label(label=_("Kaynak Klasör:")), False, False, 0)
        src_row.pack_start(self._import_dir_entry, True, True, 0)
        src_row.pack_start(_btn(_("Klasör Seç..."), lambda _b: self._on_pick_import_dir(), icon="folder-open-symbolic"), False, False, 0)
        self._import_dev_combo = Gtk.ComboBoxText()
        dev_row.pack_start(Gtk.Label(label=_("Hedef Cihaz:")), False, False, 0)
        dev_row.pack_start(self._import_dev_combo, True, True, 0)
        self._move_check = Gtk.CheckButton(label=_("Dosyaları Taşı (Kopyalayıp Kaynağı Sil)"))
        self._move_check.set_active(False)

        actions = _box(True, 8)
        self._preview_btn = _btn(_("Önizle (Kuru Çalıştırma)"), lambda _b: self._start_import(True), icon="edit-find-symbolic")
        self._import_btn = _btn(_("İçe Aktarmayı Başlat"), lambda _b: self._start_import(False), icon="document-save-symbolic")
        self._cancel_btn = _btn(_("İptal"), lambda _b: self._cancel_import(), icon="process-stop-symbolic", sensitive=False)
        for w in (self._preview_btn, self._import_btn, self._cancel_btn):
            actions.pack_start(w, False, False, 0)

        self._import_progress = Gtk.ProgressBar(show_text=True)
        self._import_progress.get_style_context().add_class("paron-storage")
        self._import_status_lbl = _dim(_("Hazır"), xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        self._import_summary_lbl = _dim("", xalign=0.0, wrap=True)
        for w in (src_row, dev_row, self._move_check, actions, self._import_progress, self._import_status_lbl, self._import_summary_lbl):
            import_card.pack_start(w, False, False, 0)
        tab.pack_start(_frame_wrap(import_card), False, False, 0)

        if self._auto_mirror is not None:
            self._auto_mirror_card = AutoMirrorCard(
                self._auto_mirror, on_toast=self._on_toast, on_changed=self._refresh_mirror_bar,
            )
            tab.pack_start(self._auto_mirror_card, False, False, 0)

        self._ops_cards = ArchiveOpsCards(
            self._ledger._db, self._profiles, on_toast=self._on_toast, on_changed=self._on_ops_changed,
        )
        tab.pack_start(self._ops_cards, False, False, 0)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(tab)
        return scrolled

    def update_snapshot(self, snapshot: DeviceSnapshot) -> None:
        """Bağlı Wi-Fi cihaz listesini güncelleyip Arşiv Gezgini sekmesine iletir."""
        targets = [(k, c.device.display_name) for c in snapshot.trusted_connected if (k := next(
            (i.value.strip() for s in (c.detected.identities, c.device.identities) for i in s if i.kind == "kdeconnect_id" and i.value.strip()), ""
        ))]
        if targets != self._wifi_targets:
            self._wifi_targets = targets
            self._browser_tab.update_wifi_targets(targets)

    def _on_browser_changed(self) -> None:
        if not self._destroyed:
            self._refresh_import_devices()
            self._ops_cards.refresh_devices(self._devices)
            self._dedup_tab.refresh_scopes()
            self._maybe_notify_mirror()

    def _on_ops_changed(self) -> None:
        self.refresh_data()
        self._maybe_notify_mirror()

    def _maybe_notify_mirror(self) -> None:
        if not self._destroyed and self._auto_mirror is not None:
            self._auto_mirror.notify_backup_completed()

    def _refresh_import_devices(self) -> None:
        self._devices = self._registry.list_trusted_devices()
        prev = self._import_dev_combo.get_active_id() or "__legacy__"
        self._import_dev_combo.remove_all()
        self._import_dev_combo.append("__legacy__", _("Eski Arşiv (İçe Aktarılan)"))
        for dev in self._devices:
            if not _is_legacy_archive(dev):
                self._import_dev_combo.append(dev.id, dev.display_name)
        if not self._import_dev_combo.set_active_id(prev):
            self._import_dev_combo.set_active_id("__legacy__")

    def refresh_mirror_state(self) -> None:
        """Otomatik aynalama kartı ve Arşiv Gezgini alt çubuğunun durumunu yeniler."""
        if self._destroyed:
            return
        if self._auto_mirror_card is not None:
            self._auto_mirror_card.refresh()
        self._refresh_mirror_bar()

    def _refresh_mirror_bar(self) -> None:
        if self._destroyed or self._auto_mirror is None or self._mirroring:
            return
        enabled = [t for t in self._auto_mirror.load_config().targets if t.enabled]
        if self._auto_mirror.is_running():
            self._browser_tab.set_mirror_state(True, _("Aynalanıyor... ({n} hedef)").format(n=len(enabled)))
            return
        if not enabled:
            self._browser_tab.set_mirror_state(False, _("Arşivi harici USB disk veya bağlı NAS klasörüne artımlı kopyalayın."))
            return
        errs = sum(1 for t in enabled if t.last_status == "error")
        unavail = sum(1 for t in enabled if t.last_status == "unavailable")
        ok = sum(1 for t in enabled if t.last_status == "ok")
        if errs:
            detail = _("{n} hata").format(n=errs)
        elif unavail:
            detail = _("{n} erişilemiyor").format(n=unavail)
        elif ok == len(enabled):
            detail = _("tümü güncel ✓")
        elif ok > 0:
            detail = _("{ok}/{n} güncel").format(ok=ok, n=len(enabled))
        else:
            detail = _("henüz aynalanmadı")
        self._browser_tab.set_mirror_state(False, _("{n} ayna hedefi • {detail}").format(n=len(enabled), detail=detail))

    def refresh_data(self) -> None:
        """Cihaz listelerini, depolama özetini ve arşiv sonuçlarını yeniler."""
        if self._destroyed:
            return
        self._refresh_import_devices()
        self._ops_cards.refresh_devices(self._devices)
        self._dedup_tab.refresh_scopes()
        self._browser_tab.refresh_data()
        self.refresh_mirror_state()

    def _choose_folder(self, title: str, on_selected: Callable[[str], None]) -> None:
        parent = self.get_toplevel()
        chooser = Gtk.FileChooserNative.new(
            title, parent if isinstance(parent, Gtk.Window) else None, Gtk.FileChooserAction.SELECT_FOLDER, _("Seç"), _("İptal")
        )
        chooser.set_modal(True)
        self._file_chooser = chooser
        chooser.connect("response", self._on_folder_response, on_selected)
        chooser.show()

    def _on_folder_response(self, chooser: Gtk.FileChooserNative, response: int, on_selected: Callable[[str], None]) -> None:
        path = chooser.get_filename() if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK) else None
        chooser.destroy()
        self._file_chooser = None
        if path:
            on_selected(path)

    def _on_mirror_clicked(self) -> None:
        if self._mirroring:
            return
        if self._auto_mirror is not None:
            enabled = [t for t in self._auto_mirror.load_config().targets if t.enabled]
            if enabled:
                if self._auto_mirror.is_running():
                    return
                if self._auto_mirror.trigger_sync(reason="manual"):
                    self._browser_tab.set_mirror_state(True, _("Aynalanıyor... ({n} hedef)").format(n=len(enabled)))
                return
        self._choose_folder(_("Harici Disk veya NAS Hedef Klasörü Seçin"), self._start_mirror)

    def _start_mirror(self, target: str) -> None:
        if self._mirroring:
            return
        ps = getattr(self._importer, "_profile_service", None)
        root = Path(ps.get_default_profile().backup_root).expanduser() if ps is not None else Path.home() / "ParonArsiv"
        if not root.is_dir():
            self._notify(_("Kaynak arşiv dizini henüz yok: {path}").format(path=root))
            return
        self._mirroring = True
        self._browser_tab.set_mirror_state(True, _("Aynalama başlatılıyor..."))
        threading.Thread(target=self._mirror_worker, args=(root, Path(target)), name="paron-mirror", daemon=True).start()

    def _mirror_worker(self, src_root: Path, dst_dir: Path) -> None:
        try:
            summary = self._browser.mirror_archive(
                src_root, dst_dir,
                on_progress=lambda d, t, r: GLib.idle_add(self._set_mirror_text, _("Aynalanıyor {d}/{t}: {f}").format(d=d, t=t, f=r)),
            )
            GLib.idle_add(self._on_mirror_done, summary, None)
        except Exception as exc:
            GLib.idle_add(self._on_mirror_done, None, str(exc))

    def _set_mirror_text(self, text: str) -> bool:
        if not self._destroyed:
            self._browser_tab.set_mirror_state(True, text)
        return GLib.SOURCE_REMOVE

    def _on_mirror_done(self, summary: MirrorSummary | None, error: str | None) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        self._mirroring = False
        if error or summary is None:
            self._browser_tab.set_mirror_state(False, _("Aynalama hatası"))
            self._notify(_("Aynalama başarısız: {err}").format(err=error))
            return GLib.SOURCE_REMOVE
        msg = _("Aynalama tamamlandı: {copied} kopyalandı ({size}), {skip} atlandı.").format(
            copied=summary.copied_count, size=_fmt_bytes(summary.bytes_copied), skip=summary.skipped_count
        )
        self._browser_tab.set_mirror_state(False, msg)
        self._notify(msg)
        return GLib.SOURCE_REMOVE

    def _on_pick_import_dir(self) -> None:
        self._choose_folder(_("Eski Arşiv Klasörünü Seçin"), self._import_dir_entry.set_text)

    def _set_import_busy(self, busy: bool) -> None:
        self._importing = busy
        self._preview_btn.set_sensitive(not busy)
        self._import_btn.set_sensitive(not busy)
        self._cancel_btn.set_sensitive(busy)

    def _start_import(self, dry_run: bool) -> None:
        if self._importing:
            return
        if not (src := self._import_dir_entry.get_text().strip()):
            self._notify(_("Lütfen önce içe aktarılacak klasörü seçin."))
            return
        dev_id = self._import_dev_combo.get_active_id() or "__legacy__"
        target_dev = next((d for d in self._devices if d.id == dev_id), None)
        move_files = self._move_check.get_active() and not dry_run
        self._import_cancel = threading.Event()
        self._set_import_busy(True)
        self._import_progress.set_fraction(0)
        self._import_progress.set_text("0%")
        self._import_status_lbl.set_text(_("Önizleme çalıştırılıyor...") if dry_run else _("İçe aktarılıyor..."))
        threading.Thread(
            target=self._import_worker, args=(Path(src), target_dev, dry_run, move_files, self._import_cancel),
            name="paron-legacy-import", daemon=True,
        ).start()

    def _cancel_import(self) -> None:
        if self._import_cancel is not None:
            self._import_cancel.set()
            self._import_status_lbl.set_text(_("İptal ediliyor..."))

    def _import_worker(self, src: Path, target_dev: DeviceRecord | None, dry_run: bool, move_files: bool, cancel_ev: threading.Event) -> None:
        try:
            dev = target_dev or self._importer.ensure_legacy_device()
            summary = self._importer.import_folder(
                src, dev, dry_run=dry_run, move_files=move_files, cancel_event=cancel_ev,
                on_progress=lambda p: GLib.idle_add(self._on_import_progress, p),
            )
            GLib.idle_add(self._on_import_done, summary, None)
        except Exception as exc:
            GLib.idle_add(self._on_import_done, None, str(exc))

    def _on_import_progress(self, p: LegacyImportProgress) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        frac = (p.scanned / p.total) if p.total > 0 else 1.0
        self._import_progress.set_fraction(min(1.0, max(0.0, frac)))
        self._import_progress.set_text(f"{int(frac * 100)}%")
        self._import_status_lbl.set_text(_("{s}/{t} taranıyor • Yeni: {imp} • Kopya atlandı: {dup}").format(
            s=p.scanned, t=p.total, imp=p.imported, dup=p.duplicates_skipped
        ))
        return GLib.SOURCE_REMOVE

    def _on_import_done(self, summary: LegacyImportSummary | None, error: str | None) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        self._set_import_busy(False)
        if error or summary is None:
            self._import_status_lbl.set_text(_("İçe aktarma hatası"))
            self._notify(_("İçe aktarma başarısız: {err}").format(err=error))
            return GLib.SOURCE_REMOVE
        mode_lbl = _("Önizleme") if summary.dry_run else _("İçe aktarma")
        msg = _("{mode} ({status}): {imp} yeni ({b_imp}), {dup} kopya atlandı ({b_sav} tasarruf), {err} hata.").format(
            mode=mode_lbl, status=summary.status, imp=summary.imported_count, b_imp=_fmt_bytes(summary.bytes_imported),
            dup=summary.duplicates_skipped, b_sav=_fmt_bytes(summary.bytes_saved), err=summary.error_count,
        )
        self._import_status_lbl.set_text(_("Tamamlandı"))
        self._import_summary_lbl.set_text(msg)
        self._notify(msg)
        if not summary.dry_run:
            self.refresh_data()
        return GLib.SOURCE_REMOVE

    def _notify(self, msg: str) -> None:
        if self._on_toast is not None:
            self._on_toast(msg)

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        if self._import_cancel is not None:
            self._import_cancel.set()
        if self._file_chooser is not None:
            self._file_chooser.destroy()
            self._file_chooser = None
