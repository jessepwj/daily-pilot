#!/usr/bin/env python3
"""ts_watchdog：盯 Mac 到手机的 Tailscale 线路，绕海外中继时自动重新找直连，ADB 掉了自动重连。

由定时任务每 3 分钟跑一次（macOS 的 launchd / Windows 的任务计划，由 daily-pilot full schedule 装；job 名 phone-ts-watchdog），也可以手动跑：
  python3 scripts/ts_watchdog.py          检查一次，必要时修
  python3 scripts/ts_watchdog.py --status 只看现在走哪条路，不修（--dry-run 同）

背景：手机换网（Wi-Fi 和 5G 互切、换基站）后，Tailscale 常先挂在海外中继（约 400 毫秒，远程操作慢到不能用），
在 Mac 上 `debug rebind` 加 `debug restun` 后会找到 IPv6 直连（约 20 毫秒）。详见知识库《手机远程控制与个人记录路线》。

日志：scratch/remote/watchdog.log（只留最后 2000 行）；状态：scratch/remote/watchdog_state.json。
rebind 没修好时退避再试，避免每 3 分钟折腾一次：15 分钟，连着没修好就加倍（30、60 分钟封顶）；手机整个断开（down）20 分钟以上再回来是换了网，退避清零马上试一次。
手机在外面（绕海外中继或断开）时 rebind 本来就修不好：手机在移动数据或别人的 Wi-Fi 上，两边的 NAT 打不通直连，中继是唯一的路，rebind 只会让 Mac 的 Tailscale 白白重绑一次。
手机回来时叫拉取（2026-11-10 加）：手机离开私网/绕中继超过 15 分钟，路径回到直连（回到家里/公司 Wi-Fi）就叫起一次 `midday.py --force`（拉录音、转写、重出时间线），
不等 2 小时一轮再加 3 小时节流；上一轮拉取没拉完（.audio_last_pull.json 的 complete=false）而线路现在是直连的，也叫（间隔 20 分钟，最多连叫 3 次，之后交给定时任务）。
phone.watchdog.kick_pull=false 关掉这条。状态里的 away_since（离开多久）、last_ok_ts（上次在线）也给 adb_ensure.py 说「手机离线了多久」用。
路径 down 时自救（2026-10-13 加）：10-13 20:27 手机上 MIUI「一键清理」把 Tailscale 和 GPSLogger 一起杀了，
私网掉了 20 多分钟，没人修。现在 down 时改走 USB 或局域网 adb（手机还在同一 Wi-Fi 时），做三步：
没有 VPN 就发 com.tailscale.ipn.CONNECT_VPN；手机亮屏并 ping Mac 一下（实测：Tailscale 重启后，Mac 要等手机先发包才通，
Mac 单向 ping 一直超时）；Mac 再 ping。手机整个离开局域网（出门、没 Wi-Fi）时没有 adb 通道，只能等手机自己的
「始终开启 VPN」重启它，这种情况只在日志里写明。
私网通、5555 却连不上（手机重启或没电关机后，要本人在 App 里点「恢复远程控制」，见 adb_restore.py）超过 phone.watchdog.refused_alert_hours（缺省 1 小时）就提醒本人去点，
还没接回再按列表里的下一项提醒；quiet.alerts 配的时段里不发、过了时段补发（remote_alert；手机重启后 5555 丢了曾断了 15 个半小时没人知道）。提醒走 notify.kind（缺省写文件，不发消息）。
线路通的时候顺带跑 phone_health.watch（App 定位、空间、电量，开了 phone.xiaomi_recorder / phone.gpslogger 再加录音机和 GPSLogger；每 15 分钟最多一次，问题持续才提醒）。
没配手机的 Tailscale 地址（设备清单里没有 ts_ip）时不查线路，只做体检；没配手机就「[跳过] 没配手机」退出码 0。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402
TS = prconfig.tool("tailscale")
ADB = prconfig.tool("adb")
_D = PC.device(required=False)       # 没配手机是占位字典；main 里先 PC.need_phone
PHONE_TS_IP = _D["ts_ip"]
ADB_ADDR = PC.with_port(PHONE_TS_IP)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "scratch", "remote")
LOG = os.path.join(OUT, f"watchdog{_D['suffix']}.log")
STATE = os.path.join(OUT, f"watchdog_state{_D['suffix']}.json")
BACKOFF = 15 * 60
BACKOFF_MAX = 60 * 60       # rebind 连着没修好，退避加倍，最多到这么久
AWAY_MIN = 15 * 60          # 离开私网/绕中继这么久再回到直连，才算「回来了」，叫一次拉取
KICK_GAP = 20 * 60          # 两次叫拉取之间至少隔这么久
KICK_INCOMPLETE_MAX = 3     # 上一轮拉取没拉完时最多连叫几次
# launchd 下没有终端，Tailscale 程序会以为要开图形界面而报 CLIError 3；这个变量强制命令行模式
os.environ["TAILSCALE_BE_CLI"] = "1"


def run(args, timeout):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    except FileNotFoundError as e:
        return -2, str(e)


def ping(count):
    """返回 (路径, 毫秒)：路径为 'direct:<地址>'、'derp:<区域>' 或 'down'。"""
    _, out = run([TS, "ping", "-c", str(count), "--timeout", "4s", PHONE_TS_IP], timeout=count * 5 + 10)
    pongs = re.findall(r"pong from \S+ \(\S+\) via (\S+) in (\d+)ms", out)
    if not pongs:
        if re.search(r"CLIError|failed to start|timeout$|No such file", out.strip()):
            return "error:" + out.strip()[:60], None
        return "down", None
    via, ms = pongs[-1]
    m = re.match(r"DERP\((\w+)\)", via)
    return ("derp:" + m.group(1) if m else "direct:" + via), int(ms)


def adb_ok():
    _, out = run([ADB, "devices"], timeout=10)
    return any(l.startswith(ADB_ADDR) and l.rstrip().endswith("device") for l in out.splitlines())


_MAC_TS_IP = []


def mac_ts_ip():
    """这台电脑的 Tailscale 地址（手机 ping 它用）：配了 web.tailscale_ip 就用，没配就问 tailscale ip -4。"""
    if not _MAC_TS_IP:
        ip = (prconfig.get("web.tailscale_ip", "") or "").strip()
        if not ip:
            _, out = run([TS, "ip", "-4"], timeout=10)
            ip = next((ln.strip() for ln in out.splitlines() if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ln.strip())), "")
        _MAC_TS_IP.append(ip)
    return _MAC_TS_IP[0]


LAN_DEFAULT = PC.with_port(_D["lan"] or "")


def adb_targets(state):
    """down 时能用的 adb 通道：USB 序列号优先，其次局域网地址（最近一次直连看到的 192.168.x，没有就用默认）。"""
    _, out = run([ADB, "devices"], timeout=10)
    usb = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device") and l.split()[0] == _D["usb"]]  # 只认本机的序列号，别动到另一台
    lan = state.get("lan_addr") or LAN_DEFAULT
    return usb + ([lan] if lan else [])


def other_vpn(t):
    """手机上正连着的、不是 Tailscale 的 VPN 包名（比如本人为了用国外应用开着的 Clash）；没有返回 ""。
    安卓同一时间只有一个 VPN，这时再发 CONNECT_VPN 会把对方顶掉，所以有别的 VPN 就不拉 Tailscale。"""
    _, out = run([ADB, "-s", t, "shell", "dumpsys connectivity | grep -o 'VPN CONNECTED extra: VPN:[A-Za-z0-9_.]*'"], timeout=15)
    pkgs = [l.split("VPN:")[-1].strip() for l in out.splitlines() if "VPN:" in l and "com.tailscale.ipn" not in l]
    return pkgs[0] if pkgs else ""


def recover_down_detail(state):
    """路径 down：经 USB 或局域网 adb 让手机的 Tailscale 回来；若 5555 端口丢了但手机在局域网，也尝试无线调试接手。
    返回 (说明文字, adb是否已通, 是否在局域网但5555被拒)。"""
    any_refused = False
    last_restore_err = ""
    kickstarted = False
    for t in adb_targets(state):
        c_out, extra = "", ""
        if ":" in t:
            _, c_out = run([ADB, "connect", t], timeout=10)
        rc, out = run([ADB, "-s", t, "shell", "echo ok"], timeout=10)
        if "ok" not in out and ":" in t:
            host = t.split(":")[0]
            try:
                import adb_restore
                alive, _ = adb_restore.host_reachable(host)
            except Exception as e:
                adb_restore = None
                alive, last_restore_err = False, f"{type(e).__name__}: {e}"
            if alive:
                if "no route to host" in c_out.lower() and not kickstarted and adb_restore is not None:
                    kickstarted = True
                    if getattr(adb_restore, "kickstart_macos_adb", lambda: False)():
                        _, c_out = run([ADB, "connect", t], timeout=10)
                        rc, out = run([ADB, "-s", t, "shell", "echo ok"], timeout=10)
                if "ok" in out:
                    extra = "重启本机 adb 服务后重连 | "
                else:
                    if "no route to host" in c_out.lower():
                        return f"手机在局域网（{host}），但本机 adb 报 No route to host（可能后台 adb 服务缺本地网络权限）", False, False
                    any_refused = True
                    try:
                        rok, rmsg = adb_restore.restore(hosts=[host])
                    except Exception as e:
                        rok, rmsg = False, f"{type(e).__name__}: {e}"[:120]
                    if rok:
                        extra = f"局域网无线调试接手：{rmsg} | "
                        any_refused = False
                        run([ADB, "connect", t], timeout=10)
                        rc, out = run([ADB, "-s", t, "shell", "echo ok"], timeout=10)
                    else:
                        last_restore_err = rmsg
        if "ok" not in out:
            continue
        other = other_vpn(t)
        if other:      # 手机正开着别的 VPN：私网暂停，不抢、不亮屏；本人把 Tailscale 点开后，下一轮看到路径通了就接上
            return f"{extra}手机开着别的 VPN（{other}），私网暂停，不拉 Tailscale，经 {t} 仍可控制", True, False
        acts = []
        _, n = run([ADB, "-s", t, "shell", "dumpsys connectivity | grep -c 'VPN:com.tailscale.ipn'"], timeout=15)
        if n.strip() in ("0", ""):
            run([ADB, "-s", t, "shell", "am broadcast -a com.tailscale.ipn.CONNECT_VPN -n com.tailscale.ipn/.IPNReceiver"], timeout=15)
            acts.append("发 CONNECT_VPN")
            time.sleep(6)
        # Tailscale 重启后 Mac 要等手机先发包才通：亮屏并从手机 ping Mac
        if mac_ts_ip():
            run([ADB, "-s", t, "shell", "input keyevent KEYCODE_WAKEUP; ping -c 3 -W 2 " + mac_ts_ip()], timeout=25)
            acts.append("手机 ping 电脑")
        path2, ms2 = ping(3)
        ok = path2 != "down"
        return f"{extra}经 {t} 自救（{'、'.join(acts)}）→ {path2}" + (f" {ms2}ms 已恢复" if ok else " 没恢复"), True, False
    if any_refused:
        return f"手机在局域网但 {PC.adb_port()} 被拒（{last_restore_err}）", False, True
    return "手机不在局域网也没插线，无 adb 通道可自救（出门或关机；等手机自己的始终开启 VPN 重启它）", False, False


def recover_down(state):
    """兼容旧调用：只返回说明文字。"""
    return recover_down_detail(state)[0]


REFUSED_ALERT = [int(float(h) * 3600) for h in prconfig.get("phone.watchdog.refused_alert_hours", [1, 7])]   # 5555 连不上多久提醒本人：缺省 1 小时一次，还没接回 7 小时再一次（最多两次）


def remote_alert(state, refused, adb_back, now=None):
    """手机私网通、5555 却连不上（重启或没电关机后要本人在 App 里点「恢复远程控制」）超过 phone.watchdog.refused_alert_hours 里的小时数，提醒本人去点。
    曾有手机没电关机、重启后 5555 丢了，隔了 15 个半小时本人点了才接回，中间没人知道，当天整理缺了一大段，所以加了这条。
    quiet.alerts 配的时段里不发，过了时段补发；接回（adb 在线）清零；路径 down 时不算也不清零（手机出门或关机，5555 多半还是断的）。返回写进日志的一句（没事返回空串）。"""
    now = time.time() if now is None else now
    if adb_back:
        if state.pop("refused_since", None) is not None:
            n = len(state.pop("refused_alerts", []))
            return f" | 远程控制接回了（飞书叫过本人 {n} 次）" if n else ""
        return ""
    if not refused:
        return ""
    since = state.setdefault("refused_since", now)
    sent = state.setdefault("refused_alerts", [])
    if len(sent) >= len(REFUSED_ALERT) or now - since < REFUSED_ALERT[len(sent)] or PC.in_window(PC.quiet_window("alerts"), PC.now_minute(now)):
        return ""
    hours = (now - since) / 3600
    text = (f"手机远程控制断了约 {hours:.0f} 小时（{time.strftime('%m-%d %H:%M', time.localtime(since))} 起，多半是重启或没电关机过）。"
            "手机连着 Wi-Fi 时，打开「个人记录」App，点顶上红卡片里的「恢复远程控制」，几分钟内 Mac 会自己接上（纯 5G 下接不上）。断着的时候录音照录，只是拉不下来，整理会缺这一段。")
    try:
        PC.notify(text, f"remote-refused-{int(since)}-{len(sent) + 1}")
    except Exception as e:
        return f" | 提醒本人点恢复没发出去：{type(e).__name__}: {e}"[:120]
    sent.append(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)))
    return f" | 5555 断了 {hours:.1f} 小时，提醒本人去 App 点「恢复远程控制」（第 {len(sent)} 次）"


def path_kind(path):
    """direct / derp / down / other（检查命令自己出错）。"""
    if path.startswith("direct:"):
        return "direct"
    if path.startswith("derp:"):
        return "derp"
    return "down" if path == "down" else "other"


def pull_state():
    """硬盘上这台手机的 .audio_last_pull.json（capture_pull 写的）；读不到（硬盘没插、没拉过）返回 {}。"""
    try:
        with open(os.path.join(PC.phone_base(_D), ".audio_last_pull.json"), encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def maybe_kick_pull(state, kind, now):
    """手机回到直连网络就叫起一次 midday.py --force：离开私网/绕中继超过 15 分钟再回来；或上一轮拉取没拉完、线路现在是直连的（最多连叫 3 次）。
    返回写进日志的一句（没动作返回空串）。拉取正在跑（midday / capture_pull 进程在）不重复叫；midday 自己也有锁，两个撞上后到的退出。"""
    if kind != "direct":
        return ""
    away = state.pop("away_since", None)
    if not prconfig.get("phone.watchdog.kick_pull", True):
        return ""
    why, retry = None, False
    if away and now - away >= AWAY_MIN:
        why = f"手机离开网络约 {int((now - away) / 60)} 分钟后回来了"
    else:
        st = pull_state()
        if st.get("complete") is True:
            state["incomplete_kicks"] = 0
        elif st.get("complete") is False and state.get("incomplete_kicks", 0) < KICK_INCOMPLETE_MAX:
            why, retry = f"上一轮拉取没拉完（{len(st.get('failed') or [])} 件没拉成）", True
    if not why or now - state.get("last_kick", 0) < KICK_GAP:
        return ""
    if PC.process_running(r"midday\.py|capture_pull\.py"):
        return f" | {why}，但拉取正在跑，不重复叫"
    try:
        import portable
        portable.spawn_detached([sys.executable, os.path.join(ROOT, "scripts", "midday.py"), "--force"], log_path=os.path.join(OUT, f"wifi_pull{_D['suffix']}.log"),
                                cwd=ROOT, env=dict(os.environ, PHONE_ID=_D["key"]))
    except Exception as e:
        return f" | {why}，叫拉取没成：{type(e).__name__}: {e}"[:140]
    state["last_kick"] = now
    if retry:
        state["incomplete_kicks"] = state.get("incomplete_kicks", 0) + 1
    return f" | {why}，叫起一次拉取（midday.py --force）"


def log(msg):
    os.makedirs(OUT, exist_ok=True)
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line)
    lines = []
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as f:
            lines = f.read().splitlines()[-1999:]
    lines.append(line)
    with open(LOG, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    PC.need_phone("ts_watchdog")         # 没配手机：打印「[跳过] …没配手机」退出码 0
    status_only = "--status" in sys.argv or "--dry-run" in sys.argv     # --dry-run = --status：只看现在走哪条路，不修
    if not PHONE_TS_IP:                  # 没写私网地址：不查 Tailscale 线路，只做体检（USB / 局域网）
        if status_only:
            print("没配私网地址（设备清单 ts_ip），不查 Tailscale 线路")
            return
        try:
            import phone_health
            t = PC.adb_target(_D)
            if t:
                phone_health.watch(t)
        except Exception as e:
            log(f"记录体检出错：{type(e).__name__}: {e}"[:200])
        return
    state = {}
    if os.path.exists(STATE):
        try:
            state = json.load(open(STATE, encoding="utf-8"))
        except Exception:
            state = {}

    path, ms = ping(3)
    m = re.match(r"direct:(192\.168\.\d+\.\d+):", path)
    if m and not status_only:
        state["lan_addr"] = m.group(1) + ":" + str(PC.adb_port())
    note = f"路径 {path}" + (f" {ms}ms" if ms is not None else "")
    if status_only:
        print(note, "| adb", "在线" if adb_ok() else "不在线")
        return

    if path.startswith("derp:"):
        if state.get("last_kind") == "down" and state.get("down_since") and time.time() - state["down_since"] >= 20 * 60:     # 断开 20 分钟以上再回来 = 换了网，退避清零马上试
            state["last_rebind_fail"], state["rebind_fails"] = 0, 0
        backoff = min(BACKOFF * 2 ** state.get("rebind_fails", 0), BACKOFF_MAX)
        if time.time() - state.get("last_rebind_fail", 0) < backoff:
            note += " | 上次 rebind 没修好，退避中"
        else:
            run([TS, "debug", "rebind"], timeout=20)
            run([TS, "debug", "restun"], timeout=20)
            time.sleep(3)
            path2, ms2 = ping(10)
            fixed = path2.startswith("direct:")
            note += f" | rebind 后 {path2}" + (f" {ms2}ms" if ms2 is not None else "") + (" 已修好" if fixed else " 没修好")
            state["last_rebind_fail"] = 0 if fixed else time.time()
            state["rebind_fails"] = 0 if fixed else min(state.get("rebind_fails", 0) + 1, 2)
            path = path2

    refused = adb_back = False
    if path.startswith("error:"):
        note += " | 检查命令本身出错，不是手机的问题"
    elif path != "down":
        if not adb_ok():
            _, out = run([ADB, "connect", ADB_ADDR], timeout=15)
            ok = adb_ok()
            note += " | adb 重连" + ("成功" if ok else "失败：" + out.strip()[:80] + f"（手机重启过就要插线 adb tcpip {PC.adb_port()}）")
            if not ok and "refused" in out.lower():
                # 5555 丢了（手机重启/没电关机）：本人在 App 里点「恢复远程控制」打开无线调试后，这里扫端口接手（见 adb_restore.py）；没点就扫不到，什么都不改
                refused = True
                try:
                    import adb_restore
                    rok, rmsg = adb_restore.restore()
                    note += " | 无线调试接手：" + rmsg
                    refused, adb_back = not rok, rok
                except Exception as e:
                    note += f" | 无线调试接手出错：{type(e).__name__}: {e}"[:120]
            elif ok:
                adb_back = True
        else:
            note += " | adb 在线"
            adb_back = True
    else:
        note += " | 手机不在私网（关机、没网或 Tailscale 被杀）"
        if time.time() - state.get("last_recover", 0) > 2 * 60:
            state["last_recover"] = time.time()
            res, lan_adb_ok, lan_refused = recover_down_detail(state)
            note += " | " + res
            if "已恢复" in res:
                path = "direct:recovered"
            adb_back = adb_back or lan_adb_ok
            refused = refused or lan_refused

    note += remote_alert(state, refused, adb_back)

    # 手机离开多久、什么时候回来的：离开（绕中继/断开）记 away_since；回到直连时叫一次拉取
    now_ts, kind = time.time(), path_kind(path)
    if kind in ("derp", "down"):
        state.setdefault("away_since", now_ts)
    if kind == "down" and state.get("last_kind") != "down":
        state["down_since"] = now_ts
    if kind == "direct" or adb_back:
        state["last_ok_ts"] = now_ts
    try:
        note += maybe_kick_pull(state, kind, now_ts)
    except Exception as e:
        note += f" | 叫拉取出错：{type(e).__name__}: {e}"[:100]
    state["last_kind"] = kind

    # 状态没变且一切正常就不每次都写日志，只在变化或有动作时写
    key = re.sub(r" \d+ms", "", note)
    quiet = key == state.get("last_key") and "rebind" not in note and "重连" not in note
    state["last_key"] = key
    state["last_check"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
    if not quiet:
        log(note)

    # 顺带查手机上的记录（录音、定位、空间、电量），每 15 分钟最多一次，有问题飞书提醒；出错不影响看门狗本身
    if path not in ("down",) and not path.startswith("error:") and adb_ok():
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import phone_health
            phone_health.watch(ADB_ADDR)
        except Exception as e:
            log(f"记录体检出错：{type(e).__name__}: {e}"[:200])


if __name__ == "__main__":
    main()
