"""Paron tek-örnek GTK 3.0 uygulama yaşam döngüsü ve servis orkestrasyonu."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from paron import APP_ID, APP_NAME
from paron.core import (
    AppPaths, ArchiveBrowser, BackupLedger, BackupService, ConnectedDevice,
    Database, DetectedDevice, DeviceRecord, DeviceRegistry, DeviceSnapshot, LegacyImporter, ProfileService, resolve_tray_icon_path,
)
from paron.core.archive_browser import migrate_device_archive_folder
from paron.core.auto_mirror import AutoMirrorCoordinator
from paron.engines import (
    AdbDeviceTools, CompositeDeviceDetector, KdeConnectBridge, ScrcpySessionManager,
    StatusNotifierTray, UsbDeviceDetector, ensure_wayland_app_desktop,
)
from paron.engines.wireless_adb import auto_reconnect_wireless
from paron.i18n import _, setup_i18n
from paron.ui.window import ParonWindow

logger = logging.getLogger(__name__)


def _parse_cli_args(args: Sequence[str]) -> tuple[bool, list[str]]:
    minimized, files, in_send = False, [], False
    for raw in args[1:]:
        if raw == "--minimized": minimized, in_send = True, False
        elif raw == "--send": in_send = True
        elif raw.startswith("--send="):
            in_send = False
            if val := raw.split("=", 1)[1].strip(): files.append(val)
        elif raw.startswith("--"): in_send = False
        elif in_send and raw.strip(): files.append(raw.strip())
    return minimized, files


def _extract_kde_id(conn: ConnectedDevice) -> str:
    for src in (conn.detected.identities, conn.device.identities):
        for ident in src:
            if ident.kind == "kdeconnect_id" and ident.value.strip(): return ident.value.strip()
    return ""


class ParonApplication(Gtk.Application):
    """Pardus 25 native tek örnekli GTK 3.0 Paron uygulaması."""

    def __init__(self, start_minimized: bool = False, paths: AppPaths | None = None, send_files: Sequence[str] | None = None) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self._cli_start_minimized = start_minimized
        self._paths = paths or AppPaths.from_env()
        self._pending_send_files: list[str] = [str(item) for item in (send_files or ()) if str(item).strip()]
        self._db: Database | None = None
        self._profiles: ProfileService | None = None
        self._ledger: BackupLedger | None = None
        self._backup_service: BackupService | None = None
        self._archive_browser: ArchiveBrowser | None = None
        self._legacy_importer: LegacyImporter | None = None
        self._auto_mirror: AutoMirrorCoordinator | None = None
        self._registry: DeviceRegistry | None = None
        self._bridge = KdeConnectBridge()
        self._scrcpy = ScrcpySessionManager()
        self._adb_tools = AdbDeviceTools()
        self._detector: CompositeDeviceDetector | None = None
        self._tray: StatusNotifierTray | None = None
        self._window: ParonWindow | None = None
        self._last_detected: list[DetectedDevice] = []
        self._snapshot: DeviceSnapshot = DeviceSnapshot()
        self._known_connected_ids: set[str] = set()
        self._known_wifi_ids: set[str] = set()
        self._initial_scan_done = self._holding = self._quitting = self._cleaned_up = self._adb_reconnect_running = False
        self._adb_reconnect_lock = threading.Lock()
        self._last_adb_reconnect_at: float | None = None

    def _req(self, val: object, name: str) -> object:
        assert val is not None, f"{name} henüz başlatılmadı."; return val

    @property
    def db(self) -> Database: return self._req(self._db, "Database")  # type: ignore[return-value]
    @property
    def profiles(self) -> ProfileService: return self._req(self._profiles, "ProfileService")  # type: ignore[return-value]
    @property
    def registry(self) -> DeviceRegistry: return self._req(self._registry, "DeviceRegistry")  # type: ignore[return-value]
    @property
    def ledger(self) -> BackupLedger: return self._req(self._ledger, "BackupLedger")  # type: ignore[return-value]
    @property
    def backup_service(self) -> BackupService: return self._req(self._backup_service, "BackupService")  # type: ignore[return-value]
    @property
    def auto_mirror(self) -> AutoMirrorCoordinator: return self._req(self._auto_mirror, "AutoMirrorCoordinator")  # type: ignore[return-value]
    @property
    def bridge(self) -> KdeConnectBridge: return self._bridge
    @property
    def snapshot(self) -> DeviceSnapshot: return self._snapshot

    def do_startup(self) -> None:
        try:
            GLib.set_prgname("org.paron.App")
            ensure_wayland_app_desktop()
        except Exception:
            logger.debug("Wayland masaüstü kaydı güncellenemedi.", exc_info=True)
        Gtk.Application.do_startup(self)
        self._paths.ensure_dirs()
        self._db = Database(self._paths.db_path)
        self._profiles = ProfileService(self._db, default_backup_root=self._paths.default_backup_root)
        self._ledger = BackupLedger(self._db)
        self._backup_service = BackupService(self._db, self._profiles, self._ledger)
        self._registry = DeviceRegistry(self._db)
        self._archive_browser = ArchiveBrowser(self._db, self._ledger)
        self._legacy_importer = LegacyImporter(self._db, self._profiles, self._ledger, self._registry)
        self._auto_mirror = AutoMirrorCoordinator(
            self._db, self._profiles,
            on_event=self._on_auto_mirror_event,
            on_state_changed=self._on_auto_mirror_state_changed,
        )
        self._auto_mirror.start_scheduler()

        setup_i18n(language=self._profiles.get_app_preferences().language)
        self._register_local_icon_theme()
        self._setup_actions()

        self._tray = StatusNotifierTray(
            app_id=APP_ID, on_show=lambda: GLib.idle_add(self._present_window),
            on_quit=lambda: GLib.idle_add(self.quit_application),
            on_select_device=lambda dev_id: GLib.idle_add(self._select_and_present_device, dev_id),
            icon_name=APP_ID, icon_path=resolve_tray_icon_path(),
        )
        self._tray.start()

        self._detector = CompositeDeviceDetector(UsbDeviceDetector(), self._bridge)
        self._detector.start(self._on_detector_change_thread)
        self.trigger_rescan(notify=False)
        self._try_wireless_adb_reconnect()

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        minimized, files = _parse_cli_args(command_line.get_arguments())
        if minimized and not self._initial_scan_done: self._cli_start_minimized = True
        if files: self._pending_send_files.extend(files) if self._initial_scan_done else setattr(self, "_pending_send_files", files)
        self.activate()
        if files and self._initial_scan_done: self._process_pending_sends()
        return 0

    def do_activate(self) -> None:
        first_creation = self._window is None
        if self._window is None:
            self._window = ParonWindow(
                self, self.ledger, self.backup_service,
                self._req(self._archive_browser, "ArchiveBrowser"),  # type: ignore[arg-type]
                self._req(self._legacy_importer, "LegacyImporter"),  # type: ignore[arg-type]
                bridge=self._bridge, scrcpy_manager=self._scrcpy, adb_tools=self._adb_tools,
            )
            self._window.update_snapshot(self._snapshot)
        if not first_creation:
            self._window.show(); self._window.deiconify(); self._window.present()
            return

        want_minimized = self._cli_start_minimized and not self._pending_send_files
        if want_minimized and self._tray is not None and self._tray.available:
            if not self._holding:
                self.hold(); self._holding = True
            self._window.hide()
        else:
            self._window.show_all(); self._window.deiconify(); self._window.present()

    def do_shutdown(self) -> None:
        self._cleanup_services()
        Gtk.Application.do_shutdown(self)

    def _setup_actions(self) -> None:
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda _a, _p: self.quit_application())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Primary>q"])

    def _register_local_icon_theme(self) -> None:
        local_icons = Path(__file__).resolve().parents[3] / "data" / "icons"
        if local_icons.is_dir():
            try:
                if (theme := Gtk.IconTheme.get_default()) is not None:
                    theme.append_search_path(str(local_icons))
            except Exception:
                logger.debug("Yerel ikon arama yolu eklenemedi.", exc_info=True)

    def _on_detector_change_thread(self, detected: list[DetectedDevice]) -> None:
        GLib.idle_add(self._apply_detected_devices, detected, True)

    def trigger_rescan(self, notify: bool = False) -> None:
        """Cihaz taramasını arka plan thread'inde başlatır ve sonucu ana thread'e uygular."""
        if (detector := self._detector) is None:
            return
        self._try_wireless_adb_reconnect()
        threading.Thread(
            target=lambda: GLib.idle_add(self._apply_detected_devices, detector.scan_once(), notify),
            name="paron-rescan", daemon=True,
        ).start()

    def _collect_wireless_endpoints(self) -> list[str]:
        endpoints: list[str] = []
        seen: set[str] = set()
        def _add(ep: str) -> None:
            if ep and ep not in seen: seen.add(ep); endpoints.append(ep)
        if self._registry is not None:
            for dev in self._registry.list_trusted_devices():
                for ident in dev.identities:
                    val = ident.value.strip()
                    if ident.kind == "adb_serial" and ":" in val:
                        _add(val)
                        if host := val.rpartition(":")[0]: _add(f"{host}:5555")
        for raw_ip in self._bridge.get_custom_device_ips():
            if ip := raw_ip.strip():
                _add(f"[{ip}]:5555" if ":" in ip and not ip.startswith("[") else (ip if ":" in ip else f"{ip}:5555"))
        return endpoints

    def _try_wireless_adb_reconnect(self, force: bool = False) -> None:
        now = time.monotonic()
        with self._adb_reconnect_lock:
            if self._quitting or self._registry is None or self._detector is None or self._adb_reconnect_running: return
            if not force and self._last_adb_reconnect_at is not None and (now - self._last_adb_reconnect_at) < 15.0: return
            self._last_adb_reconnect_at = now; self._adb_reconnect_running = True
        endpoints = self._collect_wireless_endpoints()
        def _worker() -> None:
            try:
                if auto_reconnect_wireless(endpoints) and not self._quitting and (det := self._detector) is not None:
                    GLib.idle_add(self._apply_detected_devices, det.scan_once(), self._initial_scan_done)
            finally:
                with self._adb_reconnect_lock: self._adb_reconnect_running = False
        threading.Thread(target=_worker, name="paron-adb-reconnect", daemon=True).start()

    def _apply_detected_devices(self, detected: list[DetectedDevice], notify: bool) -> bool:
        if self._quitting or self._registry is None or self._profiles is None: return GLib.SOURCE_REMOVE
        self._last_detected = list(detected)
        snapshot = self._registry.classify_detected(detected); self._snapshot = snapshot

        current_ids = {conn.device.id for conn in snapshot.trusted_connected}
        wifi_ids = {c.device.id for c in snapshot.trusted_connected if "wifi" in c.detected.channels}
        need_adb = any(c.device.id not in self._known_wifi_ids and "wifi" in c.detected.channels and "adb" not in c.detected.channels for c in snapshot.trusted_connected)
        if notify and self._initial_scan_done and self._profiles.get_app_preferences().notifications_enabled:
            for conn in snapshot.trusted_connected:
                if conn.device.id not in self._known_connected_ids:
                    self._send_device_notification(conn.device.display_name, conn.device.id)

        self._known_connected_ids, self._known_wifi_ids, self._initial_scan_done = current_ids, wifi_ids, True
        if self._tray is not None:
            self._tray.update_state(snapshot.connected_count, [(c.device.id, c.device.display_name) for c in snapshot.trusted_connected])
        if self._window is not None: self._window.update_snapshot(snapshot)
        if need_adb: self._try_wireless_adb_reconnect(force=True)
        if self._pending_send_files: self._process_pending_sends()
        return GLib.SOURCE_REMOVE

    def _process_pending_sends(self) -> None:
        if not self._pending_send_files: return
        files = list(self._pending_send_files); self._pending_send_files.clear()
        selected_id = self._window.selected_device_id if self._window is not None else None
        candidates = [(c, kid) for c in self._snapshot.trusted_connected if (kid := _extract_kde_id(c))]
        target = next((c for c in candidates if c[0].device.id == selected_id), candidates[0] if candidates else None)
        if target is None:
            msg = _("Dosya gönderilemedi: Wi-Fi (KDE Connect) ile bağlı tanınan bir cihaz bulunamadı.")
        else:
            conn, kde_id = target
            sent = sum(1 for item in files if self._bridge.share_file(kde_id, item))
            name = conn.device.display_name
            msg = (
                _("{count} dosya '{name}' cihazına gönderildi.").format(count=sent, name=name) if sent == len(files)
                else _("{sent}/{total} dosya '{name}' cihazına gönderildi.").format(sent=sent, total=len(files), name=name) if sent > 0
                else _("'{name}' cihazına dosya gönderimi başarısız oldu.").format(name=name)
            )

        if self._window is not None:
            self._window.show_toast(msg)

    def _reclassify_last(self) -> None:
        self._apply_detected_devices(self._last_detected, notify=False)

    def _send_device_notification(self, display_name: str, device_id: str) -> None:
        try:
            notif = Gio.Notification.new(APP_NAME)
            notif.set_body(_("{name} bağlandı ve hazır.").format(name=display_name))
            self.send_notification(f"paron-device-{device_id}", notif)
        except Exception:
            logger.debug("Masaüstü bildirimi gönderilemedi.", exc_info=True)

    def _present_window(self) -> bool:
        if self._window is None: self._cli_start_minimized = False; self.do_activate()
        if self._window is not None: self._window.show(); self._window.deiconify(); self._window.present()
        return GLib.SOURCE_REMOVE

    def _select_and_present_device(self, device_id: str) -> bool:
        self._present_window()
        if self._window is not None: self._window.select_device(device_id)
        return GLib.SOURCE_REMOVE

    def on_window_delete_event(self, window: Gtk.Window, _event: Gdk.Event) -> bool:
        """Pencere kapatıldığında tepsi tercihine göre gizler veya uygulamadan çıkar."""
        if self._quitting: return False
        prefs = self.profiles.get_app_preferences()
        if prefs.close_to_tray and self._tray is not None and self._tray.available:
            if not self._holding: self.hold(); self._holding = True
            window.hide(); return True
        self.quit_application(); return True

    def on_preferences_updated(self) -> None:
        """Tercihler güncellendiğinde tepsi durumunu yeniler."""
        if self._tray is not None:
            self._tray.update_state(self._snapshot.connected_count, [(c.device.id, c.device.display_name) for c in self._snapshot.trusted_connected])

    def pair_device(self, detected: DetectedDevice, display_name: str) -> DeviceRecord | None:
        """Misafir cihazı eşleştirip anlık görüntüyü günceller."""
        record = self.registry.pair_device(detected, display_name=display_name)
        self._known_connected_ids.add(record.id); self._reclassify_last(); return record

    def attach_device_identities(self, device_id: str, detected: DetectedDevice) -> DeviceRecord | None:
        """Algılanan kanal kimliklerini mevcut tanınan cihaza bağlayıp görüntüyü yeniler."""
        record: DeviceRecord | None = None
        for ident in detected.identities: record = self.registry.attach_identity(device_id, ident)
        self._known_connected_ids.add(device_id); self._reclassify_last(); return record

    def rename_device(self, device_id: str, new_name: str) -> bool:
        """Tanınan cihazın adını güncelleyip arşiv klasörü ile anlık görüntüyü yeniler."""
        old_record = self.registry.get_device(device_id)
        try:
            self.registry.rename_device(device_id, new_name)
        except ValueError as exc:
            if self._window is not None:
                self._window.show_toast(str(exc))
            return False
        if old_record is not None:
            try:
                profile = self.profiles.get_effective_profile(device_id).settings
                migrate_device_archive_folder(
                    self.db, profile.backup_root, device_id, old_record.display_name, new_name,
                )
            except OSError as exc:
                logger.warning("Cihaz arşiv klasörü taşınamadı (%s): %s", device_id, exc)
                if self._window is not None:
                    self._window.show_toast(
                        _("Cihaz adı güncellendi ancak arşiv klasörü taşınamadı: {err}").format(err=exc)
                    )
        self._reclassify_last()
        if self._window is not None and (archive_view := getattr(self._window, "_archive_view", None)) is not None:
            archive_view.refresh_data()
        return True

    def forget_device(self, device_id: str) -> bool:
        """Cihazı tanınanlar listesinden kaldırıp anlık görüntüyü yeniler."""
        if removed := self.registry.forget_device(device_id):
            self._known_connected_ids.discard(device_id); self._known_wifi_ids.discard(device_id); self._reclassify_last()
        return removed

    def quit_application(self) -> bool:
        """Tüm servisleri güvenle durdurup uygulamadan çıkar."""
        if self._quitting: return GLib.SOURCE_REMOVE
        self._quitting = True; self._cleanup_services()
        if self._holding: self.release(); self._holding = False
        self.quit(); return GLib.SOURCE_REMOVE

    def _on_auto_mirror_event(self, message: str) -> None:
        if not self._quitting and message:
            GLib.idle_add(self._deliver_mirror_toast, message)

    def _deliver_mirror_toast(self, message: str) -> bool:
        if not self._quitting and self._window is not None:
            self._window.show_toast(message)
        return GLib.SOURCE_REMOVE

    def _on_auto_mirror_state_changed(self) -> None:
        if not self._quitting:
            GLib.idle_add(self._deliver_mirror_state)

    def _deliver_mirror_state(self) -> bool:
        if not self._quitting and self._window is not None:
            self._window.refresh_auto_mirror()
        return GLib.SOURCE_REMOVE

    def _cleanup_services(self) -> None:
        if self._cleaned_up: return
        self._cleaned_up = True
        if (win := self._window) is not None:
            for obj, meth, kw in ((getattr(win, "_auto_backup", None), "cancel_all", {"wait": True, "timeout": 2.0}),
                                  (getattr(win, "_mirror_dock", None), "shutdown_all", {"timeout": 2.0})):
                if obj is not None and callable(fn := getattr(obj, meth, None)):
                    try: fn(**kw)
                    except Exception: logger.debug("Kapanış temizliği (%s) sırasında hata yoksayıldı.", meth, exc_info=True)
        for svc, attr in ((self._window, "stop_mirror_if_running"), (self._scrcpy, "stop_all"),
                          (self._auto_mirror, "stop"), (self._detector, "stop"), (self._bridge, "stop_monitoring"), (self._tray, "stop"), (self._db, "close")):
            if svc is not None:
                try: getattr(svc, attr)()
                except Exception: logger.debug("Servis kapatılırken hata yoksayıldı.", exc_info=True)
