#!/usr/bin/env python3
"""test_robust：2026-10-17 稳健性改动的离线测试——失败处理（重试次数、少数块失败照常发布并写 missing_blocks 和 problems、过半失败才停、各步降级、前提缺失、
降级发布的 07_published）、edit 失败如实记（运行记录、飞书「问题」）、原话核对把本人补充算进原文、眼镜线不再要摘要。
理解目录换成临时目录（SKEL_UNDERSTAND_ROOT），不调模型、不发飞书、不碰正式产物；
最后一组用 10-16 的真实数据只读地重算一次原话核对（有外接硬盘才跑），输出在临时目录。

  cd scripts && python3 skel/test_robust.py
"""
import os as _os
_os.environ["PR__LINES__PC"] = "true"          # 电脑线、眼镜线开着（没开的线材料里不列，见 material.line_active）
_os.environ["PR__LINES__GLASSES"] = "true"
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import datetime as dt
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="test_robust_")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import understand 之前
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")

import understand as U  # noqa: E402
from skel import features  # noqa: E402
from skel import material as M  # noqa: E402
from skel import publish as P  # noqa: E402
from tl import core  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def runs(day):
    p = os.path.join(TMP, "理解", day, "runs.jsonl")
    return [json.loads(x) for x in open(p, encoding="utf-8")] if os.path.exists(p) else []


# ---------------------------------------------------------------- 1. 失败处理：块失败判定（过半才停）
bs = U.blocks_mostly_failed
check("块失败判定：过半才停（1/10、4/10、5/10 正好一半都不停；6/10、10/10 停）", not bs({"total": 10, "failed": 1}) and not bs({"total": 10, "failed": 4}) and not bs({"total": 10, "failed": 5})
      and bs({"total": 10, "failed": 6}) and bs({"total": 10, "failed": 10}))
check("块失败判定：13 块里 6 块不停、7 块停；2 块里 1 块不停、3 块里 2 块停", not bs({"total": 13, "failed": 6}) and bs({"total": 13, "failed": 7}) and not bs({"total": 2, "failed": 1}) and bs({"total": 3, "failed": 2}))
check("块失败判定：0 块失败、没统计（别的原因）、0 块都不停", not bs({"total": 10, "failed": 0}) and not bs(None) and not bs({"total": 0, "failed": 0}))

# ---------------------------------------------------------------- 1. 重试：ask() 的次数（只有这一层重试）
import skel.llm as LLM  # noqa: E402


def scripted_ask(results, as_json=False):
    """call_once 换成按剧本返回；sleep 换成记录。results: ok 的文本，或 ("err", 错误文字)。返回 (ask 的结果或异常, 调用次数, 睡了哪些秒)。"""
    seq, sleeps = list(results), []
    calls = {"n": 0}

    def fake_call(run, step, label, prompt, model=None, effort=None):
        calls["n"] += 1
        r = seq.pop(0)
        if isinstance(r, tuple):
            return {"ok": False, "error": r[1], "result": "", "seconds": 1, "cost": 0.01, "input_tokens": 1, "output_tokens": 1, "cache_read": 0, "cache_create": 0}
        return {"ok": True, "error": "", "result": r, "seconds": 1, "cost": 0.01, "input_tokens": 1, "output_tokens": 1, "cache_read": 0, "cache_create": 0}

    old = (U.call_once, U.time.sleep)
    U.call_once, U.time.sleep = fake_call, sleeps.append
    try:
        try:
            out = U.ask(None, "block", "B01", "p", as_json=as_json)
        except U.AskFailed as e:
            out = e
    finally:
        U.call_once, U.time.sleep = old
    return out, calls["n"], sleeps


E_API, E_TO = ("err", "is_error=True api_error 'overloaded'"), ("err", "超时 1200 秒")
out, n, sl = scripted_ask([E_API, E_API, E_API])
check("重试：调用出错 → 共发 3 次（重试 2 次），间隔 20、60 秒，然后抛 AskFailed（api，3 次）", isinstance(out, U.AskFailed) and n == 3 and sl == [20, 60] and out.kind == "api" and out.attempts == 3 and U.why_short(out) == "模型调用连续 3 次失败", f"{out} {n} {sl}")
out, n, sl = scripted_ask([E_TO, E_TO, "不该发第三次"])
check("重试：超时 → 共发 2 次（超时一次就是整个 timeout，只重试 1 次），然后抛 AskFailed（timeout，2 次）：模型连续 2 次超时", isinstance(out, U.AskFailed) and n == 2 and sl == [20] and out.kind == "timeout" and U.why_short(out) == "模型连续 2 次超时", f"{out} {n} {sl}")
out, n, sl = scripted_ask([E_API, "好的笔记"])
check("重试：出错一次再成功 → 共发 2 次，返回结果", out[0] == "好的笔记" and n == 2 and sl == [20], f"{out} {n} {sl}")
out, n, sl = scripted_ask([E_API, E_TO, E_TO])
check("重试：出错 + 超时 + 超时 → 第 2 次超时就到上限，共发 3 次（不会更多），kind=api", isinstance(out, U.AskFailed) and n == 3 and out.kind == "api" and out.attempts == 3, f"{out} {n}")
out, n, sl = scripted_ask([("err", "API Error: Can't reach the API server (ENOTFOUND)"), "不该再发"])
check("重试：模型服务整体不通（ENOTFOUND、没有可用账号、503）→ 只发 1 次，不干等，抛 AskFailed（outage）", isinstance(out, U.AskFailed) and n == 1 and sl == [] and out.kind == "outage" and "连不上" in U.why_short(out), f"{out} {n} {sl}")
out, n, sl = scripted_ask([("err", "503 No available accounts"), "不该再发"])
check("重试：中转站没有可用账号 → 同样只发 1 次", isinstance(out, U.AskFailed) and n == 1 and out.kind == "outage", f"{out} {n}")
out, n, sl = scripted_ask(["不是json", "还是不是"], as_json=True)
check("重试：JSON 解析不出 → 共发 2 次，抛 AskFailed（json）", isinstance(out, U.AskFailed) and n == 2 and out.kind == "json" and sl == [], f"{out} {n}")
out, n, sl = scripted_ask(["不是json", '{"a": 1}'], as_json=True)
check("重试：JSON 第一次不合法、第二次合法 → 返回 dict，共发 2 次", out[0] == {"a": 1} and n == 2)
out, n, sl = scripted_ask([E_API, E_API, "不是json", "{\"b\": 2}"], as_json=True)
check("重试：出错 2 次、JSON 错 1 次、最后成功 → 共 4 次（上限内）", out[0] == {"b": 2} and n == 4, f"{out} {n}")
import inspect  # noqa: E402
check("没有叠加的重试：llm.run、_run_claude 里没有重试循环（重试只在 understand.ask 这一层）", "range(" not in inspect.getsource(LLM.run) + inspect.getsource(LLM._run_claude) and "sleep" not in inspect.getsource(LLM))
check("why_short：别的异常 → 「脚本出错：…」", U.why_short(KeyError("x")).startswith("脚本出错：KeyError"))

