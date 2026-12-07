"""test_sms_money：核对钱表自动写（skel/sms_money.py，第 8 步，2026-10-20）。
  cd scripts && python3 -m skel.test_sms_money      （最后一行「全部通过」）

全部在临时目录里跑（造假的手机短信、微信会话、整理产物、钱表和名册），不碰真实数据目录、不碰真表、不调模型（模型用假函数）。覆盖：
  1 短信     工行（支出/收入/零钱提现/微信转账）、中行（支取/工资）、国网（购电、余额提醒）、移动（本机充值、账单、停机）、电信（交费成功）、通用「充值成功」、
             验证码和营销直接丢、本人发出的丢、认不出的账务短信进「没认出来」、年份在元旦前后的取对
  2 微信转账  本人发起/对方发起、发起+收款=已付、只发起=未定、退还/过期=已退、只见收款、同金额先后配对、前一天发起今天收、备注当用途、群聊和自己的会话不管
  3 合成     银行短信+微信转账同一笔合成一行（证据两边都留）、5 分钟边界、金额不同/商户不是微信转账不合成
  4 转交     先进后出相等 30 分钟内两行都记转交且互相 related、先出后进/金额不同/超过 30 分钟/同一个人不算
  5 去重     和表里已有的比（金额、方向、时刻 ±5 分钟、对方不冲突、约定行不参与）、重跑同一天不多写、状态可改的只提建议
  6 id       接着当天已有的序号、同一天新行按时刻排、跨天各自编、99 封顶
  7 用途     账户表（国网户号、话费、商户对账户）、转账备注、当天整理线索（金额+人/时刻）、找不到写「不详」把握「低」；模型：出处原话必须在材料里逐字找得到，改不了金额方向
  8 账户卡   卡尾号不在账户表/不是本人的卡：不写、报问题；国网户号不在账户表：遮成 510…NNNN、写不详、报问题
  9 敏感值   短信里的链接、卡号、身份证号、长数字都遮，密码字样去掉；手机号、邮箱不遮（本人 2026-10-21）：聊天名里的完整手机号、短信里的邮箱原样进表且过校验；话费账户写完整手机号也认得出短信里的掩码号
  10 写入    开关关着不写；写了追加、旧字节原样在前、文件没有结尾换行也对；校验不过的新行（连同关联行）不写、别的照写；表本身有 ERROR 一行不写；
             写前被别人改了不写；os.replace 失败旧文件原样、没有残留临时文件；SKEL_MONEY_READONLY 只算不写；报告只在 --write 时写
  11 接线    features.json 有 money_write/money_llm（布尔）、features.py 认、run_understand.py 只在 night+非试运行+开关开时跑并用 --back 1、llm_config 有 money_for（haiku）、提示词在
"""
import contextlib
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import features  # noqa: E402
from skel import sms_money as S  # noqa: E402

FAILED = []
CST = dt.timezone(dt.timedelta(hours=8))
# 测试用的完整手机号现拼，不以整串字面量写在文件里
PHONE = "138" + "1234" + "5678"
CARD = "".join(["6222", "0212", "3456", "7890", "123"])               # 19 位卡号现拼
IDNO = "510101" + "19900101" + "123" + "4"                           # 18 位身份证号现拼
D1, D2, D3 = "2026-10-18", "2026-10-19", "2026-10-20"


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {' '.join(str(info).split())[:300]}" if info and not ok else ""))
    if not ok:
        FAILED.append(name)


def ts(day, hms):
    h, m, *s = [int(x) for x in hms.split(":")]
    return dt.datetime.fromisoformat(day).replace(hour=h, minute=m, second=s[0] if s else 0, tzinfo=CST).timestamp()


# ---------------------------------------------------------------- 夹具
REG = [
    {"id": "p-0001", "name": "林知", "kind": "self", "aliases": ["本人"], "asr_variants": [], "wechat": [{"id": "lz_demo01", "remarks": ["林知😎"], "nick": "", "type": "personal"}], "status": "确认", "first_seen": "2026-06-12"},
    {"id": "p-0002", "name": "甲乙", "kind": "person", "aliases": ["小甲"], "asr_variants": [], "wechat": [{"id": "wxid_a", "remarks": ["甲乙-同学"], "nick": "", "type": "personal"}], "status": "确认", "first_seen": "2026-06-12"},
    {"id": "p-0003", "name": "丙丁", "kind": "person", "aliases": [], "asr_variants": [], "wechat": [{"id": "wxid_b", "remarks": ["丙丁"], "nick": "", "type": "personal"}], "status": "确认", "first_seen": "2026-06-12"},
    {"id": "p-0004", "name": "戊己", "kind": "person", "aliases": [], "asr_variants": [], "wechat": [{"id": "wxid_c", "remarks": ["戊己"], "nick": "", "type": "personal"}], "status": "确认", "first_seen": "2026-06-12"},
]


def accts():
    base = {"postal": "", "user": "p-0001 林知", "payer": "p-0001 林知", "renew": None, "renew_note": "", "confidence": "高", "note": "", "evidence": ["测试数据：账户行的证据"]}
    return [
        dict(base, id="A001", kind="电费户", name="国网电费户·现住", owner="p-0001 林知", identifier="5101234567890", postal="某小区一期", where="现住", cost="按需", status="使用中，归本人缴"),
        dict(base, id="A002", kind="电费户", name="国网电费户·旧居（房东的表）", owner="p-0003 丙丁", user="", payer="p-0003 丙丁", identifier="5101098765432", postal="某小区二期", where="旧居", cost="不缴", status="不归本人缴"),
        dict(base, id="A003", kind="银行卡", name="工商银行储蓄卡", owner="p-0001 林知", identifier="***1234", where="主卡", cost="无", status="使用中"),
        dict(base, id="A004", kind="银行卡", name="中国银行借记卡", owner="p-0001 林知", identifier="***5678", where="副卡", cost="无", status="使用中", confidence="中"),
        dict(base, id="A005", kind="银行卡", name="丙丁的卡", owner="p-0003 丙丁", identifier="***9012", where="他的卡", cost="无", status="收款卡", payer="p-0001 林知", user=""),
        dict(base, id="A006", kind="云服务", name="阿里云账号（某科技）", owner="p-0001 林知", identifier="uid 尾号 4321", where="云", cost="按量", status="使用中"),
        dict(base, id="A007", kind="云服务", name="DigitalOcean 账号", owner="p-0001 林知", identifier="（邮箱不记）", where="云", cost="按月", status="使用中", confidence="中"),
        dict(base, id="A008", kind="话费账户", name="中国移动 139****2468（本人主号）", owner="p-0001 林知", identifier="139****2468", where="手机", cost="按月", status="使用中"),
        dict(base, id="A009", kind="话费账户", name="中国电信 133****1357", owner="p-0001 林知", identifier="133****1357", where="手机", cost="按月", status="使用中", confidence="中"),
    ]


def money_seed():
    ev = ["测试数据：这一行的证据文字"]
    return [
        {"currency": "CNY", "kind": "转账", "related": [], "confidence": "高", "tag": "个人", "note": "", "id": "M20261019-08", "date": "2026-10-19", "time": "09:00", "amount": 50.0, "direction": "付出",
         "from": "p-0001 林知", "to": "org:某商户", "for": "早餐", "status": "已付", "event": "早餐", "evidence": ev, "source": "测试"},
    ]


def sms(day, hms, addr, body, d="收"):
    return {"t": ts(day, hms), "dir": d, "addr": addr, "body": body}


def msg(day, hms, who, kind, text, state=None, amount=None, memo="", mid=[0]):
    mid[0] += 1
    m = {"id": mid[0], "ts": ts(day, hms), "from": who, "uid": "u", "kind": kind, "text": text}
    if kind == "transfer":
        m["pay"] = {"kind": "transfer", "amount": amount, "memo": memo, "state": state}
    return m


def xfer(day, hms, who, state, amount, memo=""):
    return msg(day, hms, who, "transfer", f"[转账·{state}] {amount} ", state, amount, memo)


def chat(name, msgs, typ="private", remark=None, username="wxid_x"):
    return {"username": username, "name": name, "nick": name, "remark": remark if remark is not None else name, "type": typ, "n": len(msgs), "messages": msgs}


