#!/usr/bin/env python3
"""weekly：总览页「最近 7 天」和每周周报（skel/prompts/weekly.md）。

  python3 skel/weekly.py [--end YYYY-MM-DD] [--dry-run] [--show-prompt]

本人 2026-10-16 10:50：「总览那里要有连续性的理解……只参考一些结论结果，细节可能就没那么重要了；总览那里可以有周报。」「聊天比较多的人，后面你可以提醒一下建立声纹。」

做什么（截止日 end 默认是昨天；凌晨整理的就是昨天）：
  1 读 end 往前 7 天（含 end）每天的 理解/<日>/05b_综合.json（没有的天跳过）和待办账本（这周新开的、办完的、还挂着的、在等谁的、已安排好的），
    还有脚本数出来的「这周出现的人」；这些只是结论，不带 steps、原文
  2 调一次模型（llm_config.json 的 weekly 步：sonnet、medium、不给工具、超时 600 秒、1 美元）→ 一句总括、这周定了什么、各件事的进展（跨天串起来）、
    还挂着要本人处理的、在等别人的、往来多的人和为了什么事、下周要留意的
  3 聊得多但没声纹的人：**脚本算，不交给模型**。过去 14 天里，某人出现在带当面对话或通话来源的事里（thread 的 ids 里有 talk* 对话，或 tel* 且事件是 30 秒以上的通话），
    按天数算，≥3 天、且 people.json 里没有声纹（名字、aliases、转写常错写、微信昵称都对一遍）就列出来：「建议给 X 建声纹：最近 14 天有 N 天当面或电话聊过」。
    本人、电脑 AI、群名、没名字的泛称（对方、朋友）不算。人名先取 events/<日>.json 里那条对话或通话自己记的对方（对话的 meta.who、通话的 meta.name），没有才取事的 who
  4 存盘：理解/_weekly/rolling.json（最近 7 天，每晚覆盖）；end 是周日（周一凌晨整理的就是周日）时，另存 理解/_weekly/<ISO 年>-W<周>.json 和 .md（覆盖周一到周日）
  5 重出总览页 html/index.html：只用 events/*.json 现成的数据调 view.write_index，不重建任何一天的事件，不碰日页

--dry-run  不调模型、不写任何文件：只打印收集到的材料大小、声纹建议、提示词字数（--show-prompt 把整份提示词也打出来）
调模型的失败（出错、两次都不是合法 JSON）退出码 1，不动已有的 rolling.json；run_understand.py 只记日志，不算整次整理失败。
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import llm  # noqa: E402
from skel import recent as R  # noqa: E402
from tl import core  # noqa: E402

PROMPT = os.path.join(HERE, "prompts", "weekly.md")
WEEK_DAYS = 7
VOICE_WINDOW = 14          # 声纹建议看过去多少天
VOICE_MIN_DAYS = 3         # 至少几天当面或电话聊过
CALL_MIN_SEC = 30          # 通话不到这么久不算聊过（响一声、挂断、推销）
WEEK = "一二三四五六日"
LIST_KEYS = ("decided", "progress", "pending", "waiting", "people", "ahead")
LIMITS = {"decided": 8, "progress": 8, "pending": 6, "waiting": 6, "people": 6, "ahead": 6}


def log(msg):
    core.log(msg)


def weekly_dir(base=None):
    return os.path.join(base or R.root(), "_weekly")


def tidy(s):
    return " ".join(str(s or "").split())


def md(day):
    return day[5:]


def days_ending(end, n=WEEK_DAYS):
    """end 往前 n 天（含 end），从早到晚。"""
    e = dt.date.fromisoformat(end)
    return [(e - dt.timedelta(days=n - 1 - k)).isoformat() for k in range(n)]


def iso_label(end):
    y, w, _ = dt.date.fromisoformat(end).isocalendar()
    return f"{y}-W{w:02d}"


def load_days(base, days):
    """{日期: 05b 综合}，只留有内容的天。"""
    out = {}
    for d in days:
        ed = core.load_json(os.path.join(base, d, "05b_综合.json"))
        if isinstance(ed, dict) and (ed.get("headline") or ed.get("threads")):
            out[d] = ed
    return out


# ---------------------------------------------------------------- 人：谁算人、有没有声纹
NOT_NAMES = {"本人", "自己", "我", "你", "他", "她", "对方", "未知", "不明", "无", "朋友", "同事", "路人", "陌生人", "客服", "店员", "司机", "快递", "家人",
             "电脑", "手机", "微信", "系统", "机器人", "同乘者", "文件传输助手"}
_AI = re.compile(r"(?<![A-Za-z])ai(?![A-Za-z])", re.I)


def names_of(who):
    """who 字符串（「老陈、赵工」「吴洋及Claude账号使用群」「Aochuang（毛奥翔）；熊欣海」）→ 人名列表：去掉括号里的说明和「」里的群名，按顿号、分号、逗号、「及」「与」拆。"""
    s = re.sub(r"[「『][^」』]*[」』]", "", str(who or ""))
    out = []
    for part in re.split(r"[、；;，,/＋+&]|(?<=\S)[及与](?=\S)", s):
        part = re.sub(r"[（(][^）)]*[）)]", "", part).strip()
        if part and part not in out:
            out.append(part)
    return out


def is_person(name, selfs=()):
    """真人的名字：不是本人自己、电脑 AI、群、机器人和对方/朋友这类泛称。"""
    n = tidy(name)
    if len(n) < 2 or n in NOT_NAMES or n in selfs:
        return False
    if "群" in n or _AI.search(n) or any(k in n for k in ("未知", "不明", "待确认", "机器人", "助手", "智能体", "会话", "某")):
        return False
    return True


class People:
    """people.json 的查询：名字、称呼、转写常错写、微信昵称 → 哪一张人物卡；有没有声纹；是不是本人。"""

    def __init__(self, data=None):
        self.cards = [p for p in ((data or {}).get("people") or []) if isinstance(p, dict) and p.get("name")]
        self.by_key = {}
        for p in self.cards:
            for k in [p["name"], *(p.get("aliases") or []), *(p.get("asr_variants") or []), *(p.get("wechat") or [])]:
                self.by_key.setdefault(tidy(k), p)
        self.selfs = set()
        for p in self.cards:
            if p.get("role") == "本人" or p.get("voiceprint") == "本人":
                self.selfs |= {tidy(k) for k in [p["name"], *(p.get("aliases") or [])]}

    def card(self, name):
        return self.by_key.get(tidy(name))

    def canon(self, name):
        c = self.card(name)
        return c["name"] if c else tidy(name)

    def has_voiceprint(self, name):
        c = self.card(name)
        return bool(c and isinstance(c.get("voiceprint"), str) and c["voiceprint"].strip())


def load_people():
    return People(core.load_json(os.path.join(core.TL_ROOT, "people.json"), {}))


def week_people(eds, ppl):
    """这周出现在哪几天、哪几件事里（只看事的 who）：[{who, days, titles}]，天数多的在前。脚本数，给模型看，people 板块的 days 以它为准。"""
    st = {}
    for d, ed in sorted(eds.items()):
        for t in ed.get("threads") or []:
            if not isinstance(t, dict) or t.get("id") == "T0":
                continue
            for nm in names_of(t.get("who")):
                if is_person(nm, ppl.selfs):
                    c = st.setdefault(ppl.canon(nm), {"days": set(), "titles": []})
                    c["days"].add(d)
                    if tidy(t.get("title")) and tidy(t["title"]) not in c["titles"]:
                        c["titles"].append(tidy(t["title"]))
    rows = [{"who": k, "days": len(v["days"]), "titles": v["titles"]} for k, v in st.items()]
    return sorted(rows, key=lambda r: (-r["days"], r["who"]))


# ---------------------------------------------------------------- 聊得多但没声纹的人（脚本算）
def voice_ids(thread, evs):
    """这件事里当面对话或通话来源的编号：talk* 对话；tel* 里是通话（不是短信）且够久的。evs = {编号: 事件}（那天的 events 文件；缺了就只认 talk*）。"""
    out = []
    for i in thread.get("ids") or []:
        if not isinstance(i, str):
            continue
        if i.startswith("talk"):
            out.append(i)
        elif i.startswith("tel"):
            e = evs.get(i) or {}
            sec = (e.get("meta") or {}).get("sec")
            if e.get("kind") == "call" and (sec is None or sec >= CALL_MIN_SEC):
                out.append(i)
    return out


def voice_names(thread, evs):
    """这件事里当面或电话聊的人：先取对话、通话事件自己记的对方（talk 的 meta.who、通话的 meta.name），没有才取事的 who。"""
    vids = voice_ids(thread, evs)
    if not vids:
        return []
    own = []
    for i in vids:
        m = (evs.get(i) or {}).get("meta") or {}
        for nm in names_of(m.get("who") or m.get("name")):
            if nm not in own:
                own.append(nm)
    return own or names_of(thread.get("who"))


def day_events(day):
    ev = core.load_json(core.events_path(day), {}) or {}
    return {e["id"]: e for e in ev.get("events") or [] if isinstance(e, dict) and e.get("id")}


def voiceprint_suggest(base, end, ppl, window=VOICE_WINDOW, min_days=VOICE_MIN_DAYS):
    """[{name, days（天数）, day_list, text}]，天数多的在前。"""
    seen = {}
    eds = load_days(base, days_ending(end, window))
    for d, ed in sorted(eds.items()):
        evs = day_events(d)
        for t in ed.get("threads") or []:
            if not isinstance(t, dict):
                continue
            for nm in voice_names(t, evs):
                if is_person(nm, ppl.selfs) and not ppl.has_voiceprint(nm):
                    seen.setdefault(ppl.canon(nm), set()).add(d)
    rows = [{"name": k, "days": len(v), "day_list": sorted(v), "text": f"建议给{k}建声纹：最近 {window} 天有 {len(v)} 天当面或电话聊过"}
            for k, v in seen.items() if len(v) >= min_days]
    return sorted(rows, key=lambda r: (-r["days"], r["name"]))


# ---------------------------------------------------------------- 账本：这周新开的、办完的、还挂着的、在等谁的
def _day_of(h):
    return str(h.get("day") or h.get("at") or "")[:10]


def closed_day(it):
    c = str(it.get("closed") or "")[:10]
    if c:
        return c
    ds = [_day_of(h) for h in it.get("history") or [] if isinstance(h, dict) and _day_of(h)]
    return max(ds) if ds else str(it.get("since") or "")[:10]


def brief(it, st):
    last = ((it.get("history") or [{}])[-1] or {}).get("note", "")
    return {"id": it.get("id", ""), "text": tidy(it.get("text")), "who": tidy(it.get("who")), "since": str(it.get("since") or "")[:10], "status": st,
            "thread": tidy(it.get("thread")), "remind_on": str(it.get("remind_on") or "")[:10], "closed": closed_day(it) if st in ("done", "dropped") else "",
            "ai": it.get("owner") == "AI", "note": tidy(last)}


def ledger_view(ledger, start, end):
    """账本按现在的样子分五堆：new（这周新开的）、closed（这周办完或不用做了的）、pending（还挂着要本人处理的）、waiting（在等别人的）、
    scheduled（AI 代办、定了提醒日还没到的：已安排好，不用本人现在处理）。
    用账本现在的状态，不倒推 end 那天的样子：夜里整理完马上跑，两者一样；补跑旧日期时，end 之后才办完的事不该再当成还挂着。
    end 之后才开的条目不看；end 之后才办完的，既不算这周办完的也不算挂着。"""
    out = {"new": [], "closed": [], "pending": [], "waiting": [], "scheduled": []}
    for it in (ledger or {}).get("items") or []:
        if not isinstance(it, dict) or not it.get("text"):
            continue
        since = str(it.get("since") or "")[:10]
        if not since or since > end:
            continue
        st = it.get("status") if it.get("status") in L.STATUSES else "open"
        b = brief(it, st)
        if since >= start:
            out["new"].append(b)
        if st in ("done", "dropped"):
            if start <= b["closed"] <= end:
                out["closed"].append(b)
        elif b["ai"] or (b["remind_on"] and b["remind_on"] > end):
            out["scheduled"].append(b)
        elif st == "waiting":
            out["waiting"].append(b)
        else:
            out["pending"].append(b)
    return out


# ---------------------------------------------------------------- 给模型的材料
def day_material(day, ed):
    d = dt.date.fromisoformat(day)
    lines = [f"【{md(day)} 周{WEEK[d.weekday()]}】{tidy(ed.get('headline'))}"]
    ths = [t for t in ed.get("threads") or [] if isinstance(t, dict) and t.get("id") != "T0" and tidy(t.get("title"))]
    for lv, label in (("main", "主要的事"), ("minor", "次要的事")):
        rows = []
        for t in ths:
            if t.get("level") != lv:
                continue
            who = tidy(t.get("who")).replace("；", "、")
            row = f"- {tidy(t['title'])}（{tidy(t.get('time'))}{'，和' + who if who else ''}）：{tidy(t.get('result'))}"
            if lv == "main" and tidy(t.get("summary")):
                row += f" {tidy(t['summary'])}"
            rows.append(row)
        if rows:
            lines += [f"{label}："] + rows
    routine = [tidy(t["title"]) for t in ths if t.get("level") == "routine"]
    if routine:
        lines.append("每天固定的事：" + "、".join(routine))
    for key, label in (("decisions", "放出的决定"), ("todos", "放出的待办")):
        rows = []
        for x in ed.get(key) or []:
            if not isinstance(x, dict) or not x.get("show") or not tidy(x.get("text")):
                continue
            if key == "decisions":
                rows.append(f"- [{tidy(x.get('status')) or '定了'}] {tidy(x['text'])}" + (f"（和{tidy(x['with'])}）" if tidy(x.get("with")) else ""))
            else:
                who = tidy(x.get("who"))
                rows.append(f"- [{tidy(x.get('kind')) or '待办'}] " + (f"{who}：" if who and who != "本人" else "") + tidy(x["text"])
                            + (f"（{tidy(x['when'])}）" if tidy(x.get("when")) else ""))
        if rows:
            lines += [f"{label}："] + rows
    return "\n".join(lines)


def ledger_lines(items, with_closed=False):
    if not items:
        return ["（没有）"]
    out = []
    for b in items:
        bits = [b["id"], b["who"] or "本人", b["text"], f"{md(b['since'])} 起"]
        if b["remind_on"]:
            bits.append(f"提醒日 {md(b['remind_on'])}")
        if with_closed and b["closed"]:
            bits.append(("已办" if b["status"] == "done" else "不用做了") + f" {md(b['closed'])}")
        if b["ai"]:
            bits.append("AI 代办")
        if b["note"]:
            bits.append(f"最近动静：{b['note']}")
        out.append("- " + "｜".join(bits))
    return out


def build_material(start, end, eds, lv, people_rows):
    miss = [d for d in days_ending(end) if d not in eds]
    head = (f"这一周 {start} 至 {end} 共 7 天；有整理结果的天：{'、'.join(md(d) for d in sorted(eds))}"
            + (f"；没有整理结果的天（没记录或没整理，不是没发生事）：{'、'.join(md(d) for d in miss)}" if miss else ""))
    parts = [head, "## 每天的结论（从早到晚）", "\n\n".join(day_material(d, eds[d]) for d in sorted(eds))]
    parts += ["## 待办账本（截至 " + end + "）",
              "这周新开的：", *ledger_lines(lv["new"]),
              "这周办完或不用做了的（不要再列成还挂着）：", *ledger_lines(lv["closed"], True),
              "还挂着、要本人处理的：", *ledger_lines(lv["pending"]),
              "在等别人的：", *ledger_lines(lv["waiting"]),
              "已安排好、现在不用本人处理的（AI 代办、提醒日没到）：", *ledger_lines(lv["scheduled"])]
    parts += ["## 这周出现的人（脚本数的：在几天里、哪几件事里出现；不含电脑 AI、群）",
              "\n".join(f"- {r['who']}：{r['days']} 天；{'、'.join(r['titles'])}" for r in people_rows[:20]) or "（没有）"]
    return "\n".join(parts)


def build_prompt(start, end, material, ppl):
    body = prconfig.fill_owner(open(PROMPT, encoding="utf-8").read())
    for k, v in (("start", start), ("end", end)):
        body = body.replace("{" + k + "}", v)
    cards = "\n".join(f"- {p['name']}" + (f"（{p['role']}）" if p.get("role") else "") for p in ppl.cards)
    wk = WEEK[dt.date.fromisoformat(end).weekday()]
    return (f"本人的人物卡（谁是谁的线索）：\n{cards or '（没有）'}\n\n截止日 {end}（周{wk}）；「下周」指 {end} 之后的七天。\n\n"
            + body + "\n\n===== 材料 =====\n" + material)


# ---------------------------------------------------------------- 调模型、规整
def ask(prompt, cwd):
    """调一次；出错、JSON 不合法各重试一次。返回 (dict, 汇总用量)。每次调用记一行 _weekly/runs.jsonl。"""
    import understand as U
    os.makedirs(cwd, exist_ok=True)
    tot = {"cost": 0.0, "calls": 0, "seconds": 0.0, "input_tokens": 0, "output_tokens": 0}
    extra = ""
    for _ in range(3):
        res = llm.run("weekly", prompt + extra, cwd=cwd)
        tot["calls"] += 1
        for k in ("cost", "seconds", "input_tokens", "output_tokens"):
            tot[k] += res.get(k) or 0
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "step": "weekly", "model": res["model"], "effort": res["effort"], "ok": res["ok"], "seconds": res["seconds"],
               "cost": res["cost"], "input_tokens": res["input_tokens"], "output_tokens": res["output_tokens"], "prompt_chars": len(prompt), "error": res["error"]}
        with open(os.path.join(cwd, "runs.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        if not res["ok"]:
            log(f"  weekly 出错：{res['error'][:160]}")
            time.sleep(15)
            continue
        try:
            return U.extract_json(res["result"]), tot
        except ValueError as e:
            log(f"  weekly 输出不是合法 JSON：{str(e)[:120]}")
            extra = f"\n\n（上一次你的回答不是合法 JSON：{e}。这次只回一个 JSON 对象，不要代码块，不要别的文字。）"
    raise RuntimeError("weekly 调用失败（出错或两次都没给出合法 JSON）")


def _s(x):
    return tidy(x)


def _day(x):
    """MM-DD；模型给了 YYYY-MM-DD 就去掉年；别的写法原样留下。"""
    s = _s(x)
    return s[5:] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else s


def norm_weekly(raw):
    """规整模型输出：键补齐、类型对、空条目去掉、超过上限的截到上限（按条，不截句子）。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {"summary": _s(raw.get("summary"))}
    for k in LIST_KEYS:
        rows = [x for x in (raw.get(k) if isinstance(raw.get(k), list) else []) if isinstance(x, dict)]
        keep = []
        for x in rows:
            if k == "decided":
                r = {"text": _s(x.get("text")), "day": _day(x.get("day")), "with": _s(x.get("with"))}
            elif k == "progress":
                r = {"title": _s(x.get("title")), "text": _s(x.get("text")), "state": _s(x.get("state")),
                     "days": [_day(d) for d in (x.get("days") if isinstance(x.get("days"), list) else []) if _s(d)]}
                if not r["text"]:
                    continue
            elif k == "pending":
                r = {"text": _s(x.get("text")), "since": _day(x.get("since")), "ledger_id": _s(x.get("ledger_id"))}
            elif k == "waiting":
                r = {"text": _s(x.get("text")), "who": _s(x.get("who")), "since": _day(x.get("since")), "ledger_id": _s(x.get("ledger_id"))}
            elif k == "people":
                r = {"who": _s(x.get("who")), "why": _s(x.get("why")), "days": x.get("days") if isinstance(x.get("days"), int) else 0}
                if not r["who"] or not r["why"]:
                    continue
            else:
                r = {"text": _s(x.get("text")), "when": _s(x.get("when"))}
            if k not in ("progress", "people") and not r["text"]:
                continue
            keep.append(r)
        out[k] = keep[:LIMITS[k]]
    return out


