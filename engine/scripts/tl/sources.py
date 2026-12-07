"""sources：定位和通知的统一读取（2026-10-15 加）。时间线、日报、理解骨架、覆盖缺口都从这里拿，不再各自读文件。

两个来源，任何一个没有文件都能跑（缺的当空）：
  老来源  定位 <数据根>/location/YYYYMMDD.csv（GPSLogger 记点，capture_pull 拉）
          通知 <数据根>/notifications/YYYY-MM-DD.jsonl（collect_hourly 每小时读通知栏，原格式）
  App     手机上自写 App（配置 app.package，缺省 app.dailypilot.companion）的数据，app_pull 每小时拉到 <数据根>/app/{timeline,notif}/YYYY-MM-DD.jsonl
          定位 timeline 里 source=loc、kind=fix（取点）和 passive（别的应用要定位时顺带的，只收精度 ≤100 米的），ts 毫秒，data 有 lat lon acc provider
          通知 notif 里 ev=post（发出）和 active（在栏快照，App 后续版本才写）；remove 是被划掉/被撤，不当新通知
环境变量 PHONE_SOURCES：all（默认，两个都读合并）/ app（只读 App，模拟老来源已关）/ old（只读老来源）。

定位：两源合并、按时间排；同一分钟（相差 ≤60 秒）、相距 ≤50 米只留一个，留 App 的。老来源自己的点之间不去重（和以前一模一样）。
通知：App 的 post 转成老格式（key pkg user when title text flags channel imp seen）；和老来源合并，同 pkg、同标题、
  相差 ≤2 分钟、正文互相包含（或有一边空）算同一条，只留老来源那条。丢掉的和老采集一样：微信、录音机/GPSLogger/Tailscale/系统常驻、
  没有标题也没有正文的、空的组摘要；另外丢掉「常驻通知发出后 60 秒内就被撤掉」的（短信正在运行、查找设备正在处理…，老采集一小时看一次，根本看不到）。
  微信只记条数（private、count）没有正文，按老逻辑丢。
通知监听覆盖：notif_cover 用 App 的 listener 事件和每日行时间算出「监听在工作」的时段，给 coverage 画灰色缺口用。

直接跑：python3 scripts/tl/sources.py 2026-10-15 [--base 数据根]  打印两个来源各读到多少、合并后多少。
"""
import csv
import datetime as dt
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import prconfig  # noqa: E402

MODE_ENV = "PHONE_SOURCES"
LOC_DEDUP_SEC = 60            # 同一分钟：相差不超过这么久
LOC_DEDUP_M = 50              # 且相距不超过这么远 → 当同一个点
LOC_FIX_MAX_ACC = 1000        # 取点（fix）精度比这还差的不要（基站级的乱点）
LOC_PASSIVE_MAX_ACC = 100     # 顺带点（passive）只收精度够好的
NOTIF_DEDUP_MS = 120_000      # 新旧通知合并：相差不超过 2 分钟
NOTIF_EPHEMERAL_MS = 60_000   # 常驻通知发出后这么久内被撤掉 → 一闪而过的状态条，不算通知
COVER_GAP_SEC = 90 * 60       # 监听覆盖：相邻两行相差超过这么久，中间不算在工作

# 和 collect_hourly.py 的跳过规则一致：微信不从手机拉（Windows 整理）；这些常驻/系统通知不存。再加上 App 自己。
SKIP_PKGS = {"com.tencent.mm", prconfig.get("app.package", "app.dailypilot.companion")}
SKIP_ONGOING_PKGS = {"com.mendhak.gpslogger", "com.tailscale.ipn", "com.android.soundrecorder", "android",
                     "com.miui.securitycenter", "com.xiaomi.mi_connect_service", "com.xiaomi.aicr", "com.miui.notification",
                     "com.android.systemui", "com.miui.powerkeeper"}
TESLA_PKG = "com.teslamotors.tesla"


