"""Pack a day's raw sources into a clean, token-efficient bundle for the user's current AI session."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.config import load_config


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
        for line in pc_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                obj = json.loads(line)
                pc_samples.append(obj)
                pc_apps[obj.get("app", "unknown")] += 1
            except Exception:
                pass

    # 2. Phone transcripts & notifications
    transcripts: list[dict[str, Any]] = []
    trans_dir = data_dir / "phone" / "transcripts"
    if trans_dir.is_dir():
        for fp in sorted(trans_dir.glob("*.json")):
            if day.replace("-", "") in fp.name or day in fp.name:
                try:
                    t = json.loads(fp.read_text(encoding="utf-8"))
                    if t.get("text"):
                        transcripts.append({"file": fp.stem, "text": t["text"][:3000]})
                except Exception:
                    pass

    notifs: list[str] = []
    notif_dir = data_dir / "phone" / "notifs"
    if notif_dir.is_dir():
        for fp in sorted(notif_dir.glob(f"*{day}*")):
            for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines()[:80]:
                if line.strip():
                    notifs.append(line.strip()[:240])

    # 3. WeChat chats
    wx_chats: list[dict[str, Any]] = []
    wx_file = data_dir / "wechat" / f"{day}.json"
    if wx_file.is_file():
        try:
            wx_raw = json.loads(wx_file.read_text(encoding="utf-8"))
            for c in wx_raw.get("chats", [])[:30]:
                msgs = [f"[{m['time'][11:16]}] {m['text']}" for m in c.get("messages", [])[-40:]]
                wx_chats.append({
                    "chat": c.get("display_name", c.get("username", "")),
                    "is_group": c.get("is_group", False),
                    "count": len(c.get("messages", [])),
                    "messages": msgs,
                })
        except Exception:
            pass

    coverage = {
        "pc_samples": len(pc_samples),
        "phone_transcripts": len(transcripts),
        "phone_notifs": len(notifs),
        "wechat_chats": len(wx_chats),
    }

    bundle = {
        "date": day,
        "coverage": coverage,
        "pc_top_apps": pc_apps.most_common(12),
        "transcripts": transcripts,
        "phone_notifs": notifs[:50],
        "wechat_chats": wx_chats,
    }

    json_path = bundle_dir / f"{day}.json"
    json_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")

    # Render concise Markdown bundle so any AI (Codex / Claude / Antigravity) can read it directly
    md_lines = [
        f"# {day} 个人记录素材包",
        "",
        "## 数据覆盖度",
        f"- 电脑采样：{coverage['pc_samples']} 条",
        f"- 手机录音转写：{coverage['phone_transcripts']} 段",
        f"- 手机通知：{coverage['phone_notifs']} 条",
        f"- 微信会话：{coverage['wechat_chats']} 个",
        "",
    ]
    if pc_apps:
        md_lines.append("## 电脑主要活动")
        for app, cnt in pc_apps.most_common(10):
            md_lines.append(f"- {app}：{cnt} 次采样")
        md_lines.append("")
    if transcripts:
        md_lines.append("## 手机录音转写")
        for t in transcripts:
            md_lines.append(f"### {t['file']}\n{t['text']}\n")
    if wx_chats:
        md_lines.append("## 微信聊天摘录")
        for c in wx_chats:
            tag = "群聊" if c["is_group"] else "私聊"
            md_lines.append(f"### {c['chat']}（{tag}，{c['count']} 条）")
            md_lines.extend(f"- {m}" for m in c["messages"])
            md_lines.append("")

    md_path = bundle_dir / f"{day}.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    return {
        "ok": True,
        "date": day,
        "coverage": coverage,
        "bundle_json": str(json_path),
        "bundle_md": str(md_path),
    }
