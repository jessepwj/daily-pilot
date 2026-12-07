"""test_ledger：核对 skel/ledger.py 的存储层（2026-10-20 第 8 步后半：待办账本正本搬进仓库 data/todos/todos.jsonl，旧路径 _ledger.json 变镜像）。
  一、旧格式不变：SKEL_LEDGER 指到 .json、正本还没生成、SKEL_TODOS=off、理解目录被换成隔离拷贝——load / save 和以前一字不差（文件内容就是 json.dumps(indent=1)），不碰仓库
  二、新格式：SKEL_LEDGER 指到 .jsonl；正本生成后（模拟正式环境）自动切过去——load 的结构和旧格式一样（who_id / owner_id 读出来去掉）、save 写正本再写镜像
  三、读不出来：正本有坏行 / 合并冲突标记 → 退到镜像并吭声；两份都读不出抛 TodosError；显式路径的 .jsonl 坏了和旧 .json 坏了一样当空
  四、外接盘不在：镜像跳过（不建目录）、锁退到临时目录、读写照常；写到一半死了正本不变、不留半截
  五、旧路径比正本新（有人绕过 ledger.py 写了旧路径）：吭声，覆盖镜像前留备份
  六、认人编号：写进文件、读出来去掉；名册读不出时沿用已有的；敏感样式的内容写进去时吭声
  七、锁：同一路径两个进程互斥；账本目录建不了不是「外接盘没插」时照旧抛错，不悄悄换一把别人锁不到的锁
  八、评审补的（2026-10-21）：正本被清空 / 截断不当成合法的短账本；旧路径比正本新时读新的那份；SKEL_TODOS_FILE 单独设着不读写真镜像；
      显式传 store_path() 也写镜像；显式路径的 .jsonl 读不出吭声
全部在临时目录里，不碰外接盘上的真账本，不碰仓库的 data/，不调模型。
  cd scripts && python3 -m skel.test_ledger
"""
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="skel-ledger-store-test-")
os.environ.setdefault("PHONE_ID", "main")
for k in [k for k in os.environ if k.startswith("SKEL_")]:
    del os.environ[k]
from skel import ledger as L  # noqa: E402
from skel import todos as T  # noqa: E402
from tl import core  # noqa: E402


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {str(info)[:300]}" if info and not ok else ""))
    if not ok:
        check.failed += 1


check.failed = 0

REG = os.path.join(TMP, "registry.jsonl")
BASE = {"kind": "person", "aliases": [], "asr_variants": [], "relation": "测试", "wechat": [], "contact_ids": [], "wiki_main": None, "merged_stems": [], "status": "确认", "first_seen": "2026-10-01", "sources": {}}
with open(REG, "w", encoding="utf-8") as f:
    for r in (dict(BASE, id="p-0001", name="林知", kind="self", aliases=["本人"]), dict(BASE, id="p-0002", name="甲乙", aliases=["小甲"]),
              dict(BASE, id="p-0009", name="丁某", wechat=[{"id": "wxid_ding", "remarks": [], "nick": "AI", "type": "personal"}])):
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
os.environ["SKEL_REGISTRY"] = REG


def item(i, who="本人", status="open", **kw):
    d = {"id": f"L20261020-{i:02d}", "text": f"第 {i} 件事 提到甲乙", "who": who, "since": "2026-10-20", "status": status, "thread": "测试", "last_reported": "", "last_checked": "",
         "history": [{"day": "2026-10-20", "mode": "night", "change": "new", "note": "说明", "status": status}]}
    d.update(kw)
    return d


def ledger(n=3):
    return {"version": 1, "items": [item(1), item(2, who="甲乙", status="waiting", remind_on="2026-10-25"), item(3, who="AI", owner="AI", action={"kind": "微信跟进", "to": "甲乙"})][:n]}


def jdump(led):
    return json.dumps(led, ensure_ascii=False, indent=1)


def setenv(**kw):
    for k in [k for k in os.environ if k.startswith("SKEL_") and k != "SKEL_REGISTRY"]:
        del os.environ[k]
    for k, v in kw.items():
        if v is not None:
            os.environ[k] = v