def mode():
    m = (os.environ.get(MODE_ENV) or "all").strip().lower()
    return m if m in ("all", "app", "old") else "all"


def _day0(day):
    return dt.datetime.strptime(day, "%Y-%m-%d").timestamp()


def _jsonl(path):
    out = []
    try:
        f = open(path, encoding="utf-8")
    except OSError:
        return out
    with f:
        for ln in f:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict):
                out.append(r)
    return out


def app_path(base, sub, day):
    return os.path.join(base, "app", sub, f"{day}.jsonl")


def _dist_m(a, b):
    k = math.pi / 180
    x = (b[1] - a[1]) * k * math.cos((a[0] + b[0]) / 2 * k)
    return math.hypot(x, (b[0] - a[0]) * k) * 6371000


# ------------------------------------------------------------------ 定位
def _old_location(base, day):
    path = os.path.join(base, "location", day.replace("-", "") + ".csv")
    out = []
    try:
        f = open(path, encoding="utf-8")
    except OSError:
        return out
    with f:
        for r in csv.DictReader(f):
            try:
                acc = r.get("accuracy")
                out.append({"t": int(r["timestamp_ms"]) / 1000, "lat": float(r["lat"]), "lon": float(r["lon"]),
                            "acc": float(acc) if acc else None, "src": "old"})
            except (ValueError, KeyError, TypeError):
                continue
    return out


def _app_location(base, day):
    d0 = _day0(day)
    out = []
    for r in _jsonl(app_path(base, "timeline", day)):
        if r.get("source") != "loc" or r.get("kind") not in ("fix", "passive"):
            continue
        d = r.get("data") or {}
        try:
            lat, lon, t = float(d["lat"]), float(d["lon"]), float(r["ts"]) / 1000
        except (KeyError, ValueError, TypeError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0) or not (d0 <= t < d0 + 86400):
            continue
        acc = d.get("acc")
        acc = float(acc) if isinstance(acc, (int, float)) else None
        if r["kind"] == "passive" and (acc is None or acc > LOC_PASSIVE_MAX_ACC):
            continue
        if r["kind"] == "fix" and acc is not None and acc > LOC_FIX_MAX_ACC:
            continue
        out.append({"t": t, "lat": lat, "lon": lon, "acc": acc, "src": "app", "kind": r["kind"], "provider": d.get("provider")})
    return out


def merge_location(old, app):
    """合并去重：按时间排；一个点和已留下的点相差 ≤60 秒、相距 ≤50 米就算重复。App 的点压过老来源的点；
    老来源自己的点之间不比（保持和以前读 CSV 一模一样）。"""
    kept = []
    for p in sorted(old + app, key=lambda p: (p["t"], p["src"] != "app")):
        dup = None
        for k in reversed(kept):
            if p["t"] - k["t"] > LOC_DEDUP_SEC:
                break
            if p["src"] == "old" and k["src"] == "old":
                continue
            if _dist_m((k["lat"], k["lon"]), (p["lat"], p["lon"])) <= LOC_DEDUP_M:
                dup = k
                break
        if dup is None:
            kept.append(p)
        elif p["src"] == "app" and dup["src"] == "old":
            kept[kept.index(dup)] = p
    kept.sort(key=lambda p: p["t"])
    return kept


def load_location(base, day, src=None):
    """某天的定位点 [{t 秒, lat, lon, acc, src}]，按时间排。src 不给就看 PHONE_SOURCES。"""
    m = src or mode()
    old = _old_location(base, day) if m in ("all", "old") else []
    app = _app_location(base, day) if m in ("all", "app") else []
    return merge_location(old, app)


def location_points(base, day, src=None):
    """给停留算法用：[(t, lat, lon)]。"""
    return [(p["t"], p["lat"], p["lon"]) for p in load_location(base, day, src)]


# ------------------------------------------------------------------ 通知
def _norm(s):
    return " ".join((s or "").split())


