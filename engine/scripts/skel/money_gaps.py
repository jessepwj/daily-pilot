#!/usr/bin/env python3
"""money_gaps —— 这一轮整理里说到钱的决定和待办、当天手机上的支付通知，钱表里有没有对应的行（只读）。

为什么：钱表自动录入（sms_money）只认银行短信和微信转账消息；聊天、当面口头定的钱（以后每月多给 300、升级完把费用转给他）
和支付宝通知都不会自动进表，综合判断还可能把它当「已说过、沿用老规矩」折叠、标已办。
比如一句「后面再加一个号，还是按之前的多发300给你哈」：新号这 300 被当成沿用老规矩，差点没人记。
负责的会话每轮发布后跑一次，列出来的逐条判断：是新的钱就补进 data/money/money.jsonl（补完跑 python3 -m skel.money，ERROR 要为 0），
钱表已有、或其实不是钱的跳过。

用法（在 scripts 目录下）：
    python3 skel/money_gaps.py --day 2026-10-23           # 读 理解/<日>/05b_综合.json 的决定和待办（放出的、折叠的都看）
    python3 skel/money_gaps.py --day 2026-10-23 --json
认「说到钱」：有金额（￥300、300 元、300 块、$100、多发300给你），或有付款类的词（转账、付款、费用、差价、房租、退款、报销……）。
认「钱表已有」：原话出现在某行的证据里；或者认得出的人（名册 p-编号）在某行的 from/to 里，并且——有金额的：金额一样、日期前后 3 天内；
没金额的：这个人有还没办完的行（待付、未定、约定）。金额一样但日期隔得远的不算（新号那 300 和老号那 300 金额、人都一样，是两笔），
要会话自己看是不是同一笔。认不出人的照样列出来。退出码恒 0。
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from tl import core  # noqa: E402
from skel import money as M  # noqa: E402
from skel import registry as R  # noqa: E402
from tl import notify  # noqa: E402
from tl.apps import app_name  # noqa: E402

NEAR_DAYS = 3
NUM = r"(\d[\d,]*(?:\.\d+)?)"
# 数字后面跟着 x、G、号、点、冒号、横杠、月、日、岁这些的不是钱（20x、64G、10-24、10:22、3 号）；版本号（发 0.2.3）也不是
NOT_MONEY_AFTER = r"(?!\.\d)(?![\d.,]*\s*(?:[xX倍GgTt号点:：\-/月日岁年%个条人天周次期kK千万]|kb|KB|MB|mb))"
RE_AMOUNT = re.compile(
    rf"[￥¥$]\s*{NUM}"
    rf"|{NUM}\s*(万元|万|千|[kK]|元|块钱|块|刀|美元|美金|rmb|RMB)(?![a-zA-Z])"
    rf"|(?:给|发|转|付|收|退|补|交|赔|还|报)[^\d，。；、\n]{{0,6}}?{NUM}{NOT_MONEY_AFTER}"
)
RE_MONEY_WORD = re.compile(r"转账|付款|付钱|收款|费用|差价|房租|租金|退款|报销|欠款|垫付|定金|订金|尾款|工资|分成|多给|多发|转给|打钱|红包|报价|起步价")
# 中文数字的钱（三万、两千块、一万五、五百元）：10-25「三万起步」报价，数字正则认不出，money_gaps 报「说到钱的 0 条」
CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
RE_CN_AMOUNT = re.compile(r"([一二两三四五六七八九十百]+)\s*(万|千)([一二两三四五六七八九])?(?![一二两三四五六七八九十百千万])|([一二两三四五六七八九十百千]+)\s*(元|块)")


def cn_number(t):
    """一到九百九十九千的中文数字 → 整数（十五、三百、两千三百）；认不出 → None。"""
    v, cur = 0, 0
    for ch in t:
        if ch in CN_DIGIT:
            cur = CN_DIGIT[ch]
        elif ch in ("十", "百", "千"):
            v += (cur or 1) * {"十": 10, "百": 100, "千": 1000}[ch]
            cur = 0
        else:
            return None
    return v + cur


def amounts(text):
    """一段话里的金额（数字，万已换算）。同一个数只算一次。"""
    out = []
    for m in RE_AMOUNT.finditer(text or ""):
        raw = m.group(1) or m.group(2) or m.group(4)
        try:
            v = float(raw.replace(",", ""))
        except (TypeError, ValueError):
            continue
        if m.group(3) in ("万", "万元"):
            v *= 10000
        elif m.group(3) in ("千", "k", "K"):
            v *= 1000
        if v > 0 and v not in out:
            out.append(v)
    for m in RE_CN_AMOUNT.finditer(text or ""):
        if m.group(2):
            n, unit = cn_number(m.group(1)), 10000 if m.group(2) == "万" else 1000
            v = n * unit + (CN_DIGIT[m.group(3)] * unit // 10 if n is not None and m.group(3) else 0) if n is not None else None
        else:
            v = cn_number(m.group(4))
        if v and v not in out:
            out.append(float(v))
    return out


def hit(k, hay):
    """名字 k 出现在 hay 里：中文两个字以上照旧子串；纯英文数字的要三个字母以上、前后不连着字母（微信昵称「Ai」会撞上正文的「AI」，10-25 一条昵称很短的消息被认成了另一个人）。"""
    if len(k) < 2:
        return False
    if re.fullmatch(r"[0-9a-zA-Z _.\-]+", k):
        return len(k) >= 3 and re.search(rf"(?<![0-9a-zA-Z]){re.escape(k)}(?![0-9a-zA-Z])", hay, re.I) is not None
    return k in hay


def people_in(reg, item):
    """这条里提到的人（名册 p-编号）：先看 with / who，再在正文里找名册里的名字、别名（不含语音错字，两个字以上）；本人不算。"""
    hay = R.norm(" ".join(str(item.get(k) or "") for k in ("with", "who", "text", "quote")))
    out = []
    for p in reg.by_id.values():
        if p["id"] == M.ME or p["id"] in out:
            continue
        if any(hit(k, hay) for k in reg.strong_keys(p)):
            out.append(p["id"])
    return out


def near(d, day):
    try:
        a = dt.date.fromisoformat(str(d.get("date") or "")[:10])
        b = dt.date.fromisoformat(day)
    except ValueError:
        return False
    return abs((a - b).days) <= NEAR_DAYS


def covered(item, pids, amts, rows, day):
    """钱表里有没有对得上的行 → 对上的编号列表（空 = 没有）。"""
    quote = str(item.get("quote") or "").strip()
    hits = []
    for d in rows:
        ends = {M.pid_of(d.get("from")), M.pid_of(d.get("to"))}
        if quote and len(quote) >= 6 and any(quote in s for _p, s in M.walk_strings(d.get("evidence") or [])):
            hits.append(d["id"])
            continue
        if not (ends & set(pids)):
            continue
        if amts:
            if isinstance(d.get("amount"), (int, float)) and float(d["amount"]) in amts and near(d, day):
                hits.append(d["id"])
        elif M.is_open_money(d):
            hits.append(d["id"])
    return hits


def scan(day, edit, reg, rows):
    out = []
    for kind, label in (("decisions", "决定"), ("todos", "待办")):
        for it in edit.get(kind) or []:
            text = " ".join(str(it.get(k) or "") for k in ("text", "quote"))
            amts = amounts(text)
            if not amts and not RE_MONEY_WORD.search(text):
                continue
            pids = people_in(reg, it)
            hits = covered(it, pids, amts, rows, day)
            out.append({"kind": label, "text": it.get("text") or "", "quote": it.get("quote") or "", "time": it.get("time") or it.get("when") or "",
                        "src": it.get("src") or "", "status": it.get("status") or "", "show": bool(it.get("show")), "fold_reason": it.get("fold_reason") or "",
                        "people": pids, "amounts": amts, "money_rows": hits})
    return out


def notices(day, phone=None):
    """这一天手机上带金额的收支通知（支付宝「你有一笔 45.00 元的支出」、微信支付……）。读不到返回 []。"""
    try:
        rows = notify.load(core.phone_base(phone or os.environ.get("PHONE_ID", "main")), day)
    except Exception:
        return []
    out = []
    for r in rows:
        txt = f"{r.get('title') or ''} {r.get('text') or ''}".strip()
        if not notify.is_money_notice(txt):
            continue
        hm = dt.datetime.fromtimestamp(r["when"] / 1000).strftime("%H:%M") if r.get("when") else ""
        out.append({"time": hm, "app": app_name(r.get("pkg") or ""), "text": txt, "amounts": amounts(txt)})
    return out


def notice_gaps(day, items, rows):
    """支付通知里的金额，钱表里同一天前后有没有一样金额的行：(通知, 对上的编号列表)。
    为什么：支付宝交易提醒不写收款方，自动录入不认；没人在聊天里提这笔钱，上面按决定和待办查也查不到（10-31 45 元、14.29 元，11-01 104.90 元都漏了）。"""
    out = []
    for n in items:
        hits = [d["id"] for d in rows if isinstance(d.get("amount"), (int, float)) and float(d["amount"]) in n["amounts"] and near(d, day)]
        out.append((n, hits))
    return out


def load_edit(day):
    p = os.path.join(core.understand_root(), day, "05b_综合.json")
    try:
        return json.load(open(p, encoding="utf-8")), p
    except (OSError, ValueError):
        return None, p


def main(argv=None):
    ap = argparse.ArgumentParser(description="这一轮说到钱的决定和待办，钱表里有没有对应的行（只读）")
    ap.add_argument("--day", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    edit, path = load_edit(a.day)
    if edit is None:
        print(f"没有综合判断的结果（{path}），跳过")
        return 0
    tables = M.read_tables()
    rows = tables[0] if tables else []
    res = scan(a.day, edit, R.load(), rows)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    gaps = [r for r in res if not r["money_rows"]]
    print(f"{a.day}：说到钱的决定和待办 {len(res)} 条，钱表里对得上的 {len(res) - len(gaps)} 条，对不上的 {len(gaps)} 条")
    for r in res:
        mark = "对上 " + "、".join(r["money_rows"]) if r["money_rows"] else "钱表里没有"
        amt = "、".join(f"{v:g}" for v in r["amounts"]) or "没写金额"
        who = "、".join(r["people"]) or "认不出人"
        fold = "放出" if r["show"] else f"折叠（{r['fold_reason']}）"
        print(f"- [{mark}] {r['kind']}｜{r['time']}｜{who}｜{amt}｜{r['text']}｜原话「{r['quote']}」｜{r['status'] or '—'}｜{fold}")
    if gaps:
        print("对不上的逐条看：是新的钱（新约定、新付款、要付的）就补进 data/money/money.jsonl，补完 python3 -m skel.money；已有的、不是钱的不用管。")
    ng = notice_gaps(a.day, notices(a.day), rows)
    miss = [n for n, h in ng if not h]
    print(f"手机支付通知 {len(ng)} 条，钱表里没有同金额的 {len(miss)} 条")
    for n, h in ng:
        mark = "对上 " + "、".join(h) if h else "钱表里没有"
        print(f"- [{mark}] {n['time']}｜{n['app']}｜{n['text']}")
    if miss:
        print("没有的逐条补：通知不写收款方，按前后的录音、电脑线、定位推断买的是什么，note 里写「推断」和依据。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
