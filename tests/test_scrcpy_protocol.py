"""`scrcpy_protocol` ve `EmbeddedScrcpyClient` için birim testleri."""

from __future__ import annotations

import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from paron.engines import embedded_scrcpy as emb
from paron.engines import scrcpy_protocol as proto


class ScrcpyProtocolTests(unittest.TestCase):
    def test_encode_keycode_event(self):
        pkt = proto.encode_keycode_event(
            proto.AKEY_EVENT_ACTION_DOWN,
            proto.KEYCODE_ENTER,
            repeat=2,
            metastate=7,
        )
        self.assertEqual(len(pkt), 14)
        self.assertEqual(
            struct.unpack(">BBiii", pkt),
            (proto.TYPE_INJECT_KEYCODE, proto.AKEY_EVENT_ACTION_DOWN, proto.KEYCODE_ENTER, 2, 7),
        )

    def test_encode_text_event_with_turkish_utf8(self):
        for text in ("paron", "İstanbul şğüöç İŞĞÜÖÇ"):
            pkt = proto.encode_text_event(text)
            utf8_bytes = text.encode("utf-8")
            self.assertEqual(len(pkt), 5 + len(utf8_bytes))
            msg_type, length = struct.unpack(">BI", pkt[:5])
            self.assertEqual(msg_type, proto.TYPE_INJECT_TEXT)
            self.assertEqual(length, len(utf8_bytes))
            self.assertEqual(pkt[5:], utf8_bytes)

    def test_encode_touch_event_pressure_and_clamp(self):
        down = proto.encode_touch_event(
            proto.AMOTION_EVENT_ACTION_DOWN,
            x=-15,
            y=9999,
            screen_w=1080,
            screen_h=2400,
            pointer_id=proto.POINTER_ID_GENERIC_FINGER,
            pressure=2.5,
            action_button=proto.AMOTION_EVENT_BUTTON_PRIMARY,
            buttons=proto.AMOTION_EVENT_BUTTON_PRIMARY,
        )
        self.assertEqual(len(down), 32)
        fields = struct.unpack(">BBqiiHHHII", down)
        self.assertEqual(fields[0], proto.TYPE_INJECT_TOUCH_EVENT)
        self.assertEqual(fields[1], proto.AMOTION_EVENT_ACTION_DOWN)
        self.assertEqual(fields[2], proto.POINTER_ID_GENERIC_FINGER)
        self.assertEqual(fields[3:7], (0, 2399, 1080, 2400))
        self.assertEqual(fields[7], 0xFFFF)
        self.assertEqual(fields[8:], (proto.AMOTION_EVENT_BUTTON_PRIMARY, proto.AMOTION_EVENT_BUTTON_PRIMARY))

        up = proto.encode_touch_event(
            proto.AMOTION_EVENT_ACTION_UP,
            x=100,
            y=200,
            screen_w=1080,
            screen_h=2400,
            pressure=-1.0,
        )
        self.assertEqual(len(up), 32)
        up_fields = struct.unpack(">BBqiiHHHII", up)
        self.assertEqual(up_fields[1], proto.AMOTION_EVENT_ACTION_UP)
        self.assertEqual(up_fields[7], 0)

    def test_encode_scroll_event_clamp(self):
        pkt = proto.encode_scroll_event(50, 60, 1080, 2400, hscroll=-2.5, vscroll=2.5)
        self.assertEqual(len(pkt), 21)
        fields = struct.unpack(">BiiHHhhI", pkt)
        self.assertEqual(fields[0], proto.TYPE_INJECT_SCROLL_EVENT)
        self.assertEqual(fields[1:5], (50, 60, 1080, 2400))
        self.assertEqual(fields[5:7], (-32768, 32767))

        pkt_zero = proto.encode_scroll_event(10, 20, 100, 200, hscroll=0.0, vscroll=1.0)
        self.assertEqual(struct.unpack(">BiiHHhhI", pkt_zero)[5:7], (0, 32767))

    def test_encode_back_or_screen_on(self):
        down_pkt = proto.encode_back_or_screen_on(proto.AKEY_EVENT_ACTION_DOWN)
        up_pkt = proto.encode_back_or_screen_on(proto.AKEY_EVENT_ACTION_UP)
        self.assertEqual(down_pkt, struct.pack(">BB", proto.TYPE_BACK_OR_SCREEN_ON, proto.AKEY_EVENT_ACTION_DOWN))
        self.assertEqual(up_pkt, struct.pack(">BB", proto.TYPE_BACK_OR_SCREEN_ON, proto.AKEY_EVENT_ACTION_UP))

    def test_encode_screen_power_mode(self):
        on_pkt = proto.encode_screen_power_mode(True)
        off_pkt = proto.encode_screen_power_mode(False)
        self.assertEqual(len(on_pkt), 2)
        self.assertEqual(len(off_pkt), 2)
        self.assertEqual(on_pkt, struct.pack(">BB", proto.TYPE_SET_DISPLAY_POWER, 1))
        self.assertEqual(off_pkt, struct.pack(">BB", proto.TYPE_SET_DISPLAY_POWER, 0))

    def test_parse_codec_meta_and_invalid_length(self):
        raw = struct.pack(">III", 0x68323634, 1080, 2400)
        self.assertEqual(proto.parse_codec_meta(raw), (0x68323634, 1080, 2400))
        for bad in (b"", b"short", b"x" * 13):
            with self.assertRaises(ValueError):
                proto.parse_codec_meta(bad)

    def test_parse_frame_header_and_invalid_length(self):
        pts_val = 0x123456789ABCDEF & ((1 << 62) - 1)
        header = struct.pack(">QI", pts_val | (1 << 63) | (1 << 62), 4096)
        self.assertEqual(proto.parse_frame_header(header), (pts_val, True, True, 4096))

        header_data_only = struct.pack(">QI", 98765, 512)
        self.assertEqual(proto.parse_frame_header(header_data_only), (98765, False, False, 512))

        for bad in (b"", b"short", b"x" * 13):
            with self.assertRaises(ValueError):
                proto.parse_frame_header(bad)

    def test_map_widget_to_device_coords(self):
        # Portrait widget -> portrait device (exact aspect)
        self.assertEqual(proto.map_widget_to_device_coords(0, 0, 400, 800, 200, 400), (0, 0))
        self.assertEqual(proto.map_widget_to_device_coords(399, 799, 400, 800, 200, 400), (199, 399))

        # Landscape widget -> landscape device (exact aspect)
        self.assertEqual(proto.map_widget_to_device_coords(0, 0, 800, 400, 1600, 800), (0, 0))
        self.assertEqual(proto.map_widget_to_device_coords(799, 399, 800, 400, 1600, 800), (1598, 798))
        self.assertEqual(proto.map_widget_to_device_coords(799.5, 399.5, 800, 400, 1600, 800), (1599, 799))

        # Portrait widget, landscape video -> vertical letterbox bars (y in [0..300) and [500..800) are None)
        self.assertIsNone(proto.map_widget_to_device_coords(200, 100, 400, 800, 400, 200))
        self.assertIsNone(proto.map_widget_to_device_coords(200, 750, 400, 800, 400, 200))
        self.assertEqual(proto.map_widget_to_device_coords(0, 300, 400, 800, 400, 200), (0, 0))
        self.assertEqual(proto.map_widget_to_device_coords(200, 400, 400, 800, 400, 200), (200, 100))

        # Landscape widget, portrait video -> horizontal pillarbox bars
        self.assertIsNone(proto.map_widget_to_device_coords(100, 200, 800, 400, 200, 400))
        self.assertEqual(proto.map_widget_to_device_coords(300, 0, 800, 400, 200, 400), (0, 0))

        # Zero dimensions
        self.assertIsNone(proto.map_widget_to_device_coords(0, 0, 0, 100, 100, 100))
        self.assertIsNone(proto.map_widget_to_device_coords(0, 0, 100, 0, 100, 100))
        self.assertIsNone(proto.map_widget_to_device_coords(0, 0, 100, 100, 0, 100))
        self.assertIsNone(proto.map_widget_to_device_coords(0, 0, 100, 100, 100, 0))


