"""test_feishu_budget：核对飞书正文的 600 字预算（第 5 条，2026-10-21）。不读硬盘上的真数据、不调模型、不发飞书（全在临时目录，答案和账本都用假的）。
  一、硬截：publish.cut / shrink 默认「话写完整」（前半截找不到标点就整句留着，低档的既有行为不变）；hard=True 时找不到标点才硬截在字数上限，末尾「…」，「…」算进上限
  二、「AI 替你办」「在等别人」：10-20 晚「已备好」67 字、「已设提醒」70 字的摘要在最高档（上限 14 字）里整句留着，正文 641 字超了 600 的预算。
     现在：整套档位走完还超预算，才把这两节的行再走一遍（这一遍允许硬截），取第一个不超预算的档；低档、没超预算的，仍然话写完整、不加「…」
  三、去重（「AI 替你办」里本人当天自己已经说过结果的不再列）：已备好的摘要里 ≥3 位的数字有 ≥2 个不同的，本人当天自己的话里也说过 → 不列（并记上已报告，明天不再出现）
  cd scripts && python3 -m skel.test_feishu_budget
"""
import contextlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="feishu-budget-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_FEATURES", None)

from skel import features  # noqa: E402
from skel import publish as P  # noqa: E402
from tl import core  # noqa: E402

core.PHONES = os.path.join(TMP, "phones")
DAY = "2026-10-20"
URL = "http://127.0.0.1:8765/2026-10-20.html"
FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def guarded(fn):
    """一个用例里抛了异常（比如旧代码没有 hard 参数）记成失败，不拦住后面的用例。"""
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        tb = traceback.extract_tb(e.__traceback__)[-1]
        check(f"{fn.__name__}（抛了异常）", False, f"{type(e).__name__}: {e}（{os.path.basename(tb.filename)}:{tb.lineno}）")


@contextlib.contextmanager
def agent_on():
    old_path = features.PATH
    fp = os.path.join(TMP, f"f{time.time_ns()}.json")
    json.dump({"edit": True, "learn": True, "judge": True, "agent_todo": True}, open(fp, "w"))
    features.PATH = fp
    try:
        yield
    finally:
        features.PATH = old_path


# ---------------------------------------------------------------- 夹具：照 10-20 晚的样子造（人名、户号、地址全是编的）
SUMMARY_A = "尾号 1111 是某小区一期旧居的电表（户名对上房东某某某）而且 8 月搬走后户上还留着你的手机号所以不用缴，现住处是尾号 2222，余额 128 元"          # 括号补充去掉后第一个逗号在第 41 个字之后：不管哪一档（上限 14~40）旧代码都整句留着
REMIND_TEXT = "今天要告诉某同学（账号群里的同学）升级账号，并说明补差价金额；差价和付款由你来定，账号费和每月感谢是公司出，你只是经手转账。"      # 提醒摘要 = 「10-26 提醒你：」+ 这句，去括号后 70 字
SEND_MSG = "我把账号升级补差价的金额和付款方式整理成一张表格发给你看看有没有问题"                                                            # 等你同意要发的话：没有标点
WAIT_TEXT = "等某某把合同修改意见整理成一份完整的清单发回来再统一处理"                                                                      # 在等别人：没有标点
FAIL_TEXT = "查某某的进展并且汇总成一页纸给本人过目之后再决定"
FAIL_NOTE = "微信里查不到相关的聊天记录也没有找到对应的联系人"
DOING_Q = "某项目的中转部署到哪一步了并且有没有遇到权限问题"


