"""Connecting a phone by scanning a code: the invitation, the page that shows it, and the App's own code taking it up."""

import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import phone_page
import pytest
from daily_pilot import cli
from daily_pilot.hub import daemon, invite, server
from daily_pilot.pc import host, link
from test_rec_clock import ROOT, jdk

SRC = ROOT / "apps/android-companion/src"
TOKEN = "token-of-this-computer-0123456789"
PAYLOAD = {"name": "书房的 Mac", "os": "macos", "port": 39481, "lan_ips": ["192.168.1.10"], "tailscale_ip": "100.64.0.9", "pin": "24681357"}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def desk():
    """A Hub's invitations without the Hub, and a clock to turn."""
    clock = Clock()
    p = invite.Pairing(SimpleNamespace(token=TOKEN, cert_sha256="AB" * 32), payload=lambda: dict(PAYLOAD), clock=clock)
    return SimpleNamespace(p=p, clock=clock, new=lambda **kw: p.invite(18766, **kw))


def code_of(made):
    return re.search(r"#k=([\w-]+)", made["link"]).group(1)


N1, N2 = "a" * 32, "b" * 32


# ---- the invitation

def test_the_link_says_where_and_which_computer_and_nothing_secret(desk):
    made = desk.new()
    assert re.fullmatch(r"http://192\.168\.1\.10:18766/c#k=[\w-]{22}&f=q6urq6urq6urq6urq6urqw&a=192\.168\.1\.10,100\.64\.0\.9", made["link"])
    said = json.dumps(made) + json.dumps(desk.p.page_state(desk.p._pages[0])) + json.dumps(desk.p.latest())
    assert TOKEN not in said and PAYLOAD["pin"] not in said and "AB" * 32 not in said


def test_the_phone_gets_what_pairing_over_the_cable_gives_it(desk):
    got = desk.p.redeem(code_of(desk.new()), N1, "Pixel\n 9")
    assert got == {"ok": True, **PAYLOAD, "hub_port": 18766, "hub_token": TOKEN, "hub_cert_sha256": "AB" * 32}
    assert desk.p.latest()["state"] == "used" and desk.p.latest()["phone"] == "Pixel 9"


def test_an_answer_that_got_lost_is_given_again_to_the_same_phone_only(desk):
    code = code_of(desk.new())
    first = desk.p.redeem(code, N1, "A")
    desk.clock.now += 90
    assert desk.p.redeem(code, N1, "A") == first
    assert desk.p.redeem(code, N2, "B")["code"] == "used"
    desk.clock.now += 60
    assert desk.p.redeem(code, N1, "A")["code"] == "used"


def test_it_runs_out(desk):
    code = code_of(desk.new())
    assert desk.p.waiting()
    desk.clock.now += 600
    assert desk.p.redeem(code, N1, "")["code"] == "expired" and not desk.p.waiting()


def test_nobody_can_end_one_by_guessing(desk):
    code = code_of(desk.new())
    for _ in range(200):
        assert desk.p.redeem("x" * 22, N1, "")["code"] == "unknown"
    assert desk.p.redeem(code, N1, "")["ok"]


def test_at_most_five_wait_and_the_oldest_goes_first(desk):
    codes = [code_of(desk.new()) for _ in range(6)]
    assert desk.p.redeem(codes[0], N1, "")["code"] == "expired"
    assert all(desk.p.redeem(c, N1, "")["ok"] for c in codes[1:])


def test_a_new_one_on_the_page_ends_the_one_before(desk):
    old = desk.new()
    page = desk.p._pages[0]
    new = desk.new(page=page)
    assert new["page"] == old["page"] and new["link"] != old["link"]
    assert desk.p.redeem(code_of(old), N1, "")["code"] == "expired" and desk.p.redeem(code_of(new), N1, "")["ok"]


def test_the_token_of_the_moment_is_handed_out(desk):
    code = code_of(desk.new())
    desk.p._service.token = "changed-in-between"
    assert desk.p.redeem(code, N1, "")["hub_token"] == "changed-in-between"


def test_without_a_network_it_says_so(desk):
    desk.p._payload = lambda: {**PAYLOAD, "lan_ips": [], "tailscale_ip": ""}
    assert desk.new()["code"] == "no_network"