# ---------------------------------------------------------------- 1. 缺失时段的格式和句子
plan13 = {"overview": "o", "skip": [], "blocks": []}
for k in range(1, 14):
    rngs = [[f"{6 + k:02d}:00:10", f"{6 + k:02d}:50:20"]]
    if k == 8:
        rngs = [["14:00:00", "15:10:00"]]
    if k == 3:
        rngs = [["09:00:10", "09:27:40"], ["09:35:40", "10:35:50"]]
    plan13["blocks"].append({"id": f"B{k:02d}", "ranges": rngs, "kind": "ambient", "title": f"块{k}", "guide": "g", "who_hint": "", "n": 10, "chars": 100, "span": rngs[0]})
mb = U.missing_blocks_of(plan13, {"B08": "模型连续 2 次超时"})
check("missing_blocks 格式：[{start, end, why}]，HH:MM，14:00–15:10", mb == [{"start": "14:00", "end": "15:10", "why": "模型连续 2 次超时"}], str(mb))
mb3 = U.missing_blocks_of(plan13, {"B03": "模型连续 3 次失败"})
check("missing_blocks：一个块有两段时间范围 → 两条", mb3 == [{"start": "09:00", "end": "09:28", "why": "模型连续 3 次失败"}, {"start": "09:35", "end": "10:36", "why": "模型连续 3 次失败"}], str(mb3))
check("missing_blocks：结束时刻有秒数进一分钟，23:59 封顶", U._hm_up("08:20:28", True) == "08:21" and U._hm_up("08:20:28", False) == "08:20" and U._hm_up("23:59:40", True) == "23:59" and U._hm_up("10:59:30", True) == "11:00")
check("缺失句子（1 段）：14:00–15:10 这段没理解到（模型连续 3 次超时），这段的事可能漏了", U.missing_sentences([{"start": "14:00", "end": "15:10", "why": "模型连续 3 次超时"}]) == ["14:00–15:10 这段没理解到（模型连续 3 次超时），这段的事可能漏了"])
many = [{"start": f"{h}:00", "end": f"{h}:30", "why": "模型连续 2 次超时"} for h in ("09", "10", "11", "12", "13")]
sent5 = U.missing_sentences(many)
check("缺失句子（多段）：合成一句，列前三段、说共几段和原因", len(sent5) == 1 and "有 5 段没理解到（09:00–09:30、10:00–10:30、11:00–11:30 等，共 5 段；原因：模型连续 2 次超时）" in sent5[0] and sent5[0].endswith("这几段的事可能漏了"), str(sent5))
check("缺失句子：没有缺失 → 空列表", U.missing_sentences([]) == [])

# ---------------------------------------------------------------- 1. 整次流程：少数块失败照常往下做；过半失败才停
import run_understand as RU  # noqa: E402
RU.TL_ROOT = TMP
real_block = U.step_block


def fake_block_env(fail_ids, why=("timeout", 2)):
    """step_block 用的外部东西换成假的：句子归属、块材料、ask。返回 (还原函数, 被问过的块号列表)。"""
    asked = []
    old = (U.M.assign_sentences, U.M.block_material, U.ask, U.Run.ctx)

    def fake_ask(run, step, label, prompt, as_json=False, model=None, effort=None):
        asked.append(label)
        if label in fail_ids:
            raise U.AskFailed(f"{step} {label} 调用失败", why[0], why[1])
        return f"笔记 {label}", {"seconds": 1, "cost": 0.01, "calls": 1}

    U.M.assign_sentences = lambda ctx, blocks, skips=(): ({b["id"]: [] for b in blocks}, [[] for _ in skips], 0)
    U.M.block_material = lambda day, ranges, bid, cutoff, out, own=None: f"# 标题行\n材料 {bid}\n"
    U.ask = fake_ask
    U.Run.ctx = lambda self: None

    def restore():
        U.M.assign_sentences, U.M.block_material, U.ask, U.Run.ctx = old

    return restore, asked


def canon_calls(calls):
    """block 和 other 是同一阶段并行跑的，谁先被记进 calls 取决于线程调度（PYTHONUNBUFFERED=1 的 launchd 环境下 other 常排在 block 前面，
    2026-11-12 Daily Pilot 每周同步在这里停过）。比较执行过的步骤时按固定顺序（block 在前）归一，不让测试依赖线程谁先跑。"""
    c = list(calls)
    if "block" in c and "other" in c and c.index("other") < c.index("block"):
        i, j = c.index("other"), c.index("block")
        c[i], c[j] = c[j], c[i]
    return c


def drive(day, plan=None, block_fail=(), step_fail=None, edit_soft=False, mode="night", material_fail=None, why=("timeout", 2)):
    """跑 understand.main，除 block（有 plan 时用真的 step_block，ask 换成假的）以外所有步骤换成桩。
    step_fail = {步骤名: (kind, attempts)}：该步骤像 ask 重试用完那样抛 AskFailed。返回 (执行过的步骤, 退出码, ask 过的块, Run 的工作目录)。"""
    calls, step_fail = [], step_fail or {}
    outdir = os.path.join(TMP, "理解", day)

    def mk(name):
        def f(run):
            calls.append(name)
            if name == "material" and material_fail:
                raise U.PremiseMissing(material_fail)
            if name in step_fail:
                raise U.AskFailed(f"{name} 调用失败", *step_fail[name])
            if name == "plan" and plan is not None:
                core.save_json(run.p("01_plan.json"), plan)
                return None
            if name == "block" and plan is not None:
                return real_block(run)
            if name == "edit" and edit_soft:
                run.soft_fail["edit"] = "RuntimeError: edit 调用失败"
                return None
            if name == "compose":
                core.save_json(run.p("05_meta.json"), {"day": day, "mode": run.mode, "cutoff": run.cutoff, "run": run.run_id})
            return {"cost": 0.1} if name == "block" else None
        return f

    old = (U.FUNCS, sys.argv, U.core.need_disk)
    U.FUNCS = {n: mk(n) for n in old[0]}
    U.core.need_disk = lambda: None
    sys.argv = ["understand.py", day, "--mode", mode]
    restore, asked = fake_block_env(set(block_fail), why)
    code = None
    try:
        U.main()
    except SystemExit as e:
        code = e.code
    finally:
        restore()
        U.FUNCS, sys.argv, U.core.need_disk = old
    return canon_calls(calls), code, asked, outdir


def deg_of(outdir):
    return json.load(open(os.path.join(outdir, "05_degraded.json"), encoding="utf-8"))


