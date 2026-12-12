"""Following up: what is still open, what got done, and what the organizer should know before writing today.

The daily comic is only half of the job. The other half is that a promise made on Tuesday is still
remembered on Friday, is ticked off when the material shows it was kept (or put in front of the person
with one tap when it only looks kept), and that today's story is written by someone who knows what
happened earlier this week and how this person likes it told.

Everything here reads and writes plain files in the user's vault:
  wiki/todos.md         one line per thing to do. Older lines keep working as they are:
                          `- [ ] [YYYY-MM-DD] text`, `- [x] [YYYY-MM-DD] text ✅ YYYY-MM-DD`
                        what this version adds goes at the end of a line, in the Obsidian Tasks way:
                          `#在等` waiting on someone, `#交给AI` handed to an AI, `#可能办完了` looks done
                          (waits for one tap), `#钱或承诺` money or a promise to someone (only the person
                          closes it), `📅` due, `👤` who it waits on, `🆔` a number that never changes,
                          `💬` the latest word on it, `✅`/`❌` the day it was done / given up,
                          `- [-]` given up.
                        Only the lines that change are rewritten; headings, notes and lines this does not
                        understand stay exactly as they are. The whole file is copied once, before the
                        first line is written the new way.
  wiki/todos-log.md     one line per change of state: when, which one, from what to what, who (ai / user /
                        auto) and on what grounds. Undo works from here.
  wiki/preferences.md   one bullet per thing the user said about how they want their days organized
  story/data/*.json     the last few days' titles, highlights and closings (written by the comic)
"""

from __future__ import annotations

import difflib
import errno
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator

TODO_LINE = re.compile(r"^- \[( |x|X|-)\] \[(\d{4}-\d{2}-\d{2})\] (.+?)\s*$")
DONE_MARK = re.compile(r"\s*✅\s*\d{4}-\d{2}-\d{2}\s*$")
PREFS_HEADER = "# 整理偏好\n\n> 用户对「每天怎么整理、怎么画」说过的要求，一条一行。整理前会先读这里。\n\n"
TODOS_HEADER = "# 待办与承诺\n\n"
LOG_HEADER = ("# 待办的变化记录\n\n"
              "> 每改一次状态记一行：时间 | 编号 | 从什么变成什么 | 谁改的（ai 是整理的 AI，user 是你自己，"
              "auto 是几天没点自动收起的） | 依据 | 事项。想撤回哪一步，跟 AI 说一声就行。\n\n")

# state -> how it is written and what it is called
HANGING = ("open", "waiting", "ai", "maybe")       # still on the list
CLOSED = ("done", "dropped")
STATE_TAG = {"waiting": "#在等", "ai": "#交给AI", "maybe": "#可能办完了"}
MONEY_TAG = "#钱或承诺"
STATE_CN = {"open": "还要做", "waiting": "在等别人", "ai": "交给AI", "maybe": "可能办完了", "done": "办完了", "dropped": "不做了"}
_CN_STATE = {v: k for k, v in STATE_CN.items()}
TYPE_STATE = {"我要做": "open", "要做": "open", "open": "open", "": "open",
              "在等别人": "waiting", "在等": "waiting", "等别人": "waiting", "waiting": "waiting", "wait": "waiting",
              "交给ai": "ai", "交给 ai": "ai", "ai": "ai"}
AUTO_CONFIRM_DAYS = 3
STALE_DAYS = 7
MARKS_KEPT = 2000          # click ids remembered on the computer (the phone is told the newest 500)

_NUMERALS = set("0123456789零〇一二三四五六七八九十百千万两")
_FILLER = re.compile(r"[\s\[\]，。、！？,.!?:：；;（）()「」『』“”\"'·\-—~～]+")
_LINK = re.compile(r"\[\[([^\]]+)\]\]")
# money in or out: what makes a to-do "only the person closes it", even when the organizer forgot to say so
_MONEY = re.compile(
    r"[¥￥]|\d\s*(?:元|块钱|块|万元|千元)|[零一二两三四五六七八九十百千万]+\s*(?:元|块钱)"
    r"|转账|付款|收款|退款|报销|欠款|欠钱|借钱|还钱|还款|定金|订金|押金|尾款|打款|汇款|工资|房租|红包|垫付|转钱|付钱|收钱|结账|结款|回款"
)
_AHEAD = r"(?:#在等|#交给AI|#可能办完了|#钱或承诺|📅|🆔|👤|💬|✅|❌)"
_TOKEN = re.compile(
    r"(?:(?<=\s)|^)(?:"
    r"(?P<tag>#在等|#交给AI|#可能办完了|#钱或承诺)(?=\s|$)"
    r"|📅\ufe0f?\s*(?P<due>\d{4}-\d{2}-\d{2})(?=\s|$)"
    r"|🆔\ufe0f?\s*(?P<id>[0-9A-Za-z][0-9A-Za-z_-]{2,31})(?=\s|$)"
    r"|👤\ufe0f?\s*(?P<who>\[\[[^\]]+\]\]|[^\s#📅🆔💬👤✅❌]+)"
    r"|(?P<mark>✅|❌)\ufe0f?\s*(?P<on>\d{4}-\d{2}-\d{2})(?=\s|$)"
    r"|💬\ufe0f?\s*(?P<note>.*?)(?=\s+" + _AHEAD + r"|\s*$)"
    r")"
)
_FIELD_CHARS = re.compile(r"[📅🆔💬👤✅❌\ufe0f]|#在等|#交给AI|#可能办完了|#钱或承诺")
_NOTE_DATE = re.compile(r"^(?:(\d{4})-)?(\d{1,2})-(\d{1,2})(?!\d)")


def display_text(text: str) -> str:
    """A to-do as a person reads it: no wiki brackets, no stray spaces between Chinese words."""
    out = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", str(text))
    out = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", out)
    return " ".join(out.split())


def same_todo(a: str, b: str) -> bool:
    """True when two wordings are evidently the same to-do, so it is not written down twice.

    Deliberately strict: only a longer/shorter wording of the same sentence counts. A different name, verb,
    day or number (周五/周六, 第一版/第二版, 王总/李总) is a different thing to do. (The organizer sees the
    whole list before it writes anything new, and is asked to say so itself when it is the same thing in
    other words.)
    """
    x, y = _FILLER.sub("", str(a)), _FILLER.sub("", str(b))
    if not x or not y:
        return False
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if len(short) < 8:
        return False
    if [c for c in x if c in _NUMERALS] != [c for c in y if c in _NUMERALS]:
        return False
    ops = difflib.SequenceMatcher(None, short, long_, autojunk=False).get_opcodes()
    if any(op[0] == "replace" for op in ops):
        return False
    extra = sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")
    return extra <= max(2, int(len(long_) * 0.25))


def todo_id(day: str, text: str) -> str:
    return hashlib.sha1(f"{day}|{text}".encode("utf-8")).hexdigest()[:6]