def _text_compatible(a, b):
    a, b = _norm(a), _norm(b)
    return not a or not b or a == b or a in b or b in a


def _app_notifications(base, day):
    """App 的 notif/日期.jsonl → 老格式的行（微信等没正文的、被撤的、一闪而过的状态条已丢）。"""
    raw = _jsonl(app_path(base, "notif", day))
    d0 = _day0(day)
    gone = {}                                            # key → [被撤时刻]，用来认「一闪而过」的常驻通知
    for r in raw:
        if r.get("ev") == "remove" and r.get("key") and isinstance(r.get("ts"), (int, float)):
            gone.setdefault(r["key"], []).append(r["ts"])
    out, seen = [], set()
    for r in raw:
        if r.get("ev") not in ("post", "active"):
            continue
        pkg, ts = r.get("pkg"), r.get("ts")
        if not pkg or not isinstance(ts, (int, float)) or pkg in SKIP_PKGS or pkg in SKIP_ONGOING_PKGS or r.get("private"):
            continue
        title, text = r.get("title") or "", r.get("text") or ""
        big = r.get("big") or ""
        if len(big) > len(text):                         # 老采集的 text 取 bigText 和 text 里长的那个
            text = big
        if not (title or text) or ((r.get("group_summary") or "GROUP_SUMMARY" in (r.get("flags") or ())) and not text):
            continue
        when = int(r["when"]) if isinstance(r.get("when"), (int, float)) and r["when"] > 0 else int(ts)
        if not (d0 * 1000 <= when < (d0 + 86400) * 1000):       # 在栏快照里带着前一天的老通知：归它自己那天，和老采集按 when 分天一致
            continue
        if r.get("ongoing") and r.get("key") and any(0 <= g - ts <= NOTIF_EPHEMERAL_MS for g in gone.get(r["key"], ())):
            continue
        sig = (pkg, title, text, when)
        if sig in seen:
            continue
        seen.add(sig)
        flags = r["flags"] if isinstance(r.get("flags"), list) else (["FOREGROUND_SERVICE", "NO_CLEAR"] if r.get("ongoing") else []) + (["GROUP_SUMMARY"] if r.get("group_summary") else [])
        out.append({"key": r.get("key") or f"app|{pkg}|{when}", "pkg": pkg, "user": str(r.get("user", 0)), "when": when,
                    "title": title, "text": text, "flags": sorted(flags), "channel": r.get("channel") or r.get("cat") or "", "imp": 0,
                    "seen": dt.datetime.fromtimestamp(ts / 1000).isoformat(timespec="seconds"), "src": "app"})
    return out


def _old_notifications(base, day):
    rows, seen = [], set()
    for r in _jsonl(os.path.join(base, "notifications", f"{day}.jsonl")):
        try:
            sig = (r["pkg"], r["title"], r["text"], r["when"])
        except KeyError:
            continue
        if sig not in seen:
            seen.add(sig)
            rows.append(r)
    return rows


def merge_notifications(old, app):
    """老来源的行全留；App 的行和已留下的行（老的或前面的 App 行）同 pkg、同标题、相差 ≤2 分钟、正文相容的，算重复，不留。"""
    kept = list(old)
    by_key = {}
    for r in kept:
        by_key.setdefault((r["pkg"], r["title"]), []).append(r)
    for r in sorted(app, key=lambda r: r["when"]):
        near = by_key.setdefault((r["pkg"], r["title"]), [])
        if any(abs(k["when"] - r["when"]) <= NOTIF_DEDUP_MS and _text_compatible(k["text"], r["text"]) for k in near):
            continue
        near.append(r)
        kept.append(r)
    return sorted(kept, key=lambda r: r["when"])


def load_notifications(base, day, src=None):
    """某天的通知行（老格式），按 when 排。src 不给就看 PHONE_SOURCES。"""
    m = src or mode()
    old = _old_notifications(base, day) if m in ("all", "old") else []
    app = _app_notifications(base, day) if m in ("all", "app") else []
    return merge_notifications(old, app) if app else sorted(old, key=lambda r: r["when"])


