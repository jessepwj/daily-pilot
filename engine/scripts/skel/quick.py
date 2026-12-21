#!/usr/bin/env python3
"""quick：白天快报（2026-11-12 加；开关 quick，缺省关；定时任务 quick，时刻在配置 schedule.quick.times，缺省不排）。

为什么：每天只在中午（整理 0–13 点）和凌晨（整理整个昨天）各整理一次。白天的事多半当天就要跟进，下午、晚上定下的事、
冒出来的待办要到第二天早上才看得到，这时已经晚了。快报白天每隔一两个小时看一眼刚过去的这一段，有新定下的事、新待办、
账本里办掉的，就当场记账本、推一条短消息；中午、凌晨的完整整理照旧（日页、写回、钱、决定都还在那里做）。

一轮做什么（只有第 4 步调模型，一次）：
  1 刷新原料（各路失败只记一笔，用硬盘上已有的）：手机录音拉取和转文字（midday.py --force，3 小时节流不管）；
    微信线只拉原料、转语音（run_line.py --raw-only，不出摘要）；电脑上的会话、网页回复本来就是新的，直接读。
  2 窗口：从上一轮快报的截止（或今天已发布的中午整理的截止，取晚的）到现在，最长 MAX_SPAN；同一天第一轮从 0 点起。
    中午、凌晨的整理正在跑就这轮不做（它们发布时整份写回账本，同时改会被盖掉），状态不推进，下一轮接着这段看；写账本前再探一次。
    手机这次没拉到（最后一次拉成功早于截止 PHONE_STALE 以上、但不到 HOLD_MAX）：状态只推进到最后拉成功的时刻，下一轮把这段录音补看
    （重看的电脑、微信材料里已经报过的「定下的事」按原话指纹不重复报，新待办和关账本本来就查重）。
  3 材料：录音逐句（去掉判成媒体播放、丢弃的句子；只留本人在说话的那几段：本人的句子和前后 OWNER_NEAR 秒内的句子、通话；按停顿切成小段）、
    电脑上本人和 AI 的话（AI 回复截短；把账本列一遍的 AI 回复丢掉）、微信、网页回复，每段一个编号 E1…，按时间排；
    账本里还挂着的事（含交给 AI 办的、提醒日没到的）列在前面。超过 TOTAL_MAX 先丢最早的 AI 回复，再丢最早的录音。
  4 调一次模型（步骤 quick，prompts/quick.md）：新定下的事、新待办（本人要做的、答应别人的、等对方的、交给 AI 的）、账本里已办或不用办的；每条带证据编号和逐字原话。
  5 脚本核对：原话在那段材料里逐字找得到、长度够才留；录音当关账本的依据时，原话那一行要标着本人；
    新待办和账本里还挂着的像（同一件事、不是两个不同的人）就不新建，在那条上记一笔；关账本照「账本核对」的规矩（skel/ledger_dream.decide：
    录音和 AI 的话要把握高才关，钱、承诺、账号类只记一笔请你确认）。
  6 加锁重读账本再改：新待办建成条目（thread「白天快报」、history mode=quick、出处带原话；交给 AI 的记成 kind「交给 AI」，不设 owner=AI，
    免得 dispatch 当成到期的 AI 代办去发微信），关掉的、请你确认的同账本核对（ledger_dream.apply_ledger）；本人在这期间亲手改过的条目不动。
  7 有新东西才推一条短消息（notifier；只有交给 AI 的新条目不推）；推送失败的消息留到下一轮一起推。收据 理解/<日>/quick/<HHMM>.json、.md；
    状态（上一轮截止、报过的决定、没推出去的消息、模型连续失败次数）理解/_快报/state.json。模型连续 FAIL_ALERT 轮没答成提醒一次。

  python3 skel/quick.py [--at "YYYY-MM-DD HH:MM"] [--dry-run [--pull]] [--no-pull] [--print-prompt] [--features quick]
  --dry-run   只判不改：不改账本、不推消息、不推进状态，收据写 <HHMM>.dryrun.*；缺省不拉手机、微信（加 --pull 才拉）
  --no-pull   不拉手机、不拉微信，用硬盘上已有的（重放、测试用）
同一时刻只跑一轮（理解/_快报/quick.lock）。路径跟着环境变量走（SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT、SKEL_LEDGER），隔离拷贝里跑只写拷贝。
"""
import argparse
import bisect
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_dream as D  # noqa: E402
from skel import reconcile as R  # noqa: E402
from tl import core  # noqa: E402

STEP = "quick"
PROMPT = os.path.join(HERE, "prompts", "quick.md")
STATE_DIR = "_快报"
MAX_SPAN = 10 * 3600         # 一轮最多往回看这么久（漏了几轮也不一次塞太多）
MIN_SPAN = 20 * 60           # 窗口短于这么久就不做（刚跑过）
PHONE_STALE = 30 * 60        # 手机最后一次拉成功早于截止这么久：算这次没拉到
HOLD_MAX = 3 * 3600          # 没拉到、但最后一次拉成功在这么久以内：状态只推进到那时，下一轮补看；更久（手机关机、没电）就不等了，夜里整理会补
REC_GAP = 180                # 录音相邻句间隔超过这么多秒就切开
REC_CHUNK = 1800             # 一段录音材料最多这么多字
OWNER_NEAR = 90              # 录音只留本人在说话的那几段：本人的句子前后这么多秒内的句子（车上外放的小说、短视频多半标「他人」，整段丢掉）
PC_HUMAN_MAX = 2000          # 电脑上本人一条话最多这么多字
PC_REPLY_MAX = 700           # AI 一条回复最多这么多字（多半是工作过程，结论在开头）
TOTAL_MAX = 60000            # 材料总字数上限：超了先丢最早的 AI 回复，再丢最早的录音，再丢最早的材料
LEDGER_MAX = 80              # 账本条目最多列这么多
PULL_TIMEOUT = 25 * 60
WX_TIMEOUT = 13 * 60         # 大于 run_line.py --raw-only 自己的总时长（等锁 2 分钟 + 拉取 5 分钟 + 转写 4 分钟）
LOCK_WAIT = 15               # 拉完等别的拉取、转写跑完，最多这么多分钟
FAIL_ALERT = 3               # 模型连续这么多轮没答成，提醒一次
MSG_MAX = {"decisions": 6, "todos": 8, "closed": 6, "confirm": 4}
SELF_MARKS = ("白天快报员", "账本核对员", "===== 材料 =====")      # 整理自己调模型的提示词（万一被电脑线收进来）不当材料
OWN_WHO = ("", "本人", "我", "自己", "本人自己", "他自己")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _s(x):
    return str(x if x is not None else "").strip()


