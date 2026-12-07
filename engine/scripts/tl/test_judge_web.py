"""test_judge_web：核对 2026-10-19 加的网页部分（研判 judge 的显示、「同意建议 / 不同意建议」两个标签、每一条都能「引」进反馈框）。全部在临时目录里跑，不碰外接硬盘上的真数据，服务绑 127.0.0.1 的空闲端口。
  一、payload 瘦身：事件文件的 ledger 只留带 judge 的条目（只留页面用的字段）；一条都没有时页面数据和以前逐字节一样
  二、页面脚本：研判显示、挂着的事、两个投票按钮、「引」按钮的函数和样式都在，语法对（node 在才查）
  三、POST /api/tag 的两个新标签：不改账本状态、历史记一笔、advice 清洗后存 tags.jsonl 和 answers.jsonl、撤销、summarize 的 vote 字段、tag_sentence
  四、POST /api/feedback 的 refs：清洗、只存文字里还在的、没有 refs 时记录和以前一样、脏数据不让反馈交不上
  cd scripts && python3 -m tl.test_judge_web
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import copy
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="tl-judge-web-test-")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
from tl import core  # noqa: E402
core.TL_ROOT = os.path.join(TMP, "tl")
core.PHONES = os.path.join(TMP, "phones")
from skel import ledger as L  # noqa: E402
from tl import fbkit, pageitems, view  # noqa: E402
from tl import serve as S  # noqa: E402
from tl import status as ST  # noqa: E402
view.TL_ROOT = core.TL_ROOT

FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def payload_str(html):
    m = re.search(r'<script type="application/json" id="payload">(.*?)</script>', html, re.S)
    return m.group(1) if m else None


def payload_of(html):
    return json.loads(payload_str(html))


TODAY = time.strftime("%Y-%m-%d")
JD_TODO = {"id": "C3", "stage": "还剩", "conclusion": "", "remaining": "还没回他", "advice": {"do": "今天回他周三 14:00", "why": "他周三最空", "basis": [{"src": "微信", "quote": "周三下午我在"}], "owner_decides": True},
           "verdict": "建议接受", "confidence": "低"}
JD_LED = {"id": "L1", "stage": "等对方", "remaining": "等她", "advice": {"do": "下周再问", "why": "她说了下周", "basis": [], "owner_decides": False}, "verdict": "先等", "confidence": "中", "keep": "到某天再提醒", "remind_on": "2026-10-25", "keep_why": "她自己说的"}


def day_data(judge=True, ledger=True):
    d = {"version": 1, "day": TODAY, "phone": "main", "generated": TODAY + "T12:00:00", "events": [], "links": [], "headline": "测试", "story": "", "core": [], "hours": {},
         "threads": [{"id": "T1", "title": "阿梅约见", "anchor": "09:30", "level": "main"}, {"id": "T0", "title": "零散", "level": "minor"}],
         "shown": {"decisions": [{"text": "下周三去看场地", "thread": "T1"}], "questions": [{"q": "他要不要来？", "thread": "T1"}],
                   "todos": [{"text": "见面时定给阿梅：下周三下午能不能去看场地", "who": "本人", "thread": "T1", "kind": "待办", "ledger_id": "L1", **({"judge": copy.deepcopy(JD_TODO)} if judge else {})}]},
         "folded": {"decisions": [], "todos": [{"text": "赵工代买的 Mac mini 预计 10-24 发货", "who": "赵工", "thread": "T0", "fold_reason": "对方在办"}]},
         "skel": {"edit": {"x": "y" * 100}}, "people": [{"who": "老陈"}], "misc": ["杂项"]}
    if ledger:
        d["ledger"] = [{"ledger_id": "L1", "text": "回复阿梅", "who": "本人", "status": "open", "change": "progress", "note": "n", "show": True, "extra": "不要进页面", **({"judge": copy.deepcopy(JD_LED)} if judge else {})},
                       {"ledger_id": "L2", "text": "没研判的一条", "who": "本人", "status": "open", "change": "", "note": "", "show": False}]
    return d


# ============================================================ 一、payload 瘦身
d_judge, d_plain, d_noled = day_data(), day_data(judge=False), day_data(judge=False, ledger=False)
snap = json.dumps(d_judge, sort_keys=True)
sl = view._slim_data(d_judge)
check("瘦身：不改传进来的 data", json.dumps(d_judge, sort_keys=True) == snap)
check("瘦身：ledger 只留带 judge 的条目，只留页面用的字段（ledger_id、text、who、status、change、note、show、judge）", [list(x) for x in sl["ledger"]] == [["ledger_id", "text", "who", "status", "change", "note", "show", "judge"]]
      and sl["ledger"][0]["ledger_id"] == "L1" and sl["ledger"][0]["judge"] == JD_LED and "extra" not in sl["ledger"][0], str(sl.get("ledger")))
check("瘦身：skel、people、misc 照旧去掉，新格式顶层 decisions/todos/questions 照旧去掉，shown / folded 里的 judge 原样带进页面", not ({"skel", "people", "misc"} & set(sl)) and sl["shown"]["todos"][0]["judge"] == JD_TODO)
sl_plain = view._slim_data(d_plain)
check("瘦身：ledger 里一条 judge 都没有 → 整个 ledger 不嵌（和以前一样）", "ledger" not in sl_plain)
bad_led = dict(d_plain, ledger=[{"ledger_id": "L9", "text": "x", "judge": {}}, {"ledger_id": "L8", "text": "y", "judge": "坏"}, "不是 dict", None])
check("瘦身：judge 是空 dict、不是 dict、条目不是 dict → 都不算研判过", "ledger" not in view._slim_data(bad_led) and "ledger" not in view._slim_data(dict(d_plain, ledger="不是列表")))
h_plain, h_noled = view.render_day(d_plain, None, None), view.render_day(d_noled, None, None)
check("没有 judge 的 ledger：页面里的数据和根本没有 ledger 时逐字节一样（也就是和改之前一样，改之前整个 ledger 都去掉）", payload_str(h_plain) == payload_str(h_noled) and '"ledger"' not in payload_str(h_plain))
h_judge = view.render_day(d_judge, None, None)
pj = payload_of(h_judge)
check("有 judge：ledger 带着研判嵌进页面，todos 的 judge 也在", [x["ledger_id"] for x in pj["data"]["ledger"]] == ["L1"] and pj["data"]["shown"]["todos"][0]["judge"]["stage"] == "还剩")
check("pageitems 读带 judge 的页面：条目和编号与没有 judge 的页面完全一样（ledger 不进条目）", pageitems.items_from(pj["data"]) == pageitems.items_from(payload_of(h_plain)["data"]) and len(pageitems.items_from(pj["data"])) == 4)
check("原话核对的标记（qc）不吃掉 judge：judge 随条目带着", view._with_quote_checks(d_judge)["shown"]["todos"][0]["judge"] == JD_TODO)

# ============================================================ 二、页面脚本
js = view._DAY_JS
check("页面脚本：研判显示（阶段徽标、结论、还剩、建议、理由、把握低、你来定、依据）", all(x in js for x in ("function jdHtml", "STGC=", "「结论", '"结论"', '"还剩"', '"建议"', '"理由"', "把握：低", "你来定，AI 不会代办", "依据 · ", "jd-bs")))
check("页面脚本：四个阶段、四个 verdict 都有颜色类", all(x in js for x in ('"已了结":"done"', '"本人已回复":"done"', '"还剩":"left"', '"等对方":"wait"', '"该关":"close"', '"建议接受":"acc"', '"建议拒绝":"rej"', '"先等":"wait"', '"不用你管":"skip"')))
check("页面脚本：挂着的事一块（还剩、等对方在前）、放在竖向时间图和旧格式两张卡的下面", "function ledgerHtml" in js and js.count("ledgerHtml()") >= 2 and '"还剩":0,"等对方":1' in js)
check("页面脚本：同意建议 / 不同意两个按钮、点了带 advice 走 /api/tag", all(x in js for x in ('["同意建议","v-agree","同意建议"]', '["不同意建议","v-dis","不同意"]', "body.advice=", "voteOf(")))
check("页面脚本：「引」按钮（rfb）、label 格式、事件委托在 document 捕获阶段、调 TLFB.addRef", all(x in js for x in ('class="rfb"', 'aria-label="引用到反馈"', "function rfLabel", '"〔核心事件·"', '"〔挂着的事："', "TLFB.addRef(r)", "},true);")))
check("页面脚本：file:// 打开（CAN 为假）不画「引」按钮", "function rfBtn(o){      /* o = " in js and re.search(r"function rfBtn\(o\)\{[^\n]*\n  if\(!CAN\)return \"\";", js) is not None)
check("页面脚本：主线标题、放出的决定 / 待办 / 问题、折叠的条目、核心事件、挂着的事、旧格式两张卡的 li 都加了「引」", all(js.count(x) >= n for x, n in (('rfBtn({kind:"事件"', 1), ('rf("决定"', 2), ('rf("待办"', 2), ('rf("问题"', 1), ('rfBtn({kind:"核心事件"', 1), ('rfBtn({kind:"挂着的事"', 1), ('rfBtn({kind:"决定"', 1), ('rfBtn({kind:"待办"', 1))))
check("页面样式：「引」按钮小、灰；手机上点击区域用伪元素放大；同意建议按钮手机上 ≥40px", ".rfb{" in h_judge and ".rfb::before{" in h_judge and "min-height:40px" in h_judge)
check("fbkit：TLFB.addRef 和 state.refs；交反馈时带 refs（label 还在文字里的、最多 30 条、text 截 120 字），成功后清空", all(x in fbkit.JS for x in ("function addRef", "addRef:addRef", "refs:[]", "function refsFor", "slice(0,30)", "cutN(r.text,120)", "S.refs=[]", "body.refs=rs", "selectionStart")))
check("fbkit：草稿只存文字（saveDraft 里没有 refs）", "function saveDraft(v){try{if(v)localStorage.setItem(draftKey(),v);else localStorage.removeItem(draftKey());}catch(e){}}" in fbkit.JS)
if shutil.which("node"):
    def js_ok(html, tag):
        for k, m in enumerate(re.finditer(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", html, re.S)):
            fp = os.path.join(TMP, f"chk-{tag}-{k}.js")
            open(fp, "w", encoding="utf-8").write(m.group(1))
            if subprocess.run(["node", "--check", fp], capture_output=True).returncode != 0:
                return False
        return True
    check("页面脚本语法（node --check）：带 judge 的日页、没有 judge 的日页、塞进别的页的反馈框", js_ok(h_judge, "j") and js_ok(h_plain, "p") and js_ok(fbkit.snippet(), "s"))

# ============================================================ 三、两个新标签（走真的 HTTP 服务）
os.makedirs(os.path.join(core.TL_ROOT, "html"), exist_ok=True)
os.makedirs(os.path.join(core.TL_ROOT, "events"), exist_ok=True)
orig_mount = os.path.ismount
os.path.ismount = lambda p: True if p == core.DISK else orig_mount(p)
srv = S.Server(("127.0.0.1", 0), S.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def call(method, path, body=None, raw_body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    h = {"Host": f"127.0.0.1:{PORT}"}
    if body is not None:
        raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    c.request(method, path, body=raw_body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        return r.status, json.loads(data.decode("utf-8"))
    except ValueError:
        return r.status, data


def rows(p):
    return [json.loads(ln) for ln in open(p, encoding="utf-8") if ln.strip()]


def hist_of(lid):
    return [x for x in L.load()["items"] if x["id"] == lid][0]["history"]


L.save({"version": 1, "items": [
    {"id": "L1", "text": "回复阿梅：下周三下午看场地", "who": "本人", "since": TODAY, "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []},
    {"id": "L2", "text": "把给赵老师的转账补上", "who": "本人", "since": TODAY, "status": "done", "closed": "2026-10-10", "thread": "", "last_reported": "", "last_checked": "",
     "history": [{"day": "2026-10-10", "mode": "learn", "change": "done", "note": "本人说已转", "status": "done", "source": "web-x", "at": "2026-10-10 09:00"}]}]})
ADV = {"do": "今天回他周三 14:00", "verdict": "建议接受", "stage": "还剩", "judge_id": "C3"}
check("ledger：WEB_ACTIONS 认识两个新标签，WEB_TAGS（状态标签）不含它们，WEB_CHANGE 记 agree / disagree", "同意建议" in L.WEB_ACTIONS and "不同意建议" in L.WEB_ACTIONS and not ({"同意建议", "不同意建议"} & set(L.WEB_TAGS)) and L.WEB_CHANGE["同意建议"] == "agree" and L.WEB_CHANGE["不同意建议"] == "disagree"
      and L.WEB_ACTIONS[:5] == ("已办", "不用做了", "还在等", "写一句", "撤销"))
st, t1 = call("POST", "/api/tag", {"day": TODAY, "tag": "同意建议", "ledger_id": "L1", "text": "见面时定给阿梅", "who": "本人", "key": "k1", "advice": ADV, "page": {"type": "day", "path": f"/{TODAY}.html"}})
check("同意建议：200，账本状态不变（open）", st == 200 and t1["ok"] and L.load()["items"][0]["status"] == "open" and t1["ledger_id"] == "L1", str(t1))
check("同意建议：账本历史记一笔「本人 HH:MM 在网页同意了建议：…」，change=agree", hist_of("L1")[-1]["note"].startswith("本人 ") and "在网页同意了建议：今天回他周三 14:00" in hist_of("L1")[-1]["note"] and hist_of("L1")[-1]["change"] == "agree" and hist_of("L1")[-1]["mode"] == "web", str(hist_of("L1")))
check("同意建议：summary 有 vote、vote_at、vote_do；tag（状态标签）仍空；撤销按钮写「撤销「同意建议」」", t1["summary"]["vote"] == "同意建议" and len(t1["summary"]["vote_at"]) == 16 and t1["summary"]["vote_do"] == ADV["do"] and t1["summary"]["tag"] == "" and t1["summary"]["can_undo"] and t1["summary"]["undo_label"] == "撤销「同意建议」", str(t1["summary"]))
tr = S.tag_records()
check("tags.jsonl 记了 advice（清洗后）", tr[-1]["tag"] == "同意建议" and tr[-1]["advice"] == ADV and tr[-1]["ledger_id"] == "L1", str(tr[-1]))
ar = rows(S.answers_path())[-1]
check("answers.jsonl：kind=tag、tag=同意建议、applied=true、带 advice、page_type；一句话是「对待办「…」的建议「…」点了「同意」（这是本人对建议的态度；账本状态不变）」",
      ar["kind"] == "tag" and ar["source"] == "web" and ar["tag"] == "同意建议" and ar["applied"] is True and ar["advice"] == ADV and ar["page_type"] == "day"
      and ar["text"] == "【网页标签】本人在网页上对待办「见面时定给阿梅」的建议「今天回他周三 14:00」点了「同意」（这是本人对建议的态度；账本状态不变）", ar["text"])
st, t2 = call("POST", "/api/tag", {"day": TODAY, "tag": "不同意建议", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1", "advice": ADV})
check("再点不同意：切换，vote=不同意建议，一句话是「点了「不同意」」", t2["summary"]["vote"] == "不同意建议" and rows(S.answers_path())[-1]["text"].endswith("点了「不同意」（这是本人对建议的态度；账本状态不变）") and "在网页不同意了建议" in hist_of("L1")[-1]["note"] and L.load()["items"][0]["status"] == "open")
st, g = call("GET", f"/api/status?day={TODAY}")
check("GET /api/status 的 tags 摘要带 vote：页面重新打开能读回来", st == 200 and g["tags"]["L1"]["vote"] == "不同意建议" and g["tags"]["L1"]["vote_do"] == ADV["do"], str(g["tags"].get("L1")))
st, g2 = call("GET", f"/api/feedback?day={TODAY}")
check("旧接口 GET /api/feedback 的 tags 也带 vote", g2["tags"]["L1"]["vote"] == "不同意建议")
st, u1 = call("POST", "/api/tag", {"day": TODAY, "tag": "撤销", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1"})
check("撤销：弹掉最后一条（不同意），回到同意建议；账本状态仍不变", u1["summary"]["vote"] == "同意建议" and u1["summary"]["undo_label"] == "撤销「同意建议」" and L.load()["items"][0]["status"] == "open", str(u1["summary"]))
check("撤销的账本历史写「在网页撤销了「不同意建议」」；撤销那一句话写态度、不说「账本已恢复」", hist_of("L1")[-1]["note"].endswith("在网页撤销了「不同意建议」") and rows(S.answers_path())[-1]["text"] == "【网页标签】本人在网页上撤销了对待办「见面时定给阿梅」的建议态度「不同意建议」（账本状态不变）", rows(S.answers_path())[-1]["text"])
st, u2 = call("POST", "/api/tag", {"day": TODAY, "tag": "撤销", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1"})
check("再撤销：投票清空，没有可撤销的了", u2["summary"]["vote"] == "" and u2["summary"]["vote_at"] == "" and not u2["summary"]["can_undo"] and u2["summary"]["undo_label"] == "")
st, _ = call("POST", "/api/tag", {"day": TODAY, "tag": "撤销", "ledger_id": "L1", "text": "x"})
check("没有可撤销的 → 409（和以前一样）", st == 409)
# 状态标签 + 投票混着用：撤销按栈弹
call("POST", "/api/tag", {"day": TODAY, "tag": "已办", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1"})
st, m1 = call("POST", "/api/tag", {"day": TODAY, "tag": "同意建议", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1", "advice": ADV})
check("先标已办再投票：已办还在（tag=已办、账本 done），vote=同意建议", m1["summary"]["tag"] == "已办" and m1["summary"]["vote"] == "同意建议" and L.load()["items"][0]["status"] == "done")
st, m2 = call("POST", "/api/tag", {"day": TODAY, "tag": "撤销", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1"})
check("撤销先弹掉投票，已办还在、账本还是 done", m2["summary"]["vote"] == "" and m2["summary"]["tag"] == "已办" and m2["summary"]["undo_label"] == "撤销「已办」" and L.load()["items"][0]["status"] == "done")
st, m3 = call("POST", "/api/tag", {"day": TODAY, "tag": "撤销", "ledger_id": "L1", "text": "见面时定给阿梅", "key": "k1"})
check("再撤销才弹掉已办，状态回到 open", m3["summary"]["tag"] == "" and L.load()["items"][0]["status"] == "open")
# 已办的条目上投票：closed 日期、状态都不动
st, c1 = call("POST", "/api/tag", {"day": TODAY, "tag": "同意建议", "ledger_id": "L2", "text": "把给赵老师的转账补上", "advice": {"do": "关掉", "verdict": "建议接受", "stage": "已了结", "judge_id": "L2"}})
it2 = [x for x in L.load()["items"] if x["id"] == "L2"][0]
check("已办的条目上投票：状态仍 done、closed 日期不被改成今天", it2["status"] == "done" and it2["closed"] == "2026-10-10" and it2["history"][-1]["change"] == "agree", str(it2))
check("徽标（status.ledger_state）不把「同意 / 不同意」当成办的那一笔：时间和说明仍是原来的", ST.ledger_state(it2, TODAY)["note"] == "本人说已转" and ST.ledger_state(it2, TODAY)["by"] == "learn" and ST.ledger_state(it2, TODAY)["at"] != "")
# 找不到条目：和「写一句」一致，按文字新建
st, n1 = call("POST", "/api/tag", {"day": TODAY, "tag": "同意建议", "text": "完全对不上账本的一句话待办：给张三寄样品", "who": "本人", "key": "kz", "advice": ADV})
st, n2 = call("POST", "/api/tag", {"day": TODAY, "tag": "写一句", "text": "另一件对不上账本的待办：给李四寄书", "who": "本人", "key": "ky", "note": "好"})
new1 = [x for x in L.load()["items"] if x["id"] == n1["ledger_id"]][0]
check("条目找不到：按文字新建（LW 开头），和「写一句」一致；状态 open", n1["created"] and n1["ledger_id"].startswith("LW") and new1["status"] == "open" and new1["source"] == "web" and n2["created"] and n2["ledger_id"].startswith("LW"), str(n1))
# 脏 advice
for label, adv in (("不是 dict", "坏"), ("列表", [1, 2]), ("字段不是字符串", {"do": 5, "verdict": None, "stage": ["x"], "judge_id": {"a": 1}}), ("空", {})):
    st, r = call("POST", "/api/tag", {"day": TODAY, "tag": "同意建议", "ledger_id": "L1", "text": "x", "advice": adv})
    check(f"advice {label}：不影响打标签，记录里没有 advice", st == 200 and "advice" not in S.tag_records()[-1] and "advice" not in rows(S.answers_path())[-1] and rows(S.answers_path())[-1]["text"].endswith("的建议点了「同意」（这是本人对建议的态度；账本状态不变）"), str(S.tag_records()[-1]))
st, r = call("POST", "/api/tag", {"day": TODAY, "tag": "不同意建议", "ledger_id": "L1", "text": "x", "advice": {"do": "字" * 1000, "verdict": "v" * 100, "stage": "s" * 100, "judge_id": "j" * 100, "evil": "x"}})
a = S.tag_records()[-1]["advice"]
check("advice 超长截断、多余的键不存", st == 200 and len(a["do"]) == S.ADV_DO_MAX and len(a["verdict"]) == 20 and len(a["stage"]) == 20 and len(a["judge_id"]) == 40 and set(a) == {"do", "verdict", "stage", "judge_id"}, str(a)[:200])
st, r = call("POST", "/api/tag", {"day": TODAY, "tag": "已办", "ledger_id": "L1", "text": "x", "advice": ADV})
check("别的标签带了 advice 也不存", st == 200 and "advice" not in S.tag_records()[-1] and "advice" not in rows(S.answers_path())[-1])
st, r = call("POST", "/api/tag", {"day": TODAY, "tag": "同意", "ledger_id": "L1", "text": "x"})
check("tag 不认识（「同意」）→ 400，错误信息列出全部合法标签", st == 400 and "同意建议" in r["error"] and "已办" in r["error"], str(r))
# 重放：tags.jsonl 里的投票对账本幂等
led = L.load()
before = json.dumps(led, sort_keys=True)
_, n = L.reapply_web(led, L.web_tag_records())
check("reapply_web 重放含投票的 tags.jsonl：已经在历史里的不重复记", n == 0 and json.dumps(led, sort_keys=True) == before, str(n))
led2 = L.load()
status_live = [x for x in led2["items"] if x["id"] == "L1"][0]["status"]      # 前面最后对 L1 标过「已办」，所以是 done
led2["items"] = [x for x in led2["items"] if x["id"] != "L1"]
led2["items"].append({"id": "L1", "text": "回复阿梅：下周三下午看场地", "who": "本人", "since": TODAY, "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []})
_, n = L.reapply_web(led2, L.web_tag_records())
l1 = [x for x in led2["items"] if x["id"] == "L1"][0]
check("publish 把账本盖掉后重放：投票的历史补回来，状态和盖掉之前一致（投票本身不改状态，重放只受状态标签影响）", n >= 1 and any(h.get("change") == "agree" for h in l1["history"]) and any(h.get("change") == "disagree" for h in l1["history"]) and l1["status"] == status_live == "done", str([h.get("change") for h in l1["history"]]))

# ============================================================ 四、反馈里的 refs
L1 = "〔阿梅约见·待办1：见面时定给阿梅：下周三下午能不…〕"
L2 = "〔挂着的事：回复阿梅〕"
L3 = "〔核心事件·和阿梅约见〕"
text = f"第一个 {L1} 办了。{L2} 还没 {L3}"
ref = lambda label, **kw: dict({"kind": "待办", "label": label, "text": "全文", "thread": "阿梅约见", "n": 1, "ledger_id": ""}, **kw)
st, f0 = call("POST", "/api/feedback", {"day": TODAY, "text": "没有引用的反馈"})
plain_rec = rows(S.answers_path())[-1]
check("没有 refs：记录里没有 refs 键，字段和以前一样", st == 200 and "refs" not in plain_rec and set(plain_rec) == {"day", "time", "message_id", "text", "source", "kind", "page", "page_type", "page_items"}, str(sorted(plain_rec)))
st, f1 = call("POST", "/api/feedback", {"day": TODAY, "text": text, "refs": [ref(L1, ledger_id="L1"), ref(L2, kind="挂着的事", n=0, thread="", ledger_id="L1"), ref(L3, kind="核心事件", n=None), ref("〔文字里已经删掉的〕"), ref(L1)]})
r1 = rows(S.answers_path())[-1]
check("refs：存进 answers.jsonl（放在 page_items 后面）：只留 label 还在文字里的，同一个 label 不重复", st == 200 and [x["label"] for x in r1["refs"]] == [L1, L2, L3] and list(r1)[-2:] == ["page_items", "refs"], str(r1.get("refs")))
check("refs：每条只有 kind、label、text、thread、n、ledger_id 六个键，n 是整数（没有就 0）", all(list(x) == ["kind", "label", "text", "thread", "n", "ledger_id"] for x in r1["refs"]) and [x["n"] for x in r1["refs"]] == [1, 0, 0] and r1["refs"][0]["ledger_id"] == "L1" and r1["refs"][2]["kind"] == "核心事件", str(r1["refs"]))
check("refs：接口返回照常（row、id）", f1["ok"] and f1["id"] == r1["message_id"] and "row" in f1)
big = "〔" + "长" * 300 + "〕"
many = [f"〔条目{i}〕" for i in range(50)]
st, f2 = call("POST", "/api/feedback", {"day": TODAY, "text": big + " " + " ".join(many), "refs": [ref(big, text="字" * 500, thread="题" * 200, kind="k" * 50, ledger_id="l" * 200)] + [ref(x) for x in many]})
r2 = rows(S.answers_path())[-1]
check("refs：最多 30 条；超长截断（label 200、text 200、thread 80、kind 20、ledger_id 80）", st == 200 and len(r2["refs"]) == 30 and len(r2["refs"][0]["label"]) == 200 and len(r2["refs"][0]["text"]) == 200 and len(r2["refs"][0]["thread"]) == 80 and len(r2["refs"][0]["kind"]) == 20 and len(r2["refs"][0]["ledger_id"]) == 80, str(len(r2.get("refs", []))))
check("refs：label 被截断后不在文字里（截断的 label 不是原文的一部分）的不存——第一条超长 label 截到 200 字后 〕 没了，但前 200 字仍在文字里所以保留", r2["refs"][0]["label"] == big[:200])
for label, bad in (("不是列表（字符串）", "abc"), ("不是列表（dict）", {"label": L1}), ("列表里全是怪东西", [1, None, "x", [], {"label": 5}, {"label": ""}, {"nolabel": 1}, True]),
                   ("字段类型不对", [{"label": L1, "kind": 5, "text": ["x"], "thread": {"a": 1}, "n": "abc", "ledger_id": 7}]), ("n 是布尔 / 浮点 / 数字字符串", [{"label": L1, "n": True}, {"label": L2, "n": 2.5}, {"label": L3, "n": "3"}])):
    st, fb = call("POST", "/api/feedback", {"day": TODAY, "text": f"{label}：{L1} {L2} {L3}", "refs": bad})
    rb = rows(S.answers_path())[-1]
    ok = st == 200 and fb["ok"] and rb["text"].startswith(label)
    if label.startswith("字段类型"):
        ok = ok and rb["refs"] == [{"kind": "", "label": L1, "text": "", "thread": "", "n": 0, "ledger_id": ""}]
    elif label.startswith("n 是"):
        ok = ok and [x["n"] for x in rb["refs"]] == [0, 0, 3]
    else:
        ok = ok and "refs" not in rb
    check(f"refs 脏数据（{label}）：反馈照常交上，{'字段当没有' if '字段' in label or label.startswith('n ') else '不存 refs'}", ok, str(rb.get("refs")))
check("clean_refs 直接调用：不抛、没有 label 在文字里 → 空列表", S.clean_refs([ref("〔不在〕")], "文字") == [] and S.clean_refs(None, "x") == [] and S.clean_refs([], "x") == [])
st, fb = call("POST", "/api/feedback", {"day": TODAY, "text": text, "refs": [ref(L1)]})
check("连点：同一段话 60 秒内只收一条（refs 不改变这条规则）", fb.get("duplicate") and fb["id"] == f1["id"])

srv.shutdown()
os.path.ismount = orig_mount
print("全部通过" if not FAILS else f"失败 {len(FAILS)} 项：" + "；".join(FAILS))
sys.exit(1 if FAILS else 0)
