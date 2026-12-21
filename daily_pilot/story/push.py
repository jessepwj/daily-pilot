"""Send the drawn comic to the phone, so the app's 连环画 tab can show it with the computer switched off.

What travels: the album, every day's page in the look chosen for that day, every other look for the most
recent days (older days keep only their main page, the app falls back to it), the weekly and monthly
look-backs, the people page, the cross-day reader and the pictures.
Only files that changed are sent. The wireless bridge is tried first, a USB / wireless-debugging connection second.
A push that cannot reach the phone is remembered and retried by the half-hourly background tick.
"""

from __future__ import annotations

import json
import shlex
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import APP_PACKAGE
from daily_pilot.config import load_config, load_state, update_state
from daily_pilot.story.render import list_days, load_day, story_dir

SEND_SUFFIXES = {".html", ".webp", ".png", ".jpg", ".json", ".css", ".js", ".woff2"}
SKIP_TOP_DIRS = {"data", "share", "assets", "poster", "week", "month", "play"}  # walked separately below; data/share never leave the computer
DEFAULT_FULL_DAYS = 60
PENDING_KEY = "story_push_pending"
TODOS_PENDING_KEY = "todos_push_pending"
TODOS_FILE = "todos.json"   # the whole to-do list for the app's「我的」page, next to the comic (story/todos.json)


def _is_day_page(name: str) -> bool:
    stem = name[:-5] if name.endswith(".html") else ""
    return len(stem) == 10 and stem[4] == "-" and stem[7] == "-" and stem.replace("-", "").isdigit()


def plan_files(root: Path, full_days: int = DEFAULT_FULL_DAYS, keep_days: int = 0) -> dict[str, Path]:
    """Which files should exist on the phone, keyed by their path inside story/."""
    sdir = story_dir(root)
    out: dict[str, Path] = {}
    if not sdir.is_dir():
        return out
    days = list_days(root)
    recent = set(days[-max(1, int(full_days)):]) if days else set()
    keep_set = set(days[-max(1, int(keep_days)):]) if (days and int(keep_days) > 0) else None

    for p in sorted(sdir.iterdir()):
        if p.name == "recall.html" and p.is_symlink():
            continue
        if p.is_file() and p.suffix == ".html":
            if p.name in ("index.html", "gallery.html", "people.html", "recall.html"):
                out[p.name] = p
            elif _is_day_page(p.name) and (keep_set is None or p.stem in keep_set):
                out[p.name] = p
        elif p.is_dir() and p.name not in SKIP_TOP_DIRS and not p.name.startswith("."):
            for f in sorted(p.glob("????-??-??.html")):
                if f.stem in recent:  # the other looks: only for recent days, to keep the phone light
                    out[f"{p.name}/{f.name}"] = f

    posters = sdir / "poster"
    if posters.is_dir():
        for f in sorted(posters.glob("????-??-??.html")):
            if f.stem in recent:  # the one-screen posters behind the app's share button
                out[f"poster/{f.name}"] = f

    weeks = sdir / "week"
    if weeks.is_dir():
        for f in sorted(weeks.glob("????-W??.html")):  # the weekly look-backs
            out[f"week/{f.name}"] = f

    months = sdir / "month"
    if months.is_dir():
        for f in sorted(months.glob("????-??.html")):  # the monthly look-backs
            out[f"month/{f.name}"] = f

    plays = sdir / "play"
    if plays.is_dir():
        for f in sorted(plays.glob("????-??-??.html")):
            if f.stem in recent:  # a day played as a short film
                out[f"play/{f.name}"] = f
        for f in sorted(plays.glob("????-W??.html")):  # and every week that has a look-back
            out[f"play/{f.name}"] = f

    assets = sdir / "assets"
    if assets.is_dir():
        for f in sorted(assets.rglob("*")):
            if f.is_file() and f.suffix.lower() in SEND_SUFFIXES and not f.name.startswith("."):
                out[f.relative_to(sdir).as_posix()] = f
    return out


def _latest(root: Path) -> tuple[str, str]:
    days = list_days(root)
    if not days:
        return "", ""
    story = load_day(root, days[-1]) or {}
    return days[-1], str(story.get("title", "") or "")


def _taste(root: Path) -> str:
    """The family of looks this person lives in (the app's own pages follow it: sci-fi lovers get the dark skin)."""
    try:
        from daily_pilot.story.render import taste_now

        return taste_now()
    except Exception:
        return ""


