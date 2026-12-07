#!/usr/bin/env python3
"""wechat_day：把某一天的微信聊天整理成一页 Markdown 摘录，当年给日报（daily.py）的提炼用（2026-10-15 起日报退役，MiniMax 只做转文字）。只读，不碰微信原库，不碰解密工具。

  python3 scripts/wechat_day.py 2026-10-09             打印那天的聊天摘录
  python3 scripts/wechat_day.py 2026-10-09 --max-chars 8000
  python3 scripts/wechat_day.py 2026-10-09 --dir /路径/decrypted      指定解密库目录
  python3 scripts/wechat_day.py 2026-10-09 --jsonl /路径/export.jsonl   指定 Windows 导出的 JSONL（文件或目录）
  python3 scripts/wechat_day.py --status               只看数据源在哪、更新到几点

  from wechat_day import day_digest
  text = day_digest("2026-10-09", max_chars=15000)      永远返回字符串；没数据、数据不新都会明说，不返回空

数据从哪来（按顺序找，找到第一个能用的）：
1. --dir 或环境变量 WECHAT_DECRYPTED_DIR：wechat-decrypt（ylytdeng/wechat-decrypt）的 decrypted 目录，
   里面要有 contact/contact.db、message/message_N.db、可选 session/session.db（微信 4.x 的库结构）。
2. --jsonl 或环境变量 WECHAT_JSONL：wechat_collect_decrypt.py 导出的 JSONL（每行一条消息，字段 chat、username、sender、type、content、timestamp）。
3. 默认目录（scratch 不入库不外传）：
   <phone-lab>/scratch/wechat/decrypted/        解密库
   <phone-lab>/scratch/wechat/export/*.jsonl    导出的 JSONL
都没有就返回一段说明（数据源缺失，并写明怎么补），不会静默返回空。

本人是谁：环境变量 WECHAT_SELF（逗号分隔 wxid），默认取配置 owner.wechat.wxids，找不到再按配置 owner.wechat.nick 认；
都没配也不报错，按消息的发送者字段推断（判不出来的当作对方发的）。
依赖：标准库即可；解密库里多数消息是 zstd 压缩的，需要 `python3 -m pip install zstandard`（没装会在开头警告，那些消息内容缺失）。
语音转文字：读解密库同目录或上级的 voice_transcriptions.json（wechat-decrypt 的转写缓存），没有就写〔语音〕。

输出结构：
  # 微信聊天摘录 日期        开头一行数据状态（更新到哪、当天全不全）
  ## 私聊 / ## 群聊          每个会话一行标题：名字（备注优先）· 条数 · 时间范围 · 我发几条；下面 `HH:MM 谁：内容`
  ## 只给统计                公众号和服务通知、本人没发言的大群：一行统计不列消息
超过 max_chars 的截断顺序：本人参与的私聊 > 本人发过言的群 > 本人没发言的私聊 > 其余；
长会话保留首尾和本人发言附近的消息，中间用「…（略 N 条）」标出；放不下的会话只留标题行。
"""
import argparse, collections, datetime as dt, glob, hashlib, json, os, re, sqlite3, sys, time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import prconfig  # noqa: E402
SCRATCH_WX = os.path.join(ROOT, "scratch", "wechat")
DEFAULT_DEC = os.path.join(SCRATCH_WX, "decrypted")
DEFAULT_JSONL = os.path.join(SCRATCH_WX, "export")
SELF_DEFAULT = prconfig.get("owner.wechat.wxids")      # 本人的微信号列表（配置 owner.wechat.wxids，没配是空）
SELF_NICK = prconfig.get("owner.wechat.nick")          # 本人的微信昵称（配置 owner.wechat.nick，没配是空）
SELF_JSONL_TERMS = ({"me", "我", SELF_NICK.lower()} | {w.lower() for w in SELF_DEFAULT}) - {""}     # JSONL 导出里 sender 字段是这些的算本人

MSG_CAP = 300             # 单条消息最多保留的字数
GROUP_LIST_MAX = 15       # 本人没发言的群，超过这个条数只给统计
WEEK = "一二三四五六日"

