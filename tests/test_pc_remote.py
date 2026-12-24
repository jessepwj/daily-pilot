from __future__ import annotations

import hashlib
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from daily_pilot import winproc
from daily_pilot.cli import build_parser
from daily_pilot.pc import host as pc_host
from daily_pilot.pc import win_host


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

    def test_ipconfig_the_router_is_not_this_computer(self) -> None:
        for own, gate in (("IPv4 地址 . . . . . . . . . . . . : 192.168.1.21(首选)", "默认网关. . . . . . . . . . . . . : 192.168.1.1"),
                          ("IPv4 Address. . . . . . . . . . . : 192.168.1.21", "Default Gateway . . . . . . . . . : 192.168.1.1")):
            said = f"WLAN:\n\n   {own}\n   子网掩码  . . . . . . . . . . . . : 255.255.255.0\n   {gate}\n   DNS . . : 192.168.1.1\n"
            self.assertEqual(pc_host._parse_ipconfig(said), ["192.168.1.21"])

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

    def test_the_phone_is_told_whether_the_whole_screen_can_be_had(self) -> None:
        with patch.object(pc_host, "is_openuu_running", return_value=True), patch.object(pc_host, "load_secrets", return_value={pc_host.OPENUU_PIN_SECRET_KEY: "88997766"}):
            self.assertEqual(pc_host.remote_state(), {"ok": True, "ready": True, "why": ""})  # not over a connection others can read
            self.assertEqual(pc_host.remote_state(secret=True)["pin"], "88997766")
        for there, say in ((None, "装上整屏实时控制"), (Path("OpenUU.exe"), "打开整屏实时控制")):
            with patch.object(pc_host, "is_openuu_running", return_value=False), patch.object(pc_host, "find_openuu_host", return_value=there):
                said = pc_host.remote_state(secret=True)
            self.assertFalse(said["ready"] or "pin" in said)
            self.assertIn(say, said["why"])

    def test_a_download_goes_on_where_it_stopped(self) -> None:
        whole = bytes(range(256)) * 2000
        asked: list[str] = []

        class Server(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_GET(self) -> None:
                want = self.headers.get("Range") or ""
                asked.append(want)
                at = int(want[6:-1]) if want else 0
                self.send_response(206 if want else 200)
                self.send_header("Content-Length", str(len(whole) - at))
                self.end_headers()
                self.wfile.write(whole[at : at + 200_000] if len(asked) == 1 else whole[at:])  # the first time it breaks off

        web = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as d, patch.object(pc_host, "_cache_dir", return_value=Path(d)), patch.object(pc_host, "load_config", return_value={}), \
                    patch.object(pc_host, "OPENUU_RELEASE_BASE", f"http://127.0.0.1:{web.server_port}"):
                got = pc_host._download_asset("a.zip", hashlib.sha256(whole).hexdigest())
                self.assertEqual(got.read_bytes(), whole)
                self.assertEqual(asked[0], "")
                self.assertTrue(asked[1].startswith("bytes=") and int(asked[1][6:-1]) > 0)
        finally:
            web.shutdown()
            web.server_close()

    def test_a_mirror_with_a_web_page_does_not_throw_away_what_is_there(self) -> None:
        class Server(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>too many requests</html>")
                self.close_connection = True

        web = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as d:
                part = Path(d) / "a.part"
                part.write_bytes(b"x" * 500)
                with self.assertRaises(ConnectionError):
                    pc_host._fetch(f"http://127.0.0.1:{web.server_port}/a", part, patient=True)
                self.assertEqual(part.stat().st_size, 500)
        finally:
            web.shutdown()
            web.server_close()

    def test_a_new_port_or_pin_reaches_the_windows_service_or_nobody(self) -> None:
        for more, refused in (({"port": 40000}, False), ({"pin": "12345678"}, False), ({}, False), ({"port": 40000, "pin": "12345678"}, True)):
            cfg, sec, forced = {"pc_remote": {"port": 39481}}, {pc_host.OPENUU_PIN_SECRET_KEY: "87654321"}, []
            with patch.object(pc_host.platform, "system", return_value="Windows"), patch.object(pc_host, "load_config", lambda c=cfg: c), patch.object(pc_host, "save_config"), \
                    patch.object(pc_host, "load_secrets", lambda s=sec: s), patch.object(pc_host, "save_secrets", sec.update), patch.object(pc_host, "pc_status", return_value={}), \
                    patch.object(pc_host, "install_openuu_host", lambda force=False, f=forced, r=refused: f.append(force) or {"ok": not r}), \
                    patch.object(pc_host, "start_openuu_host", return_value={"ok": True}), patch("daily_pilot.hub.daemon.start_hub", return_value={"ok": True}):
                self.assertEqual(pc_host.setup_pc_remote(skip_pair=True, **more)["ok"], not refused)
            self.assertEqual(forced, [bool(more)])
            kept = (39481, "87654321") if refused else (more.get("port", 39481), more.get("pin", "87654321"))  # the one that runs goes on with those
            self.assertEqual((cfg["pc_remote"]["port"], sec[pc_host.OPENUU_PIN_SECRET_KEY]), kept)

    def test_what_runs_as_administrator_checks_its_own_copy_and_never_names_the_pin(self) -> None:
        s = win_host.install_script(Path(r"C:\Users\o'neil\OpenUU.zip"), "ab" * 32, "0.12.3", Path(r"C:\Users\o'neil\secrets.env"), "OPENUU_HOST_PIN", 39481)
        self.assertIn(r"'C:\Users\o''neil\OpenUU.zip'", s)
        copied, compared, unpacked = s.index("Copy-Item"), s.index("Get-FileHash"), s.index("ExtractToDirectory($zip")
        self.assertTrue(copied < compared < unpacked)
        self.assertIn("-LiteralPath $zip).Hash -ne '" + "AB" * 32, s)
        self.assertLess(unpacked, s.index("Stop-Service"))  # one that runs goes on until the new one is there
        self.assertIn("PreventDisplaySleep = $false", s)  # or the screen would never go off again
        self.assertEqual(winproc.quoted("C:\\O\u2019Neil\\a b"), "'C:\\O\u2019\u2019Neil\\a b'")  # PowerShell takes the curly ones for the same
        asked: list[list[str]] = []
        with patch.object(win_host.subprocess, "run", side_effect=lambda cmd, **kw: asked.append(cmd) or subprocess.CompletedProcess(cmd, 90)):
            res = win_host.install(Path("a.zip"), "ab" * 32, "0.12.3", Path("secrets.env"), "OPENUU_HOST_PIN", 39481)
        self.assertFalse(res["ok"])
        self.assertIn("点「是」", res["error"])
        self.assertLess(len(" ".join(asked[0])), 30_000)  # as much as Windows takes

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
