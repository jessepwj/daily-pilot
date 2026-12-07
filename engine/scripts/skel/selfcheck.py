"""selfcheck：问之前先查（2026-10-20 加，开关 skel/features.json 的 selfcheck，默认关；要和 edit 一起开）。

为什么：10-15 到 10-20 的 88 条推给本人的问题和待办里，73 条本来不该问——答案在原料、当天材料、知识库、待办账本、本人以前的回答里，或者推得出来；
真正只有本人能答的 4 条。原因之一是提问那几步（compose、edit）没有工具，查不了原料，也不翻知识库（edit.md 里「原文里查得到的不准问」等于没法执行）。
本人的话（10-20）：「很多问题对我来讲是明确的……很多应该是可以比较明确的推理出来的，或者在知识库是可以找到的。如果你有很多这样的疑问，我就没有办法继续让你去做某一些事情。」

位置：compose 之后、judge 和 edit 之前（计划页《个人记录整理·记忆层改造计划》第 4 节执行顺序第 3 项）。

做什么（这个模块不调模型，调模型在 understand.py 的 step_selfcheck，每批一次 `claude -p`，带 Read、Grep、Glob 和只许跑 query.py 的 Bash）：
  collect       05_成稿.json 里「要问本人的问题」（questions，编号 Q<序号>）和「要本人回答或选择的待办」（todos 里本人的、等本人的、文字里带疑问的，编号 C<序号>，和 judge 同一个编号）
  batches       按每批 BATCH 条分批（一般一批；超了才分），批间并行
  where_text    告诉模型去哪查（路径全部跟着环境变量走：SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT、SKEL_LEDGER、PHONE_ID，隔离拷贝里跑也指向拷贝）
  norm_row      规整模型每条的结论：
                  found     查到了：结论 + 出处（文件路径 + 逐字原话）。脚本回文件核原话，一条也核不到就降成 inferred
                  inferred  推得出：写「AI 推断：…（依据）」，照常放出，不作为问题。把握低又涉及钱、承诺、账号、凭证的，改成 ask（带着猜测）
                  ask       查不到、且答案会改变钱、承诺、账号、凭证或接下来要做的事：保留为问题，补上时刻、原话、当时在做什么、AI 的最佳猜测、改窄后的问法。
                            答案不改变任何事的 ask，改成「不问」（drop），有猜测就记成推断
  merge/render_md  合成 05_自查.json、05_自查.md（放在当天理解目录，和 05a_研判、05b_综合 同一风格）
  view_for_edit    给 edit 看的成稿候选：已查到、已推断、不问的问题从 questions 里拿掉；有结论的待办多挂一个 selfcheck 字段。成稿文件本身不动（哈希、质量核对、发布都认原文件）
  view_for_judge   给 judge 看的：同一批待办的 selfcheck 字段（judge.py 的 item_md 把它写进材料，研判就不会被「不明」锚定）
  section_for_edit / rules_for_edit  edit 材料末尾的「自查结果」一节，和只在有自查结果时才加的规则（prompts/edit_selfcheck.md，edit.md 正文不改）
  apply         edit 之后的保险：edit 要是还问了已查到、已推断的问题就去掉（并把被它挡成「待确认」的待办放回来）；仍要问的问题换成自查改窄后的问法；
                查到「已办 / 不用办 / 不归本人」而 edit 还放出的待办，改成不放出；仍要问的待办在文字末尾补「（AI 猜：…）」
出错只记日志、跳过自查，不挡整次运行（understand.py 的 step_selfcheck：写 05_自查.fail.json，edit 完全按没有自查走）。开关关着：不跑、不进提示词、不改任何产出。
"""
import datetime as dt
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import portable  # noqa: E402
import prconfig  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core  # noqa: E402

NAME = "05_自查.json"
NAMES = ("05_自查.json", "05_自查.md", "05_自查.fail.json")
MAX_ITEMS = 30                # 一次最多查这么多条（问题优先）
BATCH = 16                    # 每批最多这么多条；超过才分批（同一批共享查到的东西，比一条一条查省）
PAR = 3                       # 批间并行最多这么多个
BASIS_MAX = 4                 # 每条最多留几条出处
QUOTE_MIN = 4                 # 出处原话至少这么长才核
FILE_MAX = 30_000_000         # 核原话时最多读这么多字节
LAST_DAYS = 6                 # 前几天的整理目录列几个

