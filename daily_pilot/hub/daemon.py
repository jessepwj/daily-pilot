"""Keeping the AI Hub running: a LaunchAgent on macOS, an entry in the user's own startup list on Windows (no
administrator needed; it has to run on the desktop of whoever is logged in, that is where the AI apps are)."""

from __future__ import annotations

import contextlib
import json
import os
import platform
import plistlib
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import winproc
from daily_pilot.config import home_dir, load_config, load_secrets
from daily_pilot.hub.server import HUB_DEFAULT_PORT, HUB_TOKEN_SECRET_KEY, get_or_create_hub_token, rotate_hub_token
from daily_pilot.net import open_local
from daily_pilot.version_check import is_newer

LAUNCH_AGENT_LABEL = "app.dailypilot.hub"
_WINDOWS = platform.system() == "Windows"
_RUN_KEY, _RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "DailyPilotHub"
_FIREWALL_RULE = "Daily Pilot Hub"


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


def hub_running(port: int) -> bool:
    return _port_open(port) and bool(_local_ping(port))


def _local_ping(port: int) -> dict[str, Any] | None:
    return _ask(port, "/hub/ping")


def _ask(port: int, path: str, body: bytes | None = None, timeout: float = 8.0) -> dict[str, Any] | None:
    tok = str(load_secrets().get(HUB_TOKEN_SECRET_KEY, "")).strip()
    if not tok:
        return None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        headers={"X-DailyPilot-Token": tok, "Content-Type": "application/json"},
        data=body,
        method="GET" if body is None else "POST",
    )
    try:
        with open_local(req, timeout) as resp:  # the first one after a while asks every app
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if _WINDOWS:
        return "python" in winproc.program_of(pid).lower()
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _is_ours(pid: int) -> bool:
    """The number may be from before the computer was restarted, and belong to anything now."""
    if not _pid_alive(pid):
        return False
    ask = (["powershell", "-NoProfile", "-Command", f'(Get-CimInstance Win32_Process -Filter "ProcessId={pid}").CommandLine'] if _WINDOWS
           else ["ps", "-o", "command=", "-p", str(pid)])
    try:
        said = subprocess.run(ask, capture_output=True, text=True, errors="replace", timeout=15, creationflags=winproc.NO_WINDOW if _WINDOWS else 0).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "daily_pilot" in said or "hub.pyw" in said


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
        "autostart": _autostart(),
        **({"firewall_open": firewall_open()} if _WINDOWS else {}),
        "running": bool(ping and ping.get("ok")) or listening,
        "port": port,
        "listening": listening,
        "token_configured": tok_set,
        "launch_agent": la_installed and _loaded(),
        "pid": pid if _pid_alive(pid) else 0,
        "tools": (ping or {}).get("tools", []),
        "peek_available": (ping or {}).get("peek_available", False),
        "version": (ping or {}).get("version", ""),
        "log_file": str(_log_file()),
    }


def _autostart() -> bool:
    """Will it start by itself at the next login?"""
    return bool(_run_entry()) if _WINDOWS else platform.system() == "Darwin" and _plist_path().is_file()


def _loaded() -> bool:
    """Does launchd have it right now? The file alone says little: loading it may have failed."""
    p = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{LAUNCH_AGENT_LABEL}"], capture_output=True, timeout=8)
    return p.returncode == 0


def permissions(ask: bool = False) -> dict[str, Any]:
    """What the running Hub may do on this Mac, and with ask=True: macOS asks the user for what is missing."""
    got = _ask(hub_port(), "/hub/permissions", json.dumps({"ask": ask}).encode(), timeout=60.0)  # the very first time it builds its helper
    if got is None:
        return {"ok": False, "error": "AI Hub 没在运行，先 `daily-pilot pc hub start`"}
    missing = [name for key, name in (("accessibility", "辅助功能"), ("screen_recording", "屏幕录制")) if not got.get(key)]
    if not missing:
        return got
    where = "、".join(f"「{m}」" for m in missing)
    say = (f"请用户在电脑弹出的窗口里点「打开系统设置」，把 Python 那一行的开关打开（{where}）；没弹窗就自己打开「系统设置 → 隐私与安全性 → {missing[0]}」。"
           "开完 `daily-pilot pc hub stop` 再 `pc hub start`" if ask else f"缺 {where} 权限：用户在电脑前时运行 `daily-pilot pc hub permissions --ask`")
    return {**got, "ok": False, "missing": missing, "next": say}


