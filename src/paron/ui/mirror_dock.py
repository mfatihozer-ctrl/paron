"""Paron çoklu-cihaz akıcı 3. sütun ekran yansıtma yöneticisi (GTK 3.0)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from paron import APP_ID
from paron.core.models import DetectedDevice, DeviceRecord
from paron.core.profiles import ProfileService
from paron.core.system_health import check_component
from paron.engines.embedded_scrcpy import resolve_scrcpy_server_path
from paron.i18n import _
from paron.ui.dependency_dialog import show_missing_dependency_dialog
from paron.ui.mirror_pane import MirrorPane

_TIP_NEED_ADB = _("Ekran yansıtma için yetkili ADB bağlantısı gerekli")
_TIP_CONNECT_ADB = _("Ekran yansıtma için yetkili ADB bağlantısı gerekir — Kablosuz ADB bağlamak için tıklayın")
_TIP_SHOW = _("Telefon Ekranını Göster ve Yansıtmayı Başlat")
_TIP_HIDE = _("Telefon Ekranını Gizle ve Yansıtmayı Durdur")


def _resolve_adb_serial(detected: DetectedDevice | None) -> str:
    if detected is None or not detected.adb_authorized:
        return ""
    serials = [i.value.strip() for i in detected.identities if i.kind == "adb_serial" and i.value.strip()]
    return next((s for s in serials if ":" not in s), serials[0] if serials else "")


def _apply_window_icon(win: Gtk.Window, logo_path: Path | None) -> None:
    try:
        win.set_icon_from_file(str(logo_path)) if logo_path else win.set_icon_name(APP_ID)
    except Exception:
        win.set_icon_name(APP_ID)


class MirrorDockManager:
    """Çoklu cihaz için 3. sütun `MirrorPane` havuzunu, ayrılmış pencereleri ve geçişi yönetir."""

    def __init__(
        self, profile_service: ProfileService, toggle_btn: Gtk.ToggleButton,
        get_current_device_id: Callable[[], str | None], on_toast: Callable[[str], None] | None = None,
        logo_path: Path | None = None, pane_factory: Callable[..., MirrorPane] | None = None,
        top_bar_group: Gtk.SizeGroup | None = None,
        on_connect_wireless_adb: Callable[[], None] | None = None,
    ) -> None:
        self._profiles, self._toggle_btn = profile_service, toggle_btn
        self._get_current_device_id, self._on_toast = get_current_device_id, on_toast
        self._logo_path, self._pane_factory = logo_path, (pane_factory or MirrorPane)
        self._top_bar_group = top_bar_group
        self._on_connect_wireless_adb = on_connect_wireless_adb
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE, hhomogeneous=False, vhomogeneous=False, no_show_all=True)
        self.separator = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, no_show_all=True)
        self.stack.hide(); self.separator.hide()
        self._panes: dict[str, MirrorPane] = {}
        self._user_hidden: set[str] = set()
        self._suppressed_auto: set[str] = set()
        self._device_contexts: dict[str, tuple[DeviceRecord, DetectedDevice | None]] = {}
        self._detached_windows: dict[str, Gtk.Window] = {}
        self._active_device_id: str | None = None; self._syncing_toggle = False
        self._closing_panes: list[MirrorPane] = []

    @property
    def is_syncing_toggle(self) -> bool:
        """Toggle butonu programatik güncellenirken sinyal döngüsünü engellemek için bayrak."""
        return self._syncing_toggle

    def _is_docked_active(self, device_id: str) -> bool:
        pane = self._panes.get(device_id)
        return pane is not None and pane.is_active and device_id not in self._detached_windows

    def _sync_toggle(self, *, sensitive: bool, active: bool, tooltip: str) -> None:
        self._syncing_toggle = True
        try:
            self._toggle_btn.set_sensitive(sensitive)
            self._toggle_btn.set_active(active)
            self._toggle_btn.set_tooltip_text(tooltip)
        finally:
            self._syncing_toggle = False

    def _close_detached_window(self, device_id: str, pane: MirrorPane | None) -> bool:
        if (win := self._detached_windows.pop(device_id, None)) is None:
            return False
        if pane is not None and pane.get_parent() is win:
            win.remove(pane)
        win.destroy(); return True

    def _ensure_in_stack(self, device_id: str, pane: MirrorPane) -> None:
        if pane.get_parent() is None:
            self.stack.add_named(pane, device_id)
        pane.show()

    def _redock_pane_widget(self, device_id: str, pane: MirrorPane | None) -> None:
        if self._close_detached_window(device_id, pane) and pane is not None:
            pane.set_detached_mode(False)
            self._ensure_in_stack(device_id, pane)

    def _get_or_create_pane(self, device_id: str) -> MirrorPane:
        if (pane := self._panes.get(device_id)) is not None:
            return pane
        pane = self._pane_factory(
            self._profiles, on_hide=lambda d=device_id: self._hide_device(d),
            on_detach=lambda *_a, d=device_id: self.detach(d), on_stopped=lambda d=device_id: self._on_pane_stopped(d),
            on_toast=self._on_toast, on_redock=lambda d=device_id: self.redock(d),
        )
        self._panes[device_id] = pane
        if self._top_bar_group is not None:
            self._top_bar_group.add_widget(pane.top_bar)
        self._ensure_in_stack(device_id, pane); return pane

    def _hide_device(self, device_id: str) -> None:
        self._user_hidden.add(device_id)
        if (pane := self._panes.get(device_id)) is not None:
            pane.stop_mirror(notify=False)
        self.sync_for_selected()

    def _on_pane_stopped(self, device_id: str) -> None:
        self._redock_pane_widget(device_id, self._panes.get(device_id))
        self._suppressed_auto.add(device_id)
        self.sync_for_selected()

    def set_active_device(self, device: DeviceRecord | None, detected: DetectedDevice | None) -> None:
        """Seçili cihaza geçer; yetkili ADB varsa ve gizlenmediyse yansıtmayı otomatik başlatır."""
        prev_id, new_id = self._active_device_id, (device.id if device is not None else None)
        self._active_device_id = new_id
        if prev_id is not None and prev_id != new_id:
            self.stop_for_device(prev_id, sync=False)
        if device is None:
            self.sync_for_selected(); return
        self._device_contexts[device.id] = (device, detected)
        if not (adb_serial := _resolve_adb_serial(detected)):
            self._suppressed_auto.discard(device.id)
            if self._is_docked_active(device.id):
                self.stop_for_device(device.id, sync=False)
            self.sync_for_selected(); return
        pane = self._panes.get(device.id)
        if device.id not in self._user_hidden and not (pane is not None and pane.is_active) and device.id not in self._suppressed_auto:
            self.open_mirror(device, adb_serial); return
        self.sync_for_selected()

    def open_mirror(self, device: DeviceRecord, serial: str) -> None:
        """Cihaz için yansıtma panelini oluşturur/getirir ve canlı yansıtmayı başlatır."""
        did = device.id
        self._user_hidden.discard(did); self._suppressed_auto.discard(did)
        pane = self._get_or_create_pane(did)
        if (win := self._detached_windows.get(did)) is not None:
            if not pane.is_active:
                pane.start_mirror(device, serial)
            win.present(); self.sync_for_selected(); return
        self._ensure_in_stack(did, pane)
        pane.start_mirror(device, serial)
        self.sync_for_selected()

    start_mirror = open_mirror

    def sync_for_selected(self) -> None:
        """Seçili cihazın ADB ve yansıtma durumuna göre 3. sütunu ve toggle butonunu günceller."""
        did = self._active_device_id if self._active_device_id is not None else self._get_current_device_id()
        if not did or did not in self._device_contexts:
            self.separator.hide(); self.stack.hide()
            self._sync_toggle(sensitive=False, active=False, tooltip=_TIP_NEED_ADB); return
        _device, detected = self._device_contexts[did]
        has_adb = bool(_resolve_adb_serial(detected))
        if self._is_docked_active(did) and did not in self._user_hidden:
            self._panes[did].show()
            self.stack.set_visible_child_name(did)
            self.separator.show(); self.stack.show()
            self._sync_toggle(sensitive=True, active=True, tooltip=_TIP_HIDE); return
        self.separator.hide(); self.stack.hide()
        if has_adb:
            self._sync_toggle(sensitive=True, active=False, tooltip=_TIP_SHOW)
        elif self._on_connect_wireless_adb is not None:
            self._sync_toggle(sensitive=True, active=False, tooltip=_TIP_CONNECT_ADB)
        else:
            self._sync_toggle(sensitive=False, active=False, tooltip=_TIP_NEED_ADB)

    def sync_for_device(self, _device_id: str | None) -> None:
        """Geriye dönük uyumluluk için seçili cihaz senkronizasyonunu çalıştırır."""
        self.sync_for_selected()

    def on_toggle_button(self, active: bool) -> None:
        """Sağ üst toggle butonu tıklandığında paneli ve arka plan yansıtmasını yönetir."""
        if self._syncing_toggle:
            return
        did = self._active_device_id or self._get_current_device_id()
        if not did or did not in self._device_contexts:
            self.sync_for_selected(); return
        device, detected = self._device_contexts[did]
        if not active:
            self._user_hidden.add(device.id)
            if (pane := self._panes.get(device.id)) is not None:
                pane.stop_mirror(notify=False)
                self._redock_pane_widget(device.id, pane)
            self.stack.hide(); self.separator.hide()
            self.sync_for_selected(); return
        self._user_hidden.discard(device.id); self._suppressed_auto.discard(device.id)
        if adb_serial := _resolve_adb_serial(detected):
            missing_key: str | None = None
            if not resolve_scrcpy_server_path().is_file():
                missing_key = "scrcpy"
            elif not check_component("gstreamer").available:
                missing_key = "gstreamer"
            if missing_key is not None:
                self.sync_for_selected()
                top = self._toggle_btn.get_toplevel()
                show_missing_dependency_dialog(
                    top if isinstance(top, Gtk.Window) else None,
                    missing_key,
                    on_toast=self._on_toast,
                )
                return
            self.open_mirror(device, adb_serial); return
        self.sync_for_selected()
        if self._on_connect_wireless_adb is not None:
            self._on_connect_wireless_adb()
        elif self._on_toast is not None:
            self._on_toast(_TIP_NEED_ADB)

    def detach(self, device_id: str) -> None:
        """Belirtilen cihazın yansıtma panelini akışı kesmeden bağımsız pencereye ayırır."""
        if (pane := self._panes.get(device_id)) is None:
            return
        if (existing := self._detached_windows.get(device_id)) is not None:
            existing.present(); return
        if pane.get_parent() is self.stack:
            self.stack.remove(pane)
        win = Gtk.Window(title=f"Paron — {pane.device_name}")
        win.set_default_size(330, 810); _apply_window_icon(win, self._logo_path)
        win.add(pane); pane.set_detached_mode(True); pane.show()
        win.connect("delete-event", lambda *_a, d=device_id: (self.redock(d), True)[1])
        self._detached_windows[device_id] = win
        win.show_all(); self.sync_for_selected()

    def redock(self, device_id: str) -> None:
        """Ayrılmış penceredeki paneli akışı kesmeden 3. sütuna geri birleştirir."""
        self._redock_pane_widget(device_id, self._panes.get(device_id))
        self._user_hidden.discard(device_id); self._suppressed_auto.discard(device_id)
        self.sync_for_selected()

    def _dispose_pane(self, device_id: str, *, close_detached: bool) -> None:
        pane = self._panes.pop(device_id, None)
        if pane is not None:
            pane.stop_mirror(notify=False)
        if close_detached:
            self._close_detached_window(device_id, pane)
        if pane is not None:
            self._closing_panes.append(pane)
            if pane.get_parent() is self.stack:
                self.stack.remove(pane)
            pane.destroy()

    def stop_for_device(self, device_id: str, *, sync: bool = True) -> None:
        """Gömülü yansıtmayı durdurup temizler; ayrılmış penceredeki oturuma dokunmaz."""
        if device_id in self._detached_windows:
            return
        self._dispose_pane(device_id, close_detached=False)
        if sync:
            self.sync_for_selected()

    def stop_device(self, device_id: str, *, sync: bool = True) -> None:
        """Belirtilen cihazın yansıtma oturumunu ve varsa ayrılmış penceresini durdurup temizler."""
        self._dispose_pane(device_id, close_detached=True)
        self._user_hidden.discard(device_id); self._suppressed_auto.discard(device_id)
        self._device_contexts.pop(device_id, None)
        if sync:
            self.sync_for_selected()

    def stop_all(self) -> None:
        """Tüm cihazların aktif yansıtma oturumlarını ve ayrılmış pencerelerini temizce kapatır."""
        for did in list(self._panes.keys()): self.stop_device(did, sync=False)
        for did in list(self._detached_windows.keys()): self._close_detached_window(did, None)
        self._user_hidden.clear(); self._suppressed_auto.clear(); self._device_contexts.clear()
        self._active_device_id = None; self.sync_for_selected()

    def shutdown_all(self, timeout: float = 2.0) -> None:
        """Tüm yansıtma panellerini durdurur, pencereleri kapatır ve temizlik thread'lerini bekler."""
        panes = list(self._panes.items())
        wait_panes = [p for _, p in panes] + self._closing_panes
        for did, pane in panes:
            pane.stop_mirror(notify=False); self._close_detached_window(did, pane)
            if pane.get_parent() is self.stack: self.stack.remove(pane)
            pane.destroy()
        for did in list(self._detached_windows.keys()): self._close_detached_window(did, None)
        self._panes.clear(); self._closing_panes.clear()
        self._user_hidden.clear(); self._suppressed_auto.clear(); self._device_contexts.clear()
        self._active_device_id = None; self.sync_for_selected()
        deadline = time.monotonic() + max(0.0, timeout)
        for pane in wait_panes:
            if (rem := deadline - time.monotonic()) <= 0: break
            if callable(wait_fn := getattr(pane, "wait_for_cleanup", None)): wait_fn(timeout=rem)


__all__ = ["MirrorDockManager"]
