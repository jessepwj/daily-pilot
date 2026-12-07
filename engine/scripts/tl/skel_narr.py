"""skel_narr：时间线吃「理解骨架」（understand.py）的成稿当叙述，并保护它不被盖掉（2026-10-15 起 MiniMax 不再写叙述，这天有了骨架叙述，之后任何重建都沿用它）。

成稿 = <时间线>/理解/<日期>/05_成稿.json（decisions todos story core hours links people questions misc）。
build(narrate="skel") 用它；当天叙述一旦来自骨架（narrated_by 以「骨架」开头），之后 build 的 keep 都沿用它（from_prev）。

事件编号不稳：编号 = 泳道代码 + 开始时刻（+字母），录音时间校正、微信线/电脑线重出、对话泳道随日报换了，都会让同一个编号指到别的事件
（10-14 实测：成稿里的 rec1025 原来是「人声 100 分钟」，重建后同一编号成了「外放或杂音 1 分钟」，真正的那件变成 rec1026）。
所以不能只看「编号还在不在」：成稿 ids 是 compose 时事件的编号，understand.py 把当时的事件存成 05_events_snapshot.json，
这里按 泳道、标题、开始时刻 把旧编号一对一地映射到现在的事件（match_events），映射不上的丢掉并记日志。
data["skel"] 里存着原始成稿（orig，旧编号）和被引用事件当时的样子（basis），每次重建都从这份重新映射，不会一次次累积误差，
中途哪次重建暂时少了某个事件，下次回来还能对上。

综合判断（skel/features.json 的 edit 开着，且 理解/<日期>/05b_综合.json 和现在的成稿对得上）：叙述改用新格式——events 文件里多存
threads（主线）、headline、shown（放出的决定、待办、问题）、folded（折叠的决定、待办，带 fold_reason）；顶层 decisions、todos 只放放出的（旧的网页、总览页照常读），
questions 是「〔那件事的标题〕问题」字符串。skel["edit"] 存原始的 05b（旧编号），和 orig 一样每次重建都从它重新映射编号，保护规则不变。
AI 代办（2026-10-20，开关 agent_todo）：05b 顶层有 agent（研判交给 AI 办的事项，skel/agent_todo.py）就原样存进 events 文件的 agent，网页画成「AI 替你办」；没有这个键一切照旧。
"""
import difflib
import hashlib
import os
import re

from skel import features
from . import core, coverage
from .core import hhmm

PREFIX = "骨架"
MODE_ZH = {"noon": "中午", "night": "凌晨"}
NEAR = 6 * 60               # 同一件事开始时刻允许差几分钟（秒）
SHIFT_MAX = 75 * 60         # 录音、对话：转写时间被校正过（10-15 实测挪了 38 到 48 分钟），同标题的允许差到这么多
SHIFT_LANES = ("录音", "对话")


def work_dir(day):
    """<理解目录>/<日期>：理解目录认环境变量 SKEL_UNDERSTAND_ROOT（整套重跑用拷贝目录），不设就是 <TL_ROOT>/理解。"""
    return os.path.join(core.understand_root(), day)


def label(mode, cutoff):
    return f"{PREFIX}（{MODE_ZH.get(mode, mode)}，" + (f"到 {cutoff}" if cutoff else "整天") + "）"


def is_skel(prev):
    return bool(prev) and str(prev.get("narrated_by", "")).startswith(PREFIX)


def allow_override(prev):
    """已作废（2026-10-15）：原来 night 整理失败退回旧版 daily.py 时，run_understand.py 设 SKEL_ALLOW_LLM_OVER_NOON=1 让旧版覆盖中午的半天叙述。
    旧版兜底当天就删了，tl/build.py 不再调它、也没有人设这个环境变量；留着只因为 skel/test_skel_narr.py 还在测它，skel 那边删了那条测试就可以删。"""
    return os.environ.get("SKEL_ALLOW_LLM_OVER_NOON") == "1" and (prev.get("skel") or {}).get("mode") == "noon"


# ---------------------------------------------------------------- 编号映射
def _key(title):
    return re.sub(r"\d+", "#", title or "")


def _dur(e):
    return max(0, e["e"] - e["s"])


