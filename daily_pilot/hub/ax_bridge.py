"""Lazy-compiled macOS Accessibility bridge for Daily Pilot AI Hub."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from daily_pilot.config import atomic_write_text, home_dir
from daily_pilot.hub import focus

_SWIFT_SRC = Path(__file__).with_name("macos_ax.swift")
_COMPILE_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_PASTE_LOCK = threading.RLock()
_STATUS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_GEN: dict[str, int] = {}
_SWR_INFLIGHT: dict[str, threading.Event] = {}
_GIVE_BACK_S = 4.0  # for a helper that took too long to put things back where they were


def is_supported() -> bool:
    return platform.system() == "Darwin" and _SWIFT_SRC.is_file() and bool(shutil.which("swiftc"))


_BIN_META_CACHE: tuple[int, int, Path] | None = None


def _binary_path() -> Path:
    global _BIN_META_CACHE
    try:
        st = _SWIFT_SRC.stat()
        if _BIN_META_CACHE and _BIN_META_CACHE[0] == st.st_mtime_ns and _BIN_META_CACHE[1] == st.st_size:
            return _BIN_META_CACHE[2]
        digest = hashlib.sha256(_SWIFT_SRC.read_bytes()).hexdigest()[:8]
        cache = home_dir() / "cache" / "hub"
        cache.mkdir(parents=True, exist_ok=True)
        path = cache / f"dp-ax-ctl-{digest}"
        _BIN_META_CACHE = (st.st_mtime_ns, st.st_size, path)
        return path
    except OSError:
        digest = hashlib.sha256(_SWIFT_SRC.read_bytes()).hexdigest()[:8]
        cache = home_dir() / "cache" / "hub"
        cache.mkdir(parents=True, exist_ok=True)
        return cache / f"dp-ax-ctl-{digest}"


def ensure_binary() -> Path | None:
    if platform.system() != "Darwin" or not _SWIFT_SRC.is_file():
        return None
    bin_path = _binary_path()
    if bin_path.is_file() and os.access(bin_path, os.X_OK):
        return bin_path
    swiftc = shutil.which("swiftc")
    if not swiftc:
        return None
    with _COMPILE_LOCK:
        if bin_path.is_file() and os.access(bin_path, os.X_OK):
            return bin_path
        tmp = bin_path.with_suffix(".tmp")
        proc = subprocess.run(
            [swiftc, "-O", str(_SWIFT_SRC), "-o", str(tmp)],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"swiftc compile failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        tmp.chmod(0o755)
        tmp.replace(bin_path)
        for old in bin_path.parent.glob("dp-ax-ctl-*"):
            if old != bin_path:
                old.unlink(missing_ok=True)
        return bin_path


def run_ax(cmd: str, *args: str, timeout: float = 12.0) -> dict[str, Any]:
    if platform.system() != "Darwin":
        return {"ok": False, "code": "unsupported_os", "error": "桌面 AX 控制当前仅支持 macOS"}
    try:
        bin_path = ensure_binary()
    except Exception as exc:
        return {"ok": False, "code": "ax_compile_failed", "error": str(exc)}
    if not bin_path:
        return {"ok": False, "code": "swiftc_missing", "error": "未找到 swiftc，无法编译辅助功能桥接工具"}
    proc = subprocess.Popen([str(bin_path), cmd, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        said, wrong = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.terminate()  # it still gives back what it borrowed: the clipboard, somebody's draft, the front of the screen
        try:
            said, _ = proc.communicate(timeout=_GIVE_BACK_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            said, _ = proc.communicate()
        try:  # what it is sure of: that nothing went out, or what it was about to say
            res = json.loads(said)
        except ValueError:
            res = {"ok": False, "code": "ax_timeout", "error": f"AX 命令超时：{cmd}"}
        left = list(Path(tempfile.gettempdir()).glob(f"daily-pilot-draft-*-{proc.pid}.txt"))
        return {**res, "warning": _keep_draft(left[0])} if left else res
    raw = (said or "").strip()
    if not raw:
        err = (wrong or "").strip() or f"exit {proc.returncode}"
        return {"ok": False, "code": "ax_empty", "error": err[:240]}
    try:
        res = json.loads(raw)
    except json.JSONDecodeError:
        return {"ok": False, "code": "ax_bad_json", "error": raw[:240]}
    if res.get("draftFile"):
        res["warning"] = _keep_draft(Path(res.pop("draftFile")))
    return res


def _keep_draft(path: Path) -> str:
    """Somebody's draft stepped aside for a message and could not go back: keep the text and say where it is."""
    kept = home_dir() / "run" / "drafts" / path.name
    try:
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path, kept)
    except OSError:
        kept = path
    return f"电脑输入框里原来的草稿没能放回去，已存成文件：{kept}"