def led_item(iid, text, **kw):
    x = {"id": iid, "text": text, "who": "本人", "since": "2026-10-19", "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []}
    x.update(kw)
    return x


def ledger(with_fail=False):
    items = [led_item("L20261020-07", "查国网短信的户号到底是谁的电费", status="done",
                      prepared={"kind": "待办", "summary": SUMMARY_A, "file": "", "at": "2026-10-20T14:55:39"})]
    if with_fail:
        items.append(led_item("L20261020-08", FAIL_TEXT, agent_fail={"note": FAIL_NOTE, "at": "2026-10-20T15:00:00"}, agent_fails=1))
    return {"version": 1, "items": items}


def agent_rows(send=False, doing=False):
    rows = [{"id": "C9", "kind_of": "todo", "text": "约 10-26 告诉某同学升级账号和补差价的金额，本人要求到时直接发飞书提醒他", "who": "本人", "ledger_id": "",
             "action": {"kind": "提醒", "when": "2026-10-26", "text": REMIND_TEXT}, "owner_decides": True,
             "do": "AI 在 10-26 给本人发一条飞书提醒", "why": "x", "verdict": "建议接受", "judge": {"id": "C9", "owner": "AI"}}]
    if send:
        rows.append({"id": "C2", "kind_of": "todo", "text": "给某同学发微信说明补差价", "who": "本人", "ledger_id": "",
                     "action": {"kind": "发消息", "to": "某同学", "channel": "微信", "when": "2026-10-23", "message": SEND_MSG, "skip_if": "已联系"},
                     "owner_decides": False, "do": "发微信", "why": "x", "verdict": "建议接受", "judge": {"id": "C2", "owner": "AI"}})
    if doing:
        rows.append({"id": "C5", "kind_of": "todo", "text": "查某项目的中转部署进展", "who": "本人", "ledger_id": "",
                     "action": {"kind": "查资料", "question": DOING_Q, "scope": "近 7 天微信"}, "owner_decides": False,
                     "do": "查", "why": "x", "verdict": "建议接受", "judge": {"id": "C5", "owner": "AI"}})
    return rows


def thread(i, title, result):
    return {"id": f"T{i}", "title": title, "time": f"{8 + i}:10–{9 + i}:00", "place": "公司", "who": "某甲、某乙", "summary": "s。", "result": result, "anchor": f"{8 + i}:30", "steps": [], "level": "main", "ids": [f"a{i}"]}


def edit_doc(wait=True, send=False, doing=False, n_threads=5):
    """一份像 10-20 晚的 05b：5 件事、1 条本人要做的、1 条对方在办（在等别人）、1 条要确认的问题，AI 代办若干。"""
    th = [thread(1, "某某报价", "口头报价两三千一个，等她梳理业务"), thread(2, "博主研究与拍摄", "本人自己看博主填表，晚上和某乙定作品"),
          thread(3, "奖励与代发", "定单条破十万播放另奖 300 元，商量好代发话术"), thread(4, "脚本试用", "不做打人机，两台备用机已卸载，接不接仍未定"),
          thread(5, "寄东西", "东西顺丰寄到公司楼底，要尽快去取")][:n_threads]
    th.append(dict(thread(6, "次要的事", "x"), level="minor"))
    todos = [{"text": "去公司楼底取妈妈用顺丰寄来的东西，别拖", "thread": "T5", "who": "本人", "when": "", "kind": "提醒", "src": "录音", "quote": "q", "ids": ["a5"], "show": True, "fold_reason": "", "ledger_id": ""},
             {"text": "已折叠的一条", "thread": "T1", "who": "本人", "when": "", "kind": "待办", "src": "录音", "quote": "q", "ids": ["a1"], "show": False, "fold_reason": "x", "ledger_id": ""}]
    if wait:
        todos.append({"text": WAIT_TEXT, "thread": "T1", "who": "某某乙", "when": "", "kind": "等对方", "src": "微信", "quote": "q", "ids": ["a1"], "show": True, "fold_reason": "",
                      "ledger_id": "", "judge": {"owner": "对方"}})
    return {"headline": "定创作者破十万奖三百元，脚本试用后卸载", "threads": th, "decisions": [], "todos": todos,
            "questions": [{"q": "22:33 某会话说中转站审计页明文写了管理员密码并已进 git，问先换密码再改页面。我猜要换，对吗？", "thread": "T5", "about": "", "why": "", "guess": "要换：这是管理员密码，已进 git 历史"},
                  {"q": "某某乙说周日培训的钱要不要先退给已经付过费的两位同学，退多少、从哪个账户退，需要你回一句定下来。", "thread": "T1", "about": "", "why": "", "guess": "先全额退回：培训已经取消，没有不退的理由"},
                  {"q": "某某丙合同里违约金写了百分之三十，要不要先压到百分之十五再回复。", "thread": "T3", "about": "", "why": ""}],
            "people": [], "misc": [], "agent": agent_rows(send, doing)}


def sections(md):
    """飞书正文里「AI 替你办」「在等别人」两节的行（到空行为止）。"""
    out = {}
    for name in ("AI 替你办", "在等别人"):
        if f"**{name}**" not in md:
            out[name] = []
            continue
        seg = md.split(f"**{name}**\n", 1)[1].split("\n\n", 1)[0]
        out[name] = [x for x in seg.split("\n") if x]
    return out


def frags(line):
    """一行里被档位限字的那几段（不数前面「已备好（待办）：」这类标签，也不数等你同意后面固定的「回复……」）。"""
    line = line.replace("**", "")
    if line.startswith("· 已备好") or line.startswith("· 已设提醒") or line.startswith("· AI 在办"):
        return [line.split("：", 1)[1]]
    if line.startswith("· AI 没办成："):
        m = re.match(r"^· AI 没办成：(.*?)(?:（([^（）]*)）)?$", line)
        return [x for x in m.groups() if x]
    if "等你同意：" in line:
        return [re.search(r"「(.*?)」", line).group(1)]
    m = re.match(r"^· (?:[^：]*：)?(.*)$", line)          # 在等别人：「· 某某乙：待办正文」
    return [m.group(1)]


LONG = "我把账号升级补差价的金额和付款方式整理成一张表格发给你看看有没有问题"


# ================================================================ 一、cut / shrink
def test_硬截_默认行为不变_话写完整():
    check("第5条 cut：前半截没有标点，默认仍整句留着（低档的既有行为）", P.cut(LONG, 14) == LONG)
    sh = P.shrink(SUMMARY_A, 14)
    check("第5条 shrink：去括号后前 15 字里没有标点，默认仍整句留着（去掉括号补充后 64 字，没有「…」）", len(sh) == 64 and "（" not in sh and "…" not in sh and sh.startswith("尾号 1111 是某小区一期旧居的电表而且 8 月搬走后"), repr(sh))
    check("第5条 cut：有标点的照常在标点处收住，不加「…」", P.cut("看完阿梅发来的产出分布，再定某游戏脚本做不做", 14) == "看完阿梅发来的产出分布")
    check("第5条 shrink：「按…答应的，…」这种修饰前半句，默认仍整句留着", P.shrink("按 14:01 电话里答应的，到抖音订单里取消那笔退货单", 14) == "按 14:01 电话里答应的，到抖音订单里取消那笔退货单")


def test_硬截_hard_cut():
    h = P.cut(LONG, 14, hard=True)
    check("第5条 cut(hard)：找不到标点硬截，总长 ≤ 14（「…」算进上限），末尾是「…」，前面是原文的头", len(h) <= 14 and h.endswith("…") and LONG.startswith(h[:-1]), repr(h))
    check("第5条 cut(hard)：恰好 14 字（13 字加「…」），不多截", len(h) == 14, repr(h))
    nat = P.cut("看完阿梅发来的产出分布，再定某游戏脚本做不做", 14, hard=True)
    check("第5条 cut(hard)：有合适的标点仍在标点处收住（完整的一句优先），不加「…」", nat == "看完阿梅发来的产出分布", repr(nat))
    check("第5条 cut(hard)：短的原样，不加「…」", P.cut("很短的一句", 14, hard=True) == "很短的一句")
    mod = P.cut("按 14:01 电话里答应的，到抖音订单里取消那笔退货单", 14, hard=True)
    check("第5条 cut(hard)：「按…答应的，」这种修饰前半句也不再整句留着，硬截到 ≤ 14", len(mod) <= 14 and mod.endswith("…"), repr(mod))
    early = P.cut("好的，我把账号升级补差价的金额整理成一张表格发给你", 14, hard=True)
    check("第5条 cut(hard)：标点太靠前（只留 2 个字）时不在那里收，硬截", len(early) <= 14 and early.endswith("…") and len(early) >= 10, repr(early))
    sh = P.shrink(SUMMARY_A, 14, hard=True)
    check("第5条 shrink(hard)：先去括号再硬截，总长 ≤ 14，末尾「…」", len(sh) <= 14 and sh.endswith("…") and "（" not in sh, repr(sh))
    check("第5条 cut(hard)：上限很小也不出错（cap=2 → 1 字加「…」；cap=1 → 1 字）", P.cut(LONG, 2, hard=True) == "我…" and len(P.cut(LONG, 1, hard=True)) <= 1)
    tail = P.cut("甲" * 12 + "。" * 3 + "乙" * 30, 14, hard=True)
    check("第5条 cut(hard)：硬截处前面是标点时不留标点再加「…」", not re.search(r"[，。；、：]…$", tail), repr(tail))


# ================================================================ 二、AI 替你办 / 在等别人的每一行
def test_硬截_最高档_AI替你办行不超上限():
    cap = P.AI_CAPS[len(P.TRIM_LEVELS) - 1]
    check("第5条 前提：最高档（第 9 档）AI 行上限是 14 字", cap == 14, str(cap))
    rows = {
        "已备好": {"state": "已备好", "kind": "待办", "summary": SUMMARY_A, "text": "x"},
        "已设提醒": {"state": "已设提醒", "kind": "提醒", "summary": "10-26 提醒你：" + REMIND_TEXT, "text": "x"},
        "AI 在办": {"state": "在办", "kind": "查资料", "text": "x", "action": {"kind": "查资料", "question": DOING_Q, "scope": "近 7 天微信"}},
        "没办成": {"state": "没办成", "kind": "查资料", "text": FAIL_TEXT, "summary": FAIL_NOTE},
        "等你同意": {"state": "等你同意", "kind": "发消息", "text": "x", "action": {"kind": "发消息", "to": "某同学", "channel": "微信", "when": "2026-10-23", "message": SEND_MSG}},
    }
    for name, r in rows.items():
        soft = P.ai_line(r, cap, 3 if name == "等你同意" else None)
        hard = P.ai_line(r, cap, 3 if name == "等你同意" else None, hard=True)
        sf, hf = frags(("" if name == "等你同意" else "· ") + soft), frags(("" if name == "等你同意" else "· ") + hard)
        check(f"第5条 ai_line {name}：默认（不硬截）仍有超过 14 字的整句（旧行为，低档要的「话写完整」）", any(len(x) > cap for x in sf), str(sf))
        check(f"第5条 ai_line {name}（hard）：每一段都 ≤ 14 字（含「…」）", all(len(x) <= cap for x in hf) and any(x.endswith("…") for x in hf), str(hf))


def test_硬截_整体_最高档仍超预算时AI行硬截且不超600():
    """10-20 晚的形状：整套档位走完正文还有 641 字。旧代码在第 9 档停下，AI 两行各 77 字撑爆；现在必须落进预算。"""
    ed, led = edit_doc(wait=False), ledger()
    with agent_on():
        rep = {}
        md, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=600, report=rep, ledger=led)      # 短版（给了预算）的砍法；默认 10-22 起是完整版
        rep_big = {}
        md_big, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=100000, report=rep_big, ledger=led)
    check("第5条 整体：正文可见字数 ≤ 600（旧代码 9 档走完仍超预算，停在第 9 档）", rep["chars"] <= 600 and not rep["over_budget"], str(rep))
    check("第5条 整体：visible_len 与报告一致（「…」算 1 个字）", P.visible_len(md, URL) == rep["chars"])
    check("第5条 整体：报告里记着这次硬截了", rep.get("hard_cut") is True, str(rep))
    secs = sections(md)
    lv = rep["trim_level"]
    bad = [(ln, x) for ln in secs["AI 替你办"] for x in frags(ln) if len(x) > P.AI_CAPS[lv]]
    check(f"第5条 整体：「AI 替你办」每一行都 ≤ 所在档（第 {lv} 档）的上限，旧代码 67/70 字", secs["AI 替你办"] and not bad, str(bad))
    check("第5条 整体：硬截的行末尾是「…」", all(frags(ln)[0].endswith("…") for ln in secs["AI 替你办"] if len(frags(ln)[0]) >= P.AI_CAPS[lv]), str(secs["AI 替你办"]))
    check("第5条 整体：预算足够时（budget=100000）完全不硬截，第 0 档，整句都在、没有「…」，也没有 hard_cut 字段",
          rep_big["trim_level"] == 0 and "hard_cut" not in rep_big and P.shrink(SUMMARY_A, P.AI_CAPS[0]) in md_big and len(P.shrink(SUMMARY_A, P.AI_CAPS[0])) > 14 and "…" not in md_big, str(rep_big))
    check("第5条 整体：agent_reported 仍记着写过的已备好（发布成功后记上已报告）", rep.get("agent_reported") == ["L20261020-07"], str(rep.get("agent_reported")))


