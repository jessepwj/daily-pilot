#!/usr/bin/env python3
"""todos —— 待办账本的仓库正本 data/todos/todos.jsonl（2026-10-20 第 8 步后半，记忆层改造计划第 6 步）。

为什么搬：待办账本原来只在外接盘 <时间线>/理解/_ledger.json，盘不在（在 Windows、在别的会话里）就查不到，query.py 也根本不读它——
「约 10-26 告诉小周升级套餐」这种本人交代过、还没放到他面前的事，--person 小周 --open 看不到。固定字段的正本放在知识库的 data/ 下：待办承诺账本以 data/*.jsonl 为正本，
文本进 git，只由跑整理的那台电脑写，别的电脑只读。

文件格式（一个文件，一次改名写完，所以读的人永远看到完整的一版）：
  第 1 行  {"_meta": {"version": 1, "updated": "2026-10-20T19:01:51", "_format": "todos.jsonl/1", "_count": 67, "_writer": "ledger.save", ...}}
           version、updated 是账本原来的头信息（放第一行而不是旁边另放一个文件：两个文件没法一起原子替换，updated 和条目会对不上）；
           _ 开头的是这个文件自己的记号：格式、条数、谁写的（ledger.save = 整理在写；migrate_ledger = 一次性迁移，之后没人动过）、迁移时的来源。
           没有 _meta 行的手写文件也认（当 version 1）。
  之后     每条账本条目一行：字段原样保留（id 沿用 L日期-序号、text、who、since、status、thread、history……），只多两个认人编号：
             who_id    who 在人物名册（data/people/registry.jsonl）里的 p-编号；owner_id 同理对 owner（owner 缺省的条目留空：缺省是「本人」，不替它填）。
           对不上就是空串，不猜：只认名册里的正名和别名，整串精确相等（不取第一段、不认语音错字、不认微信昵称——「AI」恰好是别人的微信昵称，不能算他）。
           who_id / owner_id 是写入时按名册现算的，不是手填的：ledger.load() 读出来时去掉，对外结构和以前一样；改错了就改名册，下次写入自动对。
  整个文件只用 \\n 分行，U+2028、U+2029、U+0085 写成转义，用「按行读」的任何工具都不会把一条切成两半。

两种读法：
  ledger.py（读写）   skel/ledger.py 的 load / save 对外接口不变，只是存储从 json 换成这个文件；读不出来会退到旧路径那份镜像并吭声，两份都读不出才抛 TodosError。
                      「读不出来」包括：坏行、合并冲突标记、编号重复、_meta 的 _count 和实际条数对不上（被截断 / 手改）、文件是空的——它们都不是「一本短账本」，不能让下一次 save 把真账本盖掉。
  query.py（只读）    read_rows_ex() / select() / todo_line()；坏行跳过、问题记下来让 query 说一句；文件不在、读不出、一条都没有、SKEL_TODOS=off：返回 None，调用方当没有这一节。

没配知识库（paths.vault）= 没有正本：default_vault() 是空、canonical_path() 返回 None，一切走旧路径 <理解目录>/_ledger.json，和没有这个模块时一样（新用户不用管）。
要启用：配 paths.vault，再跑一次 skel/migrate_ledger.py 生成正本；之后 ledger.py 自动切过去。

环境变量：SKEL_TODOS=off（也认 0/none/no/false）= 当仓库正本不存在（query 不出「待办账本」一节，ledger.py 走旧路径 _ledger.json）。它是按进程的环境变量，
          只适合单个命令、测试对照用；真要整体回滚，把 data/todos/todos.jsonl 挪走（文件不在 = 旧行为，所有进程一起生效）；
          SKEL_TODOS_FILE=某文件 换正本的位置（测试用）；ledger.py 另认 SKEL_LEDGER（直接指定账本文件，.json 是旧格式、.jsonl 是这个格式）。

只用标准库；import 它不读文件、不写文件、不改 sys.path（query.py 按文件路径加载它，不能因为这个模块让 query.py 在没挂外接盘时退出）。
"""
import json
import os
import re
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REL_PATH = "data/todos/todos.jsonl"
FORMAT = "todos.jsonl/1"
META_KEY = "_meta"
ENV_OFF = "SKEL_TODOS"
ENV_FILE = "SKEL_TODOS_FILE"
OFF_WORDS = ("off", "0", "none", "no", "false")
DERIVED = ("who_id", "owner_id")
CLOSED = ("done", "dropped")
STATUS_WORD = {"open": "未办", "waiting": "在等", "done": "已办", "dropped": "不用做了"}
NOT_PERSON = ("ai", "claude", "codex", "助手", "系统")          # 这些 who 是 AI 本身，不是名册里的人（就算有人的微信昵称叫「AI」）
LINE_TEXT = 90
LINE_NOTE = 60

RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
RE_PHONE_RUN = re.compile(r"(?:86)?1[3-9]\d{9}")                 # 整串连续数字恰好是手机号（可带 86 前缀）：手机号不拦、不遮（本人 2026-10-21），只在「11 位以上连续数字」那道遮罩里放行
RE_CARD = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
RE_CARD_SPLIT = re.compile(r"(?<!\d)(?:\d{4}[\s-]){3,}\d{2,4}(?!\d)|(?<!\d)1[3-9]\d[\s-]\d{4}[\s-]\d{4}(?:[\s-]\d{3,4})+(?!\d)")   # 分段卡号；第二支：手机号形状的 3-4-4 后面还连着数字组（3-4-4-4 写法的卡号），手机号单独分段写不算（2026-10-21）
RE_SECRET_ASSIGN = re.compile(r"(api[_-]?key|token|authorization|passwd|password)\s*[:=]\s*\S{6,}", re.I)
RE_SK = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}|\bBearer\s+[^\s｜]{8,}|\beyJ[A-Za-z0-9_\-]{10,}")
RE_KEYS = re.compile(r"(?<![A-Za-z0-9_])(?:(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16})")
RE_LABELED = re.compile(r"((?:密钥|密码|口令|验证码|secret|api[_ -]?key|password|passwd|token|authorization)\s*[:：=]\s*[\"'`]?)[^\s\"'`，,；;。）)｜]{6,}", re.I)
RE_LABELED_IS = re.compile(r"((?:密钥|密码|口令|验证码|api[_ -]?key|password|passwd|token)\s*(?:是|为|is)\s*[\"'`]?)[A-Za-z0-9_\-@#$%^&*.!]{4,}", re.I)
RE_CODE = re.compile(r"(验证码[^\d\n]{0,4})\d{4,8}(?!\d)")
RE_IDCARD = re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")
RE_AUTH_URL = re.compile(r"oauth/authorize|code_challenge|client_id=|https?://\S+[?&](?:code|token|key|sig|signature)=", re.I)
SENSITIVE = (("银行卡号全号", RE_CARD), ("分段卡号", RE_CARD_SPLIT),
             ("密钥赋值", RE_SECRET_ASSIGN), ("密钥令牌", RE_SK), ("授权链接", RE_AUTH_URL),
             ("第三方密钥", RE_KEYS), ("口令 / 验证码赋值", RE_LABELED), ("口令说明", RE_LABELED_IS), ("验证码", RE_CODE), ("身份证号", RE_IDCARD))
RE_GRID = re.compile(r"(?<!\d)\d{11,}(?!\d)")                  # 显示前的最后一道遮罩：11 位以上连续数字（卡号、身份证号；11 位手机号放行）
RE_UTIL_ACCT = re.compile(r"510\d{10}")                         # 13 位、510 开头的国网户号放行（同 money.py）


class TodosError(ValueError):
    """正本读不出来（坏行、合并冲突标记、编码不对）。"""


# ---------------------------------------------------------------- 路径与开关
def _cfg_vault():
    """配置里的知识库根（paths.vault）；没配或读不了配置 = ""（待办正本在知识库里，没知识库 = 没有正本，一切走旧路径）。同 registry.py。
    先 import prconfig 要往 sys.path 里放 scripts 目录，所以放在函数里：import 本模块本身不改 sys.path。"""
    try:
        import sys
        sc = os.path.dirname(HERE)
        if sc not in sys.path:
            sys.path.insert(0, sc)
        import prconfig
        return prconfig.path("paths.vault") or ""
    except Exception:  # noqa: BLE001
        return ""


def default_vault():
    return _cfg_vault()


def enabled():
    """SKEL_TODOS=off 等 = 关（回滚、对照改前改后用）。"""
    v = os.environ.get(ENV_OFF)
    return not (v is not None and v.strip().lower() in OFF_WORDS)


