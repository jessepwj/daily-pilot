"""Checking a day's comic against the day's material before it is drawn.

The comic is written by the user's AI assistant, and it is what people actually read, put on posters and show to
others. Real days showed the same slips again and again: a line put in the wrong person's mouth, a "quote" nobody
said, a time that never happened, a phone number on a poster. The program cannot tell how a sentence should have
been written, but it can tell when a quote, a speaker or a time has no footing in the material, and it can keep
numbers off the page. So it only ever removes (a line of dialogue, a time) or masks (a number); it never rewrites.

`check_story(payload, material)` returns the copy of the payload the comic is drawn from, plus a list of what was
changed and why. The day's own record in the vault (timeline, to-dos, decisions) keeps the original wording.
"""

from __future__ import annotations

import copy
import re
from typing import Any

# Numbers that must never reach a picture. Dates (2026-12-04, 20261204), times and amounts are not among them.
_MASKS = [
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),                 # ID card
    re.compile(r"(?<!\d)\d{4}(?:[ \-]\d{4}){2,4}(?!\d)"),     # card number written in groups of four
    re.compile(r"(?<!\d)1[3-9]\d(?:[ \-]?\d{4}){2}(?!\d)"),   # mobile number, written together or in groups
    re.compile(r"(?<!\d)0\d{2,3}-\d{3,4}-?\d{4}(?!\d)"),      # landline
    re.compile(r"(?<!\d)\d{12,}(?!\d)"),                      # twelve digits or more: card, order or account numbers
]
_CODE_NEAR = re.compile(r"((?:验证码|校验码|动态码|提取码|密码|口令)[^\d\n]{0,8})\d{4,8}")
_MASK_TEXT = "（号码略）"
# Keys whose values are labels, not text a person reads
_NOT_TEXT = {"date", "theme", "scene", "time", "who", "id", "mood_key", "href"}

_PUNCT = re.compile(r"[\s\"'“”‘’「」『』《》【】\[\]（）()，,。.！!？?：:；;、…—\-~～·/|]+")
_TIME = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")
_FILE_TIME = re.compile(r"_\d{8}_(\d{2})(\d{2})\d{2}")          # rec_20261205_115640 → 11:56
TIME_SLACK_MIN = 10
SHORT_QUOTE = 6
SELF_WORDS = {"我", "本人", "本方", "自己", "你"}
OTHER_SIDE = {"对方"}
# Labels that come before a colon but are not a person
_NOT_PEOPLE = {"原话", "出处", "备注", "依据", "结果", "待办", "决定", "标题", "内容", "例如", "比如", "时间", "地点",
               "说明", "提示", "命令", "建议", "注意", "摘要", "转写", "通知"}


def _norm(s: Any) -> str:
    return _PUNCT.sub("", str(s or ""))


def mask_numbers(text: str) -> str:
    for rx in _MASKS:
        text = rx.sub(_MASK_TEXT, text)
    return _CODE_NEAR.sub(lambda m: m.group(1) + "（略）", text)


