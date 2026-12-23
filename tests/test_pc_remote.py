from __future__ import annotations

import unittest
from unittest.mock import patch

from daily_pilot.cli import build_parser
from daily_pilot.pc import host as pc_host


class TestPcRemote(unittest.TestCase):
    def test_filter_lan_ips(self) -> None:
        raw = [
            "127.0.0.1",
            "169.254.12.34",
            "198.18.0.1",      # Clash Fake-IP
            "198.19.255.2",    # Clash Fake-IP upper range
            "100.64.0.10",     # Tailscale CGNAT (stored separately)
            "100.100.100.100", # Tailscale CGNAT
            "8.8.8.8",         # Public IP
            "192.168.1.10",
            "192.168.1.10",    # duplicate
            "10.0.0.8",
            "172.16.5.4",
            "not-an-ip",
        ]
        self.assertEqual(pc_host.filter_lan_ips(raw), ["192.168.1.10", "10.0.0.8", "172.16.5.4"])
        self.assertTrue(pc_host.is_tailscale_ip("100.64.0.10"))
        self.assertFalse(pc_host.is_tailscale_ip("192.168.1.10"))

    def test_parse_darwin_ifconfig_skips_virtual_bridges(self) -> None:
        sample = """
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en1: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.1.150 netmask 0xffffff00 broadcast 192.168.1.255
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.64.0.10 --> 100.64.0.10 netmask 0xffffffff
utun1024: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 9000
\tinet 198.18.0.1 --> 198.18.0.1 netmask 0xffff0000
bridge100: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.64.1 netmask 0xffffff00 broadcast 192.168.64.255
"""
        lan, ts = pc_host._parse_darwin_ifconfig(sample)
        self.assertEqual(lan, ["192.168.1.150"])
        self.assertEqual(ts, "100.64.0.10")

    def test_parse_identity_json(self) -> None:
        parsed = pc_host.parse_identity_json({
            "deviceId": "dev-abc",
            "deviceCode": "123 456 789",
            "saved_pin": "654321",
        })
        self.assertEqual(parsed, {"device_id": "dev-abc", "device_code": "123456789", "pin": "654321"})

        bad_code = pc_host.parse_identity_json({"device_id": "x", "device_code": "12345"})
        self.assertEqual(bad_code["device_code"], "")

    def test_build_and_redact_pair_payload(self) -> None:
        with (
            patch.object(pc_host, "detect_network_ips", return_value={"lan_ips": ["192.168.1.10"], "tailscale_ip": "100.64.0.9"}),
            patch.object(pc_host, "read_openuu_identity", return_value={"found": True, "device_id": "d1", "device_code": "111222333", "pin": ""}),
            patch.object(pc_host, "load_secrets", return_value={pc_host.OPENUU_PIN_SECRET_KEY: "88997766"}),
            patch.object(pc_host, "_host_display_name", return_value="Office Mac"),
        ):
            payload = pc_host.build_pair_payload(port=39481)
        self.assertEqual(payload["name"], "Office Mac")
        self.assertEqual(payload["lan_ips"], ["192.168.1.10"])
        self.assertEqual(payload["tailscale_ip"], "100.64.0.9")
        self.assertEqual(payload["pin"], "88997766")
        self.assertNotIn("default_host", payload)  # a second computer does not take the first one's place on the phone

        redacted = pc_host.redact_pair_payload(payload)
        self.assertEqual(redacted["pin"], "***")
        self.assertTrue(redacted["pin_configured"])

    def test_pair_with_phone_via_bridge_readback(self) -> None:
        fake_payload = {
            "name": "Lab Mac",
            "os": "macos",
            "port": 39481,
            "lan_ips": ["192.168.2.5"],
            "tailscale_ip": "100.64.0.22",
            "device_id": "dev-1",
            "device_code": "987654321",
            "pin": "12345678",
        }
        with (
            patch.object(pc_host, "build_pair_payload", return_value=fake_payload),
            patch("daily_pilot.phone.bridge.bridge_post_json", return_value={"ok": True, "host_id": "h-1"}) as m_post,
            patch("daily_pilot.phone.bridge.bridge_get_json", return_value={"ok": True, "hosts": [{"id": "h-1", "name": "Lab Mac"}]}),
        ):
            res = pc_host.pair_with_phone()
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified_on_phone"])
        self.assertEqual(res["transport"], "companion_bridge")
        self.assertEqual(res["payload"]["pin"], "***")
        self.assertNotIn("hint", res)
        m_post.assert_called_once()
        two = {"ok": True, "hosts": [{"id": "h-0", "name": "Home"}, {"id": "h-1", "name": "Lab Mac"}]}
        with (
            patch.object(pc_host, "build_pair_payload", return_value=fake_payload),
            patch("daily_pilot.phone.bridge.bridge_post_json", return_value={"ok": True, "host_id": "h-1"}),
            patch("daily_pilot.phone.bridge.bridge_get_json", return_value=two),
        ):
            self.assertIn("「Lab Mac」", pc_host.pair_with_phone()["hint"])

    def test_cli_pc_subcommands(self) -> None:
        p = build_parser()
        for argv, exp in [
            (["pc", "status"], "status"),
            (["pc", "setup", "--skip-pair", "--port", "39481"], "setup"),
            (["pc", "install", "--force"], "install"),
            (["pc", "pair", "--name", "Desk"], "pair"),
            (["pc", "start"], "start"),
            (["pc", "stop"], "stop"),
        ]:
            ns = p.parse_args(argv)
            self.assertEqual(ns.cmd, "pc")
            self.assertEqual(ns.pc_cmd, exp)


if __name__ == "__main__":
    unittest.main()
