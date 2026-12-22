"""Turn the simple HTML an app puts on the clipboard into the Markdown the phone draws."""

from __future__ import annotations

import re
from html.parser import HTMLParser

_WRAP = {"strong": "**", "b": "**", "em": "*", "i": "*", "del": "~~", "s": "~~"}


class _Markdown(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.lists: list[list] = []  # [tag, number of the next item]
        self.pre = False
        self.quote = 0
        self.cell: list[str] | None = None  # text of the table cell being read
        self.row: list[str] = []
        self.rows = 0
        self.href = ""

    def _add(self, text: str) -> None:
        (self.out if self.cell is None else self.cell).append(text)

    def _block(self) -> None:
        if self.cell is None and not self.pre:
            self.out.append("\n\n" + "> " * self.quote)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in _WRAP:
            self._add(_WRAP[tag])
        elif tag == "br":
            self._add("\n" if self.cell is None else " ")
        elif tag == "hr":
            self.out.append("\n\n---\n\n")
        elif tag == "pre":
            self.pre = True
            self.out.append("\n\n```")
        elif tag == "code":
            if self.pre:
                self.out.append(a.get("class", "").replace("language-", "").split(" ")[0] + "\n")
            else:
                self._add("`")
        elif tag == "a":
            self.href = a.get("href", "")
            self._add("[")
        elif tag in ("ul", "ol"):
            self.lists.append([tag, int(a["start"]) if a.get("start", "").isdigit() else 1])
        elif tag == "li" and self.lists:
            kind, n = self.lists[-1]
            self.lists[-1][1] += 1
            self.out.append("\n" + "  " * (len(self.lists) - 1) + ("- " if kind == "ul" else f"{n}. ") + "\0")
        elif tag == "blockquote":
            self.quote += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self._block()
            self._add("#" * int(tag[1]) + " ")
        elif tag == "p":
            self._block()
        elif tag == "table":
            self.rows = 0
            self.out.append("\n\n")
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _WRAP:
            self._add(_WRAP[tag])
        elif tag == "pre":
            self.pre = False
            self.out.append(("" if self.out and self.out[-1].endswith("\n") else "\n") + "```\n\n")
        elif tag == "code" and not self.pre:
            self._add("`")
        elif tag == "a":
            self._add(f"]({self.href})")
        elif tag in ("ul", "ol") and self.lists:
            self.lists.pop()
            if not self.lists:
                self.out.append("\n\n")
        elif tag == "blockquote":
            self.quote -= 1
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip().replace("|", "\\|"))
            self.cell = None
        elif tag == "tr" and self.row:
            self.out.append("| " + " | ".join(self.row) + " |\n")
            self.rows += 1
            if self.rows == 1:
                self.out.append("|" + " --- |" * len(self.row) + "\n")
        elif tag == "table":
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        self._add(data)


def html_to_markdown(html: str) -> str:
    parser = _Markdown()
    parser.feed(html)
    parser.close()
    text = "".join(parser.out)
    text = re.sub(r"\0\s*", "", text)  # the paragraph inside a list item belongs on the item's own line
    parts = text.split("```")
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\n{3,}", "\n\n", parts[i])
    return "```".join(parts).strip()
