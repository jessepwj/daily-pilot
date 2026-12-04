"""Publish AI-organized daily record into Obsidian Second Brain Vault + local HTML timeline."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.record.vault import append_log, ensure_index_link, get_vault_dir, init_vault, update_hot_cache


def _safe_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "未命名"


def publish_daily_record(payload: dict[str, Any], vault_dir: str | None = None) -> dict[str, Any]:
    """Write structured daily summary into Obsidian wiki + todos + decisions + people + HTML timeline."""
    root = get_vault_dir(vault_dir)
    init_vault(root, save_to_config=False)

    day = str(payload.get("date") or datetime.now().strftime("%Y-%m-%d"))
    summary = str(payload.get("summary") or "").strip()
    timeline = payload.get("timeline") or []
    todos = payload.get("todos") or []
    decisions = payload.get("decisions") or []
    people = payload.get("people") or []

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
    if todos:
        lines.append("## 新增待办与承诺")
        for td in todos:
            lines.append(f"- [ ] {td}")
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

    # 2. Append todos -> `wiki/todos.md`
    if todos:
        todos_file = root / "wiki" / "todos.md"
        existing = todos_file.read_text(encoding="utf-8") if todos_file.exists() else "# 待办与承诺\n\n"
        added_lines = []
        for td in todos:
            row = f"- [ ] [{day}] {td}"
            if row not in existing:
                added_lines.append(row)
        if added_lines:
            with todos_file.open("a", encoding="utf-8") as f:
                f.write("\n".join(added_lines) + "\n")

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

    append_log(root, f"日报 {day}", f"写入 {len(timeline)} 条时间线、{len(todos)} 条待办、{len(decisions)} 条决定")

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
        "todos_added": len(todos),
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
