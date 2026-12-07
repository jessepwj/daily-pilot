#!/usr/bin/env python3
"""money —— 钱和账户两张表的校验和查询（2026-10-20 第 8 步上线）。

两张表是正本：<知识库>/data/money/money.jsonl、<知识库>/data/accounts/accounts.jsonl（AGENTS.md「固定字段的正本在 data/」）。
只由 Mac 上的个人记录整理写，Windows 只读；改之前、改之后都跑一遍本脚本，ERROR 要为 0。
新转账每晚由 skel/sms_money.py 自动补（开关 skel/features.json 的 money_write，默认关；夜里整天那次整理在写回之后跑）：只往末尾追加、写之前用本脚本同一套校验，
自动写的行 source 以「自动·」开头、note 以「自动录入」开头；用途找不到的 for 写「不详」、把握「低」，等本人回答或人工补。

用法（在 scripts 下）：
    python3 -m skel.money                    # 校验 + 汇总
    python3 -m skel.money --who 赵工          # 某个人（名字/别名/语音错字/p-编号）的所有钱和账户
    python3 -m skel.money --owe              # 还没办完的：待付、未定、约定
    python3 -m skel.money --account 4791     # 户号/卡尾号/名字里含这个词的账户（答「这个户号是谁的」）
    python3 -m skel.money --dir DIR --registry PATH --scan-md   # 换目录（DIR 下放 money.jsonl 和 accounts.jsonl）；顺带扫 DIR 下的 md
退出码：0 = 没有 ERROR；1 = 有 ERROR（WARN 不影响退出码）。本脚本只读，不写任何文件。

校验项（ERROR）：
  money：id 格式 M日期-序号且唯一、id 的日期和 date 一致；date ≥ 2026-10-01、time=HH:MM；
         amount 是正数，或为 null 且 amount_known=false 并写了 note；枚举字段取值；
         from/to 是「p-NNNN 名字」且在名册里对得上，或 org:/unknown: 开头；
         related 指向的编号存在、互相指回、同一件事（event）；evidence 非空；
         银行短信里引用的「尾号NNNN」在 accounts 里有对应的卡。
  accounts：id 格式 ANNN 且唯一；owner 对得上名册；identifier 按种类的格式（卡只能是 ***NNNN；电费户 13 位户号 + postal；
         手机号写 139****2468 这种掩码或完整 11 位都行（手机号、邮箱不用遮）；renew 是日期或 null；evidence 非空。
  敏感值（两张表所有字段）：银行卡全号（连续或分段）、长数字串（身份证号、卡号一类；只放行 accounts 里电费户的户号，11 位手机号不算）、
         密码/口令/验证码字样、授权链接参数、长随机串。手机号、邮箱可以明文，不拦。

给 query.py 用的只读接口（第 8 步接线，文件靠后「查询接口」一节）：
    enabled() / table_paths() / read_tables()   读两张表；SKEL_MONEY=off（或 0/none/no/false）= 当没有这两张表；SKEL_MONEY_DIR=DIR（DIR 下放 money.jsonl 和 accounts.jsonl）换地方，测试用
    select(...)                                 按人（p-编号）、关键词、没办完、某一天、天数窗口挑行
    money_line / account_line / money_brief / account_brief   一行一条的文字和 --json 用的字典
只用标准库、没有副作用（import 它不读文件、不写文件）；表缺失、读不出、一行都没有，read_tables 返回 None，调用方当没有。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
def _cfg_vault():
    """配置里的知识库根（paths.vault）；没配或读不了配置 = None（钱和账户两张表在知识库里，没知识库 = 没有这两张表）。"""
    try:
        sc = str(HERE.parent)
        if sc not in sys.path:
            sys.path.insert(0, sc)
        import prconfig
        return Path(prconfig.path("paths.vault")) if prconfig.path("paths.vault") else None
    except Exception:  # noqa: BLE001
        return None


VAULT = _cfg_vault()
MONEY_PATH = VAULT / "data" / "money" / "money.jsonl" if VAULT else None
ACCOUNTS_PATH = VAULT / "data" / "accounts" / "accounts.jsonl" if VAULT else None

DIRECTIONS = {"付出", "收入", "代付", "转交"}
STATUSES = {"已付", "待付", "已退", "未定"}
KINDS = {"转账", "约定"}
CURRENCIES = {"CNY", "USD"}
CONFIDENCES = {"高", "中", "低"}
TAGS = {"业务", "个人", "生活", "基础设施"}
ACCOUNT_KINDS = {"电费户", "银行卡", "Claude 账号", "中转站", "订阅", "云服务", "话费账户", "平台账号", "设备"}
MONEY_REQUIRED = ["id", "date", "time", "amount", "currency", "direction", "from", "to", "for", "status",
                  "related", "evidence", "source", "kind", "event", "confidence"]
ACCOUNT_REQUIRED = ["id", "kind", "name", "owner", "identifier", "where", "cost", "renew", "status", "evidence"]
START_DATE = "2026-10-01"
ME = "p-0001"

RE_PERSON = re.compile(r"^(p-\d{4})(?:\s+(.*))?$")
RE_MONEY_ID = re.compile(r"^M(\d{8})-(\d{2})$")
RE_ACCT_ID = re.compile(r"^A\d{3}$")
RE_PHONE = re.compile(r"(?<!\d)(?:\+?86[\s-]?)?1[3-9]\d{9}(?!\d)")          # 手机号：2026-10-21 起不拦、不遮；只用来把它从「长数字」检查里摘出去
RE_PHONE_RUN = re.compile(r"(?:86)?1[3-9]\d{9}")                              # 整串连续数字恰好是手机号（可带 86 前缀）
RE_CARD_SPLIT = re.compile(r"(?<!\d)(?:\d{4}[\s-]){3,}\d{2,4}(?!\d)|(?<!\d)1[3-9]\d[\s-]\d{4}[\s-]\d{4}(?:[\s-]\d{3,4})+(?!\d)")   # 分段卡号；第二支：手机号形状的 3-4-4 后面还连着数字组（3-4-4-4 写法的卡号），手机号单独分段写不算（2026-10-21）
RE_LONG_DIGITS = re.compile(r"\d{11,}")
RE_SECRET_WORDS = re.compile(r"密码|口令|验证码|校验码|动态码|passwd|password|secret|private[_ ]?key", re.I)
RE_SECRET_ASSIGN = re.compile(r"(api[_-]?key|token|authorization)\s*[:=]\s*\S{6,}", re.I)
RE_SK = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}|\bBearer\s+\S{8,}|\beyJ[A-Za-z0-9_\-]{10,}")
RE_AUTH_URL = re.compile(r"oauth/authorize|code_challenge|client_id=|https?://\S+[?&](?:code|token|key|sig|signature)=", re.I)
RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")      # 邮箱：2026-10-21 起不拦、不遮；只用来把它从「长数字」「长随机串」检查里摘出去
RE_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-]{28,}")
LONG_TOKEN_OK = re.compile(r"^(om_x100b[0-9a-f]+|web-\d+|manual-\d{8}-\d+)$")


class Report:
    def __init__(self):
        self.errors: list[str] = []
        self.warns: list[str] = []

    def err(self, msg):
        self.errors.append(msg)

    def warn(self, msg):
        self.warns.append(msg)


def load_jsonl(path: Path, rep: Report):
    rows = []
    if not path.exists():
        rep.err(f"{path.name}: 文件不存在")
        return rows
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError as e:
            rep.err(f"{path.name}:{i}: 不是合法 JSON：{e}")
            continue
        if not isinstance(d, dict):
            rep.err(f"{path.name}:{i}: 不是对象")
            continue
        d["_line"] = i
        rows.append(d)
    return rows


def find_registry(arg: str | None) -> Path | None:
    cands = []
    if arg:
        cands.append(Path(arg))
    if VAULT:
        cands.append(VAULT / "data" / "people" / "registry.jsonl")
    for c in cands:
        if c.exists():
            return c
    return None


class Registry:
    def __init__(self, path: Path | None, rep: Report):
        self.by_id: dict[str, dict] = {}
        self.names: dict[str, set[str]] = collections.defaultdict(set)   # 名字/别名/错字 -> id 集合
        if path is None:
            rep.err("找不到人物名册 registry.jsonl（--registry 指定）")
            return
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            self.by_id[d["id"]] = d
            for n in [d["name"]] + list(d.get("aliases", [])) + list(d.get("asr_variants", [])):
                self.names[n].add(d["id"])

    def labels(self, pid: str) -> set[str]:
        d = self.by_id.get(pid)
        if not d:
            return set()
        return {d["name"], *d.get("aliases", []), *d.get("asr_variants", [])}

    def lookup(self, text: str) -> list[str]:
        t = text.strip()
        if t in self.by_id:
            return [t]
        ids = set(self.names.get(t, set()))
        if not ids:                       # 退一步：子串（只在唯一命中时才认）
            hit = {pid for n, s in self.names.items() if len(n) >= 2 and (n in t or t in n) for pid in s}
            ids = hit if len(hit) == 1 else set()
        return sorted(ids)


def check_person_ref(val, field, reg: Registry, rep: Report, where: str, strict_name=True, allow_empty=False):
    """owner/from/to：p-NNNN 名字 | org:xxx | unknown:xxx。返回 p-id 或 None。"""
    if val in (None, ""):
        if not allow_empty:
            rep.err(f"{where}: {field} 为空")
        return None
    if not isinstance(val, str):
        rep.err(f"{where}: {field} 不是字符串")
        return None
    if val.startswith(("org:", "unknown:")):
        if len(val.split(":", 1)[1].strip()) < 2:
            rep.err(f"{where}: {field}「{val}」冒号后面没有内容")
        return None
    m = RE_PERSON.match(val)
    if not m:
        if strict_name:
            rep.err(f"{where}: {field}「{val}」格式应为「p-NNNN 名字」或 org:/unknown: 开头")
        return None
    pid, rest = m.group(1), (m.group(2) or "").strip()
    if pid not in reg.by_id:
        rep.err(f"{where}: {field}「{val}」编号不在名册里")
        return None
    if rest:
        labels = reg.labels(pid)
        if not any(rest.startswith(l) for l in labels):
            (rep.err if strict_name else rep.warn)(f"{where}: {field}「{val}」名字和名册里的 {pid} {reg.by_id[pid]['name']} 对不上")
    return pid


RE_MSG_ID = re.compile(r"web-\d{10,}|manual-\d{8}-\d+|om_x100b[0-9a-f]+")


def scan_secrets(text: str, where: str, rep: Report, allow_digits: set[str], words: bool = True):
    t = RE_MSG_ID.sub("〔消息编号〕", text)      # answers.jsonl 的消息编号不是密钥
    for d in allow_digits:
        t = t.replace(d, "〔户号〕")
    if RE_CARD_SPLIT.search(t):                  # 分段卡号先查：下面把手机号摘掉以后再查就晚了
        rep.err(f"{where}: 出现疑似银行卡全号（分段数字）")
    # 手机号、邮箱可以明文（本人 2026-10-21）：先摘成占位，免得被后面「11 位连续数字」「长随机串」两条当成卡号、身份证号、密钥。
    # 摘邮箱在摘手机号前面（QQ 邮箱、手机号@163.com 的前半截是纯数字）。卡号、身份证号（11 位以上连续数字）、密码字样、令牌、授权链接照旧拦。
    tn = RE_PHONE.sub("〔手机号〕", RE_EMAIL.sub("〔邮箱〕", t))
    for m in RE_LONG_DIGITS.finditer(tn):
        rep.err(f"{where}: 出现 {len(m.group(0))} 位连续数字（户号以外不允许）：{m.group(0)[:3]}…")
    if words and RE_SECRET_WORDS.search(t):
        rep.err(f"{where}: 出现密码/口令/验证码字样")
    if RE_SECRET_ASSIGN.search(t) or RE_SK.search(t):
        rep.err(f"{where}: 出现疑似密钥/令牌")
    if RE_AUTH_URL.search(t):
        rep.err(f"{where}: 出现授权链接参数")
    for m in RE_LONG_TOKEN.finditer(tn):
        if not LONG_TOKEN_OK.match(m.group(0)):
            rep.err(f"{where}: 出现长随机串 {m.group(0)[:8]}…（疑似密钥）")


def walk_strings(obj, prefix=""):
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{prefix}[{i}]")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k == "_line":
                continue
            yield from walk_strings(v, f"{prefix}.{k}" if prefix else k)


def valid_date(s):
    try:
        dt.date.fromisoformat(s)
        return True
    except (TypeError, ValueError):
        return False


def check_evidence(d, where, rep):
    ev = d.get("evidence")
    if not isinstance(ev, list) or not ev:
        rep.err(f"{where}: evidence 为空（必须是非空列表）")
        return
    for i, e in enumerate(ev):
        if not isinstance(e, str) or len(e.strip()) < 8:
            rep.err(f"{where}: evidence[{i}] 太短或不是字符串")


def check_money(rows, reg, accts, rep):
    ids = {}
    for d in rows:
        w = f"money.jsonl:{d['_line']}({d.get('id','?')})"
        for k in MONEY_REQUIRED:
            if k not in d:
                rep.err(f"{w}: 缺字段 {k}")
        i = d.get("id", "")
        m = RE_MONEY_ID.match(i) if isinstance(i, str) else None
        if not m:
            rep.err(f"{w}: id 应为 M日期-序号（如 M20261014-03）")
        else:
            if i in ids:
                rep.err(f"{w}: id 重复，另一处在第 {ids[i]} 行")
            ids[i] = d["_line"]
            if d.get("date") and m.group(1) != d["date"].replace("-", ""):
                rep.err(f"{w}: id 里的日期和 date 不一致")
        if not valid_date(d.get("date")):
            rep.err(f"{w}: date 不是 YYYY-MM-DD")
        elif d["date"] < START_DATE:
            rep.err(f"{w}: date 早于范围起点 {START_DATE}")
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(d.get("time", ""))):
            rep.err(f"{w}: time 应为 HH:MM")
        a = d.get("amount")
        if a is None:
            if d.get("amount_known") is not False or not str(d.get("note", "")).strip():
                rep.err(f"{w}: amount 为 null 时必须 amount_known=false 并写 note 说明为什么没有金额")
        elif isinstance(a, bool) or not isinstance(a, (int, float)) or a <= 0:
            rep.err(f"{w}: amount 必须是正数，现在是 {a!r}")
        elif d.get("amount_known") is False:
            rep.err(f"{w}: 有金额却标了 amount_known=false")
        for k, allowed in [("currency", CURRENCIES), ("direction", DIRECTIONS), ("status", STATUSES),
                           ("kind", KINDS), ("confidence", CONFIDENCES)]:
            if d.get(k) not in allowed:
                rep.err(f"{w}: {k}「{d.get(k)}」不在 {sorted(allowed)} 里")
        if d.get("tag") is not None and d["tag"] not in TAGS:
            rep.err(f"{w}: tag「{d['tag']}」不在 {sorted(TAGS)} 里")
        f = check_person_ref(d.get("from"), "from", reg, rep, w)
        t = check_person_ref(d.get("to"), "to", reg, rep, w)
        if d.get("from") and d.get("from") == d.get("to"):
            rep.err(f"{w}: from 和 to 相同")
        if not str(d.get("for", "")).strip():
            rep.err(f"{w}: for 为空（不知道就写「不详」）")
        if d.get("confidence") != "高" and not (str(d.get("note", "")).strip() or "推断" in str(d.get("for", "")) or "不详" in str(d.get("for", ""))):
            rep.warn(f"{w}: 把握不是「高」，建议在 note 或 for 里写明哪一项是推断")
        if d.get("kind") == "约定" and not (d.get("cycle") or d.get("status") == "未定"):
            rep.warn(f"{w}: 约定类建议写 cycle（每月/每号每月…）或 status=未定")
        check_evidence(d, w, rep)
        if not str(d.get("source", "")).strip():
            rep.err(f"{w}: source 为空")
    # related：存在、互相指回、同一件事
    by_id = {d["id"]: d for d in rows if isinstance(d.get("id"), str)}
    for d in rows:
        w = f"money.jsonl:{d['_line']}({d.get('id','?')})"
        rel = d.get("related", [])
        if not isinstance(rel, list):
            rep.err(f"{w}: related 应为列表")
            continue
        for r in rel:
            if r == d["id"]:
                rep.err(f"{w}: related 指向自己")
            elif r not in by_id:
                rep.err(f"{w}: related 指向不存在的 {r}")
            else:
                if d["id"] not in by_id[r].get("related", []):
                    rep.err(f"{w}: related 的 {r} 没有指回 {d['id']}")
                if by_id[r].get("event") != d.get("event"):
                    rep.err(f"{w}: related 的 {r} 不是同一件事（event 不同）")
    # 同一件事（event）里，没写 related 的行也要提醒
    ev_groups = collections.defaultdict(list)
    for d in rows:
        ev_groups[d.get("event")].append(d)
    for ev, g in ev_groups.items():
        if len(g) > 1:
            for d in g:
                others = {x["id"] for x in g if x is not d}
                if not others <= set(d.get("related", [])):
                    rep.warn(f"money.jsonl({d['id']}): event「{ev}」有 {len(g)} 行，related 没有写全")
    # 转交链：这件事里全是「转交」时，进出本人的钱应相等
    for ev, g in ev_groups.items():
        tr = [d for d in g if d.get("kind") == "转账" and d.get("status") == "已付" and isinstance(d.get("amount"), (int, float))]
        if tr and all(d["direction"] == "转交" for d in tr):
            inn = sum(d["amount"] for d in tr if str(d["to"]).startswith(ME))
            out = sum(d["amount"] for d in tr if str(d["from"]).startswith(ME))
            if abs(inn - out) > 0.005:
                rep.warn(f"event「{ev}」转交进 {inn:.2f} ≠ 出 {out:.2f}")
    # 同一时刻同金额同双方的重复
    seen = {}
    for d in rows:
        if isinstance(d.get("amount"), (int, float)):
            k = (d["date"], d["time"], d["amount"], d["from"], d["to"], d["kind"])
            if k in seen:
                rep.err(f"money.jsonl({d['id']}): 和 {seen[k]} 是同时刻同金额同双方的重复记录，请合成一笔")
            seen[k] = d["id"]
    # 银行短信里的卡尾号必须在 accounts 里有卡
    card_tails = {a["identifier"][-4:] for a in accts if a.get("kind") == "银行卡" and isinstance(a.get("identifier"), str)}
    for d in rows:
        for e in d.get("evidence", []):
            for tail in re.findall(r"尾号(\d{4})卡|账户(\d{4})，", e):
                tl = tail[0] or tail[1]
                if tl and tl not in card_tails:
                    rep.err(f"money.jsonl({d['id']}): evidence 提到卡尾号 {tl}，accounts 里没有这张卡")
    return by_id


def check_accounts(rows, reg, rep):
    ids = {}
    for d in rows:
        w = f"accounts.jsonl:{d['_line']}({d.get('id','?')})"
        for k in ACCOUNT_REQUIRED:
            if k not in d:
                rep.err(f"{w}: 缺字段 {k}")
        i = d.get("id", "")
        if not (isinstance(i, str) and RE_ACCT_ID.match(i)):
            rep.err(f"{w}: id 应为 ANNN")
        elif i in ids:
            rep.err(f"{w}: id 重复")
        else:
            ids[i] = d["_line"]
        if d.get("kind") not in ACCOUNT_KINDS:
            rep.warn(f"{w}: kind「{d.get('kind')}」不在已知种类 {sorted(ACCOUNT_KINDS)} 里（新种类请先加进来）")
        check_person_ref(d.get("owner"), "owner", reg, rep, w)
        for k in ("user", "payer"):
            if d.get(k):
                check_person_ref(d[k], k, reg, rep, w, strict_name=False, allow_empty=True)
        ident = d.get("identifier", "")
        if not str(ident).strip():
            rep.err(f"{w}: identifier 为空（没有就写「（不记）」类说明）")
        kind = d.get("kind")
        if kind == "银行卡" and not re.fullmatch(r"\*{3}\d{4}", str(ident)):
            rep.err(f"{w}: 银行卡 identifier 只能是 ***NNNN（尾号）")
        if kind == "电费户":
            if not re.fullmatch(r"\d{13}", str(ident)):
                rep.err(f"{w}: 电费户 identifier 应是 13 位户号明文")
            if not str(d.get("postal", "")).strip():
                rep.err(f"{w}: 电费户必须写 postal（用哪处房子；字段不叫 address）")
        if kind == "话费账户" and not re.fullmatch(r"\d{3}\*{4}\d{4}|1[3-9]\d{9}", str(ident)):
            rep.err(f"{w}: 话费账户 identifier 只能是 139****2468 这种掩码，或完整的 11 位手机号（手机号可以明文）")
        if "address" in d:
            rep.err(f"{w}: 字段不要叫 address（已被页面编号占用），用 postal")
        r = d.get("renew")
        if r is not None and not valid_date(r):
            rep.err(f"{w}: renew 应为 YYYY-MM-DD 或 null")
        if d.get("confidence") not in (None, *CONFIDENCES):
            rep.err(f"{w}: confidence 不合法")
        check_evidence(d, w, rep)
        if r and not str(d.get("renew_note", "")).strip():
            rep.warn(f"{w}: 写了 renew 但没有 renew_note（日期怎么来的、是不是推断）")


def fmt(x):
    return f"{x:,.2f}"


def summarize(money, accts, reg, only_cny=True):
    done_all = [d for d in money if d["kind"] == "转账" and d["status"] == "已付" and isinstance(d.get("amount"), (int, float))]
    done = [d for d in done_all if d["confidence"] != "低"]
    low = [d for d in done_all if d["confidence"] == "低"]
    print("\n== 汇总（只算 kind=转账 且 status=已付、有金额的；币种分开）==")
    print(f"money {len(money)} 行（转账 {sum(1 for d in money if d['kind']=='转账')}，约定 {sum(1 for d in money if d['kind']=='约定')}）；"
          f"accounts {len(accts)} 行")
    print("按把握：" + "，".join(f"{k} {v}" for k, v in collections.Counter(d['confidence'] for d in money).items()))
    print("按状态：" + "，".join(f"{k} {v}" for k, v in collections.Counter(d['status'] for d in money).items()))
    unk = [d["id"] for d in money if d.get("amount") is None]
    print(f"没有金额的 {len(unk)} 行：{', '.join(unk) if unk else '无'}")

    print("低把握的 %d 笔不计入下面的合计：%s" % (len(low), "；".join(f"{d['id']} {d['amount']:,.2f}" for d in low) or "无"))
    print("\n-- 按人（对方）：本人付出 / 本人收入 / 转交（经本人手）/ 代付（本人还别人垫的）--")
    per = collections.defaultdict(lambda: collections.defaultdict(float))
    for d in done:
        if d["currency"] != "CNY":
            continue
        other = d["to"] if d["from"].startswith(ME) else d["from"]
        if d["from"].startswith(ME) or d["to"].startswith(ME):
            per[other][d["direction"] + ("·进" if d["to"].startswith(ME) else "·出")] += d["amount"]
        else:
            per[other + "（非本人）"][d["direction"]] += d["amount"]
    for who in sorted(per, key=lambda w: -sum(per[w].values())):
        parts = "，".join(f"{k} {fmt(v)}" for k, v in sorted(per[who].items()))
        print(f"  {who:28s} {parts}")

    print("\n-- 按事（event）--")
    ev = collections.defaultdict(lambda: collections.defaultdict(float))
    ev_rows = collections.defaultdict(list)
    for d in money:
        ev_rows[d["event"]].append(d["id"])
    for d in done:
        if d["direction"] == "转交":
            sign = "转交进" if d["to"].startswith(ME) else "转交出"
        else:
            sign = "收入" if d["to"].startswith(ME) else "付出"
        ev[d["event"]][f"{sign}/{d['currency']}"] += d["amount"]
    for e in sorted(ev_rows):
        parts = "，".join(f"{k} {fmt(v)}" for k, v in sorted(ev[e].items())) or "（无已付有金额的行）"
        print(f"  {e:26s} [{','.join(i[-11:] for i in ev_rows[e])}] {parts}")

    tot_in = sum(d["amount"] for d in done if d["currency"] == "CNY" and d["direction"] in ("收入",) and d["to"].startswith(ME))
    tot_out = sum(d["amount"] for d in done if d["currency"] == "CNY" and d["direction"] in ("付出", "代付") and d["from"].startswith(ME))
    tot_pass = sum(d["amount"] for d in done if d["currency"] == "CNY" and d["direction"] == "转交" and d["from"].startswith(ME))
    print(f"\n本人 CNY：收入 {fmt(tot_in)}（含工资 4,522.85）、付出+代付 {fmt(tot_out)}、转交出去 {fmt(tot_pass)}（转交不算成本）")
    by_tag = collections.defaultdict(float)
    for d in done:
        if d["currency"] == "CNY" and d["from"].startswith(ME) and d["direction"] in ("付出", "代付"):
            by_tag[d.get("tag", "?")] += d["amount"]
    print("  付出按 tag：" + "，".join(f"{k} {fmt(v)}" for k, v in sorted(by_tag.items())))

    print("\n-- 账户：续期日历 --")
    for a in sorted((a for a in accts if a.get("renew")), key=lambda a: a["renew"]):
        print(f"  {a['renew']}  {a['id']} {a['name']}  — {a.get('renew_note','')[:60]}")
    print("\n-- 账户：按种类 --")
    for k, v in collections.Counter(a["kind"] for a in accts).items():
        print(f"  {k}: {v}")


def show_owe(money, reg):
    print("\n== 还没办完的（待付 / 未定 / 约定）==")
    for d in money:
        if d["status"] in ("待付", "未定") or d["kind"] == "约定":
            amt = "金额未定" if d.get("amount") is None else f"{fmt(d['amount'])} {d['currency']}" + (f"/{d['cycle']}" if d.get("cycle") else "")
            print(f"  {d['id']} {d['date']} {d['from']} → {d['to']}  {amt}  [{d['status']}/{d['kind']}]  {d['for'][:60]}")


def show_who(name, money, accts, reg):
    ids = reg.lookup(name)
    if not ids:
        print(f"名册里认不出「{name}」")
        return
    for pid in ids:
        print(f"\n== {pid} {reg.by_id[pid]['name']} ==")
        for d in money:
            if d["from"].startswith(pid) or d["to"].startswith(pid):
                amt = "金额不详" if d.get("amount") is None else f"{fmt(d['amount'])} {d['currency']}"
                print(f"  {d['id']} {d['date']} {d['time']}  {d['from']} → {d['to']}  {amt}  {d['direction']}/{d['status']}/{d['kind']}")
                print(f"      为了：{d['for']}")
                print(f"      证据：{d['evidence'][0][:110]}")
        for a in accts:
            if any(str(a.get(k, "")).startswith(pid) for k in ("owner", "user", "payer")):
                role = "、".join(r for r, k in [("户主", "owner"), ("使用", "user"), ("出钱", "payer")] if str(a.get(k, "")).startswith(pid))
                print(f"  账户 {a['id']} {a['name']}（{role}）  标识 {a['identifier'][:40]}  状态 {a['status'][:30]}")


def show_account(q, accts):
    hit = [a for a in accts if q in json.dumps(a, ensure_ascii=False)]
    if not hit:
        print(f"账户里没有含「{q}」的")
    for a in hit:
        print(f"\n{a['id']} [{a['kind']}] {a['name']}\n  户主 {a['owner']}  使用 {a.get('user') or '-'}  出钱 {a.get('payer') or '-'}"
              f"\n  标识 {a['identifier']}  地址 {a.get('postal') or '-'}\n  放在/给谁用：{a['where']}\n  费用：{a['cost']}\n  续期：{a.get('renew') or '无'} {a.get('renew_note','')}"
              f"\n  状态：{a['status']}\n  证据：{a['evidence'][0][:120]}")


# ---------------------------------------------------------------- 查询接口（给 skel/query.py 用，只读；错了一律安静返回空，不抛）
ENV_OFF = "SKEL_MONEY"
ENV_DIR = "SKEL_MONEY_DIR"
OFF_WORDS = ("off", "0", "none", "no", "false")
RE_PID = re.compile(r"^(p-\d{4,})(?=\s|$)")
RE_GRID = re.compile(r"(?<!\d)\d{11,}(?!\d)")                  # 显示前的最后一道遮罩：11 位以上连续数字（卡号、身份证号；11 位手机号放行）
RE_UTIL_ACCT = re.compile(r"510\d{10}")                           # 13 位、510 开头的国网户号放行
OPEN_STATUSES = ("待付", "未定")
LINE_FOR = 70                                                     # 「为了」在一行里最多这么多字
LINE_STATUS = 40


def enabled() -> bool:
    """SKEL_MONEY=off 等 = 关（回滚、对照改前改后用）。"""
    v = os.environ.get(ENV_OFF)
    return not (v is not None and v.strip().lower() in OFF_WORDS)


def table_paths(vault=None):
    """(money.jsonl, accounts.jsonl) 的路径。SKEL_MONEY_DIR 给了就用那个目录；否则 <vault>/data/…，vault 不给就用配置的知识库（paths.vault），没配返回 (None, None)。"""
    d = os.environ.get(ENV_DIR)
    if d and d.strip():
        b = Path(d)
        return b / "money.jsonl", b / "accounts.jsonl"
    v = Path(vault) if vault else VAULT
    if not v:                       # 没配知识库：没有这两张表
        return None, None
    return v / "data" / "money" / "money.jsonl", v / "data" / "accounts" / "accounts.jsonl"


def _rows(path):
    rows = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return rows
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("id"), str) and d["id"]:
            rows.append(d)
    return rows


def read_tables(vault=None):
    """(钱的行, 账户的行) 或 None（关了、两张表都读不出、都没有一行）。坏行跳过；只有一张表有行时，另一张是空列表。"""
    if not enabled():
        return None
    try:
        mp, ap = table_paths(vault)
        if mp is None:
            return None
        money, accts = _rows(mp), _rows(ap)
    except Exception:  # noqa: BLE001  接线是加分项，什么错都不能让 query.py 挂
        return None
    return (money, accts) if (money or accts) else None


def pid_of(ref):
    """「p-0181 方仁泽」→ p-0181；org:/unknown:/空 → ""。"""
    m = RE_PID.match(ref.strip()) if isinstance(ref, str) else None
    return m.group(1) if m else ""


def is_open_money(d) -> bool:
    return d.get("status") in OPEN_STATUSES or d.get("kind") == "约定"


def _amount_forms(a):
    if isinstance(a, bool) or not isinstance(a, (int, float)):
        return []
    forms = {f"{a:g}", f"{a:,.2f}", f"{a:.2f}"}
    if float(a).is_integer():
        forms |= {str(int(a)), f"{int(a):,}"}
    return sorted(forms)


def _hay(d):
    """一行里所有字符串字段（含证据列表）加金额的几种写法，小写。"""
    parts = [s for _p, s in walk_strings(d)]
    parts += _amount_forms(d.get("amount"))
    return "\n".join(parts).lower()


def select(money, accts, *, pid="", terms=(), open_only=False, on="", since=""):
    """挑行。pid：只要这个人的（钱：from/to；账户：owner/user/payer）；terms：每个词都要出现在同一行的任一字符串里（子串、不分大小写，和 query.py 的 --q 一致），
    钱的行再退一步：至少两个词、这一行有其中一部分、缺的词在同一件事（event）的别的行里，也算，qlevel=2；open_only：钱只要 待付/未定/约定，账户只要有续期日；
    on：只要这一天的钱（给了就不看账户：账户没有「某一天」）；since：钱已办完的行早于这天的不列（没办完的永远列），数量记在 hidden_old。
    → {"money": [(行, qlevel)] 新→旧, "accounts": [(行, 角色列表, qlevel)], "hidden_old": N}。"""
    low = [t.lower() for t in terms if t]
    grp = collections.defaultdict(list)
    for d in money:
        grp[d.get("event") or d["id"]].append(d)
    ev_hay = {k: "\n".join(_hay(x) for x in g) for k, g in grp.items()}
    out_m, hidden = [], 0
    for d in money:
        if pid and pid not in (pid_of(d.get("from")), pid_of(d.get("to"))):
            continue
        lv = 0
        if low:
            h = _hay(d)
            if not all(t in h for t in low):
                key = d.get("event") or d["id"]
                if len(low) > 1 and len(grp[key]) > 1 and any(t in h for t in low) and all(t in ev_hay[key] for t in low):
                    lv = 2                                       # 这一行有一部分词，缺的词在同一件事的别的行里
                else:
                    continue
        if open_only and not is_open_money(d):
            continue
        if on:
            if d.get("date") != on:
                continue
        elif since and not is_open_money(d) and str(d.get("date") or "") < since:
            hidden += 1
            continue
        out_m.append((d, lv))
    out_m.sort(key=lambda x: (x[0].get("date") or "", x[0].get("time") or ""), reverse=True)
    out_m.sort(key=lambda x: x[1])
    out_a = []
    if not on:
        for a in accts:
            roles = [r for r, k in (("户主", "owner"), ("使用", "user"), ("出钱", "payer")) if pid and pid_of(a.get(k)) == pid]
            if pid and not roles:
                continue
            if low and not all(t in _hay(a) for t in low):
                continue
            if open_only and not a.get("renew"):
                continue
            out_a.append((a, roles, 0))
        out_a.sort(key=lambda x: (str(x[0].get("renew") or "9999") if open_only else "", x[0]["id"]))
    return {"money": out_m, "accounts": out_a, "hidden_old": hidden}


# ---- 一行一条
def safe(s) -> str:
    """显示前最后一道遮罩：11 位以上连续数字（卡号、身份证号）遮成「前 3 位****后 4 位」，13 位 510 开头的国网户号和 11 位手机号放行（两张表写入时已经校验过，这是兜底）。"""
    return RE_GRID.sub(lambda m: m.group(0) if (RE_UTIL_ACCT.fullmatch(m.group(0)) or RE_PHONE_RUN.fullmatch(m.group(0))) else m.group(0)[:3] + "****" + m.group(0)[-4:], str(s if s is not None else ""))


def tidy(s, n) -> str:
    """先遮长数字（safe），再整理成一行：不超过 n 字原样；超了就退到 n 字以内最后一个逗号、分号、句号、括号前，都没有再硬截；括号不留半截；截过的末尾加「…」。
    先遮后截：免得把一串卡号、身份证号截成十位以下、漏过遮罩。n=None：不截（人物页档案块用，给人看的不留半句）。"""
    s = " ".join(safe(s if s is not None else "").split())
    if n is None or len(s) <= n:
        return s
    cut = max((s.rfind(c, 0, n) for c in "，。；、（("), default=-1)
    t = s[:cut if cut >= 15 else n]
    while t.count("（") + t.count("(") > t.count("）") + t.count(")"):
        i = max(t.rfind("（"), t.rfind("("))
        t = t[:i]
    return t.rstrip("，。；、 ") + "…"


def who_name(ref) -> str:
    """显示用的名字：p-0001 → 我；「p-0181 方仁泽」→ 方仁泽；org:/unknown: 去掉前缀。"""
    if not isinstance(ref, str) or not ref.strip():
        return "—"
    r = ref.strip()
    if pid_of(r) == ME:
        return "我"
    m = RE_PID.match(r)
    if m:
        return r[m.end():].strip() or m.group(1)
    return r.split(":", 1)[1].strip() if r.startswith(("org:", "unknown:")) else r


def _amt(d) -> str:
    a = d.get("amount")
    if isinstance(a, bool) or not isinstance(a, (int, float)):
        return "金额不详"
    n = f"{a:,.0f}" if float(a).is_integer() else f"{a:,.2f}"
    cur = {"CNY": "元", "USD": "美元"}.get(d.get("currency"), d.get("currency") or "")
    return f"{n} {cur}" + (f"（{d['cycle']}）" if d.get("cycle") else "")


def money_line(d, qlevel=0, full=False) -> str:
    """M20261014-04｜2026-10-14 19:22｜我→赵工｜转交 7,900 元｜已付｜为了：…｜关联 M…｜把握中。full=True：「为了」不截（人物页档案块用）。"""
    st = str(d.get("status") or "—") + ("·约定" if d.get("kind") == "约定" else "")
    bits = [d["id"], f"{d.get('date', '')} {d.get('time', '')}".strip(), f"{who_name(d.get('from'))}→{who_name(d.get('to'))}",
            f"{d.get('direction', '')} {_amt(d)}".strip(), st, "为了：" + tidy(d.get("for"), None if full else LINE_FOR)]
    rel = [r for r in d.get("related") or [] if isinstance(r, str)]
    if rel:
        bits.append("关联 " + "、".join(rel))
    if d.get("confidence") in ("中", "低"):
        bits.append("把握" + d["confidence"])
    line = "｜".join(bits)
    if qlevel == 2:
        line += "  （命中：几个词在同一件事的不同行）"
    return safe(line)


def account_line(a, roles=(), qlevel=0, full=False) -> str:
    """A002｜电费户｜国网电费户·旧居（房东的表）｜户主/出钱 谭俊芬｜标识 510…（13 位户号）｜状态：不归本人缴…｜续期 2026-11-08（…）
    户主、使用、出钱是同一个人就合成一段（roles 是查的这个人在这个账户里的角色，只放进 account_brief 的 JSON，文字行里每个角色后面本来就跟着名字）。"""
    who = {}
    for role, k in (("户主", "owner"), ("使用", "user"), ("出钱", "payer")):
        if a.get(k):
            who.setdefault(tidy(who_name(a[k]), 24), []).append(role)
    bits = [a["id"], str(a.get("kind") or ""), str(a.get("name") or "")]
    bits += ["/".join(rs) + " " + nm for nm, rs in who.items()] or ["户主 —"]
    bits.append("标识 " + tidy(a.get("identifier"), None if full else 40))
    bits.append("状态：" + tidy(a.get("status"), None if full else LINE_STATUS))
    if a.get("renew"):
        bits.append("续期 " + str(a["renew"]) + (f"（{tidy(a['renew_note'], None if full else 30)}）" if a.get("renew_note") else ""))
    return safe("｜".join(bits))


def money_brief(d, qlevel=0) -> dict:
    out = {k: d.get(k) for k in ("id", "date", "time", "amount", "currency", "direction", "from", "to", "for", "status", "kind", "event", "cycle", "related", "confidence")}
    out["line"], out["qlevel"] = money_line(d, qlevel), qlevel
    return {k: (safe(v) if isinstance(v, str) else v) for k, v in out.items()}


def account_brief(a, roles=(), qlevel=0) -> dict:
    out = {k: a.get(k) for k in ("id", "kind", "name", "owner", "user", "payer", "identifier", "where", "cost", "renew", "status")}
    out["roles"], out["line"], out["qlevel"] = list(roles), account_line(a, roles, qlevel), qlevel
    return {k: (safe(v) if isinstance(v, str) else v) for k, v in out.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="money.jsonl 和 accounts.jsonl 放在同一个目录时用（测试、对比）")
    ap.add_argument("--registry")
    ap.add_argument("--who")
    ap.add_argument("--owe", action="store_true")
    ap.add_argument("--account")
    ap.add_argument("--scan-md", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="只打校验结果，不打汇总")
    args = ap.parse_args()
    base = Path(args.dir) if args.dir else None
    if base is None and MONEY_PATH is None:
        print("没配知识库（paths.vault），没有钱和账户两张表；要用就配 paths.vault 或加 --dir")
        return 0
    rep = Report()
    reg = Registry(find_registry(args.registry), rep)
    money = load_jsonl(base / "money.jsonl" if base else MONEY_PATH, rep)
    accts = load_jsonl(base / "accounts.jsonl" if base else ACCOUNTS_PATH, rep)

    allow_digits = {a["identifier"] for a in accts if a.get("kind") == "电费户" and isinstance(a.get("identifier"), str)}
    for fname, rows in (("money.jsonl", money), ("accounts.jsonl", accts)):
        for d in rows:
            for path, s in walk_strings(d):
                scan_secrets(s, f"{fname}:{d['_line']}({d.get('id','?')}).{path}", rep, allow_digits)
    if args.scan_md:
        for md in sorted((base or HERE).glob("*.md")) if base else []:
            scan_secrets(md.read_text(encoding="utf-8"), md.name, rep, allow_digits, words=False)   # 说明文字里要讲「不写密码」，所以 md 不扫字样，只扫数字/令牌/链接

    check_money(money, reg, accts, rep)
    check_accounts(accts, reg, rep)

    try:                                  # 数据缺字段时校验已经把 ERROR 记下了，汇总、查询别因为 KeyError 把校验结果吞掉
        if args.who:
            show_who(args.who, money, accts, reg)
        if args.account:
            show_account(args.account, accts)
        if args.owe:
            show_owe(money, reg)
        if not (args.who or args.account or args.owe) and not args.quiet:
            summarize(money, accts, reg)
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        print(f"\n（数据有缺字段或类型不对，汇总/查询没跑完：{type(e).__name__} {e}；看下面的 ERROR）")

    print(f"\n== 校验结果：ERROR {len(rep.errors)}，WARN {len(rep.warns)} ==")
    for e in rep.errors:
        print("ERROR", e)
    for w in rep.warns:
        print("WARN ", w)
    sys.exit(1 if rep.errors else 0)


if __name__ == "__main__":
    main()
