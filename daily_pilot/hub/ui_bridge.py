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
                lib / "System.Web.Extensions.dll", lib / "System.Windows.Forms.dll", lib / "Accessibility.dll"]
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


def run(cmd: str, *args: str, timeout: float = 14.0) -> dict[str, Any]:
    if platform.system() != "Windows":
        return ax_bridge.run_ax(cmd, *args, timeout=timeout)
    try:
        exe = _windows_binary()
    except Exception as exc:
        return {"ok": False, "code": "ax_compile_failed", "error": str(exc)[:300]}
    if exe is None:
        return {"ok": False, "code": "unsupported_os", "error": "这台 Windows 没有自带的编译器（.NET Framework 4）"}
    try:
        proc = subprocess.run([str(exe), cmd, *args], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "ax_timeout", "error": f"读窗口超时：{cmd}"}
    try:
        return json.loads(proc.stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return {"ok": False, "code": "ax_empty", "error": (proc.stderr or proc.stdout).decode("utf-8", "replace")[:240] or f"exit {proc.returncode}"}


def apps() -> list[dict[str, Any]]:
    """Programs with a window of their own: {"bundle", "name", "path", "pid"}. "bundle" is the process name on Windows."""
    res = run("ui-apps", timeout=6.0)
    return [a for a in res.get("apps") or [] if a.get("bundle")]


def tree(bundle: str, max_nodes: int = 9000, via: str = "") -> dict[str, Any]:
    """via: which of two Windows interfaces answered last time ("via" in the answer); saves finding out again."""
    return run("ui-tree", "--bundle", bundle, "--max", str(max_nodes), *(["--via", via] if via else []))


class _Person:
    """When somebody last touched the computer. Windows counts our own keys and clicks as well, and what an input method
    does when a text box is used for the first time: whatever came while we were acting is left out."""

    seen = ours = -1e9

    def saw(self, at: float) -> None:
        if at > self.ours + 0.3:
            self.seen = max(self.seen, at)


_PERSON = _Person()


def presence() -> dict[str, Any]:
    p = run("presence", timeout=4.0)
    if platform.system() == "Windows" and p.get("ok"):
        now = time.monotonic()
        _PERSON.saw(now - float(p.get("idleSeconds") or 0.0))
        p["idleSeconds"] = now - _PERSON.seen
    return p


def _acting(*args: str, timeout: float) -> dict[str, Any]:
    start = time.monotonic()
    res = run("ui-act", *args, timeout=timeout)
    if "idleBefore" in res:
        _PERSON.saw(start - float(res["idleBefore"]))
        _PERSON.ours = time.monotonic()
    return res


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
        if idle >= focus.PAUSE_S:
            return ""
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
            res = _acting(*args, timeout=timeout)
            if res.get("ok") or res.get("code") != "needs_foreground" or not front:
                return res
            hold = _hold()
            if hold:
                return ax_bridge.held(hold)
            return _acting(*args, "--allow-foreground", timeout=timeout + 8.0)
    finally:
        if path:
            with contextlib.suppress(OSError):
                os.unlink(path)


def live(bundle: str, on: bool = True) -> bool:
    """Show a minimized window without focus (its contents are frozen otherwise), or minimize it again. Returns whether
    it was minimized."""
    return bool(run("ui-live", "--bundle", bundle, "--op", "on" if on else "off", timeout=8.0).get("wasMinimized"))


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
