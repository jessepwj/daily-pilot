#!/usr/bin/env python3
"""电脑线·查引文：摘要里「原话」引的话，在原料里真的有吗。

智能体写「候选决定/待办」时会引本人原话并标消息编号（m012）。这里机械地核对：引号里的字（按「…」切开的每一段）
是否都出现在对应消息的原文里。对不上的列出来（可能是改写、转写错、或编的），写进覆盖说明，骨架用到那一条时要回原文。
只核对带 m 编号的引文（引 AI 回复的、没标编号的不查）。
对不上的先自动回正（repair_day）：模型偶尔改错字、漏字、顺手"改正"口误，这里去原文里找最像的一段，把引号里的字换成原文逐字的那段；
找不到（相似度太低）的在引文后面标【引文未核上】，骨架用到时回原文。原话逐字照抄是骨架回原文找位置的前提。
用法：python3 verify.py 2026-10-14 [--work 目录]
"""
import argparse
import difflib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import understand as U  # noqa: E402

QUOTE_RE = re.compile(r"「([^」]{3,300})」[（(]([^）)]{0,80}?\bm\d{3}[^）)]{0,40})[）)]")
MID_RE = re.compile(r"m\d{3}")


def norm(s):
    return re.sub(r"[\s，。,.、！!？?：:；;「」\"'“”‘’（）()\[\]【】*`\-—]", "", s or "")


def _is_ref(m):
    """「见「拿不准」（会话 时间，m143）」这种是指向摘要小节的名字，不是本人原话，别当引文去核（10-20 S19 被它标过一次【引文未核上】）。"""
    return m.start() > 0 and m.string[m.start() - 1] == "见"


def check_text(md, msgs):
    """→ (查了几条, 对不上的列表)。msgs: {m编号: 原文}"""
    n, bad = 0, []
    for m in QUOTE_RE.finditer(md):
        quote, cite = m.group(1), m.group(2)
        ids = MID_RE.findall(cite)
        if "AI" in cite[:6] or not ids or _is_ref(m):
            continue
        pieces = [norm(p) for p in re.split(r"…|\.\.\.", quote) if len(norm(p)) >= 3]
        if not pieces:
            continue
        n += 1
        hay = [norm(msgs.get(i, "")) for i in ids]
        ok = any(all(p in h for p in pieces) for h in hay)
        if not ok:
            bad.append({"quote": quote[:120], "cite": cite, "ids": ids})
    return n, bad


PUNCT_STOP = "，。！？；;,.!?\n"


def best_span(piece, text):
    """在 text 里找和 piece 最像的一段原文 → (原文片段, 相似度)。找不到返回 (None, 0)。"""
    if not piece or not text:
        return None, 0
    sm = difflib.SequenceMatcher(None, piece, text, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size >= 2]
    if not blocks:
        return None, 0
    anchor = max(blocks, key=lambda b: b.size)
    group = [b for b in blocks if abs(b.b - anchor.b) <= len(piece) + 10]
    group.sort(key=lambda b: b.a)
    first, last = group[0], group[-1]
    matched = sum(b.size for b in group)
    ratio = matched / max(len(piece), 1)
    lead, trail = first.a, len(piece) - (last.a + last.size)
    lo = first.b - (lead + 2 if lead > 0 else 0)
    hi = last.b + last.size + (trail + 2 if trail > 0 else 0)
    lo, hi = max(lo, 0), min(hi, len(text))
    # 往外扩的部分不越过句读（别把别的句子带进来）
    while lo < first.b and any(c in PUNCT_STOP for c in text[lo:first.b]):
        lo += 1
    while hi > last.b + last.size and any(c in PUNCT_STOP for c in text[last.b + last.size:hi]):
        hi -= 1
    span = text[lo:hi].strip()
    if not span or len(span) > 1.8 * len(piece) + 6:
        return None, ratio
    return span, ratio


