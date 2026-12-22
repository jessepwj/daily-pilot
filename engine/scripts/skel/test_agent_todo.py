"""test_agent_todo：核对 AI 替本人办待办（skel/agent_todo.py，开关 features.json 的 agent_todo；2026-10-20 加）。不调模型、不碰正式账本和答案（全在临时目录），不发飞书、不真起进程、不真发微信。
  一、开关：要和 judge、edit 一起开；缺省关
  二、硬规则（norm_action、norm_item）：涉及钱、承诺、账号、发布上线、删除的不许发消息（只许起草、准备、查资料、提醒，并标 owner_decides）；不认识的 kind 丢掉；旧的 kind=微信跟进 照常认
  三、提示词：开关关着，研判和 edit 的提示词一字不差；开着才多一段谁来办
  四、挂接（judge.attach）：05b 顶层 agent；land 落进账本；list / done / fail
  五、对外的：learn 排待办（含 --votes-only）、dispatch 按 kind 写、不对外的不交会话、serve 点同意后的快路径
  六、显示：飞书「AI 替你办」「在等别人」、知识库日页、网页（pageitems 顺序、状态徽标、页面脚本用 node 真跑一遍）；开关关着时逐字不变
  cd scripts && python3 -m skel.test_agent_todo
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import contextlib
import copy
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="agent-todo-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_DISPATCH_QUEUE"] = os.path.join(TMP, "queue.jsonl")
os.environ.setdefault("PHONE_ID", "main")
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)
os.makedirs(os.environ["SKEL_TL_ROOT"], exist_ok=True)
os.environ.pop("SKEL_FEATURES", None)           # 外面用 SKEL_FEATURES=agent_todo 跑全套时，这个文件自己管自己的开关

import understand as U  # noqa: E402
from skel import agent_todo as A  # noqa: E402
from skel import dispatch as D  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import learn as LN  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import publish as P  # noqa: E402
from tl import core, fbkit, pageitems, view  # noqa: E402
from tl import serve as S  # noqa: E402
from tl import status as ST  # noqa: E402

core.PHONES = os.path.join(TMP, "phones")
FAILS = []
DAY = "2026-10-19"
ROOT = os.environ["SKEL_UNDERSTAND_ROOT"]


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


@contextlib.contextmanager
def flags(**kw):
    """临时换一份 features.json（edit、learn、judge、agent_todo），并清掉 SKEL_FEATURES；出来时还原。"""
    old_path, old_env = features.PATH, os.environ.pop(features.ENV, None)
    fp = os.path.join(TMP, f"f{time.time_ns()}.json")
    json.dump({"edit": True, "learn": True, "judge": True, **kw}, open(fp, "w"))
    features.PATH = fp
    try:
        yield
    finally:
        features.PATH = old_path
        if old_env is not None:
            os.environ[features.ENV] = old_env


def mk(iid, kind_of="todo", text="x", **kw):
    it = {"id": iid, "kind_of": kind_of, "text": text, "who": "", "kind": "", "src": "", "quote": "", "ids": [], "people": [], "projects": []}
    it.update(kw)
    return it


def reset_ledger(items=()):
    L.save({"version": 1, "items": [dict(x) for x in items]})


def led_item(iid, text, **kw):
    x = {"id": iid, "text": text, "who": "本人", "since": "2026-10-15", "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []}
    x.update(kw)
    return x


# ---------------------------------------------------------------- 一、开关
def t_switch():
    with flags(agent_todo=True):
        check("开关：edit、judge、agent_todo 都开才算开", features.agent_todo_on())
        check("开关：agent_todo 不进 load() 的返回，也不影响 any_on", set(features.load()) == {"edit", "learn"})
    with flags():
        check("开关：文件里没有 agent_todo 键 = 关", not features.agent_todo_on())
    with flags(agent_todo=True, judge=False):
        check("开关：agent_todo 开着但 judge 关着，不算开（owner 和 ai_action 是研判给的）", not features.agent_todo_on())
    with flags(agent_todo=True, edit=False):
        check("开关：agent_todo 开着但 edit 关着，不算开", not features.agent_todo_on())
    with flags(agent_todo=False):
        check("开关：agent_todo=false 就是关", not features.agent_todo_on())
        os.environ[features.ENV] = ""
        features.set_cli("agent_todo")
        check("开关：--features agent_todo 临时打开", features.agent_todo_on())
        try:
            features.set_cli("agent_tod")
            bad = False
        except SystemExit:
            bad = True
        check("开关：--features 拼错了报错，不悄悄忽略", bad)
        os.environ.pop(features.ENV, None)
    real = json.load(open(os.path.join(os.path.dirname(os.path.abspath(J.__file__)), "features.json"), encoding="utf-8"))
    check("正式 skel/features.json 里 agent_todo 缺省或是布尔值（上线前本人验收后才改成 true）", "agent_todo" not in real or isinstance(real["agent_todo"], bool), str(real))


# ---------------------------------------------------------------- 二、硬规则
def t_hard_rules():
    na = A.norm_action
    msg = {"kind": "发消息", "to": "阿梅", "when": "2026-10-22", "message": "到了吗", "skip_if": "已见面"}
    check("norm_action：发消息 默认渠道微信", na(msg, DAY) == {"kind": "发消息", "to": "阿梅", "channel": "微信", "when": "2026-10-22", "message": "到了吗", "skip_if": "已见面"})
    check("norm_action：旧的 kind=微信跟进 照常认（等于发消息 + 微信）", na(dict(msg, kind="微信跟进"), DAY)["kind"] == "发消息" and na(dict(msg, kind="微信跟进"), DAY)["channel"] == "微信")
    check("norm_action：涉及钱、承诺、账号安全、发布上线、删除的不许发消息（risky）", na(msg, DAY, risky=True) is None)
    check("norm_action：risky 时起草、准备、查资料、提醒照样可以", all(na(a, DAY, risky=True) for a in (
        {"kind": "起草", "what": "回阿梅"}, {"kind": "准备", "what": "付款前核对单"}, {"kind": "查资料", "question": "有没有货"}, {"kind": "提醒", "when": "2026-10-22", "text": "该付款了"})))
    check("norm_action：不认识的 kind 丢掉", na({"kind": "打电话", "to": "x"}, DAY) is None and na({"kind": "删除", "what": "x"}, DAY) is None and na("发消息", DAY) is None and na(None, DAY) is None)
    check("norm_action：缺必要参数的丢掉（发消息缺话、缺收件人、缺日期，查资料缺问题，起草缺 what，提醒缺话）",
          na(dict(msg, message=""), DAY) is None and na(dict(msg, to=""), DAY) is None and na(dict(msg, when=""), DAY) is None
          and na({"kind": "查资料", "question": ""}, DAY) is None and na({"kind": "起草", "what": ""}, DAY) is None and na({"kind": "提醒", "when": "2026-10-22", "text": ""}, DAY) is None)
    check("norm_action：日期必须晚于当天（发消息、提醒）", na(dict(msg, when=DAY), DAY) is None and na(dict(msg, when="2026-10-01"), DAY) is None and na({"kind": "提醒", "when": DAY, "text": "x"}, DAY) is None)
    check("norm_action：起草、准备、查资料的参数规整", na({"kind": "起草", "what": " 回复 ", "for_whom": "本人", "brief": "随和"}, DAY) == {"kind": "起草", "what": "回复", "for_whom": "本人", "brief": "随和"}
          and na({"kind": "准备", "what": "清单"}, DAY) == {"kind": "准备", "what": "清单"} and na({"kind": "查资料", "question": "q", "scope": "s"}, DAY) == {"kind": "查资料", "question": "q", "scope": "s"})
    check("模型建议：haiku 查资料和简单起草，sonnet 要判断的起草和准备", A.model_for({"kind": "查资料"}) == "haiku" and A.model_for({"kind": "起草", "what": "回一句好的"}) == "haiku"
          and A.model_for({"kind": "起草", "what": "回复", "brief": "对比两个方案的取舍"}) == "sonnet" and A.model_for({"kind": "起草", "what": "回复"}, owner_decides=True) == "sonnet"
          and A.model_for({"kind": "准备", "what": "清单"}) == "sonnet" and A.model_for({"kind": "提醒"}) == "")

    # norm_pack / norm_item：开关开着才有 owner；关着和以前一样
    corpus = "10-19 09:30 微信阿梅：下午来哈。本人：好，来了联系。"
    basis = [{"src": "微信", "quote": "下午来哈"}]

    def one(item_text, adv, agent, stage="还剩", raw_owner=None, kind_of="todo"):
        raw = {"id": "C0", "stage": stage, "advice": dict({"do": "d", "why": "w", "basis": basis}, **adv), "confidence": "高"}
        if raw_owner:
            raw["owner"] = raw_owner
        items = {"C0": mk("C0", kind_of, text=item_text)}
        res, _ = J.norm_pack({"items": [raw]}, {"n": 1, "text": corpus, "items": ["C0"]}, items, DAY) if agent is None else ({"C0": J.norm_item(raw, items["C0"], DAY, corpus, agent=agent)}, [])
        return res["C0"]

    wx = {"kind": "微信跟进", "to": "阿梅", "when": "2026-10-22", "message": "到了吗", "skip_if": "已见面"}
    r_off = one("回阿梅约见", {"do": "过几天问问", "ai_action": wx}, False)
    check("规整（关）：没有 owner；微信跟进的 ai_action 保留，和以前一样", "owner" not in r_off and r_off["advice"]["ai_action"]["kind"] == "微信跟进" and "channel" not in r_off["advice"]["ai_action"])
    r_off2 = one("回阿梅约见", {"do": "过几天问问", "ai_action": {"kind": "查资料", "question": "q"}}, False)
    check("规整（关）：新的做法（查资料…）不认识，丢掉，和以前一样", "ai_action" not in r_off2["advice"] and "owner" not in r_off2)
    r_on = one("回阿梅约见", {"do": "过几天问问", "ai_action": wx}, True)
    check("规整（开）：旧的微信跟进规整成 发消息 + 微信，owner=AI", r_on["owner"] == "AI" and r_on["advice"]["ai_action"] == {"kind": "发消息", "to": "阿梅", "channel": "微信", "when": "2026-10-22", "message": "到了吗", "skip_if": "已见面"})
    for word, text in (("钱", "给吴洋转钱，每号 200 元"), ("承诺", "答应他下周交付"), ("账号", "把登录授权给他"), ("上线发布", "把新版本上线发布"), ("删除", "删除旧服务器上的备份")):
        r = one(text, {"do": "跟他说一声", "ai_action": wx}, True)
        check(f"硬规则（{word}）：不许发消息，没有 ai_action，owner 不是 AI，标 owner_decides 并写明你来定", "ai_action" not in r["advice"] and r["owner"] == "本人" and r["advice"].get("owner_decides") is True and "AI 不会代办" in r["advice"]["why"], str(r))
    r_msg = one("回阿梅约见", {"do": "过几天问问", "ai_action": dict(wx, message="我明天付款给你")}, True)
    check("硬规则：要发出去的话本身涉及钱，也不许发", "ai_action" not in r_msg["advice"] and r_msg["advice"].get("owner_decides") is True and r_msg["owner"] == "本人")
    r_draft = one("给吴洋转钱", {"do": "备好核对单", "ai_action": {"kind": "准备", "what": "付款前的核对清单"}}, True)
    check("硬规则：涉及钱的事 AI 可以准备（核对单），owner=AI 并标 owner_decides", r_draft["owner"] == "AI" and r_draft["advice"]["ai_action"]["kind"] == "准备" and r_draft["advice"]["owner_decides"] is True)
    r_rel = one("项目上线发布", {"do": "备上线检查清单", "ai_action": {"kind": "准备", "what": "上线检查清单"}}, True)
    check("硬规则：项目上线发布，AI 只准备（检查清单）不动手", r_rel["owner"] == "AI" and r_rel["advice"]["owner_decides"] is True and r_rel["advice"]["ai_action"]["kind"] == "准备")
    r_unk = one("回阿梅约见", {"do": "打个电话", "ai_action": {"kind": "打电话", "to": "阿梅"}}, True)
    check("规整（开）：不认识的 kind 丢掉，owner 退回本人", "ai_action" not in r_unk["advice"] and r_unk["owner"] == "本人")
    r_new = one("回阿梅约见", {"do": "", "ai_action": {"kind": "起草", "what": "回阿梅的话", "for_whom": "阿梅"}}, True)
    check("规整（开）：模型只写了 ai_action 没写 do，用动作的一句话补上，网页和飞书才有话可说", r_new["advice"]["do"].startswith("起草：回阿梅的话") and r_new["owner"] == "AI")
    check("规整（开）：已了结的 owner=无，不留建议", one("x", {"ai_action": {"kind": "起草", "what": "w"}}, True, stage="已了结")["owner"] == "无")
    check("规整（开）：等对方的 owner=对方（模型没写时）；写了 AI 但没有可办的动作，退回对方 / 本人",
          one("x", {}, True, stage="等对方")["owner"] == "对方" and one("x", {}, True, raw_owner="AI")["owner"] == "本人" and one("x", {}, True, stage="等对方", raw_owner="AI")["owner"] == "对方")
    check("规整（开）：模型写了 owner=本人 就是本人", one("x", {}, True, raw_owner="本人")["owner"] == "本人")
    # norm_pack 走开关（features）：关着没有 owner，开着有
    with flags(agent_todo=False):
        r1 = one("回阿梅约见", {"do": "d", "ai_action": wx}, None)
    with flags(agent_todo=True):
        r2 = one("回阿梅约见", {"do": "d", "ai_action": wx}, None)
    check("norm_pack 读开关：关着没有 owner，开着有", "owner" not in r1 and r2["owner"] == "AI")
    # 账本事项的去留不受影响
    items = {"L1": mk("L1", "ledger", text="小周部署中转")}
    with flags(agent_todo=False):         # 关着那一份要显式关：正式 features.json 10-20 起是开着的
        rl, _ = J.norm_pack({"items": [{"id": "L1", "stage": "等对方", "keep": "到某天再提醒", "remind_on": "2026-10-25", "keep_why": "下周看"}]}, {"n": 1, "text": "", "items": ["L1"]}, items, DAY)
    with flags(agent_todo=True):
        rl2, _ = J.norm_pack({"items": [{"id": "L1", "stage": "等对方", "keep": "到某天再提醒", "remind_on": "2026-10-25", "keep_why": "下周看"}]}, {"n": 1, "text": "", "items": ["L1"]}, items, DAY)
    check("规整：账本去留的字段开关开关两边一样（开着只多一个 owner）", {k: v for k, v in rl2["L1"].items() if k != "owner"} == rl["L1"] and rl2["L1"]["owner"] == "对方")


# ---------------------------------------------------------------- 三、提示词
def t_prompts():
    run = U.Run(DAY, None, "noon", False)
    with flags(agent_todo=False):
        check("提示词（关）：研判补充段是空串", J.rules_for_judge() == "")
        base = J.read(os.path.join(J.HERE, "prompts", "edit_judge.md"))
        check("提示词（关）：edit 的研判规则就是 edit_judge.md 原文", J.rules_for_edit() == base)
        pj = U.build_prompt("judge.md", "MAT", run, extra=U.fill(J.rules_for_judge(), day=run.day, cutoff=run.cutoff_txt), vault=core.VAULT, root=U.ROOT)
        pj0 = U.build_prompt("judge.md", "MAT", run, vault=core.VAULT, root=U.ROOT)
        check("提示词（关）：研判的提示词和不给 extra 时一字不差", pj == pj0)
    with flags(agent_todo=True):
        add = U.fill(J.rules_for_judge(), day=run.day, cutoff=run.cutoff_txt)
        pj1 = U.build_prompt("judge.md", "MAT", run, extra=add, vault=core.VAULT, root=U.ROOT)
        check("提示词（开）：研判多一段谁来办，插在正文和材料之间，正文不变", pj1.replace(add, "") == pj0 and "owner" in add and "查资料" in add and "发消息" in add)
        check("提示词（开）：占位符 {day} 都填了，示例里的花括号没被动", "{day}" not in add and '{"kind":"发消息"' in add)
        check("提示词（开）：写明发布上线、钱、承诺、账号、删除不许发消息", all(w in add for w in ("上线发布", "钱", "承诺", "账号", "删除")) and "不要写发消息" in add)
        check("提示词（开）：edit 的研判规则多一段谁来办，原有的一字不动", J.rules_for_edit().startswith(base) and "办：AI" in J.rules_for_edit()[len(base):])
        check("提示词（开）：给 edit 的精简结果里 AI、对方办的条目带「办：AI」「办：对方」，本人办的不写",
              "办：AI" in J.one_line({"id": "C1", "stage": "还剩", "conclusion": "", "remaining": "x", "confidence": "高", "owner": "AI"})
              and "办：" not in J.one_line({"id": "C1", "stage": "还剩", "conclusion": "", "remaining": "x", "confidence": "高", "owner": "本人"})
              and "办：对方" in J.one_line({"id": "C1", "stage": "等对方", "conclusion": "", "remaining": "x", "confidence": "高", "owner": "对方"}))
    check("提示词（关）：没有 owner 的研判，给 edit 的一行和以前一字不差", J.one_line({"id": "C1", "stage": "还剩", "conclusion": "", "remaining": "x", "confidence": "高"}) == "- C1｜还剩｜x")
    for fn in ("judge_agent.md", "edit_judge_agent.md"):
        p = U.build_prompt(fn, "M", run)
        check(f"提示词文件 {fn} 单独用不会漏到别的步骤（别的步骤的提示词里没有它的内容）", fn.startswith("judge") or "办：AI" in p)
    mark = "能让 AI 办掉的先办好"
    for fn in sorted(os.listdir(os.path.join(J.HERE, "prompts"))):
        if fn.endswith(".md") and fn not in ("judge_agent.md",):
            check(f"别的提示词 {fn} 里没有谁来办的补充段", mark not in U.build_prompt(fn, "M", run), fn)


# ---------------------------------------------------------------- 四、挂接、落账本、list / done / fail
def ed_fixture():
    base = {"headline": "h", "threads": [{"id": "T1", "title": "阿梅约见", "time": "09:30", "place": "", "who": "阿梅", "summary": "s", "result": "r", "anchor": "09:30", "steps": [], "level": "main", "ids": ["a1"]}],
            "decisions": [], "questions": [], "people": [], "misc": []}
    todo = lambda text, **kw: dict({"text": text, "thread": "T1", "who": "本人", "when": "", "kind": "待办", "src": "微信", "quote": "", "ids": ["a1"], "show": True, "fold_reason": "", "ledger_id": ""}, **kw)
    base["todos"] = [todo("回阿梅约见"), todo("给吴洋转钱", kind="承诺"), todo("给小周发微信问进展", who="小周"), todo("等方来试用", kind="等对方", who="方来")]
    base["ledger"] = [{"ledger_id": "L1", "text": "王姐留饭", "who": "本人", "status": "waiting", "change": "unchanged", "note": "", "show": True},
                      {"ledger_id": "L2", "text": "小周部署中转", "who": "小周", "status": "waiting", "change": "unchanged", "note": "", "show": True}]
    return E.norm_edit(base)


def jitem(iid, kind_of, text, owner, action=None, stage="还剩", owner_decides=False, **kw):
    r = dict(id=iid, kind_of=kind_of, text=text, stage=stage, conclusion="", remaining="x", verdict="建议接受", confidence="高", same_as="", owner=owner)
    if action:
        r["advice"] = {"do": A.describe(action), "why": "因为", "basis": [], **({"owner_decides": True} if owner_decides else {})}
        r["advice"]["ai_action"] = action
    r.update(kw)
    return r


SEND = {"kind": "发消息", "to": "小周", "channel": "微信", "when": "2026-10-23", "message": "进展怎么样了", "skip_if": "已联系"}
DRAFT = {"kind": "起草", "what": "回复阿梅约见的消息", "for_whom": "阿梅", "brief": "随和"}
PREP = {"kind": "准备", "what": "付款前核对单"}
RESEARCH = {"kind": "查资料", "question": "小周的中转部署到哪了", "scope": "近 7 天微信"}


def doc_fixture(**over):
    items = [jitem("C0", "todo", "回阿梅约见", "AI", DRAFT), jitem("C1", "todo", "给吴洋转钱", "AI", PREP, owner_decides=True),
             jitem("C2", "todo", "给小周发微信问进展", "AI", SEND), jitem("C3", "todo", "等方来试用", "对方", stage="等对方"),
             jitem("L1", "ledger", "王姐留饭", "无", stage="该关", keep="关掉", keep_why="做完了"),
             jitem("L2", "ledger", "小周部署中转", "AI", RESEARCH, keep="继续挂", keep_why="在等")]
    doc = {"day": DAY, "mode": "night", "cutoff": None, "src_hash": "h", "items": items, "skipped": [], "failed_packs": [], "stats": {}, "usage": {}}
    doc.update(over)
    return doc


MAP = {"todos": {"0": 0, "1": 1, "2": 2, "3": 3}}


def t_attach_land():
    ed, doc = ed_fixture(), doc_fixture()
    notes = J.attach(ed, doc, MAP, DAY)
    rows = {r["id"]: r for r in ed.get("agent", [])}
    check("挂接：owner=AI 且有 ai_action 的事项进 05b 顶层 agent（C0 起草、C1 准备、C2 发消息、L2 查资料）", sorted(rows) == ["C0", "C1", "C2", "L2"] and notes["agent"] == ["C0", "C1", "C2", "L2"], str(sorted(rows)))
    check("挂接：每行带做法、要不要本人定、研判编号和 judge（网页的同意按钮和阶段徽标用）", rows["C1"]["owner_decides"] is True and rows["C0"]["action"]["kind"] == "起草" and rows["C2"]["judge"]["owner"] == "AI" and rows["L2"]["ledger_id"] == "L2"
          and rows["C0"]["who"] == "本人" and rows["C2"]["who"] == "小周")
    check("挂接：待办上的 judge 字段带 owner（owner=对方 的也是）", ed["todos"][3]["judge"]["owner"] == "对方" and ed["todos"][0]["judge"]["owner"] == "AI")
    with flags(agent_todo=True):
        back = E.norm_edit(json.loads(json.dumps(ed)))
    check("挂接：开着时 agent 能过 norm_edit 的往返（保存 05b 再读回来还在）", [r["id"] for r in back["agent"]] == ["C0", "C1", "C2", "L2"] and back["agent"][0]["action"] == DRAFT)
    with flags():
        check("挂接：关着时 norm_edit 不带 agent（05b 是开着时出的也一样，关着读回来和没有时一样）", "agent" not in E.norm_edit(json.loads(json.dumps(ed))))
    ed_plain, doc_plain = ed_fixture(), doc_fixture()
    for r in doc_plain["items"]:
        r.pop("owner")
    J.attach(ed_plain, doc_plain, MAP, DAY)
    check("挂接：研判没有 owner（开关关着时的样子）= 05b 没有 agent 键，和以前一样", "agent" not in ed_plain and "agent" not in E.norm_edit(json.loads(json.dumps(ed_plain))))
    d2 = doc_fixture()
    d2["items"].append(jitem("C4", "todo", "给小周发微信问进展（另一个说法）", "AI", SEND, same_as="L2"))
    ed2 = ed_fixture()
    ed2["todos"].append(dict(ed2["todos"][2], text="另一个说法"))
    J.attach(ed2, d2, {"todos": dict(MAP["todos"], **{"4": 4})}, DAY)
    check("挂接：候选和账本里的事是同一件事（同 X）且都归 AI，只留账本那条", "C4" not in [r["id"] for r in ed2["agent"]] and "L2" in [r["id"] for r in ed2["agent"]])

    # land：落进账本
    reset_ledger([led_item("L1", "王姐留饭", status="waiting"), led_item("L2", "小周部署中转", who="小周", status="waiting")])
    led0 = L.load()
    new, ch = A.land(led0, ed["agent"], DAY, "night")
    by = {x["id"]: x for x in new["items"]}
    check("落账本：不改传进来的账本（纯函数）", json.dumps(led0, sort_keys=True) == json.dumps(L.load(), sort_keys=True))
    check("落账本：已有账本条目（L2）直接挂：owner=AI、kind、action 带建议的模型、judge_id；history 记一笔", by["L2"]["owner"] == "AI" and by["L2"]["kind"] == "查资料" and by["L2"]["action"]["model"] == "haiku"
          and by["L2"]["judge_id"] == "L2" and by["L2"]["history"][-1]["mode"] == "agent" and "研判交给 AI" in by["L2"]["history"][-1]["note"], str(by["L2"]))
    created = [x for x in new["items"] if x["id"] not in ("L1", "L2")]
    check("落账本：候选待办（C0、C1）没有账本条目就新建，owner=AI、做法和模型对（起草简单 haiku；涉及钱的准备 sonnet）、owner_decides 带上",
          sorted(x["text"] for x in created) == ["回阿梅约见", "给吴洋转钱"] and {x["judge_id"]: x["action"]["model"] for x in created} == {"C0": "haiku", "C1": "sonnet"}
          and [x for x in created if x["judge_id"] == "C1"][0]["owner_decides"] is True and all(x["owner"] == "AI" and x["thread"] == "AI 代办" and x["status"] == "open" for x in created))
    check("落账本：对外的（发消息）不落，等本人点同意", not any((x.get("action") or {}).get("kind") == "发消息" for x in new["items"]) and not any("小周发微信" in x["text"] for x in new["items"]))
    check("落账本：变更列表每条一个 agent 操作（3 条）", [c["op"] for c in ch] == ["agent"] * 3 and {c["id"] for c in ch} >= {"L2"}, str(ch))
    new2, ch2 = A.land(new, ed["agent"], DAY, "night")
    check("落账本：重复落（同一轮重发、下一轮又研判到）不再变：没有新条目、没有变更", ch2 == [] and len(new2["items"]) == len(new["items"]))
    check("落账本：AI 代办的条目不进 open_items（不是本人的待办），进 scheduled_items 当背景，写着 AI 在办", "L2" not in [x["id"] for x in L.open_items(new, DAY)]
          and "L2" in [x["id"] for x in L.scheduled_items(new, DAY)] and "AI 在办（查资料）" in L.scheduled_text(L.scheduled_items(new, DAY)))
    check("落账本：不对外的 AI 代办不会被 dispatch 当成到期的发消息交出去（hand_over 跳过）", [x["id"] for x in L.due_actions(new, DAY)].count("L2") == 1)
    # 提醒：脚本自己办
    rem = {"id": "C9", "kind_of": "todo", "text": "10-26 告诉方仁泽升 20x", "who": "本人", "ledger_id": "", "action": {"kind": "提醒", "when": "2026-10-26", "text": "该告诉方仁泽了"}, "owner_decides": True}
    n3, c3 = A.land(new, [rem], DAY, "night")
    r3 = [x for x in n3["items"] if x["text"] == "10-26 告诉方仁泽升 20x"][0]
    check("落账本：提醒由脚本自己办：写 remind_on、prepared，不交给 AI（没有 owner）", r3["remind_on"] == "2026-10-26" and r3["prepared"]["kind"] == "提醒" and "owner" not in r3
          and "已设提醒" in r3["prepared"]["summary"] and r3["id"] not in [x["id"] for x in A.pending_direct(n3)] and r3["id"] not in [x["id"] for x in L.open_items(n3, DAY)])
    # 综合（edit）把待办的文字改写了：agent 行（研判读的是改写之前的成稿）和放出的待办文字对不上，也要挂在同一条账本条目上，不另建一条重复的
    reset_ledger([])
    ed2 = {"threads": [{"id": "T1", "title": "小店下单页改版"}],
           "todos": [{"text": "周五（推算 10-23）前自己拍好新商品图并补齐。", "who": "本人", "show": True, "thread": "T1", "ledger_id": "", "judge": {"id": "C0"}}],
           "ledger": [{"text": "周五（推算 10-23）前自己拍好新商品图并补齐。", "who": "本人", "change": "new", "show": True, "note": "电脑线 10:20 本人说「这个我自己去拍」"}],
           "agent": [{"id": "C0", "kind_of": "todo", "text": "周五之前自己拍好新商品图并补齐（周五推算为 10-23，原文只说「周五」）。", "who": "本人", "ledger_id": "",
                      "action": {"kind": "提醒", "when": "2026-10-22", "text": "周五前拍好新商品图"}, "owner_decides": False}]}
    la, lch = L.plan_update(L.load(), ed2, DAY, "night")
    linked = A.link_rows(ed2, lch)
    check("落账本：agent 行按研判编号连到放出的待办建的账本条目（link_rows 补 ledger_id），不改传进来的行",
          len(la["items"]) == 1 and linked[0]["ledger_id"] == la["items"][0]["id"] and ed2["agent"][0]["ledger_id"] == "", str(linked))
    lb, _ = A.land(la, linked, DAY, "night")
    check("落账本：综合改写了待办文字，连过之后提醒挂在同一条上，账本里仍只有一条（不再「一件事两条」）",
          len(lb["items"]) == 1 and lb["items"][0]["remind_on"] == "2026-10-22" and lb["items"][0]["prepared"]["kind"] == "提醒", str(lb["items"]))
    lc2, _ = A.land(la, ed2["agent"], DAY, "night")
    check("落账本：没连的老办法在文字对不上时确实会建出第二条（说明上面这条测试有意义）", len(lc2["items"]) == 2)
    # 出处里写着账本编号（10-31 加：10-30 待办出处写了「账本 L20261030-05」，文字相似 0.47，研判又建了 L20261030-13）
    reset_ledger([])
    base, _ = L.plan_update(L.load(), {"todos": [], "ledger": [{"text": "给食品群写说明文档：怎么让 Claude Code 接入小程序做修改", "who": "本人", "change": "new", "show": True}]}, DAY, "noon")
    lid = base["items"][0]["id"]
    ed3 = {"todos": [{"text": "写一份文档，说明怎么让工具接入对方的小程序来改后台；表格也要后续上传", "who": "本人", "ledger_id": "", "src": f"微信群 11:48；账本 {lid}（AI 起草中）", "judge": {"id": "C9"}}],
           "agent": [{"id": "C9", "kind_of": "todo", "text": "写一份文档，说明怎么让工具接入对方的小程序来改后台；表格也要后续上传", "who": "本人", "ledger_id": "",
                      "action": {"kind": "起草", "what": "说明文档"}, "owner_decides": False}]}
    linked3 = A.link_rows(ed3, [])
    ld, _ = A.land(base, linked3, DAY, "night")
    check("落账本：待办出处里写着账本编号，link_rows 按编号连上，不另建一条", linked3[0]["ledger_id"] == lid and len(ld["items"]) == 1 and ld["items"][0].get("owner") == "AI", str(ld["items"]))
    le, _ = A.land(base, ed3["agent"], DAY, "night")
    check("落账本：不按出处里的编号连，这种文字对不上的确实会建第二条（说明上面这条测试有意义）", len(le["items"]) == 2)
    # 已办过 / 失败太多 的不再交
    done = copy.deepcopy(new)
    next(x for x in done["items"] if x["id"] == "L2").pop("owner")
    next(x for x in done["items"] if x["id"] == "L2")["prepared"] = {"kind": "查资料", "summary": "s", "file": "", "at": "2026-10-19T10:00:00"}
    _, c4 = A.land(done, [r for r in ed["agent"] if r["id"] == "L2"], DAY, "night")
    check("落账本：同一类已经办过（有 prepared）不再交", c4 == [])
    fail2 = copy.deepcopy(new)
    x2 = next(x for x in fail2["items"] if x["id"] == "L2")
    x2.pop("owner")
    x2["agent_fails"] = A.MAX_FAILS
    _, c5 = A.land(fail2, [r for r in ed["agent"] if r["id"] == "L2"], DAY, "night")
    check("落账本：同一件事失败 MAX_FAILS 次以后研判再交也不接", c5 == [])
    closed = copy.deepcopy(led0)
    next(x for x in closed["items"] if x["id"] == "L2")["status"] = "done"
    _, c6 = A.land(closed, [r for r in ed["agent"] if r["id"] == "L2"], DAY, "night")
    check("落账本：已经关了的条目不再交", c6 == [])


def run_cli(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            rc = A.main(list(argv))
        except SystemExit as e:
            rc = e.code
    return rc, buf.getvalue()


def t_cli():
    core.need_disk = lambda: None
    ed = ed_fixture()
    J.attach(ed, doc_fixture(), MAP, DAY)
    reset_ledger([led_item("L1", "王姐留饭", status="waiting"), led_item("L2", "小周部署中转", who="小周", status="waiting")])
    new, _ = A.land(L.load(), ed["agent"], DAY, "night")
    L.save(new)
    os.makedirs(os.path.join(ROOT, DAY), exist_ok=True)
    json.dump(dict(ed, _meta={"day": DAY}), open(os.path.join(ROOT, DAY, "05b_综合.json"), "w", encoding="utf-8"), ensure_ascii=False)
    af = os.path.join(TMP, "ans-cli.jsonl")
    open(af, "w").close()
    LN.ANSWERS_FILE = af
    rc, out = run_cli("list", "--day", DAY)
    check("list：列出 AI 该做的不对外事项（编号、做法、建议的模型、办完的命令），三条", rc == 0 and out.count("建议 ") == 3 and "建议 haiku 子智能体" in out and "建议 sonnet 子智能体" in out and "agent_todo.py done L2" in out and "fail L2" in out, out)
    check("list：涉及钱的准备标明只准备、不动手", "只准备，不动手" in out)
    check("list：对外的、在等本人同意的单列（发消息给小周），写明 AI 不会自己发", "二、对外的、在等本人同意：1 条" in out and "给小周发微信：进展怎么样了" in out and "AI 不会自己发" in out, out)
    rc, js = run_cli("list", "--day", DAY, "--json")
    doc = json.loads(js)
    check("list --json：pending 三条、awaiting 一条，pending 每条有 id、text、kind、args、model、owner_decides", len(doc["pending"]) == 3 and len(doc["awaiting"]) == 1
          and {"id", "text", "kind", "args", "model", "owner_decides"} <= set(doc["pending"][0]) and doc["awaiting"][0]["id"] == "C2", js[:300])
    open(af, "w").write(json.dumps({"day": DAY, "time": "2026-10-19 14:00", "message_id": "web-1", "source": "web", "kind": "tag", "tag": "同意建议", "ledger_id": "",
                                    "text": "【网页标签】本人在网页上对待办「给小周发微信问进展」的建议「x」点了「同意」", "advice": {"do": "x", "verdict": "建议接受", "judge_id": "C2"}}, ensure_ascii=False) + "\n")
    check("list：本人已经点了同意（网页）的，不再列在「等同意」里", json.loads(run_cli("list", "--day", DAY, "--json")[1])["awaiting"] == [])
    open(af, "w").close()

    f1 = os.path.join(TMP, "res1.md")
    open(f1, "w", encoding="utf-8").write("# 小周中转部署\n- 10-19 已上线\n")
    rc, out = run_cli("done", "L2", "--file", f1, "--summary", "小周的中转 10-19 已上线")
    x = {i["id"]: i for i in L.load()["items"]}["L2"]
    check("done：结果挂到条目上（prepared：kind、summary、file、at），结果文件复制到 理解/_agent_todo/<编号>.md", rc == 0 and x["prepared"]["kind"] == "查资料" and x["prepared"]["summary"] == "小周的中转 10-19 已上线"
          and x["prepared"]["file"] == os.path.join(ROOT, "_agent_todo", "L2.md") and open(x["prepared"]["file"], encoding="utf-8").read().startswith("# 小周中转部署") and x["prepared"]["at"], str(x))
    check("done：history 记一笔；查资料办完这件事就了结（status=done、closed），不再是 AI 的待办", x["history"][-1]["mode"] == "agent" and "AI 办好了（查资料）" in x["history"][-1]["note"] and x["status"] == "done" and x["closed"] and "owner" not in x)
    check("done：办完的不再出现在 list 里", "L2" not in [p["id"] for p in json.loads(run_cli("list", "--day", DAY, "--json")[1])["pending"]])
    led2 = L.load()
    y = next(i for i in led2["items"] if i["id"] == "L2")
    y["status"], y["owner_decides"] = "waiting", True
    y.pop("closed", None)
    L.save(led2)
    run_cli("done", "L2", "--file", f1, "--summary", "报价 1760")
    y = {i["id"]: i for i in L.load()["items"]}["L2"]
    check("done：涉及钱、承诺、账号的（owner_decides）查资料办完只挂结果，条目照旧挂着（付款还没办）", y["status"] == "waiting" and not y.get("closed") and y["prepared"]["summary"] == "报价 1760" and y["history"][-1]["change"] == "progress", str(y.get("status")))
    pend_ids = [p["id"] for p in json.loads(run_cli("list", "--day", DAY, "--json")[1])["pending"]]
    c0 = [i for i in pend_ids if i not in ("L2",)]
    f2 = os.path.join(TMP, "res2.md")
    open(f2, "w", encoding="utf-8").write("你好，刘总……")
    draft_id = [i["id"] for i in L.load()["items"] if i.get("judge_id") == "C0"][0]
    run_cli("done", draft_id, "--file", f2)
    xd = {i["id"]: i for i in L.load()["items"]}[draft_id]
    check("done：起草办完，本人还要审、要用：条目还给本人（owner 去掉）继续挂着，status 不变；没写 summary 用结果开头", "owner" not in xd and xd["status"] == "open" and xd["prepared"]["summary"].startswith("你好，刘总"))
    os.makedirs(A.agent_dir(), exist_ok=True)
    f_in = os.path.join(A.agent_dir(), f"{draft_id}.md")          # 结果直接写在交付目录里（10-28 这样写崩过：SameFileError）
    open(f_in, "w", encoding="utf-8").write("你好，刘总（二稿）")
    rc, _ = run_cli("done", draft_id, "--file", f_in, "--summary", "二稿")
    check("done：结果文件已经在 _agent_todo/<编号>.md 也能挂上，不报错", rc in (0, None) and {i["id"]: i for i in L.load()["items"]}[draft_id]["prepared"]["summary"] == "二稿", str(rc))
    rc, out = run_cli("done", "L999", "--file", f2)
    check("done：账本里没有这个编号 → 退出码非零并说明", rc not in (0, None) and "账本里没有" in str(rc), str(rc))
    rc, _ = run_cli("done", "L2", "--file", os.path.join(TMP, "不存在.md"))
    check("done：结果文件不在 → 报错", rc not in (0, None))
    c1 = [i["id"] for i in L.load()["items"] if i.get("judge_id") == "C1"][0]
    run_cli("fail", c1, "--note", "查不到价格")
    xf = {i["id"]: i for i in L.load()["items"]}[c1]
    check("fail：记 agent_fail、agent_fails=1，条目还给本人，history 记一笔", xf["agent_fail"]["note"] == "查不到价格" and xf["agent_fails"] == 1 and "owner" not in xf and "AI 没办成：查不到价格" in xf["history"][-1]["note"])
    check("fail：没办成的不再出现在 list 里", c1 not in [p["id"] for p in json.loads(run_cli("list", "--day", DAY, "--json")[1])["pending"]])
    bd = A.board(L.load(), [], DAY)
    check("板：办好的、没办成的在板上（只留没报告过的）：已备好 2 条（小周、阿梅的草稿）、没办成 1 条", sorted(r["state"] for r in bd) == ["已备好", "已备好", "没办成"], str([(r["state"], r["text"]) for r in bd]))
    A.mark_reported(L.load(), [r["ledger_id"] for r in bd], DAY, "night")
    led = L.load()
    A.mark_reported(led, [r["ledger_id"] for r in bd], DAY, "night")
    check("板：记上已报告后，下一次不再写", A.board(led, [], DAY) == [] and len(A.board(led, [], DAY, only_new=False)) == 3)
    import copy as _cp
    expired = _cp.deepcopy(led)
    for item in expired["items"]:
        for field in ("prepared", "agent_fail"):
            if item.get(field):
                item[field]["at"] = DAY + "T12:00:00"
    check("板：太久以前办好的不留（超过 BOARD_DAYS 天）", A.board(expired, [], "2026-11-30", only_new=False) == [])
    led2 = _cp.deepcopy(led)
    for x in led2["items"]:
        if x.get("prepared"):
            x["status"] = "dropped"
            x["prepared"].pop("reported", None)
    check("板：本人已说不做了（dropped）的，备好的东西不再报（10-20 数据库密码那条）", not [r for r in A.board(led2, [], DAY) if r["state"] == "已备好"])
    from skel import publish as P
    check("板：没有做法类别时写「已备好：」「AI 在办：」，不留空括号", P.ai_line({"state": "已备好", "kind": "", "summary": "核对清单"}, 40) == "已备好：核对清单"
          and P.ai_line({"state": "在办", "kind": "", "text": "查一下"}, 40) == "AI 在办：查一下")
    check("板：提醒落账本后隔天再报，只写一遍「已设提醒：」，不叠成「已备好（提醒）：已设提醒：…」",
          P.ai_line({"state": "已备好", "kind": "提醒", "summary": "已设提醒：10-22 提醒你「周五前拍好商品图」"}, 60) == "已设提醒：10-22 提醒你「周五前拍好商品图」"
          and P.ai_line({"state": "已设提醒", "kind": "提醒", "summary": "10-22 提醒你：周五前拍好商品图"}, 60) == "已设提醒：10-22 提醒你：周五前拍好商品图")


# ---------------------------------------------------------------- 五、对外的：learn 排待办、dispatch 按 kind 写、serve 快路径
def write_judged(items):
    """理解/<DAY>/05a_研判.json：learn 靠 judge_id 回来读 advice.ai_action。"""
    os.makedirs(os.path.join(ROOT, DAY), exist_ok=True)
    json.dump({"items": items}, open(os.path.join(ROOT, DAY, "05a_研判.json"), "w", encoding="utf-8"), ensure_ascii=False)


def web_vote(mid, tag, judge_id, text, verdict="建议接受"):
    return {"day": DAY, "time": "2026-10-19 14:00", "message_id": mid, "source": "web", "kind": "tag", "tag": tag, "ledger_id": "", "applied": True,
            "text": f"【网页标签】本人在网页上对待办「{text}」的建议「x」点了「{tag[:2]}」", "advice": {"do": "x", "verdict": verdict, "judge_id": judge_id}}


def t_out_path():
    it = {"do": "周五发条微信问小周"}
    new = LN.ai_task(it, {"ai_action": SEND}, DAY)
    check("learn：同意了的「发消息」排成 owner=AI 的待办：kind=发消息、文字写渠道、action 带 channel、到期日是 when",
          new == {"text": "给小周发微信消息：周五发条微信问小周", "owner": "AI", "kind": "发消息", "remind_on": "2026-10-23",
                  "action": {"to": "小周", "when": "2026-10-23", "message": "进展怎么样了", "skip_if": "已联系", "channel": "微信"}}, str(new))
    old = LN.ai_task(it, {"ai_action": dict(SEND, kind="微信跟进")}, DAY)
    check("learn：旧的微信跟进和以前一字不差（kind、任务文字、action 没有 channel 键）",
          old == {"text": "给小周发微信跟进：周五发条微信问小周", "owner": "AI", "kind": "微信跟进", "remind_on": "2026-10-23",
                  "action": {"to": "小周", "when": "2026-10-23", "message": "进展怎么样了", "skip_if": "已联系"}}, str(old))
    mail = LN.ai_task(it, {"ai_action": dict(SEND, channel="邮件")}, DAY)
    check("learn：别的渠道（邮件）渠道写进任务文字和 action", mail["text"] == "给小周发邮件消息：周五发条微信问小周" and mail["action"]["channel"] == "邮件")
    check("learn：不对外的（查资料、起草、准备、提醒）不走这里，不排任务", all(LN.ai_task(it, {"ai_action": a}, DAY) is None for a in (DRAFT, PREP, RESEARCH, {"kind": "提醒", "when": "2026-10-26", "text": "x"})))
    check("learn：owner_decides 的不排（advice 里或条目里）", LN.ai_task(it, {"ai_action": SEND, "owner_decides": True}, DAY) is None and LN.ai_task(dict(it, owner_decides=True), {"ai_action": SEND}, DAY) is None)
    sat = dict(text="周六给某人发微信问问进展", owner="AI", kind="发消息", remind_on="2026-10-17", action={"to": "某人", "message": "您好", "channel": "微信"}, source="web-1", date="2026-10-15")
    got = LN.apply_tasks([sat, dict(sat, text="下周要给另一个人发邮件说明情况", action={"to": "某人", "message": "您好", "channel": "邮件"})], dry=True)
    check("learn：apply_tasks：微信发消息落在周六挪到下周一，邮件不挪；channel 带进账本 action", [g["remind_on"] for g in got] == ["2026-10-19", "2026-10-17"] and got[0]["action"]["channel"] == "微信"
          and got[0]["action"]["kind"] == "发消息", json.dumps(got, ensure_ascii=False))
    got_old = LN.apply_tasks([dict(sat, kind="微信跟进", action={"to": "某人", "message": "您好"})], dry=True)
    check("learn：apply_tasks：旧的微信跟进 action 没有 channel 键，和以前一样", "channel" not in got_old[0]["action"] and got_old[0]["action"]["kind"] == "微信跟进")

    # 快路径的本体：run_votes 只处理纯表态
    write_judged([{"id": "C2", "advice": {"do": "周五让 AI 发条微信问小周", "ai_action": SEND}}, {"id": "C1", "advice": {"do": "今晚转给吴洋", "owner_decides": True, "ai_action": PREP}}])
    reset_ledger([])
    af = os.path.join(TMP, "ans-out.jsonl")
    votes = [web_vote("web-a", "同意建议", "C2", "给小周发微信问进展"), web_vote("web-b", "同意建议", "C1", "给吴洋转钱"), web_vote("web-c", "不同意建议", "C0", "回阿梅约见", "先等"),
             {"day": DAY, "time": "2026-10-19 14:05", "message_id": "om_x", "text": "1 同意。小周那个我自己问",
              "advice_items": [{"n": 1, "text": "给小周发微信问进展", "do": "x", "verdict": "建议接受", "judge_id": "C2", "ledger_id": "", "owner_decides": False}]}]
    open(af, "w", encoding="utf-8").write("".join(json.dumps(v, ensure_ascii=False) + "\n" for v in votes))
    LN.ANSWERS_FILE = af
    with flags():
        lock = os.path.join(LN.LEARN_DIR, ".lock")
        with LN.learn_lock():
            pass
        check("learn：开关关着 learn_lock 什么也不做，不留锁文件", not os.path.exists(lock))
    with flags(agent_todo=True):
        dry = LN.run_votes(dry_run=True)
        check("run_votes（试运行）：只算不落盘：处理 3 条纯表态（有别的话的飞书回复留给正常的学反馈），排 1 条待办，账本没动", dry["votes"] == 3 and len(dry["tasks"]) == 1 and L.load()["items"] == [] and not os.path.exists(LN.DAY_FACTS), str(dry["votes"]))
        res = LN.run_votes()
        led = L.load()
        ai = [x for x in led["items"] if x.get("owner") == "AI"]
        check("run_votes：同意了的发消息 → 账本多一条 owner=AI、kind=发消息、渠道微信、到期日 10-23 的待办；同意涉及钱的（C1）和不同意的只记事实不排任务",
              res["votes"] == 3 and len(ai) == 1 and ai[0]["kind"] == "发消息" and ai[0]["action"]["channel"] == "微信" and ai[0]["remind_on"] == "2026-10-23" and ai[0]["action"]["to"] == "小周", str(led["items"]))
        facts = [json.loads(x) for x in open(LN.DAY_FACTS, encoding="utf-8")]
        check("run_votes：每条表态存一条当天事实（3 条）", len(facts) == 3)
        check("run_votes：学过的记进 learned.jsonl，再跑没有要处理的（None），不重复排", LN.run_votes() is None and len([x for x in L.load()["items"] if x.get("owner") == "AI"]) == 1)
        check("run_votes：AI 代办开着，学反馈过程上了文件锁（理解/_learn/.lock）", os.path.exists(lock))
        pend_new, _, pend_votes = LN.pending_all()
        check("run_votes：有别的话的飞书回复（om_x）还在待学里，表态没被吃掉", [a["message_id"] for a in pend_new] == ["om_x"] and [a["message_id"] for a, _ in pend_votes] == ["om_x"])
        out = A.fast_send(dry=True)
        # 上面排的那条发消息 remind_on 是 2026-10-23：到了那天（及以后）它就到期、会被交出去，测试按真实日期算该交哪些（10-23 当天跑挂过一次）
        # 夜里（dispatch.QUIET 之前）和「下午」的不到点也不交（10-25 02:40 跑测试挂过一次），同样按真实时刻算
        from skel import dispatch as DSP
        due = [ai[0]["id"]] if time.strftime("%Y-%m-%d") >= ai[0]["remind_on"] and DSP.due_now(ai[0], dt.datetime.now()) else []
        check("fast-send（试运行）：返回 {votes、tasks、relays、actions}，表态都学过了是 0，只交到期的", {k: out[k] for k in ("votes", "tasks", "relays")} == {"votes": 0, "tasks": 0, "relays": []}
              and [a["id"] for a in out["actions"]] == due, str(out))

    # dispatch：按 kind 写
    legacy = {"id": "L9", "text": "给小周发微信跟进", "since": "2026-10-15", "remind_on": "2026-10-19", "action": {"kind": "微信跟进", "to": "小周", "when": "下午", "message": "进展怎么样了", "skip_if": "已联系"}}
    txt_old = D.action_text(legacy)
    check("dispatch：旧的微信跟进写法不变（做法：微信跟进，没有「渠道」）", "做法：微信跟进；对象：小周；时间：2026-10-19 下午" in txt_old and "渠道" not in txt_old and "草稿：进展怎么样了" in txt_old and "不用发的情况：已联系" in txt_old, txt_old)
    new_item = dict(legacy, action=dict(legacy["action"], kind="发消息", channel="微信"))
    check("dispatch：发消息写「做法：发消息；对象；渠道：微信」", "做法：发消息；对象：小周；渠道：微信；时间" in D.action_text(new_item))
    # hand_over：不对外的不交会话；别的渠道只飞书发草稿
    sent, fei = [], []
    old_sc, old_fs, old_q = D.send_claude, D.feishu, D.QUIET
    D.send_claude = lambda target, msg: (sent.append((target, msg)) or (True, "ok"))
    D.feishu = lambda msg, key: fei.append((msg, key))
    D.QUIET = (0, 0)
    try:
        today = time.strftime("%Y-%m-%d")
        base = {"since": "2026-10-15", "status": "open", "owner": "AI", "remind_on": today, "history": []}
        reset_ledger([dict(base, id="Z1", text="给小周发微信", action={"kind": "发消息", "to": "小周", "channel": "微信", "when": "", "message": "到了吗", "skip_if": ""}),
                      dict(base, id="Z2", text="起草回复阿梅", action={"kind": "起草", "what": "回复", "for_whom": "刘"}),
                      dict(base, id="Z3", text="给老陈发邮件", action={"kind": "发消息", "to": "老陈", "channel": "邮件", "when": "", "message": "你好", "skip_if": ""}),
                      dict(base, id="Z4", text="给蒋凤兰发微信跟进", action={"kind": "微信跟进", "to": "蒋凤兰", "when": "", "message": "您好", "skip_if": ""})])
        out = D.hand_over()
        led = {x["id"]: x for x in L.load()["items"]}
        check("hand_over：微信的发消息和旧的微信跟进交给整理会话（2 条）", sorted(o["id"] for o in out if o["note"].startswith("交给")) == ["Z1", "Z4"] and len(sent) == 2, str(out))
        check("hand_over：不对外的（起草）不交会话，也没有 dispatch 记录，留给 agent_todo.py list", "Z2" not in [o["id"] for o in out] and not led["Z2"]["history"] and led["Z2"]["status"] == "open")
        check("hand_over：渠道不是微信（邮件）没法自动发：草稿飞书发给本人、条目关掉", len(fei) == 1 and "老陈" in fei[0][0] and "你好" in fei[0][0] and led["Z3"]["status"] == "done", str(fei))
    finally:
        D.send_claude, D.feishu, D.QUIET = old_sc, old_fs, old_q

    # serve 快路径
    spawned = []
    S.spawn_fast_send = lambda: spawned.append(1)
    write_judged([{"id": "C2", "advice": {"do": "周五让 AI 发条微信问小周", "ai_action": SEND}}, {"id": "C1", "advice": {"do": "今晚转给吴洋", "owner_decides": True, "ai_action": PREP}},
                  {"id": "C5", "advice": {"do": "x", "ai_action": dict(SEND, kind="微信跟进")}}, {"id": "C6", "advice": {"do": "x", "ai_action": DRAFT}}])
    adv = lambda jid, v="建议接受": {"do": "x", "verdict": v, "judge_id": jid}
    old_quiet = A.QUIET
    try:
        A.QUIET = (0, 0)
        with flags(agent_todo=True):
            ok_send = S.maybe_fast_send(DAY, adv("C2"))
            check("快路径：对外发消息的建议点了同意 → 起后台进程", ok_send is True and len(spawned) == 1)
            check("快路径：旧的微信跟进也走快路径", S.maybe_fast_send(DAY, adv("C5")) is True and len(spawned) == 2)
            check("快路径：涉及钱的（owner_decides）、不对外的（起草）、判断是建议拒绝的、没有 judge_id 的、研判里找不到的都不起",
                  [S.maybe_fast_send(DAY, a) for a in (adv("C1"), adv("C6"), adv("C2", "建议拒绝"), {"do": "x", "verdict": "建议接受"}, adv("C99"))] == [False] * 5 and len(spawned) == 2)
            A.QUIET = (0, 24)
            check("快路径：00:00–08:00 这一段不起（留到早上 dispatch）", S.maybe_fast_send(DAY, adv("C2")) is False and len(spawned) == 2)
        A.QUIET = (0, 0)
        with flags():
            check("快路径：开关关着不起", S.maybe_fast_send(DAY, adv("C2")) is False and len(spawned) == 2)
        # 经 submit_tag：标签存下来之后才起；不同意不起
        reset_ledger([])
        body = lambda tag, jid: {"day": DAY, "tag": tag, "text": "给小周发微信问进展", "advice": {"do": "x", "verdict": "建议接受", "judge_id": jid}}
        with flags(agent_todo=True):
            n0 = len(spawned)
            S.submit_tag(body("同意建议", "C2"))
            check("submit_tag：开着时点「同意建议」（对外发消息）→ 标签存下、起一次后台进程", len(spawned) == n0 + 1)
            S.submit_tag(body("不同意建议", "C2"))
            S.submit_tag(body("同意建议", "C1"))
            check("submit_tag：不同意、同意涉及钱的建议 → 不起", len(spawned) == n0 + 1)
        with flags():
            S.submit_tag(body("同意建议", "C2"))
            check("submit_tag：开关关着，同意建议和以前一样，不起", len(spawned) == n0 + 1)
    finally:
        A.QUIET = old_quiet


# ---------------------------------------------------------------- 六、显示：飞书、知识库日页、网页
def ed_on():
    """带 agent 和 judge.owner 的 05b：2 条本人要做的、1 条 AI 起草、1 条 AI 准备（你来定）、1 条等你同意的发消息、1 条对方在办。"""
    ed, doc = ed_fixture(), doc_fixture()
    ed["todos"].append(dict(ed["todos"][0], text="周五前交材料", thread="T1"))
    ed["todos"].append(dict(ed["todos"][0], text="约张三吃饭", thread="T1"))
    doc["items"] += [jitem("C4", "todo", "周五前交材料", "本人", stage="还剩"), jitem("C5", "todo", "约张三吃饭", "本人", stage="还剩")]
    J.attach(ed, doc, {"todos": {"0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5}}, DAY)
    return ed


def strip_agent(ed):
    """去掉 agent 和 judge.owner（等于开关关着时研判给出的样子）。"""
    ed = copy.deepcopy(ed)
    ed.pop("agent", None)
    for t in ed["todos"]:
        (t.get("judge") or {}).pop("owner", None)
    return ed


def t_feishu_wiki():
    ed = ed_on()
    reset_ledger([])
    URL = "http://x/1"
    with flags(agent_todo=True):
        rep = {}
        md, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], report=rep, ledger=L.load())
    sec = md.split("**要你做的**")[1].split("**AI 替你办**")[0]
    check("飞书（开）：「要你做的」只剩本人要做的（交材料、约张三），AI 办的、对方在办的不在里面", "交材料" in sec and "约张三" in sec and "阿梅" not in sec and "小周" not in sec and "方来" not in sec and "吴洋" not in sec, md)
    check("飞书（开）：有「AI 替你办」「在等别人」两节，在要你做的后面", md.index("**要你做的**") < md.index("**AI 替你办**") < md.index("**在等别人**"))
    check("飞书（开）：等你同意的发消息写清发给谁、发什么，编号接在要你做的后面，回复「3 同意」就发", "3. 等你同意：给小周发微信「进展怎么样了」（10-23 发），回复「3 同意」就发，「3 不同意」就不发" in md, md)
    check("飞书（开）：AI 在办的不带编号，不写「起草：」两遍", "· AI 在办（起草）：回复阿梅约见的消息" in md and "起草：起草" not in md and "· AI 在办（准备）：付款前核对单" in md, md)
    check("飞书（开）：在等别人写对方是谁", "· " in md.split("**在等别人**")[1] and "方来" in md.split("**在等别人**")[1])
    ai = [x for x in rep["advice_items"] if x["judge_id"] == "C2"]
    check("飞书（开）：等你同意的登记进 advice_items（编号、judge_id、不是 owner_decides），回复「3 同意」learn 对得上", len(ai) == 1 and ai[0]["n"] == 3 and ai[0]["owner_decides"] is False, str(rep.get("advice_items")))
    check("飞书（开）：不超过 600 字预算", not rep["over_budget"], str(rep))
    # 「没有原话」的提示只数「要你做的」里的（10-20 拷贝：换密码那条归了 AI，提示仍说「待办第 1 条」，和飞书对不上）
    ed2 = copy.deepcopy(ed)
    for t in ed2["decisions"]:
        t["quote"] = "原话"
    for t in ed2["todos"]:
        t["quote"] = "" if (t.get("judge") or {}).get("owner") == "AI" else "原话"
    with flags(agent_todo=True):
        on = P.unquoted_shown({}, ed2)
    with flags(agent_todo=False):
        off = P.unquoted_shown({}, ed2)
    check("飞书（开）：归 AI 的待办没原话，不进「待办第 N 条没有原话」；关着照旧算", on == [] and len(off) >= 1, f"开 {on}；关 {off}")
    # 账本里已备好、没办成的
    led = {"version": 1, "items": [led_item("A1", "回阿梅约见", status="open", prepared={"kind": "起草", "summary": "草稿已备好，口气随和，留了见面时间让你填", "file": "", "at": "2026-10-19T20:00:00"}),
                                    led_item("A2", "查小周进展", status="open", agent_fail={"note": "微信里查不到", "at": "2026-10-19T20:00:00"}, agent_fails=1)]}
    with flags(agent_todo=True):
        rep2 = {}
        md2, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], report=rep2, ledger=led)
    check("飞书（开）：账本里已备好、没办成的各写一行，记进 agent_reported（发布成功后记上已报告，下次不重复）", "· 已备好（起草）：草稿已备好，口气随和，留了见面时间让你填" in md2 and "· AI 没办成：查小周进展（微信里查不到）" in md2 and sorted(rep2["agent_reported"]) == ["A1", "A2"], md2)
    check("飞书（开）：等你同意的排在已备好、没办成前面", md2.index("等你同意") < md2.index("已备好（起草）") < md2.index("AI 没办成"))
    # 关
    with flags():
        rep_off = {}
        md_off, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], report=rep_off, ledger=led)
        md_plain, _ = P.feishu_markdown_edit(DAY, "night", None, strip_agent(ed), URL, [])
    check("飞书（关）：有 agent、judge.owner 也和没有时逐字一样（AI 办的仍在要你做的里），没有「AI 替你办」；只有标了 [等对方] 的挪到「在等别人」（2026-12-06，不看 AI 代办开关）",
          md_off == md_plain and "AI 替你办" not in md_off and "agent_reported" not in rep_off and "方来" in md_off.split("**在等别人**")[1]
          and "方来" not in md_off.split("**要你做的**")[1].split("**在等别人**")[0] and "阿梅" in md_off.split("**要你做的**")[1].split("**在等别人**")[0], md_off)
    # 知识库日页
    with flags(agent_todo=True):
        lines = P.wiki_agent_lines(DAY, ed, led)
    txt = "\n".join(lines)
    check("知识库日页（开）：有「## AI 替你办」「## 在等别人」；等你同意写明点同意才发；已备好写全摘要；没办成写原因",
          "## AI 替你办" in txt and "## 在等别人" in txt and "等你同意" in txt and "AI 不会自己发" in txt and "草稿已备好，口气随和，留了见面时间让你填" in txt and "微信里查不到" in txt and "起草：起草" not in txt, txt)
    with flags():
        off_txt = "\n".join(P.wiki_agent_lines(DAY, ed, led))
        check("知识库日页（关）：没有「AI 替你办」；只有标了 [等对方] 的在「## 在等别人」里", "## AI 替你办" not in off_txt and "## 在等别人" in off_txt and "方来" in off_txt and "阿梅" not in off_txt, off_txt)
    with flags(agent_todo=True):
        body_on = P.wiki_body_edit(DAY, "night", None, {"threads": [], "events": []}, ed, "x.html", ledger=led)
    with flags():
        body_off = P.wiki_body_edit(DAY, "night", None, {"threads": [], "events": []}, ed, "x.html", ledger=led)
        body_plain = P.wiki_body_edit(DAY, "night", None, {"threads": [], "events": []}, strip_agent(ed), "x.html")
    check("知识库日页：开着多出两节；关着和没有 agent 时逐字一样", "## AI 替你办" in body_on and body_off == body_plain and "AI 替你办" not in body_off)


def t_web():
    ed = ed_on()
    from tl import skel_narr as SN
    res = {"story": "", "core": [], "hours": {}, "links": [], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [], "edit": ed}
    with flags(agent_todo=True):
        on = SN._finish(DAY, copy.deepcopy(res), [], {}, "x", "", {})
    with flags():
        off = SN._finish(DAY, copy.deepcopy(res), [], {}, "x", "", {})
        off_plain = SN._finish(DAY, dict(copy.deepcopy(res), edit=strip_agent(ed)), [], {}, "x", "", {})
    check("事件文件（开）：extra.agent 是研判交给 AI 的事项（4 条），网页靠它分组", [r["id"] for r in on["extra"].get("agent", [])] == ["C0", "C1", "C2", "L2"] and on["extra"]["shown"]["todos"][0]["judge"]["owner"] == "AI")
    check("事件文件（关）：键和没有 owner 时一样（agent 是唯一新增的键，关着不出）", set(off["extra"]) == set(off_plain["extra"]) and set(off) == set(off_plain))
    check("事件文件（关）：没有 agent 键", "agent" not in off["extra"] and "agent" not in off_plain["extra"])
    ev = on["extra"]
    data = {"version": 1, "day": DAY, "phone": "main", "generated": DAY + "T12:00:00", "events": [], "links": [], "headline": "测试", "story": "", "core": [], "hours": {},
            "threads": ev["threads"], "shown": ev["shown"], "folded": ev["folded"], "agent": ev["agent"], "ledger": ev["ledger"], "skel": {}, "people": [], "misc": []}
    data_off = {k: v for k, v in data.items() if k != "agent"}
    check("网页数据：_slim_data 把 agent 带进页面（不被当成多余的键去掉）", view._slim_data(data).get("agent") == ev["agent"] and "agent" not in view._slim_data(data_off))
    its = pageitems.items_from(data)
    th = [i["thread"] for i in its]
    check("pageitems（开）：本人的待办在各件事下面，AI 替你办在后，在等别人在最后；编号连续", th.index("AI 替你办") > max(i for i, t in enumerate(th) if t == "阿梅约见") and th.index("在等别人") > th.index("AI 替你办") and [i["n"] for i in its] == list(range(1, len(its) + 1)), str([(i["n"], i["thread"], i["text"][:8]) for i in its]))
    check("pageitems（开）：AI 替你办 4 条、在等别人 1 条，本人的待办里没有 AI 办的", th.count("AI 替你办") == 4 and th.count("在等别人") == 1 and "回阿梅约见" not in [i["text"] for i in its if i["thread"] == "阿梅约见"])
    its_off = pageitems.items_from(data_off)
    check("pageitems（没有 agent 键）：AI 办的待办仍在各件事下面，没有 AI 替你办 / 在等别人，和以前一样", "AI 替你办" not in [i["thread"] for i in its_off] and "回阿梅约见" in [i["text"] for i in its_off])

    # 状态徽标
    os.makedirs(os.path.join(ROOT, "_agent_todo"), exist_ok=True)
    f_in = os.path.join(ROOT, "_agent_todo", "S1.md")
    open(f_in, "w", encoding="utf-8").write("你好刘总，" + "详细内容" * 20)
    f_out = os.path.join(TMP, "outside.md")
    open(f_out, "w", encoding="utf-8").write("不该被读到")
    ls = lambda **kw: ST.ledger_state(dict({"id": "S1", "text": "x", "status": "open", "history": []}, **kw), "2026-10-19")
    st1 = ls(owner="AI", action={"kind": "起草"}, remind_on="")
    check("状态：AI 马上办的（起草）→「AI 在办」、tone=sched", st1["label"] == "AI 在办" and st1["tone"] == "sched" and "agent_text" not in st1, str(st1))
    st2 = ls(prepared={"kind": "起草", "summary": "草稿已备好", "file": f_in, "at": "2026-10-19T20:00:00"})
    check("状态：AI 办好的（本人还要审）→「AI 已备好」、note=一句摘要、agent_text=结果全文（只读 理解/_agent_todo/ 里的）", st2["label"] == "AI 已备好" and st2["note"] == "草稿已备好" and st2["agent_text"].startswith("你好刘总"), str(st2))
    st3 = ls(status="done", prepared={"kind": "查资料", "summary": "已查清", "file": f_in, "at": "2026-10-19T20:00:00"}, closed="2026-10-19")
    check("状态：查资料办完了（done）→「AI 已备好」、tone=done", st3["label"] == "AI 已备好" and st3["tone"] == "done")
    st4 = ls(prepared={"kind": "起草", "summary": "s", "file": f_out, "at": "2026-10-19T20:00:00"})
    check("状态：结果文件不在 理解/_agent_todo/ 里的不读（防路径乱指）", st4["agent_text"] == "")
    st5 = ls(agent_fail={"note": "微信里查不到", "at": "2026-10-19T20:00:00"}, agent_fails=1)
    check("状态：没办成 →「AI 没办成」、note=原因", st5["label"] == "AI 没办成" and st5["note"] == "微信里查不到" and st5["tone"] == "wait")
    st6 = ls(prepared={"kind": "提醒", "summary": "已设提醒", "file": "", "at": "2026-10-19T20:00:00"}, remind_on="2026-10-26")
    check("状态：提醒（脚本设好提醒日）走「再提醒」，不算 AI 已备好", st6["label"] == "10-26 再提醒" and "agent_text" not in st6, str(st6))
    st7 = ls(owner="AI", remind_on="2026-10-23", action={"kind": "微信跟进", "to": "小周"})
    check("状态：旧的 AI 微信跟进仍是「AI 去办（10-23）」，没有 agent_text", st7["label"] == "AI 去办（10-23）" and "agent_text" not in st7)
    check("状态：没有任何 AI 代办字段的条目徽标和以前一样（open 没安排 → 无徽标；done → 已办）", ls() is None and ls(status="done", closed="2026-10-19")["label"] == "已办" and "agent_text" not in ls(status="done", closed="2026-10-19"))
    check("状态：AI 全文读取上限已放宽到 20000 字", ST.AGENT_TEXT_MAX == 20000, str(ST.AGENT_TEXT_MAX))
    mk_fb = ls(status="open", owner="AI", action={"kind": "查资料"})
    check("状态：AI 查资料中 → AI 在办", mk_fb["label"] == "AI 在办")

    # 页面脚本：语法 + 真跑一遍
    h_on, h_off = view.render_day(data, None, None), view.render_day(data_off, None, None)
    pay = lambda h: re.search(r'<script type="application/json" id="payload">(.*?)</script>', h, re.S).group(1)
    check("网页（没有 agent 键）：页面数据里没有 agent", '"agent"' not in pay(h_off) and '"agent"' in pay(h_on))
    check("网页：CSS 和脚本里有 AI 替你办 / 在等别人的函数和样式", all(x in h_on for x in (".jb-ai{", ".jb-send{", ".aitx", ".aitx-btn", "ai-reader", "function openAiReader", "function mdToHtml", "window.dpOverlayOpen", "function aiHtml", "function waitHtml", "function aiDetail", "function aiGroup")))
    if shutil.which("node"):
        for tag, h in (("on", h_on), ("off", h_off)):
            ok = True
            for k, m in enumerate(re.finditer(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", h, re.S)):
                fp = os.path.join(TMP, f"chk-{tag}-{k}.js")
                open(fp, "w", encoding="utf-8").write(m.group(1))
                ok = ok and subprocess.run(["node", "--check", fp], capture_output=True).returncode == 0
            check(f"网页脚本语法（node --check，{tag}）", ok)
        run_js = run_page
        r_on = run_js(h_on)
        t_on = (r_on.get("out") or {}).get("s-todo", "")
        check("网页脚本真跑（开）：没有抛错（除假 DOM 缺的少数东西外）", not [e for e in r_on.get("errs", []) if "is not a function" not in e], str(r_on.get("errs")))
        i_ai, i_wait = t_on.find("AI 替你办"), t_on.find("在等别人")
        check("网页脚本真跑（开）：「AI 替你办」「在等别人」两块有，在各件事的卡片后面", 0 < i_ai < i_wait and t_on.find("阿梅约见") < i_ai, t_on[:300])
        ai_blk = t_on[i_ai:i_wait]
        check("网页脚本真跑（开）：AI 替你办 4 张卡：起草、准备、查资料、发消息；发消息写清发给谁、发什么、点「同意建议」才发；不对外的没有同意按钮",
              all(x in ai_blk for x in ("起草</span>", "准备</span>", "查资料</span>", "发消息</span>", "要发给 <b>小周</b>", "进展怎么样了", "点「同意建议」才会发，AI 不会自己发", "AI 来起草：回复阿梅约见的消息", "AI 来查：小周的中转部署到哪了", "AI 来备：付款前核对单"))
              and ai_blk.count("同意建议") >= 1, ai_blk[:600])
        check("网页脚本真跑（开）：各件事下面不再重复列 AI 办的待办", t_on[:i_ai].count("回阿梅约见") <= 1 and "交材料" in t_on[:i_ai] and "给小周发微信问进展" not in t_on[:i_ai], t_on[:200])
        check("网页脚本真跑（开）：在等别人那块有方来的那条", "等方来试用" in t_on[i_wait:] and "jb-wait" in t_on[i_wait:])
        r_off = run_js(h_off)
        t_off = (r_off.get("out") or {}).get("s-todo", "")
        check("网页脚本真跑（没有 agent 键）：没有「AI 替你办」，AI 办的待办仍在各件事下面；只有标了 [等对方] 的归「在等别人」（2026-12-06）",
              "AI 替你办" not in t_off and "回阿梅约见" in t_off and "在等别人" in t_off and "等方来试用" in t_off[t_off.find("在等别人"):] and "等方来试用" not in t_off[:t_off.find("在等别人")], t_off[:300])
    else:
        print("（没有 node，跳过页面脚本真跑）")


HARNESS = r"""// 用最简的假 DOM 把页面脚本真跑一遍，取出各块的 innerHTML。用法：node harness.js 页面.html [状态接口返回的 JSON 文件]
const fs = require("fs"), vm = require("vm");
const html = fs.readFileSync(process.argv[2], "utf8");
const status = process.argv[3] ? JSON.parse(fs.readFileSync(process.argv[3], "utf8")) : null;
const payload = (html.match(/<script type="application\/json" id="payload">([\s\S]*?)<\/script>/) || [])[1] || "{}";
const scripts = [...html.matchAll(/<script(?![^>]*application\/json)[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const els = {};
function mkEl(id) {
  const store = { innerHTML: "", textContent: "", id, style: new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => undefined), set: (t, k, v) => { t[k] = v; return true; } }), dataset: {}, children: [], value: "", className: "" };
  const cl = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  return new Proxy(store, {
    get(t, k) {
      if (k in t) return t[k];
      if (k === "classList") return cl;
      if (k === "textContent" && id === "payload") return payload;
      if (k === "querySelector") return () => null;
      if (k === "querySelectorAll") return () => [];
      if (k === "getAttribute") return () => null;
      if (k === "getBoundingClientRect") return () => ({ top: 0, left: 0, width: 0, height: 0 });
      if (typeof k === "symbol") return undefined;
      return (...a) => undefined;
    },
    set(t, k, v) { t[k] = v; return true; },
  });
}
const get = id => (els[id] = els[id] || mkEl(id));
const document = {
  getElementById: id => id === "payload" ? { textContent: payload } : get(id),
  querySelector: () => null, querySelectorAll: () => [], createElement: () => mkEl("_new"),
  addEventListener() {}, body: mkEl("body"), documentElement: mkEl("html"), readyState: "complete", title: "",
};
const ls = {}; const localStorage = { getItem: k => (k in ls ? ls[k] : null), setItem: (k, v) => { ls[k] = String(v); }, removeItem: k => { delete ls[k]; } };
const fetched = [];
const fetchStub = url => { fetched.push(String(url)); return Promise.resolve({ ok: true, json: () => Promise.resolve(status && String(url).includes("/api/status") ? status : {}), text: () => Promise.resolve("") }); };
const win = { addEventListener() {}, innerWidth: 400, innerHeight: 800, scrollTo() {}, matchMedia: () => ({ matches: false, addListener() {}, addEventListener() {} }), location: { protocol: "http:", hash: "", search: "", href: "http://x/", origin: "http://x" }, history: { replaceState() {} }, requestAnimationFrame: f => 0, getSelection: () => ({ toString: () => "" }) };
const ctx = { document, localStorage, fetch: fetchStub, window: win, location: win.location, history: win.history, navigator: { userAgent: "x", clipboard: {} }, console: { log() {}, error() {}, warn() {} },
  setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {}, requestAnimationFrame: () => 0, matchMedia: win.matchMedia, getComputedStyle: () => ({}),
  IntersectionObserver: function () { this.observe = () => {}; }, ResizeObserver: function () { this.observe = () => {}; }, MutationObserver: function () { this.observe = () => {}; }, Image: function () {}, URLSearchParams, Map, Set, JSON, Math, Date, Array, Object, String, Number, RegExp, Promise, encodeURIComponent, decodeURIComponent, parseInt, parseFloat, isNaN, Error };
