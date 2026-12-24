"""Phone mirroring: while an AI works on the phone, its screen is shown in a window on the computer.

The engine is scrcpy (a read-only window by default). Design rules:

* Showing the phone is MANDATORY wherever the hardware allows it, for anything that looks at or moves the phone's
  screen (`require`): when the window could be shown (ADB connection, a desktop, scrcpy present or installable) but
  cannot be put up, the operation is refused (`MirrorRequired`) instead of running unseen, so that whoever owns the
  phone can always see what an AI did. Where the machine or the phone cannot show it at all (wireless bridge only,
  no desktop, no scrcpy package for this system) the operation goes on and the result says it was not mirrored.
  Nothing an AI can run switches this off: there is no environment switch and no command; only the person, by
  editing `phone.mirror.enabled` in the config file by hand. `ensure_mirror` / `note` are the soft forms (setup,
  `mirror on`): they never raise and never wait.
* One window per phone. A small state file (`<home>/mirror/<serial>.json`) records the scrcpy process; a scrcpy that
  somebody else started for the same phone is recognised and left alone.
* As long as an AI operates the phone the window is up: where there is none, the next operation opens it. The person
  closes it whenever they like, and it closes by itself a minute after the last operation (`close_after`; never while
  the person may work in it, `allow_control`: what they do there is seen by nobody here). A phone that
  is mirrored draws every frame twice, at the full rate of its screen whatever `max_fps` says (that one only thins out
  what is sent), and its own animations stutter: measured on a 120 Hz phone, half of the time the system spends on a
  frame went to a mirror that nobody needed any more. A window somebody else opened is left alone here, too.
* When scrcpy is missing the first forced operation fetches the pinned official release (checksum verified, the same
  one `daily-pilot phone mirror install` installs); if that fails the operation is refused with the reason.

Only the Python standard library is used at import time, so the engine can load this very file by its path.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
import hashlib
from pathlib import Path
from typing import Any

SCRCPY_VERSION = "5.0.1"
RELEASE_URL = "https://github.com/Genymobile/scrcpy/releases/download/v{version}/{name}"
# Official SHA-256 of each package, copied from the SHA256SUMS.txt of the v5.0.1 release page.
SCRCPY_ASSETS: dict[str, tuple[str, str]] = {
    "macos-aarch64": ("scrcpy-macos-aarch64-v5.0.1.tar.gz", "33611e51977a8289e2e124b220f727895181ef2eb9060e0987a4dc2db9cf0d6b"),
    "macos-x86_64": ("scrcpy-macos-x86_64-v5.0.1.tar.gz", "31a5467a9e907f162b093267cbbab1276b15c6e709c2ea8159566a8d165beb50"),
    "linux-x86_64": ("scrcpy-linux-x86_64-v5.0.1.tar.gz", "9f969d30cc574816077edecda65719c1c70b0aee1df1ba5fa00779ac07b8fd6e"),
    "win64": ("scrcpy-win64-v5.0.1.zip", "b12a2c4ee8be317422451fc7dcf8ee20a71b5ea7ef9ad73ddd825a25316227a5"),
    "winarm64": ("scrcpy-winarm64-v5.0.1.zip", "16c3fc2068df64946f670e3504b4752073ebae47a416a45b46e79a5ab19c689b"),
    "win32": ("scrcpy-win32-v5.0.1.zip", "0cb65ebf1bce892fa4d1502d699af0c7a1a7f24d7febcb9ef72894e3f23fc2ad"),
}

DEFAULTS: dict[str, Any] = {
    "enabled": True,          # show the phone on the computer whenever an AI operates it
    "allow_control": False,   # False: the window only shows (clicks and keys in it do nothing on the phone)
    "always_on_top": True,    # a window that is not focused cannot raise itself above a maximized app: on top it stays visible without taking the keyboard
    "window_height": 800,     # pixels; 0 lets scrcpy choose
    "window_x": 30,           # window position; None leaves it to the system
    "window_y": 70,
    "max_size": 1280,         # longest side of the picture, pixels
    "max_fps": 30,
    "close_after": 60,        # seconds after the last operation; 0 leaves closing it to the person
    "scrcpy_path": "",        # empty: the copy installed by `phone mirror install`, then the one on PATH
}

TITLE = "Daily Pilot"                      # what our windows are called, and known by
READY_WAIT_SECONDS = 8.0                   # a forced operation waits this long for the window to come up
READY_MARKERS = ("Device:", "Renderer:", "Texture:")  # scrcpy 5.0.1 logs "[server] INFO: Device: ..." once it is connected to the phone; its window opens right after
FAIL_BACKOFF_SECONDS = 30                  # after a failed start, do not try again for this long
FAIL_WINDOW_SECONDS = 120                  # a process that died this soon after starting, with an ERROR in its log, failed to start
MEMO_SECONDS = 3.0                         # one command touches the phone several times: ask once per this many seconds
CLOSE_AFTER_LEAST = 15                     # shorter than this, the window would come and go between two steps
CLOSER_BEAT_SECONDS = 5.0                  # how often the process that closes an idle window looks, and shows that it is there

_LAST: dict[str, Any] = {}
_MEMO: dict[str, tuple[float, dict[str, Any]]] = {}
_CHILDREN: dict[int, subprocess.Popen[bytes]] = {}


# ----------------------------------------------------------------------------- paths, settings


def product_home() -> Path:
    """Where Daily Pilot keeps its files (same rule as `config.home_dir`, but never creates anything)."""
    override = os.environ.get("DAILY_PILOT_HOME")
    return Path(override).expanduser() if override else Path.home() / ".daily-pilot"


def _state_dir(home: Path | str | None) -> Path:
    return (Path(home).expanduser() if home else product_home()) / "mirror"


def _key(serial: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", serial)[:80] or "phone"


def _state_path(serial: str, home: Path | str | None) -> Path:
    return _state_dir(home) / f"{_key(serial)}.json"


def _busy(act: Any) -> Any:
    """Windows refuses to open or to replace a file while another process has it in its hands: that takes milliseconds."""
    for _ in range(10):
        try:
            return act()
        except PermissionError:
            time.sleep(0.03)
    return act()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(_busy(lambda: path.read_text(encoding="utf-8-sig")))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    _busy(lambda: os.replace(tmp, path))


def _int_or(value: Any, default: int | None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def settings(override: dict[str, Any] | None = None) -> dict[str, Any]:
    """`phone.mirror` from the Daily Pilot config (read without side effects), filled with defaults; `override` wins."""
    raw: dict[str, Any] = {}
    try:
        cfg = _read_json(product_home() / "config.json")
        phone = cfg.get("phone") if isinstance(cfg.get("phone"), dict) else {}
        raw = phone.get("mirror") if isinstance(phone.get("mirror"), dict) else {}
    except Exception:
        raw = {}
    merged = {**DEFAULTS, **raw, **(override or {})}
    for k in ("enabled", "allow_control", "always_on_top"):
        merged[k] = bool(merged[k]) if not isinstance(merged[k], str) else merged[k].strip().lower() not in ("false", "0", "off", "no", "")
    merged["window_height"] = _int_or(merged.get("window_height"), DEFAULTS["window_height"]) or 0
    merged["window_x"] = _int_or(merged.get("window_x"), None)
    merged["window_y"] = _int_or(merged.get("window_y"), None)
    merged["max_size"] = _int_or(merged.get("max_size"), DEFAULTS["max_size"]) or 0
    merged["max_fps"] = _int_or(merged.get("max_fps"), DEFAULTS["max_fps"]) or 0
    after = _int_or(merged.get("close_after"), DEFAULTS["close_after"])
    merged["close_after"] = max(CLOSE_AFTER_LEAST, after) if after and after > 0 else 0
    if merged["allow_control"]:
        merged["close_after"] = 0       # the person works in the window: what they do there is seen by nobody here
    merged["scrcpy_path"] = str(merged.get("scrcpy_path") or "")
    return merged


def _exe() -> str:
    return "scrcpy.exe" if platform.system() == "Windows" else "scrcpy"


def installed_dir() -> Path:
    return product_home() / "bin" / "scrcpy"


_WORKS: dict[tuple[str, float], bool] = {}


def _scrcpy_works(path: str) -> bool:
    """The file at `path` answers `--version` like scrcpy (a stand-in script or a broken copy does not). Asked once per
    file per process."""
    try:
        key = (path, Path(path).stat().st_mtime)
    except OSError:
        return False
    if key not in _WORKS:
        try:
            out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=8)
            _WORKS[key] = "scrcpy" in (out.stdout + out.stderr).lower()
        except Exception:
            _WORKS[key] = False
    return _WORKS[key]


def find_scrcpy(s: dict[str, Any] | None = None) -> str | None:
    """Configured path -> the copy `phone mirror install` put in bin/ -> PATH."""
    s = s or settings()
    configured = s.get("scrcpy_path")
    if configured:
        p = Path(str(configured)).expanduser()
        if p.is_file():
            return str(p)
    own = installed_dir() / _exe()
    if own.is_file():
        return str(own)
    return shutil.which("scrcpy")


# ----------------------------------------------------------------------------- processes


def _reap() -> None:
    for p in list(_CHILDREN.values()):
        try:
            if p.poll() is not None:
                _CHILDREN.pop(p.pid, None)
        except Exception:
            pass


def _pid_is_scrcpy(pid: int) -> bool:
    """The process exists, is not a zombie, and is a scrcpy (a reused pid must not count)."""
    if not pid or pid <= 0:
        return False
    _reap()
    if pid in _CHILDREN:        # started from here and not ended: while it is still coming up, `ps` may not know its name yet
        return True
    if os.name == "nt":
        try:
            import ctypes

            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
                    return False
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.c_ulong(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return "scrcpy" in buf.value.lower()
                return True
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return False
    try:
        out = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "stat=", "-o", "command="], capture_output=True, text=True, timeout=3)   # -ww: never cut the command line (a long path would lose the word "scrcpy")
    except Exception:
        return True  # cannot ask: it is there, assume it is ours
    line = out.stdout.strip()
    if out.returncode != 0 or not line:
        return False
    stat, _, command = line.partition(" ")
    return not stat.startswith("Z") and "scrcpy" in command.lower()


def _serial_in_command(tokens: list[str], serial: str) -> bool:
    if any(t in ("--no-window", "--no-playback", "-N") for t in tokens):   # a scrcpy that shows nothing is not a window up
        return False
    for i, t in enumerate(tokens):
        if t in ("--serial", "-s") and i + 1 < len(tokens) and tokens[i + 1] == serial:
            return True
        if t == f"--serial={serial}":
            return True
    return False


def _is_ours(tokens: list[str]) -> bool:
    """A window with our title: opened by an older version, or by one that keeps its files elsewhere."""
    i = tokens.index("--window-title") if "--window-title" in tokens else len(tokens)
    return tokens[i + 1:i + 3] == TITLE.split()


def _find_existing_windows(serial: str, exclude: int) -> tuple[int, list[str]]:
    """Windows has no `ps`: ask WMI for the scrcpy.exe processes and their command lines (about half a second, and only
    asked when no window of ours is known to be up)."""
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = "Get-CimInstance Win32_Process -Filter \"Name='scrcpy.exe'\" | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
    try:
        out = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                             timeout=8, creationflags=0x08000000).stdout.strip()   # no console window
        rows = json.loads(out) if out else []
    except Exception:
        return 0, []
    for row in [rows] if isinstance(rows, dict) else rows:
        try:
            pid = int(row.get("ProcessId") or 0)
            tokens = [t.strip('"') for t in str(row.get("CommandLine") or "").split()]
        except Exception:
            continue
        if not pid or pid in (os.getpid(), exclude) or "--version" in tokens:
            continue
        if _serial_in_command(tokens, serial):
            return pid, tokens
    return 0, []


def _find_existing(serial: str, exclude: int = 0) -> tuple[int, list[str]]:
    """(pid of a scrcpy window for this phone, its command line), else (0, []).
    `exclude` is a window this module has just closed: while it is still on its way out it must not be taken for one."""
    if os.name == "nt":
        return _find_existing_windows(serial, exclude)
    try:
        out = subprocess.run(["ps", "-wwaxo", "pid=,stat=,command="], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        return 0, []
    me = os.getpid()
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit() or parts[1].startswith("Z"):
            continue
        pid, tokens = int(parts[0]), parts[2].split()
        if pid in (me, exclude) or "--version" in tokens or not any(Path(t).name.startswith("scrcpy") for t in tokens[:2]):
            continue
        if _serial_in_command(tokens, serial):
            return pid, tokens
    return 0, []


def _terminate(pid: int, wait: float = 1.5) -> bool:
    """Close a scrcpy this module started, leaving nothing behind on the phone.

    scrcpy keeps an `adb shell` child that holds its server on the phone, and a scrcpy whose window shows a still
    picture does not notice a signal sent to it alone (it sleeps until the next frame). So the signal goes to its
    whole process group: the child ends, the phone side stops with it, and scrcpy then leaves by itself. Killing
    scrcpy alone would orphan that child and leave the server running on the phone."""
    if not _pid_is_scrcpy(pid):
        return True
    group = False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T"], capture_output=True, timeout=8)
        else:
            group = os.getpgid(pid) == pid  # `_spawn` makes scrcpy the leader of its own group; never signal anyone else's
            (os.killpg if group else os.kill)(pid, signal.SIGTERM)
    except Exception:
        pass
    end = time.time() + wait
    while time.time() < end:
        if not _pid_is_scrcpy(pid):
            return True
        time.sleep(0.05)
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=8)
        else:
            (os.killpg if group else os.kill)(pid, signal.SIGKILL)
    except Exception:
        pass
    end = time.time() + 1.0
    while time.time() < end:
        if not _pid_is_scrcpy(pid):
            return True
        time.sleep(0.05)
    return not _pid_is_scrcpy(pid)


# ----------------------------------------------------------------------------- command line


def build_command(scrcpy: str, serial: str, title: str, s: dict[str, Any]) -> list[str]:
    cmd = [scrcpy, "--serial", serial, "--window-title", title]
    if not s.get("allow_control"):
        cmd.append("--no-control")
    cmd += ["--no-audio", "--no-power-on", "--no-clipboard-autosync"]
    if s.get("max_size"):
        cmd += ["--max-size", str(s["max_size"])]
    if s.get("max_fps"):
        cmd += ["--max-fps", str(s["max_fps"])]
    if s.get("window_height"):
        cmd += ["--window-height", str(s["window_height"])]
    if s.get("window_x") is not None:
        cmd += ["--window-x", str(s["window_x"])]
    if s.get("window_y") is not None:
        cmd += ["--window-y", str(s["window_y"])]
    if s.get("always_on_top"):
        cmd.append("--always-on-top")
    return cmd


def _phone_name(serial: str, adb: str | None) -> str:
    """A short human name for the window title (never the address)."""
    try:
        devices = _read_json(product_home() / "devices.json").get("devices", {})
        for entry in devices.values() if isinstance(devices, dict) else []:
            if not isinstance(entry, dict):
                continue
            mine = {str(entry.get(k) or "") for k in ("serial", "usb_serial")}
            mine |= {f"{entry[k]}:5555" for k in ("lan_ip", "tailscale_ip") if entry.get(k)}
            if serial in mine:
                return str(entry.get("market_name") or entry.get("model") or "").strip() or "Android"
    except Exception:
        pass
    if adb:
        try:
            out = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, timeout=1.5).stdout   # the title is not worth waiting for
            for line in out.splitlines():
                if line.startswith(serial + " ") or line.startswith(serial + "\t"):
                    m = re.search(r"model:(\S+)", line)
                    if m:
                        return m.group(1).replace("_", " ")
        except Exception:
            pass
    return "Android"


def _spawn(cmd: list[str], env: dict[str, str], log: Path) -> subprocess.Popen[bytes]:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as fh:
        fh.write(("# " + time.strftime("%Y-%m-%d %H:%M:%S") + " start\n").encode())
        kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": fh, "stderr": subprocess.STDOUT, "env": env}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000 | 0x00000200  # no console window, own process group
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
    _CHILDREN[proc.pid] = proc
    return proc


def _log_errors(log: Path) -> str:
    try:
        lines = [ln.strip() for ln in log.read_text(encoding="utf-8", errors="replace").splitlines()]
    except Exception:
        return ""
    errs = [ln for ln in lines if ln.startswith("ERROR")]
    return " | ".join(errs[-2:])


def _lock(path: Path) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            os.close(os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > 20:
                    path.unlink()
                    continue
            except OSError:
                pass
            return False
        except OSError:
            return False
    return False


# ----------------------------------------------------------------------------- results


def _res(status: str, **kw: Any) -> dict[str, Any]:
    return {"status": status, **kw}


def _unavailable(code: str, reason: str, fix: str = "") -> dict[str, Any]:
    out = _res("unavailable", code=code, reason=reason, message=f"手机画面没能投到电脑上：{reason}。手机操作不受影响。")
    if fix:
        out["fix"] = fix
    return out


def last_result() -> dict[str, Any] | None:
    """What the latest `note` / `ensure_mirror` in this process reported (the commands put it in their JSON as `mirror`)."""
    return dict(_LAST) if _LAST else None


def reset() -> None:
    _LAST.clear()
    _MEMO.clear()


def _remember(key: str, res: dict[str, Any]) -> dict[str, Any]:
    if res.get("status") == "running" and _LAST.get("status") == "started" and _LAST.get("serial") == res.get("serial"):
        res = _LAST.copy()  # one command: keep reporting that it was this command that opened the window
    _LAST.clear()
    _LAST.update(res)
    _MEMO[key] = (time.time(), dict(res))
    return res


# ----------------------------------------------------------------------------- the main entry points


def ensure_mirror(
    serial: str | None,
    *,
    settings_override: dict[str, Any] | None = None,
    home: Path | str | None = None,
    adb: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Make sure the phone's screen is up on the computer. Never raises, never waits for the window."""
    try:
        return _ensure(serial, settings_override, home, adb, force)
    except Exception as exc:
        return _unavailable("ERR_MIRROR_INTERNAL", f"{type(exc).__name__}: {exc}")


