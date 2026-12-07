"""close_audit：只读审计——现在账本里还挂着的事，按「待办自动关账」的规则（skel/close_review.py）看，哪些会进推送里「我看已经办完了」那一节、哪些能直接关。
不写账本、不关任何东西、不发消息、不调模型，不看 close_review 开关（开没开都能看）。

读什么：
  - 正式账本：skel/ledger.py 的 load()（路径跟着 ledger.path()，不写死）；
  - 最近几天 理解/<日>/05a_研判.json、05b_综合.json（研判结论，理解目录跟着 tl/core.py 的 understand_root()）和 08_账本核对.json（夜里核对的收据）。
对每条还挂着的事，用研判、夜里核对给过的最新说法判一遍（研判的规则就是 skel/judge.signals_from，发布时用的同一套；类别用 close_review.kind_of，夜里核对用的同一套判法）：
  待确认  判了办完了、却被「涉及钱、承诺、账号」或「靠会话记录判的了结」压成继续挂的 —— 这类会进「我看已经办完了」这一节
  直接关  平时看不见的事（交给 AI 办的、提醒日没到的）研判判了结、把握不低、没被压住 —— 发布时当场关
  不动    最新一次研判判的是还没办完，或没有研判过
  钱、承诺、账号类（和研判标了「你来定」的）永远不自动关，只等本人回「都对」「N 还没」；普通事连续两晚（night 那一轮）都在这一节、本人没说「还没」才自动关。
  注意：旧的研判只看放得到本人面前的事，平时看不见的那两类以前没研判过，要新规则开了、跑过一轮才有「直接关」的结果。

  cd scripts && python3 -m skel.close_audit [--asof YYYY-MM-DD] [--days 14] [--all]
  输出 markdown 到 stdout。--all：连「不动」的也列出来（默认只列待确认和直接关）。
"""
import argparse
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.dirname(HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(HERE))

from skel import close_review as CR  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core  # noqa: E402

DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIER_ORDER = {"待确认": 0, "直接关": 1, "不动": 2}


def _day_dirs(root, asof, days):
    out = []
    for p in sorted(glob.glob(os.path.join(root, "????-??-??"))):
        d = os.path.basename(p)
        if DAY_RE.match(d) and d <= asof and 0 <= L.days_between(d, asof) <= days:
            out.append((d, p))
    return out


def _load(p):
    d = core.load_json(p, {})
    return d if isinstance(d, dict) else {}


def judge_signals(day_dir):
    """这一天研判（05a）出的信号：[(ledger_id, action, basis, hidden, mode)]。"""
    doc = _load(os.path.join(day_dir, "05a_研判.json"))
    if not doc.get("items"):
        return []
    raw = _load(os.path.join(day_dir, "05b_综合.json"))
    try:
        ed = E.norm_edit(raw) if raw else {"todos": [], "ledger": []}
    except Exception:  # noqa: BLE001  05b 读不出来就只看账本条目那部分（成稿候选对不上编号）
        ed = {"todos": [], "ledger": []}
    try:
        sigs = J.signals_from(ed, doc)
    except Exception:  # noqa: BLE001
        return []
    return [(s["ledger_id"], s["action"], s.get("basis", ""), bool(s.get("hidden")), doc.get("mode") or "") for s in sigs]


def dream_rows(day_dir):
    """这一天夜里核对（08_账本核对.json）里请本人确认的：[(ledger_id, action, basis)]（关掉的已经不挂着，不看）。"""
    doc = _load(os.path.join(day_dir, "08_账本核对.json"))
    out = []
    for r in doc.get("items") or []:
        if isinstance(r, dict) and r.get("id") and r.get("action") in ("confirm", "propose"):
            out.append((r["id"], r["action"], str(r.get("basis") or r.get("answer") or "")))
    return out


