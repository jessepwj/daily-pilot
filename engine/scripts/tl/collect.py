"""collect：各来源 → 事件。每个采集器 (base, day) → 事件列表，彼此独立，哪个没数据就返回空，不影响别的。
加新来源：在这里写一个返回事件列表的函数，登记到 COLLECTORS；不想改代码的外部来源（电脑监控等）往
<外接硬盘>/个人记录/时间线/inbox/<来源>/<日期>.jsonl 每行写一个事件（字段同 core.py），build 时自动并进来。"""
import copy
import csv
import datetime as dt
import glob
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request

from . import core, sources
from .core import mk, sod, hhmm
from . import profile
from .apps import APP_CAT, SYSTEM_PKGS, app_cat, app_name


# ---------------------------------------------------------------- 位置
def _dist_m(a, b):
    k = math.pi / 180
    x = (b[1] - a[1]) * k * math.cos((a[0] + b[0]) / 2 * k)
    return math.hypot(x, (b[0] - a[0]) * k) * 6371000


def _place_name(base, lat, lon, cache):
    key = f"{lat:.3f},{lon:.3f}"
    names = core.load_json(os.path.join(base, "location", "place_names.json"), {})
    if key in names:
        return names[key]
    if key not in cache:
        url = "https://nominatim.openstreetmap.org/reverse?" + urllib.parse.urlencode(
            {"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 17, "accept-language": "zh-CN"})
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rizhi-personal-record/1.0 (self-hosted)"})
            d = json.loads(urllib.request.urlopen(req, timeout=20).read())
            a = d.get("address", {})
            parts = [a.get(k) for k in ("city", "district", "suburb", "road") if a.get(k)]
            cache[key] = (d.get("name") + "，" if d.get("name") else "") + "".join(dict.fromkeys(parts))
            time.sleep(1.1)  # Nominatim 要求每秒最多 1 次
        except Exception as e:
            return f"{key}（反查失败：{type(e).__name__}）"
    return cache[key]


def location_stays(base, day):
    """停留：相邻点离当前停留中心 200 米内、持续 10 分钟以上；中间的算在路上。和日报用同一套规则、同一份地名缓存。"""
    pts = sources.location_points(base, day)      # 老来源 CSV 和手机 App 的定位点合并去重，缺哪个都行
    if not pts:
        return [], 0
    groups = []
    for t, la, lo in sorted(pts):
        g = groups[-1] if groups else None
        if g and _dist_m((g["lat"], g["lon"]), (la, lo)) <= 200:
            g["end"], g["n"] = t, g["n"] + 1
            g["lat"] += (la - g["lat"]) / g["n"]
            g["lon"] += (lo - g["lon"]) / g["n"]
        else:
            groups.append({"start": t, "end": t, "lat": la, "lon": lo, "n": 1})
    cache_path = os.path.join(base, "location", "places.json")
    cache = core.load_json(cache_path, {})
    cache_before = copy.deepcopy(cache)
    out = []
    for g in groups:
        if g["end"] - g["start"] < 600 and len(groups) > 1:
            continue
        g["name"] = _place_name(base, g["lat"], g["lon"], cache)
        out.append(g)
    if cache != cache_before:       # 地名缓存内容没变就不写（原来每次重建时间线都重写，试运行也碰手机目录里的这个文件）
        core.save_json(cache_path, cache, indent=1)
    return out, len(pts)


def _short(name):
    return name.split("，")[0] if name else "未知地点"


def _walk_steps(walks, a, b):
    """[a, b]（距 0 点秒数）内的步数，按每段走路和窗口重叠的比例摊。"""
    tot = 0.0
    for w in walks or []:
        ov = min(w["e"], b) - max(w["s"], a)
        if ov > 0:
            tot += w["meta"].get("steps", 0) * (ov / max(w["e"] - w["s"], 1))
    return round(tot)


def _move_mode(kmh, dist, steps, have_steps, rule, car):
    """出行方式。步数和位移对着看：走路约 0.65 米一步，步数走得出的距离占位移的比例高就是在走，低就是被车带着走。
    优先级：本人定的固定路线 > 特斯拉已连接 > 步数对位移 > 只看速度。返回 (方式, 依据)。"""
    if rule:
        return rule, "本人说过这条路线是" + rule
    if car:
        return "开车", "路上特斯拉连上了手机钥匙"
    if have_steps:
        walked = steps * 0.65
        ratio = walked / dist if dist else 0
        if ratio >= 0.6:
            return ("跑步" if kmh >= 7 else "步行"), f"步数 {steps}，走得出的距离约占位移的 {min(ratio, 1):.0%}"
        if ratio < 0.3:
            return ("开车或乘车" if kmh >= 10 else "乘车或慢行"), f"位移 {dist / 1000:.1f} 公里，但步数只够走 {walked / 1000:.1f} 公里（{ratio:.0%}），多半是车带着走"
        return "步行加乘车", f"步数只够走位移的 {ratio:.0%}"
    if kmh < 6.5:
        return "步行", f"平均 {kmh:.0f} 公里/时，没有步数数据"
    return ("骑行或开车" if kmh < 20 else "开车或乘车"), f"平均 {kmh:.0f} 公里/时，没有步数数据"


def _via_places(pts, t0, t1, prof, skip):
    """路上经过、但没停够 10 分钟成不了停留的有名地点（送王姐到医院门口这种）：(t0, t1) 内落在地点半径里的点，
    至少 2 个点或前后跨 1 分钟才算。返回 [(名字, 开始, 结束)]，按时间排。"""
    out = []
    for pl in prof.get("places", []):
        if pl["name"] in skip:
            continue
        ts = [t for t, la, lo in pts if t0 < t < t1 and profile._dist((la, lo), (pl["lat"], pl["lon"])) <= pl.get("radius", 250)]
        if len(ts) >= 2 or (ts and ts[-1] - ts[0] >= 60):
            out.append((pl["name"], ts[0], ts[-1]))
    return sorted(out, key=lambda x: x[1])


def location(base, day, walks=None, car_times=()):
    stays, n = location_stays(base, day)
    prof = profile.load()
    pts = sorted(sources.location_points(base, day)) if stays else []
    evs, unnamed = [], []
    d0 = core.day0(day)
    for g in stays:
        pl = profile.match_place(g["lat"], g["lon"], prof)
        g["pl"] = pl
        if pl:
            title, place = pl["name"], f"{pl['name']}（{pl['detail']}）"
        else:
            title, place = _short(g["name"]), g["name"]
            if g["end"] - g["start"] >= 1800:
                unnamed.append({"lat": round(g["lat"], 5), "lon": round(g["lon"], 5), "guess": g["name"], "minutes": round((g["end"] - g["start"]) / 60)})
        evs.append(mk("位置", "stay", title, g["start"] - d0, g["end"] - d0, place=place, cat=pl["kind"] if pl else None,
                      detail=f"{place}；{g['n']} 个定位点，停了 {(g['end'] - g['start']) / 60:.0f} 分钟",
                      meta={"lat": round(g["lat"], 5), "lon": round(g["lon"], 5), "kind": pl["kind"] if pl else "", "named": bool(pl)}))
    # 两次停留之间：路上
    for a, b in zip(stays, stays[1:]):
        gap = b["start"] - a["end"]
        dist = _dist_m((a["lat"], a["lon"]), (b["lat"], b["lon"]))
        if gap < 180 or dist < 300:
            continue
        kmh = dist / 1000 / (gap / 3600)
        s0, s1 = a["end"] - d0, b["start"] - d0
        steps = _walk_steps(walks, s0, s1)
        car = any(a["end"] - 900 <= t <= b["start"] + 900 for t in car_times)
        ka = a["pl"]["kind"] if a.get("pl") else None
        kb = b["pl"]["kind"] if b.get("pl") else None
        rule = profile.route_mode(ka, kb, prof) if ka and kb else None
        mode, why = _move_mode(kmh, dist, steps, walks is not None and len(walks) > 0, rule, car)
        na, nb = (a["pl"]["name"] if a.get("pl") else _short(a["name"])), (b["pl"]["name"] if b.get("pl") else _short(b["name"]))
        via = _via_places(pts, a["end"], b["start"], prof, {na, nb})
        via_txt = "、".join(f"{v} {hhmm(t0 - d0)}–{hhmm(t1 - d0)}" for v, t0, t1 in via)
        evs.append(mk("位置", "move", f"{na}→{nb}" + (f"（途经 {via_txt}）" if via else "") + f"：{mode} {dist / 1000:.1f} 公里", s0, s1,
                      detail=f"从{na}到{nb}" + (f"，途经{via_txt}（停留不到 10 分钟）" if via else "") +
                             f"，直线 {dist / 1000:.1f} 公里，这一段共 {gap / 60:.0f} 分钟（含上车前、下车后），平均约 {kmh:.0f} 公里/时；"
                             f"途中走了约 {steps} 步。判断依据：{why}",
                      meta={"mode": mode, "km": round(dist / 1000, 2), "steps": steps, "from": na, "to": nb, "why": why,
                            "via": [{"name": v, "s": t0 - d0, "e": t1 - d0} for v, t0, t1 in via]}))
    return evs, {"gps_points": n, "places": len(stays), "unnamed_places": unnamed}


# ---------------------------------------------------------------- 手机使用
def usage(base, day):
    path = os.path.join(base, "usage", "events", f"{day}.csv")
    if not os.path.exists(path):
        return [], {}
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    d0 = core.day0(day)

    def tsec(r):
        return int(r["ms"]) / 1000 if r["ms"] else dt.datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").timestamp()

    rows.sort(key=tsec)
    sessions, screens = [], []
    cur, scr, unlocks, notif = None, None, 0, {}
    first_scr = next((r["type"] for r in rows if r["type"].startswith("SCREEN_")), None)
    if first_scr == "SCREEN_NON_INTERACTIVE":
        scr = d0

    def close(t):
        nonlocal cur
        if cur:
            sessions.append((cur[0], cur[1], min(t, cur[1] + 2 * 3600)))
            cur = None

    for r in rows:
        t, typ, pkg = tsec(r), r["type"], r["package"]
        if typ == "ACTIVITY_RESUMED":
            if not cur or cur[0] != pkg:
                close(t)
                cur = (pkg, t)
        elif typ in ("ACTIVITY_PAUSED", "ACTIVITY_STOPPED") and cur and cur[0] == pkg:
            close(t)
        elif typ == "SCREEN_NON_INTERACTIVE":
            close(t)
            if scr:
                screens.append((scr, t))
                scr = None
        elif typ == "SCREEN_INTERACTIVE":
            scr = scr or t
        elif typ == "KEYGUARD_HIDDEN":
            unlocks += 1
        elif typ == "NOTIFICATION_INTERRUPTION":
            notif[pkg] = notif.get(pkg, 0) + 1
    if rows:
        end = tsec(rows[-1])
        close(end)
        if scr:
            screens.append((scr, end))
    # 同一个应用相隔 90 秒内的合并成一段
    merged = []
    for pkg, s, e in sessions:
        if SYSTEM_PKGS.match(pkg) and pkg not in APP_CAT:
            continue
        if merged and merged[-1][0] == pkg and s - merged[-1][2] <= 90:
            merged[-1][2] = e
        else:
            merged.append([pkg, s, e])
    evs = []
    for pkg, s, e in merged:
        if e - s < 20:
            continue
        mins = (e - s) / 60
        evs.append(mk("手机", "app", app_name(pkg), s - d0, e - d0, cat=app_cat(pkg), imp=1 if e - s >= 60 else 0,
                      detail=f"{app_name(pkg)} {mins:.0f} 分钟" if mins >= 1 else f"{app_name(pkg)} {e - s:.0f} 秒", meta={"pkg": pkg}))
    for s, e in screens:
        if e - s >= 20:
            evs.append(mk("手机", "screen", "亮屏", s - d0, e - d0, imp=0, detail=f"亮屏 {(e - s) / 60:.0f} 分钟"))
    screen_sec = sum(e - s for s, e in screens)
    return evs, {"screen_min": round(screen_sec / 60), "unlocks": unlocks, "notif_counts": notif}


# ---------------------------------------------------------------- 录音
def _jsonl(path):
    rows = []
    for x in open(path, encoding="utf-8") if os.path.exists(path) else []:
        try:
            rows.append(json.loads(x))
        except ValueError:
            pass
    return rows


def speech(base, day):
    rows = _jsonl(os.path.join(base, "transcripts", f"{day}.jsonl"))
    d0 = core.day0(day)
    evs = []

    def cluster(items, gap):
        out = []
        for r in sorted(items, key=lambda r: r["t"]):
            if out and r["t"] - out[-1][-1]["end"] <= gap:
                out[-1].append(r)
            else:
                out.append([r])
        return out

    real = [r for r in rows if not r.get("drop") and not r.get("media")]
    amb = [r for r in rows if r.get("drop") or r.get("media")]
    for c in cluster(real, 150):
        s, e = c[0]["t"], max(r["end"] for r in c)
        me = sum(r["end"] - r["t"] for r in c if r.get("who") == "本人")
        other = sum(r["end"] - r["t"] for r in c if r.get("who") == "他人")
        tot = sum(r["end"] - r["t"] for r in c)
        srcs = sorted({r["src"] for r in c})
        kind = "通话录音" if any(x.startswith(("call", "app_call")) for x in srcs) else "身边录音"
        who_t = "通话录音" if kind == "通话录音" else ("本人说话（多半是语音输入或自言自语）" if me >= 0.7 * tot else ("身边有人说话（非本人声纹）" if other >= 0.5 * tot else "人声"))
        dur_t = f"{tot / 60:.0f} 分钟" if tot >= 60 else f"{tot:.0f} 秒"
        evs.append(mk("录音", "speech", f"{who_t} {dur_t}", s - d0, e - d0,
                      detail=f"{kind}，{len(c)} 句；本人 {me / 60:.1f} 分钟，他人 {other / 60:.1f} 分钟；逐句文字稿在 transcripts/{day}.md",
                      imp=1 if tot >= 60 else 0, meta={"me": round(me), "other": round(other), "total": round(tot), "src": srcs, "rows": len(c)}))
    for c in cluster(amb, 240):
        s, e = c[0]["t"], max(r["end"] for r in c)
        tot = sum(r["end"] - r["t"] for r in c)
        if tot < 30:
            continue
        evs.append(mk("录音", "ambient", f"外放或杂音 {tot / 60:.0f} 分钟", s - d0, e - d0, imp=0,
                      detail="录到的是视频、有声书、播报或杂音，已筛掉不进文字稿"))
    me_total = sum(r["end"] - r["t"] for r in real if r.get("who") == "本人")
    return evs, {"speech_min": round(sum(r["end"] - r["t"] for r in real) / 60), "me_min": round(me_total / 60)}


# 对话泳道只认「真人对话」：成稿 people 里这些词说明对方不是在场的人（外放、朗读、AI、独白），不拿来当对话对象
_NOT_A_PERSON = re.compile(r"外放|朗读|旁白|非对话|广播|播报|视频|AI|智能体|单人|独白|不明|对象|电脑|抖音|小说|有声|录音|观众|直播|主播")


def _voice_ids(snap):
    """快照里靠人声撑起来的事件编号 {id: (s, e)}：录音泳道的人声段（不含外放杂音）、通话泳道的通话。早年快照里的对话泳道是 MiniMax 日报出的，不认。"""
    out = {}
    for e in (snap or {}).get("events", []):
        if (e["lane"] == "录音" and e.get("kind") == "speech") or (e["lane"] == "通话短信" and e.get("kind") == "call"):
            out[e["id"]] = (e["s"], e["e"])
    return out


def conversations(base, day, speech_evs):
    """对话泳道：来自骨架的成稿（理解/<日期>/05_成稿.json，只读；叙述怎么用成稿见 skel_narr.py），不再读 MiniMax 日报（2026-10-15 本人定）。
    成稿 core 里凡是靠人声撑起来的核心事件（用到了录音泳道的人声段或通话）= 一场对话：标题用核心事件的标题，起止取这些人声段的起止
    （两段隔开超过 10 分钟就拆成两场），对方取 people 里时间对得上、确定或大概的真人。没有成稿（骨架还没跑过这天）、成稿里没有这类核心事件，就没有这条泳道。
    成稿是中午那次（只到 13:00）还是凌晨那次（整天），泳道就只有那么多；coverage.py 把还没整理的时段标成缺口。"""
    wd = os.path.join(core.TL_ROOT, "理解", day)
    comp = core.load_json(os.path.join(wd, "05_成稿.json"))
    if not isinstance(comp, dict):
        return [], {}
    voice = _voice_ids(core.load_json(os.path.join(wd, "05_events_snapshot.json")))
    people = [p for p in (comp.get("people") if isinstance(comp.get("people"), list) else []) if isinstance(p, dict)]

    def span_of(when):          # "09:15–09:23" → (秒, 秒)
        m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*[–-]\s*(\d{1,2}):(\d{2})", str(when or ""))
        return (int(m.group(1)) * 3600 + int(m.group(2)) * 60, int(m.group(3)) * 3600 + int(m.group(4)) * 60) if m else None

    def who_of(s, e):
        for p in people:
            sp = span_of(p.get("when"))
            if not sp or min(e, sp[1]) - max(s, sp[0]) <= 0 or str(p.get("confidence", "")).strip() not in ("确定", "大概"):
                continue
            name = re.sub(r"[（(][^）)]*[）)]", "", str(p.get("who", ""))).strip()
            if name and not _NOT_A_PERSON.search(str(p.get("who", ""))) and len(name) <= 12:
                return name, str(p.get("confidence", "")).strip()
        return "", ""

    # 成稿引用了上一次派生出来的对话事件（不是底下的人声段）：换成快照里和它重叠的人声段、通话。
    # 2026-10-16 凌晨：compose 的事件流里有试运行留下的 5 个对话事件，core 全引用了它们，结果新对话泳道一个都没出、5 个编号发布时全丢。
    talks = {e["id"]: (e["s"], e["e"]) for e in (core.load_json(os.path.join(wd, "05_events_snapshot.json")) or {}).get("events", []) if e.get("lane") == "对话"}

    def voice_spans(ids):
        out = {voice[i] for i in ids if i in voice}
        for i in ids:
            if i in talks:
                ts, te = talks[i]
                out |= {v for v in voice.values() if min(te, v[1]) - max(ts, v[0]) > 0}
        return sorted(out)

    evs = []
    for c in comp.get("core") if isinstance(comp.get("core"), list) else []:
        if not isinstance(c, dict) or not str(c.get("title", "")).strip():
            continue
        spans = voice_spans(c.get("ids") or [])
        groups = []
        for s, e in spans:
            if groups and s - groups[-1][1] <= 600:
                groups[-1][1] = max(groups[-1][1], e)
            else:
                groups.append([s, e])
        for s, e in groups:
            name, conf = who_of(s, e)
            summary = str(c.get("summary", "")).strip()
            detail = "\n".join(x for x in (summary, f"对方：{name}（{conf}）" if name else "", "出处：骨架成稿") if x)
            evs.append(mk("对话", "talk", str(c["title"]).strip()[:24], s, max(e, s + 60), imp=2, detail=detail[:400],
                          meta={"who": name, "mode": "", "todo": "", "unsure": False, "gist": summary[:80], "src": "骨架"}))
    return evs, {}


# ---------------------------------------------------------------- 通话、短信、照片
CODE_RE = re.compile(r"验证码|校验码|动态码|动态密码|确认码|verification code|登录验证|安全码", re.I)
PROMO_RE = re.compile(r"退订|回T|TD|拒收请回复|优惠|立减|领取|红包|限时|折扣|会员|抢购|福利|活动|点击.*(领|查看)|http|t\.cn|u\.10010|手机报", re.I)
MONEY_RE = re.compile(r"交易|消费|支出|收入|余额|到账|转账|还款|账单|扣款|欠费|话费|电费|水费|燃气|缴费")
EXPRESS_RE = re.compile(r"取件|快递|驿站|派送|签收|包裹")


def _sender(addr, body):
    m = re.match(r"^\s*【([^】]{1,12})】", body) or re.search(r"【([^】]{1,12})】\s*$", body)
    return m.group(1) if m else addr


PHONE_RUN = re.compile(r"(?:86)?1[3-9]\d{9}")        # 手机号：11 位，可带 86 前缀（整串连续数字；本人 2026-10-21 定：手机号不用遮）


def _mask(s):
    """长数字（户号、卡号、身份证号、订单号）进标题前遮掉，原文仍在 raw 里。手机号不遮（本人 2026-10-21）：11 位、1[3-9] 开头的整串数字原样留下。"""
    return re.sub(r"\d{7,}", lambda m: m.group(0) if PHONE_RUN.fullmatch(m.group(0)) else m.group(0)[:2] + "…" + m.group(0)[-2:], s)


def _tail(num):
    """没存联系人的号码当名字用：手机号写完整号码（本人 2026-10-21：手机号不用遮）；座机、服务号、国际号这类别的号码仍只写尾号。"""
    if num and PHONE_RUN.fullmatch(num.lstrip("+")):
        return num
    return f"尾号{num[-4:]}" if num and len(num) >= 4 else (num or "陌生号码")


def calls_sms(base, day):
    d0 = core.day0(day)
    raw = core.load_json(os.path.join(base, "extra", "raw", f"{day}.json"))
    evs, meta = [], {}
    if raw:
        for c in raw["calls"]:
            who = c["name"] or _tail(c["number"])
            s = c["t"] - d0
            e = s + min(c["sec"], 7200)
            if c["type"] in ("未接", "拒接", "拦截") or c["sec"] == 0:
                title, imp = f"{c['type']}来电：{who}" if c["type"] != "拨出" else f"拨出未接通：{who}", 0 if not c["name"] else 1
            else:
                title = f"{c['type']}电话：{who}（{c['sec'] // 60}分{c['sec'] % 60}秒）"
                imp = 2 if c["sec"] >= 20 else 1
            evs.append(mk("通话短信", "call", title, s, e, imp=imp, detail=f"{c['type']}，{c['sec']} 秒；{c['name'] or '未存联系人'}",
                          meta={"number": c["number"], "name": c["name"], "sec": c["sec"], "dir": c["type"]}))
        for m in raw["sms"]:
            body, s = m["body"], m["t"] - d0
            who = _sender(m["addr"], body)
            if CODE_RE.search(body):
                title, imp, detail = f"验证码短信：{who}", 0, "验证码短信，内容不记"
            elif PROMO_RE.search(body):
                title, imp, detail = f"营销短信：{who}", 0, body[:80]
            else:
                tag = "账务" if MONEY_RE.search(body) else ("快递" if EXPRESS_RE.search(body) else "通知")
                clean = re.sub(r"^【[^】]*】\s*", "", body).replace("\n", " ")
                title, imp, detail = f"短信（{tag}）{who}：{_mask(clean)[:36]}", 1, body
            if m["dir"] == "发":
                title, imp = f"发短信给 {who}：{body[:30]}", 2
            evs.append(mk("通话短信", "sms", title, s, s, imp=imp, detail=detail, meta={"addr": m["addr"], "dir": m["dir"]}))
        meta = {"calls": len(raw["calls"]), "sms": len(raw["sms"])}
    else:
        stats = core.load_json(os.path.join(base, "extra", f"{day}.json"))
        if stats:
            for c in stats["calls"]:
                h, m_ = map(int, c["time"].split(":"))
                s = h * 3600 + m_ * 60
                evs.append(mk("通话短信", "call", f"{c['type']}电话：{c['name'] or '未存联系人'}", s, s + c["sec"], imp=1 if c["sec"] else 0,
                              detail=f"{c['type']}，{c['sec']} 秒（旧数据，没有号码）"))
            meta = {"calls": len(stats["calls"]), "sms": sum(stats["sms"].values())}
    return evs, meta


def photos(base, day):
    stats = core.load_json(os.path.join(base, "extra", f"{day}.json"))
    if not stats or not stats.get("media"):
        return [], {}
    d0 = day
    groups, cur = [], None
    for m in stats["media"]:
        h, mi = map(int, m["time"].split(":"))
        t = h * 3600 + mi * 60
        kind = "拍照" if "Camera" in m["dir"] else ("截屏" if "Screenshot" in m["dir"] else "新文件")
        if cur and cur["kind"] == kind and t - cur["e"] <= 600:
            cur["e"], cur["n"] = t, cur["n"] + 1
        else:
            cur = {"kind": kind, "s": t, "e": t, "n": 1}
            groups.append(cur)
    evs = [mk("活动", "photo", f"{g['kind']} {g['n']} 张" if g["kind"] != "新文件" else f"新增文件 {g['n']} 个", g["s"], g["e"],
              imp=2 if g["kind"] == "拍照" else 0) for g in groups]
    return evs, {"photos": sum(g["n"] for g in groups if g["kind"] == "拍照")}


# ---------------------------------------------------------------- 步数
def walks(base, day):
    p = core.load_json(os.path.join(base, "steps", "bouts", f"{day}.json"))
    if not p:
        return [], {}
    d0 = core.day0(day)
    bouts = sorted([dt.datetime.strptime(b[0], "%Y-%m-%d %H:%M:%S").timestamp(), dt.datetime.strptime(b[1], "%Y-%m-%d %H:%M:%S").timestamp(), b[2], b[3]]
                   for b in p["bouts"])
    groups = []
    for s, e, n, md in bouts:
        if groups and s - groups[-1]["e"] <= 300:
            groups[-1]["e"], groups[-1]["n"], groups[-1]["k"] = e, groups[-1]["n"] + n, groups[-1]["k"] + 1
        else:
            groups.append({"s": s, "e": e, "n": n, "k": 1, "mode": md})
    evs = [mk("活动", "walk", f"走了 {g['n']} 步", g["s"] - d0, g["e"] - d0, imp=1 if g["n"] >= 100 else 0,
              detail=f"{g['k']} 段，约 {(g['e'] - g['s']) / 60:.0f} 分钟", meta={"steps": g["n"], "mode": g["mode"]}) for g in groups]
    return evs, {"steps": p["total"]}


def steps_total(base, day):
    """没有计步服务逐段数据的老日子，用夜里读运动健康首页存的总数。"""
    p = os.path.join(base, "steps", "steps.csv")
    last = None
    if os.path.exists(p):
        for r in csv.DictReader(open(p, encoding="utf-8")):
            if r.get("day") == day and (r.get("steps") or "").isdigit():
                last = int(r["steps"])
    return last


# ---------------------------------------------------------------- 微信（Windows 每天整理进知识库的账本）
def wechat_names(day, back=7):
    """wxid → 微信里显示的名字（备注优先）。Windows 整理的账本有不少按 wxid 起名，网页上露出 wxid 看不懂。
    先读微信线维护的「人名对照.json」（只增不删，不受原料 15 天清理影响），再用最近几天的原料补。"""
    out = {}
    try:
        for k, v in json.load(open(os.path.join(core.DISK, "个人记录", "微信", "人名对照.json"), encoding="utf-8")).items():
            nm = ((v or {}).get("remark") or (v or {}).get("name") or (v or {}).get("nick") or "").strip()
            if k.startswith("wxid_") and nm and not nm.startswith("wxid_"):
                out[k] = nm
    except (OSError, ValueError, AttributeError):
        pass
    d0 = dt.date.fromisoformat(day)
    for k in range(back, -1, -1):
        for f in glob.glob(os.path.join(core.DISK, "个人记录", "微信", "原料", (d0 - dt.timedelta(days=k)).isoformat(), "chats", "*.json")):
            try:
                c = json.load(open(f, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            nm = (c.get("remark") or c.get("name") or c.get("nick") or "").strip()
            if str(c.get("username", "")).startswith("wxid_") and nm and not nm.startswith("wxid_"):
                out.setdefault(c["username"], nm)
    return out


WX_LINE_FROM = "2026-10-15"   # 10-14 的骨架叙述是对着旧账本事件写的，切过去会丢 6 个引用，所以从 10-15 起才只用微信线


def wechat_line_cov(day):
    """微信线交付的覆盖说明（微信/覆盖/<日期>.json）；没有、或在 WX_LINE_FROM 之前就返回 None。"""
    if day < WX_LINE_FROM:
        return None
    return core.load_json(os.path.join(core.DISK, "个人记录", "微信", "覆盖", f"{day}.json")) or None


def wechat(day):
    """微信线交过这天（有覆盖说明）就只用它经 inbox/微信 交来的事件，不再读 Codex 那套账本，免得一件事两条；
    微信线开跑前的老日子照旧读 wiki/people/*微信事件账本.md。"""
    if wechat_line_cov(day):
        return [], {"wechat": 0, "wechat_untimed": [], "wechat_latest": ""}
    rows, untimed, latest = [], [], ""
    names = None
    for f in glob.glob(os.path.join(core.VAULT, "wiki", "people", "*微信事件账本.md")):
        who = os.path.basename(f).replace("微信事件账本.md", "").strip()
        if who.startswith("wxid_"):
            names = wechat_names(day) if names is None else names
            who = names.get(who, who)
        for line in open(f, encoding="utf-8"):
            m = re.match(r"\|\s*(\d{4}-\d{2}-\d{2})(?:\s+(\d{1,2}):(\d{2}))?\s*\|(.*)", line)
            if not m:
                continue
            latest = max(latest, m.group(1))
            if m.group(1) != day:
                continue
            cells = [c.strip() for c in m.group(4).split("|")]
            event = cells[1] if len(cells) > 1 else cells[0]
            kind = cells[2] if len(cells) > 2 else ""
            if m.group(2):
                s = int(m.group(2)) * 3600 + int(m.group(3)) * 60
                rows.append(mk("微信", "wechat", f"{who}：{event[:40]}", s, s, detail=f"和「{who}」（{cells[0]}）：{event}" + (f"〔{kind}〕" if kind else ""),
                               meta={"who": who, "rel": cells[0], "kind": kind}))
            else:
                untimed.append({"who": who, "event": event, "kind": kind})
    return rows, {"wechat": len(rows) + len(untimed), "wechat_untimed": untimed, "wechat_latest": latest}


# ---------------------------------------------------------------- 外部来源（电脑监控等）直接丢事件文件
def inbox(day):
    evs = []
    for p in glob.glob(os.path.join(core.TL_ROOT, "inbox", "*", f"{day}.jsonl")):
        src = os.path.basename(os.path.dirname(p))
        for r in _jsonl(p):
            if r.get("lane") in core.LANES and "s" in r and "title" in r:
                r.setdefault("e", r["s"])
                r.setdefault("imp", 1)
                r.setdefault("kind", src)
                r.pop("id", None)
                r.setdefault("meta", {})["inbox"] = src
                evs.append(r)
    # 本人手动拍的照片：眼镜线写一条 manual_photo（「本人手动拍了一张照片」），看图一步细看后写一条 scene（meta.manual，标题写拍的是什么、详情有逐字抄的文字）。
    # 两条说的是同一张，有细看的就不要眼镜线那条，免得时间线上一张照片两条
    read = {(r.get("meta") or {}).get("file") for r in evs if r.get("kind") == "scene" and (r.get("meta") or {}).get("manual")}
    evs = [r for r in evs if not (r.get("kind") == "manual_photo" and (r.get("meta") or {}).get("file") in read)]
    return evs, {"inbox": len(evs)} if evs else {}
