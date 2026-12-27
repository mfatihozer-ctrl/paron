"""MTP/GIO (`gio list`, `gio copy`, `gio remove`) üzerinden dosya aktarım motoru."""

from __future__ import annotations

import math
import subprocess
from collections import deque
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from paron.engines.base import RemoteFileEntry

_GIO_LIST_ATTRS = "standard::name,standard::type,standard::size,time::modified"
_PREFERRED_STORAGE_NAMES = (
    "dahili paylaşılan depolama",
    "internal shared storage",
    "internal storage",
    "dahili depolama",
    "phone",
    "telefon",
)


def _normalize_gio_type(raw_type: str) -> str | None:
    cleaned = raw_type.strip().lower()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1].strip()
    if cleaned in ("directory", "dir"):
        return "directory"
    if cleaned in ("regular", "file"):
        return "regular"
    if cleaned in ("symlink", "special", "shortcut", "mountable", "unknown"):
        return cleaned
    return None


def _parse_finite_float(raw: str) -> float | None:
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_gio_list_output(
    stdout: str,
    base_remote_prefix: str = "",
) -> list[tuple[str, str, int, float | None]]:
    """`gio list -l -a standard::name,standard::type,standard::size,time::modified` çıktısını ayrıştırır."""
    prefix = base_remote_prefix.strip("/")
    entries: list[tuple[str, str, int, float | None]] = []

    for raw_line in stdout.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue

        parts = line.split("\t")
        if len(parts) < 2:
            continue

        name = parts[0].strip("/")
        if not name.strip() or name in (".", ".."):
            continue

        size = 0
        entry_type = "regular"
        mtime: float | None = None
        saw_type = False
        saw_size = False

        for raw_token in parts[1:]:
            token = raw_token.strip()
            if not token:
                continue

            if "=" in token:
                key, val = token.split("=", 1)
                if key == "time::modified":
                    mtime = _parse_finite_float(val.strip())
                elif key == "standard::size" and val.strip().isdigit():
                    size = int(val.strip())
                    saw_size = True
                elif key == "standard::type":
                    parsed_type = _normalize_gio_type(val)
                    if parsed_type is not None:
                        entry_type = parsed_type
                        saw_type = True
                continue

            parsed_type = _normalize_gio_type(token)
            if parsed_type is not None:
                entry_type = parsed_type
                saw_type = True
            elif not saw_size and token.isdigit():
                size = int(token)
                saw_size = True

        if not (saw_type or saw_size):
            continue

        entry_path = f"{prefix}/{name}" if prefix else name
        entries.append((entry_path, entry_type, size, mtime))

    return entries


def _clean_relative_path(remote_path: str) -> str:
    cleaned = remote_path.strip().strip("/")
    if not cleaned:
        raise ValueError("Uzak dosya yolu boş olamaz.")
    parts = PurePosixPath(cleaned).parts
    if not parts or any(part in ("..", "") for part in parts):
        raise ValueError(f"Güvensiz uzak dosya yolu: {remote_path!r}")
    safe_parts = [part for part in parts if part != "."]
    if not safe_parts:
        raise ValueError(f"Geçersiz uzak dosya yolu: {remote_path!r}")
    return "/".join(safe_parts)


def _storage_priority(name: str) -> tuple[int, str]:
    lowered = name.casefold()
    try:
        return (_PREFERRED_STORAGE_NAMES.index(lowered), lowered)
    except ValueError:
        return (len(_PREFERRED_STORAGE_NAMES), lowered)


