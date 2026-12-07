"""test_reconcile：发布前对账（skel/reconcile.py、prompts/reconcile.md、publish.py 里的 maybe_reconcile 和飞书 / 日页的「已对上账」、features.json 的 reconcile；2026-10-20 加）。
不调模型（llm.run 换成假的）、不读外接盘、不碰正式账本和答案、不读真实会话记录（全在临时目录和假的数据源），不发飞书。
最重要的几组：
  - 「开关关着」：features.json 里 reconcile 是 false（缺省）时，publish 不导入对账模块、edit 一个字不动；要和 edit 一起开才算开；
  - 「对上账」：本人已办（done）、已回答（answered，带答案）、还要本人（open）、核不到原话（降成 open）；
  - 「钱、承诺、账号」：账本状态永远不自动改；有本人亲口的话页面上收起来，只有 AI 的话就只加提示不收起来；
  - 「出错降级」：读证据出错、调模型出错、输出不是 JSON、整个对账抛异常，都原样发布，edit 不变，写 05c_对账.fail.json。
  cd scripts && python3 -m skel.test_reconcile
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import contextlib
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="reconcile-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_DISPATCH_QUEUE"] = os.path.join(TMP, "queue.jsonl")
os.environ["SKEL_AGENT_DIR"] = os.path.join(TMP, "agent")
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_LLM_BACKEND", None)
os.environ.pop("SKEL_FEATURES", None)
os.environ.pop("RECONCILE_ASOF", None)
os.environ.pop("RECONCILE_ANSWERS", None)
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)
os.makedirs(os.environ["SKEL_TL_ROOT"], exist_ok=True)

from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import llm  # noqa: E402
from skel import publish as P  # noqa: E402
from skel import reconcile as RC  # noqa: E402
from tl import core  # noqa: E402

FAILS = []
DAY = "2026-10-20"
ASOF = "2026-10-20 18:00"
URL = "http://x/1"
LR = os.path.join(TMP, "个人记录")          # 假的外接盘上的个人记录目录
RC.line_root = lambda: LR


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


@contextlib.contextmanager
def flags(**kw):
    """临时换一份 features.json（edit 开，learn、judge 关），并清掉 SKEL_FEATURES；出来时还原。"""
    old_path, old_env = features.PATH, os.environ.pop(features.ENV, None)
    fp = os.path.join(TMP, f"f{time.time_ns()}.json")
    json.dump({"edit": True, "learn": False, "judge": False, **kw}, open(fp, "w"))
    features.PATH = fp
    try:
        yield
    finally:
        features.PATH = old_path
        if old_env is not None:
            os.environ[features.ENV] = old_env


def ts(hm, day=DAY):
    return RC.parse_ts(f"{day} {hm}")


def quiet(_m):
    pass


# ---------------------------------------------------------------- 夹具
def todo(text, **kw):
    return dict({"text": text, "thread": "T1", "who": "本人", "when": "", "kind": "待办", "src": "电脑线 08:47", "quote": "", "ids": ["a1"], "show": True, "fold_reason": "", "ledger_id": ""}, **kw)


def lentry(lid, text, stage="还剩", **kw):
    e = {"ledger_id": lid, "text": text, "who": "本人", "status": "open", "change": "unchanged", "note": "", "show": True,
         "judge": {"id": f"J-{lid}", "stage": stage, "owner": "本人", "conclusion": "", "remaining": "等你", "verdict": "建议接受", "confidence": "高", "advice": {"do": "照办", "why": "x"}}}
    e.update(kw)
    return e


def ed_fixture():
    """T0 换数据库密码（敏感，有账本）、T1 AI 博主（还在做）、T2 给装修队转账（敏感，只有 AI 的话）、T3 回小甲收到（有账本）、T4 排期表发给小乙（模型会瞎引原话）、T5 折叠的（不对账）；
    Q0 二开指的是什么、Q1 拍摄日（没证据）；挂着的事 G：游客下载三选一（事件单有答案）、对外报价（敏感，只有 AI 的话）。"""
    base = {"headline": "h", "threads": [{"id": "T1", "title": "数据库与博主", "time": "09:00", "place": "", "who": "", "summary": "s", "result": "r", "anchor": "09:00", "steps": [], "level": "main", "ids": ["a1"]}],
            "decisions": [],
            "todos": [todo("决定要不要换数据库密码：08:47 AI 说密码被打印进了会话输出", kind="等本人", ledger_id="L-P"),
                      todo("把看过的 AI 博主记进多维表格"),
                      todo("给装修队转账 3000 元尾款", kind="承诺"),
                      todo("给小甲回一句收到", ledger_id="L-D"),
                      todo("排期表发给小乙"),
                      todo("折叠的小事不用对账", show=False)],
            "questions": [{"q": "11:58 说「要完全能二开这个项目」，指的是小甲给卡密的某游戏脚本吗？", "thread": "T1", "about": "", "why": "答案决定做不做", "guess": ""},
                          {"q": "10-22 拍摄定在周四吗？", "thread": "T1", "about": "", "why": "", "guess": "周四"}],
            "ledger": [lentry("L-P", "决定要不要换数据库密码：08:47 AI 说密码被打印进了会话输出", stage="已跟进"),
                       lentry("L-D", "给小甲回一句收到", stage="已跟进"),
                       lentry("L-A", "游客下载不了 AI 生成的文件，在 A、B、C 三个方案里选一个"),
                       lentry("L-Q", "向钱阿姨报价的方案和价格")],
            "people": [], "misc": []}
    return E.norm_edit(base)


def led_item(iid, text, **kw):
    x = {"id": iid, "text": text, "who": "本人", "since": "2026-10-15", "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []}
    x.update(kw)
    return x


def ledger_fixture():
    return {"version": 1, "items": [led_item("L-P", "决定要不要换数据库密码：08:47 AI 说密码被打印进了会话输出"), led_item("L-D", "给小甲回一句收到"),
                                    led_item("L-A", "游客下载不了 AI 生成的文件，在 A、B、C 三个方案里选一个"), led_item("L-Q", "向钱阿姨报价的方案和价格")]}


def pool_fixture():
    D = RC.mk_doc
    return [
        D("answer", ts("14:31"), "本人", "网页反馈", "数据库的密码就不换了，你把它之前的全部清掉就行了，另外这个卡密和二开说的就是某游戏的脚本，其他的我自己看", mid="web-1"),
        D("pc_human", ts("13:20"), "本人", "会话「甲」", "博主这个我自己去看，现在正在看，看完再把博主记到多维表格里面", sid="s1", tool="claude"),
        D("pc_reply", ts("15:10"), "AI", "会话「乙」", "已向装修队转账 3000 元尾款，转账完成，已提交到账凭证", sid="s2", tool="claude"),
        D("pc_human", ts("14:00"), "本人", "会话「丙」", "给小甲回一句收到这个已经回过了，做完了", sid="s3", tool="claude"),
        D("pc_human", ts("14:05"), "本人", "会话「丙」", "排期表发给小乙的事先放着", sid="s3", tool="claude"),
    ]


class FakeLLM:
    """假的 llm.run：按 script 回答——script[id] = (verdict, answer, confidence, quote)；没写的条目回 open。quote 会在这条的证据里找出是哪个 E（找不到就写 E1，模拟瞎引）。"""

    def __init__(self):
        self.calls, self.script, self.mode = [], {}, "ok"

    def __call__(self, step, prompt, **kw):
        self.calls.append((step, prompt))
        if self.mode == "raise":
            raise RuntimeError("model down")
        if self.mode == "error":
            return {"ok": False, "error": "boom", "result": "", "cost": 0.001, "seconds": 1.0}
        if self.mode == "garbage":
            return {"ok": True, "result": "这不是 JSON", "cost": 0.001, "seconds": 1.0}
        rows = []
        for blk in prompt.split("===== 材料 =====")[-1].split("#### ")[1:]:
            m = re.match(r"\[(\w+)\]", blk)
            if not m:
                continue
            iid = m.group(1)
            spec = self.script.get(iid)
            if not spec:
                rows.append({"id": iid, "verdict": "open", "answer": "", "confidence": "低", "evidence": [], "why": "没证据"})
                continue
            verdict, answer, conf, quote = spec
            en = "E1"
            for ln in blk.splitlines():
                x = re.match(r"\[E(\d+)\] ", ln)
                if x and quote and quote in ln:
                    en = f"E{x.group(1)}"
                    break
            rows.append({"id": iid, "verdict": verdict, "answer": answer, "confidence": conf, "evidence": [{"e": en, "quote": quote}], "why": "测试"})
        return {"ok": True, "result": json.dumps({"items": rows}, ensure_ascii=False), "cost": 0.002, "seconds": 2.0, "input_tokens": 10, "output_tokens": 10}


FAKE = FakeLLM()
llm.run = FAKE


class FakeProber:
    """替 judge_probe.Prober：事件单 / 本机配置的现成状态（按条目文字里的关键词给）。"""

    def __init__(self, table):
        self.table = table

    def evidence_for(self, parts):
        txt = " ".join(t for _, t in parts)
        return [dict(ok=True, kind=k, label=lab, text=body) for key, (k, lab, body) in self.table.items() if key in txt]


TICKET = FakeProber({"游客下载": ("ticket", "事件单 20261018-002", "状态 resolved（已关单）。游客点下载链接先弹说明框、主按钮去注册。已决定：10-19 08:07 本人点 B，已执行并已关单")})


def win_fixture():
    return RC.windows(DAY, "noon", "13:00", ASOF, pc_cut="12:28", wx_cut="12:30")


def run_rc(edit=None, ledger=None, pool=None, script=None, prober=None, **kw):
    """跑一次对账（假数据源 + 假模型），返回 (edit 副本, doc)。"""
    edit = copy.deepcopy(edit if edit is not None else ed_fixture())
    FAKE.calls.clear()
    FAKE.mode, FAKE.script = "ok", script or {}
    doc = RC.reconcile(DAY, "noon", edit, "13:00", ledger=ledger if ledger is not None else ledger_fixture(), win=win_fixture(), pool=pool if pool is not None else pool_fixture(),
                       prober=prober, say=quiet, **kw)
    return edit, doc


def by_id(doc):
    return {r["id"]: r for r in doc["items"]}


# ---------------------------------------------------------------- 一、开关、配置
def t_switch():
    with flags(reconcile=True):
        check("开关：edit 开、reconcile 开才算开", features.reconcile_on())
    with flags():
        check("开关：文件里没有 reconcile 键 = 关", not features.reconcile_on())
    with flags(reconcile=True, edit=False):
        check("开关：reconcile 开着但 edit 关着，不算开（对账改的是 edit）", not features.reconcile_on())
    with flags(reconcile=False):
        check("开关：reconcile=false 就是关", not features.reconcile_on())
        os.environ[features.ENV] = ""
        features.set_cli("edit,reconcile")
        check("开关：--features reconcile 临时打开", features.reconcile_on())
        try:
            features.set_cli("reconcil")
            bad = False
        except SystemExit:
            bad = True
        check("开关：--features 拼错了报错，不悄悄忽略", bad)
        os.environ.pop(features.ENV, None)
    real = json.load(open(os.path.join(SCRIPTS, "skel", "features.json"), encoding="utf-8"))
    check("正式 skel/features.json 里 reconcile 是布尔值或缺省（10-20 验过后打开）", isinstance(real.get("reconcile", False), bool), str(real))
    cfg = json.load(open(os.path.join(SCRIPTS, "skel", "llm_config.json"), encoding="utf-8"))
    sc = (cfg.get("steps") or {}).get("reconcile") or {}
    check("llm_config.json：reconcile 这一步用 haiku、不给工具、有预算和超时", sc.get("model") == "haiku" and sc.get("tools") == [] and sc.get("budget_usd") and sc.get("timeout"), str(sc))
    check("提示词文件在、占位符都有", os.path.isfile(RC.PROMPT) and all(x in open(RC.PROMPT, encoding="utf-8").read() for x in ("{day}", "{mode}", "{cut}", "{asof}")))


def t_switch_off_isolated():
    """开关关着：publish 里的 maybe_reconcile 不导入对账模块、edit 一个字不动（另起进程，当前进程里已经导入过了）。"""
    off = os.path.join(TMP, "off.json")
    json.dump({"edit": True, "learn": False, "judge": False, "reconcile": False}, open(off, "w"))
    code = f"""
