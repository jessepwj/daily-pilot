"""test_brief_and_snooze：核对飞书一屏幕僚简报模式、网页延后/立规矩/批量标签接口，以及单日页面折叠与交互。
全部在临时目录、虚构人名下运行，不碰真数据、不发消息、不调模型。
  cd engine/scripts && python3 -m skel.test_brief_and_snooze
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"
import contextlib
import copy
import datetime as dt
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

TMP = tempfile.mkdtemp(prefix="dp-brief-snooze-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_FEATURES", None)

from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import publish as P  # noqa: E402
from tl import core, view  # noqa: E402
from tl import serve as S  # noqa: E402

core.TL_ROOT = os.path.join(TMP, "tl")
core.PHONES = os.path.join(TMP, "phones")
view.TL_ROOT = core.TL_ROOT

TODAY = dt.date.today().isoformat()
TOMORROW = (dt.date.today() + dt.timedelta(days=1)).isoformat()
NEXT_WEEK = (dt.date.today() + dt.timedelta(days=7)).isoformat()
OLD_DAY = (dt.date.today() - dt.timedelta(days=10)).isoformat()
URL = f"http://127.0.0.1:8765/{TODAY}.html"
FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


@contextlib.contextmanager
def agent_on():
    old_path = features.PATH
    fp = os.path.join(TMP, f"f-{time.time_ns()}.json")
    with open(fp, "w", encoding="utf-8") as f:
        json.dump({"edit": True, "learn": True, "judge": True, "agent_todo": True, "close_review": True}, f)
    features.PATH = fp
    try:
        yield
    finally:
        features.PATH = old_path


def make_edit():
    todos = []
    for i in range(7):
        todos.append({
            "text": f"处理第 {i + 1} 件需要确认的事项：甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥" if i < 6 else "评估某云服务是否按月续费",
            "who": "本人", "when": "今天 18:00" if i == 1 else "", "kind": "待办",
            "thread": "T1", "src": "录音", "quote": "原话", "ids": ["e1"], "show": True, "status": "未办",
            "ledger_id": f"L{i + 1}",
            "judge": {
                "id": f"C{i}", "stage": "还剩",
                "verdict": "先等" if i == 6 else "建议接受",
                "advice": {
                    "do": "先暂缓不开通，等核心改造完成再说" if i == 6 else f"建议尽快确认第 {i + 1} 项选择 A 方案，同时检查测试环境与回滚清单后再推进后续工作",
                    "owner_decides": (i == 0),
                },
            },
        })
    todos.append({
        "text": "等阿梅发来合同修订版", "who": "阿梅", "when": "", "kind": "等对方",
        "thread": "T1", "src": "微信", "quote": "明天发", "ids": ["e2"], "show": True, "status": "未办",
        "judge": {"owner": "对方"},
    })
    return {
        "headline": "完成核心方案拍板并推进两项重点修复，晚上验收结果",
        "threads": [
            {"id": "T1", "title": "项目方案拍板", "time": "09:30–11:00", "anchor": "10:15", "place": "公司会议室",
             "who": "阿梅、老陈、小周", "result": "定了两个关键边界，余下等下午复核", "summary": "s。", "steps": [], "level": "main", "ids": ["e1"]},
            {"id": "T2", "title": "次要事项", "time": "12:00", "anchor": "12:00", "place": "", "who": "",
             "result": "小事", "summary": "s。", "steps": [], "level": "minor", "ids": []},
        ],
        "decisions": [{"text": "采用 A 方案先行试点", "time": "10:15", "thread": "T1", "show": True, "ids": ["e1"]}],
        "todos": todos,
        "questions": [{"q": "上午提到的 380 元费用是否记到公司公账？", "thread": "T1", "guess": "多半是公司公账费用，依据前面提到的报销流程和对方说明再补充一段比较长的话来验证截断逻辑"}],
        "agent": [
            {"id": "A1", "text": "查某工具的额度合并规则", "who": "本人", "ledger_id": "LA1",
             "action": {"kind": "查资料", "question": "两个账号能否合池"}, "do": "查规则", "verdict": "建议接受", "judge": {"id": "A1", "owner": "AI"}},
            {"id": "A2", "text": "给小周发消息确认周四会议时间", "who": "本人", "ledger_id": "LA2",
             "action": {"kind": "发消息", "to": "小周", "channel": "微信", "message": "周四下午两点方便过一下方案吗？我这边资料已经准备好了"}, "do": "发微信", "verdict": "建议接受", "judge": {"id": "A2", "owner": "AI"}},
        ],
        "close_review": {
            "rows": [
                {"n": 1, "ledger_id": "LC1", "text": "旧的普通事项已沟通完成", "who": "本人", "basis": "聊天里有明确回复", "kind_zh": "", "since": TODAY},
                {"n": 2, "ledger_id": "LC2", "text": "涉及报销款 500 元确认", "who": "本人", "basis": "需要本人再核一次", "kind_zh": "钱款", "since": TODAY},
            ],
            "auto": [],
        },
        "ledger": [],
    }


# ============================================================ 一、飞书一屏幕僚简报
with agent_on():
    ed = make_edit()
    rep_full, rep_brief = {}, {}
    md_full, qs_full = P.feishu_markdown_edit(TODAY, "noon", "13:00", ed, URL, [], report=rep_full, ledger={"version": 1, "items": []})
    md_brief, qs_brief = P.feishu_markdown_edit(TODAY, "noon", "13:00", ed, URL, [], report=rep_brief, ledger={"version": 1, "items": []}, brief=True, brief_max_todos=3)
    check("简报：默认 brief=False 保持完整版（含定下的事、在等别人、先等项）", "**定下的事**" in md_full and "**在等别人**" in md_full and "评估某云服务是否按月续费" in md_full and rep_full.get("trim_level") == "F")
    check("简报：brief=True 过滤「先等」项、不展开定下的事和在等别人、不刷 AI 在办", "评估某云服务是否按月续费" not in md_brief and "**定下的事**" not in md_brief and "**在等别人**" not in md_brief and "查某工具的额度合并规则" not in md_brief)
    check("简报：brief_max_todos=3 生效且 owner_decides=True 排第一、有时间排第二", md_brief.count("\n1. ") >= 1 and "处理第 1 件" in md_brief and "处理第 2 件" in md_brief and "处理第 3 件" in md_brief and "处理第 4 件" not in md_brief)
    check("简报：文末汇总折叠项且包含先等/暂缓、定下的事、在等别人、AI 在办、放不下", all(x in md_brief for x in ("1 条定下的事", "1 条先等/暂缓", "1 条在等别人", "1 件 AI 在办", "3 条待办放不下")))
    check("简报：保留 advice_items（3 条待办 + 1 条等你同意）且 qs 原值不变", len(rep_brief.get("advice_items") or []) == 4 and [x["n"] for x in rep_brief["advice_items"]] == [1, 2, 3, 4] and qs_brief == qs_full)
    check("简报：字数显著小于完整版且 trim_level=B", rep_brief.get("brief") is True and rep_brief.get("trim_level") == "B" and rep_brief["chars"] < rep_full["chars"])
    check("简报：close_review 保留编号和敏感标签", "**我看已经办完了**" in md_brief and "〔钱款，不自动关〕" in md_brief)

# ============================================================ 二、HTTP 服务：延后、立规矩、批量标签
os.makedirs(os.path.join(core.TL_ROOT, "html"), exist_ok=True)
os.makedirs(os.path.join(core.TL_ROOT, "events"), exist_ok=True)
orig_mount = os.path.ismount
os.path.ismount = lambda p: True if p == core.DISK else orig_mount(p)
L.save({
    "version": 1,
    "items": [
        {"id": "L1", "text": "核对测试清单", "who": "本人", "since": TODAY, "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []},
        {"id": "L2", "text": "旧的普通事项", "who": "本人", "since": OLD_DAY, "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []},
        {"id": "L3", "text": "另一个旧事项", "who": "本人", "since": OLD_DAY, "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []},
    ],
})
srv = S.Server(("127.0.0.1", 0), S.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def post(path, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("POST", path, json.dumps(body, ensure_ascii=False).encode("utf-8"), {"Content-Type": "application/json", "Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    data = json.loads(r.read().decode("utf-8"))
    c.close()
    return r.status, data


try:
    st, j = post("/api/tag", {"day": TODAY, "ledger_id": "L1", "tag": "延后", "remind_on": TOMORROW})
    led_after = L.load()
    l1 = L.find_item(led_after, "L1")
    check("延后接口：设置 remind_on 且 status 保持 open、open_items 自动隐藏", st == 200 and l1["remind_on"] == TOMORROW and l1["status"] == "open" and not any(x["id"] == "L1" for x in L.open_items(led_after, TODAY)), str(j))
    check("延后接口：summary 返回 snooze 与 撤销「延后」", j["summary"]["snooze"] == TOMORROW and j["summary"]["undo_label"] == "撤销「延后」", str(j["summary"]))

    st, j_bad = post("/api/tag", {"day": TODAY, "ledger_id": "L1", "tag": "延后", "remind_on": TODAY})
    check("延后接口：延后到今天或更早被拒绝 400", st == 400, str((st, j_bad)))

    st, j_undo = post("/api/tag", {"day": TODAY, "ledger_id": "L1", "tag": "撤销"})
    l1u = L.find_item(L.load(), "L1")
    check("撤销延后：恢复原 remind_on（空则移除）且 open_items 重新可见", st == 200 and not l1u.get("remind_on") and j_undo["summary"]["snooze"] == "" and any(x["id"] == "L1" for x in L.open_items(L.load(), TODAY)), str(l1u))

    st, j_rule = post("/api/tag", {"day": TODAY, "ledger_id": "L1", "tag": "写一句", "note": "同类会话任务以后不要挂待办", "as_rule": True})
    ans_lines = [json.loads(ln) for ln in open(S.answers_path(), encoding="utf-8").read().splitlines() if ln.strip()]
    last_ans = ans_lines[-1]
    l1r = L.find_item(L.load(), "L1")
    check("立规矩标记：answers.jsonl 写入【网页标签·立规矩】与 as_rule=True", st == 200 and last_ans.get("as_rule") is True and "【网页标签·立规矩】" in last_ans["text"] and l1r["history"][-1].get("as_rule") is True, str(last_ans))

    st, j_batch = post("/api/tag-batch", {
        "day": TODAY, "tag": "不用做了", "note": "停滞超7天一键归档",
        "items": [{"ledger_id": "L2", "text": "旧的普通事项"}, {"ledger_id": "L3", "text": "另一个旧事项"}],
    })
    lb = L.load()
    check("批量接口：一次归档 2 条并更新状态为 dropped", st == 200 and j_batch["count"] == 2 and L.find_item(lb, "L2")["status"] == "dropped" and L.find_item(lb, "L3")["status"] == "dropped", str(j_batch))

    st, j_over = post("/api/tag-batch", {"day": TODAY, "tag": "已办", "items": [{"ledger_id": f"X{i}"} for i in range(31)]})
    check("批量接口：超过 30 条拒绝 413", st == 413, str((st, j_over)))

    st, _ = post("/api/tag", {"day": TODAY, "ledger_id": "L2", "tag": "撤销"})
    check("批量归档后可逐条撤销恢复 open", st == 200 and L.find_item(L.load(), "L2")["status"] == "open")
finally:
    srv.shutdown()
    srv.server_close()
    os.environ.pop("SKEL_LEDGER", None)
    os.environ.pop("SKEL_UNDERSTAND_ROOT", None)
    os.environ.pop("SKEL_TL_ROOT", None)
    os.path.ismount = orig_mount

# ============================================================ 三、网页渲染与语法检查
old_led_id = f"L{OLD_DAY.replace('-', '')}-01"
day_doc = {
    "version": 1, "day": TODAY, "phone": "main", "generated": TODAY + "T13:00:00",
    "events": [], "links": [], "headline": "测试日页", "story": "", "core": [], "hours": {},
    "threads": [{"id": "T1", "title": "主线测试", "anchor": "10:00", "level": "main"}],
    "shown": {"decisions": [], "questions": [], "todos": [{"text": "今日待办", "who": "本人", "thread": "T1", "ledger_id": "L1"}]},
    "folded": {"decisions": [], "todos": []},
    "agent": [{"text": "查一条资料", "who": "本人", "ledger_id": "LA1", "action": {"kind": "查资料", "question": "测试"}}],
    "close_review": {"rows": [{"n": 1, "ledger_id": "LC1", "text": "待确认关账", "who": "本人", "basis": "已回复", "kind_zh": ""}], "auto": []},
    "ledger": [{"ledger_id": old_led_id, "text": "旧账一条", "who": "本人", "status": "open", "change": "unchanged", "note": "", "show": True,
                "judge": {"id": old_led_id, "stage": "还剩", "remaining": "还没做", "verdict": "建议接受", "confidence": "中"}}],
}
sl = view._slim_data(day_doc)
check("瘦身兼容：_slim_data ledger 键集合与顺序完全未变", [list(x) for x in sl["ledger"]] == [["ledger_id", "text", "who", "status", "change", "note", "show", "judge"]])
html = view.render_day(day_doc, None, None)
check("网页 UI：包含折叠区、胶囊栏、延后按钮、立规矩勾选与批量按钮", all(s in html for s in ("sec-fold", "act-bar", "act-pill", "延后明天", "延后7天", "tg-rule", "data-batch", "close-all", "drop-stale", "停滞 ")))
if shutil.which("node"):
    ok_js = True
    for k, m in enumerate(re.finditer(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", html, re.S)):
        fp = os.path.join(TMP, f"js-{k}.js")
        with open(fp, "w", encoding="utf-8") as f:
            f.write(m.group(1))
        if subprocess.run(["node", "--check", fp], capture_output=True).returncode != 0:
            ok_js = False
    check("网页脚本语法检查（node --check）通过", ok_js)

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n合计失败 {len(FAILS)} 项" + (f"：{FAILS}" if FAILS else "（全部通过）"))
sys.exit(1 if FAILS else 0)