VERDICTS = ("found", "inferred", "ask")
RESOLVED = ("found", "inferred", "drop")        # 不再作为问题的（drop = 查了仍拿不准，但答案不改变任何事）
CONFS = ("高", "中", "低")
AFFECTS = ("钱", "承诺", "账号", "凭证", "要做的事", "无")
HIGH_STAKES = ("钱", "承诺", "账号", "凭证")
ASK_CONF = ("低",)             # 推断的把握在这些档、答案又影响 HIGH_STAKES 里的事，就改回「要问」；想更保守就加上「中」（会多问一些）
SETTLED_NOTE = "已办、不用办或不归本人"

# 待办里「要本人回答或选择」的文字特征（kind 是「等本人」的一律算）
ASK_RE = re.compile(r"要不要|是否|是不是|该不该|能不能|行不行|对不对|哪[个一些位台条]|还是|[？?]|不明|没说|没写|没有说|没见|未说|不清楚|拿不准|不确定|待确认|选择|选一个|批不批|批准|不知道|谁的|对象不明")
OWN_WHO = ("", "本人", "我", "用户", "用户本人")


def _s(x):
    return str(x if x is not None else "").strip()


def _clip(s, n):
    s = re.sub(r"\s+", " ", _s(s))
    return s if len(s) <= n else s[:n].rstrip() + "…"


