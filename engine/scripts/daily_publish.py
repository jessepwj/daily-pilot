#!/usr/bin/env python3
"""daily_publish：整理出完以后的几件事，现在由 skel/publish.py、skel/learn.py 调用（本人 2026-10-10 定；2026-10-15 起日报 daily.py 退役、MiniMax 只做转文字，下面和「日报」「提炼」有关的旧版部分只剩 daily.py 旧版会用，没有人调了）：

- 收本人的回答：notify.kind=lark 时，本人在飞书里「回复（引用）」日报推送那条消息，或者以「日报」开头发一句，都算回答。
  存 <手机数据根>/reports/answers.jsonl，下次整理时作为「本人补充过的事实」喂给 claude -p，也写进当天知识库页。（别的通道没有这条链，回答只来自网页反馈。）
- 写知识库（要配 paths.vault）：wiki/reflections/个人记录/<日期> 个人记录.md，放要点、每场对话的摘要、本人的想法、本人补充；
  逐句原文留在数据目录，页面里只放路径。没配知识库就不写。
- 推送：走 notifier（notify.kind = none | file | lark）。要点加最多 3 个问题，推送记录存 reports/pushes.json（回答靠它对上是哪天）。
- 清理：数据目录里筛后人声音频（speech/）和已处理完的原始录音，超过 retention.daily_page_days 天（缺省 15）删掉；文字稿、日报长期留。
"""
import datetime as dt, json, os, re, shutil, subprocess, time

import notifier
import prconfig
import portable

# 知识库（paths.vault）没配 = ""：不写日页（write_wiki 要先看 wiki_dir()）。
VAULT = prconfig.path("paths.vault")
# 日页要同时配了知识库（paths.vault）并打开 features.wiki_daypage 才写，否则 WIKI_DIR = ""（不写、不报错）
WIKI_DIR = os.path.join(VAULT, "wiki", "reflections", "个人记录") if (VAULT and prconfig.get("features.wiki_daypage", False)) else ""
# 发消息一律走 notifier（notify.kind = none | file | lark）；下面三个只有 kind=lark 收回答时才用。
PROFILE = prconfig.get("notify.lark.profile")
CHAT = prconfig.get("notify.lark.chat_id")
OLD_CHATS = prconfig.get("notify.lark.legacy_chat_ids")       # 旧单聊 chat_id，收回答时也看
KEEP_DAYS = prconfig.get("retention.daily_page_days")
ACK = re.compile(r"^(好的?|好滴|好嘞|收到|ok|嗯+|行|可以|知道了|👌|👍)[。.！!～~]*$", re.I)  # 只是应一声，不算补充


def lark(*args, profile=PROFILE):
    """直接调 lark-cli（只有 notify.kind=lark 才有意义）；其余通道请走 send()。"""
    return notifier.lark(*args, profile=profile)


def send(md, key):
    """发给本人（走 notifier：notify.kind = none | file | lark），返回 lark 风格的结果 dict（ok、data.message_id、error、note）。"""
    return notifier.send(md, key)


def load_json(path, default):
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else default


