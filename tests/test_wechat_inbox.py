from __future__ import annotations

import base64
import hashlib
import http.client
import json
import threading
from datetime import date, datetime
from pathlib import Path

from daily_pilot.wechat import inbox
from daily_pilot.wechat.inbox_media import MediaLibrary, reference

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZD0AAAAASUVORK5CYII="
)


def test_private_inbox_serves_downloaded_file_and_saved_original(tmp_path: Path) -> None:
    day = date.today()
    stamp = int(datetime.combine(day, datetime.min.time()).timestamp()) + 1
    month = day.strftime("%Y-%m")
    account = tmp_path / "account"
    msg = account / "msg"
    downloads = msg / "file" / month
    downloads.mkdir(parents=True)
    document = downloads / "资料.txt"
    document.write_bytes(b"original")
    (downloads / "other.txt").write_bytes(b"unlinked")
    (downloads / "incomplete.tmp").write_bytes(b"incomplete")
    try:
        (downloads / "outside.txt").symlink_to(tmp_path / "outside.txt")
    except OSError:
        pass  # Some Windows test runners cannot create symlinks.
    (tmp_path / "outside.txt").write_bytes(b"private")
    saved = tmp_path / "saved"
    saved.mkdir()
    image = saved / "保存的图片.png"
    image.write_bytes(PNG)
    thread_dir = msg / "attach" / hashlib.md5(b"fixture-chat").hexdigest() / month
    (thread_dir / "Img").mkdir(parents=True)
    (thread_dir / "Img" / "only_thumb_t.png").write_bytes(PNG)
    (thread_dir / "Img" / "encrypted.dat").write_bytes(b"WX-ENCRYPTED")
    forward = thread_dir / "Rec" / "one" / "F" / "1"
    forward.mkdir(parents=True)
    (forward / "转发附件.zip").write_bytes(b"forward-download")
    fixture_media = [
        reference("file", document.name, hashlib.md5(document.read_bytes()).hexdigest(), "8"),
        reference("file", "转发附件.zip", hashlib.md5(b"forward-download").hexdigest(), "16"),
        reference("image", "图片", hashlib.md5(PNG).hexdigest(), str(len(PNG))),
        reference("image", "只留缓存", hashlib.md5(b"WX-ENCRYPTED").hexdigest(), "12"),
    ]

    class Reader:
        db_dir = account / "db_storage"

        def pull_messages(self, *, start_ts: int, end_ts: int, include_media: bool) -> dict:
            assert start_ts < stamp < end_ts and include_media
            return {"ok": True, "chats": [
                {"username": "fixture-chat", "display_name": "测试会话", "is_group": False, "messages": [
                    {"id": 1, "ts": stamp, "time": "00:00:01", "from_me": False, "sender": "好友",
                     "kind": "forward", "text": "[合并转发]", "media_refs": fixture_media},
                ]},
            ]}

    with inbox.InboxServer(inbox.Inbox(Reader(), MediaLibrary(msg, saved))) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            prefix = f"/{server.inbox.token}/"

            def get(path: str, host: str | None = None):
                conn = http.client.HTTPConnection(server.host, timeout=5)
                try:
                    conn.request("GET", path, headers={"Host": host or server.host})
                    response = conn.getresponse()
                    return response.status, dict(response.getheaders()), response.read()
                finally:
                    conn.close()

            assert get("/api/messages")[0] == get(prefix, "another-host")[0] == 404
            status, headers, markup = get(prefix)
            assert status == 200 and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
            assert "微信消息".encode() in markup
            assert get(prefix + "api/messages?date=invalid")[0] == 400
            status, _, body = get(prefix + f"api/messages?date={day}")
            media = json.loads(body)["chats"][0]["messages"][0]["media"]
            assert status == 200 and media[-1]["url"] is None
            for item, expected in zip(media, (b"original", b"forward-download", PNG)):
                status, headers, body = get(prefix + item["url"][2:])
                assert status == 200 and body == expected
                assert headers["Content-Type"] == (
                    "image/png" if item["kind"] == "image" else "application/octet-stream")
            _, _, body = get(prefix + f"api/files?date={day}")
            listing = json.loads(body)
            assert {item["name"] for item in listing["files"]} == {"资料.txt", "other.txt"}
            assert listing["images"][0]["name"] == image.name
            image.unlink()
            _, _, body = get(prefix + f"api/messages?date={day}")
            assert json.loads(body)["chats"][0]["messages"][0]["media"][2]["url"] is None
        finally:
            server.shutdown()
            thread.join()


def test_inbox_opens_once_during_setup_and_can_be_reopened(tmp_path, monkeypatch):
    monkeypatch.setattr(inbox.platform, "system", lambda: "Windows")
    monkeypatch.setattr(inbox, "load_config", lambda: {"wechat": {"mode": "local", "account_dir": "fixture"}})
    monkeypatch.setattr(inbox, "home_dir", lambda: tmp_path)
    monkeypatch.setattr(inbox.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    requests = []

    def fake_server(command, **options):
        Path(command[3]).write_text("http://127.0.0.1:8765/fixture/")
        return object()

    def fake_browser(url, **options):
        requests.append(url)
        return len(requests) > 1

    monkeypatch.setattr(inbox.subprocess, "Popen", fake_server)
    monkeypatch.setattr(inbox.webbrowser, "open", fake_browser)
    assert not inbox.open_inbox(first_run=True)["opened"]
    assert inbox.open_inbox(first_run=True)["opened"]
    assert inbox.open_inbox(first_run=True)["reason"] == "already_shown"
    assert inbox.open_inbox()["opened"]
    assert len(requests) == 3
