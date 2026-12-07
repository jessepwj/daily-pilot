#!/usr/bin/env python3
"""电脑线·覆盖说明：拿到了哪些时段、哪些没拿到和为什么。骨架据此把没拿到的时段画灰。

写到 <硬盘>/个人记录/电脑/覆盖/日期.json。
  covered   拿到了的（来源、范围、完整度）
  gaps      没拿到的时段（from/to 是 HH:MM，what 是什么没拿到，why 是原因，evidence 是有没有弱证据可以参考）
  quiet     拿到了、但那段时间电脑上没有活动（不是缺口）
  sources   每个来源的状态和条数
  summary   线内摘要有没有出、几个工作段、花了多少（cost_usd = 本次运行 claude -p 花费合计，cost_parts 分项，口径和 run.log 一致）
"""
import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import plat  # noqa: E402
import understand as U  # noqa: E402

QUIET_MIN = 30   # 前台软件连续空白超过这么久，记为「电脑上没活动」


def hm(ep):
    return dt.datetime.fromtimestamp(ep).strftime("%H:%M")


def _mins(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _hm_of(mins):
    return "24:00" if mins >= 1440 else f"{mins // 60:02d}:{mins % 60:02d}"


def fa_spans_legacy_sampler(man):
    """旧原料没记 knowledgeC 状态：前台软件全靠采样器的当作退回（旧的 10-16）。"""
    return [sp for sp in lib.appusage_spans(man) if sp["source"] == "sampler"] if man.get("appusage_source") == "sampler" else []


def appusage_gaps(spans, presence_gaps, start, covered_to):
    """前台软件没被任何来源覆盖到的时段（分钟精度，≥2 分钟才记）。
    knowledgeC 的段整段算覆盖；采样器的段要扣掉采样中断（presence 缺口）。"""
    end_m = _mins(covered_to)
    cov = []
    for sp in spans:
        a, b = _mins(sp["from"]), min(_mins(sp["to"]), end_m)
        if b <= a:
            continue
        pieces = [(a, b)]
        if sp["source"] == "sampler":
            for g in presence_gaps:
                ga, gb = (g["s"] - start) / 60, (g["e"] - start) / 60
                if gb - ga >= 3:
                    pieces = [q for (x, y) in pieces for q in ((x, min(y, ga)), (max(x, gb), y)) if q[1] > q[0]]
        cov += pieces
    cov.sort()
    out, cur = [], 0
    for a, b in cov + [(end_m, end_m)]:
        if a - cur >= 2:
            out.append((int(cur), int(round(a))))
        cur = max(cur, b)
    return out


def chat_completeness(cl_st, cx_st):
    """本人的话这一项拿到多少：能读的来源（开着且在）都读成了 = full；没有一个能读的 = none；有的读失败 = partial。没装的来源不算缺。"""
    usable = [x for x in (cl_st, cx_st) if x == "ok"]
    broken = [x for x in (cl_st, cx_st) if x == "error"]
    if not usable:
        return "none"
    return "partial" if broken else "full"


def build(day, until, rawdir, workdir, summary_path=None):
    start, end = lib.window(day, until)
    raw = U.load_raw(rawdir)
    man = raw["manifest"]
    now = dt.datetime.now().timestamp()
    eff_end = min(end, now)
    covered_to = until or ("24:00" if lib.window(day)[1] <= now else hm(eff_end))
    ps = man.get("presence_sampler", {})
    gaps, quiet = [], []
    # 键鼠闲置/锁屏：采样器开始前没有
    if not ps.get("samples"):
        gaps.append({"from": "00:00", "to": covered_to, "what": "键鼠闲置、锁屏（在不在电脑前）",
                     "why": ("这个系统还没有采样器，只能从会话时间推断" if plat.current() not in ("mac", "win") else "采样器每分钟记一次；这一天没有采样（采样器还没装、没在跑，或那天电脑没开）"), "evidence": ("前台软件区间（系统记录）和" if plat.is_mac() else "") + "本人发话时刻，只能推断"})
    else:
        first = dt.datetime.fromisoformat(ps["first"]).timestamp()
        if first - start > 120:
            gaps.append({"from": "00:00", "to": hm(first), "what": "键鼠闲置、锁屏", "why": "采样器 " + hm(first) + " 才开始记", "evidence": "前台软件区间"})
        for g in raw["presence"].get("gaps", []):
            if g["e"] - g["s"] >= 180:
                gaps.append({"from": hm(g["s"]), "to": hm(g["e"]), "what": "键鼠闲置、锁屏", "why": "这段没有采到样（电脑睡眠/关机/采样程序没跑）", "evidence": None})
    # 前台软件：按实际来源写；没被任何来源覆盖到的时段进 gaps
    fa_spans = [{**sp, "to": _hm_of(min(_mins(sp["to"]), _mins(covered_to)))} for sp in lib.appusage_spans(man) if _mins(sp["from"]) < _mins(covered_to)]
    fa_text = lib.appusage_text(man, fa_spans)
    for a, b in appusage_gaps(fa_spans, raw["presence"].get("gaps", []), start, covered_to):
        if not plat.is_mac():
            why = "前台软件只有采样器这一个来源，这段没有采到样（电脑睡眠/关机/采样程序没跑）" if fa_spans else "前台软件只靠采样器，这一天没有采样"
        elif not fa_spans:
            why = "前台软件两个来源（系统 knowledgeC、采样器）都没读到"
        elif a == 0 and fa_spans[0]["source"] == "sampler":
            why = "这段前台软件只能靠采样器，采样器 " + fa_spans[0]["from"] + " 才开始记；系统 knowledgeC 在定时任务里读不了、这天也没有缓存"
        else:
            why = "这段没有采到样（电脑睡眠/关机/采样程序没跑）"
        gaps.append({"from": _hm_of(a), "to": _hm_of(b), "what": "前台软件区间", "why": why, "evidence": None})
    # 电脑上没活动的时段（前台软件空白 ≥ 30 分钟）
    ub = raw["presence"].get("usage_blocks", [])
    prev = start
    for b in ub + [{"s": eff_end, "e": eff_end}]:
        if b["s"] - prev >= QUIET_MIN * 60:
            quiet.append({"from": hm(prev), "to": hm(b["s"]), "what": "没有软件在前台被用（人不在或在做别的）"})
        prev = max(prev, b["e"])
    c = man["counts"]
    ego = c.get("ego_visits", {})
    err = man.get("errors") or {}
    kc = man.get("appusage_knowledgeC") or {}
    degraded = kc.get("status") in ("denied_sampler", "cache", "denied", "missing") or (not kc and bool(fa_spans_legacy_sampler(man)))

    sc = man.get("sources") or {}      # 旧原料没有 sources：当作都开着、都在

    def st(*names):   # 来源读失败时不能写 ok
        return "error" if any(n in err for n in names) else "ok"

    def src_state(key, *err_names):
        """某个来源的状态：off（配置里没开）/ absent（开了但这台电脑上没有）/ error（读失败）/ ok。"""
        d = sc.get(key) or {}
        if d.get("enabled") is False:
            return "off"
        if any(n in err for n in err_names):
            return "error"
        return "absent" if d.get("available") is False else "ok"
    cl_st, cx_st, br_st = src_state("claude", "claude"), src_state("codex", "codex", "codex_rollout_check"), src_state("browser", "ego")
    cx_via = (sc.get("codex") or {}).get("via")
    brs = (sc.get("browser") or {}).get("browsers") or ego.get("browsers") or []
    sources = {
        "claude_human": {"status": cl_st, "count": sum(c["human"].get("claude", {}).values()), "kinds": c["human"].get("claude", {}),
                         "unmatched_enqueue": len(raw["checks"].get("claude_unmatched_enqueue", [])),
                         "note": "user 行(origin=human) + queued_command + enqueue 查漏；排队发的话单独取"},
        "codex_human": {"status": cx_st, "count": sum(c["human"].get("codex", {}).values()), "kinds": c["human"].get("codex", {}),
                        "rollout_check": raw["checks"].get("codex_crosscheck", {}).get("rollout_user_messages"),
                        "missing_in_db": len(raw["checks"].get("codex_crosscheck", {}).get("missing_in_db", [])),
                        "via": cx_via,
                        "note": ("Codex 数据库读不了（" + str((sc.get("codex") or {}).get("db_error")) + "），退回直接解析 rollout 文件：回复取每句话之后最后一条 AI 消息，7 天前被压缩的 rollout 读不了" if cx_via == "rollout" else
                                 "thread_history 数据库的 userMessage；rollout 原文交叉核对；7 天前的 rollout 已压缩，仅数据库")},
        "ai_replies": {"status": "absent" if cl_st in ("off", "absent") and cx_st in ("off", "absent") else st("claude", "codex"), "count": c["replies"]},
        "background_replies": {"status": "ok", "count": c.get("bg_replies"), "pending_questions": c.get("pending_questions"),
                               "script_calls_excluded": c.get("script_calls"),
                               "note": "心跳/定时/会话间/任务通知引出的 AI 回复，只用来挑后台里要本人处理的事；脚本或手工起的一次性 claude -p（无标题的 sdk 会话，cwd 在临时目录或没调过工具）不算，它们的触发仍在 machine.jsonl（script_call=true）"},
        "machine_triggers": {"status": "ok", "count": c["machine"], "note": "心跳/定时/会话间/任务通知，只记时间和标签"},
        "ego_history": {"status": br_st if br_st != "ok" or ego.get("visits") is not None else "missing", "visits": ego.get("visits"), "human": ego.get("human"), "ai": ego.get("ai"),
                        "unknown": ego.get("unknown"), "browsers": brs,
                        "note": ("浏览历史没开（pc.sources.browser），没读" if br_st == "off" else
                                 "只存标题和域名；ai_window_detect 里的浏览器的本人/AI 窗口按窗口号 + FROM_API 标志推断，其余浏览器都算本人" + (
                                     "；没找到历史库：" + "、".join(b["name"] for b in brs if not b.get("found")) if any(not b.get("found") for b in brs) else ""))},
        "presence": {"status": "ok" if ps.get("samples") else "missing", "samples": c["presence_samples"], "first": ps.get("first"), "last": ps.get("last"),
                     "platform": man.get("platform", "mac"), "lock_spans": len(raw["presence"].get("lock_spans") or []),
                     "capabilities": man.get("capabilities"), "limits": plat.LIMITS.get(man.get("platform", "mac"), [])},
        "app_usage": {"status": "ok" if c["appusage_rows"] else "missing", "rows": c["appusage_rows"], "source": fa_text,
                      "spans": fa_spans, "knowledgeC_status": kc.get("status", "unknown"), "degraded": degraded,
                      "note": (f"{plat.LABELS.get(man.get('platform', 'mac'))} 没有 knowledgeC，前台软件只来自采样器每分钟一次的记录（只看到最前面的软件，键鼠闲置 ≥10 分钟和锁屏的分钟已扣掉，一分钟内的来回切换看不到）"
                               if kc.get("status") == "n/a" else
                               "knowledgeC 读不了，前台软件退回" + ("本机缓存和" if kc.get("status") == "cache" else "") + "采样器（只看到最前面的软件，键鼠闲置 ≥10 分钟和锁屏的分钟已扣掉，比 knowledgeC 粗）；"
                               "多半是运行定时任务的 python 没有完全磁盘访问（换了 python 路径要重新给权限）。" if degraded else
                               "knowledgeC 系统精确记录为主；最后一段还没落盘时用采样器补；来源和时段按采集时实际读到的写") +
                      ("；刷新过：" + man["appusage_refreshed"]["why"] if man.get("appusage_refreshed") else "")},
        "vault_changes": {**c["vault"], "status": "off" if (sc.get("vault") or {}).get("enabled") is False else st("vault"),
                          **({"note": "知识库变化是可选功能，没开（features.vault_digest + paths.vault）"} if (sc.get("vault") or {}).get("enabled") is False else {})},
    }
    for name, msg in (man.get("errors") or {}).items():   # 哪个来源读失败，直接说
        gaps.append({"from": "00:00", "to": covered_to, "what": f"来源「{name}」", "why": "读取失败：" + msg[:160], "evidence": None})
    summ = {"status": "missing"}
    if summary_path and os.path.exists(summary_path):
        segs = os.path.join(workdir, "segments.json")
        n = len(json.load(open(segs, encoding="utf-8"))["segments"]) if os.path.exists(segs) else None
        cost = U.run_cost(workdir)   # 和 run.log 里「理解」的 cost 同一个口径
        summ = {"status": "ok", "path": f"电脑/摘要/{day}.md", "segments": n, "cost_usd": cost["total"],
                "cost_parts": {k: v for k, v in cost.items() if k != "total"}, "cost_note": U.COST_NOTE}
        vp = os.path.join(workdir, "verify.json")
        if os.path.exists(vp):
            v = json.load(open(vp, encoding="utf-8"))
            summ["quote_check"] = {"checked": v["checked"], "mismatch": v["bad"], "repaired": v.get("repaired", 0),
                                   "note": "摘要里带消息编号的原话引文与原料逐条核对；模型改了字的先自动换回原文逐字（repaired）；仍对不上的在引文后标了【引文未核上】，用到时回原文"}
        wp = os.path.join(workdir, "wait.json")
        if os.path.exists(wp):
            summ["background_waiting_items"] = len(json.load(open(wp, encoding="utf-8")))
        st = os.path.join(workdir, "write.results.json")
        if os.path.exists(st):
            res = json.load(open(st, encoding="utf-8"))
            summ["segments_failed"] = [r["id"] for r in res if not r.get("ok")]
    cov_errors = [f"来源「{k}」读取失败：{str(v)[:80]}" for k, v in err.items()]
    if summ.get("segments_failed"):
        cov_errors.append(f"摘要有 {len(summ['segments_failed'])} 段没写成")
    return {
        "line": "电脑", "date": day, "version": "pcline-coverage-1", "generated_at": lib.iso(now),
        # 和微信线一样有顶层 status / errors：整理的 run_understand.line_status 只认这两个键判「交了但不全」（2026-12-07 补：以前这里没有，来源读失败也不会被报）。
        # 键鼠闲置、电脑睡眠这类 gaps 不算（电脑本来就会睡），只有来源读失败、摘要有段没写成才算 partial。
        "status": "partial" if cov_errors else "complete", "errors": cov_errors,
        "window": {"from": lib.iso(start), "to": lib.iso(end), "covered_to": covered_to, "until": until},
        "covered": [
            {"from": "00:00", "to": covered_to, "what": "本人发给 AI 的话（Claude Code + Codex）、AI 每轮最后回复",
             "completeness": chat_completeness(cl_st, cx_st), **({"missing": sorted({"claude", "codex"} & set(err))} if {"claude", "codex"} & set(err) else {})},
            *([{"from": "00:00", "to": covered_to, "what": "浏览历史（标题+域名）", "completeness": "full" if br_st == "ok" else "none"}] if br_st != "off" else []),
            *([{"from": sp["from"], "to": sp["to"], "what": "前台软件区间（" + lib.APPUSAGE_LABEL[sp["source"]] + "）", "completeness": "full", "source": sp["source"],
                **({"granularity": "每分钟一次采样"} if sp["source"] == "sampler" else {})} for sp in fa_spans]
              or [{"from": "00:00", "to": covered_to, "what": "前台软件区间（没有读到）", "completeness": "none"}]),
            *([{"from": "00:00", "to": covered_to, "what": "知识库当天变化（log.md、git 提交、未提交改动）", "completeness": "none" if "vault" in err else "full"}]
              if sources["vault_changes"]["status"] != "off" else []),
        ],
        "gaps": gaps, "quiet": quiet, "sources": sources, "summary": summ,
        "notes": ["工作段和每一波的起止时间由脚本按本人发话切（同会话隔 30 分钟断开），模型只写内容；清单里本人的每句话不单列，在原料 human.jsonl",
                  *(["浏览历史里 ai_window_detect 的浏览器的窗口分类是推断，AI 窗口的标题不进摘要正文",
                     "浏览器历史库每个网址只存最新的页面标题（同一网址标题后来变了，早先的访问也会显示新标题）",
                     "浏览记录原件留 15 天；本人的话和 AI 回复长期留"] if br_st != "off" else ["没有读浏览历史（pc.sources.browser 没开）；本人的话和 AI 回复长期留"]),
                  *[f"{k}：{ {'off': '配置里关着', 'absent': '这台电脑上没找到（没装或没用过），不算缺口'}[v] }" for k, v in (("Claude Code 会话", cl_st), ("Codex 会话", cx_st)) if v in ("off", "absent")],
                  *plat.LIMITS.get(man.get("platform", "mac"), [])],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day")
    ap.add_argument("--until")
    ap.add_argument("--raw")
    ap.add_argument("--out")
    ap.add_argument("--summary")
    a = ap.parse_args()
    rawdir = a.raw or os.path.join(lib.PC_BASE, "原料", a.day)
    summ = a.summary or os.path.join(lib.PC_BASE, "摘要", a.day + ".md")
    cov = build(a.day, a.until, rawdir, os.path.join(U.WORK, a.day), summ)
    out = a.out or os.path.join(lib.PC_BASE, "覆盖", a.day + ".json")
    lib.write_json(out, cov)
    print(out, f"gaps={len(cov['gaps'])} quiet={len(cov['quiet'])} summary={cov['summary']['status']}")


if __name__ == "__main__":
    main()
