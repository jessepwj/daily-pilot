"""Obsidian Second Brain (claude-obsidian compatible 3-layer vault) initializer, writer, and optional plugin installer."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.config import apply_answers, load_config
from daily_pilot.skill_sync import discover_ai_skill_roots

CLAUDE_OBSIDIAN_REPO = "https://github.com/AgriciDaniel/claude-obsidian.git"

DEFAULT_VAULT_AGENTS = """# 个人第二大脑知识库（Obsidian + claude-obsidian 兼容结构）

本目录是你的 Obsidian 第二大脑知识库，目录结构 100% 兼容开源 `claude-obsidian` 三层体系（`.raw/` 原料 + `wiki/` 活页知识库 + `AGENTS.md`/`CLAUDE.md` 约定）。

## 目录分工
- `.raw/`：只读原料层（Obsidian 视图中自动隐藏）
- `wiki/hot.md`：近期动态与未完待办热缓存（每次日报自动刷新）
- `wiki/overview.md`：知识库总览
- `wiki/daily/YYYY-MM-DD.md`：每日记录与复盘（时间线、关键对话、待办、决定）
- `wiki/todos.md`：待办与承诺总表（持续跟进直到完成）
- `wiki/decisions.md`：重要决定与长期偏好记录
- `wiki/people/<姓名>.md`：人物活页（往来记录、约定、关键背景）
- `wiki/projects/<项目>.md`：项目/主题活页
- `wiki/concepts/`：概念与方法论活页
- `wiki/meta/`：规范、健康检查与元信息
- `wiki/index.md`：知识库总索引
- `wiki/log.md`：变更流水

## 给 AI 助手的读写约定
1. 写笔记使用 Obsidian 双链 `[[页面名]]`，优先更新已有活页，不重复建同类新页。
2. 回答「上次怎么定的」「欠谁什么」「某件事现状」时，先看 `wiki/hot.md` 并检索 `wiki/` 再答复。
3. 闲聊与重复解释不落库；实质进展、决定、待办与人物变化及时写入并追加一行到 `wiki/log.md`。
"""


def get_vault_dir(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    cfg = load_config()
    return Path(cfg["paths"]["output_dir"]).expanduser().resolve()


def init_vault(vault_dir: str | Path | None = None, save_to_config: bool = True) -> dict[str, Any]:
    """Initialize or safely attach to an Obsidian / claude-obsidian vault (never overwrites existing notes)."""
    root = get_vault_dir(str(vault_dir) if vault_dir else None)
    root.mkdir(parents=True, exist_ok=True)

    created: list[str] = []
    for rel_dir in (
        ".obsidian",
        ".raw",
        "wiki/daily",
        "wiki/people",
        "wiki/projects",
        "wiki/concepts",
        "wiki/meta",
        "timeline",
    ):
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
        "CLAUDE.md": "@AGENTS.md\n",
        "wiki/index.md": "# 知识库总索引\n\n## 核心入口\n- [[hot|近期热缓存]]\n- [[overview|知识库总览]]\n- [[todos|待办与承诺]]\n- [[decisions|重要决定]]\n\n## 每日记录\n\n## 人物\n\n## 项目与主题\n",
        "wiki/hot.md": "# 近期热缓存（Hot Cache）\n\n> 由 Daily Pilot 每日整理自动更新，方便 AI 一秒了解近期主线与未完待办。\n\n## 最近一次整理\n- 尚未生成首篇日报\n",
        "wiki/overview.md": "# 知识库总览\n\n本库采用 `claude-obsidian` 兼容三层结构，由 Daily Pilot 持续沉淀每日记录、待办、决定与人物脉络。\n",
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
        "claude_obsidian_compatible": True,
        "created": created,
        "already_existed": len(created) == 0,
        "hint": (
            f"Obsidian 第二大脑（claude-obsidian 标准三层结构）已就绪：{root}。"
            "用 Obsidian 打开即可浏览；需要完整 /wiki、/canvas、/autoresearch 时可随时运行 `daily-pilot vault install-claude-obsidian` 无缝叠加。"
        ),
    }


def update_hot_cache(vault_root: Path, day: str, summary: str, todos: list[str]) -> None:
    """Refresh wiki/hot.md with latest daily summary and open todos."""
    hot = vault_root / "wiki" / "hot.md"
    hot.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 近期热缓存（Hot Cache）",
        "",
        f"> 最后刷新：{datetime.now().strftime('%Y-%m-%d %H:%M')}（来自 [[daily/{day}]]）",
        "",
        f"## 最近进展（{day}）",
        summary or "已完成最近一轮个人记录整理。",
        "",
        "## 最新待办",
    ]
    if todos:
        lines.extend(f"- [ ] {t}" for t in todos[:15])
    else:
        lines.append("- 暂无新增待办（详见 [[todos]]）")
    lines.append("")
    hot.write_text("\n".join(lines), encoding="utf-8")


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


def install_claude_obsidian(target_skill_dir: str | None = None) -> dict[str, Any]:
    """Optional one-click addon: install MIT-licensed AgriciDaniel/claude-obsidian skills into user's AI skill dir."""
    git = shutil.which("git")
    if not git:
        return {"ok": False, "error": "未找到 git，无法拉取 AgriciDaniel/claude-obsidian。"}

    if target_skill_dir:
        targets = [str(Path(target_skill_dir).expanduser().resolve())]
    else:
        targets = [d["path"] for d in discover_ai_skill_roots() if d["detected"]]
        if not targets:
            targets = [str(Path.home() / ".codex" / "skills")]

    installed_names: list[str] = []
    with tempfile.TemporaryDirectory(prefix="dp-claude-obs-") as td:
        clone_dir = Path(td) / "claude-obsidian"
        proc = subprocess.run(
            [git, "clone", "--depth", "1", CLAUDE_OBSIDIAN_REPO, str(clone_dir)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": f"拉取 claude-obsidian 失败：{(proc.stderr or proc.stdout).strip()}"}

        src_skills = clone_dir / "skills"
        if not src_skills.is_dir():
            return {"ok": False, "error": "上游 claude-obsidian 目录结构异常（缺少 skills/）"}

        for root_str in targets:
            root = Path(root_str)
            root.mkdir(parents=True, exist_ok=True)
            for item in sorted(src_skills.iterdir()):
                if not item.is_dir() or not (item / "SKILL.md").is_file():
                    continue
                dst = root / item.name
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(item, dst)
                if item.name not in installed_names:
                    installed_names.append(item.name)

    return {
        "ok": True,
        "source": CLAUDE_OBSIDIAN_REPO,
        "targets": targets,
        "skills_installed": installed_names,
        "hint": "已无缝叠加完整 claude-obsidian 技能包（/wiki、save、wiki-query、wiki-ingest、wiki-lint、canvas 等），可直接操作你现有的 Daily Pilot 知识库。",
    }