def _todos_file(root: Path) -> Path:
    return root / "wiki" / "todos.md"


def _log_file(root: Path) -> Path:
    return root / "wiki" / "todos-log.md"


def _days_between(a: str, b: str) -> int:
    try:
        return (date.fromisoformat(b) - date.fromisoformat(a)).days
    except ValueError:
        return 0


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _person(inner: str) -> str:
    """`李姐` from `[[李姐]]`, `[[人物/李姐]]` or `[[人物/李姐|李姐]]`."""
    inner = inner.strip()
    return (inner.split("|", 1)[1] if "|" in inner else inner.split("/")[-1]).strip()


def is_money(text: str) -> bool:
    return bool(_MONEY.search(str(text or "")))


def _todos_cfg() -> dict[str, int]:
    try:
        from daily_pilot.config import load_config

        t = load_config().get("todos") or {}
    except Exception:
        t = {}

    def num(key: str, default: int) -> int:
        try:
            return max(0, int(t.get(key, default)))
        except (TypeError, ValueError):
            return default

    return {"auto_confirm_days": num("auto_confirm_days", AUTO_CONFIRM_DAYS), "stale_days": num("stale_days", STALE_DAYS)}


# ---------------------------------------------------------------------------------------
# One line of the list
# ---------------------------------------------------------------------------------------
def _parse(line: str, index: int) -> dict[str, Any] | None:
    s = line[:-1] if line.endswith("\r") else line
    if index == 0:
        s = s.lstrip("\ufeff")
    m = TODO_LINE.match(s)
    if not m:
        return None
    box, day, rest = m.group(1), m.group(2), m.group(3)
    legacy = DONE_MARK.sub("", rest) if box in "xX" else rest   # what older versions numbered it by

    tags: list[str] = []
    due = given_id = who = note = closed_on = ""
    pieces: list[str] = []
    pos = 0
    for tm in _TOKEN.finditer(rest):
        pieces.append(rest[pos:tm.start()].rstrip())
        pos = tm.end()
        if tm.group("tag"):
            tags.append(tm.group("tag"))
        elif tm.group("due"):
            due = tm.group("due")
        elif tm.group("id"):
            given_id = given_id or tm.group("id")
        elif tm.group("who"):
            who = _person(tm.group("who").strip("[]")) if tm.group("who").startswith("[[") else tm.group("who")
        elif tm.group("mark"):
            closed_on = tm.group("on")
        elif tm.group("note") is not None:
            note = tm.group("note").strip()
    pieces.append(rest[pos:])
    text = " ".join(p for p in (x.strip() for x in pieces) if p) if len(pieces) > 1 else rest.strip()
    if not text:                      # a line that is nothing but fields: read it as plain words, as it was
        text, tags, due, given_id, who, note = legacy.strip(), [], "", "", "", ""

    if box in "xX":
        state = "done"
    elif box == "-":
        state = "dropped"
    else:
        state = next((st for st in ("maybe", "waiting", "ai") if STATE_TAG[st] in tags), "open")
    people = [_person(x) for x in _LINK.findall(text)]
    if who and who not in people:
        people.append(who)
    return {
        "id": given_id or todo_id(day, legacy),
        "day": day,
        "text": text,
        "state": state,
        "done": state == "done",
        "closed": state in CLOSED,
        "closed_on": closed_on if state in CLOSED else "",
        "due": due,
        "who": who,
        "waits_on": who or (people[0] if people else ""),
        "people": [p for p in people if p],
        "note": note,
        "money_tag": MONEY_TAG in tags,
        "money_or_promise": MONEY_TAG in tags or is_money(text),
        "has_id": bool(given_id),
        "line": index,
    }


def _clean_field(value: Any, limit: int = 160) -> str:
    s = _FIELD_CHARS.sub("", str(value or ""))
    s = " ".join(s.replace("|", "｜").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _render(it: dict[str, Any]) -> str:
    box = {"done": "x", "dropped": "-"}.get(it["state"], " ")
    out = f"- [{box}] [{it['day']}] {it['text']}"
    if STATE_TAG.get(it["state"]):
        out += " " + STATE_TAG[it["state"]]
    if it.get("money_tag") or it.get("money_or_promise"):
        out += " " + MONEY_TAG          # written down once noticed, so it stays after the words change
    if it.get("due"):
        out += f" 📅 {it['due']}"
    if it.get("who") and it["who"] not in [_person(x) for x in _LINK.findall(it["text"])]:
        out += f" 👤 [[{it['who']}]]"
    out += f" 🆔 {it['id']}"
    if it.get("note"):
        out += f" 💬 {_clean_field(it['note'])}"
    if it["state"] in CLOSED:
        out += f" {'✅' if it['state'] == 'done' else '❌'} {it.get('closed_on') or _today()}"
    return out


def _read_raw(f: Path) -> str:
    if not f.is_file():
        return ""
    with open(f, encoding="utf-8", errors="replace", newline="") as fh:   # line endings exactly as they are
        return fh.read()


def _original(f: Path) -> bytes | None:
    if f.is_symlink():
        raise FileExistsError(f"不替换链接文件 {f.name}")
    try:
        return f.read_bytes()
    except FileNotFoundError:
        return None


def _write_atomic(f: Path, text: str, *, before: bytes | None) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=f.parent, prefix=".dp-tmp-", delete=False) as fh:
            tmp = Path(fh.name)
            fh.write(text.encode("utf-8"))
        if _original(f) != before:
            raise FileExistsError(f"{f.name} 已被其他程序修改，本次未覆盖，请重新读取后再试")
        os.replace(tmp, f)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def read_todos(root: Path) -> list[dict[str, Any]]:
    """Every to-do line in the list, in file order, with its state (open / waiting / ai / maybe / done / dropped)."""
    raw = _read_raw(_todos_file(root))
    out = []
    for i, line in enumerate(raw.split("\n") if raw else []):
        it = _parse(line, i)
        if it:
            out.append(it)
    return out


# ---------------------------------------------------------------------------------------
# The change log (wiki/todos-log.md): who changed what, and on what grounds
# ---------------------------------------------------------------------------------------
def _log_line(tid: str, old: str, new: str, by: str, why: str, text: str, at: str = "") -> str:
    at = at or datetime.now().strftime("%Y-%m-%d %H:%M")
    move = f"{STATE_CN.get(old, old)} → {STATE_CN.get(new, new)}" if old != new else STATE_CN.get(new, new)
    return f"- {at} | {tid} | {move} | {by} | {_clean_field(why, 200) or '-'} | {_clean_field(display_text(text), 80)}"