def test_硬截_预算为0时走到最高档_每行都不超上限():
    """budget=0 → 走完软的 10 档，再走硬的 10 档，都超，停在最高档；这时 AI 的每一行都得 ≤ 14。多放几类行（等你同意、没办成、在办、已设提醒）。"""
    ed, led = edit_doc(wait=True, send=True, doing=True), ledger(with_fail=True)
    with agent_on():
        rep = {}
        md, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=0, report=rep, ledger=led)
    check("第5条 budget=0：停在最高档（第 9 档），报告硬截、仍超预算（预算 0 不可能满足）", rep["trim_level"] == len(P.TRIM_LEVELS) - 1 and rep.get("hard_cut") is True and rep["over_budget"], str(rep))
    secs = sections(md)
    lines = secs["AI 替你办"]
    check("第5条 budget=0：最高档放 2 条 AI 行（AI_MAX），第一条是等你同意", len(lines) == P.AI_MAX[9] and "等你同意" in lines[0], str(lines))
    fr = [(ln, x) for ln in lines for x in frags(ln)]
    check("第5条 budget=0：每一段都 ≤ 14 字（含「…」）", all(len(x) <= 14 for _, x in fr), str([(x, len(x)) for _, x in fr if len(x) > 14]))
    check("第5条 budget=0：最高档不写「在等别人」（WAIT_MAX[9]=0）", secs["在等别人"] == [])
    check("第5条 budget=0：等你同意的登记（advice_items，回复「2 同意」靠它对上）以最后一遍（硬截那遍）为准，不重复、不丢", [(x["n"], x["judge_id"]) for x in rep.get("advice_items", [])] == [(2, "C2")], str(rep.get("advice_items")))
    check("第5条 budget=0：「放不下」的条数照旧记在最后一行", "条 AI 代办或在等别人的放不下" in md)