def test_the_way_out_comes_first_and_there_are_not_too_many(monkeypatch):
    monkeypatch.setattr(invite, "_way_out", lambda: "10.0.0.7")
    lans = [f"10.0.0.{i}" for i in range(1, 9)]
    assert invite.addresses({"lan_ips": lans, "tailscale_ip": "100.64.0.9"}) == ["10.0.0.7", "10.0.0.1", "10.0.0.2", "10.0.0.3", "100.64.0.9"]


# ---- over HTTP

@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path))
    srv, svc = server.create_server(host="127.0.0.1", port=0, token=TOKEN, adapters={})
    svc.pairing._payload = lambda: {**PAYLOAD, "lan_ips": ["127.0.0.1"], "tailscale_ip": ""}
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    h = Hub(srv.server_address[1], svc)
    yield h
    srv.shutdown()
    srv.server_close()


class Hub:
    def __init__(self, port, service):
        self.port, self.service = port, service

    def ask(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", None if body is None else json.dumps(body).encode(), {k.replace("_", "-"): v for k, v in headers.items()})
        try:
            r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10)
        except urllib.error.HTTPError as e:
            r = e
        raw = r.read().decode()
        return r.status, json.loads(raw) if raw.startswith("{") else raw, r.headers

    def invite(self):
        code, made, _ = self.ask("/hub/pair/invite", {}, X_DailyPilot_Token=TOKEN)
        assert code == 200 and made["ok"]
        return made

    def redeem(self, made, nonce=N1, phone="Pixel 9"):
        return self.ask("/hub/pair/redeem", {"k": code_of(made), "nonce": nonce, "phone": phone})


def test_only_this_computers_own_token_makes_one(hub):
    assert hub.ask("/hub/pair/invite", {})[0] == 403
    assert hub.ask("/hub/pair/invite", {}, X_DailyPilot_Token="wrong")[0] == 403
    assert hub.ask("/hub/pair/status")[0] in (403, 429)
    assert hub.service.pairing.latest()["state"] == "none"


def test_the_page_needs_its_ticket(hub):
    made = hub.invite()
    path = made["page"].split(str(hub.port))[1]
    code, html, headers = hub.ask(path)
    assert code == 200 and "扫一扫" in html
    assert headers["Cache-Control"] == "no-store" and headers["X-Frame-Options"] == "DENY"
    assert "default-src 'none'" in headers["Content-Security-Policy"] and "unsafe" not in headers["Content-Security-Policy"]
    assert code_of(made) not in html
    state = hub.ask(path.replace("/pair?", "/pair/state?"))[1]
    assert state["link"] == made["link"] and state["state"] == "open"
    for wrong in ("/pair", "/pair?t=", "/pair?t=nope", "/pair/state?t=nope", "/pair/state"):
        code, said, _ = hub.ask(wrong)
        assert code == 403 and code_of(made) not in str(said)
    assert hub.ask("/pair/new", {"t": "nope"})[0] == 403


def test_a_page_elsewhere_with_a_name_that_points_here_gets_nothing(hub):
    made = hub.invite()
    path = made["page"].split(str(hub.port))[1]
    for name in ("evil.example", f"evil.example:{hub.port}", "127.0.0.1:1", ""):
        for p, body in ((path, None), (path.replace("/pair?", "/pair/state?"), None), ("/pair/new", {"t": path.split("t=")[1]}), ("/hub/pair/invite", {})):
            assert hub.ask(p, body, Host=name, X_DailyPilot_Token=TOKEN)[0] == 403
    assert hub.ask(path, Host=f"localhost:{hub.port}")[0] == 200


class Caller:
    """A request from another address, as far as the invitations can tell."""

    def __init__(self, path, ip, port=18766, body=b"{}"):
        self.path, self.client_address, self.sent = path, (ip, 5), []
        self.headers = {"Host": f"127.0.0.1:{port}", "Content-Length": str(len(body))}
        self.server = SimpleNamespace(server_address=("0.0.0.0", port))
        self.rfile = SimpleNamespace(read=lambda n: body)
        self.wfile = SimpleNamespace(write=lambda raw: None)
        self.end_headers = lambda: None
        self.send_header = lambda *a: None

    def _send_json(self, code, obj, **kw):
        self.sent.append(code)

    def send_response(self, code):
        self.sent.append(code)

    def _authorize(self):
        return True


