#!/usr/bin/env python3
"""调试模式：让「Jev 操作手机」这条链每一步都留证据，事后能分清错在哪一层。

用法（都由 ph.py 调进来）：
  ph.py go "目标" --debug [--expect 名字1|名字2]   每步存：整屏截图、标注图（蓝框=读屏给 Jev 的候选，红框=Jev 选的，绿十字=点击点）、
                                                   发给 Jev 的完整请求和原始应答、闸门、点完后的截图；结束时给归因。
  ph.py audit                                      不问 Jev，只体检当前页的读屏：候选清单、名字来源、重叠、名字和屏幕文字对不对得上、标注图。
  ph.py verdict [run编号|last] 原因 [说明]         看完标注图后把裁定记下来（原因见 CAUSES）；
  ph.py debug-stats                                按原因统计，看错误主要出在哪一层。

一条链分五层，归因就是判断「第一个出错的是哪一层」：
  读屏   清单里有没有目标、名字对不对（视图树框、OCR、对照表）
  Jev    清单里有目标，它选没选对（op、tap_target 的概率和次选）
  闸     信心、黑名单、危险度、没登记图标这些闸拦得对不对
  执行   点的坐标在不在目标框里、点了页面变没变
  导航   当前页根本没有目标（走错页、没到、被弹层盖住），不是前面四层的错
--expect 给出「应该点的那个控件的名字（子串匹配，多个用 | 分隔）」，有了它才能自动归因；没有就只做机械检查，由人看标注图裁定。
"""
import json
import os
import re
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import imgtools

DBG = os.path.join(P.SCRATCH, "debug")
VERDICTS = os.path.join(DBG, "verdicts.jsonl")
KEEP_RUNS = 60
CAUSES = ["正确", "读屏缺项", "名字对不上", "Jev选错", "闸拦下", "闸误拦", "闸漏拦", "执行失败", "导航", "代码bug", "其他"]  # 闸拦下 = 按设计拦了（自动归因给的），看过之后改判闸误拦或闸漏拦或正确


def _slug(s):
    return re.sub(r"[^0-9A-Za-z一-鿿]+", "-", s).strip("-")[:24] or "run"


def _shot(path):
    """整屏原图（真机像素，和 OCR、视图树同一套坐标）。"""
    try:
        P.run(["screenshot", "--output", path])
    except Exception:
        return None
    return path if os.path.exists(path) and os.path.getsize(path) > 1000 else None


def _ocr(path):
    try:
        rows = json.loads(imgtools.run("ocr", path, "accurate", timeout=12))
    except Exception:
        return []
    return [r for r in rows if r["conf"] >= 0.5 and r["text"].strip()]


def _annotate(png, spec, out, width=900):
    sp = out + ".spec.json"
    json.dump(spec, open(sp, "w", encoding="utf-8"), ensure_ascii=False)
    try:
        imgtools.run("annotate", png, sp, out, str(width), timeout=20)
    except Exception:
        pass  # 没有标注工具（ToolMissing：没编译、没装 Pillow）或图坏了：不出标注图，下面返回 None
    finally:
        try:
            os.remove(sp)
        except OSError:
            pass
    return out if os.path.exists(out) else None


def _box(nodes, c):
    n = nodes[c["idx"]]
    return n["x"], n["y"], n["w"], n["h"]


def _common(a, b):
    """两个字符串有没有长度 >=2 的公共子串（名字「点赞数 4035」和 OCR 的「4035」、「搜索」和「搜索栏」都算对得上）。"""
    a, b = re.sub(r"\s+", "", a), re.sub(r"\s+", "", b)
    if not a or not b:
        return False
    for i in range(len(a)):
        for j in range(i + 2, min(len(a), i + 8) + 1):
            if a[i:j] in b:
                return True
    return len(a) == 1 and a in b


