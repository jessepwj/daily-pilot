"""Antigravity (com.google.antigravity) adapter with full thinking, tool outputs, and inline diffs."""

from __future__ import annotations

import base64
import contextlib
import copy
import json
import mimetypes
import os
import platform
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from daily_pilot import winproc
from daily_pilot.hub import ax_bridge, images
from daily_pilot.hub.models import (
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_RUNNING,
    clean_preview,
    iso_to_ms,
    make_message,
    make_session,
    make_step,
    slice_messages,
    unified_diff_text,
)
from daily_pilot.hub.records import new_lines
from daily_pilot.net import open_local

_NOT_OPEN = "电脑上没有打开 Antigravity"
_MULTI_LINE_RE = re.compile(r"\s+")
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


_WAKE_RE = re.compile(r"<SYSTEM_MESSAGE>\s*\[Message\]\s+timestamp=\S+\s+sender=(\S+)\s+priority=\S+\s+content=(.*?)\s*</SYSTEM_MESSAGE>\s*$", re.S)


def _woken_by(raw: str) -> tuple[str, str]:
    """(text, tag) of what set the conversation going without the person: a timer of its own, or another conversation."""
    m = _WAKE_RE.search(raw or "")
    if not m or m.group(1) == "system" or m.group(2).startswith(_SYS_MSG_NOISE_PREFIXES):
        return "", ""
    text = re.sub(r"\s*\(iteration \d+\)$", "", m.group(2)).strip()
    return text, ("定时" if "/task-" in m.group(1) else "跨会话消息") if text else ""


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if platform.system() == "Windows":
        return bool(winproc.program_of(pid))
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


def _media_blocks(row: dict[str, Any]) -> list[dict[str, str]]:
    """The pictures of a user message: Antigravity copies them into its own folder and notes where."""
    media = row.get("media")
    out = []
    for m in media if isinstance(media, list) else []:
        if isinstance(m, dict) and str(m.get("mime_type") or "").startswith("image/"):
            out.append({"type": "localImage", "path": urllib.request.url2pathname(str(m.get("uri") or "").removeprefix("file://"))})
    return out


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


def _is_error(row: dict[str, Any]) -> bool:
    """It could not go on here. Mostly it tries again by itself, and what comes next is an answer."""
    return row.get("type") == "ERROR_MESSAGE" or (row.get("type") == "PLANNER_RESPONSE" and row.get("status") == "ERROR" and not row.get("tool_calls"))


def _format_selected_model(raw: str) -> str:
    """Format Antigravity AX selector label (e.g. 'Orchestrator Gemini Neon Extra High') concisely."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return ""
    s = re.sub(r"\bExtra\s+High\b", "XHigh", s, flags=re.I)
    s = re.sub(r"\bGemini\s+", "", s, flags=re.I)
    s = re.sub(r"^Orchestrator\s+(?!·)", "Orchestrator · ", s, flags=re.I)
    return s.strip()


def _format_plan_model(raw: str) -> str:
    """Format raw transcript planning model name (e.g. 'gemini-4-neon-high' -> 'Neon High')."""
    s = re.sub(r"^gemini-(?:\d+(?:\.\d+)?-)?", "", (raw or "").strip(), flags=re.I)
    s = re.sub(r"-tiered(?=-|$)", "", s, flags=re.I)
    parts = [p for p in re.split(r"[\s_\-]+", s) if p]
    out: list[str] = []
    for p in parts:
        pl = p.lower()
        if pl in ("xhigh", "extrahigh"):
            out.append("XHigh")
        else:
            out.append(p.capitalize())
    return " ".join(out).strip()


_PLAN_EXEC_RE = re.compile(r"\bplan_execute\s*:\s*true\b")
_PLAN_PART_RE = re.compile(r"plan_(?:mode|execute)")
_FEW = 12  # steps of a conversation that never got to work


def _error_words(raw: str) -> str:
    """Why it stopped, for somebody who reads no stack traces; the app's own words after it."""
    s = re.sub(r"^API error \(attempt \d+\): (?:transport error \([^)]*\): )?", "", _MULTI_LINE_RE.sub(" ", raw or "")).strip()
    s = re.sub(r"^(.{20,}?): [A-Z_]+ \(code \d+\): \1.*$", r"\1", s)  # says it twice
    if re.search(r"no capacity|overloaded", s, re.I):
        why = "这个模型现在人太多，没排上。换个模型，或者过一会儿回一句「继续」。"
    elif re.search(r"RESOURCE_EXHAUSTED|quota|HTTP 429", raw or "", re.I):
        why = "这个模型的额度用完了。换个模型再说一句「继续」。"
    elif re.search(r"request failed: Post|closed network|broken pipe|unexpected EOF|connection (?:refused|reset)|no such host|timed? ?out|deadline", s, re.I):
        why = "它连不上自己的服务器，网络断过。网好了回一句「继续」。"
    else:
        why = "它出错停下了。"
    return f"{why}\n{s[:300]}".strip()


