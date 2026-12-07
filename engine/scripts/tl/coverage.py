"""coverage：每个来源在一天里「拿到了数据」的时段，补集就是缺口（灰色）。
缺口 ≠ 没发生事：录音还没拉取或还没转写、定位没点、微信账本没整理，这些时段什么都不能说，视图画成灰色，叙述也不许据此写「没动静」。
返回 {泳道: [{"s","e","why"}]}。今天只算到现在，过去的日子算到 24 点。
电脑线、眼镜（泳道「画面」）两条线交的覆盖说明（电脑/覆盖、眼镜/覆盖）由 line_gaps 另算，不在 compute 里（compute 的结果还给理解骨架的材料用，那边不该多出这两条线的缺口）；
build.py 存进事件文件时合进去，view.render_day 出页面时按现有覆盖说明刷新（事件文件不用重建）。缺口多两个可选字段：kind（rule = 按规矩不拍，part = 这条线有一部分来源没拿到；没有 = 没拿到数据）、what。"""
import datetime as dt
import glob
import json
import os
import re
import time

import photo_cadence
from . import core, sources
from .core import hhmm

MIN_GAP = {"位置": 30 * 60, "手机": 20 * 60, "录音": 20 * 60, "对话": 20 * 60, "通话短信": 20 * 60, "通知": 90 * 60, "活动": 60 * 60, "微信": 20 * 60, "电脑": 20 * 60, "画面": 20 * 60}


def _union(iv):
    out = []
    for s, e in sorted(i for i in iv if i[1] > i[0]):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def _complement(iv, lo, hi):
    gaps, cur = [], lo
    for s, e in _union([[max(s, lo), min(e, hi)] for s, e in iv]):
        if s > cur:
            gaps.append([cur, s])
        cur = max(cur, e)
    if cur < hi:
        gaps.append([cur, hi])
    return gaps


