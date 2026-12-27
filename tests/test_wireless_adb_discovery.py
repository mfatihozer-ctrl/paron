import socket
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

from paron.engines import wireless_adb, wireless_adb_discovery as discovery


class WirelessDiscoveryTests(unittest.TestCase):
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
