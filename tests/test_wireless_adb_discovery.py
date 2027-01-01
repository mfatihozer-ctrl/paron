import socket
import time
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

from paron.engines import wireless_adb, wireless_adb_discovery as discovery


class WirelessDiscoveryTests(unittest.TestCase):
    def test_adb_pair_and_connect_filters_to_target_ip(self):
        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=["192.168.1.99:41111"]), patch.object(wireless_adb, "discover_kdeconnect_peer_ips", return_value=[]), patch.object(wireless_adb, "discover_dynamic_adb_endpoints", return_value=[]) as dynamic, patch.object(wireless_adb, "adb_connect_wireless") as connect:
            wireless_adb.adb_pair_and_connect("192.168.1.10:37123", "123456")
            connect.assert_not_called()
            dynamic.assert_called_once()
            self.assertEqual(dynamic.call_args.args, (["192.168.1.10"],))
            self.assertIsInstance(dynamic.call_args.kwargs.get("deadline"), float)

    def test_adb_pair_and_connect_ipv6_isolation_and_skips_kdeconnect(self):
        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=["192.168.1.99:41111", "[fe80::2]:41112"]), patch.object(wireless_adb, "discover_kdeconnect_peer_ips", return_value=["192.168.1.50"]) as kdeconnect, patch.object(wireless_adb, "discover_dynamic_adb_endpoints", return_value=["192.168.1.50:40001"]) as dynamic, patch.object(wireless_adb, "adb_connect_wireless") as connect:
            ok, endpoint, _msg = wireless_adb.adb_pair_and_connect("[fe80::1]:37123", "123456", fallback_ips=["192.168.1.60"])
            self.assertTrue(ok)
            self.assertEqual(endpoint, "")
            connect.assert_not_called()
            kdeconnect.assert_not_called()
            dynamic.assert_not_called()

        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=["192.168.1.99:41111", "[fe80::1]:42222"]), patch.object(wireless_adb, "adb_connect_wireless", return_value=(True, "connected")) as connect:
            ok, endpoint, _msg = wireless_adb.adb_pair_and_connect("[fe80::1]:37123", "123456")
            self.assertTrue(ok)
            self.assertEqual(endpoint, "[fe80::1]:42222")
            connect.assert_called_once_with("[fe80::1]:42222", timeout=8.0)

    def test_deadline_propagated_in_pair_and_dynamic_discovery(self):
        ticks = iter([10.0, 10.0, 10.0, 10.0])
        with patch.object(wireless_adb.time, "monotonic", side_effect=lambda: next(ticks)), patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=[]), patch.object(wireless_adb, "discover_dynamic_adb_endpoints", return_value=[]) as dynamic:
            wireless_adb.adb_pair_and_connect("192.168.1.10:37123", "123456", total_timeout=5.0)
            dynamic.assert_called_once_with(["192.168.1.10"], deadline=15.0)

        scan_ticks = iter([10.0, 14.95])
        with patch.object(discovery.time, "monotonic", side_effect=lambda: next(scan_ticks)), patch.object(discovery, "scan_open_tcp_ports", return_value=[30001]) as scan:
            endpoints = discovery.discover_dynamic_adb_endpoints(["192.168.1.10", "192.168.1.11"], deadline=15.0)
            self.assertEqual(endpoints, ["192.168.1.10:30001"])
            scan.assert_called_once_with("192.168.1.10", 30000, 49999, deadline=15.0)

        with patch.object(discovery.time, "monotonic", return_value=14.95):
            self.assertEqual(discovery.scan_open_tcp_ports("127.0.0.1", 30000, 30005, deadline=15.0), [])

    def test_adb_pair_and_connect_respects_total_timeout(self):
        ticks = iter([0.0, 0.0, 0.0, 0.0, 1.0, 1.0])
        with patch.object(wireless_adb.time, "monotonic", side_effect=lambda: next(ticks)), patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=["192.168.1.10:40001", "192.168.1.10:40002"]), patch.object(wireless_adb, "adb_connect_wireless", return_value=(False, "failed")) as connect:
            ok, endpoint, message = wireless_adb.adb_pair_and_connect("192.168.1.10:37123", "123456", total_timeout=1.0)
            self.assertTrue(ok)
            self.assertEqual(endpoint, "")
            self.assertIn("zaman aşımına", message)
            self.assertEqual(connect.call_count, 1)

    def test_parse_mdns_pairing_services(self):
        output = """List of discovered mDNS services
adb-1 _adb-tls-connect._tcp 192.168.1.2:38123
adb-2 _adb-tls-pairing._tcp 192.168.1.2:41231
adb-3 _adb-tls-pairing._tcp 192.168.1.3:41232
"""
        expected = ["192.168.1.2:41231", "192.168.1.3:41232"]
        self.assertEqual(wireless_adb.parse_mdns_pairing_services(output), expected)
        with patch.object(wireless_adb, "_run_adb_command", return_value=(True, 0, output)):
            self.assertEqual(wireless_adb.discover_mdns_pairing_endpoints(), expected)

    def test_adb_pair_and_connect_mdns_and_dynamic_fallback(self):
        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(False, "pair failed")), patch.object(wireless_adb, "adb_connect_wireless") as connect:
            self.assertEqual(wireless_adb.adb_pair_and_connect("192.168.1.2:41231", "123456"), (False, "", "pair failed"))
            connect.assert_not_called()

        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=["192.168.1.3:5555", "192.168.1.2:5555"]), patch.object(wireless_adb, "adb_connect_wireless", return_value=(True, "connected")) as connect:
            ok, endpoint, _ = wireless_adb.adb_pair_and_connect("192.168.1.2:41231", "123456")
            self.assertTrue(ok)
            self.assertEqual(endpoint, "192.168.1.2:5555")
            connect.assert_called_once_with(endpoint, timeout=8.0)

        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=[]), patch.object(wireless_adb, "discover_kdeconnect_peer_ips", return_value=[]), patch.object(wireless_adb, "discover_dynamic_adb_endpoints", return_value=["192.168.1.2:41231", "192.168.1.2:30001"]), patch.object(wireless_adb, "adb_connect_wireless", return_value=(True, "connected")) as connect:
            ok, endpoint, _ = wireless_adb.adb_pair_and_connect("192.168.1.2:41231", "123456")
            self.assertTrue(ok)
            self.assertEqual(endpoint, "192.168.1.2:30001")
            connect.assert_called_once_with(endpoint, timeout=8.0)

        with patch.object(wireless_adb, "adb_pair_wireless", return_value=(True, "paired")), patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=[]), patch.object(wireless_adb, "discover_kdeconnect_peer_ips", return_value=[]), patch.object(wireless_adb, "discover_dynamic_adb_endpoints", return_value=[]):
            ok, endpoint, msg = wireless_adb.adb_pair_and_connect("192.168.1.2:41231", "123456")
            self.assertTrue(ok)
            self.assertEqual(endpoint, "")
            self.assertIn("elle", msg)

    @patch("paron.engines.wireless_adb_discovery.subprocess.run", return_value=CompletedProcess([], 0, "0 0 192.168.1.2:1716 192.168.1.9:4444\n0 0 192.168.1.2:1716 127.0.0.1:22\n0 0 192.168.1.2:1716 239.1.1.1:1716\n", ""))
    @patch("builtins.open")
    def test_peer_ips_from_mounts_and_ss(self, open_mock, _run):
        from unittest.mock import mock_open
        open_mock.side_effect = mock_open(read_data="host /mnt fuse.sshfs kdeconnect@192.168.1.7:/ x\nhost /mnt2 fuse.sshfs kdeconnect@127.0.0.1:/ x\nhost /mnt3 fuse.sshfs kdeconnect@192.168.1.7:/ x\n")
        self.assertEqual(discovery.discover_kdeconnect_peer_ips(), ["192.168.1.7", "192.168.1.9"])

    def test_scan_local_listener_limit_and_invalid_ip(self):
        listeners = []
        for _ in range(3):
            s = socket.socket()
            s.bind(("127.0.0.1", 0)); s.listen()
            listeners.append(s)
        try:
            ports = sorted(s.getsockname()[1] for s in listeners)
            found = discovery.scan_open_tcp_ports("127.0.0.1", ports[0], ports[-1], max_open_ports=1)
            self.assertEqual(len(found), 1)
            self.assertEqual(discovery.scan_open_tcp_ports("not-an-ip"), [])
        finally:
            for s in listeners: s.close()

    @patch.object(wireless_adb, "discover_dynamic_adb_endpoints")
    @patch.object(wireless_adb, "discover_lan_adb_5555_endpoints", return_value=[])
    @patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=["192.168.1.2:5555"])
    @patch.object(wireless_adb, "adb_connect_wireless", return_value=(True, "ok"))
    def test_reconnect_first_stage_success_skips_dynamic(self, _connect, _mdns, _lan, dynamic):
        self.assertEqual(wireless_adb.auto_reconnect_wireless([]), ["192.168.1.2:5555"])
        dynamic.assert_not_called()

    @patch.object(wireless_adb, "discover_dynamic_adb_endpoints", return_value=[f"192.168.1.2:{p}" for p in range(30000, 30010)])
    @patch.object(wireless_adb, "discover_kdeconnect_peer_ips", return_value=["192.168.1.2"])
    @patch.object(wireless_adb, "discover_lan_adb_5555_endpoints", return_value=[])
    @patch.object(wireless_adb, "discover_mdns_adb_endpoints", return_value=[])
    @patch.object(wireless_adb, "adb_connect_wireless")
    def test_reconnect_dynamic_caps_candidates_and_skips_connected_host_ports(self, connect, *_mocks):
        connect.side_effect = lambda ep, timeout=2.0: (ep.endswith(":30001"), "ok")
        result = wireless_adb.auto_reconnect_wireless([])
        self.assertEqual(result, ["192.168.1.2:30001"])
        self.assertEqual(connect.call_count, 2)


if __name__ == "__main__":
    unittest.main()
