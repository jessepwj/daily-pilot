"""test_writeback：核对 skel/writeback.py（把决定和待办写回人物页、项目页、本人决策账本）。
全部在临时目录里跑：假的时间线（05b_综合.json、_ledger.json、people.json、人名对照.json）、假的 wiki（人物页、项目页、决策账本），
模型（sonnet）换成假函数、不真调；不碰外接盘上的真数据，也不碰知识库里的真页面。
  cd scripts && python3 skel/test_writeback.py      （直接跑，最后一行「全部通过」）

覆盖：同一天连跑两次字节不变｜待办状态变了改原来那行｜一天的决定 3 条变 2 条｜标记外一个字不变和指纹保险｜认人（别名、文件名第一段、不误配、多页）｜
敏感值｜模型给了清单外的人名、词表外的类别、对照表外的项目｜私事不进项目页、块放在页尾事件账本表前面｜wiki_event_index 读得出新写的表和实体｜
月归档（4 个月前的行挪进归档页、指针、月摘要、幂等）｜待办「谁」带不确定括号限定语（阿梅（大概））认人｜dry-run 不写任何页和 state｜归属缓存｜失败降级｜换行符混用不碰｜时间解析。
person_facts（2026-10-22 加，默认关）：F 行写入和重跑替换｜少了删旧行｜quote 找不到、人名对不上、类别不合格、重复、超 4 条被丢｜开关关时和改前逐字节一样（金标准哈希是用改前的 writeback.py 在同一套假世界上跑出来的）｜
日页「## 人」下的人物页链接块只改块内｜日页没有「## 人」不写｜「现在」块的近况｜模型调用失败降级补写｜dry-run。
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import tempfile as _tf
_os.environ["PR__PATHS__STATE_DIR"] = _tf.mkdtemp(prefix="writeback-state-")        # 自带的简单锁放在状态目录里，测试别写到真的那个
import contextlib
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
from tl import core  # noqa: E402
import prconfig  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import writeback as W  # noqa: E402
from skel import features as FEAT  # noqa: E402

TMP = tempfile.mkdtemp(prefix="writeback-test-")
REAL_VAULT = core.VAULT


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:200]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def load_vault_mod(name):
    """作者知识库里的 scripts/<name>.py（wiki_lock、wiki_event_index、wiki_ledger_archive）；没配知识库或库里没有这个脚本返回 None，用到它的测试跳过。"""
    p = os.path.join(REAL_VAULT, "scripts", name + ".py") if REAL_VAULT else ""
    if not p or not os.path.isfile(p):
        return None
    spec = importlib.util.spec_from_file_location("t_" + name, p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 假世界
H = "| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |"
S = "|---|---|---|---|---|---|---|"

PAGE_HEQI = f"""---
type: person
title: "青禾老陈人物与资料整理"
updated: 2026-10-17
---

# 青禾老陈人物与资料整理

## 2026-09-27 AI 线路线讨论中的主张

**主张做线下**
- 线上做全国 IP 要做到很大。

<!-- auto-wechat-2026-07-01--start -->
## 2026-07-01 增量

### 主档
- 本轮窗口内继续出现本人消息。

### 事件账本
<!-- event-ledger:v1 -->
{H}
{S}
| 2026-07-02 00:41 | 青禾老陈 | 继续修复 codex 变更内容 | 状态 | `.raw/x.json` | 无明确下一步 | 修复 |

### 时间线
- 2026-07-02 00:41：继续修复。

<!-- auto-wechat-2026-07-01--end -->

## 2026-09-04 郫县培训到场

- 双方确认次日培训。
- 回源：`.raw/y.json`。
"""

PAGE_XUYI = f"""---
type: person
title: "吴洋（名校硕士创业）人物与资料整理"
---

# 吴洋（名校硕士创业）人物与资料整理

## 稳定主题

聊 AI 技术。

## 事件账本

<!-- event-ledger:v1 -->
{H}
{S}
| 2026-10-10 | 吴洋 | 约好聊 skills | 承诺 | `.raw/z.json` | 无明确下一步 | 约聊 |
"""

PAGE_LAIXIN = f"""# 赵工人物与资料整理

## 人物与关系说明

赵工是表妹。

<!-- wechat-formal-20261014-2025-mid-15 -->
## 2026-09-28 至 2026-10-14 正式补偿事实

- 10月14日代买 Mac mini。

<!-- wechat-formal-tail-20261014-o30 -->
## 2026年9月28日至10月14日正式事实

10月14日用户明确模型分工。

<!-- event-ledger:v1 -->
{H}
{S}
| 2026-10-14 16:10 | 林知 / 赵工 | 用户要求用 gpt | 决策 | `.raw/w.json` | 已定 | 用 gpt |

参见 [[赵工微信事件账本]]。
<!-- /wechat-formal-tail-20261014-o30 -->
"""

PAGE_SIMPLE = """# {name}人物与资料整理

只有一段说明，没有任何二级标题。
"""

PAGE_DECISIONS = f"""---
type: event-ledger
title: "用户本人决策与偏好账本"
updated: 2026-10-15
---

# 用户本人决策与偏好账本

定位：本页只收用户本人的话语。

## 事件账本

<!-- event-ledger:v1 -->
{H}
{S}
| 2026-10-15 09:59 | 我 | 要求头衔简单 | 偏好 | Codex 会话 abc | 已写入用户画像 | 简短头衔 |
| 2026-10-14 19:54 | 我 | 授权按月购买一台服务器 | 付款 | turns.jsonl | 仅记录授权 | 新服务器 |
| 2026-10-13 08:16 | 我 | 决定微信不直接迁移 | 决策 | turns2.jsonl | 保留数据源 | 微信桥接 |

## 其他说明

<!-- event-ledger:v1 -->
{H}
{S}
| 2026-06-01 | 我 | 第二张表的行 | 其他 | x | y | z |
"""

PAGE_PROJ_PLAIN = """# {title}

## 目的

项目说明。

- 2026-10-02｜某条旧记录。
"""

PAGE_PROJ_TAIL_LEDGER = f"""# 产品甲 值班工作区

## 目的

值班。

## 事件账本

