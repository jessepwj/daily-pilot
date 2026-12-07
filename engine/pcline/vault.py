"""电脑线·知识库当天的变化：wiki/log.md 当天条目、git 当天提交的新增/改动页面和账本新增的行、还没提交的改动。

可选功能，缺省关：要有 Obsidian 式的 git 知识库（wiki/log.md、wiki/*.md 的写法），配好 paths.vault 并打开 features.vault_digest 才读（collect 看 lib.VAULT_ON）。
目的：拿会话去对知识库。本人说了「定了、记住」而当天没有对应记录的、AI 说做了而知识库里看不出来的，由理解阶段回会话原文。
只读 git，不 add、不 commit、不 checkout。
"""
import datetime as dt
import os
import re
import subprocess

import lib

BULK_FILES = 40   # 一次提交碰到的文件数超过这个，当批量改动（格式整理、迁移），单独列，不当「写了内容」
LEDGER_RE = re.compile(r"(账本|台账|ledger|事件)", re.I)
BULLET_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2})。(.*)")
HEAD_RE = re.compile(r"^## \[(\d{4}-\d{2}-\d{2})\]\s*(.*)")


def git(*args, timeout=120):
    r = subprocess.run(["git", "-C", lib.VAULT, "-c", "core.quotepath=false", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.stdout


def log_entries(day):
    """wiki/log.md 里当天的条目（两种写法：`- 日期。…` 的一行条目，和 `## [日期] 类型 | 标题` 的一节）。"""
    path = os.path.join(lib.VAULT, "wiki", "log.md")
    if not os.path.exists(path):
        return []
    out, cur = [], None
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        m = BULLET_RE.match(line)
        h = HEAD_RE.match(line)
        if m or h or line.startswith("## "):
            if cur:
                out.append(cur)
                cur = None
        if m and m.group(1) == day:
            cur = {"form": "bullet", "text": m.group(2).strip()}
        elif h and h.group(1) == day:
            cur = {"form": "section", "text": h.group(2).strip()}
        elif cur and line.strip():
            cur["text"] += "\n" + line.strip()
    if cur:
        out.append(cur)
    for e in out:
        e["text"] = re.sub(r"<!--.*?-->", "", e["text"]).strip()
        if len(e["text"]) > 1500:
            e["text"] = e["text"][:1500] + "…"
    return out


def _frontmatter_title(rel):
    p = os.path.join(lib.VAULT, rel)
    try:
        with open(p, encoding="utf-8") as f:
            head = f.read(1500)
    except OSError:
        return None
    m = re.search(r'^title:\s*"?(.+?)"?\s*$', head, re.M)
    return m.group(1) if m else None


def commits(start, end):
    fmt = "@@%H|%ct|%an|%s"
    out = git("log", f"--since=@{int(start)}", f"--until=@{int(end)}", f"--pretty=format:{fmt}", "--numstat", "--no-renames")
    res, cur = [], None
    for line in out.splitlines():
        if line.startswith("@@"):
            h, ct, an, subj = line[2:].split("|", 3)
            cur = {"sha": h[:8], "ts": int(ct), "author": an, "subject": subj, "files": []}
            res.append(cur)
        elif line.strip() and cur is not None:
            parts = line.split("\t")
            if len(parts) == 3:
                a, d, f = parts
                cur["files"].append({"path": f, "add": int(a) if a.isdigit() else 0, "del": int(d) if d.isdigit() else 0})
    return res


def added_lines(path, start, end, cap_lines=40, cap_chars=300):
    out = git("log", f"--since=@{int(start)}", f"--until=@{int(end)}", "-p", "--no-renames", "--pretty=format:", "--", path)
    lines = [l[1:].strip() for l in out.splitlines() if l.startswith("+") and not l.startswith("+++") and l[1:].strip()]
    return [l[:cap_chars] for l in lines[:cap_lines]]


def collect_vault(day, start, end):
    cs = commits(start, end)
    bulk = [c for c in cs if len(c["files"]) > BULK_FILES]
    normal = [c for c in cs if len(c["files"]) <= BULK_FILES]
    pages = {}
    for c in normal:
        for f in c["files"]:
            if not f["path"].startswith("wiki/") or not f["path"].endswith(".md"):
                continue
            p = pages.setdefault(f["path"], {"path": f["path"], "add": 0, "del": 0, "commits": 0, "first_commit": c["ts"]})
            p["add"] += f["add"]
            p["del"] += f["del"]
            p["commits"] += 1
    # 本次新增的页面（该文件在窗口最早的那次提交之前不存在）
    new_paths = set()
    for rel in pages:
        first = git("log", f"--until=@{int(start)}", "--pretty=format:%H", "-1", "--", rel).strip()
        if not first:
            new_paths.add(rel)
    for rel, p in pages.items():
        p["new"] = rel in new_paths
        p["title"] = _frontmatter_title(rel)
        if LEDGER_RE.search(rel) and p["add"]:
            p["added_lines"] = added_lines(rel, start, end)
    plist = sorted(pages.values(), key=lambda p: (-(p["new"]), -(p["add"] + p["del"])))
    # 没提交的改动：wiki 下修改时间落在窗口里的
    st = git("status", "--porcelain", "--", "wiki")
    uncommitted = []
    for line in st.splitlines():
        rel = line[3:].strip().strip('"')
        full = os.path.join(lib.VAULT, rel)
        try:
            mt = os.stat(full).st_mtime
        except OSError:
            continue
        if start <= mt < end and rel.endswith(".md"):
            uncommitted.append({"path": rel, "status": line[:2].strip(), "mtime": mt, "title": _frontmatter_title(rel)})
    return {
        "day": day,
        "log_entries": log_entries(day),
        "commits": [{"sha": c["sha"], "ts": c["ts"], "subject": c["subject"], "files": len(c["files"])} for c in cs],
        "bulk_commits": [{"sha": c["sha"], "ts": c["ts"], "subject": c["subject"], "files": len(c["files"])} for c in bulk],
        "pages": plist,
        "uncommitted": uncommitted,
        "stats": {"commits": len(cs), "bulk": len(bulk), "pages_touched": len(plist), "new_pages": len(new_paths),
                  "uncommitted": len(uncommitted), "log_entries": 0},
    }