def keep_draft(text: str) -> str:
    """The same for a draft held in memory."""
    fd, path = tempfile.mkstemp(prefix="dp-draft-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return _keep_draft(Path(path))


def _cached(key: str, ttl: float, fn) -> dict[str, Any]:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _STATUS_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        gen = _CACHE_GEN.get(key, 0)
    res = fn()
    with _CACHE_LOCK:
        if _CACHE_GEN.get(key, 0) == gen:
            _STATUS_CACHE[key] = (time.monotonic(), res)
    return res


def invalidate(key: str | None = None) -> None:
    with _CACHE_LOCK:
        if key:
            _CACHE_GEN[key] = _CACHE_GEN.get(key, 0) + 1
            _STATUS_CACHE.pop(key, None)
        else:
            for k in set(_STATUS_CACHE) | set(_CACHE_GEN):
                _CACHE_GEN[k] = _CACHE_GEN.get(k, 0) + 1
            _STATUS_CACHE.clear()


def presence() -> dict[str, Any]:
    return run_ax("presence", timeout=4.0)


def held(code: str) -> dict[str, Any]:
    """Nothing was sent; the caller keeps the message and tries again later."""
    return {"ok": False, "code": code, "error": focus.HOLD_REASONS.get(code, "稍后再试")}


def _acting(cmd: str, *args: str, timeout: float = 12.0, arrived: Any = None) -> dict[str, Any]:
    """Run a command that changes something: covered window first, the front of the screen only if there is no other way.
    arrived: whether it worked after all, in an app that was only slow to show it."""
    with _PASTE_LOCK:
        res = run_ax(cmd, *args, timeout=timeout)
        if res.get("ok") or res.get("code") != "needs_foreground":
            return res
        if arrived is not None and arrived():
            return {**res, "ok": True, "code": "sent"}
        hold = focus.wait_for_pause()
        if hold:
            return held(hold)
        return run_ax(cmd, *args, "--allow-foreground", timeout=timeout + 8.0)


class _Screen:
    hold = ""
    touched = False


@contextlib.contextmanager
def screen(bundle_id: str):
    """Borrow the screen for something only the app itself can do, then put front app and minimized window back."""
    scr = _Screen()
    with _PASTE_LOCK:
        scr.hold = focus.wait_for_pause()
        before = {} if scr.hold else run_ax("screen-save", "--bundle", bundle_id, timeout=4.0)
        try:
            yield scr
        finally:
            if scr.touched:
                args = ["--bundle", bundle_id, "--pid", str(before.get("frontPid") or 0)]
                if before.get("minimized"):
                    args.append("--minimize")
                run_ax("screen-restore", *args, timeout=6.0)


def _send_with_text_file(
    cmd: str,
    text: str,
    title: str = "",
    session_id: str = "",
    force_clear: bool = False,
    images: list[str] | None = None,
    model: str = "",
    timeout: float = 18.0,
    on_screen: bool = False,
    arrived: Any = None,
) -> dict[str, Any]:
    fd, path = tempfile.mkstemp(prefix="dp-hub-msg-", suffix=".txt")
    img_list = [str(p) for p in (images or []) if p]
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text or "")
        args: list[str] = ["--text-file", path]
        for flag, value in (("--session", session_id), ("--title", title), ("--model", model)):
            if value:
                args += [flag, value]
        if force_clear:
            args.append("--force-clear")
        for img_path in img_list:
            args += ["--image-file", img_path]
        # Long texts are typed in small pieces when the text box refuses them whole.
        budget = timeout + len(text or "") / 400.0 + (8.0 if img_list else 0.0)
        if on_screen:
            return run_ax(cmd, *args, "--allow-foreground", timeout=budget + 8.0)
        return _acting(cmd, *args, timeout=budget, arrived=arrived)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


def list_windows() -> dict[str, Any]:
    return run_ax("windows", timeout=6.0)


def app_ready(bundle_id: str) -> bool:
    """Open, and this Mac lets us work its window. Asks the system, not the app: reading a window keeps the app itself
    busy for a tenth of a second, which adds up while a phone looks on."""
    if platform.system() != "Darwin":
        return bool(window_status(_BUNDLES.get(bundle_id, ""), 8.0).get("ok"))
    st = _cached_swr("running", 8.0, 60.0, lambda: run_ax("running", timeout=4.0))
    return bool(st.get("trusted")) and bundle_id in (st.get("apps") or [])


