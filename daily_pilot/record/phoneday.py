"""What the phone recorded on one day, told the way a person would tell it.

The companion app writes two kinds of line files, pulled to `<data_dir>/phone/` as they are:

    timeline/YYYYMMDD.jsonl   {"ts": ms, "source": "screen|app|loc|call|steps|...", "kind": "...", "data": {...}}
    notif/YYYYMMDD.jsonl      {"ts": ms, "ev": "post|remove|active", "pkg": "...", "app", "title", "text", ...}
                              (apps marked private only say that something arrived; chat apps, WeChat and WeCom,
                              add who it came from and the first line: "private": true, "preview": true, "title", "text")

A full day is thousands of lines, most of them housekeeping. The organizer (the user's AI) needs the dozen facts
that make a day: when the phone woke up, where it went and how long it stayed, the calls, which apps took the
time, how far the person walked, and the notifications that actually say something. That is what this module
returns, as short Chinese lines with the time in front.

Older hand-written lines (`iso` for the time, `m`/`k` for source and kind) are still read.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

NOTIF_LIMIT = 60          # notification lines handed to the organizer
PER_APP = 5               # at most this many lines from one app; the rest become a count
CHAT_LIMIT = 30           # conversations (one person or one group) handed to the organizer
CHAT_LINES = 4            # first lines kept from one conversation: the first two and the last two
STAY_MIN = 10 * 60        # a place counts once the phone stayed this long
STAY_RADIUS = 220.0       # metres: fixes this close together are the same place

_PRIVATE_NAMES = {
    "com.tencent.mm": "微信", "com.tencent.wework": "企业微信", "com.tencent.mobileqq": "QQ",
    "com.alibaba.android.rimet": "钉钉", "com.ss.android.lark": "飞书",
}
# Android's own notification categories: which ones are about the person's day, which are background noise
_KEEP_CATS = {"msg", "email", "call", "missed_call", "event", "reminder", "alarm", "social", "navigation"}
_NOISE_CATS = {"promo", "recommendation", "progress", "service", "sys", "status", "transport"}
_MATTERS = ("验证码", "支付", "扣款", "到账", "转账", "退款", "订单", "快递", "取件", "签收", "航班", "列车", "车次",
            "会议", "日程", "提醒", "账单", "余额", "还款", "预约", "挂号", "外卖", "送达", "登机", "检票")
_NOT_APPS = ("launcher", "systemui", ".home", "miui.home", "securitycenter")
# chat apps: the phone keeps who a message came from and its first line (the app's "chat preview")
_CHAT_APPS = {"com.tencent.mm": "微信", "com.tencent.wework": "企业微信"}
_CHAT_APP_TITLES = {"微信", "wechat", "企业微信", "wecom", "weixin"}
# "[3条]张三: 在吗" is the third unread line of the same chat (also written 【3条】 or [3 messages])
_UNREAD_PREFIX = re.compile(r"^(?:\[\s*\d+\s*条\s*\]|【\s*\d+\s*条\s*】|\[\s*\d+\s*(?:new\s+)?messages?\s*\])\s*", re.IGNORECASE)
# what a chat app shows when "show message details" is off: something arrived, and that is all it says
# ("你收到了一条消息", "你收到了 3 条新消息", "[微信]您有2条新消息", "You received a message")
_SAYS_NOTHING = re.compile(
    r"^(?:(?:\[[^\]]{1,8}\]|【[^】]{1,8}】)\s*)?(?:你|您)?(?:收到|有)了?\s*(?:\d+|[一二两三四五六七八九十]+)?\s*条\s*(?:新)?(?:微信)?消息\s*[。.!！]?\s*$"
    r"|^you(?:'ve|\s+have)?\s+(?:received|got)\s+(?:a|\d+)\s+(?:new\s+)?messages?\s*[.!]?\s*$", re.IGNORECASE)
REPOST_SEC = 60     # the same notice with the same words again within this long is the app showing it again, not a new message
_NOT_APP_NAMES = {"系统桌面", "桌面", "系统界面", "系统用户界面", "锁屏"}


def _when(obj: dict[str, Any]) -> datetime | None:
    ts = obj.get("ts")
    if isinstance(ts, (int, float)) and not isinstance(ts, bool) and ts > 0:
        try:
            return datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts)
        except (OverflowError, OSError, ValueError):
            return None
    iso = str(obj.get("iso") or obj.get("time") or "")
    if len(iso) >= 16:
        try:
            d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
        except ValueError:
            return None
    return None


def _ms(value: Any) -> datetime | None:
    return _when({"ts": value}) if isinstance(value, (int, float)) else None


def _read(folder: Path, day: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Every JSON line of that day's files, plus the lines that are not JSON (kept as they are)."""
    rows: list[dict[str, Any]] = []
    plain: list[str] = []
    if not folder.is_dir():
        return rows, plain
    compact = day.replace("-", "")
    for fp in sorted(folder.glob("*")):
        if (day not in fp.name and compact not in fp.name) or not fp.is_file():
            continue
        try:
            with fp.open(encoding="utf-8", errors="ignore") as stream:
                for line in stream:
                    s = line.strip()
                    if not s:
                        continue
                    if s[0] == "{":
                        try:
                            obj = json.loads(s)
                        except ValueError:
                            obj = None
                        if isinstance(obj, dict):
                            rows.append(obj)
                            continue
                    plain.append(s[:200])
        except OSError:
            continue
    return rows, plain