def rotate_token() -> dict[str, Any]:
    """A new password for the phone. A running Hub takes it over at once."""
    port = hub_port()
    if not _port_open(port):
        rotate_hub_token()
    elif not (_ask(port, "/hub/rotate_token", b"{}") or {}).get("ok"):
        return {"ok": False, "error": "运行中的 AI Hub 没有换成，旧令牌还有效。先 `daily-pilot pc hub stop`，换完再 start"}
    return {"ok": True, "rotated": True, "next": "旧令牌已经失效，手机要重新配对：`daily-pilot pc pair`，或者 `daily-pilot pc link` 让用户扫一下"}


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _entry() -> dict[str, Any]:
    """What starts at login now: whose settings it uses ("home") and which Python. Empty when there is nothing."""
    with contextlib.suppress(OSError, ValueError, KeyError, IndexError, plistlib.InvalidFileException):
        if not _WINDOWS:
            had = plistlib.loads(_plist_path().read_bytes())
            return {"home": Path(had["StandardErrorPath"]).parent.parent, "python": str(had["ProgramArguments"][0])}
        if m := re.search(r'(?:"([^"]+)"|(\S+))\s*$', _run_entry()):
            return {"home": Path(m[1] or m[2]).parent.parent, "python": ""}
    return {}


def _their_home() -> str:
    """The settings of another copy of this program, when that is the one that starts at login. Taking its place would end
    the Hub the phone is connected to, only because somebody tried something with DAILY_PILOT_HOME set."""
    home = _entry().get("home")
    return str(home) if home is not None and (home / "secrets.env").is_file() and home.resolve() != home_dir().resolve() else ""


def _resolve_python() -> str:
    """macOS gives its permissions to one Python, by its path. The one the Hub has run with so far keeps its job as long as
    it is there, whichever is asked to start it now."""
    had = _entry().get("python") if platform.system() == "Darwin" else ""
    if had and had != sys.executable:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            if subprocess.run([had, "-c", "import sys; sys.exit(sys.version_info < (3, 10))"], capture_output=True, timeout=10).returncode == 0:
                return str(had)
    return sys.executable or "python3"


def install_service(port: int | None = None) -> dict[str, Any]:
    """Start the Hub, now and at every login, and again whenever it ends."""
    if other := _their_home():
        return {"ok": False, "code": "other_home", "error": f"这台电脑登录时已经会启动一份 AI Hub，用的是 {other} 里的设置，没有动它。真要换成 {home_dir()} 这一份，先运行 `daily-pilot pc hub uninstall-service`"}
    get_or_create_hub_token()
    p = int(port or hub_port())
    if _WINDOWS:
        return _install_on_windows(p)
    if platform.system() != "Darwin":
        return {"ok": False, "error": "这个系统上没有做开机自启，用 `daily-pilot pc hub start`"}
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
        **({"DAILY_PILOT_HOME": str(home_dir())} if os.environ.get("DAILY_PILOT_HOME") else {}),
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
    out = _wait_started(p, method="launch_agent", extra={"plist": str(plist_file)})
    if out["ok"] and (told := permissions().get("next")):
        out["next"] = told
    return out


# ---- Windows

def _run_entry(command: str | None = None) -> str:
    """The Hub's line in the user's startup list; sets it when given one ("" removes it)."""
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        if command:
            winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, command)
        elif command == "":
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, _RUN_NAME)
        try:
            return str(winreg.QueryValueEx(key, _RUN_NAME)[0])
        except FileNotFoundError:
            return ""


def _install_on_windows(port: int) -> dict[str, Any]:
    keeper = home_dir() / "run" / "hub.pyw"
    keeper.parent.mkdir(parents=True, exist_ok=True)
    keeper.write_text(
        "# Daily Pilot wrote this. It runs at login and keeps the AI Hub going; `daily-pilot pc hub uninstall-service` ends that.\n"
        + (f"import os\nos.environ['DAILY_PILOT_HOME'] = {str(home_dir())!r}\n" if os.environ.get("DAILY_PILOT_HOME") else "")
        + f"import sys\nsys.path.insert(0, {str(_repo_root())!r})\n"
        f"from daily_pilot.hub.daemon import keep_running\nkeep_running({port})\n", encoding="utf-8")
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    cmd = [str(quiet if quiet.is_file() else exe), str(keeper)]
    _run_entry(subprocess.list2cmdline(cmd))
    if not (_port_open(port) and _local_ping(port)):
        subprocess.Popen(cmd, cwd=str(home_dir()), close_fds=True, creationflags=winproc.DETACHED | winproc.NEW_GROUP,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out = _wait_started(port, method="startup", extra={"autostart": True, "firewall_open": firewall_open()})
    if out["ok"] and not out["firewall_open"]:
        out["next"] = "Windows 防火墙还没放行，手机多半连不上：运行 `daily-pilot pc hub open-firewall`，弹出的窗口点「是」"
    return out


def _only_keeper() -> Any:
    """Held for as long as this process lives; None while another one keeps the Hub going. Two would start it against each
    other, and "stop" would end only one of them."""
    f = _pid_file().with_name("hub.keeper").open("a+b")
    try:
        try:
            import msvcrt
        except ImportError:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def keep_running(port: int) -> None:
    """What launchd does on a Mac: start the Hub, and start it again when it ends."""
    if _port_open(port):
        return
    held = _only_keeper()
    if held is None:
        return
    _pid_file().write_text(str(os.getpid()), encoding="utf-8")
    exe = Path(sys.executable)
    exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file() else exe
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "DAILY_PILOT_HUB_KEPT": "1",
           "PYTHONPATH": os.pathsep.join(x for x in (str(_repo_root()), os.environ.get("PYTHONPATH", "")) if x)}
    wait = 2.0
    while True:
        began = time.monotonic()
        with contextlib.suppress(OSError):
            if _log_file().stat().st_size > 20 * 1024 * 1024:
                _log_file().write_bytes(b"")
        with _log_file().open("ab") as lf:
            subprocess.run([str(exe), "-m", "daily_pilot", "pc", "hub", "serve", "--port", str(port)], cwd=str(_repo_root()), env=env,
                           stdin=subprocess.DEVNULL, stdout=lf, stderr=lf, creationflags=winproc.NO_WINDOW)
        wait = 2.0 if time.monotonic() - began > 60 else min(60.0, wait * 2)
        time.sleep(wait)


