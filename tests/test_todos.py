"""Tests for the to-do list that follows up: states, verdicts, phone taps, undo, put-away, and what the phone gets."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from daily_pilot.config import apply_answers, load_state
from daily_pilot.record import followup
from daily_pilot.record.publisher import publish_daily_record

OLD_LIST = (
    "# 待办与承诺\n"
    "\n"
    "> 格式：`- [ ] [YYYY-MM-DD] 事项（相关人：[[名字]]）`\n"
    "\n"
    "## 工作\n"
    "- [ ] [2026-11-20] 周五前把报表发给 [[李姐]]\n"
    "- [x] [2026-11-18] 把合同发给 [[王总]] ✅ 2026-11-19\n"
    "  - 合同要盖章那一版（手写的备注）\n"
    "- [ ] [2026-11-25] 给 [[妈妈]] 订车票\n"
    "随手记一笔：周末去看展\n"
    "- [ ] 没写日期的一条\n"
    "- [ ] [2026-11-28] 把 3000 块定金转给 [[王总]]\n"
)


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_user_home = tmp_path / "user_home"
    fake_user_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_user_home))
    monkeypatch.setenv("USERPROFILE", str(fake_user_home))
    dp_home = tmp_path / "dp_home"
    monkeypatch.setenv("DAILY_PILOT_HOME", str(dp_home))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    return dp_home


@pytest.fixture()
def vault(isolated_home: Path, tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    (root / "wiki").mkdir(parents=True)
    apply_answers({"paths.data_dir": str(tmp_path / "data"), "paths.output_dir": str(root)})
    return root


def _write(root: Path, text: str, newline: str = "\n") -> Path:
    f = root / "wiki" / "todos.md"
    with open(f, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace("\n", newline))
    return f


def _raw(f: Path) -> str:
    with open(f, encoding="utf-8", newline="") as fh:
        return fh.read()


def _today(offset: int = 0) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def _by_text(root: Path, words: str) -> dict:
    return next(t for t in followup.read_todos(root) if words in t["text"])


# ---------------------------------------------------------------------------------------
def test_an_older_list_is_read_as_it_is_and_only_the_changed_line_is_rewritten(vault: Path, tmp_path: Path) -> None:
    f = _write(vault, OLD_LIST)
    items = followup.read_todos(vault)
    assert [(t["text"], t["state"]) for t in items] == [
        ("周五前把报表发给 [[李姐]]", "open"), ("把合同发给 [[王总]]", "done"), ("给 [[妈妈]] 订车票", "open"),
        ("把 3000 块定金转给 [[王总]]", "open")]
    # numbers are the ones older versions gave (the organizer and the command line may still hold them)
    assert items[0]["id"] == followup.todo_id("2026-11-20", "周五前把报表发给 [[李姐]]")
    assert items[1]["id"] == followup.todo_id("2026-11-18", "把合同发给 [[王总]]")
    assert items[3]["money_or_promise"] and not items[0]["money_or_promise"]   # money is noticed from the words
    assert [t["text"] for t in followup.open_todos(vault)] == ["周五前把报表发给 [[李姐]]", "给 [[妈妈]] 订车票", "把 3000 块定金转给 [[王总]]"]

    res = followup.change_todos(vault, ["订车票"], "done", day="2026-12-06")
    assert [(c["text"], c["from"], c["to"]) for c in res["changed"]] == [("给 [[妈妈]] 订车票", "open", "done")]
    before, after = OLD_LIST.split("\n"), _raw(f).split("\n")
    assert len(before) == len(after)
    diff = [(a, b) for a, b in zip(before, after) if a != b]
    assert diff == [("- [ ] [2026-11-25] 给 [[妈妈]] 订车票", f"- [x] [2026-11-25] 给 [[妈妈]] 订车票 🆔 {items[2]['id']} ✅ 2026-12-06")]

    # the whole list was copied once, before the first line was written the new way
    backups = sorted((tmp_path / "data" / "backup").glob("todos-*.md"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == OLD_LIST
    log = (vault / "wiki" / "todos-log.md").read_text(encoding="utf-8")
    assert f"| {items[2]['id']} | 还要做 → 办完了 | user |" in log and "给妈妈订车票" in log

    # the number stays once written, even when the words are edited by hand
    followup.change_todos(vault, ["报表发给"], "wait")
    _write(vault, _raw(f).replace("周五前把报表发给", "下周一前把报表发给"))
    assert _by_text(vault, "报表")["id"] == items[0]["id"] and _by_text(vault, "报表")["state"] == "waiting"
    assert len(list((tmp_path / "data" / "backup").glob("todos-*.md"))) == 1   # only ever once
    assert load_state()["todos_backups"]


def test_windows_line_endings_and_a_bom_survive(vault: Path) -> None:
    f = _write(vault, "\ufeff" + OLD_LIST, newline="\r\n")
    followup.change_todos(vault, ["3000 块定金"], "drop", day="2026-12-06")
    followup.add_todos(vault, ["新的一件事"], "2026-12-06")
    raw = _raw(f)
    assert raw.startswith("\ufeff# 待办与承诺\r\n") and "\n" not in raw.replace("\r\n", "")
    assert "随手记一笔：周末去看展\r\n" in raw and "- [-] [2026-11-28] 把 3000 块定金转给 [[王总]] #钱或承诺 🆔 " in raw
    assert raw.endswith("新的一件事 🆔 " + followup.todo_id("2026-12-06", "新的一件事") + "\r\n")


def test_every_state_and_field_reads_back_the_way_it_was_written(vault: Path) -> None:
    lines = [
        "- [ ] [2026-12-05] 周五前把报表发给 [[李姐]] 📅 2026-12-06 🆔 a1b2c3",
        "- [ ] [2026-12-03] 等 [[李姐]] 回报价 #在等 🆔 d4e5f6 💬 12-05 李姐说下周一给",
        "- [ ] [2026-12-04] 查必应后台的转化设置 #交给AI 🆔 7a8b9c",
        "- [ ] [2026-12-01] 给 [[妈妈]] 订车票 #可能办完了 🆔 0a1b2c 💬 12-06 收到 12306 出票通知",
        "- [ ] [2026-11-28] 把 3000 块定金转给 [[王总]] #钱或承诺 🆔 5e6f7a",
        "- [x] [2026-12-02] 把合同发给 [[王总]] 🆔 9f8e7d ✅ 2026-12-04",
        "- [-] [2026-11-20] 去看那个展 🆔 1c2d3e ❌ 2026-12-01",
        "- [ ] [2026-12-02] 等回电 #在等 👤 [[张三]] 🆔 2b3c4d",
    ]
    _write(vault, "# 待办与承诺\n\n" + "\n".join(lines) + "\n")
    items = followup.read_todos(vault)
    assert [t["state"] for t in items] == ["open", "waiting", "ai", "maybe", "open", "done", "dropped", "waiting"]
    assert [t["id"] for t in items] == ["a1b2c3", "d4e5f6", "7a8b9c", "0a1b2c", "5e6f7a", "9f8e7d", "1c2d3e", "2b3c4d"]
    assert items[0]["due"] == "2026-12-06" and items[1]["note"] == "12-05 李姐说下周一给" and items[1]["waits_on"] == "李姐"
    assert items[7]["waits_on"] == "张三" and items[7]["text"] == "等回电"
    assert items[4]["money_or_promise"] and items[5]["closed_on"] == "2026-12-04" and items[6]["closed_on"] == "2026-12-01"
    assert [followup._render(t) for t in items] == lines
    # words the list does not use as fields stay in the words
    _write(vault, "- [ ] [2026-12-01] 回复💬消息给小王\n- [ ] [2026-12-01] 做X 🆔 abc123 ⏳ 2026-12-01\n")
    a, b = followup.read_todos(vault)
    assert a["text"] == "回复💬消息给小王" and b["id"] == "abc123" and followup._render(b) == "- [ ] [2026-12-01] 做X ⏳ 2026-12-01 🆔 abc123"


def test_new_todos_carry_their_kind_and_the_same_thing_is_not_written_twice(vault: Path) -> None:
    added, already = followup.add_todos(vault, [
        {"text": "等 [[李姐]] 回报价", "type": "在等别人", "who": "[[李姐]]"},
        {"text": "查必应后台的转化设置", "type": "交给AI"},
        {"text": "周五前把报表发给 [[李姐]]", "due": "2026-12-06"},
        {"text": "把房租交了", "money_or_promise": True},
        "给妈妈订车票",
    ], "2026-12-05")
    assert [t["state"] for t in added] == ["waiting", "ai", "open", "open", "open"] and already == []
    md = (vault / "wiki" / "todos.md").read_text(encoding="utf-8")
    assert "- [ ] [2026-12-05] 等 [[李姐]] 回报价 #在等 🆔 " in md and "查必应后台的转化设置 #交给AI 🆔" in md
    assert "周五前把报表发给 [[李姐]] 📅 2026-12-06 🆔" in md and "把房租交了 #钱或承诺 🆔" in md
    added, already = followup.add_todos(vault, ["给妈妈订车票"], "2026-12-05")
    assert added == [] and already == []        # the very same sentence on the same day: a day published twice
    added, already = followup.add_todos(vault, ["周五前把那份报表发给 [[李姐]]"], "2026-12-06")
    assert added == [] and already == ["周五前把那份报表发给 [[李姐]]"]
    # only the person's own to-dos count as theirs
    assert [t["text"] for t in followup.open_todos(vault)] == ["周五前把报表发给 [[李姐]]", "把房租交了", "给妈妈订车票"]
    assert followup.counts(followup.pending_todos(vault)) == {"mine": 3, "maybe": 0, "waiting": 1, "ai": 1}


BUNDLE = (
    "# 2026-12-06 个人记录素材包\n\n"
    "## 前情提要（写今天之前先看）\n- [x1] 给妈妈订车票（12306 已出票）\n\n"
    "## 待办的后续\n### [a] 周五前把报表发给 [[李姐]]\n- 12-06 14:02 微信 李姐：报表收到了，下午我看\n\n"
    "## 手机通知摘录\n- [09:10] 支付宝 转账成功：你向王总转账 3000.00 元\n"
)


def test_verdicts_close_only_on_a_quote_found_in_the_material(vault: Path) -> None:
    _write(vault, "\n".join([
        "- [ ] [2026-12-01] 周五前把报表发给 [[李姐]] 🆔 aaaaaa",
        "- [ ] [2026-12-01] 给 [[妈妈]] 订车票 🆔 bbbbbb",
        "- [ ] [2026-11-28] 把 3000 块定金转给 [[王总]] 🆔 cccccc",
        "- [ ] [2026-11-20] 去看那个展 🆔 dddddd",
        "- [ ] [2026-12-02] 李姐回报价 🆔 eeeeee",
        "- [ ] [2026-12-02] 写周报 #可能办完了 🆔 ffffff 💬 12-05 看着写了",
        "- [ ] [2026-12-02] 跟小周说一声 🆔 gggggg",
    ]) + "\n")
    res = followup.apply_review(vault, [
        {"id": "aaaaaa", "verdict": "done", "note": "李姐说收到了", "quote": "报表收到了，下午我看", "source": "微信 李姐 12-06 14:02"},
        {"id": "bbbbbb", "verdict": "done", "quote": "12306 已出票"},          # only in the list's own notes: proves nothing
        {"id": "cccccc", "verdict": "done", "quote": "你向王总转账 3000.00 元"},  # found, but money waits for the person
        {"id": "dddddd", "verdict": "drop", "note": "展览上周就结束了"},   # nothing in the material shows it: left alone, not asked
        {"id": "eeeeee", "verdict": "waiting", "note": "李姐说下周一给"},
        {"id": "ffffff", "verdict": "open", "note": "周报还差一段"},
        {"id": "nope00", "verdict": "done"},
    ], "2026-12-06", BUNDLE, legacy_done=["跟小周"])
    assert [(c["id"], c["how"]) for c in res["closed"]] == [("aaaaaa", "ai")]
    assert {m["id"]: m["reason"] for m in res["maybe"]} == {
        "bbbbbb": "素材里没找到这句原话", "cccccc": "钱或答应别人的事，要你自己点", "gggggg": "没给出素材里的原话"}
    assert res["unknown"] == ["nope00"]
    st = {t["id"]: t for t in followup.read_todos(vault)}
    assert st["aaaaaa"]["state"] == "done" and st["aaaaaa"]["closed_on"] == "2026-12-06"
    assert st["dddddd"]["state"] == "open" and st["dddddd"]["note"] == ""
    assert st["eeeeee"]["state"] == "waiting" and st["eeeeee"]["note"] == "12-06 李姐说下周一给"
    assert st["ffffff"]["state"] == "open" and st["ffffff"]["note"] == "12-06 周报还差一段"   # it only looked done
    assert st["cccccc"]["money_or_promise"] and "#钱或承诺" in (vault / "wiki" / "todos.md").read_text(encoding="utf-8")
    assert followup.quote_found("报表 收到了！下午我看", followup._norm(followup.material_text(BUNDLE)))
    assert followup.quote_found("我记得她说报表收到了下午我看完再回", followup._norm(BUNDLE))   # 8 characters in a row are enough
    assert not followup.quote_found("收到", "")

    # undone by the person: from then on only the person closes it
    followup.change_todos(vault, ["aaaaaa"], "undo")
    assert _by_text(vault, "报表")["state"] == "open"
    res = followup.apply_review(vault, [{"id": "aaaaaa", "verdict": "done", "quote": "报表收到了，下午我看"}], "2026-12-07", BUNDLE)
    assert res["closed"] == [] and res["maybe"][0]["reason"] == "你撤销过，要你自己点"
    assert followup.change_todos(vault, ["aaaaaa"], "done")["changed"][0]["to"] == "done"


def test_not_needed_is_put_away_only_when_the_material_shows_it_and_never_for_money(vault: Path) -> None:
    _write(vault, "- [ ] [2026-12-01] 去看那个展 🆔 hhhhhh\n- [ ] [2026-12-01] 答应王总周五给反馈 #钱或承诺 🆔 iiiiii\n"
                  "- [ ] [2026-12-01] 订周末的餐厅 🆔 jjjjjj\n- [ ] [2026-12-01] 问问物业停车位 🆔 kkkkkk\n")
    material = "## 微信\n- 小周 12-05 18:02：周六先不聚了，改天再约\n- 王总 12-05 19:00：反馈不急了"
    res = followup.apply_review(vault, [
        {"id": "hhhhhh", "verdict": "drop", "note": "展应该结束了"},                                   # nothing shows it
        {"id": "iiiiii", "verdict": "drop", "note": "王总说不急", "quote": "反馈不急了"},                # a promise
        {"id": "jjjjjj", "verdict": "drop", "note": "周末的饭局取消了", "quote": "周六先不聚了", "source": "微信 小周"},
        {"id": "kkkkkk", "verdict": "drop", "note": "没人回复，石沉大海", "quote": "物业那边没人回复"}],   # not in the material
        "2026-12-06", material)
    assert [(c["id"], c["state"]) for c in res["closed"]] == [("jjjjjj", "dropped")]
    assert "周六先不聚了" in res["closed"][0]["why"]
    assert [m["id"] for m in res["maybe"]] == ["iiiiii"]                     # only money or a promise is asked about
    assert _by_text(vault, "看那个展")["state"] == "open" and _by_text(vault, "停车位")["state"] == "open"
    # the person can take it back: the organizer's reason no longer shows as the latest news, and it is not asked again
    assert followup.change_todos(vault, ["jjjjjj"], "undo", day="2026-12-06")["changed"][0]["to"] == "open"
    assert "你点了撤销" in _by_text(vault, "餐厅")["note"]
    res = followup.apply_review(vault, [{"id": "jjjjjj", "verdict": "drop", "quote": "周六先不聚了"}], "2026-12-07", material)
    assert res["closed"] == res["maybe"] == [] and _by_text(vault, "餐厅")["state"] == "open"


def test_putting_away_needs_the_whole_sentence_and_not_the_request_itself(vault: Path) -> None:
    _write(vault, "- [ ] [2026-12-01] 周五前把报表发给 [[李姐]] 🆔 nnnnnn\n")
    material = "## 待办的后续\n### [nnnnnn] 周五前把报表发给 [[李姐]]\n- 12-01 微信 李姐：周五前把报表发给我\n- 12-05 微信 李姐：下午三点开会，讨论下周的排期"
    for quote in ("周五前把报表发给我",                                  # the request itself
                  "周五前把报表发给我，不过后来她说不用发了",              # a true half and an invented half
                  "下午三点开会讨论下周排期"):                            # not word for word
        res = followup.apply_review(vault, [{"id": "nnnnnn", "verdict": "drop", "note": "李姐不要了", "quote": quote}], "2026-12-06", material)
        assert res["closed"] == [] and _by_text(vault, "报表")["state"] == "open", quote


def test_what_the_organizer_put_away_shows_on_the_phone_and_goes_back_where_it_was(vault: Path) -> None:
    _write(vault, "- [ ] [2026-12-01] 等快递员回电话 #在等 🆔 llllll\n- [ ] [2026-12-01] 帮我整理上个月的发票 #交给AI 🆔 mmmmmm\n")
    day = _today()
    material = "- 快递 12-05：您的快递已放驿站\n- 李姐 12-05：发票不用整理了，财务那边做了"
    followup.apply_review(vault, [{"id": "llllll", "verdict": "drop", "note": "快递已经放驿站了", "quote": "您的快递已放驿站"},
                                  {"id": "mmmmmm", "verdict": "drop", "note": "李姐说财务做了", "quote": "发票不用整理了"}], day, material)
    doc = followup.todos_json(vault, day)
    rc = {c["id"]: c for c in doc["recent_closed"]}
    assert (rc["llllll"]["how"], rc["llllll"]["state"], rc["llllll"]["back"]) == ("ai", "dropped", "waiting")
    assert rc["llllll"]["why"].startswith("快递已经放驿站了")
    # handed to an AI: it stays with it, with the reason, so whoever does it closes it
    assert "mmmmmm" not in rc and _by_text(vault, "发票")["state"] == "ai" and "财务做了" in _by_text(vault, "发票")["note"]
    followup.change_todos(vault, ["llllll"], "undo", day=day)
    assert _by_text(vault, "快递员")["state"] == "waiting"


def test_phone_taps_apply_once_win_over_the_organizer_and_undo(vault: Path) -> None:
    _write(vault, "- [ ] [2026-12-01] 周五前把报表发给 [[李姐]] 🆔 aaaaaa\n- [ ] [2026-12-01] 给 [[妈妈]] 订车票 🆔 bbbbbb\n"
                  "- [ ] [2026-12-01] 跟小周说一声 🆔 cccccc\n")
    followup.apply_review(vault, [{"id": "bbbbbb", "verdict": "maybe", "note": "收到出票通知"}], "2026-12-05", "")
    ms = int(datetime(2026, 12, 6, 9, 0).timestamp() * 1000)
    marks = [
        {"mark": "m-1", "id": "aaaaaa", "action": "done", "at": ms, "src": "me"},
        {"mark": "m-2", "id": "bbbbbb", "action": "open", "at": ms + 1000, "src": "notif"},
        {"mark": "m-3", "id": "zzzzzz", "action": "done", "at": ms + 2000, "text": "早就删了的一件"},
        {"mark": "m-4", "id": "cccccc", "action": "wait", "at": ms + 3000, "src": "widget"},
    ]
    res = followup.apply_marks(vault, marks)
    assert res["applied"] == ["m-1", "m-2", "m-3", "m-4"] and res["not_found"] == ["zzzzzz"]
    st = {t["id"]: t for t in followup.read_todos(vault)}
    assert (st["aaaaaa"]["state"], st["aaaaaa"]["closed_on"]) == ("done", "2026-12-06")
    assert st["bbbbbb"]["state"] == "open" and st["cccccc"]["state"] == "waiting"
    log = (vault / "wiki" / "todos-log.md").read_text(encoding="utf-8")
    assert "2026-12-06 09:00 | aaaaaa | 还要做 → 办完了 | user | 手机「我的」页点了「办完了」" in log
    assert "| zzzzzz | 找不到这一条 | user |" in log and "早就删了的一件" in log

    # the same taps again (the phone keeps them until it sees them confirmed): nothing happens twice
    again = followup.apply_marks(vault, marks)
    assert again["applied"] == [] and again["already_known"] == 4
    assert log == (vault / "wiki" / "todos-log.md").read_text(encoding="utf-8")

    # the person said 还没 to "looks done": the organizer can no longer close it on its own, nor can time
    res = followup.apply_review(vault, [{"id": "bbbbbb", "verdict": "done", "quote": "已出票"}], "2026-12-07", "- 12306 已出票")
    assert res["closed"] == [] and _by_text(vault, "车票")["state"] == "maybe"
    assert followup.auto_confirm(vault, _today(30)) == []

    # undo puts it back the way it was before it was closed
    res = followup.apply_marks(vault, [{"mark": "m-5", "id": "aaaaaa", "action": "undo", "at": ms + 9000}])
    assert res["changed"] == [{"id": "aaaaaa", "text": "周五前把报表发给 [[李姐]]", "from": "done", "to": "open"}]
    followup.change_todos(vault, ["cccccc"], "done")
    assert followup.change_todos(vault, ["跟小周"], "undo")["changed"][0]["to"] == "waiting"
    assert followup.marks_applied()[-1] == "m-5"
    assert followup.read_marks(Path("/nonexistent/marks.jsonl")) == []


def test_review_fixes_copying_the_item_back_undo_of_own_tap_money_flag_and_what_the_phone_is_told(vault: Path) -> None:
    _write(vault, "\n".join([
        "- [ ] [2026-12-01] 周五前把报表发给 [[李姐]] 🆔 aaaaaa",
        "- [ ] [2026-12-01] 答应王总周五给反馈 🆔 bbbbbb",
        "- [ ] [2026-12-01] 给 [[妈妈]] 订车票 🆔 cccccc",
        "- [ ] [2026-12-01] 写周报 #可能办完了 🆔 dddddd 💬 12-05 看着写了",
    ]) + "\n")
    # the item's own wording heads its follow-up in the bundle: copying it back is not a quote; nor is a two-character word
    res = followup.apply_review(vault, [
        {"id": "aaaaaa", "verdict": "done", "quote": "周五前把报表发给李姐"},
        {"id": "bbbbbb", "verdict": "done", "quote": "报表收到了，下午我看", "money_or_promise": True},   # an older promise
        {"id": "cccccc", "verdict": "done", "quote": "收到"},
    ], "2026-12-06", BUNDLE)
    assert res["closed"] == [] and {m["id"] for m in res["maybe"]} == {"aaaaaa", "bbbbbb", "cccccc"}
    assert "答应王总周五给反馈 #可能办完了 #钱或承诺" in (vault / "wiki" / "todos.md").read_text(encoding="utf-8")
    assert _by_text(vault, "反馈")["money_or_promise"]

    # the person taps 办完了 on "looks done" and then undoes it: back to "looks done", as the phone shows it
    ms = int(datetime(2026, 12, 6, 9, 0).timestamp() * 1000)
    followup.apply_marks(vault, [{"mark": "u-1", "id": "cccccc", "action": "done", "at": ms},
                                 {"mark": "u-2", "id": "cccccc", "action": "undo", "at": ms + 1000}])
    assert _by_text(vault, "车票")["state"] == "maybe"

    doc = followup.todos_json(vault, "2026-12-06")
    by = {i["id"]: i for i in doc["items"]}
    assert by["cccccc"]["no_auto"] is True          # the person undid a close: it waits for them
    assert by["bbbbbb"]["no_auto"] is True          # money or a promise
    assert by["dddddd"]["no_auto"] is True          # written by hand: no date it started to look done
    assert by["aaaaaa"]["no_auto"] is False         # the organizer marked it today: put away after the days

    # closed while catching up an old day: still shown as just closed (and where undo puts it back)
    followup.apply_review(vault, [{"id": "aaaaaa", "verdict": "done", "quote": "报表收到了，下午我看"}], "2026-11-20", BUNDLE)
    doc = followup.todos_json(vault, _today())
    got = [c for c in doc["recent_closed"] if c["id"] == "aaaaaa"]
    assert got and got[0]["on"] == _today() and got[0]["back"] == "open"


def test_looks_done_is_put_away_after_the_configured_days_but_money_waits(vault: Path) -> None:
    _write(vault, "- [ ] [2026-12-01] 给 [[妈妈]] 订车票 🆔 bbbbbb\n- [ ] [2026-12-01] 把定金转给王总 🆔 cccccc\n")
    followup.apply_review(vault, [{"id": "bbbbbb", "verdict": "maybe", "note": "收到出票通知"},
                                  {"id": "cccccc", "verdict": "maybe", "note": "看着转了"}], _today(), "")
    assert followup.pending_todos(vault)[0]["maybe_since"] == _today()
    assert followup.auto_confirm(vault, _today(2)) == []
    apply_answers({"todos.auto_confirm_days": 0})
    assert followup.auto_confirm(vault, _today(30)) == []          # 0: always wait for a tap
    apply_answers({"todos.auto_confirm_days": 3})
    closed = followup.auto_confirm(vault, _today(3))
    assert [(c["id"], c["how"]) for c in closed] == [("bbbbbb", "auto")] and "3 天没点" in closed[0]["why"]
    assert _by_text(vault, "定金")["state"] == "maybe"
    doc = followup.todos_json(vault, _today(3))
    assert doc["recent_closed"][0]["how"] == "auto" and doc["recent_closed"][0]["id"] == "bbbbbb"
    assert followup.done_on(vault, _today(3)) == []                 # put away is not "done today" on the comic


def test_todos_json_for_the_phone(vault: Path) -> None:
    _write(vault, "\n".join([
        "# 待办与承诺", "",
        f"- [ ] [{_today(-1)}] 周五前把报表发给 [[李姐]] 📅 {_today(1)} 🆔 a1b2c3",
        f"- [ ] [{_today(-3)}] 等 [[李姐]] 回报价 #在等 🆔 d4e5f6 💬 12-05 李姐说下周一给",
        f"- [ ] [{_today(-2)}] 查必应后台的转化设置 #交给AI 🆔 7a8b9c",
        f"- [ ] [{_today(-9)}] 很久以前的一件事 🆔 1d1d1d",
        f"- [ ] [{_today(-5)}] 给 [[妈妈]] 订车票 #可能办完了 🆔 0a1b2c 💬 收到 12306 出票通知",
        f"- [x] [{_today(-4)}] 把合同发给 [[王总]] 🆔 9f8e7d ✅ {_today()}",
        f"- [-] [{_today(-20)}] 去看那个展 🆔 1c2d3e ❌ {_today(-1)}",
        f"- [x] [{_today(-30)}] 早就办完的 🆔 2e2e2e ✅ {_today(-10)}",
    ]) + "\n")
    doc = followup.todos_json(vault)
    assert doc["schema"] == 1 and len(doc["rev"]) == 8 and doc["auto_confirm_days"] == 3
    assert doc["counts"] == {"mine": 2, "maybe": 1, "waiting": 1, "ai": 1}
    assert [i["id"] for i in doc["items"]] == ["0a1b2c", "a1b2c3", "1d1d1d", "d4e5f6", "7a8b9c"]   # looks-done first, then by due
    first = doc["items"][1]
    assert set(first) == {"id", "text", "day", "age_days", "state", "due", "who", "note", "why", "money_or_promise", "stale", "maybe_since", "no_auto"}
    assert first["text"] == "周五前把报表发给李姐" and first["who"] == "李姐" and first["due"] == _today(1) and first["why"] == ""
    assert doc["items"][0]["why"] == "收到 12306 出票通知" and doc["items"][3]["who"] == "李姐"
    assert doc["items"][2]["stale"] is True and first["stale"] is False
    assert {(c["id"], c["state"]) for c in doc["recent_closed"]} == {("9f8e7d", "done"), ("1c2d3e", "dropped")}
    assert doc["rev"] == followup.todos_json(vault)["rev"]
    followup.change_todos(vault, ["a1b2c3"], "done")
    assert doc["rev"] != followup.todos_json(vault)["rev"]


def test_the_phone_page_and_the_comic_count_only_the_persons_own(isolated_home: Path, tmp_path: Path) -> None:
    from daily_pilot.story import push

    vault = tmp_path / "vault"
    apply_answers({"paths.data_dir": str(tmp_path / "data")})
    res = publish_daily_record({"date": "2026-12-01", "summary": "开会。", "todos": [
        {"text": "把报表发给 [[李姐]]", "type": "我要做"}, {"text": "等 [[李姐]] 回报价", "type": "在等别人"},
        {"text": "整理会议纪要", "type": "交给AI"}],
        "story": {"title": "开会", "panels": [{"time": "09:30", "caption": "上午和李姐开会，定了交付范围。"}]}}, vault_dir=str(vault))
    assert res["ok"] and res["todos_added"] == 3 and res["todos_open"]["count"] == 1
    assert res["todos_counts"] == {"mine": 1, "maybe": 0, "waiting": 1, "ai": 1}
    daily = (vault / "wiki" / "daily" / "2026-12-01.md").read_text(encoding="utf-8")
    assert "- [ ] 等 [[李姐]] 回报价（在等别人）" in daily and "- [ ] 整理会议纪要（交给 AI）" in daily
    page = (vault / "story" / "comic" / "2026-12-01.html").read_text(encoding="utf-8")
    assert "把报表发给李姐" in page and "回报价" not in page and "会议纪要" not in page
    extra = push._extra(vault)
    assert extra["todos_open"] == 1 and [t["text"] for t in extra["todos"]] == ["把报表发给李姐"]


def test_publish_names_what_got_no_verdict(isolated_home: Path, tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    data = tmp_path / "data"
    apply_answers({"paths.data_dir": str(data)})
    assert publish_daily_record({"date": "2026-12-01", "summary": "开会。", "todos": ["把报表发给 [[李姐]]", "给妈妈订车票", "约小周吃饭"]},
                                vault_dir=str(vault))["ok"]
    ids = {t["text"]: t["id"] for t in followup.read_todos(vault)}
    (data / "bundles").mkdir(parents=True)
    shown = [{"id": ids["把报表发给 [[李姐]]"]}, {"id": ids["给妈妈订车票"]}]        # what the day's 前情提要 showed
    (data / "bundles" / "2026-12-02.json").write_text(json.dumps({"context": {"open_todos": shown}}), encoding="utf-8")
    res = publish_daily_record({"date": "2026-12-02", "summary": "杂事。", "todos_review": [
        {"id": ids["把报表发给 [[李姐]]"], "verdict": "open"}]}, vault_dir=str(vault))
    assert res["todos_unreviewed"] == [{"id": ids["给妈妈订车票"], "text": "给妈妈订车票"}]
    assert "todos_review_hint" in res and res["todos_closed"] == [] and res["todos_maybe"] == []


def test_record_todos_command_changes_and_lists(vault: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from daily_pilot.cli import main

    _write(vault, OLD_LIST)

    def run(*argv: str) -> dict:
        main(["record", "todos", *argv, "--json"])
        return json.loads(capsys.readouterr().out.split("\n\n")[0])

    out = run("--drop", "3000 块定金")
    assert out["changed"][0]["to"] == "dropped" and out["closed"] == ["把 3000 块定金转给 [[王总]]"]
    out = run("--wait", "报表发给")
    assert out["changed"][0]["to"] == "waiting" and out["open_count"] == 1 and out["counts"]["waiting"] == 1
    item = next(i for i in out["items"] if "报表" in i["text"])
    assert {"state", "due", "who", "note", "money_or_promise"} <= set(item) and item["who"] == "李姐"
    assert run("--open", "报表发给")["changed"][0]["to"] == "open"
    assert run("--done", "订车票")["closed"] == ["给 [[妈妈]] 订车票"]
    out = run("--undo", "订车票")
    assert out["changed"][0]["to"] == "open" and out["open_count"] == 2
    out = run("--add", "等 [[李姐]] 回报价", "--type", "在等别人", "--due", "2026-12-08")
    assert out["added"][0]["state"] == "waiting" and "📅 2026-12-08" in (vault / "wiki" / "todos.md").read_text(encoding="utf-8")
    out = run("--done", "[[李")
    assert out["ok"] is False and out["ambiguous"]
    out = run("--done", "没有这件事")
    assert out["not_found"] == ["没有这件事"]


def test_the_tick_applies_phone_taps_and_tells_the_phone(vault: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.record.collector import sync_todos
    from daily_pilot.story import push

    pushed: list[dict] = []
    monkeypatch.setattr(push, "push_todos", lambda root, allow_adb=True: pushed.append(followup.todos_json(root)) or {"ok": True})
    data = tmp_path / "data"
    _write(vault, "- [ ] [2026-12-01] 周五前把报表发给 [[李姐]] 🆔 aaaaaa\n")
    assert sync_todos(data, "absent")["applied"] == 0 and pushed == []        # nothing happened: nothing sent

    marks = data / "phone" / "todo" / "marks.jsonl"
    marks.parent.mkdir(parents=True)
    marks.write_text(json.dumps({"mark": "m-9", "id": "aaaaaa", "action": "done", "at": 1765000000000, "src": "me"}) + "\n不是一行 JSON\n",
                     encoding="utf-8")
    res = sync_todos(data, "pulled")
    assert res["applied"] == 1 and len(pushed) == 1 and pushed[0]["marks_applied"] == ["m-9"] and pushed[0]["counts"]["mine"] == 0
    # the phone still holds the tap (it has not seen it confirmed): it is sent again, and nothing changes twice
    res = sync_todos(data, "pulled")
    assert res["applied"] == 0 and len(pushed) == 2
    assert len(sync_todos(data, "failed")["changed"]) == 0 and len(pushed) == 2


def test_the_marks_file_comes_back_over_the_bridge(isolated_home: Path, tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from daily_pilot.phone import bridge

    body = {"value": b'{"mark":"m-1","id":"aaaaaa","action":"done","at":1}\n'}

    class Phone(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path.startswith("/file?path=todo%2Fmarks.jsonl") and body["value"] is not None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body["value"])))
                self.end_headers()
                self.wfile.write(body["value"])
            else:
                raw = b'{"ok": false, "error": "not found"}'
                self.send_response(404)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), Phone)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ep = {"host": "127.0.0.1", "port": srv.server_address[1], "token": "t" * 32}
        base = tmp_path / "phone"
        assert bridge._pull_todo_marks(ep, base) == "pulled"
        assert followup.read_marks(base / "todo" / "marks.jsonl")[0]["mark"] == "m-1"
        body["value"] = None                       # the phone cleared its taps: the copy here goes too
        assert bridge._pull_todo_marks(ep, base) == "absent" and not (base / "todo" / "marks.jsonl").exists()
        assert bridge._pull_todo_marks({**ep, "port": 1}, base) == "failed"
    finally:
        srv.shutdown()
        srv.server_close()


def test_push_sends_todos_json_with_the_comic_and_on_its_own(vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.config import upsert_device
    from daily_pilot.phone import bridge
    from daily_pilot.story import push

    _write(vault, "- [ ] [2026-12-01] 周五前把报表发给 [[李姐]] 🆔 aaaaaa\n")
    sent: dict[str, dict] = {}

    def fake_put(ep: dict, rel: str, path: Path, timeout: float = 40.0) -> bool:
        sent[rel] = json.loads(path.read_text(encoding="utf-8"))
        return True

    monkeypatch.setattr(push, "_bridge_put", fake_put)
    monkeypatch.setattr(bridge, "resolve_bridge", lambda **kw: {"ok": True, "host": "x", "port": 1, "token": "t"})
    assert push.push_todos(vault, allow_adb=False)["skipped"] is True        # never connected a phone: quiet
    upsert_device("phone", {"lan_ip": "127.0.0.1", "bridge_token": "t" * 32}, make_default=True)
    res = push.push_todos(vault, allow_adb=False)
    assert res["ok"] and sent["todos.json"]["items"][0]["id"] == "aaaaaa" and res["rev"] == sent["todos.json"]["rev"]
    assert load_state()["todos_push_pending"] is False

    seen: dict[str, list[str]] = {}

    def fake_bridge(files: dict, latest: str, title: str, notify: bool, taste: str = "", extra: dict | None = None) -> dict:
        seen["files"] = sorted(files)
        seen["todos"] = [t["text"] for t in (extra or {}).get("todos", [])]
        assert json.loads(files["todos.json"].read_text(encoding="utf-8"))["counts"]["mine"] == 1
        return {"ok": True, "transport": "companion_bridge"}

    monkeypatch.setattr(push, "_push_via_bridge", fake_bridge)
    monkeypatch.setattr(push, "plan_files", lambda root, full_days=60: {"2026-12-01.html": vault / "wiki" / "todos.md"})
    monkeypatch.setattr(push, "_latest", lambda root: ("2026-12-01", "开会"))
    assert push.push_story(vault, notify=False, allow_adb=False)["ok"]
    assert seen["files"] == ["2026-12-01.html", "todos.json"] and seen["todos"] == ["周五前把报表发给李姐"]


def test_the_bundle_brings_the_follow_up_on_each_todo(vault: Path, tmp_path: Path) -> None:
    from daily_pilot.record.packer import pack_day_bundle

    day = _today()
    earlier = _today(-2)
    _write(vault, f"- [ ] [{_today(-3)}] 周五前把报表发给 [[李姐]] 🆔 aaaaaa\n- [ ] [{_today(-3)}] 自己去跑步 🆔 bbbbbb\n")
    wx = tmp_path / "data" / "wechat"
    wx.mkdir(parents=True)
    (wx / f"{earlier}.json").write_text(json.dumps({"chats": [
        {"display_name": "李姐", "is_group": False, "messages": [
            {"time": f"{earlier} 14:02:00", "from_me": True, "sender": "我", "text": "报表发你了"},
            {"time": f"{earlier} 14:05:00", "from_me": False, "sender": "李姐", "text": "收到了，下午看"}]},
        {"display_name": "项目群", "is_group": True, "messages": [
            {"time": f"{earlier} 16:00:00", "from_me": False, "sender": "李姐", "text": "报表没问题"},
            {"time": f"{earlier} 16:01:00", "from_me": False, "sender": "老王", "text": "好的"}]}]}, ensure_ascii=False), encoding="utf-8")
    packed = pack_day_bundle(day)
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "## 待办的后续" in md and "### [aaaaaa] 周五前把报表发给 [[李姐]]" in md
    assert f"{earlier[5:]} 14:05 微信 李姐：收到了，下午看" in md and f"{earlier[5:]} 14:02 微信 我：报表发你了" in md
    assert "微信「项目群」 李姐：报表没问题" in md and "老王" not in md and "[bbbbbb]" not in md.split("## 待办的后续")[1]
    assert md.index("## 前情提要") < md.index("## 待办的后续") < md.index("## 数据覆盖度")
    bundle = json.loads(Path(packed["bundle_json"]).read_text(encoding="utf-8"))
    assert len(bundle["todo_followups"]["aaaaaa"]) == 3
    ctx_md = md.split("## 待办的后续")[0]
    assert "每一件" in ctx_md and "还要用户自己做的（2 件）" in ctx_md
