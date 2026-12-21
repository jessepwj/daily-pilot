"""Antigravity (com.google.antigravity) adapter with full thinking, tool outputs, and inline diffs."""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot.hub import ax_bridge

from daily_pilot.hub.models import (
    STATUS_DONE,
    STATUS_IDLE,
    STATUS_RUNNING,
    clean_preview,
    iso_to_ms,
    make_message,
    make_session,
    make_step,
    unified_diff_text,
)

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
_CTX_BLOCK_RE = re.compile(
    r"<(?:CONTEXT_SUMMARY|SYSTEM_MESSAGE|ADDITIONAL_METADATA)>.*?</(?:CONTEXT_SUMMARY|SYSTEM_MESSAGE|ADDITIONAL_METADATA)>",
    re.S,
)
_AGENTAPI_SYS_MSG_RE = re.compile(
    r"<SYSTEM_MESSAGE>\s*\[Message\]\s+timestamp=\S+\s+sender=system\s+priority=MESSAGE_PRIORITY_HIGH\s+content=(.*?)\n</SYSTEM_MESSAGE>\s*$",
    re.S,
)
_MOBILE_ATTACH_RE = re.compile(
    r"^\[手机附带图片，请直接用\s+read_file\s+查看以下本地图片文件：\s*\n(?:-\s*[^\n]+\n?)+\]\s*(.*)$",
    re.S,
)
_SYS_MSG_NOISE_PREFIXES = (
    "[Notice]",
    "Subagent ",
    "Background command ",
    "Task id ",
    "<voice_call_context>",
    "[plan review",
    "Plan mode is ",
)


def _extract_agentapi_user_text(raw: str) -> str:
    """Extract user-sent text delivered via agentapi send-message (stored as SYSTEM_MESSAGE)."""
    if not raw or "sender=system" not in raw or "MESSAGE_PRIORITY_HIGH" not in raw:
        return ""
    m = _AGENTAPI_SYS_MSG_RE.search(raw)
    if not m:
        return ""
    body = m.group(1).strip()
    if not body or body.startswith(_SYS_MSG_NOISE_PREFIXES):
        return ""
    am = _MOBILE_ATTACH_RE.match(body)
    if am:
        rest = am.group(1).strip()
        return f"[已附图片] {rest}" if rest else "[已附图片]"
    return body


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _strip_user_text(raw: str) -> str:
    if not raw:
        return ""
    m = _USER_REQ_RE.search(raw)
    if m:
        return m.group(1).strip()
    return _CTX_BLOCK_RE.sub("", raw).strip()


def _project_from_uris(raw_uris: Any) -> str:
    if not raw_uris:
        return ""
    try:
        uris = json.loads(raw_uris) if isinstance(raw_uris, str) else list(raw_uris)
        if uris and isinstance(uris[0], str):
            p = urllib.parse.unquote(urllib.parse.urlparse(uris[0]).path)
            return Path(p).name if p else ""
    except Exception:
        pass
    return ""


def _unquote_arg(v: Any) -> str:
    if v is None:
        return ""
    s = str(v)
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return str(json.loads(s))
        except Exception:
            return s[1:-1]
    return s


