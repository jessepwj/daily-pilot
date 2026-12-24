"""One way to look at and act on any app's window, on macOS and Windows.

macOS goes through macos_ax.swift, Windows through windows_ui.cs; both are compiled on the user's machine the first time
and answer the same commands: ui-apps, ui-tree, ui-act, ui-live. What the controls mean is hub/uimap.py's business.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir
from daily_pilot.hub import ax_bridge, focus

_CS_SRC = Path(__file__).with_name("windows_ui.cs")
_LOCK = threading.Lock()
_NO_WINDOW = 0x08000000


def is_supported() -> bool:
    if platform.system() == "Windows":
        return _CS_SRC.is_file() and _csc() is not None
    return ax_bridge.is_supported()


def _csc() -> Path | None:
    """The C# compiler that is part of Windows itself."""
    root = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET"
    for bits in ("Framework64", "Framework"):
        p = root / bits / "v4.0.30319" / "csc.exe"
        if p.is_file():
            return p
    return None


def _windows_binary() -> Path | None:
    csc = _csc()
    if csc is None:
        return None
    cache = home_dir() / "cache" / "hub"
    out = cache / f"dp-ui-ctl-{hashlib.sha256(_CS_SRC.read_bytes()).hexdigest()[:8]}.exe"
    if out.is_file():
        return out
    with _LOCK:
        if out.is_file():
            return out
        cache.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp.exe")
        lib = csc.parent
        refs = [lib / "WPF" / "UIAutomationClient.dll", lib / "WPF" / "UIAutomationTypes.dll", lib / "WPF" / "WindowsBase.dll",
                lib / "System.Web.Extensions.dll", lib / "System.Windows.Forms.dll", lib / "System.Drawing.dll"]
        proc = subprocess.run(
            [str(csc), "/nologo", "/optimize+", "/target:exe", f"/out:{tmp}", *[f"/r:{r}" for r in refs], str(_CS_SRC)],
            capture_output=True, timeout=90, creationflags=_NO_WINDOW if platform.system() == "Windows" else 0,
        )
        if proc.returncode != 0:
            raise RuntimeError("csc: " + proc.stdout.decode("utf-8", "replace").strip()[:400])
        tmp.replace(out)
        for old in cache.glob("dp-ui-ctl-*.exe"):
            if old != out:
                with contextlib.suppress(OSError):
                    old.unlink()
        return out


