"""Claude Desktop adapter: full fidelity local mirror (thinking, tool results, inline diffs) + live AX control."""

from __future__ import annotations

import contextlib
import glob
import json
import os
import platform
import re
import threading
import time
from pathlib import Path
from typing import Any

from daily_pilot.hub import ax_bridge, images
from daily_pilot.hub.claude_log import ClaudeLog, app_dirs, default_logs, size_of
from daily_pilot.hub.models import (
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_RUNNING,
    STATUS_WAITING_USER,
    clean_preview,
    iso_to_ms,
    make_message,
    make_session,
    make_step,
    model_name,
    slice_messages,
    unified_diff_text,
)
from daily_pilot.hub.records import new_lines

_CROSS_MSG_RE = re.compile(r'<cross-session-message[^>]*from-name="([^"]+)"[^>]*>(.*?)</cross-session-message>', re.S)
_CROSS_MSG_SIMPLE_RE = re.compile(r"<cross-session-message[^>]*>(.*?)</cross-session-message>", re.S)
_SCHEDULED_TASK_RE = re.compile(r'<scheduled-task[^>]*name="([^"]+)"[^>]*>(.*?)</scheduled-task>', re.S)
_CMD_RE = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.S)
# Text Claude Code writes into the record for the model (reminders, "a background command finished"): nobody typed it.
_SYS_TAG_RE = re.compile(r"<(system-reminder|local-command-caveat|command-message|task-notification)\b[^>]*>.*?</\1>", re.S)
_NOTICE_RE = re.compile(r"\s*(?:<task-notification\b|\[SYSTEM NOTIFICATION - NOT USER INPUT\])")