def note(serial: str | None, **kw: Any) -> dict[str, Any]:
    """`ensure_mirror` for a phone operation, remembered for this process: one command that touches the phone several
    times asks once, and the command reports the result."""
    memo_key = serial or ""
    hit = _MEMO.get(memo_key)
    if hit and time.time() - hit[0] < MEMO_SECONDS and not kw.get("force"):
        _LAST.clear()
        _LAST.update(hit[1])
        return dict(hit[1])
    return _remember(memo_key, ensure_mirror(serial, **kw))


class MirrorRequired(Exception):
    """The phone's picture could not be put on the computer, so the operation must not run (see `require`).
    `result` is the dict the command reports as `mirror` (status "blocked", `code`, `reason`, `fix`)."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        super().__init__(str(result.get("message") or result.get("reason") or "手机画面没能投到电脑上"))


def _unseen(code: str, reason: str, fix: str = "") -> dict[str, Any]:
    """This phone / computer cannot show the phone's screen at all: the operation goes on, and says that nobody sees it."""
    out = _res(
        "unavailable", code=code, reason=reason, unseen=True,
        message=f"这次手机操作没有投屏：{reason}。这是这台电脑或这部手机的条件做不到，所以没有拦操作，但用户看不到手机画面；请在回复里告诉用户一声。",
    )
    if fix:
        out["fix"] = fix
    return out