def day_ts(d):
    return D.day_ts(d)


def state_path():
    return os.path.join(core.understand_root(), STATE_DIR, "state.json")


def load_state():
    return core.load_json(state_path(), {}) or {}


def save_state(st):
    os.makedirs(os.path.dirname(state_path()), exist_ok=True)
    core.save_json(state_path(), st, indent=1)


def run_lock():
    """同一时刻只跑一轮快报（定时的和手动的撞上）：拿到返回打开的文件（一直拿着），拿不到返回 None。"""
    import fcntl
    os.makedirs(os.path.dirname(state_path()), exist_ok=True)
    f = open(os.path.join(os.path.dirname(state_path()), "quick.lock"), "a+", encoding="utf-8")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def noon_cut(day):
    """今天中午整理发布了的话，发布的那一版整理到几点（epoch，读发布记号里的截止）；没发布返回 0。"""
    p = os.path.join(core.understand_root(), day, "07_published_noon.json")
    if not os.path.exists(p):
        return 0
    d = core.load_json(p, {}) or {}
    return R.parse_ts(_s(d.get("cutoff")) or "13:00", default_day=day) or 0


def window(day, end, st):
    """(起, 止)：从上一轮快报的截止、今天中午整理的截止里取晚的，最长 MAX_SPAN，最早当天 0 点。"""
    prev = float((st.get(day) or {}).get("end") or 0)
    start = max(prev, noon_cut(day), day_ts(day), end - MAX_SPAN)
    return start, end


def busy():
    """中午、凌晨的整理有没有在跑（看 run_understand 的锁，只探不占）。"""
    import run_understand as RU
    for mode in ("noon", "night"):
        f = RU.acquire_lock(mode, write_pid=False)
        if f is None:
            return mode
        f.close()
    return ""


class Busy(RuntimeError):
    pass


# ---------------------------------------------------------------- 1 刷新原料
def wechat_script():
    from skel import extra_round as E
    return E.WECHAT


def _tail(r):
    return " / ".join(x.strip() for x in (r.stdout or r.stderr or "").strip().splitlines()[-2:])[:200]


def refresh(day, end, say=log):
    """拉手机录音转文字、拉微信原料。返回 {名字: 一句话结果}；失败只记下来。"""
    import run_understand as RU
    out, py = {}, sys.executable
    try:
        r = subprocess.run([py, os.path.join(SCRIPTS, "midday.py"), "--force"], capture_output=True, text=True, timeout=PULL_TIMEOUT)
        out["手机"] = f"退出码 {r.returncode}：{_tail(r)}"
    except Exception as e:  # noqa: BLE001
        out["手机"] = f"没拉成：{type(e).__name__}: {e}"[:200]
    try:
        RU.wait_idle(max_min=LOCK_WAIT)        # 别的拉取、转写（midday 定时、看门狗叫起的）还在跑就等它跑完
    except Exception as e:  # noqa: BLE001
        say(f"  等别的拉取跑完时出错：{e}")
    if "微信" in RU.enabled_check_lines():
        try:
            r = subprocess.run([py, wechat_script(), "--raw-only", "--date", day, "--until", time.strftime("%H:%M", time.localtime(end))],
                               capture_output=True, text=True, timeout=WX_TIMEOUT)
            out["微信"] = f"退出码 {r.returncode}：{_tail(r)}"
        except Exception as e:  # noqa: BLE001
            out["微信"] = f"没拉成：{type(e).__name__}: {e}"[:200]
    for k, v in out.items():
        say(f"  刷新{k}：{v}")
    return out


def phone_pulled():
    import run_understand as RU
    try:
        return RU.last_phone_pull()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 2 材料
def owner_rows(rows, seg_of):
    """只留本人在说话的那几段：通话整段留；环境录音留本人的句子和它前后 OWNER_NEAR 秒内的句子。"""
    own = sorted(r["t"] for r in rows if r.get("who") == "本人")
    out = []
    for r in rows:
        if (seg_of.get(r["i"]) or {}).get("kind") == "call" or r.get("who") == "本人":
            out.append(r)
            continue
        k = bisect.bisect_left(own, r["t"] - OWNER_NEAR)
        if k < len(own) and own[k] <= r["t"] + OWNER_NEAR:
            out.append(r)
    return out


