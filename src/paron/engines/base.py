"""Paron arka plan motorları için soyut protokol sözleşmeleri."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from paron.core.models import DetectedDevice


@dataclass(frozen=True)
class RemoteFileEntry:
    """Transfer motorlarından dönen uzak dosya kaydı özeti (Faz 2 sözleşmesi)."""

    remote_path: str
    size: int = 0
    mtime: float | None = None
    is_dir: bool = False

    @property
    def path(self) -> str:
        """Geriye dönük uyumluluk için `remote_path` takma adı."""
        return self.remote_path


@dataclass(frozen=True)
class BridgeDeviceInfo:
    """Köprü motorundan dönen eşleştirilmiş cihaz özeti (Faz 4+ sözleşmesi)."""

    device_id: str
    name: str
    reachable: bool = False
    paired: bool = True
    battery_level: int | None = None


@runtime_checkable
class DeviceDetector(Protocol):
    """Fiziksel veya ağ üzerinden bağlanan cihazları algılayan motor sözleşmesi."""

    def scan_once(self) -> list[DetectedDevice]:
        """Anlık cihaz taraması yapıp birleştirilmiş cihaz listesini döner."""
        ...

    def start(self, on_change: Callable[[list[DetectedDevice]], None]) -> None:
        """Arka plan cihaz olay dinleyicisini başlatır."""
        ...

    def stop(self) -> None:
        """Arka plan dinleyicisini ve kaynaklarını temizce durdurur."""
        ...


@runtime_checkable
class TransferEngine(Protocol):
    """Dosya tarama, çekme ve doğrulamalı kaldırma için soyut aktarım motoru (Faz 2)."""

    @property
    def name(self) -> str:
        """Motorun kısa tanımlayıcı adı (ör. 'adb', 'mtp')."""
        ...

    def is_available(self) -> bool:
        """Sistemde ilgili araç/bağımlılıkların kullanılabilir olup olmadığını döner."""
        ...

    def list_files(self, source_folders: list[str]) -> list[RemoteFileEntry]:
        """Belirtilen kaynak klasörlerdeki uzak dosyaları listeler."""
        ...

    def pull_file(self, remote_path: str, local_destination: Path) -> None:
        """Uzak dosyayı yerel hedef yola indirir."""
        ...

    def remove_file(self, remote_path: str) -> None:
        """Doğrulama sonrası uzak dosyayı cihazdan kaldırır."""
        ...


@runtime_checkable
class BridgeEngine(Protocol):
    """Wi-Fi/APK tabanlı cihaz köprüsü için soyut motor sözleşmesi (Faz 4+)."""

    @property
    def name(self) -> str:
        """Köprü motorunun tanımlayıcı adı (ör. 'kdeconnect', 'paron-apk')."""
        ...

    def is_available(self) -> bool:
        """Köprü servisinin sistemde erişilebilir olup olmadığını döner."""
        ...

    def list_paired_devices(self) -> list[BridgeDeviceInfo]:
        """Köprü üzerinden eşleştirilmiş cihazların durumunu listeler."""
        ...

    def ring_device(self, device_id: str) -> bool:
        """Cihazı bulmak için uzaktan zil/uyarı tetikler."""
        ...


@runtime_checkable
class TrayController(Protocol):
    """Sistem tepsisi adaptörü için soyut denetleyici sözleşmesi."""

    def start(self) -> bool:
        """Sistem tepsisi kaydını başlatır; destek yoksa False döner."""
        ...

    def stop(self) -> None:
        """Sistem tepsisi kayıtlarını ve D-Bus kaynaklarını temizler."""
        ...

    def update_state(
        self,
        connected_count: int,
        devices: list[tuple[str, str]],
    ) -> None:
        """Tepsi durumunu, bağlı cihaz sayacını ve cihaz kısayollarını günceller."""
        ...