class Prod:
    """模拟正式环境：core.DISK / TL_ROOT 指到临时目录里的「盘」，仓库根（todos.default_vault）指到临时仓库；SKEL_* 都不设。"""

    def __init__(self, name):
        self.root = os.path.join(TMP, name)
        self.disk = os.path.join(self.root, "disk")
        self.vault = os.path.join(self.root, "vault")
        self.und = os.path.join(self.disk, "个人记录", "时间线", "理解")
        self.mirror = os.path.join(self.und, "_ledger.json")
        self.canon = os.path.join(self.vault, "data", "todos", "todos.jsonl")

    def __enter__(self):
        self.old = (core.DISK, core.TL_ROOT, T.default_vault)
        core.DISK, core.TL_ROOT = self.disk, os.path.join(self.disk, "个人记录", "时间线")
        T.default_vault = lambda: self.vault
        setenv()
        os.makedirs(self.und, exist_ok=True)
        os.makedirs(self.vault, exist_ok=True)
        return self

    def __exit__(self, *a):
        core.DISK, core.TL_ROOT, T.default_vault = self.old
        setenv()


def capture_err(fn):
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        r = fn()
    return r, buf.getvalue()


# ---------------------------------------------------------------- 一、旧格式不变
print("\n== 一、旧格式不变")
setenv(SKEL_LEDGER=os.path.join(TMP, "a", "x.json"))
check("SKEL_LEDGER=*.json：store_path 就是它、不用仓库正本", L.store_path() == os.environ["SKEL_LEDGER"] and not L.canonical_active())
led0 = ledger()
L.save(led0)
txt = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
check("SKEL_LEDGER=*.json：save 写的就是 json.dumps(indent=1)，没有认人编号、没有镜像", txt == jdump(led0) and "who_id" not in txt and not os.path.exists(os.path.join(TMP, "a", "_ledger.json")), txt[:120])
check("……load 读回来和 save 进去的逐项相等；updated 是 save 盖的", L.load() == led0 and led0["updated"][:4] == "2026")
check("……不存在的文件：load 给空账本（以前一样）", L.load(os.path.join(TMP, "没有.json")) == {"version": 1, "items": []})
bad = os.path.join(TMP, "a", "坏.json")
open(bad, "w", encoding="utf-8").write("{坏的")
check("……坏文件：load 给空账本（以前一样）", L.load(bad) == {"version": 1, "items": []})
check("……path() 仍是 SKEL_LEDGER；锁在它旁边（x.json.lock）", L.path() == os.environ["SKEL_LEDGER"])
with L.file_lock():
    pass
check("……锁文件 x.json.lock 建在账本旁边", os.path.exists(os.environ["SKEL_LEDGER"] + ".lock"))

with Prod("pre") as P:
    check("正式环境、正本还没生成：canonical_active 为假，store_path == path() == 旧路径，一切照旧", not L.canonical_active() and L.store_path() == L.path() == P.mirror, (L.store_path(), L.path()))
    L.save(ledger(2))
    check("……save 只写旧路径、不建 data/todos", os.path.exists(P.mirror) and not os.path.exists(os.path.join(P.vault, "data")) and open(P.mirror, encoding="utf-8").read().startswith('{\n "version": 1,'))
    check("……load 读旧路径", len(L.load()["items"]) == 2)

with Prod("off") as P:
    os.makedirs(os.path.dirname(P.canon))
    T.write_text_atomic(P.canon, T.render(ledger(3), writer="t", ids=[("", "")] * 3))
    check("正本在，正式环境：canonical_active 为真", L.canonical_active() and L.store_path() == P.canon)
    os.environ["SKEL_TODOS"] = "off"
    check("SKEL_TODOS=off：不用正本，store_path 回到旧路径", not L.canonical_active() and L.store_path() == P.mirror)
    for v in ("0", "none", "No", "FALSE"):
        os.environ["SKEL_TODOS"] = v
        check(f"SKEL_TODOS={v} 也算关", not L.canonical_active())
    L.save(ledger(1))
    check("……关着时 save 写旧路径、不动正本", len(L.load()["items"]) == 1 and len(T.read_ledger(P.canon)["items"]) == 3)

