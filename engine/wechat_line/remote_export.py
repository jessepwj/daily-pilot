# -*- coding: utf-8 -*-
"""微信线 · Windows 端只读导出（local 模式由本机 venv python 直接起；remote 模式经 remote_py.py 从 stdin 送到 Windows 的 venv python 里执行；Windows 上不落任何文件）。

做什么：把源机 PC 微信（Weixin 4.x）的本地库在内存里读出来（不写缓存），
        导出 [start, end) 时间窗内本人和真人的聊天文字；语音按需解成 16k wav 回传（本机端转写）。
只读：只 open(..., 'rb') 读微信库和 WAL；不改库、不写盘、不起服务。密钥只在本进程内存里用，不外传。
输入：环境变量 WXL_SRC（放 config.json 和 all_keys.json 的目录）、WXL_ARGS（JSON）：
  mode      "export" | "selftest" | "probe"（probe 只数联系人、密钥、库文件和微信进程，不读聊天内容，给体检用）
  start,end epoch 秒，窗口 [start, end)
  group_ctx_before   群聊上下文往前取多少秒（默认 3 小时用于找 anchor 前文）
  voice     true 时回传窗口内（保留下来的）语音 wav
  voice_skip  [[username, local_id, create_time], ...] 本机端已有转写，不再回传
  self_ids  本人的微信号列表（补充；缺省从账号目录名推出）
  group     群聊规则 {mode: involved|none, exclude: [...], drop_at_all, drop_bots, before_n, before_secs, after_n, after_secs}，缺的键用 GROUP_DEFAULT
输出（stdout，一行一条记录，ASCII 安全）：
  WXL1 <kind> <base64(zlib(json))>      kind = meta | chat | voice | end | error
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
_zdctx = zstd.ZstdDecompressor()

# 群聊规则的缺省（和 scripts/prconfig.py 的 wechat.group 一致；正常由本机端按配置传进来）
GROUP_DEFAULT = {"mode": "involved", "exclude": [], "drop_at_all": True, "drop_bots": True,
                 "before_n": 8, "before_secs": 1200, "after_n": 4, "after_secs": 180}

# 非真人的固定账号（公众号、服务号、系统号）。@openim（企业微信联系人）是真人，保留。
SYSTEM_USERS = {
    "weixin", "fmessage", "medianote", "newsapp", "notifymessage", "qqmail", "floatbottle", "tmessage",
    "lbsapp", "shakeapp", "brandsessionholder", "brandservicesessionholder", "officialaccounts",
    "masssendapp", "qmessage", "voipapp", "exmail_tool", "qqsync", "readerapp", "blogapp", "linkedinplugin",
    "downloaderapp", "cardpackage", "appbrandcustomerservicemsg", "userexperience_alarm", "opencustomerservicemsg",
}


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


# ----------------------------------------------------------------- 内容解析
def split_type(t):
    try:
        t = int(t)
    except (TypeError, ValueError):
        return 0, 0
    return (t & 0xFFFFFFFF, t >> 32) if t > 0xFFFFFFFF else (t, 0)


def decode_text(content, ct):
    if content is None:
        return None
    if isinstance(content, bytes):
        if ct == 4:
            try:
                return _zdctx.decompress(content).decode("utf-8", "replace")
            except Exception:
                return None
        return content.decode("utf-8", "replace")
    return content


_UNSAFE = re.compile(r"<!DOCTYPE|<!ENTITY", re.I)


def xml_root(s, limit=200000):
    if not s or len(s) > limit or _UNSAFE.search(s):
        return None
    try:
        return ET.fromstring(s)
    except ET.ParseError:
        i = s.find("<")
        if i > 0:
            try:
                return ET.fromstring(s[i:])
            except ET.ParseError:
                return None
        return None


def clean(s, n=400):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def strip_query(url):
    return re.sub(r"[?#].*$", "", url or "")[:160]


def parse_message(local_type, content, is_group, names):
    """返回 (kind, text, extra)。extra 可含 ref（引用）、voice_ms、pay 等。"""
    base, sub = split_type(local_type)
    sender_prefix = ""
    body = content or ""
    if is_group and ":\n" in body[:80]:
        sender_prefix, body = body.split(":\n", 1)
    if base == 1:
        return "text", body, {"prefix": sender_prefix}
    if base == 3:
        return "image", "[图片]", {"prefix": sender_prefix}
    if base == 34:
        r = xml_root(body)
        ms = 0
        if r is not None:
            v = r.find(".//voicemsg")
            if v is not None:
                try:
                    ms = int(v.get("voicelength") or 0)
                except ValueError:
                    ms = 0
        return "voice", "[语音 %ds]" % round(ms / 1000.0) if ms else "[语音]", {"prefix": sender_prefix, "voice_ms": ms}
    if base == 43:
        r = xml_root(body)
        sec = ""
        if r is not None:
            v = r.find(".//videomsg")
            if v is not None and v.get("playlength"):
                sec = " %ss" % v.get("playlength")
        return "video", "[视频%s]" % sec, {"prefix": sender_prefix}
    if base == 47:
        return "sticker", "[表情]", {"prefix": sender_prefix}
    if base == 48:
        r = xml_root(body)
        label = ""
        if r is not None:
            loc = r.find(".//location")
            if loc is not None:
                label = clean("%s %s" % (loc.get("poiname") or "", loc.get("label") or ""), 120)
        return "location", "[位置] " + label if label else "[位置]", {"prefix": sender_prefix}
    if base == 42:
        r = xml_root(body)
        nick = r.get("nickname") if r is not None else ""
        return "card", "[名片] " + (nick or ""), {"prefix": sender_prefix}
    if base == 50:
        r = xml_root(body)
        t = clean((r.findtext(".//msg") if r is not None else "") or "", 80)
        return "call", "[通话] " + t if t else "[通话]", {"prefix": sender_prefix}
    if base == 10000:
        txt = body
        if "<sysmsg" in body:
            r = xml_root(body)
            if r is not None:
                txt = r.findtext(".//content") or r.findtext(".//template") or ""
                txt = re.sub(r"<[^>]+>", "", txt)
        return "system", "[系统] " + clean(txt, 160), {"prefix": ""}
    if base == 10002:
        return "recall", "[撤回]", {"prefix": sender_prefix}
    if base == 49:
        return parse_app(body, sub, sender_prefix)
    return "other", "[type=%s]" % local_type, {"prefix": sender_prefix}


def parse_app(body, sub, prefix):
    root = xml_root(body, limit=600000)
    extra = {"prefix": prefix}
    if root is None:
        return "link", "[链接/文件]", extra
    app = root.find(".//appmsg")
    if app is None:
        return "link", "[链接/文件]", extra
    title = clean(app.findtext("title") or "", 300)
    des = clean(app.findtext("des") or "", 300)
    try:
        at = int((app.findtext("type") or "").strip() or sub or 0)
    except ValueError:
        at = sub or 0
    if at == 57:
        ref = app.find(".//refermsg")
        if ref is not None:
            rc = ref.findtext("content") or ""
            # 被引用的内容可能本身是 xml（图片、链接）：取 title 或标成类型
            rr = xml_root(rc) if rc.lstrip().startswith("<") else None
            if rr is not None:
                t2 = rr.findtext(".//title")
                rc = "[引用的%s]" % ("链接/文件：" + clean(t2, 80) if t2 else "非文本消息")
            extra["ref"] = {
                "svrid": (ref.findtext("svrid") or "").strip(),
                "user": (ref.findtext("chatusr") or ref.findtext("fromusr") or "").strip(),
                "name": clean(ref.findtext("displayname") or "", 40),
                "text": clean(rc, 240),
            }
        return "quote", title or "[引用]", extra
    if at == 2000:
        p = app.find(".//wcpayinfo")
        amt = clean(p.findtext("feedesc") or "", 40) if p is not None else ""
        memo = clean(p.findtext("pay_memo") or "", 80) if p is not None else ""
        st = (p.findtext("paysubtype") or "").strip() if p is not None else ""
        state = {"1": "发起转账", "3": "已收款", "4": "已退还", "5": "已过期退还", "8": "发起转账", "9": "确认收款"}.get(st, "转账")
        extra["pay"] = {"kind": "transfer", "amount": amt, "memo": memo, "state": state}
        return "transfer", "[转账·%s] %s %s" % (state, amt, memo), extra
    if at == 2001:
        p = app.find(".//wcpayinfo")
        t = clean(p.findtext("sendertitle") or "", 60) if p is not None else ""
        extra["pay"] = {"kind": "redpacket", "memo": t}
        return "redpacket", "[红包] " + t, extra
    if at == 6:
        ext = clean(app.findtext(".//fileext") or "", 10)
        size = app.findtext(".//totallen") or ""
        extra["file"] = {"name": title, "ext": ext, "size": size}
        return "file", "[文件] " + title, extra
    if at == 19:
        # 合并转发的聊天记录：取记录里每条的发送者和文字
        lines = []
        ri = app.findtext("recorditem") or ""
        rr = xml_root(ri) if ri else None
        if rr is not None:
            for di in rr.iter("dataitem"):
                nm = di.findtext("sourcename") or ""
                tx = di.findtext("datadesc") or ""
                if tx:
                    lines.append("%s: %s" % (nm, clean(tx, 120)))
                if len(lines) >= 30:
                    break
        if not lines and des:
            lines = [des]
        extra["records"] = lines
        return "forward", "[聊天记录] %s" % title + ("\n" + "\n".join(lines) if lines else ""), extra
    if at in (33, 36, 44):
        app_name = clean(app.findtext(".//sourcedisplayname") or app.findtext("appname") or "", 40)
        return "miniprogram", "[小程序] %s%s" % (title, "（%s）" % app_name if app_name else ""), extra
    if at == 51:
        f = app.find(".//finderFeed")
        nick = clean(f.findtext("nickname") or "", 40) if f is not None else ""
        d = clean(f.findtext("desc") or "", 160) if f is not None else ""
        return "channels", "[视频号] %s %s" % (nick, d), extra
    if at == 5 or at == 4 or at == 3 or at == 36:
        url = strip_query(app.findtext("url") or "")
        extra["url"] = url
        return "link", "[链接] %s%s%s" % (title, "｜" + des if des and des != title else "", "｜" + url if url else ""), extra
    return "link", "[链接/文件] %s%s" % (title, "｜" + des if des and des != title else ""), extra


BOT_NAME = re.compile(r"机器人|助手|管家|小秘书|群管|入群欢迎|\bbot\b|robot|assistant", re.I)

# 群里 @所有人 的消息不收，但里面带「要本人做事/带期限」措辞的，在覆盖说明里留一句话让整理侧看得见（2026-10-23）。
# 这份正则和 wxl_filter.ASK_CUES 是同一条：本文件在 Windows 上单文件执行不能 import，所以内联复制，改一边要改另一边。
ASK_CUES = re.compile(r"请(?:务必|尽快|及时)?(?:发|回复|回|填|确认|提供|提交|补|于|在.{0,10}前)|烦请|麻烦(?:你|您|各位)?(?:发|回|填|确认|提供)|务必|最晚|截止时间"
                      r"|(?:报名|提交|回复|发送|填写|确认).{0,14}(?:截止|之前|以前)|(?:截止|之前|以前).{0,6}(?:报名|提交|回复|发送|填写|确认)")


def is_bot_sender(uid, name):
    """群里的机器人：公众号/应用号推送进群，或显示名带机器人、助手、管家这类字眼的成员。本人发的不会走到这里。
    宁可少判：真人的备注里恰好带这些字会被漏收，所以每个被排除的发言者都记进覆盖说明（group_bot），看得到。"""
    u = (uid or "").lower()
    if u.startswith("gh_") or u.endswith("@app") or u.endswith("@opencustomerservicemsg"):
        return True
    return bool(BOT_NAME.search(name or ""))


def at_flags(source_text, self_names):
    """从 msgsource 的 atuserlist 判断 @ 了谁。"""
    out = {"at_me": False, "at_all": False}
    if not source_text:
        return out
    m = re.search(r"<atuserlist>(.*?)</atuserlist>", source_text, re.S)
    if m:
        lst = [x.strip() for x in m.group(1).split(",") if x.strip()]
        if "notify@all" in lst:
            out["at_all"] = True
        if any(x in self_names for x in lst):
            out["at_me"] = True
    return out


# ----------------------------------------------------------------- 主流程
def is_person_chat(username, info):
    """私聊里哪些算真人（公众号、服务号、系统号、商家客服不算）。"""
    u = username
    if u.endswith("@chatroom"):
        return False
    if u.startswith("gh_") or u in SYSTEM_USERS or u.startswith("service_") or u.startswith("brand"):
        return False
    if u.endswith("@opencustomerservicemsg") or u.endswith("@app"):
        return False
    vf = (info or {}).get("verify_flag") or 0
    if vf and vf not in (0,):
        # 认证号：公众号 / 服务号 / 企业；企业微信真人联系人 verify_flag 一般为 0
        return False
    return True


def weixin_running():
    """PC 微信的进程在不在（查不到返回 None）。"""
    try:
        import subprocess
        tl = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace", timeout=20).stdout
        return "Weixin.exe" in tl
    except Exception:
        return None


def group_excluded(rules, user, display):
    """按配置不收的群：群名里含 exclude 里的字，或群 ID 等于它。"""
    return any(x and (x == user or x in (display or "")) for x in rules.get("exclude") or [])


def chat_wanted(only, user, display):
    """a["only"]：只导出这些会话（会话 ID 完全相等，或名字/备注里含这段字）；没给就全部。
    人工查证某一个会话时用，别的会话的内容不离开 Windows（2026-11-18 加，日常导出不传这个参数，行为不变）。"""
    if not only:
        return True
    return any(x and (x == user or x in (display or "")) for x in only)


def pick_group_msgs(msgs, start, end, rules):
    """群聊消息怎么取：rules["mode"] == "all" 取窗口内全部（人工查证用，不做「和本人相关」筛选）；
    其余按原来的 select_group_context（本人发的、@本人的、回复本人的加上下文）。"""
    if rules.get("mode") == "all":
        return [x for x in msgs if start <= x["ts"] < end]
    return select_group_context(msgs, start, end, rules)


def main():
    a = ARGS
    rules = {**GROUP_DEFAULT, **(a.get("group") or {})}
    mode = a.get("mode", "export")
    start, end = int(a.get("start", 0)), int(a.get("end", 0))   # probe 不需要窗口
    ctx_before = int(a.get("group_ctx_before", 3 * 3600))
    only = a.get("only") or []                              # 只导出这些会话（见 chat_wanted）
    raw_ids = {int(x) for x in (a.get("raw") or [])}        # 这些 local_id 的原始消息内容（转发聊天记录的 XML 等）另发一条 raw 记录
    lo = start - ctx_before
    src = Source()
    emit("meta", {"started": time.time(), "mode": mode, "start": start, "end": end, "account_dir": src.account_dir,
                  "db_dir_ok": os.path.isdir(src.db_dir)})
    if mode == "selftest":
        n = int(a.get("bytes", 5000000))
        blob = os.urandom(n)
        emit("voice", {"selftest": True, "len": n, "sha": hashlib.sha256(blob).hexdigest(), "b64": base64.b64encode(blob).decode("ascii")})
        emit("end", {"ok": True})
        return 0

    cov = {"shards": [], "errors": [], "unresolved_tables": [], "excluded": {"official": 0, "system": 0, "group_no_involve": 0, "group_bot": 0, "group_at_all": 0, "group_excluded": 0},
           "excluded_names": {"official_or_system": [], "group_no_involve": [], "group_bot": [], "group_at_all": [], "group_excluded": []}}

    # ---- 联系人
    contact_conn = src.open("contact\\contact.db")
    names, info = {}, {}
    for username, nick, remark, vf, lt, alias in contact_conn.execute(
            "select username, nick_name, remark, verify_flag, local_type, alias from contact"):
        names[username] = remark or nick or username
        info[username] = {"nick": nick or "", "remark": remark or "", "verify_flag": vf or 0, "local_type": lt, "alias": alias or ""}
    contact_conn.close()
    base = src.account_dir
    cands = [base]
    m = re.fullmatch(r"(.+)_([0-9a-fA-F]{4,})", base)
    if m:
        cands.insert(0, m.group(1))
    self_user = next((c for c in cands if c in names), cands[0])
    self_names = {self_user, info.get(self_user, {}).get("alias") or "\0"} | {str(x) for x in (a.get("self_ids") or []) if x}
    emit("meta", {"self": self_user, "contacts": len(names)})

    # ---- 会话表（用来补用户名与统计 session-only）
    sess = src.open("session\\session.db")
    session_rows = {u: (ts, summ) for u, ts, summ in sess.execute("select username, last_timestamp, summary from SessionTable")}
    sess.close()
    universe = set(names) | set(session_rows)

    # ---- 消息分片（剪枝：库文件和 WAL 最后一次写入早于窗口起点的，不可能含窗口内消息）
    msg_rels = sorted(k for k in src.keys if re.fullmatch(r"message[\\/]message_\d+\.db", k))
    media_rels = sorted(k for k in src.keys if re.search(r"media_\d+\.db$", k))
    all_msg_files = []
    try:
        for f in os.listdir(os.path.join(src.db_dir, "message")):
            if re.fullmatch(r"message_\d+\.db", f):
                all_msg_files.append(f)
    except OSError:
        pass
    keyed = {os.path.basename(k.replace("\\", "/")) for k in msg_rels}
    cov["message_db_files"] = sorted(all_msg_files)
    cov["missing_key_message_db_files"] = sorted(set(all_msg_files) - keyed)
    cov["missing_key_shards"] = []
    for f in cov["missing_key_message_db_files"]:
        try:
            cov["missing_key_shards"].append({"file": f, "mtime": os.path.getmtime(os.path.join(src.db_dir, "message", f))})
        except OSError:
            cov["missing_key_shards"].append({"file": f, "mtime": None})

    if mode == "probe":
        # 体检：只数数，不读任何聊天内容
        emit("end", {"ok": True, "probe": {"contacts": len(names), "sessions": len(session_rows), "keys": len(src.keys), "message_dbs": len(msg_rels),
                                           "message_dbs_without_key": cov["missing_key_message_db_files"],
                                           "latest_db_write": max([src.mtime(r) for r in msg_rels] + [0]), "weixin_running": weixin_running(), "now": time.time()}})
        return 0

    shard_conns = []   # (rel, conn, name2id)
    for rel in msg_rels:
        mt = src.mtime(rel)
        item = {"rel": rel, "mtime": mt}
        if mt < lo:
            item["skipped"] = "stale-before-window"
            cov["shards"].append(item)
            continue
        try:
            conn = src.open(rel)
        except Exception as e:
            item["error"] = str(e)[:200]
            cov["errors"].append({"stage": "open-shard", "rel": rel, "reason": str(e)[:200]})
            cov["shards"].append(item)
            continue
        n2i = {rid: un for rid, un in conn.execute("select rowid, user_name from Name2Id") if un}
        universe |= set(n2i.values())
        shard_conns.append((rel, conn, n2i))
        item["loaded"] = True
        cov["shards"].append(item)
        log("shard %s loaded" % rel)
    table_to_user = {"Msg_" + hashlib.md5(u.encode("utf-8")).hexdigest(): u for u in universe}

    # ---- 取窗口内消息
    chats = {}   # username -> list of msg dict
    newest_ts = 0
    for rel, conn, n2i in shard_conns:
        tables = [r[0] for r in conn.execute("select name from sqlite_master where type='table' and name like 'Msg\\_%' escape '\\'")]
        for t in tables:
            try:
                rows = conn.execute(
                    "select local_id, server_id, local_type, create_time, real_sender_id, message_content, WCDB_CT_message_content, source, WCDB_CT_source "
                    "from [%s] where create_time >= ? and create_time < ? order by create_time" % t, (lo, end)).fetchall()
            except Exception as e:
                cov["errors"].append({"stage": "query-table", "rel": rel, "table": t, "reason": str(e)[:120]})
                continue
            if not rows:
                continue
            user = table_to_user.get(t)
            if user is None:
                cov["unresolved_tables"].append({"table": t, "rel": rel, "n": len(rows)})
                continue
            lst = chats.setdefault(user, [])
            for (local_id, server_id, lt, ts, rsid, content, ct, srcx, srct) in rows:
                sender_user = n2i.get(rsid, "")
                lst.append((local_id, server_id, lt, ts, sender_user, content, ct, srcx, srct, rel))
                newest_ts = max(newest_ts, ts)

    # ---- 逐个会话判断要不要、怎么收
    out_chats = []
    voice_wanted = []   # (username, local_id, ts)
    for user in sorted(chats):
        raw = chats[user]
        raw.sort(key=lambda r: (r[3], r[0]))
        is_group = user.endswith("@chatroom")
        ci = info.get(user, {})
        display = names.get(user, user)
        if not chat_wanted(only, user, display):
            continue
        filehelper = (user == "filehelper")
        if not is_group and not filehelper and not is_person_chat(user, ci):
            key = "official" if (user.startswith("gh_") or ci.get("verify_flag")) else "system"
            cov["excluded"][key] += 1
            if len(cov["excluded_names"]["official_or_system"]) < 80:
                cov["excluded_names"]["official_or_system"].append([display, len(raw)])
            continue
        if is_group and (rules["mode"] == "none" or group_excluded(rules, user, display)):
            cov["excluded"]["group_excluded"] += 1
            if len(cov["excluded_names"]["group_excluded"]) < 120:
                cov["excluded_names"]["group_excluded"].append([display, len([x for x in raw if start <= x[3] < end])])
            continue
        msgs = []
        for (local_id, server_id, lt, ts, sender_user, content, ct, srcx, srct, rel) in raw:
            text = decode_text(content, ct)
            if local_id in raw_ids:
                emit("raw", {"username": user, "id": local_id, "local_type": lt, "content": text})
            kind, body, extra = parse_message(lt, text, is_group, names)
            if not sender_user and extra.get("prefix"):
                sender_user = extra["prefix"]
            sender = "me" if sender_user in self_names else (names.get(sender_user, sender_user) if sender_user else ("" if not is_group else ""))
            if not is_group and not sender_user:
                sender = "" if kind == "system" else display
                sender_user = "" if kind == "system" else user
            m = {"id": local_id, "svr": server_id, "ts": ts, "from": sender, "uid": sender_user, "kind": kind, "text": body}
            if kind == "voice":
                m["voice_ms"] = extra.get("voice_ms", 0)
            for k in ("ref", "pay", "file", "records", "url"):
                if k in extra:
                    m[k] = extra[k]
            if is_group:
                if sender != "me" and is_bot_sender(sender_user, sender):
                    m["bot"] = True
                st = decode_text(srcx, srct)
                fl = at_flags(st, self_names)
                if fl["at_me"]:
                    m["at_me"] = True
                if fl["at_all"]:
                    m["at_all"] = True
                if extra.get("ref") and extra["ref"].get("user") in self_names:
                    m["reply_to_me"] = True
            msgs.append(m)
        if is_group:
            # 群里 @所有人 的公告和群机器人发的消息不收（drop_at_all / drop_bots，缺省都收）：本人自己发的不动；不收的只记名字和条数
            drop_bot = [x for x in msgs if rules["drop_bots"] and x.get("bot") and start <= x["ts"] < end]
            drop_all = [x for x in msgs if rules["drop_at_all"] and x.get("at_all") and x["from"] != "me" and not x.get("bot") and start <= x["ts"] < end]
            if drop_bot:
                for sname, n in sorted({(x["from"], sum(1 for y in drop_bot if y["from"] == x["from"])) for x in drop_bot}):
                    cov["excluded"]["group_bot"] += n
                    cov["excluded_names"]["group_bot"].append([display, sname, n])
            if drop_all:
                cov["excluded"]["group_at_all"] += len(drop_all)
                row = [display, len(drop_all)]
                for x in drop_all:   # 有要求/期限措辞的，多放第三项：命中那条的前 100 字（空白压成一个空格）
                    if x.get("kind") in ("text", "quote", "link") and ASK_CUES.search(x.get("text") or ""):
                        row.append(re.sub(r"\s+", " ", x["text"]).strip()[:100])
                        break
                cov["excluded_names"]["group_at_all"].append(row)
            msgs = [x for x in msgs if not (rules["drop_bots"] and x.get("bot")) and not (rules["drop_at_all"] and x.get("at_all") and x["from"] != "me")]
            keep = pick_group_msgs(msgs, start, end, rules)
            if not keep:
                cov["excluded"]["group_no_involve"] += 1
                if len(cov["excluded_names"]["group_no_involve"]) < 120:
                    cov["excluded_names"]["group_no_involve"].append([display, len([x for x in msgs if start <= x["ts"] < end])])
                continue
            msgs = keep
        else:
            msgs = [x for x in msgs if start <= x["ts"] < end]
        if not msgs:
            continue
        kindname = "group" if is_group else ("filehelper" if filehelper else "private")
        out_chats.append({"username": user, "name": display, "nick": ci.get("nick", ""), "remark": ci.get("remark", ""),
                          "type": kindname, "n": len(msgs), "n_me": sum(1 for x in msgs if x["from"] == "me"),
                          "first_ts": msgs[0]["ts"], "last_ts": msgs[-1]["ts"], "messages": msgs})
        for x in msgs:
            if x["kind"] == "voice" and start <= x["ts"] < end:
                voice_wanted.append((user, x["id"], x["ts"]))

    # ---- 语音：取 VoiceInfo blob，silk -> 16k wav（内存），回传
    voice_stats = {"wanted": len(voice_wanted), "sent": 0, "skipped_have": 0, "missing": 0, "decode_error": 0}
    skip = {(u, int(i), int(t)) for u, i, t in (a.get("voice_skip") or [])}
    pending = [v for v in voice_wanted if v not in skip]
    voice_stats["skipped_have"] = len(voice_wanted) - len(pending)
    if a.get("voice") and pending:
        try:
            import pysilk
        except Exception as e:
            pysilk = None
            cov["errors"].append({"stage": "voice-decoder", "reason": ("语音解码要装 silk-python 包（import 名是 pysilk；PyPI 上叫 pysilk 的是空包）：" + str(e))[:160]})
        by_user = {}
        for u, i, t in pending:
            by_user.setdefault(u, []).append((i, t))
        found = {}
        for rel in media_rels:
            if src.mtime(rel) < start - 3600:
                continue
            try:
                mc = src.open(rel)
            except Exception as e:
                cov["errors"].append({"stage": "open-media", "rel": rel, "reason": str(e)[:200]})
                continue
            for u, lst in by_user.items():
                row = mc.execute("select rowid from Name2Id where user_name = ?", (u,)).fetchone()
                if not row:
                    continue
                for (i, t) in lst:
                    if (u, i, t) in found:
                        continue
                    r = mc.execute("select voice_data, create_time from VoiceInfo where chat_name_id = ? and local_id = ?", (row[0], i)).fetchone()
                    if r and int(r[1]) == int(t):
                        found[(u, i, t)] = bytes(r[0])
            mc.close()
        for key in pending:
            data = found.get(key)
            if data is None:
                voice_stats["missing"] += 1
                continue
            try:
                silk = data[1:] if data[0] == 0x02 else data
                pcm = io.BytesIO()
                pysilk.decode(io.BytesIO(silk), pcm, 16000)
                pcm = pcm.getvalue()
                bio = io.BytesIO()
                with wave.open(bio, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm)
                emit("voice", {"username": key[0], "local_id": key[1], "ts": key[2], "secs": round(len(pcm) / 32000.0, 1),
                               "silk_len": len(silk), "b64": base64.b64encode(bio.getvalue()).decode("ascii")})
                voice_stats["sent"] += 1
            except Exception as e:
                voice_stats["decode_error"] += 1
                cov["errors"].append({"stage": "voice-decode", "user": key[0], "local_id": key[1], "reason": str(e)[:100]})

    for c in out_chats:
        emit("chat", c)

    # ---- 新鲜度、微信进程
    wx_running = weixin_running()
    host = {}
    try:
        import subprocess
        ps = ("$o=[ordered]@{};"
              "$w=Get-Process Weixin -ErrorAction SilentlyContinue|Sort-Object StartTime|Select-Object -First 1;"
              "if($w){$o.weixin_start=[DateTimeOffset]$w.StartTime|%{$_.ToUnixTimeSeconds()}};"
              "$o.boot=[DateTimeOffset](Get-CimInstance Win32_OperatingSystem).LastBootUpTime|%{$_.ToUnixTimeSeconds()};"
              "$ev=@(Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-Power';Id=42,107;StartTime=([DateTime]'1970-01-01').AddSeconds(__SINCE__).ToLocalTime()} -ErrorAction SilentlyContinue|"
              "ForEach-Object{@{id=$_.Id;t=[DateTimeOffset]$_.TimeCreated|%{$_.ToUnixTimeSeconds()}}});"
              "$o.power=$ev;$o|ConvertTo-Json -Compress -Depth 4").replace("__SINCE__", str(start - 7200))
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=60)
        host = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception as e:
        host = {"error": str(e)[:120]}
    latest_db_write = max([i.get("mtime", 0) for i in cov["shards"]] + [0])
    # session 表里最新的消息时间：反映微信客户端实际收到到什么时候
    sess_latest = max([ts for ts, _ in session_rows.values()] + [0])
    session_only_recent = []
    present = set(table_to_user.values()) & set(chats)
    emit("end", {
        "ok": True, "elapsed": round(time.time() - T0, 1), "window": [start, end], "chats": len(out_chats),
        "messages": sum(c["n"] for c in out_chats), "chats_in_window_raw": len(chats),
        "voice": voice_stats, "coverage": cov,
        "freshness": {"newest_msg_ts_in_window_scan": newest_ts, "latest_db_write": latest_db_write, "session_latest_ts": sess_latest,
                      "weixin_running": wx_running, "now": time.time(), "host": host},
        "self": self_user,
        "people": {c["username"]: {"name": c["name"], "nick": c["nick"], "remark": c["remark"]} for c in out_chats},
    })
    return 0


def select_group_context(msgs, start, end, rules=None):
    """群聊：本人发的、@本人的、回复本人的，加上下文——前面最多 before_n 条（before_secs 秒内，缺省 8 条 20 分钟）、
    本人说话后 after_secs 秒内最多 after_n 条（缺省 3 分钟 4 条）、被引用的那条。
    @所有人（别人发的）和群机器人的消息在调用前已经按 drop_at_all / drop_bots 去掉，不当锚点也不当上下文。"""
    r = {**GROUP_DEFAULT, **(rules or {})}
    inwin = [i for i, m in enumerate(msgs) if start <= m["ts"] < end]
    anchors = [i for i in inwin if msgs[i]["from"] == "me" or msgs[i].get("at_me") or msgs[i].get("reply_to_me")]
    if not anchors:
        return []
    by_svr = {m["svr"]: i for i, m in enumerate(msgs) if m.get("svr")}
    keep = set()
    for i in anchors:
        keep.add(i)
        m = msgs[i]
        # 前文
        n = 0
        j = i - 1
        while j >= 0 and n < r["before_n"] and m["ts"] - msgs[j]["ts"] <= r["before_secs"]:
            keep.add(j)
            n += 1
            j -= 1
        # 后文：本人发言后别人的回应
        if m["from"] == "me":
            n = 0
            j = i + 1
            while j < len(msgs) and n < r["after_n"] and msgs[j]["ts"] - m["ts"] <= r["after_secs"] and msgs[j]["ts"] < end:
                keep.add(j)
                n += 1
                j += 1
        # 被引用的那条
        ref = m.get("ref")
        if ref and ref.get("svrid"):
            try:
                k = by_svr.get(int(ref["svrid"]))
            except ValueError:
                k = None
            if k is not None:
                keep.add(k)
    out = []
    for i in sorted(keep):
        x = dict(msgs[i])
        x["role"] = "anchor" if i in anchors else "context"
        out.append(x)
    return [x for x in out if x["ts"] < end]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        emit("error", {"error": str(e)[:500], "trace": traceback.format_exc()[-1500:]})
        sys.exit(1)
