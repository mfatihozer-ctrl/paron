"""Seçili tanınan cihazın Ana Ekran, Yedekleme ve Cihaz Ayarları sekmelerini sunan GTK 3.0 görünümü."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from paron.core.backup_service import BackupService
from paron.core.ledger import BackupLedger
from paron.core.models import ConnectedDevice, DeviceRecord, ResolvedProfile
from paron.core.profiles import ProfileService
from paron.core.registry import DeviceRegistry
from paron.engines.adb_tools import AdbDeviceTools
from paron.engines.kdeconnect_bridge import KdeConnectBridge
from paron.engines.scrcpy_engine import ScrcpySessionManager
from paron.i18n import _
from paron.ui.backup_panel import BackupPanel
from paron.ui.home_panel import HomePanel
from paron.ui.profile_editor import ProfileEditor
from paron.ui.tools_panel import ToolsPanel


class DeviceView(Gtk.Box):
    """Tek bir tanınan cihazın 3 sekmeli çalışma alanı."""

    def __init__(
        self,
        profiles: ProfileService,
        ledger: BackupLedger,
        backup_service: BackupService,
        on_rename: Callable[[str, str], None],
        on_forget: Callable[[str], None],
        on_toast: Callable[[str], None],
        bridge: KdeConnectBridge | None = None,
        scrcpy_manager: ScrcpySessionManager | None = None,
        adb_tools: AdbDeviceTools | None = None,
        on_open_embedded_mirror: Callable[[DeviceRecord, str], None] | None = None,
        registry: DeviceRegistry | None = None,
        on_backup_completed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._bridge = bridge if bridge is not None else KdeConnectBridge()
        self._scrcpy = scrcpy_manager if scrcpy_manager is not None else ScrcpySessionManager()
        self._adb_tools = adb_tools if adb_tools is not None else AdbDeviceTools()
        self._record: DeviceRecord | None = None
        self._connected: ConnectedDevice | None = None
        self._on_backup_completed = on_backup_completed

        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        switcher_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=0,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        switcher_box.get_style_context().add_class("linked")
        self.top_bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=0,
            margin_top=0,
            margin_bottom=0,
        )
        self.top_bar.set_margin_start(12)
        self.top_bar.set_margin_end(12)
        self.top_bar.set_center_widget(switcher_box)

        theme = Gtk.IconTheme.get_default()
        mirror_icon_name = (
            "sidebar-show-right-symbolic"
            if theme is not None and theme.has_icon("sidebar-show-right-symbolic")
            else "video-display-symbolic"
        )
        mirror_btn = Gtk.ToggleButton(relief=Gtk.ReliefStyle.NONE, valign=Gtk.Align.CENTER)
        mirror_icon = Gtk.Image.new_from_icon_name(mirror_icon_name, Gtk.IconSize.BUTTON)
        mirror_icon.set_pixel_size(18)
        mirror_btn.set_image(mirror_icon)
        mirror_btn.set_always_show_image(True)
        mirror_btn.set_tooltip_text(_("Telefon Ekranını Göster / Gizle"))
        mirror_btn.set_sensitive(False)
        self.mirror_toggle_btn = mirror_btn
        self.top_bar.pack_end(self.mirror_toggle_btn, False, False, 0)

        self._tools_panel = ToolsPanel(
            profiles, self._scrcpy, self._adb_tools, on_toast=on_toast,
            on_open_embedded_mirror=on_open_embedded_mirror,
        )
        self._home_panel = HomePanel(
            self._bridge, self._adb_tools, registry, on_toast=on_toast,
            tools_panel=self._tools_panel, ledger=ledger,
        )
        self._backup_panel = BackupPanel(
            profiles, ledger, backup_service, on_toast=on_toast, bridge=self._bridge,
            adb_tools=self._adb_tools, on_backup_completed=self._on_backup_finished,
            on_connect_wireless_adb=self.open_wireless_adb_dialog,
        )
        self._profile_editor = ProfileEditor(
            profiles=profiles,
            on_toast=on_toast,
            on_profile_changed=self._on_profile_updated,
            on_rename=on_rename,
            on_forget=on_forget,
        )

        tabs = (
            ("home", self._home_panel, "go-home-symbolic", _("Ana Ekran")),
            ("backup", self._backup_panel, "document-save-symbolic", _("Yedekleme")),
            ("profile", self._profile_editor, "emblem-system-symbolic", _("Cihaz Ayarları")),
        )
        self._tab_buttons: dict[str, Gtk.RadioButton] = {}
        first_btn: Gtk.RadioButton | None = None
        for name, page, icon_name, title in tabs:
            self._stack.add_named(page, name)
            page.show()
            btn = Gtk.RadioButton(group=first_btn, draw_indicator=False)
            if first_btn is None:
                first_btn = btn
            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, halign=Gtk.Align.CENTER)
            btn_box.pack_start(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON), False, False, 0)
            btn_box.pack_start(Gtk.Label(label=title), False, False, 0)
            btn_box.show_all()
            btn.add(btn_box)
            btn.set_tooltip_text(title)
            btn.connect("toggled", self._on_tab_toggled, name)
            switcher_box.pack_start(btn, False, False, 0)
            self._tab_buttons[name] = btn
        if first_btn is not None:
            first_btn.set_active(True)
        self._stack.set_visible_child_name("home")

        self.pack_start(self.top_bar, False, False, 0)
        self.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        self.pack_start(self._stack, True, True, 0)

    def _on_tab_toggled(self, btn: Gtk.RadioButton, name: str) -> None:
        if btn.get_active():
            self._stack.set_visible_child_name(name)

    def open_wireless_adb_dialog(self) -> None:
        """Kablosuz ADB bağlantı diyaloğunu açar."""
        self._home_panel.open_wireless_adb_dialog()

    def show_device(self, record: DeviceRecord, connected: ConnectedDevice | None) -> None:
        """Seçili cihazın verilerini ve çözümlenmiş profilini arayüze yükler."""
        self._record, self._connected = record, connected
        detected = connected.detected if connected is not None else None
        self._profile_editor.set_device(record)
        self._home_panel.set_device(record, detected)
        self._backup_panel.set_device(record, detected)
        self._tools_panel.set_device(record, detected)

    def refresh_backup_history(self) -> None:
        """Yedekleme panelindeki geçmiş listesini ve özeti yeniler."""
        self._backup_panel.refresh_history()
        self._home_panel.refresh_last_backup()

    def _on_backup_finished(self) -> None:
        self._home_panel.refresh_last_backup()
        if self._on_backup_completed is not None:
            self._on_backup_completed()

    def is_backup_busy(self, device_id: str) -> bool:
        """Verilen cihaz için yedekleme panelinin meşgul olup olmadığını döner."""
        return self._backup_panel.is_busy_for(device_id)

    def _on_profile_updated(self, _resolved: ResolvedProfile) -> None:
        if self._record is not None:
            detected = self._connected.detected if self._connected is not None else None
            self._home_panel.set_device(self._record, detected)
            self._backup_panel.set_device(self._record, detected)
            self._tools_panel.set_device(self._record, detected)


__all__ = ["DeviceView"]
