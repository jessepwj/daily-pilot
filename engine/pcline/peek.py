#!/usr/bin/env python3
"""电脑线·回原文看一眼（给理解阶段的智能体用，只读）。

按需深读用：本人的话对不上知识库、看不出结果、本人纠正或不满时，回会话原文看那一段前后文。
默认只显示文字（本人的话、AI 的话），工具调用只留一行摘要，工具输出只留开头。

用法：
  peek.py claude <会话ID> --at 10:23:41 [--day 2026-10-14] [--before 4] [--after 10] [--width 900]
  peek.py codex  <线程ID> --at 10:23:41 [--day 2026-10-14] ...
  peek.py claude <会话ID> --grep 关键词 [--day 2026-10-14]      # 在这个会话里找出现关键词的位置（列时间+一句）
  会话ID 可以只写前 8 位。时间 --at 取离它最近的那条本人的话附近。
"""
import argparse
import datetime as dt
import glob
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402


def clip(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + f"…[+{len(s) - n}字]"


def find_claude(sid):
    c = glob.glob(os.path.join(lib.CLAUDE_PROJECTS, "*", sid + "*.jsonl"))
    return c[0] if c else None


def claude_msgs(path):
    """→ 按时间的 (epoch, role, 文字) 列表；role: H 本人 / M 机器触发 / A AI / T 工具摘要 / R 工具输出。"""
    out = []
    with open(path, "rb") as f:
        for line in f:
            ep = lib.line_epoch(line)
            if ep is None:
                continue
            if b'"type":"assistant"' in line:
                try:
                    blocks = json.loads(line)["message"]["content"]
                except Exception:
                    continue
                for b in blocks:
                    if b.get("type") == "text" and b.get("text", "").strip():
                        out.append((ep, "A", b["text"]))
                    elif b.get("type") == "tool_use":
                        inp = b.get("input") or {}
                        brief = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("description") or json.dumps(inp, ensure_ascii=False)
                        out.append((ep, "T", f"{b.get('name')}: {brief}"))
            elif b'"type":"user"' in line:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("isSidechain"):
                    continue
                c = (d.get("message") or {}).get("content")
                o = d.get("origin")
                ok = o.get("kind") if isinstance(o, dict) else None
                if isinstance(c, list):
                    for b in c:
                        if b.get("type") == "tool_result":
                            ct = b.get("content")
                            s = ct if isinstance(ct, str) else "\n".join(x.get("text", "") for x in ct if isinstance(x, dict))
                            out.append((ep, "R", s))
                        elif b.get("type") == "text":
                            out.append((ep, "H" if ok == "human" else "M", b.get("text", "")))
                elif isinstance(c, str):
                    out.append((ep, "H" if ok == "human" else "M", c))
            elif b"queued_command" in line:
                try:
                    a = json.loads(line).get("attachment") or {}
                except Exception:
                    continue
                if a.get("type") == "queued_command":
                    p = a.get("prompt")
                    p = p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)
                    out.append((ep, "H" if (a.get("origin") or {}).get("kind") == "human" else "M", p))
    return out


def codex_msgs(tid):
    import chat
    try:
        con = chat._ro("thread_history")
    except FileNotFoundError:
        return []
    rows = con.execute("select created_at_ms,item_type,item_json from thread_items where thread_id like ? order by created_at_ms", (tid + "%",)).fetchall()
    out = []
    for ms, typ, js in rows:
        d = json.loads(js)
        ep = ms / 1000
        if typ == "userMessage":
            txt = "\n".join(x.get("text", "") for x in d.get("content", []) if isinstance(x, dict))
            role = "M" if txt.lstrip().startswith(("<heartbeat>", "【来自", "<subagent", "# AGENTS", "<environment")) else "H"
            out.append((ep, role, txt))
        elif typ == "agentMessage":
            out.append((ep, "A", d.get("text", "")))
        elif typ == "commandExecution":
            cmd = d.get("command")
            out.append((ep, "T", "shell: " + (" ".join(cmd) if isinstance(cmd, list) else str(cmd))))
        elif typ == "fileChange":
            ch = d.get("changes") or {}
            names = list(ch.keys()) if isinstance(ch, dict) else [str(x.get("path", x)) if isinstance(x, dict) else str(x) for x in ch]
            out.append((ep, "T", "改文件: " + ", ".join(names[:4])))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tool", choices=["claude", "codex"])
    ap.add_argument("session")
    ap.add_argument("--at")
    ap.add_argument("--day")
    ap.add_argument("--before", type=int, default=4)
    ap.add_argument("--after", type=int, default=10)
    ap.add_argument("--width", type=int, default=900)
    ap.add_argument("--grep")
    a = ap.parse_args()
    if a.tool == "claude":
        p = find_claude(a.session)
        if not p:
            sys.exit("找不到这个 Claude 会话的记录文件")
        msgs = claude_msgs(p)
    else:
        msgs = codex_msgs(a.session)
        if not msgs:
            sys.exit("找不到这个 Codex 线程在数据库里的记录（没有 Codex 数据库，或没有这个线程；没有数据库时请直接读 ~/.codex/sessions 下的 rollout 文件）")
    day = a.day or dt.date.today().isoformat()
    if a.grep:
        for ep, role, txt in msgs:
            if a.grep in txt and role in ("H", "A", "M"):
                if not a.day or lib.window(a.day)[0] <= ep < lib.window(a.day)[1]:
                    print(f"{dt.datetime.fromtimestamp(ep):%m-%d %H:%M:%S} {role} {clip(txt.replace(chr(10), ' '), 160)}")
        return
    if not a.at:
        sys.exit("要么给 --at 时间，要么给 --grep 关键词")
    at = float(a.at) if a.at.replace(".", "").isdigit() and len(a.at) > 8 else dt.datetime.strptime(f"{day} {a.at}", "%Y-%m-%d %H:%M:%S" if a.at.count(":") == 2 else "%Y-%m-%d %H:%M").timestamp()
    # 以离 at 最近的一条「本人的话」为中心；没有就以最近的任意条为中心
    pivots = [i for i, m in enumerate(msgs) if m[1] == "H"] or list(range(len(msgs)))
    c = min(pivots, key=lambda i: abs(msgs[i][0] - at))
    # 向前 before 条文字（忽略工具输出），向后 after 条
    def visible(i):
        return msgs[i][1] in ("H", "M", "A", "T")
    lo = c
    n = 0
    while lo > 0 and n < a.before:
        lo -= 1
        if visible(lo):
            n += 1
    hi = c
    n = 0
    while hi < len(msgs) - 1 and n < a.after:
        hi += 1
        if visible(hi):
            n += 1
    print(f"# {a.tool} {a.session} 共 {len(msgs)} 条，中心 {dt.datetime.fromtimestamp(msgs[c][0]):%m-%d %H:%M:%S}（显示第 {lo}–{hi} 条）")
    for i in range(lo, hi + 1):
        ep, role, txt = msgs[i]
        if role == "R":
            continue
        tag = {"H": "本人", "M": "机器", "A": "AI", "T": "  工具"}[role]
        mark = " ◀" if i == c else ""
        w = a.width if role in ("H", "A") else 200
        print(f"[{dt.datetime.fromtimestamp(ep):%H:%M:%S}] {tag}{mark}: {clip(txt.replace(chr(13), ''), w)}")


if __name__ == "__main__":
    main()