def _changed(local: Path, remote: dict[str, Any] | None) -> bool:
    if remote is None:
        return True
    st = local.stat()
    if int(remote.get("size", -1)) != st.st_size:
        return True
    # same size: resend only if it was written again after the phone received it
    return int(st.st_mtime * 1000) > int(remote.get("mtime", 0) or 0)


# ---------------------------------------------------------------------------------------
# Transport 1: the app's wireless bridge
# ---------------------------------------------------------------------------------------
def _bridge_put(ep: dict[str, Any], rel: str, path: Path, timeout: float = 40.0) -> bool:
    data = path.read_bytes()
    q = urllib.parse.urlencode({"path": rel})
    req = urllib.request.Request(
        f"http://{ep['host']}:{ep['port']}/story/put?{q}",
        data=data,
        headers={
            "X-DailyPilot-Token": ep["token"],
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(data)),
        },
        method="POST",
    )
    from daily_pilot.phone.bridge import open_direct

    try:
        with open_direct(req, timeout=timeout) as resp:   # straight to the phone, never through a proxy
            obj = json.loads(resp.read().decode("utf-8", errors="replace"))
        return bool(isinstance(obj, dict) and obj.get("ok"))
    except Exception:
        return False


def _numbers(root: Path) -> dict[str, int]:
    """Three numbers the app's own page opens with. All of them count what the person has, never what is off:
    days in a row with a page, moments drawn this week, promises it noticed were kept."""
    from datetime import date

    from daily_pilot.record.followup import read_todos
    from daily_pilot.story import week as wk
    from daily_pilot.story.render import list_days, load_day

    days = list_days(root)
    if not days:
        return {}
    streak = 1
    for earlier, later in zip(reversed(days[:-1]), reversed(days[1:])):
        if (date.fromisoformat(later) - date.fromisoformat(earlier)).days != 1:
            break
        streak += 1
    key = wk.week_key(days[-1])
    panels = sum(len((load_day(root, d) or {}).get("panels", [])) for d in days if wk.week_key(d) == key)
    return {"streak": streak, "days": len(days), "week_panels": panels, "done": sum(1 for t in read_todos(root) if t["done"])}


def _pictures(root: Path) -> dict[str, str]:
    """Two pictures the phone uses outside the pages: the moment the newest day's highlight is about (it goes
    into the "your comic is ready" notification) and the main character's face (on the morning reminder).
    Both are paths inside story/, to files that travel with the push anyway."""
    from daily_pilot.story.packs import load_pack
    from daily_pilot.story.poster import pick_hero
    from daily_pilot.story.render import pack_for_theme, theme_for_day

    days = list_days(root)
    story = load_day(root, days[-1]) if days else None
    if not story:
        return {}
    user_pack = load_pack(load_config().get("story", {}).get("pack"))
    own = pack_for_theme(theme_for_day(story), user_pack)   # the pictures the day's own look is drawn with
    sdir = story_dir(root)

    def rel(key: str, thumb: bool = False) -> str:
        for pk in (own, user_pack):
            p = pk.image_path(key, thumb=thumb) if key else None
            if p is not None:
                r = f"assets/{pk.id}/" + (f"thumbs/{p.name}" if thumb and p.parent.name == "thumbs" else p.name)
                if (sdir / r).is_file():
                    return r
        return ""

    out: dict[str, str] = {}
    panels = story.get("panels") or []
    hero = pick_hero(story)
    if hero >= 0 and not story.get("quiet_day"):
        out["hero"] = rel(str(panels[hero].get("scene") or ""))
    out["avatar"] = rel("avatar", thumb=True)
    return {k: v for k, v in out.items() if v}


def _extra(root: Path) -> dict[str, Any]:
    """What the app's own page shows next to the comic: the things this person still has to do. (Only what is
    theirs to do: not what waits on someone else, an AI's errands, or what only looks done. An app that reads
    `todos.json` shows the whole list from there; this short one is for apps that do not.)"""
    try:
        from daily_pilot.record.followup import display_text, open_todos

        items = open_todos(root)
    except Exception:
        return {}
    plain = [{"text": display_text(t["text"])[:120], "day": t["day"], "age_days": int(t.get("age_days", 0))} for t in items]
    # newest first (the page shows a handful); then, when the list is long, the oldest few as well: the phone's
    # morning reminder leads with those, they are the ones most likely to be forgotten
    out: dict[str, Any] = {"todos_open": len(plain), "todos": plain[-8:][::-1] + plain[:-8][:4]}
    try:
        out["numbers"] = _numbers(root)
    except Exception:
        pass
    try:
        out.update(_pictures(root))
    except Exception:
        pass
    try:
        from daily_pilot.story.render import latest_week

        week = latest_week(root)
        if week:
            out["week"] = week
    except Exception:
        pass
    return out


