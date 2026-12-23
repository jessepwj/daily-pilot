"""ledger：跨天的待办账本（挂着的事）。

存哪（2026-10-20 第 8 步后半起）：配了知识库（paths.vault）、又跑过 skel/migrate_ledger.py 之后，正本是 <知识库>/data/todos/todos.jsonl（格式和为什么搬见 skel/todos.py：一条一行、第一行 _meta、多 who_id / owner_id 两个认人编号；
文本进 git，只由跑整理的那台电脑写）。没配知识库 = 没有正本，一切照旧用旧路径（新用户的缺省）。load() / save() 对外的结构和以前一模一样（who_id / owner_id 读出来时去掉，写进去时按人物名册现算），调用方不用改。
  path()        旧路径 <时间线>/理解/_ledger.json（SKEL_LEDGER 可以换；整套重跑换 SKEL_UNDERSTAND_ROOT 或 SKEL_TL_ROOT 也跟着走）。现在是**镜像**：每次 save 正本之后同步写一份旧格式，
                原因：沙盒（skel/sandbox.py 整个拷时间线目录）、一次性脚本、回滚到旧代码都还认这个路径；加锁（file_lock）和网页标签记录（_feedback/tags.jsonl）也还在这个目录。
                镜像平时只写；读它的三种情况：正本读不出来（坏行、空文件、条数对不上）时临时退回它；它的 updated 比正本新（有人绕过 ledger.py 写了旧路径，比如没重启的旧进程、回滚后又重新启用）时读它，下次 save 把正本补齐；
                save 前看一眼它有没有被绕过（drift）。数据目录不在就跳过。SKEL_TODOS_FILE 单独设着（没同时换理解目录）时，不读不写它：那是在用别的正本，不碰真账本。
  store_path()  load / save 没给路径时真正读写的文件：SKEL_LEDGER > （SKEL_TODOS=off → path()）> SKEL_TODOS_FILE > （理解目录被环境变量换了 → path()，隔离拷贝不碰仓库）> data/todos/todos.jsonl 在就用它 > path()。
                所以**正本文件还没生成（没跑过 skel/migrate_ledger.py）时，一切和以前完全一样**；生成之后自动切过去。SKEL_LEDGER 指到 .json 是旧格式、指到 .jsonl 是新格式（都不写镜像）。

每条：id、text、who、since（日期）、status（open / waiting / done / dropped）、thread（所属那件事的标题）、
可选 close_proposal（待确认关账，skel/close_review.py：{since, source judge|matter|dream|quick, basis 依据, kind plain|money|promise|account|review, verdict done|dropped, nights 出现在「整天」整理里的日期, hist_n 提出时 history 有几笔}，
状态不变、仍是 open / waiting，只是推送里列在「我看已经办完了」一节；关掉、撤回、本人表态后去掉）、可选 remind_on（本人定的提醒日期，到那天才放出来）、owner（"AI" = AI 替本人去办，缺省是本人）、action（AI 代办的做法：kind、to、message、skip_if、when）、
last_reported（"YYYY-MM-DD noon|night"，最近一次放到本人面前的那次；从没报过 = ""）、last_checked（最近一次整理里看过它）、history。

谁读：edit 一步（prompts/edit.md 的「挂着的事」）读这天或之前 open、waiting 的条目；谁写：
- skel/publish.py 正式发布（不是 --dry-run）成功后，按 05b_综合.json 的 ledger 字段更新：new 加进去，progress、done 更新，这次放出（show）的记 last_reported；
  同一天中午报过、凌晨没变化的，edit 会折叠，账本照常更新（last_checked）。--dry-run 不动账本，plan_update 算出「会怎么改」写进 07_publish_dryrun/。
  已经是 done、dropped 的条目，edit 给的 progress、done 只记一笔 history（写明 edit 给了什么），状态和 closed 不动；重开已关闭的条目只走本人明确说的路径（learn_apply 的 waiting、网页标签 web_apply）。
- skel/learn.py 把本人顺带交代的事（tasks）作为 status=open 的新条目加进来（可带 remind_on 提醒日期；owner=AI 的是 AI 替本人去办的事，带 action）；
  反馈里说某件挂着的事办了、不用办了、在等谁、有进展（ledger），按 change 更新条目。
- skel/dispatch.py 到期把 AI 代办交给整理会话办理，办完由那个会话把条目关掉、history 记一笔。
- skel/ledger_gate.py（2026-10-20 加，计划第 13 节）：edit 之后、保存 05b 之前，对「交给 AI」「AI 等本人」「由该会话找本人」「AI 答应要做」这类要新建的条目把关，把决定写在 05b 的
  条目上（gate：action = create / skip / merge / done / promise，加出处 origin）；plan_update 照着建：skip 不建，merge 并进已有的，done 建成已办，promise 记成 AI 欠本人的事，create 建并记出处。
  条目的 origin = {quote 原话（逐字）, at 时刻, where 哪条线, session 哪个会话, by 本人|AI, quote_status, checks}。没有 gate 的 05b（开关关着、旧文件）一切和以前一样。
- skel/ledger_dream.py（2026-11-12 加，开关 ledger_dream）：夜里那轮写回之后，挂着的条目（含交给 AI 办的、提醒日没到的）对一遍建账之后的会话、微信、回复，
  按逐字核过的亲口原话关掉（done / dropped）或记一笔（history 的 mode=dream，带原话指纹 ref；「请你确认」那笔带 confirm）；只改还挂着的，加锁重读再写。
- tl/serve.py（时间线网页服务）：本人在网页上给待办打标签（已办 / 不用做了 / 还在等 / 写一句 / 撤销），当场改账本（web_apply）；
  每次标签也记在 <时间线>/理解/_feedback/tags.jsonl，publish 在写账本前用 reapply_web 补回发布期间标的，不会被覆盖。
"""
import contextlib
import copy
import difflib
import hashlib
import os
import re
import sys
import tempfile
import time

import prconfig
from portable import fcntl  # 跨平台：Windows 上用 msvcrt 实现同样的 flock
from skel import todos
from tl import core

OPEN = ("open", "waiting")
AGENT_DIRECT = ("查资料", "起草", "准备", "提醒", "代办", "语音指令")      # AI 代办里不对外、AI 直接做的几类（skel/agent_todo.py，开关 agent_todo）；对外的是 发消息（旧叫法 微信跟进）。代办 = 本人亲口交给 AI 的事；语音指令 = 录音关键词预扫并经整理裁决的任务
STATUSES = ("open", "waiting", "done", "dropped")
SIM_NEW = 0.75          # 新条目和已有挂着的条目文字这么像，就当同一件事（防止中午报过的事凌晨又被当成新的）
SIM_TODO = 0.55         # 账本条目和 todo 配对的最低相似度（第一轮）
SIM_TODO_LOOSE = 0.3    # 第二轮：剩下没配上的，edit 常把账本条目的文字缩写、改写，放宽到这个
HIDDEN_SIM = 0.6        # 在页面上隐藏的挂着的条目（提醒日没到的、AI 代办的）：文字像到这个程度就当同一件事（比 SIM_NEW 低——这类条目本人和研判都看不见它，
                        # 新的说法认不出就会再建一条；真实账本里不同的事最高 0.52，同一件事 0.64~0.73）
HIDDEN_SIM_ANCHOR = 0.5  # 另有旁证（同一个提醒日，或同一个所属事件 + 同一个人）时放宽到这个
GENERIC_THREADS = ("", "AI 代办", "本人顺带交代", "零散", "T0", "白天快报", "语音指令")      # 这几个「所属事件」是脚本给的统称，同名不说明是同一件事



