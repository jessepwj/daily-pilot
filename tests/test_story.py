"""Tests for the daily comic: template engine, story building, theme choice, rendering and export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from daily_pilot.cli import build_parser
from daily_pilot.config import apply_answers
from daily_pilot.record.publisher import publish_daily_record
from daily_pilot.record.vault import init_vault
from daily_pilot.story import mustache
from daily_pilot.story.model import build_story, clean_text, name_initial
from daily_pilot.story.packs import BUILTIN_PACKS_DIR, NEUTRAL_SCENES, load_pack
from daily_pilot.story.render import (
    choose_theme,
    dense_pairs,
    export_day_html,
    list_days,
    list_themes,
    nowrap_numbers_html,
    panel_sizes,
    phrases_html,
    publish_story,
    rebuild_all,
    story_dir,
    theme_for_day,
)

# Smallest valid WebP (1x1) so tests never depend on the real art files.
TINY_WEBP = bytes.fromhex(
    "524946461a000000574542505650384c0d0000002f0000001007001141880800"[:60]
) + b"\x00\x00"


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
def test_pack(isolated_home: Path) -> str:
    """A throwaway art pack in the user pack folder, selected through config."""
    keys = ["think", "walk", "computer", "coffee", "chat", "write", "meeting", "meal", "kid", "park", "family", "travel", "quiet", "cover", "goodnight", "highlight", "todo"]
    root = isolated_home / "story_packs" / "testpack"
    (root / "thumbs").mkdir(parents=True)
    scenes = []
    for k in keys:
        (root / f"{k}.webp").write_bytes(TINY_WEBP)
        (root / "thumbs" / f"{k}.webp").write_bytes(TINY_WEBP)
        scenes.append({
            "key": k, "label": k, "desc": k,
            "keywords": {"meeting": ["开会", "会议"], "meal": ["吃饭", "面"], "kid": ["孩子"], "park": ["公园"], "family": ["妈妈"], "travel": ["旅行"]}.get(k, []),
            "role": "meta" if k in ("cover", "goodnight") else "event",
        })
    (root / "thumbs" / "avatar.webp").write_bytes(TINY_WEBP)
    (root / "manifest.json").write_text(
        json.dumps({"id": "testpack", "name": "测试包", "protagonist": "小测", "version": 1, "image_ext": "webp", "scenes": scenes}, ensure_ascii=False),
        encoding="utf-8",
    )
    apply_answers({"story.pack": "testpack"})
    return "testpack"


DAY = {
    "date": "2026-12-04",
    "summary": "上午和李姐开会，中午和小周吃面，晚上带孩子去公园。",
    "timeline": [
        {"time": "09:30", "title": "和李姐开会", "detail": "确认周五只交第一版"},
        {"time": "12:20", "title": "和小周吃饭", "detail": "吃了牛肉面"},
        {"time": "19:30", "title": "公园散步", "detail": "带孩子去公园"},
    ],
    "todos": ["周五前把报表发给 [[李姐]]"],
    "decisions": ["周五只交第一版"],
    "people": [{"name": "李姐", "note": "确认第一版"}, {"name": "小周", "note": ""}],
}


# ---------------------------------------------------------------------------------------
def test_mustache_subset() -> None:
    tpl = "{{#items}}<li class=\"{{cls}}\">{{name}}{{#note}}:{{note}}{{/note}}</li>{{/items}}{{^items}}none{{/items}}|{{{raw}}}|{{a.b}}|{{missing}}{{! comment }}"
    out = mustache.render(tpl, {"items": [{"name": "<A>", "note": "x"}, {"name": "B", "note": ""}], "cls": "c", "raw": "<b>", "a": {"b": 7}})
    assert out == '<li class="c">&lt;A&gt;:x</li><li class="c">B</li>|<b>|7|'
    assert mustache.render("{{#items}}x{{/items}}{{^items}}none{{/items}}", {"items": []}) == "none"
    assert mustache.render("{{#flag}}{{title}}{{/flag}}", {"flag": True, "title": "t"}) == "t"
    assert mustache.render("{{#names}}[{{.}}]{{/names}}", {"names": ["a", "b"]}) == "[a][b]"
    assert mustache.render("{{#n}}另外还有 {{n}} 件{{/n}}{{^n}}没有了{{/n}}|{{n}}", {"n": 0}) == "没有了|0"   # zero is nothing to say, but still prints as a value
    assert mustache.render("{{#n}}另外还有 {{n}} 件{{/n}}", {"n": 2}) == "另外还有 2 件"
    with pytest.raises(mustache.TemplateError):
        mustache.render("{{#open}}never closed", {})
    with pytest.raises(mustache.TemplateError):
        mustache.render("{{/stray}}", {})


def test_clean_text_and_initials() -> None:
    assert clean_text("周五前把报表发给 [[李姐]]") == "周五前把报表发给李姐"
    assert clean_text("帮 [[小周]] 问一下") == "帮小周问一下"
    assert clean_text("给 [[people/Tom|Tom]] 回电话") == "给 Tom 回电话"
    assert clean_text("下周二下午 3 点") == "下周二下午 3 点"
    assert name_initial("小周") == "周"
    assert name_initial("李姐") == "李"
    assert name_initial("tom") == "T"


def test_build_story_from_story_block_and_fallbacks(isolated_home: Path, test_pack: str) -> None:
    pack = load_pack(test_pack)
    payload = dict(DAY)
    payload["story"] = {
        "title": "报表对上了",
        "mood": "踏实",
        "theme": "comic",
        "panels": [
            {"time": "09:30", "scene": "meeting", "caption": "你和李姐开会。", "say": "先交第一版。", "who": "李姐"},
            {"time": "12:20", "scene": "no_such_scene", "caption": "中午吃了碗面。"},
            {"caption": "没有任何线索的一格。"},
        ],
        "highlight": "终于对上了。",
    }
    story = build_story(payload, pack)
    assert story["title"] == "报表对上了" and story["mood"] == "踏实" and not story["auto_built"]
    assert [p["scene"] for p in story["panels"]] == ["meeting", "meal", "think"]  # explicit, keyword match, neutral fallback
    assert story["panels"][0]["say"] == "先交第一版。" and story["panels"][0]["who"] == "李姐"
    assert story["todos"] == ["周五前把报表发给李姐"]
    assert story["closing"].startswith("明天别忘了")
    assert [s["label"] for s in story["stats"]] == ["个片段", "位出场人物", "件事定下来", "件事要记得"]
    assert story["timeline"][0] == {"time": "09:30", "title": "和李姐开会", "detail": "确认周五只交第一版"}

    auto = build_story(DAY, pack)
    assert auto["auto_built"] and len(auto["panels"]) == 3
    assert [p["scene"] for p in auto["panels"]] == ["meeting", "meal", "kid"]
    assert auto["panels"][0]["caption"] == "确认周五只交第一版"
    assert auto["title"] == "上午和李姐开会"  # first whole clause of the summary, never a cut-off sentence

    quiet = build_story({"date": "2026-12-06"}, pack)
    assert quiet["quiet_day"] and len(quiet["panels"]) == 1 and quiet["panels"][0]["scene"] == "quiet"
    assert quiet["closing"] == "今天就画到这里，晚安。"


def test_panel_sizes_never_leave_a_lonely_half() -> None:
    assert panel_sizes(1) == ["wide"]
    assert panel_sizes(2) == ["wide", "wide"]
    assert panel_sizes(4) == ["wide", "half", "half", "wide"]
    for n in range(1, 13):
        sizes = panel_sizes(n)
        i = 0
        while i < n:
            if sizes[i] == "half":
                assert i + 1 < n and sizes[i + 1] == "half", (n, sizes)
                i += 2
            else:
                i += 1


def test_layout_hints_keep_text_readable() -> None:
    short = {"caption": "吃了碗面。"}
    long = {"caption": "下午出了状况：销售表和财务表差了 3200 元，怎么对都对不上，一查就是两个小时，最后发现是一笔退款记了两次。"}
    talky = {"caption": "中午老同学小周来附近办事，你俩吃了碗牛肉面。他说想换工作，托你问问公司还招不招人。", "say": "你们还招人吗？"}
    sizes = ["wide", "half", "half", "wide", "half", "half", "wide"]
    flags = dense_pairs([short, short, long, short, talky, short, long], sizes)
    # a pair is widened together, wide panels never are, and a calm pair stays side by side
    assert flags == [False, True, True, False, True, True, False]
    assert dense_pairs([short, short, short], ["wide", "half", "half"]) == [False, False, False]

    # a number never gets separated from its unit, and markup in the title stays escaped
    out = nowrap_numbers_html("差的那 3200 块，<b>找到了")
    assert '<span class="nb" style="white-space:nowrap">3200 块</span>' in out
    assert "&lt;b&gt;" in out and "<b>" not in out
    assert nowrap_numbers_html("没有数字") == "没有数字"

    # short clauses stay whole so a centred sentence breaks at its punctuation; long ones may wrap
    ph = phrases_html("明天第一件事：把第一版报表发给李姐。")
    assert ph.count('class="ph"') == 2 and "明天第一件事：</span>" in ph
    assert 'class="ph"' not in phrases_html("这是一句特别特别长完全没有任何标点符号所以只能让它自己换行的话")


def test_content_decides_the_look_when_nobody_chose(isolated_home: Path) -> None:
    ids = {t["id"] for t in list_themes()}

    def day(scenes: list[str], **extra: object) -> dict:
        return {"panels": [{"scene": sc, "caption": "x"} for sc in scenes], "decisions": [], "people": [], "mood": "", **extra}

    def pick(story: dict, audience: str = "simple") -> str:
        return choose_theme(story, audience)

    ordinary = day(["subway", "meeting", "meal", "stuck", "idea", "computer"])
    assert pick(ordinary) == "comic"
    assert pick(ordinary, "pro") == "tech"
    assert pick(day(["quiet"], quiet_day=True)) == "picturebook"
    assert pick(day(["overtime", "stuck", "computer", "meal"], mood="累，但扛下来了")) == "film"
    assert pick(day(["flight", "travel", "dinner_out", "walk"])) == "journal"
    cute = day(["kid", "pet", "family", "computer"])
    cute["panels"][0]["say"] = "爸爸你看！"
    cute["panels"][1]["say"] = "汪。"
    assert pick(cute) == "kawaii"
    assert pick(day(["morning", "coffee", "park", "cook", "meeting"])) == "picturebook"
    assert pick(day(["meeting"] * 10)) == "newspaper"
    assert pick(day(["computer", "write"])) == "minimal"
    # every rule names a look that actually ships
    assert {"comic", "tech", "picturebook", "film", "journal", "kawaii", "newspaper", "minimal"} <= ids


def test_album_summary_search_and_fallback(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story.render import render_album

    root = tmp_path / "reading"
    pack = load_pack(test_pack)
    page = render_album(root, pack)
    empty = page.read_text(encoding="utf-8")
    assert "从第一天开始" in empty and '<form role="search"' not in empty
    data = page.parent / "data"
    data.mkdir(exist_ok=True)
    for date, title in [("2026-09-30", "九月末"), ("2026-10-01", "<b>十月</b> & 第一天")]:
        record = {"date": date, "title": title, "highlight": "人和事 <原文>", "panels": [{"scene": "walk"}]}
        (data / f"{date}.json").write_text(json.dumps(record), encoding="utf-8")
    play = page.parent / "play"
    play.mkdir(exist_ok=True)
    (play / "2026-09-30.html").touch()
    album = render_album(root, pack).read_text(encoding="utf-8")
    assert 'class="read" href="2026-10-01.html"' in album and 'href="play/2026-09-30.html"' in album
    assert "放映 9月30日" in album and "已记录 2 天 · 2 格画面" in album
    assert 'role="search"' in album and album.count('class="month"') == 2
    assert "人和事 &lt;原文&gt;" in album and "<b>十月</b>" not in album
    assert "&lt;b&gt;十月&lt;/b&gt; &amp; 第一天" in album and "{{" not in album
    for alias in ("swiss", "aurora", "pop"):
        assert f'[data-skin="{alias}"]' in album
    (play / "2026-10-01.html").touch()
    newest = render_album(root, pack).read_text(encoding="utf-8")
    assert 'href="play/2026-10-01.html"' in newest and "放映 9月30日" not in newest


def test_publish_story_writes_every_theme_album_and_navigation(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    root = tmp_path / "vault"
    first = publish_story(root, {"date": "2026-12-03", "summary": "下雨，在家。", "timeline": [{"time": "10:00", "title": "在家", "detail": "下雨没出门"}]})
    res = publish_story(root, DAY)
    assert first["ok"] and res["ok"] and res["theme_mode"] == "auto"
    assert "theme_errors" not in first and "theme_errors" not in res  # no built-in look may fail quietly
    assert list_days(root) == ["2026-12-03", "2026-12-04"]

    sdir = story_dir(root)
    top = (sdir / "2026-12-04.html").read_text(encoding="utf-8")
    assert "确认周五只交第一版" in top and 'src="assets/testpack/meeting.webp"' in top
    assert 'href="2026-12-03.html"' in top  # previous day
    for theme in list_themes():
        page = (sdir / theme["id"] / "2026-12-04.html").read_text(encoding="utf-8")
        assert "确认周五只交第一版" in page, theme["id"]
        # a look that brings its own pictures (the sci-fi ones use the holographic pack) points at those
        assert f"../assets/{theme.get('pack') or 'testpack'}/" in page, theme["id"]
        assert "data-motion" in page, theme["id"]  # every page decides its motion level before painting
        assert "{{" not in page, theme["id"]
        # a look without a script of its own names the blocks that should fade in as they scroll into view
        assert ('data-sel="' in page) == bool(theme.get("reveal")), theme["id"]
    assert sum(1 for t in list_themes() if t.get("reveal")) == 5
    # the earlier day gained a "next" link when the new day was published
    assert 'href="2026-12-04.html"' in (sdir / "2026-12-03.html").read_text(encoding="utf-8")
    album = (sdir / "index.html").read_text(encoding="utf-8")
    assert 'href="2026-12-04.html"' in album and 'href="2026-12-03.html"' in album and "assets/testpack/thumbs/meeting.webp" in album
    assert (sdir / "assets" / "testpack" / "thumbs" / "avatar.webp").is_file()
    assert (sdir / "assets" / "holo" / "meeting.webp").is_file()  # the sci-fi looks' own pictures came along
    assert json.loads((sdir / "data" / "2026-12-04.json").read_text(encoding="utf-8"))["title"]


def test_taste_keeps_the_choice_inside_one_family(isolated_home: Path) -> None:
    by_id = {t["id"]: t for t in list_themes()}
    quiet = {"panels": [{"scene": "quiet", "caption": "在家待了一天。"}], "quiet_day": True}
    busy = {"panels": [{"scene": "meeting", "caption": "x", "say": "好"} for _ in range(8)], "people": [{"name": n} for n in "甲乙丙丁"]}
    plain = {"panels": [{"scene": "computer", "caption": "x"} for _ in range(4)], "people": [{"name": "甲"}]}
    tired = {"panels": [{"scene": "overtime", "caption": "x"} for _ in range(4)], "mood": "累"}
    for day in (quiet, busy, plain, tired):
        assert by_id[choose_theme(day, taste="scifi")].get("taste") == "scifi"
        assert by_id[choose_theme(day, taste="clean")].get("taste") != "scifi"
        assert by_id[choose_theme(day)].get("taste") != "scifi"  # nobody gets the dark looks unasked
    assert choose_theme(quiet, taste="scifi") == "starmap"
    assert choose_theme(busy, taste="scifi") == "neural"
    assert choose_theme(plain, taste="scifi") == "jarvis"
    assert choose_theme(tired, taste="scifi") == "aurora"
    assert choose_theme(plain, taste="clean") == "minimal"
    assert choose_theme(plain, audience="pro", taste="scifi") == "tech"  # the detailed view wins over taste
    # "cute" asked for by name stays cute even on a hard or a crowded day; with no taste chosen the calmer looks join in
    crowded = {"panels": [{"scene": "meeting", "caption": "x"} for _ in range(10)]}
    for day in (quiet, busy, plain, tired, crowded):
        assert by_id[choose_theme(day, taste="cute")].get("taste") == "cute"
    assert choose_theme(tired) == "film" and choose_theme(tired, taste="cute") == "picturebook"
    assert choose_theme(crowded) == "newspaper" and choose_theme(crowded, taste="cute") == "comic"
    # the mood line is read with its "不": feeling unwell dims the lights, "not tired" does not
    assert choose_theme({**plain, "mood": "身体不舒服"}) == "film" and choose_theme({**plain, "mood": "不累"}) != "film"

    apply_answers({"story.taste": "scifi"})
    assert theme_for_day({"panels": plain["panels"], "people": plain["people"], "theme": ""}) == "jarvis"
    assert theme_for_day({"panels": plain["panels"], "theme": "comic"}) == "comic"  # the organizer may still pick


def test_theme_choice_fixed_beats_organizer_beats_content(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    pack = load_pack(test_pack)
    ids = [t["id"] for t in list_themes()]
    story = build_story(DAY, pack)
    assert choose_theme(story) in ids and theme_for_day(story) in ids
    assert choose_theme(build_story({"date": "2026-12-06"}, pack)) in ids

    other = next((i for i in ids if i != "comic"), "comic")
    picked = build_story({**DAY, "story": {"theme": other, "panels": [{"caption": "一格"}]}}, pack)
    assert theme_for_day(picked) == other  # the organizer chose a look for that day

    apply_answers({"story.theme": "comic"})
    assert theme_for_day(picked) == "comic"  # the user fixed one: it always wins
    apply_answers({"story.theme": "auto"})
    assert theme_for_day(picked) == other

    root = tmp_path / "vault"
    publish_story(root, DAY)
    apply_answers({"story.theme": "comic"})
    assert rebuild_all(root)["theme"] == "comic"


def test_an_update_redraws_older_days_and_an_explicit_look_stays_with_its_day(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story import render
    from daily_pilot.story.render import ensure_current

    root = tmp_path / "vault"
    sdir = story_dir(root)
    ids = [t["id"] for t in list_themes()]
    a, b = [i for i in ids if i != theme_for_day(build_story(DAY, load_pack(test_pack)))][:2]

    def look(day: str) -> list[str]:  # which look the day's own page wears
        top = (sdir / f"{day}.html").read_text(encoding="utf-8").replace("../", "")[:2000]
        return [i for i in ids if (sdir / i / f"{day}.html").read_text(encoding="utf-8").replace("../", "")[:2000] == top]

    # the sample week gives every day its own look; drawing the next day must not repaint the one before
    publish_story(root, {**DAY, "date": "2026-12-02"}, theme_id=a)
    publish_story(root, {**DAY, "date": "2026-12-03"}, theme_id=b)
    publish_story(root, {**DAY, "date": "2026-12-04"})
    assert look("2026-12-02") == [a] and look("2026-12-03") == [b] and look("2026-12-04") not in ([a], [b])
    apply_answers({"story.theme": ids[-1]})  # a look the person fixed repaints their own days, not a day drawn on purpose
    rebuild_all(root)
    assert look("2026-12-02") == [a] and look("2026-12-03") == [b] and look("2026-12-04") == [ids[-1]]
    apply_answers({"story.theme": "auto"})

    # pages drawn by another version of the tool are redrawn once, so pages that came later reach the older days too
    assert ensure_current(root) is False
    stamp = sdir / render.RENDER_STAMP
    assert stamp.read_text(encoding="utf-8").strip() == render.__version__
    stamp.write_text("0.0.1\n", encoding="utf-8")
    (sdir / "play" / "2026-12-02.html").unlink()
    assert ensure_current(root) is True and ensure_current(root) is False
    assert (sdir / "play" / "2026-12-02.html").is_file() and look("2026-12-04") not in ([a], [b], [ids[-1]])
    # the daily publish does the same on its way (that is how most people get there after an update)
    stamp.unlink()
    (sdir / "play" / "2026-12-02.html").unlink()
    publish_story(root, {**DAY, "date": "2026-12-05"})
    assert (sdir / "play" / "2026-12-02.html").is_file() and stamp.is_file()


def test_too_many_moments_keep_the_morning_and_the_evening(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    pack = load_pack(test_pack)
    tl = [{"time": f"{7 + i * 16 // 20:02d}:{i * 3 % 60:02d}", "title": f"第{i + 1}件事", "detail": f"第{i + 1}件事的经过。"} for i in range(20)]
    story = build_story({**DAY, "timeline": tl}, pack)
    caps = [p["caption"] for p in story["panels"]]
    assert len(caps) == 12 and caps[0] == "第1件事的经过。" and caps[-1] == "第20件事的经过。" and story["panels_dropped"] == 8
    assert [p["n"] for p in story["panels"]] == list(range(1, 13))
    res = publish_story(tmp_path / "vault", {**DAY, "timeline": tl})
    assert res["panels"] == 12 and res["panels_dropped"] == 8 and "20 件事" in res["panels_note"]
    assert "panels_dropped" not in publish_story(tmp_path / "vault", DAY)


def test_broken_user_theme_never_blocks_the_comic(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    bad = isolated_home / "story_themes" / "broken"
    bad.mkdir(parents=True)
    (bad / "theme.json").write_text('{"id": "broken", "name": "坏的"}', encoding="utf-8")
    (bad / "page.html").write_text("{{#panels}}never closed", encoding="utf-8")
    root = tmp_path / "vault"
    res = publish_story(root, DAY)
    assert res["ok"] and "broken" in res["theme_errors"]
    assert (story_dir(root) / "2026-12-04.html").is_file()
    assert not (story_dir(root) / "broken" / "2026-12-04.html").exists()


def test_export_is_self_contained_without_navigation(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    root = tmp_path / "vault"
    publish_story(root, DAY)
    for theme in list_themes():
        page = export_day_html(root, "2026-12-04", theme_id=theme["id"])
        assert "data:image/webp;base64," in page or "data:image/png;base64," in page, theme["id"]   # the town's map is a png
        assert "assets/testpack" not in page, theme["id"]
        assert "index.html" not in page and "timeline/2026-12-04.html" not in page, theme["id"]
    with pytest.raises(FileNotFoundError):
        export_day_html(root, "2020-01-01")


def test_record_publish_draws_the_comic_and_cli_knows_story(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    vault_dir = tmp_path / "obsidian_vault"
    apply_answers({"paths.output_dir": str(vault_dir), "paths.data_dir": str(tmp_path / "data")})
    init_vault(vault_dir)
    res = publish_daily_record(DAY)
    assert res["ok"] and Path(res["story_html"]).is_file() and Path(res["story_album_html"]).is_file()
    assert res["story"]["panels"] == 3
    # old links keep working: the plain page forwards to the full-detail look, its index to the album
    day_page = (vault_dir / "timeline" / f"{DAY['date']}.html").read_text(encoding="utf-8")
    assert f"../story/tech/{DAY['date']}.html" in day_page and "http-equiv" in day_page
    assert "../story/index.html" in (vault_dir / "timeline" / "index.html").read_text(encoding="utf-8")
    # ordinary looks offer "the detailed record" (the pro look); the pro look itself does not
    assert f"tech/{DAY['date']}.html" in (vault_dir / "story" / "comic" / f"{DAY['date']}.html").read_text(encoding="utf-8")
    assert "详细记录" not in (vault_dir / "story" / "tech" / f"{DAY['date']}.html").read_text(encoding="utf-8")

    apply_answers({"story.enabled": False})
    res2 = publish_daily_record({**DAY, "date": "2026-12-05"})
    assert res2["ok"] and res2["story_html"] == ""
    # without the comic the plain page is still a real page, not a forward
    assert "今日概览" in (vault_dir / "timeline" / "2026-12-05.html").read_text(encoding="utf-8")

    parser = build_parser()
    for argv in (["story"], ["story", "scenes"], ["story", "themes"], ["story", "theme", "auto"], ["story", "open", "--album"],
                 ["story", "export", "--format", "html"], ["story", "demo", "--open"], ["story", "rebuild"]):
        assert parser.parse_args(argv).cmd == "story"


def test_push_plan_sends_pages_pictures_and_only_recent_looks(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story import push

    root = tmp_path / "vault"
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        publish_story(root, {"date": day, "summary": "x", "story": {"title": f"第 {day[-1]} 天", "panels": [{"time": "09:00", "caption": "上午开了个会，把事情定了。"}]}})

    plan = push.plan_files(root, full_days=2)
    assert "index.html" in plan and "2026-12-01.html" in plan and "2026-12-03.html" in plan
    assert "comic/2026-12-03.html" in plan and "comic/2026-12-02.html" in plan
    assert "comic/2026-12-01.html" not in plan  # older days keep only their main page on the phone
    assert any(k.startswith(f"assets/{test_pack}/") and k.endswith(".webp") for k in plan)
    assert not any(k.startswith(("data/", "share/")) for k in plan)  # the organized data never leaves the computer
    assert push._latest(root) == ("2026-12-03", "第 3 天")

    page = plan["2026-12-03.html"]
    size, mtime_ms = page.stat().st_size, int(page.stat().st_mtime * 1000)
    assert push._changed(page, None)
    assert push._changed(page, {"size": size + 1, "mtime": mtime_ms + 5000})
    assert push._changed(page, {"size": size, "mtime": mtime_ms - 5000})  # redrawn after the phone got it
    assert not push._changed(page, {"size": size, "mtime": mtime_ms + 5000})

    # No phone was ever connected: publishing stays quiet and nothing is left pending.
    res = push.push_after_publish(root)
    assert res.get("skipped") is True


def test_followup_closes_promises_and_carries_the_rest(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.record import followup

    vault = tmp_path / "vault"
    apply_answers({"paths.data_dir": str(tmp_path / "data")})
    init_vault(vault, save_to_config=False)
    day1 = {"date": "2026-12-01", "summary": "和李姐开会。", "todos": ["周五前把第一版报表发给 [[李姐]]", "给妈妈订车票"],
            "story": {"title": "定了交付范围", "panels": [{"time": "09:30", "caption": "上午和李姐开会，定了周五只交第一版。"}], "closing": "明天先做报表。"}}
    assert publish_daily_record(day1, vault_dir=str(vault))["ok"]
    assert followup.add_pref(vault, "多写孩子的事，工作细节少写")["ok"]

    ctx = followup.context(vault, "2026-12-04")
    assert [t["text"] for t in ctx["open_todos"]] == ["周五前把第一版报表发给 [[李姐]]", "给妈妈订车票"]
    assert ctx["open_todos"][0]["age_days"] == 3 and ctx["recent_days"][0]["title"] == "定了交付范围"
    md = "\n".join(followup.context_md(ctx))
    assert "前情提要" in md and "多写孩子的事" in md and ctx["open_todos"][0]["id"] in md and "已经 3 天" in md
    assert "todos_review" in md and "每一件" in md

    report_id, mom_id = ctx["open_todos"][0]["id"], ctx["open_todos"][1]["id"]
    # the older field: "done" without a quote from the material only puts it in front of the person
    day4 = {"date": "2026-12-04", "summary": "报表发出去了。", "todos": ["下周二下午 3 点见王总"], "todos_done": [report_id],
            "story": {"title": "报表发了", "panels": [{"time": "10:00", "caption": "上午把第一版报表发给了李姐，她回了个好。"}]}}
    res = publish_daily_record(day4, vault_dir=str(vault))
    assert res["todos_closed"] == [] and [m["id"] for m in res["todos_maybe"]] == [report_id]
    assert res["todos_unreviewed"] == [{"id": mom_id, "text": "给妈妈订车票"}] and "todos_review_hint" in res
    assert followup.read_todos(vault)[0]["state"] == "maybe"

    # a verdict with the sentence that shows it: found in the day's material, so it is ticked off
    bundles = tmp_path / "data" / "bundles"
    bundles.mkdir(parents=True, exist_ok=True)
    (bundles / "2026-12-04.md").write_text(
        "# 2026-12-04 个人记录素材包\n\n## 前情提要（写今天之前先看）\n- 周五前把第一版报表发给李姐\n\n"
        "## 微信聊天摘录\n### 李姐（私聊，2 条）\n- [10:02] 我：第一版报表发你了\n- [10:05] 李姐：收到了，挺好\n", encoding="utf-8")
    day4 = {**day4, "todos_done": [], "todos_review": [
        {"id": report_id, "verdict": "done", "note": "李姐回了收到", "quote": "李姐：收到了，挺好", "source": "微信 李姐 12-04 10:05"},
        {"id": mom_id, "verdict": "open"}]}
    res = publish_daily_record(day4, vault_dir=str(vault))
    assert [(c["text"], c["how"]) for c in res["todos_closed"]] == [("周五前把第一版报表发给 [[李姐]]", "ai")]
    assert "收到了" in res["todos_closed"][0]["why"] and res["todos_unreviewed"] == [] and res["todos_added"] == 0
    assert res["todos_open"]["count"] == 2 and res["todos_open"]["oldest"]["text"] == "给妈妈订车票"
    todos_md = (vault / "wiki" / "todos.md").read_text(encoding="utf-8")
    report_line = next(ln for ln in todos_md.splitlines() if "第一版报表" in ln)
    assert report_line.startswith("- [x] [2026-12-01] 周五前把第一版报表发给 [[李姐]] ") and f"🆔 {report_id}" in report_line
    assert report_line.endswith("✅ 2026-12-04")
    assert "- [ ] [2026-12-01] 给妈妈订车票" in todos_md
    assert "→ 办完了 | ai |" in (vault / "wiki" / "todos-log.md").read_text(encoding="utf-8")

    page = (vault / "story" / "comic" / "2026-12-04.html").read_text(encoding="utf-8")
    assert "今天做完了" in page and "周五前把第一版报表发给李姐" in page       # ticked off, shown as done
    assert "给妈妈订车票（12月1日记的，还没做）" in page                        # the older promise is still on the list
    assert "下周二下午 3 点见王总" in page

    # the user says something is done: a few words of it are enough
    assert [c["text"] for c in followup.close_todos(vault, ["订车票"], "2026-12-05")] == ["给妈妈订车票"]
    assert [t["text"] for t in followup.open_todos(vault, "2026-12-05")] == ["下周二下午 3 点见王总"]

    # the same promise in slightly different words is not written down twice; a different person or day is a new one
    day5 = {"date": "2026-12-05", "summary": "约了王总。", "todos": ["下周二下午3点去见王总", "下周三下午 3 点见李总"],
            "story": {"title": "约好了", "panels": [{"time": "11:00", "caption": "上午和王总把见面的时间又确认了一遍。"}]}}
    res = publish_daily_record(day5, vault_dir=str(vault))
    assert res["todos_added"] == 1 and res["todos_already_listed"] == ["下周二下午3点去见王总"]
    assert [t["text"] for t in followup.open_todos(vault, "2026-12-05")] == ["下周二下午 3 点见王总", "下周三下午 3 点见李总"]
    page = (vault / "story" / "comic" / "2026-12-05.html").read_text(encoding="utf-8")
    assert "还没做" not in page                                               # not shown once as new and once as carried over
    assert followup.same_todo("帮小周问一下公司还招不招人", "帮 [[小周]] 问一下我们公司还招不招人")
    assert not followup.same_todo("周五前把合同发给王总", "周六前把合同发给王总")
    assert followup.display_text("帮 [[小周]] 问一下 [[人物/王总|王总]]") == "帮小周问一下王总"


def test_the_page_height_is_read_from_a_strip_of_cells_in_a_picture(tmp_path: Path) -> None:
    """A long picture needs the page's height. The page draws it along its top edge as black and white cells and we
    read the cells from a screenshot: reading what the browser prints never came back on Windows."""
    import struct
    import zlib

    from daily_pilot.story.commands import read_page_height

    def strip(height: int, start: tuple[int, int] = (1, 0), cell: int = 20) -> list[bytes]:
        bits = list(start) + [(height >> (15 - i)) & 1 for i in range(16)] + [1, 0]
        row = b"".join((b"\x00\x00\x00\xff" if on else b"\xff\xff\xff\xff") * cell for on in bits)
        row += b"\xfb\xf3\xe4\xff" * (500 - 20 * cell)   # the page's own paper to the right of the strip
        return [row] * 24 + [b"\x80\x90\xa0\xff" * 500] * 6   # the strip, then some page underneath

    def png(rows: list[bytes], kind: int) -> bytes:
        bpp, prev, raw = 4, bytes(len(rows[0])), b""
        for row in rows:
            line = bytearray(len(row))
            for i, value in enumerate(row):
                left = row[i - bpp] if i >= bpp else 0
                up, corner = prev[i], (prev[i - bpp] if i >= bpp else 0)
                if kind == 0:
                    guess = 0
                elif kind == 1:
                    guess = left
                elif kind == 2:
                    guess = up
                elif kind == 3:
                    guess = (left + up) >> 1
                else:
                    p = left + up - corner
                    pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                    guess = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                line[i] = (value - guess) & 255
            raw += bytes([kind]) + bytes(line)
            prev = row

        def chunk(name: bytes, body: bytes) -> bytes:
            return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))

        head = struct.pack(">IIBBBBB", len(rows[0]) // bpp, len(rows), 8, 6, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")

    shot = tmp_path / "probe.png"
    for kind in range(5):   # every way a PNG may store a line
        for height in (4881, 900, 65535, 1):
            shot.write_bytes(png(strip(height), kind))
            assert read_page_height(shot) == height, (kind, height)
    shot.write_bytes(png(strip(3210, cell=19), 4))   # Windows lays the page out narrower than the picture: 19-pixel cells in 500
    assert read_page_height(shot) == 3210
    shot.write_bytes(png(strip(4881, start=(0, 0)), 0))   # a page that drew no strip: say so, do not guess
    assert read_page_height(shot) is None
    shot.write_bytes(b"not a picture")
    assert read_page_height(shot) is None
    assert read_page_height(tmp_path / "missing.png") is None


def _plain_png(rows: list[bytes]) -> bytes:
    """An RGBA PNG whose lines are stored as they are."""
    import struct
    import zlib

    def chunk(name: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))

    head = struct.pack(">IIBBBBB", len(rows[0]) // 4, len(rows), 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + r for r in rows))) + chunk(b"IEND", b"")


def test_a_long_picture_is_measured_then_taken_and_says_when_something_was_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`export_png` with a stand-in for the browser: what it asks for, in which order, and what it reports."""
    import os
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname

    from daily_pilot.story import commands

    page = tmp_path / "day.html"
    page.write_text('<!DOCTYPE html><html><HEAD lang="zh"><meta charset="utf-8"><style>body{min-height:100vh}.map{height:min(64vh,560px)}'
                    '.cover{height:100VH}</style></HEAD><body><p style="margin-top:-5vh">一天</p></body></html>', encoding="utf-8")
    out = tmp_path / "share" / "long.png"
    strip_bits = [1, 0] + [(3000 >> (15 - i)) & 1 for i in range(16)] + [1, 0]   # 3000 CSS pixels, drawn at 2x: 40-pixel cells
    strip = _plain_png([b"".join((b"\x00\x00\x00\xff" if on else b"\xff\xff\xff\xff") * 40 for on in strip_bits) + b"\xfb\xf3\xe4\xff" * 200] * 48)
    blank = _plain_png([b"\xff\xff\xff\xff" * 1000] * 48)
    picture = _plain_png([os.urandom(4000) for _ in range(8)])   # noise does not shrink: comfortably over the 10 KB floor
    calls: list[dict] = []

    def browser(behaviour: str):
        def run(cmd: list[str], ready, timeout: float, stdout=None) -> bool:
            shot = Path(next(a.split("=", 1)[1] for a in cmd if a.startswith("--screenshot=")))
            source = Path(url2pathname(unquote(urlparse(cmd[-1]).path))).read_text(encoding="utf-8")
            calls.append({"cmd": cmd, "probe": "requestAnimationFrame(draw)" in source, "page": source,
                          "profile": next(a for a in cmd if a.startswith("--user-data-dir=")), "timeout": timeout})
            if behaviour == "never" or (behaviour == "no desktop" and "--no-sandbox" not in cmd):
                return False
            shot.write_bytes((blank if behaviour == "no strip" else strip) if calls[-1]["probe"] else picture)
            return True
        return run

    def export(behaviour: str, **kw: object) -> dict:
        calls.clear()
        monkeypatch.setattr(commands, "_run_browser", browser(behaviour))
        return commands.export_png(page, out, **kw)

    monkeypatch.setattr(commands, "find_browser", lambda: "/stand-in/browser")
    res = export("fine")
    assert res == {"ok": True, "png": str(out), "width_px": 1000, "height_px": (3000 + 8) * 2}
    probe, final = calls
    assert probe["probe"] and not final["probe"] and probe["profile"] != final["profile"]
    assert "--window-size=500,400" in probe["cmd"] and "--force-device-scale-factor=2.0" in probe["cmd"]   # a short window, the final zoom
    assert "--window-size=500,3008" in final["cmd"] and "--no-sandbox" not in probe["cmd"] + final["cmd"]
    for shown in (probe["page"], final["page"]):   # both are the same prepared copy
        assert '<HEAD lang="zh"><base href="' in shown and shown.startswith("<!DOCTYPE html>") and "scrollbar-width:none" in shown
        assert "body{min-height:0}" in shown and ".map{height:min(calc(64 * 9px),560px)}" in shown and ".cover{height:calc(100 * 9px)}" in shown
        assert 'style="margin-top:calc(-5 * 9px)"' in shown

    res = export("no desktop")   # nothing comes back until the sandbox is off: one more try, and the result says so
    assert res["ok"] and res["sandbox"] is False and res["height_px"] == 6016
    assert [("--no-sandbox" in c["cmd"], c["probe"]) for c in calls] == [(False, True), (True, True), (True, False)]
    assert len({c["profile"] for c in calls}) == 3

    res = export("no strip")   # a picture came, the height could not be read from it: a fixed height, and that is said
    assert res["ok"] and res["measured"] is False and res["height_px"] == 12000 and "sandbox" not in res

    res = export("never")
    assert res["ok"] is False and res["code"] == "ERR_SCREENSHOT" and len(calls) == 3

    res = export("fine", width=360, scale=3.0, height=640)   # one frame (the poster): no measuring, the frame is the screen
    assert res["height_px"] == 1920 and len(calls) == 1 and "--window-size=360,640" in calls[0]["cmd"]
    assert "body{min-height:calc(100 * 6.4px)}" in calls[0]["page"] and ".cover{height:calc(100 * 6.4px)}" in calls[0]["page"]

    monkeypatch.setattr(commands, "find_browser", lambda: None)
    assert commands.export_png(page, out)["code"] == "ERR_NO_BROWSER"

    # sizes tied to the window's height are fixed in CSS only: not in a script, not inside a url(...), not in a name
    text = '<style>.a{background:url(data:image/png;base64,AA/12vh/9vh+BB);--gap-5vh:1px;width:50vw;min-height:calc(100dvh - 2px)}</style><script>var s="64vh"</script>'
    fixed = commands.fixed_screen(text, 900, whole_page=True)
    assert fixed == text.replace("min-height:calc(100dvh - 2px)", "min-height:0")