def read_log(root: Path) -> dict[str, list[dict[str, str]]]:
    """Each to-do's changes, oldest first: {id: [{at, day, from, to, by, why}]}."""
    out: dict[str, list[dict[str, str]]] = {}
    raw = _read_raw(_log_file(root))
    for line in raw.splitlines():
        if not line.startswith("- "):
            continue
        parts = [p.strip() for p in line[2:].split(" | ")]
        if len(parts) < 5:
            continue
        at, tid, move, by, why = parts[:5]
        if "→" not in move:
            continue
        a, b = (x.strip() for x in move.split("→", 1))
        if a not in _CN_STATE or b not in _CN_STATE:
            continue
        out.setdefault(tid, []).append({"at": at, "day": at[:10], "from": _CN_STATE[a], "to": _CN_STATE[b],
                                        "by": by, "why": "" if why == "-" else why})
    return out


def _user_guard(entries: list[dict[str, str]]) -> bool:
    """The person once said "not done" about it (undid a close, or answered 还没 to "looks done"): from then on
    only the person closes it. The organizer's "done" becomes "looks done", and it is never closed by itself."""
    return any(e["by"] == "user" and e["from"] in ("maybe", "done", "dropped") and e["to"] in HANGING for e in entries)


def _maybe_since(entries: list[dict[str, str]]) -> str:
    for e in reversed(entries):
        if e["to"] == "maybe":
            return e["day"]
    return ""


def _last_close(entries: list[dict[str, str]]) -> dict[str, str] | None:
    for e in reversed(entries):
        if e["to"] in CLOSED:
            return e
    return None


def _note_day(note: str, today: str) -> str:
    m = _NOTE_DATE.match(note or "")
    if not m:
        return ""
    try:
        t = date.fromisoformat(today)
        y = int(m.group(1)) if m.group(1) else t.year
        d = date(y, int(m.group(2)), int(m.group(3)))
        if not m.group(1) and d > t:
            d = date(y - 1, d.month, d.day)
        return d.isoformat()
    except ValueError:
        return ""


def _dated_note(note: str, day: str) -> str:
    note = _clean_field(note)
    if not note or _NOTE_DATE.match(note):
        return note
    return f"{day[5:]} {note}" if len(day) == 10 else note



# ---------------------------------------------------------------------------------------
# Changing the list: one lock, the file read fresh, only touched lines rewritten, one backup ever
# ---------------------------------------------------------------------------------------
@contextmanager
def _locked() -> Iterator[None]:
    """The phone's clicks (background tick) and the organizer (publish) may change the list at the same moment."""
    from daily_pilot.config import home_dir

    # A live writer can outlast the old marker's expiry, for example while the machine sleeps.
    # The OS releases this separate lock on close or process exit. Never unlink the guard file.
    base = home_dir()
    deadline = time.monotonic() + 15
    with (base / "todos.guard").open("a+b") as guard:
        if os.name == "nt" and not guard.tell():
            guard.write(b"0")
            guard.flush()
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    guard.seek(0)
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                _wait_for_writer(deadline)
        with _claim_marker(base / "todos.lock", deadline):
            yield