def tidy(s, n):
    """给本人看的短句：不超过 n 字就原样；超了就退到 n 字以内最后一个句末标点（。；！？），再退到最后一个逗号、顿号，都没有就返回空串（调用方宁可不加，也不用「…」截半句）。"""
    s = re.sub(r"\s+", " ", _s(s))
    if len(s) <= n:
        return s
    for seps in ("。；;！!？?", "，,、"):
        cut = max((s.rfind(c, 0, n) for c in seps), default=-1)
        if cut >= max(8, n // 3):
            return s[:cut].rstrip("，,、。；; ") if seps[0] == "，" else s[:cut + 1]
    return ""


def norm(s):
    return re.sub(r"[\W_]+", "", _s(s)).lower()


def scrub(s):
    """进结果文件、进提示词的文字：密钥一类长串隐去、卡号这类长数字遮中间，手机号不遮（同 judge.scrub）。"""
    return J.scrub(s)


# ---------------------------------------------------------------- 1. 收集要查的条目
def is_mine(t):
    who = _s(t.get("who"))
    return who in OWN_WHO or who == prconfig.owner_name()


def collect(comp):
    """(items, over)：要查的条目，和因为超过 MAX_ITEMS 没查的编号。
    item：{id, kind_of "question"|"todo", text, 待办另有 who、kind、when、src、quote}。问题在前，待办按成稿里的先后。"""
    items = []
    for k, q in enumerate(comp.get("questions") or []):
        text = _s(q.get("q") if isinstance(q, dict) else q)
        if text:
            items.append({"id": f"Q{k}", "kind_of": "question", "text": text})
    for k, t in enumerate(comp.get("todos") or []):
        if not isinstance(t, dict) or not _s(t.get("text")):
            continue
        kind = _s(t.get("kind"))
        if kind == "等对方" or not is_mine(t):
            continue
        text = _s(t.get("text"))
        if kind == "等本人" or ASK_RE.search(text):
            items.append({"id": f"C{k}", "kind_of": "todo", "text": text, "who": _s(t.get("who")) or "本人", "kind": kind, "when": _s(t.get("when")),
                          "src": _s(t.get("src")), "quote": _s(t.get("quote"))})
    over = [it["id"] for it in items[MAX_ITEMS:]]
    return items[:MAX_ITEMS], over


def batches(items, size=None):
    size = size or BATCH
    return [items[i:i + size] for i in range(0, len(items), size)] or []


def item_md(it):
    if it["kind_of"] == "question":
        return f"#### [{it['id']}] 要问本人的问题（成稿 questions 第 {it['id'][1:]} 个）\n{it['text']}"
    out = [f"#### [{it['id']}] 要本人答复的待办（成稿 todos 第 {it['id'][1:]} 条）｜{it['who']}｜{it['kind'] or '待办'}" + (f"｜时间：{it['when']}" if it["when"] else ""),
           f"文字：{it['text']}"]
    if it["src"]:
        out.append(f"出处：{it['src']}")
    if it["quote"]:
        out.append(f"原话：「{it['quote']}」")
    return "\n".join(out)


def material(batch, n, total, day, mode, cutoff, comp_path):
    head = (f"# 自查材料：批 {n}/{total}｜{day} {'中午' if mode == 'noon' else '凌晨'}整理（截止 {cutoff or '24:00'}）\n\n"
            f"本批要查的条目：{'、'.join(it['id'] for it in batch)}（每一条都要给结论）。成稿全文在 {comp_path}（这些条目的来处，需要时去读）。\n"
            f"（「本人」= {prconfig.owner_name()}。）\n\n")
    return head + "\n\n".join(item_md(it) for it in batch)


# ---------------------------------------------------------------- 2. 去哪查
def phone_base():
    try:
        return core.phone_base(os.environ.get("PHONE_ID", "main"))
    except Exception:  # noqa: BLE001
        return ""


def query_cmd():
    return f"python3 {portable.bash_path(os.path.join(HERE, 'query.py'))}"      # 和 llm_config 里 bash_allow 的前缀同一种写法（Windows 上正斜杠）


def read_dirs(root):
    """模型能读的目录（--add-dir）：原料根目录、知识库、时间线和理解目录（隔离拷贝里跑时在拷贝里）、账本所在目录、手机数据目录。只留存在的、去重。"""
    cands = [root, core.VAULT, core.TL_ROOT, core.understand_root(), os.path.dirname(L.path()), os.path.dirname(L.store_path()), phone_base()]
    out = []
    for d in cands:
        if d and os.path.isdir(d) and d not in out:
            out.append(d)
    return out


def _exists(p):
    return bool(p) and os.path.exists(p)


# 钱和账户、人物名册三张正本表（2026-10-20 第 8 步；AGENTS.md「固定字段的正本在 data/」）：「这个户号是谁的、要不要本人缴」「谁欠谁、付过没有」「这笔钱为什么付」
# 这类问题先在这里找，别问本人——比如旧居电费户号在账户表里是房东的表（不归本人缴）。一行一条 JSON，用 Grep 关键词，别整份读。
DATA_TABLES = (
    ("钱表", ("data", "money", "money.jsonl"),
     "转账和约定，一行一笔：id（M日期-序号）、date/time、amount、from/to（「p-编号 名字」或 org:单位）、direction（付出/收入/代付/转交）、status（已付/待付/已退/未定）、kind（转账/约定）、for（为了什么）、related、evidence（出处原话）。"
     "转账、谁欠谁、付过没有、为什么付，先 Grep 人名、金额、关键词"),
    ("账户表", ("data", "accounts", "accounts.jsonl"),
     "账户，一行一个：id（A编号）、kind（电费户/银行卡/Claude 账号/中转站/订阅/云服务/话费账户）、name、owner（户主，不一定是本人）、user、payer、identifier（电费户号明文、银行卡只有 ***尾号）、status、renew（续期日）、evidence。"
     "户号是谁的、要不要本人缴、卡尾号是哪张卡、订阅和账号什么时候续期，先 Grep 户号、尾号、名字"),
    ("人物名册", ("data", "people", "registry.jsonl"),
     "每人一行：id（p-编号）、name、aliases、asr_variants（语音转写的错字）、wechat（微信 id 和备注）、relation。钱表、账户表里「p-编号 名字」的编号对应这里；认人、查「这个人是谁」先 Grep 名字"),
)


def where_text(day, out_dir, root, vault):
    """「去哪查」一节：路径都是绝对路径，跟着环境变量走（隔离拷贝里指向拷贝）。不存在的路径不列。"""
    ur = core.understand_root()
    base = phone_base()
    lines = []

    def add(label, path, what):
        if _exists(path):
            lines.append(f"- {label}：`{path}`" + (f"　{what}" if what else ""))

    lines.append("**先翻这几处（便宜、命中率高），再翻后面的：**")
    add("本人以前的回答", os.path.join(base, "reports", "answers.jsonl") if base else "", "一行一条 {day,time,text}，是本人亲口答过的事实。**第一个 Grep 它**；关键词用人名、项目名、原话里的词")
    add("学到的事实", os.path.join(ur, "_learn", "day_facts.jsonl"), "本人在网页上打标签、反馈里说的，已对上条目")
    add("网页标签", os.path.join(ur, "_feedback", "tags.jsonl"), "本人给待办打的「已办 / 不用做了 / 还在等」")
    add("待办账本", L.store_path(), L.store_desc())
    for label, rel, what in DATA_TABLES:           # 钱、账户、人物的正本表（知识库 data/ 下）：只列模型读得到的（在 read_dirs 之内、文件在）
        if vault and resolve_file(os.path.join(vault, *rel), _roots(root)):
            lines.append(f"- {label}：`{os.path.join(vault, *rel)}`　{what}")
    add("当天整理目录", out_dir, "00_骨架.md（全天语音段、停留、通话）、02_其他线.material.md（通知、短信、应用使用、定位）、03_跨线.md、04_核对.md、05_成稿.json、"
                                "blocks/*.material.md（逐句原文，带时刻）、blocks/*.note.md")
    d0 = dt.date.fromisoformat(day)
    for n in range(1, LAST_DAYS + 1):
        d = (d0 - dt.timedelta(days=n)).isoformat()
        p = os.path.join(ur, d)
        if os.path.isdir(p):
            add(f"{d} 的整理", p, "05b_综合.md（那天放给本人看的）、05_成稿.md、04_核对.md" if n <= 3 else "")
    add("电脑线原料", os.path.join(root, "电脑", "原料", day), "human.jsonl（本人对电脑上各 AI 会话说的话，带会话名和时刻）、bg-replies.jsonl / replies.jsonl（AI 的回复）、"
                                                               "pending-questions.json（在等本人答的）、sessions.json；前几天在同级的日期目录")
    add("电脑线摘要", os.path.join(root, "电脑", "摘要"), "<日期>.md")
    add("微信原料", os.path.join(root, "微信", "原料", day, "chats"), "每个聊天一个 json（messages[].ts/from/text）；前几天在同级的日期目录；人名对照 " + os.path.join(root, "微信", "人名对照.json"))
    if base:
        add("语音转写", os.path.join(base, "transcripts", f"{day}.jsonl"), "")
        add("通知", os.path.join(base, "notifications", f"{day}.jsonl"), "（前几天同名）")
        add("通话短信原文", os.path.join(base, "extra", "raw", f"{day}.json"), "calls、sms（前几天同名）；缴费、户号、验证对象这类事先在这里找同号码的历史")
        add("手机报告", os.path.join(base, "reports"), "pushes.json（推给本人的飞书）、calls/（通话总结）")
    add("知识库 人物页", os.path.join(vault, "wiki", "people") if vault else "", "文件名 <名字>人物与资料整理.md；Grep 人名；「决策与偏好账本」里有本人的决定")
    add("知识库 项目页", os.path.join(vault, "wiki", "projects") if vault else "", "")
    add("知识库 个人记录日页", os.path.join(vault, "wiki", "reflections", "个人记录") if vault else "", "<日期> 个人记录.md，前几天的决定、待办、人是谁")
    q = query_cmd()
    kb = f"python3 {portable.bash_path(os.path.join(HERE, 'kbindex.py'))} search"
    lines += ["", "**知识库查询（Bash 只许跑下面这两个命令，别的命令会被拒；不要用管道）：**",
              f"- `{kb} 词 [词…] [--path wiki/people/] [--days 14] [--limit 20]`：本机全文索引，整个 wiki 和 data 下的名册、钱表、账户表、待办账本按字面搜，不分大小写；"
              "多个词按「同一行 > 相邻几行 > 同一节 > 同一页」排；金额 7900 / 7,900 / 7900.00 都认；每条是 `路径:行号｜日期｜分区｜§标题｜原文`。"
              "比 query.py 范围大（包括 wiki/log.md、meta、归档、来源页），人名、别名、语音错字、户号尾号、金额先搜这里，没命中换短一点的词或别名；"
              "**查到的要 Read 那个路径的那一行核对原文，核不到就当没查到**",
              f"- `{q} --person 名字`：这个人最近定了什么、欠什么（认不出名字时会列相近的；人物页名是微信备注名，别名和简称先试几个）；后面会附上钱表、账户表里他的行（M 开头是钱，A 开头是账户），以及待办账本里跟他有关的条目（L 开头，包括还没放到本人面前报过的）",
              f"- `{q} --project 项目名`、`{q} --q 关键词`（空格隔开的多个词要在同一行出现，多词没命中先用上面的索引搜）、`--open` 只看没办完的、`--days 14` 限最近、`--intent history` 连归档也查"]
    return "\n".join(lines)


# ---------------------------------------------------------------- 3. 规整模型输出
def _pick(v, allowed, default=""):
    v = _s(v)
    return v if v in allowed else default


def _b(v):
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes", "是")
    return bool(v)


def _roots(root):
    return [d for d in dict.fromkeys(read_dirs(root)) if d]


def resolve_file(path, roots):
    """出处里的文件路径 → 真实路径（必须在能读的目录之内）；找不到返回 ""。相对路径依次试各个根目录。"""
    p = _s(path)
    if not p:
        return ""
    cands = [p] if os.path.isabs(p) else [os.path.join(r, p) for r in roots]
    for c in cands:
        try:
            rp = os.path.realpath(c)
        except OSError:
            continue
        if os.path.isfile(rp) and any(rp == os.path.realpath(r) or rp.startswith(os.path.realpath(r) + os.sep) for r in roots):
            return rp
    return ""


def quote_in_file(quote, fpath):
    """原话（去标点空白后）能不能在文件里找到。jsonl、json 里的 \\uXXXX 转义先还原。"""
    q = norm(quote)
    if len(q) < QUOTE_MIN or not fpath:
        return False
    try:
        with open(fpath, "rb") as f:
            raw = f.read(FILE_MAX).decode("utf-8", errors="replace")
    except OSError:
        return False
    if q in norm(raw):
        return True
    if "\\u" in raw:
        txt = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw)
        return q in norm(txt)
    return False