def tesla_connect_times(rows):
    """特斯拉钥匙「已连接」的时刻（秒）：判断一段路是不是开车。"""
    return [r["when"] / 1000 for r in rows if r["pkg"] == TESLA_PKG and "已连接" in (r["text"] + r["title"]) and r["when"]]


# ------------------------------------------------------------------ 通知监听覆盖
def notif_cover(base, day, src=None):
    """App 通知监听在工作的时段 [[开始秒, 结束秒]]（epoch 秒）。没有 App 数据返回 []。
    从 listener 的 connected/disconnected 事件定开关；这一天开头的状态取前一天最后一个 listener 事件（没有前一天、但当天有通知行就当已连上）；
    没断开就算到当天最后一行（时间轴或通知，不分来源）之后一分钟；相邻两行相差超过 90 分钟，中间不算。"""
    if (src or mode()) == "old":
        return []
    d0 = _day0(day)
    tl = _jsonl(app_path(base, "timeline", day))
    nt = _jsonl(app_path(base, "notif", day))
    stamps = sorted(r["ts"] / 1000 for r in tl + nt if isinstance(r.get("ts"), (int, float)))
    if not stamps:
        return []
    prev_day = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
    state = None
    for r in _jsonl(app_path(base, "timeline", prev_day)):
        if r.get("source") == "notif" and r.get("kind") == "listener":
            state = (r.get("data") or {}).get("state")
    connected = state == "connected" or (state is None and bool(nt))
    segs, start = [], (d0 if connected else None)
    for r in sorted((r for r in tl if r.get("source") == "notif" and r.get("kind") == "listener" and isinstance(r.get("ts"), (int, float))),
                    key=lambda r: r["ts"]):
        st, t = (r.get("data") or {}).get("state"), r["ts"] / 1000
        if st == "connected" and start is None:
            start = t
        elif st == "disconnected" and start is not None:
            segs.append([start, t])
            start = None
    if start is not None:
        segs.append([start, stamps[-1] + 60])
    out = []
    for a, b in segs:
        cur = None
        for t in (t for t in stamps if a <= t <= b):
            if cur and t - cur[1] <= COVER_GAP_SEC:
                cur[1] = t
            else:
                if cur:                                  # 隔太久：前一段到它最后一行为止
                    cur[1] += 60
                    out.append(cur)
                cur = [a if (cur is None and t - a <= COVER_GAP_SEC) else t, t]
        if cur:
            cur[1] = b if b - cur[1] <= COVER_GAP_SEC else cur[1] + 60
            out.append(cur)
    return [[max(a, d0), min(b, d0 + 86400)] for a, b in out if b > a]


def main(argv):
    day = next((a for a in argv if len(a) == 10 and a[4] == "-"), dt.date.today().isoformat())
    if "--base" in argv:
        base = argv[argv.index("--base") + 1]
    else:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from tl import core
        base = core.phone_base(os.environ.get("PHONE_ID", "main"))
    f = lambda t: dt.datetime.fromtimestamp(t).strftime("%H:%M:%S")
    for m in ("old", "app", "all"):
        loc = load_location(base, day, m)
        ntf = load_notifications(base, day, m)
        print(f"[{m:3s}] 定位 {len(loc):4d} 点" + (f"（{f(loc[0]['t'])}–{f(loc[-1]['t'])}）" if loc else "") +
              f"｜通知 {len(ntf):4d} 条" + (f"（{f(ntf[0]['when'] / 1000)}–{f(ntf[-1]['when'] / 1000)}）" if ntf else "") +
              (f"｜特斯拉已连接 {n} 次" if (n := len(tesla_connect_times(ntf))) else "") + "｜监听覆盖 " +
              (" ".join(f"{f(a)}–{f(b)}" for a, b in notif_cover(base, day, m)) or "无"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
