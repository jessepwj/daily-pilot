#!/usr/bin/env python3
"""app_notif_compare：新旧两路通知抓取对一天（决定能不能停老路）。

  python3 scripts/app_notif_compare.py [YYYY-MM-DD] [--from HH:MM] [--to HH:MM] [--base 手机数据根]
  默认今天，时间窗默认当天 00:00 到现在（过去的日子到 24:00）；设备默认 PHONE_ID=main（和 app_pull.py 一样），--base 可直接指定数据根。

老路：collect_hourly.py 每小时读通知栏现存通知 → <手机目录>/notifications/日期.jsonl（字段 pkg/title/text/when/flags/channel，已跳过微信）。
新路：GlassCam 的通知监听 → <手机目录>/app/notif/日期.jsonl（ev=post/remove/active；微信只记条数；含被划掉的；
      active 是监听器连上时和约每小时对通知栏的全量快照，常驻通知和 Tesla 每次快照都写）。
对账方式：
  - 普通通知：同一个 (pkg, title, text)，时间差 ≤ 5 分钟算同一条（新路的 post 或 active 行都算）。
  - 常驻通知（老路 flags 含 FOREGROUND_SERVICE / ONGOING_EVENT，如 Tesla「已连接」、GPSLogger、录音机）：它的 when 是上次更新时刻，
    可能比 App 开始记录还早，所以不按时间精确匹配，只看时间窗内 App 的 post/active 行里有没有出现过同 pkg + 同 title + 同 text。
  - title 先去掉小米推送汇总通知里的空白填充和结尾的 GroupSummary 再比较。
输出：
  - 两路都有的条数；
  - 老路有、App 没有的（标出常驻/汇总，以及是不是发生在 App 第一条记录之前）；
  - 只在新路有的（老路本来就读不到的：划掉的、一小时内来了又走的）；
  - 按应用统计。
排除两路都不存的类别：微信/企业微信、录音机/GPSLogger/Tailscale/系统常驻，以及 App 自己。
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402

SELF_PKG = PC.app_package()
SKIP = {"com.tencent.mm", "com.tencent.wework", "com.mendhak.gpslogger", "com.tailscale.ipn", "com.android.soundrecorder", "android",
        "com.miui.securitycenter", "com.xiaomi.mi_connect_service", "com.xiaomi.aicr", "com.miui.notification", "com.android.systemui",
        "com.miui.powerkeeper", SELF_PKG}
ONGOING_FLAGS = {"FOREGROUND_SERVICE", "ONGOING_EVENT"}
MATCH_MS = 300_000
_TAIL = re.compile(r"\s*GroupSummary\s*$")


def load(path):
    out = []
    if not os.path.exists(path):
        return out
    for ln in open(path, encoding="utf-8"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def norm(s):
    """小米推送汇总通知的 title 带一长串空格加 GroupSummary；统一去掉再比较。"""
    s = _TAIL.sub("", s or "")
    return re.sub(r"\s+", " ", s).strip()


def sig(r):
    return (r.get("pkg"), norm(r.get("title")), norm(r.get("text")))


def hm(s, day):
    h, m = (int(x) for x in s.split(":"))
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(h, m)).timestamp() * 1000


def is_ongoing_old(r):
    return bool(ONGOING_FLAGS & set(r.get("flags") or []))


def is_summary(r):
    return "GROUP_SUMMARY" in (r.get("flags") or []) or bool(r.get("group_summary"))


def main():
    ap = argparse.ArgumentParser(description="新旧两路通知抓取对账")
    ap.add_argument("day", nargs="?", default=dt.date.today().isoformat(), help="YYYY-MM-DD，默认今天")
    ap.add_argument("--from", dest="t_from", metavar="HH:MM", help="时间窗起点，默认当天 00:00")
    ap.add_argument("--to", dest="t_to", metavar="HH:MM", help="时间窗终点，默认现在（过去的日子到 24:00）")
    ap.add_argument("--base", help="手机数据根（含 notifications/ 和 app/notif/），默认按 PHONE_ID 取，PHONE_ID 缺省 main")
    args = ap.parse_args()
    day = args.day
    if args.base:
        base = args.base
    else:
        base = PC.phone_base(PC.need_phone("app_notif_compare"))

    day_start = hm("00:00", day)
    lo = hm(args.t_from, day) if args.t_from else day_start
    if args.t_to:
        hi = hm(args.t_to, day)
    elif day == dt.date.today().isoformat():
        hi = dt.datetime.now().timestamp() * 1000
    else:
        hi = day_start + 86_400_000

    old_all = load(os.path.join(base, "notifications", day + ".jsonl"))
    old = [r for r in old_all if r.get("pkg") not in SKIP and (r.get("title") or r.get("text")) and lo <= r.get("when", 0) <= hi]
    new_all = load(os.path.join(base, "app", "notif", day + ".jsonl"))
    if not new_all:
        print("新路今天还没有数据")
        return 1
    t0 = min(r["ts"] for r in new_all)
    in_win = [r for r in new_all if lo <= r["ts"] <= hi and r.get("pkg") not in SKIP and (r.get("title") or r.get("text"))]
    new_post = [r for r in in_win if r.get("ev") == "post"]
    new_seen = [r for r in in_win if r.get("ev") in ("post", "active")]   # 算「App 记到了」的行
    seen_sigs = {sig(r) for r in new_seen}

    used = set()
    both, only_old = [], []
    for o in old:
        if is_ongoing_old(o):
            # 常驻：整个时间窗里 App 出现过同 pkg+title+text 就算有
            (both if sig(o) in seen_sigs else only_old).append(o)
            continue
        hit = None
        for i, n in enumerate(new_seen):
            if i in used or sig(n) != sig(o):
                continue
            if abs(n["ts"] - o["when"]) <= MATCH_MS:
                hit = i
                break
        if hit is None:
            only_old.append(o)
        else:
            used.add(hit)
            both.append(o)
    matched_new = {id(new_seen[i]) for i in used}
    old_sigs = {sig(o) for o in old}
    only_new = [n for n in new_post if id(n) not in matched_new and not (n.get("ongoing") and sig(n) in old_sigs)]

    f = lambda t: dt.datetime.fromtimestamp(t / 1000).strftime("%H:%M:%S")
    n_act = sum(1 for r in in_win if r.get("ev") == "active")
    print(f"{day} 对比窗口 {f(lo)}–{f(hi)}（App 当天第一条记录 {f(t0)}）：老路 {len(old)} 条，"
          f"新路 post {len(new_post)} + active {n_act} 条，两路都有 {len(both)} 条")
    early = [o for o in only_old if o["when"] < t0]
    late = [o for o in only_old if o["when"] >= t0]
    print(f"老路有、App 没有 {len(only_old)} 条（其中 App 开始记录之前 {len(early)} 条，之后 {len(late)} 条——之后的要逐条看原因）：")
    for o in sorted(only_old, key=lambda r: r["when"])[:60]:
        tag = ("常驻" if is_ongoing_old(o) else "") + ("汇总" if is_summary(o) else "")
        pre = " [App开始前]" if o["when"] < t0 else ""
        print(f"  {f(o['when'])} {o['pkg']} | {norm(o.get('title'))[:30]} | {(o.get('text') or '')[:30]} | {tag or '普通'}{pre} flags={o.get('flags')}")
    print(f"只在新路 {len(only_new)} 条（老路读不到的，如被划掉或一小时内来去）：")
    for n in only_new[:40]:
        print(f"  {f(n['ts'])} {n['pkg']} | {norm(n.get('title'))[:30]} | {(n.get('text') or '')[:30]} | ongoing={n.get('ongoing')}")
    print("按应用（老/新post/都有）：")
    co, cn, cb = Counter(o["pkg"] for o in old), Counter(n["pkg"] for n in new_post), Counter(o["pkg"] for o in both)
    for pkg in sorted(set(co) | set(cn), key=lambda p: -(co[p] + cn[p])):
        print(f"  {pkg:40s} 老 {co[pkg]:3d} 新 {cn[pkg]:3d} 都有 {cb[pkg]:3d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
