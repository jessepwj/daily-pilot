# -*- coding: utf-8 -*-
"""微信线测试的公共部分：隔离的环境（临时 HOME 和数据目录，不碰任何真实路径）、虚构聊天样例的加载。"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
LINE = TESTS.parent                      # wechat_line/
REPO = LINE.parent
sys.path.insert(0, str(LINE))
sys.path.insert(0, str(TESTS))

CST = dt.timezone(dt.timedelta(hours=8))
FIXTURE = TESTS / "fixtures" / "day_chats.json"
FAKE_EXPORT = TESTS / "fake_export.py"
# 样例用「三天前」这一天：不依赖今天的日期，又保证整天已经过完（覆盖说明能到 24:00）
DAY = (dt.datetime.now(CST) - dt.timedelta(days=3)).strftime("%Y-%m-%d")


def day_start(day: str = DAY) -> int:
    return int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=CST).timestamp())


def hms(text: str) -> int:
    h, m, s = [int(x) for x in text.split(":")]
    return h * 3600 + m * 60 + s


def load_chats(day: str = DAY) -> list:
    """把样例换成导出脚本输出的 chat 记录（at → ts，补 n、n_me、first_ts、last_ts）。"""
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    base = day_start(day)
    chats = []
    for c in raw["chats"]:
        msgs = []
        for m in c["messages"]:
            m = dict(m)
            m["ts"] = base + hms(m.pop("at"))
            msgs.append(m)
        chats.append({**{k: v for k, v in c.items() if k != "messages"}, "n": len(msgs), "n_me": sum(1 for m in msgs if m["from"] == "me"),
                      "first_ts": msgs[0]["ts"], "last_ts": msgs[-1]["ts"], "messages": msgs})
    return chats


class Isolated:
    """with Isolated(mode="local", env={"X": "1"}) as env: …  临时 HOME / 数据目录 / 状态目录，配置走环境变量；退出时还原并清掉临时目录。"""

    def __init__(self, env=None, **wechat):
        self.env = env or {}          # 额外的环境变量（比如假的转写 key）
        self.wechat = wechat

    def __enter__(self):
        import prconfig
        self.saved = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp(prefix="wxl-test-"))
        self.home, self.data, self.state, self.src = (self.tmp / n for n in ("home", "data", "state", "src"))
        for d in (self.home, self.data, self.state, self.src):
            d.mkdir()
        for k in [k for k in os.environ if k.startswith("PR__") or k in ("PR_CONFIG", "WXL_LLM_BACKEND", "MINIMAX_API_KEY", "MINIMAX_BASE_URL")]:
            del os.environ[k]
        os.environ.update({"HOME": str(self.home), "USERPROFILE": str(self.home), "PR_LEGACY": "0", "PR__PATHS__DATA_ROOT": str(self.data), "PR__PATHS__REQUIRE_MOUNT": "false",
                           "PR__PATHS__STATE_DIR": str(self.state), "PR__PATHS__VAULT": "", "PR__OWNER__NAME": "林知", "PR__NOTIFY__KIND": "file"})
        for k, v in self.wechat.items():
            v = v.replace("{src}", str(self.src)) if isinstance(v, str) else json.dumps(v)   # {src} = 临时的运行目录
            os.environ["PR__WECHAT__" + "__".join(k.upper().split("."))] = v
        os.environ.update(self.env)
        prconfig.reload()
        self.line = self.data / "个人记录" / "微信"
        self.inbox = self.data / "个人记录" / "时间线" / "inbox" / "微信"
        return self

    def __exit__(self, *exc):
        import prconfig
        os.environ.clear()
        os.environ.update(self.saved)
        prconfig.reload()
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False