import os, sys, json, copy
sys.path.insert(0, {SCRIPTS!r})
for k in ("SKEL_UNDERSTAND_ROOT", "SKEL_TL_ROOT", "SKEL_LEDGER", "SKEL_DISPATCH_QUEUE", "SKEL_AGENT_DIR"):
    os.environ[k] = {TMP!r} + "/" + k
os.environ.pop("SKEL_FEATURES", None)
from skel import features
features.PATH = {off!r}
from skel import publish as P
edit = {{"todos": [{{"text": "a", "show": True}}], "questions": [{{"q": "b"}}], "ledger": []}}
before = copy.deepcopy(edit)
r = P.maybe_reconcile("2026-10-20", "noon", "13:00", edit, {TMP!r})
md_names = [n for n in os.listdir({TMP!r}) if n.startswith("05c")]
print("RESULT", r is None, "skel.reconcile" in sys.modules, edit == before, md_names)
"""
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=SCRIPTS, timeout=120)
    line = [x for x in r.stdout.splitlines() if x.startswith("RESULT")]
    check("开关关着：maybe_reconcile 返回 None、对账模块没被导入、edit 不变、不写任何 05c 文件", bool(line) and line[0] == "RESULT True False True []", r.stdout + r.stderr[-400:])
    # edit 为 None（旧格式）也不对账
    with flags(reconcile=True):
        check("开着但没有 edit（旧格式）：不对账", P.maybe_reconcile(DAY, "noon", "13:00", None, TMP) is None)


# ---------------------------------------------------------------- 二、时间窗
def t_windows():
    for line, body in (("电脑", {"window": {"from": "2026-10-20T00:00:00+08:00", "to": "2026-10-20T12:28:00+08:00", "covered_to": "12:28"}}),
                       ("微信", {"window": {"start": "2026-10-20T00:00:00+08:00", "end": "2026-10-20T12:30:00+08:00"}})):
        os.makedirs(os.path.join(LR, line, "覆盖"), exist_ok=True)
        json.dump(body, open(os.path.join(LR, line, "覆盖", f"{DAY}.json"), "w"))
    w = RC.windows(DAY, "noon", "13:00", ASOF)
    check("时间窗：中午那轮电脑线从覆盖说明的 12:28 算（不是 13:00），微信线 12:30，回复和账本从材料截止 13:00，读到现在", RC.hm(w["pc"]) == "12:28" and RC.hm(w["wx"]) == "12:30" and RC.hm(w["answers"]) == "13:00" and RC.hm(w["asof"]) == "18:00", str(w))
    json.dump({"window": {"to": "2026-10-20T13:40:00+08:00"}}, open(os.path.join(LR, "电脑", "覆盖", f"{DAY}.json"), "w"))
    check("时间窗：覆盖说明比这一轮截止还晚，取早的（13:00）", RC.hm(RC.windows(DAY, "noon", "13:00", ASOF)["pc"]) == "13:00")
    os.remove(os.path.join(LR, "电脑", "覆盖", f"{DAY}.json"))
    w = RC.windows(DAY, "noon", "13:00", ASOF)
    check("时间窗：没有覆盖说明，当作整天都没交付（从当天 0 点起读），并写明", RC.hm(w["pc"]) == "00:00" and any("没有覆盖说明" in n for n in w["notes"]), str(w["notes"]))
    wn = RC.windows(DAY, "night", None, "2026-10-21 09:58")
    check("时间窗：夜里那轮材料截止是次日 0 点，读到发布这一刻", RC.mdhm(wn["mode_cut"]) == "10-21 00:00" and RC.mdhm(wn["asof"]) == "10-21 09:58" and RC.mdhm(wn["answers"]) == "10-21 00:00", str(wn))
    w = RC.windows(DAY, "noon", "13:00", ASOF, pc_cut="12:28", wx_cut="2026-10-20 12:30")
    check("时间窗：手动指定电脑线、微信线截止（重放用）", RC.hm(w["pc"]) == "12:28" and RC.hm(w["wx"]) == "12:30" and any("手动指定" in n for n in w["notes"]))
    os.environ["RECONCILE_ASOF"] = "2026-10-20 17:00"
    check("时间窗：环境变量 RECONCILE_ASOF 把「现在」设成过去某一刻", RC.hm(RC.windows(DAY, "noon", "13:00")["asof"]) == "17:00")
    os.environ.pop("RECONCILE_ASOF")


# ---------------------------------------------------------------- 三、证据来源
def t_answers():
    web = lambda hm: f"web-{int(ts(hm) * 1000)}"
    rows = [
        {"message_id": web("12:50"), "source": "web", "text": "截止之前的话不该读到"},
        {"message_id": web("14:31"), "source": "web", "text": "密码不换了"},
        {"message_id": "om_x1", "time": "2026-10-20 15:20", "text": "飞书里回的：选 B"},
        {"message_id": "manual-20261020-1", "time": "15:05", "text": "电费不归我缴"},
        {"message_id": web("14:32"), "kind": "tag", "tag": "已办", "ledger_id": "L-D", "text": "【网页标签】已办"},
        {"message_id": web("14:36"), "kind": "tag", "tag": "写一句", "ledger_id": "L-X", "note": "这个先等一等", "text": "x"},
        {"message_id": web("14:40"), "kind": "tag", "tag": "同意建议", "ledger_id": "L-Y", "text": "同意建议"},
        {"message_id": web("19:00"), "source": "web", "text": "现在之后的话不该读到"},
        {"message_id": "om_bad", "time": "不是时间", "text": "读不出时间的跳过"},
    ]
    p = os.path.join(TMP, "answers.jsonl")
    open(p, "w", encoding="utf-8").write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\nnot json\n")
    docs = RC.read_answers(ts("13:00"), ts("18:00"), p)
    texts = [d["text"] for d in docs]
    check("answers.jsonl：只读截止之后、现在之前的（网页毫秒、飞书 time、manual 只有 HH:MM 三种时刻都认）", "密码不换了" in texts and "飞书里回的：选 B" in texts and "电费不归我缴" in texts
          and not any("截止之前" in t or "现在之后" in t or "读不出时间" in t for t in texts), str(texts))
    check("answers.jsonl：manual 的 HH:MM 日期从编号里取（15:05）", any(d["text"] == "电费不归我缴" and RC.hm(d["ts"]) == "15:05" for d in docs))
    check("answers.jsonl：对研判点「同意 / 不同意建议」只是表态，不算证据", not any("同意建议" in d["text"] and "L-Y" in json.dumps(d, ensure_ascii=False) for d in docs) and not any(d.get("ledger_id") == "L-Y" for d in docs))
    check("answers.jsonl：网页标签的「写一句」备注是本人的话，读进来", any("这个先等一等" in d["text"] and d["where"] == "网页标签" for d in docs), str(texts))
    check("answers.jsonl：来源标注（网页反馈 / 飞书回复 / 会话里说的 / 网页标签）", {d["where"] for d in docs} >= {"网页反馈", "飞书回复", "会话里说的", "网页标签"}, str({d["where"] for d in docs}))
    check("answers.jsonl：文件不存在返回空，不报错", RC.read_answers(0, 9e12, os.path.join(TMP, "没有.jsonl")) == [])


def t_wechat():
    d = os.path.join(LR, "微信", "原料", DAY, "chats")
    os.makedirs(d, exist_ok=True)
    msgs = [{"from": "me", "kind": "text", "ts": ts("12:00"), "text": "截止之前的"}, {"from": "me", "kind": "text", "ts": ts("13:30"), "text": "好的，明天给你"},
            {"from": "them", "kind": "text", "ts": ts("13:31"), "text": "对方说的"}, {"from": "me", "kind": "image", "ts": ts("13:32"), "text": "[图片]"},
            {"from": "me", "kind": "text", "ts": ts("19:00"), "text": "现在之后的"}]
    json.dump({"name": "张三", "messages": msgs}, open(os.path.join(d, "张三__ab12.json"), "w", encoding="utf-8"), ensure_ascii=False)
    open(os.path.join(d, "坏的__cd.json"), "w").write("{不是json")
    docs = RC.read_wechat(DAY, ts("12:30"), ts("18:00"))
    check("微信原料：只读本人自己发的文字、窗口之内；坏文件跳过；对方的话、图片、窗口之外的不读", [x["text"] for x in docs] == ["好的，明天给你"] and docs[0]["who"] == "本人" and "张三" in docs[0]["where"], str(docs))
    msgs2 = [{"from": "me", "kind": "text", "ts": ts("14:00"), "text": "可以，你下午来嘛"}, {"from": "me", "kind": "text", "ts": ts("14:02"), "text": "钱的话不借"}, {"from": "me", "kind": "text", "ts": ts("16:00"), "text": "晚上再说"}]
    json.dump({"remark": "刘师傅", "messages": msgs2}, open(os.path.join(d, "刘师傅__ef.json"), "w", encoding="utf-8"), ensure_ascii=False)
    g = [x for x in RC.read_wechat(DAY, ts("12:30"), ts("18:00")) if x["title"] == "刘师傅"]
    check("微信原料：同一个人连着发的话（间隔不到 20 分钟）并成一段，每句前带时刻；隔得远的另起一段；证据带联系人名（title）", [x["text"] for x in g] == ["14:00 可以，你下午来嘛 14:02 钱的话不借", "晚上再说"] and g[0]["ts"] == ts("14:00"), str([x["text"] for x in g]))
    check("微信原料：没有这天的原料返回空（夜里 02:07 那轮读不到次日早上的微信，不报错）", RC.read_wechat("2026-10-25", ts("12:30", "2026-10-25"), ts("18:00", "2026-10-25")) == [])


class FakeChat:
    def __init__(self, bad_codex=False):
        self.bad_codex = bad_codex

    def collect_claude(self, since, until):
        return {"human": [{"kind": "prompt", "text": "博主我自己去看", "ts": ts("13:20"), "session_id": "s1", "session_title": "会话甲"},
                          {"kind": "tool_noise", "text": "不算本人的话", "ts": ts("13:21"), "session_id": "s1"},
                          {"kind": "prompt", "text": "窗口之外", "ts": ts("11:00"), "session_id": "s1"}],
                "replies": [{"text": "已完成：脚本已提交", "ts": ts("15:00"), "session_id": "s1"}], "bg_replies": [{"text": "后台任务已完成", "ts": ts("15:30"), "session_id": "s9"}],
                "sessions": {"s1": {"title": "会话甲"}, "s9": {"title": "后台乙"}}}

    def collect_codex(self, since, until):
        if self.bad_codex:
            raise RuntimeError("codex 库打不开")
        return {"human": [{"kind": "answer", "text": "选 B", "ts": ts("14:00"), "session_id": "c1", "session_title": "Codex 会话"}], "replies": [], "bg_replies": []}


def t_pc():
    old = RC._CHAT
    try:
        RC._CHAT = FakeChat()
        docs = RC.read_pc(ts("12:28"), ts("18:00"), quiet)
        src = lambda s: sorted(d["text"] for d in docs if d["src"] == s)
        check("电脑线：本人的话（prompt / answer 等）和 AI 的回复（含后台回复）都读，窗口外和别的类型不读", src("pc_human") == sorted(["博主我自己去看", "选 B"]) and src("pc_reply") == sorted(["已完成：脚本已提交", "后台任务已完成"]), str(src("pc_human")) + str(src("pc_reply")))
        check("电脑线：会话标题带进来源（后台回复的标题从 sessions 里取）", any("会话甲" in d["where"] for d in docs) and any("后台乙" in d["where"] for d in docs))
        RC._CHAT = FakeChat(bad_codex=True)
        msgs = []
        docs2 = RC.read_pc(ts("12:28"), ts("18:00"), msgs.append)
        check("电脑线：一路出错（codex）只记日志，另一路照读", len(docs2) == 3 and any("codex" in m for m in msgs), str(msgs))
    finally:
        RC._CHAT = old


def t_gather():
    win = win_fixture()
    msgs = []
    D = RC.mk_doc
    pool, st = RC.gather(DAY, win, msgs.append,
                         pc_fn=lambda a, b: [D("pc_human", ts("14:00"), "本人", "会话", "同一句话"), D("pc_reply", ts("14:01"), "AI", "会话", "AI 回了一句")],
                         wx_fn=lambda a, b: (_ for _ in ()).throw(RuntimeError("微信原料读不了")),
                         ans_fn=lambda a, b: [D("answer", ts("14:00"), "本人", "飞书回复", "同一句话")])
    check("汇总：一路出错只记日志、这一路空着，别的路照常", st.get("wechat") == 0 and "wechat_error" in st and st["answer"] == 1 and st["pc"] == 2, str(st))
    check("汇总：同一句话（飞书转进电脑线的）只留一条，AI 的话不和本人的话互相挤掉", sum(1 for d in pool if d["text"] == "同一句话") == 1 and any(d["src"] == "pc_reply" for d in pool) and st["total"] == 2, str([d["text"] for d in pool]))


# ---------------------------------------------------------------- 四、条目、粗筛
def t_collect():
    ed = ed_fixture()
    items, over = RC.collect(ed, ledger_fixture(), DAY)
    ids = [i["id"] for i in items]
    check("条目：放出的本人待办 T、要确认的问题 Q、没配上待办的「还剩」挂着的事 G；折叠的待办不对账", ids == ["T0", "T1", "T2", "T3", "T4", "Q0", "Q1", "G2", "G3"] and not over, str(ids))
    it = {i["id"]: i for i in items}
    check("条目：涉及钱、承诺、账号、凭证的标敏感（密码、转账、报价），别的不标", it["T0"]["sensitive"] and it["T2"]["sensitive"] and it["G3"]["sensitive"] and not it["T1"]["sensitive"] and not it["T3"]["sensitive"] and not it["G2"]["sensitive"] and not it["Q0"]["sensitive"],
          str({k: v["sensitive"] for k, v in it.items()}))
    check("条目：配得上账本的带 led（按编号找），问题没有", it["T0"]["led"]["id"] == "L-P" and it["T3"]["led"]["id"] == "L-D" and it["Q0"]["led"] is None)
    ed2 = copy.deepcopy(ed)
    ed2["todos"][1]["status"] = "待确认"
    ed2["ledger"][2]["judge"]["stage"] = "等对方"
    ids2 = [i["id"] for i in RC.collect(ed2, ledger_fixture(), DAY)[0]]
    check("条目：待确认的待办（由问题带出）、研判不是「还剩」的挂着的事都不对账", "T1" not in ids2 and "G2" not in ids2, str(ids2))
    many = {"todos": [todo(f"事项{k}号单独的一件事") for k in range(RC.MAX_ITEMS + 3)], "questions": [], "ledger": [], "threads": []}
    its, over = RC.collect(many, {"items": []}, DAY)
    check("条目：一轮最多对账 MAX_ITEMS 条，多的记在 over", len(its) == RC.MAX_ITEMS and len(over) == 3)


def t_shortlist():
    D = RC.mk_doc
    item = {"id": "T1", "ctx": "把看过的 AI 博主记进多维表格", "kind_of": "todo"}
    ai = [D("pc_reply", ts(f"15:{k:02d}"), "AI", "会话", f"把看过的 AI 博主记进多维表格这件事，第 {k} 次说明：多维表格已建好，博主列表待补充") for k in range(8)]
    user = D("pc_human", ts("14:00"), "本人", "会话", "博主我自己看，看完记到多维表格")
    sl = RC.shortlist(item, ai + [user], set())
    check("粗筛：本人亲口说的有保留名额，不被一堆更长更相关的 AI 回复挤掉；总数不超过 TOPK", any(d["src"] == "pc_human" for _, d in sl) and len(sl) <= RC.TOPK and sum(1 for _, d in sl if d["src"] == "pc_reply") <= RC.OTHER_K, str([(r, d["src"]) for r, d in sl]))
    weak = D("pc_reply", ts("15:00"), "AI", "会话", "多维表格已经建好了")
    check("粗筛：AI 的回复要更相关才留（沾点边的不留）", RC.shortlist(item, [weak], set()) == [])
    done = D("pc_reply", ts("15:00"), "AI", "会话", "AI 博主记进多维表格已完成")
    check("粗筛：AI 的回复明说「已完成」且够相关的放宽留下", len(RC.shortlist(item, [done], set())) == 1)
    check("粗筛：毫不相干的证据不留", RC.shortlist(item, [D("pc_human", ts("14:00"), "本人", "会话", "今天晚饭吃面")], set()) == [])
    pool = [D("pc_human", ts("14:00"), "本人", "会话", f"好的呢这件事第{k}件办完了") for k in range(25)]
    reply = D("pc_human", ts("12:52"), "本人", "会话「3D FPS 游戏 AI 模型调研」", "自己做按照目的去做不要问我", title="3D FPS 游戏 AI 模型调研")
    it52 = {"id": "T0", "ctx": "定 3D FPS 调研是否继续录屏标注和视觉测试，有没有云 GPU 预算", "kind_of": "todo"}
    check("粗筛：本人在原会话里的答复字面上对不上条目，会话标题算进去（#52 的「自己做不要问我」）才进得了名单", len(RC.shortlist(it52, [reply], set())) == 1 and RC.shortlist(dict(it52, ctx="整理房间"), [reply], set()) == [])
    wx = D("wechat_me", ts("07:41"), "本人", "微信·赵师傅", "可以，你大概下午来嘛", title="赵师傅")
    it54 = {"id": "Q0", "ctx": "赵师傅想聊的那个项目是哪个？要不要见", "kind_of": "question"}
    check("粗筛：微信联系人名整个出现在条目文字里的加分，本人对他说的话进得了名单（#54）；别人的不加", len(RC.shortlist(it54, [wx], set())) == 1 and RC.shortlist(dict(it54, ctx="王五想聊的那个项目是哪个"), [wx], set()) == [])
    check("口头语：本人的话里 12% 以上都有的二字组算常用词，不拿来算相似度；样本不足 20 条不过滤", "好的" in RC.common_bigrams(pool) and RC.common_bigrams(pool[:10]) == set())
    long = "，".join(f"这是第{k}段无关的闲聊内容而已没有意义" for k in range(30)) + "，数据库密码不换了，其他的再说"
    ex = RC.excerpt(long, RC.tokens("决定要不要换数据库密码"))
    check("摘录：长证据（语音转写没有句号）只留和这条最相关的几小句，不超长，关键句在", "密码不换了" in ex and len(ex) < 700, f"{len(ex)} {ex[:80]}")
    check("摘录：不长的原样返回", RC.excerpt("一句话", RC.tokens("x")) == "一句话")


# ---------------------------------------------------------------- 五、核对、决定
def t_norm_decide():
    D = RC.mk_doc
    docs = [(5, D("answer", ts("14:31"), "本人", "网页反馈", "密码不换了，之前的都清掉"), "密码不换了，之前的都清掉"), (4, D("pc_reply", ts("15:00"), "AI", "会话", "脚本已提交上线"), "脚本已提交上线")]
    it = {"id": "T0"}
    r = RC.norm_row({"verdict": "dropped", "answer": "不换", "confidence": "高", "evidence": [{"e": "E1", "quote": "密码不换了"}], "why": "x"}, it, docs)
    check("核对：原话在证据原文里逐字找得到，才算数", r["verdict"] == "dropped" and len(r["evidence"]) == 1 and r["evidence"][0]["doc"]["src"] == "answer")
    r = RC.norm_row({"verdict": "done", "answer": "", "confidence": "高", "evidence": [{"e": "E1", "quote": "我已经把它办完了"}], "why": "x"}, it, docs)
    check("核对：引的原话在证据里找不到，当没判（降成 open，把握低，写明）", r["verdict"] == "open" and r["confidence"] == "低" and "引文核不到" in r["note"])
    r = RC.norm_row({"verdict": "done", "answer": "", "confidence": "高", "evidence": [{"e": "E9", "quote": "脚本已提交上线"}], "why": "x"}, it, docs)
    check("核对：引了不存在的证据编号，当没判", r["verdict"] == "open")
    r = RC.norm_row({"verdict": "answered", "answer": "", "confidence": "高", "evidence": [{"e": "E1", "quote": "密码不换了"}], "why": "x"}, it, docs)
    check("核对：判已回答却没写答案，按仍要本人", r["verdict"] == "open")
    r = RC.norm_row({"verdict": "不知道", "confidence": "很高"}, it, docs)
    check("核对：不认识的 verdict 按 open、把握不认识的写低", r["verdict"] == "open" and r["confidence"] == "低")
    r = RC.norm_row({"verdict": "已办", "confidence": "高", "evidence": [{"e": "E2", "quote": "脚本已提交上线"}]}, it, docs)
    check("核对：中文 verdict（已办）也认", r["verdict"] == "done")
    # decide
    mk = lambda v, c, src: {"verdict": v, "confidence": c, "evidence": [{"doc": {"src": src}, "quote": "q"}], "answer": "a"}
    d = RC.decide
    check("决定：本人亲口说的，把握「高」「中」都收起来，「低」不收", d({"sensitive": False}, mk("done", "高", "answer"))[0] == "settle" and d({"sensitive": False}, mk("done", "中", "pc_human"))[0] == "settle" and d({"sensitive": False}, mk("done", "低", "answer"))[0] == "none")
    check("决定：只有 AI 的话作依据，要「高」才收；「中」不收", d({"sensitive": False}, mk("done", "高", "ticket"))[0] == "settle" and d({"sensitive": False}, mk("done", "中", "pc_reply"))[0] == "none")
    check("决定：钱、承诺、账号类，本人亲口说的照样收起来；只有 AI 的话只加提示（annotate）不收", d({"sensitive": True}, mk("dropped", "高", "answer"))[0] == "settle" and d({"sensitive": True}, mk("done", "高", "pc_reply"))[0] == "annotate")
    check("决定：open、没有证据的，什么都不做", d({"sensitive": False}, mk("open", "高", "answer"))[0] == "none" and d({"sensitive": False}, {"verdict": "done", "confidence": "高", "evidence": []})[0] == "none" and d({"sensitive": False}, None)[0] == "none")


def t_ledger_verdict():
    win = win_fixture()
    led = led_item("L-D", "给小甲回一句收到", status="dropped", history=[{"day": DAY, "status": "dropped", "at": "2026-10-20 14:32", "note": "本人在网页标了不用做了"}])
    v = RC.ledger_verdict({"led": led, "kind_of": "todo"}, win)
    check("账本这一路：截止之后被标成不用做了 → 直接判 dropped（把握高、证据是账本，不调模型）", v and v["verdict"] == "dropped" and v["confidence"] == "高" and v["evidence"][0]["doc"]["src"] == "ledger" and v["by"] == "ledger", str(v))
    led["history"][0]["at"] = "2026-10-20 10:00"
    check("账本这一路：截止之前就关了的不算（那是整理时就看得到的）", RC.ledger_verdict({"led": led, "kind_of": "todo"}, win) is None)
    led2 = led_item("L-E", "x", status="done", history=[{"day": DAY, "status": "done", "note": "办了"}])
    later = RC.windows(DAY, "noon", "13:00", "2026-10-21 09:00", pc_cut="12:28", wx_cut="12:30")
    check("账本这一路：只有日期没有时刻的，按当天最后一刻算（现在还没到当天结束就不算，免得把整理自己写的记录当成本人动的）", RC.ledger_verdict({"led": led2, "kind_of": "todo"}, later)["verdict"] == "done" and RC.ledger_verdict({"led": led2, "kind_of": "todo"}, win) is None)
    led3 = led_item("L-F", "x", status="waiting")
    check("账本这一路：等对方 → 只提示（waiting），不当作了结", RC.ledger_verdict({"led": led3, "kind_of": "todo"}, win)["verdict"] == "waiting" and RC.ledger_verdict({"led": None, "kind_of": "todo"}, win) is None)
    # 端到端：账本里已关的不调模型
    lg = ledger_fixture()
    lg["items"][1].update(status="done", history=[{"day": DAY, "status": "done", "at": "2026-10-20 14:32", "note": "本人在网页标了已办"}])
    edit, doc = run_rc(ledger=lg, pool=[])
    r = by_id(doc)["T3"]
    check("账本这一路（端到端）：T3 账本里被本人标了已办 → 收起来，依据是账本；没有别的证据时不调模型", r["action"] == "settle" and r["by"] == "ledger" and "账本" in r["basis"] and not FAKE.calls, f"{r} {len(FAKE.calls)}")


# ---------------------------------------------------------------- 六、端到端：对账 → 改 edit → 账本
SCRIPT = {"T0": ("dropped", "密码不换了，之前的全部清掉", "高", "密码就不换了"),
          "T1": ("open", "", "高", ""),
          "T2": ("done", "已转账", "高", "转账完成"),
          "T3": ("done", "已经回过了", "高", "给小甲回一句收到这个已经回过了"),
          "T4": ("done", "", "高", "我已经发给小乙了"),
          "Q0": ("answered", "是，说的就是某游戏的脚本", "中", "说的就是某游戏的脚本"),
          "G2": ("answered", "B（游客点下载先弹说明框）", "高", "本人点 B")}


def t_end_to_end():
    ed0 = ed_fixture()
    edit, doc = run_rc(ed0, script=SCRIPT, prober=TICKET)
    r = by_id(doc)
    check("对账：17 条以内都有结论；已办 / 已回答 / 不用做了 的收起来（T0 T3 Q0 G2），还在做的（T1）、没证据的（Q1）、瞎引原话的（T4）照常推",
          [r[k]["action"] for k in ("T0", "T3", "Q0", "G2")] == ["settle"] * 4 and [r[k]["action"] for k in ("T1", "T4", "Q1")] == ["none"] * 3, str({k: v["action"] for k, v in r.items()}))
    check("对账：瞎引原话的 T4 降成 open，写明核不到引文；没有证据的 Q1 不送模型", r["T4"]["verdict"] == "open" and "引文核不到" in r["T4"]["note"] and r["Q1"]["n_evidence"] == 0 and doc["stats"]["no_evidence"] >= 1, str(r["T4"]))
    check("对账：事件单（G2）作依据、把握高 → 收起来，答案是 B", r["G2"]["action"] == "settle" and r["G2"]["evidence"][0]["src"] == "ticket" and "B" in r["G2"]["answer"], str(r["G2"]))
    check("对账：钱类（T2）只有 AI 的话作依据 → 只提示，不收起来", r["T2"]["action"] == "annotate" and doc["counts"]["annotate"] == 1, str(r["T2"]))
    check("对账：结果带截止、用量、模型", doc["windows"]["电脑线截止"] == "10-20 12:28" and doc["model"] == "haiku" and doc["usage"]["calls"] >= 1 and doc["counts"]["items"] == len(doc["items"]))
    RC.apply_edit(edit, doc)
    todos, qs, led = edit["todos"], edit["questions"], {e["ledger_id"]: e for e in edit["ledger"]}
    check("改 edit：已办的待办（T3）show=false、status=已办、fold_reason 写依据，研判改成已了结；敏感但本人亲口说的（T0）同样收起来",
          not todos[3]["show"] and todos[3]["status"] == "已办" and "对账已了结" in todos[3]["fold_reason"] and todos[3]["reconcile"]["settled"] and not todos[0]["show"] and "不换" in todos[0]["fold_reason"] + json.dumps(todos[0]["judge"], ensure_ascii=False))
    check("改 edit：还在做的（T1）、核不到原话的（T4）、折叠的（T5）一个字不动", todos[1] == ed0["todos"][1] and todos[4] == ed0["todos"][4] and todos[5] == ed0["todos"][5])
    check("改 edit：钱类只有 AI 的话（T2）仍放着，多一句对账提示，请你确认", todos[2]["show"] and "reconcile" in todos[2] and "请你确认" in todos[2]["reconcile"]["hint"] and todos[2]["text"] == ed0["todos"][2]["text"], str(todos[2]))
    check("改 edit：已回答的问题（Q0）从要确认里拿掉，没证据的 Q1 还在", len(qs) == 1 and "周四" in qs[0]["q"])
    check("改 edit：挂着的事（G2）研判改成「本人已回复」，show=false", led["L-A"]["judge"]["stage"] == "本人已回复" and not led["L-A"]["show"] and led["L-A"]["judge"]["reconcile"])
    check("改 edit：账本变化条目——不涉及钱的已办（L-D）status=done；敏感的（L-P）状态不动，只写备注", led["L-D"]["status"] == "done" and led["L-D"]["change"] == "done" and led["L-P"]["status"] == "open" and "对账" in led["L-P"]["note"], str(led["L-P"]))
    check("改 edit：edit['reconcile'] 记下做了什么（收起来几条、提示几条）", len(edit["reconcile"]["settled"]) == 4 and len(edit["reconcile"]["annotated"]) == 1, str(edit.get("reconcile", {}).keys()))
    # 账本
    lg = ledger_fixture()
    lg2, ch = RC.apply_ledger(lg, doc, DAY, "noon", in_place=False)
    st = {x["id"]: x for x in lg2["items"]}
    check("账本：已办（L-D）→ done，记 history（mode=reconcile、附依据）；账本原件在 in_place=False 时不变", st["L-D"]["status"] == "done" and st["L-D"]["history"][-1]["mode"] == "reconcile" and "对账" in st["L-D"]["history"][-1]["note"] and lg["items"][1]["status"] == "open")
    check("账本：钱、账号类（L-P 密码）本人说不换了也只记一笔，状态不动", st["L-P"]["status"] == "open" and st["L-P"]["history"] and "没自动改" in st["L-P"]["history"][-1]["note"], str(st["L-P"]))
    check("账本：已回答（L-A）只记一笔备注，状态不动；没对上的（L-Q）一个字不动", st["L-A"]["status"] == "open" and st["L-A"]["history"][-1]["change"] == "note" and "B" in st["L-A"]["history"][-1]["note"] and st["L-Q"] == lg["items"][3])
    check("账本：变更列表格式同 plan_update（op、id、status_before / after）", {c["id"] for c in ch} == {"L-P", "L-D", "L-A"} and all({"op", "id", "status_before", "status_after"} <= set(c) for c in ch), str(ch))
    _, ch2 = RC.apply_ledger(lg2, doc, DAY, "noon", in_place=False)
    check("账本：幂等（同一天同一结论再同步一次不重复记）", ch2 == [])
    open_ = ledger_fixture()
    open_["items"][1]["status"] = "waiting"
    _, ch3 = RC.apply_ledger(open_, doc, DAY, "noon")
    check("账本：等对方（waiting）的已办条目也能关掉", any(c["id"] == "L-D" and c["status_after"] == "done" for c in ch3))
    closed = ledger_fixture()
    closed["items"][0]["status"] = "dropped"           # 敏感的（L-P 密码）本人自己已经标过了：不再写「状态没自动改，等你确认」
    closed["items"][1]["status"] = "dropped"
    _, ch4 = RC.apply_ledger(closed, doc, DAY, "noon")
    check("账本：已经关了的条目状态不再改（只补备注）；敏感的已经被本人关掉的，备注里不写「没自动改，等你确认」", all(c["status_after"] == "dropped" for c in ch4 if c["id"] in ("L-D", "L-P"))
          and not any("等你确认" in c["why"] for c in ch4 if c["id"] == "L-P"), str(ch4))


def t_probe_parts():
    """找事件单、会话时，条目文字、出处、账本里这条的文字和备注都拿去认单号：条目文字里没有单号、账本文字里有，也找得到（#82）。"""
    seen = []

    class Spy:
        def evidence_for(self, parts):
            seen.append(" ".join(t for _, t in parts))
            return []
    ed = ed_fixture()
    lg = ledger_fixture()
    lg["items"][2]["text"] = "游客下载不了 AI 生成的文件（事件单 20261018-002），在 A、B、C 三个方案里选一个"
    run_rc(ed, ledger=lg, pool=pool_fixture() + [RC.mk_doc("pc_human", ts("14:00"), "本人", "会话「丙」", "游客下载不了 AI 生成的文件，选哪个方案我看看")], prober=Spy())
    check("找事件单：账本里这条的文字也拿去认单号", any("20261018-002" in x for x in seen), str(seen)[:200])


