#!/usr/bin/env python3
"""每日连环画（scripts/comic/run.py）不调模型、不碰手机的部分：材料从哪来（有知识库日页用日页，没有用整理的成稿）、
没发布不画、对白必须是材料里的原话且说话人对得上、号码抹掉、模型回答收拾成交给产品的内容。python3 scripts/test_comic.py"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


TMP = tempfile.mkdtemp(prefix="dpfull-comic-")
DATA, VAULT = os.path.join(TMP, "data"), os.path.join(TMP, "vault")
os.environ.update(HOME=os.path.join(TMP, "home"), PR_LEGACY="0", PR__PATHS__DATA_ROOT=DATA, PR__PATHS__VAULT=VAULT,
                  PR_CONFIG=os.path.join(TMP, "none.json"))
os.makedirs(os.environ["HOME"], exist_ok=True)
open(os.environ["PR_CONFIG"], "w").write("{}")
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("comic_run", os.path.join(HERE, "comic", "run.py"))
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

PAGE = """## 一天的经过

- 09:40 和老陈对了一遍方案。老陈：「这周五之前把报价发我」
- 14:05 本人回小周「5分钟」，下楼取快递，单号 123456789012345。

## 要你做

1. [本人] 周五前把报价发给老陈
2. [等对方] 小周把合同寄回来
"""

day = "2026-12-05"
und = os.path.join(DATA, "个人记录", "时间线", "理解", day)
os.makedirs(und)
check("整理还没发布、也没有材料：不画", not C.published(day))
open(os.path.join(und, "05_成稿.md"), "w", encoding="utf-8").write(PAGE)
check("有成稿、没发布记号：还是不画", not C.published(day))
open(os.path.join(und, "07_published_night.json"), "w").write("{}")
check("没有知识库日页：用整理的成稿", C.published(day) and C.source(day).name == "05_成稿.md", C.source(day))
pages = os.path.join(VAULT, "wiki", "reflections", "个人记录")
os.makedirs(pages)
open(os.path.join(pages, f"{day} 个人记录.md"), "w", encoding="utf-8").write("---\nx: 1\n---\n" + PAGE)
check("有知识库日页：用日页，去掉开头的属性块", C.source(day).name.endswith("个人记录.md") and not C.page_text(day).startswith("---"))
check("连环画的记录目录缺省在 <数据>/个人记录/连环画", str(C.OUT) == os.path.join(DATA, "个人记录", "连环画"), C.OUT)

quotes = C.page_quotes(PAGE)
check("对白：材料里的原话、说话人对得上 → 能用", C.check_say("这周五之前把报价发我", "老陈", quotes)[0])
check("对白：安到别人头上 → 不能用", not C.check_say("这周五之前把报价发我", "小周", quotes)[0])
check("对白：材料里没有的话 → 不能用", not C.check_say("报价下周再说", "老陈", quotes)[0])
check("号码抹掉", "123456789012345" not in C.mask("单号 123456789012345"))

answer = {"summary": "对方案、取快递", "todos": ["周五前把报价发给老陈", "小周把合同寄回来"],
          "people": [{"name": "老陈", "note": "对方案"}, {"name": "王老板", "note": "材料里没有"}],
          "story": {"title": "报价和快递", "theme": "不存在的样式", "panels": [
              {"time": "09:40", "caption": "和老陈对方案", "say": "这周五之前把报价发我", "who": "老陈", "scene": "office"},
              {"time": "23:59", "caption": "下楼取快递", "say": "我编的一句话", "who": "你"}]}}
payload, notes = C.clean(answer, day, PAGE, {"office"}, {"aurora"})
panels = payload["story"]["panels"]
check("收拾后：两格都在，第一格的对白和画面留着", len(panels) == 2 and panels[0].get("say") and panels[0].get("scene") == "office", panels)
check("收拾后：材料里没有的时刻、编的对白去掉了", "time" not in panels[1] and "say" not in panels[1], panels[1])
check("收拾后：在等别人的事不算待办", payload["todos"] == ["周五前把报价发给老陈"], payload["todos"])
check("收拾后：材料里没有的人去掉、没有的样式改成自动挑", [p["name"] for p in payload["people"]] == ["老陈"] and "theme" not in payload["story"])
check("每一处改动都写进说明", len(notes) >= 4, notes)
try:
    C.clean({"story": {"title": "标" * 40, "panels": [{"caption": "x"}]}}, day, PAGE, set(), set())
    check("标题太长：让模型重写", False)
except ValueError:
    check("标题太长：让模型重写", True)

check("没人说过话：说一句那一节写「没有」", C.said_text() == "（没有）")
from tl import status as TS  # noqa: E402
os.makedirs(os.path.dirname(TS.answers_path()), exist_ok=True)
import datetime as _dt  # noqa: E402
now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
with open(TS.answers_path(), "w", encoding="utf-8") as f:
    f.write(json.dumps({"time": now, "via": "phone", "text": "以后别画这么长", "page": {"path": "/连环画/", "day": ""}}, ensure_ascii=False) + "\n")
    f.write(json.dumps({"time": now, "source": "web", "text": "网页上说的", "page": {"path": "/2026-12-05.html", "day": "2026-12-05"}}, ensure_ascii=False) + "\n")
st = C.said_text()
check("说一句：手机上看连环画说的进提示词，网页上说的不进", "以后别画这么长" in st and "网页上说的" not in st, st)
check("提示词里有这一节", "以后别画这么长" in C.build_prompt(day, PAGE, [], [], "", "（没有）"))

print(json.dumps({"failed": FAILS}, ensure_ascii=False) if FAILS else "全部通过")
sys.exit(1 if FAILS else 0)
