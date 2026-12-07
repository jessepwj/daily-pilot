"""edit：综合判断一步（prompts/edit.md）的脚本部分——规整模型输出、核对、修补、渲染成给人看的 Markdown。调模型在 understand.py 的 step_edit。

输入：05_成稿.json（成稿候选，compose 出的）+ 账本里挂着的事 + 规矩 + 本人补充。输出 05b_综合.json：
  headline、threads（主线）、decisions / todos（带 show 和 fold_reason，thread 指向主线）、questions（≤3，挂在主线上；每个 {q, thread, about, why, guess}，guess 是 AI 的最佳猜测和依据，2026-10-20 加，旧文件没有这个键）、ledger、people、misc，
  外加 _meta（成稿哈希、运行号、核对出的问题、修补记录、候选→条目的对应）。

核对（check_edit，understand.py 的 check 步也会再核一遍 05b）：
  严重（让 edit 带着问题清单重做一次，最多一次；还不行，脚本修补并记录）：
    question_on_done     问题挂在已办（decision.status=已办 / 折叠原因写已办已回复 / 账本里是 done）的条目上
    question_on_routine  问题挂在每天固定的事（level=routine 的主线、折叠原因写每天固定）上
    lost_decision / lost_todo  成稿候选里的决定、待办在 05b 里找不到着落（放出或折叠都算着落）
  警告（脚本能修的直接修并记 fixed）：
    too_many_questions 问题超过 3 个、question_guess 问题没写猜测和依据（guess 空，只警告不丢）、question_thread 问题的 thread 不存在、quote_changed quote 和候选不一字不差（照候选恢复）、
    ids_missing ids 不存在（去掉）、item_thread 条目的 thread 不存在（改挂 T0）、fold_reason 折叠了没写原因、shown_many 放出太多、
    question_on_settled 问题挂在写成「定了」的决定上（自相矛盾）、ledger_unhandled 挂着的事没处理、question_about 找不到问的是哪条（问题留在它自己的 thread 上，不丢进零散）、result_missing 主线没写 result
  研判（2026-10-19 加，skel/judge.py，开关 judge）：条目（todos 和 ledger）可以带一个 judge 对象（stage、结论、建议、判断、账本去留…），norm_edit 原样带过去、不规整；
    没有 judge 时一切和以前一样。edit 之后由 judge.attach 按候选序号和 ledger_id 挂上。
  AI 代办（2026-10-20 加，开关 agent_todo）：judge.attach 还会在顶层挂 agent（研判交给 AI 办的事项，skel/agent_todo.py），norm_edit 开关开着时原样带过去；没有、或开关关着就没有这个键。
  脚本直接修的（fixed，不再只报警告；2026-10-15 第二轮）：
    question_on_shown_todo 问题问的是一条放出的待办 → 那条改成 status=待确认、show=false（由问题带出，不进「要你做的」）
    todo_unconfirmed 待办 status=待确认 却 show=true → 改成 show=false
    main_many main 主线超过 5 件 → 多的降成 minor（留下放出的事多、挂的事件多的）
    question_thread 问题的 thread 不存在或挂在 T0 又对不上条目 → 按问题和各主线的文字相似度挂到最像的那件事，实在认不出才挂 T0
"""
import difflib
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import features  # noqa: E402