<!-- event-ledger:v1 -->
{H}
{S}
| 2026-10-13 08:33 | 助手 | 续期心跳 | 部署 | x | y | z |
"""

PROJECTS = [
    {"key": "内容项目", "title": "内容项目", "page": "wiki/projects/内容项目/内容项目工作区.md", "about": "抖音、视频号、小红书的口播内容、剪辑、发布、评论互动"},
    {"key": "产品甲 值班", "title": "产品甲 值班", "page": "wiki/projects/产品甲 值班/产品甲 值班工作区.md", "about": "ChatMath / ChatSRM 产品线上运维、模型和中转站切换"},
    {"key": "个人成长", "title": "个人成长", "page": "wiki/projects/human-3-workspace/个人成长工作台.md", "about": "本人作息、运动、效率和成长"},
    {"key": "AI 线下培训", "title": "AI 线下培训", "page": "wiki/projects/AI 线下培训项目.md", "about": "和老陈一起做的 AI 培训课、报名、学员、报价"},
    {"key": "个人记录与手机", "title": "个人记录与手机", "page": "wiki/projects/手机工具/手机工具 工作区.md", "about": "个人记录整理系统本身"},
]

CARDS = [
    {"name": "林知", "role": "本人", "aliases": ["本人", "林知"]},
    {"name": "老陈", "aliases": ["明哥", "周总"], "wechat": ["老陈", "青禾老陈"],
     "wiki": ["wiki/people/老陈人物候选记录.md", "wiki/people/老陈微信事件账本.md", "wiki/people/青禾老陈人物与资料整理.md", "wiki/people/青禾老陈微信事件账本.md"]},
    {"name": "王姐", "aliases": ["玲玲"], "wechat": ["玲玲玲玲玲玲玲"], "wiki": ["wiki/people/王姐人物候选记录.md"]},
    {"name": "赵工", "aliases": ["表妹"], "wechat": ["赵工"], "wiki": ["wiki/people/赵工人物与资料整理.md"]},
    {"name": "吴洋", "aliases": ["吴洋（名校硕士创业）"], "wechat": ["吴洋"], "wiki": ["wiki/people/吴洋（名校硕士创业）人物与资料整理.md", "wiki/people/吴洋微信事件账本.md"]},
    {"name": "老刘", "wiki": ["wiki/people/老刘-新都私域群人物与资料整理.md", "wiki/people/老刘-另一个人物与资料整理.md"]},
    {"name": "任勇", "aliases": ["阮勇"]},
]

WECHAT = {
    "w1": {"name": "方来", "remark": "", "nick": "方来", "type": "private"},
    "w2": {"name": "小吴", "remark": "", "nick": "小吴", "type": "private"},
    "w3": {"name": "codex线下实战作室", "remark": "", "nick": "", "type": "group"},
    "w4": {"name": "SF小周-抖音", "remark": "小周", "nick": "SF小周", "type": "private"},
}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def put(path, obj):
    core.save_json(path, obj, indent=1)


def dec(text, time="10:30", w="", show=True, status="定了", quote="", thread="T1", src="录音"):
    return {"text": text, "time": time, "with": w, "src": src, "quote": quote, "status": status, "thread": thread, "ids": [], "show": show, "fold_reason": ""}


def todo(text, src="", quote="", ledger_id="", who="本人"):
    return {"text": text, "who": who, "when": "", "kind": "待办", "src": src, "quote": quote, "ledger_id": ledger_id, "status": "未办",
            "thread": "T1", "ids": [], "show": True, "fold_reason": ""}


class World:
    """一套临时的时间线 + 知识库。每个测试各建一套，互不影响。"""

    def __init__(self, name):
        self.dir = os.path.join(TMP, name)
        self.tl = os.path.join(self.dir, "tl")
        self.und = os.path.join(self.tl, "理解")
        self.vault = os.path.join(self.dir, "vault")
        self.calls = []
        self.attr_rules = []
        self.fail_calls = 0
        self.fact_prompts = []          # person_facts：收到的「人物近况」提示词
        self.fact_out = {}              # 日期 → 假模型给的 facts 列表（没给的日期回空数组）；值是函数时调用它（拿到提示词）
        self.fact_fail = 0              # 前几次近况调用返回失败
        self.fact_raw = None            # 不为 None 时近况调用直接回这段文字（测不合法的 JSON）
        self.build_wiki()
        self.build_tl()
        self.activate()

    def activate(self):
        core.TL_ROOT = self.tl
        os.environ["SKEL_UNDERSTAND_ROOT"] = self.und
        os.environ["SKEL_LEDGER"] = os.path.join(self.und, "_ledger.json")
        os.environ["SKEL_WB_VAULT"] = self.vault
        os.environ["SKEL_WB_WECHAT_NAMES"] = os.path.join(self.dir, "人名对照.json")
        os.environ["SKEL_WB_MAP"] = os.path.join(self.dir, "writeback_map.json")

    def build_wiki(self):
        P = os.path.join(self.vault, "wiki", "people")
        write(os.path.join(P, "青禾老陈人物与资料整理.md"), PAGE_HEQI)
        write(os.path.join(P, "吴洋（名校硕士创业）人物与资料整理.md"), PAGE_XUYI)
        write(os.path.join(P, "赵工人物与资料整理.md"), PAGE_LAIXIN)
        write(os.path.join(P, "方来人物与资料整理.md"), PAGE_SIMPLE.format(name="方来"))
        write(os.path.join(P, "卢祥人物与资料整理.md"), PAGE_SIMPLE.format(name="卢祥"))
        write(os.path.join(P, "老刘-新都私域群人物与资料整理.md"), PAGE_SIMPLE.format(name="老刘-新都私域群"))
        write(os.path.join(P, "老刘-另一个人物与资料整理.md"), PAGE_SIMPLE.format(name="老刘-另一个"))
        write(os.path.join(P, "老陈助手人物与资料整理.md"), PAGE_SIMPLE.format(name="老陈助手"))
        write(os.path.join(P, "任勇-国企cto人物与资料整理.md"), PAGE_SIMPLE.format(name="任勇-国企cto"))
        for n in ("老陈微信事件账本", "青禾老陈微信事件账本", "青禾老陈微信时间线", "老陈微信时间线", "老陈人物候选记录", "王姐人物候选记录", "吴洋微信事件账本"):
            write(os.path.join(P, n + ".md"), f"# {n}\n")
        write(os.path.join(P, "用户本人决策与偏好账本.md"), PAGE_DECISIONS)
        for p in PROJECTS:
            body = PAGE_PROJ_TAIL_LEDGER if p["key"] == "产品甲 值班" else PAGE_PROJ_PLAIN.format(title=p["title"])
            write(os.path.join(self.vault, p["page"]), body)

    def build_tl(self):
        put(os.path.join(self.tl, "people.json"), {"说明": "x", "people": CARDS})
        put(os.path.join(self.dir, "人名对照.json"), WECHAT)
        put(os.path.join(self.dir, "writeback_map.json"), PROJECTS)
        self.set_days()
        self.set_ledger([])

    def set_days(self):
        # 10-14：旧格式发布（没有 format），05b 有
        self.put_day("2026-10-14", [
            dec("周日活动不做，培训取消", "11:32", "老陈", quote="那就确定不做", thread="T2"),
            dec("已付费的两人退钱", "11:33", "老陈", quote="钱可以退了", thread="T2"),
            dec("老板型客户免费咨询", "11:40", "老陈", show=False),
            dec("这条还没定", "12:00", "老陈", status="倾向"),
        ], todos=[todo("通知两人退钱", src="B04 11:37:00；B12 18:36", quote="钱可以退了", ledger_id="L20261014-01")])
        self.put_day("2026-10-15", [dec("ChatMath 改用 GPT", "16:10", "卢祥", quote="用gpt不要用claude"), dec("王姐留饭", "17:31", "王姐"),
                                    dec("转款给赵工，用教育认证代买 Mac mini", "19:36", "赵工", quote="可以")])
        self.put_day("2026-10-16", [
            dec("新中转站先用 2 天，10-18 凌晨切回旧站", "14:12", "电脑 AI", quote="大概2天，18号的凌晨5点切换回之前的那个Claude站点"),
            dec("账号先不定，打包发给老陈听看法", "08:30", "老陈", quote="账号这个东西，嗯，我再思考一下"),
            dec("给吴洋的 key 是 sk-\x61bcdefghijklmnopqrstuvwxyz123456，验证码 482913", "11:28", "吴洋"),
        ], todos=[todo("和任勇聊报价", src="微信 14:21", quote="先聊了再定报价模板", ledger_id="L20261016-02"),
                  todo("把钱转给吴洋", src="微信吴洋 17:16、17:30", quote="我把钱转给他")])
        # 10-17：只有中午版
        os.makedirs(os.path.join(self.und, "2026-10-17"), exist_ok=True)
        put(os.path.join(self.und, "2026-10-17", "05b_综合.json"), {"decisions": [dec("中午的决定")], "todos": [], "threads": [], "_meta": {"mode": "noon", "cutoff": "13:00"}})
        put(os.path.join(self.und, "2026-10-17", "07_published_noon.json"), {"day": "2026-10-17", "mode": "noon"})
        # 10-13：没有 05b
        os.makedirs(os.path.join(self.und, "2026-10-13"), exist_ok=True)
        put(os.path.join(self.und, "2026-10-13", "07_published_night.json"), {"day": "2026-10-13", "mode": "night"})

    def put_day(self, day, decisions, todos=(), mode="night"):
        d = os.path.join(self.und, day)
        put(os.path.join(d, "05b_综合.json"), {"headline": "", "threads": [{"id": "T1", "title": "主线一"}, {"id": "T2", "title": "培训取消退款转介", "result": "取消并退钱"}],
                                              "decisions": decisions, "todos": list(todos), "questions": [], "ledger": [], "people": [], "misc": [],
                                              "_meta": {"mode": mode, "cutoff": None}})
        put(os.path.join(d, "07_published_night.json"), {"day": day, "mode": "night", "dry_run": False})

    def set_ledger(self, items):
        put(os.path.join(self.und, "_ledger.json"), {"version": 1, "items": items})

    # ---- 假模型
    def ask(self, prompt, cwd):
        if FACT_MARK in prompt:
            return self.ask_facts_fake(prompt)
        self.calls.append(prompt)
        if self.fail_calls > 0:
            self.fail_calls -= 1
            return {"ok": False, "error": "假的失败", "result": "", "cost": 0}
        sec = prompt.split("===== 要归属的条目 =====")[-1]
        out = []
        for m in re.finditer(r"\[([DL]\d{8}-\d+)\] 类型：([^\n]*)\n正文：([^\n]*)", sec):
            iid, head, text = m.group(1), m.group(2), m.group(3)
            wm = re.search(r"涉及（群名、对象，原文）：([^｜]*)", head)
            out.append(self.attr_for(iid, text + " " + (wm.group(1) if wm else "")))
        return {"ok": True, "result": json.dumps({"items": out}, ensure_ascii=False), "cost": 0.01}

    def ask_facts_fake(self, prompt):
        self.fact_prompts.append(prompt)
        if self.fact_fail > 0:
            self.fact_fail -= 1
            return {"ok": False, "error": "假的失败", "result": "", "cost": 0}
        if self.fact_raw is not None:
            return {"ok": True, "result": self.fact_raw, "cost": 0.02}
        day = re.search(r"===== (\d{4}-\d{2}-\d{2}) 的材料 =====", prompt).group(1)
        out = self.fact_out.get(day, [])
        out = out(prompt) if callable(out) else out
        return {"ok": True, "result": json.dumps({"facts": out}, ensure_ascii=False), "cost": 0.02}

    def attr_for(self, iid, text):
        a = {"id": iid, "persons": [], "project": None, "category": "决策" if iid.startswith("D") else "承诺", "subject": "我", "aliases": ["换个说法"], "private": False}
        for kw, persons in (("老陈", ["老陈"]), ("退钱", ["老陈"]), ("吴洋", ["吴洋"]), ("王姐", ["王姐"]), ("卢祥", ["卢祥"]), ("GPT", ["卢祥"]), ("任勇", ["任勇"]),
                            ("老刘", ["老刘"]), ("方来", ["方来"]), ("小吴", ["小吴"]), ("赵工", ["赵工"])):
            if kw in text:
                a["persons"] = persons
        if "中转站" in text or "GPT" in text:
            a["project"] = "产品甲 值班"
        if "培训" in text or "退钱" in text:
            a["project"] = "AI 线下培训"
        if "留饭" in text:
            a["private"] = True
            a["project"] = "个人成长"
        for fn in self.attr_rules:
            r = fn(iid, text, a)
            if r:
                a.update(r)
        return a

    def run(self, days, **kw):
        ds = []
        for d in days:
            ds += W.parse_days(d)
        kw.setdefault("today", "2026-10-17")
        kw.setdefault("ask", self.ask)
        kw.setdefault("sleep", lambda s: None)
        return W.run(ds, **kw)

    def read(self, rel):
        return open(os.path.join(self.vault, rel), encoding="utf-8", newline="").read()

    def snapshot(self):
        out = {}
        for root, _d, files in os.walk(os.path.join(self.vault, "wiki")):
            for f in files:
                p = os.path.join(root, f)
                out[os.path.relpath(p, self.vault).replace(os.sep, "/")] = open(p, "rb").read()
        return out


def lt(w, item_id, **kw):
    d = {"id": item_id, "text": "x", "who": "本人", "since": "2026-10-16", "status": "open", "thread": "t", "last_reported": "2026-10-16 night", "last_checked": "", "history": []}
    d.update(kw)
    return d


FACT_MARK = "【这一步：挑出别人的近况"
HEQI = "wiki/people/青禾老陈人物与资料整理.md"
XUYI = "wiki/people/吴洋（名校硕士创业）人物与资料整理.md"
LAIXIN = "wiki/people/赵工人物与资料整理.md"
ZHANGLAI = "wiki/people/方来人物与资料整理.md"
CUIXIANG = "wiki/people/卢祥人物与资料整理.md"
DECP = "wiki/people/用户本人决策与偏好账本.md"
PROJ_CS = "wiki/projects/产品甲 值班/产品甲 值班工作区.md"
PROJ_TRAIN = "wiki/projects/AI 线下培训项目.md"
PROJ_HUMAN = "wiki/projects/human-3-workspace/个人成长工作台.md"


def rows_of(text, rid):
    return [l for l in text.split("\n") if l.startswith("|") and f"<!--pr:{rid}-->" in l]


def all_pr_rows(text):
    return [l for l in text.split("\n") if l.startswith("|") and "<!--pr:" in l]


# ---------------------------------------------------------------- 1 同一天连跑两次，字节不变
def test_web_todo_row_identity():
    items, rows = [], []
    for _ in range(3):
        rid = L.web_new_id(items, "2026-01-01 11:22:33")
        items.append({"id": rid})
        row = f"| 2026-01-01 | A | task | 状态 | test | 未办<!--pr:{rid}--> | |"
        check("网页编号能按原样读回", W.row_id(row) == rid, rid)
        for _ in range(10):
            W.upsert_row(rows, rid, row, False, lambda _: False, [], [])
        check("同秒新建不合并，重跑不重复", len(rows) == len(items), rid)
        W.upsert_row(rows, rid, row.replace("未办", "已办"), True, lambda _: False, [], [])
        check("状态变化只替换原行", len(rows) == len(items) and all("已办" in x for x in rows), rid)
    check("不认残缺的网页编号", not W.row_id("<!--pr:LW20260101-11-->"))
    prior = rows[0]
    rows.extend([prior] * 9)
    problems = []
    W.upsert_row(rows, W.row_id(prior), prior, True, lambda _: False, [], problems)
    check("同一条历史副本收拢，其他同秒编号原样保留", len(rows) == 3 and rows.count(prior) == 1 and len(problems) == 9)


def test_idempotent():
    w = World("idem")
    w.set_ledger([lt(w, "L20261016-02", text="和任勇聊报价，再定报价模板", who="本人", remind_on="2026-10-19")])
    r1 = w.run(["2026-10-16"])
    check("第一次：处理了 10-16", r1["ok"] and r1["days_ok"] == ["2026-10-16"], r1.get("error"))
    snap1 = w.snapshot()
    st1 = open(W.state_path(), "rb").read()
    n1 = len(w.calls)
    r2 = w.run(["2026-10-16"])
    snap2 = w.snapshot()
    check("连跑两次：wiki 所有页字节完全一样", snap1 == snap2)
    check("连跑两次：归属有缓存，第二次不再问模型", n1 >= 1 and len(w.calls) == n1, f"{n1}→{len(w.calls)}")
    changed = [p for p in r2["pages"] if p["changed"]]
    check("第二次没有页被改", not changed, [p["rel"] for p in changed])
    for rel in (HEQI, XUYI, DECP):
        ids = [re.search(r"<!--pr:([DL]\d{8}-\d+)-->", l).group(1) for l in all_pr_rows(w.read(rel))]
        check(f"{os.path.basename(rel)} 里没有重复编号", len(ids) == len(set(ids)), ids)
    st2 = json.load(open(W.state_path()))
    check("state 记了这天写过的编号和归属缓存", st2["days"]["2026-10-16"]["ids"] == ["D20261016-01", "D20261016-02", "D20261016-03"] and len(st2["attr_cache"]) >= 3)
    check("state 第二次只更新时间", json.loads(st1)["records"] == st2["records"])


# ---------------------------------------------------------------- 2 待办 open → done
def test_todo_status_change():
    w = World("todo")
    w.set_ledger([lt(w, "L20261016-02", text="和任勇聊报价，再定报价模板", who="本人", remind_on="2026-10-19"),
                  lt(w, "L20261016-03", text="吴洋的账号转账", who="吴洋", status="waiting")])
    w.attr_rules.append(lambda iid, text, a: {"persons": ["老陈"], "subject": "老陈"} if iid == "L20261016-02" else ({"subject": "吴洋"} if iid == "L20261016-03" else None))
    w.run(["2026-10-16"])
    txt = w.read(HEQI)
    r = rows_of(txt, "L20261016-02")
    check("待办账本写明「谁：本人」的，主体一定是我（模型把主体改成别人也不听）", r and r[0].split(" | ")[1] == "我", r[:1])
    check("待办先写成「未办，10-19 提醒」", len(r) == 1 and "未办，10-19 提醒<!--pr:L20261016-02-->" in r[0], r)
    check("待办时间：账本 since + 配对到的 05b 待办的时刻", r and r[0].startswith("| 2026-10-16 14:21 |"), r[:1])
    check("待办的原话来自配对到的 05b 待办", r and "「先聊了再定报价模板」" in r[0], r[:1])
    check("吴洋那条待办写到吴洋页，主体是吴洋页链接", any("[[吴洋（名校硕士创业）人物与资料整理]]" in l and "在等" in l for l in rows_of(w.read(XUYI), "L20261016-03")))
    n_before = len(all_pr_rows(txt))
    led = L.load()
    for it in led["items"]:
        if it["id"] == "L20261016-02":
            it["status"] = "done"
            it["closed"] = "2026-10-17"
    L.save(led)
    w.run(["2026-10-16"])
    txt2 = w.read(HEQI)
    r2 = rows_of(txt2, "L20261016-02")
    check("账本改成 done 后，原来那行状态变「已办」（办完的不再写提醒日）", len(r2) == 1 and "| 已办<!--pr:L20261016-02--> |" in r2[0] and "未办" not in r2[0], r2)
    check("没有新加行", len(all_pr_rows(txt2)) == n_before)
    check("「现在」块里不再挂着它", "L20261016-02" not in txt2.split("personal-record:now:end")[0].split("personal-record:now:start")[1])
    # owner 变成 AI → 不再符合条件 → 那一行删掉
    led = L.load()
    for it in led["items"]:
        if it["id"] == "L20261016-03":
            it["owner"] = "AI"
    L.save(led)
    w.run(["2026-10-16"])
    check("条目变成 AI 的待办后，我们写过的那一行被删", not rows_of(w.read(XUYI), "L20261016-03"))


# ---------------------------------------------------------------- 3 决定 3 条变 2 条
def test_decisions_shrink():
    w = World("shrink")
    w.run(["2026-10-16"])
    before = w.read(DECP)
    ids3 = [re.search(r"pr:(D\d{8}-\d+)", l).group(1) for l in all_pr_rows(before)]
    check("先写了 3 条决定到决策账本（按时间倒序，新的在上）", ids3 == ["D20261016-01", "D20261016-03", "D20261016-02"], ids3)
    codex_rows = [l for l in before.split("\n") if l.startswith("|") and "pr:" not in l]
    # 10-16 的决定从 3 条变成 2 条（第 3 条被折叠）
    d = os.path.join(w.und, "2026-10-16", "05b_综合.json")
    doc = core.load_json(d)
    doc["decisions"][2]["show"] = False
    put(d, doc)
    w.run(["2026-10-16"])
    after = w.read(DECP)
    ids2 = [re.search(r"pr:(D\d{8}-\d+)", l).group(1) for l in all_pr_rows(after)]
    check("变 2 条后多出来的旧 D 编号行被删", ids2 == ["D20261016-01", "D20261016-02"], ids2)
    check("别人（Codex）的行一行不动", [l for l in after.split("\n") if l.startswith("|") and "pr:" not in l] == codex_rows)
    check("人物页里那条也跟着删了", not rows_of(w.read(XUYI), "D20261016-03"))
    st = json.load(open(W.state_path()))
    check("state 里这天只剩 2 条", st["days"]["2026-10-16"]["ids"] == ["D20261016-01", "D20261016-02"] and "D20261016-03" not in st["records"])


# ---------------------------------------------------------------- 4 标记外一个字不变，指纹保险
def test_outside_unchanged_and_fingerprint():
    w = World("fp")
    orig = {rel: w.read(rel) for rel in (HEQI, XUYI, LAIXIN, ZHANGLAI, DECP, PROJ_CS, PROJ_TRAIN)}
    for rel in orig:
        pass
    w.set_ledger([lt(w, "L20261016-02", text="方来的事", who="方来")])
    w.run(["2026-10-14..2026-10-16"])
    for rel, txt0 in orig.items():
        txt1 = w.read(rel)
        check(f"指纹：{os.path.basename(rel)} 标记外面的内容没变", W.fingerprint(txt0) == W.fingerprint(txt1))
        # 更严：去掉我们的块后，逐行（忽略空行）完全一样
        a = [l for l in W.fingerprint.__globals__["split_text"](txt0)[0] if l.strip()]
        b_lines = W.split_text(txt1)[0]
        mask = W.fence_mask(b_lines)
        blocks, _ = W.find_blocks(b_lines, mask)
        skip = set()
        for s, e in blocks.values():
            skip.update(range(s, e + 1))
        b = [l for i, l in enumerate(b_lines) if i not in skip and not W.DROW_RE.match(l) and l.strip()]
        check(f"逐行：{os.path.basename(rel)} 去掉我们的块以后和原文一模一样", a == b)
    # 故意让写入逻辑改到标记外：指纹保险拦下
    w2 = World("fp2")
    before = w2.snapshot()
    real = W.edit_person_page

    def evil(text, spec):
        new, notes, problems = real(text, spec)
        return new.replace("线上做全国 IP 要做到很大。", "线上做全国 IP 要做到很大！"), notes, problems
    W.edit_person_page = evil
    try:
        r = w2.run(["2026-10-16"])
    finally:
        W.edit_person_page = real
    after = w2.snapshot()
    heqi_changed = after[HEQI] != before[HEQI]
    check("故意改标记外：被指纹保险拦下，这一页没写", not heqi_changed and "线上做全国 IP 要做到很大！" not in w2.read(HEQI))
    check("被拦下的页记进问题清单", any("指纹保险" in m for _d, _r, m in r["problems"]), [m for _d, _r, m in r["problems"]][:3])
    check("没被拦的页照常写（决策账本）", after[DECP] != before[DECP])
    # 写到一半页面被别人改了：atomic_write 前核对
    w3 = World("fp3")
    path = os.path.join(w3.vault, DECP)
    raw = open(path, "rb").read()
    try:
        W.atomic_write(path, raw + b"x", raw + b"y")
        raised = False
    except W.PageError:
        raised = True
    check("替换前发现页面被别人改过 → 放弃", raised and open(path, "rb").read() == raw)


# ---------------------------------------------------------------- 5 认人
def test_people():
    w = World("people")
    root = os.path.join(w.vault)
    cards, wechat = CARDS, WECHAT
    P = W.People(root, cards, wechat)
    r = P.resolve("老陈")
    check("人物卡别名/名字命中：老陈 → 青禾老陈主页", r["status"] == "ok" and r["file"] == "青禾老陈人物与资料整理.md", r)
    r = P.resolve("明哥")
    check("人物卡别名命中：明哥 → 青禾老陈主页", r["status"] == "ok" and r["file"] == "青禾老陈人物与资料整理.md", r)
    r = P.resolve("青禾老陈")
    check("人物卡 wechat 命中：青禾老陈 → 同一页", r["status"] == "ok" and r["file"] == "青禾老陈人物与资料整理.md", r)
    r = P.resolve("吴洋（名校硕士创业）")
    check("别名带括号：吴洋（名校硕士创业） → 吴洋主页", r["status"] == "ok" and r["file"] == "吴洋（名校硕士创业）人物与资料整理.md", r)
    r = P.resolve("方来")
    check("没有人物卡：文件名精确 方来人物与资料整理.md", r["status"] == "ok" and r["file"] == "方来人物与资料整理.md", r)
    r = P.resolve("卢祥")
    check("没有人物卡：卢祥 → 卢祥主页", r["status"] == "ok" and r["file"] == "卢祥人物与资料整理.md", r)
    # 没有人物卡时「老陈」不能靠名字相像匹配到「青禾老陈」「老陈助手」
    P2 = W.People(root, [], {})
    r = P2.resolve("老陈")
    check("没有人物卡时「老陈」不会匹配到别的含「老陈」的页（青禾老陈、老陈助手）", r["status"] in ("none", "candidate_only") and not r["file"], r)
    check("文件名第一段命中：老刘 在没卡时按第一段 → 两页都叫老刘 → 多页算没对上", P2.resolve("老刘")["status"] == "multi", P2.resolve("老刘"))
    r = P2.resolve("老刘-新都私域群")
    check("整段文件名精确命中单页", r["status"] == "ok" and r["file"] == "老刘-新都私域群人物与资料整理.md", r)
    r = P.resolve("老刘")
    check("人物卡 wiki 列表里有两个主页 → 多页，没对上", r["status"] == "multi", r)
    r = P.resolve("王姐")
    check("只有候选页、没有主页：不新建，算没对上并列出候选", r["status"] == "candidate_only" and "王姐人物候选记录.md" in r["files"], r)
    r = P.resolve("玲玲玲玲玲玲玲")
    check("微信昵称写在人物卡里 → 同一个人，同样是只有候选页", r["status"] == "candidate_only", r)
    r = P.resolve("小吴")
    check("微信人名对照有、wiki 里没有页 → 没对上（none）", r["status"] == "none", r)
    r = P.resolve("小周")
    check("微信人名对照 remark 命中但文件名找不到主页 → 没对上", r["status"] == "none", r)
    check("不新建页：wiki/people 里没多出文件", not os.path.exists(os.path.join(root, "wiki/people/王姐人物与资料整理.md")))
    links = P.old_links("青禾老陈人物与资料整理.md")
    check("更早的记录：人物卡 wiki 列表里别的页 + 同名开头的旧页（只放链接；「老陈微信时间线」不是青禾老陈开头，不算）",
          set(links) == {"老陈人物候选记录", "老陈微信事件账本", "青禾老陈微信事件账本", "青禾老陈微信时间线"}, links)
    r = P.resolve("任勇")
    check("人物卡没写 wiki：按文件名第一段命中 任勇-国企cto人物与资料整理.md", r["status"] == "ok" and r["file"] == "任勇-国企cto人物与资料整理.md", r)
    check("人物卡别名「阮勇」同样命中", P.resolve("阮勇")["file"] == "任勇-国企cto人物与资料整理.md")
    # 端到端：没对上的人进报告，不写
    w.attr_rules.append(lambda iid, text, a: {"persons": ["王姐", "小吴", "老刘"]} if "留饭" in text else None)
    r = w.run(["2026-10-15"])
    check("端到端：王姐（候选页）、小吴（无页）、老刘（多页）都列进没对上的人", set(r["unmatched"]) == {"王姐", "小吴", "老刘"}, list(r["unmatched"]))
    rep = open(r["reports"][-1], encoding="utf-8").read()
    check("报告里有「没对上的人」和建议", "## 没对上的人" in rep and "王姐" in rep and "建议" in rep)
    check("没对上的人没写进任何人物页", not os.path.exists(os.path.join(w.vault, "wiki/people/王姐人物与资料整理.md")))


# ---------------------------------------------------------------- 6 敏感值
def test_sensitive():
    cases = [("密钥是 sk-\x61bcdefghijklmnopqrstuvwxyz1234", "密钥(sk-)"), ("token ghp_ABCDEFGHIJKLMNOPQRSTUVWX", "密钥(ghp_)"),
             ("hash 0123456789abcdef0123456789abcdef0123", "十六进制长串"), ("身份证 " + "510101" + "1990" + "0101" + "1234", "身份证号"),
             ("卡号 6222021234567890123", "卡号"), ("验证码是 482913 别告诉别人", "验证码"), ("发来 482913 是验证码", "验证码"),
             ("密码：Abc12345xyz", "密码"), ("QWxhZGRpbjpvcGVuIHNlc2FtZTEyMzQ1Njc4OTAxMjM0NTY3ODkwQUJD", "长串密钥")]
    for text, kind in cases:
        out, kinds = W.scrub(text)
        check(f"敏感值被换掉：{kind}", W.SENS_MASK in out and kind in kinds and not re.search(r"sk-\x61bc|ghp_ABC|510101199001|6222021234|482913|Abc12345|QWxhZ|0123456789abcdef", out), out)
    ph = "13" + "812345678"
    out, kinds = W.scrub(f"手机 {ph} 打给他，+86 138-1234-5678，邮箱 who@example.com")
    check("手机号、邮箱不扫、原样写", out == f"手机 {ph} 打给他，+86 138-1234-5678，邮箱 who@example.com" and not kinds, (out, kinds))
    out, kinds = W.scrub("2026-10-16 14:12 约 13:40 把 1792110687815 发给 L20261016-02，window_hours=5，第 3 页")
    check("普通时间、编号、13 位时间戳不误伤", out == "2026-10-16 14:12 约 13:40 把 1792110687815 发给 L20261016-02，window_hours=5，第 3 页" and not kinds, out)
    w = World("sens")
    r = w.run(["2026-10-16"])
    allw = "".join(w.read(rel) for rel in (DECP, XUYI))
    check("端到端：决定正文里的 sk- 密钥和验证码没写进任何页", "sk-\x61bcdefghijklmnop" not in allw and "482913" not in allw and W.SENS_MASK in allw)
    check("端到端：扫到的记进问题清单", sum(1 for _d, _r, m in r["problems"] if "扫到" in m) >= 2, [m for _d, _r, m in r["problems"]])
    check("端到端：state 里也没有明文", "sk-\x61bcdefghijklmnop" not in open(W.state_path(), encoding="utf-8").read())
    # 微信昵称里夹着银行卡号的人：不进给模型的人名清单；模型硬给了也不写，问题清单/报告/state 里都不留卡号（手机号不算敏感值，见下一段）
    card = "6222" + "0212" + "3456" + "7890" + "123"
    w2 = World("sens-name")
    put(os.path.join(w2.dir, "人名对照.json"), dict(WECHAT, w9={"name": "老王" + card, "remark": "", "nick": "老王" + card, "type": "private"}))
    w2.attr_rules.append(lambda iid, text, a: {"subject": "老王" + card, "persons": ["老王" + card]} if iid == "D20261014-01" else None)
    r2 = w2.run(["2026-10-14"])
    rep2 = open(r2["reports"][-1], encoding="utf-8").read()
    alltext = "".join(w2.read(rel) for rel in (DECP, HEQI)) + rep2 + open(W.state_path(), encoding="utf-8").read()
    check("名字里夹卡号的人：不在给模型的人名清单里", card not in "".join(w2.calls), "")
    check("模型硬给了这个名字：这一条不写（不在清单里），报告/页面/state 都没有卡号明文", card not in alltext and any("不在人名清单" in m for _d, _r, m in r2["problems"]), [m for _d, _r, m in r2["problems"]])
    # 微信昵称里夹着手机号的人：和别的名字一样进人名清单、可以被归属；对不上页的名字原样写进主体列、手机号不抹
    ph2 = "138" + "0013" + "8000"
    w3 = World("sens-name-phone")
    put(os.path.join(w3.dir, "人名对照.json"), dict(WECHAT, w9={"name": "老王" + ph2, "remark": "", "nick": "老王" + ph2, "type": "private"}))
    w3.attr_rules.append(lambda iid, text, a: {"subject": "老王" + ph2, "persons": ["老王" + ph2]} if iid == "D20261014-01" else None)
    r3 = w3.run(["2026-10-14"])
    rep3 = open(r3["reports"][-1], encoding="utf-8").read()
    check("名字里夹手机号的人：在给模型的人名清单里，模型挑了就是合格归属（没有「不在人名清单」的问题）", "老王" + ph2 in "".join(w3.calls) and not any("不在人名清单" in m for _d, _r, m in r3["problems"]), [m for _d, _r, m in r3["problems"]])
    check("……没有人物页的话原样进报告「没对上的人」（手机号不抹），也没有被当作敏感值换掉", "老王" + ph2 in rep3 and "（敏感值不写）" not in rep3, rep3[:300])
    check("自动建页的名字检查：名字里带长串数字（手机号、卡号）的照旧不建", bool(W.Run.auto_name_problem("老王" + ph2)) and bool(W.Run.auto_name_problem("老王" + card)) and not W.Run.auto_name_problem("老王"))


# ---------------------------------------------------------------- 7 模型给了清单外的东西
def test_invalid_attr():
    w = World("invalid")
    w.attr_rules.append(lambda iid, text, a: {"persons": ["不存在的人"]} if iid == "D20261016-01" else (
        {"category": "乱编的类别"} if iid == "D20261016-02" else ({"project": "没有这个项目"} if iid == "D20261016-03" else None)))
    r = w.run(["2026-10-16"])
    dec_txt = w.read(DECP)
    check("人名不在清单里：那条不写", not rows_of(dec_txt, "D20261016-01"))
    check("类别不在词表里：那条不写", not rows_of(dec_txt, "D20261016-02"))
    check("项目不在对照表里：那条不写", not rows_of(dec_txt, "D20261016-03"))
    msgs = " ".join(m for _d, _r, m in r["problems"])
    check("三条都进了问题清单，说清原因", "不存在的人" in msgs and "乱编的类别" in msgs and "没有这个项目" in msgs, msgs)
    st = json.load(open(W.state_path()))
    check("不合格的结果不进缓存", not any(v.get("persons") == ["不存在的人"] for v in st["attr_cache"].values()))
    # subject 不在清单里
    w2 = World("invalid2")
    w2.attr_rules.append(lambda iid, text, a: {"subject": "陌生人"})
    r2 = w2.run(["2026-10-16"])
    check("主体不在清单里：那条不写", not all_pr_rows(w2.read(DECP)) and any("主体" in m for _d, _r, m in r2["problems"]))
    # 模型调用一直失败：降级，不整个停摆，下次补
    w3 = World("invalid3")
    w3.fail_calls = 99
    r3 = w3.run(["2026-10-16"])
    check("模型一直失败：不崩，页面没写，问题清单写明", r3["ok"] and not all_pr_rows(w3.read(DECP)) and any("归属调用失败" in m for _d, _r, m in r3["problems"]))
    st3 = json.load(open(W.state_path()))
    check("失败的天标成 incomplete，下一次自动补", st3["days"]["2026-10-16"]["incomplete"] and st3["days"]["2026-10-16"]["attempts"] == 1)
    w3.fail_calls = 0
    r4 = w3.run(["2026-10-15"])
    check("下一次（即使只要求别的天）自动把没写成的 10-16 补上", len(all_pr_rows(w3.read(DECP))) >= 3 and "2026-10-16" in json.load(open(W.state_path()))["days"]
          and not json.load(open(W.state_path()))["days"]["2026-10-16"]["incomplete"])


# ---------------------------------------------------------------- 8 项目页：私事不写、块放位置
def test_projects():
    w = World("proj")
    w.set_ledger([lt(w, "L20261016-02", text="新中转站切回旧站前的事", who="本人", remind_on="2026-10-18")])
    w.attr_rules.append(lambda iid, text, a: {"project": "产品甲 值班"} if iid == "L20261016-02" else None)
    w.run(["2026-10-14..2026-10-16"])
    cs = w.read(PROJ_CS)
    check("项目页：块放在页尾事件账本表那一节前面（表还是页里最后一样东西）", cs.index("personal-record:recent7:end") < cs.index("## 事件账本") and cs.rstrip().endswith("| 2026-10-13 08:33 | 助手 | 续期心跳 | 部署 | x | y | z |"), cs[-300:])
    check("项目页：块里有决定和待办，带日页链接", "决定：新中转站先用 2 天" in cs and "待办：新中转站切回旧站前的事，未办，10-18 提醒" in cs and "[[2026-10-16 个人记录]]" in cs)
    check("项目页：整块是 recent7 格式（标题、说明、最近一次）", "## 个人记录·最近 7 天相关" in cs and "最近一次：2026-10-17 凌晨，整理到 10-16" in cs)
    check("项目页：没有加事件账本行（页里还是原来那张表）", cs.count("<!-- event-ledger:v1 -->") == 1 and "<!--pr:" in cs.split("personal-record:recent7:end")[0] and "<!--pr:" not in cs.split("personal-record:recent7:end")[1])
    human = w.read(PROJ_HUMAN)
    check("私事（王姐留饭，归 个人成长 但 private）不进项目页", "personal-record:recent7" not in human and "留饭" not in human)
    train = w.read(PROJ_TRAIN)
    check("项目页（普通页尾）：块在最后，原内容不变", train.endswith("personal-record:recent7:end -->\n") and train.startswith("# AI 线下培训\n\n## 目的"))
    check("培训项目页里有 10-14 的决定", "决定：周日活动不做，培训取消" in train)
    check("私事照样写人物页（王姐只有候选页没主页，进没对上）", "王姐" in "".join(w.run(["2026-10-15"])["unmatched"]))
    # 不在对照表的项目页不写
    others = [rel for rel in w.snapshot() if rel.startswith("wiki/projects/") and b"personal-record:recent7" in w.snapshot()[rel]]
    check("只有对照表里的项目页被写", set(others) == {PROJ_CS, PROJ_TRAIN}, others)
    # 窗口：过了 7 天的决定从项目页消失（块仍在，改成「没有相关」）
    d = os.path.join(w.und, "2026-10-24")
    w.put_day("2026-10-24", [dec("一条不相关的决定", "09:00")])
    w.run(["2026-10-24"], today="2026-10-25")
    cs2 = w.read(PROJ_CS)
    check("7 天窗口：10-24 之后 10-16 的决定不再出现在项目页块里", "决定：新中转站先用 2 天" not in cs2.split("personal-record:recent7:end")[0] and "最近 7 天没有相关" in cs2 or "新中转站切回旧站前的事" in cs2)
    # 别的会话把一节写进了块里（10-25「Pro中转切换」写在开始标记和我们的标题之间）：整块重写不能删它，挪到块外
    start = "<!-- personal-record:recent7:start -->"
    with open(os.path.join(w.vault, PROJ_CS), "w", encoding="utf-8", newline="") as f:
        f.write(cs2.replace(start, start + "\n## 2026-10-24 别的会话的一节\n\n- 别人写的计划\n", 1))
    r3 = w.run(["2026-10-24"], today="2026-10-25")
    cs3 = w.read(PROJ_CS)
    check("块里别人写的一节：重写后还在、挪到块前，块里只剩我们的", "- 别人写的计划" in cs3 and cs3.index("## 2026-10-24 别的会话的一节") < cs3.index(start)
          and "别人写的计划" not in cs3.split(start)[1].split("personal-record:recent7:end")[0], cs3[-600:])
    check("块里别人写的一节：报告问题里记一笔", any("别人写的" in str(x) for x in r3.get("problems", [])), str(r3.get("problems"))[:300])


# ---------------------------------------------------------------- 9 wiki_event_index 读得出新写的表
def test_event_index():
    w = World("index")
    w.set_ledger([lt(w, "L20261016-02", text="方来的事", who="方来")])
    w.run(["2026-10-14..2026-10-16"])
    idx = load_vault_mod("wiki_event_index")
    if idx is None:
        print("跳过 事件索引核对（没有作者知识库里的 wiki_event_index.py）")
        return
    import pathlib
    res = idx.scan_vault(pathlib.Path(w.vault))
    mine = [e for e in res.events if "<!--pr:" in e["status"]]
    check("事件索引：读出了我们写的行", len(mine) >= 8, len(mine))
    check("事件索引：我们的行没有任何违规（七列、时间、证据、类别）", not [v for v in res.violations if "<!--pr:" in v["content"] or "个人记录" in v["content"]], res.violations[:3])
    heqi = [e for e in mine if e["page"] == HEQI]
    check("事件索引：人物页的表实体取对（heading_entity 带人物名）", heqi and all("青禾老陈" in e["heading_entity"] and "个人记录" in e["heading_entity"] for e in heqi), {e["heading_entity"] for e in heqi})
    check("事件索引：Codex 自己的表实体不受影响", any(e["page"] == HEQI and e["heading_entity"] == "事件账本" for e in res.events))
    dec_rows = [e for e in mine if e["page"] == DECP]
    check("事件索引：决策账本里我们的行也读出来了，主体「我」", len(dec_rows) == 8 and all(e["subject"] == "我" for e in dec_rows), len(dec_rows))
    check("事件索引：分类都在词表里、证据非空、时间可解析", all(e["category"] in idx.CATEGORY_VOCAB and e["evidence"] and e["start"] for e in mine))
    check("事件索引：别名拆得出来", all(e["aliases"] for e in dec_rows if e["category"] in ("决策", "付款", "账号权限")))
    # 吴洋页：已有 ## 事件账本 表的页，两张表都读得出，不打架
    xu = [e for e in res.events if e["page"] == XUYI]
    ents = {e["heading_entity"] for e in xu}
    check("吴洋页：页里原来的「事件账本」表和我们的表都读得出，实体不同", "事件账本" in ents and any("个人记录·吴洋" in x for x in ents), ents)
    xt = w.read(XUYI)
    check("吴洋页：我们的块放在原来 ## 事件账本 那一节前面，原表还是页尾最后一张表", xt.index("personal-record:ledger:end") < xt.index("\n## 事件账本\n") and xt.rstrip().endswith("| 2026-10-10 | 吴洋 | 约好聊 skills | 承诺 | `.raw/z.json` | 无明确下一步 | 约聊 |"))
    lx = w.read(LAIXIN)
    check("赵工页：页尾是别人的块（开始标记+标题+表+结束标记），我们的块在它整个前面", lx.index("personal-record:ledger:end") < lx.index("<!-- wechat-formal-tail-20261014-o30 -->") and lx.rstrip().endswith("<!-- /wechat-formal-tail-20261014-o30 -->"))
    check("赵工页：现在块在第一个 ## 前面，且在别人块的开始标记前面", lx.index("personal-record:now:start") < lx.index("<!-- wechat-formal-20261014-2025-mid-15 -->") < lx.index("## 2026-09-28"))
    hq = w.read(HEQI)
    check("青禾老陈页：现在块在第一个 ## 前面；账本块在页尾；Codex 自动块完整", hq.index("personal-record:now:start") < hq.index("## 2026-09-27") and hq.rstrip().endswith("personal-record:ledger:end -->") and "<!-- auto-wechat-2026-07-01--start -->" in hq and "<!-- auto-wechat-2026-07-01--end -->" in hq)
    zl = w.read(ZHANGLAI)
    check("没有任何 ## 的页：现在块放正文末尾，账本块在它后面", zl.index("只有一段说明") < zl.index("personal-record:now:start") < zl.index("personal-record:ledger:start"))


# ---------------------------------------------------------------- 10 归档
def test_archive():
    if load_vault_mod("wiki_ledger_archive") is None:
        print("跳过 月归档测试（没有作者知识库里的 wiki_ledger_archive.py；别的库里这一步自动跳过）")
        w0 = World("arch-none")
        w0.set_ledger([])
        r0 = w0.run(["2026-10-16"], today="2026-11-01", archive=True)
        check("知识库里没有归档脚本：写回照常，只在归档说明里记一笔", r0["ok"] and any("wiki_ledger_archive" in n for n in r0["archive_notes"]), r0.get("archive_notes"))
        return
    w = World("arch")
    w.set_ledger([])
    w.run(["2026-10-16"])
    hq = w.read(HEQI)
    # 往块里塞几行 4 个月前的数据（带编号），再塞一行 90 天内的（9 月）
    old_rows = ["| 2026-06-20 10:00 | 我 | 六月的一件事 | 决策 | [[2026-06-20 个人记录]] 10:00 无原话 | 已定<!--pr:D20260620-01--> | 老事 |",
                "| 2026-06-25 | 我 | 六月的另一件事 | 承诺 | [[2026-06-25 个人记录]] 无原话 | 已办<!--pr:L20260625-01--> | |",
                "| 2026-07-03 09:00 | 我 | 七月的事 | 付款 | [[2026-07-03 个人记录]] 09:00 无原话 | 已定<!--pr:D20260703-01--> | 付钱 |"]
    new_rows = ["| 2026-09-20 09:00 | 我 | 九月的事 | 决策 | [[2026-09-20 个人记录]] 09:00 无原话 | 已定<!--pr:D20260920-01--> | 九月 |"]
    anchor_row = [l for l in hq.split("\n") if "pr:D20261016-02" in l or "pr:D20261016-03" in l][-1]
    hq2 = hq.replace(anchor_row, anchor_row + "\n" + "\n".join(new_rows + old_rows), 1)
    path = os.path.join(w.vault, HEQI)
    open(path, "w", encoding="utf-8", newline="").write(hq2)
    outside_before = W.fingerprint(hq2)
    ap_dir = os.path.join(w.vault, "wiki/meta/archives/ledgers/personal-record/青禾老陈人物与资料整理")

    res = w.run(["2026-10-16"], today="2026-10-28", archive=True, dry_run=True)
    check("归档预演：只报告，页和归档目录都不动", w.read(HEQI) == hq2 and not os.path.exists(ap_dir) and any("预演" in n and "3 行" in n for n in res["archive_notes"]), res["archive_notes"])
    r0 = w.run(["2026-10-16"], today="2026-10-28")
    check("平时（不是每月 1 日、没传 --archive）不归档", not r0["archive_notes"] and rows_of(w.read(HEQI), "D20260620-01") and not os.path.exists(ap_dir))

    summaries = []

    def ask_month(prompt, cwd):
        m = re.search(r"===== (\d{4}-\d{2}) 的行 =====", prompt)
        if m:
            summaries.append(m.group(1))
            return {"ok": True, "result": json.dumps({"summary": f"{m.group(1)} 的总结：定了老事；另有一件已办"}, ensure_ascii=False), "cost": 0.001}
        return w.ask(prompt, cwd)
    r1 = w.run(["2026-10-16"], today="2026-10-28", archive=True, ask=ask_month)
    now = w.read(HEQI)
    check("今天 10-28（保留 90 天，7-30 之前的挪走）：6 月和 7-03 的行从主页挪走", not any(rows_of(now, i) for i in ("D20260620-01", "L20260625-01", "D20260703-01")))
    ap6, ap7 = os.path.join(ap_dir, "2026-06.md"), os.path.join(ap_dir, "2026-07.md")
    t6 = open(ap6, encoding="utf-8").read() if os.path.exists(ap6) else ""
    check("归档页按月落在 wiki/meta/archives/ledgers/personal-record/<页名>/YYYY-MM.md，带表头，行在里面", os.path.exists(ap7) and "六月的一件事" in t6 and "六月的另一件事" in t6 and "| 时间 | 主体" in t6 and "七月的事" in open(ap7, encoding="utf-8").read())
    check("主页留 90 天内的行（九月、十月）", rows_of(now, "D20260920-01") and rows_of(now, "D20261016-02"))
    summ = [l for l in now.split("\n") if l.startswith("往期摘要：")][0]
    check("往期摘要有指针：6 月整月都过了保留期，已补上总结句并链到归档页", re.search(r"2026-06：2026-06 的总结：定了老事，另有一件已办（\[\[meta/archives/ledgers/personal-record/青禾老陈人物与资料整理/2026-06\|归档页\]\]）", summ) is not None, summ)
    check("7 月（7-31 还没过保留期）先只有指针「已归档」，不写总结句", "2026-07：已归档（[[meta/archives/ledgers/personal-record/青禾老陈人物与资料整理/2026-07|归档页]]）" in summ and summaries == ["2026-06"], (summ, summaries))
    check("归档后标记外的内容仍一个字不变", W.fingerprint(now) == outside_before)
    check("什么都不删：挪走的行一行不少（归档页里 3 行都在）", all(x in t6 + open(ap7, encoding="utf-8").read() for x in ("D20260620-01", "L20260625-01", "D20260703-01")))
    snap = w.snapshot()
    w.run(["2026-10-16"], today="2026-10-28", archive=True, ask=ask_month)
    check("归档重复跑幂等：所有页字节不变，不再问模型", w.snapshot() == snap and summaries == ["2026-06"])
    # 11-01：7 月整月过了保留期（cutoff 8-03），补 7 月的总结句；6 月的不重写
    w.run(["2026-10-16"], today="2026-11-01", ask=ask_month)
    summ2 = [l for l in w.read(HEQI).split("\n") if l.startswith("往期摘要：")][0]
    check("每月 1 日自动跑：补上 7 月的总结句，6 月的不重写", summaries == ["2026-06", "2026-07"] and "2026-07：2026-07 的总结" in summ2 and summ2.count("2026-06 的总结") == 1, (summ2, summaries))
    snap2 = w.snapshot()
    w.run(["2026-10-16"], today="2026-11-01", ask=ask_month)
    check("11-01 重复跑幂等", w.snapshot() == snap2 and summaries == ["2026-06", "2026-07"])
    # 归档以后，已被挪走的行不会被写回（待办刷新不把它加回来）
    check("归档页里的编号不会被重新加回主页", not rows_of(w.read(HEQI), "D20260620-01"))
    # 归档过程中 wiki_event_index 仍读得出主页的表（往期摘要在锚点前面，不挡表）
    idx = load_vault_mod("wiki_event_index")
    if idx is None:
        print("跳过 归档后事件索引核对（没有作者知识库里的 wiki_event_index.py）")
        return
    import pathlib
    res = idx.scan_vault(pathlib.Path(w.vault))
    check("归档后事件索引仍读得出主页里的表", any(e["page"] == HEQI and "个人记录·青禾老陈" in e["heading_entity"] for e in res.events))


# ---------------------------------------------------------------- 11 dry-run
def test_dry_run():
    w = World("dry")
    before = w.snapshot()
    r = w.run(["2026-10-14..2026-10-17"], dry_run=True)
    check("dry-run：wiki 一个字节都没动", w.snapshot() == before)
    check("dry-run：state.json 没写", not os.path.exists(W.state_path()))
    out = r["out_dir"]
    check("dry-run：产物在 写回/dryrun/<时间>/", "/写回/dryrun/" in out.replace(os.sep, "/") and os.path.isdir(out))
    check("dry-run：每个改动的页有「改后全文」和 diff", os.path.exists(os.path.join(out, "pages", DECP.replace("/", "__") + ".after.md")) and os.path.exists(os.path.join(out, "pages", DECP.replace("/", "__") + ".diff")))
    after = open(os.path.join(out, "pages", DECP.replace("/", "__") + ".after.md"), encoding="utf-8").read()
    check("dry-run：改后全文里有新行、别人的行也在", "<!--pr:D20261014-01-->" in after and "要求头衔简单" in after)
    check("dry-run：调了模型（预演和正式一致）", len(w.calls) >= 1)
    check("dry-run：报告写在 dryrun 目录里，不在 写回/ 下", all(p.startswith(out) for p in r["reports"]) and not os.path.exists(os.path.join(W.wb_dir(), "2026-10-16.md")))
    skipped = dict(r["skipped"])
    check("10-17 只有中午版 → 跳过并写明原因", "2026-10-17" in skipped and "07_published_night.json" in skipped["2026-10-17"], skipped)
    check("10-14 旧格式发布但有 05b：照样试", "2026-10-14" in r["days_ok"])
    # 缺 05b 的天、没发布的天
    r2 = w.run(["2026-10-13", "2026-10-12"], dry_run=True)
    sk = dict(r2["skipped"])
    check("缺 05b_综合.json 的天跳过并写明", "没有 05b_综合.json" in sk.get("2026-10-13", ""), sk)
    check("整理目录都没有的天跳过并写明", "没有整理目录" in sk.get("2026-10-12", ""), sk)
    # 真跑之后 state 里的缓存在 dry-run 里被用上（不再问模型）
    w2 = World("dry2")
    w2.run(["2026-10-16"])
    n = len(w2.calls)
    w2.run(["2026-10-16"], dry_run=True)
    check("dry-run 也用 state 里的归属缓存", len(w2.calls) == n)
    st = json.load(open(W.state_path()))
    check("dry-run 没有改正式 state（缓存的 used 没变）", all(v.get("used") == "2026-10-17" for v in st["attr_cache"].values()))


# ---------------------------------------------------------------- 12 零碎：时间、换行符、锁、盘不在
def test_misc():
    check("时间：HH:MM", W.parse_time("14:12", "2026-10-16") == ("2026-10-16", "14:12"))
    check("时间：H:MM:SS", W.parse_time("9:05:33", "2026-10-16") == ("2026-10-16", "09:05"))
    check("时间：MM-DD HH:MM（前一天）", W.parse_time("10-15 22:00", "2026-10-16") == ("2026-10-15", "22:00"))
    check("时间：空 = 当天只写日期", W.parse_time("", "2026-10-16") == ("2026-10-16", ""))
    check("时间：相对时间换算不出来 → None", W.parse_time("傍晚", "2026-10-16") is None and W.parse_time("下周", "2026-10-16") is None)
    check("单元格：裸 | 换成全角、不换行、[[ 不冒充链接", W.cell("a|b\nc [[x]] <!--pr:D1-->") == "a｜b c ［［x］］ ＜!--pr:D1--＞")
    # CRLF 页面
    w = World("crlf")
    p = os.path.join(w.vault, HEQI)
    crlf = PAGE_HEQI.replace("\n", "\r\n")
    open(p, "w", encoding="utf-8", newline="").write(crlf)
    w.run(["2026-10-16"])
    t = w.read(HEQI)
    check("CRLF 页面：整页保持 CRLF，没有混进裸 LF", "personal-record:now:start" in t and t.count("\r\n") == t.count("\n") and W.fingerprint(t) == W.fingerprint(crlf))
    # 换行符混用的页不碰
    w2 = World("mixed")
    p2 = os.path.join(w2.vault, HEQI)
    mixed = PAGE_HEQI.replace("\n", "\r\n", 3)
    open(p2, "w", encoding="utf-8", newline="").write(mixed)
    r = w2.run(["2026-10-16"])
    check("换行符混用的页不碰，记问题", w2.read(HEQI) == mixed and any("换行符混用" in m for _d, _r, m in r["problems"]))
    # 标记不完整的页不碰
    w3 = World("broken")
    p3 = os.path.join(w3.vault, HEQI)
    broken = PAGE_HEQI + "\n<!-- personal-record:ledger:start -->\n## 半截的块\n"
    open(p3, "w", encoding="utf-8", newline="").write(broken)          # newline=""：Windows 上也不把 \n 写成 \r\n
    r = w3.run(["2026-10-16"])
    check("我们的块标记不完整（只有开始）：这一页不碰，记问题", w3.read(HEQI) == broken and any("标记不完整" in m for _d, _r, m in r["problems"]))
    # 外接盘不在
    saved = core.TL_ROOT
    core.TL_ROOT = os.path.join(TMP, "不存在的盘")
    try:
        r = W.run(["2026-10-16"], ask=lambda p, c: {"ok": False})
    finally:
        core.TL_ROOT = saved
    check("外接盘不在（时间线目录不存在）：整个跳过，退出码 2", not r["ok"] and r["code"] == 2)
    # 锁：被别人占着的页会等，等不到放弃并记问题
    w4 = World("lock")
    wl = load_vault_mod("wiki_lock")
    if wl is None:
        # 知识库里没有 wiki_lock.py：用自带的简单锁——被占着会等、等不到放弃，放开后能拿到
        with W._simple_page_lock(w4.vault, DECP):
            try:
                with W._simple_page_lock(w4.vault, DECP, wait=0.5):
                    got = False
            except RuntimeError as e:
                got = "lock held" in str(e)
        check("自带的简单锁：被占着等不到就放弃（lock held）", got is True)
        with W._simple_page_lock(w4.vault, DECP, wait=0.5):
            pass
        r = w4.run(["2026-10-16"])
        check("自带的简单锁：放开后写回照常，写完没有残留的锁", len(all_pr_rows(w4.read(DECP))) == 3 and not [f for f in os.listdir(os.path.join(prconfig.path("paths.state_dir"), "locks")) if f.endswith(".lock")])
    else:
        import pathlib
        meta, locks = wl.ensure_dirs(pathlib.Path(w4.vault))
        wl.acquire_locked(locks, DECP, 3600)
        orig = W.page_lock

        def short_lock(root, relative, wait=0.5):
            return orig(root, relative, wait=0.5)
        W.page_lock = short_lock
        try:
            r = w4.run(["2026-10-16"])
        finally:
            W.page_lock = orig
        check("决策账本被别人锁着：这一页不写、记问题，别的页照写", any("lock held" in m for _d, _r, m in r["problems"]) and not all_pr_rows(w4.read(DECP)) and all_pr_rows(w4.read(XUYI)))
        wl.release_locked(locks, DECP)
        r_retry = w4.run(["2026-10-16"])
        check("锁放开后重跑：补写上", len(all_pr_rows(w4.read(DECP))) == 3)
        check("上次没写成的行，重跑时是补写，不会被当成「原来那行被人删了」", not any("找不到原来那行" in m for _d, _r, m in r_retry["problems"]), [m for _d, _r, m in r_retry["problems"]])
        check("写完放锁：没有残留的锁文件", not list(locks.glob("*.lock")))
    # 状态 → 找不到原来那行：被人改过，新加并记一笔
    w5 = World("lost")
    w5.run(["2026-10-16"])
    t = w5.read(DECP)
    row = rows_of(t, "D20261016-02")[0]
    open(os.path.join(w5.vault, DECP), "w", encoding="utf-8", newline="").write(t.replace(row + "\n", ""))
    r = w5.run(["2026-10-16"])
    t2 = w5.read(DECP)
    check("原来那行被人删了：新加一行，并记一笔", len(rows_of(t2, "D20261016-02")) == 1 and any("找不到原来那行" in m for _d, _r, m in r["problems"]))
    # 被月归档挪走的行（归档页里有编号）：不再加回来
    arch = os.path.join(w5.vault, "wiki/meta/archives/ledgers/user-decision-ledger")
    os.makedirs(arch, exist_ok=True)
    open(os.path.join(arch, "2026-10.md"), "w", encoding="utf-8", newline="").write(row + "\n")
    t3 = w5.read(DECP)
    open(os.path.join(w5.vault, DECP), "w", encoding="utf-8", newline="").write(t3.replace(rows_of(t3, "D20261016-02")[0] + "\n", ""))
    r = w5.run(["2026-10-16"])
    check("行已被决策账本的月归档挪走：不再加回来、也不报问题", not rows_of(w5.read(DECP), "D20261016-02") and not any("找不到原来那行" in m for _d, _r, m in r["problems"]))
    # 现在块的内容
    w6 = World("now")
    w6.set_ledger([lt(w6, "L20261016-02", text="给老陈回话", who="老陈", status="waiting", remind_on="2026-10-20")])
    w6.attr_rules.append(lambda iid, text, a: {"persons": ["老陈"]} if iid == "L20261016-02" else None)
    w6.run(["2026-10-14..2026-10-16"])
    hq = w6.read(HEQI)
    nb = hq.split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
    check("现在块：标题、说明、最近一次", "## 现在（个人记录）" in nb and "个人记录整理每晚自动更新，手改会被覆盖。最近一次：2026-10-17 凌晨，整理到 10-16。" in nb, nb[:200])
    check("现在块：还挂着的（待办正文，状态，提醒日，日页链接）", "- 还挂着的：" in nb and "  - 给老陈回话，在等，10-20 提醒，[[2026-10-16 个人记录]]" in nb)
    check("现在块：最近 7 天定的（MM-DD HH:MM 决定正文，日页链接）", "- 最近 7 天定的：" in nb and "  - 10-14 11:32 周日活动不做，培训取消，[[2026-10-14 个人记录]]" in nb)
    check("现在块：更早的记录只放链接", "- 更早的记录：[[老陈人物候选记录]]、[[老陈微信事件账本]]、[[青禾老陈微信事件账本]]、[[青禾老陈微信时间线]]" in nb, nb[-300:])
    w6.put_day("2026-10-30", [dec("一条别人的事", "09:00", "卢祥")])
    w6.set_ledger([lt(w6, "L20261016-02", text="给老陈回话", who="老陈", status="done", closed="2026-10-29")])
    w6.run(["2026-10-30"], today="2026-10-31")
    hq2 = w6.read(HEQI)
    nb2 = hq2.split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
    check("过了 7 天没有新决定、待办也办完了 → 现在块只剩一行「最近 7 天没有…」", "- 最近 7 天没有新的决定和挂着的事。" in nb2 and "还挂着的" not in nb2 and "最近 7 天定的" not in nb2, nb2)
    check("现在块里「更早的记录」链接还在（旧链接不会因为没新事就丢）", "更早的记录" in nb2, nb2)
    check("行表头与锚点：账本块格式照第 3 节", "<!-- personal-record:ledger:start -->\n## 事件账本（个人记录·青禾老陈）\n往期摘要：（还没有）\n<!-- event-ledger:v1 -->\n| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |\n|---|---|---|---|---|---|---|\n" in hq)
    row = rows_of(hq, "D20261014-01")[0]
    cells = [c.strip() for c in row.strip().strip("|").split(" | ")]
    check("行格式：七列、时间带时刻、主体、类别、证据（日页链接+时刻+原话）、状态带编号、别名", len(cells) == 7 and cells[0] == "2026-10-14 11:32" and cells[1] == "我" and cells[3] == "决策"
          and cells[4] == "[[2026-10-14 个人记录]] 11:32「那就确定不做」" and cells[5] == "已定<!--pr:D20261014-01-->" and cells[6] == "换个说法", cells)
    nq = [l for l in w6.read(DECP).split("\n") if "pr:D20261015-02" in l][0]
    check("没有原话的写「无原话」", "[[2026-10-15 个人记录]] 17:31 无原话" in nq, nq)


# ---------------------------------------------------------------- 13 待办范围
def test_todo_scope():
    w = World("scope")
    items = [lt(w, "L20261016-01", text="本人见过的", last_reported="2026-10-16 night"),
             lt(w, "L20261016-02", text="没报过也没学过的", last_reported=""),
             lt(w, "L20261016-03", text="自己交代的（learn）", last_reported="", history=[{"day": "2026-10-16", "mode": "learn", "note": "x"}]),
             lt(w, "L20261016-04", text="网页上动过的", last_reported="", history=[{"mode": "web"}]),
             lt(w, "L20261016-05", text="AI 的活", owner="AI"),
             lt(w, "L20261013-01", text="更早的", since="2026-10-13"),
             lt(w, "L20261017-01", text="中午才出现的", since="2026-10-17", last_reported="2026-10-17 noon"),
             lt(w, "L20261016-06", text="不用做了的", status="dropped", closed="2026-10-17")]
    w.set_ledger(items)
    r = w.run(["2026-10-16"])
    st = json.load(open(W.state_path()))
    got = {k for k, v in st["records"].items() if v["kind"] == "todo"}
    check("待办范围：本人见过的（last_reported 或 learn/web）、不是 AI、since 在 10-14 到处理到的那天",
          got == {"L20261016-01", "L20261016-03", "L20261016-04", "L20261016-06"}, got)
    check("中午才出现的待办（since 晚于处理到的那天）不写回", "L20261017-01" not in got)
    rep = open(r["reports"][-1], encoding="utf-8").read()
    check("报告里列了待办刷新范围", "待办账本刷新" in rep and "L20261016-01" in rep)


# ---------------------------------------------------------------- 14 待办的主体和类别由脚本管；提示词带事件和群名
def test_todo_rules():
    w = World("todorules")
    w.set_ledger([lt(w, "L20261016-01", text="方来回来后聊分享", who="本人", status="dropped", closed="2026-10-17",
                     history=[{"day": "2026-10-16", "status": "open", "note": "微信 22:33 答应"}, {"day": "2026-10-17", "status": "dropped", "note": "本人说只是嘴上提了一下。"}]),
                  lt(w, "L20261016-02", text="吴洋那边的转账", who="吴洋", status="waiting"),
                  lt(w, "L20261016-03", text="Mac mini 下单", who="赵工/商家发货", status="waiting"),
                  lt(w, "L20261016-04", text="老刘的事", who="老刘", status="open"),
                  lt(w, "L20261016-05", text="付老陈一笔款", who="本人", status="open")])
    w.attr_rules.append(lambda iid, text, a: {
        "L20261016-01": {"persons": ["方来"], "category": "否决", "subject": "老陈"},
        "L20261016-02": {"persons": ["吴洋"], "category": "决策", "subject": "我"},
        "L20261016-03": {"persons": ["赵工"], "category": "偏好", "subject": "赵工"},
        "L20261016-04": {"persons": ["老陈"], "category": "承诺", "subject": "我"},
        "L20261016-05": {"persons": ["老陈"], "category": "付款", "subject": "卢祥"},
        "D20261014-01": {"category": "否决"},
    }.get(iid))
    r = w.run(["2026-10-14", "2026-10-16"])
    zl, xy, lx, hq = w.read(ZHANGLAI), w.read(XUYI), w.read(LAIXIN), w.read(HEQI)
    r1, r2, r3, r4, r5 = (rows_of(zl, "L20261016-01"), rows_of(xy, "L20261016-02"), rows_of(lx, "L20261016-03"), rows_of(hq, "L20261016-04"), rows_of(hq, "L20261016-05"))
    cellv = lambda row, i: row.strip().strip("|").split(" | ")[i].strip()      # noqa: E731
    check("待办「谁：本人」：主体写我（模型给了老陈也不听）；模型给了「否决」→ 退回「状态」，行没丢", len(r1) == 1 and cellv(r1[0], 1) == "我" and cellv(r1[0], 3) == "状态", r1)
    check("退回类别要记一笔问题", any("L20261016-01" == rid and "不能用「否决」" in m and "退回「状态」" in m for _d, rid, m in r["problems"]), [m for _d, _r, m in r["problems"]])
    check("待办「谁：吴洋」：主体是吴洋页链接（脚本按 who 认人）；「决策」也退回「状态」", len(r2) == 1 and cellv(r2[0], 1) == "[[吴洋（名校硕士创业）人物与资料整理]]" and cellv(r2[0], 3) == "状态", r2)
    check("who 是几个名字连着的（赵工/商家发货）：拆开认，认出的写链接、其余原样；偏好退回状态；仍写进模型给的赵工页", len(r3) == 1 and cellv(r3[0], 1) == "[[赵工人物与资料整理]]/商家发货" and cellv(r3[0], 3) == "状态", r3)
    check("拆开后认出了一个，就不算没对上", "赵工/商家发货" not in r["unmatched"] and "商家发货" not in r["unmatched"], list(r["unmatched"]))
    check("不做了的待办带上为什么（账本最后一条同状态的说明）", cellv(r1[0], 5) == "不做了：本人说只是嘴上提了一下<!--pr:L20261016-01-->", r1)
    _cn = W.close_note
    long_ = {"status": "dropped", "history": [{"status": "dropped", "note": "本人答：旧站是自己的中转站，每 7 天自动有额度，不用续费，按原计划 10-18 05:00 切回，另外这一句是为了凑够六十个字以上看会不会在逗号处断开。"}]}
    check("说明太长在 60 字内最后一个逗号处断开，不留半句、不加省略号", _cn(long_) == "本人答：旧站是自己的中转站，每 7 天自动有额度，不用续费，按原计划 10-18 05:00 切回" and "…" not in _cn(long_), _cn(long_))
    check("没有同状态的说明就只写状态词", _cn({"status": "done", "history": [{"status": "open", "note": "新"}]}) == "", "")
    check("who 对着多页（老刘）：主体写原名、记没对上；页面按模型给的人写（老陈页）", len(r4) == 1 and cellv(r4[0], 1) == "老刘" and "老刘" in r["unmatched"], r4)
    check("待办能用的类别（付款）保留；who=本人时主体是我（模型给卢祥也不听）", len(r5) == 1 and cellv(r5[0], 3) == "付款" and cellv(r5[0], 1) == "我", r5)
    d1 = rows_of(w.read(DECP), "D20261014-01")
    check("「决定」行仍可以用「否决」", len(d1) == 1 and cellv(d1[0], 3) == "否决", d1)
    st = json.load(open(W.state_path()))
    check("state 里待办的类别也是退回后的（没有决策、否决、偏好）", all(v["category"] in W.TODO_CATS for v in st["records"].values() if v["kind"] == "todo"), {k: v["category"] for k, v in st["records"].items() if v["kind"] == "todo"})
    check("归属缓存的键带版本号（提示词改版旧缓存失效）", all(k.endswith("|v" + W.ATTR_VER) for k in st["attr_cache"]), list(st["attr_cache"])[:2])
    prompt = w.calls[0]
    check("提示词里每条决定带 所属事件（标题+结果）、涉及（群名、对象）、来源", "所属事件：培训取消退款转介（结果：取消并退钱）｜涉及（群名、对象，原文）：老陈｜来源：录音" in prompt)
    check("提示词写明待办只能用 7 个类别、拿不准就不归、待办的主体由脚本定", "category 只能从这 7 个里选：承诺、状态、付款、交付、账号权限、风险、其他" in prompt and "拿不准就不归" in prompt and "主体由脚本按账本定" in prompt)
    rep = open(r["reports"][-1], encoding="utf-8").read()
    check("报告里有「归属一览」表：每条决定和待办的类别、主体、人、项目", "## 归属一览" in rep and "| L20261016-03 | 状态 | 赵工/商家发货 | 赵工 | 无 | 否 |" in rep and "| D20261014-01 | 否决 | 我 | 老陈 | AI 线下培训 | 否 |" in rep, rep[rep.find("## 归属一览"):][:600])
    check("报告里待办写明 类别、主体、谁(账本)、人、项目", "｜状态｜主体：赵工/商家发货｜谁(账本)：赵工/商家发货｜" in rep and "人：赵工；项目：无；非私事；写到：wiki/people/赵工人物与资料整理.md" in rep, "")
    # 配置：归属这一步换成 sonnet（项目页别的会话要读，归错了会误导）
    cfg = json.load(open(os.path.join(os.path.dirname(W.__file__), "llm_config.json"), encoding="utf-8"))["steps"]["writeback"]
    check("llm_config.json 里 writeback 一步是 sonnet / high / 1 美元（10-17 分档：写回写进知识库，归属错了会一直留着，不降到 haiku）", cfg["model"] == "sonnet" and cfg["effort"] == "high" and cfg["budget_usd"] == 1 and cfg["tools"] == [], cfg)


def test_decision_anchor_lost():
    """10-20：决策账本主表的锚点被别人换成空行，写回取第一个锚点就静默写进了后面的「回填」老表。现在按「## 事件账本」一节找表，锚点补回去。"""
    row = "| 2026-10-19 18:24 | 我 | 新的决定 | 决策 | [[2026-10-19 个人记录]] 18:24 无原话 | 已定<!--pr:D20261019-01--> | 新 |"
    lost = PAGE_DECISIONS.replace("## 事件账本\n\n<!-- event-ledger:v1 -->\n", "## 事件账本\n\n\n", 1)
    check("（准备）主表锚点确实去掉了", lost.count("<!-- event-ledger:v1 -->") == 1)
    after, notes, problems = W.edit_decision_page(lost, {"upsert": {"D20261019-01": row}})
    main, other = after.split("## 其他说明", 1)
    check("锚点丢了：新行写进「事件账本」主表，不写进后面的表", row in main and row not in other, notes)
    check("锚点丢了：主表锚点补回在表头上面", "## 事件账本\n\n<!-- event-ledger:v1 -->\n" + H in after, after[:400])
    check("锚点丢了：记一条问题", any("锚点" in m for _r, m in problems), problems)
    check("锚点丢了：指纹不变（补锚点不算写到标记外面）", W.fingerprint(lost) == W.fingerprint(after))
    after2, _n, problems2 = W.edit_decision_page(PAGE_DECISIONS, {"upsert": {"D20261019-01": row}})
    check("锚点在：照常写主表、不报问题", row in after2.split("## 其他说明", 1)[0] and not problems2, problems2)
    nosec = PAGE_DECISIONS.replace("## 事件账本", "## 账本", 1)
    after3, _n, _p = W.edit_decision_page(nosec, {"upsert": {"D20261019-01": row}})
    check("没有「事件账本」一节：退回第一个锚点", row in after3.split("## 其他说明", 1)[0])