def read_rec(day, start, end):
    """录音逐句 → 小段证据（src rec）。去掉判成媒体播放、丢弃的句子，只留本人在说话的那几段；
    同一个语音段里相邻句间隔不超过 REC_GAP 秒、不超过 REC_CHUNK 字的并成一段。"""
    from skel import material as M
    ctx = M.get_day(day, time.strftime("%H:%M", time.localtime(end)))
    seg_of = {r["i"]: sg for sg in ctx.segs for r in sg["_rows"]}
    rows = [r for r in ctx.sents if start < ctx.d0 + r["t"] <= end and not r.get("drop") and not r.get("media") and _s(r.get("text"))]
    chunks = []
    for r in owner_rows(rows, seg_of):
        sg = seg_of.get(r["i"]) or {}
        line = f"{M.hms(r['t'])} {M.sent_tag(r)} {_s(r['text'])}"
        c = chunks[-1] if chunks else None
        if c and c["seg"] == sg.get("id") and r["t"] - c["last"] <= REC_GAP and c["chars"] + len(line) <= REC_CHUNK:
            c["lines"].append(line)
            c["last"], c["chars"] = max(c["last"], r["e"]), c["chars"] + len(line)
            continue
        if sg.get("kind") == "call":
            who, where = "电话", R.tidy(f"{_s(sg.get('call_type'))} {_s(sg.get('contact'))}", 24)
        else:
            who, where = "录音", R.tidy(_s(sg.get("place")) or "环境录音", 24)
        chunks.append({"seg": sg.get("id"), "ts": ctx.d0 + r["t"], "last": r["e"], "chars": len(line), "lines": [line], "who": who, "where": where})
    return [rec_doc(c["ts"], c["who"], c["where"], c["lines"]) for c in chunks]


def rec_doc(ts, who, where, lines):
    """一段录音证据：逐行遮密钥、长数字（ledger_dream.mk 会把换行并成空格，这里要留着行：核对原话是哪一行、标没标本人）。"""
    d = D.mk("rec", ts, who, where, "")
    d["text"] = "\n".join(R.PB.scrub(x, REC_CHUNK) for x in lines)
    return d


def gather(day, start, end, say=log, **inject):
    """材料池：录音、电脑上的话、微信、网页回复。每一路出错只记日志、这一路空着。按时间排；超过 TOTAL_MAX 先丢最早的 AI 回复，再丢最早的录音。"""
    pool, st = [], {}
    for key, fn in (("rec", inject.get("rec_fn") or (lambda a, b: read_rec(day, a, b))), ("pc", inject.get("pc_fn") or (lambda a, b: D.read_pc(a, b, say))),
                    ("wechat", inject.get("wx_fn") or D.read_wechat), ("answer", inject.get("ans_fn") or (lambda a, b: R.read_answers(a, b)))):
        try:
            docs = fn(start, end)
        except Exception as e:  # noqa: BLE001
            say(f"  快报：读 {key} 出错（{type(e).__name__}: {e}），这一路没读")
            docs, st[key + "_error"] = [], f"{type(e).__name__}: {e}"[:160]
        st[key] = len(docs)
        pool += docs
    out, seen = [], set()
    for d in sorted(pool, key=lambda d: d["ts"] or 0):
        if any(m in d["text"] for m in SELF_MARKS):
            continue
        if d["src"] == "pc_human":
            d["text"] = d["text"][:PC_HUMAN_MAX]
        elif d["src"] == "pc_reply":
            d["text"] = d["text"][:PC_REPLY_MAX]
        k = (d["src"], R.norm(d["text"])[:80])
        if k in seen:
            continue
        seen.add(k)
        out.append(d)
    total = sum(len(d["text"]) for d in out)
    for src in ("pc_reply", "rec", None):
        k = 0
        while total > TOTAL_MAX and k < len(out):
            if src is None or out[k]["src"] == src:
                total -= len(out[k]["text"])
                out.pop(k)
                st["dropped"] = st.get("dropped", 0) + 1
            else:
                k += 1
    st["total"], st["chars"] = len(out), total
    return out, st


def open_items(ledger, day):
    """账本里还挂着的条目 → 核对用的条目（ledger_dream.make_item）；建账日期读不出来的跳过。"""
    out = []
    for x in ledger.get("items") or []:
        if x.get("status") not in L.OPEN:
            continue
        try:
            out.append(D.make_item(x, day, 0))
        except (ValueError, TypeError, KeyError):
            continue
    return out


def drop_echo(docs, ledger, day):
    """把账本列一遍的 AI 回复丢掉（不当证据，同夜里核对账本）。返回 (留下的, 丢了几条)。"""
    items = open_items(ledger, day)
    if not items or not docs:
        return docs, 0
    skip = D.echo_docs(items, docs, R.common_bigrams(docs))
    return [d for k, d in enumerate(docs) if k not in skip], len(skip)


def ledger_lines(ledger):
    rows = []
    for x in ledger.get("items") or []:
        if x.get("status") not in L.OPEN:
            continue
        bits = [f"谁：{x['who']}" if _s(x.get("who")) not in OWN_WHO else "", f"提醒日：{x['remind_on']}" if _s(x.get("remind_on")) else "",
                "交给 AI 办" if _s(x.get("owner")) == "AI" or _s(x.get("kind")) == "交给 AI" else "", "在等对方" if x.get("status") == "waiting" else ""]
        bits = "；".join(b for b in bits if b)
        rows.append(f"[{x['id']}] {R.iclip(x.get('text'), 120)}" + (f"（{bits}）" if bits else ""))
    return rows[-LEDGER_MAX:]