def test_硬截_在等别人行():
    """中间档里「在等别人」还有行（WAIT_MAX 5~7 档是 1 条）：硬截要同样管到它。直接按档渲染，不走预算循环。"""
    ed, led = edit_doc(wait=True), ledger()
    with agent_on():
        todo = [t for t in ed["todos"] if t["text"] == WAIT_TEXT][0]
        for cap in (14, 20, 22):
            soft = P.todo_line(todo, cap=cap, with_when=False)
            hard = P.todo_line(todo, cap=cap, with_when=False, hard=True)
            fs, fh = frags("· " + soft), frags("· " + hard)
            check(f"第5条 在等别人（上限 {cap}）：默认整句留着（{len(fs[0])} 字），hard 后 ≤ {cap} 字含「…」", len(fs[0]) > cap and len(fh[0]) <= cap and fh[0].endswith("…"), f"{fs} {fh}")
        found = None
        for budget in range(700, 500, -2):          # 找一个硬截落在「在等别人」那行真被截了的预算（WAIT_MAX>0 的档，上限 < 28 字），整条流程走一遍
            rep = {}
            md, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=budget, report=rep, ledger=led)
            wl_ = sections(md)["在等别人"]
            if rep.get("hard_cut") and wl_ and frags(wl_[0])[0].endswith("…"):
                found = (budget, rep, md)
                break
        check("第5条 在等别人：整条流程里有一个预算会让「在等别人」那行被硬截", found is not None)
        if found:
            budget, rep, md = found
            wl, al = sections(md)["在等别人"], sections(md)["AI 替你办"]
            cap = P.AI_CAPS[rep["trim_level"]]
            check(f"第5条 在等别人（整条流程，预算 {budget}，第 {rep['trim_level']} 档）：在等别人那行 ≤ {cap} 字且末尾「…」，AI 替你办各行也 ≤ {cap}",
                  all(len(x) <= cap for ln in wl + al for x in frags(ln)) and frags(wl[0])[0].endswith("…") and not rep["over_budget"], str((wl, al, rep)))
        base = P.todo_line(todo, cap=60, with_when=False)
        check("第5条 在等别人：todo_line 默认参数、cap 够长时和以前一字不差", base == "[等对方] 某某乙：**" + WAIT_TEXT + "**" and "…" not in base, base)


