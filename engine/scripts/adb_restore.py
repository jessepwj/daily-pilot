#!/usr/bin/env python3
"""adb_restore：手机重启或没电关机后 adb 的 5555 端口丢了，这里经手机的「无线调试」端口把它重新打开。

流程（在小米 Android 16 上实测）：
  1. 手机 Daily Pilot App 后台看护（Care.tick → RemoteCtl.autoRestoreAsync）发现 5555 丢失且连着 Wi-Fi 时，自动用 WRITE_SECURE_SETTINGS 打开无线调试（adb_wifi_enabled=1）；App 首页也保留「恢复远程控制」按钮可手动立即重试；
  2. 本脚本在手机的网络地址（设备清单的私网地址 ts_ip，没有就用局域网地址 lan）上扫 32768–60999 的开放端口，找到无线调试端口（每次开启端口都不同）；
  3. adb connect 该端口（电脑的密钥已被手机信任，不用配对），执行 `adb tcpip 5555`（端口取 phone.connect.adb_port），等它起来后连上；
  4. 经 5555 把无线调试关掉（adb_wifi_enabled=0，不留多余的口），断开临时连接。
由 ts_watchdog 在「私网通、5555 连不上」时每轮调用一次；没开无线调试（如未连 Wi-Fi 或新 Wi-Fi 待确认）时扫一圈没有开放端口，什么都不改。
没配手机或设备清单里既没有 ts_ip 也没有 lan：「[跳过]」退出码 0。

用法：python3 scripts/adb_restore.py        （PHONE_ID 选手机，默认 main；成功退出码 0，没找到 1）
"""
import asyncio, os, socket, subprocess, sys, time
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
CONCURRENCY, TIMEOUT = 1000, 1.5    # macOS 默认只许开 256 个连接，scan() 里先调高，不然全部静默失败


def adb(*a, timeout=20):
    try:
        r = subprocess.run([ADB, *a], capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return "timeout"


async def _probe(sem, port, found):
    async with sem:
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(IP, port), TIMEOUT)
            found.append(port)
            w.close()
        except Exception:
            pass


def scan():
    try:
        if resource:
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            resource.setrlimit(resource.RLIMIT_NOFILE, (min(max(soft, CONCURRENCY + 200), hard if hard > 0 else 10240), hard))
    except Exception:
        pass

    async def go():
        sem, found = asyncio.Semaphore(CONCURRENCY), []
        await asyncio.gather(*[_probe(sem, p, found) for p in range(LO, HI + 1)])
        return sorted(found)
    return asyncio.run(go())


def tcp_open(port=None):
    try:
        socket.create_connection((IP, port or PORT), timeout=3).close()
        return True
    except OSError:
        return False


def restore():
    """返回 (成功?, 说明)。"""
    if not IP:
        return False, "设备清单里没有私网地址（ts_ip）也没有局域网地址（lan），没法扫无线调试端口"
    if tcp_open():
        return True, f"{PORT} 本来就开着"
    ports = scan()
    if not ports:
        return False, "没扫到开放端口（无线调试没开：本人还没点按钮，或手机没连 Wi-Fi）"
    for p in ports:
        tls = f"{IP}:{p}"
        out = adb("connect", tls, timeout=15)
        if "connected" not in out:
            continue
        adb("-s", tls, "tcpip", str(PORT), timeout=15)
        for _ in range(8):
            time.sleep(1.5)
            if tcp_open():
                break
        else:
            return False, f"经 {tls} 发了 tcpip 但 {PORT} 没起来"
        for _ in range(10):            # tcpip 之后 adbd 重启，连接先是 offline，要等变成 device 才能执行命令
            adb("connect", ADDR, timeout=15)
            if adb("-s", ADDR, "get-state", timeout=10).strip() == "device":
                break
            time.sleep(1.5)
        adb("-s", ADDR, "shell", "settings put global adb_wifi_enabled 0", timeout=15)
        adb("disconnect", tls, timeout=10)
        return True, f"经无线调试端口 {p} 恢复了 {PORT}，已关掉无线调试"
    return False, f"扫到端口 {ports[:5]} 但都不是 adb"


if __name__ == "__main__":
    PC.need_phone("adb_restore")
    ok, msg = restore()
    print(("OK " if ok else "FAIL ") + msg)
    sys.exit(0 if ok else 1)