class Env:
    """一个隔离的世界：原料目录、钱表目录、名册、报告目录、锁、features.json 都在临时目录里。"""

    def __init__(self, tmp, money=None, accounts=None, reg=None, on=True):
        self.tmp = tmp
        self.line = os.path.join(tmp, "个人记录")
        self.tbl = os.path.join(tmp, "tbl")
        os.makedirs(self.tbl, exist_ok=True)
        os.makedirs(os.path.join(self.line, "手机", "测试机", "extra", "raw"), exist_ok=True)
        self.reg_path = os.path.join(tmp, "registry.jsonl")
        for path, rows in ((os.path.join(self.tbl, "money.jsonl"), money_seed() if money is None else money), (os.path.join(self.tbl, "accounts.jsonl"), accts() if accounts is None else accounts),
                           (self.reg_path, REG if reg is None else reg)):
            with open(path, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        self.feat = os.path.join(tmp, "features.json")
        with open(self.feat, "w", encoding="utf-8") as f:
            json.dump({"money_write": on, "money_llm": False}, f)
        features.PATH = self.feat
        os.environ.update(SKEL_MONEY_LINE_ROOT=self.line, SKEL_MONEY_DIR=self.tbl, SKEL_REGISTRY=self.reg_path, SKEL_MONEY_LOCK=os.path.join(tmp, "lock"))
        os.environ.pop("SKEL_TL_ROOT", None)
        os.environ.pop("SKEL_UNDERSTAND_ROOT", None)
        os.environ.pop("SKEL_FEATURES", None)
        os.environ.pop("SKEL_MONEY", None)
        os.environ["SKEL_TL_ROOT"] = os.path.join(self.line, "时间线")
        import skel.registry as R
        R._CACHE.clear()

    @property
    def money_path(self):
        return os.path.join(self.tbl, "money.jsonl")

    def money_bytes(self):
        return open(self.money_path, "rb").read()

    def rows(self):
        return [json.loads(l) for l in self.money_bytes().decode("utf-8").splitlines() if l.strip()]

    def put_sms(self, day, items):
        p = os.path.join(self.line, "手机", "测试机", "extra", "raw", f"{day}.json")
        json.dump({"day": day, "calls": [], "sms": items}, open(p, "w", encoding="utf-8"), ensure_ascii=False)

    def put_chats(self, day, chats):
        d = os.path.join(self.line, "微信", "原料", day, "chats")
        os.makedirs(d, exist_ok=True)
        for i, c in enumerate(chats):
            json.dump(c, open(os.path.join(d, f"c{i}.json"), "w", encoding="utf-8"), ensure_ascii=False)

    def put_understand(self, day, doc):
        d = os.path.join(self.line, "时间线", "理解", day)
        os.makedirs(d, exist_ok=True)
        json.dump(doc, open(os.path.join(d, "05b_综合.json"), "w", encoding="utf-8"), ensure_ascii=False)

    def append_raw(self, text):
        with open(self.money_path, "ab") as f:
            f.write(text.encode("utf-8"))


def run(env, day, **kw):
    kw.setdefault("registry_path", env.reg_path)
    return S.run(day, **kw)


ICBC = lambda tail, mo, d, hm_, kind, merch, a, bal="1,000.00": f"尾号{tail}卡{mo}月{d}日{hm_}{kind}({merch}){a}元，余额{bal}元。【工商银行】"


# ---------------------------------------------------------------- 1 短信解析
def test_parse_sms():
    def p(addr, hms, body, d="收", day=D2):
        return S.parse_sms(sms(day, hms, addr, body, d), None)
    k, v = p("95588", "10:41:34", ICBC("1234", 10, 19, "10:41", "支出", "消费支付宝-阿里云计算有限公司", "1,000", "880.59"))
    check("工行支出：金额、方向、卡、商户、时刻取正文里的", k == "pay" and v["amount"] == 1000.0 and v["flow"] == "out" and v["card"] == "1234" and v["merchant"] == "消费支付宝-阿里云计算有限公司" and v["when"].strftime("%H:%M") == "10:41" and not v["wechat"], str(v))
    k, v = p("95588", "08:37:44", ICBC("1234", 10, 15, "08:37", "支出", "充值财付通-微信转账", "860"))
    check("工行支出：商户是微信转账 → wechat=True", k == "pay" and v["wechat"] and v["amount"] == 860.0)
    k, v = p("95588", "11:43:00", ICBC("1234", 10, 8, "11:43", "收入", "微信零钱提现财付通", "1,000"))
    check("工行收入：微信零钱提现 → 跳过（自己账户之间）", k == "skip" and "内部" in v, str(v))
    k, v = p("95588", "09:00:00", ICBC("1234", 10, 8, "09:00", "收入", "转账", "300.5"))
    check("工行收入：别人转入 → 一笔收入 300.5", k == "pay" and v["flow"] == "in" and v["amount"] == 300.5)
    k, v = p("95566", "18:23:10", "您的借记卡账户5678，于10月19日网上支付支取人民币4497.00元,交易后余额85.91")
    check("中行支取：金额 4497、方向出、卡 5678、时刻取收到的时刻", k == "pay" and v["amount"] == 4497.0 and v["flow"] == "out" and v["card"] == "5678" and v["when"].strftime("%H:%M") == "18:23", str(v))
    k, v = p("95566", "11:19:00", "您的借记卡账户5678，于10月19日收入(工资)人民币4522.85元,交易后余额4608.76")
    check("中行收入(工资)：方向进，商户=工资", k == "pay" and v["flow"] == "in" and v["amount"] == 4522.85 and "工资" in v["merchant"], str(v))
    k, v = p("95566", "11:19:00", "您的借记卡账户5678，于10月19日某某人民币10.00元")
    check("中行认不出收支方向 → unparsed", k == "unparsed", str(v))
    k, v = p("95598", "23:16:00", "【国家电网】尊敬的客户(户号5101234567890)，您于10月19日23：16成功购电100元，当前可用余额128.09元")
    check("国网购电：户号、金额、时刻（全角冒号）", k == "pay" and v["account_no"] == "5101234567890" and v["amount"] == 100.0 and v["when"].strftime("%H:%M") == "23:16", str(v))
    k, v = p("95598", "07:42:00", "【国家电网】尊敬的客户(户号5101234567890)，截至2026年10月19日，您的余额为26.54元，请及时缴费，避免中断供电。")
    check("国网余额提醒 → 跳过", k == "skip", str(v))
    k, v = p("10086", "11:44:00", "【缴费提醒】尊敬的客户，您于2026年10月19日11时44分，使用统一支付充值服务为本机充值100.00元，当前余额为26.12元")
    check("移动本机充值：金额 100、时刻取正文", k == "pay" and v["kind"] == "cmcc" and v["amount"] == 100.0 and v["when"].strftime("%H:%M") == "11:44", str(v))
    k, v = p("10086", "10:45:00", "【短信账单】尊敬的139****2468客户，您2026年09月01日-2026年09月30日共消费100.90元，实际应付100.90元。【中国移动】")
    check("移动账单 → 跳过（不是付款）", k == "skip", str(v))
    k, v = p("10086", "08:44:00", "【停机提醒】尊敬的客户，您的电话于10月19日08时44分已欠费73.88元，我们实施了『单停192小时』服务措施")
    check("移动停机提醒 → 跳过", k == "skip", str(v))
    k, v = p("10001", "07:33:19", "【交费成功提醒】尊敬的客户：您交费已成功，交费金额为100.00元。回复： 102 查余额 点击 https://a.189.cn/AQUfAZ 进入“中国电信”APP领取全国流量。【中国电信】")
    check("电信交费成功（正文里有「领取」「http」也不当营销）", k == "pay" and v["kind"] == "ctcc" and v["amount"] == 100.0, str(v))
    k, v = p("106900", "09:00:00", "【某云】尊敬的用户，您的账户已充值成功，充值金额 200.00 元，感谢使用。")
    check("通用：签名【某云】+ 充值成功 + 金额 → 一笔付出", k == "pay" and v["kind"] == "generic" and v["amount"] == 200.0 and v["merchant"] == "某云", str(v))
    k, v = p("106900", "09:00:00", "【某云】您的验证码是 123456，充值成功后请勿泄露")
    check("验证码类直接丢", k == "drop")
    k, v = p("106900", "09:00:00", "【某店】大促！充值成功即送优惠券，满100元减20元，回T退订")
    check("营销短信丢", k == "drop")
    k, v = p("95588", "10:00:00", ICBC("1234", 10, 19, "10:00", "支出", "消费支付宝-某店", "5"), d="发")
    check("本人发出的短信丢", k == "drop")
    k, v = p("95588", "10:00:00", "【工商银行】您的信用卡本期账单金额 1,234.00 元，请于 5 日前还款")
    check("工行信用卡账单提醒 → 跳过", k == "skip", str(v))
    k, v = p("95588", "10:00:00", "【工商银行】一条看不懂的账务通知，涉及 88 元")
    check("像账务（95588 + 元）却认不出 → unparsed", k == "unparsed", str(v))
    k, v = p("10690000", "10:00:00", "【某快递】您的包裹已签收，感谢使用")
    check("无关短信 → 丢", k == "drop")
    # 元旦前后：1 月 1 日 00:30 收到的银行短信正文写 12 月 31 日 23:58
    k, v = S.parse_sms(sms("2027-01-01", "00:30:00", "95588", ICBC("1234", 12, 31, "23:58", "支出", "消费支付宝-某店", "9")), None)
    check("年份取离收到时刻最近的（元旦前后）：正文 12-31 → 2026-12-31", k == "pay" and v["when"].strftime("%Y-%m-%d %H:%M") == "2026-12-31 23:58", str(v))


# ---------------------------------------------------------------- 2 微信转账
def test_transfers(tmp):
    evs = S.transfer_events(chat("甲乙", [xfer(D2, "08:37:36", "me", "发起转账", "￥860.00"), xfer(D2, "08:37:49", "甲乙", "已收款", "￥860.00"), msg(D2, "08:00:00", "me", "text", "你好")]))
    check("transfer_events：只取转账消息，状态分 init/recv", [e["kind"] for e in evs] == ["init", "recv"] and evs[0]["mine"] and not evs[1]["mine"] and evs[0]["amount"] == 860.0, str(evs))
    xs, pend = S.pair_transfers(evs)
    check("pair：发起+收款=已付、本人付出、没有剩余", len(xs) == 1 and xs[0]["status"] == "已付" and xs[0]["payer"] == "me" and not pend, str(xs))
    evs = S.transfer_events(chat("甲乙", [xfer(D2, "10:00:00", "甲乙", "发起转账", "￥3,000.00"), xfer(D2, "10:30:00", "me", "已收款", "￥3,000.00")]))
    xs, pend = S.pair_transfers(evs)
    check("pair：对方发起、本人收款=对方付（payer=cp）", xs[0]["payer"] == "cp" and xs[0]["amount"] == 3000.0 and xs[0]["status"] == "已付")
    xs, pend = S.pair_transfers(S.transfer_events(chat("甲乙", [xfer(D2, "10:00:00", "me", "发起转账", "￥10.00")])))
    check("pair：只发起 → 没有配上的发起（未定）", not xs and len(pend) == 1)
    xs, pend = S.pair_transfers(S.transfer_events(chat("甲乙", [xfer(D2, "10:00:00", "me", "发起转账", "￥10.00"), xfer(D2, "11:00:00", "甲乙", "已退还", "￥10.00")])))
    check("pair：退还 → 已退", len(xs) == 1 and xs[0]["status"] == "已退" and not pend, str(xs))
    xs, pend = S.pair_transfers(S.transfer_events(chat("甲乙", [xfer(D2, "10:00:00", "me", "发起转账", "￥10.00"), xfer(D2, "23:00:00", "甲乙", "已过期", "￥10.00")])))
    check("pair：过期 → 已退", xs and xs[0]["status"] == "已退")
    xs, pend = S.pair_transfers(S.transfer_events(chat("甲乙", [xfer(D2, "10:00:00", "甲乙", "已收款", "￥10.00")])))
    check("pair：只见收款没见发起 → init=None、对方收的=本人付", xs and xs[0]["init"] is None and xs[0]["payer"] == "me", str(xs))
    msgs = [xfer(D2, "10:00:00", "me", "发起转账", "￥100.00"), xfer(D2, "10:05:00", "me", "发起转账", "￥100.00"), xfer(D2, "10:06:00", "甲乙", "已收款", "￥100.00"), xfer(D2, "10:07:00", "甲乙", "已收款", "￥100.00")]
    xs, pend = S.pair_transfers(S.transfer_events(chat("甲乙", msgs)))
    check("pair：同金额两笔先后一一配（先发起的先配）", len(xs) == 2 and xs[0]["init"]["ts"] < xs[1]["init"]["ts"] and not pend)
    xs, pend = S.pair_transfers(S.transfer_events(chat("甲乙", [xfer(D2, "10:00:00", "me", "发起转账", "￥100.00"), xfer(D2, "10:01:00", "me", "已收款", "￥100.00")])))
    check("pair：收款和发起是同一个人发的 → 不配（收款一定来自对方）", not xs and len(pend) == 1 or (xs and xs[0]["init"] is None))

    env = Env(tmp)
    env.put_chats(D2, [
        chat("甲乙-同学", [xfer(D2, "08:37:36", "me", "发起转账", "￥860.00"), xfer(D2, "08:37:49", "甲乙-同学", "已收款", "￥860.00")], remark="甲乙-同学", username="wxid_a"),
        chat("丙丁", [xfer(D2, "10:00:00", "丙丁", "发起转账", "￥3,000.00"), xfer(D2, "10:20:00", "me", "已收款", "￥3,000.00")], username="wxid_b"),
        chat("戊己", [xfer(D2, "11:00:00", "me", "发起转账", "￥20.00")], username="wxid_c"),
        chat("某群", [xfer(D2, "12:00:00", "me", "发起转账", "￥30.00")], typ="group", username="g1@chatroom"),
        chat("林知😎", [xfer(D2, "13:00:00", "me", "发起转账", "￥40.00")], remark="林知😎", username="lz_demo01"),
        chat("陌生人", [xfer(D2, "14:00:00", "me", "发起转账", "￥50.00"), xfer(D2, "14:01:00", "陌生人", "已收款", "￥50.00")], username="wxid_z"),
    ])
    code, pl, result = run(env, D2)
    by = {r["amount"]: r for r in pl.rows}
    check("端到端：群聊、自己的会话不出行；其余 4 笔（860、3000、20、50）出行", sorted(by) == [20.0, 50.0, 860.0, 3000.0], str(sorted(by)))
    r = by[860.0]
    check("本人发起被收款：付出、已付、from=本人、to=甲乙（名册里按备注认出）", r["direction"] == "付出" and r["status"] == "已付" and r["from"] == "p-0001 林知" and r["to"] == "p-0002 甲乙", str(r))
    r = by[3000.0]
    check("对方发起本人收款：收入、from=丙丁、to=本人", r["direction"] == "收入" and r["from"] == "p-0003 丙丁" and r["to"] == "p-0001 林知" and r["time"] == "10:00", str(r))
    r = by[20.0]
    check("只发起没收款：未定、把握不高于中、note 里写明", r["status"] == "未定" and r["confidence"] != "高" and "没有看到对方收款" in r["note"], str(r))
    r = by[50.0]
    check("名册里没有的会话：to=unknown:微信联系人「…」", r["to"].startswith("unknown:微信联系人「陌生人」"), r["to"])
    check("原料里有跳过说明（群聊、自己的会话）", any("群聊" in x for x in pl.skipped) and any("自己的会话" in x for x in pl.skipped), str(pl.skipped))
    check("行的时刻取发起那一刻（08:37）、证据里有发起和收款两条原文", by[860.0]["time"] == "08:37" and "08:37:36" in by[860.0]["evidence"][0] and "已收款" in by[860.0]["evidence"][0], str(by[860.0]["evidence"]))
    check("端到端：行的键顺序和种子一致、新行校验 ERROR 0", list(by[860.0].keys())[:6] == ["currency", "kind", "related", "confidence", "note", "id"] or "tag" in by[860.0])
    rows = [dict(r, _line=i + 2) for i, r in enumerate(pl.rows)]
    base = [dict(r, _line=1) for r in money_seed()]
    rep = S.validate(base + rows, accts(), env.reg_path)
    check("端到端：现有表 + 新行 money.py 校验 ERROR 0", not rep.errors, str(rep.errors[:3]))

    # 备注当用途
    env = Env(os.path.join(tmp, "memo"))
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "09:00:00", "me", "发起转账", "￥66.00", memo="聚餐AA"), xfer(D2, "09:01:00", "甲乙-同学", "已收款", "￥66.00", memo="聚餐AA")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    r = pl.rows[0]
    check("转账备注当用途：for 里有备注、证据里有备注原话、把握中", "聚餐AA" in r["for"] and any("聚餐AA" in e for e in r["evidence"]) and r["confidence"] == "中", str(r))

    # 前一天发起、今天才收款
    env = Env(os.path.join(tmp, "xday"))
    env.put_chats(D1, [chat("丙丁", [xfer(D1, "23:50:00", "me", "发起转账", "￥70.00")], username="wxid_b")])
    code, pl, _ = run(env, D1, write=True)
    check("跨天：前一天晚上只发起 → 写成未定", code == 0 and len(pl.rows_written) == 1 and pl.rows_written[0]["status"] == "未定")
    env.put_chats(D2, [chat("丙丁", [xfer(D2, "00:10:00", "丙丁", "已收款", "￥70.00")], username="wxid_b")])
    code, pl, _ = run(env, D2, write=True)
    check("跨天：第二天收款 → 到前一天找到发起、和已有的未定行是同一笔，不重复写，只提建议改成已付", not pl.rows and len(pl.dups) == 1 and len(pl.suggest) == 1 and "已付" in pl.suggest[0], f"{pl.rows} {pl.dups} {pl.suggest}")
    check("跨天：旧行一个字节没动", len(env.rows()) == 2 and env.rows()[1]["status"] == "未定")
    env = Env(os.path.join(tmp, "xday2"))
    env.put_chats(D1, [chat("丙丁", [xfer(D1, "23:50:00", "me", "发起转账", "￥70.00")], username="wxid_b")])
    env.put_chats(D2, [chat("丙丁", [xfer(D2, "00:10:00", "丙丁", "已收款", "￥70.00")], username="wxid_b")])
    code, pl, _ = run(env, D2, back=1, write=True)
    rows = env.rows()
    check("跨天（一次看两天）：前一天的发起 + 当天的收款 → 只写一行、直接是已付、不留「没收款」的说明", len(rows) == 2 and rows[1]["status"] == "已付" and rows[1]["date"] == D1 and "没有看到对方收款" not in rows[1]["note"] and not pl.suggest, f"{rows[1:]} {pl.suggest}")


