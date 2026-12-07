#!/usr/bin/env python3
"""test_coverage_lines：电脑线、眼镜（画面泳道）交的覆盖说明怎么变成泳道上的灰色（tl/coverage.py line_gaps，tl/view.py render_day 刷新）。
全部在临时目录里跑，不碰外接硬盘上的真数据（core.DISK 换成临时目录）。
  cd scripts && python3 tl/test_coverage_lines.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import re
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
from tl import core, coverage, view  # noqa: E402

TMP = tempfile.mkdtemp(prefix="tl-cov-lines-")
core.DISK = TMP
# 「今天」钉在一个和下面所有测试日期都不同的日子：coverage 对今天只算到现在（cutoff），测试日期碰上真实的今天就会失败
# （2026-10-18 那天 3 项因此失败）。要测「今天」的情况都显式传 cutoff。
_FixedDate = type("_FixedDate", (coverage.dt.date,), {"today": classmethod(lambda cls: cls(2026, 9, 1))})
coverage.dt = type(sys)("dt_fixed")
coverage.dt.__dict__.update({k: getattr(__import__("datetime"), k) for k in dir(__import__("datetime")) if not k.startswith("__")})
coverage.dt.date = _FixedDate
FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def put(line, day, obj):
    p = os.path.join(TMP, "个人记录", line, "覆盖", f"{day}.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(obj, open(p, "w", encoding="utf-8"), ensure_ascii=False)


def pc(day, covered, gaps=(), covered_to="24:00", until=None):
    put("电脑", day, {"line": "电脑", "date": day, "window": {"covered_to": covered_to, "until": until}, "covered": covered, "gaps": list(gaps), "quiet": []})


def cov(frm, to, what="本人发给 AI 的话", comp="full"):
    return {"from": frm, "to": to, "what": what, "completeness": comp}


LONG = "读取失败：PermissionError: [Errno 1] Operation not permitted: '/Users/linzhi/Documents/Knowledge/my-vault/wiki/log.md'（再加一段很长的说明，" + "字" * 200 + "）"

# ---------- 电脑
D = "2026-10-15"
pc(D, [cov("00:00", "24:00"), cov("00:00", "24:00", "Ego 浏览")],
   [{"from": "00:00", "to": "11:14", "what": "键鼠闲置、锁屏", "why": "采样器 11:14 才开始记", "evidence": "前台软件区间"},
    {"from": "00:00", "to": "24:00", "what": "来源「vault」", "why": LONG, "evidence": None},
    {"from": "13:00", "to": "13:05", "what": "前台软件区间", "why": "只有 5 分钟，不画", "evidence": None}])
g = coverage.line_gaps(D)["电脑"]
check("电脑：整天都有来源覆盖 → 没有「没拿到」的灰；没拿到的来源（gaps）画成浅一档的 part，带 what 和 why", [x.get("kind") for x in g] == ["part", "part"] and g[0]["what"] == "键鼠闲置、锁屏" and (g[0]["s"], g[0]["e"]) == (0, 11 * 3600 + 14 * 60) and g[0]["why"] == "采样器 11:14 才开始记", str(g))
check("电脑：原因原样不截断（超过 160 字的 why 全留着）；短于 20 分钟的缺口不画", g[1]["why"] == LONG and len(g[1]["why"]) > 200 and all(x["e"] - x["s"] >= 1200 for x in g), str(len(g[1]["why"])))

D2 = "2026-10-14"
pc(D2, [cov("00:00", "12:30"), cov("00:00", "12:30", "前台软件区间", "none"), cov("00:00", "09:00", "Ego 浏览", "partial")], covered_to="12:30", until="12:30")
g = coverage.line_gaps(D2)["电脑"]
check("电脑：午间那次只交到 12:30 → 12:30 之后是「没交」的灰，原因写明只交到 12:30", [(x["s"], x["e"], x.get("kind", "")) for x in g] == [(12 * 3600 + 1800, 86400, "")] and "只交到 12:30" in g[0]["why"], str(g))

D3 = "2026-10-16"
pc(D3, [cov("00:00", "24:00", "A", "none"), cov("00:00", "24:00", "B", "none")], [{"from": "00:00", "to": "24:00", "what": "来源「claude」", "why": "读取失败：x", "evidence": None}])
g = coverage.line_gaps(D3)["电脑"]
check("电脑：covered 全是 completeness=none → 整天没拿到；原因取和这段重叠的 gaps 的 why", len(g) == 1 and (g[0]["s"], g[0]["e"]) == (0, 86400) and g[0].get("kind", "") == "" and g[0]["why"] == "读取失败：x", str(g))

D4 = "2026-10-13"
pc(D4, [cov("00:00", "24:00")], [{"from": "22:00", "to": "00:00", "what": "前台软件区间", "why": "到午夜没采到样", "evidence": None}])
check("电脑线开始之前（10-14 以前）没有这条线：不画灰、也不出现电脑泳道", "电脑" not in coverage.line_gaps(D4))
pc("2026-10-18", [cov("00:00", "24:00")], [{"from": "22:00", "to": "00:00", "what": "前台软件区间", "why": "到午夜没采到样", "evidence": None}])
g = coverage.line_gaps("2026-10-18")["电脑"]
check("电脑：gaps 的 to=00:00 当 24:00（跨到午夜）", [(x["s"], x["e"]) for x in g] == [(22 * 3600, 86400)], str(g))
g = coverage.line_gaps("2026-10-19", 3 * 3600)["电脑"]
check("电脑：这天没交覆盖说明（电脑线还没交）→ 整天灰，今天只算到 cutoff", [(x["s"], x["e"]) for x in g] == [(0, 3 * 3600)] and "还没交" in g[0]["why"], str(g))

# ---------- 眼镜（画面）
G = "2026-10-16"
put("眼镜", G, {"date": G, "periods": [
    {"s": 0, "e": 28814, "state": "unknown", "reason": "手机端当天首条记录之前没有数据（程序未运行或旧版本）"},
    {"s": 28814, "e": 53758, "state": "shooting", "reason": "在拍", "photos": 26, "detail": ["连不上眼镜 107 次（眼镜没开机、太远或被别的应用占着）", "眼镜忙（传输中）错过 1 次"],
     "gaps_over_25min": [{"s": 42670, "e": 51292}, {"s": 52000, "e": 52500}]},
    {"s": 53758, "e": 53800, "state": "not_shooting", "reason": "手动暂停"},
    {"s": 53800, "e": 58578, "state": "not_shooting", "reason": "在家不拍"},
    {"s": 58578, "e": 79266, "state": "shooting", "reason": "在拍", "photos": 3, "detail": []},
    {"s": 79266, "e": 86400, "state": "not_shooting", "reason": "夜间窗口外不拍"}]})
g = coverage.line_gaps(G)["画面"]
by = {(x["s"], x["e"]): x for x in g}
check("眼镜：unknown（手机端没记录）= 没拿到，原因取 reason 原文", by[(0, 28814)].get("kind", "") == "" and by[(0, 28814)]["why"] == "手机端当天首条记录之前没有数据（程序未运行或旧版本）", str(g))
check("眼镜：not_shooting = 按规矩不拍（kind=rule），原因取 reason；和「设备没拿到」分开", by[(53800, 58578)]["kind"] == "rule" and by[(53800, 58578)]["why"] == "在家不拍" and by[(79266, 86400)]["kind"] == "rule" and by[(79266, 86400)]["why"] == "夜间窗口外不拍", str(g))
check("眼镜：紧挨着、种类不同的不并（手动暂停 42 秒不够 20 分钟被丢，在家不拍单独一段）", (53758, 53800) not in by and (53800, 58578) in by and by[(53800, 58578)]["why"] == "在家不拍", str(sorted(by)))
w = by[(42670, 51292)]["why"]
check("眼镜（旧文件键 gaps_over_25min，阈值固定 25 分钟）：在拍但超过 25 分钟没收到照片的窗口 = 设备没拿到（灰），原因写明并带这个时段记到的连不上次数；短于 20 分钟的窗口不画", by[(42670, 51292)].get("kind", "") == "" and "超过 25 分钟没收到照片" in w and "连不上眼镜 107 次（眼镜没开机、太远或被别的应用占着）" in w and (52000, 52500) not in by, w)
check("眼镜：在拍的时段本身不灰（28814–42670 没有缺口）", not any(x["s"] < 42670 and x["e"] > 28814 and x["s"] != 0 for x in g), str(sorted(by)))

# 新键 photo_gaps + gap_over_s：文案里的分钟数取自写覆盖说明的一方（按拍照间隔表推的阈值），不再写死
GN = "2026-10-18"
put("眼镜", GN, {"date": GN, "periods": [
    {"s": 28800, "e": 60000, "state": "shooting", "reason": "在拍", "photos": 20, "detail": [],
     "photo_gaps": [{"s": 40000, "e": 45000}, {"s": 50000, "e": 50900}], "gap_over_s": 1800}]})
g = coverage.line_gaps(GN)["画面"]
by = {(x["s"], x["e"]): x for x in g}
check("眼镜（新键 photo_gaps）：缺口按 gap_over_s 写文案「超过 30 分钟」，短于 20 分钟的窗口不画", (40000, 45000) in by and "超过 30 分钟没收到照片" in by[(40000, 45000)]["why"] and "25 分钟" not in by[(40000, 45000)]["why"] and (50000, 50900) not in by, str(g))
put("眼镜", GN, {"date": GN, "periods": [
    {"s": 28800, "e": 60000, "state": "shooting", "reason": "在拍", "photos": 20, "detail": [], "photo_gaps": [{"s": 40000, "e": 45000}]}]})
g = coverage.line_gaps(GN)["画面"]
check("眼镜（新键缺 gap_over_s）：回落到 photo_cadence.GAP_SEC，文案不出错", any("超过 30 分钟没收到照片" in x["why"] for x in g), str(g))

G2 = "2026-10-17"
put("眼镜", G2, {"date": G2, "periods": [{"s": 0, "e": 25201, "state": "unknown", "reason": "手机端当天首条记录之前没有数据（程序未运行或旧版本）"}, {"s": 25201, "e": 28104, "state": "not_shooting", "reason": "在家不拍"}]})
g = coverage.line_gaps(G2, 31000)["画面"]
check("眼镜：覆盖说明只到 07:48（今天手机还没交后面的）→ 07:48 之后到现在也灰，写明只到几点", [x.get("kind", "") for x in g] == ["", "rule", ""] and g[2]["s"] == 28104 and "只到 07:48" in g[2]["why"], str(g))
g = coverage.line_gaps(G2, 28104 + 600)["画面"]
check("眼镜：后面没交的不足 20 分钟不画", [x.get("kind", "") for x in g] == ["", "rule"], str(g))
check("眼镜线开始之前（10-15 以前）没有这条线", "画面" not in coverage.line_gaps("2026-10-14"))
g = coverage.line_gaps("2026-10-20", 7200)["画面"]
check("眼镜：这天没有覆盖说明 → 整天灰（只算到 cutoff），写明手机端还没交", [(x["s"], x["e"]) for x in g] == [(0, 7200)] and "没有覆盖说明" in g[0]["why"], str(g))
check("line_gaps 出错不抛：覆盖说明格式坏了当没有这条泳道", (lambda: (put("电脑", "2026-10-21", {"covered": "坏的", "gaps": 5}), isinstance(coverage.line_gaps("2026-10-21"), dict))[1])())

# ---------- 页面：事件文件里存的缺口在出页面时按现有覆盖说明刷新，不改传进来的 data
def payload_of(html):
    m = re.search(r'<script type="application/json" id="payload">(.*?)</script>', html, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))["data"] if m else None


stored = {"day": D, "cutoff": 86400, "events": [], "links": [], "gaps": {"录音": [{"s": 0, "e": 3600, "why": "录音还没拉取"}], "电脑": [{"s": 0, "e": 86400, "why": "旧的"}], "画面": [{"s": 5, "e": 6, "why": "旧的画面"}]}, "lanes": core.LANES}
snap = json.dumps(stored, sort_keys=True)
out = view.render_day(stored)
pl = payload_of(out)
check("render_day：电脑、画面的缺口按现有覆盖说明刷新（换掉事件文件里旧的；这天眼镜没有覆盖说明 → 整天灰），别的泳道的缺口原样", pl["gaps"]["录音"] == stored["gaps"]["录音"] and [x["kind"] for x in pl["gaps"]["电脑"]] == ["part", "part"] and pl["gaps"]["画面"] != stored["gaps"]["画面"], str(pl["gaps"])[:300])
check("render_day：不改传进来的 data（事件文件的内容不动）", json.dumps(stored, sort_keys=True) == snap)
noap = {"day": D, "events": [], "links": []}
check("事件文件没有 gaps 字段（早期文件、测试数据）→ 不加缺口", "gaps" not in payload_of(view.render_day(noap)))
os.rename(os.path.join(TMP, "个人记录", "电脑", "覆盖", f"{D}.json"), os.path.join(TMP, "个人记录", "电脑", "覆盖", "x.json"))
pl = payload_of(view.render_day(stored))
check("覆盖说明没有 → 电脑泳道整天灰（电脑线还没交）；有缺口的变成「没拿到」", pl["gaps"]["电脑"][0]["why"].startswith("电脑线还没交") and (pl["gaps"]["电脑"][0]["s"], pl["gaps"]["电脑"][0]["e"]) == (0, 86400), str(pl["gaps"]["电脑"]))

# 页面 JS 里要认 kind
js = view._DAY_JS
check("页面脚本认缺口的 kind（rule、part）：画不同的样式、浮窗标题不同、图例分开写", 'kind==="rule"' in js and 'kind==="part"' in js and "按规矩不拍（不是设备没拿到）" in js and "gpr" in js and "gpp" in js)

print("\n" + ("全部通过" if not FAILS else f"失败 {len(FAILS)} 项"))
sys.exit(1 if FAILS else 0)
