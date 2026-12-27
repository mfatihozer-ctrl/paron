import hashlib
import os
import socket
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from paron.engines import native_kdeconnect_cert as cert_mod
from paron.engines import native_kdeconnect_proto as proto
from paron.engines.native_kdeconnect import NativeKdeConnectEngine, KdeDeviceState
from paron.engines.native_kdeconnect_cert import CertificateStore


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.03) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class CertificateStoreTests(unittest.TestCase):
    def test_identity_idempotency_permissions_trust_traversal_and_custom_ips(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = CertificateStore(Path(tmp))
            identity1 = store.ensure_identity()
            device_id, cert_path, key_path = identity1
            cert_bytes = cert_path.read_bytes()
            key_bytes = key_path.read_bytes()

            # Idempotency
            identity2 = store.ensure_identity()
            self.assertEqual(identity2, identity1)
            self.assertEqual(cert_path.read_bytes(), cert_bytes)
            self.assertEqual(key_path.read_bytes(), key_bytes)

            # privateKey.pem 0o600 permission
            self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)

            # Path traversal rejection
            with self.assertRaises(ValueError):
                store.save_trusted_cert("../escape", b"bad")
            with self.assertRaises(ValueError):
                store.save_trusted_cert("sub/escape", b"bad")
            self.assertFalse(store.is_trusted("../escape"))
            self.assertIsNone(store.get_trusted_cert_pem("../escape"))

            # Positive & negative peer certificate verification
            own_der = ssl.PEM_cert_to_DER_cert(cert_bytes.decode("ascii"))
            store.save_trusted_cert("peer-1", own_der)
            self.assertTrue(store.is_trusted("peer-1"))
            self.assertTrue(store.verify_peer_cert("peer-1", own_der))

            other_store = CertificateStore(Path(tmp) / "other")
            _, other_cert_path, _ = other_store.ensure_identity()
            other_der = ssl.PEM_cert_to_DER_cert(other_cert_path.read_text(encoding="ascii"))
            self.assertFalse(store.verify_peer_cert("peer-1", other_der))
            self.assertFalse(store.verify_peer_cert("unknown-peer", own_der))

            # custom_ips.json persistence across store instances
            store.save_custom_ips(["127.0.0.1", "127.0.0.1", "192.168.1.42", "phone.local"])
            self.assertTrue((Path(tmp) / "custom_ips.json").is_file())
            reloaded = CertificateStore(Path(tmp))
            self.assertEqual(reloaded.load_custom_ips(), ["127.0.0.1", "192.168.1.42", "phone.local"])


class ProtocolTests(unittest.TestCase):
    def test_packet_edge_cases_utf8_and_share_file_top_level_fields(self):
        turkish = "ğüşıöçĞÜŞİÖÇ - Paron Türkçe Testi"
        pkt = proto.make_packet("kdeconnect.ping", {"message": turkish}, packet_id=42)
        serialized = proto.serialize_packet(pkt)
        self.assertTrue(serialized.endswith(b"\n"))
        self.assertEqual(proto.parse_packet_line(serialized), pkt)

        # Malformed JSON, missing body, non-dict, invalid UTF-8, empty input
        self.assertIsNone(proto.parse_packet_line(b"{broken-json"))
        self.assertIsNone(proto.parse_packet_line('{"type":"kdeconnect.ping"}'))
        self.assertIsNone(proto.parse_packet_line('{"type":"kdeconnect.ping","body":"not-a-dict"}'))
        self.assertIsNone(proto.parse_packet_line("[1, 2, 3]"))
        self.assertIsNone(proto.parse_packet_line(b"\xff\xfe"))
        self.assertIsNone(proto.parse_packet_line(b"   \n"))

        # make_share_file_packet top-level payloadSize & payloadTransferInfo
        file_pkt = proto.make_share_file_packet("rapor_şğiüöç.pdf", 12345, 1739)
        self.assertEqual(file_pkt["type"], "kdeconnect.share.request")
        self.assertEqual(file_pkt["body"]["filename"], "rapor_şğiüöç.pdf")
        self.assertEqual(file_pkt["payloadSize"], 12345)
        self.assertEqual(file_pkt["payloadTransferInfo"], {"port": 1739})


