"""Work out what the controls of an AI chat window are for, without knowing the app.

Input: a window's control tree, as `ui-tree` of macos_ax.swift / windows_ui.cs hands it over.
Output: a UIMap - the text box, the send / stop / new-chat buttons, the conversation list, the messages on screen.

No app is named here. The rules lean on what these apps have in common:
- the text box is the widest editable control near the bottom;
- conversations are a column of look-alike rows left of it;
- what I said is marked: a hidden "You said:", a class name, or a bubble pushed to the right with "edit" under it;
- scrolled-away parts are still in the tree, in the right order, only their height is squashed.

When a rule is wrong for one app, correct it with a profile (hub/agents/<app>.json), not with an `if` in this file;
when a button is called something new, add the word to ui_words.json. See docs/ANY_AGENT.md.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

DISABLED, SELECTED, FOCUSED, EXPANDED, CURRENT, READONLY, FOCUSABLE, EDITABLE = 1, 2, 4, 8, 16, 32, 64, 128

_KINDS = {
    # macOS
    "AXWindow": "window", "AXWebArea": "page", "AXGroup": "group", "AXUnknown": "group", "AXStaticText": "text", "AXHeading": "heading",
    "AXButton": "button", "AXDisclosureTriangle": "button", "AXPopUpButton": "menubutton", "AXMenuButton": "menubutton", "AXLink": "link",
    "AXTextArea": "input", "AXTextField": "field", "AXComboBox": "field", "AXSearchField": "field", "AXList": "list", "AXOutline": "list",
    "AXTable": "table", "AXRow": "row", "AXCell": "cell", "AXImage": "image", "AXListMarker": "marker", "AXRadioButton": "tab",
    "AXCheckBox": "check", "AXMenu": "menu", "AXMenuBar": "menu", "AXMenuItem": "menuitem", "AXToolbar": "toolbar", "AXScrollArea": "scroll",
    "AXSplitter": "skip", "AXScrollBar": "skip", "AXValueIndicator": "skip", "AXColumn": "skip",
    # Windows
    "Window": "window", "Document": "page", "Group": "group", "Pane": "group", "Custom": "group", "StatusBar": "group", "Tab": "group",
    "ProgressBar": "group", "Text": "text", "Button": "button", "SplitButton": "menubutton", "Hyperlink": "link", "Edit": "input",
    "ComboBox": "field", "List": "list", "Tree": "list", "ListItem": "item", "TreeItem": "row", "Table": "table", "DataGrid": "table",
    "DataItem": "row", "Cell": "cell", "HeaderItem": "cell", "Header": "row", "Image": "image", "RadioButton": "tab", "TabItem": "tab",
    "CheckBox": "check", "Menu": "menu", "MenuBar": "menu", "MenuItem": "menuitem", "ToolBar": "toolbar",
    "TitleBar": "skip", "ScrollBar": "skip", "Thumb": "skip", "Separator": "skip",
}
# Chromium puts these names in the language of the app; nothing else tells bold text on Windows.
_WINDOWS_STYLE = {
    "code": "AXCodeStyleGroup", "代码": "AXCodeStyleGroup", "strong": "AXStrongStyleGroup", "紧急": "AXStrongStyleGroup", "加强": "AXStrongStyleGroup",
    "emphasis": "AXEmphasisStyleGroup", "强调": "AXEmphasisStyleGroup", "dialog": "AXApplicationDialog", "对话框": "AXApplicationDialog",
}
_EDITOR = re.compile(r"(?:^|\s)(?:ql-editor|ProseMirror|public-DraftEditor-content)(?:\s|$)")  # say nothing about being a text box
_EMPTY_BOX = re.compile(r"(?:^|\s)(?:is-(?:editor-)?empty|ql-blank|cm-placeholder|\S*(?:editor|input|slate)-?placeholder\S*|placeholder)(?:\s|$)", re.I)
_PRESSABLE = {"button", "menubutton", "link", "row", "item", "tab", "cell", "menuitem", "check"}
_WORDS_FILE = Path(__file__).with_name("ui_words.json")
# The same mark in its wide and its narrow shape: Claude lists a new conversation as it was typed ("只回复：好") and later as "只回复:好".
_NARROW = {0x3000: " ", **{c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}}


@lru_cache(maxsize=1)
def _word_table() -> dict[str, tuple[str, ...]]:
    data = json.loads(_WORDS_FILE.read_text(encoding="utf-8"))
    return {k: tuple(str(w).translate(_NARROW).lower() for w in v) for k, v in data.items() if isinstance(v, list)}


def norm(text: str) -> str:
    """A label the way the word table is written: no shortcut in brackets, no icons, narrow marks, lower case."""
    s = str(text or "").translate(_NARROW)
    s = re.sub(r"\([^()]*(?:⌘|⌥|⇧|⌃|ctrl|cmd|enter|↵|f\d)[^()]*\)", " ", s, flags=re.I)
    s = re.sub(r",?\s*(?:[⌘⌥⇧⌃]|\b(?:ctrl|cmd)\s*\+).{0,14}$", "", s, flags=re.I)
    s = re.sub(r"[\ue000-\uf8ff\ufffc\u200b-\u200d\ufeff]", "", s)
    return re.sub(r"\s+", " ", s).strip(" \t\n…。.:,!").lower()


def squash(text: str) -> str:
    return re.sub(r"[\s\ufffc\ufeff\u200b]+", "", str(text or ""))


# A picture sent from the phone, shown by the name the Hub gave its file (server.save_upload).
UPLOAD = re.compile(r"\s*(?<!\d)(20\d{6}-\d{6}-[0-9a-f]{8})\.(?:png|jpg|webp|gif)[\s\ufeff]*")


class Words:
    """The word table plus what one app's profile adds to it."""

    def __init__(self, extra: dict[str, list[str]] | None = None) -> None:
        self._t = dict(_word_table())
        for k, v in (extra or {}).items():
            if isinstance(v, list):
                self._t[k] = tuple(str(w).translate(_NARROW).lower() for w in v) + self._t.get(k, ())

    def __call__(self, kind: str, label: str) -> int:
        """2: the label is one of the words. 1: it starts with one ("停止生成 (Esc)", "Search chats..."). 0: no."""
        s = norm(label)
        if not s:
            return 0
        half = len(s) // 2
        if s[:half] == s[half + 1 :] and s[half] == " ":
            s = s[:half]  # "发送 发送": tooltip and caption
        words = self._t.get(kind, ())
        if s in words:
            return 2
        for w in words:
            enough = len(w) >= 2 if re.search(r"[^\x00-\x7f]", w) else len(w) >= 4
            if enough and s.startswith(w) and (len(s) <= len(w) * 3 + 6 or len(w) >= 18) and (not w[-1].isascii() or not s[len(w)].isalnum()):
                return 1
        return 0

    def after(self, kind: str, label: str) -> str:
        """What follows the word a label begins with."""
        s = norm(label)
        return min((s[len(w) :] for w in self._t.get(kind, ()) if s.startswith(w)), key=len, default=s)

    def other(self, label: str, *but: str) -> bool:
        """Does the label say something else than these kinds?"""
        return bool(_MODEL.search(label)) or any(self(k, label) for k in self._t if k not in but)


@dataclass(eq=False)
class Node:
    i: int
    nth: int
    role: str
    sub: str
    title: str
    desc: str
    value: str
    help: str
    ident: str
    dom: str
    cls: str
    hint: str
    url: str
    x: int
    y: int
    w: int
    h: int
    flags: int
    kind: str = "group"
    parent: "Node | None" = None
    kids: list["Node"] = field(default_factory=list)
    order: int = 0
    weight: int = 0  # characters of text at and below this control
    jumpy: bool = False  # read one after the other while the page moves: of one line, some are still where they were

    @property
    def name(self) -> str:
        return self.title or self.desc

    @property
    def label(self) -> str:
        """What a person would call this control."""
        if self.name:
            return self.name
        if self.kind == "text":
            return self.value
        return self.help or " ".join(t.name or t.value for t in self.below("text"))[:200].strip()

    @property
    def text(self) -> str:
        return (self.value or self.name) if self.kind in ("text", "marker") else self.name

    @property
    def tokens(self) -> str:
        return f"{self.cls} {self.ident} {self.dom}"

    @property
    def right(self) -> int:
        return self.x + self.w

    def below(self, *kinds: str) -> Iterator["Node"]:
        for k in self.kids:
            if not kinds or k.kind in kinds:
                yield k
            yield from k.below(*kinds)

    def up(self) -> Iterator["Node"]:
        p = self.parent
        while p is not None:
            yield p
            p = p.parent

    def within(self, other: "Node | None") -> bool:
        return other is not None and (self is other or any(p is other for p in self.up()))

    def path(self) -> str:
        parts = [str(self.nth)] if self.parent is not None else []
        parts += [str(p.nth) for p in self.up() if p.parent is not None]
        return ".".join(reversed(parts))

    def at(self, path: str) -> "Node | None":
        """The control at a path from here."""
        n: Node | None = self
        for part in path.split("."):
            n = next((k for k in n.kids if str(k.nth) == part), None) if n is not None else None
        return n

    def ref(self) -> dict[str, str]:
        """How to find this control again when acting on it."""
        return {"path": self.path(), "role": self.role, "name": self.name[:60], "box": f"{self.x},{self.y},{self.w},{self.h}"}

    def box(self) -> tuple[int, int, int, int]:
        """left, top, right, bottom; wrappers without a size of their own take their contents'."""
        if self.w > 0 and self.h > 0:
            return self.x, self.y, self.right, self.y + self.h
        boxes = [k.box() for k in self.kids]
        boxes = [b for b in boxes if b[2] > b[0]]
        if not boxes:
            return self.x, self.y, self.right, self.y + self.h
        return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


@dataclass
class Row:
    """One conversation in the list."""

    title: str
    node: Node
    key: str = ""
    group: str = ""
    status: str = ""  # running | waiting_user | error | ""
    unread: bool = False
    current: bool = False
    age: str = ""  # "3h", "昨天": as the list prints it


@dataclass
class Message:
    role: str
    markdown: str = ""
    steps: list[str] = field(default_factory=list)
    parts: list[tuple[str, str]] = field(default_factory=list)  # ("text" | "step", what it says), in order
    thinking: str = field(default="", compare=False)  # what the app shows of its thoughts, while it shows them
    by: str = field(default="", compare=False)  # what told who said it: profile | word | class | sent | edit | row | shape | guess
    at: list[Node] = field(default_factory=list, compare=False, repr=False)  # where each part stands
    cuts: list[int] = field(default_factory=list, compare=False, repr=False)  # parts before which an answer had ended

    @property
    def sure(self) -> bool:
        """Who said it was written there, not guessed from where it stands."""
        return self.by in ("profile", "word", "class", "sent")

    def take(self, k: int) -> "Message":
        """Cut off everything from part k on, as a message of its own."""
        rest = Message(self.role, parts=self.parts[k:], at=self.at[k:], by=self.by)
        del self.parts[k:], self.at[k:]
        self.cuts = [c for c in self.cuts if c < k]
        self.told()
        return rest.told()

    def told(self) -> "Message":
        body = "\n\n".join(t for k, t in self.parts if k == "text")
        self.markdown = re.sub(r"\n{3,}", "\n\n", re.sub("[\ufffc\u200b\ufeff]", "", body)).strip()
        self.steps = [t for k, t in self.parts if k == "step"]
        return self