def test_the_page_is_for_this_computer_and_the_rest_for_the_house(desk):
    ticket = desk.new()["page"].split("t=")[1]
    for path in (f"/pair?t={ticket}", f"/pair/state?t={ticket}"):
        there, here = Caller(path, "192.168.1.20"), Caller(path, "127.0.0.1")
        assert desk.p.get(there) and desk.p.get(here)
        assert (there.sent, here.sent) == ([403], [200])
    for path, body in (("/hub/pair/invite", b"{}"), ("/pair/new", json.dumps({"t": ticket}).encode())):
        c = Caller(path, "192.168.1.20", body=body)
        assert desk.p.post(c) and c.sent == [403]
    for ip, code in (("192.168.1.20", 200), ("100.64.0.3", 200), ("8.8.8.8", 403)):
        c = Caller("/c", ip)
        assert desk.p.get(c) and c.sent == [code]
    c = Caller("/hub/pair/redeem", "8.8.8.8")
    assert desk.p.post(c) and c.sent == [403]


def test_opening_the_link_in_a_browser_uses_nothing_up(hub):
    made = hub.invite()
    code, html, _ = hub.ask("/c")
    assert code == 200 and "打开 Daily Pilot</a>" in html and "dailypilot://c" in html and "在浏览器打开" in html
    assert hub.ask("/hub/pair/status", X_DailyPilot_Token=TOKEN)[1]["state"] == "open"
    assert hub.redeem(made)[0] == 200


def test_a_phone_shut_out_for_its_old_token_can_still_be_connected(hub):
    while hub.ask("/hub/ping", X_DailyPilot_Token="old")[0] != 429:
        pass
    hub.service.auth_limiter.record_success("127.0.0.1")  # the invitation is asked for from this address too
    made = hub.invite()
    while hub.ask("/hub/ping", X_DailyPilot_Token="old")[0] != 429:
        pass
    code, got, _ = hub.redeem(made)
    assert code == 200 and hub.ask("/hub/pair/status", X_DailyPilot_Token=got["hub_token"])[0] == 200


def test_nonsense_is_refused(hub):
    assert hub.ask("/hub/pair/redeem", {"k": "", "nonce": N1})[1]["code"] == "bad_request"
    assert hub.ask("/hub/pair/redeem", {"k": "x" * 22, "nonce": "short"})[1]["code"] == "bad_request"
    assert hub.ask("/hub/pair/redeem", ["k"])[0] == 400
    assert hub.ask("/hub/pair/redeem", {"k": "x" * 5000, "nonce": N1})[0] == 400


# ---- the page on the computer, in a browser without a window

@pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform == "win32" or not phone_page.browser(), reason="needs Chrome, not on CI")
def test_the_page_follows_what_happens(hub, monkeypatch):
    made = hub.invite()
    b = phone_page.Phone(mac=phone_page.Computer())
    try:
        b.cmd("Page.navigate", url=made["page"])
        b.until("document.getElementById('link') && document.getElementById('link').value")
        assert b.js("document.getElementById('link').value") == made["link"]
        assert b.js("document.getElementById('name').textContent") == "「书房的 Mac」"
        assert b.js("document.getElementById('dark').getAttribute('d')") == invite.qr_path(made["link"])["path"]
        monkeypatch.setattr(invite, "LIFE_S", 0.0)
        b.until("!document.getElementById('over').hidden && document.getElementById('copy').disabled")
        monkeypatch.setattr(invite, "LIFE_S", 600.0)
        b.js("document.getElementById('fresh').click()")
        b.until("document.getElementById('over').hidden && document.getElementById('link').value")
        now = b.js("document.getElementById('link').value")
        assert now != made["link"]
        hub.redeem({"link": now}, phone="<b>Pixel</b>")
        b.until("!document.getElementById('done').hidden")
        assert b.js("document.getElementById('phone').textContent") == "<b>Pixel</b>"
        b.js("document.getElementById('more').click()")  # the next phone
        b.until("!document.getElementById('ask').hidden && document.getElementById('link').value")
        # what a camera app opens: a link for this App, with the port in it
        b.cmd("Page.navigate", url=b.js("document.getElementById('link').value"))
        b.until("!!document.getElementById('go')")
        assert re.fullmatch(rf"dailypilot://c#k=[\w-]{{22}}&f=[\w-]{{22}}&a=127\.0\.0\.1&p={hub.port}", b.js("document.getElementById('go').href"))
    finally:
        b.close()


