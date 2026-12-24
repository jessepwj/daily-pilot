"""Lightweight HTTP+JSON server for Daily Pilot AI Command Hub.

Security model matches PcBridge.java:
- Only accepts requests from loopback, RFC1918 private LAN, link-local, or Tailscale (100.64.0.0/10).
- Every route requires `X-DailyPilot-Token` checked with constant-time comparison.
- Zero third-party dependencies (stdlib ThreadingHTTPServer).
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import hmac
import inspect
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
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import atomic_write_text, home_dir, load_config, load_secrets, save_secrets
from daily_pilot.hub import apps, ax_bridge, focus, images, invite, screen, selfcert, ui_bridge, uimap
from daily_pilot.hub.adapters import AntigravityAdapter, AnyAppAdapter, ClaudeAdapter, CodexAdapter, GeminiAdapter
from daily_pilot.hub.adapters.any_app import Trouble
from daily_pilot.hub.images import detect_image_type, uploads_dir
from daily_pilot.hub.models import (
    ATTENTION_STATUSES,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_RUNNING,
    STATUS_WAITING_USER,
    clean_preview,
    compact_messages,
    message_key,
    slice_messages,
    sort_sessions,
)

HUB_VERSION = __version__
HUB_DEFAULT_PORT = 18766
HUB_TOKEN_SECRET_KEY = "HUB_TOKEN"

_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_MAX_BODY = 256 * 1024
_MAX_UPLOAD = 12 * 1024 * 1024
_MAX_ATTACHMENTS = 4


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


def _same_answer(text: str, before: str) -> bool:
    """before: the answer the phone had when it sent something, line breaks gone and cut after 100 or 120 characters."""
    a, b = (re.sub(r"(?:\s|[^\w\u2190-\ud7ff\ue000-\U0010ffff])+", "", x) for x in (text, before))  # signs like ✅ and ❌ are words here
    return a.startswith(b) if len(before) > 90 else a == b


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


def _cert_fingerprint(cert: Path, key: Path) -> str:
    """Empty when the two cannot be used: missing, damaged, not a pair, or of a kind that Android refuses."""
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(certfile=str(cert), keyfile=str(key))
        der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return ""
    return hashlib.sha256(der).hexdigest().upper() if selfcert.names_its_curve(der) else ""


def ensure_hub_tls_cert() -> tuple[Path, Path, str] | None:
    """The Hub's certificate, key and fingerprint; made on first use and kept, since the phone goes by the fingerprint."""
    cert_path, key_path = _tls_paths()
    sha = _cert_fingerprint(cert_path, key_path)
    if not sha:
        cert, key = selfcert.make("DailyPilotHub")
        for path, text in ((key_path, key), (cert_path, cert)):
            atomic_write_text(path, text)
            with contextlib.suppress(OSError):
                os.chmod(path, 0o600)
        sha = _cert_fingerprint(cert_path, key_path)
    return (cert_path, key_path, sha) if sha else None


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
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="dp-peek-") as tmp:
        raw, small = Path(tmp) / "raw.jpg", Path(tmp) / "small.jpg"
        try:
            if sys_name == "Darwin":
                no = screen.shoot(str(raw))
                if not no:  # made smaller by what macOS brings along; as it is when that fails
                    subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", str(quality), "-Z", str(max_width), str(raw), "--out", str(small)], capture_output=True, timeout=6)
            elif sys_name == "Windows":
                r = ui_bridge.run("ui-shot", "--out", str(small), "--width", str(max_width), "--quality", str(quality), timeout=8.0)
                no = None if r.get("ok") else {"ok": False, "code": r.get("code") or "peek_failed", "error": r.get("error") or "没截到桌面"}
            else:
                no = {"ok": False, "code": "screen_permission_required", "error": f"{sys_name} 暂未启用直接截图，将使用 OpenUU 单帧抓取"}
            if no:
                return None, no
            data = (small if small.is_file() and small.stat().st_size else raw).read_bytes()
        except Exception as exc:
            return None, {"ok": False, "code": "peek_failed", "error": str(exc)}
    return data, {"ok": True, "source": "http_screencapture", "ms": int((time.monotonic() - t0) * 1000), "bytes": len(data)}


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


def _generic(adapter: Any) -> bool:
    """Whether this app has no adapter of its own."""
    return getattr(adapter, "generic", False) is True


def _ask_again(res: dict[str, Any], what: str) -> dict[str, Any]:
    """HOLD_REASONS promise a message that it goes out later by itself. What is not kept in the queue has to be asked for again."""
    code = res.get("code")
    if code not in focus.HOLD_REASONS:
        return res
    return {**res, "error": f"电脑锁着屏，{what}" if code == "screen_locked" else f"电脑正有人在用，{what}，过几秒再点一次"}


