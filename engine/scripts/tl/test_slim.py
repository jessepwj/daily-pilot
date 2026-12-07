"""test_slim：核对 2026-10-17 的两件事（全部在临时目录里跑，不碰外接硬盘上的真数据）：
  一、日页瘦身：嵌进页面的数据去掉页面用不到的（skel、ledger、people、misc；新格式的顶层 decisions/todos/questions；事件 meta 里画图用不到的键改成点开「更多信息」时按需取），
     事件文件和传进来的 data 不动；老格式页面照旧；按需取的接口 GET /api/event-meta 对得上、对不上（stale）、没有这件事、坏参数都有交代。
  二、显示这次整理的问题和没理解到的时段：tl/status.py run_info 读 理解/<日>/07_published_*.json 的 problems 和 missing_blocks（老文件没有这两个字段、坏条目、试运行的都不报错），
     GET /api/status?day= 带 run；页面脚本里有对应的渲染。
  cd scripts && python3 tl/test_slim.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import http.client
import json
import os
import re
import sys
import tempfile
import threading
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="tl-slim-test-")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
from tl import core  # noqa: E402
core.TL_ROOT = os.path.join(TMP, "tl")
core.PHONES = os.path.join(TMP, "phones")
from skel import ledger as L  # noqa: E402
from tl import serve as S  # noqa: E402
from tl import status as ST  # noqa: E402
from tl import pageitems, view  # noqa: E402
view.TL_ROOT = core.TL_ROOT

FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def payload_of(html):
    m = re.search(r'<script type="application/json" id="payload">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


DAY = "2026-10-16"
OLD_DAY = "2026-10-12"
BIG_META = {"path": "/data/个人记录/微信/原料/x.json", "pkg": "com.tencent.xin", "texts_full": ["一大段画面文字逐字稿" * 20], "inbox": "眼镜", "thumbs": ["photos/a.jpg"]}
EVENTS = [
    {"id": "pic0820", "lane": "画面", "kind": "scene", "title": "拍到桌面", "s": 30000, "e": 30001, "imp": 2, "detail": "08:20 拍了一张", "meta": dict(BIG_META)},
    {"id": "app0900", "lane": "手机", "kind": "app", "title": "微信", "s": 32400, "e": 33000, "imp": 1, "cat": "聊天", "meta": {"pkg": "com.tencent.xin"}},
    {"id": "rec1000", "lane": "录音", "kind": "speech", "title": "说话", "s": 36000, "e": 36600, "imp": 1, "meta": {"me": 50, "other": 10, "total": 100, "src": ["apprec"], "rows": 4}},
    {"id": "loc0700", "lane": "位置", "kind": "stay", "title": "家", "s": 25200, "e": 26000, "imp": 1, "cat": "home", "meta": {"lat": 30.6, "lon": 104.1, "kind": "home", "named": True, "unsure": False}},
    {"id": "mv0730", "lane": "位置", "kind": "move", "title": "路上", "s": 27000, "e": 27600, "imp": 1, "meta": {"mode": "开车", "km": 1.2, "steps": 0, "from": "家", "to": "公司"}},
    {"id": "pic0830", "lane": "画面", "kind": "scene", "title": "只有缩略图", "s": 30600, "e": 30601, "imp": 1, "meta": {"thumbs": ["photos/b.jpg"]}},
    {"id": "ntf0910", "lane": "通知", "kind": "notify", "title": "没有 meta 的事件", "s": 33000, "e": 33000, "imp": 1},
]
DATA_THREADS = {"version": 1, "day": DAY, "phone": "main", "generated": "2026-10-17T02:29:20", "lanes": core.LANES, "summary": {"steps": 10}, "sources": {"步数": {"ok": True, "n": 1}},
                "events": EVENTS, "links": [], "decisions": [{"text": "老位置的决定"}], "todos": [{"text": "老位置的待办"}], "questions": ["老位置的问题"], "story": "概述", "core": [], "hours": {},
                "skel": {"orig": {"decisions": ["很大的原稿" * 50]}, "edit": {"x": "y" * 500}}, "ledger": [{"ledger_id": "L1"}], "people": [{"who": "老陈"}], "misc": ["杂项"],
                "headline": "标题", "threads": [{"id": "T1", "title": "一件事", "anchor": "08:30", "level": "main", "ids": ["pic0820"]}],
                "shown": {"decisions": [{"text": "放出的决定", "thread": "T1", "quote": "原话", "ids": ["pic0820"]}], "todos": [{"text": "放出的待办", "who": "本人", "thread": "T1", "ledger_id": "L1"}], "questions": [{"q": "要确认的", "thread": "T1"}]},
                "folded": {"decisions": [], "todos": [{"text": "折叠的待办", "thread": "T1", "fold_reason": "待确认"}]}}
DATA_OLD = {"version": 1, "day": OLD_DAY, "phone": "main", "generated": "2026-10-13T02:00:00", "lanes": core.LANES, "events": [EVENTS[0]], "links": [], "decisions": [{"text": "旧格式决定"}],
            "todos": [{"text": "旧格式待办", "who": "本人"}], "questions": ["旧格式问题"], "story": "", "core": [], "hours": {}, "skel": {"orig": {}}, "people": [], "misc": []}

# ============================================================ 一、瘦身
snap = json.dumps(DATA_THREADS, sort_keys=True)
sl = view._slim_data(DATA_THREADS)
check("瘦身：不改传进来的 data", json.dumps(DATA_THREADS, sort_keys=True) == snap)
check("瘦身：skel、ledger、people、misc 去掉（页面脚本、pageitems、learn 都不读）", not ({"skel", "ledger", "people", "misc"} & set(sl)))
check("瘦身：新格式（有 threads）去掉顶层 decisions、todos、questions（页面只读 threads/shown/folded），threads/shown/folded 原样", not ({"decisions", "todos", "questions"} & set(sl)) and sl["threads"] == DATA_THREADS["threads"] and sl["shown"] == DATA_THREADS["shown"] and sl["folded"] == DATA_THREADS["folded"])
check("瘦身：页面用的顶层字段都在（day、phone、generated、lanes、summary、sources、events、links、story、core、hours、headline）",
      all(k in sl for k in ("day", "phone", "generated", "lanes", "summary", "sources", "events", "links", "story", "core", "hours", "headline", "version")))
old_sl = view._slim_data(DATA_OLD)
check("瘦身：旧格式（没有 threads）保留 decisions、todos、questions，照旧画「决定和待办」两张卡", old_sl["decisions"] == DATA_OLD["decisions"] and old_sl["todos"] == DATA_OLD["todos"] and old_sl["questions"] == DATA_OLD["questions"] and "skel" not in old_sl)
by = {e["id"]: e for e in sl["events"]}
check("瘦身：meta 只留画图用的键（thumbs、me、total、kind、unsure、mode、km、steps），有别的键的事件带 xm=1",
      by["pic0820"]["meta"] == {"thumbs": ["photos/a.jpg"]} and by["pic0820"]["xm"] == 1 and by["rec1000"]["meta"] == {"me": 50, "total": 100} and by["rec1000"]["xm"] == 1
      and by["loc0700"]["meta"] == {"kind": "home", "unsure": False} and by["mv0730"]["meta"] == {"mode": "开车", "km": 1.2, "steps": 0} and by["app0900"].get("meta") is None and by["app0900"]["xm"] == 1, str(by["pic0820"]))
check("瘦身：meta 只有缩略图 → 没有「更多信息」（不带 xm）；没有 meta 的事件原样", "xm" not in by["pic0830"] and by["pic0830"]["meta"] == {"thumbs": ["photos/b.jpg"]} and by["ntf0910"] == EVENTS[6])
check("瘦身：事件的别的字段原样（id、lane、kind、title、s、e、imp、detail、cat、place）", all(by[e["id"]].get(k) == e.get(k) for e in EVENTS for k in ("id", "lane", "kind", "title", "s", "e", "imp", "detail", "cat", "place")))

html = view.render_day(DATA_THREADS, "2026-10-15", None)
pl = payload_of(html)
check("render_day：嵌进页面的是瘦身后的数据，页面里再没有 skel 原稿和大段 meta", pl and "很大的原稿" not in html and "一大段画面文字逐字稿" not in html and "com.tencent.xin" not in html and "skel" not in pl["data"])
check("render_day：JSON 用紧凑写法（逗号冒号后没有空格），页面脚本和 pageitems 都读得出", '"day":"2026-10-16"' in html.split('id="payload">')[1].split("</script>")[0] and pl["data"]["day"] == DAY)
os.makedirs(os.path.join(core.TL_ROOT, "html"), exist_ok=True)
os.makedirs(os.path.join(core.TL_ROOT, "events"), exist_ok=True)
json.dump(DATA_THREADS, open(os.path.join(core.TL_ROOT, "events", f"{DAY}.json"), "w", encoding="utf-8"), ensure_ascii=False)
json.dump(DATA_OLD, open(os.path.join(core.TL_ROOT, "events", f"{OLD_DAY}.json"), "w", encoding="utf-8"), ensure_ascii=False)
view.write(DATA_THREADS)
view.write(DATA_OLD)
items = pageitems.page_items(DAY)
check("pageitems 读瘦身后的页面：新格式条目（放出的决定、待办、问题、折叠的待办）一样出得来", [(x["kind"], x["text"]) for x in items] == [("决定", "放出的决定"), ("待办", "放出的待办"), ("问题", "要确认的"), ("待办", "折叠的待办")], str(items))
items_old = pageitems.page_items(OLD_DAY)
check("pageitems 读瘦身后的旧格式页面：待办、决定、问题还在", [(x["kind"], x["text"]) for x in items_old] == [("待办", "旧格式待办"), ("决定", "旧格式决定"), ("问题", "旧格式问题")], str(items_old))
check("瘦身只影响页面：事件文件里 skel、meta 全部还在", json.load(open(os.path.join(core.TL_ROOT, "events", f"{DAY}.json"), encoding="utf-8"))["skel"] == DATA_THREADS["skel"])

# ---------- 页面脚本
js = view._DAY_JS
check("页面脚本：「更多信息」有 xm 就点开才向 /api/event-meta 取（带 day、id、gen），取过的缓存；没有 xm 的老页面照旧直接列出", "/api/event-meta?day=" in js and "function xmLoad" in js and "XM[id]=j.meta" in js and "j.stale" in js and "e.xm&&e.xid" in js and '"toggle"' in js)
check("页面脚本：这次整理的问题和没理解到的时段从状态接口的 run 读（不嵌进页面），画在泳道图、一天的经过、竖向时间图和问题小块里", all(x in js for x in ("function onRun", "TLFB.state.run", "missing_blocks", 'class="mbk"', "function mbOf", "function placeMissVT", "这段没理解到", "这次整理的问题")) and "onRun();}" in js)
check("页面骨架有 #s-run；样式有 .runp、.mbk", 'id="s-run"' in html and ".runp" in html and ".mbk{" in html)
from tl import fbkit  # noqa: E402
check("fbkit：状态接口的 run 存进 TLFB.state.run", "S.run=j.run||null" in fbkit.JS and "run:null" in fbkit.JS)

# ============================================================ 一b、原话核对（✗ / ≈）标进条目
QC_DAY = "2026-10-11"
ED = {"decisions": [{"text": "决定A", "show": True, "quote": "q1"}, {"text": "决定B", "show": False, "quote": "q2"}],
      "todos": [{"text": "待办A", "show": True, "quote": "q3"}, {"text": "待办B", "show": False, "quote": "q4"}, {"text": "待办C", "show": False, "quote": ""}],
      "_meta": {"map": {"decisions": {"0": 0, "1": 1}, "todos": {"2": 0, "0": 1, "1": 2}}}}      # 候选序号 → edit 序号
DATA_QC = {"day": QC_DAY, "events": [], "links": [], "threads": [{"id": "T1", "title": "一件事"}], "skel": {"edit": ED},
           "shown": {"decisions": [{"text": "决定A", "quote": "q1", "thread": "T1"}], "todos": [{"text": "待办A", "quote": "q3", "thread": "T1"}], "questions": []},
           "folded": {"decisions": [{"text": "决定B", "quote": "q2", "thread": "T1"}], "todos": [{"text": "待办B", "quote": "q4", "thread": "T1"}, {"text": "待办C", "quote": "", "thread": "T1"}]}}


def put_check(day, items):
    d = os.path.join(core.TL_ROOT, "理解", day)
    os.makedirs(d, exist_ok=True)
    json.dump({"day": day, "items": items}, open(os.path.join(d, "06_check.json"), "w", encoding="utf-8"), ensure_ascii=False)


CK = [{"kind": "decisions", "idx": 0, "text": "决定A（候选）", "quote": "q1", "status": "exact"}, {"kind": "decisions", "idx": 1, "text": "决定B（候选）", "quote": "q2", "status": "missing"},
      {"kind": "todos", "idx": 2, "text": "待办A（候选）", "quote": "q3", "status": "missing"}, {"kind": "todos", "idx": 0, "text": "待办B（候选）", "quote": "q4", "status": "partial"},
      {"kind": "todos", "idx": 1, "text": "待办C（候选）", "quote": "", "status": "no_quote"}]
put_check(QC_DAY, CK)
snap = json.dumps(DATA_QC, sort_keys=True)
o = view._with_quote_checks(DATA_QC)
check("原话核对（新格式）：没找到、只找到大半的按 候选序号→edit 序号 标到对应条目（放出的、折叠的都标），找到的、没有原话的不标", o["shown"]["decisions"][0].get("qc") is None and o["folded"]["decisions"][0].get("qc") == "missing"
      and o["shown"]["todos"][0].get("qc") == "missing" and o["folded"]["todos"][0].get("qc") == "partial" and o["folded"]["todos"][1].get("qc") is None, str(o["shown"]) + str(o["folded"]))
check("原话核对：不改传进来的 data", json.dumps(DATA_QC, sort_keys=True) == snap and "qc" not in json.dumps(DATA_QC))
ck2 = json.loads(json.dumps(CK))
ck2[1]["quote"] = "换了一句"
put_check(QC_DAY, ck2)
check("原话核对：核对结果里的原话和 edit 里的对不上（老成稿的核对）→ 不标，免得标错条目", "qc" not in json.dumps(view._with_quote_checks(DATA_QC)["folded"]["decisions"]))
put_check(QC_DAY, CK)
bad = json.loads(json.dumps(DATA_QC))
bad["shown"]["todos"].append({"text": "多出来的", "thread": "T1"})
check("原话核对：shown 和 edit 的条数对不上 → 这一类不标，不抛", "qc" not in json.dumps(view._with_quote_checks(bad)["shown"]["todos"]))
no_map = json.loads(json.dumps(DATA_QC))
no_map["skel"]["edit"].pop("_meta")
check("原话核对：没有候选序号映射 → 不标，不抛", view._with_quote_checks(no_map) is no_map)
check("原话核对：没有 06_check.json（今天还没整理过）→ 原样返回", view._with_quote_checks(dict(DATA_QC, day="2026-10-01")) is not None and "qc" not in json.dumps(view._with_quote_checks(dict(DATA_QC, day="2026-10-01"))))
d_bad = os.path.join(core.TL_ROOT, "理解", "2026-10-02")
os.makedirs(d_bad, exist_ok=True)
open(os.path.join(d_bad, "06_check.json"), "w").write("{坏")
check("原话核对：06_check.json 是坏 JSON → 不标，不抛", "qc" not in json.dumps(view._with_quote_checks(dict(DATA_QC, day="2026-10-02"))))
json.dump({"items": "不是列表"}, open(os.path.join(d_bad, "06_check.json"), "w"))
check("原话核对：items 不是列表 → 不标，不抛", "qc" not in json.dumps(view._with_quote_checks(dict(DATA_QC, day="2026-10-02"))))
LEG = {"day": QC_DAY, "events": [], "links": [], "decisions": [{"text": "旧格式决定X", "quote": "a"}, {"text": "旧格式决定Y"}], "todos": [{"text": "旧格式待办Z", "quote": "b"}]}
put_check(QC_DAY, [{"kind": "decisions", "idx": 0, "text": "旧格式决定X", "quote": "a", "status": "missing"}, {"kind": "decisions", "idx": 1, "text": "旧格式决定Y", "status": "exact"}, {"kind": "todos", "idx": 0, "text": " 旧格式待办Z ", "quote": "b", "status": "partial"}])
ol = view._with_quote_checks(LEG)
check("原话核对（旧格式，没有 threads）：按（决定|待办，正文）对，标到顶层 decisions、todos", ol["decisions"][0].get("qc") == "missing" and ol["decisions"][1].get("qc") is None and ol["todos"][0].get("qc") == "partial" and "qc" not in json.dumps(LEG))
put_check(QC_DAY, CK)
html_qc = view.render_day(DATA_QC)
pl_qc = payload_of(html_qc)["data"]
check("render_day：qc 随 shown / folded 嵌进页面（瘦身之前标好）", pl_qc["folded"]["decisions"][0]["qc"] == "missing" and pl_qc["shown"]["todos"][0]["qc"] == "missing" and pl_qc["folded"]["todos"][0]["qc"] == "partial")
check("pageitems 读带 qc 的页面照常出条目", [x["text"] for x in pageitems.items_from(pl_qc)] == ["决定A", "待办A", "决定B", "待办B", "待办C"])
js = view._DAY_JS
check("页面脚本：qcH 在放出的决定、待办、折叠的决定、待办和旧格式两张卡的条目下写「✗ 原文里没找到这句：「原话」」/「≈ 只找到大半」", "function qcH" in js and "✗ 原文里没找到这句" in js and "≈ 原文里只找到这句的大半" in js and js.count("qcH(") >= 7 and ".qcx.qm" in view._DAY_CSS and "qcx qm" in js)

# ============================================================ 二、run_info
def pub(day, mode, **kw):
    d = os.path.join(core.TL_ROOT, "理解", day)
    os.makedirs(d, exist_ok=True)
    rec = {"day": day, "mode": mode, "dry_run": False, "published_at": f"{day}T13:30:00", "problems": []}
    rec.update(kw)
    json.dump(rec, open(os.path.join(d, f"07_published_{mode}.json"), "w", encoding="utf-8"), ensure_ascii=False)


check("run_info：这天没有发布过 → None", ST.run_info("2026-10-01") is None and ST.run_info("乱写") is None and ST.run_info(None) is None)
pub("2026-10-02", "night", problems=[])
check("run_info：老文件（problems 空、没有 missing_blocks）→ None，页面什么都不显示", ST.run_info("2026-10-02") is None)
pub("2026-10-03", "night", problems=["综合判断这次没成功，发的是旧格式（超时）", "  2 条原话在原文没找到  ", "", 5, None])
r = ST.run_info("2026-10-03")
check("run_info：problems 一句一句完整返回（去首尾空白，空的和不是文字的跳过），没有 missing_blocks 不报错", r["problems"] == ["综合判断这次没成功，发的是旧格式（超时）", "2 条原话在原文没找到"] and r["missing_blocks"] == [] and r["mode"] == "night" and r["mode_zh"] == "夜里那次整理", str(r))
long_s = "很长的一句完整的话，" * 60
pub("2026-10-04", "noon", problems=[long_s], missing_blocks=[{"start": "10:20", "end": "11:40", "why": "录音转写失败"}, {"start": "08:00", "end": "08:30", "why": "手机没连上"}])
r = ST.run_info("2026-10-04")
check("run_info：一句话不截断（几百字原样）；missing_blocks 按开始时刻排，带秒数 s、e", r["problems"] == [long_s.strip()] and [(b["start"], b["end"], b["s"], b["e"], b["why"]) for b in r["missing_blocks"]] == [("08:00", "08:30", 28800, 30600, "手机没连上"), ("10:20", "11:40", 37200, 42000, "录音转写失败")], str(r))
pub("2026-10-05", "night", missing_blocks=[{"start": "09:50"}, {"start": "12:00", "end": "11:00", "why": "倒了"}, {"start": "x", "end": "y"}, "乱七八糟", {"start": "13:00", "end": "13:00"}, {"start": "23:00", "end": "24:00", "why": "到午夜"}, {"start": "25:00", "end": "26:00"}, {"start": "10:00", "end": "10:30"}], problems="不是列表")
r = ST.run_info("2026-10-05")
check("run_info：坏条目（缺字段、结束不晚于开始、格式不对、不是 dict、超过 24:00）跳过不报错；24:00 算午夜；没写原因给空串；problems 不是列表当没有",
      [(b["start"], b["end"], b["why"]) for b in r["missing_blocks"]] == [("10:00", "10:30", ""), ("23:00", "24:00", "到午夜")] and r["problems"] == [], str(r))
pub("2026-10-06", "noon", dry_run=True, problems=["试运行的问题"])
check("run_info：试运行（dry_run）的发布不算", ST.run_info("2026-10-06") is None)
pub("2026-10-07", "noon", published_at="2026-10-07T13:30:00", problems=["中午的问题"])
pub("2026-10-07", "night", published_at="2026-10-08T02:29:00", problems=["夜里的问题"])
check("run_info：中午和夜里都发布过 → 取发布时间最晚的那次（夜里）", ST.run_info("2026-10-07")["problems"] == ["夜里的问题"] and ST.run_info("2026-10-07")["published_at"] == "2026-10-08T02:29:00")
pub("2026-10-07", "night", published_at="2026-10-07T02:00:00", problems=["夜里的问题"])
check("run_info：反过来中午更晚就取中午", ST.run_info("2026-10-07")["problems"] == ["中午的问题"])
d9 = os.path.join(core.TL_ROOT, "理解", "2026-10-09")
os.makedirs(d9, exist_ok=True)
open(os.path.join(d9, "07_published_night.json"), "w").write("{坏的 json")
check("run_info：文件是坏 JSON → None，不抛", ST.run_info("2026-10-09") is None)
pub("2026-10-10", "night", problems=[f"问题 {i}" for i in range(100)], missing_blocks=[{"start": "01:00", "end": "01:10", "why": f"{i}"} for i in range(100)])
r = ST.run_info("2026-10-10")
check("run_info：条数有上限（防坏文件撑爆接口）", len(r["problems"]) == ST.RUN_MAX_ITEMS and len(r["missing_blocks"]) == ST.RUN_MAX_ITEMS)

# ============================================================ HTTP：/api/status 带 run、/api/event-meta
os.makedirs(os.path.dirname(L.path()), exist_ok=True)
L.save({"version": 1, "items": []})
os.makedirs(os.path.dirname(S.answers_path()), exist_ok=True)
open(S.answers_path(), "w").write("")
orig_mount = os.path.ismount
os.path.ismount = lambda p: True if p == core.DISK else orig_mount(p)
srv = S.Server(("127.0.0.1", 0), S.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
TODAY = time.strftime("%Y-%m-%d")


def call(path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request("GET", path, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        return r.status, json.loads(data.decode("utf-8"))
    except ValueError:
        return r.status, data


pub(TODAY, "night", problems=["今天这次整理的一个问题"], missing_blocks=[{"start": "10:20", "end": "11:40", "why": "录音转写失败"}])
st, j = call(f"/api/status?day={TODAY}")
check("GET /api/status?day=：带 run（问题、没理解到的时段，实时读 07_published）", st == 200 and j["run"]["problems"] == ["今天这次整理的一个问题"] and j["run"]["missing_blocks"][0]["s"] == 37200, str(j.get("run")))
pub(TODAY, "night", problems=["换了一句话"], missing_blocks=[])
st, j = call(f"/api/status?day={TODAY}")
check("发布文件改了，下一次读状态就是新的（不用重出页面）", st == 200 and j["run"]["problems"] == ["换了一句话"] and j["run"]["missing_blocks"] == [])
st, j = call(f"/api/status?day=2026-10-01")
check("没发布过的日子 run 是 null", st == 200 and j["run"] is None)
st, j = call("/api/status?page=index")
check("总览页的状态没有 run", st == 200 and j["run"] is None)
st, j = call("/api/status?page=other")
check("别的页面的状态没有 run", st == 200 and j["run"] is None)

st, j = call(f"/api/event-meta?day={DAY}&id=pic0820&gen=2026-10-17T02:29:20")
check("GET /api/event-meta：取回这件事 meta 的全部字段（含页面里没嵌的）", st == 200 and j["ok"] and j["meta"] == BIG_META, str(j)[:200])
st, j = call(f"/api/event-meta?day={DAY}&id=pic0820")
check("event-meta：不带 gen 也能取", st == 200 and j["meta"]["pkg"] == "com.tencent.xin")
st, j = call(f"/api/event-meta?day={DAY}&id=pic0820&gen=2026-10-17T09:00:00")
check("event-meta：gen 对不上（事件文件在页面之后又重出过）→ stale，不给 meta，免得把别的事件的信息当成这件的", st == 200 and j == {"ok": True, "stale": True}, str(j))
st, j = call(f"/api/event-meta?day={DAY}&id=ntf0910")
check("event-meta：这件事没有 meta → 空 {}", st == 200 and j["meta"] == {})
st, j = call(f"/api/event-meta?day={DAY}&id=" + __import__("urllib.parse").parse.quote("不存在"))
check("event-meta：没有这个编号 → 空 {}，不报错", st == 200 and j["ok"] and j["meta"] == {})
st, j = call("/api/event-meta?day=2026-10-15&id=x")
check("event-meta：这天没有事件文件 → 404", st == 404 and not j["ok"], str(st))
st, j = call("/api/event-meta?day=" + __import__("urllib.parse").parse.quote("乱写") + "&id=x")
check("event-meta：day 不合法 → 400", st == 400)
st, j = call(f"/api/event-meta?day={DAY}")
check("event-meta：没有 id → 400", st == 400)
st, j = call(f"/api/event-meta?day={DAY}&id=" + "x" * 200)
check("event-meta：id 太长 → 400", st == 400)
st, j = call(f"/api/event-meta?day={DAY}&id=pic0820", headers={"Host": "evil.com"})
check("event-meta：同样过 Host 检查", st == 403, str(st))
# 事件文件更新后缓存跟着变
d2 = json.loads(json.dumps(DATA_THREADS))
d2["events"][0]["meta"]["pkg"] = "com.new"
d2["generated"] = "2026-10-17T10:00:00"
json.dump(d2, open(os.path.join(core.TL_ROOT, "events", f"{DAY}.json"), "w", encoding="utf-8"), ensure_ascii=False)
st, j = call(f"/api/event-meta?day={DAY}&id=pic0820&gen=2026-10-17T10:00:00")
check("event-meta：事件文件变了就重读（按修改时间和大小）", st == 200 and j["meta"]["pkg"] == "com.new", str(j)[:200])
st, j = call(f"/api/event-meta?day={DAY}&id=pic0820&gen=2026-10-17T02:29:20")
check("event-meta：旧页面（旧 gen）问新文件 → stale", j == {"ok": True, "stale": True})

# ============================================================ 三、gzip（页面压缩）：带 Accept-Encoding: gzip 才压；ETag 压缩版和原版分开
import gzip  # noqa: E402


def raw(path, headers=None, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request(method, path, headers=h)
    r = c.getresponse()
    body = r.read()
    hd = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, hd, body


PAGE = f"/{DAY}.html"
on_disk = open(os.path.join(core.TL_ROOT, "html", f"{DAY}.html"), "rb").read()
st, h0, b0 = raw(PAGE)
etag_id = h0.get("etag")
check("gzip：不带 Accept-Encoding 照旧回原文（200、没有 Content-Encoding、字节和文件一样），带 Vary: Accept-Encoding，ETag 是原来的强标记",
      st == 200 and "content-encoding" not in h0 and b0 == on_disk and h0.get("vary") == "Accept-Encoding" and etag_id and etag_id.startswith('"') and not etag_id.endswith('-gzip"') and int(h0["content-length"]) == len(b0))
st, h1, b1 = raw(PAGE, {"Accept-Encoding": "gzip"})
etag_gz = h1.get("etag")
check("gzip：带 gzip 且不带 If-None-Match → 200，Content-Encoding: gzip，解压后和原文一模一样，Content-Length 是压缩后的字节数，比原文小得多",
      st == 200 and h1.get("content-encoding") == "gzip" and gzip.decompress(b1) == on_disk and int(h1["content-length"]) == len(b1) and len(b1) < len(b0) // 2, f"{len(b1)}/{len(b0)}")
check("gzip：压缩版的 ETag 和原版不同（原版 \"abc\"、压缩版 \"abc-gzip\"），都是强标记；带 Vary", etag_gz == etag_id[:-1] + '-gzip"' and etag_gz != etag_id and h1.get("vary") == "Accept-Encoding")
st, h2, b2 = raw(PAGE, {"Accept-Encoding": "gzip", "If-None-Match": etag_gz})
check("gzip：带 gzip 又带压缩版的 ETag → 304，没有正文，ETag 和 Vary 还在", st == 304 and b2 == b"" and h2.get("etag") == etag_gz and h2.get("vary") == "Accept-Encoding" and "content-encoding" not in h2)
st, h3, b3 = raw(PAGE, {"If-None-Match": etag_id})
check("gzip：不带 gzip 带原版 ETag → 304", st == 304 and b3 == b"" and h3.get("etag") == etag_id)
st, h4, b4 = raw(PAGE, {"Accept-Encoding": "gzip", "If-None-Match": etag_id})
check("gzip：带 gzip 却拿原版的 ETag 来问 → 不判 304，回 200 的压缩版和压缩版的 ETag（两种表示不共用标记）", st == 200 and h4.get("content-encoding") == "gzip" and h4.get("etag") == etag_gz and gzip.decompress(b4) == on_disk)
st, h5, b5 = raw(PAGE, {"If-None-Match": etag_gz})
check("gzip：不带 gzip 却拿压缩版的 ETag 来问 → 200 回原文和原版的 ETag", st == 200 and "content-encoding" not in h5 and b5 == on_disk and h5.get("etag") == etag_id)
for ae, want in (("gzip;q=0", False), ("identity", False), ("br, gzip", True), ("deflate, br", False), ("*", True), ("*;q=0", False), ("gzip, deflate;q=0.5", True), ("GZIP", True), ("", False)):
    st, hh, bb = raw(PAGE, {"Accept-Encoding": ae})
    check(f"gzip：Accept-Encoding: {ae!r} → {'压缩' if want else '原文'}", st == 200 and (hh.get("content-encoding") == "gzip") == want and (gzip.decompress(bb) if want else bb) == on_disk)
st, hh, bb = raw(PAGE, {"Accept-Encoding": "gzip"}, method="HEAD")
check("gzip：HEAD 带 gzip → 没有正文，头和 GET 一样（Content-Encoding、压缩后的 Content-Length、压缩版 ETag）", st == 200 and bb == b"" and hh.get("content-encoding") == "gzip" and int(hh["content-length"]) == len(b1) and hh.get("etag") == etag_gz)
st, hh, bb = raw(PAGE, {"Accept-Encoding": "gzip", "If-None-Match": etag_gz}, method="HEAD")
check("gzip：HEAD 带 gzip 带压缩版 ETag → 304", st == 304 and bb == b"")
st, h6, b6 = raw(PAGE, {"Accept-Encoding": "gzip"})
check("gzip：同一页面压两次字节一样（mtime=0、有缓存）", b6 == b1 and h6.get("etag") == etag_gz)
TINY = '<html><script id="tl-fb-kit"></script>小页面</html>'      # 带反馈框标记：送出时不再塞反馈框，才真的小
open(os.path.join(core.TL_ROOT, "html", "tiny.html"), "w", encoding="utf-8").write(TINY)
st, ht, bt = raw("/tiny.html", {"Accept-Encoding": "gzip"})
check("gzip：太小的页面（不到 1KB）不压，但照样带 Vary", st == 200 and "content-encoding" not in ht and ht.get("vary") == "Accept-Encoding" and bt.decode() == TINY)
os.makedirs(os.path.join(core.TL_ROOT, "html", "photos"), exist_ok=True)
open(os.path.join(core.TL_ROOT, "html", "photos", "a.jpg"), "wb").write(b"\xff\xd8" + b"x" * 5000)
st, hp, bp = raw("/photos/a.jpg", {"Accept-Encoding": "gzip"})
check("gzip：照片等静态文件不压、不带 Vary，ETag 还是文件的（修改时间加大小）", st == 200 and "content-encoding" not in hp and "vary" not in hp and len(bp) == 5002 and "gzip" not in hp.get("etag", ""))
st, hj, bj = raw(f"/api/status?day={TODAY}", {"Accept-Encoding": "gzip"})
check("gzip：/api 接口不压（回的是 JSON 原文）", st == 200 and "content-encoding" not in hj and json.loads(bj.decode())["ok"])
st, _, _ = raw(PAGE, {"Accept-Encoding": "gzip", "If-None-Match": etag_gz, "Host": "evil.com"})
check("gzip：防护在 304 之前：Host 不对即使 ETag 对也是 403", st == 403, str(st))
# 页面重出（内容变了）→ 新的 ETag，旧压缩版 ETag 换不到 304
with open(os.path.join(core.TL_ROOT, "html", f"{DAY}.html"), "ab") as f:
    f.write(b"<!-- changed -->" * 200)
st, h7, b7 = raw(PAGE, {"Accept-Encoding": "gzip", "If-None-Match": etag_gz})
check("gzip：页面变了，带旧的压缩版 ETag → 200 带新内容和新的压缩版 ETag", st == 200 and h7.get("etag") not in (None, etag_gz) and h7["etag"].endswith('-gzip"') and gzip.decompress(b7).endswith(b"<!-- changed -->"))

print("\n" + ("全部通过" if not FAILS else f"失败 {len(FAILS)} 项"))
sys.exit(1 if FAILS else 0)