@dataclass
class UIMap:
    root: Node | None = None
    window: str = ""
    title: str = ""  # the conversation on screen
    url: str = ""
    composer: Node | None = None
    send: Node | None = None
    stop: Node | None = None
    new: Node | None = None
    model: Node | None = None
    transcript: Node | None = None
    rows: list[Row] = field(default_factory=list)
    listed: list[Node] = field(default_factory=list)  # every entry of the list, also the second ones of the same conversation
    messages: list[Message] = field(default_factory=list)
    greeting: list[Message] = field(default_factory=list)  # what stands where the messages would be, when this looks like an empty page
    approvals: list[Node] = field(default_factory=list)
    dialog: str = ""  # what a window in front of the conversation says; its buttons are in approvals
    asks: str = ""  # what the approvals are asked for, as far as it stands beside them
    near: list[Node] = field(default_factory=list)  # buttons around the text box
    attached: list[Node] = field(default_factory=list)  # those that take a picture or file out of the text box again
    scrolled_up: bool = False  # the end of the conversation is out of sight
    working: bool = False  # the last line says it is still at it ("Thinking…"); a stop button is the better sign
    how: dict[str, str] = field(default_factory=dict)  # part -> profile | word | class | near | chat | shape
    problems: list[dict[str, str]] = field(default_factory=list)

    @property
    def draft(self) -> str:
        c = self.composer
        if c is None or not squash(c.value) or norm(c.value) in (norm(c.hint), norm(c.desc), norm(c.title)):
            return ""
        hints = [n for n in [c, *c.below()] if _EMPTY_BOX.search(n.cls)]
        if hints and (c in hints or not any(squash(t.text) and not any(t is h or t.within(h) for h in hints) for t in c.below("text"))):
            return ""  # the text is the hint of an empty box, not merely that of an empty line in it
        return c.value.strip()

    def current(self) -> Row | None:
        return next((r for r in self.rows if r.current), None)


def blank(tree: dict[str, Any]) -> bool:
    """A window with a web page in it and nothing on the page: it slept minimized for hours, or is still starting."""
    rows = tree.get("rows") or []
    if tree.get("via") == "msaa" or not rows:
        return len(rows) < 4
    pages = {i for i, r in enumerate(rows) if r[2] == "AXWebArea" or (r[2] == "Document" and r[8] == "RootWebArea")}
    return bool(pages) and not any(r[0] in pages for r in rows)


def parse(tree: dict[str, Any]) -> Node | None:
    """Rows as handed over -> linked nodes; returns the window."""
    nodes: list[Node] = []
    windows = tree.get("os") == "windows"
    for i, r in enumerate(tree.get("rows") or []):
        n = Node(i, int(r[1]), *[str(v or "") for v in r[2:13]], *[int(v or 0) for v in r[13:18]])
        n.kind, n.jumpy = _KINDS.get(n.role, "group"), windows
        if windows and n.kind == "input" and n.flags & READONLY:
            n.kind = "group"
        if windows and n.kind == "input" and tree.get("via") == "msaa" and not n.flags & FOCUSABLE:
            n.kind = "group"  # bold text and code answer as "text" too
        if n.kind == "group" and (n.flags & EDITABLE or _EDITOR.search(n.cls)):
            n.kind = "input"
        if n.sub in ("AXTableHeaderContainer",):
            n.kind = "skip"
        if n.sub == "AXSearchField":
            n.kind = "field"
        nodes.append(n)
        if int(r[0]) >= 0:
            n.parent = nodes[int(r[0])]
            n.parent.kids.append(n)
    if not nodes:
        return None
    if windows:
        for n in nodes:
            if n.kind == "group" and not n.kids and n.name and not n.name.strip("\r\n"):
                n.kind, n.value = "text", "\n"  # older Chromium: a line break is a control of its own
            # A heading, or a labelled wrapper, answers as text with the real text inside.
            if n.kind == "text" and n.kids:
                n.kind = "heading" if re.search(r"heading|标题", n.sub, re.I) else "group"
            if n.kind == "group":
                n.sub = _WINDOWS_STYLE.get(n.sub.lower(), n.sub)
    for n in nodes:
        if n.kind == "input" and not n.value and n.kids:
            n.value = "".join(t.value or t.name for t in n.below("text")).strip()
    stack = [nodes[0]]
    count = 0
    while stack:
        n = stack.pop()
        n.order = count
        count += 1
        stack.extend(reversed(n.kids))
    for n in reversed(nodes):
        own = len(n.text.strip()) if n.kind == "text" else 0
        n.weight = own + sum(k.weight for k in n.kids if k.kind not in ("skip", "menu"))
    return nodes[0]


# ---- what one app's profile may correct

def _matches(n: Node, rule: dict[str, Any]) -> bool:
    if rule.get("kind") and n.kind not in str(rule["kind"]).split("|"):
        return False
    for key, texts in (("name", [n.label]), ("class", [n.cls, *n.cls.split()]), ("id", [n.ident, n.dom]), ("hint", [n.hint])):
        if rule.get(key) and not _found(str(rule[key]), texts):
            return False
    return not rule.get("under") or any(_found(str(rule["under"]), [p.cls, *p.cls.split(), p.ident, p.dom, p.name]) for p in n.up())


def _found(rule: str, texts: list[str]) -> bool:
    """In the whole or in any one word of it, so that "^chat-list$" does what it says."""
    return any(re.search(rule, t, re.I) for t in texts if t)


def pick(root: Node, rule: dict[str, Any] | None) -> list[Node]:
    """All controls a profile rule describes, in reading order: {"kind","name","class","id","hint","under"} are regular
    expressions that must all match; "nth" picks one of the matches (-1 is the last)."""
    if not rule or not any(rule.get(k) for k in ("name", "class", "id", "hint", "under")):
        return []
    hits = sorted((n for n in [root, *root.below()] if n.kind != "skip" and _matches(n, rule)), key=lambda n: n.order)
    if "nth" in rule and hits:
        k = int(rule["nth"])
        return [hits[k]] if -len(hits) <= k < len(hits) else []
    return hits


# ---- the parts

_INPUT_CLASS = re.compile(r"prosemirror|tiptap|composer|prompt|chat-?input|message-?input|lexical|ql-editor|contenteditable", re.I)
_NOT_CHAT = re.compile(
    r"\beditor\b|editor content|编辑器|\bterminal\b|终端|commit message|提交信息|\burl\b|address|地址栏|网址|e-?mail|password|密码|验证码|\bcode\b input|xterm|rename|重命名", re.I
)
_ROW_MARK = re.compile(r"conversation|chat[-_]?(?:item|row|list)|session|thread|history|topic|agent-item|task-?item", re.I)
_NAV_MARK = re.compile(r"(?:^|[\s_-])nav(?:igation)?(?:[\s_-]|$)|tab-?bar", re.I)
_AGE = re.compile(
    r"^(?:刚刚|今天|昨天|前天|\d+\s*(?:秒|分钟|分|小时|天|周|个月|月|年)前?|\d+\s*(?:s|m|min|h|hr|d|w|mo|y)|just now|yesterday|\d{1,2}[:：]\d{2}"
    r"|(?:\d{2,4}[-/.年])?\d{1,4}[-/.月]\d{1,2}日?(?:,?\s*\d{1,2}[:：]\d{2}(?:[:：]\d{2})?)?(?:\s*[ap]m)?|(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*|\d+\s*(?:s|sec|m|min|minutes?|h|hours?|d|days?)\s*ago)$",
    re.I,
)
_TIMED = re.compile(r"[\d.:]+\s*(?:s|sec|m|min|h|ms|秒|分|分钟|小时)?\s*$", re.I)
_TIME_ONLY = re.compile(r"[\s:：(（·-]*\d[\d.:]*\s*(?:s|sec|m|min|h|秒|分|分钟|小时|次|x)?\s*(?:ago|前)?[)）]?", re.I)
# "正在回复…", "正在思考中", "正在运行 3 个任务", "Generating response...": something that is going on, not a sentence about it.
_GOING_ON = re.compile(
    r"正在(?:思考|回复|回答|运行|执行|生成|处理|工作|输入|搜索|阅读|读取|分析|规划|整理|调用|连接|加载)"
    r"(?:[^\s，。,.;；!?！？]{0,6}(?:…|\.{2,3}|中)|\s*\d+\s*个\S{0,4})"
    r"|(?:thinking|working|generating|running|responding|typing|writing|searching|reading)\b[^.,;!?]{0,20}(?:…|\.{2,3})",
    re.I,
)
_MODEL = re.compile(
    r"\b(?:gpt|claude|gemini|sonnet|opus|haiku|fable|llama|qwen|deepseek|glm|kimi|minimax|grok|mistral|doubao|hunyuan|ernie|codex|phi|gemma|command|nova|o[1-9])\b"
    r"|模型|\bmodel\b",
    re.I,
)
_DETACH = re.compile(r"^(?:remove |delete |移除|删除).*(?:附件|图片|照片|截图|文件|image|picture|photo|screenshot|file|attachment|\.[a-z0-9]{2,5}\b)", re.I)
_AUTO_ID = re.compile(r"^(?:_r_|:r|radix-|base-ui|headlessui|react-aria|mui-|el-id|\d+$)|[0-9a-f]{12,}", re.I)


def _find_composer(root: Node, words: Words, W: int, H: int, top: int) -> tuple[Node | None, str]:
    best: tuple[float, Node] | None = None
    for n in root.below("input", "field"):
        if n.flags & (DISABLED | READONLY) or n.w < 60 or any(p.kind in ("menu", "skip") for p in n.up()):
            continue
        label = f"{n.hint} {n.name}"
        if _NOT_CHAT.search(label) and not re.search(r"chat|聊天|对话|prompt|提问", label, re.I):
            continue  # never type a message into a source file or a shell
        s = 2.0 * n.w / max(W, 1) + 2.0 * (n.y + n.h - top) / max(H, 1)
        s += 1.0 if n.kind == "input" else -0.8
        s += 1.5 if _INPUT_CLASS.search(n.cls) else 0.0
        s += 1.5 if any(w in norm(label) for w in words._t["composer"]) else 0.0
        s += 0.4 if n.flags & FOCUSED else 0.0
        s -= 4.0 if any(w in norm(label) for w in words._t["search"]) else 0.0
        s -= 1.0 if n.right < root.x + W * 0.33 else 0.0
        if best is None or s > best[0]:
            best = (s, n)
    if best is None or best[0] < 2.0:
        return _unlabelled_box(root, words, W, H)
    n = best[1]
    named = any(w in norm(f"{n.hint} {n.name} {n.value[:40]}") for w in words._t["composer"]) or _INPUT_CLASS.search(n.cls)
    return n, "word" if named else "shape"


