"""Zero-disk-write in-memory SQLCipher4 + strict WAL WeChat 4.x reader & 10-second smoke test."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from daily_pilot.config import load_config
from daily_pilot.wechat.dpapi import load_keys
from daily_pilot.wechat.wal import PAGE_SIZE, committed_frames

RESERVED_BYTES = 80
SYSTEM_USERS = {
    "weixin", "fmessage", "medianote", "newsapp", "notifymessage", "qqmail",
    "floatbottle", "tmessage", "lbsapp", "shakeapp", "brandsessionholder",
    "brandservicesessionholder", "officialaccounts", "masssendapp", "qmessage",
    "voipapp", "exmail_tool", "qqsync", "readerapp", "blogapp", "linkedinplugin",
    "downloaderapp", "cardpackage", "appbrandcustomerservicemsg",
    "userexperience_alarm", "opencustomerservicemsg",
}
_UNSAFE_XML = re.compile(r"<!DOCTYPE|<!ENTITY", re.I)


def _dec_page(key: bytes, page: bytes, pgno: int) -> bytes:
    from Crypto.Cipher import AES

    iv = page[PAGE_SIZE - RESERVED_BYTES : PAGE_SIZE - RESERVED_BYTES + 16]
    if pgno == 1:
        dec = AES.new(key, AES.MODE_CBC, iv).decrypt(page[16 : PAGE_SIZE - RESERVED_BYTES])
        return b"SQLite format 3\x00" + dec + b"\x00" * RESERVED_BYTES
    return AES.new(key, AES.MODE_CBC, iv).decrypt(page[: PAGE_SIZE - RESERVED_BYTES]) + b"\x00" * RESERVED_BYTES


def _file_fingerprint(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return (0, 0)


def decrypt_db_in_memory(db_path: Path, enc_key_hex: str, retries: int = 3) -> sqlite3.Connection:
    """Read-only in-memory SQLCipher4 decryption with strict WAL checksum & snapshot fingerprint verification."""
    key = bytes.fromhex(enc_key_hex)
    wal_path = Path(str(db_path) + "-wal")
    last_err: Exception | None = None

    for attempt in range(retries):
        try:
            fp_db_before = _file_fingerprint(db_path)
            fp_wal_before = _file_fingerprint(wal_path)

            raw = db_path.read_bytes()
            n_pages = len(raw) // PAGE_SIZE
            if n_pages == 0:
                raise RuntimeError("empty database file")
            out = bytearray(n_pages * PAGE_SIZE)
            for i in range(n_pages):
                chunk = raw[i * PAGE_SIZE : (i + 1) * PAGE_SIZE]
                out[i * PAGE_SIZE : (i + 1) * PAGE_SIZE] = _dec_page(key, chunk, i + 1)

            if wal_path.exists() and wal_path.stat().st_size > 32:
                wal_bytes = wal_path.read_bytes()
                frames, committed_size = committed_frames(wal_bytes)
                for pg, page in frames:
                    if pg <= 0 or pg > 2_000_000:
                        continue
                    if pg * PAGE_SIZE > len(out):
                        out.extend(b"\x00" * (pg * PAGE_SIZE - len(out)))
                    out[(pg - 1) * PAGE_SIZE : pg * PAGE_SIZE] = _dec_page(key, page, pg)
                if committed_size and committed_size * PAGE_SIZE < len(out):
                    del out[committed_size * PAGE_SIZE :]

            # Verify neither DB nor WAL changed while reading (prevents torn concurrent reads)
            if _file_fingerprint(db_path) != fp_db_before or _file_fingerprint(wal_path) != fp_wal_before:
                if attempt + 1 < retries:
                    time.sleep(0.6)
                    continue

            # Clear WAL mode flags in SQLite header so in-memory deserialize succeeds
            out[18] = 1
            out[19] = 1
            conn = sqlite3.connect(":memory:")
            conn.deserialize(bytes(out))
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            return conn
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(1.0)
    raise RuntimeError(f"ERR_DB_DECRYPT_FAILED ({db_path.name}): {last_err}")


def split_msg_type(local_type: Any) -> tuple[int, int]:
    try:
        t = int(local_type)
    except (TypeError, ValueError):
        return 0, 0
    return (t & 0xFFFFFFFF, t >> 32) if t > 0xFFFFFFFF else (t, 0)


def decode_content(content: Any, ct: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, bytes):
        if ct == 4:
            try:
                import zstandard as zstd

                return zstd.ZstdDecompressor().decompress(content).decode("utf-8", "replace")
            except Exception:
                return ""
        return content.decode("utf-8", "replace")
    return str(content)


def _xml_root(s: str) -> ET.Element | None:
    if not s or len(s) > 200_000 or _UNSAFE_XML.search(s):
        return None
    try:
        return ET.fromstring(s)
    except ET.ParseError:
        idx = s.find("<")
        if idx > 0:
            try:
                return ET.fromstring(s[idx:])
            except ET.ParseError:
                return None
    return None


def _clean(s: str, limit: int = 500) -> str:
    t = re.sub(r"\s+", " ", s or "").strip()
    return t if len(t) <= limit else t[:limit] + "…"


def parse_wechat_message(local_type: Any, content: str, is_group: bool) -> tuple[str, str]:
    """Parse WeChat 4.x message types into (kind, clean_text)."""
    base, sub = split_msg_type(local_type)
    body = content or ""
    if is_group and ":\n" in body[:80]:
        _, body = body.split(":\n", 1)

    if base == 1:
        return "text", _clean(body, 2000)
    if base == 3:
        return "image", "[图片]"
    if base == 34:
        return "voice", "[语音]"
    if base == 42:
        return "card", "[名片]"
    if base == 43:
        return "video", "[视频]"
    if base == 47:
        return "emoji", "[表情]"
    if base == 48:
        root = _xml_root(body)
        loc = root.find(".//location") if root is not None else None
        label = (loc.attrib.get("poiname") or loc.attrib.get("label") or "") if loc is not None else ""
        return "location", f"[位置] {_clean(label, 120)}" if label else "[位置]"
    if base == 50:
        return "call", "[语音/视频通话]"
    if base == 10000:
        return "system", f"[系统] {_clean(re.sub(r'<[^>]+>', '', body), 200)}"
    if base == 10002:
        return "revoke", "[撤回了一条消息]"

    if base == 49:
        root = _xml_root(body)
        title = _clean(root.findtext(".//appmsg/title") or "", 200) if root is not None else ""
        des = _clean(root.findtext(".//appmsg/des") or "", 200) if root is not None else ""
        if sub == 57:
            ref = _clean(root.findtext(".//refermsg/content") or "", 120) if root is not None else ""
            return "quote", f"{title}（引用：{ref}）" if ref else title
        if sub == 2000:
            fee = (root.findtext(".//wcpayinfo/feedesc") or "") if root is not None else ""
            memo = (root.findtext(".//wcpayinfo/pay_memo") or "") if root is not None else ""
            return "transfer", f"[转账 {fee}] {memo}".strip()
        if sub == 2001:
            return "redpacket", f"[红包] {title}".strip()
        if sub == 6:
            return "file", f"[文件] {title}"
        if sub == 19:
            return "forward", f"[合并转发] {title}"
        if sub in (33, 36, 44):
            return "miniprogram", f"[小程序] {title}"
        if sub == 51:
            return "channels", f"[视频号] {title}"
        if sub in (3, 4, 5):
            return "link", f"[链接] {title} {des}".strip()
        return "appmsg", f"[消息] {title or _clean(body, 160)}"

    return f"type_{base}", _clean(body, 200)


class LocalWeChatReader:
    """Zero-disk-write local WeChat 4.x reader."""

    def __init__(self, db_dir: str | Path | None = None, keys: dict[str, Any] | None = None) -> None:
        cfg = load_config()
        resolved_dir = db_dir or cfg.get("wechat", {}).get("account_dir") or ""
        if resolved_dir and not str(resolved_dir).endswith("db_storage"):
            cand = Path(resolved_dir) / "db_storage"
            if cand.is_dir():
                resolved_dir = str(cand)
        self.db_dir = Path(resolved_dir) if resolved_dir else Path()
        raw_keys = keys if keys is not None else load_keys()
        self.keys = {k: v for k, v in raw_keys.items() if not k.startswith("_") and isinstance(v, dict)}

    def _key_for(self, rel: str) -> str | None:
        for c in (rel, rel.replace("\\", "/"), rel.replace("/", "\\")):
            if c in self.keys and self.keys[c].get("enc_key"):
                return str(self.keys[c]["enc_key"])
        return None

    def _path_of(self, rel: str) -> Path:
        return self.db_dir / Path(rel.replace("\\", "/"))

    def load_contacts(self) -> dict[str, str]:
        names, _ = self.load_contacts_with_meta()
        return names

    def load_contacts_with_meta(self) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
        enc = self._key_for("contact/contact.db")
        if not enc:
            return {}, {}
        conn = decrypt_db_in_memory(self._path_of("contact/contact.db"), enc)
        names: dict[str, str] = {}
        meta: dict[str, dict[str, Any]] = {}
        try:
            for row in conn.execute("SELECT username, remark, nick_name, verify_flag FROM contact"):
                u, remark, nick, vf = row[0], row[1] or "", row[2] or "", row[3] or 0
                if u:
                    names[u] = remark or nick or u
                    meta[u] = {"remark": remark, "nick": nick, "verify_flag": vf}
        finally:
            conn.close()
        return names, meta

    def _load_session_usernames(self) -> set[str]:
        enc = self._key_for("session/session.db")
        if not enc or not self._path_of("session/session.db").is_file():
            return set()
        try:
            conn = decrypt_db_in_memory(self._path_of("session/session.db"), enc)
            try:
                return {r[0] for r in conn.execute("SELECT username FROM SessionTable") if r and r[0]}
            finally:
                conn.close()
        except Exception:
            return set()

    def _detect_self_username(self, contacts: dict[str, str]) -> str:
        account_dir = self.db_dir.parent.name
        m = re.fullmatch(r"(.+)_([0-9a-fA-F]{4,})", account_dir)
        cands = [m.group(1), account_dir] if m else [account_dir]
        for c in cands:
            if c in contacts:
                return c
        return cands[0]

    def pull_messages(
        self,
        start_ts: int,
        end_ts: int,
        chat_filter: str = "",
        limit_per_chat: int = 0,
        include_media: bool = False,
    ) -> dict[str, Any]:
        """Every message of every chat between start_ts and end_ts, oldest first. limit_per_chat > 0 caps each chat
        (quick checks only); a capped chat says so ("truncated"), it is never cut without a word: a busy chat used to
        lose its whole afternoon to a cap of 200."""
        if not self.db_dir.is_dir():
            return {"ok": False, "code": "ERR_WECHAT_DATA_NOT_FOUND", "error": "未配置有效的微信 db_storage 目录"}
        if not self.keys:
            return {
                "ok": False,
                "code": "ERR_NO_WECHAT_KEYS",
                "error": "尚未提取微信密钥，请先运行 `daily-pilot wechat setup`。",
            }

        try:
            contacts, contact_meta = self.load_contacts_with_meta()
        except Exception as exc:
            msg = str(exc)
            if "file is not a database" in msg.lower():
                return {
                    "ok": False,
                    "code": "ERR_KEY_EXPIRED",
                    "title": "微信密钥已失效（微信重登或升级后常见）",
                    "user_action": "请运行 `daily-pilot wechat setup --force` 重新提取密钥。",
                    "raw": msg,
                }
            return {"ok": False, "code": "ERR_DB_OPEN_FAILED", "error": msg}

        self_user = self._detect_self_username(contacts)
        universe: set[str] = set(contacts.keys()) | self._load_session_usernames() | {"filehelper"}

        msg_dir = self.db_dir / "message"
        shards = sorted(msg_dir.glob("message_*.db")) if msg_dir.is_dir() else []
        missing_key_shards: list[str] = []
        chats: dict[str, dict[str, Any]] = {}
        q = chat_filter.strip().lower()

        for shard in shards:
            rel = f"message/{shard.name}"
            mtime = max(
                shard.stat().st_mtime,
                Path(str(shard) + "-wal").stat().st_mtime if Path(str(shard) + "-wal").exists() else 0.0,
            )
            if mtime < start_ts - 3600:
                continue
            enc = self._key_for(rel)
            if not enc:
                missing_key_shards.append(rel)
                continue
            conn = decrypt_db_in_memory(shard, enc)
            try:
                # Merge per-shard Name2Id table so group chats & non-friend threads resolve cleanly
                name2id: dict[int, str] = {}
                try:
                    for rid, un in conn.execute("SELECT rowid, user_name FROM Name2Id"):
                        if un:
                            name2id[int(rid)] = un
                            universe.add(un)
                except sqlite3.OperationalError:
                    pass

                hash_map = {f"Msg_{hashlib.md5(u.encode('utf-8')).hexdigest()}": u for u in universe}

                tables = [
                    r[0]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg\\_%' ESCAPE '\\'")
                ]
                for tbl in tables:
                    uname = hash_map.get(tbl, tbl)
                    if uname in SYSTEM_USERS or uname.startswith(("gh_", "service_", "brand")):
                        continue
                    vf = contact_meta.get(uname, {}).get("verify_flag", 0)
                    if vf and not uname.endswith("@chatroom"):
                        continue
                    display = "文件传输助手" if uname == "filehelper" else contacts.get(uname, uname)
                    if q and (q not in uname.lower() and q not in display.lower()):
                        continue
                    is_group = uname.endswith("@chatroom")
                    sql = (
                        f'SELECT local_id, local_type, create_time, real_sender_id, message_content, WCDB_CT_message_content '
                        f'FROM "{tbl}" WHERE create_time >= ? AND create_time < ? '
                        f'ORDER BY create_time ASC' + (' LIMIT ?' if limit_per_chat > 0 else '')
                    )
                    params: tuple[Any, ...] = (start_ts, end_ts) + ((limit_per_chat,) if limit_per_chat > 0 else ())
                    try:
                        rows = conn.execute(sql, params).fetchall()
                        more = 0
                        if limit_per_chat > 0 and len(rows) >= limit_per_chat:
                            more = int(conn.execute(f'SELECT COUNT(*) FROM "{tbl}" WHERE create_time >= ? AND create_time < ?',
                                                    (start_ts, end_ts)).fetchone()[0]) - len(rows)
                    except sqlite3.OperationalError:
                        continue
                    if not rows:
                        continue
                    entry = chats.setdefault(
                        uname,
                        {"username": uname, "display_name": display, "is_group": is_group, "messages": []},
                    )
                    if more > 0:
                        entry["truncated"] = int(entry.get("truncated", 0)) + more
                    for local_id, ltype, cts, rsid, content, ct in rows:
                        decoded = decode_content(content, ct)
                        kind, text = parse_wechat_message(ltype, decoded, is_group)
                        sender_uid = name2id.get(int(rsid), "") if rsid is not None else ""
                        from_me = bool(sender_uid and sender_uid == self_user)
                        sender_name = "我" if from_me else (contacts.get(sender_uid, sender_uid) if sender_uid else "")
                        message = {
                            "id": local_id,
                            "ts": cts,
                            "time": datetime.fromtimestamp(cts).strftime("%Y-%m-%d %H:%M:%S"),
                            "from_me": from_me,
                            "sender": sender_name,
                            "kind": kind,
                            "text": text,
                        }
                        if include_media and kind in {"image", "file", "forward"}:
                            from daily_pilot.wechat.inbox_media import forwarded_references, references

                            root = _xml_root(decoded)
                            if root is not None:
                                if kind == "forward":
                                    record = root.find(".//recorditem")
                                    nested = _xml_root(record.text or "") if record is not None else None
                                    if nested is not None:
                                        message["media_refs"] = forwarded_references(nested)
                                else:
                                    message["media_refs"] = references(kind, root)
                        entry["messages"].append(message)
            finally:
                conn.close()

        for c in chats.values():          # one chat can be spread over several message_N.db shards
            c["messages"].sort(key=lambda m: (m["ts"], m["id"]))
        chat_list = sorted(chats.values(), key=lambda c: len(c["messages"]), reverse=True)
        return {
            "ok": True,
            "mode": "local",
            "self_user": self_user,
            "start_ts": start_ts,
            "end_ts": end_ts,
            "chat_count": len(chat_list),
            "message_count": sum(len(c["messages"]) for c in chat_list),
            "missing_key_shards": missing_key_shards,
            "chats": chat_list,
        }


def smoke_test_filehelper(hours: int = 24) -> dict[str, Any]:
    """10-second verification loop: pull recent messages from 'filehelper' (文件传输助手)."""
    now = int(time.time())
    start = now - max(1, hours) * 3600
    reader = LocalWeChatReader()
    res = reader.pull_messages(start_ts=start, end_ts=now, chat_filter="filehelper", limit_per_chat=20)
    if not res.get("ok"):
        return res
    msgs = res["chats"][0]["messages"] if res["chats"] else []
    return {
        "ok": True,
        "verified": True,
        "filehelper_messages": len(msgs),
        "latest_sample": msgs[-3:] if msgs else [],
        "hint": (
            "微信本地只读解密验收通过！"
            if msgs
            else "数据库连接与解密均成功！最近 24 小时「文件传输助手」暂无新消息，可往文件传输助手发一句「测试」再复测。"
        ),
    }


REMOTE_TIMEOUT_S = 600


def pull_wechat(
    hours: int = 24,
    chat_filter: str = "",
    date_str: str = "",
) -> dict[str, Any]:
    cfg = load_config()
    wcfg = cfg.get("wechat", {})
    mode = wcfg.get("mode", "local")

    if date_str:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        start_ts = int(dt.timestamp())
        end_ts = int((dt + timedelta(days=1)).timestamp())
    else:
        end_ts = int(time.time())
        start_ts = end_ts - max(1, hours) * 3600

    if mode == "remote":
        host = wcfg.get("remote_host", "")
        if not host:
            return {
                "ok": False,
                "code": "ERR_WECHAT_REMOTE_NOT_CONFIGURED",
                "title": "当前处于微信远程模式，但未配置 Windows 远端主机",
                "user_action": "如在 Windows 本机使用，请设 `wechat.mode=local`；如在 Mac 连 Windows，请配 `wechat.remote_host`。",
            }
        # Invoke daily-pilot wechat pull on the remote Windows host over SSH
        user = wcfg.get("remote_user", "")
        target = f"{user}@{host}" if user else host
        py = str(wcfg.get("remote_python") or "python")
        # A day goes over as that day (`--date`, which every version understands), not as "the last N hours": filling
        # in a missed day used to fetch the hours before now instead.
        window = f"--date {date_str}" if date_str else f"--hours {max(1, int(hours))}"
        # Names of chats are written by other people, and that computer's shell would read signs in them as commands.
        # Such a name stays here: everything is fetched, and sorted out below.
        plain = bool(re.fullmatch(r"[\w .()（）·@-]+", chat_filter))
        ask = f"wechat pull {window} --json" + (f' --chat "{chat_filter}"' if plain else "")
        remote_cmd = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=8",
            target,
            f"{py} -m daily_pilot {ask}",
        ]
        if wcfg.get("remote_key"):
            remote_cmd[1:1] = ["-i", wcfg["remote_key"]]
        # A whole day of a busy WeChat takes a while to decrypt and read on the other computer: one minute was not enough
        try:
            timeout = max(30, int(wcfg.get("remote_timeout") or REMOTE_TIMEOUT_S))
        except (TypeError, ValueError):
            timeout = REMOTE_TIMEOUT_S
        try:
            proc = subprocess.run(remote_cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
            if proc.returncode not in (0, 255) and py == "python" and "{" not in proc.stdout:
                # Installed the usual way it lives in an environment of its own, and only its command is known there.
                remote_cmd[-1] = f"daily-pilot {ask}"
                proc = subprocess.run(remote_cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "code": "ERR_WECHAT_REMOTE_TIMEOUT",
                "error": f"Windows 那台电脑 {timeout} 秒没读完微信记录（可能睡着了、网络慢，或这一天的聊天特别多）",
                "user_action": "确认那台电脑开着、微信登录着；聊天很多的话把 `wechat.remote_timeout` 调大（单位秒）再试。",
            }
        if proc.returncode != 0:
            return {"ok": False, "code": "ERR_WECHAT_REMOTE_SSH", "error": (proc.stderr or proc.stdout).strip()}
        import json as _json

        try:
            got = _json.loads(proc.stdout)
            if chat_filter and not plain and got.get("ok"):
                q = chat_filter.strip().lower()
                got["chats"] = [c for c in got.get("chats") or [] if q in str(c.get("username")).lower() or q in str(c.get("display_name")).lower()]
                got["chat_count"], got["message_count"] = len(got["chats"]), sum(len(c.get("messages") or []) for c in got["chats"])
            return got
        except (ValueError, AttributeError):
            return {"ok": False, "code": "ERR_WECHAT_REMOTE_OUTPUT", "error": "Windows 那边返回的不是完整的结果", "raw": proc.stdout[-500:]}

    return LocalWeChatReader().pull_messages(start_ts=start_ts, end_ts=end_ts, chat_filter=chat_filter)