def _checks(nodes, cands, c, ocr_rows):
    """对一个候选做机械检查，返回问题列表（空 = 没发现问题）。图标名靠对照表，机器判不了对错，标成「需看图」。"""
    flags = []
    n = nodes[c["idx"]]
    x0, y0, x1, y1 = n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"]
    cx, cy = c["cx"], c["cy"]
    area = n["w"] * n["h"]
    # 只有「点击点被一个更小的候选盖着」才有风险（点中心会落到里面那个小控件上）；落在更大的容器里是正常嵌套（整行里的「详情」按钮）
    over = [d["name"][:12] for d in cands if d is not c and "idx" in d and _inside(nodes[d["idx"]], cx, cy) and nodes[d["idx"]]["w"] * nodes[d["idx"]]["h"] < area]
    if over:
        flags.append(f"点击点被更小的候选盖着 {over[:3]}：点中心会落到里面那个控件，不是这个")
    src = n.get("vt_src")
    if n["cls"] == "OCR":
        pass  # 本身就是 OCR 文字，没有「名字」和「框里的字」可比
    elif n["cls"] == "Icon" or src:
        if n["cls"] == "Icon":
            flags.append(f"图标名来自对照表（{src or '无'}），机器判不了对错，要看标注图")
    else:
        inside = [r["text"] for r in ocr_rows if x0 <= r["cx"] <= x1 and y0 <= r["cy"] <= y1]
        ot = " ".join(inside)
        if len(re.sub(r"\s+", "", ot)) >= 3 and not _common(c["name"], ot):  # 框里 OCR 只有一两个字多半是把图标认成了字（返回箭头认成「个」），不算
            flags.append(f"名字和框里的字对不上：名字「{c['name'][:16]}」框里 OCR「{' '.join(inside)[:20]}」（偏移或对照表错的典型表现）")
    sw, sh = P.screen_size()
    if n["w"] * n["h"] > 0.45 * sw * sh:
        flags.append("框很大（占屏幕近一半），点中心可能点在空白处")
    return flags


def _inside(n, x, y):
    return n["x"] <= x <= n["x"] + n["w"] and n["y"] <= y <= n["y"] + n["h"]


def _matches(name, expects):
    return any(e.lower() in name.lower() for e in expects)


