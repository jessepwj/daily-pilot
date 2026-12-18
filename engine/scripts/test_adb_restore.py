#!/usr/bin/env python3
"""adb_restore 与 ts_watchdog 局域网无 Tailscale 自愈测试（全桩，不碰真手机、不发包）。python3 scripts/test_adb_restore.py"""
import os
import plistlib
import socket
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adb_restore as AR  # noqa: E402
import ts_watchdog as W  # noqa: E402
from sched import launchd as SL  # noqa: E402
from sched import plan as SP  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


# 1. 候选主机排序：局域网优先，私网其次，去重
d = {"lan": "192.0.2.8:5555", "ts_ip": "198.51.100.7"}
check("候选主机：lan 在前、ts_ip 在后且去端口", AR._candidate_hosts(d) == ["192.0.2.8", "198.51.100.7"], AR._candidate_hosts(d))
check("候选主机：显式指定 hosts 覆盖", AR._candidate_hosts(d, hosts=["192.0.2.9:5555", "192.0.2.9"]) == ["192.0.2.9"])

# 2. host_reachable：通 / 拒绝 / 不可达
_orig_conn = AR.socket.create_connection
_orig_ping = AR._ping_host
try:
    class _Sock:
        def close(self):
            pass

    AR.socket.create_connection = lambda addr, timeout=None: _Sock()
    check("host_reachable：5555 通 → (True, True)", AR.host_reachable("192.0.2.8") == (True, True))

    def _refuse(addr, timeout=None):
        raise ConnectionRefusedError()

    AR.socket.create_connection = _refuse
    check("host_reachable：ConnectionRefusedError → 主机在线但端口关 (True, False)", AR.host_reachable("192.0.2.8") == (True, False))

    def _timeout(addr, timeout=None):
        raise TimeoutError()

    AR.socket.create_connection = _timeout
    AR._ping_host = lambda h: False
    check("host_reachable：超时且 ping 不通 → (False, False)", AR.host_reachable("192.0.2.8") == (False, False))
finally:
    AR.socket.create_connection = _orig_conn
    AR._ping_host = _orig_ping

# 3. mDNS 解析：优先匹配 usb 序列号并核对 IP
_orig_bounded = AR._run_bounded
_orig_getaddr = AR.socket.getaddrinfo
_orig_plat = AR.sys.platform
try:
    AR.sys.platform = "darwin"

    def _fake_bounded(cmd, wait_sec):
        if "-B" in cmd:
            return "Timestamp ...\n12:00:00 Add 2 19 local. _adb-tls-connect._tcp. adb-OTHER-1\n12:00:00 Add 2 19 local. _adb-tls-connect._tcp. adb-SERIAL01-abc\n"
        if "adb-SERIAL01-abc" in cmd:
            return "adb-SERIAL01-abc._adb-tls-connect._tcp.local. can be reached at Android.local.:42755 (interface 19)\n"
        return "adb-OTHER-1._adb-tls-connect._tcp.local. can be reached at Other.local.:41111 (interface 19)\n"

    AR._run_bounded = _fake_bounded
    AR.socket.getaddrinfo = lambda host, port, family=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8" if "Android" in host else "10.0.0.99", 0))]
    check("mDNS 发现：只返回匹配目标 IP 的端口", AR._mdns_ports("10.0.0.8", usb="SERIAL01") == [42755])
    check("mDNS 发现：非局域网私网 IP 直接跳过", AR._mdns_ports("198.51.100.7", usb="SERIAL01") == [])
finally:
    AR._run_bounded = _orig_bounded
    AR.socket.getaddrinfo = _orig_getaddr
    AR.sys.platform = _orig_plat

