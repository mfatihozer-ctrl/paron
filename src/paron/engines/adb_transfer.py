"""ADB üzerinden Android cihaz dosya tarama, çekme ve güvenli silme motoru."""

from __future__ import annotations

import math
import shlex
import subprocess
from pathlib import Path, PurePosixPath

from paron.engines.base import RemoteFileEntry


def _normalize_storage_root(storage_root: str) -> str:
    cleaned = storage_root.strip()
    if not cleaned:
        return "/sdcard"
    normalized = cleaned.rstrip("/")
    return normalized or "/"


def _normalize_relative_path(raw_path: str, storage_root: str) -> str | None:
    path_str = raw_path.rstrip("\r\n")
    if not path_str.strip():
        return None

    root = _normalize_storage_root(storage_root)
    if root == "/":
        rel = path_str.lstrip("/")
    elif path_str == root:
        return None
    elif path_str.startswith(root + "/"):
        rel = path_str[len(root) + 1 :]
    else:
        rel = path_str.lstrip("/")

    rel = rel.lstrip("/")
    if not rel or rel in (".", ".."):
        return None

    posix_parts = PurePosixPath(rel).parts
    if not posix_parts or any(part in ("..", "") for part in posix_parts):
        return None
    return "/".join(part for part in posix_parts if part != ".")


def parse_adb_file_listing(
    stdout: str,
    storage_root: str = "/sdcard",
) -> list[RemoteFileEntry]:
    """`size\\tmtime\\tpath` tab-ayrımlı ADB çıktısını `RemoteFileEntry` listesine dönüştürür."""
    entries: list[RemoteFileEntry] = []
    seen_paths: set[str] = set()

    for raw_line in stdout.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue

        parts = line.split("\t", 2)
        if len(parts) != 3 and "\\t" in line:
            parts = line.split("\\t", 2)
        if len(parts) != 3:
            continue

        size_raw, mtime_raw, path_raw = parts[0].strip(), parts[1].strip(), parts[2]
        try:
            size = int(size_raw)
        except ValueError:
            continue
        if size < 0:
            continue

        mtime: float | None = None
        if mtime_raw and mtime_raw not in ("-", "none", "null"):
            try:
                parsed_mtime = float(mtime_raw)
                if math.isfinite(parsed_mtime):
                    mtime = parsed_mtime
            except ValueError:
                mtime = None

        rel_path = _normalize_relative_path(path_raw, storage_root)
        if rel_path is None or rel_path in seen_paths:
            continue

        seen_paths.add(rel_path)
        entries.append(RemoteFileEntry(remote_path=rel_path, size=size, mtime=mtime))

    return entries


class AdbTransferEngine:
    """`adb` komut satırı aracı üzerinden `TransferEngine` uygulayan aktarım motoru."""

    def __init__(
        self,
        serial: str,
        storage_root: str = "/sdcard",
        timeout: float = 60.0,
    ) -> None:
        self._serial = serial.strip()
        self._storage_root = _normalize_storage_root(storage_root)
        self._timeout = timeout

    @property
    def name(self) -> str:
        """Motorun tanımlayıcı adı."""
        return "adb"

    @property
    def serial(self) -> str:
        """Hedef cihazın ADB seri numarası."""
        return self._serial

    def _run_adb(
        self,
        args: list[str],
        *,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if not self._serial:
            raise RuntimeError("ADB seri numarası boş olamaz.")
        cmd = ["adb", "-s", self._serial, *args]
        try:
            return subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self._timeout if timeout is None else timeout,
                check=False,
                shell=False,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("Sistemde `adb` komutu bulunamadı.") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"ADB komutu zaman aşımına uğradı: {' '.join(cmd)}") from exc
        except OSError as exc:
            raise RuntimeError(f"ADB komutu çalıştırılamadı: {exc}") from exc

    def _resolve_remote_path(self, remote_path: str) -> str:
        cleaned = remote_path.strip()
        if not cleaned:
            raise ValueError("Uzak dosya yolu boş olamaz.")

        root = self._storage_root
        if root != "/" and (cleaned == root or cleaned.startswith(root + "/")):
            rel_candidate = cleaned[len(root) :].lstrip("/")
        else:
            rel_candidate = cleaned.lstrip("/")

        if not rel_candidate:
            raise ValueError(f"Geçersiz uzak dosya yolu: {remote_path!r}")

        parts = PurePosixPath(rel_candidate).parts
        if not parts or any(part in ("..", "") for part in parts):
            raise ValueError(f"Güvensiz uzak dosya yolu: {remote_path!r}")

        safe_rel = "/".join(part for part in parts if part != ".")
        if not safe_rel:
            raise ValueError(f"Geçersiz uzak dosya yolu: {remote_path!r}")
        return f"/{safe_rel}" if root == "/" else f"{root}/{safe_rel}"

    def is_available(self) -> bool:
        """`adb` aracının kurulu ve cihazın `device` durumunda olup olmadığını döner."""
        if not self._serial:
            return False
        try:
            proc = self._run_adb(["get-state"], timeout=min(self._timeout, 10.0))
        except RuntimeError:
            return False
        return proc.returncode == 0 and proc.stdout.strip() == "device"

    def list_files(self, source_folders: list[str]) -> list[RemoteFileEntry]:
        """Belirtilen kaynak klasörlerdeki dosyaları cihaz üzerinden listeler."""
        results: list[RemoteFileEntry] = []
        seen_paths: set[str] = set()

        for folder in source_folders:
            if not folder or not folder.strip():
                continue
            try:
                remote_dir = self._resolve_remote_path(folder)
            except ValueError:
                continue

            quoted_dir = shlex.quote(remote_dir)
            shell_cmd = (
                f"if [ -d {quoted_dir} ]; then "
                f"find {quoted_dir} -type f -exec stat -c '%s\t%Y\t%n' {{}} + 2>/dev/null || true; "
                f"fi"
            )
            proc = self._run_adb(["shell", shell_cmd])
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
                raise RuntimeError(f"ADB dosya listeleme hatası ({remote_dir}): {detail}")

            for entry in parse_adb_file_listing(proc.stdout, storage_root=self._storage_root):
                if entry.remote_path not in seen_paths:
                    seen_paths.add(entry.remote_path)
                    results.append(entry)

        return results

    def pull_file(self, remote_path: str, local_destination: Path) -> None:
        """Uzak dosyayı yerel hedef yola çeker; hata durumunda `RuntimeError` yükseltir."""
        full_remote = self._resolve_remote_path(remote_path)
        dest_path = Path(local_destination)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        proc = self._run_adb(["pull", full_remote, str(dest_path)])
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
            raise RuntimeError(f"ADB dosya çekme hatası ({full_remote}): {detail}")

    def remove_file(self, remote_path: str) -> None:
        """Doğrulama sonrası uzak dosyayı `shlex.quote` güvenliğiyle cihazdan siler."""
        full_remote = self._resolve_remote_path(remote_path)
        proc = self._run_adb(["shell", f"rm -f {shlex.quote(full_remote)}"])
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
            raise RuntimeError(f"ADB dosya silme hatası ({full_remote}): {detail}")


__all__ = ["AdbTransferEngine", "parse_adb_file_listing"]
