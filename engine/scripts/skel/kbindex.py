#!/usr/bin/env python3
"""kbindex：知识库本机全文索引（个人记录整理·记忆层改造 第 8 步）。SQLite FTS5，只用标准库，一条命令重建。

为什么要有它：
  query.py 每次现扫 wiki 文件；selfcheck 让模型自己 Grep 外接盘和 wiki。两边都「慢、不全、没有出处位置」：
  前者只读它认得的几类页，后者每次都要模型自己想去哪搜。这里把 wiki 的每一行和 data/*.jsonl 的每一条记录建成一张本机索引，
  词、人名、别名、金额、户号尾号都能按子串一次搜到，结果带「文件:行号、所在标题、日期、页类型」，模型拿着路径和行号就能 Read 原文核对。
  索引只是副本：随时可以删掉重建，结果逐条一致；wiki 和 data 才是正本，这里查到的永远要回原文核。

放哪：<知识库>/.vault-meta/kbindex.sqlite（.gitignore 的 `*.sqlite` 已挡住；更新时 SQLite 的回滚日志 `kbindex.sqlite-journal` 没有被挡，要加一行 `.vault-meta/kbindex.sqlite-*`）。
  环境变量 KBINDEX_DB 换位置，KBINDEX_VAULT（或 QUERY_VAULT）换知识库根，测试和评测用。

用法（路径从本文件位置推出来，任何目录都能跑）：
  python3 kbindex.py build                       全量重建（先写到 kbindex.build.sqlite，写完原子替换；失败不动旧索引）
  python3 kbindex.py update                      按 mtime+大小增量；mtime 变了但内容哈希没变的只更新记录；没有变化时只花一遍 stat 的时间
  python3 kbindex.py status                      只读：索引建于何时、多少页多少行、和磁盘比落后多少（--db / --vault 写在子命令前面）
  python3 kbindex.py search 词 [词…] [--path 前缀]… [--limit 20] [--per-page 5] [--exact] [--json] [--no-check]
  python3 kbindex.py digest                      索引内容的指纹（不含编号，只含路径、行号、标题、日期、正文），重建前后比这个
  python3 kbindex.py verify                      另建一份新索引放临时文件，和现有索引比指纹，不一致就列出哪些页不同（约 20 秒）
  search 的规矩：
    - 子串匹配，不分大小写（ASCII）。3 个字符以上走 FTS5 trigram（先按三元组筛，再原文核一遍，所以长词不会误中）；
      2 个汉字（「老陈」，人名最常见）trigram 搜不到，另有一张汉字相邻二元组的索引（contentless FTS5，约多 10% 体积）；
      其余 1~2 个字符（「xu」「齐」）或 SQLite 太旧建不了二元组表时，退到 LIKE 扫描（全库约 0.1~0.15 秒）。三条路结果同口径（测试里互相对照）。
    - 多个词（空格隔开；--exact 把一个参数当成一个整体，里面的空格也算）：按「同一行 > 相邻 3 行内 > 同一节 > 同一页」分级，近的排前面，和 query.py --q 同口径。
    - 金额的几种写法都认：7900 / 7,900 / 7900.00 互相等价（4 位以上的纯数字才展开）。
    - 排序：先看级别，再看来源（data > 人物页 > 个人记录日页 > 项目页 > 问题页 > 其他反思 > 其他 wiki > meta > 归档 > 大台账），再按日期倒序。
    - 每页最多列 --per-page 处（默认 5；0 不限），超出的在「共 N 处」里数着。
    - 显示前遮掉密钥、密码、身份证号（和 query.py 同一套；手机号、邮箱不遮，本人 2026-10-21）；索引里存的是原文，不遮。
    - --since 2026-10-15 / --days 7 只看日期不早于那天的行（日期：行首 24 字符里的日期 > 所在标题的日期 > 页头 date > 文件名日期；都没有的行不算）。
    - 默认顺手查一遍磁盘有没有比索引新的（多花约 0.1~0.2 秒），落后就在第一行警告；--no-check 跳过。search 永远只读（连接设了 query_only，写语句执行不了），不写索引。
  退出码：0 正常（0 条命中也是 0）；2 参数不对；3 没有索引 / 版本不对 / 索引损坏（都是「先 build」）；75 别的 build/update 正在跑。

索引什么：
  wiki/**/*.md   每个非空行一条（表格行、列表行、段落行都是一条），带所在标题链（# > ## > ###）、行号、日期（行首 24 字符里的 ISO 日期 > 所在标题里的日期 > 页头 date > 文件名里的日期）、页 type（页头）、来源分区。
                 页头里 type/date/status 之类的元数据行不索引，title/aliases 等行索引。代码围栏里的行索引，但里面的 # 不当标题。分隔行（|---|）和短的纯注释行（<!-- 锚点 -->）不索引。
  data/**/*.jsonl 每行一条记录：字段拍平成「键: 值 | 键: 值」，带记录编号（id）；之后待办账本搬进 data/todos/ 也自动进来。
  不索引：.开头的目录、超过 8MB 的文件、含 NUL 的文件。只在 wiki/ 和 data/ 下找（--root 可换，测试用）。

别的程序怎么用（query.py 想接的话）：
  from kbindex import Index
  ix = Index.open(vault)                    # 没有索引 / 版本不对返回 None，调用方照旧现扫
  ok, why = ix.fresh()                      # 索引过期就别用（返回 False 时 why 是原因）
  pages = ix.pages_with_any(["某游戏", "APK"], prefixes=["wiki/"])     # 含任一词的页（相对路径集合）。是超集，调用方照旧自己读、自己判断
  must = ix.scan_candidates(terms, abs_paths)                       # abs_paths 里还得自己读的页：不在索引里 / 入库后改过 / 含任一词；其余确定没有命中。按页判断，不要求整个索引最新
"""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import time
import unicodedata

try:
    import fcntl
except ImportError:          # Windows（没测过）：退到 msvcrt 锁一个字节
    fcntl = None
    import msvcrt

SCHEMA = 1
DEFAULT_ROOTS = ("wiki", "data")
EXTS = (".md", ".jsonl")
SKIP_DIRS = {"node_modules", "__pycache__"}
MAX_FILE_BYTES = 8_000_000
MAX_ROW_CHARS = 20_000
ADJ_LINES = 3                    # 「相邻几行」：两处命中的行号差不超过这个数（和 query.py 的 ADJ_LINES 一样）
SNIP_LEN = 200
SNIP_LEN_DATA = 320
LEVEL_NAMES = ("同一行", "相邻几行", "同一节", "同一页")

def _bulk_zones():
    """wiki/projects 下默认不扫的大子树（配置 paths.vault_skip_dirs，产品运营台账之类）：分区 bulk，排最后。没配 = 没有。"""
    try:
        sc = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        if sc not in sys.path:
            sys.path.insert(0, sc)
        import prconfig
        dirs = prconfig.get("paths.vault_skip_dirs", []) or []
    except Exception:  # noqa: BLE001
        dirs = []
    return tuple((f"wiki/projects/{str(d).strip('/')}/", "bulk", 9) for d in dirs if str(d).strip("/"))