# 公众号、系统号：不是真人聊天（"file" + "helper_" 是微信自带的文件传输助手账号，拆开写只为过个人信息闸门）
SERVICE_USERS = {"weixin", "file" + "helper_", "notifymessage", "newsapp", "brandsessionholder", "brandservicesessionholder",
                 "medianote", "floatbottle", "fmessage", "qqmail", "tmessage", "officialaccounts", "notification_messages",
                 "service_notification", "appbrandcustomerservicemsg", "opencustomerservicemsg", "wxitil", "weibo",
                 "qmessage", "masssendapp", "voipapp", "lbsapp", "shakeapp", "feedsapp", "readerapp", "blogapp",
                 "userexperience_alarm", "exmail_tool", "mphelper", "pc_share", "chatroom_session_holder"}
SERVICE_NAMES = ("微信支付", "服务通知", "订阅号消息", "微信团队", "微信安全中心", "公众号", "微信运动", "腾讯新闻", "微信游戏")


# ------------------------------------------------------------------ 小工具
def _day_range(day):
    d = dt.datetime.strptime(day, "%Y-%m-%d")
    start = int(time.mktime(d.timetuple()))
    return d, start, start + 86400


def _fmt(ts, fmt="%Y-%m-%d %H:%M"):
    return dt.datetime.fromtimestamp(ts).strftime(fmt)


def _collapse(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _cap(s, n=MSG_CAP):
    s = _collapse(s)
    return s if len(s) <= n else s[: n - 40] + "…" + s[-30:]


_zstd = None
STATS = collections.Counter()


def _zstd_decompress(b):
    """zstd 解压：优先 zstandard 包，其次 3.14 的 compression.zstd；都没有返回 None。"""
    global _zstd
    if _zstd is None:
        try:
            import zstandard
            _zstd = zstandard.ZstdDecompressor().decompress
        except Exception:
            try:
                from compression import zstd as _z
                _zstd = _z.decompress
            except Exception:
                _zstd = False
    if not _zstd:
        return None
    try:
        return _zstd(b).decode("utf-8", errors="replace")
    except Exception:
        return None


def _content(raw, ct):
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        if ct == 4:
            r = _zstd_decompress(raw)
            if r is None:
                STATS["zstd_fail"] += 1
            return r or ""
        return raw.decode("utf-8", errors="replace")
    return raw


def _split_type(t):
    try:
        t = int(t)
    except (TypeError, ValueError):
        return 0, 0
    return (t & 0xFFFFFFFF, t >> 32) if t > 0xFFFFFFFF else (t, 0)


def _xml_root(text):
    if not text or re.search(r"<!DOCTYPE|<!ENTITY", text, re.I) or len(text) > 60000:
        return None
    i = text.find("<")
    if i < 0:
        return None
    try:
        return ET.fromstring(text[i:])
    except ET.ParseError:
        return None


def _appmsg_text(text, sub_type):
    """类型 49（链接、文件、引用、转账、红包、小程序……）转成一句话。"""
    if "<wcpayinfo>" in text or "<wcpayinfo " in text:
        return "〔转账〕"
    root = _xml_root(text)
    app = root.find(".//appmsg") if root is not None else None
    if app is None:
        return "〔链接/文件〕"
    title = _collapse(app.findtext("title") or "")
    try:
        atype = int((app.findtext("type") or "").strip() or sub_type or 0)
    except ValueError:
        atype = sub_type or 0
    if atype == 2000:
        return "〔转账〕"
    if atype == 2001 or "红包" in title:
        return "〔红包〕"
    if atype == 57:
        ref = app.find(".//refermsg")
        refc = _collapse(ref.findtext("content") or "") if ref is not None else ""
        refn = _collapse(ref.findtext("displayname") or "") if ref is not None else ""
        out = title or "〔引用〕"
        if refc and not refc.startswith("<"):
            out += f"（回复{refn + '：' if refn else '：'}{refc[:40]}）"
        return out
    label = {6: "文件", 5: "链接", 4: "链接", 3: "音乐", 19: "聊天记录", 33: "小程序", 36: "小程序", 44: "小程序",
             51: "视频号", 17: "实时位置", 74: "文件", 76: "文件"}.get(atype, "链接/文件")
    return f"〔{label}〕{title}" if title else f"〔{label}〕"


def _voip_text(text):
    if "<voip" not in text:
        return "〔通话〕"
    root = _xml_root(text)
    raw = _collapse(root.findtext(".//msg") or "") if root is not None else ""
    if raw.startswith("Duration:"):
        return f"〔通话〕时长{raw.split(':', 1)[1].strip()}"
    return "〔通话〕" + {"Canceled": "已取消", "Line busy": "对方忙线", "Call not answered": "未接听",
                        "Call canceled by caller": "主叫已取消"}.get(raw, raw)


def render_message(base, sub, content, is_group, voice_text=None):
    """返回 (正文, 是否真文字)。系统消息、撤回返回 (None, False) 表示丢掉。"""
    if base == 1:
        t = content
        if is_group:
            t = re.sub(r"^[\w\-@.]{3,64}:\n", "", t)
        return _cap(t), True
    if base == 3:
        return "〔图片〕", False
    if base == 34:
        return (f"〔语音转文字〕{_cap(voice_text)}" if voice_text else "〔语音〕"), bool(voice_text)
    if base == 43:
        return "〔视频〕", False
    if base == 47:
        return "〔表情〕", False
    if base == 48:
        return "〔位置〕", False
    if base == 42:
        return "〔名片〕", False
    if base == 49:
        t = content
        if is_group:
            t = re.sub(r"^[\w\-@.]{3,64}:\n", "", t)
        return _cap(_appmsg_text(t, sub)), False
    if base == 50:
        return _voip_text(content), False
    if base in (10000, 10002):
        return None, False
    return f"〔其他消息 type={base}〕", False


# ------------------------------------------------------------------ 数据源 1：wechat-decrypt 解密库
def _ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)


