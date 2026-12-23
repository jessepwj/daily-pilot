"""The pictures a person sent, as previews on the phone."""

import base64
import http.client
import json
import re
import shutil
import sqlite3
import struct
import threading
import zlib
from pathlib import Path

import pytest

from daily_pilot.hub import images, uimap
from daily_pilot.hub.adapters import AntigravityAdapter, ClaudeAdapter, CodexAdapter
from daily_pilot.hub.server import create_server

UI = Path(__file__).resolve().parents[1] / "apps/android-companion/assets/ui"
TOKEN = "secret-token-0123456789"


def png(w, h):
    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + b"\xc8\x32\x32" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


PIC, OTHER = png(6, 4), png(4, 9)


def claude_block(raw):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(raw).decode()}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    return tmp_path


@pytest.fixture
def claude(home):
    proj = home / "projects" / "-Users-x"
    proj.mkdir(parents=True)
    rows = [
        {"type": "user", "uuid": "aaaa-1", "message": {"content": [claude_block(PIC), {"type": "text", "text": "看这张"}, claude_block(OTHER)]}},
        {"type": "user", "uuid": "aaaa-2", "parentUuid": "aaaa-1", "message": {"content": [{"type": "text", "text": "没有图"}]}},
        {"type": "user", "uuid": "aaaa-3", "message": {"content": [claude_block(PIC)]}},
        {"type": "attachment", "uuid": "aaaa-4", "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": [claude_block(OTHER), {"type": "text", "text": "排队的图"}]}},
        {"type": "user", "uuid": "aaaa-5", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": [claude_block(PIC)]}]}},
    ]
    (proj / "s-1.jsonl").write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows), encoding="utf-8")
    return ClaudeAdapter(projects_dir=home / "projects", app_session_dirs=[])


def test_claude_messages_name_their_pictures_and_give_them_back(claude):
    msgs = claude.read_session("s-1")["messages"]
    assert [(m["markdown"], m.get("image_refs")) for m in msgs] == [
        ("[已附图片] 看这张", ["aaaa-1:0", "aaaa-1:1"]), ("没有图", None), ("[已附图片]", ["aaaa-3:0"]), ("[已附图片] 排队的图", ["aaaa-4:0"])]
    assert "base64" not in json.dumps(msgs) and len(json.dumps(msgs)) < 2000        # the list itself stays light
    assert claude.load_image("s-1", "aaaa-1", 0) == PIC
    assert claude.load_image("s-1", "aaaa-1", 1) == OTHER
    assert claude.load_image("s-1", "aaaa-4", 0) == OTHER
    for gone in (("s-1", "aaaa-1", 2), ("s-1", "aaaa-2", 0), ("s-1", "aaaa", 0), ("../s-1", "aaaa-1", 0), ("s-2", "aaaa-1", 0)):
        assert claude.load_image(*gone) is None, gone


def test_codex_pictures_from_the_record_and_from_a_file(home):
    kept = home / "clip.png"
    kept.write_bytes(OTHER)
    item = {"id": "it-1", "content": [
        {"type": "text", "text": "看图"}, {"type": "image", "url": "data:image/png;base64," + base64.b64encode(PIC).decode()},
        {"type": "localImage", "path": str(kept)}, {"type": "localImage", "path": str(home / "cleaned-up.png")}]}
    con = sqlite3.connect(home / "thread_history_1.sqlite")
    con.execute("CREATE TABLE thread_items (thread_id TEXT, item_id TEXT, rollout_ordinal INT, created_at_ms INT, item_type TEXT, item_json TEXT)")
    con.execute("INSERT INTO thread_items VALUES ('t1','it-1',1,1000,'userMessage',?)", (json.dumps(item),))
    con.commit()
    con.close()
    ad = CodexAdapter(codex_home=home)
    msg = ad.read_session("t1")["messages"][0]
    assert msg["markdown"] == "[已附图片] 看图" and msg["image_refs"] == ["it-1:0", "it-1:1", "it-1:2"]
    assert [ad.load_image("t1", "it-1", n) for n in range(4)] == [PIC, OTHER, None, None]
    assert ad.load_image("t2", "it-1", 0) is None