def _norm_key(s: str) -> str:
    return re.sub(r"[\s,，。：:()（）]+", "", (s or "").lower())


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _valid_model(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s or (s.startswith("<") and s.endswith(">")):
        return ""
    return s


def _base_model_key(raw: str) -> str:
    s = (raw or "").lower().replace("\u00a0", " ").replace("[1m]", "")
    s = s.replace("extra high", "").replace("极高", "").replace("超高", "").strip()
    if s.startswith("claude-"):
        s = s[7:]
    elif s.startswith("claude "):
        s = s[7:]
    s = re.sub(r"[^a-z0-9]+", "", s)
    for suf in ("xhigh", "extra", "ultra", "high", "medium", "low", "default"):
        if s.endswith(suf) and len(s) > len(suf) + 2:
            s = s[: -len(suf)]
            break
    return s


def _find_sidebar_hit(sidebar: list[dict[str, Any]], title: str) -> dict[str, Any] | None:
    sk = _norm_key(title)
    if not sk:
        return None
    for item in sidebar or []:
        k = _norm_key(str(item.get("title") or ""))
        if k and k == sk:
            return item
    if len(sk) >= 4:
        for item in sidebar or []:
            k = _norm_key(str(item.get("title") or ""))
            if k and (k.startswith(sk) or sk.startswith(k)):
                return item
    return None


def _friendly_mode(raw: str) -> str:
    m = {
        "bypassPermissions": "Bypass",
        "acceptEdits": "Accept Edits",
        "default": "Ask",
        "plan": "Plan",
    }
    return m.get(raw, raw)


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(str(b.get("text") or ""))
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(parts)
    return "" if content is None else str(content)


def _build_claude_step(blk: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    use_id = str(blk.get("id") or "")
    name = str(blk.get("name") or "tool")
    inp = blk.get("input") if isinstance(blk.get("input"), dict) else {}
    kind = "tool"
    summary = name
    detail = ""
    diff = ""
    file_path = ""
    is_ask = False

    if name == "Bash":
        kind = "cmd"
        cmd = str(inp.get("command") or "")
        summary = str(inp.get("description") or cmd[:90] or "终端命令")
        detail = cmd
    elif name == "Edit":
        kind = "diff"
        file_path = str(inp.get("file_path") or "")
        summary = Path(file_path).name if file_path else "编辑文件"
        diff = unified_diff_text(str(inp.get("old_string") or ""), str(inp.get("new_string") or ""), file_path=summary)
    elif name == "Write":
        kind = "diff"
        file_path = str(inp.get("file_path") or "")
        summary = f"写入 {Path(file_path).name}" if file_path else "写入文件"
        diff = unified_diff_text("", str(inp.get("content") or "")[:4000], file_path=Path(file_path).name if file_path else "new")
    elif name in ("Read", "Grep", "Glob"):
        kind = "read" if name == "Read" else "search"
        file_path = str(inp.get("file_path") or inp.get("path") or "")
        summary = str(inp.get("pattern") or (Path(file_path).name if file_path else name))
        detail = json.dumps(inp, ensure_ascii=False, indent=2) if inp else ""
    elif name == "AskUserQuestion":
        is_ask = True
        qs = inp.get("questions") or []
        summary = str(qs[0].get("question") or "提问") if (isinstance(qs, list) and qs and isinstance(qs[0], dict)) else "提问"
        detail = json.dumps(inp, ensure_ascii=False, indent=2)
    else:
        for k in ("description", "command", "file_path", "path", "pattern", "prompt", "query"):
            if inp.get(k):
                summary = str(inp[k])
                break
        if inp:
            try:
                detail = json.dumps(inp, ensure_ascii=False, indent=2)
            except Exception:
                detail = str(inp)

    return use_id, make_step(name, summary, kind=kind, detail=detail, diff=diff, file_path=file_path), is_ask


def _extract_claude_blocks(content: Any) -> tuple[str, list[tuple[str, dict[str, Any]]], list[str], bool]:
    """Return (text, [(use_id, step)], thinking_blocks, is_ask_user)."""
    if isinstance(content, str):
        return content, [], [], False
    texts: list[str] = []
    steps: list[tuple[str, dict[str, Any]]] = []
    thoughts: list[str] = []
    ask_user = False
    for blk in content or []:
        if not isinstance(blk, dict):
            continue
        typ = blk.get("type")
        if typ == "text":
            t = str(blk.get("text") or "")
            if t.strip():
                texts.append(t)
        elif typ == "thinking":
            th = str(blk.get("thinking") or "").strip()
            if th:
                thoughts.append(th)
        elif typ == "tool_use":
            uid, st, is_ask = _build_claude_step(blk)
            if is_ask:
                ask_user = True
            steps.append((uid, st))
    return "\n\n".join(texts), steps, thoughts, ask_user


_INTERRUPTED = "中断"


_APP = "com.anthropic.claudefordesktop"
_ANSWERED = ("end_turn", "stop_sequence")


def _status(turn: dict[str, Any], age_s: float, over_ms: int) -> str:
    """State of a conversation from its record: turn = what its last lines say, age_s = since the last write,
    over_ms = when the desktop app closed its last turn, 0 when the app says nothing (a session of the command line)."""
    if turn["last_err"]:
        return STATUS_ERROR
    if turn["pending_ask"]:
        return STATUS_WAITING_USER
    if turn["ended"]:  # the record itself says so, do not wait for the file to go quiet
        return STATUS_IDLE
    if over_ms and (turn["pending_tool"] or turn["pending_turn"]):
        # The model may think or a command may run for many minutes without a line being written.
        going = over_ms + 1000 < turn["spoke_ms"] and age_s < 1800
    elif turn["answered"]:  # what is written after the answer (a name for the conversation, say) is not more of it
        going = max(age_s, time.time() - turn["spoke_ms"] / 1000) < 1.5
    else:
        going = (turn["pending_tool"] and age_s < 300) or (turn["pending_turn"] and age_s < 180) or age_s < 6
    return STATUS_RUNNING if going else STATUS_IDLE


def _new_turn() -> dict[str, Any]:
    return {"last_err": "", "pending_ask": False, "pending_tool": False, "pending_turn": False, "ended": False, "answered": False, "spoke_ms": 0}


def _turn_goes_on(turn: dict[str, Any], ts_ms: int) -> None:
    turn.update(pending_turn=True, ended=False, answered=False, spoke_ms=max(turn["spoke_ms"], ts_ms))


def _follow_turn(turn: dict[str, Any], obj: dict[str, Any], ts_ms: int) -> None:
    """Lines of the record that are nobody's message but tell how the turn is going."""
    if obj.get("type") in ("api-request", "api-request-blob", "call-started"):
        _turn_goes_on(turn, ts_ms)
    elif obj.get("type") == "system":
        sub = str(obj.get("subtype") or "")
        if sub == "api_error":
            turn.update(last_err="API Error", pending_turn=False, pending_tool=False)
        elif sub in ("turn_duration", "stop_hook_summary"):
            turn.update(pending_turn=False, pending_tool=False, ended=sub == "turn_duration")


def _follow_result(turn: dict[str, Any], ts_ms: int) -> None:
    turn.update(pending_tool=False, pending_ask=False)
    _turn_goes_on(turn, ts_ms)


def _follow_user(turn: dict[str, Any], tag: str, ts_ms: int) -> None:
    """Somebody, or the app in their place, said something."""
    stopped = tag == _INTERRUPTED
    turn.update(last_err="", ended=stopped, pending_turn=not stopped, answered=False)
    if stopped:
        turn.update(pending_tool=False, pending_ask=False)
    elif tag not in ("命令", "系统"):  # many of these get no answer at all
        _turn_goes_on(turn, ts_ms)


def _follow_reply(turn: dict[str, Any], obj: dict[str, Any], text: str, steps: bool, thoughts: bool, asks: bool, ts_ms: int) -> None:
    reason = str((obj.get("message") or {}).get("stop_reason") or "")
    if asks:
        turn["pending_ask"] = True
    turn["pending_tool"] = steps and reason == "tool_use"
    if _is_api_error(obj, text):
        turn.update(last_err=text.strip(), pending_turn=False, answered=False)
        return
    if text.strip() or steps or thoughts:
        turn["last_err"] = ""
    if not turn["last_err"]:
        over = reason in _ANSWERED
        turn.update(pending_turn=not over, answered=over and (bool(text.strip()) or turn["answered"]), ended=False)
        turn["spoke_ms"] = max(turn["spoke_ms"], ts_ms)


def _is_api_error(obj: dict[str, Any], text: str) -> bool:
    return bool(text.strip()) and (bool(obj.get("isApiErrorMessage")) or text.lstrip().startswith("API Error:"))


def _made_by_app(obj: dict[str, Any]) -> str:
    """Tag of a message the app wrote in the person's place: a timer's instructions, or a remark for the model."""
    if not obj.get("isMeta"):
        return ""
    return "定时" if obj.get("turnOrigin") == "scheduled" or obj.get("wakeupSource") else "系统"


def _format_user_content(raw: str) -> tuple[str, str]:
    if _NOTICE_RE.match(raw or ""):
        return "", ""
    s = _SYS_TAG_RE.sub("", raw or "").strip()
    if not s:
        return "", ""
    if s.startswith("[Request interrupted by user"):
        return "（已停止）", _INTERRUPTED
    if s.startswith(("[Image: source:", "[Image: original ", "Base directory for this skill:")):
        return "", ""  # notes the app adds for the model, not something anybody wrote
    m_cross = _CROSS_MSG_RE.search(s)
    if m_cross:
        return m_cross.group(2).strip(), f"来自 {m_cross.group(1)}"
    m_cross2 = _CROSS_MSG_SIMPLE_RE.search(s)
    if m_cross2:
        return m_cross2.group(1).strip(), "跨会话消息"
    m_sched = _SCHEDULED_TASK_RE.search(s)
    if m_sched:
        body = m_sched.group(2).strip()
        return body or f"定时任务：{m_sched.group(1)}", f"定时 · {m_sched.group(1)}"
    m_cmd = _CMD_RE.search(s)
    if m_cmd:
        cmd = m_cmd.group(1).strip()
        args = (m_cmd.group(2) or "").strip()
        return f"{cmd} {args}".strip(), "命令"
    if s.startswith("Another Claude session sent a message:"):
        s = s.split("\n", 1)[1].strip() if "\n" in s else s
        return s, "跨会话消息"
    if s.startswith("This session is being continued from a previous conversation"):
        return "（上下文已压缩延续）", "系统"
    return s, ""


class ClaudeAdapter:
    tool = "claude"
    # Sent while it is replying, a message is read at the next step; the work under way goes on.
    joins_running_turn = True

    def __init__(
        self, projects_dir: Path | None = None, app_session_dirs: list[Path] | None = None, app_logs: list[Path] | None = None
    ) -> None:
        home = Path.home()
        if projects_dir:
            self.projects_dir = Path(projects_dir)
        else:
            cfg_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
            self.projects_dir = (Path(cfg_dir).expanduser() / "projects") if cfg_dir else (home / ".claude" / "projects")
        if app_session_dirs is not None:
            self.app_session_dirs = [Path(d) for d in app_session_dirs]
        else:
            self.app_session_dirs = [d / "claude-code-sessions" for d in app_dirs(home, platform.system() == "Windows")]
        self.app_log = ClaudeLog(app_logs if app_logs is not None else default_logs(home, platform.system() == "Windows"))
        self._waiting_text: dict[tuple[str, int, int], str] = {}
        self._queue_read_at: dict[str, float] = {}
        self._cache_lock = threading.Lock()
        self._reg_cache: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})
        self._file_index: dict[str, Path] = {}
        self._read_cache: dict[str, dict[str, Any]] = {}
        self._tail_cache: dict[tuple[str, int, int], dict[str, Any]] = {}
        self._tail_known: dict[str, dict[str, str]] = {}
        self._openings: dict[Path, str] = {}

    def _load_registry(self, ttl: float = 15.0) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        if self._reg_cache[1] and now - self._reg_cache[0] < ttl:
            return self._reg_cache[1]
        reg: dict[str, dict[str, Any]] = {}
        for d in self.app_session_dirs:
            if not d.is_dir():
                continue
            for fp in glob.glob(str(d / "*" / "*" / "local_*.json")):
                try:
                    data = json.loads(Path(fp).read_text(encoding="utf-8"))
                except Exception:
                    continue
                info = {
                    "app_session": str(data.get("sessionId") or ""),
                    "title": str(data.get("title") or "").strip(),
                    "cwd": str(data.get("cwd") or ""),
                    "model": _valid_model(data.get("model")),
                    "mode": _friendly_mode(str(data.get("permissionMode") or "")),
                    "archived": bool(data.get("isArchived")),
                    "is_scheduled": bool(data.get("scheduledTaskId") or data.get("cronJobId") or data.get("origin") == "scheduled"),
                    "last_activity_ms": int(data.get("lastActivityAt") or 0),
                }
                for cid in [data.get("cliSessionId")] + list(data.get("priorCliSessionIds") or []):
                    if cid:
                        reg[str(cid)] = info
        self._reg_cache = (now, reg)
        return reg

    def _find_session_file(self, session_id: str) -> Path | None:
        if not session_id or any(c in session_id for c in "/\\*?[]") or ".." in session_id:
            return None
        with self._cache_lock:
            cached = self._file_index.get(session_id)
        if cached and cached.is_file():
            return cached
        if not self.projects_dir.is_dir():
            return None
        for p in self.projects_dir.glob(f"*/{session_id}.jsonl"):
            if p.is_file():
                with self._cache_lock:
                    self._file_index[session_id] = p
                return p
        return None

    def load_image(self, session_id: str, message_id: str, n: int) -> bytes | None:
        path = self._find_session_file(session_id)
        row = images.jsonl_row(path, message_id) if path else {}
        body = row.get("attachment") or {}
        return images.nth(body.get("prompt") if body else (row.get("message") or {}).get("content"), n)

    def _recent_jsonl_files(self, limit: int = 90) -> list[Path]:
        if not self.projects_dir.is_dir():
            return []
        files = []
        for p in self.projects_dir.glob("*/*.jsonl"):
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size < 120:
                continue
            files.append((st.st_mtime, p))
        files.sort(key=lambda x: x[0], reverse=True)
        out: list[Path] = []
        for _, p in files[:limit]:
            with self._cache_lock:
                self._file_index[p.stem] = p
            out.append(p)
        return out

    def _over(self, app_id: str) -> int:
        return self.app_log.over(app_id) if app_id else 0

    def _tail_summary(self, path: Path, app_id: str = "") -> dict[str, Any]:
        try:
            st = path.stat()
            ck = (str(path), st.st_mtime_ns, st.st_size)
            age_s = max(0.0, time.time() - st.st_mtime)
            with self._cache_lock:
                hit = self._tail_cache.get(ck)
            if hit is not None:
                return {**hit, "status": _status(hit["turn"], age_s, self._over(app_id))}
            tail: dict[str, Any] = {}
            for back in (1 << 16, 1 << 20):  # the output of one tool can be longer than the first
                tail = self._read_tail(path, st, back)
                if tail["last_preview"] or st.st_size <= back:
                    break
        except OSError:
            return {"title": "", "last_preview": "", "status": STATUS_IDLE, "updated_ms": 0, "model": ""}
        with self._cache_lock:
            # What stands further back than that is what was read there before.
            known = self._tail_known.setdefault(str(path), {})
            for k in ("title", "last_preview", "model"):
                tail[k] = known[k] = tail[k] or known.get(k, "")
            if len(self._tail_cache) >= 128:
                self._tail_cache.pop(next(iter(self._tail_cache)))
            self._tail_cache[ck] = tail
        return {**tail, "status": _status(tail["turn"], age_s, self._over(app_id))}

    @staticmethod
    def _read_tail(path: Path, st: os.stat_result, back: int) -> dict[str, Any]:
        title = last_preview = model = ""
        with path.open("rb") as f:
            f.seek(max(0, st.st_size - back))
            lines = f.read(back).decode("utf-8", errors="ignore").split("\n")
        if st.st_size > back:
            lines = lines[1:]
        turn = _new_turn()
        last_ts = int(st.st_mtime * 1000)
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = obj.get("type")
            ts = iso_to_ms(obj.get("timestamp"))
            if ts > last_ts:
                last_ts = ts
            if typ == "custom-title" and obj.get("customTitle"):
                title = str(obj["customTitle"]).strip()
            elif typ == "assistant":
                msg = obj.get("message") or {}
                m_name = _valid_model(msg.get("model"))
                if m_name:
                    model = m_name
                txt, steps, thoughts, is_ask = _extract_claude_blocks(msg.get("content"))
                _follow_reply(turn, obj, txt, bool(steps), bool(thoughts), is_ask, ts)
                if txt.strip() and not turn["last_err"]:
                    last_preview = txt.strip()
            elif typ == "user":
                content = (obj.get("message") or {}).get("content")
                if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                    _follow_result(turn, ts)
                else:
                    txt, _, _, _ = _extract_claude_blocks(content)
                    clean, tag = _format_user_content(txt)
                    if clean and not last_preview:
                        last_preview = clean
                    if clean:
                        _follow_user(turn, tag or _made_by_app(obj), ts)
                    elif _NOTICE_RE.match(txt or ""):
                        _turn_goes_on(turn, ts)
            else:
                _follow_turn(turn, obj, ts)

        return {"title": title, "last_preview": last_preview or turn["last_err"][:100], "updated_ms": last_ts, "model": model, "turn": turn}

    def _opening(self, path: Path) -> str:
        """The name of a conversation that has none (a run on the command line): what it began with."""
        if path in self._openings:
            return self._openings[path]
        with contextlib.suppress(OSError), open(path, "rb") as f:
            for line in f.read(262_144).splitlines():
                try:
                    obj = json.loads(line)
                    if obj.get("type") != "user" or obj.get("isMeta"):
                        continue
                    said, tag = _format_user_content(_extract_claude_blocks((obj.get("message") or {}).get("content"))[0])
                except (ValueError, TypeError, AttributeError):
                    continue
                if said and not tag:
                    if len(self._openings) >= 512:
                        self._openings.clear()
                    self._openings[path] = " ".join(said.split())[:40]
                    return self._openings[path]
        return f"Claude 会话 {path.stem[:8]}"

    @property
    def installed(self) -> bool:
        return self.projects_dir.is_dir() or any(d.is_dir() for d in self.app_session_dirs)

    def detect(self) -> dict[str, Any]:
        ax_st = ax_bridge.window_status("claude", ttl=3.0)
        return {
            "tool": self.tool,
            "installed": self.installed,
            "running": bool(ax_st.get("running")),
            "can_send": bool(ax_st.get("ok") and ax_st.get("hasComposer")),
            "send_mode": "desktop_ax",
        }

    def list_sessions(self, limit: int = 35) -> list[dict[str, Any]]:
        reg = self._load_registry()
        files = self._recent_jsonl_files(limit=max(limit * 3, 70))
        # The records and the app's log tell how each conversation goes. The window only adds what is marked unread.
        ax_st = ax_bridge.window_status("claude", ttl=20.0)
        sidebar = ax_st.get("sidebar") or []
        can_send = bool(ax_st.get("ok")) or ax_bridge.app_ready(_APP)

        sidebar_by_key: dict[str, dict[str, Any]] = {}
        for item in sidebar:
            k = _norm_key(str(item.get("title") or ""))
            if k:
                sidebar_by_key[k] = item

        seen_app_sessions: set[str] = set()
        sessions: list[dict[str, Any]] = []
        for p in files:
            cid = p.stem
            r = reg.get(cid)
            if r and (r.get("archived") or r.get("is_scheduled")):
                continue
            app_key = (r or {}).get("app_session") or cid
            if app_key in seen_app_sessions:
                continue
            tail = self._tail_summary(p, str((r or {}).get("app_session") or ""))
            title = (r or {}).get("title") or tail["title"] or ""
            if not title and p.stat().st_size < 4096:
                continue
            title = title or self._opening(p)
            status = tail["status"]
            unread = False

            sb_hit = _find_sidebar_hit(sidebar, title)
            if sb_hit:
                told = self._over(str((r or {}).get("app_session") or ""))
                if sb_hit.get("error") and not told:
                    status = STATUS_ERROR
                elif sb_hit.get("running") and not told and status != STATUS_WAITING_USER:
                    status = STATUS_RUNNING
                elif sb_hit.get("unread"):
                    unread = True
                    if status == STATUS_IDLE:
                        status = STATUS_DONE

            seen_app_sessions.add(app_key)
            cwd_name = Path((r or {}).get("cwd") or "").name or "默认项目"
            sessions.append(
                make_session(
                    tool=self.tool,
                    session_id=cid,
                    title=title,
                    project=cwd_name,
                    model=(r or {}).get("model") or tail["model"],
                    mode=(r or {}).get("mode") or "",
                    status=status,
                    last_preview=tail["last_preview"],
                    updated_ms=max(tail["updated_ms"], int((r or {}).get("last_activity_ms") or 0)),
                    can_send=can_send,
                    send_mode="desktop_ax",
                    unread=unread,
                    extra={"in_sidebar": bool(sb_hit)},
                )
            )
            if len(sessions) >= limit:
                break

        return sessions

    def read_session(
        self,
        session_id: str,
        limit: int = 40,
        after_seq: int = 0,
        from_seq: int = 0,
        before_seq: int = 0,
    ) -> dict[str, Any]:
        path = self._find_session_file(session_id)
        if not path:
            return {"ok": False, "error": "未找到对应的 Claude 会话记录"}

        reg = self._load_registry()
        r = reg.get(session_id) or {}
        reg_title = str(r.get("title") or "").strip()
        proj = Path(str(r.get("cwd") or "")).name or "默认项目"
        reg_model = _valid_model(r.get("model"))
        mode = str(r.get("mode") or "")

        try:
            st = path.stat()
        except OSError:
            return {"ok": False, "error": "无法读取 Claude 会话文件"}

        messages, turn, model, title, status, updated_ms = self._read_incremental(
            path, st, reg_title, reg_model, str(r.get("app_session") or "")
        )
        # It has answered; what the window still shows as busy for some seconds are the hooks that run after it.
        # (Longer than that it is something the record does not tell, like shortening its memory.)
        done = turn["answered"] and time.time() - st.st_mtime < 20
        # Just begun: which of its conversations this is, the app writes down some seconds later.
        fresh = not r and bool(messages) and time.time() * 1000 - int(messages[0].get("ts_ms") or 0) < 60_000
        if fresh:
            r = self._load_registry(1.0).get(session_id) or {}
        told = self._over(str(r.get("app_session") or ""))
        ax_st = ax_bridge.claude_status(ttl=4.0) if platform.system() == "Darwin" and not told else {}
        can_send = (fresh or bool(r.get("app_session"))) and (bool(ax_st.get("ok")) or ax_bridge.app_ready(_APP))
        if status not in (STATUS_ERROR, STATUS_WAITING_USER) and ax_st.get("ok") and not done:
            sb_hit = _find_sidebar_hit(ax_st.get("sidebar") or [], title)
            if sb_hit and sb_hit.get("running"):
                status = STATUS_RUNNING
            elif ax_st.get("generating") and r.get("app_session") and ax_st.get("activeSession") == r["app_session"]:
                status = STATUS_RUNNING
        if status == STATUS_RUNNING and messages and messages[-1].get("role") == "assistant" and not str(messages[-1].get("markdown") or "").strip():
            messages[-1] = {**messages[-1], "status": STATUS_RUNNING}

        # Once the turn is over, whatever was held is in the record or starts the next turn.
        waiting = self._not_read_yet(session_id, r["app_session"], title, messages) if status == STATUS_RUNNING and r.get("app_session") else []
        sliced, meta = slice_messages(
            messages, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq
        )

        return {
            "ok": True,
            "waiting": waiting,
            "session": make_session(
                tool=self.tool,
                session_id=session_id,
                title=title or self._opening(path),
                project=proj,
                model=model,
                mode=mode,
                status=status,
                last_preview=clean_preview(messages[-1]["markdown"] if messages else ""),
                updated_ms=updated_ms,
                can_send=can_send,
                send_mode="desktop_ax",
            ),
            "messages": sliced,
            "status": status,
            "can_send": can_send,
            "send_hint": "" if can_send else (ax_bridge.why_not(_APP, "Claude") if fresh or r.get("app_session") else "这个会话不是在 Claude 桌面版里开的，只能看"),
            **meta,
        }

    def _read_incremental(
        self, path: Path, st: os.stat_result, init_title: str, init_model: str, app_id: str = ""
    ) -> tuple[list[dict[str, Any]], dict[str, Any], str, str, str, int]:
        pkey = str(path)

        with self._cache_lock:
            with contextlib.suppress(OSError):
                st = path.stat()  # it may have grown, and been read, while this one waited: not a new file that is shorter
            ino = int(getattr(st, "st_ino", 0))
            size = int(st.st_size)
            mtime_ms = int(st.st_mtime * 1000)
            state = self._read_cache.get(pkey)
            if state is None or state["ino"] != ino or size < state["offset"]:
                state = {
                    "ino": ino,
                    "offset": 0,
                    "title": "",
                    "model": "",
                    "messages": [],
                    "pending_steps": [],
                    "pending_thinking": [],
                    "step_by_use_id": {},
                    "seq": 0,
                    "turn": _new_turn(),
                    "last_ts": 0,
                    "last_preview": "",
                }
                if len(self._read_cache) >= 14:
                    self._read_cache.pop(next(iter(self._read_cache)))
                self._read_cache[pkey] = state

            if size > state["offset"]:
                for piece in new_lines(path, state["offset"]):
                    self._apply_chunk(state, piece.decode("utf-8", errors="ignore"))
                    state["offset"] += len(piece)

            turn = dict(state["turn"])
            model = state["model"] or init_model
            title = init_title or state["title"]
            updated_ms = max(state["last_ts"], mtime_ms)
            status = _status(turn, max(0.0, time.time() - st.st_mtime), self._over(app_id))

            view_messages = list(state["messages"])
            if state["pending_steps"] or state["pending_thinking"]:
                view_messages.append(
                    make_message(
                        seq=state["seq"] + 1,
                        role="assistant",
                        markdown="",
                        ts_ms=view_messages[-1]["ts_ms"] if view_messages else state["last_ts"],
                        steps=list(state["pending_steps"]),
                        thinking="\n\n".join(state["pending_thinking"]),
                        model=model,
                        status=status if status in (STATUS_WAITING_USER, STATUS_RUNNING) else STATUS_DONE,
                    )
                )

        return view_messages, turn, model, title, status, updated_ms

    def _apply_chunk(self, state: dict[str, Any], text: str) -> None:
        messages: list[dict[str, Any]] = state["messages"]
        pending_steps: list[dict[str, Any]] = state["pending_steps"]
        pending_thinking: list[str] = state["pending_thinking"]
        step_by_use_id: dict[str, dict[str, Any]] = state["step_by_use_id"]
        seq: int = state["seq"]
        model: str = state["model"]
        title: str = state["title"]
        turn: dict[str, Any] = state["turn"]
        last_ts: int = state["last_ts"]

        def work_so_far(ts_ms: int) -> None:
            """What it did before a message of mine stands before it, also when that came in the middle of the work."""
            nonlocal seq
            if pending_steps or pending_thinking:
                seq += 1
                messages.append(
                    make_message(
                        seq=seq,
                        role="assistant",
                        markdown="",
                        ts_ms=ts_ms,
                        steps=list(pending_steps),
                        thinking="\n\n".join(pending_thinking),
                        model=model,
                    )
                )
                pending_steps.clear()
                pending_thinking.clear()

        for line in text.split("\n"):  # not splitlines: that also breaks at line separators inside a message
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = obj.get("type")
            ts_ms = iso_to_ms(obj.get("timestamp"))
            if ts_ms > last_ts:
                last_ts = ts_ms
            if typ == "custom-title" and obj.get("customTitle"):
                title = str(obj["customTitle"]).strip()
            elif typ == "attachment":
                att = obj.get("attachment") or {}
                # A queued entry is what the person sent while a turn was running, or a notice of the app itself
                if att.get("type") == "queued_command" and att.get("commandMode") != "task-notification":
                    raw_q = att.get("prompt") or ""
                    txt_q, _, _, _ = _extract_claude_blocks(raw_q)
                    clean_q, tag_q = _format_user_content(txt_q)
                    pics_q = images.refs(obj.get("uuid"), raw_q)
                    clean_q = images.marked(clean_q, raw_q)
                    if clean_q:
                        work_so_far(ts_ms)
                        seq += 1
                        messages.append(make_message(seq=seq, role="user", markdown=clean_q, ts_ms=ts_ms, tag=tag_q or "排队发送", image_refs=pics_q))
            elif typ == "user":
                msg = obj.get("message") or {}
                content = msg.get("content")
                if isinstance(content, list):
                    had_result = False
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            had_result = True
                            uid = str(b.get("tool_use_id") or "")
                            if uid and uid in step_by_use_id:
                                res_txt = _tool_result_text(b.get("content"))
                                if res_txt:
                                    step_by_use_id[uid]["output"] = res_txt[:6000]
                                if b.get("is_error"):
                                    step_by_use_id[uid]["is_error"] = True
                    if had_result:
                        _follow_result(turn, ts_ms)
                    if had_result and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                        continue
                raw_u, _, _, _ = _extract_claude_blocks(content)
                clean_u, tag_u = _format_user_content(raw_u)
                tag_u = tag_u or _made_by_app(obj)
                pics_u = images.refs(obj.get("uuid"), content)
                clean_u = images.marked(clean_u, content)
                if not clean_u:
                    if _NOTICE_RE.match(raw_u or ""):      # not shown, but it does start a turn
                        _turn_goes_on(turn, ts_ms)
                    continue
                _follow_user(turn, tag_u, ts_ms)
                work_so_far(ts_ms)
                seq += 1
                messages.append(make_message(seq=seq, role="user", markdown=clean_u, ts_ms=ts_ms, tag=tag_u, image_refs=pics_u))
            elif typ == "assistant":
                msg = obj.get("message") or {}
                m_name = _valid_model(msg.get("model"))
                if m_name:
                    model = m_name
                txt, step_pairs, thoughts, is_ask = _extract_claude_blocks(msg.get("content"))
                pending_thinking.extend(thoughts)
                for uid, st_obj in step_pairs:
                    pending_steps.append(st_obj)
                    if uid:
                        step_by_use_id[uid] = st_obj
                _follow_reply(turn, obj, txt, bool(step_pairs), bool(thoughts), is_ask, ts_ms)
                if txt.strip():
                    if _is_api_error(obj, txt):
                        seq += 1
                        messages.append(
                            make_message(
                                seq=seq,
                                role="error",
                                markdown=txt.strip(),
                                ts_ms=ts_ms,
                                steps=list(pending_steps),
                                thinking="\n\n".join(pending_thinking),
                                model=model,
                                status=STATUS_ERROR,
                            )
                        )
                        pending_steps.clear()
                        pending_thinking.clear()
                    else:
                        seq += 1
                        messages.append(
                            make_message(
                                seq=seq,
                                role="assistant",
                                markdown=txt.strip(),
                                ts_ms=ts_ms,
                                steps=list(pending_steps),
                                thinking="\n\n".join(pending_thinking),
                                model=model,
                                end=turn["answered"],
                            )
                        )
                        pending_steps.clear()
                        pending_thinking.clear()
            else:
                _follow_turn(turn, obj, ts_ms)

        state["seq"] = seq
        state["model"] = model
        state["title"] = title
        state["last_ts"] = last_ts

    def _app_session(self, session_id: str) -> tuple[str, str]:
        """(id the desktop app shows in its page address, title)."""
        info = self._load_registry().get(session_id) or {}
        if not info.get("app_session"):
            self._reg_cache = (0.0, {})
            info = self._load_registry().get(session_id) or {}
        title = str(info.get("title") or "")
        if not title:
            p = self._find_session_file(session_id)
            title = self._tail_summary(p)["title"] if p else ""
        return str(info.get("app_session") or ""), title

    def send_message(
        self,
        session_id: str,
        text: str,
        title: str = "",
        force_clear: bool = False,
        attachments: list[str] | None = None,
        client_id: str = "",
    ) -> dict[str, Any]:
        del client_id
        app_id, known_title = self._app_session(session_id)
        if not app_id:
            return {"ok": False, "code": "session_not_in_app", "error": "这个会话不是在 Claude 桌面版里开的，没法从手机发"}
        started_ms = int(time.time() * 1000)
        res = ax_bridge.claude_send(
            text=text, title=known_title or title, session_id=app_id, force_clear=force_clear, images=attachments,
            arrived=lambda: self.was_delivered(session_id, text, "", started_ms),
        )
        if not res.get("ok"):
            # The window could not tell; the conversation's own record can.
            if res.get("code") in ("submit_unconfirmed", "ax_timeout", "ax_empty", "ax_bad_json") and self._wait_delivered(session_id, text, started_ms):
                res = {**res, "ok": True}
            else:
                return {**res, "ok": False, "code": res.get("code", "ax_failed"), "error": res.get("error") or "Claude 桌面发送失败"}
        astray = self._went_to_another(app_id, text, started_ms)
        if astray:
            other = next((i["title"] for i in self._load_registry().values() if i["app_session"] == astray and i["title"]), "") or "另一个会话"
            return {"ok": False, "code": "wrong_conversation", "error": f"电脑把这条发进了「{other}」，没有发到这里"}
        held = next((r for r in reversed(self.app_log.waiting(app_id)) if r["size"] == size_of(text)), None)
        if held:
            with self._cache_lock:
                self._waiting_text[(app_id, held["at_ms"], held["size"])] = text
                while len(self._waiting_text) > 200:
                    self._waiting_text.pop(next(iter(self._waiting_text)))
        return {
            "ok": True,
            "transport": res.get("transport", "claude_desktop_ax"),
            "queued": False,
            "status": STATUS_RUNNING,
            "switched_session": bool(res.get("switchedSession")),
            "frontmost_unchanged": res.get("frontmostUnchanged"),
            "pasted_images": int(res.get("pastedImages") or 0),
        }

    def _went_to_another(self, app_id: str, text: str, since_ms: int) -> str:
        """Id of the conversation the app really gave our message to, when that is not the one asked for."""
        rows, size = self.app_log.sent(since_ms), size_of(text)
        if any(r["session"] == app_id for r in rows):
            return ""
        return next((r["session"] for r in reversed(rows) if abs(r["size"] - size) <= 1), "")

    def _not_read_yet(self, session_id: str, app_id: str, title: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Messages the app has taken while the turn runs and the model has not read: sent from the phone or typed there."""
        def read(r: dict[str, Any]) -> bool:
            said = [str(m.get("markdown") or "") for m in messages if m.get("role") == "user" and int(m.get("ts_ms") or 0) >= r["at_ms"] - 1500]
            if r["text"]:
                return any(_squash(r["text"]) in _squash(x) for x in said)
            # Typed at the computer: only its length is known, and what is held for the next step is not held for long.
            return any(size_of(x) == r["size"] for x in said) or (r["how"] == "next" and time.time() * 1000 - r["at_ms"] > 120_000)

        rows = self.app_log.waiting(app_id)
        with self._cache_lock:
            for r in rows:
                r["text"] = self._waiting_text.get((app_id, r["at_ms"], r["size"]), "")
        rows = [r for r in rows if not read(r)]
        if (any(r["how"] == "later" and not r["text"] for r in rows) or self.app_log.unsure(app_id)) and platform.system() == "Darwin":
            self._read_app_queue(app_id, title)
        return [
            {
                "id": f"app:{r['at_ms']}-{r['size']}",
                "text": r["text"],
                "chars": r["size"],
                "images": r["images"],
                "at_ms": r["at_ms"],
                "next": r["how"] == "next",
                "acts": ["send_now", "cancel"] if r["how"] == "later" and r["text"] else [],
            }
            for r in rows
        ]

    def _read_app_queue(self, app_id: str, title: str) -> None:
        """Texts typed at the computer are only in the app's window. Look once, not on every poll, and not while waiting for it."""
        with self._cache_lock:
            if time.monotonic() - self._queue_read_at.get(app_id, -60.0) < 15.0:
                return
            self._queue_read_at[app_id] = time.monotonic()

        def look() -> None:
            res = ax_bridge.claude_waiting(app_id, title)
            if not res.get("ok"):
                return
            texts = [str(t) for t in res.get("waiting") or []]
            rows = self.app_log.settle(app_id, [size_of(t) for t in texts])
            with self._cache_lock:
                for r, text in zip(rows, texts):
                    self._waiting_text[(app_id, r["at_ms"], r["size"])] = text

        threading.Thread(target=look, daemon=True, name="claude-queue").start()

    def waiting_action(self, session_id: str, waiting_id: str, action: str) -> dict[str, Any]:
        """Send a message queued in the app now, or take it out."""
        app_id, title = self._app_session(session_id)
        at, _, size = waiting_id.partition(":")[2].partition("-")
        with self._cache_lock:
            text = self._waiting_text.get((app_id, int(at or 0), int(size or 0)), "") if (at + size).isdigit() else ""
        if not text:
            return {"ok": False, "code": "queue_item_not_found", "error": "这条已经不在电脑的排队里了"}
        self.app_log.acting_on(app_id, int(at), int(size))
        res = ax_bridge.claude_waiting(app_id, title, do="send" if action == "send_now" else "remove", text=text)
        return {**res, "cancelled_text": text} if res.get("ok") and action == "cancel" else res

    def was_delivered(self, session_id: str, text: str, client_id: str, since_ms: int, sure: bool = False, others: int = 0) -> bool:
        """sure: some time later, when its length alone may be that of another message. others: how many with the same words
        have gone there since for certain."""
        del client_id
        head = re.sub(r"\s+", "", text)[:60]
        if not head:
            return False
        # While a turn runs, the record gets a message only at the next step. The app's own log has it at once.
        app_id = str((self._load_registry().get(session_id) or {}).get("app_session") or "")
        if not sure and app_id and any(r["session"] == app_id and abs(r["size"] - size_of(text)) <= 1 for r in self.app_log.sent(since_ms)):
            return True

        def says(m: dict[str, Any]) -> bool:
            md = re.sub(r"\s+", "", str(m.get("markdown") or ""))
            return head == md if sure and len(head) < 20 else head in md  # "no" also stands in "no problem"

        res = self.read_session(session_id, limit=40 if sure else 12)
        return sum(1 for m in res.get("messages") or [] if m.get("role") == "user" and int(m.get("ts_ms") or 0) >= since_ms - 1500 and says(m)) > others

    def _wait_delivered(self, session_id: str, text: str, since_ms: int, wait_s: float = 3.0) -> bool:
        deadline = time.monotonic() + wait_s
        while True:
            if self.was_delivered(session_id, text, "", since_ms):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.3)

    def is_busy(self, session_id: str) -> bool:
        p = self._find_session_file(session_id)
        if p:
            app_id = str((self._load_registry().get(session_id) or {}).get("app_session") or "")
            tail = self._tail_summary(p, app_id)
            if tail["status"] == STATUS_RUNNING:
                return True
            if tail["turn"]["answered"] or self._over(app_id):
                return False
            if platform.system() == "Darwin":
                ax_st = ax_bridge.claude_status(ttl=1.5)
                if ax_st.get("ok") and ax_st.get("generating") and not ax_st.get("minimized"):
                    return ax_st.get("activeSession") == (app_id or None)
        return False

    def stop_session(self, session_id: str, title: str = "") -> dict[str, Any]:
        app_id, known_title = self._app_session(session_id)
        if not app_id:
            return {"ok": False, "code": "session_not_in_app", "error": "这个会话不是在 Claude 桌面版里开的，没法从手机停"}
        return ax_bridge.claude_stop(title=known_title or title, session_id=app_id)

    def list_models(self, live: bool = False) -> dict[str, Any]:
        cur = ""
        ax_models: list[str] = []
        if platform.system() == "Darwin":
            ml = ax_bridge.model_list(self.tool, live=live)
            if not live and ml.get("ok") and not ml.get("models"):
                ml_live = ax_bridge.model_list(self.tool, live=True)
                if ml_live.get("ok"):
                    ml = ml_live
            if ml.get("ok"):
                cur = str(ml.get("currentModel") or "").strip()
                ax_models = [str(x).strip() for x in (ml.get("models") or []) if str(x).strip()]
        seen_keys: set[str] = set()
        merged: list[str] = []
        if ax_models:
            for m in ax_models:
                bk = _base_model_key(m) or m.lower()
                if bk not in seen_keys:
                    seen_keys.add(bk)
                    merged.append(m)
            if cur:
                ck = _base_model_key(cur) or cur.lower()
                if ck not in seen_keys:
                    merged.insert(0, cur)
            return {"ok": True, "tool": self.tool, "current_model": cur, "models": merged}
        # Fallback only when live desktop menu is unavailable (e.g. non-macOS or app closed)
        if cur:
            seen_keys.add(_base_model_key(cur) or cur.lower())
            merged.append(cur)
        try:
            for s in self.list_sessions(30):
                raw = model_name(s.get("model"))
                rk = _base_model_key(raw) or raw.lower()
                if raw and rk not in seen_keys:
                    seen_keys.add(rk)
                    merged.append(raw)
        except Exception:
            pass
        return {"ok": True, "tool": self.tool, "current_model": cur, "models": merged}

    def create_session(self, text: str, title: str = "", attachments: list[str] | None = None, model: str = "", mode: str = "") -> dict[str, Any]:
        del title, mode
        res = ax_bridge.claude_new(text=text, images=attachments, model=model)
        if not res.get("ok"):
            return {"ok": False, "code": res.get("code", "ax_failed"), "error": res.get("error") or "Claude 桌面新建对话失败"}
        out: dict[str, Any] = {
            "ok": True,
            "session_id": self._cli_id(str(res.get("sessionId") or "")),
            "transport": res.get("transport", "claude_desktop_ax"),
            "selected_model": str(res.get("selectedModel") or ""),
        }
        if res.get("modelWarning"):
            out["model_warning"] = str(res["modelWarning"])
        return out

    def _cli_id(self, app_id: str, wait_s: float = 2.5) -> str:
        """The id the phone uses for the conversation the app just created (the app records it a moment later)."""
        deadline = time.monotonic() + wait_s
        while app_id:
            self._reg_cache = (0.0, {})
            for cid, info in self._load_registry().items():
                if info.get("app_session") == app_id:
                    return cid
            if time.monotonic() >= deadline:
                break
            time.sleep(0.3)
        return ""