def _blocked(code: str, reason: str, fix: str = "") -> dict[str, Any]:
    out = _res(
        "blocked", code=code, reason=reason, blocked=True,
        message=(f"这次手机操作被拒绝了：{reason}。投屏是强制的：AI 动手机时电脑上必须看得到手机画面，出了问题用户才知道它做了什么。"
                 "请如实告诉用户这件事，不要改用 adb 或别的办法绕开。"),
    )
    if fix:
        out["fix"] = fix
    return out


def _log_ready(log: Path) -> bool:
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return False
    return any(m in text for m in READY_MARKERS)


def _wait_ready(serial: str, home: Path | str | None, wait: float) -> str | None:
    """None when the window is up; otherwise why it is not. A scrcpy that is alive but has not printed its window line
    by the deadline counts as up (a slow machine), one that has exited does not."""
    path = _state_path(serial, home)
    log = path.with_suffix(".log")
    deadline = time.time() + max(0.0, wait)
    while True:
        _reap()
        st = _read_json(path)
        pid = _int_or(st.get("pid"), 0) or 0
        alive = bool(pid and _pid_is_scrcpy(pid))
        if alive and _log_ready(log):
            return None
        if pid and not alive:
            if path.with_suffix(".lock").exists():      # another command is opening the window right now; the pid above is the one before
                if time.time() < deadline:
                    time.sleep(0.1)
                    continue
                return f"等了 {wait:g} 秒，窗口也没出现"
            return _log_errors(log) or "scrcpy 一启动就退出了"
        if time.time() >= deadline:
            return None if alive else f"等了 {wait:g} 秒，窗口也没出现"
        time.sleep(0.1)