with Prod("iso") as P:
    os.makedirs(os.path.dirname(P.canon))
    T.write_text_atomic(P.canon, T.render(ledger(3), writer="t", ids=[("", "")] * 3))
    iso_tl = os.path.join(TMP, "iso-copy", "时间线")
    os.environ["SKEL_TL_ROOT"] = iso_tl
    saved = core.TL_ROOT
    core.TL_ROOT = iso_tl                       # TL_ROOT 是 import 时定下的；子进程里设环境变量等价于这样
    try:
        check("理解目录被换成隔离拷贝（SKEL_TL_ROOT）：不用仓库正本，账本在拷贝里", not L.canonical_active() and L.store_path() == os.path.join(iso_tl, "理解", "_ledger.json"), L.store_path())
        L.save(ledger(2))
        check("……save 只写拷贝，仓库正本一字未动", len(T.read_ledger(P.canon)["items"]) == 3 and os.path.exists(os.path.join(iso_tl, "理解", "_ledger.json")))
        os.environ["SKEL_TODOS_FILE"] = os.path.join(TMP, "iso-todos.jsonl")
        check("……显式给 SKEL_TODOS_FILE 就用它（文件还没有也算）", L.canonical_active() and L.store_path() == os.environ["SKEL_TODOS_FILE"])
    finally:
        core.TL_ROOT = saved

# ---------------------------------------------------------------- 二、新格式
print("\n== 二、新格式")
setenv(SKEL_LEDGER=os.path.join(TMP, "b", "y.jsonl"))
check("SKEL_LEDGER=*.jsonl：store_path 就是它、不写镜像", L.store_path().endswith("y.jsonl") and not L.canonical_active())
led1 = ledger()
L.save(led1)
raw = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
lines = raw.split("\n")
check("……文件：第一行 _meta，其后每条一行，末尾换行", lines[0].startswith('{"_meta": {') and len(lines) == 5 and lines[-1] == "" and all(json.loads(x)["id"] for x in lines[1:4]), lines[:2])
back = L.load()
check("……load 的结构和 save 进去的逐项相等（who_id / owner_id 读出来去掉）", T.strict_equal(back, led1) and not any("who_id" in x for x in back["items"]), T.first_diff(led1, back))
rows = [json.loads(x) for x in lines[1:4]]
check("……文件里每行有 who_id / owner_id：本人→p-0001，甲乙→p-0002，AI 留空", [r["who_id"] for r in rows] == ["p-0001", "p-0002", ""] and [r["owner_id"] for r in rows] == ["", "", ""], rows)
check("……who_id 紧跟 who；有 owner 的条目 owner_id 紧跟 owner", list(rows[2]).index("who_id") == list(rows[2]).index("who") + 1 and list(rows[2]).index("owner_id") == list(rows[2]).index("owner") + 1, list(rows[2]))
check("……_meta：version、updated、条数、谁写的", json.loads(lines[0])["_meta"]["version"] == 1 and json.loads(lines[0])["_meta"]["_count"] == 3 and json.loads(lines[0])["_meta"]["_writer"] == "ledger.save" and json.loads(lines[0])["_meta"]["updated"] == led1["updated"])
check("……文件里没有 .tmp 残留", not [f for f in os.listdir(os.path.dirname(os.environ["SKEL_LEDGER"])) if f.endswith(".tmp")])
check("……store_desc 说是 JSONL", L.store_desc().startswith("JSONL"))

