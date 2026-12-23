"""Gemini Desktop (com.google.GeminiMacOS) adapter with sidebar session switching and zero-focus AX."""

from __future__ import annotations

import hashlib
import json
import platform
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from daily_pilot.config import atomic_write_text, home_dir, load_config
from daily_pilot.hub import ax_bridge
from daily_pilot.hub.html_md import html_to_markdown
from daily_pilot.hub.models import (
    STATUS_IDLE,
    STATUS_RUNNING,
    STATUS_WAITING_USER,
    clean_preview,
    make_message,
    make_session,
    now_ms,
    slice_messages,
)
from daily_pilot.hub.uimap import squash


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
        self._list_sig: tuple[str, int] = ("", 0)
        self._read_sig: dict[str, tuple[str, int]] = {}
        self._answers: dict[str, str] | None = None
        self._not_copied: dict[str, tuple[int, float]] = {}  # answer -> how often in vain, and when it may be tried again

    def _full_answer(self, title: str, seq: int, shown: str, finished: bool) -> str:
        """Code, tables and lists are only placeholders on screen. A finished answer is copied once and remembered."""
        path = home_dir() / "cache" / "hub" / "gemini_answers.json"
        if self._answers is None:
            try:
                self._answers = dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                self._answers = {}
        key = hashlib.blake2s(f"{title}\0{seq}\0{shown}".encode("utf-8", "replace"), digest_size=10).hexdigest()
        tries, again_at = self._not_copied.get(key, (0, 0.0))
        if key not in self._answers and finished and tries < 3 and time.monotonic() >= again_at:
            res = ax_bridge.gemini_copy(title, seq)
            text = html_to_markdown(str(res.get("html") or "")) or str(res.get("text") or "").strip()
            if not (res.get("ok") and text):
                self._not_copied[key] = (tries + 1, time.monotonic() + 60.0 * 5**tries)  # each try borrows the clipboard of whoever sits there
            else:
                self._answers[key] = text
                while len(self._answers) > 200:
                    self._answers.pop(next(iter(self._answers)))
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(path, json.dumps(self._answers, ensure_ascii=False))
        if key in self._answers:
            return self._answers[key]
        # Bullets are placeholders too; what is left of code and tables is an empty line.
        return re.sub(r"\n{3,}", "\n\n", re.sub(r"(?m)^\ufffc(?=\S)", "- ", shown).replace("\ufffc", "")).strip()

    def _stable_ts(self, kind: str, payload: Any) -> int:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.blake2s(raw, digest_size=8).hexdigest()
        if kind == "list":
            if self._list_sig[0] == digest and self._list_sig[1] > 0:
                return self._list_sig[1]
            ts = now_ms()
            self._list_sig = (digest, ts)
            return ts
        prev = self._read_sig.get(kind)
        if prev and prev[0] == digest and prev[1] > 0:
            return prev[1]
        ts = now_ms()
        self._read_sig[kind] = (digest, ts)
        return ts

    def _invalidate_read_cache(self) -> None:
        self._read_cache = (0.0, "", {})

    @property
    def installed(self) -> bool:
        return platform.system() == "Darwin" and Path("/Applications/Gemini.app").is_dir()

    def detect(self) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"tool": self.tool, "installed": False, "running": False, "can_send": False, "send_mode": "desktop_ax"}
        st = ax_bridge.gemini_status(ttl=2.5)
        return {
            "tool": self.tool,
            "installed": self.installed,
            "running": bool(st.get("running")),
            "can_send": bool(st.get("ok") and st.get("hasComposer")),
            "send_mode": "desktop_ax",
        }

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        if platform.system() != "Darwin":
            return []
        st = ax_bridge.gemini_status(ttl=15.0)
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
        cur_mode = str(st.get("currentMode") or "").strip().lower()
        preview = str(st.get("lastPreview") or "")
        can_send = bool(st.get("ok") and st.get("hasComposer"))
        sidebar_titles = [
            (str(item.get("title") or "").strip(), str(item.get("status") or ""))
            for item in (st.get("sidebar") or [])
            if str(item.get("title") or "").strip()
        ]
        base_ts = self._stable_ts(
            "list",
            {
                "title": active_title,
                "model": model,
                "mode": cur_mode,
                "status": cur_status,
                "preview": clean_preview(preview),
                "can_send": can_send,
                "sidebar": sidebar_titles,
            },
        )

        out: list[dict[str, Any]] = [
            make_session(
                tool=self.tool,
                session_id=self.SESSION_ID,
                title=active_title,
                project="当前对话",
                model=model,
                mode=cur_mode,
                status=cur_status,
                last_preview=clean_preview(preview),
                updated_ms=base_ts,
                can_send=can_send,
                send_mode="desktop_ax",
                extra={"is_active": True, "mode": cur_mode},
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

    def read_session(
        self,
        session_id: str = "active",
        limit: int = 40,
        after_seq: int = 0,
        from_seq: int = 0,
        before_seq: int = 0,
        navigate: bool = True,
    ) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"ok": False, "error": "Gemini 桌面控制当前仅支持 macOS"}
        with self._lock:
            cache_key = session_id or self.SESSION_ID
            now = time.monotonic()
            if self._read_cache[2] and self._read_cache[1] == cache_key and now - self._read_cache[0] < 1.8:
                cached = dict(self._read_cache[2])
                msgs = cached.get("messages") or []
                sliced, meta = slice_messages(msgs, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq)
                cached["messages"] = sliced
                cached.update(meta)
                return cached
            if session_id and session_id != self.SESSION_ID:
                cur_st = ax_bridge.gemini_status(ttl=1.0)
                cur_title = _strip_gemini_win_title(str(cur_st.get("windowTitle") or ""))
                if cur_title != session_id:
                    if not navigate:
                        return {"ok": False, "code": "not_displayed", "error": "Gemini 没显示这个对话"}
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

            title = _strip_gemini_win_title(str(data.get("windowTitle") or "Gemini"))
            messages = []
            for idx, m in enumerate(data.get("messages") or [], start=1):
                role = str(m.get("role") or "assistant")
                seq = int(m.get("seq") or idx)
                txt = str(m.get("markdown") or "")
                if m.get("embedded"):
                    txt = self._full_answer(title, seq, txt, bool(m.get("finished")))
                txt = txt.replace("\ufffc", "").strip()
                steps = m.get("steps") if isinstance(m.get("steps"), list) else None
                thinking = str(m.get("thinking") or "")
                if not txt and not steps and not thinking:
                    continue
                if role == "user" and status == STATUS_RUNNING and messages and messages[-1]["role"] == "user":
                    role, txt, thinking = "assistant", "", txt  # "Thinking": a headline and nothing else, which is how a question looks
                messages.append(make_message(seq=seq, role=role, markdown=txt, steps=steps, thinking=thinking))

            model = str(data.get("currentModel") or "").replace("，选择模型", "").strip()
            cur_mode = str(data.get("currentMode") or "").strip().lower()
            stable_upd = self._stable_ts(
                f"read:{cache_key}",
                {
                    "title": title,
                    "model": model,
                    "mode": cur_mode,
                    "status": status,
                    "messages": messages,
                },
            )
            full_res = {
                "ok": True,
                "session": make_session(
                    tool=self.tool,
                    session_id=self.SESSION_ID,
                    title=title,
                    project="当前对话",
                    model=model,
                    mode=cur_mode,
                    status=status,
                    last_preview=clean_preview(messages[-1]["markdown"] if messages else ""),
                    updated_ms=stable_upd,
                    can_send=True,
                    send_mode="desktop_ax",
                    extra={"mode": cur_mode},
                ),
                "mode": cur_mode,
                "messages": messages,
                "total_messages": len(messages),
                "status": status,
                "can_send": True,
                "send_hint": "",
            }
            self._read_cache = (time.monotonic(), cache_key, full_res)
            out = dict(full_res)
            sliced, meta = slice_messages(messages, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq)
            out["messages"] = sliced
            out.update(meta)
            return out

    def read_shown(self, session_id: str, limit: int = 40) -> dict[str, Any]:
        """For background checks: Gemini only exposes the open conversation, and a check must not switch it."""
        return self.read_session(session_id, limit=limit, navigate=False)

    def is_busy(self, session_id: str = "active") -> bool:
        del session_id
        if platform.system() != "Darwin":
            return False
        return bool(ax_bridge.gemini_status(ttl=1.5).get("generating"))

    def get_task_mentions(self) -> list[str]:
        """Return configured or auto-discovered @mentions to prepend in Gemini Task mode."""
        cfg = load_config()
        raw = (cfg.get("pc_remote") or {}).get("gemini_task_mentions")
        if isinstance(raw, list):
            out: list[str] = []
            for item in raw:
                tok = str(item or "").strip()
                if not tok:
                    continue
                if not tok.startswith("@"):
                    tok = "@" + tok
                if tok not in out:
                    out.append(tok)
            return out
        if platform.system() != "Darwin":
            return []
        discovered: list[str] = []
        try:
            proc = subprocess.run(
                ["defaults", "read", "com.google.GeminiMacOS"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0 and re.search(r"mcpTool_localhub-[^\s=\"]*_enabled\s*=\s*1", proc.stdout or "", re.I):
                discovered.append("@LocalHub")
        except Exception:
            pass
        snap = Path.home() / ".local" / "share" / "gemini-local-master-hub" / "data" / "workspace-rules-snapshot.md"
        if snap.is_file():
            discovered.append("@my-workspace-rules")
        return discovered

    def _apply_task_mentions(self, text: str, mode: str, auto_mentions: bool = True) -> tuple[str, list[str]]:
        if not auto_mentions or (mode or "").strip().lower() != "task":
            return text, []
        body = (text or "").strip()
        if not body:
            return text, []
        low_body = body.lower()
        to_add: list[str] = []
        for m in self.get_task_mentions():
            if m.lower() not in low_body:
                to_add.append(m)
        if not to_add:
            return text, []
        return f"{' '.join(to_add)} {body}", to_add

    def _send_locked(
        self,
        session_id: str,
        text: str,
        force_clear: bool = False,
        attachments: list[str] | None = None,
        auto_mentions: bool = True,
        mode: str = "",
        already_prepended: list[str] | None = None,
        title: str = "",
    ) -> dict[str, Any]:
        self._invalidate_read_cache()
        # "active" means the conversation the phone was looking at, which need not be the one on screen any more.
        want = session_id if session_id and session_id != self.SESSION_ID else title.strip()
        if want in ("", "Gemini", "当前对话"):
            want = ""
        if want:
            cur_st = ax_bridge.gemini_status(ttl=1.0)
            if _strip_gemini_win_title(str(cur_st.get("windowTitle") or "")) != want:
                sel = ax_bridge.gemini_select(want)
                if not sel.get("ok"):
                    return {
                        "ok": False,
                        "code": sel.get("code", "select_failed"),
                        "error": sel.get("error") or f"无法切换到「{want}」，已中止发送以避免发错会话",
                    }
        applied: list[str] = list(already_prepended or [])
        send_text = text
        if auto_mentions and not applied:
            eff_mode = (mode or "").strip().lower()
            if not eff_mode and platform.system() == "Darwin":
                eff_mode = str(ax_bridge.gemini_status(ttl=1.0).get("currentMode") or "").strip().lower()
            send_text, applied = self._apply_task_mentions(text, eff_mode, auto_mentions=True)
        res = ax_bridge.gemini_send(text=send_text, title=want, force_clear=force_clear, images=attachments)
        if res.get("ok"):
            out: dict[str, Any] = {
                "ok": True,
                "transport": res.get("transport", "gemini_desktop_ax"),
                "queued": False,
                "status": STATUS_RUNNING,
                "frontmost_unchanged": res.get("frontmostUnchanged"),
                "pasted_images": int(res.get("pastedImages") or 0),
                "paste_method": res.get("pasteMethod", "none"),
            }
            if applied:
                out["applied_mentions"] = applied
            return out
        return {"ok": False, "code": res.get("code", "ax_failed"), "error": res.get("error") or "Gemini 桌面发送失败"}

    def send_message(
        self,
        session_id: str,
        text: str,
        title: str = "",
        force_clear: bool = False,
        attachments: list[str] | None = None,
        auto_mentions: bool = False,
        mode: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            return self._send_locked(
                session_id,
                text,
                title=title,
                force_clear=force_clear,
                attachments=attachments,
                auto_mentions=auto_mentions,
                mode=mode,
            )

    def stop_session(self, session_id: str, title: str = "") -> dict[str, Any]:
        want = session_id if session_id and session_id != self.SESSION_ID else title.strip()
        with self._lock:
            self._invalidate_read_cache()
            res = ax_bridge.gemini_stop(title="" if want in ("Gemini", "当前对话") else want)
            # It puts the question back into its text box and leaves it in the conversation, too. Then it was not taken back.
            back = squash(res.get("withdrawn") or "")
            if back:
                asked = [str(m.get("markdown") or "") for m in ax_bridge.gemini_read().get("messages") or [] if m.get("role") == "user"]
                if asked and back in squash(asked[-1]):
                    res = {k: v for k, v in res.items() if k != "withdrawn"}
            return res

    def list_models(self, live: bool = False) -> dict[str, Any]:
        cur = ""
        cur_mode = ""
        models: list[str] = []
        if platform.system() == "Darwin":
            ml = ax_bridge.model_list(self.tool, live=live)
            if ml.get("ok"):
                cur = str(ml.get("currentModel") or "").strip()
                cur_mode = str(ml.get("currentMode") or "").strip().lower()
                models = [str(x).strip() for x in (ml.get("models") or []) if str(x).strip()]
        seen: set[str] = set()
        merged: list[str] = []
        for m in ([cur] if cur else []) + models:
            if m and m not in seen:
                seen.add(m)
                merged.append(m)
        return {
            "ok": True,
            "tool": self.tool,
            "current_model": cur,
            "models": merged,
            "current_mode": cur_mode or "task",
            "default_mode": "task",
            "task_mentions": self.get_task_mentions(),
            "modes": [
                {"id": "task", "label": "任务模式"},
                {"id": "chat", "label": "对话模式"},
            ],
        }

    def set_mode(self, mode: str) -> dict[str, Any]:
        if platform.system() != "Darwin":
            return {"ok": False, "error": "Gemini 模式切换当前仅支持 macOS"}
        want = (mode or "task").strip().lower()
        if want not in ("task", "chat"):
            return {"ok": False, "error": f"不支持的 Gemini 模式：{mode}"}
        with self._lock:
            self._invalidate_read_cache()
            res = ax_bridge.gemini_mode(want)
        if res.get("ok"):
            return {
                "ok": True,
                "tool": self.tool,
                "mode": str(res.get("currentMode") or want),
                "changed": bool(res.get("changed")),
            }
        return {"ok": False, "error": str(res.get("error") or "切换 Gemini 模式失败")}

    def create_session(
        self,
        text: str,
        title: str = "",
        attachments: list[str] | None = None,
        model: str = "",
        mode: str = "",
        auto_mentions: bool = True,
    ) -> dict[str, Any]:
        del title
        want_mode = (mode or "task").strip().lower()
        if want_mode not in ("task", "chat"):
            want_mode = "task"
        with self._lock:
            self._invalidate_read_cache()
            new_res = ax_bridge.gemini_new(mode=want_mode, model=model)
            if not new_res.get("ok"):
                return {"ok": False, "error": new_res.get("error") or "Gemini 新建对话失败"}
            eff_mode = str(new_res.get("currentMode") or want_mode).strip().lower()
            send_text, applied = self._apply_task_mentions(text, eff_mode if eff_mode in ("task", "chat") else want_mode, auto_mentions=auto_mentions)
            sent = self._send_locked(
                self.SESSION_ID,
                send_text,
                attachments=attachments,
                auto_mentions=False,
                mode=eff_mode,
                already_prepended=applied,
            )
            if sent.get("ok"):
                sent["mode"] = eff_mode or want_mode
                sent["selected_model"] = str(new_res.get("selectedModel") or "")
                if new_res.get("modeWarning"):
                    sent["mode_warning"] = str(new_res["modeWarning"])
                if new_res.get("modelWarning"):
                    sent["model_warning"] = str(new_res["modelWarning"])
            return sent