def why_not(bundle_id: str, label: str) -> str:
    """Why nothing can be sent to this app right now, in words for the phone."""
    if platform.system() == "Darwin" and _cached_swr("running", 8.0, 60.0, lambda: run_ax("running", timeout=4.0)).get("trusted") is False:
        return "电脑没给「辅助功能」权限，还发不了"
    return "" if app_ready(bundle_id) else f"电脑上没有打开 {label}"


_BUNDLES = {"com.anthropic.claudefordesktop": "claude", "com.openai.codex": "codex"}


def window_status(tool: str, ttl: float = 4.0) -> dict[str, Any]:
    """Claude or Codex: is it open, and can one write in it? On Windows open is enough to know; its window is worked by
    the rules that fit any app (adapters/any_app.py)."""
    if platform.system() == "Darwin":
        return claude_status(ttl) if tool == "claude" else codex_status(ttl)

    def look() -> dict[str, Any]:
        from daily_pilot.hub import apps

        on = apps.own_app(tool) is not None
        return {"ok": on, "running": on, "hasComposer": on}

    return _cached_swr(f"{tool}_open", ttl, max(20.0, 4 * ttl), look)


def _own_window(tool: str, ttl: float) -> dict[str, Any]:
    """What one of the four shows. An app nobody has read for a while takes up to 8 s for the first time. Whoever takes an
    older answer (ttl) only wants to show it, and does not wait that long: the next one to ask has it."""
    return _cached_swr(f"{tool}_status", ttl, max(20.0, 4 * ttl), lambda: run_ax(f"{tool}-status", timeout=8.0), 2.0 if ttl > 3.0 else None)


def claude_status(ttl: float = 4.0) -> dict[str, Any]:
    return _own_window("claude", ttl)


def claude_send(
    text: str, title: str = "", session_id: str = "", force_clear: bool = False, images: list[str] | None = None, arrived: Any = None
) -> dict[str, Any]:
    res = _send_with_text_file("claude-send", text, title=title, session_id=session_id, force_clear=force_clear, images=images, arrived=arrived)
    invalidate("claude_status")
    return res


def claude_waiting(session_id: str, title: str = "", do: str = "", text: str = "") -> dict[str, Any]:
    """What is queued for the end of the turn in Claude's own window; do="send" or "remove" acts on the one with this text."""
    if not do:
        return _acting("claude-waiting", "--session", session_id, "--title", title, timeout=9.0)
    with tempfile.NamedTemporaryFile("w", prefix="dp-hub-msg-", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
    try:
        return _acting("claude-waiting", "--session", session_id, "--title", title, "--do", do, "--text-file", f.name, timeout=12.0)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(f.name)


def claude_new(text: str, images: list[str] | None = None, model: str = "") -> dict[str, Any]:
    res = _send_with_text_file("claude-new", text, images=images, model=model)
    invalidate("claude_status")
    return res


def codex_status(ttl: float = 4.0) -> dict[str, Any]:
    return _own_window("codex", ttl)


def codex_send(
    text: str, title: str = "", force_clear: bool = False, images: list[str] | None = None, on_screen: bool = False
) -> dict[str, Any]:
    """on_screen: the caller already has the screen (see screen())."""
    res = _send_with_text_file("codex-send", text, title=title, force_clear=force_clear, images=images, on_screen=on_screen)
    invalidate("codex_status")
    return res


def gemini_status(ttl: float = 4.0) -> dict[str, Any]:
    return _cached_swr("gemini_status", ttl, max(20.0, 4 * ttl), lambda: run_ax("gemini-status", timeout=8.0))


def gemini_read() -> dict[str, Any]:
    return run_ax("gemini-read", timeout=10.0)


def gemini_copy(title: str, seq: int) -> dict[str, Any]:
    """The whole text of one finished answer through its own copy button; the clipboard is put back."""
    with _PASTE_LOCK:
        return run_ax("gemini-copy", "--title", title, "--seq", str(seq), timeout=8.0)


def gemini_send(text: str, title: str = "", force_clear: bool = False, images: list[str] | None = None) -> dict[str, Any]:
    res = _send_with_text_file("gemini-send", text, title=title, force_clear=force_clear, images=images)
    invalidate("gemini_status")
    return res


def gemini_new(mode: str = "task", model: str = "") -> dict[str, Any]:
    args: list[str] = ["--mode", mode or "task"]
    if model:
        args += ["--model", model]
    with _PASTE_LOCK:
        res = run_ax("gemini-new", *args, timeout=14.0)
    invalidate("gemini_status")
    return res


def gemini_mode(mode: str) -> dict[str, Any]:
    with _PASTE_LOCK:
        res = run_ax("gemini-mode", "--mode", mode, timeout=10.0)
    invalidate("gemini_status")
    return res


def _saved_models(tool: str, models: list[str] | None = None) -> list[str]:
    """Names last read from an app's menu, kept on disk so the menu need not be opened again."""
    path = home_dir() / "cache" / "hub" / "models.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if models:
        data[tool] = models
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(data, ensure_ascii=False))
    return [str(m) for m in data.get(tool) or []]