with Prod("post") as P:
    # 迁移后的正式环境：旧账本先在，正本由「迁移」生成
    legacy = ledger()
    legacy["updated"] = "2026-10-20T10:00:00"
    open(P.mirror, "w", encoding="utf-8").write(jdump(legacy))
    os.makedirs(os.path.dirname(P.canon))
    T.write_text_atomic(P.canon, T.render(legacy, writer="migrate_ledger"))
    check("正本在、正式环境：load 读正本，结构和旧账本逐项相等", L.canonical_active() and T.strict_equal(L.load(), legacy), T.first_diff(legacy, L.load()))
    led = L.load()
    led["items"].append(item(4, who="小甲"))
    led["items"][0]["status"] = "done"
    L.save(led)
    can = T.read_ledger(P.canon)
    mir = json.load(open(P.mirror, encoding="utf-8"))
    check("save：正本和镜像都写了，两边结构逐项相等（镜像是旧格式，没有认人编号）", T.strict_equal(can, led) and T.strict_equal(mir, led) and "who_id" not in open(P.mirror, encoding="utf-8").read(), T.first_diff(led, mir))
    check("……镜像字节就是 json.dumps(indent=1)（旧代码、沙盒、tools 里的脚本读到的和以前一样）", open(P.mirror, encoding="utf-8").read() == jdump(led))
    check("……正本里「小甲」是别名 → who_id p-0002", [r for r in T.read_rows(P.vault)[1] if r["id"] == "L20261020-04"][0]["who_id"] == "p-0002")
    check("……正本 _meta 的 _writer 变成 ledger.save", T.read_meta(P.canon)["_writer"] == "ledger.save")
    ids_before = [x["id"] for x in L.load()["items"]]
    # 以前一样的接口：调用方对 load 出来的东西做的事，两种存储下结果一样
    a = L.add_tasks(copy.deepcopy(L.load()), [{"text": "新交代一件事", "who": "本人", "day": "2026-10-20"}])[0] if hasattr(L, "add_tasks") else None
    check("L.add_tasks 之类的纯函数照常用（load 出来的结构没变）", a is None or len(a["items"]) == len(ids_before) + 1, (len(a["items"]) if a else None))
    check("web_tags_path 还在旧路径的目录下（网页标签记录不跟着搬）", L.web_tags_path() == os.path.join(P.und, "_feedback", "tags.jsonl"))
    with L.file_lock():
        pass
    check("锁文件在旧路径旁边（正本搬进仓库以后还是它）", os.path.exists(P.mirror + ".lock"))

# ---------------------------------------------------------------- 三、读不出来
print("\n== 三、读不出来")
with Prod("bad") as P:
    legacy = ledger()
    legacy["updated"] = "2026-10-20T10:00:00"
    open(P.mirror, "w", encoding="utf-8").write(jdump(legacy))
    os.makedirs(os.path.dirname(P.canon))
    for label, content in (("坏行", T.render(legacy, writer="t").replace('"id": "L20261020-02"', '"id": "L20261020-02" 坏')),
                           ("合并冲突标记", "<<<<<<< HEAD\n" + T.render(legacy, writer="t") + "=======\n>>>>>>> origin/main\n"),
                           ("缺条目 id 的行", T.render(legacy, writer="t") + '{"text": "没有 id"}\n')):
        open(P.canon, "w", encoding="utf-8").write(content)
        d, err = capture_err(L.load)
        check(f"正本有{label}：退到旧路径的镜像读（3 条都在），并在标准错误里吭声", T.strict_equal(d, legacy) and "暂用旧路径的镜像" in err, err[:200])
    L.save(d)
    check("……下一次 save 把正本重写好了", len(T.read_ledger(P.canon)["items"]) == 3)
    open(P.canon, "w", encoding="utf-8").write("{坏的\n")
    os.unlink(P.mirror)
    try:
        L.load()
        raised = False
    except T.TodosError as e:
        raised = "镜像" in str(e)
    check("正本坏、镜像也没有：抛 TodosError（不给空账本——空账本一保存真账本就没了）", raised)
    open(P.canon, "wb").write(b"\xff\xfe\x00bad")
    open(P.mirror, "w", encoding="utf-8").write(jdump(legacy))
    d, err = capture_err(L.load)
    check("正本不是 UTF-8：同样退到镜像", len(d["items"]) == 3 and "暂用旧路径的镜像" in err, err[:120])
    os.unlink(P.canon)
    check("正本被删（目录在、文件不在）：canonical_active 为假，回到旧路径读", not L.canonical_active() and len(L.load()["items"]) == 3)
    bad = os.path.join(TMP, "c", "z.jsonl")
    os.makedirs(os.path.dirname(bad))
    open(bad, "w", encoding="utf-8").write("{坏的\n")
    check("显式路径的 .jsonl 坏了：和旧 .json 坏了一样当空（不抛）", L.load(bad) == {"version": 1, "items": []})

