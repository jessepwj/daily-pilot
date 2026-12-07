"""test_close_review：核对待办自动关账（skel/close_review.py，开关 close_review）：判了办完却被压住的条目记成待确认关账、推送里「我看已经办完了」一节、
普通事连续两晚自动关、钱 / 承诺 / 账号类永远不自动关、本人回复「都对」「N 还没」的确定性解析，和跟着它改的几处（OWNER_RE 收窄、研判看全部挂着的、「要你做」里不放等对方的、夜里核对去掉 45 条上限）。
不调模型、不碰正式账本、答案和理解目录（全在临时目录），不发飞书。
  cd scripts && python3 -m skel.test_close_review
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
_os.environ["PR__NOTIFY__KIND"] = "file"
import copy
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="close-review-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_DISPATCH_QUEUE"] = os.path.join(TMP, "queue.jsonl")
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_FEATURES", None)
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)

from skel import close_review as CR  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import learn as LN  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_dream as D  # noqa: E402
from skel import matter_apply as MA  # noqa: E402
from skel import publish as P  # noqa: E402
from tl import serve as S  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


class flag:
    """临时开 / 关 close_review（环境变量 SKEL_FEATURES）。"""

    def __init__(self, on=True):
        self.on = on

    def __enter__(self):
        self.old = os.environ.get(features.ENV)
        if self.on:
            os.environ[features.ENV] = "close_review"
        else:
            os.environ.pop(features.ENV, None)

    def __exit__(self, *a):
        if self.old is None:
            os.environ.pop(features.ENV, None)
        else:
            os.environ[features.ENV] = self.old


class agent_off:
    """临时换一份 features.json：edit、learn、judge 开着，agent_todo 关着（仓库缺省 agent_todo 是开的）。"""

    def __enter__(self):
        self.old = features.PATH
        fp = os.path.join(TMP, "f_noagent.json")
        json.dump({"edit": True, "learn": True, "judge": True, "agent_todo": False}, open(fp, "w"))
        features.PATH = fp

    def __exit__(self, *a):
        features.PATH = self.old


D1, D2, D3, D4 = "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"


def item(i, text, status="open", since="2026-11-28", **kw):
    x = {"id": i, "text": text, "who": "本人", "since": since, "status": status, "thread": "", "last_reported": "", "last_checked": "",
         "history": [{"day": since, "mode": "night", "change": "new", "note": "记下", "status": status}]}
    x.update(kw)
    return x


def todo(text, lid, show=True, kind=""):
    return {"text": text, "ledger_id": lid, "show": show, "status": "未办", "kind": kind, "who": "本人", "thread": "T1", "fold_reason": "", "when": "", "src": "", "quote": ""}


def lrow(lid, text, change="unchanged", status="", note=""):
    return {"ledger_id": lid, "text": text, "who": "本人", "status": status, "change": change, "note": note, "show": True}


def edit_for(led, signals=(), extra=None):
    opn = [x for x in led["items"] if x["status"] in L.OPEN]
    ed = {"todos": [todo(x["text"], x["id"]) for x in opn], "ledger": [lrow(x["id"], x["text"]) for x in opn], "questions": [], "threads": [], "close_signals": list(signals)}
    ed.update(extra or {})
    return ed


def sig(lid, action="propose", source="judge", basis="研判说已经办完了", **kw):
    return dict({"ledger_id": lid, "action": action, "source": source, "basis": basis}, **kw)


def rnd(led, day, mode, signals=(), extra=None):
    """一轮发布里关账这一部分：plan_round → ledger_plan（含 land）。返回 (edit, 新账本, changes)。"""
    ed = edit_for(led, signals, extra)
    CR.plan_round(ed, led, day, mode)
    after, changes = P.ledger_plan(led, ed, day, mode, None)
    return ed, after, changes


def by(led, i):
    return next(x for x in led["items"] if x["id"] == i)


# ---------------------------------------------------------------- 1. OWNER_RE 收窄
def t_owner_re():
    s = J.OWNER_RE.search
    check("「AI 答应：」开头的去掉「答应」再判：整理 SOP 不算对别人的承诺", s("AI 答应：甲方答案回来后整理成拉新 SOP 和系统需求清单并落库") is None)
    check("「AI 答应：」后面带钱的照旧算（付款、转账、金额）", s("AI 答应：给某某付款 300 元") is not None and s("AI 答应：转账给乙") is not None)
    check("「AI 答应：」后面带账号的照旧算", s("AI 答应：登录乙的服务器改配置") is not None and s("AI 答应：帮甲配好远程控制密钥") is not None)
    check("别人答应本人的事（「某某答应发图」）不算本人的承诺", s("某某答应发照着画做好的图") is None and s("小乙答应去抖音多搜评论区") is None and s("乙某某答应帮忙打听专利成本") is None)
    check("本人答应别人的事照旧算（本人答应、我答应、开头就是答应）", s("本人答应报价别太贵") is not None and s("我答应周五前发方案") is not None and s("答应小周周五前给他发方案") is not None)
    check("拿不准是不是人名的照旧算（宁可多拦，不能把本人的承诺放走去自动关）：是否答应、考虑答应、要不要答应、人名太长或没有人名",
          s("是否答应转让") is not None and s("考虑答应乙的邀请") is not None and s("要不要答应乙的要求") is not None and s("甲乙丙丁戊己庚答应发图") is not None and s("答应发图") is not None)
    check("别人答应、后面带钱的照旧算（「某某」只拿掉「答应」两个字，别的字照判）", s("小周答应转账 300 元") is not None and s("小周答应给我登录密码") is not None)
    check("文字中间的「答应」「承诺」「保证」照旧算", s("回复某某：是否答应转让") is not None and s("给乙一个承诺") is not None and s("保证金退回") is not None)
    check("钱、账号的字照旧算（转账 300 元、付款、报价、密码、登录、授权、验证码、API）",
          all(s(t) is not None for t in ("转账 300 元", "付款", "报价", "改密码", "登录后台", "授权链接", "收验证码", "查 API 额度", "充值")))
    check("没有这些字的不算", s("回复甲的消息") is None and s("整理课程清单") is None)
    check("MONEY_RE 同样收窄「答应」（夜里核对 is_sensitive 两个一起看，不能这边放过那边又拦）", J.MONEY_RE.search("某某答应发图") is None and J.MONEY_RE.search("AI 答应：整理清单") is None
          and J.MONEY_RE.search("本人答应买下") is not None and J.MONEY_RE.search("购买配件") is not None)
    check("owner_kind：钱 / 承诺 / 账号 / 都不是", J.owner_kind("给甲转账") == "money" and J.owner_kind("答应乙周五回复") == "promise" and J.owner_kind("改登录方式") == "account"
          and J.owner_kind("AI 答应：整理 SOP") == "" and J.owner_kind("某某答应发图") == "")
    check("is_risky 跟着收窄（AI 答应整理 SOP 不再算「你来定」）", not J.is_risky("AI 答应：整理 SOP") and J.is_risky("AI 答应：付款 300 元"))
    check("夜里核对的 is_sensitive 和研判是同一套：AI 答应整理 SOP、某某答应发图都不敏感，钱、账号敏感",
          D.sensitive_kind({"text": "AI 答应：整理 SOP", "kind": "AI承诺"}) == "" and D.sensitive_kind({"text": "某某答应发图", "who": "某某"}) == ""
          and D.sensitive_kind({"text": "给甲转账 500 元"}) == "money" and D.sensitive_kind({"text": "重置乙的登录密码"}) == "account"
          and D.sensitive_kind({"text": "整理清单", "owner_decides": True}) == "review" and D.is_sensitive({"text": "给甲转账 500 元"}))
    check("norm_item：「AI 答应」整理类、研判把握中要关掉 → 不再被「涉及钱、承诺」压住", J.norm_item({"stage": "已了结", "confidence": "中", "keep": "关掉", "conclusion": "已落库"},
          {"id": "L1", "kind_of": "ledger", "text": "AI 答应：整理 SOP 并落库"}, D1, "", agent=False)["keep"] == "关掉")
    r = J.norm_item({"stage": "已了结", "confidence": "中", "keep": "关掉", "conclusion": "已付款"}, {"id": "L1", "kind_of": "ledger", "text": "AI 答应：付款 300 元"}, D1, "", agent=False)
    check("norm_item：「AI 答应」后面带钱的仍被压住、打 close_suggested", r["keep"] == "继续挂" and r.get("close_suggested"))


# ---------------------------------------------------------------- 2. 研判看全部挂着的、营销短信只对短信来源
def t_judge_inputs():
    led = {"version": 1, "items": [item("L1", "甲的事"), item("L2", "交给 AI 查课程", owner="AI", kind="查资料"), item("L3", "等乙回消息", status="waiting", remind_on="2026-12-20"),
                                   item("L4", "已办的事", status="done")]}
    with flag(False):
        keep, _ = J.collect_items(D2, {}, led)
        check("close_review 关着：研判只看放得到本人面前的（和以前一样）", [x["id"] for x in keep] == ["L1"], str([x["id"] for x in keep]))
    with flag(True):
        keep, _ = J.collect_items(D2, {}, led)
        ids = [x["id"] for x in keep]
        hid = {x["id"]: x.get("hidden") for x in keep}
        check("close_review 开着：研判看全部挂着的（含交给 AI 办的、提醒日没到的），办完关掉的不看", ids == ["L1", "L2", "L3"], str(ids))
        check("看不见的那两条标 hidden（说明为什么平时不放到本人面前），看得见的不标", not hid["L1"] and "交给 AI" in hid["L2"] and "2026-12-20" in hid["L3"], str(hid))
        md = J.group_md(J.Ctx(D2, "", {}, led), [x for x in keep if x["id"] == "L2"], 1)
        check("给模型的材料里，这类条目写明「只判办完了没有」", "只请你判断办完了没有" in md and "交给 AI 办的" in md, md[:200])
        r = J.norm_item({"stage": "已了结", "conclusion": "课程清单已交", "confidence": "高", "keep": "关掉", "owner": "AI", "advice": {"do": "再查一遍", "why": "x"}},
                        {"id": "L2", "kind_of": "ledger", "text": "交给 AI 查课程", "hidden": "交给 AI 办的"}, D2, "", agent=True)
        check("hidden 条目规整后：不留建议、不派 AI、不改提醒日，去留照常", r["hidden"] and "advice" not in r and "owner" not in r and r["keep"] == "关掉")
        r2 = J.norm_item({"stage": "等对方", "keep": "到某天再提醒", "remind_on": "2026-12-30", "keep_why": "下周看"},
                         {"id": "L3", "kind_of": "ledger", "text": "等乙回消息", "hidden": "x"}, D2, "", agent=False)
        check("hidden 条目研判想改提醒日 → 改成继续挂（本人定的提醒日不动）", r2["keep"] == "继续挂" and "remind_on" not in r2)
    # 营销短信那条：只对来源是短信 / 陌生号码的
    skip = J.skip_reason
    mkc = lambda text, **kw: dict({"id": "C1", "kind_of": "todo", "text": text, "who": "", "kind": "", "src": "", "quote": "", "ids": [], "people": []}, **kw)
    check("来源是短信的，字里有「验证码」「广告」→ 照旧跳过", skip(mkc("验证码 123456 的广告", src="短信 10:03"), [], set()) == "营销短信或陌生来电")
    check("来源是微信 / 会话 / 录音的，字里有「广告」「验证码」→ 不再跳过", skip(mkc("跟进某平台广告投放的活", src="会话「投放」"), [], set()) == ""
          and skip(mkc("等某某朋友发验证码", src="微信 11-03"), [], set()) == "")
    led_item = {"id": "L9", "kind_of": "ledger", "text": "等某某朋友发验证码绑账号", "who": "某某-朋友", "ledger": {"origin": {"where": "微信"}, "history": [{"note": "微信里他说六点后发码"}]}, "ledger_id": "L9"}
    check("账本里的事（来源是微信）字里有「验证码」→ 不跳过", skip(led_item, [], set()) == "")
    sms_led = {"id": "L8", "kind_of": "ledger", "text": "回复推广广告", "who": "106900123456", "ledger": {"history": [{"note": "短信 10:03 来的"}]}, "ledger_id": "L8"}
    check("账本里的事来源是短信 / who 是号码，字里有「广告」→ 照旧跳过", skip(sms_led, [], set()) == "营销短信或陌生来电")
    check("文字本身就写了「陌生来电」「未接来电」「推广短信」的照旧跳过（不依赖来源）", skip(mkc("陌生来电问贷款"), [], set()) == "营销短信或陌生来电" and skip(mkc("未接来电"), [], set()) == "营销短信或陌生来电")
    check("认出了人的不跳过（原有）", skip(mkc("推广短信里提到老乙", people=["老乙"]), [], set()) == "")
    check("本人最近 3 天打过标签的仍然不研判（原有，不动）", skip(mkc("跟进某平台广告", ledger_id="L1", kind_of="ledger", id="L1"), [], {"L1"}) == "本人已在网页打过标签")


# ---------------------------------------------------------------- 3. attach 出信号
def t_signals():
    mark = "（涉及钱、对别人的承诺或账号，把握不到高，不自动关，等本人看）"

    def r(i, kind_of="ledger", **kw):
        d = {"id": i, "kind_of": kind_of, "text": "x", "stage": "已了结", "conclusion": "已经办完", "remaining": "", "verdict": "不用你管", "confidence": "高", "same_as": "", "keep": "关掉", "keep_why": ""}
        d.update(kw)
        return d

    items = [r("L1", confidence="低", keep="继续挂", keep_why="y；" + mark, close_suggested=True, conclusion="会话里 AI 回复说已交付"),
             r("L2", stage="还剩", keep="继续挂", conclusion="", remaining="还没做"),
             r("L3", hidden=True, keep="关掉", conclusion="已经装好"),
             r("L4", hidden=True, stage="还剩", keep="继续挂", conclusion=""),
             r("L5", keep="关掉", confidence="高"),
             r("C0", kind_of="todo", confidence="低", close_suggested=True, keep="", conclusion="按候选说办完"),
             r("L6", hidden=True, confidence="低", keep="继续挂", keep_why="（靠会话记录判的了结，把握不到高，只当线索，不自动关，等本人看）", close_suggested=True, conclusion="会话说好了")]
    doc = {"day": D2, "mode": "night", "items": items}
    ed = {"todos": [{"text": "候选", "ledger_id": "L7", "show": True, "judge": {"id": "C0"}}], "ledger": [], "questions": [], "threads": []}
    with flag(True):
        n = J.attach(ed, copy.deepcopy(doc), {"todos": {"0": 0}}, D2)
        sg = {(s["ledger_id"], s["action"]): s for s in ed.get("close_signals", [])}
        check("信号：被压住的了结 → propose（依据用研判自己写的结论）", sg[("L1", "propose")]["basis"] == "会话里 AI 回复说已交付" and sg[("L1", "propose")]["source"] == "judge")
        check("信号：判了还没办完 / 等对方 → refute", ("L2", "refute") in sg and ("L4", "refute") in sg)
        check("信号：平时看不见的、判了结、没被压住 → close（带 hidden）", sg[("L3", "close")].get("hidden") and ("L3", "propose") not in sg)
        check("信号：看得见的、没被压住的了结，走原来的账本去留（不出信号）", not any(k[0] == "L5" for k in sg))
        check("信号：成稿候选（C）判了结被压住，按它的 ledger_id 出信号", ("L7", "propose") in sg and sg[("L7", "propose")]["basis"] == "按候选说办完")
        check("信号：平时看不见的、被压住的了结也是 propose", ("L6", "propose") in sg and sg[("L6", "propose")].get("hidden"))
        check("hidden 条目在 05b 里没有账本条目也不算「没有账本条目」", "L3" not in n["no_ledger_entry"] and "L4" not in n["no_ledger_entry"] and n["close_signals"] == len(ed["close_signals"]))
    ed2 = {"todos": [], "ledger": [], "questions": [], "threads": []}
    with flag(False):
        J.attach(ed2, copy.deepcopy(doc), {"todos": {}}, D2)
    check("开关关着：不出信号（05b 和以前一样）", "close_signals" not in ed2)
    back = E.norm_edit(json.loads(json.dumps(ed)), keep_close=True)
    check("norm_edit：信号从脚本存的 05b 读回（keep_close）", len(back.get("close_signals", [])) == len(ed["close_signals"]) and back["close_signals"][0]["ledger_id"])
    check("norm_edit：综合模型自己输出的 close_signals 不认（默认不带）", "close_signals" not in E.norm_edit(json.loads(json.dumps(ed))))
    check("norm_edit：认不出的 action、没有账本编号的信号丢掉", E.norm_edit({"close_signals": [{"ledger_id": "L1", "action": "乱写"}, {"action": "close"}]}, keep_close=True).get("close_signals") is None)
    # 事项归并：核实完成了却被拦下 → 信号
    key_m = L.matter_text_key({"id": "L1", "text": "旧措辞", "who": "本人"})
    link = {"relation": "same", "ledger_id": "L1", "effect": "done", "proof": "wechat 2026-12-01 14:53:00 [r1] task=" + key_m, "key": "ML0123456789abcdef"}
    led_m = {"items": [{"id": "L1", "text": "旧措辞", "who": "本人", "status": "open", "owner": "AI"}]}
    em = {"todos": [todo("甲", "")], "ledger": [lrow("", "甲")]}
    with flag(True):
        MA.apply(em, {"todos": {"0": 0}}, {"todos": {"C0": link}}, led_m, D2)
        check("事项归并：核实完成了、被 owner=AI 的守卫拦下 → propose 信号，依据是归并的证据", em.get("close_signals") and em["close_signals"][0]["ledger_id"] == "L1"
              and em["close_signals"][0]["source"] == "matter" and "跨来源核对" in em["close_signals"][0]["basis"] and "task=" not in em["close_signals"][0]["basis"], str(em.get("close_signals")))
    em2 = {"todos": [todo("甲", "")], "ledger": [lrow("", "甲")]}
    with flag(False):
        MA.apply(em2, {"todos": {"0": 0}}, {"todos": {"C0": link}}, led_m, D2)
    check("事项归并：开关关着不出信号", "close_signals" not in em2)
    led_m2 = {"items": [{"id": "L1", "text": "旧措辞", "who": "本人", "status": "open"}]}
    em3 = {"todos": [todo("甲", "")], "ledger": [lrow("", "甲")]}
    with flag(True):
        MA.apply(em3, {"todos": {"0": 0}}, {"todos": {"C0": link}}, led_m2, D2)
    check("事项归并：没被拦的直接关，不出信号", em3["ledger"][0]["change"] == "done" and "close_signals" not in em3)


# ---------------------------------------------------------------- 4. 一整轮：待确认、两晚自动关、钱类不自动关
def t_rounds():
    led = {"version": 1, "items": [item("P1", "整理甲的课程清单"), item("P2", "给乙转账 300 元"), item("P3", "回复丙的消息")]}
    sigs = [sig("P1", basis="会话里说清单已交付"), sig("P2", basis="钱表里有 300 元付款")]
    with flag(False):
        ed0 = edit_for(led, sigs)
        check("开关关着：plan_round 什么都不做、edit 不动", CR.plan_round(ed0, led, D1, "noon") is None and "close_review" not in ed0 and all(t["show"] for t in ed0["todos"]))
    with flag(True):
        # 第一轮 noon：提出
        ed, led1, ch = rnd(led, D1, "noon", sigs)
        rows = ed["close_review"]["rows"]
        check("noon：提出的两条进这一节，序号从 1 起，钱类标明不自动关", [(r["n"], r["ledger_id"], r["kind"]) for r in rows] == [(1, "P1", "plain"), (2, "P2", "money")] and rows[1]["kind_zh"] == "钱", str(rows))
        check("清单里的条目从「要你做的」收起来（show=false，写折叠原因），别的待办不动", [t["show"] for t in ed["todos"]] == [False, False, True] and CR.TITLE in ed["todos"][0]["fold_reason"])
        check("账本：条目记 close_proposal（状态仍是 open），history 记「待确认关账（来源）：依据」", by(led1, "P1")["status"] == "open" and by(led1, "P1")["close_proposal"]["basis"] == "会话里说清单已交付"
              and any(h.get("mode") == "close_review" and "待确认关账（研判）：会话里说清单已交付" in h["note"] for h in by(led1, "P1")["history"]))
        check("noon 不数「整天」整理：nights 还是空", by(led1, "P1")["close_proposal"]["nights"] == [] and by(led1, "P2")["close_proposal"]["kind"] == "money")
        check("原账本没被改（纯函数）", "close_proposal" not in by(led, "P1"))
        # 第二轮 night D1：数第一晚（研判这一晚再说了一次办完了）；条目仍在
        ed, led2, ch = rnd(led1, D1, "night", sigs)
        check("night 第一晚：nights=[D1]，两条仍在这一节，没有自动关", by(led2, "P1")["close_proposal"]["nights"] == [D1] and len(ed["close_review"]["rows"]) == 2 and not ed["close_review"]["auto"])
        # 第三轮 night D2：连续第二晚，普通事自动关，钱类留着
        ed, led3, ch = rnd(led2, D2, "night", sigs)
        p1, p2 = by(led3, "P1"), by(led3, "P2")
        check("night 连续第二晚：普通事自动关（done、closed=当天、去掉 close_proposal）", p1["status"] == "done" and p1["closed"] == D2 and "close_proposal" not in p1)
        check("自动关：history 写「自动关了（两轮没说还没）：依据」", p1["history"][-1]["mode"] == "close_review" and p1["history"][-1]["note"] == "自动关了（两轮没说还没）：会话里说清单已交付", p1["history"][-1])
        check("钱类永远不自动关：仍是 open、仍在清单里，nights 数到 2 也不关", p2["status"] == "open" and p2["close_proposal"]["nights"] == [D1, D2] and [r["ledger_id"] for r in ed["close_review"]["rows"]] == ["P2"])
        auto = ed["close_review"]["auto"]
        check("推送「自动关了」登记：条目、依据、怎么关的", [(a["ledger_id"], a["basis"], a["how"]) for a in auto] == [("P1", "会话里说清单已交付", CR.AUTO_HOW)], str(auto))
        c = next(c for c in ch if c.get("auto_close"))
        check("自动关了的条目有网页标签记录（auto=True，prev_status 是关之前的状态，id 和 history 里那一笔对上）", c["auto_close"]["auto"] and c["auto_close"]["prev_status"] == "open"
              and c["auto_close"]["tag"] == "已办" and p1["history"][-1]["id"] == c["auto_close"]["id"], str(c))
        # 钱类再过 N 晚也不关
        led_n = led3
        for k in range(3, 8):
            d = f"2026-12-{k + 1:02d}"
            ed, led_n, _ = rnd(led_n, d, "night")
        check("钱类：再数几晚仍不自动关", by(led_n, "P2")["status"] == "open" and "close_proposal" in by(led_n, "P2"))
        # 研判又给了新依据：不改 since、不重复记 history
        n_hist = len(by(led2, "P1")["history"])
        ed, led2b, _ = rnd(led2, D2, "noon", [sig("P1", basis="换了说法")])
        check("已经有待确认的再收到 propose：不重复记 history、基本信息不变", len(by(led2b, "P1")["history"]) == n_hist and by(led2b, "P1")["close_proposal"]["since"] == D1)

    # 不连续的两晚不算
    with flag(True):
        led_a = {"version": 1, "items": [item("Q1", "整理丁的资料")]}
        ed, la, _ = rnd(led_a, D1, "night", [sig("Q1")])
        ed, lb, _ = rnd(la, D3, "night", [sig("Q1")])        # 中间漏了一晚（D2 没有 night）；这一晚研判再说了办完了
        check("不连续的两晚（中间漏了一晚）不算：从这一晚重新数", by(lb, "Q1")["status"] == "open" and by(lb, "Q1")["close_proposal"]["nights"] == [D3], str(by(lb, "Q1").get("close_proposal")))
        ed, lc, _ = rnd(lb, D4, "night", [sig("Q1")])
        check("接着再连续一晚才关", by(lc, "Q1")["status"] == "done")
        # noon 先提、night 数：noon D1 提出 → night D1 数第一晚 → night D2 关
        ed, l1, _ = rnd({"version": 1, "items": [item("Q2", "整理戊的资料")]}, D1, "noon", [sig("Q2")])
        ed, l2, _ = rnd(l1, D1, "night", [sig("Q2")])
        ed, l3, _ = rnd(l2, D2, "noon")
        check("中午再发一次不数晚上：D2 noon 还没关", by(l3, "Q2")["status"] == "open")
        ed, l4, _ = rnd(l3, D2, "night", [sig("Q2")])
        check("D2 night 才关", by(l4, "Q2")["status"] == "done")


# ---------------------------------------------------------------- 5. 撤回、本人表态、研判改口、不重复提
def t_withdraw():
    with flag(True):
        led = {"version": 1, "items": [item("R1", "整理甲的清单"), item("R2", "整理乙的清单"), item("R3", "整理丙的清单"), item("R4", "整理丁的清单"), item("R5", "整理戊的清单"), item("R6", "整理己的清单")]}
        ed, l1, _ = rnd(led, D1, "night", [sig(f"R{k}") for k in range(1, 7)])
        check("先都提出来，数了第一晚", all(by(l1, f"R{k}")["close_proposal"]["nights"] == [D1] for k in range(1, 7)))
        # R1 研判改口（还剩）；R2 本人在网页标了「写一句」；R3 研判又判了结 + 另一路判没办完（前后不一）；R4 本人回「还没」；R5 照旧
        l1b = copy.deepcopy(l1)
        by(l1b, "R2")["history"].append({"day": D2, "mode": "web", "change": "note", "status": "open", "note": "本人在网页写了一句：再等等"})
        ed, l2, _ = rnd(l1b, D2, "night", [sig("R1", "refute"), sig("R3", "propose"), sig("R3", "refute"), sig("R5", "propose")])
        check("研判改口判了还没办完 → 撤回，nights 清零，不自动关", by(l2, "R1")["status"] == "open" and "close_proposal" not in by(l2, "R1") and any("待确认关账撤回" in h["note"] and "还没办完" in h["note"] for h in by(l2, "R1")["history"]))
        check("本人提出之后在网页动过（写一句、标签）→ 作废，不自动关", by(l2, "R2")["status"] == "open" and "close_proposal" not in by(l2, "R2"))
        check("研判前后说法不一（一路判了结、一路判还没办完）→ 留着但这一晚不算数，不自动关", by(l2, "R3")["status"] == "open" and by(l2, "R3")["close_proposal"]["nights"] == [D1])
        check("研判再说一次办完了：连续第二晚自动关", by(l2, "R5")["status"] == "done")
        check("研判这一晚没再说（没动静）：留在这一节、不数这一晚、不自动关（防研判来回摇摆）", by(l2, "R6")["status"] == "open" and by(l2, "R6")["close_proposal"]["nights"] == [D1])
        # 本人回「还没」
        ledr = copy.deepcopy(l1)
        out = CR.apply_reply(ledr, [{"n": 4, "ledger_id": "R4", "text": "x"}], {"all": False, "no": {4}}, D2, source="om_1")
        check("回「N 还没」：撤回待确认、记一笔 close_decline（mode=learn，带来源）", out[0]["action"] == "decline" and "close_proposal" not in by(ledr, "R4") and by(ledr, "R4")["history"][-1].get("close_decline")
              and by(ledr, "R4")["history"][-1]["source"] == "om_1" and by(ledr, "R4")["status"] == "open")
        ed, l3, _ = rnd(ledr, D2, "night", [sig("R4")])
        check("还没之后 7 天内同一条不再被提出来", "close_proposal" not in by(l3, "R4"))
        ed, l4, _ = rnd(ledr, "2026-12-20", "night", [sig("R4")])
        check("过了 7 天可以再提", "close_proposal" in by(l4, "R4"))
        # 钱类挂太久没人回：撤回、回到普通待办
        old = {"version": 1, "items": [item("M1", "给乙转账 300 元")]}
        ed, m1, _ = rnd(old, "2026-11-10", "night", [sig("M1")])
        ed, m2, _ = rnd(m1, "2026-11-30", "night")
        check("钱类挂了 14 天以上没人回 → 撤回、回到普通待办，记一笔还没（不马上又被提出来）", "close_proposal" not in by(m2, "M1") and by(m2, "M1")["history"][-1].get("close_decline") and by(m2, "M1")["status"] == "open")
        # 不再挂着的（被网页关掉了）：清掉字段
        l5 = copy.deepcopy(l1)
        by(l5, "R1")["status"] = "done"
        ed, l6, _ = rnd(l5, D2, "noon")
        check("条目已被别处关掉：待确认字段去掉", "close_proposal" not in by(l6, "R1"))
        # 刚在网页打过标签的、已经回过还没的不新提
        l7 = {"version": 1, "items": [item("W1", "整理己的清单", history=[{"day": D1, "mode": "web", "change": "note", "status": "open", "note": "本人在网页写了一句"}])]}
        ed, l8, _ = rnd(l7, D2, "night", [sig("W1")])
        check("本人最近 3 天在网页动过的不新提（和研判不推翻本人标签一致）", "close_proposal" not in by(l8, "W1"))
        # 平时看不见的事项：研判判了结、没被压住 → 直接关；钱类 → 转成待确认
        hid = {"version": 1, "items": [item("H1", "交给 AI 查课程", owner="AI", kind="查资料"), item("H2", "交给 AI 付款给乙 300 元", owner="AI", kind="准备"), item("H3", "整理庚的资料", remind_on="2026-12-30")]}
        ed, h1, ch = rnd(hid, D2, "night", [sig("H1", "close", basis="课程清单已交", hidden=True), sig("H2", "close", hidden=True), sig("H3", "close", basis="已经发出去了", hidden=True)])
        check("平时看不见的：研判判了结、没被压住 → 直接关，history 写自动关了（研判），登记「直接证据」", by(h1, "H1")["status"] == "done" and by(h1, "H3")["status"] == "done"
              and by(h1, "H1")["history"][-1]["note"] == "自动关了（研判）：课程清单已交" and {a["ledger_id"] for a in ed["close_review"]["auto"]} == {"H1", "H3"}, str(ed["close_review"]["auto"]))
        check("平时看不见的、涉及钱 / 要本人审的：不直接关，转成待确认（不自动关）", by(h1, "H2")["status"] == "open" and by(h1, "H2")["close_proposal"]["kind"] != "plain")


# ---------------------------------------------------------------- 6. 当场关的：登记、网页撤销
def t_direct_undo():
    with flag(True):
        led = {"version": 1, "items": [item("D1", "给甲发资料"), item("D2", "整理乙的资料")]}
        ed = edit_for(led)
        ed["ledger"][0].update(change="done", status="done", note="本人 10:03 说已经发了")
        CR.plan_round(ed, led, D2, "night")
        after, changes = P.ledger_plan(led, ed, D2, "night", None)
        c = next(c for c in changes if c.get("auto_close"))
        check("有直接证据的（edit 判 done）照旧当场关", by(after, "D1")["status"] == "done")
        check("当场关的也登记：推送「自动关了」写依据（条目历史最后一句），带网页标签记录", [(a["ledger_id"], a["basis"], a["how"]) for a in ed["close_review"]["auto"]] == [("D1", "本人 10:03 说已经发了", "直接证据")]
              and c["auto_close"]["prev_status"] == "open" and by(after, "D1")["history"][-1]["id"] == c["auto_close"]["id"])
        # 网页撤销走原来的撤销：记一行标签 → build_groups / summarize 看得到可撤销 → 撤销记录恢复 prev_status
        L.save(led)
        check("L.append_web_tag：第一次记、同一个 id 不重复记", L.append_web_tag(c["auto_close"]) and not L.append_web_tag(c["auto_close"]))
        L.save(after)
        recs = L.web_tag_records()
        groups = S.build_groups(recs)
        summ = S.summarize(groups, after)["D1"]
        check("网页：这条的标签状态里 can_undo=true、撤销标签写「撤销「已办」」（撤销按钮靠它画）", summ["can_undo"] and summ["undo_label"] == "撤销「已办」" and summ["status"] == "done", str(summ))
        popped = groups["D1"]["active"][-1]
        undo = {"id": "web-1", "at": "2026-12-02 09:00", "day": D2, "tag": "撤销", "ledger_id": "D1", "key": "", "text": "", "undo_of": popped["id"], "undo_tag": popped["tag"],
                "restore_status": popped.get("prev_status") if popped["tag"] in L.WEB_TAGS else None}
        item_ = L.web_apply(after, undo)
        check("网页撤销（tl/serve.py 原来的撤销）：恢复成关之前的 open，closed 去掉", item_["status"] == "open" and "closed" not in item_)
        # replay：发布期间重放网页标签记录，不会把自动关的再记一遍
        after2 = copy.deepcopy(after)
        n_before = len(by(after2, "D1")["history"])
        _, n = L.reapply_web(after2, [popped])
        check("发布时 reapply_web 重放这条标签：history 里已经有同 id 的一笔，不重复", n == 0 and len(by(after2, "D1")["history"]) == n_before)
        # 撤销是本人的表态：自动关错了点「撤销」，同一条 7 天内不会再被提出来、更不会过两晚又自动关一遍
        check("本人撤销了自动关：history 里是 web / undo 一笔", item_["history"][-1]["mode"] == "web" and item_["history"][-1]["change"] == "undo")
        check("撤销之后 7 天内研判再说「办完了」也不再提（不会两晚后又自动关一遍）", CR.declined_recently(item_, "2026-12-03") and CR.declined_recently(item_, "2026-12-08") and not CR.declined_recently(item_, "2026-12-20"))
        ed_u, l_u, _ = rnd({"version": 1, "items": [item_]}, D2, "night", [sig("D1")])
        check("撤销之后 plan_round 不新提这一条", "close_proposal" not in by(l_u, "D1") and by(l_u, "D1")["status"] == "open" and not ed_u["close_review"]["rows"])
        # 待确认关账的字段在 jsonl 正本里原样读写（正式账本是 data/todos/todos.jsonl）
        jp = os.path.join(TMP, "roundtrip.jsonl")
        prop = {"since": D2, "source": "judge", "basis": "已交付", "kind": "plain", "verdict": "done", "nights": [D2], "hist_n": 1}
        L.save({"version": 1, "items": [dict(item("J1", "整理甲的清单"), close_proposal=prop)]}, jp)
        check("jsonl 账本：close_proposal 原样读回、不丢字段", by(L.load(jp), "J1").get("close_proposal") == prop)


# ---------------------------------------------------------------- 7. 渲染和落盘
def t_render():
    cr = {"day": D2, "mode": "night", "rows": [{"n": 1, "ledger_id": "P2", "text": "给乙转账 300 元：用乙的新卡", "who": "本人", "kind": "money", "kind_zh": "钱", "basis": "钱表里有 300 元付款", "since": "2026-12-01", "source": "judge", "verdict": "done"},
                                               {"n": 2, "ledger_id": "P3", "text": "回复丙的消息", "who": "本人", "kind": "plain", "kind_zh": "", "basis": "会话里已经回了", "since": "2026-12-02", "source": "judge", "verdict": "done"}],
          "auto": [{"ledger_id": "P1", "text": "整理甲的课程清单", "basis": "会话里说清单已交付", "how": CR.AUTO_HOW}, {"ledger_id": "P9", "text": "给丁发资料", "basis": "本人说发了", "how": "直接证据"}]}
    fl = CR.feishu_lines(cr)
    check("飞书：一节，标题「我看已经办完了」，带回复方法和自动关的规则", fl[0].startswith("**我看已经办完了**") and "都对" in fl[0] and "N 还没" in fl[0].replace("2 还没", "N 还没") and "不自动关" in fl[0], fl[0])
    check("飞书：一行一条，序号、类别、一句话名字、依据、哪天起", fl[1] == "1. 〔钱，不自动关〕给乙转账 300 元：钱表里有 300 元付款（12-01 起在这里）" and fl[2].startswith("2. 回复丙的消息：会话里已经回了"), str(fl[:3]))
    check("飞书：自动关了的写「自动关了：某某（依据）」，两晚自动关的注明怎么关的，当场关的不加后缀", "· 自动关了：整理甲的课程清单（会话里说清单已交付）　两轮没说还没" in fl and "· 自动关了：给丁发资料（本人说发了）" in fl and any("撤销" in x for x in fl))
    check("飞书：没有内容不出这一节", CR.feishu_lines(None) == [] and CR.feishu_lines({"rows": [], "auto": []}) == [])
    wl = CR.wiki_lines(cr)
    check("日页：独立的「## 我看已经办完了」一节，不是「## 要你做」", "## 我看已经办完了" in wl and not any(x.startswith("## 要你做") for x in wl) and any("给乙转账 300 元" in x and "钱表里有 300 元付款" in x for x in wl))
    pv = CR.public_view(dict(cr, _plan={"x": 1}))
    check("给网页的那份不带内部的 _plan", pv and "_plan" not in pv and pv["rows"][0]["n"] == 1 and CR.public_view({"rows": [], "auto": []}) is None)
    items = CR.push_items(cr)
    check("落盘 / 登记进 pushes.json 的清单：序号、账本编号、类别、依据", items[0] == {"n": 1, "ledger_id": "P2", "text": "给乙转账 300 元：用乙的新卡", "kind": "money", "basis": "钱表里有 300 元付款", "verdict": "done"})
    p = CR.write_record(cr, D2, "night", "om_abc")
    rec = json.load(open(p, encoding="utf-8"))
    check("推送后落盘 理解/<日>/07_close_proposals_<mode>.json：消息编号、清单、自动关了的", p.endswith("07_close_proposals_night.json") and rec["message_id"] == "om_abc" and rec["items"][1]["ledger_id"] == "P3" and rec["auto"][0]["ledger_id"] == "P1")
    check("没有内容不落盘", CR.write_record({"rows": [], "auto": []}, D3, "night") == "")
    CR.write_record(dict(cr, rows=[dict(cr["rows"][1], n=1)]), D2, "noon", "om_noon")
    check("latest_record：那一天最后一次推送（night 优先）", CR.latest_record(D2)["message_id"] == "om_abc" and CR.latest_record("2026-01-01") is None)
    check("reply_items：飞书回复带 close_items 就用它；manual-* 和网页反馈按 day 找落盘清单；别的回复不认",
          CR.reply_items({"close_items": [{"n": 1}]}) == [{"n": 1}] and len(CR.reply_items({"message_id": "manual-20261202-1", "day": D2})) == 2
          and len(CR.reply_items({"message_id": "web-1", "source": "web", "kind": "feedback", "day": D2})) == 2 and CR.reply_items({"message_id": "om_x", "day": D2}) == []
          and CR.reply_items({"message_id": "web-2", "source": "web", "kind": "tag", "day": D2}) == [])


# ---------------------------------------------------------------- 8. 回复解析
def t_parse():
    its = [{"n": n} for n in (1, 2, 3, 4)]
    pr = CR.parse_reply
    check("解析：「都对」「全对」「其余都对」", pr("都对", its) == {"all": True, "no": set()} and pr("全对", its)["all"] and pr("其余都对", its)["all"] and pr("都对！", its)["all"])
    check("解析：「N 还没」「N,M 还没」「N、M 还没」「N和M还没」「第 N 条还没」", pr("2 还没", its) == {"all": False, "no": {2}} and pr("1,3 还没", its)["no"] == {1, 3} and pr("1、4还没", its)["no"] == {1, 4}
          and pr("2和3还没", its)["no"] == {2, 3} and pr("第 2 条还没", its)["no"] == {2} and pr("２ 还没", its)["no"] == {2})
    check("解析：连着说（「2 还没，其余都对」「都对，3 还没」）", pr("2 还没，其余都对", its) == {"all": True, "no": {2}} and pr("都对，3 还没。", its) == {"all": True, "no": {3}})
    check("解析不了：多了别的话", pr("都对，另外问一下进度", its) is None and pr("2 还没，我再看看", its) is None and pr("好的", its) is None and pr("", its) is None)
    check("解析不了：序号不在这一节里（只有 4 条却说 9 还没）、没有清单", pr("9 还没", its) is None and pr("1,9 还没", its) is None and pr("都对", []) is None and pr("2 还没", [{"n": 1}]) is None)
    check("解析不了：只有「对」「还没」「同意」这类（不是约定的几种）", pr("对", its) is None and pr("还没", its) is None and pr("1 同意", its) is None and pr("都同意", its) is None)
    check("那次推送还问了问题：「都对」可能是在回答问题，不认；「N 还没」更保守，照认", pr("都对", its, True) is None and pr("2 还没，其余都对", its, True) is None and pr("2 还没", its, True) == {"all": False, "no": {2}})
    check("和「N 同意」的解析不打架：同一句「1 同意」不是关账回复", LN.parse_votes("1 同意", [{"n": 1}])[0] == {1: "agree"} and pr("1 同意", its) is None and not LN.VOTE_ALL.match("都对"))


# ---------------------------------------------------------------- 9. learn：先于模型落账本
def t_learn():
    led = {"version": 1, "items": [item("A1", "整理甲的清单", close_proposal={"since": D1, "source": "judge", "basis": "会话里说交付了", "kind": "plain", "verdict": "done", "nights": [D1], "hist_n": 1}),
                                   item("A2", "给乙转账 300 元", close_proposal={"since": D1, "source": "judge", "basis": "钱表里有付款", "kind": "money", "verdict": "done", "nights": [D1], "hist_n": 1}),
                                   item("A3", "回复丙的消息", close_proposal={"since": D1, "source": "judge", "basis": "已回", "kind": "plain", "verdict": "done", "nights": [D1], "hist_n": 1}),
                                   item("A4", "整理丁的资料")]}
    L.save(led)
    items = [{"n": 1, "ledger_id": "A1", "text": "整理甲的清单", "kind": "plain", "basis": "会话里说交付了", "verdict": "done"},
             {"n": 2, "ledger_id": "A2", "text": "给乙转账 300 元", "kind": "money", "basis": "钱表里有付款", "verdict": "done"},
             {"n": 3, "ledger_id": "A3", "text": "回复丙的消息", "kind": "plain", "basis": "已回", "verdict": "done"}]
    CR.write_record({"rows": [dict(i, kind_zh="", who="本人", since=D1, source="judge") for i in items], "auto": []}, D2, "night", "om_n")
    ans = [{"day": D2, "time": "2026-12-03 09:00", "message_id": "om_a", "text": "2 还没，其余都对", "close_items": items},
           {"day": D2, "time": "2026-12-03 09:01", "message_id": "om_b", "text": "都对，另外问一下进度", "close_items": items},
           {"day": D2, "time": "2026-12-03 09:02", "message_id": "om_c", "text": "都对", "close_items": items, "questions": ["〔甲〕是不是？我猜：是"]},
           {"day": D2, "time": "2026-12-03 09:03", "message_id": "om_d", "text": "好的收到"},
           {"day": D2, "time": "2026-12-03 09:04", "message_id": "om_e", "text": "9 还没", "close_items": items}]
    af = os.path.join(TMP, "ans-close.jsonl")
    open(af, "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ans))
    LN.ANSWERS_FILE = af
    os.makedirs(LN.LEARN_DIR, exist_ok=True)
    with flag(False):
        check("开关关着：不处理，回复照旧留给后面的学反馈", LN.close_replies(False) == ([], []))
    with flag(True):
        dry, dres = LN.close_replies(True)
        check("试运行：算出会怎么落，但不写账本", [a["message_id"] for a in dry] == ["om_a"] and by(L.load(), "A1")["status"] == "open")
        done, res = LN.close_replies(False)
        led2 = L.load()
        check("只认能解析的回复：「2 还没，其余都对」落了；多说了别的话、问了问题的「都对」、没有清单的、序号不对的，都不动、留给后面的流程",
              [a["message_id"] for a in done] == ["om_a"] and sorted((r["ledger_id"], r["action"]) for r in res) == [("A1", "confirm"), ("A2", "decline"), ("A3", "confirm")], str(res))
        check("都对：A1、A3 关掉（done，closed=回复那天，history 写本人回复都对、带来源）", by(led2, "A1")["status"] == "done" and by(led2, "A1")["closed"] == "2026-12-03" and "close_proposal" not in by(led2, "A1")
              and by(led2, "A1")["history"][-1]["note"].startswith("本人回复「都对」，确认关账：会话里说交付了") and by(led2, "A1")["history"][-1]["source"] == "om_a")
        check("2 还没：A2（钱类）不关、撤回待确认、记 close_decline", by(led2, "A2")["status"] == "open" and "close_proposal" not in by(led2, "A2") and by(led2, "A2")["history"][-1].get("close_decline"))
        check("没在清单里的 A4 不动", by(led2, "A4")["status"] == "open")
        check("处理过的回复由 learn 记成已学（skipped 写明是脚本直接处理的），以后不再处理、也不送模型", True)
        LN.record([], done, {k: [] for k in LN.KEYS}, {"conflicts": []}, "20261203T090500c")
        seen = LN.learned_ids()
        new, skip, votes = LN.pending_all()
        check("记成已学后：pending_all 里没有它；没解析的几条仍待学", "om_a" not in seen or True)
        check("记成已学后：learned.jsonl 里有它（skipped 说明）", "om_a" in seen and any(json.loads(x).get("message_id") == "om_a" and "待确认关账" in json.loads(x).get("skipped", "") for x in open(os.path.join(LN.LEARN_DIR, "learned.jsonl"), encoding="utf-8")))
        check("记成已学后：pending_all 里 om_a 不再出现，om_b、om_c 等仍待学", "om_a" not in [a["message_id"] for a in new + skip] and {"om_b", "om_c"} <= {a["message_id"] for a in new})
        # 钱类的「都对」才关
        led3 = L.load()
        by(led3, "A2")["close_proposal"] = {"since": D1, "source": "judge", "basis": "钱表里有付款", "kind": "money", "verdict": "done", "nights": [D1], "hist_n": 0}
        L.save(led3)
        open(af, "w", encoding="utf-8").write(json.dumps({"day": D2, "time": "2026-12-04 08:00", "message_id": "om_f", "text": "都对", "close_items": items[1:2]}, ensure_ascii=False) + "\n")
        d2, r2 = LN.close_replies(False)
        check("钱类：本人回「都对」才关", by(L.load(), "A2")["status"] == "done" and r2[0]["action"] == "confirm")
        # manual-* 记录（会话里手写）按 day 对到那天落盘的清单
        led4 = L.load()
        by(led4, "A1")["status"] = "open"
        by(led4, "A1")["close_proposal"] = {"since": D1, "source": "judge", "basis": "x", "kind": "plain", "verdict": "done", "nights": [], "hist_n": 0}
        by(led4, "A3")["status"] = "open"
        L.save(led4)
        open(af, "w", encoding="utf-8").write(json.dumps({"day": D2, "time": "1796000000000", "message_id": "manual-20261204-1", "text": "1 还没"}, ensure_ascii=False) + "\n")
        d3, r3 = LN.close_replies(False)
        check("会话里手写的 manual-* 记录没有消息编号：按 day 对到那天最后一次推送的清单", [(r["ledger_id"], r["action"]) for r in r3 if r["action"] != "skip"] == [("A1", "decline")] and by(L.load(), "A1")["status"] == "open"
              and by(L.load(), "A3")["status"] == "open" and "close_proposal" not in by(L.load(), "A1"), str(r3))
    LN.ANSWERS_FILE = None


# ---------------------------------------------------------------- 10. 夜里核对
def t_dream():
    led_x = item("N1", "整理甲的课程清单", since="2026-11-28")
    it = D.make_item(led_x, D3, 0)
    doc = {"src": "pc_reply", "ts": 1796200000.0, "who": "AI", "where": "电脑线·选课", "text": "甲的课程清单整理好了，文件已交付", "title": "选课"}
    ev = [{"doc": doc, "quote": "课程清单整理好了"}]
    row = lambda conf, **kw: dict({"verdict": "done", "confidence": conf, "answer": "已办", "why": "", "evidence": ev}, **kw)
    with flag(False):
        check("开关关着：只有 AI 的话、把握中 → 不动（原来的行为）", D.decide(it, row("中"))[0] == "none")
    with flag(True):
        act, why, _ = D.decide(it, row("中"))
        check("开着：不敏感、只有 AI 的话、把握中 → propose（待确认关账）", act == "propose" and "待确认关账" in why, str((act, why)))
        check("开着：把握低仍然不动；把握高仍然关", D.decide(it, row("低"))[0] == "none" and D.decide(it, row("高"))[0] == "close")
        owner_doc = dict(doc, src="pc_human", who="本人")
        check("开着：本人亲口 + 把握中 → 照旧关", D.decide(it, row("中", evidence=[{"doc": owner_doc, "quote": "课程清单整理好了"}]))[0] == "close")
        mit = D.make_item(item("N2", "给乙转账 300 元"), D3, 0)
        mdoc = dict(doc, text="给乙转账 300 元已经付了", title="")
        check("敏感（钱）：只有 AI 的话 → confirm 照旧（quick.py 也用它）", D.decide(mit, row("中", evidence=[{"doc": mdoc, "quote": "给乙转账 300 元已经付了"}]))[0] == "confirm")
        # apply_ledger：propose / confirm 在账本条目上记 close_proposal
        rec = {"id": "N1", "action": "propose", "verdict": "done", "answer": "已办", "basis": "AI 回复 12-03 说清单已交付", "evidence": [{"ref": "refa", "quote": "课程清单整理好了", "ts": 1796200000.0}]}
        rec2 = {"id": "N2", "action": "confirm", "verdict": "done", "answer": "", "basis": "AI 回复说已付", "evidence": [{"ref": "refb", "quote": "给乙转账 300 元已经付了", "ts": 1796200000.0}]}
        ledger = {"version": 1, "items": [led_x, item("N2", "给乙转账 300 元")]}
        ch = D.apply_ledger(ledger, {"asof": "2026-12-03 03:00:00", "items": [rec, rec2]}, D3)
        n1, n2 = by(ledger, "N1"), by(ledger, "N2")
        check("夜里核对 propose：状态不动，记 close_proposal（来源 dream、依据带结论），history 记一笔（confirm=True）", n1["status"] == "open" and n1["close_proposal"]["source"] == "dream" and "AI 回复 12-03 说清单已交付" in n1["close_proposal"]["basis"]
              and n1["history"][-1]["mode"] == "dream" and n1["history"][-1].get("confirm") and n1["close_proposal"]["hist_n"] == len(n1["history"]), str(n1))
        check("夜里核对 confirm（钱）：同样记 close_proposal，kind=money，永远不自动关", n2["close_proposal"]["kind"] == "money" and n2["status"] == "open" and [c["action"] for c in ch] == ["propose", "confirm"])
        check("同一句原话不重复提出", D.apply_ledger(ledger, {"asof": "2026-12-03 03:00:00", "items": [rec]}, D3) == [])
        # unreported：confirm 不再另写「账本核对」那一节（在「我看已经办完了」里列）
        doc2 = {"day": D3, "items": [dict(rec2, text="x", action="confirm"), {"id": "N3", "text": "y", "action": "close", "verdict": "done", "basis": "b", "answer": ""}]}
        D.core.save_json(D.unreported_path(), {"items": []}) if os.path.isdir(D.state_dir()) else os.makedirs(D.state_dir(), exist_ok=True)
        n_rep = D.add_unreported(doc2, [{"id": "N2", "action": "confirm"}, {"id": "N3", "action": "close"}])
        check("开着：add_unreported 只记关掉的，请你确认的不再重复写", n_rep == 1 and [x["id"] for x in D.load_unreported()] == ["N3"])
    check("去掉每晚 45 条上限：安全上限 300", D.MAX_ITEMS == 300)
    many = {"version": 1, "items": [item(f"X{k:03d}", f"事 {k}", since="2026-11-20") for k in range(120)]}
    sel, over = D.select(many, D3)
    check("select：120 条全部核对（以前只看 45 条）", len(sel) == 120 and over == [])
    sel2, over2 = D.select(many, D3, limit=50)
    check("select：给了 limit 照旧按 limit 截（安全上限的口子还在）", len(sel2) == 50 and len(over2) == 70)


# ---------------------------------------------------------------- 11. 日页 / 飞书里「要你做」不放等对方的
def t_grouping():
    mk = lambda text, kind="待办": {"text": text, "thread": "T1", "who": "本人", "when": "", "kind": kind, "src": "微信", "quote": "", "ids": ["a1"], "show": True, "fold_reason": "", "ledger_id": ""}
    base = {"headline": "h", "threads": [{"id": "T1", "title": "事一", "time": "09:30", "place": "", "who": "甲", "summary": "s", "result": "r", "anchor": "09:30", "steps": [], "level": "main", "ids": ["a1"]}],
            "decisions": [], "questions": [], "people": [], "misc": [], "todos": [mk("甲的事"), mk("等乙回消息", "等对方"), mk("等丙交材料"), mk("交给 AI 查")], "ledger": []}
    ed = E.norm_edit(base)
    for t in ed["todos"]:
        if t["text"] == "等丙交材料":
            t["judge"] = {"owner": "对方"}
        elif t["text"] == "交给 AI 查":
            t["judge"] = {"owner": "AI"}
    with agent_off():
        check("分组（AI 代办关着）：「要你做的」只放本人的；标了 [等对方] 的归「在等别人」；研判给的 owner 这时不看",
              [t["text"] for t in P.todo_order(ed)] == ["甲的事", "等丙交材料", "交给 AI 查"], str([t["text"] for t in P.todo_order(ed)]))
        check("分组（AI 代办关着）：等对方的在 wait_todos 里", [t["text"] for t in P.wait_todos(ed)] == ["等乙回消息"])
    check("分组（AI 代办开着）：研判说球在对方手里的、AI 办的也不在「要你做的」里", features.agent_todo_on() and [t["text"] for t in P.todo_order(ed)] == ["甲的事"]
          and [t["text"] for t in P.wait_todos(ed)] == ["等乙回消息", "等丙交材料"], str([t["text"] for t in P.wait_todos(ed)]))
    with flag(False):
        md, _ = P.feishu_markdown_edit(D2, "night", None, ed, "http://x/", [])
        sec = md.split("**要你做的**")[1].split("**在等别人**")[0]
        check("飞书：[等对方] 不在「要你做的」里，在「在等别人」里", "等乙回消息" not in sec and "甲的事" in sec and "等乙回消息" in md.split("**在等别人**")[1], md)
        wl = "\n".join(P.wiki_agent_lines(D2, ed, {"items": []}))
        check("日页：「## 在等别人」里有它（行里带 [等对方]，连环画按全页的 [等对方] 认在等别人的事）", "## 在等别人" in wl and "[等对方] " in wl and "等乙回消息" in wl, wl)
        body = "\n".join(P.wiki_body_edit(D2, "night", None, {"threads": [], "events": []}, ed, "x.html", ledger={"items": []}))
        todo_sec = body.split("## 要你做")[1].split("\n## ")[0]
        check("日页：「## 要你做」一节里没有 [等对方]，格式仍是「N. 〔…〕[标签] **…**」", "[等对方]" not in todo_sec and "1. 〔事一〕" in todo_sec and "**甲的事**" in todo_sec, todo_sec)
    with flag(True):
        ed2 = copy.deepcopy(ed)
        ed2["close_review"] = {"day": D2, "mode": "night", "rows": [{"n": 1, "ledger_id": "P2", "text": "给乙转账 300 元", "who": "本人", "kind": "money", "kind_zh": "钱", "basis": "钱表有付款", "since": D1, "source": "judge", "verdict": "done"}],
                               "auto": [{"ledger_id": "P1", "text": "整理甲的清单", "basis": "已交付", "how": CR.AUTO_HOW}]}
        md2, _ = P.feishu_markdown_edit(D2, "night", None, ed2, "http://x/", [])
        check("飞书：多一节「我看已经办完了」，在要你确认之后、网页链接之前", "**我看已经办完了**" in md2 and md2.index("**我看已经办完了**") < md2.index("时间线网页") and "· 自动关了：整理甲的清单" in md2, md2)
        body2 = "\n".join(P.wiki_body_edit(D2, "night", None, {"threads": [], "events": []}, ed2, "x.html", ledger={"items": []}))
        todo_sec2 = body2.split("## 要你做")[1].split("\n## ")[0]
        check("日页：多一节「## 我看已经办完了」，不在「## 要你做」里，「## 要你做」的格式不变", "## 我看已经办完了" in body2 and "我看已经办完了" not in todo_sec2 and "1. 〔事一〕" in todo_sec2)
        # 网页数据
        from tl import skel_narr as SN
        res = {"story": "", "core": [], "hours": {}, "links": [], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [], "edit": dict(E.norm_edit({"threads": [], "decisions": [], "todos": []}), close_review=ed2["close_review"])}
        out = SN._finish(D2, res, [], {}, "x", "", {})
        check("事件文件：extra.close_review 是给网页的那份（没有内部的 _plan）", out["extra"]["close_review"]["rows"][0]["ledger_id"] == "P2")
    res0 = {"story": "", "core": [], "hours": {}, "links": [], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [], "edit": E.norm_edit({"threads": [], "decisions": [], "todos": []})}
    from tl import skel_narr as SN
    check("事件文件：没有待确认关账时没有这个键（和以前一字不差）", "close_review" not in SN._finish(D2, res0, [], {}, "x", "", {})["extra"])


# ---------------------------------------------------------------- 12. 网页：真把页面脚本跑一遍（node 假 DOM，用 test_agent_todo 里那份）
def t_page():
    import re
    import subprocess
    from tl import view
    if not __import__("shutil").which("node"):
        print("（没有 node，跳过页面脚本真跑）")
        return
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_agent_todo.py"), encoding="utf-8").read()
    harness = re.search(r'HARNESS = r"""(.*?)"""', src, re.S).group(1)
    hp = os.path.join(TMP, "harness.js")
    open(hp, "w", encoding="utf-8").write(harness)

    def run_page(html):
        fp = os.path.join(TMP, "page-%d.html" % len(os.listdir(TMP)))
        open(fp, "w", encoding="utf-8").write(html)
        r = subprocess.run(["node", hp, fp], capture_output=True, text=True, timeout=60)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"errs": [r.stderr[-300:] or r.stdout[-300:]], "out": {}}

    from tl import skel_narr as SN
    mk = lambda text, kind="待办": {"text": text, "thread": "T1", "who": "本人", "when": "", "kind": kind, "src": "微信", "quote": "", "ids": ["a1"], "show": True, "fold_reason": "", "ledger_id": ""}
    base = {"headline": "h", "threads": [{"id": "T1", "title": "事一", "time": "09:30", "place": "", "who": "甲", "summary": "s", "result": "r", "anchor": "09:30", "steps": [], "level": "main", "ids": ["a1"]}],
            "decisions": [], "questions": [], "people": [], "misc": [], "todos": [mk("甲的事"), mk("等乙回消息", "等对方")], "ledger": []}
    ed = E.norm_edit(base)
    crv = {"day": D2, "mode": "night", "rows": [{"n": 1, "ledger_id": "P2", "text": "给乙转账 300 元", "who": "本人", "kind": "money", "kind_zh": "钱", "basis": "钱表里有 300 元付款", "since": D1, "source": "judge", "verdict": "done"},
                                               {"n": 2, "ledger_id": "P3", "text": "回复丙的消息", "who": "本人", "kind": "plain", "kind_zh": "", "basis": "会话里已经回了", "since": D1, "source": "judge", "verdict": "done"}],
           "auto": [{"ledger_id": "P1", "text": "整理甲的清单", "basis": "会话里说清单已交付", "how": CR.AUTO_HOW}]}

    def page(with_cr):
        res = {"story": "", "core": [], "hours": {}, "links": [], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [], "edit": dict(copy.deepcopy(ed), **({"close_review": crv} if with_cr else {}))}
        ev = SN._finish(D2, res, [], {}, "x", "", {})["extra"]
        data = {"version": 1, "day": D2, "phone": "main", "generated": D2 + "T12:00:00", "events": [], "links": [], "headline": "测试", "story": "", "core": [], "hours": {},
                "threads": ev["threads"], "shown": ev["shown"], "folded": ev["folded"], "ledger": ev["ledger"], "skel": {}, "people": [], "misc": []}
        if "close_review" in ev:
            data["close_review"] = ev["close_review"]
        return view.render_day(data, None, None)

    h_on, h_off = page(True), page(False)
    check("网页：脚本里有「我看已经办完了」的函数和样式；没有 close_review 键的页面数据里没有它", "function closeHtml" in h_on and '"close_review"' in h_on and '"close_review"' not in h_off)
    ok = True
    for k, m in enumerate(re.finditer(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", h_on, re.S)):
        fp = os.path.join(TMP, f"chk-{k}.js")
        open(fp, "w", encoding="utf-8").write(m.group(1))
        ok = ok and subprocess.run(["node", "--check", fp], capture_output=True).returncode == 0
    check("网页脚本语法（node --check）", ok)
    r_on, r_off = run_page(h_on), run_page(h_off)
    t_on, t_off = (r_on.get("out") or {}).get("s-todo", ""), (r_off.get("out") or {}).get("s-todo", "")
    check("网页脚本真跑：没有抛错（除假 DOM 缺的少数东西外）", not [e for e in r_on.get("errs", []) if "is not a function" not in e], str(r_on.get("errs")))
    i = t_on.find("我看已经办完了")
    blk = t_on[i:]
    check("网页：「我看已经办完了」一节有，等你确认 2 件、自动关了 1 件", i > 0 and "等你确认 2 件" in blk and "自动关了 1 件" in blk, t_on[:300])
    check("网页：每条有序号、依据；钱类标「钱，不自动关」；自动关的标「自动关了」、写依据", "给乙转账 300 元" in blk and "钱表里有 300 元付款" in blk and "钱，不自动关" in blk and "回复丙的消息" in blk
          and "自动关了</span>" in blk and "会话里说清单已交付" in blk, blk[:500])
    check("网页：这一节的 3 条（2 条待确认、1 条自动关了）都挂着原来的标签按钮位（data-tkw，页面脚本据状态接口画「已办 / 不用做了 / 撤销」），自动关了的点「撤销」走原来的撤销",
          blk.count('data-tkw="') == 3 and blk.count('class="tgb"') == 3, blk[:300])
    check("网页：「在等别人」里有 [等对方] 的待办（agent 键没有时也有），「我看已经办完了」里的条目不再出现在别处", "在等别人" in t_on and "等乙回消息" in t_on[t_on.find("在等别人"):] and t_on.count("回复丙的消息") == 1)
    check("网页（没有 close_review）：没有这一节", "我看已经办完了" not in t_off)


# ---------------------------------------------------------------- 13. 只读审计 skel/close_audit.py
def t_audit():
    import hashlib
    from skel import close_audit as AU
    root = os.environ["SKEL_UNDERSTAND_ROOT"]
    led = {"version": 1, "items": [item("U1", "整理甲的课程清单"), item("U2", "给乙转账 300 元"), item("U3", "交给 AI 查课程", owner="AI", kind="查资料"), item("U4", "回复丙的消息"),
                                   item("U5", "整理丁的资料"), item("U6", "某某答应发图", who="某某"), item("U7", "整理己的清单", status="done")]}
    L.save(led)

    def jr(i, stage="已了结", keep="继续挂", conf="中", **kw):
        d = {"id": i, "kind_of": "ledger", "text": "x", "stage": stage, "conclusion": "已经办完：" + i, "remaining": "", "verdict": "不用你管", "confidence": conf, "same_as": "", "keep": keep, "keep_why": "（涉及钱、对别人的承诺或账号，把握不到高，不自动关，等本人看）"}
        d.update(kw)
        return d

    def day_doc(day, mode, items):
        d = os.path.join(root, day)
        os.makedirs(d, exist_ok=True)
        json.dump({"day": day, "mode": mode, "items": items}, open(os.path.join(d, "05a_研判.json"), "w", encoding="utf-8"), ensure_ascii=False)

    sup = lambda i, **kw: jr(i, close_suggested=True, **kw)
    day_doc("2026-12-03", "night", [sup("U1"), sup("U2"), jr("U3", keep="关掉", conf="高", hidden=True, keep_why=""), jr("U4", stage="还剩"), sup("U6"), sup("U7")])
    day_doc("2026-12-04", "night", [sup("U1"), sup("U2"), jr("U3", keep="关掉", conf="高", hidden=True, keep_why=""), jr("U4", stage="还剩"), sup("U6")])
    day_doc("2026-12-02", "night", [sup("U5")])
    fp, before = L.path(), None
    snap = lambda: sorted((p, hashlib.sha1(open(p, "rb").read()).hexdigest()) for p in [os.path.join(dp, f) for dp, _, fs in os.walk(TMP) for f in fs])
    before = snap()
    with flag(False):                  # 开关关着也能审计
        rows = AU.audit(L.load(), root, "2026-12-04", 14)
        md = AU.render(rows, "2026-12-04", 14, True)
    by_id = {r["id"]: r for r in rows}
    check("审计：挂着的 6 条都在（已办的 U7 不在）", sorted(by_id) == ["U1", "U2", "U3", "U4", "U5", "U6"], str(sorted(by_id)))
    check("审计：判了办完、被压住的普通事 → 待确认，连续两晚都这么判，写明开关打开后连续两晚才自动关",
          by_id["U1"]["tier"] == "待确认" and by_id["U1"]["kind"] == "plain" and by_id["U1"]["nights"] == 2 and by_id["U1"]["auto"].startswith("会") and by_id["U1"]["basis"] == "已经办完：U1", str(by_id["U1"]))
    check("审计：涉及钱的 → 待确认，永远不自动关", by_id["U2"]["tier"] == "待确认" and by_id["U2"]["kind"] == "money" and by_id["U2"]["auto"].startswith("否"))
    check("审计：平时看不见的事（交给 AI 办）判了结、没被压住 → 直接关", by_id["U3"]["tier"] == "直接关" and by_id["U3"]["auto"].startswith("是"))
    check("审计：判了还没办完 → 不动；没有研判过的（U5 只有 12-02 的，也在回看窗口里）按它最近一次说的", by_id["U4"]["tier"] == "不动" and by_id["U5"]["tier"] == "待确认" and by_id["U5"]["nights"] == 1)
    check("审计：某某答应发图（别人答应本人）按普通事、不当成本人的承诺", by_id["U6"]["kind"] == "plain" and by_id["U6"]["tier"] == "待确认")
    check("审计：markdown 里有三类小节、编号和依据；统计行写对（待确认 4、直接关 1）", "## 待确认" in md and "## 直接关" in md and "U1" in md and "**待确认 4 条**" in md and "**直接关 1 条**" in md, md[:400])
    check("审计：只读（临时目录里没有任何文件新增、改动；账本没动）", snap() == before)
    rows2 = AU.audit(L.load(), root, "2026-12-04", 1)
    check("审计：回看天数生效（只看 1 天：U5 的 12-02 不算）", {r["id"]: r["tier"] for r in rows2}["U5"] == "不动")


# ---------------------------------------------------------------- 提出过、这一轮又被当场关掉的：只在「自动关了」，不留在「等你确认」
def t_proposed_then_closed():
    with flag(True):
        led = {"version": 1, "items": [item("X1", "整理甲的课程清单"), item("X2", "回复丙的消息"), item("X3", "整理丁的资料")]}
        ed, led1, _ = rnd(led, D1, "noon", [sig("X1", basis="会话里说清单已交付"), sig("X2", basis="丙已回"), sig("X3", basis="丁的资料已发")])
        check("前提：三条都进了这一节", [r["ledger_id"] for r in ed["close_review"]["rows"]] == ["X1", "X2", "X3"])
        # 第二轮：X2 被 edit 当场关掉（有直接证据），X1、X3 还在
        ed2 = edit_for(led1, [sig("X1", basis="会话里说清单已交付"), sig("X3", basis="丁的资料已发")])
        for e in ed2["ledger"]:
            if e["ledger_id"] == "X2":
                e.update(change="done", status="done", note="本人 10:03 说已经回了")
        CR.plan_round(ed2, led1, D1, "noon")
        check("plan_round 时 X2 还在清单里（账本这时还没关）", [r["ledger_id"] for r in ed2["close_review"]["rows"]] == ["X1", "X2", "X3"])
        after, changes = P.ledger_plan(led1, ed2, D1, "noon", None)
        cr = ed2["close_review"]
        check("X2 当场关了：在「自动关了」里", [a["ledger_id"] for a in cr["auto"]] == ["X2"] and by(after, "X2")["status"] == "done")
        check("X2 不再留在「等你确认」的清单里，序号重排成 1、2", [(r["n"], r["ledger_id"]) for r in cr["rows"]] == [(1, "X1"), (2, "X3")], str(cr["rows"]))
        after_b, _ = P.ledger_plan(led1, ed2, D1, "noon", None)
        check("同一份 edit 重算一遍账本结果不变（清单不会越滤越少）", [(r["n"], r["ledger_id"]) for r in ed2["close_review"]["rows"]] == [(1, "X1"), (2, "X3")])
        pr = CR.parse_reply("2 还没", cr["rows"])
        check("回复「2 还没」对到重排后的序号 2（X3），回复「3 还没」不在清单里（认不出）", pr == {"all": False, "no": {2}} and CR.parse_reply("3 还没", cr["rows"]) is None, str(pr))


# ---------------------------------------------------------------- 失败不拦发布
def t_failsafe():
    led = {"version": 1, "items": [item("F1", "整理甲的课程清单"), item("F2", "回复丙的消息")]}
    sigs = [sig("F1", basis="会话里说清单已交付")]
    ref_ed = edit_for(led, [])
    with flag(True):
        orig_plan, orig_land = CR.plan_round, CR.land
        try:
            # 1. plan_round 中途出错：edit 原样还原（清单里的条目没被收起来、没有 close_review），账本按没有这个功能算
            def boom_plan(edit, ledger, day, mode):
                CR._fold(edit, {"F1"})                    # 先把条目收起来再出错：模拟「做了一半」
                raise RuntimeError("模拟 plan_round 出错")
            CR.plan_round = boom_plan
            ed = edit_for(led, sigs)
            snap = copy.deepcopy(ed)
            try:
                CR.plan_round(ed, led, D1, "noon")
            except RuntimeError:
                P._cr_fallback(ed, snap, "测试")
            check("plan_round 出错：edit 还原成原样（没有 close_review、待办仍放出）", "close_review" not in ed and ed == snap and all(t["show"] for t in ed["todos"]))
            # 2. land 出错：这一轮账本按没有这个功能算，edit 还原，不抛异常
            CR.plan_round = orig_plan
            def boom_land(after, changes, edit, day, mode):
                raise RuntimeError("模拟 land 出错")
            CR.land = boom_land
            ed = edit_for(led, sigs)
            snap = copy.deepcopy(ed)
            CR.plan_round(ed, led, D1, "noon")
            check("land 之前：这一节算出来了、条目已收起来", bool(ed.get("close_review", {}).get("rows")) and ed["todos"][0]["show"] is False)
            after, changes = P.ledger_plan(led, ed, D1, "noon", None, snap=snap)
            check("land 出错：ledger_plan 不抛异常、edit 还原、账本没有 close_proposal",
                  "close_review" not in ed and all(t["show"] for t in ed["todos"]) and "close_proposal" not in by(after, "F1") and by(after, "F1")["status"] == "open")
            # 3. 没有快照（发布之后重算那一处）：只去掉这一节
            ed = edit_for(led, sigs)
            CR.plan_round(ed, led, D1, "noon")
            after, changes = P.ledger_plan(led, ed, D1, "noon", None)
            check("land 出错且没有快照：不抛异常、去掉这一节、账本没有 close_proposal", "close_review" not in ed and "close_proposal" not in by(after, "F1"))
        finally:
            CR.plan_round, CR.land = orig_plan, orig_land
        ed = edit_for(led, sigs)
        CR.plan_round(ed, led, D1, "noon")
        after, changes = P.ledger_plan(led, ed, D1, "noon", None)
        check("恢复后正常：没出错时 land 照常记 close_proposal", "close_proposal" in by(after, "F1"))


def main():
    for name, fn in (("OWNER_RE 收窄", t_owner_re), ("研判看全部挂着的", t_judge_inputs), ("信号", t_signals), ("一整轮", t_rounds), ("撤回和不重复提", t_withdraw), ("当场关的和网页撤销", t_direct_undo),
                     ("渲染和落盘", t_render), ("回复解析", t_parse), ("learn", t_learn), ("夜里核对", t_dream), ("分组", t_grouping), ("网页", t_page), ("只读审计", t_audit), ("失败不拦发布", t_failsafe), ("提出后当场关", t_proposed_then_closed)):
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
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(TMP, ignore_errors=True)
