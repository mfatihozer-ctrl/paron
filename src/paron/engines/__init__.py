"""Paron motor katmanı soyut sözleşmeleri ve sistem adaptörleri."""

from __future__ import annotations

from paron.engines.adb_tools import (
    AdbDeviceTools,
    BatteryHealthInfo,
    DeviceStorageInfo,
    InstalledApp,
)
from paron.engines.adb_transfer import AdbTransferEngine, parse_adb_file_listing
from paron.engines.base import (
    BridgeDeviceInfo,
    BridgeEngine,
    DeviceDetector,
    RemoteFileEntry,
    TransferEngine,
    TrayController,
)
from paron.engines.composite_detector import CompositeDeviceDetector
from paron.engines import scrcpy_protocol
from paron.engines.desktop_integration import ensure_wayland_app_desktop
from paron.engines.embedded_scrcpy import EmbeddedScrcpyClient
from paron.engines.hybrid_bridge import HybridKdeConnectBridge
from paron.engines.kdeconnect_bridge import (
    KdeConnectBridge,
    KdeDeviceState,
    KdeNotification,
)
from paron.engines.mtp_transfer import MtpTransferEngine, parse_gio_list_output
from paron.engines.native_kdeconnect import NativeKdeConnectEngine
from paron.engines.native_kdeconnect_cert import CertificateStore
from paron.engines.scrcpy_engine import (
    ScrcpyOptions,
    ScrcpySessionManager,
    build_scrcpy_command,
    detect_v4l2_devices,
    is_v4l2loopback_loaded,
)
from paron.engines.sftp_transfer import SftpTransferEngine
from paron.engines.transfer_factory import create_transfer_engine
from paron.engines.tray import StatusNotifierTray
from paron.engines.usb_detector import (
    UsbDeviceDetector,
    merge_detected_devices,
    parse_adb_devices_output,
    parse_gio_mount_output,
)
from paron.engines.wireless_adb import (
    adb_connect_wireless,
    adb_disconnect_wireless,
    adb_pair_wireless,
)

__all__ = [
    "AdbDeviceTools",
    "AdbTransferEngine",
    "BatteryHealthInfo",
    "BridgeDeviceInfo",
    "BridgeEngine",
    "CertificateStore",
    "CompositeDeviceDetector",
    "DeviceDetector",
    "DeviceStorageInfo",
    "EmbeddedScrcpyClient",
    "HybridKdeConnectBridge",
    "InstalledApp",
    "KdeConnectBridge",
    "KdeDeviceState",
    "KdeNotification",
    "MtpTransferEngine",
    "NativeKdeConnectEngine",
    "RemoteFileEntry",
    "ScrcpyOptions",
    "ScrcpySessionManager",
    "SftpTransferEngine",
    "StatusNotifierTray",
    "TransferEngine",
    "TrayController",
    "UsbDeviceDetector",
    "adb_connect_wireless",
    "adb_disconnect_wireless",
    "adb_pair_wireless",
    "build_scrcpy_command",
    "create_transfer_engine",
    "detect_v4l2_devices",
    "ensure_wayland_app_desktop",
    "is_v4l2loopback_loaded",
    "merge_detected_devices",
    "parse_adb_devices_output",
    "parse_adb_file_listing",
    "parse_gio_list_output",
    "parse_gio_mount_output",
    "scrcpy_protocol",
]