def _make_fake_gst(widget: object) -> tuple[MagicMock, MagicMock]:
    """`EmbeddedScrcpyClient` için asgari GStreamer + GTK mock nesnelerini üretir."""
    gst = MagicMock()
    gst.State.PLAYING = "PLAYING"
    gst.State.NULL = "NULL"
    gst.StateChangeReturn.FAILURE = "FAILURE"
    gst.StateChangeReturn.SUCCESS = "SUCCESS"
    gst.FlowReturn.OK = "OK"
    gst.BufferFlags.DELTA_UNIT = 1
    gst.ElementFactory.find.return_value = True

    pipeline = MagicMock()
    appsrc = MagicMock()
    sink = MagicMock()
    sink.props.widget = widget
    sink.get_static_pad.return_value = None
    pipeline.get_by_name.side_effect = lambda name: appsrc if name == "src" else sink
    pipeline.set_state.return_value = gst.StateChangeReturn.SUCCESS
    gst.parse_launch.return_value = pipeline
    return gst, pipeline


class EmbeddedScrcpyClientTests(unittest.TestCase):
    def test_resolve_scrcpy_server_path_fallback_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = root / "custom-server"
            sys_jar = root / "usr_share_scrcpy"
            paron_jar = root / "usr_share_paron"
            repo_jar = root / "repo_data"

            # 1. custom_path verilmisse var olmasa bile dogrudan doner
            self.assertEqual(emb.resolve_scrcpy_server_path(custom), custom)

            with (
                patch.object(emb, "_SYSTEM_SERVER_JAR", sys_jar),
                patch.object(emb, "_PARON_SERVER_JAR", paron_jar),
                patch.object(emb, "_REPO_SERVER_JAR", repo_jar),
            ):
                # 5. Hicbiri yoksa varsayilan sistem yolunu dondurur
                self.assertEqual(emb.resolve_scrcpy_server_path(), sys_jar)

                # 4. Yalnizca repo ici data/scrcpy-server varsa onu dondurur
                repo_jar.touch()
                self.assertEqual(emb.resolve_scrcpy_server_path(), repo_jar)

                # 3. Paron paketi yedeği (/usr/share/paron/scrcpy-server) repo yolundan onceliklidir
                paron_jar.touch()
                self.assertEqual(emb.resolve_scrcpy_server_path(), paron_jar)

                # 2. Sistemdeki /usr/share/scrcpy/scrcpy-server en yuksek oncelige sahiptir
                sys_jar.touch()
                self.assertEqual(emb.resolve_scrcpy_server_path(), sys_jar)

                # EmbeddedScrcpyClient varsayilan baslatmada resolve_scrcpy_server_path kullanir
                client_default = emb.EmbeddedScrcpyClient()
                self.assertEqual(client_default._server_jar, sys_jar)

                # server_path veya server_jar ile ozel yol gecilebilir
                self.assertEqual(emb.EmbeddedScrcpyClient(server_path=custom)._server_jar, custom)
                self.assertEqual(emb.EmbeddedScrcpyClient(server_jar=custom)._server_jar, custom)

    def test_is_supported_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            jar = Path(tmp) / "scrcpy-server"
            client = emb.EmbeddedScrcpyClient(server_jar=jar)

            # Eksik server_jar -> False
            with (
                patch("paron.engines.embedded_scrcpy.shutil.which", return_value="/usr/bin/adb"),
                patch("paron.engines.embedded_scrcpy._load_gi", return_value=(_make_fake_gst(object())[0], object())),
            ):
                self.assertFalse(client.is_supported())

            jar.touch()

            # Eksik adb -> False
            with (
                patch("paron.engines.embedded_scrcpy.shutil.which", return_value=None),
                patch("paron.engines.embedded_scrcpy._load_gi", return_value=(_make_fake_gst(object())[0], object())),
            ):
                self.assertFalse(client.is_supported())

            # Eksik GStreamer/GTK -> False
            with (
                patch("paron.engines.embedded_scrcpy.shutil.which", return_value="/usr/bin/adb"),
                patch("paron.engines.embedded_scrcpy._load_gi", return_value=None),
            ):
                self.assertFalse(client.is_supported())

            # Tüm gereksinimler tamam -> True
            gst, _pipeline = _make_fake_gst(object())
            with (
                patch("paron.engines.embedded_scrcpy.shutil.which", return_value="/usr/bin/adb"),
                patch("paron.engines.embedded_scrcpy._load_gi", return_value=(gst, object())),
            ):
                self.assertTrue(client.is_supported())

    def test_start_control_events_and_stop_with_mock_tcp_server(self):
        fake_widget = object()
        gst, pipeline = _make_fake_gst(fake_widget)

        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(4)
        srv_sock.settimeout(2.0)
        srv_port = int(srv_sock.getsockname()[1])

        received_ctrl = bytearray()
        ctrl_done = threading.Event()
        accepted_sockets: list[socket.socket] = []

        def tcp_server() -> None:
            try:
                video_conn, _ = srv_sock.accept()
                accepted_sockets.append(video_conn)
                device_meta = b"Pixel_Test".ljust(proto.DEVICE_META_SIZE, b"\x00")
                codec_meta = struct.pack(">III", 0x68323634, 1080, 2400)
                video_conn.sendall(b"\x00" + device_meta + codec_meta)

                ctrl_conn, _ = srv_sock.accept()
                accepted_sockets.append(ctrl_conn)
                ctrl_conn.settimeout(2.0)
                while not ctrl_done.is_set():
                    try:
                        chunk = ctrl_conn.recv(4096)
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    if not chunk:
                        break
                    received_ctrl.extend(chunk)
            finally:
                for conn in accepted_sockets:
                    try:
                        conn.close()
                    except OSError:
                        pass

        server_thread = threading.Thread(target=tcp_server, daemon=True)
        server_thread.start()

        adb_calls: list[list[str]] = []
        resolutions: list[tuple[int, int]] = []
        states: list[tuple[str, str]] = []

        def fake_subprocess_run(cmd, **_kwargs):
            adb_calls.append(list(cmd))
            return MagicMock(returncode=0, stderr=b"")

        fake_proc = MagicMock()
        fake_proc.poll.return_value = None

        real_open_tcp = emb._open_tcp

        with tempfile.TemporaryDirectory() as tmp:
            jar = Path(tmp) / "scrcpy-server"
            jar.touch()
            client = emb.EmbeddedScrcpyClient(server_jar=jar)

            try:
                with (
                    patch("paron.engines.embedded_scrcpy.shutil.which", return_value="/usr/bin/adb"),
                    patch("paron.engines.embedded_scrcpy._load_gi", return_value=(gst, object())),
                    patch("paron.engines.embedded_scrcpy.subprocess.run", side_effect=fake_subprocess_run),
                    patch("paron.engines.embedded_scrcpy.subprocess.Popen", return_value=fake_proc),
                    patch(
                        "paron.engines.embedded_scrcpy._open_tcp",
                        side_effect=lambda _port, timeout: real_open_tcp(srv_port, timeout),
                    ),
                ):
                    ok, widget, _msg = client.start(
                        "ABC123",
                        on_state_change=lambda st, m: states.append((st, m)),
                        on_resolution=lambda w, h: resolutions.append((w, h)),
                    )
                    self.assertTrue(ok)
                    self.assertIs(widget, fake_widget)
                    self.assertEqual(client.video_size, (1080, 2400))
                    self.assertEqual(resolutions, [(1080, 2400)])
                    self.assertTrue(client.is_running)

                    self.assertTrue(client.send_touch(proto.AMOTION_EVENT_ACTION_DOWN, 200, 400, 400, 800))
                    self.assertTrue(client.send_keycode(proto.KEYCODE_HOME))
                    self.assertTrue(client.send_text("Merhaba İstanbul"))
                    self.assertTrue(client.send_scroll(200, 400, 400, 800, 0.5, -0.5))
                    self.assertTrue(client.set_screen_power(False))

                    expected_ctrl = (
                        proto.encode_touch_event(
                            proto.AMOTION_EVENT_ACTION_DOWN,
                            540,
                            1200,
                            1080,
                            2400,
                            proto.POINTER_ID_GENERIC_FINGER,
                            1.0,
                            proto.AMOTION_EVENT_BUTTON_PRIMARY,
                            proto.AMOTION_EVENT_BUTTON_PRIMARY,
                        )
                        + proto.encode_keycode_event(proto.AKEY_EVENT_ACTION_DOWN, proto.KEYCODE_HOME)
                        + proto.encode_keycode_event(proto.AKEY_EVENT_ACTION_UP, proto.KEYCODE_HOME)
                        + proto.encode_text_event("Merhaba İstanbul")
                        + proto.encode_scroll_event(540, 1200, 1080, 2400, 0.5, -0.5)
                        + proto.encode_screen_power_mode(False)
                    )

                    client.stop()
            finally:
                ctrl_done.set()
                srv_sock.close()
                server_thread.join(timeout=2.0)

        self.assertEqual(bytes(received_ctrl), expected_ctrl)
        self.assertFalse(client.is_running)
        self.assertEqual(client.video_size, (0, 0))
        pipeline.set_state.assert_called_with(gst.State.NULL)
        fake_proc.terminate.assert_called_once()

        forward_add = next(c for c in adb_calls if "forward" in c and "--remove" not in c)
        forward_spec = next(arg for arg in forward_add if arg.startswith("tcp:"))
        forward_remove = next(c for c in adb_calls if "forward" in c and "--remove" in c)
        self.assertIn(forward_spec, forward_remove)
        self.assertEqual([st for st, _ in states], ["connecting", "running", "stopped"])

    def test_set_screen_power_true_triggers_adb_wakeup(self):
        client = emb.EmbeddedScrcpyClient()
        sent: list[bytes] = []
        done = threading.Event()
        adb_cmds: list[list[str]] = []

        def fake_run_adb(args, _err=None, _timeout=10.0):
            adb_cmds.append(list(args))
            done.set()

        client._stop_event.clear()
        client._session = emb._Session(serial="SER123", port=5555, stderr_file=MagicMock(), ctrl_sock=MagicMock())
        with (
            patch.object(client, "_send_control", side_effect=lambda p: sent.append(p) or True),
            patch.object(client, "_run_adb", side_effect=fake_run_adb),
        ):
            self.assertTrue(client.set_screen_power(True))
            self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(sent, [proto.encode_screen_power_mode(True)])
        self.assertEqual(adb_cmds, [["-s", "SER123", "shell", "input", "keyevent", "224"]])


if __name__ == "__main__":
    unittest.main()
