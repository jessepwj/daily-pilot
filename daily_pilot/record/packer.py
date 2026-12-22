"""Pack a day's raw sources into a clean, token-efficient bundle for the user's current AI session."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.config import atomic_write_text, load_config, load_state, update_state



# WeChat in the day's bundle: how much text the organizer gets (a busy day of chats easily runs to hundreds of
# thousands of characters), how many chats at most, and the least any one chat gets when the budget is shared
WX_CHAR_BUDGET = 40000
WX_CHAT_LIMIT = 80
WX_CHAT_FLOOR = 600
GAP_LINE = "……（中间省略 {n} 条，原文在当天的微信记录里）……"


def share_budget(sizes: list[int], total: int, floor: int = 0) -> list[int]:
    """Split `total` characters among items of the given sizes: everything fits -> each gets its size; otherwise the
    small ones get all they need and the big ones share the rest equally (water-filling), never below `floor`."""
    if sum(sizes) <= total:
        return list(sizes)
    out = [0] * len(sizes)
    left, todo = total, sorted(range(len(sizes)), key=lambda i: sizes[i])
    while todo:
        share = max(floor, left // len(todo))
        i = todo[0]
        if sizes[i] <= share:
            out[i] = sizes[i]
            left -= sizes[i]
            todo.pop(0)
            continue
        for j in todo:
            out[j] = min(sizes[j], share)
        break
    return out


def fit_lines(lines: list[str], budget: int) -> tuple[list[str], int]:
    """Keep `lines` within `budget` characters: the first third of the budget for how the conversation started, the
    rest for how it went on, and one line saying how many were left out in between. Returns (lines, left out)."""
    if sum(len(x) + 1 for x in lines) <= budget:
        return list(lines), 0
    head: list[str] = []
    used = 0
    for x in lines:
        if used + len(x) + 1 > budget // 3:
            break
        head.append(x)
        used += len(x) + 1
    tail: list[str] = []
    used = 0
    for x in reversed(lines[len(head):]):
        if used + len(x) + 1 > budget - budget // 3:
            break
        tail.append(x)
        used += len(x) + 1
    tail.reverse()
    if not head and not tail and lines:          # one line longer than the whole budget: its start, marked
        return [lines[-1][: max(20, budget - 20)] + "……"], len(lines) - 1
    n = len(lines) - len(head) - len(tail)
    return head + [GAP_LINE.format(n=n)] + tail, n

def dismiss_optimization_hint(hint_id: str) -> dict[str, Any]:
    """Persist a dismissed optimization hint ID so the user is never nagged about it again."""
    hid = (hint_id or "").strip()
    if not hid:
        return {"ok": False, "error": "请指定要忽略的建议 ID"}
    st = load_state()
    dismissed = list(st.get("dismissed_hints") or [])
    if hid not in dismissed:
        dismissed.append(hid)
    update_state(dismissed_hints=dismissed)
    return {"ok": True, "dismissed": dismissed}


def build_optimization_hints(
    data_dir: Path,
    cfg: dict[str, Any],
    transcripts: list[dict[str, Any]],
    phone_timeline: list[str],
    coverage: dict[str, int],
    named_places: int = 0,
    count_only_chats: int = 0,
) -> list[dict[str, Any]]:
    """Generate concise, evidence-backed config recommendations so Daily Pilot improves with use."""
    st = load_state()
    dismissed = set(st.get("dismissed_hints") or [])
    hints: list[dict[str, Any]] = []

    rec_dir = data_dir / "phone" / "rec"
    has_any_rec_audio = rec_dir.is_dir() and any(rec_dir.rglob("*.m4a"))
    has_call_events = any("call/" in line or "phone_call" in line or "voip_call" in line for line in phone_timeline)
    has_call_transcripts = any(t.get("source_kind") in ("call", "app_call") for t in transcripts)
    has_loc_events = any("loc/" in line for line in phone_timeline)
    asr_provider = str(cfg.get("asr", {}).get("provider") or "minimax").strip().lower()

    # 1. Recording privacy / quiet hours & Home location
    if "rec_night_privacy" not in dismissed and (has_any_rec_audio or coverage.get("phone_transcripts", 0) > 0):
        hints.append({
            "id": "rec_night_privacy",
            "title": "设置夜间停录时段与「在家不录」规则",
            "reason": "检测到手机正在录音；设置夜间停录（默认推荐 23:00–07:00）和家的定位/Wi-Fi 后，可避免录进夜间空白或家庭隐私。",
            "recommended_action": "回家连上家里 Wi-Fi 时，让 AI 执行一键设置（也可先只按时间停录）。",
            "command": "daily-pilot phone privacy set --night 23:00-07:00 --home-here",
            "dismiss_command": "daily-pilot record dismiss-hint rec_night_privacy",
        })

    # 1b. Who wrote on WeChat: the phone kept only a count (people who had the app before it could keep the sender
    #     and the first line are left on "count only" until they say otherwise), and no computer records fill the gap
    if "chat_preview_off" not in dismissed and count_only_chats >= 3 and not coverage.get("wechat_chats"):
        hints.append({
            "id": "chat_preview_off",
            "title": "让手机记下微信消息是谁发的、开头说了什么",
            "reason": f"今天手机收到 {count_only_chats} 条微信或企业微信消息，按现在的设置只记了条数，整理时不知道是谁找过你。"
                      "打开以后每条新消息多记两样：是谁发的、这条消息开头的一行（最多 80 个字）。不是完整聊天，随时可以关。",
            "recommended_action": "用户同意就执行命令；不同意就忽略这一条，以后不再提。",
            "command": "daily-pilot phone privacy set --chat-preview on",
            "dismiss_command": "daily-pilot record dismiss-hint chat_preview_off",
        })

    # 2. Phone / WeChat system call recording
    if "call_recording_missing" not in dismissed and has_call_events and not has_call_transcripts:
        hints.append({
            "id": "call_recording_missing",
            "title": "开启手机自带「通话 / 微信语音自动录音」",
            "reason": "今天检测到电话或语音通话事件，但尚未拉到通话录音（Android 限制第三方 App 录通话对方声音，需开启系统自带通话录音）。",
            "recommended_action": "查看你手机品牌对应的 2 行开启路径，开启后 Daily Pilot 会自动拉取并按双声道区分对方/本方。",
            "command": "daily-pilot phone call-rec --json",
            "dismiss_command": "daily-pilot record dismiss-hint call_recording_missing",
        })

    # 3. Lightweight voiceprint enrollment
    if "voiceprint_self" not in dismissed and coverage.get("phone_transcripts", 0) > 0:
        try:
            from daily_pilot.audio.voiceprint import voiceprint_status

            vp = voiceprint_status()
            if not vp.get("has_self_profile"):
                hints.append({
                    "id": "voiceprint_self",
                    "title": "花 30 秒注册本人声纹（<80MB 轻量 ONNX，免 PyTorch）",
                    "reason": "今天已有环境录音转写，但尚未建本人声纹档案；注册后每句环境对话会自动标出哪句是「本人」说的，整理更准。",
                    "recommended_action": "录一段 30 秒清晰的自己说话录音，运行声纹建档。",
                    "command": "daily-pilot voiceprint setup && daily-pilot voiceprint enroll <音频路径> --name 本人",
                    "dismiss_command": "daily-pilot record dismiss-hint voiceprint_self",
                })
        except Exception:
            pass

    # 4. All-day recording not yet enabled
    if (
        "enable_all_day_rec" not in dismissed
        and cfg.get("phone", {}).get("enabled", True)
        and asr_provider != "none"
        and coverage.get("phone_timeline", 0) > 0
        and not has_any_rec_audio
    ):
        hints.append({
            "id": "enable_all_day_rec",
            "title": "开启伴侣 App 全天环境录音（可选）",
            "reason": "你的手机伴侣 App 与语音转写都已就绪，但当前尚未产生全天录音文件（默认关闭保护隐私）。",
            "recommended_action": "如需自动记录日常口头讨论与会议，可开启全天录音并顺手配上夜间 23:00–07:00 自动停录。",
            "command": "daily-pilot phone rec on && daily-pilot phone privacy set --night 23:00-07:00",
            "dismiss_command": "daily-pilot record dismiss-hint enable_all_day_rec",
        })

    # 5. Named frequent places
    if "named_places" not in dismissed and has_loc_events and not named_places and not st.get("phone_places"):
        hints.append({
            "id": "named_places",
            "title": "标记常去地点（家 / 公司）让时间线更易读",
            "reason": "今天已采集到定位轨迹；标记「家」和「公司」后，时间线会直接显示地点名称，同时支持在家自动停录。",
            "recommended_action": "在公司或在家时让 AI 一键把当前位置与 Wi-Fi 存为标记点。",
            "command": "daily-pilot phone privacy set --add-place 公司:work",
            "dismiss_command": "daily-pilot record dismiss-hint named_places",
        })

    return hints[:3]


_TITLE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TITLE_DIGITS = re.compile(r"(?:\d{4}[ -]){2,}\d{2,4}|\d{9,}")  # card-style groups, or 9+ digits in a row; dates stay


def tidy_title(title: str) -> str:
    """A window title as the organizer needs it: what was on screen, without the identifiers that happen to sit
    in it (an e-mail address in the mail client's title, an account, order or card number in a web page's)."""
    title = " ".join(str(title or "").split())
    title = _TITLE_EMAIL.sub("（邮箱）", title)
    return _TITLE_DIGITS.sub("（一串数字）", title)


def pc_day_lines(samples: list[dict[str, Any]], limit: int = 80) -> list[str]:
    """The computer's day in order: which window was in front, from when to when, and what it was showing.
    (One sample every tick, half an hour by default: a sketch of the day, not a stopwatch.)"""
    runs: list[list[Any]] = []          # [first seen, last seen, app, window titles in order]
    for smp in samples:
        t = str(smp.get("time") or "")[:5]
        app = str(smp.get("app") or "").strip()
        if not t or not app or app == "unknown":
            continue
        title = tidy_title(smp.get("title") or "")
        if title.endswith(app):
            title = title[: -len(app)].rstrip(" -–—|·")
        if runs and runs[-1][2] == app:
            runs[-1][1] = t
            if title and title not in runs[-1][3]:
                runs[-1][3].append(title)
        else:
            runs.append([t, t, app, [title] if title else []])
    lines = []
    for first, last, app, titles in runs:
        span = first if first == last else f"{first}–{last}"
        shown = "、".join(x if len(x) <= 50 else x[:49] + "…" for x in titles[:3])
        lines.append(f"{span} {app}" + (f"：{shown}" + ("等" if len(titles) > 3 else "") if shown else ""))
    return lines[:limit]


FOLLOW_DAYS = 14          # how far back the follow-up on one to-do goes
FOLLOW_LINES = 12         # lines per to-do
FOLLOW_CHARS = 30000      # the whole section


def _named(name: str, *places: str) -> bool:
    """The person a to-do names is the one in this chat / notice ("李姐" in "李姐（公司）", "老李姐")."""
    name = name.strip()
    return len(name) >= 2 and any(name in str(p or "") for p in places)


def followup_lines(data_dir: Path, items: list[dict[str, Any]], today: str,
                   per_item: int = FOLLOW_LINES, total_chars: int = FOLLOW_CHARS) -> dict[str, list[str]]:
    """For each to-do still on the list: what the people it names said since it was written down (at most
    FOLLOW_DAYS back): their WeChat chats, the notices they sent to the phone, the recordings that mention
    them. In time order, the latest `per_item` lines. Keyed by the to-do's number."""
    from datetime import date as _date, timedelta as _td

    from daily_pilot.record import phoneday

    try:
        end = _date.fromisoformat(today)
    except ValueError:
        return {}
    cache: dict[str, dict[str, Any]] = {}
    transcript_files: list[Path] | None = None

    def day_data(d: str) -> dict[str, Any]:
        nonlocal transcript_files
        if d in cache:
            return cache[d]
        got: dict[str, Any] = {"wx": [], "chats": [], "notifs": [], "talk": []}
        try:
            raw = json.loads((data_dir / "wechat" / f"{d}.json").read_text(encoding="utf-8"))
            got["wx"] = [c for c in raw.get("chats") or [] if isinstance(c, dict)]
        except (OSError, ValueError, AttributeError):
            pass
        try:
            nd = phoneday.notif_digest(data_dir, d)
            got["chats"], got["notifs"] = nd.get("chats") or [], nd.get("lines") or []
        except Exception:
            pass
        tdir = data_dir / "phone" / "transcripts"
        if transcript_files is None:
            transcript_files = sorted(tdir.glob("*.json"))
        if transcript_files:
            compact = d.replace("-", "")
            for fp in transcript_files:
                if compact not in fp.name and d not in fp.name:
                    continue
                try:
                    t = json.loads(fp.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(t, dict) and t.get("text"):
                    got["talk"].append((str(t.get("file_mtime") or "")[11:16], str(t["text"])))
        cache[d] = got
        return got

    out: dict[str, list[str]] = {}
    used = 0
    for it in items:
        names = [n for n in dict.fromkeys(it.get("people") or []) if len(str(n).strip()) >= 2]
        if not names:
            continue
        try:
            first = max(_date.fromisoformat(str(it.get("day"))), end - _td(days=FOLLOW_DAYS))
        except ValueError:
            first = end - _td(days=FOLLOW_DAYS)
        rows: list[tuple[str, str, str]] = []
        d = first
        while d <= end:
            ds = d.isoformat()
            dd = day_data(ds)
            md = ds[5:]
            for name in names:
                for c in dd["wx"]:
                    chat = str(c.get("display_name") or c.get("username") or "")
                    whole = not c.get("is_group") and _named(name, chat)
                    for m in c.get("messages") or []:
                        who = str(m.get("sender") or "")
                        if not (whole or _named(name, who)):
                            continue
                        who = "我" if m.get("from_me") else (who or chat)
                        where = f"微信「{chat}」" if c.get("is_group") else "微信"
                        rows.append((ds, str(m.get("time") or "")[11:16], f"{where} {who}：{_short(m.get('text'), 100)}"))
                for c in dd["chats"]:
                    if _named(name, c.get("who")):
                        said = " / ".join(c.get("first_lines") or []) or f"发来 {c.get('count', 0)} 条"
                        rows.append((ds, str(c.get("span") or "")[:5], f"{c.get('app', '')}通知 {c.get('who')}：{_short(said, 120)}"))
                for n in dd["notifs"]:
                    if _named(name, n) and n.startswith("["):
                        rows.append((ds, n[1:6], "通知 " + _short(n[n.find("]") + 1:], 120)))
                for hm, text in dd["talk"]:
                    for sent in re.split(r"(?<=[。！？!?\n])", text):
                        if _named(name, sent):
                            rows.append((ds, hm, "录音：" + _short(sent, 100)))
            d += _td(days=1)
        lines = [f"{ds[5:]} {hm} {what}".replace("  ", " ") for ds, hm, what in sorted(dict.fromkeys(rows))][-per_item:]
        if not lines:
            continue
        size = sum(len(x) for x in lines)
        if used + size > total_chars:
            break
        used += size
        out[str(it["id"])] = lines
    return out


def _short(value: Any, limit: int) -> str:
    s = " ".join(str(value or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def pack_day_bundle(date_str: str | None = None) -> dict[str, Any]:
    cfg = load_config()
    day = date_str or datetime.now().strftime("%Y-%m-%d")
    data_dir = Path(cfg["paths"]["data_dir"]).expanduser()
    bundle_dir = data_dir / "bundles"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    # 1. PC presence summary
    pc_file = data_dir / "pc" / f"{day}.jsonl"
    pc_apps: Counter[str] = Counter()
    pc_samples: list[dict[str, Any]] = []
    if pc_file.is_file():
        with pc_file.open(encoding="utf-8", errors="ignore") as source:
            for line in source:
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        pc_apps[obj.get("app", "unknown")] += 1
                        pc_samples.append(obj)
                except (ValueError, TypeError):
                    continue

    # 2. Phone transcripts & notifications
    transcripts: list[dict[str, Any]] = []
    raw_transcripts: list[dict[str, Any]] = []
    trans_dir = data_dir / "phone" / "transcripts"
    if trans_dir.is_dir():
        compact_day = day.replace("-", "")
        for fp in sorted(trans_dir.glob("*.json")):
            if compact_day in fp.name or day in fp.name:
                try:
                    t = json.loads(fp.read_text(encoding="utf-8"))
                    if t.get("text"):
                        raw_transcripts.append({
                            "file": fp.stem,
                            "source_kind": t.get("source_kind", "rec"),
                            "text": str(t["text"]),
                            "file_mtime": t.get("file_mtime", ""),
                        })
                        transcripts.append({
                            "file": fp.stem,
                            "source_kind": t.get("source_kind", "rec"),
                            "text": t["text"][:3000],
                        })
                except Exception:
                    pass

    # what the phone app wrote: read in its real line format and boiled down to what makes a day (see phoneday.py)
    from daily_pilot.record import phoneday

    notif = phoneday.notif_digest(data_dir, day)
    tl = phoneday.timeline_digest(data_dir, day, places=load_state().get("phone_places") or [])
    notifs: list[str] = notif["lines"]
    phone_timeline: list[str] = tl["lines"]

    # 3. WeChat chats: the whole day of every chat when it fits; a busy day shares a budget, and a chat that does not
    # fit keeps its start and its end and says how many lines in between were left out (they stay in wechat/<day>.json)
    wx_chats: list[dict[str, Any]] = []
    wx_more_chats = 0
    wx_file = data_dir / "wechat" / f"{day}.json"
    if wx_file.is_file():
        try:
            wx_raw = json.loads(wx_file.read_text(encoding="utf-8"))
            raw_chats = [c for c in wx_raw.get("chats", []) if isinstance(c, dict) and c.get("messages")]
            # one-to-one chats first (a single line from one person can matter more than a busy group), then by size
            raw_chats.sort(key=lambda c: (bool(c.get("is_group")), -len(c.get("messages") or [])))
            wx_more_chats = max(0, len(raw_chats) - WX_CHAT_LIMIT)
            picked: list[tuple[dict[str, Any], list[str]]] = []
            for c in raw_chats[:WX_CHAT_LIMIT]:
                # who said it: without this the organizer cannot tell the user's words from the other side's, and
                # puts lines in the wrong mouth. One-to-one chats often leave the other side's sender empty.
                other = "" if c.get("is_group") else str(c.get("display_name") or "")

                def _who(m: dict[str, Any], other: str = other) -> str:
                    return "我" if m.get("from_me") else str(m.get("sender") or other)

                picked.append((c, [f"[{m['time'][11:16]}] {_who(m)}：{m['text']}" if _who(m) else f"[{m['time'][11:16]}] {m['text']}"
                                   for m in c.get("messages", [])]))
            shares = share_budget([sum(len(x) + 1 for x in lines) for _c, lines in picked], WX_CHAR_BUDGET, WX_CHAT_FLOOR)
            for (c, lines), budget in zip(picked, shares):
                msgs, left_out = fit_lines(lines, budget)
                wx_chats.append({
                    "chat": c.get("display_name", c.get("username", "")),
                    "is_group": c.get("is_group", False),
                    "count": len(c.get("messages", [])) + int(c.get("truncated") or 0),
                    "messages": msgs,
                    "left_out": left_out + int(c.get("truncated") or 0),
                })
        except Exception:
            pass

    # who wrote, as far as the phone's notifications tell. A conversation whose real WeChat record is in this bundle
    # is said better there (both sides, every line), so it is left out here. Only that conversation: the computer
    # may have been asleep half the day, or hold another account, and then the phone is the only one who saw the rest.
    have = {str(c["chat"]) for c in wx_chats}
    phone_chats = [c for c in notif.get("chats") or [] if not (c["app"] == "微信" and c["who"] in have)]

    coverage = {
        "pc_samples": len(pc_samples),
        "phone_transcripts": len(transcripts),
        "phone_notifs": notif["total"],
        "phone_chat_people": len(phone_chats),
        "phone_timeline": tl["rows"],
        "wechat_chats": len(wx_chats),
    }

    hints = build_optimization_hints(data_dir, cfg, transcripts, tl["kinds"], coverage, named_places=tl["named_places"],
                                     count_only_chats=0 if notif.get("chats") else int(notif.get("count_only_chats") or 0))

    ctx: dict[str, Any] = {}
    try:
        from daily_pilot.record import followup
        from daily_pilot.record.vault import get_vault_dir

        ctx = followup.context(get_vault_dir(), day)
    except Exception:
        ctx = {}
    follow: dict[str, list[str]] = {}
    try:
        follow = followup_lines(data_dir, ctx.get("open_todos") or [], day)
    except Exception:
        follow = {}

    vc_candidates: list[dict[str, Any]] = []
    vc_cfg = cfg.get("voice_commands") if isinstance(cfg.get("voice_commands"), dict) else {}
    if vc_cfg.get("enabled") and vc_cfg.get("triggers") and raw_transcripts:
        try:
            from daily_pilot.record import voice_commands as VC

            vc_state = VC.load_state(data_dir / "voice_commands_state.json")
            found = VC.scan_transcripts(
                raw_transcripts,
                day,
                vc_cfg.get("triggers") or [],
                vc_cfg.get("aliases") or [],
                fuzzy=bool(vc_cfg.get("fuzzy", True)),
            )
            vc_candidates = VC.annotate_candidates(found, state=vc_state, ledger_items=ctx.get("open_todos") or [])
        except Exception:
            vc_candidates = []

    bundle = {
        "date": day,
        "context": ctx,
        "todo_followups": follow,
        "voice_commands": vc_candidates,
        "coverage": coverage,
        "pc_top_apps": pc_apps.most_common(12),
        "pc_day": pc_day_lines(pc_samples),
        "transcripts": transcripts,
        "phone_day": tl["facts"],
        "phone_timeline": phone_timeline,
        "phone_notifs": notifs,
        "phone_chats": phone_chats,
        "wechat_chats": wx_chats,
        "optimization_hints": hints,
    }

    json_path = bundle_dir / f"{day}.json"
    atomic_write_text(json_path, json.dumps(bundle, ensure_ascii=False, indent=2))

    # Render concise Markdown bundle so any AI (Codex / Claude / Antigravity) can read it directly
    md_lines = [f"# {day} 个人记录素材包", ""]
    try:
        md_lines.extend(followup.context_md(ctx))
    except Exception:
        pass
    try:
        from daily_pilot.record import said

        md_lines.extend(said.bundle_lines(data_dir, day))
    except Exception:
        pass
    if vc_candidates:
        try:
            from daily_pilot.record import voice_commands as VC

            md_lines.extend(VC.render_section_md(vc_candidates))
        except Exception:
            pass
    if follow:
        texts = {str(t.get("id")): str(t.get("text", "")) for t in ctx.get("open_todos") or []}
        md_lines.append(f"## 待办的后续（挂着的事里提到的人，从记下那天起最多 {FOLLOW_DAYS} 天的往来，按时间；每件最多 {FOLLOW_LINES} 条）")
        for tid, rows in follow.items():
            md_lines.append(f"### [{tid}] {texts.get(tid, '')}")
            md_lines.extend(f"- {r}" for r in rows)
        md_lines.append("")
    md_lines += [
        "## 数据覆盖度",
        f"- 电脑采样：{coverage['pc_samples']} 条",
        f"- 手机录音转写：{coverage['phone_transcripts']} 段",
        f"- 手机通知：{coverage['phone_notifs']} 条",
        f"- 手机时间线：{coverage['phone_timeline']} 条",
        f"- 微信会话：{coverage['wechat_chats']} 个",
        "",
    ]
    if pc_apps:
        md_lines.append("## 电脑上的一天（隔一阵记一次最前面的窗口，是个大概）")
        md_lines.extend(f"- {n}" for n in bundle["pc_day"])
        md_lines.append("- 出现最多的：" + "、".join(f"{app}（{cnt} 次）" for app, cnt in pc_apps.most_common(6) if app != "unknown"))
        md_lines.append("")
    if transcripts:
        md_lines.append("## 手机录音转写")
        for t in transcripts:
            src_label = {"call": "电话录音", "app_call": "微信/应用通话"}.get(t.get("source_kind", ""), "环境录音")
            md_lines.append(f"### {t['file']}（{src_label}）\n{t['text']}\n")
    if phone_timeline:
        md_lines.append("## 手机上的一天")
        md_lines.extend(n if n.startswith("  ") else f"- {n}" for n in phone_timeline)
        md_lines.append("")
    if notifs:
        md_lines.append(f"## 手机通知摘录（今天共 {coverage['phone_notifs']} 条；重复的合并了，常驻的不算）")
        md_lines.extend(f"- {n}" for n in notifs)
        md_lines.append("")
    if phone_chats:
        md_lines.append("## 谁发来过消息（手机通知里看到的：只有对方发来的消息、每条只有开头一行，没有你回的话，在聊天窗口里直接看的也不在这里"
                        + ("；下面「微信聊天摘录」里有的会话不在这里重复" if wx_chats else "") + "）")
        md_lines.extend(f"- {n}" for n in phoneday.chat_lines(phone_chats))
        if notif.get("chats_more"):
            md_lines.append(f"- 另有 {notif['chats_more']} 个人或群也发来过消息，没有列出（这里只列消息最多的 {phoneday.CHAT_LIMIT} 个）")
        md_lines.append("")
    if wx_chats:
        md_lines.append("## 微信聊天摘录")
        md_lines.append("（每条前面写着是谁说的，「我」是用户本人。）")
        for c in wx_chats:
            tag = "群聊" if c["is_group"] else "私聊"
            cut = f"，这里放不下全部，中间省略了 {c['left_out']} 条" if c.get("left_out") else ""
            md_lines.append(f"### {c['chat']}（{tag}，{c['count']} 条{cut}）")
            md_lines.extend(f"- {m}" for m in c["messages"])
            md_lines.append("")
        if wx_more_chats:
            md_lines.append(f"（另有 {wx_more_chats} 个群聊没有放进来：这里最多放 {WX_CHAT_LIMIT} 个会话，私聊优先。）")
            md_lines.append("")
    if hints:
        md_lines.append("## 可顺手优化的配置建议（供 AI 在汇报结尾挑 1–2 条问用户，由用户决定）")
        for h in hints:
            md_lines.append(f"- **[{h['id']}] {h['title']}**：{h['reason']}（命令：`{h['command']}`；忽略：`{h['dismiss_command']}`）")
        md_lines.append("")

    md_path = bundle_dir / f"{day}.md"
    atomic_write_text(md_path, "\n".join(md_lines))

    return {
        "ok": True,
        "date": day,
        "coverage": coverage,
        "optimization_hints": hints,
        "open_todos": len(ctx.get("open_todos") or []),
        "voice_commands_pending": sum(1 for c in vc_candidates if c.get("state") == "pending"),
        "bundle_json": str(json_path),
        "bundle_md": str(md_path),
    }
