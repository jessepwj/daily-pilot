"""test_money_gaps：这一轮说到钱的决定和待办，钱表里有没有对应的行（skel/money_gaps.py，2026-10-23 加）。
  cd scripts && python3 -m skel.test_money_gaps      （最后一行「全部通过」）

全部在临时目录里跑：名册、钱表、05b 都是假的（SKEL_REGISTRY、SKEL_MONEY_DIR、SKEL_UNDERSTAND_ROOT），不碰真表。
"""
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import money_gaps as G  # noqa: E402

FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + ("" if ok else f"：{info}"))
    if not ok:
        FAILED.append(name)


def money_row(mid, date, amount, to="p-0181 陆远", status="待付", kind="约定", evidence=("微信原料 某群 本人「每个月还是多发300元给银行卡里」",)):
    return {"id": mid, "date": date, "time": "12:00", "amount": amount, "currency": "CNY", "direction": "付出", "from": "p-0001 林知", "to": to,
            "status": status, "kind": kind, "for": "测试", "evidence": list(evidence)}


def main():
    tmp = tempfile.mkdtemp(prefix="mg-")
    saved = {k: os.environ.get(k) for k in ("SKEL_REGISTRY", "SKEL_MONEY_DIR", "SKEL_UNDERSTAND_ROOT")}
    saved_notify_load = G.notify.load
    try:
        # 主测试的 G.main() 也会调用通知读取；完整测试期间默认只看空夹具，禁止触碰真机通知。
        G.notify.load = lambda base, day: []
        reg = os.path.join(tmp, "registry.jsonl")
        with open(reg, "w") as f:
            for row in ({"id": "p-0001", "name": "林知"}, {"id": "p-0181", "name": "陆远", "aliases": ["海外同学"]}, {"id": "p-0015", "name": "方来"}):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        mdir = os.path.join(tmp, "money")
        os.makedirs(mdir)
        ur = os.path.join(tmp, "理解")
        day = "2026-10-23"
        os.makedirs(os.path.join(ur, day))
        os.environ.update(SKEL_REGISTRY=reg, SKEL_MONEY_DIR=mdir, SKEL_UNDERSTAND_ROOT=ur)

        def put_money(rows):
            with open(os.path.join(mdir, "money.jsonl"), "w") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            open(os.path.join(mdir, "accounts.jsonl"), "w").close()

        edit = {"decisions": [{"text": "给方来的会员号升级到高级版", "with": "方来", "quote": "方哥我就给你那个会员号升级高级版了哈", "show": True},
                              {"text": "答应给校友做一次免费分享", "with": "与时同行", "quote": "这就当分享了", "show": True}],
                "todos": [{"text": "以后每多开一个会员号，照之前多给陆远 300 元", "who": "本人", "quote": "后面加一个号我们还是按照之前的多发300给你哈",
                           "status": "已办", "show": False, "fold_reason": "沿用 10-19 定的每月多给 300 元"},
                          {"text": "会员号升级完成后，把升级费用转给陆远（金额未定）", "who": "本人", "quote": "这个升级了多少钱我发给你", "status": "未办", "show": False}]}
        json.dump(edit, open(os.path.join(ur, day, "05b_综合.json"), "w"), ensure_ascii=False)

        print("\n== 金额怎么认")
        cases = {"多发300给你哈": [300.0], "升级到 20x": [], "配个64g的": [], "10-24 下午": [], "转了 ¥150": [150.0], "5x $100": [100.0],
                 "报价约 7k": [7000.0], "10:22 给他": [], "给他 1.5万": [15000.0], "给他发了3个": [], "正常就发 0.2.3": [], "转 1.5": [1.5]}
        got = {t: G.amounts(t) for t in cases}
        check("金额：300、¥150、$100、7k、1.5万认出；20x、64g、日期、钟点、个数、版本号不当钱", got == cases, got)
        cn = {"低于三万的项目不接": [30000.0], "一万五": [15000.0], "两千块": [2000.0], "五百元": [500.0], "十二点开会": [], "三个人": []}
        got = {t: G.amounts(t) for t in cn}
        check("人名：昵称「Ai」不撞正文的「AI」，「Tom」整词才算，中文照旧子串", not G.hit("ai", "语聊 ai 自动聊天") and G.hit("tom", "和 tom 吃饭") and not G.hit("tom", "tomato") and G.hit("吴洋", "转吴洋 1760"))
        check("中文数字的钱（10-25「三万起步」）：三万、一万五、两千块、五百元认出；十二点、三个人不当钱", got == cn, got)

        print("\n== 只有 10-19 老号那 300：新号这 300 算对不上")
        put_money([money_row("M20261019-04", "2026-10-19", 300.0)])
        res = G.scan(day, edit, G.R.load(), G.M.read_tables()[0])
        by = {r["text"][:6]: r for r in res}
        check("不说钱的决定（升级到 20x、免费分享）不列", len(res) == 2, [r["text"] for r in res])
        check("金额、人一样但隔了 4 天的老行不算同一笔：300 那条列成「钱表里没有」", by["以后每多开一"]["money_rows"] == [] and by["以后每多开一"]["people"] == ["p-0181"], by["以后每多开一"])
        check("没写金额的（升级费用到时转）：这个人有没办完的行就算对上", by["会员号升级完"]["money_rows"] == ["M20261019-04"], by["会员号升级完"])

        print("\n== 补了 10-23 那行之后")
        put_money([money_row("M20261019-04", "2026-10-19", 300.0), money_row("M20261023-01", "2026-10-23", 300.0)])
        res = G.scan(day, edit, G.R.load(), G.M.read_tables()[0])
        by = {r["text"][:6]: r for r in res}
        check("同一个人、同金额、同一天：对上 M20261023-01", by["以后每多开一"]["money_rows"] == ["M20261023-01"], by["以后每多开一"])

        print("\n== 原话在证据里也算对上；没人、没金额也照样列")
        put_money([money_row("M20261019-09", "2026-10-01", 50.0, to="p-0015 方来", status="已付", kind="转账", evidence=("微信原料 本人「后面加一个号我们还是按照之前的多发300给你哈」",))])
        res = G.scan(day, edit, G.R.load(), G.M.read_tables()[0])
        by = {r["text"][:6]: r for r in res}
        check("原话出现在某行证据里：算对上（不看人和金额）", by["以后每多开一"]["money_rows"] == ["M20261019-09"], by["以后每多开一"])
        check("这个人没有没办完的行：没写金额的那条列成对不上", by["会员号升级完"]["money_rows"] == [], by["会员号升级完"])

        print("\n== 命令行")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = G.main(["--day", day])
        out = buf.getvalue()
        check("命令行：退出码 0，打印总数和每条（含折叠原因）", rc == 0 and "说到钱的决定和待办 2 条" in out and "折叠（沿用 10-19 定的每月多给 300 元）" in out, out)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = G.main(["--day", "2026-09-01"])
        check("那天没有综合判断结果：说一句跳过，退出码 0", rc == 0 and "跳过" in buf.getvalue(), buf.getvalue())

        print("\n== 手机支付通知（11-02 加：支付宝交易提醒不写收款方、没人提就漏）")
        saved_load = G.notify.load
        ms = lambda h, m: int(dt.datetime.fromisoformat(f"{day}T{h:02d}:{m:02d}:00").timestamp() * 1000)
        G.notify.load = lambda base, d: [
            {"pkg": "com.eg.android.AlipayGphone", "when": ms(13, 25), "title": "交易提醒", "text": "你有一笔104.90元的支出，点击领取35个支付宝积分。"},
            {"pkg": "com.eg.android.AlipayGphone", "when": ms(9, 0), "title": "交易提醒", "text": "你有一笔300.00元的支出，点击领取20个支付宝积分。"},
            {"pkg": "com.jingdong.app.mall", "when": ms(10, 0), "title": "京东", "text": "5.0元已到账，2026-10-20前有效，别错过哦"},
        ] if d == day else []
        try:
            ns = G.notices(day)
            check("通知：认出两条支出（含广告词的也认），京东红包不算", [n["amounts"] for n in ns] == [[104.9], [300.0]] or sorted(n["amounts"][0] for n in ns) == [104.9, 300.0], ns)
            ng = dict((n["amounts"][0], h) for n, h in G.notice_gaps(day, ns, [money_row("M1", day, 300.0)]))
            check("通知：钱表里有同金额同日期前后的行算对上，没有的列成对不上", ng[300.0] == ["M1"] and ng[104.9] == [], ng)
            buf = io.StringIO()
            with redirect_stdout(buf):
                G.main(["--day", day])
            check("命令行：打印支付通知那一节", "手机支付通知 2 条，钱表里没有同金额的" in buf.getvalue() and "104.90" in buf.getvalue(), buf.getvalue())
        finally:
            G.notify.load = saved_load
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        G.notify.load = saved_notify_load
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n全部通过" if not FAILED else f"\n有 {len(FAILED)} 项失败：{FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