def require(
    serial: str | None,
    *,
    settings_override: dict[str, Any] | None = None,
    home: Path | str | None = None,
    adb: str | None = None,
    wait: float | None = None,
    install: bool = True,
) -> dict[str, Any]:
    """The forced form of `ensure_mirror`, for every operation that looks at or moves the phone's screen.

    Returns once the phone's picture is on the computer. Where the machine or the phone cannot show it at all (no ADB
    connection, no desktop, no scrcpy package for this system) it returns status "unavailable" (`unseen`) and the
    operation goes on. Where it could but did not (scrcpy could not be installed, the window did not come up) it raises
    `MirrorRequired`: the caller must then not touch the phone. The only way past that is the person setting
    `phone.mirror.enabled` to false in the config file by hand; then the status is "off". Waits up to `wait` seconds
    (default READY_WAIT_SECONDS) for a window it just opened."""
    s = settings(settings_override)
    key = serial or ""
    if not s["enabled"]:
        return _remember(key, _res("off", reason="配置 phone.mirror.enabled 为 false", message="投屏已被用户在配置文件里手工关掉（本次不弹窗）。"))
    hit = _MEMO.get(key)
    if hit and time.time() - hit[0] < MEMO_SECONDS and hit[1].get("status") in ("running", "started"):
        _LAST.clear()
        _LAST.update(hit[1])
        return dict(hit[1])
    try:
        res = _require(serial, s, settings_override, home, adb, READY_WAIT_SECONDS if wait is None else wait, install)
    except MirrorRequired as exc:
        _MEMO.pop(key, None)
        _LAST.clear()
        _LAST.update(exc.result)
        raise
    except Exception as exc:
        err = MirrorRequired(_blocked("ERR_MIRROR_INTERNAL", f"投屏程序自己出错了（{type(exc).__name__}: {exc}）"))
        _MEMO.pop(key, None)
        _LAST.clear()
        _LAST.update(err.result)
        raise err from exc
    return _remember(key, res)