def _build_ag_step(tc: dict[str, Any], output_text: str = "", exit_code: int | None = None) -> dict[str, Any]:
    name = str(tc.get("name") or "tool")
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    summary = ""
    detail = ""
    diff = ""
    kind = "tool"
    file_path = ""

    if name == "run_command":
        kind = "cmd"
        cmd = _unquote_arg(args.get("CommandLine"))
        tsum = _unquote_arg(args.get("toolSummary"))
        summary = tsum or cmd[:100] or "终端命令"
        detail = cmd
    elif name == "edit_file":
        kind = "diff"
        file_path = _unquote_arg(args.get("Path"))
        summary = Path(file_path).name if file_path else "修改文件"
        tgt = _unquote_arg(args.get("Target"))
        rep = _unquote_arg(args.get("Replacement"))
        if tgt or rep:
            diff = unified_diff_text(tgt, rep, file_path=summary)
        elif args.get("Edits"):
            edits = args.get("Edits")
            if isinstance(edits, str):
                try:
                    edits = json.loads(edits)
                except Exception:
                    edits = []
            if isinstance(edits, list):
                chunks = []
                for ed in edits[:6]:
                    if isinstance(ed, dict):
                        d = unified_diff_text(str(ed.get("Target") or ""), str(ed.get("Replacement") or ""), file_path=summary)
                        if d:
                            chunks.append(d)
                diff = "\n".join(chunks)
    elif name == "write_file":
        kind = "diff"
        file_path = _unquote_arg(args.get("Path"))
        summary = f"写入 {Path(file_path).name}" if file_path else "写入文件"
        content = _unquote_arg(args.get("Content"))
        if content:
            diff = unified_diff_text("", content[:4000], file_path=Path(file_path).name if file_path else "new")
    elif name == "read_file":
        kind = "read"
        file_path = _unquote_arg(args.get("Path"))
        summary = Path(file_path).name if file_path else "读取文件"
        detail = file_path
    elif name == "search_web":
        kind = "search"
        q = _unquote_arg(args.get("query"))
        summary = q[:90] or "网页搜索"
        detail = q
    elif name in ("invoke_subagent", "send_message"):
        kind = "agent"
        summary = _unquote_arg(args.get("Role") or args.get("Recipient") or name)
        detail = _unquote_arg(args.get("Prompt") or args.get("Message"))
    else:
        for k in ("toolSummary", "focus", "Description", "Path", "query"):
            v = _unquote_arg(args.get(k))
            if v:
                summary = v
                break
        if not summary:
            summary = name
        if args:
            try:
                detail = json.dumps(args, ensure_ascii=False, indent=2)
            except Exception:
                detail = str(args)

    is_err = (exit_code is not None and exit_code != 0) or ("Encountered error" in output_text[:120])
    return make_step(
        name,
        summary,
        kind=kind,
        detail=detail,
        output=output_text,
        diff=diff,
        exit_code=exit_code,
        is_error=is_err,
        file_path=file_path,
    )