SEVERE = ("question_on_done", "question_on_routine", "lost_decision", "lost_todo")
LEVELS = ("main", "minor", "routine")
DONE_RE = re.compile(r"已办|已回复|已经回复|已回了|办完|已完成|已处理|已沟通|沟通完|已经(?:办|做|沟通|处理|转告|转|发|回)|已转告|已退|已发|已答复|已回")
ROUTINE_RE = re.compile(r"每天固定|固定的事|作息|常识|每天都有|日常")
MATCH_MIN = 0.4
MAX_QUESTIONS = 3
MAX_SHOWN = 5
MAX_MAIN = 5
HHMM = re.compile(r"^\s*(\d{1,2}):(\d{2})")


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def sim(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    if a in b or b in a:
        r = max(r, 0.85)
    return r


def _s(x):
    return str(x if x is not None else "").strip()


NONE_RE = re.compile(r"^(无依据|没有依据|无|没有|不明|未知|不详|待定|—+|-+|空)$")


def _w(x):
    """人、地点这种字段：模型有时写「无依据」「不明」当占位，当成没写。"""
    x = _s(x)
    return "" if NONE_RE.match(x) else x


def _b(x):
    if isinstance(x, str):
        return x.strip().lower() in ("true", "1", "yes", "是", "放出")
    return bool(x)


def _ids(x):
    return [_s(i) for i in (x if isinstance(x, list) else []) if _s(i)]


# ---------------------------------------------------------------- 规整模型输出
SIGNAL_ACTIONS = ("propose", "close", "refute")


def norm_edit(raw, *, keep_matter=False, keep_close=False):
    """模型的 JSON → 字段齐全、类型对的 dict（不改意思）。keep_close：带上脚本存的待确认关账信号（close_signals，judge.attach、matter_apply 写的）；
    和 keep_matter 一样只从脚本保存的综合稿读回，综合模型自己输出的不认。"""
    raw = raw if isinstance(raw, dict) else {}
    # 归并字段只从脚本保存的综合稿读回，不能由综合模型直接下账本指令。
    def matter_fields(row):
        return {k: row[k] for k in ("matter_key", "matter_link_id", "matter_done_proof", "matter_blocked", "matter_exclude_id") if k in row} if keep_matter else {}

    out = {"headline": _s(raw.get("headline"))}
    threads, seen = [], set()
    for k, t in enumerate(raw.get("threads") if isinstance(raw.get("threads"), list) else [], 1):
        if not isinstance(t, dict) or not _s(t.get("title")):
            continue
        tid = _s(t.get("id")) or f"T{k}"
        if tid in seen:
            tid = f"T{k}"
        seen.add(tid)
        steps = [{"time": _s(x.get("time")), "text": _s(x.get("text"))} for x in (t.get("steps") if isinstance(t.get("steps"), list) else [])
                 if isinstance(x, dict) and _s(x.get("text"))]
        level = _s(t.get("level")).lower()
        am = HHMM.match(_s(t.get("anchor")))
        threads.append({"id": tid, "title": _s(t.get("title")), "time": _s(t.get("time")), "anchor": f"{int(am.group(1)):02d}:{am.group(2)}" if am else "",
                        "place": _w(t.get("place")), "who": _w(t.get("who")), "result": _s(t.get("result")),
                        "summary": _s(t.get("summary")), "steps": steps, "level": level if level in LEVELS else "minor", "ids": _ids(t.get("ids"))})
    out["threads"] = threads

    def items(key, keys):
        res = []
        for x in raw.get(key) if isinstance(raw.get(key), list) else []:
            if not isinstance(x, dict) or not _s(x.get("text")):
                continue
            d = {k: _s(x.get(k)) for k in keys}
            d["thread"] = _s(x.get("thread")) or "T0"
            d["ids"] = _ids(x.get("ids"))
            d["show"] = _b(x.get("show"))
            d["fold_reason"] = _s(x.get("fold_reason"))
            if isinstance(x.get("judge"), dict) and x["judge"]:        # 研判结果（judge.attach 挂的），原样带过去
                d["judge"] = x["judge"]
            if isinstance(x.get("gate"), dict) and x["gate"]:          # 建账本条目的把关结果（skel/ledger_gate.py 挂的），原样带过去：publish 的 plan_update 照着建
                d["gate"] = x["gate"]
            if key == "todos":
                d.update(matter_fields(x))
            res.append(d)
        return res

    out["decisions"] = items("decisions", ("text", "time", "with", "src", "quote", "status"))
    for d in out["decisions"]:
        d["status"] = d["status"] or "定了"
    out["todos"] = items("todos", ("text", "who", "when", "kind", "src", "quote", "ledger_id", "status"))
    for t in out["todos"]:
        t["status"] = "待确认" if "待确认" in t["status"] or "未确认" in t["status"] else ("已办" if "已办" in t["status"] else "未办")
    qs = []
    for q in raw.get("questions") if isinstance(raw.get("questions"), list) else []:
        if isinstance(q, str) and q.strip():
            q = {"q": q}
        if isinstance(q, dict) and _s(q.get("q")):
            qs.append({"q": _s(q.get("q")), "thread": _s(q.get("thread")), "about": _s(q.get("about")), "why": _s(q.get("why")), "guess": _s(q.get("guess"))})
    out["questions"] = qs
    led = []
    for x in raw.get("ledger") if isinstance(raw.get("ledger"), list) else []:
        if isinstance(x, dict) and _s(x.get("text")):
            st = _s(x.get("status")).lower()
            ch = _s(x.get("change")).lower()
            ent = {"ledger_id": _s(x.get("ledger_id")), "text": _s(x.get("text")), "who": _s(x.get("who")) or "本人",
                   "status": st if st in ("open", "waiting", "done", "dropped") else "", "change": ch if ch in ("new", "progress", "done", "unchanged") else "new",
                   "note": _s(x.get("note")), "show": _b(x.get("show"))}
            for k in ("kind", "src", "quote"):          # 新建「交给 AI」「AI 等本人」类条目时 edit 写的出处（prompts/edit.md 四、挂着的事）：没写就没有这个键，旧文件一字不变
                if _s(x.get(k)):
                    ent[k] = _s(x.get(k))
            if isinstance(x.get("gate"), dict) and x["gate"]:          # 建条把关的结果（同 todos）
                ent["gate"] = x["gate"]
            if isinstance(x.get("judge"), dict) and x["judge"]:        # 研判结果和账本去留（提醒日）：judge.attach 挂的
                ent["judge"] = x["judge"]
                if re.match(r"^\d{4}-\d{2}-\d{2}$", _s(x.get("remind_on"))):
                    ent["remind_on"] = _s(x.get("remind_on"))
            ent.update(matter_fields(x))
            led.append(ent)
    out["ledger"] = led
    out["people"] = [{k: _s(p.get(k)) for k in ("when", "who", "confidence", "basis")} for p in (raw.get("people") if isinstance(raw.get("people"), list) else [])
                     if isinstance(p, dict) and _s(p.get("who"))]
    out["misc"] = [_s(m) for m in (raw.get("misc") if isinstance(raw.get("misc"), list) else []) if _s(m)]
    ag = [x for x in (raw.get("agent") if isinstance(raw.get("agent"), list) else []) if isinstance(x, dict) and x.get("id") and isinstance(x.get("action"), dict)]
    sg = [dict({k: _s(x.get(k)) for k in ("ledger_id", "action", "source", "basis")}, **({"hidden": True} if x.get("hidden") else {}))
          for x in (raw.get("close_signals") if isinstance(raw.get("close_signals"), list) else [])
          if isinstance(x, dict) and _s(x.get("ledger_id")) and _s(x.get("action")) in SIGNAL_ACTIONS]
    if sg and keep_close:          # 待确认关账的信号（close_review 开着，judge.attach / matter_apply 挂的）：只从脚本存的 05b 读回；没有、或开关关着就没有这个键，05b 和以前一样
        out["close_signals"] = sg
    if ag and features.agent_todo_on():          # 研判交给 AI 办的事项（开关 agent_todo，judge.attach 挂的）：原样带过去；没有、或开关关着（05b 是开着时出的）就没有这个键，05b 和以前一样
        out["agent"] = ag
    return out


# ---------------------------------------------------------------- 候选 ↔ 条目
def _score(c, it):
    t = sim(c.get("text"), it.get("text"))
    q = 1.0 if norm(c.get("quote")) and norm(c.get("quote")) == norm(it.get("quote")) else 0.0
    s = 1.0 if norm(c.get("src")) and norm(c.get("src")) == norm(it.get("src")) else 0.0
    a, b = set(c.get("ids") or []), set(it.get("ids") or [])
    j = len(a & b) / len(a | b) if a | b else 0.0
    return 0.6 * t + 0.2 * q + 0.1 * s + 0.1 * j


def match_cands(cands, items):
    """成稿候选 ↔ 05b 条目，一对一，按相似度从高到低认领。返回 {候选下标: 条目下标}。"""
    pairs = sorted(((_score(c, it), i, j) for i, c in enumerate(cands) for j, it in enumerate(items)), reverse=True)
    out, ui, uj = {}, set(), set()
    for sc, i, j in pairs:
        if sc < MATCH_MIN:
            break
        if i not in ui and j not in uj:
            out[i] = j
            ui.add(i)
            uj.add(j)
    return out


def find_target(edit, about):
    """question.about（决定或待办 text 的开头）→ ("decisions"|"todos", 下标)，找不到 None。"""
    if not norm(about):
        return None
    best = (0.0, None)
    for kind in ("decisions", "todos"):
        for k, it in enumerate(edit.get(kind) or []):
            na, nt = norm(about), norm(it.get("text"))
            sc = 1.0 if nt.startswith(na) or na in nt else sim(about, it.get("text", "")[: len(about) + 8])
            if sc > best[0]:
                best = (sc, (kind, k))
    return best[1] if best[0] >= 0.6 else None


def _bigrams(x):
    x = norm(x)
    return {x[i:i + 2] for i in range(len(x) - 1)} if len(x) > 1 else set(x)


def _clock_minutes(s):
    return [int(h) * 60 + int(m) for h, m in re.findall(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)", s or "")]


def _in_thread(m, t, slack=10):
    """时刻 m（分钟）落在这件事不超过 90 分钟的时段（前后放宽 slack 分钟）里，或者和某一步的时刻相差不到 slack。"""
    span = _clock_minutes(t.get("time", ""))
    if len(span) >= 2 and span[-1] - span[0] <= 90 and span[0] - slack <= m <= span[-1] + slack:   # 一上午那种长时段不算
        return True
    return any(abs(m - x) <= slack for st in t.get("steps", []) for x in _clock_minutes(st.get("time", "")))


def guess_thread(edit, q):
    """问题挂不上具体条目时，按文字相似度认它属于哪件事：问题、about、why 的字二元组和每件事（标题、人、地点、结果、概述、经过）的重合度。
    认不出（重合太少）返回 "T0"。"""
    qs = _bigrams(" ".join((q.get("q", ""), q.get("about", ""), q.get("why", ""))))
    best = (0.0, "T0")
    for t in edit["threads"]:
        if t["id"] == "T0":
            continue
        ts = _bigrams(" ".join([t["title"], t["who"], t["place"], t["result"], t["summary"]] + [x["text"] for x in t["steps"]]))
        if not qs or not ts:
            continue
        sc = len(qs & ts) / min(len(qs), len(ts))
        sc += 0.5 * len(_bigrams(t["title"]) & qs) / max(len(_bigrams(t["title"])), 1)
        qtext = " ".join((q.get("q", ""), q.get("about", "")))
        names = [x for x in re.split(r"[、，,；;及和与（）()「」\s]+", t["who"]) if 2 <= len(x) <= 6]
        if any(x in qtext for x in names):          # 问题里提到了这件事里的人
            sc += 0.4
        qt = _clock_minutes(qtext)
        if qt:                                      # 问题里写了时刻：对得上这件事的某一步、或落在不长的时段里加分，都不在就略减分
            sc += 0.6 if any(_in_thread(m, t) for m in qt) else -0.2
        if sc > best[0]:
            best = (sc, t["id"])
    return best[1] if best[0] >= 0.25 else "T0"


def ledger_match(edit, about):
    """about 写的是账本里挂着的事（text 开头或编号）→ 对上了返回那条。"""
    if not norm(about):
        return None
    for e in edit.get("ledger") or []:
        if (e.get("ledger_id") and e["ledger_id"] in about) or sim(about, e.get("text", "")[: len(about) + 8]) >= 0.6 or norm(about) in norm(e.get("text")):
            return e
    return None


def _ledger_for(edit, todo):
    for e in edit.get("ledger") or []:
        if todo.get("ledger_id") and e.get("ledger_id") == todo["ledger_id"]:
            return e
        if sim(e.get("text"), todo.get("text")) >= 0.6:
            return e
    return None


def is_done(edit, kind, it):
    """条目是不是「已办」：状态、折叠原因、正文，或账本里是 done / dropped。"""
    st = _s(it.get("status"))
    if "待确认" in st or "未确认" in st:        # 还没确认办没办的，不算已办（折叠原因里的「已转告？」之类不作数）
        return False
    if "已办" in st:
        return True
    if not it.get("show") and DONE_RE.search(it.get("fold_reason", "")):
        return True
    if re.search(r"已办|已回复|已办完", it.get("text", "")):
        return True
    if kind == "todos":
        e = _ledger_for(edit, it)
        if e and (e.get("status") in ("done", "dropped") or e.get("change") == "done"):
            return True
    return False


# ---------------------------------------------------------------- 修补 + 核对
def _issue(sev, code, msg, **kw):
    return {"sev": sev, "code": code, "msg": msg, **kw}


def analyze(comp, edit, ledger_ids=(), valid_ids=None):
    """先做脚本能直接修的（quote 照候选、去掉不存在的 ids、条目改挂 T0、问题数封顶 3），再核对。
    返回 (issues, mapping)；edit 就地修改。issues 每条 {sev: severe|warn|fixed, code, msg, ...}。"""
    issues = []
    mapping = {}
    ensure_t0_if_used(edit)
    tids = {t["id"] for t in edit["threads"]}
    # 1 条目的 thread、ids
    for kind in ("decisions", "todos"):
        for k, it in enumerate(edit[kind]):
            if it["thread"] not in tids:
                if it["thread"] != "T0":
                    issues.append(_issue("fixed", "item_thread", f"{kind}[{k}]「{it['text'][:20]}」的 thread {it['thread']!r} 不存在，改挂 T0"))
                it["thread"] = "T0"
            if valid_ids is not None:
                bad = [i for i in it["ids"] if i not in valid_ids]
                if bad:
                    it["ids"] = [i for i in it["ids"] if i in valid_ids]
                    issues.append(_issue("fixed", "ids_missing", f"{kind}[{k}]「{it['text'][:20]}」去掉不存在的 ids {bad}"))
    for t in edit["threads"]:
        if valid_ids is not None:
            bad = [i for i in t["ids"] if i not in valid_ids]
            if bad:
                t["ids"] = [i for i in t["ids"] if i in valid_ids]
                issues.append(_issue("fixed", "ids_missing", f"主线 {t['id']} 去掉不存在的 ids {bad}"))
    ensure_t0_if_used(edit)
    # 2 候选对应、quote 照候选
    for kind in ("decisions", "todos"):
        cands = comp.get(kind) or []
        m = match_cands(cands, edit[kind])
        mapping[kind] = {str(i): j for i, j in m.items()}
        for i, j in m.items():
            it, c = edit[kind][j], cands[i]
            if _s(it["quote"]) != _s(c.get("quote")):
                issues.append(_issue("fixed", "quote_changed", f"{kind}[{j}]「{it['text'][:20]}」的 quote 和候选不一字不差，照候选恢复", cand=i))
                it["quote"] = _s(c.get("quote"))
        for i, c in enumerate(cands):
            if i not in m:
                code = "lost_decision" if kind == "decisions" else "lost_todo"
                issues.append(_issue("severe", code, f"成稿候选{ '决定' if kind == 'decisions' else '待办' }[{i}]「{_s(c.get('text'))[:30]}」在综合里找不到着落（放出或折叠都没有）", cand=i))
    for kind in ("decisions", "todos"):
        for j, it in enumerate(edit[kind]):
            if not it["show"] and not it["fold_reason"]:
                issues.append(_issue("warn", "fold_reason", f"{kind}[{j}]「{it['text'][:20]}」折叠了但没写原因"))
        n = sum(1 for it in edit[kind] if it["show"])
        if n > MAX_SHOWN:
            issues.append(_issue("warn", "shown_many", f"放出的{'决定' if kind == 'decisions' else '待办'} {n} 条，超过 {MAX_SHOWN}"))
    # 3 问题
    qs = edit["questions"]
    if len(qs) > MAX_QUESTIONS:
        issues.append(_issue("fixed", "too_many_questions", f"问题 {len(qs)} 个，超过 {MAX_QUESTIONS}，只留前 {MAX_QUESTIONS} 个"))
        del qs[MAX_QUESTIONS:]
    thread_by = {t["id"]: t for t in edit["threads"]}
    for n, q in enumerate(qs):
        tgt = find_target(edit, q["about"])
        led = None if tgt else ledger_match(edit, q["about"])
        if q["thread"] not in thread_by or q["thread"] == "T0":       # 不存在、或只是「零散」：认它属于哪件事
            host = edit[tgt[0]][tgt[1]]["thread"] if tgt else ""
            new = host if host in thread_by and host != "T0" else guess_thread(edit, q)
            if new != q["thread"]:
                issues.append(_issue("fixed", "question_thread", f"问题{n + 1}的 thread {q['thread']!r} 不存在或只是「零散」，按内容改挂 {new}"
                                     + (f"（{thread_by[new]['title']}）" if new in thread_by else "")))
                q["thread"] = new
                ensure_t0_if_used(edit)
                thread_by = {t["id"]: t for t in edit["threads"]}
        if q["about"] and not tgt and not led:
            th = thread_by.get(q["thread"])
            issues.append(_issue("warn", "question_about", f"问题{n + 1}的 about「{q['about'][:20]}」对不上任何决定或待办，问题留在它的主线 {q['thread']}" + (f"（{th['title']}）" if th else "") + " 上"))
        if not q["why"]:
            issues.append(_issue("warn", "question_why", f"问题{n + 1}没写答案会改变什么"))
        if not q.get("guess"):
            issues.append(_issue("warn", "question_guess", f"问题{n + 1}没写最佳猜测和依据（本人答「对」或「不对」就行的问法）"))
        th = thread_by.get(q["thread"])
        if th and th["level"] == "routine":
            issues.append(_issue("severe", "question_on_routine", f"问题{n + 1}「{q['q'][:24]}」挂在每天固定的事（{th['title']}）上", q=n))
        if tgt:
            it = edit[tgt[0]][tgt[1]]
            if is_done(edit, tgt[0], it):
                issues.append(_issue("severe", "question_on_done", f"问题{n + 1}「{q['q'][:24]}」挂在已办的条目「{it['text'][:24]}」上", q=n))
            elif not it["show"] and ROUTINE_RE.search(it.get("fold_reason", "")):
                issues.append(_issue("severe", "question_on_routine", f"问题{n + 1}「{q['q'][:24]}」挂在每天固定的条目「{it['text'][:24]}」上", q=n))
            elif tgt[0] == "decisions" and it.get("status") == "定了":
                issues.append(_issue("warn", "question_on_settled", f"问题{n + 1}「{q['q'][:24]}」问的决定「{it['text'][:24]}」写成了「定了」，自相矛盾"))
            elif tgt[0] == "todos" and it["show"]:
                it["status"], it["show"] = "待确认", False
                it["fold_reason"] = it["fold_reason"] or f"待确认：由问题{n + 1}带出，不进「要你做的」"
                issues.append(_issue("fixed", "question_on_shown_todo", f"问题{n + 1}「{q['q'][:24]}」问的待办「{it['text'][:24]}」原本放在「要你做的」里；脚本改成 待确认、不放出，由问题带出"))
    for j, it in enumerate(edit["todos"]):          # 待确认的待办不进「要你做的」
        if it.get("status") == "待确认" and it["show"]:
            it["show"] = False
            it["fold_reason"] = it["fold_reason"] or "待确认：由问题带出，不进「要你做的」"
            issues.append(_issue("fixed", "todo_unconfirmed", f"待办「{it['text'][:24]}」status 是待确认却 show=true，改成不放出"))
    # 3b 主线：main 最多 5 件；main 要有 result
    mains = [t for t in edit["threads"] if t["level"] == "main" and t["id"] != "T0"]
    if len(mains) > MAX_MAIN:
        def weight(t):
            n = sum(1 for k in ("decisions", "todos") for it in edit[k] if it["thread"] == t["id"] and it["show"]) + sum(1 for q in qs if q["thread"] == t["id"])
            return (n, len(t["ids"]), len(t["steps"]))
        keep = {t["id"] for t in sorted(mains, key=weight, reverse=True)[:MAX_MAIN]}
        for t in mains:
            if t["id"] not in keep:
                t["level"] = "minor"
                issues.append(_issue("fixed", "main_many", f"main 主线 {len(mains)} 件，超过 {MAX_MAIN}；「{t['title']}」降成 minor"))
    for t in edit["threads"]:
        if t["level"] == "main" and not t["result"]:
            issues.append(_issue("warn", "result_missing", f"主线 {t['id']}「{t['title']}」没写 result，飞书会退回概述的第一句"))
    # 4 挂着的事都处理了吗
    handled = {e["ledger_id"] for e in edit["ledger"] if e["ledger_id"]}
    for lid in ledger_ids:
        if lid not in handled:
            issues.append(_issue("warn", "ledger_unhandled", f"挂着的事 {lid} 综合里没有处理（账本里保持原样）"))
    return issues, mapping


def repair(comp, edit, issues):
    """还剩下的严重问题，脚本修补并记录：问题挂在已办或每天固定的事上 → 去掉这个问题；候选丢了 → 补一条折叠的（原样搬候选，写明脚本补）。"""
    repairs = []
    drop = sorted({i["q"] for i in issues if i["sev"] == "severe" and i["code"] in ("question_on_done", "question_on_routine")}, reverse=True)
    for n in drop:
        q = edit["questions"].pop(n)
        repairs.append(f"去掉问题「{q['q'][:30]}」（挂在已办或每天固定的事上）")
    for i in issues:
        if i["sev"] == "severe" and i["code"] in ("lost_decision", "lost_todo"):
            kind = "decisions" if i["code"] == "lost_decision" else "todos"
            c = comp[kind][i["cand"]]
            it = {"text": _s(c.get("text")), "thread": "T0", "src": _s(c.get("src")), "quote": _s(c.get("quote")), "ids": _ids(c.get("ids")),
                  "show": False, "fold_reason": "（脚本补：综合这一步漏处理了这条，原样折叠在这里）"}
            if kind == "decisions":
                it.update(time=_s(c.get("time")), **{"with": _s(c.get("with"))}, status="定了")
            else:
                it.update(who=_s(c.get("who")), when=_s(c.get("when")), kind=_s(c.get("kind")), ledger_id="", status="未办")
            edit[kind].append(it)
            repairs.append(f"补回{'决定' if kind == 'decisions' else '待办'}「{it['text'][:30]}」（折叠）")
    ensure_t0_if_used(edit)
    return repairs


def ensure_shown_todos(edit):
    """账本条目写了 show=true（提醒日到了、拖了 N 天）却没有放出的配对待办：飞书和网页的「要你做的」「在等别人」只读 todos，那条就谁也看不到，
    账本却记成已报告，下次要等到再下一个提醒日（2026-11-16 午间：同一天提醒日到了 9 条，有一条当天下午就截止，综合只把配对的待办折叠成「在那条放出」，
    账本那条没有任何待办接着，飞书和网页都没出现）。脚本补：按账本条目的文字补一条放出的待办（src 写「账本」，原话没有就空着）；配对的待办折叠着也照补，不翻出旧的。
    已关的、本人说已办的、待确认（由问题带出）的不补。返回补了什么的说明列表。"""
    from skel import ledger as L          # 函数里导入：ledger 不依赖 edit，这里只在 understand 的综合那一步用
    out = []
    pairs = L.pair_todos(edit)
    for j, e in enumerate(edit.get("ledger") or []):
        lid = e.get("ledger_id")
        if not (lid and e.get("show")) or e.get("change") in ("done", "dropped") or e.get("status") in ("done", "dropped"):
            continue
        tds = [t for t in edit["todos"] if t.get("ledger_id") == lid]
        if pairs.get(j) is not None:
            tds.append(edit["todos"][pairs[j]])
        if any(t.get("show") or t.get("status") in ("待确认", "已办") for t in tds):
            continue          # 已经放出了，或由问题带出、本人已办：不补
        # 配对的待办折叠着（多半写着「和账本那条是同一件事，在那条放出」）也不翻出来：它的措辞是综合当时写的，可能已经过时（理财通那条是「AI 自己调查……」，
        # 其实调查早办完、现在要本人定）；按账本条目的文字补一条新的。plan_update 对带同一个 ledger_id 的放出待办只会「配对、记已报告」，不会再建重复条目。
        who = e.get("who") or "本人"
        t = {"text": e.get("text") or "", "who": who, "when": "", "kind": "提醒" if who == "本人" else "等对方", "src": "账本（" + (e.get("note") or "挂着的事") + "）",
             "quote": "", "ledger_id": lid, "status": "未办", "thread": "T0", "ids": [], "show": True, "fold_reason": ""}
        if isinstance(e.get("judge"), dict) and e["judge"]:
            t["judge"] = e["judge"]
        edit["todos"].append(t)
        out.append(f"{lid}：账本放出了、没有放出的待办" + ("（配对的待办折叠着）" if tds else "") + "，按账本的文字补一条")
    if out:
        ensure_t0_if_used(edit)
    return out


def ensure_t0(edit):
    if not any(t["id"] == "T0" for t in edit["threads"]):
        edit["threads"].append({"id": "T0", "title": "零散", "time": "", "anchor": "", "place": "", "who": "", "result": "", "summary": "不属于上面哪件事的零碎条目",
                                "steps": [], "level": "minor", "ids": []})


def ensure_t0_if_used(edit):
    used = {it["thread"] for k in ("decisions", "todos") for it in edit[k]} | {q["thread"] for q in edit["questions"]}
    if "T0" in used:
        ensure_t0(edit)
    else:        # 没人挂的 T0（脚本建的，或问题改挂走之后空了）去掉
        edit["threads"] = [t for t in edit["threads"] if not (t["id"] == "T0" and not t["steps"] and not t["ids"])]


def severe(issues):
    return [i for i in issues if i["sev"] == "severe"]


def issues_text(issues):
    return "\n".join(f"- {i['msg']}" for i in issues if i["sev"] in ("severe",))


# ---------------------------------------------------------------- 给人看的 Markdown
def counts(edit):
    shown_d = [d for d in edit["decisions"] if d["show"]]
    shown_t = [t for t in edit["todos"] if t["show"]]
    fold_d = [d for d in edit["decisions"] if not d["show"]]
    fold_t = [t for t in edit["todos"] if not t["show"]]
    return shown_d, shown_t, fold_d, fold_t


def judge_line(j):
    """研判结果一行（05b_综合.md 里给人看；只有条目带 judge 时才用）。"""
    adv = j.get("advice") or {}
    bits = [f"研判〔{j.get('stage', '')}〕"]
    if j.get("conclusion"):
        bits.append("结论：" + j["conclusion"])
    if j.get("remaining"):
        bits.append("还剩：" + j["remaining"])
    if adv.get("do"):
        bits.append("建议：" + adv["do"] + (f"（{adv['why']}）" if adv.get("why") else ""))
    if j.get("verdict"):
        bits.append("判断：" + j["verdict"])
    if j.get("keep"):
        bits.append("去留：" + j["keep"] + (f"（{j['remind_on']}）" if j.get("remind_on") else "") + (f"，{j['keep_why']}" if j.get("keep_why") else ""))
    return "　".join(bits)


def render_md(day, mode, cutoff, edit, meta, check_note=""):
    sd, st, fd, ft = counts(edit)
    title = {t["id"]: t["title"] for t in edit["threads"]}
    out = [f"# {day} 综合判断" + (f"（只到 {cutoff}）" if cutoff else ""),
           f"> 生成 {meta.get('edited_at', '')}；模式 {mode}；放出 决定 {len(sd)} 条、待办 {len(st)} 条、问题 {len(edit['questions'])} 个；折叠 决定 {len(fd)} 条、待办 {len(ft)} 条。"
           + (f"　{check_note}" if check_note else ""), "", f"**{edit['headline']}**", "", "## 主线"]
    for t in edit["threads"]:
        out += ["", f"### {t['id']} {t['title']}　〔{t['level']}〕" + (f"　{t['time']}" if t["time"] else "") + (f"　关键时刻 {t['anchor']}" if t["anchor"] else ""),
                " ｜ ".join(x for x in (t["place"], ("和" + t["who"].lstrip("和")) if t["who"] else "") if x) or "（地点、人未写）"]
        if t["result"]:
            out.append(f"**结果：{t['result']}**")
        out.append(t["summary"])
        for s in t["steps"]:
            out.append(f"- {s['time']} {s['text']}")
        for kind, name in (("decisions", "决定"), ("todos", "待办")):
            for it in edit[kind]:
                if it["thread"] == t["id"]:
                    tag = "放出" if it["show"] else f"折叠（{it['fold_reason']}）"
                    extra = (f"［{it.get('kind', '')}｜{it.get('status', '')}］{it.get('who', '')}：" if kind == "todos" else (f"［{it.get('status', '')}］" if it.get("status") else ""))
                    out.append(f"  - **{name}·{tag}** {extra}{it['text']}" + (f"　原话：「{it['quote']}」" if it["quote"] else ""))
                    if it.get("judge"):
                        out.append("    - " + judge_line(it["judge"]))
        for q in edit["questions"]:
            if q["thread"] == t["id"]:
                out.append(f"  - **问** {q['q']}　（答案会改变：{q['why']}）" + (f"　我猜：{q['guess']}" if q.get("guess") else ""))
    st = [t for t in st if t["status"] != "待确认"]
    out += ["", "## 要你做的（放出的待办；待确认的由问题带出，不在这里）"] + ([f"{k}. 〔{title.get(t['thread'], '')}〕[{t['kind']}] {t['who']}：{t['text']}" + (f"　时间：{t['when']}" if t["when"] else "")
                                           for k, t in enumerate(st, 1)] or ["（没有）"])
    out += ["", "## 要你确认（问题）"] + ([f"{k}. 〔{title.get(q['thread'], '')}〕{q['q']}" + (f"　我猜：{q['guess']}" if q.get("guess") else "") for k, q in enumerate(edit["questions"], 1)] or ["（没有）"])
    out += ["", f"## 折叠的细节（决定 {len(fd)}、待办 {len(ft)}）"]
    out += [f"- 决定：{d['text']}　〔{d['fold_reason']}〕" for d in fd] + [f"- 待办：{t['who']}：{t['text']}　〔{t['fold_reason']}〕" for t in ft]
    out += ["", "## 挂着的事（账本）"]
    for e in edit["ledger"] or [None]:
        if e is None:
            out.append("（没有）")
            continue
        out.append(f"- {e['ledger_id'] or '新'}｜{e['change']}｜{e['status']}｜{e['text']}　{e['note']}" + ("（放出）" if e["show"] else ""))
        if e.get("judge"):
            out.append("  - " + judge_line(e["judge"]))
    out += ["", "## 人"] + ([f"- {p['when']} {p['who']}（{p['confidence']}）：{p['basis']}" for p in edit["people"]] or ["（没有）"])
    out += ["", "## 杂项"] + ([f"- {m}" for m in edit["misc"]] or ["（没有）"])
    if meta.get("issues"):
        out += ["", "## 核对出的问题"] + [f"- [{i['sev']}] {i['msg']}" for i in meta["issues"]]
    if meta.get("repairs"):
        out += ["", "## 脚本修补"] + [f"- {r}" for r in meta["repairs"]]
    return "\n".join(out) + "\n"


def meta_now(**kw):
    return {"edited_at": time.strftime("%Y-%m-%dT%H:%M:%S"), **kw}
