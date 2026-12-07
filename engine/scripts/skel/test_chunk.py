#!/usr/bin/env python3
"""test_chunk：切块规则的脚本这一半（skel/chunk.py）和夜里沿用中午的块（understand.py 的 noon_plan、noon_frozen、snapshot_noon、step_block）的离线测试。
全用假数据：不碰硬盘上的真数据，不调模型；理解目录换成临时目录（SKEL_UNDERSTAND_ROOT）。

  cd scripts && python3 skel/test_chunk.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="test_chunk_")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import understand 之前
os.environ.setdefault("PHONE_ID", "main")

import understand as U  # noqa: E402
from skel import chunk as C  # noqa: E402
from skel import material as M  # noqa: E402
from tl import core  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def T(h, m=0, s=0):
    return h * 3600 + m * 60 + s


# ---------------------------------------------------------------- 假的一天
class Ctx:
    """chunk.py 只用到的那几样：sents、all_sents、segs、stays、moves、cut。"""

    def __init__(self, spec, stays=(), moves=(), cut=86400, calls=()):
        """spec：[(开始秒, 句数, 每句字数, 句间隔秒)]，每一项是一段连续说话（间隔 ≤ 180 才算同一语音段）。calls：[(开始秒, 句数, 每句字数)]，通话（各自一个文件）。"""
        rows = []
        for t0, n, ch, step in spec:
            for k in range(n):
                rows.append({"t": float(t0 + k * step), "e": float(t0 + k * step + 2), "text": "字" * ch, "src": "rec", "file": "rec.aac", "media": False, "drop": "", "who": "他人", "spk": "S1",
                             "score": None, "vs": {}})
        for ci, (t0, n, ch) in enumerate(calls):
            for k in range(n):
                rows.append({"t": float(t0 + k * 5), "e": float(t0 + k * 5 + 3), "text": "话" * ch, "src": "call", "file": f"通话录音 张三_{ci}.aac", "media": False, "drop": "", "who": "他人", "spk": "S1",
                             "score": None, "vs": {}})
        rows.sort(key=lambda r: r["t"])
        for i, r in enumerate(rows):
            r["i"] = i
        self.all_sents = self.sents = [r for r in rows if r["t"] < cut]
        self.stays, self.moves, self.cut = [dict(e, kind="stay") for e in stays], [dict(e, kind="move") for e in moves], cut
        self.segs = self._segs()

    def _segs(self):
        calls, amb = {}, []
        for r in self.sents:
            (calls.setdefault(r["file"], []) if r["src"] == "call" else amb).append(r)
        segs = [self._mk(rs, "call") for rs in calls.values()]
        cur, end = [], 0
        for r in amb:
            if cur and r["t"] - end > M.SEG_GAP:
                segs.append(self._mk(cur, "ambient"))
                cur = []
            cur.append(r)
            end = max(end, r["e"]) if len(cur) > 1 else r["e"]
        if cur:
            segs.append(self._mk(cur, "ambient"))
        segs.sort(key=lambda s: s["s"])
        for k, s in enumerate(segs):
            s["id"] = f"S{k:02d}"
        return segs

    @staticmethod
    def _mk(rs, kind):
        s, e = int(min(r["t"] for r in rs)), int(max(r["e"] for r in rs)) + 1
        return {"id": "", "kind": kind, "s": s, "e": e, "start_hms": M.hms(s), "end_hms": M.hms(e), "_rows": rs, "chars": sum(len(r["text"]) for r in rs), "n": len(rs),
                "call_type": "电话", "contact": "张三"}


def stay(s, e, title="某处"):
    return {"s": float(s), "e": float(e), "title": title, "place": title}


def move(s, e, a="甲", b="乙"):
    return {"s": float(s), "e": float(e), "title": f"{a}→{b}：开车 3.0 公里"}


def block(bid, a, b, kind="ambient", title=None, guide="导读"):
    return {"id": bid, "ranges": [[M.hms(a), M.hms(b)]], "kind": kind, "title": title or bid, "guide": guide, "who_hint": ""}


def fit(ctx, blocks, skips=(), frozen_ids=(), until=0.0):
    return C.fit(ctx, blocks, list(skips), M.assign_sentences, frozen_ids, until)


def bounds(blocks):
    """每块的 (起, 止) 秒，按时间。"""
    return sorted((M.parse_clock(b["ranges"][0][0]), M.parse_clock(b["ranges"][-1][1], True)) for b in blocks)


# ---------------------------------------------------------------- 1. 事件链：行程、通话、连续对话
# 公司长停留 → 路上 → 短停留（27 分）→ 路上 → 会场长停留
stays = [stay(T(8), T(17, 7), "公司"), stay(T(17, 43), T(18, 10), "双福二路"), stay(T(18, 47), T(22), "会场")]
moves = [move(T(17, 7), T(17, 43), "公司", "双福二路"), move(T(18, 10), T(18, 47), "双福二路", "会场")]
spec = [(T(16, 30), 20, 150, 60),                 # 公司里一段对话（16:30–16:50，3000 字）
        (T(17, 9), 8, 120, 60),                    # 路上
        (T(17, 38), 12, 120, 60),                  # 到店前后
        (T(18, 4), 30, 130, 60),                   # 停留尾到路上
        (T(18, 55), 40, 200, 60)]                  # 会场
ctx = Ctx(spec, stays, moves, calls=[(T(17, 8), 2, 2), (T(18, 45), 5, 40)])
zs = C.zones(ctx)
trips = [z for z in zs if z["kind"] == "trip"]
check("行程：两次长停留之间的路上加中途 27 分钟的短停留，连成一条（17:07–18:47）", len(trips) == 1 and trips[0]["s"] == T(17, 7) and trips[0]["e"] == T(18, 47), str([(z["s"], z["e"]) for z in trips]))
check("行程：长停留（公司 9 小时、会场 3 小时）本身不是行程", all(not (z["s"] <= T(10) < z["e"]) for z in trips))
calls_z = [z for z in zs if z["kind"] == "call"]
check("通话：每通电话一条，起止就是录音起止", len(calls_z) == 2)
us = C.units(ctx)
check("事件链表：行程把路上、停留里的 3 个语音段和两通电话连成一条", any(len(u["ids"]) >= 5 and u["s"] <= T(17, 7) and u["e"] >= T(18, 47) for u in us), str([(C.hms(u["s"]), C.hms(u["e"]), u["ids"]) for u in us]))
ctx_noon = Ctx([(T(11, 40), 10, 100, 60)], [stay(T(8), T(11, 30), "公司"), stay(T(11, 50), T(11, 59), "某店")], [move(T(11, 30), T(11, 50), "公司", "某店")], cut=T(12))
check("截止时刻前 15 分钟内还没结束的停留，当作长停留（截止以后怎么样不知道），不连进行程", [z["kind"] for z in C.zones(ctx_noon) if z["kind"] == "trip"] == ["trip"] and
      all(z["e"] <= T(11, 50) for z in C.zones(ctx_noon) if z["kind"] == "trip"))

# ---------------------------------------------------------------- 2. 可切点
cands = C.candidates(ctx, ctx.sents)
inside_trip = [c for c in cands.values() if T(17, 7) < c["T"] < T(18, 47)]
check("可切点：行程里面（17:07–18:47）一个都没有", not inside_trip, str([C.hms(c["T"]) for c in inside_trip]))
check("可切点：语音段之间的大空隙（16:50→17:07 前、18:47→18:55）在行程外面都能切", any(T(16, 50) < c["T"] <= T(17, 8) for c in cands.values()) and any(T(18, 47) <= c["T"] <= T(18, 55) for c in cands.values()))
cut_at_start = [c for c in cands.values() if c["a"] < T(17, 7) < c["b"]]
check("可切点：下一句在行程里面时，切在行程开始（17:07:00），不是紧贴下一句", cut_at_start and cut_at_start[0]["T"] == T(17, 7), str([C.hms(c["T"]) for c in cut_at_start]))
ctx_small = Ctx([(T(9), 30, 100, 5)])      # 一段 30 句 × 100 字，句间隔 5 秒（空隙 3 秒 < 4 秒）
check("可切点：空隙不到 4 秒不算", not C.candidates(ctx_small, ctx_small.sents))
ctx_conv = Ctx([(T(9), 30, 100, 20)])      # 空隙 18 秒，块大小 30×110=3300 ≤ 13000：整段连续对话不切开
check("可切点：不大的连续对话（一个语音段，块大小 ≤ 13000）里面不切", not C.candidates(ctx_conv, ctx_conv.sents))
ctx_big = Ctx([(T(9), 200, 100, 20)])      # 200×110 = 22000 > 13000：大段，里面的停顿都能切
check("可切点：大段（块大小 > 13000）里面的停顿能切", len(C.candidates(ctx_big, ctx_big.sents)) == 199)

# ---------------------------------------------------------------- 3. fit：边界落在事件链里挪开
blocks = [block("B01", T(16, 30), T(17, 50)), block("B02", T(17, 51), T(23))]      # 模型把边界切在行程里面（17:50）
out, acts = fit(ctx, blocks)
bs = bounds(out)
check("fit：边界在行程里面 → 挪到行程外面（17:07 或 18:47 附近），并说明", len(out) >= 1 and all(not (T(17, 7) < b[0] < T(18, 47)) for b in bs) and acts, str([(M.hms(a), M.hms(b)) for a, b in bs]) + str(acts))
own, _, _ = M.assign_sentences(ctx, out, [])
rows_by_block = {b["id"]: [ctx.all_sents[i] for i in own[b["id"]]] for b in out}
check("fit：所有句子都落在某个块里（没丢、没重复）", sum(len(v) for v in rows_by_block.values()) == len(ctx.sents) and len({r["i"] for v in rows_by_block.values() for r in v}) == len(ctx.sents))
trip_blocks = {b["id"] for b in out if any(T(17, 8) <= r["t"] <= T(18, 46) for r in rows_by_block[b["id"]])}
check("fit：行程里的所有句子在同一块", len(trip_blocks) == 1, str(trip_blocks))

# ---------------------------------------------------------------- 4. fit：太小的并进相邻块（挑空隙小的那一边）
ctx4 = Ctx([(T(9), 40, 150, 30),                  # 40 句 × 150 字，块大小 6400
            (T(10, 0), 3, 60, 30),                 # 小块：3×70 = 210
            (T(10, 6), 40, 150, 30)])             # 6400；和小块隔 5 分钟，不是同一个语音段
bl = [block("B01", T(9), T(9, 59)), block("B02", T(10, 0), T(10, 2), title="小块"), block("B03", T(10, 5), T(11))]
out4, acts4 = fit(ctx4, bl)
check("fit：太小的块（块大小 210）并进相邻块，不单独成块", len(out4) == 2 and any("太小" in a for a in acts4), str([(b["id"], b["ranges"]) for b in out4]) + str(acts4))
check("fit：并进来的小块，导读记在大块的导读后面", any("并进来" in b["guide"] for b in out4))
bl5 = [block("B01", T(9), T(9, 20)), block("B02", T(9, 21), T(9, 23), title="小块"), block("B03", T(11), T(11, 30))]      # 小块离 B01 很近、离 B03 很远
ctx5 = Ctx([(T(9), 30, 150, 30), (T(9, 21), 3, 60, 30), (T(11), 30, 150, 30)])
out5, _ = fit(ctx5, bl5)
check("fit：小块并进空隙小的那一边（离前一块只隔几秒，离后一块隔一个半小时）", len(out5) == 2 and bounds(out5)[0][1] > T(9, 22), str(bounds(out5)))

# ---------------------------------------------------------------- 5. fit：太大的块在停顿处切开
spec6 = [(T(9) + 600 * k, 5, 1500, 20) for k in range(8)]       # 8 个语音段，每段 5 句 × 1500 字 ≈ 7550 块大小，段间隔 ~8 分钟；总 ≈ 6 万
ctx6 = Ctx(spec6)
tot6 = C.wsum(ctx6.sents)
out6, acts6 = fit(ctx6, [block("B01", T(9), T(23), title="大事", guide="一件大事")])
w_of = {b["id"]: C.wsum([ctx6.all_sents[i] for i in M.assign_sentences(ctx6, out6, [])[0][b["id"]]]) for b in out6}
check(f"fit：一块 {tot6}（> {C.W_HARD}）切成每块不超过 {C.W_HARD} 的几块，块数 = ceil(总量/{C.W_SOFT})", len(out6) == -(-tot6 // C.W_SOFT) and all(w <= C.W_HARD for w in w_of.values()), str(w_of) + str(acts6))
check("fit：切开的块标题带（第几/共几），导读写明", all(f"（{k}/{len(out6)}）" in b["title"] for k, b in enumerate(sorted(out6, key=lambda b: b["ranges"][0][0]), 1)) and "第 2 块" in sorted(out6, key=lambda b: b["ranges"][0][0])[1]["guide"])
check("fit：新块的编号按时间 B01…", [b["id"] for b in sorted(out6, key=lambda b: b["ranges"][0][0])] == [f"B{k:02d}" for k in range(1, len(out6) + 1)])
ctx6b = Ctx([(T(9), 400, 100, 20)])     # 一整段 400 句，句间隔 20 秒，空隙 18 秒，大段（4.4 万）：切点都只有 18 秒的停顿，也要切
out6b, _ = fit(ctx6b, [block("B01", T(9), T(23))])
check("fit：大段里全是同样的小停顿，也切成几块", len(out6b) == -(-C.wsum(ctx6b.sents) // C.W_SOFT))
ctx6c = Ctx([(T(9), 300, 100, 5)])      # 句间隔 5 秒、空隙 3 秒 < 4：没有可切的停顿
out6c, acts6c = fit(ctx6c, [block("B01", T(9), T(23))])
check("fit：连停顿都没有的大块切不开，整块留着并写明", len(out6c) == 1 and any("没有可切的停顿" in a for a in acts6c))

# ---------------------------------------------------------------- 6. fit：中午沿用的块不动，新块编号接着往下
spec7 = [(T(8), 40, 150, 30), (T(10), 40, 150, 30), (T(11), 40, 150, 30), (T(14), 40, 150, 30), (T(15), 60, 150, 30)]
ctx7 = Ctx(spec7)
frozen_b = [dict(block("B01", T(8), T(8, 21)), frozen=True), dict(block("B02", T(10), T(10, 21)), frozen=True)]
newb = [block("B01", T(11), T(11, 30)), block("B02", T(14), T(14, 30)), block("B03", T(15), T(16))]       # 模型把新块也叫 B01…，和沿用的撞号
out7, acts7 = fit(ctx7, frozen_b + [dict(b, id=f"X{k}") for k, b in enumerate(newb)], [], ["B01", "B02"], T(10, 22))
fr = [b for b in out7 if b.get("frozen")]
check("fit：沿用的块范围、标题、导读一字不动", [(b["id"], b["ranges"], b["title"]) for b in fr] == [(b["id"], b["ranges"], b["title"]) for b in frozen_b])
check("fit：新块的编号接着沿用的最大号往后（B03、B04…）", sorted(b["id"] for b in out7 if not b.get("frozen"))[0] == "B03" and all(int(b["id"][1:]) >= 3 for b in out7 if not b.get("frozen")))
check("fit：新块的范围都在沿用部分结束之后", all(M.parse_clock(b["ranges"][0][0]) >= T(10, 22) for b in out7 if not b.get("frozen")))

# ---------------------------------------------------------------- 7. fit：skip 的时间段不被块认领
ctx8 = Ctx([(T(9), 40, 150, 30), (T(10), 10, 100, 30), (T(11), 40, 150, 30)])
skip8 = [{"ranges": [[M.hms(T(10)), M.hms(T(10, 6))]], "why": "外放"}]
out8, _ = fit(ctx8, [block("B01", T(9), T(12))], skip8)
own8, sk8, _ = M.assign_sentences(ctx8, out8, skip8)
check("fit：块的范围避开 skip（被 skip 的 10 句还在 skip 里，没被块认领）", len(sk8[0]) == 10 and sum(len(v) for v in own8.values()) == 80, str(out8[0]["ranges"]))

# ---------------------------------------------------------------- 8. kind：电话占一半以上才是 call
ctx9 = Ctx([(T(9), 30, 150, 30)], calls=[(T(9, 30), 60, 100)])
out9, _ = fit(ctx9, [block("B01", T(9), T(10, 30))])
check("fit：电话的字数占一半以上，kind 写 call", out9[0]["kind"] == "call")
out9b, _ = fit(Ctx([(T(9), 80, 150, 30)], calls=[(T(9, 20), 2, 20)]), [block("B01", T(9), T(10, 30))])
check("fit：只有一小段电话，kind 写 ambient", out9b[0]["kind"] == "ambient")

# ---------------------------------------------------------------- 9. 沿用中午的块：材料指纹、解冻
mat1 = "# 块 B01 材料\n- 本块 2 句\n09:00:01 [S1·他人·本0.40/何0.30·12秒] 你好啊\n── 09:00 手机：亮屏，锁屏\n09:00:10 [S2·本人·本0.80] 在的\n── 09:01 电脑：本人发给「某会话」：改一下\n"
mat2 = mat1.replace("本0.40/何0.30·12秒", "本0.41").replace("亮屏，锁屏", "亮屏，前台 通话").replace("# 块 B01 材料", "# 块 B09 材料（只到 13:00）")
mat3 = mat1.replace("在的", "不在")
mat4 = mat1 + "── 09:05 画面（眼镜，09:05，1 张）：室内\n"
check("沿用：声纹分、说话人号、手机背景行变了，指纹不变", C.soft_hash(mat1) == C.soft_hash(mat2))
check("沿用：句子的文字变了，指纹变", C.soft_hash(mat1) != C.soft_hash(mat3))
check("沿用：多了一条画面，指纹变", C.soft_hash(mat1) != C.soft_hash(mat4))
check("沿用：电脑线消息变了，指纹变", C.soft_hash(mat1) != C.soft_hash(mat1.replace("改一下", "不改了")))
ctx10 = Ctx([(T(12, 20), 30, 100, 30), (T(12, 41), 30, 100, 30)])       # 12:20–12:35 一段，12:41–12:56 一段（空隙 6 分钟）；中午块在 12:45 结束
ctx10c = Ctx([(T(12, 20), 30, 100, 30), (T(12, 41), 30, 100, 30)], cut=T(13))
ctx10c.segs = Ctx([(T(12, 20), 30, 100, 30), (T(12, 40), 60, 100, 15)]).segs      # 夜里看，12:40 起的一段一直说到 12:55（和 12:20 那段隔 5 分钟）
nb = [{"id": "B01", "ranges": [["12:20:00", "12:45:00"]], "kind": "ambient", "title": "t", "guide": "g", "who_hint": ""}]
check("解冻：中午最后一块的结尾（12:45）落在一段还在继续的对话中间 → 解冻", C.open_tail(ctx10c, nb, T(13)) == ["B01"])
nb2 = [{"id": "B01", "ranges": [["12:20:00", "12:37:30"]], "kind": "ambient", "title": "t", "guide": "g", "who_hint": ""}]
check("解冻：结尾落在两段之间的空隙里 → 不解冻", C.open_tail(ctx10c, nb2, T(13)) == [])
ctx10t = Ctx([(T(12, 20), 30, 100, 30)], [stay(T(8), T(12, 10), "公司")], [move(T(12, 10), T(12, 50), "公司", "某地")], cut=T(13))
nb3 = [{"id": "B01", "ranges": [["12:20:00", "12:30:00"]], "kind": "ambient", "title": "t", "guide": "g", "who_hint": ""}]
ctx10t.stays.append(dict(stay(T(12, 50), T(12, 59), "某地"), kind="stay"))
check("解冻：结尾落在还没走完的行程中间 → 解冻", C.open_tail(ctx10t, nb3, T(12, 59)) == ["B01"], str(C.open_tail(ctx10t, nb3, T(12, 59))))

# ---------------------------------------------------------------- 10. understand.py：认出中午那次的切法
DAY = "2026-09-20"
run = U.Run(DAY, None, "night", False)
old_plan = {"overview": "o", "blocks": [{"id": "B01", "ranges": [["07:00:00", "08:00:00"]], "kind": "ambient", "title": "早上", "guide": "g", "who_hint": "", "n": 3, "chars": 30, "span": ["07:00:01", "07:59:00"]}],
            "skip": [], "orphans_merged": 0, "sentences_total": 3}
core.save_json(run.p("01_plan.json"), old_plan)
check("认中午的切法：只有旧版 01_plan.json、runs.jsonl 里也没有记录 → 认不出（照常整天切）", U.noon_plan(run) is None)
run.record(kind="step", step="plan", ok=True, backend="claude")
check("认中午的切法：runs.jsonl 里最后一次 plan 是 night → 认不出", U.noon_plan(U.Run(DAY, None, "night", False)) is None)
noon_run = U.Run(DAY, "13:00", "noon", False)
noon_run.record(kind="step", step="plan", ok=True, backend="claude")
got = U.noon_plan(U.Run(DAY, None, "night", False))
check("认中午的切法：最后一次 plan 是 noon、截止 13:00 → 认出，并另存 01_plan_noon.json", got is not None and got[1] == T(13) and os.path.exists(run.p("01_plan_noon.json")) and got[0]["mode"] == "noon")
core.save_json(run.p("01_plan.json"), {**old_plan, "mode": "night", "cutoff": None, "blocks": old_plan["blocks"] + old_plan["blocks"]})
got2 = U.noon_plan(U.Run(DAY, None, "night", False))
check("认中午的切法：夜里重切后 01_plan.json 被覆盖，01_plan_noon.json 还在，仍认得出", got2 is not None and len(got2[0]["blocks"]) == 1)
other = U.Run("2026-09-21", None, "night", False)
core.save_json(other.p("01_plan.json"), {**old_plan, "mode": "night", "cutoff": None})
check("认中午的切法：新版 01_plan.json 标着 night、没有 01_plan_noon.json → 认不出", U.noon_plan(other) is None)
failed_plan = U.Run("2026-09-22", None, "night", False)
check("认中午的切法：什么文件都没有 → 认不出", U.noon_plan(failed_plan) is None)

# ---------------------------------------------------------------- 11. understand.py：中午笔记的快照；块步骤沿用
bdir = os.path.join(TMP, "理解", DAY, "blocks")
os.makedirs(bdir, exist_ok=True)
open(os.path.join(bdir, "B01.material.md"), "w", encoding="utf-8").write(mat1)
open(os.path.join(bdir, "B01.note.md"), "w", encoding="utf-8").write("# 块 B01｜早上｜07:00:01–07:59:00｜环境录音\n导读：g｜可能是：\n\n## 时间和对象\n中午写的笔记\n")
open(os.path.join(bdir, "B02.material.md"), "w", encoding="utf-8").write(mat1)
open(os.path.join(bdir, "B02.note.md"), "w", encoding="utf-8").write("# 块 B02｜x｜1｜环境录音\n导读：g｜可能是：\n\n（本块理解失败（模型连续 2 次超时），没有笔记。）\n")
r2 = U.Run(DAY, None, "night", False)
snap = U.snapshot_noon(r2, [{"id": "B01"}, {"id": "B02"}, {"id": "B03"}])
check("快照：只存有笔记的块；失败占位的、没有文件的不存", list(snap) == ["B01"] and snap["B01"]["note"].startswith("## 时间和对象") and snap["B01"]["soft"] == C.soft_hash(mat1))
open(os.path.join(bdir, "B01.note.md"), "w", encoding="utf-8").write("# 块 B01｜夜里重写的\n导读：g\n\n夜里的笔记\n")
check("快照：已经存过就不再动（块文件夜里会被重写）", U.snapshot_noon(r2, [{"id": "B01"}])["B01"]["note"].startswith("## 时间和对象"))

# step_block 的外部东西换成假的（和 test_robust 同一套做法）：句子归属、块材料、ask、ctx
old_env = (U.M.assign_sentences, U.M.block_material, U.ask, U.Run.ctx)
asked = []
mats = {}


def fake_ask(run_, step, label, prompt, as_json=False, model=None, effort=None):
    asked.append(label)
    return f"新笔记 {label}", {"seconds": 1, "cost": 0.01, "calls": 1}


U.M.assign_sentences = lambda ctx, blocks, skips=(): ({b["id"]: [] for b in blocks}, [[] for _ in skips], 0)
U.M.block_material = lambda day, ranges, bid, cutoff, out, own=None: mats[bid]
U.ask = fake_ask
U.Run.ctx = lambda self: None


def drive_block(run_, plan_blocks, force=False):
    asked.clear()
    run_.force = force
    core.save_json(run_.p("01_plan.json"), {"overview": "o", "blocks": plan_blocks, "skip": [], "orphans_merged": 0, "sentences_total": 3})
    tot = U.step_block(run_)
    return tot, list(asked)


def pb(bid, frozen):
    d = {"id": bid, "ranges": [["07:00:00", "08:00:00"]], "kind": "ambient", "title": "早上", "guide": "g", "who_hint": "", "n": 3, "chars": 30, "span": ["07:00:01", "07:59:00"]}
    return dict(d, frozen=True) if frozen else d


try:
    mats["B01"] = mat2      # 句子、电脑线没变，只有声纹分、手机背景行变了
    tot, a = drive_block(U.Run(DAY, None, "night", False), [pb("B01", True)])
    note = open(os.path.join(bdir, "B01.note.md"), encoding="utf-8").read()
    check("块步骤：沿用的块，严格缓存键没中、但句子电脑线画面没变 → 直接用中午的笔记，不问模型", a == [] and tot["cached"] == 1 and "中午写的笔记" in note, f"{a} {tot}")
    rows = [json.loads(x) for x in open(os.path.join(TMP, "理解", DAY, "runs.jsonl"), encoding="utf-8")]
    check("块步骤：运行记录里这一块标 cached、noon", any(r.get("label") == "B01" and r.get("cached") and r.get("noon") for r in rows))
    tot, a = drive_block(U.Run(DAY, None, "night", False), [pb("B01", True)])
    check("块步骤：再跑一次（比如 04:37 重跑）走严格缓存，仍不问模型", a == [] and tot["cached"] == 1)
    mats["B01"] = mat3      # 句子变了
    os.remove(os.path.join(TMP, "理解", DAY, "cache", "noon_blocks.json")) if False else None
    for f in os.listdir(os.path.join(TMP, "理解", DAY, "cache")):
        if f.startswith("block_"):
            os.remove(os.path.join(TMP, "理解", DAY, "cache", f))
    tot, a = drive_block(U.Run(DAY, None, "night", False), [pb("B01", True)])
    check("块步骤：沿用的块句子变了（中午之后才转写出来的）→ 重新理解，问模型", a == ["B01"] and tot["calls"] == 1)
    mats["B01"] = mat2
    for f in os.listdir(os.path.join(TMP, "理解", DAY, "cache")):
        if f.startswith("block_"):
            os.remove(os.path.join(TMP, "理解", DAY, "cache", f))
    core.save_json(os.path.join(TMP, "理解", DAY, "cache", "noon_blocks.json"), {"B01": {"soft": C.soft_hash(mat1), "note": "中午写的笔记", "saved": "x"}})
    tot, a = drive_block(U.Run(DAY, None, "night", False), [pb("B01", False)])
    check("块步骤：不是沿用的块（没有 frozen 标记），不走中午的笔记，照常问模型", a == ["B01"])
    for f in os.listdir(os.path.join(TMP, "理解", DAY, "cache")):
        if f.startswith("block_"):
            os.remove(os.path.join(TMP, "理解", DAY, "cache", f))
    tot, a = drive_block(U.Run(DAY, None, "night", False), [pb("B01", True)], force=True)
    check("块步骤：--force 不用中午的笔记", a == ["B01"])
finally:
    U.M.assign_sentences, U.M.block_material, U.ask, U.Run.ctx = old_env

# ---------------------------------------------------------------- 12. 骨架里的两节能出来
txt = "\n".join(C.sec_chains(ctx) + C.sec_cuts(ctx, ctx.segs))
check("骨架：事件链一节列出行程那一条，可切点一节有「切在」", "## 事件链" in txt and "E" in txt and "17:07:00–18:47" in txt.replace("17:07:00–18:47:00", "17:07:00–18:47") and "## 可切点" in txt and "切在" in txt, txt[:400])
ctx_empty = Ctx([(T(9), 5, 100, 20)])
check("骨架：什么事件链都没有时写（没有），不出错", "- （没有）" in "\n".join(C.sec_chains(ctx_empty)))

print()
if FAILS:
    print(f"{len(FAILS)} 项失败")
    sys.exit(1)
print("全部通过")