def firewall_open(port: int | None = None) -> bool:
    """Whether our own rule is there. (Without one Windows asks at the first start, and a "no" is remembered.)"""
    try:
        p = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={_FIREWALL_RULE}"], capture_output=True, timeout=8, creationflags=winproc.NO_WINDOW)
        return p.returncode == 0 and str(port or hub_port()).encode() in p.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def open_firewall() -> dict[str, Any]:
    """Let the phone in: from the same network and from Tailscale, to this one port. Windows asks the user first."""
    if not _WINDOWS:
        return {"ok": True, "skipped": "只有 Windows 需要"}
    port = hub_port()
    exe = Path(sys.executable)
    rules = [f'netsh advfirewall firewall delete rule name="{_FIREWALL_RULE}"']
    # A "cancel" in the dialog Windows shows by itself leaves a rule that blocks this Python for good.
    rules += [f'netsh advfirewall firewall delete rule name=all dir=in program="{exe.with_name(n)}"' for n in ("python.exe", "pythonw.exe")]
    rules += [f'netsh advfirewall firewall add rule name="{_FIREWALL_RULE}" dir=in action=allow protocol=TCP localport={port} remoteip=localsubnet,100.64.0.0/10 profile=any']
    script = " & ".join(rules)
    ps = f"Start-Process cmd -Verb RunAs -WindowStyle Hidden -Wait -ArgumentList '/c {script}'"
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=180, creationflags=winproc.NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)[:200]}
    ok = firewall_open(port)
    return {"ok": ok, "port": port, **({} if ok else {"error": "没放行：弹出的窗口要点「是」（需要管理员密码的电脑，请管理员来点）"})}


# ---- starting and stopping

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
    if hub_running(p):
        return {"ok": True, "running": True, "already_running": True, "port": p}

    why = ""
    if platform.system() in ("Darwin", "Windows") and use_service:
        res = install_service(port=p)
        if res.get("ok"):
            return res
        why = str(res.get("error") or "")
        if _port_open(p) or (_WINDOWS and _is_ours(_read_pid())):  # it is there, only slow: a second one would find the port taken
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
            close_fds=True,
            **({"creationflags": winproc.NO_WINDOW | winproc.NEW_GROUP} if _WINDOWS else {"start_new_session": True}),
        )
    _pid_file().write_text(str(proc.pid), encoding="utf-8")
    return _wait_started(p, method="background_process", extra={"pid": proc.pid, **({"autostart": False, "warning": f"只是这次跑起来了，重新登录电脑后不会自己启动：{why}"} if why else {})})


def stop_hub(for_good: bool = False) -> dict[str, Any]:
    """for_good: nor will it start at the next login."""
    port, theirs = hub_port(), _their_home()
    if platform.system() == "Darwin" and _plist_path().is_file() and (for_good or not theirs):
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(_plist_path())], capture_output=True, timeout=8)
    pid = _read_pid()
    ours = _is_ours(pid)
    if ours and _WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10, creationflags=winproc.NO_WINDOW)
    elif ours:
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
    if for_good and _WINDOWS:
        _run_entry("")
        (home_dir() / "run" / "hub.pyw").unlink(missing_ok=True)
    elif for_good and platform.system() == "Darwin":
        _plist_path().unlink(missing_ok=True)
    time.sleep(0.2)
    on = _autostart()
    return {"ok": not _port_open(port), "running": _port_open(port), "port": port, "autostart": on,
            **({"note": f"登录时启动的那份用的是 {theirs} 里的设置，没有动它" if theirs else "下次登录电脑它还会自己启动；不想要就运行 `daily-pilot pc hub uninstall-service`"} if on else {})}


def replace_old_hub() -> bool:
    """Up to 1.12 the Hub went on as the old program after an update, until the next login, with files next to it that no
    longer fit. Later ones end by themselves (HubService._updated)."""
    port = hub_port()
    ping = _local_ping(port) if _port_open(port) else None
    if not ping or not is_newer("1.13.0", str(ping.get("version") or "1.13.0")):
        return False
    if platform.system() == "Darwin" and not _their_home() and _loaded():
        subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LAUNCH_AGENT_LABEL}"], capture_output=True, timeout=30)
    else:
        stop_hub()
        start_hub(use_service=False)
    return True
