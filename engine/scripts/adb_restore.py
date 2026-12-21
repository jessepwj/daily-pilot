#!/usr/bin/env python3
"""adb_restore：手机重启或没电关机后 adb 的 5555 端口丢了，这里经手机的「无线调试」端口把它重新打开。

流程（在小米 Android 16 上实测）：
  1. 手机 Daily Pilot App 后台看护（Care.tick → RemoteCtl.autoRestoreAsync）发现 5555 丢失且连着 Wi-Fi 时，自动用 WRITE_SECURE_SETTINGS 打开无线调试（adb_wifi_enabled=1）；App 首页也保留「恢复远程控制」按钮可手动立即重试；
  2. 本脚本按「局域网 lan 优先、私网 ts_ip 其次」检查可达地址：macOS 局域网先走 mDNS（_adb-tls-connect._tcp）秒级定位端口，没找到或跨私网再扫 32768–60999 开放端口（256 并发，避免 Wi-Fi 丢包）；
  3. adb connect 该端口（电脑的密钥已被手机信任，不用配对），执行 `adb tcpip 5555`（端口取 phone.connect.adb_port），等它起来后连上；
  4. 经 5555 把无线调试关掉（adb_wifi_enabled=0，不留多余的口），断开临时连接。
由 ts_watchdog 在「5555 连不上」（无论私网通还是私网断但人在同一局域网）时调用；没开无线调试（如未连 Wi-Fi 或新 Wi-Fi 待确认）时扫一圈没有开放端口，什么都不改。
没配手机或设备清单里既没有 ts_ip 也没有 lan：「[跳过]」退出码 0。

用法：python3 scripts/adb_restore.py        （PHONE_ID 选手机，默认 main；成功退出码 0，没找到 1）
"""
import asyncio, os, re, socket, subprocess, sys, time
try:
    import resource      # 只有 macOS/Linux 有；Windows 没有，也不需要调高连接数上限
except ImportError:
    resource = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
_D = PC.device(required=False)
IP = PC.net_host(_D)
PORT = PC.adb_port()
ADDR = IP + ":" + str(PORT) if IP else ""
LO, HI = 32768, 60999          # adbd 的无线调试端口取自系统临时端口段
CONCURRENCY, TIMEOUT = 256, 0.5    # Wi-Fi 下 1000 并发容易触发丢包漏扫；256 并发兼顾速度与稳妥


def adb(*a, timeout=20):
    try:
        r = subprocess.run([ADB, *a], capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return "timeout"


def _candidate_hosts(d=None, hosts=None):
    """候选主机地址（不带端口）：默认局域网 lan 优先，其次私网 ts_ip（不依赖 Tailscale 也能就近恢复）。"""
    if hosts is not None:
        raw = hosts
    else:
        d = d or _D
        raw = [(d.get("lan") or "").split(":")[0], d.get("ts_ip") or ""]
    out = []
    for h in raw:
        ip = str(h or "").split(":")[0].strip()
        if ip and ip not in out:
            out.append(ip)
    return out


def _ping_host(host):
    if sys.platform == "win32":
        cmd = ["ping", "-n", "1", "-w", "800", host]
    elif sys.platform == "darwin":
        cmd = ["ping", "-c", "1", "-W", "800", host]
    else:
        cmd = ["ping", "-c", "1", "-W", "1", host]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=3).returncode == 0
    except Exception:
        return False


def host_reachable(host, timeout=0.8):
    """快速判断主机是否可达及 5555 是否已开：(可达?, 5555已开?)。
    局域网不在线时 <1.5 秒跳过，避免对不可达 IP 扫 2.8 万个端口；5555 被拒（ConnectionRefusedError）说明主机在线。"""
    if not host:
        return False, False
    try:
        s = socket.create_connection((host, PORT), timeout=timeout)
        s.close()
        return True, True
    except ConnectionRefusedError:
        return True, False
    except OSError:
        return _ping_host(host), False


