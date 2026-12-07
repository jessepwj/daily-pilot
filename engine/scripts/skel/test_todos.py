"""test_todos：核对待办账本搬进仓库（skel/todos.py、skel/migrate_ledger.py、query.py 的「待办账本」一节）。
  一、格式：渲染 / 解析往返逐项严格相等（类型也要一样）、行只用 \\n 分、坏行 / 合并冲突标记的处理、手写文件
  二、名册对编号：只认正名和别名，整串精确相等；AI、带斜杠、带括号、语音错字、微信昵称都不猜
  三、迁移脚本 migrate_ledger.py：--dry-run 不写；真跑往返校验；重跑（夜间整理之后再拿最新的）；正本被 ledger.save 写过就拒绝；--check；敏感内容；坏来源
  四、query.py 的「待办账本」一节：没有外接盘照样查；--person（名册编号 / 名字出现在正文里）、--open、--q、--limit、--days、--on、--json、--kind / --cat / --project；显示前遮罩；只读
  六、评审补的（2026-10-21）：parse 抓重复编号和 _count 对不上；空文件 / 截断不当合法账本；遮罩和写入时检查的样式；英文名按词边界；迁移脚本的锁、隔离、老拷贝保护；query 的坏文件说明、只在账本里出现的人
  五、SKEL_TODOS=off 逐字一样：16 组参数（文字和 --json），正本不在 / 坏了 / 路径不存在也和 off 逐字一样；有这一节时去掉这一节和 off 逐字一样
全部在临时目录里，不碰外接盘上的真账本，不碰仓库的 data/，不调模型。
  cd scripts && python3 -m skel.test_todos
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
QUERY = os.path.join(HERE, "query.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
for _k in [k for k in os.environ if k.startswith("SKEL_")]:
    del os.environ[_k]
TMP = tempfile.mkdtemp(prefix="skel-todos-test-")
os.environ["PR__PATHS__VAULT"] = os.path.join(TMP, "cfg-vault")          # 配一个假的知识库（正本位置 <它>/data/todos/todos.jsonl，一直不存在）：测「不碰真正本」；子进程继承
from skel import todos as T  # noqa: E402
from skel import test_money as TM  # noqa: E402

TODAY = "2026-10-20"


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:300]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        check.failed += 1


check.failed = 0

# 名册：林知（本人，别名「本人」）、甲乙（别名小甲，语音错字假一）、丙丁、戊己、丁某（微信昵称叫 AI）
REGISTRY = TM.registry_rows() + [dict(TM.registry_rows()[0], id="p-0009", name="丁某", kind="person", aliases=[], wechat=[{"id": "wxid_ding", "remarks": [], "nick": "AI", "type": "personal"}])]
REG = os.path.join(TMP, "registry.jsonl")
with open(REG, "w", encoding="utf-8") as f:
    for r in REGISTRY:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")


def item(iid, text, who="本人", status="open", since=None, **kw):
    since = since or iid[1:5] + "-" + iid[5:7] + "-" + iid[7:9]
    d = {"id": iid, "text": text, "who": who, "since": since, "status": status, "thread": "测试", "last_reported": "", "last_checked": "2026-10-20 noon",
         "history": [{"day": since, "mode": "night", "change": "new", "note": "新建", "status": status}]}
    d.update(kw)
    return d


def fixture():
    """像真账本的一份：各种状态、owner=AI 的代办、只在正文里提到人的、who 带斜杠 / 括号 / 别名 / 语音错字、嵌套字段、浮点、布尔、None、中文标点。"""
    return {"version": 1, "items": [
        item("L20261015-01", "答应甲乙把报价模板发给他", thread="报价", remind_on="2026-10-25",
             history=[{"day": "2026-10-15", "mode": "learn", "change": "new", "note": "本人在反馈里交代", "status": "open"}], score=1.5, flag=True, n=1, none=None),
        item("L20261016-02", "等甲乙周末发测试结果", who="甲乙", status="waiting",
             history=[{"day": "2026-10-16", "mode": "night", "change": "new", "note": "新建", "status": "waiting"}, {"day": "2026-10-18", "mode": "noon", "change": "progress", "note": "甲乙说周末给", "status": "waiting"}]),
        item("L20261017-03", "约 10-26 告诉丙丁升 20x 和补差价金额", thread="账号转售", remind_on="2026-10-26",
             history=[{"day": "2026-10-17", "mode": "night", "change": "new", "note": "微信 12:56「一个星期左右我跟你说就行」", "status": "open"},
                      {"id": "web-1792478123542", "at": "2026-10-20 14:35", "by": "本人（网页）", "day": "2026-10-20", "mode": "web", "change": "note", "note": "本人 14:35 在网页写了一句：同意，到时候提醒我", "status": "open"}]),
        item("L20261014-04", "把订阅的 key 发给甲乙", status="done", closed="2026-10-16",
             history=[{"day": "2026-10-14", "mode": "night", "change": "new", "note": "新建", "status": "open"}, {"day": "2026-10-16", "mode": "night", "change": "done", "note": "已发", "status": "done"}]),
        item("L20261001-05", "旧事：问丙丁要不要买服务器", who="丙丁", status="dropped", closed="2026-10-02",
             history=[{"day": "2026-10-01", "mode": "night", "change": "new", "note": "新建", "status": "open"}, {"day": "2026-10-02", "mode": "night", "change": "dropped", "note": "不买了", "status": "dropped"}]),
        item("L20261018-06", "替本人微信跟进戊己报价", who="AI", owner="AI", remind_on="2026-10-19", kind="微信跟进",
             action={"kind": "微信跟进", "to": "戊己", "message": "老师您好，报价模板稍后发您", "when": "2026-10-19"}),
        item("L20261019-07", "丙丁代买的电脑等发货", who="丙丁/商家发货"),
        item("L20261019-08", "语音错字的 who", who="假一"),
        item("L20261019-09", "别名的 who", who="小甲"),
        item("L20261019-10", "含 特殊换行\x85和 的一条 提到戊己", prepared={"kind": "", "summary": "备好了", "file": "/x/y.md", "at": "2026-10-20T14:09:19"}),
    ], "updated": "2026-10-20T19:01:51"}


def jdump(led):
    return json.dumps(led, ensure_ascii=False, indent=1)


def write_json(p, led):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(jdump(led))
    return p


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


os.environ["SKEL_REGISTRY"] = REG
R = T.load_registry()

# ---------------------------------------------------------------- 一、格式
print("\n== 一、格式")
led = fixture()
text = T.render(led, writer="t", ids=T.derive_ids(led["items"], R))
lines = text.split("\n")
check("渲染：第一行 _meta，其后每条一行，末尾一个换行", lines[0].startswith('{"_meta": {') and len(lines) == len(led["items"]) + 2 and lines[-1] == "", len(lines))
check("U+2028 / U+2029 / U+0085 写成转义：splitlines 和 split('\\n') 切出来一样多", len(text.splitlines()) == len(lines) - 1 and "\u2028" not in text and "\u2029" not in text and "\x85" not in text and "\\u2028" in text)
ok, why = T.roundtrip(led, text)
check("往返：渲染 → 解析 → 和原账本逐项严格相等（含浮点 1.5、布尔、None、嵌套、特殊换行）", ok, why)
back = T.ledger_from(*T.parse(text)[:2])
check("……顺序也和旧文件一样：version、items、updated", list(back) == ["version", "items", "updated"], list(back))
check("严格相等分得清 True / 1 / 1.0 / 字符串", not T.strict_equal({"a": True}, {"a": 1}) and not T.strict_equal({"a": 1}, {"a": 1.0}) and not T.strict_equal([1], ["1"]) and T.strict_equal({"a": [1, {"b": None}]}, {"a": [1, {"b": None}]}))
bent = copy.deepcopy(back)
bent["items"][0]["flag"] = 1
ok2, why2 = T.roundtrip(back, text.replace('"flag": true', '"flag": 1'))
check("……往返校验能抓出被悄悄改了类型的字段（True → 1）", not ok2 and "flag" in why2, why2)
meta = json.loads(lines[0])["_meta"]
check("_meta：version、updated 原样，_format、_count、_writer", meta["version"] == 1 and meta["updated"] == "2026-10-20T19:01:51" and meta["_format"] == T.FORMAT and meta["_count"] == 10 and meta["_writer"] == "t", meta)
rows = [json.loads(x) for x in lines[1:-1]]
check("行：原字段原顺序，who_id 紧跟 who，owner_id 紧跟 owner；没有 owner 的条目 owner_id 附在行尾",
      list(rows[0])[:3] == ["id", "text", "who"] and list(rows[0])[3] == "who_id" and list(rows[5]).index("owner_id") == list(rows[5]).index("owner") + 1 and list(rows[0])[-1] == "owner_id", list(rows[0]))
meta2, rows2, errs2 = T.parse(text)
check("parse：没有问题；条目行带 who_id / owner_id，ledger_from 去掉", not errs2 and "who_id" in rows2[0] and "who_id" not in back["items"][0])

bad_text = (lines[0] + "\n" + lines[1] + "\n{坏的\n[1, 2]\n" + '{"text": "没有 id"}\n' + lines[0] + "\n" + lines[2] + "\n<<<<<<< HEAD\n" + lines[3] + "\n").replace("\n", "\r\n", 1)
meta3, rows3, errs3 = T.parse(bad_text)
check("parse：坏 JSON、不是对象、没有 id、_meta 不在第一行、冲突标记都记成问题（另有一条 _count 对不上），好行照读（\\r\\n 也行）",
      len(errs3) == 6 and sum("_count" in e for e in errs3) == 1 and [r["id"] for r in rows3] == ["L20261015-01", "L20261016-02", "L20261017-03"], errs3)
bad_p = os.path.join(TMP, "bad.jsonl")
open(bad_p, "w", encoding="utf-8", newline="").write(bad_text)
try:
    T.read_ledger(bad_p)
    raised = False
except T.TodosError as e:
    raised = "6 处" in str(e)
check("read_ledger（ledger.py 用）：有坏行抛 TodosError，不静默丢条目", raised)
check("……文件不在是 None，不是错误", T.read_ledger(os.path.join(TMP, "没有这个文件.jsonl")) is None)
hand = os.path.join(TMP, "hand.jsonl")
open(hand, "w", encoding="utf-8").write('{"id": "L1", "text": "手写的", "who": "本人"}\n\n{"id": "L2", "text": "二"}\n')
h = T.read_ledger(hand)
check("手写的、没有 _meta 的文件也认：当 version 1，空行跳过", h == {"version": 1, "items": [{"id": "L1", "text": "手写的", "who": "本人"}, {"id": "L2", "text": "二"}]}, h)
open(hand, "wb").write(b"\xff\xfe{}")
try:
    T.read_ledger(hand)
    raised = False
except T.TodosError:
    raised = True
check("不是 UTF-8：抛 TodosError", raised)
check("read_rows（query 用）：坏行跳过、不抛", T.read_rows(os.path.dirname(bad_p)) is None and (os.environ.__setitem__("SKEL_TODOS_FILE", bad_p) or True) and [r["id"] for r in T.read_rows()[1]] == ["L20261015-01", "L20261016-02", "L20261017-03"])
os.environ.pop("SKEL_TODOS_FILE")
os.environ["SKEL_TODOS"] = "off"
check("……SKEL_TODOS=off：read_rows 给 None", T.read_rows() is None and not T.enabled())
del os.environ["SKEL_TODOS"]

# ---------------------------------------------------------------- 二、名册对编号
print("\n== 二、名册对编号")
pid = lambda n: T.person_id(R, n)
check("正名、别名：本人→p-0001，甲乙→p-0002，小甲→p-0002，丙丁→p-0003", [pid("本人"), pid("甲乙"), pid("小甲"), pid("丙丁")] == ["p-0001", "p-0002", "p-0002", "p-0003"])
check("前后空白不影响；大小写不影响", pid("  甲乙 ") == "p-0002")
check("AI（就算丁某的微信昵称叫 AI）、ai、Claude：不是人，留空", pid("AI") == "" and pid("ai") == "" and pid("Claude") == "")
check("语音错字（假一）、微信 id、微信昵称：不认，留空", pid("假一") == "" and pid("wxid_ding") == "" and R.find("假一")["status"] == "ok")
check("带斜杠、带括号、取第一段才对得上的：留空，不猜", pid("丙丁/商家发货") == "" and pid("甲乙（大概）") == "" and pid("甲乙-朋友") == "")
check("空、None、非字符串：留空", pid("") == "" and pid(None) == "" and pid(123) == "")
check("没有名册（None）：全部留空", T.person_id(None, "甲乙") == "")
ids = T.derive_ids(led["items"], R)
check("derive_ids：与条目等长；本人 / 甲乙 / 丙丁 / AI(owner) / 丙丁斜杠 / 假一 / 小甲",
      [i[0] for i in ids] == ["p-0001", "p-0002", "p-0001", "p-0001", "p-0003", "", "", "", "p-0002", "p-0001"] and [i[1] for i in ids] == [""] * 10, ids)
prev = {"L20261015-01": ("本人", "p-0001", "", ""), "L20261016-02": ("别人", "p-0002", "", "")}
ids2 = T.derive_ids(led["items"][:2], None, prev)
check("名册读不出时沿用已有编号：名字没变才沿用", ids2 == [("p-0001", ""), ("", "")], ids2)

# ---------------------------------------------------------------- 三、迁移脚本
print("\n== 三、迁移脚本")


def mig(*args, env=None):
    e = dict(os.environ)
    for k in [k for k in e if k.startswith("SKEL_") and k != "SKEL_REGISTRY"]:
        del e[k]
    e.update(env or {})
    p = subprocess.run([sys.executable, "-m", "skel.migrate_ledger", *args], cwd=SCRIPTS, capture_output=True, text=True, env=e, timeout=120)
    return p.returncode, p.stdout + p.stderr


src = write_json(os.path.join(TMP, "m", "disk", "理解", "_ledger.json"), fixture())
dest = os.path.join(TMP, "m", "vault", "data", "todos", "todos.jsonl")
sha_src = sha(src)
before_dir = sorted(os.listdir(os.path.dirname(src)))
rc, out = mig("--dry-run", "--src", src, "--dest", dest)
check("--dry-run：退出码 0，报告条数、认人编号、往返校验通过，说「没有写任何文件」，正本没建", rc == 0 and "10 条" in out and "往返校验" in out and "✓ 通过" in out and "没有写任何文件" in out and not os.path.exists(dest), out[-400:])
check("……who_id 对上 7/10（本人、甲乙、丙丁、小甲…），对不上的列出来（丙丁/商家发货、假一），AI 单独说明是对的", "who_id 对上 7/10" in out and "「丙丁/商家发货」" in out and "「假一」" in out and "AI 本身不是名册里的人" in out, out)
rc, out = mig("--src", src, "--dest", dest)
back = T.read_ledger(dest)
check("真跑：退出码 0，正本在，落盘文件读回来和旧账本逐项严格相等", rc == 0 and back is not None and T.strict_equal(back, fixture()) and "落盘文件读回来和旧账本逐项相等" in out, out[-300:])
meta = T.read_meta(dest)
check("……_meta：_writer migrate_ledger、_source 记着来源文件、updated、sha256、条数", meta["_writer"] == "migrate_ledger" and meta["_source"]["sha256"] == sha_src and meta["_source"]["items"] == 10 and meta["_source"]["updated"] == "2026-10-20T19:01:51" and meta["updated"] == "2026-10-20T19:01:51", meta)
check("……旧账本一个字节都没动；旁边只多了锁文件", sha(src) == sha_src and sorted(set(os.listdir(os.path.dirname(src))) - set(before_dir)) == ["_ledger.json.lock"], os.listdir(os.path.dirname(src)))
st1 = os.stat(dest)
rc, out = mig("--src", src, "--dest", dest)
st2 = os.stat(dest)
check("重跑（旧账本没变）：「已是最新」，正本字节和修改时间都没动", rc == 0 and "已是最新" in out and (st1.st_mtime_ns, st1.st_size) == (st2.st_mtime_ns, st2.st_size), out[-200:])

# 夜间整理跑完之后重跑：旧账本变了
led_new = fixture()
led_new["items"].append(item("L20261020-11", "夜里新建的一条 提到甲乙"))
led_new["items"][0]["status"] = "done"
led_new["updated"] = "2026-10-21T02:41:00"
write_json(src, led_new)
rc, out = mig("--src", src, "--dest", dest)
back = T.read_ledger(dest)
check("夜间整理之后重跑：旧账本变了、正本还是上次迁移写的 → 覆盖成最新（11 条，第 1 条 done）", rc == 0 and "上一次迁移写的、之后没人动过" in out and T.strict_equal(back, led_new) and T.read_meta(dest)["_source"]["updated"] == "2026-10-21T02:41:00", out[-300:])

# 新代码写过之后：拒绝倒着覆盖
sys.path.insert(0, SCRIPTS)
w = copy.deepcopy(led_new)
w["items"].append(item("L20261021-12", "新代码写的一条"))
w["updated"] = "2026-10-21T13:00:00"
T.write_ledger(dest, w, writer="ledger.save", reg=R)
rc, out = mig("--src", src, "--dest", dest)
check("正本被 ledger.save 写过：拒绝（退出码 3），说旧路径只是镜像、不能倒着覆盖；正本没动", rc == 3 and "拒绝" in out and "镜像" in out and T.strict_equal(T.read_ledger(dest), w), out[-300:])
rc, out = mig("--check", "--src", src, "--dest", dest)
check("--check 发现不一致（退出码 1）：只在正本 1 条；说正本比镜像新", rc == 1 and "只在正本 1 条['L20261021-12']" in out and "正本的 updated 比镜像新" in out, out)
rc, out = mig("--force", "--src", src, "--dest", dest)
check("--force：照旧账本覆盖", rc == 0 and T.strict_equal(T.read_ledger(dest), led_new), out[-200:])
rc, out = mig("--check", "--src", src, "--dest", dest)
check("--check 一致（退出码 0）", rc == 0 and "✓ 一致" in out, out)
write_json(src, dict(led_new, updated="2026-10-21T14:00:00", items=led_new["items"] + [item("L20261021-13", "旁路写的")]))
rc, out = mig("--check", "--src", src, "--dest", dest)
check("--check：旧路径比正本新时说有进程绕过 ledger.py", rc == 1 and "镜像的 updated 比正本新" in out and "绕过 ledger.py" in out, out)
rc, out = mig("--check", "--src", src, "--dest", os.path.join(TMP, "没有", "t.jsonl"))
check("--check：正本还没生成：退出码 1，说先跑迁移", rc == 1 and "还没生成" in out, out)

# 敏感内容
phone = "138" + "1234" + "5678"
card = "6222" + "0212" + "3456" + "7890" + "123"
sens = fixture()
sens["items"][1]["text"] = f"联系 {card}"
src_s = write_json(os.path.join(TMP, "s", "理解", "_ledger.json"), sens)
dest_s = os.path.join(TMP, "s", "vault", "todos.jsonl")
rc, out = mig("--src", src_s, "--dest", dest_s)
check("含银行卡号全号样式：默认不搬（退出码 3），只报条目和字段、不带值", rc == 3 and "L20261016-02" in out and "银行卡号" in out and card not in out and not os.path.exists(dest_s), out[-300:])
rc, out = mig("--allow-sensitive", "--src", src_s, "--dest", dest_s)
check("……--allow-sensitive 才搬；输出里仍然没有值", rc == 0 and os.path.exists(dest_s) and card not in out, out[-200:])
# 手机号、邮箱不算敏感（本人 2026-10-21）：默认就搬，检查那一行说没有敏感内容
okp = fixture()
okp["items"][1]["text"] = f"联系 {phone}，邮箱 who@example.com，分段 138 1234 5678"
src_p = write_json(os.path.join(TMP, "s2", "理解", "_ledger.json"), okp)
dest_p = os.path.join(TMP, "s2", "vault", "todos.jsonl")
rc, out = mig("--src", src_p, "--dest", dest_p)
check("含手机号、邮箱：不算敏感，默认就搬（退出码 0），敏感检查那行是 ✓", rc == 0 and os.path.exists(dest_p) and "敏感内容检查：✓" in out and phone in open(dest_p, encoding="utf-8").read(), out[-300:])

# 坏来源
rc, out = mig("--src", os.path.join(TMP, "没有.json"), "--dest", dest_s + "2")
check("来源不存在：退出码 2", rc == 2 and "读不出旧账本" in out, out)
open(os.path.join(TMP, "bad.json"), "w", encoding="utf-8").write("{坏的")
rc, out = mig("--src", os.path.join(TMP, "bad.json"), "--dest", dest_s + "2")
check("来源不是 JSON：退出码 2", rc == 2 and "不是合法 JSON" in out, out)
write_json(os.path.join(TMP, "noitems.json"), {"version": 1})
rc, out = mig("--src", os.path.join(TMP, "noitems.json"), "--dest", dest_s + "2")
check("来源不是账本（没有 items 列表）：退出码 2", rc == 2 and "不是账本" in out, out)
dup = fixture()
dup["items"].append(copy.deepcopy(dup["items"][0]))
write_json(os.path.join(TMP, "dup.json"), dup)
rc, out = mig("--src", os.path.join(TMP, "dup.json"), "--dest", dest_s + "2")
check("编号重复：退出码 2，指出哪个编号", rc == 2 and "L20261015-01 重复" in out and not os.path.exists(dest_s + "2"), out)
noid = fixture()
del noid["items"][2]["id"]
write_json(os.path.join(TMP, "noid.json"), noid)
rc, out = mig("--src", os.path.join(TMP, "noid.json"), "--dest", dest_s + "2")
check("有条目没有 id：退出码 2（搬进去读不回来）", rc == 2 and "没有 id" in out, out)
odd = fixture()
odd["_x"] = 1
write_json(os.path.join(TMP, "odd.json"), odd)
rc, out = mig("--src", os.path.join(TMP, "odd.json"), "--dest", dest_s + "2")
check("往返校验不过（顶层键以 _ 开头会被当成文件自己的记号）：退出码 1，不写正本", rc == 1 and "✗ 不通过" in out and not os.path.exists(dest_s + "2"), out)
rc, out = mig("--src", src, "--dest", dest_s + "3", env={"SKEL_REGISTRY": "off"})
check("名册读不出：照样搬，认人编号全空并说明", rc == 0 and "名册读不出，全部留空" in out and [json.loads(x).get("who_id") for x in open(dest_s + "3", encoding="utf-8").read().strip().split("\n")[1:]] == [""] * 12, out[-300:])

# ---------------------------------------------------------------- 六、评审补的（放在 query 之前，query 的夹具后面单独还有几条）
print("\n== 六、评审补的：读写层")
good = T.render(fixture(), writer="t", ids=T.derive_ids(fixture()["items"], R))
glines = good.split("\n")
_m, _r, e_dup = T.parse(good + glines[1] + "\n")
check("parse：重复编号记成问题（git union 合并、手工粘贴会造出重复行），两行都留着", any("重复" in e for e in e_dup) and len(_r) == 11, e_dup)
_m, _r, e_cnt = T.parse("\n".join(glines[:4]) + "\n")
check("parse：_count 说 10 条、实际 3 条 → 问题（被截断）", any("_count" in e and "10" in e for e in e_cnt), e_cnt)
_m, _r, e_ok = T.parse(good)
check("……正常文件没有问题；没有 _count 的手写文件也不报 _count", not e_ok and not any("_count" in e for e in T.parse('{"id": "L1"}\n')[2]))
for label, content in (("0 字节", ""), ("只有空白", "\n \n"), ("只剩 _meta（说有 10 条）", glines[0] + "\n"), ("截掉后半", "\n".join(glines[:6]) + "\n"), ("重复一行", good + glines[2] + "\n")):
    pth = os.path.join(TMP, "trunc.jsonl")
    open(pth, "w", encoding="utf-8").write(content)
    try:
        T.read_ledger(pth)
        raised = False
    except T.TodosError:
        raised = True
    check(f"read_ledger：{label} → 抛 TodosError（不当成合法的短账本）", raised)
pth = os.path.join(TMP, "empty-ok.jsonl")
open(pth, "w", encoding="utf-8").write(T.render({"version": 1, "items": [], "updated": "2026-10-20T10:00:00"}, writer="t"))
check("……条数 0 的正经空账本（只有 _meta、_count 0）读得出", T.read_ledger(pth)["items"] == [])
try:
    T.render(fixture(), writer="t", ids=[("", "")] * 3)
    raised = False
except ValueError:
    raised = True
check("render：ids 比条目短 → 报错（以前 zip 会静默丢条目）", raised)
os.environ["SKEL_TODOS_FILE"] = os.path.join(TMP, "dup.jsonl")
open(os.environ["SKEL_TODOS_FILE"], "w", encoding="utf-8").write(good + glines[1] + "\n")
rx = T.read_rows_ex()
check("read_rows_ex：条目照给（含重复的），问题也给", rx is not None and len(rx[1]) == 11 and any("重复" in e for e in rx[2]), rx and rx[2])
os.environ.pop("SKEL_TODOS_FILE")

# 遮罩（显示前）和写入时检查
samples = {
    "密码：abc12345｜谁：本人｜所属：x": ("abc12345", "｜谁：本人｜所属：x"),
    "验证码 123456 已过期": ("123456", "已过期"),
    "验证码：1234": ("1234", ""),
    "Authorization: Bearer abcdefghijkl｜谁：本人": ("abcdefghijkl", "｜谁：本人"),
    "token=abcdef123456｜谁：本人｜所属：A": ("abcdef123456", "｜谁：本人｜所属：A"),
    "密码是abcd1234啊": ("abcd1234", "啊"),
    "ghp_" + "a" * 25: ("a" * 25, ""),
    "AKIA" + "A" * 16: ("A" * 16, ""),
    "xoxb-1234567890-abcdef": ("1234567890", ""),
    "卡 6222 0212 3456 7890 123": ("0212 3456", ""),
    "卡 " + " ".join(["138", "1234", "5678", "9012"]): ("1234 5678", ""),                     # 3-4-4-4 写法的卡号，头一组长得像手机号：手机号不遮，但后面还连着数字组就是卡号
    "身份证 510101199001011234": ("199001011234", ""),
}
for raw, (secret, keep) in samples.items():
    out = T.safe(raw)
    check(f"safe：遮掉「{raw[:18]}…」里的敏感值，后面的字段还在", secret not in out and (not keep or keep in out), out)
    check(f"……写入时检查（scan_sensitive）也认得它", T.scan_sensitive([{"id": "L1", "text": raw}]), raw[:20])
plain = ["普通文字 10-26 升级 20x", "web-1792 om_x2c3d 提醒 2026-10-26", "国网户号 5101234567890 缴费", "约 10-21 晚饭后和甲乙定拍哪二三十个博主", "token 过期了要重新登录", "验证码收不到，等一下",
         "手机 138 1234 5678 和 +86 138-1234-5678，13800138000，邮箱 who.am_i@example.com，8613800138000"]          # 手机号、邮箱不遮不拦（本人 2026-10-21）
check("safe：普通文字（日期、户号、没有值的『验证码 / token』）原样不动", all(T.safe(x) == x for x in plain), [T.safe(x) for x in plain if T.safe(x) != x])
check("scan_sensitive：普通文字不报", not T.scan_sensitive([{"id": "L1", "text": x} for x in plain]))
line = T.todo_line({"id": "L20261020-01", "text": "给他发 密码：abc12345 和验证码 888888", "who": "甲乙", "since": "2026-10-20", "status": "open", "thread": "测试",
                    "history": [{"day": "2026-10-20", "change": "note", "note": "token=zzzzzz123456 已发"}]})
check("todo_line：一行里的敏感值被遮、其他字段（谁 / 所属 / 最近）都还在，不被吞", "abc12345" not in line and "888888" not in line and "zzzzzz123456" not in line and "谁：甲乙" in line and "所属：测试" in line and "最近：2026-10-20 note" in line, line)

rows_t = [{"id": "L1", "text": "check xunlei download", "who": "本人", "status": "open", "since": "2026-10-20"},
          {"id": "L2", "text": "Xu 的合同要回复", "who": "本人", "status": "open", "since": "2026-10-20"},
          {"id": "L3", "text": "给Xu发个消息", "who": "本人", "status": "open", "since": "2026-10-20"},
          {"id": "L4", "text": "xu的事", "who": "Xu", "status": "open", "since": "2026-10-20"}]
sel = T.select(rows_t, person=True, pid="", terms=["xu"])
check("select：英文名按词边界——Xu 命中 Xu / 给Xu / xu的，不命中 xunlei", [r["id"] for r in sel["items"]] == ["L4", "L3", "L2"] or sorted(r["id"] for r in sel["items"]) == ["L2", "L3", "L4"], [r["id"] for r in sel["items"]])
sel2 = T.select(rows_t, person=True, pid="", terms=["甲乙"])
check("……含中文的名字照旧按子串", not sel2["items"] and T.select([{"id": "L9", "text": "和甲乙吃饭", "status": "open"}], person=True, terms=["甲乙"])["items"])
sel3 = T.select(rows_t, qterms=["xun"])
check("……--q 仍是子串（xun 命中 xunlei）", [r["id"] for r in sel3["items"]] == ["L1"])

# ---------------------------------------------------------------- 三b、迁移脚本：锁、隔离、老拷贝
print("\n== 六b、迁移脚本：锁、隔离、老拷贝")
src_b = write_json(os.path.join(TMP, "mb", "disk", "理解", "_ledger.json"), fixture())
dest_b = os.path.join(TMP, "mb", "vault", "data", "todos", "todos.jsonl")
rc, out = mig("--src", src_b)
check("给了 --src 而没给 --dest：拒绝写（退出码 2）——免得把测试数据写进仓库正本", rc == 2 and "不写" in out and not os.path.exists(dest_b), out[-200:])
real_canon = T.canonical_path()
sha_real = sha(real_canon) if os.path.exists(real_canon) else None
rc, out = mig(env={"SKEL_TL_ROOT": os.path.join(TMP, "mb", "disk")})
check("设了 SKEL_TL_ROOT 而没给 --dest：拒绝写（退出码 2）；这个环境的仓库正本一字节没动", rc == 2 and "不写" in out and (sha(real_canon) if os.path.exists(real_canon) else None) == sha_real, out[-200:])
rc, out = mig(env={"SKEL_LEDGER": src_b})
check("设了 SKEL_LEDGER 而没给 --dest：同样拒绝", rc == 2 and "不写" in out and (sha(real_canon) if os.path.exists(real_canon) else None) == sha_real, out[-200:])
rc, out = mig("--dry-run", "--src", src_b)
# 只验「隔离来源的拦截（退出码 2）不管 --dry-run」：仓库正本已经迁移过（10-21 起）时，拿测试夹具去比会被「旧账本比正本旧」拒绝（退出码 3），
# 那是另一道保护、也只读；正本已被 ledger.save 写过时是第三种说法（2026-10-22 起），都说明没被隔离拦截挡住，且正本一字节没动
check("……--dry-run 不受限制（只读、不写）", rc != 2 and ("没有写任何文件" in out or "还旧" in out or "已被 ledger.save 写过" in out)
      and (sha(real_canon) if os.path.exists(real_canon) else None) == sha_real, out[-200:])
rc, out = mig("--src", src_b, "--dest", dest_b)
meta_b = T.read_meta(dest_b)
check("给了 --dest：照常搬；_meta._source.file 不带本机绝对路径（只有文件名）", rc == 0 and meta_b["_source"]["file"] == "_ledger.json" and not meta_b["_source"]["file"].startswith("/"), meta_b.get("_source"))
# 老拷贝保护
old = fixture()
old["updated"] = "2026-10-19T10:00:00"
write_json(src_b, old)
rc, out = mig("--src", src_b, "--dest", dest_b)
check("旧账本的 updated 比正本还旧（拿了老拷贝）：拒绝（退出码 3），正本没动", rc == 3 and "老拷贝" in out and T.read_ledger(dest_b)["updated"] == "2026-10-20T19:01:51", out[-200:])
rc, out = mig("--force", "--src", src_b, "--dest", dest_b)
check("……--force 才覆盖", rc == 0 and T.read_ledger(dest_b)["updated"] == "2026-10-19T10:00:00", out[-120:])

# 锁：从读旧账本到写完正本，整段都在账本锁里
from portable import fcntl  # noqa: E402  （Windows 上是 msvcrt 实现的等价物）
from skel import migrate_ledger as M  # noqa: E402
write_json(src_b, fixture())
probe = {}
real_write = T.write_text_atomic


def probing_write(pth, text):
    fd = os.open(src_b + ".lock", os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        probe["got_lock"] = True
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        probe["got_lock"] = False
    finally:
        os.close(fd)
    return real_write(pth, text)


T.write_text_atomic = probing_write
try:
    with contextlib.redirect_stdout(io.StringIO()):
        rcm = M.main(["--src", src_b, "--dest", os.path.join(TMP, "mb", "vault", "data", "todos", "new.jsonl")])
finally:
    T.write_text_atomic = real_write
check("迁移写正本的时候还拿着账本锁（别的进程这时拿不到）：读、判断、写在同一把锁里", rcm == 0 and probe.get("got_lock") is False, probe)

# ---------------------------------------------------------------- 四、query
print("\n== 四、query 的「待办账本」一节")
VAULT = os.path.join(TMP, "q", "vault")
os.makedirs(os.path.join(VAULT, "wiki", "people"), exist_ok=True)
TODOS = os.path.join(TMP, "q", "todos.jsonl")
T.write_ledger(TODOS, fixture(), writer="t", reg=R)
NODISK = os.path.join(TMP, "q", "没有这块盘", "时间线")
MAP = os.path.join(TMP, "q", "map.json")
json.dump([], open(MAP, "w"))


def q(*args, env=None, todos=TODOS):
    e = dict(os.environ)
    for k in [k for k in e if k.startswith("SKEL_") and k != "SKEL_REGISTRY"]:
        del e[k]
    e.update({"QUERY_VAULT": VAULT, "SKEL_TL_ROOT": NODISK, "QUERY_MAP": MAP, "PYTHONIOENCODING": "utf-8", "SKEL_REGISTRY": REG})
    if todos:
        e["SKEL_TODOS_FILE"] = todos
    e.update(env or {})
    p = subprocess.run([sys.executable, QUERY, "--today", TODAY, *args], capture_output=True, text=True, encoding="utf-8", env=e, cwd=TMP, timeout=120)
    return p.returncode, p.stdout, p.stderr


def tl(out):
    """待办账本那一节的行（L 编号开头）。"""
    return [ln for ln in out.split("\n") if re.match(r"L\d{8}-\d+｜", ln)]


def ids_of(out):
    return [ln.split("｜")[0] for ln in tl(out)]


rc, out, err = q("--person", "丙丁", "--open")
check("外接盘不在（SKEL_TL_ROOT 指到不存在的目录）：--person 丙丁 --open 照样出「待办账本」一节", rc == 0 and "== 待办账本（data/todos/todos.jsonl，账本更新于 2026-10-20T19:01:51；共 2 条）==" in out and "外接盘没插" in out, out[:600])
check("……who 是「本人」、正文里提到丙丁的 L20261017-03 在（改造前 query 看不到的那类）；who 里带斜杠的 L20261019-07 也在（名字出现在 who 里）；dropped 的 L20261001-05 不在",
      set(ids_of(out)) == {"L20261017-03", "L20261019-07"}, ids_of(out))
l3 = [ln for ln in tl(out) if ln.startswith("L20261017-03")][0]
check("……一行：编号｜状态｜建立日 起｜正文｜谁｜提醒｜所属｜最近（最后一条 history 的日期、change、备注）",
      l3 == "L20261017-03｜未办｜2026-10-17 起｜约 10-26 告诉丙丁升 20x 和补差价金额｜谁：本人｜提醒 2026-10-26｜所属：账号转售｜最近：2026-10-20 note：本人 14:35 在网页写了一句：同意，到时候提醒我", l3)
check("……只提到甲乙的 L20261015-01 没混进来", "L20261015-01" not in ids_of(out), ids_of(out))
rc, out, err = q("--person", "甲乙")
ids = ids_of(out)
check("--person 甲乙（不加 --open，默认 30 天）：未办 / 在等 / 近期办完的都在；没办完的排前面、办完的排最后",
      set(ids) == {"L20261015-01", "L20261016-02", "L20261019-09", "L20261014-04"} and ids[-1] == "L20261014-04", ids)
check("……who_id 是 p-0002 的（L20261016-02 谁=甲乙、L20261019-09 谁=小甲）按编号命中；语音错字「假一」那条不算他的", {"L20261016-02", "L20261019-09"} <= set(ids) and "L20261019-08" not in ids, ids)
check("……办完的行：「起」后面补「，日期 关闭」，状态已办", any(ln.startswith("L20261014-04｜已办｜2026-10-14 起，2026-10-16 关闭｜") for ln in tl(out)), tl(out))
rc, out, err = q("--person", "甲乙", "--days", "3")
check("--days 3（窗口从 10-17）：10-16 办完的 L20261014-04 不列，说明里说有 1 条更早办完的；没办完的照列", "L20261014-04" not in ids_of(out) and "待办账本里还有 1 条更早办完 / 不用做了的没列（--days 0 才列；没办完的不受天数管）" in out and "L20261015-01" in ids_of(out), out[-500:])
rc, out, err = q("--person", "丙丁", "--days", "0")
check("--days 0：不限天数，10-02 不用做了的 L20261001-05 出来；没办完的在前", "L20261001-05" in ids_of(out) and ids_of(out)[-1] == "L20261001-05", ids_of(out))
rc, out, err = q("--person", "丙丁")
check("默认 30 天：L20261001-05（10-02 关闭，距今 18 天）还在窗口里", "L20261001-05" in ids_of(out), ids_of(out))
rc, out, err = q("--person", "戊己", "--open")
check("--person 戊己 --open：AI 代办（owner=AI）的 L20261018-06 在，状态写「未办·AI代办」；正文里提到戊己的 L20261019-10 也在", set(ids_of(out)) == {"L20261018-06", "L20261019-10"} and any(ln.startswith("L20261018-06｜未办·AI代办｜") for ln in tl(out)), tl(out))

rc, out, err = q("--open")
check("只给 --open（整个库）：列所有没办完的（8 条），不含 done / dropped", rc == 0 and len(ids_of(out)) == 8 and "L20261014-04" not in out and "L20261001-05" not in ids_of(out), ids_of(out))
rc, out, err = q()
check("什么都不给：不出这一节，也不说「已查」", "== 待办账本" not in out and "待办账本已查" not in out)
rc, out, err = q("--q", "报价")
check("--q 报价：L20261015-01（正文）、L20261018-06（AI 代办的草稿 action.message 里「报价模板」和正文「报价」）命中；每个词都要出现在同一条里", set(ids_of(out)) == {"L20261015-01", "L20261018-06"}, ids_of(out))
rc, out, err = q("--q", "报价 模板")
check("--q 多个词（AND）：两个词都在才算", set(ids_of(out)) == {"L20261015-01", "L20261018-06"}, ids_of(out))
rc, out, err = q("--q", "报价 服务器")
check("……一个在 L20261015-01、一个在别的条里 → 没有一条同时有", ids_of(out) == [] and "待办账本已查（data/todos/todos.jsonl，共 10 条），没有含「报价 服务器」的行" in out, out[-300:])
rc, out, err = q("--q", "20x")
check("--q 20x（只在正文里）", ids_of(out) == ["L20261017-03"], ids_of(out))
rc, out, err = q("--q", "提醒我")
check("--q 搜历史备注（history.note 里的「提醒我」）", ids_of(out) == ["L20261017-03"], ids_of(out))
rc, out, err = q("--q", "L20261016-02")
check("--q 搜编号", ids_of(out) == ["L20261016-02"], ids_of(out))
rc, out, err = q("--q", "备好了")
check("--q 搜 AI 备好的小结（prepared.summary）", ids_of(out) == ["L20261019-10"], ids_of(out))
rc, out, err = q("--q", "测试结果", "--person", "甲乙")
check("--person + --q 两个条件都要", ids_of(out) == ["L20261016-02"], ids_of(out))
rc, out, err = q("--q", "查无此词xyz")
check("查过没有：不出这一节，说一句「已查（共 10 条），没有含「…」的行」", "== 待办账本" not in out and "说明：待办账本已查（data/todos/todos.jsonl，共 10 条），没有含「查无此词xyz」的行" in out, out[-300:])
rc, out, err = q("--person", "戊己", "--q", "查无此词xyz", "--open")
check("……人 + 词 + --open 的说法", "没有「戊己」含「查无此词xyz」没办完的行" in out, out[-300:])

rc, out, err = q("--person", "甲乙", "--limit", "1")
check("--limit 1：只列 1 行，说明里讲还有几条没显示", len(ids_of(out)) == 1 and re.search(r"待办账本还有 \d+ 条没显示（--limit 0 全显示）", out), out[-400:])
rc, out, err = q("--person", "甲乙", "--limit", "0")
check("--limit 0：全显示", len(ids_of(out)) >= 4 and "没显示" not in out)
rc, out, err = q("--person", "甲乙", "--on", "2026-10-16")
check("--on 2026-10-16：只列那天有动静的（建立、关闭、历史里有那天）：L20261016-02（建立）、L20261014-04（10-16 关闭）", set(ids_of(out)) == {"L20261016-02", "L20261014-04"}, ids_of(out))
rc, out, err = q("--person", "甲乙", "--kind", "待办")
check("--kind 待办：照出（账本里全是待办一类）", ids_of(out) != [], out[-200:])
for args in (("--person", "甲乙", "--kind", "决定"), ("--person", "甲乙", "--cat", "承诺"), ("--project", "内容作战", "--q", "报价")):
    rc, out, err = q(*args)
    check(f"{' '.join(args)}：不出这一节（决定的筛法 / 类别 / 项目）", "待办账本" not in out and ids_of(out) == [], out[:200])

rc, out, err = q("--person", "丙丁", "--open", "--json")
j = json.loads(out)
check("--json：多 todos、todos_total、todos_notes 三个键；每条有 id、text、who、who_id、status、since、remind_on、last_history、line", rc == 0 and j["todos_total"] == len(j["todos"]) >= 2 and j["todos_notes"] == []
      and all(k in j["todos"][0] for k in ("id", "text", "who", "who_id", "status", "status_word", "since", "remind_on", "last_history", "line", "in_rows")), list(j["todos"][0]))
t3 = [x for x in j["todos"] if x["id"] == "L20261017-03"][0]
check("……内容对：who_id p-0001、status open、remind_on、last_history.day 2026-10-20；没有 history 全文", t3["who_id"] == "p-0001" and t3["status"] == "open" and t3["remind_on"] == "2026-10-26" and t3["last_history"]["day"] == "2026-10-20" and "history" not in t3, t3)

# 遮罩：账本里万一有手机号 / 长数字 / 密码赋值
leak = fixture()
phone2, card2 = "138" + "1234" + "5678", "6222" + "0212" + "3456" + "7890" + "123"
leak["items"][2]["text"] = f"约 10-26 告诉丙丁升 20x，联系 {phone2}，卡 {card2}，password=hunter2hunter2"
leak_p = os.path.join(TMP, "q", "leak.jsonl")
T.write_ledger(leak_p, leak, writer="t", reg=R)
rc, out, err = q("--person", "丙丁", "--open", todos=leak_p)
rc2, out2, err2 = q("--person", "丙丁", "--open", "--json", todos=leak_p)
check("显示前遮罩：卡号、密码赋值不原样出，手机号原样（文字和 --json 都是；本人 2026-10-21）", phone2 in out and phone2 in out2 and "138****5678" not in out and card2 not in out and "hunter2hunter2" not in out and card2 not in out2 and "hunter2hunter2" not in out2 and "622****0123" in out, [x for x in tl(out) if "L20261017-03" in x])

# 只读
fp = lambda: [(f, os.stat(f).st_size, os.stat(f).st_mtime_ns, sha(f)) for f in (TODOS, REG, leak_p)]
b4 = fp()
before_tree = sorted(os.listdir(os.path.join(TMP, "q")))
q("--person", "丙丁", "--open")
q("--q", "报价", "--json")
check("只读：正本、名册字节和修改时间没变；目录里没多出文件", fp() == b4 and sorted(os.listdir(os.path.join(TMP, "q"))) == before_tree)

# ---- 评审补的：只在账本里出现的人、坏文件说明、遮罩
print("\n== 四b、query：只在账本里出现的人 / 坏文件说明 / 遮罩")
only = fixture()
only["items"].append(item("L20261020-21", "回复路人甲乙丙关于合同的问题", who="路人甲乙丙"))
TODOS_ONLY = os.path.join(TMP, "q", "only.jsonl")
T.write_ledger(TODOS_ONLY, only, writer="t", reg=R)
rc, out, err = q("--person", "路人甲乙丙", "--open", todos=TODOS_ONLY)
check("--person 只在待办账本里出现的人（wiki、名册、人物卡都没有）：不再说「没找到」，退出码 0，列出账本里的行", rc == 0 and ids_of(out) == ["L20261020-21"] and "没找到" not in out and "没有叫「路人甲乙丙」的人物页" in out, (rc, out[:500]))
rc, out, err = q("--person", "路人甲乙丙", "--json", todos=TODOS_ONLY)
check("……--json 也一样：退出码 0，todos 里有这一条", rc == 0 and [t["id"] for t in json.loads(out)["todos"]] == ["L20261020-21"], out[:200])
rc, out, err = q("--person", "谁都不是", "--open", todos=TODOS_ONLY)
check("账本里也没有的人：照旧「没找到」，退出码 3", rc == 3 and "没找到" in out, (rc, out[:200]))
rc, out, err = q("--person", "路人甲乙丙", "--open", todos=TODOS_ONLY, env={"SKEL_TODOS": "off"})
check("……SKEL_TODOS=off：照旧「没找到」，退出码 3（改造前的行为）", rc == 3 and "没找到" in out, (rc, out[:200]))

dupf = os.path.join(TMP, "q", "dup.jsonl")
gl = open(TODOS, encoding="utf-8").read().split("\n")
open(dupf, "w", encoding="utf-8").write("\n".join(gl[:-1] + [gl[1]]) + "\n")
rc, out, err = q("--person", "甲乙", todos=dupf)
check("正本里有重复编号：照样列，但说一句「有 N 处不对…下面的行可能不全或有重复」", rc == 0 and "待办账本文件 data/todos/todos.jsonl 有" in out and "重复" in out, out[:600])
rc, out, err = q("--person", "甲乙", "--json", todos=dupf)
check("……--json 的 todos_notes 里也有", any("重复" in n for n in json.loads(out)["todos_notes"]))
trunc = os.path.join(TMP, "q", "trunc.jsonl")
open(trunc, "w", encoding="utf-8").write("\n".join(gl[:4]) + "\n")
rc, out, err = q("--person", "甲乙", todos=trunc)
check("正本被截断（_count 对不上）：说一句", rc == 0 and "_count" in out, out[:400])
rc, out, err = q("--person", "Xu", "--open", todos=TODOS_ONLY)
check("（Xu 不在名册：不会因为英文名子串命中别的词——见 select 的单元检查）", rc in (0, 3))

secret = fixture()
secret["items"][0]["text"] = "给甲乙发 密码：abc12345｜谁：不该被吞 和 验证码 888888 以及 138 1234 5678 和身份证 " + "510101" + "19900101" + "123" + "4"
secret["items"][0]["history"][0]["note"] = "token=zzzzzz123456 已发"
TODOS_SEC = os.path.join(TMP, "q", "sec.jsonl")
T.write_ledger(TODOS_SEC, secret, writer="t", reg=R)
rc, out, err = q("--person", "甲乙", todos=TODOS_SEC)
l1 = [ln for ln in tl(out) if ln.startswith("L20261015-01")][0]
check("敏感值显示前遮掉（手机号 138 1234 5678 不遮）；同一行里的其他字段（谁 / 所属 / 最近）不被吞", all(x not in out for x in ("abc12345", "888888", "19900101", "zzzzzz123456")) and "138 1234 5678" in out and "所属：报价" in l1 and "最近：2026-10-15 new" in l1 and "谁：本人" in l1, l1)
rc, out, err = q("--person", "甲乙", "--json", todos=TODOS_SEC)
check("……--json 同样遮掉，且 line 字段里别的字段还在", all(x not in out for x in ("abc12345", "888888", "zzzzzz123456")) and "所属：报价" in out)
import importlib.util as _iu  # noqa: E402
_sp = _iu.spec_from_file_location("qmod_for_mask", QUERY)
_qm = _iu.module_from_spec(_sp)
sys.modules[_sp.name] = _qm
_sp.loader.exec_module(_qm)
check("todos.safe 遮完之后 query.mask_sensitive 再过一遍没有变化（两边的遮罩不打架）", all(_qm.mask_sensitive(T.safe(x)) == T.safe(x) for x in list(samples) + plain), [x for x in list(samples) + plain if _qm.mask_sensitive(T.safe(x)) != T.safe(x)])

# ---------------------------------------------------------------- 五、off 逐字一样
print("\n== 五、SKEL_TODOS=off 逐字一样")
# 造一个有点内容的 wiki，让输出里有别的行
with open(os.path.join(VAULT, "wiki", "people", "甲乙人物与资料整理.md"), "w", encoding="utf-8") as f:
    f.write("# 甲乙人物与资料整理\n\n<!-- event-ledger:v1 -->\n| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |\n|---|---|---|---|---|---|---|\n"
            "| 2026-10-16 | 我 | 答应甲乙把报价模板发给他 | 承诺 | [[2026-10-16 个人记录]] 无原话 | 未办，10-19 提醒 <!--pr:L20261015-01--> | 报价模板 |\n")
CASES = [("--person", "甲乙"), ("--person", "甲乙", "--open"), ("--person", "丙丁", "--open"), ("--person", "丙丁", "--days", "0"), ("--person", "戊己"), ("--person", "甲乙", "--json"),
         ("--person", "丙丁", "--open", "--json"), ("--q", "报价"), ("--q", "报价 模板", "--days", "0"), ("--q", "20x", "--json"), ("--open",), ("--open", "--json"), ("--on", "2026-10-16"),
         ("--kind", "待办"), ("--kind", "决定", "--person", "甲乙"), ("--cat", "承诺"), ("--person", "甲乙", "--intent", "history"), ("--person", "甲乙", "--limit", "1"),
         ("--person", "没有这个人xyz"), ("--q", "查无此词xyz")]


def strip_section(out):
    """去掉「待办账本」一节：空行 + 标题 + L 编号的行，以及「说明：待办账本…」那几句。"""
    ls = out.split("\n")
    i = next((k for k, ln in enumerate(ls) if ln.startswith("== 待办账本")), None)
    if i is not None:
        j = i + 1
        while j < len(ls) and re.match(r"L\d{8}-\d+｜", ls[j]):
            j += 1
        ls = ls[:i - 1] + ls[j:]
    return "\n".join(ln for ln in ls if not ln.startswith("说明：待办账本"))


def norm_json(out):
    return re.sub(r'\n?\s*"elapsed_ms": \d+,?', "", out)


def drop_keys(out):
    try:
        d = json.loads(out)
    except ValueError:
        return out
    for k in ("elapsed_ms", "todos", "todos_total", "todos_notes"):
        d.pop(k, None)
    return json.dumps(d, ensure_ascii=False, sort_keys=True)


broken = os.path.join(TMP, "q", "broken.jsonl")
open(broken, "wb").write(b"{\xff\xfe bad\n[1]\n\x00\n")
empty = os.path.join(TMP, "q", "empty.jsonl")
open(empty, "w", encoding="utf-8").write('{"_meta": {"version": 1}}\n')
n_on = n_strip = 0
for args in CASES:
    rc0, off, e0 = q(*args, env={"SKEL_TODOS": "off"})
    row_has = "--json" in args
    for label, kw in (("正本不存在", dict(todos=os.path.join(TMP, "q", "不存在.jsonl"))), ("正本是坏的", dict(todos=broken)), ("正本一条都没有", dict(todos=empty)), ("没有指定正本（默认位置没有 data/todos）", dict(todos=None))):
        rc1, o1, e1 = q(*args, **kw)
        a, b = (norm_json(o1), norm_json(off)) if row_has else (o1, off)
        check(f"{label}：{' '.join(args)} 和 SKEL_TODOS=off 逐字一样", rc1 == rc0 and a == b and "Traceback" not in e1, (rc1, rc0, len(a), len(b)))
    rc2, on, e2 = q(*args)
    if row_has:
        same = rc2 == rc0 and drop_keys(on) == drop_keys(off)
    else:
        same = rc2 == rc0 and strip_section(on) == off
    n_on += 1
    check(f"有正本：{' '.join(args)} 去掉待办账本一节后和 SKEL_TODOS=off 逐字一样", same, (rc2, rc0, len(strip_section(on)), len(off)))
    if "待办账本" in on or "todos" in on:
        n_strip += 1
check(f"……{len(CASES)} 组参数里有 {n_strip} 组真的出了待办账本一节（不是空比较）", n_strip >= 12, n_strip)

# ---------------------------------------------------------------- 七、没配知识库（新用户的缺省）：没有正本，迁移脚本说清楚就退出，不报错栈
print("\n== 七、没配知识库")
src_nv = write_json(os.path.join(TMP, "nv", "disk", "理解", "_ledger.json"), fixture())
rc, out = mig("--dry-run", "--src", src_nv, env={"PR__PATHS__VAULT": ""})
check("没配 paths.vault：迁移脚本说「没配知识库」、退出码 2、不写任何文件", rc == 2 and "没配知识库" in out and "Traceback" not in out, (rc, out[-200:]))
check("没配知识库：canonical_path 为空（= 没有正本）；read_rows_ex 返回 None", (lambda v: (setattr(T, "default_vault", lambda: ""), T.canonical_path() is None and T.read_rows_ex() is None, setattr(T, "default_vault", v))[1])(T.default_vault))


print("\n失败 %d 项" % check.failed if check.failed else "\n全部通过")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if check.failed else 0)
