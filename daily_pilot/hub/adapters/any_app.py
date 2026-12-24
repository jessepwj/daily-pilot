"""Any AI chat app, through its window.

Driver looks at one app's window and acts on it; AnyAppAdapter gives the Hub the same functions the four built-in
adapters have. What the controls are for comes from hub/uimap.py plus the app's profile (hub/agents/<app>.json).

Every step has a second way: a button that ignores a press is clicked, a text box that ignores typing is pasted into,
a send button that cannot be told apart is replaced by Return. What worked is remembered per app and tried first.
A message is only called sent when the text box let go of it, and nothing is typed into a conversation that could not
be shown to be the right one.
"""

from __future__ import annotations

import contextlib
import difflib
import functools
import itertools
import json
import os
import re
import secrets
import threading
import time
from collections import Counter, OrderedDict, deque
from typing import Any, Callable, Iterator, NamedTuple

from daily_pilot.config import atomic_write_text, home_dir
from daily_pilot.hub import apps, ax_bridge, focus, images, ui_bridge, uimap
from daily_pilot.hub.models import (
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_RUNNING,
    STATUS_WAITING_USER,
    make_message,
    make_session,
    make_step,
    model_name,
    now_ms,
    slice_messages,
)
from daily_pilot.hub.uimap import Message, UIMap, norm, squash

_NOT_SHOWN = {"user_active": "电脑正有人在用，没有切到这个对话", "screen_locked": "电脑锁屏了，切不到这个对话"}  # there is nothing to send later
_LOOK_AGAIN = "没认出来，可以让电脑上的 AI 按说明修（docs/ANY_AGENT.md）"
_UNSURE = "没确认这条发没发出去，先看一眼对话再决定要不要重发"
_BLANK_S = 7.0  # the phone gives up on an answer after twelve
_STILL_AT_IT_S = 180.0  # so long a conversation out of sight counts as answering after it was last seen to
_HANDS_ON_S = 5.0  # somebody who touched the computer that recently, with this app in front, is not to have it switched under their hands
_RUN = secrets.token_hex(4)  # Driver.visit counts anew in every run
_PICTURE = re.compile(r"\.(?:png|jpe?g|webp|gif|heic|bmp)\b|图片|照片|截图|附件|\b(?:image|picture|photo|screenshot|attachment)\b", re.I)
_TAKE_OUT = re.compile(r"^(?:[×✕✖xX]|关闭|移除|删除|清除|remove|delete|clear|close|dismiss)$", re.I)
_UNSEEN = ("", "", 0, 0)  # among what came with a picture: nothing that was surely one


