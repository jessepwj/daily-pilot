"""Gemini Desktop (com.google.GeminiMacOS) adapter with sidebar session switching and zero-focus AX."""

from __future__ import annotations

import platform
import threading
import time
from pathlib import Path
from typing import Any

from daily_pilot.hub import ax_bridge
from daily_pilot.hub.models import (
    STATUS_IDLE,
    STATUS_RUNNING,
    STATUS_WAITING_USER,
    clean_preview,
    make_message,
    make_session,
    now_ms,
)


def _strip_gemini_win_title(raw: str) -> str:
    s = (raw or "").strip()
    for pref in ("Gemini - ", "Gemini — ", "Gemini – "):
        if s.startswith(pref):
            return s[len(pref) :].strip()
    return s or "当前对话"


class GeminiAdapter:
    tool = "gemini"
    SESSION_ID = "active"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._read_cache: tuple[float, str, dict[str, Any]] = (0.0, "", {})

    def _invalidate_read_cache(self) -> None:
        self._read_cache = (0.0, "", {})

    def detect(self) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"tool": self.tool, "installed": False, "running": False, "can_send": False, "send_mode": "desktop_ax"}
        installed = Path("/Applications/Gemini.app").is_dir()
        st = ax_bridge.gemini_status(ttl=2.5)
        return {
            "tool": self.tool,
            "installed": installed,
            "running": bool(st.get("running")),
            "can_send": bool(st.get("ok") and st.get("hasComposer")),
            "send_mode": "desktop_ax",
        }

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        if platform.system() != "Darwin":
            return []
        st = ax_bridge.gemini_status(ttl=2.0)
        if not st.get("running"):
            return []
        if st.get("awaitingApproval"):
            cur_status = STATUS_WAITING_USER
        elif st.get("generating"):
            cur_status = STATUS_RUNNING
        else:
            cur_status = STATUS_IDLE

        raw_win_title = str(st.get("windowTitle") or "Gemini").strip()
        active_title = _strip_gemini_win_title(raw_win_title)
        model = str(st.get("currentModel") or "").replace("，选择模型", "").strip()
        preview = str(st.get("lastPreview") or "")
        can_send = bool(st.get("ok") and st.get("hasComposer"))
        base_ts = now_ms()

        out: list[dict[str, Any]] = [
            make_session(
                tool=self.tool,
                session_id=self.SESSION_ID,
                title=active_title,
                project="当前对话",
                model=model,
                status=cur_status,
                last_preview=clean_preview(preview),
                updated_ms=base_ts,
                can_send=can_send,
                send_mode="desktop_ax",
                extra={"is_active": True},
            )
        ]
        seen = {active_title}
        for idx, item in enumerate(st.get("sidebar") or []):
            t = str(item.get("title") or "").strip()
            if not t or t in seen:
                continue
            seen.add(t)
            s_status = STATUS_WAITING_USER if item.get("status") == "waiting_user" else STATUS_IDLE
            out.append(
                make_session(
                    tool=self.tool,
                    session_id=t,
                    title=t,
                    project="历史对话",
                    model=model,
                    status=s_status,
                    updated_ms=base_ts - (idx + 1) * 60_000,
                    can_send=can_send,
                    send_mode="desktop_ax",
                    extra={"is_active": False},
                )
            )
            if len(out) >= limit:
                break
        return out

    def read_session(self, session_id: str = "active", limit: int = 40, after_seq: int = 0) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"ok": False, "error": "Gemini 桌面控制当前仅支持 macOS"}
        with self._lock:
            cache_key = session_id or self.SESSION_ID
            now = time.monotonic()
            if after_seq == 0 and self._read_cache[2] and self._read_cache[1] == cache_key and now - self._read_cache[0] < 2.5:
                cached = dict(self._read_cache[2])
                msgs = cached.get("messages") or []
                cached["messages"] = msgs[-limit:] if limit > 0 else msgs
                return cached
            if session_id and session_id != self.SESSION_ID:
                cur_st = ax_bridge.gemini_status(ttl=1.0)
                cur_title = _strip_gemini_win_title(str(cur_st.get("windowTitle") or ""))
                if cur_title != session_id:
                    sel = ax_bridge.gemini_select(session_id)
                    if not sel.get("ok"):
                        return {"ok": False, "error": sel.get("error") or f"无法切换到「{session_id}」"}
                    self._invalidate_read_cache()

            data = ax_bridge.gemini_read()
            if not data.get("ok"):
                return {"ok": False, "error": data.get("error") or "Gemini 桌面版未打开"}
            if data.get("awaitingApproval"):
                status = STATUS_WAITING_USER
            elif data.get("generating"):
                status = STATUS_RUNNING
            else:
                status = STATUS_IDLE

            messages = []
            for idx, m in enumerate(data.get("messages") or [], start=1):
                role = str(m.get("role") or "assistant")
                txt = str(m.get("markdown") or "").replace("\ufffc", "").strip()
                if not txt:
                    continue
                messages.append(make_message(seq=idx, role=role, markdown=txt))

            if after_seq > 0:
                sliced = [m for m in messages if m["seq"] > after_seq]
            else:
                sliced = messages[-limit:] if limit > 0 else messages

            title = _strip_gemini_win_title(str(data.get("windowTitle") or "Gemini"))
            model = str(data.get("currentModel") or "").replace("，选择模型", "").strip()
            full_res = {
                "ok": True,
                "session": make_session(
                    tool=self.tool,
                    session_id=self.SESSION_ID,
                    title=title,
                    project="当前对话",
                    model=model,
                    status=status,
                    last_preview=clean_preview(messages[-1]["markdown"] if messages else ""),
                    updated_ms=now_ms(),
                    can_send=True,
                    send_mode="desktop_ax",
                ),
                "messages": messages,
                "total_messages": len(messages),
                "status": status,
                "can_send": True,
                "send_hint": "",
            }
            self._read_cache = (time.monotonic(), cache_key, full_res)
            out = dict(full_res)
            out["messages"] = sliced
            return out

    def is_busy(self, session_id: str = "active") -> bool:
        del session_id
        if platform.system() != "Darwin":
            return False
        return bool(ax_bridge.gemini_status(ttl=1.5).get("generating"))

    def _send_locked(self, session_id: str, text: str, force_clear: bool = False, attachments: list[str] | None = None) -> dict[str, Any]:
        self._invalidate_read_cache()
        if session_id and session_id != self.SESSION_ID:
            cur_st = ax_bridge.gemini_status(ttl=1.0)
            if _strip_gemini_win_title(str(cur_st.get("windowTitle") or "")) != session_id:
                sel = ax_bridge.gemini_select(session_id)
                if not sel.get("ok"):
                    return {
                        "ok": False,
                        "code": sel.get("code", "select_failed"),
                        "error": sel.get("error") or f"无法切换到「{session_id}」，已中止发送以避免发错会话",
                    }
        res = ax_bridge.gemini_send(text=text, force_clear=force_clear, images=attachments)
        if res.get("ok"):
            return {
                "ok": True,
                "transport": res.get("transport", "gemini_desktop_ax"),
                "queued": False,
                "status": STATUS_RUNNING,
                "frontmost_unchanged": res.get("frontmostUnchanged"),
                "pasted_images": int(res.get("pastedImages") or 0),
                "paste_method": res.get("pasteMethod", "none"),
            }
        return {"ok": False, "code": res.get("code", "ax_failed"), "error": res.get("error") or "Gemini 桌面发送失败"}

    def send_message(self, session_id: str, text: str, title: str = "", force_clear: bool = False, attachments: list[str] | None = None) -> dict[str, Any]:
        del title
        with self._lock:
            return self._send_locked(session_id, text, force_clear=force_clear, attachments=attachments)

    def stop_session(self, session_id: str, title: str = "") -> dict[str, Any]:
        del session_id, title
        with self._lock:
            self._invalidate_read_cache()
            return ax_bridge.gemini_stop()

    def create_session(self, text: str, title: str = "", attachments: list[str] | None = None) -> dict[str, Any]:
        del title
        with self._lock:
            self._invalidate_read_cache()
            new_res = ax_bridge.gemini_new()
            if not new_res.get("ok"):
                return {"ok": False, "error": new_res.get("error") or "Gemini 新建对话失败"}
            return self._send_locked(self.SESSION_ID, text, attachments=attachments)
