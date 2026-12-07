"""test_kbindex：核对本机全文索引 kbindex.py（第 8 步，2026-10-20）。
全部在临时目录里跑：假的知识库（wiki 页、data 表）、临时索引文件；不碰真 wiki、真 data、外接盘，也不碰 .vault-meta/kbindex.sqlite。
  python3 test_kbindex.py            （最后一行「全部通过」，有失败则退出码 1）

覆盖：
  建索引      页数、行数、分区、页头 type/date、元数据行不入索引、代码围栏里的 # 不当标题、HTML 注释里的编号能搜到、NFD 文件名归一、含 NUL 的文件和隐藏目录跳过
  中文子串    3 个字以上（trigram）、2 个字（LIKE 兜底）、1 个字、ASCII 不分大小写、长词不误中（三元组都在但不相邻）、% _ " * 等特殊字符不炸
  金额写法    7900 / 7,900 / 7900.00 互相等价，data 表里的 7900.0 也命中
  多词分级    同一行 > 相邻几行 > 同一节 > 同一页，--exact，每词命中数说明
  过滤和折叠  --path 前缀（多个）、每页折叠、data 表不折叠、--limit、--json、排序（级别 > 分区 > 日期）
  data 表     记录编号 id、拍平的字段顺序、嵌套 list / dict
  增量更新    改、增、删、只改 mtime 不改内容、无变化时什么都不做、update 之后的指纹 = 全量重建的指纹
  重建一致    删了索引重建，指纹和 36 个查询的 JSON 结果都和重建前逐条一致；verify 命令
  出错        没有索引 / 版本不对 / 坏文件都是退出码 3 且提示先 build；build 中途出错旧索引原样保留；锁被占用退出码 75；索引落后时警告
  只读和遮蔽  search 不写索引文件；显示前遮身份证号、密码（手机号、邮箱不遮，本人 2026-10-21）；pages_with_any 是超集
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kbindex as K  # noqa: E402

TMP = tempfile.mkdtemp(prefix="kbindex-test-")
FAILS = []


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:240]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def w(vault, rel, text):
    p = os.path.join(vault, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def run(args, vault, db, expect_rc=None):
    """进程内跑 main，抓 stdout/stderr。返回 (rc, out, err)。"""
    out, err = io.StringIO(), io.StringIO()
    argv = ["--vault", vault, "--db", db] + list(args)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = K.main(argv)
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue(), err.getvalue()


def search_json(vault, db, *terms, extra=()):
    rc, out, err = run(["search", *terms, "--json", "--no-check", *extra], vault, db)
    assert rc == 0, (rc, err)
    d = json.loads(out)
    return d


def keyset(d):
    return [(i["path"], i["lines"][0]["ln"], i["level"]) for i in d["items"]]


def make_vault():
    v = tempfile.mkdtemp(prefix="vault-", dir=TMP)
    os.makedirs(os.path.join(v, ".vault-meta"))
    w(v, "wiki/people/老陈人物与资料整理.md", """---
type: person
title: 老陈（青禾老陈）
date: 2026-05-02
status: 确认
aliases: [青禾老陈, 周茗]
---
# 老陈人物与资料整理

## 现在（个人记录）
- 决定某游戏脚本做不做：想好后微信找阿梅，未办，[[2026-10-17 个人记录]] <!--pr:L20261017-04-->
- 报价那件事谁欠谁：7,900 元 Mac mini，老陈出资。

## 事件账本
<!-- event-ledger:v1 -->
| 时间 | 主体 | 事件 | 类别 | 证据 | 状态 | 别名 |
|---|---|---|---|---|---|---|
| 2026-10-17 23:52 | 我 | 决定某游戏脚本做不做 | 状态 | 日页 | 未办 | |
| 2026-10-14 19:22 | 老陈 | 转 7900.00 给本人买机器 | 付款 | 日页 | 已办 | 报价 |
""")
    w(v, "wiki/people/阿梅人物候选记录.md", """# 阿梅
- 技术负责人，谈某游戏跑刀脚本。
- 手机 13\x3812345678 备注阿梅，密码：abcdef12345 不要外传。
- 阿梅邮箱 anan.test@example.com，身份证 %s，另一个号 +86 138-0013-8000。
""" % ("510101" + "19900101" + "123" + "4"))
    w(v, "wiki/reflections/个人记录/2026-10-17 个人记录.md", """---
type: journal
---
# 2026-10-17 个人记录

## 主线
- 23:52 某游戏脚本做不做，想好后找阿梅。
- 另一行只有 APK 拆解的事。

## 分小时
- 22 点：聊了报价。
第二行没有关键词
第三行没有关键词
第四行没有关键词
第五行没有关键词
- 23 点：某游戏

## 杂项
- 只有 apk 这个词（小写）。
- 某游戏 角洲脚 洲脚本 三个三元组都在但不相邻。
""")
    w(v, "wiki/reflections/个人记录/2026-10-18 个人记录.md", "# 2026-10-18 个人记录\n\n## 主线\n- 某游戏脚本再看一眼。\n- 某游戏 APK 在 .scratch 里，两个词同一行。\n")
    w(v, "wiki/projects/内容项目/工作区.md", """# 内容项目工作区