# ---- the App's own code, on this computer

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    javac, java = jdk("javac"), jdk("java")
    if not javac or not java or subprocess.run([javac, "-version"], capture_output=True).returncode:
        pytest.skip("needs a JDK")
    out = tmp_path_factory.mktemp("app")
    ours = [SRC / "app/dailypilot/companion" / f"{n}.java" for n in ("QrRead", "PairLink", "PairClient")]
    done = subprocess.run([javac, "-nowarn", "-encoding", "UTF-8", "-d", str(out), *map(str, [*ours, *(SRC / "com/google/zxing").rglob("*.java"), *(ROOT / "tests/java").glob("[QP]*rTest.java"), ROOT / "tests/java/QrReadTest.java"])],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr

    def run(name, *args):
        got = subprocess.run([java, "-Djava.awt.headless=true", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", str(out), f"app.dailypilot.companion.{name}", *map(str, args)],
                             capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert got.returncode == 0, got.stdout + got.stderr
        return got.stdout

    return run


def test_the_app_reads_the_code_the_computer_draws(app, desk, tmp_path):
    text = desk.new()["link"]
    code = invite.qr(text)
    n = code.get_size()
    f = tmp_path / "code.txt"
    f.write_text("\n".join([text, *("".join("01"[code.get_module(x, y)] for x in range(n)) for y in range(n))]), encoding="utf-8")
    said = app("QrReadTest", f)
    assert "FAIL" not in said and said.count("ok ") == 12, said


def test_the_picture_on_the_page_is_that_code():
    text = "http://192.168.1.10:18766/c#k=abc"
    code, drawn = invite.qr(text), invite.qr_path(text)
    dark = set()
    for x, y, w in re.findall(r"M(\d+) (\d+)h(\d+)v1h-\d+z", drawn["path"]):
        dark |= {(int(x) + i, int(y)) for i in range(int(w))}
    assert dark == {(x, y) for x in range(drawn["size"]) for y in range(drawn["size"]) if code.get_module(x, y)}
    plain = invite.qr_text(text).split("\n")
    assert len(plain) == drawn["size"] + 4 and {len(r) for r in plain} == {2 * (drawn["size"] + 4)}
    assert plain[2][4:6] == "  " and set(plain[0]) == {"█"}


def test_the_app_reads_a_link(app):
    said = app("PairTest")
    assert "FAIL" not in said and said.count("ok ") == 27, said


def test_the_app_hands_the_invitation_in(app, hub):
    made = hub.invite()
    first, again = app("PairTest", made["link"].replace("a=127", "a=127.0.0.2,127"), 'My "phone"', "x").splitlines()
    assert first.startswith("200 127.0.0.1 {") and first == again  # over TLS, by the certificate in the link; asking twice is the same phone
    assert json.loads(first.split(" ", 2)[2])["hub_token"] == TOKEN
    assert hub.service.pairing.latest()["phone"] == "My phone"
    assert json.loads(app("PairTest", made["link"], "other").split(" ", 2)[2])["code"] == "used"


def test_the_app_tells_nothing_to_a_computer_with_another_certificate(app, hub):
    made = hub.invite()
    wrong = re.sub(r"&f=[\w-]+", "&f=" + "A" * 22, made["link"])
    assert app("PairTest", wrong, "x").startswith("-1 ")
    assert hub.service.pairing.latest()["state"] == "open"
    assert app("PairTest", made["link"].replace(f":{hub.port}/", ":9/"), "x").startswith("0 ")


# ---- the command

@pytest.fixture
def desktop(monkeypatch):
    seen = SimpleNamespace(opened=[], started=0, running=True, answer={"ok": True, "link": "http://192.168.1.10:18766/c#k=abc", "page": "http://127.0.0.1:18766/pair?t=t", "expires_in_s": 600, "addresses": ["192.168.1.10"]})

    def start():
        seen.started += 1
        return {"ok": True, "running": True}

    monkeypatch.setattr(daemon, "hub_port", lambda: 18766)
    monkeypatch.setattr(daemon, "hub_running", lambda port: seen.running)
    monkeypatch.setattr(daemon, "start_hub", start)
    monkeypatch.setattr(daemon, "firewall_open", lambda port=None: False)
    monkeypatch.setattr(daemon, "_ask", lambda *a, **kw: seen.answer)
    monkeypatch.setattr(link.webbrowser, "open", lambda url: seen.opened.append(url) or True)
    monkeypatch.setattr(link.platform, "system", lambda: "Darwin")
    return seen


def test_the_command_opens_the_page_and_says_what_to_tell_the_user(desktop):
    got = link.pc_link()
    assert got["ok"] and got["opened"] and got["firewall_open"] and desktop.opened == [got["page"]] and desktop.started == 0
    assert "扫一扫" in got["next"] and "pc link --check" in got["next"]
    assert link.pc_link(open_page=False)["opened"] is False and len(desktop.opened) == 1


def test_the_command_starts_the_hub_when_there_is_none(desktop):
    desktop.running = False
    assert link.pc_link()["ok"] and desktop.started == 1
    assert link.pc_link(start=False)["code"] == "hub_not_running" and desktop.started == 1


def test_an_old_hub_is_named_as_such(desktop):
    desktop.answer = None
    got = link.pc_link()
    assert got["code"] == "hub_too_old" and "pc hub stop" in got["next"] and not desktop.opened


def test_a_closed_firewall_comes_first(desktop, monkeypatch):
    monkeypatch.setattr(link.platform, "system", lambda: "Windows")
    got = link.pc_link()
    assert not got["firewall_open"] and got["next"].startswith("Windows 防火墙")


def test_no_browser_is_opened_where_there_is_no_desktop(desktop, monkeypatch):
    monkeypatch.setattr(link.platform, "system", lambda: "Linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert link.pc_link()["opened"] is False and not desktop.opened


def test_asking_whether_a_phone_came(desktop):
    for state, connected in (("open", False), ("used", True), ("expired", False), ("none", False)):
        desktop.answer = {"ok": True, "state": state, "phone": ""}
        got = link.pc_link_check()
        assert got["ok"] and got["connected"] is connected and got["next"]


def test_pairing_without_a_phone_in_reach_offers_the_code(desktop, monkeypatch):
    monkeypatch.setattr(host, "build_pair_payload", lambda **kw: {**PAYLOAD, "hub_token": TOKEN})
    monkeypatch.setattr("daily_pilot.phone.bridge.bridge_post_json", lambda *a, **kw: {"ok": False, "error": "不通"})
    monkeypatch.setattr("daily_pilot.phone.companion.ctl_call", lambda *a, **kw: {"ok": False, "error": "没有手机"})
    got = host.pair_with_phone()
    assert not got["ok"] and got["link"] == desktop.answer["link"] and "扫一扫" in got["next"] and not desktop.opened
    assert TOKEN not in json.dumps(got)
    desktop.running = False
    got = host.pair_with_phone()
    assert "link" not in got and "pc link" in got["next"] and desktop.started == 0


def test_the_command_line(desktop, capsys, monkeypatch):
    monkeypatch.setattr(cli, "get_update_notice", lambda **kw: None)
    assert cli.main(["--json", "pc", "link", "--text", "--no-open"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["link"] == desktop.answer["link"] and len(got["qr_text"]) > 20 and not desktop.opened
    cli.main(["pc", "link", "--text"])
    assert capsys.readouterr().out.startswith("██")


def test_the_pages_are_part_of_the_package():
    assert '"hub/pages/*.html"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert {p.name for p in Path(invite.__file__).with_name("pages").iterdir()} == {"pair.html", "link.html"}


@pytest.mark.parametrize("home", [r"C:\Users\msi", r"C:\Users\O'Neil & Söhne", "C:\\Users\\O\u2019Neil (1)"])
def test_the_firewall_is_opened_whatever_the_user_is_called(home, monkeypatch):
    from daily_pilot.hub import daemon

    ran = []
    monkeypatch.setattr(daemon, "_WINDOWS", True)
    monkeypatch.setattr(daemon, "firewall_open", lambda port=None: True)
    monkeypatch.setattr(daemon.sys, "executable", home + r"\Python312\python.exe")
    monkeypatch.setattr(daemon, "Path", PureWindowsPath)
    monkeypatch.setattr(daemon.subprocess, "run", lambda cmd, **kw: ran.append(cmd[-1]))
    assert daemon.open_firewall()["ok"]
    said = ran[0].partition("-ArgumentList ")[2]
    inner = said[1:-1]
    assert said[0] == said[-1] == "'" and not re.sub("(['\u2018-\u201b])\\1", "", inner).count("'")  # one piece of text to PowerShell
    assert f'program="{home}\\Python312\\pythonw.exe"' in re.sub("(['\u2018-\u201b])\\1", r"\1", inner)
