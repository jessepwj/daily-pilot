"""test_money：核对钱和账户两张表的校验与查询（skel/money.py，第 8 步，2026-10-20）。
  cd scripts && python3 -m skel.test_money      （最后一行「全部通过」）

覆盖：
  1 真表     data/money/money.jsonl、data/accounts/accounts.jsonl 对着真名册校验：ERROR 0（以后谁改了表、引入了错，run_tests.py 这里先红）。表和名册不在就跳过并说明
  2 好数据   临时目录里造一套小而全的好数据（转交链、月费约定、两个电费户、银行卡、订阅），校验 ERROR 0，退出码 0
  3 坏数据   在好数据上一次改坏一处，必须被拦：银行卡全号（连续 19 位和分段）｜身份证号（18 位）｜12 位以上其他长数字｜id 重复｜金额是字符串｜related 不互指｜名册里没有的人｜
             密码字样｜验证码字样｜长随机串｜银行卡 identifier 不是 ***尾号｜电费户号不是 13 位｜电费户没写 postal｜缺必填字段｜evidence 为空｜
             日期早于范围｜同时刻同金额同双方重复｜evidence 里的卡尾号账户表里没有｜字段叫 address｜转交进出不平给 WARN
             手机号、邮箱不拦（本人 2026-10-21）：完整手机号（连续、86 开头、分段）、邮箱（含纯数字的 QQ 邮箱、手机号@163.com）写进任何字段都过；话费账户 identifier 掩码或完整 11 位都过，别的写法才拦
  4 查询     --who（名字/别名/p-编号）、--account（户号/尾号/名字）、--owe；认不出的人说清楚
  5 接口     read_tables（SKEL_MONEY_DIR、SKEL_MONEY=off、坏行、缺文件、两张都空）｜select（按人、按词、同一件事的几行、没办完、某一天、天数窗口）｜
             一行文字（编号、方向、金额、状态、为了什么、关联、把握）和 safe 遮罩（卡号、身份证号遮；手机号、国网户号放行）｜import 不读文件
全部在临时目录里跑，不依赖真表内容会变（除了第 1 项）。只读，不写真表。
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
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
from skel import money as M  # noqa: E402

FAILED = []
# 测试用的“完整手机号、卡号、身份证号”不以整串字面量写在文件里（本文件、补丁、说明里都不留完整号码），用到时现拼
PHONE = "138" + "1234" + "5678"
PHONE86 = "+86 " + PHONE
PHONE_SPLIT = " ".join(["138", "1234", "5678"])
PHONE_MOBILE = "182" + "1234" + "5678"
CARD = "".join(["6222", "0212", "3456", "7890", "123"])
CARD_SPLIT = " ".join(["6222", "0212", "3456", "7890", "123"])
IDNO = "510101" + "19900101" + "123" + "4"
EMAIL = "who.test" + "@" + "example.com"
EMAIL_QQ = "10000" + "123456" + "@" + "qq.com"                  # 纯数字的 QQ 邮箱（11 位以上）：不能当成长数字
EMAIL_PHONE = PHONE_MOBILE + "@" + "163.com"                     # 手机号@163.com


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {' '.join(str(info).split())[:300]}" if info and not ok else ""))
    if not ok:
        FAILED.append(name)


# ---------------------------------------------------------------- 夹具：一套小而全的好数据
def registry_rows():
    base = {"kind": "person", "aliases": [], "asr_variants": [], "relation": "测试", "wechat": [], "contact_ids": [], "wiki_main": None, "merged_stems": [], "status": "确认", "first_seen": "2026-10-01", "sources": {}}
    return [dict(base, id="p-0001", name="林知", kind="self", aliases=["本人", "知哥"]),
            dict(base, id="p-0002", name="甲乙", aliases=["小甲"], asr_variants=["假一"]),
            dict(base, id="p-0003", name="丙丁"),
            dict(base, id="p-0004", name="戊己")]


def money_rows():
    ev = lambda *a: list(a)
    common = {"currency": "CNY", "tag": "个人", "note": "", "cycle": None, "source": "测试数据"}
    rows = [
        dict(common, id="M20261015-01", date="2026-10-15", time="10:00", amount=7000.0, direction="转交", **{"from": "p-0003 丙丁", "to": "p-0001 林知"}, **{"for": "丙丁出资 7000 买电脑，经本人转给甲乙代买"},
             status="已付", kind="转账", event="代买电脑", confidence="高", related=["M20261015-02"], evidence=ev("微信转账消息 · 10-15 10:00 丙丁发起 7000 元，本人 10:01 收款")),
        dict(common, id="M20261015-02", date="2026-10-15", time="10:05", amount=7000.0, direction="转交", **{"from": "p-0001 林知", "to": "p-0002 甲乙"}, **{"for": "转给甲乙，请她用教育认证代买电脑（给丙丁用）"},
             status="已付", kind="转账", event="代买电脑", confidence="高", related=["M20261015-01"], evidence=ev("微信转账消息 · 10-15 10:05 本人发起 7000 元，甲乙 10:20 收款")),
        dict(common, id="M20261016-01", date="2026-10-16", time="08:30", amount=100.0, direction="付出", **{"from": "p-0001 林知", "to": "org:国网四川电力"}, **{"for": "丛树家电费购电（户号 5101234567890）"},
             status="已付", kind="转账", event="电费", confidence="高", related=[], evidence=ev("国网短信 95598 · 10-16 08:30「户号5101234567890 成功购电100元」", "工商银行短信 95588 · 尾号1234卡10月16日08:30支出100元")),
        dict(common, id="M20261017-01", date="2026-10-17", time="12:00", amount=300.0, direction="付出", **{"from": "p-0001 林知", "to": "p-0004 戊己"}, **{"for": "戊己帮开账号的每月感谢"},
             status="待付", kind="约定", event="戊己月费", confidence="中", related=[], cycle="每月", note="金额来自微信原话，付款日未定", evidence=ev("微信原文 · 10-17 12:00「以后每个月再给你三百」")),
    ]
    return rows


def account_rows():
    base = {"postal": "", "user": "p-0001 林知", "payer": "p-0001 林知", "renew": None, "renew_note": "", "confidence": "高", "note": ""}
    return [
        dict(base, id="A001", kind="电费户", name="国网电费户·现住", owner="p-0001 林知", identifier="5101234567890", postal="某小区一期", where="本人现住的家", cost="按需购电", status="使用中，归本人缴", evidence=ev1("国网短信 95598 · 10-16「户号5101234567890」")),
        dict(base, id="A002", kind="电费户", name="国网电费户·旧居（房东的表）", owner="p-0003 丙丁", user="", payer="p-0003 丙丁", identifier="5101098765432", postal="某小区二期", where="旧居电表", cost="本人搬走后不缴", status="不归本人缴", evidence=ev1("本人回答 manual-20261020-3：「尾号 5432 是旧居、房东的，不归我缴」")),
        dict(base, id="A003", kind="银行卡", name="工商银行储蓄卡", owner="p-0001 林知", identifier="***1234", where="主要出款卡", cost="无", status="使用中", evidence=ev1("工商银行短信 95588 · 尾号1234卡10月16日08:30支出100元")),
        dict(base, id="A004", kind="订阅", name="某订阅", owner="p-0001 林知", user="p-0002 甲乙（本人发给她用）", payer="p-0004 戊己", identifier="（账号不记）", where="线上", cost="每月 69 元", renew="2026-11-08", renew_note="按月推算，10-08 开通", status="使用中", evidence=ev1("电脑线 10-08「已开通订阅」")),
    ]


def ev1(s):
    return [s]


def write_set(d, money=None, accts=None, reg=None):
    os.makedirs(d, exist_ok=True)
    for name, rows in (("money.jsonl", money if money is not None else money_rows()), ("accounts.jsonl", accts if accts is not None else account_rows()),
                       ("registry.jsonl", reg if reg is not None else registry_rows())):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return d


def run_money(*args, env=None):
    e = dict(os.environ)
    e.pop("SKEL_MONEY", None)
    e.pop("SKEL_MONEY_DIR", None)
    e.update(env or {})
    p = subprocess.run([sys.executable, "-m", "skel.money", *args], cwd=SCRIPTS, capture_output=True, text=True, env=e, timeout=60)
    return p.returncode, p.stdout + p.stderr


def errors_of(out):
    return [ln for ln in out.splitlines() if ln.startswith("ERROR")]


def warns_of(out):
    return [ln for ln in out.splitlines() if ln.startswith("WARN")]


# ---------------------------------------------------------------- 1 真表
def test_real_tables():
    mp, ap = M.table_paths()
    if mp is None:
        print("跳过 真表校验：没配知识库（paths.vault），没有作者那两张表")
        return
    reg = os.path.join(str(M.VAULT), "data", "people", "registry.jsonl")
    if not (os.path.exists(mp) and os.path.exists(ap) and os.path.exists(reg)):
        print(f"跳过 真表校验：{mp} / {ap} / 名册 有不在的（Windows 副本或还没上线）")
        return
    rc, out = run_money("--quiet")
    check("真表：对着真名册校验 ERROR 0、退出码 0", rc == 0 and "ERROR 0" in out and not errors_of(out), "\n".join(errors_of(out)[:5]))
    rc, out = run_money("--who", "本人", "--quiet")
    check("真表：--who 本人（p-0001）能认出、列出他的钱和账户", rc == 0 and "== p-0001" in out and re.search(r"M\d{8}-\d{2}", out) is not None and "账户 A" in out, out[:200])


# ---------------------------------------------------------------- 2 好数据
def test_good_set(tmp):
    d = write_set(os.path.join(tmp, "good"))
    rc, out = run_money("--dir", d, "--registry", os.path.join(d, "registry.jsonl"))
    check("好数据：ERROR 0、退出码 0", rc == 0 and "ERROR 0" in out, "\n".join(errors_of(out)))
    check("好数据：汇总里有按人、按事、续期日历", "按人" in out and "按事" in out and "2026-11-08" in out, out[-400:])
    check("好数据：转交链进出相等，没有 WARN", not [w for w in warns_of(out) if "转交进" in w], "\n".join(warns_of(out)))
    return d


# ---------------------------------------------------------------- 3 坏数据
def mutate(tmp, name, edit, want, kind="money", reg=None):
    """好数据上改坏一处（edit(money, accts)），跑校验，必须退出码 1 且 ERROR 里有 want。"""
    m, a = money_rows(), account_rows()
    edit(m, a)
    d = write_set(os.path.join(tmp, "bad-" + re.sub(r"\W", "", name)[:20] + str(abs(hash(name)) % 10000)), m, a, reg)
    rc, out = run_money("--dir", d, "--registry", os.path.join(d, "registry.jsonl"))
    errs = errors_of(out)
    check(f"坏数据被拦：{name}", rc == 1 and any(want in e for e in errs), f"rc={rc} want={want!r} errs={errs[:4]}")
    return out


def accepts(tmp, name, edit):
    """好数据上改一处（手机号、邮箱这类 2026-10-21 起可以明文的内容），跑校验，必须退出码 0、ERROR 0。"""
    m, a = money_rows(), account_rows()
    edit(m, a)
    d = write_set(os.path.join(tmp, "ok-" + re.sub(r"\W", "", name)[:20] + str(abs(hash(name)) % 10000)), m, a)
    rc, out = run_money("--dir", d, "--registry", os.path.join(d, "registry.jsonl"))
    errs = errors_of(out)
    check(f"手机号、邮箱不拦：{name}", rc == 0 and not errs, f"rc={rc} errs={errs[:4]}")


def test_bad_sets(tmp):
    accepts(tmp, "完整手机号写进 for", lambda m, a: m[2].update({"for": f"充话费，号码 {PHONE}"}))
    accepts(tmp, "86 开头的手机号（带空格和不带）", lambda m, a: m[2].update({"note": f"对方 {PHONE86}，另一个 86{PHONE_MOBILE}"}))
    accepts(tmp, "分段写的手机号（空格、短横）", lambda m, a: m[2].update({"note": f"对方 {PHONE_SPLIT}，{PHONE_SPLIT.replace(' ', '-')}"}))
    accepts(tmp, "邮箱写进账户 identifier 和钱表 for", lambda m, a: (a[3].update({"identifier": EMAIL}), m[2].update({"for": f"发到 {EMAIL}"})))
    accepts(tmp, "纯数字的 QQ 邮箱、手机号@163.com 邮箱", lambda m, a: a[3].update({"note": f"{EMAIL_QQ} 和 {EMAIL_PHONE}"}))
    accepts(tmp, "话费账户 identifier 写完整 11 位手机号", lambda m, a: a.append(dict(a[0], id="A005", kind="话费账户", name="话费", identifier=PHONE_MOBILE, postal="")))
    accepts(tmp, "话费账户 identifier 写掩码（老写法照旧过）", lambda m, a: a.append(dict(a[0], id="A005", kind="话费账户", name="话费", identifier="182****5678", postal="")))
    mutate(tmp, "身份证号（18 位）写进 note", lambda m, a: m[2].update({"note": f"身份证 {IDNO}"}), "18 位连续数字")
    mutate(tmp, "手机号旁边带着 12 位数字", lambda m, a: m[2].update({"note": f"{PHONE} 单号 {PHONE}9"}), "12 位连续数字")
    mutate(tmp, "手机号和卡号全号写在同一处", lambda m, a: m[2].update({"note": f"{PHONE} 卡 {CARD}"}), "19 位连续数字")
    mutate(tmp, "邮箱旁边的密码字样", lambda m, a: m[2].update({"note": f"邮箱 {EMAIL} 密码是 abc"}), "密码")
    mutate(tmp, "邮箱里夹着 sk- 令牌", lambda m, a: m[2].update({"note": "sk-abcdefghijklmnop@example.com"}), "密钥")
    mutate(tmp, "银行卡全号（连续 19 位）写进账户 note", lambda m, a: a[2].update({"note": f"卡号 {CARD}"}), "19 位连续数字")
    mutate(tmp, "银行卡全号（分段）写进账户 note", lambda m, a: a[2].update({"note": f"卡号 {CARD_SPLIT}"}), "银行卡全号")
    mutate(tmp, "银行卡全号（3-4-4-4 分段，头一组像手机号）写进账户 note", lambda m, a: a[2].update({"note": "卡号 " + " ".join(["138", "1234", "5678", "9012"])}), "银行卡全号")
    mutate(tmp, "银行卡 identifier 不是 ***尾号", lambda m, a: a[2].update({"identifier": "1234"}), "***NNNN")
    mutate(tmp, "id 重复（钱）", lambda m, a: m[3].update({"id": "M20261016-01", "date": "2026-10-16"}), "id 重复")
    mutate(tmp, "id 重复（账户）", lambda m, a: a[3].update({"id": "A001"}), "id 重复")
    mutate(tmp, "金额是字符串", lambda m, a: m[2].update({"amount": "100"}), "amount 必须是正数")
    mutate(tmp, "金额是负数", lambda m, a: m[2].update({"amount": -5}), "amount 必须是正数")
    mutate(tmp, "金额为 null 又没写原因", lambda m, a: m[2].update({"amount": None}), "amount 为 null")
    mutate(tmp, "related 不互指", lambda m, a: m[1].update({"related": []}), "没有指回")
    mutate(tmp, "related 指向不存在的编号", lambda m, a: m[2].update({"related": ["M20261099-01"]}), "不存在")
    mutate(tmp, "from 是名册里没有的人", lambda m, a: m[0].update({"from": "p-0099 路人"}), "不在名册里")
    mutate(tmp, "from 编号和名字对不上", lambda m, a: m[0].update({"from": "p-0003 乙丙丁"}), "对不上")
    mutate(tmp, "from 没有格式（只有名字）", lambda m, a: m[0].update({"from": "丙丁"}), "格式应为")
    mutate(tmp, "密码字样", lambda m, a: m[2].update({"note": "登录密码是 abc"}), "密码")
    mutate(tmp, "验证码字样", lambda m, a: m[2].update({"note": "验证码 123456"}), "验证码")
    mutate(tmp, "长随机串（疑似密钥）", lambda m, a: a[3].update({"note": "key AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"}), "长随机串")
    mutate(tmp, "sk- 令牌", lambda m, a: a[3].update({"note": "sk-abcdefghijklmnop"}), "密钥")
    mutate(tmp, "授权链接", lambda m, a: a[3].update({"note": "https://x.com/oauth/authorize?code_challenge=abc"}), "授权链接")
    mutate(tmp, "电费户号不是 13 位", lambda m, a: a[0].update({"identifier": "51012345"}), "13 位户号")
    mutate(tmp, "电费户没写 postal", lambda m, a: a[0].update({"postal": ""}), "postal")
    mutate(tmp, "账户用了 address 字段", lambda m, a: a[0].update({"address": "某处"}), "address")
    mutate(tmp, "缺必填字段（status）", lambda m, a: m[2].pop("status"), "缺字段 status")
    mutate(tmp, "evidence 为空", lambda m, a: m[2].update({"evidence": []}), "evidence")
    mutate(tmp, "日期早于范围起点", lambda m, a: m[2].update({"date": "2026-09-01", "id": "M20260901-01"}), "早于范围")
    mutate(tmp, "id 日期和 date 不一致", lambda m, a: m[2].update({"id": "M20261020-01"}), "id 里的日期和 date 不一致")
    mutate(tmp, "枚举字段取值不对（status）", lambda m, a: m[2].update({"status": "付完了"}), "status")
    mutate(tmp, "同时刻同金额同双方重复记录", lambda m, a: m.append(dict(m[2], id="M20261016-02", related=[])), "重复记录")
    mutate(tmp, "evidence 里的卡尾号账户表里没有", lambda m, a: m[2].update({"evidence": ["工商银行短信 95588 · 尾号9999卡10月16日08:30支出100元"]}), "卡尾号 9999")
    mutate(tmp, "话费账户 identifier 既不是掩码也不是 11 位手机号", lambda m, a: a.append(dict(a[0], id="A005", kind="话费账户", name="话费", identifier="1821234", postal="")), "掩码")
    # 好数据上只有 WARN 的情况：转交进出不平
    m, a = money_rows(), account_rows()
    m[1]["amount"] = 6900.0
    d = write_set(os.path.join(tmp, "warn-transfer"), m, a)
    rc, out = run_money("--dir", d, "--registry", os.path.join(d, "registry.jsonl"))
    check("转交进出不平：给 WARN（不是 ERROR）", rc == 0 and any("转交进" in w for w in warns_of(out)), out[-300:])
    # 户号放行只放电费户自己的：把别的 13 位数字写进 note 要拦
    mutate(tmp, "电费户号以外的 13 位数字", lambda m, a: a[2].update({"note": "订单 1234567890123"}), "13 位连续数字")
    # 表文件本身：坏行、缺文件
    d = write_set(os.path.join(tmp, "broken-json"))
    with open(os.path.join(d, "money.jsonl"), "a", encoding="utf-8") as f:
        f.write("{这不是 json\n")
    rc, out = run_money("--dir", d, "--registry", os.path.join(d, "registry.jsonl"))
    check("表里有一行不是合法 JSON：ERROR（指出第几行）", rc == 1 and any("不是合法 JSON" in e for e in errors_of(out)), out[-200:])
    rc, out = run_money("--dir", os.path.join(tmp, "不存在的目录"), "--registry", os.path.join(d, "registry.jsonl"))
    check("表文件不存在：ERROR、退出码 1，不吐栈", rc == 1 and "文件不存在" in out and "Traceback" not in out, out[-200:])


# ---------------------------------------------------------------- 4 --who / --account / --owe
def test_queries(good):
    reg = os.path.join(good, "registry.jsonl")
    rc, out = run_money("--dir", good, "--registry", reg, "--who", "甲乙")
    check("--who 甲乙：列出他的钱（M20261015-02，7,900 不对，是 7,000.00）和他是使用者的账户 A004", rc == 0 and "== p-0002 甲乙 ==" in out and "M20261015-02" in out and "7,000.00 CNY" in out and "A004" in out and "使用" in out, out[:600])
    rc, out = run_money("--dir", good, "--registry", reg, "--who", "p-0002")
    check("--who p-0002（按编号）同样查得到", "M20261015-02" in out, out[:300])
    rc, out = run_money("--dir", good, "--registry", reg, "--who", "小甲")
    check("--who 小甲（别名）查得到", "M20261015-02" in out)
    rc, out = run_money("--dir", good, "--registry", reg, "--who", "假一")
    check("--who 假一（语音错字）查得到", "M20261015-02" in out)
    rc, out = run_money("--dir", good, "--registry", reg, "--who", "没有这个人")
    check("--who 认不出的人：说清楚「名册里认不出」", "名册里认不出" in out and "M2026" not in out.split("== 校验结果")[0])
    rc, out = run_money("--dir", good, "--registry", reg, "--account", "5432")
    head = out.split("== 校验结果")[0]
    check("--account 5432（户号尾号）：答出是旧居、房东丙丁的、不归本人缴，不会带出 A001", "A002" in head and "旧居" in head and "不归本人缴" in head and "A001" not in head, head[:500])
    rc, out = run_money("--dir", good, "--registry", reg, "--account", "1234")
    head = out.split("== 校验结果")[0]
    check("--account 1234（卡尾号）：找到 A003 银行卡", "A003" in head and "***1234" in head and "A002" not in head, head[:300])
    rc, out = run_money("--dir", good, "--registry", reg, "--account", "查无此户")
    check("--account 没有的词：说清楚", "账户里没有含「查无此户」的" in out)
    rc, out = run_money("--dir", good, "--registry", reg, "--owe")
    head = out.split("== 校验结果")[0]
    check("--owe：只列 待付 / 未定 / 约定（M20261017-01），不列已付的", "M20261017-01" in head and "M20261015-01" not in head and "M20261016-01" not in head, head)


# ---------------------------------------------------------------- 5 接口
def test_api(tmp):
    d = write_set(os.path.join(tmp, "api"))
    old = {k: os.environ.get(k) for k in (M.ENV_OFF, M.ENV_DIR)}
    try:
        os.environ.pop(M.ENV_OFF, None)
        os.environ[M.ENV_DIR] = d
        t = M.read_tables()
        check("read_tables：SKEL_MONEY_DIR 指到临时目录，读到 4 条钱、4 个账户", t is not None and len(t[0]) == 4 and len(t[1]) == 4, str(t and (len(t[0]), len(t[1]))))
        for off in ("off", "OFF", "0", "none", "no", "false"):
            os.environ[M.ENV_OFF] = off
            if M.read_tables() is not None or M.enabled():
                check(f"SKEL_MONEY={off} 关掉", False)
                break
        else:
            check("SKEL_MONEY=off / OFF / 0 / none / no / false 都是关：enabled() 假、read_tables() 是 None", True)
        os.environ.pop(M.ENV_OFF, None)
        os.environ[M.ENV_OFF] = "on"
        check("SKEL_MONEY=on 不关", M.enabled() and M.read_tables() is not None)
        os.environ.pop(M.ENV_OFF, None)
        # 坏行、缺文件
        d2 = write_set(os.path.join(tmp, "api-broken"))
        with open(os.path.join(d2, "money.jsonl"), "a", encoding="utf-8") as f:
            f.write("{坏行\n[1, 2]\n{\"no_id\": 1}\n\n")
        os.environ[M.ENV_DIR] = d2
        t = M.read_tables()
        check("坏行（不是 JSON、不是对象、没有 id）安静跳过，好行照读", t is not None and len(t[0]) == 4, str(t and len(t[0])))
        os.remove(os.path.join(d2, "accounts.jsonl"))
        t = M.read_tables()
        check("账户表不在：钱表照读，账户是空列表", t is not None and len(t[0]) == 4 and t[1] == [])
        os.remove(os.path.join(d2, "money.jsonl"))
        check("两张表都不在：read_tables 是 None", M.read_tables() is None)
        with open(os.path.join(d2, "money.jsonl"), "wb") as f:
            f.write(b"\xff\xfe\x00bad")
        check("表文件不是 UTF-8：当没有，不抛", M.read_tables() is None)
        os.environ[M.ENV_DIR] = os.path.join(tmp, "不存在")
        check("目录不在：None，不抛", M.read_tables() is None)
        os.environ[M.ENV_DIR] = d
        money, accts = M.read_tables()

        s = M.select(money, accts, pid="p-0002")
        check("select 按人：钱是 from/to 是他的，账户是 owner/user/payer 是他的（A004 他是使用者）",
              [x[0]["id"] for x in s["money"]] == ["M20261015-02"] and [x[0]["id"] for x in s["accounts"]] == ["A004"] and s["accounts"][0][1] == ["使用"], str(s))
        s = M.select(money, accts, pid="p-0001")
        check("select 按人（本人）：钱 4 条按时间新→旧，账户 A001、A003、A004（户主）", [x[0]["id"] for x in s["money"]] == ["M20261017-01", "M20261016-01", "M20261015-02", "M20261015-01"]
              and [x[0]["id"] for x in s["accounts"]] == ["A001", "A003", "A004"], str([x[0]["id"] for x in s["money"]]))
        s = M.select(money, accts, pid="p-9999")
        check("select 按人：没有这个人的行 → 都空", s["money"] == [] and s["accounts"] == [])
        s = M.select(money, accts, terms=["5432"])
        check("select 按词 5432：只命中 A002（户号尾号），钱表没有", [x[0]["id"] for x in s["accounts"]] == ["A002"] and s["money"] == [])
        s = M.select(money, accts, terms=["5101234567890"])
        check("select 按词（整个户号）：钱 M20261016-01 和账户 A001 都命中", [x[0]["id"] for x in s["money"]] == ["M20261016-01"] and [x[0]["id"] for x in s["accounts"]] == ["A001"])
        for w in ("7000", "7,000", "7000.00", "7000.0"):
            s = M.select(money, accts, terms=[w])
            check(f"select 按词 {w}（金额的写法）：命中两条 7000 的转交", sorted(x[0]["id"] for x in s["money"]) == ["M20261015-01", "M20261015-02"], str([x[0]["id"] for x in s["money"]]))
        s = M.select(money, accts, terms=["教育认证"])
        check("select 按词：只在 for 里有 → 命中那一条（字符串字段都搜，含证据）", [x[0]["id"] for x in s["money"]] == ["M20261015-02"])
        s = M.select(money, accts, terms=["微信转账消息"])
        check("select 按词：只在证据里有 → 命中", len(s["money"]) == 2)
        s = M.select(money, accts, terms=["出资", "认证"])
        check("select 多个词：出资只在 -01、认证只在 -02 → 都不是同一行，但同一件事（代买电脑）的几行里都有：两条都命中，标 qlevel=2",
              sorted(x[0]["id"] for x in s["money"]) == ["M20261015-01", "M20261015-02"] and {x[1] for x in s["money"]} == {2}, str([(x[0]["id"], x[1]) for x in s["money"]]))
        s = M.select(money, accts, terms=["丙丁", "教育认证"])
        check("select 多个词：-02 一行里就有两个词（qlevel=0，排前面），-01 只有一个词、靠同一件事 → qlevel=2",
              [(x[0]["id"], x[1]) for x in s["money"]] == [("M20261015-02", 0), ("M20261015-01", 2)], str([(x[0]["id"], x[1]) for x in s["money"]]))
        s = M.select(money, accts, terms=["教育认证", "电费"])
        check("select 多个词：两个词分别在不同事件的行里 → 不命中（同一件事才行）", s["money"] == [])
        s = M.select(money, accts, terms=["丙丁", "不存在的词"])
        check("select 多个词：有一个词哪都没有 → 不命中", s["money"] == [] and s["accounts"] == [])
        s = M.select(money, accts, terms=["丙丁", "房东"])
        check("select 多个词（账户）：必须同一行，A002 有（owner 丙丁 + 房东）", [x[0]["id"] for x in s["accounts"]] == ["A002"] and s["money"] == [])
        s = M.select(money, accts, open_only=True)
        check("select 没办完：钱只有 待付/未定/约定（M20261017-01），账户只有有续期日的（A004），按续期日排", [x[0]["id"] for x in s["money"]] == ["M20261017-01"] and [x[0]["id"] for x in s["accounts"]] == ["A004"])
        s = M.select(money, accts, pid="p-0003", open_only=True)
        check("select 某人 + 没办完：丙丁没有没办完的 → 空", s["money"] == [] and s["accounts"] == [])
        s = M.select(money, accts, on="2026-10-16")
        check("select 某一天：只要那天的钱；账户不列", [x[0]["id"] for x in s["money"]] == ["M20261016-01"] and s["accounts"] == [])
        s = M.select(money, accts, since="2026-10-17")
        check("select 天数窗口：已办完的早于窗口的不列并计数（hidden_old=3），没办完的永远列", [x[0]["id"] for x in s["money"]] == ["M20261017-01"] and s["hidden_old"] == 3, str(s["hidden_old"]))
        s = M.select(money, accts, since="2026-10-16")
        check("select 天数窗口边界：起点当天的算", sorted(x[0]["id"] for x in s["money"]) == ["M20261016-01", "M20261017-01"] and s["hidden_old"] == 2)

        # 一行文字
        by = {x["id"]: x for x in money}
        ln = M.money_line(by["M20261015-02"])
        check("money_line：编号｜日期时间｜我→甲乙｜方向 金额｜状态｜为了｜关联", ln.startswith("M20261015-02｜2026-10-15 10:05｜我→甲乙｜转交 7,000 元｜已付｜为了：转给甲乙") and "关联 M20261015-01" in ln and "把握" not in ln, ln)
        ln = M.money_line(by["M20261017-01"])
        check("money_line：约定+待付、每月、把握中", "｜付出 300 元（每月）｜待付·约定｜" in ln and ln.endswith("把握中"), ln)
        ln = M.money_line(by["M20261016-01"])
        check("money_line：对方是 org: 去掉前缀；13 位户号放行", "我→国网四川电力" in ln and "5101234567890" in ln, ln)
        check("money_line：金额不详 / 美元 / 小数", "金额不详" in M.money_line(dict(by["M20261016-01"], amount=None)) and "6 美元" in M.money_line(dict(by["M20261016-01"], amount=6.0, currency="USD"))
              and "69.71 元" in M.money_line(dict(by["M20261016-01"], amount=69.71)))
        long_for = "买" + "很长的用途说明，" * 20 + "结束"
        ln = M.money_line(dict(by["M20261016-01"], **{"for": long_for}))
        check("money_line：「为了」太长按逗号截并加…，一行不会很长", "…" in ln and len(ln) < 200 and ln.count("（") == ln.count("）"), str(len(ln)))
        ln = M.money_line(dict(by["M20261016-01"], **{"for": long_for}), full=True)
        check("money_line full=True（人物页档案块）：「为了」整段不截、不加…", long_for.strip() in ln and "…" not in ln, str(len(ln)))
        ln = M.money_line(dict(by["M20261016-01"], **{"for": long_for + " 卡 " + CARD}), full=True)
        check("money_line full=True 照样遮卡号", CARD not in ln, ln[-40:])
        ln = M.money_line(dict(by["M20261016-01"], **{"for": "用途（括号里的说明很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长）"}))
        check("money_line：截断时括号不留半截", ln.count("（") == ln.count("）"), ln)
        ln = M.money_line(dict(by["M20261016-01"], **{"for": f"手机号 {PHONE} 卡 {CARD} 户号 5101234567890"}))
        check("safe：行里的 11 位手机号原样（本人 2026-10-21）、19 位卡号、18 位身份证号遮成 前3位****后4位；510 开头 13 位户号放行",
              PHONE in ln and "138****5678" not in ln and "622****0123" in ln and CARD not in ln and "510****1234" in M.safe(IDNO) and IDNO not in M.safe(IDNO) and "5101234567890" in ln, ln)
        check("safe：86 开头的 13 位手机号原样；12 位数字照遮", M.safe("86" + PHONE) == "86" + PHONE and M.safe("1" + PHONE) == "113****5678" and M.safe("手机 " + PHONE_MOBILE + "。") == "手机 " + PHONE_MOBILE + "。", (M.safe("86" + PHONE), M.safe("1" + PHONE)))
        ln = M.money_line(dict(by["M20261016-01"], **{"for": "非国网的 13 位数字 1234567890123 要遮"}))
        check("safe：不是 510 开头的 13 位数字照遮", "123****0123" in ln and "1234567890123" not in ln, ln)
        ln = M.money_line(dict(by["M20261016-01"], **{"for": "前面一大段说明文字凑够长度，凑够长度，凑够长度，凑够长度，凑够长度，凑够长度，凑够长度，" + PHONE, "to": "p-0002 甲乙"}))
        check("safe：手机号不遮，截断时整串留着（不会被截成半个号码）或整串不在", (PHONE in ln) or re.search(r"\d{6,}", ln) is None, ln)
        ln = M.money_line(dict(by["M20261016-01"], **{"for": "前面一大段说明文字凑够长度，凑够长度，凑够长度，凑够长度，凑够长度，凑够长度，凑够长度，" + CARD, "to": "p-0002 甲乙"}))
        check("safe：先遮后截——截断位置落在卡号中间也不会漏出十位以下的数字串", re.search(r"\d{10,}", ln) is None, ln)
        ab = {x["id"]: x for x in accts}
        ln = M.account_line(ab["A002"], ["户主", "出钱"])
        check("account_line：户主=出钱合成一段、户号明文、状态", "A002｜电费户｜国网电费户·旧居（房东的表）｜户主/出钱 丙丁｜标识 5101098765432｜状态：不归本人缴" in ln, ln)
        ln = M.account_line(ab["A004"])
        check("account_line：户主、使用、出钱是不同的人就分开写；续期日带说明", "户主 我｜使用 甲乙（本人发给她用）｜出钱 戊己" in ln and "续期 2026-11-08（按月推算，10-08 开通）" in ln, ln)
        ln = M.account_line(ab["A003"])
        check("account_line：银行卡只有尾号", "标识 ***1234" in ln and "户主/使用/出钱 我" in ln, ln)
        b = M.money_brief(by["M20261015-02"], 2)
        check("money_brief：JSON 字典有主要字段和 line，不带证据（evidence）", b["id"] == "M20261015-02" and b["amount"] == 7000.0 and b["from"] == "p-0001 林知" and b["line"].startswith("M20261015-02｜") and "evidence" not in b and b["qlevel"] == 2)
        b = M.account_brief(ab["A004"], ["使用"])
        check("account_brief：有 roles 和 line，不带证据", b["roles"] == ["使用"] and b["renew"] == "2026-11-08" and "evidence" not in b and b["line"].startswith("A004｜"))
        check("who_name：p-0001 → 我；「p-0003 丙丁」→ 丙丁；org:/unknown: 去前缀；空 → —", M.who_name("p-0001 林知") == "我" and M.who_name("p-0003 丙丁") == "丙丁" and M.who_name("org:国网四川电力") == "国网四川电力"
              and M.who_name("unknown:网上商户（短信未写）") == "网上商户（短信未写）" and M.who_name("") == "—" and M.who_name(None) == "—" and M.who_name("p-0007") == "p-0007")
        check("pid_of：p-0001、p-12345 认；p-001、org:xx、空、非字符串 → 空", M.pid_of("p-0001 林知") == "p-0001" and M.pid_of("p-12345 x") == "p-12345" and M.pid_of("p-001 x") == "" and M.pid_of("org:x") == "" and M.pid_of(None) == "")
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    # import 不读文件：在一个读文件就会抛的环境里 import
    p = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", "import builtins,sys\nreal=builtins.open\ndef bad(*a,**k):\n    raise RuntimeError('import 时不许读文件')\nbuiltins.open=bad\nsys.path.insert(0,sys.argv[1])\nfrom skel import money\nprint('ok')", SCRIPTS],
                       capture_output=True, text=True, timeout=30)
    check("import skel.money 不读任何文件（没有副作用）", p.returncode == 0 and "ok" in p.stdout, p.stderr[-200:])


def main():
    tmp = tempfile.mkdtemp(prefix="money-test-")
    try:
        print("== 1 真表")
        test_real_tables()
        print("\n== 2 好数据")
        good = test_good_set(tmp)
        print("\n== 3 坏数据")
        test_bad_sets(tmp)
        print("\n== 4 查询")
        test_queries(good)
        print("\n== 5 接口")
        test_api(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n全部通过" if not FAILED else f"\n有 {len(FAILED)} 项失败：{FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