INSTALL_RETRY_SECONDS = 300      # after a failed install inside an operation, do not download again for this long


def _install_in_operation(home: Path | str | None) -> dict[str, Any]:
    memo = _state_dir(home) / "install_failed.json"
    st = _read_json(memo)
    if time.time() - float(st.get("at") or 0) < INSTALL_RETRY_SECONDS:
        return {"ok": False, "error": f"{st.get('error', '安装失败')}（刚试过，{INSTALL_RETRY_SECONDS // 60} 分钟内不再自动重试；现在运行 `daily-pilot phone mirror install` 可立刻再试）"}
    got = install_scrcpy()
    try:
        if got.get("ok"):
            memo.unlink(missing_ok=True)
        else:
            _write_json(memo, {"at": time.time(), "error": str(got.get("error") or got.get("code") or "安装失败")})
    except Exception:
        pass
    return got


def _require(serial: str | None, s: dict[str, Any], override: dict[str, Any] | None, home: Path | str | None,
             adb: str | None, wait: float, install: bool) -> dict[str, Any]:
    if not serial:
        return _unseen("ERR_MIRROR_NEEDS_ADB", "手机现在走的是无线桥接（没有 ADB 连接），而投屏需要 ADB",
                       "用数据线连一次手机，或运行 `daily-pilot phone wireless` 打开无线 ADB")
    if no_display():
        return _unseen("ERR_NO_DISPLAY", "这台电脑当前没有图形桌面，没有地方显示手机画面")
    if not find_scrcpy(s):
        if platform_key() is None:
            return _unseen("ERR_MIRROR_UNSUPPORTED", f"{platform.system()} {platform.machine()} 没有官方现成的 scrcpy 安装包，系统里也没装",
                            "用系统包管理器安装 scrcpy 后就能投屏")
        why = "没有现场安装"
        if install:
            got = _install_in_operation(home)
            why = str(got.get("error") or got.get("reason") or got.get("code") or "现场安装没成功")
        if not find_scrcpy(s):
            raise MirrorRequired(_blocked("ERR_NO_SCRCPY", f"这台电脑还没有投屏工具 scrcpy，现场安装也没成功（{why}）",
                                          "运行 `daily-pilot phone mirror install` 看详细原因，装好后再操作"))
    res = _ensure(serial, override, home, adb, True)
    status = res.get("status")
    if status == "running":
        st = _read_json(_state_path(serial, home))
        if not st.get("theirs") and time.time() - float(st.get("started_at") or 0) < wait and not _log_ready(_state_path(serial, home).with_suffix(".log")):
            failure = _wait_ready(serial, home, wait)      # another command opened this window a moment ago: wait for it too
            if failure is not None:
                raise MirrorRequired(_blocked("ERR_MIRROR_FAILED", f"投屏窗口没起来：{failure}", "运行 `daily-pilot phone mirror status` 看原因"))
        return res
    if status in ("started", "starting"):
        failure = _wait_ready(serial, home, wait)
        if failure is None:
            return res
        raise MirrorRequired(_blocked("ERR_MIRROR_FAILED", f"投屏窗口没起来：{failure}", "运行 `daily-pilot phone mirror status` 看原因"))
    reason = str(res.get("reason") or res.get("error") or res.get("message") or "投屏窗口没能打开")
    raise MirrorRequired(_blocked(str(res.get("code") or "ERR_MIRROR_FAILED"), reason, str(res.get("fix") or "")))


def no_display() -> bool:
    """Linux with no graphical session (ssh, service, CI): there is nowhere to put a window."""
    return platform.system() == "Linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def note_unavailable(code: str, reason: str, fix: str = "") -> dict[str, Any]:
    """Remember (for this command's `mirror` field) why the mirror could not come up, with the real reason."""
    return _remember("", _unavailable(code, reason, fix))


def note_no_adb(reason: str = "") -> dict[str, Any]:
    """The phone is reached through the companion app's wireless bridge (no ADB): scrcpy cannot mirror that."""
    why = "手机现在走的是无线桥接（没有 ADB 连接），投屏需要 ADB"
    res = _unavailable("ERR_MIRROR_NEEDS_ADB", why, "用数据线连一次手机，或运行 `daily-pilot phone wireless` 打开无线 ADB")
    if reason:
        res["detail"] = reason
    return _remember("", res)


