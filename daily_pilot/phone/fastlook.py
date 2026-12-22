"""The controls on the phone's screen in a fraction of a second.

`uiautomator dump` takes about 4 seconds and briefly switches off the accessibility services, ours included. Android can
also print the view tree of the activity in front (`dumpsys activity <component>`): under half a second, with every
view's class, box, resource id and whether it can be tapped, but without any text. The text comes from reading the
screenshot (OCR), and the two are put together here: a box takes the words inside it as its name.

What it cannot see, and says so instead of guessing: a pop-up or dialog on top (another window, not in that tree), and the
inside of a web page or of an app drawn with Compose or Flutter (one single view). The words are still read there.
The parser is the full tier's (`engine/scripts/vtree.py`), which has been used on real apps for months.
"""

from __future__ import annotations

import importlib.util
import re
import zlib
from typing import Any

from daily_pilot import REPO_ROOT
from daily_pilot.phone.adb import run_adb

_VTREE: Any = None

# One trip to the phone: which window is in front, whether the screen is on, the view tree of the activity in front.
# The tree is a few hundred kilobytes of text, so it is compressed where the phone has gzip (over the internet that
# decides whether this takes one second or five).
_SCRIPT = (
    "w=$(dumpsys window | grep mCurrentFocus); f=$(echo \"$w\" | grep -v '=null' | head -1); [ -z \"$f\" ] && f=$(echo \"$w\" | head -1); "
    "echo \"$f\"; dumpsys power | grep -m1 mWakefulness=; "
    "u=$(echo \"$f\" | sed -n 's/.* u\\([0-9]*\\) .*/\\1/p'); c=$(echo \"$f\" | sed -n 's/.* u[0-9]* \\([^ ]*\\/[^ ]*\\)}.*/\\1/p'); "
    "[ -n \"$c\" ] && dumpsys activity --user ${u:-0} \"$c\""
)
_FOCUS = re.compile(r"\bu(\d+) ([\w.]+)/([\w.$]+)")


def _vtree() -> Any:
    global _VTREE
    if _VTREE is None:
        spec = importlib.util.spec_from_file_location("daily_pilot_vtree", REPO_ROOT / "engine" / "scripts" / "vtree.py")
        mod = importlib.util.module_from_spec(spec)      # type: ignore[arg-type]
        spec.loader.exec_module(mod)                      # type: ignore[union-attr]
        _VTREE = mod
    return _VTREE


def _unpack(raw: bytes) -> str:
    if raw[:2] == b"\x1f\x8b":
        d = zlib.decompressobj(31)
        raw = d.decompress(raw) + d.flush()
    return raw.decode("utf-8", errors="replace")


def read_view(serial: str) -> dict[str, Any]:
    """{ok, why, package, activity, screen_on (None: could not tell), width, height, boxes: [{box, id, cls, edit, sel}]}."""
    out: dict[str, Any] = {"ok": False, "why": "", "package": "", "activity": "", "screen_on": None, "width": 0, "height": 0, "boxes": []}
    try:
        p = run_adb(["exec-out", f"({_SCRIPT}) 2>/dev/null | (gzip -1 2>/dev/null || cat)"], serial=serial, timeout=10, binary=True)
        text = _unpack(p.stdout)
        lines = text.splitlines()
        focus = lines[0] if lines and "mCurrentFocus" in lines[0] else ""
        m = _FOCUS.search(focus)
        if m:
            out.update(package=m.group(2), activity=m.group(3))
        w = re.search(r"mWakefulness=(\w+)", "\n".join(lines[:3]))
        if w:
            out["screen_on"] = w.group(1) == "Awake"
        vt = _vtree()
        if not focus or not vt.focus_is_main_window(focus):
            return {**out, "why": "最上面是弹窗或系统窗口，控件要靠文字识别"}
        views, width, height = vt.parse(text)
        if not views:
            return {**out, "why": "这一页读不出控件"}
        owner = vt.tree_owner(text)
        if m and owner and owner != m.group(2):
            return {**out, "why": "读到的不是最前面这个应用的控件"}
        boxes = [{"box": b["box"], "id": b["rid"], "cls": b["cls"], "edit": bool(b["edit"]), "sel": bool(b.get("sel"))}
                 for b in vt.clickable_boxes(views, width, height)]
        return {**out, "ok": True, "width": width, "height": height, "boxes": boxes}
    except Exception as exc:
        return {**out, "why": f"读控件失败：{type(exc).__name__}"}


def _icon_name(rid: str) -> str:
    """Words from a resource id that people wrote ("btn_search" -> "search"); nothing for shuffled ones ("kfy")."""
    parts = [w for w in re.split(r"[_\W]+|(?<=[a-z])(?=[A-Z])", rid) if w]
    words = [w.lower() for w in parts if w.lower() not in _FILLER and len(w) > 2]
    return " ".join(words) if len(parts) > 1 or (words and len(rid) > 5) else ""


_FILLER = {"btn", "button", "iv", "img", "image", "icon", "ic", "tv", "view", "layout", "container", "root", "id", "rl", "ll", "fl", "cl", "item"}


def elements(view: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The boxes that can be tapped, named by the words inside them (or by their resource id), in reading order."""
    out = []
    for b in view["boxes"]:
        x1, y1, x2, y2 = b["box"]
        inside = [r for r in rows if x1 <= r["cx"] <= x2 and y1 <= r["cy"] <= y2]
        if len(inside) > 12:        # a keyboard or a whole panel marked as one button: its centre means nothing
            continue
        inside.sort(key=lambda r: (r["cy"] // 24, r["cx"]))
        text = " ".join(str(r["text"]) for r in inside).strip()
        desc = "" if text else _icon_name(b["id"])
        el = {"text": text, "desc": desc, "label": text or desc, "clickable": True, "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
              "bounds": [x1, y1, x2, y2], "id": b["id"]}
        if b["edit"]:
            el["editable"] = True
        if b["sel"]:
            el["selected"] = True
        out.append(el)
    out.sort(key=lambda e: (e["bounds"][1] // 40, e["cx"]))
    return out