# ================================================================ 低档既有行为不能变
def test_硬截_低档不破坏_话写完整():
    ed, led = edit_doc(wait=True, send=True, doing=True), ledger(with_fail=True)
    with agent_on():
        rep = {}
        md, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=100000, report=rep, ledger=led)
    secs = sections(md)
    check("第5条 低档（第 0 档）：预算够时「AI 替你办」整句都在、不加「…」", rep["trim_level"] == 0 and "hard_cut" not in rep and "…" not in md, str(rep))
    check("第5条 低档：等你同意的话（没有标点，41 字）整句留着", f"「{SEND_MSG}」" in md, md)
    # 软的档位就进得了预算的（只差几个字）：不该为了「更短」去硬截
    ed2 = edit_doc(wait=False)
    with agent_on():
        rep_a, rep_b = {}, {}
        md_a, _ = P.feishu_markdown_edit(DAY, "night", None, ed2, URL, [], budget=100000, report=rep_a, ledger=ledger())
        md_b, _ = P.feishu_markdown_edit(DAY, "night", None, ed2, URL, [], budget=rep_a["chars"] - 10, report=rep_b, ledger=ledger())
    check("第5条 低档：只差几个字时由软的档位解决（砍地点之类），不硬截，AI 行仍是整句、没有「…」",
          0 < rep_b["trim_level"] < len(P.TRIM_LEVELS) and "hard_cut" not in rep_b and not rep_b["over_budget"] and "…" not in md_b
          and P.shrink(SUMMARY_A, P.AI_CAPS[rep_b["trim_level"]]) in md_b, str(rep_b))


