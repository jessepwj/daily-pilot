"""按同一件事组织多来源证据。只产出受核验的引用和建议，账本仍由发布流程写。"""

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from skel import judge_probe, ledger as L, material as M, reconcile as RC

NAME = "05a_事项归并.json"
TERMINAL = {"done", "dropped"}
DIRECT_SOURCES = {"feedback", "wechat", "computer"}
LEDGER_ID = re.compile(r"(?<![A-Za-z0-9])L(?:W)?\d{8}-\d+(?:-\d+)?(?![A-Za-z0-9])")
SEND_DONE = r"已(?:经)?(?:发出|发送|发给|交付|交给|提交|上传|转发|寄出)|(?:发给|发送给|提交给|交给)[^，。！？；\n]{1,34}了(?=$|[，。！？；、\s])|(?:发出|发送|交付|提交|上传|转发|寄出)(?:了|完毕)"
DONE = re.compile(SEND_DONE + r"|已(?:经)?(?:处理|办完|完成|签收|交了|回了|确认|收到)|(?:收到|办完|弄好)(?:了|完毕)")
SEND_COMPLETE = re.compile(SEND_DONE)
PREPARED = re.compile(r"准备好了|已准备|已生成|已拟|草稿|待发|还没|尚未|没有|别发|等.{0,12}再|打算|随后|之后|将会|记得|麻烦|请你|请帮|帮我|如果|的话|是否|了吗|了么|没有发|未发")
DOUBT = re.compile(r"没(?:把|发|交|给|传|送|办|弄|回|完成|确认|收到)|并未|未能|不曾|不是|发不出|交不了|发送失败|退信|"
                   r"不(?:再|会|用|必|把|给|发|交|传|送|做|办|回|提交|上传|完成|确认|收)|"
                   r"转述|表示|告知|声称|据.{0,12}说|说[他她]|[^我\s，。；：:]{1,12}说|(?:对方写|转发|引用)[:：]|[\"“「『]|"
                   r"可能|不确定|不清楚|好像|大概|听说|应该(?:已经|发|交|做)|[？?]")
NEW_ROUND = re.compile(r"新(?:一|的|增|版|稿)|另(?:一|一份|加|做|发|有)|再(?:做|交|发|出|给|寄|提交|确认)|重(?:做|发|寄|交|交付|提交)|第[二三四五六七八九十两2-9][轮次期版批份]|(?:第二|第三)个")
CANCEL = re.compile(r"不用|不要再|不必|别再|没必要|无需|取消|终止")
VERSION = re.compile(r"第[一二三四五六七八九十两\d]+[轮次期版批]子?|[初二三终定修]稿|[vV]\d+(?:\.\d+)*")
ACTION_WORDS = re.compile(r"麻烦|请帮|给|已经|上次|这次|今天|刚刚|发送|发出|发给|转发|收到|交付|提交|处理|办完|完成|上传|确认|提供|准备|等候")
RECIPIENT = re.compile(r"给[\u4e00-\u9fff]{2,8}?(?=发|提交|交付|上传|提供|寄)")
GENERIC_OBJECTS = re.compile(r"报告|表格|附件|文件|清单|材料")
ACTION_FAMILIES = {
    "send": re.compile(r"发送|发给|发出|提交|交付|寄给|上传|转发"),
    "draft": re.compile(r"起草|草拟|生成|拟定|写初稿"),
    "waiting": re.compile(r"等.{0,12}(?:回复|确认|答复|反馈|收到)"),
    "receipt": re.compile(r"确认.{0,10}(?:收到|收件|收货)|确认收件"),
}


def clean(value, size=220):
    return M.mask(judge_probe.scrub(value))[:size]


def fingerprints(text):
    english, chinese = RC.tokens(text)
    return english | chinese


def stable_key(*parts):
    serial = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serial.encode()).hexdigest()[:16]


def ledger_rows(ledger, day):
    result = {}
    for item in ledger.get("items") or []:
        key = item.get("id")
        if not key or not item.get("text") or str(item.get("since") or day)[:10] > day:
            continue
        origin = item.get("origin") or {}
        history = item.get("history") or []
        result[key] = {
            "text": clean(item["text"]), "who": clean(item.get("who"), 70),
            "thread": clean(item.get("thread"), 70),
            "status": item.get("status"), "summary": clean(history[-1].get("note")) if history else "",
            "quote": clean(origin.get("quote")), "closed": str(item.get("closed") or "")[:10],
            "since": str(item.get("since") or "")[:10],
            "remind_on": str(item.get("remind_on") or "")[:10],
            "owner": item.get("owner") or "本人",
            "kind": clean(item.get("kind"), 30), "owner_decides": bool(item.get("owner_decides")),
            "text_key": L.matter_text_key(item),
        }
    return result