def compute(base, day, last_wechat_day=""):
    d0 = core.day0(day)
    today = dt.date.today().isoformat()
    cutoff = min(86400, int(time.time() - d0)) if day == today else 86400
    if cutoff <= 0:
        return {}, cutoff
    sod = lambda ts: ts - d0
    cov, why = {}, {}

    # 位置：定位点（老来源 GPSLogger CSV 加手机 App 的定位，sources.py 合并），相邻点间隔 ≤ 25 分钟算连着；最后一个点之后到现在是「还没拉取到」
    pts = [p["t"] for p in sources.load_location(base, day)]
    pts.sort()
    iv = []
    for a, b in zip(pts, pts[1:]):
        if b - a <= 25 * 60:
            iv.append([sod(a), sod(b)])
    if pts:
        iv.append([sod(pts[0]) - 60, sod(pts[0]) + 60])
        iv.append([sod(pts[-1]) - 60, sod(pts[-1]) + 60])
    cov["位置"], why["位置"] = iv, "没有定位点（定位没开，或这段还没从手机拉到电脑）"

    # 手机使用：应用使用明细文件，今天算到最近一次拉取（文件修改时间）
    p = os.path.join(base, "usage", "events", f"{day}.csv")
    if os.path.exists(p):
        end = sod(os.path.getmtime(p)) if day == today else 86400
        cov["手机"] = [[0, end]]
    else:
        cov["手机"] = []
    why["手机"] = "应用使用明细还没从手机拉到电脑（最近一次拉取之后的时间）"

    # 录音：已转写的时段，来自 audio/.proc_state.json 里每个文件的起点加处理到第几秒
    iv = []
    st = core.load_json(os.path.join(base, "audio", ".proc_state.json"), {})
    for key, v in st.items():
        if "start" in v and "done_sec" in v:
            if v.get("pauses"):   # 全天录音被通话等打断时文件里没有那段：按录音机日志的暂停段扣掉（rec_clock.py）
                import rec_clock
                iv += [[sod(a), sod(b)] for a, b in rec_clock.clock_from_state(v).recorded(0, v["done_sec"])]
            else:
                iv.append([sod(v["start"]), sod(v["start"] + v["done_sec"])])
    cov["录音"], why["录音"] = iv, "录音还没拉取，或拉了还没转写（没处理的不当成「没人说话」）"

    # 对话：骨架整理到哪（对话泳道来自骨架成稿，见 collect.conversations；MiniMax 日报不再看）。成稿是中午那次只到 13:00，凌晨那次整天；
    # 没有成稿的日子整天都是缺口。已转写、又在骨架整理范围内的部分才算整理过
    wd = os.path.join(core.TL_ROOT, "理解", day)
    meta = core.load_json(os.path.join(wd, "05_meta.json"))
    if isinstance(meta, dict) and os.path.exists(os.path.join(wd, "05_成稿.json")):
        end = 86400
        m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(meta.get("cutoff") or "")) if meta.get("mode") == "noon" else None
        if m:
            end = int(m.group(1)) * 3600 + int(m.group(2)) * 60
        cov["对话"] = [[s, min(e, end)] for s, e in iv if s < end]
    else:
        cov["对话"] = []
    why["对话"] = "这段录音还没经骨架整理成对话（中午那次只整理到 13:00，凌晨那次整理整天；要等转写完）"

    # 通话短信：phone_extra 查过才有
    rawp = os.path.join(base, "extra", "raw", f"{day}.json")
    statp = os.path.join(base, "extra", f"{day}.json")
    q = rawp if os.path.exists(rawp) else (statp if os.path.exists(statp) else None)
    cov["通话短信"] = [[0, sod(os.path.getmtime(q)) if day == today else 86400]] if q else []
    why["通话短信"] = "还没查这天的通话和短信（每天 04:30 日报时查）"

    # 通知：每小时采集的记录；没有记录的日子整天都是缺口。每次采集能看到通知栏里还在的，所以采集之间不超过 150 分钟的算连着
    runs = []
    for rp in (sorted(glob.glob(os.path.join(base, "notifications", ".runs*.jsonl"))) if sources.mode() != "app" else []):   # PHONE_SOURCES=app 时不看老采集的记录
        for ln in open(rp, encoding="utf-8"):
            try:
                runs.append(json.loads(ln)["t"])
            except (ValueError, KeyError):
                pass
    runs.sort()
    iv = []
    for a, b in zip(runs, runs[1:]):
        if b - a <= 150 * 60:
            iv.append([sod(a), sod(b)])
    if runs:
        iv.append([sod(runs[-1]) - 60, sod(runs[-1]) + 60]) if d0 <= runs[-1] < d0 + 86400 else None
    for a, b in sources.notif_cover(base, day):      # 手机 App 的通知监听在工作的时段（10-15 16:09 起，一直在听，不是每小时看一次）
        iv.append([sod(a), sod(b)])
    cov["通知"], why["通知"] = iv, "这段时间没有通知记录（老办法每小时读一次通知栏，10-14 中午开始；手机 App 的通知监听 10-15 16:09 开始，要等每小时拉取到电脑）"

    # 活动（步数）：计步服务读到的
    bp = os.path.join(base, "steps", "bouts", f"{day}.json")
    b = core.load_json(bp)
    if b:
        rd = b.get("read")
        end = 86400 if day != today else (sod(dt.datetime.fromisoformat(rd).timestamp()) if rd else 0)
        cov["活动"] = [[0, end]]
    else:
        cov["活动"] = []
    why["活动"] = "没有计步服务的数据（这个读法 10-14 才开始）"

    # 微信：微信线交了这天就按它的覆盖说明（covered 是当天秒数区间）；没交过的老日子看知识库账本有没有整理到这天
    from .collect import wechat_line_cov
    wcov = wechat_line_cov(day)
    if wcov:
        cov["微信"] = [list(x) for x in (wcov.get("covered") or [])]
        rs = [str(x.get("reason") or "") if isinstance(x, dict) else str(x) for x in (wcov.get("gaps") or wcov.get("notes") or [])]      # gaps 是 {s, e, reason}，只取原因
        why["微信"] = "微信线这段没交（" + ("；".join(dict.fromkeys(r for r in rs if r)) or "可能还没到交付时间，或电脑端微信不在线") + "）"
    else:
        cov["微信"] = [[0, 86400]] if last_wechat_day and last_wechat_day >= day else []
        why["微信"] = f"微信线还没交这天，微信账本里也没有（账本最新到 {last_wechat_day or '无'}）"

    gaps = {}
    for lane, iv in cov.items():
        gl = [{"s": int(s), "e": int(e), "why": why[lane]} for s, e in _complement(iv, 0, cutoff) if e - s >= MIN_GAP.get(lane, 1200)]
        if gl:
            gaps[lane] = gl
    return gaps, cutoff


def hour_gap_note(gaps, hour):
    """某小时缺哪些来源（该来源在这一小时里超过一半没数据），给叙述用。只看位置、手机、录音、对话。"""
    lo, hi = hour * 3600, hour * 3600 + 3600
    miss = []
    for lane in ("位置", "手机", "录音", "对话"):
        tot = sum(max(0, min(g["e"], hi) - max(g["s"], lo)) for g in gaps.get(lane, []))
        if tot >= 1800:
            miss.append(lane)
    return miss