# ---------------------------------------------------------------- 四、外接盘不在 / 写一半死了
print("\n== 四、外接盘不在 / 写一半死了")
with Prod("nodisk") as P:
    legacy = ledger()
    os.makedirs(os.path.dirname(P.canon))
    T.write_text_atomic(P.canon, T.render(legacy, writer="migrate_ledger"))
    import shutil
    shutil.rmtree(P.disk)                                   # 盘拔了
    d = L.load()
    check("外接盘不在：load 读正本照常", len(d["items"]) == 3)
    d["items"].append(item(7))
    (_r, err) = capture_err(lambda: L.save(d))
    check("……save 照常写正本，镜像跳过、不建目录、不吭声", len(T.read_ledger(P.canon)["items"]) == 4 and not os.path.exists(P.disk) and err == "", err)
    with L.file_lock():
        locked = True
    check("……file_lock 退到临时目录的锁，不报错、不建盘上的目录", locked and not os.path.exists(P.disk))
    d["items"].append(item(8))
    os.makedirs(P.und)
    L.save(d)
    check("……盘回来（目录有了）以后的下一次 save 把镜像补上", len(json.load(open(P.mirror, encoding="utf-8"))["items"]) == 5)

with Prod("crash") as P:
    os.makedirs(os.path.dirname(P.canon))
    legacy = ledger()
    T.write_text_atomic(P.canon, T.render(legacy, writer="migrate_ledger"))
    before = open(P.canon, "rb").read()
    d = L.load()
    d["items"].append(item(9))
    real = os.replace

    def boom(a, b):
        raise OSError("模拟：改名之前断电")
    os.replace = boom
    try:
        L.save(d)
        died = False
    except OSError:
        died = True
    finally:
        os.replace = real
    check("写到一半死了（改名之前出错）：save 抛错、正本字节没变、目录里没有 .tmp 残留", died and open(P.canon, "rb").read() == before and not [f for f in os.listdir(os.path.dirname(P.canon)) if f.endswith(".tmp")], os.listdir(os.path.dirname(P.canon)))
    check("……旧路径镜像也没被写（正本没成功就不写镜像）", not os.path.exists(P.mirror))

# ---------------------------------------------------------------- 五、旧路径比正本新
print("\n== 五、旧路径比正本新")
with Prod("drift") as P:
    os.makedirs(os.path.dirname(P.canon))
    base = dict(ledger(), updated="2026-10-20T10:00:00")
    T.write_text_atomic(P.canon, T.render(base, writer="migrate_ledger"))
    open(P.mirror, "w", encoding="utf-8").write(jdump(base))
    check("镜像和正本一致：drift 为空", L.drift() is None)
    stray = dict(base, updated="2026-10-20T11:00:00", items=base["items"] + [item(5)])
    open(P.mirror, "w", encoding="utf-8").write(jdump(stray))
    check("旧路径的 updated 比正本新（旧进程直接写了旧路径）：drift 说明", "比仓库正本" in (L.drift() or ""), L.drift())
    d = L.load()
    (_r, err) = capture_err(lambda: L.save(d))
    baks = [f for f in os.listdir(P.und) if ".drift-" in f]
    check("……save 吭声，并在覆盖镜像之前留了备份（里面有旁路写进去的第 5 条）", "比仓库正本" in err and len(baks) == 1 and "L20261020-05" in open(os.path.join(P.und, baks[0]), encoding="utf-8").read(), (err[:120], baks))
    check("……覆盖之后镜像和正本一致", L.drift() is None and T.strict_equal(json.load(open(P.mirror, encoding="utf-8")), L.load()))

# ---------------------------------------------------------------- 六、认人编号 / 敏感样式
print("\n== 六、认人编号 / 敏感样式")
setenv(SKEL_LEDGER=os.path.join(TMP, "d", "ids.jsonl"))
led = {"version": 1, "items": [item(1, who="本人"), item(2, who="小甲"), item(3, who="AI"), item(4, who="丁某", owner="甲乙"), item(5, who="甲乙/商家"), item(6, who="甲乙（大概）"), item(7, who="")]}
L.save(led)
rows = [json.loads(x) for x in open(os.environ["SKEL_LEDGER"], encoding="utf-8").read().strip().split("\n")[1:]]
check("本人→p-0001、别名小甲→p-0002、「AI」→空（就算丁某的微信昵称叫 AI）、丁某→p-0009、owner 甲乙→p-0002",
      [r["who_id"] for r in rows[:4]] == ["p-0001", "p-0002", "", "p-0009"] and rows[3]["owner_id"] == "p-0002", [(r["who"], r["who_id"]) for r in rows])