def _wait_for_writer(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise TimeoutError("待办仍在写入，本次未保存，请稍后重试") from None
    time.sleep(0.1)


@contextmanager
def _claim_marker(lock: Path, deadline: float) -> Iterator[None]:
    """Keep the existing marker for older clients, including their stale-marker recovery."""
    fd = None
    while fd is None:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 120:   # left behind by a process that died
                    lock.unlink()
                    continue
            except OSError:
                pass                                           # the lock went away between the two calls: just try again
            _wait_for_writer(deadline)
    try:
        yield
    finally:
        if fd is not None:
            try:
                original = os.fstat(fd)
            finally:
                os.close(fd)
            try:
                if os.path.samestat(original, lock.stat()):
                    lock.unlink()
            except OSError:
                pass


def _backup_once(f: Path) -> str:
    """Copy the whole list once, before this version first writes into it (the lines stay readable by older versions)."""
    if not f.is_file() or f.stat().st_size == 0:
        return ""
    from daily_pilot.config import home_dir, load_config, load_state, update_state

    key = str(f.resolve())
    done = load_state(strict=True).get("todos_backups") or {}
    if not isinstance(done, dict):
        done = {}
    if key in done:
        return ""
    try:
        base = Path(load_config()["paths"]["data_dir"]).expanduser()
    except Exception:
        base = home_dir()

    folder = base / "backup"
    folder.mkdir(parents=True, exist_ok=True)
    prefix = f"todos-{datetime.now().strftime('%Y%m%d-%H%M%S')}-"
    with tempfile.NamedTemporaryFile(dir=folder, prefix=prefix, suffix=".md", delete=False) as fh:
        dst = Path(fh.name)
    try:
        shutil.copy2(f, dst)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    done[key] = str(dst)
    update_state(todos_backups=done)
    return str(dst)


class _Sheet:
    """The to-do list opened for one change."""

    def __init__(self, root: Path):
        self.root = root
        self.file = _todos_file(root)
        self.before = _original(self.file)
        raw = (self.before or b"").decode("utf-8")
        self.lines: list[str] = raw.split("\n") if raw else []
        self.bom = bool(self.lines and self.lines[0].startswith("\ufeff"))
        self.crlf = any(ln.endswith("\r") for ln in self.lines)
        self.items = [it for it in (_parse(ln, i) for i, ln in enumerate(self.lines)) if it]
        self.touched: dict[int, dict[str, Any]] = {}
        self.added: list[dict[str, Any]] = []
        self.logs: list[str] = []
        self._log: dict[str, list[dict[str, str]]] | None = None

    # what the log says about one to-do (including what this change has already done)
    def history(self, tid: str) -> list[dict[str, str]]:
        if self._log is None:
            self._log = read_log(self.root)
        return self._log.get(tid, [])

    def all(self) -> list[dict[str, Any]]:
        return self.items + self.added

    def by_id(self, tid: str, states: Iterable[str] | None = None) -> list[dict[str, Any]]:
        pool = set(states) if states else None
        return [t for t in self.all() if t["id"] == tid and (pool is None or t["state"] in pool)]

    def change(self, it: dict[str, Any], state: str | None = None, by: str = "ai", why: str = "",
               on: str = "", note: str | None = None, at: str = "") -> bool:
        before = (it["state"], it["note"], it.get("closed_on", ""))
        old = it["state"]
        if note is not None and _clean_field(note):
            it["note"] = _clean_field(note)
        if state and state != old:
            it["state"] = state
            it["done"] = state == "done"
            it["closed"] = state in CLOSED
            it["closed_on"] = (on or _today()) if state in CLOSED else ""
            line = _log_line(it["id"], old, state, by, why, it["text"], at)
            self.logs.append(line)
            if self._log is None:
                self._log = read_log(self.root)
            self._log.setdefault(it["id"], []).append({"at": line[2:18], "day": line[2:12], "from": old, "to": state, "by": by, "why": why})
        changed = before != (it["state"], it["note"], it.get("closed_on", ""))
        if changed and it["money_or_promise"]:
            it["money_tag"] = True        # money noticed from the words is written down with the change, and stays
        if changed and it not in self.added:
            self.touched[it["line"]] = it
        return changed

    def note_missing(self, tid: str, why: str, text: str = "") -> None:
        at = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.logs.append(f"- {at} | {_clean_field(tid, 40)} | 找不到这一条 | user | {_clean_field(why, 200)} | {_clean_field(text, 80)}")

    def add(self, day: str, text: str, state: str = "open", due: str = "", who: str = "", money: bool = False) -> dict[str, Any]:
        it = {"id": todo_id(day, text), "day": day, "text": text, "state": state, "done": False, "closed": False,
              "closed_on": "", "due": due, "who": who, "waits_on": "", "people": [], "note": "",
              "money_tag": bool(money), "money_or_promise": bool(money) or is_money(text), "has_id": True, "line": -1}
        people = [_person(x) for x in _LINK.findall(text)]
        if who and who not in people:
            people.append(who)
        it["people"] = people
        it["waits_on"] = who or (people[0] if people else "")
        self.added.append(it)
        return it

    def save(self) -> bool:
        if self.logs:
            lf = _log_file(self.root)
            log_before = _original(lf)
            body = (log_before or b"").decode("utf-8") or LOG_HEADER
        if self.touched or self.added:
            _backup_once(self.file)
            lines = list(self.lines) if self.lines else TODOS_HEADER.split("\n")
            end = "\r" if self.crlf else ""
            for idx, it in self.touched.items():
                old = lines[idx]
                lines[idx] = ("\ufeff" if idx == 0 and self.bom else "") + _render(it) + ("\r" if old.endswith("\r") else "")
            if self.added:
                new = [_render(it) + end for it in self.added]
                if lines and lines[-1] == "":
                    lines[-1:-1] = new
                else:
                    lines += new + [""]
            _write_atomic(self.file, "\n".join(lines), before=self.before)
        if self.logs:
            if not body.endswith("\n"):
                body += "\n"
            _write_atomic(lf, body + "\n".join(self.logs) + "\n", before=log_before)
        return bool(self.touched or self.added)


@contextmanager
def _editing(root: Path) -> Iterator[_Sheet]:
    with _locked():
        sheet = _Sheet(root)
        yield sheet
        sheet.save()


# ---------------------------------------------------------------------------------------
# Reading the list the ways the rest of the program needs it
# ---------------------------------------------------------------------------------------
def _enrich(items: list[dict[str, Any]], root: Path, today: str) -> list[dict[str, Any]]:
    log = read_log(root)
    stale_days = _todos_cfg()["stale_days"]
    out = []
    for t in items:
        hist = log.get(t["id"], [])
        last = max([t["day"], _note_day(t["note"], today)] + [e["day"] for e in hist])
        quiet = max(0, _days_between(last, today))
        out.append(dict(
            t,
            age_days=max(0, _days_between(t["day"], today)),
            quiet_days=quiet,
            stale=bool(stale_days) and t["state"] in ("open", "waiting", "ai") and quiet >= stale_days,
            maybe_since=_maybe_since(hist) if t["state"] == "maybe" else "",
            user_guard=_user_guard(hist),
        ))
    return out


def pending_todos(root: Path, today: str | None = None) -> list[dict[str, Any]]:
    """Everything still on the list (to do, waiting on someone, handed to an AI, looks done), oldest first."""
    today = today or _today()
    items = [t for t in read_todos(root) if t["state"] in HANGING]
    return sorted(_enrich(items, root, today), key=lambda t: (t["day"], t["line"]))


def open_todos(root: Path, today: str | None = None) -> list[dict[str, Any]]:
    """What the person still has to do themselves, oldest first, each with how many days it has been waiting.
    (Not what waits on someone else, what an AI took on, or what only looks done and waits for one tap.)"""
    return [t for t in pending_todos(root, today) if t["state"] == "open"]


def find_open_same(root: Path, text: str) -> dict[str, Any] | None:
    """The item still on the list that this text repeats, if any."""
    for t in read_todos(root):
        if t["state"] in HANGING and same_todo(t["text"], text):
            return t
    return None


def counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {"mine": sum(1 for t in items if t["state"] == "open"), "maybe": sum(1 for t in items if t["state"] == "maybe"),
            "waiting": sum(1 for t in items if t["state"] == "waiting"), "ai": sum(1 for t in items if t["state"] == "ai")}


def done_on(root: Path, day: str) -> list[str]:
    """What was actually done on that day (ticked by the person or by the organizer on evidence; not what was
    given up, not what was put away after days without an answer)."""
    log = read_log(root)
    out = []
    for t in read_todos(root):
        if t["state"] != "done" or t["closed_on"] != day:
            continue
        last = _last_close(log.get(t["id"], []))
        if last and last["by"] == "auto":
            continue
        out.append(t["text"])
    return out


# ---------------------------------------------------------------------------------------
# Writing new ones
# ---------------------------------------------------------------------------------------
def todo_entry(td: Any) -> dict[str, Any] | None:
    """One entry of the organizer's `todos`: a sentence, or {"text", "type", "who", "due", "money_or_promise"}."""
    if isinstance(td, dict):
        text = str(td.get("text") or td.get("todo") or "").strip()
        kind = str(td.get("type") or "").strip().lower()
        state = TYPE_STATE.get(kind, TYPE_STATE.get(kind.replace(" ", ""), "open"))
        who = _person(str(td.get("who") or "").strip().strip("[]")) if td.get("who") else ""
        due = str(td.get("due") or "").strip()[:10]
        try:
            due = date.fromisoformat(due).isoformat() if due else ""
        except ValueError:
            due = ""
        money = bool(td.get("money_or_promise"))
    else:
        text, state, who, due, money = str(td or "").strip(), "open", "", "", False
    text = " ".join(_FIELD_CHARS.sub("", text).split())
    if not text:
        return None
    return {"text": text, "state": state, "who": who, "due": due, "money": money or is_money(text)}


def add_todos(root: Path, todos: list[Any], day: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Write new to-dos. Returns (written, already on the list). The same sentence on the same day again (a
    day published twice) is skipped quietly; the same thing in slightly other words is reported."""
    entries = [e for e in (todo_entry(td) for td in todos or []) if e]
    if not entries:
        return [], []
    added: list[dict[str, Any]] = []
    already: list[str] = []
    with _editing(root) as sh:
        for e in entries:
            if any(t["day"] == day and t["text"] == e["text"] for t in sh.all()):
                continue
            if any(t["state"] in HANGING and same_todo(t["text"], e["text"]) for t in sh.all()):
                already.append(e["text"])
                continue
            added.append(sh.add(day, e["text"], e["state"], e["due"], e["who"], e["money"]))
    return added, already


# ---------------------------------------------------------------------------------------
# The person changes something (phone tap, command line, telling an AI)
# ---------------------------------------------------------------------------------------
ACTIONS = {"done": "done", "drop": "dropped", "wait": "waiting", "open": "open"}
ACTION_CN = {"done": "办完了", "drop": "不做了", "wait": "还在等别人", "open": "还没办完", "undo": "撤销"}


def _plain(t: dict[str, Any]) -> str:
    return t["text"].replace("[[", "").replace("]]", "")


def _match(items: list[dict[str, Any]], ref: str, states: Iterable[str]) -> tuple[list[dict[str, Any]], str]:
    """Items a ref points at: its number, or a few words that fit exactly one item. ("", "ambiguous", "none")"""
    pool = [t for t in items if t["state"] in set(states)]
    by_id = [t for t in pool if t["id"] == ref]
    if by_id:
        return by_id, ""
    if len(ref) < 3:
        return [], "none"
    by_text = [t for t in pool if ref in t["text"] or ref in _plain(t) or ref in display_text(t["text"]) or _plain(t) in ref]
    if len(by_text) == 1:
        return by_text, ""
    return by_text, "ambiguous" if by_text else "none"


def _undo(sh: _Sheet, it: dict[str, Any], why: str, at: str = "") -> bool:
    """Put a closed item back the way it was before it was closed, and remember that the person undid it. When the
    organizer had put it away, its reason no longer shows as the latest news: the person said it is still needed."""
    if it["state"] not in CLOSED:
        return False
    entries = sh.history(it["id"])
    last = _last_close(entries)
    note = None
    if last and last["by"] != "user":
        note = _dated_note("你点了撤销：还要做" if it["state"] == "dropped" else "你点了撤销：还没办完", (at or _today())[:10])
    return sh.change(it, _undo_to(entries), by="user", why=f"撤销：{why}" if why else "撤销", at=at, note=note)


def _undo_to(entries: list[dict[str, str]]) -> str:
    """Where an undo puts a closed item back. The person's own tap undone: exactly where it was before (they
    tapped the wrong button). Closed by the organizer or put away by itself: the person is saying it is not
    done, so "looks done" goes back on their own list; waiting stays waiting. The phone shows the same (`back`)."""
    last = _last_close(entries)
    back = last["from"] if last and last["from"] in HANGING else "open"
    if back == "maybe" and not (last and last["by"] == "user"):
        back = "open"
    return back


def change_todos(root: Path, refs: list[str], action: str, by: str = "user", day: str | None = None, why: str = "") -> dict[str, Any]:
    """`action`: done / drop / wait / open / undo. Each ref is a number or a few words of the item."""
    day = day or _today()
    wanted = [str(r).strip() for r in refs or [] if str(r).strip()]
    res: dict[str, Any] = {"changed": [], "not_found": [], "ambiguous": []}
    if action not in ACTIONS and action != "undo":
        res["error"] = f"不认识的动作：{action}"
        return res
    if not wanted or not _todos_file(root).is_file():
        res["not_found"] = wanted
        return res
    why = why or ("你自己说的" if by == "user" else "")
    with _editing(root) as sh:
        for r in wanted:
            if action == "undo":
                cutoff = (date.fromisoformat(day) - timedelta(days=30)).isoformat() if len(day) == 10 else ""
                hits, status = _match([t for t in sh.all() if t["id"] == r or t.get("closed_on", "") >= cutoff], r, CLOSED)
            else:
                hits, status = _match(sh.all(), r, HANGING)
            if status == "ambiguous":
                res["ambiguous"].append({"ref": r, "candidates": [{"id": t["id"], "text": t["text"]} for t in hits[:8]]})
                continue
            if not hits:
                res["not_found"].append(r)
                continue
            for it in hits:
                old = it["state"]
                ok = _undo(sh, it, why) if action == "undo" else sh.change(it, ACTIONS[action], by=by, why=why, on=day)
                if ok and old != it["state"]:
                    res["changed"].append({"id": it["id"], "day": it["day"], "text": it["text"], "from": old, "to": it["state"]})
    return res


def close_todos(root: Path, refs: list[str], done_day: str | None = None) -> list[dict[str, Any]]:
    """Tick off items the person says are done. A ref is an id from `open_todos`, or (a recognisable part of) the item's text."""
    res = change_todos(root, refs, "done", by="user", day=done_day)
    return [{"id": c["id"], "day": c["day"], "text": c["text"]} for c in res["changed"]]


# ---------------------------------------------------------------------------------------
# The organizer's verdicts (publish)
# ---------------------------------------------------------------------------------------
def _norm(s: str) -> str:
    """Text without spaces and punctuation, for finding a quoted sentence again in the material."""
    s = unicodedata.normalize("NFKC", str(s or "")).casefold()
    return "".join(ch for ch in s if unicodedata.category(ch)[0] not in "PZC")


def material_text(bundle_md: str) -> str:
    """The day's material as evidence: the bundle without its 前情提要 (that part is the list itself and the
    organizer's own earlier notes, so a sentence found only there proves nothing)."""
    text = re.sub(r"(?ms)^## 前情提要.*?(?=^## |\Z)", "", str(bundle_md or ""))
    # in 待办的后续 each item is headed by its own wording (### [id] text): copying that back is not evidence
    return re.sub(r"(?ms)^## 待办的后续.*?(?=^## |\Z)", lambda m: re.sub(r"(?m)^###[^\n]*\n?", "", m.group(0)), text)


def _shares_run(a: str, b: str, n: int) -> bool:
    """`a` and `b` have `n` characters in a row in common."""
    if len(a) < n or len(b) < n:
        return False
    runs = {b[i:i + n] for i in range(len(b) - n + 1)}
    return any(a[i:i + n] in runs for i in range(len(a) - n + 1))


def quote_found(quote: str, material_norm: str) -> bool:
    """The whole quote (at least 4 characters: 「收到」「好的」 are everywhere), or a run of at least 8 of its
    characters, is in the material (spaces and punctuation aside)."""
    q = _norm(quote)
    if len(q) < 4 or not material_norm:
        return False
    if q in material_norm:
        return True
    return len(q) >= 8 and any(q[i:i + 8] in material_norm for i in range(len(q) - 7))


def apply_review(root: Path, reviews: list[Any], day: str, bundle_md: str = "", legacy_done: list[Any] | None = None) -> dict[str, Any]:
    """Apply the organizer's verdict on each item still on the list.

    done    + its quote found in the day's material, not money or a promise, not undone by the person -> closed (ai)
            otherwise -> "looks done" (#可能办完了), with the grounds in 💬
    maybe   -> looks done (only when the organizer really cannot tell)
    drop    + its quote found in the day's material (what someone said or what changed), not money or a promise,
              not undone by the person, not handed to an AI -> put away as not needed (ai, can be undone)
            money or a promise -> looks done, 💬 "还要做吗：…" (only the person puts those away)
            handed to an AI -> stays with it, the reason in 💬 (whoever does it closes it)
            undone by the person before, or nothing in the material shows it -> left as it is, nobody is asked
    waiting -> #在等;       open -> the 💬 is updated (and an item that only looked done goes back on the list)
    `legacy_done` (the older `todos_done`): a "done" without a quote.
    """
    out: dict[str, Any] = {"closed": [], "maybe": [], "updated": [], "unknown": [], "reviewed": []}
    hay = _norm(material_text(bundle_md))
    rows: list[dict[str, Any]] = []
    for rv in reviews or []:
        if isinstance(rv, dict) and str(rv.get("id") or "").strip():
            rows.append({"ref": str(rv["id"]).strip(), "verdict": str(rv.get("verdict") or "").strip().lower(),
                         "note": str(rv.get("note") or ""), "quote": str(rv.get("quote") or ""), "source": str(rv.get("source") or ""),
                         "money": rv.get("money_or_promise") is True})
    for ref in legacy_done or []:
        if str(ref).strip():
            rows.append({"ref": str(ref).strip(), "verdict": "done", "note": "", "quote": "", "source": "", "legacy": True})
    if not rows or not _todos_file(root).is_file():
        out["unknown"] = [r["ref"] for r in rows]
        return out

    with _editing(root) as sh:
        for r in rows:
            hits, status = _match(sh.all(), r["ref"], HANGING) if r.get("legacy") else (sh.by_id(r["ref"], HANGING), "")
            if not hits:
                if not sh.by_id(r["ref"]) or status == "ambiguous":
                    out["unknown"].append(r["ref"])
                out["reviewed"].append(r["ref"])
                continue
            for it in hits:
                out["reviewed"].append(it["id"])
                if r.get("money") and not it["money_or_promise"]:
                    # an older item that is money or a promise to someone: from now on only the person closes it
                    it["money_or_promise"] = it["money_tag"] = True
                    if it not in sh.added:
                        sh.touched[it["line"]] = it
                v = r["verdict"]
                note = _dated_note(r["note"], day)
                if v == "done":
                    found = bool(r["quote"]) and quote_found(r["quote"], hay)
                    guard = _user_guard(sh.history(it["id"]))
                    if found and not it["money_or_promise"] and not guard:
                        why = " ".join(x for x in (r["source"], f"「{r['quote'].strip()}」") if x)
                        sh.change(it, "done", by="ai", why=why, on=day, note=note or None)
                        out["closed"].append({"id": it["id"], "text": it["text"], "how": "ai", "why": why})
                        continue
                    reason = ("钱或答应别人的事，要你自己点" if it["money_or_promise"] else
                              "你撤销过，要你自己点" if guard else
                              "素材里没找到这句原话" if r["quote"] else "没给出素材里的原话")
                    grounds = note or _dated_note(" ".join(x for x in (r["source"], r["quote"]) if x), day) or _dated_note("整理时看着像办完了", day)
                    was = it["state"]
                    sh.change(it, "maybe", by="ai", why=f"{grounds}（{reason}）", note=grounds)
                    if was != "maybe":
                        out["maybe"].append({"id": it["id"], "text": it["text"], "why": grounds, "reason": reason,
                                             "money_or_promise": it["money_or_promise"]})
                elif v == "drop" and not it["money_or_promise"]:
                    # the organizer judged it no longer needed: put it away when the material shows it (the person can
                    # undo it), rather than handing the person a question to judge it all over again. Nothing in the
                    # material, or the person already said it is still needed: it stays as it is, nobody asked.
                    # "No news" never shows it: silence says nothing about whether a thing still needs doing.
                    # stricter than done: the whole sentence, word for word (a true half and an invented half is not
                    # it), and not the words the item was first asked in (the request is no sign it is off)
                    q = _norm(r["quote"])
                    found = len(q) >= 4 and q in hay and not _shares_run(q, _norm(display_text(it["text"])), 8)
                    if found and it["state"] == "ai":
                        sh.change(it, None, by="ai", why=note, note=note or None)     # whoever does it reads why first
                    elif found and not _user_guard(sh.history(it["id"])):
                        why = " ".join(x for x in (r["note"].strip(), r["source"], f"「{r['quote'].strip()}」") if x)
                        sh.change(it, "dropped", by="ai", why=why, on=day, note=note or _dated_note(why, day))
                        out["closed"].append({"id": it["id"], "text": it["text"], "how": "ai", "why": why, "state": "dropped"})
                elif v in ("maybe", "drop"):
                    grounds = note or _dated_note("整理时看着像办完了", day)
                    if v == "drop":
                        grounds = _dated_note("还要做吗：" + (r["note"].strip() or "好像不用做了"), day)
                    was = it["state"]
                    sh.change(it, "maybe", by="ai", why=grounds, note=grounds)
                    if was != "maybe":
                        out["maybe"].append({"id": it["id"], "text": it["text"], "why": grounds, "reason": "",
                                             "money_or_promise": it["money_or_promise"]})
                elif v == "waiting":
                    if sh.change(it, "waiting", by="ai", why=note or "在等别人", note=note or None):
                        out["updated"].append({"id": it["id"], "text": it["text"], "state": "waiting"})
                else:   # open, or a verdict it does not know: nothing closes, the latest word is kept
                    back = "open" if it["state"] == "maybe" and v == "open" else None
                    if sh.change(it, back, by="ai", why=note or "还没办完", note=note or None):
                        out["updated"].append({"id": it["id"], "text": it["text"], "state": it["state"]})
    return out


def auto_confirm(root: Path, today: str | None = None) -> list[dict[str, Any]]:
    """"Looks done" left alone for `todos.auto_confirm_days` days (0 = never) is put away as done. Money and
    promises, and anything the person once said was not done, always wait for the person."""
    days = _todos_cfg()["auto_confirm_days"]
    today = today or _today()
    if days <= 0 or not _todos_file(root).is_file():
        return []
    due = [t for t in pending_todos(root, today) if t["state"] == "maybe" and not t["money_or_promise"] and not t["user_guard"]
           and t["maybe_since"] and _days_between(t["maybe_since"], today) >= days]
    if not due:
        return []
    closed = []
    with _editing(root) as sh:
        for t in due:
            for it in sh.by_id(t["id"], ("maybe",)):
                why = f"{days} 天没点，自动收起了" + (f"（依据：{it['note']}）" if it["note"] else "")
                if sh.change(it, "done", by="auto", why=why, on=today):
                    closed.append({"id": it["id"], "text": it["text"], "how": "auto", "why": why})
    return closed


# ---------------------------------------------------------------------------------------
# Taps on the phone (files/todo/marks.jsonl, pulled by the background tick)
# ---------------------------------------------------------------------------------------
_SRC_CN = {"me": "手机「我的」页", "notif": "手机上的提醒", "widget": "桌面小组件"}


def read_marks(path: Path) -> list[dict[str, Any]]:
    out = []
    raw = _read_raw(path)
    for line in raw.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("mark") and obj.get("id") and obj.get("action"):
            out.append(obj)
    return out


def marks_applied() -> list[str]:
    try:
        from daily_pilot.config import load_state

        got = load_state().get("todo_marks_applied") or []
        return [str(x) for x in got] if isinstance(got, list) else []
    except Exception:
        return []


def apply_marks(root: Path, marks: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply the person's taps in order, each one once (by its `mark`). The person's word wins over the
    organizer's. A number not on the list is skipped and noted in the log."""
    out: dict[str, Any] = {"applied": [], "not_found": [], "changed": [], "already_known": 0}
    if not any(str(m.get("mark")) not in set(marks_applied()) for m in marks):
        out["already_known"] = len(marks)
        return out

    def when(m: dict[str, Any]) -> float:
        try:
            return float(m.get("at") or 0)
        except (TypeError, ValueError):
            return 0.0

    new_ids: list[str] = []
    with _locked():                                   # another pull may be applying the same taps right now
        known = marks_applied()
        seen = set(known)
        fresh = sorted(enumerate(m for m in marks if str(m.get("mark")) not in seen), key=lambda im: (when(im[1]), im[0]))
        out["already_known"] = len(marks) - len(fresh)
        sh = _Sheet(root)
        for _, m in fresh:
            mark, tid, action = str(m["mark"]), str(m["id"]).strip(), str(m["action"]).strip().lower()
            if mark in seen:
                continue
            seen.add(mark)
            new_ids.append(mark)
            ts = when(m)
            stamp = datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts) if ts > 0 else datetime.now()
            day, at = stamp.strftime("%Y-%m-%d"), stamp.strftime("%Y-%m-%d %H:%M")
            why = f"{_SRC_CN.get(str(m.get('src') or ''), '手机上')}点了「{ACTION_CN.get(action, action)}」"
            hits = sh.by_id(tid)
            out["applied"].append(mark)
            if not hits:
                sh.note_missing(tid, why + "，单子上没有这个编号", str(m.get("text") or ""))
                out["not_found"].append(tid)
                continue
            for it in hits:
                old = it["state"]
                if action == "undo":
                    ok = _undo(sh, it, why, at)
                elif action in ACTIONS:
                    ok = sh.change(it, ACTIONS[action], by="user", why=why, on=day, at=at)
                else:
                    ok = False
                if ok and old != it["state"]:
                    out["changed"].append({"id": it["id"], "text": it["text"], "from": old, "to": it["state"]})
        sh.save()
        try:
            from daily_pilot.config import update_state

            update_state(todo_marks_applied=(known + new_ids)[-MARKS_KEPT:])
        except Exception:
            pass
    return out


# ---------------------------------------------------------------------------------------
# What the phone gets: story/todos.json
# ---------------------------------------------------------------------------------------
STATE_ORDER = {"maybe": 0, "open": 1, "waiting": 2, "ai": 3}


def _said_received() -> list[str]:
    """What was said on the phone (「说一句」) and has been taken here: the phone deletes those lines."""
    try:
        from daily_pilot.config import load_config
        from daily_pilot.record import said

        return said.received_ids(Path(load_config()["paths"]["data_dir"]).expanduser())
    except Exception:
        return []


def todos_json(root: Path, today: str | None = None) -> dict[str, Any]:
    today = today or _today()
    cfg = _todos_cfg()
    everything = read_todos(root)
    hanging = _enrich([t for t in everything if t["state"] in HANGING], root, today)
    hanging.sort(key=lambda t: (STATE_ORDER.get(t["state"], 9), t["due"] or "9999-99-99", -int(t["day"].replace("-", "")), t["line"]))

    def short(text: str) -> str:
        s = display_text(text)
        return s if len(s) <= 200 else s[:199] + "…"

    items = [{
        "id": t["id"], "text": short(t["text"]), "day": t["day"], "age_days": t["age_days"], "state": t["state"],
        "due": t["due"], "who": t["waits_on"], "note": t["note"], "why": t["note"] if t["state"] == "maybe" else "",
        "money_or_promise": bool(t["money_or_promise"]), "stale": bool(t["stale"]), "maybe_since": t["maybe_since"],
        # "looks done" that will not be put away by itself (see auto_confirm): the phone must not promise it
        "no_auto": t["state"] == "maybe" and (bool(t["money_or_promise"]) or bool(t["user_guard"]) or not t["maybe_since"]
                                              or not cfg["auto_confirm_days"]),
    } for t in hanging]

    log = read_log(root)
    since = (date.fromisoformat(today) - timedelta(days=3)).isoformat()
    closed = []
    for t in everything:
        if t["state"] not in CLOSED:
            continue
        last = _last_close(log.get(t["id"], []))
        when = max(t["closed_on"] or "", last["day"] if last else "")    # catching up an old day closes things today
        if since <= when <= today:
            closed.append((when, t, last))
    closed.sort(key=lambda x: (x[0], x[1]["line"]), reverse=True)
    recent = []
    for when, t, last in closed:
        recent.append({"id": t["id"], "text": short(t["text"]), "state": t["state"], "how": last["by"] if last else "",
                       "on": when, "why": last["why"] if last else "", "back": _undo_to(log.get(t["id"], [])),
                       "money_or_promise": bool(t["money_or_promise"])})

    body: dict[str, Any] = {
        "schema": 1,
        "auto_confirm_days": cfg["auto_confirm_days"],
        "counts": counts(hanging),
        "items": items,
        "recent_closed": recent,
        "marks_applied": marks_applied()[-500:],
        "said_received": _said_received(),
    }
    rev = hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:8]
    return {"schema": 1, "updated": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "rev": rev, **{k: v for k, v in body.items() if k != "schema"}}


