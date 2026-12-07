"""test_ledger_dream：夜里核对账本（skel/ledger_dream.py、prompts/ledger_dream.md、publish.py 的「账本核对」、learn.py 的隐藏条目；2026-11-12 加）。
不调模型（judge_fn 换成假的）、不读外接盘、不碰正式账本、不读真实会话记录（全在临时目录和假的数据源），不发飞书。
开关只看测试自己给的那一份（features._file 换掉），本机配置里把 ledger_dream 打开了也不会去读真实数据、调模型。
最重要的几组：
  - 「挑哪些」：隐藏的（交给 AI 办的、提醒日没到的）排前面，这一天才建的、已关的不挑；本人亲手改过的，只看改过之后的证据；
  - 「找证据」：本人一口气说好几件事，按小句窗口对上这一条；建账那天的材料不算；把账本列一遍的 AI 回复不当证据；做梦候选里写着编号的排前面；
  - 「关不关」：引的原话要核得上、够长、前后说到这一条；亲口的话把握中以上关；只有 AI 的话要高；要本人把关的（钱、承诺、账号、研判标了你来定、
    AI 起草准备发消息）要本人亲口、把握高，否则只记一笔「请你确认」，而且只记一次；
  - 「落账本」：只改还挂着的、同一句原话不重复记；真改了的才进下一次飞书，发布成功后清掉；开关关着飞书一个字不加；
  - 「学反馈」：隐藏的条目、最近按原话关掉的条目也列给学反馈。
  cd scripts && python3 -m skel.test_ledger_dream
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import contextlib
import json
import os
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="ledger-dream-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_LLM_BACKEND", None)
os.environ.pop("SKEL_FEATURES", None)
os.environ.pop("RECONCILE_ASOF", None)
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)
os.makedirs(os.environ["SKEL_TL_ROOT"], exist_ok=True)

from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_dream as D  # noqa: E402
from skel import reconcile as R  # noqa: E402

FAILS = []
DAY = "2026-11-11"
ASOF = "2026-11-12 03:00"
FLAGS = {"edit": True, "learn": False}
features._file = lambda: dict(FLAGS)          # 开关只看这里（不读本机配置里的 skel_features）
D.read_pc = lambda a, b, say=None: []          # 万一走到读证据：不读真实会话记录
D.read_wechat.__defaults__ = (os.path.join(TMP, "没有微信"),)
D.read_dream.__defaults__ = (os.path.join(TMP, "没有做梦.jsonl"),)


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


@contextlib.contextmanager
def flags(**kw):
    old, old_env = dict(FLAGS), os.environ.pop(features.ENV, None)
    FLAGS.clear()
    FLAGS.update({"edit": True, "learn": False, **kw})
    try:
        yield
    finally:
        FLAGS.clear()
        FLAGS.update(old)
        if old_env is not None:
            os.environ[features.ENV] = old_env


def ts(s):
    return R.parse_ts(s)


def item(id_, text, since, status="open", who="本人", **kw):
    x = {"id": id_, "text": text, "who": who, "since": since, "status": status, "thread": "", "last_reported": "", "last_checked": "",
         "history": [{"day": since, "mode": "night", "change": "new", "note": "新建", "status": status}]}
    x.update(kw)
    return x


def doc(src, when, who, where, text, **kw):
    return D.mk(src, ts(when), who, where, text, **kw)


def ledger():
    return {"version": 1, "items": [
        item("L1", "恢复云盘订阅领额度要花钱，AI 等本人定要不要续", "2026-10-30", remind_on="2026-11-12", kind="等本人"),
        item("L2", "11-13 决定是否注销阿木的视频号", "2026-11-06", remind_on="2026-11-13"),
        item("L3", "给青禾写分批方案草稿", "2026-11-02", owner="AI", kind="起草"),
        item("L4", "等老周把旅游照片发过来", "2026-11-05", status="waiting", who="老周"),
        item("L5", "今天新建的事", DAY),
        item("L6", "早就办完的事", "2026-11-01", status="done"),
        item("L7", "整理书房的旧书", "2026-11-03"),
    ]}


LONG = ("我给你补充一下。首先第一个那个人一直没回，不用管他。第二个书已经让朋友买了。另三个，云盘的订阅，这个已经弄了，不知道什么时候的事了，不需要了。"
        "第四个阿木的视频号暂时不动。然后青禾那个方案我自己在看。")


def pool():
    return [
        doc("pc_human", "2026-10-30 19:08", "本人", "会话「额度」", "云盘订阅领额度在哪里领"),          # 建账那天：不算
        doc("pc_human", "2026-11-09 10:06", "本人", "会话「未完成事项」", LONG, title="未完成事项"),
        doc("pc_reply", "2026-11-09 09:37", "AI", "会话「未完成事项」",
            "账本里挂着：云盘订阅领额度要花钱等你定；阿木的视频号 11-13 定是否注销；给青禾写分批方案草稿；等老周把旅游照片发过来；整理书房的旧书"),   # 把账本列一遍
        doc("wechat_other", "2026-11-08 14:00", "老周", "微信·老周", "旅游照片发你了，看一下", title="老周"),
        doc("dream", "2026-11-09 12:00", "本人", "做梦摘录·本人说云盘订阅已处理", "云盘的订阅，这个已经弄了", match="本人说云盘订阅已处理 云盘的订阅，这个已经弄了",
            ids_text="L1 仍在待办账本标为 open"),
        doc("pc_human", "2026-11-10 09:00", "本人", "会话「书房」", "书房那些旧书我已经整理完了，都捐掉了", title="书房"),
    ]


# ---------------------------------------------------------------- 挑哪些
led = ledger()
sel, over = D.select(led, DAY)
ids = [x["id"] for x in sel]
check("隐藏的排前面（提醒日没到、交给 AI 办）", set(ids[:3]) == {"L1", "L2", "L3"}, str(ids))
check("这一天才建的、已关的不挑", "L5" not in ids and "L6" not in ids, str(ids))
check("没超上限", over == [])
sel2, over2 = D.select(led, DAY, limit=2)
check("超上限的记进 over", len(sel2) == 2 and len(over2) == 3, f"{[x['id'] for x in sel2]} {over2}")
check("编号认边界：L1 不算 L10 的命中", D.has_id("L1", "L1 仍 open") and not D.has_id("L1", "L10 仍 open") and not D.has_id("L20261030-1", "L20261030-12"))

# ---------------------------------------------------------------- 找证据
floor = ts(ASOF) - D.WINDOW_DAYS * 86400
items = [D.make_item(x, DAY, floor) for x in sel]
by = {it["id"]: it for it in items}
P0 = pool()
common = R.common_bigrams(P0)
skip = D.echo_docs(items, P0, common)
check("把账本列一遍的 AI 回复不当证据", 2 in skip, str(skip))
sl1 = D.shortlist(by["L1"], P0, common, skip)
srcs1 = [d["src"] for _, d, _ in sl1]
check("建账那天的话不算证据", not any("在哪里领" in d["text"] for _, d, _ in sl1), str(srcs1))
check("一口气说好几件事：按小句对上这一条", any(d["src"] == "pc_human" and "云盘的订阅" in ex for _, d, ex in sl1), str([ex for _, _, ex in sl1]))
check("做梦候选写着编号的也在", "dream" in srcs1, str(srcs1))
check("摘录不是整段", all(len(ex) <= D.DOC_CHARS for _, _, ex in sl1))
check("证据按时间先后", [d["ts"] for _, d, _ in sl1] == sorted(d["ts"] for _, d, _ in sl1))
sl4 = D.shortlist(by["L4"], P0, common, skip)
check("对方发的微信对上在等对方的事", any(d["src"] == "wechat_other" for _, d, _ in sl4), str([d["src"] for _, d, _ in sl4]))
r_id, _ = D.relevance(by["L1"], R.tokens(by["L1"]["ctx"]), P0[4], common)
r_no, _ = D.relevance(by["L2"], R.tokens(by["L2"]["ctx"]), P0[4], common)
check("做梦候选写着这条编号加分", r_id >= D.ID_BOOST > r_no, f"{r_id} {r_no}")
dup = [doc("pc_human", "2026-11-02 10:00", "本人", "会话", "那个已经弄了"), doc("pc_human", "2026-11-10 10:00", "本人", "会话", "那个已经弄了"),
       doc("pc_human", "2026-11-10 10:05", "本人", "会话", "那个已经弄了")]
g, _ = D.gather(0, ts(ASOF), DAY, say=lambda m: None, pc_fn=lambda a, b: dup, wx_fn=lambda a, b: [], ans_fn=lambda a, b: [], notes_fn=lambda a, b: [], dream_fn=lambda a, b: [])
check("去重：同一天同一句只留一条，不同天说的都留", len(g) == 2, str([R.mdhm(d["ts"]) for d in g]))

# 本人亲手改过（关错了改回来）：只看改过之后的证据
reo = item("L8", "整理书房的旧书", "2026-11-03")
reo["history"] += [{"day": "2026-11-10", "mode": "dream", "change": "done", "note": "账本核对：本人说整理完了", "status": "done", "ref": "x"},
                   {"day": "2026-11-11", "mode": "learn", "change": "waiting", "note": "本人说关错了，还没整理完", "status": "waiting"}]
it8 = D.make_item(reo, DAY, floor)
check("本人改回来以后：之前的证据不再拿来关", it8["since_ts"] >= ts("2026-11-12 00:00") and not D.shortlist(it8, P0, common, skip), R.mdhm(it8["since_ts"]))

# ---------------------------------------------------------------- 原话核对、关不关
docs1 = [(0, d, ex) for _, d, ex in sl1]
e_pc = next(f"E{n}" for n, (_, d, _) in enumerate(docs1, 1) if d["src"] == "pc_human")
row = D.norm_row({"verdict": "dropped", "confidence": "高", "answer": "本人说订阅已经弄了，不需要了", "evidence": [{"e": e_pc, "quote": "云盘的订阅，这个已经弄了"}]}, docs1)
check("原话核得上：保留证据", row["verdict"] == "dropped" and len(row["evidence"]) == 1, str(row))
bad = D.norm_row({"verdict": "done", "confidence": "高", "evidence": [{"e": e_pc, "quote": "我已经全部办完并且付款"}]}, docs1)
check("原话核不到：当没变化", bad["verdict"] == "open" and "核不到" in bad["note"], str(bad))
short = D.norm_row({"verdict": "dropped", "confidence": "高", "evidence": [{"e": e_pc, "quote": "不需要了"}]}, docs1)
check("原话太短（到处都有的「不需要了」）：当没变化", short["verdict"] == "open" and "太短" in short["note"], str(short))
check("模型乱写 verdict：当没变化", D.norm_row({"verdict": "maybe"}, docs1)["verdict"] == "open")

it1 = by["L1"]
check("钱类（要花钱）要本人把关", it1["sensitive"])
check("要本人把关 + 本人亲口 + 高 → 关", D.decide(it1, row)[0] == "close")
check("要本人把关 + 本人亲口 + 中 → 只记一笔请你确认", D.decide(it1, dict(row, confidence="中"))[0] == "confirm")
it7 = by["L7"]
wrong = {"verdict": "done", "confidence": "高", "evidence": [{"doc": P0[1], "quote": "云盘的订阅，这个已经弄了"}], "answer": "", "why": "", "note": ""}
check("同一段话里说别的事的原话，不能拿来关这一条", D.decide(it7, wrong)[0] == "none", str(D.decide(it7, wrong)[:2]))
books = {"verdict": "done", "confidence": "中", "evidence": [{"doc": P0[5], "quote": "书房那些旧书我已经整理完了"}], "answer": "整理完了", "why": "", "note": ""}
check("不敏感：本人亲口 + 中 → 关", not it7["sensitive"] and D.decide(it7, books)[0] == "close", str(D.decide(it7, books)[:2]))
ai_doc = doc("pc_reply", "2026-11-10 09:30", "AI", "会话「书房」", "书房的旧书已整理完成，捐赠回执在桌面")
ai_row = {"verdict": "done", "confidence": "中", "evidence": [{"doc": ai_doc, "quote": "书房的旧书已整理完成"}], "answer": "", "why": "", "note": ""}
check("只有 AI 的话、把握中 → 不动", D.decide(it7, ai_row)[0] == "none")
check("只有 AI 的话、把握高 → 关", D.decide(it7, dict(ai_row, confidence="高"))[0] == "close")
it4 = by["L4"]
other_row = {"verdict": "done", "confidence": "高", "evidence": [{"doc": P0[3], "quote": "旅游照片发你了"}], "answer": "老周发来了", "why": "", "note": ""}
check("当事人（私聊里的老周）亲口说发了 → 关", D.decide(it4, other_row)[0] == "close", str(D.decide(it4, other_row)[:2]))
ctx_doc = doc("wechat_other", "2026-11-08 15:00", "路人", "微信·某群（群）", "旅游照片发你了吗", title="某群", context=True)
check("群里的上下文消息不算当事人亲口（把握中不关）", D.decide(it4, dict(other_row, confidence="中", evidence=[{"doc": ctx_doc, "quote": "旅游照片发你了吗"}]))[0] == "none")
money_wait = D.make_item(item("L9", "等老周转 4500 元", "2026-11-05", status="waiting", who="老周"), DAY, floor)
check("钱类 + 只有对方的话 → 只记一笔请你确认", D.decide(money_wait, dict(other_row, evidence=[{"doc": P0[3], "quote": "旅游照片发你了"}]))[0] == "confirm")
it3 = by["L3"]
check("交给 AI 起草的要本人把关（AI 自己说写完不算）", it3["sensitive"])
od = D.make_item(item("L10", "等本人定周末去不去团建", "2026-11-05", owner_decides=True), DAY, floor)
check("研判标了「你来定」的要本人把关", od["sensitive"])
old_prog = {"verdict": "progress", "confidence": "高", "evidence": [{"doc": doc("pc_human", "2026-11-01 10:00", "本人", "会话", "青禾方案我在看呢先这样"), "quote": "青禾方案我在看呢先这样"}],
            "answer": "在看", "why": "", "note": ""}
it3["led"]["history"].append({"day": "2026-11-05", "mode": "night", "change": "progress", "note": "研判交给 AI", "status": "open"})
check("进展比账本最后一笔旧 → 不记", D.decide(it3, old_prog)[0] == "none")
new_prog = dict(old_prog, evidence=[{"doc": P0[1], "quote": "然后青禾那个方案我自己在看"}])
check("进展比账本最后一笔新 → 记一笔", D.decide(it3, new_prog)[0] == "note", str(D.decide(it3, new_prog)[:2]))


# ---------------------------------------------------------------- 整轮：假模型
def fake_judge(n, batch):
    out = {}
    for it, ds in batch:
        labels = {}
        for k, (_, d, _) in enumerate(ds, 1):
            labels.setdefault(d["src"] + ("书" if "书房" in d["text"] else ""), f"E{k}")
        if it["id"] == "L1" and "pc_human" in labels:
            out[it["id"]] = D.norm_row({"verdict": "done", "confidence": "高", "answer": "本人说订阅已经弄了，不需要了",
                                        "evidence": [{"e": labels["pc_human"], "quote": "云盘的订阅，这个已经弄了"}]}, ds)
        elif it["id"] == "L2" and "pc_human" in labels:
            out[it["id"]] = D.norm_row({"verdict": "done", "confidence": "高", "answer": "本人说暂时不动，不注销",
                                        "evidence": [{"e": labels["pc_human"], "quote": "第四个阿木的视频号暂时不动"}]}, ds)
        elif it["id"] == "L4" and "wechat_other" in labels:
            out[it["id"]] = D.norm_row({"verdict": "done", "confidence": "高", "answer": "老周发来了",
                                        "evidence": [{"e": labels["wechat_other"], "quote": "旅游照片发你了"}]}, ds)
        else:
            out[it["id"]] = D.norm_row({"verdict": "open"}, ds)
    return out, {"calls": 1, "seconds": 1, "cost": 0.01, "input_tokens": 0, "output_tokens": 0}


L.save(ledger())
doc_ = D.dream(DAY, asof=ASOF, pool=pool(), judge_fn=fake_judge, say=lambda m: None)
acts = {r["id"]: r["action"] for r in doc_["items"]}
check("整轮：L1 关、L2 关、L4 关、L7 不动", acts.get("L1") == "close" and acts.get("L2") == "close" and acts.get("L4") == "close" and acts.get("L7") == "none", str(acts))
check("收据计数", doc_["counts"]["close"] == 3, str(doc_["counts"]))
md = D.render_md(doc_, dry=True)
check("收据 md 写了依据和试运行", "试运行" in md and "云盘的订阅" in md)
late = D.dream(DAY, asof=ASOF, pool=pool(), judge_fn=fake_judge, say=lambda m: None, deadline=-1)
check("过了截止的批不开：条目都不动", late["counts"]["close"] == 0 and late["stats"]["late_batches"] >= 1, str(late["stats"]))

led0 = L.load()
led0["items"][3]["status"] = "done"          # 核对期间网页上把 L4 关了
L.save(led0)
changes = D.apply_ledger(led0, doc_, DAY)
st = {x["id"]: x["status"] for x in led0["items"]}
check("落账本：L1 done、L2 done", st["L1"] == "done" and st["L2"] == "done", str(st))
check("核对期间已被关掉的不动", not any(c["id"] == "L4" for c in changes), str(changes))
h1 = led0["items"][0]["history"][-1]
check("history 记 mode=dream、带原话和指纹", h1["mode"] == "dream" and "云盘的订阅" in h1["note"] and h1.get("ref") and led0["items"][0].get("closed") == "2026-11-09", str(h1))
check("飞书只记真改了的（L4 没改，不记）", D.add_unreported(doc_, changes) == 2 and {x["id"] for x in D.load_unreported()} == {"L1", "L2"})
D.mark_reported(["L1", "L2"])
led0["items"][0]["status"] = "open"          # 假装又挂上了（本人没动它）：同一句原话不再记
again = D.apply_ledger(led0, doc_, DAY)
check("同一句原话不重复记", not any(c["id"] == "L1" for c in again) and sum(1 for h in led0["items"][0]["history"] if h.get("mode") == "dream") == 1, str(again))

# 请你确认只记一次
cdoc = {"asof": "2026-11-12 03:00:00", "day": DAY, "items": [
    {"id": "L1", "text": "x", "action": "confirm", "verdict": "done", "basis": "本人说「a」", "answer": "", "evidence": [{"quote": "第一句原话说的是这件事", "ts": ts("2026-11-09 10:00")}]}]}
lc = ledger()
c1 = D.apply_ledger(lc, cdoc, DAY)
cdoc["items"][0]["evidence"] = [{"quote": "第二句不一样的原话说这件事", "ts": ts("2026-11-10 10:00")}]
c2 = D.apply_ledger(lc, cdoc, DAY)
check("请你确认每条只记一次", len(c1) == 1 and c1[0]["action"] == "confirm" and c2 == [] and lc["items"][0]["status"] == "open", f"{c1} {c2}")

# ---------------------------------------------------------------- 飞书一节、已报告
lr = ledger()
ch = D.apply_ledger(lr, doc_, DAY)
D.add_unreported(doc_, ch)
with flags():
    check("开关关着：飞书一个字不加", D.feishu_lines() == ([], []))
with flags(ledger_dream=True):
    lines, rids = D.feishu_lines()
    check("开关开着：写「账本核对」", lines and lines[0].startswith("**账本核对**") and set(rids) == {"L1", "L2", "L4"}, str(lines))
    check("一行一条带依据、时刻里的冒号不截", any("云盘" in x and "已办" in x for x in lines) and any("11-13 决定是否注销" in x for x in lines), str(lines))
    D.mark_reported(["L1", "L2"])
    lines2, rids2 = D.feishu_lines()
    check("发布成功后写过的清掉", rids2 == ["L4"], str(rids2))
    D.mark_reported(rids2)
    check("都报过了：不写", D.feishu_lines() == ([], []))

# ---------------------------------------------------------------- publish：飞书一节、发布成功后才清
from skel import publish as P  # noqa: E402
ED = {"headline": "某天", "threads": [{"id": "T1", "title": "某事", "time": "9:10–10:00", "place": "公司", "who": "某甲", "summary": "s。", "result": "r", "anchor": "9:30",
                                      "steps": [], "level": "main", "ids": ["a1"]}], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [], "agent": []}
D.add_unreported(doc_, ch)
with flags():
    rep0 = {}
    md0, _ = P.feishu_markdown_edit(DAY, "night", None, json.loads(json.dumps(ED)), "http://x/1", [], report=rep0)
    check("publish：开关关着，飞书没有这一节、不记已报告", "账本核对" not in md0 and "dream_reported" not in rep0, md0)
with flags(ledger_dream=True):
    rep1 = {}
    md1, _ = P.feishu_markdown_edit(DAY, "night", None, json.loads(json.dumps(ED)), "http://x/1", [], report=rep1)
    check("publish：开关开着，飞书写这一节、记下要清的编号", "**账本核对**" in md1 and set(rep1.get("dream_reported") or []) == {"L1", "L2", "L4"}, md1)
    check("publish：渲染飞书本身不清（发布成功后才清）", {x["id"] for x in D.load_unreported()} == {"L1", "L2", "L4"})
    D.mark_reported(rep1["dream_reported"])

# ---------------------------------------------------------------- run()：开关、试运行
L.save(ledger())
orig_dream = D.dream
D.dream = lambda day, asof=None, cwd=None, say=None, **kw: orig_dream(day, asof=ASOF, pool=pool(), judge_fn=fake_judge, say=lambda m: None)
try:
    D.run(DAY, dry=True, say=lambda m: None)
    st = {x["id"]: x["status"] for x in L.load()["items"]}
    check("试运行不改账本、不记飞书", st["L1"] == "open" and st["L2"] == "open" and not D.load_unreported(), str(st))
    check("试运行收据写 .dryrun", os.path.exists(os.path.join(os.environ["SKEL_UNDERSTAND_ROOT"], DAY, "08_账本核对.dryrun.md")))
    D.run(DAY, dry=False, say=lambda m: None)
    st = {x["id"]: x["status"] for x in L.load()["items"]}
    check("正式跑改账本", st["L1"] == "done" and st["L2"] == "done" and st["L4"] == "done", str(st))
    check("正式跑记进下次飞书", {x["id"] for x in D.load_unreported()} == {"L1", "L2", "L4"})
    check("正式跑收据写了账本实际改了几处", "账本实际改了 3 处" in open(os.path.join(os.environ["SKEL_UNDERSTAND_ROOT"], DAY, "08_账本核对.md"), encoding="utf-8").read())
finally:
    D.dream = orig_dream
with flags():
    check("命令行：开关关着不跑", D.main(["--day", DAY]) == 0)

# ---------------------------------------------------------------- 做梦候选、微信原料
dp = os.path.join(TMP, "candidates.jsonl")
with open(dp, "w", encoding="utf-8") as f:
    f.write(json.dumps({"date": "2026-11-10", "id": "U1", "kind": "owner_candidate", "who": "本人", "title": "订阅已处理",
                        "body": "2026-11-09，本人说订阅这个已经弄了。L1 仍 open。", "evidence": {"file": "x", "line": 1, "quote": "订阅这个已经弄了，不需要了"}}, ensure_ascii=False) + "\n")
    f.write(json.dumps({"date": "2026-11-10", "id": "U2", "kind": "memory_candidate", "title": "别这样做", "body": "x", "evidence": {"quote": "以后别这样做事情了"}}, ensure_ascii=False) + "\n")
    f.write("不是 json\n")
dd = D.read_dream(ts("2026-11-01 00:00"), ts(ASOF), path=dp)
check("做梦候选：只读 owner_candidate、坏行跳过", len(dd) == 1 and dd[0]["text"] == "订阅这个已经弄了，不需要了", str(dd))
check("做梦候选：时刻取正文里的日期", dd and R.mdhm(dd[0]["ts"]).startswith("11-09"), str(dd and R.mdhm(dd[0]["ts"])))
check("做梦候选：没配就跳过", D.read_dream(0, ts(ASOF), path=os.path.join(TMP, "nope.jsonl")) == [])

wx = os.path.join(TMP, "wx")
for d_ in ("2026-11-08", "2026-11-09"):
    os.makedirs(os.path.join(wx, d_, "chats"), exist_ok=True)
    msgs = [{"ts": ts("2026-11-08 14:00"), "from": "老周", "kind": "text", "text": "旅游照片发你了"},
            {"ts": ts("2026-11-08 14:05"), "from": "老周", "kind": "voice", "text": "[语音 3s] 你看一下"},
            {"ts": ts("2026-11-08 14:30"), "from": "me", "kind": "quote", "text": "收到了"}]
    json.dump({"name": "老周", "type": "private", "messages": msgs}, open(os.path.join(wx, d_, "chats", "老周__1.json"), "w"), ensure_ascii=False)
json.dump({"name": "广告", "type": "private", "ad": True, "messages": [{"ts": ts("2026-11-08 15:00"), "from": "广告", "kind": "text", "text": "推广找我"}]},
          open(os.path.join(wx, "2026-11-08", "chats", "广告__2.json"), "w"), ensure_ascii=False)
json.dump({"name": "某群", "type": "group", "messages": [{"ts": ts("2026-11-08 16:00"), "from": "路人", "kind": "text", "text": "大家好", "role": "context"}]},
          open(os.path.join(wx, "2026-11-08", "chats", "某群__3.json"), "w"), ensure_ascii=False)
w = D.read_wechat(ts("2026-11-08 00:00"), ts("2026-11-10 00:00"), root=wx)
check("微信：两天原料里同一条只留一条、营销号不读", len(w) == 3 and not any("推广" in x["text"] for x in w), str([(x["src"], x["text"]) for x in w]))
zhou = next((x for x in w if x["src"] == "wechat_other" and x["who"] == "老周"), {})
check("微信：对方连着发的并成一段、语音去掉头", "你看一下" in zhou.get("text", "") and "[语音" not in zhou.get("text", ""), str(zhou))
check("微信：本人的引用回复也读、是 wechat_me", any(x["src"] == "wechat_me" and x["who"] == "本人" and x["text"] == "收到了" for x in w), str(w))
check("微信：群里的上下文消息标出来", any(x.get("context") and x["text"] == "大家好" for x in w), str(w))

# ---------------------------------------------------------------- 学反馈：隐藏的、最近按原话关掉的也列出来
from skel import learn  # noqa: E402
lg = ledger()
lg["items"][6]["status"] = "done"
lg["items"][6]["history"].append({"day": time.strftime("%Y-%m-%d"), "mode": "dream", "change": "done", "note": "账本核对：本人说已办", "status": "done"})
lg["items"][6]["history"].append({"day": time.strftime("%Y-%m-%d"), "mode": "night", "change": "note", "note": "之后又记了一笔", "status": "done"})
lg["items"][1]["remind_on"] = "2099-01-01"
L.save(lg)
txt = learn.ledger_text()
check("学反馈：提醒日没到的、交给 AI 办的也列", "L2" in txt and "L3" in txt and "平时不放到本人面前" in txt, txt[-600:])
check("学反馈：最近按原话关掉的列出来（之后又记过别的也算）、能改回来", "L7" in txt and "关错了" in txt, txt[-400:])

# ---------------------------------------------------------------- 外壳
import run_understand as RU  # noqa: E402
check("外壳：有超时、能 --skip", "ledger_dream" in RU.TIMEOUT)
check("开关名认得", "ledger_dream" in features.EXTRA)

print(f"\n{'全部通过' if not FAILS else f'{len(FAILS)} 项失败：' + '、'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