def _is_private_ip(host):
    return bool(re.match(r"^(?:192\.168\.|10\.|172\.(?:1[6-9]|2\d|3[01])\.)", host or ""))


def _run_bounded(cmd, wait_sec):
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError:
        return ""
    try:
        out, _ = p.communicate(timeout=wait_sec)
        return out or ""
    except subprocess.TimeoutExpired:
        p.terminate()
        try:
            out, _ = p.communicate(timeout=1.5)
        except Exception:
            p.kill()
            out = ""
        return out or ""


def _mdns_ports(host, usb=""):
    """macOS 局域网用 dns-sd 查 _adb-tls-connect._tcp，1–2 秒直接定位无线调试端口（零发包风暴）。"""
    if sys.platform != "darwin" or not _is_private_ip(host):
        return []
    out = _run_bounded(["dns-sd", "-B", "_adb-tls-connect._tcp", "local."], 1.5)
    names = []
    for n in re.findall(r"_adb-tls-connect\._tcp\.\s+(\S+)", out):
        if n not in names:
            names.append(n)
    if not names:
        return []
    if usb:
        names.sort(key=lambda n: 0 if f"adb-{usb}-" in n else 1)
    ports = []
    for name in names[:4]:
        l_out = _run_bounded(["dns-sd", "-L", name, "_adb-tls-connect._tcp", "local."], 1.2)
        m = re.search(r"can be reached at\s+(\S+?):(\d+)", l_out)
        if not m:
            continue
        target_host, port = m.group(1).rstrip("."), int(m.group(2))
        ips = set()
        try:
            for info in socket.getaddrinfo(target_host, None, socket.AF_INET):
                ips.add(info[4][0])
        except OSError:
            pass
        if (ips and host in ips) or (not ips and usb and f"adb-{usb}-" in name):
            if port not in ports:
                ports.append(port)
    return ports


async def _probe(sem, host, port, found):
    async with sem:
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(host, port), TIMEOUT)
            found.append(port)
            w.close()
        except Exception:
            pass


def scan(ip=None):
    target = ip or IP
    if not target:
        return []
    try:
        if resource:
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            resource.setrlimit(resource.RLIMIT_NOFILE, (min(max(soft, CONCURRENCY + 200), hard if hard > 0 else 10240), hard))
    except Exception:
        pass

    async def go():
        sem, found = asyncio.Semaphore(CONCURRENCY), []
        await asyncio.gather(*[_probe(sem, target, p, found) for p in range(LO, HI + 1)])
        return sorted(found)
    return asyncio.run(go())


def tcp_open(port=None, host=None):
    target = host or IP
    if not target:
        return False
    try:
        socket.create_connection((target, port or PORT), timeout=3).close()
        return True
    except OSError:
        return False


def kickstart_macos_adb():
    """macOS 下当后台进程唤醒的 adb daemon 报 No route to host 时，经 LaunchAgent 重拉 adb 服务。"""
    if sys.platform != "darwin":
        return False
    try:
        subprocess.run([ADB, "kill-server"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass
    uid = os.getuid()
    agents_dir = os.path.expanduser("~/Library/LaunchAgents")
    candidates = []
    if os.path.isdir(agents_dir):
        names = sorted(os.listdir(agents_dir))
        for fname in names:
            if fname.endswith((".adb.plist", ".adb-server.plist", "-adb.plist")):
                candidates.append(os.path.join(agents_dir, fname))
        candidates.sort(key=lambda p: (0 if os.path.basename(p) == "app.dailypilot.adb.plist" else 1, p))
    restarted = False
    for plist_path in candidates:
        label = os.path.splitext(os.path.basename(plist_path))[0]
        target = f"gui/{uid}/{label}"
        try:
            r = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True, timeout=8)
            if r.returncode != 0:
                subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", plist_path], capture_output=True, text=True, timeout=8)
                r = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True, timeout=8)
            if r.returncode == 0:
                restarted = True
                break
        except (OSError, subprocess.SubprocessError):
            continue
    if not restarted:
        try:
            r = subprocess.run([ADB, "start-server"], capture_output=True, text=True, timeout=8)
            restarted = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            restarted = False
    if restarted:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            try:
                s = socket.create_connection(("127.0.0.1", 5037), timeout=0.15)
                s.close()
                break
            except OSError:
                time.sleep(0.1)
    return restarted


