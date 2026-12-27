"""`scrcpy` ekran yansıtma, video kaydı, webcam ve ADB ekran görüntüsü motoru."""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from paron.i18n import _

logger = logging.getLogger(__name__)

_VALID_CAMERA_FACINGS = frozenset({"back", "front"})
_PNG_MAGIC = b"\x89PNG"
_DEFAULT_V4L2_DIR = Path("/dev")
_DEFAULT_V4L2LOOPBACK_MODULE = Path("/sys/module/v4l2loopback")


@dataclass(frozen=True, slots=True)
class ScrcpyOptions:
    """`scrcpy` oturumu başlatma seçenekleri."""

    serial: str
    turn_screen_off: bool = False
    max_size: int = 0
    audio_enabled: bool = True
    max_fps: int = 0
    record_path: Path | None = None
    window_title: str = "Paron — Ekran Yansıtma"
    camera_mode: bool = False
    camera_facing: str = "back"
    v4l2_sink: str | None = None
    camera_size: str = "1280x720"


def build_scrcpy_command(opts: ScrcpyOptions, binary: str = "scrcpy") -> list[str]:
    """Pardus 25 (`scrcpy 2.6.1+`) uyumlu komut satırı argümanlarını üretir."""
    sink = (opts.v4l2_sink or "").strip()
    no_window = opts.camera_mode or bool(sink)

    cmd: list[str] = [binary, "-s", opts.serial]
    if no_window:
        cmd.append("--no-window")
    else:
        cmd.extend(["--window-title", opts.window_title])

    if opts.camera_mode:
        facing = opts.camera_facing if opts.camera_facing in _VALID_CAMERA_FACINGS else "back"
        cmd.extend(["--video-source=camera", f"--camera-facing={facing}"])
        camera_size = (opts.camera_size or "").strip()
        if camera_size:
            cmd.append(f"--camera-size={camera_size}")
        if sink:
            cmd.extend([f"--v4l2-sink={sink}", "--no-video-playback"])
    elif opts.turn_screen_off:
        cmd.append("--turn-screen-off")

    if opts.max_size > 0:
        cmd.append(f"--max-size={opts.max_size}")

    if opts.max_fps > 0:
        cmd.append(f"--max-fps={opts.max_fps}")

    if not opts.audio_enabled:
        cmd.append("--no-audio")

    if opts.record_path is not None:
        cmd.append(f"--record={opts.record_path}")

    return cmd


def detect_v4l2_devices(dev_dir: Path = _DEFAULT_V4L2_DIR) -> list[str]:
    """Sistemdeki `/dev/video*` V4L2 cihaz yollarını sıralı listeler."""
    if not dev_dir.is_dir():
        return []
    return sorted(str(path) for path in dev_dir.glob("video*"))


def is_v4l2loopback_loaded(module_path: Path = _DEFAULT_V4L2LOOPBACK_MODULE) -> bool:
    """`v4l2loopback` çekirdek modülünün yüklü olup olmadığını kontrol eder."""
    return module_path.exists()


