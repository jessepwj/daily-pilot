"""A small AI chat app that exists only as a control tree. It stands in for hub/ui_bridge.py, so that everything above the
window can be tested without one: what is pressed and typed, and what the app makes of it."""

from __future__ import annotations

import os
from typing import Any

SELECTED, FOCUSABLE, DISABLED = 2, 64, 1
IMAGE = "移除图片 a.png"


class FakeApp:
    def __init__(self, name: str = "Chatter", bundle: str = "com.example.chatter", **how: Any) -> None:
        self.name, self.bundle = name, bundle
        self.marks = True  # does its list show which conversation is open?
        self.names = True  # do its buttons have names?
        self.hint = "输入消息，回车发送"
        self.hint_as_value = False  # the hint of the empty box reads like its text
        self.hint_in_lines = False  # and so does that of every empty line of a longer text
        self.attach = True  # a button to attach something, by the text box
        self.deaf: dict[str, int] = {}  # control -> how many presses it ignores
        self.presses_send = True  # does the send button answer a press?
        self.return_sends = True
        self.hides_stop = False  # with text in the box: "send" where "stop" would be
        self.wipes_late = False  # empties the box a moment after stopping
        self.takes_back: bool | str = False  # stopped before any answer: the message returns to the box ("copy": and stays where it was)
        self.names_after_answer = ""  # what the open conversation is called once it was answered
        self.heads = False  # is the name of the open conversation printed above its messages?
        self.list_lags = 0.0  # seconds until a new name is in the list as well
        self.minimized = False
        self.blank = 0  # how many looks find an empty page: it slept minimized for hours
        self.bare = 0  # how many looks find no more than the frame: a menu, buttons to close it
        self.signed_out = False  # nobody has signed in at this computer
        self.plain = False  # nothing on the page tells who said what
        self.thinks = False  # "thought for 3 seconds" stands above each answer, its time and cost below
        self.lit = ""  # a class name of its own for the open conversation
        self.divs = False  # nothing says that it can be pressed: boxes with text or an icon in them
        self.greets = ""  # what stands on an empty page
        self.inline = False  # a picture is a tag among the words, in the text box and in the message
        self.loses = ""  # "pictures": pasted ones never arrive; "words": they take the place of the text
        self.__dict__.update(how)
        self.chats: list[dict[str, Any]] = [
            {"title": "写一个排序函数", "said": [("user", "写一个快速排序"), ("assistant", "可以，代码如下")]},
            {"title": "周报怎么写", "said": [("user", "周报怎么写"), ("assistant", "先写结论，再写进展")]},
            {"title": "旅行计划", "said": [("user", "去杭州两天"), ("assistant", "第一天西湖，第二天灵隐")]},
        ]
        self.open: dict[str, Any] | None = self.chats[0]
        self.box = ""
        self.files: list[str] = []
        self.running = False
        self.running_app, self.idle, self.front = True, 999.0, "com.apple.finder"
        self.now = 1000.0
        self.did: list[tuple[str, str]] = []
        self.sent: list[tuple[str, str, int]] = []  # conversation, text, pictures
        self.lived: list[bool] = []
        self.reads = self.rows_read = 0
        self.slow = 0.0  # seconds it takes to read one control
        self.asked = 0
        self.later: list[tuple[float, Any]] = []

    # ---- the clock everything here runs by

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += s
        for at, do in [x for x in self.later if x[0] <= self.now]:
            self.later.remove((at, do))
            do()

    def after(self, s: float, do: Any) -> None:
        self.later.append((self.now + s, do))

    # ---- what the app does

    def answer(self, text: str = "好的", more: bool = False) -> None:
        chat = self.open or self.chats[0]
        if chat["said"] and chat["said"][-1][0] == "assistant":
            chat["said"][-1] = ("assistant", chat["said"][-1][1] + text)
        else:
            chat["said"].append(("assistant", text))
        self.running = more
        if not more and self.names_after_answer:
            chat["head"], self.names_after_answer = self.names_after_answer, ""
            self.after(self.list_lags, lambda: chat.update(title=chat["head"]))
            self.sleep(0.0)

    def _send(self) -> None:
        if not self.box and not self.files:
            return
        if self.open is None:
            self.open = {"title": "新对话", "said": []}
            self.chats.insert(0, self.open)
        self.sent.append((self.open["title"], self.box, len(self.files)))
        self.open["said"].append(("user", self.box + ("".join(map(os.path.basename, self.files)) if self.inline else "")))
        self.box, self.files, self.running = "", [], True

    # ---- hub/ui_bridge.py, as far as it is used

    def apps(self) -> list[dict[str, Any]]:
        self.asked += 1
        return [{"bundle": self.bundle, "name": self.name, "path": f"/Applications/{self.name}.app", "pid": 7}] if self.running_app else []

    def presence(self) -> dict[str, Any]:
        return {"ok": True, "idleSeconds": self.idle, "locked": False, "frontmost": {"bundleId": self.front}}

    def live(self, bundle: str, on: bool = True) -> bool:
        was, self.minimized = self.minimized, not on
        self.lived.append(on)
        return was

    def tree(self, bundle: str, max_nodes: int = 9000, via: str = "", leave: str = "") -> dict[str, Any]:
        self.reads += 1
        if not self.running_app or bundle != self.bundle:
            return {"ok": False, "code": "app_not_running"}
        if self.blank > 0:  # it slept minimized: a page, and nothing on it yet
            self.blank -= 1
            tail = ["", "", "", "", "", "", "", "", ""]
            return {"ok": True, "os": "macos", "window": self.name, "pid": 7, "minimized": self.minimized,
                    "rows": [[-1, 0, "AXWindow", "", self.name, *tail[:8], 0, 0, 1200, 800, 0], [0, 0, "AXWebArea", *tail[:8], "", "", 0, 0, 1200, 800, 0]]}
        rows: list[list[Any]] = []
        self._at: dict[str, tuple[str, str, Any]] = {}
        count: dict[int, int] = {}
        path: dict[int, str] = {}

        def add(up: int, role: str, name: str = "", box: tuple[int, int, int, int] = (0, 0, 0, 0), *, value: str = "", cls: str = "", hint: str = "", flags: int = 0, do: Any = None) -> int:
            i, nth = len(rows), count.get(up, 0)
            count[up] = nth + 1
            path[i] = "" if up < 0 else f"{path[up]}.{nth}".strip(".")
            rows.append([up, nth, role, "", name, "", value, "", "", "", cls, hint, "", *box, flags])
            self._at[path[i]] = (role, name, do)
            return i

        win = add(-1, "AXWindow", self.name, (0, 0, 1200, 800))
        if self.bare > 0:
            self.bare -= 1
            page = add(win, "AXWebArea", self.name, (0, 0, 1200, 800))
            for k, name in enumerate(("最小化", "还原", "关闭")):
                add(page, "AXButton", name, (1060 + 46 * k, 0, 46, 30), flags=FOCUSABLE)
            return {"ok": True, "os": "macos", "window": self.name, "pid": 7, "minimized": self.minimized, "rows": rows}
        if self.signed_out:
            page = add(win, "AXWebArea", self.name, (0, 0, 1200, 800))
            add(page, "AXHeading", f"Sign in to {self.name}", (450, 300, 300, 36))
            for k, name in enumerate(("Continue to sign in", "Sign in another way", "Sign up")):
                add(page, "AXButton", name, (430, 370 + 60 * k, 340, 48), flags=FOCUSABLE)
            return {"ok": True, "os": "macos", "window": self.name, "pid": 7, "minimized": self.minimized, "rows": rows}
        side = add(win, "AXGroup", box=(0, 0, 260, 800), cls="sidebar")
        add(side, "AXButton", "新建对话", (10, 40, 240, 32), flags=FOCUSABLE, do=("new", None))
        listed = add(side, "AXList", box=(0, 90, 260, 600), cls="history")
        for k, c in enumerate(self.chats):
            on = c is self.open
            add(listed, "AXLink", c["title"], (10, 90 + 36 * k, 240, 34), cls=f"chat-item {self.lit if on else ''}".strip(), flags=FOCUSABLE | (SELECTED if on and self.marks else 0), do=("chat", c))
        main = add(win, "AXGroup", box=(260, 0, 940, 800), cls="main")
        if self.heads and self.open:
            add(main, "AXStaticText", value=self.open.get("head") or self.open["title"], box=(280, 20, 500, 20))
        log = add(main, "AXGroup", box=(260, 60, 940, 560), cls="messages")
        y = 70
        if self.greets and not (self.open or {}).get("said"):
            add(log, "AXStaticText", value=self.greets, box=(500, 300, 400, 30))
        for role, text in (self.open or {"said": []})["said"]:
            m = add(log, "AXGroup", box=(280, y, 900, 40), cls="" if self.plain else f"message message-{role}")
            if role == "assistant" and self.thinks:
                add(m, "AXStaticText", value="已思考 3 秒", box=(300, y - 8, 80, 14))
            add(m, "AXStaticText", value=text, box=(300, y + 8, 600, 20))
            if role == "assistant" and self.thinks:
                add(m, "AXStaticText", value="12:31 · 128 tokens", box=(300, y + 30, 120, 14))
            if role == "assistant" and not self.plain:
                add(m, "AXButton", "复制", (300, y + 30, 24, 10))
            y += 50
        form = add(main, "AXGroup", box=(260, 640, 940, 140), cls="bottom")
        tags = [os.path.basename(f) for f in self.files] if self.inline else []
        shown = "\n".join([self.box, *tags]).strip() or (self.hint if self.hint_as_value else "")
        shown = shown.replace("\n\n", self.hint) if self.hint_in_lines else shown
        field = add(form, "AXTextArea", box=(280, 650, 860, 60), value=shown, hint="" if self.hint_as_value else self.hint, flags=FOCUSABLE, do=("box", None))
        for k, tag in enumerate(tags):
            add(field, "AXButton", tag, (280 + 110 * k, 653, 103, 24), flags=FOCUSABLE)
        for f in () if self.inline else self.files:
            add(form, "AXButton", IMAGE, (280, 720, 40, 40), flags=FOCUSABLE, do=("drop", f))
        if self.attach:
            add(form, "AXButton", "添加附件", (330, 720, 36, 36), flags=FOCUSABLE)
        if self.divs:
            what = "stop" if self.running else "send"
            add(form, "AXGroup", "", (1100, 720, 36, 36), cls=f"act-{what}-x" if self.running else "act-x", flags=FOCUSABLE, do=(what, None))
        elif self.running and not (self.hides_stop and self.box):
            add(form, "AXButton", "停止生成" if self.names else "", (1100, 720, 36, 36), flags=FOCUSABLE, do=("stop", None))
        else:
            full = bool(self.box or self.files)
            add(form, "AXButton", "发送" if self.names else "", (1100, 720, 36, 36), flags=FOCUSABLE if full else DISABLED, do=("send", None))
        if leave:
            i = next((i for i, p in path.items() if p == leave), -1)
            keep = [k for k in range(len(rows)) if not path[k].startswith(leave + ".")] if i >= 0 else list(range(len(rows)))
            new = {k: n for n, k in enumerate(keep)}
            rows = [[new.get(rows[k][0], -1), *rows[k][1:]] for k in keep]
        self.now += self.slow * len(rows)
        self.rows_read += len(rows)
        return {"ok": True, "os": "macos", "window": self.name, "pid": 7, "minimized": self.minimized, "rows": rows}

    def act(self, bundle: str, op: str, ref: dict[str, str], *, text: str | None = None, key: str = "", images: list[str] | None = None, front: bool = True, timeout: float = 12.0) -> dict[str, Any]:
        role, name, do = self._at.get(ref["path"], ("", "", None))
        if (role, name[:60]) != (ref["role"], ref["name"]):
            return {"ok": False, "code": "stale", "error": "界面刚变过"}
        what, arg = do or ("", None)
        self.did.append((op, what or name))
        self.sleep(0.1)
        if op in ("press", "click") and self.deaf.get(what, 0):
            self.deaf[what] -= 1
            return {"ok": True, "how": op}
        if op == "fill":
            self.box = str(text)
            self.files = [] if self.inline else self.files
        elif op == "images":
            self.files += [] if self.loses == "pictures" else list(images or [])
            if self.loses == "words":
                self.box, self.loses = "", ""
        elif op == "key":
            if key == "return" and self.return_sends:
                self._send()
        elif what == "chat":
            self.open, self.box, self.running = arg, "", False
        elif what == "new":
            self.open, self.box = None, ""
        elif what == "send":
            if op == "press" and not self.presses_send:
                return {"ok": True, "how": op}
            self._send()
        elif what == "stop":
            self.running = False
            if self.wipes_late:
                self.after(0.5, lambda: setattr(self, "box", ""))
            if self.takes_back and self.open and self.open["said"][-1][0] == "user":
                self.box = self.open["said"][-1][1] if self.takes_back == "copy" else self.open["said"].pop()[1]
        elif what == "drop":
            self.files.remove(arg)
        return {"ok": True, "how": op}