def history_rows(day, root):
    """沿用前七天综合主线；之前的叙述作背景，完成动作必须由本轮证据支持。"""
    today = dt.date.fromisoformat(day)
    found = {}
    for offset in range(1, 8):
        date = (today - dt.timedelta(days=offset)).isoformat()
        try:
            old = json.loads((Path(root) / date / "05b_综合.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(old, dict):
            continue
        for row in old.get("threads") or []:
            if not isinstance(row, dict) or row.get("level") == "routine" or row.get("id") in ("T0", "", None) or not row.get("title"):
                continue
            key = f"{date}/{row['id']}"
            found[key] = {k: clean(row.get(k), 140) for k in ("title", "who", "result", "summary")}
    return found


def row_text(row):
    return " ".join(str(row.get(k) or "") for k in ("title", "text", "who", "thread", "quote", "summary", "result"))


def evidence_for(target, ranked_pool, counterpart=None, count=5):
    probe = row_text(target) + " " + row_text(counterpart or {})
    words = fingerprints(probe)
    quote = clean(target.get("quote"))
    references = set(LEDGER_ID.findall(str(target.get("src") or "")))
    if target.get("ledger_id"):
        references.add(target["ledger_id"])
    anchors = [row for _, row, _ in ranked_pool if row.get("ledger_id") in references
               or (len(quote) >= 6 and quote in row["text"])]
    scored = []
    for ref, row, terms in ranked_pool:
        score = len(words & terms)
        if row.get("ledger_id") in references:
            score += 200
        if len(quote) >= 6 and quote in row["text"]:
            score += 100
        if not score and any(a["source"] == row["source"] and a["where"] == row["where"]
                             and abs(a["ts"] - row["ts"]) <= 90 for a in anchors):
            score = 2                # 同一会话的前后文可含简短代称，只作为候选。
        where = row.get("where") or ""
        who = (target.get("who") or (counterpart or {}).get("who") or "").strip()
        if score and len(who) >= 2 and who not in ("本人", "对方") and who in where:
            score += 4
        if score >= 2:
            scored.append((score, row["ts"], row["source"], ref))
    # 每条来源各先取最相关的一条，避免长录音把另一来源的完成证据挤掉。
    scored.sort(reverse=True)
    first = {}
    for row in scored:
        first.setdefault(row[2], row)
    keep = list(first.values())
    found = {r[-1] for r in keep}
    return [r[-1] for r in (keep + [r for r in scored if r[-1] not in found])[:count]]


def prepare(comp, ledger, feed, history, day):
    old = ledger_rows(ledger, day)
    history_index = {key: fingerprints(row_text(row)) for key, row in history.items()}
    ledger_index = {key: fingerprints(row_text(row)) for key, row in old.items()}
    evidence = {e["ref"]: dict(e, text=clean(e["text"], 220), where=clean(e.get("where"), 80))
                for e in feed["rows"]}
    ranked = [(ref, e, fingerprints(e["text"] + " " + e["where"])) for ref, e in evidence.items() if e["text"]]
    candidates, events = {}, {}
    for i, todo in enumerate(comp.get("todos") or []):
        if not isinstance(todo, dict) or not todo.get("text"):
            continue
        row = {k: clean(todo.get(k)) for k in ("text", "who", "src", "quote", "when", "kind")}
        explicit = set(LEDGER_ID.findall(f"{todo.get('src') or ''} {todo.get('ledger_id') or ''}"))
        if len(explicit) == 1:
            row["ledger_id"] = next(iter(explicit))
        terms = fingerprints(row_text(row))
        hits = [(len(terms & pts) + (200 if lid in explicit else 0), lid) for lid, pts in ledger_index.items()]
        row["ledger"] = [lid for score, lid in sorted(hits, reverse=True)[:6] if score >= 2]
        top = old[row["ledger"][0]] if row["ledger"] else None
        row["evidence"] = evidence_for(row, ranked, top)
        if row["ledger"] and row["evidence"]:
            candidates[f"C{i}"] = row

    for lid, row in old.items():
        if row["status"] not in L.OPEN:
            continue
        refs = evidence_for(dict(row, ledger_id=lid), ranked)
        # 已挂事项也独立取证，今天未抽出新待办时仍能识别完成。
        if any(done_source(evidence[ref]) and (DONE.search(evidence[ref]["text"]) or evidence[ref].get("tag") == "done") for ref in refs):
            candidates[lid] = dict(row, ledger=[lid], evidence=refs)
        if sum(k.startswith("L") for k in candidates) >= 10:
            break

    core_rows = [(i, event) for i, event in enumerate(comp.get("core") or []) if isinstance(event, dict)]
    core_rows.sort(key=lambda pair: pair[1].get("imp") if isinstance(pair[1].get("imp"), int) else 0, reverse=True)
    for i, event in core_rows[:12]:
        if not isinstance(event, dict) or not event.get("title"):
            continue
        row = {k: clean(event.get(k), 220) for k in ("title", "summary", "time")}
        row["ids"] = [e for e in event.get("ids") or [] if isinstance(e, str)][:12]
        terms = fingerprints(row_text(row))
        hs = [(len(terms & pts), key) for key, pts in history_index.items()]
        row["history"] = [key for score, key in sorted(hs, reverse=True)[:4] if score >= 2]
        row["evidence"] = evidence_for(row, ranked, count=4)
        if row["evidence"]:
            events[f"G{i}"] = row

    ids = {ref for row in (*candidates.values(), *events.values()) for ref in row["evidence"]}
    ledger_ids = {lid for row in candidates.values() for lid in row["ledger"]}
    past = {k for row in events.values() for k in row["history"]}
    return {"candidates": candidates, "events": events, "ledger": {k: v for k, v in old.items() if k in ledger_ids},
            "history": {k: v for k, v in history.items() if k in past},
            "evidence": {k: v for k, v in evidence.items() if k in ids}, "coverage": feed["coverage"]}


def done_source(row):
    # 通话/位置/图片只有场景；ASR 的说话人和文本需要另一条直接证据；电脑只认本人输入，AI 回复只用于找线索。
    if row["actor"] != "owner":
        return False
    if row["source"] == "wechat":
        return row.get("kind") in (None, "text")     # 带原文引用及语音转写不能用来单独关账
    if row["source"] == "computer":
        return row.get("kind") in ("prompt", "answer")
    # 自由文本反馈可以是转述。只有本人已应用到具体编号的网页状态标签可作为直接完结凭据。
    return (row["source"] == "feedback" and row.get("kind") == "tag"
            and row.get("applied") is True and row.get("tag") == "已办")


def checked_evidence(item, evidence, claim):
    if not isinstance(claim, dict) or not isinstance(claim.get("ref"), str):
        return None
    ref = claim["ref"]
    quote = clean(claim.get("quote"), 100)
    if ref not in item["evidence"] or len(L.norm(quote)) < 6 or quote not in evidence[ref]["text"]:
        return None
    return evidence[ref], quote


def versions(text):
    return {v.lower() for v in VERSION.findall(text)}


def different_action(old, candidate):
    a, b = versions(old), versions(candidate)
    if a and b and a.isdisjoint(b):
        return True
    def actions(text):
        if text.startswith(("等", "等待")) and ACTION_FAMILIES["waiting"].search(text):
            return {"waiting"}
        return {kind for kind, pattern in ACTION_FAMILIES.items() if pattern.search(text)}

    families = [actions(text) for text in (old, candidate)]
    return all(len(kinds) == 1 for kinds in families) and families[0] != families[1]


def can_complete(lid, old, done):
    if not done:
        return False
    row, quote = done
    if (not done_source(row) or old["owner"] == "AI" or old.get("owner_decides")
            or old.get("kind") == "承诺" or RC.is_sensitive(row_text(old))):
        return False
    if old["since"] and dt.date.fromtimestamp(row["ts"]).isoformat() < old["since"]:
        return False
    if row.get("ledger_id") and row["ledger_id"] != lid:
        return False
    if row["source"] == "feedback":
        return row.get("ledger_id") == lid
    # 归并模型可能把一个联系人同日的两份交付错接。完成原话至少要有该交付的关键词，已写明的版本也要出现。
    who = old.get("who")
    subject = old["text"].replace(who, " ") if who and who not in ("本人", "对方") else old["text"]
    subject = RECIPIENT.sub(" ", subject)
    anchors = fingerprints(GENERIC_OBJECTS.sub(" ", ACTION_WORDS.sub(" ", subject)))
    if not anchors.intersection(fingerprints(ACTION_WORDS.sub(" ", quote))) or any(v not in quote.lower() for v in versions(subject)):
        return False
    if ACTION_FAMILIES["send"].search(old["text"]):
        if not SEND_COMPLETE.search(quote):
            return False
        if who and ("给" + who) in old["text"] and who not in quote:
            return False
    return bool(DONE.search(quote) and not PREPARED.search(row["text"]) and not DOUBT.search(row["text"]))


def proof(row):
    return f"{row['source']} {dt.datetime.fromtimestamp(row['ts']):%Y-%m-%d %H:%M:%S} [{row['ref']}]"


def resolve(packet, answer):
    """只认本轮给过的 L 编号、候选、原文和时间窗，模型输出的案情说明不写入账本。"""
    output = {"todos": {}, "events": [], "coverage": packet["coverage"], "sources": {}}
    if not isinstance(answer, dict):
        return output
    rows = answer.get("todos")
    if not isinstance(rows, dict):
        rows = {}
    for cid, raw in rows.items():
        it = packet["candidates"].get(cid)
        if it is None or not isinstance(raw, dict) or raw.get("confidence") != "高":
            continue
        lid, relation = raw.get("ledger_id"), raw.get("relation")
        if lid not in it["ledger"] or relation not in ("same", "new_cycle", "related"):
            continue
        old = packet["ledger"][lid]
        if relation == "same" and different_action(old["text"], it["text"]):
            continue
        basis = checked_evidence(it, packet["evidence"], raw.get("basis"))
        if not basis or basis[0]["source"] == "context" or (basis[0].get("ledger_id") and basis[0]["ledger_id"] != lid):
            continue
        settled = checked_evidence(it, packet["evidence"], raw.get("completion"))
        completed = (it.get("kind") != "承诺" and not RC.is_sensitive(row_text(it)) and can_complete(lid, old, settled)
                     and all(v in settled[1].lower() for v in versions(it["text"])))
        if cid.startswith("L") and (relation != "same" or not completed):
            continue
        result = {"relation": relation, "ledger_id": lid, "effect": "keep", "proof": proof(basis[0])}
        if relation == "new_cycle":
            row, quote = basis
            date = dt.date.fromtimestamp(row["ts"]).isoformat()
            if (old["status"] not in TERMINAL or not old["closed"] or date < old["closed"]
                    or row["source"] not in DIRECT_SOURCES or row["actor"] not in ("owner", "other")
                    or not NEW_ROUND.search(quote) or DONE.search(quote) or CANCEL.search(quote)):
                continue
            result["key"] = "ML" + stable_key(lid, row["ref"])
        elif relation == "same" and old["status"] in L.OPEN and completed:
            result.update(effect="done", proof=proof(settled[0]) + " task=" + old["text_key"])
        output["todos"][cid] = result
        for source in (basis, settled):
            if source:
                row = source[0]
                output["sources"][row["ref"]] = {k: row.get(k) for k in ("source", "ts", "where", "kind")}

    used = set()
    for group in (answer.get("events") if isinstance(answer.get("events"), list) else []):
        if not isinstance(group, dict) or group.get("confidence") != "高" or not isinstance(group.get("cores"), list):
            continue
        keys = list(dict.fromkeys(k for k in group["cores"] if isinstance(k, str) and k in packet["events"]))
        past = group.get("previous")
        if not keys or used.intersection(keys):
            continue
        # 每个事件都要有本轮自己的原话或现场记录；相邻时间和共同地点只够找线索。
        evidence_by_core = group.get("basis")
        if not isinstance(evidence_by_core, dict):
            continue
        sources = [checked_evidence(packet["events"][k], packet["evidence"], evidence_by_core.get(k)) for k in keys]
        if not all(sources) or not any(s[0]["source"] != "context" for s in sources):
            continue
        if not isinstance(past, str) or any(past not in packet["events"][k]["history"] for k in keys):
            past = ""
        if (len(keys) < 2 and not past) or len({s[0]["ref"] for s in sources}) != len(keys):
            continue
        used.update(keys)
        events = [packet["events"][k] for k in keys]
        output["events"].append({"cores": keys, "previous": past, "title": (packet["history"].get(past) or {}).get("title", ""),
                                 "ids": list(dict.fromkeys(e for item in events for e in item["ids"])),
                                 "proof": [proof(s[0]) for s in sources]})
        for row, _ in sources:
            output["sources"][row["ref"]] = {k: row.get(k) for k in ("source", "ts", "where", "kind")}
    return output


def guidance(doc, comp):
    if not doc or not (doc["todos"] or doc["events"]):
        return ""
    lines = ["## 已核验的跨来源关联",
             "按下列事件衔接写经过。归于同一事件的片段只写一件事，保留各自进展和出处。"
             "待办关系只对应其中一个动作，已关账的同一义务不再提醒；标明新一轮的另立条目。"]
    for cid, row in doc["todos"].items():
        candidate = clean(comp["todos"][int(cid[1:])].get("text")) if cid.startswith("C") else "已挂事项"
        lines.append(f"- {candidate}｜{row['relation']} {row['ledger_id']}｜{row['effect']}｜{row['proof']}")
    for group in doc["events"]:
        names = "、".join(clean(comp["core"][int(k[1:])].get("title"), 50) for k in group["cores"])
        previous = f"接 {group['previous'][:10]}「{group['title']}」" if group["previous"] else "当天是同一事项"
        lines.append(f"- {names}｜{previous}｜保留事件编号 {'、'.join(group['ids'])}")
    return "\n\n" + "\n".join(lines)


def apply_confirmed(edit, doc, ledger):
    """复用现有账本动作，并将证据编号完全吻合的当日主线合在一起。"""
    from skel import judge as J

    items = {item["id"]: item for item in ledger.get("items") or []}
    finished = set()
    for cid, link in doc["todos"].items():
        if not cid.startswith("L") or link["effect"] != "done" or link["ledger_id"] != cid:
            continue
        old = items.get(cid) or {}
        entries = [e for e in edit["ledger"] if e.get("ledger_id") == cid]
        todos = [t for t in edit["todos"] if t.get("ledger_id") == cid]
        if old.get("status") not in L.OPEN or not L.matter_completion_current(old, link["proof"]):
            continue
        if (old.get("owner") == "AI" or old.get("owner_decides")
                or any(J.no_auto_close(dict(row.get("judge") or {}, kind_of="ledger"))
                       or RC.is_sensitive(row.get("text", ""), row.get("judge")) for row in entries + todos)):
            from skel import matter_apply as MA
            MA.add_signal(edit, cid, link["proof"])          # 核实完成了、却被「不自动关」拦下：记成待确认关账（close_review 开着才有信号）
            continue
        if not entries:
            entries = [{"ledger_id": cid, "text": old["text"], "who": old.get("who") or "本人", "note": ""}]
            edit["ledger"].extend(entries)
        for entry in entries:
            entry.update(status="done", change="done", show=False, matter_link_id=cid, matter_done_proof=link["proof"])
        for todo in todos:
            todo.update(status="已办", show=False, fold_reason="跨来源核实了本项完成", matter_link_id=cid)
        finished.add(cid)
    if finished:
        edit["questions"] = [q for q in edit["questions"] if q.get("about") not in finished]
        if "agent" in edit:
            edit["agent"] = [a for a in edit["agent"] if a.get("id") not in finished and a.get("ledger_id") not in finished]

    merged = 0
    for group in doc["events"]:
        ids = set(group["ids"])
        if not ids:
            continue
        members = [t for t in edit["threads"] if t["id"] != "T0" and t["level"] != "routine"
                   and t["ids"] and set(t["ids"]) <= ids]
        if not members:
            continue
        # 至少两个已独立核对的核心片段才能合并。当综合已合好时只保留跨日指向。
        if (len(group["cores"]) > 1 and len(members) > 1
                and set().union(*(set(t["ids"]) for t in members)) == ids
                and len(ids) == sum(len(set(t["ids"])) for t in members)):
            first = members[0]
            others = members[1:]
            moved = {t["id"] for t in others}
            first["ids"] = list(dict.fromkeys(i for t in members for i in t["ids"]))
            first["summary"] = " ".join(dict.fromkeys(t["summary"] for t in members if t["summary"]))
            latest = max((t for t in members if t["result"]), key=lambda t: t["anchor"], default=None)
            if latest:
                first["result"] = latest["result"]
            steps = {(s["time"], s["text"]): s for t in members for s in t["steps"]}
            first["steps"] = [steps[key] for key in sorted(steps)]
            if any(t["level"] == "main" for t in members):
                first["level"] = "main"
            for key in ("decisions", "todos", "questions"):
                for row in edit[key]:
                    if row.get("thread") in moved:
                        row["thread"] = first["id"]
            edit["threads"] = [t for t in edit["threads"] if t["id"] not in moved]
            members = [first]
            merged += len(moved)
        if group["previous"] and len(members) == 1:
            t = members[0]
            line = f"接 {group['previous'][:10]}「{group['title']}」"
            if line not in t["summary"] and group["title"]:
                t["summary"] = (t["summary"].rstrip() + " " + line + "。").strip()
    return {"ledger_completed": len(finished), "threads_merged": merged}
