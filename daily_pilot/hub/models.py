"""Normalized data models and helpers for the Daily Pilot Desktop-AI Mobile Mirror."""

from __future__ import annotations

import difflib
import re
import time
import hashlib
from bisect import bisect_left, bisect_right
from typing import Any

# Normalized session statuses (kept clean for both live UI indicators and future event detection)
STATUS_WAITING_USER = "waiting_user"
STATUS_ERROR = "error"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_IDLE = "idle"

ATTENTION_STATUSES = {STATUS_WAITING_USER, STATUS_ERROR}

TOOL_LABELS: dict[str, str] = {
    "claude": "Claude",
    "antigravity": "Antigravity",
    "codex": "Codex",
    "gemini": "Gemini",
}

# What marks a text up, not what belongs to it: made_by_test.txt, C#, ~/dev, *.py and a > b stay as they are.
_MARKS_RE = re.compile(r"^[ \t]{0,40}(?:#{1,6}(?=[ \t])|>+|[*+](?=[ \t])|(?=[^\n]{0,400}$)\|?[ \t]*:?-{3,}[-:| \t]*$)|`+|(?<!/)\*\*+(?!/)|~~+", re.M)
_TABLE_ROW_RE = re.compile(r"^[ \t]*\|.*$", re.M)
_MULTI_WS_RE = re.compile(r"\s+")
_XML_BLOCK_RE = re.compile(
    r"<(?:system-reminder|local-command-caveat|environment_context|permissions instructions|collaboration_mode|AGENTS\.md instructions|heartbeat)[^>]*>.*?</[^>]+>",
    re.S | re.I,
)
_XML_SINGLE_RE = re.compile(r"</?(?:automation|heartbeat|system-reminder|decision|message)[^>]*>?", re.I)


def now_ms() -> int:
    return int(time.time() * 1000)


def _cap_text(val: Any, limit: int) -> str:
    if val is None:
        return ""
    s = str(val)
    if len(s) > limit:
        return s[:limit] + f"\n…（已省略 {len(s) - limit} 字）"
    return s


def unified_diff_text(old_text: str, new_text: str, file_path: str = "file", limit: int = 8000) -> str:
    """Build a compact unified diff suitable for mobile red/green inline rendering."""
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{file_path}" if file_path else "a/file",
            tofile=f"b/{file_path}" if file_path else "b/file",
            n=2,
            lineterm="",
        )
    )
    if not diff_lines:
        return ""
    return _cap_text("\n".join(diff_lines), limit)


def count_diff_stats(diff_text: str) -> tuple[int, int]:
    added = 0
    removed = 0
    for ln in (diff_text or "").splitlines():
        if ln.startswith("+++") or ln.startswith("---") or ln.startswith("@@"):
            continue
        if ln.startswith("+"):
            added += 1
        elif ln.startswith("-"):
            removed += 1
    return added, removed