def fix_people_days(doc, people_rows):
    """people 板块的天数以脚本数的为准（模型只管写「为了什么事」）。"""
    real = {r["who"]: r["days"] for r in people_rows}
    for r in doc["people"]:
        if r["who"] in real:
            r["days"] = real[r["who"]]
    return doc


def truncated(doc):
    """哪些文字以「…」结尾（被截断的迹象；本人 10-16 要的是完整的话）。"""
    bad = []
    for k in ("summary", *LIST_KEYS):
        rows = [{"text": doc["summary"]}] if k == "summary" else doc[k]
        for r in rows:
            for f, v in r.items():
                if isinstance(v, str) and v.endswith(("…", "...")):
                    bad.append(f"{k}.{f}")
    return bad


# ---------------------------------------------------------------- 存盘、渲染
def render_md(doc):
    """周报 / 最近 7 天 → Markdown（给人和别的会话读）。"""
    kind = "周报" if doc.get("kind") == "weekly" else "最近 7 天"
    title = f"{doc['iso']} {kind}" if doc.get("iso") else kind
    L_ = [f"# {title}（{doc['start']} 至 {doc['end']}）", "", doc["summary"], ""]

    def sec(name, rows):
        if rows:
            L_.append(f"## {name}")
            L_.extend(rows)
            L_.append("")

    sec("这周定了什么", [f"- {x['day']} {x['text']}" + (f"（和{x['with']}）" if x["with"] else "") for x in doc["decided"]])
    sec("各件事的进展", [f"- **{x['title']}**" + (f"［{x['state']}］" if x["state"] else "") + f"：{x['text']}" for x in doc["progress"]])
    sec("还挂着，要你处理", [f"- {x['text']}" + (f"（{x['since']} 起）" if x["since"] else "") for x in doc["pending"]])
    sec("在等别人", [f"- {x['who'] + '：' if x['who'] else ''}{x['text']}" + (f"（{x['since']} 起）" if x["since"] else "") for x in doc["waiting"]])
    sec("往来多的人", [f"- {x['who']}（{x['days']} 天）：{x['why']}" if x["days"] else f"- {x['who']}：{x['why']}" for x in doc["people"]])
    sec("下周要留意", [f"- {x['when'] + ' ' if x['when'] else ''}{x['text']}" for x in doc["ahead"]])
    sec("建议建声纹", [f"- {x['text']}（{'、'.join(md(d) for d in x['day_list'])}）" for x in doc.get("voiceprint_suggest") or []])
    return "\n".join(L_).rstrip() + "\n"