def _push_via_bridge(files: dict[str, Path], latest: str, title: str, notify: bool, taste: str = "", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    from daily_pilot.phone.bridge import _http_json, resolve_bridge

    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        listing = _http_json(ep["host"], ep["port"], ep["token"], "/story/list", timeout=20.0)
    except Exception as exc:
        return {"ok": False, "code": "ERR_STORY_APP_OLD", "error": f"手机 App 还不支持接收连环画（需要更新 App）：{exc}"}
    if not listing.get("ok"):
        return {"ok": False, "code": "ERR_STORY_APP_OLD", "error": "手机 App 还不支持接收连环画（需要更新 App）"}
    remote = {str(e.get("path", "")): e for e in (listing.get("entries") or []) if isinstance(e, dict)}

    sent = 0
    sent_bytes = 0
    failed: list[str] = []
    day_page_changed = False
    # pictures first, pages after: a page never shows up before its pictures
    order = sorted(files.items(), key=lambda kv: (0 if kv[0].startswith("assets/") else 1, kv[0]))
    for rel, path in order:
        if not _changed(path, remote.get(rel)):
            continue
        if _bridge_put(ep, rel, path) or _bridge_put(ep, rel, path):  # one retry is enough on a home network
            sent += 1
            sent_bytes += path.stat().st_size
            if rel == f"{latest}.html":
                day_page_changed = True
        else:
            failed.append(rel)
            if len(failed) >= 8:
                break
    if failed:
        return {
            "ok": False,
            "code": "ERR_STORY_PUSH_PARTIAL",
            "error": f"有 {len(failed)} 个文件没送到手机，稍后会自动重试",
            "sent": sent,
            "failed": failed[:8],
            "transport": "companion_bridge",
        }

    stale = [rel for rel in remote if rel not in files and rel not in ("latest.json", TODOS_FILE)]
    done: dict[str, Any] = {}
    try:
        done = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/story/done",
            method="POST",
            body={**(extra or {}), "latest": latest, "title": title, "taste": taste, "notify": bool(notify and day_page_changed), "remove": stale[:5000]},
            timeout=30.0,
        )
    except Exception as exc:
        return {"ok": False, "code": "ERR_STORY_PUSH_PARTIAL", "error": f"文件已送到，但收尾失败：{exc}", "sent": sent}
    return {
        "ok": bool(done.get("ok")),
        "transport": "companion_bridge",
        "address": ep.get("address", ""),
        "sent": sent,
        "sent_bytes": sent_bytes,
        "unchanged": len(files) - sent,
        "removed": int(done.get("removed", 0) or 0),
        "notified": bool(done.get("notified")),
        "latest": latest,
    }


