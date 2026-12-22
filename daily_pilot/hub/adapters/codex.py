"""Codex Desktop (com.openai.codex) adapter with full diffs, command outputs, reasoning, and live AX control."""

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
import uuid
from pathlib import Path
from typing import Any

from daily_pilot.hub import ax_bridge, codex_queue, images
from daily_pilot.hub.models import (
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_RUNNING,
    clean_preview,
    make_message,
    make_session,
    make_step,
    slice_messages,
)

_HEARTBEAT_RE = re.compile(r"<heartbeat>.*?</heartbeat>", re.S | re.I)
_XML_TAG_RE = re.compile(r"<[^>]+>")


def _latest_db(base: Path, pattern: str) -> Path | None:
    if not base.is_dir():
        return None
    matches = sorted(base.glob(pattern), key=lambda p: p.name, reverse=True)
    return matches[0] if matches else None


def _clean_codex_title(name: str, title: str, first_msg: str) -> str:
    n = (name or "").strip()
    if n:
        return n
    for cand in (title, first_msg):
        if not cand:
            continue
        s = _HEARTBEAT_RE.sub("", cand)
        s = _XML_TAG_RE.sub(" ", s)
        s = re.sub(r"\s+", " ", s).strip()
        if s and not s.startswith("# AGENTS"):
            return s[:60]
    return "Codex 对话"


def _heartbeat(raw: str) -> tuple[str, str]:
    """(text, tag) of a scheduled run: Codex wraps its instructions and its result in XML meant for itself."""
    if not raw.lstrip().startswith("<heartbeat>"):
        return raw, ""

    def part(tag: str) -> str:
        m = re.search(rf"<{tag}>(.*?)</{tag}>", raw, re.S)
        return m.group(1).strip() if m else ""

    if part("instructions"):
        return part("instructions"), "定时任务"
    quiet = part("decision") == "DONT_NOTIFY"
    return part("message") or ("没有需要你处理的" if quiet else raw.strip()), "定时任务 · 不用处理" if quiet else "定时任务"