def t_money_not_closed():
    """涉及钱、对外承诺：就算本人亲口说办了、把握高，账本状态也不自动改；只有 AI 的话更只加提示。"""
    script = {"T2": ("done", "已转账", "高", "转账完成"), "G3": ("done", "已报价", "高", "报价已经发给钱阿姨")}
    pool = pool_fixture() + [RC.mk_doc("pc_human", ts("16:00"), "本人", "会话「丁」", "向钱阿姨报价的方案和价格我已经定了，报价已经发给钱阿姨")]
    edit, doc = run_rc(pool=pool, script=script)
    r = by_id(doc)
    check("钱 / 承诺：本人亲口说的（G3 报价）→ 页面上收起来；AI 的话作依据的（T2 转账）→ 只提示", r["G3"]["action"] == "settle" and r["G3"]["sensitive"] and r["T2"]["action"] == "annotate")
    RC.apply_edit(edit, doc)
    lg, ch = RC.apply_ledger(ledger_fixture(), doc, DAY, "noon")
    st = {x["id"]: x for x in lg["items"]}
    check("钱 / 承诺：账本状态没变（L-Q 仍 open），只在历史里记「状态没自动改，等你确认」", st["L-Q"]["status"] == "open" and "没自动改" in st["L-Q"]["history"][-1]["note"], str(st["L-Q"]))
    e = {x["ledger_id"]: x for x in edit["ledger"]}
    check("钱 / 承诺：edit 里的账本条目 status 也没被改成 done", e["L-Q"]["status"] != "done" and e["L-Q"]["change"] != "done", str(e["L-Q"]))
    check("钱 / 承诺：annotate 的（T2）不动账本", all(c["id"] != "L-T2" for c in ch) and edit["todos"][2]["show"])