def _unsure(res: dict[str, Any]) -> dict[str, Any]:
    return {**_UNSURE, **({"warning": res["warning"]} if res.get("warning") else {})}


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Call an adapter with the options it knows. (Retrying on TypeError could run a send twice.)"""
    params = inspect.signature(fn).parameters.values()
    if not any(p.kind is p.VAR_KEYWORD for p in params):
        names = {p.name for p in params}
        kwargs = {k: v for k, v in kwargs.items() if k in names}
    return fn(*args, **kwargs)


# Trying again by itself is pointless for these: somebody has to look.
_NEEDS_LOOK = {
    "submit_unconfirmed", "session_not_in_app", "session_not_in_sidebar", "session_not_found", "not_displayed",
    "invalid_session_id", "invalid_attachment", "missing_session", "unknown_tool", "empty_text", "image_failed",
    "wrong_conversation", "draft_files", "signed_out",
}
# The bridge broke off somewhere in the middle: the message may or may not be there, so it never goes out again by itself.
_LOST_ANSWER = {"ax_timeout", "ax_empty", "ax_bad_json", "exception"}
_UNSURE = {"ok": False, "code": "submit_unconfirmed", "error": "没确认这条发没发出去，先看一眼对话再决定要不要重发"}
_MAX_TRIES = 3
_STALE_QUEUE_S = 12 * 3600
_REMEMBER_S = 2 * 3600  # how long a message id the phone may ask about again is known after a restart
_OF_THIS_RUN = {"next_try", "look_at", "looks"}  # times of a clock that starts anew with the computer
_MAX_WATCH_S = 300.0
_IN_USE_S = 600.0
# The own way of one of the four does not exist here, or did not find what it was looking for: certainly nothing was sent.
_NO_OWN_WAY = {"unsupported_os"}
_NOT_FOUND = {"composer_not_found", "send_button_not_found", "new_button_not_found", "session_not_in_sidebar", "session_not_found", "not_displayed", *_NO_OWN_WAY}


class HubService:
    """Thread-safe coordinator over the desktop AI adapters and queued sends.

    A queued message leaves the queue only when it was delivered or the user took it back. Whatever goes wrong, it
    stays there with the reason, and the queue survives a restart of this service (when queue_path is given).
    """

    def __init__(self, adapters: dict[str, Any] | None = None, token: str = "", queue_path: Path | None = None, find_agents: Any = None) -> None:
        self.token = token
        self.started_at = time.time()
        self.host_name = _host_display_name()
        self.adapters: dict[str, Any] = adapters if adapters is not None else {
            "antigravity": AntigravityAdapter(),
            "claude": ClaudeAdapter(),
            "codex": CodexAdapter(),
            "gemini": GeminiAdapter(),
        }
        # Entries include the adapter limit: a short warmup must not truncate a larger request.
        self._tool_cache: dict[str, tuple[float, list[dict[str, Any]], int]] = {}
        self._tool_locks = {name: threading.Lock() for name in self.adapters}
        self._tool_epoch = {name: 0 for name in self.adapters}
        # Other AI apps join while they are open (hub/apps.py says which programs those are).
        self._find_agents = find_agents if adapters is not None else apps.find_apps
        self._agents_at = -1e9
        self._agents_lock = threading.Lock()
        self._off: set[str] = set()  # of the four: not on this computer, or taken off the phone
        self._windows: dict[str, Any] = {}  # the four as ordinary windows, for when their own way fails
        self._last_client_ts: float = 0.0
        self._watch_lock = threading.Lock()
        self._watch_turn: dict[str, int] = {}
        self._cache_lock = threading.Lock()
        self._queue_lock = threading.Lock()
        self._queue: list[dict[str, Any]] = []
        self._queue_path = queue_path
        self._just_out: list[tuple[float, dict[str, Any]]] = []  # sent out of the queue, see _on_its_way
        self._inflight_sends: set[tuple[str, str]] = set()
        self._asking: set[tuple[str, str]] = set()  # conversations somebody is finding out about whether they are free
        self._stop_lock = threading.Lock()
        self._stop_locks: dict[tuple[int, str], threading.Lock] = {}
        self._last_stop: dict[tuple[int, str], tuple[float, dict[str, Any]]] = {}
        self._went: deque[tuple[str, str, str, int, str]] = deque(maxlen=200)  # sent for certain: app, conversation, words, when, id
        self._actions_path = queue_path.with_name("hub_actions.jsonl") if queue_path else None
        self._actions_lock = threading.Lock()
        # What and for which app plus the message id from the phone -> (finished, result), so a repeated request never sends twice.
        self._done_lock = threading.Lock()
        self._done: dict[tuple[str, str, str], tuple[threading.Event, dict[str, Any]]] = {}
        self._stop_evt = threading.Event()
        self._queue_kick = threading.Event()
        self._worker: threading.Thread | None = None
        self._warmer: threading.Thread | None = None
        self._peek_probe_cache: tuple[float, bool] = (0.0, False)
        self.addresses, self._addresses_at = "", -1e9  # where this computer is now, see _find_addresses
        self.auth_limiter = _AuthRateLimiter()
        self.cert_sha256: str = ""
        self.pairing = invite.Pairing(self)

    def note(self, do: str, body: dict[str, Any], res: dict[str, Any], started: float) -> None:
        """One line per action and nothing of its content: enough to see later what was pressed where and how it went."""
        if not self._actions_path:
            return
        sid = str(body.get("session_id") or "")
        if sid and not re.fullmatch(r"(?:local_)?[0-9a-f]{8}-[0-9a-f-]{20,}", sid, re.I):  # some apps have only the title to go by
            sid = "#" + hashlib.blake2s(sid.encode("utf-8"), digest_size=5).hexdigest()
        row = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "ms": int((time.monotonic() - started) * 1000),
            "do": do,
            "tool": str(body.get("tool") or ""),
            "session": sid[:13],
            **{k: str(body[k])[:24] for k in ("mode", "action", "queue_id") if body.get(k)},
            **({"id": str(body["client_msg_id"])[:80]} if body.get("client_msg_id") else {}),
            "chars": len(str(body.get("text") or "")),
            "images": len(body.get("attachment_ids") or body.get("attachments") or []),
            "ok": bool(res.get("ok")),
            **{k: res[k] for k in ("code", "queued", "interrupted", "transport") if res.get(k)},
        }
        with self._actions_lock:
            try:
                if self._actions_path.is_file() and self._actions_path.stat().st_size > 1_000_000:
                    self._actions_path.replace(self._actions_path.with_suffix(".old.jsonl"))
                with open(self._actions_path, "a", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def touch_activity(self) -> None:
        self._last_client_ts = time.monotonic()

    def start_worker(self) -> None:
        self._stop_evt.clear()
        self._load_queue()
        if not (self._worker and self._worker.is_alive()):
            self._worker = threading.Thread(target=self._queue_loop, name="dp-hub-queue", daemon=True)
            self._worker.start()
        if not (self._warmer and self._warmer.is_alive()):
            self._warmer = threading.Thread(target=self._warmer_loop, name="dp-hub-warmer", daemon=True)
            self._warmer.start()

    def stop_worker(self) -> None:
        self._stop_evt.set()
        self._queue_kick.set()

    # ---- whichever AI apps are there

    def refresh_agents(self, max_age_s: float = 12.0) -> None:
        """Apps opened or closed since the last look. This asks for the list of programs only; a window is read once the
        phone opens that app (Chromium apps have to work for it for as long as somebody reads them)."""
        if self._find_agents is None:
            return
        with self._agents_lock:
            if time.monotonic() - self._agents_at < max_age_s:
                return
            self._agents_at = time.monotonic()
            try:
                found: dict[str, Any] = {}
                for a in self._find_agents():  # of two with one short name, the one that is here already
                    here = self.adapters.get(a.slug)
                    if a.slug not in found or (_generic(here) and here.app.bundle == a.bundle):
                        found[a.slug] = a
                hidden = {tool for bundle, tool in apps.own_ids().items() if bundle in apps.settings()["hide"]}
            except Exception:
                return
            self._off = hidden | {name for name, ad in self.adapters.items() if not getattr(ad, "installed", True)}
            for slug, app in found.items():
                have = self.adapters.get(slug)
                if have is not None and not _generic(have):
                    continue
                if have is not None and have.app.bundle == app.bundle:
                    if have.app != app and app.path:  # a new version moved, or it was not told before where it is
                        have.app = have.driver.app = app
                else:
                    self._tool_locks.setdefault(slug, threading.Lock())
                    self._tool_epoch.setdefault(slug, 0)
                    self.adapters = {**self.adapters, slug: AnyAppAdapter(app)}  # a new dict: others may be walking the old one
            for name, ad in self.adapters.items():
                if _generic(ad):
                    ad.open = name in found

    def _adapter(self, tool: str, max_age: float = 1.0) -> Any:
        """One it has not heard of may just have been opened. max_age: how old the list of programs may be, which takes a
        process of its own to make."""
        if tool and tool not in self.adapters:
            self.refresh_agents(max_age)
        return self.adapters.get(tool)

    def use(self, tool: str) -> None:
        """The phone is at this app: its window is worth reading for the next minutes."""
        ad = self._adapter(tool)
        if _generic(ad):
            ad.used = time.monotonic()

    def _in_use(self) -> list[str]:
        """The apps worth asking without being told to: the four own ones, others only while the phone is at them."""
        now = time.monotonic()
        return [n for n, ad in self.adapters.items() if n not in self._off and (not _generic(ad) or (ad.open and now - ad.used < _IN_USE_S))]

    def agent_rows(self, states: dict[str, str]) -> list[dict[str, Any]]:
        out = []
        for name, ad in self.adapters.items():
            generic = _generic(ad)
            if (generic and not ad.open) or name in self._off:
                continue
            row = {"tool": name, "label": str(getattr(ad, "label", "") or name.capitalize()), "generic": generic, "state": states.get(name, "idle")}
            if generic:
                row["bundle"] = ad.app.bundle
            elif apps.own_open is not None:
                row["open"] = name in apps.own_open
            out.append(row)
        return out

    def known_agents(self) -> list[dict[str, Any]]:
        with self._cache_lock:
            states = self._summarize_tool_states({k: v[1] for k, v in self._tool_cache.items()})
        return self.agent_rows(states)

    def agents(self, others: bool = False) -> dict[str, Any]:
        """The tabs of the phone page; with others=True also what could be added or brought back."""
        self.refresh_agents(1.0 if others else 12.0)
        out: dict[str, Any] = {"ok": True, "agents": self.known_agents()}
        if others and self._find_agents is not None:
            out["others"] = apps.other_apps()
            out["hidden"] = apps.hidden_apps()
        return out

    def choose_agent(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action") or "")
        tool, bundle = str(body.get("tool") or ""), str(body.get("bundle") or "").strip()
        if tool and not bundle:
            ad = self.adapters.get(tool)
            bundle = ad.app.bundle if _generic(ad) else next((b for b, t in apps.own_ids().items() if t == tool), "")
        if action not in ("show", "hide") or not bundle:
            return {"ok": False, "code": "bad_action", "error": "要写清是显示还是隐藏哪个软件"}
        apps.choose(bundle, action == "show")
        self._agents_at = -1e9
        return self.agents(others=True)

    def fix_agent(self, body: dict[str, Any]) -> dict[str, Any]:
        """Let one of the AI apps here put right how another one is recognised (docs/ANY_AGENT.md)."""
        from daily_pilot.hub import agent_tool

        ad, via = self._adapter(str(body.get("tool") or "")), str(body.get("via") or "")
        if not _generic(ad) or via not in ("claude", "codex", "antigravity") or via not in self.adapters:
            return {"ok": False, "code": "bad_action", "error": "要写清修哪个软件、让谁来修"}
        try:
            problems = ad.problems(ad.driver.look(10.0))
        except Trouble as t:
            problems = [{"why": t.text}]
        return self.create_session({"tool": via, "text": agent_tool.request_for(ad.app, problems), "client_msg_id": body.get("client_msg_id")})

    def _sent_before(self) -> None:
        """Ids of messages that went out before this restart: the phone may not have got the answer, and ask again."""
        rows = []
        with contextlib.suppress(OSError):
            with open(self._actions_path, "rb") as f:
                f.seek(max(0, os.fstat(f.fileno()).st_size - 200_000))
                rows = f.read().decode("utf-8", "replace").splitlines()
        for line in rows:
            with contextlib.suppress(ValueError, TypeError, AttributeError, OverflowError):
                r = json.loads(line)
                do = {"queued_send": "send"}.get(r.get("do"), r.get("do"))
                if str(r.get("transport") or "").endswith("_queued") or not r.get("ok"):
                    continue  # it only got into the queue of the Hub, whose file tells what became of it
                if r.get("id") and do in ("send", "new") and time.time() - time.mktime(time.strptime(r["at"], "%Y-%m-%d %H:%M:%S")) < _REMEMBER_S:
                    self._is_done((do, r["tool"], r["id"]), {"ok": True, "transport": "sent_before"})

    def _is_done(self, key: tuple[str, str, str], res: dict[str, Any]) -> None:
        there = threading.Event()
        there.set()
        with self._done_lock:
            self._done[key] = (there, res)

    def _by_window(self, tool: str, code: str) -> Any:
        """One of the four through its window, by the rules that work for any app: when its own way did not find its way
        around (an update moved things), and on Windows, where some have none."""
        if code not in _NOT_FOUND or tool not in apps.LABELS or _generic(self.adapters.get(tool)) or self._find_agents is None:
            return None
        app = apps.own_app(tool)
        if app is None:
            return None
        ad = self._windows.get(tool)
        if ad is None or ad.app.bundle != app.bundle:
            ad = self._windows[tool] = AnyAppAdapter(app)
        return ad

    def _not_open(self, tool: str, res: dict[str, Any]) -> dict[str, Any]:
        """No way of its own and no window either: the app is not open. Its own words would be about something else."""
        if res.get("code") not in _NO_OWN_WAY or self._find_agents is None or not ui_bridge.is_supported():
            return res
        return {"ok": False, "code": "app_not_running", "error": f"电脑上没有打开 {apps.LABELS.get(tool, tool)}，先在电脑上打开它"}

    def _in_window(self, tool: str, session_id: str, title: str) -> dict[str, Any]:
        """What there is to find this conversation by in a window: what the app itself calls it now (the phone may have no
        name yet, or the one from before it was renamed) and, when others have the same name, what was said in it."""
        rows: list[dict[str, Any]] = []
        with contextlib.suppress(Exception):
            rows = self._tool_rows(tool, 200)
        title = next((str(r.get("title") or "") for r in rows if r.get("id") == session_id), "") or title
        out: dict[str, Any] = {"title": title}
        if sum(1 for r in rows if uimap.norm(str(r.get("title") or "")) == uimap.norm(title)) > 1:
            out["record"] = {}
            with contextlib.suppress(Exception):
                out["record"] = self.adapters[tool].read_session(session_id, limit=30)
        return out

    def _cached_rows(self, tool: str, limit: int) -> list[dict[str, Any]] | None:
        with self._cache_lock:
            entry = self._tool_cache.get(tool)
            if entry and entry[2] >= limit and time.monotonic() - entry[0] < 4.0:
                return entry[1][:limit]
        return None

    def _tool_rows(self, tool: str, limit: int, fresh: bool = False) -> list[dict[str, Any]]:
        if not fresh:
            hit = self._cached_rows(tool, limit)
            if hit is not None:
                return hit
        # Do not hold the shared cache lock over disk or desktop I/O. Waiters for
        # this tool can reuse the result without blocking any other tool.
        with self._tool_locks[tool]:
            if not fresh:
                hit = self._cached_rows(tool, limit)
                if hit is not None:
                    return hit
            with self._cache_lock:
                epoch = self._tool_epoch[tool]
            rows = sort_sessions(self.adapters[tool].list_sessions(limit) or [])
            with self._cache_lock:
                if self._tool_epoch[tool] == epoch:
                    self._tool_cache[tool] = (time.monotonic(), rows, limit)
            return rows[:limit]

    def _all_rows(self, fresh: bool = False) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
        rows_by_tool: dict[str, list[dict[str, Any]]] = {}
        status: dict[str, Any] = {}
        missing = {}
        self.refresh_agents()
        for name in self._in_use():
            limit = 15 if name == "gemini" else 35
            hit = None if fresh else self._cached_rows(name, limit)
            if hit is None:
                missing[name] = limit
            else:
                rows_by_tool[name] = hit
        if missing:
            with ThreadPoolExecutor(max_workers=len(missing)) as ex:
                futures = {name: ex.submit(self._tool_rows, name, limit, fresh) for name, limit in missing.items()}
                for name, future in futures.items():
                    try:
                        rows_by_tool[name] = future.result()
                    except Exception as exc:
                        status[name] = {"ok": False, "count": 0, "error": str(exc)[:120]}
        for name, rows in rows_by_tool.items():
            status[name] = {"ok": True, "count": len(rows)}
        return rows_by_tool, status

    def _warm_once(self) -> None:
        self._all_rows()

    @staticmethod
    def _updated() -> bool:
        """Daily Pilot was updated under this process. Whoever keeps the Hub running starts the new one when this one ends."""
        if os.environ.get("DAILY_PILOT_HUB_KEPT") != "1" and not (platform.system() == "Darwin" and os.getppid() == 1):
            return False
        try:
            f = REPO_ROOT / "VERSION"
            return f.read_text(encoding="utf-8").strip() != __version__ and time.time() - f.stat().st_mtime > 60.0  # the rest of the files are in place by then
        except OSError:
            return False

    def _find_addresses(self) -> None:
        """Routers hand out new addresses. The phone only knew the one from the day it was connected, and went on over Tailscale,
        many times slower, or did not get here at all: every answer tells it."""
        if 0 <= time.time() - self._addresses_at < 60.0:  # by the clock: the other one stands still while a laptop sleeps
            return
        from daily_pilot.pc.host import detect_network_ips

        now = ""
        with contextlib.suppress(Exception):
            now = ",".join(invite.addresses(detect_network_ips()))
        self.addresses, self._addresses_at = now, time.time()  # only now: while it looks, those it has are still the old ones

    def _warmer_loop(self) -> None:
        # Initial warm pass so the phone's first open hits RAM immediately
        try:
            self._find_addresses()
            self._warm_once()
        except Exception:
            pass
        while not self._stop_evt.wait(8.0):
            if self._updated() and not self._inflight_sends and not self.pairing.waiting() and time.monotonic() - self._last_client_ts > 60.0:
                os._exit(0)
            for ad in [*self.adapters.values(), *self._windows.values()]:
                if _generic(ad):
                    with contextlib.suppress(Exception):
                        ad.rest()
            if self._last_client_ts <= 0.0 or (time.monotonic() - self._last_client_ts) >= 90.0:
                continue
            self._find_addresses()
            try:
                self._warm_once()
            except Exception:
                pass

    # ---- queue on disk

    def _save_queue(self) -> None:
        """Call with _queue_lock held."""
        if not self._queue_path:
            return
        rows = [{k: v for k, v in it.items() if k not in _OF_THIS_RUN} for it in self._queue]
        try:
            self._queue_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self._queue_path, json.dumps(rows, ensure_ascii=False))
            os.chmod(self._queue_path, 0o600)
        except OSError:
            pass

    def _load_queue(self) -> None:
        if not self._queue_path or self._queue:
            return
        self._sent_before()
        try:
            rows = json.loads(self._queue_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        kept = []
        for it in rows if isinstance(rows, list) else []:
            if not isinstance(it, dict) or not it.get("tool") or not it.get("id"):
                continue
            if it.get("client_id"):
                self._is_done(("send", it["tool"], it["client_id"]), {"ok": True, "queued": True, "queue_id": it["id"], "transport": f"{it['tool']}_queued"})
            if it.get("state") == "sending":
                # Interrupted mid-send: ask the conversation itself whether the message arrived.
                if self._delivered(it, later=True):
                    continue
                self._hold(it, "submit_unconfirmed", "电脑端发送时中断了，先看一眼对话里有没有这条，再决定要不要发")
            elif time.time() - int(it.get("queued_at") or 0) / 1000 > _STALE_QUEUE_S:
                self._hold(it, "stale", "排了很久没发出去，要发请点「立即发送」")
            elif it.get("again") or it.get("code") in focus.HOLD_REASONS:
                it["state"] = "waiting"
            kept.append(it)
        with self._queue_lock:
            self._queue = kept + self._queue
            self._save_queue()

    @staticmethod
    def _hold(item: dict[str, Any], code: str, reason: str, retry_in: float | None = None) -> None:
        """Keep the message and say why. retry_in=None: until the user acts."""
        item.update(state="held", code=code, reason=reason, again=retry_in is not None)
        item["next_try"] = float("inf") if retry_in is None else time.monotonic() + retry_in

    def _deliver(self, item: dict[str, Any], **options: Any) -> dict[str, Any]:
        """Hand one message to its app. A failure answer other than submit_unconfirmed means it was certainly not sent.
        options: wait_turn, not while it answers (for an app where only the window tells)."""
        adapter = self._adapter(item["tool"])
        if adapter is None:
            return {"ok": False, "code": "app_not_running", "error": "电脑上没有打开这个软件，打开以后点「立即发送」"}
        item["tried_ms"] = int(time.time() * 1000)
        try:
            res = _call(
                adapter.send_message,
                session_id=item["session_id"],
                text=item["text"],
                title=item.get("title", ""),
                force_clear=bool(item.get("force_clear")),
                attachments=item.get("attachments") or None,
                client_id=item.get("client_id") or "",
                seen=item.get("seen"),
                **options,
            )
        except Exception as exc:
            res = {"ok": False, "code": "exception", "error": str(exc)[:200]}
        self._last_stop.pop((id(adapter), item["session_id"]), None)  # what runs now is a new turn
        code = str(res.get("code") or "")
        if code == "still_running" or code in focus.HOLD_REASONS:
            return res
        if not res.get("ok") and self._delivered(item):
            res = {"ok": True, "transport": "confirmed_by_record", **({"warning": res["warning"]} if res.get("warning") else {})}
        if res.get("ok"):
            return self._arrived(item, res)
        window = self._by_window(item["tool"], code)
        there = self._in_window(item["tool"], item["session_id"], item.get("title") or "") if window is not None else {}
        if there.get("title"):
            again = window.send_message(
                item["session_id"], item["text"], force_clear=bool(item.get("force_clear")), attachments=item.get("attachments") or None,
                wait_turn=bool(options.get("wait_turn")), **there,
            )
            if again.get("ok"):
                return self._arrived(item, again)
            if again.get("code") in {"submit_unconfirmed", "wrong_conversation", "still_running", *focus.HOLD_REASONS} or code in _NO_OWN_WAY:
                return again if again.get("code") not in _LOST_ANSWER else _unsure(again)
        if window is None:
            res = self._not_open(item["tool"], res)
        # Not in the record either; but some write a message down only when they get to it.
        return _unsure(res) if code in _LOST_ANSWER else res

    def _arrived(self, item: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
        self._went.append((item["tool"], item["session_id"], uimap.squash(item["text"]), int(time.time() * 1000), item.get("client_id") or ""))
        return res

    def _delivered(self, item: dict[str, Any], later: bool = False) -> bool:
        """later: not right after it was tried. Then only its own words in the conversation count, and not those of another
        message that said the same."""
        fn = getattr(self.adapters.get(item["tool"]), "was_delivered", None)
        if not callable(fn):
            return False
        since, mine = int(item.get("tried_ms") or 0), (self._now(item["tool"], item["session_id"]), uimap.squash(item["text"]))
        others = sum(1 for tool, sid, words, at, cid in list(self._went) if (self._now(tool, sid), words) == mine and at >= since and cid != item.get("client_id"))
        try:
            return bool(_call(fn, item["session_id"], item["text"], item.get("client_id") or "", since, sure=later, others=others))
        except Exception:
            return False

    @staticmethod
    def _waits_for_user(item: dict[str, Any]) -> bool:
        return item.get("state") == "held" and item.get("next_try", float("inf")) == float("inf")

    def _look_again(self, item: dict[str, Any]) -> None:
        """Nobody could tell whether it went out. Once the conversation shows it, it need not be asked about any more."""
        if self._delivered(item, later=True):
            with self._queue_lock:
                if item.get("state") == "held":
                    self._queue = [x for x in self._queue if x is not item]
                    self._save_queue()
            self.invalidate_sessions(item["tool"])

    def _now(self, tool: str, session_id: str) -> tuple[str, str]:
        """One conversation, as a key. Some apps have nothing but its name to go by, and that changes after the first answer:
        what was queued under the old one is queued in this one."""
        fn = getattr(self.adapters.get(tool), "id_now", None)
        return tool, (fn(session_id) if callable(fn) else session_id)

    def _on(self, k: tuple[str, str], these: set[tuple[str, str]]) -> bool:
        """Is this conversation among them? They are kept under the id they were sent with: it may get its name on the way."""
        return any(self._now(*x) == k for x in these)

    def _next_due(self) -> list[dict[str, Any]]:
        """The first message of every conversation, unless it is being sent or has to wait. Call with _queue_lock held.

        One that needs the user does not block the ones behind it.
        """
        seen: set[tuple[str, str]] = set()
        out = []
        now = time.monotonic()
        for it in self._queue:
            k = self._now(it["tool"], it["session_id"])
            if k in seen or self._waits_for_user(it):
                continue
            seen.add(k)
            if not self._on(k, self._inflight_sends) and it.get("next_try", 0.0) <= now:
                out.append(it)
        return out

    def _queue_loop(self) -> None:
        while True:
            with self._queue_lock:
                pending = bool(self._queue)
            self._queue_kick.wait(0.8 if pending else 2.2)
            self._queue_kick.clear()
            if self._stop_evt.is_set():
                break
            now = time.monotonic()
            with self._queue_lock:
                due = [(it, (it["tool"], it["session_id"])) for it in self._next_due() if not self._on(self._now(it["tool"], it["session_id"]), self._asking)]
                self._asking.update(k for _, k in due)
                lost = [it for it in self._queue if it.get("code") == "submit_unconfirmed" and it.get("state") == "held" and it.get("looks", 0) < 9 and it.get("look_at", 0.0) <= now]
                for it in lost:
                    it["looks"] = it.get("looks", 0) + 1
                    it["look_at"] = now + 2.0 ** it["looks"]
            # One slow window must not keep the other conversations waiting.
            for do, items in ((self._send_by_itself, due), (self._look_again, [(it,) for it in lost])):
                for args in items:
                    threading.Thread(target=do, args=args, daemon=True, name="dp-hub-send").start()

    def _send_by_itself(self, item: dict[str, Any], asking: tuple[str, str] = ("", "")) -> None:
        adapter = self.adapters.get(item["tool"])
        waits = item.get("after_turn") or not getattr(adapter, "joins_running_turn", False)  # else it is read at the next step, as if Enter was pressed there
        try:
            if item.get("seen") and callable(getattr(adapter, "follow", None)):
                item["seen"] = adapter.follow(item["session_id"], item["seen"])
            if waits and callable(getattr(adapter, "is_busy", None)) and adapter.is_busy(item["session_id"]):
                return
            self._send_queued(item, wait_turn=bool(waits))
        except Exception:
            return  # a failed look gives no permission to interrupt a running turn
        finally:
            with self._queue_lock:
                self._asking.discard(asking)

    def _send_queued(self, item: dict[str, Any], title: str = "", first: Any = None, wait_turn: bool = False) -> dict[str, Any] | None:
        """Send one queued message. None when it is no longer there or its conversation is already sending.

        `first` runs once the message is marked as on its way (a second tap must not stop the conversation again); when it
        fails, the message goes back to waiting. Whatever happens, the conversation is free again afterwards.
        """
        k, started, why = (item["tool"], item["session_id"]), time.monotonic(), item.get("code")
        with self._queue_lock:
            if self._on(self._now(*k), self._inflight_sends) or not any(x is item for x in self._queue):
                return None
            self._inflight_sends.add(k)
            item.update(state="sending", tried_ms=int(time.time() * 1000), tries=int(item.get("tries") or 0) + 1)
            item["title"] = title or item.get("title", "")
            item.pop("reason", None)
            self._save_queue()
        going = first is None
        try:
            res = first() if first else {"ok": True}
            going = bool(res.get("ok"))
            if going:
                res = self._deliver(item, wait_turn=wait_turn)
        except Exception as exc:
            res = dict(_UNSURE) if going else {"ok": False, "code": "exception", "error": str(exc)[:200]}
        code = str(res.get("code") or "")
        with self._queue_lock:
            self._inflight_sends.discard(k)
            if not going:
                item.update(state="waiting", tries=item["tries"] - 1)
            elif code == "still_running":  # it was out of sight, and is still at it
                item.update(state="waiting", tries=item["tries"] - 1, next_try=time.monotonic() + 10.0)
            elif res.get("ok"):
                self._queue = [x for x in self._queue if x is not item]
                self._just_out.append((time.monotonic(), item))
                for x in self._queue:  # what was in its way is out of the way of those behind it, too
                    if why and why not in ("stale", "submit_unconfirmed") and x.get("code") == why and time.time() - int(x.get("queued_at") or 0) / 1000 < _STALE_QUEUE_S and self._waits_for_user(x) and self._now(x["tool"], x["session_id"]) == self._now(*k):
                        x.update(state="waiting", tries=0, next_try=0.0)
            elif code in focus.HOLD_REASONS:
                item["tries"] = 0
                self._hold(item, code, focus.HOLD_REASONS[code], retry_in=focus.RETRY_S[code])
            elif code in _NEEDS_LOOK or item["tries"] >= _MAX_TRIES:
                self._hold(item, code, str(res.get("error") or "没发出去"))
            else:
                self._hold(item, code, str(res.get("error") or "没发出去，正在重试"), retry_in=1.0 * item["tries"])
            self._save_queue()
        if res.get("ok"):
            self.invalidate_sessions(item["tool"])
        self.note("queued_send", {**item, "client_msg_id": item.get("client_id")}, res, started)
        return res

    def _queued_in(self, tool: str, session_id: str) -> list[dict[str, Any]]:
        """Call with _queue_lock held."""
        here = self._now(tool, session_id)
        return [x for x in self._queue if x["tool"] == tool and self._now(tool, x["session_id"]) == here]

    def queued_count(self, tool: str, session_id: str) -> int:
        with self._queue_lock:
            return len(self._queued_in(tool, session_id))

    def has_pending_send(self, tool: str, session_id: str) -> tuple[bool, int]:
        with self._queue_lock:
            q_cnt = sum(1 for x in self._queued_in(tool, session_id) if not self._waits_for_user(x))
            inflight = self._on(self._now(tool, session_id), self._inflight_sends)
            return (q_cnt > 0 or inflight), (q_cnt if q_cnt > 0 else (1 if inflight else 0))

    @staticmethod
    def _for_phone(x: dict[str, Any], sending: bool) -> dict[str, Any]:
        """Without the paths of files on this computer."""
        return {
            "id": x["id"],
            "text": x["text"],
            "attachment_count": int(x.get("attachment_count") or len(x.get("attachments") or [])),
            "queued_at": int(x.get("queued_at") or 0),
            "client_msg_id": str(x.get("client_id") or ""),  # the phone may not know that it arrived
            "sending": sending,
            "held": str(x.get("reason") or "") if x.get("state") == "held" else "",
        }

    def list_queued(self, tool: str, session_id: str) -> list[dict[str, Any]]:
        with self._queue_lock:
            return [self._for_phone(x, x.get("state") == "sending") for x in self._queued_in(tool, session_id)]

    def _on_its_way(self, tool: str, session_id: str, res: dict[str, Any]) -> list[dict[str, Any]]:
        """Out of the queue, but not to be seen in the conversation yet: for those moments it would be nowhere on the phone."""
        here, now = self._now(tool, session_id), time.monotonic()
        said = [m.get("markdown") for m in res["messages"][-12:] if m.get("role") == "user"] + [w.get("text") for w in res.get("waiting") or []]
        said = [uimap.squash(x) for x in [*said, *(res.get("desktop_queued") or [])]]

        def ours(it: dict[str, Any]) -> bool:
            return it["tool"] == tool and self._now(tool, it["session_id"]) == here

        with self._queue_lock:
            self._just_out = [(at, it) for at, it in self._just_out if now - at < 6.0 and not (ours(it) and any(uimap.squash(it["text"])[:40] in x for x in said))]
            return [self._for_phone(it, True) for _, it in self._just_out if ours(it)]

    def invalidate_sessions(self, tool: str | None = None) -> None:
        with self._cache_lock:
            for name in ([tool] if tool else self.adapters):
                if name in self._tool_epoch:
                    self._tool_epoch[name] += 1
                self._tool_cache.pop(name, None)

    def _peek_available(self) -> bool:
        now = time.monotonic()
        if self._peek_probe_cache[0] and now - self._peek_probe_cache[0] < 60.0:
            return self._peek_probe_cache[1]
        ok = ui_bridge.is_supported() if platform.system() == "Windows" else bool(screen.state().get("allowed"))
        self._peek_probe_cache = (now, ok)
        return ok

    def ping(self) -> dict[str, Any]:
        tools_info = []
        self.refresh_agents()
        now_open = {n: ad for n, ad in self.adapters.items() if not _generic(ad)}
        for name, ad in self.adapters.items():
            if _generic(ad) and ad.open:  # without reading its window
                tools_info.append({"tool": name, "label": ad.label, "installed": True, "running": True, "can_send": True, "send_mode": "any_app", "generic": True})
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {ex.submit(ad.detect): name for name, ad in now_open.items()}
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
            "peek_available": platform.system() in ("Darwin", "Windows") and self._peek_available(),
            "cert_sha256": self.cert_sha256,
            "uptime_s": int(time.time() - self.started_at),
        }

    def wake(self, _body: dict[str, Any]) -> dict[str, Any]:
        """Switch the display on: the phone is about to look at it, and nobody is at the computer to do so. again_s: call
        this that often while you look. Only on Windows, where the program that sends the picture does not see to it."""
        if platform.system() == "Windows":
            return {"ok": ui_bridge.wake(), "again_s": 60}
        return {"ok": platform.system() != "Darwin" or screen.wake()}

    def permissions(self, body: dict[str, Any]) -> dict[str, Any]:
        """What macOS lets this process do; a terminal would only learn about itself. ask: have macOS ask the user."""
        if platform.system() != "Darwin":
            return {"ok": True, "accessibility": True, "screen_recording": True}
        ask = bool(body.get("ask"))
        return {"ok": True, "accessibility": bool(ax_bridge.run_ax("trust", *(["--ask"] if ask else []), timeout=8.0).get("trusted")),
                "screen_recording": bool(screen.state(ask).get("allowed"))}

    def rotate_token(self) -> dict[str, Any]:
        new_tok = rotate_hub_token()
        self.token = new_tok
        return {"ok": True, "new_token": new_tok, "cert_sha256": self.cert_sha256}

    def list_sessions(self, tool: str = "", query: str = "", only_attention: bool = False, limit: int = 50, fresh: bool = False) -> dict[str, Any]:
        limit = max(1, min(100, limit))
        if self._adapter(tool) and not only_attention:
            try:
                rows = self._tool_rows(tool, max(limit, 35), fresh)
                tools_status = {tool: {"ok": True, "count": len(rows)}}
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
                "sessions": rows[:limit],
                "counts": {tool: len(rows)},
                "tools_status": tools_status,
                "agents": self.known_agents(),
            }

        rows_by_tool, tools_status = self._all_rows(fresh)
        # Keep tie order and response serialization stable across cache hits/misses.
        names = list(self.adapters)
        all_sessions = sort_sessions([row for name in names for row in rows_by_tool.get(name, [])])
        tools_status = {name: tools_status.get(name, {"ok": True, "count": 0}) for name in names}
        counts = {
            "all": len(all_sessions),
            "attention": sum(1 for s in all_sessions if s.get("attention") or s.get("status") in ATTENTION_STATUSES or s.get("unread")),
            **{name: len(rows_by_tool.get(name, [])) for name in names},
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
            "sessions": filtered[:limit],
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
        known: str = "",
    ) -> dict[str, Any]:
        """known="<seq>:<key>" names the last finished message the phone holds. If it is still that message, everything
        after it is returned (after_seq=<seq>); if not (the list was rebuilt, the app shows another conversation), the
        whole tail is, so two different lists are never merged by number."""
        if known and before_seq <= 0:
            seq_txt, _, key = known.partition(":")
            known_seq = int(seq_txt) if seq_txt.isdigit() else 0
            if known_seq > 0:
                res = self.read_session(tool, session_id, limit=limit, from_seq=known_seq, compact=compact)
                msgs = res.get("messages") or []
                if res.get("ok") and msgs and int(msgs[0].get("seq") or 0) == known_seq and msgs[0].get("key") == key:
                    rest = msgs[1:]
                    return {**res, "messages": rest, "after_seq": known_seq, "first_seq": int(rest[0]["seq"]) if rest else 0}
            return self.read_session(tool, session_id, limit=limit, compact=compact)
        adapter = self._adapter(tool)
        if not adapter:
            return {"ok": False, "code": "app_not_running", "error": "电脑上没有打开这个软件"}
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
                keys = [message_key(m) for m in msgs]
                msgs = compact_messages(msgs, keep_full_tail=0 if eff_before > 0 else 1)
                res["messages"] = [{**m, "key": k} for m, k in zip(msgs, keys)]
                res["compact"] = True
            else:
                res["messages"] = msgs
            qitems = self.list_queued(tool, session_id)
            res["queued_items"] = self._on_its_way(tool, session_id, res) + qitems
            res["queued_count"] = len(qitems)
            # Phones before App 1.21.8 only know the plain texts.
            res.setdefault("desktop_queued", [w["text"] or f"电脑上排着的一条（{w['chars']} 字）" for w in res.get("waiting") or []])
            res["can_stop"] = callable(getattr(adapter, "stop_session", None))
            res["joins"] = bool(getattr(adapter, "joins_running_turn", False))
        return res

    def read_image(self, tool: str, session_id: str, ref: str, side: int) -> dict[str, Any]:
        load = getattr(self.adapters.get(tool), "load_image", None)
        at = images.split_ref(ref)
        if not callable(load) or not at:
            return {"ok": False, "code": "image_gone", "error": "没有这张图"}
        return images.preview(f"{tool}|{session_id}|{ref}", side, lambda: load(session_id, *at))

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

    def _pick_default_session(self, rows: list[dict[str, Any]], want_id: str = "") -> dict[str, Any] | None:
        if not rows:
            return None
        if want_id:
            for r in rows:
                if str(r.get("id") or "") == want_id:
                    return r
        if getattr(self.adapters.get(str(rows[0].get("tool") or "")), "reads_screen", False):
            return next((r for r in rows if r.get("is_active")), None)  # reading another one would switch the computer's window
        for r in rows:
            if str(r.get("status") or "") == STATUS_RUNNING:
                return r
        return max(rows, key=lambda x: int(x.get("updated_ms") or 0))

    def _summarize_tool_states(self, rows_by_tool: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
        """One word for each tab. An app waiting for the user comes first; a failure only counts while it is news."""
        now = time.time() * 1000
        rank = {STATUS_IDLE: 0, STATUS_ERROR: 1, STATUS_RUNNING: 2, STATUS_WAITING_USER: 3}
        states: dict[str, str] = {k: STATUS_IDLE for k in self.adapters}
        for t in states:
            for r in rows_by_tool.get(t) or []:
                st = str(r.get("status") or "")
                if rank.get(st, 0) > rank[states[t]] and (st != STATUS_ERROR or now - int(r.get("updated_ms") or now) < 12 * 3600_000):
                    states[t] = st
        return states

    def bootstrap(self, tool: str, session_id: str = "", limit: int = 18, fresh: bool = False, compact: bool = False) -> dict[str, Any]:
        """Single round-trip load: returns sessions list, default/selected detail, and 4-AI status dots."""
        t = (tool or "").strip().lower()
        if t and not self._adapter(t):  # not open since this program started: the phone moves on to one that is
            with self._cache_lock:
                states = self._summarize_tool_states({k: tc[1] for k, tc in self._tool_cache.items()})
            return {
                "ok": True, "tool": t, "trouble": "电脑上没有打开这个软件", "agents": self.agent_rows(states), "host_name": self.host_name,
                "sessions": [], "active_id": "", "detail": None, "tools_status": states, "cert_sha256": self.cert_sha256,
            }
        if not t:
            return {"ok": False, "error": "没说是哪个 AI 工具"}
        threading.Thread(target=self.refresh_agents, daemon=True).start()  # what was opened since shows with the next status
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
        states = self._summarize_tool_states(rows_by_tool)
        why = str((s_res.get("tools_status") or {}).get(t, {}).get("error") or "")
        return {
            "ok": True,
            "tool": t,
            **({"trouble": why} if why else {}),
            "agents": self.agent_rows(states),
            "host_name": self.host_name,
            "sessions": rows,
            "active_id": active_id,
            "detail": detail,
            "tools_status": states,
            "cert_sha256": self.cert_sha256,
        }

    def prefetch_all(self, limit: int = 12, exclude: str = "", headers_only: bool = False, compact: bool = True) -> dict[str, Any]:
        """One-shot gzipped warm-up of AI apps' sessions and optional compact conversation tails."""
        lim = max(1, min(30, int(limit)))
        excl = (exclude or "").strip().lower()
        tools_out: dict[str, Any] = {}
        rows_by_tool: dict[str, list[dict[str, Any]]] = {}

        self.refresh_agents()
        targets = [name for name in self._in_use() if name != excl]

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

        states = self._summarize_tool_states(rows_by_tool)
        return {
            "ok": True,
            "host_name": self.host_name,
            "tools": tools_out,
            "tools_status": states,
            "agents": self.agent_rows(states),
            "cert_sha256": self.cert_sha256,
        }

    def tools_status_summary(self) -> dict[str, Any]:
        """Which AI apps are there and what each is doing, for the tabs of the phone page."""
        rows_by_tool, _ = self._all_rows()
        states = self._summarize_tool_states(rows_by_tool)
        return {"ok": True, "tools": states, "agents": self.agent_rows(states)}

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

    def _is_busy(self, adapter: Any, session_id: str) -> bool:
        fn = getattr(adapter, "is_busy", None)
        try:
            return bool(fn(session_id)) if callable(fn) else False
        except Exception:
            return False

    def _stop_and_wait(self, adapter: Any, session_id: str, title: str = "") -> dict[str, Any]:
        """ok only when the running turn really ended: sending into a turn that still runs is not what was asked."""
        if not callable(getattr(adapter, "stop_session", None)):
            return {"ok": False, "code": "unsupported", "error": "该工具暂不支持远程中断"}
        res = self._stop(adapter, session_id, title)
        if res.get("code") in ("app_hung", "ax_timeout") and _generic(adapter):
            return res  # nothing can be seen of it, so nothing says that it is over
        if not res.get("ok"):
            # It may simply have finished by itself. The app's own window knows better than the record of the conversation.
            done = res.get("code") == "not_generating" or not self._is_busy(adapter, session_id)
            return {"ok": True, "stopped": False} if done else res
        if getattr(adapter, "joins_running_turn", False):
            return res  # its own queued message may be running already; ours can join that
        if not self._wait_until_idle(adapter, session_id, max_wait_s=4.0):
            return {**res, "ok": False, "code": "still_running", "error": "已点停止，但它还没停下来"}
        return res

    def _stop(self, adapter: Any, session_id: str, title: str = "") -> dict[str, Any]:
        """Press stop once. Apps start their own queued message right after a stop; a second tap would kill that one."""
        k = (id(adapter), session_id)
        with self._stop_lock:
            mine = self._stop_locks.setdefault(k, threading.Lock())
        with mine:  # another conversation can be stopped meanwhile
            at, res = self._last_stop.get(k, (0.0, {}))
            if time.monotonic() - at < 2.0:
                return {x: v for x, v in res.items() if x != "withdrawn"}
            res = _call(adapter.stop_session, session_id, title=title)
            code = str(res.get("code") or "")
            tool = str(getattr(adapter, "tool", ""))
            window = self._by_window(tool, code)
            there = self._in_window(tool, session_id, title) if window is not None else {}
            if there.get("title"):
                again = window.stop_session(session_id, ended=lambda: not self._is_busy(adapter, session_id), **there)
                res = again if again.get("ok") or again.get("code") == "wrong_conversation" or code in _NO_OWN_WAY else res
            elif window is None:
                res = self._not_open(tool, res)
            if res.get("ok"):
                self._last_stop[k] = (time.monotonic(), res)
        return res

    @staticmethod
    def _with_withdrawn(stop_res: dict[str, Any], text: str) -> str:
        """Stopped before any answer, an app takes the last message back out. It goes along with the next one, not away."""
        back = str(stop_res.get("withdrawn") or "").strip()
        return f"{back}\n\n{text}".strip() if back else text

    def _enqueue_item(
        self,
        tool: str,
        session_id: str,
        title: str,
        text: str,
        force_clear: bool,
        attachments: list[str],
        client_id: str = "",
        hold: str = "",
        after_turn: bool = False,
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
            "client_id": client_id or secrets.token_hex(12),
            "state": "waiting",
        }
        if after_turn:
            item["after_turn"] = True
        seen = getattr(self.adapters.get(tool), "seen", None)
        if callable(seen) and (now := seen(session_id)) is not None:
            item["seen"] = now
        if hold:
            self._hold(item, hold, focus.HOLD_REASONS[hold], retry_in=5.0)
        with self._queue_lock:
            self._queue.append(item)
            self._save_queue()
        self._queue_kick.set()
        qitems = self.list_queued(tool, session_id)
        return {
            "ok": True,
            "queued": True,
            "queue_id": qid,
            "transport": f"{tool}_queued",
            "queued_items": qitems,
            "queued_count": len(qitems),
            "held": focus.HOLD_REASONS.get(hold, ""),
            "message": focus.HOLD_REASONS.get(hold) or "已加入发送队列，当前回合完成后自动发送",
        }

    def _once(self, do: str, body: dict[str, Any], work: Any) -> dict[str, Any]:
        """Run work once per message id; a repeat (the phone lost the answer) gets the first run's result. The same id for
        another app is another message."""
        client_id = str(body.get("client_msg_id") or "").strip()[:80]
        if not client_id:
            return work("")
        key = (do, str(body.get("tool") or "").strip().lower(), client_id)
        with self._done_lock:
            hit = self._done.get(key)
            if hit is None:
                while len(self._done) >= 300:
                    self._done.pop(next(iter(self._done)))
                mine = (threading.Event(), {})
                self._done[key] = mine
        if hit is not None:
            if not hit[0].wait(50.0):
                return {"ok": False, "code": "in_progress", "error": "这条还在发，稍等"}
            return dict(hit[1])
        try:
            mine[1].update(work(client_id))
        except Exception:
            mine[1].update(_UNSURE)
        mine[0].set()
        if not mine[1].get("ok") and mine[1].get("code") != "submit_unconfirmed":
            # Certainly not sent: the same message may be tried again.
            with self._done_lock:
                self._done.pop(key, None)
        return dict(mine[1])

    def send_message(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._once("send", body, lambda client_id: self._send_message(body, client_id))

    def _send_message(self, body: dict[str, Any], client_id: str) -> dict[str, Any]:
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
        adapter = self._adapter(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}

        def enqueue(hold: str = "") -> dict[str, Any]:
            return self._enqueue_item(tool, session_id, title, text, force_clear, attachments, client_id, hold, bool(body.get("after_turn")))

        if mode == "queue":
            return enqueue()
        interrupted = False
        if mode == "interrupt":
            if self._is_busy(adapter, session_id):
                stop_res = self._stop_and_wait(adapter, session_id, title=title)
                text = self._with_withdrawn(stop_res, text)
                if str(stop_res.get("code") or "") in focus.HOLD_REASONS:
                    return enqueue()  # cannot be stopped right now: goes out when the turn ends
                if not stop_res.get("ok"):
                    return {
                        **stop_res,
                        "ok": False,
                        "code": stop_res.get("code", "interrupt_failed"),
                        "error": stop_res.get("error") or "无法中断当前回合，可改为「排队发送」",
                    }
                interrupted = True
        elif queue_if_busy and self._is_busy(adapter, session_id):
            return enqueue()

        k = (tool, session_id)
        with self._queue_lock:
            # Something of this conversation is on its way or waiting: keep the order.
            behind = mode != "interrupt" and (self._on(self._now(*k), self._inflight_sends) or any(not self._waits_for_user(x) for x in self._queued_in(tool, session_id)))
            if not behind:
                self._inflight_sends.add(k)
        if behind:
            return enqueue()
        try:
            res = self._deliver(
                {
                    "tool": tool,
                    "session_id": session_id,
                    "text": text,
                    "title": title,
                    "force_clear": force_clear,
                    "attachments": attachments,
                    "client_id": client_id or secrets.token_hex(12),
                },
                auto_mentions=bool(body.get("auto_mentions")),
            )
        finally:
            with self._queue_lock:
                self._inflight_sends.discard(k)
        if res.get("ok"):
            self.invalidate_sessions(tool)
            if interrupted:
                res["interrupted"] = True
        elif str(res.get("code") or "") in focus.HOLD_REASONS:
            return enqueue(str(res["code"]))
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
        if queue_id.startswith("app:"):  # not ours: it waits in the desktop app itself
            fn = getattr(self.adapters.get(tool), "waiting_action", None)
            if not callable(fn):
                return {"ok": False, "code": "unsupported", "error": "这个软件里排着的消息只能在电脑上处理"}
            return {**fn(session_id, queue_id, action), "action": action}

        with self._queue_lock:
            item = next(
                (
                    it
                    for it in self._queue
                    if it["id"] == queue_id and (not tool or it["tool"] == tool) and (not session_id or self._now(it["tool"], it["session_id"]) == self._now(it["tool"], session_id))
                ),
                None,
            )
            if item and item.get("state") == "sending" and action == "cancel":
                return {"ok": False, "code": "sending", "error": "这条正在发出，来不及撤了"}
            if item and action == "cancel":
                self._queue = [x for x in self._queue if x is not item]
                self._save_queue()
        if not item:
            return {"ok": False, "code": "queue_item_not_found", "error": "该排队消息已发送或已取消"}

        t = item["tool"]
        sid = item["session_id"]
        if item.get("state") == "sending":  # asked for now, and on its way already; if it fails it is back in the list
            return {"ok": True, "action": "send_now", "on_its_way": True, "queued_items": self.list_queued(t, sid)}
        if action == "cancel":
            with self._done_lock:  # taken back: sent once more it is meant, whatever its id
                self._done.pop(("send", t, str(item.get("client_id") or "")), None)
            qitems = self.list_queued(t, sid)
            return {
                "ok": True,
                "action": "cancel",
                "cancelled_text": item["text"],
                "attachment_ids": [Path(p).name for p in item.get("attachments") or []],
                "queued_items": qitems,
                "queued_count": len(qitems),
            }

        # send_now: into the running turn where the app reads it at the next step, otherwise stop first. Whatever fails,
        # the message stays in the queue.
        adapter = self._adapter(t)
        want_title = title or item.get("title", "")
        # "Now" means now: a draft in the text box is put aside and put back. (Stopping the turn and then refusing to send
        # because of the draft would be the worst of both.)
        item["force_clear"] = True
        if item.get("seen") and callable(getattr(adapter, "vouched", None)):
            item["seen"] = adapter.vouched(sid, item["seen"])
        stops = self._is_busy(adapter, sid) and (bool(body.get("interrupt")) or not getattr(adapter, "joins_running_turn", False))

        def stop_first() -> dict[str, Any]:
            stop_res = self._stop_and_wait(adapter, sid, title=want_title)
            item["text"] = self._with_withdrawn(stop_res, item["text"])
            return stop_res

        res = self._send_queued(item, title=want_title, first=stop_first if stops else None)
        qitems = self.list_queued(t, sid)
        if res is None:
            res = {"ok": False, "code": "sending", "error": "这个会话正在发上一条，发完就轮到它"}
        if not res.get("ok"):
            return {
                "ok": False,
                "code": res.get("code", "send_now_failed"),
                "error": res.get("error") or "插队发送失败，消息已保留在队列中",
                "queued_items": qitems,
                "queued_count": len(qitems),
            }
        return {**res, "action": "send_now", "interrupted": stops, "queued_items": qitems, "queued_count": len(qitems)}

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
        return _ask_again(res, "没点成")

    def list_models(self, tool: str, live: bool = False) -> dict[str, Any]:
        t = (tool or "").strip().lower()
        adapter = self.adapters.get(t)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{t}"}
        fn = getattr(adapter, "list_models", None)
        if not callable(fn):
            return {"ok": True, "tool": t, "current_model": "", "models": []}
        return _call(fn, live=live)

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
        return self._once("new", body, lambda client_id: self._create_session(body, client_id))

    def _create_session(self, body: dict[str, Any], client_id: str) -> dict[str, Any]:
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
        started_ms = int(time.time() * 1000)
        try:
            res = _call(
                adapter.create_session,
                text=text,
                title=title,
                attachments=attachments or None,
                model=model,
                mode=mode,
                auto_mentions=auto_mentions,
                client_id=client_id,
            )
        except Exception as exc:
            res = {"ok": False, "code": "exception", "error": str(exc)[:200]}
        code = str(res.get("code") or "")
        window = self._by_window(tool, code)
        if window is not None:
            again = window.create_session(text, attachments=attachments or None, model=model)
            if again.get("ok") or again.get("code") == "submit_unconfirmed" or code in _NO_OWN_WAY:
                res = {**again, "session_id": ""}
        else:
            res = self._not_open(tool, res)
        if str(res.get("code") or "") in {"submit_unconfirmed", *_LOST_ANSWER}:  # its own record may tell
            made = "" if _generic(adapter) else self._made(tool, text, started_ms, 2.0)
            res = {"ok": True, "transport": "confirmed_by_record", "session_id": made} if made else {**_UNSURE, "error": "没确认新对话建没建成，先看一眼对话列表再决定要不要重发"}
        if res.get("ok"):
            self.invalidate_sessions(tool)
            if not res.get("session_id"):
                res["session_id"] = self._made(tool, text, started_ms)
        return _ask_again(res, "新对话没建成")

    def _made(self, tool: str, text: str, started_ms: int, wait_s: float = 5.0) -> str:
        """The number of a conversation just made, out of the app's own records: the new one my text stands in. Without
        it the phone would go on showing another one."""
        probe = re.sub(r"\s+", "", text)[:60]
        deadline = time.monotonic() + wait_s
        while probe:
            with contextlib.suppress(Exception):
                for r in self._tool_rows(tool, 6, fresh=True):
                    if int(r.get("updated_ms") or 0) < started_ms - 2000:
                        continue
                    said = self.adapters[tool].read_session(str(r["id"]), limit=4).get("messages") or []
                    if any(m.get("role") == "user" and probe in re.sub(r"\s+", "", str(m.get("markdown") or "")) for m in said):
                        return str(r["id"])
            if time.monotonic() > deadline:
                break
            time.sleep(0.4)
        return ""

    def stop_session(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool") or "").strip().lower()
        session_id = str(body.get("session_id") or "").strip()
        title = str(body.get("title") or "").strip()
        adapter = self.adapters.get(tool)
        if not adapter:
            return {"ok": False, "code": "unknown_tool", "error": f"未知的 AI 工具：{tool}"}
        if not callable(getattr(adapter, "stop_session", None)):
            return {"ok": False, "code": "unsupported", "error": f"{tool} 暂不支持远程停止"}
        res = self._stop(adapter, session_id, title)
        if res.get("ok"):
            self.invalidate_sessions(tool)
        return _ask_again(res, "没停成")

    def watch_wait(self, body: dict[str, Any], wait_s: float, phone: str = "") -> dict[str, Any]:
        """watch_check, answered only when something is done or the time is up: a phone in a pocket then sleeps instead
        of asking every few seconds. A newer question of the same phone ends the older one."""
        with self._watch_lock:
            turn = self._watch_turn[phone] = self._watch_turn.get(phone, 0) + 1
        deadline = time.monotonic() + min(wait_s, _MAX_WATCH_S)
        items = [x for x in body.get("items") or [] if isinstance(x, dict)]
        while True:
            # Looking at some means reading their window.
            pause = 3.0 if any(getattr(self.adapters.get(str(x.get("tool") or "").strip().lower()), "reads_screen", False) for x in items) else 1.0
            res = self.watch_check({"items": items})
            rows = res.get("results") or []
            left = deadline - time.monotonic()
            if not rows or any(r["done"] for r in rows) or left <= 0 or self._watch_turn.get(phone) != turn:
                return {**res, "held": True}
            for x in items:  # what is learned while waiting counts for the next look, as if the phone had asked again
                r = next((r for r in rows if r["watch_id"] == str(x.get("watch_id") or "")), None)
                if r:
                    x.update(saw_running=r["saw_running"], session_id=r["session_id"] or x.get("session_id"), title=r["title"] or x.get("title"))
            if self._stop_evt.wait(min(pause, left)):
                return {**res, "held": True}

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
            saw_running = bool(raw.get("saw_running"))
            if not self._adapter(tool, 20.0):  # not open since this program started: nothing to say yet, but no reason to ask all the time
                results.append({
                    "watch_id": wid, "tool": tool, "session_id": sid, "title": title,
                    "status": "idle", "saw_running": saw_running, "done": False,
                    "kind": "", "preview": "", "latest_seq": baseline_seq, "queued_count": 0,
                })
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

            shown = getattr(self.adapters[tool], "read_shown", None)
            res = shown(sid, limit=8) if callable(shown) else self.read_session(tool, sid, limit=8)
            if not res.get("ok"):
                results.append({
                    "watch_id": wid, "tool": tool, "session_id": sid, "title": title,
                    "status": "running", "saw_running": saw_running, "done": False,
                    "kind": "", "preview": "", "latest_seq": baseline_seq, "queued_count": 0,
                })
                continue

            sess = res.get("session") or {}
            # Many apps give a conversation its name after the first answer; the phone has it under the new one by then.
            # (Gemini calls whatever is open "active": that would be another one as soon as somebody goes there.)
            if callable(getattr(self.adapters[tool], "id_now", None)):
                sid, title = str(sess.get("id") or sid), str(sess.get("title") or title)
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
            cur_plain = clean_preview(raw_md, 110) if has_md else ""
            if baseline_seq == 0 and baseline_user_seq == 0:
                is_new_turn = bool(latest_asst_any) and is_after_user
            elif latest_seq > baseline_seq and is_after_user:
                is_new_turn = True
            elif (
                tool == "gemini"
                and is_after_user
                and has_md
                and not _same_answer(raw_md, baseline_prev)
                and (saw_running or age_ms >= 5500)
            ):
                is_new_turn = True
            else:
                is_new_turn = False

            silent = False
            if is_new_turn and has_md:
                preview = cur_plain
            elif is_new_turn and has_thinking_or_steps and now_ms - int(sess.get("updated_ms") or 0) < 20_000:
                # The turn has only just ended: its text may still be on the way to the record.
                status = STATUS_RUNNING
                preview = ""
            elif is_new_turn and has_thinking_or_steps:
                silent, preview = True, "它停下了，这一轮一个字没写。想让它接着说，回一句「继续」"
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
                known = latest_asst_any and latest_asst_any.get("role") == "error" and 0 < latest_seq <= baseline_seq  # the one the phone went on after
                if is_new_turn or has_new_user or saw_running and not known or (baseline_seq == 0 and baseline_user_seq == 0):
                    done = True
                    kind = "error"
                    if not preview:
                        preview = "会话执行出错，点开查看详情"
            elif status in ("idle", "done"):
                if is_new_turn and preview:
                    done = True
                    kind = "silent" if silent else "done"  # an App that does not know the word takes it for "done"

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
        known = False  # it has shown the token

        def setup(self) -> None:
            super().setup()
            try:
                self.request.settimeout(30.0)
            except OSError:
                pass

        def end_headers(self) -> None:
            if self.known and service.addresses and 0 <= time.time() - service._addresses_at < 90.0:  # older ones may be those of yesterday
                self.send_header("X-DailyPilot-At", service.addresses)
            super().end_headers()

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
            self.send_header("X-DailyPilot-Once", "1")  # a repeated client_msg_id is carried out once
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
            self.known = False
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
            self.known = True
            return True

        def do_GET(self) -> None:  # noqa: N802
            if service.pairing.get(self) or not self._authorize():
                return
            service.touch_activity()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)

            def qstr(k: str, default: str = "") -> str:
                vals = q.get(k)
                return vals[0] if vals else default

            service.use(qstr("tool").lower())

            def qint(k: str, default: int) -> int:
                try:
                    return int(qstr(k, str(default)))
                except ValueError:
                    return default

            try:
                if path == "/hub/ping":
                    self._send_json(200, service.ping())
                    return
                if path == "/hub/remote":
                    from daily_pilot.pc.host import remote_state

                    self._send_json(200, remote_state(secret=isinstance(self.connection, ssl.SSLSocket)))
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
                    known = qstr("known")

                    res = service.read_session(
                        tool=tool,
                        session_id=sid,
                        limit=lim,
                        after_seq=after_seq,
                        from_seq=from_seq,
                        before_seq=before_seq,
                        compact=compact,
                        known=known,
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
                            if service._stop_evt.wait(min(0.3, max(0.0, deadline - time.monotonic()))):
                                break
                            res = service.read_session(
                                tool=tool,
                                session_id=sid,
                                limit=lim,
                                after_seq=after_seq,
                                from_seq=from_seq,
                                before_seq=before_seq,
                                compact=compact,
                                known=known,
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
                if path == "/hub/image":
                    res = service.read_image(qstr("tool").lower(), qstr("id"), qstr("ref"), qint("side", images.SMALL))
                    self._send_json(200 if res.get("ok") else 404, res)
                    return
                if path == "/hub/models":
                    live = qstr("live").lower() in ("1", "true", "yes")
                    res = service.list_models(tool=qstr("tool").lower(), live=live)
                    self._send_json(200 if res.get("ok") else 404, res)
                    return
                if path == "/hub/windows":
                    self._send_json(200, service.list_windows())
                    return
                if path == "/hub/agents":
                    self._send_json(200, service.agents(others=qstr("others") == "1"))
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
            if service.pairing.post(self) or not self._authorize():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path != "/hub/watch_check":  # a phone in a pocket, waiting for an answer, looks at no list
                service.touch_activity()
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

            if path != "/hub/watch_check":
                service.use(str(body.get("tool") or "").strip().lower())
            wait = (urllib.parse.parse_qs(parsed.query).get("wait") or ["0"])[0]
            wait_s = float(wait) if wait.isdigit() else 0.0
            do = {
                "/hub/send": service.send_message,
                "/hub/mode": service.set_mode,
                "/hub/new": service.create_session,
                "/hub/stop": service.stop_session,
                "/hub/queue/action": service.queue_action,
                "/hub/agents": service.choose_agent,
                "/hub/agents/fix": service.fix_agent,
                "/hub/desktop/action": service.desktop_action,
                "/hub/watch_check": (lambda b: service.watch_wait(b, wait_s, self.client_address[0])) if wait_s else service.watch_check,
                "/hub/rotate_token": lambda _body: service.rotate_token(),
                "/hub/permissions": service.permissions,
                "/hub/wake": service.wake,
            }.get(path)
            if not do:
                self._send_json(404, {"ok": False, "error": f"unknown route: {path}"})
                return
            started = time.monotonic()
            try:
                res = do(body)
                code = 200 if res.get("ok") or path == "/hub/rotate_token" else 400 if path == "/hub/watch_check" else 409
            except Exception as exc:
                res, code = {"ok": False, "error": str(exc)[:240]}, 500
            if path != "/hub/watch_check":
                service.note(path[5:], body, res, started)
            self._send_json(code, res)

    return HubHandler


class HubServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # there it would let a second Hub sit on the same port
    daemon_threads = True
    ssl_ctx: ssl.SSLContext | None = None

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        if self.ssl_ctx is not None:
            try:
                orig_to = request.gettimeout()
                request.settimeout(2.0)
                first = request.recv(1, socket.MSG_PEEK)
                if first == b"\x16":
                    request.settimeout(10.0)
                    request = self.ssl_ctx.wrap_socket(request, server_side=True)
                request.settimeout(orig_to)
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


def create_server(host: str = "0.0.0.0", port: int = HUB_DEFAULT_PORT, token: str | None = None, adapters: dict[str, Any] | None = None, enable_tls: bool = True, queue_path: Path | None = None) -> tuple[HubServer, HubService]:
    resolved_token = token if token is not None else get_or_create_hub_token()
    service = HubService(adapters=adapters, token=resolved_token, queue_path=queue_path)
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
    server, service = create_server(host=eff_host, port=port, enable_tls=True, queue_path=home_dir() / "run" / "hub_queue.json")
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
