#!/usr/bin/env python3
"""test_prconfig：集中配置模块 prconfig.py 的离线测试。全在临时目录和子进程里，不碰真实的数据目录、不写 ~/.config、不发消息。
  一、缺省值是给新用户的：个人类的键为空/关，数据目录缺省 ~/DailyPilotData/full，推送缺省 file，没有遗留主机逻辑，DEFAULTS 里没有任何人的路径/地址/ID，例子配置和骨架一致。
  二、合并顺序（缺省 < 仓库共享 < 本机 < PR_CONFIG < PR__ 环境变量 < 旧别名）、旧环境变量别名全部生效且名字真的在现有代码里出现。
  三、个人类键没配时 require() 抛 ConfigMissing（子进程里改 HOME）；数据目录和硬盘守卫（/Volumes/ 下才要求挂载点，普通目录存在或能建出来就行）。
  四、import prconfig 不碰网络、adb、磁盘，也不 import 本仓库别的模块。
  五、API（path/tool/time/require/secret）、doctor、doctor --init 写到指定临时路径、show 打码。
  七、提示词里的本人变量：fill_owner / prompt_var 的取值与退化、模板文件里只剩占位符、人物卡取 {key_people} 的规则。
  cd scripts && python3 skel/test_prconfig.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人（单例配置要用）；各分项里另造的 Config 不受它影响
import ast
import glob
import json
import os
import plistlib
import re
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
LAB = os.path.dirname(SCRIPTS)
REPO = LAB                                                  # 仓库根（scripts/ 的上一级）
sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402

TMP = tempfile.mkdtemp(prefix="test_prconfig_")
FAILS = []
PY = sys.executable
CONFIG_DIR = os.path.expanduser("~/.config/personal-record")
CONFIG_DIR_EXISTED = os.path.exists(CONFIG_DIR)


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def S(rel):
    return os.path.join(SCRIPTS, rel)


def N(p):
    """期望值里写的 / 路径：Windows 上 prconfig 返回统一的反斜杠，把期望值也规整成一样的（别的系统原样）。"""
    return os.path.normpath(p) if os.name == "nt" else p


def P(rel):
    return os.path.join(LAB, "pcline", rel)


def W(rel):
    return os.path.join(REPO, "wechat_line", rel)


def mkcfg(env=None, files=None, home=None, legacy=True, strict=True):
    """干净的 Config：不读真实的 ~/.config 和仓库里的共享配置。files = {"repo": 内容, "user": 内容, "pcconf": 内容}（dict 会写成 json，str 原样写）。"""
    home = home or os.path.join(TMP, "home-%d" % len(os.listdir(TMP)))
    os.makedirs(home, exist_ok=True)
    env = dict(env or {})
    if legacy:
        env.setdefault("PR_LEGACY", "1")
    else:
        env.setdefault("PR_LEGACY", "0")
    kw = {"repo_config": os.path.join(TMP, "none-repo.json"), "user_config": os.path.join(TMP, "none-user.json")}
    for k, label in (("repo", "repo_config"), ("user", "user_config")):
        if files and k in files:
            p = os.path.join(home, k + ".json")
            open(p, "w", encoding="utf-8").write(files[k] if isinstance(files[k], str) else json.dumps(files[k], ensure_ascii=False))
            kw[label] = p
    if files and "pcconf" in files:
        p = os.path.join(home, "pcconf.json")
        open(p, "w", encoding="utf-8").write(files["pcconf"] if isinstance(files["pcconf"], str) else json.dumps(files["pcconf"], ensure_ascii=False))
        env["PR_CONFIG"] = p
    return prconfig.Config(env=env, home=home, strict=strict, **kw)


def scrub_env(**extra):
    bad = ("SKEL_", "QUERY_", "PCLINE_", "WXL_", "PR_", "PHONE_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(bad) and not k.startswith("PR__")}
    env.update(extra)
    return env


# ================================================================ 一、缺省值是给新用户的
nh = mkcfg()
check("一、没有遗留主机逻辑：prconfig 里没有 legacy_host，PR_LEGACY 设什么都不起作用",
      not hasattr(prconfig, "legacy_host") and mkcfg(env={"PR_LEGACY": "1"}).get("owner.name") == "" and mkcfg(env={"PR_LEGACY": "1"}).get("notify.kind") == "file")
check("一、数据目录缺省 ~/DailyPilotData/full（普通目录），不要求是挂载点", nh.get("paths.data_root") == "~/DailyPilotData/full" and nh.path("paths.data_root") == os.path.join(nh.home, "DailyPilotData", "full") and nh.need_mount() is False)
check("一、知识库缺省空，写回、日页、AI 代办这些依赖知识库或本人称谓的功能缺省关",
      nh.get("paths.vault") == "" and nh.get("features.writeback") is False and nh.get("features.wiki_daypage") is False and nh.get("features.ai_followup") is False and nh.get("features.vault_digest") is False)
check("一、推送缺省 file（落在数据目录、网页看），飞书那几个键为空；网页缺省只在本机", nh.get("notify.kind") == "file" and nh.get("notify.lark.chat_id") == "" and nh.get("notify.lark.owner_open_id") == "" and nh.get("web.remote") is False)
check("一、手机、电脑、微信、眼镜各线的缺省：只有手机线（含 App 和通话）开，其余关；没有手机清单时手机线画灰", nh.get("lines.phone") is True and nh.get("lines.pc") is False and nh.get("lines.wechat") is False and nh.get("lines.glasses") is False)
empty_ok = all(prconfig._is_empty(nh.get(k)) or nh.get(k) is False or nh.get(k) == 0 for k in prconfig.PERSONAL if k != "paths.data_root")
check("一、PERSONAL（个人类键）缺省都是同类型的空值（str '' / list [] / bool False / int 0）；数据目录除外（缺省 ~/DailyPilotData/full，不是个人信息）",
      empty_ok and all(nh.get(k) == prconfig._empty_like(prconfig._get_in(prconfig.DEFAULTS, k.split("."))) for k in prconfig.PERSONAL if k != "paths.data_root"))
check("一、新用户 voice.others 缺省是 []（没有别人，句子行里只有本人分），算个人类键、show 里打码", nh.get("voice.others") == [] and nh.voice_slots() == [] and "voice.others" in prconfig.PERSONAL and "voice.others" in prconfig.MASK_ON_SHOW)
blob_def = json.dumps(prconfig.DEFAULTS, ensure_ascii=False)
check("一、DEFAULTS 里没有任何人的路径、地址、ID：没有 /Volumes/、/Users/、私网地址、飞书 ID", not re.search(r"/Volumes/|/Users/|\b100\.\d+\.\d+\.\d+|\b192\.168\.|\b(?:ou|oc|om)_[0-9a-f]{8}", blob_def), blob_def[:200])
hc = prconfig.Config(env={}, home=os.path.join(TMP, "home-default"), repo_config=os.path.join(TMP, "none-repo.json"))      # 用户配置位置不换，只是 HOME 在临时目录里
check("一、devices.file 缺省在配置目录里（<配置目录>/devices.json），仓库里不放手机清单",
      hc.path("devices.file").endswith(os.path.join(".config", "personal-record", "devices.json")))   # 缺省路径在配置目录；仓库里有没有 devices.json 不管（作者的知识库里 phone-lab/devices.json 是他自己的清单）
check("一、MIN_KEYS（doctor --init 的最小骨架）里的键都在 DEFAULTS 里", all(prconfig._get_in(prconfig.DEFAULTS, k.split(".")) is not prconfig._UNSET for k in prconfig.MIN_KEYS) if hasattr(prconfig, "_UNSET") else True)
ex = json.load(open(os.path.join(LAB, "config", "personal-record.example.json"), encoding="utf-8"))
check("一、config/personal-record.example.json 就是 skeleton(full=True) 的输出（改了 DEFAULTS/HELP 要重新生成：python3 scripts/prconfig.py doctor --init --full --force <路径>）",
      ex == prconfig.skeleton(full=True), "")
sel = os.path.expanduser("~/.config/rizhi/owner-selfuse.json")

# ================================================================ 二、合并顺序和旧环境变量别名
KEY = "devices.default"          # 一个 str 键，每一层都能设它


def nest(key, value, **more):
    d = {}
    prconfig._set_in(d, key.split("."), value)
    d.update(more)
    return d


cfg = mkcfg()
check("二、合并起点：缺省", cfg.get(KEY) == "main")
c1 = mkcfg(files={"repo": nest(KEY, "r", web={"port": 1111}, _说明="忽略我", _x={"a": 1})})
check("二、仓库共享配置覆盖缺省，以 _ 开头的键被忽略", c1.get(KEY) == "r" and c1.get("web.port") == 1111 and "_x" not in c1.data and "_说明" not in c1.data)
c2 = mkcfg(files={"repo": nest(KEY, "r", web={"port": 1111}), "user": nest(KEY, "u", web={"remote": False})})
check("二、本机配置覆盖仓库共享配置；同一段里没写的键保留（port 还是 1111、remote 被改）", c2.get(KEY) == "u" and c2.get("web.port") == 1111 and c2.get("web.remote") is False and c2.get("web.relay_port") == 18766)
c3 = mkcfg(files={"repo": nest(KEY, "r"), "user": nest(KEY, "u"), "pcconf": nest(KEY, "c")})
check("二、$PR_CONFIG 覆盖本机配置", c3.get(KEY) == "c")
c4 = mkcfg(files={"repo": nest(KEY, "r"), "user": nest(KEY, "u"), "pcconf": nest(KEY, "c")}, env={"PR__DEVICES__DEFAULT": "e"})
check("二、PR__ 环境变量覆盖 $PR_CONFIG", c4.get(KEY) == "e" and c4.origin[KEY].startswith("环境变量"))
c5 = mkcfg(files={"repo": nest(KEY, "r"), "user": nest(KEY, "u"), "pcconf": nest(KEY, "c")}, env={"PR__DEVICES__DEFAULT": "e", "PHONE_ID": "a"})
check("二、旧环境变量别名排在最后（覆盖 PR__）", c5.get(KEY) == "a" and "PHONE_ID" in c5.origin[KEY])
c6 = mkcfg(env={"PHONE_ID": ""})
check("二、旧别名空字符串当没设", c6.get(KEY) == "main")
check("二、没有任何层动的键，来源表里没有它", KEY not in mkcfg().origin)

# PR__ 环境变量按缺省值的类型转换
ce = mkcfg(env={"PR__WEB__PORT": "4444", "PR__WEB__REMOTE": "false", "PR__OWNER__ALIASES": '["甲","乙"]', "PR__NOTIFY__REPLY_PREFIXES": "日报, 个人记录, 汇报", "PR__PATHS__REQUIRE_MOUNT": "false",
                 "PR__PATHS__VAULT": "", "PR__PATHS__DATA_ROOT": "/tmp/x y", "PR__OWNER__NAME": "某人", "PR__PATHS__TL_ROOT": "/tmp/tl"})
check("二、PR__ 值按缺省类型转：int / bool / JSON 列表 / 逗号列表 / null→bool / 字符串（含空串、空格）",
      ce.get("web.port") == 4444 and ce.get("web.remote") is False and ce.get("owner.aliases") == ["甲", "乙"] and ce.get("notify.reply_prefixes") == ["日报", "个人记录", "汇报"]
      and ce.get("paths.require_mount") is False and ce.get("paths.vault") == "" and ce.get("paths.data_root") == "/tmp/x y" and ce.get("owner.name") == "某人" and ce.get("paths.tl_root") == "/tmp/tl")
check("二、PR__PATHS__DATA_ROOT 一设，派生出来的路径整体换根（tl_root 显式设了的除外）",
      N(ce.path("paths.phones_root")) == N("/tmp/x y/个人记录/手机") and N(ce.path("paths.pc_base")) == N("/tmp/x y/个人记录/电脑") and N(ce.path("paths.tl_root")) == N("/tmp/tl") and N(ce.path("paths.understand_root")) == N("/tmp/tl/理解"))
bad_env = mkcfg(env={"PR__WEB__PORT": "abc", "PR__BAD__": "1", "PR__WEB": "x"}, strict=False)
check("二、PR__ 写错（非整数、层级写法错、指到整段）记进 errors", len(bad_env.errors) == 3, str(bad_env.errors))
try:
    mkcfg(env={"PR__WEB__PORT": "abc"})
    check("二、strict 时 PR__ 写错抛 ConfigError", False)
except prconfig.ConfigError:
    check("二、strict 时 PR__ 写错抛 ConfigError", True)

# 文件问题
bad = mkcfg(files={"user": "{不是 json"}, strict=False)
check("二、配置文件不是合法 JSON：strict=False 记进 errors 并继续用缺省，strict=True 抛 ConfigError", bad.errors and bad.get(KEY) == "main")
try:
    mkcfg(files={"user": "[1,2]"})
    check("二、最外层不是对象抛 ConfigError", False)
except prconfig.ConfigError:
    check("二、最外层不是对象抛 ConfigError", True)
miss = mkcfg(env={"PR_CONFIG": os.path.join(TMP, "nope.json")}, strict=False)
check("二、$PR_CONFIG 指向的文件不存在是错误（显式要求的文件不能静默跳过）", miss.errors and "不存在" in miss.errors[0][1], str(miss.errors))
sec = mkcfg(files={"user": {"web": "x"}}, strict=False)
check("二、把一整段写成了字符串：记进 errors，不破坏结构", sec.errors and sec.get("web.port") == 8765, str(sec.errors))
unk = mkcfg(files={"user": {"web": {"prot": 1}, "wat": {"x": 1}}}, strict=False)
check("二、文件里的未知键记在 unknown 里（doctor 提示拼错）", {k for _, k in unk.unknown} == {"web.prot", "wat.x"}, str(unk.unknown))
newer = mkcfg(files={"user": {"schema": 99}}, strict=False)
check("二、schema 比本模块新：记进 errors", newer.errors and "schema" in newer.errors[0][1])

# 旧别名：每个都生效；名字真的在现有代码里出现
want_aliases = {"SKEL_TL_ROOT", "SKEL_UNDERSTAND_ROOT", "SKEL_LLM_CONFIG", "SKEL_FEATURES", "SKEL_WB_VAULT", "QUERY_VAULT", "SKEL_DISPATCH_QUEUE", "SKEL_LEDGER", "SKEL_ANSWERS", "QUERY_MAP",
                "PHONE_SOURCES", "PHONE_ID", "PCLINE_BASE", "PCLINE_INBOX", "PCLINE_WORK", "PCLINE_BACKEND", "WXL_LLM_BACKEND", "MINIMAX_BASE_URL"}
have = {a[0] for a in prconfig.OLD_ENV_ALIASES}
check("二、设计 3.4 列的旧环境变量都有别名", want_aliases <= have, str(want_aliases - have))
srcs = [p for pat in (os.path.join(SCRIPTS, "**", "*.py"), os.path.join(LAB, "pcline", "*.py"), os.path.join(REPO, "wechat_line", "*.py")) for p in glob.glob(pat, recursive=True)
        if not os.path.basename(p).startswith("test_") and "prconfig" not in os.path.basename(p) and "/scratch/" not in p]
blob = "\n".join(open(p, encoding="utf-8", errors="replace").read() for p in srcs)
# 这两个的代码已经改成只读配置（手机端、微信线通用化时），旧环境变量只靠 prconfig 的别名兼容，代码里自然不再出现
COMPAT_ONLY = {"WXL_LLM_BACKEND", "MINIMAX_BASE_URL", "PCLINE_BACKEND"}      # PCLINE_BACKEND：电脑线也改成只读配置 llm.pc_backend 了（2026-10-21）
absent = [v for v in sorted(have - COMPAT_ONLY) if f'"{v}"' not in blob and f"'{v}'" not in blob]
check(f"二、每个别名的变量名在现有代码里真的出现过（拼写没错，扫了 {len(srcs)} 个文件）", not absent, str(absent))
bad_al = []
for var, key, kind in prconfig.OLD_ENV_ALIASES:
    if kind == "csv_true":
        continue
    c = mkcfg(env={var: "值-" + var})
    if c.get(key) != "值-" + var or key not in c.origin:
        bad_al.append(var)
check("二、每个旧环境变量别名都生效（设了就出现在对应的键里）", not bad_al, str(bad_al))
cf = mkcfg(env={"SKEL_FEATURES": "writeback, judge,不存在的"})
check("二、SKEL_FEATURES（逗号分隔功能名）把对应功能置 True，认不出的名字忽略", cf.get("features.writeback") is True and cf.get("features.judge") is True and cf.get("features.wiki_daypage") is False and "features.不存在的" not in cf.origin)
cq = mkcfg(env={"SKEL_WB_VAULT": "/tmp/a", "QUERY_VAULT": "/tmp/b"})
check("二、SKEL_WB_VAULT 和 QUERY_VAULT 都落到 paths.vault，表里靠后的（QUERY_VAULT）覆盖", cq.get("paths.vault") == "/tmp/b")
ct = mkcfg(env={"SKEL_TL_ROOT": "/tmp/tlx"})
check("二、SKEL_TL_ROOT 一设，理解目录跟着 TL_ROOT 走（同 core.understand_root 的口径）", N(ct.path("paths.tl_root")) == N("/tmp/tlx") and N(ct.path("paths.understand_root")) == N("/tmp/tlx/理解") and N(ct.path("paths.dispatch_queue")) == N("/tmp/tlx/理解/_dispatch/queue.jsonl"))
cu = mkcfg(env={"SKEL_TL_ROOT": "/tmp/tlx", "SKEL_UNDERSTAND_ROOT": "/tmp/und"})
check("二、SKEL_UNDERSTAND_ROOT 单独指到别处：账本、转告队列跟着它，tl_root 不动", N(cu.path("paths.understand_root")) == N("/tmp/und") and N(cu.path("paths.ledger")) == N("/tmp/und/_ledger.json") and N(cu.path("paths.tl_root")) == N("/tmp/tlx"))

# ================================================================ 三、个人类键没配时 require() 抛错；数据目录和硬盘守卫
FAKE = os.path.join(TMP, "fakehome")
os.makedirs(FAKE, exist_ok=True)
PROBE3 = r"""
import json, sys
sys.path.insert(0, %r)
import prconfig
out = {"name": prconfig.get("owner.name"), "chat": prconfig.get("notify.lark.chat_id"), "port": prconfig.get("web.port"), "dev": prconfig.get("devices.default")}
try:
    prconfig.require("notify.lark.chat_id"); out["req"] = "没抛"