class Trouble(Exception):
    """Something the user should hear about. Nothing was sent unless the code says submit_unconfirmed."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code
        self.text = text
        self.more: dict[str, Any] = {}

    def answer(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.text, **{k: v for k, v in self.more.items() if v}}


class Learned:
    """What worked in each app, kept between runs: {"send": "button" | "return" | ..., "empty": [placeholders]}."""

    _lock = threading.Lock()

    def __init__(self, slug: str) -> None:
        self.slug = slug
        self.path = home_dir() / "cache" / "hub" / "learned.json"
        self.data = self._all().get(slug) or {}

    def _all(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def put(self, key: str, value: Any) -> None:
        if self.data.get(key) == value:
            return
        with self._lock:
            every = self._all()
            self.data = {**(every.get(self.slug) or {}), key: value}
            every[self.slug] = self.data
            with contextlib.suppress(OSError):  # a virus scanner may have it open; it is learned again next time
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(self.path, json.dumps(every, ensure_ascii=False, indent=1))


def _same_text(want: str, got: str) -> bool:
    """Rich text boxes turn "- " into a bullet or a link into a chip; that is still my text."""
    a, b = squash(want), squash(uimap.UPLOAD.sub(" ", got))
    if a == b:
        return True
    a, b = re.sub(r"[^\w]+", "", a), re.sub(r"[^\w]+", "", b)
    if not a:
        return False
    return a == b or (len(a) > 12 and difflib.SequenceMatcher(None, a[:3000], b[:3000], autojunk=False).ratio() > 0.93)


@functools.lru_cache(maxsize=4096)
def _bare(text: str) -> str:
    """The words alone: the same whether read off a window or out of a file with Markdown in it, half drawn or done."""
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)|(?<=\])\([^)]*\)|^\s*(?:[-*+•·]|\d{1,3}[.)、])\s+|^\s*\[已附图片\]", "", uimap.UPLOAD.sub(" ", text), flags=re.M)
    return re.sub(r"[\W_]+", "", s)[:160] or squash(text)[:160]


def _said(messages: list[Message]) -> list[tuple[str, str]]:
    return [(x.role, _bare(x.markdown[:1200])) for x in messages if x.markdown.strip()]


class Seen(NamedTuple):
    """What a conversation said when it was last read: it is told again by that."""

    said: list[tuple[str, str]]
    writing: bool = False  # its last answer was not finished
    visit: int = 0  # Driver.visit at that moment; 0 when it was not read off the window


def _turns(said: list[tuple[str, str]]) -> list[tuple[str, list[str]]]:
    """What the user said, each time with the answers that followed."""
    out: list[tuple[str, list[str]]] = []
    for role, text in said:
        if role == "user":
            out.append((text, []))
        elif out:
            out[-1][1].append(text)
    return out


def _same_chat(old: Seen, new: list[tuple[str, str]], up: bool = False) -> bool | None:
    """Are these the messages of one conversation, read at two moments? None: cannot tell, so act on neither.

    In between, the last answer may have grown, more may have followed, and what is far up may be gone. What the user said
    is not enough: a task that runs every day, or an app that names a conversation by its first words, makes many that
    begin alike. So the answers have to agree as well. One that was still being written may have been drawn anew when it was
    done, and then it takes an earlier answer to tell this from a conversation that only begins alike. Where nothing speaks
    against it, two words the user said prove little ("hi", "go on"), unless the end is the same too. up: the page is
    scrolled up, so its end may be out of sight."""
    if not old.said:
        return False
    if not new:
        return None
    a, b = _turns(old.said), _turns(new)
    alone = not a or not b  # an app that does not show who said what
    if alone:
        a, b = ([(t, []) for _, t in x] for x in (old.said, new))
    unsure = False
    for d in range(len(a) - 1, -len(b), -1):  # b[j] is a[j + d]
        same_end = anew = False
        vouch = 0  # texts of some length that are the same and not merely what the user asked
        for j in range(max(0, -d), min(len(b), len(a) - d)):
            (x, was), (y, now) = a[j + d], b[j]
            last = j + d == len(a) - 1
            p, q = "".join(was), "".join(now)
            if last and old.writing:
                anew = not (y.startswith(x) if alone else p.startswith(q) or q.startswith(p))
            elif not (p.startswith(q) or q.startswith(p) or was[-1] == now[-1]):
                break  # (the last words alone are the same when the steps before them were folded away)
            anew = anew or (last and p != "" and not q and not up)  # its answer is gone: being drawn, or the same question asked elsewhere
            if x != y and not (alone and last and (old.writing or y.startswith(x))):
                break
            vouch += not last and len(x if alone else min(p, q, key=len)) >= 12
            same_end = last and not alone and (not p or (q != "" and not (old.writing and not q.startswith(p))))
        else:
            if (up or len(b) >= len(a) - d) and (same_end or sum(len(a[j + d][0]) for j in range(max(0, -d), min(len(b), len(a) - d))) >= 12):
                if not anew or vouch >= (2 if alone else 1):  # (alone: one of them may be the question)
                    return True
            unsure = True
    return None if unsure else False


_NTH_ID = re.compile(r"‖\d+$")


def _ids(key: str) -> Iterator[str]:
    """The ids of the first, the second, … conversation that goes by this name."""
    yield key
    for n in itertools.count(2):
        yield f"{key}‖{n}"


def _twins(key: str, keys: set[str]) -> int:
    """How many conversations go by this name; the second is called "name#2" (uimap.analyse)."""
    name = re.sub(r"#\d+$", "", key)
    return sum(1 for k in keys if re.sub(r"#\d+$", "", k) == name)


class Driver:
    """One app's window."""

    def __init__(self, app: apps.App) -> None:
        self.app = app
        self.learned = Learned(app.slug)
        self.sent: deque[str] = deque(maxlen=400)  # what I said, here or in what was read before: known again by its words
        self.lock = threading.RLock()
        self.minimized = False
        self._profile: dict[str, Any] = {}
        self._stamp: tuple | None = None
        self._last: tuple[float, UIMap] | None = None
        self._revived = False  # it was minimized, and is shown because of us
        self._revived_at = 0.0
        self._read_at = 0.0
        self._bare = -1e9  # when it was last found to have nothing of a chat, after waiting for it
        self._odd: set[str] = set()  # what is not recognized in this window, after looking twice
        self._tail = ("", 0.0)  # the end of the conversation, and when it last changed
        self._stop_at = -1e9  # when a stop button was last seen
        self._via, self._pid = "", None
        self._stop_seen = False  # after a message of mine, so it can be trusted
        self._moved = False  # show() had to change the conversation on screen
        self._was: tuple[str, Seen, set[str]] = ("", Seen([]), set())  # the conversation on screen when it was last known, and the list
        self.visit = 1  # how many conversations have come on screen so far, see _follow
        self._on: tuple[str, Seen] = ("", Seen([]))  # the one there now, as of the last look
        self._empty_at = 0.0  # since when nothing is said there any more
        self._put = ""  # my last message
        self._left = ""  # one of mine that did not go out and could not be taken back out of the box
        self._stood = ""  # what was in the box before my message; perhaps only its hint
        self.renamed: dict[str, str] = {}  # id -> id: many apps name a conversation after its first answer
        self.on_rename: Callable[[str, str, str, str], None] = lambda old, new, was, now: None
        self._stop_missed = 0
        self._took = 0.0  # seconds the last look took: a long conversation in an old Electron app needs several
        self._log: tuple[str, str, int, int] = ("", "", 0, 0)  # path, role, left edge and width of a long conversation

    @property
    def profile(self) -> dict[str, Any]:
        stamp = apps.stamp(self.app.slug)
        if stamp != self._stamp:
            self._profile, self._stamp = apps.load_profile(self.app.slug), stamp
        return self._profile

    # ---- looking

    def raw(self, leave: str = "") -> dict[str, Any]:
        t = ui_bridge.tree(self.app.bundle, via=self._via, leave=leave)
        if self._via and t.get("ok") and t.get("pid") != self._pid:
            t = ui_bridge.tree(self.app.bundle)  # started anew, perhaps updated
        if not t.get("ok"):
            code = str(t.get("code") or "ax_failed")
            text = {
                "app_not_running": f"电脑上没有打开 {self.app.name}",
                "window_not_found": f"{self.app.name} 的窗口关了",
                "ax_not_trusted": "电脑没给「辅助功能」权限，看不到窗口内容",
                "ax_timeout": f"{self.app.name} 没有响应",
                "app_hung": f"电脑上的 {self.app.name} 卡住了，没有响应。等它恢复，或者在电脑上重新打开它",
                "empty_tree": f"{self.app.name} 不开放界面内容，只能用「看桌面」",
                "window_covered": f"电脑上的 {self.app.name} 被别的窗口完全盖住了，电脑正有人在用，先没动它",
            }.get(code) or str(t.get("error") or "读不到窗口")
            raise Trouble(code, text)
        self.minimized = bool(t.get("minimized"))
        if t.get("pid") != self._pid:
            self._bare, self._odd = -1e9, set()
        self._via, self._pid = str(t.get("via") or ""), t.get("pid")
        return t

    def _seen(self, messages: bool) -> UIMap:
        """The window, once something of a chat is on it. Right after a start, or after hours of being minimized, it fills
        up bit by bit for some seconds, and only while it is shown. One that has none of it (signing in, settings) is not
        waited for every time."""
        end = time.monotonic() + _BLANK_S
        while True:
            start = time.monotonic()
            t = self.raw()
            m = uimap.analyse(t, app=self.app.name, profile=self.profile, sent=self.sent, messages=messages, on=self.learned.get("on", ""))
            now = time.monotonic()
            self._took = now - start
            if m.composer is not None or m.new is not None or m.rows or m.messages:
                self._bare = -1e9
                return m
            if now > end or now - self._bare < 90.0:
                self._bare = max(self._bare, now if now > end else -1e9)
                if uimap.blank(t):
                    raise Trouble("still_blank", f"电脑上的 {self.app.name} 窗口还是空白的，可能刚启动，过几秒再试")
                return m
            if self.minimized:
                self._unfold()
            time.sleep(0.4)

    def _until(self, m: UIMap, there: Callable[[UIMap], Any], wait_s: float = 3.0) -> UIMap:
        """Before saying that something is missing: it may only not be drawn yet."""
        end = time.monotonic() + wait_s
        while not there(m) and time.monotonic() < end:
            time.sleep(0.4)
            m = self.look()
        return m

    def _lacks(self, m: UIMap, code: str, why: str) -> Trouble:
        """Why something is not there: nobody has signed in at the computer, or it was not recognized."""
        if any(p["part"] == "login" for p in m.problems):
            return Trouble("signed_out", f"电脑上的 {self.app.name} 停在登录页，先在电脑上登录")
        return Trouble(code, f"{self.app.name} {why}")

    def _without_log(self) -> UIMap | None:
        """The window but for the messages, when these are many and still where they were."""
        path, role, x, w = self._log
        if not path:
            return None
        m = uimap.analyse(self.raw(path), app=self.app.name, profile=self.profile, messages=False, on=self.learned.get("on", ""))
        log = m.root.at(path) if m.root is not None else None
        if m.composer is None or log is None or log.role != role or log.kids or abs(log.x - x) > 40 or abs(log.w - w) > 40:
            self._log = ("", "", 0, 0)
            return None
        return m

    def look(self, max_age: float = 0.0, *, messages: bool = True) -> UIMap:
        """max_age: how old an answer may be. Asking a big window without a break would leave the app no time to work."""
        with self.lock:
            start = time.monotonic()
            if self._last and max_age and start - self._last[0] < max(max_age, 2.0 * self._took):
                return self._last[1]
            m = None if messages else self._without_log()
            if m is None:
                m = self._seen(messages)
                log = m.transcript
                if messages:
                    self._log = (log.path(), log.role, log.x, log.w) if log is not None and sum(1 for _ in log.below()) > 150 else ("", "", 0, 0)
            if m.stop is None:
                m.stop = self._known_stop(m)
            elif not self.learned.get("stop"):
                self.learned.put("stop", {"named": True})
            if m.stop is not None:
                self._stop_at = time.monotonic()
                if any(r.current and r.status == "running" for r in m.rows):
                    self.learned.put("rows_tell", True)  # its list says so too, also when the button is out of sight
            if messages:
                self._get_to_know(m)
                last = m.messages[-1] if m.messages else None
                tail = f"{last.markdown[-400:]}\0{last.steps[-1:]}" if last else self._tail[0]
                # What was written last still stands there, also when the steps before it were folded away.
                end = re.sub(r"[\W_]+", "", self._tail[0].partition("\0")[0])[-10:]
                goes_on = last is not None and len(end) >= 8 and end in re.sub(r"[\W_]+", "", last.markdown)
                if tail != self._tail[0]:
                    self._tail = (tail, time.monotonic() if self._tail[0] else -1e9)  # nothing is known at first sight
                now = Seen(_said(m.messages), m.stop is not None or m.working or time.monotonic() - self._tail[1] < 4.0)
                self._place(m, now)
                self._follow(m, now, goes_on)
                self._last = (time.monotonic(), m)
            return m

    def _get_to_know(self, m: UIMap) -> None:
        """What one page tells about the others of this app."""
        how, reads = m.how.get("user"), self.learned.get("reads")
        if how and reads != "surely":  # by a name or a class; the place of a bubble may fail for a long message
            self.learned.put("reads", "surely" if how in ("profile", "word", "class") else "mostly")
        elif not reads and not m.messages:
            m.messages = m.greeting  # perhaps a conversation that is not recognized as one: rather show it than nothing
        elif reads:
            m.problems = [p for p in m.problems if p["part"] != "user"]  # what I said is out of sight
        if m.how.get("composer") == "chat":
            self.learned.put("box", [m.composer.role, m.composer.cls])

    def knows_box(self, m: UIMap) -> bool:
        """Is this the box messages are written in? One without a name, a class or a chat's buttons beside it could be
        anything, unless a message went out of it before or a conversation stood right above it."""
        if m.composer is None or m.how.get("composer") != "shape" or self.learned.get("send"):
            return m.composer is not None
        role, cls = self.learned.get("box") or ("", "")
        return role == m.composer.role and (cls == m.composer.cls or bool(set(cls.split()) & set(m.composer.cls.split())))

    def sure(self, m: UIMap) -> UIMap:
        """The same window, once it is certain that what is not recognized in it is not merely still to come."""
        def odd(m: UIMap) -> set[str]:
            return {p["part"] for p in m.problems} - self._odd

        if odd(m):
            with self.lock:
                m = self._until(m, lambda m: not odd(m))
                self._odd |= odd(m)
        return m

    def busy(self, m: UIMap) -> bool:
        """Is it answering? The stop button says so. An app in which none was ever seen is answering while its text grows."""
        if m.stop is not None:
            return True
        now = time.monotonic()
        if not self.learned.get("stop") or self.draft(m):
            # With text in the box, many apps show "send" where the stop button would be. The mark in the list goes away
            # some seconds later than the button, so it is only asked here.
            cur = m.current()
            if cur is not None and self.learned.get("rows_tell"):
                return cur.status == "running"
            return m.working or now - self._tail[1] < 4.0
        if now - self._stop_at < max(2.0, 2.0 * self._took) or now - self._tail[1] < max(1.5, 1.5 * self._took):
            # Caught between two drawings? "Finished" is only said when the button stays away and nothing more is written.
            while time.monotonic() < now + 1.0:
                time.sleep(0.25)
                m = self.look()
                if m.stop is not None:
                    return True
            self._stop_at = -1e9
            return time.monotonic() - self._tail[1] < 1.2
        return False

    @staticmethod
    def _looks(m: UIMap, b: uimap.Node) -> dict[str, Any]:
        """What tells one nameless button by the text box from the others."""
        c = m.composer or b
        return {"role": b.role, "class": b.cls[:200], "name": b.label[:40], "x": c.right - b.x, "y": b.y - c.y - c.h}

    def _known_stop(self, m: UIMap) -> uimap.Node | None:
        want = self.learned.get("stop") or {}
        if "role" not in want or (want.get("empty") and (m.composer is None or squash(m.composer.value))):
            return None
        for b in m.near:
            got = self._looks(m, b)
            if all(got[k] == want[k] for k in ("role", "class", "name")) and abs(got["x"] - want["x"]) < 40 and abs(got["y"] - want["y"]) < 60 and not b.flags & uimap.DISABLED:
                return b
        return None

    def _learn_stop(self, before: UIMap, send: uimap.Node | None) -> None:
        """Right after sending, a button that was not there before, where the send button was, stops the answer. What was
        learned wrongly, or before an update, is forgotten when it fails to show up twice."""
        if self._stop_seen:
            return
        asleep = {(b.role, b.cls, b.label): bool(b.flags & uimap.DISABLED) for b in before.near}
        awake = 0
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            m = self.look(messages=False)
            if m.stop is not None:
                self._stop_seen = True
                return
            for b in m.near:
                if b.flags & uimap.DISABLED or (send is not None and (abs(b.x - send.x) >= 44 or abs(b.y - send.y) >= 60)):
                    continue
                who = (b.role, b.cls, b.label)
                if who not in asleep and (send is None or who[1:] != (send.cls, send.label)):
                    self.learned.put("stop", self._looks(m, b))
                elif asleep.get(who) and not before.draft and m.composer is not None and not squash(m.composer.value):
                    # Nothing tells it from the send button, but that one sleeps while there is nothing to send.
                    awake += 1
                    if awake < 2:
                        continue
                    self.learned.put("stop", {**self._looks(m, b), "empty": True})
                else:
                    continue
                self._stop_seen = True
                return
            time.sleep(0.2)
        self._stop_missed += 1
        if self.learned.get("stop") and self._stop_missed >= 2:
            self.learned.put("stop", None)

    def _place(self, m: UIMap, seen: Seen) -> None:
        """Which conversation is on screen. An app that does not mark it in its list, or has given it a new name on the page
        and not yet in the list, is still at the one last known, as long as its messages are there. One that goes on under
        another name was renamed."""
        now = seen.said
        keys = {r.key for r in m.rows}
        was, said, before = self._was
        cur = m.current()
        if was and keys:
            fresh = [r for r in m.rows if r.key not in before]
            new = cur or (fresh[0] if len(fresh) == 1 else None)
            if was in keys and cur is None and _same_chat(said, now):
                cur = next(r for r in m.rows if r.key == was)
                cur.current = True
            elif new is not None and new.key not in before and _twins(was, keys) < _twins(was, before) and _same_chat(said, now):
                self.rename(was, new.key)
                cur = new
                cur.current = True
        if cur is not None and now:
            self._was = (cur.key, seen, keys)

    def _follow(self, m: UIMap, now: Seen, goes_on: bool) -> None:
        """Count the conversations that come on screen. Looked at every second or so, one that merely goes on is told from
        another one even where a later look could not, as with my first message on an empty page. A message that had to
        wait goes by this in an app that does not say which conversation is open. goes_on: its last words are still there."""
        cur = m.current()
        key, keys = cur.key if cur else "", {r.key for r in m.rows}
        before, was = self._on
        if was.said and not now.said:
            self._empty_at = self._empty_at or time.monotonic()
            if time.monotonic() - self._empty_at < 1.5:
                return  # perhaps only between two drawings
        self._empty_at = 0.0
        if before and key and key != before and before in keys:
            same: bool | None = False  # its list says so, whatever there is to read
        elif was.said and now.said:
            same = _same_chat(was, now.said, m.scrolled_up)
            if same is None:
                same = goes_on or (key != "" and key == before and _twins(key, keys) < 2)
        else:
            same = was.said == now.said or (not was.said and bool(self._put) and now.said[0][1] == self._put)
        self.visit += not same
        self._on = (key, now)

    def rename(self, old: str, new: str) -> None:
        """old, new: what the list calls it. The phone goes on knowing it by the id it had."""
        was = self.sid(old)
        now = next(s for s in _ids(new) if s not in self.renamed or self._id_now(s) == was)  # it may get back a name it once had
        self.renamed.pop(now, None)
        self.renamed[was] = now
        self.on_rename(old, new, was, now)

    def _id_now(self, sid: str) -> str:
        for _ in range(9):
            sid = self.renamed.get(sid, sid)
        return sid

    def key(self, sid: str) -> str:
        """The list entry behind an id the phone knows, perhaps from before it got its present name."""
        return _NTH_ID.sub("", self._id_now(sid))

    def sid(self, key: str) -> str:
        """The id for the phone. "New chat" was one conversation, then another and is now a third: they must not share it."""
        return next(s for s in _ids(key) if s not in self.renamed)

    def settle(self, m: UIMap, row: uimap.Row) -> UIMap:
        """This conversation is on screen, though the app does not say so: keep it in mind."""
        next((r for r in m.rows if r.key == row.key), row).current = True
        self._was = (row.key, Seen(_said(m.messages), m.stop is not None or m.working), {r.key for r in m.rows})
        return m

    def _changed(self) -> None:
        self._last = None

    def wake(self) -> None:
        """The phone is reading a minimized window, whose contents stand still: show it, unless somebody sits at the
        computer. rest() minimizes it again."""
        self._read_at = time.monotonic()
        if not self.minimized or float(ui_bridge.presence().get("idleSeconds") or 0.0) < focus.ALONE_S:
            return
        self._unfold(0.0)

    def _unfold(self, ago_s: float = 60.0) -> None:
        """Show a minimized window, behind all others and without focus. ago_s: as if last read that long ago, so that
        rest() minimizes it again soon; nobody may be reading."""
        if ui_bridge.live(self.app.bundle, True) and not self._revived:
            self._revived, self._revived_at = True, time.monotonic()
        self._read_at = max(self._read_at, time.monotonic() - ago_s)
        self._changed()

    def rest(self, idle_s: float = 90.0) -> None:
        if not self._revived or time.monotonic() - self._read_at <= idle_s or not self.lock.acquire(blocking=False):
            return  # (held: something is being sent there right now)
        try:
            self._revived = False
            p = ui_bridge.presence()
            if (p.get("frontmost") or {}).get("bundleId") == self.app.bundle or float(p.get("idleSeconds") or 0.0) < time.monotonic() - self._revived_at:
                return  # somebody has been at the computer since, and may be using it
            ui_bridge.live(self.app.bundle, False)
            self._changed()
        finally:
            self.lock.release()

    def _alive(self, m: UIMap) -> UIMap:
        """Before acting: a minimized window neither shows what was typed nor whether it went out."""
        if not self.minimized:
            return m
        self._unfold()
        return self.look()

    # ---- acting

    def _act(self, op: str, node: uimap.Node, **kw: Any) -> dict[str, Any]:
        self._changed()
        res = ui_bridge.act(self.app.bundle, op, {**node.ref(), "via": self._via}, **kw)
        if res.get("code") in focus.HOLD_REASONS:
            raise Trouble(str(res["code"]), focus.HOLD_REASONS[str(res["code"])])
        return res

    @staticmethod
    def shows(m: UIMap, key: str, title: str) -> bool:
        """Whether the conversation on screen is this one. By its name alone only when no other one has that name."""
        cur = m.current()
        same = [r for r in m.rows if norm(r.title) == norm(title or key)]
        if cur is not None:
            return cur.key == key or (not any(r.key == key for r in m.rows) and bool(title) and same == [cur])
        if m.url and key == m.url:
            return True
        return bool(title or key) and norm(m.title) == norm(title or key) and len(same) <= 1

    def show(self, key: str, title: str = "", known: Seen | None = None, *, search: bool = True) -> UIMap:
        """Bring a conversation on screen (inside the app; the app itself stays where it is). known: what was read there
        before, which tells it again when it got another name while nobody looked. search: of several with one name, open
        each to find it; not to be done for the sake of a mere look."""
        start = time.monotonic()
        m = self.look()
        self._moved = False
        while True:
            if not key or self.shows(m, key, title) or self.still_shows(known):
                return m
            row = self._row(m, key, title)
            if row is not None and (m.messages or self._was[0] != key):
                break
            if time.monotonic() - start > (0.8 if m.rows else 4.0):
                break
            time.sleep(0.3)  # caught between two drawings, perhaps, or the list is not there yet
            m = self.look()
        if row is None and known and m.current() is not None and _same_chat(known, _said(m.messages)):
            if norm(m.current().title) != norm(title):
                self.rename(key, m.current().key)
            return m
        twins = row is None and bool(title) and any(norm(r.title) == norm(title) for r in m.rows)
        if twins and not search:
            raise Trouble("wrong_conversation", self._which(title))
        if row is None and not twins:
            raise self._lacks(m, "not_listed", "的列表里找不到这个对话，先在电脑上点开它一次")
        p = ui_bridge.presence()
        if (p.get("frontmost") or {}).get("bundleId") == self.app.bundle and float(p.get("idleSeconds") or 0.0) < _HANDS_ON_S:
            raise Trouble("user_active", focus.HOLD_REASONS["user_active"])  # what is typed there would go on in another conversation
        self._moved = True
        if row is None:
            got = self._twin(m, title, known)
            if got is None:
                raise Trouble("wrong_conversation", self._which(title))
            return self._settled(got)
        m = self._alive(m)
        row = self._row(m, row.key, row.title) or row
        if m.current() is not None or not m.messages or len(m.rows) < 2:
            got = self._open(m, row)
        else:
            got = self._open(m, row, ("press",), 1.6 + self._took)
            if got is None:
                # The list marks nothing, and nothing changed: it may have been there already. Going elsewhere and
                # coming back tells.
                away = self._open(self.look(), next(r for r in m.rows if r.key != row.key), ("press",), 2.5)
                got = self._open(away or self.look(), row, ("press", "click") if away else ("click",))
        if got is None:
            raise Trouble("not_displayed", f"没能在 {self.app.name} 里切到「{row.title}」，为免发错对话没有继续")
        return self._settled(got)

    def _settled(self, m: UIMap) -> UIMap:
        """It has only just come on screen, so that its end is another one than before is no sign of being written."""
        self._tail = (self._tail[0], -1e9)
        return m

    @property
    def on_screen(self) -> Seen:
        """What the conversation there said when it was last looked at."""
        return self._on[1]._replace(visit=self.visit)

    def still_shows(self, known: Seen | None) -> bool:
        """It never left the screen since it was read, whatever its name and its place in the list may be by now. Where there
        was nothing to read, that is known only of an app that otherwise shows its messages."""
        if known is None or known.visit != self.visit or self._empty_at:
            return False
        return bool(known.said) or (not self._on[0] and bool(self.learned.get("reads")))

    def _which(self, title: str) -> str:
        return f"{self.app.name} 里有几个都叫「{title}」，分不清是哪个，没有动。先在电脑上给它改个名"

    def _twin(self, m: UIMap, title: str, known: Seen | None) -> UIMap | None:
        """Several go by this name: the one in which what was last read stands, if that is only one. Each is opened to see.
        One whose entry does not answer shows what stood there before, and then there are two that fit."""
        if known is None or not known.said:
            return None
        hits: list[uimap.Row] = []
        for r in [r for r in m.rows if norm(r.title) == norm(title)][:8]:
            m = self._read_row(r)
            if _same_chat(known, _said(m.messages), m.scrolled_up):
                hits.append(r)
        if len(hits) != 1:
            return None
        m = self._read_row(hits[0])
        return self.settle(m, hits[0]) if _same_chat(known, _said(m.messages), m.scrolled_up) else None

    def _read_row(self, row: uimap.Row) -> UIMap:
        """Press one entry of the list and see what the page says once it has come to rest. Its contents are all that is
        told by this, not that they are those of the entry."""
        m = self.look()
        cur, was = m.current(), self._page(m)
        if cur is not None and cur.key == row.key:
            return self._drawn(m)
        self._act("press", (self._row(m, row.key, row.title) or row).node)
        end, last = time.monotonic() + 2.2 + self._took, was
        while time.monotonic() < end:
            time.sleep(0.3)
            m = self.look()
            now = self._page(m)
            if m.messages and now == last and (now != was or self.shows(m, row.key, row.title)):
                break
            last = now
        return self._arrived(m)

    def _drawn(self, m: UIMap) -> UIMap:
        """An entry lights up in the list before its messages are there."""
        return m if m.messages else self._until(m, lambda m: m.messages, 2.0)

    def _check(self, m: UIMap, key: str, known: Seen | None, *, sure: bool = True) -> UIMap:
        """The conversation on screen has to be the one meant, also where the app does not say which it is, or where another
        one has the same name. known: what was last read there. sure: not to be able to tell counts as another one."""
        cur = m.current()
        if self.still_shows(known):
            return m
        if not key:
            if known is None:
                return m
        elif cur is None:
            return m  # by the name on the page, which no other one has
        else:
            by_name = (cur.key if cur.key == key else key).startswith(cur.title)  # not by a number of its own
            if not by_name or (cur.key == key and sum(1 for r in m.rows if norm(r.title) == norm(cur.title)) < 2):
                return m
        end, known = time.monotonic() + 1.6, known or Seen([])
        while True:
            now = _said(m.messages)
            same = known.said == now or _same_chat(known, now, m.scrolled_up)
            if same or (same is None and not sure):
                return m
            if same is False or time.monotonic() > end:
                break
            time.sleep(0.3)  # perhaps it is only being drawn
            m = self.look()
        if key and cur is not None:
            got = self._twin(m, cur.title, known)  # its place in the list, which is all that tells them apart, has changed
            if got is not None:
                return self._settled(got)
            raise Trouble("wrong_conversation", self._which(cur.title))
        raise Trouble("wrong_conversation", f"电脑上的 {self.app.name} 已经换到别的对话了，没有动。先看一眼现在是哪个")

    @staticmethod
    def _row(m: UIMap, key: str, title: str) -> uimap.Row | None:
        same = [r for r in m.rows if r.key == key] or [r for r in m.rows if title and norm(r.title) == norm(title)]
        return same[0] if len(same) == 1 else None

    def _open(self, m: UIMap, row: uimap.Row, ops: tuple[str, ...] = ("press", "click"), wait_s: float = 3.5) -> UIMap | None:
        """Press a list entry. None when nothing shows that it opened."""
        before, title = Seen(_said(m.messages), m.stop is not None or m.working), m.title
        for op in ops:
            row = self._row(m, row.key, row.title) or row
            looks = row.node.cls.split()
            if not self._act(op, row.node).get("ok"):
                continue
            own = ""
            start = time.monotonic()
            while time.monotonic() - start < wait_s:
                time.sleep(0.2)
                m = self.look()
                if self.shows(m, row.key, row.title):
                    return self._arrived(m)
                if m.current() is not None:
                    continue
                if m.title not in ("", title) and m.title != own:
                    # Some have another name for it on the page than in the list: believed once it stays, unless it is
                    # what another one is called.
                    own = "" if any(norm(r.title) == norm(m.title) for r in m.rows) else m.title
                    continue
                # Some apps never say which entry is open: other messages than before are proof enough, and so is a page
                # that stays empty. More of the same only means that the old one is still being answered.
                if (m.messages and _same_chat(before, _said(m.messages)) is False) or (before.said and not m.messages and time.monotonic() - start > 1.3):
                    self._learn_mark(m, row, looks)
                    return self._arrived(self.settle(m, row))
        return None

    def _arrived(self, m: UIMap) -> UIMap:
        """Another conversation is on screen because I went there, however much it looks like the one before."""
        cur = m.current()
        self.visit += 1
        self._on, self._empty_at = (cur.key if cur else "", Seen(_said(m.messages), m.stop is not None or m.working)), 0.0
        return m

    def _learn_mark(self, m: UIMap, row: uimap.Row, looks: list[str]) -> None:
        """How this app's list shows which entry is open: a word in its class that it did not have before, and no other has."""
        now = self._row(m, row.key, row.title)
        mark = uimap.own_class(m.rows, now) if now is not None else ""
        if mark and mark not in looks:
            self.learned.put("on", mark)

    def draft(self, m: UIMap) -> str:
        """What somebody typed and did not send. Some apps show the hint of an empty box as its text; _put_back finds out."""
        d = m.draft
        return "" if squash(d) in [self._left, *(squash(x) for x in self.learned.get("empty", []))] else d

    def _being_written(self) -> bool:
        """Is somebody writing in this very box? A draft in a conversation that was not on screen, or behind another app,
        is not being written right now: it steps aside for the message and comes back."""
        if self._moved:
            return False
        p = ui_bridge.presence()
        front = str((p.get("frontmost") or {}).get("bundleId") or "")
        return front == self.app.bundle and float(p.get("idleSeconds") or 0.0) < 45.0

    def _writing(self, m: UIMap) -> bool:
        """Is it answering in a conversation that may have come on screen just now?"""
        end = time.monotonic() + (1.5 if self._moved else 0.0)
        self._settled(m) if self._moved else None
        while m.stop is None and time.monotonic() < end:
            time.sleep(0.5)
            m = self.look()
        return self.busy(m)

    def _tags(self, m: UIMap) -> bool:
        """Is there more in the text box than text: a picture, a file or a mention, drawn as a little tag among the words?"""
        draft = squash(self.draft(m))
        return bool(draft) and any(squash(n.label) and squash(n.label) in draft for n in m.composer.below("button", "menubutton", "link", "image"))

    def deliver(
        self, text: str, *, key: str = "", title: str = "", images: list[str] | None = None, force: bool = False, known: Seen | None = None,
        wait_turn: bool = False, ready: Callable[[UIMap], None] | None = None,
    ) -> dict[str, Any]:
        """Type a message into a conversation and send it. known: what the phone last read there. wait_turn: not while it
        answers. ready: called with the right conversation on screen, before anything is typed."""
        with self.lock:
            m = self._alive(self.show(key, title, known))
            m = self._check(m, key, known)
            if key or (known is not None and known.said):
                m = self._drawn(m)
            if wait_turn and self._writing(m):
                raise Trouble("still_running", "它还在回复，等这轮结束再发")
            m = self._until(m, lambda m: m.composer)
            if m.composer is None:
                raise self._lacks(m, "no_composer", f"的输入框{_LOOK_AGAIN}")
            if not self.knows_box(m):
                raise Trouble("unsure_composer", f"不确定 {self.app.name} 的哪个框是用来发消息的，为免打错地方没有发。{_LOOK_AGAIN}")
            if m.attached or self._tags(m):  # also when it is wanted now: they would go along or be lost, and nobody can put that right
                raise Trouble("draft_files", f"电脑的 {self.app.name} 输入框里放着没发的图片或文件，先在电脑上发掉或拿掉再发")
            draft = self.draft(m)
            if draft and not force and self._being_written():
                raise Trouble("draft_protected", focus.HOLD_REASONS["draft_protected"])
            if ready is not None:
                ready(m)
            before = m
            self._stood = squash(m.composer.value)
            warnings: list[str] = []
            used = False  # did the box take my words in place of what stood there?
            pics, was = Counter(), None  # what came with the pictures, and what was there before them
            try:
                if text or (images and draft):
                    self._fill(m.composer, text)  # without a text of mine: what stands there would go out along with the picture
                    used = bool(text)
                if images:
                    was = self._around(self.look(messages=False), text)
                    pics = self._attach(images, text, was, before)
                self._put = _said([Message("user", text)])[0][1] if text.strip() else ""
                how = self._submit(before, text, pics)
            except Trouble as t:
                if t.code == "switched":
                    t.code, self._left = "wrong_conversation", squash(text)  # it may still stand there, and is no draft of theirs
                elif t.code != "submit_unconfirmed":
                    warnings.append(self._clear(text, was, draft, before))
                if draft:
                    warnings.append(self._put_back(draft, used, before))
                t.more["warning"] = "；".join(w for w in warnings if w)
                raise
            if images:
                warnings.append(self._went_along(pics))
            if draft:
                warnings.append(self._put_back(draft, used, before))
            self.sent.append(text)
            warning = "；".join(w for w in warnings if w)
            return {"ok": True, "transport": "any_app", "how": how, "queued": False, "status": STATUS_RUNNING, **({"warning": warning} if warning else {})}

    def _fill(self, box: uimap.Node, text: str) -> None:
        res = self._act("fill", box, text=text)
        if not res.get("ok") and not (res.get("code") == "fill_failed" and _same_text(text, str(res.get("value") or ""))):
            raise Trouble(str(res.get("code") or "fill_failed"), str(res.get("error") or "文字没有填进输入框"))

    def _holds(self, m: UIMap, text: str, pics: Counter | None = None, *, alone: bool = True) -> bool:
        """Do my words stand in the text box? alone: and none but these. pics: what came with the pictures, perhaps a tag among
        them. What stood there before is gone by now, unless it was the hint of an empty box: some show it on every empty line."""
        mine, got = squash(text), squash(m.composer.value) if m.composer is not None else ""
        if got == self._stood != mine:
            return False
        others = [x for x in (*(name for _, name, *_ in pics or ()), self._stood) if x]
        if mine in got:
            rest = got.replace(mine, "", 1)
            for x in others:
                rest = rest.replace(x, "")
            if not rest or not alone:
                return True
        for x in others:
            if x not in mine:
                got = got.replace(x, "")
        probe = _bare(text[:400])[:24]
        return _same_text(text, got) or (len(probe) == 24 and probe in _bare(got[:400]))

    def _still_there(self, before: UIMap, now: UIMap) -> None:
        """Somebody may open another conversation while a message is being put in, and must not find it there."""
        a, b = before.current(), now.current()
        if a is not None and b is not None:
            gone = a.key != b.key and any(r.key == a.key for r in now.rows)
        else:
            gone = bool(before.title and now.title) and norm(before.title) != norm(now.title) and any(norm(r.title) == norm(now.title) for r in now.rows)
        if gone:
            raise Trouble("switched", f"正要发的时候，电脑上的 {self.app.name} 换到了别的对话，没有发。原来那个对话的输入框里可能还留着这句话")

    @staticmethod
    def _around(m: UIMap, text: str = "") -> Counter:
        """What there is in and about the text box, my own words aside: (kind, name, width, height), each so many times."""
        c = m.composer
        if c is None:
            return Counter()
        mine, frame = squash(text), m.root.box() if m.root is not None else (0, 0, 0, 0)
        area = uimap.composer_area(c, max(1, frame[3] - frame[1]))

        def says(n: uimap.Node) -> str:
            s = squash(n.value if n.kind == "input" else n.label)
            return (s.replace(mine, "") if mine else s)[:60]

        return Counter((n.kind, says(n), n.w, n.h) for n in [area, *area.below()])

    def _attach(self, images: list[str], text: str, was: Counter, before: UIMap) -> Counter:
        """Paste pictures into the text box, behind the words: in some apps a picture is a tag among them, and filling in a
        text would take it out again. was: what there was before. Returns what can be seen of them there; nothing else tells
        that they went in."""
        m = self.look(messages=False)
        if m.composer is None:
            raise self._lacks(m, "no_composer", f"的输入框{_LOOK_AGAIN}")
        self._still_there(before, m)
        if not self._act("images", m.composer, images=images, timeout=20.0).get("ok"):
            raise Trouble("image_failed", f"图片没能贴进 {self.app.name}")
        end, last, again = time.monotonic() + 6.0, Counter(), bool(text)
        while True:
            time.sleep(0.4)
            m = self.look(messages=False)
            self._still_there(before, m)
            new = self._around(m, text) - was
            late = time.monotonic() > end
            if new and (new == last or late):
                if not text or self._holds(m, text, new):
                    if not self._pictures(new) and sum(h for *_, h in new) - sum(h for *_, h in was - self._around(m, text)) < 16:
                        new[_UNSEEN] = 1  # something has changed there, and that is all one can say
                    return new
                if not again or late or m.composer is None:
                    raise Trouble("image_failed", f"图片贴进 {self.app.name} 以后，文字不见了，没有发")
                self._fill(m.composer, text)  # it put the picture in the place of the words
                again, new = False, Counter()
            elif late:
                raise Trouble("image_failed", f"没看到图片出现在 {self.app.name} 的输入框里，没有发。它可能还在那里，到电脑上看一眼")
            last = new

    @staticmethod
    def _pictures(pics: Counter) -> Counter:
        """Those of the controls that came with a picture which cannot be anything else."""
        return Counter({k: n for k, n in pics.items() if k[0] == "image" or (k[0] in ("button", "link", "menubutton") and _PICTURE.search(k[1]))})

    def _went_along(self, pics: Counter) -> str:
        """The words are gone from the box; are the pictures? Returns what to tell the user if not, or when nobody saw them."""
        sure = self._pictures(pics)
        for _ in range(6):
            try:
                if not sure or not sure & self._around(self.look(messages=False)):
                    break
            except Trouble:
                return ""
            time.sleep(0.4)
        else:
            return f"文字发出去了，图片好像还留在电脑的 {self.app.name} 输入框里，看一眼"
        return "没看清图片有没有一起发出去，看一眼对话里有没有图" if _UNSEEN in pics else ""

    def _clear(self, text: str, was: Counter | None, draft: str, before: UIMap) -> str:
        """Nothing was sent: do not leave my text or pictures behind in somebody's text box. was: what there was before the
        pictures, if any were pasted. draft: the words that stood there, and perhaps still do. Returns what to tell the user
        when that did not work, else ""."""
        probe, pics = squash(text)[:24], Counter()

        def mine(m: UIMap) -> bool:
            c = m.composer
            if c is None:
                return False
            words = squash(c.value)
            return (probe != "" and probe in words and words != squash(draft)) or any(self._of_picture(n, pics) for n in c.below("button", "link", "image"))

        try:
            if was is not None:
                time.sleep(0.5)  # one may still be on its way in
            m = self.look(messages=False)
            try:
                self._still_there(before, m)
            except Trouble:  # what stands in the box now is theirs
                self._left = squash(text)
                return f"电脑上的 {self.app.name} 换到了别的对话，这句话可能还留在原来那个对话的输入框里"
            pics = self._around(m, text) - was if was is not None else pics
            try:
                if mine(m):
                    self._act("fill", m.composer, text="")
                    m = self.look(messages=False)
                for _ in range(8):
                    out = m.attached or [n for n in m.near if _TAKE_OUT.match(n.label.strip()) and self._of_picture(n, pics)]
                    if not out or not self._act("press", out[0]).get("ok"):
                        break
                    time.sleep(0.15)
                    m = self.look(messages=False)
            except Trouble:  # somebody is at the computer by now
                m = self.look(messages=False)
            left = mine(m)
            self._left = squash(m.composer.value) if left and m.composer is not None else ""
            if left or self._pictures(pics) & self._around(m):
                return f"没发出去的内容还留在电脑的 {self.app.name} 输入框里，得去清掉"
        except Trouble:
            pass
        return ""

    def _put_back(self, draft: str, used: bool, before: UIMap) -> str:
        """Give the box its text back. used: my words had taken its place. Returns what to tell the user when that did not
        work, else ""."""
        mine = False
        for _ in range(6):
            try:
                m = self.look(messages=False)
                try:
                    self._still_there(before, m)
                except Trouble:
                    break  # this is the box of another conversation
                there = squash(m.composer.value) if m.composer is not None else None
                if there == squash(draft):
                    if used and not mine:  # it is back without my doing: that was no draft but the hint of an empty box
                        self.learned.put("empty", [*self.learned.get("empty", []), draft][-6:])
                    return ""
                if there == "" or (there is not None and not mine):
                    mine = bool(self._act("fill", m.composer, text=draft).get("ok")) or mine
                elif there:
                    break  # somebody is writing something else by now
            except Trouble:
                pass
            time.sleep(0.4)  # and it has to stay: some apps empty the box once more when they are done
        return ax_bridge.keep_draft(draft)

    def _gone(self, text: str, before: UIMap, wait_s: float, pics: Counter) -> bool | None:
        """True: the text box let go of the message. False: it is still in there. None: cannot tell. pics: what was seen of
        the pictures in the box; without a text they are what has to go."""
        probe = squash(text)
        held = self._pictures(pics) or pics
        deadline = time.monotonic() + wait_s
        last: bool | None = None
        while True:
            m = self.look(messages=False)
            more = False  # somebody goes on writing there, or the box has got another hint
            if m.composer is None:
                last = None
            elif probe and not self._holds(m, text, pics, alone=False):
                return True
            elif not probe and held and not held & self._around(m):
                return True
            elif m.stop is not None and before.stop is None:
                return True
            else:
                last = False if probe or held else None
                more = probe != "" and not self._holds(m, text, pics)
            if time.monotonic() > deadline:
                break
            time.sleep(0.15)
        if more:
            raise Trouble("submit_unconfirmed", _UNSURE)  # another try might send what they wrote
        if last is None and not probe and len(self.look().messages) > len(before.messages):
            return True  # a picture is not always known for one, but there is something new in the conversation
        return last

    @staticmethod
    def _of_picture(b: uimap.Node, pics: Counter) -> bool:
        """Is this one of the controls that came with a picture: itself, or what takes it out again?"""
        return pics[(b.kind, squash(b.label)[:60], b.w, b.h)] > 0 and (b.kind == "image" or bool(_PICTURE.search(b.label) or _TAKE_OUT.match(b.label.strip())))

    def _send_button(self, before: UIMap, now: UIMap, pics: Counter) -> uimap.Node | None:
        if now.send is not None:
            return now.send
        # The one button by the text box that came to life when there was something to send.
        words = uimap.Words(self.profile.get("words"))
        old = {(b.role, b.label, b.w): b.flags & uimap.DISABLED for b in before.near}
        fresh = [
            b
            for b in now.near
            if not b.flags & uimap.DISABLED
            and not self._of_picture(b, pics)
            and old.get((b.role, b.label, b.w), 1)
            and b is not now.stop
            and b is not now.model
            and not any(words(k, b.label) for k in ("voice", "attach", "stop", "nav", "new", "other_action"))
        ]
        return max(fresh, key=lambda b: (b.x, b.order), default=None)

    def _last_button(self, m: UIMap, pics: Counter) -> uimap.Node | None:
        """When no button is known to send and Return does not either: the last one on the right, unless its name says that it
        does something else."""
        words = uimap.Words(self.profile.get("words"))
        c = m.composer
        left = [
            b
            for b in m.near
            if not b.flags & uimap.DISABLED and b is not m.stop and b is not m.model and b not in m.attached and not self._of_picture(b, pics)
            and b.x + b.w / 2 > c.x + c.w / 2 and len(b.label) <= 12 and not words.other(b.label, "send", "composer")
        ]
        return max(left, key=lambda b: (b.right, b.order), default=None)

    def _submit(self, before: UIMap, text: str, pics: Counter) -> str:
        time.sleep(0.12)
        now = self.look(messages=False)
        deadline = time.monotonic() + (12.0 if pics else 1.2)
        button = self._send_button(before, now, pics)
        while button is None or button.flags & uimap.DISABLED or (text and not self._holds(now, text, pics)):
            # Uploads finish and buttons wake up a moment after the text is in.
            if time.monotonic() > deadline:
                break
            time.sleep(0.2)
            now = self.look(messages=False)
            button = self._send_button(before, now, pics)
        self._still_there(before, now)
        if now.composer is not None and text and not self._holds(now, text, pics):
            raise Trouble("fill_failed", f"刚填进 {self.app.name} 输入框的文字不见了，没有发")
        ways = ["button", "return", "mod+return", "click"]
        if button is None or button.kind not in ("button", "menubutton"):
            ways = ["return", "mod+return", "button", "click"]  # a bare box with an arrow in it rarely answers a press
        first = str(self.profile.get("send") or self.learned.get("send") or "")
        ways.sort(key=lambda w: w != first)
        asked = False  # pressed, and not yet seen that it is still in the box
        try:
            for way in ways:
                now = self.look(messages=False)
                self._still_there(before, now)
                button = self._send_button(before, now, pics)
                if button is None and now.composer is not None and way in ("button", "click"):
                    button = self._last_button(now, pics)
                if now.composer is None:
                    raise Trouble("submit_unconfirmed", _UNSURE)
                if way in ("button", "click"):
                    if button is None or button.flags & uimap.DISABLED:
                        continue
                    res = self._act("press" if way == "button" else "click", button)
                else:
                    res = self._act("key", now.composer, key="return" if way == "return" else "cmd+return")
                asked = True
                if not res.get("ok"):
                    continue
                # A slow app must not be asked twice: after a real press give it time before trying another way.
                gone = self._gone(text, before, 3.0 if way == "button" else 1.6, pics)
                if gone:
                    self.learned.put("send", way)
                    self._learn_stop(before, button)
                    return way
                if gone is None and not text:
                    raise Trouble("submit_unconfirmed", _UNSURE)  # the next way might press "stop"
                asked = gone is None
            if self._gone(text, before, 0.0, pics) is False:
                raise Trouble("submit_failed", f"{self.app.name} 的发送按钮{_LOOK_AGAIN}")
        except Trouble as t:
            if not asked or t.code == "submit_failed":
                raise
            raise Trouble("submit_unconfirmed", _UNSURE) from t
        raise Trouble("submit_unconfirmed", _UNSURE)

    def stop(self, key: str = "", title: str = "", known: Seen | None = None, ended: Callable[[], bool] | None = None) -> dict[str, Any]:
        """ended: whether the app's own record says that the answer is over, for one that keeps a record."""
        with self.lock:
            m = self._check(self._alive(self.show(key, title, known)), key, known, sure=False)
            draft, aside = self.draft(m), False
            if m.stop is None and draft and self.busy(m):
                if self._being_written():
                    raise Trouble("draft_protected", focus.HOLD_REASONS["draft_protected"])
                self._act("fill", m.composer, text="")
                for _ in range(6):
                    m = self.look()
                    aside = aside or self.draft(m) != draft
                    if m.stop is not None:
                        break
                    time.sleep(0.15)
            try:
                return self._press_stop(m, bool(draft) and not aside, ended)
            finally:
                if aside:
                    self._put_back(draft, False, m)

    def _press_stop(self, m: UIMap, had_draft: bool, ended: Callable[[], bool] | None) -> dict[str, Any]:
        if m.stop is None:
            return {"ok": False, "code": "not_generating", "error": "现在没有在回复"}
        then = [squash(x.markdown) for x in m.messages if x.role == "user"]
        for op in ("press", "press", "click"):
            if m.stop is None:
                break
            self._act(op, m.stop)  # a page that is just being redrawn may lose a press
            pressed = time.monotonic()
            deadline = pressed + 1.4
            while time.monotonic() < deadline + (0.0 if m.stop else 3.0 + 3.0 * self._took):  # what it had ready may still be written
                time.sleep(0.2)
                m = self.look(messages=False)
                back = self.draft(m)
                if back and not had_draft and squash(back) in [squash(x) for x in self.sent]:
                    # Stopped before any answer, some apps put the message back into the box; it belongs on the phone, unless
                    # the conversation goes on showing it.
                    self._act("fill", m.composer, text="", front=False)
                    asked, back_ = [squash(x.markdown) for x in self.look().messages if x.role == "user"], squash(back)
                    # Counted: the same words may have been said before ("go on"), and those are still there.
                    stays = asked and back_ in asked[-1] and sum(back_ in x for x in asked) >= sum(back_ in x for x in then)
                    return {"ok": True, "stopped": True, **({} if stays else {"withdrawn": back})}
                # Over, or just caught between two drawings? To tell from the window takes a second or two, so the record is
                # asked first. Even then: a message that comes back takes a moment to be there.
                t = time.monotonic() - pressed
                if m.stop is None and (t > 0.8 if ended and ended() else (ended is None or t > 1.4) and not self.busy(m)):
                    self._tail = (self._tail[0], -1e9)
                    return {"ok": True, "stopped": True}
        return {"ok": False, "code": "stop_failed", "error": "点了停止，它还在回复"}

    def new_chat(self) -> UIMap:
        """Bring up an empty conversation. What is typed next goes into whatever is on screen, so it has to be shown that this
        is one, not merely that no message was recognized."""
        with self.lock:
            m = self._until(self._alive(self.look()), lambda m: m.new)
            if m.new is None:
                raise self._lacks(m, "no_new", f"的「新建对话」按钮{_LOOK_AGAIN}")
            self._was = ("", Seen([]), set())
            return self._arrived(self._empty_page(m))

    def _empty_page(self, m: UIMap) -> UIMap:
        known = self.learned.get("new")
        if self._empty(m):
            if self.learned.get("reads") == "surely":
                return m
            if known:  # the button works: if nothing comes of it, this is the page it gives
                got = self._press_new(m, (known,), 1.0)
                m = got or self.look()
                if got is not None or self._empty(m):
                    return m
            elif m.rows and not self.draft(m):
                # Is this an empty page, or a conversation that is not recognized as one? If the button brings it back from
                # elsewhere, it is an empty page. Pressing it right here would change nothing, and so tell nothing.
                got = self._and_back(m)
                if got is not None:
                    return got
                m = self.look()
        got = self._press_new(m)
        if got is not None:
            return got
        m = self.look()
        if m.new is None or not self._empty(m):
            raise Trouble("new_failed", f"点了 {self.app.name} 的「新建对话」，但没出现空白对话")
        if known or not (m.rows or m.greeting):
            return m  # the button works, so this is the page it gives; or there is no conversation yet
        got = self._and_back(m)
        if got is None:
            raise Trouble("new_unsure", f"点了 {self.app.name} 的「新建对话」，看不出是不是空白对话，为免发进已有的对话没有发。{_LOOK_AGAIN}")
        return got

    def _and_back(self, m: UIMap) -> UIMap | None:
        """Go to another conversation, and press "new" there."""
        for row in m.rows[:2]:
            if self._act("press", row.node).get("ok") and (away := self._changes(self._page(m), 2.5)) is not None:
                got = self._press_new(away)
                if got is not None:
                    return got
        return None

    def _press_new(self, m: UIMap, ops: tuple[str, ...] = ("press", "click"), wait_s: float = 3.0) -> UIMap | None:
        """None when no other page, and an empty one, came up."""
        was, said = self._page(m), Seen(_said(m.messages or m.greeting), m.stop is not None or m.working)
        for op in sorted(ops, key=lambda op: op != self.learned.get("new")):
            if m.new is None or not self._act(op, m.new).get("ok"):
                continue
            end = time.monotonic() + wait_s + self._took
            while time.monotonic() < end:
                time.sleep(0.25)
                m = self.look()
                if m.composer is None or not self._silent(m) or self._page(m) == was:
                    continue
                now = _said(m.messages or m.greeting)
                if said.said and now and _same_chat(said, now) is not False:
                    continue  # the same answer, grown a little
                self.learned.put("new", op)
                return m
        return None

    def _changes(self, was: tuple, wait_s: float) -> UIMap | None:
        end = time.monotonic() + wait_s + self._took
        while time.monotonic() < end:
            time.sleep(0.25)
            m = self.look()
            if self._page(m) != was:
                return m
        return None

    @staticmethod
    def _page(m: UIMap) -> tuple:
        cur = m.current()
        return m.title, m.url, cur.key if cur else "", [(x.role, x.markdown[:80]) for x in m.messages or m.greeting]

    @staticmethod
    def _silent(m: UIMap) -> bool:
        """Nothing was said on this page yet; at most there is a greeting."""
        return not any(x.role == "user" or x.steps for x in m.messages) and sum(len(x.markdown) for x in m.messages) < 600

    def _empty(self, m: UIMap) -> bool:
        """Does this look like a new conversation?"""
        cur = m.current()
        return self._silent(m) and (cur is None or bool(uimap.Words(self.profile.get("words"))("new", cur.title)))

    def press_label(self, key: str, title: str, label: str, known: Seen | None = None, asked: str | None = None) -> dict[str, Any]:
        """One of the app's own confirm buttons, only when the user tapped it on the phone, and only for what was asked
        there (asked) when the phone showed it."""
        with self.lock:
            m = self._alive(self._check(self.show(key, title, known), key, known))
            if asked is not None and m.asks != asked:
                was, m = m.asks, self._until(m, lambda _: False, 1.2)
                if not self._only_a_clock(asked, was, m.asks):
                    return {"ok": False, "code": "action_changed", "error": "电脑上问的已经是另一件事了，没有点。先看一眼现在问的是什么"}
            node = next((n for n in m.approvals if norm(n.label) == norm(label)), None)
            if node is None:
                return {"ok": False, "code": "action_gone", "error": "这个按钮已经不在了"}
            res = self._act("press", node)
            return {"ok": bool(res.get("ok")), "code": res.get("code", ""), "error": res.get("error", "")}

    @staticmethod
    def _only_a_clock(asked: str, was: str, now: str) -> bool:
        """The same question but for a number that goes on by itself, like "waiting for 12 s"."""
        a, b, c = (re.split(r"(\d+)", x) for x in (asked, was, now))
        return a[::2] == b[::2] == c[::2] and all(x == y or y != z for x, y, z in zip(a[1::2], b[1::2], c[1::2]))

    def models(self) -> list[str]:
        """Open the model menu once, read it, close it."""
        with self.lock:
            m = self._alive(self.look())
            if m.model is None:
                return []
            before = {(n.role, n.label) for n in m.root.below()} if m.root else set()
            if not self._act("press", m.model).get("ok"):
                return []
            time.sleep(0.45)
            now = self.look(messages=False)
            names = [n.label for n in self._menu(before, now)]
            box = now.composer or m.composer
            if box is not None:
                self._act("key", box, key="escape")
            return list(dict.fromkeys(names))

    @staticmethod
    def _menu(before: set[tuple[str, str]], now: UIMap) -> list[uimap.Node]:
        fresh = [n for n in now.root.below("menuitem", "tab", "item", "row", "check", "button") if (n.role, n.label) not in before and 1 < len(n.label) <= 80] if now.root else []
        items = [n for n in fresh if n.kind in ("menuitem", "tab", "item", "row", "check")] or fresh
        return [n for n in items if not n.flags & uimap.DISABLED]

    def set_model(self, want: str) -> bool:
        with self.lock:
            m = self._alive(self.look())
            if m.model is None:
                return False
            if norm(want) in norm(m.model.label):
                return True
            before = {(n.role, n.label) for n in m.root.below()} if m.root else set()
            if not self._act("press", m.model).get("ok"):
                return False
            time.sleep(0.45)
            now = self.look(messages=False)
            hits = [n for n in self._menu(before, now) if norm(n.label) == norm(want)] or [n for n in self._menu(before, now) if norm(n.label).startswith(norm(want))]
            if len(hits) != 1:
                box = now.composer or m.composer
                if box is not None:
                    self._act("key", box, key="escape")
                return False
            self._act("press", hits[0])
            time.sleep(0.4)
            m = self.look(messages=False)
            return m.model is not None and norm(want)[:14] in norm(m.model.label)


