"""KDE Connect SFTP bağlama noktası üzerinden Wi-Fi dosya aktarım motoru."""

from __future__ import annotations

import os
import shutil
from pathlib import Path, PurePosixPath

from paron.engines.base import RemoteFileEntry
from paron.engines.kdeconnect_bridge import KdeConnectBridge

_STORAGE_SUBDIRS = (
    ("storage", "emulated", "0"),
    ("primary",),
)


def _clean_relative_path(remote_path: str) -> str:
    stripped = remote_path.strip()
    if not stripped:
        raise ValueError("Uzak dosya yolu boş olamaz.")
    if "\\" in stripped:
        raise ValueError(f"Güvensiz uzak dosya yolu: {remote_path!r}")

    cleaned = stripped.strip("/")
    if not cleaned:
        raise ValueError(f"Geçersiz uzak dosya yolu: {remote_path!r}")

    parts = PurePosixPath(cleaned).parts
    if not parts or any(part in ("..", "") for part in parts):
        raise ValueError(f"Güvensiz uzak dosya yolu (path traversal): {remote_path!r}")

    safe_parts = [part for part in parts if part != "."]
    if not safe_parts:
        raise ValueError(f"Geçersiz uzak dosya yolu: {remote_path!r}")
    return "/".join(safe_parts)


def _resolve_inside_root(root_resolved: Path, clean_rel: str) -> Path:
    candidate = (root_resolved / clean_rel).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise ValueError(f"Depolama kökü dışına çıkış engellendi: {clean_rel!r}")
    return candidate


class SftpTransferEngine:
    """KDE Connect SFTP mount dizini üzerinde `TransferEngine` uygulayan Wi-Fi aktarım motoru."""

    def __init__(
        self,
        kde_id: str,
        bridge: KdeConnectBridge | None = None,
        mount_point_override: Path | None = None,
    ) -> None:
        self._kde_id = kde_id.strip()
        self._bridge = bridge
        self._mount_point_override = (
            Path(mount_point_override) if mount_point_override is not None else None
        )

    @property
    def name(self) -> str:
        """Motorun tanımlayıcı adı."""
        return "wifi"

    @property
    def kde_id(self) -> str:
        """Hedef cihazın KDE Connect kimliği."""
        return self._kde_id

    def _resolve_storage_root(self) -> Path | None:
        if self._mount_point_override is not None:
            mount_point: Path | None = self._mount_point_override
        elif self._bridge is not None and self._kde_id:
            mount_point = self._bridge.ensure_sftp_mounted(self._kde_id)
        else:
            mount_point = None

        if mount_point is None:
            return None

        mount_path = Path(mount_point)
        if not mount_path.is_dir():
            return None

        for subparts in _STORAGE_SUBDIRS:
            candidate = mount_path.joinpath(*subparts)
            if candidate.is_dir():
                return candidate
        return mount_path

    def is_available(self) -> bool:
        """SFTP bağlama noktası geçerli bir dizinse `True` döner."""
        root = self._resolve_storage_root()
        return root is not None and root.is_dir()

    def list_files(self, source_folders: list[str]) -> list[RemoteFileEntry]:
        """Kaynak klasörlerdeki dosyaları SFTP mount kökü altında özyinelemeli tarar."""
        clean_folders = [
            _clean_relative_path(folder)
            for folder in source_folders
            if folder and folder.strip()
        ]
        storage_root = self._resolve_storage_root()
        if storage_root is None:
            raise RuntimeError(f"KDE Connect SFTP bağlama noktası erişilemiyor: {self._kde_id}")

        root_resolved = storage_root.resolve()
        results: list[RemoteFileEntry] = []
        seen_paths: set[str] = set()

        for clean_folder in clean_folders:
            target_dir = _resolve_inside_root(root_resolved, clean_folder)
            if not target_dir.is_dir():
                continue

            for dirpath, dirnames, filenames in os.walk(target_dir, followlinks=False):
                dirnames.sort()
                filenames.sort()
                current_dir = Path(dirpath)
                if not current_dir.resolve().is_relative_to(root_resolved):
                    dirnames.clear()
                    continue

                for filename in filenames:
                    file_path = current_dir / filename
                    try:
                        resolved_file = file_path.resolve()
                        if not resolved_file.is_relative_to(root_resolved):
                            continue
                        if not file_path.is_file():
                            continue
                        st = file_path.stat()
                    except OSError:
                        continue

                    rel_path = file_path.relative_to(root_resolved).as_posix()
                    if rel_path not in seen_paths:
                        seen_paths.add(rel_path)
                        results.append(
                            RemoteFileEntry(
                                remote_path=rel_path,
                                size=st.st_size,
                                mtime=st.st_mtime,
                                is_dir=False,
                            )
                        )

        return results

    def pull_file(self, remote_path: str, local_destination: Path) -> None:
        """Uzak SFTP dosyasını yerel hedefe kopyalar."""
        clean_rel = _clean_relative_path(remote_path)
        storage_root = self._resolve_storage_root()
        if storage_root is None:
            raise RuntimeError(f"KDE Connect SFTP bağlama noktası erişilemiyor: {self._kde_id}")

        src = _resolve_inside_root(storage_root.resolve(), clean_rel)
        if not src.is_file():
            raise RuntimeError(f"Uzak SFTP dosyası bulunamadı: {clean_rel}")

        dest = Path(local_destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(src, dest)
        except OSError as exc:
            raise RuntimeError(f"SFTP dosya kopyalama hatası ({clean_rel}): {exc}") from exc

    def remove_file(self, remote_path: str) -> None:
        """Doğrulama sonrası uzak SFTP dosyasını siler."""
        clean_rel = _clean_relative_path(remote_path)
        storage_root = self._resolve_storage_root()
        if storage_root is None:
            raise RuntimeError(f"KDE Connect SFTP bağlama noktası erişilemiyor: {self._kde_id}")

        src = _resolve_inside_root(storage_root.resolve(), clean_rel)
        try:
            os.unlink(src)
        except OSError as exc:
            raise RuntimeError(f"SFTP dosya silme hatası ({clean_rel}): {exc}") from exc


__all__ = ["SftpTransferEngine"]