def test_硬截_既有调用点不受影响():
    check("第5条 调用点：首句 cut(headline, 40) 默认不硬截（长标题整句留着）", len(P.cut("一" * 60, 40)) == 60)
    t = {"result": "二" * 60, "summary": "", "title": "t"}
    check("第5条 调用点：thread_result（今天的事的 result）仍整句留着、不加「…」", P.thread_result(t) == "二" * 60)
    check("第5条 调用点：first_sentences 默认行为不变", P.first_sentences("三" * 80) == "三" * 80)
    ed = edit_doc(wait=True, send=True, doing=True)
    with agent_on():
        rep = {}
        a, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=0, report=rep, ledger=ledger(with_fail=True))
    head, tail = a.split("**AI 替你办**")[0], a.split("**要你确认**")[1]
    check("第5条 调用点：硬截只动「AI 替你办」「在等别人」，标题、今天的事、要你做的、要你确认里没有「…」（这一份确实硬截了）", rep.get("hard_cut") is True and "…" not in head and "…" not in tail, head[-200:])


# ================================================================ 三、去重
SAID = [{"day": "2026-10-20", "time": "15:05", "message_id": "manual-20261020-3",
         "text": "国网短信里户号尾号 1111 的是本人搬走的旧居的电表，不归本人缴，这个户号的余额提醒不用列待办；本人现在住的户号尾号是 2222，这个才归他缴。"}]


