"""`daily-pilot pc link`: a code on the screen that connects a phone. The Hub makes it (hub/invite.py) and shows the page."""

from __future__ import annotations

import json
import os
import platform
import sys
import webbrowser
from typing import Any

from daily_pilot.hub import daemon

ASK_USER = "打开手机上的 Daily Pilot，点最下面的「电脑」，再点「扫一扫」，对准电脑屏幕上的二维码"
_CHECK = "`daily-pilot pc link --check` 看连上没有"


def _open(url: str) -> bool:
    """In a browser with a window: on a Linux without a desktop this would be one inside the terminal, and never come back."""
    if platform.system() == "Linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        return bool(webbrowser.open(url))
    except (OSError, webbrowser.Error):
        return False


def pc_link(open_page: bool = True, start: bool = True) -> dict[str, Any]:
    """An invitation from the Hub that runs here. start: start one if there is none."""
    port = daemon.hub_port()
    began: dict[str, Any] = {}
    if not daemon.hub_running(port):
        if not start:
            return {"ok": False, "code": "hub_not_running", "error": "AI Hub 没在运行"}
        began = daemon.start_hub()
        if not began.get("ok"):
            return {"ok": False, "code": "hub_not_running", "error": f"AI Hub 没启动起来：{began.get('error', '')}", "hub": began}
    firewall = daemon.firewall_open(port) if platform.system() == "Windows" else True
    got = daemon._ask(port, "/hub/pair/invite", json.dumps({"firewall_open": firewall}).encode(), timeout=30.0)
    if got is None:
        return {"ok": False, "code": "hub_too_old", "error": "正在运行的 AI Hub 是旧版，还不会给二维码", "next": "`daily-pilot pc hub stop` 再 `daily-pilot pc hub start`，然后重试"}
    if not got.get("ok"):
        return got
    opened = open_page and _open(got["page"])
    steps = [] if firewall else ["Windows 防火墙还没放行，手机会连不上：先运行 `daily-pilot pc hub open-firewall`，弹出的窗口请用户点「是」"]
    steps.append(f"电脑上已经打开二维码页面。对用户说：「{ASK_USER}」" if opened
                 else f"页面没有自动打开：在这台电脑的浏览器里打开 page，再对用户说「{ASK_USER}」")
    steps.append(f"不方便扫的，把 link 单独发给他本人，粘贴到手机的同一页里（{got['expires_in_s'] // 60} 分钟内有效，只能用一次，别发到群里）")
    steps.append(f"手机上没有「扫一扫」，说明 App 太旧，先更新手机上的 App。最后用 {_CHECK}")
    return {**got, "opened": opened, "firewall_open": firewall, **({"hub": began} if began.get("next") or began.get("warning") else {}), "next": "；".join(steps)}


def pc_link_check() -> dict[str, Any]:
    """Has a phone taken the last one?"""
    got = daemon._ask(daemon.hub_port(), "/hub/pair/status")
    if got is None:
        return {"ok": False, "code": "hub_not_running", "error": "AI Hub 没在运行，或者是旧版", "next": "运行 `daily-pilot pc link` 重新开始"}
    state = got["state"]
    say = {
        "open": "还没有手机来扫，等用户扫完再看一次",
        "used": "连上了。让用户看一眼手机「电脑」页，能看到电脑上的 AI 软件就好了",
        "expired": "二维码已经失效，没有手机连上。运行 `daily-pilot pc link` 换一个",
        "none": "还没有给过二维码（AI Hub 重启后也会这样）。运行 `daily-pilot pc link`",
    }
    return {**got, "connected": state == "used", "next": say[state]}


def print_code(link: str) -> None:
    from daily_pilot.hub.invite import qr_text

    if sys.stdout.isatty() and platform.system() == "Windows":
        os.system("")  # lets the console take colors
    print(qr_text(link, color=sys.stdout.isatty()))