class AntigravityAdapter:
    tool = "antigravity"

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else (Path.home() / ".gemini" / "antigravity")
        self._cache_lock = threading.Lock()
        self._read_cache: dict[str, dict[str, Any]] = {}
        self._full_index_cache: dict[str, dict[str, Any]] = {}
        self._tail_cache: dict[tuple[str, int, int], tuple[str, str, str]] = {}
        self._conv_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._ann_cache: dict[tuple[str, int], bool] = {}
        self._selected_model_cache: dict[str, str] = {}
        self._session_locks: dict[str, threading.Lock] = {}
        self._models_cache: tuple[float, list[tuple[str, str]]] = (0.0, [])

    def _session_lock(self, session_id: str) -> threading.Lock:
        with self._cache_lock:
            lk = self._session_locks.get(session_id)
            if lk is None:
                if len(self._session_locks) >= 64:
                    self._session_locks.pop(next(iter(self._session_locks)))
                lk = threading.Lock()
                self._session_locks[session_id] = lk
            return lk

    def _read_annotation_plan_execute(self, session_id: str) -> bool:
        """Check annotations/<session_id>.pbtxt for `plan_execute:true` (Orchestrator mode)."""
        ann_path = self.base_dir / "annotations" / f"{session_id}.pbtxt"
        try:
            st = ann_path.stat()
        except OSError:
            return False
        ck = (session_id, int(st.st_mtime_ns))
        with self._cache_lock:
            hit = self._ann_cache.get(ck)
        if hit is not None:
            return hit
        try:
            txt = ann_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        is_pe = bool(_PLAN_EXEC_RE.search(txt))
        with self._cache_lock:
            if len(self._ann_cache) >= 128:
                self._ann_cache.pop(next(iter(self._ann_cache)))
            self._ann_cache[ck] = is_pe
        return is_pe

    def _format_orchestrator_model(self, session_id: str, last_plan_model: str) -> str:
        if not self._read_annotation_plan_execute(session_id):
            return ""
        pm = _format_plan_model(last_plan_model)
        return f"Orchestrator · {pm}" if pm else "Orchestrator · Neon"

    def _tail_transcript_meta(self, conv_id: str) -> tuple[str, str, str]:
        """Return (latest_assistant_preview, latest_model, the error it ended with) from the tail of transcript.jsonl."""
        tr_path = self.brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        if not tr_path.is_file():
            return "", "", ""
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
            return "", "", ""
        lines = chunk.split("\n")
        if st.st_size > 32768 and lines:
            lines = lines[1:]
        preview = ""
        model = ""
        plan_model = ""
        error: str | None = None
        is_pe = self._read_annotation_plan_execute(conv_id)
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = obj.get("type")
            if error is None and typ in ("USER_INPUT", "PLANNER_RESPONSE", "GENERIC", "ERROR_MESSAGE"):
                error = _error_words(str(obj.get("error") or "")) if _is_error(obj) else ""
            if typ == "PLANNER_RESPONSE" and obj.get("model"):
                m_str = str(obj["model"])
                if not model:
                    model = m_str
                if not plan_model and "helium" not in m_str.lower():
                    plan_model = m_str
            if not preview and typ == "PLANNER_RESPONSE":
                txt = str(obj.get("content") or "").strip()
                if txt:
                    preview = clean_preview(txt)
            if preview and model and (not is_pe or plan_model):
                break
        if is_pe:
            with self._cache_lock:
                cached_pm = (self._read_cache.get(conv_id) or {}).get("last_plan_model", "")
                cached_sel = self._selected_model_cache.get(conv_id, "")
            if cached_sel:
                display_model = cached_sel
            else:
                pm = _format_plan_model(plan_model or cached_pm)
                display_model = f"Orchestrator · {pm}" if pm else "Orchestrator · Neon"
        else:
            display_model = model
        with self._cache_lock:
            if len(self._tail_cache) >= 64:
                self._tail_cache.pop(next(iter(self._tail_cache)))
            self._tail_cache[ck] = (preview, display_model, error or "")
        return preview, display_model, error or ""

    @property
    def db_path(self) -> Path:
        return self.base_dir / "conversation_summaries.db"

    @property
    def daemon_dir(self) -> Path:
        return self.base_dir / "daemon"

    @property
    def brain_dir(self) -> Path:
        return self.base_dir / "brain"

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

    def _rpc(
        self,
        daemon: dict[str, Any],
        method: str,
        payload: dict[str, Any],
        timeout: float = 4.0,
        service: str = "product.v1.ConversationService",
    ) -> dict[str, Any]:
        url = f"http://127.0.0.1:{daemon['http_port']}/{service}/{method}"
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
        with open_local(req, timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")

    def _ls(self, daemon: dict[str, Any], method: str, payload: dict[str, Any], timeout: float = 6.0) -> dict[str, Any]:
        """The calls the Antigravity window itself makes: addressed by conversation id, no window involved."""
        return self._rpc(daemon, method, payload, timeout=timeout, service="exa.language_server_pb.LanguageServerService")

    @staticmethod
    def _rpc_error(exc: Exception) -> str:
        if isinstance(exc, urllib.error.HTTPError):
            raw = exc.read().decode("utf-8", errors="ignore")
            try:
                return str(json.loads(raw).get("message") or raw)[:200]
            except (json.JSONDecodeError, AttributeError):
                return raw[:200] or f"HTTP {exc.code}"
        return str(exc)[:200]

    @staticmethod
    def _not_offered(exc: Exception) -> bool:
        """This Antigravity version has no such local call (as opposed to refusing this particular one)."""
        if not isinstance(exc, urllib.error.HTTPError) or exc.code not in (404, 405, 415, 501):
            return False
        raw = exc.read()
        exc.read = lambda *_: raw  # type: ignore[method-assign]
        try:
            return json.loads(raw).get("code") in (None, "unimplemented")
        except (json.JSONDecodeError, AttributeError):
            return True

    @property
    def installed(self) -> bool:
        return self.base_dir.is_dir() and (self.db_path.is_file() or self.brain_dir.is_dir())

    def detect(self) -> dict[str, Any]:
        daemon = self.discover_daemon()
        return {
            "tool": self.tool,
            "installed": self.installed,
            "running": daemon is not None,
            "can_send": bool(daemon),
            "send_mode": "native",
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
                    tail_prev, tail_model, error = self._tail_transcript_meta(cid)
                    if error and status == STATUS_IDLE:
                        status, tail_prev = STATUS_ERROR, clean_preview(error)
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
                        can_send=bool(daemon),
                        send_mode="native",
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
            tail_prev, tail_model, error = self._tail_transcript_meta(cid)
            if error and status == STATUS_IDLE:
                status, tail_prev = STATUS_ERROR, clean_preview(error)
            merged[cid] = make_session(
                tool=self.tool,
                session_id=cid,
                title=str(r.get("title") or r.get("preview") or "未命名对话"),
                project=proj,
                model=tail_model,
                status=status,
                last_preview=tail_prev or _strip_user_text(str(r.get("preview") or "")),
                updated_ms=iso_to_ms(r.get("last_modified_time")),
                can_send=bool(daemon),
                send_mode="native",
            )

        items = sorted(merged.values(), key=lambda x: (0 if x["pinned"] else 1, -x["updated_ms"]))
        return items[:limit]

    def load_image(self, session_id: str, message_id: str, n: int) -> bytes | None:
        if not message_id.isdigit() or not re.fullmatch(r"[0-9A-Za-z-]+", session_id):
            return None
        return images.nth(_media_blocks(self._read_full_step(session_id, int(message_id)) or {}), n)

    def _read_full_step(self, conv_id: str, step_idx: int) -> dict[str, Any] | None:
        full_path = self.brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        if not full_path.is_file():
            return None
        with self._cache_lock:
            try:
                st = full_path.stat()
            except OSError:
                return None
            ino = int(getattr(st, "st_ino", 0))
            size = int(st.st_size)
            idx_state = self._full_index_cache.get(conv_id)
            if idx_state is None or idx_state["ino"] != ino or size < idx_state["offset"]:
                idx_state = {"ino": ino, "offset": 0, "steps": {}}
                if len(self._full_index_cache) >= 12:
                    self._full_index_cache.pop(next(iter(self._full_index_cache)))
                self._full_index_cache[conv_id] = idx_state

            if size > idx_state["offset"]:
                try:
                    with full_path.open("rb") as f:
                        f.seek(idx_state["offset"])
                        pos = idx_state["offset"]
                        while True:
                            line = f.readline()
                            if not line:
                                break
                            if not line.endswith(b"\n"):
                                # Only consume a non-newline trailing line if it parses as complete JSON
                                try:
                                    obj = json.loads(line)
                                except Exception:
                                    break
                                si = obj.get("step_index")
                                if isinstance(si, int):
                                    idx_state["steps"][si] = (pos, len(line))
                                pos += len(line)
                                break
                            if b'"step_index"' in line:
                                try:
                                    obj = json.loads(line)
                                    si = obj.get("step_index")
                                    if isinstance(si, int):
                                        idx_state["steps"][si] = (pos, len(line))
                                except Exception:
                                    pass
                            pos += len(line)
                        idx_state["offset"] = pos
                except OSError:
                    pass

            loc = idx_state["steps"].get(step_idx)

        if not loc:
            return None
        pos, length = loc
        try:
            with full_path.open("rb") as f:
                f.seek(pos)
                raw = f.read(length)
            return json.loads(raw)
        except Exception:
            return None

    def _never_began(self, session_id: str, before: int) -> list[dict[str, Any]]:
        """Turns that ended before they began are in no transcript: what was written, and why nothing came of it, from the
        app. before: the first step that is in the transcript."""
        daemon = self.discover_daemon()
        try:
            steps = self._ls(daemon, "GetCascadeTrajectorySteps", {"cascadeId": session_id, "stepOffset": 0}).get("steps") if daemon else []
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        for st in (steps or [])[:before]:
            said = _strip_user_text(str((st.get("userInput") or {}).get("userResponse") or ""))
            error = (st.get("errorMessage") or {}).get("error") or {}
            if said or error:
                text = said or _error_words(str(error.get("modelErrorMessage") or error.get("userErrorMessage") or ""))
                out.append(make_message(seq=len(out) + 1, role="user" if said else "error", markdown=text,
                                        ts_ms=iso_to_ms((st.get("metadata") or {}).get("createdAt")), status=STATUS_DONE if said else STATUS_ERROR))
        return out

    def read_session(
        self,
        session_id: str,
        limit: int = 40,
        after_seq: int = 0,
        from_seq: int = 0,
        before_seq: int = 0,
    ) -> dict[str, Any]:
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
        if not tr_path.is_file():
            messages = self._never_began(session_id, _FEW) if 0 < int(db_row.get("step_count") or 0) <= _FEW else []
            if status == STATUS_IDLE and messages and messages[-1]["role"] == "error":
                status = STATUS_ERROR
            sliced, meta = slice_messages(messages, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq)
            return {
                "ok": True,
                "session": make_session(
                    tool=self.tool,
                    session_id=session_id,
                    title=title or "未命名对话",
                    project=proj,
                    status=status,
                    last_preview=clean_preview(messages[-1]["markdown"]) if messages else "",
                    updated_ms=messages[-1]["ts_ms"] if messages else 0,
                    can_send=bool(daemon),
                    send_mode="native",
                ),
                "messages": sliced,
                "status": status,
                "can_send": bool(daemon),
                "send_hint": "" if daemon else _NOT_OPEN,
                **meta,
            }

        try:
            tr_st = tr_path.stat()
        except OSError:
            return {"ok": False, "error": "读取 Antigravity 转录失败"}

        messages, last_model, last_preview = self._read_transcript_incremental(session_id, tr_path, tr_st, status)
        if status == STATUS_IDLE and messages and messages[-1]["role"] == "error":
            status = STATUS_ERROR

        sliced, meta = slice_messages(
            messages, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq
        )

        can_send = bool(daemon)
        resolved_title = title or "未命名对话"
        desktop_actions: list[dict[str, Any]] = []
        desktop_queued: list[str] = []
        selected_model = ""
        if platform.system() == "Darwin" and daemon:
            try:
                # The window has what is waiting for a tap and what is queued; while nothing runs, now and then is enough.
                ax_st = ax_bridge.antigravity_status(ttl=30.0) if status != STATUS_RUNNING else ax_bridge.antigravity_status(ttl=4.0)
                # A minimized window shows whatever was there when it went down.
                if ax_st.get("ok") and ax_st.get("activeSession") == session_id and not ax_st.get("minimized"):
                    desktop_actions = list(ax_st.get("desktopActions") or [])
                    desktop_queued = list(ax_st.get("desktopQueued") or [])
                    selected_model = _format_selected_model(str(ax_st.get("selectedModel") or ""))
                    if selected_model:
                        with self._cache_lock:
                            if len(self._selected_model_cache) >= 64:
                                self._selected_model_cache.pop(next(iter(self._selected_model_cache)))
                            self._selected_model_cache[session_id] = selected_model
            except Exception:
                pass
        with self._cache_lock:
            last_plan_model = str((self._read_cache.get(session_id) or {}).get("last_plan_model") or "")
            cached_selected = self._selected_model_cache.get(session_id, "")
        orchestrator_model = self._format_orchestrator_model(session_id, last_plan_model)
        display_model = selected_model or orchestrator_model or cached_selected or last_model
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
                send_mode="native",
            ),
            "messages": sliced,
            "status": status,
            "can_send": can_send,
            "desktop_actions": desktop_actions,
            "desktop_queued": desktop_queued,
            "send_hint": "" if can_send else _NOT_OPEN,
            **meta,
        }

    def _read_transcript_incremental(
        self, session_id: str, tr_path: Path, tr_st: os.stat_result, status: str
    ) -> tuple[list[dict[str, Any]], str, str]:
        ino = int(getattr(tr_st, "st_ino", 0))
        size = int(tr_st.st_size)
        skip_tools = {"update_focus", "update_steps", "exit_plan_mode"}

        def _cap_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
            if len(steps) <= 24:
                return steps
            skipped = len(steps) - 24
            return [make_step("汇总", f"此前还有 {skipped} 步操作", kind="tool")] + steps[-24:]

        with self._session_lock(session_id):
            with contextlib.suppress(OSError):
                tr_st = tr_path.stat()  # it may have grown, and been read, while this one waited: not a new file that is shorter
                ino, size = int(getattr(tr_st, "st_ino", 0)), int(tr_st.st_size)
            with self._cache_lock:
                state = self._read_cache.get(session_id)
                if state is None or state["ino"] != ino or size < state["offset"]:
                    state = {
                        "ino": ino,
                        "offset": 0,
                        "messages": [],
                        "pending_steps": [],
                        "pending_thinking": [],
                        "unpaired_tool_calls": [],
                        "last_model": "",
                        "last_plan_model": "",
                        "seq": 0,
                        "last_preview": "",
                        "error": None,  # (words, when): what it ended with, or is trying to get past
                    }
                    if len(self._read_cache) >= 12:
                        self._read_cache.pop(next(iter(self._read_cache)))
                    self._read_cache[session_id] = state

            if size > state["offset"]:
                rows_to_apply: list[dict[str, Any]] = []
                consumed_bytes = 0
                first = 0
                for raw_ln_b in (ln for piece in new_lines(tr_path, state["offset"]) for ln in piece.splitlines(keepends=True)):
                    raw_ln = raw_ln_b.decode("utf-8", errors="ignore")
                    if not raw_ln.strip():
                        consumed_bytes += len(raw_ln_b)
                        continue
                    try:
                        obj = json.loads(raw_ln)
                    except json.JSONDecodeError:
                        consumed_bytes += len(raw_ln_b)
                        continue
                    # Expand truncated_fields (incl. thinking & SYSTEM_MESSAGE) BEFORE filtering
                    tf = obj.get("truncated_fields") or []
                    si = obj.get("step_index")
                    if not state["offset"] and not consumed_bytes and isinstance(si, int):
                        first = si
                    if (
                        any(k in tf for k in ("content", "tool_calls", "thinking"))
                        and isinstance(si, int)
                    ):
                        full_obj = self._read_full_step(session_id, si)
                        if full_obj:
                            obj = full_obj
                        elif (tr_path.parent / "transcript_full.jsonl").is_file():
                            # Wait for transcript_full.jsonl flush on the next poll instead of caching truncated row
                            break
                    consumed_bytes += len(raw_ln_b)
                    t = obj.get("type")
                    if t in ("USER_INPUT", "PLANNER_RESPONSE", "GENERIC", "ERROR_MESSAGE"):
                        rows_to_apply.append(obj)
                    elif t == "SYSTEM_MESSAGE":
                        raw_sys = str(obj.get("content") or "")
                        if _extract_agentapi_user_text(raw_sys) or _woken_by(raw_sys)[0]:
                            rows_to_apply.append(obj)

                before = self._never_began(session_id, first) if 0 < first <= _FEW else []
                with self._cache_lock:
                    state["offset"] += consumed_bytes
                    if before:
                        state["messages"] = before
                        state["seq"] = len(before)
                    messages: list[dict[str, Any]] = state["messages"]
                    pending_steps: list[dict[str, Any]] = state["pending_steps"]
                    pending_thinking: list[str] = state["pending_thinking"]
                    unpaired_tool_calls: list[dict[str, Any]] = state["unpaired_tool_calls"]
                    last_model: str = state["last_model"]
                    last_plan_model: str = state.get("last_plan_model", "")
                    seq: int = state["seq"]
                    last_preview: str = state["last_preview"]
                    error: tuple[str, int] | None = state["error"]

                    def _flush_unpaired() -> None:
                        for tc in unpaired_tool_calls:
                            if str(tc.get("name") or "") not in skip_tools:
                                pending_steps.append(_build_ag_step(tc))
                        unpaired_tool_calls.clear()

                    for row in rows_to_apply:
                        typ = row.get("type")
                        ts_ms = iso_to_ms(row.get("created_at"))
                        if _is_error(row):
                            error = _error_words(str(row.get("error") or "")), ts_ms
                        elif typ == "PLANNER_RESPONSE":
                            error = None  # it got past it
                        if typ in ("USER_INPUT", "SYSTEM_MESSAGE"):
                            raw_txt, tag = str(row.get("content") or ""), ""
                            if typ == "USER_INPUT":
                                txt = _strip_user_text(raw_txt)
                            else:
                                txt = _extract_agentapi_user_text(raw_txt)
                                if not txt:
                                    txt, tag = _woken_by(raw_txt)
                            media = _media_blocks(row)
                            pics = images.refs(row.get("step_index"), media)
                            txt = images.marked(txt, media)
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
                                        steps=_cap_steps(list(pending_steps)),
                                        thinking="\n\n".join(pending_thinking),
                                        model=last_model,
                                        status=STATUS_DONE,
                                    )
                                )
                                pending_steps.clear()
                                pending_thinking.clear()
                            if error:
                                seq += 1
                                messages.append(make_message(seq=seq, role="error", markdown=error[0], ts_ms=error[1], status=STATUS_ERROR))
                                error = None
                            seq += 1
                            messages.append(make_message(seq=seq, role="user", markdown=txt, ts_ms=ts_ms, tag=tag, image_refs=pics))
                            last_preview = txt
                        elif typ == "PLANNER_RESPONSE":
                            _flush_unpaired()
                            if row.get("model"):
                                last_model = str(row["model"])
                                if "helium" not in last_model.lower():
                                    last_plan_model = last_model
                            th = str(row.get("thinking") or "").strip()
                            if th:
                                pending_thinking.append(th)
                            content = str(row.get("content") or "").strip()
                            if content:
                                seq += 1
                                messages.append(
                                    make_message(
                                        seq=seq,
                                        role="assistant",
                                        markdown=content,
                                        ts_ms=ts_ms,
                                        steps=_cap_steps(list(pending_steps)),
                                        thinking="\n\n".join(pending_thinking),
                                        model=last_model,
                                        status=STATUS_DONE,
                                        end=not row.get("tool_calls"),
                                    )
                                )
                                pending_steps.clear()
                                pending_thinking.clear()
                                last_preview = content
                            for tc in row.get("tool_calls") or []:
                                plan = ""
                                if isinstance(tc, dict) and tc.get("name") == "exit_plan_mode":
                                    plan = _unquote_arg((tc.get("args") or {}).get("plan")).strip()
                                if not plan:
                                    continue
                                seq += 1
                                messages.append(
                                    make_message(
                                        seq=seq,
                                        role="assistant",
                                        markdown=plan,
                                        ts_ms=ts_ms,
                                        steps=_cap_steps(list(pending_steps)),
                                        thinking="\n\n".join(pending_thinking),
                                        model=last_model,
                                        status=STATUS_DONE,
                                        tag="方案",
                                        end=True,
                                    )
                                )
                                pending_steps.clear()
                                pending_thinking.clear()
                                last_preview = plan
                            # Keep newly issued tool calls queued for subsequent GENERIC outputs
                            for tc in (row.get("tool_calls") or []):
                                if isinstance(tc, dict):
                                    unpaired_tool_calls.append(tc)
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

                    state["last_model"] = last_model
                    state["last_plan_model"] = last_plan_model
                    state["seq"] = seq
                    state["last_preview"] = last_preview
                    state["error"] = error

            with self._cache_lock:
                view_messages = list(state["messages"])
                live_steps = list(state["pending_steps"])
                for tc in state["unpaired_tool_calls"]:
                    if str(tc.get("name") or "") not in skip_tools:
                        live_steps.append(_build_ag_step(tc))
                if state["error"] and status == STATUS_RUNNING:
                    live_steps.append(make_step("重试", state["error"][0].split("\n")[-1][:90] + "，它在自己重试", is_error=True))
                if live_steps or state["pending_thinking"]:
                    view_messages.append(
                        make_message(
                            seq=state["seq"] + 1,
                            role="assistant",
                            markdown="" if status != STATUS_RUNNING else "正在思考与执行…",
                            ts_ms=view_messages[-1]["ts_ms"] if view_messages else 0,
                            steps=_cap_steps(live_steps),
                            thinking="\n\n".join(state["pending_thinking"]),
                            model=state["last_model"],
                            status=STATUS_RUNNING if status == STATUS_RUNNING else STATUS_DONE,
                        )
                    )
                elif status == STATUS_RUNNING and view_messages and view_messages[-1]["role"] == "assistant" and not view_messages[-1]["markdown"]:
                    last_m = dict(view_messages[-1])
                    last_m["markdown"] = "正在思考与执行…"
                    last_m["status"] = STATUS_RUNNING
                    view_messages[-1] = last_m
                if state["error"] and status != STATUS_RUNNING:
                    last_preview, ts_ms = state["error"]
                    view_messages.append(make_message(seq=(view_messages[-1]["seq"] if view_messages else 0) + 1, role="error", markdown=last_preview, ts_ms=ts_ms, status=STATUS_ERROR))
                else:
                    last_preview = state["last_preview"]
                last_model = state["last_model"]

        return view_messages, last_model, last_preview

    def _parse_transcript(
        self, session_id: str, tr_path: Path, status: str, fast_tail: bool = False
    ) -> tuple[list[dict[str, Any]], str, str] | None:
        del fast_tail
        try:
            tr_st = tr_path.stat()
        except OSError:
            return None
        return self._read_transcript_incremental(session_id, tr_path, tr_st, status)

    def _last_config(self, daemon: dict[str, Any], session_id: str) -> dict[str, Any]:
        """Settings (model, permissions, planning mode) of the user's latest message in a conversation.

        A message sent without them silently falls back to Antigravity's default model.
        """
        total = int(self._read_db_summary_one(session_id).get("step_count") or 0)
        model = ""
        offsets = [o for o in (total - 150, total - 1200) if o > 0] + [0]
        for off in offsets:
            res = self._ls(daemon, "GetCascadeTrajectorySteps", {"cascadeId": session_id, "stepOffset": off}, timeout=8.0)
            for step in reversed(res.get("steps") or []):
                model = model or str((step.get("metadata") or {}).get("generatorModel") or "")
                ui = step.get("userInput") or {}
                cfg = ui.get("userConfig") or ui.get("lastUserConfig")
                if (cfg or {}).get("plannerConfig"):
                    return copy.deepcopy(cfg)
        return {"plannerConfig": {"planModel": model}} if model else {}

    def _recent_config(self, daemon: dict[str, Any]) -> dict[str, Any]:
        """What the user last used anywhere, for a brand-new conversation."""
        for cid in list(self._read_db_summaries(limit=6)):
            try:
                cfg = self._last_config(daemon, cid)
            except Exception:
                continue
            if (cfg.get("plannerConfig") or {}).get("declarativeMixinConfig"):
                return cfg
        return {}

    def _recent_place(self) -> dict[str, Any]:
        """The project the user last worked in, as StartCascade takes it. Without one a new conversation knows none of the
        rules and skills that live there."""
        rows: list[Any] = []
        for cols in ("project_id, workspace_uris", "'', workspace_uris"):  # older versions know no projects
            with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=1.5)) as con:
                rows = con.execute(f"SELECT {cols} FROM conversation_summaries WHERE COALESCE(nesting_depth, 0) = 0 AND COALESCE(killed, 0) = 0 "
                                   "ORDER BY last_modified_time DESC LIMIT 20").fetchall()
                break
        for project, uris in rows:
            if project == "outside-of-project":
                return {}
            if project and project != "default-cli-project":
                return {"projectEnvConfig": {"projectId": project, "defaultProjectEnvironment": {}}}
            with contextlib.suppress(ValueError, TypeError):
                folders = [u for u in json.loads(uris or "[]") if u]
                if folders and not project:
                    return {"workspaceUris": folders}
        return {}

    def _model_choices(self, daemon: dict[str, Any]) -> list[tuple[str, str]]:
        """[(label shown in the app, internal model id)] straight from the app, no menu opened."""
        now = time.monotonic()
        with self._cache_lock:
            if self._models_cache[1] and now - self._models_cache[0] < 300.0:
                return self._models_cache[1]
        res = self._ls(daemon, "GetCascadeModelConfigData", {})
        out = []
        for m in res.get("clientModelConfigs") or []:
            label = str(m.get("label") or "").strip()
            mid = str((m.get("modelOrAlias") or {}).get("model") or "").strip()
            if label and mid and not m.get("disabled"):
                out.append((label, mid))
        with self._cache_lock:
            self._models_cache = (time.monotonic(), out)
        return out

    @staticmethod
    def _config_label(cfg: dict[str, Any], choices: list[tuple[str, str]]) -> str:
        pc = cfg.get("plannerConfig") or {}
        label = next((lb for lb, mid in choices if mid == pc.get("planModel")), "")
        return f"Orchestrator · {label}" if label and pc.get("planExecuteConfig") else label

    def _with_model(self, cfg: dict[str, Any], model: str, choices: list[tuple[str, str]]) -> dict[str, Any] | None:
        """Copy of cfg using the model the phone picked; None when the app does not offer it."""

        def key(v: str) -> str:
            return re.sub(r"[\W_]+", "", v.lower())

        if key(model) == key(self._config_label(cfg, choices)):
            return cfg
        mid = next((m for lb, m in choices if key(lb) == key(model)), "")
        if not mid:
            return None
        out = copy.deepcopy(cfg)
        pc = out.setdefault("plannerConfig", {})
        pc.pop("requestedModel", None)
        does = (pc.pop("planExecuteConfig", None) or {}).get("executionModel")
        pair = re.match(r"Orchestrator\W+(.+?)\W*$", model)
        if pair:  # one that plans and a smaller one that does the routine, as the app sets it up by itself
            ids = {key(lb): m for lb, m in choices}
            does = does or ids.get(key("Gemini Helium (High)"))
            plans = ids.get(key(f"Gemini {pair[1]} (High)"))
            if plans and does:
                pc["planModel"], pc["planExecuteConfig"] = plans, {"executionModel": does}
                return out
        pc["planModel"] = mid
        return out

    @staticmethod
    def _sound(cfg: dict[str, Any]) -> dict[str, Any]:
        """With the parts for "plan first, then execute" in the list, but no model to execute with, Antigravity does not even start."""
        pc = cfg.get("plannerConfig") or {}
        parts = pc.get("declarativeMixinConfig")
        if not parts or (pc.get("planExecuteConfig") or {}).get("executionModel"):
            return cfg
        parts = {k: [x for x in v if not _PLAN_PART_RE.search(str(x.get("name") or x.get("builtinName") or ""))] if isinstance(v, list) else v for k, v in parts.items()}
        return {**cfg, "plannerConfig": {**pc, "declarativeMixinConfig": parts}}

    @staticmethod
    def _by_itself(cfg: dict[str, Any]) -> dict[str, Any]:
        """What a new conversation is sent the way the window does it: the model and what it may do; which parts that takes
        is for Antigravity to say, and differs from version to version."""
        pc = {k: v for k, v in (cfg.get("plannerConfig") or {}).items() if k not in ("declarativeMixinConfig", "customizationDiscoveryConfig")}
        agent: dict[str, Any] = {"isInteractive": True, "surface": 3}  # 3: the desktop app
        if (pc.get("planExecuteConfig") or {}).get("executionModel"):
            agent["planExecute"] = True
        return {"cascadeConfig": {**cfg, "plannerConfig": pc}, "customAgentSpec": {"builtinAgent": {"defaultAgent": agent}}}

    @staticmethod
    def _media(attachments: list[str] | None) -> list[dict[str, str]]:
        out = []
        for p in attachments or []:
            mime = mimetypes.guess_type(p)[0] or "image/jpeg"
            out.append({"mimeType": mime, "inlineData": base64.b64encode(Path(p).read_bytes()).decode("ascii")})
        return out

    def _post_message(
        self, daemon: dict[str, Any], session_id: str, text: str, attachments: list[str] | None, cfg: dict[str, Any], client_id: str, new: bool = False
    ) -> None:
        payload: dict[str, Any] = {
            "cascadeId": session_id,
            "items": [{"text": text}] if text else [],
            "clientMessageId": client_id or str(uuid.uuid4()),
        }
        media = self._media(attachments)
        if media:
            payload["media"] = media
        if new and cfg:
            try:
                self._ls(daemon, "SendUserCascadeMessage", {**payload, **self._by_itself(cfg)}, timeout=20.0)
                return
            except urllib.error.HTTPError as exc:
                if exc.code >= 500 and not self._not_offered(exc):
                    raise
                # a version that does not take it like this: with the parts of the latest conversation
        if cfg:
            payload["cascadeConfig"] = self._sound(cfg)
        self._ls(daemon, "SendUserCascadeMessage", payload, timeout=20.0)

    def send_message(
        self,
        session_id: str,
        text: str,
        title: str = "",
        force_clear: bool = False,
        attachments: list[str] | None = None,
        client_id: str = "",
    ) -> dict[str, Any]:
        if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id or session_id.startswith("-"):
            return {"ok": False, "code": "invalid_session_id", "error": "无效的会话 ID"}
        with self._cache_lock:
            self._conv_cache.pop(session_id, None)
        daemon = self.discover_daemon()
        if not daemon:
            return {"ok": False, "code": "app_not_running", "error": "Antigravity 桌面端未运行"}
        try:
            cfg = self._last_config(daemon, session_id)
        except Exception as exc:
            return {"ok": False, "code": "read_failed", "error": f"读取会话设置失败：{self._rpc_error(exc)}"}
        try:
            self._post_message(daemon, session_id, text, attachments, cfg, client_id)
        except urllib.error.HTTPError as exc:
            if self._not_offered(exc) and platform.system() == "Darwin":
                return ax_bridge.antigravity_send(
                    text=text,
                    title=self._resolve_session_title(session_id, title),
                    session_id=session_id,
                    force_clear=force_clear,
                    images=attachments,
                )
            return {"ok": False, "code": "send_failed", "error": f"Antigravity 没有接收：{self._rpc_error(exc)}"}
        except Exception as exc:
            # The request left but the answer did not come back: it may have been accepted.
            return {"ok": False, "code": "submit_unconfirmed", "error": f"没收到 Antigravity 的确认：{self._rpc_error(exc)}"}
        return {
            "ok": True,
            "transport": "antigravity_native",
            "queued": False,
            "status": STATUS_RUNNING,
            "frontmost_unchanged": True,
        }

    def was_delivered(self, session_id: str, text: str, client_id: str, since_ms: int) -> bool:
        del text, since_ms
        daemon = self.discover_daemon()
        if not daemon or not client_id:
            return False
        total = int(self._read_db_summary_one(session_id).get("step_count") or 0)
        res = self._ls(daemon, "GetCascadeTrajectorySteps", {"cascadeId": session_id, "stepOffset": max(0, total - 60)})
        return any((s.get("userInput") or {}).get("clientMessageId") == client_id for s in res.get("steps") or [])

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
        daemon = self.discover_daemon()
        if not daemon:
            return {"ok": False, "code": "app_not_running", "error": "Antigravity 桌面端未运行"}
        try:
            self._ls(daemon, "CancelCascadeInvocation", {"cascadeId": session_id})
        except Exception as exc:
            if self._not_offered(exc) and platform.system() == "Darwin":
                return ax_bridge.antigravity_stop(title=self._resolve_session_title(session_id, title), session_id=session_id)
            return {"ok": False, "code": "stop_failed", "error": f"停止失败：{self._rpc_error(exc)}"}
        return {"ok": True, "stopped": True, "transport": "antigravity_native", "frontmost_unchanged": True}

    def desktop_action(self, session_id: str, label: str, title: str = "") -> dict[str, Any]:
        del title
        res = ax_bridge.antigravity_action(label=label, session_id=session_id)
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

    def list_models(self, live: bool = False) -> dict[str, Any]:
        daemon = self.discover_daemon()
        if not daemon:
            return {"ok": False, "code": "app_not_running", "error": "Antigravity 桌面端未运行", "models": []}
        if live:
            with self._cache_lock:
                self._models_cache = (0.0, [])
        try:
            choices = self._model_choices(daemon)
        except Exception as exc:
            return {"ok": False, "code": "read_failed", "error": f"读取模型列表失败：{self._rpc_error(exc)}", "models": []}
        cur = self._config_label(self._recent_config(daemon), choices)
        labels = [lb for lb, _ in choices]
        if cur and cur not in labels:
            labels.insert(0, cur)
        return {"ok": True, "tool": self.tool, "current_model": cur, "models": labels}

    def create_session(
        self,
        text: str,
        title: str = "",
        attachments: list[str] | None = None,
        model: str = "",
        mode: str = "",
        client_id: str = "",
    ) -> dict[str, Any]:
        del title, mode
        daemon = self.discover_daemon()
        if not daemon:
            return {"ok": False, "code": "app_not_running", "error": "Antigravity 桌面端未运行"}
        warning = ""
        selected = ""
        cfg: dict[str, Any] = {}
        try:
            cfg = self._recent_config(daemon)
            choices = self._model_choices(daemon)
            if model:
                picked = self._with_model(cfg, model, choices)
                if picked is None:
                    warning = f"Antigravity 没有「{model}」，已用当前模型"
                else:
                    cfg = picked
            selected = self._config_label(cfg, choices)
        except Exception as exc:
            warning = f"没能读到模型设置，已用默认模型：{self._rpc_error(exc)}"
        cid = ""
        try:
            start = {"source": "CORTEX_TRAJECTORY_SOURCE_CASCADE_CLIENT"}
            place = self._recent_place()
            try:
                cid = str(self._ls(daemon, "StartCascade", {**start, **place}).get("cascadeId") or "")
            except urllib.error.HTTPError:
                if not place:
                    raise
                cid = str(self._ls(daemon, "StartCascade", start).get("cascadeId") or "")  # the project is gone, or this version has none
            if not cid:
                return {"ok": False, "code": "create_failed", "error": "创建对话未返回会话 ID"}
            self._post_message(daemon, cid, text, attachments, cfg, client_id, new=True)
        except urllib.error.HTTPError as exc:
            return {"ok": False, "code": "create_failed", "error": f"创建对话失败：{self._rpc_error(exc)}"}
        except Exception as exc:
            return {"ok": False, "code": "submit_unconfirmed", "error": f"没收到 Antigravity 的确认：{self._rpc_error(exc)}"}
        out: dict[str, Any] = {"ok": True, "session_id": cid, "transport": "antigravity_native", "selected_model": selected}
        if warning:
            out["model_warning"] = warning
        return out
