#!/usr/bin/env python3
"""adb_ensure：确保连得上手机；连不上就说清为什么（人话），能自动恢复的先恢复。所有要连手机的脚本和 AI 会话都走它，不各自试 `adb connect`。

  python3 scripts/adb_ensure.py              检查并尽量恢复，打印结果；连得上退出码 0，连不上 1
  python3 scripts/adb_ensure.py --serial     只打印可用的序列号（给 shell 用：adb -s "$(python3 scripts/adb_ensure.py --serial)" shell …）
  python3 scripts/adb_ensure.py --json       结果打成 JSON（ok、serial、route、reason、actions、zombies）
  python3 scripts/adb_ensure.py --no-fix     只看不动（不 disconnect、不 connect）
  PHONE_ID=main python3 …                    选哪台手机（缺省 main，见 devices.py）

  from adb_ensure import ensure; r = ensure(); r.ok / r.serial / r.reason

按顺序做（前一步有结论就不做后面）：
1. 清僵尸条目：`adb devices` 里 offline 的网络条目，主机名不是 IP 的（USB 序列号被补了 :5555，如 `AB12CD34:5555`）或别的手机的旧地址，adb disconnect 掉。
   来历（2026-11-10 查清）：adb connect 收到 USB 序列号会补 :5555 当主机名解析，本机 DNS 把任何名字解析成假地址（198.18.x.x），于是连出一个 offline 条目。
   现在 phone_conf.safe_connect 只放行 IPv4[:端口]，retention/phone_cleanup、tl/phone 都改走它，不会再造出来；这里只负责清掉已有的。
   没加 -s 的 adb 命令遇到多个条目会报 more than one device 或连到错的，所以脚本一律要 -s <序列号>。
2. 按 phone.connect.order 依次试这台手机的通道：USB 序列号在线就用；网络地址在线就用；列表里是 offline（陈旧条目：链路抖过、手机换过网）就 disconnect 再 connect，
   最多等 8 秒变成 device；没列出就 connect。
3. 都连不上：判断原因，写成一句话（Result.reason）——
   · 手机不在私网（tailscale ping 不通）：出门没网、关机、Tailscale 被杀，不是 adb 的问题，回到网络自己会通（ts_watchdog 记着它离开多久）；
   · 在私网里但 5555 被拒：手机重启或没电关机过，要在 App 里点「恢复远程控制」（adb_restore.py）；
   · 在私网里但 adb 没回应：链路太差（绕海外中继）或手机在休眠，稍后再试。
不碰手机界面，不重启手机上的应用；只动 Mac 上的 adb 服务器的连接表。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):
    print(__doc__)
    _sys.exit(0)
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WAIT_ONLINE = 8          # connect 之后最多等多少秒变成 device


class Result:
    def __init__(self, ok=False, serial="", route="", reason="", actions=None, zombies=None):
        self.ok, self.serial, self.route, self.reason = ok, serial, route, reason
        self.actions, self.zombies = actions or [], zombies or []

    def as_dict(self):
        return {"ok": self.ok, "serial": self.serial, "route": self.route, "reason": self.reason, "actions": self.actions, "zombies": self.zombies}


def _run(args, timeout):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    except OSError as e:
        return -2, str(e)


def _watchdog_since(d):
    """看门狗记着的「手机离开私网多久」：返回一句话或 ""。"""
    try:
        st = json.load(open(os.path.join(ROOT, "scratch", "remote", f"watchdog_state{d['suffix']}.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    since, last_ok = st.get("away_since"), st.get("last_ok_ts")
    if since:
        mins = max(0, int((time.time() - since) / 60))
        return f"，已经离开约 {mins // 60} 小时 {mins % 60} 分钟" if mins >= 60 else f"，已经离开约 {mins} 分钟"
    if last_ok:
        return "，上次在线 " + time.strftime("%m-%d %H:%M", time.localtime(last_ok))
    return ""


def diagnose(d, adb, connect_out=""):
    """连不上时的原因（一句人话）。先看私网通不通，再看局域网与 5555。"""
    ts_ip = d.get("ts_ip")
    lan_ip = (d.get("lan") or "").split(":")[0].strip()
    in_net = None
    if ts_ip:
        ts = prconfig.tool("tailscale")
        _, out = _run([ts, "ping", "-c", "1", "--timeout", "3s", ts_ip], 12)
        in_net = bool(re.search(r"pong from", out))
    low = connect_out.lower()
    lan_alive = False
    if lan_ip and (in_net is False or "no route to host" in low):
        try:
            import adb_restore
            lan_alive, _ = adb_restore.host_reachable(lan_ip)
        except Exception:
            lan_alive = False
    if lan_alive and "no route to host" in low:
        return f"手机在局域网（{lan_ip} 可达），但 macOS 拦住了后台 adb 访问局域网（No route to host）：重装定时任务以启用独立 adb 服务，或在已授权终端执行 adb kill-server && adb start-server"
    if in_net is False:
        if lan_alive and "refused" in low:
            return f"手机在局域网（{lan_ip}），但 adb 端口 {PC.adb_port()} 被拒：手机重启或没电关机过，会在同 Wi-Fi 下自动恢复无线调试，也可在 App 里点「恢复远程控制」（或跑 adb_restore.py）"
        return "手机不在私网（Tailscale ping 不通）：多半是出门没网、关机或 Tailscale 被杀，不是 adb 的问题，回到网络后会自己通" + _watchdog_since(d)
    if "refused" in low:
        return f"手机在私网里，但 adb 端口 {PC.adb_port()} 被拒：手机重启或没电关机过，要在 App 里点「恢复远程控制」（或插线 adb tcpip {PC.adb_port()}，见 adb_restore.py）"
    if in_net:
        return "手机在私网里，但 adb 没回应：链路太差（绕海外中继）或手机在休眠，稍后再试" + (f"（adb 说：{connect_out.strip()[:80]}）" if connect_out.strip() else "")
    return "找不到这台手机的 adb 通道（没配私网地址，USB 也没插）" + (f"（adb 说：{connect_out.strip()[:80]}）" if connect_out.strip() else "")


def ensure(d=None, adb=None, fix=True):
    """确保连上手机。d 缺省为当前这台（PHONE_ID）。fix=False 只看不动。返回 Result。"""
    d = d or PC.device(required=False)
    adb = adb or prconfig.tool("adb")
    res = Result()
    cands = PC.adb_targets(d)
    if not cands:
        res.reason = "没配手机的 adb 通道（设备清单里没有 usb、lan、ts_ip）"
        return res
    entries = PC.adb_list(adb)
    own = PC.adb_own_addrs(d)
    res.zombies = PC.adb_zombies(entries, keep=own)
    if fix:
        for z in res.zombies:
            _run([adb, "disconnect", z], 10)
            res.actions.append(f"清掉僵尸条目 {z}")
    state = dict(entries)
    connect_out = ""
    for kind, t in cands:
        st = state.get(t)
        if st == "device":
            res.ok, res.serial, res.route = True, t, kind
            break
        if kind == "usb" or not fix:
            continue
        if st == "offline":
            _run([adb, "disconnect", t], 10)
            res.actions.append(f"陈旧条目 {t}（offline）：先 disconnect")
        connect_out = PC.safe_connect(adb, t, 12) or connect_out
        res.actions.append(f"adb connect {t} → {connect_out[:60] or '无输出'}")
        low_co = (connect_out or "").lower()
        if any(w in low_co for w in ("refused", "no route", "failed to connect", "cannot connect")):
            continue
        for _ in range(WAIT_ONLINE):
            if dict(PC.adb_list(adb)).get(t) == "device":
                res.ok, res.serial, res.route = True, t, kind
                break
            time.sleep(1)
        if res.ok:
            break
    if not res.ok:
        res.reason = diagnose(d, adb, connect_out)
    online = [s for s, st in PC.adb_list(adb) if st == "device"]
    if res.ok and len(online) > 1:
        res.reason = f"注意：adb 里同时有 {len(online)} 个在线设备（{', '.join(online)}），命令一律带 -s {res.serial}"
    return res


def main():
    d = PC.need_phone("adb_ensure")
    r = ensure(d, fix="--no-fix" not in sys.argv)
    if "--serial" in sys.argv:
        print(r.serial)
    elif "--json" in sys.argv:
        print(json.dumps(r.as_dict(), ensure_ascii=False, indent=1))
    else:
        print(("连得上：" + f"{r.serial}（{r.route}）") if r.ok else ("连不上：" + r.reason))
        if r.ok and r.reason:
            print(r.reason)
        for a in r.actions:
            print("  做了：" + a)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
