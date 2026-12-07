"""test_notify_convs：2026-10-15 撤 MiniMax 理解后新增的三块的自测，全用造出来的假数据（临时目录），不碰硬盘上的真实数据、不调任何模型。
  1. notify.classify：纯规则的通知分类（确定的噪音丢，拿不准的保留）
  2. collect.conversations：对话泳道来自骨架成稿（core 里靠人声撑起来的核心事件），没有成稿就没有泳道
  3. coverage：对话泳道的缺口 = 骨架还没整理到的时段
  4. 没有任何模块还能调 MiniMax 的对话接口（tl/llm.py 已删，narrate/build 不再引用）
  5. 带金额的收支通知不被广告词吞掉（2026-10-20 第 8 步）：支付宝「你有一笔 X 元的支出，点击领取……」留下并算「有用」，纯广告照样丢
  cd scripts && python3.13 tl/test_notify_convs.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
_os.environ["PR__BOTS__OWN_REGEX"] = '["林知的飞书 ?CLI", "值班\\\\s*[:：]"]'          # 本人自己的机器人汇报的特征（配置 bots.own_regex，新用户缺省为空）
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tl import collect, core, coverage, narrate, notify  # noqa: E402

DAY = "2026-10-15"
FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        FAILED.append(name)


def row(pkg, title, text):
    return {"pkg": pkg, "title": title, "text": text, "when": 1, "key": "k", "user": "0", "flags": set(), "channel": ""}


def test_classify():
    ad = notify.classify(row("com.taobao.taobao", "限时优惠", "领取红包"))
    check("广告词：丢弃（i=0）", ad["i"] == 0)
    st = notify.classify(row("app.dailypilot.companion", "眼镜拍照运行中", ""))
    check("App 状态通知（运行中）：丢弃", st["i"] == 0)
    bot = notify.classify(row(notify.BOT_PKG, "林知的飞书 CLI", "值班: Mac 内存 90%"))
    check("本人机器人汇报：丢弃", bot["i"] == 0)
    deal = notify.classify(row("com.android.mms", "工商银行", "您尾号1234的卡 支付成功 100.00元"))
    check("交易：有用（i=2）", deal["i"] == 2)
    chat = notify.classify(row("com.ss.android.lark", "老陈", "今天下午三点来公司"))
    check("真人消息：有用（i=2）", chat["i"] == 2)
    unk = notify.classify(row("com.example.unknown", "某个没见过的应用", "一条规则看不懂的内容"))
    check("规则拿不准的：保留成弱（i=1），不丢", unk["i"] == 1)
    soft = notify.classify(row("com.eg.android.AlipayGphone", "开通自动缴费服务", "出账自动缴费，扣款有提醒，来看看>>"))
    check("像推广又带扣款字样：降成弱（i=1），不丢", soft["i"] == 1)
    check("没有任何规则判出 i 之外的值", {ad["i"], st["i"], bot["i"], deal["i"], chat["i"], unk["i"], soft["i"]} <= {0, 1, 2})


ALIPAY = "com.eg.android.AlipayGphone"


def test_money_notice():
    """真实样子的支付宝支出提醒（10-15 至 10-19 手机上收到的原样）：heuristic 不丢（i≥1）、classify 给 2；纯广告 i=0。"""
    real = [("你有一笔53.62元的支出，点击领取20个支付宝积分。"), ("你有一笔66.00元的支出，点击领取25个支付宝积分。"),
            ("你有一笔98.00元的支出，点击领取30个支付宝积分。"), ("你有一笔62.76元的支出，点击领取25个支付宝积分。"),
            ("你有一笔172.80元的支出，点击领取2元流量红包。"), ("你有一笔1000.00元的支出，领最高2.7元满5元提现。")]
    check("支付宝支出提醒（带积分/红包/提现广告词）：heuristic 不丢、classify 给 2（6 条真实写法）",
          all(notify.heuristic(row(ALIPAY, "交易提醒", t))["i"] >= 1 and notify.classify(row(ALIPAY, "交易提醒", t))["i"] == 2 for t in real), str([notify.classify(row(ALIPAY, "交易提醒", t))["i"] for t in real]))
    more = [(ALIPAY, "小荷包资金变动", "本周自动攒计划执行成功，转入1.00元，点击查看余额>"), (ALIPAY, "扣款通知", "已扣款100.00元，点击领取红包"),
            ("com.tencent.mm", "微信支付", "微信支付收款1.00元(朋友到店)"), (ALIPAY, "账户变动", "收入￥1,000.00 已到账"),
            (ALIPAY, "银行卡支出提醒", "昨日卡账单已出，其中支付宝交易共计1000.00元【订阅】"), (ALIPAY, "钱已到账", "丹阳市橙狼眼镜有限公司给你转了1笔钱")]
    check("别的带金额的收支/到账/扣款写法：都留、都算有用（i=2）", all(notify.classify(row(p, t, x))["i"] == 2 for p, t, x in more), str([notify.classify(row(p, t, x))["i"] for p, t, x in more]))
    ads = [(ALIPAY, "支付宝红包", "天降红包，点击领取最高88元红包"), (ALIPAY, "电费支出记录已生成", "本月与上月电费支出对比一目了然，家庭开支清晰了解，点击查看>>"),
           ("com.taobao.taobao", "限时优惠", "满100减10，领取红包，支付立减10元"), ("com.example.job", "高薪兼职", "月收入3000元不是梦，点击领取新人红包"),
           (ALIPAY, "领现金", "领100元红包秒到账，点击领取"), (ALIPAY, "提现福利", "最高领100元支出补贴，限时领取"),
           ("com.jingdong.app.mall", "您有红包待处理", "5.0元已到账，2026-10-20前有效，别错过哦"), ("com.jingdong.app.mall", "新人专享", "立减50元，到账户享折扣"),
           ("com.taobao.taobao", "限时优惠", "领取红包")]
    check("纯广告（没有金额、金额不挨着收支词、优惠券到账、招聘贷款广告）：照样丢（i=0）", all(notify.classify(row(p, t, x))["i"] == 0 for p, t, x in ads), str([notify.classify(row(p, t, x))["i"] for p, t, x in ads]))
    check("没有金额的「支出」二字不算收支（KEEP 里也没有加）", "支出" not in notify.KEEP.pattern and notify.is_money_notice("电费支出记录已生成") is False)
    check("既有规则不变：设备状态、本人机器人汇报、空内容照旧丢，哪怕带金额",
          notify.heuristic(row("com.x.y", "电量", "电量80%，已充满，支出100元"))["i"] == 0 and notify.classify(row(notify.BOT_PKG, "林知的飞书 CLI", "值班: 今日支出 100元已到账"))["i"] == 0)


def build_understand_dir(tl_root, with_snapshot=True):
    wd = os.path.join(tl_root, "理解", DAY)
    os.makedirs(wd, exist_ok=True)
    comp = {"core": [
        {"title": "老陈聊卖电脑", "time": "09:15–09:23", "summary": "聊卖二手电脑和公司现金流。", "ids": ["rec0915", "wx0900"], "imp": 3},
        {"title": "整理方案敲定", "time": "09:13–11:00", "summary": "定整理方案。", "ids": ["rec0930", "rec1025", "pc0913"], "imp": 3},
        {"title": "发布 ep83", "time": "08:10–10:40", "summary": "没有人声。", "ids": ["pc0805", "rec0725"], "imp": 2},
    ], "people": [
        {"when": "09:15–09:23", "who": "老陈", "confidence": "确定", "basis": "声纹"},
        {"when": "09:30–09:58", "who": "外放小说旁白", "confidence": "确定", "basis": "外放"},
    ]}
    json.dump(comp, open(os.path.join(wd, "05_成稿.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"day": DAY, "mode": "noon", "cutoff": "13:00"}, open(os.path.join(wd, "05_meta.json"), "w", encoding="utf-8"))
    if with_snapshot:
        ev = lambda i, lane, kind, s, e: {"id": i, "lane": lane, "kind": kind, "s": s, "e": e, "title": i}
        snap = {"day": DAY, "events": [
            ev("rec0915", "录音", "speech", 9 * 3600 + 15 * 60, 9 * 3600 + 25 * 60),
            ev("rec0930", "录音", "speech", 9 * 3600 + 30 * 60, 9 * 3600 + 58 * 60),
            ev("rec1025", "录音", "speech", 10 * 3600 + 25 * 60, 11 * 3600 + 22 * 60),
            ev("rec0725", "录音", "ambient", 7 * 3600 + 25 * 60, 7 * 3600 + 26 * 60),      # 外放杂音：不算对话
            ev("pc0913", "电脑", "pc", 9 * 3600 + 13 * 60, 9 * 3600 + 14 * 60),
            ev("talk1024", "对话", "talk", 10 * 3600 + 24 * 60, 10 * 3600 + 40 * 60),        # 早年 MiniMax 日报出的对话：不认
        ]}
        json.dump(snap, open(os.path.join(wd, "05_events_snapshot.json"), "w", encoding="utf-8"), ensure_ascii=False)


def test_conversations():
    old = core.TL_ROOT
    with tempfile.TemporaryDirectory() as tmp:
        core.TL_ROOT = tmp
        try:
            evs, meta = collect.conversations("/nonexistent", DAY, [])
            check("没有成稿：没有对话泳道", evs == [] and meta == {})
            build_understand_dir(tmp)
            evs, meta = collect.conversations("/nonexistent", DAY, [])
            titles = [(e["title"], e["s"] // 60, e["e"] // 60) for e in evs]
            check("靠人声撑起来的核心事件才算对话；外放杂音、纯电脑的核心事件不算", {t[0] for t in titles} == {"老陈聊卖电脑", "整理方案敲定"}, str(titles))
            check("相隔很远的两段人声拆成两场", len([t for t in titles if t[0] == "整理方案敲定"]) == 2, str(titles))
            check("起止取人声段的起止", ("老陈聊卖电脑", 9 * 60 + 15, 9 * 60 + 25) in titles, str(titles))
            who = {e["title"]: e["meta"]["who"] for e in evs}
            check("对方取时间对得上的真人；外放旁白不当对方", who["老陈聊卖电脑"] == "老陈" and who["整理方案敲定"] == "", str(who))
            check("事件是对话泳道、kind=talk", all(e["lane"] == "对话" and e["kind"] == "talk" for e in evs))
            check("不返回 MiniMax 日报时代的 summary 字段", meta == {})
            wd = os.path.join(tmp, "理解", DAY)
            comp = json.load(open(os.path.join(wd, "05_成稿.json"), encoding="utf-8"))
            comp["core"].append({"title": "接着聊卖电脑", "time": "10:24–10:40", "summary": "引用了上次派生的对话事件。", "ids": ["talk1024"], "imp": 2})
            json.dump(comp, open(os.path.join(wd, "05_成稿.json"), "w", encoding="utf-8"), ensure_ascii=False)
            evs, _ = collect.conversations("/nonexistent", DAY, [])
            got = [(e["s"] // 60, e["e"] // 60) for e in evs if e["title"] == "接着聊卖电脑"]
            check("成稿引用的是上次派生的对话事件：换成快照里和它重叠的人声段（10-16 凌晨 5 个对话事件就是这样丢的）",
                  got == [(10 * 60 + 25, 11 * 60 + 22)], str(got))
            build_understand_dir(tmp, with_snapshot=False)
            os.remove(os.path.join(tmp, "理解", DAY, "05_events_snapshot.json"))
            evs, _ = collect.conversations("/nonexistent", DAY, [])
            check("成稿在、快照不在：宁可没有这条泳道，不猜", evs == [])
        finally:
            core.TL_ROOT = old


def test_coverage():
    old = core.TL_ROOT
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as base:
        core.TL_ROOT = tmp
        try:
            os.makedirs(os.path.join(base, "audio"), exist_ok=True)
            d0 = core.day0(DAY)
            json.dump({"a.m4a": {"start": d0, "done_sec": 20 * 3600}}, open(os.path.join(base, "audio", ".proc_state.json"), "w"))
            gaps, _ = coverage.compute(base, "2026-10-14")
            check("没有骨架成稿：对话整天是缺口", gaps.get("对话") and gaps["对话"][0]["s"] == 0, str(gaps.get("对话")))
            wd = os.path.join(tmp, "理解", "2026-10-14")
            os.makedirs(wd)
            json.dump({"core": []}, open(os.path.join(wd, "05_成稿.json"), "w"))
            json.dump({"mode": "noon", "cutoff": "13:00"}, open(os.path.join(wd, "05_meta.json"), "w"))
            d0b = core.day0("2026-10-14")
            json.dump({"a.m4a": {"start": d0b, "done_sec": 20 * 3600}}, open(os.path.join(base, "audio", ".proc_state.json"), "w"))
            gaps, _ = coverage.compute(base, "2026-10-14")
            g = gaps.get("对话") or []
            check("中午那次成稿只到 13:00：13:00 以后（录音已转写到 20:00）还没整理，是缺口", g and g[0]["s"] == 13 * 3600 and g[0]["e"] == 86400, str(g))
            json.dump({"mode": "night", "cutoff": None}, open(os.path.join(wd, "05_meta.json"), "w"))
            gaps, _ = coverage.compute(base, "2026-10-14")
            g = gaps.get("对话") or []
            check("凌晨那次成稿整天：已转写的（0–20 点）都算整理过，缺口只剩没录音的 20 点以后（和录音泳道的缺口一致）", len(g) == 1 and g[0]["s"] == 20 * 3600, str(g))
        finally:
            core.TL_ROOT = old


def test_no_minimax_chat():
    here = os.path.dirname(os.path.abspath(__file__))
    check("tl/llm.py 已删", not os.path.exists(os.path.join(here, "llm.py")))
    for f in sorted(os.listdir(here)):
        if f.endswith(".py") and f != os.path.basename(__file__):
            src = open(os.path.join(here, f), encoding="utf-8").read()
            check(f"tl/{f} 里没有 MiniMax 对话接口", "chat/completions" not in src and "MINIMAX_API_KEY" not in src and "import llm" not in src and "llm.chat" not in src)
    check("narrate 没有 classify_notifications / PROMPT", not hasattr(narrate, "classify_notifications") and not hasattr(narrate, "PROMPT"))
    r = narrate.narrate(DAY, [], [], {}, {}, None)
    check("没有骨架叙述、没有老叙述：规则兜底，不写概述", r["by"] == "规则" and r["story"] == "")


if __name__ == "__main__":
    test_classify()
    test_money_notice()
    test_conversations()
    test_coverage()
    test_no_minimax_chat()
    print("\n全部通过" if not FAILED else f"\n有 {len(FAILED)} 项失败：{FAILED}")
    sys.exit(1 if FAILED else 0)