def build_prompt(day, start, end, docs, ledger, vc_cands=None):
    with open(PROMPT, encoding="utf-8") as f:
        head = prconfig.fill_owner(f.read()).replace("{start}", R.hm(start)).replace("{end}", R.hm(end))
    mats = [f"[E{n}] {D.doc_label(d)}：{d['text']}" for n, d in enumerate(docs, 1)]
    vc_block = ""
    if vc_cands:
        from skel import voice_cmd as VC
        vc_lines = VC.render_section(vc_cands, heading="===== 语音关键词预扫（程序检出，需逐条裁决） =====")
        vc_lines.append(
            "对上面每条「待裁决」的 VC-... 片段，请结合全段材料在 JSON 里增加 \"voice_commands\" 数组（每条一项）：\n"
            "  - 确认为本人正式下达的语音任务，或本人明确说要记下/展开整理的想法与灵感：{\"cmd_id\": \"VC-...\", \"verdict\": \"accept\", \"text\": \"不超过40字的简述（想法可前缀「记想法：」）\", \"what\": \"完整具体要求与上下文；若只是想法/灵感且无执行指令，写清整理归档即可、不要执行有风险操作\", \"quote\": \"原话\"}\n"
            "  - 误触/视频外放/非本人/闲聊举例（如「这个看法」）/讨论此功能或已改口取消：{\"cmd_id\": \"VC-...\", \"verdict\": \"ignore\", \"reason\": \"一句原因\"}\n"
            "已处理过的 VC-... 不要重复写进 todos 或 voice_commands。"
        )
        vc_block = "\n\n" + "\n".join(vc_lines)
    return (head + "\n\n===== 账本里挂着的事 =====\n" + ("\n".join(ledger_lines(ledger)) or "（没有）") + vc_block + "\n\n===== 材料 =====\n\n" + "\n\n".join(mats))


# ---------------------------------------------------------------- 3 核对
def check_quote(raw, by_e):
    """{e, quote} → 那段材料（原话逐字在里面、长度够），否则 None。"""
    d = by_e.get(_s(raw.get("e")).upper())
    q = _s(raw.get("quote"))
    if d is None or not D.QUOTE_MIN <= len(R.norm(q)) <= D.QUOTE_MAX or R.norm(q) not in R.norm(d["text"]):
        return None
    return d


def owner_line(d, quote):
    """录音材料里，原话所在那一行是不是标着本人（[S1·本人·…] 或通话的 [本方·本人·…]）。跨行的原话不算。"""
    nq = R.norm(quote)
    for ln in d["text"].splitlines():
        if nq and nq in R.norm(ln):
            return "本人" in ln.split("]", 1)[0]
    return False


def norm_who(w):
    w = _s(w)
    if w in OWN_WHO:
        return "本人"
    if w.upper().startswith("AI"):
        return "AI"
    return R.tidy(w, 16)


def norm_answer(raw, docs, day, vc_cands=None):
    """模型的回答 → {decisions, todos, ledger, voice_commands, dropped}。原话核不上的、文字空的丢掉，计数。"""
    raw = raw if isinstance(raw, dict) else {}
    by_e = {f"E{n}": d for n, d in enumerate(docs, 1)}
    out, dropped = {"decisions": [], "todos": [], "ledger": [], "voice_commands": []}, []
    for x in raw.get("decisions") or []:
        if not isinstance(x, dict) or not _s(x.get("text")):
            continue
        d = check_quote(x, by_e)
        if d is None:
            dropped.append(("决定", _s(x.get("text"))[:40], _s(x.get("quote"))[:30]))
            continue
        out["decisions"].append({"text": R.tidy(x["text"], 60), "quote": _s(x["quote"]), "doc": d})
    for x in raw.get("todos") or []:
        if not isinstance(x, dict) or not _s(x.get("text")):
            continue
        d = check_quote(x, by_e)
        if d is None:
            dropped.append(("待办", _s(x.get("text"))[:40], _s(x.get("quote"))[:30]))
            continue
        ro = _s(x.get("remind_on"))
        ro = ro if re.fullmatch(r"\d{4}-\d{2}-\d{2}", ro) and ro > day else ""
        out["todos"].append({"text": R.tidy(x["text"], 60), "who": norm_who(x.get("who")), "remind_on": ro, "quote": _s(x["quote"]), "doc": d})
    pairs = [(0, d, d["text"]) for d in docs]
    for x in raw.get("ledger") or []:
        if not isinstance(x, dict) or not _s(x.get("id")):
            continue
        row = D.norm_row(x, pairs)
        if row["verdict"] in D.CLOSE_VERDICTS:
            out["ledger"].append((_s(x["id"]), row))
        elif row.get("note"):
            dropped.append(("账本", _s(x.get("id")), row["note"][:40]))
    pending_vc = {c["cmd_id"]: c for c in (vc_cands or []) if isinstance(c, dict) and c.get("state") == "pending" and c.get("cmd_id")}
    seen_vc = set()
    for x in raw.get("voice_commands") or []:
        if not isinstance(x, dict):
            continue
        cid = _s(x.get("cmd_id") or x.get("id"))
        verdict = _s(x.get("verdict")).lower()
        if cid not in pending_vc or cid in seen_vc or verdict not in ("accept", "ignore"):
            continue
        seen_vc.add(cid)
        cand = pending_vc[cid]
        if verdict == "ignore":
            out["voice_commands"].append({"cmd_id": cid, "verdict": "ignore", "reason": R.tidy(x.get("reason") or "快报判定忽略", 80), "quote": _s(cand.get("hit_text"))})
            continue
        txt = R.tidy(x.get("text") or x.get("task"), 60)
        if not txt:
            continue
        q = _s(x.get("quote"))
        if not q or R.norm(q) not in R.norm(cand.get("snippet") or cand.get("hit_text") or ""):
            q = _s(cand.get("hit_text"))
        out["voice_commands"].append({
            "cmd_id": cid,
            "verdict": "accept",
            "text": txt,
            "what": _s(x.get("what")) or txt,
            "quote": q,
            "at": _s(cand.get("hm") or cand.get("at")),
            "anchors": list(cand.get("anchors") or []),
        })
    out["dropped"] = dropped
    return out


