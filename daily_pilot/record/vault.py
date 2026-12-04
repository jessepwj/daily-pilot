"""Obsidian Second Brain (claude-obsidian style) vault initializer, writer, and lightweight search."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.config import apply_answers, load_config

DEFAULT_VAULT_AGENTS = """# 个人第二大脑知识库（Obsidian + Daily Pilot）

本目录是你的 Obsidian 知识库（基于 `claude-obsidian` 理念的精简结构），Daily Pilot 每天整理出来的日记、待办、决定和人物动态都会沉淀在这里。

## 目录分工
- `wiki/daily/YYYY-MM-DD.md`：每日记录与复盘（含时间线、关键对话、待办、决定）
- `wiki/todos.md`：待办与承诺总表（持续跟进直到完成）
- `wiki/decisions.md`：重要决定与长期偏好记录
- `wiki/people/<姓名>.md`：人物活页（往来记录、约定、关键背景）
- `wiki/projects/<项目>.md`：项目/主题活页
- `wiki/index.md`：知识库总索引
- `wiki/log.md`：变更流水

## 给 AI 助手的读写约定
1. 写笔记使用 Obsidian 双链 `[[页面名]]`，优先更新已有活页，不重复建同类新页。
2. 回答「上次怎么定的」「欠谁什么」「某件事现状」时，先检索 `wiki/` 再答复。
3. 闲聊与重复解释不落库；实质进展、决定、待办与人物变化及时写入并追加一行到 `wiki/log.md`。
"""


def get_vault_dir(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    cfg = load_config()
    return Path(cfg["paths"]["output_dir"]).expanduser().resolve()


def init_vault(vault_dir: str | Path | None = None, save_to_config: bool = True) -> dict[str, Any]:
    """Initialize an Obsidian-ready second-brain vault without overwriting existing user notes."""
    root = get_vault_dir(str(vault_dir) if vault_dir else None)
    root.mkdir(parents=True, exist_ok=True)

    created: list[str] = []
    for rel_dir in (".obsidian", "wiki/daily", "wiki/people", "wiki/projects", "timeline"):
        d = root / rel_dir
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(rel_dir)

    obsidian_app = root / ".obsidian" / "app.json"
    if not obsidian_app.exists():
        obsidian_app.write_text(
            json.dumps({"useMarkdownLinks": False, "newLinkFormat": "shortest"}, indent=2) + "\n",
            encoding="utf-8",
        )
        created.append(".obsidian/app.json")

    seed_files = {
        "AGENTS.md": DEFAULT_VAULT_AGENTS,
        "wiki/index.md": "# 知识库总索引\n\n## 核心入口\n- [[todos|待办与承诺]]\n- [[decisions|重要决定]]\n\n## 每日记录\n\n## 人物\n\n## 项目与主题\n",
        "wiki/log.md": "# 知识库变更流水\n\n",
        "wiki/todos.md": "# 待办与承诺\n\n> 格式：`- [ ] [YYYY-MM-DD] 事项（相关人：[[名字]]）`\n\n",
        "wiki/decisions.md": "# 重要决定与偏好\n\n",
    }
    for rel_file, content in seed_files.items():
        fp = root / rel_file
        if not fp.exists():
            fp.write_text(content, encoding="utf-8")
            created.append(rel_file)

    if save_to_config:
        apply_answers({"paths.output_dir": str(root)})

    return {
        "ok": True,
        "vault_dir": str(root),
        "created": created,
        "already_existed": len(created) == 0,
        "hint": f"Obsidian 第二大脑已就绪：{root}。用 Obsidian 打开此文件夹即可直接浏览双链图谱与每日记录。",
    }


def append_log(vault_root: Path, topic: str, summary: str) -> None:
    log_file = vault_root / "wiki" / "log.md"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    line = f"- {stamp} | **{topic}**：{summary}\n"
    if not log_file.exists():
        log_file.write_text("# 知识库变更流水\n\n" + line, encoding="utf-8")
    else:
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line)


def ensure_index_link(vault_root: Path, section_heading: str, link_line: str) -> None:
    idx = vault_root / "wiki" / "index.md"
    if not idx.exists():
        init_vault(vault_root, save_to_config=False)
    text = idx.read_text(encoding="utf-8")
    if link_line in text:
        return
    marker = f"## {section_heading}"
    if marker in text:
        text = text.replace(marker, f"{marker}\n{link_line}", 1)
    else:
        text += f"\n{marker}\n{link_line}\n"
    idx.write_text(text, encoding="utf-8")


def query_vault(query: str, vault_dir: str | None = None, limit: int = 20) -> dict[str, Any]:
    """Simple keyword search across wiki/*.md in the user's Obsidian vault."""
    root = get_vault_dir(vault_dir)
    wiki_dir = root / "wiki"
    if not wiki_dir.is_dir():
        return {"ok": False, "error": f"知识库尚未初始化：{root}。可先运行 `daily-pilot vault init`。"}

    q = query.strip().lower()
    hits: list[dict[str, Any]] = []
    for md in sorted(wiki_dir.rglob("*.md")):
        try:
            lines = md.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, start=1):
            if q in line.lower():
                hits.append({
                    "file": str(md.relative_to(root)),
                    "line": lineno,
                    "snippet": line.strip()[:240],
                })
                if len(hits) >= limit:
                    break
        if len(hits) >= limit:
            break
    return {"ok": True, "vault_dir": str(root), "query": query, "hits": hits}
