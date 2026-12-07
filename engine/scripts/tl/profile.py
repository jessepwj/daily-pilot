"""profile：本人的常识——哪些坐标是家、公司，哪些路线固定是什么出行方式。存 <外接硬盘>/个人记录/时间线/profile.json，本人说一句「这里是 XX」我就往里加一条。
没有这份文件时自动建一份空的（places、routes 都是空表）：家、公司的坐标和固定路线是个人内容，代码里不带任何人的默认值（2026-10-20 通用化第 5 步；
以前这里写着林知的家和公司，新装的机器没有 profile.json 就会把他的坐标写进去）。

文件里的结构（有这份文件的人照这个写；这台机器上已有的 profile.json 一个字不用改）：
  places：[{"name": "家", "detail": "小区或大楼名", "kind": "home"（或 work 等），"lat": 纬度, "lon": 经度, "radius": 半径米（缺省 250）, "note": "谁什么时候说的"}]
  routes：[{"between": ["home", "work"], "mode": "开车", "note": "…"}]      between 写两个地点的 kind；这两类地点之间的移动按 mode 判断出行方式
"""
import copy
import math
import os

from . import core

PATH = os.path.join(core.TL_ROOT, "profile.json")
DEFAULT = {"places": [], "routes": []}


def load():
    p = core.load_json(PATH)
    if p is None:
        core.save_json(PATH, DEFAULT, indent=1)
        p = copy.deepcopy(DEFAULT)
    return p


def _dist(a, b):
    k = math.pi / 180
    x = (b[1] - a[1]) * k * math.cos((a[0] + b[0]) / 2 * k)
    return math.hypot(x, (b[0] - a[0]) * k) * 6371000


def match_place(lat, lon, prof=None):
    prof = prof or load()
    best = None
    for p in prof["places"]:
        d = _dist((lat, lon), (p["lat"], p["lon"]))
        if d <= p.get("radius", 250) and (best is None or d < best[0]):
            best = (d, p)
    return best[1] if best else None


def route_mode(kind_a, kind_b, prof=None):
    prof = prof or load()
    for r in prof["routes"]:
        if sorted(r["between"]) == sorted([kind_a, kind_b]) and kind_a != kind_b:
            return r["mode"]
    return None
