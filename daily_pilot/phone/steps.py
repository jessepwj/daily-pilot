"""Several operations on the phone in one command: `daily-pilot phone do '[...]'`.

An AI that looks, thinks and taps once per command spends nearly all of its time between the commands. What it can
foresee it sends as one list; the waiting in between happens here, and the screen is read once at the end. The list
stops at the first step that did not work, with the screen as it is then."""

from __future__ import annotations

import subprocess
import time
from typing import Any

from daily_pilot.phone import control, mirror
from daily_pilot.phone.fastdev import Channel, LostReply
from daily_pilot.phone.mirror import MirrorRequired

SWIPES = {"up": (0.5, 0.75, 0.5, 0.3), "down": (0.5, 0.3, 0.5, 0.75), "left": (0.85, 0.5, 0.15, 0.5), "right": (0.15, 0.5, 0.85, 0.5)}
ACTIONS = ("click", "hold", "type", "key", "open", "swipe", "wait", "gone", "sleep")
FAST_KEYS = {"back", "home", "recents", "enter", "backspace"}
MAX_STEPS = 30
HELP = ('步骤写成 JSON 数组，按顺序做：{"open":"微信"}、{"click":"文字"} 或 {"click":[x,y]}、{"hold":"文字"或[x,y],"ms":800}、{"type":"文字"}、'
        '{"key":"back"}、{"swipe":"up"} 或 {"swipe":[x1,y1,x2,y2],"ms":300}、{"wait":"等它出现的字","timeout":8}、{"gone":"等它消失的字"}、{"sleep":0.5}')


class StepError(Exception):
    pass


def _number(st: dict[str, Any], key: str, default: float, most: float) -> float:
    v = st.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= most:
        raise StepError(f"{key} 要写成 0 到 {most:g} 的数字，不带单位：{v!r}")
    return float(v)


def parse_steps(steps: Any) -> list[tuple[str, Any, dict[str, Any]]]:
    """[(action, its value, the whole step)]; everything is checked before the first step touches the phone."""
    if isinstance(steps, dict):
        steps = [steps]
    if not isinstance(steps, list) or not steps:
        raise StepError(HELP)
    if len(steps) > MAX_STEPS:
        raise StepError(f"一次最多 {MAX_STEPS} 步")
    out = []
    for n, st in enumerate(steps, 1):
        if isinstance(st, dict) and "tap" in st:
            st = {**{k: v for k, v in st.items() if k != "tap"}, "click": st["tap"]}
        acts = [a for a in ACTIONS if isinstance(st, dict) and a in st]
        if len(acts) != 1:
            raise StepError(f"第 {n} 步看不懂：{st}。{HELP}")
        act, val = acts[0], st[acts[0]]
        point = isinstance(val, list) and all(isinstance(v, (int, float)) for v in val)
        good = {
            "click": (isinstance(val, str) and val.strip() != "") or (point and len(val) == 2),
            "hold": (isinstance(val, str) and val.strip() != "") or (point and len(val) == 2),
            "swipe": val in SWIPES if isinstance(val, str) else point and len(val) == 4,
            "sleep": isinstance(val, (int, float)) and 0 <= val <= 30,
        }.get(act, isinstance(val, str) and val != "")
        if not good:
            raise StepError(f"第 {n} 步的 {act} 写得不对：{val!r}。{HELP}")
        try:
            _number(st, "timeout", 0, 120), _number(st, "ms", 0, 30000)
        except StepError as exc:
            raise StepError(f"第 {n} 步的 {exc}") from None
        out.append((act, val, st))
    return out