# ---- what was read before

def merge_history(old: list[Message], new: list[Message], *, at_end: bool = True) -> list[Message]:
    """Fit what is on screen now onto what was read earlier. Apps drop far-away messages from the window; numbering has
    to stay the same all the same. Where nothing fits, the conversation was replaced and starts over."""
    if not old or not new:
        return new or old

    a, b = ([(m.role, squash(m.markdown)) for m in x] for x in (old, new))
    ok, nk = ([(who, text or "\0".join(m.steps)) for (who, text), m in zip(k, x)] for k, x in ((a, old), (b, new)))

    def grew(p: tuple[str, str], q: tuple[str, str]) -> bool:
        (who, x), (now, y) = p, q
        return who == now and (y.startswith(x) or x.startswith(y) or (len(x) > 40 and (x in y or y in x)))

    def fitted(d: int) -> tuple[int, int, int, int]:
        n = min(len(ok) - d, len(nk))
        score = same = bad = 0
        for j in range(n):
            if ok[d + j] == nk[j]:
                same += 1
                score += 3
            elif grew(a[d + j], b[j]):
                score += 1
            else:
                bad += 1
                score -= 3
        return score, same, bad, n

    # Mostly it is the same page with a little more at its end: all but the last one as before, the later the better.
    best: tuple[int, int] | None = None
    for d in range(len(ok) - 2, -1, -1):  # new[0] is old[d]
        n = min(len(ok) - d, len(nk))
        if n > 1 and ok[d] == nk[0] and ok[d : d + n - 1] == nk[: n - 1] and (ok[d + n - 1] == nk[n - 1] or grew(a[d + n - 1], b[n - 1])):
            best = (0, d)
            break
    for d in range(len(ok)) if best is None else ():
        score, same, bad, n = fitted(d)
        if same + (n == 1 and score > 0) and bad <= max(1, n // 5) and score > 0 and (best is None or score >= best[0]):
            best = (score, d)
    if best is None:
        return new
    d = best[1]
    tail = [] if at_end else old[d + len(new) :]
    return old[:d] + new + tail


class History:
    """Messages read so far, per conversation, in one small private file per app. Several requests read at once."""

    KEEP_CHATS, KEEP_MESSAGES = 40, 500

    def __init__(self, slug: str) -> None:
        self.path = home_dir() / "cache" / "hub" / "any" / f"{slug}.json"
        self.chats: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.lock = threading.RLock()
        self._shown: dict[str, tuple[list[Message], bool]] = {}  # what was fitted in last: polled again and again, it is mostly the same
        self._saved = 0.0
        self._dirty = False
        try:
            for k, c in json.loads(self.path.read_text(encoding="utf-8")).items():
                self.chats[k] = {**c, "messages": [Message(m[0], m[1], list(m[2])) for m in c["messages"]]}
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            self.chats.clear()

    def merge(self, key: str, title: str, shown: list[Message], *, at_end: bool = True, replace: bool = False) -> dict[str, Any]:
        """replace: another conversation took its place, even if there is nothing in it yet."""
        with self.lock:
            chat = self.chats.get(key) or {"title": title, "updated": 0, "messages": []}
            last = self._shown.get(key)
            if replace or last is None or last[0] is not shown or last[1] != at_end:
                merged = shown if replace else merge_history(chat["messages"], shown, at_end=at_end)[-self.KEEP_MESSAGES :]
                if [(m.role, m.markdown, m.steps, m.thinking) for m in merged] != [(m.role, m.markdown, m.steps, m.thinking) for m in chat["messages"]]:
                    chat = {**chat, "messages": merged, "updated": now_ms()}
                    self._dirty = True
                self._shown[key] = (shown, at_end)
            chat["title"] = title or chat["title"]
            self.chats[key] = chat
            self.chats.move_to_end(key)  # the last one used
            while len(self.chats) > self.KEEP_CHATS:
                self._shown.pop(self.chats.popitem(last=False)[0], None)
            self.save()
            return chat

    def rename(self, old: str, new: str, was: str, now: str) -> None:
        """A new conversation gets its name after the first answer. was, now: the ids the phone knows it by."""
        with self.lock:
            chat = self.chats.get(new)
            if chat is None:
                chat = self.chats.pop(old, None) or {"title": new, "updated": 0, "messages": []}
                self._shown.pop(old, None)
            self.chats[new] = {**chat, "was": [*(w for w in chat.get("was", []) if w not in (was, now)), was][-4:]}
            self._dirty = True

    def former(self) -> dict[str, str]:
        """Ids from before, and what the list called those conversations last."""
        return {was: key for key, c in self.chats.items() for was in c.get("was", [])}

    def save(self, force: bool = False) -> None:
        with self.lock:
            if not self._dirty or (not force and time.monotonic() - self._saved < 4.0):
                return
            self._dirty, self._saved = False, time.monotonic()
            data = {k: {**c, "messages": [[m.role, m.markdown, m.steps] for m in c["messages"]]} for k, c in self.chats.items()}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, json.dumps(data, ensure_ascii=False))
            os.chmod(self.path, 0o600)
        except OSError:
            pass