def norm_basis(raw, roots):
    out = []
    for b in raw if isinstance(raw, list) else []:
        if isinstance(b, str):
            b = {"quote": b}
        if not isinstance(b, dict):
            continue
        raw_quote = _s(b.get("quote"))
        f = _s(b.get("file"))
        real = resolve_file(f, roots)
        # 先用原话本身回文件核，再遮长数字、隐去密钥后存（遮过的原话和文件对不上了）
        out.append({"file": f, "quote": scrub(raw_quote), "note": scrub(_clip(b.get("note"), 120)), "verified": bool(real and quote_in_file(raw_quote, real))})
        if len(out) >= BASIS_MAX:
            break
    return out


def norm_ask(raw, it):
    a = raw if isinstance(raw, dict) else {}
    return {"time": _clip(a.get("time"), 12), "quote": scrub(_clip(a.get("quote"), 80)), "doing": scrub(_clip(a.get("doing"), 60)),
            "guess": scrub(re.sub(r"\s+", " ", _s(a.get("guess")))[:200]), "q": scrub(re.sub(r"\s+", " ", _s(a.get("q")))[:200])}      # 猜测和问法不带「…」截断，给本人看时再用 tidy 取整句


def norm_row(raw, it, roots):
    """模型对一条的结论 → 规整的一行。返回 None = 没法用（缺 verdict 或缺结论），这条按没查过走。
    降级和改判都记在 note 里：found 的出处一条原话都核不到 → inferred；inferred 把握低又涉及钱、承诺、账号、凭证 → ask；ask 但答案不改变任何事 → drop（有猜测记成推断）。"""
    if not isinstance(raw, dict):
        return None
    verdict = _pick(raw.get("verdict"), VERDICTS)
    answer = scrub(_clip(raw.get("answer"), 300))
    conf = _pick(raw.get("confidence"), CONFS, "中")
    affects = _pick(raw.get("affects"), AFFECTS, "")
    basis = norm_basis(raw.get("basis"), roots)
    ask = norm_ask(raw.get("ask"), it)
    notes = []
    settled = it["kind_of"] == "todo" and _b(raw.get("settled"))
    if not verdict:
        return None
    if verdict in ("found", "inferred") and not answer:
        return None
    if verdict == "found" and not any(b["verified"] for b in basis):
        verdict = "inferred"
        notes.append("出处原话没核到（文件找不到或原话不在文件里），从「查到」降成「推断」")
    if verdict == "inferred" and conf in ASK_CONF and affects in HIGH_STAKES:         # 只认模型自己判的 affects（正则判「涉及钱」太粗，会把小事也拦成问题）
        ask["guess"] = ask["guess"] or answer
        verdict = "ask"
        notes.append("把握低又涉及钱、承诺、账号或凭证，从「推断」改回「要问」，推断当成 AI 的猜测")
    if verdict == "ask" and affects in ("无", ""):
        if ask["guess"] or answer:
            answer = answer or f"拿不准，最可能是：{ask['guess']}（答案不改变要做的事，不追问）"
            verdict, conf = "inferred", "低"
            notes.append("答案不改变钱、承诺、账号、凭证和要做的事，从「要问」改成「推断」，不问")
        else:
            verdict = "drop"
            notes.append("答案不改变任何要做的事，也没有结论可写：不问")
    if verdict == "ask" and not ask["q"]:
        guess = ask["guess"] or answer
        g = tidy(guess, 70).rstrip("。；;！!？? ")
        ask["q"] = (tidy(it["text"], 60) or "这件事") + (f"　我猜：{g}，对吗？" if g else "")
    if verdict == "ask" and not (ask["guess"] or answer):
        notes.append("没给 AI 的最佳猜测")
    return {"id": it["id"], "kind_of": it["kind_of"], "text": _clip(it["text"], 200), "verdict": verdict, "answer": answer, "basis": basis, "confidence": conf,
            "affects": affects, "settled": settled, "ask": ask, "note": "；".join(notes)}