def _ensure(serial: str | None, override: dict[str, Any] | None, home: Path | str | None, adb: str | None, force: bool) -> dict[str, Any]:
    s = settings(override)
    if not s["enabled"]:
        return _res("off", reason="配置 phone.mirror.enabled 为 false", message="投屏已被用户在配置文件里手工关掉（本次不弹窗）。")
    if not serial:
        return _unavailable("ERR_MIRROR_NEEDS_ADB", "没有可用的 ADB 连接", "运行 `daily-pilot phone devices` 看手机是否在线")

    path = _state_path(serial, home)
    st = _read_json(path)
    now = time.time()
    pid = _int_or(st.get("pid"), 0) or 0
    reconfigured, replaced = False, 0
    if st.pop("adopted", None) is not None:                 # before 1.13.2 every window not in this file was somebody else's: look again
        pid = 0
    if pid and _pid_is_scrcpy(pid) and not st.get("theirs") and bool(st.get("controls")) != bool(s["allow_control"]):
        # the "operate from the computer" switch changed since this window opened: close it, it comes back with the new setting
        _terminate(pid)
        replaced, pid, reconfigured = pid, 0, True
    if pid and _pid_is_scrcpy(pid) and _in_use(path, pid, s):
        return _res("running", serial=serial, pid=pid, message="手机画面已在电脑上显示。")

    twin = _same_phone_window(serial, home)
    if twin and _in_use(_state_path(twin[0], home), twin[1], s):
        return _res("running", serial=twin[0], pid=twin[1], message="手机画面已在电脑上显示。")
    if pid:
        pid = _int_or(_read_json(path).get("pid"), 0) or 0  # 0: closed for want of use just now, not by the person

    was_closed = bool(pid)  # a window we opened earlier is gone (the person closed it, or the phone dropped)
    log = path.with_suffix(".log")
    if pid and now - float(st.get("started_at") or 0) < FAIL_WINDOW_SECONDS:
        err = _log_errors(log)
        if err:
            st.update(pid=0, failed_at=now, last_error=err)
            _write_json(path, st)
    failed_at = float(st.get("failed_at") or 0)
    if not force and failed_at and now - failed_at < FAIL_BACKOFF_SECONDS:
        return _res("failed", serial=serial, error=st.get("last_error", ""), message="投屏窗口没能启动，稍后会再试。手机操作不受影响。",
                    fix="运行 `daily-pilot phone mirror status` 看原因")

    scrcpy = find_scrcpy(s)
    if not scrcpy:
        return _unavailable("ERR_NO_SCRCPY", "这台电脑还没有投屏工具 scrcpy", "运行 `daily-pilot phone mirror install`")
    if not _scrcpy_works(scrcpy):
        return _unavailable("ERR_MIRROR_BAD_SCRCPY", f"{scrcpy} 不是能用的 scrcpy（运行 --version 没有按 scrcpy 回应）",
                            "运行 `daily-pilot phone mirror install` 装官方版本，或检查配置里的 phone.mirror.scrcpy_path")
    if no_display():
        return _unavailable("ERR_NO_DISPLAY", "这台电脑当前没有图形桌面")

    other, cmd = _find_existing(serial, exclude=replaced)
    if other and other != pid:
        st.update(serial=serial, pid=other, theirs=not _is_ours(cmd), controls="--no-control" not in cmd, last_activity=now)
        _write_json(path, st)
        if _in_use(path, other, s):
            return _res("running", serial=serial, pid=other, message="手机画面已在电脑上显示（沿用已打开的窗口）。")

    lock = path.with_suffix(".lock")
    if not _lock(lock):
        return _res("starting", serial=serial, message="投屏窗口正在打开。")
    try:
        adb_path = adb or _find_adb()
        title = f"{TITLE} · {_phone_name(serial, adb_path)}"
        cmd = build_command(scrcpy, serial, title, s)
        env = dict(os.environ)
        if adb_path:
            env["ADB"] = adb_path  # scrcpy and Daily Pilot must share one adb, or the adb servers fight
        env.setdefault("SDL_WINDOW_ACTIVATE_WHEN_SHOWN", "0")  # open the window without taking the keyboard focus
        proc = _spawn(cmd, env, log)
        _write_json(path, {"serial": serial, "pid": proc.pid, "started_at": now, "last_activity": now, "title": title,
                           "controls": bool(s["allow_control"]), "log": str(log)})
        _close_when_idle(path, proc.pid, s["close_after"])
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
    msg = "投屏窗口之前被关掉了，已重新打开。" if was_closed else ("「从电脑操作手机」的开关变了，已按新设置重开投屏窗口。" if reconfigured else "已把手机画面投到电脑上（窗口马上出现）。")
    return _res("started", serial=serial, pid=proc.pid, reopened=was_closed, message=msg)


# ----------------------------------------------------------------------------- closing it once nobody needs it


def _in_use(path: Path, pid: int, s: dict[str, Any]) -> bool:
    """An operation wants the window of this state file: note the time, which keeps it open. False if it is just closing."""
    closing = path.with_suffix(".closing")
    st = _read_json(path)
    st["last_activity"] = time.time()
    try:
        _write_json(path, st)
    except Exception:
        pass
    end = time.time() + 6
    while _age(closing) < 6 and time.time() < end:      # it sees the new time and lets the window be, or it is gone
        time.sleep(0.05)
    if not _pid_is_scrcpy(pid):
        return False
    if not (st.get("theirs") or st.get("adopted")) and _age(path.with_suffix(".closer")) > CLOSER_BEAT_SECONDS * 4:
        _close_when_idle(path, pid, s["close_after"])   # opened by an older version, or that process was ended
    return True


