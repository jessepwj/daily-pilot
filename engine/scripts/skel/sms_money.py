#!/usr/bin/env python3
"""sms_money：钱表每晚自动补上新的转账（记忆层改造第 8 步「钱表自动写」，2026-10-20；开关 skel/features.json 的 money_write，缺省关）。

缺省关、需要先准备：配知识库（paths.vault），在 <知识库>/data/accounts/accounts.jsonl 里登记自己的银行卡（尾号）、电费户、话费账户，名册里有本人（p-0001）；
再把 skel/features.json 的 money_write 改成 true（临时试一次用 --features money_write）。没配知识库、没有这些表时本脚本说明原因、退出码 2，整理不受影响。

正本是 <知识库>/data/money/money.jsonl（skel/money.py 校验和查询）。种子是人工做的；这个脚本让它以后不再靠人工种子：
夜里整天那次整理在写回之后跑一次，把当天手机里的银行、国网、运营商短信，和微信里 kind=transfer 的转账消息，解析成候选行，
去掉表里已有的，合成（同一笔既有银行短信又有微信转账消息就并成一行，证据合并），校验，追加写进表。

用法（在 scripts 下）：
    python3 skel/sms_money.py --day 2026-10-19                  # 只算不写：打印候选、重复、跳过、问题（默认就是这个）
    python3 skel/sms_money.py --day 2026-10-19 --back 1         # 连前一天一起看（第二次机会：前一天只补「银行短信写着微信转账、当时因微信原料没交到而等着」的那种）
    python3 skel/sms_money.py --day 2026-10-19 --write          # 真写（要 features.json 的 money_write 开着，不开就当 dry-run）
    python3 skel/sms_money.py --day … --write --llm             # 用途再让 haiku 补一遍（要出处原话；也可由 features 的 money_llm 打开）
退出码：0 正常（没有要写的、开关关着也算）；1 出错；2 前提不满足（数据目录不在、没配知识库）；3 有问题挡住了写入（校验有 ERROR、表本身有 ERROR、别的会话在改表……），run_understand 看到 3 会发一条提醒。

两层
  确定性层（脚本）  id、日期、时间、金额、方向、对方、状态、证据全是脚本填的，模型碰不到：
      短信   工行 95588（尾号1234卡…支出/收入(商户)N元）、中行 95566（账户5678…支取/收入）、国网 95598（成功购电/缴费 N 元，户号对账户表）、移动 10086（本机充值）、
             电信 10001（交费成功）、其他签名的「充值/缴费/支付成功 N 元」。验证码类直接丢；余额提醒、账单、停机提醒、零钱提现这类不是一笔钱，跳过并记一笔；认不出又像账务的进「没认出来」。
      微信   私聊里 kind=transfer：发起转账 + 对方（或本人）已收款 → 已付；只有发起 → 未定；退还/过期 → 已退；发起的人是本人 = 付出，是对方 = 收入。群聊、和自己的会话不管。
             时刻取发起那一刻；前一天晚上发起、今天才收款的，会到前一天的原料里找发起。
      合成   银行短信写着「微信转账」、同金额、时刻差 ≤ 5 分钟、本人付出的那笔微信转账 → 并成一行（证据两边都留）。
      转交   同一天里先有一笔 A→本人、30 分钟内有一笔本人→B，金额相等 → 两行都记「转交」，event 相同、互相 related（种子里 7900、1000 那两串的写法）。
      去重   和表里已有的转账行比：同日、同金额、同方向（本人出/进）、时刻差 ≤ 5 分钟、对方不冲突 → 当作已有，不再写（约定行不参与）。重跑同一天不会多写。
      id     M日期-两位序号，接着表里这一天已有的最大序号往后排；同一天新行按时刻排。
      卡     尾号必须在 accounts 里有这张卡（不是本人的卡、表里没有的卡：不写，报问题）；国网户号对 accounts 的电费户，不在表里的户号遮成 510…NNNN。
  用途（for）  先脚本：国网户号 → 账户名；移动「本机」→ 话费账户；商户名对上账户表（阿里云 → A015 …）；微信转账备注；当天整理（05b_综合.json 的决定、主线步骤、其他）里
             提到同样金额、又对得上人或时刻的那一条。都找不到：for 写「不详」，confidence 写「低」（低把握不计入 money.py 的合计，等本人回答或之后补）。
             可选 haiku（--llm）：只补 for 和 event，必须带出处原话（原话要在给它的材料里逐字找得到），没有出处就不写；金额、方向、对方、状态模型改不了。
  写入   写之前把「现有表 + 新行」按 money.py 同一套校验（字段、枚举、related、卡尾号、敏感值扫描）；有 ERROR 的新行（连同它关联的行）不写并报问题，表本身已有 ERROR 就一行都不写；
         追加写：现有文件字节原样保留（新行接在末尾），临时文件 + os.replace，写前再读一遍确认没被别人改过，写后回读核对；设了 SKEL_MONEY_READONLY=1 就只算不写。
  报告   <时间线>/写回/钱/<日>.md（写了什么、重复、跳过、问题、建议人工改的状态）；--dry-run 不写报告。

不动已有行：状态变化（前一天发起的转账今天才收款）只在报告里建议「M… 可改为已付」，不改旧行；related 只在本批新行之间建（旧行没法指回）。
环境变量（只给测试和重放用）：SKEL_MONEY_LINE_ROOT（个人记录根，默认 <数据目录>/个人记录）、SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT（同整理骨架）、SKEL_MONEY_DIR（表所在目录，同 money.py）、
SKEL_MONEY_LOCK（锁文件，默认放在状态目录 paths.state_dir 里）、SKEL_MONEY_READONLY=1（只算不写）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import sys
import tempfile
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
from portable import fcntl  # noqa: E402  跨平台：Windows 上用 msvcrt 实现同样的 flock
from skel import features  # noqa: E402
from skel import money as M  # noqa: E402
from skel import registry as R  # noqa: E402

CST = dt.timezone(dt.timedelta(hours=8))
ME_ID = M.ME                                  # p-0001
MATCH_MIN = 5                                 # 同一笔：时刻差不超过这么多分钟
PASS_SEC = 30 * 60                            # 转交：先进后出，相隔不超过这么久
KEY_ORDER = ["currency", "kind", "related", "confidence", "tag", "note", "id", "date", "time", "amount", "direction", "from", "to",
             "for", "status", "event", "evidence", "source"]
UNKNOWN_FOR_CONF = "低"                       # 用途找不到（for 写「不详」）时的把握：本人 10-20 定「低」，低把握不计入 money.py 的合计
CODE_RE = re.compile(r"验证码|校验码|动态码|动态密码|确认码|verification code|登录验证|安全码", re.I)
PROMO_RE = re.compile(r"退订|回T|TD|拒收|优惠|立减|红包|限时|折扣|抢购|福利|领券|手机报")
NON_PAY_RE = re.compile(r"余额为|余额不足|请及时缴费|请及时充值|账单|应付|欠费|停机|复机|到期|优惠券|额度|套餐|流量|提醒您|调整")
FIN_ADDR_RE = re.compile(r"^(?:95\d{3,4}|96\d{3,4}|10[01]\d{2}|100\d{3,4})$")
BANKS = {"95588": ("工商银行", "工行"), "95566": ("中国银行", "中行")}
INTERNAL_RE = re.compile(r"零钱提现|提现财付通|零钱通|余额宝|理财|同名|本人账户|自转")
CONF_RANK = {"低": 0, "中": 1, "高": 2}


# ------------------------------------------------------------------ 路径和环境
def line_root():
    """个人记录根（手机、微信、时间线都在它下面）：<数据目录>/个人记录；SKEL_MONEY_LINE_ROOT 只给测试和重放用。"""
    return os.environ.get("SKEL_MONEY_LINE_ROOT") or os.path.join(prconfig.path("paths.data_root"), prconfig.get("paths.base_dir_name"))


def tl_root():
    return os.environ.get("SKEL_TL_ROOT") or (os.path.join(line_root(), "时间线") if os.environ.get("SKEL_MONEY_LINE_ROOT") else prconfig.path("paths.tl_root"))


def understand_root():
    return os.environ.get("SKEL_UNDERSTAND_ROOT") or os.path.join(tl_root(), "理解")


def lock_path():
    return os.environ.get("SKEL_MONEY_LOCK") or os.path.join(prconfig.path("paths.state_dir"), "money_write.lock")


def report_dir():
    return os.path.join(tl_root(), "写回", "钱")


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ------------------------------------------------------------------ 小工具
def local(ts):
    return dt.datetime.fromtimestamp(float(ts), CST)


def hm(d):
    return d.strftime("%H:%M")


def day_of(d):
    return d.strftime("%Y-%m-%d")


def amt(s):
    return round(float(str(s).replace(",", "").replace("，", "")), 2)


def fmt_amt(a):
    return f"{a:,.2f}".rstrip("0").rstrip(".") if a is not None else "金额不详"


def cents(a):
    return int(round(float(a) * 100))


def rank(c):
    return CONF_RANK.get(c, 0)


def min_conf(*cs):
    cs = [c for c in cs if c]
    return min(cs, key=rank) if cs else "低"


RE_URL = re.compile(r"https?://\S+|(?<![\w.@])(?:[A-Za-z0-9-]+\.)+(?:com|cn|top|net|org|cc|io|co|me)(?:/\S*)?", re.I)


def clean(s, keep_digits=frozenset()):
    """写进表里的任何自由文字（短信原文、聊天名、整理的句子、模型的话）先过这一遍：压空白、链接、密码字样、令牌、长数字（卡号、身份证号）都遮掉；
    13 位国网户号只在账户表里有时放行（keep_digits）。手机号、邮箱不遮（本人 2026-10-21）。遮完仍会过 money.py 的敏感值扫描，这里是第一道。"""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    held = []                                   # 邮箱先摘出去（免得域名被当成链接、前半截的纯数字被当成长数字），最后放回；邮箱里夹着密码字样、令牌的照遮
    s = M.RE_EMAIL.sub(lambda m: held.append(M.RE_SK.sub("〔令牌〕", M.RE_SECRET_WORDS.sub("※", m.group(0)))) or f"\x00{len(held) - 1}\x00", s)
    s = RE_URL.sub("〔链接〕", s)
    s = M.RE_CARD_SPLIT.sub("〔号码〕", s)
    s = M.RE_SK.sub("〔令牌〕", s)
    s = M.RE_SECRET_ASSIGN.sub("〔令牌〕", s)
    s = M.RE_AUTH_URL.sub("〔链接〕", s)
    s = M.RE_SECRET_WORDS.sub("※", s)
    s = re.sub(r"\d{11,}", lambda m: m.group(0) if (m.group(0) in keep_digits or M.RE_PHONE_RUN.fullmatch(m.group(0))) else m.group(0)[:3] + "…" + m.group(0)[-4:], s)
    s = M.RE_LONG_TOKEN.sub(lambda m: m.group(0) if M.LONG_TOKEN_OK.match(m.group(0)) else "〔长串〕", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], s)


def phone_key(s):
    """手机号的比较键「前 3 位+后 4 位」：短信里的 138****8000 和账户表里的 138****8000 或完整 13800138000 是同一个号（2026-10-21 起账户表可以写完整手机号）。认不出是手机号返回 None。"""
    m = re.fullmatch(r"(?:\+?86)?(1[3-9]\d)[\d*]{4}(\d{4})", str(s or "").strip())
    return m.group(1) + m.group(2) if m else None


def same_phone(a, b):
    """两个号码写法不同但是同一个手机号（掩码和完整号互认）；任何一边认不出就退回字面相等。"""
    ka, kb = phone_key(a), phone_key(b)
    return ka == kb if ka and kb else a == b


def trunc(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


# ------------------------------------------------------------------ 读原料（全部只读）
def read_sms(day):
    """当天手机短信 [{t, dir, addr, body}]；多台手机、重复的合一。没有这天的文件 → 空表。"""
    out, seen = [], set()
    for p in sorted(glob.glob(os.path.join(line_root(), "手机", "*", "extra", "raw", f"{day}.json"))):
        d = load_json(p, {}) or {}
        for s in d.get("sms") or []:
            if not isinstance(s, dict) or not s.get("body"):
                continue
            k = (s.get("t"), s.get("addr"), s.get("body"))
            if k not in seen:
                seen.add(k)
                out.append(s)
    return out


def read_chats(day):
    """当天微信会话 [{name, username, type, messages[]}]；这天没有原料目录 → None（和「有目录、没转账」区分开）。"""
    d = os.path.join(line_root(), "微信", "原料", day, "chats")
    if not os.path.isdir(d):
        return None
    out = []
    for p in sorted(glob.glob(os.path.join(d, "*.json"))):
        c = load_json(p)
        if isinstance(c, dict) and isinstance(c.get("messages"), list):
            out.append(c)
    return out


def read_understand(day):
    return load_json(os.path.join(understand_root(), day, "05b_综合.json"), None)


# ------------------------------------------------------------------ 账户表
class Accounts:
    def __init__(self, rows):
        self.rows = [a for a in rows if isinstance(a, dict)]
        self.digits = frozenset(a["identifier"] for a in self.rows if a.get("kind") == "电费户" and isinstance(a.get("identifier"), str))

    def card(self, tail):
        for a in self.rows:
            if a.get("kind") == "银行卡" and str(a.get("identifier", "")).endswith(str(tail)) and str(a.get("identifier", "")).startswith("***"):
                return a
        return None

    def electric(self, no):
        for a in self.rows:
            if a.get("kind") == "电费户" and a.get("identifier") == no:
                return a
        return None

    def phone(self, carrier):
        """话费账户里名字带运营商名的；多于一个就不猜。"""
        hit = [a for a in self.rows if a.get("kind") == "话费账户" and carrier in str(a.get("name", ""))]
        return hit[0] if len(hit) == 1 else None

    def merchant(self, merchant):
        """商户名对上账户表（云服务、订阅、中转站）：账户名去掉「账号/订阅/会员」和括号后的核心词，或括号里的词，出现在商户名里。恰好一个账户对上才认。"""
        m = str(merchant or "")
        if len(m) < 2:
            return None
        hit = []
        for a in self.rows:
            if a.get("kind") not in ("云服务", "订阅", "中转站"):
                continue
            name = str(a.get("name", ""))
            inner = re.findall(r"[（(]([^）)]+)[）)]", name)
            core = re.sub(r"[（(][^）)]*[）)]", "", name)
            core = re.sub(r"账号|订阅|会员|开放平台|Token Plan.*|\s+", "", core)
            toks = [t for t in [core] + [re.sub(r"\*", "", i) for i in inner] if len(t) >= 3]
            toks = [t for t in toks if not re.fullmatch(r"[\d\s]*(?:档|倍|x)?", t)]
            if any(t.lower() in m.lower() for t in toks):
                hit.append(a)
        return hit[0] if len(hit) == 1 else None


# ------------------------------------------------------------------ 短信解析
SMS_ICBC = re.compile(r"尾号(\d{4})卡(\d{1,2})月(\d{1,2})日(\d{1,2}):(\d{2})(支出|收入|转出|转入|存入|取现)[\(（](.*?)[\)）]\s*([\d,]+(?:\.\d+)?)元")
SMS_BOC = re.compile(r"账户(\d{4})，于(\d{1,2})月(\d{1,2})日(.{0,14}?)人民币\s*([\d,]+(?:\.\d+)?)元")
SMS_SGCC = re.compile(r"户号(\d{10,})\)?，您于(\d{1,2})月(\d{1,2})日(\d{1,2})[:：](\d{2})成功(?:购电|缴费|充值)\s*([\d,]+(?:\.\d+)?)元")
SMS_CMCC = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日(\d{1,2})时(\d{1,2})分[^。]*?为(本机|\d{3}[\d*]{4}\d{4})?\s*(?:充值|缴费|交费)\s*([\d,]+(?:\.\d+)?)元")
SMS_CTCC = re.compile(r"交费成功[^。]*?交费金额为\s*([\d,]+(?:\.\d+)?)元|交费已成功，?交费金额为\s*([\d,]+(?:\.\d+)?)元")
SMS_GENERIC = re.compile(r"(充值|缴费|交费|支付|付款|扣款|扣费|续费)(?:已)?成功[^\d]{0,30}?([\d,]+(?:\.\d+)?)\s*元|(?:成功)(?:充值|缴费|交费|支付|付款|续费)\s*([\d,]+(?:\.\d+)?)\s*元")
BOC_OUT = re.compile(r"支取|支出|转出|消费|扣款|取款|汇出")
BOC_IN = re.compile(r"收入|转入|存入|代发|入账|退款|汇入")
SIG_RE = re.compile(r"^\s*【([^】]{1,12})】|【([^】]{1,12})】\s*$")


def sms_signature(body):
    m = SIG_RE.search(body)
    return (m.group(1) or m.group(2)) if m else ""


def strip_sig(body):
    b = re.sub(r"\s*【[^】]{1,12}】\s*$", "", body).strip()
    return b.rstrip("。").strip()


def year_for(d_ts, month, day_):
    """短信正文里只有月日：年取离收到时刻最近的那个年份（元旦前后的短信）。"""
    y = d_ts.year
    best = None
    for yy in (y - 1, y, y + 1):
        try:
            c = dt.datetime(yy, month, day_, tzinfo=CST)
        except ValueError:
            continue
        if best is None or abs((c - d_ts).total_seconds()) < abs((best - d_ts).total_seconds()):
            best = c
    return best.year if best else y


def at(d_ts, month, day_, h=None, mi=None):
    y = year_for(d_ts, month, day_)
    if h is None:
        return dt.datetime(y, month, day_, d_ts.hour, d_ts.minute, d_ts.second, tzinfo=CST)
    return dt.datetime(y, month, day_, int(h), int(mi), 0, tzinfo=CST)


def parse_sms(s, accts):
    """一条短信 → (类别, 内容)。类别：
        pay      一笔钱（内容是 dict）
        skip     不是一笔钱（余额提醒、账单、零钱提现…），内容是原因
        unparsed 像账务短信、金额也有，但认不出格式
        drop     验证码、本人发出的、跟钱无关的：直接丢，不记
    """
    body = re.sub(r"\s+", " ", str(s.get("body") or "")).strip()
    addr = str(s.get("addr") or "")
    if not body or s.get("dir") == "发" or CODE_RE.search(body):
        return "drop", None
    ts = local(s["t"])
    sig = sms_signature(body)

    m = SMS_ICBC.search(body)
    if m:
        tail, mo, d_, h, mi, kind, merch, a = m.groups()
        when = at(ts, int(mo), int(d_), h, mi)
        flow = "out" if kind in ("支出", "转出", "取现") else "in"
        bank = BANKS.get(addr, (sig or "银行", sig or "银行"))
        if INTERNAL_RE.search(merch):
            return "skip", f"{bank[0]}{when.strftime('%m-%d %H:%M')} {kind}{amt(a):g} 元（{trunc(clean(merch), 20)}）：自己账户之间的内部移动，不是一笔收支"
        return "pay", dict(kind="icbc", ts=ts, when=when, amount=amt(a), flow=flow, merchant=merch.strip(), card=tail, bank=bank, addr=addr, body=body,
                           wechat=bool(re.search(r"微信转账", merch)))
    m = SMS_BOC.search(body)
    if m:
        tail, mo, d_, mid, a = m.groups()
        when = at(ts, int(mo), int(d_), ts.hour, ts.minute)
        out_, in_ = bool(BOC_OUT.search(mid)), bool(BOC_IN.search(mid))
        if out_ == in_:
            return "unparsed", f"中行短信认不出收支方向：{trunc(clean(body), 60)}"
        bank = BANKS.get(addr, (sig or "银行", sig or "银行"))
        inner = re.search(r"[\(（](.*?)[\)）]", mid)
        merch = inner.group(1).strip() if inner else ""
        if INTERNAL_RE.search(mid):
            return "skip", f"{bank[0]}{when.strftime('%m-%d %H:%M')} {mid.strip()}{amt(a):g} 元：自己账户之间的内部移动，不是一笔收支"
        return "pay", dict(kind="boc", ts=ts, when=when, amount=amt(a), flow="out" if out_ else "in", merchant=merch, card=tail, bank=bank, addr=addr, body=body,
                           wechat=False, mid=mid.strip())
    m = SMS_SGCC.search(body)
    if m:
        no, mo, d_, h, mi, a = m.groups()
        return "pay", dict(kind="sgcc", ts=ts, when=at(ts, int(mo), int(d_), h, mi), amount=amt(a), flow="out", merchant=sig or "国家电网",
                           account_no=no, bank=(sig or "国网", "国网"), addr=addr, body=body, wechat=False)
    m = SMS_CMCC.search(body)
    if m and (addr == "10086" or sig == "中国移动" or "移动" in body[:30]):
        y, mo, d_, h, mi, who, a = m.groups()
        return "pay", dict(kind="cmcc", ts=ts, when=dt.datetime(int(y), int(mo), int(d_), int(h), int(mi), tzinfo=CST), amount=amt(a), flow="out", merchant="中国移动",
                           number=who if who and who != "本机" else None, bank=("中国移动", "运营商"), addr=addr, body=body, wechat=False)
    m = SMS_CTCC.search(body)
    if m and (addr in ("10001", "10000") or "电信" in sig or "电信" in body):
        a = m.group(1) or m.group(2)
        return "pay", dict(kind="ctcc", ts=ts, when=ts, amount=amt(a), flow="out", merchant="中国电信", bank=("中国电信", "运营商"), addr=addr, body=body, wechat=False)
    fin = bool(FIN_ADDR_RE.match(addr)) or bool(re.search(r"银行|信用卡|国网|供电|电力|燃气|水务|中国移动|中国联通|中国电信", sig))
    if NON_PAY_RE.search(body) or PROMO_RE.search(body):
        return ("skip", f"{sig or addr} {ts.strftime('%m-%d %H:%M')}：通知类（余额、账单、提醒、营销），不是一笔钱") if fin and re.search(r"[\d,.]+\s*元", body) else ("drop", None)
    m = SMS_GENERIC.search(body)
    if m and sig:
        a = m.group(2) or m.group(3)
        return "pay", dict(kind="generic", ts=ts, when=ts, amount=amt(a), flow="out", merchant=sig, bank=(sig, sig), addr=addr, body=body, wechat=False)
    if fin and re.search(r"[\d,.]+\s*元", body):
        return "unparsed", f"{sig or addr} {ts.strftime('%m-%d %H:%M')}：{trunc(clean(body), 70)}"
    return "drop", None


# ------------------------------------------------------------------ 微信转账
RE_AMT = re.compile(r"[￥¥]\s*([\d,]+(?:\.\d+)?)")


def transfer_events(chat):
    """会话里的转账消息 → [{ts, mine, kind(init|recv|refund|expire|other), amount, text, memo}]，按时间排。"""
    out = []
    for m in chat.get("messages") or []:
        if m.get("kind") != "transfer":
            continue
        pay = m.get("pay") if isinstance(m.get("pay"), dict) else {}
        state = str(pay.get("state") or "")
        text = str(m.get("text") or "")
        blob = state + " " + text
        mm = RE_AMT.search(str(pay.get("amount") or "")) or RE_AMT.search(text)
        if not mm:
            continue
        if re.search(r"退还|退回", blob):
            kind = "refund"
        elif re.search(r"过期|失效", blob):
            kind = "expire"
        elif re.search(r"已收款|已接收|已被接收|已领取", blob):
            kind = "recv"
        elif re.search(r"发起转账|发起", blob):
            kind = "init"
        else:
            kind = "other"
        out.append(dict(ts=float(m.get("ts") or 0), mine=(m.get("from") == "me"), kind=kind, amount=amt(mm.group(1)), text=text.strip(), memo=str(pay.get("memo") or "").strip(),
                        who=m.get("from")))
    return sorted(out, key=lambda e: e["ts"])


def pair_transfers(events, prev_pending=()):
    """一个会话里把「发起」和「收款/退还/过期」配起来。返回 (转账列表, 没配上的发起)。
    转账 = {init, end, payer(me|cp), amount, status(已付|未定|已退)}；同金额按先后一一配（先发起的先配）；收款一定是对方发的（和发起的人不同）。"""
    pending = [dict(e, prev=True) for e in prev_pending]
    xs = []
    for e in events:
        if e["kind"] == "init":
            pending.append(e)
        elif e["kind"] in ("recv", "refund", "expire"):
            hit = None
            for p in pending:
                if cents(p["amount"]) != cents(e["amount"]):
                    continue
                if e["kind"] == "recv" and p["mine"] == e["mine"]:
                    continue
                hit = p
                break
            if hit is not None:
                pending.remove(hit)
                xs.append(dict(init=hit, end=e, payer="me" if hit["mine"] else "cp", amount=hit["amount"], status="已付" if e["kind"] == "recv" else "已退"))
            else:                                   # 只见到收款/退还，没见到发起（发起在更早的原料里）
                if e["kind"] == "recv":
                    payer = "cp" if e["mine"] else "me"
                else:
                    payer = "cp" if e["mine"] else "me"
                xs.append(dict(init=None, end=e, payer=payer, amount=e["amount"], status="已付" if e["kind"] == "recv" else "已退"))
    return xs, pending


# ------------------------------------------------------------------ 候选行
class Ctx:
    """一次计算用到的所有输入：账户表、名册、现有的钱表行。"""

    def __init__(self, money_rows, acct_rows, reg=None):
        self.money = [r for r in money_rows if isinstance(r, dict)]
        self.accts = Accounts(acct_rows)
        self.reg = reg if reg is not None else R.load()
        self.me = self.person_ref(ME_ID) or f"{ME_ID} {prconfig.get('owner.name') or '本人'}"
        self.raw = None                       # 钱表文件的字节（load_ctx 填）

    def person_ref(self, pid):
        p = self.reg.get(pid) if self.reg else None
        return f"{pid} {p['name']}" if p else None

    def who(self, *names):
        """微信会话的名字（备注、名称、昵称，依次试）→ ('person', 'p-0004 小周', 'p-0004', '小周') | ('unknown', 'unknown:…', None, 名字)"""
        names = [str(n).strip() for n in names if str(n or "").strip()]
        amb = False
        for name in names:
            r = self.reg.find(name) if self.reg else {"status": "none"}
            if r.get("status") == "ok" and r.get("person"):
                p = r["person"]
                return "person", f"{p['id']} {p['name']}", p["id"], p["name"]
            amb = amb or r.get("status") == "ambiguous"
        label = trunc(clean(names[0] if names else ""), 20) or "未具名"
        why = "名册里对到多个人" if amb else "名册里没有"
        return "unknown", f"unknown:微信联系人「{label}」（{why}）", None, label


def sms_source_label(it):
    if it["kind"] in ("icbc", "boc"):
        return f"银行短信 {it['bank'][1]}***{it['card']}"
    if it["kind"] == "sgcc":
        return "国网短信"
    return "运营商短信" if it["kind"] in ("cmcc", "ctcc") else f"短信 {it['bank'][1]}"


def sms_evidence(it, kd):
    body = clean(strip_sig(it["body"]), kd)
    label = {"icbc": "工商银行短信", "boc": "中国银行短信"}.get(it["kind"]) or (f"{it['bank'][0]}短信")
    return f"{label} {it['addr']} · {it['ts'].strftime('%m-%d %H:%M')}「{trunc(body, 220)}」"


def new_cand(**kw):
    base = dict(sms=[], xfer=None, evidence=[], parts=[], notes=[], for_text=None, for_conf=None, for_src="none", event=None, tag=None, related=[],
                direction=None, dup_of=None, status="已付", chat=None, pid=None, cp_ref=None, cp_label="", problems=[], hold=False)
    base.update(kw)
    return base


def build_candidates(day, ctx, sms_items, chats, prev_chats, hold_wechat):
    """当天的短信 + 微信转账 → 候选行列表（还没去重、没配转交、没写用途）。同时返回跳过的、没认出来的、问题。"""
    kd = ctx.accts.digits
    skipped, unparsed, problems, cands = [], [], [], []
    pays = []
    for s in sms_items:
        kind, v = parse_sms(s, ctx.accts)
        if kind == "pay":
            pays.append(v)
        elif kind == "skip":
            skipped.append(v)
        elif kind == "unparsed":
            unparsed.append(v)
    seen = set()
    uniq = []
    for p in pays:                                                    # 同一条短信重复（双卡、重复入库）：金额、时刻、商户都相同只留一条
        k = (cents(p["amount"]), p["flow"], p["when"].strftime("%Y%m%d%H%M"), p["merchant"], p.get("card") or p.get("account_no"))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    pays = uniq

    # ---- 微信转账
    xfers = []
    for c in chats or []:
        if c.get("type") != "private":
            if transfer_events(c):
                skipped.append(f"微信群聊「{trunc(clean(c.get('name')), 16)}」里有转账消息：群里的转账不处理")
            continue
        evs = transfer_events(c)
        if not evs:
            continue
        kind_, ref, pid, label = ctx.who(c.get("remark"), c.get("name"), c.get("nick"))
        if pid == ME_ID:
            skipped.append("和自己的会话里的转账消息：不记")
            continue
        prev = []
        pc = next((x for x in (prev_chats or []) if x.get("username") == c.get("username") and x.get("username")), None)
        if pc is not None:
            _, prev = pair_transfers(transfer_events(pc))
        xs, pend = pair_transfers(evs, prev)
        for e in evs:
            if e["kind"] == "other":
                unparsed.append(f"微信转账「{trunc(clean(c.get('name')), 16)}」里有认不出状态的消息：{trunc(clean(e['text']), 40)}")
        for x in xs:
            xfers.append(dict(x, chat=c, ref=ref, pid=pid, label=label, ckind=kind_))
        for p in pend:
            if p.get("prev"):
                continue                                              # 前一天的发起，今天仍没收：前一天那次已经记过了
            xfers.append(dict(init=p, end=None, payer="me" if p["mine"] else "cp", amount=p["amount"], status="未定", chat=c, ref=ref, pid=pid, label=label, ckind=kind_))

    used = set()
    for x in sorted(xfers, key=lambda x: (x["init"] or x["end"])["ts"]):
        e0 = x["init"] or x["end"]
        when = local(e0["ts"])
        c = new_cand(date=day_of(when), time=hm(when), ts=e0["ts"], amount=x["amount"], flow="out" if x["payer"] == "me" else "in", status=x["status"], xfer=x,
                     cp_ref=x["ref"], pid=x["pid"], cp_label=x["label"], chat=x["chat"].get("name"))
        if x["init"] is None:
            c["notes"].append("只见到收款/退还消息，发起消息不在当天和前一天的原料里，时刻取收款那一刻")
        if x["status"] == "未定":
            c["notes"].append("发起后没有看到对方收款（微信转账 24 小时不收会退回）")
        if x["status"] == "已退":
            c["notes"].append("这笔转账被退还/过期退回")
        # 合成：本人付出的微信转账 + 银行短信「微信转账」同金额、时刻差 ≤ MATCH_MIN
        if c["flow"] == "out" and x["init"] is not None:
            best = None
            for i, p in enumerate(pays):
                if i in used or not p.get("wechat") or p["flow"] != "out" or cents(p["amount"]) != cents(x["amount"]):
                    continue
                dmin = abs(int(p["when"].timestamp() // 60) - int(x["init"]["ts"] // 60))            # 按「分钟」比，和去重一致（秒不算）
                if dmin <= MATCH_MIN and (best is None or dmin < best[0]):
                    best = (dmin, i)
            if best:
                used.add(best[1])
                c["sms"].append(pays[best[1]])
        cands.append(c)

    # ---- 短信里剩下的
    for i, p in enumerate(pays):
        if i in used:
            continue
        c = new_cand(date=day_of(p["when"]), time=hm(p["when"]), ts=p["when"].timestamp(), amount=p["amount"], flow=p["flow"], status="已付", sms=[p])
        if p.get("wechat"):                                           # 银行写「微信转账」却没有对上的微信转账消息
            if hold_wechat:
                c["hold"] = True
                c["problems"].append("银行短信写着微信转账，但这天微信原料还没交到：先不写，等微信线交到后下一轮再配")
            else:
                c["notes"].append("银行短信写着微信转账，微信原料里没有对上的转账消息（收款人不详）")
        cands.append(c)
    for c in cands:
        fill_parties(c, ctx, kd, problems)
    return cands, skipped, unparsed, problems


def fill_parties(c, ctx, kd, problems):
    """对方、from/to、来源、证据、可由账户表定下来的用途。"""
    me = ctx.me
    sms = c["sms"][0] if c["sms"] else None
    x = c["xfer"]
    ev = []
    srcs = []
    cp_ref = c.get("cp_ref")
    if sms:
        card = None
        if sms["kind"] in ("icbc", "boc"):
            card = ctx.accts.card(sms["card"])
            if card is None:
                c["hold"] = True
                c["hold_kind"] = "card"
                c["problems"].append(f"{sms['bank'][0]}短信里的卡尾号 {sms['card']} 在账户表里没有这张卡：先不写（新卡？加进 data/accounts 后补跑 --day）")
            elif not str(card.get("owner", "")).startswith(ME_ID):
                c["hold"] = True
                c["hold_kind"] = "card"
                c["problems"].append(f"卡尾号 {sms['card']} 在账户表里的户主不是本人（{card.get('owner')}）：不写")
        c["card_acct"] = card
        srcs.append(sms_source_label(sms))
        ev.append(sms_evidence(sms, kd))
    if x:
        srcs.append("微信转账消息")
        i, e = x["init"], x["end"]
        parts = []
        who = lambda e_: "本人" if e_["mine"] else c["cp_label"]
        for e_ in (i, e):
            if e_:
                parts.append(f"{local(e_['ts']).strftime('%H:%M:%S')} {who(e_)}「{trunc(clean(e_['text']), 40)}」")
        ev.append(f"微信原料 {trunc(clean(c['chat']), 24)} {local((i or e)['ts']).strftime('%m-%d')} " + "，".join(parts))
        memo = next((e_["memo"] for e_ in (i, e) if e_ and e_["memo"]), "")
        if memo:
            ev.append(f"转账备注（微信原料 {trunc(clean(c['chat']), 24)}）「{trunc(clean(memo), 60)}」")
            c["for_text"] = f"转账备注写的是「{trunc(clean(memo), 40)}」"
            c["for_conf"] = "中"
            c["for_src"] = "memo"
            c["notes"].append("用途取自转账备注，备注是发起人写的，没有别的佐证")
        if c["flow"] == "out":
            c["from_ref"], c["to_ref"] = me, cp_ref
        else:
            c["from_ref"], c["to_ref"] = cp_ref, me
    else:
        # 只有短信
        k = sms["kind"]
        if k in ("icbc", "boc"):
            merch = sms["merchant"]
            payee = merch.split("-", 1)[1].strip() if "-" in merch else ""
            if sms["flow"] == "out":
                if sms["wechat"]:
                    other = "unknown:微信转账收款人（银行短信未写）"
                elif re.search(r"工资|代发", merch + sms.get("mid", "")):
                    other = f"unknown:工资（{sms['bank'][1]}代发，单位未写）"
                elif len(payee) >= 2:
                    other = "org:" + trunc(clean(payee, kd), 30)
                else:
                    other = f"unknown:{trunc(clean(merch), 24)}（银行短信未写收款方）" if merch else f"unknown:收款方未写（{sms['bank'][1]}短信只写「{trunc(clean(sms.get('mid') or '支出'), 12)}」）"
                c["from_ref"], c["to_ref"] = me, other
            else:
                if re.search(r"工资|代发", merch + sms.get("mid", "")):
                    other = f"unknown:工资（{sms['bank'][1]}代发，单位未写）"
                    c["for_text"], c["for_conf"], c["for_src"] = f"工资（短信原文「收入({trunc(clean(merch), 10)})」）", "高", "sms"
                else:
                    other = f"unknown:{trunc(clean(merch), 24)}（银行短信只写了来源标签）" if merch else f"unknown:付款方未写（{sms['bank'][1]}短信只写「{trunc(clean(sms.get('mid') or '收入'), 12)}」）"
                c["from_ref"], c["to_ref"] = other, me
        elif k == "sgcc":
            c["from_ref"], c["to_ref"] = me, "org:" + (trunc(clean(sms["merchant"]), 20) or "国网")
            acct = ctx.accts.electric(sms["account_no"])
            if acct:
                c["for_text"] = f"电费购电：{acct['name']}（户号 {sms['account_no']}，尾号 {sms['account_no'][-4:]}）"
                c["for_conf"] = "高" if str(acct.get("payer", "")).startswith(ME_ID) else "中"
                c["for_src"] = "account"
                c["event"] = "电费-" + re.sub(r"^国网电费户·|（.*?）", "", acct["name"])
                c["tag"] = "生活"
                if c["for_conf"] != "高":
                    c["notes"].append(f"账户表 {acct['id']} 写的出钱人不是本人（{acct.get('payer')}），但短信显示本人这天购了电")
            else:
                no = sms["account_no"]
                c["for_text"] = f"不详（国网户号 {no[:3]}…{no[-4:]} 不在账户表里）"
                c["for_conf"] = UNKNOWN_FOR_CONF
                c["for_src"] = "none"
                c["problems"].append(f"国网短信里的户号 {no[:3]}…{no[-4:]} 不在账户表，用途没法判断（要不要缴、归谁）：行已写，用途不详；请补进 accounts 或回答")
        elif k == "cmcc":
            c["from_ref"], c["to_ref"] = me, "org:中国移动"
            acct = ctx.accts.phone("中国移动")
            if acct:
                c["for_text"] = f"话费充值（{acct['name']}）"
                c["for_conf"] = min_conf("高" if sms.get("number") is None or same_phone(sms.get("number"), acct["identifier"]) else "中", rank_name(acct.get("confidence")))
                c["for_src"] = "account"
                c["event"] = "话费-中国移动"
                c["tag"] = "生活"
        elif k == "ctcc":
            c["from_ref"], c["to_ref"] = me, "org:中国电信"
            acct = ctx.accts.phone("中国电信")
            if acct:
                c["for_text"] = f"话费充值（{acct['name']}；短信没写号码，按账户表里唯一的电信号推断）"
                c["for_conf"] = "中"
                c["for_src"] = "account"
                c["event"] = "话费-中国电信"
                c["tag"] = "生活"
        else:
            c["from_ref"], c["to_ref"] = me, "org:" + trunc(clean(sms["merchant"]), 20)
        if sms["flow"] == "out" and k in ("icbc", "boc") and c["for_src"] == "none" and not sms["wechat"]:
            acct = ctx.accts.merchant(sms["merchant"].split("-", 1)[-1])
            if acct:
                c["for_text"] = f"{acct['name']} 的费用（推断：商户名对上账户表 {acct['id']}）"
                c["for_conf"] = "中"
                c["for_src"] = "account"
                c["event"] = re.sub(r"[（(].*?[）)]|账号", "", acct["name"]).strip() or acct["name"]
                c["tag"] = {"云服务": "基础设施", "中转站": "基础设施", "订阅": "业务"}.get(acct.get("kind"))
        if c.get("card_acct") and c["for_conf"]:
            c["for_conf"] = min_conf(c["for_conf"], rank_name(c["card_acct"].get("confidence")))
    c["evidence"] = ev
    c["source_parts"] = srcs
    if x and sms:
        c["notes"].append("同一笔同时有银行短信和微信转账消息，已合成一行")


def rank_name(c):
    return c if c in CONF_RANK else None


# ------------------------------------------------------------------ 转交、去重
def pair_pass_through(cands):
    """先进后出、金额相等、30 分钟内、对方不同：两行都记转交，互相 related，event 相同。"""
    ins = sorted([c for c in cands if c["flow"] == "in" and c["xfer"] and c["status"] == "已付" and not c["hold"] and c["direction"] is None], key=lambda c: c["ts"])
    outs = [c for c in cands if c["flow"] == "out" and c["xfer"] and c["status"] == "已付" and not c["hold"] and c["direction"] is None]
    for i in ins:
        best = None
        for o in outs:
            if o["direction"] or cents(o["amount"]) != cents(i["amount"]) or o["cp_ref"] == i["cp_ref"]:
                continue
            gap = o["ts"] - i["ts"]
            if 0 <= gap <= PASS_SEC and (best is None or gap < best[0]):
                best = (gap, o)
        if best:
            o = best[1]
            i["direction"] = o["direction"] = "转交"
            ev = f"{i['date'][5:]} 转交 {plain_amt(i['amount'])}（{i['cp_label']}→{o['cp_label']}）"
            i["event"] = o["event"] = ev
            i["related_cands"], o["related_cands"] = [o], [i]
            n = f"进出相等（{fmt_amt(i['amount'])} 元，相隔 {int(best[0])} 秒）自动认定为转交：{i['cp_label']}→本人→{o['cp_label']}；用途和谁承担没有原话，等本人回答"
            i["notes"].append(n)
            o["notes"].append(n)


def same_flow(row, flow):
    f, t = str(row.get("from", "")), str(row.get("to", ""))
    return (f.startswith(ME_ID) and flow == "out" and not t.startswith(ME_ID)) or (t.startswith(ME_ID) and flow == "in" and not f.startswith(ME_ID))


def row_minutes(row):
    try:
        h, m = str(row.get("time")).split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def find_existing(c, rows):
    """表里已有的、算同一笔的行（kind=转账）：同日、同金额、同方向、时刻差 ≤ MATCH_MIN、对方不冲突。返回行或 None；最近的优先。"""
    best = None
    cm = int(c["time"][:2]) * 60 + int(c["time"][3:])
    for r in rows:
        if r.get("kind") != "转账" or r.get("date") != c["date"] or r.get("amount") is None or r.get("currency", "CNY") != "CNY":
            continue
        if cents(r["amount"]) != cents(c["amount"]) or not same_flow(r, c["flow"]):
            continue
        rm = row_minutes(r)
        if rm is None or abs(rm - cm) > MATCH_MIN:
            continue
        other = str(r["to"] if c["flow"] == "out" else r["from"])
        if c.get("pid") and other.startswith("p-") and not other.startswith(c["pid"]):
            continue
        if best is None or abs(rm - cm) < best[0]:
            best = (abs(rm - cm), r)
    return best[1] if best else None


# ------------------------------------------------------------------ 用途线索（当天整理）
def understand_items(doc):
    """05b_综合.json → [{min, text, label, quote, who, thread}]：决定、待办、主线步骤、其他。min 是当天第几分钟，没写时刻的 None；thread 是所属主线的标题（没有就空）。"""
    out = []
    if not isinstance(doc, dict):
        return out
    titles = {t.get("id"): str(t.get("title") or "") for t in doc.get("threads") or [] if isinstance(t, dict)}

    def tmin(s):
        m = re.search(r"(\d{1,2}):(\d{2})", str(s or ""))
        return int(m.group(1)) * 60 + int(m.group(2)) if m else None

    for d in doc.get("decisions") or []:
        if isinstance(d, dict) and d.get("text"):
            out.append(dict(min=tmin(d.get("time")), text=str(d["text"]), label="决定", quote=str(d.get("quote") or ""), who=str(d.get("with") or ""), thread=titles.get(d.get("thread"), "")))
    for d in doc.get("todos") or []:
        if isinstance(d, dict) and d.get("text"):
            out.append(dict(min=tmin(d.get("src")), text=str(d["text"]), label="待办", quote=str(d.get("quote") or ""), who=str(d.get("who") or ""), thread=titles.get(d.get("thread"), "")))
    for t in doc.get("threads") or []:
        if not isinstance(t, dict):
            continue
        for s in t.get("steps") or []:
            if isinstance(s, dict) and s.get("text"):
                out.append(dict(min=tmin(s.get("time")), text=str(s["text"]), label=f"主线·{t.get('title', '')}", quote="", who=str(t.get("who") or ""), thread=str(t.get("title") or "")))
    for s in doc.get("misc") or []:
        if isinstance(s, str) and s.strip():
            out.append(dict(min=tmin(s), text=s.strip(), label="其他", quote="", who="", thread=""))
    return out


def amount_re(a):
    forms = {f"{a:.2f}"}
    if abs(a - round(a)) < 0.005:
        i = int(round(a))
        forms |= {str(i), f"{i:,}", f"{i}.00"}
    else:
        forms.add(f"{a:g}")
    alt = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    return re.compile(rf"(?<![\d.,])(?:{alt})(?![\d]|\.\d)")


def find_hint(c, items, labels):
    """金额对得上、又对得上人或时刻的那一条整理句子。得分：金额 3 + 人名 2 + 时刻（≤20 分钟 2，≤90 分钟 1）；至少 4 分、且金额必须对上。"""
    rx = amount_re(c["amount"])
    cm = int(c["time"][:2]) * 60 + int(c["time"][3:])
    best = None
    for it in items:
        blob = it["text"] + " " + it["quote"]
        if not rx.search(blob):
            continue
        s = 3
        if any(l and (l in blob or l in it["who"]) for l in labels):
            s += 2
        if PURPOSE_RE.search(it["text"]):
            s += 1
        if it["min"] is not None:
            gap = abs(it["min"] - cm)
            s += 2 if gap <= 20 else (1 if gap <= 90 else 0)
        if s >= 4 and (best is None or s > best[0]):
            best = (s, it)
    return best[1] if best else None


PURPOSE_RE = re.compile(r"还款|还给|买|购|代买|代购|充值|订阅|升级|垫付|奖励|工资|预支|报销|感谢|汇率|差价|付款|续费|定金|押金|退款|租")


def labels_of(c, ctx):
    ls = {c.get("cp_label") or ""}
    if c.get("pid"):
        p = ctx.reg.get(c["pid"]) if ctx.reg else None
        if p:
            ls |= {p["name"], *p.get("aliases", []), *p.get("asr_variants", [])}
    return {l for l in ls if len(l) >= 2}


# ------------------------------------------------------------------ 用途：模型（可选）
STEP = "money_for"
PROMPT = os.path.join(HERE, "prompts", "money_for.md")


def norm_q(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s or "")))


def context_lines(c, day, chats, items):
    """给模型看的材料：[{id, label, time, text, kind(wx|day)}]。微信只取同一会话、转账前后 20 分钟里的文字和语音转写；整理只取金额对得上或时刻 ≤ 90 分钟的。"""
    out = []
    n = 0
    cm = int(c["time"][:2]) * 60 + int(c["time"][3:])
    if c.get("chat") is not None:
        ch = next((x for x in (chats or []) if x.get("name") == c["chat"]), None)
        for m in (ch or {}).get("messages", []):
            if m.get("kind") not in ("text", "quote", "voice") or not m.get("text"):
                continue
            t = local(m["ts"])
            if abs((t.hour * 60 + t.minute) - cm) > 20 or day_of(t) != c["date"]:
                continue
            text = re.sub(r"^\[语音 \d+s\]\s*", "", str(m["text"])).strip()
            if len(text) < 2:
                continue
            n += 1
            out.append(dict(id=f"W{n}", kind="wx", time=t.strftime("%H:%M:%S"), who="本人" if m.get("from") == "me" else c["cp_label"], text=clean(text)[:100], chat=ch.get("name")))
    rx = amount_re(c["amount"])
    k = 0
    for it in items:
        near = it["min"] is not None and abs(it["min"] - cm) <= 90
        if rx.search(it["text"] + it["quote"]) or near:
            k += 1
            out.append(dict(id=f"D{k}", kind="day", time=(f"{it['min'] // 60:02d}:{it['min'] % 60:02d}" if it["min"] is not None else ""), who=it["label"], text=clean(it["text"])[:120], chat=None))
            if k >= 8:
                break
    return out[:30]


def llm_fill(cands, day, chats, items, kd, run=None):
    """让模型给还没有用途的候选补 for/event。返回 (用了几条, 说明)。模型只能给用途和事件名；每条必须带出处原话，原话在材料里逐字找不到就整条丢掉。"""
    todo = [c for c in cands if c["for_src"] in ("none",) and not c["dup_of"] and not c["hold"]]
    if not todo:
        return 0, "没有需要补用途的行"
    ctxs = {}
    blocks = []
    for n, c in enumerate(todo, 1):
        c["llm_id"] = f"R{n}"
        lines = context_lines(c, day, chats, items)
        ctxs[c["llm_id"]] = lines
        if not lines:
            continue
        who_from = "本人" if c["flow"] == "out" else (c.get("cp_label") or "对方")
        who_to = (c.get("cp_label") or "对方") if c["flow"] == "out" else "本人"
        head = f"## {c['llm_id']}｜{c['date']} {c['time']}｜{who_from} → {who_to}｜{fmt_amt(c['amount'])} 元｜{'微信转账' if c['xfer'] else '银行/运营商短信'}"
        blocks.append(head + "\n" + "\n".join(f"[{l['id']}] {l['time']} {l['who']}：{l['text']}" for l in lines))
    if not blocks:
        return 0, "没有可参考的材料，不调模型"
    if run is None:
        from skel import llm
        run = llm.run
    prompt = open(PROMPT, encoding="utf-8").read().replace("{{MATERIAL}}", "\n\n".join(blocks))
    res = run(STEP, prompt, cwd=os.path.join(understand_root(), day) if os.path.isdir(os.path.join(understand_root(), day)) else tempfile.gettempdir())
    use = f"（{res.get('seconds', 0):.0f} 秒，${float(res.get('cost') or 0):.3f}，输入 {res.get('input_tokens', 0)}/输出 {res.get('output_tokens', 0)} token）"
    if not res.get("ok"):
        return 0, f"模型没答出来：{str(res.get('error'))[:100]}"
    try:
        ans = parse_llm_json(res.get("result"))
    except ValueError as e:
        return 0, f"模型的回答不是合法 JSON：{e}{use}"
    used = 0
    by = {c["llm_id"]: c for c in todo}
    for a in ans:
        c = by.get(str(a.get("id")))
        if not c:
            continue
        f, q, w = str(a.get("for") or "").strip(), str(a.get("quote") or "").strip(), str(a.get("where") or "").strip()
        line = next((l for l in ctxs[c["llm_id"]] if l["id"] == w), None)
        if not f or not q or line is None or len(norm_q(q)) < 4 or norm_q(q) not in norm_q(line["text"]):
            continue                                                         # 没有出处，或出处原话在材料里找不到：不写
        c["for_text"] = trunc(clean(f, kd), 90)
        c["for_conf"] = "中"
        c["for_src"] = "llm"
        ev = str(a.get("event") or "").strip()
        if 2 <= len(ev) <= 24:
            c["event_llm"] = clean(ev, kd)
        if line["kind"] == "wx":
            c["evidence"].append(f"微信原料 {trunc(clean(line['chat']), 24)} {c['date'][5:]} {line['time']} {line['who']}「{trunc(clean(q), 80)}」")
        else:
            c["evidence"].append(f"个人记录整理 {day} 综合判断 {line['time']}「{trunc(clean(q), 80)}」")
        c["notes"].append("用途由 haiku 据所附原话补，金额、方向、对方、状态都是脚本从原文取的")
        used += 1
    return used, f"模型补了 {used}/{len(todo)} 条用途{use}"


def parse_llm_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    cand = [t]
    if "[" in t and "]" in t:
        cand.append(t[t.find("["): t.rfind("]") + 1])
    if "{" in t and "}" in t:
        cand.append(t[t.find("{"): t.rfind("}") + 1])
    err = "没有 JSON"
    for s in cand:
        try:
            v = json.loads(s)
        except ValueError as e:
            err = str(e)
            continue
        if isinstance(v, dict):
            v = v.get("rows") or v.get("items") or v.get("results") or []
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
    raise ValueError(err)


# ------------------------------------------------------------------ 计划：一次算好要写什么
def apply_hint(c, day, items, ctx, kd):
    """用途还没有的，找当天整理里提到同样金额、又对得上人或时刻的那一条（见 find_hint）；找到就用它，把握「中」。"""
    if c["for_src"] != "none" or not items:
        return
    it = find_hint(c, items, labels_of(c, ctx))
    if not it:
        return
    t = it["text"].strip().rstrip("。")
    th = it.get("thread") or ""
    c["for_text"] = trunc(clean((f"{th}：" if th and th not in t else "") + t, kd), 90)
    c["for_conf"] = "中"
    c["for_src"] = "day"
    c["event_hint"] = th if 2 <= len(th) <= 24 else ""
    tm = f"{it['min'] // 60:02d}:{it['min'] % 60:02d}" if it["min"] is not None else ""
    c["evidence"].append(f"个人记录整理 {day} 综合判断（{it['label']}）{tm}「{trunc(clean(t, kd), 80)}」")
    c["notes"].append("用途取自当天整理的归纳句（金额和人/时刻对得上），没有回到原话逐字核对")


def apply_unknown(c):
    """到这里用途还是没有：for 写「不详」，把握写 UNKNOWN_FOR_CONF（低）。"""
    if c["for_src"] == "none":
        if c["xfer"]:
            c["for_text"] = f"不详（微信转账，{c['cp_label']}；转账没有备注，当天整理和聊天里没找到用途线索）"
        elif not c["for_text"] and c["sms"]:
            s = c["sms"][0]
            what = s["merchant"] or s.get("mid") or "摘要"
            c["for_text"] = f"不详（{trunc(clean(what), 30)}；短信只写了商户/摘要）"
        c["for_conf"] = UNKNOWN_FOR_CONF
    if not c["for_text"]:
        c["for_text"] = "不详"
        c["for_conf"] = UNKNOWN_FOR_CONF


def plain_amt(a):
    return f"{a:.2f}".rstrip("0").rstrip(".")


def event_base(c):
    """没有别的名字时的事件名：微信转账 = 「10-19 小周 3000」；只有短信 = 商户/微信转账/工资/「中行卡支出」。"""
    amt_ = plain_amt(c["amount"])
    if c["xfer"] or not c["sms"]:
        return f"{c['date'][5:]} {c.get('cp_label') or '转账'} {amt_}"
    sm = c["sms"][0]
    other = c["to_ref"] if c["flow"] == "out" else c["from_ref"]
    if sm.get("wechat"):
        who = "微信转账"
    elif str(other).startswith("org:"):
        who = re.split(r"[\s,，(（]", str(other)[4:].strip())[0][:16] or "商户"
    elif "工资" in str(other):
        who = "工资"
    else:
        who = f"{sm['bank'][1]}卡{'支出' if c['flow'] == 'out' else '收入'}"
    return f"{c['date'][5:]} {who} {amt_}"


def make_event(c, taken):
    base = c.get("event_llm") or c["event"] or c.get("event_hint") or event_base(c)
    ev = base
    if ev in taken:
        ev = f"{base}·{c['time']}"
    return ev


def row_of(c, rid, day, accts_digits, run_day):
    direction = c["direction"] or ("付出" if c["flow"] == "out" else "收入")
    conf = c["for_conf"] or UNKNOWN_FOR_CONF
    if c["status"] != "已付":
        conf = min_conf(conf, "中")
    notes = list(dict.fromkeys(c["notes"]))
    src = "自动·" + "+".join(c["source_parts"]) if c.get("source_parts") else "自动"
    if c["for_src"] == "day":
        src += "+当天整理"
    if c["for_src"] == "llm":
        src += "+haiku补用途"
    stamp = f"sms_money，{dt.datetime.now(CST).strftime('%m-%d %H:%M')} 整理 {run_day}"
    note = f"自动录入（{stamp}）：" + "；".join(notes) if notes else f"自动录入（{stamp}）"
    row = {"currency": "CNY", "kind": "转账", "related": [x["id"] for x in c.get("related_cands", []) if x.get("id") and not x.get("dropped")], "confidence": conf}
    if c["tag"]:
        row["tag"] = c["tag"]
    row.update({"note": note, "id": rid, "date": c["date"], "time": c["time"], "amount": c["amount"], "direction": direction, "from": c["from_ref"], "to": c["to_ref"],
                "for": c["for_text"], "status": c["status"], "event": c["event_final"], "evidence": c["evidence"], "source": src})
    return {k: row[k] for k in KEY_ORDER if k in row}


class Plan:
    def __init__(self):
        self.days = []
        self.rows = []              # 要追加的新行（dict）
        self.dups = []              # (候选摘要, 已有 id)
        self.skipped = []
        self.unparsed = []
        self.problems = []          # 要人看的
        self.suggest = []           # 建议人工改的状态
        self.held = []
        self.need_human = []        # 暂不写、又只有人能解决的（卡不在账户表里……）：写入时退出码 3、发提醒
        self.notes = []             # 运行说明（原料缺了、模型用了几条……）
        self.llm = None

    def as_dict(self):
        return dict(days=self.days, rows=self.rows, dups=self.dups, skipped=self.skipped, unparsed=self.unparsed, problems=self.problems, suggest=self.suggest,
                    held=self.held, need_human=self.need_human, notes=self.notes, llm=self.llm)


def summary(c):
    who = c.get("cp_label") or str(c.get("to_ref") if c["flow"] == "out" else c.get("from_ref"))
    return f"{c['date']} {c['time']} {'付出' if c['flow'] == 'out' else '收入'} {fmt_amt(c['amount'])} 元 {who}"


def plan_days(days, ctx, run_day=None, use_llm=False, llm_run=None):
    """days 按时间顺序（最后一天是主角，前面的是第二次机会）。ctx.money 是现有表；新行并进工作副本，后面的天看得到。"""
    pl = Plan()
    run_day = run_day or days[-1]
    kd = ctx.accts.digits
    work = list(ctx.money)
    taken_events = {r.get("event") for r in work}
    for day in days:
        pl.days.append(day)
        if day < M.START_DATE:
            pl.notes.append(f"{day} 早于表的起点 {M.START_DATE}，不处理")
            continue
        sms_items = read_sms(day)
        chats = read_chats(day)
        prev_chats = read_chats((dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat())
        if not sms_items and not os.path.isdir(os.path.join(line_root(), "手机")):
            pl.notes.append(f"{day} 手机短信原料目录不在")
        if chats is None:
            pl.notes.append(f"{day} 没有微信原料（微信线没交到？），只能看短信")
        hold_wechat = chats is None and day != days[0]
        cands, skipped, unparsed, problems = build_candidates(day, ctx, sms_items, chats, prev_chats, hold_wechat)
        if day == days[-1]:                                          # 前面几天只补等微信的短信，其余的跳过/没认出来上一轮已经报过
            pl.skipped += [f"{day} {s}" for s in skipped]
            pl.unparsed += [f"{day} {u}" for u in unparsed]
        if day != days[-1]:
            # 第二次机会的那几天（--back）只补一种：银行短信写着微信转账、上一轮因为微信原料没交到而等着的。别的都是上一轮已经写过的；
            # 全都重新比一遍的话，本人删掉的行会在第二个晚上又冒出来。
            cands = [c for c in cands if c["sms"] and c["sms"][0].get("wechat")]
        pair_pass_through([c for c in cands if not c["hold"]])
        live = []
        for c in cands:
            for p in c["problems"]:
                (pl.held if c["hold"] else pl.problems).append(f"{c['date']} {c['time']} {fmt_amt(c['amount'])} 元：{p}")
            if c["hold"]:
                if c.get("hold_kind") == "card":
                    pl.need_human.append(f"{c['date']} {c['time']} {fmt_amt(c['amount'])} 元：{c['problems'][0]}")
                continue
            ex = find_existing(c, work)
            if ex is not None:
                c["dup_of"] = ex["id"]
                pl.dups.append((summary(c), ex["id"]))
                if ex.get("status") == "未定" and c["status"] == "已付":
                    if any(ex is r for r in pl.rows):            # 还是这一批里没写出去的新行：直接改成已付
                        ex["status"] = "已付"
                        ex["note"] = ex["note"].replace("发起后没有看到对方收款（微信转账 24 小时不收会退回）", f"发起时只见发起，{day} 的原料里对方已收款")
                    else:
                        pl.suggest.append(f"{ex['id']} 当时只见到发起、没见到收款；{day} 的原料里已经收款，建议把状态改为已付（脚本不改旧行）")
                continue
            live.append(c)
        for c in live:            # 表里挂着的待付（聊天里定的、整理补的）今天付了：金额一样、对方一样、14 天内 → 建议改已付（10-24 待付 1760 给吴洋，10-25 微信付了，脚本只会另写一行）
            if c["status"] != "已付":
                continue
            ids = set(re.findall(r"p-\d{4}", f"{c.get('from_ref') or ''} {c.get('to_ref') or ''}")) - {M.ME}
            for r in work:
                if r.get("status") != "待付" or r.get("amount") != c["amount"] or not ids:
                    continue
                try:
                    gap = (dt.date.fromisoformat(c["date"]) - dt.date.fromisoformat(str(r.get("date")))).days
                except ValueError:
                    continue
                if 0 <= gap <= 14 and ids & set(re.findall(r"p-\d{4}", f"{r.get('from') or ''} {r.get('to') or ''}")):
                    pl.suggest.append(f"{r['id']}（{r.get('date')} 待付 {fmt_amt(c['amount'])} 元）和 {c['date']} {c['time']} 这笔已付的金额、对方一样，大概就是它付了：建议把 {r['id']} 改为已付，新行的 event 改成「{r.get('event') or ''}」，同一件事的各行 related 补全（脚本不改旧行）")
        # 转交的另一头已经在表里：这一头不再单独当「转交」
        for c in live:
            for o in c.get("related_cands", []):
                if o.get("dup_of"):
                    c["notes"].append(f"疑似转交的另一头已在表里（{o['dup_of']}），请人工核对")
                    c["direction"] = None
                    c["event"] = None
                    c["related_cands"] = []
        # 用途：脚本线索（账户表、备注已经在 fill_parties 里定了）→ 当天整理 → 可选模型 → 不详
        items = understand_items(read_understand(day))
        if not items:
            pl.notes.append(f"{day} 没有当天整理（05b_综合.json），用途线索只来自账户表和转账备注")
        for c in live:
            apply_hint(c, day, items, ctx, kd)
        if use_llm and live:
            n, msg = llm_fill(live, day, chats, items, kd, run=llm_run)
            pl.llm = msg if pl.llm is None else pl.llm + "；" + msg
        for c in live:
            apply_unknown(c)
        for c in live:                                                       # 转交的两头共用一个事件名：模型给的优先，其次查到同一条主线（比如「帮老陈代购」），否则 pair_pass_through 起的名字
            for o in c.get("related_cands", []):
                if c.get("event_llm") and not o.get("event_llm"):
                    o["event_llm"] = c["event_llm"]
                elif c.get("event_hint") and c.get("event_hint") == o.get("event_hint") and not c.get("event_llm") and not o.get("event_llm"):
                    c["event"] = o["event"] = c["event_hint"]
        # id：接着表里这一天已有的最大序号，同一天的新行按时刻排
        live.sort(key=lambda c: (c["date"], c["time"], c["ts"]))
        counters = {}
        for c in live:
            d8 = c["date"].replace("-", "")
            if d8 not in counters:
                mx = 0
                for r in work:
                    mm = M.RE_MONEY_ID.match(str(r.get("id", "")))
                    if mm and mm.group(1) == d8:
                        mx = max(mx, int(mm.group(2)))
                counters[d8] = mx
            if counters[d8] >= 99:
                pl.problems.append(f"{c['date']} 的编号用到 99 了，装不下（id 只有两位序号）：{summary(c)} 没写")
                c["dropped"] = True
                continue
            counters[d8] += 1
            c["id"] = f"M{d8}-{counters[d8]:02d}"
        for c in live:
            if c.get("dropped"):
                continue
            partner = next((o for o in c.get("related_cands", []) if o.get("event_final")), None)
            if partner:
                c["event_final"] = partner["event_final"]
            else:
                c["event_final"] = make_event(c, taken_events)
                taken_events.add(c["event_final"])
        for c in live:
            if c.get("dropped"):
                continue
            row = row_of(c, c["id"], day, kd, run_day)
            pl.rows.append(row)
            work.append(row)
    return pl


# ------------------------------------------------------------------ 校验和写入
def parse_lines(text):
    rows, errs = [], []
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except ValueError as e:
            errs.append(f"第 {i} 行不是合法 JSON：{e}")
            continue
        if isinstance(d, dict):
            d["_line"] = i
            rows.append(d)
        else:
            errs.append(f"第 {i} 行不是对象")
    return rows, errs


def dumps(row):
    return json.dumps(row, ensure_ascii=False)


def registry_file(explicit=None):
    """校验用的名册：显式给的 > 环境变量 SKEL_REGISTRY（和 skel/registry.py 同一个口径）> money.find_registry 的默认找法。"""
    if explicit:
        return explicit
    e = os.environ.get("SKEL_REGISTRY")
    if e and e.strip() and e.strip().lower() not in R.OFF_WORDS:
        return e
    return None


def validate(money_rows, acct_rows, registry_path=None):
    """money.py 同一套校验（字段、枚举、related、卡尾号、敏感值扫描），返回 money.Report。money_rows 要带 _line。"""
    rep = M.Report()
    money_rows = [dict(r, _line=r.get("_line", i + 1)) for i, r in enumerate(money_rows)]
    acct_rows = [dict(a, _line=a.get("_line", i + 1)) for i, a in enumerate(acct_rows)]
    reg = M.Registry(M.find_registry(registry_file(registry_path)), rep)
    allow = {a["identifier"] for a in acct_rows if a.get("kind") == "电费户" and isinstance(a.get("identifier"), str)}
    for fname, rows in (("money.jsonl", money_rows), ("accounts.jsonl", acct_rows)):
        for d in rows:
            for path, s in M.walk_strings(d):
                M.scan_secrets(s, f"{fname}:{d.get('_line', '?')}({d.get('id', '?')}).{path}", rep, allow)
    M.check_money(money_rows, reg, acct_rows, rep)
    M.check_accounts(acct_rows, reg, rep)
    return rep


def read_table(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


def groups_of(new_rows):
    """新行里互相 related 的连成一组（一起写、一起不写）。"""
    by = {r["id"]: r for r in new_rows}
    seen, out = set(), []
    for r in new_rows:
        if r["id"] in seen:
            continue
        stack, g = [r["id"]], []
        while stack:
            i = stack.pop()
            if i in seen or i not in by:
                continue
            seen.add(i)
            g.append(i)
            stack += by[i].get("related", [])
        out.append(g)
    return out


def check_and_select(pl, ctx, money_path, registry_path=None, raw=None):
    """现有表本身先校验：有 ERROR 一行都不写。再把新行逐组加进去校验，有 ERROR 的那组丢掉。返回 (要写的行, 被丢的 [(id, 原因)], 表本身的 ERROR 列表)。
    raw = 计算候选时读到的那份字节（给了就按它校验，写的时候再确认文件还是这份）。"""
    raw = read_table(money_path) if raw is None else raw
    base_rows, jerr = parse_lines(raw.decode("utf-8", "replace"))
    rep0 = validate(base_rows, ctx.accts.rows, registry_path)
    base_err = jerr + rep0.errors
    if base_err:
        return [], [], base_err
    keep, dropped = [], []
    for g in groups_of(pl.rows):
        rows = [r for r in pl.rows if r["id"] in g]
        trial = [dict(r, _line=len(base_rows) + len(keep) + i + 1) for i, r in enumerate(keep + rows)]
        rep = validate(base_rows + trial, ctx.accts.rows, registry_path)
        if rep.errors:
            dropped.append((g, rep.errors[:3]))
        else:
            keep += rows
    return keep, dropped, []


def can_write():
    """能不能真写钱表：设了 SKEL_MONEY_READONLY=1 就只算不写（想让另一台只读的电脑跑本脚本时用）。"""
    return os.environ.get("SKEL_MONEY_READONLY") != "1"


def append_rows(path, rows, expect):
    """追加写：旧字节原样在前，新行接在末尾；临时文件 + os.replace；写前确认文件还是读的时候那样，写后回读核对。返回新的全部字节。"""
    os.makedirs(os.path.dirname(lock_path()), exist_ok=True)
    with open(lock_path(), "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        cur = read_table(path)
        if cur != expect:
            raise RuntimeError("钱表在我们读完之后被别人改了，这次不写（下一轮再来）")
        sep = b"" if (not cur or cur.endswith(b"\n")) else b"\n"
        new = cur + sep + ("\n".join(dumps(r) for r in rows) + "\n").encode("utf-8")
        tmp = f"{path}.tmp-{os.getpid()}"
        try:
            with open(tmp, "wb") as f:
                f.write(new)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(tmp, os.stat(path).st_mode & 0o7777)
            except OSError:
                pass
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        back = read_table(path)
        if back != new or not back.startswith(cur):
            raise RuntimeError("写完回读和预期不一致（请检查 data/money/money.jsonl）")
        return new


# ------------------------------------------------------------------ 报告
def render_report(pl, result, days):
    L = [f"# 钱表自动录入 {days[-1]}{'（含 ' + '、'.join(days[:-1]) + '）' if len(days) > 1 else ''}", ""]
    L.append(f"结果：{result}")
    L.append("")
    L.append(f"## 写入 {len(pl.rows_written)} 行")
    for r in pl.rows_written:
        L.append(f"- {r['id']} {r['date']} {r['time']} {r['direction']} {fmt_amt(r['amount'])} 元 {r['from']} → {r['to']}｜{r['status']}｜把握 {r['confidence']}｜为了：{r['for']}")
    if not pl.rows_written:
        L.append("- （无）")
    for title, items in (("已有的（没重复写）", [f"{a} ≈ {b}" for a, b in pl.dups]), ("暂不写（等条件）", pl.held), ("问题（要人看）", pl.problems),
                         ("建议人工改的状态", pl.suggest), ("跳过（不是一笔钱）", pl.skipped), ("没认出来的账务短信", pl.unparsed), ("运行说明", pl.notes + ([pl.llm] if pl.llm else []))):
        L += ["", f"## {title}"] + ([f"- {x}" for x in items] or ["- （无）"])
    return "\n".join(L) + "\n"


def write_report(pl, result, days):
    d = report_dir()
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{days[-1]}.md")
    tmp = p + f".tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(render_report(pl, result, days))
    os.replace(tmp, p)
    return p


# ------------------------------------------------------------------ 入口
def load_ctx():
    """读钱表、账户表、名册，各读一次。钱表的字节记在 ctx.raw：去重用的是这一份，校验用的是这一份，写之前也确认文件还是这一份。"""
    mp, ap = M.table_paths()
    raw = read_table(mp)
    m_rows, _ = parse_lines(raw.decode("utf-8", "replace"))
    a_rows, _ = parse_lines(read_table(ap).decode("utf-8", "replace"))
    ctx = Ctx(m_rows, a_rows)
    ctx.raw = raw
    return ctx, mp, ap


def day_list(day, back):
    d = dt.date.fromisoformat(day)
    return [(d - dt.timedelta(days=k)).isoformat() for k in range(back, -1, -1)]


def run(day, back=0, write=False, use_llm=False, llm_run=None, ctx=None, registry_path=None):
    """返回 (退出码, Plan)。ctx 给了就用（测试）；否则读真表。"""
    if ctx is None:
        ctx, mp, ap = load_ctx()
    else:
        mp, ap = M.table_paths()
    days = day_list(day, back)
    pl = plan_days(days, ctx, run_day=day, use_llm=use_llm, llm_run=llm_run)
    pl.rows_written = []
    code, result = 0, "只算没写（dry-run）"
    enabled = False                                                       # 真的有资格写（开关开着、没设只读）：报告也只在这时写
    if write:
        if not features.on("money_write"):
            result = "开关 money_write 关着：只算没写"
        elif not can_write():
            result = "SKEL_MONEY_READONLY=1（只读）：只算没写"
        elif not pl.rows:
            enabled = True
            result = "没有新行要写"
        else:
            enabled = True
            expect = ctx.raw if ctx.raw is not None else read_table(mp)
            keep, dropped, base_err = check_and_select(pl, ctx, mp, registry_path, raw=expect)
            if base_err:
                pl.problems.append("钱表本身已有校验错误，这次一行都不写：" + "；".join(base_err[:3]))
                code, result = 3, "表本身有 ERROR，没写"
            else:
                for g, errs in dropped:
                    pl.problems.append(f"新行 {'、'.join(g)} 校验不过，没写：" + "；".join(errs))
                if dropped:
                    code = 3
                if keep:
                    try:
                        append_rows(mp, keep, expect)
                        pl.rows_written = keep
                        result = f"写入 {len(keep)} 行" + (f"，{sum(len(g) for g, _ in dropped)} 行校验不过没写" if dropped else "")
                    except (RuntimeError, OSError) as e:
                        pl.problems.append(str(e))
                        code, result = 3, "没写成"
                else:
                    result = "没有能写的行" + ("（校验都没过）" if dropped else "")
    if enabled and pl.need_human and code == 0:
        code, result = 3, result + "；有暂时写不了、要人处理的行（见问题）"
        pl.problems += pl.need_human
    if enabled and (pl.rows or pl.problems or pl.held or pl.dups or pl.skipped or pl.unparsed):
        try:
            write_report(pl, result, days)
        except OSError as e:
            pl.notes.append(f"报告没写成：{e}")
    return code, pl, result


def main(argv=None):
    ap = argparse.ArgumentParser(description="钱表自动录入：短信 + 微信转账 → 候选行 → 去重 → 校验 → 追加")
    ap.add_argument("--day", required=True)
    ap.add_argument("--back", type=int, default=0, help="连前面几天一起看（第二次机会）")
    ap.add_argument("--write", action="store_true", help="真写（还要 features.json 的 money_write 开着）")
    ap.add_argument("--llm", action="store_true", help="用途再让 haiku 补（也可由 features 的 money_llm 打开）")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--features", help="临时打开 skel/features.json 里的开关（逗号分隔），不改文件")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    features.set_cli(a.features)
    if not os.path.isdir(line_root()):
        print(f"数据目录不在（{line_root()} 不存在），跳过")
        return 2
    mp0, _ap0 = M.table_paths()
    if mp0 is None:
        print("没配知识库（paths.vault）：钱表在 <知识库>/data/money/money.jsonl，没有知识库就没有钱表可补，跳过（要用就先配 paths.vault、建好账户表）")
        return 2
    use_llm = (a.llm or features.on("money_llm")) and not a.no_llm
    code, pl, result = run(a.day, a.back, a.write, use_llm)
    if a.json:
        print(json.dumps(dict(code=code, result=result, **pl.as_dict(), rows_written=[r["id"] for r in pl.rows_written]), ensure_ascii=False, indent=1, default=str))
    else:
        print(render_report(pl, result, pl.days).rstrip())
        print(f"\n钱表自动录入：{result}；候选新行 {len(pl.rows)}，已有 {len(pl.dups)}，暂不写 {len(pl.held)}，问题 {len(pl.problems)}")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print(f"钱表自动录入出错：{type(e).__name__}: {str(e)[:200]}")
        sys.exit(1)
