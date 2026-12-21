"""Normalized data models and helpers for the Daily Pilot Desktop-AI Mobile Mirror."""

from __future__ import annotations

import difflib
import re
import time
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

_PREVIEW_NOISE_RE = re.compile(r"[`*#_~>|]+")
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
    """Produce a concise, plain-text single-line preview for session rows."""
    if not text:
        return ""
    s = _XML_BLOCK_RE.sub(" ", str(text))
    s = _XML_SINGLE_RE.sub(" ", s)
    s = re.sub(r"```.*?```", " [代码块] ", s, flags=re.S)
    s = re.sub(r"!\[[^\]]*\]\([^)]+\)", "[图片]", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = _PREVIEW_NOISE_RE.sub(" ", s)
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
) -> dict[str, Any]:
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


def sort_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep native recency order with pinned items first (no task-triage reshuffling)."""
    return sorted(
        sessions,
        key=lambda s: (0 if s.get("pinned") else 1, -int(s.get("updated_ms") or 0)),
    )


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