# ---------------------------------------------------------------------------------------
# How this person likes their days told
# ---------------------------------------------------------------------------------------
def _prefs_file(root: Path) -> Path:
    return root / "wiki" / "preferences.md"


def _pref_lines(raw: str) -> list[tuple[int, str]]:
    return [(i, ln[2:].strip()) for i, ln in enumerate(raw.removeprefix("\ufeff").splitlines()) if ln.startswith("- ") and ln[2:].strip()]


def read_prefs(root: Path) -> list[str]:
    f = _prefs_file(root)
    if not f.is_file():
        return []
    return [value for _, value in _pref_lines(f.read_text(encoding="utf-8"))]


def add_pref(root: Path, text: str) -> dict[str, Any]:
    text = " ".join(str(text).split())
    if not text:
        return {"ok": False, "error": "偏好内容是空的"}
    f = _prefs_file(root)
    with _locked():
        before = _original(f)
        body = before.decode("utf-8") if before is not None else PREFS_HEADER
        prefs = [value for _, value in _pref_lines(body)]
        if text not in prefs:
            newline = "\r\n" if "\r\n" in body else "\n"
            if body and not body.endswith(("\r", "\n")):
                body += newline
            _write_atomic(f, body + f"- {text}" + newline, before=before)
            prefs.append(text)
    return {"ok": True, "preferences": prefs, "file": str(f)}