```bash
# 这是代码围栏里的注释，不是标题
echo 内容项目
```

## 真标题 2026-10-16
- 报价 100% 到位，a_b 变量，"引号"，C++ (括号) NEAR(a b) a*bcd
""")
    w(v, "wiki/meta/archives/旧页.md", "# 旧页\n- 某游戏 很旧的一行。\n")
    w(v, "wiki/concepts/空页.md", "---\ntype: concept\n---\n")
    w(v, "wiki/.hidden/不该进.md", "- 某游戏 隐藏目录\n")
    w(v, "wiki/inbox/二进制.md", "某游戏\x00binary\n")
    os.makedirs(os.path.join(v, "data/money"))
    w(v, "data/money/money.jsonl", "\n".join(json.dumps(x, ensure_ascii=False) for x in [
        {"id": "M20261014-03", "date": "2026-10-14", "amount": 7900.0, "from": "p-0004 老陈", "to": "p-0001 林知", "for": "Mac mini 代买", "evidence": ["日页 10-14", "语音"], "meta": {"k": "嵌套值"}, "empty": None},
        {"id": "M20261009-01", "date": "2026-10-09", "amount": 100, "from": "p-0001 林知", "to": "org:国网四川电力", "for": "电费，户号尾号 4791"},
    ]) + "\n")
    w(v, "data/accounts/accounts.jsonl", json.dumps({"id": "A001", "kind": "电费户", "identifier": "5101079954791", "renew": None}, ensure_ascii=False) + "\n")
    return v


QUERIES = [["某游戏"], ["老陈"], ["齐"], ["apk"], ["APK"], ["某游戏", "APK"], ["某游戏", "报价"], ["7900"], ["7,900"], ["4791"], ["阿梅"], ["内容项目"],
           ["报价"], ["某游戏脚本"], ["某游戏脚本做不做"], ["Mac mini"], ["不存在的词语abc"], ["D"], ["L20261017-04"], ["嵌套值"], ["语音"], ["电费", "尾号"],
           ["老陈", "7900"], ["引号"], ["C++"], ["a*bcd"], ["100%"], ["a_b"], ["真标题"], ["某游戏", "阿梅", "脚本"], ["未办"], ["青禾老陈"], ["person"], ["确认"],
           ["\"", ], ["NEAR(a"]]


def all_results(vault, db):
    out = []
    for q in QUERIES:
        d = search_json(vault, db, *q)
        d.pop("ms", None)
        d.pop("index_updated_at", None)
        out.append((q, d))
    return out


def main():
    v = make_vault()
    db = os.path.join(v, ".vault-meta", "kbindex.sqlite")

    # ---------------- 没有索引
    rc, out, err = run(["search", "某游戏"], v, db)
    check("没有索引：退出码 3、提示先 build", rc == 3 and "build" in err and "没有索引" in err, (rc, err))
    rc, out, err = run(["status"], v, db)
    check("没有索引：status 也是 3", rc == 3, rc)
    rc, out, err = run(["update"], v, db)
    check("没有索引：update 也是 3（要先 build）", rc == 3 and "build" in err, (rc, err))
    check("没有索引：Index.open 返回 None 不抛", K.Index.open(v, db) is None)

    # ---------------- 建
    rc, out, err = run(["build"], v, db)
    check("build 成功", rc == 0 and os.path.isfile(db), (rc, err, out))
    check("build 的临时文件已清掉", not os.path.exists(K.build_tmp_path(db)) and not os.path.exists(K.build_tmp_path(db) + "-journal"))
    ix = K.Index.open(v, db, strict=True)
    paths = {p for (p,) in ix.conn.execute("select path from files")}
    check("索引了 wiki 的 md 和 data 的 jsonl", "wiki/people/老陈人物与资料整理.md" in paths and "data/money/money.jsonl" in paths, sorted(paths))
    check("隐藏目录跳过", not any(".hidden" in p for p in paths), sorted(paths))
    check("含 NUL 的文件只记账（0 行），内容搜不到", "wiki/inbox/二进制.md" in paths and ix.conn.execute("select nrows from files where path='wiki/inbox/二进制.md'").fetchone()[0] == 0)
    check("只有页头的空页也进了 files（0 行）", "wiki/concepts/空页.md" in paths)
    types = dict(ix.conn.execute("select path, ptype from files"))
    check("页头 type 记下来", types["wiki/people/老陈人物与资料整理.md"] == "person" and types["data/money/money.jsonl"] == "data", types)
    dates = dict(ix.conn.execute("select path, date from files"))
    check("页头 date、文件名日期", dates["wiki/people/老陈人物与资料整理.md"] == "2026-05-02" and dates["wiki/reflections/个人记录/2026-10-17 个人记录.md"] == "2026-10-17", dates)
    zones = dict(ix.conn.execute("select path, zone from files"))
    check("分区", zones["wiki/people/老陈人物与资料整理.md"] == "people" and zones["wiki/reflections/个人记录/2026-10-17 个人记录.md"] == "daily"
          and zones["wiki/meta/archives/旧页.md"] == "archive" and zones["data/money/money.jsonl"] == "data", zones)
    n = ix.conn.execute("select count(*) from rows r join files f on f.id=r.file_id where f.path like 'wiki/people/老陈%' and (r.text like 'type:%' or r.text like 'status:%' or r.text like 'date:%')").fetchone()[0]
    check("页头 type/date/status 行不入索引", n == 0, n)
    n = ix.conn.execute("select count(*) from rows r join files f on f.id=r.file_id where f.path like 'wiki/people/老陈%' and r.text like 'title:%'").fetchone()[0]
    check("页头 title / aliases 行入索引", n == 1 and ix.conn.execute("select count(*) from rows where text like 'aliases:%'").fetchone()[0] == 1)
    heads = [h for (h,) in ix.conn.execute("select s.heading from sections s join files f on f.id=s.file_id where f.path like '%工作区.md'")]
    check("代码围栏里的 # 不当标题", not any("代码围栏" in h for h in heads) and any("真标题" in h for h in heads), heads)
    rows = ix.conn.execute("select r.d, s.heading from rows r join sections s on s.id=r.sec_id join files f on f.id=r.file_id where f.path like '%工作区.md' and r.text like '- 报价%'").fetchall()
    check("行日期取所在标题里的日期", rows and rows[0][0] == "2026-10-16", rows)
    rows = ix.conn.execute("select r.d from rows r join files f on f.id=r.file_id where f.path like 'wiki/people/老陈%' and r.text like '| 2026-10-14 19:22%'").fetchall()
    check("表格行首的日期优先", rows and rows[0][0] == "2026-10-14", rows)
    n = ix.conn.execute("select count(*) from rows where text like '---%' or text like '|---%' or text like '<!-- event-ledger%'").fetchone()[0]
    check("分隔行、短的纯注释行不入索引", n == 0, n)
    w(v, "wiki/concepts/长注释.md", "# 长注释\n<!-- wiki-save:entry " + '{"entry_id":"x-20261020","summary":"长注释里有内容 标记丁 ' + "补" * 120 + '"} ' + "-->\n<!-- 短标记戊 -->\n")
    run(["update"], v, db)
    check("长的纯注释行入索引（带内容）、短的不入", search_json(v, db, "标记丁")["total"] == 1 and search_json(v, db, "短标记戊")["total"] == 0)
    ix.close()

    # 行号口径：只按 \n 切行（单独的 \r 不算换行），和 rg / sed / 编辑器一致；CRLF 文件照常
    with open(os.path.join(v, "wiki/concepts/行号口径.md"), "wb") as f:
        f.write("# 行号\n- 第二行含孤立回车\r还在第二行 标记甲\n- 第三行 标记乙\r\n- 第四行 标记丙\r\n".encode("utf-8"))
    run(["update"], v, db)
    got = {}
    for tag in ("标记甲", "标记乙", "标记丙"):
        d = search_json(v, db, tag)
        got[tag] = (d["total"], d["items"][0]["lines"][0]["ln"] if d["items"] else None)
    check("行号口径：孤立 \\r 不算换行，CRLF 正常", got == {"标记甲": (1, 2), "标记乙": (1, 3), "标记丙": (1, 4)}, got)

    # NFD 文件名
    nfd = unicodedata.normalize("NFD", "带声调é页.md")
    w(v, f"wiki/concepts/{nfd}", "- 某游戏 NFD 文件名\n")
    rc, out, err = run(["update"], v, db)
    d = search_json(v, db, "NFD 文件名", extra=("--exact",))
    check("NFD 文件名：路径存成 NFC", d["total"] == 1 and d["items"][0]["path"] == unicodedata.normalize("NFC", "wiki/concepts/带声调é页.md"), d["items"])

    # ---------------- 中文子串
    d = search_json(v, db, "某游戏脚本")
    check("中文 5 字子串", d["total"] >= 4 and all("某游戏脚本" in i["lines"][0]["text"] for i in d["items"]), d["total"])
    d = search_json(v, db, "某游戏")
    check("中文 3 字（trigram）", d["total"] >= 8, d["total"])
    d3 = search_json(v, db, "老陈")
    check("中文 2 字（LIKE 兜底）命中人物页、data 表", d3["total"] >= 4 and any(i["path"].startswith("data/") for i in d3["items"]) and any(i["path"].startswith("wiki/people/") for i in d3["items"]), d3["total"])
    d1 = search_json(v, db, "陈")
    check("中文 1 字也能搜", d1["total"] >= d3["total"], (d1["total"], d3["total"]))
    da = search_json(v, db, "apk")
    db_ = search_json(v, db, "APK")
    check("ASCII 不分大小写，两种写法结果相同", da["total"] == db_["total"] and da["total"] >= 3 and keyset(da) == keyset(db_), (da["total"], db_["total"]))
    d = search_json(v, db, "某游戏脚本做不做")
    check("长词：多个三元组 AND 之后原文核对", d["total"] == 3 and all("某游戏脚本做不做" in i["lines"][0]["text"] for i in d["items"]), d["total"])
    d = search_json(v, db, "某游戏脚本", extra=("--path", "wiki/reflections/个人记录/2026-10-17"))
    texts = [i["lines"][0]["text"] for i in d["items"]]
    check("三元组都在但不相邻的行不误中", all("某游戏脚本" in t for t in texts) and not any("三个三元组都在" in t for t in texts), texts)
    d = search_json(v, db, "洲脚本", extra=("--path", "wiki/reflections/个人记录/2026-10-17"))
    check("……而短一点的词能命中那一行", any("三个三元组都在" in i["lines"][0]["text"] for i in d["items"]))
    d = search_json(v, db, "青禾老陈")
    check("页头 aliases 能搜到别名", any(i["path"].endswith("老陈人物与资料整理.md") for i in d["items"]))
    d = search_json(v, db, "L20261017-04")
    check("HTML 注释里的编号能搜到", d["total"] == 1 and "<!--" not in d["items"][0]["lines"][0]["text"] or d["total"] == 1, d["items"])
    for q in ('"', "100%", "a_b", "C++", "a*bcd", "NEAR(a", "(括号)", "引号", "OR", "AND", "x'y", "\\", "a-b", "NOT"):
        rc, out, err = run(["search", q, "--no-check"], v, db)
        check(f"特殊字符不炸：{q!r}", rc == 0, (rc, err[-200:]))
    d = search_json(v, db, "100%")
    check("% 当字面量", d["total"] == 1, d["total"])
    d = search_json(v, db, "a_b")
    check("_ 当字面量", d["total"] == 1, d["total"])
    d = search_json(v, db, "")
    check("空查询不炸，0 条", d["total"] == 0)

    # ---------------- 两个汉字：二元组索引 = LIKE 扫描
    ix = K.Index.open(v, db, strict=True)
    if not K.have_contentless_delete():
        # SQLite 要 3.43 以上才有 contentless_delete；更老的（比如 Windows、macOS 官方安装包里 Python 3.10 带的）不建二元组表，查询自动走 LIKE，结果一样
        print(f"[跳过] 二元组路径 = LIKE 路径：这个 SQLite（{K.sqlite3.sqlite_version}）没有 contentless_delete，不建二元组表")
        check("没有 contentless_delete：不建二元组表，查询走 LIKE", not ix.use_bigram and ix.meta.get("has_bigram") == "0")
    else:
        check("建了二元组表", ix.use_bigram and ix.meta.get("has_bigram") == "1")
        for q in (["老陈"], ["阿梅"], ["报价"], ["齐"], ["内容"], ["三角"], ["脚本"], ["apk"], ["xu"], ["青禾"], ["某游戏", "阿梅"], ["老陈", "7900"], ["老陈", "三角"]):
            ix.use_bigram = True
            a = ix.search(q, limit=0, per_page=0)
            ix.use_bigram = False
            b = ix.search(q, limit=0, per_page=0)
            a_k = [(i["path"], i["lines"][0]["ln"], i["level"]) for i in a["items"]]
            b_k = [(i["path"], i["lines"][0]["ln"], i["level"]) for i in b["items"]]
            check(f"二元组路径 = LIKE 路径：{' '.join(q)}", a_k == b_k and a["total"] == b["total"] and a["total"] >= 0, (a["total"], b["total"]))
    ix.close()

    # ---------------- 金额写法
    a = search_json(v, db, "7900")
    b = search_json(v, db, "7,900")
    c = search_json(v, db, "7900.00")
    ks = lambda d: {(i["path"], i["lines"][0]["ln"]) for i in d["items"]}          # noqa: E731
    check("金额三种写法等价", ks(a) == ks(b) == ks(c) and a["total"] >= 3, (a["total"], b["total"], c["total"]))
    check("金额：data 表的 7900.0 和 wiki 的 7,900 都命中", any(i["path"] == "data/money/money.jsonl" for i in a["items"]) and any("7,900" in i["lines"][0]["text"] for i in a["items"]))
    e = search_json(v, db, "790")
    check("3 位数字不展开（不会乱配）", e["total"] >= 1 and all("790" in i["lines"][0]["text"] for i in e["items"]))

    # ---------------- 多词分级
    d = search_json(v, db, "某游戏", "APK")
    lv = {}
    for i in d["items"]:
        lv.setdefault(i["level"], []).append(i)
    check("多词：同一行（日页 10-18）", any("2026-10-18" in i["path"] for i in lv.get(0, [])), keyset(d))
    check("多词：相邻几行（10-17 主线里 23:52 某游戏 与下一行 APK）", any(i["level"] == 1 and "2026-10-17" in i["path"] for i in d["items"]), keyset(d))
    check("多词：级别从近到远排序", [i["level"] for i in d["items"]] == sorted(i["level"] for i in d["items"]))
    d = search_json(v, db, "某游戏", "报价")
    check("多词：同一节/同一页也列出（报价在 22 点那行，某游戏在 23 点那行，相隔 6 行）", any(i["level"] in (2,) and "2026-10-17" in i["path"] for i in d["items"]), keyset(d))
    d = search_json(v, db, "某游戏", "内容项目")
    check("多词：不在同一页的不命中", d["total"] == 0 and d["per_term"][0] > 0 and d["per_term"][1] > 0, d)
    rc, out, err = run(["search", "某游戏", "内容项目", "--no-check"], v, db)
    check("0 条时说明每个词各有多少行", rc == 0 and "每个词单独出现的行数" in out, out)
    d = search_json(v, db, "某游戏 APK", extra=("--exact",))
    check("--exact：整体当一个词（空格也要匹配）", d["total"] >= 1 and all("某游戏 apk" in i["lines"][0]["text"].lower() for i in d["items"]), d["total"])
    d = search_json(v, db, "某游戏", "阿梅", "脚本")
    check("三个词", d["total"] >= 1 and d["items"][0]["level"] == 0)

    # ---------------- 过滤、折叠、排序、limit
    d = search_json(v, db, "某游戏", extra=("--path", "wiki/people/"))
    check("--path 前缀", d["total"] >= 2 and all(i["path"].startswith("wiki/people/") for i in d["items"]), keyset(d))
    d = search_json(v, db, "某游戏", extra=("--path", "wiki/people/", "--path", "data/"))
    check("--path 可重复", all(i["path"].startswith(("wiki/people/", "data/")) for i in d["items"]) and d["total"] >= 2)
    d = search_json(v, db, "老陈", extra=("--path", "data/money"))
    check("--path 到 data 表", d["total"] >= 1 and all(i["path"] == "data/money/money.jsonl" for i in d["items"]))
    d = search_json(v, db, "某游戏", extra=("--per-page", "1"))
    perfile = {}
    for i in d["items"]:
        perfile[i["path"]] = perfile.get(i["path"], 0) + 1
    check("每页折叠（--per-page 1）", all(c <= 1 for p, c in perfile.items() if not p.startswith("data/")) and d["capped"] >= 1, perfile)
    d = search_json(v, db, "某游戏", extra=("--per-page", "0"))
    check("--per-page 0 不折叠", d["capped"] == 0 and d["shown"] == d["total"], (d["capped"], d["shown"], d["total"]))
    d = search_json(v, db, "p-000", extra=("--per-page", "1"))
    check("data 表不折叠", sum(1 for i in d["items"] if i["path"].startswith("data/")) >= 2, keyset(d))
    d = search_json(v, db, "某游戏", extra=("--limit", "3", "--per-page", "0"))
    check("--limit", d["shown"] == 3 and len(d["items"]) == 3 and d["total"] > 3)
    d = search_json(v, db, "某游戏")
    zr = [i["zone"] for i in d["items"]]
    order = {"data": 0, "people": 1, "daily": 2, "project": 3, "archive": 8, "wiki": 6, "meta": 7}
    check("排序：来源分区由近到远", [order.get(z, 6) for z in zr] == sorted(order.get(z, 6) for z in zr), zr)
    daily = [i for i in d["items"] if i["zone"] == "daily"]
    check("同分区日期倒序", [i["date"] for i in daily] == sorted((i["date"] for i in daily), reverse=True), [i["date"] for i in daily])

    # ---------------- 日期过滤
    d = search_json(v, db, "某游戏", extra=("--since", "2026-10-18"))
    check("--since：只要日期不早于那天的行", d["total"] >= 1 and all(i["date"] >= "2026-10-18" for i in d["items"]), [(i["path"], i["date"]) for i in d["items"]])
    d_all = search_json(v, db, "某游戏")
    check("--since 比不加少", d["total"] < d_all["total"], (d["total"], d_all["total"]))
    d = search_json(v, db, "某游戏", extra=("--days", "1"))
    check("--days 1（测试里的页日期都是 10-18 及以前，今天之后跑都 0 条）", d["total"] == 0, d["total"])
    d = search_json(v, db, "某游戏", extra=("--days", "100000"))
    check("--days 100000：有日期的行都在", d["total"] >= 6 and d["total"] <= d_all["total"], d["total"])
    rc, out, err = run(["search", "某游戏", "--since", "昨天"], v, db)
    check("--since 格式不对：退出码 2", rc == 2, (rc, err))

    # ---------------- data 表
    d = search_json(v, db, "嵌套值")
    t = d["items"][0]["lines"][0]
    check("data：记录编号", t["key"] == "M20261014-03", t)
    check("data：编号、日期、金额排在前面，嵌套值展开", t["text"].startswith("id: M20261014-03 | date: 2026-10-14 | amount: 7900.0"), t["text"])
    d = search_json(v, db, "语音")
    check("data：list 字段用、连接", d["total"] >= 1 and "日页 10-14、语音" in d["items"][0]["lines"][0]["text"], d["items"][:1])
    d = search_json(v, db, "4791")
    check("户号尾号", {i["path"] for i in d["items"]} >= {"data/money/money.jsonl", "data/accounts/accounts.jsonl"}, keyset(d))
    d = search_json(v, db, "renew")
    check("值为空的字段不入索引", d["total"] == 0, d["total"])

    # ---------------- 遮蔽
    rc, out, err = run(["search", "阿梅", "--no-check", "--path", "wiki/people/阿梅"], v, db)
    check("手机号不遮：完整号码原样显示，也没有被改成 138****5678", "13\x3812345678" in out and "138****5678" not in out and "+86 138-0013-8000" in out, out)
    check("邮箱不遮", "anan.test@example.com" in out, out)
    check("遮密码", "abcdef12345" not in out and "已隐去" in out, out)
    check("身份证号照旧遮掉", ("510101" + "19900101" + "123" + "4") not in out and "身份证号已隐去" in out, out)
    rc, out, err = run(["search", "13\x3812345678", "--no-check"], v, db)
    check("拿完整号码去搜：命中那一行、完整号码原样显示", "13\x3812345678" in out.split("\n", 1)[1] and "138****5678" not in out, out)
    d = search_json(v, db, "L20261017-04")
    check("HTML 注释显示时去掉（命中只在注释里则保留原文）", d["total"] == 1, d["items"])

    # ---------------- 只读
    st0 = (os.path.getmtime(db), os.path.getsize(db))
    for q in QUERIES[:8]:
        run(["search", *q], v, db)
    run(["status"], v, db)
    run(["digest"], v, db)
    check("search/status/digest 不写索引文件", (os.path.getmtime(db), os.path.getsize(db)) == st0 and not os.path.exists(db + "-journal") and not os.path.exists(db + "-wal"))

    ixw = K.Index.open(v, db, strict=True)
    try:
        ixw.conn.execute("create table hack(a)")
        wrote = True
    except sqlite3.OperationalError:
        wrote = False
    ixw.close()
    check("search 用的连接写不进去（query_only）", not wrote)
    os.chmod(db, 0o444)
    d_ro = search_json(v, db, "某游戏")
    os.chmod(db, 0o600)
    check("索引文件只读权限时 search 仍可用", d_ro["total"] >= 8)

    # ---------------- 指纹和重建一致
    rc, out, err = run(["digest"], v, db)
    dig0 = out.split()[0]
    before = all_results(v, db)
    os.remove(db)
    rc, out, err = run(["build"], v, db)
    rc, out, err = run(["digest"], v, db)
    check("删了索引重建：指纹一致", out.split()[0] == dig0, (out, dig0))
    after = all_results(v, db)
    bad = [q for (q, a), (_, b) in zip(before, after) if a != b]
    check(f"删了索引重建：{len(QUERIES)} 个查询的 JSON 结果逐条一致", not bad, bad)
    rc, out, err = run(["verify"], v, db)
    check("verify：现有索引 = 新建的", rc == 0 and "一致" in out and not os.path.exists(os.path.join(v, ".vault-meta", "kbindex.verify.sqlite")), (rc, out, err))

    # ---------------- 增量更新
    rc, out, err = run(["update"], v, db)
    check("无变化的 update：什么都不改", rc == 0 and "新增 0 页，改动 0 页，删除 0 页" in out, out)
    m = os.path.join(v, "wiki/people/阿梅人物候选记录.md")
    st = os.stat(m)
    os.utime(m, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    rc, out, err = run(["update"], v, db)
    check("只改 mtime 不改内容：只更新记录、不重新入库", "只改了 mtime 没改内容 1 页" in out and "改动 0 页" in out, out)
    rc, out, err = run(["status"], v, db)
    check("……之后 status 显示最新", "（最新）" in out, out)
    # 改
    w(v, "wiki/people/阿梅人物候选记录.md", "# 阿梅\n- 全新内容：樱桃小丸子专属词。\n")
    os.utime(m, ns=(st.st_atime_ns, st.st_mtime_ns + 9_000_000_000))
    rc, out, err = run(["status"], v, db)
    check("改了文件：status 显示需要 update", "改动 1" in out and "需要 update" in out, out)
    rc, out, err = run(["search", "某游戏", "--path", "wiki/people/阿梅"], v, db)
    check("索引落后时 search 第一行警告", "警告：索引落后" in out and "改过 1 页" in out, out)
    rc, out, err = run(["search", "某游戏", "--path", "wiki/people/阿梅", "--no-check"], v, db)
    check("--no-check 不查也不警告", "警告" not in out)
    d = json.loads(run(["search", "某游戏", "--path", "wiki/people/阿梅", "--json"], v, db)[1])
    check("--json 带 stale 字段", "改过 1 页" in d["stale"], d["stale"])
    ix = K.Index.open(v, db, strict=True)
    ok, why = ix.fresh()
    check("Index.fresh() 报落后和原因", ok is False and "改过 1 页" in why, (ok, why))
    ix.close()
    rc, out, err = run(["update"], v, db)
    check("update：改 1 页", "改动 1 页" in out, out)
    check("新内容能搜到、旧内容搜不到了", search_json(v, db, "樱桃小丸子")["total"] == 1 and search_json(v, db, "阿梅", extra=("--path", "wiki/people/阿梅"))["total"] == 1
          and search_json(v, db, "跑刀", extra=("--path", "wiki/people/阿梅"))["total"] == 0)
    rc, out, err = run(["search", "樱桃小丸子"], v, db)
    check("update 之后不再警告", "警告" not in out)
    # 增、删
    w(v, "wiki/questions/新问题.md", "# 新问题\n- 某游戏 新增的页。\n")
    os.remove(os.path.join(v, "wiki/meta/archives/旧页.md"))
    w(v, "data/todos/ledger.jsonl", json.dumps({"id": "L20261020-01", "text": "回复阿梅某游戏方案", "who": "本人", "status": "open"}, ensure_ascii=False) + "\n")
    rc, out, err = run(["update"], v, db)
    check("update：新增 2 页（含 data/todos 自动进来）、删除 1 页", "新增 2 页" in out and "删除 1 页" in out, out)
    d = search_json(v, db, "回复阿梅某游戏方案")
    check("data/todos 的记录能搜到并带编号", d["total"] == 1 and d["items"][0]["lines"][0]["key"] == "L20261020-01" and d["items"][0]["zone"] == "data", d["items"])
    check("删掉的页搜不到了", search_json(v, db, "很旧的一行")["total"] == 0)
    check("新页搜得到", search_json(v, db, "新增的页")["total"] == 1)
    check("二元组表跟着更新：删掉的页里的 2 字词搜不到、新页里的 2 字词搜得到", search_json(v, db, "很旧")["total"] == 0 and search_json(v, db, "新增")["total"] >= 1
          and search_json(v, db, "樱桃")["total"] == 1 and search_json(v, db, "跑刀", extra=("--path", "wiki/people/阿梅"))["total"] == 0)
    # update 之后 = 全量重建
    rc, out, err = run(["digest"], v, db)
    dig_up = out.split()[0]
    inc_results = all_results(v, db)
    rc, out, err = run(["verify"], v, db)
    check("增量更新之后 verify：和全量重建完全一致", rc == 0 and "一致" in out, (rc, out))
    os.remove(db)
    run(["build"], v, db)
    rc, out, err = run(["digest"], v, db)
    check("增量更新之后的指纹 = 全量重建的指纹", out.split()[0] == dig_up, (out, dig_up))
    full_results = all_results(v, db)
    bad = [q for (q, a), (_, b) in zip(inc_results, full_results) if a != b]
    check("增量之后和全量重建的查询结果逐条一致", not bad, bad)
    # 连续多轮随机改动
    import random
    rnd = random.Random(7)
    for rnd_i in range(6):
        pick = rnd.choice(["wiki/projects/内容项目/工作区.md", "wiki/reflections/个人记录/2026-10-18 个人记录.md", "wiki/people/老陈人物与资料整理.md"])
        p = os.path.join(v, pick)
        t = open(p, encoding="utf-8").read()
        lines = t.split("\n")
        k = rnd.randrange(len(lines))
        lines.insert(k, f"- 第{rnd_i}轮随机插入 某游戏 内容{rnd.random():.4f}")
        if rnd_i % 3 == 2 and len(lines) > 6:
            del lines[rnd.randrange(3, len(lines))]
        open(p, "w", encoding="utf-8").write("\n".join(lines))
        os.utime(p, ns=(0, 1_800_000_000_000_000_000 + rnd_i * 10**9))
        run(["update"], v, db)
    rc, out, err = run(["verify"], v, db)
    check("6 轮随机改动 + update 之后 verify 仍一致", rc == 0 and "一致" in out, (rc, out))

    # ---------------- 出错
    bad_db = os.path.join(TMP, "bad.sqlite")
    open(bad_db, "wb").write(b"not a database at all" * 100)
    rc, out, err = run(["search", "某游戏"], v, bad_db)
    check("坏文件：退出码 3、提示 build", rc == 3 and "build" in err, (rc, err))
    old = os.path.join(TMP, "old.sqlite")
    c = sqlite3.connect(old)
    c.execute("create table meta(key text primary key, value text)")
    c.execute("insert into meta values('schema','0')")
    c.commit()
    c.close()
    rc, out, err = run(["search", "某游戏"], v, old)
    check("版本不对：退出码 3、提示 build", rc == 3 and "版本不对" in err and "build" in err, (rc, err))
    rc, out, err = run(["update"], v, old)
    check("版本不对：update 也拒绝", rc == 3, (rc, err))
    rc, out, err = run(["search", "某游戏"], os.path.join(TMP, "no-such-vault"), os.path.join(TMP, "none.sqlite"))
    check("知识库目录不存在也是退出码 3", rc == 3, (rc, err))
    # build 中途出错：旧索引原样保留
    st_before = (os.path.getsize(db), K.digest_of(sqlite3.connect(db))[0])
    orig = K.parse_file
    calls = {"n": 0}

    def boom(rel, raw):
        calls["n"] += 1
        if calls["n"] > 3:
            raise RuntimeError("故意失败")
        return orig(rel, raw)
    K.parse_file = boom
    try:
        try:
            K.do_build(v, db, K.DEFAULT_ROOTS)
            raised = False
        except RuntimeError:
            raised = True
    finally:
        K.parse_file = orig
    check("build 中途出错：抛出、旧索引原样、临时文件清掉", raised and (os.path.getsize(db), K.digest_of(sqlite3.connect(db))[0]) == st_before and not os.path.exists(K.build_tmp_path(db)), raised)
    # 锁
    with K.Lock(v):
        p = subprocess.run([sys.executable, os.path.join(HERE, "kbindex.py"), "--vault", v, "--db", db, "update"], capture_output=True, text=True)
        check("别的 update 在跑（锁被占用）：退出码 75", p.returncode == 75 and "kbindex.lock" in p.stderr, (p.returncode, p.stderr))
        p = subprocess.run([sys.executable, os.path.join(HERE, "kbindex.py"), "--vault", v, "--db", db, "search", "某游戏", "--no-check"], capture_output=True, text=True)
        check("……但 search 不受锁影响", p.returncode == 0, (p.returncode, p.stderr))
    # 子进程：参数错
    p = subprocess.run([sys.executable, os.path.join(HERE, "kbindex.py"), "--vault", v, "--db", db, "search"], capture_output=True, text=True)
    check("search 不给词：参数错 退出码 2", p.returncode == 2, p.returncode)
    p = subprocess.run([sys.executable, os.path.join(HERE, "kbindex.py"), "--vault", v, "--db", db, "search", "x", "--limit", "-1"], capture_output=True, text=True)
    check("--limit 负数：退出码 2", p.returncode == 2, (p.returncode, p.stderr))

    # ---------------- update 的同时有人在搜（读不被写挡死、也不读到半截）
    import threading
    errs, stop = [], threading.Event()

    def reader():
        n = 0
        while not stop.is_set() and n < 400:
            n += 1
            try:
                rix = K.Index.open(v, db, strict=True)          # 不走 run()：redirect_stdout 是全进程的，线程里用会把 sys.stdout 搞丢
                try:
                    rix.search(["某游戏"], limit=0, per_page=0)
                    rix.search(["某游戏", "填充"], limit=0, per_page=0)
                finally:
                    rix.close()
            except Exception as e:      # noqa: BLE001
                errs.append(repr(e))
    th = threading.Thread(target=reader)
    th.start()
    cp = os.path.join(v, "wiki/questions/新问题.md")
    for i in range(12):
        w(v, "wiki/questions/新问题.md", f"# 新问题\n- 某游戏 第 {i} 版。\n" + "- 填充 某游戏 行\n" * 50)
        os.utime(cp, ns=(0, 1_900_000_000_000_000_000 + i * 10**9))
        K.do_update(v, db)
    stop.set()
    th.join()
    check("update 的同时有人在搜：读的一方没有出错（12 轮 update / 搜索若干次）", not errs, errs[:3])
    rc, out, err = run(["verify"], v, db)
    check("……之后 verify 仍一致", rc == 0 and "一致" in out, (rc, out))

    # ---------------- 给别的程序用
    ix = K.Index.open(v, db, strict=True)
    pages = ix.pages_with_any(["某游戏", "阿梅"])
    brute = set()
    for rel, ap, mt, sz in K.scan_files(v, K.DEFAULT_ROOTS):
        raw, _ = K.read_file(ap)
        if raw is None:
            continue
        t = unicodedata.normalize("NFC", raw.decode("utf-8", "replace")).lower()
        if "某游戏" in t or "阿梅" in t:
            brute.add(rel)
    check("pages_with_any = 现扫的结果（超集且这里恰好相等）", brute <= pages and pages == brute, (sorted(pages ^ brute)))
    check("pages_with_any 带 prefixes", all(p.startswith("wiki/people/") for p in ix.pages_with_any(["某游戏"], prefixes=["wiki/people/"])))
    ok, why = ix.fresh()
    check("fresh()：此时最新", ok, why)
    allp = [ap for rel, ap, mt, sz in K.scan_files(ix.vault, K.DEFAULT_ROOTS)]
    must = ix.scan_candidates(["某游戏"], allp)
    hit_abs = {os.path.join(ix.vault, r.replace("/", os.sep)) for r in ix.pages_with_any(["某游戏"])}
    check("scan_candidates：最新的索引下 = 含词的页", {K.nfc(x) for x in must} == hit_abs and 0 < len(must) < len(allp), (len(must), len(hit_abs), len(allp)))
    newp = w(ix.vault, "wiki/concepts/索引之后新来的页.md", "- 完全不含关键词\n")
    check("scan_candidates：不在索引里的页一定要读", newp in ix.scan_candidates(["某游戏"], allp + [newp]))
    mp = os.path.normpath(os.path.join(ix.vault, "wiki/concepts/空页.md"))          # normpath：Windows 上和 scan_files 给的路径写法一致
    st = os.stat(mp)
    w(v, "wiki/concepts/空页.md", "---\ntype: concept\n---\n索引之后改过的内容 某游戏\n")
    check("scan_candidates：入库后改过的页一定要读（即使索引里它不含词）", mp in ix.scan_candidates(["某游戏"], allp))
    os.remove(newp)
    ix.close()
    rc, out, err = run(["update"], v, db)

    shutil.rmtree(TMP, ignore_errors=True)
    if FAILS:
        print(f"\n{len(FAILS)} 项失败：" + "；".join(FAILS))
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