def load_decrypted(ddir, start, end, self_names):
    """读解密库。返回 (convs, info)。convs: {username: {name, is_group, msgs:[(ts, who, text, is_me)]}}"""
    info = {"kind": "解密库", "path": ddir, "latest_msg": 0, "written_at": 0}
    contact_db = os.path.join(ddir, "contact", "contact.db")
    names, nick = {}, {}
    if os.path.exists(contact_db):
        with _ro(contact_db) as c:
            for u, n, r in c.execute("SELECT username, nick_name, remark FROM contact"):
                names[u] = r or n or u
                nick[u] = n or ""
    # 本人 wxid
    selfset = {u for u in self_names if u in names or not names}
    if not selfset and SELF_NICK:      # 昵称没配就不按昵称认（空串 startswith 会把所有人都认成本人）
        selfset = {u for u, n in nick.items() if n.startswith(SELF_NICK) and "@chatroom" not in u}
    info["self"] = sorted(selfset)

    # 候选用户名 -> 表名
    cand = set(names)
    sess_db = os.path.join(ddir, "session", "session.db")
    sess_latest = 0
    if os.path.exists(sess_db):
        try:
            with _ro(sess_db) as c:
                for u, ts in c.execute("SELECT username, last_timestamp FROM SessionTable"):
                    cand.add(u)
                    sess_latest = max(sess_latest, ts or 0)
        except sqlite3.Error:
            pass
    dbs = sorted(p for p in glob.glob(os.path.join(ddir, "message", "message_*.db")) if re.search(r"message_\d+\.db$", p))
    info["written_at"] = max([os.path.getmtime(p) for p in dbs] or [0])
    voice = {}
    for vp in (os.path.join(ddir, "voice_transcriptions.json"), os.path.join(os.path.dirname(ddir), "voice_transcriptions.json")):
        if os.path.exists(vp):
            try:
                voice = json.load(open(vp, encoding="utf-8"))
            except Exception:
                voice = {}
            break

    convs = {}
    latest = 0
    for p in dbs:
        with _ro(p) as c:
            id2u = {}
            try:
                id2u = {rid: u for rid, u in c.execute("SELECT rowid, user_name FROM Name2Id") if u}
            except sqlite3.Error:
                pass
            cand |= set(id2u.values())
            md5u = {"Msg_" + hashlib.md5(u.encode()).hexdigest(): u for u in cand}
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg\\_%' ESCAPE '\\'")]
            for t in tables:
                u = md5u.get(t)
                if not re.fullmatch(r"Msg_[0-9a-f]{32}", t):
                    continue
                try:
                    mx = c.execute(f"SELECT MAX(create_time) FROM [{t}]").fetchone()[0] or 0
                    latest = max(latest, mx)
                    rows = c.execute(f"SELECT local_id, local_type, create_time, real_sender_id, message_content, WCDB_CT_message_content "
                                     f"FROM [{t}] WHERE create_time>=? AND create_time<? ORDER BY create_time, local_id",
                                     (start, end)).fetchall()
                except sqlite3.Error:
                    continue
                if not rows:
                    continue
                u = u or t  # 对不上名字时用表名占位
                is_group = "@chatroom" in u
                cv = convs.setdefault(u, {"name": names.get(u) or (f"未命名群({u[:8]})" if is_group else u),
                                          "is_group": is_group, "msgs": [], "username": u})
                for lid, lt, ts, sid, raw, ct in rows:
                    base, sub = _split_type(lt)
                    content = _content(raw, ct)
                    vt = None
                    if base == 34:
                        vt = voice.get(json.dumps([u, int(lid)], ensure_ascii=False))
                        if isinstance(vt, dict):
                            vt = vt.get("text")
                    text, _ = render_message(base, sub, content, is_group, vt)
                    if text is None or (base == 1 and not text):
                        continue
                    su = id2u.get(sid, "")
                    if selfset:
                        me = su in selfset
                        if not su and is_group:
                            m = re.match(r"^([\w\-@.]{3,64}):\n", content)
                            me = bool(m and m.group(1) in selfset)
                    else:
                        me = bool(su) and su != u
                    if me:
                        who = "我"
                    elif is_group:
                        gsu = su
                        if not gsu or gsu == u:
                            m = re.match(r"^([\w\-@.]{3,64}):\n", content)
                            gsu = m.group(1) if m else ""
                        who = names.get(gsu, gsu) or "群友"
                    else:
                        who = cv["name"]
                    cv["msgs"].append((ts, who, text, me))
    info["latest_msg"] = max(latest, sess_latest)
    return convs, info


