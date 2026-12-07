#!/usr/bin/env python3
"""把时间线 profile.json 里的地点同步到手机「个人记录」App 的 config.places（拍照策略用）。

  PHONE_ID=main python3 sync_places.py [--dry]

规则：
- profile.json 来自「个人记录整理」会话维护的 <时间线目录>/profile.json（时间线目录 = paths.tl_root），本脚本只读它。
- kind=home 的不同步（家另有 home_lat/home_lon/home_radius 一套，在家停拍）；kind=work → work（公司，拍得最慢）；其余 → known。
- scripts/places_extra.json：眼镜线自己补的地点（profile.json 还没有的，如临时去的活动地点），同名以 profile 为准；带 expires 的是临时地点，到期自动不再同步。
- 公司的 Wi-Fi 名读配置 phone.work_wifi（定位旧了才用来判断在公司）：WIFI 表。
- 只有和手机上现在的 places 不一样才写，写了就在手机时间轴留 config/change（who=adb）。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import base64
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402
if __name__ == "__main__":
    PC.need_phone("sync_places")     # 没配手机就在这里干净退出（下面 import app、读数据盘路径都在它之后）
import app  # noqa: E402

PROFILE = os.path.join(PC.tl_root(), "profile.json")
EXTRA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "places_extra.json")   # 眼镜线自己补的地点（profile.json 里还没有的；同名以 profile 为准）
WIFI = {"公司": list(prconfig.get("phone.work_wifi") or [])}   # 公司的 Wi-Fi 名读配置 phone.work_wifi（可空）


def build():
    prof = json.load(open(PROFILE, encoding="utf-8"))
    out = []
    have = {p.get("name") for p in prof.get("places", [])}
    extra = []
    try:
        import datetime
        today = datetime.date.today().isoformat()
        # 临时地点带 expires（YYYY-MM-DD，当天之前有效，到那天就不再同步，下次同步自动从手机上拿掉），免得一次性去的地方慢慢变成常去地点
        extra = [p for p in json.load(open(EXTRA, encoding="utf-8")) if p.get("name") not in have and (not p.get("expires") or today < p["expires"])]
    except FileNotFoundError:
        pass
    for p in list(prof.get("places", [])) + extra:
        kind = p.get("kind")
        if kind == "home":
            continue
        if p.get("lat") is None or p.get("lon") is None:
            continue
        out.append({"name": p["name"], "kind": "work" if kind == "work" else "known",
                    "lat": round(float(p["lat"]), 6), "lon": round(float(p["lon"]), 6),
                    "radius": int(p.get("radius", 300)), "ssids": WIFI.get(p["name"], [])})
    return out


def main():
    if not os.path.exists(PROFILE):
        print(f"[跳过] sync_places：没有 {PROFILE}（时间线里还没整理出地点），不同步")
        return 0
    want = build()
    cur = app.call("get_config")
    have = (cur.get("config") or cur).get("places") if isinstance(cur, dict) else None
    if have == want:
        print("手机上的标记点已是最新（%d 个）：%s" % (len(want), "、".join(p["name"] for p in want)))
        return 0
    print("要写入 %d 个标记点：%s" % (len(want), json.dumps(want, ensure_ascii=False)))
    if "--dry" in sys.argv:
        return 0
    arg = "b64:" + base64.b64encode(json.dumps({"places": want}, ensure_ascii=False).encode("utf-8")).decode("ascii")
    r = app.call("set_config", arg)
    print(json.dumps(r, ensure_ascii=False)[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
