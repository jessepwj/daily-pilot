"""Connecting a phone by scanning a code, or by pasting the link that is in it.

`daily-pilot pc link` asks the running Hub for an invitation; the phone hands it back and gets everything it needs to
talk to this computer. An invitation lives in memory only, for ten minutes, and is good for one phone.

The link says where the computer is, which certificate it has and what the invitation is called, never the access token.
The part after # does not leave whatever opened the link, so a browser that is sent to it tells nobody either.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import socket
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from daily_pilot.hub import qrcodegen

LIFE_S = 600.0        # an invitation
AGAIN_S = 120.0       # how long the phone it was given to may ask once more: the answer can get lost on the way
PAGE_LIFE_S = 3600.0  # the page on the computer, which can make a new invitation when one has run out
MOST = 5              # invitations waiting at the same time
WRONG_LIMIT = 30      # wrong guesses, from anyone, before all of them are taken back
_MAX_ADDRESSES = 5
_MAX_BODY = 4096

SAY = {
    "expired": "这个二维码过期了。在电脑上点「换一个」，再扫一次",
    "used": "这个二维码已经用过了。在电脑上点「换一个」，再扫一次",
    "unknown": "这个二维码已经失效了。在电脑上重新打开一个，再扫一次",
    "closed": "这一页已经失效了。对电脑上的 AI 说「给我连接手机的二维码」，会重新打开一页",
}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _way_out() -> str:
    """The address this computer goes out with. Of several it is the one the phone is most likely to share a network with."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))  # nothing is sent
            return str(s.getsockname()[0])
        except OSError:
            return ""


def addresses(payload: dict[str, Any]) -> list[str]:
    lan = [str(ip) for ip in payload.get("lan_ips") or []]
    first = _way_out()
    lan.sort(key=lambda ip: ip != first)
    ts = str(payload.get("tailscale_ip") or "")
    return lan[: _MAX_ADDRESSES - 1] + ([ts] if ts else [])


def link(code: str, where: list[str], port: int, cert_sha256: str = "") -> str:
    pin = f"&f={_b64(bytes.fromhex(cert_sha256)[:16])}" if cert_sha256 else ""
    return f"http://{where[0]}:{port}/c#k={code}{pin}&a={','.join(where)}"


# ---- the picture

def qr(text: str) -> qrcodegen.QrCode:
    return qrcodegen.QrCode.encode_text(text, qrcodegen.QrCode.Ecc.MEDIUM)


def qr_path(text: str) -> dict[str, Any]:
    """The dark squares as one SVG path, a unit each."""
    code = qr(text)
    n, out = code.get_size(), []
    for y in range(n):
        x = 0
        while x < n:
            run = x
            while run < n and code.get_module(run, y):
                run += 1
            if run > x:
                out.append(f"M{x} {y}h{run - x}v1h-{run - x}z")
            x = run + 1
    return {"size": n, "path": "".join(out)}


def qr_text(text: str, color: bool = False) -> str:
    """For a terminal. color: dark on light whatever the terminal looks like, two rows of squares to a line."""
    code = qr(text)
    edge = range(-2, code.get_size() + 2)
    if color:
        def ink(x: int, y: int) -> int:
            return 0 if code.get_module(x, y) else 15
        return "\n".join("".join(f"\x1b[48;5;{ink(x, y)};38;5;{ink(x, y + 1)}m▄" for x in edge) + "\x1b[0m" for y in edge[::2])
    return "\n".join("".join("  " if code.get_module(x, y) else "██" for x in edge) for y in edge)


# ---- invitations

class _Invite:
    def __init__(self, now: float, link_of: Any, answer: dict[str, Any], page: _Page | None) -> None:
        self.code = _b64(secrets.token_bytes(16))
        self.made, self.link, self.answer, self.page = now, link_of(self.code), answer, page
        self.nonce, self.phone, self.used, self.taken_back = "", "", 0.0, False

    def state(self, now: float) -> str:
        return "used" if self.nonce else "expired" if self.taken_back or now - self.made >= LIFE_S else "open"


class _Page:
    def __init__(self, now: float, firewall_open: bool) -> None:
        self.ticket = _b64(secrets.token_bytes(24))
        self.made, self.firewall_open = now, firewall_open
        self.invite: _Invite | None = None