class _Helper:
    """windows_ui.cs kept running for one app. Starting it takes a third of a second, and older Electron apps answer six
    times faster for a control they have handed to it before. It leaves by itself when this program does."""

    IDLE_S = 90.0

    def __init__(self, cmd: list[str]) -> None:
        self.cmd = cmd
        self.lock = threading.Lock()
        self.used = time.monotonic()
        self.said: queue.Queue[bytes] = queue.Queue()
        self.proc = subprocess.Popen([*cmd, "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW if platform.system() == "Windows" else 0)
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            for line in self.proc.stdout:
                self.said.put(line)
        self.said.put(b"")

    def ask(self, args: list[str], timeout: float) -> dict[str, Any] | None:
        """None: it is gone, and may or may not have done it. TimeoutExpired: it was stuck and had to go."""
        with self.lock:
            try:
                # It is told to be done a little earlier, so that it can still give back the clipboard and the front of the screen.
                self.proc.stdin.write(json.dumps([*args, "--within", f"{max(1.0, timeout - 1.5):.1f}"]).encode() + b"\n")
                self.proc.stdin.flush()
                return json.loads(self.said.get(timeout=timeout) or b"null")
            except queue.Empty:
                self.proc.kill()
                raise subprocess.TimeoutExpired(self.cmd, timeout) from None
            except (OSError, ValueError):
                self.proc.kill()
                return None
            finally:
                self.used = time.monotonic()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.proc.stdin.close()


_HELPERS: dict[str, _Helper] = {}
_HELPERS_LOCK = threading.Lock()


def _helper(exe: str, bundle: str) -> _Helper:
    with _HELPERS_LOCK:
        h = _HELPERS.get(bundle)
        if h is None or h.cmd != [exe] or h.proc.poll() is not None:
            if h is not None:
                h.close()
            elif not _HELPERS:
                threading.Thread(target=_dismiss_idle, daemon=True).start()
            h = _HELPERS[bundle] = _Helper([exe])
        h.used = time.monotonic()
        return h


def _dismiss_idle() -> None:
    while True:
        time.sleep(15.0)
        with _HELPERS_LOCK:
            for bundle, h in list(_HELPERS.items()):
                if time.monotonic() - h.used > h.IDLE_S and not h.lock.locked():
                    _HELPERS.pop(bundle).close()
            if not _HELPERS:
                return


def run(cmd: str, *args: str, timeout: float = 14.0) -> dict[str, Any]:
    if platform.system() != "Windows":
        return ax_bridge.run_ax(cmd, *args, timeout=timeout)
    start = time.monotonic()
    res = _run_on_windows(cmd, *args, timeout=timeout)
    if "idleBefore" in res:  # it moved the mouse or pressed keys itself, and says how it was before
        _PERSON.saw(start - float(res["idleBefore"]))
        _PERSON.ours = time.monotonic()
    return res


def _run_on_windows(cmd: str, *args: str, timeout: float) -> dict[str, Any]:
    try:
        exe = _windows_binary()
    except Exception as exc:
        return {"ok": False, "code": "ax_compile_failed", "error": str(exc)[:300]}
    if exe is None:
        return {"ok": False, "code": "unsupported_os", "error": "这台 Windows 没有自带的编译器（.NET Framework 4）"}
    try:
        res = _helper(str(exe), args[args.index("--bundle") + 1] if "--bundle" in args else "").ask([cmd, *args], timeout)
        if res is not None or cmd == "ui-act":
            return res or {"ok": False, "code": "ax_empty", "error": "操作窗口的小程序中途退出了"}
        proc = subprocess.run([str(exe), cmd, *args], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        return json.loads(proc.stdout.decode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "ax_timeout", "error": f"读窗口超时：{cmd}"}
    except (OSError, ValueError) as exc:
        return {"ok": False, "code": "ax_empty", "error": str(exc)[:240]}


def apps() -> list[dict[str, Any]]:
    """Programs with a window of their own: {"bundle", "name", "path", "pid"}. "bundle" is the process name on Windows."""
    res = run("ui-apps", timeout=6.0)
    return [a for a in res.get("apps") or [] if a.get("bundle")]


def tree(bundle: str, max_nodes: int = 9000, via: str = "", leave: str = "") -> dict[str, Any]:
    """via: which of two Windows interfaces answered last time ("via" in the answer); saves finding out again.
    leave: path of a control whose contents are of no interest; reading takes as long as there are controls."""
    args = ["--bundle", bundle, "--max", str(max_nodes), *(["--via", via] if via else []), *(["--leave", leave] if leave else [])]
    res = run("ui-tree", *args)
    if res.get("code") == "window_covered" and float(presence().get("idleSeconds") or 0.0) >= focus.ALONE_S:
        res = run("ui-tree", *args, "--uncover")  # it is on top for the blink of an eye: not while somebody sits there
    return res


class _Person:
    """When somebody last touched the computer. Windows counts our own keys and clicks as well, and what an input method
    does when a text box is used for the first time, sometimes a moment later: whatever came while we were acting or right
    after is left out. Somebody who is really there goes on."""

    seen = ours = -1e9
    AFTER_S = 1.5

    def saw(self, at: float) -> None:
        if at > self.ours + self.AFTER_S:
            self.seen = max(self.seen, at)


_PERSON = _Person()


def presence() -> dict[str, Any]:
    p = run("presence", timeout=4.0)
    if platform.system() == "Windows" and p.get("ok"):
        now = time.monotonic()
        _PERSON.saw(now - float(p.get("idleSeconds") or 0.0))
        p["idleSeconds"] = now - _PERSON.seen
    return p


def _hold() -> str:
    """Why the screen cannot be borrowed right now, or ""."""
    if platform.system() != "Windows":
        return focus.wait_for_pause()
    deadline = time.monotonic() + focus.MAX_WAIT_S
    while True:
        p = presence()
        if p.get("locked"):
            return "screen_locked"
        idle = float(p.get("idleSeconds") or 0.0) if p.get("ok") else focus.PAUSE_S
        if idle >= focus.ALONE_S or (idle >= focus.PAUSE_S and time.monotonic() - _PERSON.ours > _PERSON.AFTER_S + 0.1):
            return ""  # right after something of ours, somebody who types all the while has not been noticed yet
        if time.monotonic() + focus.PAUSE_S - idle > deadline:
            return "user_active"
        time.sleep(max(0.2, focus.PAUSE_S - idle))


def act(bundle: str, op: str, ref: dict[str, str], *, text: str | None = None, key: str = "", images: list[str] | None = None,
        front: bool = True, timeout: float = 12.0) -> dict[str, Any]:
    """Do one thing to one control. Behind other windows first; the front of the screen only when there is no other way
    and front=True, and then everything is put back."""
    args = ["--bundle", bundle, "--op", op, "--path", ref.get("path", ""), "--role", ref.get("role", "")]
    if ref.get("via"):
        args += ["--via", ref["via"]]  # two interfaces, two trees: the path only fits the one it was read from
    if ref.get("name"):
        args += ["--name", ref["name"]]
    if ref.get("box"):
        args += ["--box", ref["box"]]  # tells one nameless button from the next
    if key:
        args += ["--key", key]
    for p in images or []:
        args += ["--image-file", str(p)]
    path = ""
    try:
        if text is not None:
            fd, path = tempfile.mkstemp(prefix="dp-hub-msg-", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            args += ["--text-file", path]
            timeout += len(text) / 400.0
        with ax_bridge._PASTE_LOCK:
            res = run("ui-act", *args, timeout=timeout)
            if res.get("ok") or res.get("code") != "needs_foreground" or not front:
                return res
            hold = _hold()
            if hold:
                return ax_bridge.held(hold)
            return run("ui-act", *args, "--allow-foreground", timeout=timeout + 8.0)
    finally:
        if path:
            with contextlib.suppress(OSError):
                os.unlink(path)


def live(bundle: str, on: bool = True) -> bool:
    """Show a minimized window without focus (its contents are frozen otherwise), or minimize it again. Returns whether
    it was minimized."""
    alone = on and platform.system() == "Windows" and float(presence().get("idleSeconds") or 0.0) >= focus.ALONE_S
    return bool(run("ui-live", "--bundle", bundle, "--op", "on" if on else "off", *(["--uncover"] if alone else []), timeout=8.0).get("wasMinimized"))


def wake() -> bool:
    """Windows: switch the display on, and keep it on until this has not been called for a minute and a half."""
    return bool(run("ui-wake", "--bundle", " display", timeout=8.0).get("ok"))  # a helper of its own: the others are asked all the time


def open_app(bundle: str, path: str = "") -> bool:
    """Start the app, or bring back the window it was closed to, behind the others where the system allows it."""
    try:
        if platform.system() == "Darwin":
            return subprocess.run(["open", "-g", "-b", bundle], capture_output=True, timeout=10).returncode == 0
        if platform.system() == "Windows" and path:
            info = subprocess.STARTUPINFO()
            info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            info.wShowWindow = 4
            subprocess.Popen([path], startupinfo=info, close_fds=True)
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False
