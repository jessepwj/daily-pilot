"""`daily-pilot story ...` commands: look at, restyle, re-render, export and demo the daily comic."""

from __future__ import annotations

import argparse
import html
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import tempfile
import time
import webbrowser
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot.config import apply_answers, home_dir, load_config
from daily_pilot.record.vault import get_vault_dir
from daily_pilot.story.packs import list_packs, load_pack
from daily_pilot.story.render import (
    current_theme,
    export_day_html,
    list_days,
    list_themes,
    publish_story,
    rebuild_all,
    story_dir,
)
from daily_pilot.textio import read_text_any

DEMO_FILE = Path(__file__).resolve().parent / "demo.json"
DEMO_WEEK_FILE = Path(__file__).resolve().parent / "demo_week.json"


def register(sub: argparse._SubParsersAction) -> None:
    sp = sub.add_parser("story", help="每日连环画：把整理好的一天画成普通人爱看的图文故事（查看 / 换样式 / 导出 / 演示）")
    st = sp.add_subparsers(dest="story_cmd", required=False)

    st.add_parser("status", help="查看连环画当前样式、画面包、已画天数和文件位置")
    st.add_parser("scenes", help="列出可选的画面（场景键 + 中文名 + 适用情况），供 AI 整理时给每一格选图")
    st.add_parser("themes", help="列出全部页面样式（漫画分格 / 绘本 / 手账等）")
    th = st.add_parser("theme", help="切换默认页面样式，并把已有的每一天按新样式重画")
    th.add_argument("theme_id", help="样式 ID（先用 `daily-pilot story themes` 查看），或 auto=每天自动挑")
    st.add_parser("packs", help="列出可用的画面包（主角和画风）")
    pk = st.add_parser("pack", help="切换画面包，并把已有的每一天重画")
    pk.add_argument("pack_id")

    find = st.add_parser("find", help="只读查找已生成画册中的记录，附日期和出处")
    find.add_argument("query", nargs="?", default="", help="用空格分隔关键词，也可输入 12月3日")
    find.add_argument("--person", default="", help="只看直接提到这个名字的记录")
    find.add_argument("--kind", default="", choices=["decision", "todo", "carry", "done", "person", "note"])
    find.add_argument("--from-day", default="", help="起始日期 YYYY-MM-DD")
    find.add_argument("--to-day", default="", help="结束日期 YYYY-MM-DD")
    find.add_argument("--limit", type=int, default=20)

    brief = st.add_parser("brief", help="会前查一个人，返回最近提到的约定、行动和出处")
    brief.add_argument("person", help="画册上的完整名字")

    hist = st.add_parser("history", help="在电脑上生成一份事项变化快照，只关联已有画册中的事项")
    hist.add_argument("--open", action="store_true", help="生成后在浏览器打开")

    op = st.add_parser("open", help="在浏览器里打开连环画（默认打开最新一天）")
    op.add_argument("--date", default=None, help="YYYY-MM-DD（默认最新一天）")
    op.add_argument("--album", action="store_true", help="打开画册首页（全部日子）")
    op.add_argument("--recall", action="store_true", help="跨天找决定与待办、对照两天、摘录原句")
    op.add_argument("--week", action="store_true", help="打开最新一篇「这一周」回顾")
    op.add_argument("--month", action="store_true", help="打开最新一篇「这个月」回顾（日历墙、高光、来往的人）")
    op.add_argument("--people", action="store_true", help="打开人物页：这些日子里出现过的每个人")
    op.add_argument("--play", action="store_true", help="放映：把这一天（加 --week 则是这一周）自己播成一段竖屏小片")
    op.add_argument("--theme", default=None, help="用指定样式打开")

    rd = st.add_parser("render", help="按已保存的内容重画某一天；或用 --input 直接从一份整理结果画出来")
    rd.add_argument("--date", default=None)
    rd.add_argument("--input", default=None, help="整理结果 JSON（字符串或文件路径，格式同 `record publish`）")
    rd.add_argument("--material", default=None,
                    help="这一天的素材或日记（文本文件）：给了就按它核对对白、说话人和时刻，对不上的删掉；不给只抹掉号码")
    st.add_parser("rebuild", help="把所有日子和画册首页全部重画一遍")

    ex = st.add_parser("export", help="导出某一天：一个可以单独发给别人的网页文件，或一张长图")
    ex.add_argument("--date", default=None, help="YYYY-MM-DD（默认最新一天）")
    ex.add_argument("--format", choices=["html", "png", "poster"], default="png",
                    help="png=长图，poster=一屏海报（1080×1920，适合发朋友圈），这两种需要本机有 Chrome 或 Edge；html=单个网页文件")
    ex.add_argument("--theme", default=None)
    ex.add_argument("--out", default=None, help="输出文件路径（默认放在知识库的 story/share/ 下）")

    ps = st.add_parser("push", help="把画好的连环画送到手机 App 里（平时整理完会自动送，这条用于手动补送）")
    ps.add_argument("--quiet", action="store_true", help="不在手机上弹「画好了」的通知")

    dm = st.add_parser("demo", help="用内置的示例一天画一篇连环画，装好之前就能先看看效果")
    dm.add_argument("--theme", default=None)
    dm.add_argument("--taste", choices=["cute", "clean", "scifi", "pixel"], default=None, help="整周都按这条路线挑样式：cute 可爱手绘 / clean 简洁成熟 / scifi 科幻炫酷 / pixel 像素小镇")
    dm.add_argument("--open", action="store_true", help="画好后直接在浏览器打开：先自己播一遍今天（今日放映），播完点「看全篇」进连环画；指定了 --theme 就直接打开那套样式的长页")
    dm.add_argument("--page", action="store_true", help="和 --open 一起用：不放映，直接打开连环画长页")
    dm.add_argument("--play", action="store_true", help="画好后直接打开「今日放映」（一天自己播成一段竖屏小片）")
    dm.add_argument("--push", action="store_true", help="把这一周示例也送到手机 App 里（标着「示例」；用户自己的内容来了会自动换掉）")
    dm.add_argument("--input", default=None, help="换成你自己的整理结果 JSON 来试")