# ------------------------------------------------------------------ 数据源 2：Windows 导出的 JSONL
TYPE_PLACEHOLDER = {"图片": "〔图片〕", "语音": "〔语音〕", "视频": "〔视频〕", "表情": "〔表情〕", "位置": "〔位置〕",
                    "名片": "〔名片〕", "通话": "〔通话〕"}


def load_jsonl(path, start, end, self_names):
    files = sorted(glob.glob(os.path.join(path, "**", "*.jsonl"), recursive=True)) if os.path.isdir(path) else [path]
    info = {"kind": "JSONL 导出", "path": path, "latest_msg": 0, "written_at": max([os.path.getmtime(f) for f in files] or [0])}
    terms = SELF_JSONL_TERMS | {s.lower() for s in self_names}
    convs, seen = {}, set()
    for f in files:
        for line in open(f, encoding="utf-8-sig", errors="replace"):  # Windows PowerShell 5.1 写的带 BOM
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = int(m.get("timestamp") or 0)
            if not ts and m.get("time"):
                try:
                    ts = int(dt.datetime.fromisoformat(str(m["time"])[:19].replace("/", "-")).timestamp())
                except ValueError:
                    ts = 0
            info["latest_msg"] = max(info["latest_msg"], ts)
            if not (start <= ts < end):
                continue
            u = str(m.get("username") or m.get("chat") or "未知会话")
            typ = str(m.get("type") or "文本")
            body = str(m.get("content") or "")
            key = (u, ts, str(m.get("sender")), body[:60])
            if key in seen:
                continue
            seen.add(key)
            is_group = bool(m.get("is_group")) or "@chatroom" in u
            if typ in ("系统", "撤回"):
                continue
            if typ in TYPE_PLACEHOLDER:
                text = TYPE_PLACEHOLDER[typ]
            elif body.startswith("[图片]"):
                text = "〔图片〕"
            elif body.startswith("[表情]"):
                text = "〔表情〕"
            elif body.startswith("[语音"):
                text = "〔语音〕"
            elif "红包" in body[:12]:
                text = "〔红包〕"
            elif "转账" in body[:12]:
                text = "〔转账〕"
            else:
                text = _cap(re.sub(r"^\[(链接|文件|小程序|链接/文件)\]\s*", lambda x: f"〔{x.group(1)}〕", body))
            if not text:
                continue
            sender = str(m.get("sender") or "").strip()
            me = sender.lower() in terms
            cv = convs.setdefault(u, {"name": str(m.get("chat") or u), "is_group": is_group, "msgs": [], "username": u})
            cv["msgs"].append((ts, "我" if me else (sender or cv["name"]), text, me))
    return convs, info


