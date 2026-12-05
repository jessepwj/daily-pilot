"""Single-tick cross-platform background collector scheduler (Windows schtasks / macOS launchd)."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT
from daily_pilot.config import home_dir, load_config

WIN_TASK_NAME = "DailyPilotCollectTick"
MAC_LABEL = "app.dailypilot.collect"


def _python_gui_executable() -> str:
    exe = Path(sys.executable).resolve()
    if platform.system() == "Windows":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.exists():
            return str(pythonw)
    return str(exe)


def install_scheduler(interval_minutes: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    minutes = int(interval_minutes or cfg.get("record", {}).get("tick_interval_minutes", 30))
    minutes = max(5, min(minutes, 720))
    system = platform.system()

    if system == "Windows":
        return _install_windows(minutes)
    if system == "Darwin":
        return _install_macos(minutes)
    return {
        "ok": False,
        "platform": system,
        "error": f"暂未内置 {system} 计划任务安装器，可手动添加 cron: */{minutes} * * * * {sys.executable} -m daily_pilot collect --tick",
    }


def _install_windows(minutes: int) -> dict[str, Any]:
    py = _python_gui_executable()
    # Use schtasks with pythonw.exe so no black console window pops up
    tr = f'"{py}" -m daily_pilot collect --tick'
    cmd = [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        "MINUTE",
        "/MO",
        str(minutes),
        "/TN",
        WIN_TASK_NAME,
        "/TR",
        tr,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=20)
    return {
        "ok": proc.returncode == 0,
        "platform": "Windows",
        "task_name": WIN_TASK_NAME,
        "interval_minutes": minutes,
        "command": tr,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _install_macos(minutes: int) -> dict[str, Any]:
    # Not `.resolve()`: the venv's own python keeps optional extras (local speech-to-text, voiceprint) importable.
    py = str(Path(sys.executable).absolute())
    log_dir = home_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    plist_dir = Path.home() / "Library" / "LaunchAgents"
    plist_dir.mkdir(parents=True, exist_ok=True)
    plist_path = plist_dir / f"{MAC_LABEL}.plist"
    interval_sec = minutes * 60

    plist_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{MAC_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{py}</string>
    <string>-m</string>
    <string>daily_pilot</string>
    <string>collect</string>
    <string>--tick</string>
  </array>
  <key>WorkingDirectory</key>
  <string>{REPO_ROOT}</string>
  <key>StartInterval</key>
  <integer>{interval_sec}</integer>
  <key>StandardOutPath</key>
  <string>{log_dir / "collect.out.log"}</string>
  <key>StandardErrorPath</key>
  <string>{log_dir / "collect.err.log"}</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
"""
    plist_path.write_text(plist_xml, encoding="utf-8")
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{MAC_LABEL}"], capture_output=True)
    proc = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True, errors="replace")
    return {
        "ok": proc.returncode == 0,
        "platform": "Darwin",
        "label": MAC_LABEL,
        "plist": str(plist_path),
        "interval_minutes": minutes,
        "stderr": proc.stderr.strip(),
    }


def uninstall_scheduler() -> dict[str, Any]:
    system = platform.system()
    if system == "Windows":
        proc = subprocess.run(["schtasks", "/Delete", "/F", "/TN", WIN_TASK_NAME], capture_output=True, text=True, errors="replace")
        return {"ok": proc.returncode == 0, "platform": "Windows", "stderr": proc.stderr.strip()}
    if system == "Darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{MAC_LABEL}"], capture_output=True)
        if plist_path.exists():
            plist_path.unlink()
        return {"ok": True, "platform": "Darwin", "removed": str(plist_path)}
    return {"ok": True, "platform": system}


def scheduler_status() -> dict[str, Any]:
    system = platform.system()
    if system == "Windows":
        proc = subprocess.run(["schtasks", "/Query", "/TN", WIN_TASK_NAME], capture_output=True, text=True, errors="replace")
        return {"installed": proc.returncode == 0, "platform": "Windows", "task_name": WIN_TASK_NAME}
    if system == "Darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"
        return {"installed": plist_path.exists(), "platform": "Darwin", "plist": str(plist_path)}
    return {"installed": False, "platform": system}