# ---------------------------------------------------------------------------------------
def _taste_theme(payload: dict[str, Any], taste: str | None) -> str | None:
    """The look this sample day gets inside one family of looks (demo only; real days read `story.taste`)."""
    if not taste:
        return None
    from daily_pilot.story.model import build_story
    from daily_pilot.story.render import choose_theme

    return choose_theme(build_story(payload, load_pack(load_config().get("story", {}).get("pack"))), taste=taste)


def _load_json(raw: str) -> dict[str, Any]:
    try:
        p = Path(raw).expanduser()
        is_file = p.is_file()
    except (OSError, ValueError, RuntimeError):  # a long inline JSON is "a file name too long" to the system
        is_file = False
    text = read_text_any(p) if is_file else raw
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("整理结果必须是一个 JSON 对象")
    return data


def _latest_day(root: Path, wanted: str | None) -> str:
    days = list_days(root)
    if wanted:
        return wanted
    return days[-1] if days else ""


def _open_file(path: Path) -> bool:
    try:
        return bool(webbrowser.open(path.resolve().as_uri()))
    except Exception:
        return False


def find_browser() -> str | None:
    """A Chromium-family browser that can take headless screenshots (Edge ships with Windows)."""
    system = platform.system()
    candidates: list[str] = []
    if system == "Darwin":
        candidates += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
    elif system == "Windows":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidates += [
                    str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                    str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"),
                ]
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return None