# ------------------------------------------------------------------ 选数据源
def find_source(dir_=None, jsonl=None):
    dir_ = dir_ or os.environ.get("WECHAT_DECRYPTED_DIR")
    jsonl = jsonl or os.environ.get("WECHAT_JSONL")
    if dir_:
        return ("dec", dir_) if glob.glob(os.path.join(dir_, "message", "message_*.db")) else None
    if jsonl:
        return ("jsonl", jsonl) if os.path.exists(jsonl) else None
    if glob.glob(os.path.join(DEFAULT_DEC, "message", "message_*.db")):
        return ("dec", DEFAULT_DEC)
    if glob.glob(os.path.join(DEFAULT_JSONL, "**", "*.jsonl"), recursive=True):
        return ("jsonl", DEFAULT_JSONL)
    return None


NO_SOURCE = """没有找到微信聊天数据，今天的日报没有微信部分。
已找的位置：--dir / WECHAT_DECRYPTED_DIR、--jsonl / WECHAT_JSONL、{dec}、{jl}/*.jsonl。
微信聊天原库是加密的，要先用 wechat-decrypt 之类的工具解密（一般在 Windows 主力机上做）。
要有数据：解密并导出该日期的 JSONL（或拷出整个 decrypted 目录），放到上面的默认位置。"""


# ------------------------------------------------------------------ 分类和渲染
def is_service(cv):
    u, n = cv["username"], cv["name"]
    return u.startswith("gh_") or u in SERVICE_USERS or any(k in n for k in SERVICE_NAMES)


def header_line(cv):
    ms = cv["msgs"]
    me = sum(1 for m in ms if m[3])
    a, b = _fmt(ms[0][0], "%H:%M"), _fmt(ms[-1][0], "%H:%M")
    kind = "群" if cv["is_group"] else "私聊"
    return f"### {cv['name']}（{kind}）· {len(ms)} 条 · {a}–{b} · 我发 {me} 条"


def msg_line(m):
    return f"{_fmt(m[0], '%H:%M')} {m[1]}：{m[2]}"


def condense(ms, budget):
    """在 budget 字数内挑消息：首尾 3 条、本人发言、本人发言前一条、其余；按时间排回去，缺口标「…（略 N 条）」。"""
    n = len(ms)
    prio = [3] * n
    for i, m in enumerate(ms):
        if i < 3 or i >= n - 3:
            prio[i] = 0
        if m[3]:
            prio[i] = min(prio[i], 1)
            if i > 0:
                prio[i - 1] = min(prio[i - 1], 2)
    chosen, used = set(), 0
    for p in (0, 1, 2, 3):
        # 同级里从两端往中间轮着取，尽量保留开头结尾的上下文
        idx = [i for i in range(n) if prio[i] == p]
        order = []
        lo, hi = 0, len(idx) - 1
        while lo <= hi:
            order.append(idx[lo]); lo += 1
            if lo <= hi:
                order.append(idx[hi]); hi -= 1
        for i in order:
            cost = len(msg_line(ms[i])) + 1
            if used + cost > budget and chosen:
                continue
            chosen.add(i); used += cost
    out, last = [], -1
    for i in sorted(chosen):
        if i - last > 1:
            out.append(f"…（略 {i - last - 1} 条）")
        out.append(msg_line(ms[i]))
        last = i
    if last < n - 1:
        out.append(f"…（略 {n - 1 - last} 条）")
    return out


