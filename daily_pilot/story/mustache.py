"""A tiny logic-less template renderer (Mustache subset) so story themes stay plain HTML/CSS.

Supported syntax (enough for themes, zero dependencies):

    {{name}}              HTML-escaped value (dotted paths allowed: {{person.name}})
    {{{name}}} / {{&name}} raw value (pre-built HTML, CSS, data URIs)
    {{#name}}...{{/name}}  section: repeats for each item of a list, renders once for a truthy
                           value (dicts become the new context), skipped for falsy/empty values
                           (None, False, the number 0, "", [], {})
    {{^name}}...{{/name}}  inverted section: renders only when the value is falsy/empty
    {{.}}                  the current item itself (lists of plain strings)
    {{! comment }}         ignored

Lookups walk outward through enclosing contexts, like Mustache.
"""

from __future__ import annotations

import html
import re
from typing import Any

_TAG = re.compile(r"\{\{\{\s*(.+?)\s*\}\}\}|\{\{\s*([#^/&!]?)\s*(.*?)\s*\}\}", re.S)


class TemplateError(ValueError):
    pass


def _parse(template: str) -> list[Any]:
    """Compile into a nested token list: ("text", s) | ("var", name, raw) | ("sec", name, inverted, children)."""
    root: list[Any] = []
    stack: list[tuple[str, list[Any]]] = [("", root)]
    pos = 0
    for m in _TAG.finditer(template):
        if m.start() > pos:
            stack[-1][1].append(("text", template[pos:m.start()]))
        pos = m.end()
        if m.group(1) is not None:
            stack[-1][1].append(("var", m.group(1), True))
            continue
        kind, name = m.group(2), m.group(3)
        if kind == "!":
            continue
        if kind in ("#", "^"):
            children: list[Any] = []
            stack[-1][1].append(("sec", name, kind == "^", children))
            stack.append((name, children))
        elif kind == "/":
            if len(stack) == 1 or stack[-1][0] != name:
                raise TemplateError(f"unexpected closing tag {{{{/{name}}}}}")
            stack.pop()
        else:
            stack[-1][1].append(("var", name, kind == "&"))
    if pos < len(template):
        stack[-1][1].append(("text", template[pos:]))
    if len(stack) != 1:
        raise TemplateError(f"unclosed section {{{{#{stack[-1][0]}}}}}")
    return root


_MISSING = object()


def _lookup(name: str, ctx_stack: list[Any]) -> Any:
    if name == ".":
        return ctx_stack[-1]
    first, *rest = name.split(".")
    value: Any = _MISSING
    for ctx in reversed(ctx_stack):
        if isinstance(ctx, dict) and first in ctx:
            value = ctx[first]
            break
    if value is _MISSING:
        return None
    for part in rest:
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return None
    return value


def _truthy(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, (str, list, tuple, dict)) and len(value) == 0:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0:
        return False   # "另外还有 {{n}} 件" must not be printed for n = 0
    return True


def _render(tokens: list[Any], ctx_stack: list[Any], out: list[str]) -> None:
    for tok in tokens:
        kind = tok[0]
        if kind == "text":
            out.append(tok[1])
        elif kind == "var":
            value = _lookup(tok[1], ctx_stack)
            if value is None or value is False:
                continue
            text = value if isinstance(value, str) else str(value)
            out.append(text if tok[2] else html.escape(text, quote=True))
        else:
            _, name, inverted, children = tok
            value = _lookup(name, ctx_stack)
            if inverted:
                if not _truthy(value):
                    _render(children, ctx_stack, out)
                continue
            if not _truthy(value):
                continue
            items = value if isinstance(value, (list, tuple)) else [value]
            for item in items:
                ctx_stack.append(item)
                _render(children, ctx_stack, out)
                ctx_stack.pop()


def render(template: str, context: dict[str, Any]) -> str:
    out: list[str] = []
    _render(_parse(template), [context], out)
    return "".join(out)
