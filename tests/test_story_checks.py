"""The comic is checked against the day's material before it is drawn: only removes or masks, never rewrites."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from daily_pilot.config import apply_answers
from daily_pilot.record.publisher import publish_daily_record
from daily_pilot.record.vault import init_vault
from daily_pilot.story.checks import check_story, mask_numbers

MATERIAL = """## 微信聊天摘录
（每条前面写着是谁说的，「我」是用户本人。）
### 李姐（私聊，3 条）
- [14:02] 李姐：报表周五前发我就行，不着急
- [14:05] 我：好的，我下午先把第一版弄出来
- [14:06] 李姐：嗯
## 手机录音转写
### rec_20261204_193012.m4a（手机录音）
[对方] 那就这么定了，下周二再碰一次
[本人] 行，周二下午三点我过去
## 谁发来过消息（手机通知里看到的）
- [09:12–18:40] 小周（微信，6 条）：中午一起吃面吗 / … / 那就老地方
## 手机上的一天
- 08:41 第一次看手机
- 12:20 到了 公司楼下面馆
"""


def panel(say: str = "", who: str = "", time: str = "") -> dict:
    return {"caption": "一格", "say": say, "who": who, "time": time}


def run(*panels: dict, material: str = MATERIAL, **extra) -> tuple[list[dict], list[dict], dict]:
    out, notes = check_story({"date": "2026-12-04", "story": {"title": "标题", "panels": list(panels)}, **extra}, material)
    return out["story"]["panels"], notes, out


def test_quotes_must_be_said_in_the_material() -> None:
    ps, notes, _ = run(
        panel("报表周五前发我就行，不着急", "李姐"),            # whole line
        panel("我下午先把第一版弄出来", "你"),                   # a stretch of a line, said by the user
        panel("报表周五前发我就好", "李姐"),                     # one word changed: not what she said
        panel("嗯", "李姐"),                                    # short, but a whole utterance
        panel("周五", "李姐"),                                  # short and only part of a line
    )
    assert [p["say"] for p in ps] == ["报表周五前发我就行，不着急", "我下午先把第一版弄出来", "", "嗯", ""]
    assert [n["why"] for n in notes] == ["素材里找不到这句原话", "素材里找不到这句原话"]
    assert ps[2]["who"] == "" and ps[2]["caption"] == "一格"     # the panel itself stays


def test_speakers_must_match_what_the_material_says() -> None:
    ps, notes, _ = run(
        panel("报表周五前发我就行，不着急", "你"),        # she said it, not the user
        panel("好的，我下午先把第一版弄出来", "李姐"),     # the user said it
        panel("那就这么定了，下周二再碰一次", "你"),       # the other side of the call
        panel("那就这么定了，下周二再碰一次", "王总"),     # the other side: a name the call does not show is fine
        panel("周二下午三点我过去", "你"),                 # [本人]
        panel("中午一起吃面吗", "小周"),                   # who wrote, from the notifications
        panel("中午一起吃面吗", "你"),
    )
    assert [bool(p["say"]) for p in ps] == [False, False, False, True, True, True, False]
    assert all(n["why"] == "素材里这句话不是这个人说的" for n in notes) and len(notes) == 4


def test_a_quote_without_a_speaker_is_removed() -> None:
    ps, notes, _ = run(panel("报表周五前发我就行，不着急", ""))
    assert ps[0]["say"] == "" and notes[0]["why"] == "没写是谁说的"


def test_times_must_be_near_one_in_the_material() -> None:
    ps, notes, _ = run(panel(time="14:05"), panel(time="14:12"), panel(time="19:30"), panel(time="16:40"), panel(time="25:00"))
    # 14:12 is within ten minutes of 14:05; 19:30 comes from the recording's file name (19:30:12)
    assert [p["time"] for p in ps] == ["14:05", "14:12", "19:30", "", ""]
    assert len(notes) == 2 and all(n["why"] == "素材里没有这个时刻" for n in notes)


def test_numbers_never_reach_the_picture_but_dates_times_and_money_do() -> None:
    assert mask_numbers("回 13812345678 的电话") == "回 （号码略） 的电话"
    assert mask_numbers("卡号 6222 0212 3456 7890") == "卡号 （号码略）"
    assert mask_numbers("身份证 51010719900101123X") == "身份证 （号码略）"
    assert mask_numbers("座机 028-8888-6666") == "座机 （号码略）"
    assert mask_numbers("验证码是 482913") == "验证码是 （略）"
    assert mask_numbers("2026-12-04 14:05 收到 1200000 元，订单 20261204") == "2026-12-04 14:05 收到 1200000 元，订单 20261204"
    _, notes, out = run(panel(), material="", summary="给 13812345678 回电话", todos=["打给 139 1234 5678"])
    assert out["summary"] == "给 （号码略） 回电话" and out["todos"] == ["打给 （号码略）"]
    assert {n["action"] for n in notes} == {"masked"}


def test_without_material_only_numbers_are_touched() -> None:
    ps, notes, _ = run(panel("随便一句", "你", "03:33"), material="")
    assert ps[0]["say"] == "随便一句" and ps[0]["time"] == "03:33" and notes == []


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "user_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    return tmp_path


def test_publish_checks_the_comic_but_keeps_the_record(isolated_home: Path) -> None:
    vault, data = isolated_home / "vault", isolated_home / "data"
    apply_answers({"paths.output_dir": str(vault), "paths.data_dir": str(data)})
    init_vault(vault)
    (data / "bundles").mkdir(parents=True)
    (data / "bundles" / "2026-12-04.md").write_text(MATERIAL, encoding="utf-8")
    day = {
        "date": "2026-12-04",
        "summary": "和李姐对了报表的时间，给 13812345678 回了电话。",
        "timeline": [{"time": "14:02", "title": "李姐催报表", "detail": "周五前发"}],
        "todos": ["周五前把报表发给 [[李姐]]"],
        "story": {"title": "报表的事定了", "panels": [
            {"time": "14:02", "caption": "李姐说报表周五前发就行。", "say": "报表周五前发我就行，不着急", "who": "李姐"},
            {"time": "16:40", "caption": "你下午弄完了第一版。", "say": "第一版我弄好了", "who": "你"},
        ]},
    }
    res = publish_daily_record(day)
    assert res["ok"]
    whys = sorted(n["why"] for n in res["story_checks"])
    assert whys == sorted(["号码不上连环画", "素材里没有这个时刻", "素材里找不到这句原话"])
    story = json.loads((vault / "story" / "data" / "2026-12-04.json").read_text(encoding="utf-8"))
    says = [p.get("say", "") for p in story["panels"]]
    assert "报表周五前发我就行，不着急" in says and "第一版我弄好了" not in says
    assert "13812345678" not in json.dumps(story, ensure_ascii=False)
    # the day's own record keeps what the organizer wrote
    assert "13812345678" in (vault / "wiki" / "daily" / "2026-12-04.md").read_text(encoding="utf-8")


def test_speakers_in_a_written_diary_style() -> None:
    """Material can also be a written-up day (the user's own notes): who spoke is said in words, not labels."""
    diary = (
        "- 21:20 本人和爸爸通话约 9 分钟，本人说「回去得早就回去」，没定。\n"
        "- 周末回不回家没定：本人说「回去得早就回去，回去不到就不回去」，爸爸说周日他通知。\n"
        "- 10:24 曹敏在店里催本人定夺，本人回「你直接定了之前那一套可以」。\n"
        "- 20:21 何齐：「可以呀，我估计就我们两个吃哦」\n"
        "  - 原话：「这周先不接新单了」\n"
    )
    ps, notes, _ = run(
        panel("回去得早就回去", "你"),
        panel("你直接定了之前那一套可以", "你"),
        panel("可以呀，我估计就我们两个吃哦", "你"),      # the diary says 何齐 said it
        panel("可以呀，我估计就我们两个吃哦", "何齐"),
        panel("这周先不接新单了", "你"),                # the diary does not say who: kept
        material=diary,
    )
    assert [bool(p["say"]) for p in ps] == [True, True, False, True, True]
    assert len(notes) == 1 and notes[0]["where"] == "第 3 格对白"


def test_more_ways_a_diary_names_the_speaker() -> None:
    diary = (
        "- 22:25–22:27　**张金柱（微信通话）**（确定）：通话 1 分 33 秒；对方说「今天坐高铁碰到林哥了」\n"
        "曹敏 17:40 起微信催接，本人 17:44 回「5分钟」，17:47 出公司。\n"
        "- 17:57–17:59　**曹敏**（大概）：内容接本人 17:44 的「5分钟」\n"
        "- 〔依据：电脑 08:05 会话里本人说提到 40 吧，429 也改〕\n"
        "  - 原话：「提到 40 吧，429 也改」\n"
    )
    ps, notes, _ = run(panel("今天坐高铁碰到林哥了", "张金柱"), panel("5分钟", "你"), panel("提到 40 吧，429 也改", "你"),
                       panel("今天坐高铁碰到林哥了", "你"), material=diary)
    assert [bool(p["say"]) for p in ps] == [True, True, True, False]
    assert len(notes) == 1


def test_short_replies_with_a_comma_and_several_turns_on_one_line() -> None:
    material = ("- [14:02] 李姐：好的，收到\n- [14:03] 李姐：对，就这样，周五见\n"
                "[对方] 钱什么时候到 [本人] 好的我今天转给你\n")
    ps, notes, _ = run(panel("好的，收到", "李姐"), panel("对，就这样", "李姐"), panel("就这样，周五", "李姐"),
                       panel("好的我今天转给你", "你"), panel("钱什么时候到", "你"), material=material)
    # whole short utterances are kept; a short stretch cut across them is not; each turn has its own speaker
    assert [bool(p["say"]) for p in ps] == [True, True, False, True, False]
    assert [n["why"] for n in notes] == ["素材里找不到这句原话", "素材里这句话不是这个人说的"]


def test_how_a_written_up_day_says_who_spoke() -> None:
    diary = (
        "- 09:42 本人批准阶段 A 发布：「直接可以安排发布了」。\n"
        "- 12:34 本人说 AI 只能加速、做不了从 0 到 1，他回「跑通再找你吧」。\n"
        "- 刘华生没表态：20:31 他只问「之前有过类似的效果吗」，没回应价格。\n"
        "- 折叠原因：由程勇接手，本人 10:12 已回「当然啊，直接沟通就行」\n"
        "- 09:40 回绝啊哦：「做不了不在能力范围」\n"
    )
    ps, notes, _ = run(panel("直接可以安排发布了", "你"), panel("跑通再找你吧", "叶彬"), panel("之前有过类似的效果吗", "刘华生"),
                       panel("当然啊，直接沟通就行", "你"), panel("做不了不在能力范围", "你"),
                       panel("跑通再找你吧", "你"), panel("直接可以安排发布了", "叶彬"), material=diary)
    assert [bool(p["say"]) for p in ps] == [True, True, True, True, True, False, False]
    assert len(notes) == 2


def test_heard_from_someone_and_contacts_whose_names_look_like_words() -> None:
    material = (
        "- 10:00 本人听到李姐说「周五之前一定给你」\n"
        "- 11:00 本人收到王总发「定金已转过去了」\n"
        "- 12:00 本人对他说「这事明天再定吧」\n"
        "- 13:00 我妈说「周末早点回来吃饭」\n"
        "- [14:02] 回头客：老板这周还营业吗\n"
        "- [14:05] 我的老板：报告下午给我就行\n"
        "- 17:20 本人回何齐：「没有，去了天台山」。\n"
        "- 17:30 本人回头听李姐说：「那就下周吧」\n"
    )
    ps, notes, _ = run(panel("周五之前一定给你", "李姐"), panel("定金已转过去了", "王总"), panel("这事明天再定吧", "你"),
                       panel("周末早点回来吃饭", "妈妈"), panel("老板这周还营业吗", "回头客"), panel("报告下午给我就行", "我的老板"),
                       panel("周五之前一定给你", "你"), panel("老板这周还营业吗", "你"),
                       panel("没有，去了天台山", "你"), panel("那就下周吧", "李姐"), panel("那就下周吧", "你"), material=material)
    assert [bool(p["say"]) for p in ps] == [True, True, True, True, True, True, False, False, True, True, False]
    assert len(notes) == 3


def test_a_long_transcript_line_is_checked_quickly() -> None:
    import time
    line = "[对方] " + "，".join(f"第{i}句话" for i in range(3000))
    t0 = time.time()
    run(panel("好的", "你"), panel("行吧", "你"), panel("第29句话", "对方"), material=line)
    assert time.time() - t0 < 2