def test_去重_本人当天说过的不再列():
    said = P.owner_said_texts(DAY, SAID)
    check("第5条B owner_said_texts：本人当天自己的话取 text，day/time 对得上才算", said == [SAID[0]["text"]], str(said))
    other = [dict(SAID[0], day="2026-10-19"), dict(SAID[0], day="2026-10-21", time="2026-10-21 09:00"), dict(SAID[0], kind="tag", text="【网页标签】x 1111 2222"), {"text": ""}, "坏记录"]
    check("第5条B owner_said_texts：别的日子、网页标签（kind=tag）、空话、坏记录都不算", P.owner_said_texts(DAY, other) == [], str(P.owner_said_texts(DAY, other)))
    check("第5条B owner_said_texts：time 是 YYYY-MM-DD HH:MM 时以它为准（飞书回复），day 是他说的是哪天",
          P.owner_said_texts(DAY, [dict(SAID[0], day="2026-10-19", time="2026-10-20 08:00")]) == [SAID[0]["text"]])
    ms = int(time.mktime(time.strptime("2026-10-20 15:05", "%Y-%m-%d %H:%M"))) * 1000
    check("第5条B owner_said_texts：time 是毫秒时间戳（会话里手写的）按它的日期算", P.owner_said_texts(DAY, [{"time": str(ms), "text": "x"}]) == ["x"] and P.owner_said_texts(DAY, [{"time": str(ms + 86400000 * 2), "text": "x", "day": DAY}]) == [])
    check("第5条B said_covers（应去）：摘要里 ≥2 个不同的 ≥3 位数字他当天都说过（1111、2222）", P.said_covers(SUMMARY_A, said) is True)
    check("第5条B said_covers（不应去）：只重合 1 个数字", P.said_covers("尾号 1111 的电表欠费 305 元，已经帮你查到", said) is False)
    check("第5条B said_covers（不应去）：摘要没有数字", P.said_covers("草稿已备好，口气随和，留了见面时间让你填", said) is False)
    check("第5条B said_covers（不应去）：重合的是年份、两位数字，不算", P.said_covers("2026 年 10 月 20 日有 12 户", ["他说 2026 年 10 月 20 日有 12 户"]) is False)
    check("第5条B said_covers（不应去）：本人没说过（空列表）", P.said_covers(SUMMARY_A, []) is False)
    check("第5条B said_covers（不应去）：摘要里有 2 个数字但他只说过其中 1 个", P.said_covers(SUMMARY_A, ["尾号 1111 是旧居"]) is False)
    check("第5条B said_covers（不应去）：数字是更长号码的一部分不算重合（11112222 里的 1111）", P.said_covers(SUMMARY_A, ["号码 11112222 和 22223333"]) is False)