def _try_connect_and_tcpip(host, port):
    tls = f"{host}:{port}"
    addr = f"{host}:{PORT}"
    out = adb("connect", tls, timeout=15)
    if "no route to host" in out.lower():
        return "noroute", out.strip()
    if "connected to " not in out.lower():
        return "skip", out.strip()
    adb("-s", tls, "tcpip", str(PORT), timeout=15)
    for _ in range(8):
        time.sleep(1.5)
        if tcp_open(host=host):
            break
    else:
        return "fail", f"经 {tls} 发了 tcpip 但 {PORT} 没起来"
    for _ in range(10):            # tcpip 之后 adbd 重启，连接先是 offline，要等变成 device 才能执行命令
        adb("connect", addr, timeout=15)
        if adb("-s", addr, "get-state", timeout=10).strip() == "device":
            break
        time.sleep(1.5)
    else:
        return "fail", f"已切回 {PORT} 但 {addr} 没变成 device 状态（可能仍 offline）"
    adb("-s", addr, "shell", "settings put global adb_wifi_enabled 0", timeout=15)
    adb("disconnect", tls, timeout=10)
    return "ok", f"经无线调试端口 {port} 恢复了 {PORT}（{host}），已关掉无线调试"


def restore(hosts=None):
    """返回 (成功?, 说明)。优先探测可达的局域网 lan，再试私网 ts_ip。"""
    cands = _candidate_hosts(_D, hosts)
    if not cands:
        return False, "设备清单里没有私网地址（ts_ip）也没有局域网地址（lan），没法扫无线调试端口"
    reachable_any = False
    noroute = None
    unmatched = []
    kickstarted = False

    def _attempt(host, p):
        nonlocal kickstarted
        st, msg = _try_connect_and_tcpip(host, p)
        if st == "noroute" and not kickstarted:
            kickstarted = True
            if kickstart_macos_adb():
                st, msg = _try_connect_and_tcpip(host, p)
        return st, msg

    for host in cands:
        alive, already_open = host_reachable(host)
        if already_open:
            return True, f"{host}:{PORT} 本来就开着"
        if not alive:
            continue
        reachable_any = True
        tried = set()
        for p in _mdns_ports(host, _D.get("usb", "")):
            tried.add(p)
            st, msg = _attempt(host, p)
            if st == "ok":
                return True, msg
            if st == "fail":
                return False, msg
            if st == "noroute":
                noroute = (host, p)
                break
        if noroute and noroute[0] == host:
            continue
        ports = [p for p in scan(host) if p not in tried]
        for p in ports:
            st, msg = _attempt(host, p)
            if st == "ok":
                return True, msg
            if st == "fail":
                return False, msg
            if st == "noroute":
                noroute = (host, p)
                break
            unmatched.append(p)
    if noroute:
        h, p = noroute
        return False, f"扫到 {h}:{p} 无线调试已开，但本机 adb 服务报 No route to host（可能由受限后台进程启动，重启 adb 服务可恢复）"
    if not reachable_any:
        return False, f"目标地址均不可达（{', '.join(cands)}）：手机不在局域网也没连上私网"
    if unmatched:
        return False, f"扫到端口 {unmatched[:5]} 但都不是 adb"
    return False, "没扫到开放端口（无线调试没开：本人还没点按钮，或手机没连 Wi-Fi）"


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        PC.need_phone("adb_restore")
        print(f"[dry-run] 候选地址：{_candidate_hosts(_D)}，端口 {PORT}")
        sys.exit(0)
    PC.need_phone("adb_restore")
    ok, msg = restore()
    print(("OK " if ok else "FAIL ") + msg)
    sys.exit(0 if ok else 1)