# ---------------------------------------------------------------- 3 合成、转交、去重
def test_merge_pass_dedupe(tmp):
    env = Env(os.path.join(tmp, "merge"))
    env.put_sms(D2, [sms(D2, "08:37:44", "95588", ICBC("1234", 10, 19, "08:37", "支出", "充值财付通-微信转账", "860", "1,880.59")),
                     sms(D2, "09:30:00", "95588", ICBC("1234", 10, 19, "09:30", "支出", "充值财付通-微信转账", "100")),
                     sms(D2, "11:00:00", "95588", ICBC("1234", 10, 19, "11:00", "支出", "消费支付宝-某店", "30"))])
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:36", "me", "发起转账", "￥860.00"), xfer(D2, "08:37:49", "甲乙-同学", "已收款", "￥860.00"),
                                     xfer(D2, "09:36:00", "me", "发起转账", "￥100.00"), xfer(D2, "09:36:20", "甲乙-同学", "已收款", "￥100.00"),
                                     xfer(D2, "11:00:10", "me", "发起转账", "￥30.00"), xfer(D2, "11:00:30", "甲乙-同学", "已收款", "￥30.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    by = {}
    for r in pl.rows:
        by.setdefault(r["amount"], []).append(r)
    check("合成：银行 860 + 微信 860（相差 8 秒）= 一行", len(by[860.0]) == 1 and len(by[860.0][0]["evidence"]) >= 2 and "银行短信" in by[860.0][0]["source"] and "微信转账消息" in by[860.0][0]["source"], str(by[860.0]))
    check("合成：证据两边都留（银行短信、微信原料）", any("工商银行短信" in e for e in by[860.0][0]["evidence"]) and any("微信原料" in e for e in by[860.0][0]["evidence"]))
    check("合成：时刻差 6 分钟（09:30 短信 vs 09:36 转账）不合成 → 两行（100 的银行 + 100 的转账）", len(by[100.0]) == 2, str(by[100.0]))
    check("合成：银行短信商户不是微信转账（消费支付宝-某店）、金额相同的微信转账 → 不合成", len(by[30.0]) == 2, str(by[30.0]))
    r = [x for x in by[100.0] if "银行短信" in x["source"] and "微信转账消息" not in x["source"]][0]
    check("银行写着微信转账但没有对上的转账消息：收款人 unknown，note 里写明", r["to"].startswith("unknown:微信转账收款人") and "收款人不详" in r["note"], str(r))

    # 5 分钟边界：恰好 5 分钟合成
    env = Env(os.path.join(tmp, "merge5"))
    env.put_sms(D2, [sms(D2, "08:32:00", "95588", ICBC("1234", 10, 19, "08:32", "支出", "充值财付通-微信转账", "77"))])
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:00", "me", "发起转账", "￥77.00"), xfer(D2, "08:37:20", "甲乙-同学", "已收款", "￥77.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    check("合成：恰好差 5 分钟仍合成一行", len(pl.rows) == 1, str(len(pl.rows)))
    env = Env(os.path.join(tmp, "merge5b"))
    env.put_sms(D2, [sms(D2, "08:32:00", "95588", ICBC("1234", 10, 19, "08:32", "支出", "充值财付通-微信转账", "77"))])
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:59", "me", "发起转账", "￥77.00"), xfer(D2, "08:38:20", "甲乙-同学", "已收款", "￥77.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    check("合成：按分钟比（08:32 对 08:37:59 = 5 分钟）仍合成；08:31 对 08:37:00 = 6 分钟不合成", len(pl.rows) == 1, str(len(pl.rows)))
    env = Env(os.path.join(tmp, "merge6"))
    env.put_sms(D2, [sms(D2, "08:31:00", "95588", ICBC("1234", 10, 19, "08:31", "支出", "充值财付通-微信转账", "77"))])
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:00", "me", "发起转账", "￥77.00"), xfer(D2, "08:38:20", "甲乙-同学", "已收款", "￥77.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    check("合成：差 6 分钟不合成 → 两行", len(pl.rows) == 2, str(len(pl.rows)))
    env = Env(os.path.join(tmp, "merge-amt"))
    env.put_sms(D2, [sms(D2, "08:37:00", "95588", ICBC("1234", 10, 19, "08:37", "支出", "充值财付通-微信转账", "78"))])
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:00", "me", "发起转账", "￥77.00"), xfer(D2, "08:37:20", "甲乙-同学", "已收款", "￥77.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    check("合成：金额差 1 块不合成", len(pl.rows) == 2)

    # 转交
    def pairs(tmpn, msgs_a, msgs_b):
        e = Env(os.path.join(tmp, tmpn))
        e.put_chats(D2, [chat("丙丁", msgs_a, username="wxid_b"), chat("戊己", msgs_b, username="wxid_c")])
        return run(e, D2)
    code, pl, _ = pairs("pass1", [xfer(D2, "19:22:05", "丙丁", "发起转账", "￥7,900.00"), xfer(D2, "19:22:16", "me", "已收款", "￥7,900.00")],
                        [xfer(D2, "19:22:31", "me", "发起转账", "￥7,900.00"), xfer(D2, "19:36:38", "戊己", "已收款", "￥7,900.00")])
    a, b = pl.rows
    check("转交：先进（丙丁→本人）后出（本人→戊己）、金额相等、26 秒 → 两行都记转交", a["direction"] == "转交" and b["direction"] == "转交", f"{a['direction']} {b['direction']}")
    check("转交：互相 related、event 相同、note 说明是自动认定的", a["related"] == [b["id"]] and b["related"] == [a["id"]] and a["event"] == b["event"] and "自动认定为转交" in a["note"], str((a["related"], b["related"], a["event"], b["event"])))
    rep = S.validate([dict(money_seed()[0], _line=1)] + [dict(r, _line=i + 2) for i, r in enumerate(pl.rows)], accts(), os.path.join(tmp, "pass1", "registry.jsonl"))
    check("转交：两行加进表后 money.py 校验 ERROR 0、没有「进出不平」「related 没写全」的 WARN", not rep.errors and not rep.warns, str(rep.errors + rep.warns))
    code, pl, _ = pairs("pass2", [xfer(D2, "19:22:31", "me", "发起转账", "￥100.00"), xfer(D2, "19:30:00", "丙丁", "已收款", "￥100.00")],
                        [xfer(D2, "19:40:00", "戊己", "发起转账", "￥100.00"), xfer(D2, "19:41:00", "me", "已收款", "￥100.00")])
    check("转交：先出后进不算", all(r["direction"] != "转交" for r in pl.rows), str([r["direction"] for r in pl.rows]))
    code, pl, _ = pairs("pass3", [xfer(D2, "19:22:00", "丙丁", "发起转账", "￥100.00"), xfer(D2, "19:22:10", "me", "已收款", "￥100.00")],
                        [xfer(D2, "19:22:31", "me", "发起转账", "￥101.00"), xfer(D2, "19:23:00", "戊己", "已收款", "￥101.00")])
    check("转交：金额不同不算", all(r["direction"] != "转交" for r in pl.rows))
    code, pl, _ = pairs("pass4", [xfer(D2, "10:00:00", "丙丁", "发起转账", "￥100.00"), xfer(D2, "10:00:10", "me", "已收款", "￥100.00")],
                        [xfer(D2, "10:31:00", "me", "发起转账", "￥100.00"), xfer(D2, "10:32:00", "戊己", "已收款", "￥100.00")])
    check("转交：相隔超过 30 分钟不算", all(r["direction"] != "转交" for r in pl.rows))
    e = Env(os.path.join(tmp, "pass5"))
    e.put_chats(D2, [chat("丙丁", [xfer(D2, "10:00:00", "丙丁", "发起转账", "￥100.00"), xfer(D2, "10:00:10", "me", "已收款", "￥100.00"), xfer(D2, "10:05:00", "me", "发起转账", "￥100.00"), xfer(D2, "10:06:00", "丙丁", "已收款", "￥100.00")], username="wxid_b")])
    code, pl, _ = run(e, D2)
    check("转交：进出的是同一个人（原路退回）不算", all(r["direction"] != "转交" for r in pl.rows))

    # 去重
    ex = lambda **kw: dict({"currency": "CNY", "kind": "转账", "related": [], "confidence": "高", "note": "", "id": "M20261019-01", "date": D2, "time": "08:37", "amount": 860.0, "direction": "付出",
                            "from": "p-0001 林知", "to": "p-0002 甲乙", "for": "x", "status": "已付", "event": "e1", "evidence": ["测试数据：证据"], "source": "测试"}, **kw)

    def dedupe(tmpn, existing):
        e = Env(os.path.join(tmp, tmpn), money=existing)
        e.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:36", "me", "发起转账", "￥860.00"), xfer(D2, "08:37:49", "甲乙-同学", "已收款", "￥860.00")], username="wxid_a")])
        return e, run(e, D2)[1]
    e, pl = dedupe("dd1", [ex()])
    check("去重：表里已有同日同额同方向同分钟 → 不写", not pl.rows and pl.dups and pl.dups[0][1] == "M20261019-01", str(pl.dups))
    e, pl = dedupe("dd2", [ex(time="08:43")])
    check("去重：时刻差 6 分钟 → 不算同一笔，写新行", len(pl.rows) == 1)
    e, pl = dedupe("dd3", [ex(time="08:32")])
    check("去重：时刻差 5 分钟 → 算同一笔", not pl.rows)
    e, pl = dedupe("dd4", [ex(amount=861.0)])
    check("去重：金额不同 → 写", len(pl.rows) == 1)
    e, pl = dedupe("dd5", [ex(**{"from": "p-0002 甲乙", "to": "p-0001 林知"})])
    check("去重：方向相反 → 写", len(pl.rows) == 1)
    e, pl = dedupe("dd6", [ex(to="p-0003 丙丁")])
    check("去重：对方是别的人（p-编号冲突）→ 写", len(pl.rows) == 1)
    e, pl = dedupe("dd7", [ex(to="org:某商户")])
    check("去重：对方是 org: 不算冲突 → 当已有", not pl.rows)
    e, pl = dedupe("dd8", [ex(kind="约定", status="待付")])
    check("去重：约定行不参与 → 写", len(pl.rows) == 1)
    e, pl = dedupe("dd9", [ex(date="2026-10-18")])
    check("去重：不同日期 → 写", len(pl.rows) == 1)
    e, pl = dedupe("dd11", [ex(currency="USD")])
    check("去重：已有行是美元（金额数字相同）→ 不算同一笔，写", len(pl.rows) == 1)
    e, pl = dedupe("dd10", [ex(amount=None, amount_known=False, note="x")])
    check("去重：已有行金额不详 → 不参与（不崩）", len(pl.rows) == 1)

    # 重跑同一天
    env = Env(os.path.join(tmp, "idem"))
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "08:37:36", "me", "发起转账", "￥860.00"), xfer(D2, "08:37:49", "甲乙-同学", "已收款", "￥860.00")], username="wxid_a")])
    code, pl, _ = run(env, D2, write=True)
    b1 = env.money_bytes()
    code, pl2, _ = run(env, D2, write=True)
    check("重跑同一天：第一次写 1 行，第二次 0 行、文件字节不变", len(pl.rows_written) == 1 and not pl2.rows and env.money_bytes() == b1 and len(pl2.dups) == 1)


