"""Lightweight voice-keyword command scanner & cross-round state tracker.

Shared by both Daily Pilot simple tier (`daily_pilot/record/packer.py`, `publisher.py`)
and full tier (`engine/scripts/skel/voice_cmd.py`, `material.py`, `quick.py`).
Pure Python standard library, zero third-party dependencies.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

# Common Chinese homophone / ASR confusion groups (kept small, fast, stdlib-only).
# Characters inside the same group are treated as near-homophones when fuzzy-matching triggers.
_HOMOPHONE_GROUPS = (
    "助住注主朱柱驻",
    "理里礼丽力历立李",
    "派拍排牌徘",
    "活货话火和伙获",
    "任认人仁韧",
    "务物误无舞五武",
    "指只纸止旨志制",
    "令另灵领凌零铃",
    "小晓效笑肖校",
    "航行杭夯",
    "口扣叩",
    "记计纪既寄季继",
    "执直值职知",
    "行形型醒兴",
    "帮邦榜傍",
    "做作坐座",
    "查察茶插",
    "开凯楷",
    "发法罚",
    "有友又右游油",
    "个哥各格",
    "想响享向像项",
    "点典电店",
    "子字自资",
    "一已以义意",
    "感敢赶干杆",
)

_CHAR_GROUP: dict[str, str] = {}
for _idx, _grp in enumerate(_HOMOPHONE_GROUPS):
    _tok = f"#{_idx:02d}"
    for _ch in _grp:
        _CHAR_GROUP[_ch] = _tok

_PUNCT_RE = re.compile(r"[\s，,。\.！？!?\-—、；;：:\"'“”‘’（）()【】\[\]《》<>·~`]+")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?\n])")
_DEFAULT_PRE_SEC = 60
_DEFAULT_POST_SEC = 240
_DEFAULT_SILENCE_GAP = 30
_MAX_SNIPPET_CHARS = 2400


def norm_text(text: str) -> str:
    """Strip punctuation & whitespace and lowercase for matching/fingerprinting."""
    return _PUNCT_RE.sub("", str(text or "")).lower()


def _phonetic_tokens(text: str) -> list[str]:
    return [_CHAR_GROUP.get(ch, ch) for ch in norm_text(text)]


def _char_diff(a: str, b: str) -> int:
    if len(a) != len(b):
        return 99
    return sum(1 for x, y in zip(a, b) if x != y)


def match_trigger(
    text: str,
    triggers: list[str] | tuple[str, ...],
    aliases: list[str] | tuple[str, ...] | None = None,
    *,
    fuzzy: bool = True,
) -> dict[str, str] | None:
    """Return match info `{trigger, matched, match_type}` if `text` hits any trigger/alias, else None.

    Match levels:
    1. `exact`: normalized substring match against `triggers`
    2. `alias`: normalized substring match against `aliases`
    3. `homophone`: same-length sliding window matches via homophone groups (for >=3-char triggers)
    4. `fuzzy`: same-length sliding window differs by at most 1 char (for >=4-char Chinese triggers, when `fuzzy=True`)
    """
    nt = norm_text(text)
    if not nt:
        return None
    clean_triggers = [(str(t).strip(), norm_text(t)) for t in (triggers or []) if norm_text(t)]
    if not clean_triggers:
        return None
    clean_aliases = [(str(a).strip(), norm_text(a)) for a in (aliases or []) if norm_text(a)]

    for raw, tn in clean_triggers:
        if tn in nt:
            return {"trigger": raw, "matched": raw, "match_type": "exact"}
    for raw, an in clean_aliases:
        if an in nt:
            return {"trigger": clean_triggers[0][0], "matched": raw, "match_type": "alias"}

    nt_tokens = _phonetic_tokens(nt)
    for raw, tn in clean_triggers:
        L = len(tn)
        if L < 3 or len(nt) < L:
            continue
        t_tokens = _phonetic_tokens(tn)
        for i in range(0, len(nt) - L + 1):
            win = nt[i : i + L]
            if nt_tokens[i : i + L] == t_tokens:
                return {"trigger": raw, "matched": win, "match_type": "homophone"}
        if fuzzy and L >= 4 and all("\u4e00" <= ch <= "\u9fff" for ch in tn):
            for i in range(0, len(nt) - L + 1):
                win = nt[i : i + L]
                if _char_diff(win, tn) <= 1:
                    return {"trigger": raw, "matched": win, "match_type": "fuzzy"}
    return None


def _hms(sec: float) -> str:
    s = max(0, int(round(float(sec))))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def _hm(sec: float) -> str:
    s = max(0, int(round(float(sec))))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}"


def make_cmd_id(day: str, bucket_label: str, hit_text: str) -> str:
    """Deterministic ID so repeated scans across quick / noon / night produce the same cmd_id."""
    md = str(day or "").replace("-", "")[-4:] or "0000"
    b = re.sub(r"[^0-9A-Za-z]", "", str(bucket_label or ""))[:4] or "0000"
    h = hashlib.sha1(f"{day}|{b}|{norm_text(hit_text)[:48]}".encode("utf-8")).hexdigest()[:4]
    return f"VC-{md}-{b}-{h}"


def scan_rows(
    rows: list[dict[str, Any]],
    day: str,
    triggers: list[str] | tuple[str, ...],
    aliases: list[str] | tuple[str, ...] | None = None,
    *,
    pre_sec: int = _DEFAULT_PRE_SEC,
    post_sec: int = _DEFAULT_POST_SEC,
    silence_gap: int = _DEFAULT_SILENCE_GAP,
    marks: list[dict[str, Any]] | None = None,
    tag_fn: Any = None,
    fuzzy: bool = True,
) -> list[dict[str, Any]]:
    """Scan timestamped transcript rows (full tier) for trigger hits and optional phone `voice_cmd_mark` events.

    Each row is expected to have `t` (start seconds from midnight), `e` (end seconds), `text`,
    and optional `who`, `score`, `media`, `drop`, `side`.
    """
    if not rows:
        return []
    usable = [r for r in rows if not r.get("drop") and str(r.get("text") or "").strip()]
    usable.sort(key=lambda r: float(r.get("t") or 0))
    if not usable:
        return []

    hits: list[tuple[int, dict[str, str]]] = []
    for idx, r in enumerate(usable):
        m = match_trigger(str(r.get("text") or ""), triggers, aliases, fuzzy=fuzzy)
        if m:
            hits.append((idx, m))

    # Optional future mobile real-time KWS/button marks (`voice_cmd_mark` events with `t` in seconds).
    for mk in marks or []:
        try:
            mt = float(mk.get("t"))
        except (TypeError, ValueError):
            continue
        nearest = min(range(len(usable)), key=lambda i: abs(float(usable[i].get("t") or 0) - mt))
        if abs(float(usable[nearest].get("t") or 0) - mt) <= 60:
            hits.append((nearest, {"trigger": str(mk.get("trigger") or "实时标记"), "matched": str(mk.get("trigger") or "mark"), "match_type": "mark"}))

    hits.sort(key=lambda p: p[0])
    candidates: list[dict[str, Any]] = []
    last_end_t = -1e9

    for idx, m in hits:
        hit_row = usable[idx]
        hit_t = float(hit_row.get("t") or 0)
        # If this hit falls inside the already-captured window of the previous candidate, skip duplicate window.
        if hit_t <= last_end_t:
            continue

        lo = max(0.0, hit_t - max(0, int(pre_sec)))
        hi = hit_t + max(30, int(post_sec))

        win_rows: list[dict[str, Any]] = []
        prev_e = hit_t
        for r in usable:
            rt = float(r.get("t") or 0)
            re_ = float(r.get("e") or rt)
            if rt < lo:
                continue
            if rt > hi:
                break
            if rt > hit_t + 15 and (rt - prev_e) > max(5, int(silence_gap)):
                break
            win_rows.append(r)
            if rt >= hit_t:
                prev_e = max(prev_e, re_)

        if not win_rows:
            win_rows = [hit_row]

        end_t = float(win_rows[-1].get("e") or win_rows[-1].get("t") or hit_t)
        last_end_t = end_t

        lines: list[str] = []
        total_chars = 0
        for r in win_rows:
            rt = float(r.get("t") or 0)
            txt = str(r.get("text") or "").strip()
            tag = tag_fn(r) if callable(tag_fn) else _default_row_tag(r)
            marker = " ◀命中" if r is hit_row else ""
            ln = f"{_hms(rt)} {tag} {txt}{marker}"
            if total_chars + len(ln) > _MAX_SNIPPET_CHARS and r is not hit_row and rt > hit_t + 20:
                lines.append("……（后续内容略）")
                break
            lines.append(ln)
            total_chars += len(ln) + 1

        bucket = f"{int(hit_t // 60) // 60:02d}{int(hit_t // 60) % 60:02d}"
        hit_text = str(hit_row.get("text") or "").strip()
        cmd_id = make_cmd_id(day, bucket, hit_text)
        candidates.append({
            "cmd_id": cmd_id,
            "day": day,
            "hit_sec": round(hit_t, 1),
            "start_sec": round(float(win_rows[0].get("t") or hit_t), 1),
            "end_sec": round(end_t, 1),
            "at": _hms(hit_t),
            "hm": _hm(hit_t),
            "trigger": m["trigger"],
            "matched": m["matched"],
            "match_type": m["match_type"],
            "hit_who": str(hit_row.get("who") or ""),
            "hit_score": hit_row.get("score"),
            "hit_media": bool(hit_row.get("media")),
            "hit_text": hit_text,
            "snippet": "\n".join(lines),
            "anchors": [],
            "state": "pending",
        })
    return candidates


def _default_row_tag(r: dict[str, Any]) -> str:
    bits = [str(r.get("who") or "未知")]
    if r.get("side"):
        bits.insert(0, str(r["side"]))
    if r.get("score") is not None:
        try:
            bits.append(f"本{float(r['score']):.2f}")
        except (TypeError, ValueError):
            pass
    if r.get("media"):
        bits.append("media")
    return "[" + "·".join(b for b in bits if b) + "]"


def scan_transcripts(
    transcripts: list[dict[str, Any]],
    day: str,
    triggers: list[str] | tuple[str, ...],
    aliases: list[str] | tuple[str, ...] | None = None,
    *,
    pre_sents: int = 3,
    post_sents: int = 16,
    max_chars: int = 1400,
    fuzzy: bool = True,
) -> list[dict[str, Any]]:
    """Scan file-based transcript dicts (simple tier) for trigger hits.

    Each item: `{file, source_kind, text, file_mtime (optional)}`.
    """
    if not transcripts or not triggers:
        return []
    candidates: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx_file, tr in enumerate(transcripts):
        raw_text = str(tr.get("text") or "").strip()
        if not raw_text:
            continue
        fname = str(tr.get("file") or f"rec-{idx_file + 1}")
        src_kind = str(tr.get("source_kind") or "rec")
        mtime = str(tr.get("file_mtime") or "")
        hm_hint = mtime[11:16] if len(mtime) >= 16 else ""
        if not hm_hint:
            m_t = re.search(r"(\d{2})(\d{2})\d{2}", fname)
            if m_t:
                hm_hint = f"{m_t.group(1)}:{m_t.group(2)}"

        sents = [s.strip() for s in _SENT_SPLIT_RE.split(raw_text) if s.strip()]
        if not sents:
            continue

        last_hi = -1
        for i, sent in enumerate(sents):
            if i <= last_hi:
                continue
            m = match_trigger(sent, triggers, aliases, fuzzy=fuzzy)
            if not m:
                continue
            lo = max(0, i - max(0, pre_sents))
            hi = min(len(sents), i + 1 + max(1, post_sents))
            chunk: list[str] = []
            used = 0
            for j in range(lo, hi):
                s_txt = sents[j]
                if used + len(s_txt) > max_chars and j > i + 1:
                    chunk.append("……（后续内容略）")
                    break
                prefix = "▶ " if j == i else "  "
                chunk.append(f"{prefix}{s_txt}")
                used += len(s_txt)
            last_hi = min(hi - 1, i + max(1, post_sents // 2))

            bucket = hm_hint.replace(":", "") or f"F{idx_file + 1:02d}{i % 10}"
            cmd_id = make_cmd_id(day, bucket, sent)
            if cmd_id in seen_ids:
                continue
            seen_ids.add(cmd_id)

            candidates.append({
                "cmd_id": cmd_id,
                "day": day,
                "file": fname,
                "source_kind": src_kind,
                "at": hm_hint or fname,
                "hm": hm_hint,
                "trigger": m["trigger"],
                "matched": m["matched"],
                "match_type": m["match_type"],
                "hit_text": sent,
                "snippet": "\n".join(chunk),
                "anchors": [],
                "state": "pending",
            })
    return candidates


# ---------------------------------------------------------------- Cross-round state (dedup & continuity)

def load_state(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("commands", {})
            return data
    except (OSError, ValueError):
        pass
    return {"schema": 1, "commands": {}}


def save_state(path: str | Path, state: dict[str, Any], keep_days: int = 30) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cmds = state.get("commands")
    if isinstance(cmds, dict) and keep_days > 0:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - keep_days * 86400))
        state["commands"] = {
            k: v for k, v in cmds.items()
            if not isinstance(v, dict) or not v.get("day") or str(v.get("day")) >= cutoff
        }
    state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def record_command(
    path: str | Path,
    cmd_id: str,
    *,
    day: str,
    status: str,
    by_round: str = "",
    todo_id: str = "",
    task: str = "",
    reason: str = "",
    quote: str = "",
    summary: str = "",
) -> dict[str, Any]:
    """Upsert a command's verdict/progress in the cross-round state file."""
    st = load_state(path)
    cmds = st.setdefault("commands", {})
    prev = dict(cmds.get(cmd_id) or {})
    prev.update({
        "cmd_id": cmd_id,
        "day": day or prev.get("day", ""),
        "status": status,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    if by_round:
        prev["by_round"] = by_round
    if todo_id:
        prev["todo_id"] = todo_id
    if task:
        prev["task"] = task
    if reason:
        prev["reason"] = reason
    if quote:
        prev["quote"] = quote
    if summary:
        prev["summary"] = summary
    cmds[cmd_id] = prev
    save_state(path, st)
    return prev


def annotate_candidates(
    candidates: list[dict[str, Any]],
    state: dict[str, Any] | None = None,
    ledger_items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Attach cross-round continuity info so later rounds know what earlier rounds already handled."""
    cmds = (state or {}).get("commands") if isinstance(state, dict) else {}
    cmds = cmds if isinstance(cmds, dict) else {}
    by_todo: dict[str, dict[str, Any]] = {}
    by_cmd: dict[str, dict[str, Any]] = {}
    for it in ledger_items or []:
        if not isinstance(it, dict):
            continue
        if it.get("id"):
            by_todo[str(it["id"])] = it
        vc = it.get("voice_cmd_id") or (it.get("action") or {}).get("cmd_id")
        if vc:
            by_cmd[str(vc)] = it

    out: list[dict[str, Any]] = []
    for raw in candidates:
        c = dict(raw)
        cid = c["cmd_id"]
        rec = cmds.get(cid) if isinstance(cmds.get(cid), dict) else None
        it = by_cmd.get(cid) or (by_todo.get(str(rec.get("todo_id") or "")) if rec else None)

        if it is not None:
            c["state"] = "handled"
            c["todo_id"] = str(it.get("id") or "")
            c["todo_status"] = str(it.get("status") or "")
            c["task"] = str(it.get("text") or (rec or {}).get("task") or "")
            c["by_round"] = str((rec or {}).get("by_round") or it.get("thread") or "")
            prep = it.get("prepared") if isinstance(it.get("prepared"), dict) else {}
            fail = it.get("agent_fail") if isinstance(it.get("agent_fail"), dict) else {}
            c["result_summary"] = str(prep.get("summary") or fail.get("note") or (rec or {}).get("summary") or "")
        elif rec is not None and rec.get("status") in ("accepted", "done", "ignored"):
            c["state"] = "ignored" if rec["status"] == "ignored" else "handled"
            c["todo_id"] = str(rec.get("todo_id") or "")
            c["task"] = str(rec.get("task") or "")
            c["by_round"] = str(rec.get("by_round") or "")
            c["reason"] = str(rec.get("reason") or "")
            c["result_summary"] = str(rec.get("summary") or "")
        else:
            c["state"] = "pending"
        out.append(c)
    return out


def render_section_md(candidates: list[dict[str, Any]], heading: str = "## 语音关键词指令（程序预扫）") -> list[str]:
    """Render annotated candidates into Markdown lines to inject at top of organizer materials."""
    if not candidates:
        return []
    pending = [c for c in candidates if c.get("state") == "pending"]
    handled = [c for c in candidates if c.get("state") != "pending"]

    lines = [heading]
    lines.append(
        "（以下是程序从录音转写中按关键词预扫出的片段。请结合全天上下文逐条判断：是否确实是用户本人正式派给 AI 的任务、"
        "或本人明确说要记下/展开整理的想法与灵感；排除视频外放/非本人/闲聊举例/讨论该功能本身或后续改口取消；"
        "纯想法/灵感按整理沉淀处理、不要盲目执行有风险的操作；已承接过的不要重复建待办，直接把进展或结果融进当天记录。）"
    )
    for c in pending:
        m_note = "" if c.get("match_type") == "exact" else f"（{c.get('match_type')} 命中「{c.get('matched')}」）"
        who_note = f"，说话人：{c['hit_who']}" if c.get("hit_who") else ""
        media_note = "，⚠️该句标记为媒体/外放" if c.get("hit_media") else ""
        lines.append(f"### [{c['cmd_id']}] {c.get('at', '')} 命中「{c.get('trigger', '')}」{m_note}{who_note}{media_note}（待裁决）")
        for anc in c.get("anchors") or []:
            lines.append(f"- 上下文锚点：{anc}")
        lines.append(str(c.get("snippet") or c.get("hit_text") or ""))
        lines.append("")

    if handled:
        lines.append("### 本日已处理过的语音关键词片段（请勿重复派发）")
        for c in handled:
            if c.get("state") == "ignored":
                why = f"（原因：{c['reason']}）" if c.get("reason") else ""
                by = f"由 {c['by_round']} " if c.get("by_round") else ""
                lines.append(f"- [{c['cmd_id']}] {c.get('at', '')}：{by}已判忽略{why}")
            else:
                tid = f"[{c['todo_id']}] " if c.get("todo_id") else ""
                st = {"open": "待办/进行中", "waiting": "等待中", "done": "已完成", "dropped": "已取消"}.get(c.get("todo_status") or "", "已承接")
                by = f"由 {c['by_round']} 承接，" if c.get("by_round") else ""
                res = f"；结果：{c['result_summary']}" if c.get("result_summary") else ""
                lines.append(f"- [{c['cmd_id']}] {c.get('at', '')}：{by}已记为 {tid}{c.get('task', '')}（{st}{res}）")
        lines.append("")
    return lines
