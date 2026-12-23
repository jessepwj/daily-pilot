"""Keep the twice-a-day organizing honest.

Organizing is done by the user's own AI assistant, which makes it the one step that can silently
stop (a closed session, an expired timer, a sleeping laptop). This module:

* remembers when a day was last organized and works out when the next one is due or overdue;
* attaches a short notice to every command when organizing has fallen behind, so whichever AI
  session touches Daily Pilot next catches up;
* can let the already-installed background collector launch the user's AI assistant in headless
  mode at the daily slots (and soon after wake-up when a slot was missed);
* as a last resort shows one desktop notification a day.
"""

from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT
from daily_pilot.config import home_dir, load_config, load_state, update_state

ORGANIZE_PROMPT = (
    "请按 daily-pilot-record 技能整理我的个人记录：先采集并打包今天的素材，读完后整理、发布；"
    "如果前几天有漏掉没整理的，也一起补上。这是定时自动运行，不要向我提问；"
    "某个数据来源缺了就跳过，并在结果里说明缺了什么。"
)
RUN_TIMEOUT_SEC = 45 * 60
RETRY_GAP_SEC = 60 * 60
MAX_PENDING_DAYS = 7


# ---------------------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now()


def _parse_iso(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def mark_published(day: str) -> None:
    """Called by `record publish` every time a day is written: remember which day, and when."""
    st = load_state()
    day = str(day)[:10]
    now_iso = _now().isoformat(timespec="seconds")
    log = dict(st.get("published_log") or {})
    log[day] = now_iso
    for old_day in sorted(log)[:-21]:  # three weeks of history is plenty
        log.pop(old_day, None)
    update_state(
        published_log=log,
        last_published_day=max(str(st.get("last_published_day") or ""), day),
        last_published_at=now_iso,
        first_seen_at=st.get("first_seen_at") or now_iso,
    )


def _slot_satisfied(log: dict[str, Any], slot: datetime) -> bool:
    """A slot counts as done once its own day (or a later one) was published at or after the slot time.

    Publishing an older day while catching up does not make today's slot look done.
    """
    slot_day = slot.strftime("%Y-%m-%d")
    for day, at in log.items():
        when = _parse_iso(at)
        if when and str(day) >= slot_day and when >= slot:
            return True
    return False


def _slots() -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for raw in load_config().get("record", {}).get("daily_slots") or ["12:30", "22:30"]:
        try:
            h, m = str(raw).split(":")[:2]
            out.append((int(h) % 24, int(m) % 60))
        except ValueError:
            continue
    return sorted(out) or [(12, 30), (22, 30)]


def _latest_slot_passed(now: datetime) -> datetime:
    """The most recent daily slot at or before `now` (may be yesterday's last slot)."""
    today = [now.replace(hour=h, minute=m, second=0, microsecond=0) for h, m in _slots()]
    passed = [t for t in today if t <= now]
    if passed:
        return passed[-1]
    h, m = _slots()[-1]
    return (now - timedelta(days=1)).replace(hour=h, minute=m, second=0, microsecond=0)


def _holds_something(bundle: Path) -> bool:
    try:
        return any((json.loads(bundle.read_text(encoding="utf-8")).get("coverage") or {}).values())
    except (OSError, ValueError, AttributeError):
        return False


def _pending_days(now: datetime) -> list[str]:
    """Earlier days that have collected material but no published daily page yet."""
    cfg = load_config()
    data_dir = Path(cfg["paths"]["data_dir"]).expanduser()
    daily_dir = Path(cfg["paths"]["output_dir"]).expanduser() / "wiki" / "daily"
    pending: list[str] = []
    for back in range(MAX_PENDING_DAYS, 0, -1):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        if not (daily_dir / f"{day}.md").is_file() and ((data_dir / "pc" / f"{day}.jsonl").is_file() or _holds_something(data_dir / "bundles" / f"{day}.json")):
            pending.append(day)
    return pending


def organize_status(now: datetime | None = None) -> dict[str, Any]:
    now = now or _now()
    st = load_state()
    last_at = _parse_iso(st.get("last_published_at"))
    first_seen = _parse_iso(st.get("first_seen_at"))
    slot = _latest_slot_passed(now)
    pending = _pending_days(now)
    schedule = st.get("organize_schedule") if isinstance(st.get("organize_schedule"), dict) else {}

    log = st.get("published_log") if isinstance(st.get("published_log"), dict) else {}
    if last_at is None:
        # Fresh install: setup is still walking the user through the first organize.
        fresh = first_seen is None or (now - first_seen) < timedelta(hours=20)
        due = not fresh
    else:
        due = not _slot_satisfied(log, slot)
    hours_behind = round((now - last_at).total_seconds() / 3600, 1) if last_at else None
    if not due and not pending:
        level = "ok"
    elif (hours_behind is not None and hours_behind >= 36) or len(pending) >= 2:
        level = "overdue"
    else:
        level = "due"
    return {
        "ok": True,
        "level": level,
        "due_now": bool(due),
        "latest_slot": slot.strftime("%Y-%m-%d %H:%M"),
        "last_published_day": st.get("last_published_day", ""),
        "last_published_at": st.get("last_published_at", ""),
        "hours_since_last": hours_behind,
        "pending_days": pending,
        "slots": [f"{h:02d}:{m:02d}" for h, m in _slots()],
        "schedule": {k: v for k, v in schedule.items() if k != "path_env"},
        "schedule_registered": bool(schedule.get("mode")),
        "last_auto_run_at": st.get("last_auto_run_at", ""),
        "last_auto_run_ok": st.get("last_auto_run_ok"),
    }


def organize_notice() -> dict[str, Any] | None:
    """A short reminder for whichever AI session runs a command next. None when all is well."""
    try:
        s = organize_status()
    except Exception:
        return None
    if s["level"] == "ok":
        return None
    parts = []
    if s["last_published_at"]:
        parts.append(f"上次整理是 {s['last_published_at'].replace('T', ' ')[:16]}")
    else:
        parts.append("还没有整理过")
    if s["pending_days"]:
        parts.append(f"有 {len(s['pending_days'])} 天攒着没整理（{'、'.join(s['pending_days'])}）")
    if s["due_now"]:
        parts.append(f"{s['latest_slot'][11:]} 这一次也该整理了")
    days = max(1, len(s["pending_days"]) + 1)
    return {
        "level": s["level"],
        "pending_days": s["pending_days"],
        "message": (
            "[daily-pilot:organize] " + "，".join(parts) + "。"
            f"请先做完手头的事，然后按 daily-pilot-record 技能补上（`daily-pilot record backfill --days {min(days, MAX_PENDING_DAYS)}` 后逐天整理发布）。"
        ),
    }


# ---------------------------------------------------------------------------------------
# Schedule registration
# ---------------------------------------------------------------------------------------
def register_session_schedule(via: str) -> dict[str, Any]:
    """The AI bound organizing to its own timer / heartbeat. We only write down how, to verify and remind."""
    via = (via or "").strip()
    if not via:
        return {"ok": False, "error": "请用 --via 写清楚是怎么定时的（例如：Codex 自动化任务 12:30 和 22:30）。"}
    schedule = {"mode": "session", "via": via, "registered_at": _now().isoformat(timespec="seconds")}
    update_state(organize_schedule=schedule, first_seen_at=load_state().get("first_seen_at") or _now().isoformat(timespec="seconds"))
    return {
        "ok": True,
        "schedule": schedule,
        "note": "已记下。会话定时在会话关闭或过期后会停；到时任何 daily-pilot 命令都会提示补整理。想更稳，可以改用 `daily-pilot record schedule auto --ai-command ...`。",
    }


def _split_command(ai_command: str) -> list[str]:
    return shlex.split(ai_command, posix=(platform.system() != "Windows"))


def register_auto_schedule(ai_command: str) -> dict[str, Any]:
    """Let the background collector launch the user's AI assistant headlessly at each daily slot."""
    parts = _split_command(ai_command or "")
    if not parts:
        return {"ok": False, "error": "请用 --ai-command 给出你自己的无界面运行命令，例如 `codex exec --skip-git-repo-check --sandbox workspace-write -c sandbox_workspace_write.network_access=true`。"}
    exe = parts[0].strip('"')
    resolved = shutil.which(exe) or (exe if Path(exe).is_file() else "")
    if not resolved:
        return {"ok": False, "code": "ERR_AI_COMMAND_NOT_FOUND", "error": f"在这台电脑上找不到命令：{exe}。请给出完整路径。"}
    from daily_pilot.scheduler import install_scheduler, scheduler_status

    collector = scheduler_status()
    if not collector.get("installed"):
        res = install_scheduler(None)
        if not res.get("ok"):
            return {"ok": False, "error": "后台采集任务没装上，自动整理要靠它来按时拉起。", "detail": res}
    schedule = {
        "mode": "auto",
        "via": f"后台采集任务按时拉起：{Path(resolved).name}",
        "ai_command": [resolved] + [p.strip('"') for p in parts[1:]],
        "path_env": os.environ.get("PATH", ""),
        "registered_at": _now().isoformat(timespec="seconds"),
    }
    update_state(organize_schedule=schedule, first_seen_at=load_state().get("first_seen_at") or _now().isoformat(timespec="seconds"))
    return {
        "ok": True,
        "schedule": {k: v for k, v in schedule.items() if k != "path_env"},
        "note": "已开启。到整理时间（或电脑醒来后补上）会在后台运行这条命令来整理；先用 `daily-pilot record schedule run --force` 实测一次。",
    }


def clear_schedule() -> dict[str, Any]:
    update_state(organize_schedule={})
    return {"ok": True, "message": "已取消定时整理的登记。"}


# ---------------------------------------------------------------------------------------
# Auto run (driven by the collector tick)
# ---------------------------------------------------------------------------------------
def _lock_file() -> Path:
    return home_dir() / "organize.lock"


def _log_file(now: datetime) -> Path:
    d = home_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"organize-{now.strftime('%Y-%m-%d')}.log"


def _build_command(schedule: dict[str, Any]) -> list[str]:
    cmd = [str(c) for c in schedule.get("ai_command") or []]
    if any("{prompt}" in c for c in cmd):
        return [c.replace("{prompt}", ORGANIZE_PROMPT) for c in cmd]
    return cmd + [ORGANIZE_PROMPT]


def run_auto_organize(force: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Run the registered AI command once (blocking). Used by `record schedule run` and the tick."""
    now = now or _now()
    st = load_state()
    schedule = st.get("organize_schedule") if isinstance(st.get("organize_schedule"), dict) else {}
    if schedule.get("mode") != "auto":
        return {"ok": False, "skipped": True, "reason": "没有开启后台自动整理（`daily-pilot record schedule auto --ai-command ...`）。"}
    status = organize_status(now)
    if not force and status["level"] == "ok":
        return {"ok": True, "skipped": True, "reason": "现在不需要整理。"}
    lock = _lock_file()
    if lock.exists() and time.time() - lock.stat().st_mtime < RUN_TIMEOUT_SEC + 120:
        return {"ok": True, "skipped": True, "reason": "已经有一次整理在跑了。"}
    last_try = _parse_iso(st.get("last_auto_run_at"))
    if not force and last_try and (now - last_try).total_seconds() < RETRY_GAP_SEC:
        return {"ok": True, "skipped": True, "reason": "一小时内刚试过，稍后再试。"}

    cmd = _build_command(schedule)
    env = dict(os.environ)
    if schedule.get("path_env"):
        env["PATH"] = str(schedule["path_env"]) + os.pathsep + env.get("PATH", "")
    log = _log_file(now)
    lock.write_text(str(os.getpid()), encoding="utf-8")
    update_state(last_auto_run_at=now.isoformat(timespec="seconds"))
    rc: int | None = None
    error = ""
    try:
        with log.open("a", encoding="utf-8") as lf:
            lf.write(f"\n===== {now.isoformat(timespec='seconds')} 自动整理开始：{cmd[0]} =====\n")
            lf.flush()
            kwargs: dict[str, Any] = {}
            if platform.system() == "Windows":
                kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no black console popping up
            proc = subprocess.run(
                cmd, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT,
                cwd=str(Path.home()), env=env, timeout=RUN_TIMEOUT_SEC, **kwargs,
            )
            rc = proc.returncode
    except subprocess.TimeoutExpired:
        error = f"超过 {RUN_TIMEOUT_SEC // 60} 分钟没跑完，已停止。"
    except OSError as exc:
        error = f"命令没能启动：{exc}"
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
    after = organize_status()
    ok = rc == 0 and not after["due_now"]
    update_state(last_auto_run_ok=ok, last_auto_run_error=error or ("" if ok else f"退出码 {rc}，整理后仍显示待整理"))
    return {
        "ok": ok,
        "returncode": rc,
        "error": error,
        "log": str(log),
        "still_due": after["due_now"],
        "pending_days": after["pending_days"],
    }


def maybe_start_due_organize() -> dict[str, Any]:
    """Called at the end of every collector tick: start an organize run in the background when one is due."""
    st = load_state()
    schedule = st.get("organize_schedule") if isinstance(st.get("organize_schedule"), dict) else {}
    try:
        status = organize_status()
    except Exception as exc:
        return {"started": False, "reason": f"状态读取失败：{exc}"}
    if status["level"] == "ok":
        return {"started": False, "reason": "不需要"}
    if schedule.get("mode") != "auto":
        return {"started": False, "reason": "未开启后台自动整理", "notified": _notify_overdue_once(status)}
    last_try = _parse_iso(st.get("last_auto_run_at"))
    if last_try and (_now() - last_try).total_seconds() < RETRY_GAP_SEC:
        failing = st.get("last_auto_run_ok") is False
        return {"started": False, "reason": "一小时内刚试过", "notified": _notify_overdue_once(status) if failing else False}
    lock = _lock_file()
    if lock.exists() and time.time() - lock.stat().st_mtime < RUN_TIMEOUT_SEC + 120:
        return {"started": False, "reason": "正在整理"}
    exe = Path(sys.executable)
    if platform.system() == "Windows" and exe.with_name("pythonw.exe").exists():
        exe = exe.with_name("pythonw.exe")
    # The collector may itself have been started by a bare system python from the repo folder,
    # so the child must not rely on the current directory to find this package.
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(x for x in (str(REPO_ROOT), env.get("PYTHONPATH", "")) if x)
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": str(Path.home()), "env": env}
    if platform.system() == "Windows":
        kwargs["creationflags"] = 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([str(exe), "-m", "daily_pilot", "record", "schedule", "run"], **kwargs)
    except OSError as exc:
        return {"started": False, "reason": f"启动失败：{exc}"}
    return {"started": True}


# ---------------------------------------------------------------------------------------
# Last resort: one desktop notification a day
# ---------------------------------------------------------------------------------------
def _notify_overdue_once(status: dict[str, Any]) -> bool:
    if status.get("level") != "overdue":
        return False
    if not load_config().get("record", {}).get("overdue_desktop_notify", True):
        return False
    today = _now().strftime("%Y-%m-%d")
    if load_state().get("overdue_notified_day") == today:
        return False
    update_state(overdue_notified_day=today)
    n = len(status.get("pending_days") or [])
    text = (f"已经有 {n} 天没整理了。" if n else "今天还没整理。") + "打开你的 AI 助手说一句「整理今天」就行。"
    return desktop_notify("Daily Pilot", text)


def desktop_notify(title: str, text: str) -> bool:
    """Best-effort system notification. Never raises."""
    try:
        system = platform.system()
        if system == "Darwin":
            script = f"display notification {json.dumps(text, ensure_ascii=False)} with title {json.dumps(title, ensure_ascii=False)}"
            return subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10).returncode == 0
        if system == "Windows":
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                "$n=$t.GetElementsByTagName('text');"
                f"$n.Item(0).AppendChild($t.CreateTextNode({json.dumps(title, ensure_ascii=False)}))|Out-Null;"
                f"$n.Item(1).AppendChild($t.CreateTextNode({json.dumps(text, ensure_ascii=False)}))|Out-Null;"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Daily Pilot').Show([Windows.UI.Notifications.ToastNotification]::new($t))"
            )
            return subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                capture_output=True, timeout=20, creationflags=0x08000000,
            ).returncode == 0
    except Exception:
        return False
    return False