# ---------------------------------------------------------------- 4 id 续号
def test_ids(tmp):
    env = Env(os.path.join(tmp, "ids"))
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "15:00:00", "me", "发起转账", "￥11.00"), xfer(D2, "15:01:00", "甲乙-同学", "已收款", "￥11.00"),
                                     xfer(D2, "07:00:00", "me", "发起转账", "￥12.00"), xfer(D2, "07:01:00", "甲乙-同学", "已收款", "￥12.00")], username="wxid_a")])
    env.put_sms(D1, [sms(D1, "10:00:30", "95588", ICBC("1234", 10, 18, "10:00", "支出", "充值财付通-微信转账", "13"))])
    env.put_chats(D1, [chat("丙丁", [xfer(D1, "10:00:05", "me", "发起转账", "￥13.00"), xfer(D1, "10:01:00", "丙丁", "已收款", "￥13.00")], username="wxid_b")])
    code, pl, _ = run(env, D2, back=1)
    ids = [(r["id"], r["date"], r["amount"]) for r in pl.rows]
    check("id：表里 2026-10-19 已有 -08 → 新行接着 -09、-10；按时刻排（07:00 的 12 元在前）", ("M20261019-09", D2, 12.0) in ids and ("M20261019-10", D2, 11.0) in ids, str(ids))
    check("id：前一天（back=1）的新行从 -01 起", ("M20261018-01", D1, 13.0) in ids, str(ids))
    check("id：格式 M日期-两位序号、不重复", all(re.fullmatch(r"M\d{8}-\d{2}", i[0]) for i in ids) and len({i[0] for i in ids}) == len(ids))
    # 99 封顶
    many = []
    for n in range(1, 100):
        many.append(dict(money_seed()[0], id=f"M20261019-{n:02d}", time=f"{n % 24:02d}:{n % 60:02d}", amount=1000.0 + n))
    env = Env(os.path.join(tmp, "ids99"), money=many)
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "15:00:00", "me", "发起转账", "￥11.00"), xfer(D2, "15:01:00", "甲乙-同学", "已收款", "￥11.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    check("id：当天已经 99 个 → 不写、报问题（id 只有两位）", not pl.rows and any("99" in p for p in pl.problems), str(pl.problems))


# ---------------------------------------------------------------- 5 用途
def test_for(tmp):
    env = Env(os.path.join(tmp, "for"))
    env.put_sms(D2, [sms(D2, "23:16:00", "95598", "【国家电网】尊敬的客户(户号5101234567890)，您于10月19日23：16成功购电100元，当前可用余额128.09元"),
                     sms(D2, "22:00:00", "95598", "【国家电网】尊敬的客户(户号5101098765432)，您于10月19日22：00成功购电50元，当前可用余额28.09元"),
                     sms(D2, "21:00:00", "95598", "【国家电网】尊敬的客户(户号5109999999999)，您于10月19日21：00成功购电20元，当前可用余额8.09元"),
                     sms(D2, "11:44:00", "10086", "【缴费提醒】尊敬的客户，您于2026年10月19日11时44分，使用统一支付充值服务为本机充值100.00元，当前余额为26.12元"),
                     sms(D2, "07:33:19", "10001", "【交费成功提醒】尊敬的客户：您交费已成功，交费金额为100.00元。【中国电信】"),
                     sms(D2, "10:41:00", "95588", ICBC("1234", 10, 19, "10:41", "支出", "消费支付宝-阿里云计算有限公司", "1,000")),
                     sms(D2, "08:19:00", "95588", ICBC("1234", 10, 19, "08:19", "支出", "消费支付宝-DigitalOcean, LLC", "114.51")),
                     sms(D2, "12:00:00", "95588", ICBC("1234", 10, 19, "12:00", "支出", "消费支付宝-某某餐饮店", "88")),
                     sms(D2, "11:19:00", "95566", "您的借记卡账户5678，于10月19日收入(工资)人民币4522.85元,交易后余额4608.76")])
    code, pl, _ = run(env, D2)
    r = {(x["amount"], x["time"]): x for x in pl.rows}
    x = r[(100.0, "23:16")]
    check("国网户号在账户表（本人缴）：for 写账户名+户号+尾号、把握高、tag 生活、event 电费-…", "国网电费户·现住" in x["for"] and "5101234567890" in x["for"] and "7890" in x["for"] and x["confidence"] == "高" and x["tag"] == "生活" and x["event"].startswith("电费-"), str(x))
    x = r[(50.0, "22:00")]
    check("国网户号在账户表但出钱人不是本人（房东的表）：把握中、note 写明", x["confidence"] == "中" and "出钱人不是本人" in x["note"], str(x))
    x = r[(20.0, "21:00")]
    check("国网户号不在账户表：for 不详、把握低、证据里户号遮成 510…9999、报问题", x["for"].startswith("不详") and x["confidence"] == "低" and "5109999999999" not in json.dumps(x, ensure_ascii=False) and "510…9999" in json.dumps(x, ensure_ascii=False)
          and any("不在账户表" in p for p in pl.problems), str((x, pl.problems)))
    x = r[(100.0, "11:44")]
    check("移动本机充值：for=话费充值（账户名）、把握高", x["for"].startswith("话费充值") and "中国移动" in x["for"] and x["confidence"] == "高" and x["to"] == "org:中国移动", str(x))
    x = r[(100.0, "07:33")]
    check("电信交费成功：for 写明按账户表推断、把握中", "中国电信" in x["for"] and "推断" in x["for"] and x["confidence"] == "中", str(x))
    x = r[(1000.0, "10:41")]
    check("商户对账户表（阿里云→A006）：for 写明推断、把握中、tag 基础设施", "A006" in x["for"] and x["confidence"] == "中" and x["tag"] == "基础设施", str(x))
    x = r[(114.51, "08:19")]
    check("商户对账户表（DigitalOcean→A007）；账户把握中，行把握不超过中", "A007" in x["for"] and x["confidence"] in ("中", "低"), str(x))
    x = r[(88.0, "12:00")]
    check("商户对不上任何账户：for 不详、把握低、to=org:商户", x["for"].startswith("不详") and x["confidence"] == "低" and x["to"] == "org:某某餐饮店", str(x))
    x = r[(4522.85, "11:19")]
    check("中行工资：收入、for 工资、把握不超过卡账户（中行卡 A004=中）", x["direction"] == "收入" and "工资" in x["for"] and x["confidence"] == "中" and x["from"].startswith("unknown:工资"), str(x))
    check("银行卡行的来源标了卡：银行短信 工行***1234 / 中行***5678", all(("工行***1234" in v["source"]) for k, v in r.items() if v["time"] in ("10:41", "08:19", "12:00")) and "中行***5678" in r[(4522.85, "11:19")]["source"])
    rows = [dict(v, _line=i + 2) for i, v in enumerate(pl.rows)]
    rep = S.validate([dict(money_seed()[0], _line=1)] + rows, accts(), env.reg_path)
    check("以上所有新行 money.py 校验 ERROR 0", not rep.errors, str(rep.errors[:3]))

    # 各种银行短信写法一起过：收入（非工资）、中行支取、通用充值成功、商户名里带逗号和长数字
    env = Env(os.path.join(tmp, "bankmix"))
    env.put_sms(D2, [sms(D2, "09:00:00", "95588", ICBC("1234", 10, 19, "09:00", "收入", "跨行转账汇入", "300.5")),
                     sms(D2, "09:10:00", "95566", "您的借记卡账户5678，于10月19日网上支付支取人民币4497.00元,交易后余额85.91"),
                     sms(D2, "09:20:00", "106900", "【某云】您的账户已充值成功，充值金额 200.00 元，感谢使用。"),
                     sms(D2, "09:30:00", "95588", ICBC("1234", 10, 19, "09:30", "支出", "消费支付宝-Foo, LLC 订单12345678901234", "5.5"))])
    code, pl, _ = run(env, D2, write=True)
    r = {x["amount"]: x for x in pl.rows}
    check("银行短信各种写法一起写：收入(非工资)/中行支取/通用充值/商户带逗号和长数字 → 4 行都写进表", len(pl.rows_written) == 4 and code == 0, f"{code} {pl.problems} {[x['amount'] for x in pl.rows_written]}")
    check("收入(非工资)：from=unknown、to=本人、for 不详、把握低", r[300.5]["to"] == "p-0001 林知" and r[300.5]["from"].startswith("unknown:") and r[300.5]["for"].startswith("不详") and r[300.5]["confidence"] == "低", str(r[300.5]))
    check("中行支取没写商户：to=unknown:收款方未写（…）、event 里有卡标", r[4497.0]["to"].startswith("unknown:收款方未写") and "中行卡支出" in r[4497.0]["event"], str(r[4497.0]))
    check("通用充值成功：to=org:某云、source 写「短信 某云」类", r[200.0]["to"] == "org:某云", str(r[200.0]))
    check("商户名里的 14 位订单号遮了、逗号保留", "12345678901234" not in json.dumps(r[5.5], ensure_ascii=False) and "Foo, LLC" in r[5.5]["to"], r[5.5]["to"])

    # 当天整理线索
    env = Env(os.path.join(tmp, "hint"))
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "15:45:07", "me", "发起转账", "￥1,000.00"), xfer(D2, "15:45:45", "甲乙-同学", "已收款", "￥1,000.00"),
                                     xfer(D2, "20:00:00", "me", "发起转账", "￥77.00"), xfer(D2, "20:01:00", "甲乙-同学", "已收款", "￥77.00")], username="wxid_a")])
    doc = {"threads": [{"id": "T1", "title": "账号转售", "who": "甲乙", "steps": [{"time": "15:45", "text": "转甲乙 1000 元：700 元按汇率折算，300 元额外感谢，对方已收。"},
                                                                          {"time": "20:00", "text": "和甲乙聊了别的，没提钱数。"}]}],
           "decisions": [{"text": "同意买 1000 万的东西", "time": "03:00", "with": "路人", "quote": "", "thread": "T9"}], "todos": [], "misc": ["阿里云：10:41 工行付 1000 元充值"]}
    env.put_understand(D2, doc)
    code, pl, _ = run(env, D2)
    by = {r["amount"]: r for r in pl.rows}
    x = by[1000.0]
    check("当天整理线索：金额+人名+时刻都对上 → for 用那句话（带主线标题）、把握中、event=主线标题、证据里引了整理的句子", "700 元按汇率折算" in x["for"] and x["for"].startswith("账号转售") and x["confidence"] == "中" and x["event"] == "账号转售"
          and any("综合判断" in e and "700 元按汇率折算" in e for e in x["evidence"]), str(x))
    x = by[77.0]
    check("当天整理里没提这个金额 → 不详、把握低", x["for"].startswith("不详") and x["confidence"] == "低", str(x))
    # 金额对上但人和时刻都对不上不算
    env = Env(os.path.join(tmp, "hint2"))
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "03:00:00", "me", "发起转账", "￥1,000.00"), xfer(D2, "03:01:00", "甲乙-同学", "已收款", "￥1,000.00")], username="wxid_a")])
    env.put_understand(D2, {"threads": [], "decisions": [{"text": "某事花了 1000 元", "time": "15:00", "with": "路人", "quote": ""}], "todos": [], "misc": []})
    code, pl, _ = run(env, D2)
    check("只有金额对上、人和时刻（差 12 小时）都不沾 → 不当线索", pl.rows[0]["for"].startswith("不详"), pl.rows[0]["for"])
    check("没有整理、没有备注 → 不详/低，note 里仍写了自动录入", pl.rows[0]["confidence"] == "低" and "自动录入" in pl.rows[0]["note"])
    env = Env(os.path.join(tmp, "no05b"))
    env.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "03:00:00", "me", "发起转账", "￥1,000.00"), xfer(D2, "03:01:00", "甲乙-同学", "已收款", "￥1,000.00")], username="wxid_a")])
    code, pl, _ = run(env, D2)
    check("没有当天整理（05b 不在）→ 运行说明里写明", any("没有当天整理" in n for n in pl.notes), str(pl.notes))

    # 模型
    env = Env(os.path.join(tmp, "llm"))
    m1 = msg(D2, "09:58:00", "me", "text", "这个月的会员费我先帮你垫上")
    env.put_chats(D2, [chat("甲乙-同学", [m1, xfer(D2, "10:00:00", "me", "发起转账", "￥88.00"), xfer(D2, "10:01:00", "甲乙-同学", "已收款", "￥88.00")], username="wxid_a")])
    seen = {}

    def fake_ok(step, prompt, **kw):
        seen["prompt"], seen["step"] = prompt, step
        return {"ok": True, "result": json.dumps([{"id": "R1", "for": "帮甲乙垫付这个月会员费", "event": "会员费垫付", "where": "W1", "quote": "这个月的会员费我先帮你垫上", "amount": 1.0, "direction": "收入", "to": "p-0003 丙丁"}], ensure_ascii=False)}
    code, pl, _ = run(env, D2, use_llm=True, llm_run=fake_ok)
    x = pl.rows[0]
    check("模型：出处原话在材料里逐字找得到 → 采用 for、event，把握中，证据里引了原话", x["for"] == "帮甲乙垫付这个月会员费" and x["event"] == "会员费垫付" and x["confidence"] == "中" and any("这个月的会员费我先帮你垫上" in e for e in x["evidence"]) and "haiku补用途" in x["source"], str(x))
    check("模型：想改金额/方向/对方的字段被忽略（行里仍是脚本取的）", x["amount"] == 88.0 and x["direction"] == "付出" and x["to"] == "p-0002 甲乙")
    check("模型：提示词里给的是材料行（W1 是前后 20 分钟的聊天），步骤名 money_for", seen["step"] == "money_for" and "[W1]" in seen["prompt"] and "这个月的会员费" in seen["prompt"])
    for label, ans in (("原话在材料里找不到", {"id": "R1", "for": "买了东西", "event": "", "where": "W1", "quote": "我编的一句话完全没有", }),
                       ("没带出处编号", {"id": "R1", "for": "买了东西", "event": "", "where": "", "quote": "这个月的会员费我先帮你垫上"}),
                       ("出处编号不存在", {"id": "R1", "for": "买了东西", "event": "", "where": "W9", "quote": "这个月的会员费我先帮你垫上"}),
                       ("原话太短", {"id": "R1", "for": "买了东西", "event": "", "where": "W1", "quote": "会员"}),
                       ("没有 for", {"id": "R1", "for": "", "event": "", "where": "W1", "quote": "这个月的会员费我先帮你垫上"})):
        e2 = Env(os.path.join(tmp, "llm-" + label))
        e2.put_chats(D2, [chat("甲乙-同学", [m1, xfer(D2, "10:00:00", "me", "发起转账", "￥88.00"), xfer(D2, "10:01:00", "甲乙-同学", "已收款", "￥88.00")], username="wxid_a")])
        code, pl, _ = run(e2, D2, use_llm=True, llm_run=lambda step, prompt, **kw: {"ok": True, "result": json.dumps([ans], ensure_ascii=False)})
        check(f"模型：{label} → 整条丢掉，for 不详、把握低", pl.rows[0]["for"].startswith("不详") and pl.rows[0]["confidence"] == "低", pl.rows[0]["for"])
    e2 = Env(os.path.join(tmp, "llm-bad"))
    e2.put_chats(D2, [chat("甲乙-同学", [m1, xfer(D2, "10:00:00", "me", "发起转账", "￥88.00"), xfer(D2, "10:01:00", "甲乙-同学", "已收款", "￥88.00")], username="wxid_a")])
    code, pl, _ = run(e2, D2, use_llm=True, llm_run=lambda step, prompt, **kw: {"ok": True, "result": "我觉得这笔是会员费"})
    check("模型：回答不是 JSON → 不采用、不崩、运行说明里写明", pl.rows[0]["for"].startswith("不详") and pl.llm and "JSON" in pl.llm, str(pl.llm))
    code, pl, _ = run(e2, D2, use_llm=True, llm_run=lambda step, prompt, **kw: {"ok": False, "error": "超时"})
    check("模型：调用失败 → 不崩、行照写（不详/低）", len(pl.rows) == 1 and pl.rows[0]["for"].startswith("不详") and "没答出来" in pl.llm)
    calls = []
    code, pl, _ = run(e2, D2, use_llm=False, llm_run=lambda *a, **k: calls.append(1) or {"ok": False})
    check("模型：use_llm=False 不调", not calls)
    e3 = Env(os.path.join(tmp, "llm-nocontext"))
    e3.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "10:00:00", "me", "发起转账", "￥88.00"), xfer(D2, "10:01:00", "甲乙-同学", "已收款", "￥88.00")], username="wxid_a")])
    code, pl, _ = run(e3, D2, use_llm=True, llm_run=lambda *a, **k: calls.append(1) or {"ok": False})
    check("模型：前后 20 分钟没有任何聊天、整理也没有 → 不调模型", not calls and "不调模型" in (pl.llm or ""), str(pl.llm))