features.set_cli("edit")
ALL_STEPS = ["material", "voice", "photos", "plan", "block", "other", "cross", "verify", "compose"] + (["selfcheck"] if features.selfcheck_on() else []) + (["judge"] if features.judge_on() else []) + ["edit", "check"]   # 研判跟 skel/features.json 走（10-20 打开）
# --- 13 块里 2 块失败（B05、B08）：照常往下做，用成功的块
calls, code, asked, od = drive("2026-09-10", plan13, block_fail={"B05", "B08"})
d = deg_of(od)
check("13 块 2 块失败：全流程照常跑完（other、cross、verify、compose、edit、check 都跑），退出码 0（没有 sys.exit）", calls == ALL_STEPS and code is None, f"{calls} {code}")
check("13 块 2 块失败：05_degraded.json 的 missing_blocks 是 [{start,end,why}]：B05（11:00–11:51）、B08（14:00–15:10），原因「模型连续 2 次超时」，stop 为空",
      d["missing_blocks"] == [{"start": "11:00", "end": "11:51", "why": "模型连续 2 次超时"}, {"start": "14:00", "end": "15:10", "why": "模型连续 2 次超时"}] and d["stop"] is None and d["mode"] == "night", str(d))
check("13 块 2 块失败：problems 是给本人看的完整句子", d["problems"] == ["11:00–11:51 这段没理解到（模型连续 2 次超时），这段的事可能漏了", "14:00–15:10 这段没理解到（模型连续 2 次超时），这段的事可能漏了"], str(d["problems"]))
rows = runs("2026-09-10")
brow = next(r for r in rows if r["kind"] == "step" and r["step"] == "block")
check("13 块 2 块失败：运行记录里 block 步骤 ok=False、degraded=True（不再记成功）；整次没有硬失败", brow["ok"] is False and brow.get("degraded") is True and "2/13" in brow["error"] and not any(r.get("step") == "block" and r.get("note") == "停止后面的步骤" for r in rows), str(brow))
nt = open(os.path.join(od, "blocks", "B05.note.md"), encoding="utf-8").read()
check("13 块 2 块失败：失败块的笔记文件写明没理解到、不是没发生；成功块的笔记是模型给的", "本块理解失败（模型连续 2 次超时）" in nt and "不是没发生" in nt and "笔记 B04" in open(os.path.join(od, "blocks", "B04.note.md"), encoding="utf-8").read())
r1 = U.Run("2026-09-10", None, "night", False)
r1.deg = deg_of(od)
r1.deg.setdefault("steps", {})
note = U.degraded_note(r1)
check("compose 材料里多一节「这次没做成的部分」，列出没理解到的时段、提醒别写成没动静", "11:00–11:51、14:00–15:10" in note and "不要把它们写成没动静" in note)
check("compose 材料：正常（没有缺失、没有降级）时这一节是空串，提示词和以前一字不差", U.degraded_note(U.Run("2026-09-11", None, "night", False)) == "")
# 再跑一遍（像自动重跑）：成功的块有缓存，只补失败的
calls, code, asked2, od = drive("2026-09-10", plan13, block_fail=set())
d2 = deg_of(od)
check("重跑：成功的块沿用缓存，只重新问失败的 B05、B08；这次没有缺失，missing_blocks 空列表、problems 空", sorted(asked2) == ["B05", "B08"] and d2["missing_blocks"] == [] and d2["problems"] == [] and code is None, f"{asked2} {d2}")

# --- 13 块里 8 块失败（过半）：停下，不跑后面贵的步骤
fail8 = {f"B{k:02d}" for k in range(1, 9)}
calls, code, asked, od = drive("2026-09-11", plan13, block_fail=fail8)
d = deg_of(od)
check("13 块 8 块失败：只跑到 block（同一阶段的 other 也跑了），cross、verify、compose、edit、check、发布一个都不跑，退出码 1", calls == ["material", "voice", "photos", "plan", "block", "other"] and code == 1, f"{calls} {code}")
check("13 块 8 块失败：stop 里写明原因（13 块里 8 块没理解成功（超过一半…）、没有意义）", d["stop"]["step"] == "block" and "13 块里 8 块没理解成功（超过一半，模型连续 2 次超时）" in d["stop"]["why"] and "没有意义" in d["stop"]["why"], str(d["stop"]))
rows = runs("2026-09-11")
check("13 块 8 块失败：运行记录里 block 步骤 ok=False（硬失败），另有一条 note「停止后面的步骤」", any(r.get("step") == "block" and r["kind"] == "step" and r["ok"] is False and not r.get("degraded") for r in rows)
      and any(r["kind"] == "note" and r.get("note") == "停止后面的步骤" and "8 块" in r.get("error", "") for r in rows), str(rows[-3:]))
RU._now = lambda: dt.datetime(2026, 10, 17, 2, 30)
print("   （飞书会发）【个人记录整理】2026-09-11 凌晨整理停下了，没发布：" + RU.stop_reason("2026-09-11") + "。后面的步骤没跑。" + RU.retry_note("night", day=RU.default_day("night", dt.date(2026, 10, 17))) + "。")
check("飞书读得到停下的原因（run_understand.stop_reason）", RU.stop_reason("2026-09-11") == d["stop"]["why"])
RU._now = dt.datetime.now

# --- 边界：正好一半（6/12）照常发布，7/13 停
plan12 = {"overview": "o", "skip": [], "blocks": [dict(b, id=f"B{k:02d}") for k, b in enumerate(plan13["blocks"][:12], 1)]}
calls, code, _, od = drive("2026-09-12", plan12, block_fail={f"B{k:02d}" for k in range(1, 7)})
check("12 块 6 块失败（正好一半，不算过半）：照常跑完", calls == ALL_STEPS and code is None and deg_of(od)["block_failed"]["failed"] == 6 and len(deg_of(od)["missing_blocks"]) == 7, f"{calls} {code}")      # B03 有两段时间范围，所以 7 条
calls, code, _, od = drive("2026-09-13", plan13, block_fail={f"B{k:02d}" for k in range(1, 8)})
check("13 块 7 块失败（过半）：停", calls[-2:] == ["block", "other"] and code == 1)
calls, code, _, od = drive("2026-09-14", plan13, block_fail={"B13"}, why=("api", 3))
d = deg_of(od)
check("13 块 1 块失败（原因：调用连续 3 次失败）：照常跑完，missing_blocks 的 why = 模型调用连续 3 次失败", calls == ALL_STEPS and d["missing_blocks"][0]["why"] == "模型调用连续 3 次失败" and d["missing_blocks"][0]["start"] == "19:00", str(d["missing_blocks"]))
calls, code, _, od = drive("2026-09-04")
check("没有块失败（也没有 plan）：全流程跑完，退出码 0，05_degraded.json 里什么都没缺", calls == ALL_STEPS and code is None and deg_of(od)["missing_blocks"] == [] and deg_of(od)["problems"] == [] and deg_of(od)["stop"] is None)

# --- 其他步骤失败（重试后仍失败）：降级，照常往下做；compose 失败才停
for st, key in (("other", "其他线"), ("verify", "回原文核对这步没成功"), ("voice", "声纹打分这步没成功")):
    calls, code, _, od = drive(f"2026-09-2{len(st) % 10}", plan13, step_fail={st: ("timeout", 2)})
    d = deg_of(od)
    check(f"{st} 重试后仍失败：降级，全流程照常跑完，problems 写明「{key}…」，missing_blocks 为空", calls == ALL_STEPS and code is None and st in d["steps"] and any(key in x for x in d["problems"]) and d["missing_blocks"] == [] and d["stop"] is None, f"{calls} {code} {d}")
