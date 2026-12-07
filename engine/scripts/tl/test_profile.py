"""test_profile：tl/profile.py 的离线测试（2026-10-20 通用化第 5 步）。全在临时目录里跑，不碰外接硬盘上的真数据（profile.PATH 换成临时文件），坐标都是虚构的。
  一、默认值是空的：DEFAULT 里没有任何地点和路线，代码里也没有写死的坐标；
  二、没有 profile.json 时 load() 建一份空表，返回的不是模块里的 DEFAULT 本身（改返回值不牵连默认值）；
  三、已有的 profile.json 原样读出来，match_place / route_mode 照旧（有地点能命中、没有就是 None）。
  cd scripts && python3 -m tl.test_profile
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tl import profile  # noqa: E402

FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILED.append(name)


TMP = tempfile.mkdtemp(prefix="test_profile_")
profile.PATH = os.path.join(TMP, "profile.json")

# ---- 一、默认值是空的
check("DEFAULT 是空的 places 和 routes（通用结构保留，没有任何人的地点）", profile.DEFAULT == {"places": [], "routes": []})
src = open(profile.__file__, encoding="utf-8").read()
check("profile.py 里没有写死的经纬度（小数点后 3 位以上的数字）", not re.search(r"\d{2,3}\.\d{3,}", src))

# ---- 二、没有 profile.json
check("测试前临时目录里没有 profile.json", not os.path.exists(profile.PATH))
got = profile.load()
check("没有 profile.json：load() 返回空表", got == {"places": [], "routes": []})
check("没有 profile.json：写出一份空表文件", json.load(open(profile.PATH, encoding="utf-8")) == {"places": [], "routes": []})
check("返回值不是模块里的 DEFAULT 本身", got is not profile.DEFAULT and got["places"] is not profile.DEFAULT["places"])
got["places"].append({"name": "调用方加的"})
check("调用方改返回值，不牵连 DEFAULT", profile.DEFAULT == {"places": [], "routes": []})
os.remove(profile.PATH)
check("空表：match_place 是 None、route_mode 是 None", profile.match_place(30.0, 104.0) is None and profile.route_mode("home", "work") is None)

# ---- 三、已有 profile.json
fixture = {"places": [{"name": "甲地", "detail": "测试大楼", "kind": "home", "lat": 30.0, "lon": 104.0, "radius": 300, "note": "虚构"},
                      {"name": "乙地", "detail": "测试园区", "kind": "work", "lat": 30.01, "lon": 104.0, "radius": 100, "note": "虚构"}],
           "routes": [{"between": ["home", "work"], "mode": "开车", "note": "虚构"}], "routine": {"source": "保留不认识的键"}}
json.dump(fixture, open(profile.PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
check("已有 profile.json：原样读出（含不认识的键），不被默认值覆盖", profile.load() == fixture)
check("match_place：半径内命中、半径外 None", (profile.match_place(30.0005, 104.0) or {}).get("name") == "甲地" and profile.match_place(30.005, 104.0) is None
      and (profile.match_place(30.01, 104.0005) or {}).get("name") == "乙地")
check("route_mode：两种 kind 之间有规则返回出行方式，顺序无关；同 kind 或没规则是 None",
      profile.route_mode("home", "work") == "开车" and profile.route_mode("work", "home") == "开车" and profile.route_mode("home", "home") is None and profile.route_mode("home", "x") is None)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILED)} 项失败" if FAILED else "\n全部通过")
sys.exit(1 if FAILED else 0)