def audit(ledger, root, asof, days=14):
    """返回按条目整理的结果列表：{id, text, tier, basis, kind, auto, source, last_day, nights, mode_note}。不写任何东西。"""
    open_items = {x["id"]: x for x in ledger.get("items") or [] if x.get("id") and x.get("status") in L.OPEN and str(x.get("since", "")) <= asof}
    per = {}                                   # id → 按天排好的 [(day, action, basis, hidden, mode, source)]
    for day, p in _day_dirs(root, asof, days):
        for lid, act, basis, hid, mode in judge_signals(p):
            if lid in open_items:
                per.setdefault(lid, []).append((day, act, basis, hid, mode, "研判"))
        for lid, act, basis in dream_rows(p):
            if lid in open_items:
                per.setdefault(lid, []).append((day, "propose", basis, False, "night", "夜里核对"))
    rows = []
    for lid, x in open_items.items():
        evs = per.get(lid, [])
        base = {"id": lid, "text": x.get("text", ""), "kind": CR.kind_of(x), "owner": x.get("owner", ""), "since": x.get("since", ""), "proposal": bool(CR.proposal(x))}
        if not evs:
            rows.append(dict(base, tier="不动", basis="", auto="", source="", last_day="", nights=0, note="近 %d 天没有研判或夜里核对的说法" % days))
            continue
        last_day = max(e[0] for e in evs)
        last = [e for e in evs if e[0] == last_day]
        refute = any(e[1] == "refute" for e in last)
        affirm = [e for e in last if e[1] in ("propose", "close")]
        if not affirm or refute:                # 没有判办完的，或前后说法不一（发布时这一晚不算数）：不动
            rows.append(dict(base, tier="不动", basis="", auto="", source="", last_day=last_day, nights=0,
                             note="最近一次（%s）研判判的是还没办完" % last_day if not affirm else "最近一次（%s）研判前后说法不一，不算数" % last_day))
            continue
        direct = [e for e in affirm if e[1] == "close"]
        pick = (direct or affirm)[0]
        # 连续晚数：night 那一轮都说办完了、日子一天挨着一天，从最近一个这样的晚上往前数
        nights, cur = 0, None
        for d in sorted({e[0] for e in evs if e[1] in ("propose", "close") and e[4] == "night"}, reverse=True):
            if cur is None or L.days_between(d, cur) == 1:
                nights += 1
                cur = d
            else:
                break
        plain = base["kind"] == "plain"
        if direct and plain:
            tier, auto = "直接关", "是（发布时当场关）"
        else:
            tier = "待确认"
            if not plain:
                auto = "否（%s类：永远不自动关，等本人回「都对」或「N 还没」）" % CR.KIND_ZH.get(base["kind"], base["kind"])
            else:
                auto = "会（新规则开着、连续 %d 晚都在这一节且本人没说「还没」；研判已连续 %d 晚这么判）" % (CR.NIGHTS_TO_CLOSE, nights)
        rows.append(dict(base, tier=tier, basis=pick[2], auto=auto, source=pick[5], last_day=last_day, nights=nights, note=""))
    rows.sort(key=lambda r: (TIER_ORDER[r["tier"]], r["kind"] != "plain", r["id"]))
    return rows


def _cell(s, n=70):
    s = str(s or "").replace("|", "／").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def render(rows, asof, days, show_all=False):
    pend = [r for r in rows if r["tier"] == "待确认"]
    direct = [r for r in rows if r["tier"] == "直接关"]
    quiet = [r for r in rows if r["tier"] == "不动"]
    sens = [r for r in pend + direct if r["kind"] != "plain"]
    out = [f"# 待办自动关账：只读审计（截至 {asof}，回看 {days} 天）", "",
           f"- 现在挂着 {len(rows)} 条：**待确认 {len(pend)} 条**（进「我看已经办完了」一节）、**直接关 {len(direct)} 条**、不动 {len(quiet)} 条。",
           f"- 待确认和直接关里涉及钱、承诺、账号、你来定的 {len(sens)} 条：永远不自动关，等本人回「都对」「N 还没」。",
           f"- 待确认里普通事（{sum(1 for r in pend if r['kind'] == 'plain')} 条）：开关打开后连续 {CR.NIGHTS_TO_CLOSE} 晚都在这一节、本人没说「还没」，才自动关。",
           "- 这份只读，没有关任何东西；新规则（开关 close_review）开了之后，发布时才会真的记待确认、真的关。", ""]
    for title, lst in (("待确认（进「我看已经办完了」）", pend), ("直接关（有直接证据，发布时当场关）", direct)) + ((("不动", quiet),) if show_all else ()):
        out += [f"## {title}", ""]
        if not lst:
            out += ["（没有）", ""]
            continue
        if title == "不动":
            out += ["| 编号 | 事项 | 类别 | 说明 |", "|---|---|---|---|"]
            out += [f"| {r['id']} | {_cell(r['text'])} | {CR.KIND_ZH.get(r['kind'], '普通')} | {_cell(r['note'])} |" for r in lst]
        else:
            out += ["| 编号 | 事项 | 依据 | 类别 | 钱/承诺/账号 | 自动关吗 | 来源（最近一次） |", "|---|---|---|---|---|---|---|"]
            for r in lst:
                kz = CR.KIND_ZH.get(r["kind"], "")
                out.append(f"| {r['id']} | {_cell(r['text'])} | {_cell(r['basis'], 90)} | {kz or '普通'} | {'是' if r['kind'] != 'plain' else '否'} | {_cell(r['auto'], 60)} | {r['source']} {r['last_day']} |")
        out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="待办自动关账：只读审计（不写账本、不关任何东西）")
    ap.add_argument("--asof", help="截至哪天（默认：理解目录里最近一个有研判的日子）")
    ap.add_argument("--days", type=int, default=14, help="回看几天的研判和夜里核对（默认 14）")
    ap.add_argument("--all", action="store_true", help="连「不动」的也列出来")
    a = ap.parse_args(argv)
    root = core.understand_root()
    days_with = [os.path.basename(p) for p in sorted(glob.glob(os.path.join(root, "????-??-??"))) if DAY_RE.match(os.path.basename(p)) and os.path.exists(os.path.join(p, "05a_研判.json"))]
    asof = a.asof or (days_with[-1] if days_with else __import__("time").strftime("%Y-%m-%d"))
    rows = audit(L.load(), root, asof, a.days)
    sys.stdout.write(render(rows, asof, a.days, a.all) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