def norm_batch(raw, batch, roots):
    """一批的模型输出 → ({编号: 行}, [没给结论的编号])。"""
    by = {_s(r.get("id")): r for r in (raw.get("items") if isinstance(raw, dict) and isinstance(raw.get("items"), list) else []) if isinstance(r, dict)}
    rows, missing = {}, []
    for it in batch:
        r = norm_row(by.get(it["id"]), it, roots)
        if r is None:
            missing.append(it["id"])
        else:
            rows[it["id"]] = r
    return rows, missing


def merge(day, mode, cutoff, src_hash, run_id, items, rows, missing, over, failed, usage, model):
    order = {it["id"]: n for n, it in enumerate(items)}
    out = sorted(rows.values(), key=lambda r: order.get(r["id"], 999))
    counts = {v: sum(1 for r in out if r["verdict"] == v) for v in VERDICTS + ("drop",)}
    return {"day": day, "mode": mode, "cutoff": cutoff, "src_hash": src_hash, "run": run_id, "model": model,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "asked": len(items), "counts": counts, "items": out,
            "unchecked": missing + [i for i in over], "over_cap": over, "failed_batches": failed, "usage": usage}


# ---------------------------------------------------------------- 4. 给人看的 Markdown
def src_short(b):
    return os.path.basename(_s(b.get("file"))) or "（无文件）"


