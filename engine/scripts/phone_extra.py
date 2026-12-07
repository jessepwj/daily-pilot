#!/usr/bin/env python3
"""phone_extra：不碰界面，用 adb 查通话记录、短信、当天新增照片视频，给日报和时间线用。
通话号码、短信内容都拉。分两份存：
  <数据根>/extra/YYYY-MM-DD.json      统计（通话的类型、时长、时间、联系人名；短信条数；照片视频文件名、时间、大小），长期留
  <数据根>/extra/raw/YYYY-MM-DD.json  原文（通话号码、短信发件人和正文），只留 15 天，由 retention.py 清理
手机系统里的短信和通话记录不删（体积小，验证码、银行短信也在里面），只拉副本。
用法：PHONE_ID=main python3 scripts/phone_extra.py 2026-10-14
"""
import datetime as dt, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
C = PC.device(required=False)    # 没配手机时是占位，下面 __main__ 里先 PC.need_phone 干净退出
D = PC.adb_target(C)
CALL_TYPE = {1: "接入", 2: "拨出", 3: "未接", 5: "拒接", 6: "拦截"}


def sh(c, t=60):
    return subprocess.run([ADB, "-s", D, "shell", c], capture_output=True, text=True, timeout=t).stdout


def rows(uri, proj, where, sort="date ASC"):
    out = sh(f"content query --uri {uri} --projection {proj} --where \"{where}\" --sort \"{sort}\"")
    res = []
    for blk in re.split(r"(?m)^Row: \d+ ", out)[1:]:   # 短信正文可能带换行，按「Row:」切块而不是按行
        res.append(dict(re.findall(r"(\w+)=(.*?)(?:, (?=\w+=)|$)", blk.strip(), re.S)))
    return res


def collect(day):
    a = dt.datetime.strptime(day, "%Y-%m-%d")
    b = a + dt.timedelta(days=1)
    ms = lambda x: int(x.timestamp() * 1000)
    calls, raw_calls = [], []
    for r in rows("content://call_log/calls", "type:duration:date:name:number", f"date>={ms(a)} AND date<{ms(b)}"):
        try:
            nm = "" if r.get("name") in (None, "NULL") else r["name"]
            calls.append({"time": dt.datetime.fromtimestamp(int(r["date"]) / 1000).strftime("%H:%M"),
                          "type": CALL_TYPE.get(int(r["type"]), "其他"), "sec": int(r["duration"]), "name": nm})
            raw_calls.append({"t": int(r["date"]) // 1000, "type": CALL_TYPE.get(int(r["type"]), "其他"), "sec": int(r["duration"]),
                              "name": nm, "number": "" if r.get("number") in (None, "NULL") else r["number"]})
        except (KeyError, ValueError):
            pass
    sms, raw_sms = {"收": 0, "发": 0}, []
    for r in rows("content://sms/", "address:body:type:date", f"date>={ms(a)} AND date<{ms(b)}"):
        if r.get("type") == "1":
            sms["收"] += 1
        elif r.get("type") in ("2", "4"):
            sms["发"] += 1
        try:
            raw_sms.append({"t": int(r["date"]) // 1000, "dir": "收" if r.get("type") == "1" else "发",
                            "addr": r.get("address", ""), "body": r.get("body", "")})
        except (KeyError, ValueError):
            pass
    media = []
    out = sh(f"find /sdcard/DCIM /sdcard/Pictures /sdcard/Movies -type f -newermt '{day} 00:00:00' ! -newermt '{b:%Y-%m-%d} 00:00:00' "
             f"! -name '.*' -exec stat -c '%Y|%s|%n' {{}} +")
    for ln in out.splitlines():
        t, s, n = (ln.split("|", 2) + ["", ""])[:3]
        if t.isdigit() and n.lower().endswith((".jpg", ".jpeg", ".png", ".mp4", ".mov", ".heic", ".webp")):
            media.append({"time": dt.datetime.fromtimestamp(int(t)).strftime("%H:%M"), "bytes": int(s), "name": os.path.basename(n),
                          "dir": os.path.dirname(n).replace("/sdcard/", "")})
    return ({"day": day, "calls": calls, "sms": sms, "media": sorted(media, key=lambda m: m["time"])},
            {"day": day, "calls": raw_calls, "sms": raw_sms})


def base_dir():
    return PC.phone_base(C)    # 数据目录名取设备清单里的 label（和 app_pull、capture_pull 同一个）


if __name__ == "__main__":
    PC.need_phone("phone_extra")
    day = sys.argv[1] if len(sys.argv) > 1 else dt.date.today().isoformat()
    # 2026-10-15：日报（daily.py）撤了以后，这个脚本改由 midday.py 和 run_understand.py 调。手机不在线时 adb 什么都不返回，
    # 不能拿「空」去盖掉已经查到的通话和短信。
    try:
        alive = bool(sh("getprop ro.product.model", 20).strip())
    except (subprocess.TimeoutExpired, OSError):
        alive = False
    if not alive:
        sys.exit("手机连不上（adb 没有返回），不查也不写，保留已有的")
    data, raw = collect(day)
    d = os.path.join(base_dir(), "extra")
    out_p = os.path.join(d, f"{day}.json")
    old = {}
    try:
        old = json.load(open(out_p, encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if not (data["calls"] or data["sms"]["收"] or data["sms"]["发"] or data["media"]) and (old.get("calls") or (old.get("sms") or {}).get("收") or (old.get("sms") or {}).get("发") or old.get("media")):
        sys.exit("这次查到的全是空的，已有的有内容：多半是手机没回话，不覆盖")
    os.makedirs(os.path.join(d, "raw"), exist_ok=True)
    json.dump(data, open(out_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(raw, open(os.path.join(d, "raw", f"{day}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(day, "通话", len(data["calls"]), "短信", data["sms"], "新增照片视频", len(data["media"]))