# 4. restore()：局域网不可达时快速跳过改用私网；局域网可达时直接经无线调试恢复
_orig_D = dict(AR._D)
_orig_adb = AR.adb
_orig_hr = AR.host_reachable
_orig_mdns = AR._mdns_ports
_orig_scan = AR.scan
_orig_tcp_open = AR.tcp_open
_orig_sleep = AR.time.sleep
_orig_kick = AR.kickstart_macos_adb
try:
    AR._D.update({"lan": "192.0.2.8", "ts_ip": "198.51.100.7", "usb": "SERIAL01"})
    AR.time.sleep = lambda s: None
    AR._mdns_ports = lambda host, usb="": [43210] if host == "192.0.2.8" else []
    AR.scan = lambda ip=None: [44444] if ip == "198.51.100.7" else []
    AR.host_reachable = lambda h: (h == "198.51.100.7", False)
    AR.tcp_open = lambda port=None, host=None: True
    AR.kickstart_macos_adb = lambda: False
    adb_calls = []

    def _fake_adb(*a, timeout=20):
        adb_calls.append(a)
        if a[:1] == ("connect",):
            return f"connected to {a[1]}"
        if a[2:3] == ("get-state",):
            return "device\n"
        return "ok"

    AR.adb = _fake_adb
    ok, msg = AR.restore()
    check("restore()：lan 不在线时跳过 lan 并通过 ts_ip 恢复", ok and "198.51.100.7" in msg and "44444" in msg, (ok, msg))

    adb_calls.clear()
    AR.host_reachable = lambda h: (h == "192.0.2.8", False)
    ok, msg = AR.restore()
    check("restore()：lan 在线时走 mDNS 端口恢复并关闭 adb_wifi_enabled",
          ok and "192.0.2.8" in msg and "43210" in msg
          and any(c[-1] == "settings put global adb_wifi_enabled 0" for c in adb_calls),
          (ok, msg, adb_calls))

    AR.adb = lambda *a, timeout=20: "failed to connect to '192.0.2.8:43210': No route to host"
    ok, msg = AR.restore()
    check("restore()：adb 报 No route to host 且重启未改善时给出本地网络权限提示", not ok and "No route to host" in msg, (ok, msg))

    kick_calls = {"n": 0}

    def _kick_ok():
        kick_calls["n"] += 1
        return True

    def _adb_after_kick(*a, timeout=20):
        if a[:1] == ("connect",) and kick_calls["n"] == 0:
            return "failed to connect to '192.0.2.8:43210': No route to host"
        if a[:1] == ("connect",):
            return f"connected to {a[1]}"
        if a[2:3] == ("get-state",):
            return "device\n"
        return "ok"

    AR.kickstart_macos_adb = _kick_ok
    AR.adb = _adb_after_kick
    ok, msg = AR.restore()
    check("restore()：首次 No route to host 时触发重拉 adb 服务并恢复成功",
          ok and kick_calls["n"] == 1 and "43210" in msg, (ok, msg, kick_calls))
finally:
    AR._D.clear()
    AR._D.update(_orig_D)
    AR.adb = _orig_adb
    AR.host_reachable = _orig_hr
    AR._mdns_ports = _orig_mdns
    AR.scan = _orig_scan
    AR.tcp_open = _orig_tcp_open
    AR.time.sleep = _orig_sleep
    AR.kickstart_macos_adb = _orig_kick