def save_json(path, data):
    json.dump(data, open(path + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def sections(md):
    """按标题切旧版（MiniMax 时期）的提炼结果，现在没人调。容忍 ```markdown 围栏、#/##/### 和「标题：」「**标题**」写法。"""
    out, cur = {}, None
    for line in md.splitlines():
        if line.strip().startswith("```"):
            continue
        m = re.match(r"^#{1,2}\s+\**(.+?)[：:]?\**\s*$", line)
        # 「### 标题」「**标题**」只认这几个固定节名；对话里每场的「### 17:07 某某」是节内小标题
        m2 = re.match(r"^(?:###\s*)?\**\s*(决定|待办和提醒|今天的要点|对话|本人的想法|想问本人的)\s*[：:]?\**\s*$", line)
        if m or m2:
            cur = (m2 or m).group(1).strip()
            out[cur] = []
        elif cur:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def questions_of(md):
    body = sections(md).get("想问本人的", "")
    qs = []
    for l in body.splitlines():
        q = re.sub(r"^\s*\**\s*(?:[-*]|\d+[.、)）])\s*", "", l).strip().strip("*").strip()
        if not q or re.fullmatch(r"[（(]?(无|没有|暂无)[）)。]?", q):
            continue
        if qs and l.startswith((" ", "\t")) and not re.match(r"^\s*(?:[-*]|\d+[.、)）])", l):
            qs[-1] += q  # 续行并进上一个问题
        else:
            qs.append(q)
    return qs[:3]


# ---------- 本人的回答 ----------
def collect_answers(base):
    """把飞书里新的回答收进 answers.jsonl，返回 {日期: [回答,...]}（全部，含以前的）。"""
    pushes = load_json(os.path.join(base, "reports", "pushes.json"), {})
    ans_path = os.path.join(base, "reports", "answers.jsonl")
    old = []
    for l in open(ans_path, encoding="utf-8") if os.path.exists(ans_path) else []:
        try:
            old.append(json.loads(l))
        except json.JSONDecodeError:
            pass
    seen = {a["message_id"] for a in old}
    if pushes and notifier.kind() == "lark" and CHAT:         # 只有飞书通道才有「回复推送那条」这条回答链；其余通道回答只来自网页反馈
        by_msg = {mid: day for day, p in pushes.items() for mid in p["msg_ids"]}
        asked = {mid: v.get("questions") for p in pushes.values() for mid, v in (p.get("by_msg") or {}).items()}   # 骨架推送按消息记了问的问题（push_md）
        advised = {mid: v.get("advice_items") for p in pushes.values() for mid, v in (p.get("by_msg") or {}).items() if v.get("advice_items")}   # 研判开着时「要你做的」里带建议的几条
        closing = {mid: v.get("close_items") for p in pushes.values() for mid, v in (p.get("by_msg") or {}).items() if v.get("close_items")}   # 待确认关账开着时「我看已经办完了」一节的清单（skel/close_review.py）
        # 只翻最近 14 天：单聊里还有助理、反馈线的消息，从第一次推送翻起会越来越慢
        start = max(min(p["sent"] for p in pushes.values())[:10],
                    (dt.date.today() - dt.timedelta(days=14)).isoformat()) + "T00:00:00+08:00"
        msgs = []
        for profile, chat in ((PROFILE, CHAT), *((None, c) for c in OLD_CHATS)):
            res = lark("im", "+chat-messages-list", "--as", "bot", "--chat-id", chat, "--order", "asc",
                       "--start", start, "--page-all", "--page-size", "50", "--no-reactions", profile=profile)
            msgs += (res.get("data") or {}).get("messages", [])
        latest_day = max(pushes)
        new = []
        for m in msgs:
            if m.get("sender", {}).get("sender_type") != "user" or m["message_id"] in seen:
                continue
            text = str(m.get("content") or "").strip()
            ref = next((m.get(k) for k in ("reply_to", "parent_id", "root_id", "upper_message_id") if m.get(k) in by_msg), None)
            if ref:
                day = by_msg[ref]
            elif re.match(r"^(日报|个人记录)", text):
                day = latest_day
                text = re.sub(r"^(日报|个人记录)[：:，, ]*", "", text)
            else:
                continue
            if not text or ACK.match(text):
                continue
            rec = {"day": day, "time": m.get("create_time"), "message_id": m["message_id"], "text": text}
            if ref and asked.get(ref):          # 回答"1. 是老陈 2. 不是"这种只有编号的，要看得到当时问的是什么；旧记录没有这个字段，不影响读取
                rec["questions"] = asked[ref]
            if ref and advised.get(ref):          # 回复「1 同意」「2 不同意」要对上是哪条建议（learn.py 解析）
                rec["advice_items"] = advised[ref]
            if ref and closing.get(ref):          # 回复「都对」「N 还没」要对上是这次推送「我看已经办完了」一节的哪几条（skel/close_review.parse_reply，learn.py 先于模型解析）
                rec["close_items"] = closing[ref]
            new.append(rec)
        if new:
            with open(ans_path, "a", encoding="utf-8") as f:
                for a in new:
                    f.write(json.dumps(a, ensure_ascii=False) + "\n")
            old += new
    out = {}
    for a in old:
        if ACK.match(a["text"]):
            continue
        out.setdefault(a["day"], []).append(a["text"])
    return out


def local_answers(base):
    """不连飞书，只读已经存下的回答（answers.jsonl）。midday 这种不带 --publish 的重出日报也要用上本人补充过的事实。"""
    out = {}
    p = os.path.join(base, "reports", "answers.jsonl")
    for l in open(p, encoding="utf-8") if os.path.exists(p) else []:
        try:
            a = json.loads(l)
        except json.JSONDecodeError:
            continue
        if not ACK.match(a.get("text", "")):
            out.setdefault(a["day"], []).append(a["text"])
    return out


def known_facts(answers, days=30):
    """最近一个月本人补充过的事实，给提炼用。"""
    cut = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    lines = [f"- （{d} 的日报）{t}" for d in sorted(answers) if d >= cut for t in answers[d]]
    return "\n".join(lines) or "（暂无）"


# ---------- 知识库页 ----------
def wiki_path(day):
    """知识库里这天的日页路径；没配知识库（paths.vault）返回 ""。"""
    return os.path.join(WIKI_DIR, f"{day} 个人记录.md") if WIKI_DIR else ""


def write_wiki(day, llm_md, stats_lines, base, answers, timeline_md="", skel=None, out_path=None):
    """skel：None = 旧版（MiniMax 时期的提炼 llm_md，已不再产生）；dict = 理解骨架的成稿 {"intro": 开头说明, "body": 各节 markdown 行的列表, "origin": [原文行]}，
    此时 llm_md、timeline_md 不用。out_path：不给就写正式路径（wiki_path），publish.py --dry-run 传试运行目录里的路径。"""
    path = out_path or wiki_path(day)
    if not path:           # 没配知识库：不写日页
        return ""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sec = sections(llm_md or "")
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    created = now
    for src in (path, wiki_path(day)):          # 试运行也沿用正式页的 created
        if src and os.path.exists(src):
            m = re.search(r"^created:\s*(\S+)", open(src, encoding="utf-8").read(), re.M)
            created = m.group(1) if m else now
            break
    intro = ("> 由 Daily Pilot 旧版 `daily.py` 生成（已退役）：手机全天录音转写（声纹标本人）、定位、应用类别时长、知识库里的微信账本。"
             "转写有错字，说话人身份是推测；以「本人补充」为准。")
    if skel:
        intro = skel["intro"]
    parts = [
        "---", "type: journal", f'title: "{day} 个人记录"', f"date: {day}", f"created: {created}", f"updated: {now}",
        "status: auto", "tags:", "  - 个人记录", "related:", '  - "[[手机远程控制与个人记录路线]]"', "---", "",
        f"# {day} 个人记录", "", intro, "",
    ]
    if skel:                              # 骨架成稿：决定、待办、一天、核心事件、分小时、人、要问本人的、杂项，由 skel/publish.py 排好
        parts += skel["body"] + [""]
    else:
        if timeline_md:                   # 时间线段里决定、待办已经放在最前（合并了录音、通知、短信的来源）
            parts += [timeline_md, ""]
        else:
            for title in ("决定", "待办和提醒"):
                if sec.get(title):
                    parts += [f"## {title}", "", sec[title], ""]
        for title in ("今天的要点", "对话", "本人的想法"):
            if sec.get(title):
                parts += [f"## {title}", "", sec[title], ""]
    if answers.get(day):
        parts += ["## 本人补充", ""] + [f"- {t}" for t in answers[day]] + [""]
    elif sec.get("想问本人的"):
        parts += ["## 待本人确认", "", sec["想问本人的"], ""]
    parts += ["## 当天数据", ""] + [f"- {l}" for l in stats_lines] + [""]
    parts += ["## 原文", ""] + (skel["origin"] if skel else [f"- 逐句文字稿：`{base}/transcripts/{day}.md`（只在 Mac 外接硬盘）",
                                                              f"- 日报全文：`{base}/reports/{day}.md`"]) + [""]
    open(path, "w", encoding="utf-8").write("\n".join(parts))
    return path


def refresh_answers_in_wiki(answers):
    """以前的页面收到新回答时，把「待本人确认」换成「本人补充」。"""
    for day, texts in answers.items():
        p = wiki_path(day)
        if not p or not os.path.exists(p):
            continue
        s = open(p, encoding="utf-8").read()
        block = "## 本人补充\n\n" + "\n".join(f"- {t}" for t in texts) + "\n"
        if re.search(r"^## (待本人确认|本人补充)$", s, re.M):  # 用函数替换，回答里有反斜杠也不出错
            new = re.sub(r"^## (待本人确认|本人补充)\n.*?(?=\n## |\Z)", lambda m: block, s, flags=re.S | re.M)
        elif "\n## 当天数据" in s:  # 那天没提问题，后来本人主动补充的
            new = s.replace("\n## 当天数据", "\n" + block + "\n## 当天数据", 1)
        else:
            new = s.rstrip("\n") + "\n\n" + block
        if new != s:
            open(p, "w", encoding="utf-8").write(new)


# ---------- 飞书 ----------
def push(base, day, llm_md, problems, story="", top=None):
    """top：时间线合并出的决定和待办（markdown 行）；没有就用日报里的两节。"""
    sec = sections(llm_md)
    points = [l.strip() for l in sec.get("今天的要点", "").splitlines() if l.strip()][:5]
    qs = questions_of(llm_md)
    msg = [f"【个人记录日报】{day}"]
    note = os.environ.get("DAILY_FALLBACK_NOTE")     # run_understand.py 在新整理失败、退回这一版时设：正文开头注明
    if note:
        msg.append(note)
    if problems:
        msg.append("⚠️ " + "；".join(problems))
    if not top:
        top = []
        for t in ("决定", "待办和提醒"):
            body = [l.strip() for l in sec.get(t, "").splitlines() if l.strip()]
            if body and not all(re.fullmatch(r"[（(].*[）)]", l) for l in body):
                top += [f"**{t}**"] + body[:8]
    if top:
        msg += top + [""]
    if story:
        msg += ["**一天串起来**：" + story[:240], ""]
    msg += points or ["（这天没提炼出要点）"]
    if qs:
        msg += ["", "想问你（**引用这条消息**回答，一句话就行）："] + [f"{i}. {q}" for i, q in enumerate(qs, 1)]
    if wiki_path(day) and os.path.exists(wiki_path(day)):
        msg += ["", f"全文在知识库《{day} 个人记录》"]
    res = send("\n".join(msg), f"daily-report-{day}-{time.strftime('%Y%m%d%H%M')}")
    mid = (res.get("data") or {}).get("message_id")
    if mid:
        p = os.path.join(base, "reports", "pushes.json")
        pushes = load_json(p, {})
        old = pushes.get(day, {})
        pushes[day] = {"msg_ids": old.get("msg_ids", []) + [mid], "questions": qs,
                       "sent": old.get("sent") or dt.datetime.now().isoformat(timespec="seconds")}
        save_json(p, pushes)
    return bool(mid), res.get("error")


def push_md(base, day, md, questions, mode="", extra=None):
    """理解骨架的推送（skel/publish.py）：md 是整条消息的 markdown，questions 是里面「想问你」的问题。
    和 push() 一样把消息编号记进 reports/pushes.json[day]["msg_ids"]，本人引用（回复）这条消息，collect_answers 就能收回并对上是哪天；
    另外按消息记 by_msg[消息编号] = {mode, questions}，回答里能带上当时问的是什么。返回 (消息编号 或 None, lark 结果)。
    extra：再记进 by_msg[消息编号] 的字段（研判开着时是 advice_items：「要你做的」里带建议的那几条，本人回复「1 同意」时 learn 靠它对上哪一条）；没有就和以前一样。"""
    res = send(md, f"understand-{mode}-{day}-{time.strftime('%Y%m%d%H%M')}")
    mid = (res.get("data") or {}).get("message_id")
    if mid:
        p = os.path.join(base, "reports", "pushes.json")
        pushes = load_json(p, {})
        old = pushes.get(day, {})
        now = dt.datetime.now().isoformat(timespec="seconds")
        by_msg = dict(old.get("by_msg") or {})
        by_msg[mid] = {"mode": mode, "questions": questions, "sent": now}
        if extra:
            by_msg[mid].update(extra)
        pushes[day] = {"msg_ids": old.get("msg_ids", []) + [mid], "questions": questions or old.get("questions", []),
                       "sent": old.get("sent") or now, "by_msg": by_msg}
        os.makedirs(os.path.dirname(p), exist_ok=True)
        save_json(p, pushes)
    elif res.get("ok") and res.get("kind") == "none":
        mid = "none"          # notify.kind=none：不发消息是配置要的，不是推送失败；调用方拿到非空才算这一轮发布完成（没有消息可引用，所以不记 pushes.json）
    return mid, res


# ---------- 清理 ----------
def cleanup(base, dry=False):
    """超过 KEEP_DAYS 天后清理筛后人声。原始录音还须有落盘文字或全段数字静音证据。"""
    from audio_retention import release_original
    cut = time.time() - KEEP_DAYS * 86400
    cut_day = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    freed, n_speech, n_raw = 0, 0, 0
    sdir = os.path.join(base, "speech")
    for d in sorted(os.listdir(sdir)) if os.path.isdir(sdir) else []:
        p = os.path.join(sdir, d)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d < cut_day and os.path.isdir(p) and not os.path.islink(p):
            freed += sum(os.path.getsize(os.path.join(p, f)) for f in os.listdir(p)
                         if os.path.isfile(os.path.join(p, f)))
            n_speech += 1
            if not dry:
                shutil.rmtree(p)
    state_path = os.path.join(base, "audio", ".proc_state.json")
    state = load_json(state_path, {})
    words_by_day, released = {}, []
    for key, st in state.items():
        size = release_original(base, key, st, words_by_day, dry=dry, cutoff=cut)
        if size:
            freed += size
            n_raw += 1
            released.append(key)
    if released and not dry:
        # Decoding may take time. Preserve progress recorded by the transcriber.
        latest = load_json(state_path, {})
        for key in released:
            if isinstance(latest.get(key), dict) and not os.path.exists(os.path.join(base, "audio", key)):
                latest[key]["raw_deleted"] = True
        save_json(state_path, latest)
    if not (n_speech or n_raw):
        return ""
    return f"清理了 {KEEP_DAYS} 天前的人声音频 {n_speech} 天、原始录音 {n_raw} 个，腾出 {freed / 1e9:.1f}GB" + ("（试运行）" if dry else "")