def save(doc, base=None):
    """rolling.json 每晚覆盖；end 是周日时另存周报 <ISO 年-W周>.json 和 .md。返回写了哪些文件。"""
    wd = weekly_dir(base)
    wrote = []
    core.save_json(os.path.join(wd, "rolling.json"), doc, indent=1)
    wrote.append(os.path.join(wd, "rolling.json"))
    if dt.date.fromisoformat(doc["end"]).weekday() == 6:
        wk = dict(doc, kind="weekly", iso=iso_label(doc["end"]))
        p = os.path.join(wd, wk["iso"])
        core.save_json(p + ".json", wk, indent=1)
        with open(p + ".md", "w", encoding="utf-8") as f:
            f.write(render_md(wk))
        wrote += [p + ".json", p + ".md"]
    return wrote


def rebuild_index():
    """重出总览页：只读 events/*.json 现成的数据，不重建任何一天。"""
    from tl import view
    return view.write_index()


# ---------------------------------------------------------------- 主流程
def collect(end, base=None, ledger=None, ppl=None):
    """收集材料：返回 dict（start、eds、ledger_view、people_rows、suggest、material）。纯读，不调模型。"""
    base = base or R.root()
    ppl = ppl or load_people()
    days = days_ending(end)
    eds = load_days(base, days)
    lv = ledger_view(ledger if ledger is not None else L.load(), days[0], end)
    rows = week_people(eds, ppl)
    return {"start": days[0], "end": end, "eds": eds, "ledger_view": lv, "people_rows": rows, "suggest": voiceprint_suggest(base, end, ppl),
            "material": build_material(days[0], end, eds, lv, rows), "ppl": ppl}