# ---------------------------------------------------------------------------------------
# Transport 2: adb (USB cable or wireless debugging) for phones whose bridge is not paired / reachable
# ---------------------------------------------------------------------------------------
def _push_via_adb(files: dict[str, Path], latest: str, title: str, taste: str = "", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    from daily_pilot.phone.adb import resolve_target_serial, run_adb

    target = resolve_target_serial(None)
    if not target.get("ok"):
        return target
    serial = target["serial"]
    pkg = load_config().get("phone", {}).get("app_package", APP_PACKAGE)
    remote_root = f"/sdcard/Android/data/{pkg}/files"
    if run_adb(["shell", "ls", remote_root], serial=serial, timeout=10).returncode != 0:
        return {"ok": False, "error": "手机上还没有 Daily Pilot 的数据目录（先装好并打开一次 App）"}

    stage = Path(tempfile.mkdtemp(prefix="dp-story-push-"))
    try:
        for rel, path in files.items():
            dst = stage / "story" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
        info = {**(extra or {}), "latest": latest, "title": title, "taste": taste, "updated": int(time.time() * 1000)}
        (stage / "story" / "latest.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        # Make the folders first, with the shell. Left to `adb push`, a folder it has to create inside the app's data
        # is made and then refused ("secure_mkdirs failed: Operation not permitted" on Android 11+), which stops the
        # whole push on a phone whose app has not received a comic yet.
        folders = sorted({"/".join(("story", *rel.split("/")[:-1])) for rel in files} | {"story"})
        for i in range(0, len(folders), 40):
            run_adb(["shell", "mkdir", "-p", *(shlex.quote(f"{remote_root}/{d}") for d in folders[i: i + 40])], serial=serial, timeout=30)
        proc = run_adb(["push", "--sync", str(stage / "story"), remote_root + "/"], serial=serial, timeout=600)
        if proc.returncode != 0:  # older adb without --sync
            proc = run_adb(["push", str(stage / "story"), remote_root + "/"], serial=serial, timeout=600)
        if proc.returncode != 0:
            return {"ok": False, "error": "通过数据线送连环画失败", "raw": (proc.stderr or proc.stdout).strip()[-400:]}
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {"ok": True, "transport": "adb", "serial": serial, "sent": len(files), "latest": latest, "notified": False}


# ---------------------------------------------------------------------------------------
def push_story(root: Path, notify: bool = True, allow_adb: bool = True, demo: bool = False) -> dict[str, Any]:
    """Bring the phone's copy of the comic up to date. Safe to call often; does nothing when nothing changed.

    `demo=True` sends a sample week instead of the person's own days (the app marks it as a sample). The next
    ordinary push replaces it, so it is also the "show it to someone without showing my life" switch.
    """
    cfg = load_config().get("story", {})
    if not demo:
        try:  # after an update the phone should get the pages as this version draws them, older days included
            from daily_pilot.story.render import ensure_current

            ensure_current(root)
        except Exception:
            pass
    full_days = int(cfg.get("phone_full_days", DEFAULT_FULL_DAYS) or DEFAULT_FULL_DAYS)
    keep_days = int(cfg.get("phone_keep_days", 0) or 0)
    files = plan_files(root, full_days, keep_days=keep_days) if keep_days > 0 else plan_files(root, full_days)
    latest, title = _latest(root)
    if not files or not latest:
        return {"ok": False, "code": "ERR_STORY_EMPTY", "error": "还没有画好的连环画，先整理一天再送到手机"}

    taste = _taste(root)
    extra = _extra(root)
    if demo:
        extra = {**extra, "demo": True}
    stage = Path(tempfile.mkdtemp(prefix="dp-todos-"))
    try:
        todos_file = _todos_file(root, stage, demo=demo)
        if todos_file is not None:   # the whole list travels with every push (a demo sends the sample week's list)
            files = {**files, TODOS_FILE: todos_file}
        res = _push_via_bridge(files, latest, title, notify and bool(cfg.get("phone_notify", True)), taste, extra)
        if not res.get("ok") and allow_adb and res.get("code") not in ("ERR_STORY_PUSH_PARTIAL",):
            adb_res = _push_via_adb(files, latest, title, taste, extra)
            if adb_res.get("ok"):
                res = adb_res
            else:
                res = {**res, "adb": {k: adb_res.get(k) for k in ("error", "code") if adb_res.get(k)}}
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    # A successful album transfer cannot confirm a list that was not in the batch.
    if res.get("ok") and not demo and todos_file is not None:
        update_state(**{TODOS_PENDING_KEY: False})

    if demo:  # a sample never counts as "the phone is up to date"
        res["demo"] = True
        if res.get("ok"):
            res["hint"] = ("示例已经在手机 App 里了（标着「示例」）。用户自己的第一篇整理完会自动把它换掉；"
                           "想现在就换回自己的内容，运行 `daily-pilot story push`。")
        else:
            res.setdefault("hint", "这次没连上手机。示例只是给用户先看看效果，连不上可以跳过。")
    elif res.get("ok"):
        update_state(**{PENDING_KEY: False, "story_push_last": {"ts": int(time.time()), "latest": latest, "transport": res.get("transport", "")}})
        res["hint"] = "连环画已经在手机 App 的「连环画」页里了，电脑关着也能看。"
    else:
        update_state(**{PENDING_KEY: True})
        res.setdefault("hint", "这次没连上手机，下次手机和电脑在同一个 Wi-Fi 时会自动补送，不用管。")
    res["files"] = len(files)
    return res


def _skip_auto_push() -> dict[str, Any] | None:
    """A queued push is not permission to ignore a later change to the settings."""
    from daily_pilot.config import load_devices

    try:
        story = load_config(strict=True)["story"]
    except Exception:
        return {"ok": False, "skipped": True, "reason": "读不到手机同步设置"}
    if not isinstance(story, dict) or story.get("phone_sync") is not True:
        return {"ok": False, "skipped": True, "reason": "story.phone_sync 关着"}
    devs = load_devices().get("devices", {})
    if not isinstance(devs, dict) or not devs:
        return {"ok": False, "skipped": True, "reason": "还没有连接过手机"}
    return None


def push_after_publish(root: Path, notify: bool = True) -> dict[str, Any]:
    """Called right after a day is published or redrawn. Quiet about phones that were never connected."""
    if skip := _skip_auto_push():
        return skip
    try:
        return push_story(root, notify=notify, allow_adb=False)  # never hold up the publish on a cable hunt
    except Exception as exc:
        update_state(**{PENDING_KEY: True})
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------------------
# The to-do list on its own: after the phone's taps were applied, or the list changed some other way
# ---------------------------------------------------------------------------------------
def _todos_file(root: Path, folder: Path, demo: bool = False) -> Path | None:
    """`todos.json` written into `folder` (see followup.todos_json for what is in it). On a full-tier computer the
    list is the full tier's ledger; when that is switched off or unreadable nothing is sent and the phone keeps its list."""
    reading_personal_list = False
    try:
        from daily_pilot.tiers import full_active

        if full_active() and not demo:          # a demo sends the sample week's list
            from daily_pilot.full_tier import todos_doc

            doc = todos_doc()
            if doc is None:
                return None
        else:
            from daily_pilot.record.followup import todos_json

            reading_personal_list = not demo
            doc = todos_json(root)
    except Exception:
        # A new edit may not have a pending flag yet. Never queue a demo or a disabled full-tier ledger.
        if reading_personal_list:
            update_state(**{TODOS_PENDING_KEY: True})
        return None
    f = folder / TODOS_FILE
    f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return f


def _todos_via_adb(path: Path) -> dict[str, Any]:
    from daily_pilot.phone.adb import resolve_target_serial, run_adb

    target = resolve_target_serial(None)
    if not target.get("ok"):
        return target
    serial = target["serial"]
    pkg = load_config().get("phone", {}).get("app_package", APP_PACKAGE)
    story_root = f"/sdcard/Android/data/{pkg}/files/story"
    run_adb(["shell", "mkdir", "-p", shlex.quote(story_root)], serial=serial, timeout=20)
    proc = run_adb(["push", str(path), f"{story_root}/{TODOS_FILE}"], serial=serial, timeout=60)
    if proc.returncode != 0:
        return {"ok": False, "error": "通过数据线送待办失败", "raw": (proc.stderr or proc.stdout).strip()[-400:]}
    return {"ok": True, "transport": "adb", "serial": serial}


def push_todos(root: Path, allow_adb: bool = True) -> dict[str, Any]:
    """Send only `story/todos.json` (bridge first, the cable second). Quiet about phones that were never connected;
    a push that does not get through is retried by the background tick."""
    if skip := _skip_auto_push():
        return skip
    stage = Path(tempfile.mkdtemp(prefix="dp-todos-"))
    try:
        path = _todos_file(root, stage)
        if path is None:
            return {"ok": False, "error": "待办单读不出来"}
        res: dict[str, Any] = {"ok": False}
        try:
            from daily_pilot.phone.bridge import resolve_bridge

            ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
            if ep.get("ok"):
                if _bridge_put(ep, TODOS_FILE, path) or _bridge_put(ep, TODOS_FILE, path):
                    res = {"ok": True, "transport": "companion_bridge"}
                else:
                    res = {"ok": False, "error": "手机没收下待办（App 可能还是旧版）"}
            else:
                res = {"ok": False, "code": ep.get("code", ""), "error": ep.get("error", "连不上手机")}
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if not res.get("ok") and allow_adb:
            try:
                adb_res = _todos_via_adb(path)
            except Exception as exc:
                adb_res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            if adb_res.get("ok"):
                res = adb_res
        res["rev"] = json.loads(path.read_text(encoding="utf-8")).get("rev", "")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    update_state(**{TODOS_PENDING_KEY: not res.get("ok")})
    return res


def push_todos_after_change(root: Path, full: bool = True) -> dict[str, Any]:
    """The list changed (command line, publish without a comic): the phone follows, quietly. `full` sends the
    comic's push as well, so the older app's own short list (latest.json) follows too."""
    if full:
        res = push_after_publish(root, notify=False)
        if res.get("ok") or res.get("skipped"):   # sent with the comic, or there is no phone to send to
            return res
    return push_todos(root, allow_adb=False)


def push_if_pending(root: Path) -> dict[str, Any]:
    """Half-hourly tick: finish a push that could not reach the phone earlier."""
    if not load_state().get(PENDING_KEY):
        return {"ok": True, "skipped": True}
    try:
        if skip := _skip_auto_push():
            return skip
        return push_story(root, notify=True, allow_adb=True)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