def repair_text(md, msgs):
    """把摘要里带 m 编号的引文回正成原文逐字。→ (新文本, {checked, ok, fixed, unresolved})。"""
    stats = {"checked": 0, "ok": 0, "fixed": 0, "unresolved": 0, "unresolved_list": []}

    def fix(m):
        quote, cite = m.group(1), m.group(2)
        ids = MID_RE.findall(cite)
        if "AI" in cite[:6] or not ids or _is_ref(m):
            return m.group(0)
        parts = re.split(r"(…|\.\.\.)", quote)
        norms = [norm(p) for p in parts]
        if not any(len(n) >= 3 for n, p in zip(norms, parts) if p not in ("…", "...")):
            return m.group(0)
        stats["checked"] += 1
        hay = [(i, msgs.get(i, "")) for i in ids]
        out, changed, bad = [], False, False
        for p, n in zip(parts, norms):
            if p in ("…", "...") or len(n) < 3:
                out.append(p)
                continue
            if any(n in norm(t) for _, t in hay):
                if not any(p.strip() in t for _, t in hay):   # 字对得上、标点或空格不同：也换成原文的写法
                    for _, t in hay:
                        sp, r = best_span(p, t)
                        if sp and r >= 0.9 and norm(sp) == n:
                            p, changed = sp, True
                            break
                out.append(p)
                continue
            best = (None, 0)
            for _, t in hay:
                sp, r = best_span(p, t)
                if sp and r > best[1]:
                    best = (sp, r)
            if best[0] and best[1] >= 0.6:
                out.append(best[0])
                changed = True
            else:
                out.append(p)
                bad = True
        newq = "".join(out)
        if bad:
            stats["unresolved"] += 1
            stats["unresolved_list"].append({"quote": quote[:80], "cite": cite})
            return f"「{newq}」（{cite.replace(',', '，')}）【引文未核上】"
        if changed:
            stats["fixed"] += 1
            return f"「{newq}」（{cite.replace(',', '，')}）"
        stats["ok"] += 1
        return f"「{quote}」（{cite.replace(',', '，')}）"
    new = QUOTE_RE.sub(fix, md)
    return new, stats


def repair_day(day, workdir, raw):
    """逐段回正引文，写回段文件；统计存 repair.json。"""
    msgs = {f"m{i:03d}": h["text"] for i, h in enumerate(raw["human"], 1)}
    total = {"checked": 0, "ok": 0, "fixed": 0, "unresolved": 0, "by_segment": {}}
    for f in sorted(os.listdir(workdir)):
        if f.startswith("S") and f.endswith(".md") and ".pack" not in f:
            p = os.path.join(workdir, f)
            md = open(p, encoding="utf-8").read()
            new, st = repair_text(md, msgs)
            if new != md:
                open(p, "w", encoding="utf-8").write(new)
            for k in ("checked", "ok", "fixed", "unresolved"):
                total[k] += st[k]
            total["by_segment"][f[:-3]] = st
    lib.write_json(os.path.join(workdir, "repair.json"), total)
    return {k: v for k, v in total.items() if k != "by_segment"}


def verify_day(day, workdir=None, rawdir=None):
    wd = workdir or os.path.join(U.WORK, day)
    raw = U.load_raw(rawdir or os.path.join(lib.PC_BASE, "原料", day))
    mids = json.load(open(os.path.join(wd, "messages.json"), encoding="utf-8"))
    # messages.json 只有元数据，原文从 human.jsonl 按顺序取（编号就是顺序号）
    msgs = {f"m{i:03d}": h["text"] for i, h in enumerate(raw["human"], 1)}
    report = {}
    total, total_bad = 0, 0
    for f in sorted(os.listdir(wd)):
        if f.startswith("S") and f.endswith(".md") and ".pack" not in f:
            n, bad = check_text(open(os.path.join(wd, f), encoding="utf-8").read(), msgs)
            report[f[:-3]] = {"checked": n, "bad": bad}
            total += n
            total_bad += len(bad)
    out = {"checked": total, "bad": total_bad, "by_segment": report}
    rp = os.path.join(wd, "repair.json")
    if os.path.exists(rp):
        r = json.load(open(rp, encoding="utf-8"))
        out["repaired"] = r.get("fixed", 0)
        out["checked_before_repair"] = r.get("checked", 0)
    lib.write_json(os.path.join(wd, "verify.json"), out)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day")
    ap.add_argument("--work")
    ap.add_argument("--raw")
    a = ap.parse_args()
    r = verify_day(a.day, a.work, a.raw)
    print(f"查了 {r['checked']} 条带编号的引文，对不上 {r['bad']} 条")
    for seg, d in r["by_segment"].items():
        for b in d["bad"]:
            print(f"  {seg} {b['cite']}：{b['quote']}")


if __name__ == "__main__":
    main()
