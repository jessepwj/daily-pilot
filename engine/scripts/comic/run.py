#!/usr/bin/env python3
"""每日连环画（完整档）：每天早上把前一天整天那轮的整理结果画成 Daily Pilot 的连环画，送到手机 App 里。

只读整理的产物，不改它的任何文件，也不在它的流程里：
  材料  知识库里有那天的日页就用它 <paths.vault>/wiki/reflections/个人记录/<日> 个人记录.md；
        没有就用整理的成稿 <understand_root>/<日>/05_成稿.md。那一天的整天那轮发布过（<understand_root>/<日>/07_published_night.json 在）才画。
  写    调一次模型（claude -p，配置 comic.model / comic.effort）。写法用产品自己的规定（skills/daily-pilot-record/SKILL.md 的
        「第 2.5 步」），加上本目录 prompt.md 里针对日页的几条；可选的画面、样式从产品命令里现取。再让模型对着材料核一遍（review_prompt.md）。
  核对  脚本做（见 clean）：对白必须是材料里引号「」中的话，说话人要和材料写的对得上，对不上就去掉对白；
        每格的时刻、人物的称呼必须在材料里出现过；画面、样式的名字必须是产品里有的；手机号、卡号这类号码抹掉。
        标题或格子缺了、写得太长，让模型重写一次。
  画    产品命令 story render --input：只画连环画，不写产品自己的日记和待办（待办的正本在完整档的账本里，不另起一份）。
  送    产品命令 story push：先走手机 App 的无线桥接（手机上弹「画好了」的通知，带当天最要紧的一幕），不通再走 adb。
产物：页面在产品设置的输出目录（paths.output_dir）的 story/ 下；<comic.out_dir>/_记录/ 里是 <日>.payload.json（交给产品的内容）、
  <日>.done.json（画完的记号）、<日>.model.txt（模型的原始回答）、push.json（上一次送手机的结果）。

产品程序：缺省就是完整档所在的这份 Daily Pilot；想让每天的画不受开发影响，comic.dp_app 指向一份钉住的发布版。
产品的设置：缺省用 Daily Pilot 自己的设置目录（DAILY_PILOT_HOME，没有就 ~/.daily-pilot）；comic.dp_home 可另指一份
  （setup 会把它的输出目录指到 comic.out_dir、登记手机）。完整档的电脑上简单档的收集让路，两边不抢。

定时：任务 comic（daily-pilot full jobs 看），缺省每天 08:10、10:10、14:10 跑 --scheduled（配置 schedule.comic.times，空 = 不画）。
  画过就不重画；整理那边还没发布就等下一次；前三天里发布了但没画的顺手补上。最后一次还有没画成的、或画好了没送到手机，才发一条告警（notify）。
  00:00–08:00 送手机不弹通知；重画已经画过的日子也不弹。

  python3 scripts/comic/run.py                       画昨天（画过就跳过），送到手机
  python3 scripts/comic/run.py --date 2026-12-04     画指定的一天（可以给多个 --date）
      --force / --reuse / --dry-run / --no-push / --quiet / --print-prompt   见 --help
  python3 scripts/comic/run.py --scheduled           定时任务用：昨天加补前三天，最后一次还失败才告警
  python3 scripts/comic/run.py setup [--taste scifi] 第一次用：写产品的设置、登记手机（读手机 App 里的桥接口令）
  python3 scripts/comic/run.py push [--quiet]        只把已经画好的送到手机
  python3 scripts/comic/run.py dp story open --play  用这份连环画的设置运行任意产品命令（看、换样式、导出）
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True      # 下面要借用别的线的模块：不往它们的目录里写 __pycache__

HERE = Path(__file__).resolve().parent                 # <Daily Pilot>/engine/scripts/comic
SCRIPTS = HERE.parent
ENGINE = SCRIPTS.parent
for _p in (str(SCRIPTS), str(ENGINE / "wechat_line")):  # prconfig、portable、notifier、phonelab；llm.py：干净环境起 claude -p
    if _p not in sys.path:
        sys.path.insert(0, _p)
os.environ.setdefault("PHONE_ID", "main")

import portable  # noqa: E402
import prconfig  # noqa: E402


def _cfg_path(key):
    v = prconfig.path(key)
    return Path(v).expanduser() if v else None


UNDERSTAND = _cfg_path("paths.understand_root") or Path("/nonexistent-understand-root")
_VAULT = _cfg_path("paths.vault")
PAGES = (_VAULT / "wiki" / "reflections" / "个人记录") if _VAULT else None
OUT = _cfg_path("comic.out_dir") or Path("/nonexistent-comic-out")       # 缺省 <data_root>/个人记录/连环画（prconfig 推出来）
REC = OUT / "_记录"
DP_HOME = Path(os.path.expanduser(str(prconfig.get("comic.dp_home", "") or os.environ.get("DAILY_PILOT_HOME") or "~/.daily-pilot")))
DP_APP = Path(os.path.expanduser(str(prconfig.get("comic.dp_app", "") or ENGINE.parent)))
PROMPT = HERE / "prompt.md"
REVIEW_PROMPT = HERE / "review_prompt.md"   # 第二遍：对着日页逐项核对、改正（12-06 起，复核员查出的那几类毛病光靠第一遍的规矩管不住）
MODEL = str(prconfig.get("comic.model", "sonnet") or "sonnet")
EFFORT = str(prconfig.get("comic.effort", "high") or "high")
SYSTEM = "你是 Daily Pilot 的连环画作者：把一个人已经整理好的一天，讲成他本人爱看的一篇图文故事。只写材料里有的事。只输出要求的 JSON。"
PAGE_MAX = 60000        # 日页给模型的字数上限
CATCH_UP_DAYS = 3       # 定时任务除了昨天，再往前看几天有没有漏画的
LAST_SLOT_HOUR = 14     # 这个钟点及以后的那次定时还失败，就告警
QUIET_BEFORE = 8        # 这个钟点之前送手机不弹通知
TITLE_MAX, CAPTION_MAX, LINE_MAX = 30, 150, 160   # 超过就让模型重写（不截断：截出来是半句话）
WEEKDAYS = "一二三四五六日"
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
PAGE_TIME = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
# 号码类：抹掉。日期（2026-12-04、20261204）、时刻、金额（1200000）不在里面。
MASKS = [
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),                 # 身份证号
    re.compile(r"(?<!\d)\d{4}(?:[ \-]\d{4}){2,4}(?!\d)"),     # 四位一组写的卡号
    re.compile(r"(?<!\d)1[3-9]\d(?:[ \-]?\d{4}){2}(?!\d)"),   # 手机号，连着写或分段写
    re.compile(r"(?<!\d)0\d{2,3}-\d{3,4}-?\d{4}(?!\d)"),      # 座机
    re.compile(r"(?<!\d)\d{12,}(?!\d)"),                      # 十二位以上的长号码：卡号、单号
]
CODE_NEAR = re.compile(r"((?:验证码|校验码|动态码|提取码|密码|口令)[^\d\n]{0,8})\d{4,8}")
# 对白的出处：日页里引号中的话，以及紧挨在它前面的「谁：」或「谁说 / 回 / 发来」
QUOTE_RE = re.compile(r"「([^「」\n]{1,200})」")
_NAME = r"[^\s，。；、！？（）()：:「」|｜*#>\-]{1,12}"
SPEAKER_COLON = re.compile(rf"({_NAME})\s*[：:]\s*$")
SPEAKER_VERB = re.compile(rf"({_NAME}?)(?:又|还|就|也|只|便|才|再)?(?:说了句|说|回了句|回了|回复|回|问了句|问|发来|发了|发|答应|答|喊|叫)\s*$")
NOT_SPEAKERS = {"原话", "出处", "备注", "依据", "结果", "待办", "决定", "标题", "内容", "例如", "比如", "写着", "名字", "改名", "叫"}
OWNER_WORDS = ("本人", "本方")
PRONOUNS = ("他", "她", "对方", "那边", "有人")
NOT_NAME_CHARS = re.compile(r"[把给向对在从被让的了和跟与着过将到去来上下里中是有这那]")   # 带这些字的不像一个称呼


def log(msg):
    print(f"{dt.datetime.now():%m-%d %H:%M:%S} {msg}", flush=True)


# ---------------------------------------------------------------- 产品命令
def dp(*args, home=None, timeout=900, passthrough=False):
    """跑钉住的那份产品程序。返回它的 JSON 结果（出错、超时也是一个 {ok: False, error}）；passthrough 时把输出原样给终端，返回退出码。"""
    env = dict(os.environ, DAILY_PILOT_HOME=str(home or DP_HOME), PYTHONPATH=str(DP_APP), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env["PATH"] = prconfig.child_path() + os.pathsep + env.get("PATH", "")      # 和完整档用同一个 adb
    cmd = [sys.executable, "-m", "daily_pilot"]
    if passthrough:
        return subprocess.run(cmd + list(args), cwd=str(DP_APP), env=env).returncode
    try:
        p = subprocess.run(cmd + ["--json", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, cwd=str(DP_APP), env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"产品命令 {' '.join(args[:2])} 跑了 {timeout} 秒没结束"}
    except OSError as e:
        return {"ok": False, "error": f"产品命令起不来：{e}"}
    try:
        obj = json.loads(p.stdout)
        return obj if isinstance(obj, dict) else {"ok": False, "error": "产品命令的结果不是一个对象"}
    except ValueError:
        return {"ok": False, "error": ((p.stderr or "") + (p.stdout or ""))[-500:] or f"退出码 {p.returncode}"}


def rules_text():
    """产品自己写的「怎么把一天写成连环画」。跟着钉住的那份产品走，产品改了写法这里自动跟上。"""
    f = DP_APP / "skills" / "daily-pilot-record" / "SKILL.md"
    text = f.read_text(encoding="utf-8")
    m = re.search(r"^### 第 2\.5 步[^\n]*\n(.*?)^### 第 3 步", text, re.S | re.M)
    if not m:
        raise RuntimeError(f"产品说明里找不到「第 2.5 步」那一节：{f}")
    return m.group(1).strip()


# ---------------------------------------------------------------- 材料
def source(day):
    """这一天画连环画用的材料：知识库日页（有就用），没有就用整理的成稿。都没有返回 None。"""
    for f in ((PAGES / f"{day} 个人记录.md") if PAGES else None, UNDERSTAND / day / "05_成稿.md"):
        if f is not None and f.is_file():
            return f
    return None


def page_text(day):
    """材料正文：去掉开头的属性块、文末的「原文」一节（只是文件位置）、注释；[[页面|称呼]] 换成称呼。"""
    text = source(day).read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            text = text[end + 4:]
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"^> 由.*?自动生成[^\n]*\n", "", text, flags=re.M)
    cut = text.find("\n## 原文")
    if cut > 0:
        text = text[:cut]
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > PAGE_MAX:      # 太长：先去掉最不要紧的两节，再不行就截尾
        for head in ("## 杂项", "## 折叠的细节"):
            m = re.search(rf"^{re.escape(head)}[^\n]*\n.*?(?=^## |\Z)", text, re.S | re.M)
            if m and len(text) > PAGE_MAX:
                text = text[:m.start()] + text[m.end():]
        text = text[:PAGE_MAX]
    return text


def published(day):
    return source(day) is not None and (UNDERSTAND / day / "07_published_night.json").is_file()


def recent_days(out_root, day, n=3):
    rows = []
    data = Path(out_root) / "story" / "data"
    for f in sorted(data.glob("????-??-??.json")) if data.is_dir() else []:
        if f.stem >= day:
            continue
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append(f"- {f.stem}：《{s.get('title', '')}》，样式 {s.get('theme') or '自动'}")
    return "\n".join(rows[-n:]) or "（还没有画过）"


def said_text(day="", days=30, limit=20):
    """他看连环画时在手机上「说一句」说的（scripts/phone_todos.py 取走后记在 answers.jsonl，页面是 /连环画/…）：最近 days 天、最多 limit 句。
    只带没说哪一天的（以后怎么画）和说的就是正在画的这一天的；说别的哪一天画错了的，是那一天的事，整理会改，不带进每天的画。"""
    try:
        from tl import status as TS
        cut = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        rows = []
        with open(TS.answers_path(), encoding="utf-8") as f:
            for ln in f:
                try:
                    a = json.loads(ln)
                except ValueError:
                    continue
                path = str(((a.get("page") or {}) if isinstance(a.get("page"), dict) else {}).get("path") or "")
                if a.get("via") == "phone" and path.startswith("/连环画/") and str(a.get("time") or "")[:10] >= cut:
                    said_day = (a.get("page") or {}).get("day") or ""
                    if said_day and said_day != day:
                        continue
                    about = f"说 {said_day} 那一篇" if said_day else "说连环画"
                    rows.append(f"- {str(a.get('time') or '')[5:16]} {about}：{' '.join(str(a.get('text') or '').split())[:300]}")
        return "\n".join(rows[-limit:]) or "（没有）"
    except Exception:  # noqa: BLE001
        return "（没有）"


def build_prompt(day, page, scenes, themes, taste, recent):
    d = dt.date.fromisoformat(day)
    nxt = d + dt.timedelta(days=1)
    taste_names = {"cute": "cute 可爱手绘", "clean": "clean 简洁成熟", "scifi": "scifi 科幻炫酷", "pixel": "pixel 像素小镇"}
    mine = [t for t in themes if taste in ("", "auto") or t.get("taste") == taste] or themes
    todo_mine, todo_waiting, unsure = page_hints(page)
    bullets = lambda xs: "\n".join(f"- {x}" for x in xs) or "（没有）"
    fills = {
        "TODO_MINE": bullets(todo_mine),
        "TODO_WAITING": bullets(todo_waiting),
        "UNSURE": bullets(unsure),
        "RULES": rules_text(),
        "SCENES": "\n".join(f"- `{s['key']}`　{s.get('label', '')}：{s.get('desc', '')}" for s in scenes),
        "TASTE": taste_names.get(taste, "没有特别指定，按内容挑"),
        "THEMES": "\n".join(f"- `{t['id']}`　{t.get('name', '')}：{t.get('suits', '')}" for t in mine),
        "RECENT": recent,
        "SAID": said_text(day),
        "DATE": day,
        "WEEKDAY": f"星期{WEEKDAYS[d.weekday()]}",
        "NEXT_DAY": f"{nxt.month} 月 {nxt.day} 日，星期{WEEKDAYS[nxt.weekday()]}",
        "PAGE": page,
    }
    text = PROMPT.read_text(encoding="utf-8")
    for k, v in fills.items():
        text = text.replace("{{" + k + "}}", v)
    return text


# ---------------------------------------------------------------- 核对
def parse_json(text):
    s = (text or "").strip()
    s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("回答里没有 JSON 对象")
    obj = json.loads(s[a:b + 1])
    if not isinstance(obj, dict):
        raise ValueError("回答不是一个 JSON 对象")
    return obj


def _norm(s):
    """比对原话用：去掉空白、引号和句末标点，别的一个字不动。"""
    return re.sub(r"[\s\"'“”‘’「」『』]", "", str(s or "")).rstrip("。！？!?，,；;…")


def mask(text):
    for rx in MASKS:
        text = rx.sub("（号码略）", text)
    return CODE_NEAR.sub(lambda m: m.group(1) + "（略）", text)


def _s(v):
    return mask(re.sub(r"\s+", " ", str(v or "")).strip())


def _strs(v, limit):
    out = []
    for x in v if isinstance(v, list) else []:
        t = _s(x.get("text") if isinstance(x, dict) else x)
        if t and t not in out:
            out.append(t)
    return out[:limit]


def page_quotes(page):
    """日页里每一句引号中的话，连同紧挨在前面写的说话人：[(话, 说话人)]。
    说话人："你" = 本人；一个称呼 = 日页写的那个人；"?" = 只写了他、她、对方；"" = 没写，或看不出来（比如「原话：」后面的）。"""
    out = []
    for m in QUOTE_RE.finditer(page):
        before = page[max(0, m.start() - 24):m.start()]
        who = ""
        colon, verb = SPEAKER_COLON.search(before), SPEAKER_VERB.search(before)
        token = (colon or verb).group(1) if (colon or verb) else ""
        if token and token not in NOT_SPEAKERS:
            if any(w in token for w in OWNER_WORDS) or token in ("我", "你"):
                who = "你"
            elif token in PRONOUNS:
                who = "?"
            elif colon or (len(token) <= 4 and not NOT_NAME_CHARS.search(token)):
                who = token          # 「老陈：」一定是说话人；「小周发来」这种只在前面是个像称呼的短词时才算
        if not who and _item_says_owner(page, m.start()):
            who = "你"
        out.append((m.group(1), who))
    return out


OWNER_ACT = re.compile(r"本人(?:\s*\d{1,2}:\d{2}(?::\d{2})?)?\s*(?:又|还|就|也|再|当面|在群里|微信)?"
                       r"(?:说|回|答|问|发|定|让|要求|同意|答应|安排|决定|交代|提出|拍板|确认|表示|叮嘱|叫|喊|告诉|讲)")


def _item_says_owner(page, pos):
    """引号前面没写是谁说的（多是「原话：」那一行）：往上找它所属的那一条事项，那一条写着本人说、定、安排、同意……就算本人说的。
    12-06：只看引号前面会把这类本人的原话全当成「看不出是谁」删掉（52 天里删了约 85 句）。"""
    lines = page[:pos].split("\n")
    here = lines[-1]
    indent = len(here) - len(here.lstrip())
    block = [here]
    for line in reversed(lines[:-1]):
        if not line.strip():
            break
        block.append(line)
        ind = len(line) - len(line.lstrip())
        if ind < indent and line.lstrip()[:1] in "-*0123456789":
            break                       # 到了它所属的那一条
        if len(block) >= 6:
            break
    text = "\n".join(block)
    if re.search(r"\[等对方\]|对方说|他说|她说", text):
        return False
    # 日页的「决定」「待办 / 承诺 / 等本人」记的就是本人定的、本人答应的事，下面的「原话」多是本人说的那句
    if OWNER_ACT.search(text) or re.search(r"\*\*(?:决定|待办)\*\*", text):
        return True
    # 「折叠的细节」里一条条的「〔主题〕**定下的事**」：也是本人定的
    if re.search(r"^\s*-\s*〔[^〕]*〕\s*\*\*", text, re.M):
        return True
    # 没写主语、本人对谁说的：「10:45 微信告诉小周「我过来了」」「回小周「5分钟」」
    clause = re.split(r"[，。；;,\n]", page[:pos])[-1]
    clause = re.sub(r"^[-*\s]*(?:\d{1,2}:\d{2}(?::\d{2})?)?\s*", "", clause)
    return bool(re.fullmatch(r"(?:微信|当面|电话里|电话|在群里|群里|语音)?\s*(?:告诉|回复|回|问|跟|对|叮嘱|交代|让)[^\s「」]{1,8}?(?:说|讲)?\s*", clause))


TODO_ITEM = re.compile(r"^\s*\d+\.\s*(?:〔[^〕]*〕)?\s*\[([^\]]+)\]\s*(.+)$")
HEDGE = re.compile(r"大概|（约|约\s*\d|估计|推断|没听清|多半|可能是|似乎|好像是|不确定")


def page_hints(page):
    """从日页里挑两样交给模型，也给脚本核对用（12-06 复核：模型会把在等别人的事写成待办、会丢掉「大概」）。
    返回 (他本人要做的, 在等别人的, 带不确定说法的句子)。他本人要做的 =「## 要你做」一节里没标 [等对方] 的；
    在等别人的 = 日页里所有标 [等对方] 的（「要你做」里也混着这种）。"""
    mine, waiting = [], []
    m = re.search(r"^## 要你做[^\n]*\n(.*?)(?=^## |\Z)", page, re.S | re.M)
    for line in (m.group(1) if m else "").splitlines():
        hit = TODO_ITEM.match(line)
        if not hit:
            continue
        text = re.sub(r"\*\*", "", hit.group(2)).strip()
        if "等对方" not in hit.group(1):
            mine.append(text)
    for line in page.splitlines():     # 在等别人的：「要你做」之外，「待办和提醒」等处标 [等对方] 的也算
        if "[等对方]" in line:
            text = re.sub(r"\*\*|^\s*(?:[-*]\s+|\d+\.\s+)|〔[^〕]*〕|\[等对方\]|折叠原因：.*$", "", line).strip()
            text = re.sub(r"^(?:待办|提醒)\s*[：:]\s*", "", text)
            if text and text not in waiting:
                waiting.append(text)
    unsure = []
    for line in page.splitlines():
        line = re.sub(r"\*\*|^\s*(?:[-*]\s+|\d+\.\s+)", "", line).strip()
        if not line or line.startswith("#") or not HEDGE.search(line):
            continue
        line = line if len(line) <= 160 else line[:160] + "（后略）"
        if line not in unsure:
            unsure.append(line)
    return mine, waiting, unsure[:40]


def _common(a, b):
    """两句话最长的一段相同文字有几个字。"""
    a, b = _norm(a), _norm(b)
    best, prev = 0, [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def check_say(say, who, quotes):
    """对白能不能用。返回 (能用吗, 不能用的原因)。
    - 话：必须是日页某一句引号中的话（整句；或其中连续的一段，至少六个字）。
    - 人：算在本人头上的，日页得写着是本人说的；算在别人头上的，日页得写着是他说的。"""
    n = _norm(say)
    if not n or not who:
        return False, "没写是谁说的"
    hits = [(q, w) for q, w in quotes if _norm(q) == n or (len(n) >= 6 and n in _norm(q))]
    if not hits:
        return False, "不是日页里引号中的话"
    labels = {w for _, w in hits}
    if who == "你":
        ok = "你" in labels     # 12-06 复核：日页没写清是谁说的（「原话：」后面的），算在本人头上也可能错，一律不放
    else:
        ok = any(w not in ("", "你", "?") and (who in w or w in who) for w in labels) or labels == {"?"}
    return (True, "") if ok else (False, "日页里这句话不是这个人说的，或看不出是谁说的")


def clean(obj, day, page, scene_keys, theme_ids):
    """把模型的回答收拾成交给产品的内容。返回 (内容, 改动说明)；缺了要紧的东西、写得太长抛 ValueError（会让模型重写一次）。"""
    notes = []
    story = obj.get("story") if isinstance(obj.get("story"), dict) else {}
    title = _s(story.get("title"))
    if not title:
        raise ValueError("story.title 是空的")
    if len(title) > TITLE_MAX:
        raise ValueError(f"标题有 {len(title)} 个字，太长了，最多 {TITLE_MAX} 个字")
    quotes = page_quotes(page)
    times = {f"{int(h):02d}:{m}" for h, m in PAGE_TIME.findall(page)}
    panels = []
    for p in story.get("panels") if isinstance(story.get("panels"), list) else []:
        if not isinstance(p, dict):
            continue
        cap = _s(p.get("caption"))
        if not cap:
            continue
        n = len(panels) + 1
        if len(cap) > CAPTION_MAX:
            raise ValueError(f"第 {n} 格的旁白有 {len(cap)} 个字，太长了，一格尽量不超过 60 个字")
        row = {"caption": cap}
        t = _s(p.get("time"))
        if TIME_RE.match(t) and t.zfill(5) in times:
            row["time"] = t.zfill(5)
        elif t:
            notes.append(f"第 {n} 格的时刻「{t}」日页里没有，去掉了")
        sc = _s(p.get("scene"))
        if sc in scene_keys:
            row["scene"] = sc
        elif sc:
            notes.append(f"第 {n} 格的画面「{sc}」产品里没有，改成自动配图")
        say, who = _s(p.get("say")), _s(p.get("who"))
        if say:
            ok, why = check_say(say, who, quotes)
            if ok:
                row["say"], row["who"] = say, who
            else:
                notes.append(f"第 {n} 格的对白去掉了（{why}）：{who or '？'}「{say[:30]}」")
        panels.append(row)
    if not panels:
        raise ValueError("story.panels 里没有一格能用")
    out_story = {"title": title, "panels": panels}     # 超过产品上限的格子由产品自己均匀取，不在这里砍尾巴
    for k in ("mood", "highlight", "closing"):
        v = _s(story.get(k))
        if len(v) > (12 if k == "mood" else LINE_MAX):
            raise ValueError(f"story.{k} 太长了（{len(v)} 个字）")
        if v:
            out_story[k] = v
    th = _s(story.get("theme"))
    if th in theme_ids:
        out_story["theme"] = th
    elif th:
        notes.append(f"样式「{th}」不在可选的里面，改成自动挑")
    people = []
    for p in obj.get("people") if isinstance(obj.get("people"), list) else []:
        name = _s(re.sub(r"[（(][^）)]*[）)]", "", str((p.get("name") if isinstance(p, dict) else p) or "")))   # 「王俊（大概）」按「王俊」算
        if not name or any(x["name"] == name for x in people):
            continue
        if name not in page:
            notes.append(f"人物「{name}」日页里没有这个称呼，去掉了")
            continue
        people.append({"name": name, "note": _s(p.get("note")) if isinstance(p, dict) else ""})
    mine, waiting, _ = page_hints(page)
    todos = []
    for t in _strs(obj.get("todos"), 5):
        w = max((_common(t, x) for x in waiting), default=0)
        if w >= 6 and w > max((_common(t, x) for x in mine), default=0):
            notes.append(f"待办「{t[:30]}」是在等别人的事，去掉了")
            continue
        todos.append(t)
    payload = {
        "date": day,
        "summary": _s(obj.get("summary")),
        "decisions": _strs(obj.get("decisions"), 6),
        "todos": todos,
        "done_todos": _strs(obj.get("done_todos"), 5),
        "people": people[:8],
        "story": out_story,
    }
    return payload, notes


# ---------------------------------------------------------------- 画一天
def review_draft(day, page, draft_text, usage):
    """第二遍：让模型对着日页把第一遍的稿子逐项核一遍、改正。返回改好的回答文字；没答成就返回 None（用第一遍的）。"""
    import llm  # noqa: E402

    d = dt.date.fromisoformat(day)
    mine, waiting, _ = page_hints(page)
    bullets = lambda xs: "\n".join(f"- {x}" for x in xs) or "（没有）"
    fills = {"TODO_MINE": bullets(mine), "TODO_WAITING": bullets(waiting), "DRAFT": draft_text.strip(),
             "DATE": day, "WEEKDAY": f"星期{WEEKDAYS[d.weekday()]}", "PAGE": page}
    text = REVIEW_PROMPT.read_text(encoding="utf-8")
    for k, v in fills.items():
        text = text.replace("{{" + k + "}}", v)
    r = llm.ask(text, "你是认真的核对员：只按日页改，不添新内容。只输出 JSON。", model=MODEL, timeout=600, retries=1, effort=EFFORT)
    usage["tries"] += 1
    usage["cost"] += float(r.get("cost") or 0)
    usage["secs"] += float(r.get("secs") or 0)
    return (r.get("text") or None) if r.get("ok") else None


def write_story(day, scenes, themes, taste, out_root, reuse=False):
    """调模型写出这一天的内容并核对。返回 (内容, 说明, 模型用量, 模型的原始回答)。
    reuse：不调模型，拿上次留下的回答（_记录/<日>.model.txt）重新核对。"""
    page = page_text(day)
    scene_keys = {s["key"] for s in scenes}
    theme_ids = {t["id"] for t in themes if taste in ("", "auto") or t.get("taste") == taste} or {t["id"] for t in themes}
    usage = {"cost": 0.0, "secs": 0.0, "tries": 0}
    if reuse:
        raw = (REC / f"{day}.model.txt").read_text(encoding="utf-8")
        payload, notes = clean(parse_json(raw), day, page, scene_keys, theme_ids)
        return payload, notes, usage, raw

    import llm  # noqa: E402  scripts/wechat_line/llm.py

    prompt = build_prompt(day, page, scenes, themes, taste, recent_days(out_root, day))
    err = ""
    for _ in range(2):
        ask = prompt if not err else prompt + f"\n\n# 上一次的回答不能用\n\n原因：{err}。请重新输出完整的 JSON。"
        r = llm.ask(ask, SYSTEM, model=MODEL, timeout=600, retries=1, effort=EFFORT)
        usage["tries"] += 1
        usage["cost"] += float(r.get("cost") or 0)
        usage["secs"] += float(r.get("secs") or 0)
        if not r.get("ok"):
            err = f"模型没答成：{r.get('error')}"
            continue
        raw = r.get("text") or ""
        try:
            payload, notes = clean(parse_json(raw), day, page, scene_keys, theme_ids)
        except ValueError as e:
            err = str(e)
            continue
        try:                      # 第二遍核对改正；改出来的不能用就留第一遍的
            fixed = review_draft(day, page, raw, usage)
            if fixed:
                payload2, notes2 = clean(parse_json(fixed), day, page, scene_keys, theme_ids)
                usage["first_draft"] = raw          # 第一遍的回答，_draw 另存一份（试画时存在临时目录）
                return payload2, notes2, usage, fixed
        except Exception as e:  # noqa: BLE001
            notes.append(f"第二遍核对没用上（{type(e).__name__}: {str(e)[:80]}），用的是第一遍")
        return payload, notes, usage, raw
    raise RuntimeError(err or "模型没有给出能用的内容")


def load_done(day):
    try:
        d = json.loads((REC / f"{day}.done.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("title") else None
    except (OSError, ValueError):
        return None      # 没有，或者记号坏了：当没画过


def draw(day, force=False, dry=False, reuse=False):
    """画一天。返回 {ok, code?, title, theme, panels, story_html, notes, cost, secs, skipped?, redraw?}。不抛异常。"""
    try:
        return _draw(day, force, dry, reuse)
    except Exception as e:  # noqa: BLE001  一天出错不连累别的天
        return {"ok": False, "code": "error", "error": f"{type(e).__name__}: {e}"[:500]}


def _draw(day, force, dry, reuse):
    if not published(day):
        return {"ok": False, "code": "not_published", "error": f"{day} 的整天那轮还没发布（或没有日页）"}
    before = load_done(day)
    if before and not force and not dry:
        return {"ok": True, "skipped": True, **before}

    home, out_root, tmp = DP_HOME, OUT, None
    themes_res = dp("story", "themes")
    scenes_res = dp("story", "scenes")
    if not themes_res.get("ok") or not scenes_res.get("ok"):
        return {"ok": False, "code": "product", "error": f"产品命令不能用：{themes_res.get('error') or scenes_res.get('error')}"}
    taste = str(themes_res.get("taste") or "auto")
    if dry:      # 试画：另起一份设置，画到临时目录
        tmp = Path(tempfile.mkdtemp(prefix="daily-comic-dry-"))
        home, out_root = tmp / "home", tmp / "out"
        home.mkdir()
        res = dp("setup", "set", f"paths.output_dir={out_root}", f"paths.data_dir={out_root / '_data'}",
                 f"story.taste={taste}", "story.phone_sync=false", home=home)
        if not res.get("ok"):
            return {"ok": False, "code": "product", "error": f"试画的设置没写成：{res.get('error')}"}

    try:
        payload, notes, usage, raw = write_story(day, scenes_res["scenes"], themes_res["themes"], taste, OUT, reuse=reuse)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": "write", "error": f"{type(e).__name__}: {e}"}

    rec = (tmp / "记录") if dry else REC
    rec.mkdir(parents=True, exist_ok=True)
    payload_file = rec / f"{day}.payload.json"
    payload_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (rec / f"{day}.model.txt").write_text(raw, encoding="utf-8")
    if usage.get("first_draft"):
        (rec / f"{day}.model1.txt").write_text(usage.pop("first_draft"), encoding="utf-8")

    res = dp("story", "render", "--input", str(payload_file), home=home)
    html = res.get("story_html") or ""
    if not res.get("ok") or not html:
        return {"ok": False, "code": "render", "error": f"没画出来：{res.get('error') or res}"[:600]}
    if res.get("theme_errors"):       # 个别样式画坏了不拦这一天：默认的那一页已经画出来了
        notes.append(f"有样式没画出来：{str(res.get('theme_errors'))[:200]}")

    info = {
        "date": day, "title": payload["story"]["title"], "theme": res.get("theme") or payload["story"].get("theme", ""),
        "panels": len(payload["story"]["panels"]), "story_html": html, "notes": notes,
        "cost": round(usage["cost"], 4), "secs": round(usage["secs"], 1), "tries": usage["tries"], "model": MODEL,
        "week_complete": bool(res.get("week_complete")), "month_complete": bool(res.get("month_complete")),
        "drawn_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    if dry:
        info["dry_run_dir"] = str(tmp)
    else:
        (REC / f"{day}.done.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "redraw": bool(before), **info}


# ---------------------------------------------------------------- 送手机
def push(quiet=False):
    quiet = quiet or dt.datetime.now().hour < QUIET_BEFORE
    res = dp("story", "push", *(["--quiet"] if quiet else []))
    state = {"at": dt.datetime.now().isoformat(timespec="seconds"), "ok": bool(res.get("ok")), "transport": res.get("transport", ""),
             "latest": res.get("latest", ""), "sent": res.get("sent"), "notified": bool(res.get("notified")),
             "error": "" if res.get("ok") else str(res.get("error") or res.get("hint") or "")[:300]}
    try:
        REC.mkdir(parents=True, exist_ok=True)
        (REC / "push.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        log(f"送手机的结果没记下来：{e}")
    if res.get("ok"):
        log(f"送到手机：{res.get('transport')}，这次送了 {res.get('sent')} 个文件，最新一篇 {res.get('latest')}，"
            + ("手机上弹了通知" if res.get("notified") else "没弹通知"))
    else:
        log(f"这次没送到手机（页面已经画好，下次再送）：{state['error']}")
    return state


def push_pending():
    try:
        return not json.loads((REC / "push.json").read_text(encoding="utf-8")).get("ok")
    except (OSError, ValueError):
        return False


# ---------------------------------------------------------------- 入口
def report(day, r):
    if r.get("skipped"):
        log(f"{day} 画过了：《{r.get('title')}》")
    elif r.get("ok"):
        log(f"{day} 画好了：《{r['title']}》{r['panels']} 格，样式 {r['theme'] or '自动'}，模型 {r['secs']} 秒 {r['cost']} 美元"
            + (f"；试画的页面 {r['story_html']}" if r.get("dry_run_dir") else ""))
        for n in r.get("notes") or []:
            log(f"    核对改动：{n}")
    else:
        log(f"{day} 没画成（{r.get('code')}）：{r.get('error')}")


def run_days(days, force=False, dry=False, do_push=True, quiet=False, reuse=False):
    new = redrawn = failed = 0
    for day in days:
        r = draw(day, force=force or reuse, dry=dry, reuse=reuse)
        report(day, r)
        if not r.get("ok"):
            failed += 1
        elif not r.get("skipped"):
            redrawn += 1 if r.get("redraw") else 0
            new += 0 if r.get("redraw") else 1
    if (new or redrawn) and do_push and not dry:
        push(quiet=quiet or not new)      # 只是重画了画过的日子：不再弹一次通知
    return 1 if failed else 0


def alert(text, key):
    try:
        import notifier  # noqa: E402  scripts/notifier.py

        _, note = notifier.alert(f"【每日连环画】{text}。日志：daily-pilot full status 里 comic 那一行；让你的 AI 照 engine/scripts/comic/run.py 开头的说明看一下。", key)
        log(note)
    except Exception as e:  # noqa: BLE001
        log(f"告警也没发出去：{e}")


def scheduled():
    today = dt.date.today()
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    last_slot = dt.datetime.now().hour >= LAST_SLOT_HOUR
    failures = []
    try:
        if not UNDERSTAND.is_dir():
            failures.append(f"整理结果的目录不在（{UNDERSTAND}；数据盘没挂上？）")
        elif not OUT.is_dir() or not (DP_HOME / "config.json").is_file():
            # 没设置过 = 没打算用（完整档缺省排了这个任务）：只记日志不告警，免得天天提醒一件没要的事
            log("连环画还没设置过（要用就在完整档目录跑 python3 scripts/comic/run.py setup；不要就把 schedule.comic.times 设成 []），这次不画")
        else:
            new = 0
            for k in range(CATCH_UP_DAYS + 1, 0, -1):          # 从早到晚：前三天里漏的，再是昨天
                day = (today - dt.timedelta(days=k)).isoformat()
                if not published(day):
                    if day == yesterday:
                        log(f"{day} 的整天那轮还没发布，这次不画，下一次定时再看")
                    continue
                r = draw(day)
                if not r.get("skipped"):
                    report(day, r)
                if r.get("ok") and not r.get("skipped"):
                    new += 1
                elif not r.get("ok"):
                    failures.append(f"{day} 没画成：{r.get('error')}")
            if new or push_pending():
                if not push().get("ok") and last_slot:
                    failures.append("画好了但没送到手机（手机连不上）")
            if not new and not failures:
                log("没有要画的")
    except Exception as e:  # noqa: BLE001
        failures.append(f"任务自己出错了：{type(e).__name__}: {e}")
    for f in failures:
        log(f"问题：{f}")
    if failures and last_slot:
        alert("今天有问题：" + "；".join(failures)[:500], f"daily-comic-fail-{yesterday}")
    return 1 if failures else 0


def setup(taste):
    if not (DP_APP / "daily_pilot" / "__init__.py").is_file():
        log(f"画图用的产品程序不在 {DP_APP}（配置 comic.dp_app）。不配就用完整档所在的这份 Daily Pilot。")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    REC.mkdir(parents=True, exist_ok=True)
    DP_HOME.mkdir(parents=True, exist_ok=True)
    os.chmod(DP_HOME, 0o700)
    pairs = [f"paths.output_dir={OUT}", f"paths.data_dir={OUT / '_data'}", "story.phone_sync=false"]   # 送手机只由本脚本做（这样才弹通知）
    if not (DP_HOME / "config.json").is_file() or taste:
        pairs.append(f"story.taste={taste or 'scifi'}")
    res = dp("setup", "set", *pairs)
    log(f"产品设置：{'写好了' if res.get('ok') else res.get('error')}（页面放 {OUT / 'story'}）")
    if not res.get("ok"):
        return 1
    # 登记手机：桥接口令从手机 App 的配置里读（走 adb），不打印
    serial = os.environ.get("DAILY_PILOT_SERIAL", "")
    if not serial:
        try:
            import phonelab  # noqa: E402

            serial = phonelab.resolve_device()
        except Exception as e:  # noqa: BLE001
            log(f"找不到手机现在连在哪（{e}）。手机连上以后再跑一次 setup；这之前画好的页面只在电脑上。")
            return 1
    code = (
        "import json, os, sys\n"
        "from daily_pilot.phone.companion import ctl_call\n"
        "from daily_pilot.phone.bridge import resolve_bridge\n"
        "from daily_pilot.config import upsert_device, devices_path\n"
        "serial = sys.argv[1]\n"
        "r = ctl_call('get_config', serial=serial, allow_bridge_fallback=False)\n"
        "data = r.get('data') if isinstance(r.get('data'), dict) else r\n"
        "cfg = data.get('config') if isinstance(data.get('config'), dict) else {}\n"
        "tok = str(cfg.get('bridge_token') or '')\n"
        "if len(tok) < 16:\n"
        "    print(json.dumps({'ok': False, 'error': '手机 App 的配置里没有桥接口令：' + str(r.get('error') or '')[:200]}, ensure_ascii=False)); sys.exit(0)\n"
        "info = {'bridge_token': tok, 'bridge_port': int(cfg.get('bridge_port') or 18765)}\n"
        "ip = serial.split(':')[0] if ':' in serial else ''\n"
        "if ip.startswith('100.'): info['tailscale_ip'] = ip\n"      # 只写这次看得出来的地址，别的保持原样：用数据线重跑不会把无线地址冲掉
        "elif ip: info['lan_ip'] = ip\n"
        "else: info['serial'] = info['usb_serial'] = serial\n"
        "upsert_device('main', info, make_default=True)\n"
        "os.chmod(devices_path(), 0o600)\n"
        "ep = resolve_bridge(timeout=6.0, allow_arp_scan=False, use_cache=False)\n"
        "print(json.dumps({'ok': True, 'bridge': bool(ep.get('ok')), 'via': ep.get('kind', ''), 'error': ep.get('error', '')}, ensure_ascii=False))\n"
    )
    env = dict(os.environ, DAILY_PILOT_HOME=str(DP_HOME), PYTHONPATH=str(DP_APP), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env["PATH"] = prconfig.child_path() + os.pathsep + env.get("PATH", "")
    p = subprocess.run([sys.executable, "-c", code, serial], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=str(DP_APP), env=env)
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        r = {"ok": False, "error": ((p.stderr or "") + (p.stdout or ""))[-300:]}
    if not r.get("ok"):
        log(f"手机没登记上：{r.get('error')}")
        return 1
    log("手机登记好了：" + (f"无线桥接通（走 {r.get('via')}）" if r.get("bridge") else f"无线桥接这会儿不通（{r.get('error')}），送的时候会改走 adb"))
    return 0


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["dp"]:               # 用本人的连环画跑任意产品命令
        rc = dp(*argv[1:], passthrough=True)
        if rc == 0 and argv[1:2] == ["story"] and argv[2:3] and argv[2] in ("theme", "pack", "rebuild", "render"):
            push(quiet=True)             # 重画过：手机上的也换成新的（不弹通知）
        return rc
    ap = argparse.ArgumentParser(description="每日连环画（完整档；用法见文件开头）")
    ap.add_argument("cmd", nargs="?", default="draw", choices=["draw", "setup", "push"])
    ap.add_argument("--date", action="append", default=[])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--print-prompt", action="store_true")
    ap.add_argument("--scheduled", action="store_true")
    ap.add_argument("--taste", default="")
    args = ap.parse_args(argv)

    if args.cmd == "setup":
        return setup(args.taste)
    if args.scheduled and (args.dry_run or args.date or args.force or args.reuse or args.print_prompt or args.cmd != "draw"):
        log("--scheduled 是给定时任务用的，不能和 --date、--dry-run、--force、--reuse、push 一起用")
        return 2
    if args.cmd == "push" and args.dry_run:
        log("试画不送手机；真要送就去掉 --dry-run")
        return 0
    if not args.scheduled:
        if not UNDERSTAND.is_dir():
            log(f"整理结果的目录不在（{UNDERSTAND}；数据盘没挂上？）")
            return 2
        if not OUT.is_dir() or not (DP_HOME / "config.json").is_file():
            log(f"还没准备好（{OUT} 或 {DP_HOME}/config.json 不在）。先跑：python3 scripts/comic/run.py setup")
            return 2
    days = args.date or [(dt.date.today() - dt.timedelta(days=1)).isoformat()]
    for d in days:
        dt.date.fromisoformat(d)
    if args.print_prompt:
        themes_res, scenes_res = dp("story", "themes"), dp("story", "scenes")
        print(build_prompt(days[0], page_text(days[0]), scenes_res["scenes"], themes_res["themes"], str(themes_res.get("taste") or "auto"), recent_days(OUT, days[0])))
        return 0

    lock = None
    if OUT.is_dir():
        REC.mkdir(parents=True, exist_ok=True)
        lock = open(REC / ".lock", "w")
        try:
            portable.fcntl.flock(lock, portable.fcntl.LOCK_EX | portable.fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            log("另一个每日连环画正在跑，这次不跑")
            return 0
    if args.cmd == "push":
        return 0 if push(quiet=args.quiet).get("ok") else 1
    if args.scheduled:
        return scheduled()
    return run_days(sorted(days), force=args.force, dry=args.dry_run, do_push=not args.no_push, quiet=args.quiet, reuse=args.reuse)


if __name__ == "__main__":
    sys.exit(main())