class _Run:
    def __init__(self, serial: str) -> None:
        self.serial = serial
        self.view: dict[str, Any] | None = None        # the screen as last read, while nothing has touched it since
        self.fast = Channel(serial)

    def look(self) -> dict[str, Any]:
        if self.view is None:
            self.view = control.look_screen(serial=self.serial)
            if not self.view.get("ok"):
                raise StepError(str(self.view.get("error") or self.view.get("title") or "读不到屏幕"))
        return self.view

    def after(self, seq: int | None) -> None:
        """The screen may have changed: forget what was read, and wait until the picture stands still."""
        self.view = None
        if seq is None or not self.fast.settle(seq):
            time.sleep(0.7)

    def find(self, text: str, timeout: float) -> dict[str, Any]:
        """Where `text` is, waiting for it to appear. The slow accessibility tree is asked once, at the end."""
        end = time.monotonic() + timeout
        while True:
            hit = control.find_on_screen(self.look(), text)
            if hit:
                return hit
            if time.monotonic() >= end:
                break
            self.view = None
            time.sleep(0.2)
        if self.look().get("tree_source") != "uiautomator":
            hit = control.find_on_screen({"elements": control.dump_ui_tree(self.serial)}, text)
            if hit:
                return hit
        raise StepError(f"屏幕上没找到「{text}」")

    def point(self, val: Any, timeout: float) -> tuple[int, int, str]:
        if isinstance(val, list):
            return int(val[0]), int(val[1]), ""
        hit = self.find(val, timeout)
        return hit["cx"], hit["cy"], hit["matched"]

    def plain(self, res: dict[str, Any]) -> dict[str, Any]:
        if not res.get("ok"):
            raise StepError(str(res.get("user_action") or res.get("error") or res.get("output") or res.get("title") or "没做成"))
        return res

    def step(self, act: str, val: Any, st: dict[str, Any]) -> str:
        """Do one step; returns a short note (what was matched), or raises StepError."""
        timeout = float(st.get("timeout", 8 if act in ("wait", "gone") else 2))
        mirror.require(self.serial)     # what goes through the fast channel, and a pause, do not ask by themselves: the window would close midway
        if act == "sleep":
            time.sleep(float(val))
            self.view = None
            return ""
        if act == "wait":
            return self.find(val, timeout)["matched"]
        if act == "gone":
            end = time.monotonic() + timeout
            while True:
                view = self.look()
                blind = not (view.get("elements") or view.get("ocr_rows"))      # nothing could be read: that is not "gone"
                if not blind and not control.find_on_screen(view, val):
                    break
                if time.monotonic() >= end:
                    raise StepError(f"屏幕上的字读不出来，没法确认「{val}」消失了" if blind else f"「{val}」一直还在屏幕上")
                self.view = None
                time.sleep(0.2)
            return ""
        note, seq = "", None
        if act == "click":
            x, y, note = self.point(val, timeout)
            seq = self.fast.act(f"tap x={x} y={y}")
            if seq is None:
                self.plain(control.tap_xy(x, y, serial=self.serial))
        elif act == "hold":
            x, y, note = self.point(val, timeout)
            self.plain(control.long_press(x, y, duration_ms=int(st.get("ms", 800)), serial=self.serial))
        elif act == "swipe":
            ms = int(st.get("ms", 300))
            if isinstance(val, str):
                w, h = control.screen_size(self.serial)
                x1, y1, x2, y2 = (int(f * s) for f, s in zip(SWIPES[val], (w, h, w, h)))
            else:
                x1, y1, x2, y2 = (int(v) for v in val)
            seq = self.fast.act(f"swipe x1={x1} y1={y1} x2={x2} y2={y2} dur={ms}", ms)
            if seq is None:
                self.plain(control.swipe(x1, y1, x2, y2, ms, serial=self.serial))
        elif act == "key":
            seq = self.fast.act(f"key {val}") if val.lower() in FAST_KEYS else None
            if seq is None:
                self.plain(control.press_key(val, serial=self.serial))
        elif act == "type":
            self.plain(control.input_text(val, serial=self.serial))
        elif act == "open":
            self.plain(control.open_app(val, serial=self.serial))
        self.after(seq)
        return note


def do_steps(steps: Any, serial: str | None = None) -> dict[str, Any]:
    try:
        plan = parse_steps(steps)
    except StepError as exc:
        return {"ok": False, "code": "ERR_BAD_STEPS", "error": str(exc)}
    target = control.resolve_for_screen(serial)
    if not target.get("ok"):
        return target
    dev = target["serial"]
    if not control.is_screen_interactive(dev):
        return {"ok": False, "code": "ERR_SCREEN_OFF", "serial": dev, "error": "手机屏幕是熄灭的，一步都没做",
                "user_action": "先 `daily-pilot phone unlock run --json`；没配自动解锁就请用户解锁一下。"}
    run, done, failed = _Run(dev), [], None
    try:
        for n, (act, val, st) in enumerate(plan, 1):
            t0 = time.monotonic()
            row: dict[str, Any] = {"step": n, act: val}
            try:
                note = run.step(act, val, st)
                if note and note != val:
                    row["matched"] = note
            except StepError as exc:
                failed = {"step": n, act: val, "error": str(exc)}
            except MirrorRequired as exc:
                if not done:           # nothing has happened yet: refused as a whole, like any other operation
                    raise
                failed = {"step": n, act: val, "error": f"投屏断了，这一步没做：{exc}", "mirror": exc.result}
            except (LostReply, subprocess.TimeoutExpired) as exc:
                failed = {"step": n, act: val, "unknown": True, "error": "已经发给手机，但没等到回音，不知道做没做。先看屏幕再决定，不要直接重做"
                          + ("" if isinstance(exc, LostReply) else "（adb 超时）")}
            except (OSError, ValueError) as exc:
                failed = {"step": n, act: val, "error": f"{type(exc).__name__}: {exc}"}
            row["seconds"] = round(time.monotonic() - t0, 2)
            done.append(row)
            if failed:
                break
        try:
            view = run.look()
        except (StepError, MirrorRequired, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            view = {"ok": False, "error": f"最后没读到屏幕：{exc}"}
    finally:
        run.fast.close()
    return {"ok": failed is None, "serial": dev, "done": len(done) - (1 if failed else 0), "of": len(plan), "steps": done,
            **({"failed": failed, "error": f"第 {failed['step']} 步没做成：{failed['error']}（后面的没做）"} if failed else {}),
            "screen": {k: v for k, v in view.items() if k not in ("ok", "serial")}}