def test_who_bracket_qualifier():
    """第 4 条（2026-10-21）：待办账本「谁」写成「阿梅（大概）」这类带不确定括号的，认不出人，写回报告里「人：无」、行没写进人物页。
    现在认人前先去掉表示不确定的括号限定语（clean_who），去掉后认得出的，按这个人归；「张三（客户）」这种身份/备注括号不动。"""
    import types
    AN = "wiki/people/阿梅人物与资料整理.md"
    # ---- 1 clean_who 本身：去哪些、不去哪些
    cw = getattr(W, "clean_who", None)
    check("括号限定语：W.clean_who 存在", callable(cw))
    if callable(cw):
        for raw in ("阿梅（大概）", "阿梅(大概)", "阿梅（可能）", "阿梅(可能)", "阿梅（？）", "阿梅(?)", "阿梅（疑似）", "阿梅（应该是）", "阿梅（也许）", "阿梅（好像）",
                    "阿梅（似乎）", "阿梅（待确认）", "阿梅（不确定）", "阿梅（猜）", "阿梅（大概是他）", "阿梅 （大概）", "阿梅（大概)", "阿梅（大概）（可能）", "阿梅（大概（可能））"):
            check(f"括号限定语去掉：{raw} → 阿梅", cw(raw) == "阿梅", cw(raw))
        check("括号限定语：前面是多个名字也只去括号（赵工/商家发货（可能） → 赵工/商家发货）", cw("赵工/商家发货（可能）") == "赵工/商家发货", cw("赵工/商家发货（可能）"))
        check("括号限定语：括号里是推测、前面是带备注的名字（张三（客户）（大概））只去推测那一个", cw("张三（客户）（大概）") == "张三（客户）", cw("张三（客户）（大概）"))
        for keep in ("张三（客户）", "蒋鹏～", "某某(Sub2API)", "吴洋（名校硕士创业）", "本人", "我", "林知", "赵工/商家发货", "token 陆静宇-抖音", "阿梅", "", "AI（会话甲）"):
            check(f"真名/身份备注不误伤：{keep!r} 原样不动", cw(keep) == keep, cw(keep))
        check("括号限定语：去掉后什么都不剩（只有一个「（待确认）」）就原样返回，不变成空（空会被当成「本人」）", cw("（待确认）") == "（待确认）" and cw("（？）") == "（？）", (cw("（待确认）"), cw("（？）")))
        check("括号限定语：空、None 不报错", cw("") == "" and cw(None) == "")
    # ---- 2 People.resolve 入口：带括号限定语和不带的认成同一个人；备注括号照旧
    w0 = World("who_resolve")
    write(os.path.join(w0.vault, AN), PAGE_SIMPLE.format(name="阿梅"))
    P = W.People(w0.vault, CARDS, WECHAT)
    base = P.resolve("阿梅")
    check("（准备）阿梅有人物页，直接认得出", base["status"] == "ok" and base["file"] == "阿梅人物与资料整理.md", base)
    for raw in ("阿梅（大概）", "阿梅(大概)", "阿梅（可能）", "阿梅（？）", "阿梅(?)", "阿梅（疑似）", "阿梅（应该是）"):
        r = P.resolve(raw)
        check(f"认人：{raw} 和阿梅是同一页", r["status"] == "ok" and r["file"] == base["file"], r)
    check("认人：吴洋（名校硕士创业）（人物卡别名，括号是备注）照旧认出吴洋页", P.resolve("吴洋（名校硕士创业）")["file"] == "吴洋（名校硕士创业）人物与资料整理.md", P.resolve("吴洋（名校硕士创业）"))
    check("认人：老陈（客户）不会因为括号被当成老陈（备注括号不去，页名规矩也不认）", P.resolve("老陈（客户）")["status"] != "ok", P.resolve("老陈（客户）"))
    check("认人：张三（大概）本来就没有张三这个人 → 还是没对上", P.resolve("张三（大概）")["status"] == "none", P.resolve("张三（大概）"))
    # ---- 3 端到端：假模型一律不归人（persons=[]），账本「谁」带括号 → 脚本按「谁」把人补进 persons
    w = World("who_hedge")
    write(os.path.join(w.vault, AN), PAGE_SIMPLE.format(name="阿梅"))
    texts = {"L20261016-11": "阿梅明天把成熟号一天产出分布给本人", "L20261016-12": "阿梅周五回成熟号的数据", "L20261016-13": "阿梅下周给一份账号清单", "L20261016-14": "阿梅说他晚点回话",
             "L20261016-15": "阿梅接的那个单子", "L20261016-16": "阿梅整理的素材", "L20261016-17": "整理桌面", "L20261016-18": "张三的客户单", "L20261016-19": "那边的转账进度",
             "L20261016-20": "阿梅二号的事", "L20261016-21": "阿梅三号的事", "L20261016-22": "整理书架", "L20261016-23": "李四的事"}
    whos = {"L20261016-11": "阿梅（大概）", "L20261016-12": "阿梅(大概)", "L20261016-13": "阿梅（可能）", "L20261016-14": "阿梅（？）", "L20261016-15": "阿梅(?)", "L20261016-16": "阿梅（疑似）",
            "L20261016-17": "本人", "L20261016-18": "张三（客户）", "L20261016-19": "吴洋", "L20261016-20": "阿梅（大概）", "L20261016-21": "阿梅（大概）", "L20261016-22": "本人（大概）",
            "L20261016-23": "李四（可能）"}
    w.set_ledger([lt(w, i, text=texts[i], who=whos[i], status="open") for i in texts])
    w.attr_rules.append(lambda iid, text, a: {"L20261016-20": {"persons": ["阿梅"]}, "L20261016-21": {"persons": ["老陈"]}}.get(iid))
    r = w.run(["2026-10-16"])
    recs = json.load(open(W.state_path()))["records"]
    rep = open(r["reports"][-1], encoding="utf-8").read()
    an_txt = w.read(AN)
    cellv = lambda row, i: row.strip().strip("|").split(" | ")[i].strip()      # noqa: E731
    for i in ("L20261016-11", "L20261016-12", "L20261016-13", "L20261016-14", "L20261016-15", "L20261016-16"):
        check(f"{i}（谁：{whos[i]}）：记录里 persons = [阿梅]、写到阿梅页", recs[i]["persons"] == ["阿梅"] and recs[i]["person_pages"] == [AN], (recs[i]["persons"], recs[i]["person_pages"]))
        rr = rows_of(an_txt, i)
        check(f"{i}：阿梅页里有这一行，主体是阿梅页链接", len(rr) == 1 and cellv(rr[0], 1) == "[[阿梅人物与资料整理]]", rr)
    lines = rep.split("\n")
    k = next(n for n, l in enumerate(lines) if l.startswith("  - L20261016-11 "))
    check("报告：谁(账本) 仍照账本原样写（阿梅（大概）），人写阿梅、写到阿梅页（不再是「人：无」）",
          "谁(账本)：阿梅（大概）｜" in lines[k] and "人：阿梅；项目：无；非私事；写到：" + AN in lines[k + 1], lines[k:k + 2])
    check("报告：归属一览表里人那一列是阿梅", "| L20261016-11 | 承诺 | 阿梅（大概） | 阿梅 | 无 | 否 |" in rep, "")
    check("阿梅、阿梅（大概）都不在「没对上的人」里", "阿梅" not in "".join(r["unmatched"]), list(r["unmatched"]))
    check("给模型看的提示词里，「谁」是去掉括号后的阿梅（没有「谁：阿梅（大概）」）", all("谁：阿梅（" not in c and "谁：阿梅(" not in c for c in w.calls) and any("谁：阿梅｜" in c for c in w.calls), "")
    check("归属缓存里存的还是模型原话（persons 为空），补人只发生在记录上、不改缓存", all(v["persons"] == [] for k2, v in json.load(open(W.state_path()))["attr_cache"].items() if k2.startswith("L20261016-11|")), "")
    # 不该动的
    check("谁：本人 → 主体我、persons 空、不补", recs["L20261016-17"]["subject"] == "我" and recs["L20261016-17"]["persons"] == [] and recs["L20261016-17"]["rows"] == {}, recs["L20261016-17"]["persons"])
    check("谁：本人（大概） → 也当本人：主体我、不补人", recs["L20261016-22"]["subject"] == "我" and recs["L20261016-22"]["persons"] == [], (recs["L20261016-22"]["subject"], recs["L20261016-22"]["persons"]))
    check("谁：吴洋（没括号）、模型没归人 → 行为不变：persons 仍空（只对带括号限定语的补）", recs["L20261016-19"]["persons"] == [] and recs["L20261016-19"]["rows"] == {}, recs["L20261016-19"]["persons"])
    check("模型已经给了阿梅 → 不重复（persons=[阿梅]，阿梅页只一行）", recs["L20261016-20"]["persons"] == ["阿梅"] and len(rows_of(an_txt, "L20261016-20")) == 1, recs["L20261016-20"]["persons"])
    check("模型给了别的人（老陈）→ 听模型的，不往里加阿梅", recs["L20261016-21"]["persons"] == ["老陈"] and not rows_of(an_txt, "L20261016-21"), recs["L20261016-21"]["persons"])
    check("谁：张三（客户）（身份备注）：括号原样留在主体里，没对上的人里记的也是原名，不补人",
          recs["L20261016-18"]["persons"] == [] and "张三（客户）" in r["unmatched"] and "张三" not in r["unmatched"], (recs["L20261016-18"]["persons"], list(r["unmatched"])))
    check("谁：李四（可能）（没有李四这个人）：不补人，没对上的人里记原样", recs["L20261016-23"]["persons"] == [] and "李四（可能）" in r["unmatched"], (recs["L20261016-23"]["persons"], list(r["unmatched"])))
    # 再跑一遍：字节不变
    snap = w.snapshot()
    w.run(["2026-10-16"])
    check("补人之后连跑第二次：wiki 字节不变", w.snapshot() == snap)
    # ---- 4 auto_person 路径：名字用去掉括号后的，和不带括号的合成一个人
    it = lambda i, who: {"id": i, "kind": "todo", "day": "2026-10-16", "who": who}      # noqa: E731
    good = {i: {"persons": [], "subject": "我"} for i in ("A1", "A2", "A3", "A4", "A5")}
    w1 = World("who_auto")                                        # 这套里没有阿梅的页
    stub = types.SimpleNamespace(people=W.People(w1.vault, CARDS, WECHAT))
    got = W.Run.auto_candidates(stub, [it("A1", "阿梅（大概）"), it("A2", "阿梅"), it("A3", "新来的人（可能）"), it("A4", "本人（大概）"), it("A5", "赵工/新来的人（大概）")], good)
    check("auto_person 候选：阿梅（大概）和阿梅合成一个「阿梅」，ids 两条都在", "阿梅" in got and got["阿梅"]["ids"] == ["A1", "A2"] and "阿梅（大概）" not in got, {k: v["ids"] for k, v in got.items()})
    check("auto_person 候选：新来的人（可能）用去掉括号的名字「新来的人」", "新来的人" in got and "新来的人（可能）" not in got and got.get("新来的人", {}).get("src") == {"who"}, list(got))
    check("auto_person 候选：本人（大概）不算人；赵工/新来的人（大概）认出赵工就整条不算没对上", "本人" not in got and got.get("新来的人", {}).get("ids") == ["A3"], {k: v["ids"] for k, v in got.items()})
    write(os.path.join(w1.vault, AN), PAGE_SIMPLE.format(name="阿梅"))
    stub2 = types.SimpleNamespace(people=W.People(w1.vault, CARDS, WECHAT))
    got2 = W.Run.auto_candidates(stub2, [it("A1", "阿梅（大概）"), it("A2", "阿梅")], good)
    check("auto_person 候选：阿梅有页了，阿梅（大概）不再算没对上的人", got2 == {}, list(got2))


