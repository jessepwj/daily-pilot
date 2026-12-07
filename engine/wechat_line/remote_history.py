# -*- coding: utf-8 -*-
"""微信线 · Windows 端只读「往来历史」统计（经 remote_py.py 从 stdin 送到 Windows 的 venv python 里执行，Windows 上不落任何文件）。

做什么：对给定的几个会话（username），在微信全部消息分片里数它们的历史：总条数、本人发了多少条、来往过多少天、最早和最近一条的时间。
用途：判断「这个人跟本人有没有来往」——聊过很多的人不会是广告号（可以从历史推理）。
只读：和 remote_export.py 一样只 open(..., 'rb')，内存解密，不改库、不写盘；每次只处理给定的几个人，不导出任何聊天内容。
输入：WXL_ARGS（JSON）：{"users": ["wxid_example", ...]}
输出：WXL1 hist {stats: {username: {total, me, days, first, last}}, shards: [...]}，最后 WXL1 end。
"""
import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import struct
import sys
import time
import traceback
import wave
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timedelta, timezone

from Crypto.Cipher import AES
import zstandard as zstd

SRC = os.environ["WXL_SRC"]
ARGS = json.loads(os.environ.get("WXL_ARGS") or "{}")
CST = timezone(timedelta(hours=8))
PAGE, RES = 4096, 80
T0 = time.time()


def emit(kind, obj):
    raw = zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)
    sys.stdout.write("WXL1 %s %s\n" % (kind, base64.b64encode(raw).decode("ascii")))
    sys.stdout.flush()


def log(msg):
    sys.stderr.write("[%.1fs] %s\n" % (time.time() - T0, msg))
    sys.stderr.flush()


# ----------------------------------------------------------------- 内存解密（只读）
def _dec_page(key, page, pgno):
    iv = page[PAGE - RES:PAGE - RES + 16]
    if pgno == 1:
        d = AES.new(key, AES.MODE_CBC, iv).decrypt(page[16:PAGE - RES])
        return b"SQLite format 3\x00" + d + b"\x00" * RES
    return AES.new(key, AES.MODE_CBC, iv).decrypt(page[:PAGE - RES]) + b"\x00" * RES


class Source:
    def __init__(self):
        cfg = json.load(open(os.path.join(SRC, "config.json"), encoding="utf-8"))
        self.db_dir = cfg["db_dir"]
        keys = json.load(open(os.path.join(SRC, cfg["keys_file"]), encoding="utf-8"))
        self.keys = {k: v for k, v in keys.items() if not k.startswith("_")}
        self.account_dir = os.path.basename(os.path.dirname(self.db_dir))

    def key_for(self, rel):
        for c in (rel, rel.replace("\\", "/"), rel.replace("/", "\\")):
            if c in self.keys:
                return bytes.fromhex(self.keys[c]["enc_key"])
        return None

    def path_of(self, rel):
        return os.path.join(self.db_dir, rel.replace("\\", "/").replace("/", os.sep))

    def mtime(self, rel):
        p = self.path_of(rel)
        m = 0.0
        for q in (p, p + "-wal"):
            try:
                m = max(m, os.path.getmtime(q))
            except OSError:
                pass
        return m

    def open(self, rel, retries=3):
        key = self.key_for(rel)
        if key is None:
            raise RuntimeError("no key for " + rel)
        path = self.path_of(rel)
        last = None
        for attempt in range(retries):
            try:
                raw = open(path, "rb").read()
                n = len(raw) // PAGE
                out = bytearray(n * PAGE)
                for i in range(n):
                    out[i * PAGE:(i + 1) * PAGE] = _dec_page(key, raw[i * PAGE:(i + 1) * PAGE], i + 1)
                del raw
                wal = path + "-wal"
                if os.path.exists(wal) and os.path.getsize(wal) > 32:
                    w = open(wal, "rb").read()
                    s1, s2 = struct.unpack(">II", w[16:24])
                    fs, off = 24 + PAGE, 32
                    while off + fs <= len(w):
                        pg = struct.unpack(">I", w[off:off + 4])[0]
                        f1, f2 = struct.unpack(">II", w[off + 8:off + 16])
                        if pg and pg <= 1000000 and f1 == s1 and f2 == s2:
                            if pg * PAGE > len(out):
                                out.extend(b"\x00" * (pg * PAGE - len(out)))
                            out[(pg - 1) * PAGE:pg * PAGE] = _dec_page(key, w[off + 24:off + fs], pg)
                        off += fs
                    del w
                out[18] = 1   # 去掉 WAL 模式标记，才能用 deserialize 在内存里打开
                out[19] = 1
                conn = sqlite3.connect(":memory:")
                conn.deserialize(out)
                conn.execute("select count(*) from sqlite_master").fetchone()
                return conn
            except Exception as e:  # 读到微信正在写的半页：稍等重读
                last = e
                time.sleep(2)
        raise RuntimeError("open %s failed: %s" % (rel, last))