# 5. ts_watchdog.recover_down_detail()：Tailscale down 且 5555 丢失时在局域网自动调用 adb_restore 接手
_orig_w_targets = W.adb_targets
_orig_w_run = W.run
_orig_w_ovpn = W.other_vpn
_orig_w_ping = W.ping
_orig_w_tsip = W.mac_ts_ip
_orig_ar_hr = AR.host_reachable
_orig_ar_res = AR.restore
_orig_ar_kick = AR.kickstart_macos_adb
try:
    W.adb_targets = lambda st: ["192.0.2.8:5555"]
    restored_state = {"done": False}

    def _w_run(args, timeout):
        if args[1:2] == ["connect"]:
            return (0, "connected to 192.0.2.8:5555") if restored_state["done"] else (1, "failed to connect to '192.0.2.8:5555': Connection refused")
        if "echo ok" in args:
            return (0, "ok\n") if restored_state["done"] else (1, "adb: device not found")
        return 0, "0\n"

    W.run = _w_run
    W.other_vpn = lambda t: "com.example.clash"
    W.ping = lambda c: ("down", None)
    W.mac_ts_ip = lambda: "198.51.100.1"
    AR.host_reachable = lambda h: (True, False)
    AR.kickstart_macos_adb = lambda: False

    def _ar_res(hosts=None):
        restored_state["done"] = True
        return True, "经无线调试端口 42755 恢复了 5555（192.0.2.8）"

    AR.restore = _ar_res
    msg, adb_ok, refused = W.recover_down_detail({})
    check("ts_watchdog：Tailscale down + 5555 被拒时经局域网无线调试恢复 5555（即使开着别的 VPN）",
          adb_ok and not refused and "局域网无线调试接手" in msg and "com.example.clash" in msg, (msg, adb_ok, refused))

    # No route to host 时触发重拉仍失败则明确提示
    restored_state["done"] = False
    W.run = lambda args, timeout: (1, "failed to connect to '192.0.2.8:5555': No route to host") if args[1:2] == ["connect"] else (1, "")
    msg, adb_ok, refused = W.recover_down_detail({})
    check("ts_watchdog：局域网可达但 adb 报 No route to host 时明确提示",
          not adb_ok and not refused and "No route to host" in msg, (msg, adb_ok, refused))

    # No route to host 经 kickstart 重拉后恢复成功
    kick_w = {"done": False}

    def _kick_w():
        kick_w["done"] = True
        return True

    def _w_run_kick(args, timeout):
        if args[1:2] == ["connect"]:
            return (0, "connected to 192.0.2.8:5555") if kick_w["done"] else (1, "failed to connect to '192.0.2.8:5555': No route to host")
        if "echo ok" in args:
            return (0, "ok\n") if kick_w["done"] else (1, "")
        return 0, "0\n"

    AR.kickstart_macos_adb = _kick_w
    W.run = _w_run_kick
    msg, adb_ok, refused = W.recover_down_detail({})
    check("ts_watchdog：No route to host 触发重拉 adb 服务后自愈连接",
          adb_ok and not refused and "重启本机 adb 服务" in msg, (msg, adb_ok, refused))
finally:
    W.adb_targets = _orig_w_targets
    W.run = _orig_w_run
    W.other_vpn = _orig_w_ovpn
    W.ping = _orig_w_ping
    W.mac_ts_ip = _orig_w_tsip
    AR.host_reachable = _orig_ar_hr
    AR.restore = _orig_ar_res
    AR.kickstart_macos_adb = _orig_ar_kick

# 6. launchd.ensure_adb_agent / remove_adb_agent：生成有效 plist 并在卸载时清理
with tempfile.TemporaryDirectory() as tmp:
    fake_adb = os.path.join(tmp, "adb")
    with open(fake_adb, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    agents_dir = os.path.join(tmp, "agents")
    log_dir = os.path.join(tmp, "logs")
    ctx = SP.Context(
        platform="macos",
        repo=tmp,
        entry=os.path.join(tmp, "full.py"),
        python="/usr/bin/python3",
        prefix="com.example.dp",
        log_dir=log_dir,
        agents_dir=agents_dir,
    )
    cmds = []

    def _fake_run(argv):
        cmds.append(argv)
        return 0, "", ""

    ok, msg = SL.ensure_adb_agent(ctx, adb_path=fake_adb, run=_fake_run, uid=501)
    plist_file = SL.adb_plist_path(ctx)
    plist_data = plistlib.loads(open(plist_file, "rb").read()) if os.path.exists(plist_file) else {}
    check("launchd.ensure_adb_agent：写 RunAtLoad + start-server plist 并执行 enable/bootstrap",
          ok and plist_data.get("Label") == "com.example.dp.adb"
          and plist_data.get("ProgramArguments") == [fake_adb, "start-server"]
          and plist_data.get("RunAtLoad") is True
          and any(c[:2] == ["launchctl", "bootstrap"] for c in cmds),
          (ok, msg, plist_data, cmds))
    ok_rm, msg_rm = SL.remove_adb_agent(ctx, run=_fake_run, uid=501)
    check("launchd.remove_adb_agent：bootout 并删除 plist",
          ok_rm and not os.path.exists(plist_file) and any(c[:2] == ["launchctl", "bootout"] for c in cmds),
          (ok_rm, msg_rm))

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
