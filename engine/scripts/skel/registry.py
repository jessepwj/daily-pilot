#!/usr/bin/env python3
"""registry：人物名册 data/people/registry.jsonl 的读取和找人（记忆层改造计划第 1 步「人物名册」，2026-10-20 第 6 步接入代码）。

名册是什么：每人一行 JSON，一个固定编号 p-NNNN；名字、别名、语音转写的错字、微信 id、微信备注和昵称都挂在编号下，
还记着这个人的主页（wiki_main）和并进来的其他页名（merged_stems）。正本在仓库 data/people/registry.jsonl（文本、进 git，Mac 写、Windows 只读；
密码不进；手机号可以写完整号码，也可以写遮罩 ***1234 / 183****0629，不用遮；身份证号遮掉、银行卡号只留尾号）。字段和编号规则见 .scratch/step6-registry/说明.md（种子的来历）。

这个模块干什么：
  1. 读名册（只读、按文件的修改时间和大小缓存），建一张「归一后的名字 → 谁」的表；
  2. find(名字)：按 名字 / 别名 / 语音错字 / 微信 id / 微信备注 / 微信昵称 找人，返回编号和主页；
  3. suggest(名字)：找不到时给相近的名字（只给建议，不当作认出来了）；
  4. stems / terms / person_of_page：给 query.py 用（这个人有哪些页、查他时该搜哪些词）；
  5. 底部几个纯文本函数（new_row、add_row_text、set_wiki_main_text、next_id）给 writeback.py 自动建卡用：
     只做「文本进、文本出」，真正落盘（加锁、原子替换）在 writeback.py。

规矩：
  - 名册文件不存在、读不出来、一行都没有：load() 照样返回一个空的 Registry（falsy），find 返回 none，suggest/terms/stems 返回空，
    调用方一律走原来的页名规则，行为和没有名册时逐字一样。坏行（不是合法 JSON）跳过并记进 .errors，不抛错。
  - 认人靠精确匹配（归一：NFKC、手机号换成遮罩形式再比、去空白、不分大小写、去两端连接符；这只是为了完整号码和遮罩写法对得上，不是要求名册里遮手机号），再退一步取名字的第一段（按「-」「(」「（」空格「~」切）。
    绝不模糊匹配：方来和方仁泽、邱琦和谢昕哲、蒋鹏～和任铮是名册里不同的条目，互相不会串；名字像的只出现在 suggest 里。
  - 一个名字对到两个人：先看谁是「强」来源（名字、别名、微信 id/备注/昵称）——语音错字只有在没有强来源时才算；还剩多个就是 ambiguous，调用方不许猜。
    语音错字（asr_variants）比别名更容易误伤（「粥名」是老陈的错字，也是个常用词），所以只在整个名字精确相等时才认，第一段回退不看它。
  - 单字符的名字不入索引（太容易误认）。
  - 只用标准库，不 import tl、skel 里别的模块（query.py 按文件路径加载它，不能因为这个模块让 query.py 在没挂外接盘时退出）。

环境变量：SKEL_REGISTRY 指到另一份名册文件（测试、对比用）；设成 off / 0 / none 等于「没有名册」（回滚、对照改前改后用）。
不设就是 <知识库根（paths.vault）>/data/people/registry.jsonl；没配知识库 = 没有名册。
"""
import difflib
import json
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))
REL_PATH = "data/people/registry.jsonl"
ENV = "SKEL_REGISTRY"
OFF_WORDS = ("off", "0", "none", "no", "false")

PAGE_SUFFIXES = ("人物与资料整理", "人物候选记录", "微信事件账本", "微信聊天时间线", "微信时间线", "微信线资料整理", "候选记录", "服务记录")
STRONG = ("name", "alias", "wechat_id", "wechat_remark", "wechat_nick")        # 认人时算数的来源；asr 单独对待
PARTICLES = "阿小老大"                                                         # 名字开头的这些字不算「同姓」（阿梅和阿福不是相近的名字）
FIELDS = ("id", "name", "kind", "aliases", "asr_variants", "relation", "wechat", "contact_ids", "wiki_main", "merged_stems", "status", "first_seen", "sources")

PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
CJK_RE = re.compile(r"[一-鿿]+")
WXID_RE = re.compile(r"^(?:wxid_[0-9a-z]+|\d{8,}@(?:openim|chatroom)|[0-9a-z_]{6,}@(?:openim|chatroom))$", re.I)


# ---------------------------------------------------------------- 归一
def mask_phones(s):
    return PHONE_RE.sub(r"\1****\2", s)


def norm(s):
    """名字归一：NFKC、手机号换成遮罩形式（只为比较时完整号码和遮罩写法对得上）、去空白、不分大小写、去掉两端的连接符（和 check_registry.py 的 norm 同一套）。"""
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = mask_phones(s)
    s = re.sub(r"\s+", "", s).casefold()
    return s.strip("-_~·.,，、:：")


def nfc(s):
    return unicodedata.normalize("NFC", str(s or ""))


def segments(s):
    """整串，再按「-」「(」「（」空格「~」切开取第一段（query.py 现在的页名规则）。"""
    s = unicodedata.normalize("NFKC", str(s or "")).strip()
    out = [s]
    first = re.split(r"[-(（\s~]", s)[0]
    if first and first != s:
        out.append(first)
    return out


def page_base(stem):
    """页名去掉类型后缀：「老陈微信事件账本」→「老陈」。"""
    for suf in PAGE_SUFFIXES:
        if stem.endswith(suf) and len(stem) > len(suf):
            return stem[:-len(suf)]
    return stem


def stem_key(stem):
    """页名比较用的键：NFC、手机号换成遮罩形式（只为比较）、去两端空白。"""
    return mask_phones(nfc(stem)).strip()


def edit_distance(a, b, cap=3):
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# ---------------------------------------------------------------- 路径
def _cfg_vault():
    """配置里的知识库根（paths.vault）；没配或读不了配置 = ""（名册在知识库里，没知识库 = 没有名册）。"""
    try:
        sc = os.path.dirname(HERE)
        if sc not in sys.path:
            sys.path.insert(0, sc)
        import prconfig
        return prconfig.path("paths.vault") or ""
    except Exception:  # noqa: BLE001
        return ""


def default_vault():
    return _cfg_vault()


def registry_path(vault=None):
    """名册文件路径；SKEL_REGISTRY 设成 off 等返回 None（= 当没有名册）。"""
    env = os.environ.get(ENV)
    if env is not None:
        if env.strip().lower() in OFF_WORDS or not env.strip():
            return None
        return env
    v = vault or default_vault()
    return os.path.join(v, *REL_PATH.split("/")) if v else None


# ---------------------------------------------------------------- 名册对象
def person_tokens(p):
    """[(名字, 来源)]。来源：name / alias / asr / wechat_id / wechat_remark / wechat_nick。"""
    t = [(p.get("name", ""), "name")]
    t += [(a, "alias") for a in p.get("aliases") or []]
    t += [(a, "asr") for a in p.get("asr_variants") or []]
    for w in p.get("wechat") or []:
        if not isinstance(w, dict):
            continue
        if w.get("id"):
            t.append((w["id"], "wechat_id"))
        for r in w.get("remarks") or []:
            t.append((r, "wechat_remark"))
        if w.get("nick"):
            t.append((w["nick"], "wechat_nick"))
    return [(str(x), why) for x, why in t if str(x or "").strip()]