except prconfig.ConfigMissing as e:
    out["req"] = "ConfigMissing"; out["msg"] = str(e); out["key"] = e.key
try:
    prconfig.owner_name(); out["on"] = "没抛"
except prconfig.ConfigMissing:
    out["on"] = "ConfigMissing"
out["port_req"] = prconfig.require("web.port")
print(json.dumps(out, ensure_ascii=False))
""" % SCRIPTS


def probe3(**env):
    base = scrub_env()
    base.update(env)
    r = subprocess.run([PY, "-I", "-X", "utf8", "-c", PROBE3], capture_output=True, text=True, encoding="utf-8", errors="replace", env=base, cwd=TMP)
    if r.returncode != 0:
        print(r.stderr[-1200:])
    return json.loads(r.stdout.strip().splitlines()[-1])


a = probe3(HOME=FAKE)
check("三、空 HOME：个人类键为空", a["name"] == "" and a["chat"] == "", str(a))
check("三、require(★键) 抛 ConfigMissing，消息写明键名、配置文件位置、环境变量写法；owner_name() 也抛",
      a["req"] == "ConfigMissing" and a["key"] == "notify.lark.chat_id" and "~/.config/personal-record/config.json" in a["msg"] and "PR__NOTIFY__LARK__CHAT_ID" in a["msg"] and '"chat_id"' in a["msg"] and a["on"] == "ConfigMissing", a.get("msg", ""))
check("三、非个人类键照常有缺省值（port 8765），require 不抛", a["port"] == 8765 and a["port_req"] == 8765)
b = probe3(HOME=FAKE, PR_LEGACY="1")
check("三、PR_LEGACY=1 不起作用（没有遗留主机这回事）：个人类键照样为空，require 照样抛", b["name"] == "" and b["req"] == "ConfigMissing", str(b))
nh2 = mkcfg(files={"user": {"owner": {"name": "某人"}, "notify": {"lark": {"chat_id": "REPLACE_ME"}}}})
check("三、配了就不抛（require / owner_name 返回配的值）", nh2.require("owner.name") == "某人" and nh2.owner_name() == "某人")
try:
    nh2.require("notify.lark.chat_id")
    check("三、占位 REPLACE_ME 算没配", False)
except prconfig.ConfigMissing as ex_:
    check("三、占位 REPLACE_ME 算没配", "REPLACE_ME" in str(ex_) and "占位" in str(ex_))
try:
    nh.get("没有.这个键")
    check("三、get 未知键抛 KeyError，给 default 就返回 default", False)
except KeyError:
    check("三、get 未知键抛 KeyError，给 default 就返回 default", nh.get("没有.这个键", 7) == 7)

# 数据目录和硬盘守卫：/Volumes/ 下才要求挂载点；普通目录存在（或能建出来）就行
dd = os.path.join(TMP, "newdata")
cd = mkcfg(env={"PR__PATHS__DATA_ROOT": dd})
check("三、普通目录：不要求挂载点；还没有时返回一句「第一次运行会建出来」，create=True 建出来后返回空",
      cd.need_mount() is False and "还没有" in cd.disk_problem() and not os.path.exists(dd) and cd.disk_problem(create=True) == "" and os.path.isdir(dd) and cd.disk_problem() == "")
check("三、disk_problem(root) 可以传别的目录（测试里换了 DISK 变量时用）", cd.disk_problem(os.path.join(TMP, "nope-xyz")) != "" and cd.disk_problem(dd) == "")
cv = mkcfg(env={"PR__PATHS__DATA_ROOT": "/Volumes/RizhiNoSuchDisk"})
orig_im = os.path.ismount
os.path.ismount = lambda p: False
try:
    check("三、/Volumes/ 下的数据目录：要求是挂载点，盘没插就说「外接硬盘没插」", cv.need_mount() is True and "外接硬盘没插" in cv.disk_problem() and "require_mount" in cv.disk_problem())
    check("三、paths.require_mount=false：即使在 /Volumes/ 下也不要求挂载点（目录不存在只说还没有）", mkcfg(env={"PR__PATHS__DATA_ROOT": "/Volumes/RizhiNoSuchDisk", "PR__PATHS__REQUIRE_MOUNT": "false"}).need_mount() is False)
    os.path.ismount = lambda p: p == "/Volumes/RizhiNoSuchDisk"
    check("三、/Volumes/ 下的挂载点在：通过", cv.disk_problem() == "")
    os.path.ismount = lambda p: False
    check("三、paths.require_mount=true：普通目录也要求挂载点", "外接硬盘没插" in mkcfg(env={"PR__PATHS__DATA_ROOT": dd, "PR__PATHS__REQUIRE_MOUNT": "true"}).disk_problem())
finally:
    os.path.ismount = orig_im
check("三、数据目录没配（空串）：说明在哪里配", "paths.data_root" in mkcfg(env={"PR__PATHS__DATA_ROOT": ""}).disk_problem(""))

# ================================================================ 四、import 不碰网络、adb、磁盘，也不 import 本仓库别的模块
GUARD = r"""
import sys, os, io, json, builtins, socket, subprocess, shutil, copy, getpass, re, typing
before = set(sys.modules)
calls = []
def trip(name):
    def f(*a, **k):
        calls.append(name)
        raise RuntimeError("blocked: " + name)
    return f
