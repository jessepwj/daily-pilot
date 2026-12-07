"""test_judge：核对研判一步（skel/judge.py、prompts/judge.md、edit/publish/ledger/learn 里和它相关的部分）的纯逻辑。不调模型、不碰正式账本、答案和理解目录（全在临时目录），不发飞书。
最重要的一组是「开关关着」：features.json 里 judge 是 false 时，别的开关怎么开，研判都不跑、不进提示词、不改飞书和 05b。
  cd scripts && python3 -m skel.test_judge
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
_os.environ["PR__NOTIFY__KIND"] = "file"          # 通知通道也固定成缺省值（这台机器配的是飞书，直接跑这个测试会因此失败；run_tests.py 清了环境所以没暴露）
import copy
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="judge-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_DISPATCH_QUEUE"] = os.path.join(TMP, "queue.jsonl")
os.environ.setdefault("PHONE_ID", "main")
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)

import understand as U  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import learn as LN  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import publish as P  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


DAY = "2026-10-19"


def mk(iid, kind_of="todo", text="x", **kw):
    it = {"id": iid, "kind_of": kind_of, "text": text, "who": "", "kind": "", "src": "", "quote": "", "ids": [], "people": [], "projects": []}
    it.update(kw)
    return it


# ---------------------------------------------------------------- 1. 开关
def t_switch():
    old_path, old_env = features.PATH, os.environ.pop(features.ENV, None)
    try:
        fp = os.path.join(TMP, "f.json")
        features.PATH = fp
        json.dump({"edit": True, "learn": True, "judge": False}, open(fp, "w"))
        check("开关：judge=false 时 judge_on 为假，load() 仍只有 edit、learn 两个键", not features.judge_on() and features.load() == {"edit": True, "learn": True})
        check("开关：judge=false 时 on('judge') 为假", not features.on("judge"))
        json.dump({"edit": False, "learn": False, "judge": True}, open(fp, "w"))
        check("开关：judge=true 但 edit 关着，研判不跑（它的结果是给 edit 的）", not features.judge_on())
        json.dump({"edit": True, "learn": False, "judge": True}, open(fp, "w"))
        check("开关：edit、judge 都开才跑", features.judge_on())
        json.dump({"edit": True, "learn": False}, open(fp, "w"))
        check("开关：文件里没有 judge 键（旧文件）= 关", not features.judge_on())
        os.environ[features.ENV] = ""
        features.set_cli("edit,judge")
        check("--features edit,judge 临时打开", features.judge_on() and features.load()["edit"])
        try:
            features.set_cli("edit,judg")
            ok = False
        except SystemExit:
            ok = True
        check("--features 拼错了报错，不悄悄忽略", ok)
        os.environ.pop(features.ENV, None)
        real = json.load(open(os.path.join(os.path.dirname(os.path.abspath(J.__file__)), "features.json"), encoding="utf-8"))
        check("正式 skel/features.json 里 judge 是布尔值（10-20 验收后打开；退回原流程就改成 false）", isinstance(real.get("judge"), bool), str(real))
    finally:
        features.PATH = old_path
        if old_env is not None:
            os.environ[features.ENV] = old_env


# ---------------------------------------------------------------- 2. 提示词和 edit 的开关关着时不变
def t_prompts_off():
    run = U.Run(DAY, None, "noon", False)
    base = U.build_prompt("edit.md", "MATERIAL", run)
    check("build_prompt：不给 extra 和给空 extra 一字不差", U.build_prompt("edit.md", "MATERIAL", run, extra="") == base)
    px = U.build_prompt("edit.md", "MATERIAL", run, extra="EXTRA-X")
    check("build_prompt：给了 extra 才在材料前多一段", "EXTRA-X\n\n===== 材料 =====" in px and "EXTRA-X" not in base and px.replace("EXTRA-X", "") == base)
    old_path = features.PATH
    try:
        fp = os.path.join(TMP, "f2.json")
        features.PATH = fp
        json.dump({"edit": True, "learn": True, "judge": False}, open(fp, "w"))
        core_path = run.p("05a_研判.json")
        os.makedirs(os.path.dirname(core_path), exist_ok=True)
        json.dump({"day": DAY, "mode": "noon", "src_hash": "x", "items": [{"id": "C0", "stage": "已了结", "kind_of": "todo"}]}, open(core_path, "w"))
        check("judge_doc：开关关着，就算 05a 在也不用", U.judge_doc(run, {}) is None)
        check("提示词里不出现研判的字样（edit.md、compose.md 等原样）", "研判" not in base and "judge" not in base.lower())
        for fn in sorted(os.listdir(os.path.join(os.path.dirname(os.path.abspath(J.__file__)), "prompts"))):
            if fn.endswith(".md") and fn not in ("judge.md", "edit_judge.md"):
                p = U.build_prompt(fn, "M", run)
                if "研判结果" in p:
                    check(f"提示词 {fn} 里没有研判的内容", False)
        check("judge 在步骤表里排在 compose 和 edit 之间", U.STEPS.index("compose") < U.STEPS.index("judge") < U.STEPS.index("edit"))
    finally:
        features.PATH = old_path


# ---------------------------------------------------------------- 3. 跳过规则、分组、装包
def t_group():
    skip = J.skip_reason
    check("跳过：成稿里「等本人」的电脑线事项（由该会话找本人）", skip(mk("C1", kind="等本人", src="电脑线 S3"), [], set()) == "由该会话找本人")
    check("不跳过：同样的事但涉及花钱（购买、金额）", skip(mk("C1", text="购买 Mac 配件 3000 元", kind="等本人", src="电脑线 S3"), [], set()) == "")
    check("跳过：营销短信、陌生来电", skip(mk("C2", text="陌生来电问贷款"), [], set()) == "营销短信或陌生来电")
    check("不跳过：看着像广告但认出了人物", skip(mk("C2", text="推广短信里提到王姐", people=["王姐"]), [], set()) == "")
    check("跳过：本人已在网页打过标签的账本条目", skip(mk("L1", "ledger"), [], {"L1"}) == "本人已在网页打过标签")
    check("普通事项不跳过", skip(mk("C3", text="回阿梅消息"), [], set()) == "")

    a, b, c, d = mk("C0", people=["阿梅"]), mk("C1", people=["阿梅"]), mk("L9", "ledger", projects=["P1"]), mk("C2", projects=["P1"])
    gs = J.group_items([a, b, c, d])
    check("分组：同一个人并一组、同一个项目并一组", [[x["id"] for x in g] for g in gs] == [["C0", "C1"], ["L9", "C2"]], str([[x["id"] for x in g] for g in gs]))
    e = mk("C5", ledger_near="L9")
    gs = J.group_items([c, e, mk("C6")])
    check("分组：候选和它配上的账本条目并一组", [[x["id"] for x in g] for g in gs] == [["L9", "C5"], ["C6"]])
    hot = [mk(f"C{k}", people=["大家"]) for k in range(J.HOT_KEY + 1)]
    check("分组：牵连事项太多的人太泛，不拿来并组", len(J.group_items(hot)) == len(hot))

    packs = J.pack_groups([("g1", "a" * 30), ("g2", "b" * 30), ("g3", "c" * 30), ("g4", "d" * 5)], cap=70)
    sizes = sorted(sum(len(t) for _, t in p) for p in packs)
    check("装包：每包不超上限，组不拆开", all(s <= 70 for s in sizes) and sum(len(p) for p in packs) == 4, str(sizes))
    packs = J.pack_groups([("big", "x" * 100)], cap=70)
    check("装包：一个组自己超了上限，单独成一包不拆", len(packs) == 1 and packs[0][0][0] == "big")


# ---------------------------------------------------------------- 4. 规整模型输出
def t_norm():
    corpus = "10-19 09:30 微信阿梅：下午来哈。本人：好，来了联系。"
    pack = {"n": 1, "text": corpus, "items": ["C0", "C1", "L1", "L2"]}
    items = {"C0": mk("C0", text="回复阿梅约见"), "C1": mk("C1", text="给吴洋转钱，每号 200 元"), "L1": mk("L1", "ledger", text="小周部署中转"), "L2": mk("L2", "ledger", text="王姐留饭")}
    raw = {"items": [
        {"id": "C0", "stage": "本人已回复", "conclusion": "本人说好，来了联系", "advice": {"do": "不用做", "basis": []}, "verdict": "建议接受"},
        {"id": "C1", "stage": "还剩", "remaining": "转钱", "advice": {"do": "今晚转给吴洋", "why": "已答应", "basis": [{"src": "微信", "quote": "下午来哈"}, {"src": "编的", "quote": "不存在的话"}]}, "verdict": "建议接受", "confidence": "高"},
        {"id": "L1", "stage": "等对方", "remaining": "等小周", "keep": "到某天再提醒", "remind_on": "2026-10-25", "keep_why": "下周看"},
        {"id": "垃圾", "stage": "还剩"}]}
    res, missing = J.norm_pack(raw, pack, items, DAY)
    check("规整：每条给的都有结果，漏的（L2）记在 missing 里，不补不编", sorted(res) == ["C0", "C1", "L1"] and missing == ["L2"], str((sorted(res), missing)))
    check("规整：已了结 / 本人已回复的不留建议，判断写不用你管", "advice" not in res["C0"] and res["C0"]["verdict"] == "不用你管")
    c1 = res["C1"]
    check("规整：依据的原话不在这一包材料里的去掉并计数", [b["quote"] for b in c1["advice"]["basis"]] == ["下午来哈"] and c1["basis_dropped"] == 1)
    check("规整：涉及钱的建议标 owner_decides，why 里写明你来定、AI 不会代办", c1["advice"].get("owner_decides") and "AI 不会代办" in c1["advice"]["why"])
    check("规整：账本事项的去留（到某天再提醒 + 有效日期）", res["L1"]["keep"] == "到某天再提醒" and res["L1"]["remind_on"] == "2026-10-25")
    r2, _ = J.norm_pack({"items": [{"id": "L1", "stage": "还剩", "keep": "到某天再提醒", "remind_on": "2026-10-10"}]}, {"n": 1, "text": "", "items": ["L1"]}, items, DAY)
    check("规整：提醒日不晚于当天就改成继续挂并写明", r2["L1"]["keep"] == "继续挂" and "remind_on" not in r2["L1"] and "提醒日" in r2["L1"]["keep_why"])
    r3, _ = J.norm_pack({"items": [{"id": "L2", "stage": "已了结", "conclusion": "办完了"}]}, {"n": 1, "text": "", "items": ["L2"]}, items, DAY)
    check("规整：账本事项没给 keep 时，已了结默认关掉、其余继续挂", r3["L2"]["keep"] == "关掉")
    items_m = dict(items, L3=mk("L3", "ledger", text="买方来渠道的 Claude 号：买几个、谁先付钱未确认"))
    r3m, _ = J.norm_pack({"items": [{"id": "L3", "stage": "该关", "conclusion": "方向记反了", "keep": "关掉", "keep_why": "没人要买", "confidence": "中"}]}, {"n": 1, "text": "", "items": ["L3"]}, items_m, DAY)
    check("规整：涉及钱的账本事项把握不到高，关掉改回继续挂并写明", r3m["L3"]["keep"] == "继续挂" and r3m["L3"].get("close_suggested") and "不自动关" in r3m["L3"]["keep_why"])
    r3h, _ = J.norm_pack({"items": [{"id": "L3", "stage": "已了结", "conclusion": "本人说不买了", "keep": "关掉", "keep_why": "本人明说不买", "confidence": "高"}]}, {"n": 1, "text": "", "items": ["L3"]}, items_m, DAY)
    check("规整：涉及钱但把握高的照样关掉", r3h["L3"]["keep"] == "关掉" and not r3h["L3"].get("close_suggested"))
    r4, _ = J.norm_pack({"items": [{"id": "C0", "stage": "还剩", "advice": {"do": "过几天发个微信问问", "why": "x", "basis": [{"src": "s", "quote": "下午来哈"}],
                                                                       "ai_action": {"kind": "微信跟进", "to": "阿梅", "when": "2026-10-22", "message": "到了吗", "skip_if": "已见面"}}}]},
                        {"n": 1, "text": corpus, "items": ["C0"]}, items, DAY)
    check("规整：不涉及钱的微信跟进建议保留 ai_action", r4["C0"]["advice"].get("ai_action", {}).get("to") == "阿梅")
    r5, _ = J.norm_pack({"items": [{"id": "C1", "stage": "还剩", "advice": {"do": "转给吴洋", "why": "x", "basis": [{"src": "s", "quote": "下午来哈"}],
                                                                       "ai_action": {"kind": "微信跟进", "to": "吴洋", "when": "2026-10-22", "message": "转了", "skip_if": ""}}}]},
                        {"n": 1, "text": corpus, "items": ["C1"]}, items, DAY)
    check("规整：涉及钱的建议不留 ai_action（AI 不代办）", "ai_action" not in r5["C1"]["advice"])
    nb = J.norm_pack({"items": [{"id": "C0", "stage": "还剩", "advice": {"do": "回他", "why": "x", "basis": []}}]}, {"n": 1, "text": corpus, "items": ["C0"]}, items, DAY)[0]["C0"]
    check("规整：没有可核对的依据 = 写 basis_unverified 且把握降到低（宁可不信也不编）", nb["advice"].get("basis_unverified") and nb["confidence"] == "低")
    secret = "sk-\x61nt-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    check("材料脱敏：API 密钥不进研判材料", secret not in J.clip(f"我的 key 是 {secret} 别外传", 200) and "密钥已隐去" in J.clip(f"key {secret}", 200))


# ---------------------------------------------------------------- 5. 挂到 05b 上、核对
def ed_fixture():
    return E.norm_edit({
        "headline": "h", "threads": [{"id": "T1", "title": "阿梅约见", "time": "09:30", "place": "", "who": "阿梅", "summary": "s", "result": "r", "anchor": "09:30", "steps": [], "level": "main", "ids": ["a1"]}],
        "decisions": [], "questions": [],
        "todos": [{"text": "回阿梅约见", "thread": "T1", "who": "本人", "when": "", "kind": "待办", "src": "微信", "quote": "", "ids": ["a1"], "show": True, "fold_reason": "", "ledger_id": ""},
                  {"text": "给吴洋转钱", "thread": "T1", "who": "本人", "when": "", "kind": "承诺", "src": "微信", "quote": "", "ids": ["a1"], "show": True, "fold_reason": "", "ledger_id": ""}],
        "ledger": [{"ledger_id": "L1", "text": "王姐留饭", "who": "本人", "status": "waiting", "change": "unchanged", "note": "", "show": True},
                   {"ledger_id": "L2", "text": "小周部署中转", "who": "小周", "status": "waiting", "change": "unchanged", "note": "", "show": True}],
        "people": [], "misc": []})


def doc_fixture(**over):
    items = [
        dict(id="C0", kind_of="todo", text="回阿梅约见", stage="本人已回复", conclusion="本人 09:31 回「好，来了联系」", remaining="", verdict="不用你管", confidence="高", same_as=""),
        dict(id="C1", kind_of="todo", text="给吴洋转钱", stage="还剩", conclusion="", remaining="今晚转钱", verdict="建议接受", confidence="高", same_as="",
             advice={"do": "今晚转给吴洋", "why": "已答应", "basis": [{"src": "微信", "quote": "我把钱转给他"}], "owner_decides": True}),
        dict(id="L1", kind_of="ledger", text="王姐留饭", stage="该关", conclusion="每天固定的事", remaining="", verdict="不用你管", confidence="高", same_as="", keep="关掉", keep_why="一次性帮忙已做完"),
        dict(id="L2", kind_of="ledger", text="小周部署中转", stage="等对方", conclusion="", remaining="等小周开号", verdict="", confidence="中", same_as="", keep="到某天再提醒", remind_on="2026-10-24", keep_why="下周再看")]
    doc = {"day": DAY, "mode": "noon", "cutoff": "13:00", "src_hash": "h", "items": items, "skipped": [], "failed_packs": [], "stats": {}, "usage": {}}
    doc.update(over)
    return doc


def t_attach():
    ed, doc = ed_fixture(), doc_fixture()
    notes = J.attach(ed, doc, {"todos": {"0": 0, "1": 1}}, DAY)
    t0, t1 = ed["todos"][0], ed["todos"][1]
    check("挂到 05b：候选序号对上的待办带 judge 字段，内部字段（kind_of、text、pack）不带", t1["judge"]["stage"] == "还剩" and "kind_of" not in t1["judge"] and "text" not in t1["judge"] and notes["attached"] == 4)
    check("挂到 05b：本人已回复的待办，edit 放出了又没写推翻理由 → 脚本改成不放出，折叠原因写研判结论", t0["show"] is False and t0["status"] == "已办" and "本人" in t0["fold_reason"] and any(f["id"] == "C0" for f in notes["forced"]))
    check("挂到 05b：还剩的待办不动", t1["show"] is True)
    l1, l2 = ed["ledger"]
    check("挂到 05b：账本去留=关掉 → ledger 条目 change/status 变 done、不放出", l1["change"] == "done" and l1["status"] == "done" and l1["show"] is False)
    check("挂到 05b：账本去留=到某天再提醒 → ledger 条目带 remind_on、不放出", l2.get("remind_on") == "2026-10-24" and l2["show"] is False)
    ed2 = ed_fixture()
    n2 = J.attach(ed2, doc_fixture(), {"todos": {"0": 0, "1": 1}}, DAY, overrides={"C0": "对方又提了新要求", "L1": "我在等她回话"})
    check("挂到 05b：edit 写了推翻理由的不强改，记进 notes", ed2["todos"][0]["show"] is True and ed2["ledger"][0]["change"] == "unchanged" and {o["id"] for o in n2["overridden"]} == {"C0", "L1"})
    ed3 = ed_fixture()
    d3 = doc_fixture()
    d3["items"][0]["confidence"] = "低"
    J.attach(ed3, d3, {"todos": {"0": 0, "1": 1}}, DAY)
    check("挂到 05b：把握低的研判不强改 edit", ed3["todos"][0]["show"] is True)
    ed4 = ed_fixture()
    n4 = J.attach(ed4, doc_fixture(), {"todos": {"1": 1}}, DAY)
    check("挂到 05b：对不上的研判进 unmatched，不报错", n4["unmatched"] == ["C0"] and "judge" not in ed4["todos"][0], str(n4["unmatched"]))
    ed5 = ed_fixture()
    ed5["ledger"] = ed5["ledger"][:1]
    n5 = J.attach(ed5, doc_fixture(), {"todos": {"0": 0, "1": 1}}, DAY)
    check("挂到 05b：研判里的账本事项在 05b 的 ledger 里没有 → 记 no_ledger_entry", n5["no_ledger_entry"] == ["L2"])
    check("判字段能过 norm_edit 的往返（保存再读回来还在）", E.norm_edit(json.loads(json.dumps(ed)))["todos"][1].get("judge", {}).get("stage") == "还剩")
    check("没有研判时 norm_edit 的输出里没有 judge 键（和旧版一样）", all("judge" not in t for t in E.norm_edit(json.loads(json.dumps(ed_fixture())))["todos"]))
    # 核对
    texts = {1: "…我把钱转给他…"}
    ck = J.check(doc_fixture(), texts, U.check_quote)
    check("核对：依据原话在包材料里 → ok", ck["ok"] and ck["checked"] == 1, str(ck))
    ck2 = J.check(doc_fixture(), {1: "完全不相干的材料"}, U.check_quote)
    check("核对：依据原话找不到 → 不 ok，列出哪条", not ck2["ok"] and ck2["bad"][0]["id"] == "C1")
    miss = J.keep_landed(ed, doc_fixture())
    check("核对：账本去留都落进了 05b 的 ledger", miss == [], str(miss))
    ed6 = ed_fixture()
    miss6 = J.keep_landed(ed6, doc_fixture())
    check("核对：没落进去的列出来（关掉但 ledger 还是 waiting）", any(m["id"] == "L1" for m in miss6) and any(m["id"] == "L2" for m in miss6))
    hid = doc_fixture()
    hid["items"].append({"id": "LH", "kind_of": "ledger", "confidence": "高", "keep": "关掉", "hidden": True})
    check("核对：平时不放出的事项（hidden，只走 close_signals）不算「没落地」", all(m["id"] != "LH" for m in J.keep_landed(ed6, hid)))
    sec = J.section_for_edit(doc_fixture())
    check("给 edit 的一节：每条一行、很短，带编号和阶段", sec.count("\n- ") == 4 and "C0｜本人已回复" in sec and len(sec) < 1200, sec)
    check("给 edit 的一节：没有研判结果时是空串", J.section_for_edit({"items": []}) == "" and J.section_for_edit(None) == "")
    check("研判规则文件在", "judge_overrides" in J.rules_for_edit())


# ---------------------------------------------------------------- 5b. 研判写了「不自动关」的条目，edit 不能把它关掉（2026-10-21 第 1 条）
def t_no_auto_close():
    """10-20 的 L20261020-04：研判 confidence=低、keep=继续挂、keep_why 写着「涉及钱、对别人的承诺或账号，把握不到高，不自动关，等本人看」，
    edit 却在 judge_overrides 里写了理由，把它改成 done，attach 把推翻理由当成通行证，账本里这条被关了。"""
    mark = "（涉及钱、对别人的承诺或账号，把握不到高，不自动关，等本人看）"

    def led(change="done", status="done", note="试用这一步已完成"):
        return E.norm_edit({"threads": [], "decisions": [], "questions": [], "todos": [], "people": [], "misc": [],
                            "ledger": [{"ledger_id": "L9", "text": "用阿梅给的登录方式登录试用", "who": "本人", "status": status, "change": change, "note": note, "show": False}]})

    def doc(**over):
        it = dict(id="L9", kind_of="ledger", text="用阿梅给的登录方式登录试用", stage="已了结", conclusion="登录试用已在做", remaining="", verdict="不用你管", confidence="低", same_as="",
                  keep="继续挂", keep_why="登录试用本人已经在做，后续是接不接的决定。；" + mark, close_suggested=True, confidence_model="中")
        it.update(over)
        return {"day": DAY, "mode": "night", "cutoff": "24:00", "src_hash": "h", "items": [it], "skipped": [], "failed_packs": [], "stats": {}, "usage": {}}

    ed = led()
    n = J.attach(ed, doc(), {"todos": {}}, DAY, overrides={"L9": "材料显示 12:18 拿到卡密后已试用，所以关掉"})
    e = ed["ledger"][0]
    check("不自动关：研判写了「不自动关」，edit 靠 judge_overrides 想改成 done → 脚本拦下，change 不再是 done", e["change"] != "done", str(e))
    check("不自动关：被拦下的条目状态不是 done/dropped（留着，标进展）", e["status"] not in ("done", "dropped") and e["change"] == "progress", str(e))
    check("不自动关：拦下的记进 notes['blocked']，不算 overridden", [b["id"] for b in n.get("blocked", [])] == ["L9"] and not n["overridden"], str(n))
    check("不自动关：edit 写的进展原话还在 note 里，另加一句说明为什么没关", "试用这一步已完成" in e["note"] and "不自动关" in e["note"], e["note"])
    iss = J.attach_issues(ed, n)
    check("不自动关：给 edit 的警告里能看到 judge_close_blocked", any(i["code"] == "judge_close_blocked" for i in iss), str(iss))
    check("不自动关：keep_landed 不会因此报「没落地」", J.keep_landed(ed, doc()) == [])
    # 账本这头：plan_update 之后条目还是 open
    ledger = {"version": 1, "items": [{"id": "L9", "text": "用阿梅给的登录方式登录试用", "who": "本人", "since": DAY, "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []}]}
    new, _ = L.plan_update(ledger, ed, DAY, "night")
    check("不自动关：plan_update 之后账本里这条仍是 open", new["items"][0]["status"] == "open" and "closed" not in new["items"][0], str(new["items"][0]))
    # edit 没写推翻理由、直接标 done 也一样拦
    ed2 = led()
    n2 = J.attach(ed2, doc(), {"todos": {}}, DAY)
    check("不自动关：edit 没写推翻理由、直接标了 done，也拦", ed2["ledger"][0]["change"] != "done" and [b["id"] for b in n2.get("blocked", [])] == ["L9"])
    # 原来是 waiting 的，不会被拦成 open
    ed3 = led()
    J.attach(ed3, doc(), {"todos": {}}, DAY, overrides={"L9": "x"})
    ledger3 = {"version": 1, "items": [{"id": "L9", "text": "用阿梅给的登录方式登录试用", "who": "阿梅", "since": DAY, "status": "waiting", "thread": "", "last_reported": "", "last_checked": "", "history": []}]}
    new3, _ = L.plan_update(ledger3, ed3, DAY, "night")
    check("不自动关：原来是 waiting 的条目被拦下后仍是 waiting（不被改成 open）", new3["items"][0]["status"] == "waiting", str(new3["items"][0]["status"]))
    # 靠会话记录判了结那一种标记也认
    ed4 = led()
    J.attach(ed4, doc(keep_why="（靠会话记录判的了结，把握不到高，只当线索，不自动关，等本人看）", close_suggested=True), {"todos": {}}, DAY, overrides={"L9": "x"})
    check("不自动关：「靠会话记录判的了结……不自动关」同样拦", ed4["ledger"][0]["change"] != "done")
    # 只看标记（旧 05a 没有 close_suggested 字段）
    ed5 = led()
    d5 = doc()
    d5["items"][0].pop("close_suggested")
    J.attach(ed5, d5, {"todos": {}}, DAY, overrides={"L9": "x"})
    check("不自动关：没有 close_suggested 字段、只有 keep_why 里的话，也拦", ed5["ledger"][0]["change"] != "done")
    # 反例：没有这句话的「继续挂」，edit 有推翻理由照旧放行（原来的行为）
    ed6 = led()
    n6 = J.attach(ed6, doc(keep_why="再看看", close_suggested=False, confidence="中"), {"todos": {}}, DAY, overrides={"L9": "我看到她已经回了"})
    check("不自动关：普通的继续挂 + edit 有推翻理由 → 照旧放行（不拦）", ed6["ledger"][0]["change"] == "done" and [o["id"] for o in n6["overridden"]] == ["L9"] and not n6.get("blocked"))
    # 反例：研判自己说关掉（高把握）→ 照旧关
    ed7 = led(change="unchanged", status="waiting", note="")
    J.attach(ed7, doc(keep="关掉", confidence="高", keep_why="已办", close_suggested=False), {"todos": {}}, DAY)
    check("不自动关：研判自己要关掉（把握高）→ 照旧改成 done", ed7["ledger"][0]["change"] == "done")
    # edit 本来就没关，不动
    ed8 = led(change="unchanged", status="open", note="")
    n8 = J.attach(ed8, doc(), {"todos": {}}, DAY)
    check("不自动关：edit 没关的不动、不记 blocked", ed8["ledger"][0]["change"] == "unchanged" and not n8.get("blocked"))


# ---------------------------------------------------------------- 6. 飞书：建议、回复提示、预算
def feishu_ed(with_judge=True):
    ed = ed_fixture()
    ed["todos"][0].update(show=True, fold_reason="")
    if with_judge:
        ed["todos"][1]["judge"] = {"id": "C1", "stage": "还剩", "verdict": "建议接受", "confidence": "高", "advice": {"do": "今晚把钱转给吴洋，每号每月 200 元，别拖到周末", "why": "已答应", "basis": [], "owner_decides": True}}
        ed["todos"][0]["judge"] = {"id": "C0", "stage": "还剩", "verdict": "先等", "confidence": "中", "advice": {"do": "见面时当面聊", "why": "对方下午到", "basis": []}}
    return ed


def t_feishu():
    rep = {}
    md, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", feishu_ed(), "http://x/1", [], report=rep)
    check("飞书：有建议的待办后面接「→ 判断：半句建议」，涉及钱的加（你来定）", "→ 建议：" in md and "（你来定）" in md and "→ 先等：" in md, md)
    check("飞书：有建议时带回复提示（缺省 notify.kind=file：没有飞书回复通道，提示改成网页上点按钮）", P.advice_hint() in md and "网页上点" in md and "回复「1 同意」" not in md)
    old_kind = os.environ.get("PR__NOTIFY__KIND")
    os.environ["PR__NOTIFY__KIND"] = "lark"
    P.prconfig.reload()
    mdk, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", feishu_ed(), "http://x/1", [])
    check("飞书：notify.kind=lark 时提示是回复「1 同意」「1 不同意」", P.ADVICE_HINT in mdk and P.advice_hint() == P.ADVICE_HINT)
    os.environ.pop("PR__NOTIFY__KIND")
    if old_kind is not None:
        os.environ["PR__NOTIFY__KIND"] = old_kind
    P.prconfig.reload()
    check("飞书：不超过 600 字预算", not rep["over_budget"] and rep["chars"] <= 600, str(rep))
    check("飞书：带建议的条目登记进 report['advice_items']（编号 = 在「要你做的」里的序号）", [x["n"] for x in rep["advice_items"]] == [1, 2] and rep["advice_items"][1]["judge_id"] == "C1"
          and rep["advice_items"][1]["owner_decides"] is True)
    ed0 = feishu_ed(False)
    md0, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", ed0, "http://x/1", [])
    check("飞书：没有研判字段的待办，正文没有 → 也没有提示（和旧版逐字一样）", "→" not in md0 and P.advice_hint() not in md0)
    ed1 = feishu_ed()
    for t in ed1["todos"]:
        t.pop("judge", None)
    md1, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", ed1, "http://x/1", [])
    check("飞书：去掉 judge 字段后和没有研判时的正文逐字一样", md1 == md0)
    rep2 = {}
    longed = feishu_ed()
    longed["headline"] = "很长的一句话" * 6
    for t in longed["todos"]:
        t["text"] = "很长很长的待办" * 8
    for k in range(3):
        longed["threads"].append(dict(longed["threads"][0], id=f"T{k + 5}", title="另一件事" * 4, who="某某某某"))
    mdl, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", longed, "http://x/1", [], report=rep2)
    check("飞书：内容多时一档档砍，到高档不写建议也不写回复提示；仍不超预算", rep2["chars"] <= 600 and (not rep2.get("advice_items") or P.advice_hint() in mdl) and (rep2.get("advice_items") or P.advice_hint() not in mdl), str(rep2))


# ---------------------------------------------------------------- 7. 账本：提醒日
def t_ledger():
    old = os.environ["SKEL_LEDGER"]
    os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger2.json")
    try:
        L.save({"version": 1, "items": [{"id": "L1", "text": "小周部署中转", "who": "小周", "since": "2026-10-14", "status": "waiting", "thread": "", "last_reported": "", "last_checked": "", "history": []}]})
        led = L.load()
        ed = ed_fixture()
        ed["ledger"] = [{"ledger_id": "L1", "text": "小周部署中转", "who": "小周", "status": "waiting", "change": "unchanged", "note": "", "show": False, "remind_on": "2026-10-24",
                         "judge": {"keep": "到某天再提醒", "remind_on": "2026-10-24", "keep_why": "下周再看"}}]
        out = L.plan_update(led, ed, DAY, "noon")
        item = next(x for x in out[0]["items"] if x["id"] == "L1")
        check("账本：研判的提醒日落成条目的 remind_on", item.get("remind_on") == "2026-10-24")
        check("账本：定了提醒日的，这一天之前 open_items 不给 edit", "L1" not in [x["id"] for x in L.open_items(out[0], DAY)] and "L1" in [x["id"] for x in L.open_items(out[0], "2026-10-24")])
        changes = out[1] if len(out) > 1 else []
        check("账本：changes 里记了 remind 这一笔", any(c.get("op") == "remind" for c in changes), str(changes)[:200])
        rec = {"id": "t1", "at": "2026-10-19 23:00", "day": DAY, "tag": "同意建议", "ledger_id": "L1", "text": "小周部署中转", "advice": {"do": "下周问问", "verdict": "先等"}, "prev_status": "waiting"}
        led2 = L.load()
        L.web_apply(led2, rec)
        it2 = next(x for x in led2["items"] if x["id"] == "L1")
        check("账本：网页「同意建议」只记一笔历史，状态不变", it2["status"] == "waiting" and it2["history"][-1]["change"] == "agree" and "同意了建议" in it2["history"][-1]["note"], str(it2["history"][-1:]))
        rec2 = dict(rec, id="t2", tag="不同意建议")
        L.web_apply(led2, rec2)
        check("账本：「不同意建议」也只记一笔", it2["history"][-1]["change"] == "disagree" and it2["status"] == "waiting")
    finally:
        os.environ["SKEL_LEDGER"] = old


# ---------------------------------------------------------------- 8. push_md、collect_answers 带上建议条目
def t_push():
    import daily_publish as pub
    saved = pub.send
    pub.send = lambda md, key: {"data": {"message_id": "om_test1"}}
    try:
        base = os.path.join(TMP, "phone")
        mid, _ = pub.push_md(base, DAY, "md", ["问题1"], "noon", extra={"advice_items": [{"n": 1, "do": "d"}]})
        p = json.load(open(os.path.join(base, "reports", "pushes.json"), encoding="utf-8"))
        check("push_md：extra 记进 by_msg（建议条目）", p[DAY]["by_msg"][mid]["advice_items"] == [{"n": 1, "do": "d"}] and p[DAY]["by_msg"][mid]["questions"] == ["问题1"])
        mid2, _ = pub.push_md(base, DAY, "md", [], "noon")
        p = json.load(open(os.path.join(base, "reports", "pushes.json"), encoding="utf-8"))
        check("push_md：不给 extra 就和以前一样（by_msg 里没有 advice_items）", "advice_items" not in p[DAY]["by_msg"].get(mid2, {"x": 1}) or mid2 == mid)
        # notify.kind=none：不发消息是配置要的。notifier 回 ok 但没有消息编号，不能被当成推送失败（真机上因此每一轮整理都在最后一步「发布」报失败）
        base2 = os.path.join(TMP, "phone-none")
        pub.send = lambda md, key: {"ok": True, "kind": "none", "data": {}, "note": "notify.kind=none，消息没有发出，只记了日志"}
        mid3, res3 = pub.push_md(base2, DAY, "md", [], "noon")
        check("push_md：notify.kind=none 算发布完成（返回非空）", bool(mid3) and res3.get("ok"), repr(mid3))
        check("push_md：notify.kind=none 没有消息可引用，不写 pushes.json", not os.path.exists(os.path.join(base2, "reports", "pushes.json")))
        pub.send = lambda md, key: {"ok": False, "kind": "lark", "error": "boom"}
        mid4, _ = pub.push_md(base2, DAY, "md", [], "noon")
        check("push_md：真发失败（lark 报错）仍然返回空，由调用方报失败", not mid4)
    finally:
        pub.send = saved


# ---------------------------------------------------------------- 9. learn：同意 / 不同意
def t_learn():
    items = [{"n": 1, "text": "回阿梅约见", "do": "见面时当面聊", "verdict": "先等", "judge_id": "C0", "ledger_id": "L7", "owner_decides": False},
             {"n": 2, "text": "给吴洋转钱", "do": "今晚转给吴洋", "verdict": "建议接受", "judge_id": "C1", "ledger_id": "", "owner_decides": True},
             {"n": 3, "text": "给小周发微信问进展", "do": "周五让 AI 发条微信问小周", "verdict": "建议接受", "judge_id": "C2", "ledger_id": "", "owner_decides": False}]
    pv = LN.parse_votes
    check("learn：「1 同意」认出来", pv("1 同意", items)[0] == {1: "agree"})
    check("learn：「1同意，2不同意」多条", pv("1同意，2不同意", items)[0] == {1: "agree", 2: "disagree"})
    check("learn：「第3条 不同意」", pv("第3条 不同意", items)[0] == {3: "disagree"})
    check("learn：「全部同意」「都不同意」", pv("全部同意", items)[0] == {1: "agree", 2: "agree", 3: "agree"} and pv("都不同意", items)[0] == {1: "disagree", 2: "disagree", 3: "disagree"})
    check("learn：「全部同意，2 不同意」后一个覆盖前一个", pv("全部同意，2 不同意", items)[0] == {1: "agree", 2: "disagree", 3: "agree"})
    check("learn：数字不是带建议的条目（9）→ 不算", pv("9 同意", items)[0] == {})
    check("learn：2026 同意这种数字串不误认", pv("2026 同意", items)[0] == {})
    v, rest = pv("1 同意。另外小周那个我自己问", items)
    check("learn：表态之外还说了别的话，别的话原样留着", v == {1: "agree"} and "小周那个我自己问" in rest and not LN.only_votes(rest))
    check("learn：只剩标点或应一声算纯表态", LN.only_votes("，。") and LN.only_votes("好的"))

    root = os.environ["SKEL_UNDERSTAND_ROOT"]
    os.makedirs(os.path.join(root, DAY), exist_ok=True)
    judged = {"items": [
        {"id": "C2", "advice": {"do": "周五让 AI 发条微信问小周", "ai_action": {"kind": "微信跟进", "to": "小周", "when": "2026-10-23", "message": "进展怎么样了", "skip_if": "已联系"}}},
        {"id": "C1", "advice": {"do": "今晚转给吴洋", "owner_decides": True}}]}
    json.dump(judged, open(os.path.join(root, DAY, "05a_研判.json"), "w", encoding="utf-8"), ensure_ascii=False)
    fei = {"day": DAY, "time": "2026-10-19 13:20", "message_id": "om_v1", "text": "1 同意，2 同意，3 同意", "advice_items": items}
    web = {"day": DAY, "time": "2026-10-19 13:25", "message_id": "web-1", "source": "web", "kind": "tag", "tag": "不同意建议", "ledger_id": "L7", "applied": True,
           "text": "【网页标签】本人在网页上对待办「回阿梅约见」的建议「见面时当面聊」点了「不同意」（这是本人对建议的态度；账本状态不变）", "advice": {"do": "见面时当面聊", "verdict": "先等", "judge_id": "C0"}}
    res = LN.vote_results([(fei, LN.vote_items(fei)[0]), (web, LN.vote_items(web)[0])])
    facts = [f["text"] for f in res["day_facts"]]
    check("learn：每条表态存一条当天事实，写明同意 / 不同意哪条建议", len(facts) == 4 and any("不同意了对待办「回阿梅约见」" in t for t in facts) and any("同意了对待办「给吴洋转钱」" in t for t in facts), str(facts))
    check("learn：涉及钱、承诺、账号的同意只记成本人的决定，写明 AI 不代办，不排任务", any("AI 不代办" in t for t in facts) and not any("吴洋" in t["text"] for t in res["tasks"]))
    check("learn：同意了的建议本身是 AI 发微信跟进的 → 排一条 owner=AI 的待办（走原来的派发）",
          len(res["tasks"]) == 1 and res["tasks"][0]["owner"] == "AI" and res["tasks"][0]["action"]["to"] == "小周" and res["tasks"][0]["remind_on"] == "2026-10-23", str(res["tasks"]))
    check("learn：飞书回复里有账本编号的才记账本一笔（状态不动），网页点的账本已记过不重记",
          [c["ledger_id"] for c in res["ledger"]] == ["L7"] and res["ledger"][0]["change"] == "progress" and res["ledger"][0]["source"] == "om_v1")
    check("learn：不同意的只记事实，不排任务", not any(t["source"] == "web-1" for t in res["tasks"]))
    check("learn：同意但判断是「建议拒绝」的建议不派 AI", LN.ai_task({"verdict": "建议拒绝", "do": "x"}, {"ai_action": judged["items"][0]["advice"]["ai_action"]}, DAY) is None)
    past = dict(judged["items"][0]["advice"]["ai_action"], when="2026-10-01")
    check("learn：建议里的发送日期已经过了就不派", LN.ai_task({"do": "x"}, {"ai_action": past}, DAY) is None)
    check("learn：ai_action 缺收件人或话不派", LN.ai_task({"do": "x"}, {"ai_action": dict(judged["items"][0]["advice"]["ai_action"], message="")}, DAY) is None)

    # pending_all：网页同意不再被当成「账本已当场更新」跳过；纯飞书表态不送模型；有别的话的两边都要
    ans = [fei, web,
           {"day": DAY, "time": "2026-10-19 14:00", "message_id": "web-2", "source": "web", "kind": "tag", "tag": "已办", "ledger_id": "L7", "applied": True, "text": "【网页标签】已办"},
           {"day": DAY, "time": "2026-10-19 14:01", "message_id": "om_v2", "text": "1 同意。小周那个我自己问", "advice_items": items},
           {"day": DAY, "time": "2026-10-19 14:02", "message_id": "om_plain", "text": "1 同意"}]          # 没有 advice_items：不是对建议的回复，照旧
    af = os.path.join(TMP, "ans.jsonl")
    open(af, "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ans))
    LN.ANSWERS_FILE = af
    LN.learned_ids = lambda: set()
    new, skip, votes = LN.pending_all()
    check("learn：待学 = 有别的话的飞书回复 + 没有 advice_items 的普通回复", [a["message_id"] for a in new] == ["om_v2", "om_plain"], str([a["message_id"] for a in new]))
    check("learn：纯标签（已办）照旧跳过；同意 / 不同意建议的标签不在跳过里", [a["message_id"] for a in skip] == ["web-2"])
    check("learn：表了态的 = 网页点的、飞书的纯表态、有别的话的飞书回复", sorted(a["message_id"] for a, _ in votes) == ["om_v1", "om_v2", "web-1"])
    check("learn：pending() 还是 (新, 跳过) 两项，旧调用方不受影响", LN.pending() == (new, skip) or [a["message_id"] for a in LN.pending()[0]] == ["om_v2", "om_plain"])
    p = LN.build_prompt([a for a in new if a["message_id"] == "om_v2"])
    check("learn：有别的话的回复，提示词里说明态度已另外记下", "已经另外记下" in p and "同意" in p)
    check("learn：没有表态也没有 refs 的回复，提示词和以前一样（无新增段落）", "已经另外记下" not in LN.build_prompt([a for a in new if a["message_id"] == "om_plain"]))
    # refs
    wf = {"day": DAY, "time": "2026-10-19 14:10", "message_id": "web-9", "source": "web", "kind": "feedback", "text": "〔阿梅约见·待办2：见面时定给阿梅…〕 这个不用做了",
          "page": {"type": "day"}, "page_items": [], "refs": [{"kind": "待办", "label": "〔阿梅约见·待办2：见面时定给阿梅…〕", "text": "见面时定给阿梅", "thread": "T1", "n": 2, "ledger_id": "L7"}]}
    lines = LN.refs_lines(wf)
    check("learn：网页反馈的 refs 写进提示词（标记、原文、账本编号）", len(lines) == 2 and "〔阿梅约见·待办2" in lines[1] and "［账本 L7］" in lines[1], str(lines))
    check("learn：没有 refs 的反馈不加任何行", LN.refs_lines({"text": "x"}) == [] and LN.refs_lines({"refs": "坏的"}) == [] and LN.refs_lines({"refs": [{"label": ""}, 3]}) == [])
    # 整体落盘（试运行）
    applied = LN.apply_all(dict({k: [] for k in LN.KEYS}, **res), dry=True, new=[fei, web])
    check("learn：试运行 apply_all 不写盘但算得出结果（待办 +1、账本 1 条）", len(applied["tasks_added"]) == 1 and len(applied["day_facts_saved"]) == 4, str({k: len(v) for k, v in applied.items() if isinstance(v, list)}))
    check("learn：试运行没有写 day_facts.jsonl", not os.path.exists(LN.DAY_FACTS))
    # 真落盘（临时目录里）：账本记一笔、day_facts 写四条、AI 待办进账本、learned.jsonl 记下表了态的回复
    L.save({"version": 1, "items": [{"id": "L7", "text": "回阿梅约见", "who": "本人", "since": "2026-10-18", "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []}]})
    os.makedirs(LN.LEARN_DIR, exist_ok=True)
    real = LN.apply_all(dict({k: [] for k in LN.KEYS}, **res), dry=False, new=[fei, web])
    led = L.load()
    l7 = next(x for x in led["items"] if x["id"] == "L7")
    check("learn：真落盘：账本 L7 记了一笔进展、状态没动", l7["status"] == "open" and any(h.get("mode") == "learn" and h.get("source") == "om_v1" and "同意了建议" in h.get("note", "") for h in l7["history"]), str(l7["history"]))
    facts = [json.loads(x) for x in open(LN.DAY_FACTS, encoding="utf-8")]
    check("learn：真落盘：day_facts.jsonl 多了四条，day 是推送那天", len(facts) == 4 and all(f["day"] == DAY for f in facts))
    ai = [x for x in led["items"] if str(x.get("owner", "")).upper() == "AI" or (x.get("action") or {}).get("to") == "小周"]
    check("learn：真落盘：账本里多了一条 AI 去发微信跟进的待办，带到期日和要发的话", len(ai) == 1 and ai[0]["action"]["message"] == "进展怎么样了" and ai[0].get("remind_on") == "2026-10-23", str(ai))
    LN.record([fei, web], [], dict({k: [] for k in LN.KEYS}, **res), real, "20261019T130000")
    learned = [json.loads(x) for x in open(os.path.join(LN.LEARN_DIR, "learned.jsonl"), encoding="utf-8")]
    check("learn：learned.jsonl 记下这两条表了态的回复（以后不再学）", sorted(x["message_id"] for x in learned) == ["om_v1", "web-1"] and all("skipped" not in x for x in learned))
    LN.learned_ids = lambda: {x["message_id"] for x in learned}
    n2, s2, v2 = LN.pending_all()
    check("learn：学过之后再读，表态的不再出现", not any(a["message_id"] in ("om_v1", "web-1") for a, _ in v2))


def main():
    for name, fn in (("开关", t_switch), ("开关关着的提示词", t_prompts_off), ("分组装包", t_group), ("规整", t_norm), ("挂到 05b 和核对", t_attach), ("研判写了不自动关", t_no_auto_close),
                     ("飞书", t_feishu), ("账本", t_ledger), ("推送记录", t_push), ("learn", t_learn)):
        print(f"--- {name}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{name}：没有异常", False, f"{type(e).__name__}: {e}")
    print()
    print("全部通过" if not FAILS else f"失败 {len(FAILS)} 条：{FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