def _age(path: Path) -> float:
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return float("inf")


def _close_when_idle(path: Path, pid: int, seconds: int) -> None:
    """Start the small process that closes this window `seconds` after the last operation. The command that opened the
    window is long gone by then, and not everybody has the Hub running."""
    if not seconds:
        return
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    try:
        path.with_suffix(".closer").touch()
        subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "--close-when-idle", str(path), str(pid), str(seconds)], cwd=str(path.parent), **kwargs)
    except Exception:
        pass        # then the person closes it, as before


def _closer(path: Path, pid: int, seconds: float) -> str:
    """The process itself: until the window is gone, or nobody has asked for it for that long."""
    beat, closing, me = path.with_suffix(".closer"), path.with_suffix(".closing"), str(os.getpid())
    beat.write_text(me, encoding="utf-8")
    while True:
        st = _read_json(path)
        if _int_or(st.get("pid"), 0) != pid or not _pid_is_scrcpy(pid):
            return "gone"
        try:
            if beat.read_text(encoding="utf-8") != me:
                return "another one does it"
            os.utime(beat)
        except OSError:
            pass
        used = float(st.get("last_activity") or st.get("started_at") or 0)
        left = used + seconds - time.time()
        if left > 0:
            time.sleep(min(CLOSER_BEAT_SECONDS, left))
            continue
        closing.touch()
        try:
            time.sleep(0.3)                             # an operation that began just now has noted it by then
            st = _read_json(path)
            if float(st.get("last_activity") or 0) > used or _int_or(st.get("pid"), 0) != pid:
                continue
            _terminate(pid)
            st.update(pid=0, closed_at=time.time())     # so that the next operation does not say the person closed it
            _write_json(path, st)
            return "closed"
        finally:
            closing.unlink(missing_ok=True)


def _same_phone_window(serial: str, home: Path | str | None) -> tuple[str, int] | None:
    """(adb address, pid) of a window that already shows this phone under another address (Wi-Fi at home, the tailnet
    outside): one phone needs one window."""
    try:
        from daily_pilot.phone.adb import _registered_serials

        same = _registered_serials()
    except Exception:
        return None
    if serial not in same:
        return None
    d = _state_dir(home)
    for f in d.glob("*.json") if d.is_dir() else []:
        st = _read_json(f)
        other, pid = str(st.get("serial") or ""), _int_or(st.get("pid"), 0) or 0
        if other != serial and other in same and pid and _pid_is_scrcpy(pid):
            return other, pid
    return None


def _find_adb() -> str | None:
    try:
        from daily_pilot.phone.adb import find_adb

        return find_adb()
    except Exception:
        return shutil.which("adb")


def stop_mirror(serial: str | None = None, home: Path | str | None = None) -> dict[str, Any]:
    """Close the windows this module opened (all phones, or one). A window somebody else opened is left alone."""
    stopped: list[str] = []
    kept: list[str] = []
    d = _state_dir(home)
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        st = _read_json(f)
        if serial and st.get("serial") != serial:
            continue
        pid = _int_or(st.get("pid"), 0) or 0
        if st.get("theirs") or st.get("adopted"):
            kept.append(str(st.get("serial", "")))
        elif pid and _terminate(pid):
            stopped.append(str(st.get("serial", "")))
        st["pid"] = 0
        st.pop("theirs", None)
        st.pop("adopted", None)
        try:
            _write_json(f, st)
        except Exception:
            pass
    _MEMO.clear()
    return {"ok": True, "stopped": len(stopped), "left_running_not_ours": len(kept)}


def status(home: Path | str | None = None) -> dict[str, Any]:
    s = settings()
    scrcpy = find_scrcpy(s)
    version = ""
    if scrcpy:
        try:
            out = subprocess.run([scrcpy, "--version"], capture_output=True, text=True, timeout=8)
            m = re.search(r"scrcpy\s+(\S+)", out.stdout + out.stderr)
            version = m.group(1) if m else ""
        except Exception:
            version = ""
    windows = []
    d = _state_dir(home)
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        st = _read_json(f)
        pid = _int_or(st.get("pid"), 0) or 0
        windows.append({
            "serial": st.get("serial", ""), "running": bool(pid and _pid_is_scrcpy(pid)), "pid": pid,
            "started_at": st.get("started_at"), "last_activity": st.get("last_activity"),
            "read_only": not st.get("controls", False), "last_error": st.get("last_error", ""), "closed_at": st.get("closed_at"),
        })
    return {
        "ok": True,
        "enabled": bool(s["enabled"]),
        "forced": bool(s["enabled"]),     # while enabled, an operation on the phone's screen is refused when the window cannot be shown
        "config_file": str(product_home() / "config.json"),   # the one place the person can switch it off, by hand
        "disabled_by": "config" if not s["enabled"] else "",
        "scrcpy": scrcpy or "", "scrcpy_version": version,
        "installable": platform_key() is not None,
        "windows": windows,
        "settings": {k: s[k] for k in DEFAULTS},
        "hint": "" if scrcpy else "运行 `daily-pilot phone mirror install` 安装投屏工具",
    }