def run(end, dry_run=False, show_prompt=False, ask_fn=None, base=None, ledger=None, ppl=None, index=True):
    """跑一次。返回 doc（dry_run 时返回 None）。ask_fn(prompt, cwd) -> (dict, 用量)，测试用假的。"""
    base = base or R.root()
    c = collect(end, base, ledger, ppl)
    if not c["eds"]:
        log(f"{c['start']} 至 {end} 没有任何一天的综合结果（05b_综合.json），不出周报")
        return None
    prompt = build_prompt(c["start"], end, c["material"], c["ppl"])
    log(f"周报 {c['start']} 至 {end}：有结果的天 {len(c['eds'])} 天；账本 新开 {len(c['ledger_view']['new'])}、办完 {len(c['ledger_view']['closed'])}、"
        f"挂着 {len(c['ledger_view']['pending'])}、在等 {len(c['ledger_view']['waiting'])}、已安排 {len(c['ledger_view']['scheduled'])}；提示词 {len(prompt)} 字")
    for s in c["suggest"]:
        log("  " + s["text"])
    if dry_run:
        if show_prompt:
            print(prompt)
        log("--dry-run：不调模型，不写任何文件")
        return None
    cwd = weekly_dir(base)
    raw, tot = (ask_fn or ask)(prompt, cwd)
    doc = fix_people_days(norm_weekly(raw), c["people_rows"])
    bad = truncated(doc)
    if bad:
        log("  ⚠️ 这些字段以「…」结尾（可能被截断）：" + "、".join(bad))
    doc.update(version=1, kind="rolling", start=c["start"], end=end, days_with_data=sorted(c["eds"]), generated=time.strftime("%Y-%m-%dT%H:%M:%S"),
               voiceprint_suggest=c["suggest"],
               _meta={"model": llm.step_cfg("weekly").get("model"), "cost": round(tot.get("cost") or 0, 4), "seconds": round(tot.get("seconds") or 0, 1),
                      "calls": tot.get("calls"), "prompt_chars": len(prompt), "truncated": bad,
                      "ledger": {k: len(v) for k, v in c["ledger_view"].items()}})
    wrote = save(doc, base)
    log("写了 " + "、".join(wrote))
    if index:
        try:
            log(f"总览页已重出：{rebuild_index()}")
        except Exception as e:  # noqa: BLE001  rolling.json 已经存了，下次任何一次重出总览页都会带上
            log(f"⚠️ 总览页没重出（{type(e).__name__}: {e}），rolling.json 已存，下次重出页面时会带上")
    return doc


def main():
    ap = argparse.ArgumentParser(description="总览页「最近 7 天」和每周周报")
    ap.add_argument("--end", help="截止日 YYYY-MM-DD（默认昨天）")
    ap.add_argument("--dry-run", action="store_true", help="不调模型、不写文件，只看收集到的材料")
    ap.add_argument("--show-prompt", action="store_true", help="配 --dry-run：把整份提示词打出来")
    a = ap.parse_args()
    end = a.end or (dt.date.today() - dt.timedelta(days=1)).isoformat()
    try:
        dt.date.fromisoformat(end)
    except ValueError:
        ap.error("--end 要是 YYYY-MM-DD")
    core.need_disk()
    try:
        doc = run(end, a.dry_run, a.show_prompt)
    except Exception as e:  # noqa: BLE001
        log(f"✗ weekly 失败：{type(e).__name__}: {str(e)[:300]}")
        return 1
    if doc:
        m = doc["_meta"]
        log(f"完成：花费 ${m['cost']}，{m['seconds']} 秒，{m['calls']} 次调用；总括：{doc['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