def _clean_codex_user_text(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("# Files mentioned by the user:") and "## My request:" in s:
        req = s.split("## My request:", 1)[1].strip()
        return f"[已附图片] {req}" if req else "[已附图片]"
    return s


def _extract_item_text(obj: dict[str, Any]) -> str:
    if isinstance(obj.get("text"), str):
        return obj["text"]
    content = obj.get("content")
    if isinstance(content, list):
        parts = []
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") in ("text", "input_text", "output_text"):
                parts.append(str(blk.get("text") or ""))
        return "\n".join(parts).strip()
    return ""


def _extract_reasoning_text(obj: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("summary", "content"):
        val = obj.get(key)
        if isinstance(val, list):
            for x in val:
                if isinstance(x, str) and x.strip():
                    parts.append(x.strip())
                elif isinstance(x, dict) and str(x.get("text") or "").strip():
                    parts.append(str(x["text"]).strip())
        elif isinstance(val, str) and val.strip():
            parts.append(val.strip())
    return "\n".join(parts).strip()


def _codex_steps_from_item(item_type: str, obj: dict[str, Any]) -> list[dict[str, Any]]:
    if item_type == "commandExecution":
        cmd = str(obj.get("command") or "")
        short_cmd = cmd
        if short_cmd.startswith("/bin/zsh -lc "):
            short_cmd = short_cmd[len("/bin/zsh -lc ") :].strip("\"'")
        exit_code = obj.get("exitCode")
        if exit_code is not None:
            try:
                exit_code = int(exit_code)
            except (TypeError, ValueError):
                exit_code = None
        output = str(obj.get("aggregatedOutput") or obj.get("stdout") or "")
        return [
            make_step(
                "命令",
                short_cmd[:110] or "执行命令",
                kind="cmd",
                detail=short_cmd,
                output=output,
                exit_code=exit_code,
                is_error=(exit_code is not None and exit_code != 0) or str(obj.get("status") or "") == "failed",
            )
        ]
    if item_type == "fileChange":
        changes = obj.get("changes") or []
        out: list[dict[str, Any]] = []
        if isinstance(changes, list) and changes:
            for ch in changes[:10]:
                if not isinstance(ch, dict):
                    continue
                fp = str(ch.get("path") or "")
                diff = str(ch.get("diff") or "")
                name = Path(fp).name if fp else "文件"
                out.append(make_step("改文件", name, kind="diff", diff=diff, file_path=fp))
        if not out:
            out.append(make_step("改文件", "修改文件", kind="diff"))
        return out
    if item_type == "mcpToolCall":
        tool_name = str(obj.get("tool") or obj.get("name") or "工具调用")
        server = str(obj.get("server") or "")
        label = f"{server}.{tool_name}" if server else tool_name
        args = obj.get("arguments")
        detail = json.dumps(args, ensure_ascii=False, indent=2) if args else ""
        res = obj.get("result") or obj.get("error") or ""
        output = json.dumps(res, ensure_ascii=False, indent=2) if isinstance(res, (dict, list)) else str(res)
        return [make_step("MCP", label, kind="mcp", detail=detail, output=output, is_error=bool(obj.get("error")))]
    if item_type == "webSearch":
        q = str(obj.get("query") or "网页搜索")
        return [make_step("搜索", q, kind="search", detail=q)]
    if item_type == "collabAgentToolCall":
        return [make_step("协作", str(obj.get("tool") or "子智能体"), kind="agent")]
    if item_type == "imageView":
        return [make_step("看图", "查看图片", kind="read")]
    if item_type == "imageGeneration":
        return [make_step("生图", str(obj.get("prompt") or "生成图片"), kind="tool")]
    return [make_step(item_type, item_type, kind="tool")]


def _open_ro(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.5)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only=ON")
    except sqlite3.Error:
        pass
    return con


def _cap_codex_steps(steps: list[dict[str, Any]], limit: int = 24) -> list[dict[str, Any]]:
    if len(steps) <= limit:
        return steps
    skipped = len(steps) - limit
    return [make_step("汇总", f"此前还有 {skipped} 步操作", kind="tool")] + steps[-limit:]


class CodexAdapter:
    tool = "codex"

    def __init__(self, codex_home: Path | None = None) -> None:
        if codex_home:
            self.codex_home = Path(codex_home)
        else:
            env = os.environ.get("CODEX_HOME", "").strip()
            self.codex_home = Path(env).expanduser() if env else (Path.home() / ".codex")
        self._cache_lock = threading.Lock()
        self._read_cache: dict[str, dict[str, Any]] = {}
        self._has_updated_col_cache: dict[str, bool] = {}

    @property
    def state_db(self) -> Path | None:
        return _latest_db(self.codex_home, "state_*.sqlite")

    @property
    def history_db(self) -> Path | None:
        return _latest_db(self.codex_home, "thread_history_*.sqlite")

    def detect(self) -> dict[str, Any]:
        installed = self.state_db is not None or self.history_db is not None
        ax_st = ax_bridge.codex_status(ttl=3.0) if platform.system() == "Darwin" else {"ok": False, "running": False}
        return {
            "tool": self.tool,
            "installed": installed,
            "running": bool(ax_st.get("running")),
            "can_send": bool(ax_st.get("ok") and ax_st.get("hasComposer")),
            "send_mode": "native",
        }

    def _project_map(self, con: sqlite3.Connection) -> dict[str, str]:
        try:
            rows = con.execute("SELECT id, name FROM projects").fetchall()
            return {str(r["id"]): str(r["name"] or "") for r in rows}
        except sqlite3.Error:
            return {}

    def _latest_turn_status(self, thread_ids: list[str], con: sqlite3.Connection | None = None) -> dict[str, tuple[str, str]]:
        if not thread_ids:
            return {}
        hdb = self.history_db
        if con is None and not hdb:
            return {}
        out: dict[str, tuple[str, str]] = {}

        def _query(c: sqlite3.Connection) -> None:
            if len(thread_ids) == 1:
                tid = thread_ids[0]
                row = c.execute(
                    "SELECT status, error_json FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                if row:
                    out[tid] = (str(row["status"] or ""), str(row["error_json"] or ""))
                return
            ph = ",".join("?" for _ in thread_ids)
            rows = c.execute(
                f"""
                SELECT tt.thread_id, tt.status, tt.error_json
                FROM thread_turns tt
                JOIN (
                    SELECT thread_id, MAX(rollout_ordinal) AS max_ord
                    FROM thread_turns
                    WHERE thread_id IN ({ph})
                    GROUP BY thread_id
                ) m ON tt.thread_id = m.thread_id AND tt.rollout_ordinal = m.max_ord
                """,
                thread_ids,
            ).fetchall()
            for r in rows:
                out[str(r["thread_id"])] = (str(r["status"] or ""), str(r["error_json"] or ""))

        try:
            if con is not None:
                _query(con)
            elif hdb is not None:
                with contextlib.closing(_open_ro(hdb)) as owned:
                    _query(owned)
        except Exception:
            pass
        return out

    def _latest_agent_previews(self, hdb: Path, thread_ids: list[str]) -> dict[str, str]:
        if not thread_ids:
            return {}
        out: dict[str, str] = {}
        try:
            with contextlib.closing(_open_ro(hdb)) as con:
                ph = ",".join("?" for _ in thread_ids)
                rows = con.execute(
                    f"""
                    SELECT ti.thread_id, ti.item_json
                    FROM thread_items ti
                    JOIN (
                        SELECT thread_id, MAX(rollout_ordinal) AS max_ord
                        FROM thread_items
                        WHERE item_type='agentMessage' AND thread_id IN ({ph})
                        GROUP BY thread_id
                    ) m ON ti.thread_id = m.thread_id AND ti.rollout_ordinal = m.max_ord
                    """,
                    thread_ids,
                ).fetchall()
            for r in rows:
                if r["item_json"]:
                    try:
                        out[str(r["thread_id"])] = _extract_item_text(json.loads(r["item_json"]))
                    except (json.JSONDecodeError, TypeError, ValueError):
                        continue
        except Exception:
            pass
        return out

    def list_sessions(self, limit: int = 35) -> list[dict[str, Any]]:
        sdb = self.state_db
        if not sdb:
            return []
        ax_st = ax_bridge.codex_status(ttl=2.0) if platform.system() == "Darwin" else {}
        can_send = bool(ax_st.get("ok"))
        rows: list[sqlite3.Row] = []
        proj_map: dict[str, str] = {}
        try:
            with contextlib.closing(_open_ro(sdb)) as con:
                proj_map = self._project_map(con)
                cols = {str(r[1]) for r in con.execute("PRAGMA table_info(threads)").fetchall()}
                sel_cols = [
                    "id", "name", "title", "first_user_message", "preview", "cwd", "is_pinned",
                    "COALESCE(recency_at_ms, updated_at_ms, 0) AS upd_ms",
                ]
                for opt in ("project_id", "model", "reasoning_effort", "approval_mode"):
                    if opt in cols:
                        sel_cols.append(opt)
                where = ["COALESCE(archived, 0) = 0"]
                if "thread_source" in cols:
                    where.append("COALESCE(thread_source, '') != 'subagent'")
                rows = con.execute(
                    f"SELECT {', '.join(sel_cols)} FROM threads WHERE {' AND '.join(where)} "
                    "ORDER BY COALESCE(recency_at_ms, updated_at_ms, 0) DESC LIMIT ?",
                    (max(limit, 35),),
                ).fetchall()
        except Exception:
            return []

        ids = [str(r["id"]) for r in rows]
        turn_map = self._latest_turn_status(ids)
        hdb = self.history_db
        preview_map = self._latest_agent_previews(hdb, ids) if hdb else {}
        sessions: list[dict[str, Any]] = []
        for r in rows:
            keys = r.keys()
            tid = str(r["id"])
            title = _clean_codex_title(str(r["name"] or ""), str(r["title"] or ""), str(r["first_user_message"] or ""))
            t_status, t_err = turn_map.get(tid, ("", ""))
            status = STATUS_RUNNING if t_status == "inProgress" else (STATUS_ERROR if (t_status == "failed" or t_err) else STATUS_IDLE)
            preview = preview_map.get(tid) or str(r["preview"] or "")
            pid = str(r["project_id"] or "") if "project_id" in keys else ""
            proj = proj_map.get(pid) or Path(str(r["cwd"] or "")).name or "默认项目"
            mdl = str(r["model"] or "") if "model" in keys else ""
            eff = str(r["reasoning_effort"] or "") if "reasoning_effort" in keys else ""
            mode = eff or (str(r["approval_mode"] or "") if "approval_mode" in keys else "")
            sessions.append(
                make_session(
                    tool=self.tool,
                    session_id=tid,
                    title=title,
                    project=proj,
                    model=mdl,
                    mode=mode,
                    status=status,
                    last_preview=preview,
                    updated_ms=int(r["upd_ms"] or 0),
                    can_send=can_send,
                    send_mode="native",
                    pinned=bool(r["is_pinned"]),
                )
            )
            if len(sessions) >= limit:
                break
        return sessions

    def _apply_codex_row(
        self,
        row: sqlite3.Row,
        messages: list[dict[str, Any]],
        pending_steps: list[dict[str, Any]],
        pending_thinking: list[str],
        seq: int,
        model: str,
    ) -> int:
        itype = str(row["item_type"] or "")
        ts_ms = int(row["created_at_ms"] or 0)
        try:
            obj = json.loads(row["item_json"] or "{}")
        except json.JSONDecodeError:
            return seq
        if itype == "userMessage":
            pics = images.refs(obj.get("id"), obj.get("content"))
            txt, tag = _heartbeat(images.marked(_clean_codex_user_text(_extract_item_text(obj)), obj.get("content")))
            if not txt:
                return seq
            if pending_steps or pending_thinking:
                seq += 1
                messages.append(
                    make_message(
                        seq=seq,
                        role="assistant",
                        markdown="",
                        ts_ms=ts_ms,
                        steps=_cap_codex_steps(list(pending_steps)),
                        thinking="\n\n".join(pending_thinking),
                        model=model,
                    )
                )
                pending_steps.clear()
                pending_thinking.clear()
            seq += 1
            messages.append(make_message(seq=seq, role="user", markdown=txt, ts_ms=ts_ms, tag=tag, image_refs=pics))
        elif itype == "agentMessage":
            txt, tag = _heartbeat(_extract_item_text(obj).strip())
            if txt:
                seq += 1
                messages.append(
                    make_message(
                        seq=seq,
                        role="assistant",
                        markdown=txt,
                        ts_ms=ts_ms,
                        steps=_cap_codex_steps(list(pending_steps)),
                        thinking="\n\n".join(pending_thinking),
                        model=model,
                        tag=tag,
                        end=obj.get("phase") == "final_answer",
                    )
                )
                pending_steps.clear()
                pending_thinking.clear()
        elif itype == "reasoning":
            th = _extract_reasoning_text(obj)
            if th:
                pending_thinking.append(th)
        elif itype in ("commandExecution", "fileChange", "mcpToolCall", "webSearch", "collabAgentToolCall", "imageView", "imageGeneration"):
            pending_steps.extend(_codex_steps_from_item(itype, obj))
        return seq

    def load_image(self, session_id: str, message_id: str, n: int) -> bytes | None:
        hdb = self.history_db
        if not hdb:
            return None
        with contextlib.closing(_open_ro(hdb)) as con:
            row = con.execute("SELECT item_json FROM thread_items WHERE thread_id=? AND item_id=?", (session_id, message_id)).fetchone()
        return images.nth(json.loads(row["item_json"] or "{}").get("content"), n) if row else None

    def read_session(
        self,
        session_id: str,
        limit: int = 40,
        after_seq: int = 0,
        from_seq: int = 0,
        before_seq: int = 0,
    ) -> dict[str, Any]:
        hdb = self.history_db
        sdb = self.state_db
        if not hdb:
            return {"ok": False, "error": "未找到 Codex 历史数据库"}

        title = "Codex 对话"
        proj = "默认项目"
        model = ""
        mode = ""
        upd_ms = 0
        if sdb:
            try:
                with contextlib.closing(_open_ro(sdb)) as con_s:
                    pmap = self._project_map(con_s)
                    try:
                        tr = con_s.execute(
                            "SELECT name, title, first_user_message, cwd, project_id, model, reasoning_effort, COALESCE(recency_at_ms, updated_at_ms, 0) AS upd_ms FROM threads WHERE id=?",
                            (session_id,),
                        ).fetchone()
                    except sqlite3.Error:
                        tr = con_s.execute(
                            "SELECT name, title, first_user_message, cwd, COALESCE(recency_at_ms, updated_at_ms, 0) AS upd_ms FROM threads WHERE id=?",
                            (session_id,),
                        ).fetchone()
                if tr:
                    ks = tr.keys()
                    title = _clean_codex_title(str(tr["name"] or ""), str(tr["title"] or ""), str(tr["first_user_message"] or ""))
                    upd_ms = int(tr["upd_ms"] or 0)
                    pid = str(tr["project_id"] or "") if "project_id" in ks else ""
                    proj = pmap.get(pid) or Path(str(tr["cwd"] or "")).name or "默认项目"
                    model = str(tr["model"] or "") if "model" in ks else ""
                    mode = str(tr["reasoning_effort"] or "") if "reasoning_effort" in ks else ""
            except Exception:
                pass

        try:
            with contextlib.closing(_open_ro(hdb)) as con:
                turn_map = self._latest_turn_status([session_id], con=con)
                t_status, t_err = turn_map.get(session_id, ("", ""))
                status = STATUS_RUNNING if t_status == "inProgress" else (STATUS_ERROR if (t_status == "failed" or t_err) else STATUS_IDLE)

                hdb_key = str(hdb)
                has_upd_col = self._has_updated_col_cache.get(hdb_key)
                if has_upd_col is None:
                    cols = {str(r[1]) for r in con.execute("PRAGMA table_info(thread_items)").fetchall()}
                    has_upd_col = "updated_at_ordinal" in cols
                    self._has_updated_col_cache[hdb_key] = has_upd_col

                if has_upd_col:
                    meta_row = con.execute(
                        """
                        SELECT
                            (SELECT MAX(rollout_ordinal) FROM thread_items WHERE thread_id=?),
                            (SELECT MAX(updated_at_ordinal) FROM thread_items WHERE thread_id=?)
                        """,
                        (session_id, session_id),
                    ).fetchone()
                else:
                    meta_row = con.execute(
                        """
                        SELECT
                            (SELECT MAX(rollout_ordinal) FROM thread_items WHERE thread_id=?),
                            (SELECT COUNT(*) FROM thread_items WHERE thread_id=?)
                        """,
                        (session_id, session_id),
                    ).fetchone()
                max_ord = int(meta_row[0]) if (meta_row and meta_row[0] is not None) else -1
                max_upd = int(meta_row[1]) if (meta_row and meta_row[1] is not None) else -1
                upd_expr = "updated_at_ordinal" if has_upd_col else "rollout_ordinal AS updated_at_ordinal"

                with self._cache_lock:
                    cached = self._read_cache.get(session_id)
                    if cached and cached["hdb"] == hdb_key and cached["model"] == model and cached["max_ord"] == max_ord and cached["max_upd"] == max_upd:
                        base_messages = cached["messages"]
                        pending_steps = cached["pending_steps"]
                        pending_thinking = cached["pending_thinking"]
                        seq = cached["seq"]
                        can_use_inc = True
                        need_full = False
                    elif cached and cached["hdb"] == hdb_key and cached["model"] == model and max_ord >= cached["max_ord"] and max_upd > cached["max_upd"]:
                        base_messages = None
                        pending_steps = None
                        pending_thinking = None
                        seq = 0
                        can_use_inc = True
                        need_full = False
                    else:
                        base_messages = None
                        pending_steps = None
                        pending_thinking = None
                        seq = 0
                        can_use_inc = False
                        need_full = True

                if need_full:
                    items = con.execute(
                        f"""
                        SELECT rollout_ordinal, item_type, item_json, created_at_ms, {upd_expr}
                        FROM thread_items
                        WHERE thread_id=?
                        ORDER BY rollout_ordinal ASC
                        """,
                        (session_id,),
                    )
                    c_msgs: list[dict[str, Any]] = []
                    c_steps: list[dict[str, Any]] = []
                    c_think: list[str] = []
                    c_seq = 0
                    for row in items:
                        c_seq = self._apply_codex_row(row, c_msgs, c_steps, c_think, c_seq, model)
                    with self._cache_lock:
                        if session_id not in self._read_cache and len(self._read_cache) >= 12:
                            self._read_cache.pop(next(iter(self._read_cache)))
                        self._read_cache[session_id] = {
                            "hdb": hdb_key,
                            "model": model,
                            "max_ord": max_ord,
                            "max_upd": max_upd,
                            "messages": c_msgs,
                            "pending_steps": c_steps,
                            "pending_thinking": c_think,
                            "seq": c_seq,
                        }
                    base_messages = c_msgs
                    pending_steps = c_steps
                    pending_thinking = c_think
                    seq = c_seq
                elif can_use_inc and base_messages is None:
                    prev_max_ord = cached["max_ord"] if cached else -1
                    prev_max_upd = cached["max_upd"] if cached else -1
                    if has_upd_col:
                        delta_rows = con.execute(
                            """
                            SELECT rollout_ordinal, item_type, item_json, created_at_ms, updated_at_ordinal
                            FROM thread_items
                            WHERE thread_id=? AND (updated_at_ordinal > ? OR rollout_ordinal > ?)
                            ORDER BY rollout_ordinal ASC
                            """,
                            (session_id, prev_max_upd, prev_max_ord),
                        ).fetchall()
                    else:
                        delta_rows = con.execute(
                            """
                            SELECT rollout_ordinal, item_type, item_json, created_at_ms, rollout_ordinal AS updated_at_ordinal
                            FROM thread_items
                            WHERE thread_id=? AND rollout_ordinal > ?
                            ORDER BY rollout_ordinal ASC
                            """,
                            (session_id, prev_max_ord),
                        ).fetchall()
                    in_place_old = any(int(r["rollout_ordinal"]) <= prev_max_ord for r in delta_rows)
                    if in_place_old:
                        items = con.execute(
                            f"""
                            SELECT rollout_ordinal, item_type, item_json, created_at_ms, {upd_expr}
                            FROM thread_items
                            WHERE thread_id=?
                            ORDER BY rollout_ordinal ASC
                            """,
                            (session_id,),
                        )
                        c_msgs = []
                        c_steps = []
                        c_think = []
                        c_seq = 0
                        for row in items:
                            c_seq = self._apply_codex_row(row, c_msgs, c_steps, c_think, c_seq, model)
                    else:
                        c_msgs = list(cached["messages"])
                        c_steps = list(cached["pending_steps"])
                        c_think = list(cached["pending_thinking"])
                        c_seq = int(cached["seq"])
                        for row in delta_rows:
                            c_seq = self._apply_codex_row(row, c_msgs, c_steps, c_think, c_seq, model)
                    with self._cache_lock:
                        self._read_cache[session_id] = {
                            "hdb": hdb_key,
                            "model": model,
                            "max_ord": max_ord,
                            "max_upd": max_upd,
                            "messages": c_msgs,
                            "pending_steps": c_steps,
                            "pending_thinking": c_think,
                            "seq": c_seq,
                        }
                    base_messages = c_msgs
                    pending_steps = c_steps
                    pending_thinking = c_think
                    seq = c_seq
        except Exception as exc:
            return {"ok": False, "error": f"读取 Codex 会话失败：{exc}"}

        # Cached lists are replaced on updates. The common read-only poll only
        # needs a small slice, so copy the history only for synthetic tail rows.
        messages = base_messages or []
        if pending_steps or pending_thinking or (status == STATUS_ERROR and t_err):
            messages = list(messages)
        if pending_steps or pending_thinking:
            seq += 1
            messages.append(
                make_message(
                    seq=seq,
                    role="assistant",
                    markdown="正在执行…" if status == STATUS_RUNNING else "",
                    ts_ms=messages[-1]["ts_ms"] if messages else upd_ms,
                    steps=_cap_codex_steps(list(pending_steps)),
                    thinking="\n\n".join(pending_thinking),
                    model=model,
                    status=STATUS_RUNNING if status == STATUS_RUNNING else STATUS_DONE,
                )
            )
        if status == STATUS_ERROR and t_err:
            seq += 1
            messages.append(make_message(seq=seq, role="error", markdown=t_err[:600], ts_ms=upd_ms, status=STATUS_ERROR))

        ax_st = ax_bridge.codex_status(ttl=4.0) if platform.system() == "Darwin" else {}
        can_send = bool(ax_st.get("ok"))

        sliced, meta = slice_messages(
            messages, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq
        )

        try:
            waiting = codex_queue.pending(self.codex_home, session_id)
        except (sqlite3.Error, OSError):
            waiting = []
        return {
            "ok": True,
            "waiting": [{**w, "id": f"app:{w['id']}", "chars": len(w["text"]), "next": False, "acts": ["cancel"]} for w in waiting],
            "session": make_session(
                tool=self.tool,
                session_id=session_id,
                title=title,
                project=proj,
                model=model,
                mode=mode,
                status=status,
                last_preview=clean_preview(messages[-1]["markdown"] if messages else ""),
                updated_ms=upd_ms,
                can_send=can_send,
                send_mode="native",
            ),
            "messages": sliced,
            "status": status,
            "can_send": can_send,
            "send_hint": "" if can_send else "请确认 Codex 桌面版已打开",
            **meta,
        }

    def is_busy(self, session_id: str) -> bool:
        tm = self._latest_turn_status([session_id])
        return tm.get(session_id, ("", ""))[0] == "inProgress"

    def _title_of(self, session_id: str) -> str:
        if not self.state_db:
            return ""
        try:
            with contextlib.closing(_open_ro(self.state_db)) as con:
                tr = con.execute("SELECT name, title, first_user_message FROM threads WHERE id=?", (session_id,)).fetchone()
        except sqlite3.Error:
            return ""
        return _clean_codex_title(str(tr["name"] or ""), str(tr["title"] or ""), str(tr["first_user_message"] or "")) if tr else ""

    def send_message(
        self,
        session_id: str,
        text: str,
        title: str = "",
        force_clear: bool = False,
        attachments: list[str] | None = None,
        client_id: str = "",
    ) -> dict[str, Any]:
        client_id = client_id or str(uuid.uuid4())
        try:
            qid = codex_queue.add(self.codex_home, session_id, text, attachments, client_id)
        except codex_queue.CodexNoAnswer as exc:
            return {"ok": False, "code": "submit_unconfirmed", "error": f"没收到 Codex 的确认，先看一眼对话：{exc}"}
        except codex_queue.CodexQueueError as exc:
            if platform.system() != "Darwin":
                return {"ok": False, "code": "send_failed", "error": f"Codex 没有接收：{exc}"}
            # An older Codex without the queue: type into the window instead.
            res = ax_bridge.codex_send(text=text, title=title or self._title_of(session_id), force_clear=force_clear, images=attachments)
            if not res.get("ok"):
                res.setdefault("error", "Codex 桌面发送失败")
            return res
        done = {"ok": True, "transport": "codex_native", "queued": False, "status": STATUS_RUNNING, "frontmost_unchanged": True}
        # A running conversation takes it when its turn ends; anything else is woken up, which shows no window.
        if codex_queue.wait_taken(self.codex_home, qid, 0.6) or self.is_busy(session_id):
            return done
        # After a stop the app leaves its queue paused until something is sent from its own text box.
        paused = self._latest_turn_status([session_id]).get(session_id, ("", ""))[0] == "interrupted"
        codex_queue.wake(session_id)
        if codex_queue.wait_taken(self.codex_home, qid, 1.0 if paused else 6.0):
            return done
        handed_over = {**done, "queued": True, "message": "已交给 Codex，会话在电脑上打开后发送"}
        if platform.system() != "Darwin":
            return handed_over
        with ax_bridge.screen("com.openai.codex") as scr:
            if not scr.hold:
                self._show(session_id)
                scr.touched = True
                if codex_queue.wait_taken(self.codex_home, qid, 1.2 if paused else 5.0):
                    return {**done, "frontmost_unchanged": False}
            # From here on the message must not be in two places: take it back before typing or holding it.
            try:
                taken_back = codex_queue.delete(self.codex_home, session_id, qid)
            except codex_queue.CodexQueueError:
                taken_back = False
            if not taken_back:
                return done if codex_queue.wait_taken(self.codex_home, qid, 0.5) else handed_over
            if scr.hold:
                return ax_bridge.held(scr.hold)
            res = ax_bridge.codex_send(
                text=text, title=self._title_of(session_id) or title, force_clear=force_clear, images=attachments, on_screen=True
            )
        if res.get("ok"):
            return {**done, "transport": res.get("transport", "codex_desktop_ax"), "frontmost_unchanged": False}
        return {**res, "ok": False, "code": res.get("code") or "open_failed", "error": res.get("error") or "Codex 没能打开这个会话"}

    def waiting_action(self, session_id: str, waiting_id: str, action: str) -> dict[str, Any]:
        """Take a message out of Codex's own queue."""
        qid = waiting_id.partition(":")[2]
        text = next((w["text"] for w in codex_queue.pending(self.codex_home, session_id) if w["id"] == qid), None)
        if text is None:
            return {"ok": False, "code": "queue_item_not_found", "error": "这条已经不在 Codex 的排队里了"}
        if action != "cancel":
            return {"ok": False, "code": "unsupported", "error": "Codex 排着的消息要等这轮结束"}
        try:
            gone = codex_queue.delete(self.codex_home, session_id, qid)
        except codex_queue.CodexQueueError as exc:
            return {"ok": False, "code": "send_failed", "error": f"没撤成：{exc}"}
        return {"ok": True, "cancelled_text": text} if gone else {"ok": False, "code": "queue_item_not_found", "error": "这条刚被 Codex 取走了"}

    @staticmethod
    def _show(session_id: str) -> None:
        subprocess.run(["open", "-g", f"codex://threads/{session_id}"], capture_output=True, timeout=8)

    def was_delivered(self, session_id: str, text: str, client_id: str, since_ms: int) -> bool:
        del text, since_ms
        if not client_id or not self.history_db:
            return False
        with contextlib.closing(_open_ro(self.history_db)) as con:
            rows = con.execute(
                "SELECT item_json FROM thread_items WHERE thread_id=? AND item_type='userMessage' ORDER BY rollout_ordinal DESC LIMIT 12",
                (session_id,),
            ).fetchall()
        return any(client_id in str(r["item_json"] or "") for r in rows)

    def stop_session(self, session_id: str, title: str = "") -> dict[str, Any]:
        """Codex has no outside way to stop a turn, so its own stop button is pressed, on this conversation only."""
        want = title or self._title_of(session_id)
        res = self._press_stop(session_id, want)
        if res.get("ok") or res.get("code") not in ("not_displayed", "still_running"):
            return res
        with ax_bridge.screen("com.openai.codex") as scr:
            if scr.hold:
                return ax_bridge.held(scr.hold)
            self._show(session_id)
            scr.touched = True
            for _ in range(6):
                time.sleep(0.6)
                res = self._press_stop(session_id, want)
                if res.get("ok") or res.get("code") not in ("not_displayed", "not_generating", "still_running"):
                    break
        return res

    def _press_stop(self, session_id: str, title: str) -> dict[str, Any]:
        """The button takes the press even while the page behind it is not ready, so the turn itself has to confirm."""
        res = ax_bridge.codex_stop(title=title)
        if not res.get("ok"):
            return res
        for _ in range(8):
            if not self.is_busy(session_id):
                return res
            time.sleep(0.2)
        return {"ok": False, "code": "still_running", "error": "点了停止，但 Codex 还在跑"}

    def list_models(self, live: bool = False) -> dict[str, Any]:
        """Names from Codex's own list; the menu on the computer is never opened for this."""
        merged: list[str] = []
        if live:
            with contextlib.suppress(codex_queue.CodexQueueError):
                merged = [name for name, _ in codex_queue.models(self.codex_home)]
        if not merged:
            try:
                raw = json.loads((self.codex_home / "models_cache.json").read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                raw = {}
            for item in (raw.get("models") if isinstance(raw, dict) else raw) or []:
                if isinstance(item, dict) and str(item.get("visibility") or "").strip().lower() != "hide":
                    merged.append(str(item.get("display_name") or item.get("slug") or item.get("id") or "").strip())
        cur = ""
        if platform.system() == "Darwin":
            ml = ax_bridge.model_list(self.tool)
            cur = str(ml.get("currentModel") or "").strip() if ml.get("ok") else ""

        def key(v: str) -> str:
            return re.sub(r"[\W_]+", "", v.lower())

        seen: set[str] = set()
        out = []
        for m in ([cur] if cur else []) + merged:
            if m and key(m) and key(m) not in seen:
                seen.add(key(m))
                out.append(m)
        return {"ok": True, "tool": self.tool, "current_model": cur, "models": out}

    def _last_settings(self) -> tuple[str, dict[str, Any], str]:
        """(folder, model and permissions, model id) of the conversation the user started last in the app."""
        row = None
        if self.state_db:
            with contextlib.suppress(sqlite3.Error), contextlib.closing(_open_ro(self.state_db)) as con:
                row = con.execute(
                    "SELECT cwd, model, reasoning_effort, approval_mode, sandbox_policy FROM threads "
                    "WHERE source='vscode' AND thread_source='user' AND COALESCE(model, '') != '' AND archived=0 "
                    "ORDER BY COALESCE(recency_at_ms, updated_at_ms, 0) DESC LIMIT 1"
                ).fetchone()
        if not row:
            return str(Path.home()), {}, ""
        out: dict[str, Any] = {"model": str(row["model"])}
        if row["reasoning_effort"]:
            out["effort"] = str(row["reasoning_effort"])
        if '"disabled"' in str(row["sandbox_policy"]) or "danger-full-access" in str(row["sandbox_policy"]):
            out["sandboxPolicy"] = {"type": "dangerFullAccess"}
            if row["approval_mode"] in ("never", "on-request", "untrusted"):
                out["approvalPolicy"] = str(row["approval_mode"])
        cwd = str(row["cwd"] or "")
        return (cwd if Path(cwd).is_dir() else str(Path.home())), out, str(row["model"])

    def create_session(
        self, text: str, title: str = "", attachments: list[str] | None = None, model: str = "", mode: str = "", client_id: str = ""
    ) -> dict[str, Any]:
        del mode
        cwd, settings, picked = self._last_settings()
        warning = ""
        try:
            if model:
                def key(v: str) -> str:
                    return re.sub(r"[\W_]+", "", v.lower())

                hit = next((mid for name, mid in codex_queue.models(self.codex_home) if key(model) in (key(name), key(mid))), "")
                if hit:
                    settings["model"] = picked = hit
                else:
                    warning = f"Codex 没有「{model}」，已用当前模型"
            name = title.strip() or re.sub(r"\s+", " ", text).strip()[:40] or "图片"
            tid = codex_queue.start_thread(self.codex_home, name, cwd, settings)
        except codex_queue.CodexQueueError:
            return self._create_in_window(text, attachments, model)
        res = self.send_message(tid, text, title=name, attachments=attachments, client_id=client_id)
        if not res.get("ok"):
            return res
        out = {**res, "session_id": tid, "selected_model": picked}
        if warning:
            out["model_warning"] = warning
        return out

    def _create_in_window(self, text: str, attachments: list[str] | None, model: str) -> dict[str, Any]:
        """For a Codex whose local service cannot start threads."""
        if platform.system() != "Darwin":
            return {"ok": False, "code": "create_failed", "error": "Codex 没能新建会话"}
        started_ms = int(time.time() * 1000)
        res = ax_bridge.codex_new(text=text, images=attachments, model=model)
        if not res.get("ok"):
            res.setdefault("error", "Codex 桌面新建对话失败")
            return res
        out: dict[str, Any] = {
            "ok": True,
            "session_id": self._new_thread_since(started_ms, text),
            "transport": res.get("transport", "codex_desktop_ax"),
            "selected_model": str(res.get("selectedModel") or ""),
        }
        if res.get("modelWarning"):
            out["model_warning"] = str(res["modelWarning"])
        return out

    def _new_thread_since(self, started_ms: int, text: str, wait_s: float = 2.0) -> str:
        """Exact id of the conversation just created, so the phone opens that one and not merely the newest."""
        head = re.sub(r"\s+", "", text)[:40]
        deadline = time.monotonic() + wait_s
        while self.state_db:
            with contextlib.suppress(sqlite3.Error), contextlib.closing(_open_ro(self.state_db)) as con:
                rows = con.execute(
                    "SELECT id, first_user_message FROM threads WHERE COALESCE(recency_at_ms, updated_at_ms, 0) >= ? "
                    "ORDER BY COALESCE(recency_at_ms, updated_at_ms, 0) DESC LIMIT 6",
                    (started_ms,),
                ).fetchall()
                for r in rows:
                    if head and head in re.sub(r"\s+", "", str(r["first_user_message"] or "")):
                        return str(r["id"])
            if time.monotonic() >= deadline:
                return ""
            time.sleep(0.25)
        return ""
