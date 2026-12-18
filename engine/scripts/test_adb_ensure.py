#!/usr/bin/env python3
"""adb 连接的几件事：adb connect 只放行 IP（USB 序列号被补 :5555 当主机名会在本机假 DNS 下造出 offline 僵尸条目）、僵尸条目怎么认、
adb_ensure.ensure() 的恢复（陈旧条目重连）和连不上时的人话原因（不在私网 / 5555 被拒 / 链路差）、退役的手机不被清理任务连。
全用假 adb、假 tailscale，不连手机。python3 scripts/test_adb_ensure.py"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import adb_ensure as AE  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


D = {"name": "测试", "key": "main", "suffix": "_main", "usb": "SERIAL01", "ts_ip": "198.51.100.7", "lan": None, "label": "Phone"}
TS = "198.51.100.7:5555"


class FakeAdb:
    """entries：{序列号: 状态}。connect 到 connect_ok 里的地址就变成 device；ping_ok = tailscale ping 通不通；refused = connect 报 refused。"""
    def __init__(self, entries, connect_ok=(), ping_ok=True, refused=False):
        self.entries, self.connect_ok, self.ping_ok, self.refused, self.calls = dict(entries), set(connect_ok), ping_ok, refused, []

    def run(self, cmd, *a, **k):
        self.calls.append(list(cmd))
        c = [str(x) for x in cmd]
        if c[1:2] == ["devices"]:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\n" + "".join(f"{s}\t{st}\n" for s, st in self.entries.items()), "")
        if c[1:2] == ["disconnect"]:
            self.entries.pop(c[2], None)
            return subprocess.CompletedProcess(cmd, 0, "disconnected", "")
        if c[1:2] == ["connect"]:
            if c[2] in self.connect_ok:
                self.entries[c[2]] = "device"
                return subprocess.CompletedProcess(cmd, 0, f"connected to {c[2]}", "")
            if self.refused:
                return subprocess.CompletedProcess(cmd, 1, "", f"failed to connect to {c[2]}: Connection refused")
            return subprocess.CompletedProcess(cmd, 0, f"failed to connect to '{c[2]}': Connection timed out", "")
        if "ping" in c:
            return subprocess.CompletedProcess(cmd, 0 if self.ping_ok else 1, "pong from phone (198.51.100.7) via 192.0.2.8:45065 in 71ms\n" if self.ping_ok else "ping timeout", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


def use(fake):
    subprocess.run = fake.run
    AE.time.sleep = lambda s: None


# ---- 纯函数 ----
check("safe_connect：IP:端口 放行", PC._NET_ADDR.match("198.51.100.7:5555") and PC._NET_ADDR.match("192.0.2.8"))
f = FakeAdb({})
use(f)
check("safe_connect：USB 序列号不连（返回空，没有任何 adb 调用）", PC.safe_connect("adb", "AB12CD34") == "" and f.calls == [])
check("safe_connect：主机名不连", PC.safe_connect("adb", "my-phone.local") == "" and f.calls == [])
out = PC.safe_connect("adb", "198.51.100.7:5555")
check("safe_connect：IP 连了一次", ["adb", "connect", "198.51.100.7:5555"] in f.calls and "failed" in out, (out, f.calls))
ents = [("198.51.100.7:5555", "device"), ("EF56AB78:5555", "offline"), ("AB12CD34:5555", "offline"), ("192.0.2.10:5555", "offline"), ("SERIAL01", "offline")]
check("僵尸条目：offline 的网络条目（序列号被补端口、别的手机的旧地址）；在线的和 USB 条目不算",
      PC.adb_zombies(ents, keep=[TS]) == ["EF56AB78:5555", "AB12CD34:5555", "192.0.2.10:5555"], PC.adb_zombies(ents, keep=[TS]))
check("这台手机自己的地址 offline 时不算僵尸（留给重连）", PC.adb_zombies([(TS, "offline")], keep=[TS]) == [])
check("adb_own_addrs：usb、私网都在（带端口）", PC.adb_own_addrs(D) == ["SERIAL01", TS], PC.adb_own_addrs(D))

# ---- ensure ----
PC.adb_targets = lambda d=None: [("usb", "SERIAL01"), ("tailscale", TS)]
PC.adb_port = lambda: 5555
f = FakeAdb({TS: "device", "AB12CD34:5555": "offline"})
use(f)
r = AE.ensure(D, adb="adb")
check("已在线：直接用，顺手清掉僵尸条目", r.ok and r.serial == TS and r.zombies == ["AB12CD34:5555"] and ["adb", "disconnect", "AB12CD34:5555"] in f.calls
      and not any(c[1:2] == ["connect"] for c in f.calls), (r.as_dict(), f.calls))
f = FakeAdb({TS: "offline"}, connect_ok=[TS])
use(f)
r = AE.ensure(D, adb="adb")
check("自己的地址是 offline（陈旧条目）：先 disconnect 再 connect，连上了", r.ok and r.serial == TS and ["adb", "disconnect", TS] in f.calls and ["adb", "connect", TS] in f.calls
      and f.calls.index(["adb", "disconnect", TS]) < f.calls.index(["adb", "connect", TS]), f.calls)
f = FakeAdb({}, ping_ok=False)
use(f)
r = AE.ensure(D, adb="adb")
check("不在线、tailscale ping 不通：连不上，原因写「不在私网」，说明不是 adb 的问题", not r.ok and "不在私网" in r.reason and "不是 adb 的问题" in r.reason, r.reason)
f = FakeAdb({}, ping_ok=True, refused=True)
use(f)
r = AE.ensure(D, adb="adb")
check("私网通、5555 被拒：原因指到「恢复远程控制」", not r.ok and "被拒" in r.reason and "恢复远程控制" in r.reason, r.reason)
f = FakeAdb({}, ping_ok=True)
use(f)
r = AE.ensure(D, adb="adb")
check("私网通、connect 超时：原因写链路差", not r.ok and "链路太差" in r.reason, r.reason)
f = FakeAdb({"EF56AB78:5555": "offline"}, ping_ok=False)
use(f)
r = AE.ensure(D, adb="adb", fix=False)
check("fix=False：只看不动（没有 disconnect / connect 调用）", not any(c[1:2] in (["disconnect"], ["connect"]) for c in f.calls) and r.zombies == ["EF56AB78:5555"], f.calls)
f = FakeAdb({TS: "device", "OTHERSERIAL": "device"})
use(f)
r = AE.ensure(D, adb="adb")
check("同时有两个在线设备：提醒命令一律带 -s", r.ok and "-s" in r.reason and "OTHERSERIAL" in r.reason, r.reason)
PC.adb_targets = lambda d=None: []
r = AE.ensure(D, adb="adb")
check("没配 adb 通道：连不上，写明", not r.ok and "没配" in r.reason, r.reason)

# ---- diagnose：局域网可达但 No route to host / Connection refused ----
import adb_restore as _AR  # noqa: E402
_orig_ae_run = AE._run
_orig_ar_hr = _AR.host_reachable
try:
    AE._run = lambda cmd, timeout=12: (1, "")
    _AR.host_reachable = lambda host, timeout=0.8: (True, False)
    d_lan = {"ts_ip": "198.51.100.7", "lan": "192.0.2.8"}
    msg_noroute = AE.diagnose(d_lan, "adb", "failed to connect to '192.0.2.8:5555': No route to host")
    check("diagnose：私网断、局域网可达且 No route to host → 提示 macOS 本地网络拦截",
          "局域网" in msg_noroute and "No route to host" in msg_noroute, msg_noroute)
    msg_refused = AE.diagnose(d_lan, "adb", "failed to connect to '192.0.2.8:5555': Connection refused")
    check("diagnose：私网断、局域网可达且端口被拒 → 提示同 Wi-Fi 自动恢复与恢复远程控制",
          "局域网" in msg_refused and "恢复远程控制" in msg_refused, msg_refused)
finally:
    AE._run = _orig_ae_run
    _AR.host_reachable = _orig_ar_hr

# ---- 退役的手机不被清理任务连 ----
import phone_cleanup as PCL  # noqa: E402
seen = []
PCL.PC.all_devices = lambda: {"test": {"name": "测试机", "label": "L1", "retired": "2026-10-15 退役"}, "main": {"name": "主力机", "label": "L2"}}
PCL.PC.adb_target = lambda v, adb=None, **k: (seen.append(v["name"]) or "")
PCL.clean_mac = lambda: None
PCL.clean_old_scratch = lambda: None
PCL.main()
check("phone_cleanup：退役的测试机跳过，主力机照常", seen == ["主力机"], seen)

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