# ================================================================ person_facts（别人的近况 F 行 + 日页人物链接）
DAYPAGE_TMPL = """---
type: journal
title: "{day} 个人记录"
status: auto
---

# {day} 个人记录

## 主线

- 一条主线。

## 人

- 10:00–10:30　**老陈**（确定）：聊培训
- 14:00–14:20　**赵工**（大概）：聊 Mac mini

## 杂项

- 杂项一条。
"""

WX_SUMMARY = """# 微信线摘要 {day}（覆盖到 24:00）

## 概况
- 今天微信一般。

## 逐人（共 4 个会话；候选决定 1 条、候选待办 1 条）

### 吴洋-名校硕士创业（私聊，16 条，本人 7 条）
会话标识：备注「吴洋-名校硕士创业」｜昵称「x」｜会话ID `wxid_testperson22`
**1. 时间和对象**：11:20–11:40，吴洋；原料 `微信/原料/{day}/chats/吴洋.json`
**2. 发生了什么**：吴洋说他下周去一家做数据分析的创业公司上班，月薪一万二。本人说先转钱给他。
**3. 候选决定**：
- 本人决定转钱给吴洋｜原话「我把钱转给他先周转一下」
**4. 候选待办和提醒**：
- [本人] 转账给吴洋
**5. 出现的人**：
- 吴洋｜与人物卡一致｜确定
**6. 拿不准的地方**：
- 无
**7. 可能和别的线有关的线索**：
- 吴洋入职新公司的线索只在这里出现过一次

### 方来（私聊，5 条，本人 2 条）
会话标识：备注「方来」｜会话ID `wxid_zl`
**1. 时间和对象**：20:00–20:20，方来
**2. 发生了什么**：方来说自己上周搬到了天府新区，租了一套两居室，房租三千二。
**5. 出现的人**：
- 方来｜确定
**6. 拿不准的地方**：
- 房租数字是语音转写

### 小吴（私聊，3 条，本人 1 条）
会话标识：备注「小吴」
**1. 时间和对象**：21:00–21:10，小吴
**2. 发生了什么**：小吴说他最近在备考一级建造师，每天复习到十一点。

### 某某交流群（群聊，30 条，本人 3 条）
**1. 时间和对象**：09:00–23:00，某某交流群
**2. 发生了什么**：群里在聊模型额度，没有具体的人的近况。
"""

# 假模型默认给 10-16 的三条近况（material 里都有对应原文）
FACTS_1016 = [
    {"person": "吴洋", "time": "11:28", "category": "状态", "text": "吴洋下周去一家做数据分析的创业公司入职，月薪一万二", "quote": "下周去一家做数据分析的创业公司上班，月薪一万二", "src": "微信 11:20",
     "confidence": "确定", "aliases": ["换工作"]},
    {"person": "赵工", "time": "14:00", "category": "承诺", "text": "赵工说她买的 Mac mini 周三到货", "quote": "她的 Mac mini 周三到货", "src": "录音 14:00", "confidence": "确定", "aliases": []},
    {"person": "方来", "time": "", "category": "风险", "text": "方来感冒发烧三天，已经去医院输液", "quote": "感冒发烧三天，已经去医院输液", "src": "微信", "confidence": "大概", "aliases": []},
]


@contextlib.contextmanager
def facts(on=True, auto=False, profile=False):
    """临时把 person_facts 开关指到一份临时的 features.json（开或关），并清掉环境变量 SKEL_FEATURES；出来时还原。测试不依赖真文件里这个开关现在是开是关。
    auto = auto_person，profile = person_profile（默认都不写这个键 = 关）。"""
    old_path, old_env = FEAT.PATH, os.environ.pop("SKEL_FEATURES", None)
    tmp = os.path.join(TMP, f"features-{int(bool(on))}{int(bool(auto))}{int(bool(profile))}.json")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        json.dump({"person_facts": bool(on), **({"auto_person": True} if auto else {}), **({"person_profile": True} if profile else {})}, f)
    FEAT.PATH = tmp
    try:
        yield
    finally:
        FEAT.PATH = old_path
        if old_env is not None:
            os.environ["SKEL_FEATURES"] = old_env


class FactWorld(World):
    """World + 日页（10-14、10-16 有「## 人」，10-15 没有）+ 微信逐人摘要（10-16）+ 10-16 综合里有近况的原文；假模型的近况回答放 fact_out。"""

    def build_wiki(self):
        super().build_wiki()
        for day, tmpl in (("2026-10-14", DAYPAGE_TMPL), ("2026-10-15", DAYPAGE_TMPL.replace("## 人\n\n- 10:00–10:30　**老陈**（确定）：聊培训\n- 14:00–14:20　**赵工**（大概）：聊 Mac mini\n\n", "")),
                          ("2026-10-16", DAYPAGE_TMPL)):
            write(os.path.join(self.vault, DAYPAGE_DIR, f"{day} 个人记录.md"), tmpl.format(day=day))

    def build_tl(self):
        super().build_tl()
        self.wx_dir = os.path.join(self.dir, "微信摘要")
        write(os.path.join(self.wx_dir, "2026-10-16.md"), WX_SUMMARY.format(day="2026-10-16"))
        d = os.path.join(self.und, "2026-10-16", "05b_综合.json")
        doc = core.load_json(d)
        doc["threads"][0].update(who="吴洋、赵工", time="11:20–14:30",
                                 summary="吴洋说他下周去一家做数据分析的创业公司上班，月薪一万二；赵工说她的 Mac mini 周三到货。",
                                 steps=[{"time": "11:28", "text": "吴洋说下周入职新公司。"}, {"time": "14:00", "text": "赵工提到 Mac mini 的到货时间。"}])
        doc["misc"] = ["方来感冒发烧三天，已经去医院输液。", "14:21 来电自称备案核查员，要续费，身份没核实。"]
        doc["people"] = [{"when": "10:00–10:30", "who": "老陈", "confidence": "确定", "basis": "声纹 0.8"}, {"when": "07:28–08:09", "who": "无真人，是外放", "confidence": "确定", "basis": "抖音外放"}]
        put(d, doc)
        self.fact_out["2026-10-16"] = [dict(f) for f in FACTS_1016]
        # 微信原始消息（10-16）：吴洋那句原话在 11:28:40（所以吴洋那条近况的证据是「原文核到」）；方来的会话里没有感冒那句（那条只在综合里，证据是「据整理摘要」）；广告会话、文件传输助手、本人没说过话的群都不该给模型
        self.raw_dir = os.path.join(self.dir, "微信原料")
        self.put_chat("2026-10-16", "吴洋.json", "吴洋-名校硕士创业", [("11:20:05", "吴洋-名校硕士创业", "text", "在吗"), ("11:28:40", "吴洋-名校硕士创业", "text", "下周去一家做数据分析的创业公司上班，月薪一万二"),
                                                                    ("11:30:02", "me", "text", "恭喜哇")])
        self.put_chat("2026-10-16", "方来.json", "方来", [("20:01:00", "方来", "text", "今天天气不错"), ("20:03:00", "me", "text", "是啊")])
        self.put_chat("2026-10-16", "霸王餐.json", "外卖红包助手", [("09:00:00", "外卖红包助手", "text", "领红包领红包领红包领红包")], ad=True)
        self.put_chat("2026-10-16", "文件传输助手.json", "文件传输助手", [("09:10:00", "me", "text", "记一下明天要买的东西牛奶鸡蛋")], ctype="filehelper")
        self.put_chat("2026-10-16", "旁观群.json", "旁观群", [("09:20:00", "路人甲", "text", "群里有人说他下个月要去深圳出差"), ("09:21:00", "路人乙", "text", "好的收到")], ctype="group", n_me=0)
        self.put_chat("2026-10-16", "交流群.json", "某某交流群", [("09:30:00", "群友甲", "text", "我昨天刚把工作辞了准备自己干"), ("09:31:00", "me", "text", "加油")], ctype="group", n_me=1)
        # 录音转写（10-16）：05b 里「10:00–10:30 老陈（确定）」的窗口给模型，「11:00–11:10 王姐（猜的）」和无真人的不给；窗口里 media（外放）的句子不给
        write(os.path.join(self.und, "2026-10-16", "blocks", "B01.material.md"),
              "# 块 B01 材料 · 2026-10-16 09:50:00–11:10:00\n- 格式：`时:分:秒 [说话人号·谁·本人分/老陈分·时长·标记] 文字`\n\n══ 段 S1000 开始 10:00:00–10:30:00 环境录音，公司，全段 4 句\n"
              "10:05:10 [S1·他人·本0.31/何0.82] 我下个月搬到高新区去住，房子已经租好了\n10:05:20 [S1·他人·本0.31/何0.82] 搬家的时候可能要请假两天\n10:05:30 [S2·本人·本0.70/何0.30] 好的没问题\n"
              "10:06:00 [S3·他人·本0.20/何0.30·media] 外放的广告声音不应该给模型看\n══ 段 S1000 结束\n"
              "══ 段 S1100 开始 11:00:00–11:10:00 环境录音\n11:02:00 [S1·他人·本0.31/何0.40] 猜的窗口里的话也不应该给模型看到\n══ 段 S1100 结束\n")
        d = os.path.join(self.und, "2026-10-16", "05b_综合.json")
        doc = core.load_json(d)
        doc["people"].append({"when": "11:00–11:10", "who": "王姐", "confidence": "猜的", "basis": "女声"})
        put(d, doc)

    def put_chat(self, day, fname, name, msgs, ctype="private", n_me=None, ad=False):
        """写一个微信原始消息会话。msgs = [(HH:MM:SS, 谁（me=本人）, kind, 文字)]；时刻按东八区算成时间戳。"""
        y, mo, dd = map(int, day.split("-"))
        out = []
        for k, (hms, who, kind, text) in enumerate(msgs, 1):
            h, m_, s_ = map(int, hms.split(":"))
            out.append({"id": k, "svr": k, "ts": int(dt.datetime(y, mo, dd, h, m_, s_, tzinfo=W.CST).timestamp()), "from": who, "uid": who, "kind": kind, "text": text})
        chat = {"username": "x", "name": name, "nick": name, "remark": name, "type": ctype, "n": len(out), "n_me": n_me if n_me is not None else sum(1 for m in out if m["from"] == "me"),
                "messages": out, "day": day}
        write(os.path.join(self.raw_dir, day, "chats", fname), json.dumps(chat, ensure_ascii=False))
        mp = os.path.join(self.raw_dir, day, "manifest.json")
        man = core.load_json(mp, None) or {"day": day, "ad_excluded": []}
        if ad:
            man["ad_excluded"].append({"name": name, "raw": fname})
        put(mp, man)

    def activate(self):
        super().activate()
        os.environ["SKEL_WB_WECHAT_SUMMARY"] = self.wx_dir
        os.environ["SKEL_WB_WECHAT_RAW"] = self.raw_dir

    def run(self, days, **kw):
        self.activate()
        return super().run(days, **kw)

    def edit_doc(self, day, fn):
        d = os.path.join(self.und, day, "05b_综合.json")
        doc = core.load_json(d)
        fn(doc)
        put(d, doc)


DAYPAGE_DIR = "wiki/reflections/个人记录"
DAY16 = f"{DAYPAGE_DIR}/2026-10-16 个人记录.md"
DAY15 = f"{DAYPAGE_DIR}/2026-10-15 个人记录.md"
DAY14 = f"{DAYPAGE_DIR}/2026-10-14 个人记录.md"
L_START, L_END = "<!-- personal-record:people-links:start -->", "<!-- personal-record:people-links:end -->"


def frows(text):
    return [l for l in text.split("\n") if l.startswith("|") and re.search(r"<!--pr:F\d{8}-\d+-->", l)]


def cells_of(row):
    return [c.strip() for c in row.strip().strip("|").split(" | ")]


def problems_of(r, key=""):
    return [m for _d, _r, m in r["problems"] if key in m]


def strip_block(text):
    """去掉日页里我们的链接块（三行）后的全文。"""
    out, skip = [], False
    for ln in text.split("\n"):
        if ln.strip() == L_START:
            skip = True
        if not skip:
            out.append(ln)
        if ln.strip() == L_END:
            skip = False
    return "\n".join(out)


