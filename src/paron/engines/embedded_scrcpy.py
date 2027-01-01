"""GStreamer 1.0 + GTK 3 (`gtksink`) tabanlı gömülü `scrcpy 2.6.1` ekran yansıtma istemcisi."""

from __future__ import annotations

import contextlib, logging, secrets, shutil, socket, subprocess, tempfile, threading, time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from paron.engines import scrcpy_protocol as proto
from paron.i18n import _

logger = logging.getLogger(__name__)
_SYSTEM_SERVER_JAR = Path("/usr/share/scrcpy/scrcpy-server")
_PARON_SERVER_JAR = Path("/usr/share/paron/scrcpy-server")
_REPO_SERVER_JAR = Path(__file__).resolve().parents[3] / "data" / "scrcpy-server"
_DEFAULT_SERVER_JAR = _SYSTEM_SERVER_JAR
_REMOTE_SERVER_PATH = "/data/local/tmp/scrcpy-server.jar"


def resolve_scrcpy_server_path(custom_path: Path | None = None) -> Path:
    """Gömülü ekran yansıtma için `scrcpy-server` dosya yolunu öncelik sırasıyla çözer."""
    if custom_path is not None:
        return Path(custom_path)
    for candidate in (_SYSTEM_SERVER_JAR, _PARON_SERVER_JAR, _REPO_SERVER_JAR):
        if candidate.is_file():
            return candidate
    return _SYSTEM_SERVER_JAR
_CONNECT_TIMEOUT_SEC = 4.0
_MAX_PACKET_SIZE = 32 * 1024 * 1024
_REQUIRED_GST = ("appsrc", "h264parse", "videoconvert", "gtksink")
_DECODERS = ("avdec_h264", "openh264dec")
_AWAKE_TIMEOUT_MS = 1800000


@dataclass(slots=True)
class _Session:
    serial: str
    port: int
    stderr_file: IO[bytes]
    proc: subprocess.Popen[Any] | None = None
    video_sock: socket.socket | None = None
    ctrl_sock: socket.socket | None = None
    gst: Any = None
    pipeline: Any = None
    appsrc: Any = None
    reader: threading.Thread | None = None
    orig_screen_timeout: int | None = None


def _load_gi() -> tuple[Any, Any] | None:
    try:
        import gi; gi.require_version("Gst", "1.0"); gi.require_version("Gtk", "3.0")
        from gi.repository import Gst, Gtk
        Gst.init(None); return Gst, Gtk
    except (ImportError, ValueError) as exc:
        logger.debug("GStreamer/GTK3 yüklenemedi: %s", exc); return None

def _open_tcp(port: int, timeout: float) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); sock.settimeout(timeout); return sock

def _recv_exact(sock: socket.socket, size: int, stop_event: threading.Event) -> bytes | None:
    buf = bytearray()
    while len(buf) < size and not stop_event.is_set():
        try:
            if not (chunk := sock.recv(size - len(buf))): return None
            buf.extend(chunk)
        except TimeoutError: continue
        except OSError: return None
    return bytes(buf) if len(buf) == size else None


def _close_socket(sock: socket.socket | None) -> None:
    if sock is None: return
    for fn in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
        with contextlib.suppress(OSError): fn()

def _terminate_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None: return
    with contextlib.suppress(OSError):
        proc.terminate()
        try: proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired): proc.wait(timeout=1.5)


