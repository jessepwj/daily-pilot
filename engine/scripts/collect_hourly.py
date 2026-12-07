#!/usr/bin/env python3
"""collect_hourly：每小时一次，从手机读两样「不攒在手机上、要定时取」的东西，存到数据盘（不用太频繁，一小时以上一次）：

  1. 通知（10-15 18:20 起停用，改由手机 App 抓，见 tl/sources.py）：读系统通知列表（通知栏里现有的），新出现的追加到 <数据根>/notifications/YYYY-MM-DD.jsonl（原文，保留 15 天）。
     微信（含分身）不拉：微信聊天走电脑端，不在手机重复拉。系统类和后台工具的常驻通知也不存。
  2. 步数：读系统计步服务，今天的总步数和每段走路（起止时间、步数、模式）→ <数据根>/steps/bouts/YYYY-MM-DD.json，
     同时把当天总步数追加进 steps/steps.csv（日报沿用）。计步服务每天零点清零，所以每小时 55 分读一次，把 23:55 的也收进来。

全是后台 adb 命令：不亮屏、不开任何应用、几 KB 流量。手机连不上就跳过，下小时再来。
读完顺手把「今天」的时间线重出一遍（不调任何模型：通知分类是纯规则，叙述沿用骨架 noon 稿，没有就不写概述；MiniMax 只做转文字）。白天随时能看到到现在为止的一天。
用法：PHONE_ID=main python3 scripts/collect_hourly.py [--dry-run]
"""
import csv
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402

C = PC.need_phone("collect_hourly")      # 没配手机就在 import tl 之前干净退出（--dry-run 也一样）
from tl import core, phone  # noqa: E402

DRY = "--dry-run" in sys.argv
SKIP_PKGS = {"com.tencent.mm"}                     # 微信不从手机拉
SKIP_ONGOING_PKGS = {"com.mendhak.gpslogger", "com.tailscale.ipn", "com.android.soundrecorder", "android",
                     "com.miui.securitycenter", "com.xiaomi.mi_connect_service", "com.xiaomi.aicr", "com.miui.notification",
                     "com.android.systemui", "com.miui.powerkeeper"}


def day_of(ms):
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d")


def collect_notifications(base):
    notes = phone.read_notifications()
    if not notes:
        core.log("通知列表是空的或没读到")
    new_by_day, kept = {}, 0
    for n in notes:
        if n["pkg"] in SKIP_PKGS or n["user"] != "0" and n["pkg"] == "com.tencent.mm":
            continue
        if n["pkg"] in SKIP_ONGOING_PKGS:
            continue
        if "GROUP_SUMMARY" in n["flags"] and not n["text"]:
            continue
        if not (n["title"] or n["text"]):
            continue
        day = day_of(n["when"]) if n["when"] else dt.date.today().isoformat()
        new_by_day.setdefault(day, []).append(n)
    total_new = 0
    for day, items in new_by_day.items():
        p = os.path.join(base, "notifications", f"{day}.jsonl")
        seen = set()
        if os.path.exists(p):
            for ln in open(p, encoding="utf-8"):
                try:
                    r = json.loads(ln)
                    seen.add((r["key"], r["when"], r["text"]))
                except (ValueError, KeyError):
                    pass
        fresh = [n for n in items if (n["key"], n["when"], n["text"]) not in seen]
        if not fresh:
            continue
        total_new += len(fresh)
        if not DRY:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            now = dt.datetime.now().isoformat(timespec="seconds")
            with open(p, "a", encoding="utf-8") as f:
                for n in sorted(fresh, key=lambda x: x["when"]):
                    f.write(json.dumps(dict(n, seen=now), ensure_ascii=False) + "\n")
    core.log(f"通知：列表里 {len(notes)} 条，新存 {total_new} 条")
    if not DRY:   # 记下这次采集的时刻：时间线用它判断哪些时段「没采集过」画成灰色
        import time
        os.makedirs(os.path.join(base, "notifications"), exist_ok=True)
        with open(os.path.join(base, "notifications", ".runs.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 1)}) + "\n")


def collect_steps(base):
    st = phone.read_steps()
    if not st:
        core.log("步数：没读到计步服务")
        return
    day = dt.date.today().isoformat()
    p = os.path.join(base, "steps", "bouts", f"{day}.json")
    old = core.load_json(p, {"bouts": []})
    seen = {b[0]: b for b in old.get("bouts", [])}
    for b in st["bouts"]:
        seen[b[0]] = b
    out = {"day": day, "total": max(st["total"], old.get("total", 0)), "walk": st["walk"], "run": st["run"],
           "treadmill": st["treadmill"], "bouts": sorted(seen.values()), "read": dt.datetime.now().isoformat(timespec="seconds")}
    core.log(f"步数：今天 {out['total']} 步，{len(out['bouts'])} 段")
    if DRY:
        return
    core.save_json(p, out)
    csv_p = os.path.join(base, "steps", "steps.csv")
    last = None
    if os.path.exists(csv_p):
        for r in csv.DictReader(open(csv_p, encoding="utf-8")):
            if r.get("day") == day and (r.get("steps") or "").isdigit():
                last = int(r["steps"])
    if last != out["total"]:
        new = not os.path.exists(csv_p)
        os.makedirs(os.path.dirname(csv_p), exist_ok=True)
        with open(csv_p, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "day", "steps", "kcal", "active_min", "note"])
            w.writerow([dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), day, out["total"], "", "", "计步服务"])


def main():
    PC.need_disk()
    if not phone.connect():
        core.log("手机连不上，下小时再来")
        return 2
    base = PC.phone_base(C)
    # 10-15 18:20 通知改由手机 App 的通知监听抓（app/notif，含被划掉的和常驻快照），这里只剩步数；要退回旧路就把 collect_notifications 加回来
    for fn in (collect_steps,):
        try:
            fn(base)
        except Exception as e:
            core.log(f"{fn.__name__} 出错：{type(e).__name__}: {e}")
    if not DRY and "--no-build" not in sys.argv:
        try:
            from tl import build as tlb
            data = tlb.build(dt.date.today().isoformat(), C["key"], narrate="keep")
            from tl import view
            view.write(data)
        except ImportError:
            pass
        except (Exception, SystemExit) as e:
            core.log(f"今天的时间线没出来：{type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