class Registry:
    """读进来的名册。falsy = 没有名册（文件不在、读不出、没有一行）。所有方法在空名册上都安全返回空。"""

    def __init__(self, rows=None, path=None, errors=None):
        self.path = path
        self.errors = list(errors or [])
        self.rows = [r for r in (rows or []) if isinstance(r, dict) and r.get("id") and str(r.get("name") or "").strip()]
        self.by_id = {}
        for r in self.rows:
            self.by_id.setdefault(r["id"], r)
        self._tok = {}            # 归一后的名字 → [(编号, 来源, 原写法)]
        self._pages = {}          # 页名键 → {编号}
        for p in self.by_id.values():
            for t, why in person_tokens(p):
                n = norm(t)
                if len(n) < 2:
                    continue
                self._tok.setdefault(n, []).append((p["id"], why, t))
            for s in self.stems(p):
                self._pages.setdefault(s, set()).add(p["id"])

    def __bool__(self):
        return bool(self.by_id)

    def __len__(self):
        return len(self.by_id)

    def get(self, pid):
        return self.by_id.get(pid)

    # ------------------------------------------------------------ 找人
    def _pick(self, ents, strong_only):
        """一个归一名字对到的 [(编号, 来源, 原写法)] → (状态, 编号们, 来源, 原写法)。"""
        if strong_only:
            ents = [e for e in ents if e[1] != "asr"]
        if not ents:
            return "none", [], "", ""
        ids = sorted({e[0] for e in ents})
        if len(ids) > 1:
            strong = sorted({e[0] for e in ents if e[1] != "asr"})
            if len(strong) == 1:                    # 只有一个人是强来源，别人只是语音错字撞上：认强来源的
                ids = strong
                ents = [e for e in ents if e[0] == strong[0]]
            else:
                return "ambiguous", ids, "", ""
        best = sorted((e for e in ents if e[0] == ids[0]), key=lambda e: (STRONG.index(e[1]) if e[1] in STRONG else 9))[0]
        return "ok", ids, best[1], best[2]

    def find(self, name, segment=True):
        """按名字找人 → {"status": ok|ambiguous|none, "person": 名册那一行或 None, "ids": [...], "via": 来源, "token": 名册里的写法, "segment": 是不是靠第一段认的}。
        精确（归一后相等）→ 取第一段（不看语音错字）。名册为空、名字为空都返回 none。"""
        out = {"status": "none", "person": None, "ids": [], "via": "", "token": "", "segment": False}
        if not self.by_id or not str(name or "").strip():
            return out
        segs = segments(name)
        for i, cand in enumerate(segs):
            if i > 0 and not segment:
                break
            n = norm(cand)
            if len(n) < 2:                    # 单字符、被切得太短的第一段不拿去认人
                continue
            status, ids, via, token = self._pick(self._tok.get(n, []), strong_only=(i > 0))
            if status == "none":
                continue
            out.update(status=status, ids=ids, via=via, token=token, segment=(i > 0))
            if status == "ok":
                out["person"] = self.by_id[ids[0]]
            return out
        return out

    def find_wechat(self, wxid):
        """微信账号 id 精确找人 → 名册那一行或 None。"""
        n = norm(wxid)
        if not n:
            return None
        ids = {pid for pid, why, _t in self._tok.get(n, []) if why == "wechat_id"}
        return self.by_id[next(iter(ids))] if len(ids) == 1 else None

    # ------------------------------------------------------------ 相近建议
    def suggest(self, name, n=3, exclude=()):
        """找不到（或想问「还有谁名字像」）时给相近的人 → [{"id", "name", "token", "why"}]。
        只看名字和别名（不看语音错字、微信 id）：名字互相包含，或同姓差一两个字，或英文差一个字符。绝不当作认出来了。exclude：不要列的编号。"""
        k = norm(name)
        if not self.by_id or len(k) < 2:
            return []
        found = {}
        for p in self.by_id.values():
            if p["id"] in exclude:
                continue
            best = None
            for t, why in person_tokens(p):
                if why not in ("name", "alias"):
                    continue
                kt = norm(t)
                if len(kt) < 2 or kt == k:
                    continue
                if k in kt or kt in k:
                    sc = (0, abs(len(kt) - len(k)), "名字里包含")
                else:
                    sim = self._similar(k, kt)
                    if sim is None:
                        continue
                    sc = (1, sim, "名字很像（不是同一个人，没并）")
                if best is None or sc < best[0]:
                    best = (sc, t)
            if best:
                found[p["id"]] = (best[0], best[1])
        out = []
        for pid, (sc, t) in sorted(found.items(), key=lambda kv: (kv[1][0][0], kv[1][0][1], kv[0])):
            out.append({"id": pid, "name": self.by_id[pid]["name"], "token": t, "why": sc[2]})
        return out[:n]

    @staticmethod
    def _similar(a, b):
        """两个归一后的名字像不像 → 越小越像的 (编辑距离, -共有字数)，不像返回 None（query.py 的 name_similarity 同一套，只是不看人物卡）。
        中文：同姓（头一个字相同，阿/小/老/大 不算）且差一个字，或差两个字但除了姓还共有一个字；三个字以上只差一个字。英文：差不超过一个字符，或相似度 ≥ 0.85。"""
        if CJK_RE.fullmatch(a) and CJK_RE.fullmatch(b) and 2 <= len(a) <= 5 and 2 <= len(b) <= 5:
            ed = edit_distance(a, b, 2)
            if ed > 2:
                return None
            shared = len(set(a[1:]) & set(b[1:]))
            if a[0] == b[0] and a[0] not in PARTICLES and (ed == 1 or shared >= 1):
                return (ed, -shared)
            if ed == 1 and min(len(a), len(b)) >= 3:
                return (ed, -len(set(a) & set(b)))
            return None
        if min(len(a), len(b)) >= 4 and not CJK_RE.search(a + b):
            if edit_distance(a, b, 1) <= 1:
                return (1, 0)
            if difflib.SequenceMatcher(None, a, b).ratio() >= 0.85:
                return (2, 0)
        return None

    # ------------------------------------------------------------ 页
    def stems(self, p):
        """这个人的页名（去掉类型后缀、手机号换成遮罩形式、NFC）：主页那个在前，再是 merged_stems。"""
        out = []
        wm = p.get("wiki_main")
        if wm:
            s = page_base(os.path.basename(str(wm)).rsplit(".md", 1)[0])
            out.append(stem_key(s))
        for s in p.get("merged_stems") or []:
            out.append(stem_key(s))
        return list(dict.fromkeys(x for x in out if x))

    def person_of_page(self, stem_or_path):
        """页名或路径 → 拥有这页的人（名册那一行）或 None（没人认领、或两个人都认领）。"""
        s = os.path.basename(str(stem_or_path or ""))
        s = s[:-3] if s.endswith(".md") else s
        ids = self._pages.get(stem_key(page_base(s))) or self._pages.get(stem_key(s)) or set()
        return self.by_id[next(iter(ids))] if len(ids) == 1 else None

    # ------------------------------------------------------------ 搜索词
    def terms(self, p, asr_min_len=3):
        """查这个人时拿去搜文字的词：名字、别名、微信备注（整个）、昵称。
        不收：语音错字里不到 asr_min_len 个字的（两个字的错字往往是常用词，如「粥名」；调用方自己查的那个词另外会放进去）、
        两个字母以下的英文词（别名「Fi」会命中 Wi-Fi）、微信 id、不像名字的昵称（英文要四个字符以上，中文要两个字以上）。"""
        out = [p.get("name", "")]
        out += list(p.get("aliases") or [])
        for w in p.get("wechat") or []:
            if not isinstance(w, dict):
                continue
            out += [str(r) for r in w.get("remarks") or []]
            nick = str(w.get("nick") or "").strip()
            nk = norm(nick)
            if nick and not WXID_RE.match(nick) and ((CJK_RE.search(nk) and len(nk) >= 2) or (nk.isascii() and len(nk) >= 4)):
                out.append(nick)
        out += [a for a in p.get("asr_variants") or [] if len(norm(a)) >= asr_min_len]
        res = []
        for t in out:
            t = str(t or "").strip()
            k = norm(t)
            if len(k) < 2 or WXID_RE.match(t) or (k.isascii() and len(k) < 3):
                continue
            for x in (t, t.strip("-_~～·.,，、:：")):            # 「蒋鹏～」页里也写成「蒋鹏」，两种写法都搜
                if len(norm(x)) >= 2 and x not in res:
                    res.append(x)
        return res

    def strong_keys(self, p):
        """这个人名字、别名、微信 id、备注、昵称归一后的键（不含语音错字）。"""
        return {norm(t) for t, why in person_tokens(p) if why != "asr" and len(norm(t)) >= 2}

    def all_names(self, p):
        """名册里这个人所有能认出他的写法（名字、别名、语音错字、微信 id、备注、昵称），去重。"""
        out = []
        for t, _why in person_tokens(p):
            if t not in out:
                out.append(t)
        return out