class EmbeddedScrcpyClient:
    """GTK 3 içine doğrudan gömülebilen canlı `scrcpy 2.6.1` video ve kontrol istemcisi."""

    def __init__(
        self,
        server_path: Path | None = None,
        server_version: str = "2.6.1",
        adb_binary: str = "adb",
        *,
        server_jar: Path | None = None,
    ) -> None:
        chosen = server_path if server_path is not None else server_jar
        self._server_jar = resolve_scrcpy_server_path(chosen)
        self._server_version, self._adb_binary = server_version, adb_binary
        self._state_lock, self._ctrl_lock = threading.Lock(), threading.Lock()
        self._stop_event = threading.Event(); self._stop_event.set()
        self._session: _Session | None = None
        self._video_size, self._device_name, self._video_widget = (0, 0), "", None
        self._on_state_change: Callable[[str, str], None] | None = None
        self._on_resolution: Callable[[int, int], None] | None = None

    @property
    def video_size(self) -> tuple[int, int]:
        """Aktif video akışının `(genişlik, yükseklik)` çözünürlüğünü döner."""
        return self._video_size

    @property
    def video_widget(self) -> Any | None:
        """Oluşturulan `gtksink` GTK 3 video widget'ını döner."""
        return self._video_widget

    @property
    def is_running(self) -> bool:
        """Oturumun aktif olup olmadığını döner."""
        with self._state_lock:
            s = self._session
            return bool(s and not self._stop_event.is_set() and s.video_sock and s.reader and s.reader.is_alive())

    def is_supported(self) -> bool:
        """Gerekli `scrcpy-server`, `adb` ve GStreamer eklentilerinin varlığını doğrular."""
        if not self._server_jar.is_file() or not shutil.which(self._adb_binary) or not (gi_pair := _load_gi()):
            return False
        gst = gi_pair[0]
        return all(gst.ElementFactory.find(e) for e in _REQUIRED_GST) and any(gst.ElementFactory.find(e) for e in _DECODERS)

    def _emit_state(self, state: str, message: str) -> None:
        if self._on_state_change is not None: self._on_state_change(state, message)

    def _run_adb(self, args: list[str], error_msg: str | None = None, timeout: float = 10.0) -> subprocess.CompletedProcess[bytes]:
        res = subprocess.run([self._adb_binary, *args], capture_output=True, timeout=timeout, check=False)
        if error_msg and res.returncode != 0:
            raise RuntimeError(res.stderr.decode("utf-8", errors="replace").strip() or error_msg)
        return res

    def _keep_screen_awake(self, session: _Session, stop_event: threading.Event) -> None:
        if stop_event.is_set(): return
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            res = self._run_adb(["-s", session.serial, "shell", "settings", "get", "system", "screen_off_timeout"], timeout=3.0)
            if res is None or res.returncode != 0 or stop_event.is_set(): return
            raw = res.stdout.decode("utf-8", "replace").strip() if isinstance(res.stdout, (bytes, bytearray)) else (res.stdout.strip() if isinstance(res.stdout, str) else "")
            if not raw.isascii() or not raw.isdigit(): return
            val = int(raw)
            if not (0 < val < _AWAKE_TIMEOUT_MS): return
            with self._state_lock:
                if self._session is not session or stop_event.is_set(): return
                session.orig_screen_timeout = val
            self._run_adb(["-s", session.serial, "shell", "settings", "put", "system", "screen_off_timeout", str(_AWAKE_TIMEOUT_MS)], timeout=3.0)
            if stop_event.is_set():
                self._run_adb(["-s", session.serial, "shell", "settings", "put", "system", "screen_off_timeout", str(val)], timeout=3.0)

    def _connect_sockets(self, port: int, session: _Session, stop_event: threading.Event) -> tuple[socket.socket | None, socket.socket | None, str]:
        deadline = time.monotonic() + _CONNECT_TIMEOUT_SEC
        while time.monotonic() < deadline and not stop_event.is_set():
            if session.proc is not None and session.proc.poll() is not None:
                detail = ""
                with contextlib.suppress(OSError):
                    session.stderr_file.seek(0)
                    raw = session.stderr_file.read().decode("utf-8", "replace").strip()
                    detail = raw.splitlines()[-1] if raw else ""
                return None, None, detail or _("scrcpy sunucusu kapandı.")
            video_sock: socket.socket | None = None
            try:
                video_sock = _open_tcp(port, 0.5)
                if video_sock.recv(1) != b"\x00":
                    raise OSError("dummy byte bekleniyordu")
                video_sock.settimeout(1.0)
                return video_sock, _open_tcp(port, 2.0), ""
            except OSError:
                _close_socket(video_sock)
                time.sleep(0.1)
        return None, None, _("scrcpy sunucusuna bağlantı zaman aşımına uğradı.")

    def _build_pipeline(self, gst: Any) -> tuple[Any, Any, Any]:
        decoder = next(el for el in _DECODERS if gst.ElementFactory.find(el))
        pipeline = gst.parse_launch(f"appsrc name=src is-live=true format=time do-timestamp=true ! h264parse config-interval=-1 ! {decoder} ! videoconvert ! gtksink name=sink force-aspect-ratio=true sync=false")
        appsrc, sink = pipeline.get_by_name("src"), pipeline.get_by_name("sink")
        appsrc.set_property("caps", gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"))
        if (sink_pad := sink.get_static_pad("sink")) is not None: sink_pad.connect("notify::caps", self._on_sink_caps)
        return pipeline, appsrc, sink.props.widget

    def _on_sink_caps(self, pad: Any, _pspec: Any) -> None:
        if self._stop_event.is_set() or not (caps := pad.get_current_caps()) or caps.get_size() == 0: return
        st = caps.get_structure(0)
        ok_w, w = st.get_int("width"); ok_h, h = st.get_int("height")
        if ok_w and ok_h and w > 0 and h > 0 and (w, h) != self._video_size:
            self._video_size = (w, h)
            if self._on_resolution: self._on_resolution(w, h)

    def _reader_loop(self, session: _Session, appsrc: Any, stop_event: threading.Event) -> None:
        gst, video_sock, pending_config = session.gst, session.video_sock, b""
        while not stop_event.is_set() and video_sock is not None:
            if not (header := _recv_exact(video_sock, proto.FRAME_HEADER_SIZE, stop_event)): break
            _pts, is_config, is_keyframe, pkt_size = proto.parse_frame_header(header)
            if not (0 < pkt_size <= _MAX_PACKET_SIZE) or not (payload := _recv_exact(video_sock, pkt_size, stop_event)): break
            if is_config: pending_config += payload; continue
            buf = gst.Buffer.new_wrapped(pending_config + payload if pending_config else payload)
            pending_config = b""
            if not is_keyframe: buf.set_flags(gst.BufferFlags.DELTA_UNIT)
            if appsrc.emit("push-buffer", buf) != gst.FlowReturn.OK: break
        if not stop_event.is_set() and self._session is session:
            cb = self._on_state_change
            self._stop_internal(notify=False, expected=session)
            if cb is not None: cb("disconnected", _("Ekran yansıtma bağlantısı kesildi."))

    def start(
        self, serial: str, *, max_size: int = 1024, max_fps: int = 30, turn_screen_off: bool = False,
        auto_play: bool = True, create_pipeline: bool = True,
        on_state_change: Callable[[str, str], None] | None = None,
        on_resolution: Callable[[int, int], None] | None = None,
    ) -> tuple[bool, Any | None, str]:
        """Seçili cihaz için gömülü `scrcpy` akışını başlatır; `create_pipeline=True` ise GTK 3 widget'ını da kurar."""
        if not (clean_serial := serial.strip()): return False, None, _("Geçerli bir cihaz seri numarası belirtilmedi.")
        self.stop()
        if not self.is_supported() or (gi_pair := _load_gi()) is None:
            return False, None, _("Gömülü ekran yansıtma bileşenleri sistemde eksik.")
        gst = gi_pair[0]
        self._on_state_change, self._on_resolution = on_state_change, on_resolution
        stop_event = self._stop_event = threading.Event()
        self._emit_state("connecting", _("Telefon ekranına bağlanılıyor…"))
        session: _Session | None = None
        try:
            self._run_adb(["-s", clean_serial, "push", str(self._server_jar), _REMOTE_SERVER_PATH], _("scrcpy sunucusu cihaza kopyalanamadı."), 15.0)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", 0)); port = int(probe.getsockname()[1])
            scid = f"{secrets.randbelow(0x80000000):08x}"  # Java 31-bit pozitif hex
            self._run_adb(["-s", clean_serial, "forward", f"tcp:{port}", f"localabstract:scrcpy_{scid}"], _("ADB port yönlendirmesi kurulamadı."))
            session = _Session(clean_serial, port, tempfile.TemporaryFile())
            with self._state_lock: self._session = session
            cmd = [self._adb_binary, "-s", clean_serial, "shell", f"CLASSPATH={_REMOTE_SERVER_PATH}", "app_process", "/",
                   "com.genymobile.scrcpy.Server", self._server_version, f"scid={scid}", "tunnel_forward=true",
                   "audio=false", "control=true", "video_codec=h264", f"max_size={max(0, int(max_size))}",
                   f"max_fps={max(0, int(max_fps))}", "send_device_meta=true", "send_codec_meta=true",
                   "send_frame_meta=true", "clipboard_autosync=false", "stay_awake=true", "cleanup=true"]
            session.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=session.stderr_file)
            video_sock, ctrl_sock, conn_err = self._connect_sockets(port, session, stop_event)
            if video_sock is None or ctrl_sock is None: raise RuntimeError(conn_err)
            session.video_sock, session.ctrl_sock, session.gst = video_sock, ctrl_sock, gst
            if (meta := _recv_exact(video_sock, proto.DEVICE_META_SIZE + proto.CODEC_META_SIZE, stop_event)) is None:
                raise RuntimeError(_("Video akış başlıkları okunamadı."))
            _cid, width, height = proto.parse_codec_meta(meta[proto.DEVICE_META_SIZE:])
            self._device_name = meta[:proto.DEVICE_META_SIZE].split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
            self._video_size, widget = (width, height), None
            if create_pipeline:
                pipeline, appsrc, widget = self._build_pipeline(gst)
                session.pipeline, session.appsrc = pipeline, appsrc
            self._video_widget = widget
            if turn_screen_off: self.set_screen_power(False)
            if on_resolution and width > 0 and height > 0: on_resolution(width, height)
            if create_pipeline and auto_play and not self.start_playback(): raise RuntimeError(_("GStreamer video hattı başlatılamadı."))
            return True, widget, _("Gömülü ekran yansıtma başlatıldı.")
        except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
            msg = str(exc) or _("Ekran yansıtma başlatılamadı.")
            logger.warning("Gömülü scrcpy başlatılamadı (%s): %s", clean_serial, msg)
            self._stop_internal(notify=False, expected=session); self._emit_state("error", msg)
            return False, None, msg

    def create_video_widget(self) -> tuple[bool, str]:
        """GTK ana thread'inde GStreamer `gtksink` video widget'ını oluşturur."""
        with self._state_lock:
            s, stop_event = self._session, self._stop_event
            if s is None or stop_event.is_set(): return False, _("Aktif ekran yansıtma oturumu yok.")
            if self._video_widget is not None and s.pipeline is not None: return True, ""
            gst = s.gst
        if gst is None:
            if (gi_pair := _load_gi()) is None: return False, _("GStreamer/GTK3 bileşenleri yüklenemedi.")
            gst = gi_pair[0]
        try: pipeline, appsrc, widget = self._build_pipeline(gst)
        except Exception as exc: return False, str(exc) or _("GStreamer video hattı oluşturulamadı.")
        with self._state_lock:
            if self._session is not s or stop_event.is_set():
                with contextlib.suppress(Exception): pipeline.set_state(gst.State.NULL)
                return False, _("Ekran yansıtma oturumu sonlandırıldı.")
            s.gst, s.pipeline, s.appsrc = gst, pipeline, appsrc; self._video_widget = widget
        return True, ""

    def start_playback(self) -> bool:
        """Hazır GStreamer hattını `PLAYING` durumuna geçirip video okuyucu thread'ini başlatır."""
        with self._state_lock:
            s, stop_event = self._session, self._stop_event
            if s is None or stop_event.is_set() or s.pipeline is None or s.gst is None or s.appsrc is None: return False
            if s.reader is not None and s.reader.is_alive(): return True
            if s.pipeline.set_state(s.gst.State.PLAYING) == s.gst.StateChangeReturn.FAILURE: return False
            s.reader = threading.Thread(target=self._reader_loop, args=(s, s.appsrc, stop_event), daemon=True, name=f"paron-scrcpy-{s.serial}")
            s.reader.start()
            threading.Thread(target=self._keep_screen_awake, args=(s, stop_event), daemon=True, name=f"paron-awake-{s.serial}").start()
        self._emit_state("running", _("Ekran yansıtma etkin."))
        return True

    def _send_control(self, payload: bytes) -> bool:
        with self._ctrl_lock:
            sock = self._session.ctrl_sock if self._session is not None else None
            if sock is None or self._stop_event.is_set(): return False
            try: sock.sendall(payload); return True
            except OSError as exc:
                logger.warning("scrcpy kontrol mesajı gönderilemedi: %s", exc); return False

    def send_touch(self, action: int, wx: float, wy: float, widget_w: int, widget_h: int, button: int = 1) -> bool:
        """Widget koordinatındaki dokunmatik/fare olayını telefona iletir."""
        vw, vh = self._video_size
        coords = proto.map_widget_to_device_coords(wx, wy, widget_w, widget_h, vw, vh)
        btn_map = {proto.AMOTION_EVENT_ACTION_DOWN: (button, button, 1.0), proto.AMOTION_EVENT_ACTION_UP: (button, 0, 0.0),
                   proto.AMOTION_EVENT_ACTION_MOVE: (0, button, 1.0)}
        if coords is None or action not in btn_map:
            return False
        ab, btns, pres = btn_map[action]
        return self._send_control(proto.encode_touch_event(action, coords[0], coords[1], vw, vh, proto.POINTER_ID_GENERIC_FINGER, pres, ab, btns))

    def send_scroll(self, wx: float, wy: float, widget_w: int, widget_h: int, hscroll: float, vscroll: float) -> bool:
        """Widget koordinatındaki kaydırma olayını telefona iletir."""
        vw, vh = self._video_size
        coords = proto.map_widget_to_device_coords(wx, wy, widget_w, widget_h, vw, vh)
        return coords is not None and self._send_control(proto.encode_scroll_event(coords[0], coords[1], vw, vh, hscroll, vscroll))

    def send_keycode(self, keycode: int) -> bool:
        """Android tuş basma/bırakma (DOWN + UP) olay çiftini gönderir."""
        return self._send_control(proto.encode_keycode_event(proto.AKEY_EVENT_ACTION_DOWN, keycode) + proto.encode_keycode_event(proto.AKEY_EVENT_ACTION_UP, keycode))

    def send_text(self, text: str) -> bool:
        """UTF-8 metin girişini telefona enjekte eder."""
        return bool(text) and self._send_control(proto.encode_text_event(text))

    def _wakeup_via_adb(self, serial: str) -> None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            self._run_adb(["-s", serial, "shell", "input", "keyevent", str(proto.KEYCODE_WAKEUP)], None, 4.0)

    def set_screen_power(self, screen_on: bool) -> bool:
        """Telefon ekranının güç modunu (açık/kapalı) ayarlar."""
        ok = self._send_control(proto.encode_screen_power_mode(screen_on))
        if screen_on:
            with self._state_lock:
                serial = self._session.serial if self._session is not None else ""
            if serial:
                threading.Thread(target=self._wakeup_via_adb, args=(serial,), daemon=True).start()
        return ok

    def _stop_internal(self, *, notify: bool, expected: _Session | None = None) -> None:
        with self._state_lock:
            if expected is not None and self._session is not expected: return
            self._stop_event.set(); s, self._session = self._session, None
            self._video_size, self._device_name, self._video_widget = (0, 0), "", None
        if s is None: return
        _close_socket(s.video_sock)
        with self._ctrl_lock: _close_socket(s.ctrl_sock)
        if s.reader is not None and s.reader is not threading.current_thread(): s.reader.join(timeout=1.5)
        if s.pipeline is not None and s.gst is not None: s.pipeline.set_state(s.gst.State.NULL)
        _terminate_process(s.proc)
        with contextlib.suppress(OSError): s.stderr_file.close()
        if s.orig_screen_timeout is not None:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                self._run_adb(["-s", s.serial, "shell", "settings", "put", "system", "screen_off_timeout", str(s.orig_screen_timeout)], None, 3.0)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            self._run_adb(["-s", s.serial, "forward", "--remove", f"tcp:{s.port}"], None, 5.0)
        if notify: self._emit_state("stopped", _("Ekran yansıtma durduruldu."))

    def stop(self) -> None:
        """Tüm soket, thread, GStreamer hattı, süreç ve ADB yönlendirmelerini temizler."""
        self._stop_internal(notify=self._session is not None)


__all__ = ["EmbeddedScrcpyClient", "resolve_scrcpy_server_path"]