calls, code, _, od = drive("2026-09-30", plan13, step_fail={"cross": ("api", 3)})
d = deg_of(od)
fb = open(os.path.join(od, "03_跨线.md"), encoding="utf-8").read()
check("cross 重试后仍失败：降级，照常跑完（verify、compose、edit 都跑）", calls == ALL_STEPS and code is None and "cross" in d["steps"] and "串联这步没成功（模型调用连续 3 次失败）" in d["problems"][0], f"{calls} {code} {d['problems']}")
check("cross 降级：03_跨线.md 是没经串联整理的原料（各块笔记原样），verify、compose 读得到", fb.startswith("（串联这一步没成功") and "## 各块笔记（按时间" in fb and "笔记 B04" in fb, fb[:300])
# 旧产物不能被当成这次的：先放一份旧的 04_核对.md，verify 降级后要删掉
os.makedirs(os.path.join(TMP, "理解", "2026-09-29"), exist_ok=True)
open(os.path.join(TMP, "理解", "2026-09-29", "04_核对.md"), "w").write("中午那次的旧核对")
calls, code, _, od = drive("2026-09-29", plan13, step_fail={"verify": ("timeout", 2)})
check("verify 降级：上一次（中午）留下的旧 04_核对.md 删掉，compose 读到的是「未交」，不是旧的", not os.path.exists(os.path.join(od, "04_核对.md")))
calls, code, _, od = drive("2026-09-28", plan13, step_fail={"cross": ("api", 3), "verify": ("api", 3), "other": ("api", 3)})
d = deg_of(od)
check("other、cross、verify 全失败：仍降级发布（compose 用各块笔记和各线摘要写），三条 problems", calls == ALL_STEPS and code is None and len(d["problems"]) == 3, f"{calls} {d['problems']}")
calls, code, _, od = drive("2026-09-27", plan13, step_fail={"compose": ("api", 3)})
d = deg_of(od)
check("compose 重试后仍失败：没有降级办法 → 停，edit、check、发布都不跑，退出码 1，stop 写明", calls[-1] == "compose" and code == 1 and d["stop"]["step"] == "compose" and "收口成稿（compose）这步失败了（模型调用连续 3 次失败）" in d["stop"]["why"], f"{calls} {code} {d['stop']}")
calls, code, _, od = drive("2026-09-26", plan13, step_fail={"plan": ("timeout", 2)})
check("plan 失败：停，后面一个都不跑，stop 写明", calls[-1] == "plan" and code == 1 and "分块（plan）这步失败了" in deg_of(od)["stop"]["why"], f"{calls} {code}")
calls, code, _, od = drive("2026-09-25", plan13, material_fail="这天没有可整理的材料：没有录音文字，定位、通知、短信通话、步数、手机使用、画面、各线摘要也都是空的")
d = deg_of(od)
check("前提缺失（material 步骤里发现没有任何材料）：停在 material，voice 之后一个都不跑，退出码 1，stop 写明且 premise=True", calls == ["material"] and code == 1 and d["stop"]["premise"] is True and "这天没有可整理的材料" in d["stop"]["why"], f"{calls} {code} {d['stop']}")

# --- 部分重跑不乱：--from-step 不会清掉没重跑的部分；模式不符的旧文件不沿用
rr = U.Run("2026-09-24", None, "night", False)
core.save_json(rr.p("05_degraded.json"), {"mode": "night", "missing_blocks": [{"start": "14:00", "end": "15:10", "why": "x"}], "steps": {"cross": {"why": "y", "sentence": "z"}}, "block_failed": {"failed": 1, "total": 3}, "stop": {"why": "旧的停下原因"}})
U.reset_deg(rr, ["cross", "verify", "compose"])
check("reset_deg：重跑 cross 之后 → cross 的降级清掉，没重跑的 block 缺失保留，旧的 stop 清掉", "cross" not in rr.deg["steps"] and rr.deg["missing_blocks"] and rr.deg["stop"] is None, str(rr.deg))
rr2 = U.Run("2026-09-24", None, "noon", False)
U.reset_deg(rr2, ["compose"])
check("reset_deg：旧文件是别的模式（中午 vs 凌晨共用一个目录）出的 → 不沿用", rr2.deg["missing_blocks"] == [] and rr2.deg["steps"] == {})
rr3 = U.Run("2026-09-24", None, "night", False)
U.reset_deg(rr3, ["plan", "block"])
check("reset_deg：重新 plan/block → 缺失清零（块划分变了，旧的时段不作数）", rr3.deg["missing_blocks"] == [] and rr3.deg["block_failed"] is None)

# ---------------------------------------------------------------- 3. edit 失败：运行记录如实记、整次不算失败
calls, code, _, _ = drive("2026-09-05", edit_soft=True)
rows = runs("2026-09-05")
edit_row = next(r for r in rows if r["kind"] == "step" and r["step"] == "edit")
check("edit 失败（登记 soft_fail）：运行记录里 edit 步骤 ok=False、fallback=True、带原因", edit_row["ok"] is False and edit_row.get("fallback") is True and "edit 调用失败" in edit_row["error"], str(edit_row))
check("edit 失败：别的步骤仍然 ok=True；整次不算失败（退出码 None/0），check 照跑", all(r["ok"] for r in rows if r["kind"] == "step" and r["step"] != "edit") and code is None and calls[-1] == "check")

# 真正的 step_edit 失败路径
day = "2026-09-06"
run = U.Run(day, None, "night", False)
core.save_json(run.p("05_成稿.json"), {"decisions": [], "todos": []})
orig_edit = U._edit
U._edit = lambda run, comp: (_ for _ in ()).throw(ValueError("boom"))
try:
    ret = U.step_edit(run)
finally:
    U._edit = orig_edit
check("step_edit 失败：返回 None、登记 soft_fail、写 05b_综合.fail.json、记 note", ret is None and "ValueError: boom" in run.soft_fail.get("edit", "") and os.path.exists(run.p("05b_综合.fail.json"))
      and any(r["kind"] == "note" and r["step"] == "edit" for r in runs(day)))
# 走一遍 run_step，看真实的 step_edit 失败后那一行
U._edit = lambda run, comp: (_ for _ in ()).throw(ValueError("boom"))
try:
    U.run_step(run, "edit")
finally:
    U._edit = orig_edit
row = [r for r in runs(day) if r["kind"] == "step" and r["step"] == "edit"][-1]
check("run_step(edit) 失败后：这一行 ok=False、fallback=True（以前是 ok=True）", row["ok"] is False and row.get("fallback") is True and "boom" in row["error"], str(row))