check("带斜杠、带括号、空的 who：不猜，留空", [r["who_id"] for r in rows[4:]] == ["", "", ""], [r["who_id"] for r in rows])
os.environ["SKEL_REGISTRY"] = "off"
d = L.load()
d["items"].append(item(8, who="甲乙"))
L.save(d)
rows = [json.loads(x) for x in open(os.environ["SKEL_LEDGER"], encoding="utf-8").read().strip().split("\n")[1:]]
check("名册读不出（off）：已有条目的编号沿用，新条目留空，不把已有的清掉", [r["who_id"] for r in rows[:4]] == ["p-0001", "p-0002", "", "p-0009"] and rows[-1]["who_id"] == "", [r["who_id"] for r in rows])
d["items"][1]["who"] = "别的名字"
L.save(d)
rows = [json.loads(x) for x in open(os.environ["SKEL_LEDGER"], encoding="utf-8").read().strip().split("\n")[1:]]
check("……who 改了名字、名册又读不出：不沿用旧编号（名字对不上了）", rows[1]["who_id"] == "", rows[1])
os.environ["SKEL_REGISTRY"] = REG

phone, card = "138" + "1234" + "5678", "6222" + "0212" + "3456" + "7890" + "123"
idno = "510101" + "19900101" + "123" + "4"
d = {"version": 1, "items": [item(1, text=f"打 {phone} 联系，邮箱 who@example.com"), item(2, text="没事"), item(3, text=f"卡 {card}"), item(4, text=f"身份证 {idno}")]}
(_r, err) = capture_err(lambda: L.save(d))
check("条目里有银行卡号 / 身份证号样式：照写（不改内容），标准错误里只说条目和字段、不带值", "L20261020-03" in err and "L20261020-04" in err and "银行卡号" in err and "身份证号" in err and card not in err and idno not in err and "L20261020-02" not in err, err)
check("条目里的手机号、邮箱不算敏感（本人 2026-10-21）：不吭声，也不带出号码", "L20261020-01" not in err and phone not in err and "who@example.com" not in err, err)
(_r, err2) = capture_err(lambda: L.save(d))
check("……同一处同一进程里不重复吭声", err2 == "", err2)
check("message id 这类 13 位数字、om_ 开头的串不算", not T.scan_sensitive([item(1, source="web-1792392495459", history=[{"id": "om_x100b5bbbbbbbbbbbbbbbbbbbbbbbbb"}])]))

noid = {"version": 1, "items": [item(1), {"text": "没有 id 的一条", "who": "本人"}]}
before_raw = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
try:
    L.save(noid)
    refused = False
except T.TodosError as e:
    refused = "第 1 条没有 id" in str(e)
check("有条目没有 id：写之前就拦住（TodosError），正本原样不动——不把正本写成下次读不回来的样子", refused and open(os.environ["SKEL_LEDGER"], encoding="utf-8").read() == before_raw)

u = {"version": 1, "items": [item(1, text="含\u2028和\x85和\u2029的一条"), item(2)]}
L.save(u)
raw = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
check("U+2028 / U+2029 / U+0085 写成转义：splitlines 不会把一条切成两半；读回来逐项相等", len(raw.splitlines()) == 3 and T.strict_equal(L.load(), u) and "\u2028" not in raw and "\u2029" not in raw and "\x85" not in raw and "\\u2028" in raw, len(raw.splitlines()))

# ---------------------------------------------------------------- 七、锁
print("\n== 七、锁")
lockp = os.path.join(TMP, "e", "lock.json")
os.makedirs(os.path.dirname(lockp))
child = r"""
import os, sys, time
sys.path.insert(0, %r)
os.environ.setdefault("PHONE_ID", "main")
from skel import ledger as L
t = time.time()
with L.file_lock(%r):
    print("%%.2f" %% (time.time() - t), flush=True)
""" % (SCRIPTS, lockp)
with L.file_lock(lockp):
    p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE, text=True, env=dict(os.environ))
    time.sleep(1.0)
    still = p.poll() is None