class ScrcpySessionManager:
    """Cihaz başına `scrcpy` süreçlerini ve ADB ekran görüntüsü alımını yönetir."""

    def __init__(self, binary: str = "scrcpy", adb_binary: str = "adb") -> None:
        self._binary = binary
        self._adb_binary = adb_binary
        self._lock = threading.Lock()
        self._sessions: dict[str, subprocess.Popen[Any]] = {}

    def is_available(self) -> bool:
        """`scrcpy` çalıştırılabilirinin sistemde kurulu olup olmadığını döner."""
        return shutil.which(self._binary) is not None

    @staticmethod
    def _close_pipes(proc: subprocess.Popen[Any]) -> None:
        stderr = getattr(proc, "stderr", None)
        if stderr is not None:
            try:
                stderr.close()
            except OSError:
                pass

    def _terminate_process(self, proc: subprocess.Popen[Any]) -> bool:
        if proc.poll() is not None:
            self._close_pipes(proc)
            return False

        try:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        except OSError:
            pass
        finally:
            self._close_pipes(proc)
        return True

    def start_session(self, opts: ScrcpyOptions) -> tuple[bool, str]:
        """Verilen seçeneklerle cihaz için yeni bir `scrcpy` oturumu başlatır."""
        serial = opts.serial.strip()
        if not serial:
            return False, _("Geçerli bir cihaz seri numarası belirtilmedi.")

        if not self.is_available():
            return False, _("scrcpy kurulu değil")

        if self.is_running(serial):
            self.stop_session(serial)

        normalized_opts = (
            opts
            if serial == opts.serial
            else ScrcpyOptions(
                serial=serial,
                turn_screen_off=opts.turn_screen_off,
                max_size=opts.max_size,
                audio_enabled=opts.audio_enabled,
                max_fps=opts.max_fps,
                record_path=opts.record_path,
                window_title=opts.window_title,
                camera_mode=opts.camera_mode,
                camera_facing=opts.camera_facing,
                v4l2_sink=opts.v4l2_sink,
                camera_size=opts.camera_size,
            )
        )
        cmd = build_scrcpy_command(normalized_opts, binary=self._binary)

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("scrcpy oturumu başlatılamadı (%s): %s", serial, exc)
            return False, _("scrcpy başlatılamadı: {error}").format(error=exc)

        stale_proc: subprocess.Popen[Any] | None = None
        with self._lock:
            stale_proc = self._sessions.get(serial)
            self._sessions[serial] = proc

        if stale_proc is not None and stale_proc is not proc:
            self._terminate_process(stale_proc)

        return True, _("Ekran yansıtma oturumu başlatıldı.")

    def is_running(self, serial: str) -> bool:
        """Belirtilen cihaz için aktif `scrcpy` oturumunun çalışıp çalışmadığını döner."""
        clean_serial = serial.strip()
        if not clean_serial:
            return False
        with self._lock:
            proc = self._sessions.get(clean_serial)
            if proc is None:
                return False
            if proc.poll() is None:
                return True
            self._sessions.pop(clean_serial, None)
            self._close_pipes(proc)
            return False

    def stop_session(self, serial: str) -> bool:
        """Belirtilen cihazın `scrcpy` oturumunu durdurur."""
        clean_serial = serial.strip()
        if not clean_serial:
            return False
        with self._lock:
            proc = self._sessions.pop(clean_serial, None)
        if proc is None:
            return False
        return self._terminate_process(proc)

    def stop_all(self) -> None:
        """Yönetilen tüm aktif `scrcpy` oturumlarını temizce sonlandırır."""
        with self._lock:
            procs = list(self._sessions.values())
            self._sessions.clear()
        for proc in procs:
            self._terminate_process(proc)

    def capture_screenshot(self, serial: str, output_path: Path) -> tuple[bool, str]:
        """`adb exec-out screencap -p` ile ham PNG ekran görüntüsü alır."""
        clean_serial = serial.strip()
        if not clean_serial:
            return False, _("Geçerli bir cihaz seri numarası belirtilmedi.")

        cmd = [self._adb_binary, "-s", clean_serial, "exec-out", "screencap", "-p"]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=15.0,
                check=False,
            )
        except FileNotFoundError:
            return False, _("adb kurulu değil")
        except (OSError, subprocess.SubprocessError) as exc:
            return False, _("Ekran görüntüsü alınamadı: {error}").format(error=exc)

        if result.returncode != 0:
            err = (
                result.stderr.decode("utf-8", errors="replace").strip()
                if isinstance(result.stderr, (bytes, bytearray))
                else str(result.stderr or "").strip()
            )
            return False, err or _("Ekran görüntüsü alınamadı.")

        raw_png = result.stdout or b""
        if not isinstance(raw_png, (bytes, bytearray)) or not bytes(raw_png).startswith(_PNG_MAGIC):
            return False, _("Geçersiz PNG ekran görüntüsü çıktısı.")

        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(bytes(raw_png))
        except OSError as exc:
            return False, _("Ekran görüntüsü kaydedilemedi: {error}").format(error=exc)

        return True, str(output_path)


__all__ = [
    "ScrcpyOptions",
    "ScrcpySessionManager",
    "build_scrcpy_command",
    "detect_v4l2_devices",
    "is_v4l2loopback_loaded",
]