# ---------------------------------------------------------------- 3. 发布：edit 退回旧格式要进 problems（飞书「⚠️」行 + 07_published 的 problems）
check("fallback_problem 文案", P.fallback_problem("edit 失败：RuntimeError: x\n y") == "综合判断这次没成功，发的是旧格式（edit 失败：RuntimeError: x y）" and P.fallback_problem("") == "综合判断这次没成功，发的是旧格式")
wd = os.path.join(TMP, "pub", "2026-09-07")
os.makedirs(wd, exist_ok=True)
core.save_json(os.path.join(wd, "05_meta.json"), {"mode": "noon", "cutoff": "13:00"})
core.save_json(os.path.join(wd, "06_check.json"), {"items": [], "missing": 0})
saved = (P.core.need_disk, P.work_dir, P.skel_narr.load_edit, P.rebuild, P.phone_base, P.pub.local_answers, P.webcfg.page_url)
P.core.need_disk = lambda: None
P.work_dir = lambda d: wd
P.skel_narr.load_edit = lambda d, m=None: (None, "edit 失败：RuntimeError: edit 调用失败")
P.rebuild = lambda *a, **k: ({"narrated_by": "skel", "skel": {}, "events": [], "decisions": [], "todos": [], "questions": []}, os.path.join(wd, "x.html"))
P.phone_base = lambda: os.path.join(TMP, "phone")
P.pub.local_answers = lambda base: {}
P.webcfg.page_url = lambda d: "http://127.0.0.1:8765/x.html"
try:
    out = P.publish("2026-09-07", "noon", dry_run=True)
finally:
    (P.core.need_disk, P.work_dir, P.skel_narr.load_edit, P.rebuild, P.phone_base, P.pub.local_answers, P.webcfg.page_url) = saved
check("publish：edit 不能用 → 结果 problems 里有「综合判断这次没成功，发的是旧格式」，edit_fallback 记着原因，format=legacy",
      any("综合判断这次没成功" in x for x in out["problems"]) and out.get("format") == "legacy" and "edit 调用失败" in (out.get("edit_fallback") or ""), str(out["problems"]))
fz = open(out["feishu_file"], encoding="utf-8").read()
check("publish：飞书正文的「⚠️」行里有这句话", "⚠️" in fz and "综合判断这次没成功" in fz, fz[:200])
check("publish：06_check.json 的 edit_fallback 在试运行时不写（正式发布才写）", "edit_fallback" not in core.load_json(os.path.join(wd, "06_check.json")))

# ---------------------------------------------------------------- 1. 发布：降级发布（07_published 有 missing_blocks、problems 有给本人看的话）
def publish_degraded(day, mode="noon", dry_run=False, write_deg=None):
    """跑真的 skel/publish.publish（时间线重建、飞书推送、账本等换成假的），工作目录 = understand 刚才写的 理解/<日期>/。返回 (publish 的结果, 飞书正文, 标记文件内容或 None)。"""
    wd = os.path.join(TMP, "理解", day)
    os.makedirs(wd, exist_ok=True)
    core.save_json(os.path.join(wd, "05_meta.json"), {"mode": mode, "cutoff": "13:00" if mode == "noon" else None})
    core.save_json(os.path.join(wd, "06_check.json"), {"items": [], "missing": 0})
    if write_deg is not None:
        core.save_json(os.path.join(wd, "05_degraded.json"), write_deg)
    for f in ("07_published_noon.json", "07_published_night.json"):
        if os.path.exists(os.path.join(wd, f)):
            os.remove(os.path.join(wd, f))
    saved = (P.core.need_disk, P.work_dir, P.rebuild, P.phone_base, P.pub.local_answers, P.pub.collect_answers, P.pub.push_md, P.webcfg.page_url)
    sent = []
    P.core.need_disk = lambda: None
    P.work_dir = lambda d: wd
    P.rebuild = lambda *a, **k: ({"narrated_by": "skel", "skel": {}, "events": [], "decisions": [{"text": "定了一件事", "quote": "", "src": ""}], "todos": [], "questions": []}, os.path.join(wd, "x.html"))
    P.phone_base = lambda: os.path.join(TMP, "phone")
    P.pub.local_answers = lambda base: {}
    P.pub.collect_answers = lambda base: {}
    P.pub.push_md = lambda base, d, md, qs, m: (sent.append(md) or ("om_fake", {}))
    P.webcfg.page_url = lambda d: "http://127.0.0.1:8765/x.html"
    old_on = P.features.on
    P.features.on = lambda name: False         # 旧格式：不走 edit，problems 里只有降级的话
    try:
        out = P.publish(day, mode, dry_run=dry_run)
    finally:
        P.features.on = old_on
        (P.core.need_disk, P.work_dir, P.rebuild, P.phone_base, P.pub.local_answers, P.pub.collect_answers, P.pub.push_md, P.webcfg.page_url) = saved
    mk = os.path.join(wd, f"07_published_{mode}.json")
    return out, (sent[0] if sent else open(out["feishu_file"], encoding="utf-8").read()), (json.load(open(mk, encoding="utf-8")) if os.path.exists(mk) else None)


# 用刚才「13 块 2 块失败」那次 understand 真的写出来的 05_degraded.json（2026-09-10 是 night 模式，这里换成 noon 发布看格式：模式不符会被忽略，所以重新跑一次 noon 的）
calls, code, _, od = drive("2026-09-16", plan13, block_fail={"B05", "B08"}, mode="noon")
out, fz, mk = publish_degraded("2026-09-16", "noon")
want = [{"start": "11:00", "end": "11:51", "why": "模型连续 2 次超时"}, {"start": "14:00", "end": "15:10", "why": "模型连续 2 次超时"}]
check("降级发布：07_published_noon.json 写出来了（正式发布，不是试运行），missing_blocks 格式和内容固定", mk is not None and mk["missing_blocks"] == want, str(mk and mk["missing_blocks"]))
check("降级发布：missing_blocks 每条只有 start、end、why 三个字段，都是字符串，时刻 HH:MM", all(sorted(m) == ["end", "start", "why"] and all(isinstance(v, str) for v in m.values()) and len(m["start"]) == 5 and len(m["end"]) == 5 for m in mk["missing_blocks"]))
check("降级发布：07_published 的 problems 里有给本人看的完整句子（14:00–15:10 这段没理解到（模型连续 2 次超时），这段的事可能漏了）", "14:00–15:10 这段没理解到（模型连续 2 次超时），这段的事可能漏了" in mk["problems"] and "11:00–11:51 这段没理解到（模型连续 2 次超时），这段的事可能漏了" in mk["problems"], str(mk["problems"]))
check("降级发布：飞书正文的「⚠️」行里有这两句话；决定照常列出", "⚠️ " in fz and "14:00–15:10 这段没理解到（模型连续 2 次超时），这段的事可能漏了" in fz and "定了一件事" in fz, fz)
print("   （降级发布的飞书正文）\n" + "\n".join("     " + x for x in fz.splitlines()))
print("   （07_published 里的 missing_blocks）" + json.dumps(mk["missing_blocks"], ensure_ascii=False))
check("降级发布：degraded_steps 为空列表（只是块缺失）", mk["degraded_steps"] == [])
# 步骤降级也进 problems
calls, code, _, od = drive("2026-09-17", plan13, step_fail={"cross": ("api", 3), "verify": ("timeout", 2)}, mode="noon")
out, fz, mk = publish_degraded("2026-09-17", "noon")
check("降级发布：cross、verify 降级 → problems 里有对应的话，degraded_steps = [cross, verify]，missing_blocks 是空列表（字段仍在）",
      mk["missing_blocks"] == [] and mk["degraded_steps"] == ["cross", "verify"] and any("串联这步没成功" in x for x in mk["problems"]) and any("回原文核对这步没成功" in x for x in mk["problems"]), str(mk))
