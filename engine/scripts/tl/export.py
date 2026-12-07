"""export：时间线 JSON → 知识库里的 Markdown 段（整理结论放知识库，原始内容留外接盘）。
只放整理后的结论：一天怎么过的、核心事件、分小时、联系。不放通知和短信原文、不放长数字（卡号、身份证号、订单号）和验证码；手机号、邮箱可以写（本人 2026-10-21）。"""
import os
import re

from .link import REL

_MASK = re.compile(r"\d{7,}")
_PHONE = re.compile(r"(?:86)?1[3-9]\d{9}")         # 手机号不遮（本人 2026-10-21）：11 位整串数字原样留下，其余 7 位以上的长数字（卡号、身份证号、订单号）照旧换成「…」


def _clean(s):
    return _MASK.sub(lambda m: m.group(0) if _PHONE.fullmatch(m.group(0)) else "…", s or "").replace("\n", " ").strip()


def _todo_md(t):
    who = t.get("who") or ""
    bits = [f"**{_clean(t.get('text', ''))}**"]
    if who and who != "本人":
        bits.insert(0, f"{_clean(who)}：")
    tail = "；".join(x for x in (("时间 " + _clean(t["when"])) if t.get("when") and t["when"] != "未定" else "", ("出处 " + _clean(t["src"])) if t.get("src") else "") if x)
    return "- " + "".join(bits) + (f"（{tail}）" if tail else "")


def _gap_note(data):
    """录音、对话没拿到的时段：决定和待办可能漏。"""
    from .core import hhmm
    gs = [g for lane in ("录音", "对话") for g in data.get("gaps", {}).get(lane, []) if g["e"] - g["s"] >= 1800]
    if not gs:
        return ""
    spans = "、".join(sorted({f"{hhmm(g['s'])}–{hhmm(g['e'])}" for g in gs}))
    return f"（{spans} 的录音还没处理或没拿到，这些时段里的决定和待办可能还没记上）"


def top_lines(data):
    """决定和待办（最要紧的两块）的 markdown 行，知识库页和飞书推送都放在最前。"""
    out = []
    ds, ts = data.get("decisions") or [], data.get("todos") or []
    out += ["**决定**"] + ([f"- {_clean(d.get('text', ''))}" + (f"（{_clean(d.get('time', ''))}{'，' + _clean(d['with']) if d.get('with') else ''}）" if d.get("time") or d.get("with") else "") for d in ds]
                         or ["- 今天没有听出定下的事"])
    out += ["**待办和提醒**"] + ([_todo_md(t) for t in ts] or ["- 今天没有听出要做的事"])
    note = _gap_note(data)
    if note:
        out.append(note)
    return out


def wiki_md(data, html_path=""):
    by_id = {e["id"]: e for e in data["events"]}
    ds, ts = data.get("decisions") or [], data.get("todos") or []
    out = ["## 决定", ""] + ([f"- {_clean(d.get('text', ''))}" + (f"（{_clean(d.get('time', ''))}{'，' + _clean(d['with']) if d.get('with') else ''}）" if d.get("time") or d.get("with") else "") for d in ds]
                            or ["- 今天没有听出定下的事"]) + [""]
    out += ["## 待办和提醒", ""] + ([_todo_md(t) for t in ts] or ["- 今天没有听出要做的事"]) + [""]
    note = _gap_note(data)
    if note:
        out += [note, ""]
    out += ["## 一天串起来", ""]
    if data.get("story"):
        out += [_clean(data["story"]), ""]
    if data.get("core"):
        out += ["### 核心事件", ""]
        for c in data["core"]:
            out.append(f"- **{c.get('time', '')} {_clean(c.get('title', ''))}**：{_clean(c.get('summary', ''))}")
        out.append("")
    if data.get("hours"):
        out += ["### 分小时", ""]
        for h in sorted(data["hours"]):
            out.append(f"- {h} 点：{_clean(data['hours'][h])}")
        out.append("")
    def worth(l):  # 只挑有信息量的：规则里的几类，AI 的只要跨来源（不同泳道）或明确的因果，同一应用重复通知不要
        a, b = by_id[l["a"]], by_id[l["b"]]
        if l.get("by") == "AI":
            return a["lane"] != b["lane"] or l["rel"] == "导致" and a["title"].split("：")[0] != b["title"].split("：")[0]
        return l["rel"] in ("call2talk", "wx2talk", "note2app")
    gl = [(lane, g) for lane in ("位置", "手机", "录音", "对话", "微信") for g in data.get("gaps", {}).get(lane, []) if g["e"] - g["s"] >= 1800]
    if gl:
        out += ["### 没有数据的时段（不是没发生事）", ""]
        from .core import hhmm
        for lane, g in gl:
            out.append(f"- {lane}：{hhmm(g['s'])}–{hhmm(g['e'])}，{g['why']}")
        out.append("")
    unn = data.get("summary", {}).get("unnamed_places") or []
    if unn:
        out += ["### 还没命名的地方", ""] + [f"- {u['guess']}，停了 {u['minutes']} 分钟（坐标 {u['lat']},{u['lon']}）" for u in unn] + [""]
    shown = [l for l in data.get("links", []) if l["a"] in by_id and l["b"] in by_id and worth(l)]
    if shown:
        out += ["### 事件之间的联系", ""]
        for l in shown[:14]:
            a, b = by_id[l["a"]], by_id[l["b"]]
            out.append(f"- {_clean(a['title'])[:24]} →（{REL.get(l['rel'], l['rel'])}）{_clean(b['title'])[:24]}：{_clean(l.get('why', ''))}")
        out.append("")
    if html_path:
        out += [f"时间线网页（分小时泳道图、事件联系，只在 Mac 外接硬盘）：`{html_path}`", ""]
    return "\n".join(out)
