"""webcfg：时间线网页服务（tl/serve.py）的地址，view.py、skel/publish.py、serve.py 共用。取自配置 web.*（prconfig）。

缺省只绑 127.0.0.1（web.remote=false）；web.remote=true 才另绑本机 Tailscale 地址（Tailscale 网里只有自己的设备，手机也能开），飞书链接也随之换成 Tailscale 地址；任何时候都不绑 0.0.0.0。
Tailscale 地址：web.tailscale_ip 配了就用它；没配（空）就问一次 `tailscale ip -4`（tailscale_ip()），找不到也不绑任何地址（空地址会绑到所有网卡，绝不允许）。
"""
import os
import subprocess
import sys

_SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
import prconfig  # noqa: E402

LOOPBACK = prconfig.get("web.loopback")
TAILSCALE_IP = prconfig.get("web.tailscale_ip")
PORT = prconfig.get("web.port")
REMOTE = bool(prconfig.get("web.remote"))     # 关：只在本机；开：另绑 Tailscale，手机也能开


_DETECTED = []


def tailscale_ip():
    """配置里的 Tailscale 地址；没配就问一次 tailscale ip -4（结果在进程里缓存；问不到是 ""，调用方不许拿空串去绑地址）。"""
    if TAILSCALE_IP:
        return TAILSCALE_IP
    if not _DETECTED:
        ip = ""
        try:
            r = subprocess.run([prconfig.tool("tailscale"), "ip", "-4"], capture_output=True, text=True, timeout=5)
            ip = (r.stdout.split() or [""])[0] if r.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            pass
        if ip:       # 只缓存问到的；没问到下次再问（Tailscale 可能刚起来）
            _DETECTED.append(ip)
        return ip
    return _DETECTED[0]


def base_url():
    return f"http://{(tailscale_ip() or LOOPBACK) if REMOTE else LOOPBACK}:{PORT}"


def page_url(name):
    """name：'2026-10-15' 或 '2026-10-15.html' 或 'index.html'。"""
    name = str(name)
    if not name.endswith(".html"):
        name += ".html"
    return f"{base_url()}/{name}"