# ---------------------------------------------------------------- 电脑线、眼镜：各线交的覆盖说明
PC_LINE_FROM = "2026-10-14"        # 电脑线第一份覆盖说明的日子；之前的日子没有这条线，不画灰
GLASS_LINE_FROM = "2026-10-15"     # 眼镜（手机 App 记的拍照状态）第一份覆盖说明的日子
LINE_LANES = ("电脑", "画面")      # 眼镜照片在「画面」泳道


def line_cov(line, day):
    """某条线交的覆盖说明（<硬盘>/个人记录/<线>/覆盖/<日期>.json）；没有返回 None。"""
    return core.load_json(os.path.join(core.DISK, "个人记录", line, "覆盖", f"{day}.json")) or None


def _hms(s):
    """'HH:MM'（可以是 24:00）→ 当天秒数；认不出返回 None。"""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(s or ""))
    return min(86400, int(m.group(1)) * 3600 + int(m.group(2)) * 60) if m else None


def _span(c):
    """覆盖说明里 {from, to}（HH:MM）→ (起, 止) 秒；止是 00:00 且起不是 00:00 = 到午夜（24:00）；认不出或反了返回 None。"""
    a, b = _hms(c.get("from")), _hms(c.get("to"))
    if a is None or b is None:
        return None
    if b == 0 and a > 0:
        b = 86400
    return (a, b) if b > a else None


def _day_cutoff(day, cutoff=None):
    """和 compute 一样：今天只算到现在，过去的日子算到 24 点；给了 cutoff（事件文件里存的）就用它。"""
    if isinstance(cutoff, (int, float)) and not isinstance(cutoff, bool):
        return max(0, min(86400, int(cutoff)))
    return min(86400, int(time.time() - core.day0(day))) if day == dt.date.today().isoformat() else 86400


def _minus(iv, cut):
    """区间 iv 去掉 cut 里的部分。"""
    out = [list(x) for x in iv]
    for cs, ce in _union(cut):
        nxt = []
        for s, e in out:
            if ce <= s or cs >= e:
                nxt.append([s, e])
                continue
            if cs > s:
                nxt.append([s, cs])
            if ce < e:
                nxt.append([ce, e])
        out = nxt
    return out


def _mk_gaps(items, lane, hi):
    """[(s, e, why, kind, what)] → 缺口列表：截到 [0, hi]，短于该泳道最短缺口的丢掉，紧挨着、原因和种类一样的并成一段。"""
    items = sorted((max(0, int(s)), min(hi, int(e)), w, k, wt) for s, e, w, k, wt in items)
    out = []
    for s, e, w, k, wt in items:
        if e <= s:
            continue
        if out and out[-1]["s"] <= s <= out[-1]["e"] and out[-1]["why"] == w and out[-1].get("kind", "") == k and out[-1].get("what", "") == wt:
            out[-1]["e"] = max(out[-1]["e"], e)
            continue
        g = {"s": s, "e": e, "why": w}
        if k:
            g["kind"] = k
        if wt:
            g["what"] = wt
        out.append(g)
    return [g for g in out if g["e"] - g["s"] >= MIN_GAP.get(lane, 1200)]


def pc_line_gaps(day, cutoff):
    """电脑泳道。电脑线的覆盖说明：covered 是拿到了的来源和范围（HH:MM），completeness 为 none 的那条不算拿到；
    covered 的并集以外就是没交（灰色，原因取 gaps 里和这段重叠的那几条的 why，原样不截断；午间那次只交到 12:30 的写明）；
    gaps 是某个来源没拿到（比如键鼠闲置的采样器还没装、知识库读取失败），这条线别的来源是有的，所以另画浅一点的「部分来源没拿到」（kind=part），不把整条泳道当没数据。
    这天没有覆盖说明（电脑线还没交）整天都灰。电脑线开始之前的日子返回 None（没有这条线，不下判断）。"""
    if day < PC_LINE_FROM:
        return None
    cov = line_cov("电脑", day)
    if not isinstance(cov, dict):
        return _mk_gaps([(0, cutoff, "电脑线还没交这天的数据（没交的时段，电脑上的事什么都不能说）", "", "")], "电脑", cutoff)
    got = []
    for c in cov.get("covered") or []:
        if not isinstance(c, dict) or str(c.get("completeness") or "") == "none":
            continue
        sp = _span(c)
        if sp:
            got.append(list(sp))
    subs = []
    for g in cov.get("gaps") or []:
        if not isinstance(g, dict):
            continue
        sp = _span(g)
        if sp:
            subs.append((sp[0], sp[1], str(g.get("why") or "").strip(), str(g.get("what") or "").strip()))
    ct = _hms((cov.get("window") or {}).get("covered_to"))
    lost = []
    for a, b in _complement(got, 0, cutoff):
        whys = [w for s, e, w, _ in subs if w and s < b and e > a]
        if ct is not None and ct < 86400 and a >= ct - 60:
            why = f"电脑线这次只交到 {core.hhmm(ct)}，之后的还没交（要等下一次整理）"
        elif whys:
            why = "；".join(dict.fromkeys(whys))
        else:
            why = "电脑线的覆盖说明里没有这段（没有哪个来源拿到）"
        lost.append((a, b, why, "", ""))
    part = [(s, e, w or "没拿到", "part", wt) for a, b, w, wt in subs for s, e in _minus([[a, b]], [[x[0], x[1]] for x in lost])]
    return _mk_gaps(lost + part, "电脑", cutoff)