def _run_browser(cmd: list[str], ready, timeout: float, stdout=None) -> bool:
    """Run a headless browser until `ready()` says its output is complete, then stop it.

    Newer Chrome writes the screenshot and then simply keeps running, so waiting for the process to exit
    turns a finished picture into a two-minute "failure". We watch the output instead.
    """
    proc = subprocess.Popen(cmd, stdout=stdout if stdout is not None else subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + timeout
    done = False
    try:
        while time.time() < deadline:
            if ready():
                done = True
                break
            if proc.poll() is not None:
                # it left by itself (older browsers do, and Edge without its sandbox): what it wrote is final,
                # give the "has it stopped growing" check a moment to see that
                until = time.time() + 1.5
                while not done and time.time() < until:
                    done = bool(ready())
                    if not done:
                        time.sleep(0.2)
                break
            time.sleep(0.25)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    return done


def _file_settled(path: Path, min_bytes: int = 1):
    """A check that turns true once `path` exists and has stopped growing."""
    seen = {"size": -1, "at": 0.0}

    def ready() -> bool:
        try:
            size = path.stat().st_size
        except OSError:
            return False
        now = time.time()
        if size != seen["size"]:
            seen["size"], seen["at"] = size, now
            return False
        return size >= min_bytes and now - seen["at"] >= 0.6

    return ready


# How tall is the page? It tells us in a picture, not in text. A small script draws the page's own height as a
# row of black and white cells along the top edge; we photograph that strip and read the cells back.
# Asking the browser to print the page (`--dump-dom`) and reading what it printed looked simpler, and on Windows
# it never came back: a browser there is not a console program.
# The cells are redrawn on every frame, so the frame that gets photographed carries the height of that very frame.
# That matters because a headless browser lays the page out once more, to the full size of the window, at the
# moment it takes the picture. On Windows the page first loads into a smaller area (the window minus its frame
# and toolbar: 484 by 767 inside a 500 by 900 window), so a height written down once at load belonged to a
# narrower page, and the long picture lost its last line.
_CELLS = 20  # start (black, white), 16 bits of the height with the highest first, end (black, white)
_MEASURE_SCRIPT = (
    "<script>addEventListener('load',function(){"
    "var d=document,e=d.documentElement,b=d.createElement('div'),cells=[],last=-1,i;"
    "b.style.cssText='all:initial;position:fixed;left:0;top:0;z-index:2147483647;display:block;width:100%;height:24px;background:#fff';"
    "for(i=0;i<20;i++)cells.push(b.appendChild(d.createElement('div')));"
    "e.appendChild(b);"
    "(function draw(){var h=Math.min(65535,Math.ceil(e.scrollHeight)),w=Math.floor(innerWidth/25);"
    "if(h!==last){last=h;for(i=0;i<20;i++)cells[i].style.cssText='all:initial;position:absolute;top:0;height:24px;left:'+i*w+'px;width:'+w+'px;background:'"
    "+((i<2?i==0:i>17?i==18:(h>>(17-i))&1)?'#000':'#fff')}"
    "requestAnimationFrame(draw)})()})</script></body>"
)
_PROBE_WINDOW = 400  # shorter than any page, so the height we read is the page's and not the window's
_SCREEN = 900        # the screen a long picture pretends to be seen on, for sizes given as a share of its height


def _png_top_rows(data: bytes, rows: int) -> tuple[int, int, list[bytes]]:
    """(width, bytes per pixel, the first `rows` lines of pixels) of a plain 8-bit RGB or RGBA PNG."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, width, bpp, idat = 8, 0, 0, []
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, _h, depth, colour, _c, _f, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or colour not in (2, 6) or interlace:
                raise ValueError("a kind of PNG this reader does not know")
            if not 0 < width <= 20000:
                raise ValueError("no screenshot is that wide")
            bpp = 3 if colour == 2 else 4
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if not width or not idat:
        raise ValueError("an empty PNG")
    stride = width * bpp
    raw = zlib.decompressobj().decompress(b"".join(idat), rows * (stride + 1))
    out: list[bytes] = []
    prev = bytearray(stride)
    for r in range(rows):
        line = raw[r * (stride + 1):(r + 1) * (stride + 1)]
        if len(line) < stride + 1:
            break
        kind_of_filter, cur = line[0], bytearray(line[1:])
        if kind_of_filter:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                corner = prev[i - bpp] if i >= bpp else 0
                if kind_of_filter == 1:
                    guess = left
                elif kind_of_filter == 2:
                    guess = up
                elif kind_of_filter == 3:
                    guess = (left + up) >> 1
                else:
                    p = left + up - corner
                    pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                    guess = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                cur[i] = (cur[i] + guess) & 255
        out.append(bytes(cur))
        prev = cur
    return width, bpp, out


def read_page_height(png: Path) -> int | None:
    """The height (CSS pixels) a page drew along its top edge with `_MEASURE_SCRIPT`; None if the strip is not there."""
    try:
        width, bpp, rows = _png_top_rows(Path(png).read_bytes(), 13)
    except (OSError, ValueError, struct.error, zlib.error, MemoryError, OverflowError):
        return None
    if len(rows) < 13:
        return None
    row = rows[12]

    def dark(x: int) -> bool:
        return sum(row[x * bpp:x * bpp + 3]) < 384

    # The first cell is black and its width is every cell's width. Measured, not worked out from the picture's
    # width: the picture may be at 2x or 3x, and the page may be a little narrower than the picture.
    cell = 0
    while cell < width and dark(cell):
        cell += 1
    if cell < 4 or cell * _CELLS > width:
        return None
    bits = [dark(i * cell + cell // 2) for i in range(_CELLS)]
    if bits[:2] != [True, False] or bits[18:] != [True, False]:
        return None
    height = 0
    for bit in bits[2:18]:
        height = (height << 1) | int(bit)
    return height or None


_VH = re.compile(r"(?<![\w.#-])(-?\d*\.?\d+)(?:[sdl]?vh|vmax)\b", re.I)
_FULL_SCREEN_MIN = re.compile(r"(min-height\s*:)[^;}\"]*?\b100[sdl]?vh\b[^;}\"]*", re.I)
_CSS_URL = re.compile(r"(url\([^)]*\))", re.I)


def fixed_screen(page: str, screen_h: int, whole_page: bool) -> str:
    """The same page with every size given as a share of the window's height (`64vh`) turned into what it is on
    a screen `screen_h` tall.

    A picture is taken in a window made for the picture, not in the reader's window: a long picture's window is
    as tall as the whole page. Left alone, a cover that is "one screen high" (`height:100vh`) would grow to the
    height of the page and the picture would be nothing but cover; a map that is "64% of the screen" would not
    be the size it was when the page was measured. `whole_page` also drops "at least one screen tall"
    (`min-height:100vh`): a quiet day should end where its content ends, not with a blank half screen.
    Only CSS is touched (`<style>` blocks and `style` attributes), and never the inside of a `url(...)`.
    """
    px = screen_h / 100

    def css(text: str) -> str:
        parts = _CSS_URL.split(text)
        for i in range(0, len(parts), 2):
            part = parts[i]
            if whole_page:
                part = _FULL_SCREEN_MIN.sub(r"\g<1>0", part)
            parts[i] = _VH.sub(lambda m: f"calc({m.group(1)} * {px:g}px)", part)
        return "".join(parts)

    page = re.sub(r"(<style\b[^>]*>)(.*?)(</style>)", lambda m: m.group(1) + css(m.group(2)) + m.group(3), page, flags=re.S | re.I)
    return re.sub(r'(\sstyle=")([^"]*)(")', lambda m: m.group(1) + css(m.group(2)) + m.group(3), page, flags=re.I)


_BROWSER_FLAGS = ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
                  "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-extensions"]


def export_png(html_file: Path, out_png: Path, width: int = 500, scale: float = 2.0, height: int | None = None) -> dict[str, Any]:
    """Photograph a page with a headless browser. `height=None` measures the whole page (a long picture);
    a fixed height gives exactly that frame (the poster)."""
    browser = find_browser()
    if not browser:
        return {"ok": False, "code": "ERR_NO_BROWSER", "error": "没找到 Chrome 或 Edge，没法出图。可以改用 --format html 导出单个网页文件。"}
    measured = True
    sandbox = True
    launches = 0
    # ignore_cleanup_errors: on Windows the browser's helpers can still hold a file for a moment after it is stopped,
    # and a finished picture must not end in an error about a temporary folder
    with tempfile.TemporaryDirectory(prefix="dp-story-shot-", ignore_cleanup_errors=True) as td:

        def shoot(args: list[str], out: Path, min_bytes: int, timeout: float) -> bool:
            """One screenshot; True when the picture is there."""
            nonlocal sandbox, launches
            while True:
                launches += 1
                if out.exists():
                    out.unlink()
                # a profile folder of its own each time: a second start must not be handed to a first one still stuck
                cmd = [browser, *_BROWSER_FLAGS, f"--user-data-dir={Path(td) / f'profile-{launches}'}"]
                _run_browser(cmd + ([] if sandbox else ["--no-sandbox"]) + args, _file_settled(out, min_bytes), timeout=timeout)
                if out.is_file() and out.stat().st_size >= min_bytes:
                    return True
                if not sandbox:
                    return False
                # Nothing came. Where there is no desktop (a remote shell, a service) the browser's sandbox can
                # wait forever. These are our own pages, made from this computer's own files, with every word
                # in them escaped and nothing fetched from outside: try once more without it, and say so.
                sandbox = False

        try:
            # We photograph our own copy of the page, with three things added: where its pictures and styles live
            # (the copy sits in a temporary folder), no scroll bar (on Windows it takes 16 pixels of width while
            # the page scrolls and none when it does not), and sizes tied to the window's height made fixed.
            page = fixed_screen(read_text_any(html_file), _SCREEN if height is None else height, whole_page=height is None)
            extra = (
                f'<base href="{html.escape(html_file.resolve().parent.as_uri(), quote=True)}/">'
                "<style>html{scrollbar-width:none!important}html::-webkit-scrollbar,body::-webkit-scrollbar{display:none!important}</style>"
            )
            if re.search(r"<head\b[^>]*>", page, flags=re.I):
                page = re.sub(r"(<head\b[^>]*>)", lambda m: m.group(1) + extra, page, count=1, flags=re.I)
            else:  # no <head> written out: after the doctype, never before it
                page = re.sub(r"\A(\s*<!doctype[^>]*>)?", lambda m: (m.group(1) or "") + extra, page, count=1, flags=re.I)
            shot_html = Path(td) / "page.html"
            shot_html.write_text(page, encoding="utf-8")
            if height is None:
                probe_html, probe_png = Path(td) / "probe.html", Path(td) / "probe.png"
                at = page.lower().rfind("</body>")
                probe_html.write_text(page[:at] + _MEASURE_SCRIPT + page[at + 7:] if at >= 0 else page + _MEASURE_SCRIPT, encoding="utf-8")
                # Measured the way it will be photographed: the same copy, the same zoom (text is fitted to the
                # pixel grid, so a line that fits at 1x can wrap at 2x).
                shoot([f"--window-size={width},{_PROBE_WINDOW}", f"--force-device-scale-factor={scale}", f"--screenshot={probe_png}", probe_html.as_uri()],
                      probe_png, 200, 60)
                tall = read_page_height(probe_png)
                measured = tall is not None
                height = min(tall + 8, 30000) if tall else 6000
            out_png.parent.mkdir(parents=True, exist_ok=True)
            # a tall page takes a while to paint; a cold start on a slow computer can take most of a minute
            shoot([f"--window-size={width},{height}", f"--force-device-scale-factor={scale}", f"--screenshot={out_png}", shot_html.as_uri()],
                  out_png, 10_000, 120 if height > 2000 else 60)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "code": "ERR_SCREENSHOT", "error": f"出图失败：{exc}"}
    if not out_png.is_file() or out_png.stat().st_size < 10_000:
        return {"ok": False, "code": "ERR_SCREENSHOT", "error": "浏览器没有生成图片。可以改用 --format html。"}
    res: dict[str, Any] = {"ok": True, "png": str(out_png), "width_px": int(width * scale), "height_px": int(height * scale)}
    if not measured:
        res["measured"] = False
    if not sandbox:
        res["sandbox"] = False  # the picture was taken with the browser's sandbox off (see `shoot`)
    return res


def handle(args: argparse.Namespace) -> dict[str, Any]:
    res = _handle(args)
    # Anything that redrew the pages: bring the phone's copy up to date too (quietly, no notification).
    if (args.story_cmd or "status") in ("theme", "pack", "rebuild", "render") and res.get("ok"):
        try:
            from daily_pilot.story.push import push_after_publish

            res["story_on_phone"] = push_after_publish(get_vault_dir(), notify=False)
        except Exception as exc:
            res["story_on_phone"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return res


def _handle(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.story_cmd or "status"
    root = get_vault_dir()
    cfg = load_config().get("story", {})

    if cmd in ("find", "history", "brief"):
        from daily_pilot.story import recall
        from daily_pilot.story.render import load_day

        folder = story_dir(root)
        stories = {}
        skipped = []
        for key in list_days(root):
            if not recall.day_ok(key):
                continue
            src = folder / "data" / f"{key}.json"
            page = folder / f"{key}.html"
            if src.is_symlink() or page.is_symlink() or not page.is_file():
                skipped.append(key)
                continue
            item = load_day(root, key)
            if isinstance(item, dict) and item.get("date", key) == key:
                stories[key] = item
            else:
                skipped.append(key)
        if cmd == "history":
            from daily_pilot.story.recall_tasks import TaskIndex, retain_bindings

            index = TaskIndex(root)
            for story in stories.values():
                # A stored link survives a rename or deletion. A different, new
                # ledger row with similar wording must not silently replace it.
                previous = story.get("task_links")
                links = index.bindings(story)
                if isinstance(previous, dict):
                    links = retain_bindings(story, previous, links)
                story["task_links"] = links
            days = recall.story_days(stories, {}, lambda day: day in stories)
            history = index.snapshot(days)
            target = folder / "recall-history.html"
            recall.write_page(target, recall.render(days, folder, history=history))
            return {"ok": True, "file": str(target), "as_of": history["asOf"], "linked": len(history["tasks"]),
                    "searched_days": len(days), "skipped_days": len(skipped), "opened": args.open and _open_file(target),
                    "note": "电脑上的静态快照，账本变化后需重新生成。没有改动待办或发送到手机。"}
        days = recall.story_days(stories, {}, lambda day: day in stories)
        if cmd == "brief":
            result = recall.brief(days, args.person)
        else:
            result = recall.find(days, args.query, person=args.person, kind=args.kind, start=args.from_day,
                                 end=args.to_day, limit=args.limit)
        return {**result, "searched_days": len(days), "skipped_days": len(skipped)}

    if cmd == "status":
        days = list_days(root)
        pack = load_pack(cfg.get("pack"))
        from daily_pilot.story.render import latest_month, latest_week, taste_now

        week = latest_week(root)
        month = latest_month(root)
        sdir = story_dir(root)
        return {
            "ok": True,
            "theme": current_theme(),
            "taste": str(cfg.get("taste") or "auto"),        # what was chosen: auto / cute / clean / scifi / pixel
            "taste_now": taste_now(),                          # the family the album, weekly page and phone app wear
            "motion": str(cfg.get("motion") or "auto"),
            "pack": pack.id,
            "protagonist": pack.protagonist,
            "days": len(days),
            "latest_day": days[-1] if days else "",
            "recall_html": str(sdir / "recall.html") if (sdir / "recall.html").is_file() else "",
            "story_dir": str(sdir),
            "album_html": str(sdir / "index.html"),
            "gallery_html": str(sdir / "gallery.html") if (sdir / "gallery.html").is_file() else "",
            "week_html": str(sdir / week["href"]) if week else "",
            "month_html": str(sdir / month["href"]) if month else "",
            "people_html": str(sdir / "people.html") if (sdir / "people.html").is_file() else "",
            "play_html": str(sdir / "play" / f"{days[-1]}.html") if days and (sdir / "play" / f"{days[-1]}.html").is_file() else "",
            "hint": ("打开最新一篇：`daily-pilot story open`（`--play` 放映，`--week` 这一周，`--month` 这个月，`--people` 人物，`--album` 画册）；换口味：`daily-pilot setup set story.taste=scifi|pixel|clean|cute`"
                     " 后 `daily-pilot story rebuild`；固定一套样式：`daily-pilot story theme <ID>`；出海报：`daily-pilot story export --format poster`；"
                     "先看演示：`daily-pilot story demo --open`。"),
        }

    if cmd == "push":
        from daily_pilot.story.push import push_story

        return push_story(root, notify=not getattr(args, "quiet", False))

    if cmd == "scenes":
        pack = load_pack(cfg.get("pack"))
        return {
            "ok": True,
            "pack": pack.id,
            "protagonist": pack.protagonist,
            "scenes": pack.catalog(),
            "usage": "整理时在 story.panels 的每一格里填 scene=<key>。没有完全对应的就挑最接近的；不填也行，程序会按文字自动配图。",
        }

    if cmd == "themes":
        return {
            "ok": True,
            "current": current_theme(),
            "taste": str(cfg.get("taste") or "auto"),
            "themes": [{k: t[k] for k in ("id", "name", "description", "suits", "audience", "taste")} for t in list_themes()],
            "usage": (
                "current=auto 表示每天自动挑样式（整理时也可以在 story.theme 里为当天指定一个）。固定某一套：`daily-pilot story theme <id>`；改回自动：`daily-pilot story theme auto`。"
                "taste 是这位用户喜欢的路线：cute 可爱手绘（默认）、clean 简洁成熟、scifi 科幻炫酷、pixel 像素小镇（一天在小镇地图上重演）；自动挑选时只在这条路线里挑。"
                "换路线：`daily-pilot setup set story.taste=scifi`（然后 `daily-pilot story rebuild` 把已有的日子重画）。"
            ),
        }

    if cmd == "theme":
        ids = [t["id"] for t in list_themes()]
        if args.theme_id == "auto":
            apply_answers({"story.theme": "auto"})
            return {**rebuild_all(root), "message": "已改回自动：每天按当天的内容挑最合适的样式。"}
        if args.theme_id not in ids:
            return {"ok": False, "code": "ERR_UNKNOWN_THEME", "error": f"没有这个样式：{args.theme_id}", "available": ["auto"] + ids}
        apply_answers({"story.theme": args.theme_id})
        return {**rebuild_all(root), "message": f"以后固定用「{args.theme_id}」样式，已有的日子都重画了。想改回自动挑选：`daily-pilot story theme auto`。"}

    if cmd == "packs":
        return {"ok": True, "current": load_pack(cfg.get("pack")).id, "packs": list_packs()}

    if cmd == "pack":
        ids = [p["id"] for p in list_packs()]
        if args.pack_id not in ids:
            return {"ok": False, "code": "ERR_UNKNOWN_PACK", "error": f"没有这个画面包：{args.pack_id}", "available": ids}
        apply_answers({"story.pack": args.pack_id})
        return {**rebuild_all(root, pack_id=args.pack_id), "message": f"画面包已换成 {args.pack_id}。"}

    if cmd == "rebuild":
        return rebuild_all(root)

    if cmd == "render":
        if args.input:
            from daily_pilot.story.checks import check_story

            material = ""
            if args.material:
                mp = Path(args.material).expanduser()
                material = mp.read_text(encoding="utf-8") if mp.is_file() else ""
            payload, checks = check_story(_load_json(args.input), material)
            return {**publish_story(root, payload), "story_checks": checks}
        day = _latest_day(root, args.date)
        if not day or day not in list_days(root):
            return {"ok": False, "code": "ERR_NO_STORY", "error": "这一天还没有连环画。先整理并发布这一天（`daily-pilot record publish`）。"}
        res = rebuild_all(root)
        return {**res, "date": day, "story_html": str(story_dir(root) / f"{day}.html")}

    if cmd == "open":
        from daily_pilot.story.render import ensure_current

        ensure_current(root)  # after an update, older days get the new looks and pages before anything is opened
        sdir = story_dir(root)
        if getattr(args, "recall", False):
            target = sdir / "recall.html"
            if not list_days(root):
                return {"ok": False, "code": "ERR_NO_STORY", "error": "画册里还没有日记。"}
            from daily_pilot.story.render import render_album

            render_album(root, load_pack(cfg.get("pack")))
            if not target.is_file():
                return {"ok": False, "code": "ERR_NO_STORY", "error": "画册里还没有可打开的日页。"}
        elif args.album:
            target = sdir / "index.html"
        elif getattr(args, "week", False):
            from daily_pilot.story.render import latest_week

            week = latest_week(root)
            if not week:
                return {"ok": False, "code": "ERR_NO_WEEK",
                        "error": "还没有每周回顾：一周里至少整理过两天才会有。可以先看画册：`daily-pilot story open --album`。"}
            target = sdir / week["href"]
            if getattr(args, "play", False):
                target = sdir / "play" / Path(week["href"]).name
        elif getattr(args, "month", False):
            from daily_pilot.story.render import latest_month

            month = latest_month(root)
            if not month:
                return {"ok": False, "code": "ERR_NO_MONTH",
                        "error": "还没有每月回顾：一个月里至少整理过三天才会有。可以先看画册：`daily-pilot story open --album`。"}
            target = sdir / month["href"]
        elif getattr(args, "people", False):
            target = sdir / "people.html"
            if not target.is_file():
                return {"ok": False, "code": "ERR_NO_PEOPLE",
                        "error": "还没有人物页：整理出来的日子里还没有记到人。可以先看画册：`daily-pilot story open --album`。"}
        elif getattr(args, "play", False):
            day = _latest_day(root, args.date)
            target = sdir / "play" / f"{day}.html"
            if not day or not target.is_file():
                return {"ok": False, "code": "ERR_NO_PLAY",
                        "error": "这一天没有可放映的内容（至少要有两格才放得起来）。可以直接看这一天：`daily-pilot story open`。"}
        else:
            day = _latest_day(root, args.date)
            target = (sdir / args.theme / f"{day}.html") if (args.theme and day) else (sdir / f"{day}.html")
            if not day or not target.is_file():
                return {
                    "ok": False,
                    "code": "ERR_NO_STORY",
                    "error": "还没有画好的连环画。整理并发布一天之后就有了；想先看效果可以运行 `daily-pilot story demo --open`。",
                }
        if not target.is_file():
            return {"ok": False, "code": "ERR_NO_STORY",
                    "error": "还没有画好的连环画。整理并发布一天之后就有了；想先看效果可以运行 `daily-pilot story demo --open`。"}
        return {"ok": True, "opened": _open_file(target), "file": str(target)}

    if cmd == "export":
        day = _latest_day(root, args.date)
        if not day or day not in list_days(root):
            return {"ok": False, "code": "ERR_NO_STORY", "error": "这一天还没有连环画，没法导出。"}
        share_dir = story_dir(root) / "share"
        if args.format == "poster":
            from daily_pilot.story.poster import POSTER_H, POSTER_W
            from daily_pilot.story.render import export_poster_html

            out = Path(args.out).expanduser() if args.out else share_dir / f"{day}-海报.png"
            with tempfile.TemporaryDirectory(prefix="dp-story-export-", ignore_cleanup_errors=True) as td:
                tmp_html = Path(td) / "poster.html"
                tmp_html.write_text(export_poster_html(root, day), encoding="utf-8")
                res = export_png(tmp_html, out, width=POSTER_W, scale=3.0, height=POSTER_H)
            if res.get("ok"):
                res.update({"date": day, "hint": "海报已生成（1080×1920），可以直接发朋友圈、小红书，或者设成手机壁纸。"})
            return res
        html_text = export_day_html(root, day, theme_id=args.theme, motion="off" if args.format == "png" else None)
        share_dir.mkdir(parents=True, exist_ok=True)
        if args.format == "html":
            out = Path(args.out).expanduser() if args.out else share_dir / f"{day}-连环画.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(html_text, encoding="utf-8")
            return {"ok": True, "date": day, "html": str(out), "size_kb": round(out.stat().st_size / 1024), "hint": "这是一个自带图片的单个网页文件，可以直接发到手机或微信里打开。"}
        out = Path(args.out).expanduser() if args.out else share_dir / f"{day}-连环画.png"
        with tempfile.TemporaryDirectory(prefix="dp-story-export-", ignore_cleanup_errors=True) as td:
            tmp_html = Path(td) / "story.html"
            tmp_html.write_text(html_text, encoding="utf-8")
            res = export_png(tmp_html, out)
        if res.get("ok"):
            hint = "长图已生成，可以直接发微信或朋友圈。"
            if res.get("measured") is False:
                hint = "长图生成了，但没量出这一页有多高，底部可能多出一段空白或少了一截。想要完整的，可以改用 --format html 导出单个网页，或 --format poster 出一屏海报。"
            res.update({"date": day, "hint": hint})
        return res

    if cmd == "demo":
        demo_root = home_dir() / "story-demo"
        if demo_root.exists():
            shutil.rmtree(demo_root, ignore_errors=True)
        from daily_pilot.story.render import use_taste

        today = datetime.now()
        looks: list[dict[str, str]] = []
        ledger: list[dict[str, str]] = []  # the sample week's promises, so the demo shows the follow-up loop too

        def with_followup(day_payload: dict[str, Any]) -> dict[str, Any]:
            date = str(day_payload["date"])
            closed: list[str] = []
            for frag in day_payload.pop("done", None) or []:
                for t in ledger:
                    if not t["done"] and str(frag) in t["text"]:
                        t["done"] = date
                        closed.append(t["text"])
                        break
            day_payload.setdefault("done_todos", closed)
            day_payload.setdefault("carry_todos", [{"text": t["text"], "day": t["day"]} for t in ledger if not t["done"] and t["day"] < date][:3])
            ledger.extend({"day": date, "text": str(t), "done": ""} for t in day_payload.get("todos") or [])
            return day_payload

        # the album and the weekly look-back wear the same family as the days being shown
        family = args.taste or next((str(t.get("taste") or "") for t in list_themes() if t["id"] == args.theme), "") or None
        with use_taste(family):
            if args.input:
                payload = _load_json(args.input)
            else:
                # A sample week, so the album shows how each kind of day gets its own look.
                for extra in json.loads(DEMO_WEEK_FILE.read_text(encoding="utf-8")):
                    day = dict(extra)
                    day["date"] = (today + timedelta(days=int(day.pop("offset")))).strftime("%Y-%m-%d")
                    r = publish_story(demo_root, with_followup(day), theme_id=args.theme or _taste_theme(day, args.taste))
                    looks.append({"date": r["date"], "title": r["title"], "theme": r["theme"]})
                payload = json.loads(DEMO_FILE.read_text(encoding="utf-8"))
                payload["date"] = today.strftime("%Y-%m-%d")
                payload = with_followup(payload)
            main_theme = args.theme or _taste_theme(payload, args.taste)
            if ledger:  # the weekly page and the phone read the list from here, exactly like a real vault
                todo_file = demo_root / "wiki" / "todos.md"
                todo_file.parent.mkdir(parents=True, exist_ok=True)
                todo_file.write_text("# 待办与承诺\n\n" + "".join(
                    f"- [x] [{t['day']}] {t['text']} ✅ {t['done']}\n" if t["done"] else f"- [ ] [{t['day']}] {t['text']}\n" for t in ledger
                ), encoding="utf-8")
            res = publish_story(demo_root, payload, theme_id=main_theme)
            if not args.input:
                from daily_pilot.story.render import render_album

                render_album(demo_root, load_pack(cfg.get("pack")), demo=True)
        looks.append({"date": res["date"], "title": res["title"], "theme": res["theme"]})
        target = story_dir(demo_root) / ((f"{main_theme}/" if main_theme else "") + f"{res['date']}.html")
        res["story_html"] = str(target)
        res["demo"] = True
        res["days"] = looks
        play_page = story_dir(demo_root) / "play" / f"{res['date']}.html"
        if play_page.is_file():
            res["play_html"] = str(play_page)
        # The first thing someone sees decides whether they want it: a sample opens as the short film of the day
        # (it leads on to the full page). Asking for one look by name, or `--page`, opens the long page instead.
        film_first = args.open and not args.theme and not getattr(args, "page", False)
        if (getattr(args, "play", False) or film_first) and play_page.is_file():
            res["opened"] = _open_file(play_page)
            res["opened_file"] = str(play_page)
        else:
            res["opened"] = _open_file(target) if args.open else False
            if args.open:
                res["opened_file"] = str(target)
        if getattr(args, "push", False):
            from daily_pilot.story.push import push_story

            with use_taste(family):
                res["on_phone"] = push_story(demo_root, notify=False, allow_adb=True, demo=True)
        res["hint"] = (
            "这是用示例内容画的一周演示，不会写进你的知识库。"
            + ("现在打开的是「今日放映」：它会自己把今天播一遍（约一分钟），播完点「看全篇」进连环画。" if str(res.get("opened_file", "")).endswith(str(Path("play") / play_page.name)) else "")
            + "每一天的样式是按那天的内容自动挑的，连环画页面顶上可以换样式，底下可以翻到前几天，「全部画册」里能看到一整周。"
            "想看另一种口味：加 `--taste scifi`（科幻炫酷）、`--taste pixel`（像素小镇）、`--taste clean`（简洁成熟）或 `--taste cute`（可爱手绘）。"
            "想直接看连环画长页：加 `--page`；连环画页面左下角也有「放映」。"
        )
        return res

    return {"ok": False, "error": f"未知命令：story {cmd}"}