def match_events(old, new):
    """old、new：事件 dict 列表（要有 id lane kind s e title）。返回 {旧编号: (新编号, 档次, 差几秒) 或 None}。一对一，按下面的档次、差值从小到大认领：
    0 同标题、开始差 ≤ NEAR（同编号的优先）；1 标题只差数字（如「通话录音 15 分钟」变「通话录音 11 分钟」）、开始差 ≤ NEAR；
    2 录音、对话泳道，同标题、时长相近、开始差 ≤ SHIFT_MAX（转写时间校正过）；3 同类型、时间重叠占并集一半以上（长事件被拆成碎片不算）、标题文字相似度 ≥ 0.55（标题被改写过；对话泳道不看标题）。
    手机、微信、通知这类泳道的时间不会被校正，所以不走第 2 档，免得「抖音」「微信」这种通用标题对到半小时外另一件。"""
    by_lane = {}
    for n in new:
        by_lane.setdefault(n["lane"], []).append(n)
    cands = []
    for o in old:
        for n in by_lane.get(o["lane"], []):
            d = abs(n["s"] - o["s"])
            if d > SHIFT_MAX:
                continue
            tier = None
            if n["title"] == o["title"] and d <= NEAR:
                tier = 0
            elif _key(n["title"]) == _key(o["title"]) and d <= NEAR:
                tier = 1
            elif o["lane"] in SHIFT_LANES and n["title"] == o["title"] and abs(_dur(n) - _dur(o)) <= max(120, 0.15 * _dur(o)):
                tier = 2
            elif n.get("kind") == o.get("kind"):
                ov = min(n["e"], o["e"]) - max(n["s"], o["s"])
                union = max(n["e"], o["e"]) - min(n["s"], o["s"])
                # 对话泳道的标题就是成稿 core 的标题，每次成稿都会换说法（「整理方案敲定」→「个人记录系统改造」），只看时间重叠
                if ov > 0 and ov >= 0.5 * max(1, union) and (o["lane"] == "对话" or difflib.SequenceMatcher(None, o["title"], n["title"]).ratio() >= 0.55):
                    tier = 3
            if tier is not None:
                cands.append((tier, d, n["id"] != o["id"], o["id"], n["id"]))
    cands.sort()
    out, used = {o["id"]: None for o in old}, set()
    for tier, d, _, oid, nid in cands:
        if out[oid] is None and nid not in used:
            out[oid] = (nid, tier, d)
            used.add(nid)
    return out


def _collect_ids(p, edit=None):
    ids = []
    for k in ("decisions", "todos", "core"):
        for x in p.get(k) or []:
            ids += list(x.get("ids") or [])
    for l in p.get("links") or []:
        ids += [l.get("a"), l.get("b")]
    for k in ("threads", "decisions", "todos"):
        for x in (edit or {}).get(k) or []:
            ids += list(x.get("ids") or [])
    seen, out = set(), []
    for i in ids:
        if i and i not in seen:
            seen.add(i)
            out.append(i)
    return out


# ---------------------------------------------------------------- 成稿 → 干净的叙述
def _s(x):
    return str(x if x is not None else "").strip()


def clean_payload(comp):
    """成稿（可能有缺字段、类型不对）→ 规整的 dict；ids 仍是成稿里的旧编号。"""
    comp = comp if isinstance(comp, dict) else {}

    def items(key, keys, cap):
        out = []
        for it in comp.get(key) if isinstance(comp.get(key), list) else []:
            if not isinstance(it, dict) or not _s(it.get("text")):
                continue
            d = {k: _s(it.get(k)) for k in keys}
            if d.get("when") in ("未定", "无", "没有", "不确定"):
                d["when"] = ""
            d["ids"] = [_s(i) for i in (it.get("ids") or []) if _s(i)][:8]
            out.append(d)
        return out[:cap]

    cores = []
    for c in comp.get("core") if isinstance(comp.get("core"), list) else []:
        if not isinstance(c, dict) or not _s(c.get("title")):
            continue
        try:
            imp = max(1, min(3, int(c.get("imp", 2))))
        except (TypeError, ValueError):
            imp = 2
        cores.append({"title": _s(c.get("title")), "time": _s(c.get("time")), "summary": _s(c.get("summary")),
                      "ids": [_s(i) for i in (c.get("ids") or []) if _s(i)][:10], "imp": imp})
    hours = comp.get("hours") if isinstance(comp.get("hours"), dict) else {}
    links = [{"a": _s(l.get("a")), "b": _s(l.get("b")), "rel": _s(l.get("rel")) or "跟进", "why": _s(l.get("why"))}
             for l in (comp.get("links") if isinstance(comp.get("links"), list) else []) if isinstance(l, dict) and l.get("a") and l.get("b")]
    people = [{k: _s(p.get(k)) for k in ("when", "who", "confidence", "basis")}
              for p in (comp.get("people") if isinstance(comp.get("people"), list) else []) if isinstance(p, dict) and _s(p.get("who"))]
    strs = lambda k: [_s(x) for x in (comp.get(k) if isinstance(comp.get(k), list) else []) if _s(x)]
    return {"decisions": items("decisions", ("text", "time", "with", "src", "quote"), 30),
            "todos": items("todos", ("text", "who", "when", "kind", "src", "quote"), 30),
            "story": _s(comp.get("story")), "core": cores, "hours": {str(k).zfill(2)[-2:]: _s(v) for k, v in hours.items() if _s(v)},
            "links": links, "people": people, "questions": strs("questions"), "misc": strs("misc")}