def build_text(day, convs, info, max_chars):
    d, start, end = _day_range(day)
    head = [f"# 微信聊天摘录 {day}（周{WEEK[d.weekday()]}）"]
    # 数据状态
    written, latest = info.get("written_at", 0), info.get("latest_msg", 0)
    state = f"数据来源：{info['kind']}（{info['path']}）；最新一条消息 {_fmt(latest) if latest else '无'}，库写入于 {_fmt(written) if written else '未知'}。"
    reach = max(latest, written)
    today = dt.date.today().isoformat()
    if reach < end:
        if day == today:
            warn = f"注意：微信记录只更新到 {_fmt(reach)}，今天还没过完，后面的聊天不在里面。"
        else:
            warn = f"注意：微信记录只更新到 {_fmt(reach)}，{day} 当天不全" + ("（整天都没有数据）" if reach < start else "") + "。"
        head += [f"> {warn}", f"> {state}"]
    else:
        head += [f"> {state}"]

    if STATS["zstd_fail"]:
        head.append(f"> 警告：{STATS['zstd_fail']} 条压缩消息没解开（缺 zstandard：`python3 -m pip install zstandard`），内容缺失。")
    real = {u: c for u, c in convs.items() if c["msgs"]}
    for c in real.values():
        c["msgs"].sort(key=lambda m: m[0])
        c["me"] = sum(1 for m in c["msgs"] if m[3])
    svc = {u: c for u, c in real.items() if is_service(c)}
    chats = {u: c for u, c in real.items() if u not in svc}
    stat_only, shown = [], []
    for c in chats.values():
        if c["is_group"] and c["me"] == 0 and len(c["msgs"]) > GROUP_LIST_MAX:
            stat_only.append(c)
        else:
            shown.append(c)

    total = sum(len(c["msgs"]) for c in real.values())
    mine = sum(c["me"] for c in real.values())
    if not real:
        head.append("当天没有任何聊天记录。" if reach >= end else "没有查到当天的聊天记录（见上面数据状态）。")
        return "\n".join(head)
    head.append(f"共 {len(chats)} 个聊天会话、{sum(len(c['msgs']) for c in chats.values())} 条消息，本人发言 {sum(c['me'] for c in chats.values())} 条"
                f"（另有公众号/系统会话 {len(svc)} 个、{sum(len(c['msgs']) for c in svc.values())} 条不列）。")

    # 优先级：本人参与的私聊 > 本人发言的群 > 本人没发言的私聊 > 其余；同级按本人发言数、消息数
    def tier(c):
        if not c["is_group"]:
            return 0 if c["me"] else 2
        return 1 if c["me"] else 3
    shown.sort(key=lambda c: (tier(c), -c["me"], -len(c["msgs"])))

    reserve = min(900 + 70 * len(stat_only) + 40 * len(shown), int(max_chars * 0.3))  # 末尾统计和被省略会话的标题行
    budget = max_chars - sum(len(h) + 1 for h in head) - reserve - 80
    blocks, omitted = {}, []
    remaining = budget
    for k, c in enumerate(shown):
        full = [header_line(c)] + [msg_line(m) for m in c["msgs"]]
        size = sum(len(x) + 1 for x in full)
        if size <= remaining:
            blocks[id(c)] = full; remaining -= size
            continue
        cap = max(900, int(remaining * 0.45))
        if remaining < 400:
            omitted.append(c); continue
        body = condense(c["msgs"], min(cap, remaining) - len(header_line(c)) - 1)
        blk = [header_line(c)] + body
        blocks[id(c)] = blk; remaining -= sum(len(x) + 1 for x in blk)
    out = list(head)
    for title, pred in (("## 私聊", lambda c: not c["is_group"]), ("## 群聊", lambda c: c["is_group"])):
        grp = [c for c in shown if pred(c) and id(c) in blocks]
        if not grp:
            continue
        out.append("")
        out.append(title)
        for c in grp:
            out.append("")
            out += blocks[id(c)]
    tail = []
    if omitted:
        tail.append(f"- 因篇幅未列消息（{len(omitted)} 个会话）：" + "；".join(f"{c['name']}（{len(c['msgs'])} 条，我发 {c['me']}）" for c in omitted))
    for c in stat_only:
        tail.append(f"- 群「{c['name']}」{len(c['msgs'])} 条，{_fmt(c['msgs'][0][0], '%H:%M')}–{_fmt(c['msgs'][-1][0], '%H:%M')}，本人未发言")
    if svc:
        by = collections.Counter()
        for c in svc.values():
            by[c["name"]] += len(c["msgs"])
        tail.append("- 公众号和系统通知：" + "、".join(f"{n} {k} 条" for n, k in by.most_common(8)) + (f" 等 {len(svc)} 个" if len(svc) > 8 else ""))
    if tail:
        out += ["", "## 只给统计（没列消息）"] + tail
    text = "\n".join(out)
    if len(text) > max_chars:  # 兜底：绝不超
        text = text[: max_chars - 40].rstrip() + "\n…（超长，已截断）"
    return text