def remove_pref(root: Path, index: int) -> dict[str, Any]:
    f = _prefs_file(root)
    with _locked():
        before = _original(f)
        body = (before or b"").decode("utf-8")
        rows = _pref_lines(body)
        prefs = [value for _, value in rows]
        if not 1 <= index <= len(prefs):
            return {"ok": False, "error": f"没有第 {index} 条", "preferences": prefs}
        gone = prefs.pop(index - 1)
        bom = "\ufeff" if body.startswith("\ufeff") else ""
        lines = body.removeprefix(bom).splitlines(keepends=True)
        del lines[rows[index - 1][0]]
        _write_atomic(f, bom + "".join(lines), before=before)
    return {"ok": True, "removed": gone, "preferences": prefs}


# ---------------------------------------------------------------------------------------
# What happened lately
# ---------------------------------------------------------------------------------------
def recent_days(root: Path, day: str, n: int = 7) -> list[dict[str, str]]:
    d = root / "story" / "data"
    if not d.is_dir():
        return []
    out: list[dict[str, str]] = []
    for p in sorted(d.glob("????-??-??.json")):
        if p.stem >= day:
            continue
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({
            "date": p.stem,
            "title": str(s.get("title", "")),
            "mood": str(s.get("mood", "") or ""),
            "highlight": str(s.get("highlight", "") or ""),
            "closing": str(s.get("closing", "") or ""),
            "people": "、".join(str(x.get("name", "")) for x in (s.get("people") or [])[:6] if isinstance(x, dict)),
        })
    return out[-n:]