def test_antigravity_pictures(home):
    pic = home / "my pic.png"
    pic.write_bytes(PIC)
    logs = home / "ag" / "brain" / "c-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    row = {"step_index": 7, "type": "USER_INPUT", "created_at": "2026-12-22T09:00:00Z", "content": "<USER_REQUEST>\n看图\n</USER_REQUEST>",
           "media": [{"mime_type": "text/plain", "uri": "/etc/hosts"}, {"mime_type": "image/png", "uri": "file://" + str(pic).replace(" ", "%20")}]}
    for name in ("transcript.jsonl", "transcript_full.jsonl"):
        (logs / name).write_text(json.dumps(row) + "\n", encoding="utf-8")
    ad = AntigravityAdapter(base_dir=home / "ag")
    msg = ad.read_session("c-1")["messages"][0]
    assert msg["markdown"] == "[已附图片] 看图" and msg["image_refs"] == ["7:0"]
    assert ad.load_image("c-1", "7", 0) == PIC
    assert ad.load_image("c-1", "8", 0) is None and ad.load_image("../c-1", "7", 0) is None


def test_the_phone_gets_a_small_one_once_and_only_with_the_token(claude, home, monkeypatch):
    server, service = create_server(host="127.0.0.1", port=0, token=TOKEN, adapters={"claude": claude})
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(query, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
        conn.request("GET", "/hub/image?" + query, headers={"X-DailyPilot-Token": token} if token else {})
        r = conn.getresponse()
        out = r.status, json.loads(r.read())
        conn.close()
        return out

    try:
        assert get("tool=claude&id=s-1&ref=aaaa-1:0", token="")[0] == 403
        code, body = get("tool=claude&id=s-1&ref=aaaa-1:0&side=360")
        assert code == 200 and re.match(r"data:image/(jpeg|png);base64,", body["data_url"])
        for bad in ("aaaa-1:9", "aaaa-1", "../x:0", "", "aaaa-1:-1", "aaaa-2:0"):
            code, body = get("tool=claude&id=s-1&ref=" + bad)
            assert (code, body["code"]) == (404, "image_gone"), bad
        assert get("tool=gemini&id=s-1&ref=aaaa-1:0")[0] == 404
        if shutil.which("sips"):       # made once, kept, and still there when the original is gone
            monkeypatch.setattr(claude, "load_image", lambda *a: None)
            assert get("tool=claude&id=s-1&ref=aaaa-1:0&side=360")[0] == 200
    finally:
        service.stop_worker()
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not shutil.which("sips"), reason="macOS converter")
def test_sizes(home):
    def size(raw):          # of a JPEG
        at = 2
        while raw[at + 1] not in (0xC0, 0xC1, 0xC2):
            at += 2 + int.from_bytes(raw[at + 2 : at + 4], "big")
        return int.from_bytes(raw[at + 7 : at + 9], "big"), int.from_bytes(raw[at + 5 : at + 7], "big")

    assert size(images._shrink(png(1080, 2400), "png", images.SMALL)) == (360, 800)       # sharp in a square cut-out
    assert size(images._shrink(png(1080, 2400), "png", images.LARGE)) == (900, 2000)
    assert size(images._shrink(png(64, 40), "png", images.SMALL)) == (64, 40)             # never blown up
    assert images._shrink(b"\x89PNG\r\n\x1a\nbroken", "png", images.SMALL) is None


def test_old_previews_make_room(home):
    d = images._folder()
    for i in range(12):
        (d / f"{i}.jpg").write_bytes(b"x")
    images._trim(d, keep=5)
    assert len(list(d.glob("*.jpg"))) == 5


@pytest.mark.parametrize("page", ["pc.html", "me.html"])
def test_nothing_in_the_app_draws_for_ever(page):
    """One endless CSS animation keeps the phone drawing the whole page 120 times a second, a full core, while it is open."""
    code = re.sub(r"/\*.*?\*/", "", (UI / page).read_text(encoding="utf-8"), flags=re.S)
    assert not re.search(r"\binfinite\b|requestAnimationFrame", code)


def test_the_name_of_an_upload_is_known_when_an_app_shows_it(home):
    server, service = create_server(host="127.0.0.1", port=0, token=TOKEN, adapters={})
    try:
        assert uimap.UPLOAD.fullmatch(service.save_upload(png(4, 4))["attachment_id"])
    finally:
        service.stop_worker()
        server.server_close()


def test_on_windows_the_helper_makes_the_small_one(home, monkeypatch):
    asked = []

    def run(cmd, *args, **_):
        asked.append((cmd, args[4:]))
        Path(args[3]).write_bytes(b"small")
        return {"ok": True}

    monkeypatch.setattr(images.platform, "system", lambda: "Windows")
    monkeypatch.setattr(images.ui_bridge, "run", run)
    assert images._shrink(png(4, 4), "png", images.SMALL) == b"small" and images._shrink(png(4, 4), "png", images.LARGE) == b"small"
    assert asked == [("picture", ("--edge", "360", "--short", "1200")), ("picture", ("--edge", "2000"))]