EMPTY = Registry()
_CACHE = {}


def load(vault=None, path=None):
    """读名册 → Registry。文件不在、读不出、SKEL_REGISTRY=off：返回空的（falsy）。按（路径、修改时间、大小）缓存，文件变了自动重读。"""
    p = path if path is not None else registry_path(vault)
    if not p:
        return EMPTY
    try:
        st = os.stat(p)
    except OSError:
        _CACHE.pop(p, None)
        return Registry(path=p)
    sig = (st.st_mtime_ns, st.st_size)
    hit = _CACHE.get(p)
    if hit and hit[0] == sig:
        return hit[1]
    rows, errs = [], []
    try:
        with open(p, encoding="utf-8") as f:
            for ln, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError as e:
                    errs.append(f"第 {ln} 行不是合法 JSON：{e}")
    except (OSError, UnicodeDecodeError) as e:
        return Registry(path=p, errors=[f"读不出来：{e}"])
    reg = Registry(rows, path=p, errors=errs)
    _CACHE[p] = (sig, reg)
    return reg


def find(name, vault=None, path=None):
    """load(...).find(name) 的快捷写法。"""
    return load(vault, path).find(name)


# ---------------------------------------------------------------- 写入用的纯文本函数（落盘在 writeback.py：加锁、原子替换）
def dumps(row):
    """一行 JSON，和种子文件同样的写法（ensure_ascii=False、默认分隔符），读回来再写一遍字节不变。"""
    return json.dumps(row, ensure_ascii=False)