out = p.communicate(timeout=20)[0].strip()
check("同一把锁：另一个进程在我持有时拿不到，放了才拿到（等了 ≥ 0.8 秒）", still and out and float(out) >= 0.8, (still, out))
blocker = os.path.join(TMP, "e", "是个文件")
open(blocker, "w").write("x")
try:
    with L.file_lock(os.path.join(blocker, "x.json")):
        pass
    raised = False
except OSError:
    raised = True
check("账本目录建不了（它的上级是个文件，不是外接盘没插）：照旧抛 OSError，不悄悄换锁", raised)

# ---------------------------------------------------------------- 八、评审补的
print("\n== 八、评审补的")
with Prod("trunc") as P:
    base = dict(ledger(), updated="2026-10-20T10:00:00")
    open(P.mirror, "w", encoding="utf-8").write(jdump(base))
    os.makedirs(os.path.dirname(P.canon))
    good = T.render(base, writer="ledger.save")
    for label, content in (("0 字节", ""), ("只有空白", "\n\n"), ("只剩 _meta 一行（头信息说有 3 条）", good.split("\n")[0] + "\n"), ("截掉最后一条", "\n".join(good.split("\n")[:-2]) + "\n"),
                           ("重复行（union 合并造出来的）", good + good.split("\n")[1] + "\n")):
        open(P.mirror, "w", encoding="utf-8").write(jdump(base))          # 上一轮 save 改过镜像的 updated，每轮重来
        open(P.canon, "w", encoding="utf-8").write(content)
        d, err = capture_err(L.load)
        check(f"正本{label}：不当成合法的短账本，退到镜像（3 条都在）并吭声", T.strict_equal(d, base) and "暂用旧路径的镜像" in err, (len(d["items"]), err[:160]))
        (_r, _e) = capture_err(lambda: L.save(d))
        check(f"……save 之后正本补齐了（3 条），镜像没被清空", len(T.read_ledger(P.canon)["items"]) == 3 and len(json.load(open(P.mirror, encoding="utf-8"))["items"]) == 3)
    open(P.canon, "w", encoding="utf-8").write(T.render({"version": 1, "items": [], "updated": "2026-10-20T10:00:00"}, writer="ledger.save"))
    check("正本是条数 0 的正经空账本（_count: 0、只有 _meta）：就是空账本，不退镜像（没人动过的真空账本）", T.read_ledger(P.canon)["items"] == [] and L.load(P.canon)["items"] == [])

with Prod("newer") as P:
    base = dict(ledger(), updated="2026-10-20T10:00:00")
    os.makedirs(os.path.dirname(P.canon))
    T.write_text_atomic(P.canon, T.render(base, writer="migrate_ledger"))
    stray = dict(base, updated="2026-10-20T11:00:00", items=base["items"] + [item(5)])
    open(P.mirror, "w", encoding="utf-8").write(jdump(stray))
    d, err = capture_err(L.load)
    check("旧路径的 updated 比正本新：load 读新的那份（4 条，不丢旁路写进来的第 5 条）并吭声", T.strict_equal(d, stray) and "比仓库正本" in err and "补齐" in err, (len(d["items"]), err[:160]))
    (_r, _e) = capture_err(lambda: L.save(d))
    check("……save 之后正本补齐了（4 条），镜像也在", len(T.read_ledger(P.canon)["items"]) == 4 and len(json.load(open(P.mirror, encoding="utf-8"))["items"]) == 4)
    d2, err2 = capture_err(L.load)
    check("……补齐之后再 load：两份一样，不再吭声", len(d2["items"]) == 4 and not err2, err2[:120])
    # 正本新、镜像旧（上次写镜像没成功）：读正本
    open(P.mirror, "w", encoding="utf-8").write(jdump(base))
    d3, err3 = capture_err(L.load)
    check("镜像比正本旧（上次镜像没写成）：读正本，不吭声", len(d3["items"]) == 4 and not err3, err3[:120])