def default_path():
    """<理解目录>/_ledger.json；理解目录跟着 SKEL_UNDERSTAND_ROOT / TL_ROOT（SKEL_TL_ROOT）走，不设环境变量就是正式的那份。"""
    return os.path.join(core.understand_root(), "_ledger.json")


def path():
    """旧路径那份（现在是镜像，见文件开头）；SKEL_LEDGER 可以直接换。锁、网页标签记录都在它的目录里。"""
    return os.environ.get("SKEL_LEDGER") or default_path()


def _prod_root():
    """理解目录是正式的那份：没被 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT（或 PR__PATHS__ 的同名项）换成整套重跑、沙盒、测试用的隔离拷贝。"""
    return not any(os.environ.get(k) for k in ("SKEL_TL_ROOT", "SKEL_UNDERSTAND_ROOT", "PR__PATHS__TL_ROOT", "PR__PATHS__UNDERSTAND_ROOT"))


def _disk_missing():
    """数据目录现在用不了：目录不存在，或它要求是挂载点（在 /Volumes/ 下的外接硬盘）而没挂上。"""
    try:
        return not os.path.isdir(core.DISK) or (prconfig.need_mount(core.DISK) and not os.path.ismount(core.DISK))
    except Exception:  # noqa: BLE001
        return False


def _mirror_ok():
    """旧路径那份可以当镜像读写吗？不行的情况：SKEL_TODOS_FILE 设了、理解目录却还是正式的那份——那是在用别的正本（测试），读写真账本就串了。"""
    return not ((os.environ.get(todos.ENV_FILE) or "").strip() and _prod_root())


def canonical_active():
    """load / save 现在读写的是仓库正本吗？SKEL_LEDGER 给了、SKEL_TODOS=off：不是；SKEL_TODOS_FILE 给了：是（文件还没有也算，第一次 save 就建它）；
    理解目录被换成隔离拷贝：不是（沙盒、测试不碰仓库）；否则看 data/todos/todos.jsonl 在不在——不在就是还没迁移，一切照旧。"""
    if os.environ.get("SKEL_LEDGER") or not todos.enabled():
        return False
    if (os.environ.get(todos.ENV_FILE) or "").strip():
        return True
    cp = todos.canonical_path()
    return bool(cp) and _prod_root() and os.path.exists(cp)


def store_path():
    """load / save 没给路径时真正读写的文件（见文件开头）。"""
    env = os.environ.get("SKEL_LEDGER")
    if env:
        return env
    return todos.canonical_path() if canonical_active() else path()


def store_desc():
    """给人和模型看的一句：账本在哪、什么格式（selfcheck 的「去哪查」用）。"""
    if todos.is_jsonl(store_path()):
        return "JSONL，第一行是 _meta，其余每行一条：text、who（who_id 是名册编号）、status、history（每天的记录）。Grep 关键词看有没有、办到哪了"
    return "JSON，items[] 每条有 text、who、status、history（每天的记录）。Grep 关键词看有没有、办到哪了"