# 来源分区：(路径前缀, 名字, 排序权重)；前面的先匹配。权重小的排前面。
ZONES = (
    ("data/", "data", 0),
    ("wiki/people/", "people", 1),
    ("wiki/reflections/个人记录/", "daily", 2),
    *_bulk_zones(),
    ("wiki/projects/", "project", 3),
    ("wiki/questions/", "question", 4),
    ("wiki/reflections/", "reflection", 5),
    ("wiki/meta/archives/", "archive", 8),
    ("wiki/meta/", "meta", 7),
    ("wiki/", "wiki", 6),
)

H_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
SKIP_LINE_RE = re.compile(r"^[\s|:\-=*_#>~`.·]+$")
COMMENT_ONLY_RE = re.compile(r"^<!--.*-->$")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
ISO_RE = re.compile(r"(20\d\d)-(\d\d)-(\d\d)")
FM_KEY_RE = re.compile(r"^([A-Za-z_][\w\-]*)\s*:")
FM_SKIP_KEYS = {"type", "date", "created", "updated", "status", "address", "id", "version", "schema", "schema_version"}
DATE_KEYS = ("date", "day", "first_seen", "created", "ts", "time")
DATA_FIRST_KEYS = ("id", "name", "title", "date", "time", "amount", "direction", "from", "to", "for", "event", "kind", "status", "text", "who", "relation",
                   "identifier", "owner", "user", "payer", "renew", "aliases", "asr_variants", "wechat")
NUM_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")

# 显示前遮掉（和 query.py 的 SENS_RES 同一套；那边改了这里要跟着改）
SENS_RES = [
    (re.compile(r"(?<![A-Za-z0-9_])(?:sk-[A-Za-z0-9_\-]{16,}|(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16})"), "（密钥已隐去）"),
    (re.compile(r"((?:密钥|密码|口令|验证码|secret|api[_ -]?key|password|passwd|token)\s*[:：=]\s*[\"'`]?)[^\s\"'`，,；;。）)]{6,}", re.I), r"\1（已隐去）"),
    (re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"), "（身份证号已隐去）"),
]


class IndexError_(Exception):
    """索引不可用（没有 / 版本不对 / 损坏）：调用方退出码 3。"""


# ---------------------------------------------------------------- 路径和小工具
def nfc(s):
    return unicodedata.normalize("NFC", str(s if s is not None else ""))


def ascii_lower(s):
    return "".join(c.lower() if c.isascii() else c for c in s)


def find_vault(explicit=None):
    cand = explicit or os.environ.get("KBINDEX_VAULT") or os.environ.get("QUERY_VAULT")
    if not cand:                                        # 再看配置 paths.vault
        try:
            sc = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
            if sc not in sys.path:
                sys.path.insert(0, sc)
            import prconfig
            cand = prconfig.path("paths.vault") or ""
        except Exception:  # noqa: BLE001
            cand = ""
    if cand:
        return os.path.realpath(os.path.expanduser(cand))
    d = os.path.dirname(os.path.realpath(__file__))
    for _ in range(8):
        if os.path.isdir(os.path.join(d, "wiki")) and os.path.isdir(os.path.join(d, ".vault-meta")):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return None


def default_db(vault):
    return os.environ.get("KBINDEX_DB") or os.path.join(vault, ".vault-meta", "kbindex.sqlite")


def build_tmp_path(db):
    return db[:-len(".sqlite")] + ".build.sqlite" if db.endswith(".sqlite") else db + ".build"


def lock_path(vault):
    return os.path.join(vault, ".vault-meta", "locks", "kbindex.lock")


def zone_of(rel):
    for prefix, name, rank in ZONES:
        if rel.startswith(prefix):
            return name, rank
    return "other", 6


CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")
CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def bigram_text(text):
    """中文的相邻两字组合（「老陈在」→「老陈 齐在」），给 2 个字的词用；只含汉字，其余字符不进。"""
    toks = []
    for m in CJK_RE.finditer(text):
        run = m.group()
        toks += [run[i:i + 2] for i in range(len(run) - 1)]
    return " ".join(toks)


def have_contentless_delete():
    try:
        c = sqlite3.connect(":memory:")
        c.execute("create virtual table t using fts5(x, content='', contentless_delete=1, tokenize='unicode61', detail=none)")
        c.close()
        return True
    except sqlite3.Error:
        return False


def have_fts5_trigram():
    try:
        c = sqlite3.connect(":memory:")
        c.execute("create virtual table t using fts5(x, tokenize='trigram', detail=none)")
        c.close()
        return True
    except sqlite3.Error:
        return False


def mask_sensitive(s):
    for pat, rep in SENS_RES:
        s = pat.sub(rep, s)
    return s


def like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Lock:
    """build/update 互斥（Unix 用 flock，进程结束自动放；Windows 用 msvcrt，没测过）。拿不到就抛 BlockingIOError。"""

    def __init__(self, vault):
        self.path = lock_path(vault)
        self.f = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "a+", encoding="utf-8")
        try:
            if fcntl:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            self.f.close()
            raise BlockingIOError(str(e))
        return self

    def __exit__(self, *a):
        try:
            if fcntl:
                fcntl.flock(self.f, fcntl.LOCK_UN)
            else:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.f.close()


# ---------------------------------------------------------------- 扫描磁盘
def scan_files(vault, roots):
    """→ [(rel_nfc, abs_path, mtime_ns, size)]，按 rel 排序。"""
    out = {}
    pre = vault + os.sep

    def rel_of(ap):
        return nfc((ap[len(pre):] if ap.startswith(pre) else ap).replace(os.sep, "/"))

    def walk(d):
        try:
            it = os.scandir(d)
        except OSError:
            return
        with it:
            ents = sorted(it, key=lambda e: e.name)
        for e in ents:
            name = e.name
            if name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if name not in SKIP_DIRS:
                        walk(e.path)
                elif name.endswith(EXTS):
                    st = e.stat()
                    if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_FILE_BYTES:
                        out[rel_of(e.path)] = (e.path, st.st_mtime_ns, st.st_size)
            except OSError:
                continue

    for root in roots:
        top = root if os.path.isabs(root) else os.path.join(vault, root)
        top = top.rstrip(os.sep)
        if os.path.isfile(top):
            try:
                st = os.stat(top)
            except OSError:
                continue
            if top.endswith(EXTS) and st.st_size <= MAX_FILE_BYTES:
                out[rel_of(top)] = (top, st.st_mtime_ns, st.st_size)
        elif os.path.isdir(top):
            walk(top)
    return [(rel, v[0], v[1], v[2]) for rel, v in sorted(out.items())]


# ---------------------------------------------------------------- 解析
def first_iso(s):
    m = ISO_RE.search(s)
    return "-".join(m.groups()) if m else ""