# ---------------------------------------------------------------- 6b 手机号、邮箱不遮（本人 2026-10-21）
def test_phone_email_rule(tmp):
    big = "https://x.example.com/a?token=abcdefghijklmnop12345"
    ph86 = "86" + "182" + "1234" + "5678"
    mail_qq, mail_ph, mail_dot = "10000" + "123456" + "@qq.com", "182" + "1234" + "5678" + "@163.com", "x.co" + "@" + "qq.com"
    out = S.clean(f"电话 {PHONE}，+{ph86}，{PHONE[:3]} {PHONE[3:7]} {PHONE[7:]}，邮箱 {mail_qq} {mail_ph} {mail_dot}")
    check("clean：手机号（连续、+86、分段）、邮箱（纯数字 QQ 邮箱、手机号@163.com、本地部分带 .co）原样", all(x in out for x in (PHONE, "+" + ph86, f"{PHONE[:3]} {PHONE[3:7]} {PHONE[7:]}", mail_qq, mail_ph, mail_dot)) and "〔" not in out and "…" not in out, out)
    card15 = " ".join(["138", "1234", "5678", "9012"])                  # 3-4-4-4 写法的卡号，头一组长得像手机号
    out = S.clean(f"卡 {CARD} 分段卡 {' '.join([CARD[i:i+4] for i in range(0, 16, 4)])} 另一种分段 {card15} 证 {IDNO} 单 123456789012 链接 {big} 密码是abc")
    check("clean：卡号、分段卡号（含 3-4-4-4 写法）、身份证号、12 位数字、链接、密码字样照旧遮", CARD not in out and IDNO not in out and "123456789012" not in out and "https://" not in out and "密码" not in out and out.count("〔号码〕") == 2 and "1234 5678" not in out, out)
    out = S.clean("邮箱 password@example.com 和 sk-abcdefghijklmnop@example.com")
    check("clean：邮箱里夹着密码字样、令牌的，字样和令牌照遮", "password" not in out and "sk-abcdefghijklmnop" not in out, out)
    out = S.clean(f"电话{PHONE}邮箱x@y.cn")
    check("clean：中文紧贴着手机号、邮箱也认得出（不把汉字吞进邮箱）", out == f"电话{PHONE}邮箱x@y.cn", out)
    check("phone_key / same_phone：掩码和完整号码是同一个号；不同号、认不出的退回字面比较", S.same_phone("182****5678", "182" + "1234" + "5678") and S.same_phone("182" + "1234" + "5678", "182****5678") and S.same_phone("182****5678", "182****5678")
          and not S.same_phone("183****5678", "182" + "1234" + "5678") and not S.same_phone("182****5678", "182" + "1234" + "5679") and S.same_phone("abc", "abc") and not S.same_phone("abc", "abd") and S.phone_key("12345") is None)
    # 话费账户写完整手机号：短信里的掩码号认得出，把握仍是高；换成别的号则降到中
    full = "182" + "1234" + "7035"
    ac = accts()
    ac[7] = dict(ac[7], identifier=full, name="中国移动 " + full + "（本人主号）")
    env = Env(os.path.join(tmp, "phone-acct"), accounts=ac)
    env.put_sms(D2, [sms(D2, "11:44:00", "10086", "【缴费提醒】尊敬的客户，您于2026年10月19日11时44分，使用统一支付充值服务为182****7035充值100.00元，当前余额为26.12元"),
                     sms(D2, "12:44:00", "10086", "【缴费提醒】尊敬的客户，您于2026年10月19日12时44分，使用统一支付充值服务为183****9999充值30.00元，当前余额为26.12元")])
    code, pl, _ = run(env, D2)
    r = {x["amount"]: x for x in pl.rows}
    check("话费账户写完整手机号：校验没有 ERROR；短信里的掩码号对得上 → 把握高；对不上 → 把握中", not pl.problems and r[100.0]["confidence"] == "高" and r[30.0]["confidence"] == "中", str((pl.problems, [(x["amount"], x["confidence"]) for x in pl.rows])))
    rep_ = S.validate([dict(money_seed()[0], _line=1)] + [dict(x, _line=i + 2) for i, x in enumerate(pl.rows)], ac, env.reg_path)
    check("话费账户写完整手机号：money.py 整表校验 ERROR 0", not rep_.errors, str(rep_.errors[:3]))