class Pairing:
    """Everything about it the Hub answers. service: whose token and certificate the phone gets."""

    def __init__(self, service: Any, payload: Any = None, clock: Any = time.monotonic) -> None:
        self._service, self._payload, self._clock = service, payload, clock
        self._lock = threading.Lock()
        self._invites: list[_Invite] = []  # the newest last; what is over stays a while, to say so instead of "never heard of it"
        self._pages: list[_Page] = []
        self._wrong = 0

    def waiting(self) -> bool:
        now = self._clock()
        with self._lock:
            return any(i.state(now) == "open" for i in self._invites)

    # ---- on this computer

    def invite(self, port: int, page: _Page | None = None, firewall_open: bool = True) -> dict[str, Any]:
        try:
            payload = self._what_the_phone_gets(port)
        except Exception as exc:
            return {"ok": False, "code": "failed", "error": f"没读到这台电脑的地址：{str(exc)[:200]}"}
        where = addresses(payload)
        if not where:
            return {"ok": False, "code": "no_network", "error": "这台电脑没连上网络：连上和手机一样的 Wi-Fi 再试"}
        cert = str(payload.get("hub_cert_sha256") or "")
        now = self._clock()
        with self._lock:
            if page is None:
                page = _Page(now, firewall_open)
                self._pages = [p for p in self._pages if now - p.made < PAGE_LIFE_S][-19:] + [page]
            elif page.invite:
                page.invite.taken_back = True
            made = page.invite = _Invite(now, lambda code: link(code, where, port, cert), payload, page)
            self._invites = [i for i in self._invites if now - i.made < PAGE_LIFE_S][-49:] + [made]
            for old in [i for i in self._invites if i.state(now) == "open"][:-MOST]:
                old.taken_back = True
        return {"ok": True, "link": made.link, "expires_in_s": int(LIFE_S), "addresses": where, "host_name": payload.get("name", ""),
                "page": f"http://127.0.0.1:{port}/pair?t={page.ticket}"}

    def _what_the_phone_gets(self, port: int) -> dict[str, Any]:
        if self._payload:
            payload = self._payload()
        else:
            from daily_pilot.config import load_config
            from daily_pilot.pc.host import OPENUU_PORT, build_pair_payload

            payload = build_pair_payload(port=int((load_config().get("pc_remote") or {}).get("port") or OPENUU_PORT))
        payload = {**payload, "hub_port": port, "hub_token": self._service.token}
        payload.pop("hub_cert_sha256", None)
        return {**payload, **({"hub_cert_sha256": self._service.cert_sha256} if self._service.cert_sha256 else {})}

    def latest(self) -> dict[str, Any]:
        """How the last one is doing, for whoever made it."""
        now = self._clock()
        with self._lock:
            return self._tell(self._invites[-1], now) if self._invites else {"ok": True, "state": "none", "phone": ""}

    @staticmethod
    def _tell(i: _Invite, now: float) -> dict[str, Any]:
        state = i.state(now)
        return {"ok": True, "state": state, "phone": i.phone, "expires_in_s": max(0, int(LIFE_S - (now - i.made))) if state == "open" else 0}

    def _page(self, ticket: str) -> _Page | None:
        now, found = self._clock(), None
        with self._lock:
            for p in self._pages:
                if _same(p.ticket, ticket) and now - p.made < PAGE_LIFE_S:
                    found = p
        return found

    def page_state(self, page: _Page) -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            i = page.invite
            assert i is not None
            out = {**self._tell(i, now), "host_name": i.answer.get("name", ""), "firewall_open": page.firewall_open}
        return {**out, "link": i.link, "qr": qr_path(i.link)} if out["state"] == "open" else out

    # ---- the phone

    def redeem(self, code: str, nonce: str, phone: str) -> dict[str, Any]:
        if not code or len(nonce) < 16 or len(nonce) > 128:
            return {"ok": False, "code": "bad_request", "error": "这个链接不完整"}
        now, found = self._clock(), None
        with self._lock:
            for i in self._invites:  # all of them, always: how long it takes says nothing
                if _same(i.code, code):
                    found = i
            if found is None:
                self._wrong += 1
                if self._wrong >= WRONG_LIMIT:
                    self._wrong = 0
                    for i in self._invites:
                        i.taken_back = True
                return {"ok": False, "code": "unknown", "error": SAY["unknown"]}
            state = found.state(now)
            if state == "used" and _same(found.nonce, nonce) and now - found.used < AGAIN_S:
                return {"ok": True, **found.answer}
            if state != "open":
                return {"ok": False, "code": state, "error": SAY[state]}
            found.nonce, found.used = nonce, now
            found.phone = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", phone).split())[:60] or "手机"
            # What the phone is given is read now: the token may have been changed since the code was put on the screen.
            found.answer = {**found.answer, "hub_token": self._service.token}
            return {"ok": True, **found.answer}

    # ---- over HTTP. h: the Hub's request handler. True when the request was one of these.

    def get(self, h: Any) -> bool:
        at = urllib.parse.urlparse(h.path)
        if at.path == "/c":
            if self._near(h):
                _send_page(h, 200, _page_file("link.html"))
        elif at.path in ("/pair", "/pair/state"):
            if self._at_this_computer(h):
                page = self._page((urllib.parse.parse_qs(at.query).get("t") or [""])[0])
                if at.path == "/pair":
                    _send_page(h, 200 if page else 403, _page_file("pair.html"))
                else:
                    h._send_json(200 if page else 403, self.page_state(page) if page else {"ok": False, "code": "closed", "error": SAY["closed"]})
        elif at.path == "/hub/pair/status":
            if h._authorize():
                h._send_json(200, self.latest())
        else:
            return False
        return True

    def post(self, h: Any) -> bool:
        path = urllib.parse.urlparse(h.path).path
        if path == "/hub/pair/redeem":
            if self._near(h) and (body := _body(h)) is not None:
                started = time.monotonic()
                res = self.redeem(*(str(body.get(k) or "") for k in ("k", "nonce", "phone")))
                if res["ok"]:  # a phone that kept asking with an old token is shut out for a while; this is it, let in again
                    self._service.auth_limiter.record_success(h.client_address[0])
                self._service.note("pair/redeem", {}, res, started)
                h._send_json(200 if res["ok"] else 410, res)
        elif path == "/pair/new":
            if self._at_this_computer(h) and (body := _body(h)) is not None:
                page = self._page(str(body.get("t") or ""))
                made = self.invite(_port(h), page) if page else {"ok": False, "code": "closed", "error": SAY["closed"]}
                h._send_json(200 if page else 403, self.page_state(page) if page and made["ok"] else made)
        elif path == "/hub/pair/invite":
            if self._at_this_computer(h) and h._authorize() and (body := _body(h)) is not None:
                h._send_json(200, self.invite(_port(h), firewall_open=body.get("firewall_open") is not False))
        else:
            return False
        return True

    @staticmethod
    def _near(h: Any) -> bool:
        from daily_pilot.hub.server import is_private_or_tailscale

        if is_private_or_tailscale(h.client_address[0]):
            return True
        return _refuse(h)

    @staticmethod
    def _at_this_computer(h: Any) -> bool:
        """From this computer, and meant for it: a web page elsewhere can have its own name point here, but not change what the browser calls it."""
        port = _port(h)
        if h.client_address[0] == "127.0.0.1" and (h.headers.get("Host") or "").lower() in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        return _refuse(h)