# 没有 05_degraded.json（老日子、没跑过新版）：missing_blocks 空列表
wd0 = os.path.join(TMP, "理解", "2026-09-18")
os.makedirs(wd0, exist_ok=True)
out, fz, mk = publish_degraded("2026-09-18", "noon")
check("没有 05_degraded.json：07_published 里 missing_blocks 仍有这个字段，是空列表；problems 没有多余的话", mk["missing_blocks"] == [] and mk["problems"] == [] and "⚠️" not in fz, str(mk))
# 模式不符（同一天中午、凌晨共用一个目录）：忽略
out, fz, mk = publish_degraded("2026-09-19", "noon", write_deg={"mode": "night", "missing_blocks": [{"start": "01:00", "end": "02:00", "why": "x"}], "problems": ["凌晨的话"], "steps": {}})
check("05_degraded.json 是别的模式（night）出的：noon 发布时忽略，不把凌晨的缺失写进中午的发布", mk["missing_blocks"] == [] and "凌晨的话" not in " ".join(mk["problems"]), str(mk))
# 试运行也有
out, fz, mk = publish_degraded("2026-09-20", "noon", dry_run=True, write_deg={"mode": "noon", "missing_blocks": [{"start": "14:00", "end": "15:10", "why": "模型连续 3 次超时"}], "problems": ["14:00–15:10 这段没理解到（模型连续 3 次超时），这段的事可能漏了"], "steps": {}})
check("试运行（dry-run）：结果和 result_noon.json 里也有 missing_blocks 和 problems；不写标记", mk is None and out["missing_blocks"][0]["start"] == "14:00" and out["problems"] == ["14:00–15:10 这段没理解到（模型连续 3 次超时），这段的事可能漏了"]
      and json.load(open(os.path.join(TMP, "理解", "2026-09-20", "07_publish_dryrun", "result_noon.json")))["missing_blocks"] == out["missing_blocks"])
# 坏文件不让发布出错
open(os.path.join(TMP, "理解", "2026-09-20", "05_degraded.json"), "w").write("{坏的")
check("05_degraded.json 坏了读不出：当没有降级，发布不出错", P.load_degraded(os.path.join(TMP, "理解", "2026-09-20"), "noon") == ([], [], []))

# ---------------------------------------------------------------- 1. 前提：做出来有没有意义
from types import SimpleNamespace as NS  # noqa: E402
PD = "2026-09-15"
bdir = os.path.join(TMP, "phone_fix")
os.makedirs(os.path.join(bdir, "audio", "recorder"), exist_ok=True)
os.makedirs(os.path.join(bdir, "audio", "apprec"), exist_ok=True)


def fake_ctx(sents=(), all_sents=(), **kw):
    c = NS(sents=list(sents), all_sents=list(all_sents), cut=86400, base=bdir, loc_evs=[], notif_rows=[], tel_evs=[], walk_evs=[], scenes=[], photo_list=[], unlocks=0)
    c.__dict__.update(kw)
    return c


def put_state(st):
    core.save_json(os.path.join(bdir, "audio", ".proc_state.json"), st)


prun = U.Run(PD, None, "night", False)
sent1 = {"t": 36000, "text": "你好", "drop": ""}
check("前提：有录音文字 → 可以做（返回空串）", U.premise_problem(prun, fake_ctx(sents=[sent1], all_sents=[sent1])) == "")
put_state({})
check("前提：没有录音文字、没有任何别的材料、也没有录音文件 → 停：这天没有可整理的材料", "没有可整理的材料" in U.premise_problem(prun, fake_ctx()), U.premise_problem(prun, fake_ctx()))
check("前提：没有录音文字，但有定位 / 通知 / 通话短信 / 步数 / 眼镜画面 / 手机使用 → 可以做（做出来有意义，缺的另有 problems）",
      all(U.premise_problem(prun, fake_ctx(**{k: v})) == "" for k, v in (("loc_evs", [1]), ("notif_rows", [1]), ("tel_evs", [1]), ("walk_evs", [1]), ("scenes", [1]), ("photo_list", [1]), ("unlocks", 3))))
rec = os.path.join(bdir, "audio", "recorder", "2026年9月15日 10点05分.mp3")
open(rec, "w").write("x")
put_state({})
why = U.premise_problem(prun, fake_ctx(loc_evs=[1], notif_rows=[1]))
check("前提：这天有录音文件但状态里根本没有（没转写）、一句文字都没有 → 停（哪怕有定位、通知：照做会把「没说话」当成事实）", "1 个录音文件没转写成文字" in why and "2026年9月15日 10点05分.mp3" in why and "没说话" in why, why)
put_state({"recorder/2026年9月15日 10点05分.mp3": {"start": core.day0(PD) + 36300, "error": "RuntimeError: MiniMax 超时", "finished": False}})
check("前提：状态里记着转写出错 → 停", "没转写成文字" in U.premise_problem(prun, fake_ctx(loc_evs=[1])))
put_state({"recorder/2026年9月15日 10点05分.mp3": {"start": core.day0(PD) + 36300, "error": 'RuntimeError: HTTP 422 {"message":"No clear speaker was detected. (711)"}', "finished": False}})
check("前提：MiniMax 判无人声（422 No clear speaker）不算转写失败 → 有别的材料就可以做", U.premise_problem(prun, fake_ctx(loc_evs=[1])) == "")
put_state({"recorder/2026年9月15日 10点05分.mp3": {"start": core.day0(PD) + 36300, "done_sec": 120.0, "finished": True}})
check("前提：录音文件处理完了（finished），只是没有人声文字 + 有别的材料 → 可以做", U.premise_problem(prun, fake_ctx(notif_rows=[1])) == "")
check("前提：录音处理完了、也没有别的材料 → 停：没有可整理的材料", "没有可整理的材料" in U.premise_problem(prun, fake_ctx()))
put_state({"recorder/2026年9月15日 10点05分.mp3": {"start": core.day0(PD) + 36300, "error": "RuntimeError: x"}})
check("前提：已经有一些录音文字（别的段转出来了）、另一个文件失败 → 可以做（缺的由 audio 的 problems 说明）", U.premise_problem(prun, fake_ctx(sents=[sent1], all_sents=[sent1])) == "")
check("前提：截止时刻之前的录音才算（中午 13:00 截止，下午的文件不算）", unprocessed_cut_ok if (unprocessed_cut_ok := (U.unprocessed_recordings(bdir, PD, 9 * 3600) == [])) else False)
check("recording_files_of_day：从文件名认日期（中文日期、rec_YYYYMMDD_HHMMSS、…_YYYYMMDDHHMMSS）", (
    open(os.path.join(bdir, "audio", "apprec", "rec_20260915_090000.m4a"), "w").write("x") or
    open(os.path.join(bdir, "audio", "apprec", "rec_20260914_090000.m4a"), "w").write("x") or
    sorted(U.recording_files_of_day(bdir, PD, 86400)) == ["apprec/rec_20260915_090000.m4a", "recorder/2026年9月15日 10点05分.mp3"]), str(U.recording_files_of_day(bdir, PD, 86400)))