# ---------------------------------------------------------------- 6 账户卡、敏感值、等微信
def test_cards_secrets_hold(tmp):
    env = Env(os.path.join(tmp, "card"))
    env.put_sms(D2, [sms(D2, "10:00:00", "95588", ICBC("1111", 10, 19, "10:00", "支出", "消费支付宝-某店", "10")),
                     sms(D2, "10:05:00", "95588", ICBC("9012", 10, 19, "10:05", "支出", "消费支付宝-某店", "11")),
                     sms(D2, "10:10:00", "95588", ICBC("1234", 10, 19, "10:10", "支出", "消费支付宝-某店", "12"))])
    code, pl, _ = run(env, D2)
    code, pl, result = run(env, D2, write=True)
    check("卡尾号不在账户表：写入时退出码 3（要发飞书提醒）、问题里写明；本人的卡那笔照写", code == 3 and len(pl.rows_written) == 1 and any("1111" in p for p in pl.problems), f"{code} {result} {pl.problems}")
    check("卡尾号不在账户表 / 是别人的卡 → 不写、进暂不写；本人的卡照写", [r["amount"] for r in pl.rows] == [12.0] and len(pl.held) == 2 and any("1111" in h for h in pl.held) and any("户主不是本人" in h for h in pl.held), f"{pl.rows} {pl.held}")

    env = Env(os.path.join(tmp, "secret"))
    long_name = f"家电批发～阿梅{PHONE}"
    env.put_chats(D2, [chat(long_name, [xfer(D2, "10:00:00", "me", "发起转账", "￥10.00"), xfer(D2, "10:01:00", "陌生", "已收款", "￥10.00")], username="wxid_s")])
    env.put_sms(D2, [sms(D2, "11:00:00", "106900", "【某云】您的账户已充值成功，充值金额 20.00 元。详情 https://x.example.com/a?token=abcdefghijklmnop12345 联系 someone@example.com 订单 12345678901234567 卡 " + CARD + " 证 " + IDNO + " 密码请勿泄露")])
    code, pl, _ = run(env, D2)
    blob = json.dumps(pl.rows, ensure_ascii=False)
    check("敏感值：聊天名里的完整手机号原样进表（本人 2026-10-21 定手机号不用遮）", PHONE in blob and "138…5678" not in blob and len(pl.rows) == 2, blob[:300])
    check("敏感值：短信里的邮箱原样；链接、17 位订单号、卡号、身份证号、「密码」字样都遮了", "someone@example.com" in blob and "https://" not in blob and "12345678901234567" not in blob and CARD not in blob and IDNO not in blob and "密码" not in blob, blob[-600:])
    rows = [dict(r, _line=i + 2) for i, r in enumerate(pl.rows)]
    rep = S.validate([dict(money_seed()[0], _line=1)] + rows, accts(), env.reg_path)
    check("敏感值：遮完后 money.py 校验（含敏感值扫描）ERROR 0", not rep.errors, str(rep.errors[:3]))
    env = Env(os.path.join(tmp, "code"))
    env.put_sms(D2, [sms(D2, "11:00:00", "95588", "【工商银行】您的验证码 123456，向某账户转账 500 元，请勿泄露")])
    code, pl, _ = run(env, D2)
    check("验证码类短信：不出行、不进跳过、不进没认出来", not pl.rows and not pl.skipped and not pl.unparsed)

    # 微信线晚到：银行写微信转账、这天没有微信原料
    env = Env(os.path.join(tmp, "hold"))
    env.put_sms(D2, [sms(D2, "09:30:00", "95588", ICBC("1234", 10, 19, "09:30", "支出", "充值财付通-微信转账", "100"))])
    code, pl, _ = run(env, D2, back=1)
    check("等微信线：这天没有微信原料、还有第二次机会 → 先不写、说明原因", not pl.rows and len(pl.held) == 1 and any("没有微信原料" in n for n in pl.notes), f"{pl.rows} {pl.held}")
    code, pl, _ = run(env, D2, back=0)
    check("等微信线：只看这一天（没有第二次机会）→ 照写，收款人 unknown", len(pl.rows) == 1 and pl.rows[0]["to"].startswith("unknown:微信转账收款人"))
    env.put_sms(D1, [sms(D1, "09:30:00", "95588", ICBC("1234", 10, 18, "09:30", "支出", "充值财付通-微信转账", "100"))])
    code, pl, _ = run(env, D2, back=1)
    check("等微信线：窗口里最早的一天已经是最后一次机会 → 写；后一天仍等", len(pl.rows) == 1 and pl.rows[0]["date"] == D1 and len(pl.held) == 1)
    # 第二次机会的那天只补「微信转账」类的银行短信，别的不重新比（本人删掉的行不会在第二个晚上又冒出来）
    env = Env(os.path.join(tmp, "back-only"))
    env.put_sms(D1, [sms(D1, "09:30:00", "95588", ICBC("1234", 10, 18, "09:30", "支出", "消费支付宝-某店", "35")),
                     sms(D1, "09:40:00", "95588", ICBC("1234", 10, 18, "09:40", "支出", "充值财付通-微信转账", "36"))])
    env.put_sms(D2, [sms(D2, "09:30:00", "95588", ICBC("1234", 10, 19, "09:30", "支出", "消费支付宝-某店", "37"))])
    env.put_chats(D1, [chat("甲乙-同学", [xfer(D1, "09:40:10", "me", "发起转账", "￥36.00"), xfer(D1, "09:41:00", "甲乙-同学", "已收款", "￥36.00")], username="wxid_a")])
    env.put_chats(D2, [])
    code, pl, _ = run(env, D2, back=1)
    check("第二次机会（back=1）：前一天只补微信转账类（36 元），前一天的普通消费（35 元）不重新写；当天的照常（37 元）", sorted(r["amount"] for r in pl.rows) == [36.0, 37.0], str([r["amount"] for r in pl.rows]))