# ---- the Hub's side

_PARTS = {
    "composer": "输入框", "send": "发送按钮", "stop": "停止按钮", "new": "新建对话按钮", "conversations": "对话列表", "transcript": "消息区",
    "user": "分清谁说的", "model": "模型按钮", "tree": "窗口内容",
}


class AnyAppAdapter:
    generic = True
    reads_screen = True  # what the window shows is all there is: opening a conversation switches it on the computer too
    CURRENT = "active"

    def __init__(self, app: apps.App) -> None:
        self.app = app
        self.tool = app.slug
        self.label = app.name
        self.driver = Driver(app)
        self.history = History(app.slug)
        former = self.history.former()
        self.driver.renamed.update(former)
        self.driver.renamed.update({was: self.driver.sid(key) for was, key in former.items()})
        self.driver.on_rename = self.history.rename
        self.driver.sent.extend(x.markdown for c in self.history.chats.values() for x in c["messages"][-20:] if x.role == "user" and len(squash(x.markdown)) > 5)
        self._counts: dict[str, tuple[str, str, int, int]] = {}  # message id -> conversation, words, how often these stood there before it was sent, Driver.visit
        self._read: dict[str, Seen] = {}  # id -> what the phone was shown under it last
        self._asked: dict[str, str] = {}  # id -> what the confirm buttons it was shown asked about
        self._ran: dict[str, float] = {}  # conversation -> when it was last seen answering
        self._last_rows: list[dict[str, Any]] = []
        self._by_words: tuple[UIMap | None, uimap.Row | None] = (None, None)  # see _told
        self._going, self._sent_at = False, -1e9
        self.open = True  # as of the last look at the list of programs
        self.used = -1e9  # when the phone last asked for this app

    # ---- listing and reading

    def detect(self) -> dict[str, Any]:
        out = {"tool": self.tool, "label": self.label, "installed": True, "running": False, "can_send": False, "send_mode": "any_app", "generic": True}
        try:
            m = self.driver.sure(self.driver.look(4.0))
        except Trouble as t:
            return {**out, "error": t.text, "code": t.code}
        return {**out, "running": True, "can_send": m.composer is not None, "problems": self.problems(m)}

    def problems(self, m: UIMap) -> list[dict[str, str]]:
        """What does not work in this app, for a small notice on the phone."""
        out = [{"part": p["part"], "label": _PARTS.get(p["part"], p["part"]), "why": p["why"]} for p in m.problems if p["part"] != "transcript"]
        if self.driver.learned.get("trouble"):
            out.append({"part": "send", "label": _PARTS["send"], "why": str(self.driver.learned.get("trouble"))})
        return out

    def _status(self, m: UIMap) -> str:
        if m.approvals:
            return STATUS_WAITING_USER
        return STATUS_RUNNING if self._busy(m) else STATUS_IDLE

    def _busy(self, m: UIMap) -> bool:
        row = self._told(m)
        key = row.key if row is not None else self.CURRENT
        if self.driver.busy(m):
            self._ran[key] = time.monotonic()
            return True
        self._ran.pop(key, None)
        return False

    def _current(self, m: UIMap) -> tuple[str, str]:
        """Key and title of the conversation on screen."""
        cur = m.current()
        if cur is not None:
            return cur.key, cur.title
        return self.CURRENT, m.title or "当前对话"

    def _told(self, m: UIMap) -> uimap.Row | None:
        """Which entry of the list is on screen, also in an app that does not say: after a restart of mine, or when somebody
        went to it at the computer, by what was read there before, if that fits one of them only. Good for showing it. What
        is sent takes more than this: another conversation may read the same."""
        if m.current() is not None or not m.messages:
            return m.current()
        if self._by_words[0] is not m:
            now, hits = _said(m.messages), []
            for r in m.rows:
                old = _said((self._messages(r.key) or [])[-40:])
                both = [x for x in old if x in now]
                enough = sum(role == "user" for role, _ in both) > 1 or sum(len(text) for role, text in both if role != "user") >= 30
                if enough and old[-1] in now and _same_chat(Seen(old), now, m.scrolled_up):
                    hits.append(r)
            self._by_words = (m, hits[0] if len(hits) == 1 else None)
        return self._by_words[1]

    def _session(self, key: str, title: str, status: str, m: UIMap, **extra: Any) -> dict[str, Any]:
        chat = self.history.chats.get(key) or {}
        last = next((self._with_pictures(x)["markdown"] for x in reversed(chat.get("messages") or []) if x.markdown), "")
        return make_session(
            tool=self.tool,
            session_id=self.driver.sid(key),
            title=title,
            status=status,
            last_preview=last,
            updated_ms=int(extra.pop("updated_ms", 0) or chat.get("updated") or 0),
            can_send=m.composer is not None,
            send_mode="any_app",
            model=re.sub(r"^\s*(?:模型|model)\s*[:：]\s*|，?选择模型[^:：]*[:：]?\s*", "", m.model.label, flags=re.I).strip()[:40] if m.model is not None and extra.get("is_active") else "",
            unread=bool(extra.pop("unread", False)),
            project=str(extra.pop("project", "")),
            extra={"tool_label": self.label, **extra},
        )

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        try:
            m = self.driver.look(2.5)
        except Trouble as t:
            if t.code in ("app_not_running", "window_not_found"):
                return [{**r, "can_send": False, "status": STATUS_IDLE} for r in self._last_rows[:limit]]
            if t.code == "window_covered" and self._last_rows:
                return self._last_rows[:limit]  # it is there, and what is sent to it brings it out
            raise RuntimeError(t.text) from t
        cur, rows = self._told(m), []
        if cur is None:
            rows.append(self._session(self.CURRENT, self._current(m)[1], self._status(m), m, is_active=True, project="电脑上正开着"))
        for r in m.rows[:limit]:
            on = cur is not None and r.key == cur.key
            status = self._status(m) if on else {"running": STATUS_RUNNING, "waiting_user": STATUS_WAITING_USER, "error": STATUS_ERROR}.get(r.status, STATUS_IDLE)
            rows.append(self._session(r.key, r.title, status, m, is_active=on, unread=r.unread and not on, project=r.group, updated_ms=uimap.age_ms(r.age)))
        self._last_rows = rows
        return rows[:limit]

    def read_session(self, session_id: str = CURRENT, limit: int = 40, after_seq: int = 0, from_seq: int = 0, before_seq: int = 0, navigate: bool = True) -> dict[str, Any]:
        note = ""
        m: UIMap | None = None
        try:
            with self.driver.lock:
                self.driver.wake()
                # A window is read once a second while it answers, less often while nothing happens.
                m = self.driver.look(1.0 if self._going or time.monotonic() - self._sent_at < 20.0 else 2.5)
                want = self._key(session_id)
                title = self._title_of(want)
                sure = not want or Driver.shows(m, want, title)
                if not sure and ((row := self._told(m)) is None or row.key != want):
                    if not navigate:
                        return {"ok": False, "code": "not_displayed", "error": f"{self.label} 没显示这个对话"}
                    m, sure = self.driver.show(want, title, Seen(_said(self._messages(want) or [])), search=False), True
                m = self.driver.sure(m)
                visit = self.driver.visit if sure else 0
                want = self._key(session_id)  # it may turn out to have a new name
        except Trouble as t:
            t.text = _NOT_SHOWN.get(t.code, t.text)
            chat = self.history.chats.get(self._key(session_id) or session_id)
            if not chat or not chat["messages"]:
                return t.answer()
            note = f"{t.text}，下面是上次读到的内容"
        if m is not None and not note:
            key, title = self._current(m)
            if want and key != want:
                key, title = want, self._title_of(want) or title
            empty = False
            if key == self.CURRENT and not m.messages and m.composer is not None and not self.driver.minimized and self._messages(key):
                m = self.driver._until(m, lambda m: m.messages, 1.3)
                empty = not m.messages  # a new conversation, not one that is still being drawn
            chat = self.history.merge(key, title, m.messages, at_end=not m.scrolled_up, replace=empty)
            status = self._status(m)
            if navigate:
                self._read[session_id], self._asked[session_id] = Seen(_said(chat["messages"]), status == STATUS_RUNNING, visit), m.asks
            self._going = status == STATUS_RUNNING
            if self.driver.minimized and not self.driver._revived:
                note = "电脑上这个窗口是最小化的，内容可能不是最新"
        else:
            key, title, status = self._key(session_id) or session_id, chat["title"], STATUS_IDLE
            m = m or UIMap()
        messages = [
            make_message(seq=i, role=x.role, steps=[make_step("step", s) for s in x.steps] or None, thinking=x.thinking, **self._with_pictures(x))
            for i, x in enumerate(chat["messages"], start=1)
        ]
        sliced, meta = slice_messages(messages, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq)
        return {
            "ok": True,
            "session": self._session(key, title, status, m, is_active=True, updated_ms=chat["updated"]),
            "messages": sliced,
            "total_messages": len(messages),
            "status": status,
            "can_send": m.composer is not None or bool(note),
            "send_hint": note,
            "note": note,
            "problems": self.problems(m) if m.window else [],
            "desktop_actions": [{"label": n.label, "kind": "confirm"} for n in m.approvals],
            **meta,
        }

    def read_shown(self, session_id: str, limit: int = 40) -> dict[str, Any]:
        """For background checks, which must not switch what the computer shows."""
        return self.read_session(session_id, limit=limit, navigate=False)

    @staticmethod
    def _with_pictures(x: Message) -> dict[str, Any]:
        """Some apps show no more of a picture sent from the phone than the name of its file, amid the words. The phone shows
        the picture itself."""
        names = uimap.UPLOAD.findall(x.markdown) if x.role == "user" else []
        if not names:
            return {"markdown": x.markdown}
        return {"markdown": f"{images.MARK} {uimap.UPLOAD.sub(' ', x.markdown).strip()}".strip(), "image_refs": [f"{n}:0" for n in names]}

    def load_image(self, session_id: str, message_id: str, n: int) -> bytes | None:
        del session_id, n
        return next((images.from_file(str(p)) for p in images.uploads_dir().glob(f"{message_id}.*")), None) if uimap.UPLOAD.fullmatch(f"{message_id}.png") else None

    def id_now(self, session_id: str) -> str:
        return self.driver._id_now(session_id)

    def _key(self, session_id: str) -> str:
        return "" if session_id in ("", self.CURRENT) else self.driver.key(session_id)

    def _title_of(self, key: str) -> str:
        row = next((r for r in self._last_rows if r["id"] == self.driver.sid(key)), None)
        return str(row["title"]) if row else str((self.history.chats.get(key) or {}).get("title") or "")

    def _messages(self, key: str) -> list[Message] | None:
        return (self.history.chats.get(key) or {}).get("messages")

    def _known(self, session_id: str, record: dict[str, Any] | None = None, seen: dict[str, Any] | None = None) -> Seen | None:
        """What the phone was shown of this conversation, or what the app's own record has of it: tells it on the screen.
        seen: what seen() said when the message was written."""
        if record is not None:
            messages = [Message(str(x.get("role") or ""), str(x.get("markdown") or "")) for x in record.get("messages") or []]
            return Seen(_said(messages), record.get("status") == STATUS_RUNNING)
        if seen is not None:
            return Seen([(str(role), str(text)) for role, text in seen.get("said") or []], bool(seen.get("writing")), int(seen.get("visit") or 0) if seen.get("run") == _RUN else 0)
        got = self._read.get(session_id)
        if got is None and (old := self._messages(self._key(session_id) or self.CURRENT)) is not None:
            got = Seen(_said(old))
        return got

    def seen(self, session_id: str) -> dict[str, Any] | None:
        """What the phone has before it under this id, to be kept with a message that has to wait: by the time it is sent, the
        id may stand for another conversation."""
        k = self._known(session_id)
        return None if k is None else {"said": [list(x) for x in k.said[-12:]], "writing": k.writing, "visit": k.visit, "run": _RUN}

    def follow(self, session_id: str, seen: dict[str, Any]) -> dict[str, Any]:
        """The same, brought up to date while that conversation is on screen."""
        with self.driver.lock, contextlib.suppress(Trouble):
            m, key = self.driver.look(0.6), self._key(session_id)
            if m.current() is not None and any(r.key == key for r in m.rows) and not Driver.shows(m, key, self._title_of(key)):
                return seen  # it is another one, however much it looks like it
            was, now = self._known(session_id, seen=seen), self.driver.on_screen
            if was is not None and (self.driver.still_shows(was) or _same_chat(was, now.said, m.scrolled_up)):
                return {"said": [list(x) for x in now.said[-12:]], "writing": now.writing, "visit": now.visit, "run": _RUN}
        return seen

    def vouched(self, session_id: str, seen: dict[str, Any]) -> dict[str, Any]:
        """The user has the conversation on the phone and says "now": what is shown there counts from then on, unless it plainly
        is another one than the message was written for."""
        was, now = self._known(session_id, seen=seen), self._known(session_id)
        if was is None or now is None or (was.said and not now.said) or _same_chat(was, now.said) is False:
            return seen
        return self.seen(session_id) or seen

    def is_busy(self, session_id: str = CURRENT) -> bool:
        try:
            m = self.driver.look(0.6)
        except Trouble:
            return False
        key = self._key(session_id)
        if not key or Driver.shows(m, key, self._title_of(key)):
            return self._busy(m)
        if any(r.key == key and r.status == "running" for r in m.rows):
            return True
        # Out of sight, and only some lists say what goes on there.
        return not self.driver.learned.get("rows_tell") and time.monotonic() - self._ran.get(key, -1e9) < _STILL_AT_IT_S

    # ---- sending

    @staticmethod
    def _mine(messages: list[Message], text: str) -> int:
        return sum(1 for x in messages if x.role == "user" and _same_text(text, x.markdown))

    def send_message(
        self, session_id: str, text: str, title: str = "", force_clear: bool = False, attachments: list[str] | None = None, client_id: str = "",
        wait_turn: bool = False, record: dict[str, Any] | None = None, seen: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """wait_turn: only once it has finished answering. record: what the app's own record says was said there. seen: what
        the phone had before it when the message was written, if that is some time ago."""
        key = self._key(session_id)
        self._counts.pop(client_id, None)
        known = self._known(session_id, record, seen)

        def ready(m: UIMap) -> None:
            if client_id and (m.messages or not (key or (known is not None and known.said))):  # else they are still to be drawn, and cannot be counted
                self._counts[client_id] = (session_id, squash(text), self._mine(m.messages, text), self.driver.visit)
                if len(self._counts) > 200:
                    self._counts.pop(next(iter(self._counts)))

        try:
            res = self.driver.deliver(
                text, key=key, title=title or self._title_of(key), images=attachments, force=force_clear,
                known=known, wait_turn=wait_turn, ready=ready,
            )
        except Trouble as t:
            if t.code == "still_running":
                self._ran[key or self.CURRENT] = time.monotonic()
            if t.code != "submit_unconfirmed":
                self._counts.pop(client_id, None)  # certainly not sent: nothing to look for
            if t.code in ("submit_failed", "no_composer", "fill_failed", "unsure_composer"):
                self.driver.learned.put("trouble", t.text)
            return t.answer()
        self.driver.learned.put("trouble", "")
        self._sent_at = time.monotonic()
        for other, (sid, words, n, visit) in list(self._counts.items()):
            if other != client_id and (sid, words) == (session_id, squash(text)):  # one more stands there now, and it is not that one
                self._counts[other] = (sid, words, n + 1, visit)
        return res

    def was_delivered(self, session_id: str, text: str, client_id: str, since_ms: int) -> bool:
        del since_ms
        if client_id not in self._counts:
            return False
        try:
            m = self.driver.look()
        except Trouble:
            return False
        key, (_, _, n, visit) = self._key(session_id), self._counts[client_id]
        there = Driver.shows(m, key, self._title_of(key)) if key else visit == self.driver.visit
        return there and self._mine(m.messages, text) > n

    def stop_session(self, session_id: str, title: str = "", record: dict[str, Any] | None = None, ended: Callable[[], bool] | None = None) -> dict[str, Any]:
        key = self._key(session_id)
        try:
            return self.driver.stop(key, title or self._title_of(key), self._known(session_id, record), ended)
        except Trouble as t:
            return t.answer()

    def create_session(self, text: str, title: str = "", attachments: list[str] | None = None, model: str = "", **_: Any) -> dict[str, Any]:
        del title  # these apps name a conversation themselves
        model = model_name(model)
        try:
            with self.driver.lock:
                had = Counter(norm(r.title) for r in self.driver.new_chat().rows)
                warning = "" if not model or self.driver.set_model(model) else f"没能切到 {model}，用的是电脑上当前的模型"
                res = self.driver.deliver(text, images=attachments)
                key, shown = self.CURRENT, ""
                with contextlib.suppress(Trouble):  # it has gone out: not to be seen now is no reason to send it again
                    key, shown = self._settled(had)
        except Trouble as t:
            return t.answer()
        return {**res, "session_id": self.driver.sid(key), "title": shown, **({"model_warning": warning} if warning else {})}

    def _settled(self, had: Counter) -> tuple[str, str]:
        """Key and title of the conversation just begun. had: the names in the list before."""
        deadline = time.monotonic() + 4.0
        while True:
            time.sleep(0.5)
            m = self.driver.look()
            if m.current() is not None or not m.rows and time.monotonic() > deadline - 2.0:
                break
            more = Counter(norm(r.title) for r in m.rows) - had
            if len(more) == 1:  # it may be called like another one; the new one stands above
                self.driver.settle(m, next(r for r in m.rows if norm(r.title) in more))
                break
            if time.monotonic() > deadline:
                break
        return self._current(m)

    def desktop_action(self, session_id: str, label: str, title: str = "") -> dict[str, Any]:
        key = self._key(session_id)
        try:
            return self.driver.press_label(key, title or self._title_of(key), label, self._known(session_id), self._asked.get(session_id))
        except Trouble as t:
            return t.answer()

    def list_models(self, live: bool = False) -> dict[str, Any]:
        try:
            if live:
                names = self.driver.models()
                if names:
                    self.driver.learned.put("models", names[:40])
            m = self.driver.look(3.0)
        except Trouble as t:
            return {**t.answer(), "tool": self.tool, "current_model": "", "models": []}
        current = m.model.label if m.model is not None else ""
        return {"ok": True, "tool": self.tool, "current_model": current, "models": self.driver.learned.get("models", [])}

    def rest(self) -> None:
        """Called now and then while nobody reads."""
        self.driver.rest()
        self.history.save(force=True)