# ---------------------------------------------------------------- 4 落账本
def find_open_dup(items, t):
    """账本里还挂着的同一件事：文字像到 ledger.DUP_TASK，而且不是两个不同的人（「老李发照片」和「老周发照片」不算同一件）。
    关掉的不算（关了又冒出来的是新的一次）。"""
    best, best_sc = None, 0.0
    for x in items:
        if x.get("status") not in L.OPEN:
            continue
        sc = L.sim(t["text"], x.get("text", ""))
        if sc < L.DUP_TASK:
            continue
        a, b = norm_who(x.get("who")), t["who"]
        if a not in ("本人", "AI") and b not in ("本人", "AI") and a != b:
            continue
        if sc > best_sc:
            best, best_sc = x, sc
    return best


def new_item(items, t, day, at):
    d = t["doc"]
    who = t["who"]
    status = "waiting" if who not in ("本人", "AI") else "open"
    item = {"id": L._new_id(items, day), "text": t["text"], "who": who, "since": day, "status": status, "thread": "白天快报",
            "last_reported": "", "last_checked": "", "source": f"quick-{day}-{at[11:16].replace(':', '')}",
            "history": [{"day": day, "mode": "quick", "change": "new", "note": f"白天快报 {at[11:16]} 记下：{D.basis_text([{'doc': d, 'quote': t['quote']}])}",
                         "status": status, "at": at, "ref": D.ref_of(t["quote"])}],
            "origin": {"quote": t["quote"], "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(d["ts"])), "where": d["where"], "by": d["who"],
                       "source": "quick", "day": day, "quote_status": "exact", "checks": []}}
    if who == "AI":
        item["kind"] = L.KIND_LABEL["handoff"]        # 「交给 AI」：同综合判断建的交接条目；不设 owner=AI（那是带 action 的 AI 代办，dispatch 到期会去执行）
    if t["remind_on"]:
        item["remind_on"] = t["remind_on"]
    return item


def plan(ledger, ans, day, at):
    """要做的改动（不写盘）：新待办（和账本里挂着的同一件事就不建，在那条上记一笔）、关账本（decide 后的 close / confirm）。"""
    adds, dups, rows = [], [], []
    items = list(ledger.get("items") or [])
    for t in ans["todos"]:
        dup = find_open_dup(items, t)
        if dup is not None:
            dups.append({"text": t["text"], "id": dup["id"], "status": dup.get("status"), "quote": t["quote"], "basis": D.basis_text([t])})
            continue
        it = new_item(items, t, day, at)
        items.append(it)
        adds.append(it)
    for vc in ans.get("voice_commands") or []:
        if vc.get("verdict") != "accept":
            continue
        from skel import voice_cmd as VC
        dup = VC.find_existing_cmd(items, vc["cmd_id"], vc["text"])
        if dup is not None:
            dups.append({"text": vc["text"], "id": dup["id"], "status": dup.get("status"), "quote": vc["quote"], "basis": f"语音指令 {vc['cmd_id']}"})
            continue
        it = VC.build_ledger_item(
            items,
            day=day,
            cmd_id=vc["cmd_id"],
            text=vc["text"],
            what=vc["what"],
            quote=vc["quote"],
            at_hm=vc.get("at", ""),
            anchors=vc.get("anchors") or [],
            source_label="白天快报",
            mode="quick",
            now_at=at,
        )
        items.append(it)
        adds.append(it)
    for lid, row in ans["ledger"]:
        x = L.find_item(ledger, lid)
        if x is None or x.get("id") != lid or x.get("status") not in L.OPEN:
            continue
        uf = D.user_floor(x)
        ev = [e for e in row["evidence"] if (e["doc"]["ts"] or 0) > uf                                   # 本人亲手改过以后的话才算
              and (e["doc"]["src"] != "rec" or owner_line(e["doc"], e["quote"]))]                         # 录音当依据：原话那一行要标着本人
        try:
            item = D.make_item(x, day, 0)
        except (ValueError, TypeError, KeyError):
            continue
        act, why, ev = D.decide(item, dict(row, evidence=ev))
        if act not in ("close", "confirm"):
            continue
        rows.append({"id": lid, "text": x.get("text", ""), "action": act, "verdict": row["verdict"], "confidence": row["confidence"], "why": why,
                     "basis": D.basis_text(ev), "answer": row["answer"],
                     "evidence": [{"quote": e["quote"], "ts": e["doc"]["ts"], "ref": D.ref_of(e["quote"]), "src": e["doc"]["src"]} for e in ev]})
    return adds, dups, rows


def apply(adds, dups, rows, day, at, busy_fn=busy):
    """加锁重读账本再改。写之前再探一次中午、凌晨的整理（在跑就抛 Busy，这轮不写、状态不推进）。
    新条目再查一次重；重复的在原条目上记一笔（同一句原话只记一次）；关账本前看本人这段时间有没有亲手改过。返回 (加了的, 改了的)。"""
    with L.file_lock():
        mode = busy_fn()
        if mode:
            raise Busy(mode)
        led = L.load()
        added, touched = [], 0
        for it in adds:
            if it.get("voice_cmd_id"):
                from skel import voice_cmd as VC
                if VC.find_existing_cmd(led["items"], it["voice_cmd_id"], it["text"]) is not None:
                    continue
            elif find_open_dup(led["items"], {"text": it["text"], "who": it["who"]}) is not None:
                continue
            it["id"] = L._new_id(led["items"], day)
            led["items"].append(it)
            added.append(it)
        for t in dups:
            x = L.find_item(led, t["id"])
            if x is None or x.get("id") != t["id"] or x.get("status") not in L.OPEN:
                continue
            ref = D.ref_of(t["quote"])
            hist = x.setdefault("history", [])
            if any(h.get("ref") == ref for h in hist):
                continue
            hist.append({"day": day, "mode": "quick", "change": "note", "note": R.clip(f"白天快报：又提到这件事，{t['basis']}", 240),
                         "status": x.get("status", ""), "at": at, "ref": ref})
            touched += 1
        keep = []
        for r in rows:
            x = L.find_item(led, r["id"])
            if x is not None and D.user_floor(x) >= max((e.get("ts") or 0) for e in r["evidence"]):
                continue        # 本人在这期间亲手改过它：以他的为准
            keep.append(r)
        changes = D.apply_ledger(led, {"asof": at, "items": keep}, day, mode="quick", tag="白天快报") if keep else []
        if added or changes or touched:
            L.save(led)
    return added, changes