class MtpTransferEngine:
    """`gio` komutları üzerinden MTP dosya tarama, çekme ve kaldırma motoru."""

    def __init__(self, mtp_uri: str, timeout: float = 60.0) -> None:
        self._mtp_uri = mtp_uri.strip()
        self._timeout = timeout
        self._storage_roots: list[str] | None = None
        self._uri_cache: dict[str, str] = {}

    @property
    def name(self) -> str:
        """Motorun tanımlayıcı adı."""
        return "mtp"

    @property
    def mtp_uri(self) -> str:
        """Hedef cihazın GIO `mtp://` kök adresi."""
        return self._mtp_uri

    def _run_gio(
        self,
        args: list[str],
        *,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if not self._mtp_uri:
            raise RuntimeError("MTP URI boş olamaz.")
        cmd = ["gio", *args]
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
            raise RuntimeError("Sistemde `gio` komutu bulunamadı.") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"GIO komutu zaman aşımına uğradı: {' '.join(cmd)}") from exc
        except OSError as exc:
            raise RuntimeError(f"GIO komutu çalıştırılamadı: {exc}") from exc

    def _build_uri(self, *relative_segments: str) -> str:
        base = self._mtp_uri.rstrip("/")
        encoded_parts: list[str] = []
        for segment in relative_segments:
            for part in segment.strip("/").split("/"):
                if part and part != ".":
                    encoded_parts.append(quote(part, safe=""))
        return f"{base}/{'/'.join(encoded_parts)}" if encoded_parts else self._mtp_uri

    def _list_uri(self, uri: str) -> subprocess.CompletedProcess[str]:
        return self._run_gio(["list", "-l", "-a", _GIO_LIST_ATTRS, uri])

    def _discover_storage_roots(self) -> list[str]:
        proc = self._list_uri(self._mtp_uri)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
            raise RuntimeError(f"MTP kök dizini okunamadı ({self._mtp_uri}): {detail}")

        top_entries = parse_gio_list_output(proc.stdout)
        dirs = [entry_name for entry_name, entry_type, _, _ in top_entries if entry_type == "directory"]
        dirs.sort(key=_storage_priority)
        self._storage_roots = dirs
        return dirs

    def is_available(self) -> bool:
        """`gio` aracının mevcut ve MTP URI'nin erişilebilir olup olmadığını döner."""
        if not self._mtp_uri:
            return False
        try:
            proc = self._run_gio(["info", self._mtp_uri], timeout=min(self._timeout, 10.0))
        except RuntimeError:
            return False
        return proc.returncode == 0

    def _walk_folder(
        self,
        folder_uri: str,
        rel_prefix: str,
        results: list[RemoteFileEntry],
        seen_paths: set[str],
    ) -> bool:
        proc = self._list_uri(folder_uri)
        if proc.returncode != 0:
            return False

        queue: deque[tuple[str, str, str]] = deque([(folder_uri, rel_prefix, proc.stdout)])
        visited_uris: set[str] = {folder_uri}

        while queue:
            current_uri, current_prefix, stdout = queue.popleft()
            for rel_path, entry_type, size, mtime in parse_gio_list_output(stdout, current_prefix):
                leaf_name = rel_path.rsplit("/", 1)[-1]
                item_uri = f"{current_uri.rstrip('/')}/{quote(leaf_name, safe='')}"

                if entry_type == "directory":
                    if item_uri in visited_uris:
                        continue
                    sub_proc = self._list_uri(item_uri)
                    if sub_proc.returncode == 0:
                        visited_uris.add(item_uri)
                        queue.append((item_uri, rel_path, sub_proc.stdout))
                elif entry_type == "regular":
                    self._uri_cache[rel_path] = item_uri
                    if rel_path not in seen_paths:
                        seen_paths.add(rel_path)
                        results.append(RemoteFileEntry(remote_path=rel_path, size=size, mtime=mtime))

        return True

    def list_files(self, source_folders: list[str]) -> list[RemoteFileEntry]:
        """MTP depolama köklerini keşfedip `source_folders` altındaki dosyaları özyinelemeli listeler."""
        if not self._mtp_uri:
            raise RuntimeError("MTP URI boş olamaz.")

        storage_roots = self._discover_storage_roots()
        top_level_set = set(storage_roots)
        results: list[RemoteFileEntry] = []
        seen_paths: set[str] = set()

        for folder in source_folders:
            if not folder or not folder.strip():
                continue
            try:
                clean_folder = _clean_relative_path(folder)
            except ValueError:
                continue

            first_segment = clean_folder.split("/", 1)[0]
            candidate_uris: list[str] = []
            if first_segment in top_level_set or not storage_roots:
                candidate_uris.append(self._build_uri(clean_folder))
            for root_name in storage_roots:
                if root_name != first_segment:
                    candidate_uris.append(self._build_uri(root_name, clean_folder))

            for candidate_uri in candidate_uris:
                if self._walk_folder(candidate_uri, clean_folder, results, seen_paths):
                    break

        return results

    def _candidate_uris_for_file(self, clean_rel: str) -> list[str]:
        cached = self._uri_cache.get(clean_rel)
        if cached:
            return [cached]
        candidates = [self._build_uri(clean_rel)]
        if self._storage_roots:
            for root_name in self._storage_roots:
                candidates.append(self._build_uri(root_name, clean_rel))
        return candidates

    def _try_with_root_fallback(
        self,
        clean_rel: str,
        build_cmd: Callable[[str], list[str]],
    ) -> subprocess.CompletedProcess[str]:
        last_proc: subprocess.CompletedProcess[str] | None = None
        tried: set[str] = set()

        for uri in self._candidate_uris_for_file(clean_rel):
            tried.add(uri)
            proc = self._run_gio(build_cmd(uri))
            if proc.returncode == 0:
                return proc
            last_proc = proc

        if self._storage_roots is None:
            try:
                roots = self._discover_storage_roots()
            except RuntimeError:
                roots = []
            for root_name in roots:
                uri = self._build_uri(root_name, clean_rel)
                if uri in tried:
                    continue
                proc = self._run_gio(build_cmd(uri))
                if proc.returncode == 0:
                    return proc
                last_proc = proc

        assert last_proc is not None
        return last_proc

    def pull_file(self, remote_path: str, local_destination: Path) -> None:
        """Uzak MTP dosyasını `gio copy` ile yerel hedef yola kopyalar."""
        clean_rel = _clean_relative_path(remote_path)
        dest_path = Path(local_destination)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        proc = self._try_with_root_fallback(
            clean_rel,
            lambda uri: ["copy", "--no-target-directory", uri, str(dest_path)],
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
            raise RuntimeError(f"MTP dosya kopyalama hatası ({clean_rel}): {detail}")

    def remove_file(self, remote_path: str) -> None:
        """Doğrulama sonrası uzak MTP dosyasını `gio remove` ile siler."""
        clean_rel = _clean_relative_path(remote_path)
        proc = self._try_with_root_fallback(clean_rel, lambda uri: ["remove", uri])
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
            raise RuntimeError(f"MTP dosya silme hatası ({clean_rel}): {detail}")
        self._uri_cache.pop(clean_rel, None)


__all__ = ["MtpTransferEngine", "parse_gio_list_output"]