def canonical_path(vault=None):
    """正本文件路径：SKEL_TODOS_FILE 给了就用那个；否则 <知识库>/data/todos/todos.jsonl；没配知识库返回 None（= 没有正本）。"""
    env = (os.environ.get(ENV_FILE) or "").strip()
    if env:
        return env
    v = vault or default_vault()
    return os.path.join(v, *REL_PATH.split("/")) if v else None


def is_jsonl(p):
    return str(p).lower().endswith(".jsonl")


# ---------------------------------------------------------------- 解析与渲染
def parse(text):
    """全文 → (meta 字典, 条目行列表, 问题列表)。只按 \\n 分行；空行跳过；坏行（不是 JSON、不是对象、没有 id、_meta 不在第一行）记进问题、不进条目。"""
    meta, rows, errs = {}, [], []
    seen_meta, seen_ids = False, {}
    for ln, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except ValueError as e:
            errs.append(f"第 {ln} 行不是合法 JSON：{e}")
            continue
        if not isinstance(d, dict):
            errs.append(f"第 {ln} 行不是对象")
            continue
        if len(d) == 1 and isinstance(d.get(META_KEY), dict):
            if seen_meta or rows:
                errs.append(f"第 {ln} 行：_meta 只能是第一行")
            else:
                meta, seen_meta = d[META_KEY], True
            continue
        if not isinstance(d.get("id"), str) or not d["id"]:
            errs.append(f"第 {ln} 行没有 id")
            continue
        if d["id"] in seen_ids:                 # git 的 union 合并、手工粘贴会造出重复行：不知道留哪一行，读的人要知道
            errs.append(f"第 {ln} 行：编号 {d['id']} 和第 {seen_ids[d['id']]} 行重复")
        seen_ids.setdefault(d["id"], ln)
        rows.append(d)
    n = meta.get("_count") if isinstance(meta, dict) else None
    if isinstance(n, int) and not isinstance(n, bool) and n != len(rows):
        errs.append(f"头信息 _count 说有 {n} 条，实际读到 {len(rows)} 条（文件被截断或手改过）")
    return meta, rows, errs


def strip_derived(row):
    if not any(k in row for k in DERIVED):
        return row
    return {k: v for k, v in row.items() if k not in DERIVED}


def ledger_from(meta, rows):
    """头信息 + 条目 → 账本字典（version、items、updated 的顺序同旧文件；条目去掉 who_id / owner_id）。
    没有 _meta 行的手写文件当 version 1；有 _meta 就照它写的，不替它补 version。"""
    top = {k: v for k, v in (meta or {}).items() if not str(k).startswith("_")}
    led = {}
    if "version" in top:
        led["version"] = top["version"]
    elif not meta:
        led["version"] = 1
    led["items"] = [strip_derived(r) for r in rows]
    for k, v in top.items():
        if k not in ("version", "items"):
            led[k] = v
    return led