# ---------------------------------------------------------------- 5 消息、收据
def message(start, end, ans, added, changes, rows, note=""):
    """推给本人的短消息；没有值得推的（只有普通交给 AI 的新条目也不推；语音关键词任务要推）返回 ""。"""
    by_id = {r["id"]: r for r in rows}
    closed = [c for c in changes if c["action"] == "close"]
    confirm = [c for c in changes if c["action"] == "confirm"]
    vc_new = [it for it in added if it.get("voice_cmd_id")]
    mine = [it for it in added if it["who"] != "AI"]
    ai = [it for it in added if it["who"] == "AI" and not it.get("voice_cmd_id")]
    if not (ans["decisions"] or mine or vc_new or closed or confirm):
        return ""
    out = [f"**白天快报 {R.hm(start)}–{R.hm(end)}**"]

    def sect(title, lines, cap):
        if lines:
            out.append("")
            out.append(title)
            out.extend(lines[:cap])
            if len(lines) > cap:
                out.append(f"- 另有 {len(lines) - cap} 条，见网页")

    def done_line(c):
        r = by_id.get(c["id"]) or {}
        return f"- {D.label(c['text'])}：{D.verdict_zh(r.get('verdict'))}" + (f"（{R.tidy(r['answer'], 36)}）" if r.get("answer") else "")
    sect("语音关键词任务（已记账并通知整理会话处理）", [f"- [{it['id']}] {it['text']}" + ("（涉及红线，只准备等你确认）" if it.get("owner_decides") else "") for it in vc_new], MSG_MAX["todos"])
    sect("定下的事", [f"- {d['text']}" for d in ans["decisions"]], MSG_MAX["decisions"])
    tl = []
    for it in mine:
        who = "" if it["who"] == "本人" else f"（等{it['who']}）"
        tl.append(f"- {it['text']}{who}" + (f"，{it['remind_on'][5:]} 提醒" if it.get("remind_on") else ""))
    if ai:              # 本人刚在会话里交给 AI 的，那个会话自己会跟进：只记账本，消息里并成一行
        tl.append(f"- 另记下交给 AI 的 {len(ai)} 件：" + "；".join(D.label(it["text"], 20) for it in ai[:3]) + ("等" if len(ai) > 3 else ""))
    sect("新待办（已记进账本）", tl, MSG_MAX["todos"])
    sect("账本里办掉的", [done_line(c) for c in closed], MSG_MAX["closed"])
    sect("看起来办掉了，钱、承诺或账号类没自动关，在网页的待办上点「已办」就关", [done_line(c) for c in confirm], MSG_MAX["confirm"])
    out.append("")
    out.append((note + "；" if note else "") + "录音是自动转写，记错了在网页的待办上点「不用做了」。")
    return "\n".join(out)


def render_md(doc, dry=False):
    a = doc["answer"]
    out = [f"# 白天快报 {doc['day']} {doc['start'][11:16]}–{doc['end'][11:16]}" + ("（试运行，没改账本、没推消息）" if dry else ""), "",
           f"- 材料：{json.dumps(doc['pool'], ensure_ascii=False)}；用量 {json.dumps(doc['usage'], ensure_ascii=False)}",
           f"- 刷新：{json.dumps(doc.get('refresh') or {}, ensure_ascii=False)}" + (f"；{doc['phone_gap']}" if doc.get("phone_gap") else ""),
           f"- 结果：定下的事 {len(a['decisions'])}（之前报过 {a.get('repeat', 0)}）、新待办 {len(doc['added'])}（账本里已有 {len(doc['dups'])}）、"
           f"关账本 {doc['counts']['close']}、请你确认 {doc['counts']['confirm']}；原话核不上丢掉 {len(a['dropped'])}；状态推进到 {doc.get('state_end', '')}"]
    for d in a["decisions"]:
        out.append(f"- 定下：{d['text']} ← {d['from']}「{d['quote']}」")
    for it in doc["added"]:
        out.append(f"- 新待办 [{it['id']}] {it['text']}（{it['who']}）← {it['history'][0]['note']}")
    for t in doc["dups"]:
        out.append(f"- 账本里已有 [{t['id']}]（{t['status']}）：{t['text']}")
    for r in doc["rows"]:
        out.append(f"- {'关' if r['action'] == 'close' else '请你确认'} [{r['id']}] {r['text']}：{D.verdict_zh(r['verdict'])}（把握 {r['confidence']}）← {r['basis']}")
    for k, t, q in a["dropped"]:
        out.append(f"- 丢掉（原话核不上或太短）：{k} {t}「{q}」")
    if doc.get("message"):
        out += ["", "## 推送的消息", "", doc["message"]]
    return "\n".join(out) + "\n"


