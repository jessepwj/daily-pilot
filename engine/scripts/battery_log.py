#!/usr/bin/env python3
"""battery_log：每 15 分钟读一次手机的电量，追加到 scratch/remote/battery_series.csv。
只读电量（dumpsys battery），不改手机任何设置。由定时任务（job 名 phone-battery-log）每 15 分钟调用一次。

用法：
  python3 scripts/battery_log.py            记录一次（launchd 用）
  python3 scripts/battery_log.py --summary  看最近一段「ac、usb 都是 false」的连续段：掉电、时长、每小时掉电、整点电量

csv 列：time,level,ac,usb,temp,state
  state=ok 读数正常；unreachable 连不上或解析失败（level/ac/usb/temp 留空）；baseline 是基线日志里的手工数据点。
  temp 单位 0.1℃。时间是本地时间 YYYY-MM-DD HH:MM:SS。
"""
import csv
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402  按环境变量 PHONE_ID 选机（不设是 main）
import prconfig  # noqa: E402
ADB = prconfig.tool("adb")
_C = PC.device(required=False)
TIMEOUT = 10  # 秒，connect 和 dumpsys 各自的超时
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV = os.path.join(ROOT, "scratch", "remote", f"battery_series{_C['suffix']}.csv")
HEADER = ["time", "level", "ac", "usb", "temp", "state"]
BASELINE = []      # 建表时可以预先写入的手工数据点（state=baseline），新用户没有
FMT = "%Y-%m-%d %H:%M:%S"


def read_battery():
    """返回 {level, ac, usb, temp}；连不上或解析失败返回 None。"""
    dev = PC.adb_target(_C, ADB, timeout=TIMEOUT)    # 按 phone.connect.order（USB、局域网、私网）选在线的；网络地址会先 adb connect
    try:
        r = subprocess.run([ADB, "-s", dev, "shell", "dumpsys", "battery"],
                           capture_output=True, text=True, timeout=TIMEOUT)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0:
        return None

    def find(pat):
        m = re.search(pat, r.stdout, re.M)
        return m.group(1) if m else None

    level = find(r"^[ \t]*level:[ \t]*(\d+)[ \t\r]*$")
    ac = find(r"^[ \t]*AC powered:[ \t]*(true|false)[ \t\r]*$")
    usb = find(r"^[ \t]*USB powered:[ \t]*(true|false)[ \t\r]*$")
    temp = find(r"^[ \t]*temperature:[ \t]*(-?\d+)[ \t\r]*$")
    if level is None or ac is None or usb is None:
        return None
    return {"level": level, "ac": ac, "usb": usb, "temp": temp or ""}


def record():
    now = datetime.now().strftime(FMT)
    info = read_battery()
    if info:
        row = [now, info["level"], info["ac"], info["usb"], info["temp"], "ok"]
    else:
        row = [now, "", "", "", "", "unreachable"]

    os.makedirs(os.path.dirname(CSV), exist_ok=True)
    new = not os.path.exists(CSV) or os.path.getsize(CSV) == 0
    with open(CSV, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(HEADER)
            if not _C["suffix"]:
                w.writerows(BASELINE)
        w.writerow(row)
    print(",".join(row), flush=True)


def load_rows():
    if not os.path.exists(CSV):
        return []
    rows = []
    with open(CSV, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                t = datetime.strptime(r["time"], FMT)
            except (KeyError, TypeError, ValueError):
                continue
            rows.append({"t": t, "level": r.get("level") or "", "ac": r.get("ac") or "",
                         "usb": r.get("usb") or "", "state": r.get("state") or ""})
    rows.sort(key=lambda x: x["t"])
    return rows


def last_unplugged_segment(rows):
    """最近一段「ac 和 usb 都是 false」的连续段。充电中的行把段切断；unreachable 行不算数也不切断。
    返回 (段内的读数列表, 切断它的充电行或 None)，没有则返回 (None, None)。"""
    segs = []  # 每项 [rows, closer]
    cur = None
    for r in rows:
        if r["level"] == "" or r["state"] == "unreachable":
            continue
        if r["ac"] == "true" or r["usb"] == "true":
            if cur is not None:
                segs.append([cur, r])
                cur = None
            continue
        if r["ac"] == "false" and r["usb"] == "false":
            if cur is None:
                cur = []
            cur.append(r)
    if cur is not None:
        segs.append([cur, None])
    if not segs:
        return None, None
    return segs[-1][0], segs[-1][1]


def summary():
    rows = load_rows()
    seg, closer = last_unplugged_segment(rows)
    if not seg:
        print("没有「ac 和 usb 都是 false」的连续段，说明目前没有拔电记录。")
        return

    s, e = seg[0], seg[-1]
    start_t, end_t = s["t"], e["t"]
    sl, el = int(s["level"]), int(e["level"])
    drop = sl - el
    hours = (end_t - start_t).total_seconds() / 3600
    unreach = [r for r in rows if r["state"] == "unreachable" and start_t <= r["t"] <= end_t]

    print("最近一段拔电连续记录（ac、usb 都是 false）")
    print(f"起点：{start_t.strftime(FMT)}  电量 {sl}%")
    print(f"终点：{end_t.strftime(FMT)}  电量 {el}%")
    print(f"掉电：{drop} 个百分点")
    print(f"时长：{hours:.2f} 小时（读数 {len(seg)} 条）")
    if hours > 0:
        print(f"平均每小时掉电：{drop / hours:.2f} 个百分点/小时")
    else:
        print("平均每小时掉电：无（只有一个读数，时长为 0）")
    if closer is not None:
        print(f"状态：已结束，{closer['t'].strftime(FMT)} 起充电（ac 或 usb 为 true）")
    else:
        print("状态：进行中（最新读数仍是拔电）")
    if unreach:
        print(f"区间内连不上的记录：{len(unreach)} 条（已跳过，不计入）")

    print("\n整点电量（每个整点取区间内最近的读数，前后 10 分钟内有效）：")
    h = start_t.replace(minute=0, second=0, microsecond=0)
    if h < start_t:
        h += timedelta(hours=1)
    found = False
    while h <= end_t:
        found = True
        best = min(seg, key=lambda r: abs((r["t"] - h).total_seconds()))
        diff = abs((best["t"] - h).total_seconds())
        if diff <= 600:
            print(f"  {h.strftime('%H:00')}  读数 {best['t'].strftime('%H:%M:%S')}  电量 {best['level']}%")
        else:
            print(f"  {h.strftime('%H:00')}  附近无读数")
        h += timedelta(hours=1)
    if not found:
        print("  区间内没有整点（不满一个整点）。")


if __name__ == "__main__":
    if "--summary" in sys.argv[1:]:
        summary()
    else:
        PC.need_phone("battery_log")      # 没配手机：「[跳过] …没配手机」退出码 0（--dry-run 同）
        if "--dry-run" in sys.argv[1:]:
            print(f"[dry-run] 会读 {_C['name']} 的电量（adb 目标 {PC.adb_targets(_C)}），追加到 {CSV}")
        else:
            record()
