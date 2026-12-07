"""test_channel：通知谁、用什么渠道（2026-10-21 第 6 条）。
起因（10-20）：本人说「到时候你就直接给我发飞书提醒我」，是用飞书提醒本人自己；成稿 / 研判却写成「本人要求到时直接发飞书提醒他」（他 = 陆远，软件合买群里的海外同学，公司外的人，平时在微信聊），
本人 10-21 08:50 在网页指出。规矩已学到（rules_learned.md 末尾 10-21 那条）：飞书只发得到本人和公司内的人；公司外的人走平时聊天的渠道（多半是微信）；「提醒我」的对象是本人。
  一、提示词：研判（judge.md 第 13 条）、AI 代办补充（judge_agent.md）、edit 的 AI 代办规则（edit_judge_agent.md）、成稿（compose.md）都写明；关着 AI 代办时研判补充段仍是空串
  二、代码：agent_todo.channel_problem / norm_action——渠道是飞书、收件人不是本人也不是名册里的公司内的人 → 丢掉这条动作，原因记进 judge 的 ai_action_dropped；
      本人（本人、我、名册 kind=self）、名册 relation 写着合伙人 / 同事 / 同在公司的人，飞书照放；微信、渠道缺省（=微信）不受影响
全在临时目录和内存里，名册用临时文件（SKEL_REGISTRY），不调模型。
  cd scripts && python3 -m skel.test_channel
"""
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
TMP = tempfile.mkdtemp(prefix="channel-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
REG = os.path.join(TMP, "registry.jsonl")
os.environ["SKEL_REGISTRY"] = REG
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)

import understand as U  # noqa: E402
from skel import agent_todo as A  # noqa: E402
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402

FAILS = []
DAY = "2026-10-20"
BASE = {"kind": "person", "aliases": [], "asr_variants": [], "relation": "", "wechat": [], "contact_ids": [], "wiki_main": None, "merged_stems": [], "status": "确认", "first_seen": "2026-10-01", "sources": {}}
ROWS = [dict(BASE, id="p-0001", name="林知", kind="self", aliases=["本人", "知哥"]),
        dict(BASE, id="p-0004", name="老陈", relation="本人合伙人：同在公司（总部）办公，一起吃饭谈业务"),
        dict(BASE, id="p-0176", name="阿梅", relation="老陈介绍的「我们的技术负责人」，在微信群里和本人谈脚本"),
        dict(BASE, id="p-0181", name="陆远", aliases=["海外同学"], relation="老陈的朋友、在国外留学；在「软件合买群」里用他的境外账号帮大家开通订阅，本人付钱给他")]
with open(REG, "w", encoding="utf-8") as f:
    for r in ROWS:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {str(info)[:300]}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def send(to, channel="飞书", **kw):
    d = {"kind": "发消息", "to": to, "when": "2026-10-26", "message": "升级高级版的差价是多少，我这边转给你"}
    if channel is not None:
        d["channel"] = channel
    d.update(kw)
    return d


def t_prompts():
    jp = J.read(os.path.join(J.HERE, "prompts", "judge.md"))
    check("研判提示词（judge.md）有第 13 条：飞书只发得到本人和公司内的人、公司外走平时聊天渠道、「提醒我」对象是本人", "13. 提醒谁、用什么渠道" in jp and "飞书只发得到本人和公司内的人" in jp and "多半是微信" in jp and "提醒的对象是本人自己" in jp)
    check("研判提示词：写明三样（谁来提醒、提醒谁、什么渠道），拿不准写微信", "谁来提醒、提醒谁" in jp and "拿不准写微信" in jp)
    check("研判提示词：占位符 {day} 等没被动，示例 JSON 还在", "{day}" in jp and '{"items":[{"id":"C1"' in jp)
    ja = J.read(os.path.join(J.HERE, "prompts", "judge_agent.md"))
    check("AI 代办补充（judge_agent.md）：发消息的 channel 按平时渠道填、不给公司外的人写飞书、「提醒」永远是提醒本人", "不要给公司外的人写 channel=飞书" in ja and "提醒」这个动作的对象永远是本人" in ja)
    ea = J.read(os.path.join(J.HERE, "prompts", "edit_judge_agent.md"))
    check("edit 的 AI 代办规则（edit_judge_agent.md）：分清对象和渠道", "对象和渠道" in ea and "不要写成「发飞书提醒他」" in ea)
    cp = J.read(os.path.join(J.HERE, "prompts", "compose.md"))
    check("成稿提示词（compose.md）：待办里写清谁提醒谁、用什么渠道（10-20 那句「本人要求到时直接发飞书提醒他」是成稿写出来的）", "写清谁提醒谁、用什么渠道" in cp and "不要写成「发飞书提醒他」" in cp)
    run = U.Run(DAY, None, "noon", False)
    old = features.PATH
    try:
        fp = os.path.join(TMP, "f.json")
        features.PATH = fp
        json.dump({"edit": True, "learn": True, "judge": True, "agent_todo": False}, open(fp, "w"))
        check("AI 代办关着：研判的补充段还是空串（渠道的话只在 judge.md 本体里，补充段不多一个字）", J.rules_for_judge() == "")
        json.dump({"edit": True, "learn": True, "judge": True, "agent_todo": True}, open(fp, "w"))
        add = U.fill(J.rules_for_judge(), day=run.day, cutoff=run.cutoff_txt)
        check("AI 代办开着：补充段里有渠道的话，占位符填好了", "不要给公司外的人写 channel=飞书" in add and "{day}" not in add)
    finally:
        features.PATH = old