def jsonable(ans):
    def strip(x):
        return {k: v for k, v in x.items() if k != "doc"} | ({"from": D.doc_label(x["doc"])} if "doc" in x else {})
    return {"decisions": [strip(x) for x in ans["decisions"]], "todos": [strip(x) for x in ans["todos"]],
            "voice_commands": list(ans.get("voice_commands") or []), "dropped": ans["dropped"], "repeat": ans.get("repeat", 0)}


def send(msg, key, fn=None):
    try:
        import notifier
        res = (fn or notifier.send)(msg, key) or {}
        return {"ok": bool(res.get("ok")), "note": _s(res.get("note") or res.get("error"))[:160]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "note": f"{type(e).__name__}: {e}"[:160]}


def model_failed(st, day, why, dry, say, alert_fn=None):
    """模型没答成：这轮不改不推、状态不推进；连续 FAIL_ALERT 轮提醒一次。"""
    say(f"✗ 快报：模型没答成（{why}），这轮不改不推，状态不推进")
    if dry:
        return None
    n = int(st.get("fails") or 0) + 1
    st["fails"] = n
    save_state(st)
    if n == FAIL_ALERT:
        try:
            import notifier
            (alert_fn or notifier.alert)(f"【白天快报】连续 {n} 轮模型没答成，最近一次：{why[:120]}。中午、凌晨的整理不受影响；日志 ~/.local/state/phone-lab/quick.launchd.log",
                                         "quick-fail")
        except Exception as e:  # noqa: BLE001
            say(f"  提醒没发出去：{e}")
    return None


def scan_voice_cmds(day, start, end, ledger, say=log, vc_fn=None):
    """扫窗口内的语音关键词命中片段（含跨轮去重状态）。没开开关或出错返回 []。"""
    if vc_fn is not None:
        return list(vc_fn(day, start, end, ledger) or [])
    try:
        from skel import material as M
        from skel import voice_cmd as VC
        if not VC.enabled():
            return []
        ctx = M.get_day(day, time.strftime("%H:%M", time.localtime(end)))
        return VC.scan_day(ctx, start_sec=max(0.0, start - ctx.d0), end_sec=max(0.0, end - ctx.d0), ledger=ledger)
    except Exception as e:  # noqa: BLE001
        say(f"  快报：语音关键词预扫出错（{type(e).__name__}: {e}），跳过")
        return []