def _unlabelled_box(root: Node, words: Words, W: int, H: int) -> tuple[Node | None, str]:
    """Older Chromium does not say that one can write in a box nobody labelled: what takes the focus, has no name, holds
    nothing to press and sits with a send or attach button is one."""
    boxes = [n for n in root.below("group") if n.flags & FOCUSABLE and not n.name and n.w >= 0.25 * W and 16 <= n.h <= 0.5 * H]
    for n in sorted(boxes, key=lambda n: -(n.y + n.h)):
        if any(True for _ in n.below("input", "field", *_PRESSABLE)):
            continue
        if any(words(k, b.label) for b in _buttons_near(root, n, H) for k in ("send", "attach")):
            n.kind = "input"
            n.value = "".join(t.value or t.name for t in n.below("text")).strip()
            return n, "shape"
    return None, ""


def composer_area(c: Node, H: int) -> Node:
    """The frame around the text box that also holds its buttons."""
    area = c
    for p in c.up():
        b = p.box()
        if b[3] - b[1] > max(0.45 * H, c.h + 160):
            break
        area = p
        if sum(1 for _ in p.below("button", "menubutton")) >= 3:
            break
    return area


_ICON_BOX = re.compile(r"(?:^|[\s_-])(?:send|stop|submit)(?:[\s_-]|(?=[A-Z])|$)|(?:send|stop|submit)(?:Btn|Button|Icon)", re.I)


def _buttons_near(root: Node, c: Node, H: int) -> list[Node]:
    area = composer_area(c, H)
    near = [n for n in area.below("button", "menubutton") if n.w > 1]
    seen = {id(n) for n in near}
    # Some apps draw the buttons beside the text box, not inside the same frame.
    for n in root.below("button", "menubutton"):
        if id(n) not in seen and c.x - 160 <= n.x <= c.right + 160 and c.y - 70 <= n.y + n.h / 2 <= c.y + c.h + 90 and n.w > 4 and n.h > 4:
            near.append(n)
    near += [n for n in area.below("group") if _ICON_BOX.search(n.cls) and 8 < n.w <= 72 and 8 < n.h <= 72 and not n.weight and not any(k in seen for k in map(id, [*n.below(), *n.up()]))]
    return sorted(near, key=lambda n: n.order)


def _bare_boxes(root: Node, c: Node, near: list[Node]) -> list[Node]:
    """Small nameless things beside or under the right half of the text box: buttons that nobody called a button."""
    seen = {id(k) for n in near for k in [n, *n.up(), *n.below()]}
    hits = [
        n for n in root.below("group", "image")
        if id(n) not in seen and 14 <= n.w <= 64 and 14 <= n.h <= 64 and not n.weight and not n.name and not n.within(c)
        and c.x + c.w / 2 < n.x + n.w / 2 <= c.right + 90 and c.y - 8 <= n.y + n.h / 2 <= c.y + c.h + 64
    ]
    outer = {id(p) for n in hits for p in n.up()}
    return [n for n in hits if id(n) not in outer]


def _best_word(nodes: Iterable[Node], words: Words, kind: str) -> tuple[Node | None, str]:
    best: Node | None = None
    score = 0.0
    for n in nodes:
        s = float(words(kind, n.label))
        if n.flags & DISABLED:
            s -= 0.5
        if s > score:
            best, score = n, s
    if best is not None:
        return best, "word"
    for n in nodes:
        said = any(words(k, n.label) for k in ("voice", "attach", "other_action", "copy")) or _MODEL.search(n.label)
        if not said and re.search(rf"(?<!tab)(?:^|[\s_-]){kind}(?:[\s_-]|$)", n.tokens, re.I):
            return n, "class"
    return None, ""


def _row_label(n: Node, words: Words) -> tuple[str, str, bool]:
    """Title, status and unread mark out of one row's texts. The title is the first line; below it comes a preview."""
    title, status, unread = "", "", False
    texts = [t.text.strip() for t in n.below("text") if t.text.strip()] or [n.label.strip()]
    spoken = squash(n.name)

    def said(k: str, t: str) -> bool:
        """Is the state all this says? A time or a count may stand after it, and after "needs you" also what for."""
        hit = words(k, t)
        rest = words.after(k, t) if hit == 1 else ""
        return hit == 2 or (hit == 1 and (
            k == "unread" or (k == "running" and bool(_TIMED.search(rest))) or bool(_TIME_ONLY.fullmatch(rest)) or (k == "waiting" and rest[:1] in (":", "："))
        )) or (k == "running" and bool(_GOING_ON.fullmatch(t.strip())))

    def state(i: int, t: str) -> str:
        """The state a line gives. A title may be called "Working with pandas", and a preview begin with "failed": so it has
        to be all there is to the line. Below the title it may stand beside a time: "3 小时前 · 运行中"."""
        kinds = ("running", "waiting", "failed", "unread")
        if not i or i >= len(texts):
            return next((k for k in kinds if words(k, t) == 2 or (i and words(k, t))), "")
        parts = [t, *(re.split(r"\s*[·•|｜]\s*", t) if len(t) <= 40 else ())]
        return next((k for part in parts for k in kinds if said(k, part)), "")

    lines = [(t, state(i, t)) for i, t in enumerate([*texts, *(k.name for k in n.below("image") if k.name)])]
    aside = [bool(_AGE.match(norm(t)) or re.fullmatch(r"\d+\s*(?:条对话|条消息|条|messages?|chats?)?", norm(t))) for t in texts]
    if squash(texts[0]) == (spoken or squash(texts[0])) and all(s or a for (_, s), a in zip(lines, aside)):
        lines[0] = (texts[0], "")  # nothing else there could be the title
    for i, (t, says) in enumerate(lines):
        if says == "waiting":
            status = "waiting_user"
        elif says == "unread":
            unread = True
        elif says:
            status = status or {"failed": "error"}.get(says, says)
        elif i >= len(texts) or (aside[i] and len(texts) > 1) or (spoken and squash(t) not in spoken):
            continue  # hidden hints ("pinned chat") are not part of the entry's own name
        elif len(title) < 2:
            title = t  # the letter in a round avatar gives way to what follows
    return re.sub(r"\s+", " ", title or n.label).strip(), status, unread


def _row_actions(n: Node, words: Words) -> bool:
    """Whether the small "more / archive" button of a list entry belongs to this control."""
    near = list(n.below("button", "menubutton"))
    if n.parent is not None and len(n.parent.kids) <= 4:
        near += [k for k in n.parent.kids if k is not n and k.kind in ("button", "menubutton")]
        near += [g for k in n.parent.kids if k is not n and k.kind == "group" and len(k.kids) <= 3 for g in k.kids if g.kind in ("button", "menubutton")]
    return any(words("row_menu", b.label) for b in near)


