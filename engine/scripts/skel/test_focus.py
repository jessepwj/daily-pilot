"""test_focus：核对 plan 的「看点」（2026-10-17 加：定方向的模型把全天要找的事交代给逐块理解、串联、核对）和 rec_link 并进 cross 之后的材料。
全部在临时目录里跑，不碰外接硬盘上的真数据，不调模型。
  cd scripts && python3 -m skel.test_focus
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="focus-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
import understand as U  # noqa: E402
from skel import llm  # noqa: E402


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:200]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def test_norm_focus():
    raw = [{"what": "老刘有没有回复下午去他那边聊", "why": "账本 L20261017-01", "when": "12:20–12:40、14:00-15:30"},
           "只给一句话的看点",
           {"what": "  ", "why": "空的不要"},
           {"what": "时段写不出", "when": "下午"},
           42]
    got = U.norm_focus(raw)
    check("看点规整：空的、不是对象也不是字符串的丢掉；字符串当 what", [f["what"] for f in got] == ["老刘有没有回复下午去他那边聊", "只给一句话的看点", "时段写不出"], got)
    check("看点规整：when 里的几段时刻都认出来（– 和 - 都行），结束时刻算到那一分钟结束", got[0]["spans"] == [[12 * 3600 + 20 * 60, 12 * 3600 + 41 * 60], [14 * 3600, 15 * 3600 + 31 * 60]], got[0]["spans"])
    check("看点规整：when 认不出就没有时段（只当全天的线索），原文留着", got[2]["spans"] == [] and got[2]["when"] == "下午", got[2])
    check("看点规整：最多 FOCUS_MAX 条", len(U.norm_focus([{"what": f"第{k}条"} for k in range(30)])) == U.FOCUS_MAX)
    check("看点规整：已经规整过的再规整一遍不变（夜里沿用中午的看点）", U.norm_focus(got) == got)
    check("看点规整：没有 focus（旧的 01_plan.json）就是空列表", U.norm_focus(None) == [] and U.norm_focus("x") == [])


def test_focus_text():
    plan = {"focus": U.norm_focus([{"what": "老刘有没有回复", "why": "账本挂着", "when": "12:20–12:40"}, {"what": "和老陈定了什么", "when": ""}])}
    b_in = {"ranges": [["12:12:03", "12:30:00"]]}
    b_out = {"ranges": [["08:00:00", "09:00:00"]]}
    t_in, t_out, t_all = U.focus_text(plan, b_in), U.focus_text(plan, b_out), U.focus_text(plan)
    check("看点进提示词：时段落在这一块的标【可能就在这一块】，不在的不标", "1. 【可能就在这一块】老刘有没有回复" in t_in and "【可能就在这一块】" not in t_out, t_in)
    check("看点进提示词：依据、大约几点都写上；没时段的不写「大约」", "（依据：账本挂着）（大约 12:20–12:40）" in t_all and "2. 和老陈定了什么\n" not in t_all and t_all.rstrip().endswith("2. 和老陈定了什么"), t_all)
    check("看点进提示词：说明是线索不是结论、没有就照实说没有", "是线索不是结论" in t_all and "照实说没有" in t_all)
    check("没有看点：空串（提示词和以前一字不差）", U.focus_text({}) == "" and U.focus_text({"focus": []}, b_in) == "")


def test_prompts_have_focus():
    for name in ("block.md", "cross.md", "verify.md"):
        body = U.read(os.path.join(U.PROMPTS, name))
        check(f"{name} 里有 {{focus}} 占位符（cross、verify、block 都照看点找）", "{focus}" in body)
    plan_md = U.read(os.path.join(U.PROMPTS, "plan.md"))
    check("plan.md：要看点（focus）、导读 2 到 4 句，JSON 示例里有 focus", "看点（focus）" in plan_md and "2 到 4 句" in plan_md and '"focus":[{"what"' in plan_md)
    check("rec_link 这一步没了：STEPS、FUNCS、配置里都没有，提示词文件也删了",
          "rec_link" not in U.STEPS and "rec_link" not in U.FUNCS and "rec_link" not in llm.load_config()["steps"] and not os.path.exists(os.path.join(U.PROMPTS, "rec_link.md")))
    check("other 和 block 同一阶段（other 不等 plan、block 的结果）", ["block", "other"] in U.STAGES)


def test_cross_material():
    day = "2026-09-05"
    run = U.Run(day, None, "night", False)
    os.makedirs(run.p("blocks"), exist_ok=True)
    plan = {"overview": "o", "focus": [], "skip": [], "blocks": [{"id": "B01", "ranges": [["08:00:00", "09:00:00"]], "kind": "ambient", "title": "t", "guide": "g", "who_hint": ""}]}
    json.dump(plan, open(run.p("01_plan.json"), "w"), ensure_ascii=False)
    open(run.p("blocks", "B01.note.md"), "w").write("# 块 B01\n笔记内容 B01\n")
    open(run.p("02_其他线.note.md"), "w").write("其他线笔记")
    mat = U.cross_material(run)
    check("cross 材料：直接带各块笔记（不再有录音串联一节）", "## 各块笔记（按时间" in mat and "笔记内容 B01" in mat and "录音串联" not in mat, mat[:300])
    check("cross 材料：其他线笔记照旧在", "## 其他线笔记" in mat and "其他线笔记" in mat)
    fb = U.cross_fallback(run)
    check("cross 降级：原料里各块笔记只出现一次（不再另附一份「原样」）", fb.count("笔记内容 B01") == 1 and fb.startswith("（串联这一步没成功"), fb[:200])


def test_excluded_ads():
    """2026-10-23：微信线判成广告没收进摘要的会话，名字和一句话接在微信线摘要后面给串联看（马会长的通知被误判成广告漏了）。"""
    day = "2026-09-07"
    root = os.path.join(TMP, "个人记录")
    for sub in ("摘要", "覆盖"):
        os.makedirs(os.path.join(root, "微信", sub), exist_ok=True)
    open(os.path.join(root, "微信", "摘要", f"{day}.md"), "w").write("# 微信摘要\n\n- 和方来约后天见\n")
    cov_path = os.path.join(root, "微信", "覆盖", f"{day}.json")
    cov = {"excluded_names": {"广告推送": [{"name": "海边小马tom", "n": 1, "gist": "群发式消息，称呼为「亲爱的TGO成都会员」，向会员征集公司 logo", "reason": "模型判为广告/推送，本人未回应"},
                                          {"name": "婷婷", "n": 2, "gist": "推销课程", "reason": "模型判为广告/推送，本人未回应", "history": {"total": 603, "me": 3, "days": 323}}]}}
    json.dump(cov, open(cov_path, "w"), ensure_ascii=False)
    saved = U.ROOT
    U.ROOT = root
    try:
        run = U.Run(day, None, "night", False)
        path, text = U.line_summary(run, "微信")
        _, text_pc = U.line_summary(run, "电脑")
        cov["excluded_names"]["群@所有人带要求"] = [{"name": "某协会成员川西自驾群", "n": 1, "gist": "今晚川西自驾报名截止，抓紧报名哟"}]
        json.dump(cov, open(cov_path, "w"), ensure_ascii=False)
        _, text_atall = U.line_summary(run, "微信")
        json.dump({"excluded_names": {"广告推送": [], "群@所有人带要求": cov["excluded_names"]["群@所有人带要求"]}}, open(cov_path, "w"), ensure_ascii=False)
        _, text_atall_only = U.line_summary(run, "微信")
        os.remove(cov_path)
        _, text_nocov = U.line_summary(run, "微信")
    finally:
        U.ROOT = saved
    check("微信线摘要后面接上判成广告没收的会话：名字、一句话、怎么处理", "和方来约后天见" in text and "海边小马tom（1 条）：群发式消息" in text and "截止时间" in text, text)
    check("带往来历史的写出总条数、本人发过几条、天数；不带的不多写", "婷婷（2 条；往来 603 条，本人发过 3 条，323 天）：推销课程" in text and "海边小马tom（1 条）：" in text, text)
    check("没有 @所有人带要求时不出那一节", "@所有人" not in text, text)
    check("群 @所有人 带要求的单列一节：群名、条数、那条的话", "某协会成员川西自驾群（被丢的 @所有人 1 条）：今晚川西自驾报名截止" in text_atall and "婷婷" in text_atall, text_atall)
    check("只有 @所有人带要求、没有广告时也接上，不出广告那一节", "川西自驾报名截止" in text_atall_only and "判为广告" not in text_atall_only, text_atall_only)
    check("别的线不接；电脑线没摘要照旧是「未交」", text_pc == "未交", text_pc)
    check("没有覆盖说明或没有广告会话：摘要原样（只规整结尾换行）", text_nocov == "# 微信摘要\n\n- 和方来约后天见\n", repr(text_nocov))


def test_plan_context():
    run = U.Run("2026-09-06", None, "night", False)
    ctx = U.plan_context(run)
    check("plan 材料附加：账本空、前几天没有结论时是空串（不报错）", ctx == "", ctx[:100])


if __name__ == "__main__":
    for fn in (test_norm_focus, test_focus_text, test_prompts_have_focus, test_cross_material, test_excluded_ads, test_plan_context):
        print(f"\n== {fn.__name__}")
        fn()
    print("\n失败 %d 项" % check.failed if check.failed else "\n全部通过")
    sys.exit(1 if check.failed else 0)