# ---------------------------------------------------------------- 一轮
def run(at=None, dry=False, pull=True, say=log, **inject):
    """跑一轮。返回收据 doc；这轮不做（窗口太短、整理正在跑、模型没答成）返回 None。
    inject：测试替换件（judge_fn、rec_fn/pc_fn/wx_fn/ans_fn、vc_fn、wake_fn、refresh_fn、busy_fn、pulled_fn、send_fn、alert_fn）。"""
    busy_fn = inject.get("busy_fn", busy)
    end = float(R.asof_ts(at)) // 60 * 60
    day = time.strftime("%Y-%m-%d", time.localtime(end - 1))
    st = load_state()
    start, end = window(day, end, st)
    if end - start < MIN_SPAN:
        say(f"快报：{R.hm(start)}–{R.hm(end)} 太短，这轮不做")
        return None
    mode = busy_fn()
    if mode:
        say(f"快报：{'中午' if mode == 'noon' else '凌晨'}的整理正在跑，这轮不做（下一轮接着看 {R.hm(start)} 以后的）")
        return None
    say(f"快报：{day} {R.hm(start)}–{R.hm(end)}{'（试运行）' if dry else ''}")
    fresh = (inject.get("refresh_fn") or refresh)(day, end) if pull else {}
    state_end, gap = end, ""
    if pull:
        lp = (inject.get("pulled_fn") or phone_pulled)()
        if lp and end - PHONE_STALE > lp > end - HOLD_MAX:
            state_end = max(start, lp)
            gap = f"手机录音只拉到 {R.hm(lp)}，下一轮补看"
            say(f"快报：{gap}")
    docs, pool = gather(day, start, end, say=say, **inject)
    led = L.load()
    docs, pool["echo"] = drop_echo(docs, led, day)
    vc_cands = scan_voice_cmds(day, start, end, led, say=say, vc_fn=inject.get("vc_fn"))
    pending_vc = [c for c in vc_cands if c.get("state") == "pending"]
    if vc_cands:
        pool["voice_cmds"] = len(vc_cands)
        pool["voice_cmds_pending"] = len(pending_vc)
    say(f"快报：材料 {json.dumps(pool, ensure_ascii=False)}")
    usage = {}
    if docs or pending_vc:
        prompt = build_prompt(day, start, end, docs, led, vc_cands=vc_cands)
        out_dir = os.path.join(core.understand_root(), day)
        try:
            raw, usage = (inject.get("judge_fn") or (lambda p: D.ask_json(p, cwd=out_dir if os.path.isdir(out_dir) else None, step=STEP)))(prompt)
        except Exception as e:  # noqa: BLE001
            return model_failed(st, day, f"{type(e).__name__}: {e}", dry, say, inject.get("alert_fn"))
    else:
        raw = {}
    at_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(end))
    ans = norm_answer(raw, docs, day, vc_cands=vc_cands)
    seen = set((st.get(day) or {}).get("refs") or [])
    fresh_dec = [d for d in ans["decisions"] if D.ref_of(d["quote"]) not in seen]          # 重看的一段里之前报过的决定不再报
    ans["repeat"], ans["decisions"] = len(ans["decisions"]) - len(fresh_dec), fresh_dec
    adds, dups, rows = plan(led, ans, day, at_s)
    if dry:
        added, changes = adds, [{"id": r["id"], "text": r["text"], "action": r["action"]} for r in rows]
    else:
        try:
            added, changes = apply(adds, dups, rows, day, at_s, busy_fn=busy_fn)
        except Busy as e:
            say(f"快报：写账本前发现{'中午' if str(e) == 'noon' else '凌晨'}的整理开跑了，这轮不写、状态不推进")
            return None
    msg = message(start, end, ans, added, changes, rows, note=gap)
    doc = {"day": day, "start": time.strftime("%Y-%m-%d %H:%M", time.localtime(start)), "end": at_s, "pool": pool, "usage": usage, "refresh": fresh,
           "phone_gap": gap, "state_end": time.strftime("%H:%M", time.localtime(state_end)),
           "answer": jsonable(ans), "added": added, "dups": dups, "rows": rows, "changes": changes, "message": msg,
           "counts": {"close": sum(1 for c in changes if c["action"] == "close"), "confirm": sum(1 for c in changes if c["action"] == "confirm")}}
    if not dry:
        vc_verdicts = ans.get("voice_commands") or []
        if vc_verdicts:
            from skel import voice_cmd as VC
            by_vc_id = {it.get("voice_cmd_id"): it for it in added if it.get("voice_cmd_id")}
            for vc in vc_verdicts:
                if vc.get("verdict") == "ignore":
                    VC.record_verdict(vc["cmd_id"], day=day, status="ignored", by_round="白天快报", reason=vc.get("reason", ""), quote=vc.get("quote", ""))
                elif vc.get("verdict") == "accept":
                    it = by_vc_id.get(vc["cmd_id"])
                    if it is not None:
                        VC.record_verdict(vc["cmd_id"], day=day, status="accepted", by_round="白天快报", todo_id=it["id"], task=it["text"], quote=vc.get("quote", ""))
            new_vc_items = [it for it in added if it.get("voice_cmd_id")]
            if new_vc_items:
                doc["voice_cmd_wake"] = VC.notify_organizer(new_vc_items, source_label="白天快报", dry=False, send_fn=inject.get("wake_fn"), alert_fn=inject.get("send_fn"))
                say(f"快报：语音指令唤醒结果 {json.dumps(doc['voice_cmd_wake'], ensure_ascii=False)}")
        st = load_state()
        pend = st.pop("pending", None)
        out_msg = "\n\n".join(x for x in ((f"（{pend['day'][5:]} 没推出去的快报）\n" + pend["msg"]) if pend and pend.get("msg") else "", msg) if x)
        if out_msg:
            doc["sent"] = send(out_msg, f"quick-{day}-{at_s[11:16].replace(':', '')}", inject.get("send_fn"))
            say(f"快报：消息{'已推送' if doc['sent']['ok'] else '没推出去（留到下一轮一起推）：' + doc['sent']['note']}")
            if not doc["sent"]["ok"]:
                st["pending"] = {"day": day, "msg": out_msg}
        else:
            say("快报：这段没有新定下的事、新待办、办掉的，不推消息")
        cur = st.get(day) or {}
        st[day] = {"end": state_end, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "refs": sorted(set(cur.get("refs") or []) | {D.ref_of(d["quote"]) for d in ans["decisions"]})}
        st["fails"] = 0
        keep_from = time.strftime("%Y-%m-%d", time.localtime(end - 7 * 86400))
        st = {k: v for k, v in st.items() if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", k) or k >= keep_from}
        save_state(st)
    out_dir = os.path.join(core.understand_root(), day, "quick")
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, at_s[11:16].replace(":", "") + (".dryrun" if dry else ""))
    core.save_json(base + ".json", doc, indent=1)
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(render_md(doc, dry))
    say(f"快报：定下 {len(ans['decisions'])}、新待办 {len(added)}（已有 {len(dups)}）、关 {doc['counts']['close']}、请你确认 {doc['counts']['confirm']}；"
        f"${(usage or {}).get('cost', 0):.3f}；收据 {base}.md")
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description="白天快报：看刚过去这一段的录音、电脑会话、微信，有新定下的事、新待办、办掉的就记账本、推一条短消息")
    ap.add_argument("--at", help="「现在」（YYYY-MM-DD HH:MM），重放用")
    ap.add_argument("--dry-run", action="store_true", help="只判不改：不改账本、不推消息、不推进状态，收据写 <HHMM>.dryrun.*；缺省不拉手机、微信")
    ap.add_argument("--pull", action="store_true", help="试运行也先拉手机、微信")
    ap.add_argument("--no-pull", action="store_true", help="不拉手机、微信，用硬盘上已有的")
    ap.add_argument("--print-prompt", action="store_true", help="只打印会发给模型的提示词，不调模型")
    ap.add_argument("--features", help="临时打开开关（quick）")
    a = ap.parse_args(argv)
    features.set_cli(a.features)
    if not features.on("quick") and not a.dry_run and not a.print_prompt:
        log("开关 quick 关着：不做快报（试运行加 --dry-run，或 --features quick）")
        return 0
    try:
        core.need_disk()
    except SystemExit as e:
        log(f"快报：{e}")
        return 1
    if a.print_prompt:
        end = float(R.asof_ts(a.at)) // 60 * 60
        day = time.strftime("%Y-%m-%d", time.localtime(end - 1))
        start, end = window(day, end, load_state())
        led = L.load()
        docs, _ = gather(day, start, end)
        vc_cands = scan_voice_cmds(day, start, end, led)
        print(build_prompt(day, start, end, drop_echo(docs, led, day)[0], led, vc_cands=vc_cands))
        return 0
    lock = run_lock()
    if lock is None:
        log("快报：另一轮快报正在跑，这次不做")
        return 0
    try:
        run(a.at, a.dry_run, pull=(a.pull or not a.dry_run) and not a.no_pull)
    except Exception as e:  # noqa: BLE001
        log(f"✗ 快报失败：{type(e).__name__}: {e}")
        return 1
    finally:
        lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