class LocalhostEngineIntegrationTests(unittest.TestCase):
    def test_scan_as_detected_filters_non_mobile_device_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = NativeKdeConnectEngine(Path(tmp))
            kinds = ("phone", "tablet", "laptop", "desktop", "tv")
            engine.scan_devices = lambda: [
                KdeDeviceState(f"dev-{kind}", f"Name-{kind}", kind, True, False) for kind in kinds
            ]
            self.assertEqual(
                [d.identities[0].value for d in engine.scan_as_detected()],
                ["dev-phone", "dev-tablet"],
            )

    def _pair_engines(self, tmp: str) -> tuple[NativeKdeConnectEngine, NativeKdeConnectEngine]:
        engine_a = NativeKdeConnectEngine(Path(tmp) / "a", device_name="Paron-A", udp_port=0, tcp_port_range=(0, 0), bind_host="127.0.0.1")
        engine_b = NativeKdeConnectEngine(Path(tmp) / "b", device_name="Paron-B", udp_port=0, tcp_port_range=(0, 0), bind_host="127.0.0.1")
        engine_a.start_monitoring(lambda: None)
        engine_b.start_monitoring(lambda: None)
        self.assertTrue(engine_a.is_available())
        self.assertTrue(engine_b.is_available())
        self.assertGreater(engine_a.tcp_port, 0)
        self.assertGreater(engine_b.tcp_port, 0)

        self.assertTrue(engine_a.connect_to_peer("127.0.0.1", engine_b.tcp_port))
        self.assertTrue(
            _wait_until(
                lambda: (
                    (sa := engine_a.get_device_state(engine_b.device_id)) is not None
                    and sa.is_reachable
                    and (sb := engine_b.get_device_state(engine_a.device_id)) is not None
                    and sb.is_reachable
                )
            )
        )

        # Wait until cert probe completes so engine_a has engine_b's DER cert cached
        self.assertIsNotNone(engine_a._get_or_wait_peer_cert(engine_b.device_id, timeout=3.0))
        self.assertIsNotNone(engine_b._get_or_wait_peer_cert(engine_a.device_id, timeout=3.0))

        self.assertTrue(engine_a.request_pairing(engine_b.device_id))
        self.assertTrue(
            _wait_until(
                lambda: (p := engine_b._peers.get(engine_a.device_id)) is not None and p.pair_requested_by_peer
            )
        )
        self.assertTrue(engine_b.accept_pairing(engine_a.device_id))
        self.assertTrue(
            _wait_until(
                lambda: (
                    (sa := engine_a.get_device_state(engine_b.device_id)) is not None
                    and sa.is_paired
                    and (sb := engine_b.get_device_state(engine_a.device_id)) is not None
                    and sb.is_paired
                )
            )
        )
        return engine_a, engine_b

    def test_pairing_plugins_notifications_and_real_tls_file_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine_a = engine_b = None
            try:
                engine_a, engine_b = self._pair_engines(tmp)
                peer_b = engine_b.device_id
                peer_a = engine_a.device_id

                # trusted/<peer_id>.pem saved on both sides
                self.assertTrue((Path(tmp) / "a" / "kdeconnect" / "trusted" / f"{peer_b}.pem").is_file())
                self.assertTrue((Path(tmp) / "b" / "kdeconnect" / "trusted" / f"{peer_a}.pem").is_file())

                # send_ping & ring_device
                self.assertTrue(engine_a.send_ping(peer_b, "Selam Paron"))
                self.assertTrue(
                    _wait_until(lambda: engine_b._peers[peer_a].last_ping_message == "Selam Paron")
                )
                self.assertTrue(engine_a.ring_device(peer_b))

                # share_url & share_text
                self.assertTrue(engine_a.share_url(peer_b, "https://paron.example/docs"))
                self.assertTrue(engine_a.share_text(peer_b, "Türkçe metin: ğüşıöç"))
                self.assertTrue(_wait_until(lambda: len(engine_b._peers[peer_a].received_shares) >= 2))
                bodies = [pkt["body"] for pkt in engine_b._peers[peer_a].received_shares]
                self.assertIn({"url": "https://paron.example/docs"}, bodies)
                self.assertIn({"text": "Türkçe metin: ğüşıöç"}, bodies)

                # send_clipboard
                with patch("paron.engines.native_kdeconnect._read_system_clipboard", return_value="Pano-UTF8-ŞĞÜ"):
                    self.assertTrue(engine_a.send_clipboard(peer_b))
                self.assertTrue(
                    _wait_until(lambda: engine_b._peers[peer_a].last_clipboard == "Pano-UTF8-ŞĞÜ")
                )

                # Battery update
                self.assertTrue(
                    engine_a._send_packet(
                        peer_b,
                        proto.make_packet("kdeconnect.battery", {"currentCharge": 78, "isCharging": True}),
                    )
                )
                self.assertTrue(
                    _wait_until(
                        lambda: (st := engine_b.get_device_state(peer_a)) is not None
                        and st.battery_level == 78
                        and st.is_charging is True
                    )
                )

                # Notification receive + reply_notification + dismiss_notification
                self.assertTrue(
                    engine_b._send_packet(
                        peer_a,
                        proto.make_packet(
                            "kdeconnect.notification",
                            {
                                "id": "notif-42",
                                "appName": "Mesajlar",
                                "title": "Deneme",
                                "text": "Merhaba!",
                                "requestReplyId": "reply-42",
                            },
                        ),
                    )
                )
                self.assertTrue(_wait_until(lambda: len(engine_a.list_notifications(peer_b)) == 1))
                notif = engine_a.list_notifications(peer_b)[0]
                self.assertEqual(notif.notification_id, "notif-42")
                self.assertEqual(notif.reply_id, "reply-42")
                self.assertTrue(engine_a.reply_notification(peer_b, "reply-42", "Aldım"))
                self.assertTrue(engine_a.dismiss_notification(peer_b, "notif-42"))
                self.assertEqual(engine_a.list_notifications(peer_b), [])

                # ensure_sftp_mounted -> None
                self.assertIsNone(engine_a.ensure_sftp_mounted(peer_b))

                # Real TCP+TLS share_file payload verification with SHA-256
                payload = b"Paron-TLS-Payload-\xc5\x9f\xc4\x9f\xc3\xbc\xc3\xb6\xc3\xa7-" * 8192
                expected_sha256 = hashlib.sha256(payload).hexdigest()
                file_path = Path(tmp) / "gonderilen_dosya.bin"
                file_path.write_bytes(payload)

                shares_before = len(engine_b._peers[peer_a].received_shares)
                self.assertTrue(engine_a.share_file(peer_b, file_path))
                self.assertTrue(
                    _wait_until(lambda: len(engine_b._peers[peer_a].received_shares) > shares_before)
                )
                file_pkt = next(
                    pkt
                    for pkt in engine_b._peers[peer_a].received_shares[shares_before:]
                    if pkt.get("body", {}).get("filename") == file_path.name
                )
                payload_port = int(file_pkt["payloadTransferInfo"]["port"])
                payload_size = int(file_pkt["payloadSize"])
                self.assertEqual(payload_size, len(payload))

                tls_ctx = engine_b._cert_store.build_ssl_context(server_side=False, peer_id=peer_a)
                raw = socket.create_connection(("127.0.0.1", payload_port), timeout=5.0)
                tls_sock = None
                received = bytearray()
                try:
                    tls_sock = tls_ctx.wrap_socket(raw, server_side=False)
                    tls_sock.settimeout(5.0)
                    while chunk := tls_sock.recv(65536):
                        received.extend(chunk)
                finally:
                    cert_mod.close_quietly(tls_sock or raw)

                self.assertEqual(len(received), payload_size)
                self.assertEqual(hashlib.sha256(bytes(received)).hexdigest(), expected_sha256)
            finally:
                if engine_a is not None:
                    engine_a.stop_monitoring()
                if engine_b is not None:
                    engine_b.stop_monitoring()

    def test_mitm_rejection_and_unpair_removes_trust(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine_a = engine_b = None
            rogue_raw = rogue_tls = None
            try:
                engine_a, engine_b = self._pair_engines(tmp)
                peer_a = engine_a.device_id
                peer_b = engine_b.device_id

                # Disconnect engine_a cleanly while keeping engine_b trusting peer_a
                engine_a.stop_monitoring()
                self.assertTrue(
                    _wait_until(lambda: not engine_b.get_device_state(peer_a).is_reachable)
                )
                self.assertTrue(engine_b._cert_store.is_trusted(peer_a))

                # Rogue client spoofing peer_a's device_id with a different certificate
                rogue_store = CertificateStore(Path(tmp) / "rogue")
                rogue_store.ensure_identity()
                rogue_raw = socket.create_connection(("127.0.0.1", engine_b.tcp_port), timeout=3.0)
                rogue_raw.settimeout(3.0)
                rogue_raw.sendall(proto.serialize_identity(peer_a, "Sahte-Cihaz", 55555))
                reply_line = cert_mod.recv_identity_line(rogue_raw)
                self.assertIsNotNone(reply_line)

                # KDE Connect: incoming -> TLS client (b), connector -> TLS server (rogue)
                rogue_ctx = rogue_store.build_ssl_context(server_side=True)
                rejected = False
                try:
                    rogue_tls = rogue_ctx.wrap_socket(rogue_raw, server_side=True)
                    rogue_tls.settimeout(1.0)
                    # Even if TLS handshake finishes before server-side cert check/alert,
                    # engine_b must immediately reject & close the socket and remain unreachable.
                    try:
                        data = rogue_tls.recv(1024)
                        if data == b"":
                            rejected = True
                    except (OSError, ssl.SSLError):
                        rejected = True
                except (OSError, ssl.SSLError):
                    rejected = True

                self.assertTrue(rejected)
                time.sleep(0.1)
                self.assertFalse(engine_b.get_device_state(peer_a).is_reachable)

                # Now unpair on engine_b and verify trust is removed
                self.assertTrue(engine_b.unpair(peer_a))
                self.assertFalse(engine_b._cert_store.is_trusted(peer_a))
                self.assertFalse((Path(tmp) / "b" / "kdeconnect" / "trusted" / f"{peer_a}.pem").exists())
                self.assertFalse(engine_b.get_device_state(peer_a).is_paired)

                # Also verify unpair propagation when both engines are connected
                engine_a.start_monitoring(lambda: None)
                self.assertTrue(engine_a.connect_to_peer("127.0.0.1", engine_b.tcp_port))
                self.assertTrue(
                    _wait_until(
                        lambda: (st := engine_b.get_device_state(peer_a)) is not None and st.is_reachable
                    )
                )
                self.assertTrue(engine_a.unpair(peer_b))
                self.assertFalse(engine_a._cert_store.is_trusted(peer_b))
                self.assertFalse(engine_a.get_device_state(peer_b).is_paired)
            finally:
                cert_mod.close_quietly(rogue_tls or rogue_raw)
                if engine_a is not None:
                    engine_a.stop_monitoring()
                if engine_b is not None:
                    engine_b.stop_monitoring()


if __name__ == "__main__":
    unittest.main()
