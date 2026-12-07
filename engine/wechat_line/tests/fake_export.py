# -*- coding: utf-8 -*-
"""测试替身：代替 remote_export.py，读虚构样例，按真实的 WXL1 协议输出（meta / chat / voice / end）。
local 模式测试里用 sys.executable 起它，所以整条链（起进程、环境变量、stdout 解码）都是真的，只是没有微信库。"""
import base64
import datetime as dt
import io
import json
import os
import sys
import time
import wave
import zlib
from pathlib import Path

CST = dt.timezone(dt.timedelta(hours=8))
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "day_chats.json"
a = json.loads(os.environ.get("WXL_ARGS") or "{}")


def emit(kind, obj):
    raw = zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)
    sys.stdout.write("WXL1 %s %s\n" % (kind, base64.b64encode(raw).decode("ascii")))
    sys.stdout.flush()


def hms(t):
    h, m, s = [int(x) for x in t.split(":")]
    return h * 3600 + m * 60 + s


def main():
    if os.environ.get("FAKE_EXPORT_FAIL"):
        emit("error", {"error": "模拟失败", "trace": ""})
        return 1
    if a.get("mode") == "probe":
        emit("end", {"ok": True, "probe": {"contacts": 5, "sessions": 5, "keys": 6, "message_dbs": 1, "message_dbs_without_key": [], "latest_db_write": time.time() - 600,
                                           "weixin_running": True, "now": time.time()}})
        return 0
    start, end = int(a["start"]), int(a["end"])
    base = int(dt.datetime.fromtimestamp(start, CST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    emit("meta", {"started": time.time(), "mode": "export", "start": start, "end": end})
    skip = {(u, int(i), int(t)) for u, i, t in (a.get("voice_skip") or [])}
    out, voices, newest = [], [], 0
    for c in raw["chats"]:
        msgs = []
        for m in c["messages"]:
            m = dict(m)
            m["ts"] = base + hms(m.pop("at"))
            if start <= m["ts"] < end:
                msgs.append(m)
        if not msgs:
            continue
        newest = max(newest, msgs[-1]["ts"])
        out.append({**{k: v for k, v in c.items() if k != "messages"}, "n": len(msgs), "n_me": sum(1 for m in msgs if m["from"] == "me"),
                    "first_ts": msgs[0]["ts"], "last_ts": msgs[-1]["ts"], "messages": msgs})
        voices += [(c["username"], m["id"], m["ts"]) for m in msgs if m["kind"] == "voice"]
    stats = {"wanted": len(voices), "sent": 0, "skipped_have": 0, "missing": 0, "decode_error": 0}
    for u, i, t in voices:
        if (u, i, t) in skip:
            stats["skipped_have"] += 1
        elif a.get("voice"):
            bio = io.BytesIO()
            with wave.open(bio, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * 16000)
            emit("voice", {"username": u, "local_id": i, "ts": t, "secs": 1.0, "silk_len": 10, "b64": base64.b64encode(bio.getvalue()).decode("ascii")})
            stats["sent"] += 1
    for c in out:
        emit("chat", c)
    cov = {"shards": [{"rel": "message\\message_0.db", "mtime": newest, "loaded": True}], "errors": [], "unresolved_tables": [],
           "excluded": {"official": 1, "system": 0, "group_no_involve": 0, "group_bot": 0, "group_at_all": 0, "group_excluded": 0},
           "excluded_names": {"official_or_system": [["某公众号", 3]], "group_no_involve": [], "group_bot": [], "group_at_all": [], "group_excluded": []},
           "missing_key_shards": [], "message_db_files": ["message_0.db"], "missing_key_message_db_files": []}
    emit("end", {"ok": True, "elapsed": 0.1, "window": [start, end], "chats": len(out), "messages": sum(c["n"] for c in out), "chats_in_window_raw": len(out),
                 "voice": stats, "coverage": cov,
                 "freshness": {"newest_msg_ts_in_window_scan": newest, "latest_db_write": newest, "session_latest_ts": newest, "weixin_running": True, "now": time.time(),
                               "host": {"weixin_start": base - 86400, "boot": base - 2 * 86400, "power": []}},
                 "self": raw["self"], "people": {c["username"]: {"name": c["name"], "nick": c["nick"], "remark": c["remark"]} for c in out}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
