"""core：路径、事件的统一格式和小工具。

事件 = 一条 dict：
  id      字符串，当天内唯一（finalize 时按 lane 前缀加序号分配）
  lane    泳道：位置 / 手机 / 录音 / 对话 / 通话短信 / 通知 / 微信 / 电脑 / 活动 / 画面（眼镜照片，看图后由 skel/photos.py 写进 inbox）
  kind    类型：stay move app screen speech ambient talk call sms notify wechat walk photo ……
  title   一句话标题（图上显示）
  detail  可选，更长的说明（点开才看）
  s, e    距当天 0 点的秒数；点事件 s == e；跨零点的截到 [0, 86400]
  place   可选，发生地点
  cat     可选，应用类别（手机泳道的配色用）
  imp     重要度：0 噪音（默认折叠）、1 普通、2 要紧、3 当天核心
  meta    可选 dict，放来源自己的字段（包名、坐标、原文位置……）
"""
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import devices  # noqa: E402
import prconfig  # noqa: E402

# 路径都从 prconfig 取（paths.*）：DISK = 数据目录；PHONES = 手机数据根；TL_ROOT = 时间线目录；VAULT = 知识库根（没配 = ""，写回、知识库查询那些功能就关着）。
# 保持是模块里的普通变量、调用时现取：测试会把 core.DISK / core.TL_ROOT 换成临时目录。
# 环境变量 SKEL_TL_ROOT 只给整套重跑、测试用：换成拷贝出来的「时间线」目录，events、html、inbox、people、profile 和理解目录都跟着走，不动正式产物（prconfig 认它，paths.tl_root 的旧环境变量别名）。
DISK = prconfig.path("paths.data_root")
PHONES = prconfig.path("paths.phones_root")
TL_ROOT = prconfig.path("paths.tl_root")
VAULT = prconfig.path("paths.vault")
LANES = ["位置", "手机", "录音", "对话", "通话短信", "通知", "微信", "电脑", "活动", "画面"]
LANE_CODE = {"位置": "loc", "手机": "app", "录音": "rec", "对话": "talk", "通话短信": "tel", "通知": "ntf", "微信": "wx", "电脑": "pc", "活动": "act", "画面": "pic"}


def understand_root():
    """<时间线>/理解（账本、学习记录、各天的整理产物）。环境变量 SKEL_UNDERSTAND_ROOT 可以单独换（skel/photos.py、material.py、recent.py 的 UNDERSTAND_ROOT 同一个口径）；
    不设就跟着 TL_ROOT 走。每次现取，测试里换了 TL_ROOT 也跟着变。"""
    return os.environ.get("SKEL_UNDERSTAND_ROOT") or os.path.join(TL_ROOT, "理解")


def disk_ok():
    """数据目录能不能用（不退出）：返回 "" 或一句说清的问题。数据目录在 /Volumes/ 下才要求是挂载点，普通目录存在就行。"""
    return prconfig.disk_problem(DISK)


def need_disk():
    """数据目录不能用就退出；普通目录不存在时建出来（新用户第一次运行）。"""
    msg = prconfig.disk_problem(DISK, create=True)
    if msg:
        sys.exit(msg)


def phone_base(key="main"):
    """某台手机的数据根：<数据目录>/个人记录/手机/<机型>（机型名取手机清单的 label）；没配手机时是 <手机数据根>/<key>（目录不会存在，手机那条线画灰）。"""
    devs = devices.all_devices()
    if not devs:
        return os.path.join(PHONES, key)
    return os.path.join(PHONES, devs[key]["label"])


def day0(day):
    return dt.datetime.strptime(day, "%Y-%m-%d").timestamp()


def sod(ts, day):
    """epoch 秒 → 距当天 0 点的秒数。"""
    return ts - day0(day)


def hhmm(sec):
    sec = max(0, min(86400, int(sec)))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}"


def mk(lane, kind, title, s, e=None, **kw):
    ev = {"lane": lane, "kind": kind, "title": title, "s": int(round(s)), "e": int(round(s if e is None else e))}
    ev["imp"] = kw.pop("imp", 1)
    for k, v in kw.items():
        if v not in (None, "", {}):
            ev[k] = v
    return ev


def clamp(ev):
    ev["s"], ev["e"] = max(0, min(86400, ev["s"])), max(0, min(86400, ev["e"]))
    return ev


def finalize(events):
    """按时间排序、截到当天、分配 id。"""
    evs = [clamp(e) for e in events if e["e"] >= 0 and e["s"] <= 86400]
    evs.sort(key=lambda e: (e["s"], e["e"], e["lane"]))
    used = set()
    for e in evs:   # 编号按「泳道+开始时刻」取，增删别的事件不会让它变，叙述里引用的编号重新生成后仍然有效
        base = f"{LANE_CODE.get(e['lane'], 'x')}{e['s'] // 3600:02d}{e['s'] % 3600 // 60:02d}"
        eid, k = base, 0
        while eid in used:
            k += 1
            eid = base + "abcdefghijklmnopqrstuvwxyz"[(k - 1) % 26] + (str(k // 26) if k > 26 else "")
        used.add(eid)
        e["id"] = eid
    return evs


def load_json(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(p, obj, indent=None):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, p)


def events_path(day):
    return os.path.join(TL_ROOT, "events", f"{day}.json")


def log(msg):
    import time
    print(time.strftime("%H:%M:%S"), msg, flush=True)