def clean_preview(text: str, limit: int = 120) -> str:
    """One line of plain text: for the rows of the list and for what a notification says."""
    if not text:
        return ""
    s = _XML_BLOCK_RE.sub(" ", str(text))
    s = _XML_SINGLE_RE.sub(" ", s)
    s = re.sub(r"```.*?```", " [代码块] ", s, flags=re.S)
    s = re.sub(r"!\[[^\]]*\]\([^)]+\)", "[图片]", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = _TABLE_ROW_RE.sub(lambda m: m[0].replace("|", " "), _MARKS_RE.sub("", s))
    s = _MULTI_WS_RE.sub(" ", s).strip()
    if len(s) > limit:
        return s[: limit - 1].rstrip() + "…"
    return s


def make_session(
    *,
    tool: str,
    session_id: str,
    title: str,
    status: str = STATUS_IDLE,
    attention_reason: str = "",
    last_preview: str = "",
    updated_ms: int = 0,
    can_send: bool = True,
    send_mode: str = "desktop_ax",
    pinned: bool = False,
    subtitle: str = "",
    unread: bool = False,
    project: str = "",
    model: str = "",
    mode: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(session_id),
        "tool": tool,
        "tool_label": TOOL_LABELS.get(tool, tool),
        "title": (title or "").strip() or "未命名对话",
        "subtitle": subtitle,
        "project": (project or subtitle or "").strip(),
        "model": (model or "").strip(),
        "mode": (mode or "").strip(),
        "status": status,
        "attention": status in ATTENTION_STATUSES or unread,
        "attention_reason": attention_reason,
        "unread": bool(unread),
        "last_preview": clean_preview(last_preview),
        "updated_ms": int(updated_ms or 0),
        "can_send": bool(can_send),
        "send_mode": send_mode,
        "pinned": bool(pinned),
    }
    if extra:
        out.update(extra)
    return out


def make_message(
    *,
    seq: int,
    role: str,
    markdown: str,
    ts_ms: int = 0,
    steps: list[dict[str, Any]] | None = None,
    status: str = "done",
    tag: str = "",
    thinking: str = "",
    model: str = "",
    image_refs: list[str] | None = None,
    end: bool = False,
) -> dict[str, Any]:
    """end: with this it finished answering and stopped, by the app's own record. The phone never folds such a message."""
    out: dict[str, Any] = {
        "seq": int(seq),
        "role": role,  # user | assistant | system | error
        "markdown": markdown or "",
        "ts_ms": int(ts_ms or 0),
        "steps": steps or [],
        "status": status,
        "tag": tag,
    }
    if thinking:
        out["thinking"] = _cap_text(thinking.strip(), 8000)
    if model:
        out["model"] = str(model)
    if image_refs:
        out["image_refs"] = image_refs
    if end:
        out["end"] = True
    return out


def make_step(
    tool: str,
    summary: str,
    *,
    kind: str = "tool",
    detail: str = "",
    output: str = "",
    diff: str = "",
    exit_code: int | None = None,
    is_error: bool = False,
    file_path: str = "",
) -> dict[str, Any]:
    s = _MULTI_WS_RE.sub(" ", str(summary or "")).strip()
    if len(s) > 140:
        s = s[:139].rstrip() + "…"
    step: dict[str, Any] = {
        "tool": str(tool or "step")[:32],
        "kind": kind or "tool",
        "summary": s,
    }
    if detail:
        step["detail"] = _cap_text(detail, 4000)
    if output:
        step["output"] = _cap_text(output, 6000)
    if diff:
        capped_diff = _cap_text(diff, 8000)
        step["diff"] = capped_diff
        added, removed = count_diff_stats(capped_diff)
        step["added"] = added
        step["removed"] = removed
    if exit_code is not None:
        step["exit_code"] = int(exit_code)
    if is_error:
        step["is_error"] = True
    if file_path:
        step["file_path"] = str(file_path)[:300]
    return step


_CLAUDE_CODE = re.compile(r"claude-(?:(?P<a>[a-z]+)-(?P<v>\d+(?:-\d{1,2})?)|(?P<w>\d+(?:-\d{1,2})?)-(?P<b>[a-z]+))(?:-\d{6,8})?(?:-latest)?(?:\[1m\])?", re.I)


def model_name(raw: str) -> str:
    """The name a menu has for a model, out of the code in a record: claude-sonnet-5-6[1m] is Sonnet 5.6."""
    m = _CLAUDE_CODE.fullmatch(str(raw or "").strip())
    return f"{(m['a'] or m['b']).capitalize()} {(m['v'] or m['w']).replace('-', '.')}" if m else str(raw or "").strip()


def sort_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep native recency order with pinned items first (no task-triage reshuffling)."""
    return sorted(
        sessions,
        key=lambda s: (0 if s.get("pinned") else 1, -int(s.get("updated_ms") or 0)),
    )


def slice_messages(
    messages: list[dict[str, Any]],
    *,
    limit: int = 40,
    after_seq: int = 0,
    from_seq: int = 0,
    before_seq: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Slice messages consistently supporting after_seq (>), from_seq (>=), before_seq (<), and tail limit."""
    total = len(messages)
    meta: dict[str, Any] = {
        "total_messages": total,
        "incremental": False,
        "has_more": False,
        "first_seq": int(messages[0]["seq"]) if messages else 0,
        "last_seq": int(messages[-1]["seq"]) if messages else 0,
    }
    # Adapters emit ascending sequence numbers. Gaps are valid, so search by
    # sequence rather than treating a sequence number as a list offset.
    def seq_of(message: dict[str, Any]) -> int:
        return int(message.get("seq") or 0)

    if before_seq > 0:
        end = bisect_left(messages, before_seq, key=seq_of)
        lim = limit if limit > 0 else 30
        sliced = messages[max(0, end - lim):end]
        meta["has_more"] = end > lim
        meta["before_seq"] = int(before_seq)
    elif from_seq > 0:
        sliced = messages[bisect_left(messages, from_seq, key=seq_of):]
        meta["incremental"] = True
        meta["from_seq"] = int(from_seq)
        meta["has_more"] = bool(sliced and messages and int(sliced[0].get("seq") or 0) > int(messages[0].get("seq") or 0))
    elif after_seq > 0:
        sliced = messages[bisect_right(messages, after_seq, key=seq_of):]
        meta["incremental"] = True
        meta["after_seq"] = int(after_seq)
        meta["has_more"] = bool(sliced and messages and int(sliced[0].get("seq") or 0) > int(messages[0].get("seq") or 0))
    else:
        lim = limit if limit > 0 else total
        sliced = messages[-lim:] if lim > 0 else []
        meta["has_more"] = total > len(sliced)
    if sliced:
        meta["first_seq"] = int(sliced[0].get("seq") or 0)
        meta["last_seq"] = int(sliced[-1].get("seq") or 0)
    else:
        meta["first_seq"] = 0
    return sliced, meta


def message_key(message: dict[str, Any]) -> str:
    """Short fingerprint of what a message says. The phone sends one back so both sides know they mean the same list."""
    raw = f"{message.get('role')}\0{message.get('markdown')}".encode("utf-8", "replace")
    return hashlib.blake2s(raw, digest_size=4).hexdigest()


def compact_messages(messages: list[dict[str, Any]], *, keep_full_tail: int = 1) -> list[dict[str, Any]]:
    """Strip heavy step bodies and long historical thinking except for the latest N active messages."""
    if not messages:
        return []
    n = len(messages)
    cutoff = max(0, n - max(0, int(keep_full_tail)))
    out: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx >= cutoff:
            out.append(msg)
            continue
        steps = msg.get("steps") or []
        thinking = str(msg.get("thinking") or "")
        need_strip_steps = any(
            isinstance(st, dict) and (st.get("detail") or st.get("output") or st.get("diff"))
            for st in steps
        )
        need_strip_thinking = len(thinking) > 600
        if not need_strip_steps and not need_strip_thinking:
            out.append(msg)
            continue
        m_copy = dict(msg)
        if need_strip_steps:
            c_steps: list[dict[str, Any]] = []
            for st in steps:
                if not isinstance(st, dict):
                    continue
                if st.get("detail") or st.get("output") or st.get("diff"):
                    sc = {
                        k: v
                        for k, v in st.items()
                        if k not in ("detail", "output", "diff")
                    }
                    sc["has_body"] = True
                    sc["lazy"] = True
                    c_steps.append(sc)
                else:
                    c_steps.append(st)
            m_copy["steps"] = c_steps
        if need_strip_thinking:
            m_copy["thinking"] = thinking[:400].rstrip() + "…"
            m_copy["thinking_lazy"] = True
            m_copy["thinking_len"] = len(thinking)
        out.append(m_copy)
    return out


def iso_to_ms(value: str | int | float | None) -> int:
    """Best-effort parse of ISO-8601 string or epoch seconds/millis into epoch ms."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        v = float(value)
        if v <= 0:
            return 0
        return int(v if v > 1e12 else v * 1000)
    s = str(value).strip()
    if not s:
        return 0
    try:
        num = float(s)
        return int(num if num > 1e12 else num * 1000)
    except ValueError:
        pass
    import datetime as dt

    s_norm = s.replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(s_norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return int(parsed.timestamp() * 1000)
    except ValueError:
        return 0