def t_behaviour():
    check("norm_action：飞书发给公司外的人（陆远）→ 丢掉这条动作（旧调用方式，不给 notes）", A.norm_action(send("陆远"), DAY) is None)
    notes = []
    check("norm_action：丢掉时原因记进 notes", A.norm_action(send("陆远"), DAY, notes=notes) is None and len(notes) == 1 and "公司内" in notes[0], str(notes))
    ok = A.norm_action(send("陆远", channel="微信"), DAY)
    check("norm_action：同一个人走微信 → 照常通过", ok is not None and ok["channel"] == "微信" and ok["to"] == "陆远")
    check("norm_action：渠道缺省（=微信）照常通过", (A.norm_action(send("陆远", channel=None), DAY) or {}).get("channel") == "微信")
    check("norm_action：旧叫法 微信跟进 照常认", (A.norm_action({"kind": "微信跟进", "to": "陆远", "when": "2026-10-26", "message": "x"}, DAY) or {}).get("kind") == "发消息")
    check("norm_action：飞书发给公司内的人（老陈）→ 通过，渠道原样写飞书", (A.norm_action(send("老陈"), DAY) or {}).get("channel") == "飞书")
    check("norm_action：飞书发给本人 → 通过", A.norm_action(send("本人"), DAY) is not None)
    check("norm_action：「提醒」这类动作不看渠道，不受影响", A.norm_action({"kind": "提醒", "when": "2026-10-26", "text": "今天要告诉陆远升级高级版"}, DAY) is not None)
    # judge.norm_item 整条：动作丢掉，建议还在，原因留痕
    item = {"id": "C9", "kind_of": "todo", "text": "约 10-26 告诉陆远升级高级版和补差价的金额", "who": "本人", "evidence": []}
    raw = {"id": "C9", "stage": "还剩", "remaining": "10-26 告诉陆远", "owner": "AI", "confidence": "高", "verdict": "建议接受",
           "advice": {"do": "10-26 给陆远发一条飞书说升级高级版的差价", "why": "他在美国", "basis": [{"src": "录音", "quote": "一个星期左右我跟你说就行"}],
                      "ai_action": send("陆远", message="升级高级版的差价是 xx，你看一下")}}
    r = J.norm_item(raw, item, DAY, "录音：一个星期左右我跟你说就行", agent=True)
    check("研判规整：飞书发给公司外的人 → 没有 ai_action，owner 退回按阶段（本人），原因在 ai_action_dropped", "ai_action" not in (r.get("advice") or {}) and r.get("owner") == "本人" and "公司内" in r.get("ai_action_dropped", ""), str(r))
    raw2 = dict(raw, advice=dict(raw["advice"], ai_action=send("陆远", channel="微信")))
    r2 = J.norm_item(raw2, item, DAY, "录音：一个星期左右我跟你说就行", agent=True)
    check("研判规整：同一条改成微信 → ai_action 在，owner=AI，没有 ai_action_dropped", r2["advice"].get("ai_action", {}).get("channel") == "微信" and r2.get("owner") == "AI" and "ai_action_dropped" not in r2, str(r2))


def t_code():
    check("channel_problem：飞书 + 公司外的人（陆远）→ 有原因", "公司内" in A.channel_problem("陆远", "飞书"), A.channel_problem("陆远", "飞书"))
    check("channel_problem：飞书 + 海外同学（别名）同样拦", bool(A.channel_problem("海外同学", "飞书")))
    check("channel_problem：飞书 + 名册里不认识的人 → 拦（飞书发不到不认识的人）", bool(A.channel_problem("路人甲", "飞书")))
    check("channel_problem：飞书 + 本人（本人 / 我 / 自己 / 名册里 kind=self 的名字和别名）→ 不拦", all(A.channel_problem(t, "飞书") == "" for t in ("本人", "我", "自己", "林知", "知哥")))
    check("channel_problem：飞书 + 名册 relation 写着合伙人 / 同在公司的人 → 不拦", A.channel_problem("老陈", "飞书") == "")
    check("channel_problem：飞书 + 别人那边的「技术负责人」（阿梅是老陈介绍的，不在本人公司）→ 拦", A.channel_problem("阿梅", "飞书") != "")
    check("channel_problem：微信、缺省渠道、别的渠道 + 公司外的人 → 不拦（这个函数只管飞书）", all(A.channel_problem("陆远", c) == "" for c in ("微信", "", None, "电话")))
    check("channel_problem：渠道写 Feishu / lark / 飞书消息 也认", all(A.channel_problem("陆远", c) for c in ("Feishu", "lark", "飞书消息")))


def main():
    for name, fn in (("提示词", t_prompts), ("行为（norm_action、研判规整）", t_behaviour), ("channel_problem", t_code)):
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