# ---------------------------------------------------------------- 17 近况：写入、重跑替换、编号、行格式、现在块
def test_facts_write_and_rerun():
    w = FactWorld("f1")
    with facts(True):
        r = w.run(["2026-10-16"])
        check("F：处理了 10-16、没出错", r["ok"] and r["days_ok"] == ["2026-10-16"], r.get("error"))
        check("F：近况这一步只问了模型 1 次（所有人一起问）", len(w.fact_prompts) == 1, len(w.fact_prompts))
        px = w.fact_prompts[0]
        check("F：提示词里有人名清单、已登记的决定、材料；微信小节去掉了候选决定/待办/线索/会话 id",
              "吴洋｜别名" in px and "===== 已经登记的决定和待办" in px and "[D20261016-01]" in px and "吴洋说他下周去一家做数据分析的创业公司上班" in px
              and "我把钱转给他先周转一下" not in px and "转账给吴洋" not in px and "入职新公司的线索只在这里" not in px and "wxid_testperson22" not in px and "声纹 0.8" in px and "无真人" not in px, px[:300])
        check("F：微信「## 逐人」每个小节都在（含群聊），概况一节不在", "### 方来（私聊" in px and "### 某某交流群（群聊" in px and "今天微信一般" not in px)
        check("F：材料里有「微信原始消息」（私聊带时刻、发言人、本人；群只给本人说过话的）和「录音原文」（只给 确定/大概 的窗口，不给 media 句子和「猜的」窗口）；广告会话、文件传输助手、旁观群都没给",
              "===== 微信原始消息" in px and "【微信私聊：吴洋-名校硕士创业｜共 3 条，本人 1 条】" in px and "11:28:40 吴洋-名校硕士创业：下周去一家做数据分析的创业公司上班，月薪一万二" in px and "11:30:02 本人：恭喜哇" in px
              and "【微信群：某某交流群｜本人说过 1 条】" in px and "09:30:00 群友甲：我昨天刚把工作辞了准备自己干" in px
              and "领红包" not in px and "牛奶鸡蛋" not in px and "旁观群" not in px and "去深圳出差" not in px
              and "===== 录音原文" in px and "10:05:10 [S1·他人] 我下个月搬到高新区去住，房子已经租好了" in px and "10:05:30 [S2·本人] 好的没问题" in px and "外放的广告声音" not in px and "猜的窗口" not in px, px[-1800:])
        xt, lt_, zt = w.read(XUYI), w.read(LAIXIN), w.read(ZHANGLAI)
        fx, fl, fz = frows(xt), frows(lt_), frows(zt)
        check("F：三条近况各写到对应人物页（吴洋、赵工、方来），编号按时刻排：11:28→01、14:00→02、无时刻→03",
              len(fx) == 1 and len(fl) == 1 and len(fz) == 1 and "<!--pr:F20261016-01-->" in fx[0] and "<!--pr:F20261016-02-->" in fl[0] and "<!--pr:F20261016-03-->" in fz[0], (fx, fl, fz))
        c = cells_of(fx[0])
        check("F 行格式：七列、时间带时刻、主体是页链接、类别、证据（日页链接+时刻+原文前 20 字）、状态「近况」+编号、别名",
              len(c) == 7 and c[0] == "2026-10-16 11:28" and c[1] == "[[吴洋（名校硕士创业）人物与资料整理]]" and c[2] == "吴洋下周去一家做数据分析的创业公司入职，月薪一万二" and c[3] == "状态"
              and c[4] == "[[2026-10-16 个人记录]] 微信 11:28「" + "下周去一家做数据分析的创业公司上班，月薪一万二"[:20] + "」" and c[5] == "近况<!--pr:F20261016-01-->" and c[6] == "换工作", c)
        cz = cells_of(fz[0])
        check("F 行：只在整理摘要里找得到的（方来）→ 证据不加「」，写「微信（据整理摘要）」；没有时刻的只写日期；confidence 大概 → 状态列「近况（大概）」",
              cz[0] == "2026-10-16" and cz[4] == "[[2026-10-16 个人记录]] 微信（据整理摘要）" and cz[5] == "近况（大概）<!--pr:F20261016-03-->" and cz[3] == "风险", cz)
        check("F 行：承诺类（赵工），摘要里的话 + 模型写的来源「录音 14:00」→ 证据「录音 14:00（据整理摘要）」", cells_of(fl[0])[3] == "承诺" and cells_of(fl[0])[4] == "[[2026-10-16 个人记录]] 录音 14:00（据整理摘要）", fl[0])
        check("F 行：原文里核到的（吴洋）时刻取消息的时刻（11:28:40 → 11:28），不是模型报的；原话是微信消息文字", cells_of(fx[0])[0] == "2026-10-16 11:28" and "「下周去一家做数据分析的创业公司上班" in cells_of(fx[0])[4])
        nb = xt.split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
        check("现在块：多一段「近况」，一行一条（MM-DD HH:MM 正文，日页链接，行编号）", "- 近况：\n  - 10-16 11:28 吴洋下周去一家做数据分析的创业公司入职，月薪一万二，[[2026-10-16 个人记录]]<!--pr:F20261016-01-->" in nb, nb)
        check("现在块：近况在「最近 7 天定的」之后", nb.index("最近 7 天定的") < nb.index("- 近况："))
        zb = zt.split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
        check("现在块：大概的近况带「（大概）」；没有决定和待办的人只有「最近 7 天没有…」+ 近况", "（大概）" in zb and "- 最近 7 天没有新的决定和挂着的事。" in zb and "- 近况：" in zb, zb)
        # 重跑：字节不变、不再问模型
        snap1, st1 = w.snapshot(), json.load(open(W.state_path()))
        n_attr = len(w.calls)
        r2 = w.run(["2026-10-16"])
        check("F 重跑：wiki 所有页字节完全一样", w.snapshot() == snap1)
        check("F 重跑：材料没变，近况不再问模型、归属也不再问", len(w.fact_prompts) == 1 and len(w.calls) == n_attr, (len(w.fact_prompts), len(w.calls)))
        check("F 重跑：没有页被改", not [p["rel"] for p in r2["pages"] if p["changed"]], [p["rel"] for p in r2["pages"] if p["changed"]])
        st2 = json.load(open(W.state_path()))
        check("F state：fact_days 记了这天的编号，fact_cache 有一条缓存；F 记录和 D/L 记录一起在 records 里（kind=fact）",
              st2["fact_days"]["2026-10-16"]["ids"] == ["F20261016-01", "F20261016-02", "F20261016-03"] and len(st2["fact_cache"]) == 1
              and st2["records"]["F20261016-01"]["kind"] == "fact" and st2["records"]["F20261016-01"]["person_pages"] == [XUYI] and st1["records"] == st2["records"])
        # 材料变了（综合里多一条杂项）→ 指纹变，重新问；回答不变时页面也不变
        w.edit_doc("2026-10-16", lambda d: d["misc"].append("多一条杂项"))
        w.run(["2026-10-16"])
        check("F 材料变了：重新问 1 次；回答没变，F 行没变（按编号替换成同样的行）", len(w.fact_prompts) == 2 and [frows(w.read(p)) for p in (XUYI, LAIXIN, ZHANGLAI)] == [fx, fl, fz])
        # 事件索引读得出 F 行
        idx = load_vault_mod("wiki_event_index")
        if idx is None:
            print("跳过 事件索引核对（没有作者知识库里的 wiki_event_index.py）")
        else:
            import pathlib
            res = idx.scan_vault(pathlib.Path(w.vault))
            mine = [e for e in res.events if "<!--pr:F" in e["status"]]
            check("事件索引：读出了 3 条 F 行，没有违规，类别都在词表里，实体是这个人的个人记录账本", len(mine) == 3 and not [v for v in res.violations if "<!--pr:F" in v["content"]] and all(e["category"] in idx.CATEGORY_VOCAB for e in mine)
                  and all("个人记录·" in e["heading_entity"] for e in mine), (len(mine), res.violations[:2]))
        # 往期不受影响：D 行照常
        check("F 和 D/L 在同一张表里：吴洋页里 D 行还在", rows_of(xt, "D20261016-03") and rows_of(w.read(XUYI), "D20261016-03"))


# ---------------------------------------------------------------- 18 少了删旧行、全没了
def test_facts_shrink():
    w = FactWorld("f2")
    with facts(True):
        w.run(["2026-10-16"])
        before_d = {rid: rows_of(w.read(p), rid) for rid, p in (("D20261016-03", XUYI), ("D20261016-02", HEQI))}
        # 回答变了：只剩第一条，且文字改了（材料也变一下让指纹变）
        w.edit_doc("2026-10-16", lambda d: d["misc"].append("材料变了一下"))
        new1 = dict(FACTS_1016[0], text="吴洋下周入职一家做数据分析的创业公司")
        w.fact_out["2026-10-16"] = [new1]
        r = w.run(["2026-10-16"])
        xt = w.read(XUYI)
        check("F 少了：吴洋页那一行按编号替换成新文字、没有重复编号", len(frows(xt)) == 1 and "吴洋下周入职一家做数据分析的创业公司" in frows(xt)[0] and "<!--pr:F20261016-01-->" in frows(xt)[0])
        check("F 少了：多出来的旧 F 行（赵工、方来）从页里删掉", not frows(w.read(LAIXIN)) and not frows(w.read(ZHANGLAI)))
        check("F 少了：state 里只剩一条、fact_days 更新", json.load(open(W.state_path()))["fact_days"]["2026-10-16"]["ids"] == ["F20261016-01"] and "F20261016-02" not in json.load(open(W.state_path()))["records"])
        check("F 少了：报告里写了删掉的编号", "删掉旧行的：F20261016-02、F20261016-03" in open(r["reports"][-1], encoding="utf-8").read())
        check("F 少了：D/L 行一行没动", {rid: rows_of(w.read(p), rid) for rid, p in (("D20261016-03", XUYI), ("D20261016-02", HEQI))} == before_d)
        zb = w.read(ZHANGLAI).split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0] if "personal-record:now:start" in w.read(ZHANGLAI) else ""
        check("F 少了：没有近况的人，现在块里不再有「近况」这一段", "近况" not in zb, zb)
        # 全没了
        w.edit_doc("2026-10-16", lambda d: d["misc"].append("材料又变了"))
        w.fact_out["2026-10-16"] = []
        w.run(["2026-10-16"])
        check("F 全没了：所有 F 行都删了，页里没有残留编号", all(not frows(w.read(p)) and "pr:F2026" not in w.read(p) for p in (XUYI, LAIXIN, ZHANGLAI)))
        check("F 全没了：吴洋页的 D 行还在、账本块还在", rows_of(w.read(XUYI), "D20261016-03") and "personal-record:ledger:start" in w.read(XUYI))


# ---------------------------------------------------------------- 19 代码核对：不信模型
def test_facts_validation():
    w = FactWorld("f3")
    base = FACTS_1016[0]
    sec_other = {"person": "赵工", "time": "11:30", "category": "状态", "text": "赵工下周去数据分析公司上班", "quote": "他下周去一家做数据分析的创业公司上班", "src": "微信", "confidence": "确定"}      # 原文在吴洋小节/综合 T1 里；T1 的涉及里有赵工 → 不触发核对提示
    w.edit_doc("2026-10-16", lambda d: d["misc"].extend(["小吴说他备考一级建造师。", "王姐说她换了新工位在三楼。", "老刘说他要去北京出差。", "邹老师说他要去上海。", "卢祥今年二十八岁在成都买了房子。",
                                                      "卢祥说他的猫叫阿黄，今年三岁，养了两年。", "卢祥说他每周三晚上去游泳，一次一个半小时。", "卢祥说他下个月换手机，预算四千左右。", "卢祥说他最近在学吉他，每天练一小时。",
                                                      "卢祥说他的验证码 482913 发给了客服。"]))
    out = [
        dict(base, text=base["text"] + "。"),                                                                              # 合格（末尾的句号会去掉）
        dict(base, person="方来", quote="这一句材料里根本没有的话呀", text="方来编出来的事"),                                    # quote 找不到
        dict(base, person="不存在的人", text="某人的事", quote="下周去一家做数据分析的创业公司上班"),                            # 不在名单
        dict(base, person="小吴", text="小吴备考一级建造师", quote="小吴说他备考一级建造师"),                              # 名单里有，没有人物页
        dict(base, person="王姐", text="王姐换了新工位在三楼", quote="王姐说她换了新工位在三楼"),                                # 只有候选页
        dict(base, person="老刘", text="老刘要去北京出差", quote="老刘说他要去北京出差"),                                        # 多页
        dict(base, person="方来", category="决策", text="方来感冒发烧三天", quote="感冒发烧三天，已经去医院输液"),               # 类别在总词表里但近况不能用 → 退回状态
        dict(base, person="赵工", category="乱写", text="赵工乱写类别", quote="她的 Mac mini 周三到货"),                         # 类别不在词表 → 丢
        dict(base, person="赵工", text="赵工说她……", quote="她的 Mac mini 周三到货"),                                          # 省略号 → 丢
        dict(base, person="林知", text="本人自己的事", quote="下周去一家做数据分析的创业公司上班"),                            # 本人 → 丢
        dict(base, person="赵工", text="账号先不定，打包发给老陈听看法", quote="她的 Mac mini 周三到货"),                         # 和 D 重复 → 丢
        dict(base, person="方来", text="方来说下周", quote="下周"),                                                           # quote 太短 → 丢
        dict(base, person="卢祥", text="卢祥的猫叫阿黄今年三岁", quote="卢祥说他的猫叫阿黄，今年三岁，养了两年"),
        dict(base, person="卢祥", text="卢祥每周三晚上去游泳", quote="卢祥说他每周三晚上去游泳，一次一个半小时"),
        dict(base, person="卢祥", text="卢祥下个月换手机", quote="卢祥说他下个月换手机，预算四千左右"),
        dict(base, person="卢祥", text="卢祥最近在学吉他", quote="卢祥说他最近在学吉他，每天练一小时"),
        dict(base, person="卢祥", text="卢祥今年二十八岁在成都买了房子", quote="卢祥今年二十八岁在成都买了房子"),                 # 第 5 条 → 超 4 条丢
        dict(base, person="卢祥", text="卢祥的验证码是 482913", quote="卢祥说他的验证码 482913 发给了客服"),                       # 同一人已满 4 条 → 也算超；用下面单独的 world 测敏感值
        dict(base, person="吴洋", text="吴洋入职新公司", quote="下周去一家做数据分析的创业公司上班"),                            # 同一页同一段原文已经写过 → 丢
        dict(base, person="方来", time="25:99", category="其他", text="方来住在天府新区", quote="方来说自己上周搬到了天府新区，租了一套两居室", confidence="随便写"),   # 时间不合法 → 空；confidence 不认 → 大概
        dict(sec_other, person="赵工", quote="租了一套两居室，房租三千二", text="赵工的房租三千二"),                                              # 原文在方来小节里，赵工一次都没出现 → 照写但记核对提示
    ]
    w.fact_out["2026-10-16"] = out
    with facts(True):
        r = w.run(["2026-10-16"])
        texts = {ln: 1 for p in (XUYI, LAIXIN, ZHANGLAI, CUIXIANG) for ln in frows(w.read(p))}
        ev = lambda p: [cells_of(x) for x in frows(w.read(p))]      # noqa: E731
        check("核对：合格的写了；吴洋页只有 1 行（同页同段原文重复的丢）", len(ev(XUYI)) == 1 and ev(XUYI)[0][2] == base["text"], ev(XUYI))
        check("核对：quote 在材料里找不到 → 整条丢、问题清单写明", not any("编出来" in c[2] for p in (ZHANGLAI,) for c in ev(p)) and problems_of(r, "原文片段在材料里找不到"), problems_of(r, "找不到"))
        check("核对：人名不在名单 → 丢，列进「没对上的人」（not_in_list）", r["unmatched"].get("不存在的人", {}).get("status") == "not_in_list", r["unmatched"].get("不存在的人"))
        check("核对：名单里有但没有人物页（小吴）、只有候选页（王姐）、多页（老刘）→ 丢，列进「没对上的人」",
              r["unmatched"].get("小吴", {}).get("status") == "none" and r["unmatched"].get("王姐", {}).get("status") == "candidate_only" and r["unmatched"].get("老刘", {}).get("status") == "multi",
              {k: v["status"] for k, v in r["unmatched"].items()})
        check("核对：没对上的人的页没有被写，也没新建页", not os.path.exists(os.path.join(w.vault, "wiki/people/小吴人物与资料整理.md")) and not os.path.exists(os.path.join(w.vault, "wiki/people/王姐人物与资料整理.md")))
        zl = ev(ZHANGLAI)
        check("核对：类别「决策」近况不能用 → 退回「状态」并记一笔；类别「乱写」整条丢", any(c[2] == "方来感冒发烧三天" and c[3] == "状态" for c in zl) and problems_of(r, "已退回「状态」") and problems_of(r, "类别「乱写」不在词表里"), zl)
        check("核对：text 里有省略号 → 丢；写的是本人 → 丢；和当天 D 重复 → 丢；quote 太短 → 丢",
              problems_of(r, "text 里有省略号") and problems_of(r, "写的是本人自己的事") and problems_of(r, "和这天已登记的决定或待办重复") and problems_of(r, "太短"), [m for m in problems_of(r, "近况被丢")][:12])
        check("核对：每人每天最多 4 条（卢祥 5+ 条只写了 4 条），超的丢并记原因", len(ev(CUIXIANG)) == 4 and problems_of(r, "超过每人每天 4 条"), ev(CUIXIANG))
        zz = [c for c in zl if "天府新区" in c[2]]
        check("核对：时间不合法 → 当没有时刻（只写日期、证据里没有时刻）；confidence 不认 → 按「大概」", zz and zz[0][0] == "2026-10-16" and "近况（大概）" in zz[0][5] and zz[0][3] == "其他", zz)
        lx = ev(LAIXIN)
        check("核对提示：原文片段所在小节里一次都没出现这个人 → 照写，但问题清单里记一条「核对提示」", any("房租三千二" in c[2] for c in lx) and problems_of(r, "核对提示"), problems_of(r, "核对提示"))
        src_txt = "吴洋说他下周去一家做数据分析的创业公司上班，月薪一万二。"
        mk = lambda t, kind="sum": W.make_unit("x", kind, "", "", [("", t)])      # noqa: E731
        check("核对：quote 里的标点、全半角、大小写、空白和材料不一样也找得到，存进账本的是材料里的原样片段（不是模型写的）",
              W.find_quote(W.qnorm("下周去一家做数据分析的创业公司上班,月薪一万二 ")[0], [mk(src_txt)])[0] == "下周去一家做数据分析的创业公司上班，月薪一万二")
        # 不跨小节拼接
        a, b = "甲小节的结尾是今天天气", "乙小节的开头是很好出门"
        check("核对：quote 不能跨小节拼起来", W.find_quote(W.qnorm("今天天气很好出门")[0], [mk(a), mk(b)])[0] is None)
    # 敏感值
    w2 = FactWorld("f3b")
    w2.edit_doc("2026-10-16", lambda d: d["misc"].append("卢祥说他的验证码 482913 发给了客服。"))
    w2.fact_out["2026-10-16"] = [dict(base, person="卢祥", text="卢祥把验证码 482913 发给了客服", quote="卢祥说他的验证码 （敏感值不写） 发给了客服")]      # 模型看到的材料里验证码已经换掉了，quote 抄的是换掉以后的
    with facts(True):
        r2 = w2.run(["2026-10-16"])
    cx = w2.read(CUIXIANG)
    check("敏感值：text、quote 里的验证码换成「（敏感值不写）」并记问题，页里没有 482913", "482913" not in cx and "敏感值不写" in cx and problems_of(r2, "扫到验证码"), problems_of(r2, "扫到"))
    check("敏感值：材料里的验证码在发给模型之前就换掉了", all("482913" not in p for p in w2.fact_prompts))


# ---------------------------------------------------------------- 20 模型调用失败：旧的留着，下次补
def test_facts_call_failure():
    w = FactWorld("f4")
    with facts(True):
        w.fact_fail = 3                              # 这天的近况连试 3 次都失败
        r = w.run(["2026-10-16"])
        check("F 调用失败：重试 3 次后放弃，D/L 照常写（决策账本有行），F 行没写", len(w.fact_prompts) == 3 and not frows(w.read(XUYI)) and all_pr_rows(w.read(DECP)), len(w.fact_prompts))
        st = json.load(open(W.state_path()))
        check("F 调用失败：fact_days 标 incomplete、attempts=1；问题清单写明", st["fact_days"]["2026-10-16"]["incomplete"] is True and st["fact_days"]["2026-10-16"]["attempts"] == 1 and problems_of(r, "人物近况调用失败"))
        r2 = w.run(["2026-10-17"])                   # 另一天的夜里：上次没写成的 10-16 自动一起补
        check("F 下个晚上：未完成的天自动补上，近况写进去、incomplete 清掉", len(frows(w.read(XUYI))) == 1 and json.load(open(W.state_path()))["fact_days"]["2026-10-16"]["incomplete"] is False, r2["days_ok"])
        # 已有 F 行时又失败：旧的留着
        w.edit_doc("2026-10-16", lambda d: d["misc"].append("材料变了"))
        w.fact_fail = 3
        w.run(["2026-10-16"])
        check("F 已有行时调用失败：旧的 F 行留着，不删", len(frows(w.read(XUYI))) == 1 and len(frows(w.read(LAIXIN))) == 1)
        # 不合法的 JSON
        w2 = FactWorld("f4b")
        w2.fact_raw = "这不是 JSON"
        with facts(True):
            r3 = w2.run(["2026-10-16"])
        check("F 回答不是合法 JSON：重试后放弃，不写、记问题", not frows(w2.read(XUYI)) and problems_of(r3, "人物近况调用失败"))
        w3 = FactWorld("f4c")
        w3.fact_raw = json.dumps({"facts": "不是数组"})
        with facts(True):
            r4 = w3.run(["2026-10-16"])
        check("F 回答里 facts 不是数组：当失败处理", not frows(w3.read(XUYI)) and problems_of(r4, "没有 facts 数组"))
        # 方式 B：等心跳会话回答——D/L 照写，近况下次补，不占「最多 3 个晚上」
        from skel import llm as LLM
        w4 = FactWorld("f4d")

        def pending_ask(prompt, cwd):
            if FACT_MARK in prompt:
                raise LLM.AgentPending("writeback_facts", "k123", "/tmp/x.request.md")
            return World.ask(w4, prompt, cwd)
        with facts(True):
            r5 = W.run(["2026-10-16"], today="2026-10-17", ask=pending_ask, sleep=lambda s: None)
        st5 = json.load(open(W.state_path()))
        check("F 等心跳会话回答（file 后端）：D/L 照写、F 没写；pending 里记着请求；退出码语义（pending 非空）；这天近况标未完成、attempts 不增加",
              all_pr_rows(w4.read(DECP)) and not frows(w4.read(XUYI)) and r5["pending"] and st5["fact_days"]["2026-10-16"] == {**st5["fact_days"]["2026-10-16"], "incomplete": True, "attempts": 0}
              and problems_of(r5, "等心跳会话回答"), (r5["pending"], st5["fact_days"]))
        with facts(True):
            r6 = w4.run(["2026-10-16"])               # 会话答了（这里是假模型直接答）：补上
        check("F 会话答了以后重跑：近况补写、incomplete 清掉", len(frows(w4.read(XUYI))) == 1 and json.load(open(W.state_path()))["fact_days"]["2026-10-16"]["incomplete"] is False)


# ---------------------------------------------------------------- 21 开关关：和改前逐字节一样
# 金标准：用改前的 writeback.py（skel/writeback.py 加近况之前的版本）在下面这套假世界上跑出来的指纹。
# 假世界（World/FactWorld 的页面、综合、账本）改了就要重新生成：用改前的代码跑 test_facts_off_identical，把打印出来的「（指纹）」贴过来。
# 2026-10-22 晚归属缓存键加了项目对照表指纹（m…），state 里的键变了、wiki 和报告不变，金标准随之更新（原值 e77a69e9…）。
# 假世界里的名字换成虚构名后重新生成过一次：先用没有近况功能的 writeback.py 在换名后的假世界上跑，wiki 25 个文件、报告都逐字节一样，
# state 只差归属缓存键的 m… 指纹（上一条说的那次改动），再取新代码开关关时的指纹。
GOLD_OFF_SHA = "8fed87933f5b200110d949143d14688f6e23bef7ddbc1d318f72de171ab485e7"


def off_fingerprint(w, r):
    """一次运行产物的指纹：wiki 所有页 + state（去掉时间戳）+ 报告（去掉运行时间和临时路径）。开关关时必须和改前的代码跑出来的一样。"""
    h = hashlib.sha256()
    for rel, b in sorted(w.snapshot().items()):
        h.update(rel.encode() + b"\0" + b + b"\0")
    st = json.load(open(W.state_path()))
    for d in st["days"].values():
        d["ran_at"] = ""
    st.pop("updated", None)
    st["last_run"].pop("at", None)
    for pg in st["pages"].values():          # pages[*].first 取决于 records 字典的插入顺序（来自集合的遍历顺序，每次进程不同，改前的代码就这样），不比
        pg.pop("first", None)
    h.update(json.dumps(st, sort_keys=True, ensure_ascii=False).encode())
    rep = "\n".join(open(p, encoding="utf-8").read() for p in r["reports"])
    rep = re.sub(r"运行时间：[^\n]*", "运行时间：x", rep).replace(os.path.realpath(w.vault), "<VAULT>")
    h.update(rep.encode())
    return h.hexdigest()


def test_facts_off_identical():
    w = FactWorld("off")
    w.set_ledger([lt(w, "L20261016-02", text="和任勇聊报价，再定报价模板", who="本人", remind_on="2026-10-19"), lt(w, "L20261016-03", text="吴洋的账号转账", who="吴洋", status="waiting")])
    with facts(False):
        r = w.run(["2026-10-14..2026-10-16"])
        fp = off_fingerprint(w, r)
        st = json.load(open(W.state_path()))
        check("开关关：不问近况（假模型没收到过近况提示词）、state 里没有 fact_days / fact_cache、没有 F 行、日页没动",
              not w.fact_prompts and "fact_days" not in st and "fact_cache" not in st and not any(frows(w.read(p)) for p in (XUYI, LAIXIN, ZHANGLAI, HEQI)) and "people-links" not in w.read(DAY16) + w.read(DAY14),
              (len(w.fact_prompts), list(st)))
        check("开关关：报告里没有「人物近况」", all("人物近况" not in open(p, encoding="utf-8").read() for p in r["reports"]) and "daypage" not in "".join(p["kind"] for p in r["pages"]))
        check("开关关：和改前的代码逐字节一样（wiki、state、报告的指纹 = 改前代码在同一套假世界上跑出来的）", fp == GOLD_OFF_SHA, fp)
        print("   （指纹）", fp)
    # 默认关：features.json 里没有这个键 = 关；环境变量/--features 能临时打开
    old_path, old_env = FEAT.PATH, os.environ.pop("SKEL_FEATURES", None)
    try:
        tmp = os.path.join(TMP, "features-nokey.json")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            json.dump({"edit": True, "auto_person": True}, f)
        FEAT.PATH = tmp
        check("开关：features.json 里没写 person_facts = 关", FEAT.person_facts_on() is False)
        FEAT.PATH = os.path.join(TMP, "不存在的文件.json")
        check("开关：文件不在 = 关", FEAT.person_facts_on() is False)
        os.environ["SKEL_FEATURES"] = "person_facts"
        check("开关：环境变量 SKEL_FEATURES=person_facts 临时打开", FEAT.person_facts_on() is True)
        os.environ.pop("SKEL_FEATURES")
        FEAT.set_cli("person_facts")
        check("开关：--features person_facts 认得（拼错的名字会报错）", FEAT.person_facts_on() is True)
        os.environ.pop("SKEL_FEATURES")
        try:
            FEAT.set_cli("person_fact")
            bad = False
        except SystemExit:
            bad = True
        check("开关：--features 拼错名字报错", bad)
        with open(os.path.join(os.path.dirname(os.path.abspath(FEAT.__file__)), "features.json"), encoding="utf-8") as f:
            real = json.load(f)
        check("真文件 skel/features.json 里 person_facts 是布尔值（2026-10-22 本人验收后打开）", isinstance(real.get("person_facts"), bool), real)
    finally:
        FEAT.PATH = old_path
        os.environ.pop("SKEL_FEATURES", None)
        if old_env is not None:
            os.environ["SKEL_FEATURES"] = old_env


