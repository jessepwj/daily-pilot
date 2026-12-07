"""build：一天的时间线 = 采集 → 事件 → 联系 → 叙述 → 存盘。可重复跑（只读硬盘上已有的数据，不连手机）。"""
import datetime as dt
import os

from . import collect, core, coverage, link, narrate as narr, notify, skel_narr, sources as src_data


def build(day, phone="main", use_llm=False, narrate="keep", skel=None, out_path=None):
    """一天的时间线，只读硬盘上已有的数据，不调任何模型（2026-10-15 起 MiniMax 只做转文字）。
    narrate: skel = 用理解骨架的成稿（理解/<日期>/05_成稿.json）当叙述，skel={"mode": "noon|night", "cutoff": "13:00" 或 None, "edit": skel_narr.load_edit 的结果（有就用新格式叙述）}，没有成稿直接报错、不悄悄退回别的叙述；
             keep（默认，"llm" 当 keep 用）= 沿用这天已有的叙述：骨架叙述的编号重新映射到现在的事件，MiniMax 时期的老叙述原样沿用，都没有就用规则兜底（不写概述）。小时任务、重出事件都走 keep。
    out_path：不给就写 events/日期.json；给了就写到这里（publish.py --dry-run 用新格式试运行时，不能动正式的 events 文件）。
    use_llm：早年的参数，现在不起作用（通知分类、叙述都不再调模型），留着只为老调用不报错。"""
    core.need_disk()
    base = core.phone_base(phone)
    if not os.path.isdir(base):          # 没手机（电脑线、微信线单独用）或还没拉过数据：手机那几条泳道画灰，其余照常出，不停摆
        core.log(f"没有这台手机的数据：{base}（手机线画灰）")
    summary, sources, evs = {}, {}, []

    def run(name, fn, *a):
        try:
            e, m = fn(*a)
        except Exception as ex:
            core.log(f"{name} 出错：{type(ex).__name__}: {ex}")
            sources[name] = {"ok": False, "error": f"{type(ex).__name__}: {ex}"[:200]}
            return [], {}
        sources[name] = {"ok": bool(e or m), "n": len(e)}
        summary.update(m)
        evs.extend(e)
        return e, m

    rows = notify.load(base, day)
    car_times = src_data.tesla_connect_times(rows)
    walk_evs, _ = run("步数", collect.walks, base, day)
    run("位置", collect.location, base, day, walk_evs, car_times)
    run("手机", collect.usage, base, day)
    sp_evs, _ = run("录音", collect.speech, base, day)
    run("对话", collect.conversations, base, day, sp_evs)
    tel_evs, _ = run("通话短信", collect.calls_sms, base, day)
    run("照片", collect.photos, base, day)
    wx_evs, wx_meta = run("微信", lambda b, d: collect.wechat(d), base, day)
    run("外部", lambda b, d: collect.inbox(d), base, day)
    # 通知：纯规则分类（notify.classify）再转事件
    run("通知", lambda b, d: notify.events(b, d, rows, {}, any(e["kind"] == "sms" for e in tel_evs)), base, day)
    if "steps" not in summary:
        t = collect.steps_total(base, day)
        if t is not None:
            summary["steps"] = t
    events = core.finalize(evs)
    links = link.build(events)
    gaps, cutoff = coverage.compute(base, day, summary.get("wechat_latest", ""))
    prev = core.load_json(core.events_path(day))
    if narrate == "skel":
        skel = skel or {}
        nar = skel_narr.from_files(day, events, gaps, skel.get("mode") or "night", skel.get("cutoff"), skel.get("edit"))
    elif skel_narr.is_skel(prev):
        nar = skel_narr.from_prev(day, prev, events, gaps)
        core.log(f"{day} 的叙述来自{prev['narrated_by']}，沿用（编号重新映射到现在的事件）")
    else:
        nar = narr.narrate(day, events, links, summary, gaps, prev)
    extra = nar.pop("extra", {})
    ids = {(l["a"], l["b"], l["rel"]) for l in links}
    for l in nar.pop("links"):
        if (l["a"], l["b"], l.get("rel")) not in ids:
            links.append(l)
    for c in nar["core"]:  # 核心事件涉及的事件抬成「当天核心」
        for i in c.get("ids", []):
            for e in events:
                if e["id"] == i and c.get("imp", 2) >= 3:
                    e["imp"] = max(e["imp"], 3)
    for k in ("rep_decisions", "rep_todos", "notify_todos"):     # 已合进 decisions/todos，不在 summary 里重复存
        summary.pop(k, None)
    untimed = summary.pop("wechat_untimed", [])
    summary.pop("wechat_latest", None)
    summary.pop("notif_counts", None)
    line_gaps = {k: v for k, v in coverage.line_gaps(day, cutoff).items() if v}      # 电脑线、眼镜交的覆盖说明（叙述只看位置/手机/录音/对话的缺口，所以在叙述之后才合进来）
    data = {"version": 1, "day": day, "phone": phone, "generated": dt.datetime.now().isoformat(timespec="seconds"),
            "lanes": core.LANES, "summary": summary, "sources": sources, "events": events, "links": links,
            "decisions": nar.get("decisions", []), "todos": nar.get("todos", []), "story": nar["story"], "core": nar["core"], "hours": nar["hours"], "hours_nodata": nar.get("hours_nodata", []),
            "narrated_by": nar["by"], "narrated_at": nar.get("narrated_at"), "gaps": {**gaps, **line_gaps}, "cutoff": cutoff, "untimed": untimed}
    data.update(extra)      # 骨架叙述另存 questions、people、misc、skel（来源、模式、截止、原始成稿和编号映射）
    core.save_json(out_path or core.events_path(day), data)
    core.log(f"时间线 {day}：{len(events)} 件事，{len(links)} 条联系，决定 {len(nar.get('decisions', []))}、待办 {len(nar.get('todos', []))}、核心 {len(nar['core'])} 件（{nar['by']}）→ {out_path or core.events_path(day)}")
    return data
