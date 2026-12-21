"""Lazy-compiled macOS Accessibility bridge for Daily Pilot AI Hub."""

from __future__ import annotations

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

from daily_pilot.config import home_dir

_SWIFT_SRC = Path(__file__).with_name("macos_ax.swift")
_COMPILE_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_PASTE_LOCK = threading.Lock()
_STATUS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_GEN: dict[str, int] = {}
_SWR_INFLIGHT: set[str] = set()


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
    try:
        proc = subprocess.run(
            [str(bin_path), cmd, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "ax_timeout", "error": f"AX 命令超时：{cmd}"}
    raw = (proc.stdout or "").strip()
    if not raw:
        err = (proc.stderr or "").strip() or f"exit {proc.returncode}"
        return {"ok": False, "code": "ax_empty", "error": err[:240]}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"ok": False, "code": "ax_bad_json", "error": raw[:240]}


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


def _send_with_text_file(
    cmd: str,
    text: str,
    title: str = "",
    force_clear: bool = False,
    images: list[str] | None = None,
    model: str = "",
    timeout: float = 18.0,
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    fd, path = tempfile.mkstemp(prefix="dp-hub-msg-", suffix=".txt")
    img_list = [str(p) for p in (images or []) if p]
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text or "")
        args: list[str] = ["--text-file", path]
        if title:
            args += ["--title", title]
        if model:
            args += ["--model", model]
        if force_clear:
            args.append("--force-clear")
        if extra_args:
            args += list(extra_args)
        for img_path in img_list:
            args += ["--image-file", img_path]
        with _PASTE_LOCK:
            return run_ax(cmd, *args, timeout=max(timeout, 24.0) if img_list else timeout)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def list_windows() -> dict[str, Any]:
    return run_ax("windows", timeout=6.0)


def claude_status(ttl: float = 4.0, stale_ttl: float = 20.0) -> dict[str, Any]:
    return _cached_swr("claude_status", ttl, stale_ttl, lambda: run_ax("claude-status", timeout=8.0))


def claude_send(text: str, title: str = "", force_clear: bool = False, images: list[str] | None = None) -> dict[str, Any]:
    res = _send_with_text_file("claude-send", text, title=title, force_clear=force_clear, images=images)
    invalidate("claude_status")
    return res


def claude_new(text: str, images: list[str] | None = None, model: str = "") -> dict[str, Any]:
    res = _send_with_text_file("claude-new", text, images=images, model=model)
    invalidate("claude_status")
    return res


def codex_status(ttl: float = 4.0, stale_ttl: float = 20.0) -> dict[str, Any]:
    return _cached_swr("codex_status", ttl, stale_ttl, lambda: run_ax("codex-status", timeout=8.0))


def codex_send(text: str, title: str = "", force_clear: bool = False, images: list[str] | None = None) -> dict[str, Any]:
    res = _send_with_text_file("codex-send", text, title=title, force_clear=force_clear, images=images)
    invalidate("codex_status")
    return res


def codex_new(text: str, images: list[str] | None = None, model: str = "") -> dict[str, Any]:
    res = _send_with_text_file("codex-new", text, images=images, model=model)
    invalidate("codex_status")
    return res


def gemini_status(ttl: float = 4.0, stale_ttl: float = 20.0) -> dict[str, Any]:
    return _cached_swr("gemini_status", ttl, stale_ttl, lambda: run_ax("gemini-status", timeout=8.0))


def gemini_read() -> dict[str, Any]:
    return run_ax("gemini-read", timeout=10.0)


def gemini_send(text: str, force_clear: bool = False, images: list[str] | None = None) -> dict[str, Any]:
    res = _send_with_text_file("gemini-send", text, force_clear=force_clear, images=images)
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


def model_list(tool: str, live: bool = False, ttl: float = 8.0) -> dict[str, Any]:
    t = (tool or "").strip().lower()
    if live:
        with _PASTE_LOCK:
            res = run_ax("model-list", "--tool", t, "--live", timeout=14.0)
        if res.get("ok"):
            with _CACHE_LOCK:
                _STATUS_CACHE[f"model_list_live:{t}"] = (time.monotonic(), res)
        return res
    with _CACHE_LOCK:
        live_hit = _STATUS_CACHE.get(f"model_list_live:{t}")
    base = _cached(f"model_list:{t}", ttl, lambda: run_ax("model-list", "--tool", t, timeout=8.0))
    if live_hit and live_hit[1].get("models") and not base.get("models"):
        merged = dict(base)
        merged["models"] = live_hit[1]["models"]
        return merged
    return base


def model_set(tool: str, model: str) -> dict[str, Any]:
    t = (tool or "").strip().lower()
    with _PASTE_LOCK:
        res = run_ax("model-set", "--tool", t, "--model", model, timeout=14.0)
    invalidate(f"{t}_status")
    invalidate(f"model_list:{t}")
    return res


def gemini_select(title: str) -> dict[str, Any]:
    with _PASTE_LOCK:
        res = run_ax("gemini-select", "--title", title, timeout=10.0)
    invalidate("gemini_status")
    return res


def claude_stop() -> dict[str, Any]:
    with _PASTE_LOCK:
        res = run_ax("claude-stop", timeout=8.0)
    invalidate("claude_status")
    return res


def codex_stop() -> dict[str, Any]:
    with _PASTE_LOCK:
        res = run_ax("codex-stop", timeout=8.0)
    invalidate("codex_status")
    return res


def gemini_stop() -> dict[str, Any]:
    with _PASTE_LOCK:
        res = run_ax("gemini-stop", timeout=8.0)
    invalidate("gemini_status")
    return res


def _cached_swr(key: str, ttl: float, stale_ttl: float, fn) -> dict[str, Any]:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _STATUS_CACHE.get(key)
        if hit:
            age = now - hit[0]
            if age < ttl:
                return hit[1]
            if age < stale_ttl:
                if key not in _SWR_INFLIGHT:
                    _SWR_INFLIGHT.add(key)
                    gen = _CACHE_GEN.get(key, 0)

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
                                _SWR_INFLIGHT.discard(key)

                    threading.Thread(target=_refresh, daemon=True, name=f"ax-swr-{key}").start()
                return hit[1]
        gen = _CACHE_GEN.get(key, 0)
    res = fn()
    with _CACHE_LOCK:
        if _CACHE_GEN.get(key, 0) == gen:
            _STATUS_CACHE[key] = (time.monotonic(), res)
    return res


def antigravity_status(ttl: float = 4.0, stale_ttl: float = 18.0) -> dict[str, Any]:
    return _cached_swr("antigravity_status", ttl, stale_ttl, lambda: run_ax("antigravity-status", timeout=8.0))


def antigravity_stop(title: str = "") -> dict[str, Any]:
    args = ["--title", title] if title else []
    with _PASTE_LOCK:
        res = run_ax("antigravity-stop", *args, timeout=8.0)
    invalidate("antigravity_status")
    return res


def antigravity_action(label: str, title: str = "") -> dict[str, Any]:
    args = ["--label", label]
    if title:
        args += ["--title", title]
    with _PASTE_LOCK:
        res = run_ax("antigravity-action", *args, timeout=8.0)
    invalidate("antigravity_status")
    return res


def antigravity_send(
    text: str,
    title: str = "",
    force_clear: bool = False,
    images: list[str] | None = None,
    steer: bool = False,
) -> dict[str, Any]:
    res = _send_with_text_file(
        "antigravity-send",
        text=text,
        title=title,
        force_clear=force_clear,
        images=images,
        extra_args=["--steer"] if steer else None,
    )
    invalidate("antigravity_status")
    return res