def clean_heading(s):
    s = re.sub(r"\[\[([^\]|]*\|)?([^\]]*)\]\]", r"\2", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = COMMENT_RE.sub("", s)
    return " ".join(s.replace("*", "").replace("`", "").split())[:200]


def parse_md(text, rel):
    """→ info{type,title,date}, sections[{ln,level,heading}], rows[(sec_idx,ln,d,key,text)]。"""
    lines = text.split("\n")          # 只按 \n 切行（CRLF 的 \r 在 strip 时去掉；单独的 \r 不算换行），行号才和 rg / sed / 编辑器一致
    fm, end = {}, None
    if lines and lines[0].strip() == "---":
        for j in range(1, min(len(lines), 400)):
            if lines[j].strip() in ("---", "..."):
                end = j
                break
    fm_rows = []
    if end is not None:
        cur = ""
        for j in range(1, end):
            raw = lines[j]
            m = FM_KEY_RE.match(raw)
            if m:
                cur = m.group(1).lower()
                fm.setdefault(cur, raw.split(":", 1)[1].strip().strip("\"'"))
            if raw.strip() and cur not in FM_SKIP_KEYS:
                fm_rows.append((j + 1, raw.strip()))
    base = ISO_RE.search(os.path.basename(rel))
    file_date = ""
    for k in ("date", "created", "updated"):
        if first_iso(fm.get(k, "")):
            file_date = first_iso(fm[k])
            break
    if not file_date and base:
        file_date = "-".join(base.groups())
    info = {"type": fm.get("type", "")[:60], "title": clean_heading(fm.get("title", ""))[:200] or os.path.splitext(os.path.basename(rel))[0], "date": file_date}
    sections = [{"ln": 1, "level": 0, "heading": ""}]
    sec_date = [""]
    rows = []
    for ln, s in fm_rows:
        rows.append((0, ln, file_date, "", s))
    stack = []
    cur_sec = 0
    in_fence = False
    for idx in range((end + 1) if end is not None else 0, len(lines)):
        s = lines[idx].strip()
        if not s:
            continue
        ln = idx + 1
        if FENCE_RE.match(s):
            in_fence = not in_fence
            continue
        if not in_fence:
            m = H_RE.match(s)
            if m:
                level, txt = len(m.group(1)), clean_heading(m.group(2))
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, txt))
                sections.append({"ln": ln, "level": level, "heading": " > ".join(t for _, t in stack)[:300]})
                sec_date.append(first_iso(txt) or "")
                cur_sec = len(sections) - 1
        if len(s) < 2 or SKIP_LINE_RE.match(s) or (COMMENT_ONLY_RE.match(s) and len(s) < 120):       # 短的纯注释行只是标记（锚点、auto-wechat 标记），长的带内容（wiki-save 条目）要留
            continue
        d = first_iso(s[:24]) or sec_date[cur_sec] or file_date
        rows.append((cur_sec, ln, d, "", s[:MAX_ROW_CHARS]))
    return info, sections, rows