def _row_groups(root: Node, words: Words, edge: int, W: int, plain: bool) -> list[tuple[str, str, str, list[Node]]]:
    """Look-alike controls left of the text box, one group per look. plain: also entries that are bare boxes or menu
    items to the outside world, which is what a list looks like when nobody thought of screen readers."""
    found: list[tuple[Node, tuple, str]] = []
    taken: set[int] = set()
    for n in root.below(*(("group", "menuitem") if plain else _PRESSABLE)):
        if n.kind in ("cell", "check") or n.w < 34 or n.w > 0.46 * W or n.x >= edge or n.right > edge + 24:
            continue
        if any(id(p) in taken for p in n.up()):
            continue
        if plain:
            if n.w < 90 or n.h > 120 or not 1 < n.weight <= 240 or sum(1 for _ in n.below("text")) > 4:
                continue
            if any(k.label.strip() and not words("row_menu", k.label) for k in n.below("input", "field", *_PRESSABLE)):
                continue  # a box with buttons of its own is not an entry
            if _holds_entries(n):
                continue
        elif n.kind == "menuitem":
            continue
        if n.kind in ("row", "item"):
            # A native list row usually wraps the button that opens it.
            inner = [k for k in n.below("button", "link") if k.w > 0.6 * n.w and k.label.strip()]
            if len(inner) == 1:
                continue
            if sum(1 for _ in n.below("row", "item")):
                continue
        if not n.label.strip():
            continue
        if any(True for _ in n.below("row", "item", "list")) or any(p.kind == "heading" for p in list(n.up())[:2]):
            continue  # a folder that contains the entries, or the name above them
        taken.add(id(n))
        ident = "" if _AUTO_ID.search(n.ident or n.dom) and not _ROW_MARK.search(n.ident) else re.split(r"[.:/_-]?[a-z]?_?[0-9a-f]{6,}|\d+$", n.ident or n.dom)[0]
        found.append((n, (n.kind, n.x // 6, n.w // 6), ident))
    groups: dict[tuple, dict[frozenset[str], list[Node]]] = {}
    shared = Counter((look, ident) for _, look, ident in found)
    for n, look, ident in found:
        mark = _ROW_MARK.search(ident) if shared[look, ident] == 1 else None
        if mark:
            ident = ident[: mark.end()]  # what follows is this conversation's own: random letters, or its title
        groups.setdefault((*look, ident), {}).setdefault(frozenset(n.cls.split()), []).append(n)
    out = []
    for (kind, _x, _w, ident), looks in groups.items():
        # The entry that is open has a class or two of its own: a loner goes with the look-alikes it stands among.
        many = {look: ns for look, ns in looks.items() if len(ns) > 1}
        for look, ns in looks.items():
            if len(ns) == 1:
                near = [m for m in many if _alike(look, m) and min(abs(ns[0].order - k.order) for k in many[m]) <= 40]
                if near:
                    many[max(near, key=lambda m: len(look & m))].extend(ns)
                else:
                    many[look] = ns
        out += [(kind, " ".join(sorted(look)), ident, sorted(ns, key=lambda n: n.order)) for look, ns in many.items()]
    return out


def _holds_entries(n: Node) -> bool:
    """A short list as a whole is no bigger than an entry with a preview; but what is in it looks alike, one below the
    other, or can be focused by itself."""
    kids = [k for k in n.below("group") if k.weight and k.w > 0.8 * n.w]
    if not n.flags & FOCUSABLE and sum(1 for k in kids if k.flags & FOCUSABLE) > 1:
        return True
    looks = [(k.cls, k.x, k.w) for k in kids if k.cls]
    return len(looks) > len(set(looks))


def _entries(hits: list[Node]) -> list[Node]:
    """Of everything a rule matches ("whatever is under chat-list"), the list entries: not the frame around them all, nor
    the texts within each."""
    out: list[Node] = []
    for n in hits:  # in reading order, so what is outside comes first
        if n.label.strip() and n.h <= 150 and not _holds_entries(n) and not (out and n.within(out[-1])):
            out.append(n)
    return out or hits


def _alike(a: frozenset[str], b: frozenset[str]) -> bool:
    return bool(a & b) and (a <= b or b <= a or len(a & b) >= 0.5 * len(a | b))


def _starts_new(label: str, words: Words) -> bool:
    return words("new", label) == 2 or bool(words("new", label) and re.match(r"新.?[聊对会话]|new (?:chat|conv|sess|thread)", norm(label)))


def _new_ones(root: Node, words: Words) -> list[Node]:
    """Everything called "New chat": the button, but also each conversation that has no other name yet."""
    out: list[Node] = []
    for n in root.below(*_PRESSABLE):
        if words("new", n.label) == 2 and not any(n.within(k) for k in out):
            out.append(n)
    return out


def _find_rows(root: Node, words: Words, composer: Node | None, W: int) -> tuple[list[Node], str]:
    """The conversations in the list, and "shape", or "guess" when hardly anything but looking alike speaks for them."""
    edge = composer.x if composer is not None else root.x + W * 0.4
    new = _new_ones(root, words)

    def elsewhere(ns: list[Node]) -> list[Node]:
        return [k for k in new if not any(k.within(n) or n.within(k) for n in ns)]

    good: list[tuple[float, list[Node]]] = []
    spare: list[list[Node]] = []
    for plain in (False, True):
        for kind, cls, ident, ns in _by_heading(_row_groups(root, words, edge, W, plain), words):
            labels = [n.label for n in ns]
            if len(ns) == 1 and words("login", labels[0]):
                continue  # "sign in to see your history" where the history would be
            starts = any(_starts_new(t, words) for t in labels) and not elsewhere(ns)
            nav = (sum(1 for t in labels if words("nav", t) == 2) + starts) / len(ns)
            s = 3.0 * sum(1 for n in ns if _row_actions(n, words)) / len(ns) - (4.0 * nav if nav >= 0.3 else 0.0)
            s += 2.0 if _ROW_MARK.search(f"{cls} {ident}") else 0.0
            s += 2.0 if any(_AGE.match(norm(t.text)) for n in ns for t in n.below("text")) else 0.0
            s += 1.0 if len(ns) >= 4 else 0.5 if len(ns) > 1 else 0.0
            s += 0.5 if sum(len(t) for t in labels) / len(ns) > 7 else 0.0
            head = _heading_before(ns[0])
            s += 1.5 if head and words("history_head", re.sub(r"[（(]\d+[)）]", "", head)) else 0.0
            s += 1.0 if any(words("history_head", p.name) for p in ns[0].up() if p.name) else 0.0
            s -= 2.0 if kind == "tab" else 0.0
            if s >= (2.0 if len(ns) > 1 else 2.8):
                good.append((s, ns))
            elif len(ns) >= 3 and nav < 0.3 and not _NAV_MARK.search(f"{cls} {ident}"):
                spare.append(ns)
        if good:
            break
        if spare:
            # Features ("Trash", "Templates") may look just like the conversations beside them.
            good.append((1.0, max(spare, key=lambda ns: (not any(words("nav", n.label) == 2 or _starts_new(n.label, words) for n in ns), len(ns)))))
            break
    rows = [n for s, ns in good for n in ns if words("nav", n.label) != 2 and not (n.flags & EXPANDED and _is_folder(n))]
    button = next(iter(elsewhere(rows) or new), None)
    rows = [n for n in rows if words("new", n.label) != 2 or not (button is None or n.within(button) or button.within(n))]
    return sorted(rows, key=lambda n: n.order), "shape" if good and max(s for s, _ in good) >= 2.0 else "guess"


def _by_heading(groups: Iterable[tuple[str, str, str, list[Node]]], words: Words) -> Iterator[tuple[str, str, str, list[Node]]]:
    """Without class names "Search" and "Settings" look the same as the conversations below them. What is under one
    heading belongs together."""
    for kind, cls, ident, ns in groups:
        if any(words("nav", n.label) == 2 or _starts_new(n.label, words) for n in ns):
            parts: dict[str, list[Node]] = {}
            for n in ns:
                parts.setdefault(_heading_before(n), []).append(n)
            if len(parts) == 1:  # no heading between them, but perhaps a frame around the features
                held: dict[int, int] = {}
                for n in ns:
                    for p in n.up():
                        held[p.i] = held.get(p.i, 0) + 1
                home = {n.i: next((p.i for p in n.up() if held[p.i] > 1), n.i) for n in ns}
                features = {home[n.i] for n in ns if words("nav", n.label) == 2 or _starts_new(n.label, words)}
                parts = {}
                for n in ns:
                    parts.setdefault(str(home[n.i]) if home[n.i] in features else "", []).append(n)
            if len(parts) > 1:
                for part in parts.values():
                    yield kind, cls, ident, part
                continue
        yield kind, cls, ident, ns


def _is_folder(n: Node) -> bool:
    return bool(n.parent is not None and any(k is not n and any(True for _ in k.below("row", "item", "link", "button")) and k.weight > n.weight for k in n.parent.kids))


def _heading_before(n: Node) -> str:
    """The nearest heading or short label above a list entry: its project or its date."""
    node = n
    for _ in range(6):
        p = node.parent
        if p is None:
            return ""
        for k in reversed(p.kids[: p.kids.index(node)]):
            if k.kind == n.kind or any(b.kind == n.kind and abs(b.w - n.w) < 8 for b in k.below(n.kind)):
                continue  # another entry
            head = k if k.kind == "heading" else next(k.below("heading"), None)
            if head is None and k.kind in ("text", "group") and 0 < k.weight <= 24:
                head = k if k.kind == "text" else next(k.below("text"), None)
            if head is not None and head.label.strip():
                return re.sub(r"\s+", " ", head.label).strip()
        node = p
    return ""


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) / max(1, min(a[2] - a[0], b[2] - b[0]))


def _find_transcript(root: Node, composer: Node | None, rows: list[Node], H: int) -> Node | None:
    if composer is None:
        areas = [n for n in root.below("scroll", "group", "page") if n.weight and not any(r.within(n) for r in rows[:1])]
        return max(areas, key=lambda n: (n.weight, -n.order), default=None)
    cb = composer.box()
    side = set()
    for r in rows:
        side.update(id(p) for p in r.up())
    best: tuple[float, Node] | None = None
    node, level = composer, 0
    for p in composer.up():
        for k in p.kids:
            if k is node or k.kind in ("skip", "menu", "button", "menubutton") or not k.weight or id(k) in side:
                continue
            b = k.box()
            if _overlap(b, cb) < 0.5 or b[1] >= cb[1] + 4 or b[2] - b[0] < 0.4 * (cb[2] - cb[0]):
                continue
            tall = b[3] - b[1]
            if tall < 0.12 * H and k.weight < 400:
                continue  # a header or a hint above the text box
            s = k.weight * 0.85**level
            if best is None or s > best[0]:
                best = (s, k)
        node = p
        level += 1
    return best[1] if best else None


# ---- messages

_USER_MARK = re.compile(r"^\s*(?:(?:you said|you asked|you wrote|user said|你说|您说|我说|用户说|你问)\s*(?:[:：]|$)|(?:user|your) (?:message|prompt)\s*$|用户消息\s*$)", re.I)
_AI_MARK = re.compile(  # a group is a name somebody may have given
    r"^\s*(?!you\b|your\b|user\b|你|您|我说|用户)(?:(\S.{0,40}?)\s*(?:\bsaid|\bsays|\bresponded|\breplied|说|回答|回复)\s*[:：]"
    # Without a colon only after a name: "answer in one word" ends like it, too.
    r"|(?:((?-i:[A-Z])[\w.-]*(?: (?-i:[A-Z\d])[\w.-]*){0,2})|(\S{1,4})?(?:助手|智能体|豆包|元宝|千问|通义|文心一言|清言|星火|混元))\s*(?:\bsaid|\bsays|\bresponded|\breplied|说|回答|回复)\s*$"
    r"|(?:智能体|助手|assistant|agent|ai|bot)\s*(?:正在(?:工作|思考|回复|生成).*|is (?:working|thinking|typing).*|message|response)\s*$)",
    re.I,
)
_USER_NAME = {"you", "你", "您", "我", "user", "用户", "me"}
_USER_CLASS = re.compile(
    r"(?:^|[\s_/:.-])(?:user|human|self|my)[_-]?(?:message|msg|bubble|query|turn|content|prompt|row|item|text)"
    r"|(?:message|msg|bubble|turn|chat)[_-]*(?:user|human|self|mine|right|out)\b|(?:is|from|role|type)[_-]?(?:user|human|me)\b|userMessage|UserMessage|user-query",
)
_AI_CLASS = re.compile(
    r"(?:^|[\s_/:.-])(?:assistant|bot|ai|agent|model)[_-]?(?:message|msg|bubble|turn|content|response|reply|answer|row|item|text)"
    r"|(?:message|msg|bubble|turn|chat)[_-]*(?:assistant|bot|ai|agent|model|left|in)\b|(?:is|from|role|type)[_-]?(?:assistant|bot|ai|model)\b"
    r"|assistantMessage|AssistantMessage|markdown-body|model-response",
)
_AT_WORK = (
    r"(?:正在)?(?:深度)?(?:思考|生成|运行|处理|准备|回复|输入|加载|连接|搜索|检索|分析|整理|规划|执行|读取|调用|排队|响应)\S{0,6}中[….]*"
    r"|等待\S{0,8}(?:响应|回复|返回|输出|生成)[….]*|(?:thinking|working|generating|running|loading|connecting|preparing|waiting(?: for (?:a )?(?:response|reply|model))?)[….]*"
)
_STATUS_LINE = re.compile(
    r"^(?:(?:已(?:完成|取消|停止|(?:深度)?思考|处理)|总?用时|总耗时|耗时|思考(?:了|用时)?|深度思考|worked|thought|reasoned|finished|ran|took|elapsed).{0,24}?"
    r"\d+\s*(?:秒|分钟?|小时|ms|s|sec\w*|m|min\w*|h|hours?)(?![a-z]).{0,20}"
    rf"|(?:正在)?(?:思考|生成|运行|处理|深度思考|推理)(?:过程)?[….]*|(?:thought process|reasoning|thoughts)|{_AT_WORK}"
    r"|\S{0,24}\s?(?:正在\S.{0,16}|is (?:working|thinking|typing|generating|running|writing)\b.{0,24})(?:…|\.{2,3}))$",
    re.I,
)
_WORKING = re.compile(rf"(?:正在|\b(?:thinking|working|generating|running|typing|writing)\b).{{0,24}}(?:…|\.{{2,3}})$|^(?:{_AT_WORK})$", re.I)
_CAUTION = r"(?:can make mistakes|may (?:display|produce) inaccurate|double-check|AI\s*(?:工具|生成)|由\s*AI\s*生成|仅供参考|未必正确|可能(?:会)?(?:出错|不准确)|请核查|请仔细甄别|注意核实)"
# How long and how much an answer took, up to where an app may add a name or a place of its own.
_SPENT = (r"^\d{1,2}[:：]\d{2}(?:[:：]\d{2})?\s*[·•|,，-]\s*[~约]?[\d.,]+\s*k?\s*(?:tokens?|tok/s|字|s|秒)(?![a-z])", r"^[~约]?[\d.,]+\s*k?\s*tokens?\s*[·•|,，/-]\s*[\d.,]+")
_FOOTNOTE = re.compile(rf"{_CAUTION}|{_SPENT[0]}.{{0,30}}$|{_SPENT[1]}\s*\S{{1,8}}$", re.I)
_FOOTNOTE_ONLY = re.compile(rf"{_CAUTION}|{_SPENT[0]}|{_SPENT[1]}(?:\s*(?:tok/s|tokens?|ms|s|秒|字)(?![a-z]))?", re.I)
_HOWTO = re.compile(r"^use the (?:up and down )?arrow keys", re.I)
_INLINE_SUB = ("AXStrongStyleGroup", "AXEmphasisStyleGroup", "AXCodeStyleGroup", "AXDeleteStyleGroup", "AXInsertStyleGroup")


def _inline(n: Node) -> str:
    """The text of a run inside a paragraph, with bold, code and links kept as Markdown."""
    if n.kind in ("text",):
        return n.text
    if n.kind in ("marker", "skip", "menu"):
        return ""
    if n.kind == "image":
        return ""
    inner = "".join(_inline(k) for k in n.kids)
    if n.kind in ("button", "menubutton", "tab", "check"):
        return inner or n.name
    if n.kind == "link":
        t = (inner or n.name).strip()
        return f"[{t}]({n.url})" if n.url.startswith("http") and t and t != n.url else t
    core = inner.strip()
    if core and "\n" not in core:
        lead, tail = inner[: len(inner) - len(inner.lstrip())], inner[len(inner.rstrip()) :]
        if n.sub == "AXStrongStyleGroup":
            return f"{lead}**{core}**{tail}"
        if n.sub == "AXEmphasisStyleGroup":
            return f"{lead}*{core}*{tail}"
        if n.sub == "AXCodeStyleGroup" and "`" not in core:
            return f"{lead}`{core}`{tail}"
    return inner


def _is_inline(n: Node) -> bool:
    if n.kind in ("text", "link") or n.sub in _INLINE_SUB:
        return True
    if n.kind == "group" and n.role == "Edit":
        return True
    return n.kind == "group" and 0 < len(n.kids) <= 3 and n.h <= 40 and all(k.kind in ("text", "image") for k in n.kids) and not n.cls and n.role != "AXGroup"


def _is_code(n: Node) -> bool:
    if n.sub == "AXCodeStyleGroup" or re.search(r"(?:^|[\s_-])(?:code-?block|hljs|shiki|language-\w+|code__|prism)", n.cls, re.I):
        return "\n" in "".join(t.text for t in n.below("text")).strip("\n")
    return False


def _table(n: Node) -> str:
    rows = [r for r in n.below("row") if r.kids]
    lines = []
    for r in rows:
        cells = [re.sub(r"\s+", " ", _inline(c)).replace("|", "\\|").strip() for c in r.kids if c.kind != "skip"]
        if any(cells):
            lines.append("| " + " | ".join(cells) + " |")
            if len(lines) == 1:
                lines.append("|" + " --- |" * len(cells))
    return "\n".join(lines)


def _goes_on(a: Node, b: Node, left: int, right: int) -> bool:
    """Whether text b goes on where a stopped, like the pieces of one sentence (words that fade in one by one, a line
    that wraps). Labels that merely sit beside or under each other keep a gap."""
    word = len(b.text.strip()) <= 3
    flat = min(a.h, b.h) <= 3 or b.jumpy  # scrolled out of sight heights are squashed, and while it moves they are not of one moment: only x still tells
    if abs(a.right - b.x) <= 4 and (flat or abs(a.y - b.y) <= 4):
        return True
    if min(a.h, b.h) > 3 and a.h > 1.5 * b.h and (abs(a.y + a.h - b.y - b.h) <= 6 or b.jumpy and word) and b.x > left + 4:
        return True  # a ended somewhere inside its last line
    # On the next line only a word or less: a longer text there is a line of its own.
    return word and a.right >= right - 2.2 * max(b.h, 16) and b.x <= left + 4 and (flat or -2 <= b.y - (a.y + a.h) <= 10)


def _stacked(texts: list[Node], right: int) -> bool:
    """Lines that end early and go on below without a line break are separate labels (a name, a time, a status), not the
    pieces of one paragraph."""
    if any(t.text in ("\n", "\r\n") for t in texts):
        return False
    return any(min(a.h, b.h) > 3 and b.y >= a.y + a.h - 2 and abs(b.x - a.right) > 4 and a.right < right - max(6 * b.h, 0.3 * (right - b.x)) for a, b in zip(texts, texts[1:]))


def _older_than_its_box(a: Node, b: Node, before: Node | None) -> bool:
    """Its words were read before others were put into it, its box afterwards: up to b there is room for more than it says."""
    em = 0.74 * b.h
    wide = sum(em for c in a.text if ord(c) >= 0x2E80 or c in "“”‘’…—")
    narrow = 0.52 * em * (len(a.text) - wide / em)
    lines = 1 + round((a.h - b.h) / (1.25 * b.h))
    room = a.w if lines == 1 else (lines - 1) * a.w + (b.x - a.x if b.x > a.x + 2 else a.w)
    if lines > 1 and before is not None and abs(before.y - a.y) <= 4:
        room -= max(0, before.right - a.x)  # it begins behind that, in the middle of its first line
    return room - wide - narrow > 2.5 * em + 0.05 * wide + 0.3 * narrow + 1.5 * em * (lines - 1)


def _in_one_piece(texts: list[Node], kids: Sequence[Node] = ()) -> list[Node]:
    """An app that lets words fade in one by one puts them together again while it is being read: some are there twice then,
    in the text before them on the same line, and some are gone. The next look has it all; up to there it is sure.
    kids: all there is on these lines. Where code or a link stands between two texts, nothing is missing there."""
    out: list[Node] = []
    for i, b in enumerate(texts):
        if len(b.text.strip()) <= 3 and any(3 < a.h <= 1.5 * b.h and abs(a.y - b.y) <= 4 and a.x < b.x < a.right - 3 and b.text in a.text for a in texts[max(0, i - 12) : i]):
            continue
        a = out[-1] if out else None
        if a is not None and b.jumpy and b.h > 3 and len(texts) - i > 1 and all(len(t.text.strip()) <= 3 for t in texts[i:]):
            if any(a.order < k.order < b.order and k.kind != "text" and k.w > 0 for k in kids):
                out.append(b)
                continue
            if abs(a.y - b.y) <= 4 and b.x - a.right > 2 * b.h:
                break
            if len(a.text.strip()) > 3 and a.h >= 0.8 * b.h and _older_than_its_box(a, b, out[-2] if len(out) > 1 else None):
                break
        out.append(b)
    return out


def _beside(a: Node, b: Node) -> bool:
    """b follows a on the same line."""
    return -6 <= b.x - a.right <= 64 and (min(a.h, b.h) <= 3 or abs(a.y + a.h / 2 - b.y - b.h / 2) <= 12)


def _covered(k: Node, after: "Node | None") -> bool:
    """Text for screen readers lies underneath the visible text of the same line ("done" under a tick)."""
    if after is not None and after.kind == "group":
        after = next(after.below("text"), None)
    if after is None or k.kind != "text" or after.kind != "text" or not 3 < k.h <= 40 or not 3 < after.h:
        return False
    return abs((k.y + k.h / 2) - (after.y + min(after.h, k.h) / 2)) <= 18 and k.x - 24 <= after.x < k.right - 12


def _list(n: Node, depth: int = 0) -> str:
    out = []
    count = 0
    for item in n.kids:
        if item.kind == "skip":
            continue
        count += 1
        mark = next((k.text.strip() for k in item.kids[:2] if k.kind == "marker" or re.fullmatch(r"\s*(?:[•◦▪–-]|\d+[.)、])\s*", k.text or "")), "")
        bullet = f"{count}." if re.match(r"\d", mark) else "-"
        body, nested = [], []
        parts = item.kids if item.kind != "text" else [item]
        for j, k in enumerate(parts):
            if k.kind == "marker" or (mark and k.text.strip() == mark) or _covered(k, parts[j + 1] if j + 1 < len(parts) else None):
                continue
            if k.kind == "list":
                nested.append(_list(k, depth + 1))
            elif k.kind == "table":
                nested.append(_table(k))
            elif _is_code(k):
                nested.append(_fence(k))
            else:
                sub = next(k.below("list"), None)
                if sub is not None and k.kind == "group":
                    body.append("".join(_inline(g) for g in k.kids if not sub.within(g)))
                    nested.append(_list(sub, depth + 1))
                else:
                    body.append(_inline(k))
        line = re.sub(r"\s*\n\s*", " ", "".join(body)).strip()
        if line or nested:
            out.append("  " * depth + f"{bullet} {line}".rstrip())
            out += [x for x in nested if x]
    return "\n".join(out)


def _fence(n: Node) -> str:
    code = "".join(t.text for t in n.below("text")).strip("\n")
    lang = re.search(r"language-(\w+)", " ".join([n.cls, *(k.cls for k in n.below())]))
    return f"```{lang.group(1) if lang else ''}\n{code}\n```"


@dataclass
class _Block:
    node: Node
    kind: str  # text | mark | step | tools | gap
    text: str = ""
    who: str = ""
    inline: bool = False


_HIDDEN = re.compile(r"(?:^|\s)(?:sr-only|visually-hidden|screen-reader\S*|a11y-\S*|offscreen)(?:\s|$)", re.I)


def _speaks(n: Node) -> bool:
    """Hidden text is for screen readers; the only part worth reading is who says the next message."""
    t = n.label.strip()
    return bool(_USER_MARK.match(t) or _AI_MARK.match(t))


def _blocks(n: Node, words: Words, app: str) -> Iterator[_Block]:
    """The transcript as a flat run of paragraphs, tables, buttons and speaker marks, in reading order."""
    kids = [k for k in n.kids if k.kind not in ("skip", "menu", "input", "field") and not (_HIDDEN.search(k.cls) and not _speaks(k))]
    styled = any(k.sub in _INLINE_SUB or k.kind == "link" or (k.kind == "group" and _is_inline(k)) for k in kids)
    texts = [k for k in kids if k.kind == "text"]
    para = bool(texts) and all(_is_inline(k) or k.kind == "image" or (k.kind in ("button", "menubutton") and not _action(k, words)) for k in kids)
    if para and app and norm(texts[0].text) == norm(app) and any(_STATUS_LINE.match(t.text.strip()) for t in texts[1:]):
        para = False  # its name, "working for 7 s" and the words below: lines of their own, read while they were being moved
    if len(sure := _in_one_piece(texts, kids)) < len(texts):
        kids, texts = [k for k in kids if k.kind != "text" or any(k is t for t in sure)], sure
    if para and (styled or any(k.text in ("\n", "\r\n") for k in texts) or (len(kids) > len(texts) and not _stacked(texts, n.box()[2]))):
        body = "".join(_inline(k) for k in kids).strip()
        if body:
            yield _Block(n, "text", body)
        return
    prev: Node | None = None
    run: list[str] = []
    run_at = n
    left, _, right, _ = n.box()

    def alone(k: Node) -> bool:
        """A name by itself, not a word of a sentence that arrives in pieces."""
        return len(kids) > 1 and not any(_goes_on(a, b, left, right) for a, b in zip(texts, texts[1:]) if k in (a, b))

    def flush() -> Iterator[_Block]:
        nonlocal run
        body = "".join(run).strip()
        run = []
        if body:
            yield _Block(run_at, "text", body)

    for k in kids:
        if k.kind == "text":
            t = k.text
            if _USER_MARK.match(t) and (len(t) < 60 or "sr-only" in f"{k.cls} {n.cls}" or k.w <= 2):
                yield from flush()
                yield _Block(k, "mark", who="user")
            elif _AI_MARK.match(t) and (len(t) < 60 or "sr-only" in f"{k.cls} {n.cls}" or k.w <= 2):
                yield from flush()
                yield _Block(k, "mark", who="assistant")
            elif norm(t) in _USER_NAME and alone(k):
                yield from flush()
                yield _Block(k, "mark", who="user?")
            elif app and norm(t) == norm(app):
                yield from flush()
                yield _Block(k, "mark", who="assistant?")
            else:
                if run and not (prev is not None and prev.kind == "text" and _goes_on(prev, k, left, right)):
                    yield from flush()
                if not squash("".join(run)):
                    run_at = k  # not at a character nobody sees before it
                run.append(t)
            prev = k
            continue
        yield from flush()
        prev = k
        if k.kind == "heading":
            t = _inline(k).strip() or k.name
            if _USER_MARK.match(t):
                yield _Block(k, "mark", who="user")
            elif _AI_MARK.match(t):
                yield _Block(k, "mark", who="assistant")
            elif norm(t) in _USER_NAME:
                yield _Block(k, "mark", who="user?")
            elif app and norm(t) == norm(app):
                yield _Block(k, "mark", who="assistant?")
            elif t:
                level = int(k.value) if k.value.isdigit() and 1 <= int(k.value) <= 6 else 3
                yield _Block(k, "text", f"{'#' * level} {t}" if len(t) < 200 and "\n" not in t else t)
        elif k.kind == "list":
            if _is_turn_list(k):
                yield from _blocks(k, words, app)
            else:
                body = _list(k)
                if body.strip():
                    yield _Block(k, "text", body)
        elif k.kind == "table":
            yield _Block(k, "text", _table(k))
        elif _is_code(k):
            yield _Block(k, "text", _fence(k))
        elif k.kind in ("button", "menubutton", "tab", "check"):
            what = _action(k, words)
            if what:
                yield _Block(k, "tools", who=what)
            elif 2 <= len(k.label.strip()) <= 160 and k.weight + len(k.name) > 0:
                yield _Block(k, "step", re.sub(r"\s+", " ", k.label).strip())
        elif k.kind == "image":
            if k.w >= 90 and k.h >= 60:
                yield _Block(k, "text", f"[图片{('：' + k.name[:40]) if k.name and '/' not in k.name else ''}]")
        elif k.kind == "link":
            if app and norm(k.label) == norm(app):
                yield _Block(k, "mark", who="assistant?")  # the brand in a page's header
            else:
                yield _Block(k, "text", _inline(k))
        elif k.kind == "toolbar":
            for b in k.below("button", "menubutton"):
                yield _Block(b, "tools", who=_action(b, words) or "other")
        else:
            yield from _blocks(k, words, app)
    yield from flush()


def _right_behind(a: Node, b: Node) -> bool:
    """The next piece of the same line, though that is just being moved down: of its pieces, some are where they were."""
    return 0 <= b.x - a.right <= 24 and (b.jumpy or len(b.label) <= 12 and abs(b.y - a.y) <= 1.5 * max(a.h, b.h, 1))


def _thoughts(n: Node, top: Node) -> Node | None:
    """The box of which this line ("thinking", "thought for 3 seconds") is the heading and the rest, set in a little, what it
    thought. An answer below such a line stands where the line does."""
    head = n
    for p in n.up():
        if p is top:
            return None
        rest = [t for t in p.below("text", "marker") if t.text.strip() and not t.within(head)]
        if not rest:
            head = p
            continue
        # Where its words begin: a button that is only a frame when pointed at reaches some pixels further to the left than the answer.
        x = min((t.x for t in head.below("text") if t.text.strip()), default=n.x if n.kind == "text" else head.box()[0] + 8)
        inside = all(t.order > n.order and t.box()[0] >= x + 8 for t in rest)
        # Code or a list is set in as well, but nobody thinks in these alone.
        words = any(t.kind == "text" and not any(q.kind in ("list", "table", "item") or _is_code(q) for q in t.up() if q is not p and q.within(p)) for t in rest)
        return p if inside and words else None
    return None


def _is_turn_list(n: Node) -> bool:
    """A list whose entries are whole messages, not bullets."""
    kids = [k for k in n.kids if k.kind != "skip"]
    if any(k.kind == "marker" or re.fullmatch(r"\s*(?:[•◦▪]|\d+[.)、])\s*", k.text or "") for item in kids for k in item.kids[:2]):
        return False
    return any(sum(1 for _ in item.below("button", "menubutton", "heading", "list")) > 0 for item in kids) or any(item.weight > 600 for item in kids)


def _action(n: Node, words: Words) -> str:
    label = n.label
    for kind in ("edit", "again", "rate", "copy", "voice", "other_action", "row_menu"):
        if words(kind, label):
            return kind
    return "other" if not label.strip() else ""


def _class_who(n: Node, top: Node) -> str:
    return next((who for _, who in _class_boxes(n, top)), "")


def _class_boxes(n: Node, top: Node) -> Iterator[tuple[Node, str]]:
    """The boxes around a control whose class says whose message is in them, the innermost first."""
    for p in [n, *n.up()]:
        if p is top:
            break
        marks = re.sub(r"user-content-\S*", "", p.tokens)  # what Markdown renderers put before every heading's id
        if _USER_CLASS.search(marks):
            yield p, "user"
        elif _AI_CLASS.search(marks):
            yield p, "assistant"


def _mark_scope(mark: Node, marks: set[int], top: Node) -> Node | None:
    """The frame that holds just this speaker's message, or None when the page is flat and the mark counts until the
    next one."""
    for p in mark.up():
        if p is top or sum(1 for m in p.below() if id(m) in marks) > 1:
            return None
        if p.weight > mark.weight + 1:
            return p
    return None


def read_messages(top: Node, words: Words, *, app: str = "", profile: dict[str, Any] | None = None, sent: Iterable[str] = (), skip: Iterable[Node] = ()) -> list[Message]:
    rules = (profile or {}).get("pick") or {}
    user_rule, ai_rule, drop_rule = rules.get("user"), rules.get("assistant"), rules.get("ignore")
    mine = {squash(s) for s in sent if squash(s)}
    out_of = {id(n) for n in skip}
    blocks = [b for b in _blocks(top, words, app) if not any(id(p) in out_of for p in [b.node, *b.node.up()])]
    blocks = [b for b in blocks if b.kind != "text" or squash(b.text)]  # some editors end every line with a character nobody sees
    if drop_rule:
        blocks = [b for b in blocks if not any(_matches(p, drop_rule) for p in [b.node, *b.node.up()])]
    # Bare names ("You", the app's own name) only count as marks when both sides are labelled that way.
    bare = {b.who for b in blocks if b.kind == "mark" and b.who.endswith("?")}
    if bare != {"user?", "assistant?"}:
        # An app that signs only its own answers: its name opens an answer.
        for b in blocks:
            if b.kind == "mark" and b.who == "user?":
                b.kind, b.text = "text", b.node.text or b.node.name
    marks = {id(b.node) for b in blocks if b.kind == "mark"}
    both = {b.who.rstrip("?") for b in blocks if b.kind == "mark"} == {"user", "assistant"}
    lefts = sorted(b.node.box()[0] for b in blocks if b.kind == "text" and b.node.w > 0)
    rights = sorted(b.node.box()[2] for b in blocks if b.kind == "text" and b.node.w > 0)
    lines = sorted(b.node.h for b in blocks if b.kind == "text" and b.node.kind == "text" and 0 < b.node.h < 60 and not _AGE.match(norm(b.text)))
    usual = lines[len(lines) // 2] if lines else 0  # how high a line of text is
    tb = top.box()
    left = lefts[len(lefts) // 12] if lefts else tb[0]
    right = max(rights[-1 - len(rights) // 25] if rights else tb[2], left + 1)
    wide = max(right - left, 1)

    bubbles: dict[int, bool | None] = {}  # None: not at the right

    def at_right(n: Node) -> bool:
        x0, _, x1, _ = n.box()
        return x1 > x0 and x0 - left > max(48, 0.1 * wide) and right - x1 < 0.12 * wide

    def alone(p: Node) -> bool:
        """Nothing is written to the left of it: it is no column of a table or a card beside another."""
        x0, y0, _, y1 = p.box()
        return not any(b.kind == "text" and b.node.box()[2] <= x0 + 8 and b.node.box()[1] < y1 and b.node.box()[3] > y0 and not _AGE.match(norm(b.text)) and not b.node.within(p) for b in blocks)

    def shape_who(n: Node) -> str:
        if wide < 200:
            return ""
        if at_right(n):
            return "user"
        # A short line in a message of several does not reach the right; the bubble around it does.
        for p in n.up():
            if p is top:
                break
            if id(p) not in bubbles:
                # A bubble is as wide as its longest line; an indented part of an answer goes on to the right however short it is.
                tight = at_right(p) and max((t.right for t in p.below("text") if squash(t.text)), default=0) >= p.box()[2] - 48
                bubbles[id(p)] = alone(p) if tight else None
            if bubbles[id(p)] is not None:
                return "user" if bubbles[id(p)] else ""
        return ""

    out: list[Message] = []
    cur: Message | None = None
    flat = ""  # speaker of the last mark on a flat page
    scopes: list[tuple[Node, str]] = []
    closed = True
    ended = 0  # what stands under an answer (its time, "regenerate", a row of buttons) was just passed
    after_tools: Node | None = None  # the last button of a message, or a note beside it
    after_status: Node | None = None  # a line like "thinking", or a tip printed beside it
    status_in: Node | None = None  # the box that line is in
    last_text: Node | None = None
    told_by = ""  # what told who said that
    thinks: Node | None = None  # the box with its thoughts, see _thoughts
    # Under what I say, some apps have the time and a button to copy at the right; under an answer they stand at the left.
    sides = any(b.kind == "tools" and b.node.x - left <= 0.05 * wide for b in blocks)

    def under_mine(button: Node, said: list[Node]) -> bool:
        row = button.parent
        if not sides or row is None or row is top or row.weight > 40:
            return False
        x0, _, x1, _ = row.box()
        if not (x0 > left + 0.5 * wide and right - x1 <= 0.03 * wide):
            return False
        # Above a piece of code or a table such a row stands at the right as well: then it is not under all that was said, or goes on below it.
        box = next((p for p in row.up() if any(squash(t.text) and not t.within(row) for t in p.below("text"))), top)
        return box is not top and all(t.within(box) for t in said) and max(t.right for t in said) > x0 and not any(
            t.order > button.order and squash(t.text) and not t.within(row) for t in box.below("text"))

    def all_of_it(n: Node, text: str) -> bool:
        """Is this the only text in a box known to hold one message? "3 days" or "14:30" is an answer then, not a time."""
        boxes = [p for p in [n, *n.up()] if (user_rule and _matches(p, user_rule)) or (ai_rule and _matches(p, ai_rule)) or any(p is s for s, _ in scopes)]
        boxes += [p for p, _ in _class_boxes(n, top)]
        if not boxes:
            return False

        def small(t: Node) -> bool:
            return 0 < t.h < 0.85 * usual

        if small(n):
            return False
        box = min(boxes, key=lambda p: p.weight)
        others = [t for t in box.below("text", "image") if not t.within(n) and t is not n and not any(id(m) in marks for m in [t, *t.up()])]
        return not any(
            t.w >= 90 and t.h >= 60 if t.kind == "image"
            else squash(t.text) and not (small(t) and _AGE.match(norm(t.text))) and not _FOOTNOTE.search(t.text) and not _STATUS_LINE.match(t.text.strip())
            and not any(p.kind in ("button", "menubutton") for p in t.up())
            for t in others
        )

    def put(who: str) -> Message:
        nonlocal cur, closed
        if cur is None or cur.role != who or (closed and who == "user"):
            cur = Message(who)
            out.append(cur)
        closed = False
        return cur

    for b in blocks:
        n = b.node
        if b.kind == "mark":
            who = b.who.rstrip("?")
            scope = _mark_scope(n, marks, top)
            if scope is not None:
                scopes.append((scope, who))
            else:
                flat = who
            closed = True
            after_tools = None
            continue
        if b.kind == "tools":
            if b.who == "edit" and cur is not None and cur.role == "assistant" and len(out) >= 1 and not marks and last_text is not None and not _class_who(last_text, top):
                # Only my own messages can be edited; the shape did not tell (a message as wide as the page).
                if not any(k == "step" for k, _ in cur.parts) and (len(out) == 1 or out[-2].role == "assistant"):
                    cur.role, cur.by = "user", "edit"
            elif not ended and cur is not None and cur.role == "assistant" and not told_by:
                k = cur.cuts[-1] if cur.cuts else 0
                if cur.parts[k:] and all(kind == "text" for kind, _ in cur.parts[k:]) and under_mine(n, cur.at[k:]):
                    if k:
                        cur = cur.take(k)
                        out.append(cur)
                    cur.role, cur.by = "user", "row"
            after_tools = n
            closed = True
            ended += 2 if b.who in ("rate", "again") else 1  # one button alone may be "copy" at a piece of code
            continue
        text = b.text
        if thinks is not None and n.within(thinks):
            if b.kind == "text" and cur is not None:
                cur.thinking = f"{cur.thinking}\n\n{text}".strip()
            continue
        thinks = None
        if after_status is not None and len(text) <= 80 and "\n" not in text and n.within(status_in) and (_beside(after_status, n) or _right_behind(after_status, n)):
            after_status = n
            continue
        after_status = None
        if b.kind == "text":
            if after_tools is not None and len(text) <= 40 and "\n" not in text:
                foot = after_tools.parent  # the row of buttons; on a flat page it holds the messages as well
                if foot is None or foot is top or (last_text is not None and last_text.within(foot)):
                    foot = None
                moved = n.jumpy and n.parent is not top and after_tools.within(n.parent) and -6 <= n.x - after_tools.right <= 64
                if moved or _beside(after_tools, n) or (foot is not None and foot.weight <= 80 and any(p is foot for p in list(n.up())[:3])):
                    after_tools = n
                    continue  # time, cost and model name printed beside the buttons
            if _HOWTO.match(text) or words("earlier", text) or (_AGE.match(norm(text)) and not all_of_it(n, text)):
                continue
            if _FOOTNOTE.search(text) and len(text) < 90:
                ended = 2
                continue
        elif words("earlier", text):
            continue
        who, by = "", "profile"
        if user_rule and any(_matches(p, user_rule) for p in [n, *n.up()]):
            who = "user"
        elif ai_rule and any(_matches(p, ai_rule) for p in [n, *n.up()]):
            who = "assistant"
        if not who:
            who, by = next((w for s, w in reversed(scopes) if n.within(s)), ""), "word"
        if not who and flat and (both or b.kind == "text"):
            who = flat
            if not both:
                flat = ""  # only one side is announced: it says nothing about what comes later
        if not who:
            who, by = _class_who(n, top), "class"
        own = squash(UPLOAD.sub(" ", text))
        if not who and (own in mine or not own):
            who, by = "user", "sent"
        if not who and b.kind == "text":
            who, by = shape_who(n), "shape"
        who, by = (who, by) if who else ("assistant", "")
        after_tools = None
        if b.kind == "step" or (b.kind == "text" and _STATUS_LINE.match(text) and len(text) < 70 and who == "assistant"):
            if who == "user":
                continue  # "show more" and the like inside my own message
            if b.kind == "text" and n.kind == "text":
                after_status, status_in = n, n.parent
            m = put("assistant")
            if _THOUGHT.match(text) and len(text) <= 40:
                thinks = _thoughts(n, top)
            told = squash(text)
            # The caption beside a button repeats what the button is called.
            while m.parts and m.parts[-1][0] == "text" and len(m.parts[-1][1]) < 160 and squash(m.parts[-1][1]) in told:
                m.take(len(m.parts) - 1)
            if m.parts and m.parts[-1][0] == "text":
                # Work after an answer starts the next part, so that the order stays and finished parts never change.
                cur = m = Message("assistant")
                out.append(m)
            if not m.parts or m.parts[-1] != ("step", text):
                m.parts.append(("step", text))
                m.at.append(n)
            ended = 0
            continue
        closed = closed or (by == "sent" and own != "")  # word for word what I sent: that is all of it
        m = put(who)
        if m.parts and m.parts[-1][0] == "step" and squash(text) in squash(m.parts[-1][1]):
            continue
        if ended > 1:
            m.cuts.append(len(m.parts))
        ended = 0
        m.parts.append(("text", text))
        m.at.append(n)
        if by and not (m.sure or m.by and by == "shape"):
            m.by = by
        last_text, told_by = n, by
    if not any(m.role == "user" and m.by != "sent" for m in out):
        out = _guess_sides(out)
    return [m for m in out if m.told().markdown or m.steps]


_THOUGHT = re.compile(r"^(?:已?(?:经)?(?:深度)?(?:思考|推理)|(?:thought|thinking|reasoned|reasoning)\b)", re.I)


def _guess_sides(messages: list[Message]) -> list[Message]:
    """For a page on which nothing tells who said what: what stands between the end of an answer, or the top of the page,
    and a line like "thought for 3 seconds" was the question."""
    out: list[Message] = []
    for i, m in enumerate(messages):
        out.append(m)
        after = messages[i + 1] if i + 1 < len(messages) else None
        if m.role != "assistant" or m.by or after is None or after.by or not after.parts or after.parts[0][0] != "step" or not _THOUGHT.match(after.parts[0][1]):
            continue
        k = m.cuts[-1] if m.cuts else 0 if i == 0 or messages[i - 1].role == "user" else -1
        if k < 0 or not m.parts[k:] or any(kind == "step" for kind, _ in m.parts[k:]):
            continue
        q = m if k == 0 else m.take(k)
        q.role, q.by = "user", "guess"
        if q is not m:
            out.append(q)
    return out


def _no_more_than_thoughts(messages: list[Message]) -> None:
    """It is over, and there is nothing below its thoughts: then they were the answer, or are all there will be."""
    last = messages[-1] if messages else None
    if last is not None and last.thinking and not last.markdown:
        last.parts.append(("text", last.thinking))
        last.thinking = ""
        last.told()


def _still_working(messages: list[Message]) -> bool:
    """A status line at the very end ("thinking", "generating...") is taken off: it tells that an answer is being written, and
    goes away with it."""
    found = False
    while messages and messages[-1].parts and messages[-1].parts[-1][0] == "step" and _WORKING.search(messages[-1].parts[-1][1]):
        found = True
        last = messages[-1]
        last.take(len(last.parts) - 1)
        if not last.parts:
            messages.pop()
    return found


# ---- everything together

def _shown_title(root: Node, composer: Node | None, app: str) -> tuple[str, str]:
    """Name and address of the conversation on screen, from the page or the window."""
    pages = [p for p in root.below("page") if composer is None or composer.within(p)]
    page = pages[-1] if pages else None
    for raw in ((page.name if page else ""), root.name):
        s = re.sub(r"\s+", " ", raw).strip()
        if app:
            s = re.sub(rf"\s*[-–—|·]\s*{re.escape(app)}[^-–—|·]*$", "", s, flags=re.I)
            s = re.sub(rf"^{re.escape(app)}\s*[-–—|·]\s*", "", s, flags=re.I)
        if s and norm(s) != norm(app):
            return s, (page.url if page else "")
    return "", (page.url if page else "")


_ON_CLASS = re.compile(r"(?:^|[_-])(?:active|selected|current|checked|is-?open|on)(?:$|[_-])|Active|Selected|Current", re.I)


def own_class(rows: list[Row], row: Row) -> str:
    """The one word that only this entry has in its class, "" when there is none or more than one."""
    rest = {c for r in rows if r is not row for c in r.node.cls.split()}
    own = {c for c in row.node.cls.split() if ":" not in c} - rest
    return own.pop() if len(own) == 1 and len(rows) > 1 else ""


def _odd_one(rows: list[Row], on: str = "") -> Row | None:
    """The one entry whose class says "active"; on: what this app was seen to call it."""
    if len(rows) < 2:
        return None
    count: dict[str, int] = {}
    for r in rows:
        for c in set(r.node.cls.split()):
            count[c] = count.get(c, 0) + 1
    odd = [r for r in rows if any(count[c] == 1 and ":" not in c and (c == on or _ON_CLASS.search(c)) for c in r.node.cls.split())]
    return odd[0] if len(odd) == 1 else None


def _row_key(n: Node, title: str) -> str:
    """Something that names the conversation for good: its address or its own id, not a number made up at each start."""
    if n.url and not n.url.endswith("#") and re.search(r"[0-9a-f-]{8,}|/\w{6,}$", n.url, re.I):
        return n.url
    raw = n.ident or n.dom
    if raw and not re.match(r"^(?:_r_|:r|radix-|base-ui|headlessui|react-aria|mui-|el-id|\d+$)", raw, re.I):
        return raw
    return title


_DIALOG = re.compile(r"dialog|sheet|对话框", re.I)


def _find_dialog(root: Node, composer: Node | None, transcript: Node | None) -> Node | None:
    """A window inside the window that keeps everybody from the conversation: an update notice, a login, a question."""
    best = None
    for n in root.below("group", "window"):
        x0, y0, x1, y1 = n.box()
        if not _DIALOG.search(f"{n.role} {n.sub}") or x1 - x0 < 120 or y1 - y0 < 60 or not n.weight or (composer is not None and composer.within(n)):
            continue
        if composer is not None:
            b = (transcript or composer).box()
            cx, cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue  # a cookie notice in a corner is in nobody's way
        best = n  # the innermost one is the last
    return best


def _has_actions(n: Node, words: Words) -> bool:
    return any(_action(b, words) in ("copy", "rate", "again", "edit") for b in n.below("button", "menubutton"))


def analyse(tree: dict[str, Any], *, app: str = "", profile: dict[str, Any] | None = None, sent: Iterable[str] = (), messages: bool = True, on: str = "") -> UIMap:
    profile = profile or {}
    rules = profile.get("pick") or {}
    words = Words(profile.get("words"))
    m = UIMap(window=str(tree.get("window") or ""))
    root = m.root = parse(tree)
    if root is None:
        m.problems.append({"part": "tree", "why": "软件没有交出界面内容"})
        return m
    b = root.box()
    W, H = max(1, b[2] - b[0]), max(1, b[3] - b[1])

    def chosen(part: str) -> Node | None:
        hits = pick(root, rules.get(part))
        if hits:
            m.how[part] = "profile"
            return hits[0]
        return None

    m.composer = chosen("composer")
    if m.composer is None:
        m.composer, how = _find_composer(root, words, W, H, b[1])
        if how:
            m.how["composer"] = how
    near = m.near = _buttons_near(root, m.composer, H) if m.composer is not None else []
    m.attached = [n for n in near if _DETACH.search(norm(n.label))]
    for part in ("send", "stop"):
        node = chosen(part)
        if node is None:
            node, how = _best_word(near, words, part)
            if how:
                m.how[part] = how
        setattr(m, part, node)
    if m.stop is not None and m.stop is m.send:
        m.send = None
    if m.composer is not None and m.send is None and m.stop is None:
        near += _bare_boxes(root, m.composer, near)

    row_nodes = _entries(pick(root, rules.get("conversation")))
    if row_nodes:
        m.how["conversations"] = "profile"
    else:
        row_nodes, how = _find_rows(root, words, m.composer, W)
        if row_nodes:
            m.how["conversations"] = how
    m.listed = row_nodes

    m.new = chosen("new")
    if m.new is None:
        there = [n for n in root.below("button", "link", "tab", "menubutton", "menuitem") if words("new", n.label) and not words("nav", n.label)]
        # "New chat history…" will do as well, "New Bot" will not.
        there = [n for n in there if not any(n.within(r) for r in row_nodes)]
        left = [n for n in there if words("new", n.label) == 2] or [n for n in there if _starts_new(n.label, words)]
        if not left:
            left = [n for n in root.below("group", "text") if words("new", n.label) == 2 and 0 < n.weight <= 24 and n.x < (m.composer.x if m.composer is not None else W)][:1]
        if left:
            m.new = min(left, key=lambda n: (n.kind == "menubutton", n.x, n.order))
            m.how["new"] = "word"

    m.title, m.url = _shown_title(root, m.composer, app)
    m.transcript = chosen("transcript") or (_find_transcript(root, m.composer, row_nodes, H) if messages else None)
    if m.transcript is not None and "transcript" not in m.how:
        m.how["transcript"] = "shape"

    model = chosen("model")
    if model is None:
        options = [n for n in near if _MODEL.search(n.label) and not words("send", n.label) and not re.search(r"environment|project|folder|branch|环境|项目|文件夹|分支|工作区", n.label, re.I)]
        model = max(options, key=lambda n: (2 * bool(re.search(r"模型|\bmodel\b", n.label, re.I)) + bool(re.search(r"\d", n.label)) + (n.kind == "menubutton"), -n.order), default=None)
        if model is not None:
            m.how["model"] = "word"
    m.model = model
    if m.how.get("composer") == "shape" and (m.send or m.stop or m.model or any(words(k, n.label) for n in near for k in ("attach", "voice"))):
        m.how["composer"] = "near"  # nameless, but it sits with the buttons of a chat

    heads: list[tuple[bool, str]] = []
    if m.composer is not None:
        # The page and the window may both only carry the app's name: the title is then printed above the messages.
        tb = m.transcript.box() if m.transcript is not None else m.composer.box()
        floor = max(tb[1], b[1] + 0.08 * H) + 8 if m.transcript is not None else b[1] + 0.08 * H
        for n in root.below("heading", "text", "button", "menubutton"):
            if n.x < tb[0] - 40 or n.h < 9 or not (floor - 90 <= n.y and n.y + n.h <= floor) or not 1 < len(n.label) <= 160:
                continue
            if any(p.kind in ("menu", "menuitem") for p in n.up()) or any(words(k, n.label) > (n.kind in ("heading", "text")) for k in ("other_action", "row_menu", "search", "nav")):
                continue  # (a title may well begin with "search" or "translate")
            if norm(n.label) != norm(app):
                heads.append((n.kind in ("heading", "text"), re.sub(r"\s+", " ", n.label).strip()))

    seen: dict[tuple[int, str], int] = {}
    known: set[str] = set()
    ids = {id(n) for n in row_nodes}
    for n in row_nodes:
        title, status, unread = _row_label(n, words)
        if not title:
            continue
        key = _row_key(n, title)
        # The same conversation may be listed twice (under its project and under "recent"); two with one name in the
        # same list are different ones.
        home = next((p for p in n.up() if sum(1 for q in p.below(n.kind) if id(q) in ids) > 1), root)
        nth = seen[(home.i, key)] = seen.get((home.i, key), 0) + 1
        if nth > 1:
            key = f"{key}#{nth}"
        if key in known:
            continue
        known.add(key)
        age = next((t.text.strip() for t in n.below("text") if _AGE.match(norm(t.text))), "")
        m.rows.append(Row(title, n, key, _heading_before(n), status, unread, bool(n.flags & (SELECTED | CURRENT)), age))
    if not any(r.current for r in m.rows):
        odd = _odd_one(m.rows, on)
        if odd is not None:
            odd.current = True
    if not any(r.current for r in m.rows):
        wants = [*(t for _, t in heads), m.title]
        while re.search(r"\s[-–—|·]\s", wants[-1]):
            wants.append(re.sub(r"\s+[-–—|·]\s+(?:(?!\s[-–—|·]\s).)*$", "", wants[-1]))  # "name - project - app"
        for want in wants:
            same = [r for r in m.rows if want and norm(r.title) == norm(want)]
            if same:
                same[0].current = len(same) == 1
                break
    cur = m.current()
    if cur is not None:
        m.title = cur.title
    elif not m.title or norm(m.title) == norm(app):
        m.title = next((t for plain, t in heads if plain), m.title)

    if m.composer is not None:
        yes = [n for n in root.below("button", "menubutton") if words("approve", n.label) and n not in near and n.x >= (m.composer.x - 60)]
        no = [n for n in root.below("button", "menubutton") if words("deny", n.label) and n.x >= (m.composer.x - 60)]
        for y in yes:
            mates = [d for d in no if any(p.within(q) for p in d.up() for q in list(y.up())[:3])]
            if mates:
                m.approvals += [k for k in [y, *mates] if k not in m.approvals]

    front = _find_dialog(root, m.composer, m.transcript)
    if front is not None:
        m.dialog = re.sub(r"\s+", " ", " ".join(t.text for t in front.below("text")))[:240].strip()
        m.approvals += [n for n in front.below("button") if 0 < len(n.label.strip()) <= 40 and n not in m.approvals][:6]

    if m.approvals:
        m.asks = m.dialog or _asked_for(m.approvals, [n for n in (m.composer, m.transcript) if n is not None])
    m.scrolled_up = any(words("to_bottom", n.label) for n in root.below("button"))
    if messages and m.transcript is not None:
        m.messages = read_messages(m.transcript, words, app=app, profile=profile, sent=sent, skip=[*m.approvals, *([front] if front is not None else [])])
        mine = [x.by for x in m.messages if x.role == "user"]
        if mine:
            m.how["user"] = min(mine, key=("profile", "word", "class", "edit", "row", "shape", "sent", "guess", "").index)
        if m.composer is None:
            if not any(x.role == "user" and x.sure for x in m.messages):
                m.messages = []  # a login or settings page, whatever it says
        elif mine:
            if m.how.get("composer") == "shape":
                m.how["composer"] = "chat"  # nameless, but right under a conversation
        elif m.current() is None:
            # A new, empty page: the text box is in the middle, or there is a greeting and nothing to copy or rate.
            little = sum(len(x.markdown) for x in m.messages) < 600 and not _has_actions(m.transcript, words)
            if little or m.composer.y + m.composer.h < b[1] + 0.78 * H:
                m.greeting, m.messages = m.messages, []
        m.working = _still_working(m.messages)
        if not m.working and m.stop is None:
            _no_more_than_thoughts(m.messages)
    login = any(words("login", n.label) == 2 for n in root.below("button", "link") if n.h > 3)
    _judge(m, tree, login)
    return m


def _asked_for(buttons: list[Node], apart: list[Node]) -> str:
    """The words of the smallest box around some buttons that has any of its own, but not one with the whole page in it."""
    own = {squash(b.label) for b in buttons}
    for p in buttons[0].up():
        if any(n.within(p) for n in apart):
            break
        if all(b.within(p) for b in buttons):
            said = [t.text for t in p.below("text") if squash(t.text) and squash(t.text) not in own]
            if said:
                return re.sub(r"\s+", " ", " ".join(said))[:2000].strip()
    return ""


def age_ms(text: str) -> int:
    """"3h", "54天前", "昨天" -> the moment meant, in epoch milliseconds; 0 when unknown."""
    s = norm(text)
    if not s:
        return 0
    now = time.time()
    if s in ("刚刚", "just now", "今天", "today"):
        return int(now * 1000)
    if s in ("昨天", "yesterday"):
        return int((now - 86400) * 1000)
    if s == "前天":
        return int((now - 2 * 86400) * 1000)
    m = re.match(r"(\d+)\s*(秒|分钟|分|小时|天|周|个月|月|年|mo|min|sec|s|m|hours?|hr|h|days?|d|w|y)", s)
    if not m or re.match(r"\d+月\d", s):
        return 0
    unit = {"秒": 1, "s": 1, "sec": 1, "分": 60, "分钟": 60, "m": 60, "min": 60, "小时": 3600, "h": 3600, "hr": 3600, "hour": 3600, "hours": 3600, "天": 86400, "d": 86400,
            "day": 86400, "days": 86400, "周": 604800, "w": 604800, "个月": 2592000, "月": 2592000, "mo": 2592000, "年": 31536000, "y": 31536000}[m.group(2)]
    return int((now - int(m.group(1)) * unit) * 1000)


def _judge(m: UIMap, tree: dict[str, Any], login: bool) -> None:
    """What is missing, in words a user understands and an AI can act on."""

    def say(part: str, why: str) -> None:
        m.problems.append({"part": part, "why": why})

    if tree.get("truncated"):
        say("tree", "窗口内容太多，只读到一部分")
    if m.dialog:
        say("dialog", f"软件里弹着一个窗口：{m.dialog[:60]}")
    if login and (m.composer is None or not m.rows):
        say("login", "这个软件还没登录，要先在电脑上登录")
    if m.composer is None and not m.dialog:
        say("composer", "没认出输入框，发不了消息")
    if not m.rows and not login and not m.dialog:
        say("conversations", "没认出对话列表，只能看电脑上正开着的那个对话")
    if not any(x.role == "user" for x in m.messages) and (len(m.messages) > 1 or sum(1 for x in m.messages for k, _ in x.parts if k == "text") > 2):
        say("user", "分不清哪些是你说的、哪些是它说的")
    if m.new is None and not m.dialog:
        say("new", "没认出「新建对话」按钮")