def _brief(e):
    return {"lane": e["lane"], "kind": e.get("kind", ""), "s": e["s"], "e": e["e"], "title": e.get("title", "")}


def remap(day, orig, basis, events, edit=None):
    """orig：clean_payload 的结果（旧编号）；basis：{旧编号: 事件的样子}；events：现在的事件列表；edit：clean_edit 的结果（旧编号），有就一并映射。
    返回 (叙述 dict（编号已换成现在的）, 映射统计)。叙述条目的编号映射不上就从 ids 里去掉；条目本身保留（决定、待办、核心事件是骨架的结论，编号只是证据）；
    联系的两头有一头映射不上就整条丢掉。"""
    byid = {e["id"]: e for e in events}
    ids = _collect_ids(orig, edit)
    old = [dict(basis[i], id=i) for i in ids if i in basis]
    mp = match_events(old, events)
    for i in ids:
        if i not in basis:          # 没有当时的样子可对：编号现在还在就原样用（无法核对），不在就丢
            mp[i] = (i, "nobasis", 0) if i in byid else None
    stat = {"ids": len(ids), "same": 0, "renamed": 0, "shifted": 0, "nobasis": 0, "dropped": []}
    for i in ids:
        m = mp.get(i)
        if not m:
            b = basis.get(i) or {}
            stat["dropped"].append({"id": i, "lane": b.get("lane", ""), "s": b.get("s"), "title": b.get("title", "")})
            core.log(f"骨架叙述 {day}：编号 {i}（{b.get('lane', '?')} {hhmm(b['s']) if 's' in b else '?'} {b.get('title', '')[:24]}）在现在的时间线里找不到对应的事件，丢掉")
        elif m[1] == "nobasis":
            stat["nobasis"] += 1
        elif m[0] == i:
            stat["same"] += 1
        elif m[1] == 2:
            stat["shifted"] += 1
        else:
            stat["renamed"] += 1

    def ids_of(lst):
        out = []
        for i in lst:
            m = mp.get(i)
            if m and m[0] not in out:
                out.append(m[0])
        return out

    res = {k: orig[k] for k in ("story", "hours", "people", "questions", "misc")}
    res["decisions"] = [dict(x, ids=ids_of(x["ids"])) for x in orig["decisions"]]
    res["todos"] = [dict(x, ids=ids_of(x["ids"])) for x in orig["todos"]]
    res["core"] = [dict(c, ids=ids_of(c["ids"])) for c in orig["core"]]
    links = []
    for l in orig["links"]:
        a, b = mp.get(l["a"]), mp.get(l["b"])
        if a and b and a[0] != b[0]:
            links.append(dict(l, a=a[0], b=b[0], by="AI"))
    res["links"] = links
    if edit:
        ed = dict(edit)
        for k in ("threads", "decisions", "todos"):
            ed[k] = [dict(x, ids=ids_of(x.get("ids") or [])) for x in edit[k]]
        res["edit"] = ed
    core.log(f"骨架叙述 {day}：引用 {stat['ids']} 个事件编号：原样 {stat['same']}，换了编号 {stat['renamed']}，时间移位 {stat['shifted']}，"
             f"无依据沿用 {stat['nobasis']}，丢掉 {len(stat['dropped'])}")
    return res, stat