Object.assign(ctx, win); ctx.window = ctx; ctx.self = ctx; ctx.globalThis = ctx;
vm.createContext(ctx);
const errs = [];
for (const s of scripts) { try { vm.runInContext(s, ctx, { timeout: 5000 }); } catch (e) { errs.push(String(e && e.stack || e).split("\n").slice(0, 6).join(" | ")); } }
setTimeout(() => {
  const out = {}; for (const k of Object.keys(els)) if (els[k].innerHTML) out[k] = els[k].innerHTML;
  console.log(JSON.stringify({ errs, out, fetched }));
}, 50);
"""


def run_page(html, status=None):
    """用 node + 一个最简的假 DOM 把页面脚本真跑一遍，返回 {errs, out: {元素 id: innerHTML}, fetched}。"""
    hp, fp = os.path.join(TMP, "harness.js"), os.path.join(TMP, f"page-{time.time_ns()}.html")
    open(hp, "w", encoding="utf-8").write(HARNESS)
    open(fp, "w", encoding="utf-8").write(html)
    r = subprocess.run(["node", hp, fp], capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"errs": [r.stderr[-300:] or r.stdout[-300:]], "out": {}, "fetched": []}


def main():
    for name, fn in (("开关", t_switch), ("硬规则", t_hard_rules), ("提示词", t_prompts), ("挂接和落账本", t_attach_land), ("list、done、fail", t_cli), ("对外的", t_out_path), ("飞书和日页", t_feishu_wiki), ("网页", t_web)):
        print(f"--- {name}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{name}：没有异常", False, f"{type(e).__name__}: {e}")
    print()
    if FAILS:
        print(f"{len(FAILS)} 项失败：{FAILS}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