def glass_line_gaps(day, cutoff):
    """眼镜（画面泳道）。覆盖说明的 periods：state shooting = 在拍（拿到了；在拍但超过 gap_over_s 秒（写覆盖说明那一方按拍照间隔表推的断开阈值，现 30 分钟）没收到照片的 photo_gaps 是设备没连上，灰色，原因写 reason 加 detail；旧文件里叫 gaps_over_25min、阈值固定 25 分钟）、
    not_shooting = 按规矩不拍（夜间窗口外、在家、手动暂停、开关关闭：kind=rule，原因取 reason）、unknown = 手机端没记录（没拿到，原因取 reason）；
    periods 没盖到的（比如今天手机还没交后面的）也是没拿到。眼镜开始之前的日子返回 None。"""
    if day < GLASS_LINE_FROM:
        return None
    cov = line_cov("眼镜", day)
    if not isinstance(cov, dict):
        return _mk_gaps([(0, cutoff, "手机端还没交这天眼镜的拍照记录（没有覆盖说明）", "", "")], "画面", cutoff)
    items, spans = [], []
    for p in cov.get("periods") or []:
        if not isinstance(p, dict) or not all(isinstance(p.get(k), (int, float)) for k in ("s", "e")) or p["e"] <= p["s"]:
            continue
        s, e, st, reason = p["s"], p["e"], str(p.get("state") or ""), str(p.get("reason") or "").strip()
        spans.append([s, e])
        if st == "shooting":
            detail = "；".join(str(x) for x in (p.get("detail") or []) if x)
            gaps_list, over_s = p.get("photo_gaps"), p.get("gap_over_s")
            if gaps_list is None:        # 旧文件：键叫 gaps_over_25min，阈值当时固定 25 分钟
                gaps_list, over_s = p.get("gaps_over_25min"), over_s or 25 * 60
            if not isinstance(over_s, (int, float)) or over_s <= 0:
                over_s = photo_cadence.GAP_SEC
            for g in gaps_list or []:
                if isinstance(g, dict) and isinstance(g.get("s"), (int, float)) and isinstance(g.get("e"), (int, float)):
                    items.append((g["s"], g["e"], (reason or "在拍") + f"，但这段超过 {photo_cadence.minutes_text(over_s)}没收到照片" + (f"。这个在拍的时段里记到：{detail}" if detail else ""), "", ""))
        elif st == "not_shooting":
            items.append((s, e, reason or "按规矩不拍", "rule", ""))
        else:
            items.append((s, e, reason or "手机端没有这段的记录", "", ""))
    last = max((e for _, e in spans), default=0)
    for a, b in _complement(spans, 0, cutoff):
        items.append((a, b, f"手机端的眼镜拍照记录只到 {core.hhmm(last)}，之后的还没交来" if a >= last and last else "覆盖说明里没有这段", "", ""))
    return _mk_gaps(items, "画面", cutoff)


def line_gaps(day, cutoff=None):
    """{泳道: 缺口列表}：只含有覆盖说明可依据的泳道（电脑、画面）；那条线这天没有缺口就是空列表（调用方据此清掉旧的）。出任何错都当没有，不影响出页面。"""
    cut = _day_cutoff(day, cutoff)
    out = {}
    if cut <= 0:
        return out
    for lane, fn in (("电脑", pc_line_gaps), ("画面", glass_line_gaps)):
        try:
            gl = fn(day, cut)
        except Exception as e:  # noqa: BLE001
            core.log(f"{lane} 的线覆盖说明读不了（{type(e).__name__}: {e}），这条泳道不画线缺口")
            continue
        if gl is not None:
            out[lane] = gl
    return out