CONTEXT_KEYS = ("id", "day", "text", "age_days", "state", "due", "waits_on", "people", "note", "money_or_promise",
                "stale", "quiet_days", "maybe_since")


def context(root: Path, day: str) -> dict[str, Any]:
    """Everything the organizer should have in mind before writing `day`. `open_todos` is the whole list of
    what is still on it (every state), so each one gets a verdict and nothing is written down twice."""
    return {
        "preferences": read_prefs(root),
        "recent_days": recent_days(root, day),
        "open_todos": [{k: t[k] for k in CONTEXT_KEYS} for t in pending_todos(root, day)],
        "stale_days": _todos_cfg()["stale_days"],
    }


_GROUPS = (("open", "还要用户自己做的"), ("waiting", "在等别人的（不算用户的待办）"), ("ai", "交给 AI 的（不算用户的待办）"),
           ("maybe", "看着已经办完、等用户点一下的"))


def _todo_row(t: dict[str, Any]) -> str:
    bits = [f"{t['day']} 记下" + (f"，已经 {t['age_days']} 天" if t["age_days"] >= 1 else "（今天）")]
    if t.get("due"):
        bits.append(f"期限 {t['due']}")
    if t["state"] == "waiting" and t.get("waits_on"):
        bits.append(f"等 {t['waits_on']}")
    elif t.get("people"):
        bits.append("相关的人：" + "、".join(t["people"]))
    if t.get("note"):
        bits.append(("依据：" if t["state"] == "maybe" else "最新进展：") + t["note"])
    if t.get("stale"):
        bits.append(f"{t['quiet_days']} 天没有任何进展")
    if t.get("money_or_promise"):
        bits.append("钱或答应别人的事（只有用户自己能关）")
    return f"- [{t['id']}] {t['text']}（" + "；".join(bits) + "）"