def flat_value(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return " ".join(v.split())
    if isinstance(v, list):
        return "、".join(x for x in (flat_value(i) for i in v) if x)
    if isinstance(v, dict):
        return "{" + "；".join(f"{k}={x}" for k, x in ((k, flat_value(val)) for k, val in v.items()) if x) + "}"
    return str(v)


def parse_jsonl(text, rel):
    stem = os.path.splitext(os.path.basename(rel))[0]
    rows = []
    for idx, line in enumerate(text.split("\n")):
        s = line.strip()
        if not s:
            continue
        key, d = "", ""
        try:
            obj = json.loads(s)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            key = flat_value(obj.get("id") or obj.get("key") or "")[:80]
            for k in DATE_KEYS:
                if first_iso(flat_value(obj.get(k))):
                    d = first_iso(flat_value(obj.get(k)))
                    break
            ordered = [k for k in DATA_FIRST_KEYS if k in obj] + [k for k in obj if k not in DATA_FIRST_KEYS]      # 编号、名字、日期、金额这些放前面，说明和证据放后面
            body = " | ".join(f"{k}: {x}" for k, x in ((k, flat_value(obj[k])) for k in ordered) if x != "")
        else:
            body = " ".join(s.split())
        body = nfc(body)[:MAX_ROW_CHARS]
        if len(body) >= 2:
            rows.append((0, idx + 1, d, nfc(key), body))
    info = {"type": "data", "title": stem, "date": ""}
    sections = [{"ln": 1, "level": 0, "heading": f"表 {stem}"}]
    return info, sections, rows


def read_file(ap):
    """→ (raw 字节, sha1)。读不了或含 NUL 的文件当成「没有内容」入账（0 行，但 mtime/大小/哈希照记，免得每次 update 都当成新增）。"""
    try:
        with open(ap, "rb") as f:
            raw = f.read()
    except OSError:
        return b"", ""
    sha = hashlib.sha1(raw).hexdigest()
    if b"\x00" in raw[:4096]:
        return b"", sha
    return raw, sha


def parse_file(rel, raw):
    text = nfc(raw.decode("utf-8", errors="replace"))
    return parse_jsonl(text, rel) if rel.endswith(".jsonl") else parse_md(text, rel)


# ---------------------------------------------------------------- 建库
SCHEMA_SQL = """
create table meta(key text primary key, value text);
create table files(id integer primary key, path text unique, zone text, zr integer, ptype text, title text, date text,
                   mtime_ns integer, size integer, sha1 text, nrows integer);
create table sections(id integer primary key, file_id integer, ln integer, level integer, heading text);
create table rows(id integer primary key, file_id integer, sec_id integer, ln integer, d text, key text, text text);
"""
INDEX_SQL = """
create index if not exists rows_file on rows(file_id);
create index if not exists sections_file on sections(file_id);
"""
FTS_SQL = "create virtual table fts using fts5(text, content='rows', content_rowid='id', tokenize='trigram', detail=none)"
BG_SQL = "create virtual table bg using fts5(t, content='', contentless_delete=1, tokenize='unicode61', detail=none)"


def insert_file(conn, rel, ap, mtime_ns, size, raw, sha):
    """把一个文件的 files / sections / rows 写进库；返回 rows 数。不碰 fts。"""
    info, sections, rows = parse_file(rel, raw)
    zone, zr = zone_of(rel)
    cur = conn.execute("insert into files(path,zone,zr,ptype,title,date,mtime_ns,size,sha1,nrows) values(?,?,?,?,?,?,?,?,?,?)",
                       (rel, zone, zr, info["type"], info["title"], info["date"], mtime_ns, size, sha, len(rows)))
    fid = cur.lastrowid
    sec_ids = []
    for s in sections:
        sec_ids.append(conn.execute("insert into sections(file_id,ln,level,heading) values(?,?,?,?)", (fid, s["ln"], s["level"], s["heading"])).lastrowid)
    conn.executemany("insert into rows(file_id,sec_id,ln,d,key,text) values(?,?,?,?,?,?)",
                     [(fid, sec_ids[si], ln, d, key, text) for si, ln, d, key, text in rows])
    return len(rows)


def has_bg(conn):
    return conn.execute("select 1 from sqlite_master where name='bg'").fetchone() is not None


def delete_file(conn, fid):
    conn.execute("insert into fts(fts, rowid, text) select 'delete', id, text from rows where file_id=?", (fid,))
    if has_bg(conn):
        conn.execute("delete from bg where rowid in (select id from rows where file_id=?)", (fid,))
    conn.execute("delete from rows where file_id=?", (fid,))
    conn.execute("delete from sections where file_id=?", (fid,))
    conn.execute("delete from files where id=?", (fid,))


def set_meta(conn, **kw):
    for k, v in kw.items():
        conn.execute("insert or replace into meta(key,value) values(?,?)", (k, str(v)))


def stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def do_build(vault, db, roots, log=print):
    """全量重建到 db：先写 *.build.sqlite，成功后原子替换。返回统计 dict。"""
    if not have_fts5_trigram():
        raise IndexError_("本机 SQLite 不支持 FTS5 trigram（需要 3.34 以上）")
    tmp = build_tmp_path(db)
    os.makedirs(os.path.dirname(db), exist_ok=True)
    for p in (tmp, tmp + "-journal"):
        if os.path.exists(p):
            os.remove(p)
    t0 = time.time()
    conn = sqlite3.connect(tmp)
    try:
        conn.execute("pragma journal_mode=off")
        conn.execute("pragma synchronous=off")
        conn.executescript(SCHEMA_SQL)
        files = scan_files(vault, roots)
        nrows = skipped = 0
        for rel, ap, mt, sz in files:
            raw, sha = read_file(ap)
            if not raw and sz:
                skipped += 1
            nrows += insert_file(conn, rel, ap, mt, sz, raw, sha)
        conn.executescript(INDEX_SQL)
        t1 = time.time()
        conn.execute(FTS_SQL)
        conn.execute("insert into fts(fts) values('rebuild')")
        bigram = have_contentless_delete()
        if bigram:                                          # 2 个汉字的词（人名）用：比 LIKE 扫描快两个数量级，多约 20% 体积
            conn.execute(BG_SQL)
            batch = []
            for rid, text in conn.execute("select id, text from rows"):
                bt = bigram_text(text)
                if bt:
                    batch.append((rid, bt))
                if len(batch) >= 50000:
                    conn.executemany("insert into bg(rowid, t) values(?, ?)", batch)
                    batch = []
            if batch:
                conn.executemany("insert into bg(rowid, t) values(?, ?)", batch)
        n_files = conn.execute("select count(*) from files").fetchone()[0]
        n_secs = conn.execute("select count(*) from sections").fetchone()[0]
        set_meta(conn, schema=SCHEMA, built_at=stamp(), updated_at=stamp(), vault=vault, roots=json.dumps(list(roots), ensure_ascii=False),
                 n_files=n_files, n_rows=nrows, n_sections=n_secs, sqlite=sqlite3.sqlite_version, has_bigram=int(bigram),
                 build_seconds=round(time.time() - t0, 1))
        conn.commit()
    except BaseException:
        conn.close()
        for p in (tmp, tmp + "-journal"):
            if os.path.exists(p):
                os.remove(p)
        raise
    conn.close()
    try:
        os.chmod(tmp, 0o600)                 # 里面是 wiki 全文，权限和个人文件一样只给本人
    except OSError:
        pass
    sc = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    if sc not in sys.path:
        sys.path.insert(0, sc)
    import portable
    portable.replace(tmp, db, copy_fallback=True)                          # Windows 上刚写完的库常被杀毒软件暂时占着，改名会被拒，portable.replace 会等一下再试
    for sfx in ("-journal", "-wal", "-shm"):          # 旧库的残留日志不能配新库
        if os.path.exists(db + sfx):
            os.remove(db + sfx)
    return {"files": n_files, "rows": nrows, "sections": n_secs, "skipped": skipped, "seconds": round(time.time() - t0, 1),
            "parse_seconds": round(t1 - t0, 1), "size": os.path.getsize(db)}


def open_rw(db):
    conn = sqlite3.connect(db, timeout=10)
    check_schema(conn)
    return conn


def check_schema(conn):
    try:
        v = conn.execute("select value from meta where key='schema'").fetchone()
    except sqlite3.DatabaseError as e:
        raise IndexError_(f"索引打不开或损坏（{e}）；先跑 build") from e
    if not v or str(v[0]) != str(SCHEMA):
        raise IndexError_(f"索引版本不对（{v[0] if v else '无'} ≠ {SCHEMA}）；先跑 build")


def get_meta(conn):
    return {k: v for k, v in conn.execute("select key,value from meta")}


def drift(conn, vault, roots):
    """索引和磁盘比：→ (added[rel], changed[rel], removed[rel])。changed 只看 mtime+大小（update 里再用内容哈希剔掉没变的）。"""
    old = {p: (m, s) for p, m, s in conn.execute("select path,mtime_ns,size from files")}
    cur = {rel: (mt, sz) for rel, ap, mt, sz in scan_files(vault, roots)}
    added = sorted(set(cur) - set(old))
    removed = sorted(set(old) - set(cur))
    changed = sorted(p for p in set(cur) & set(old) if cur[p] != old[p])
    return added, changed, removed


def do_update(vault, db, log=print):
    conn = open_rw(db)
    try:
        meta = get_meta(conn)
        roots = json.loads(meta.get("roots") or "[]") or list(DEFAULT_ROOTS)
        t0 = time.time()
        scan = {rel: (ap, mt, sz) for rel, ap, mt, sz in scan_files(vault, roots)}
        old = {p: (i, m, s, h) for i, p, m, s, h in conn.execute("select id,path,mtime_ns,size,sha1 from files")}
        added = sorted(set(scan) - set(old))
        removed = sorted(set(old) - set(scan))
        maybe = sorted(p for p in set(scan) & set(old) if scan[p][1:] != old[p][1:3])
        n_add = n_chg = n_del = n_touch = 0
        conn.execute("begin")
        for rel in removed:
            delete_file(conn, old[rel][0])
            n_del += 1
        for rel in maybe:
            ap, mt, sz = scan[rel]
            raw, sha = read_file(ap)
            if sha == old[rel][3]:
                conn.execute("update files set mtime_ns=?, size=? where id=?", (mt, sz, old[rel][0]))
                n_touch += 1
                continue
            delete_file(conn, old[rel][0])
            insert_rows_fts(conn, rel, ap, mt, sz, raw, sha)
            n_chg += 1
        for rel in added:
            ap, mt, sz = scan[rel]
            raw, sha = read_file(ap)
            insert_rows_fts(conn, rel, ap, mt, sz, raw, sha)
            n_add += 1
        n_files = conn.execute("select count(*) from files").fetchone()[0]
        n_rows = conn.execute("select count(*) from rows").fetchone()[0]
        n_secs = conn.execute("select count(*) from sections").fetchone()[0]
        set_meta(conn, updated_at=stamp(), n_files=n_files, n_rows=n_rows, n_sections=n_secs)
        conn.commit()
        if n_add + n_chg + n_del > 200:
            conn.execute("insert into fts(fts) values('optimize')")
            conn.commit()
        return {"added": n_add, "changed": n_chg, "removed": n_del, "touched_only": n_touch, "files": n_files, "rows": n_rows,
                "seconds": round(time.time() - t0, 2)}
    except BaseException:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def insert_rows_fts(conn, rel, ap, mt, sz, raw, sha):
    insert_file(conn, rel, ap, mt, sz, raw, sha)
    fid = conn.execute("select id from files where path=?", (rel,)).fetchone()[0]
    conn.execute("insert into fts(rowid, text) select id, text from rows where file_id=?", (fid,))
    if has_bg(conn):
        conn.executemany("insert into bg(rowid, t) values(?, ?)",
                         [(rid, bt) for rid, bt in ((rid, bigram_text(text)) for rid, text in conn.execute("select id, text from rows where file_id=?", (fid,))) if bt])


# ---------------------------------------------------------------- 指纹
def digest_of(conn):
    """索引内容的指纹：路径、分区、type、标题、日期，每行的行号、标题链、日期、编号、正文。不含任何自增编号和 mtime。"""
    h = hashlib.sha256()
    n = 0
    q = ("select f.path,f.zone,f.ptype,f.title,f.date,r.ln,s.heading,r.d,r.key,r.text from rows r join files f on f.id=r.file_id "
         "join sections s on s.id=r.sec_id order by f.path, r.ln, r.key")
    for rec in conn.execute(q):
        h.update(json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        h.update(b"\n")
        n += 1
    # 没有行的文件也算（路径进指纹）
    for (p,) in conn.execute("select path from files where nrows=0 order by path"):
        h.update(("EMPTY:" + p + "\n").encode("utf-8"))
    return h.hexdigest(), n


# ---------------------------------------------------------------- 查询
def term_variants(t):
    """一个词的几种写法：4 位以上的纯数字（含千分位、小数）互相等价。"""
    out = [t]
    if NUM_RE.fullmatch(t):
        base = t.replace(",", "")
        if "." in base:
            ip, fp = base.split(".", 1)
            if set(fp) <= {"0"}:
                base = ip
        digits = base.replace(".", "")
        if len(digits) >= 4:
            out.append(base)
            if "." not in base:
                out.append(f"{int(base):,}")
    seen, res = set(), []
    for v in out:
        if v not in seen:
            seen.add(v)
            res.append(v)
    return res


def trigram_expr(v, cap=8):
    grams = []
    for i in range(len(v) - 2):
        g = v[i:i + 3]
        if g not in grams:
            grams.append(g)
    if len(grams) > cap:                     # 长词：均匀挑几个三元组筛，最后由原文核对兜底
        step = (len(grams) - 1) / (cap - 1)
        grams = [grams[round(i * step)] for i in range(cap)]
    return " AND ".join('"' + g.replace('"', '""') + '"' for g in grams)


def compile_terms(args, exact=False):
    terms = []
    for a in args:
        a = nfc(a).strip()
        for p in ([a] if exact else a.split()):
            p = ascii_lower(p.strip())
            if p and p not in terms:
                terms.append(p)
    return terms


def snippet(text, terms, maxlen):
    """围着第一个命中截一段；密钥、口令、身份证号先遮；HTML 注释去掉（命中只在注释里时保留）。"""
    low = ascii_lower(text)
    stripped = " ".join(COMMENT_RE.sub("", text).split())
    sl = ascii_lower(stripped)
    flat_vars = [v for t in terms for v in term_variants(t)]
    s, lw = (stripped, sl) if any(v in sl for v in flat_vars) else (text, low)
    s = mask_sensitive(s)
    lw = ascii_lower(s)
    if len(s) <= maxlen:
        return s
    pos = [lw.find(v) for v in flat_vars if v in lw]
    i = min(pos) if pos else 0
    a = max(0, i - 60)
    b = min(len(s), a + maxlen)
    return ("……" if a else "") + s[a:b] + ("……" if b < len(s) else "")


class Index:
    def __init__(self, conn, db, vault):
        self.conn, self.db, self.vault = conn, db, vault
        self.meta = get_meta(conn)
        self.roots = json.loads(self.meta.get("roots") or "[]") or list(DEFAULT_ROOTS)
        self.use_bigram = has_bg(conn)              # 测试里可以改成 False，强制走 LIKE，对照两条路结果一样

    @classmethod
    def open(cls, vault=None, db=None, strict=False):
        """只读打开。没有索引 / 版本不对：strict=False 返回 None，strict=True 抛 IndexError_。"""
        vault = vault or find_vault()
        try:
            if not vault:
                raise IndexError_("找不到知识库根目录（用 --vault 或环境变量 KBINDEX_VAULT 指定）")
            db = db or default_db(vault)
            if not os.path.isfile(db):
                raise IndexError_(f"没有索引文件：{db}；先跑 python3 {os.path.abspath(__file__)} build")
            # 不用 mode=ro：SQLite 3.51（系统自带 python3.9）上，只读连接做 FTS5 查询时，同时在 update 的写连接会报 disk I/O error（3.53 没有）。
            # 改成普通连接 + query_only，照样一条写语句都执行不了；顺带，万一撞上崩溃留下的热日志，普通连接能先回滚好。
            conn = sqlite3.connect(db, timeout=10, isolation_level=None)
            conn.execute("pragma query_only=1")
            check_schema(conn)
            return cls(conn, db, vault)
        except IndexError_:
            if strict:
                raise
            return None

    def close(self):
        self.conn.close()

    @contextlib.contextmanager
    def snapshot(self):
        """一次查询里的好几条 SELECT 要看同一个版本：先 BEGIN 持住读锁（update 的提交要等它放开，等几毫秒），否则 update 中途提交会让后面按编号取行时找不到。"""
        self.conn.execute("begin")
        try:
            yield
        finally:
            self.conn.execute("rollback")

    # --- 新鲜度
    def fresh(self):
        """→ (True, "") 或 (False, 原因)。要走一遍磁盘 stat（约 0.1~0.2 秒）。"""
        added, changed, removed = drift(self.conn, self.vault, self.roots)
        if not (added or changed or removed):
            return True, ""
        return False, f"改过 {len(changed)} 页、新增 {len(added)} 页、删除 {len(removed)} 页"

    # --- 词 → 行
    def _path_sql(self, prefixes):
        if not prefixes:
            return "", []
        ors, params = [], []
        for p in prefixes:
            p = nfc(p).lstrip("./") if not os.path.isabs(p) else nfc(p)
            ors.append("substr(f.path,1,?)=?")
            params += [len(p), p]
        return " AND (" + " OR ".join(ors) + ")", params

    def _term_cond(self, variants):
        """一个词（含几种写法）的 SQL 条件：能用 trigram / 汉字二元组先筛就先筛，再一律用 LIKE 在原文上核一遍（所以筛出来的是超集也不会误中）。"""
        conds, params = [], []
        if all(len(v) >= 3 for v in variants):
            conds.append("r.id in (select rowid from fts where fts match ?)")
            params.append(" OR ".join("(" + trigram_expr(v) + ")" for v in variants))
        elif self.use_bigram and len(variants) == 1 and len(variants[0]) == 2 and all(CJK_CHAR_RE.fullmatch(c) for c in variants[0]):
            conds.append("r.id in (select rowid from bg where bg match ?)")
            params.append('"' + variants[0] + '"')
        conds.append("(" + " OR ".join("r.text like ? escape '\\'" for _ in variants) + ")")
        params += ["%" + like_escape(v) + "%" for v in variants]
        return conds, params

    def _term_rows(self, variants, prefixes, since=""):
        """→ [(row_id, file_id, sec_id, ln, d)]。since（YYYY-MM-DD）给了就只要日期不早于它的行（没有日期的行不算）。"""
        conds, params = self._term_cond(variants)
        if since:
            conds.append("r.d >= ?")
            params.append(since)
        psql, pparams = self._path_sql(prefixes)
        sql = f"select r.id, r.file_id, r.sec_id, r.ln, r.d from rows r join files f on f.id=r.file_id where {' and '.join(conds)}{psql}"
        return self.conn.execute(sql, params + pparams).fetchall()

    def pages_with_any(self, terms, prefixes=None):
        with self.snapshot():
            return self._pages_with_any(terms, prefixes)

    def _pages_with_any(self, terms, prefixes):
        """含任一词的页（相对路径集合）。给 query.py 这类「自己读页、自己判断」的调用方当预筛：是超集（词在原文里按子串出现就算）。"""
        out = set()
        for t in compile_terms(terms, exact=True):
            conds, params = self._term_cond(term_variants(t))
            psql, pp = self._path_sql(prefixes)
            sql = f"select distinct f.path from rows r join files f on f.id=r.file_id where {' and '.join(conds)}{psql}"
            out.update(p for (p,) in self.conn.execute(sql, params + pp))
        return out

    def scan_candidates(self, terms, abs_paths):
        """给「自己读页、自己判断」的调用方（query.py 的 zone_rows）用：abs_paths 里哪些页还得自己读。
        规则按页判断，所以不要求整个索引是最新的：页不在索引里、或磁盘上的 mtime/大小和入库时不同（索引之后改过）→ 一定要读；
        页和入库时一样 → 只有含任一词（子串，超集）的才读，其余确定没有命中，可以不读。返回要读的路径集合。"""
        with self.snapshot():
            hit_rel = self._pages_with_any(terms, None)
            known = {p: (m, sz) for p, m, sz in self.conn.execute("select path,mtime_ns,size from files")}
        pre = self.vault + os.sep
        must = set()
        for ap in abs_paths:
            rel = nfc(ap[len(pre):] if ap.startswith(pre) else ap).replace(os.sep, "/")
            try:
                st = os.stat(ap)
            except OSError:
                must.add(ap)
                continue
            if known.get(rel) != (st.st_mtime_ns, st.st_size) or rel in hit_rel:
                must.add(ap)
        return must

    # --- 搜索
    def search(self, raw_terms, prefixes=None, limit=20, per_page=5, exact=False, since=""):
        with self.snapshot():
            return self._search(raw_terms, prefixes, limit, per_page, exact, since)

    def _search(self, raw_terms, prefixes, limit, per_page, exact, since):
        terms = compile_terms(raw_terms, exact=exact)
        if not terms:
            return {"terms": [], "items": [], "total": 0, "pages": 0, "levels": [0, 0, 0, 0], "shown": 0, "capped": 0, "per_term": []}
        hits = [self._term_rows(term_variants(t), prefixes, since) for t in terms]
        per_term = [len(h) for h in hits]
        if len(terms) == 1:                                   # 单词：没有「级别」，每个命中行一条
            files = {h[1] for h in hits[0]}
            items = [{"level": 0, "fid": fid, "ln": ln, "ln2": ln, "sid": sid, "rids": [rid], "d": d} for rid, fid, sid, ln, d in hits[0]]
        else:
            files = set.intersection(*[{h[1] for h in hs} for hs in hits])
            items = self._multi_items(terms, hits, files)
        fmeta = self._file_meta(files)
        levels = [0, 0, 0, 0]
        for it in items:
            levels[it["level"]] += 1
        pages = len({it["fid"] for it in items})
        # 排序：级别 > 来源权重 > 日期倒序 > 路径 > 行号（稳定排序，从最不重要的键开始）
        items.sort(key=lambda it: (fmeta[it["fid"]]["path"], it["ln"]))
        items.sort(key=lambda it: it["d"] or fmeta[it["fid"]]["date"], reverse=True)
        items.sort(key=lambda it: fmeta[it["fid"]]["zr"])
        items.sort(key=lambda it: it["level"])
        shown, per_file, capped = [], {}, 0
        for it in items:
            key = (it["fid"], it["level"])
            c = per_file.get(key, 0)
            if per_page and c >= per_page and fmeta[it["fid"]]["zone"] != "data":      # data 表里每条记录互相独立，不折叠
                capped += 1
                continue
            per_file[key] = c + 1
            shown.append(it)
        total = len(items)
        shown = shown[:limit] if limit else shown
        self._fill(shown, fmeta, terms)
        return {"terms": terms, "items": shown, "total": total, "pages": pages, "levels": levels, "shown": len(shown),
                "capped": capped, "per_term": per_term}

    def _file_meta(self, fids):
        out = {}
        fids = list(fids)
        for i in range(0, len(fids), 500):
            chunk = fids[i:i + 500]
            q = "select id,path,zone,zr,ptype,title,date from files where id in (%s)" % ",".join("?" * len(chunk))
            for fid, path, zone, zr, ptype, title, date in self.conn.execute(q, chunk):
                out[fid] = {"path": path, "zone": zone, "zr": zr, "type": ptype, "title": title, "date": date}
        return out

    def _multi_items(self, terms, hits, files):
        """多个词：同一行 > 相邻几行 > 同一节 > 同一页，一个文件里每一级各自成条。"""
        k = len(terms)
        by_file = [{} for _ in range(k)]
        for i, hs in enumerate(hits):
            for rid, fid, sid, ln, d in hs:
                if fid in files:
                    by_file[i].setdefault(fid, []).append((ln, sid, rid, d))
        items = []
        for fid in files:
            lists = [sorted(by_file[i][fid]) for i in range(k)]
            ln_maps = [{ln: (sid, rid, d) for ln, sid, rid, d in lst} for lst in lists]
            common = sorted(set.intersection(*[set(m) for m in ln_maps]))
            covered = set()
            for ln in common:                                                     # 同一行
                sid, rid, d = ln_maps[0][ln]
                items.append({"level": 0, "fid": fid, "ln": ln, "ln2": ln, "sid": sid, "rids": [rid], "d": d})
                covered.add(ln)
            covered_secs = {ln_maps[0][ln][0] for ln in common}
            pivot = min(range(k), key=lambda i: len(lists[i]))
            adj_secs = set()
            for ln, sid, rid, d in lists[pivot]:                                  # 相邻几行
                if ln in covered:
                    continue
                pick = [(ln, sid, rid, d)]
                ok = True
                for j in range(k):
                    if j == pivot:
                        continue
                    near = [x for x in lists[j] if abs(x[0] - ln) <= ADJ_LINES and x[0] not in covered]
                    if not near:
                        ok = False
                        break
                    pick.append(min(near, key=lambda x: (abs(x[0] - ln), x[0])))
                if not ok:
                    continue
                lns = [p[0] for p in pick]
                if any(l in covered for l in lns):
                    continue
                rids = []
                for p in sorted(pick):
                    if p[2] not in rids:
                        rids.append(p[2])
                items.append({"level": 1, "fid": fid, "ln": min(lns), "ln2": max(lns), "sid": pick[0][1], "rids": rids, "d": max((p[3] for p in pick), default="")})
                covered.update(range(min(lns), max(lns) + 1))
                adj_secs.update(p[1] for p in pick)
            sec_sets = [{x[1] for x in lst} for lst in lists]
            reported = False
            for sid in sorted(set.intersection(*sec_sets) - covered_secs - adj_secs):      # 同一节
                pick = [min(x for x in lists[j] if x[1] == sid) for j in range(k)]
                rids = []
                for p in sorted(pick):
                    if p[2] not in rids:
                        rids.append(p[2])
                items.append({"level": 2, "fid": fid, "ln": min(p[0] for p in pick), "ln2": max(p[0] for p in pick), "sid": sid, "rids": rids,
                              "d": max((p[3] for p in pick), default="")})
                reported = True
            if not common and not reported and not any(it["fid"] == fid for it in items):      # 同一页的不同处
                pick = [lists[j][0] for j in range(k)]
                rids = []
                for p in sorted(pick):
                    if p[2] not in rids:
                        rids.append(p[2])
                items.append({"level": 3, "fid": fid, "ln": min(p[0] for p in pick), "ln2": max(p[0] for p in pick), "sid": pick[0][1], "rids": rids,
                              "d": max((p[3] for p in pick), default="")})
        return items

    def _fill(self, items, fmeta, terms):
        """补上要显示的行文字和标题。"""
        rids = sorted({r for it in items for r in it["rids"]})
        rows = {}
        for i in range(0, len(rids), 500):
            chunk = rids[i:i + 500]
            q = ("select r.id,r.ln,r.key,r.text,s.heading from rows r join sections s on s.id=r.sec_id where r.id in (%s)" % ",".join("?" * len(chunk)))
            for rid, ln, key, text, heading in self.conn.execute(q, chunk):
                rows[rid] = (ln, key, text, heading)
        for it in items:
            fm = fmeta[it["fid"]]
            it.update(path=fm["path"], zone=fm["zone"], type=fm["type"], title=fm["title"], date=it["d"] or fm["date"])
            lines = []
            for rid in it["rids"]:
                ln, key, text, heading = rows[rid]
                lines.append({"ln": ln, "key": key, "text": snippet(text, terms, SNIP_LEN_DATA if fm["zone"] == "data" else SNIP_LEN)})
            lines.sort(key=lambda x: x["ln"])
            it["lines"] = lines
            it["heading"] = rows[it["rids"][0]][3]
            del it["rids"], it["sid"], it["fid"], it["d"]


# ---------------------------------------------------------------- 命令行
def fmt_items(res, ix, args, drift_note, ms):
    out = []
    meta = ix.meta
    scope = ("｜范围：" + "、".join(args.path)) if args.path else ""
    out.append(f"查：{' '.join(res['terms'])}{scope}｜索引：{meta.get('updated_at', '?')}，{meta.get('n_files', '?')} 页 {meta.get('n_rows', '?')} 行｜用时 {ms} 毫秒")
    if drift_note:
        out.append(f"警告：索引落后（{drift_note}），这次的结果可能漏；先跑 python3 {os.path.abspath(__file__)} update")
    multi = len(res["terms"]) > 1
    for it in res["items"]:
        head = f"{it['path']}:{it['lines'][0]['ln']}" + (f"-{it['lines'][-1]['ln']}" if len(it["lines"]) > 1 else "")
        meta_bits = [it["date"] or "无日期", it["zone"] + (f"/{it['type']}" if it["type"] and it["type"] != it["zone"] else "")]
        tag = f"[{LEVEL_NAMES[it['level']]}] " if multi else ""
        sec = f"｜§{it['heading']}" if it["heading"] else ""
        key = f"｜{it['lines'][0]['key']}" if it["lines"][0]["key"] else ""
        if len(it["lines"]) == 1:
            out.append(f"{tag}{head}｜{'｜'.join(meta_bits)}{sec}{key}｜{it['lines'][0]['text']}")
        else:
            out.append(f"{tag}{head}｜{'｜'.join(meta_bits)}{sec}")
            for ln in it["lines"]:
                out.append(f"    {ln['ln']}: {ln['text']}")
    if multi:
        lv = "、".join(f"{LEVEL_NAMES[i]} {n}" for i, n in enumerate(res["levels"]) if n)
        tail = f"共 {res['total']} 条（{lv or '无'}），分布在 {res['pages']} 页，显示 {res['shown']} 条"
    else:
        tail = f"共 {res['total']} 处命中，分布在 {res['pages']} 页，显示 {res['shown']} 条"
    if args.per_page:
        tail += f"（每页最多列 {args.per_page} 处，被折叠 {res['capped']} 处）"
    if res["total"] > res["shown"] + res["capped"] and args.limit:
        tail += f"；还有 {res['total'] - res['shown'] - res['capped']} 条被 --limit {args.limit} 截掉"
    out.append(tail)
    if multi and not res["total"]:
        out.append("说明：每个词单独出现的行数：" + "；".join(f"「{t}」{n} 行" for t, n in zip(res["terms"], res["per_term"])) + "（有 0 就是那个词本身没搜到，换写法再试）")
    return "\n".join(out)


def build_parser():
    p = argparse.ArgumentParser(prog="kbindex.py", description="知识库本机全文索引（SQLite FTS5）")
    p.add_argument("--vault", help="知识库根目录（默认从本文件位置推；或环境变量 KBINDEX_VAULT / QUERY_VAULT）")
    p.add_argument("--db", help="索引文件（默认 <知识库>/.vault-meta/kbindex.sqlite；或环境变量 KBINDEX_DB）")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, h in (("build", "全量重建"), ("update", "增量更新"), ("status", "状态（只读）"), ("digest", "内容指纹"), ("verify", "另建一份新的，和现有索引比指纹")):
        s = sub.add_parser(name, help=h)
        if name in ("build", "verify"):
            s.add_argument("--root", action="append", help="索引的目录（相对知识库根；可重复；默认 wiki 和 data）")
    s = sub.add_parser("search", help="搜索（只读）")
    s.add_argument("terms", nargs="+")
    s.add_argument("--path", action="append", help="只看这个路径前缀下的（相对知识库根，如 wiki/people/ 或 data/money；可重复）")
    s.add_argument("--since", help="只看日期不早于这天的行（YYYY-MM-DD；行没有日期的不算）")
    s.add_argument("--days", type=int, help="只看最近 N 天（等价于 --since 今天-N）")
    s.add_argument("--limit", type=int, default=20, help="最多显示几条（默认 20；0 不限）")
    s.add_argument("--per-page", type=int, default=5, help="每页最多列几处（默认 5；0 不限）")
    s.add_argument("--exact", action="store_true", help="每个参数当作一个整体（里面的空格也要匹配）")
    s.add_argument("--json", action="store_true", help="输出 JSON")
    s.add_argument("--no-check", action="store_true", help="不查磁盘有没有比索引新的（省 0.1~0.2 秒）")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    vault = find_vault(args.vault)
    if not vault:
        print("找不到知识库根目录：用 --vault 或环境变量 KBINDEX_VAULT 指定", file=sys.stderr)
        return 3
    db = args.db or default_db(vault)
    try:
        if args.cmd == "build":
            roots = tuple(args.root) if args.root else DEFAULT_ROOTS
            with Lock(vault):
                st = do_build(vault, db, roots)
            print(f"建好了：{db}\n  {st['files']} 页，{st['rows']} 行，{st['sections']} 节；索引文件 {st['size'] / 1e6:.1f} MB；用时 {st['seconds']} 秒（解析入库 {st['parse_seconds']} 秒）"
                  + (f"；{st['skipped']} 个含 NUL 或读不了的文件只记账、不索引内容" if st["skipped"] else ""))
            return 0
        if args.cmd == "update":
            with Lock(vault):
                st = do_update(vault, db)
            print(f"更新完：新增 {st['added']} 页，改动 {st['changed']} 页，删除 {st['removed']} 页（只改了 mtime 没改内容 {st['touched_only']} 页）；现在 {st['files']} 页 {st['rows']} 行；用时 {st['seconds']} 秒")
            return 0
        ix = Index.open(vault, db, strict=True)
        try:
            if args.cmd == "status":
                added, changed, removed = drift(ix.conn, vault, ix.roots)
                m = ix.meta
                print(f"索引：{db}（{os.path.getsize(db) / 1e6:.1f} MB）\n  建于 {m.get('built_at')}，最近更新 {m.get('updated_at')}，建一次 {m.get('build_seconds')} 秒\n"
                      f"  {m.get('n_files')} 页 {m.get('n_rows')} 行 {m.get('n_sections')} 节；范围 {m.get('roots')}；SQLite {m.get('sqlite')}\n"
                      f"  和磁盘比：新增 {len(added)}，改动 {len(changed)}，删除 {len(removed)}" + ("（需要 update）" if added or changed or removed else "（最新）"))
                for lab, lst in (("新增", added), ("改动", changed), ("删除", removed)):
                    for p in lst[:5]:
                        print(f"    {lab}：{p}")
                return 0
            if args.cmd == "digest":
                h, n = digest_of(ix.conn)
                print(f"{h}  {n} 行")
                return 0
            if args.cmd == "verify":
                roots = tuple(args.root) if args.root else tuple(ix.roots)
                tmp = os.path.join(os.path.dirname(db), "kbindex.verify.sqlite")
                with Lock(vault):
                    st = do_build(vault, tmp, roots)
                fresh = None
                try:
                    fresh = Index.open(vault, tmp, strict=True)
                    h2, n2 = digest_of(fresh.conn)
                    h1, n1 = digest_of(ix.conn)
                    if h1 == h2:
                        print(f"一致：现有索引和新建的完全相同（{n1} 行，指纹 {h1[:16]}）；新建用时 {st['seconds']} 秒")
                        return 0
                    print(f"不一致：现有 {n1} 行（{h1[:16]}），新建 {n2} 行（{h2[:16]}）")
                    a = {p: c for p, c in ix.conn.execute("select f.path, count(*) from rows r join files f on f.id=r.file_id group by f.path")}
                    b = {p: c for p, c in fresh.conn.execute("select f.path, count(*) from rows r join files f on f.id=r.file_id group by f.path")}
                    diff = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))
                    for p in diff[:20]:
                        print(f"    {p}：现有 {a.get(p, 0)} 行，新建 {b.get(p, 0)} 行")
                    fresh.close()
                    return 1
                finally:
                    if fresh is not None:
                        fresh.close()          # 先关再删（Windows 上没关的数据库文件删不掉）
                    for sfx in ("", "-journal"):
                        if os.path.exists(tmp + sfx):
                            os.remove(tmp + sfx)
            # search
            if args.limit < 0 or args.per_page < 0:
                print("--limit / --per-page 不能是负数", file=sys.stderr)
                return 2
            t0 = time.time()
            note = ""
            if not args.no_check:
                ok, why = ix.fresh()
                note = "" if ok else why
            since = args.since or ""
            if args.days:
                try:
                    since = (dt.date.today() - dt.timedelta(days=args.days)).isoformat()
                except (OverflowError, ValueError):
                    since = "0001-01-01"
            if since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
                print("--since 要写成 YYYY-MM-DD", file=sys.stderr)
                return 2
            res = ix.search(args.terms, prefixes=args.path, limit=args.limit, per_page=args.per_page, exact=args.exact, since=since)
            ms = round((time.time() - t0) * 1000)
            if args.json:
                print(json.dumps({"terms": res["terms"], "total": res["total"], "pages": res["pages"], "levels": res["levels"], "shown": res["shown"],
                                  "capped": res["capped"], "per_term": res["per_term"], "stale": note, "index_updated_at": ix.meta.get("updated_at"),
                                  "ms": ms, "items": res["items"]}, ensure_ascii=False, indent=1))
            else:
                print(fmt_items(res, ix, args, note, ms))
            return 0
        finally:
            ix.close()
    except IndexError_ as e:
        print(f"索引不可用：{e}", file=sys.stderr)
        return 3
    except BlockingIOError:
        print("别的 build/update/verify 正在跑（kbindex.lock 被占用），稍后再试", file=sys.stderr)
        return 75
    except sqlite3.DatabaseError as e:
        print(f"索引读写出错（{e}）；索引随时可以重建：先跑 build", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