def dumps_row(obj):
    """一行 JSON；U+2028 / U+2029 / U+0085 写成转义（json.dumps 不转义它们，splitlines 会把一行切开）。"""
    return json.dumps(obj, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029").replace("\x85", "\\u0085")


def row_out(item, who_id, owner_id):
    """条目 → 写出去的行：原字段原顺序，who_id 紧跟 who、owner_id 紧跟 owner；条目里没有 who / owner 键就附在行尾。"""
    out = {}
    for k, v in item.items():
        if k in DERIVED:
            continue
        out[k] = v
        if k == "who":
            out["who_id"] = who_id
        elif k == "owner":
            out["owner_id"] = owner_id
    out.setdefault("who_id", who_id)
    out.setdefault("owner_id", owner_id)
    return out


def render(ledger, *, writer, ids=None, extra_meta=None):
    """账本字典 → jsonl 全文。ids：与 items 等长的 [(who_id, owner_id)]，不给就按名册现算（没有名册就全空）。extra_meta 的键必须以 _ 开头。"""
    items = ledger.get("items") or []
    for i, it in enumerate(items):          # 没有 id 的条目写进去下次读不回来：写之前就拦住，别把正本写成读不出的样子
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"]:
            raise TodosError(f"第 {i} 条没有 id（或不是对象），写进 jsonl 读不回来")
    if ids is None:
        ids = derive_ids(items, load_registry())
    if len(ids) != len(items):                  # zip 会静默丢掉多出来的条目
        raise ValueError(f"ids 有 {len(ids)} 个，条目有 {len(items)} 条，对不上")
    meta = {k: v for k, v in ledger.items() if k != "items" and not str(k).startswith("_")}
    meta.update({"_format": FORMAT, "_count": len(items), "_writer": writer})
    for k, v in (extra_meta or {}).items():
        if not str(k).startswith("_"):
            raise ValueError(f"extra_meta 的键要以 _ 开头：{k}")
        meta[k] = v
    lines = [dumps_row({META_KEY: meta})]
    for it, (w, o) in zip(items, ids):
        lines.append(dumps_row(row_out(it, w, o)))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 认人编号（who_id / owner_id）
_REG_MOD = []


def registry_mod():
    """同目录的 registry.py（按文件路径加载，不改 sys.path）；加载不了就是 None。"""
    if not _REG_MOD:
        mod = None
        try:
            import importlib.util
            import sys
            spec = importlib.util.spec_from_file_location("skel_registry_for_todos", os.path.join(HERE, "registry.py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001  名册是加分项，坏了也不能让账本读写挂掉
            mod = None
        _REG_MOD.append(mod)
    return _REG_MOD[0]


def load_registry(vault=None):
    """名册（Registry）或 None：文件不在、读不出、SKEL_REGISTRY=off、没有一行，都是 None。"""
    mod = registry_mod()
    if mod is None:
        return None
    try:
        reg = mod.load(vault or default_vault())
    except Exception:  # noqa: BLE001
        return None
    return reg if reg else None


def person_id(reg, name):
    """名字 → p-编号；对不上（或不确定）返回 ""。只认名册里的正名、别名，整串精确相等，一个名字对到两个人也不认；
    不取第一段（「阿梅（大概）」不替它猜）、不认语音错字和微信昵称/备注/id（「AI」是别人的微信昵称，who 里的 AI 是 AI 本身）。"""
    s = str(name or "").strip()
    if not reg or not s or s.casefold() in NOT_PERSON:
        return ""
    try:
        m = reg.find(s, segment=False)
    except Exception:  # noqa: BLE001
        return ""
    if m.get("status") != "ok" or m.get("via") not in ("name", "alias") or not m.get("person"):
        return ""
    return str(m["person"].get("id") or "")


def derive_ids(items, reg, prev=None):
    """每条的 (who_id, owner_id)，与 items 等长。有名册就按名册现算；没名册时沿用 prev（{条目 id: (who, who_id, owner, owner_id)}，名字没变才沿用），不让名册临时读不出就把已有的编号清空。"""
    out = []
    for it in items:
        who = it.get("who") if isinstance(it.get("who"), str) else ""
        owner = it.get("owner") if isinstance(it.get("owner"), str) else ""
        w = o = ""
        if reg:
            w, o = person_id(reg, who), person_id(reg, owner)
        elif prev:
            p = prev.get(it.get("id"))
            if p:
                w = p[1] if p[0] == who else ""
                o = p[3] if p[2] == owner else ""
        out.append((w, o))
    return out


def existing_ids(path):
    """已有正本里每条的 {id: (who, who_id, owner, owner_id)}；读不出返回 {}。"""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            _m, rows, _e = parse(f.read())
    except (OSError, UnicodeDecodeError):
        return {}
    return {r["id"]: (r.get("who") or "", r.get("who_id") or "", r.get("owner") or "", r.get("owner_id") or "") for r in rows}


# ---------------------------------------------------------------- 读写文件
def read_text(path):
    """文件全文；不在、读不出返回 None；编码不对抛 TodosError。"""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except UnicodeDecodeError as e:
        raise TodosError(f"{path} 不是 UTF-8：{e}") from None
    except OSError:
        return None


def read_ledger(path):
    """正本 → 账本字典（和 ledger.load 返回的同一个结构）。文件不在、读不出：None；有坏行：抛 TodosError（不静默丢条目，免得丢了的条目下次保存就彻底没了）。"""
    text = read_text(path)
    if text is None:
        return None
    if not text.strip():                        # 被清空 / 截成 0 字节：不是「一本空账本」，当成坏文件（空账本一保存，真账本就被盖掉了）
        raise TodosError(f"{path} 是空的")
    meta, rows, errs = parse(text)
    if errs:
        raise TodosError(f"{path} 有 {len(errs)} 处读不出：" + "；".join(errs[:3]))
    return ledger_from(meta, rows)


def read_meta(path):
    """只看第一行的 _meta（没有、读不出返回 {}）。"""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            line = f.readline()
        d = json.loads(line)
        return d[META_KEY] if isinstance(d, dict) and isinstance(d.get(META_KEY), dict) else {}
    except (OSError, ValueError, UnicodeDecodeError):
        return {}


def write_text_atomic(path, text):
    """同目录临时文件 → fsync → 改名。读的人永远看到完整的一版；中途死了只留一个 .todos-*.tmp，正本不受影响。"""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".todos-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_ledger(path, ledger, *, writer="ledger.save", extra_meta=None, reg=None):
    """账本字典 → 正本（原子替换）。认人编号按名册现算；名册读不出时沿用文件里已有的。
    → {"count": 条数, "sensitive": [(条目 id, 字段路径, 种类)], "ids": {"who": 对上几条, "owner": ...}}。"""
    items = ledger.get("items") or []
    reg = reg if reg is not None else load_registry()
    ids = derive_ids(items, reg, None if reg else existing_ids(path))
    text = render(ledger, writer=writer, ids=ids, extra_meta=extra_meta)
    write_text_atomic(path, text)
    return {"count": len(items), "sensitive": scan_sensitive(items),
            "ids": {"who": sum(1 for w, _o in ids if w), "owner": sum(1 for _w, o in ids if o)}}


# ---------------------------------------------------------------- 往返校验
def strict_equal(a, b):
    """逐项严格相等：类型也要一样（True 不等于 1，1 不等于 1.0），字典键集合一样，列表顺序一样。"""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return set(a) == set(b) and all(strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(strict_equal(x, y) for x, y in zip(a, b))
    return a == b


def first_diff(a, b, path="$"):
    """两个 JSON 值第一处不同的位置（给报错用）；相同返回 ""。"""
    if type(a) is not type(b):
        return f"{path}：类型 {type(a).__name__} ≠ {type(b).__name__}"
    if isinstance(a, dict):
        for k in a:
            if k not in b:
                return f"{path}.{k}：只在左边有"
        for k in b:
            if k not in a:
                return f"{path}.{k}：只在右边有"
        for k in a:
            d = first_diff(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return ""
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}：长度 {len(a)} ≠ {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return ""
    return "" if a == b else f"{path}：值不同"


def roundtrip(ledger, text):
    """渲染出的全文读回来，和原账本逐项严格相等吗？ → (是否相等, 第一处不同)。"""
    meta, rows, errs = parse(text)
    if errs:
        return False, "读回来有坏行：" + errs[0]
    back = ledger_from(meta, rows)
    if strict_equal(back, ledger):
        return True, ""
    return False, first_diff(ledger, back)


# ---------------------------------------------------------------- 敏感值检查（正本进 git，卡号、身份证号、密钥不该进来；手机号、邮箱可以进，本人 2026-10-21）
def _walk_strings(obj, prefix=""):
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{prefix}[{i}]")


def scan_sensitive(items):
    """条目里哪些字段长得像银行卡号、身份证号、密钥、授权链接、口令 / 验证码 → [(条目 id, 字段路径, 种类)]。只报位置，不带值。手机号、邮箱不算（本人 2026-10-21）。
    message id 这类 13 位数字、om_ 开头的串不算（卡号 16–19 位）。"""
    hits = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        for path, s in _walk_strings(it):
            for label, rx in SENSITIVE:
                if rx.search(s):
                    hits.append((str(it.get("id") or ""), path, label))
    return hits


# ---------------------------------------------------------------- 给 query.py 的只读接口（错了一律安静返回 None，不抛）
def read_rows_ex(vault=None):
    """(meta, 条目行们, 问题们) 或 None（关了、文件不在、读不出、一条都没有）。坏行跳过；行里带 who_id / owner_id。
    问题们 = 解析时发现的毛病（坏行、重复编号、_count 对不上、文件是空的）——query 要说一句，免得读到一半的账本被当成全部。"""
    if not enabled():
        return None
    try:
        cp = canonical_path(vault)
        text = read_text(cp) if cp else None
        if text is None:
            return None
        meta, rows, errs = parse(text)
    except Exception:  # noqa: BLE001  接线是加分项，什么错都不能让 query.py 挂
        return None
    return (meta, rows, errs) if rows else None


def read_rows(vault=None):
    """(meta, 条目行们) 或 None；同 read_rows_ex，不带问题们。"""
    got = read_rows_ex(vault)
    return (got[0], got[1]) if got else None


def is_open(row):
    """没办完：状态不是 done / dropped。"""
    return row.get("status") not in CLOSED


def _date(s):
    m = RE_DATE.match(str(s or ""))
    return m.group(0) if m else ""


def last_activity(row):
    """这条最近动过的日子：since、closed、history 各条的 day 里最晚的（没有就是 ""）。"""
    days = [_date(row.get("since")), _date(row.get("closed"))]
    days += [_date(h.get("day")) for h in row.get("history") or [] if isinstance(h, dict)]
    return max([d for d in days if d] or [""])


def days_of(row):
    """这条在哪些天有动静：since、closed、history 各条的 day（给 --on 用）。"""
    days = {_date(row.get("since")), _date(row.get("closed"))}
    days |= {_date(h.get("day")) for h in row.get("history") or [] if isinstance(h, dict)}
    days.discard("")
    return days


def hay(row):
    """搜索用的文字：编号、正文、谁、负责人、所属、AI 代办的对象和草稿、准备好的小结、出处原话、历史里每条的备注。小写。"""
    parts = [row.get("id"), row.get("text"), row.get("who"), row.get("owner"), row.get("thread")]
    a = row.get("action")
    if isinstance(a, dict):
        parts += [a.get("to"), a.get("message")]
    pr = row.get("prepared")
    if isinstance(pr, dict):
        parts.append(pr.get("summary"))
    o = row.get("origin")
    if isinstance(o, dict):
        parts.append(o.get("quote"))
    for h in row.get("history") or []:
        if isinstance(h, dict):
            parts.append(h.get("note"))
    return "\n".join(p for p in parts if isinstance(p, str) and p).lower()


ASCII_TERM_RE = re.compile(r"[A-Za-z0-9 ._@\-]+")
_BOUND = {}


def term_in(low, t):
    """t（已小写）在 low（已小写）里吗。纯英文数字的名字（Xu、mei1）按词边界找，免得「xu」命中「xunlei」；含中文的名字照旧按子串（同 query.py 的 term_in）。"""
    if t not in _BOUND:
        _BOUND[t] = re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])") if ASCII_TERM_RE.fullmatch(t) else None
    pat = _BOUND[t]
    return (t in low) if pat is None else (t in low and pat.search(low) is not None)


def select(rows, *, person=False, pid="", terms=(), qterms=(), open_only=False, on="", since=""):
    """挑条目。person：按人挑——who_id / owner_id 是 pid，或者 terms 里任何一个名字出现在这条的文字里（who、正文、所属、历史备注……）；
    名字是纯英文数字的按词边界找（Xu 不命中 xunlei），含中文的按子串；
    qterms：每个词都要出现在这条的文字里（子串、不分大小写，和 query.py 的 --q 一致）；open_only：状态不是 done / dropped；
    on：只要这天有动静的；since：办完 / 不用做的、最近动静早于这天的不列（没办完的永远列），数量记在 hidden_old。
    → {"items": [行] 没办完的在前、各自最近动静晚的在前, "hidden_old": N}。"""
    low_t = [t.lower() for t in terms if t]
    low_q = [t.lower() for t in qterms if t]
    out, hidden = [], 0
    for r in rows:
        h = None
        if person:
            ok = bool(pid) and pid in (r.get("who_id"), r.get("owner_id"))
            if not ok and low_t:
                h = hay(r)
                ok = any(term_in(h, t) for t in low_t)
            if not ok:
                continue
        if low_q:
            h = h or hay(r)
            if not all(t in h for t in low_q):
                continue
        if open_only and not is_open(r):
            continue
        if on:
            if on not in days_of(r):
                continue
        elif since and not is_open(r) and (last_activity(r) or "") < since:
            hidden += 1
            continue
        out.append(r)
    out.sort(key=lambda r: (last_activity(r), r["id"]), reverse=True)
    out.sort(key=lambda r: 0 if is_open(r) else 1)
    return {"items": out, "hidden_old": hidden}


# ---- 一行一条
def mask(s):
    """显示前的遮罩：密钥、令牌、口令 / 验证码赋值、分段卡号、身份证号（手机号、邮箱不遮，本人 2026-10-21）。每个字段单独过，所以不会越过「｜」把后面的字段吞掉。"""
    s = RE_KEYS.sub("（密钥已隐去）", s)
    s = RE_SK.sub("（密钥已隐去）", s)
    s = RE_LABELED.sub(r"\1（已隐去）", s)
    s = RE_LABELED_IS.sub(r"\1（已隐去）", s)
    s = RE_CODE.sub(r"\1（已隐去）", s)
    s = RE_IDCARD.sub("（身份证号已隐去）", s)
    s = RE_CARD_SPLIT.sub("（卡号已隐去）", s)
    return s


def safe(s):
    """显示前最后一道遮罩：先 mask()；再把 11 位以上连续数字（卡号）遮成「前 3 位****后 4 位」，13 位 510 开头的国网户号和 11 位手机号放行。"""
    s = mask(str(s if s is not None else ""))
    return RE_GRID.sub(lambda m: m.group(0) if (RE_UTIL_ACCT.fullmatch(m.group(0)) or RE_PHONE_RUN.fullmatch(m.group(0))) else m.group(0)[:3] + "****" + m.group(0)[-4:], s)


def tidy(s, n):
    """先遮长数字，再压成一行：不超过 n 字原样；超了退到 n 字以内最后一个逗号、分号、句号、括号前（都没有再硬截），括号不留半截，截过的末尾加「…」。"""
    s = " ".join(safe(s if s is not None else "").split())
    if len(s) <= n:
        return s
    cut = max((s.rfind(c, 0, n) for c in "，。；、（("), default=-1)
    t = s[:cut if cut >= 15 else n]
    while t.count("（") + t.count("(") > t.count("）") + t.count(")"):
        i = max(t.rfind("（"), t.rfind("("))
        t = t[:i]
    return t.rstrip("，。；、 ") + "…"


def status_word(row):
    st = row.get("status")
    w = STATUS_WORD.get(st, str(st or "—"))
    return w + ("·AI代办" if row.get("owner") == "AI" else "")


def last_history(row):
    hs = [h for h in row.get("history") or [] if isinstance(h, dict)]
    return hs[-1] if hs else {}


def todo_line(row, in_rows=False):
    """L20261019-14｜未办｜2026-10-19 起｜正文｜谁：本人｜提醒 2026-10-26｜所属：…｜最近：2026-10-20 note：备注
    办完 / 不用做了的：「起」后面补「，2026-10-18 关闭」。in_rows：同编号的行 wiki 里也有（query.py 已经列在上面），行尾提一句。"""
    since = _date(row.get("since")) or str(row.get("since") or "")
    when = (f"{since} 起" if since else "—")
    if not is_open(row) and _date(row.get("closed")):
        when += f"，{_date(row['closed'])} 关闭"
    bits = [str(row.get("id") or ""), status_word(row), when, tidy(row.get("text"), LINE_TEXT)]
    if row.get("who"):
        bits.append("谁：" + tidy(row["who"], 24))
    if row.get("remind_on"):
        bits.append("提醒 " + str(row["remind_on"]))
    if row.get("thread"):
        bits.append("所属：" + tidy(row["thread"], 24))
    h = last_history(row)
    if h:
        head = " ".join(x for x in (str(h.get("day") or ""), str(h.get("change") or "")) if x)
        note = tidy(h.get("note"), LINE_NOTE)
        if head or note:
            bits.append("最近：" + head + ("：" + note if note else ""))
    line = "｜".join(bits)
    if in_rows:
        line += "  （同编号的行也在上面）"
    return safe(line)


def todo_brief(row, in_rows=False):
    """--json 用的字典：主要字段 + 最后一条历史 + line；不带 history 全文和出处原话（要看全文去读正本）。"""
    h = last_history(row)
    out = {k: row.get(k) for k in ("id", "text", "who", "who_id", "owner", "owner_id", "since", "status", "thread", "remind_on", "closed", "kind", "last_reported", "last_checked")}
    out["status_word"] = status_word(row)
    out["last_history"] = {k: h.get(k) for k in ("day", "mode", "change", "note", "status")} if h else None
    out["in_rows"] = bool(in_rows)
    out["line"] = todo_line(row, in_rows)
    out = {k: (safe(v) if isinstance(v, str) else v) for k, v in out.items()}
    if out["last_history"]:
        out["last_history"] = {k: (safe(v) if isinstance(v, str) else v) for k, v in out["last_history"].items()}
    return out