with Prod("tfile") as P:
    # SKEL_TODOS_FILE 单独设着、理解目录还是「正式」的那份：不读不写真镜像
    real = dict(ledger(), updated="2026-10-20T10:00:00")
    open(P.mirror, "w", encoding="utf-8").write(jdump(real))
    mirror_bytes = open(P.mirror, "rb").read()
    tf = os.path.join(TMP, "tf", "test.jsonl")
    os.makedirs(os.path.dirname(tf))
    setenv(SKEL_TODOS_FILE=tf)
    check("SKEL_TODOS_FILE 单独设着：正本还不存在时 load 给空账本，不去读真镜像", L.canonical_active() and L.load() == {"version": 1, "items": []}, L.load())
    fake = {"version": 1, "items": [item(7)], "updated": "2026-10-21T00:00:00"}
    L.save(fake)
    check("……save 只写 SKEL_TODOS_FILE，真镜像一字节没动", T.read_ledger(tf)["items"][0]["id"] == "L20261020-07" and open(P.mirror, "rb").read() == mirror_bytes)
    check("……再 load 读的是它自己，不被真镜像顶掉", [x["id"] for x in L.load()["items"]] == ["L20261020-07"])
    open(tf, "w", encoding="utf-8").write("{坏的\n")
    try:
        L.load()
        raised = False
    except T.TodosError:
        raised = True
    check("……它坏了也不退到真镜像：抛 TodosError", raised)
    # 同时换了理解目录（隔离）：镜像是隔离拷贝里的那份，照常
    iso = os.path.join(TMP, "tf", "iso")
    os.makedirs(os.path.join(iso, "理解"))
    setenv(SKEL_TODOS_FILE=tf, SKEL_UNDERSTAND_ROOT=os.path.join(iso, "理解"))
    L.save(fake)
    check("SKEL_TODOS_FILE + 隔离的理解目录：镜像写进隔离拷贝里", os.path.exists(os.path.join(iso, "理解", "_ledger.json")) and open(P.mirror, "rb").read() == mirror_bytes)

with Prod("explicit") as P:
    base = dict(ledger(), updated="2026-10-20T10:00:00")
    os.makedirs(os.path.dirname(P.canon))
    T.write_text_atomic(P.canon, T.render(base, writer="migrate_ledger"))
    open(P.mirror, "w", encoding="utf-8").write(jdump(base))
    led = L.load()
    led["items"][0]["status"] = "done"
    L.save(led, L.store_path())
    check("显式传的路径正好是 store_path()：按没传算，正本和镜像都写", T.read_ledger(P.canon)["items"][0]["status"] == "done" and json.load(open(P.mirror, encoding="utf-8"))["items"][0]["status"] == "done")
    other = os.path.join(TMP, "g", "other.jsonl")
    L.save(led, other)
    check("传别的路径：只写那一个（不写镜像）", os.path.exists(other))
    bad = os.path.join(TMP, "g", "bad.jsonl")
    open(bad, "w", encoding="utf-8").write("{坏的\n")
    d, err = capture_err(lambda: L.load(bad))
    check("显式路径的 .jsonl 读不出：当空账本，但吭一声", d == {"version": 1, "items": []} and "当空账本" in err, err[:120])

# ---------------------------------------------------------------- 九、没配知识库（新用户的缺省）：没有仓库正本，一切走旧路径，和没有这个模块时一样
print("\n== 九、没配知识库")
with Prod("novault") as P:
    T.default_vault = lambda: ""                            # 没配 paths.vault
    check("没配知识库：canonical_path 为空、canonical_active 为假、store_path 就是旧路径", T.canonical_path() is None and not L.canonical_active() and L.store_path() == P.mirror, (T.canonical_path(), L.store_path()))
    led0 = ledger()
    L.save(led0)
    check("……save 写旧路径 json（json.dumps indent=1），不建 data/todos", open(P.mirror, encoding="utf-8").read() == jdump(dict(led0, updated=led0["updated"])) and not os.path.exists(os.path.join(P.vault, "data")))
    check("……load 读回来结构一样", [x["id"] for x in L.load()["items"]] == [x["id"] for x in led0["items"]])
    check("……query 用的 read_rows_ex 安静返回 None（没有「待办账本」一节）", T.read_rows_ex() is None)


print("\n失败 %d 项" % check.failed if check.failed else "\n全部通过")
import shutil as _sh  # noqa: E402
_sh.rmtree(TMP, ignore_errors=True)
sys.exit(1 if check.failed else 0)