def test_去重_飞书里不列并记上已报告():
    ed, led = edit_doc(wait=False), ledger()
    said = P.owner_said_texts(DAY, SAID)
    with agent_on():
        rep0, rep1, rep2 = {}, {}, {}
        md0, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=100000, report=rep0, ledger=led)
        md1, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=100000, report=rep1, ledger=led, owner_said=said)
        md2, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=100000, report=rep2, ledger=led, owner_said=["他说过别的事 5555 和 6666"])
    check("第5条B 不传 owner_said：已备好那行在（前提）", "已备好（待办）：尾号 1111" in md0, md0)
    check("第5条B 传了本人当天的话：已备好那行不再列；同节的「已设提醒」不受影响", "已备好" not in md1 and "尾号 1111" not in md1 and "已设提醒：10-26 提醒你" in md1, md1)
    check("第5条B 去掉后记上已报告（明天不再冒出来），报告里写明是因为本人已说过", rep1.get("agent_reported") == ["L20261020-07"] and rep1.get("said_skipped") == ["L20261020-07"], str(rep1))
    check("第5条B 不传时 said_skipped 不出现；传了无关的话也不去", "said_skipped" not in rep0 and md2 == md0 and "said_skipped" not in rep2, str(rep2))
    check("第5条B 去掉后正文不增反减", P.visible_len(md1, URL) < P.visible_len(md0, URL))
    ed_on = edit_doc(wait=False)
    with features_off():
        mdf, _ = P.feishu_markdown_edit(DAY, "night", None, ed_on, URL, [], budget=100000, ledger=led, owner_said=said)
    with agent_on():
        rep3 = {}
        md3, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=100000, report=rep3, ledger=led, owner_said=[])
    check("第5条B 传空列表 = 不去重，和不传一字不差", md3 == md0)
    check("第5条B 开关（agent_todo）关着：没有这一节，传不传 owner_said 都和以前一样", "AI 替你办" not in mdf)


@contextlib.contextmanager
def features_off():
    old_path = features.PATH
    fp = os.path.join(TMP, f"off{time.time_ns()}.json")
    json.dump({"edit": True, "learn": True, "judge": True}, open(fp, "w"))
    features.PATH = fp
    try:
        yield
    finally:
        features.PATH = old_path

def test_完整版_默认不限字数():
    """本人 2026-10-22：正文不需要 600 字的限制。默认 budget=None：不砍档、不硬截、没有「…」，决定照固定顺序先列，AI 代办和在等别人全列。"""
    ed, led = edit_doc(wait=True), ledger()
    with agent_on():
        rep = {}
        md, _ = P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], report=rep, ledger=led)
        rep600 = {}
        P.feishu_markdown_edit(DAY, "night", None, ed, URL, [], budget=600, report=rep600, ledger=led)
    check("完整版：默认不限字数，报告 budget=None、trim_level=F、没超预算、没硬截", rep["budget"] is None and rep["trim_level"] == P.FULL and not rep["over_budget"] and not rep.get("hard_cut"), str(rep))
    check("完整版：没有「…」", "…" not in md, md)
    check("完整版：比 600 字短版长（短版砍掉的都在）", rep["chars"] > rep600["chars"], f"{rep['chars']} vs {rep600['chars']}")



def main():
    for fn in (test_硬截_默认行为不变_话写完整, test_硬截_hard_cut, test_硬截_最高档_AI替你办行不超上限, test_硬截_整体_最高档仍超预算时AI行硬截且不超600,
               test_硬截_预算为0时走到最高档_每行都不超上限, test_硬截_在等别人行, test_硬截_低档不破坏_话写完整, test_硬截_既有调用点不受影响,
               test_去重_本人当天说过的不再列, test_去重_飞书里不列并记上已报告, test_完整版_默认不限字数):
        guarded(fn)
    shutil.rmtree(TMP, ignore_errors=True)
    print("全部通过" if not FAILS else f"失败 {len(FAILS)} 项")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
