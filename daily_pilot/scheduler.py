"""Single-tick cross-platform background collector scheduler (Windows schtasks / macOS launchd)."""

from __future__ import annotations

import contextlib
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
MAC_ADB_LABEL = "app.dailypilot.adb"


def _macos_env_path(adb_path: str | None = None) -> str:
    entries: list[str] = []
    if adb_path:
        entries.append(str(Path(adb_path).parent))
    entries.extend([
        str(Path.home() / ".local" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ])
    seen: set[str] = set()
    ordered: list[str] = []
    for item in entries:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ":".join(ordered)


def _install_macos_adb_agent(plist_dir: Path, log_dir: Path, adb_path: str | None, uid: int) -> Path | None:
    if not adb_path:
        return None
    adb_plist = plist_dir / f"{MAC_ADB_LABEL}.plist"
    adb_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{MAC_ADB_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{adb_path}</string>
    <string>start-server</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>{log_dir / "adb.out.log"}</string>
  <key>StandardErrorPath</key>
  <string>{log_dir / "adb.err.log"}</string>
</dict>
</plist>
"""
    adb_plist.write_text(adb_xml, encoding="utf-8")
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{MAC_ADB_LABEL}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(adb_plist)], capture_output=True, text=True, errors="replace")
    return adb_plist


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
    if proc.returncode == 0:
        # Unless told otherwise, Windows neither starts a task on battery power nor lets it go on, and does not make up
        # for what it slept through: a laptop would hardly collect anything.
        ps = (f"$t = Get-ScheduledTask -TaskName '{WIN_TASK_NAME}'; $t.Settings.DisallowStartIfOnBatteries = $false; "
              "$t.Settings.StopIfGoingOnBatteries = $false; $t.Settings.StartWhenAvailable = $true; "
              "Set-ScheduledTask -InputObject $t -ErrorAction Stop | Out-Null")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=40)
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
    from daily_pilot.phone.adb import find_adb

    adb_path = find_adb()
    env_path = _macos_env_path(adb_path)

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
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>{env_path}</string>
  </dict>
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
    adb_plist = _install_macos_adb_agent(plist_dir, log_dir, adb_path, uid)
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{MAC_LABEL}"], capture_output=True)
    proc = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True, errors="replace")
    return {
        "ok": proc.returncode == 0,
        "platform": "Darwin",
        "label": MAC_LABEL,
        "plist": str(plist_path),
        "adb_plist": str(adb_plist) if adb_plist else None,
        "interval_minutes": minutes,
        "stderr": proc.stderr.strip(),
    }


def uninstall_scheduler() -> dict[str, Any]:
    system = platform.system()
    if system == "Windows":
        proc = subprocess.run(["schtasks", "/Delete", "/F", "/TN", WIN_TASK_NAME], capture_output=True, text=True, errors="replace")
        return {"ok": proc.returncode == 0, "platform": "Windows", "stderr": proc.stderr.strip()}
    if system == "Darwin":
        plist_dir = Path.home() / "Library" / "LaunchAgents"
        plist_path = plist_dir / f"{MAC_LABEL}.plist"
        adb_plist = plist_dir / f"{MAC_ADB_LABEL}.plist"
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{MAC_LABEL}"], capture_output=True)
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{MAC_ADB_LABEL}"], capture_output=True)
        if plist_path.exists():
            plist_path.unlink()
        if adb_plist.exists():
            adb_plist.unlink()
        return {"ok": True, "platform": "Darwin", "removed": str(plist_path)}
    return {"ok": True, "platform": system}


def scheduler_status() -> dict[str, Any]:
    system = platform.system()
    if system == "Windows":
        proc = subprocess.run(["schtasks", "/Query", "/TN", WIN_TASK_NAME], capture_output=True, text=True, errors="replace")
        return {"installed": proc.returncode == 0, "platform": "Windows", "task_name": WIN_TASK_NAME}
    if system == "Darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"
        # The file alone says little: the system may have refused to load it.
        loaded = plist_path.exists() and subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{MAC_LABEL}"], capture_output=True).returncode == 0
        return {"installed": loaded, "platform": "Darwin", "plist": str(plist_path),
                **({"error": "登记文件在，但系统没有载入它：重新运行 `daily-pilot collect --install-schedule`"} if plist_path.exists() and not loaded else {})}
    return {"installed": False, "platform": system}