def _mask_tree(obj: Any, notes: list[dict[str, str]], where: str = "") -> Any:
    if isinstance(obj, dict):
        return {k: (v if k in _NOT_TEXT else _mask_tree(v, notes, f"{where}.{k}" if where else k)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_tree(v, notes, f"{where}[{i}]") for i, v in enumerate(obj)]
    if isinstance(obj, str):
        out = mask_numbers(obj)
        if out != obj:
            notes.append({"where": where, "action": "masked", "why": "号码不上连环画", "text": obj[:60]})
        return out
    return obj


_NAME = r"[^\s\[\]【】〔〕（）()：:，,。；;、/|「」*#>\-把给向对在从被让的了和跟与着过将到去来上下里中是有这那]{1,8}"
_CLOCK = r"(?:\s*\d{1,2}[:：]\d{2}(?:[:：]\d{2})?)?"
_ADVERB = r"(?:已经|已|只|都|先|又|还|就|也|再|才|便|立刻|马上|直接|随即|当场|然后|接着)?"
_VERB = rf"{_ADVERB}(?:说|回|答|问|发|喊|讲|叫|写)(?:了句|了|道|着)?"
_LAZY_NAME = _NAME + "?"                     # shortest name first, so 「他只问」 is 他 + 只问, not 他只 + 问
_IMMEDIATE_VERB = re.compile(rf"(对方|本人|{_LAZY_NAME}){_CLOCK}\s*{_VERB}\s*$")     # 「本人说」「本人 17:44 已回」「对方说」
_IMMEDIATE_COLON = re.compile(rf"(对方|本人|{_LAZY_NAME})(?:（[^）]*）)?\s*[：:]\s*$")
_PRONOUNS = {"他", "她", "他们", "她们", "对面", "那边"}      # in a day written about the user (本人), "he/she" is someone else
_REPLY_TO = re.compile(r"^(?:回绝|回复|答复|拒绝)\S")        # 「09:40 回绝啊哦：」 in a written-up day: the user answering 啊哦
_CHAT_LINE = re.compile(r"^\s*[-*]\s*\[\d{1,2}[:：]\d{2}")    # 「- [14:02] 名字：…」: a chat line names its writer, nothing to guess
_SELF_TO = re.compile(rf"^(?:本人|我)(?:对|向|跟|给|和)(\S{{1,8}}?){_VERB}$")   # 「本人对何齐说」「我跟他说」
_SELF_ANSWERS = re.compile(r"^(?:本人|我)(?:回复|答复|告诉|回|问)(\S{1,8})$")
_HEARD = re.compile(r"说|回|问|答|讲|听|看|收|告|转|念|喊|叫|读")   # someone else speaking, heard or passed on
_CLAUSE_HEAD = re.compile(r"^[\s\-*>]*(?:\[[^\]]*\]\s*)?(?:\d{1,2}[:：]\d{2}(?:\s*[–\-~]\s*\d{1,2}[:：]\d{2})?\s*)?\**")
_LINE_LABEL = re.compile(
    rf"^\s*(?:[-*]\s*)?(?:\[[^\]]*\]\s*)?(?:\d{{1,2}}[:：]\d{{2}}(?:\s*[–\-~]\s*\d{{1,2}}[:：]\d{{2}})?\s*)?\**({_NAME})\**(?:（[^）]*）)?\s*[：:]")
_SIDE_TAG = re.compile(r"\[(本人|本方|我|对方)\]")


def _label(name: str) -> str:
    if name in _NOT_PEOPLE or name.isdigit():
        return ""
    if name in SELF_WORDS or name.endswith("本人"):
        return "self"
    if name in OTHER_SIDE or name in _PRONOUNS:
        return "other"
    for mine in ("我的", "我"):                  # 「我妈说」「我的老板：」: the person is 妈 / 老板 (matched against 妈妈 / 老板)
        if name.startswith(mine) and len(name) > len(mine) and not name.startswith("我们"):
            return name[len(mine):]
    return name


def _speaker(line: str, at: int) -> str:
    """Who the material says is talking, for words that start at `at` in `line`.
    "self", "other" (someone else, name unknown), a name, or "" when the material does not say.
    First what stands right before the words (「何齐：…」「本人回…」), then how the line itself is labelled
    (a chat line「[14:02] 李姐：…」, a call transcript line「[对方] …」)."""
    q = line.rfind("「", 0, at)          # words taken from the middle of a quote: who said the quote
    if q >= 0 and line.find("」", q, at) == -1:
        at = q
    before = line[:at].rstrip("「『\"“ ")
    # the clause the words belong to, without the list mark, time and bold: 「本人批准阶段 A 发布」「回绝啊哦」「何齐」
    clause = _CLAUSE_HEAD.sub("", re.split(r"[，,。；;！!？?]", before)[-1]).rstrip("：: ")
    diary = not _CHAT_LINE.match(line)
    m = _SELF_TO.match(clause)
    if diary and m and not _HEARD.search(m.group(1)):
        return "self"                                   # 「本人对何齐说」「我跟他说」: the user speaking to someone
    m = _SELF_ANSWERS.match(clause)
    if diary and m and not _HEARD.search(m.group(1)):
        return "self"                                   # 「本人回何齐：」「本人问刘华生：」; not 「本人回头听李姐说」
    for rx in (_IMMEDIATE_VERB, _IMMEDIATE_COLON):
        m = rx.search(before[-20:])
        if m:
            who = _label(m.group(1))
            if diary and who and who not in ("self", "other"):
                if (rx is _IMMEDIATE_COLON and clause.startswith("本人") and not m.group(1).startswith("本人")
                        and not _HEARD.search(clause[2:])):
                    return "self"                       # 「本人批准阶段 A 发布：」; not 「本人听到李姐说：」
                if clause.startswith(m.group(1)) and _REPLY_TO.match(m.group(1)):
                    return "self"                       # 「回绝啊哦：」 has no subject: the user answering 啊哦
            if who:
                return who
    tags = list(_SIDE_TAG.finditer(line, 0, at))     # a call transcript: the nearest [本人] / [对方] before the words
    if tags:
        return "other" if tags[-1].group(1) == "对方" else "self"
    m = _LINE_LABEL.match(line)
    if m and m.end() <= at:
        return _label(m.group(1))
    return ""


def _quote_sources(say: str, lines: list[str]) -> list[str] | None:
    """Speakers of every place the material has these words, or None when it has them nowhere.
    Long quotes may be any stretch of at least SHORT_QUOTE characters; a short one must be a whole utterance."""
    n = _norm(say)
    if not n:
        return None
    found: list[str] = []
    for line in lines:
        if len(n) >= SHORT_QUOTE:
            if n not in _norm(line):
                continue
        else:
            # a short line must be whole utterances: one piece between punctuation, or a few in a row (「好的，收到」)
            if n not in _norm(line):
                continue
            parts = [_norm(p) for p in re.split(r"[，,。.！!？?；;：:「」『』\[\]【】/|…\n]+", line)]
            if not _whole_run(parts, n):
                continue
        # where in the raw line the words start: the first raw position whose normalised prefix reaches them
        raw_at = _raw_index(line, n)
        found.append(_speaker(line, raw_at) if raw_at >= 0 else "")
    return found or None


def _whole_run(parts: list[str], n: str) -> bool:
    """`n` is one piece, or a few pieces in a row, of `parts` (pieces of a line between punctuation)."""
    for i in range(len(parts)):
        acc = ""
        for p in parts[i:]:
            acc += p
            if len(acc) >= len(n):
                if acc == n:
                    return True
                break
    return False


def _raw_index(line: str, n: str) -> int:
    first = n[0]
    for i, ch in enumerate(line):
        if ch == first and _norm(line[i:]).startswith(n):
            return i
    return -1


def _who_ok(who: str, speakers: list[str]) -> bool:
    """False only when the material clearly says someone else said it."""
    who = re.sub(r"[（(][^）)]*[）)]", "", str(who or "")).strip()
    known = [s for s in speakers if s]
    if not known:
        return True
    if who in SELF_WORDS:      # put in the user's mouth: the material must not have only other people saying it
        return any(s == "self" for s in known)
    others = [s for s in known if s != "self"]
    if not others:             # put in someone else's mouth, but the material says the user said it
        return False
    return any(s == "other" or s == who or who in s or s in who for s in others)


def _minutes(t: str) -> int | None:
    m = _TIME.fullmatch(t.strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _material_minutes(material: str) -> list[int]:
    out = [int(h) * 60 + int(m) for h, m in _TIME.findall(material)]
    out += [int(h) * 60 + int(m) for h, m in _FILE_TIME.findall(material) if int(h) < 24 and int(m) < 60]
    return out


def check_story(payload: dict[str, Any], material: str) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The copy of `payload` the comic is drawn from, and what was changed. `material` is the day's material
    (the `record pack` Markdown). Without material only numbers are masked."""
    notes: list[dict[str, str]] = []
    out = copy.deepcopy(payload)
    story = out.get("story")
    if isinstance(story, dict) and material.strip():
        lines = material.splitlines()
        minutes = _material_minutes(material)
        panels = story.get("panels") if isinstance(story.get("panels"), list) else []
        for i, p in enumerate(panels):
            if not isinstance(p, dict):
                continue
            where = f"第 {i + 1} 格"
            say, who = str(p.get("say") or "").strip(), str(p.get("who") or "").strip()
            if say:
                speakers = _quote_sources(say, lines)
                why = ""
                if speakers is None:
                    why = "素材里找不到这句原话"
                elif not who:
                    why = "没写是谁说的"
                elif not _who_ok(who, speakers):
                    why = "素材里这句话不是这个人说的"
                if why:
                    notes.append({"where": f"{where}对白", "action": "removed", "why": why, "text": f"{who or '？'}：{say[:40]}"})
                    p["say"], p["who"] = "", ""
            t = str(p.get("time") or "").strip()
            if t:
                at = _minutes(t)
                if at is None or not any(abs(at - x) <= TIME_SLACK_MIN for x in minutes):
                    notes.append({"where": f"{where}时刻", "action": "removed", "why": "素材里没有这个时刻", "text": t})
                    p["time"] = ""
    out = _mask_tree(out, notes)
    return out, notes


def checks_md(notes: list[dict[str, str]]) -> str:
    """One line per change, for the organizer's report and the publish result."""
    return "\n".join(f"- {n['where']}：{'删掉了' if n['action'] == 'removed' else '抹掉了号码'}（{n['why']}）{n['text']}" for n in notes)