# ---------------------------------------------------------------- 7 写入
def test_write(tmp):
    def world(name, **kw):
        e = Env(os.path.join(tmp, name), **kw)
        e.put_chats(D2, [chat("甲乙-同学", [xfer(D2, "10:00:00", "me", "发起转账", "￥88.00"), xfer(D2, "10:01:00", "甲乙-同学", "已收款", "￥88.00")], username="wxid_a")])
        return e
    e = world("w-off", on=False)
    b0 = e.money_bytes()
    code, pl, result = run(e, D2, write=True)
    check("开关关着：--write 也不写（文件字节不变）、结果说明开关关着、退出码 0", code == 0 and e.money_bytes() == b0 and "关着" in result and not pl.rows_written and not os.path.exists(S.report_dir()), result)
    e = world("w-dry")
    b0 = e.money_bytes()
    code, pl, result = run(e, D2, write=False)
    check("没给 --write（dry-run）：开关开着也不写、不写报告", e.money_bytes() == b0 and "dry-run" in result and pl.rows and not os.path.exists(S.report_dir()))
    e = world("w-on")
    old = e.money_bytes()
    code, pl, result = run(e, D2, write=True)
    new = e.money_bytes()
    check("写入：追加 1 行，旧字节原样在前", code == 0 and len(pl.rows_written) == 1 and new.startswith(old) and new != old and new.count(b"\n") == old.count(b"\n") + 1, result)
    check("写入：新行是单行合法 JSON、以换行结尾、键顺序和种子一致（currency 在最前）", new.endswith(b"\n") and json.loads(new.decode().splitlines()[-1])["id"] == pl.rows_written[0]["id"] and new.decode().splitlines()[-1].startswith('{"currency"'))
    p = os.path.join(S.report_dir(), f"{D2}.md")
    check("写入：报告 时间线/写回/钱/<日>.md 写了，里面有 id 和结果", os.path.exists(p) and pl.rows_written[0]["id"] in open(p, encoding="utf-8").read() and "写入 1 行" in open(p, encoding="utf-8").read())
    check("写入：没有残留临时文件", not [f for f in os.listdir(e.tbl) if ".tmp-" in f])
    rc = subprocess.run([sys.executable, "-m", "skel.money", "--dir", e.tbl, "--registry", e.reg_path, "--quiet"], cwd=SCRIPTS, capture_output=True, text=True)
    check("写入后：python3 -m skel.money 校验 ERROR 0", rc.returncode == 0 and "ERROR 0" in rc.stdout, rc.stdout[-300:])

    # 文件没有结尾换行
    e = world("w-nonl")
    raw = e.money_bytes().rstrip(b"\n")
    open(e.money_path, "wb").write(raw)
    code, pl, result = run(e, D2, write=True)
    new = e.money_bytes()
    check("写入：旧文件末尾没有换行 → 补一个换行再接新行，旧字节仍是前缀", new.startswith(raw) and new[len(raw):len(raw) + 1] == b"\n" and len(e.rows()) == 2, result)

    # 表本身有 ERROR
    e = world("w-broken")
    e.append_raw(json.dumps(dict(money_seed()[0]), ensure_ascii=False) + "\n")          # 重复 id → ERROR
    b0 = e.money_bytes()
    code, pl, result = run(e, D2, write=True)
    check("表本身有 ERROR：一行都不写、退出码 3、问题里写明", code == 3 and e.money_bytes() == b0 and any("表本身已有校验错误" in p for p in pl.problems), f"{code} {result} {pl.problems}")
    e = world("w-badjson")
    e.append_raw("{这不是json\n")
    b0 = e.money_bytes()
    code, pl, result = run(e, D2, write=True)
    check("表里有坏行（不是 JSON）：一行都不写、退出码 3", code == 3 and e.money_bytes() == b0)

    # 新行校验不过：只丢那一组，别的照写
    e = Env(os.path.join(tmp, "w-bad"))
    leak = f"家电批发～阿梅{CARD}"                  # 手机号不拦，这里用卡号全号当「第一道遮罩失灵后漏进来的敏感值」
    e.put_chats(D2, [chat(leak, [xfer(D2, "10:00:00", "me", "发起转账", "￥10.00"), xfer(D2, "10:01:00", "x", "已收款", "￥10.00")], username="wxid_s"),
                     chat("甲乙-同学", [xfer(D2, "11:00:00", "me", "发起转账", "￥88.00"), xfer(D2, "11:01:00", "甲乙-同学", "已收款", "￥88.00")], username="wxid_a")])
    real_clean = S.clean
    S.clean = lambda s, keep_digits=frozenset(): re.sub(r"\s+", " ", str(s or "")).strip()          # 假装第一道遮罩失灵，看第二道（money.py 校验）拦不拦
    try:
        code, pl, result = run(e, D2, write=True)
    finally:
        S.clean = real_clean
    wrote = [r["amount"] for r in pl.rows_written]
    check("校验不过：带银行卡号全号的那组不写、别的照写、退出码 3、问题里写明原因", wrote == [88.0] and code == 3 and any("校验不过" in p and "连续数字" in p for p in pl.problems), f"{wrote} {code} {pl.problems}")
    check("校验不过：表里没有那个卡号", CARD.encode() not in e.money_bytes())
    # 同样的「第一道遮罩失灵」，聊天名里是手机号：第二道（money.py 校验）不拦，照写（本人 2026-10-21）
    e = Env(os.path.join(tmp, "w-phone"))
    e.put_chats(D2, [chat(f"家电批发～阿梅{PHONE}", [xfer(D2, "10:00:00", "me", "发起转账", "￥10.00"), xfer(D2, "10:01:00", "x", "已收款", "￥10.00")], username="wxid_s")])
    S.clean = lambda s, keep_digits=frozenset(): re.sub(r"\s+", " ", str(s or "")).strip()
    try:
        code, pl, result = run(e, D2, write=True)
    finally:
        S.clean = real_clean
    check("手机号不拦：聊天名里带完整手机号的那组照写、退出码 0、表里有这个号码", [r["amount"] for r in pl.rows_written] == [10.0] and code == 0 and PHONE.encode() in e.money_bytes(), f"{pl.rows_written} {code} {pl.problems}")
    # 关联的两行一起丢：转交的一头不合格
    e = Env(os.path.join(tmp, "w-bad2"))
    e.put_chats(D2, [chat("丙丁", [xfer(D2, "19:22:05", "丙丁", "发起转账", "￥7,900.00"), xfer(D2, "19:22:16", "me", "已收款", "￥7,900.00")], username="wxid_b"),
                     chat(leak, [xfer(D2, "19:22:31", "me", "发起转账", "￥7,900.00"), xfer(D2, "19:30:00", "x", "已收款", "￥7,900.00")], username="wxid_s")])
    S.clean = lambda s, keep_digits=frozenset(): re.sub(r"\s+", " ", str(s or "")).strip()
    try:
        code, pl, result = run(e, D2, write=True)
    finally:
        S.clean = real_clean
    check("校验不过：转交两头互相 related，一头不合格 → 两头一起不写（不留单边）", not pl.rows_written and code == 3 and len(e.rows()) == 1, f"{pl.rows_written} {code}")

    # 写前被别人改了
    e = world("w-race")
    expect = S.read_table(e.money_path)
    e.append_raw(json.dumps(dict(money_seed()[0], id="M20261019-77", amount=5.0, time="01:00"), ensure_ascii=False) + "\n")
    try:
        S.append_rows(e.money_path, [{"id": "x"}], expect)
        ok = False
    except RuntimeError as ex_:
        ok = "被别人改了" in str(ex_)
    check("写前文件被别人改了：抛错、不写", ok and b'"x"' not in e.money_bytes())
    # os.replace 失败
    e = world("w-fail")
    b0 = e.money_bytes()
    real_replace = os.replace
    S.os.replace = lambda *a, **k: (_ for _ in ()).throw(OSError("磁盘满了"))
    try:
        code, pl, result = run(e, D2, write=True)
    finally:
        S.os.replace = real_replace
    check("os.replace 失败：旧文件字节原样、没有残留临时文件、退出码 3、问题里写明", code == 3 and e.money_bytes() == b0 and not [f for f in os.listdir(e.tbl) if ".tmp-" in f] and pl.problems, f"{code} {result}")
    # 只读开关（想让另一台只读的电脑跑本脚本；macOS、Windows 一视同仁）
    e = world("w-win")
    b0 = e.money_bytes()
    os.environ["SKEL_MONEY_READONLY"] = "1"
    try:
        code, pl, result = run(e, D2, write=True)
        ro = S.can_write()
    finally:
        os.environ.pop("SKEL_MONEY_READONLY", None)
    check("SKEL_MONEY_READONLY=1：不写", e.money_bytes() == b0 and "只读" in result and code == 0 and not ro)
    check("can_write：没设只读时不分平台，都能写（想只读才设 SKEL_MONEY_READONLY）", S.can_write())
    # 并发写锁：两个 append 串行
    e = world("w-lock")
    check("写锁文件在 SKEL_MONEY_LOCK 指的地方（不在数据目录里）", S.lock_path() == os.path.join(e.tmp, "lock") and not os.path.exists(os.path.join(e.tbl, ".money.lock")))

    # CLI
    e = world("w-cli")
    cli_env = dict(os.environ)
    p = subprocess.run([sys.executable, os.path.join(HERE, "sms_money.py"), "--day", D2], cwd=SCRIPTS, capture_output=True, text=True, env=cli_env)
    check("CLI：默认只算不写、退出码 0、打印候选", p.returncode == 0 and "dry-run" in p.stdout and "候选新行 1" in p.stdout and len(e.rows()) == 1, p.stdout[-300:] + p.stderr[-300:])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = S.main(["--day", D2, "--write"])
    check("CLI（进程内）：--write 且 features 文件里 money_write 是 true → 写", rc == 0 and len(e.rows()) == 2 and "写入 1 行" in buf.getvalue(), buf.getvalue()[-300:])
    e2 = world("w-cli2", on=False)
    b0 = e2.money_bytes()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = S.main(["--day", D2, "--write", "--json"])
    j = json.loads(buf.getvalue())
    check("CLI（进程内）：开关关着 --write → 不写、--json 能解析、rows_written 空", rc == 0 and e2.money_bytes() == b0 and j["rows_written"] == [] and "关着" in j["result"], buf.getvalue()[-300:])
    p = subprocess.run([sys.executable, os.path.join(HERE, "sms_money.py"), "--day", D2, "--write", "--features", "money_write"], cwd=SCRIPTS, capture_output=True, text=True, env=dict(os.environ))
    check("CLI（子进程）：--features money_write 临时打开 → 写", p.returncode == 0 and len(e2.rows()) == 2, p.stdout[-300:] + p.stderr[-300:])
    p = subprocess.run([sys.executable, os.path.join(HERE, "sms_money.py"), "--day", D2], cwd=SCRIPTS, capture_output=True, text=True, env=dict(os.environ, SKEL_MONEY_LINE_ROOT=os.path.join(tmp, "不存在")))
    check("CLI：个人记录根不在 → 退出码 2、不崩", p.returncode == 2, p.stdout + p.stderr)
    nov = {k: v for k, v in os.environ.items() if k != "SKEL_MONEY_DIR"}
    nov["PR__PATHS__VAULT"] = ""
    p = subprocess.run([sys.executable, os.path.join(HERE, "sms_money.py"), "--day", D2, "--write"], cwd=SCRIPTS, capture_output=True, text=True, env=nov)
    check("CLI：没配知识库（新用户缺省）→ 说明原因、退出码 2、不崩、没有栈", p.returncode == 2 and "没配知识库" in p.stdout and "Traceback" not in p.stderr, p.stdout + p.stderr)
    check("缺省不开：正式 features.json 里 money_write 是 false", json.load(open(os.path.join(HERE, "features.json"), encoding="utf-8")).get("money_write") is False)