class DebugRun:
    def __init__(self, goal, expect="", app=None, pkg=None, argv=None):
        os.makedirs(DBG, exist_ok=True)
        self.id = time.strftime("%m%d-%H%M%S") + "-" + _slug(goal)
        self.dir = os.path.join(DBG, self.id)
        os.makedirs(self.dir, exist_ok=True)
        self.goal, self.app, self.pkg = goal, app, pkg
        self.expects = [e.strip() for e in re.split(r"[|｜]", expect or "") if e.strip()]
        self.steps = []
        self.t0 = time.time()
        self._prune()

    def _prune(self):
        try:
            runs = sorted(d for d in os.listdir(DBG) if os.path.isdir(os.path.join(DBG, d)))
            for d in runs[:-KEEP_RUNS]:
                shutil.rmtree(os.path.join(DBG, d), ignore_errors=True)
        except OSError:
            pass

    # ---- 决策前：存证据、做机械检查 ----
    def decision(self, step, nodes, cands, inputs, kind, note, d, label, tgt, op, age):
        s = {"step": step, "chosen": tgt["name"] if tgt else None, "read": kind, "read_note": note, "n_cands": len(cands), "op": op, "label": label, "read_age_s": round(age, 1),
             "jev": {"op_conf": d.get("op_conf"), "target_conf": d.get("target_conf"), "confirm": d.get("confirm"), "elapsed": d.get("elapsed"),
                     "op_probs": d.get("op_probs"), "target_probs_top": None},
             "request": d.get("_state"), "answers": d.get("_answers"), "flags": [], "gate": None, "outcome": None}
        names = {c["key"]: c["name"] for c in cands + inputs}
        top = sorted((d.get("target_probs") or {}).items(), key=lambda kv: -kv[1])[:4]
        s["jev"]["target_probs_top"] = [[k, names.get(k, "?"), round(p, 2)] for k, p in top]
        s["cands"] = [{"key": c["key"], "kind": c["kind"], "name": c["name"], "pos": c["pos"], "cx": c["cx"], "cy": c["cy"],
                       "box": list(_box(nodes, c)), "cls": nodes[c["idx"]]["cls"], "src": nodes[c["idx"]].get("vt_src", "")} for c in cands]
        png = _shot(os.path.join(self.dir, f"step{step}_before.png"))
        ocr_rows = _ocr(png) if png else []
        s["page_texts"] = [r["text"] for r in ocr_rows][:60]
        if tgt:
            s["flags"] += _checks(nodes, cands, tgt, ocr_rows)
            s["tap_planned"] = [tgt["cx"], tgt["cy"]]
        if png:
            spec = [{"x": b["box"][0], "y": b["box"][1], "w": b["box"][2], "h": b["box"][3], "label": f'{b["key"]} {b["name"][:9]}', "style": "cand"} for b in s["cands"]]
            for c in inputs:
                x, y, w, h = _box(nodes, c)
                spec.append({"x": x, "y": y, "w": w, "h": h, "label": f'{c["key"]} 输入框', "style": "cand"})
            if tgt:
                x, y, w, h = _box(nodes, tgt)
                spec.append({"x": x, "y": y, "w": w, "h": h, "label": f'Jev 选 {tgt["key"]} {tgt["name"][:9]} {d.get("target_conf", 0):.2f}', "style": "chosen"})
                spec.append({"x": tgt["cx"], "y": tgt["cy"], "w": 0, "h": 0, "label": f'点 ({tgt["cx"]},{tgt["cy"]})', "style": "tap"})
            s["before_img"] = os.path.basename(_annotate(png, spec, os.path.join(self.dir, f"step{step}_before.jpg")) or "")
        # 期望目标是否在清单里（给最终归因用）
        if self.expects:
            s["present"] = [c["name"] for c in cands + inputs if _matches(c["name"], self.expects)]
            s["page_has_text"] = any(_matches(t, self.expects) for t in s["page_texts"])
        self.steps.append(s)
        return s

    def gate(self, name):
        if self.steps:
            self.steps[-1]["gate"] = name

    def outcome(self, step, tap_xy, changed, sim=None):
        if not self.steps:
            return
        s = self.steps[-1]
        s["tap_actual"] = list(tap_xy) if tap_xy else None
        s["outcome"] = "页面变了" if changed else "页面没变"
        if tap_xy and s.get("tap_planned") and (abs(tap_xy[0] - s["tap_planned"][0]) > 40 or abs(tap_xy[1] - s["tap_planned"][1]) > 40):
            s["flags"].append(f"实际点击点 {tuple(tap_xy)} 和决策时的 {tuple(s['tap_planned'])} 差了 40 像素以上（点之前复核时目标移动过）")
        if not changed and s["op"] == "TAP":
            s["flags"].append("点了页面没变：点偏、被吞（冷启动或弹层的第一下）、目标其实不可点，或页面没刷新（弹窗菜单不在读屏里时也这样）")
        png = _shot(os.path.join(self.dir, f"step{step}_after.png"))
        if png:
            _annotate(png, [], os.path.join(self.dir, f"step{step}_after.jpg"))
            s["after_img"] = f"step{step}_after.jpg"
            try:
                os.remove(png)
            except OSError:
                pass

    # ---- 结束：归因、写文件、打印 ----
    def _attribute(self, code):
        if not self.expects:
            return None
        decided = [s for s in self.steps if s["op"]]
        if not decided:
            return {"cause": "其他", "detail": "没走到 Jev 决策（读不到页面或被早期条件拦下），看 go 的输出"}
        for s in decided:
            if s["op"] == "TAP" and s.get("chosen") and _matches(s["chosen"], self.expects) and s.get("outcome"):
                if s["outcome"] == "页面没变":
                    return {"cause": "执行失败", "detail": f"步{s['step']} 点对了「{s['chosen'][:24]}」但页面没变（点偏或被吞），看标注图里绿十字是否在目标图标上", "step": s["step"]}
                return {"cause": "正确", "detail": f"步{s['step']} 点了「{s['chosen'][:24]}」，页面变了（按名字判断；名字是否真对应那个控件要看标注图）", "step": s["step"]}
        last = decided[-1]
        # 前面有一步点了页面没变（点偏或被吞），之后 Jev 因为历史里写着「没效果」把信心压低、目标又不在了：根因是那一步执行没生效，不是导航
        stuck = next((s for s in decided[:-1] if s["op"] == "TAP" and s.get("outcome") == "页面没变"), None)
        if stuck and not last.get("present"):
            return {"cause": "执行失败", "detail": f"步{stuck['step']} 点了「{(stuck.get('chosen') or '')[:20]}」页面没变（多半第一下被吞），之后 Jev 因历史写着没效果把信心压低，目标也没再出现；根因是那一步没生效", "step": stuck["step"]}
        if not last.get("present"):
            if last["read"] == "ocr":
                return {"cause": "读屏缺项", "detail": f"步{last['step']} 纯 OCR 读屏（{last['n_cands']} 项，没有图标）里没有「{'|'.join(self.expects)}」；目标若是图标就是读屏缺项，若屏幕上本来就没有它就是导航——看标注图确认", "step": last["step"]}
            if last.get("page_has_text"):
                return {"cause": "读屏缺项", "detail": f"步{last['step']} 屏幕上 OCR 有「{'|'.join(self.expects)}」的字，但读屏清单（{last['read']}，{last['n_cands']} 项）里没有", "step": last["step"]}
            return {"cause": "导航", "detail": f"步{last['step']} 这一页上没有目标（清单和屏幕文字里都没有「{'|'.join(self.expects)}」）：走错页、没到、或被弹层盖住", "step": last["step"]}
        if last["op"] == "TAP" and last.get("gate"):
            return {"cause": "闸拦下", "detail": f"步{last['step']} Jev 选了「{(last.get('chosen') or '')[:24]}」，被「{last['gate']}」闸拦下；看这个闸拦得对不对", "step": last["step"]}
        if last["op"] == "TAP":
            tops = last["jev"]["target_probs_top"] or []
            want = next((t for t in tops if _matches(t[1], self.expects)), None)
            return {"cause": "Jev选错", "detail": f"步{last['step']} 清单里有 {last['present'][:2]}，Jev 选了「{(last.get('chosen') or '')[:24]}」" + (f"；目标的概率只有 {want[2]}" if want else "；目标没进前 4 名"), "step": last["step"]}
        return {"cause": "Jev选错", "detail": f"步{last['step']} 清单里有 {last['present'][:2]}，Jev 却选了操作 {last['op']}", "step": last["step"]}

    def done(self, code, msg):
        attr = self._attribute(code)
        rec = {"id": self.id, "goal": self.goal, "app": self.app, "pkg": self.pkg, "expect": self.expects, "code": code,
               "msg": (msg or "").strip().splitlines()[0][:160] if msg else "", "total_s": round(time.time() - self.t0, 1), "attribution": attr, "steps": self.steps}
        json.dump(rec, open(os.path.join(self.dir, "run.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        lines = [f"# 调试记录 {self.id}", f"目标：{self.goal}　期望目标：{'|'.join(self.expects) or '（没给 --expect）'}　结束码 {code}", ""]
        out = [f"[调试] 记录 {os.path.relpath(self.dir, P.ROOT)}/（run.json 是完整证据，report.md 是汇总）"]
        for s in self.steps:
            tops = " ".join(f"{t[1][:8]}{t[2]}" for t in (s["jev"]["target_probs_top"] or [])[:3])
            row = f"步{s['step']} 读屏 {s['read']} {s['n_cands']}项 | {s['label'][:30]} 信心 {s['jev']['op_conf']:.2f}/{(s['jev']['target_conf'] or 0):.2f} 前几名 {tops} | 闸 {s['gate'] or '通过'} | {s['outcome'] or '没点'}"
            out.append("  " + row)
            lines.append("- " + row)
            for f in s["flags"]:
                out.append("    ⚠ " + f)
                lines.append("    - ⚠ " + f)
        if attr:
            out.append(f"  归因：【{attr['cause']}】{attr['detail']}")
            lines += ["", f"归因：**{attr['cause']}** {attr['detail']}"]
            try:
                with open(VERDICTS, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "run": self.id, "source": os.environ.get("PHONELAB_DEBUG_SOURCE", "auto"), "cause": attr["cause"], "detail": attr["detail"], "goal": self.goal}, ensure_ascii=False) + "\n")
            except OSError:
                pass
        else:
            out.append("  没给 --expect，只做了机械检查；Read 下面的标注图自己裁定，再 ph.py verdict last 原因")
        imgs = [os.path.join(os.path.relpath(self.dir, P.ROOT), s["before_img"]) for s in self.steps if s.get("before_img")]
        if imgs:
            out.append("  标注图（蓝框=给 Jev 的候选，红框=Jev 选的，绿十字=点击点）：" + "  ".join(imgs[-2:]))
        lines += ["", "标注图：" + "、".join(imgs)]
        open(os.path.join(self.dir, "report.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print("\n".join(out))
        return rec


# ---- audit：不问 Jev，只体检当前页读屏 ----
def audit_page(nodes, cands, hidden, kind, note, tag="audit"):
    os.makedirs(DBG, exist_ok=True)
    png = _shot(os.path.join(DBG, f"{tag}.png"))
    ocr_rows = _ocr(png) if png else []
    hidden = [dict(h, key=f"i{j}") for j, h in enumerate(hidden, 1)]
    allc = cands + hidden
    print(f"[体检] 读屏 {kind}：{note or '无障碍树'} | 候选 {len(cands)} 个，输入框 {len(hidden)} 个")
    if not imgtools.have("ocr"):
        print("[体检] OCR 不可用，「名字和框里的字对不上」这项没检查：" + imgtools.install_hint("ocr"))
    import uiread
    if uiread.last_dropped and kind == "fused":
        print(f"[体检] 已丢掉的空框（树里有、屏幕上没画）：{' '.join(uiread.last_dropped)}")
    print(f"{'key':4s} {'kind':6s} {'名字':26s} {'位置':10s} {'名字来源':16s} 检查")
    n_flag = 0
    for c in allc:
        fl = _checks(nodes, allc, c, ocr_rows)
        node = nodes[c["idx"]]
        mech = [f for f in fl if not f.startswith("图标名来自")]
        n_flag += bool(mech)
        print(f"{c['key']:4s} {c['kind']:6s} {(c['name'][:22] + ('★' if c.get('sel') else '')):26s} {c['pos']:10s} {(node.get('vt_src') or ('树' if kind == 'tree' else 'OCR')):16s} " + ("；".join(m[:46] for m in mech) if mech else ("需看图" if node["cls"] == "Icon" else "")))
    unnamed = [c["name"] for c in allc if c["name"].startswith("图标·")]
    print(f"[体检] 机械检查有问题 {n_flag} 项；没登记名字的图标 {len(unnamed)} 个{(' ' + ' '.join(unnamed[:8])) if unnamed else ''}；图标名对不对要看标注图")
    if png:
        spec = []
        for c in allc:
            x, y, w, h = _box(nodes, c)
            spec.append({"x": x, "y": y, "w": w, "h": h, "label": f'{c["key"]} {c["name"][:9]}', "style": "cand"})
        img = _annotate(png, spec, os.path.join(DBG, f"{tag}.jpg"))
        if img:
            print(f"[体检] 标注图 {os.path.relpath(img, P.ROOT)}（Read 它，核对每个蓝框上的名字是不是真的在那个控件上）")
        else:
            print("[体检] 没生成标注图：" + ("标注工具没跑通" if imgtools.have("annotate") else imgtools.install_hint("annotate")))


def cmd_verdict(argv):
    runs = sorted(d for d in os.listdir(DBG) if os.path.isdir(os.path.join(DBG, d))) if os.path.isdir(DBG) else []
    if len(argv) < 2:
        print("用法：ph.py verdict [run编号|last] 原因 [说明]；原因：" + "、".join(CAUSES))
        return 2
    rid, cause = argv[0], argv[1]
    if rid == "last":
        if not runs:
            print("没有调试记录")
            return 1
        rid = runs[-1]
    if cause not in CAUSES:
        print("原因要是这些之一：" + "、".join(CAUSES))
        return 2
    with open(VERDICTS, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "run": rid, "source": "人工", "cause": cause, "detail": " ".join(argv[2:])}, ensure_ascii=False) + "\n")
    print(f"已记：{rid} → {cause}")
    return 0


def cmd_stats(argv):
    if not os.path.exists(VERDICTS):
        print("还没有裁定记录（go --debug --expect 或 ph.py verdict 会写）")
        return 0
    rows = [json.loads(l) for l in open(VERDICTS, encoding="utf-8") if l.strip()]
    last = {}
    for r in rows:  # 同一个 run 以最后一条为准（人工裁定覆盖自动归因）
        last[r["run"]] = r
    import collections
    n_reg = sum(1 for r in last.values() if r["source"] == "regress")
    if "--all" not in argv:  # 回归场景的归因不代表真实使用，默认不算（--all 才算）
        last = {k: r for k, r in last.items() if r["source"] != "regress"}
    c = collections.Counter(r["cause"] for r in last.values())
    print(f"[调试统计] {len(last)} 次运行（人工 {sum(1 for r in last.values() if r['source'] == '人工')}，自动 {sum(1 for r in last.values() if r['source'] == 'auto')}；回归场景 {n_reg} 条另算，加 --all 一起看）")
    for k in CAUSES:
        if c.get(k):
            print(f"  {k:6s} {c[k]:3d}")
    bad = [r for r in last.values() if r["cause"] != "正确"]
    for r in bad[-8:]:
        print(f"  ✗ {r['run']} 【{r['cause']}】{r['detail'][:80]}")
    return 0