# ---------------------------------------------------------------- 22 日页：「## 人」下面的人物页链接块
def test_daypage_links():
    w = FactWorld("dp")
    w.set_ledger([lt(w, "L20261016-02", text="方来的事要跟进", who="方来")])
    day16, day15, day14 = (w.read(p) for p in (DAY16, DAY15, DAY14))
    with facts(True):
        r = w.run(["2026-10-14..2026-10-16"])
        t16 = w.read(DAY16)
        want = ("人物页：[[青禾老陈人物与资料整理|青禾老陈]]、[[吴洋（名校硕士创业）人物与资料整理|吴洋]]、[[方来人物与资料整理|方来]]、[[赵工人物与资料整理|赵工]]")
        lines = t16.split("\n")
        h = lines.index("## 人")
        check("日页：「## 人」标题紧接着就是我们的块（开始标记、一行链接、结束标记），原来的空行和列表在块后面",
              lines[h + 1] == L_START and lines[h + 3] == L_END and lines[h + 2].startswith("人物页：") and lines[h + 4] == "" and lines[h + 5].startswith("- 10:00–10:30"), lines[h:h + 6])
        check("日页：链接 = 这天 D（老陈、吴洋）+ L（方来）+ F（吴洋、赵工、方来）的人物页 + 微信逐人里认得出的（吴洋、方来；小吴没页、群不是人），不重复，页名|显示名",
              lines[h + 2] == want, lines[h + 2])
        check("日页：只动了块里面——去掉块以后和原文一模一样（逐字节）", strip_block(t16) == day16, "")
        check("日页：块外指纹保险通过（指纹和原文一样）", W.fingerprint(t16) == W.fingerprint(day16))
        t14 = w.read(DAY14)
        check("日页 10-14：没有微信摘要文件 → 只用 D/L/F（老陈），记一笔；块外不变", "人物页：[[青禾老陈人物与资料整理|青禾老陈]]" in t14 and strip_block(t14) == day14 and problems_of(r, "微信逐人摘要文件不在"))
        check("日页 10-15 没有「## 人」标题：不写、页面一个字节不变，记一笔", w.read(DAY15) == day15 and problems_of(r, "日页里没有「## 人」标题"), problems_of(r, "标题"))
        check("日页：报告里写了人物链接那一行", "日页人物链接：人物页：[[青禾老陈人物与资料整理|青禾老陈]]" in open(r["reports"][-1], encoding="utf-8").read())
        # 两个人第一段名字一样：显示名各写全名
        os.makedirs(os.path.join(w.vault, "wiki/people"), exist_ok=True)
        write(os.path.join(w.vault, "wiki/people/吴洋-朋友人物与资料整理.md"), PAGE_SIMPLE.format(name="吴洋-朋友"))
        open(os.path.join(w.wx_dir, "2026-10-16.md"), "a", encoding="utf-8", newline="").write("\n### 吴洋-朋友（私聊，2 条，本人 1 条）\n**1. 时间和对象**：19:00–19:05，吴洋-朋友\n**2. 发生了什么**：说下班回家。\n")
        w.run(["2026-10-16"])
        t = w.read(DAY16)
        check("日页：两个页的第一段名字一样（吴洋、吴洋-朋友）→ 显示名写全名，不让两个链接看着是同一个人",
              "[[吴洋（名校硕士创业）人物与资料整理|吴洋（名校硕士创业）]]" in t and "[[吴洋-朋友人物与资料整理|吴洋-朋友]]" in t and "|吴洋]]" not in t, [l for l in t.split("\n") if l.startswith("人物页：")])
        os.remove(os.path.join(w.vault, "wiki/people/吴洋-朋友人物与资料整理.md"))
        w.run(["2026-10-16"])
        # 重跑：不变
        snap = w.snapshot()
        w.run(["2026-10-14..2026-10-16"])
        check("日页重跑：字节不变（块不会叠加）", w.snapshot() == snap and w.read(DAY16).count(L_START) == 1)
        # 手改块里面 → 被覆盖回来；块外别人的改动留着
        edited = w.read(DAY16).replace("人物页：", "人物页：（手改）").replace("杂项一条。", "杂项一条（别人改的）。")
        open(os.path.join(w.vault, DAY16), "w", encoding="utf-8", newline="").write(edited)
        w.run(["2026-10-16"])
        t = w.read(DAY16)
        check("日页：块里被手改的会被覆盖回来；块外别人的改动原样留着", "手改" not in t and "杂项一条（别人改的）。" in t and t.count(L_START) == 1)
        # 微信里多了个人 → 块里多一个链接
        open(os.path.join(w.wx_dir, "2026-10-16.md"), "a", encoding="utf-8", newline="").write("\n### 卢祥（私聊，2 条，本人 1 条）\n**1. 时间和对象**：22:00–22:05，卢祥\n**2. 发生了什么**：聊了两句。\n")
        w.run(["2026-10-16"])
        t = w.read(DAY16)
        check("日页：微信逐人摘要里多了个认得出的人 → 块里多一个链接，块外不变", "[[卢祥人物与资料整理|卢祥]]" in t and strip_block(t).replace("杂项一条（别人改的）。", "杂项一条。") == day16)
        # 这天什么人都没有：块已有就删掉
        w.fact_out["2026-10-16"] = []
        w.edit_doc("2026-10-16", lambda d: d.update(decisions=[]))
        w.set_ledger([])
        open(os.path.join(w.wx_dir, "2026-10-16.md"), "w", encoding="utf-8", newline="").write("# x\n\n## 逐人\n\n### 某某交流群（群聊，3 条，本人 1 条）\n**1. 时间和对象**：09:00\n")
        w.run(["2026-10-16"])
        check("日页：这天没有对上任何人 → 块删掉，块外不变", L_START not in w.read(DAY16) and w.read(DAY16).replace("杂项一条（别人改的）。", "杂项一条。") == day16)
    # 日页不存在
    w2 = FactWorld("dp2")
    os.remove(os.path.join(w2.vault, DAY16))
    with facts(True):
        r2 = w2.run(["2026-10-16"])
    check("日页文件不存在：不新建，记一笔，人物页照写", not os.path.exists(os.path.join(w2.vault, DAY16)) and any("页面不存在" in m for _d, _r, m in r2["problems"]) and frows(w2.read(XUYI)))
    # 日页换行符混用 / 标记不完整：不碰
    w3 = FactWorld("dp3")
    broken = w3.read(DAY16) + "\n" + L_START + "\n半截的块\n"
    open(os.path.join(w3.vault, DAY16), "w", encoding="utf-8", newline="").write(broken)
    with facts(True):
        r3 = w3.run(["2026-10-16"])
    check("日页标记不完整（只有开始）：不碰，记问题", w3.read(DAY16) == broken and any("标记不完整" in m for _d, _r, m in r3["problems"]))
    # 日页 CRLF
    w4 = FactWorld("dp4")
    crlf = w4.read(DAY16).replace("\n", "\r\n")
    open(os.path.join(w4.vault, DAY16), "w", encoding="utf-8", newline="").write(crlf)
    with facts(True):
        w4.run(["2026-10-16"])
    t4 = w4.read(DAY16)
    check("日页 CRLF：整页保持 CRLF，块写进去了", L_START in t4 and t4.count("\r\n") == t4.count("\n") and W.fingerprint(t4) == W.fingerprint(crlf))
    # 围栏里的「## 人」不算
    w5 = FactWorld("dp5")
    fenced = w5.read(DAY16).replace("## 人\n", "```\n## 人\n```\n\n## 别的\n", 1)
    open(os.path.join(w5.vault, DAY16), "w", encoding="utf-8", newline="").write(fenced)
    with facts(True):
        r5 = w5.run(["2026-10-16"])
    check("日页：代码围栏里的「## 人」不算标题 → 不写", w5.read(DAY16) == fenced and problems_of(r5, "没有「## 人」标题"))


# ---------------------------------------------------------------- 23 现在块的近况：最多 3 条、新的在上、30 天窗口
def test_facts_now_block():
    w = FactWorld("f5")
    topics = {"2026-10-14": ("吴洋说他周末去上海参加一个行业峰会", "吴洋周末去上海参加行业峰会"), "2026-10-15": ("吴洋说他刚买了一台新的笔记本电脑", "吴洋买了一台新笔记本电脑")}
    for d, (q, _t) in topics.items():
        w.edit_doc(d, lambda doc, q=q: doc["misc"].append(q + "。"))
    def one(d, hh):
        q, t = topics[d]
        return {"person": "吴洋", "time": hh, "category": "状态", "text": t, "quote": q, "src": "微信", "confidence": "确定"}
    w.fact_out["2026-10-14"] = [one("2026-10-14", "09:00")]
    w.fact_out["2026-10-15"] = [one("2026-10-15", "10:00")]
    with facts(True):
        w.run(["2026-10-14..2026-10-16"])
        nb = w.read(XUYI).split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
        items = [l.strip() for l in nb.split("\n") if l.startswith("  - ") and "pr:F" in l]
        check("现在块：吴洋 3 天各 1 条共 3 条，近况按时间新的在上", [re.match(r"- (\d\d-\d\d)", i).group(1) for i in items] == ["10-16", "10-15", "10-14"], items)
        # 再加一条（4 条）：现在块最多 3 条
        w.edit_doc("2026-10-16", lambda doc: doc["misc"].append("吴洋说他晚上要去看牙医。"))
        w.fact_out["2026-10-16"] = [dict(FACTS_1016[0]), {"person": "吴洋", "time": "20:00", "category": "状态", "text": "吴洋晚上去看牙医", "quote": "吴洋说他晚上要去看牙医", "src": "微信", "confidence": "确定"}]
        w.run(["2026-10-16"])
        nb = w.read(XUYI).split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
        items = [l.strip() for l in nb.split("\n") if l.startswith("  - ") and "pr:F" in l]
        check("现在块：近况最多 3 条（页上账本里有 4 条）", len(items) == 3 and len(frows(w.read(XUYI))) == 4 and items[0].startswith("- 10-16 20:00"), (len(items), items))
        # 30 天窗口：只往后跑到 11-20，10-14..10-16 的近况都超过 30 天了
        w.put_day("2026-11-20", [dec("一条别人的事", "09:00", "卢祥")])
        w.run(["2026-11-20"], today="2026-11-21")
        nb2 = w.read(XUYI).split("<!-- personal-record:now:start -->")[1].split("<!-- personal-record:now:end -->")[0]
        check("现在块：超过 30 天的近况不再出现，没有近况时整段「- 近况：」也没有；账本里的 F 行还在", "近况" not in nb2 and len(frows(w.read(XUYI))) == 4, nb2)


# ---------------------------------------------------------------- 23b 同一件事近几天又说一遍：不再写一行
def test_facts_prior_dup():
    w = FactWorld("f5b")
    w.edit_doc("2026-10-15", lambda doc: doc["misc"].append("吴洋说他下周去一家做数据分析的创业公司上班，月薪一万二。"))
    w.edit_doc("2026-10-14", lambda doc: doc["misc"].append("吴洋说他下周去一家做数据分析的创业公司上班，月薪一万二。"))
    w.fact_out["2026-10-14"] = [dict(FACTS_1016[0], time="09:00")]
    w.fact_out["2026-10-15"] = [dict(FACTS_1016[0], time="10:00", text="吴洋下周去一家做数据分析的创业公司入职，月薪是一万二")]      # 一天后又提了一遍，文字几乎一样
    with facts(True):
        r = w.run(["2026-10-14..2026-10-16"])
        rows = [cells_of(x) for x in frows(w.read(XUYI))]
        days = sorted(c[0][:10] for c in rows)
        check("近几天已经写过一样的事：10-14 写了，10-15、10-16 又说一遍的不再写（同一次运行里前一天刚算出来的也算）", days == ["2026-10-14"], days)
        check("近几天已经写过一样的事：问题清单写明原因（10-15、10-16 各一条）", len(problems_of(r, "近几天这个人页上已经写过一样的事")) == 2, problems_of(r, "近几天"))
        # 倒着补：先有 10-16，再补 10-14 —— 只和「更早的天」比，10-14 不会因为 10-16 已经写过而被丢
        w2 = FactWorld("f5c")
        w2.edit_doc("2026-10-14", lambda doc: doc["misc"].append("吴洋说他下周去一家做数据分析的创业公司上班，月薪一万二。"))
        w2.fact_out["2026-10-14"] = [dict(FACTS_1016[0], time="09:00")]
        w2.run(["2026-10-16"])
        w2.run(["2026-10-14"])
        d2 = sorted(cells_of(x)[0][:10] for x in frows(w2.read(XUYI)))
        check("倒着补 10-14：只和更早的天比，10-16 已经写过不影响它", d2 == ["2026-10-14", "2026-10-16"], d2)
        # 没对上的人的提示：只在近况里出现的人，不说 auto_person 会建
        r3 = FactWorld("f5d")
        r3.fact_out["2026-10-16"] = [dict(FACTS_1016[0], person="小吴", text="小吴在备考一级建造师", quote="小吴说他最近在备考一级建造师，每天复习到十一点")]
        out = r3.run(["2026-10-16"])
        rep = open(out["reports"][-1], encoding="utf-8").read()
        check("没对上的人：只在近况里出现的，提示写「近况不触发 auto_person」", "小吴：" in rep and "近况不触发 auto_person" in rep, "")


# ---------------------------------------------------------------- 24 dry-run
def test_facts_dry_run():
    w = FactWorld("f6")
    before = w.snapshot()
    with facts(True):
        r = w.run(["2026-10-16"], dry_run=True)
    check("F dry-run：wiki 一个字节都没动、state.json 没写（近况缓存也不落正式 state）", w.snapshot() == before and not os.path.exists(W.state_path()))
    out = r["out_dir"]
    after = open(os.path.join(out, "pages", XUYI.replace("/", "__") + ".after.md"), encoding="utf-8").read()
    check("F dry-run：吴洋页的「改后全文」里有 F 行，diff 文件只有新增行（没有删行）", "<!--pr:F20261016-01-->" in after and not [l for l in open(os.path.join(out, "pages", XUYI.replace("/", "__") + ".diff"), encoding="utf-8").read().split("\n") if l.startswith("-") and not l.startswith("---")])
    dayafter = open(os.path.join(out, "pages", DAY16.replace("/", "__") + ".after.md"), encoding="utf-8").read()
    check("F dry-run：日页「改后全文」里有人物链接块，块外和原文一样", L_START in dayafter and strip_block(dayafter) == w.read(DAY16))
    check("F dry-run：state 写在 dryrun 目录里，带近况缓存", "fact_cache" in json.load(open(os.path.join(out, "state.json"))))
    check("F dry-run：调了 1 次近况", len(w.fact_prompts) == 1)


# ---------------------------------------------------------------- 24b 原话：quote 先在微信原始消息和录音转写里核，摘要里才有的标「据整理摘要」
def test_facts_raw_evidence():
    w = FactWorld("f7")
    w.put_chat("2026-10-16", "方来.json", "方来", [
        ("20:09:35", "方来", "text", "我又找了个事情做"), ("20:09:36", "方来", "text", "帮别个带客人"), ("20:09:37", "方来", "voice", "[语音 5s] 18:00 到 21:00 三个小时一百块"),
        ("20:10:04", "me", "text", "之前还行，但是没得成效"), ("20:11:00", "方来", "text", "我这帮别个带客人一百块钱还是稳当")])
    base = dict(person="方来", time="", category="状态", confidence="确定", aliases=[], src="微信")
    w.fact_out["2026-10-16"] = [
        dict(base, text="方来又找了一份帮人带客人的活", quote="我又找了个事情做，帮别个带客人"),                                # 同一个人连发的两条 → 连着引；时刻取第一条的 20:09
        dict(base, text="方来每天 18 点到 21 点干活，三小时一百块", quote="18:00 到 21:00 三个小时一百块"),                    # 语音转写，去掉「[语音 5s]」前缀以后核
        dict(base, text="方来说这份活稳当", quote="帮别个带客人一百块钱还是稳当之前还行"),                                    # 这句拼了两处（中间隔着别人的消息）→ 原文里没有 → 丢
        dict(base, text="方来感冒发烧三天去了医院", quote="感冒发烧三天，已经去医院输液", category="风险", src="录音 12:00"),     # 只在综合里 → 据整理摘要；来源取模型写的「录音」
        dict(base, person="赵工", text="赵工下周去数据分析公司上班", quote="下周去一家做数据分析的创业公司上班"),           # 原话在吴洋的会话里，赵工一次没出现 → 照写，记核对提示
        dict(base, person="吴洋", text="吴洋下周去数据分析公司上班", quote="下周去一家做数据分析的创业公司上班", time="09:00"),   # 模型报的 09:00 不对，以消息时刻 11:28 为准
        dict(base, person="老陈", text="老陈下个月搬到高新区", quote="我下个月搬到高新区去住，房子已经租好了搬家的时候可能要请假两天", src="录音 10:05"),   # 录音里同一说话人号连着两句 → 原文
        dict(base, person="老陈", text="老陈说外放的广告", quote="外放的广告声音不应该给模型看"),                               # media（外放）的句子没给 → 丢
        dict(base, person="老陈", text="老陈的猜测", quote="猜的窗口里的话也不应该给模型看到"),                                 # 「猜的」窗口没给 → 丢
        dict(base, person="方来", text="方来在群里说辞了工作", quote="我昨天刚把工作辞了准备自己干"),                          # 群友甲的话，和方来无关；群里发言人不是方来 → 有原文，但名字对不上
    ]
    with facts(True):
        r = w.run(["2026-10-16"])
        zl = [cells_of(x) for x in frows(w.read(ZHANGLAI))]
        evo = lambda pre: [c[4] for c in zl if c[2].startswith(pre)]      # noqa: E731
        check("原话：同一个人连发的两条连着引 → 原文核到，证据写「微信 20:09「…」」（时刻 = 第一条消息）",
              evo("方来又找了一份") == ["[[2026-10-16 个人记录]] 微信 20:09「我又找了个事情做 帮别个带客人」"] and [c[0] for c in zl if c[2].startswith("方来又找")] == ["2026-10-16 20:09"], zl)
        check("原话：语音转写去掉「[语音 Ns]」前缀以后核到", evo("方来每天 18 点") == ["[[2026-10-16 个人记录]] 微信 20:09「18:00 到 21:00 三个小时一百」"], zl)
        check("原话：隔着别人消息拼起来的 quote → 原文里没有、摘要里也没有 → 整条丢", not any("稳当" in c[2] for c in zl) and problems_of(r, "原文片段在材料里找不到：「帮别个带客人一百块钱还是稳当之前还行」"), problems_of(r, "找不到"))
        check("原话：只在综合里找得到的 → 证据不加「」，写「录音（据整理摘要）」（来源词取模型写的），时刻为空就不写", evo("方来感冒发烧三天去") == ["[[2026-10-16 个人记录]] 录音（据整理摘要）"], zl)
        xy = [cells_of(x) for x in frows(w.read(XUYI))]
        check("原话：时刻取消息的 11:28，不是模型报的 09:00", any(c[0] == "2026-10-16 11:28" and c[4].startswith("[[2026-10-16 个人记录]] 微信 11:28「下周去一家做数据分析") for c in xy), xy)
        lx = [cells_of(x) for x in frows(w.read(LAIXIN))]
        check("原话在别人的会话里（赵工的事引了吴洋会话里的话）→ 照写，但问题清单记核对提示", any("赵工下周去数据分析公司上班" == c[2] for c in lx) and problems_of(r, "核对提示：原文片段所在的会话或小节里没有出现「赵工」"), problems_of(r, "核对提示"))
        check("原话：吴洋那条（话就在吴洋的会话里）没有核对提示", not [m for m in problems_of(r, "核对提示") if "吴洋下周" in m])
        hq = [cells_of(x) for x in frows(w.read(HEQI))]
        check("录音：05b 里「确定」窗口的转写给了模型；同一说话人号连着的两句连着引 → 证据「录音 10:05「…」」（时刻取句子的时刻）",
              len(hq) == 1 and hq[0][4] == "[[2026-10-16 个人记录]] 录音 10:05「我下个月搬到高新区去住，房子已经租好了」" and hq[0][0] == "2026-10-16 10:05", hq)
        check("录音：media 句子、「猜的」窗口的话没给模型 → 引了也找不到 → 丢", problems_of(r, "外放的广告声音") and problems_of(r, "猜的窗口里的话") and len(hq) == 1)
        check("群聊：只给本人说过话的群，发言人名字在每行里；群友的话 quote 能核到（原文），但名字对不上 → 记核对提示",
              any("辞了工作" in c[2] for c in zl) and problems_of(r, "核对提示：原文片段所在的会话或小节里没有出现「方来」") and len(problems_of(r, "核对提示")) >= 2)
        rep = open(r["reports"][-1], encoding="utf-8").read()
        check("报告：每条写明「原文核到」还是「据整理摘要」，材料统计（微信几个会话、录音几个窗口）",
              "原文核到：「我又找了个事情做 帮别个带客人」" in rep and "据整理摘要（摘要里的话：「感冒发烧三天，已经去医院输液」）" in rep and "来源：微信" in rep and "来源：录音" in rep, rep[rep.index("人物近况"):][:1500])
        # 材料变了（微信里多一条消息）→ 指纹变 → 重新问模型
        n0 = len(w.fact_prompts)
        w.run(["2026-10-16"])
        check("重跑：材料没变不再问", len(w.fact_prompts) == n0)
        w.put_chat("2026-10-16", "方来.json", "方来", [("20:09:35", "方来", "text", "我又找了个事情做"), ("20:09:36", "方来", "text", "帮别个带客人"), ("21:00:00", "方来", "text", "新的一句话")])
        w.run(["2026-10-16"])
        check("重跑：微信原始消息变了 → 材料指纹变 → 重新问 1 次", len(w.fact_prompts) == n0 + 1)
    # 没有原始消息目录：这一路跳过、记一笔，摘要那路照常
    w2 = FactWorld("f7b")
    shutil.rmtree(w2.raw_dir)
    with facts(True):
        r2 = w2.run(["2026-10-16"])
    check("没有微信原始消息目录：跳过这一路、问题清单写明；F 行照常写，证据全是「据整理摘要」",
          problems_of(r2, "微信原始消息目录不在") and len(frows(w2.read(XUYI))) == 1 and cells_of(frows(w2.read(XUYI))[0])[4] == "[[2026-10-16 个人记录]] 微信 11:28（据整理摘要）", cells_of(frows(w2.read(XUYI))[0])[4] if frows(w2.read(XUYI)) else "")
    # 来源没写：按所在小节定（微信摘要小节 → 微信）；综合里的才兜底「录音」并记一笔
    w3 = FactWorld("f7c")
    w3.fact_out["2026-10-16"] = [dict(FACTS_1016[2], src=""), dict(FACTS_1016[1], src="")]
    with facts(True):
        r3 = w3.run(["2026-10-16"])
    check("来源没写：方来（只在综合杂项里）兜底按「录音」记并记一笔；赵工（综合 T1）同", all(cells_of(x)[4].startswith("[[2026-10-16 个人记录]] 录音") and cells_of(x)[4].endswith("（据整理摘要）") for p in (ZHANGLAI, LAIXIN) for x in frows(w3.read(p))) and len(problems_of(r3, "没写清是微信、录音还是电脑")) == 2, problems_of(r3, "来源"))


def test_facts_raw_loaders():
    w = FactWorld("f8")
    day = "2026-10-20"
    long_msg = "长" * 500
    w.put_chat(day, "a.json", "甲", [(f"10:{i:02d}:00", "甲", "text", ("字" * 300) + f"第{i}条") for i in range(12)])
    w.put_chat(day, "b.json", "乙", [("11:00:00", "乙", "text", long_msg), ("11:01:00", "me", "text", "短"), ("11:02:00", "乙", "image", "[图片]"), ("11:03:00", "乙", "transfer", "[转账] 100"), ("11:04:00", "乙", "system", "[系统] 撤回"),
                                     ("11:05:00", "乙", "text", "\u200b"), ("11:06:00", "乙", "voice", "[语音 3s] 验证码 482913 你记一下")])
    w.put_chat(day, "c.json", "丙群", [("12:00:00", "丁", "text", "群里的话要保留这一条"), ("12:01:00", "me", "text", "我说过话")], ctype="group")
    w.put_chat(day, "d.json", "戊", [("13:00:00", "戊", "text", "排在后面的私聊也要给")])
    blocks, units, notes = W.load_wechat_raw(w.raw_dir, day, cap_total=3000, cap_chat=1200)
    txt = "\n".join(blocks)
    check("原始消息：私聊在前、群在后（同类里本人说得多的在前）", [b.split("｜")[0] for b in blocks] == ["【微信私聊：乙", "【微信私聊：甲", "【微信私聊：戊", "【微信群：丙群"][:len(blocks)], [b.split("｜")[0] for b in blocks])
    check("原始消息：一个会话超过上限只给前面的，写明后面还有几条；备注里记一笔", "这个会话后面还有" in txt and any("只给了前" in n and "甲" in n for n in notes), notes)
    check("原始消息：一条消息最多 400 字，超的后面写「（后略）」，单元里也只有前 400 字（核对只认给出去的）", "……（后略）" in txt and "长" * 400 in txt and "长" * 401 not in txt and [len(u["text"]) for u in units if u["label"] == "微信·乙"][0] == 400, "")
    check("原始消息：图片、转账、系统消息、空消息不给；语音去掉前缀；敏感值换掉", "[图片]" not in txt and "[转账]" not in txt and "撤回" not in txt and "482913" not in txt and "乙（语音转写）：验证码 （敏感值不写）" in txt, txt[-400:])
    ja = [u for u in units if u["label"] == "微信·甲"]
    check("原始消息：同一个人连着发的合成一个单元（甲给了 3 条 → 一个单元三段）；每段的时刻按东八区（10:00、10:01、10:02）", len(ja) == 1 and ja[0]["text"].count("\n") == 2 and [h for _o, h in ja[0]["starts"]] == ["10:00", "10:01", "10:02"], [(u["text"][:3], u["starts"]) for u in ja])
    ts = [u for u in units if u["label"] == "微信·丙群"]
    check("原始消息：群里每个发言人一个单元，ctx 里有群名和发言人", [u["ctx"] for u in ts] == ["丙群 丁", "丙群 本人"], [u["ctx"] for u in ts])
    # 总量上限：后面的会话整个不给
    b2, u2, n2 = W.load_wechat_raw(w.raw_dir, day, cap_total=700, cap_chat=1200)
    check("原始消息：总量到上限后，剩下的会话整个不给并记一笔", any("因总长度上限没给" in n for n in n2) and sum(len(u["text"]) for u in u2) <= 700 + 20, n2)
    # 录音
    doc = core.load_json(os.path.join(w.und, "2026-10-16", "05b_综合.json"))
    b3, u3, n3 = W.load_recording(os.path.join(w.und, "2026-10-16"), doc)
    check("录音：只给「确定/大概」且是和人对话的窗口里、非 media 的句子；说话人号连着的合成一个单元",
          len(b3) == 1 and "老陈（确定）" in b3[0] and "外放的广告" not in b3[0] and [u["text"].count("\n") for u in u3] == [1, 0], (b3, [u["text"] for u in u3]))
    doc2 = {"people": [{"when": "10:00–10:30", "who": "无真人，是外放", "confidence": "确定"}, {"when": "10:00–10:30", "who": "来电者自称核查员", "confidence": "大概"}, {"when": "10:00–10:30", "who": "本人自语", "confidence": "确定"}]}
    check("录音：无真人、自称、自语的窗口不给；没有窗口返回空", W.load_recording(os.path.join(w.und, "2026-10-16"), doc2) == ([], [], []))
    b4, u4, n4 = W.load_recording(os.path.join(w.und, "2026-10-16"), doc, cap_total=900, cap_window=900)
    check("录音：目录不在 → 备注写明", W.load_recording(os.path.join(w.und, "没有这天"), doc)[2] and "录音转写目录不在" in W.load_recording(os.path.join(w.und, "没有这天"), doc)[2][0])


