"""Publish AI-organized daily record into Obsidian Second Brain Vault + local HTML timeline."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.record.vault import append_log, ensure_index_link, get_vault_dir, init_vault, update_hot_cache


def _day_has_material(day: str) -> bool | None:
    """Whether anything was collected for that day, read from the bundle packed for it (None: no bundle, unknown)."""
    try:
        from daily_pilot.config import load_config

        f = Path(load_config()["paths"]["data_dir"]).expanduser() / "bundles" / f"{day}.json"
        cov = json.loads(f.read_text(encoding="utf-8")).get("coverage") or {}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return any(int(cov.get(k) or 0) > 0 for k in ("phone_transcripts", "wechat_chats", "phone_timeline", "phone_notifs", "pc_samples"))


def _day_bundle(day: str) -> tuple[str, list[str] | None]:
    """The material packed for that day (where the organizer's quotes are looked up), and the numbers of the
    to-dos its 前情提要 showed (None: no bundle, so nobody knows what was shown)."""
    try:
        from daily_pilot.config import load_config

        base = Path(load_config()["paths"]["data_dir"]).expanduser() / "bundles"
    except (KeyError, TypeError):
        return "", None
    md = ""
    try:
        md = (base / f"{day}.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    shown: list[str] | None = None
    try:
        ctx = json.loads((base / f"{day}.json").read_text(encoding="utf-8")).get("context") or {}
        shown = [str(t.get("id")) for t in ctx.get("open_todos") or [] if isinstance(t, dict) and t.get("id")]
    except (OSError, ValueError, AttributeError):
        shown = None
    return md, shown


def _day_voice_commands(day: str) -> tuple[list[dict[str, Any]], Path | None]:
    """Pending voice-keyword candidates packed for `day`, plus the cross-round state file path."""
    try:
        from daily_pilot.config import load_config

        data_dir = Path(load_config()["paths"]["data_dir"]).expanduser()
        f = data_dir / "bundles" / f"{day}.json"
        if not f.is_file():
            return [], data_dir / "voice_commands_state.json"
        raw = json.loads(f.read_text(encoding="utf-8")).get("voice_commands") or []
        pending = [c for c in raw if isinstance(c, dict) and c.get("cmd_id") and c.get("state") == "pending"]
        return pending, data_dir / "voice_commands_state.json"
    except Exception:
        return [], None


def _safe_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "未命名"


def publish_daily_record(payload: dict[str, Any], vault_dir: str | None = None) -> dict[str, Any]:
    """Write structured daily summary into Obsidian wiki + todos + decisions + people + HTML timeline."""
    root = get_vault_dir(vault_dir)
    init_vault(root, save_to_config=False)

    day = str(payload.get("date") or datetime.now().strftime("%Y-%m-%d"))
    summary = str(payload.get("summary") or "").strip()
    timeline = payload.get("timeline") or []
    from daily_pilot.record import followup

    # a to-do is a sentence (older organizers) or {"text", "type", "who", "due", "money_or_promise"}
    todo_entries = [e for e in (followup.todo_entry(td) for td in (payload.get("todos") or [])) if e]
    todos = [e["text"] for e in todo_entries]
    reviews = payload.get("todos_review") if isinstance(payload.get("todos_review"), list) else []
    decisions = payload.get("decisions") or []
    people = payload.get("people") or []

    # A past day with nothing in it is not drawn: it would be a blank page in the album ("今天没有留下多少记录")
    # for a day the person may not even have been using this yet. Today may be quiet; that is still today.
    block = payload.get("story") if isinstance(payload.get("story"), dict) else {}
    body = timeline or todos or decisions or people or block.get("panels") or payload.get("todos_done") or reviews
    if day < datetime.now().strftime("%Y-%m-%d") and not body and (not summary or _day_has_material(day) is False):
        # (a lone sentence about a day nothing was collected for is filler, however politely it is worded)
        return {"ok": True, "skipped": True, "date": day,
                "note": "这一天没有任何内容，没有发布（发布了只会是一张空白页）。只整理有素材的日子。"}

    # 1. Write Obsidian daily page `wiki/daily/YYYY-MM-DD.md`
    daily_file = root / "wiki" / "daily" / f"{day}.md"
    lines = [
        "---",
        f"date: {day}",
        "type: daily-record",
        "source: daily-pilot",
        "---",
        "",
        f"# {day} 个人记录",
        "",
    ]
    if summary:
        lines += ["## 今日概览", summary, ""]
    if timeline:
        lines.append("## 时间线")
        for item in timeline:
            if isinstance(item, dict):
                t = item.get("time", "")
                title = item.get("title", "")
                detail = item.get("detail", "")
                lines.append(f"- **{t}** {title}" + (f"：{detail}" if detail else ""))
            else:
                lines.append(f"- {item}")
        lines.append("")
    if todo_entries:
        lines.append("## 新增待办与承诺")
        for e in todo_entries:
            kind = {"waiting": "（在等别人）", "ai": "（交给 AI）"}.get(e["state"], "")
            lines.append(f"- [ ] {e['text']}{kind}")
        lines.append("")
    if decisions:
        lines.append("## 重要决定")
        for dec in decisions:
            lines.append(f"- {dec}")
        lines.append("")
    if people:
        lines.append("## 涉及人物")
        for p in people:
            name = p["name"] if isinstance(p, dict) else str(p)
            note = p.get("note", "") if isinstance(p, dict) else ""
            lines.append(f"- [[{name}]]" + (f"：{note}" if note else ""))
        lines.append("")

    daily_file.write_text("\n".join(lines), encoding="utf-8")
    ensure_index_link(root, "每日记录", f"- [[daily/{day}|{day}]]")

    # 2a. Following up. Every item still on the list gets the organizer's verdict: closed on evidence that can be
    #     found again in the day's material, otherwise "looks done" for the person to confirm with one tap.
    bundle_md, shown = _day_bundle(day)
    before = {t["id"]: t for t in followup.pending_todos(root, day)}
    review: dict[str, Any] = {"closed": [], "maybe": [], "unknown": [], "reviewed": []}
    try:
        review = followup.apply_review(root, reviews, day, bundle_md, legacy_done=payload.get("todos_done") or [])
    except Exception as exc:
        review["error"] = f"{type(exc).__name__}: {exc}"

    # 2. New to-dos -> `wiki/todos.md` (a thing already on the list, in slightly different words, is not written twice)
    todos_new: list[dict[str, Any]] = []
    todos_already: list[str] = []
    if todo_entries:
        todos_new, todos_already = followup.add_todos(root, payload.get("todos") or [], day)

    # 2c. Voice-keyword commands: record verdicts so later rounds never repeat, and surface accepted tasks for execution
    vc_pending, vc_state_path = _day_voice_commands(day)
    vc_reviews = payload.get("voice_commands_review") if isinstance(payload.get("voice_commands_review"), list) else []
    vc_accepted: list[dict[str, Any]] = []
    vc_seen_ids: set[str] = set()
    if vc_reviews and vc_state_path is not None:
        from daily_pilot.record import voice_commands as VC

        vc_by_id = {str(c.get("cmd_id")): c for c in vc_pending}
        for rev in vc_reviews:
            if not isinstance(rev, dict):
                continue
            cid = str(rev.get("id") or rev.get("cmd_id") or "").strip()
            verdict = str(rev.get("verdict") or "").strip().lower()
            if not cid or verdict not in ("accept", "ignore"):
                continue
            vc_seen_ids.add(cid)
            cand = vc_by_id.get(cid) or {}
            quote = str(rev.get("quote") or cand.get("hit_text") or "").strip()
            if verdict == "ignore":
                VC.record_command(
                    vc_state_path,
                    cid,
                    day=day,
                    status="ignored",
                    by_round="每日整理",
                    reason=str(rev.get("reason") or "整理判定忽略").strip(),
                    quote=quote,
                )
                continue
            task_text = str(rev.get("task") or rev.get("text") or "").strip()
            if not task_text:
                continue
            label_text = task_text if task_text.startswith("【语音指令】") else f"【语音指令】{task_text}"
            added_vc, _ = followup.add_todos(
                root,
                [{"text": label_text, "type": "交给AI", "money_or_promise": bool(rev.get("risk"))}],
                day,
            )
            todo_id = str(added_vc[0]["id"]) if added_vc else ""
            if added_vc:
                todos_new.extend(added_vc)
            VC.record_command(
                vc_state_path,
                cid,
                day=day,
                status="accepted",
                by_round="每日整理",
                todo_id=todo_id,
                task=task_text,
                quote=quote,
            )
            vc_accepted.append({
                "cmd_id": cid,
                "todo_id": todo_id,
                "task": task_text,
                "quote": quote,
                "risk": bool(rev.get("risk")),
                "at": str(cand.get("at") or ""),
            })
    vc_unreviewed = [
        {"cmd_id": c["cmd_id"], "at": c.get("at", ""), "hit_text": c.get("hit_text", "")}
        for c in vc_pending
        if c["cmd_id"] not in vc_seen_ids
    ]

    # 2b. "Looks done" nobody tapped for long enough is put away; what was shown to the organizer but got no verdict is named
    auto_closed: list[dict[str, Any]] = []
    try:
        auto_closed = followup.auto_confirm(root)
    except Exception:
        auto_closed = []
    still = {t["id"]: t for t in followup.pending_todos(root, day)}
    seen = set(review.get("reviewed") or [])
    # without the day's bundle nobody knows what was shown: everything that was already on the list before this day
    asked = shown if shown is not None else [i for i, t in before.items() if t["day"] < day]
    unreviewed = [{"id": i, "text": still[i]["text"]} for i in dict.fromkeys(asked) if i in still and i not in seen]

    # 3. Append decisions -> `wiki/decisions.md`
    if decisions:
        dec_file = root / "wiki" / "decisions.md"
        existing = dec_file.read_text(encoding="utf-8") if dec_file.exists() else "# 重要决定与偏好\n\n"
        added_lines = []
        for dec in decisions:
            row = f"- [{day}] {dec}（详见 [[daily/{day}]]）"
            if row not in existing:
                added_lines.append(row)
        if added_lines:
            with dec_file.open("a", encoding="utf-8") as f:
                f.write("\n".join(added_lines) + "\n")

    # 4. Update people pages -> `wiki/people/<name>.md`
    updated_people: list[str] = []
    for p in people:
        if isinstance(p, dict):
            name = str(p.get("name", "")).strip()
            note = str(p.get("note", "")).strip()
        else:
            name, note = str(p).strip(), ""
        if not name:
            continue
        pfile = root / "wiki" / "people" / f"{_safe_filename(name)}.md"
        if not pfile.exists():
            pfile.write_text(f"# {name}\n\n## 互动记录\n", encoding="utf-8")
            ensure_index_link(root, "人物", f"- [[people/{_safe_filename(name)}|{name}]]")
        entry = f"- [{day}] {note or '当天有交流'}（详见 [[daily/{day}]]）\n"
        if entry not in pfile.read_text(encoding="utf-8"):
            with pfile.open("a", encoding="utf-8") as f:
                f.write(entry)
            updated_people.append(name)

    # 5. Render standalone local HTML timeline page & refresh claude-obsidian hot.md cache
    html_file = _render_html(root, day, summary, timeline, todos, decisions)
    update_hot_cache(root, day, summary, [str(t) for t in todos])

    # 5b. Draw the day as a comic (the page ordinary people actually read). Never let it break the publish.
    story_res: dict[str, Any] = {"ok": False, "skipped": True}
    story_checks: list[dict[str, str]] = []
    from daily_pilot.config import load_config as _load_cfg

    if _load_cfg().get("story", {}).get("enabled", True):
        try:
            from daily_pilot.story.render import publish_story

            mine_new = [e["text"] for e in todo_entries if e["state"] == "open"]
            still_open = [t for t in followup.open_todos(root, day)       # only what the person still has to do
                          if t["day"] < day and not any(followup.same_todo(t["text"], x) for x in mine_new)]
            story_payload = {**payload, "carry_todos": still_open[:3], "done_todos": followup.done_on(root, day)}
            try:  # quotes, speakers and times checked against the day's material; numbers kept off the picture
                from daily_pilot.story.checks import check_story

                mat_file = Path(_load_cfg()["paths"]["data_dir"]).expanduser() / "bundles" / f"{day}.md"
                story_payload, story_checks = check_story(story_payload, mat_file.read_text(encoding="utf-8") if mat_file.is_file() else "")
            except Exception as exc:
                story_checks = [{"where": "核对", "action": "error", "why": f"{type(exc).__name__}: {exc}", "text": ""}]
            story_res = publish_story(root, story_payload, welcome=True)
        except Exception as exc:
            story_res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    story_push: dict[str, Any] = {"skipped": True}
    if story_res.get("ok"):
        _point_timeline_at_story(root, day)
        if vault_dir is None:  # only the user's real record goes to the phone, never a demo or a test folder
            try:
                from daily_pilot.story.push import push_after_publish

                story_push = push_after_publish(root)
            except Exception as exc:
                story_push = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if vault_dir is None and story_push.get("skipped") and not story_res.get("ok"):
        try:  # no comic went out (switched off): the phone's to-do list still follows
            from daily_pilot.story.push import push_todos_after_change

            push_todos_after_change(root, full=False)
        except Exception:
            pass

    append_log(root, f"日报 {day}", f"写入 {len(timeline)} 条时间线、{len(todos)} 条待办、{len(decisions)} 条决定")

    if vault_dir is None:  # only the user's real vault counts as "organized today"
        try:
            from daily_pilot.record.organize import mark_published

            mark_published(day)
        except Exception:
            pass

    # 6. Automatic PC raw-data cleanup after organizing & publishing (strictly protects wiki/timeline/transcripts & unpublished days)
    retention_res: dict[str, Any] = {"skipped": True}
    from daily_pilot.config import load_config
    from daily_pilot.record.retention import run_pc_retention

    if load_config().get("retention", {}).get("auto_cleanup_on_publish", True):
        try:
            retention_res = run_pc_retention(dry_run=False, vault_dir=root)
        except Exception as exc:
            retention_res = {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "date": day,
        "vault_dir": str(root),
        "daily_md": str(daily_file),
        "timeline_html": str(html_file),
        "story_html": story_res.get("story_html", ""),
        "story_album_html": story_res.get("album_html", ""),
        "story": story_res,
        "story_on_phone": story_push,
        "story_checks": story_checks,
        "todos_added": len(todos_new),
        "todos_already_listed": todos_already,
        "todos_closed": review.get("closed", []) + auto_closed,
        "todos_maybe": review.get("maybe", []),
        "todos_unreviewed": unreviewed,
        **({"todos_review_hint": f"还有 {len(unreviewed)} 件挂着的事没给结论（见 todos_unreviewed）：每一件都在 todos_review 里补一个结论，再发布一次（同一天会覆盖）。"}
           if unreviewed else {}),
        **({"todos_review_unknown": review["unknown"]} if review.get("unknown") else {}),
        "todos_open": _open_summary(root, day),
        "todos_counts": followup.counts(list(still.values())),
        **({"voice_commands_accepted": vc_accepted} if vc_accepted else {}),
        **({"voice_commands_unreviewed": vc_unreviewed,
            "voice_commands_hint": f"有 {len(vc_unreviewed)} 条预扫到的语音关键词指令未裁决（见 voice_commands_unreviewed）：请在 voice_commands_review 里逐条给 accept 或 ignore 后重新发布。"}
           if vc_unreviewed else {}),
        "decisions_added": len(decisions),
        "people_updated": updated_people,
        "retention": retention_res,
    }


def _render_html(
    root: Path,
    day: str,
    summary: str,
    timeline: list[Any],
    todos: list[str],
    decisions: list[str],
) -> Path:
    tl_dir = root / "timeline"
    tl_dir.mkdir(parents=True, exist_ok=True)
    tl_items = []
    for item in timeline:
        if isinstance(item, dict):
            t = html.escape(str(item.get("time", "")))
            title = html.escape(str(item.get("title", "")))
            detail = html.escape(str(item.get("detail", "")))
            tl_items.append(f"<li><span class='t'>{t}</span> <b>{title}</b> {detail}</li>")
        else:
            tl_items.append(f"<li>{html.escape(str(item))}</li>")

    todo_html = "".join(f"<li>☐ {html.escape(str(x))}</li>" for x in todos) or "<li>暂无</li>"
    dec_html = "".join(f"<li>{html.escape(str(x))}</li>" for x in decisions) or "<li>暂无</li>"

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(day)} · Daily Pilot</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:780px;margin:32px auto;padding:0 18px;background:#f8fafc;color:#1e293b;line-height:1.65}}
.card{{background:#fff;border-radius:12px;padding:18px 22px;margin:14px 0;box-shadow:0 1px 4px rgba(0,0,0,.06)}}
h1{{font-size:22px;margin:0 0 8px}} h2{{font-size:16px;margin:0 0 10px;color:#0f172a}}
ul{{padding-left:20px;margin:0}} li{{margin:6px 0}} .t{{display:inline-block;min-width:52px;color:#2563eb;font-weight:600}}
</style></head><body>
<h1>{html.escape(day)} 个人记录</h1>
<div class="card"><h2>今日概览</h2><p>{html.escape(summary or "已完成今日归档。")}</p></div>
<div class="card"><h2>时间线</h2><ul>{"".join(tl_items) or "<li>暂无</li>"}</ul></div>
<div class="card"><h2>待办与承诺</h2><ul>{todo_html}</ul></div>
<div class="card"><h2>重要决定</h2><ul>{dec_html}</ul></div>
</body></html>
"""
    day_html = tl_dir / f"{day}.html"
    day_html.write_text(doc, encoding="utf-8")
    # Update latest index.html redirect/copy
    (tl_dir / "index.html").write_text(doc, encoding="utf-8")
    return day_html


def _open_summary(root: Path, day: str) -> dict[str, Any]:
    """How much is still waiting, for the organizer's three-sentence report to the user."""
    try:
        from daily_pilot.record import followup

        items = followup.open_todos(root, day)
    except Exception:
        return {"count": 0}
    oldest = items[0] if items else None
    return {
        "count": len(items),
        "oldest": {"day": oldest["day"], "text": oldest["text"], "age_days": oldest["age_days"]} if oldest else None,
    }


def _point_timeline_at_story(root: Path, day: str) -> None:
    """The plain page above is only the fallback. When the comic was drawn, `timeline/<day>.html` and
    `timeline/index.html` (old links, bookmarks, `verify`) forward to the full-detail look and the album."""
    from daily_pilot.story.render import PRO_THEME

    def forward(target: str, label: str) -> str:
        t = html.escape(target, quote=True)
        return (
            '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="refresh" content="0; url={t}"><title>{html.escape(label)} · Daily Pilot</title>'
            '<style>body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;display:grid;place-items:center;'
            'min-height:90vh;margin:0;background:#fbf3e4;color:#3a2a20}a{color:#296d69;font-weight:700;font-size:18px}</style>'
            f'</head><body><a href="{t}">{html.escape(label)}</a></body></html>\n'
        )

    tl_dir = root / "timeline"
    pro_page = root / "story" / PRO_THEME / f"{day}.html"
    any_page = pro_page if pro_page.is_file() else root / "story" / f"{day}.html"
    if any_page.is_file():
        rel = "../" + any_page.relative_to(root).as_posix()
        (tl_dir / f"{day}.html").write_text(forward(rel, f"打开 {day} 的详细记录"), encoding="utf-8")
    if (root / "story" / "index.html").is_file():
        (tl_dir / "index.html").write_text(forward("../story/index.html", "打开全部画册"), encoding="utf-8")