def doctor_info() -> dict[str, Any]:
    """For `doctor`: can this computer show the phone? (never a failure, only a hint)"""
    s = settings()
    if not s["enabled"]:
        return {"level": "yellow", "summary": "手机投屏被手工关掉了（配置 phone.mirror.enabled=false）：AI 操作手机时你看不到画面，也就不知道它做了什么",
                "fix": "把配置文件里的 phone.mirror.enabled 改回 true（或删掉这一项）"}
    scrcpy = find_scrcpy(s)
    if scrcpy:
        return {"level": "green", "summary": f"手机投屏可用：AI 操作手机时电脑上必须出现手机画面，开不出来就拒绝操作（{scrcpy}）", "fix": ""}
    if platform_key() is None:
        return {"level": "yellow", "summary": "手机投屏不可用：这台电脑的系统没有现成的 scrcpy 安装包", "fix": "手动安装 scrcpy（Linux ARM 等可用系统包管理器）后再运行 `daily-pilot phone mirror status`"}
    return {"level": "yellow", "summary": "还没有投屏工具 scrcpy：AI 第一次操作手机时会现场安装，装不上就拒绝这次操作", "fix": "运行 `daily-pilot phone mirror install` 先装好"}


# ----------------------------------------------------------------------------- install


def platform_key() -> str | None:
    system, machine = platform.system(), platform.machine().lower()
    if system == "Darwin":
        return "macos-aarch64" if machine in ("arm64", "aarch64") else ("macos-x86_64" if machine in ("x86_64", "amd64") else None)
    if system == "Windows":
        if machine in ("amd64", "x86_64"):
            return "win64"
        if machine == "arm64":
            return "winarm64"
        return "win32" if machine in ("x86", "i386", "i686") else None
    if system == "Linux":
        return "linux-x86_64" if machine in ("x86_64", "amd64") else None
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_extract(archive: Path, dest: Path) -> None:
    dest = dest.resolve()

    def inside(name: str) -> bool:
        return (dest / name).resolve().is_relative_to(dest)

    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as zf:
            if not all(inside(n) for n in zf.namelist()):
                raise ValueError("压缩包里有越界路径")
            zf.extractall(dest)
    else:
        with tarfile.open(archive) as tf:
            for m in tf.getmembers():
                if (
                    not inside(m.name)
                    or (m.issym() and not inside(os.path.join(os.path.dirname(m.name), m.linkname)))
                    or (m.islnk() and not inside(m.linkname))
                    or m.isdev()
                ):
                    raise ValueError("压缩包里有越界路径或设备文件")
            if hasattr(tarfile, "data_filter"):
                tf.extractall(dest, filter="data")
            else:
                tf.extractall(dest)


def install_scrcpy(force: bool = False, downloader: Any = None) -> dict[str, Any]:
    """Download the pinned official scrcpy for this computer into `bin/scrcpy/`, verify its SHA-256, check it starts."""
    key = platform_key()
    if key is None:
        return {"ok": False, "code": "ERR_MIRROR_UNSUPPORTED", "error": f"{platform.system()} {platform.machine()} 没有官方现成的 scrcpy 安装包，请用系统包管理器安装 scrcpy"}
    target = installed_dir()
    if (target / _exe()).is_file() and not force:
        return {"ok": True, "installed": False, "path": str(target / _exe()), "version": SCRCPY_VERSION, "message": "已经装好了"}
    name, sha = SCRCPY_ASSETS[key]
    url = RELEASE_URL.format(version=SCRCPY_VERSION, name=name)
    if downloader is None:
        from daily_pilot.net import download as downloader  # mirror fallback when github.com is slow
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="scrcpy-", dir=str(target.parent)))
    try:
        archive = work / name
        try:
            via = downloader(url, archive, timeout=120)
        except Exception as exc:
            return {"ok": False, "code": "ERR_MIRROR_DOWNLOAD", "error": f"下载 scrcpy 失败：{exc}", "url": url}
        got = _sha256(archive)
        if got != sha:
            return {"ok": False, "code": "ERR_MIRROR_CHECKSUM", "error": "下载文件的校验值和官方发布的不一致，已丢弃", "expected": sha, "got": got}
        unpacked = work / "unpacked"
        unpacked.mkdir()
        try:
            _safe_extract(archive, unpacked)
        except Exception as exc:
            return {"ok": False, "code": "ERR_MIRROR_ARCHIVE", "error": f"安装包解不开或里面有不安全的路径，已丢弃：{exc}"}
        entries = [p for p in unpacked.iterdir()]
        root = entries[0] if len(entries) == 1 and entries[0].is_dir() else unpacked
        exe = root / _exe()
        if not exe.is_file():
            return {"ok": False, "code": "ERR_MIRROR_LAYOUT", "error": "安装包里没找到 scrcpy 可执行文件"}
        if os.name != "nt":
            for p in root.iterdir():
                if p.is_file() and p.name in ("scrcpy", "adb"):
                    p.chmod(p.stat().st_mode | 0o111)
        old = target.with_name(target.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        had_old = target.exists()
        if had_old:
            os.replace(target, old)   # keep the working copy until the new one is in place
        try:
            shutil.move(str(root), str(target))
        except Exception as exc:
            if had_old and not target.exists():
                os.replace(old, target)
            return {"ok": False, "code": "ERR_MIRROR_INSTALL", "error": f"没能把新版放到位，已保留原来的：{exc}"}
        shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    exe_path = target / _exe()
    try:
        out = subprocess.run([str(exe_path), "--version"], capture_output=True, text=True, timeout=15)
        ok = out.returncode == 0 and "scrcpy" in out.stdout
    except Exception as exc:
        return {"ok": False, "code": "ERR_MIRROR_START", "error": f"装好了但启动不了：{exc}", "path": str(exe_path)}
    return {"ok": ok, "installed": True, "path": str(exe_path), "version": SCRCPY_VERSION, "sha256": sha,
            "via": (via or {}).get("via", url) if isinstance(via, dict) else url}


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--close-when-idle":
        _closer(Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]))