# ---------------------------------------------------------------- 25 零件：微信摘要解析、归一、行编号
def test_facts_parts():
    names = [n for n, _h, _b in W.parse_wechat_people(WX_SUMMARY.format(day="2026-10-16"))]
    check("解析微信逐人摘要：名字取标题第一个括号之前，概况一节不算，群也在", names == ["吴洋-名校硕士创业", "方来", "小吴", "某某交流群"], names)
    check("解析微信逐人摘要：没有「## 逐人」返回空", W.parse_wechat_people("# x\n\n## 概况\n- a\n") == [])
    kept = W.wx_keep_blocks(W.parse_wechat_people(WX_SUMMARY.format(day="2026-10-16"))[0][2])
    check("微信小节只留 1、2、5、6 块，去掉会话标识、候选决定、候选待办、线索", "**1. 时间和对象**" in kept and "**2. 发生了什么**" in kept and "**5. 出现的人**" in kept and "**6. 拿不准的地方**" in kept
          and "候选决定" not in kept and "候选待办" not in kept and "线索" not in kept and "会话标识" not in kept, kept)
    check("微信小节：没有加粗标题的小节整节保留（只去会话标识）", W.wx_keep_blocks("会话标识：x\n随便写的一段\n第二行") == "随便写的一段\n第二行")
    n1, ix = W.qnorm("A，B：「Ｃ」 d１２")
    check("归一：NFKC、只留字母数字汉字、小写，下标指回原串", n1 == "abcd12" and [("A，B：「Ｃ」 d１２")[i] for i in ix] == ["A", "B", "Ｃ", "d", "１", "２"], (n1, ix))
    check("行编号：ROW_ID_RE 认 F 行", W.row_id("| x |<!--pr:F20261016-03--> |") == "F20261016-03" and W.row_id("| x |<!--pr:D20261016-03--> |") == "D20261016-03" and W.row_id("<!--pr:X20261016-03-->") == "")
    from skel import query as Q
    check("query.py：F 行不当决定也不当待办（类别写「承诺」也是「其他」），D、L 照旧", Q.kind_of("F20261016-01", "承诺") == "其他" and Q.kind_of("F20261016-01", "状态") == "其他"
          and Q.kind_of("D20261016-01", "决策") == "决定" and Q.kind_of("L20261016-01", "状态") == "待办" and Q.kind_of("", "承诺") == "待办")
    rows = [f"| 2026-10-16 11:00 | 我 | a | 决策 | e | 已定<!--pr:D20261016-01--> | |", f"| 2026-10-16 09:00 | 我 | b | 决策 | e | 已定<!--pr:D20261016-02--> | |"]
    row = "| 2026-10-16 10:00 | x | f | 状态 | e | 近况<!--pr:F20261016-01--> | |"
    check("F 行和 D/L 行按时间倒序混排", W.insert_pos(rows, row) == 1)
    # 现有块里已有 F 行的页：块外内容不变（指纹把 F 行当块里的东西）
    text = "# 页\n\n正文。\n"
    new, _n, _p = W.edit_person_page(text, {"short": "页", "ledger": {"upsert": {"F20261016-01": row}, "delete": set(), "known": set(), "archived": lambda _r: False}, "now": None})
    check("edit_person_page：F 行写进新建的账本块，块外不变", "<!--pr:F20261016-01-->" in new and W.fingerprint(new) == W.fingerprint(text))
    rn = W.render_now_block("2026-10-17", "2026-10-16", [], [], [], ["10-16 11:28 某事，[[x]]<!--pr:F20261016-01-->"])
    check("render_now_block：facts 为空时和改前一样、有 facts 才多一段", W.render_now_block("2026-10-17", "2026-10-16", [], [], []) == W.render_now_block("2026-10-17", "2026-10-16", [], [], [], None) and "- 近况：" in rn and "- 近况：" not in "\n".join(W.render_now_block("2026-10-17", "2026-10-16", [], [], [])))


# ================================================================ 2026-10-22 第三轮：近况走 auto_person、长录音挑片段、人物页档案块
def reg_row(pid, name, kind="person", aliases=(), relation="", wiki_main=None, wechat=(), status="确认"):
    return {"id": pid, "name": name, "kind": kind, "aliases": list(aliases), "asr_variants": [], "relation": relation, "wechat": list(wechat), "contact_ids": [],
            "wiki_main": wiki_main, "merged_stems": [], "status": status, "first_seen": "2026-10-01", "sources": {"relation": "测试"}}


def write_registry(vault, rows):
    write(os.path.join(vault, "data", "people", "registry.jsonl"), "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")


GUZHONGGUO = "wiki/people/尹忠国人物与资料整理.md"
BAOFENGYU = "wiki/people/小吴人物与资料整理.md"
REG_PATH = "data/people/registry.jsonl"


class RegFactWorld(FactWorld):
    """FactWorld + 名册（尹忠国在名册里但没有人物页；小吴在微信人名对照里但名册没有；小林同；星河公司是人物卡里的机构名）+ 这几个人的微信原始消息 / 综合里的话。"""

    def build_wiki(self):
        super().build_wiki()
        write_registry(self.vault, [
            reg_row("p-0001", "林知", kind="self", wiki_main=DECP), reg_row("p-0004", "老陈", aliases=["陈哥"], wiki_main=HEQI),
            reg_row("p-0025", "吴洋", aliases=["吴洋（名校硕士创业）"], wiki_main=XUYI), reg_row("p-0026", "赵工", wiki_main=LAIXIN), reg_row("p-0015", "方来", wiki_main=ZHANGLAI),
            reg_row("p-0030", "卢祥", wiki_main=CUIXIANG), reg_row("p-0090", "尹忠国", relation="测试里的一个朋友", wiki_main=None)])

    def build_tl(self):
        super().build_tl()
        put(os.path.join(self.tl, "people.json"), {"说明": "x", "people": CARDS + [{"name": "星河公司"}]})
        put(os.path.join(self.dir, "人名对照.json"), {**WECHAT, "w5": {"name": "小林", "remark": "", "nick": "小林", "type": "private"}})
        self.edit_doc("2026-10-16", lambda d: d["misc"].append("小林说他刚升了部门经理。"))
        self.put_chat("2026-10-16", "尹忠国.json", "尹忠国", [("21:30:00", "尹忠国", "text", "我下个月要从成都搬到杭州去上班了"), ("21:31:00", "me", "text", "好的")])
        self.put_chat("2026-10-16", "小吴.json", "小吴", [("21:05:00", "小吴", "text", "我最近在备考一级建造师，每天复习到十一点")])
        self.put_chat("2026-10-16", "星河.json", "星河公司", [("19:00:00", "星河公司", "text", "我们公司下个月搬到高新区新办公室"), ("19:01:00", "me", "text", "好")])
        base = dict(category="状态", confidence="确定", aliases=[], src="微信")
        self.fact_out["2026-10-16"] = [
            dict(base, person="吴洋", time="11:28", text="吴洋下周去一家做数据分析的创业公司入职，月薪一万二", quote="下周去一家做数据分析的创业公司上班，月薪一万二"),
            dict(base, person="尹忠国", time="21:30", text="尹忠国下个月从成都搬到杭州上班", quote="我下个月要从成都搬到杭州去上班了"),
            dict(base, person="小吴", time="21:05", text="小吴在备考一级建造师", quote="我最近在备考一级建造师，每天复习到十一点"),
            dict(base, person="小林", time="", text="小林刚升了部门经理", quote="小林说他刚升了部门经理"),
            dict(base, person="星河公司", time="19:00", text="星河公司下个月搬到高新区", quote="我们公司下个月搬到高新区新办公室"),
        ]


def reg_lines(vault):
    return open(os.path.join(vault, REG_PATH), encoding="utf-8").read().split("\n")


# ---------------------------------------------------------------- 26 近况走 auto_person：名册有他缺主页 → 建页 + 回填名册；名册没有、像人名、原话核到 → 新增名册条目 + 建页；其余照旧丢
def test_facts_auto_person():
    w = RegFactWorld("a1")
    reg0 = reg_lines(w.vault)
    with facts(True, auto=True):
        r = w.run(["2026-10-16"])
        check("auto_person：跑完没出错", r["ok"], r.get("error"))
        gz, bf = os.path.join(w.vault, GUZHONGGUO), os.path.join(w.vault, BAOFENGYU)
        check("名册有他缺主页（尹忠国）：建了最简主页，frontmatter 带名册编号 p-0090，页里有关系说明", os.path.isfile(gz) and "person_id: p-0090" in w.read(GUZHONGGUO) and "尹忠国：测试里的一个朋友（据人物名册 p-0090，身份待确认）" in w.read(GUZHONGGUO), "")
        fg = [cells_of(x) for x in frows(w.read(GUZHONGGUO))]
        check("尹忠国页：写了一条 F 行（编号 F20261016-…，主体是他的页链接，证据：原文核到的微信消息）",
              len(fg) == 1 and fg[0][1] == "[[尹忠国人物与资料整理]]" and fg[0][4] == "[[2026-10-16 个人记录]] 微信 21:30「我下个月要从成都搬到杭州去上班了」" and fg[0][5].startswith("近况<!--pr:F20261016-"), fg)
        reg1 = reg_lines(w.vault)
        row90 = json.loads(next(x for x in reg1 if '"p-0090"' in x))
        check("回填名册：p-0090 的 wiki_main 指向新页；别的行一个字节没动", row90["wiki_main"] == GUZHONGGUO and [x for x in reg1 if '"p-0090"' not in x and '"p-0091"' not in x] == [x for x in reg0 if '"p-0090"' not in x], row90["wiki_main"])
        check("名册没有、名字像人名、原话核到（小吴）：新增名册条目 p-0091（状态待确认、来源写清是人物近况、挂上微信对照里的账号），并建了页",
              os.path.isfile(bf) and any('"p-0091"' in x for x in reg1), "")
        row91 = json.loads(next(x for x in reg1 if '"p-0091"' in x))
        check("新名册条目：name、status=待确认、wiki_main 指向新页、wechat 带人名对照里的账号 w2、sources.created 写明「人物近况」",
              row91["name"] == "小吴" and row91["status"] == "待确认" and row91["wiki_main"] == BAOFENGYU and row91["wechat"] and row91["wechat"][0]["id"] == "w2" and "人物近况" in row91["sources"]["created"], row91)
        check("小吴页有 F 行；页里 person_id 是 p-0091", len(frows(w.read(BAOFENGYU))) == 1 and "person_id: p-0091" in w.read(BAOFENGYU))
        check("名册没有、只在整理摘要里找到（小林）：不新建名册条目也不建页，整条丢，问题清单写明原因",
              not os.path.exists(os.path.join(w.vault, "wiki/people/小林人物与资料整理.md")) and not any("小林" in x and x.startswith('{"id"') for x in reg1) and problems_of(r, "只在整理摘要里找到、不是原话"), problems_of(r, "小林"))
        check("名字不像人名（星河公司，带「公司」）：不建页、不加名册，丢，问题清单写明", not os.path.exists(os.path.join(w.vault, "wiki/people/星河公司人物与资料整理.md")) and not any("星河公司" in x for x in reg1)
              and problems_of(r, "名字里带群、公司、平台一类的字"), problems_of(r, "星河"))
        check("原来就有页的人（吴洋）照常写；没对上的人里没有尹忠国、小吴（自动补齐了）", len(frows(w.read(XUYI))) == 1 and "尹忠国" not in r["unmatched"] and "小吴" not in r["unmatched"], list(r["unmatched"]))
        rep = open(r["reports"][-1], encoding="utf-8").read()
        check("报告「人物名册自动补齐」里列了尹忠国（建最简主页并回填名册）、小吴（新增名册条目），出现在 F 编号",
              "## 人物名册自动补齐" in rep and "尹忠国（p-0090）：已建最简主页并回填名册 wiki_main" in rep and "小吴（p-0091）：已新增名册条目（待确认）并建最简主页" in rep and "F20261016-" in rep.split("## 人物名册自动补齐")[1], rep[rep.find("## 人物名册自动补齐"):][:600])
        # 重跑：字节不变，不重复加名册
        snap, regb = w.snapshot(), open(os.path.join(w.vault, REG_PATH), "rb").read()
        r2 = w.run(["2026-10-16"])
        check("重跑：wiki 所有页和名册字节完全一样，没有页被改，没有再问近况", w.snapshot() == snap and open(os.path.join(w.vault, REG_PATH), "rb").read() == regb and not [p for p in r2["pages"] if p["changed"]] and len(w.fact_prompts) == 1,
              [p["rel"] for p in r2["pages"] if p["changed"]])
        check("重跑：名册里只有一个小吴", sum(1 for x in reg_lines(w.vault) if '"小吴"' in x and x.startswith('{"id"')) == 1)
        # 块外：新建页以外，别的页标记块外一个字没动
        check("别的页（吴洋等）标记块外没变", W.fingerprint(w.read(XUYI)) == W.fingerprint(PAGE_XUYI))
    # 和档案块一起开：新建的页（名册刚回填 / 刚新增）当晚就有档案块；两个新人的名册编号不撞
    w5 = RegFactWorld("a5")
    with facts(True, auto=True, profile=True):
        r6 = w5.run(["2026-10-16"])
    gz5, bf5 = prof_block(w5.read(GUZHONGGUO)), prof_block(w5.read(BAOFENGYU))
    ids5 = [json.loads(x)["id"] for x in reg_lines(w5.vault) if x.startswith("{")]
    check("auto_person 和 person_profile 一起开：尹忠国（回填名册）、小吴（新增名册）的新页当晚就有档案块，编号对得上；名册编号不撞", r6["ok"] and gz5 and "- 编号：p-0090　名字：尹忠国" in gz5 and bf5 and "- 编号：p-0091　名字：小吴" in bf5 and len(ids5) == len(set(ids5)), (gz5[:5], bf5[:5], ids5))
    # 预演：不建页、不写名册；预演产物里有整页；报告写「将会」
    w2 = RegFactWorld("a2")
    before, regb2 = w2.snapshot(), open(os.path.join(w2.vault, REG_PATH), "rb").read()
    with facts(True, auto=True):
        r3 = w2.run(["2026-10-16"], dry_run=True)
    check("预演：wiki 没动、名册没动、没建页", w2.snapshot() == before and open(os.path.join(w2.vault, REG_PATH), "rb").read() == regb2 and not os.path.exists(os.path.join(w2.vault, GUZHONGGUO)))
    after = open(os.path.join(r3["out_dir"], "pages", GUZHONGGUO.replace("/", "__") + ".after.md"), encoding="utf-8").read()
    check("预演：预演产物里有尹忠国的整页（含 F 行），不是「页面不存在」", "<!--pr:F20261016-" in after and "person_id: p-0090" in after and not problems_of(r3, "页面不存在"), problems_of(r3, "页面"))
    rep3 = open(r3["reports"][-1], encoding="utf-8").read()
    check("预演：报告写「将会建最简主页并回填名册 wiki_main」「将会新增名册条目」",
          "尹忠国（p-0090）：将会建最简主页并回填名册 wiki_main" in rep3 and "小吴：将会新增名册条目（待确认）并建最简主页" in rep3, rep3[rep3.find("## 人物名册自动补齐"):][:500])
    # auto_person 关着：和以前一样丢，原因里没有「auto_person 没建」
    w3 = RegFactWorld("a3")
    with facts(True):
        r4 = w3.run(["2026-10-16"])
    check("auto_person 关着：尹忠国、小吴照旧丢，列进「没对上的人」；不建页、不改名册",
          r4["unmatched"].get("尹忠国", {}).get("status") == "none" and "小吴" in r4["unmatched"] and not os.path.exists(os.path.join(w3.vault, GUZHONGGUO)) and reg_lines(w3.vault) == reg0
          and problems_of(r4, "人物页没对上（none）") and not problems_of(r4, "auto_person 没建"), list(r4["unmatched"]))
    # 近况的人没对上而 auto_person 开着、但只有 who 栏之类不触发……（D/L 那边的规矩不变）：近况被丢的统计里 auto 不影响 D/L 的 auto_candidates
    w4 = RegFactWorld("a4")
    w4.fact_out["2026-10-16"] = [dict(category="状态", confidence="确定", aliases=[], src="微信", person="尹忠国", time="21:30", text="尹忠国下个月搬到杭州", quote="我下个月要从成都搬到杭州去上班了")]
    with facts(True, auto=True):
        w4.run(["2026-10-16"])
        regs = open(os.path.join(w4.vault, REG_PATH), "rb").read()
        w4.fact_out["2026-10-16"] = []                        # 第二天模型回空（材料没变走缓存，所以改一下材料让它重新问）
        w4.edit_doc("2026-10-16", lambda d: d["misc"].append("加一条杂项让材料指纹变"))
        r5 = w4.run(["2026-10-16"])
    check("近况少了（模型这次没挑尹忠国）：旧的 F 行删掉，已经建好的页和名册条目留着，不回滚", not frows(w4.read(GUZHONGGUO)) and open(os.path.join(w4.vault, REG_PATH), "rb").read() == regs and os.path.isfile(os.path.join(w4.vault, GUZHONGGUO)))


# ---------------------------------------------------------------- 27 长录音挑片段：不从开头截；按步骤时刻、人名、自述挑；片段间写省略；核对用整个窗口的全文
def make_rec_dir(name, n=120, extra=None, step=5, start=(10, 0, 0)):
    """造一个录音窗口：n 句，每句约 47 字，每 step 秒一句，说话人 S1/S2 轮流；extra = {下标: 文字} 换掉某几句。→ 理解/<天>目录（里面有 blocks/B01.material.md）。"""
    d = os.path.join(TMP, name)
    rows = ["# 块 B01 材料 · 测试"]
    t0 = start[0] * 3600 + start[1] * 60 + start[2]
    for i in range(n):
        sec = t0 + i * step
        text = (extra or {}).get(i, f"第{i:03d}句的内容" + "填充文字" * 10)
        rows.append(f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d} [S{1 + i % 2}·他人·本0.3/何0.3] {text}")
    write(os.path.join(d, "blocks", "B01.material.md"), "\n".join(rows) + "\n")
    return d


