"""test_ask_rules：核对 2026-10-20 改的「拿不准就问」的规矩（不让 AI 把查得到、或答案不改变要做的事的问题推给本人）。
  一、提示词：verify / common / cross / compose / edit / judge* 里不再有「拿不准就交给本人」的话；compose、edit 写明默认 0 个问题、
     能成为问题的条件，和仍然要问的那几类（回不回某人、花钱买什么、项目做不做、换不换凭证）；问题要带猜测和依据
  二、edit.py：questions 多了 guess（最佳猜测和依据）；旧格式（没有 guess）照常，只多一条警告，不丢问题；渲染、飞书里带上猜测
  三、publish.question_strings：有 guess 带「我猜：…」，没有就和以前一字不差（存进 pushes.json 的"当时问了什么"也是它）
  四、网页：页面脚本里问题带 guess，语法对（node 在才查）
  五、understand.degraded_note：不再让成稿把缺口塞进「要问本人的」
不读硬盘上的真数据、不调模型。
  cd scripts && python3 -m skel.test_ask_rules
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import copy
import os
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="skel-ask-rules-test-")
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")           # 时间线目录用临时的，别往默认数据目录里写
os.environ.setdefault("PHONE_ID", "main")
from skel import edit as E  # noqa: E402
from skel import publish as P  # noqa: E402
from tl import view  # noqa: E402

PDIR = os.path.join(SCRIPTS, "skel", "prompts")


def prompt(name):
    return open(os.path.join(PDIR, name), encoding="utf-8").read()


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        check.failed += 1


check.failed = 0

COMP = {"decisions": [{"text": "周日培训不做", "time": "11:32", "with": "对方", "src": "B04", "quote": "那就确定不做", "ids": ["a1"]}],
        "todos": [{"text": "把钱转给对方，每号每月 200 元", "who": "本人", "when": "", "kind": "承诺", "src": "微信", "quote": "我把钱转给他", "ids": ["a3"]}]}


def good(questions):
    return E.norm_edit({
        "headline": "一句话", "threads": [
            {"id": "T1", "title": "培训取消", "time": "10:26–11:44", "place": "公司", "who": "对方", "summary": "定了不做。", "result": "周日培训不做", "anchor": "11:32", "steps": [], "level": "main", "ids": ["a1"]},
            {"id": "T3", "title": "账号费用", "time": "17:15–19:54", "place": "微信", "who": "对方", "summary": "定了每号 200。", "result": "账号每号每月 200 元", "anchor": "17:30", "steps": [], "level": "main", "ids": ["a3"]}],
        "decisions": [{"text": "周日培训不做", "thread": "T1", "time": "11:32", "with": "对方", "src": "B04", "quote": "那就确定不做", "ids": ["a1"], "status": "定了", "show": True, "fold_reason": ""}],
        "todos": [{"text": "把钱转给对方，每号每月 200 元", "thread": "T3", "who": "本人", "when": "", "kind": "承诺", "src": "微信", "quote": "我把钱转给他", "ids": ["a3"], "show": True, "fold_reason": "", "ledger_id": ""}],
        "questions": questions, "ledger": [], "people": [], "misc": []})


def section(text, start, end=None):
    a = text.index(start)
    b = text.index(end, a) if end else len(text)
    return text[a:b]


def main():
    # ============================================================ 一、提示词
    v, c, cr, cp, ed_md = prompt("verify.md"), prompt("common.md"), prompt("cross.md"), prompt("compose.md"), prompt("edit.md")
    check("verify：不再强制「仍拿不准要问本人的」一节，改成「仍没核实的点」，写猜测和把握，没有就写无",
          "仍拿不准要问本人的" not in v and "## 仍没核实的点" in v and "没有就写「无」" in v and "把握（确定 / 大概 / 猜的）" in v and "不在这里变成给本人的问题" in v)
    check("verify：拿不准的先多读前后文、再 Grep，查得到就给结论", "再 Grep 一次，查得到就给结论" in v)
    check("verify：没核实的点要写「答案反过来会改变什么」（compose 没有工具，靠它判断要不要问）", "钱、对外承诺、账号凭证、本人接下来要做的事" in v and "不会改变" in v)
    check("common 第 5 条：拿不准写猜测和把握、默认按猜测办、不作为问题；不再「交给本人确认」",
          "交给本人确认" not in c and "默认按猜测办" in c and "不要把它当成要本人回答的问题" in c and "确定 / 大概 / 猜的" in c)
    check("cross：拿不准的对人写猜测、不再「列入要本人确认」；把握低的点标注答案反过来会不会改变钱、承诺、账号、要做的事",
          "列入「要本人确认」" not in cr and "不要列成要本人确认的事" in cr and "钱、对外承诺、账号凭证或本人接下来要做的事" in cr)

    # compose 与 edit：默认 0 个、两条件、仍然要问的那几类、三样写全
    cq = section(cp, "\nquestions 怎么写：")
    eq = section(ed_md, "三、问题（questions）", "四、挂着的事")
    for name, txt in (("compose", cq), ("edit", eq)):
        check(f"{name}：默认 0 个问题（空数组），宁缺勿滥", ("默认是 0 个" in txt and "给空数组" in txt) if name == "compose" else ("默认 0 个" in txt and "给空数组" in txt))
        check(f"{name}：能成为问题的条件写明——钱、对外承诺、账号凭证、或本人接下来要做的具体的事，而且材料里推不出",
              all(x in txt for x in ("钱（付款、收款、花费、报价）", "对外承诺", "账号或凭证", "接下来要做或不做的某件具体的事", "推不出答案")))
        check(f"{name}：自问「答对和答不对，哪一件会不一样」，说不出来就不问", "答「对」和答「不对」" in txt and "说不出来就不问" in txt)
        check(f"{name}：真正只有本人能定的四类仍然要问，并且问得窄（不矫枉过正）",
              all(x in txt for x in ("不要因为想少问就压掉", "要不要回复或接受某人的邀约、合作", "花钱买什么、走哪个渠道", "某个项目做不做", "更换某个密码或凭证")) and "问得窄" in txt)
        check(f"{name}：几个方案里选的写进待办正文，不写成「几选一」的问题", "几选一" in txt and "每个方案" in txt)
        check(f"{name}：新加的规矩里没有「…」（本人要完整句，模型会照着抄）", "…" not in txt)
    check("compose：questions 的格式要求带「答案会改变」和「我的猜测，依据」；最多 3 个（原来是 5 个）",
          "最多 5 个要本人确认的" not in cp and "最多 3 个" in cp and "答案会改变：" in cp and "我的猜测：" in cp and "时刻、原话" in cp)
    check("edit：questions 输出格式多了 guess；why 和 guess 都必填，缺一样就不问",
          '"guess":"' in ed_md and "把三样写全，缺一样就不问" in eq and "why 写答案会改变什么" in eq and "guess 写你的最佳猜测和依据" in eq)
    check("edit：候选里的问题要逐个重新过条件，不符合的删掉，猜测写进条目", "不要原样转出来" in eq and "按猜测办" in eq)
    check("edit：别的 AI 会话在等他拍板的、「交给 AI：做什么」的待办，拿不准也不转成问题", "由该会话找本人" in eq and "不改成问题" in eq and "不要改成问本人的问题" in ed_md)
    check("edit：拿不准办没办又不符合提问条件的待办，按最可能的情况处理；钱、承诺、账号凭证不按猜测折叠",
          "按猜测已办" in eq and "涉及钱、对外承诺、账号凭证的不按猜测折叠" in eq)
    check("edit：拿不准的决定写「未确认」，不写成定论（和问题一致）；不再是「拿不准就挂问题」", "拿不准，就把那条写成「未确认」并挂上问题" not in eq and "未确认" in eq)
    check("edit：不再说「核对结果」里能查（edit 这一步没有核对结果）", "核对结果里找" not in eq)
    check("edit：todos 的 30 字限制给「几个方案里选」的待办留了例外", "要本人在几个方案里选的除外" in ed_md)
    check("edit：涉及凭证、钱、承诺的拿不准项不并进别的决定的规矩还在（只是问题改成带猜测）", "不许并进别的决定写成定论，也不许丢" in ed_md and "带猜测的问题" in ed_md)
    check("judge：拿不准有没有做，要写最佳猜测和依据，不只写缺什么；钱、承诺、账号的继续挂不变", "最佳猜测（多半办了没有）" in prompt("judge.md") and "拿不准就继续挂" in prompt("judge.md"))
    check("judge_agent：不确定 AI 能不能办但一步能先做的，写 AI、做不成退回本人，不直接推给本人", "不要因为拿不准就直接推给本人" in prompt("judge_agent.md") and "不确定 AI 能不能办，也写本人" not in prompt("judge_agent.md"))
    check("learn：本人答「对」就是确认推送里的「我猜」，答「不对」以他说的为准", "我猜：" in prompt("learn.md") and "答「对」" in prompt("learn.md"))
    check("提示词里没有花括号占位符被误加（新加的话不含 { }）", all("{" not in x and "}" not in x for x in (cq, eq)))

    # ============================================================ 二、edit.py
    q_new = {"q": "要不要回复对方的合作邀约？", "thread": "T1", "about": "", "why": "回不回决定下周要不要排人手",
             "guess": "多半不回：14:57 本人说「精力做不了这个项目」"}
    ed = good([q_new])
    check("norm_edit：questions 带 guess", ed["questions"][0]["guess"] == q_new["guess"] and set(ed["questions"][0]) == {"q", "thread", "about", "why", "guess"})
    iss, _ = E.analyze(COMP, ed, [], {"a1", "a2", "a3"})
    check("analyze：问题有 why 和 guess，没有关于问题的警告", not [i for i in iss if i["code"] in ("question_why", "question_guess")] and not E.severe(iss), str([i["code"] for i in iss]))
    legacy = good([{"q": "钱转了吗？", "thread": "T3", "about": "", "why": "没转就是待办"}])
    check("旧格式（没有 guess 键）：guess 是空串，照常规整", legacy["questions"][0]["guess"] == "" and legacy["questions"][0]["q"] == "钱转了吗？")
    iss, _ = E.analyze(COMP, legacy, [], None)
    check("旧格式：多一条 question_guess 警告（只是警告，不是严重，不丢问题）",
          [i["sev"] for i in iss if i["code"] == "question_guess"] == ["warn"] and not E.severe(iss) and len(legacy["questions"]) == 1)
    as_str = good(["钱转了吗？"])
    check("更旧的格式（问题是字符串）：规整成带空 guess 的问题", as_str["questions"][0] == {"q": "钱转了吗？", "thread": "", "about": "", "why": "", "guess": ""})
    md = E.render_md("2026-10-14", "night", None, copy.deepcopy(ed), {"issues": [], "repairs": []})
    check("render_md：问题后面带「我猜：…」，两处（主线下、要你确认）都有", md.count("我猜：多半不回") == 2, md[:0])
    md0 = E.render_md("2026-10-14", "night", None, copy.deepcopy(legacy), {"issues": [], "repairs": []})
    check("render_md：旧格式的问题不多出「我猜」", "我猜" not in md0)
    # 带 guess 的问题照样挂得上、被修补规则管着：挂在已办的条目上仍然严重
    done = good([{"q": "退款通知了吗？", "thread": "T1", "about": "把钱转给对方", "why": "x", "guess": "多半已转"}])
    done["todos"][0].update(show=False, fold_reason="本人已办")
    iss, _ = E.analyze(COMP, done, [], None)
    check("带 guess 的问题挂在已办的待办上：仍是严重（规则没被绕开）", "question_on_done" in [i["code"] for i in iss if i["sev"] == "severe"])
    check("repair：被去掉的问题带着 guess 也能正常去掉", (lambda ed_: (E.repair(COMP, ed_, E.analyze(COMP, ed_, [], None)[0]), len(ed_["questions"]))[1])(done) == 0)

    # ============================================================ 三、publish
    ed["threads"][0]["title"] = "培训取消"
    qs = P.question_strings(ed)
    check("question_strings：有 guess → 「〔标题〕问题　我猜：…」", qs == [f"〔培训取消〕{q_new['q']}　我猜：{q_new['guess']}"], str(qs))
    legacy["threads"][1]["title"] = "账号费用"
    check("question_strings：没有 guess → 和以前一字不差", P.question_strings(legacy) == ["〔账号费用〕钱转了吗？"], str(P.question_strings(legacy)))
    URL = "http://127.0.0.1:8765/2026-10-14.html"
    md_f, qs_f = P.feishu_markdown_edit("2026-10-14", "night", None, ed, URL, [])
    check("飞书新格式：要你确认里带「我猜」，返回的问题字符串（存进 pushes.json）也带", "1. " + qs[0] in md_f and qs_f == qs, md_f[-300:])
    rep = {}
    P.feishu_markdown_edit("2026-10-14", "night", None, ed, URL, [], report=rep)
    check("飞书新格式：默认完整版（10-22 起不限字数），没超预算、没硬截", rep["budget"] is None and not rep["over_budget"] and not rep.get("hard_cut"), str(rep))
    wiki = "\n".join(P.wiki_body_edit("2026-10-14", "night", None, {"events": []}, ed, None))
    check("知识库日页：要你确认里带猜测和答案会改变什么", "我猜：多半不回" in wiki and "答案会改变：回不回决定下周要不要排人手" in wiki, wiki[-400:])

    # ============================================================ 四、网页
    js = view._DAY_JS
    check("网页脚本：问题带 guess 时多一行「我猜：」，没有 guess 的不多", "(q.guess?'<span class=\"why\">我猜：'+esc(q.guess)+'</span>':\"\")" in js)
    if shutil.which("node"):
        d = {"version": 1, "day": "2026-10-14", "phone": "main", "generated": "2026-10-14T12:00:00", "events": [], "links": [], "headline": "测试", "story": "", "core": [], "hours": {},
             "threads": [{"id": "T1", "title": "培训取消", "anchor": "09:30", "level": "main"}],
             "shown": {"decisions": [], "todos": [], "questions": [dict(q_new, title="培训取消")]}, "folded": {"decisions": [], "todos": []}}
        html = view.render_day(d, None, None)
        ok = True
        for k, m in enumerate(re.finditer(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", html, re.S)):
            fp = os.path.join(TMP, f"chk-{k}.js")
            open(fp, "w", encoding="utf-8").write(m.group(1))
            ok = ok and subprocess.run(["node", "--check", fp], capture_output=True).returncode == 0
        check("网页脚本语法（node --check）：带 guess 的问题的日页", ok and "我猜" in html)

    # ============================================================ 五、understand.degraded_note
    import understand as U
    run = U.Run("2026-09-10", None, "night", False)
    run.deg = {"missing_blocks": [{"start": "11:00", "end": "11:51", "why": "x"}]}
    note = U.degraded_note(run)
    check("降级说明：不再让成稿把缺口塞进「要问本人的」，改成按猜测写、注明把握", "放进「要问本人的」" not in note and "按最佳猜测写" in note and "11:00–11:51" in note and "不要把它们写成没动静" in note)

    # 压短不留半句：前半句只是修饰（「按…答应的」）时整句留着（10-20 回放里飞书出了「按 14:01 电话里答应的」）
    check("压短：前半句以「的」结尾的修饰不单独留下", P.shrink("按 14:01 电话里答应的，到抖音订单里取消那笔退货单", 14) == "按 14:01 电话里答应的，到抖音订单里取消那笔退货单")
    check("压短：前半句是「为了…」也整句留着", P.cut("为了赶上周五的发布，今晚先把封面定下来再交剪辑", 12) == "为了赶上周五的发布，今晚先把封面定下来再交剪辑")
    check("压短：前半句本身完整的照常在逗号处收住", P.cut("看完阿梅发来的产出分布，再定某游戏脚本做不做", 14) == "看完阿梅发来的产出分布")

    shutil.rmtree(TMP, ignore_errors=True)
    print("全部通过" if not check.failed else f"失败 {check.failed} 项")
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
