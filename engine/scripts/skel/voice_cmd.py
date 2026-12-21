#!/usr/bin/env python3
"""voice_cmd：完整档的语音关键词任务桥接（复用 daily_pilot/record/voice_commands.py）。

职责：
1. 备料阶段确定性扫描录音转写（白天快报 quick.py、中午/凌晨整理 material.py 共用）；
2. 顺手附上同时段上下文锚点（手机前台应用、眼镜照片等），对照跨轮状态表和账本标出「待裁决 / 已承接」；
3. 构造标准账本条目（owner=AI、kind=语音指令、带硬红线校验 owner_decides）；
4. 后台快报新承接到有效语音任务时，拍醒负责的整理会话让它按提示词灵活决策执行（不写死执行器）。
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
# The repository root (where daily_pilot/ lives) from the real location of this file: the scripts folder may be
# reached through a symlink (an older install keeps its own path pointing at engine/scripts), and going up from that
# path does not land in the repository. SCRIPTS above stays as given, so the modules imported next keep their paths.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
if os.path.isdir(os.path.join(REPO_ROOT, "daily_pilot")) and REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import prconfig  # noqa: E402
from daily_pilot.record import voice_commands as VC  # noqa: E402
from skel import agent_todo as A  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_gate as LG  # noqa: E402
from tl import core  # noqa: E402

STATE_DIR = "_voice_cmd"
CMD_ID_RE = re.compile(r"VC-\d{4}-[0-9A-Za-z]{2,8}-[0-9a-f]{4}")


def _s(x):
    return str(x if x is not None else "").strip()


def cfg():
    c = prconfig.get("voice_commands")
    return c if isinstance(c, dict) else {}


def enabled(triggers_override=None):
    env = _s(os.environ.get("VOICE_CMD")).lower()
    if env in ("0", "off", "false", "no"):
        return False
    c = cfg()
    trigs = triggers_override if triggers_override is not None else (c.get("triggers") or [])
    if env in ("1", "on", "true", "yes"):
        return bool(trigs)
    return bool(c.get("enabled")) and bool(trigs)


def state_path():
    return os.path.join(core.understand_root(), STATE_DIR, "state.json")


def load_state():
    return VC.load_state(state_path())


def record_verdict(cmd_id, *, day, status, by_round="", todo_id="", task="", reason="", quote="", summary=""):
    return VC.record_command(
        state_path(),
        cmd_id,
        day=day,
        status=status,
        by_round=by_round,
        todo_id=todo_id,
        task=task,
        reason=reason,
        quote=quote,
        summary=summary,
    )


def extract_cmd_id(*texts):
    for t in texts:
        m = CMD_ID_RE.search(_s(t))
        if m:
            return m.group(0)
    return ""


def is_risky(*texts):
    blob = " ".join(_s(t) for t in texts if _s(t))
    return bool(A.RELEASE_RE.search(blob) or LG.STAKE_RE.search(blob))


def collect_anchors(ctx, hit_sec, window_sec=120):
    """收集命中时刻前后 window_sec 内的低噪音上下文锚点（手机前台应用、眼镜照片）。"""
    out = []
    lo, hi = hit_sec - window_sec, hit_sec + window_sec
    try:
        from skel import material as M
        apps_seen = []
        for ev in getattr(ctx, "use_evs", None) or []:
            s, e = float(ev.get("s") or 0), float(ev.get("e") or 0)
            if e >= lo and s <= hi:
                pkg = (ev.get("meta") or {}).get("pkg") or ""
                name = M.name_of(pkg) if pkg else _s(ev.get("title"))
                if name and name not in apps_seen and not M.is_system(pkg):
                    apps_seen.append(name)
        if apps_seen:
            out.append("手机前台应用：" + "、".join(apps_seen[:4]))
    except Exception:  # noqa: BLE001
        pass
    try:
        pics = []
        for sc in getattr(ctx, "scenes", None) or []:
            st = float(sc.get("t") or sc.get("s") or -1e9)
            if lo <= st <= hi:
                desc = _s(sc.get("desc") or sc.get("summary") or sc.get("text"))[:40]
                src = "手动拍" if sc.get("manual") else "眼镜"
                pics.append(f"{VC._hm(st)} {src}：{desc}" if desc else f"{VC._hm(st)} {src}照片")
        if pics:
            out.append("同时段眼镜画面：" + "；".join(pics[:3]))
    except Exception:  # noqa: BLE001
        pass
    return out[:4]


def scan_day(ctx, *, start_sec=0, end_sec=86400, ledger=None, triggers=None, aliases=None):
    """扫描 DayCtx 中 [start_sec, end_sec] 区间内的语音关键词命中片段，并附跨轮状态。"""
    c = cfg()
    trigs = list(triggers) if triggers is not None else list(c.get("triggers") or [])
    als = list(aliases) if aliases is not None else list(c.get("aliases") or [])
    if not trigs:
        return []
    from skel import material as M
    rows = [
        r for r in (getattr(ctx, "all_sents", None) or getattr(ctx, "sents", None) or [])
        if start_sec <= float(r.get("t") or 0) <= end_sec and not r.get("drop") and _s(r.get("text"))
    ]
    cands = VC.scan_rows(
        rows,
        ctx.day,
        trigs,
        als,
        pre_sec=int(c.get("pre_seconds", 60)),
        post_sec=int(c.get("post_seconds", 240)),
        silence_gap=int(c.get("silence_gap_seconds", 30)),
        tag_fn=M.sent_tag,
        fuzzy=bool(c.get("fuzzy", True)),
    )
    for item in cands:
        item["anchors"] = collect_anchors(ctx, item["hit_sec"])
    led_items = (ledger or {}).get("items") if isinstance(ledger, dict) else []
    return VC.annotate_candidates(cands, state=load_state(), ledger_items=led_items)


def render_section(candidates, heading="## 语音关键词指令（程序预扫）"):
    return VC.render_section_md(candidates, heading=heading)


def build_ledger_item(
    items,
    *,
    day,
    cmd_id,
    text,
    what,
    quote,
    at_hm="",
    anchors=None,
    source_label="白天快报",
    mode="quick",
    now_at="",
):
    """构造可被 agent_todo.py list 直接接手的语音指令账本条目。"""
    now_at = now_at or time.strftime("%Y-%m-%d %H:%M:%S")
    risky = is_risky(text, what, quote)
    clean_text = _s(text)[:60]
    if not clean_text.startswith("【语音指令】"):
        clean_text = f"【语音指令】{clean_text}"
    act = {
        "kind": "语音指令",
        "what": _s(what) or _s(text),
        "quote": _s(quote),
        "cmd_id": _s(cmd_id),
        "at": _s(at_hm),
        "anchors": list(anchors or [])[:4],
    }
    act["model"] = A.model_for(act, risky)
    item = {
        "id": L._new_id(items, day),
        "text": clean_text,
        "who": "AI",
        "since": day,
        "status": "open",
        "thread": "语音指令",
        "owner": "AI",
        "kind": "语音指令",
        "voice_cmd_id": _s(cmd_id),
        "owner_decides": risky,
        "action": act,
        "last_reported": "",
        "last_checked": f"{day} {mode}",
        "source": f"{mode}-{day}-vc",
        "history": [{
            "day": day,
            "mode": mode,
            "change": "new",
            "note": f"{source_label} 承接语音指令 {cmd_id}：「{_s(quote)[:80]}」",
            "status": "open",
            "at": now_at,
        }],
        "origin": {
            "quote": _s(quote),
            "at": f"{day} {at_hm}".strip(),
            "where": "录音",
            "by": "本人",
            "source": mode,
            "day": day,
            "quote_status": "exact",
            "checks": [],
        },
    }
    return item


def find_existing_cmd(items, cmd_id, text=""):
    """按 voice_cmd_id 或高相似度查重，防止快报与两轮整理重复建条。"""
    cid = _s(cmd_id)
    for x in items or []:
        if cid and (x.get("voice_cmd_id") == cid or (x.get("action") or {}).get("cmd_id") == cid):
            return x
    if _s(text):
        for x in items or []:
            if x.get("status") in L.OPEN and x.get("kind") == "语音指令" and L.sim(text, x.get("text", "")) >= L.DUP_TASK:
                return x
    return None


def notify_organizer(items, source_label="白天快报", dry=False, send_fn=None, alert_fn=None):
    """后台快报落盘了新的语音指令时，拍醒负责的整理会话按提示词安排执行；拍不到则发飞书提醒。"""
    if not items:
        return {"ok": True, "skipped": True}
    lines = [f"【{source_label}·收到 {len(items)} 条语音关键词任务】"]
    for it in items:
        act = it.get("action") or {}
        risk = "（⚠️涉及红线：只准备不动手）" if it.get("owner_decides") else ""
        lines.append(f"- [{it['id']}] {it.get('text', '')}{risk}（{act.get('at', '')}「{_s(act.get('quote'))[:40]}」）")
    lines.append("请运行 `python3 skel/agent_todo.py list`，按 personal-record-organizing 技能说明结合上下文灵活安排执行（默认直接办理，需后续交互可新开独立会话，有明确收益再分工），办完回写 `agent_todo.py done`。")
    body = "\n".join(lines)
    if dry:
        return {"ok": True, "dry": True, "message": body}

    organizer = _s(prconfig.get("bridge.organizer_session"))
    claude_send = prconfig.path("bridge.claude_send")
    if send_fn is not None:
        res = send_fn(organizer, body)
        if res:
            return {"ok": True, "via": "injected"}
    elif organizer and claude_send and os.path.exists(claude_send):
        try:
            r = subprocess.run(
                [sys.executable, claude_send, organizer, body, "--from", _s(prconfig.get("bridge.from_name")) or "个人记录整理"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if r.returncode == 0 and "发送成功" in (r.stdout or ""):
                return {"ok": True, "via": "claude_send", "target": organizer}
        except Exception:  # noqa: BLE001
            pass

    # 降级：整理会话未配或不在线，发飞书提醒本人（条目已落账本，下轮整理会话醒来也会自动接手）
    try:
        import notifier
        fn = alert_fn or notifier.send
        res = fn(body + "\n（整理会话当前未在线，任务已记入账本，你打开会话或等下一轮整理时会自动接手。）", f"vc-wake-{int(time.time()) // 60}")
        return {"ok": bool((res or {}).get("ok")), "via": "notifier_fallback"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "via": "none", "error": f"{type(e).__name__}: {e}"[:160]}
