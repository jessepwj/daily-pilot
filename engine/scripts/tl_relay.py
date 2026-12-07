#!/usr/bin/env python3
"""tl_relay：让手机上的「个人记录」App 读到电脑的时间线（tl-serve）——在手机上起一个本机中转。

为什么要有它：手机上的 Tailscale 是不可绕过的 VPN 时，GlassCam 被排除在 VPN 之外
（为了能绑定眼镜热点，否则 Binding socket to network … EPERM），所以 App 到不了电脑的 Tailscale 地址；
手机 shell（uid 2000）没被排除，到得了。办法：用 shell 身份在手机上监听 127.0.0.1:18766，把每个连接转给 Mac 的 tl-serve；
App 连 127.0.0.1:18766（回环对任何 uid 都通），页面、反馈框、/api 调用全走这一条，Host/Origin 仍是 127.0.0.1，tl-serve 的检查照过。

  PHONE_ID=main python3 scripts/tl_relay.py status    看中转在不在
  PHONE_ID=main python3 scripts/tl_relay.py ensure    不在就起（在且参数对就不动）；app_watch 每 10 分钟调一次，部署后也调
  PHONE_ID=main python3 scripts/tl_relay.py stop      停掉
  PHONE_ID=main python3 scripts/tl_relay.py key       把口令写进手机 App 的配置（tl_key）；口令存在电脑的 <状态目录>/tl-relay-token（状态目录 = paths.state_dir；600，没有就生成）

口令：中转监听在手机回环地址，手机里别的 App 也连得到；所以 App 经中转取页面/调接口时带 cookie tlk=<口令>，
tl-serve 对「来源是 Tailscale 地址、Host 却是 127.0.0.1/localhost」（= 经手机中转进来的）的请求核对口令，没有或不对回 403；
Mac 本机来的请求（来源 127.0.0.1）和手机浏览器直连 Tailscale 地址的请求不受影响。tl-serve 那一侧加检查（口令文件路径同上）。

中转进程是 shell 身份的 toybox nc -L，父进程 1，adb 断开重连不受影响；手机重启或被系统杀了就没了，由 ensure 补。
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tl"))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
RELAY_PORT = 18766            # 手机上的本机端口；App 的缺省取址（Tl.RELAY_PORT）要跟它一致
LISTEN = "127.0.0.1"


TOKEN_FILE = os.path.join(PC.state_dir(), "tl-relay-token")


def token():
    """口令；没有就生成（文件权限 600）。"""
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            t = f.read().strip()
        if t:
            return t
    except FileNotFoundError:
        pass
    import secrets
    t = secrets.token_urlsafe(24)
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(t + "\n")
    return t


def push_key():
    """把口令写进手机 App 的配置。"""
    app = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    p = subprocess.run([sys.executable, app, "set", "tl_key", token()], capture_output=True, timeout=60, env=os.environ)
    return p.returncode == 0, (p.stdout + p.stderr).decode("utf-8", errors="replace")[-200:]


def _target():
    import webcfg
    return webcfg.TAILSCALE_IP, webcfg.PORT


def _cmdline():
    host, port = _target()
    return f"toybox nc -s {LISTEN} -p {RELAY_PORT} -L toybox nc {host} {port}"


def _sh(dev, cmd, timeout=30):
    p = subprocess.run([ADB, "-s", dev, "shell", cmd], capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", errors="replace")


def running(dev):
    """手机上现有的中转进程：[(pid, args)]。"""
    rc, out = _sh(dev, f"ps -A -o PID,ARGS | grep -F -- '-p {RELAY_PORT} -L' | grep -v grep")
    res = []
    for ln in out.splitlines():
        ln = ln.strip()
        if not ln or not ln[0].isdigit():
            continue
        pid, _, args = ln.partition(" ")
        res.append((int(pid), args.strip()))
    return res


def probe(dev):
    """经中转取一次 /api/app/latest，返回 HTTP 状态码（取不到返回 None）。"""
    rc, out = _sh(dev, f"curl -s -m 8 -o /dev/null -w '%{{http_code}}' -H 'Cookie: tlk={token()}' http://127.0.0.1:{RELAY_PORT}/api/app/latest")
    out = out.strip()
    return int(out) if out.isdigit() else None


def stop(dev):
    for pid, _ in running(dev):
        _sh(dev, f"kill {pid}")


def ensure(dev, dry_run=False):
    """保证中转在跑；返回一句话说明做了什么。"""
    want = _cmdline()
    cur = running(dev)
    if cur and all(a == want for _, a in cur) and len(cur) == 1:
        return f"中转在（pid {cur[0][0]}）"
    if dry_run:
        return "中转不在或参数不对（dry-run，不起）"
    for pid, _ in cur:
        _sh(dev, f"kill {pid}")
    if cur:
        time.sleep(0.5)
    _sh(dev, f"nohup setsid {want} >/dev/null 2>&1 &", timeout=15)
    time.sleep(1.0)
    now = running(dev)
    if len(now) == 1:
        return f"中转已起（pid {now[0][0]}）" + ("，替换了旧的" if cur else "")
    return f"中转没起来（ps 看到 {len(now)} 个）"


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd in ("-h", "--help"):
        print(__doc__)
        return
    PC.need_phone("tl_relay")
    from phonelab import DEV
    if cmd == "status":
        r = running(DEV)
        print(f"设备 {DEV}；中转进程 {r or '无'}；目标 {_target()[0]}:{_target()[1]}；经中转取 /api/app/latest → {probe(DEV)}")
    elif cmd == "ensure":
        print(ensure(DEV))
    elif cmd == "key":
        ok, out = push_key()
        print("口令已写进手机配置" if ok else "写入失败：" + out)
    elif cmd == "stop":
        stop(DEV)
        print("已停")
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