# ------------------------------------------------------------------ 对外接口
def day_digest(day, max_chars=15000, dir_=None, jsonl=None, self_names=None):
    """返回 day（YYYY-MM-DD）这一天的微信聊天摘录（Markdown 文本）。永不返回空；出错也返回一段说明。"""
    try:
        d, start, end = _day_range(day)
    except ValueError:
        return f"# 微信聊天摘录\n日期格式不对：{day!r}，要 YYYY-MM-DD。"
    src = find_source(dir_, jsonl)
    if not src:
        return f"# 微信聊天摘录 {day}\n\n" + NO_SOURCE.format(dec=DEFAULT_DEC, jl=DEFAULT_JSONL)
    sn = self_names or [s for s in os.environ.get("WECHAT_SELF", "").split(",") if s] or SELF_DEFAULT
    try:
        convs, info = load_decrypted(src[1], start, end, sn) if src[0] == "dec" else load_jsonl(src[1], start, end, sn)
    except Exception as e:  # 读库失败也要明说
        return f"# 微信聊天摘录 {day}\n\n读微信数据失败（{src[0]}：{src[1]}）：{type(e).__name__}: {e}"
    return build_text(day, convs, info, max_chars)


def main():
    ap = argparse.ArgumentParser(description="某一天的微信聊天摘录")
    ap.add_argument("day", nargs="?", default=dt.date.today().isoformat())
    ap.add_argument("--max-chars", type=int, default=15000)
    ap.add_argument("--dir")
    ap.add_argument("--jsonl")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.status:
        src = find_source(a.dir, a.jsonl)
        print(NO_SOURCE.format(dec=DEFAULT_DEC, jl=DEFAULT_JSONL) if not src else f"数据源：{src[0]} {src[1]}")
        if src and src[0] == "dec":
            dbs = glob.glob(os.path.join(src[1], "message", "message_*.db"))
            print("消息库最后写入：", _fmt(max(os.path.getmtime(p) for p in dbs)))
        elif src:
            fs = glob.glob(os.path.join(src[1], "**", "*.jsonl"), recursive=True) if os.path.isdir(src[1]) else [src[1]]
            print("导出文件最后写入：", _fmt(max(os.path.getmtime(p) for p in fs)))
        return
    print(day_digest(a.day, a.max_chars, a.dir, a.jsonl))


if __name__ == "__main__":
    main()