@contextlib.contextmanager
def file_lock(p=None):
    """账本的读改写锁（网页服务、publish 的最后一步用）。同一线程里不要嵌套。锁文件在旧路径旁边（path() + .lock，正本搬进仓库以后还是它，
    新旧代码同时在跑的那一小段时间也互斥）；旧路径的目录建不了（外接盘没插）就用临时目录里按路径取名的锁。"""
    lp = (p or path()) + ".lock"
    d = os.path.dirname(lp)
    if not os.path.isdir(d) and lp.startswith(core.DISK + os.sep) and _disk_missing():      # 外接盘没插：别在 /Volumes 下建一棵假目录，锁放临时目录
        lp = os.path.join(tempfile.gettempdir(), "skel-ledger-" + hashlib.sha1(lp.encode("utf-8")).hexdigest()[:12] + ".lock")
    else:
        os.makedirs(d, exist_ok=True)                  # 其他错（权限……）照旧抛出，不悄悄换一把别人锁不到的锁
    fd = os.open(lp, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _warn(msg):
    print("⚠ " + msg, file=sys.stderr)


def _read(p):
    """账本文件 → 字典或 None。.jsonl 走新格式；.json 照旧。
    仓库正本读不出来（坏行、合并冲突标记、空文件、条数对不上）：退到旧路径那份镜像并吭声，镜像也没有就抛 TodosError（不当空账本往下走：空账本一保存，真账本就被盖掉了）。
    正本读得出、但旧路径那份的 updated 比它新（有人绕过 ledger.py 写了旧路径）：用新的那份并吭声，下次 save 会把正本补齐。
    显式给的路径、SKEL_LEDGER 的 .jsonl 读不出，和旧 .json 坏了一样当空（吭一声）。"""
    sp = p or store_path()
    if not todos.is_jsonl(sp):
        return core.load_json(sp)
    err = ""
    try:
        d = todos.read_ledger(sp)
    except todos.TodosError as e:
        d, err = None, str(e)
    if p or not canonical_active():
        if err:
            _warn(f"待办账本 {sp} 读不出（{err}），当空账本")
        return d
    mirror = core.load_json(path()) if _mirror_ok() else None
    mirror = mirror if isinstance(mirror, dict) and isinstance(mirror.get("items"), list) else None
    if d is not None:
        if mirror is not None and str(mirror.get("updated") or "") > str(d.get("updated") or ""):
            _warn(f"旧路径 {path()} 的 updated（{mirror.get('updated')}）比仓库正本（{d.get('updated')}）新：有进程绕过 ledger.py 写了旧路径；这次读旧路径那份，下次 save 会把正本补齐")
            return mirror
        return d
    if mirror is not None:                          # 正本读不出 / 还没生成：退到旧路径的镜像
        if err:
            _warn(f"待办账本正本读不出（{err}），暂用旧路径的镜像 {path()}；先修好 {sp}，下次 save 会重写它")
        return mirror
    if err:
        raise todos.TodosError(f"待办账本正本读不出（{err}），旧路径的镜像 {path()} 也读不出")
    return None


def load(p=None):
    d = _read(p)
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        d = {"version": 1, "items": []}
    return d


_WARNED = set()


def drift():
    """旧路径那份比仓库正本新 = 有人绕过 ledger.py 直接写了旧路径（没重启的旧进程、手改）→ 一句说明；没有就是 None。"""
    try:
        sp = todos.canonical_path()
        mirror = core.load_json(path())
        if not canonical_active() or not _mirror_ok() or not isinstance(mirror, dict):
            return None
        mu, cu = str(mirror.get("updated") or ""), str(todos.read_meta(sp).get("updated") or "")
        if mu and cu and mu > cu:
            return f"旧路径 {path()} 的 updated（{mu}）比仓库正本（{cu}）新：有进程绕过 ledger.py 写了旧路径；先 python3 skel/migrate_ledger.py --check 看差异"
    except Exception:  # noqa: BLE001
        pass
    return None


def _strip_derived(ledger):
    if any(isinstance(x, dict) and any(k in x for k in todos.DERIVED) for x in ledger.get("items", [])):
        return dict(ledger, items=[todos.strip_derived(x) if isinstance(x, dict) else x for x in ledger["items"]])
    return ledger


def _write_mirror(ledger, drifted=False):
    """正本写好以后，同步写一份旧格式到旧路径（见文件开头）。外接盘不在（目录不存在）就跳过，写不了只吭声、不影响正本。
    drifted：写正本之前就发现旧路径那份比正本新；覆盖它之前先留一份 .drift-时刻 备份，别让绕过来的改动悄悄没了。"""
    mp = path()
    try:
        if not os.path.isdir(os.path.dirname(mp)):
            return False
        if drifted and os.path.exists(mp):
            bk = mp + ".drift-" + time.strftime("%Y%m%d-%H%M%S")
            with open(mp, "rb") as src, open(bk, "wb") as dst:
                dst.write(src.read())
            _warn(f"旧路径账本比正本新，覆盖前已备份到 {bk}")
        core.save_json(mp, _strip_derived(ledger), indent=1)
        return True
    except OSError as e:
        _warn(f"旧路径镜像没写成（{e}）；正本已写好，不影响读写")
        return False


def save(ledger, p=None):
    ledger["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    own = p is None or os.path.abspath(p) == os.path.abspath(store_path())      # 显式传的路径正好是 store_path()，也按没传算（写正本 + 镜像）
    sp = store_path() if own else p
    if not todos.is_jsonl(sp):
        core.save_json(sp, ledger, indent=1)
        return
    msg = drift() if own else None
    if msg and msg not in _WARNED:
        _WARNED.add(msg)
        _warn(msg)
    info = todos.write_ledger(sp, ledger, writer="ledger.save")
    for iid, fld, kind in info["sensitive"]:
        key = (iid, fld, kind)
        if key not in _WARNED:
            _WARNED.add(key)
            _warn(f"待办账本 {iid} 的 {fld} 里有{kind}样式的内容，已写进仓库正本（进 git）；请改成遮罩后再保存")
    if own and canonical_active() and _mirror_ok():
        _write_mirror(ledger, drifted=bool(msg))


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def sim(a, b):
    """文字相似度：序列相似度和两字组 Dice 系数取大（改写过、一个是另一个的缩写，也能看出是同一件事）。"""
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    if a in b or b in a:
        r = max(0.8, r)
    A, B = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return max(r, 2 * len(A & B) / (len(A) + len(B))) if A and B else r


def stamp(day, mode):
    return f"{day} {mode}"


def days_between(a, b):
    import datetime as dt
    try:
        return (dt.date.fromisoformat(b[:10]) - dt.date.fromisoformat(a[:10])).days
    except ValueError:
        return 0


# ---------------------------------------------------------------- 给 edit 看的「挂着的事」
def open_items(ledger, day):
    """这天或之前开始、还 open / waiting 的条目（同一天中午报过的也要给，凌晨才知道别再报）。
    不给：AI 代办的（owner=AI，由 skel/dispatch.py 到期去办，不是本人的待办）；定了提醒日期（remind_on）还没到的（到那天才放出来）。"""
    return [x for x in ledger.get("items", []) if x.get("status") in OPEN and str(x.get("since", "")) <= day
            and x.get("owner", "本人") != "AI" and str(x.get("remind_on") or "") <= day]


def is_hidden(item, day):
    """挂着、但不会放到本人面前的条目：提醒日没到（open_items 不给 edit），或者交给 AI 办了（owner=AI）。查重时它们和页面上看得见的一样算「已有」。"""
    return item.get("status") in OPEN and str(item.get("since", "")) <= day and (item.get("owner") == "AI" or str(item.get("remind_on") or "") > day)


def find_hidden_dup(items, text, day, remind_on="", who="", thread=""):
    """新建条目之前的查重，补上「还没到提醒日、在页面上隐藏」的挂着的条目（2026-10-21 加）：
    10-20 的 L20261019-14（open，remind_on 10-26，本人和研判在页面上都看不见它）和研判新建的 L20261020-11 是同一件事，
    文字相似 0.73，没到 SIM_NEW（0.75），就重复建了条。这里对隐藏的条目放宽：文字相似 ≥ HIDDEN_SIM 就算；有旁证时 ≥ HIDDEN_SIM_ANCHOR 就算——
    旁证 = 同一个提醒日（remind_on 参数 = 新的这件事要在哪天提醒），或者同一个所属事件（不是脚本给的统称）加同一个人（who，不空）。
    返回最像的隐藏条目或 None。"""
    best, best_sc = None, 0.0
    for x in items:
        if not is_hidden(x, day):
            continue
        sc = sim(text, x.get("text", ""))
        anchor = (bool(remind_on) and str(x.get("remind_on") or "") == str(remind_on)) \
            or (bool(thread) and thread not in GENERIC_THREADS and thread == x.get("thread") and bool(who) and who == x.get("who"))
        if sc >= (HIDDEN_SIM_ANCHOR if anchor else HIDDEN_SIM) and sc > best_sc:
            best, best_sc = x, sc
    return best


def due_today(item, day):
    """定了提醒日期、日期到了、那天之后还没放到本人面前报过。"""
    r = str(item.get("remind_on") or "")
    return bool(r) and r <= day and str(item.get("last_reported") or "")[:10] < r


def recent_closed(ledger, day, days=3):
    """最近几天本人说办了、不用办了的（网页标签、反馈、整理里关掉的）：给 edit 看，材料里又冒出同一件事时别再列成新待办。"""
    return [x for x in ledger.get("items", []) if x.get("status") in ("done", "dropped") and x.get("owner", "本人") != "AI"
            and 0 <= days_between(str(x.get("closed") or x.get("since") or "")[:10], day) <= days]


def closed_text(items):
    if not items:
        return "（没有）"
    return "\n".join(f"- {x['id']}｜{x.get('who', '')}｜{x['text']}｜{'已办' if x['status'] == 'done' else '不用做了'}（{x.get('closed', '')}）"
                     + (f"｜{(x.get('history') or [{}])[-1].get('note', '')}" if (x.get('history') or [{}])[-1].get('note') else "") for x in items)


def scheduled_items(ledger, day):
    """已经安排好、现在不放到本人面前的：AI 代办（还开着的）和提醒日没到的。给 edit 只当背景看，材料里又冒出同一件事时别再列成新待办或「等对方」。"""
    return [x for x in ledger.get("items", []) if x.get("status") in OPEN and str(x.get("since", "")) <= day
            and (x.get("owner") == "AI" or str(x.get("remind_on") or "") > day)]


def scheduled_text(items):
    if not items:
        return "（没有）"
    out = []
    for x in items:
        when = x.get("remind_on") or ""
        if x.get("owner") == "AI" and (x.get("action") or {}).get("kind") in AGENT_DIRECT:        # 不对外的 AI 代办没有日子，AI 马上办
            how = f"AI 在办（{x['action']['kind']}），办好的结果会挂在这条上"
        else:
            how = (f"AI 代办，{when} 由 AI 去办" if x.get("owner") == "AI" else f"本人定了 {when} 那天再提醒他")
        out.append(f"- {x.get('who', '')}｜{x['text']}｜{how}")
    return "\n".join(out)


def due_actions(ledger, day):
    """AI 代办（owner=AI，比如替本人发微信跟进）：还开着、日期到了的。"""
    return [x for x in ledger.get("items", []) if x.get("owner") == "AI" and x.get("status") in OPEN and str(x.get("remind_on") or "") <= day]


def prompt_text(items, day):
    if not items:
        return "（账本里没有挂着的事）"
    out = []
    for x in items:
        age = days_between(x.get("since", day), day)
        lr = x.get("last_reported") or ""
        rep = f"上次放到本人面前：{lr}（{days_between(lr, day)} 天前）" if lr else "还没放到本人面前报过"
        last = (x.get("history") or [{}])[-1]
        out.append(f"- {x['id']}｜{x.get('who', '')}｜{x['text']}｜{x.get('since', '')} 起，已挂 {age} 天｜状态 {x['status']}｜{rep}"
                   + (f"｜今天是本人定的提醒日（{x['remind_on']}），要 show=true 提醒一次" if due_today(x, day) else "")
                   + (f"｜所属：{x['thread']}" if x.get("thread") else "")
                   + (f"｜出处：{origin_line(x['origin'])}" if isinstance(x.get("origin"), dict) and x["origin"].get("quote") else "")
                   + (f"｜最近动静：{last.get('day', '')} {last.get('note', '')}".rstrip() if last.get("note") else ""))
    return "\n".join(out)


def origin_line(o, n=36):
    """条目的出处（origin）→ 一句话：哪条线哪个会话几点说了什么。给 edit 和研判认「是不是同一件事」用，也写进变更说明。"""
    o = o if isinstance(o, dict) else {}
    who = {"AI": "AI 说", "本人": "本人说"}.get(o.get("by") or "", "")
    q = str(o.get("quote") or "")
    return f"{o.get('where', '')}{(' ' + o['session']) if o.get('session') else ''} {o.get('at', '')} {who}「{q if len(q) <= n else q[:n]}」".replace("  ", " ").strip()


# ---------------------------------------------------------------- 更新（正式发布后）和「会怎么改」（试运行）
def _thread_title(edit, tid):
    for t in edit.get("threads") or []:
        if t.get("id") == tid:
            return t.get("title", "")
    return ""


def pair_todos(edit):
    """ledger 条目 → 配对的 todo（先按 ledger_id，再按文字相似）。返回 {ledger 下标: todo 下标}。"""
    todos, used, out = edit.get("todos") or [], set(), {}
    led = edit.get("ledger") or []
    candidates = [(k, t) for k, t in enumerate(todos) if not t.get("matter_key") and not t.get("matter_blocked")]
    entries = [(j, e) for j, e in enumerate(led) if not e.get("matter_blocked")]

    def compatible(e, t):
        target = t.get("matter_link_id")
        return ((not target or target == e.get("ledger_id"))
                and (not t.get("matter_exclude_id") or t["matter_exclude_id"] != e.get("ledger_id"))
                and (not e.get("matter_exclude_id") or e["matter_exclude_id"] != t.get("ledger_id")))

    for j, e in entries:
        lid = e.get("ledger_id")
        if lid:
            for k, t in candidates:
                if k not in used and t.get("ledger_id") == lid and compatible(e, t):
                    out[j], _ = k, used.add(k)
                    break
    for j, e in entries:
        if j in out:
            continue
        best = max(((sim(e.get("text"), t.get("text")), k) for k, t in candidates if k not in used and compatible(e, t)), default=(0, None))
        if best[1] is not None and best[0] >= SIM_TODO:
            out[j] = best[1]
            used.add(best[1])
    same_who = lambda e, t: (e.get("who") or "本人") == (t.get("who") or "本人")
    # 第二轮放宽只在同一个人之间：10-16 凌晨「本人：考虑再买 32G/48G Mac mini」被配给了「赵工：代买的 24G 预计 10-24 发货」（相似度 0.43）
    rest = sorted(((sim(e.get("text"), t.get("text")) + 0.1, j, k)
                   for j, e in entries if j not in out for k, t in candidates if k not in used and compatible(e, t) and same_who(e, t)), reverse=True)
    for sc, j, k in rest:           # 第二轮：放出的优先，一对一，放宽相似度
        if sc >= SIM_TODO_LOOSE and j not in out and k not in used and todos[k].get("show"):
            out[j] = k
            used.add(k)
    return out


def _new_id(items, day):
    ids = {x["id"] for x in items}
    k = 1
    while f"L{day.replace('-', '')}-{k:02d}" in ids:
        k += 1
    return f"L{day.replace('-', '')}-{k:02d}"


def _hist(item, day, mode, change, note, status):
    h = item.setdefault("history", [])
    row = {"day": day, "mode": mode, "change": change, "note": note or "", "status": status}
    if h and h[-1].get("day") == day and h[-1].get("mode") == mode and h[-1].get("change") == change:
        h[-1] = row            # 同一次整理重发（--force）不重复记
    else:
        h.append(row)


KIND_LABEL = {"handoff": "交给 AI", "ai_wait": "等本人", "ai_promise": "AI承诺", "voice_cmd": "语音指令"}      # 条目的 kind 字段：本人交给 AI 的、AI 在等本人的、AI 答应了要做的、录音关键词指令


def _gate_of(*objs):
    """edit 之后 skel/ledger_gate.py 写在 05b 条目上的决定（gate）；没有就是 None，plan_update 照旧。"""
    for o in objs:
        g = (o or {}).get("gate")
        if isinstance(g, dict) and g.get("action") in ("create", "skip", "merge", "done", "promise"):
            return g
    return None


def _origin_note(g):
    o = g.get("origin") or {}
    return ("；出处：" + origin_line(o)) if o.get("quote") else ""


def _apply_gate_new(item, g, day):
    """把 gate 的决定落在刚建的条目上：出处、kind；done 建成已办（证据写进 history），promise 记成 AI 欠本人的事（不是本人的待办）；voice_cmd 设为 owner=AI 待执行。"""
    o = g.get("origin")
    if isinstance(o, dict) and o:
        item["origin"] = copy.deepcopy(o)
    if KIND_LABEL.get(g.get("kind")):
        item["kind"] = KIND_LABEL[g["kind"]]
    act = g.get("action")
    if act == "done":
        item["status"], item["closed"], item["last_reported"] = "done", day, ""
    elif act == "promise":
        o = item.get("origin") or {}
        item["status"], item["last_reported"] = "waiting", ""
        item["who"] = ("AI（" + o["session"] + "）") if o.get("session") else "AI"
        if not item["text"].startswith("AI"):
            item["text"] = "AI 答应：" + item["text"]
    elif g.get("kind") == "voice_cmd" and act == "create":
        o = item.get("origin") or {}
        cid = str(o.get("cmd_id") or "")
        item["owner"] = "AI"
        item["who"] = "AI"
        if cid:
            item["voice_cmd_id"] = cid
        if g.get("owner_decides"):
            item["owner_decides"] = True
        item["action"] = {
            "kind": "语音指令",
            "what": item.get("text", ""),
            "quote": str(o.get("quote") or ""),
            "cmd_id": cid,
            "at": str(o.get("at") or ""),
            "model": "sonnet",
        }
        if not item["text"].startswith("【语音指令】"):
            item["text"] = "【语音指令】" + item["text"]
    h = item.get("history") or []
    if h:
        h[-1]["status"] = item["status"]
        h[-1]["note"] = (str(h[-1].get("note") or "") + (f"；{g['why']}" if act in ("done", "promise") and g.get("why") else "") + _origin_note(g)).lstrip("；")


def matter_text_key(item):
    return hashlib.sha256(norm(item.get("text")).encode()).hexdigest()[:12]


def matter_completion_current(item, proof):
    """本人撤销或改成在等以后，早先证据不能再盖回去。"""
    when = re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", str(proof))
    target = re.search(r" task=([0-9a-f]{12})$", str(proof))
    if target and target.group(1) != matter_text_key(item):
        return False
    manual = [str(row.get("at") or f"{row.get('day', '')} 23:59:59").replace("T", " ")
              for row in item.get("history") or [] if row.get("mode") in ("web", "learn")
              and row.get("change") in ("undo", "reopen", "waiting")]
    return not manual or bool(when and when.group() > max(manual))


def plan_update(ledger, edit, day, mode):
    """按 05b 的 ledger 字段（和放出的 todo）更新账本。纯函数：返回 (新账本, 变更列表)，不写盘。变更：
    {op: add|update|touch|merge, id, text, change, status_before, status_after, shown, why}。"""
    new = copy.deepcopy(ledger)
    items = new["items"]
    by_id = {x["id"]: x for x in items}
    todos = edit.get("todos") or []
    led = edit.get("ledger") or []
    paired = pair_todos(edit)
    changes, touched, added_now = [], set(), set()
    stm = stamp(day, mode)

    def find_similar(text, remind_on="", who="", thread="", exclude=None):
        eligible = items if not exclude else [x for x in items if x["id"] != exclude]
        best = max(((sim(text, x["text"]), x) for x in eligible if x.get("status") in OPEN and str(x.get("since", "")) <= day), default=(0, None), key=lambda p: p[0])
        if best[0] >= SIM_NEW:
            return best[1]
        return find_hidden_dup(eligible, text, day, remind_on=remind_on, who=who, thread=thread)         # 提醒日没到、页面上隐藏的挂着的条目放宽认

    for j, e in enumerate(led):
        if e.get("matter_blocked"):
            continue
        td = todos[paired[j]] if j in paired else None
        show = bool(e.get("show")) or bool(td and td.get("show"))
        thread = _thread_title(edit, td.get("thread")) if td else ""
        change = e.get("change") or "new"
        given = e.get("status") if e.get("status") in STATUSES else None
        status = "done" if change == "done" else (given or "open")
        text = e.get("text") or (td or {}).get("text") or ""
        who = e.get("who") or (td or {}).get("who") or "本人"
        exclude = e.get("matter_exclude_id") or (td or {}).get("matter_exclude_id")
        item = by_id.get(e.get("ledger_id") or "")
        if item is not None and item["id"] == exclude:
            item = None
        linked = e.get("matter_link_id")
        if linked and (item is None or item["id"] != linked):
            continue                 # 原来明确对上的义务不见了，不能回退用相似文字另找一条。
        if e.get("matter_done_proof"):
            from skel import reconcile as RC
            if (item is None or item.get("owner") == "AI" or item.get("owner_decides")
                    or item.get("kind") == "承诺" or RC.is_sensitive(item.get("text", ""), e.get("judge"))):
                continue
            if item.get("status") not in OPEN:
                continue             # 同一证据在午间/夜里重复出现时无须再写历史。
            if not matter_completion_current(item, e["matter_done_proof"]):
                continue
            e = dict(e, note="跨来源完成依据 " + e["matter_done_proof"], change="done", status="done", show=False)
            change, given, show = "done", "done", False
        e_remind = str(e.get("remind_on") or "")
        if item is None and change != "new":
            item = find_similar(text, e_remind, who, thread, exclude)           # 编号对不上就按文字找；还找不到再当新的
        if item is None and change == "new":
            sm = find_similar(text, e_remind, who, thread, exclude)
            if sm is not None:
                item = sm
                change = "progress" if e.get("note") else "unchanged"
                changes.append({"op": "merge", "id": sm["id"], "text": text, "why": "新条目和已有挂着的事文字相同，并进去不重复加"})
        g = _gate_of(e, td) if item is None else None
        if g and g["action"] == "skip":              # skel/ledger_gate.py 的决定：这件事不该建（没有出处、不是本人交代的、已办……）
            changes.append({"op": "skip", "text": text, "why": g.get("why", ""), "gate": g.get("kind", ""), "src_kind": "ledger", "src_idx": j, "todo_idx": paired.get(j)})
            continue
        if g and g["action"] == "merge":              # 和账本里已有的是同一件事：并进去，记一笔，不新建
            if g.get("into") == exclude:
                continue
            item = by_id.get(g.get("into") or "")
            if item is None:
                changes.append({"op": "skip", "text": text, "why": g.get("why", "") + "（要并进的条目不见了）", "gate": g.get("kind", ""), "src_kind": "ledger", "src_idx": j, "todo_idx": paired.get(j)})
                continue
            change, given = "progress", None              # 并进已有的：状态不动，只记一笔
            e = dict(e, note=(g.get("why") or "") + _origin_note(g))
            changes.append({"op": "merge", "id": item["id"], "text": text, "why": g.get("why", ""), "gate": g.get("kind", ""), "src_kind": "ledger", "src_idx": j, "todo_idx": paired.get(j)})
        if item is None:
            item = {"id": _new_id(items, day), "text": text, "who": who, "since": day, "status": status, "thread": thread,
                    "last_reported": stm if show else "", "last_checked": stm, "history": []}
            _hist(item, day, mode, "new", e.get("note"), status)
            if g:
                _apply_gate_new(item, g, day)
                status = item["status"]
                show = show and g["action"] == "create"
            items.append(item)
            by_id[item["id"]] = item
            added_now.add(item["id"])
            changes.append({"op": "add", "id": item["id"], "text": item["text"], "change": "new", "status_after": status, "shown": show, "thread": thread,
                            "src_kind": "ledger", "src_idx": j, "todo_idx": paired.get(j), **({"gate": g["action"], "why": g.get("why", "")} if g else {})})
        else:
            before = item["status"]
            held = ""
            if change in ("progress", "done"):
                wanted = "done" if change == "done" else (given or before)
                if before in ("done", "dropped"):
                    # 已关闭的条目（本人说办了、不用办了，或整理、网页里关掉的）：edit 给的 progress、done 只记一笔 history，状态和 closed 不动，
                    # 重开只走本人明确说的路径（learn_apply、web_apply）。10-17 试运行里 edit 把本人标了「不用做了」的 L20261016-08 改成了 done。
                    gave = change if change == wanted else f"{change}（想标成「{wanted}」）"
                    held = f"条目已是「{before}」，edit 给了 {gave}，状态不动" + (f"：{e.get('note')}" if e.get("note") else "")
                    _hist(item, day, mode, change, held, before)
                else:
                    item["status"] = wanted
                    _hist(item, day, mode, change, e.get("note"), item["status"])
                    if item["status"] in ("done", "dropped"):
                        item["closed"] = day
            if thread and not item.get("thread"):
                item["thread"] = thread
            item["last_checked"] = stm
            if show:
                item["last_reported"] = stm
            changes.append({"op": "update" if not held and (item["status"] != before or change in ("progress", "done")) else "touch", "id": item["id"], "text": item["text"],
                            "change": change, "status_before": before, "status_after": item["status"], "shown": show,
                            "why": held or e.get("note") or ""})
        ro = str(e.get("remind_on") or "")          # 研判（skel/judge.py）给的「到某天再提醒」：落成账本条目的提醒日，到那天才放到本人面前（open_items 之前不给 edit）
        if re.match(r"^\d{4}-\d{2}-\d{2}$", ro) and ro > day and item["status"] in OPEN:
            if item.get("remind_on") != ro:
                item["remind_on"] = ro
                changes.append({"op": "remind", "id": item["id"], "text": item["text"], "why": f"研判：到 {ro} 再提醒（{(e.get('judge') or {}).get('keep_why', '')}）"})
        touched.add(item["id"])
    # 放出的 todo 但 edit 没给账本条目：补一条，免得明天又当新的报一遍
    for k, t in enumerate(todos):
        if t.get("matter_blocked") or not (t.get("show") or t.get("status") == "待确认") or k in paired.values():
            continue
        lid = t.get("ledger_id")
        matter_key = t.get("matter_key")
        link = t.get("matter_link_id")
        exclude = t.get("matter_exclude_id")
        if matter_key:
            if not re.fullmatch(r"ML[0-9a-f]{16}", matter_key) or link not in by_id or by_id[link].get("status") in OPEN:
                continue
            item = next((x for x in items if x.get("matter_key") == matter_key), None)
        elif link:
            item = by_id.get(link) if lid == link else None
            if item is None:
                continue
        else:
            item = (by_id.get(lid or "") if lid != exclude else None) or find_similar(
                t.get("text"), who=t.get("who") or "本人", thread=_thread_title(edit, t.get("thread")), exclude=exclude)
        if item is None and not matter_key:     # 这次 edit 刚加的账本条目，常是同一件事换了说法：放宽配对，免得一件事两条
            # 只放宽到这次 edit 新加的；当天早些时候（学反馈、中午）加的不算——10-16 凌晨「赵工代买的 24G 预计 10-24 发货」被并进了「考虑再买 32G/48G」
            fresh = [(sim(t.get("text"), by_id[i]["text"]), by_id[i]) for i in added_now]
            sc, it = max(fresh, default=(0, None), key=lambda p: p[0])
            item = it if sc >= 0.4 else None
        shown = bool(t.get("show"))            # 「待确认」的折叠着也记一条（等问题有了答案再定），但不算放到本人面前
        why = "脚本补：放出的待办 edit 没给账本条目" if shown else "脚本补：待确认的事 edit 没给账本条目（折叠着，等问题的答案）"
        g = _gate_of(t) if item is None else None
        if g and g["action"] == "skip":              # skel/ledger_gate.py 的决定（同上）
            changes.append({"op": "skip", "text": t.get("text", ""), "why": g.get("why", ""), "gate": g.get("kind", ""), "src_kind": "todo", "src_idx": k})
            continue
        if g and g["action"] == "merge" and (matter_key or g.get("into") == exclude):
            continue                 # 建条把关没有放行这条新义务，不能把它并入被确认是另一轮的旧事项。
        if g and g["action"] == "merge":
            item = by_id.get(g.get("into") or "")
            if item is None:
                changes.append({"op": "skip", "text": t.get("text", ""), "why": g.get("why", "") + "（要并进的条目不见了）", "gate": g.get("kind", ""), "src_kind": "todo", "src_idx": k})
                continue
            changes.append({"op": "merge", "id": item["id"], "text": t.get("text", ""), "why": g.get("why", ""), "gate": g.get("kind", ""), "src_kind": "todo", "src_idx": k})
            _hist(item, day, mode, "progress", (g.get("why") or "") + _origin_note(g), item["status"])
        if item is not None:
            if shown:
                item["last_reported"] = stm
            item["last_checked"] = stm
            changes.append({"op": "touch", "id": item["id"], "text": item["text"], "change": "unchanged", "shown": shown, "why": "账本条目由脚本配对"})
            continue
        status = "waiting" if t.get("kind") == "等对方" else "open"
        item = {"id": _new_id(items, day), "text": t.get("text", ""), "who": t.get("who") or "本人", "since": day, "status": status,
                "thread": _thread_title(edit, t.get("thread")), "last_reported": stm if shown else "", "last_checked": stm, "history": []}
        if matter_key:
            item.update(matter_key=matter_key, previous_ledger_id=link)
        _hist(item, day, mode, "new", why, status)
        if g:
            _apply_gate_new(item, g, day)
            status, shown = item["status"], shown and g["action"] == "create"
        items.append(item)
        by_id[item["id"]] = item
        changes.append({"op": "add", "id": item["id"], "text": item["text"], "change": "new", "status_after": status, "shown": shown,
                        "thread": item["thread"], "why": why, "src_kind": "todo", "src_idx": k, **({"gate": g["action"]} if g else {})})
    return new, changes


DUP_TASK = 0.6          # 学反馈得到的新待办和账本里已有的文字这么像，就当同一件事（挂着的，和最近 DUP_CLOSED_DAYS 天内关掉的；更早关掉的要像到 SIM_NEW 才算）
DUP_CLOSED_DAYS = 14


def find_dup_task(items, text, day, remind_on=""):
    """账本里有没有同一件事：挂着的像到 DUP_TASK，最近关掉的（DUP_CLOSED_DAYS 天内）像到 DUP_TASK，更早关掉的像到 SIM_NEW。返回最像的条目或 None。
    提醒日没到、页面上隐藏的挂着的条目另按 find_hidden_dup 放宽（remind_on = 新的这件事要在哪天提醒，同一天再加一条旁证）。"""
    best, best_sc = None, 0.0
    for x in items:
        sc = sim(text, x.get("text", ""))
        if x.get("status") in OPEN:
            ok = sc >= DUP_TASK
        else:
            recent = days_between(str(x.get("closed") or x.get("since") or "")[:10], day) <= DUP_CLOSED_DAYS
            ok = sc >= (DUP_TASK if recent else SIM_NEW)
        if ok and sc > best_sc:
            best, best_sc = x, sc
    return best if best is not None else find_hidden_dup(items, text, day, remind_on=remind_on)


def add_tasks(ledger, tasks, in_place=False):
    """学反馈得到的 tasks → 新条目。已有同文字的不重复加。返回 (账本, 新加的条目列表)。
    每条 {text, source, day, owner 本人|AI, remind_on YYYY-MM-DD|"", kind, action}：
      owner=本人：本人的待办或提醒；有 remind_on 的到那天才放到本人面前（open_items 之前不给 edit）；
      owner=AI：AI 替本人去办的事（比如到期给某人发微信跟进），action={kind, to, message, skip_if, when}，由 skel/dispatch.py 到期交给整理会话办理。"""
    new = ledger if in_place else copy.deepcopy(ledger)
    added = []
    for t in tasks:
        text = (t.get("text") or "").strip()
        if not text:
            continue
        day = t.get("day") or time.strftime("%Y-%m-%d")
        dup = find_dup_task(new["items"], text, day, remind_on=str(t.get("remind_on") or ""))
        if dup is not None:                 # 账本里已经有同一件事（挂着的，或最近刚关的）：不再建，在那条上记一笔（同一条反馈不重复记）
            src = t.get("source", "")
            hist = dup.setdefault("history", [])
            if not (src and any(h.get("source") == src and h.get("mode") == "learn" and h.get("change") == "note" for h in hist)):
                hist.append({"day": day, "mode": "learn", "change": "note", "status": dup.get("status", ""), "source": src,
                             "note": f"本人在反馈里又交代了一次，并进这条、没有新建：{text}" + (f"（原话：{str(t['quote']).strip()}）" if str(t.get("quote") or "").strip() else "")})
            continue
        owner = "AI" if str(t.get("owner") or "").upper() == "AI" else "本人"
        item = {"id": _new_id(new["items"], day), "text": text, "who": "AI" if owner == "AI" else "本人", "since": day, "status": "open",
                "thread": "AI 代办" if owner == "AI" else "本人顺带交代", "last_reported": "", "last_checked": "", "source": t.get("source", ""),
                "history": [{"day": day, "mode": "learn", "change": "new", "note": "本人在反馈里交代" + ("（AI 去办）" if owner == "AI" else ""), "status": "open"}]}
        q = str(t.get("quote") or "").strip()
        if q or t.get("source"):               # 出处：本人的原话、哪天、哪条反馈（quote_ok：原话在那条反馈里逐字找得到；模型没给原话时 quote 空，反馈本身就是出处）
            item["origin"] = {"quote": q, "at": day, "where": "反馈", "by": "本人", "source": t.get("source", ""), "day": day,
                              "quote_status": ("exact" if t.get("quote_ok") else "unchecked") if q else "none", "checks": []}
        if owner == "AI":
            item["owner"] = "AI"
        if re.match(r"^\d{4}-\d{2}-\d{2}$", str(t.get("remind_on") or "")):
            item["remind_on"] = t["remind_on"]
        if t.get("kind"):
            item["kind"] = t["kind"]
        if isinstance(t.get("action"), dict) and t["action"]:
            item["action"] = t["action"]
        new["items"].append(item)
        added.append(item)
    return new, added


# ---------------------------------------------------------------- 网页上的标签（tl/serve.py）和 learn 的 ledger 更新
WEB_TAGS = {"已办": "done", "不用做了": "dropped", "还在等": "waiting"}      # 状态标签 → 账本状态
WEB_VOTES = ("同意建议", "不同意建议")      # 本人对研判（judge）给的建议点的态度：不是状态标签，账本状态不变，只在条目历史里记一笔
WEB_ACTIONS = tuple(WEB_TAGS) + ("写一句", "撤销") + WEB_VOTES + ("延后",)
WEB_CHANGE = {"已办": "done", "不用做了": "dropped", "还在等": "waiting", "写一句": "note", "撤销": "undo", "同意建议": "agree", "不同意建议": "disagree", "延后": "snooze"}
SIM_WEB = 0.6          # 页面上的待办原文和账本条目文字这么像，就当同一件事


def find_item(ledger, ledger_id="", text="", min_sim=SIM_WEB):
    """先按编号，再按文字找最像的条目（挂着的略优先）。找不到返回 None。"""
    items = ledger.get("items") or []
    if ledger_id:
        for x in items:
            if x.get("id") == ledger_id:
                return x
    if not norm(text):
        return None
    best, best_sc = None, 0.0
    for x in items:
        sc = sim(text, x.get("text", "")) + (0.04 if x.get("status") in OPEN else 0)
        if sc > best_sc:
            best, best_sc = x, sc
    return best if best is not None and sim(text, best.get("text", "")) >= min_sim else None


def web_new_id(items, at):
    """网页上新建的条目编号：LW<日期>-<时分秒>，和 plan_update 给的 L<日期>-<序号> 不会撞。"""
    base = "LW" + at[:10].replace("-", "") + "-" + at[11:19].replace(":", "")
    ids = {x["id"] for x in items}
    lid, k = base, 1
    while lid in ids:
        k += 1
        lid = f"{base}-{k}"
    return lid


def web_apply(ledger, rec):
    """把一条网页标签记录（tags.jsonl 的一行）作用到账本上，原地改。幂等：条目历史里已经有这条记录的 id 就不动，所以可以随时重放。
    rec：{id, at "YYYY-MM-DD HH:MM", day, tag, ledger_id, created, text, who, note, prev_status, restore_status}。返回条目；找不到又不能重建返回 None。"""
    items = ledger.setdefault("items", [])
    lid = rec.get("ledger_id") or ""
    item = next((x for x in items if x.get("id") == lid), None)
    if item is None:
        if not (rec.get("created") and lid and rec.get("text")):
            return None               # 条目不见了：只有网页新建的能重建
        item = {"id": lid, "text": rec["text"], "who": rec.get("who") or "本人", "since": rec.get("day") or rec["at"][:10],
                "status": rec.get("prev_status") if rec.get("prev_status") in STATUSES else "open", "thread": "", "last_reported": "",
                "last_checked": "", "source": "web", "history": []}
        items.append(item)
    hist = item.setdefault("history", [])
    if any(h.get("id") == rec.get("id") for h in hist):
        return item
    tag, before = rec.get("tag"), item.get("status")
    if tag in WEB_TAGS:
        item["status"] = WEB_TAGS[tag]
    elif tag == "撤销" and rec.get("restore_status") in STATUSES:
        item["status"] = rec["restore_status"]
    if tag == "延后" and re.match(r"^\d{4}-\d{2}-\d{2}$", str(rec.get("remind_on") or "")):
        item["remind_on"] = rec["remind_on"]
    elif tag == "撤销" and rec.get("undo_tag") == "延后":
        prev_r = str(rec.get("restore_remind_on") or "")
        if prev_r:
            item["remind_on"] = prev_r
        else:
            item.pop("remind_on", None)
    if tag in WEB_VOTES or tag == "延后":
        pass                      # 态度与延后不改状态，已办的 closed 日期也不动
    elif item["status"] in ("done", "dropped"):
        item["closed"] = rec["at"][:10]
    elif before in ("done", "dropped"):
        item.pop("closed", None)
    hh = rec["at"][11:16]
    adv_do = str((rec.get("advice") or {}).get("do") or "").strip() if isinstance(rec.get("advice"), dict) else ""
    as_rule = bool(rec.get("as_rule")) and tag == "写一句"
    what = {"已办": "在网页标了「已办」", "不用做了": "在网页标了「不用做了」", "还在等": "在网页标了「还在等」",
            "写一句": "在网页写了一条长期规矩" if as_rule else "在网页写了一句",
            "延后": f"在网页延后到 {rec.get('remind_on', '')} 再提醒",
            "同意建议": "在网页同意了建议" + (f"：{adv_do}" if adv_do else ""), "不同意建议": "在网页不同意了建议" + (f"：{adv_do}" if adv_do else ""),
            "撤销": "在网页撤销了" + (f"「{rec['undo_tag']}」" if rec.get("undo_tag") else "上一个标签")}.get(tag, f"在网页做了「{tag}」")
    note = f"本人 {hh} {what}" + ((f"（备注：{rec['note']}）" if tag in WEB_VOTES else f"：{rec['note']}") if rec.get("note") else "")
    entry = {"id": rec.get("id"), "at": rec["at"], "by": "本人（网页）", "day": rec.get("day") or rec["at"][:10], "mode": "web",
             "change": WEB_CHANGE.get(tag, tag), "note": note, "status": item["status"]}
    if as_rule:
        entry["as_rule"] = True
    hist.append(entry)
    return item


def web_tags_path():
    """网页标签记录（tl/serve.py 追加）：账本同目录下的 _feedback/tags.jsonl。"""
    return os.path.join(os.path.dirname(path()), "_feedback", "tags.jsonl")


def append_web_tag(rec):
    """往网页标签记录（tags.jsonl）追加一行。自动关账（skel/close_review.py）用：自动关掉的条目也记一行标签（auto=True，prev_status 是关之前的状态），
    网页上点「撤销」走 tl/serve.py 原来的撤销（弹掉最后一条有效记录、恢复 prev_status），不另造一套。同一个 id 已经记过不重复记。返回是不是新记的。"""
    import json
    p = web_tags_path()
    try:
        with open(p, encoding="utf-8") as f:
            for ln in f:
                try:
                    if json.loads(ln).get("id") == rec.get("id"):
                        return False
                except (ValueError, AttributeError):
                    continue
    except OSError:
        pass
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0, os.SEEK_END)
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
    return True


def web_tag_records(days=14):
    """最近 days 天的网页标签记录（按写入顺序）。读不到返回空列表。"""
    import datetime as dt
    import json
    cut = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = []
    try:
        with open(web_tags_path(), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("id") and r.get("tag") and str(r.get("at", ""))[:10] >= cut:
                    out.append(r)
    except OSError:
        pass
    return out


def reapply_web(ledger, recs):
    """发布期间本人在网页上标的，别被 publish 写回的账本覆盖：把这些记录按顺序重放一遍（已经在历史里的自动跳过）。返回 (账本, 补回的条数)。"""
    n = 0
    for rec in recs:
        item = next((x for x in ledger.get("items", []) if x.get("id") == rec.get("ledger_id")), None)
        had = bool(item) and any(h.get("id") == rec.get("id") for h in item.get("history") or [])
        if not had and web_apply(ledger, rec) is not None:
            n += 1
    return ledger, n


LEARN_CHANGES = {"done": "done", "dropped": "dropped", "waiting": "waiting", "progress": None, "assign_ai": None}      # assign_ai：本人说这件事交给 AI 去办（状态不变，owner 改成 AI）
TEXT_FIX_SIM = 0.35        # 本人更正待办内容：改正后的文字和原文字至少这么像，才当成「改的是这一条」，不是换成了另一件事
TEXT_FIX_MAX = 200         # 改正后的文字最长这么多字（账本条目都是一两句话）


def text_fix(item, ch):
    """本人在反馈里更正了这条待办的内容（learn 的 ledger 变化带 new_text）：回写条目的 text，旧文字进 history（2026-10-21 加）。
    起因：10-20 14:35 本人在网页对 L20261019-12 写「注意这个不是定二30个博主设定二30个作品」，只进了 history 的 note，text 没改，写回页面一直用「拿哪二三十个博主」。
    拿不准就不改，条件全满足才改：new_text 非空、不等于原文字、和原文字像（TEXT_FIX_SIM，是改写不是换了件事）、不超长、模型给的 quote 是本人原话里的逐字片段（quote_ok）。
    返回 (改了吗, 说明)；同一条反馈（source）已经改过不重复改。"""
    nt = re.sub(r"\s+", " ", str(ch.get("new_text") or "")).strip()
    if not nt:
        return False, ""
    old = str(item.get("text") or "")
    src = ch.get("source") or ""
    if src and any(h.get("source") == src and h.get("mode") == "learn" and "text_before" in h for h in item.get("history") or []):
        return False, "这条反馈已经改过文字了"
    if norm(nt) == norm(old):
        return False, "改正后的文字和原来一样，没改"
    if len(nt) > TEXT_FIX_MAX or len(norm(nt)) < 4:
        return False, "改正后的文字太长或太短，拿不准，没改文字"
    if not ch.get("quote_ok"):
        return False, "本人原话里找不到对得上的逐字依据，拿不准是不是更正，没改文字"
    sc = sim(old, nt)
    if sc < TEXT_FIX_SIM:
        return False, f"改正后的文字和原来差太多（相似 {sc:.2f}），拿不准是同一件事，没改文字"
    item["text"] = nt
    date = ch.get("date") or time.strftime("%Y-%m-%d")
    q = str(ch.get("quote") or "").strip()
    item.setdefault("history", []).append({"day": date, "mode": "learn", "change": "note", "status": item.get("status", ""), "source": src, "text_before": old, "text_after": nt,
                                          "note": f"按本人更正改了文字：原「{old}」" + (f"（本人原话：{q}）" if q else "")})
    return True, f"文字改为「{nt}」（原「{old}」记在 history）"


def learn_apply(ledger, ch, in_place=True):
    """learn 从反馈里拆出的账本变化：{ledger_id, text, change done|dropped|waiting|progress, note, who, source, date, new_text?, quote_ok?}。
    找不到对应的挂着的事返回 (None, 说明)；已经是这个状态也只记一笔历史（同一条反馈不重复记）。返回 (条目, 说明)。
    new_text：本人更正了这条待办的内容时，回写条目的 text（见 text_fix）；change=progress 又没有别的话要记时，改文字这一笔就是全部。
    assign_ai（2026-11-13 加）：本人亲口说这件挂着的事交给 AI 去办（「财务是小王你可以帮我做」「这种应该是你来做的」）。ch 里 what = AI 要做的事、kind = 代办（含发布、删除、上线的 learn 先降成 准备，只准备不动手）、quote = 本人原话；
    条目 owner 改成 AI、action 记下做法，进 agent_todo list 第一类（AI 马上办，不放到本人面前）。已经关了的、没写做什么的、已经交给 AI 同样做法的不动，只说明原因。"""
    new = ledger if in_place else copy.deepcopy(ledger)
    change = ch.get("change")
    if change not in LEARN_CHANGES:
        return None, f"不认识的 change：{change}"
    item = find_item(new, ch.get("ledger_id") or "", ch.get("text") or "")
    if item is None:
        return None, "账本里找不到对应的事"
    src, date = ch.get("source") or "", ch.get("date") or time.strftime("%Y-%m-%d")
    fixed, fix_why = text_fix(item, ch) if str(ch.get("new_text") or "").strip() else (False, "")
    if fixed and change == "progress" and not str(ch.get("note") or "").strip():
        return item, fix_why
    if not fixed and fix_why and change == "progress" and not str(ch.get("note") or "").strip():
        return item, fix_why
    hist = item.setdefault("history", [])
    if src and any(h.get("source") == src and h.get("mode") == "learn" and h.get("change") == change for h in hist):
        return item, "这条反馈已经记过了"
    if change == "assign_ai":
        what = str(ch.get("what") or "").strip()
        if item.get("status") not in OPEN:
            return item, "这条已经关了，不交给 AI"
        if not what:
            return item, "没写 AI 要做什么，仍是本人的"
        if item.get("owner") == "AI":
            return item, "已经交给 AI 了（同一条不改写已有的做法，以免盖掉本人同意过的发消息）"
    before = item.get("status")
    target = LEARN_CHANGES[change]
    if target:
        item["status"] = target
    if item["status"] in ("done", "dropped"):
        item["closed"] = date
    elif before in ("done", "dropped"):
        item.pop("closed", None)
    if change == "waiting" and str(ch.get("who") or "").strip():
        item["who"] = str(ch["who"]).strip()
    note = ch.get("note") or "本人在反馈里说的"
    if change == "assign_ai":
        kind = ch.get("kind") if ch.get("kind") in ("代办", "准备") else "代办"
        item.update(owner="AI", kind=kind, action={"kind": kind, "what": what, "by": "本人", "quote": str(ch.get("quote") or "").strip(), "model": "sonnet"}, owner_decides=False)
        item.pop("prepared", None)
        item.pop("agent_fail", None)
        item["agent_fails"] = 0
        note = f"本人交给 AI 去办（{kind}）：{what}" + ("；含发布、删除或上线，AI 只准备、不动手" if kind == "准备" else "")
    hist.append({"day": date, "mode": "learn", "change": change, "note": note, "status": item["status"], "source": src})
    why = f"{before} → {item['status']}" if before != item["status"] else ("交给 AI 办" if change == "assign_ai" else "状态没变，记了一笔")
    return item, why + (f"；{fix_why}" if fix_why else "")


def changes_md(day, mode, changes, before, after):
    out = [f"# 账本会怎么改（{day} {mode}；试运行没有改）", "",
           f"改之前 {len(before['items'])} 条（open/waiting {sum(1 for x in before['items'] if x['status'] in OPEN)}），改之后 {len(after['items'])} 条"
           f"（open/waiting {sum(1 for x in after['items'] if x['status'] in OPEN)}）。", ""]
    names = {"add": "新加", "update": "更新", "touch": "没变化（记看过）", "merge": "并进已有", "remind": "定了提醒日", "agent": "交给 AI", "skip": "不建"}
    for c in changes:
        line = f"- **{names.get(c['op'], c['op'])}** {c.get('id', '')}：{c.get('text', '')}"
        if c["op"] in ("add", "update", "touch"):
            line += f"　状态 {c.get('status_before', '—')} → {c.get('status_after', '')}；{'这次放出 → last_reported 记这次' if c.get('shown') else '这次没放出'}"
        if c.get("why"):
            line += f"　（{c['why']}）"
        out.append(line)
    if not changes:
        out.append("（没有变化）")
    return "\n".join(out) + "\n"