def main():
    users = [u for u in ARGS.get("users", []) if u]
    src = Source()
    contact = src.open("contact\\contact.db")
    names, alias = set(), {}
    for username, a in contact.execute("select username, alias from contact"):
        names.add(username)
        alias[username] = a or ""
    contact.close()
    base = src.account_dir
    cands = [base]
    m = re.fullmatch(r"(.+)_([0-9a-fA-F]{4,})", base)
    if m:
        cands.insert(0, m.group(1))
    self_user = next((c for c in cands if c in names), cands[0])
    self_names = {self_user, alias.get(self_user) or "\0"}
    tables = {"Msg_" + hashlib.md5(u.encode("utf-8")).hexdigest(): u for u in users}
    stats = {u: {"total": 0, "me": 0, "dates": set(), "first": None, "last": None} for u in users}
    shards = []
    for rel in sorted(k for k in src.keys if re.fullmatch(r"message[\\/]message_\d+\.db", k)):
        item = {"rel": rel}
        try:
            conn = src.open(rel)
        except Exception as e:
            item["error"] = str(e)[:200]
            shards.append(item)
            continue
        selfids = [rid for rid, un in conn.execute("select rowid, user_name from Name2Id") if un in self_names]
        have = {r[0] for r in conn.execute("select name from sqlite_master where type='table' and name like 'Msg\\_%' escape '\\'")}
        item["tables"] = 0
        for t, u in tables.items():
            if t not in have:
                continue
            item["tables"] += 1
            st = stats[u]
            # 10000 是系统提示（加好友、撤回之类），不算来往
            n, lo, hi = conn.execute("select count(*), min(create_time), max(create_time) from [%s] where local_type != 10000" % t).fetchone()
            if not n:
                continue
            ph = ",".join("?" * len(selfids)) if selfids else "NULL"
            me = conn.execute("select count(*) from [%s] where local_type != 10000 and real_sender_id in (%s)" % (t, ph), selfids).fetchone()[0] if selfids else 0
            for (d,) in conn.execute("select distinct date(create_time,'unixepoch','+8 hours') from [%s] where local_type != 10000" % t):
                st["dates"].add(d)
            st["total"] += n
            st["me"] += me
            st["first"] = lo if st["first"] is None else min(st["first"], lo)
            st["last"] = hi if st["last"] is None else max(st["last"], hi)
        conn.close()
        item["loaded"] = True
        shards.append(item)
        log("shard %s done" % rel)
    out = {}
    for u, st in stats.items():
        out[u] = {"total": st["total"], "me": st["me"], "days": len(st["dates"]), "first": st["first"], "last": st["last"]}
    emit("hist", {"stats": out, "shards": shards, "secs": round(time.time() - T0, 1)})
    emit("end", {"ok": True})
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        emit("error", {"error": "%s: %s" % (type(e).__name__, e), "trace": traceback.format_exc()[-1500:]})
        sys.exit(1)