def _finish(day, res, events, gaps, by, narrated_at, skel):
    """补 hours_nodata（和 narrate.py 同一个判断：位置、手机、录音都缺数据且没有对话事件的小时）。骨架写过那个小时就不算没数据。"""
    nodata = [f"{h:02d}" for h in range(24) if len(coverage.hour_gap_note(gaps or {}, h)) >= 3 and "对话" not in [e["lane"] for e in events if e["s"] // 3600 == h]]
    res["hours"] = dict(res["hours"])       # 不改 orig 里那份
    nodata = [h for h in nodata if h not in res["hours"]]
    for h in nodata:
        res["hours"][h] = "还没有数据"
    out = {"story": res["story"], "core": res["core"], "hours": res["hours"], "links": res["links"], "decisions": res["decisions"], "todos": res["todos"],
           "by": by, "narrated_at": narrated_at, "hours_nodata": nodata,
           "extra": {"questions": res["questions"], "people": res["people"], "misc": res["misc"], "skel": skel}}
    ed = res.get("edit")
    if ed:             # 新格式：顶层 decisions、todos 只放放出的（旧网页、总览页照常读），完整的在 shown / folded
        titles = {t["id"]: t["title"] for t in ed["threads"]}
        keep = lambda k, show: [x for x in ed[k] if x["show"] == show]
        out["decisions"], out["todos"] = keep("decisions", True), keep("todos", True)
        qs = [dict(q, title=titles.get(q["thread"], "")) for q in ed["questions"]]
        out["extra"].update(questions=[f"〔{q['title']}〕{q['q']}" if q["title"] else q["q"] for q in qs], people=ed["people"], misc=ed["misc"],
                            headline=ed["headline"], threads=ed["threads"], ledger=ed["ledger"],
                            shown={"decisions": keep("decisions", True), "todos": keep("todos", True), "questions": qs},
                            folded={"decisions": keep("decisions", False), "todos": keep("todos", False)})
        if ed.get("close_review"):          # 待确认关账（开关 close_review）：「我看已经办完了」一节和这一轮自动关了的，网页上画出来（没有这个键，事件文件和以前一字不差）
            from skel import close_review as CR
            view = CR.public_view(ed["close_review"])
            if view:
                out["extra"]["close_review"] = view
        if features.agent_todo_on() and (ed.get("agent") or any((t.get("judge") or {}).get("owner") for t in ed["todos"])):
            out["extra"]["agent"] = ed.get("agent") or []          # AI 代办开着、研判给了 owner：研判交给 AI 办的事项（可以是空列表，网页靠这个键知道要按谁办分组）；关着或没有 owner 就没有这个键，事件文件和以前一字不差
        skel["edit_applied"] = True
    return out


# ---------------------------------------------------------------- 两个入口
def load_files(day):
    """(成稿 dict, 快照 dict 或 None, meta dict, 成稿路径)；没有成稿抛 FileNotFoundError。"""
    d = work_dir(day)
    p = os.path.join(d, "05_成稿.json")
    if not os.path.exists(p):
        raise FileNotFoundError(f"没有成稿：{p}（先跑 understand.py {day}）")
    raw = open(p, "rb").read()
    comp = core.load_json(p)
    if not isinstance(comp, dict):
        raise ValueError(f"成稿不是合法 JSON：{p}")
    return comp, core.load_json(os.path.join(d, "05_events_snapshot.json")), core.load_json(os.path.join(d, "05_meta.json"), {}) or {}, p, hashlib.sha1(raw).hexdigest()[:12]


def load_edit(day, mode=None):
    """综合判断的结果：返回 (规整后的 edit dict 或 None, 不能用的原因)。05b_综合.json 不存在（edit 失败、没跑）、是旧成稿出的（哈希对不上）、
    模式不符、或 06_check.json 里 edit 核对不合格，都返回 None，发布时退回旧格式。"""
    from skel import edit as E, features
    d = work_dir(day)
    p05, pb = os.path.join(d, "05_成稿.json"), os.path.join(d, "05b_综合.json")
    if not os.path.exists(p05):
        return None, "没有 05_成稿.json"
    cur = hashlib.sha1(open(p05, "rb").read()).hexdigest()[:12]
    if not os.path.exists(pb):
        fail = core.load_json(os.path.join(d, "05b_综合.fail.json"))
        return None, ("edit 失败：" + str(fail.get("error"))[:200]) if fail else "没有 05b_综合.json（edit 没跑）"
    raw = core.load_json(pb)
    if not isinstance(raw, dict):
        return None, "05b_综合.json 不是合法 JSON"
    meta = raw.get("_meta") or {}
    if meta.get("src_hash") != cur:
        return None, f"05b_综合.json 是旧成稿（{meta.get('src_hash')}）出的，现在的成稿是 {cur}"
    if mode and meta.get("mode") and meta["mode"] != mode:
        return None, f"05b_综合.json 是 {meta['mode']} 模式出的，和 {mode} 不符"
    chk = (core.load_json(os.path.join(d, "06_check.json"), {}) or {}).get("edit")
    if chk is not None and chk.get("src_hash") in (None, cur) and not chk.get("ok", True):
        return None, "综合核对不合格：" + str(chk.get("reason"))[:160]
    keep_matter = features.matter_link_on() and isinstance(meta.get("matter_link"), dict)
    ed = E.norm_edit(raw, keep_matter=keep_matter, keep_close=features.close_review_on())
    E.ensure_t0_if_used(ed)
    ed["_meta"] = {k: meta.get(k) for k in ("src_hash", "edited_at", "attempts", "mode", "cutoff", "run", "map")}
    if keep_matter:
        ed["_meta"]["matter_link"] = meta["matter_link"]
    return ed, ""


def from_files(day, events, gaps, mode, cutoff, edit=None):
    """narrate="skel"：读理解/<日期>/05_成稿.json。mode、cutoff 由调用方（publish.py）给。edit：load_edit 的结果，有就用新格式叙述。"""
    import datetime as dt
    comp, snap, meta, path, h = load_files(day)
    orig = clean_payload(comp)
    ids = set(_collect_ids(orig))
    basis = {e["id"]: _brief(e) for e in (snap or {}).get("events", []) if e["id"] in ids}
    if snap is None:
        core.log(f"骨架叙述 {day}：没有 05_events_snapshot.json，成稿里的事件编号无法核对，现在还存在的原样沿用")
    composed = meta.get("composed_at") or dt.datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds")
    if edit:         # 综合判断里的 ids 也要有当时的样子可对（快照里有就行）
        for i in _collect_ids(orig, edit):
            if i not in basis:
                e = next((x for x in (snap or {}).get("events", []) if x["id"] == i), None)
                if e:
                    basis[i] = _brief(e)
    res, stat = remap(day, orig, basis, events, edit)
    skel = {"version": 1, "mode": mode, "cutoff": cutoff, "src": path, "src_hash": h, "composed_at": composed,
            "built_at": dt.datetime.now().isoformat(timespec="seconds"), "orig": orig, "basis": basis, "map": stat}
    if edit:
        skel["edit"] = edit
    return _finish(day, res, events, gaps, label(mode, cutoff), composed, skel)


def from_prev(day, prev, events, gaps):
    """已有骨架叙述时，llm / keep 都走这里：沿用，只把编号重新映射到现在的事件。"""
    import datetime as dt
    sk = prev.get("skel") or {}
    if sk.get("orig") is not None and sk.get("basis") is not None:
        orig, basis = sk["orig"], sk["basis"]
    else:       # 老格式（没存 orig）：用上一次的叙述当原稿，上一次的事件当依据
        orig = clean_payload(prev)
        ids = set(_collect_ids(orig))
        basis = {e["id"]: _brief(e) for e in prev.get("events", []) if e["id"] in ids}
    edit = sk.get("edit")
    res, stat = remap(day, orig, basis, events, edit)
    skel = dict(sk, orig=orig, basis=basis, map=stat, kept_at=dt.datetime.now().isoformat(timespec="seconds"))
    mode, cutoff = sk.get("mode"), sk.get("cutoff")
    by = prev.get("narrated_by") if str(prev.get("narrated_by", "")).startswith(PREFIX) else label(mode, cutoff)
    return _finish(day, res, events, gaps, by, prev.get("narrated_at"), skel)