def _port(h: Any) -> int:
    return int(h.server.server_address[1])


def _refuse(h: Any) -> bool:
    h.close_connection = True
    h._send_json(403, {"ok": False, "error": "forbidden"})
    return False


def _body(h: Any) -> dict[str, Any] | None:
    try:
        n = int(h.headers.get("Content-Length") or "0")
        if not 0 <= n <= _MAX_BODY:
            raise ValueError
        got = json.loads(h.rfile.read(n) or b"{}")
        if not isinstance(got, dict):
            raise ValueError
        return got
    except ValueError:
        h.close_connection = True
        h._send_json(400, {"ok": False, "code": "bad_request", "error": "invalid_request"})
        return None


# ---- the two pages. Nothing in them comes from outside: what they show they ask for, or find behind the # of their address.

_files: dict[str, tuple[bytes, str]] = {}


def _page_file(name: str) -> tuple[bytes, str]:
    if name not in _files:
        text = (Path(__file__).parent / "pages" / name).read_text(encoding="utf-8")
        allow = {tag: " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(part.encode()).digest()).decode()}'"
                               for part in re.findall(rf"<{tag}>(.*?)</{tag}>", text, re.S)) for tag in ("script", "style")}
        _files[name] = text.encode(), (f"default-src 'none'; script-src {allow['script']}; style-src {allow['style']}; connect-src 'self'; "
                                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return _files[name]


def _send_page(h: Any, code: int, page: tuple[bytes, str]) -> None:
    raw, policy = page
    h.send_response(code)
    for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"),
                 ("Content-Security-Policy", policy), ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY")):
        h.send_header(k, v)
    h.end_headers()
    h.wfile.write(raw)