def parse_text(text):
    """名册全文 → [(行号 0 起, 行字符串, 解析出的字典或 None)]。"""
    out = []
    for i, line in enumerate(text.split("\n")):
        if not line.strip():
            continue
        try:
            out.append((i, line, json.loads(line)))
        except ValueError:
            out.append((i, line, None))
    return out


def next_id(rows):
    """下一个编号 p-NNNN：已有最大的加一（只增不复用；合并时作废的号以后放进 retired 列表，到时这里要一起算）。"""
    top = 0
    for r in rows:
        m = re.fullmatch(r"p-(\d{4,})", str((r or {}).get("id") or ""))
        if m:
            top = max(top, int(m.group(1)))
    return "p-%04d" % (top + 1)


def new_row(pid, name, *, source, first_seen, wechat=None, relation="", wiki_main=None, status="待确认", kind="person", aliases=None):
    """一条新名册行（字段顺序同种子）。sources 里写清来源，status 默认待确认。"""
    return {"id": pid, "name": name, "kind": kind, "aliases": list(aliases or []), "asr_variants": [], "relation": relation,
            "wechat": list(wechat or []), "contact_ids": [], "wiki_main": wiki_main, "merged_stems": [], "status": status,
            "first_seen": first_seen, "sources": {"relation": "（待补）", "created": source}}


def add_row_text(text, row):
    """名册全文末尾加一行（其余字节不动）→ 新全文。"""
    if text and not text.endswith("\n"):
        text += "\n"
    return text + dumps(row) + "\n"


def set_wiki_main_text(text, pid, wiki_main, old_stem=None):
    """把编号 pid 的 wiki_main 换成新的；旧主页的页名（old_stem）并进 merged_stems（还没有才加）。只重写这一行，其余行字节不动。
    → (新全文, 新的那一行字典)；找不到这个编号返回 (None, None)。"""
    lines = text.split("\n")
    for i, line, row in parse_text(text):
        if row and row.get("id") == pid:
            row = dict(row)
            row["wiki_main"] = wiki_main
            stems = list(row.get("merged_stems") or [])
            if old_stem and old_stem not in stems and stem_key(old_stem) != stem_key(page_base(os.path.basename(wiki_main).rsplit(".md", 1)[0])):
                stems.append(old_stem)
            row["merged_stems"] = stems
            lines[i] = dumps(row)
            return "\n".join(lines), row
    return None, None
