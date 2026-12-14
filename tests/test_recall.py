"""The reading desk is derived from published material, never from the whole diary."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

from daily_pilot.story import commands, push, recall, render
from daily_pilot.story.packs import load_pack
from daily_pilot.cli import build_parser

REPO = Path(__file__).resolve().parents[1]
DAY = "2026-12-12"
SECRET = "this-field-must-not-travel"


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    for var, child in (("HOME", "home"), ("USERPROFILE", "home"), ("DAILY_PILOT_HOME", "dp"),
                       ("PR__PATHS__DATA_ROOT", "records"), ("SKEL_TL_ROOT", "full")):
        (tmp_path / child).mkdir(exist_ok=True)
        monkeypatch.setenv(var, str(tmp_path / child))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    monkeypatch.setenv("PR_LEGACY", "0")


def data(path):
    html = path.read_text(encoding="utf-8")
    return json.loads(re.search(r'<script type="application/json" id="recall-data">(.*?)</script>', html, re.S)[1])


def drawn(record):
    return recall.story_days({DAY: record}, {}, lambda _: True)[0]


@pytest.mark.parametrize("day", ["2026-02-29", "2026-1-02", "../escape", None, "20261212", "2026-13-01"])
def test_bad_day(day):
    assert not recall.day_ok(day)


def test_only_existing_pages_and_visible_text():
    first = {"date": DAY, "title": "今天", "summary": "后来下雨了", "people": [{"name": "小郑", "private": SECRET}],
             "panels": [{"time": "10:30", "caption": "带了伞", "say": "谢谢", "who": "你", "attachment": SECRET}],
             "timeline": [{"detail": SECRET}], "hidden": SECRET}
    assert recall.story_days({DAY: first}, {}, lambda _: False) == []
    assert recall.story_days({"2026-12-11": first}, {}, lambda _: True) == []
    day = drawn(first)
    assert SECRET not in json.dumps(day)
    assert day["people"] == ["小郑"]
    assert [r["text"] for r in day["items"]] == ["后来下雨了", "小郑", "带了伞", "谢谢"]
    assert day["items"][-1]["time"] == "10:30"
    assert "第 1 格对白" in day["items"][-1]["source"]
    assert not any(r["text"] == "带了伞" for r in drawn(dict(first, quiet_day=True))["items"])


def test_explicit_person_vs_same_day():
    day = drawn({"people": ["小周", "杨云", "杨云飞", "王总"], "todos": [
        "给杨云飞回电", "小周末出去", "王总监来访", "小周拿样品"]})
    tasks = [r for r in day["items"] if r["kind"] == "todo"]
    assert [r.get("mentions") for r in tasks] == [["杨云飞"], None, None, ["小周"]]


def test_clip_keys_survive_sort_but_not_rewrites():
    s = {"todos": ["改合同", "买花", "改合同"], "done_todos": ["改合同"],
         "carry_todos": [{"text": "带伞", "since": "2026-12-11"}]}
    a = drawn(s)["items"]
    b = drawn(dict(s, todos=["买花", "改合同"]))["items"]
    assert len(a) == len({i["id"] for i in a}) == 4
    assert a[0]["id"] == b[1]["id"]
    assert a[0]["id"] != drawn({"todos": ["改合同。"]})["items"][0]["id"]
    assert a[-1]["since"] == "2026-12-11"


def test_safe_markup_scoped_bookmarks_and_no_raw_fields(tmp_path):
    dangerous = '</script><img src=x onerror="bad()">\u2028 & [[x]]'
    day = drawn({"title": dangerous, "panels": [{"caption": dangerous}]})
    a, b = [tmp_path / k / "recall.html" for k in ("a", "b")]
    for path in (a, b):
        html = recall.render([day], path.parent)
        assert dangerous not in html and str(tmp_path) not in html
        assert html.count("</script>") == 2
        recall.write_page(path, html)
        assert data(path)["days"][0]["items"][0]["text"] == dangerous
    assert data(a)["scope"] != data(b)["scope"]
    recall.write_page(a, recall.render([], a.parent))
    assert data(a)["days"] == []


def test_timeline_honors_shown_folds_and_ownership():
    day = {"day": DAY, "threads": [{"id": "t", "title": "访谈", "anchor": "15:40", "result": "下次再聊"}],
           "events": [{"detail": SECRET}], "folded": {"todos": [{"text": SECRET}]},
           "todos": [{"text": SECRET}], "agent": [], "shown": {
               "questions": [{"q": "哪天继续？", "thread": "t", "guess": SECRET}],
               "decisions": [{"text": "选星期六", "thread": "t", "qc": "partial", "quote": SECRET}],
               "todos": [{"text": "等消息", "thread": "t", "kind": "等对方"},
                         {"text": "代拟草稿", "thread": "t", "judge": {"owner": "AI", "basis": SECRET}},
                         {"text": "备好纸笔", "thread": "t", "ledger_id": SECRET},
                         {"text": SECRET, "thread": "orphan"}]}}
    [actual] = recall.timeline_days([day], lambda _: True)
    assert SECRET not in json.dumps(actual)
    assert [r["kind"] for r in actual["items"]] == ["decision", "waiting", "agent", "todo", "question", "note"]
    assert actual["items"][0]["warning"] == "原话仅部分核实"
    assert actual["items"][3]["group"] == recall.fingerprint(SECRET)
    assert actual["items"][0]["anchor"] == "t" and actual["items"][0]["time"] == "15:40"
    assert SECRET not in json.dumps(recall.timeline_days([dict(day, shown=None)], lambda _: True))
    assert not recall.timeline_days([day], lambda _: False)


def test_album_rebuild_open_and_phone_plan(tmp_path, monkeypatch):
    root = tmp_path / "book"
    result = render.publish_story(root, {"date": DAY, "summary": "做完了采访", "todos": ["去交稿"]})
    target = Path(result["recall_html"])
    assert target.is_file() and len(data(target)["days"]) == 1
    assert 'href="recall.html"' in Path(result["album_html"]).read_text(encoding="utf-8")
    plan = push.plan_files(root)
    assert plan["recall.html"] == target
    assert not any(p.startswith(("data/", "share/")) for p in plan)
    assert "recall.html" not in render.export_day_html(root, DAY)
    monkeypatch.setattr(commands, "get_vault_dir", lambda: root)
    monkeypatch.setattr(commands, "_open_file", lambda p: p == target)
    arg = build_parser().parse_args(["story", "open", "--recall"])
    assert commands.handle(arg)["opened"]
    (target.parent / (DAY + ".html")).unlink()
    render.render_album(root, load_pack(None))
    assert data(target)["days"] == []
    assert 'href="recall.html"' not in (target.parent / "index.html").read_text(encoding="utf-8")


def test_full_build_is_opt_in_and_only_rebuilds_index(tmp_path):
    base = tmp_path / "full"
    (base / "events").mkdir()
    (base / "html").mkdir()
    for iso in [DAY, "2026-12-11"]:
        (base / "events" / (iso + ".json")).write_text(json.dumps({"day": iso, "headline": iso, "events": [],
              "todos": [{"text": "买纸", "who": "本人"}]}), encoding="utf-8")
    orig = base / "html" / (DAY + ".html")
    orig.write_text("untouched", encoding="utf-8")
    runner = REPO / "engine" / "scripts" / "build_timeline.py"
    proc = subprocess.run([sys.executable, str(runner), "--recall"], capture_output=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert orig.read_text(encoding="utf-8") == "untouched"
    target = orig.with_name("recall.html")
    assert [d["day"] for d in data(target)["days"]] == [DAY]
    assert 'href="recall.html"' in orig.with_name("index.html").read_text(encoding="utf-8")
    (base / "events" / (DAY + ".json")).unlink()
    subprocess.run([sys.executable, "-c", "from tl import view; view.write_index()"], cwd=runner.parent, timeout=30, check=True)
    assert data(target)["days"] == []
    assert 'href="recall.html"' not in orig.with_name("index.html").read_text(encoding="utf-8")


def test_find_readonly_query_and_bounds(tmp_path, monkeypatch):
    root = tmp_path / "book"
    folder = root / "story"
    (folder / "data").mkdir(parents=True)
    for key in (DAY, "2026-12-01", "2026-12-10"):
        obj = {"date": key, "title": "汇报", "people": [{"name": "小满", "note": "审稿"}],
               "todos": ["交给小满核对", "问杨老师是否能参加"], "timeline": [{"detail": SECRET}]}
        (folder / "data" / (key + ".json")).write_text(json.dumps(obj), encoding="utf-8")
        if key != "2026-12-10":
            (folder / (key + ".html")).write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(commands, "get_vault_dir", lambda: root)
    before = {p: p.stat().st_mtime_ns for p in folder.rglob("*")}

    def query(*args):
        return commands.handle(build_parser().parse_args(["story", "find", *args]))

    res = query("12/1 核对", "--person", "小满")
    assert res["total"] == 1 and res["hits"][0]["page"] == "story/2026-12-01.html"
    assert res["skipped_days"] == 1 and res["searched_days"] == 2
    assert query("--person", "小满", "--kind", "todo")["total"] == 2
    assert query("--from-day", DAY, "--kind", "todo", "--limit", "1")["more"]
    assert not query("--from-day", "2026-12-20", "--to-day", DAY)["ok"]
    assert not query("--limit", "0", "审稿")["ok"]
    assert not query()["ok"]
    assert not query(SECRET)["hits"]
    assert before == {p: p.stat().st_mtime_ns for p in folder.rglob("*")}


def test_malformed_thread_does_not_reveal_fallback_rows():
    item = {"day": DAY, "threads": [{"title": "没有编号"}], "todos": [{"text": SECRET}], "headline": "旧数据"}
    assert SECRET not in json.dumps(recall.timeline_days([item], lambda _: True))


def test_recall_excludes_redirected_pages(tmp_path):
    root = tmp_path / "book"
    result = render.publish_story(root, {"date": DAY, "summary": "本地绘制的日页"})
    target = Path(result["recall_html"])
    page = target.with_name(DAY + ".html")
    other = tmp_path / "other.html"
    other.write_text(SECRET, encoding="utf-8")
    page.unlink()
    try:
        page.symlink_to(other)
    except OSError:
        pytest.skip("Symlinks unavailable on this platform")
    render.render_album(root, load_pack(None))
    assert data(target)["days"] == []
    target.unlink()
    target.symlink_to(other)
    assert "recall.html" not in push.plan_files(root)
    render.render_album(root, load_pack(None))
    assert not target.is_symlink()
    assert other.read_text(encoding="utf-8") == SECRET


def test_numbered_story_rename_reopen_and_private_history(tmp_path, monkeypatch):
    root = tmp_path / "case"
    wiki = root / "wiki"
    wiki.mkdir(parents=True)
    sheet, log = wiki / "todos.md", wiki / "todos-log.md"
    todo, new = "把初稿给小满", "把第二版发给小满"
    first, second = "2026-12-08", "2026-12-10"
    sheet.write_text(f"- [ ] [{first}] {todo} 🆔 masked0\n", encoding="utf-8")
    render.publish_story(root, {"date": first, "todos": [todo]}, welcome=True)
    sheet.write_text(f"- [x] [{first}] {new} 🆔 masked0 ✅ {second}\n", encoding="utf-8")
    result = render.publish_story(root, {"date": second, "done_todos": [new]}, welcome=True)
    public = Path(result["recall_html"])
    old, fresh = [d["items"][0] for d in reversed(data(public)["days"])]
    assert old["group"] == fresh["group"]
    assert old["text"] == todo and fresh["text"] == new
    render.publish_story(root, {"date": first, "todos": [todo]}, welcome=True)
    assert data(public)["days"][-1]["items"][0]["group"] == old["group"]
    # A second, distinct item with the very same wording is not a continuation.
    sheet.write_text(f"- [ ] [{first}] {new} 🆔 masked0\n- [ ] [{DAY}] {todo} 🆔 masked1\n"
                     f"- [ ] [{DAY}] {SECRET} 🆔 masked2\n", encoding="utf-8")
    render.publish_story(root, {"date": DAY, "todos": [todo]}, welcome=True)
    public_html = public.read_bytes()
    assert data(public)["days"][0]["items"][0]["group"] != old["group"]
    assert "history" not in data(public)
    log.write_text(f"- {second} 11:01 | masked0 | 还要做 → 办完了 | user | {SECRET} | {new}\n"
                   f"- {DAY} 18:01 | masked0 | 办完了 → 还要做 | user | {SECRET} | {new}\n"
                   f"- {DAY} 18:03 | masked2 | 还要做 → 不做了 | user | {SECRET} | {SECRET}\n", encoding="utf-8")
    monkeypatch.setattr(commands, "get_vault_dir", lambda: root)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (log, sheet, public)}
    res = commands.handle(build_parser().parse_args(["story", "history"]))
    path = Path(res["file"])
    assert res["linked"] == 2 and not res["opened"]
    assert all(before[p] == (p.read_bytes(), p.stat().st_mtime_ns) for p in before)
    assert path.name not in push.plan_files(root)
    assert all(x not in path.read_text(encoding="utf-8") for x in (SECRET, "masked0", "masked1", "masked2"))
    assert b"masked0" not in public_html
    payload = data(path)
    assert payload["scope"] != data(public)["scope"]
    item = payload["history"]["tasks"][old["group"]]
    assert item["state"] == "open" and not item["gap"]
    assert [e["to"] for e in item["changes"]] == ["done", "open"]
    assert "changes" not in data(public) and "task_links" not in render.export_day_html(root, first)


def test_untrusted_ambiguous_ids_and_old_checklist(tmp_path):
    from daily_pilot.story.recall_tasks import TaskIndex
    root = tmp_path / "case"
    (root / "wiki").mkdir(parents=True)
    (root / "wiki/todos.md").write_text(
        f"- [ ] [{DAY}] 旧条目\n- [ ] [{DAY}] 冲突 🆔 collision\n- [ ] [{DAY}] 其他 🆔 collision\n"
        f"- [ ] [{DAY}] 两件同名 🆔 aaa\n- [ ] [{DAY}] 两件同名 🆔 bbb\n", encoding="utf-8")
    index = TaskIndex(root)
    assert not index.bindings({"date": DAY, "todos": ["旧条目", "冲突", "其他", "两件同名"]})
    assert not index.bindings({"date": DAY, "carry_todos": [{"since": DAY, "text": "两件同名"}]})
    fake = {recall.fingerprint(DAY, "todo", "测试", ""): SECRET}
    assert "group" not in drawn({"task_links": fake, "todos": ["测试"]})["items"][0]
    # The organizer's arbitrary JSON cannot forge numbered associations.
    result = render.publish_story(root, {"date": DAY, "task_links": fake, "todos": ["测试"]}, welcome=True)
    assert SECRET not in Path(result["recall_html"]).read_text(encoding="utf-8")


def test_unlinked_repeated_task_names_keep_distinct_origins():
    first, next_day = "2026-12-01", "2026-12-08"
    rows = {first: {"todos": ["发周报"]}, next_day: {"todos": ["发周报"]},
            "2026-12-09": {"carry_todos": [{"text": "发周报", "since": next_day}]},
            DAY: {"done_todos": ["发周报"]}}
    a, b, carried, unknown = [d["items"][0] for d in recall.story_days(rows, {}, lambda _: True)]
    assert len({r["hint"] for r in (a, b, unknown)}) == 3
    assert b["hint"] == carried["hint"]
    assert all("group" not in r for r in (a, b, carried, unknown))


def test_history_keeps_gaps_and_automatic_closes_visible(tmp_path):
    from daily_pilot.story.recall_tasks import TaskIndex
    (tmp_path / "wiki").mkdir()
    (tmp_path / "wiki/todos.md").write_text(f"- [ ] [{DAY}] 订书 🆔 book1\n", encoding="utf-8")
    (tmp_path / "wiki/todos-log.md").write_text(
        f"- 2026-04-31 41:22 | book1 | 还要做 → 办完了 | user | {SECRET} | extra\n"
        f"- {DAY} 23:12 | book1 | 可能办完了 → 办完了 | auto | {SECRET} | 订书\n", encoding="utf-8")
    index = TaskIndex(tmp_path)
    story = {"date": DAY, "todos": ["订书"]}
    story["task_links"] = index.bindings(story)
    snap = index.snapshot([drawn(story)])
    [item] = snap["tasks"].values()
    assert item["gap"] and item["state"] == "open"
    assert len(item["changes"]) == 1 and item["changes"][0]["by"] == "auto"
    assert SECRET not in json.dumps(snap)


def test_timeline_completed_tasks_and_placeholder_ids():
    doc = {"day": DAY, "threads": [{"id": "A", "title": "验收"}], "shown": {"todos": [
        {"thread": "A", "text": "准备好展台", "ledger_id": "new", "status": "已办"},
        {"thread": "A", "text": SECRET, "show": False},
        {"thread": "A", "text": "取件", "ledger_id": "L20261212-01", "status": "未办"}]}}
    rows = recall.timeline_days([doc], lambda _: True)[0]["items"]
    assert rows[0]["kind"] == "done" and "group" not in rows[0]
    assert rows[1]["kind"] == "todo" and "group" in rows[1]
    assert SECRET not in json.dumps(rows)


def test_person_brief_matches_page_index_and_uses_direct_records_only(tmp_path, monkeypatch):
    root = tmp_path / "book"
    rec = {"date": DAY, "title": SECRET, "summary": f"小满和我们喝了茶。{SECRET}。",
           "people": [{"name": "小满", "note": "约好下周末见面"}, {"name": "杨云"}, {"name": "杨云飞"}],
           "todos": ["给小满送一份样品", "给杨云飞回电", SECRET], "decisions": ["和小满说定改走南门", SECRET]}
    res = render.publish_story(root, rec)
    card = data(Path(res["recall_html"]))["briefs"]["小满"]
    monkeypatch.setattr(commands, "get_vault_dir", lambda: root)
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}

    def query(name):
        return commands.handle(build_parser().parse_args(["story", "brief", name]))

    result = query("小满")
    assert result["ok"] and result["count"] == card["count"]
    assert SECRET not in json.dumps(result)
    assert result["sections"]["decisions"]["items"][0]["text"] == "和小满说定改走南门"
    assert result["sections"]["tasks"]["items"][0]["page"] == f"story/{DAY}.html"
    assert set(result["sections"]) == set(card["sections"])
    assert query("杨云")["sections"] == {}
    assert query("小")["code"] == "ERR_NO_PERSON"
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*")}


def test_brief_follows_numbered_tasks_but_never_infers_a_live_obligation():
    stories = {}
    for i in range(1, 7):
        date = f"2026-12-{i:02d}"
        field, kind = ("todos", "todo") if i < 6 else ("done_todos", "done")
        value = f"把第 {i} 版交给小满"
        stories[date] = {"people": ["小满"], "decisions": [f"与小满定下第 {i} 次修改"], field: [value],
                         "task_links": {recall.fingerprint(date, kind, value, ""): recall.fingerprint("constant")}}
    card = recall.brief(recall.story_days(stories, {}, lambda _: True), "小满")
    assert card["days"] == 6 and card["last"] == "2026-12-06"
    assert "tasks" not in card["sections"] and card["sections"]["done"]["total"] == 1
    assert card["sections"]["decisions"]["total"] == 6
    assert [r["day"][-2:] for r in card["sections"]["decisions"]["items"]] == ["06", "05", "04"]


def test_full_brief_keeps_role_and_verification_and_excludes_same_day_items():
    day = {"day": DAY, "threads": [{"id": "A", "title": "会面", "who": "和小满", "result": "一起核对场地"}],
           "shown": {"todos": [{"who": "小满", "text": "等图纸", "kind": "等对方", "thread": "A"}],
                     "decisions": [{"text": "小满决定用旧样品", "thread": "A", "qc": "missing"},
                                   {"text": SECRET, "thread": "A", "with": "小满"}],
                     "questions": [{"q": "小满何时到？", "guess": SECRET, "thread": "A"}]}}
    result = recall.brief(recall.timeline_days([day], lambda _: True), "小满")
    assert set(result["sections"]) == {"moments", "decisions", "waiting", "questions"}
    assert result["sections"]["decisions"]["items"][0]["warning"] == "原话未核实"
    assert SECRET not in json.dumps(result)


def test_meeting_brief_uses_the_latest_known_time_and_carries_quote_warning():
    data = {"day": DAY, "threads": [
        {"id": "early", "title": "早会", "who": "和小满", "anchor": "9:30"},
        {"id": "late", "title": "复核", "who": "和小满", "anchor": "16:30"}],
        "shown": {"decisions": [{"thread": "early", "text": "小满和我说定用初稿"},
                               {"thread": "late", "text": "小满改用复核版", "qc": "partial"}]}}
    projected = recall.timeline_days([data], lambda _: True)
    entries = recall.brief(projected, "小满")["sections"]["decisions"]["items"]
    assert [r["time"] for r in entries] == ["16:30", "9:30"]
    assert entries[0]["warning"] == "原话仅部分核实"


@pytest.mark.parametrize(("query", "start", "end", "annual"), [
    ("上周五", "2023-12-29", "2023-12-29", ""),
    ("这周", "2024-01-01", "2024-01-07", ""),
    ("本星期天", "2024-01-07", "2024-01-07", ""),
    ("上个月", "2023-12-01", "2023-12-31", ""),
    ("昨日", "2023-12-31", "2023-12-31", ""),
    ("去年", "2023-01-01", "2023-12-31", ""),
    ("去年2月", "2023-02-01", "2023-02-28", ""),
    ("今年２月", "2024-02-01", "2024-02-29", ""),
    ("2024-2", "2024-02-01", "2024-02-29", ""),
    ("2024年2月29号", "2024-02-29", "2024-02-29", ""),
    ("2月29日", "", "", "02-29"),
    ("12月", "", "", "12"),
])
def test_calendar_windows(query, start, end, annual):
    from datetime import date
    words, dates = recall.query_dates(query + " 合同", date(2024, 1, 1))
    assert words == ["合同"]
    assert len(dates) == 1
    assert (dates[0]["start"], dates[0]["end"], dates[0]["annual"]) == (start, end, annual)


def test_find_distinguishes_a_date_from_a_number_or_phrase():
    from datetime import date
    days = [{"day": d, "title": "读书", "mood": "", "items": [{"kind": "note", "text": t}]}
            for d, t in [("2024-03-05", "附录"), ("2024-03-04", "昨天定为 3.50 元"),
                         ("2023-03-05", "票价 5 元"), ("2024-03-03", "昨天提到 3.5 元")]]

    def lookup(q):
        return [r["day"] for r in recall.find(days, q, today=date(2024, 3, 5))["hits"]]

    assert lookup("3.5") == ["2024-03-05", "2023-03-05"]
    assert lookup("“３．５”") == ["2024-03-04", "2024-03-03"]
    assert lookup("3.50") == ["2024-03-04"]
    assert lookup('昨天 "昨天定为 3.50"') == ["2024-03-04"]
    assert lookup("昨天 今天") == []
    assert lookup("上周日 3月") == ["2024-03-03"]
    assert lookup("周日") == ["2024-03-03", "2023-03-05"]
    assert lookup("今年 3/5") == ["2024-03-05"]
    assert lookup("“昨天”") == ["2024-03-04", "2024-03-03"]
    assert recall.find(days, "2023-02-29")["date_filters"] == []