def _format_selected_model(raw: str) -> str:
    """Format Antigravity AX selector label (e.g. 'Orchestrator Gemini Neon Extra High') concisely."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return ""
    s = re.sub(r"\bExtra\s+High\b", "XHigh", s, flags=re.I)
    s = re.sub(r"\bGemini\s+", "", s, flags=re.I)
    s = re.sub(r"^Orchestrator\s+(?!·)", "Orchestrator · ", s, flags=re.I)
    return s.strip()


class AntigravityAdapter:
    tool = "antigravity"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else (Path.home() / ".gemini" / "antigravity")
        self._cache_lock = threading.Lock()
        self._read_cache: dict[tuple[str, int, int, int, int, bool], dict[str, Any]] = {}
        self._tail_cache: dict[tuple[str, int, int], tuple[str, str]] = {}
        self._conv_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _tail_transcript_meta(self, conv_id: str) -> tuple[str, str]:
        """Return (latest_assistant_preview, latest_model) from the tail of transcript.jsonl."""
        tr_path = self.brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        if not tr_path.is_file():
            return "", ""
        try:
            st = tr_path.stat()
            ck = (conv_id, st.st_mtime_ns, st.st_size)
            with self._cache_lock:
                hit = self._tail_cache.get(ck)
            if hit is not None:
                return hit
            read_len = min(st.st_size, 32768)
            with tr_path.open("rb") as f:
                f.seek(st.st_size - read_len)
                chunk = f.read(read_len).decode("utf-8", errors="ignore")
        except OSError:
            return "", ""
        lines = chunk.splitlines()
        if st.st_size > 32768 and lines:
            lines = lines[1:]
        preview = ""
        model = ""
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = obj.get("type")
            if not model and typ == "PLANNER_RESPONSE" and obj.get("model"):
                model = str(obj["model"])
            if not preview and typ == "PLANNER_RESPONSE":
                txt = str(obj.get("content") or "").strip()
                if txt:
                    preview = clean_preview(txt)
            if preview and model:
                break
        with self._cache_lock:
            if len(self._tail_cache) >= 64:
                self._tail_cache.pop(next(iter(self._tail_cache)))
            self._tail_cache[ck] = (preview, model)
        return preview, model

    @property
    def db_path(self) -> Path:
        return self.base_dir / "conversation_summaries.db"

    @property
    def daemon_dir(self) -> Path:
        return self.base_dir / "daemon"

    @property
    def brain_dir(self) -> Path:
        return self.base_dir / "brain"

    @property
    def agentapi_bin(self) -> Path:
        return self.base_dir / "bin" / "agentapi"

    def discover_daemon(self) -> dict[str, Any] | None:
        if not self.daemon_dir.is_dir():
            return None
        entries: list[tuple[float, Path]] = []
        for p in self.daemon_dir.glob("hub_*.json"):
            try:
                entries.append((p.stat().st_mtime, p))
            except OSError:
                continue
        entries.sort(key=lambda x: x[0], reverse=True)
        for _, p in entries:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            pid = int(data.get("pid") or 0)
            port = int(data.get("httpPort") or 0)
            token = str(data.get("csrfToken") or "").strip()
            if port > 0 and token and _pid_alive(pid):
                return {"pid": pid, "http_port": port, "csrf_token": token, "path": str(p)}
        return None

    def _rpc(self, daemon: dict[str, Any], method: str, payload: dict[str, Any], timeout: float = 4.0) -> dict[str, Any]:
        url = f"http://127.0.0.1:{daemon['http_port']}/product.v1.ConversationService/{method}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": daemon["csrf_token"],
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def detect(self) -> dict[str, Any]:
        daemon = self.discover_daemon()
        installed = self.base_dir.is_dir() and (self.db_path.is_file() or self.brain_dir.is_dir())
        return {
            "tool": self.tool,
            "installed": installed,
            "running": daemon is not None,
            "can_send": bool(daemon and self.agentapi_bin.is_file()),
            "send_mode": "conversation_service",
        }

    def _read_db_summary_one(self, conversation_id: str) -> dict[str, Any]:
        if not self.db_path.is_file() or not conversation_id:
            return {}
        try:
            with contextlib.closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=1.5)) as con:
                con.row_factory = sqlite3.Row
                row = con.execute(
                    """
                    SELECT conversation_id, title, preview, step_count, last_modified_time,
                           workspace_uris, status, not_fully_idle, parent_conversation_id, nesting_depth, killed
                    FROM conversation_summaries
                    WHERE conversation_id = ?
                    LIMIT 1
                    """,
                    (conversation_id,),
                ).fetchone()
                return dict(row) if row else {}
        except Exception:
            return {}

    def _read_db_summaries(self, limit: int = 80) -> dict[str, dict[str, Any]]:
        if not self.db_path.is_file():
            return {}
        out: dict[str, dict[str, Any]] = {}
        try:
            with contextlib.closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=1.5)) as con:
                con.row_factory = sqlite3.Row
                rows = con.execute(
                    """
                    SELECT conversation_id, title, preview, step_count, last_modified_time,
                           workspace_uris, status, not_fully_idle, parent_conversation_id, nesting_depth, killed
                    FROM conversation_summaries
                    WHERE COALESCE(nesting_depth, 0) = 0
                      AND (parent_conversation_id IS NULL OR parent_conversation_id = '')
                      AND COALESCE(killed, 0) = 0
                    ORDER BY last_modified_time DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                for r in rows:
                    out[str(r["conversation_id"])] = dict(r)
        except Exception:
            pass
        return out

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        db_map = self._read_db_summaries(limit=max(limit * 2, 50))
        daemon = self.discover_daemon()
        merged: dict[str, dict[str, Any]] = {}

        if daemon:
            try:
                data = self._rpc(daemon, "ListConversations", {"pageSize": min(max(limit, 25), 60), "includeArchived": False})
                for c in data.get("conversations") or []:
                    cid = str(c.get("id") or "")
                    if not cid:
                        continue
                    meta = c.get("metadata") or {}
                    if meta.get("parentConversationId"):
                        continue
                    ann = c.get("annotations") or {}
                    st = c.get("state") or {}
                    db_row = db_map.get(cid) or {}
                    run_state = str(st.get("runState") or "")
                    status = STATUS_RUNNING if run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING") else STATUS_IDLE
                    title = (ann.get("title") or db_row.get("title") or st.get("summary") or "未命名对话").strip()
                    tail_prev, tail_model = self._tail_transcript_meta(cid)
                    preview = tail_prev or st.get("summary") or db_row.get("preview") or ""
                    if preview.strip() == title:
                        preview = ""
                    preview = _strip_user_text(preview)
                    proj = _project_from_uris(db_row.get("workspace_uris")) or "默认工作区"
                    upd = iso_to_ms(st.get("updateTime") or db_row.get("last_modified_time"))
                    merged[cid] = make_session(
                        tool=self.tool,
                        session_id=cid,
                        title=title,
                        project=proj,
                        model=tail_model,
                        status=status,
                        last_preview=preview,
                        updated_ms=upd,
                        can_send=bool(self.agentapi_bin.is_file()),
                        send_mode="agentapi",
                        pinned=bool(ann.get("pinned")),
                    )
            except Exception:
                pass

        for cid, r in db_map.items():
            if cid in merged:
                continue
            raw_status = str(r.get("status") or "")
            status = STATUS_RUNNING if ("RUNNING" in raw_status or bool(r.get("not_fully_idle"))) else STATUS_IDLE
            proj = _project_from_uris(r.get("workspace_uris")) or "默认工作区"
            tail_prev, tail_model = self._tail_transcript_meta(cid)
            merged[cid] = make_session(
                tool=self.tool,
                session_id=cid,
                title=str(r.get("title") or r.get("preview") or "未命名对话"),
                project=proj,
                model=tail_model,
                status=status,
                last_preview=tail_prev or _strip_user_text(str(r.get("preview") or "")),
                updated_ms=iso_to_ms(r.get("last_modified_time")),
                can_send=bool(daemon and self.agentapi_bin.is_file()),
                send_mode="agentapi",
            )

        items = sorted(merged.values(), key=lambda x: (0 if x["pinned"] else 1, -x["updated_ms"]))
        return items[:limit]

    def _load_full_map(self, conv_id: str, needed_steps: set[int]) -> dict[int, dict[str, Any]]:
        if not needed_steps:
            return {}
        full_path = self.brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        if not full_path.is_file():
            return {}
        found: dict[int, dict[str, Any]] = {}
        try:
            with full_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    idx = obj.get("step_index")
                    if idx in needed_steps:
                        found[int(idx)] = obj
                        if len(found) >= len(needed_steps):
                            break
        except OSError:
            pass
        return found

    def read_session(self, session_id: str, limit: int = 40, after_seq: int = 0) -> dict[str, Any]:
        if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id or session_id.startswith("-"):
            return {"ok": False, "error": "无效的会话 ID"}

        db_row = self._read_db_summary_one(session_id)
        title = str(db_row.get("title") or "").strip()
        proj = _project_from_uris(db_row.get("workspace_uris")) or "默认工作区"
        status = STATUS_RUNNING if ("RUNNING" in str(db_row.get("status") or "") or db_row.get("not_fully_idle")) else STATUS_IDLE
        daemon = self.discover_daemon()
        if daemon:
            now_mono = time.monotonic()
            conv: dict[str, Any] | None = None
            with self._cache_lock:
                ch = self._conv_cache.get(session_id)
                if ch and now_mono - ch[0] < 1.2:
                    conv = ch[1]
            if conv is None:
                try:
                    conv = self._rpc(daemon, "GetConversation", {"conversationId": session_id})
                    with self._cache_lock:
                        if len(self._conv_cache) >= 24:
                            self._conv_cache.pop(next(iter(self._conv_cache)))
                        self._conv_cache[session_id] = (time.monotonic(), conv)
                except Exception:
                    conv = None
            if conv:
                ann = conv.get("annotations") or {}
                st = conv.get("state") or {}
                if ann.get("title"):
                    title = str(ann["title"])
                elif not title and st.get("summary"):
                    title = str(st["summary"])
                rs = str(st.get("runState") or "")
                status = STATUS_RUNNING if rs in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING") else STATUS_IDLE

        tr_path = self.brain_dir / session_id / ".system_generated" / "logs" / "transcript.jsonl"
        full_path = self.brain_dir / session_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        if not tr_path.is_file():
            return {
                "ok": True,
                "session": make_session(
                    tool=self.tool,
                    session_id=session_id,
                    title=title or "未命名对话",
                    project=proj,
                    status=status,
                    can_send=bool(daemon and self.agentapi_bin.is_file()),
                    send_mode="agentapi",
                ),
                "messages": [],
                "status": status,
                "can_send": bool(daemon and self.agentapi_bin.is_file()),
            }

        fast_tail = limit <= 20
        try:
            tr_st = tr_path.stat()
            full_st = full_path.stat() if full_path.is_file() else None
            cache_key: tuple[str, int, int, int, int, bool] | None = (
                session_id,
                tr_st.st_mtime_ns,
                tr_st.st_size,
                full_st.st_mtime_ns if full_st else 0,
                full_st.st_size if full_st else 0,
                fast_tail,
            )
        except OSError:
            cache_key = None

        with self._cache_lock:
            cached = self._read_cache.get(cache_key) if cache_key else None
        if cached is not None:
            messages = cached["messages"]
            last_model = cached["last_model"]
            last_preview = cached["last_preview"]
        else:
            parsed = self._parse_transcript(session_id, tr_path, status, fast_tail=fast_tail)
            if parsed is None:
                return {"ok": False, "error": "读取 Antigravity 转录失败"}
            messages, last_model, last_preview = parsed
            if cache_key:
                with self._cache_lock:
                    if len(self._read_cache) >= 12:
                        self._read_cache.pop(next(iter(self._read_cache)))
                    self._read_cache[cache_key] = {
                        "messages": messages,
                        "last_model": last_model,
                        "last_preview": last_preview,
                    }

        # Keep live running placeholder synced even when transcript file hasn't grown yet
        if status == STATUS_RUNNING and messages and messages[-1]["role"] == "assistant" and not messages[-1]["markdown"]:
            messages = list(messages)
            last_m = dict(messages[-1])
            last_m["markdown"] = "正在思考与执行…"
            last_m["status"] = STATUS_RUNNING
            messages[-1] = last_m

        if after_seq > 0:
            sliced = [m for m in messages if m["seq"] > after_seq]
        else:
            sliced = messages[-limit:] if limit > 0 else messages

        can_send = bool(daemon and self.agentapi_bin.is_file())
        resolved_title = title or "未命名对话"
        desktop_actions: list[dict[str, Any]] = []
        desktop_queued: list[str] = []
        selected_model = ""
        if platform.system() == "Darwin" and daemon:
            try:
                ax_st = ax_bridge.antigravity_status(ttl=4.0)
                active_t = str(ax_st.get("activeTitle") or ax_st.get("windowTitle") or "").strip()
                if ax_st.get("ok") and self._titles_match(active_t, resolved_title):
                    desktop_actions = list(ax_st.get("desktopActions") or [])
                    desktop_queued = list(ax_st.get("desktopQueued") or [])
                    selected_model = _format_selected_model(str(ax_st.get("selectedModel") or ""))
            except Exception:
                pass
        display_model = selected_model or last_model
        return {
            "ok": True,
            "session": make_session(
                tool=self.tool,
                session_id=session_id,
                title=resolved_title,
                project=proj,
                model=display_model,
                status=status,
                last_preview=clean_preview(last_preview),
                updated_ms=messages[-1]["ts_ms"] if messages else iso_to_ms(db_row.get("last_modified_time")),
                can_send=can_send,
                send_mode="agentapi",
            ),
            "messages": sliced,
            "total_messages": len(messages),
            "status": status,
            "can_send": can_send,
            "desktop_actions": desktop_actions,
            "desktop_queued": desktop_queued,
            "send_hint": "" if can_send else "未检测到正在运行的 Antigravity 桌面端",
        }

    @staticmethod
    def _titles_match(a: str, b: str) -> bool:
        def _norm(s: str) -> str:
            return re.sub(r"[\s,，。：:…\.]+", " ", (s or "").strip().lower()).strip()

        na, nb = _norm(a), _norm(b)
        if not na or not nb:
            return False
        if na == nb:
            return True
        if len(nb) >= 4 and (na.startswith(nb) or nb.startswith(na)):
            return True
        if len(nb) >= 5 and (nb in na or (len(na) >= 5 and na in nb)):
            return True
        return False

    def _parse_transcript(
        self, session_id: str, tr_path: Path, status: str, fast_tail: bool = False
    ) -> tuple[list[dict[str, Any]], str, str] | None:
        raw_rows: list[dict[str, Any]] = []
        try:
            with tr_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    t = obj.get("type")
                    if t in ("USER_INPUT", "PLANNER_RESPONSE", "GENERIC"):
                        raw_rows.append(obj)
                    elif t == "SYSTEM_MESSAGE" and _extract_agentapi_user_text(str(obj.get("content") or "")):
                        raw_rows.append(obj)
        except OSError:
            return None

        # Expand truncated content AND tool_calls (for edit_file/write_file inline diffs) on recent rows
        trunc_steps: set[int] = set()
        expand_n = 25 if fast_tail else 35
        recent_content_rows = [
            r for r in raw_rows if r.get("type") in ("USER_INPUT", "SYSTEM_MESSAGE", "PLANNER_RESPONSE")
        ][-expand_n:]
        for r in recent_content_rows:
            tf = r.get("truncated_fields") or []
            if ("content" in tf or "tool_calls" in tf) and isinstance(r.get("step_index"), int):
                trunc_steps.add(int(r["step_index"]))
        full_map = self._load_full_map(session_id, trunc_steps)

        skip_tools = {"update_focus", "update_steps"}
        messages: list[dict[str, Any]] = []
        pending_steps: list[dict[str, Any]] = []
        pending_thinking: list[str] = []
        unpaired_tool_calls: list[dict[str, Any]] = []
        last_model = ""
        seq = 0

        def _flush_unpaired() -> None:
            for tc in unpaired_tool_calls:
                if str(tc.get("name") or "") not in skip_tools:
                    pending_steps.append(_build_ag_step(tc))
            unpaired_tool_calls.clear()

        def _cap_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
            if len(steps) <= 24:
                return steps
            skipped = len(steps) - 24
            return [make_step("汇总", f"此前还有 {skipped} 步操作", kind="tool")] + steps[-24:]

        for row in raw_rows:
            step_idx = row.get("step_index")
            if isinstance(step_idx, int) and step_idx in full_map:
                row = full_map[step_idx]
            typ = row.get("type")
            ts_ms = iso_to_ms(row.get("created_at"))

            if typ in ("USER_INPUT", "SYSTEM_MESSAGE"):
                if typ == "USER_INPUT":
                    txt = _strip_user_text(str(row.get("content") or ""))
                else:
                    txt = _extract_agentapi_user_text(str(row.get("content") or ""))
                if not txt:
                    continue
                _flush_unpaired()
                if pending_steps or pending_thinking:
                    seq += 1
                    messages.append(
                        make_message(
                            seq=seq,
                            role="assistant",
                            markdown="",
                            ts_ms=ts_ms,
                            steps=_cap_steps(pending_steps),
                            thinking="\n\n".join(pending_thinking),
                            model=last_model,
                            status=STATUS_DONE,
                        )
                    )
                    pending_steps = []
                    pending_thinking = []
                seq += 1
                messages.append(make_message(seq=seq, role="user", markdown=txt, ts_ms=ts_ms))

            elif typ == "PLANNER_RESPONSE":
                _flush_unpaired()
                if row.get("model"):
                    last_model = str(row["model"])
                th = str(row.get("thinking") or "").strip()
                if th:
                    pending_thinking.append(th)
                tcs = row.get("tool_calls") or []
                for tc in tcs:
                    if isinstance(tc, dict):
                        unpaired_tool_calls.append(tc)
                content = str(row.get("content") or "").strip()
                if content:
                    _flush_unpaired()
                    seq += 1
                    messages.append(
                        make_message(
                            seq=seq,
                            role="assistant",
                            markdown=content,
                            ts_ms=ts_ms,
                            steps=_cap_steps(pending_steps),
                            thinking="\n\n".join(pending_thinking),
                            model=last_model,
                            status=STATUS_DONE,
                        )
                    )
                    pending_steps = []
                    pending_thinking = []

            elif typ == "GENERIC":
                if unpaired_tool_calls:
                    tc = unpaired_tool_calls.pop(0)
                    if str(tc.get("name") or "") in skip_tools:
                        continue
                    out_txt = str(row.get("content") or "").strip()
                    ex_code = row.get("exit_code")
                    if ex_code is not None:
                        try:
                            ex_code = int(ex_code)
                        except (TypeError, ValueError):
                            ex_code = None
                    pending_steps.append(_build_ag_step(tc, output_text=out_txt, exit_code=ex_code))

        _flush_unpaired()
        if pending_steps or pending_thinking:
            seq += 1
            messages.append(
                make_message(
                    seq=seq,
                    role="assistant",
                    markdown="" if status != STATUS_RUNNING else "正在思考与执行…",
                    ts_ms=messages[-1]["ts_ms"] if messages else 0,
                    steps=_cap_steps(pending_steps),
                    thinking="\n\n".join(pending_thinking),
                    model=last_model,
                    status=STATUS_RUNNING if status == STATUS_RUNNING else STATUS_DONE,
                )
            )

        last_preview = next((m["markdown"] for m in reversed(messages) if m["markdown"]), "")
        return messages, last_model, last_preview

    def _format_attachments_prompt(self, text: str, attachments: list[str] | None) -> str:
        imgs = [str(p) for p in (attachments or []) if p]
        if not imgs:
            return text
        lines = "\n".join(f"- {p}" for p in imgs)
        body = text.strip() if text and text.strip() else "请查看并分析上面附带的图片。"
        return f"[手机附带图片，请直接用 read_file 查看以下本地图片文件：\n{lines}]\n\n{body}"

    def send_message(self, session_id: str, text: str, title: str = "", force_clear: bool = False, attachments: list[str] | None = None) -> dict[str, Any]:
        del title, force_clear
        if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id or session_id.startswith("-"):
            return {"ok": False, "code": "invalid_session_id", "error": "无效的会话 ID"}
        with self._cache_lock:
            self._conv_cache.pop(session_id, None)
        text = self._format_attachments_prompt(text, attachments)
        daemon = self.discover_daemon()
        if not daemon:
            return {"ok": False, "code": "app_not_running", "error": "Antigravity 桌面端未运行"}
        if not self.agentapi_bin.is_file():
            return {"ok": False, "code": "agentapi_missing", "error": "未找到 Antigravity agentapi 工具"}
        env = dict(os.environ)
        env["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{daemon['http_port']}"
        env["ANTIGRAVITY_CSRF_TOKEN"] = daemon["csrf_token"]

        for cmd in (
            [str(self.agentapi_bin), "send-message", "--as-user", session_id, text],
            [str(self.agentapi_bin), "send-message", "--title=来自手机", session_id, text],
        ):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=15)
            except subprocess.TimeoutExpired:
                return {"ok": False, "code": "timeout", "error": "发送到 Antigravity 超时"}
            if proc.returncode == 0:
                return {
                    "ok": True,
                    "transport": "antigravity_agentapi_user" if "--as-user" in cmd else "antigravity_agentapi",
                    "queued": False,
                    "status": STATUS_RUNNING,
                }
            err_txt = (proc.stderr or proc.stdout or "").strip()
            if "--as-user" in cmd and any(w in err_txt.lower() for w in ("sidecar", "forbidden", "permission", "only available")):
                continue
            return {"ok": False, "code": "send_failed", "error": err_txt[:240] or "Antigravity 发送失败"}
        return {"ok": False, "code": "send_failed", "error": "Antigravity 拒绝接收消息"}

    def _resolve_session_title(self, session_id: str, title: str = "") -> str:
        t = (title or "").strip()
        if t:
            return t
        daemon = self.discover_daemon()
        if daemon:
            try:
                conv = self._rpc(daemon, "GetConversation", {"conversationId": session_id})
                ann = conv.get("annotations") or {}
                st = conv.get("state") or {}
                t = str(ann.get("title") or st.get("summary") or "").strip()
                if t:
                    return t
            except Exception:
                pass
        db_row = self._read_db_summaries(limit=120).get(session_id) or {}
        return str(db_row.get("title") or "").strip()

    def is_busy(self, session_id: str) -> bool:
        daemon = self.discover_daemon()
        if daemon:
            try:
                conv = self._rpc(daemon, "GetConversation", {"conversationId": session_id}, timeout=2.5)
                rs = str((conv.get("state") or {}).get("runState") or "")
                return rs in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
            except Exception:
                pass
        db_row = self._read_db_summaries(limit=120).get(session_id) or {}
        return "RUNNING" in str(db_row.get("status") or "") or bool(db_row.get("not_fully_idle"))

    def stop_session(self, session_id: str, title: str = "") -> dict[str, Any]:
        with self._cache_lock:
            self._conv_cache.pop(session_id, None)
        resolved_title = self._resolve_session_title(session_id, title)
        res = ax_bridge.antigravity_stop(title=resolved_title)
        if res.get("ok"):
            return {
                "ok": True,
                "stopped": True,
                "transport": res.get("transport", "antigravity_desktop_ax"),
                "frontmost_unchanged": res.get("frontmostUnchanged"),
            }
        return {
            "ok": False,
            "code": res.get("code", "ax_failed"),
            "error": res.get("error") or "停止 Antigravity 失败",
        }

    def desktop_action(self, session_id: str, label: str, title: str = "") -> dict[str, Any]:
        resolved_title = self._resolve_session_title(session_id, title)
        res = ax_bridge.antigravity_action(label=label, title=resolved_title)
        if res.get("ok"):
            return {
                "ok": True,
                "label": label,
                "transport": res.get("transport", "antigravity_desktop_ax"),
                "frontmost_unchanged": res.get("frontmostUnchanged"),
            }
        return {
            "ok": False,
            "code": res.get("code", "ax_failed"),
            "error": res.get("error") or f"触发按钮「{label}」失败",
        }

    def create_session(self, text: str, title: str = "", attachments: list[str] | None = None) -> dict[str, Any]:
        daemon = self.discover_daemon()
        if not daemon:
            return {"ok": False, "code": "app_not_running", "error": "Antigravity 桌面端未运行"}
        text = self._format_attachments_prompt(text, attachments)
        payload: dict[str, Any] = {"prompt": [{"text": text}]}
        if title:
            payload["title"] = title
        try:
            res = self._rpc(daemon, "CreateConversation", payload, timeout=10.0)
            conv = res.get("conversation") or {}
            cid = str(conv.get("id") or "")
            if cid:
                return {"ok": True, "session_id": cid, "transport": "antigravity_conversation_service"}
            return {"ok": False, "error": "创建对话未返回会话 ID"}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")[:200]
            return {"ok": False, "error": f"创建对话失败 ({exc.code})：{body}"}
        except Exception as exc:
            return {"ok": False, "error": f"创建对话失败：{exc}"}