# ---------------------------------------------------------------- 4. 原话核对把本人补充算进原文
base = os.path.join(TMP, "phone", "reports")
os.makedirs(base, exist_ok=True)
tl = os.path.join(TMP, "tlroot")
os.makedirs(os.path.join(tl, "理解", "_learn"), exist_ok=True)
os.makedirs(os.path.join(tl, "理解", "_feedback"), exist_ok=True)
with open(os.path.join(base, "answers.jsonl"), "w", encoding="utf-8") as f:
    for a in ({"day": "2026-10-16", "text": "老陈没回馈我，到时候我估计要去问他一下，我直接问他吧。"}, {"day": "2026-10-16", "text": "收到"},
              {"day": "2026-10-17", "text": "这是下一天才说的话不该进"}, {"day": "2026-08-01", "text": "两个多月前的话不该进"}, {"day": "2026-10-10", "text": "十月十号补充过的事实"}):
        f.write(json.dumps(a, ensure_ascii=False) + "\n")
open(os.path.join(tl, "理解", "_learn", "day_facts.jsonl"), "w", encoding="utf-8").write(
    json.dumps({"day": "2026-10-16", "text": "页面待办『给陈总发报价』：本人说已经发过了"}, ensure_ascii=False) + "\n")
open(os.path.join(tl, "理解", "_feedback", "tags.jsonl"), "w", encoding="utf-8").write(
    json.dumps({"day": "2026-10-15", "tag": "已办", "text": "系统写的待办文字", "note": "本人备注：对方已经回复了"}, ensure_ascii=False) + "\n")
texts = U.owner_texts("2026-10-16", os.path.join(TMP, "phone"), tl_root=tl)
joined = "".join(texts)
check("owner_texts：当天和 30 天内的回答、学反馈事实、待办备注都在", "我直接问他吧" in joined and "十月十号补充过的事实" in joined and "已经发过了" in joined and "对方已经回复了" in joined, str(texts))
check("owner_texts：「收到」之类的确认语、日期在这天之后的、30 天之前的不算", "收到" not in texts and "下一天才说" not in joined and "两个多月前" not in joined and "系统写的待办文字" not in joined, str(texts))
phone_only = [("手机文字稿", U.norm("今天上午聊了很多别的事情"), [(0, 0.0)])]
q = "我直接问他吧"
check("原话核对：只有手机文字稿时，本人补充里的原话找不到（修之前的 missing）", U.check_quote(phone_only, q)["status"] == "missing")
corpus = phone_only + [("本人补充与反馈", "".join(U.norm(t) for t in texts), None)]
res = U.check_quote(corpus, q)
check("原话核对：语料加上本人补充与反馈后，找得到（exact，来源写明）", res["status"] == "exact" and res["where"] == "本人补充与反馈", str(res))
check("原话核对：真正编造的话仍然找不到", U.check_quote(corpus, "我们明天去海边玩一整天")["status"] in ("missing", "partial") and U.check_quote(corpus, "我们明天去海边玩一整天")["status"] != "exact")

# ---------------------------------------------------------------- 5. 眼镜线不再要摘要
root = os.path.join(TMP, "disk", "个人记录")
for line in ("微信", "电脑", "眼镜"):
    os.makedirs(os.path.join(root, "时间线", "inbox", line), exist_ok=True)
    open(os.path.join(root, "时间线", "inbox", line, "2026-10-16.jsonl"), "w").write("{}\n" if line != "电脑" else "")
os.makedirs(os.path.join(root, "微信", "摘要"), exist_ok=True)
open(os.path.join(root, "微信", "摘要", "2026-10-16.md"), "w").write("微信摘要正文")
os.makedirs(os.path.join(root, "眼镜", "清单"), exist_ok=True)
open(os.path.join(root, "眼镜", "清单", "2026-10-16.json"), "w").write("{}")
old_core = (M.core.TL_ROOT, M.core.DISK)
M.core.TL_ROOT, M.core.DISK = os.path.join(root, "时间线"), os.path.join(TMP, "disk")
try:
    cnt = {x["line"]: x for x in M.inbox_counts("2026-10-16")}
    rows5 = {x["line"]: M.lines_row(x) for x in cnt.values()}
finally:
    M.core.TL_ROOT, M.core.DISK = old_core
check("material：眼镜 no_summary=True、清单在；微信有摘要；电脑没摘要但不是眼镜", cnt["眼镜"]["no_summary"] and cnt["眼镜"]["manifest"] and not cnt["微信"]["no_summary"] and cnt["微信"]["summary"] and not cnt["电脑"]["summary"], str(cnt))
check("material：骨架表里眼镜写「不出摘要」「清单在」，不写「不在」；电脑缺摘要仍写「不在」", "不出摘要" in rows5["眼镜"][2] and "清单在" in rows5["眼镜"][2] and "不在" not in rows5["眼镜"][2] and rows5["电脑"][2] == "不在", str(rows5))
open(os.path.join(root, "眼镜", "清单", "2026-10-16.json"), "w").close()
os.remove(os.path.join(root, "眼镜", "清单", "2026-10-16.json"))
M.core.TL_ROOT, M.core.DISK = os.path.join(root, "时间线"), os.path.join(TMP, "disk")
try:
    r2 = M.lines_row({x["line"]: x for x in M.inbox_counts("2026-10-16")}["眼镜"])
finally:
    M.core.TL_ROOT, M.core.DISK = old_core
check("material：当天没拍（没有清单）也不是问题：写「清单不在（当天没拍或还没拉回）」，不写摘要缺", "不出摘要" in r2[2] and "摘要未交" not in r2[2], str(r2))

# 没开又没有这天东西的线，不进材料（免得模型把「没装」当成「没交」）；开着的线或这天确实有东西的线照列
_empty = os.path.join(TMP, "empty-lines-root")
os.makedirs(_empty, exist_ok=True)
M.core.TL_ROOT, M.core.DISK = os.path.join(_empty, "时间线"), os.path.join(TMP, "disk-empty")
try:
    la = {n: M.line_active(n, "2026-10-16", root=_empty) for n in ("微信", "电脑", "眼镜")}
    cnt_empty = [x["line"] for x in M.inbox_counts("2026-10-16")]
    os.makedirs(os.path.join(_empty, "微信", "摘要"), exist_ok=True)
    open(os.path.join(_empty, "微信", "摘要", "2026-10-16.md"), "w").write("x")
    la_wx = M.line_active("微信", "2026-10-16", root=_empty)