def model_list(tool: str, live: bool = False, ttl: float = 8.0) -> dict[str, Any]:
    """Current model plus the names last read from the app's menu. live=True opens that menu once to read it again."""
    t = (tool or "").strip().lower()
    if live:
        with _PASTE_LOCK:
            res = run_ax("model-list", "--tool", t, "--live", timeout=14.0)
        invalidate(f"model_list:{t}")
    else:
        res = _cached(f"model_list:{t}", ttl, lambda: run_ax("model-list", "--tool", t, timeout=8.0))
    names = [str(m) for m in res.get("models") or []] if live else []
    return {**res, "models": _saved_models(t, names)} if res.get("ok") else res


def model_set(tool: str, model: str) -> dict[str, Any]:
    t = (tool or "").strip().lower()
    res = _acting("model-set", "--tool", t, "--model", model, timeout=14.0)
    invalidate(f"{t}_status")
    invalidate(f"model_list:{t}")
    return res


def gemini_select(title: str) -> dict[str, Any]:
    res = _acting("gemini-select", "--title", title, timeout=10.0)
    invalidate("gemini_status")
    return res


def _stop(tool: str, title: str = "", session_id: str = "") -> dict[str, Any]:
    args: list[str] = []
    for flag, value in (("--session", session_id), ("--title", title)):
        if value:
            args += [flag, value]
    res = _acting(f"{tool}-stop", *args, timeout=10.0)
    invalidate(f"{tool}_status")
    return res


def claude_stop(title: str = "", session_id: str = "") -> dict[str, Any]:
    return _stop("claude", title, session_id)


def codex_stop(title: str = "") -> dict[str, Any]:
    return _stop("codex", title)


def gemini_stop(title: str = "") -> dict[str, Any]:
    return _stop("gemini", title)


def antigravity_stop(title: str = "", session_id: str = "") -> dict[str, Any]:
    return _stop("antigravity", title, session_id)


def _cached_swr(key: str, ttl: float, stale_ttl: float, fn, wait_s: float | None = None) -> dict[str, Any]:
    """An answer up to ttl old, or one up to stale_ttl old while a new one is being made. With neither, the caller waits for
    the new one, wait_s at most (None: as long as it takes)."""
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _STATUS_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        old = hit[1] if hit and now - hit[0] < stale_ttl else None
        gen = _CACHE_GEN.get(key, 0)
        ready = _SWR_INFLIGHT.get(key)
        if ready is None and (old is not None or wait_s is not None):
            ready = _SWR_INFLIGHT[key] = threading.Event()

            def _refresh() -> None:
                try:
                    fresh = fn()
                    with _CACHE_LOCK:
                        if _CACHE_GEN.get(key, 0) == gen:
                            _STATUS_CACHE[key] = (time.monotonic(), fresh)
                except Exception:
                    pass
                finally:
                    with _CACHE_LOCK:
                        _SWR_INFLIGHT.pop(key, None)
                    ready.set()

            threading.Thread(target=_refresh, daemon=True, name=f"ax-swr-{key}").start()
    if old is not None:
        return old
    if wait_s is not None:
        ready.wait(wait_s)
        with _CACHE_LOCK:
            hit = _STATUS_CACHE.get(key)
        return hit[1] if hit and hit[0] >= now else {"ok": False, "code": "still_reading", "error": "还在读电脑上的窗口"}
    res = fn()
    with _CACHE_LOCK:
        if _CACHE_GEN.get(key, 0) == gen:
            _STATUS_CACHE[key] = (time.monotonic(), res)
    return res


def antigravity_status(ttl: float = 4.0) -> dict[str, Any]:
    return _own_window("antigravity", ttl)


def antigravity_action(label: str, session_id: str = "") -> dict[str, Any]:
    res = _acting("antigravity-action", "--label", label, "--session", session_id, timeout=8.0)
    invalidate("antigravity_status")
    return res


def antigravity_send(
    text: str, title: str = "", session_id: str = "", force_clear: bool = False, images: list[str] | None = None
) -> dict[str, Any]:
    res = _send_with_text_file("antigravity-send", text, title=title, session_id=session_id, force_clear=force_clear, images=images)
    invalidate("antigravity_status")
    return res
