"""Lightweight HTTP+JSON server for Daily Pilot AI Command Hub.

Security model matches PcBridge.java:
- Only accepts requests from loopback, RFC1918 private LAN, link-local, or Tailscale (100.64.0.0/10).
- Every route requires `X-DailyPilot-Token` checked with constant-time comparison.
- Zero third-party dependencies (stdlib ThreadingHTTPServer).
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir, load_config, load_secrets, save_secrets
from daily_pilot.hub import ax_bridge
from daily_pilot.hub.adapters import AntigravityAdapter, ClaudeAdapter, CodexAdapter, GeminiAdapter
from daily_pilot.hub.models import (
    ATTENTION_STATUSES,
    STATUS_RUNNING,
    compact_messages,
    slice_messages,
    sort_sessions,
)

HUB_VERSION = "1.0.0"
HUB_DEFAULT_PORT = 18766
HUB_TOKEN_SECRET_KEY = "HUB_TOKEN"

_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_MAX_BODY = 256 * 1024
_MAX_UPLOAD = 12 * 1024 * 1024
_MAX_ATTACHMENTS = 4


def uploads_dir() -> Path:
    d = home_dir() / "cache" / "hub" / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cleanup_old_uploads(max_age_s: float = 7 * 86400.0, max_files: int = 100, max_bytes: int = 200 * 1024 * 1024) -> None:
    d = uploads_dir()
    cutoff = time.time() - max_age_s
    kept: list[tuple[float, int, Path]] = []
    try:
        for p in d.iterdir():
            if not p.is_file():
                continue
            try:
                st = p.stat()
                if st.st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                else:
                    kept.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    except OSError:
        return
    if len(kept) > max_files or sum(x[1] for x in kept) > max_bytes:
        kept.sort(key=lambda x: x[0])  # oldest first
        total = sum(x[1] for x in kept)
        while kept and (len(kept) > max_files or total > max_bytes):
            _, sz, old_p = kept.pop(0)
            total -= sz
            try:
                old_p.unlink(missing_ok=True)
            except OSError:
                pass


def detect_image_type(raw: bytes) -> tuple[str, str] | None:
    """Return (ext, mime) if bytes start with a valid image magic header."""
    if len(raw) >= 3 and raw[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if len(raw) >= 8 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp", "image/webp"
    if len(raw) >= 6 and raw[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    return None


_MD_FENCE_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_DECOR_RE = re.compile(r"[#*_>`~]+")


def _plain_preview(markdown: str, max_len: int = 100) -> str:
    """Strip markdown syntax into a clean single-line preview snippet for notifications."""
    s = str(markdown or "").strip()
    if not s:
        return ""
    s = _MD_FENCE_RE.sub(" [代码] ", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _MD_DECOR_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        return s[: max_len - 1].rstrip() + "…"
    return s


def is_private_or_tailscale(ip_str: str) -> bool:
    """Allow only loopback, RFC1918 private LAN, link-local, and Tailscale CGNAT."""
    raw = (ip_str or "").strip()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_private:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _TAILSCALE_NET:
        return True
    return False


def get_or_create_hub_token(explicit: str | None = None) -> str:
    if explicit and explicit.strip():
        tok = explicit.strip()
        save_secrets({HUB_TOKEN_SECRET_KEY: tok})
        return tok
    sec = load_secrets()
    existing = str(sec.get(HUB_TOKEN_SECRET_KEY, "")).strip()
    if len(existing) >= 16:
        return existing
    tok = secrets.token_hex(24)
    save_secrets({HUB_TOKEN_SECRET_KEY: tok})
    return tok


def rotate_hub_token() -> str:
    """Atomically generate and persist a fresh 48-char hex Hub token."""
    tok = secrets.token_hex(24)
    save_secrets({HUB_TOKEN_SECRET_KEY: tok})
    return tok


def _tls_paths() -> tuple[Path, Path]:
    d = home_dir() / "tls"
    d.mkdir(parents=True, exist_ok=True)
    return d / "hub_tls.pem", d / "hub_tls.key"


def _cert_uses_explicit_ec_params(openssl: str, cert_path: Path) -> bool:
    """Detect legacy explicit EC parameters (rejected by Android BoringSSL)."""
    try:
        proc = subprocess.run(
            [openssl, "x509", "-in", str(cert_path), "-text", "-noout"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0 and "Field Type:" in (proc.stdout or "")
    except Exception:
        return False


def ensure_hub_tls_cert() -> tuple[Path, Path, str] | None:
    """Ensure a self-signed TLS certificate exists for dual-mode Hub TLS and return (cert, key, sha256_hex)."""
    cert_path, key_path = _tls_paths()
    openssl = shutil.which("openssl")
    need_gen = not (cert_path.is_file() and key_path.is_file())
    if not need_gen and openssl and _cert_uses_explicit_ec_params(openssl, cert_path):
        need_gen = True
    if need_gen:
        if not openssl:
            return None
        try:
            proc = subprocess.run(
                [
                    openssl, "req", "-x509", "-newkey", "ec",
                    "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-pkeyopt", "ec_param_enc:named_curve",
                    "-nodes", "-days", "3650",
                    "-subj", "/CN=DailyPilotHub",
                    "-keyout", str(key_path),
                    "-out", str(cert_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
                # Fallback for LibreSSL versions that reject ec_param_enc: generate key via ecparam -name prime256v1
                proc2 = subprocess.run(
                    [openssl, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key_path)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc2.returncode != 0:
                    return None
                proc3 = subprocess.run(
                    [
                        openssl, "req", "-x509", "-new",
                        "-key", str(key_path),
                        "-sha256", "-days", "3650",
                        "-subj", "/CN=DailyPilotHub",
                        "-out", str(cert_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc3.returncode != 0 or not cert_path.is_file():
                    return None
            try:
                os.chmod(key_path, 0o600)
                os.chmod(cert_path, 0o644)
            except OSError:
                pass
        except Exception:
            return None
    if not openssl:
        return None
    try:
        fp = subprocess.run(
            [openssl, "x509", "-in", str(cert_path), "-outform", "DER"],
            capture_output=True,
            timeout=10,
        )
        if fp.returncode != 0 or not fp.stdout:
            return None
        sha_hex = hashlib.sha256(fp.stdout).hexdigest().upper()
        return cert_path, key_path, sha_hex
    except Exception:
        return None


def get_hub_cert_sha256() -> str:
    info = ensure_hub_tls_cert()
    return info[2] if info else ""


class _AuthRateLimiter:
    """Thread-safe per-IP auth failure backoff (5 failures / 60s -> 30s -> 60s -> 300s block)."""

    def __init__(self, max_fails: int = 5, window_s: float = 60.0) -> None:
        self._lock = threading.Lock()
        self._max_fails = max_fails
        self._window_s = window_s
        self._fails: dict[str, list[float]] = {}
        self._blocked_until: dict[str, tuple[float, int]] = {}

    def check_blocked(self, ip: str) -> int:
        now = time.monotonic()
        with self._lock:
            entry = self._blocked_until.get(ip)
            if not entry:
                return 0
            until, _ = entry
            if now < until:
                return max(1, int(until - now))
            return 0

    def record_failure(self, ip: str) -> int:
        now = time.monotonic()
        with self._lock:
            hist = [t for t in self._fails.get(ip, []) if now - t < self._window_s]
            hist.append(now)
            self._fails[ip] = hist
            if len(hist) >= self._max_fails:
                prev_strikes = (self._blocked_until.get(ip) or (0.0, 0))[1]
                strikes = prev_strikes + 1
                cooldown = 30 if strikes == 1 else (60 if strikes == 2 else 300)
                self._blocked_until[ip] = (now + cooldown, strikes)
                self._fails[ip] = []
                return cooldown
            return 0

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
            self._blocked_until.pop(ip, None)


def capture_peek_jpeg(max_width: int = 1080, quality: int = 72) -> tuple[bytes | None, dict[str, Any]]:
    """Capture a single static desktop frame as a compressed JPEG.

    Returns (jpeg_bytes, meta). Never bypasses OS permissions.
    """
    max_width = max(480, min(1920, int(max_width)))
    quality = max(35, min(92, int(quality)))
    sys_name = platform.system()

    if sys_name == "Darwin":
        fd, raw_path = tempfile.mkstemp(prefix="dp-peek-", suffix=".jpg")
        os.close(fd)
        fd2, out_path = tempfile.mkstemp(prefix="dp-peek-s-", suffix=".jpg")
        os.close(fd2)
        try:
            t0 = time.monotonic()
            proc = subprocess.run(
                ["screencapture", "-x", "-t", "jpg", raw_path],
                capture_output=True,
                text=True,
                timeout=6,
            )
            if proc.returncode != 0 or not Path(raw_path).is_file() or Path(raw_path).stat().st_size == 0:
                err = (proc.stderr or proc.stdout or "").strip()
                return None, {
                    "ok": False,
                    "code": "screen_permission_required",
                    "error": err or "当前宿主进程没有屏幕录制权限，已自动改用 OpenUU 单帧抓取",
                }
            # Resize & recompress via built-in macOS sips
            sips_cmd = [
                "sips",
                "-s", "format", "jpeg",
                "-s", "formatOptions", str(quality),
                "-Z", str(max_width),
                raw_path,
                "--out", out_path,
            ]
            sproc = subprocess.run(sips_cmd, capture_output=True, text=True, timeout=6)
            src = Path(out_path) if (sproc.returncode == 0 and Path(out_path).is_file() and Path(out_path).stat().st_size > 0) else Path(raw_path)
            data = src.read_bytes()
            ms = int((time.monotonic() - t0) * 1000)
            return data, {"ok": True, "source": "http_screencapture", "ms": ms, "bytes": len(data)}
        except subprocess.TimeoutExpired:
            return None, {"ok": False, "code": "peek_timeout", "error": "静图抓取超时"}
        except Exception as exc:
            return None, {"ok": False, "code": "peek_failed", "error": str(exc)}
        finally:
            for p in (raw_path, out_path):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    return None, {
        "ok": False,
        "code": "screen_permission_required",
        "error": f"{sys_name} 暂未启用直接截图，将使用 OpenUU 单帧抓取",
    }


def _host_display_name() -> str:
    cfg = load_config()
    name = str((cfg.get("pc_remote") or {}).get("host_name") or "").strip()
    if name:
        return name
    if platform.system() == "Darwin":
        try:
            p = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=3)
            cn = (p.stdout or "").strip()
            if cn:
                return cn
        except Exception:
            pass
    import socket

    return socket.gethostname() or "My PC"


class HubService:
    """Thread-safe coordinator over the desktop AI adapters and queued sends."""

    def __init__(self, adapters: dict[str, Any] | None = None, token: str = "") -> None:
        self.token = token
        self.started_at = time.time()
        self.host_name = _host_display_name()
        self.adapters: dict[str, Any] = adapters if adapters is not None else {
            "antigravity": AntigravityAdapter(),
            "claude": ClaudeAdapter(),
            "codex": CodexAdapter(),
            "gemini": GeminiAdapter(),
        }
        self._sessions_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._tool_cache: dict[str, tuple[float, list[dict[str, Any]], dict[str, Any]]] = {}
        self._last_client_ts: float = 0.0
        self._cache_lock = threading.Lock()
        self._queue_lock = threading.Lock()
        self._queue: list[dict[str, Any]] = []
        self._inflight_sends: set[tuple[str, str]] = set()
        self._stop_evt = threading.Event()
        self._worker: threading.Thread | None = None
        self._warmer: threading.Thread | None = None
        self._peek_probe_cache: tuple[float, bool] = (0.0, False)
        self.auth_limiter = _AuthRateLimiter()
        self.cert_sha256: str = ""

    def touch_activity(self) -> None:
        self._last_client_ts = time.monotonic()

    def start_worker(self) -> None:
        self._stop_evt.clear()
        if not (self._worker and self._worker.is_alive()):
            self._worker = threading.Thread(target=self._queue_loop, name="dp-hub-queue", daemon=True)
            self._worker.start()
        if not (self._warmer and self._warmer.is_alive()):
            self._warmer = threading.Thread(target=self._warmer_loop, name="dp-hub-warmer", daemon=True)
            self._warmer.start()

    def stop_worker(self) -> None:
        self._stop_evt.set()

    def _warm_once(self) -> None:
        collected: list[dict[str, Any]] = []
        tools_status: dict[str, Any] = {}
        now = time.monotonic()
        with ThreadPoolExecutor(max_workers=max(1, len(self.adapters))) as ex:
            futs = {
                ex.submit(ad.list_sessions, 35 if name != "gemini" else 15): name
                for name, ad in self.adapters.items()
            }
            for fut in as_completed(futs):
                name = futs[fut]
                try:
                    rows = sort_sessions(fut.result() or [])
                    st = {"ok": True, "count": len(rows)}
                    collected.extend(rows)
                    tools_status[name] = st
                    with self._cache_lock:
                        self._tool_cache[name] = (now, rows, st)
                except Exception as exc:
                    st = {"ok": False, "count": 0, "error": str(exc)[:120]}
                    tools_status[name] = st
        all_sessions = sort_sessions(collected)
        with self._cache_lock:
            self._sessions_cache = (now, {"all_sessions": all_sessions, "tools_status": tools_status})

    def _warmer_loop(self) -> None:
        # Initial warm pass so the phone's first open hits RAM immediately
        try:
            self._warm_once()
        except Exception:
            pass
        while not self._stop_evt.wait(8.0):
            if self._last_client_ts <= 0.0 or (time.monotonic() - self._last_client_ts) >= 90.0:
                continue
            try:
                self._warm_once()
            except Exception:
                pass

    def _queue_loop(self) -> None:
        while True:
            with self._queue_lock:
                keys: list[tuple[str, str]] = []
                seen: set[tuple[str, str]] = set()
                for item in self._queue:
                    k = (item["tool"], item["session_id"])
                    if k not in seen:
                        seen.add(k)
                        keys.append(k)
            if self._stop_evt.wait(0.8 if keys else 2.2):
                break
            if not keys:
                continue
            # Probe busy status WITHOUT holding _queue_lock so edit/cancel/send_now stay instant
            idle_keys: set[tuple[str, str]] = set()
            for tool, sid in keys:
                with self._queue_lock:
                    if (tool, sid) in self._inflight_sends:
                        continue
                adapter = self.adapters.get(tool)
                busy_fn = getattr(adapter, "is_busy", None)
                try:
                    busy = bool(busy_fn(sid)) if busy_fn else False
                except Exception:
                    busy = False
                if not busy:
                    idle_keys.add((tool, sid))
            if not idle_keys:
                continue
            # Pop at most 1 head item per idle session so queued messages send strictly one-by-one
            due: list[dict[str, Any]] = []
            popped_keys: set[tuple[str, str]] = set()
            with self._queue_lock:
                remaining: list[dict[str, Any]] = []
                for item in self._queue:
                    k = (item["tool"], item["session_id"])
                    if k in idle_keys and k not in popped_keys and k not in self._inflight_sends:
                        popped_keys.add(k)
                        self._inflight_sends.add(k)
                        due.append(item)
                    else:
                        remaining.append(item)
                self._queue = remaining
            non_retryable = {"draft_protected", "unknown_tool", "invalid_attachment", "empty_text"}
            for item in due:
                k = (item["tool"], item["session_id"])
                adapter = self.adapters.get(item["tool"])
                if not adapter:
                    with self._queue_lock:
                        self._inflight_sends.discard(k)
                    continue
                res: dict[str, Any] = {"ok": False, "code": "exception"}
                try:
                    res = adapter.send_message(
                        session_id=item["session_id"],
                        text=item["text"],
                        title=item.get("title", ""),
                        force_clear=bool(item.get("force_clear")),
                        attachments=item.get("attachments") or None,
                    )
                    if res.get("ok"):
                        self.invalidate_sessions(item["tool"])
                except Exception:
                    res = {"ok": False, "code": "exception"}
                finally:
                    with self._queue_lock:
                        self._inflight_sends.discard(k)
                        if not res.get("ok") and str(res.get("code") or "") not in non_retryable:
                            retries = int(item.get("_retries") or 0)
                            if retries < 2:
                                item["_retries"] = retries + 1
                                self._queue.insert(0, item)

    def queued_count(self, tool: str, session_id: str) -> int:
        with self._queue_lock:
            return sum(1 for x in self._queue if x["tool"] == tool and x["session_id"] == session_id)

    def has_pending_send(self, tool: str, session_id: str) -> tuple[bool, int]:
        with self._queue_lock:
            q_cnt = sum(1 for x in self._queue if x["tool"] == tool and x["session_id"] == session_id)
            inflight = (tool, session_id) in self._inflight_sends
            return (q_cnt > 0 or inflight), (q_cnt if q_cnt > 0 else (1 if inflight else 0))

    def list_queued(self, tool: str, session_id: str) -> list[dict[str, Any]]:
        """Return sanitized queued items for UI (never exposes host file paths)."""
        with self._queue_lock:
            return [
                {
                    "id": x["id"],
                    "text": x["text"],
                    "attachment_count": int(x.get("attachment_count") or len(x.get("attachments") or [])),
                    "queued_at": int(x.get("queued_at") or 0),
                }
                for x in self._queue
                if x["tool"] == tool and x["session_id"] == session_id
            ]

    def invalidate_sessions(self, tool: str | None = None) -> None:
        with self._cache_lock:
            self._sessions_cache = (0.0, {})
            if tool:
                self._tool_cache.pop(tool, None)
            else:
                self._tool_cache.clear()

    def _peek_available(self) -> bool:
        now = time.monotonic()
        if self._peek_probe_cache[0] and now - self._peek_probe_cache[0] < 60.0:
            return self._peek_probe_cache[1]
        data, _ = capture_peek_jpeg(max_width=480, quality=40)
        ok = data is not None and len(data) > 0
        self._peek_probe_cache = (now, ok)
        return ok

    def ping(self) -> dict[str, Any]:
        tools_info = []
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {ex.submit(ad.detect): name for name, ad in self.adapters.items()}
            for fut in as_completed(futs):
                name = futs[fut]
                try:
                    tools_info.append(fut.result())
                except Exception as exc:
                    tools_info.append({"tool": name, "installed": False, "running": False, "can_send": False, "error": str(exc)})
        tools_info.sort(key=lambda x: ["claude", "antigravity", "codex", "gemini"].index(x["tool"]) if x["tool"] in ["claude", "antigravity", "codex", "gemini"] else 99)
        return {
            "ok": True,
            "version": HUB_VERSION,
            "host_name": self.host_name,
            "os": platform.system().lower(),
            "tools": tools_info,
            "peek_available": self._peek_available() if platform.system() == "Darwin" else False,
            "cert_sha256": self.cert_sha256,
            "uptime_s": int(time.time() - self.started_at),
        }

    def rotate_token(self) -> dict[str, Any]:
        new_tok = rotate_hub_token()
        self.token = new_tok
        return {"ok": True, "new_token": new_tok, "cert_sha256": self.cert_sha256}

    def list_sessions(self, tool: str = "", query: str = "", only_attention: bool = False, limit: int = 50, fresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        # Fast single-tool path (served from RAM hot-cache when warm, <3ms)
        if tool and tool in self.adapters and not only_attention:
            cached_hit = None
            if not fresh:
                with self._cache_lock:
                    tc = self._tool_cache.get(tool)
                    if tc and (now - tc[0]) < 4.0:
                        cached_hit = tc
            if cached_hit is not None:
                rows = list(cached_hit[1])
                tools_status = {tool: cached_hit[2]}
            else:
                try:
                    rows = sort_sessions(self.adapters[tool].list_sessions(max(limit, 35)) or [])
                    st = {"ok": True, "count": len(rows)}
                    tools_status = {tool: st}
                    with self._cache_lock:
                        self._tool_cache[tool] = (now, rows, st)
                except Exception as exc:
                    rows = []
                    tools_status = {tool: {"ok": False, "count": 0, "error": str(exc)[:120]}}
            if query:
                q = query.strip().lower()
                rows = [
                    s for s in rows
                    if q in str(s.get("title") or "").lower()
                    or q in str(s.get("last_preview") or "").lower()
                    or q in str(s.get("project") or "").lower()
                ]
            return {
                "ok": True,
                "host_name": self.host_name,
                "sessions": rows[: max(1, min(100, limit))],
                "counts": {tool: len(rows)},
                "tools_status": tools_status,
            }

        with self._cache_lock:
            cached_at, cached_payload = self._sessions_cache
        if not fresh and cached_payload and now - cached_at < 3.5:
            all_sessions = list(cached_payload["all_sessions"])
            tools_status = cached_payload["tools_status"]
        else:
            collected: list[dict[str, Any]] = []
            tools_status: dict[str, Any] = {}
            per_tool_limit = 25
            with ThreadPoolExecutor(max_workers=max(1, len(self.adapters))) as ex:
                futs = {
                    ex.submit(ad.list_sessions, per_tool_limit if name != "gemini" else 12): name
                    for name, ad in self.adapters.items()
                }
                for fut in as_completed(futs):
                    name = futs[fut]
                    try:
                        rows = sort_sessions(fut.result() or [])
                        collected.extend(rows)
                        st = {"ok": True, "count": len(rows)}
                        tools_status[name] = st
                        with self._cache_lock:
                            self._tool_cache[name] = (now, rows, st)
                    except Exception as exc:
                        tools_status[name] = {"ok": False, "count": 0, "error": str(exc)[:120]}
            all_sessions = sort_sessions(collected)
            with self._cache_lock:
                self._sessions_cache = (now, {"all_sessions": all_sessions, "tools_status": tools_status})

        counts = {
            "all": len(all_sessions),
            "attention": sum(1 for s in all_sessions if s.get("attention") or s.get("status") in ATTENTION_STATUSES or s.get("unread")),
            "claude": sum(1 for s in all_sessions if s.get("tool") == "claude"),
            "antigravity": sum(1 for s in all_sessions if s.get("tool") == "antigravity"),
            "codex": sum(1 for s in all_sessions if s.get("tool") == "codex"),
            "gemini": sum(1 for s in all_sessions if s.get("tool") == "gemini"),
        }

        filtered = all_sessions
        if tool and tool in self.adapters:
            filtered = [s for s in filtered if s.get("tool") == tool]
        if only_attention:
            filtered = [s for s in filtered if s.get("attention") or s.get("status") in ATTENTION_STATUSES or s.get("unread")]
        if query:
            q = query.strip().lower()
            filtered = [
                s for s in filtered
                if q in str(s.get("title") or "").lower()
                or q in str(s.get("last_preview") or "").lower()
                or q in str(s.get("tool_label") or "").lower()
                or q in str(s.get("subtitle") or "").lower()
            ]
        return {
            "ok": True,
            "host_name": self.host_name,
            "sessions": filtered[: max(1, min(100, limit))],
            "counts": counts,
            "tools_status": tools_status,
            "peek_available": self._peek_probe_cache[1] if self._peek_probe_cache[0] else None,
        }

    def read_session(
        self,
        tool: str,
        session_id: str,
        limit: int = 40,
        after_seq: int = 0,
        from_seq: int = 0,
        before_seq: int = 0,
        compact: bool = False,
    ) -> dict[str, Any]:
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "error": f"未知的 AI 工具：{tool}"}
        eff_limit = max(1, min(300, limit))
        eff_after = max(0, after_seq)
        eff_from = max(0, from_seq)
        eff_before = max(0, before_seq)
        try:
            res = adapter.read_session(
                session_id=session_id,
                limit=eff_limit,
                after_seq=eff_after,
                from_seq=eff_from,
                before_seq=eff_before,
            )
        except TypeError:
            res = adapter.read_session(session_id=session_id, limit=eff_limit, after_seq=eff_after)
            if res.get("ok") and (eff_from > 0 or eff_before > 0):
                sliced, meta = slice_messages(
                    list(res.get("messages") or []),
                    limit=eff_limit,
                    after_seq=eff_after,
                    from_seq=eff_from,
                    before_seq=eff_before,
                )
                res = dict(res)
                res["messages"] = sliced
                res.update(meta)
        if res.get("ok"):
            res = dict(res)
            msgs = list(res.get("messages") or [])
            if compact:
                res["messages"] = compact_messages(msgs, keep_full_tail=0 if eff_before > 0 else 1)
                res["compact"] = True
            else:
                res["messages"] = msgs
            qitems = self.list_queued(tool, session_id)
            res["queued_items"] = qitems
            res["queued_count"] = len(qitems)
            res["can_stop"] = callable(getattr(adapter, "stop_session", None))
        return res

    def read_step(
        self,
        tool: str,
        session_id: str,
        seq: int,
        step_idx: int = -1,
        kind: str = "step",
    ) -> dict[str, Any]:
        if seq <= 0:
            return {"ok": False, "error": "无效的消息序号"}
        res = self.read_session(tool, session_id, limit=1, before_seq=seq + 1, compact=False)
        if not res.get("ok"):
            return res
        target = None
        for m in res.get("messages") or []:
            if int(m.get("seq") or 0) == seq:
                target = m
                break
        if target is None:
            res_all = self.read_session(tool, session_id, limit=300, compact=False)
            for m in res_all.get("messages") or []:
                if int(m.get("seq") or 0) == seq:
                    target = m
                    break
        if target is None:
            return {"ok": False, "error": "未找到对应的消息"}
        if kind == "thinking":
            return {
                "ok": True,
                "tool": tool,
                "session_id": session_id,
                "seq": seq,
                "kind": "thinking",
                "thinking": str(target.get("thinking") or ""),
            }
        steps = target.get("steps") or []
        if step_idx < 0 or step_idx >= len(steps):
            return {"ok": False, "error": "未找到对应的步骤"}
        st = steps[step_idx] or {}
        out: dict[str, Any] = {
            "ok": True,
            "tool": tool,
            "session_id": session_id,
            "seq": seq,
            "step": step_idx,
            "kind": "step",
        }
        for k in ("tool", "summary", "detail", "output", "diff", "file_path", "added", "removed", "exit_code", "is_error"):
            if k in st:
                out[k] = st[k]
        return out

    @staticmethod
    def _pick_default_session(rows: list[dict[str, Any]], want_id: str = "") -> dict[str, Any] | None:
        if not rows:
            return None
        if want_id:
            for r in rows:
                if str(r.get("id") or "") == want_id:
                    return r
        for r in rows:
            if str(r.get("status") or "") == STATUS_RUNNING:
                return r
        return max(rows, key=lambda x: int(x.get("updated_ms") or 0))

    def _summarize_tool_states(self, rows_by_tool: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
        states: dict[str, str] = {k: "idle" for k in self.adapters}
        for t, rows in rows_by_tool.items():
            if t not in states:
                continue
            for s in rows:
                st = str(s.get("status") or "idle")
                prev = states[t]
                if st == STATUS_RUNNING:
                    states[t] = "running"
                elif st == "error" and prev != "running":
                    states[t] = "error"
                elif st == "waiting_user" and prev not in ("running", "error"):
                    states[t] = "waiting_user"
        return states

    def bootstrap(self, tool: str, session_id: str = "", limit: int = 18, fresh: bool = False, compact: bool = False) -> dict[str, Any]:
        """Single round-trip load: returns sessions list, default/selected detail, and 4-AI status dots."""
        t = (tool or "").strip().lower()
        if t not in self.adapters:
            return {"ok": False, "error": f"未知的 AI 工具：{t}"}
        s_res = self.list_sessions(tool=t, limit=35, fresh=fresh)
        rows = s_res.get("sessions") or []
        picked = self._pick_default_session(rows, session_id)
        active_id = str(picked.get("id") or "") if picked else ""
        detail: dict[str, Any] | None = None
        if active_id:
            detail = self.read_session(t, active_id, limit=max(1, min(120, limit)), compact=compact)
        # Pull cached status dots for all 4 tools without triggering foreground AX waits
        rows_by_tool: dict[str, list[dict[str, Any]]] = {t: rows}
        with self._cache_lock:
            for k, tc in self._tool_cache.items():
                if k != t:
                    rows_by_tool[k] = tc[1]
        return {
            "ok": True,
            "tool": t,
            "host_name": self.host_name,
            "sessions": rows,
            "active_id": active_id,
            "detail": detail,
            "tools_status": self._summarize_tool_states(rows_by_tool),
            "cert_sha256": self.cert_sha256,
        }

    def prefetch_all(self, limit: int = 12, exclude: str = "", headers_only: bool = False, compact: bool = True) -> dict[str, Any]:
        """One-shot gzipped warm-up of AI apps' sessions and optional compact conversation tails."""
        lim = max(1, min(30, int(limit)))
        excl = (exclude or "").strip().lower()
        tools_out: dict[str, Any] = {}
        rows_by_tool: dict[str, list[dict[str, Any]]] = {}

        targets = [name for name in self.adapters if name != excl]

        def _load_one(name: str) -> tuple[str, list[dict[str, Any]], str, dict[str, Any] | None]:
            s_res = self.list_sessions(tool=name, limit=25)
            rows = s_res.get("sessions") or []
            picked = self._pick_default_session(rows)
            aid = str(picked.get("id") or "") if picked else ""
            detail = None
            if aid and not headers_only:
                detail = self.read_session(name, aid, limit=lim, compact=compact)
            return name, rows, aid, detail

        if targets:
            with ThreadPoolExecutor(max_workers=max(1, len(targets))) as ex:
                futs = [ex.submit(_load_one, name) for name in targets]
                for fut in as_completed(futs):
                    try:
                        name, rows, aid, detail = fut.result()
                        rows_by_tool[name] = rows
                        tools_out[name] = {
                            "sessions": rows,
                            "active_id": aid,
                            "detail": detail if (detail and detail.get("ok")) else None,
                        }
                    except Exception:
                        pass

        if excl:
            with self._cache_lock:
                tc = self._tool_cache.get(excl)
                if tc:
                    rows_by_tool[excl] = tc[1]

        return {
            "ok": True,
            "host_name": self.host_name,
            "tools": tools_out,
            "tools_status": self._summarize_tool_states(rows_by_tool),
            "cert_sha256": self.cert_sha256,
        }

    def tools_status_summary(self) -> dict[str, Any]:
        """Lightweight status-dot summary (<200B) for the 4 desktop AI apps."""
        res = self.list_sessions(limit=80)
        states: dict[str, str] = {k: "idle" for k in self.adapters}
        for s in res.get("sessions") or []:
            t = str(s.get("tool") or "")
            if t not in states:
                continue
            st = str(s.get("status") or "idle")
            prev = states[t]
            if st == STATUS_RUNNING:
                states[t] = "running"
            elif st == "error" and prev != "running":
                states[t] = "error"
            elif st == "waiting_user" and prev not in ("running", "error"):
                states[t] = "waiting_user"
        return {"ok": True, "tools": states}

    def save_upload(self, raw: bytes) -> dict[str, Any]:
        if not raw:
            return {"ok": False, "code": "empty_upload", "error": "图片内容为空"}
        if len(raw) > _MAX_UPLOAD:
            return {"ok": False, "code": "upload_too_large", "error": "图片超过 12MB 上限"}
        kind = detect_image_type(raw)
        if not kind:
            return {"ok": False, "code": "unsupported_image", "error": "仅支持 JPG / PNG / WebP / GIF 图片"}
        ext, mime = kind
        _cleanup_old_uploads()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fname = f"{stamp}-{secrets.token_hex(4)}.{ext}"
        dest = uploads_dir() / fname
        dest.write_bytes(raw)
        return {
            "ok": True,
            "attachment_id": fname,
            "filename": fname,
            "bytes": len(raw),
            "mime": mime,
        }

    def resolve_attachments(self, ids: Any) -> tuple[list[str], str | None]:
        if not ids:
            return [], None
        if not isinstance(ids, list):
            return [], "attachment_ids 必须是列表"
        if len(ids) > _MAX_ATTACHMENTS:
            return [], f"单条消息最多附带 {_MAX_ATTACHMENTS} 张图片"
        root = uploads_dir().resolve()
        paths: list[str] = []
        for raw_id in ids:
            aid = str(raw_id or "").strip()
            if not aid or "/" in aid or "\\" in aid or ".." in aid or aid.startswith("."):
                return [], f"非法的附件 ID：{aid}"
            p = (root / aid).resolve()
            if p.parent != root or not p.is_file():
                return [], f"附件不存在或已过期：{aid}"
            paths.append(str(p))
        return paths, None

    def _wait_until_idle(self, adapter: Any, session_id: str, max_wait_s: float = 2.4) -> bool:
        busy_fn = getattr(adapter, "is_busy", None)
        if not callable(busy_fn):
            time.sleep(0.45)
            return True
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            time.sleep(0.18)
            try:
                if not busy_fn(session_id):
                    return True
            except Exception:
                return True
        return False

    def _stop_and_wait(self, adapter: Any, session_id: str, title: str = "") -> dict[str, Any]:
        stop_fn = getattr(adapter, "stop_session", None)
        if not callable(stop_fn):
            return {"ok": False, "code": "unsupported", "error": "该工具暂不支持远程中断"}
        try:
            res = stop_fn(session_id, title=title)
        except TypeError:
            res = stop_fn(session_id)
        if res.get("ok"):
            self._wait_until_idle(adapter, session_id, max_wait_s=2.4)
        return res

    def _enqueue_item(
        self,
        tool: str,
        session_id: str,
        title: str,
        text: str,
        force_clear: bool,
        attachments: list[str],
    ) -> dict[str, Any]:
        qid = secrets.token_hex(4)
        item = {
            "id": qid,
            "tool": tool,
            "session_id": session_id,
            "title": title,
            "text": text,
            "force_clear": force_clear,
            "attachments": attachments,
            "attachment_count": len(attachments),
            "queued_at": int(time.time() * 1000),
        }
        with self._queue_lock:
            self._queue.append(item)
        qitems = self.list_queued(tool, session_id)
        return {
            "ok": True,
            "queued": True,
            "queue_id": qid,
            "transport": f"{tool}_queued",
            "queued_items": qitems,
            "queued_count": len(qitems),
            "message": "已加入发送队列，当前回合完成后自动发送",
        }

    def send_message(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        session_id = str(body.get("session_id") or "").strip()
        title = str(body.get("title") or "").strip()
        text = str(body.get("text") or "").strip()
        mode = str(body.get("mode") or "").strip().lower()
        queue_if_busy = bool(body.get("queue_if_busy"))
        force_clear = bool(body.get("force_clear"))
        attachments, att_err = self.resolve_attachments(body.get("attachment_ids"))
        if att_err:
            return {"ok": False, "code": "invalid_attachment", "error": att_err}

        if not text and not attachments:
            return {"ok": False, "code": "empty_text", "error": "消息内容和图片不能同时为空"}
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}

        if mode == "queue":
            return self._enqueue_item(tool, session_id, title, text, force_clear, attachments)

        is_busy = False
        need_busy_check = (mode in ("", "auto") and queue_if_busy) or mode == "interrupt"
        if need_busy_check and hasattr(adapter, "is_busy"):
            try:
                is_busy = bool(adapter.is_busy(session_id))
            except Exception:
                is_busy = False

        if mode in ("", "auto") and queue_if_busy and is_busy:
            return self._enqueue_item(tool, session_id, title, text, force_clear, attachments)

        interrupted = False
        if mode == "interrupt" and is_busy:
            stop_res = self._stop_and_wait(adapter, session_id, title=title)
            if not stop_res.get("ok"):
                return {
                    "ok": False,
                    "code": stop_res.get("code", "interrupt_failed"),
                    "error": stop_res.get("error") or "无法中断当前回合，可改为「排队发送」",
                }
            interrupted = True

        auto_mentions = bool(body.get("auto_mentions"))
        k = (tool, session_id)
        with self._queue_lock:
            self._inflight_sends.add(k)
        try:
            try:
                res = adapter.send_message(
                    session_id=session_id,
                    text=text,
                    title=title,
                    force_clear=force_clear,
                    attachments=attachments or None,
                    auto_mentions=auto_mentions,
                )
            except TypeError:
                res = adapter.send_message(
                    session_id=session_id,
                    text=text,
                    title=title,
                    force_clear=force_clear,
                    attachments=attachments or None,
                )
        finally:
            with self._queue_lock:
                self._inflight_sends.discard(k)
        if res.get("ok"):
            self.invalidate_sessions(tool)
            if interrupted:
                res["interrupted"] = True
        return res

    def queue_action(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        session_id = str(body.get("session_id") or "").strip()
        title = str(body.get("title") or "").strip()
        queue_id = str(body.get("queue_id") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if action not in ("cancel", "send_now"):
            return {"ok": False, "code": "bad_action", "error": f"不支持的队列操作：{action}"}
        if not queue_id:
            return {"ok": False, "code": "missing_queue_id", "error": "缺少 queue_id"}

        removed: dict[str, Any] | None = None
        with self._queue_lock:
            for idx, it in enumerate(self._queue):
                if it["id"] == queue_id and (not tool or it["tool"] == tool) and (not session_id or it["session_id"] == session_id):
                    removed = self._queue.pop(idx)
                    break
        if not removed:
            return {"ok": False, "code": "queue_item_not_found", "error": "该排队消息已发送或已取消"}

        t = removed["tool"]
        sid = removed["session_id"]
        if action == "cancel":
            qitems = self.list_queued(t, sid)
            return {
                "ok": True,
                "action": "cancel",
                "cancelled_text": removed["text"],
                "queued_items": qitems,
                "queued_count": len(qitems),
            }

        # send_now: interrupt if busy, then deliver immediately; re-queue at head on failure so nothing is lost
        adapter = self.adapters.get(t)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{t}"}
        is_busy = False
        if hasattr(adapter, "is_busy"):
            try:
                is_busy = bool(adapter.is_busy(sid))
            except Exception:
                is_busy = False
        if is_busy:
            self._stop_and_wait(adapter, sid, title=title or removed.get("title", ""))

        res = adapter.send_message(
            session_id=sid,
            text=removed["text"],
            title=title or removed.get("title", ""),
            force_clear=bool(removed.get("force_clear")),
            attachments=removed.get("attachments") or None,
        )
        if not res.get("ok"):
            with self._queue_lock:
                self._queue.insert(0, removed)
            qitems = self.list_queued(t, sid)
            return {
                "ok": False,
                "code": res.get("code", "send_now_failed"),
                "error": res.get("error") or "插队发送失败，消息已保留在队列中",
                "queued_items": qitems,
                "queued_count": len(qitems),
            }
        self.invalidate_sessions(t)
        qitems = self.list_queued(t, sid)
        res["action"] = "send_now"
        res["interrupted"] = is_busy
        res["queued_items"] = qitems
        res["queued_count"] = len(qitems)
        return res

    def desktop_action(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        session_id = str(body.get("session_id") or "").strip()
        title = str(body.get("title") or "").strip()
        label = str(body.get("label") or "").strip()
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}
        act_fn = getattr(adapter, "desktop_action", None)
        if not callable(act_fn):
            return {"ok": False, "code": "unsupported", "error": f"{tool} 暂不支持桌面按钮直控"}
        res = act_fn(session_id, label, title=title)
        if res.get("ok"):
            self.invalidate_sessions(tool)
        return res

    def list_models(self, tool: str, live: bool = False) -> dict[str, Any]:
        t = (tool or "").strip().lower()
        adapter = self.adapters.get(t)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{t}"}
        fn = getattr(adapter, "list_models", None)
        if not callable(fn):
            return {"ok": True, "tool": t, "current_model": "", "models": []}
        try:
            return fn(live=live)
        except TypeError:
            return fn()

    def set_mode(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        mode = str(body.get("mode") or "").strip().lower()
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}
        fn = getattr(adapter, "set_mode", None)
        if not callable(fn):
            return {"ok": False, "code": "unsupported", "error": f"{tool} 暂不支持模式切换"}
        res = fn(mode)
        if res.get("ok"):
            self.invalidate_sessions(tool)
        return res

    def create_session(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        title = str(body.get("title") or "").strip()
        text = str(body.get("text") or "").strip()
        model = str(body.get("model") or "").strip()
        mode = str(body.get("mode") or "").strip().lower()
        auto_mentions = True if "auto_mentions" not in body else bool(body.get("auto_mentions"))
        attachments, att_err = self.resolve_attachments(body.get("attachment_ids"))
        if att_err:
            return {"ok": False, "code": "invalid_attachment", "error": att_err}
        if not text and not attachments:
            return {"ok": False, "code": "empty_text", "error": "首条消息和图片不能同时为空"}
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}
        try:
            res = adapter.create_session(
                text=text,
                title=title,
                attachments=attachments or None,
                model=model,
                mode=mode,
                auto_mentions=auto_mentions,
            )
        except TypeError:
            try:
                res = adapter.create_session(
                    text=text,
                    title=title,
                    attachments=attachments or None,
                    model=model,
                    mode=mode,
                )
            except TypeError:
                res = adapter.create_session(text=text, title=title, attachments=attachments or None)
        if res.get("ok"):
            self.invalidate_sessions(tool)
        return res

    def stop_session(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        session_id = str(body.get("session_id") or "").strip()
        title = str(body.get("title") or "").strip()
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}
        stop_fn = getattr(adapter, "stop_session", None)
        if not stop_fn:
            return {"ok": False, "code": "unsupported", "error": f"{tool} 暂不支持远程停止"}
        try:
            res = stop_fn(session_id, title=title)
        except TypeError:
            res = stop_fn(session_id)
        if res.get("ok"):
            self.invalidate_sessions(tool)
        return res

    def watch_check(self, body: dict[str, Any]) -> dict[str, Any]:
        """Batch-check whether phone-sent sessions have finished, errored, or await user input."""
        raw_items = body.get("items") or []
        if not isinstance(raw_items, list):
            return {"ok": False, "error": "items 必须是列表"}
        now_ms = int(time.time() * 1000)
        results: list[dict[str, Any]] = []

        for raw in raw_items[:12]:
            if not isinstance(raw, dict):
                continue
            wid = str(raw.get("watch_id") or "").strip()
            tool = str(raw.get("tool") or "").strip().lower()
            sid = str(raw.get("session_id") or "").strip()
            title = str(raw.get("title") or "").strip()
            sent_at_ms = int(raw.get("sent_at_ms") or 0)
            baseline_seq = int(raw.get("baseline_seq") or 0)
            baseline_user_seq = int(raw.get("baseline_user_seq") or 0)
            baseline_prev = str(raw.get("baseline_preview") or "").strip()
            norm_base_prev = _plain_preview(baseline_prev, 110) if baseline_prev else ""
            saw_running = bool(raw.get("saw_running"))
            if tool not in self.adapters:
                continue

            # Resolve newly created session id (e.g. Claude / Codex /hub/new)
            if not sid:
                try:
                    rows = self.list_sessions(tool=tool, limit=5, fresh=True).get("sessions") or []
                    cutoff = max(0, sent_at_ms - 1500)
                    candidates = [r for r in rows if int(r.get("updated_ms") or 0) >= cutoff]
                    running_cands = [r for r in candidates if str(r.get("status") or "") == STATUS_RUNNING]
                    pick_list = running_cands or candidates
                    if pick_list:
                        r0 = pick_list[0]
                        sid = str(r0.get("id") or "")
                        title = title or str(r0.get("title") or "")
                except Exception:
                    pass
                if not sid:
                    results.append({
                        "watch_id": wid, "tool": tool, "session_id": "", "title": title,
                        "status": "running", "saw_running": True, "done": False,
                        "kind": "", "preview": "", "latest_seq": baseline_seq, "queued_count": 0,
                    })
                    continue

            has_pending, q_cnt = self.has_pending_send(tool, sid)
            if has_pending:
                results.append({
                    "watch_id": wid, "tool": tool, "session_id": sid, "title": title,
                    "status": "running", "saw_running": True, "done": False,
                    "kind": "", "preview": "", "latest_seq": baseline_seq, "queued_count": q_cnt,
                })
                continue

            res = self.read_session(tool, sid, limit=8)
            if not res.get("ok"):
                results.append({
                    "watch_id": wid, "tool": tool, "session_id": sid, "title": title,
                    "status": "running", "saw_running": saw_running, "done": False,
                    "kind": "", "preview": "", "latest_seq": baseline_seq, "queued_count": 0,
                })
                continue

            sess = res.get("session") or {}
            title = title or str(sess.get("title") or "")
            status = str(res.get("status") or sess.get("status") or "idle")
            if status == STATUS_RUNNING:
                saw_running = True

            msgs = res.get("messages") or []
            last_user_seq = 0
            latest_asst_any: dict[str, Any] | None = None
            for m in msgs:
                role = str(m.get("role") or "")
                seq_val = int(m.get("seq") or 0)
                if role == "user":
                    if seq_val > last_user_seq:
                        last_user_seq = seq_val
                elif role in ("assistant", "error"):
                    latest_asst_any = m

            latest_seq = int(latest_asst_any.get("seq") or 0) if latest_asst_any else 0
            raw_md = str(latest_asst_any.get("markdown") or "").strip() if latest_asst_any else ""
            has_md = bool(raw_md and raw_md not in ("正在思考与执行…", "正在执行…"))
            has_thinking_or_steps = bool(
                latest_asst_any
                and (
                    str(latest_asst_any.get("thinking") or "").strip()
                    or latest_asst_any.get("thinking_lazy")
                    or (latest_asst_any.get("steps") or [])
                )
            )

            age_ms = max(0, now_ms - sent_at_ms) if sent_at_ms > 0 else 0
            is_after_user = latest_seq >= last_user_seq
            has_new_user = baseline_user_seq > 0 and last_user_seq > baseline_user_seq
            cur_plain = _plain_preview(raw_md, 110) if has_md else ""
            if baseline_seq == 0 and baseline_user_seq == 0:
                is_new_turn = bool(latest_asst_any) and is_after_user
            elif latest_seq > baseline_seq and is_after_user:
                is_new_turn = True
            elif (
                tool == "gemini"
                and is_after_user
                and has_md
                and cur_plain[:80] != norm_base_prev[:80]
                and (saw_running or age_ms >= 5500)
            ):
                is_new_turn = True
            else:
                is_new_turn = False

            if is_new_turn and has_md:
                preview = cur_plain
            elif is_new_turn and has_thinking_or_steps:
                preview = "本轮已结束（模型仅输出思考/步骤，未返回正文）"
            else:
                preview = ""

            done = False
            kind = ""
            if status == "waiting_user":
                if is_new_turn or has_new_user or saw_running or (baseline_seq == 0 and baseline_user_seq == 0):
                    done = True
                    kind = "waiting_user"
                    if not preview:
                        preview = "等待你确认或回复"
            elif status == "error":
                if is_new_turn or has_new_user or saw_running or (baseline_seq == 0 and baseline_user_seq == 0):
                    done = True
                    kind = "error"
                    if not preview:
                        preview = "会话执行出错，点开查看详情"
            elif status in ("idle", "done"):
                if is_new_turn and preview:
                    done = True
                    kind = "done"

            results.append({
                "watch_id": wid,
                "tool": tool,
                "session_id": sid,
                "title": title,
                "status": status,
                "saw_running": saw_running,
                "done": done,
                "kind": kind,
                "preview": preview,
                "latest_seq": latest_seq,
                "queued_count": q_cnt,
            })
        return {"ok": True, "results": results}

    def list_windows(self) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"ok": True, "windows": []}
        return ax_bridge.list_windows()


def make_handler(service: HubService):
    class HubHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            try:
                self.request.settimeout(30.0)
            except OSError:
                pass

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict[str, Any], *, allow_etag: bool = False) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            etag = ""
            if allow_etag and code == 200:
                etag = '"' + hashlib.blake2s(raw, digest_size=8).hexdigest() + '"'
                inm = (self.headers.get("If-None-Match") or "").strip()
                if inm and (inm == etag or inm == f"W/{etag}"):
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Content-Length", "0")
                    if self.close_connection:
                        self.send_header("Connection", "close")
                    self.end_headers()
                    return
            accept_enc = (self.headers.get("Accept-Encoding") or "").lower()
            use_gzip = "gzip" in accept_enc and len(raw) >= 512
            payload = gzip.compress(raw, compresslevel=3) if use_gzip else raw
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if use_gzip:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            if etag:
                self.send_header("ETag", etag)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-cache" if etag else "no-store")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

        def _send_bytes(self, code: int, ctype: str, data: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def _authorize(self) -> bool:
            client_ip = self.client_address[0] if self.client_address else ""
            if not is_private_or_tailscale(client_ip):
                self.close_connection = True
                self._send_json(403, {"ok": False, "error": "forbidden_source_ip"})
                return False
            retry_after = service.auth_limiter.check_blocked(client_ip)
            if retry_after > 0:
                self.close_connection = True
                self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after": retry_after})
                return False
            got = (self.headers.get("X-DailyPilot-Token") or "").strip()
            expected = service.token
            if not expected or not got or not hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8")):
                cooldown = service.auth_limiter.record_failure(client_ip)
                self.close_connection = True
                if cooldown > 0:
                    self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after": cooldown})
                else:
                    self._send_json(403, {"ok": False, "error": "unauthorized"})
                return False
            service.auth_limiter.record_success(client_ip)
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorize():
                return
            service.touch_activity()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)

            def qstr(k: str, default: str = "") -> str:
                vals = q.get(k)
                return vals[0] if vals else default

            def qint(k: str, default: int) -> int:
                try:
                    return int(qstr(k, str(default)))
                except ValueError:
                    return default

            try:
                if path == "/hub/ping":
                    self._send_json(200, service.ping())
                    return
                if path == "/hub/status":
                    self._send_json(200, service.tools_status_summary(), allow_etag=True)
                    return
                if path == "/hub/bootstrap":
                    fresh = qstr("fresh").lower() in ("1", "true", "yes")
                    compact = qstr("compact").lower() in ("1", "true", "yes")
                    res = service.bootstrap(
                        tool=qstr("tool").lower(),
                        session_id=qstr("id"),
                        limit=qint("limit", 18),
                        fresh=fresh,
                        compact=compact,
                    )
                    self._send_json(200 if res.get("ok") else 404, res, allow_etag=bool(res.get("ok")))
                    return
                if path == "/hub/prefetch":
                    headers_only = qstr("headers_only").lower() in ("1", "true", "yes")
                    compact = qstr("compact", "1").lower() in ("1", "true", "yes")
                    res = service.prefetch_all(
                        limit=qint("limit", 12),
                        exclude=qstr("exclude"),
                        headers_only=headers_only,
                        compact=compact,
                    )
                    self._send_json(200, res, allow_etag=True)
                    return
                if path == "/hub/sessions":
                    only_att = qstr("only_attention").lower() in ("1", "true", "yes")
                    fresh = qstr("fresh").lower() in ("1", "true", "yes")
                    res = service.list_sessions(
                        tool=qstr("tool").lower(),
                        query=qstr("q"),
                        only_attention=only_att,
                        limit=qint("limit", 50),
                        fresh=fresh,
                    )
                    self._send_json(200, res, allow_etag=True)
                    return
                if path == "/hub/session":
                    tool = qstr("tool").lower()
                    sid = qstr("id")
                    lim = qint("limit", 40)
                    after_seq = qint("after_seq", 0)
                    from_seq = qint("from_seq", 0)
                    before_seq = qint("before_seq", 0)
                    compact = qstr("compact").lower() in ("1", "true", "yes")
                    wait_s = max(0.0, min(12.0, float(qint("wait", 0))))
                    inm = (self.headers.get("If-None-Match") or "").strip()

                    res = service.read_session(
                        tool=tool,
                        session_id=sid,
                        limit=lim,
                        after_seq=after_seq,
                        from_seq=from_seq,
                        before_seq=before_seq,
                        compact=compact,
                    )
                    if res.get("ok") and wait_s > 0 and inm and before_seq == 0:
                        try:
                            self.request.settimeout(max(30.0, wait_s + 15.0))
                        except OSError:
                            pass
                        deadline = time.monotonic() + wait_s
                        while time.monotonic() < deadline and not service._stop_evt.is_set():
                            raw_chk = json.dumps(res, ensure_ascii=False).encode("utf-8")
                            etag_chk = '"' + hashlib.blake2s(raw_chk, digest_size=8).hexdigest() + '"'
                            if inm != etag_chk and inm != f"W/{etag_chk}":
                                break
                            time.sleep(0.3)
                            if service._stop_evt.is_set():
                                break
                            res = service.read_session(
                                tool=tool,
                                session_id=sid,
                                limit=lim,
                                after_seq=after_seq,
                                from_seq=from_seq,
                                before_seq=before_seq,
                                compact=compact,
                            )
                            if not res.get("ok"):
                                break
                    self._send_json(200 if res.get("ok") else 404, res, allow_etag=bool(res.get("ok")))
                    return
                if path == "/hub/step":
                    res = service.read_step(
                        tool=qstr("tool").lower(),
                        session_id=qstr("id"),
                        seq=qint("seq", 0),
                        step_idx=qint("step", -1),
                        kind=qstr("kind", "step").lower(),
                    )
                    self._send_json(200 if res.get("ok") else 404, res, allow_etag=bool(res.get("ok")))
                    return
                if path == "/hub/models":
                    live = qstr("live").lower() in ("1", "true", "yes")
                    res = service.list_models(tool=qstr("tool").lower(), live=live)
                    self._send_json(200 if res.get("ok") else 404, res)
                    return
                if path == "/hub/windows":
                    self._send_json(200, service.list_windows())
                    return
                if path == "/hub/peek.jpg":
                    data, meta = capture_peek_jpeg(max_width=qint("w", 1080), quality=qint("q", 72))
                    if data is not None:
                        self._send_bytes(200, "image/jpeg", data)
                    else:
                        self._send_json(503, meta)
                    return
                self._send_json(404, {"ok": False, "error": f"unknown route: {path}"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)[:240]})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorize():
                return
            service.touch_activity()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = 0
            if path == "/hub/upload":
                if length <= 0 or length > _MAX_UPLOAD:
                    self.close_connection = True
                    self._send_json(413 if length > _MAX_UPLOAD else 400, {"ok": False, "error": "upload_invalid_size"})
                    return
                raw = self.rfile.read(length)
                try:
                    res = service.save_upload(raw)
                    self._send_json(200 if res.get("ok") else 400, res)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)[:240]})
                return
            if length < 0 or length > _MAX_BODY:
                self.close_connection = True
                self._send_json(413, {"ok": False, "error": "body_too_large"})
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return
            if not isinstance(body, dict):
                self._send_json(400, {"ok": False, "error": "json_object_required"})
                return

            try:
                if path == "/hub/send":
                    res = service.send_message(body)
                    self._send_json(200 if res.get("ok") else 409, res)
                    return
                if path == "/hub/mode":
                    res = service.set_mode(body)
                    self._send_json(200 if res.get("ok") else 409, res)
                    return
                if path == "/hub/new":
                    res = service.create_session(body)
                    self._send_json(200 if res.get("ok") else 409, res)
                    return
                if path == "/hub/stop":
                    res = service.stop_session(body)
                    self._send_json(200 if res.get("ok") else 409, res)
                    return
                if path == "/hub/queue/action":
                    res = service.queue_action(body)
                    self._send_json(200 if res.get("ok") else 409, res)
                    return
                if path == "/hub/desktop/action":
                    res = service.desktop_action(body)
                    self._send_json(200 if res.get("ok") else 409, res)
                    return
                if path == "/hub/watch_check":
                    res = service.watch_check(body)
                    self._send_json(200 if res.get("ok") else 400, res)
                    return
                if path == "/hub/rotate_token":
                    res = service.rotate_token()
                    self._send_json(200, res)
                    return
                self._send_json(404, {"ok": False, "error": f"unknown route: {path}"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)[:240]})

    return HubHandler


class HubServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    ssl_ctx: ssl.SSLContext | None = None

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        if self.ssl_ctx is not None:
            try:
                orig_to = request.gettimeout()
                request.settimeout(2.0)
                first = request.recv(1, socket.MSG_PEEK)
                request.settimeout(orig_to)
                if first == b"\x16":
                    request = self.ssl_ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                try:
                    self.shutdown_request(request)
                except Exception:
                    pass
                return
        super().process_request_thread(request, client_address)

    def handle_error(self, request: Any, client_address: Any) -> None:
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ssl.SSLError)):
            return
        super().handle_error(request, client_address)


def _resolve_bind_host(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val:
        return "0.0.0.0"
    if val.lower() == "tailscale":
        try:
            from daily_pilot.pc.host import detect_network_ips
            ts = str(detect_network_ips().get("tailscale_ip") or "").strip()
            if ts:
                return ts
        except Exception:
            pass
        return "127.0.0.1"
    return val


def create_server(host: str = "0.0.0.0", port: int = HUB_DEFAULT_PORT, token: str | None = None, adapters: dict[str, Any] | None = None, enable_tls: bool = True) -> tuple[HubServer, HubService]:
    resolved_token = token if token is not None else get_or_create_hub_token()
    service = HubService(adapters=adapters, token=resolved_token)
    server = HubServer((host, int(port)), make_handler(service))
    if enable_tls:
        tls_info = ensure_hub_tls_cert()
        if tls_info:
            cert_path, key_path, sha_hex = tls_info
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
            server.ssl_ctx = ctx
            service.cert_sha256 = sha_hex
    return server, service


def run_server_forever(host: str | None = None, port: int = HUB_DEFAULT_PORT) -> None:
    cfg_bind = str(((load_config().get("pc_remote") or {}).get("hub_bind_host")) or "")
    eff_host = _resolve_bind_host(host if (host and host != "0.0.0.0") else (cfg_bind or host))
    server, service = create_server(host=eff_host, port=port, enable_tls=True)
    service.start_worker()
    # Warm up AX helper binary on macOS so the first phone request is fast
    if platform.system() == "Darwin" and shutil.which("swiftc"):
        threading.Thread(target=lambda: _safe_warmup(), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.stop_worker()
        server.server_close()


def _safe_warmup() -> None:
    try:
        ax_bridge.ensure_binary()
    except Exception:
        pass