def test_weekly_lookback_is_drawn_from_the_days(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story import push, week
    from daily_pilot.story.render import latest_week, use_taste

    assert week.week_key("2026-11-30") == "2026-W49" and week.week_key("2026-12-06") == "2026-W49"
    assert week.range_cn(week.week_monday("2026-W49")) == "11月30日 – 12月6日"
    assert week.range_cn(week.week_monday("2026-W50")) == "12月7日 – 13日"

    vault = tmp_path / "vault"
    init_vault(vault, save_to_config=False)

    def day(date: str, title: str, **more: object) -> dict:
        return {"date": date, "summary": "开会。", **more,
                "story": {"title": title, "mood": "踏实", "highlight": f"{title}那天最亮的一刻。",
                          "panels": [{"time": "09:30", "caption": "上午和李姐开会，把交付范围定了下来。"},
                                     {"time": "21:10", "caption": "晚上回到家，把明天要带的东西放进了包里。"}]}}

    assert publish_daily_record(day("2026-11-30", "周一的会", todos=["给妈妈订车票"], decisions=["周五只交第一版"],
                                    people=[{"name": "李姐", "note": "确认范围"}]), vault_dir=str(vault))["ok"]
    assert not (vault / "story" / "week").exists() or not list((vault / "story" / "week").glob("*.html"))   # one day is not a week yet
    res = publish_daily_record(day("2026-12-02", "周三的事", people=[{"name": "李姐", "note": "又聊了一次"}]), vault_dir=str(vault))
    assert Path(res["story"]["week_html"]).parts[-2:] == ("week", "2026-W49.html") and res["story"]["week_complete"] is False
    assert publish_daily_record(day("2026-12-08", "下周二"), vault_dir=str(vault))["ok"]

    page = (vault / "story" / "week" / "2026-W49.html").read_text(encoding="utf-8")
    assert not (vault / "story" / "week" / "2026-W50.html").exists()
    assert "11月30日 – 12月6日" in page and 'data-skin="paper"' in page and "data-motion" in page
    assert 'href="../2026-11-30.html"' in page and 'href="../2026-12-02.html"' in page and "这天没有记" in page
    assert "周一的会那天最亮的一刻。" in page and "周五只交第一版" in page
    assert "李姐" in page and "2 天都有来往" in page
    assert "最早开始" in page and "周一 09:30" in page
    assert "还没做完 1 件" in page and "给妈妈订车票" in page          # the newest week carries the live list
    assert "{{" not in page

    album = (vault / "story" / "index.html").read_text(encoding="utf-8")
    assert "每周回顾" in album and 'href="week/2026-W49.html"' in album and 'data-skin="paper"' in album
    assert "week/2026-W49.html" in push.plan_files(vault)
    gallery = (vault / "story" / "gallery.html").read_text(encoding="utf-8")          # every look of the newest day, side by side
    assert 'href="gallery.html"' in album and "gallery.html" in push.plan_files(vault)
    assert 'src="comic/2026-12-08.html"' in gallery and "同一天" in gallery and "{{" not in gallery
    assert push._extra(vault)["week"] == {"href": "week/2026-W49.html", "range": "11月30日 – 12月6日", "days": 2, "complete": False, "tag": "刚刚开始记的一周"}  # the very first week

    # a finished week: its Sunday is the newest day drawn
    assert publish_daily_record(day("2026-12-13", "周日"), vault_dir=str(vault))["ok"]
    assert latest_week(vault) == {"href": "week/2026-W50.html", "range": "12月7日 – 13日", "days": 2, "complete": True, "tag": "只记了两天的一周"}
    older = (vault / "story" / "week" / "2026-W49.html").read_text(encoding="utf-8")
    assert "还没做完" not in older and 'href="2026-W50.html"' in older       # the list moved on to the new week

    # the family of looks carries over to the album and the weekly page
    with use_taste("scifi"):
        assert rebuild_all(vault)["weeks"] == 2
    assert 'data-skin="holo"' in (vault / "story" / "week" / "2026-W50.html").read_text(encoding="utf-8")
    assert 'data-skin="holo"' in (vault / "story" / "index.html").read_text(encoding="utf-8")


def test_cable_push_makes_the_folders_first(isolated_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Android 11+ refuses a folder that `adb push` creates inside the app's data ("secure_mkdirs failed"), which
    stopped the whole push on a phone whose app had not received a comic yet: the folders are made with the shell first."""
    from daily_pilot.phone import adb as adb_mod
    from daily_pilot.story import push

    calls: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = stderr = ""

    monkeypatch.setattr(adb_mod, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": "X1"})
    monkeypatch.setattr(adb_mod, "run_adb", lambda args, serial=None, timeout=0: calls.append(list(args)) or Done())
    files: dict[str, Path] = {}
    for rel in ("2026-12-05.html", "month/2026-12.html", "assets/xiaohang/thumbs/desk.webp"):
        src = tmp_path / rel.replace("/", "_")
        src.write_text("x", encoding="utf-8")
        files[rel] = src
    res = push._push_via_adb(files, "2026-12-05", "标题")
    assert res["ok"] and res["transport"] == "adb" and res["sent"] == 3
    assert [c[1] if c[0] == "shell" else c[0] for c in calls] == ["ls", "mkdir", "push"]
    root = "/sdcard/Android/data/app.dailypilot.companion/files"
    assert calls[1][2] == "-p" and calls[1][3:] == [f"{root}/story", f"{root}/story/assets/xiaohang/thumbs", f"{root}/story/month"]


def test_the_phone_is_reached_directly_not_through_a_proxy(isolated_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a system proxy on (or `http_proxy` exported), urllib hands even the phone's own address to the proxy,
    which answers 502: every request to the app's bridge goes straight to the phone instead."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from daily_pilot.phone import bridge
    from daily_pilot.story import push

    seen: list[str] = []

    class Phone(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            seen.append(f"{self.command} {self.path.split('?')[0]} {self.headers.get('X-DailyPilot-Token')}")
            if self.command == "POST":
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _answer

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Phone)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
            monkeypatch.setenv(name, "http://127.0.0.1:9")      # nothing listens there: a proxied request fails
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        assert bridge._http_json("127.0.0.1", port, "t" * 32, "/ping", timeout=5.0) == {"ok": True}
        page = tmp_path / "2026-12-05.html"
        page.write_text("x", encoding="utf-8")
        assert push._bridge_put({"host": "127.0.0.1", "port": port, "token": "t" * 32}, "2026-12-05.html", page, timeout=5.0)
        assert seen == [f"GET /ping {'t' * 32}", f"POST /story/put {'t' * 32}"]
    finally:
        server.shutdown()
        server.server_close()


def test_with_two_devices_connected_the_registered_phone_is_used(isolated_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A phone and an emulator (or two phones) on the same computer: the comic goes to the phone this computer
    was set up with, not to whichever happens to sort first."""
    from daily_pilot.config import save_devices
    from daily_pilot.phone import adb as adb_mod

    monkeypatch.setattr(adb_mod, "find_adb", lambda: "adb")
    monkeypatch.setattr(adb_mod, "cleanup_offline_zombies", lambda: None)
    both = [{"serial": "emulator-5554", "state": "device", "transport": "usb"},
            {"serial": "100.64.0.7:5555", "state": "device", "transport": "tailscale"}]
    monkeypatch.setattr(adb_mod, "list_connected_devices", lambda: [dict(d) for d in both])
    assert adb_mod.resolve_target_serial(None)["serial"] == "emulator-5554"          # nothing registered: as before, USB first
    save_devices({"default": "mine", "devices": {"mine": {"serial": "", "usb_serial": "", "lan_ip": "192.168.1.8", "tailscale_ip": "100.64.0.7"}}})
    assert adb_mod.resolve_target_serial(None)["serial"] == "100.64.0.7:5555"
    monkeypatch.setattr(adb_mod, "list_connected_devices", lambda: [dict(both[0])])
    assert adb_mod.resolve_target_serial(None)["serial"] == "emulator-5554"          # the registered phone is away: the one that is there
    assert adb_mod.resolve_target_serial("emulator-5554")["serial"] == "emulator-5554"   # naming one still wins


def test_monthly_lookback_and_people_page_are_drawn_from_the_days(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story import month, people, push
    from daily_pilot.story.render import latest_month, load_day, use_taste

    assert month.month_key("2025-03-09") == "2025-03" and month.month_key("x") == ""
    assert month.longest_run(["2025-03-01", "2025-03-02", "2025-03-04", "2025-03-05", "2025-03-06"]) == 3
    # a long month is shown from its first week to its last, not only its first days
    assert month.spread(list(range(20)), 6) == [0, 4, 8, 11, 15, 19] and month.spread([1, 2], 6) == [1, 2] and month.spread([1, 2, 3], 1) == [3]
    # the month's one line: the same gentle rules as the week's
    assert month.month_tag(["开心"] * 3, 3, 9, 2, 0, 0, first=True) == "刚刚开始记的一个月"
    assert month.month_tag(["累", "累", "", "", "开心", "开心"], 6, 20, 3, 0, 0) == "先苦后甜的一个月"
    assert month.month_tag(["哭", "哭", "哭", "累"] + [""] * 18 + ["开心"] * 6, 28, 90, 3, 0, 0) == "不太容易的一个月"   # that much grief is not "sweet in the end"
    assert month.month_tag(["住院", "", "开心", "开心", "开心", "开心"], 6, 20, 3, 20, 20) == "有起有落的一个月"   # a heavy day: never a boast
    assert month.month_tag([""] * 31, 31, 100, 3, 0, 0, days_in_month=31, over=True) == "一天都没落下的一个月"
    assert month.month_tag(["开心"] * 6, 6, 20, 3, 0, 0) == "心情不错的一个月"
    assert month.month_tag([""] * 6, 6, 20, 3, 0, 0) == "平平稳稳的一个月"

    vault = tmp_path / "vault"
    init_vault(vault, save_to_config=False)

    def day(date: str, title: str, mood: str = "踏实", **more: object) -> dict:
        return {"date": date, "summary": "开会。", **more,
                "story": {"title": title, "mood": mood, "highlight": f"{title}那天最亮的一刻。",
                          "panels": [{"time": "09:30", "caption": "上午和李姐开会，把交付范围定了下来。"},
                                     {"time": "21:10", "caption": "晚上回到家，把明天要带的东西放进了包里。"}]}}

    assert publish_daily_record(day("2025-03-03", "周一的会", todos=["把合同发给李姐"], decisions=["周五只交第一版"],
                                    people=[{"name": "李姐", "note": "确认范围"}, {"name": "我"}]), vault_dir=str(vault))["ok"]
    res = publish_daily_record(day("2025-03-04", "周二的事", people=[{"name": "李姐"}, "老王"]), vault_dir=str(vault))
    assert "month_html" not in res["story"]                                    # two days are not a month yet
    assert Path(res["story"]["people_html"]).name == "people.html"
    res = publish_daily_record(day("2025-03-05", "周三的事", mood="累"), vault_dir=str(vault))
    assert Path(res["story"]["month_html"]).parts[-2:] == ("month", "2025-03.html")
    assert publish_daily_record(day("2025-04-01", "四月的第一天"), vault_dir=str(vault))["ok"]

    page = (vault / "story" / "month" / "2025-03.html").read_text(encoding="utf-8")
    assert not (vault / "story" / "month" / "2025-04.html").exists()            # one day in April
    assert "2025 年 3 月" in page and 'data-skin="paper"' in page and "data-motion" in page and "{{" not in page
    assert page.count('class="c is-on') == 3 and page.count('class="c is-blank"') == 5 + 6   # March 2025 begins on a Saturday
    assert 'class="c is-on m-bright" href="../2025-03-03.html"' in page and 'class="c is-on m-hard" href="../2025-03-05.html"' in page
    assert "连着记得最久" in page and "3 天没断" in page and "刚刚开始记的一个月" in page and "连起来看" in page
    assert "周一的会那天最亮的一刻。" in page and "周五只交第一版" in page and "李姐" in page and "2 天都有来往" in page
    assert 'href="../people.html"' in page and 'href="../week/2025-W10.html"' in page
    assert "还没做完 1 件" in page and "把合同发给李姐" in page and "另外还有" not in page

    ppl = (vault / "story" / "people.html").read_text(encoding="utf-8")
    assert "这些日子里的人" in ppl and "李姐" in ppl and "老王" in ppl and ">我<" not in ppl and "{{" not in ppl   # the user is not one of the people
    assert "2 天有来往" in ppl and 'href="2025-03-04.html"' in ppl and "把合同发给李姐" in ppl   # the promise that names her sits on her card

    album = (vault / "story" / "index.html").read_text(encoding="utf-8")
    assert 'href="people.html"' in album and "2 位" in album and 'href="month/2025-03.html"' in album and "month/2025-04.html" not in album
    plan = push.plan_files(vault)
    assert "people.html" in plan and "month/2025-03.html" in plan
    assert latest_month(vault)["href"] == "month/2025-03.html" and latest_month(vault)["days"] == 3
    args = build_parser().parse_args(["story", "open", "--month"])
    assert args.month is True and build_parser().parse_args(["story", "open", "--people"]).people is True

    # who is where on the people page depends on the day it is looked at
    stories = {d: load_day(vault, d) for d in ("2025-03-03", "2025-03-04", "2025-03-05", "2025-04-01")}
    pack = load_pack(test_pack)
    ctx = people.build_people_context(stories, pack, pack, today="2025-03-06", open_todos=[{"text": "把合同发给李姐", "age_days": 3}])
    assert [g["label"] for g in ctx["groups"]] == ["这几天"] and [p["name"] for p in ctx["groups"][0]["people"]] == ["李姐", "老王"]
    card = ctx["groups"][0]["people"][0]
    assert card["count_text"] == "2 天有来往" and card["last_text"] == "最近 3月4日 周二（前天）" and card["open"][0]["old"] is True
    assert card["moments"][0] == {"when": "3月4日", "text": "上午和李姐开会，把交付范围定了下来。", "href": "2025-03-04.html"}   # nothing noted: the moment she is in
    assert card["moments"][1]["text"] == "确认范围" and ctx["has_once"] is False
    ctx = people.build_people_context(stories, pack, pack, today="2025-05-20")
    assert [g["label"] for g in ctx["groups"]] == ["好久不见"] and ctx["once"][0]["name"] == "老王" and ctx["once_label"] == "只出现过一次的"
    assert people.color_of("李姐") == card["color"]                             # one colour per person, wherever they show up
    # a name inside a longer one is somebody else
    assert people.mentions("王总", "下周二见王总") and not people.mentions("王总", "给王总监发修改稿") and people.mentions("王总", "给王总监发稿，再约王总吃饭")
    assert not people.mentions("李明", "把资料发给李明亮", ["李明", "李明亮"]) and not people.mentions("小周", "小周末一起去爬山")
    assert people.mentions("小周", "和小周一起去爬山") and not people.mentions("我", "我要去")
    assert all(people.mentions("王总", s) for s in ("王总经常加班", "给王总工作报告", "和王总监督项目", "王总裁决了")) and people.mentions("李工", "李工程进度怎么样")
    assert not any(people.mentions("王总", s) for s in ("王总裁来了", "王总经理说", "王总工说")) and not people.mentions("李工", "李工程师说要改")
    same = {f"2025-03-0{n}": {"people": [{"name": "老陈", "note": "一起吃了午饭"}], "panels": []} for n in (1, 2, 3)}
    sctx = people.build_people_context(same, pack, pack, today="2025-03-04")
    card = sctx["groups"][0]["people"][0]
    assert card["count_text"] == "3 天有来往" and [m["when"] for m in card["moments"]] == ["3月3日"]   # the same words: once, with the latest day
    assert sctx["tiles"] == [{"value": "1", "label": "位人物"}, {"value": "3", "label": "天的记录"}]   # "all of them lately" is not said twice

    march = {d: st for d, st in stories.items() if d.startswith("2025-03")}
    mctx = month.build_month_context(march, "2025-03", pack, pack, today="2025-03-06")
    cells = [c for r in mctx["rows"] for c in r["cells"]]
    assert [c["num"] for c in cells if c["today"]] == [6] and sum(1 for c in cells if c["later"]) == 25
    assert mctx["over"] is False and "到现在" in mctx["lede"]

    # A month's look-back becomes whole when its last day is drawn, or, if that day was never recorded, with the
    # first day recorded after it. That is the moment to tell the user; any other day says nothing.
    assert res["story"]["month_complete"] is False                              # 5 March
    assert latest_month(vault, "2025-04-01")["complete"] is True and latest_month(vault, "2025-04-01")["href"] == "month/2025-03.html"
    res = publish_daily_record(day("2025-04-02", "四月的第二天"), vault_dir=str(vault))
    assert res["story"]["month_complete"] is False and Path(res["story"]["month_html"]).name == "2025-03.html"   # April has no page yet
    res = publish_daily_record(day("2025-03-31", "三月的最后一天"), vault_dir=str(vault))   # filled in afterwards
    assert res["story"]["month_complete"] is False and Path(res["story"]["month_html"]).name == "2025-03.html"   # March was announced with 1 April
    assert latest_month(vault, "2025-04-01")["complete"] is False               # and is not announced again
    res = publish_daily_record(day("2025-04-03", "四月的第三天"), vault_dir=str(vault))
    assert Path(res["story"]["month_html"]).name == "2025-04.html" and res["story"]["month_complete"] is False
    april = (vault / "story" / "month" / "2025-04.html").read_text(encoding="utf-8")
    assert "‹ 3 月" in april and "上个月" not in april                           # the neighbour is named: it is not always the month before
    res = publish_daily_record(day("2025-04-30", "四月的最后一天"), vault_dir=str(vault))
    assert res["story"]["month_complete"] is True and Path(res["story"]["month_html"]).name == "2025-04.html"   # the newest day is the month's last
    for extra in ("2025-04-02", "2025-04-03", "2025-04-30"):
        (vault / "story" / "data" / f"{extra}.json").unlink()

    # the family of looks carries over; a month or a people page with nothing left to show goes away
    with use_taste("pixel"):
        assert rebuild_all(vault)["months"] == 1
    assert 'data-skin="pixel"' in (vault / "story" / "month" / "2025-03.html").read_text(encoding="utf-8")
    assert 'data-skin="pixel"' in (vault / "story" / "people.html").read_text(encoding="utf-8")
    for gone in ("2025-03-03", "2025-03-04"):
        (vault / "story" / "data" / f"{gone}.json").unlink()
    assert rebuild_all(vault)["months"] == 0
    assert not (vault / "story" / "month" / "2025-03.html").exists() and not (vault / "story" / "people.html").exists()
    assert 'href="people.html"' not in (vault / "story" / "index.html").read_text(encoding="utf-8")


def test_one_screen_poster_follows_the_taste(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story import poster, push
    from daily_pilot.story.render import export_poster_html, use_taste

    vault = tmp_path / "vault"
    init_vault(vault, save_to_config=False)
    day = {"date": "2026-12-04", "summary": "对账。", "todos": [],
           "story": {"title": "差的那 3200 块，找到了", "mood": "踏实", "highlight": "查了两个小时，终于找到那 3200 元去哪了。",
                     "panels": [{"time": "08:10", "caption": "早高峰的地铁上，你把王总的消息回了。"},
                                {"time": "14:00", "caption": "下午被报表里差的 3200 元卡了两个小时，最后找到了。"},
                                {"time": "19:30", "caption": "晚上带孩子去公园散步。"},
                                {"time": "21:50", "caption": "睡前给妈妈回了个电话。"}]}}
    assert publish_daily_record(day, vault_dir=str(vault))["ok"]
    story = json.loads((vault / "story" / "data" / "2026-12-04.json").read_text(encoding="utf-8"))
    assert poster.pick_hero(story) == 1                                    # the panel that tells the highlight

    page = (vault / "story" / "poster" / "2026-12-04.html").read_text(encoding="utf-8")
    assert 'data-skin="paper"' in page and "差的那" in page and "14:00" in page and "Daily Pilot" in page
    assert 'href="../2026-12-04.html"' in page and "DPApp" in page and "{{" not in page
    assert "poster/2026-12-04.html" in push.plan_files(vault)

    with use_taste("scifi"):
        alone = export_poster_html(vault, "2026-12-04")
    assert 'data-skin="holo"' in alone and 'data-standalone="1"' in alone
    assert "DPApp" not in alone and "回到这一天" not in alone and "src=\"data:image/" in alone   # nothing but the poster


def test_play_mode_turns_a_day_and_a_week_into_cards(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    import re

    from daily_pilot.story import play, push
    from daily_pilot.story.render import use_taste

    # a sentence appears one breath at a time; tiny pieces join their neighbour, long ones are capped
    assert play.clauses("早高峰的地铁上，你单手抓着吊环，把王总的消息回了。") == ["早高峰的地铁上，", "你单手抓着吊环，", "把王总的消息回了。"]
    assert play.clauses("好，那就这么定了。") == ["好，那就这么定了。"]
    assert len(play.clauses("一二三四五，" * 20)) == play.MAX_CLAUSES and "".join(play.clauses("一二三四五，" * 20)) == "一二三四五，" * 20
    assert play.clauses("") == []
    # one modest line for a week, by rules
    assert play.week_tag(["", ""], 2, 4, 1, 0, 0, first=True) == "刚刚开始记的一周"
    assert play.week_tag(["", ""], 2, 4, 1, 0, 0) == "刚刚开始的一周"                 # a later week, still running
    assert play.week_tag(["", ""], 2, 4, 1, 0, 0, over=True) == "只记了两天的一周"    # a later week that stayed thin
    assert play.week_tag(["累", "有点烦", "开心", "踏实"], 4, 12, 3, 1, 0) == "先苦后甜的一周"
    assert play.week_tag(["累", "焦虑", "累", ""], 4, 12, 3, 1, 0) == "有点辛苦的一周"
    assert play.week_tag(["踏实"] * 4, 4, 12, 3, 7, 0) == "事情一件件落地的一周"
    assert play.week_tag(["", "", ""], 3, 9, 2, 0, 0) == "平平稳稳的一周"
    # the word "不" is read: none of these is a good week, however many people or ticks it had
    assert play.week_tag(["身体不舒服", "不开心", "心情不太顺", "不开心"], 4, 12, 9, 7, 5) == "有点辛苦的一周"
    assert play.week_tag(["很难受", "伤心", "哭了一晚", "", "", ""], 6, 20, 9, 0, 0) == "不太容易的一周"
    assert play.week_tag(["踏实", "开心", "住院", "", "顺利", ""], 6, 20, 9, 7, 5) == "有起有落的一周"
    assert play.week_tag(["累", "烦", "开心", "身体不舒服，在家养病"], 4, 12, 3, 0, 0) != "先苦后甜的一周"
    assert play.week_tag(["不累", "没那么紧张", "挺顺", "开心", "踏实"], 5, 12, 3, 0, 0) == "心情不错的一周"
    from daily_pilot.story.moods import mood_kind
    assert [mood_kind(m) for m in ("痛快", "头痛", "苦笑", "笑哭了", "不是很开心", "没哭", "松了一口气", "", "还行")] == \
        ["bright", "hard", "hard", "bright", "hard", "", "bright", "", ""]
    # a word that only contains "病", "怕" or "顺" says nothing about the day; everyday ways to say a hard one are known
    assert [mood_kind(m) for m in ("有点小毛病", "恐怕要加班", "顺便逛了逛", "陪妈妈看病", "老毛病又犯了", "压力大", "没什么压力", "破防了")] == \
        ["", "", "", "heavy", "hard", "hard", "", "hard"]
    assert not play.playable(None) and not play.playable({"panels": [{}]}) and not play.playable({"quiet_day": True, "panels": [{}, {}]})

    vault = tmp_path / "vault"
    init_vault(vault, save_to_config=False)

    def day(date: str, title: str, **more: object) -> dict:
        return {"date": date, "summary": "开会。", **more,
                "story": {"title": title, "mood": "踏实", "highlight": f"{title}那天最亮的一刻。",
                          "panels": [{"time": "09:30", "caption": "上午和李姐开会，把交付范围定了下来。", "say": "那就先交第一版。", "who": "李姐"},
                                     {"time": "21:10", "caption": "晚上回到家，把明天要带的东西放进了包里。"}]}}

    assert publish_daily_record(day("2026-11-30", "周一的会", todos=["给妈妈订车票"], decisions=["周五只交第一版"],
                                    people=[{"name": "李姐", "note": "确认范围"}]), vault_dir=str(vault))["ok"]
    res = publish_daily_record(day("2026-12-02", "周三的事 </script>", people=[{"name": "李姐", "note": "又聊了一次"}]), vault_dir=str(vault))
    assert Path(res["story"]["play_html"]).parts[-2:] == ("play", "2026-12-02.html")

    def deck(name: str) -> tuple[str, dict]:
        page = (vault / "story" / "play" / name).read_text(encoding="utf-8")
        raw = re.search(r'<script type="application/json" id="play-data">(.*?)</script>', page, re.S).group(1)
        return page, json.loads(raw)

    page, data = deck("2026-12-02.html")
    assert 'data-skin="paper"' in page and "data-motion" in page and "{{" not in page and "今日放映" in page
    assert data["kind"] == "day" and data["back"] == "../2026-12-02.html" and data["poster"] == "../poster/2026-12-02.html"
    d = data["day"]
    assert d["title"] == "周三的事 </script>" and d["mood"] == "踏实"            # text can never close the data block early
    assert [p["time"] for p in d["panels"]] == ["09:30", "21:10"] and d["panels"][0]["who"] == "李姐"
    assert d["panels"][0]["cap"] == ["上午和李姐开会，", "把交付范围定了下来。"] and d["panels"][0]["img"].startswith("../assets/testpack/")
    assert d["highlight"] and d["closing"] and d["people"][0]["name"] == "李姐"

    # every look of that day carries the same small button; a page exported on its own does not
    assert 'href="play/2026-12-02.html"' in (vault / "story" / "2026-12-02.html").read_text(encoding="utf-8")
    assert 'href="../play/2026-12-02.html"' in (vault / "story" / "tech" / "2026-12-02.html").read_text(encoding="utf-8")
    assert "play/2026-12-02.html" not in export_day_html(vault, "2026-12-02")
    # ... except the pixel town, which replays the day on its own map (two "play" buttons would only confuse)
    assert "把这一天放映一遍" not in (vault / "story" / "pixel" / "2026-12-02.html").read_text(encoding="utf-8")
    assert "把这一天放映一遍" in (vault / "story" / "comic" / "2026-12-02.html").read_text(encoding="utf-8")
    # the album leads into play mode too, and counts the looks instead of guessing
    album = (vault / "story" / "index.html").read_text(encoding="utf-8")
    assert 'class="gal go" href="play/2026-12-0' in album and f"{len(list_themes())} 种画法" in album

    # the week: counted up from the days, linked from the weekly look-back, carrying the live list
    wpage, wdata = deck("2026-W49.html")
    w = wdata["week"]
    assert wdata["kind"] == "week" and wdata["back"] == "../week/2026-W49.html" and "一周放映" in wpage
    assert w["week_no"] == 49 and w["range"] == "11月30日 – 12月6日" and w["n_days"] == 2 and w["n_panels"] == 4
    assert [s["n"] for s in w["slots"]] == [2, 0, 2, 0, 0, 0, 0] and w["slots"][0]["wd"] == "周一" and w["slots"][0]["first"] == "09:30"
    assert w["top_people"][0] == {"name": "李姐", "initial": "李", "days": 2} and w["n_dec"] == 1
    assert w["earliest"] == {"wd": "周一", "t": "09:30"} and w["latest"]["t"] == "21:10" and w["busiest"]["n"] == 2
    assert w["open"] == ["给妈妈订车票"] and w["tag"] == "刚刚开始记的一周"
    week_page = (vault / "story" / "week" / "2026-W49.html").read_text(encoding="utf-8")
    assert 'href="../play/2026-W49.html"' in week_page and "刚刚开始记的一周" in week_page

    plan = push.plan_files(vault)
    assert "play/2026-12-02.html" in plan and "play/2026-11-30.html" in plan and "play/2026-W49.html" in plan

    with use_taste("pixel"):
        rebuild_all(vault)
    pixel_page = (vault / "story" / "play" / "2026-12-02.html").read_text(encoding="utf-8")
    assert 'data-skin="pixel"' in pixel_page and "pixel.woff2" in pixel_page


def test_pixel_town_replays_the_day(isolated_home: Path, tmp_path: Path) -> None:      # built-in pictures: they know every scene
    from daily_pilot.story import push, town
    from daily_pilot.story.render import export_day_html, use_taste

    t = town.load_town(load_pack("town"))
    assert t and {"home", "office", "station", "park", "cafe"} <= set(t["places"]) and t["walk"]

    vault = tmp_path / "vault"
    init_vault(vault, save_to_config=False)
    day = {"date": "2026-12-04", "summary": "对账。", "todos": [], "people": [{"name": "李姐", "note": "一起定了范围"}],
           "story": {"title": "差的那 3200 块，找到了", "mood": "踏实",
                     "panels": [{"time": "08:10", "scene": "subway", "caption": "早高峰的地铁上，你把王总的消息回了。"},
                                {"time": "09:30", "scene": "meeting", "caption": "上午和李姐把范围敲定了。", "say": "这周只交第一版。", "who": "李姐"},
                                {"time": "20:40", "scene": "computer", "caption": "晚上留在公司把报表对完。"},
                                {"time": "22:50", "scene": "phone_call", "caption": "睡前给妈妈回了个电话，她让你周末去车站接她。",
                                 "say": "周末来车站接我。", "who": "妈妈"}]}}
    with use_taste("pixel"):
        assert publish_daily_record(day, vault_dir=str(vault))["ok"]
        story = json.loads((vault / "story" / "data" / "2026-12-04.json").read_text(encoding="utf-8"))
        stops = town.plan_stops(story, t)
        assert [s["place"] for s in stops] == ["station", "office", "office", "home"]   # bedtime is home, "去车站" is next weekend
        assert stops[1]["npcs"] == ["李姐"] and stops[1]["lines"][-1]["who"] == "李姐"
        assert stops[3]["npcs"] == [] and stops[3]["lines"][-1].get("via")              # mum is on the phone, not in the room
        assert [s["mins"] for s in stops] == sorted(s["mins"] for s in stops)

        main = (vault / "story" / "2026-12-04.html").read_text(encoding="utf-8")
        assert 'id="px-data"' in main and "DP Pixel" in main and "{{" not in main
        data = json.loads(main.split('id="px-data">', 1)[1].split("</script>", 1)[0])
        assert len(data["stops"]) == 4 and data["town"]["walk"] and "李姐" in data["cast"]
        assert (vault / "story" / "assets" / "town" / "town" / "pixel.woff2").is_file()
        for page in ("index.html", "week/2026-W49.html", "poster/2026-12-04.html", "gallery.html"):
            html = (vault / "story" / page).read_text(encoding="utf-8") if (vault / "story" / page).is_file() else ""
            assert not html or ('data-skin="pixel"' in html and "pixel.woff2" in html), page
        files = push.plan_files(vault)
        assert "assets/town/town/pixel.woff2" in files and "assets/town/town/day.png" in files
        alone = export_day_html(vault, "2026-12-04", theme_id="pixel", motion="off")
    assert "data:image/png;base64," in alone and "pixel.woff2" not in alone and 'data-motion="off"' in alone


def test_phone_page_gets_the_open_todos(isolated_home: Path, test_pack: str, tmp_path: Path) -> None:
    from daily_pilot.story import push

    vault = tmp_path / "vault"
    init_vault(vault, save_to_config=False)
    assert publish_daily_record({"date": "2026-12-01", "summary": "开会。", "todos": ["把报表发给 [[李姐]]", "给妈妈订车票"],
                                 "story": {"title": "开会", "panels": [{"time": "09:30", "caption": "上午和李姐开会，定了交付范围。"}]}},
                                vault_dir=str(vault))["ok"]
    extra = push._extra(vault)
    assert extra["todos_open"] == 2
    assert [t["text"] for t in extra["todos"]] == ["给妈妈订车票", "把报表发给李姐"]      # newest first, written the way people read
    assert all(set(t) == {"text", "day", "age_days"} for t in extra["todos"])
    # two pictures the phone shows outside the pages: the moment of the day (in the "it is ready" note) and the
    # main character's face (on the morning reminder); both are files the push carries anyway
    plan = push.plan_files(vault)
    assert extra["hero"].startswith("assets/testpack/") and extra["hero"] in plan
    # a long list: the newest eight for the page, then the oldest four for the morning reminder
    assert publish_daily_record({"date": "2026-12-02", "summary": "杂事。", "todos": [f"第 {i} 件小事" for i in range(1, 14)],
                                 "story": {"title": "杂事", "panels": [{"time": "10:00", "caption": "上午处理了一堆杂事，记了一串要做的。"}]}},
                                vault_dir=str(vault))["ok"]
    long = push._extra(vault)
    assert long["todos_open"] == 15 and len(long["todos"]) == 12
    assert [t["text"] for t in long["todos"][:2]] == ["第 13 件小事", "第 12 件小事"]
    assert [t["text"] for t in long["todos"][8:]] == ["把报表发给李姐", "给妈妈订车票", "第 1 件小事", "第 2 件小事"]
    assert extra["avatar"] == "assets/testpack/thumbs/avatar.webp" and extra["avatar"] in plan


def test_builtin_pack_and_themes_are_complete() -> None:
    manifest = json.loads((BUILTIN_PACKS_DIR / "xiaohang" / "manifest.json").read_text(encoding="utf-8"))
    keys = [s["key"] for s in manifest["scenes"]]
    assert len(keys) == len(set(keys))
    for s in manifest["scenes"]:
        assert (BUILTIN_PACKS_DIR / "xiaohang" / f"{s['key']}.webp").is_file(), s["key"]
        assert (BUILTIN_PACKS_DIR / "xiaohang" / "thumbs" / f"{s['key']}.webp").is_file(), s["key"]
        assert s["label"] and s["desc"], s["key"]
    for needed in (*NEUTRAL_SCENES, "quiet", "cover", "goodnight", "highlight", "todo"):
        assert needed in keys, needed
    assert (BUILTIN_PACKS_DIR / "xiaohang" / "thumbs" / "avatar.webp").is_file()

    themes = list_themes()
    assert "comic" in [t["id"] for t in themes]
    for t in themes:
        tdir = Path(t["path"])
        assert (tdir / "page.html").is_file() and (tdir / "style.css").is_file(), t["id"]
        assert t["name"] and t["description"], t["id"]
        page = (tdir / "page.html").read_text(encoding="utf-8")
        assert "http://" not in page and "https://" not in page, f"{t['id']} must not load anything from the network"
        mustache.render(page, {})  # template parses


# ---------------------------------------------------------------------------------------
# Organizing safety net
# ---------------------------------------------------------------------------------------
def test_organize_status_notice_and_schedules(isolated_home: Path, test_pack: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime

    from daily_pilot.config import load_state, update_state
    from daily_pilot.record import organize

    vault_dir = tmp_path / "vault"
    data_dir = tmp_path / "data"
    apply_answers({"paths.output_dir": str(vault_dir), "paths.data_dir": str(data_dir)})
    init_vault(vault_dir)

    clock = {"now": datetime(2026, 12, 4, 9, 0, 0)}
    monkeypatch.setattr(organize, "_now", lambda: clock["now"])

    # fresh install: nothing is due yet, no nagging
    s = organize.organize_status()
    assert s["level"] == "ok" and not s["schedule_registered"] and organize.organize_notice() is None

    # the noon slot passes without an organize -> due; publishing today's record clears it
    update_state(first_seen_at="2026-12-01T09:00:00")
    clock["now"] = datetime(2026, 12, 4, 13, 0, 0)
    assert organize.organize_status()["due_now"]
    assert "[daily-pilot:organize]" in organize.organize_notice()["message"]
    assert publish_daily_record(DAY)["ok"]
    assert load_state()["last_published_day"] == "2026-12-04"
    s = organize.organize_status()
    assert s["level"] == "ok" and not s["due_now"]

    # the evening slot passes; catching up on an OLDER day must not make tonight look done
    clock["now"] = datetime(2026, 12, 4, 23, 0, 0)
    assert organize.organize_status()["due_now"]
    assert publish_daily_record({**DAY, "date": "2026-12-02"})["ok"]
    assert organize.organize_status()["due_now"]
    # organizing that same day the next morning does count
    clock["now"] = datetime(2026, 12, 5, 8, 0, 0)
    assert publish_daily_record(DAY)["ok"]
    assert not organize.organize_status()["due_now"]

    # days with collected material but no daily page are reported as pending
    (data_dir / "pc").mkdir(parents=True, exist_ok=True)
    (data_dir / "pc" / "2026-12-03.jsonl").write_text("{}\n", encoding="utf-8")
    clock["now"] = datetime(2026, 12, 5, 9, 0, 0)
    s = organize.organize_status()
    assert s["pending_days"] == ["2026-12-03"] and s["level"] == "due"
    assert "2026-12-03" in organize.organize_notice()["message"]

    # schedule registration: by the assistant's own timer, or launched by the background collector
    assert not organize.register_session_schedule("")["ok"]
    assert organize.register_session_schedule("Codex 自动化任务，12:30 和 22:30")["ok"]
    assert organize.organize_status()["schedule"]["mode"] == "session"
    assert not organize.register_auto_schedule("definitely-not-a-real-command-xyz --go")["ok"]

    import sys as _sys

    monkeypatch.setattr("daily_pilot.scheduler.scheduler_status", lambda: {"installed": True, "platform": "test"})
    marker = tmp_path / "ran.txt"
    script = tmp_path / "fake_ai.py"
    script.write_text(
        "import sys, pathlib\npathlib.Path(sys.argv[1]).write_text(sys.argv[-1], encoding='utf-8')\n", encoding="utf-8"
    )
    reg = organize.register_auto_schedule(f'"{_sys.executable}" "{script}" "{marker}"')
    assert reg["ok"] and reg["schedule"]["mode"] == "auto" and "path_env" not in reg["schedule"]
    run = organize.run_auto_organize(force=True)
    assert run["returncode"] == 0 and marker.read_text(encoding="utf-8") == organize.ORGANIZE_PROMPT
    assert Path(run["log"]).is_file()
    assert organize.clear_schedule()["ok"] and not organize.organize_status()["schedule_registered"]

    parser = build_parser()
    for argv in (["record", "schedule"], ["record", "schedule", "show"], ["record", "schedule", "session", "--via", "x"],
                 ["record", "schedule", "auto", "--ai-command", "codex exec"], ["record", "schedule", "run", "--force"], ["record", "schedule", "off"]):
        assert parser.parse_args(argv).cmd == "record"
