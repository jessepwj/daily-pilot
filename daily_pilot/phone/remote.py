"""Optional 5G / cross-network remote Android control via Tailscale (not bundled in APK to avoid VPN conflicts)."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from daily_pilot.config import apply_answers, upsert_device
from daily_pilot.phone.adb import probe_device_info, resolve_target_serial, run_adb

TAILSCALE_ANDROID_PKG = "com.tailscale.ipn"


def find_tailscale_cli() -> str | None:
    on_path = shutil.which("tailscale")
    if on_path:
        return on_path
    if platform.system() == "Darwin":
        mac_cli = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
        if mac_cli.is_file():
            return str(mac_cli)
    if platform.system() == "Windows":
        for guess in (
            Path("C:/Program Files/Tailscale/tailscale.exe"),
            Path("C:/Program Files (x86)/Tailscale/tailscale.exe"),
        ):
            if guess.is_file():
                return str(guess)
    return None


def check_pc_tailscale() -> dict[str, Any]:
    cli = find_tailscale_cli()
    if not cli:
        return {
            "ok": False,
            "installed": False,
            "ip": "",
            "install_hint": (
                "Windows 可运行 `winget install Tailscale.Tailscale`（或官网下载）；macOS 可从官网/App Store 安装 Tailscale。"
            ),
        }
    p = subprocess.run([cli, "ip", "-4"], capture_output=True, text=True, errors="replace", timeout=8)
    ips = [line.strip() for line in p.stdout.splitlines() if re.match(r"^100\.\d+\.\d+\.\d+$", line.strip())]
    if p.returncode == 0 and ips:
        return {"ok": True, "installed": True, "cli": cli, "ip": ips[0]}
    return {
        "ok": False,
        "installed": True,
        "cli": cli,
        "ip": "",
        "error": (p.stderr or p.stdout).strip() or "电脑端 Tailscale 尚未登录或未连接",
        "install_hint": "请先打开电脑端 Tailscale 并登录同一账号，确认右上角/托盘显示已连接。",
    }


def setup_phone_remote_tailscale(serial: str | None = None) -> dict[str, Any]:
    """Check PC & Android Tailscale, apply Android keep-alive, save tailscale_ip, and verify 5555 connectivity."""
    pc = check_pc_tailscale()
    if not pc.get("ok"):
        return {
            "ok": False,
            "code": "ERR_PC_TAILSCALE_NOT_READY",
            "title": "电脑端 Tailscale 尚未就绪",
            "user_action": pc.get("install_hint", "请先在电脑安装并登录 Tailscale。"),
            "pc_tailscale": pc,
        }

    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]

    # 1. Check if Tailscale Android app is installed
    pm = run_adb(["shell", "pm", "list", "packages", TAILSCALE_ANDROID_PKG], serial=dev_serial, timeout=8)
    if TAILSCALE_ANDROID_PKG not in pm.stdout:
        return {
            "ok": False,
            "code": "ERR_PHONE_TAILSCALE_MISSING",
            "title": "手机尚未安装 Tailscale App",
            "user_action": (
                "请在手机安装 Tailscale（官网下载 APK 或 Google Play），登录与电脑相同的账号并允许 VPN 权限；"
                "注意：Android 同时只能开 1 个 VPN，出门开梯子时会临时顶掉 Tailscale，关梯子后重新点开 Tailscale 即可。"
            ),
            "pc_tailscale": pc,
        }

    # 2. Apply battery & background keep-alive for Tailscale on phone
    run_adb(["shell", "dumpsys", "deviceidle", "whitelist", f"+{TAILSCALE_ANDROID_PKG}"], serial=dev_serial, timeout=8)
    run_adb(["shell", "appops", "set", TAILSCALE_ANDROID_PKG, "RUN_ANY_IN_BACKGROUND", "allow"], serial=dev_serial, timeout=8)

    # 3. Probe phone Tailscale IP
    info = probe_device_info(dev_serial)
    ts_ip = info.get("tailscale_ip", "")
    if not ts_ip:
        return {
            "ok": False,
            "code": "ERR_PHONE_TAILSCALE_OFFLINE",
            "title": "手机端 Tailscale 已安装，但当前未连上私网",
            "user_action": "请打开手机上的 Tailscale，登录与电脑相同的账号并打开开关（若国内打不开 Google 登录页，可选择邮箱/GitHub/Passkey 或电脑辅助登录），确认出现 100.x.x.x 地址后重试。",
            "pc_tailscale": pc,
        }

    # 4. Ensure tcpip 5555 is active and verify ADB over Tailscale IP
    run_adb(["tcpip", "5555"], serial=dev_serial, timeout=10)
    addr = f"{ts_ip}:5555"
    conn = run_adb(["connect", addr], timeout=10)
    connected = conn.returncode == 0 and ("connected" in conn.stdout.lower())

    upsert_device(info["alias"], {"tailscale_ip": ts_ip}, make_default=True)
    if connected:
        apply_answers({"phone.remote_tailscale": True})

    return {
        "ok": connected,
        "pc_tailscale_ip": pc["ip"],
        "phone_tailscale_ip": ts_ip,
        "remote_address": addr,
        "output": (conn.stdout + " " + conn.stderr).strip(),
        "tips": [
            "建议在 Tailscale 网页后台（Machines 页面）给手机和电脑都点「Disable key expiry」，避免 180 天后密钥过期断连。",
            "Android 同一时间只能开 1 个 VPN，开代理梯子时会顶掉 Tailscale，关代理后再把 Tailscale 开关打开即可。",
        ],
    }