def basis_text(r, n=2):
    bits = []
    for b in r["basis"][:n]:
        bits.append(f"{src_short(b)}「{_clip(b['quote'], 60)}」" + ("" if b["verified"] else "（原话没核到）"))
    return "；".join(bits)


def one_line(r):
    """edit 材料里的一行。"""
    tag = {"found": "已查到", "inferred": "已推断", "ask": "仍要问", "drop": "不问"}[r["verdict"]]
    head = f"- [{r['id']}] {tag}｜原{'问题' if r['kind_of'] == 'question' else '待办'}：{_clip(r['text'], 70)}"
    if r["verdict"] == "found":
        body = f"结论：{r['answer']}｜出处：{basis_text(r)}"
    elif r["verdict"] == "inferred":
        body = f"AI 推断：{r['answer']}｜把握{r['confidence']}" + (f"｜依据：{basis_text(r)}" if r["basis"] else "")
    elif r["verdict"] == "ask":
        a = r["ask"]
        body = (f"补充：时刻 {a['time'] or '未定位'}；原话「{a['quote']}」；当时在做：{a['doing'] or '未查到'}；AI 的最佳猜测：{a['guess'] or r['answer'] or '没有'}；"
                f"答案会改变：{r['affects']}；建议问法：{a['q']}")
    else:
        body = "答案不改变任何要做的事，不用问" + (f"（{r['note']}）" if r["note"] else "")
    flag = f"｜自查判断这件事{SETTLED_NOTE}（settled）" if r["kind_of"] == "todo" and r["settled"] and r["verdict"] in ("found", "inferred") else ""
    return f"{head}｜{body}{flag}"


SECTION_TITLE = ("## 自查结果（上一步 sonnet 带着读文件的工具，去原料、知识库、待办账本、本人以前的回答里，对成稿候选里每条「要问本人的问题」（Q 开头，是候选 questions 的序号）"
                 "和「要本人答复的待办」（C 开头，是候选 todos 的序号）逐条查过；已查到、已推断、不问的问题，脚本已经从上面成稿候选的 questions 里拿掉了）")


def section_for_edit(doc):
    if not doc or not doc.get("items"):
        return ""
    return "\n\n" + SECTION_TITLE + "\n" + "\n".join(one_line(r) for r in doc["items"])


def rules_for_edit():
    """edit 提示词里「自查结果怎么用」的规则（prompts/edit_selfcheck.md）；只在有自查结果时才加。"""
    return J.read(os.path.join(HERE, "prompts", "edit_selfcheck.md"))


