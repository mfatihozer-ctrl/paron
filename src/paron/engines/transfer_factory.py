"""Algılanan cihaz kimlikleri ve tercih edilen taşıma protokolüne göre aktarım motoru üreticisi."""

from __future__ import annotations

from typing import Any

from paron.core.models import DetectedDevice
from paron.engines.adb_transfer import AdbTransferEngine
from paron.engines.base import TransferEngine
from paron.engines.mtp_transfer import MtpTransferEngine
from paron.engines.sftp_transfer import SftpTransferEngine


def create_transfer_engine(
    detected: DetectedDevice,
    preferred_transport: str = "auto",
    bridge: Any = None,
) -> TransferEngine | None:
    """`DetectedDevice` kimliklerinden en uygun `TransferEngine` örneğini oluşturur."""
    usb_adb_serial = ""
    wifi_adb_serial = ""
    mtp_uri = ""
    kde_id = ""

    for identity in detected.identities:
        value = identity.value.strip()
        if not value:
            continue
        if identity.kind == "adb_serial":
            if ":" in value:
                if not wifi_adb_serial:
                    wifi_adb_serial = value
            elif not usb_adb_serial:
                usb_adb_serial = value
        elif identity.kind == "mtp_uri" and not mtp_uri:
            mtp_uri = value
        elif identity.kind == "kdeconnect_id" and not kde_id:
            kde_id = value

    transport = (preferred_transport or "auto").strip().lower()

    if transport == "adb":
        adb_serial = usb_adb_serial or wifi_adb_serial
        return AdbTransferEngine(adb_serial) if detected.adb_authorized and adb_serial else None

    if transport == "mtp":
        return MtpTransferEngine(mtp_uri) if mtp_uri else None

    if transport == "wifi":
        return SftpTransferEngine(kde_id, bridge=bridge) if (kde_id and bridge is not None) else None

    if detected.adb_authorized and usb_adb_serial:
        return AdbTransferEngine(usb_adb_serial)
    if mtp_uri:
        return MtpTransferEngine(mtp_uri)
    if detected.adb_authorized and wifi_adb_serial:
        return AdbTransferEngine(wifi_adb_serial)
    if kde_id and bridge is not None:
        return SftpTransferEngine(kde_id, bridge=bridge)
    return None


__all__ = ["create_transfer_engine"]