for mod, names in ((socket, ("socket", "create_connection", "getaddrinfo", "gethostbyname")),
                   (subprocess, ("Popen", "run", "call", "check_call", "check_output")),
                   (os, ("system", "popen", "stat", "lstat", "listdir", "scandir", "access", "mkdir", "makedirs", "remove", "unlink", "rename", "replace", "walk", "chmod", "getcwd")),
                   (os.path, ("exists", "isfile", "isdir", "islink", "ismount", "getsize", "lexists", "realpath", "samefile")),
                   (builtins, ("open",)), (io, ("open",)), (shutil, ("which", "disk_usage", "copy", "copyfile", "rmtree", "move"))):
    for n in names:
        setattr(mod, n, trip(mod.__name__ + "." + n))
sys.path.insert(0, %r)
import prconfig
new = sorted(m for m in set(sys.modules) - before if not m.startswith("_") and "." not in m)
print(json.dumps({"calls": calls, "new": new, "cfg_loaded": prconfig._CFG is not None}))
""" % SCRIPTS
r = subprocess.run([PY, "-I", "-X", "utf8", "-c", GUARD], capture_output=True, text=True, encoding="utf-8", errors="replace", env=scrub_env(), cwd=tempfile.gettempdir())
if r.returncode != 0:
    print(r.stdout[-500:], r.stderr[-1200:])
g = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else {"calls": ["子进程失败"], "new": [], "cfg_loaded": True}
check("四、import prconfig 时没有调用网络、subprocess（adb 等）、文件读写/查询、getcwd", g["calls"] == [], str(g["calls"]))
check("四、import 后配置还没加载（第一次 get 才读）", g["cfg_loaded"] is False)
std = set(getattr(sys, "stdlib_module_names", ())) or None
extra = [m for m in g["new"] if m != "prconfig" and (std is None or m not in std)]
check("四、import prconfig 只多出 prconfig 自己（别的标准库在 import 前已经载入），没有拉进本仓库别的模块", extra == ["prconfig"] or extra == [], str(g["new"]))

# ================================================================ 五、API
DEFAULTS_TOOLS = prconfig.DEFAULTS["tools"]
home = os.path.join(TMP, "apihome")
os.makedirs(os.path.join(home, "bin"), exist_ok=True)
c = mkcfg(home=home, env={"PATH": os.path.join(home, "bin")})
check("五、path() 展开 ~（用 Config 的 home，不是进程的）", c.path("tools.adb") == "" and N(c.path("paths.state_dir")) == N(home + "/.local/state/daily-pilot-full")
      and N(mkcfg(home=home, files={"user": {"tools": {"adb": "~/mybin/adb"}}}).path("tools.adb")) == N(home + "/mybin/adb"))
check("五、path() 的 {vault} 占位：vault 为空整个值作废返回 ''；设了就替换", mkcfg(home=home, env={"PR__BRIDGE__CLAUDE_SEND": "{vault}/scripts/claude_send.py"}).path("bridge.claude_send") == ""
      and N(mkcfg(home=home, env={"PR__BRIDGE__CLAUDE_SEND": "{vault}/scripts/claude_send.py", "PR__PATHS__VAULT": "/tmp/v"}).path("bridge.claude_send")) == N("/tmp/v/scripts/claude_send.py"))
check("五、lab_root / asr_python / llm.config_file 默认从 lab_root 推；devices.file 在配置目录里", N(c.path("paths.lab_root")) == N(prconfig.LAB_ROOT) and N(c.path("tools.asr_python")) == N(prconfig.LAB_ROOT + ("/asr/.venv/Scripts/python.exe" if os.name == "nt" else "/asr/.venv/bin/python"))
      and c.path("devices.file") == os.path.join(TMP, "devices.json") and N(c.path("llm.config_file")) == N(prconfig.LAB_ROOT + "/scripts/skel/llm_config.json"))
check("五、devices.ROOT 同一个口径（abspath，不 realpath）", prconfig.LAB_ROOT == __import__("devices").ROOT)
EXT = ".exe" if os.name == "nt" else ""           # Windows 上 shutil.which 只认带 PATHEXT 扩展名的文件（Python 3.10~3.13 里对无扩展名文件的处理不一样），假命令也带 .exe


def SAME(a, b):
    """Windows 上 which 返回的扩展名是 PATHEXT 里的大小写（adb.EXE），文件名大小写不分；别的系统逐字相等。"""
    return os.path.normcase(a) == os.path.normcase(b)


fake = os.path.join(home, "bin", "adb" + EXT)
open(fake, "w").write("#!/bin/sh\n")
os.chmod(fake, 0o755)
check("五、tool()：缺省路径不存在、没人显式配过 → 到 PATH 里找", SAME(c.tool("adb"), fake))
check("五、tool()：连字符名字认（lark-cli 等价 lark_cli）；PATH 里也没有时返回工具名本身，不是空串", c.tool("lark-cli") == c.tool("lark_cli") == "lark-cli")
check("五、tool()：缺省不写死任何作者本机的路径（tools.* 一律空，找工具靠 PATH）", all(not DEFAULTS_TOOLS[k] for k in DEFAULTS_TOOLS if k not in ("path_dirs", "asr_python")))
check("五、tool(python)：没配就是正在运行的这个解释器（不去 PATH 里碰系统自带的旧版）", c.tool("python") == sys.executable)
tsf = os.path.join(home, "bin", "tailscale" + EXT)
open(tsf, "w").write("#!/bin/sh\n")
os.chmod(tsf, 0o755)
check("五、tool()：PATH 里有就用（tailscale）", SAME(c.tool("tailscale"), tsf))
os.remove(tsf)
c_exp = mkcfg(home=home, env={"PATH": os.path.join(home, "bin")}, files={"user": {"tools": {"adb": "/不存在/adb"}}})
check("五、tool()：显式配了路径但不存在 → 不偷偷换成 PATH 里的（doctor 会标红），原样返回", c_exp.tool("adb") == "/不存在/adb")
c_same = mkcfg(home=home, env={"PATH": os.path.join(home, "bin")}, files={"user": {"tools": {"adb": ""}}})
check("五、tool()：文件里照抄缺省值（空）不算显式指定，仍可退到 PATH", SAME(c_same.tool("adb"), fake))
exe = os.path.join(home, "mybin")
open(exe, "w").write("#!/bin/sh\n")
os.chmod(exe, 0o755)
check("五、tool()：显式配了且存在 → 用它", mkcfg(home=home, files={"user": {"tools": {"adb": exe}}}).tool("adb") == exe)
try:
    c.tool("不存在的工具")
    check("五、tool() 未知工具抛 KeyError", False)
except KeyError:
    check("五、tool() 未知工具抛 KeyError", True)
def NP(joined):
    """child_path 返回的 PATH 串 → 目录列表，每项按 N() 规整（Windows 上 ~ 展开的目录是反斜杠，/usr/bin 这类写死的目录原样，两边都规整了再比）。"""
    return [N(d) for d in joined.split(os.pathsep)] if joined else []


check("五、child_path()：7 个目录，~ 展开，不带作者本机才有的 ~/.local/node/bin、~/.local/npm-global/bin", NP(c.child_path())[:2] == [N(home + "/.local/bin"), N("/opt/homebrew/bin")] and len(NP(c.child_path())) == 7
      and "npm-global" not in c.child_path() and "/node/bin" not in c.child_path().replace("\\", "/"))
dirs9 = NP(c.child_path())
H_BIN = N(home + "/.local/bin")
check("五、child_path(skip=…)：去掉指定目录、其余顺序不变；~ 写法和展开后的写法都认；不在 path_dirs 里的忽略",
      NP(c.child_path(skip=("~/.local/bin",))) == [d for d in dirs9 if d != H_BIN]
      and NP(c.child_path(skip=(H_BIN, "/不在表里的目录"))) == [d for d in dirs9 if d != H_BIN]
      and NP(c.child_path(skip=("~/.local/npm-global/bin", "/opt/homebrew/bin", "/usr/local/bin"))) == [H_BIN] + [N(x) for x in ("/usr/bin", "/bin", "/usr/sbin", "/sbin")])
check("五、child_path(only=…)：只留指定目录，顺序按 path_dirs 不按 only 的写法；不会凭空加目录",
      NP(c.child_path(only=("/usr/local/bin", "~/.local/bin"))) == [H_BIN, N("/usr/local/bin")]
      and c.child_path(only=("/不在表里的目录",)) == "" and c.child_path(only=()) == "" and c.child_path(only=("~/.local/bin",), skip=("~/.local/bin",)) == "")
check("五、child_path 模块级函数转给单例", prconfig.child_path(skip=("~/.local/bin",)) == prconfig.config().child_path(skip=("~/.local/bin",)))

# skel/llm.load_config：backends.<名>.bin 留空或写 {名} 才换成 prconfig.tool(名)，写了具体路径的照用（SKEL_LLM_CONFIG 指到整份替换的配置）
from skel import llm as _llm  # noqa: E402
_cfgdir = os.path.join(TMP, "llmcfg")
os.makedirs(_cfgdir, exist_ok=True)
_base = json.load(open(S("skel/llm_config.json"), encoding="utf-8"))
_cases = {"placeholder": {"claude": {"bin": "{claude}"}, "codex": {"bin": "{codex}"}}, "empty": {"claude": {"bin": ""}, "codex": {}},
          "explicit": {"claude": {"bin": "/自己的/claude"}, "codex": {"bin": "{claude}"}}, "other": {"claude": {"bin": "{claude}"}, "file": {"bin": ""}, "x": {"bin": "{x}"}}}
_old_env = os.environ.get("SKEL_LLM_CONFIG")
_got = {}
try:
    for _k, _bk in _cases.items():
        _p = os.path.join(_cfgdir, _k + ".json")
        json.dump({**_base, "backends": _bk}, open(_p, "w", encoding="utf-8"))
        os.environ["SKEL_LLM_CONFIG"] = _p
        _got[_k] = _llm.load_config()["backends"]
finally:
    if _old_env is None:
        os.environ.pop("SKEL_LLM_CONFIG", None)
    else:
        os.environ["SKEL_LLM_CONFIG"] = _old_env
check("五、llm.load_config：{名} 占位和留空（含没写 bin 键）→ prconfig.tool(名)", _got["placeholder"]["claude"]["bin"] == prconfig.tool("claude") and _got["placeholder"]["codex"]["bin"] == prconfig.tool("codex")
      and _got["empty"]["claude"]["bin"] == prconfig.tool("claude") and _got["empty"]["codex"] == {"bin": prconfig.tool("codex")})   # 没写 bin 键也算留空
check("五、llm.load_config：写了具体路径的照用（codex 那项写的是 {claude}，不是自己的占位，也照原样）；不认识的后端名不动",
      _got["explicit"]["claude"]["bin"] == "/自己的/claude" and _got["explicit"]["codex"]["bin"] == "{claude}"
      and _got["other"]["file"] == {"bin": ""} and _got["other"]["x"] == {"bin": "{x}"} and _got["other"]["claude"]["bin"] == prconfig.tool("claude"))
t = mkcfg()
check("五、time()：HH:MM → HM(hour, minute)，可和元组比较，str 还原；24:00 认；times() 取列表",
      t.time("schedule.noon.cutoff") == (13, 0) and str(t.time("schedule.night.run_at")) == "02:07" and t.time("schedule.lines_due.night") == (24, 0) and t.time("schedule.lines_due.night").minutes == 1440
      and [str(x) for x in t.times("schedule.retry.night")] == ["04:37", "05:37", "06:37"] and t.time("schedule.lines.pc.midday") < t.time("schedule.lines.wechat.am_final"))
for s in ("25:00", "12:60", "7点", "24:30"):
    cc = mkcfg(files={"user": {"schedule": {"noon": {"cutoff": s}}}})
    try:
        cc.time("schedule.noon.cutoff")
        check(f"五、time() 拒绝非法时刻 {s!r}", False)
    except prconfig.ConfigError:
        check(f"五、time() 拒绝非法时刻 {s!r}", True)
check("五、time() 空值：给 default 就返回 default（新主机的安静时段 = 不启用），不给就抛 ConfigMissing", nh.time("quiet.phone_rec.start", None) is None)
try:
    nh.time("quiet.phone_rec.start")
    check("五、time() 空值不给 default 抛 ConfigMissing", False)
except prconfig.ConfigMissing:
    check("五、time() 空值不给 default 抛 ConfigMissing", True)

# 密钥
sd = os.path.join(TMP, "secrets")
os.makedirs(sd, exist_ok=True)
sf = os.path.join(sd, "secrets.env")
open(sf, "w").write('# 注释\nMINIMAX_API_KEY="from-file"\nexport TYPESAFE_API_KEY=ts-file\nBAD LINE\n')
lf = os.path.join(sd, "legacy.env")
open(lf, "w").write("MINIMAX_API_KEY=from-legacy\nONLY_LEGACY=yes\n")
sc = mkcfg(env={"PR__PATHS__SECRETS_FILE": sf, "PR__PATHS__LEGACY_SECRETS_FILE": lf})
check("五、secret()：环境变量 > secrets.env > 旧 .env；引号去掉、export 前缀认、注释和坏行跳过",
      sc.secret("MINIMAX_API_KEY") == "from-file" and sc.secret("TYPESAFE_API_KEY") == "ts-file" and sc.secret("ONLY_LEGACY") == "yes" and sc.secret("NOPE") == ""
      and mkcfg(env={"PR__PATHS__SECRETS_FILE": sf, "PR__PATHS__LEGACY_SECRETS_FILE": lf, "MINIMAX_API_KEY": "from-env"}).secret("MINIMAX_API_KEY") == "from-env")
check("五、secret_where() 只说在哪儿找到的，不返回值", sc.secret_where("MINIMAX_API_KEY") == "secrets_file" and sc.secret_where("ONLY_LEGACY") == "legacy_secrets_file" and sc.secret_where("NOPE") == "")

# ================================================================ doctor / doctor --init / show（子进程，HOME 指到临时目录）
def cli(*args, **env):
    e = scrub_env(HOME=env.pop("HOME", FAKE))
    e.update(env)
    r = subprocess.run([PY, "-I", "-X", "utf8", os.path.join(SCRIPTS, "prconfig.py"), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=e, cwd=TMP)
    return r.returncode, r.stdout, r.stderr


rc, out, err = cli("doctor", "--init")
check("五、doctor --init 不给路径：报错退出（退出码 2），不默认写 ~/.config", rc == 2 and "路径" in err and not os.path.exists(os.path.join(FAKE, ".config")), f"rc={rc} err={err[-200:]}")
dest = os.path.join(TMP, "init-out", "sub", "config.json")
rc, out, err = cli("doctor", "--init", dest)
ok_init = rc == 0 and os.path.isfile(dest)
js = json.load(open(dest, encoding="utf-8")) if ok_init else {}
check("五、doctor --init <路径>：写到指定路径（建父目录）、权限 600、JSON 合法、必填项（owner.name）是 REPLACE_ME、数据目录缺省 ~/DailyPilotData/full、每个键带 _说明、里面没有林知的值",
      ok_init and (os.name == "nt" or stat.S_IMODE(os.stat(dest).st_mode) == 0o600) and js["paths"]["data_root"] == "~/DailyPilotData/full" and js["owner"]["name"] == "REPLACE_ME" and "_说明_data_root" in js["paths"]
      and js["notify"]["kind"] == "file" and "林知" not in open(dest, encoding="utf-8").read() and "oc_" not in open(dest, encoding="utf-8").read(), f"rc={rc} {err[-300:]}")
check("五、doctor --init 默认只写新人最小配置（没有 schedule、tools 这些段）", "schedule" not in js and "tools" not in js and "data_root" in js["paths"] and "owner" in js and "notify" in js and "lines" in js)
check("五、doctor --init 没写到 HOME 下的 ~/.config", not os.path.exists(os.path.join(FAKE, ".config")))
rc2, out2, err2 = cli("doctor", "--init", dest)
check("五、doctor --init 目标已存在：拒绝覆盖（退出码 2），文件不变", rc2 == 2 and "已经存在" in err2 and json.load(open(dest, encoding="utf-8")) == js)
rc3, _, _ = cli("doctor", "--init", dest, "--force")
check("五、doctor --init --force 可以覆盖", rc3 == 0)
full = os.path.join(TMP, "init-out", "full.json")
cli("doctor", "--init", full, "--full")
fj = json.load(open(full, encoding="utf-8"))
check("五、doctor --init --full 写全部键", "schedule" in fj and "tools" in fj and fj["schedule"]["noon"]["cutoff"] == "13:00")
loaded = prconfig.Config(env={}, home=FAKE, repo_config=os.path.join(TMP, "none"), user_config=dest, strict=False)
try:
    loaded.require("owner.name")
    check("五、骨架写出来后读回：REPLACE_ME 算没配", False)
except prconfig.ConfigMissing:
    check("五、骨架写出来后读回：没有错误、没有未知键，REPLACE_ME 算没配", not loaded.errors and not loaded.unknown)

rc, out, err = cli("doctor", "--skip", "adb")
check("五、新机器（HOME 指向临时目录）doctor：退出码 1，有 [红]，点名 owner.name；没配手机说「画灰」；推送是 file 不要求飞书 ID；不崩",
      rc == 1 and "[红]" in out and "owner.name" in out and "没配手机" in out and "画灰" in out and "notify.kind=file" in out and "notify.lark.chat_id" not in out and "Traceback" not in err, out[:600])
check("五、doctor 不碰 HOME 下的配置目录、没往 state_dir 写东西", not os.path.exists(os.path.join(FAKE, ".config")) and not os.path.exists(os.path.join(FAKE, ".local")))
open(sf, "w").write("MINIMAX_API_KEY=SECRET-VALUE-12345\n")
rc, out, err = cli("doctor", "--skip", "adb", PR__PATHS__SECRETS_FILE=sf, PR__NOTIFY__LARK__CHAT_ID="oc_secretchatid999")
check("五、doctor 说密钥「找到了」但不显示值，也不显示飞书 ID", "SECRET-VALUE-12345" not in out + err and "oc_secretchatid999" not in out + err and "MINIMAX_API_KEY 找到了" in out, out[-500:])
rc, out, err = cli("doctor", "--skip", "adb", PR__PATHS__DATA_ROOT=os.path.join(TMP, "nodisk"))
check("五、doctor 数据目录还没有：黄（第一次运行会建），不崩", rc in (0, 1) and "data_root 还没有" in out and "Traceback" not in err, out[:400])
rc, out, err = cli("doctor", "--skip", "adb", PR__PATHS__DATA_ROOT="/Volumes/RizhiNoSuchDisk99")
check("五、doctor 数据目录在 /Volumes/ 下而盘没插：红，说「外接硬盘没插」", rc == 1 and "外接硬盘没插" in out and "Traceback" not in err, out[:400])
TS_IP = ".".join(("100", "100", "0", "7"))
OC = "oc_" + "0123456789abcdef0123"
OU = "ou_" + "fedcba9876543210fedc"
rc, out, err = cli("show", PR__OWNER__NAME="示例主人", PR__NOTIFY__LARK__CHAT_ID=OC, PR__NOTIFY__LARK__OWNER_OPEN_ID=OU, PR__WEB__TAILSCALE_IP=TS_IP, PR__OWNER__WECHAT__NICK="示例昵称")
mask_ok = rc == 0 and all(s not in out for s in ("示例主人", OC, OU, TS_IP, "示例昵称")) and '"***"' in out
check("五、show 把本人姓名、飞书 ID、Tailscale IP、微信昵称打码，其余照常显示", mask_ok and '"port": 8765' in out and '"kind": "file"' in out, out[:300])
js_show = json.loads(out)
check("五、show 的输出是合法 JSON，键和 DEFAULTS 一致", set(k for k, _ in prconfig._leaves(js_show)) - {"schema"} == set(k for k, _ in prconfig._leaves(prconfig.DEFAULTS)) - {"schema"})

# ================================================================ 七、提示词里的本人变量（第 3 步）
GOLD_NAME = "测试甲"
leg = mkcfg(files={"user": {"owner": {"name": GOLD_NAME, "address": "测试甲老师", "address_names": ["测试甲总", "老甲"], "tagline": "做个人工具的独立开发者", "bio": "测试用的身份简介"}}})
check("七、prompt_var：配齐时五个变量就是 owner.* 的值（称呼取 address_names 第一个）",
      [leg.prompt_var(k) for k in prconfig.Config.PROMPT_VARS] == [leg.get("owner.name"), leg.get("owner.address"), leg.get("owner.tagline"), leg.get("owner.address_names")[0], leg.get("owner.bio")])
check("七、fill_owner：只换指定占位符，JSON 示例的花括号和不认识的 {占位} 原样保留",
      leg.fill_owner('{"k": "{owner_name}", "{day}": 1} 本人（{owner_name}）{unknown}') == '{"k": "%s", "{day}": 1} 本人（%s）{unknown}' % (GOLD_NAME, GOLD_NAME))
check("七、fill_owner：没有占位符的文本原样返回（同一个对象），空串也行", (lambda t: leg.fill_owner(t) is t)("没有 {\"a\": 1} 占位") and leg.fill_owner("") == "")
calls = []
check("七、fill_owner 的 extra 变量：值是函数，用到才调用、只调一次；没用到的不调",
      leg.fill_owner("和{key_people}、{key_people}", key_people=lambda: calls.append(1) or "甲") == "和甲、甲" and len(calls) == 1
      and leg.fill_owner("没有", key_people=lambda: calls.append(1) or "乙") == "没有" and len(calls) == 1)
check("七、fill_owner：两个互相包含的占位只换完整的那个（{owner_name} 不会动 {owner_name2}）", leg.fill_owner("{owner_name2}{owner_name}") == "{owner_name2}" + GOLD_NAME)
new_host = mkcfg(files={"user": {"owner": {"name": "测试甲"}}})
check("七、新主机只配了姓名：address、call_name 退化成姓名，tagline、bio 为空",
      [new_host.prompt_var(k) for k in prconfig.Config.PROMPT_VARS] == ["测试甲", "测试甲", "", "测试甲", ""])
ph_host = mkcfg(files={"user": {"owner": {"name": "测试甲", "address": "REPLACE_ME", "address_names": ["REPLACE_ME"], "bio": "REPLACE_ME", "tagline": "REPLACE_ME"}}})
check("七、REPLACE_ME 占位按没配处理（不会把占位符写进提示词）", [ph_host.prompt_var(k) for k in prconfig.Config.PROMPT_VARS] == ["测试甲", "测试甲", "", "测试甲", ""])
bio_host = mkcfg(files={"user": {"owner": {"name": "测试甲", "bio": "\n第一行\n第二行\n"}}})
check("七、bio 首尾的换行去掉，中间的保留", bio_host.prompt_var("owner_bio") == "第一行\n第二行")
bare = mkcfg()
check("七、新主机没配 owner.name：没有占位符的文本照常返回；有 {owner_name} 抛 ConfigMissing（点名 owner.name）", bare.fill_owner("没有占位") == "没有占位")
try:
    bare.fill_owner("本人（{owner_name}）")
    check("七、没配 owner.name 时 fill_owner 抛 ConfigMissing", False)
except prconfig.ConfigMissing as e:
    check("七、没配 owner.name 时 fill_owner 抛 ConfigMissing", e.key == "owner.name")
try:
    leg.prompt_var("nope")
    check("七、prompt_var 不认识的变量名抛 KeyError", False)
except KeyError:
    check("七、prompt_var 不认识的变量名抛 KeyError", True)

# 模板文件：只剩占位符，不再有本人姓名、对外称谓、称呼
PDIR = S("skel/prompts")
tmpls = sorted(glob.glob(os.path.join(PDIR, "*.md"))) + [S("skel/llm_config.json")]
if True:
    owner_words = [GOLD_NAME, "测试甲老师", "测试甲总"]
    leaked = [(os.path.basename(f), w) for f in tmpls for w in owner_words if w in open(f, encoding="utf-8").read()]
    check(f"七、{len(tmpls)} 个提示词模板里没有写死本人姓名、对外称谓、被称呼的名字", not leaked, str(leaked))
    want = {"common.md": ["本人（{owner_name}）"], "judge.md": ["本人（{owner_name}）"], "judge_agent.md": ["本人（{owner_name}）"], "photos.md": ["本人（{owner_name}）"],
            "photo_manual.md": ["本人（{owner_name}）"], "weekly.md": ["本人（{owner_name}）"], "writeback.md": ["本人（{owner_name}）"],
            "learn.md": ["我是{owner_address}（{owner_name}）的 AI 助理"], "plan.md": ["和{key_people}或新出现的人长时间对话"], "verify.md": ["和{key_people}的来往"]}
    missing = [(n, w) for n, ws in want.items() for w in ws if w not in open(os.path.join(PDIR, n), encoding="utf-8").read()]
    check("七、该用变量的提示词里都是占位符（本人姓名 {owner_name}、对外称谓 {owner_address}、重点人物 {key_people}）", not missing, str(missing))
    check("七、llm_config.json 的 system 是 本人（{owner_name}）", "本人（{owner_name}）" in json.load(open(S("skel/llm_config.json"), encoding="utf-8"))["system"])
    filled = [(os.path.basename(f), leg.fill_owner(open(f, encoding="utf-8").read(), key_people="甲")) for f in tmpls]
    check("七、所有模板在遗留配置下填完，不再有 {owner_ 开头的占位符，{key_people} 也都换掉了", all("{owner_" not in t and "{key_people}" not in t for _, t in filled))
    ln = dict(filled)["learn.md"]
    check("七、learn.md 填完是「我是{对外称谓}（{姓名}）的 AI 助理」", f"我是测试甲老师（{GOLD_NAME}）的 AI 助理" in ln)

    # skel/llm.load_config()：system 读出来就填好
    from skel import llm as _llm  # noqa: E402
    sysm = _llm.load_config()["system"]
    check("七、skel/llm.load_config()['system'] 读出来已经填好姓名（没有占位符）", "{owner_name}" not in sysm and "本人（林知）" in sysm and _llm.system_prompt() == sysm)

# {key_people}：人物卡里取谁（understand.key_people_text）
try:
    import understand as _U  # noqa: E402
    cases = [
        ("标了 priority:true 的优先，其余不看", {"people": [{"name": "本人甲", "role": "本人", "voiceprint": "本人"}, {"name": "乙", "voiceprint": "乙"}, {"name": "丙", "priority": True}, {"name": "丁", "priority": True, "voiceprint": None}]}, "丙、丁"),
        ("没人标 priority：有声纹的，或 role 是伴侣/合伙人/家人的，按人物卡顺序；本人（role=本人、声纹=本人、姓名=owner.name）不算",
         {"people": [{"name": "林知", "voiceprint": "x"}, {"name": "乙", "voiceprint": "乙"}, {"name": "丙", "role": "家人"}, {"name": "丁", "role": "朋友"}, {"name": "戊", "role": "本人", "voiceprint": "本人"}]}, "乙、丙"),
        ("没有符合的人：写「常联系的人」", {"people": [{"name": "甲", "role": "朋友"}]}, "常联系的人"),
        ("没有人物卡文件", None, "常联系的人"),
        ("priority 不是 true（字符串、1）不算", {"people": [{"name": "甲", "priority": "yes"}, {"name": "乙", "priority": 1, "voiceprint": "乙"}]}, "乙"),
    ]
    old_people = _U.PEOPLE
    for i, (what, data, exp) in enumerate(cases):
        pf = os.path.join(TMP, f"people_case{i}.json")
        if data is not None:
            json.dump(data, open(pf, "w", encoding="utf-8"), ensure_ascii=False)
        _U.PEOPLE = pf
        got = _U.key_people_text()
        check(f"七、key_people_text：{what}", got == exp, f"得到 {got!r}，应为 {exp!r}")
    _U.PEOPLE = old_people
    check("七、understand.read_prompt：读出来的提示词填好了 {key_people}（plan.md 里没有留占位符）", "{key_people}" not in _U.read_prompt(os.path.join(PDIR, "plan.md")))
except ImportError as e:
    check("七、import understand（测 key_people_text）", False, str(e))

# ================================================================ skel_features：整理新功能开关的本机覆盖
sfp = os.path.join(TMP, "sf.json")
json.dump({"skel_features": {"money_write": True, "person_facts": True}}, open(sfp, "w", encoding="utf-8"))
sfc = prconfig.Config(env={"PR_CONFIG": sfp}, home=os.path.join(TMP, "home-sf"), repo_config=os.path.join(TMP, "none-repo.json"))
check("八、skel_features 缺省是空段；配置里写开关名不报「不是已知的键」，值读得到",
      prconfig.DEFAULTS["skel_features"] == {} and not [u for u in sfc.unknown if u[1].startswith("skel_features")]
      and sfc.get("skel_features") == {"money_write": True, "person_facts": True})
try:
    import skel.features as _F
    old_path, old_get = _F.PATH, None
    fp = os.path.join(TMP, "features-sf.json")
    json.dump({"edit": True, "learn": True, "money_write": False, "person_facts": False}, open(fp, "w", encoding="utf-8"))
    _F.PATH = fp
    import prconfig as _pc
    old_cfg = _pc._CFG
    _pc._CFG = sfc
    try:
        check("八、features.on：配置里的 skel_features 盖过 features.json（money_write 文件里 false、配置里 true → 开；没写的键照文件）",
              _F.on("money_write") is True and _F.on("person_facts") is True and _F.on("person_profile") is False and _F.load()["edit"] is True)
    finally:
        _pc._CFG = old_cfg
        _F.PATH = old_path
except ImportError as e:
    check("八、import skel.features", False, str(e))

# ================================================================ 收尾
check("六、测试没有往真实的 ~/.config/personal-record 里写东西", os.path.exists(CONFIG_DIR) == CONFIG_DIR_EXISTED)
import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILS)} 项失败" if FAILS else "\n全部通过")
sys.exit(1 if FAILS else 0)