def context_md(ctx: dict[str, Any]) -> list[str]:
    """The same, as the first section of the day's material (plain Markdown the AI reads first)."""
    prefs, days, todos = ctx.get("preferences") or [], ctx.get("recent_days") or [], ctx.get("open_todos") or []
    if not (prefs or days or todos):
        return []
    md = ["## 前情提要（写今天之前先看）", ""]
    if prefs:
        md.append("### 这位用户对整理的要求（照做）")
        md.extend(f"- {p}" for p in prefs)
        md.append("")
    if days:
        md.append("### 最近几天")
        for d in days:
            bits = [f"《{d['title']}》" if d["title"] else "", f"心情：{d['mood']}" if d["mood"] else "",
                    f"高光：{d['highlight']}" if d["highlight"] else "", f"结尾：{d['closing']}" if d["closing"] else "",
                    f"来往的人：{d['people']}" if d["people"] else ""]
            md.append(f"- {d['date']} " + "；".join(b for b in bits if b))
        md.append("")
    if todos:
        md.append(f"### 挂着的事（{len(todos)} 件，全部列出；方括号里是编号）")
        for state, label in _GROUPS:
            rows = [t for t in todos if t.get("state", "open") == state]
            if rows:
                md.append(f"{label}（{len(rows)} 件）：")
                md.extend(_todo_row(t) for t in rows)
        md.append("")
        stale = int(ctx.get("stale_days") or STALE_DAYS)
        md.append(
            "用法：上面**每一件**都要在 `todos_review` 里给一个结论，一件都不能漏："
            "`done` 办完了、`maybe` 可能办完了、`open` 还没办完、`waiting` 在等别人、`drop` 好像不用做了。"
            "有新进展就写进 `note`（一句话），没有就留空。判 `done` 要把素材里能证明它办了的那句原话抄进 `quote`、"
            "出处写进 `source`（比如「微信 李姐 12-05 14:02」）：程序会去素材里核对，对不上的、钱进出的、用户答应别人的事，"
            "都只会放进「可能办完了」等用户点一下。自己判断，不要把事推回给用户：只有真看不出、又要紧的才判 `maybe`，在 `note` 里写清为什么。"
            "判 `drop` 和判 `done` 一样，要把素材里看得出不用做了的那句原话（谁说取消了、什么改了）抄进 `quote`、出处写进 `source`、"
            "理由写进 `note`：程序核对得上就替用户收掉、用户可以撤销；核对不上的原样留着，不会去问用户。"
            "「没动静」「一直没提」不是不用做的证据。钱进出的、答应别人的事判 `drop` 只会问用户一句。"
            f"挂了 {stale} 天以上没进展的：看得出已经不用做的判 `drop` 写理由，看不出的判 `open`，不要每天问用户「还要做吗」。"
            "💬 里写着「你点了撤销」的，是用户说过还要做的，别再判 `drop`。"
            "下面「待办的后续」是每件事相关的人这几天的往来，判之前先看。"
        )
        md.append("记新待办之前先对一遍这张单子：同一件事换了说法、换了人称，都算已经在上面，写进它的 `todos_review`，不要再记成新的。"
                  "今天的故事可以接上前几天（「昨天说要发的报表，今天发了」）。")
    else:
        md.append("今天的故事可以接上前几天（「昨天说要发的报表，今天发了」）。")
    md.append("")
    return md