def test_rec_pick():
    doc = {"people": [{"when": "10:00–10:10", "who": "张三", "confidence": "确定"}],
           "threads": [{"id": "T1", "who": "张三", "steps": [{"time": "10:05", "text": "张三说他下个月搬家"}]},
                       {"id": "T2", "who": "李四", "steps": [{"time": "10:08", "text": "李四的事"}]},
                       {"id": "T3", "who": "电脑 AI", "steps": [{"time": "10:03", "text": "AI 的事"}]},
                       {"id": "T4", "who": "张三", "steps": [{"time": "09:00", "text": "窗口外的事"}]}]}
    d = make_rec_dir("rec1")
    blocks, units, notes = W.load_recording(d, doc, cap_total=1400, cap_window=1400, names=["张三", "李四"])
    txt = blocks[0]
    check("录音挑片段：窗口放不下时不再从开头截——步骤 10:05（张三的事）前后的句子在，第 000 句和最后一句不在", "第060句" in txt and "第000句" not in txt and "第119句" not in txt, txt[:200])
    check("录音挑片段：和窗口里的人对不上的事（李四）、只讲电脑 AI 的事、落在窗口外的步骤，都不当线索（10:08 = 第 096 句附近没给）", "第096句" not in txt and "第090句" not in txt)
    check("录音挑片段：开头写明共多少句、只给了哪些，片段之间写「……（此处省略 N 句）」，前后各有一处省略",
          "（这个窗口共 120 句，只给了和人有关的" in txt and "引用的话不能跨过省略处" in txt and txt.count("……（此处省略") >= 2, txt.split("\n")[1][:100])
    check("录音挑片段：总字数不超过上限（1400）", sum(len(x) for x in re.findall(r"第\d{3}句的内容填充文字+", txt)) <= 1400 + 10, "")
    check("录音挑片段：备注写清给了哪几段、什么理由（步骤 10:05「张三说他下个月搬家」），其余多少句没给",
          len(notes) == 1 and "共 120 句" in notes[0] and "步骤 10:05「张三说他下个月搬家」" in notes[0] and "其余" in notes[0] and "李四" not in notes[0], notes)
    check("录音挑片段：核对用的单元是整个窗口的全文——没给模型的第 100 句也在单元里（核对不受给模型的长度限制）",
          W.find_quote(W.qnorm("第100句的内容填充文字填充文字")[0], units)[0] is not None and W.find_quote(W.qnorm("第000句的内容填充文字")[0], units)[0] is not None and "第100句" not in txt)
    check("录音挑片段：quote 不能跨过省略处拼（上一段末尾 + 下一段开头）", W.find_quote(W.qnorm("填充文字填充文字第090句的内容")[0], units)[0] is None)
    # 放得下：全给，格式和以前一字不差（没有省略、没有说明行）
    b2, u2, n2 = W.load_recording(d, doc, cap_total=20000, cap_window=20000, names=["张三"])
    check("录音：窗口放得下就全给，没有省略行、没有说明，备注为空；第一句的格式是「时:分:秒 [说话人号·谁] 文字」",
          "……" not in b2[0] and "（这个窗口共" not in b2[0] and not n2 and b2[0].split("\n")[1].startswith("10:00:00 [S1·他人] 第000句的内容") and len(b2[0].split("\n")) == 121, b2[0].split("\n")[:3])
    # 人名、自述
    d3 = make_rec_dir("rec2", extra={20: "今天我碰到王五，他说他下个月要去北京出差", 80: "大家好我叫赵六，在一家软件公司上班，之前做过运维"})
    doc3 = {"people": [{"when": "10:00–10:10", "who": "张三", "confidence": "确定"}], "threads": []}
    b3, u3, n3 = W.load_recording(d3, doc3, cap_total=1000, cap_window=1000, names=["张三", "王五"])
    check("录音挑片段：没有步骤时按人名（王五）、自述（我叫赵六……上班）挑，各自前后几句；备注里写理由",
          "第020句" not in b3[0] and "王五，他说他下个月要去北京出差" in b3[0] and "我叫赵六，在一家软件公司上班" in b3[0] and "提到「王五」" in n3[0] and "自述" in n3[0] and "第119句" not in b3[0], n3)
    check("录音挑片段：开头不是必给（有线索时第 000 句不在）", "第000句" not in b3[0])
    # 没有任何线索：开头、中段、结尾各一处
    d4 = make_rec_dir("rec3")
    b4, u4, n4 = W.load_recording(d4, {"people": doc3["people"], "threads": []}, cap_total=1200, cap_window=1200, names=[])
    check("录音挑片段：没有线索时开头、中段、结尾各取一处", "第000句" in b4[0] and "第060句" in b4[0] and "第119句" in b4[0] and "开头" in n4[0] and "中段" in n4[0] and "结尾" in n4[0], n4)
    # 多个窗口分字数：短的用不完的让给长的
    check("分字数：短窗口用多少给多少，省下来的让给长窗口，单窗口不超上限", W.rec_allocate([100, 5000, 9000], 9000, 3000, 800) == [100, 3000, 3000] and W.rec_allocate([100, 500], 9000, 3000, 800) == [100, 500]
          and W.rec_allocate([5000, 5000, 5000], 6000, 3000, 800) == [2000, 2000, 2000], W.rec_allocate([5000, 5000, 5000], 6000, 3000, 800))
    check("分字数：下限把总数撑过上限时，从最后面的窗口开始整个不给", W.rec_allocate([900] * 12, 9000, 3000, 800) == [800] * 11 + [0], W.rec_allocate([900] * 12, 9000, 3000, 800))
    # 零件
    rx = W.rec_name_regex(["张三", "我", "客户", "wxid_abc", "12345", "李 四", "王五五", "a"])
    check("人名正则：泛称、账号 id、纯数字、带空格、单字不要", rx is not None and [m.group(0) for m in rx.finditer("张三和王五五说客户")] == ["张三", "王五五"], rx.pattern if rx else None)
    check("事件和窗口对得上吗：同一个名字、事件 who 的一段是窗口人的子串；只有电脑 AI / 本人不算",
          W.rec_who_related("张三、李四", "张三（去医院路上）", rx) and W.rec_who_related("任勇和参加者", "任勇和茶话会参加者 6–7 人", None) and not W.rec_who_related("电脑 AI", "张三", rx) and not W.rec_who_related("李四", "张三", rx))
    check("spread_order：任取前几个都铺得开（前 4 个覆盖 0..9 的不同区间）", sorted(W.spread_order(10)) == list(range(10)) and len({j * 4 // 10 for j in W.spread_order(10)[:4]}) >= 3, W.spread_order(10))


# ---------------------------------------------------------------- 28 人物页「档案」块（person_profile）
from skel import money as MT  # noqa: E402

P_START, P_END = "<!-- personal-record:profile:start -->", "<!-- personal-record:profile:end -->"
NOPAGE = "wiki/people/无页的人人物与资料整理.md"
CHENGYONG = "wiki/people/任勇-国企cto人物与资料整理.md"


def money_row(mid, date, frm, to, amt, status="已付", kind="转账", direction="付出", for_="测试用途", time="10:00"):
    return {"id": mid, "date": date, "time": time, "amount": amt, "currency": "CNY", "direction": direction, "from": frm, "to": to, "for": for_, "status": status, "related": [], "evidence": ["x"],
            "source": "测试", "kind": kind, "event": "e" + mid, "confidence": "高", "tag": "个人", "note": ""}


def acct_row(aid, kind, name, owner, identifier, user="", payer="", status="使用中"):
    return {"id": aid, "kind": kind, "name": name, "owner": owner, "user": user, "payer": payer, "identifier": identifier, "where": "w", "cost": "", "renew": None, "renew_note": "",
            "status": status, "evidence": ["x"], "confidence": "高", "note": "", "postal": ""}


ME_ = "p-0001 林知"
LONG_REL = ("朋友。联系方式 13800138000，邮箱 a@example.com，密码是abc12345，身份证 510104199001011234。" + "十月起帮本人联络海外同学代开充账号，牵头建群、转付；" * 8)
PROF_MONEY = ([money_row(f"M202610{d:02d}-01", f"2026-10-{d:02d}", ME_ if d % 2 else "p-0026 赵工", "p-0026 赵工" if d % 2 else ME_, 100 + d, for_=f"第{d}笔测试用途") for d in range(1, 13)]
              + [money_row("M20260501-01", "2026-05-01", ME_, "p-0026 赵工", 50, for_="太老的已办"), money_row("M20260502-01", "2026-05-02", ME_, "p-0026 赵工", 60, status="待付", for_="太老但没办完")]
              + [money_row("M20261005-02", "2026-10-05", ME_, "p-0004 老陈", 100, for_="给老陈"), money_row("M20261006-02", "2026-10-06", "p-0004 老陈", "org:某某公司", 50, for_="老陈和第三方，不是和本人之间"),
                 money_row("M20261007-02", "2026-10-07", "p-0015 方来", ME_, 3000, direction="收入", for_="方来付月费"), money_row("M20261008-02", "2026-10-08", ME_, "p-0015 方来", 20, for_="退方来"),
                 money_row("M20261009-02", "2026-10-09", ME_, "p-0040 无页的人", 30, for_="给没有页的人")])
PROF_ACCTS = [acct_row("A100", "银行卡", "测试银行卡", "p-0004 老陈", "***1234", user=ME_), acct_row("A101", "银行卡", "吴洋的卡", "p-0025 吴洋", "6222021234567890123"),
              acct_row("A102", "订阅", "某订阅", ME_, "订阅名 X", user="p-0015 方来", payer="p-0015 方来"), acct_row("A103", "电费户", "赵工家电费户", "p-0026 赵工", "5101079954791"),
              acct_row("A104", "银行卡", "本人的卡", ME_, "***8740", user=ME_)]


class ProfWorld(World):
    """World + 名册 + 钱表 + 账户表（都在假知识库的 data/ 下）。"""

    def build_wiki(self):
        super().build_wiki()
        write_registry(self.vault, [
            reg_row("p-0001", "林知", kind="self", wiki_main=DECP),
            reg_row("p-0004", "老陈", aliases=["陈哥", "陈总", "青禾", "小何", "老何", "阿齐", "何老板"], relation="本人合伙人", wiki_main=HEQI),
            reg_row("p-0025", "吴洋", aliases=["武洋"], relation=LONG_REL, wiki_main=XUYI), reg_row("p-0026", "赵工", aliases=["小妹"], relation="本人的小妹", wiki_main=LAIXIN),
            reg_row("p-0015", "方来", wiki_main=ZHANGLAI), reg_row("p-0030", "卢祥", relation="测试用的人", wiki_main=CUIXIANG), reg_row("p-0040", "无页的人", wiki_main=NOPAGE)])
        self.put_tables(PROF_MONEY, PROF_ACCTS)

    def put_tables(self, money, accts):
        write(os.path.join(self.vault, "data", "money", "money.jsonl"), "\n".join(json.dumps(r, ensure_ascii=False) for r in money) + ("\n" if money else ""))
        write(os.path.join(self.vault, "data", "accounts", "accounts.jsonl"), "\n".join(json.dumps(r, ensure_ascii=False) for r in accts) + ("\n" if accts else ""))

    def build_tl(self):
        super().build_tl()
        self.set_ledger([lt(self, "L20261016-02", text="和任勇聊报价，再定报价模板", who="本人")])


def prof_block(text):
    """页里的档案块（行列表，含标记）；没有 = []。"""
    lines = text.split("\n")
    if P_START not in lines:
        return []
    return lines[lines.index(P_START):lines.index(P_END) + 1]


def strip_prof(text):
    """去掉档案块（和它前面的一个空行）后的全文。"""
    lines = text.split("\n")
    if P_START not in lines:
        return text
    s, e = lines.index(P_START), lines.index(P_END)
    if s > 0 and not lines[s - 1].strip():
        s -= 1
    return "\n".join(lines[:s] + lines[e + 1:])


def test_profile_block():
    days = ["2026-10-14..2026-10-16"]
    w = ProfWorld("p1")
    orig = {rel: w.read(rel) for rel in (HEQI, XUYI, LAIXIN, ZHANGLAI, CUIXIANG, CHENGYONG)}
    with facts(False, profile=True):
        r = w.run(days)
    check("档案：跑完没出错、没有页写失败", r["ok"] and not [p for p in r["pages"] if p["error"]], [p["error"] for p in r["pages"] if p["error"]])
    hq = prof_block(w.read(HEQI))
    lines_hq = w.read(HEQI).split("\n")
    check("档案（有钱有账户：老陈）：块在「现在」块后面紧接（中间只隔一个空行）", hq and lines_hq.index(P_START) == lines_hq.index("<!-- personal-record:now:end -->") + 2, "")
    check("档案：块头是「## 档案（个人记录）」+ 一行说明，然后编号和名字、别名（超过 5 个只写前 5 个，写明共几个）、关系",
          hq[1] == "## 档案（个人记录）" and hq[2].startswith("> 个人记录整理每晚按正本表自动生成") and "- 编号：p-0004　名字：老陈" in hq and "- 别名：陈哥、陈总、青禾、小何、老何（共 7 个，其余见名册）" in hq and "- 和本人的关系：本人合伙人" in hq, hq[:8])
    mrow = next(x for x in PROF_MONEY if x["id"] == "M20261005-02")
    arow = next(x for x in PROF_ACCTS if x["id"] == "A100")
    check("档案：钱——只列他和本人之间的往来（和第三方的那笔不列），行 = query.py 的 money_line；回 money.jsonl 原行对得上",
          "- 钱（和本人之间近 90 天，没办完的不限天数，共 1 笔）：" in hq and "  - " + MT.money_line(mrow) in hq and not any("M20261006-02" in x for x in hq), hq)
    check("档案：账户——他是户主的；卡只有尾号，行 = account_line；回 accounts.jsonl 原行对得上", "  - " + MT.account_line(arow, ["户主"]) in hq and "***1234" in "\n".join(hq), hq)
    lx = prof_block(w.read(LAIXIN))
    mlines = [x for x in lx if x.startswith("  - M2026")]
    check("档案（赵工：很多笔）：只列最近 8 笔、新的在上，多的写「另有 N 笔，用 query.py 查」；超过 90 天已办的不算、没办完的算（共 13 笔）",
          "共 13 笔）：" in "\n".join(lx) and len(mlines) == 8 and mlines[0].startswith("  - M20261012-01") and mlines[-1].startswith("  - M20261005-01") and "  - 另有 5 笔，用 query.py 查（在 Daily Pilot 目录下运行 python3 scripts/skel/query.py --person 赵工）" in lx
          and not any("M20260501-01" in x for x in lx), lx[3:])
    check("档案：电费户的 13 位户号按表里的写法", any(x.startswith("  - A103") and "标识 5101079954791" in x for x in lx), [x for x in lx if "A103" in x])
    xy = prof_block(w.read(XUYI))
    xt = "\n".join(xy)
    check("档案（敏感值）：手机号、邮箱原样写；密码、身份证号换成（敏感值不写）；关系太长在标点处断开、写「节选」，不留半句", "13800138000" in xt and "a@example.com" in xt and "abc12345" not in xt and "510104199001011234" not in xt and "（敏感值不写）" in xt
          and "（节选，全文见名册）" in xt and problems_of(r, "档案块里扫到"), xy[4][:120])
    check("档案（敏感值）：19 位卡号当标识时遮成「前 3 位****后 4 位」，整号不出现在页里", "622****0123" in xt and "6222021234567890123" not in w.read(XUYI))
    cx = prof_block(w.read(CUIXIANG))
    check("档案（只有名册：卢祥）：只有编号、名字、关系，没有钱和账户那两项", cx and "- 编号：p-0030　名字：卢祥" in cx and "- 和本人的关系：测试用的人" in cx and not any(x.startswith("- 钱") or x.startswith("- 账户") for x in cx), cx)
    check("档案（什么都没有：任勇不在名册里）：不加块", not prof_block(w.read(CHENGYONG)) and P_START not in w.read(CHENGYONG))
    zl = w.read(ZHANGLAI)
    check("档案（名册有、钱或账户表有、但写回没写过他的页：方来）：页尾加块，不加「现在」「事件账本」，块外一字不变",
          prof_block(zl) and "personal-record:now" not in zl and "personal-record:ledger" not in zl and strip_prof(zl).rstrip("\n") == orig[ZHANGLAI].rstrip("\n") and "  - M20261007-02" in zl and "使用/出钱 方来" in zl, zl[-500:])
    check("档案（有行但人物页不存在：无页的人）：不新建页，也不报错", not os.path.exists(os.path.join(w.vault, NOPAGE)) and not problems_of(r, "无页的人") and not [p for p in r["pages"] if "无页的人" in p["rel"]])
    check("档案：块标记成对，指纹保险（块外内容）对所有页都一样", all(W.fingerprint(w.read(rel)) == W.fingerprint(orig[rel]) for rel in orig) and all(not W.find_blocks(W.split_text(w.read(rel))[0], W.fence_mask(W.split_text(w.read(rel))[0]))[1] for rel in orig))
    st = json.load(open(W.state_path()))
    check("档案：state 记着哪些页有档案块，last_run 标了 person_profile；报告多一节「人物档案块」，写了各页钱和账户的条数",
          sorted(st["profile_pages"]) == sorted([CUIXIANG, HEQI, LAIXIN, XUYI, ZHANGLAI]) and st["last_run"].get("person_profile") is True
          and "## 人物档案块（person_profile）" in open(r["reports"][-1], encoding="utf-8").read() and "赵工；钱 13 笔（列 8 笔）；账户 1 个" in open(r["reports"][-1], encoding="utf-8").read().replace("p-0026 ", ""), st["profile_pages"])
    idx = load_vault_mod("wiki_event_index")
    if idx is None:
        print("跳过 事件索引核对（没有作者知识库里的 wiki_event_index.py）")
    else:
        import pathlib
        res_on = idx.scan_vault(pathlib.Path(w.vault))
        w_chk = ProfWorld("p1idx")
        with facts(False):
            w_chk.run(days)
        res_off = idx.scan_vault(pathlib.Path(w_chk.vault))
        check("档案：事件索引读新写的页——事件条数、违规条数和不开档案的那次一样（档案块的 M…/A… 行不会被当成事件）", len(res_on.events) == len(res_off.events) and len(res_on.violations) == len(res_off.violations), (len(res_on.events), len(res_off.events), len(res_on.violations), len(res_off.violations)))
    w.activate()                                      # 上面又造了一个 world，环境变量指到了它那里，切回来
    # 重跑：字节不变
    snap = w.snapshot()
    with facts(False, profile=True):
        r2 = w.run(days)
    check("档案重跑：所有页字节完全一样、没有页被改（同一天重跑不重复、不挪位置）", w.snapshot() == snap and not [p for p in r2["pages"] if p["changed"]], [p["rel"] for p in r2["pages"] if p["changed"]])
    # 只有开关关：不碰已有的块
    with facts(False):
        w.run(days)
    check("档案：开关关掉以后再跑，页上已有的档案块原样留着（不删、不改）", w.snapshot() == snap)
    # 表里数据变了：块跟着变；人从名册没了：块删掉
    with facts(False, profile=True):
        w.put_tables([x for x in PROF_MONEY if "p-0026" not in x["from"] + x["to"]], [x for x in PROF_ACCTS if x["id"] != "A103"])
        w.run(days)
        lx2 = prof_block(w.read(LAIXIN))
        check("档案：钱表和账户表里没有赵工了 → 块只剩名册的部分；其余页不受影响", lx2 and not any(x.startswith("- 钱") or x.startswith("- 账户") for x in lx2) and prof_block(w.read(HEQI)) == hq, lx2)
        reg = [x for x in open(os.path.join(w.vault, REG_PATH), encoding="utf-8").read().split("\n") if x and '"p-0026"' not in x and '"p-0015"' not in x]
        write(os.path.join(w.vault, REG_PATH), "\n".join(reg) + "\n")
        w.run(days)
    check("档案：人从名册里没了（赵工、方来）→ 以前写的块删掉，页回到没有块的样子；state 里也去掉了", not prof_block(w.read(LAIXIN)) and not prof_block(w.read(ZHANGLAI)) and strip_prof(w.read(ZHANGLAI)).rstrip("\n") == orig[ZHANGLAI].rstrip("\n")
          and json.load(open(W.state_path()))["profile_pages"] == sorted([CUIXIANG, HEQI, XUYI]), json.load(open(W.state_path()))["profile_pages"])
    # 块外和不开档案的那次一模一样
    w_off = ProfWorld("p1off")
    with facts(False):
        w_off.run(days)
    w_on = ProfWorld("p1on")
    with facts(False, profile=True):
        w_on.run(days)
    diffs = [rel for rel, b in w_off.snapshot().items() if strip_prof(w_on.read(rel)).encode() != b and rel != ZHANGLAI.replace("/", os.sep)]
    check("档案：去掉档案块以后，所有页和不开档案的那次逐字节一样（只动了这个块；方来页因为原来没有我们的块，去掉后只多一个空行，单独比）", not diffs, diffs)
    check("档案：方来页去掉块后只比原来多/少空行", strip_prof(w_on.read(ZHANGLAI)).rstrip("\n") == w_off.read(ZHANGLAI).rstrip("\n"))
    # 预演
    w_dry = ProfWorld("p1dry")
    before = w_dry.snapshot()
    with facts(False, profile=True):
        rd = w_dry.run(days, dry_run=True)
    after = open(os.path.join(rd["out_dir"], "pages", HEQI.replace("/", "__") + ".after.md"), encoding="utf-8").read()
    check("档案预演：wiki 一个字节没动、state 没写；预演产物里有档案块；报告写「预演」", w_dry.snapshot() == before and not os.path.exists(W.state_path()) and prof_block(after) == hq
          and "预演：下面是真跑时将会做的" in open(rd["reports"][-1], encoding="utf-8").read(), "")
    # 钱表不可用
    w_nomoney = ProfWorld("p1nm")
    old = os.environ.get("SKEL_MONEY")
    os.environ["SKEL_MONEY"] = "off"
    try:
        with facts(False, profile=True):
            rn = w_nomoney.run(days)
    finally:
        os.environ.pop("SKEL_MONEY", None)
        if old is not None:
            os.environ["SKEL_MONEY"] = old
    hn = prof_block(w_nomoney.read(HEQI))
    check("档案：钱表和账户表读不了（SKEL_MONEY=off）→ 块里只有名册的内容，报告说一声", hn and not any(x.startswith("- 钱") or x.startswith("- 账户") for x in hn) and "钱表和账户表读不出来" in open(rn["reports"][-1], encoding="utf-8").read())


# 用改前的 writeback.py 在 ProfWorld 上跑出来的指纹（开关关时必须一样）；ProfWorld 改了要重新生成
# （换成虚构名后重新生成，做法同上：wiki 22 个文件、报告逐字节一样，state 只差归属缓存键的 m… 指纹）
GOLD_PROF_OFF_SHA = "c119fbf2cb98f00b2479dd2cef47d429b8a11376127888cc0aeb23728932e324"


def test_profile_off_identical():
    w = ProfWorld("p2")
    with facts(False):
        r = w.run(["2026-10-14..2026-10-16"])
        fp = off_fingerprint(w, r)
        st = json.load(open(W.state_path()))
        check("档案开关关：state 里没有 profile_pages、last_run 没有 person_profile；报告里没有「档案」；页上没有档案块",
              "profile_pages" not in st and "person_profile" not in st["last_run"] and all("档案" not in open(p, encoding="utf-8").read() for p in r["reports"])
              and not any(P_START in v.decode() for v in w.snapshot().values()), list(st))
        check("档案开关关：和改前的代码逐字节一样（wiki、state、报告的指纹 = 改前代码在同一套假世界上跑出来的）", fp == GOLD_PROF_OFF_SHA, fp)
        print("   （档案指纹）", fp)
    old_path, old_env = FEAT.PATH, os.environ.pop("SKEL_FEATURES", None)
    try:
        FEAT.PATH = os.path.join(TMP, "features-nokey2.json")
        with open(FEAT.PATH, "w", encoding="utf-8", newline="") as f:
            json.dump({"edit": True, "person_facts": True}, f)
        check("开关：features.json 里没写 person_profile = 关；文件不在 = 关", FEAT.person_profile_on() is False)
        FEAT.PATH = os.path.join(TMP, "不存在的文件2.json")
        check("开关：person_profile 文件不在 = 关", FEAT.person_profile_on() is False)
        os.environ["SKEL_FEATURES"] = "person_profile"
        check("开关：环境变量 SKEL_FEATURES=person_profile 临时打开", FEAT.person_profile_on() is True)
        os.environ.pop("SKEL_FEATURES")
        FEAT.set_cli("person_profile")
        check("开关：--features person_profile 认得", FEAT.person_profile_on() is True)
    finally:
        FEAT.PATH = old_path
        os.environ.pop("SKEL_FEATURES", None)
        if old_env is not None:
            os.environ["SKEL_FEATURES"] = old_env
    with open(os.path.join(os.path.dirname(os.path.abspath(FEAT.__file__)), "features.json"), encoding="utf-8") as f:
        real = json.load(f)
    check("真文件 skel/features.json 里 person_profile 是布尔值（本人 2026-10-23 说钱和账户都上人物页，已打开）", isinstance(real.get("person_profile"), bool), real)


def test_profile_parts():
    p = reg_row("p-0004", "老陈", aliases=["陈哥", "老陈", "陈哥", "a1", "a2", "a3", "a4"], relation="一句。" * 100)
    lines, st = W.profile_block(p, None, "2026-10-17")
    check("档案零件：别名去重、去掉和名字一样的；正好 5 个不写「共」；关系太长在标点处断开、不留半句、写「节选」；没有表（None）就只有名册部分",
          "- 别名：陈哥、a1、a2、a3、a4" in lines and lines[-2].startswith("- 和本人的关系：一句。") and lines[-2].endswith("一句（节选，全文见名册）") and st["money"] == 0 and not any(x.startswith("- 钱") for x in lines), lines)
    p7 = reg_row("p-0004", "老陈", aliases=["a1", "a2", "a3", "a4", "a5", "a6", "a7"])
    check("档案零件：别名超过 5 个只写前 5 个，写明共几个", "- 别名：a1、a2、a3、a4、a5（共 7 个，其余见名册）" in W.profile_block(p7, None, "2026-10-17")[0])
    check("档案零件：本人、系统类、没编号的不出块", W.profile_block(reg_row("p-0001", "林知", kind="self"), None, "2026-10-17")[0] == [] and W.profile_block(None, None, "2026-10-17")[0] == [] and W.profile_block({"name": "x"}, None, "2026-10-17")[0] == [])
    mrows = [money_row("M20260601-01", "2026-06-01", ME_, "p-0004 老陈", 1, status="已付"), money_row("M20260601-02", "2026-06-01", ME_, "p-0004 老陈", 2, status="待付", kind="约定"), money_row("M20260601-03", "2026-06-01", ME_, "p-0004 老陈", 3, status="未定")]
    lines2, st2 = W.profile_block(p, (mrows, []), "2026-10-17")
    t2 = "\n".join(lines2)
    check("档案零件：超过 90 天的已办不列；没办完的（待付、未定、约定）不受天数限制", "M20260601-01" not in t2 and "M20260601-02" in t2 and "M20260601-03" in t2 and st2["money"] == 2, st2)
    check("档案零件：profile_has_rows 只看他和本人之间的往来、他是户主/使用/出钱的账户", W.profile_has_rows("p-0004", (mrows, [])) and not W.profile_has_rows("p-0099", (mrows, [])) and W.profile_has_rows("p-0004", ([], [acct_row("A1", "银行卡", "x", "p-0004 老陈", "***1234")])) and not W.profile_has_rows("p-0004", None))


def test_candidate_carry():
    """2026-10-23：写回建最简主页时，把同一人候选页的正文并进来（候选生命周期之后会把候选页换成跳转桩，正文只剩 git 历史）。"""
    root = tempfile.mkdtemp(prefix="wb-carry-", dir=TMP)
    d = os.path.join(root, "wiki", "people")
    os.makedirs(d)
    def put(f, text):
        open(os.path.join(d, f), "w", encoding="utf-8", newline="").write(text)
    put("伴你前行人物候选记录.md", "---\ntype: person-candidate\ntitle: \"伴你前行\"\nperson_id: p-0087\n---\n\n# 伴你前行\n\n## 2026-07-10 补偿窗口轻量核验\n\n本人邀他 7-05 线下聚会。\n\n### 代表原文\n\n- 7-03 川哥，周天哦\n")
    put("wxid_abc人物候选记录.md", "---\ntype: person-candidate\nperson_id: p-0087\n---\n\n# wxid_abc\n\n## 2026-06-01 另一段\n\n按编号认到的。\n")
    put("别人人物候选记录.md", "---\ntype: person-candidate\nperson_id: p-0099\n---\n\n# 别人\n\n## 无关\n")
    put("老桩人物候选记录.md", "---\ntype: redirect\nperson_id: p-0087\n---\n\n# 老桩\n\n候选页已升权。\n")
    got = W.candidate_carry(root, "伴你前行", "p-0087")
    check("候选页正文：按文件名和 person_id 都认得到；别人的、已经是跳转桩的不要", [g[0] for g in got] == ["伴你前行人物候选记录", "wxid_abc人物候选记录"], got)
    body = got[0][1]
    check("候选页正文：去掉页头和一级标题，标题降一级（## → ###），内容原样", body.startswith("### 2026-07-10 补偿窗口轻量核验") and "#### 代表原文" in body and "川哥，周天哦" in body and "type:" not in body and "# 伴你前行\n" not in body, body)
    text = W.person_page_text("伴你前行", "p-0087", "2026-10-23", "", got)
    check("最简主页：候选期正文放在「是谁」和「事件账本」之间，写明从哪页并入", text.index("## 候选期记录（从 [[伴你前行人物候选记录]] 并入，2026-10-23）") < text.index("## 事件账本") and "按编号认到的" in text, text)
    check("最简主页：没有候选页时和以前一字不差", W.person_page_text("王阿姨房东", "p-0185", "2026-10-23") == W.person_page_text("王阿姨房东", "p-0185", "2026-10-23", "", W.candidate_carry(root, "王阿姨房东", "p-0185")))


def test_split_who():
    """2026-11-18：账本「谁」带括号备注、括号里又有 、，（「甲公司（张三、李四一方）」），以前被分隔符撕成两半，报告「没对上的人」里出现半截名字。
    split_who 只在括号外拆；原来的「赵工/商家发货」照拆。"""
    sw = getattr(W, "split_who", None)
    check("拆名字：W.split_who 存在", callable(sw))
    if not callable(sw):
        return
    cases = {
        "赵工/商家发货": ["赵工", "商家发货"],
        "赵工、商家发货，老陈": ["赵工", "商家发货", "老陈"],
        "甲公司（张三、李四一方）": ["甲公司（张三、李四一方）"],
        "小周（周某某，某某兄弟）": ["小周（周某某，某某兄弟）"],
        "小周(周某某,某某)": ["小周(周某某,某某)"],
        "甲公司（张三、李四一方）/赵工": ["甲公司（张三、李四一方）", "赵工"],
        "赵工/甲公司（张三、李四一方）、老陈": ["赵工", "甲公司（张三、李四一方）", "老陈"],
        "张三（客户（大陆、港澳））/李四": ["张三（客户（大陆、港澳））", "李四"],
        "阿梅": ["阿梅"],
        "": [],
        None: [],
        " 赵工 / ": ["赵工"],
        "甲公司（张三、李四一方/赵工": ["甲公司（张三、李四一方/赵工"],     # 少了右括号：不拆括号后面的，宁可整个当一个名字也不撕半截
        "甲公司）、赵工": ["甲公司）", "赵工"],                              # 多出的右括号不让深度变负
    }
    for raw, want in cases.items():
        got = sw(raw)
        check(f"拆名字：{raw!r} → {want}", got == want, got)


def main():
    for fn in (test_web_todo_row_identity, test_idempotent, test_todo_status_change, test_decisions_shrink, test_outside_unchanged_and_fingerprint, test_people, test_sensitive,
               test_invalid_attr, test_projects, test_event_index, test_archive, test_dry_run, test_misc, test_todo_scope, test_todo_rules, test_decision_anchor_lost, test_who_bracket_qualifier, test_split_who,
               test_facts_write_and_rerun, test_facts_shrink, test_facts_validation, test_facts_call_failure, test_facts_off_identical, test_daypage_links, test_facts_now_block, test_facts_prior_dup,
               test_facts_dry_run, test_facts_raw_evidence, test_facts_raw_loaders, test_facts_parts, test_facts_auto_person, test_rec_pick, test_profile_block, test_profile_off_identical, test_profile_parts, test_candidate_carry):
        print(f"\n== {fn.__name__}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 没有抛异常", False, f"{type(e).__name__}: {e}")
    print(f"\n{'全部通过' if not check.failed else str(check.failed) + ' 项失败'}")
    if not check.failed:
        shutil.rmtree(TMP, ignore_errors=True)
    else:
        print("临时目录留着看：", TMP)
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