def _hm(t: datetime | None) -> str:
    return t.strftime("%H:%M") if t else ""


def _dur(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 60:
        return "不到 1 分钟"
    h, m = divmod(round(sec / 60), 60)
    if not h:
        return f"{m} 分钟"
    return f"{h} 小时 {m} 分钟" if m else f"{h} 小时"


def _one_line(value: Any, limit: int) -> str:
    s = " ".join(str(value or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# ---------------------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------------------
def notif_digest(data_dir: Path, day: str, limit: int = NOTIF_LIMIT) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    plain: list[str] = []
    for folder in ("notif", "notifs"):
        r, p = _read(data_dir / "phone" / folder, day)
        rows += r
        plain += p
    # two folders, several files: put the rows in the order things happened (rows without a time come first, in the order read)
    rows.sort(key=lambda o: o["ts"] if isinstance(o.get("ts"), (int, float)) and not isinstance(o.get("ts"), bool) else 0)

    private: Counter[str] = Counter()
    seen: dict[tuple[str, str, str], dict[str, Any]] = {}
    talks: dict[tuple[str, str], dict[str, Any]] = {}
    total = 0
    count_only = 0      # chat notices the phone kept only a count of, because its "who and first line" setting is off
    for o in rows:
        if o.get("ev") not in (None, "", "post"):      # a removal or a snapshot of what is already there says nothing new
            continue
        if o.get("ongoing") or o.get("group_summary"):
            continue
        pkg = str(o.get("pkg") or "")
        if o.get("private"):
            total += 1
            who, said = _chat_preview(o) if o.get("preview") else ("", "")
            if not who and not said:
                private[_PRIVATE_NAMES.get(pkg, pkg or "某个应用")] += 1
                if pkg in _CHAT_APPS and not o.get("preview"):
                    count_only += 1
                continue
            app = _CHAT_APPS.get(pkg) or _PRIVATE_NAMES.get(pkg) or "聊天"
            talk = talks.setdefault((app, who), {"app": app, "who": who or "（没显示是谁）", "n": 0, "first": None, "last": None, "said": [], "raw": None})
            t = _when(o)
            # The app showing the same notice again is not a new message: the very same words (unread counter and
            # all) within a minute. "好的" three times over ten minutes, or "[2条]好的" then "[3条]好的", are messages.
            raw = _one_line(o.get("text"), 80)
            again = talk["raw"]
            talk["raw"] = (t, raw)
            if again and again[1] == raw and (t is None or again[0] is None or abs((t - again[0]).total_seconds()) <= REPOST_SEC):
                continue
            talk["n"] += 1
            talk["first"] = talk["first"] or t
            talk["last"] = t or talk["last"]
            if said:
                talk["said"].append((t, said))
            continue
        app = _one_line(o.get("app") or _PRIVATE_NAMES.get(pkg) or pkg, 20)
        title = _one_line(o.get("title"), 40)
        text = _one_line(o.get("big") or o.get("text") or o.get("body"), 120)
        if not title and not text:
            continue
        total += 1
        key = (app, title, text)
        if key in seen:
            seen[key]["n"] += 1
            continue
        cat = str(o.get("cat") or "")
        score = 2 if cat in _KEEP_CATS or any(w in title + text for w in _MATTERS) else 0 if cat in _NOISE_CATS else 1
        seen[key] = {"t": _when(o), "app": app, "title": title, "text": text, "n": 1, "score": score}

    items = list(seen.values())
    per_app = Counter(i["app"] for i in items)
    # what matters first, then apps that rarely speak (a bank once is news, a shopping app forty times is not)
    items.sort(key=lambda i: (-i["score"], per_app[i["app"]], i["t"] or datetime.max))
    kept: list[dict[str, Any]] = []
    taken: Counter[str] = Counter()
    for i in items:
        if len(kept) >= limit:
            break
        if taken[i["app"]] >= PER_APP:
            continue
        taken[i["app"]] += 1
        kept.append(i)
    kept.sort(key=lambda i: i["t"] or datetime.max)

    lines = []
    for i in kept:
        body = "：".join(x for x in (i["title"], i["text"]) if x)
        more = f"（同样的来了 {i['n']} 次）" if i["n"] > 1 else ""
        lines.append(f"[{_hm(i['t'])}] {i['app']} {body}{more}".replace("[] ", ""))
    left = [f"{app} 另有 {per_app[app] - taken[app]} 条" for app in per_app if per_app[app] > taken[app]]
    if left:
        lines.append("没列出来的：" + "、".join(sorted(left)[:12]) + "（多是推送）")
    if private:
        said = "、".join(f"{app} {n} 条" for app, n in private.most_common(6))
        lines.insert(0, f"只记了数量、没记内容的（按隐私设置）：{said}")
    lines += [p for p in plain[: max(0, limit - len(lines))]]
    return {"total": total + len(plain), "lines": lines, "private": dict(private), "chats": _chats(talks),
            "chats_more": max(0, len(talks) - CHAT_LIMIT), "count_only_chats": count_only}


def _chat_preview(o: dict[str, Any]) -> tuple[str, str]:
    """Who a chat notice came from and its first line; ("", "") when the notice only says that something arrived."""
    who = _one_line(o.get("title"), 40)
    said = _UNREAD_PREFIX.sub("", _one_line(o.get("text"), 80))
    if who.lower() in _CHAT_APP_TITLES:                # the app speaking for itself: "微信：你收到了一条消息"
        who = ""
    if _SAYS_NOTHING.match(said) or _SAYS_NOTHING.match(_one_line(o.get("text"), 80)):
        said = ""
    for sep in (": ", "：", ":"):                      # "[2条]张三: 你定地方" in a chat with 张三: the name is already known
        if who and said.startswith(who + sep):
            said = said[len(who) + len(sep):].strip()
            break
    return who, said


def _chats(talks: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    """Each person or group that wrote today, in the order they first wrote: how many, from when to when, and
    a few of the first lines. Only what arrived as a notification: not the replies, not what was read in the app."""
    kept = sorted(talks.values(), key=lambda c: -c["n"])[:CHAT_LIMIT]
    kept.sort(key=lambda c: c["first"] or datetime.max)
    out: list[dict[str, Any]] = []
    for c in kept:
        said = [text for _, text in c["said"]]
        shown = said if len(said) <= CHAT_LINES else said[: CHAT_LINES // 2] + ["…"] + said[-(CHAT_LINES // 2):]
        span = _hm(c["first"])
        if c["last"] and c["first"] and _hm(c["last"]) != span:
            span = f"{span}–{_hm(c['last'])}"
        out.append({"app": c["app"], "who": c["who"], "count": c["n"], "span": span, "first_lines": shown})
    return out


def chat_lines(chats: list[dict[str, Any]]) -> list[str]:
    """The same, as lines for the organizer: "[09:12–18:40] 张三（微信，6 条）：周末一起吃饭吗 / … / 那就周六"."""
    lines = []
    for c in chats:
        head = f"[{c['span']}] {c['who']}（{c['app']}，{c['count']} 条）".replace("[] ", "")
        lines.append(head + ("：" + " / ".join(c["first_lines"]) if c["first_lines"] else ""))
    return lines


# ---------------------------------------------------------------------------------------
# Places
# ---------------------------------------------------------------------------------------
def _metres(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    k = math.pi / 180
    x = (b_lon - a_lon) * k * math.cos((a_lat + b_lat) / 2 * k)
    y = (b_lat - a_lat) * k
    return math.hypot(x, y) * 6371000


def _stays(
    fixes: list[tuple[datetime, float, float]],
    moves: list[datetime] | None = None,
    first: datetime | None = None,
    last: datetime | None = None,
) -> list[dict[str, Any]]:
    """Runs of fixes that stay within one spot, long enough to be somewhere the person was.

    A phone that is not moving reports its position rarely, so a stay is also stretched to what the app itself
    noticed: it lasts until the app next saw the phone start moving (`moves`), and at the two ends of the day
    it reaches to the first and last thing the phone recorded at all (`first`, `last`) when nothing moved.
    """
    moves = sorted(moves or [])
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for t, lat, lon in fixes:
        if cur and _metres(cur["lat"], cur["lon"], lat, lon) <= STAY_RADIUS:
            cur["n"] += 1
            cur["lat"] += (lat - cur["lat"]) / cur["n"]
            cur["lon"] += (lon - cur["lon"]) / cur["n"]
            cur["end"] = t
            continue
        if cur:
            out.append(cur)
        cur = {"start": t, "end": t, "lat": lat, "lon": lon, "n": 1}
    if cur:
        out.append(cur)
    for i, s in enumerate(out):
        nxt = out[i + 1]["start"] if i + 1 < len(out) else None
        left = next((m for m in moves if m > s["end"] and (nxt is None or m <= nxt)), None)
        if left is not None:
            s["end"] = left
        elif nxt is None and last is not None and last > s["end"]:
            s["end"] = last
        if i == 0 and first is not None and first < s["start"] and not any(m < s["start"] for m in moves):
            s["start"] = first
    # passing fixes on the road are not stays; two halves of one stay split by a stray fix are one stay
    merged: list[dict[str, Any]] = []
    for s in out:
        if (s["end"] - s["start"]).total_seconds() < STAY_MIN:
            continue
        if merged and _metres(merged[-1]["lat"], merged[-1]["lon"], s["lat"], s["lon"]) <= STAY_RADIUS:
            merged[-1]["end"] = s["end"]
            merged[-1]["n"] += s["n"]
            continue
        merged.append(s)
    return merged


def _overlap(start: datetime, end: datetime, a: timedelta, b: timedelta) -> float:
    day0 = start.replace(hour=0, minute=0, second=0, microsecond=0)
    lo, hi = max(start, day0 + a), min(end, day0 + b)
    return max(0.0, (hi - lo).total_seconds())


def _name_stays(stays: list[dict[str, Any]], places: list[dict[str, Any]]) -> None:
    """Give every stay a name: a place the user marked, else home and work guessed from the hours, else a letter."""
    def near(s: dict[str, Any], lat: float, lon: float, radius: float = STAY_RADIUS) -> bool:
        return _metres(s["lat"], s["lon"], lat, lon) <= max(radius, STAY_RADIUS)

    for s in stays:
        for p in places:
            try:
                lat, lon = float(p.get("lat") or 0), float(p.get("lon") or 0)
            except (TypeError, ValueError):
                continue
            if (lat or lon) and near(s, lat, lon, float(p.get("radius") or 300)):
                s["name"], s["how"] = str(p.get("name") or "标记过的地方"), "marked"
                break
    home = next((s for s in stays if s.get("name") == "家"), None)
    if home is None:
        night = [(sum((_overlap(s["start"], s["end"], timedelta(0), timedelta(hours=6)),
                       _overlap(s["start"], s["end"], timedelta(hours=21, minutes=30), timedelta(hours=24)))), s)
                 for s in stays if "name" not in s]
        best = max(night, key=lambda x: x[0], default=(0, None))
        if best[1] is not None and best[0] >= 3600:
            home = best[1]
            for s in stays:
                if "name" not in s and near(s, home["lat"], home["lon"]):
                    s["name"], s["how"] = "家", "guess"
    if stays and stays[0]["start"].weekday() < 5 and not any(s.get("name") in ("公司", "单位") for s in stays):
        work = [(_overlap(s["start"], s["end"], timedelta(hours=9, minutes=30), timedelta(hours=17, minutes=30)), s)
                for s in stays if "name" not in s]
        best = max(work, key=lambda x: x[0], default=(0, None))
        if best[1] is not None and best[0] >= 3 * 3600:
            for s in stays:
                if "name" not in s and near(s, best[1]["lat"], best[1]["lon"]):
                    s["name"], s["how"] = "上班的地方", "guess"
    letters: list[dict[str, Any]] = []
    for s in stays:
        if "name" in s:
            continue
        same = next((x for x in letters if near(s, x["lat"], x["lon"])), None)
        if same is None:
            letters.append(s)
            same = s
        s["name"], s["how"] = f"没标记的地方 {chr(ord('A') + min(letters.index(same), 25))}", "unknown"
    if home is not None:
        for s in stays:
            if s.get("how") == "unknown":
                s["from_home_km"] = round(_metres(s["lat"], s["lon"], home["lat"], home["lon"]) / 1000, 1)


# ---------------------------------------------------------------------------------------
# The timeline
# ---------------------------------------------------------------------------------------
def timeline_digest(data_dir: Path, day: str, places: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows, plain = _read(data_dir / "phone" / "timeline", day)
    events: list[tuple[datetime | None, str, str, dict[str, Any]]] = []
    for o in rows:
        data = o.get("data") if isinstance(o.get("data"), dict) else {}
        events.append((_when(o), str(o.get("source") or o.get("m") or o.get("mod") or ""),
                       str(o.get("kind") or o.get("k") or o.get("ev") or ""), data))
    events.sort(key=lambda e: e[0] or datetime.min)
    kinds = sorted({f"{s}/{k}" for _, s, k, _ in events if s or k})

    lines: list[str] = []
    facts: dict[str, Any] = {}

    # screen
    ons = [t for t, s, k, _ in events if t and s == "screen" and k in ("on", "unlock")]
    offs = [t for t, s, k, _ in events if t and s == "screen" and k == "off"]
    unlocks = sum(1 for _, s, k, _ in events if s == "screen" and k == "unlock")
    if ons:
        said = [f"{_hm(ons[0])} 第一次点亮"]
        if offs and offs[-1] > ons[0]:
            said.append(f"{_hm(offs[-1])} 最后一次熄屏")
        if unlocks:
            said.append(f"全天解锁 {unlocks} 次")
        lines.append("屏幕：" + "，".join(said))
        facts.update(first_on=_hm(ons[0]), last_off=_hm(offs[-1]) if offs else "", unlocks=unlocks)

    # steps
    steps = 0
    for _, s, k, d in events:
        if s == "steps" and k == "segment":
            n = d.get("steps")
            if isinstance(n, (int, float)) and 0 < n < 60000:
                steps += int(n)
    if steps:
        lines.append(f"步数：{steps} 步")
        facts["steps"] = steps

    # places
    fixes: list[tuple[datetime, float, float]] = []
    for t, s, k, d in events:
        if not t or s != "loc" or k not in ("fix", "passive"):
            continue
        lat, lon, acc = d.get("lat"), d.get("lon"), d.get("acc")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        if isinstance(acc, (int, float)) and acc > 500:      # too vague to say where
            continue
        fixes.append((t, float(lat), float(lon)))
    moves = [t for t, s, k, d in events if t and s == "loc" and k == "mode" and d.get("mode") == "move"]
    timed = [t for t, _, _, _ in events if t]
    stays = _stays(fixes, moves, timed[0] if timed else None, timed[-1] if timed else None)
    _name_stays(stays, places or [])
    if stays:
        lines.append("去过的地方（按定位算，停了十分钟以上才算）：")
        for i, s in enumerate(stays):
            span = f"{_hm(s['start'])}–{_hm(s['end'])}"
            note = {"guess": "（按时间推断的，没标记过）", "marked": ""}.get(s["how"], "")
            if s["how"] == "unknown":
                km = s.get("from_home_km")
                note = f"（待了 {_dur((s['end'] - s['start']).total_seconds())}" + (f"，离家约 {km} 公里" if km else "") + "）"
            lines.append(f"  {span} {s['name']}{note}")
        facts["places"] = [{"from": _hm(s["start"]), "to": _hm(s["end"]), "name": s["name"], "how": s["how"]} for s in stays]

    # calls
    calls: list[str] = []
    for t, s, k, d in events:
        if s != "call":
            continue
        start = _ms(d.get("start_ts")) or t
        sec = d.get("dur_s") if isinstance(d.get("dur_s"), (int, float)) else 0
        if k == "phone_call":
            way = {"in": "打进来的", "out": "打出去的"}.get(str(d.get("dir") or ""), "")
            calls.append(f"{_hm(start)} {way}电话，{_dur(sec)}")
        elif k == "phone_missed":
            calls.append(f"{_hm(start)} 未接来电")
        elif k == "voip_call":
            calls.append(f"{_hm(start)} 网络通话（微信这类应用里的语音或视频），{_dur(sec)}")
    if calls:
        lines.append("通话：" + "；".join(calls[:20]) + (f"；另有 {len(calls) - 20} 通" if len(calls) > 20 else ""))
        facts["calls"] = len(calls)

    # apps in front
    use: Counter[str] = Counter()
    cur: tuple[str, datetime] | None = None
    for t, s, k, d in events:
        if not t or not ((s == "app" and k in ("fg", "bg")) or (s == "screen" and k == "off")):
            continue
        if cur:
            use[cur[0]] += min(max(0.0, (t - cur[1]).total_seconds()), 1800)
            cur = None
        if s == "app" and k == "fg":
            pkg, name = str(d.get("pkg") or ""), str(d.get("app") or d.get("pkg") or "")
            if name and name not in _NOT_APP_NAMES and not any(x in pkg.lower() for x in _NOT_APPS):
                cur = (name, t)
    top = [(a, sec) for a, sec in use.most_common(8) if sec >= 180]
    if top:
        lines.append("用得最久的应用：" + "、".join(f"{a} {_dur(sec)}" for a, sec in top))
        facts["apps"] = [[a, round(sec / 60)] for a, sec in top]

    # driving (the car's bluetooth)
    car_on: datetime | None = None
    drives: list[str] = []
    for t, s, k, _ in events:
        if not t or s != "car":
            continue
        if k == "car_connect":
            car_on = t
        elif k == "car_disconnect" and car_on:
            if (t - car_on).total_seconds() >= 180:
                drives.append(f"{_hm(car_on)}–{_hm(t)}")
            car_on = None
    if drives:
        lines.append("开车（手机连着车）：" + "、".join(drives[:8]))

    # whatever this module does not know by name is still shown, a little of it (older formats, future sources)
    known = {"screen", "steps", "loc", "call", "app", "car", "notif", "power", "rec", "care", "events", "config",
             "cleanup", "glasses", "device"}
    other = [f"[{_hm(t)}] {s}/{k}" for t, s, k, _ in events if s not in known and (s or k)]
    lines += other[:30] + plain[:30]

    return {
        "rows": len(rows) + len(plain),
        "lines": lines,
        "kinds": kinds + plain[:30],
        "facts": facts,
        "has_call": any(s == "call" and k in ("phone_call", "voip_call", "phone_missed") for _, s, k, _ in events)
                    or any("call/" in p or "phone_call" in p or "voip_call" in p for p in plain),
        "has_loc": bool(fixes) or any("loc/" in p for p in plain) or any(s == "loc" for _, s, _, _ in events),
        "named_places": sum(1 for s in stays if s.get("how") == "marked"),
    }