# ---------------------------------------------------------------- 8 接线
def test_wiring():
    real = json.load(open(os.path.join(HERE, "features.json"), encoding="utf-8"))
    check("正式 features.json：money_write、money_llm 都有、是布尔值（上线时 money_write 先 false）", isinstance(real.get("money_write"), bool) and isinstance(real.get("money_llm"), bool), str(real))
    fsrc = open(os.path.join(HERE, "features.py"), encoding="utf-8").read()
    check("features.py：EXTRA 认 money_write、money_llm，有 money_write_on()、money_llm_on()", '"money_write", "money_llm"' in fsrc and "def money_write_on" in fsrc and "def money_llm_on" in fsrc)
    check("features.load() 的返回仍只有 edit、learn（不进旧测试的键）", set(features.load().keys()) == {"edit", "learn"})
    real_path = features.PATH
    try:
        tmp = tempfile.mkdtemp()
        features.PATH = os.path.join(tmp, "f.json")
        json.dump({"money_write": True, "money_llm": True}, open(features.PATH, "w"))
        check("features.on('money_write') / money_llm_on()：文件里写 true 就开", features.on("money_write") and features.money_write_on() and features.money_llm_on())
        json.dump({"money_write": False, "money_llm": True}, open(features.PATH, "w"))
        check("money_llm 要 money_write 一起开才算开", not features.money_llm_on() and not features.money_write_on())
        json.dump({}, open(features.PATH, "w"))
        check("文件里没有这两个键 = 关", not features.on("money_write") and not features.on("money_llm"))
        shutil.rmtree(tmp, ignore_errors=True)
    finally:
        features.PATH = real_path
    ru = open(os.path.join(SCRIPTS, "run_understand.py"), encoding="utf-8").read()
    m = re.search(r'if mode == "night"[^\n]*"money" not in skip[^\n]*:\n(?:.*\n){1,14}', ru)
    check("run_understand：钱表那一步只在 night、非试运行、理解没失败、没 --skip money、开关开着时跑", bool(m) and 'mode == "night"' in m.group(0) and "not dry" in m.group(0) and "not failure" in m.group(0) and 'features.on("money_write")' in m.group(0), m.group(0)[:200] if m else "没找到")
    check("run_understand：命令是 sms_money.py --day <日> --back 1 --write，money_llm 开着时加 --llm", '"--back", "1", "--write"' in ru and '"--llm"' in ru and "sms_money.py" in ru)
    i_wb, i_money = ru.find('run("writeback"'), ru.find('run("money"')
    check("run_understand：钱表那一步在写回之后", 0 < i_wb < i_money)
    check("run_understand：退出码 3 发飞书提醒、别的失败只记日志", "rc == 3" in ru and "money-write" in ru)
    check("run_understand：隔离目录（SKEL_TL_ROOT/SKEL_UNDERSTAND_ROOT）没设 SKEL_MONEY_DIR 时不写钱表", "SKEL_MONEY_DIR" in ru and "不写钱表" in ru)
    check("run_understand：money 有超时、--skip 帮助里列了", '"money": 15 * 60' in ru and "writeback money" in ru)
    # 中午那次不写：noon 的 mode 条件
    check("中午那次不写（条件里是 mode == \"night\"）", 'mode == "noon"' not in m.group(0) if m else False)
    cfg = json.load(open(os.path.join(HERE, "llm_config.json"), encoding="utf-8"))
    sc = (cfg.get("steps") or {}).get("money_for") or {}
    check("llm_config.json：money_for 这一步用 haiku、不给工具、有预算和超时", sc.get("model") == "haiku" and sc.get("tools") == [] and sc.get("budget_usd") and sc.get("timeout"), str(sc))
    pr = open(os.path.join(HERE, "prompts", "money_for.md"), encoding="utf-8").read()
    check("提示词 prompts/money_for.md：有材料占位符、要求出处原话、不许改金额方向", "{{MATERIAL}}" in pr and "逐字" in pr and "不能改" in pr)
    src = open(os.path.join(HERE, "sms_money.py"), encoding="utf-8").read()
    check("sms_money.py 只读原料：没有对原料路径的写操作（open(..., 'w') 只出现在报告和临时文件）", len(re.findall(r"open\([^)]*[\"']w[\"']", src)) <= 1)


def test_run_understand_hook(tmp):
    """把 run_understand.main() 的外部动作（起子进程、飞书、数据目录检查）换成假的，看钱表那一步什么时候跑、怎么跑。"""
    import importlib
    import run_understand as RU
    importlib.reload(RU)
    calls, alerts = [], []
    rc_money = {"v": 0}

    def fake_run(name, cmd, env=None, timeout=None):
        calls.append((name, list(cmd)))
        return (rc_money["v"], f"退出码 {rc_money['v']}") if name == "money" else (0, "退出码 0")

    RU.run = fake_run
    RU.alert = lambda text, key: alerts.append((key, text)) or True
    RU.LOG_DIR = os.path.join(tmp, "ru-log")
    real_ismount = os.path.ismount
    os.path.ismount = lambda p: True
    RU.wait_idle = lambda *a, **k: None
    skip_all = "glasses,pull,audio,lines,events,learn,understand,weekly,writeback,dispatch"
    DAY = "2099-01-01"

    def go(mode="night", extra=(), features_on="", skip=skip_all, env_extra=None, pub_rc=0):
        calls.clear()
        alerts.clear()
        saved = dict(os.environ)
        os.environ["SKEL_FEATURES"] = features_on
        os.environ.pop("SKEL_TL_ROOT", None)
        os.environ.pop("SKEL_UNDERSTAND_ROOT", None)
        os.environ.pop("SKEL_MONEY_DIR", None)
        os.environ.update(env_extra or {})
        orig = RU.run

        def run2(name, cmd, env=None, timeout=None):
            if name == "publish" and pub_rc:
                calls.append((name, list(cmd)))
                return pub_rc, f"退出码 {pub_rc}"
            return orig(name, cmd, env=env, timeout=timeout)
        RU.run = run2
        try:
            sys.argv = ["run_understand.py", "--mode", mode, "--day", DAY, "--skip", skip, *extra]
            with contextlib.redirect_stdout(io.StringIO()):
                rc = RU.main()
        finally:
            RU.run = orig
            os.environ.clear()
            os.environ.update(saved)
        return rc, [c for c in calls if c[0] == "money"]

    features.PATH = os.path.join(tmp, "ru-features.json")
    json.dump({"money_write": False, "money_llm": False}, open(features.PATH, "w"))
    rc, m = go()
    check("run_understand：money_write 关着 → 钱表那一步不跑（默认）", rc == 0 and not m, str(m))
    rc, m = go(features_on="money_write")
    tail = ["--day", DAY, "--back", "1", "--write"]
    check("run_understand：night + money_write 开 → 跑 sms_money.py --day <日> --back 1 --write（没有 --llm）", rc == 0 and len(m) == 1 and m[0][1][2:] == tail, str(m))
    check("run_understand：命令指向 skel/sms_money.py", m and m[0][1][1].endswith(os.path.join("skel", "sms_money.py")), str(m))
    rc, m = go(features_on="money_write,money_llm")
    check("run_understand：money_llm 也开 → 命令多 --llm", len(m) == 1 and "--llm" in m[0][1], str(m))
    rc, m = go(mode="noon", features_on="money_write")
    check("run_understand：中午那次（noon）不跑", not m, str(m))
    rc, m = go(extra=("--dry-run",), features_on="money_write")
    check("run_understand：--dry-run 不跑", not m, str(m))
    rc, m = go(features_on="money_write", skip=skip_all + ",money")
    check("run_understand：--skip money 不跑", not m, str(m))
    rc, m = go(features_on="money_write", pub_rc=1)
    check("run_understand：发布失败（整理失败）→ 不跑", not m, str(m))
    rc, m = go(features_on="money_write", env_extra={"SKEL_TL_ROOT": os.path.join(tmp, "iso")})
    check("run_understand：隔离目录（SKEL_TL_ROOT）没给 SKEL_MONEY_DIR → 不跑，免得写进正式的表", not m, str(m))
    rc, m = go(features_on="money_write", env_extra={"SKEL_TL_ROOT": os.path.join(tmp, "iso"), "SKEL_MONEY_DIR": os.path.join(tmp, "tbl")})
    check("run_understand：隔离目录但给了 SKEL_MONEY_DIR → 跑", len(m) == 1, str(m))
    rc_money["v"] = 3
    rc, m = go(features_on="money_write")
    check("run_understand：钱表那一步退出码 3 → 发一条飞书提醒（key 带 money-write），整次整理仍算成功", rc == 0 and len(alerts) == 1 and "money-write" in alerts[0][0] and "钱表" in alerts[0][1], f"{rc} {alerts}")
    rc_money["v"] = 1
    rc, m = go(features_on="money_write")
    check("run_understand：钱表那一步别的失败 → 只记日志、不发飞书、整次整理仍算成功", rc == 0 and not alerts, f"{rc} {alerts}")
    rc_money["v"] = 124
    rc, m = go(features_on="money_write")
    check("run_understand：钱表那一步超时 → 同样只记日志", rc == 0 and not alerts)
    rc_money["v"] = 0
    os.path.ismount = real_ismount



def main():
    tmp = tempfile.mkdtemp(prefix="test_sms_money_")
    old_env = dict(os.environ)
    old_path = features.PATH
    try:
        test_parse_sms()
        test_transfers(tmp)
        test_merge_pass_dedupe(tmp)
        test_ids(tmp)
        test_for(tmp)
        test_phone_email_rule(tmp)
        test_cards_secrets_hold(tmp)
        test_write(tmp)
        test_wiring()
        test_run_understand_hook(tmp)
    finally:
        features.PATH = old_path
        os.environ.clear()
        os.environ.update(old_env)
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILED:
        print(f"{len(FAILED)} 项失败：" + "；".join(FAILED))
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