def t_batches_and_failure():
    old = RC.BATCH
    try:
        RC.BATCH = 2
        edit, doc = run_rc(script=SCRIPT, prober=TICKET)
        check("分批：一批最多 BATCH 条，批多时并行；结果和不分批一样", len(FAKE.calls) >= 3 and by_id(doc)["T3"]["action"] == "settle" and by_id(doc)["Q0"]["action"] == "settle", f"{len(FAKE.calls)} 次调用")
        # 只让第 1 批失败
        n = {"c": 0}
        real = FAKE.__call__

        def flaky(step, prompt, **kw):
            n["c"] += 1
            if "[T0]" in prompt:
                raise RuntimeError("这一批模型挂了")
            return real(step, prompt, **kw)
        llm.run = flaky
        FAKE.script = SCRIPT
        edit2 = ed_fixture()
        msgs = []
        doc2 = RC.reconcile(DAY, "noon", edit2, "13:00", ledger=ledger_fixture(), win=win_fixture(), pool=pool_fixture(), prober=TICKET, say=msgs.append)
        r2 = by_id(doc2)
        check("出错降级：一批调用失败 → 这批的条目照常推（T0 开头的批），别的批照常对账；失败记日志", doc2["stats"]["failed_batches"] == 1 and r2["T0"]["action"] == "none" and any(x["action"] == "settle" for x in doc2["items"]) and any("失败" in m for m in msgs), str(doc2["stats"]))
    finally:
        RC.BATCH = old
        llm.run = FAKE
    for mode, label in (("error", "调用出错（ok=false）"), ("garbage", "输出不是 JSON"), ("raise", "llm.run 抛异常")):
        edit = ed_fixture()
        FAKE.calls.clear()
        FAKE.mode = mode
        doc = RC.reconcile(DAY, "noon", edit, "13:00", ledger=ledger_fixture(), win=win_fixture(), pool=pool_fixture(), prober=TICKET, say=quiet)
        RC.apply_edit(edit, doc)
        check(f"出错降级：{label} → 所有条目照常推，edit 一个字不动", doc["counts"]["settle"] == 0 and doc["counts"]["annotate"] == 0 and edit == ed_fixture() and doc["stats"]["failed_batches"] >= 1, str(doc["stats"]))
    FAKE.mode, FAKE.calls[:] = "garbage", []
    try:
        RC.ask_json("x")
        ok = False
    except RuntimeError:
        ok = True
    check("出错降级：ask_json 解析失败重试，一共 2 次，之后抛 RuntimeError（由批的外层接住）", ok and len(FAKE.calls) == 2)
    FAKE.mode = "ok"


