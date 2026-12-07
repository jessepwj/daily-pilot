# -*- coding: utf-8 -*-
"""微信线 · 线内摘要：逐人（逐群）一步 claude -p，再做一次微信内串联。规范见《个人记录整理·多线改造规划》§5。"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import llm  # noqa: E402
import wxl_config as wc  # noqa: E402
import wxl_core as core  # noqa: E402
import wxl_filter  # noqa: E402
import prconfig  # noqa: E402  （wxl_config 已把 <仓库>/scripts 放进 sys.path 末尾，和 llm.py 同一个写法）

PV = "v11"   # 提示词版本：改了提示词就改它，旧的逐人结果自动作废
LEDGER_SUFFIXES = ["人物与资料整理", "人物候选记录", "微信事件账本"]


def people_dir():
    """知识库里的人物页目录 <paths.vault>/wiki/people；没配知识库（paths.vault 为空）就是 None，逐人摘要不带知识库资料。"""
    v = wc.vault_dir()
    return v / "wiki" / "people" if v else None


def people_cards():
    """「个人记录整理」维护的人物卡 <时间线>/people.json 里的人（读不到就是空）。"""
    try:
        cards = core.read_json(wc.tl_root() / "people.json")
    except wc.NotConfigured:
        return []
    return (cards or {}).get("people", []) if isinstance(cards, dict) else (cards or [])

SYSTEM = """你在给「个人记录」骨架整理微信聊天的线内摘要。读者是后面做汇总的智能体，不是本人：不润色、不省略细节，宁多勿漏；但绝不编造，材料里没有的不写。
「本人」就是{owner_name}（聊天里标作 本人）。你的输出里一律写「本人」，不要写「我」、「他/她」指本人（原话短引里的字照抄，不改）。
规则：
1. 只依据给出的聊天文字；每条结论带出处消息编号（聊天行开头的 #数字）。语音消息是机器转写的，可能有错字。
2. 候选决定：只收本人拍板的事（明确说了定了、就这样、好我来、同意、不要了……），附原话短引。每条的 text 必须写得出「本人定了什么具体内容」（做什么、选哪个、花多少、什么时候）。本人只回一句「要得」「可以」「好」「对对对」这类确认、自己没补上内容时，不能拿「同意了」当决定：先看被确认的是对方提的哪件事，把那件事的具体内容写成 text（比如「同意去老陈那儿参加晚上的聚会」），quote 摘原话：对方提议的那句和本人确认的那句用「 / 」隔开，只摘聊天里真有的字，不要加「对方的提议」「本人的确认」这类标签；材料里看不出被确认的是什么，就不算决定，把这句并进相关事件的 detail。只讨论、倾向、没结论的不算（可写进 uncertain）。接受或拒绝一项邀请、安排、提议（去不去、参不参加、要不要）算决定，text 要写清是哪个邀请和结果（同意去某处的聚会、婉拒某地的活动邀请）。只是说自己当下的情况或态度（「我今晚要出去」「我觉得……」）不算决定。同一件事只写一条决定：同一话题里连着的几句确认、对同一个安排的补充，合并成一条，不要拆成几条。
3. 候选待办和提醒：谁做、做什么、什么时候（没说就留空）、附原话短引。对方向本人提的要求、本人答应的、本人要求对方的、约好的时间地点都算；本人对电脑 AI 下的指令不算；每天固定的闹钟不算。
4. 机器人、自动发送的消息、广告推广、群里别人之间的闲聊，不算本人做的事，也不算候选决定和待办（可以在 what 里一句带过）。外放的声音不算对话。
5. people：本段出现的人，谁、凭什么这么判断、把握（确定/大概/猜的）。拿不准也要写出猜测。
6. uncertain：转写或识别可能错的人名、数字，写「原文为…」，不硬改；只讨论没结论的事也放这里。
7. leads：可能和别的线（录音、定位、电脑、眼镜）有关的线索，比如约了明天下午当面谈、提到给谁转账、说在某地、要到场、要寄东西、要买东西。
8. 验证码、身份证号、银行卡号（卡号只写尾号）、密钥、密码、完整网址参数一律不写进结果；手机号、邮箱可以照原样写。
9. 群聊里非本人的成员的话以大意为主，只在候选决定和待办里引短句。
10. 「前几天的来往」只是背景：要整理的是「今天的聊天」。今天对背景里没完的事有推进，要写清是接着哪件事。
11. ad：只在本人从没回应过的私聊里判。整段是商家或陌生人的广告、推销、自动推送、优惠红包、拉群引流、机器人群发，而且没有要本人做的具体事、没有期限 → "是"；拿不准 → "疑似"；真人针对本人的具体咨询、往来、回复 → "否"。本人认识的人或本人所在组织（会长、老师、校友会、群主、活动方、客户、房东、课程助教）发来的通知，只要要本人做事（交材料、报名、确认、回复、到场）或带截止时间，哪怕是群发的口吻也判 "否"，按规则 3 写进 todos（对方要求本人做的事，when 写截止时间）和 events，noise 写 false；拿不准是不是这一类就判 "疑似"，不要判 "是"，要本人做的事同样写进 todos。本人回应过的一律 "否"。对象信息里若有「历史往来」一行，那是微信库里本人和这个人的全部历史：本人发过 6 条以上的人是有来往的人，不是广告号，ad 一律写 "否"；本人一条没回过、对方发了很多的，多半是单向推送。纯广告不要写进 decisions、todos、events。判 "是" 或 "疑似" 时，what 的第一句话就写清：对方是谁、要什么（或推销什么）、有没有期限（几点截止），让只看这一句的人能决定要不要回头看原文。
12. 一段对话 = 同一话题连着的消息，中间隔很久（超过一小时）或换话题就分开写成多个 events。
只输出一个 JSON 对象，不要任何多余文字、不要 markdown 代码块。"""

SCHEMA = """输出 JSON 结构（字段都要有，没有就给空列表或空字符串）：
{
 "ad": "否",                   // 是 | 疑似 | 否（见规则 11）
 "noise": false,              // 整段只有寒暄、广告、机器推送、无信息量时为 true；有要本人做的事或期限的通知不算
 "span": ["HH:MM", "HH:MM"],  // 今天这个聊天从几点到几点
 "what": "发生了什么，3 到 8 句，具体到事（谁、多少钱、什么东西、什么时候）",
 "events": [ {"s":"HH:MM:SS","e":"HH:MM:SS","title":"一句话（不超过 30 字，不要写『和某某聊天』这种空话，写聊了什么）","imp":1,"detail":"补充（可空）","ids":[消息编号...]} ],   // imp: 0 噪音 1 普通 2 要紧 3 当天核心（有决定、钱、重要安排才给 2 以上）
 "decisions": [ {"text":"本人定了什么","quote":"原话短引","at":"HH:MM:SS","ids":[...]} ],
 "todos": [ {"who":"本人|对方名字","what":"做什么","when":"什么时候，没说留空","kind":"待办|提醒|承诺|等对方","quote":"原话短引","at":"HH:MM:SS","ids":[...]} ],
 "people": [ {"name":"","basis":"凭什么这么判断","conf":"确定|大概|猜的"} ],
 "uncertain": ["..."],
 "leads": ["..."]
}"""


# ----------------------------------------------------------------- 知识库上下文
def _norm(s):
    return re.sub(r"\s+", "", s or "")


_PHONE_MASK = re.compile(r"(?<!\d)(1[3-9]\d)(?:\d{4}|\*{4}|[xX]{4})(\d{4})(?!\d)")


def _mask(s):
    """手机号遮成 前3位****后4位（完整号码、****、xxxx 三种写法都归到同一个），页名比较两边都先过这一步：
    知识库做了全库遮手机号后，带号码的页名会改成遮罩写法，备注/昵称里的完整号码拼出来的页名要照样找得到。"""
    return _PHONE_MASK.sub(r"\1****\2", s or "")


_REG = {}   # 缓存：读到的人物名册模块；读不出来记 False，本次运行不再试


def _registry():
    """人物名册（知识库 <paths.vault>/data/people/registry.jsonl，「个人记录整理」维护，读法用 scripts/skel/registry.py）。
    没配知识库、读不出来、名册是空的、SKEL_REGISTRY=off 都返回 None，调用方走原来读 people.json 和按名字拼页名的路，和没有名册时一样。"""
    try:
        mod = _REG.get("mod")
        if mod is None:
            import importlib.util
            f = wc.SCRIPTS / "skel" / "registry.py"
            spec = importlib.util.spec_from_file_location("skel_registry", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _REG["mod"] = mod
        if mod is False:
            return None
        v = wc.vault_dir()
        if not v:
            return None
        reg = mod.load(str(v))
        return (mod, reg) if reg else None
    except Exception:
        _REG["mod"] = False
        return None


def registry_person(chat: dict):
    """这个会话在名册里对到的人（名册那一行）或 None。只管私聊（群聊、文件传输助手不走名册）；
    先按微信 id 找，找不到再按备注/名称/昵称找，只认「恰好对到同一个人」，对到两个人（ambiguous）或不同的人都当没命中。"""
    if chat.get("type") != "private":
        return None
    got = _registry()
    if not got:
        return None
    mod, reg = got
    p = reg.find_wechat(chat.get("username"))
    if p and p.get("kind") != "self":
        return p
    hits = {}
    for k in (chat.get("remark"), chat.get("name"), chat.get("nick")):
        if not k:
            continue
        r = reg.find(k)
        if r["status"] == "ok" and r["person"].get("kind") != "self":
            hits[r["ids"][0]] = r["person"]
    return next(iter(hits.values())) if len(hits) == 1 else None


def registry_card(p: dict) -> str:
    """名册里这个人的卡，给模型看（字段和老的 people.json 卡对齐：name、role、aliases、asr_variants、wechat、confirmed）。"""
    wx = []
    for w in p.get("wechat") or []:
        if isinstance(w, dict):
            for x in list(w.get("remarks") or []) + ([w["nick"]] if w.get("nick") else []):
                if x and x not in wx:
                    wx.append(x)
    use = {"name": p.get("name"), "role": p.get("relation"), "aliases": p.get("aliases"), "asr_variants": p.get("asr_variants"),
           "wechat": wx, "confirmed": p.get("status") == "确认"}
    return json.dumps({k: v for k, v in use.items() if v}, ensure_ascii=False)[:1200]


def legacy_card(chat: dict):
    """读「个人记录整理」会话维护的人物卡 时间线/people.json：按微信名/别名精确匹配，命中返回（挑出来的字段 dict，卡里列的知识库页名），没命中返回（None, []）。"""
    lst = people_cards()
    keys = {chat.get("username"), chat.get("remark"), chat.get("nick"), chat.get("name")} - {None, ""}
    for c in lst:
        if not isinstance(c, dict) or c.get("role") == "本人":
            continue
        ids = set(c.get("wechat") or []) | {c.get("name")} | set(c.get("aliases") or [])
        if keys & ids:
            use = {k: c[k] for k in ("name", "role", "aliases", "asr_variants", "wechat", "scenes", "notes", "confirmed") if c.get(k)}
            wikis = [os.path.basename(w)[:-3] for w in c.get("wiki", [])]
            return use, wikis
    return None, []


def people_card(chat: dict) -> tuple[str, list]:
    """先查人物名册（registry_person）：命中就用名册那一行，返回（给模型看的文本，主页和并进来的页名）；
    旧人物卡（时间线/people.json）里同一个人的 scenes、notes 名册还没吸收的，附在后面当补充（名册为准）。
    名册没命中：按原来的路读人物卡，返回（给模型看的文本，卡里列的知识库页名）。"""
    rp = registry_person(chat)
    if rp:
        stems = [os.path.basename(str(rp["wiki_main"]))[:-3]] if str(rp.get("wiki_main") or "").endswith(".md") else []
        text = registry_card(rp)
        old, _ = legacy_card(chat)
        extra = {k: old[k] for k in ("scenes", "notes") if old and old.get(k)}
        if extra:
            text += "\n旧人物卡补充（可能比名册旧，冲突时以名册为准）：" + json.dumps(extra, ensure_ascii=False)[:700]
        return text, stems + list(rp.get("merged_stems") or [])
    use, wikis = legacy_card(chat)
    return (json.dumps(use, ensure_ascii=False)[:1200], wikis) if use is not None else ("", [])


def card_names(chat: dict) -> list:
    """名册（先）或人物卡（时间线/people.json）命中这个会话时，里面的姓名、微信名、别名也拿去找知识库页，不用再另维护别名表。"""
    rp = registry_person(chat)
    if rp:
        names = [rp.get("name")] + list(rp.get("aliases") or [])
        for w in rp.get("wechat") or []:
            if isinstance(w, dict):
                names += list(w.get("remarks") or [])
        return [x for x in dict.fromkeys(names) if x]
    lst = people_cards()
    keys = {chat.get("username"), chat.get("remark"), chat.get("nick"), chat.get("name")} - {None, ""}
    for c in lst:
        if not isinstance(c, dict) or c.get("role") == "本人":
            continue
        ids = set(c.get("wechat") or []) | {c.get("name")} | set(c.get("aliases") or [])
        if keys & ids:
            return [x for x in ([c.get("name")] + list(c.get("wechat") or []) + list(c.get("aliases") or [])) if x]
    return []


def kb_context(chat: dict) -> dict:
    """按备注/昵称/别名找知识库 wiki/people 里的人物页和微信事件账本，取摘录。"""
    names = []
    for n in [chat.get("remark"), chat.get("nick"), chat.get("name")]:
        if n and n not in names:
            names.append(n)
    for n in list(names):
        base = re.split(r"[-（(@]", n)[0].strip()
        if len(base) >= 2 and base not in names:
            names.append(base)
    for n in card_names(chat):
        if n not in names:
            names.append(n)
    for w in people_card(chat)[1]:
        for suf in LEDGER_SUFFIXES:
            if w.endswith(suf) and w[:-len(suf)] not in names:
                names.append(w[:-len(suf)])
    pdir = people_dir()
    by_mask = {}     # 遮手机号后的页名 → 真实文件名
    for f in (os.listdir(pdir) if pdir and pdir.exists() else []):
        by_mask.setdefault(_mask(unicodedata.normalize("NFC", f)), f)

    def page(fn):
        return by_mask.get(_mask(unicodedata.normalize("NFC", fn)))

    profile = ledger = None
    used = []
    rp = registry_person(chat)
    if rp:     # 名册命中：主页和账本直接按名册记的页取（merged_stems 里是并进来的旧页名，旧账本也在里面），取不到的再按下面的名字去拼
        mod = _REG["mod"]
        main = mod.nfc(os.path.basename(str(rp.get("wiki_main") or "")))
        profile = page(main) if main else None
        for stem in ([mod.page_base(main[:-3])] if main.endswith(".md") else []) + [mod.page_base(mod.nfc(x)) for x in rp.get("merged_stems") or []]:
            if page(stem + "微信事件账本.md"):
                ledger = page(stem + "微信事件账本.md")
                break
        used = [rp["name"]] if (profile or ledger) else []
    for n in names:
        for suf in LEDGER_SUFFIXES:
            fn = page(n + suf + ".md")
            if fn:
                if suf == "微信事件账本" and ledger is None:
                    ledger = fn
                elif suf != "微信事件账本" and profile is None:
                    profile = fn
                if n not in used:
                    used.append(n)
    out = {"matched": used, "profile_file": profile, "ledger_file": ledger, "profile": "", "ledger_tail": ""}
    if profile:
        t = (pdir / profile).read_text(encoding="utf-8", errors="replace")
        t = re.sub(r"^---.*?---\s*", "", t, count=1, flags=re.S)
        out["profile"] = t[:2600]
    if ledger:
        rows = [l for l in (pdir / ledger).read_text(encoding="utf-8", errors="replace").splitlines() if l.startswith("|")]
        out["ledger_tail"] = "\n".join(rows[-10:])[:2600]
    return out


def fmt_msg(m: dict, with_date=False) -> str:
    t = dt.datetime.fromtimestamp(m["ts"], core.CST)
    ts = t.strftime("%m-%d %H:%M:%S" if with_date else "%H:%M:%S")
    who = "本人" if m["from"] == "me" else (m["from"] or "系统")
    tags = ""
    if m.get("role") == "context":
        tags += "〔上下文〕"
    if m.get("at_me"):
        tags += "〔@本人〕"
    if m.get("reply_to_me"):
        tags += "〔回复本人〕"
    if m.get("at_all"):
        tags += "〔@所有人〕"
    text = m["text"]
    if m.get("ref") and m["kind"] == "quote":
        r = m["ref"]
        text += f"\n    ↳ 引用 {r.get('name') or r.get('user') or ''}：{r.get('text', '')}"
    if m.get("records"):
        pass   # 转发的聊天记录已经在 text 里
    return f"#{m['id']} [{ts}] {who}：{tags}{text}"


def recent_context(chat: dict, day: str, days=3, cap=60) -> str:
    out = []
    d = dt.datetime.strptime(day, "%Y-%m-%d")
    for k in range(days, 0, -1):
        pd = (d - dt.timedelta(days=k)).strftime("%Y-%m-%d")
        tag = hashlib.sha1(chat["username"].encode()).hexdigest()[:8]
        hits = sorted((core.raw_dir(pd) / "chats").glob(f"*__{tag}.json"))   # 群改名后文件名会变，按用户名哈希找
        c = core.read_json(hits[0]) if hits else None
        if not c:
            continue
        for m in c["messages"]:
            if m.get("role") == "context" and m["from"] != "me" and chat["type"] == "group":
                continue
            out.append(fmt_msg(m, with_date=True))
    out = out[-cap:]
    return "\n".join(l.replace("#", "", 1) for l in out)   # 背景里不带编号，免得被引用


# ----------------------------------------------------------------- 逐人
def pick_model(chat: dict) -> str:
    """逐人摘要是定义清楚的活，统一用 haiku（2026-10-17 本人定）；跨会话串联推理在 link_step 里用 sonnet。
    haiku 连着两次出不来合法 JSON 时，summarize_chat 会用 sonnet 再试一次，不是在这里分档。
    10-14/15/16 三天 haiku 对 sonnet 对照：决定 25 对 13、待办 46 对 43、事件 85 对 73（haiku 拆得更细、更不漏），费用约 1/8。"""
    return "haiku"


def build_prompt(chat: dict, day: str, kb: dict) -> str:
    kind = {"private": "私聊", "group": "群聊（只收了本人发言、@本人、回复本人的地方和上下文）", "filehelper": "文件传输助手（本人给自己记的东西，算本人的想法）"}[chat["type"]]
    head = f"## 对象\n名称：{chat['name']}（备注：{chat.get('remark') or '无'}；昵称：{chat.get('nick') or '无'}；会话ID：{chat['username']}）\n类型：{kind}\n日期：{day}\n"
    if chat["type"] == "filehelper":
        head += "说明：这是文件传输助手，本人给自己记的东西算「本人的想法」，要写细。如果有内容像自动化测试或演练时打的测试文字（test、测试、随机字符串、重复短语、明显的脚本痕迹），在 uncertain 里标出「疑似测试文字」及编号，不要当成本人的想法或待办。\n"
    if wc.self_nick():
        head += f"本人的微信昵称：{wc.self_nick()}\n"
    pc, _ = people_card(chat)
    if pc:
        head += f"\n## 人物卡（个人记录整理维护，本人确认过的写在这里）\n{pc}\n"
    if kb["profile"]:
        head += f"\n## 知识库里这个人的资料（{kb['profile_file']}，摘录）\n{kb['profile']}\n"
    if kb["ledger_tail"]:
        head += f"\n## 知识库里这个人的微信事件账本最近几行（{kb['ledger_file']}）\n{kb['ledger_tail']}\n"
    if not kb["profile"] and not kb["ledger_tail"]:
        head += "\n（知识库里没有找到这个人的页面。）\n"
    rc = recent_context(chat, day)
    if rc:
        head += f"\n## 前几天的来往（背景，不是今天要整理的）\n{rc}\n"
    h = chat.get("history")
    if h and chat["type"] == "private" and chat["n_me"] == 0:
        ymd = lambda t: dt.datetime.fromtimestamp(t, core.CST).strftime("%Y-%m-%d") if t else "?"   # noqa: E731
        head += (f"\n历史往来（微信库全部历史，本人今天没回应）：共 {h['total']} 条消息、{h['days']} 天有来往；本人发过 {h['me']} 条，对方发了 {h['total'] - h['me']} 条；"
                 f"最早 {ymd(h.get('first'))}，最近 {ymd(h.get('last'))}。"
                 + ("本人发过 6 条以上：这是有来往的人，不是广告号，ad 写「否」。" if core.rel_strong(h) else "本人回得很少，按规则 11 判。") + "\n")
    hits = wxl_filter.ad_hits(chat) if chat["type"] == "private" and chat["n_me"] == 0 else 0
    if hits:
        head += f"\n（规则提示：本人今天没回应过这个会话，对方的话命中 {hits} 个广告常见词，请按规则 11 判 ad。）\n"
    body = "\n".join(fmt_msg(m) for m in chat["messages"])
    return f"{head}\n## 今天的聊天（{len(chat['messages'])} 条，时间为北京时间）\n{body}\n\n{SCHEMA}"


def parse_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no json object")
    return json.loads(text[i:j + 1])


def hms_to_sec(s: str, default=None):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", (s or "").strip())
    if not m:
        return default
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3) or 0)


_QSPLIT = re.compile(r"\s+/\s+|／|[；;“”\"『』「」]|……|\.{3,}|…|\n")   # 模型把相邻几条消息拼成一句原话时用的分隔
QUOTE_WINDOW = 1800   # 拼起来的每一段要落在同一会话、彼此相距不超过这么多秒的消息里


def _quote_found(raw: str, msgs: list, whole: str) -> bool:
    q = _norm(raw)
    if not q:
        return False
    if q in whole or q.strip("…。，,. ") in whole:     # 整句在一条消息里，或连着几条消息原样相接
        return True
    parts = [p for p in (_norm(x) for x in _QSPLIT.split(raw)) if re.search(r"\w", p)]   # 只剩标点的段（比如 ”，“ 中间的逗号）不算
    if len(parts) < 2:
        return False
    cands = []
    for p in parts:
        if p not in whole:
            return False                             # 有一段在整个会话里都找不到：真对不上
        cands.append([ts for ts, t in msgs if p in t])   # 空表示这段跨在两条消息的交界上，不卡时间
    anchors = cands[0] or [None]
    for a in anchors:
        span = [a] if a is not None else []
        for c in cands[1:]:
            if not c:
                continue
            span.append(min(c, key=lambda x: abs(x - a)) if a is not None else c[0])
        if not span or max(span) - min(span) <= QUOTE_WINDOW:
            return True
    return False


def verify_quotes(res: dict, chat: dict):
    """原话核对：整句能在会话里找到，或拼接的每一段都能在同一会话、相邻时间（QUOTE_WINDOW 秒内）的消息里找到，才算对上。
    （以前只比整句，模型把几条消息用「 / 」或「；」拼成一句时会误报。）"""
    msgs = [(m["ts"], _norm(m["text"] + (m.get("ref", {}).get("text", "") if m.get("ref") else ""))) for m in chat["messages"]]
    whole = "".join(t for _, t in msgs)
    for key in ("decisions", "todos"):
        for it in res.get(key, []):
            it["quote_ok"] = _quote_found(it.get("quote", ""), msgs, whole)


def fallback_result(chat: dict, day: str, reason: str) -> dict:
    """LLM 没跑成：用规则版，按 45 分钟间隔切对话。标 fallback，骨架据此知道这个人没被理解。"""
    msgs = chat["messages"]
    events, cur = [], []
    for m in msgs:
        if cur and m["ts"] - cur[-1]["ts"] > 2700:
            events.append(cur)
            cur = []
        cur.append(m)
    if cur:
        events.append(cur)
    d0 = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=core.CST).timestamp())
    evs = []
    for g in events:
        imp = 2 if any(x["kind"] in ("transfer", "redpacket", "call", "file") for x in g) else 1
        evs.append({"s": g[0]["ts"] - d0, "e": g[-1]["ts"] - d0, "title": f"{len(g)} 条消息（{'超时未摘要' if reason.startswith('超时') else '未理解'}）", "imp": imp,
                    "detail": "；".join(x["text"][:40] for x in g[:3]), "ids": [x["id"] for x in g[:20]]})
    hits = wxl_filter.ad_hits(chat) if chat["type"] == "private" and chat["n_me"] == 0 else 0
    timed_out = reason.startswith("超时")
    return {"ad": "疑似" if hits >= 1 else "否", "noise": False, "fallback": True, "fallback_reason": reason, "timed_out": timed_out,
            "what": f"（{'超时未摘要' if timed_out else '未做理解'}，规则版）共 {len(msgs)} 条消息，见原料。",
            "span": [dt.datetime.fromtimestamp(msgs[0]["ts"], core.CST).strftime("%H:%M"), dt.datetime.fromtimestamp(msgs[-1]["ts"], core.CST).strftime("%H:%M")],
            "events": [{**e, "s": e["s"], "e": e["e"], "_sec": True} for e in evs], "decisions": [], "todos": [], "people": [], "uncertain": [], "leads": []}


LINK_RESERVE = 150   # 给微信内串联留的秒数：逐人摘要比 deadline 早这么久收工，没跑完的写「超时未摘要」


def summarize_chat(chat: dict, day: str, parts_dir: Path, deadline: float | None, force=False) -> dict:
    fn = core.chat_filename(chat["username"], chat["name"])
    part = parts_dir / (fn[:-5] + ".json")
    kb = kb_context(chat)
    prompt = build_prompt(chat, day, kb)
    model = pick_model(chat)
    h = hashlib.sha1((PV + model + prompt).encode("utf-8")).hexdigest()
    old = core.read_json(part)
    if old and old.get("hash") == h and not old.get("result", {}).get("fallback") and not force:
        old["reused"] = True
        verify_quotes(old["result"], chat)     # 复用的旧结果也按现行的原话核对规则重核一遍（只改标记，不重跑模型）
        return old
    cut = deadline - LINK_RESERVE if deadline else None     # 逐人摘要的收工时刻；总时长预算，见 llm.ask 的 deadline
    if cut and time.time() > cut - llm.MIN_LEFT:
        res = fallback_result(chat, day, "超时未摘要")
        rec = {"hash": h, "model": None, "result": res, "chat": fn, "username": chat["username"]}
        core.write_json(part, rec, indent=1)
        return rec
    last_err = ""
    for attempt, mdl in enumerate([model, "sonnet"] if model == "haiku" else [model, model]):
        r = llm.ask(prompt if not last_err else prompt + f"\n\n（上一次输出无法解析：{last_err}。请只输出合法 JSON。）", prconfig.fill_owner(SYSTEM), model=mdl, timeout=420, deadline=cut)
        if not r["ok"]:
            if r.get("deadline"):
                last_err = "超时未摘要" + (f"（{r['error'][:120]}）" if r.get("error") else "")   # 带上之前真正的失败原因（如 timeout 420s），不然事后查不出为什么没跑成
                break
            last_err = r["error"][:120]
            continue
        try:
            res = parse_json(r["text"])
            verify_quotes(res, chat)
            guard_ad(res, chat)
            rec = {"hash": h, "model": mdl, "cost": r.get("cost"), "secs": r.get("secs"), "result": res, "chat": fn, "username": chat["username"],
                   "kb": {"profile": kb["profile_file"], "ledger": kb["ledger_file"]}}
            core.write_json(part, rec, indent=1)
            return rec
        except Exception as e:  # noqa: BLE001
            last_err = f"{type(e).__name__}: {str(e)[:80]}"
            if cut and time.time() > cut - llm.MIN_LEFT:
                last_err = "超时未摘要"
                break
    res = fallback_result(chat, day, last_err or "llm failed")
    rec = {"hash": h, "model": None, "result": res, "chat": fn, "username": chat["username"]}
    core.write_json(part, rec, indent=1)
    return rec


def guard_ad(res: dict, chat: dict) -> None:
    """模型判「是」「疑似」（广告）时的兜底，两层：
    ① 往来历史：本人在微信库里累计发过 6 条以上的人是有来往的人，不是广告号，一律改「否」（聊天很多的人明显不是广告号，可以推理）。
    ② 措辞：判「是」但对方的话里有要本人做事/带期限的措辞，降成「疑似」（进摘要的拿不准，不静悄悄丢掉；曾有协会会长要本人交材料的通知被判「是」漏了）。
    不看备注和名册：抖音上加的推销号也有备注，助教号也在名册里，拿它们当「认识的人」会把每天的纯广告都顶成拿不准。"""
    if chat["type"] != "private":
        return
    ad = str(res.get("ad", "")).strip()
    h = chat.get("history")
    if ad in ("是", "疑似") and core.rel_strong(h):
        res["ad"], res["noise"], res["ad_guard"] = "否", False, f"有来往：历史上本人发过 {h['me']} 条（共 {h['total']} 条）"
    elif ad == "是" and wxl_filter.asks_something(chat):
        res["ad"], res["noise"], res["ad_guard"] = "疑似", False, "对方的话里有要本人做事或带期限的措辞"


def ad_kind(it: dict) -> str:
    """是 / 疑似 / 否。只在私聊、本人 0 条、没有候选决定和待办时才认模型的广告判断。"""
    r = it["result"]
    if it["type"] != "private" or it["n_me"] or r.get("decisions") or r.get("todos"):
        return "否"
    v = str(r.get("ad", "否")).strip()
    return v if v in ("是", "疑似") else "否"


def split_ads(items: list[dict]):
    normal, suspected, dropped = [], [], []
    for it in items:
        k = ad_kind(it)
        (dropped if k == "是" else suspected if k == "疑似" else normal).append(it)
    return normal, suspected, dropped


# ----------------------------------------------------------------- 串联
LINK_SYSTEM = """你在给「个人记录」骨架做微信内的串联。输出里称{owner_name}为「本人」，不要写「我」。输入是今天逐人（逐群）整理好的结果（已经带出处）。
任务：找出同一件事在几个人/群之间的联系（比如同一笔交易、同一个活动、同一个项目、一个人转述给另一个人、先在 A 说后在 B 落实），写给后面的汇总智能体看。
规则：只依据给出的内容，不编造；每条联系列出涉及的会话名和依据的消息编号；没有联系就返回空列表，不要硬凑。
钱和东西的流向要按时间先后把链条理顺（比如 A 先转给我、我再转给 B 去办事，是一条链，不是矛盾）；能合理衔接的就写成「可能的经过」并标把握度，只有真对不上的才放进要请本人确认的事。
同时给今天微信整体的概况（4 到 8 句：谁、什么事、哪些最重要）。
只输出一个 JSON 对象，不要多余文字：
{"overview":"...","threads":[{"title":"...","chats":["会话名",...],"note":"这件事怎么串起来的、现在到哪一步、还差什么","ids":["会话名#编号",...]}],"cross_leads":["跨线线索：..."],"to_confirm":["要请本人确认的人或事：..."]}"""


def link_step(day: str, items: list[dict], deadline: float | None) -> dict:
    digest = []
    for it in items:
        r = it["result"]
        if r.get("noise") and not r.get("decisions") and not r.get("todos"):
            continue
        digest.append({"会话": it["name"], "类型": it["type"], "时间": r.get("span"), "发生了什么": r.get("what"),
                       "决定": [d.get("text") for d in r.get("decisions", [])], "待办": [f"{t.get('who')}：{t.get('what')}（{t.get('when')}）" for t in r.get("todos", [])],
                       "人": [p.get("name") for p in r.get("people", [])], "线索": r.get("leads", []), "拿不准": r.get("uncertain", [])})
    if not digest:
        return {"overview": "今天没有需要整理的微信内容。", "threads": [], "cross_leads": [], "to_confirm": [], "fallback": False}
    if deadline and time.time() > deadline:
        return {"overview": "（来不及做串联）", "threads": [], "cross_leads": [], "to_confirm": [], "fallback": True}
    prompt = f"日期：{day}\n\n逐人结果：\n{json.dumps(digest, ensure_ascii=False)}"
    for i in range(2):
        r = llm.ask(prompt, prconfig.fill_owner(LINK_SYSTEM), model="sonnet", timeout=420, deadline=deadline)
        if r.get("deadline"):
            return {"overview": "（来不及做串联）", "threads": [], "cross_leads": [], "to_confirm": [], "fallback": True}
        if r["ok"]:
            try:
                res = parse_json(r["text"])
                res["fallback"] = False
                res["cost"] = r.get("cost")
                return res
            except Exception:  # noqa: BLE001
                pass
    return {"overview": "（串联失败，未做）", "threads": [], "cross_leads": [], "to_confirm": [], "fallback": True}


# ----------------------------------------------------------------- 脱敏
_RED = [
    (re.compile(r"(验证码|校验码|动态码|code)[^0-9]{0,6}\d{4,8}", re.I), r"\1[已略]"),
    (re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"), "身份证号[已略]"),   # 手机号、邮箱可明文，只遮身份证号和银行卡号（卡号留尾号）
    (re.compile(r"(?<!\d)\d{16,19}(?!\d)"), lambda m: "卡号(尾号" + m.group(0)[-4:] + ")"),
    (re.compile(r"(密码|口令)\s*[:：是为]\s*\S+"), r"\1[已略]"),
    (re.compile(r"\b(sk|pk|ak)-[A-Za-z0-9_\-]{16,}"), "[密钥已略]"),
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_\-]{36,}(?![A-Za-z0-9])"), "[长串已略]"),
    (re.compile(r"(https?://[^\s?#]+)[?#]\S*"), r"\1"),
]


def redact(s: str) -> str:
    for pat, rep in _RED:
        s = pat.sub(rep, s)
    return s


def redact_obj(o):
    if isinstance(o, str):
        return redact(o)
    if isinstance(o, list):
        return [redact_obj(x) for x in o]
    if isinstance(o, dict):
        return {k: redact_obj(v) for k, v in o.items()}
    return o


# ----------------------------------------------------------------- 产出：摘要 md、清单 jsonl
def src_of(day: str, fn: str, ids) -> str:
    ids = [i for i in (ids or []) if isinstance(i, int)]
    return f"微信/原料/{day}/chats/{fn}" + (("#" + ",".join(str(i) for i in ids[:6])) if ids else "")


def self_word(x):
    """输出统一称「本人」：who 字段是「我」的改掉。"""
    return "本人" if str(x).strip() in ("我", "我自己", "自己", "本人") else x


def render_person(day: str, it: dict) -> str:
    r = it["result"]
    fn = it["chat"]
    kind = {"private": "私聊", "group": "群聊", "filehelper": "文件传输助手"}[it["type"]]
    L = [f"### {it['name']}（{kind}，{it['n']} 条，本人 {it['n_me']} 条）",
         f"会话标识：备注「{it.get('remark') or '无'}」｜昵称「{it.get('nick') or '无'}」｜会话ID `{it.get('uid', '')}`"]
    if r.get("fallback"):
        L.append(f"> ⚠️ 这个人没有被理解（{r.get('fallback_reason', '')}），下面是规则版，骨架请直接读原料：`微信/原料/{day}/chats/{fn}`")
    L.append(f"**1. 时间和对象**：{'–'.join(r.get('span') or [])}，{it['name']}" + (f"（备注 {it['remark']}）" if it.get("remark") and it["remark"] != it["name"] else "") + f"；原料 `微信/原料/{day}/chats/{fn}`")
    L.append(f"**2. 发生了什么**：{r.get('what', '')}")
    ds = r.get("decisions") or []
    L.append("**3. 候选决定**：" + ("无" if not ds else ""))
    for d in ds:
        L.append(f"- {d.get('text')}｜原话「{d.get('quote', '')}」{'' if d.get('quote_ok', True) else '（⚠️原话在原文里没对上）'}｜{d.get('at', '')}｜出处 {src_of(day, fn, d.get('ids'))}")
    ts = r.get("todos") or []
    L.append("**4. 候选待办和提醒**：" + ("无" if not ts else ""))
    for t in ts:
        L.append(f"- [{self_word(t.get('who'))}] {t.get('what')}｜{t.get('when') or '时间未说'}｜{t.get('kind', '')}｜原话「{t.get('quote', '')}」{'' if t.get('quote_ok', True) else '（⚠️原话在原文里没对上）'}｜出处 {src_of(day, fn, t.get('ids'))}")
    ps = r.get("people") or []
    L.append("**5. 出现的人**：" + ("无" if not ps else ""))
    for p in ps:
        L.append(f"- {p.get('name')}｜{p.get('basis', '')}｜{p.get('conf', '')}")
    us = r.get("uncertain") or []
    L.append("**6. 拿不准的地方**：" + ("无" if not us else ""))
    for u in us:
        L.append(f"- {u}")
    ls = r.get("leads") or []
    L.append("**7. 可能和别的线有关的线索**：" + ("无" if not ls else ""))
    for l in ls:
        L.append(f"- {l}")
    return "\n".join(L)


def write_outputs(day: str, items: list[dict], link: dict, coverage: dict) -> dict:
    items, suspected, dropped = split_ads(items)   # 广告：是 → 不进摘要和清单；疑似 → 只在摘要的「拿不准」里，不进清单
    items = sorted(items, key=lambda x: (x["result"].get("noise", False), -(x["n"])))
    sd = core.LINE / "摘要"
    sd.mkdir(parents=True, exist_ok=True)
    cov_until = coverage.get("covered_until", "24:00")
    head = ["---", "line: 微信", f"date: {day}", f"covered_until: \"{cov_until}\"", f"generated_at: \"{dt.datetime.now(core.CST).isoformat(timespec='seconds')}\"",
            f"status: {coverage.get('status')}", f"persons: {len(items)}", f"fallback_persons: {sum(1 for i in items if i['result'].get('fallback'))}", "---", "",
            f"# 微信线摘要 {day}（覆盖到 {cov_until}）", "",
            f"> 覆盖说明见 `微信/覆盖/{day}.json`；原料在 `微信/原料/{day}/`。写给骨架看：不润色、宁多勿漏；候选决定/待办都带原话和出处，原话已和原文核过（核不上的标了 ⚠️）。", ""]
    body = ["## 概况", link.get("overview", ""), ""]
    if link.get("fallback"):
        body.append("> ⚠️ 串联步骤没做成，请骨架自己对照下面逐人内容。\n")
    body.append("## 微信内串联（同一件事在几个会话之间）")
    ths = link.get("threads") or []
    body += ["无"] if not ths else [f"- **{t.get('title')}**（{'、'.join(t.get('chats', []))}）：{t.get('note')}｜依据 {', '.join(str(x) for x in t.get('ids', []))}" for t in ths]
    body += ["", "## 跨线线索（给骨架对其它线用）"]
    cl = link.get("cross_leads") or []
    body += ["无"] if not cl else [f"- {x}" for x in cl]
    body += ["", "## 想请本人确认的人或事"]
    tc = link.get("to_confirm") or []
    body += ["无"] if not tc else [f"- {x}" for x in tc]
    nd = sum(len(i["result"].get("decisions", [])) for i in items)
    body_susp = []
    if suspected:
        body_susp = ["", "## 疑似广告/推送（拿不准，未入清单）",
                     "> 本人今天没回应过、模型判为疑似广告或推送；规范是广告不收，拿不准的只放这里，不进清单。骨架觉得是真人往来的话可读原料。"]
        for i in suspected:
            body_susp.append(f"- **{i['name']}**（{i['n']} 条，会话ID `{i.get('uid', '')}`）：{i['result'].get('what', '')[:160]}｜原料 `微信/原料/{day}/chats/{i['chat']}`")
    nt = sum(len(i["result"].get("todos", [])) for i in items)
    body += ["", f"## 逐人（共 {len(items)} 个会话；候选决定 {nd} 条、候选待办 {nt} 条）", ""]
    for it in items:
        body.append(render_person(day, it))
        body.append("")
    body += body_susp
    if dropped:
        body += ["", f"> 另有 {len(dropped)} 个广告/推送会话已按规范不收（名单见覆盖说明 excluded_names）。"]
    md = redact("\n".join(head + body))
    (sd / f"{day}.md").write_text(md, encoding="utf-8", newline="\n")

    # ---- 清单 jsonl（规划 §4 ②）
    d0 = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=core.CST).timestamp())
    events = []
    for it in items:
        r = it["result"]
        for e in r.get("events") or []:
            s = e["s"] if e.get("_sec") else hms_to_sec(e.get("s"))
            en = e["e"] if e.get("_sec") else hms_to_sec(e.get("e"), s)
            if s is None:
                continue
            ev = {"lane": "微信", "kind": "wechat", "title": redact(f"{it['name']}：{e.get('title', '')}")[:80], "s": int(s), "e": int(max(s, en or s)), "imp": int(e.get("imp", 1))}
            if e.get("detail"):
                ev["detail"] = redact(str(e["detail"]))[:600]
            ev["meta"] = {"src": "wechat-line", "path": str(core.raw_dir(day) / "chats" / it["chat"]), "chat": it["name"], "chat_type": it["type"], "ids": (e.get("ids") or [])[:12],
                          **({"unsure": True, "fallback": True} if r.get("fallback") else {})}
            if r.get("noise") and ev["imp"] > 0:
                ev["imp"] = 0
            events.append(ev)
        for d in r.get("decisions") or []:
            s = hms_to_sec(d.get("at"))
            if s is not None:
                events.append({"lane": "微信", "kind": "wechat", "title": redact(f"决定·{it['name']}：{d.get('text', '')}")[:80], "s": s, "e": s, "imp": 2,
                               "detail": redact(f"原话「{d.get('quote', '')}」"), "meta": {"src": "wechat-line", "type": "decision", "path": str(core.raw_dir(day) / "chats" / it["chat"]), "ids": (d.get("ids") or [])[:6]}})
        for t in r.get("todos") or []:
            s = hms_to_sec(t.get("at"))
            if s is not None:
                events.append({"lane": "微信", "kind": "wechat", "title": redact(f"待办·{it['name']}：[{self_word(t.get('who'))}] {t.get('what', '')}")[:80], "s": s, "e": s, "imp": 2 if t.get("when") else 1,
                               "detail": redact(f"{t.get('when') or '时间未说'}｜原话「{t.get('quote', '')}」"), "meta": {"src": "wechat-line", "type": "todo", "path": str(core.raw_dir(day) / "chats" / it["chat"]), "ids": (t.get("ids") or [])[:6]}})
    events.sort(key=lambda x: (x["s"], x["e"]))
    core.INBOX.mkdir(parents=True, exist_ok=True)
    tmp = core.INBOX / f"{day}.jsonl.tmp"
    tmp.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + ("\n" if events else ""), encoding="utf-8", newline="\n")
    os.replace(tmp, core.INBOX / f"{day}.jsonl")
    return {"md": str(sd / f"{day}.md"), "events": len(events), "decisions": nd, "todos": nt}


def run_summaries(day: str, workers=5, deadline: float | None = None, force=False) -> dict:
    rd = core.raw_dir(day)
    parts_dir = core.LINE / "摘要" / ".parts" / day
    chats = [core.read_json(p) for p in sorted((rd / "chats").glob("*.json"))]
    chats = [c for c in chats if c and c.get("messages") and not c.get("ad")]   # 规则层判的广告：原料里留着（ad=true），不进摘要和清单
    # 大的先跑，免得最后剩一个慢的拖到截止
    chats.sort(key=lambda c: -c["n"])
    cand = [c["username"] for c in chats if c["type"] == "private" and not c["n_me"]]
    if cand:
        hist = core.relations(cand, deadline)     # 往来历史：本人今天没回应的私聊，看看历史上有没有来往
        for c in chats:
            if c["username"] in hist:
                c["history"] = hist[c["username"]]
    items = []
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(summarize_chat, c, day, parts_dir, deadline, force): c for c in chats}
        for f in cf.as_completed(futs):
            c = futs[f]
            rec = f.result()
            if c.get("history"):
                rec["result"]["history"] = {k: c["history"].get(k) for k in ("total", "me", "days")}
            items.append({**rec, "name": c["name"], "type": c["type"], "n": c["n"], "n_me": c["n_me"], "remark": c.get("remark", ""), "nick": c.get("nick", ""),
                          "uid": c["username"], "chat": rec["chat"]})
            core.log(f"  {c['name']}: {rec.get('model') or 'fallback'}{' (复用)' if rec.get('reused') else ''} {rec.get('secs', '')}s"
                     + (f" 原因：{rec['result'].get('fallback_reason', '')[:160]}" if not rec.get("model") else ""))
    return {"items": items, "parts_dir": str(parts_dir)}
