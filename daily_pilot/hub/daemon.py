"""Background daemon / LaunchAgent lifecycle for Daily Pilot AI Hub."""

from __future__ import annotations

import json
import os
import platform
import plistlib
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir, load_config, load_secrets
from daily_pilot.hub.server import HUB_DEFAULT_PORT, HUB_TOKEN_SECRET_KEY, get_or_create_hub_token

LAUNCH_AGENT_LABEL = "app.dailypilot.hub"


def _pid_file() -> Path:
    d = home_dir() / "run"
    d.mkdir(parents=True, exist_ok=True)
    return d / "hub.pid"


def _log_file() -> Path:
    d = home_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d / "hub.log"


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def hub_port() -> int:
    cfg = load_config().get("pc_remote") or {}
    return int(cfg.get("hub_port") or HUB_DEFAULT_PORT)


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except OSError:
        return False


def _local_ping(port: int) -> dict[str, Any] | None:
    tok = str(load_secrets().get(HUB_TOKEN_SECRET_KEY, "")).strip()
    if not tok:
        return None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/hub/ping",
        headers={"X-DailyPilot-Token": tok},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:  # the first one after a while asks every app
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_pid() -> int:
    pf = _pid_file()
    if not pf.is_file():
        return 0
    try:
        return int(pf.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def hub_status() -> dict[str, Any]:
    port = hub_port()
    listening = _port_open(port)
    ping = _local_ping(port) if listening else None
    pid = _read_pid()
    tok_set = bool(str(load_secrets().get(HUB_TOKEN_SECRET_KEY, "")).strip())
    la_installed = platform.system() == "Darwin" and _plist_path().is_file()
    return {
        "ok": True,
        "running": bool(ping and ping.get("ok")) or listening,
        "port": port,
        "listening": listening,
        "token_configured": tok_set,
        "launch_agent": la_installed,
        "pid": pid if _pid_alive(pid) else 0,
        "tools": (ping or {}).get("tools", []),
        "peek_available": (ping or {}).get("peek_available", False),
        "version": (ping or {}).get("version", ""),
        "log_file": str(_log_file()),
    }


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _resolve_python() -> str:
    return sys.executable or "python3"


def install_service(port: int | None = None) -> dict[str, Any]:
    """Install a macOS LaunchAgent so AI Hub stays running across terminal restarts."""
    if platform.system() != "Darwin":
        return {"ok": False, "error": "LaunchAgent 仅支持 macOS"}
    get_or_create_hub_token()
    p = int(port or hub_port())
    plist_file = _plist_path()
    plist_file.parent.mkdir(parents=True, exist_ok=True)
    log_path_obj = _log_file()
    try:
        if log_path_obj.is_file() and log_path_obj.stat().st_size > 20 * 1024 * 1024:
            log_path_obj.write_bytes(b"")
    except OSError:
        pass
    log_path = str(log_path_obj)
    repo = str(_repo_root())
    env = {
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "PYTHONPATH": repo,
        "LANG": "en_US.UTF-8",
        "PYTHONUNBUFFERED": "1",
    }
    plist_data = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [_resolve_python(), "-m", "daily_pilot.cli", "pc", "hub", "serve", "--port", str(p)],
        "WorkingDirectory": repo,
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": log_path,
        "StandardErrorPath": log_path,
        "ProcessType": "Interactive",
    }
    with plist_file.open("wb") as f:
        plistlib.dump(plist_data, f)

    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist_file)], capture_output=True, timeout=8)
    boot = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_file)], capture_output=True, text=True, timeout=10)
    if boot.returncode != 0:
        return {"ok": False, "error": f"launchctl bootstrap 失败：{(boot.stderr or boot.stdout).strip()}", "plist": str(plist_file)}
    # RunAtLoad=True already spawns the agent on bootstrap; no extra kickstart -k needed.
    return _wait_started(p, method="launch_agent", extra={"plist": str(plist_file)})


def _wait_started(port: int, method: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    deadline = time.time() + 20.0
    while time.time() < deadline:
        if _port_open(port) and _local_ping(port):
            out = {"ok": True, "running": True, "port": port, "method": method}
            if extra:
                out.update(extra)
            return out
        time.sleep(0.3)
    out = {"ok": False, "running": _port_open(port), "port": port, "method": method, "error": "Hub 启动超时，请查看日志"}
    if extra:
        out.update(extra)
    return out


def start_hub(port: int | None = None, use_service: bool = True) -> dict[str, Any]:
    get_or_create_hub_token()
    p = int(port or hub_port())
    if _port_open(p) and _local_ping(p):
        return {"ok": True, "running": True, "already_running": True, "port": p}

    if platform.system() == "Darwin" and use_service:
        res = install_service(port=p)
        if res.get("ok"):
            return res

    log_path = _log_file()
    repo = str(_repo_root())
    env = dict(os.environ)
    env["PYTHONPATH"] = repo + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONUNBUFFERED"] = "1"
    with log_path.open("ab") as lf:
        proc = subprocess.Popen(
            [_resolve_python(), "-m", "daily_pilot.cli", "pc", "hub", "serve", "--port", str(p)],
            cwd=repo,
            env=env,
            stdout=lf,
            stderr=lf,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    _pid_file().write_text(str(proc.pid), encoding="utf-8")
    return _wait_started(p, method="background_process", extra={"pid": proc.pid})


def stop_hub() -> dict[str, Any]:
    port = hub_port()
    if platform.system() == "Darwin" and _plist_path().is_file():
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(_plist_path())], capture_output=True, timeout=8)
    pid = _read_pid()
    if _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(15):
                if not _pid_alive(pid):
                    break
                time.sleep(0.15)
            if _pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        _pid_file().unlink(missing_ok=True)
    except OSError:
        pass
    time.sleep(0.2)
    return {"ok": not _port_open(port), "running": _port_open(port), "port": port}