def t_no_items():
    edit = {"todos": [todo("x", show=False)], "questions": [], "ledger": [], "threads": []}
    FAKE.calls.clear()
    check("没有放给本人的待办和问题：返回 None，不读证据、不调模型", RC.reconcile(DAY, "noon", edit, "13:00", ledger={"items": []}, win=win_fixture(), say=quiet) is None and not FAKE.calls)


# ---------------------------------------------------------------- 七、publish 接入、飞书、日页
def t_publish():
    wd = os.path.join(TMP, "wd")
    os.makedirs(wd, exist_ok=True)
    pool, win = pool_fixture(), win_fixture()
    real_gather, real_windows, real_prober, real_ledger_load = RC.gather, RC.windows, RC.make_prober, L.load
    RC.gather = lambda day, w, say=None, *a, **k: (pool, {"total": len(pool)})
    RC.windows = lambda *a, **k: win
    RC.make_prober = lambda day, w: TICKET
    L.save(ledger_fixture())
    try:
        FAKE.script, FAKE.mode = SCRIPT, "ok"
        with flags(reconcile=True):
            edit = ed_fixture()
            before = copy.deepcopy(edit)
            doc = P.maybe_reconcile(DAY, "noon", "13:00", edit, wd)
        check("publish：开着时对账成功 → 返回结果、原地改 edit、写 05c_对账.json 和 .md", doc is not None and edit != before and os.path.exists(os.path.join(wd, "05c_对账.json")) and os.path.exists(os.path.join(wd, "05c_对账.md")) and not os.path.exists(os.path.join(wd, "05c_对账.fail.json")))
        smry = P.rc_summary(doc)
        check("publish：rc_summary 记下收起来几条、提示几条、花费", smry["settled"] == 4 and smry["annotated"] == 1 and smry["items"] == doc["counts"]["items"] and "cost" in smry, str(smry))
        # 渲染
        md, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", edit, URL, [])
        sec_todo = md.split("**要你做的**")[1].split("**要你确认**")[0] if "**要你确认**" in md else md.split("**要你做的**")[1]
        check("飞书：收起来的待办不在「要你做的」，还在做的、钱类只有 AI 的话的还在", "数据库密码" not in sec_todo and "回一句收到" not in sec_todo and "AI 博主" in sec_todo and "转账" in sec_todo, md)
        check("飞书：钱类只有 AI 的话的待办后面带一句对账提示", "请你确认" in sec_todo, sec_todo)
        check("飞书：已回答的问题不在「要你确认」里，没证据的还在", "某游戏脚本吗" not in md and "拍摄定在周四" in md, md)
        check("飞书：多一节「已对上账」，一行一条写结果和来源，在「要你确认」后面", "**已对上账**" in md and md.index("**要你确认**") < md.index("**已对上账**") and "网页" in md.split("**已对上账**")[1], md)
        check("飞书：「已对上账」每行格式是「· 名字：结果（时刻 来源）」", re.search(r"· .+：.+（\d\d:\d\d \S+）", md.split("**已对上账**")[1]) is not None, md.split("**已对上账**")[1])
        check("飞书：折叠计数不把对账收起来的算进「已折叠」（它们在「已对上账」里另写）", P.folded_count(edit) == 1, str(P.folded_count(edit)))
        rep = {}
        md_lv, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", edit, URL, [], budget=0, report=rep)           # budget=0 → 一路砍到最高档
        check("飞书：砍到最高档也不崩，「已对上账」至少留一行、放不下的并进「另有 N 条已对上账的」", "**已对上账**" in md_lv and ("条已对上账的" in md_lv or md_lv.count("· ") >= 1), md_lv)
        body = P.wiki_body_edit(DAY, "noon", "13:00", {"threads": [], "events": []}, edit, "x.html")
        body = "\n".join(body) if isinstance(body, list) else body
        check("知识库日页：多「## 已了结（对账）」一节，每条带依据；钱类标注账本状态没自动改；annotate 的单列「请你确认」", "## 已了结（对账）" in body and "依据：" in body and "不会自动改" in body and "没收起来，请你确认" in body, body)
        check("知识库日页：收起来的不重复出现在「折叠的细节」里", "折叠的细节（决定 0、待办 1）" in body, [x for x in body.splitlines() if "折叠的细节" in x])
        # 账本同步（publish 里 plan_update 之后调用的就是这个）
        lg, ch = RC.apply_ledger(L.load(), doc, DAY, "noon")
        check("publish：账本同步 L-D 已办 → done", {x["id"]: x for x in lg["items"]}["L-D"]["status"] == "done")
        # 出错：整个对账抛异常 → 原样发布
        real_rec = RC.reconcile
        RC.reconcile = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("对账炸了"))
        try:
            with flags(reconcile=True):
                edit2 = ed_fixture()
                doc2 = P.maybe_reconcile(DAY, "noon", "13:00", edit2, wd)
        finally:
            RC.reconcile = real_rec
        check("publish：对账整个抛异常 → 返回 None、edit 一个字不动、写 05c_对账.fail.json、删掉上次的结果（不让人误以为是这次的）",
              doc2 is None and edit2 == ed_fixture() and os.path.exists(os.path.join(wd, "05c_对账.fail.json")) and not os.path.exists(os.path.join(wd, "05c_对账.json")), str(os.listdir(wd)))
        # 出错：改 edit 改到一半才炸 → 也是原样（先改副本）
        real_apply = RC.apply_edit

        def half(work, d):
            work["todos"][0]["show"] = False
            raise RuntimeError("改到一半炸了")
        RC.apply_edit = half
        try:
            with flags(reconcile=True):
                edit3 = ed_fixture()
                doc3 = P.maybe_reconcile(DAY, "noon", "13:00", edit3, wd)
        finally:
            RC.apply_edit = real_apply
        check("publish：改 edit 改到一半出错 → edit 仍是原样（先改副本，整个成功才换回来）", doc3 is None and edit3 == ed_fixture())
        # 读证据整路出错 → 降级成没有证据，不炸
        RC.gather = real_gather
        real_pc = RC.read_pc
        RC.read_pc = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("会话记录读不了"))
        old_ans = os.environ.get("RECONCILE_ANSWERS")
        os.environ["RECONCILE_ANSWERS"] = os.path.join(TMP, "没有.jsonl")
        try:
            with flags(reconcile=True):
                edit4 = ed_fixture()
                doc4 = P.maybe_reconcile(DAY, "noon", "13:00", edit4, wd)
        finally:
            RC.read_pc = real_pc
            if old_ans is None:
                os.environ.pop("RECONCILE_ANSWERS", None)
            else:
                os.environ["RECONCILE_ANSWERS"] = old_ans
        check("出错降级：读电脑线证据出错 → 这一路空着，对账照跑（没有证据的照常推），edit 不乱", doc4 is not None and doc4["pool"].get("pc_error") and edit4["todos"][3]["show"], str(doc4 and doc4["pool"]))
    finally:
        RC.gather, RC.windows, RC.make_prober = real_gather, real_windows, real_prober
    # 对账没做事（所有条目都 open）：渲染和没开时逐字一样
    FAKE.script = {}
    base_edit = ed_fixture()
    md_plain, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", base_edit, URL, [])
    marked = copy.deepcopy(base_edit)
    marked["todos"][0]["reconcile"] = {"verdict": "done", "settled": False}
    md_marked, _ = P.feishu_markdown_edit(DAY, "noon", "13:00", marked, URL, [])
    wb = P.wiki_body_edit(DAY, "noon", "13:00", {"threads": [], "events": []}, base_edit, "x.html")
    wb = "\n".join(wb) if isinstance(wb, list) else wb
    check("渲染：edit 里没有对账结果（开关关着、或这一轮什么都没对上）时，飞书、日页和以前逐字一样，没有「已对上账」「已了结（对账）」；只带 settled=false 标记的待办也一样",
          "已对上账" not in md_plain and "已了结（对账）" not in wb and md_plain == md_marked)


def t_cli():
    """独立命令行：不是隔离环境又没给 --out 就拒绝（不往正式目录写）。"""
    env = {k: v for k, v in os.environ.items() if k not in ("SKEL_TL_ROOT", "SKEL_UNDERSTAND_ROOT")}
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", os.path.join(SCRIPTS, "skel", "reconcile.py"), DAY, "--mode", "noon", "--features", "edit,reconcile"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=SCRIPTS, timeout=120)
    check("命令行：没设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT 也没给 --out，拒绝运行（退出码 2），不写正式目录", r.returncode == 2 and "不写进正式" in r.stderr, r.stdout[-200:] + r.stderr[-300:])


def main():
    for fn in (t_switch, t_switch_off_isolated, t_windows, t_answers, t_wechat, t_pc, t_gather, t_collect, t_shortlist, t_norm_decide, t_ledger_verdict, t_end_to_end, t_probe_parts, t_money_not_closed,
               t_batches_and_failure, t_no_items, t_publish, t_cli):
        print(f"--- {fn.__name__}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 没有抛异常", False, f"{type(e).__name__}: {e}")
    print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