def render_md(doc):
    c = doc.get("counts") or {}
    lines = [f"# 自查（问之前先查）：{doc['day']} {doc.get('mode', '')}", "",
             f"- 要查 {doc['asked']} 条：查到 {c.get('found', 0)}、推断 {c.get('inferred', 0)}、仍要问 {c.get('ask', 0)}、不问 {c.get('drop', 0)}；没给结论 {len(doc.get('unchecked') or [])} 条"
             + (f"；失败的批 {len(doc['failed_batches'])} 个" if doc.get("failed_batches") else ""),
             f"- 模型 {doc.get('model')}；用量 {json.dumps(doc.get('usage') or {}, ensure_ascii=False)}", ""]
    for title, vs in (("仍要问（保留为问题）", ("ask",)), ("已查到", ("found",)), ("已推断", ("inferred",)), ("不问", ("drop",))):
        rows = [r for r in doc["items"] if r["verdict"] in vs]
        if not rows:
            continue
        lines += [f"## {title}", ""]
        for r in rows:
            lines.append(one_line(r))
            if r["note"]:
                lines.append(f"  - 脚本备注：{r['note']}")
            for b in r["basis"]:
                lines.append(f"  - 出处：`{b['file']}`「{b['quote']}」" + ("" if b["verified"] else "　⚠️原话没核到") + (f"　{b['note']}" if b["note"] else ""))
        lines.append("")
    if doc.get("unchecked"):
        lines += ["## 没给结论的（按没有自查走）", "", "、".join(doc["unchecked"]), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- 5. 给下游
def usable(doc, src_hash, mode):
    """edit、judge 要用的自查结果：文件在、是现在这份成稿出的（哈希对得上）、模式一致、至少一条。"""
    return isinstance(doc, dict) and bool(doc.get("items")) and doc.get("src_hash") == src_hash and not (doc.get("mode") and doc["mode"] != mode)


def by_id(doc):
    return {r["id"]: r for r in (doc or {}).get("items") or []}


def brief(r):
    """挂在成稿候选待办上的 selfcheck 字段（给 edit、judge 看）。"""
    d = {"verdict": r["verdict"], "answer": r["answer"]}
    if r["verdict"] == "ask":
        d["guess"] = r["ask"]["guess"] or r["answer"]
        d["affects"] = r["affects"]
    if r["settled"] and r["verdict"] in ("found", "inferred"):
        d["settled"] = True
    if r["verdict"] in ("found", "inferred") and r["basis"]:
        d["basis"] = basis_text(r, 1)
    return d


def view_for_edit(comp, doc):
    """成稿候选给 edit 看的版本：已查到、已推断、不问的问题拿掉；有结论的待办多挂 selfcheck。原 comp 不改。"""
    by = by_id(doc)
    out = dict(comp)
    out["questions"] = [q for k, q in enumerate(comp.get("questions") or []) if (by.get(f"Q{k}") or {}).get("verdict") not in RESOLVED]
    todos = []
    for k, t in enumerate(comp.get("todos") or []):
        r = by.get(f"C{k}")
        todos.append(dict(t, selfcheck=brief(r)) if r and isinstance(t, dict) else t)
    out["todos"] = todos
    return out


def view_for_judge(comp, doc):
    """给 judge 看的版本：只给待办挂 selfcheck（问题不归研判管）。"""
    by = by_id(doc)
    out = dict(comp)
    out["todos"] = [dict(t, selfcheck=brief(by[f"C{k}"])) if isinstance(t, dict) and f"C{k}" in by else t for k, t in enumerate(comp.get("todos") or [])]
    return out


def judge_line(sc):
    """judge 材料里的一行（item_md 用）。"""
    if not isinstance(sc, dict) or not sc.get("verdict"):
        return ""
    tag = {"found": "已查到", "inferred": "AI 推断", "ask": "仍拿不准", "drop": "不问"}.get(sc["verdict"], "")
    txt = f"自查（上一步已去原料、知识库、账本、本人以前的回答里翻过）{tag}：{sc.get('answer') or sc.get('guess') or ''}"
    if sc.get("basis"):
        txt += f"（出处：{sc['basis']}）"
    if sc.get("settled"):
        txt += f"；自查判断这件事{SETTLED_NOTE}"
    return txt


# ---------------------------------------------------------------- 6. edit 之后的保险
def _time_tokens(s):
    return set(re.findall(r"(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d", str(s or "")))


def _quotes(s):
    return {m for m in re.findall(r"[「“\"]([^」”\"]{3,30})[」”\"]", str(s or ""))}


def match_question(edq, cqs):
    """edit 的一个问题 ↔ 成稿候选里的哪个问题（下标），对不上返回 None。字面相似度加上「同一个时刻」「同一句引文」两个加分。"""
    best = (0.0, None)
    blob = _s(edq.get("q"))
    for k, c in enumerate(cqs):
        c = _s(c.get("q") if isinstance(c, dict) else c)
        if not c:
            continue
        s = max(E.sim(blob, c), E.sim(blob + _s(edq.get("about")), c))
        s += 0.25 * bool(_time_tokens(blob) & _time_tokens(c)) + 0.25 * bool(_quotes(blob) & _quotes(c))
        if s > best[0]:
            best = (s, k)
    return best[1] if best[0] >= 0.45 else None


def apply(ed, doc, mapping, comp):
    """edit 之后的保险（原地改 ed）。返回 notes：{counts, removed_questions, enriched_questions, restored_todos, forced, guess_added, kept_resolved}。"""
    by = by_id(doc)
    cqs = comp.get("questions") or []
    notes = {"counts": doc.get("counts") or {}, "removed_questions": [], "enriched_questions": [], "restored_todos": [], "forced": [], "guess_added": []}
    kept = []
    for n, q in enumerate(ed.get("questions") or []):
        k = match_question(q, cqs)
        r = by.get(f"Q{k}") if k is not None else None
        if r and r["verdict"] in RESOLVED:
            notes["removed_questions"].append({"id": r["id"], "q": _clip(q["q"], 60), "verdict": r["verdict"]})
            tgt = E.find_target(ed, q.get("about"))
            if tgt and tgt[0] == "todos":
                t = ed["todos"][tgt[1]]
                if t.get("status") == "待确认" and not t.get("show") and _s(t.get("fold_reason")).startswith("待确认：由问题"):
                    t["status"], t["show"], t["fold_reason"] = "未办", True, ""
                    notes["restored_todos"].append(_clip(t["text"], 40))
            continue
        if r and r["verdict"] == "ask":
            a = r["ask"]
            new_q = a["q"] if a["q"] and len(a["q"]) >= 12 else (_s(q["q"]) + (f"（我猜：{tidy(a['guess'], 40)}）" if tidy(a["guess"], 40) else ""))
            if new_q != q["q"]:
                q["q"] = tidy(new_q, 140) or _s(q["q"])
                notes["enriched_questions"].append(r["id"])
            if not _s(q.get("why")) and r["affects"] not in ("", "无"):
                q["why"] = f"答案会改变：{r['affects']}"
            q["selfcheck"] = {"id": r["id"], "time": a["time"], "quote": a["quote"], "doing": a["doing"], "guess": a["guess"]}
        kept.append(q)
    if "questions" in ed:
        ed["questions"][:] = kept
    tmap = {int(k): v for k, v in ((mapping or {}).get("todos") or {}).items()}
    for k, j in tmap.items():
        r = by.get(f"C{k}")
        if r is None or j >= len(ed.get("todos") or []):
            continue
        t = ed["todos"][j]
        if r["verdict"] == "found" and r["settled"] and r["confidence"] != "低" and any(b["verified"] for b in r["basis"]) and t.get("show"):
            t["show"], t["status"] = False, "已办"
            t["fold_reason"] = "自查：" + (tidy(r["answer"], 80) or "查到这件事已办、不用办或不归本人")
            notes["forced"].append({"id": r["id"], "what": f"待办「{_clip(t['text'], 24)}」自查查到{SETTLED_NOTE}，改成不放出"})
        elif r["verdict"] == "ask" and t.get("show") and (r["ask"]["guess"] or r["answer"]) and "猜" not in t["text"]:
            guess = tidy(r["ask"]["guess"] or r["answer"], 50)
            if guess:
                t["text"] = _s(t["text"]).rstrip("。；;") + f"（AI 猜：{guess}）"
                notes["guess_added"].append(r["id"])
    return notes


def issues_of(notes):
    """给 edit 的 issues 用的警告：脚本改了 edit 的什么。"""
    out = []
    for r in notes["removed_questions"]:
        out.append({"sev": "warn", "code": "selfcheck_question_removed", "msg": f"自查 {r['id']}（{r['verdict']}）：edit 还是问了「{r['q']}」，脚本去掉了"})
    for f in notes["forced"]:
        out.append({"sev": "warn", "code": "selfcheck_forced", "msg": f"自查 {f['id']}：{f['what']}（edit 没照做）"})
    return out