finally:
    M.core.TL_ROOT, M.core.DISK = old_core
check("material.line_active：微信线没开、这天也没有它的东西 → 不列；电脑线、眼镜线配置里开着 → 列；微信线这天有摘要 → 列",
      la == {"微信": False, "电脑": True, "眼镜": True} and la_wx is True, str(la))
check("inbox_counts：没开且没东西的线不出现在「各线交来的东西」里", "微信" not in cnt_empty and "电脑" in cnt_empty, str(cnt_empty))

# cross / verify 的材料
day = "2026-10-16"
run = U.Run(day, None, "night", False)
core.save_json(run.p("01_plan.json"), {"overview": "测试", "blocks": [], "skip": []})
os.makedirs(run.p("blocks"), exist_ok=True)
captured = {}
old_ask, old_root, old_nsr = U.ask, U.ROOT, U.no_speech_reason
U.ask = lambda run, step, label, prompt, as_json=False, **kw: (captured.__setitem__(step, prompt) or ("ok", {}))
U.ROOT = root
U.no_speech_reason = lambda run: ""          # 这里测的是有语音时 verify 材料怎么拼；没有语音时直接跳过的另有用例（下面）
try:
    U.step_cross(run)
    U.step_verify(run)
    U.no_speech_reason = lambda run: "这天没有手机语音"
    n_before = len(captured)
    captured.pop("verify")
    shutil.rmtree(run.p("blocks"))             # 没有分块目录（纯电脑线的一天）也不能崩
    U.step_verify(run)
    check("没有手机语音：回原文核对直接跳过（不调模型、不抛错、写一份说明），不会进降级记录",
          "verify" not in captured and "没有手机语音" in open(run.p("04_核对.md"), encoding="utf-8").read() and "verify" not in run.deg["steps"] and "verify" not in run.degraded)
    U.no_speech_reason = lambda run: ""
    U.step_verify(run)
    check("有手机语音但没有分块目录：verify 材料照常拼出来，不抛 FileNotFoundError", "verify" in captured)
finally:
    U.ask, U.ROOT, U.no_speech_reason = old_ask, old_root, old_nsr
v = captured["verify"]
c = captured["cross"]
check("cross 材料：没有「眼镜线摘要」一节，有「眼镜线不出摘要」的说明；微信线摘要在", "## 眼镜线摘要" not in c and "眼镜线不出摘要" in c and "## 微信线摘要" in c and "微信摘要正文" in c)
check("cross 材料：电脑线摘要没交仍写「未交」（只有眼镜免）", "## 电脑线摘要" in c and "未交" in c.split("## 电脑线摘要", 1)[1][:200])
check("verify 材料：眼镜线不再写「摘要…（未交）」，有原料目录和清单；电脑线仍标未交", "眼镜线摘要" not in v and "眼镜线不出摘要" in v and "眼镜线原料目录" in v and "电脑线摘要" in v and "（未交）" in v)
check("cross / verify 材料：这天没有手机文字稿文件，就不列它的路径（不让模型去读不存在的文件）", "手机文字稿原文" not in c and "手机文字稿原文" not in v)
run.transcripts = os.path.join(TMP, "tr", "2026-10-16.jsonl")          # 有文件就列
os.makedirs(os.path.dirname(run.transcripts), exist_ok=True)
open(run.transcripts, "w", encoding="utf-8").write("{}\n")
os.makedirs(run.p("blocks"), exist_ok=True)
U.ask = lambda run, step, label, prompt, as_json=False, **kw: (captured.__setitem__(step, prompt) or ("ok", {}))
U.ROOT = root
U.no_speech_reason = lambda run: ""
try:
    U.step_cross(run)
    U.step_verify(run)
finally:
    U.ask, U.ROOT, U.no_speech_reason = old_ask, old_root, old_nsr
check("cross / verify 材料：有手机文字稿文件时照常列出路径", run.transcripts in captured["cross"] and run.transcripts in captured["verify"])
check("cross.md 提示词不再说眼镜线交摘要", "微信线、电脑线、眼镜线交来的线内摘要" not in open(os.path.join(SCRIPTS, "skel", "prompts", "cross.md"), encoding="utf-8").read())

# ---------------------------------------------------------------- 4. 用作者 10-16 的真实数据只读地重算原话核对（只有作者本机、设了 RIZHI_TEST_REAL_1016=<理解/2026-10-16 目录> 才跑；输出在临时目录）
REAL = os.environ.get("RIZHI_TEST_REAL_1016", "")
if REAL and os.path.exists(os.path.join(REAL, "05_成稿.json")):
    day = "2026-10-16"
    dst = os.path.join(TMP, "理解", day)
    os.makedirs(dst, exist_ok=True)
    for n in ("05_成稿.json", "05b_综合.json", "02_其他线.material.md", "05_events_snapshot.json", "05_meta.json", "voice_scores.json"):
        if os.path.exists(os.path.join(REAL, n)):
            shutil.copy(os.path.join(REAL, n), dst)
    real_before = open(os.path.join(REAL, "06_check.json"), "rb").read()
    # 10-17 10:07 正式目录的 06_check 已按新语料重算过（missing 1→0）；「旧结果」取重算前的备份，没有备份才用正式目录的
    OLD = os.path.join(os.path.dirname(SCRIPTS), "scratch", "check-recompute-1016", "06_check.json")
    old_json = json.loads(open(OLD, "rb").read() if os.path.exists(OLD) else real_before)
    run = U.Run(day, None, "night", False)
    doc = U.step_check(run)
    miss_old = [i for i in old_json["items"] if i["status"] == "missing"]
    check("10-16 离线重算：旧 06_check 有 1 条 missing（「我直接问他吧」）", len(miss_old) == 1 and miss_old[0]["quote"] == "我直接问他吧", str([i["quote"] for i in miss_old]))
    check("10-16 离线重算：新结果 missing 为 0，那条变成 exact、来源「本人补充与反馈」", doc["missing"] == 0 and any(i["quote"] == "我直接问他吧" and i["status"] == "exact" and i.get("where") == "本人补充与反馈" for i in doc["items"]),
          str({k: doc[k] for k in ("checked", "exact", "missing")}))
    check("10-16 离线重算：其余条目的判定没变（exact 比旧的多 1，其余数相同）", doc["exact"] == old_json["exact"] + 1 and doc["partial"] == old_json["partial"] and doc["no_quote"] == old_json["no_quote"])
    check("10-16 离线重算：正式目录的 06_check.json 一个字节没动", open(os.path.join(REAL, "06_check.json"), "rb").read() == real_before and run.out.startswith(TMP))
else:
    print("跳过 10-16 真实数据重算（没设 RIZHI_TEST_REAL_1016，或那个目录里没有成稿；这一组只在作者本机跑）")

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILS)} 项失败" if FAILS else "\n全部通过")
sys.exit(1 if FAILS else 0)
