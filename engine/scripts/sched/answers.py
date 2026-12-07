"""answers：`daily-pilot full setup` 的实现——把「AI 问了本人几件事得到的答案」写成配置。

流程：AI 先问人（怎么称呼、数据放哪、装哪几条线、推送到哪、转文字的 key），把答案写成一个 JSON，再一次性调
`daily-pilot full setup --answers answers.json`。也可以 `--interactive` 让本人直接在终端里答。

写哪：
  配置      $PR_CONFIG（设了的话）或 ~/.config/personal-record/config.json   （--config-path 可指定）
  密钥      paths.secrets_file（缺省 ~/.config/personal-record/secrets.env，权限 600）——密钥只进这里，不进 config.json，不在屏幕上显示
  手机清单  配置同目录的 devices.json（答案里有 devices 才写），并把 devices.file 指过去
已有的配置文件按「合并」处理：答案里没提到的键保持原样，改之前把旧文件备份成 .bak。重复跑同一份答案，结果不变。
"""
from __future__ import annotations

import copy
import getpass
import json
import os
import re
import sys

import portable
from .jobs import parse_hm

LINE_KEYS = ("phone", "app", "glasses", "pc", "wechat", "calls")
NOTIFY_KINDS = ("file", "lark", "none")
LLM_AUTH = ("login", "env", "claude-settings-env")
PLACEHOLDER = "REPLACE_ME"

# 答案字段表：(字段, 必填吗, 说明, 缺省)。--help 和 config/answers.example.json 都从这里生成，改这里一处。
FIELDS = [
    ("owner_name", "可选", "怎么称呼本人，会写进所有发给模型的提示词（例：林知）；不写也没有已配的称呼时，取系统用户名并在结果里告诉你", "系统用户名"),
    ("owner_aliases", "可选", "本人的自称、别名列表，整理时用来把本人从「别人」里剔出来（例：[\"小林\"]）", "[]"),
    ("owner_address", "可选", "对外称谓（例：林老师），只用于 AI 代办替本人联系别人时的自我介绍；空 = 不做 AI 代办", "空"),
    ("data_dir", "可选", "数据放哪：录音、转写、整理结果、日志都在这个目录下；普通目录即可，不要求是外接硬盘", "~/DailyPilotData/full"),
    ("lines", "可选", "装哪几条线：phone 手机、app 手机端 App、glasses 眼镜、pc 电脑、wechat 微信、calls 通话录音总结；没列的关掉", "[\"phone\", \"app\", \"calls\"]"),
    ("notify", "可选", "推送到哪：{\"kind\": \"file\"|\"lark\"|\"none\", \"lark\": {\"profile\", \"chat_id\", \"owner_open_id\"}}；"
                      "file 只存本机不外发，lark 发飞书（三个 lark 字段必填）", "{\"kind\": \"file\"}"),
    ("asr_api_key", "可选", "转文字（语音识别）的 key，写进 secrets.env，不进 config.json（变量名取配置的 asr.env_key，缺省 MINIMAX_API_KEY）", "不写"),
    ("secrets", "可选", "别的密钥 {\"变量名\": \"值\"}，同样只写进 secrets.env", "{}"),
    ("llm_auth", "可选", "claude 命令行怎么认证：login 订阅登录；env 用环境变量里的 ANTHROPIC_*；claude-settings-env 抄 ~/.claude/settings.json 的 env 块", "login"),
    ("devices", "可选", "手机清单 {\"main\": {\"name\", \"label\", \"usb\", \"ts_ip\", \"lan\", \"size\", \"suffix\"}}，写成 devices.json；"
                       "label 会成为数据目录里的文件夹名，起好别改", "不写"),
    ("default_device", "可选", "默认用 devices 里的哪一台", "main"),
    ("vault", "可选", "知识库（Obsidian）目录，要把决定、待办写回人物页/项目页才填；没有就留空", "空"),
    ("web_remote", "可选", "true = 本地网页另绑 Tailscale 地址，手机也能打开；false = 只在本机", "false"),
    ("schedule", "可选", "覆盖定时时刻，结构同配置里的 schedule 节（例：{\"noon\": {\"run_at\": \"13:00\"}}）。这些时刻互相咬合，不熟别改，改完跑 doctor 看", "不写"),
    ("python", "可选", "定时任务用的 python 解释器路径；不写 = 运行 setup 的这个（把它的完整路径写进配置 tools.python，定时任务、体检、电脑线用同一个）", "运行 setup 的 python"),
    ("label_prefix", "可选", "定时任务标签前缀（macOS）和任务文件夹名（Windows）", "app.dailypilot.full"),
    ("config", "可选", "直接写进 config.json 的任意键（嵌套或点号写法都行，键必须是 prconfig 认识的），用来覆盖上面没有的设置", "{}"),
]

EXAMPLE = {
    "_说明": "setup --answers 用的答案样例（虚构人物）。字段都可以不写（不写称呼就取系统用户名），其余不写就用缺省。密钥只写进 secrets.env。字段说明：daily-pilot full setup --help（Windows 用 daily-pilot full setup --help）",
    "owner_name": "林知",
    "owner_aliases": ["小林"],
    "owner_address": "",
    "data_dir": "~/DailyPilotData/full",
    "lines": ["phone", "app", "calls"],
    "notify": {"kind": "file"},
    "asr_api_key": "REPLACE_ME",
    "llm_auth": "login",
    "devices": {"main": {"name": "我的手机", "label": "REPLACE_ME-机型名", "usb": "REPLACE_ME", "ts_ip": "", "lan": None, "size": [1080, 2400], "suffix": "_main"}},
    "default_device": "main",
    "vault": "",
    "web_remote": False,
}


class AnswersError(Exception):
    """答案不合格。args[0] 是问题列表。"""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("；".join(self.problems))


def help_text() -> str:
    lines = ["答案 JSON 的字段（都可以不写，不写就用缺省；样例见 config/answers.example.json，或 setup --print-example）：", ""]
    for name, need, desc, default in FIELDS:
        lines.append(f"  {name:<15}[{need}] {desc}")
        lines.append(f"  {'':<15}缺省：{default}")
    return "\n".join(lines)


# ============================================================================ 小工具
def _deep_merge(dst: dict, src: dict) -> dict:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def _set(d: dict, dotted: str, value) -> None:
    parts = dotted.split(".")
    for p in parts[:-1]:
        nxt = d.get(p)
        if not isinstance(nxt, dict):
            nxt = d[p] = {}
        d = nxt
    d[parts[-1]] = value


def _has(d: dict, parts) -> bool:
    for p in parts:
        if not isinstance(d, dict) or p not in d:
            return False
        d = d[p]
    return True


def _expand_dotted(obj: dict) -> dict:
    """{"web.port": 1, "schedule": {"noon.run_at": "13:00"}} → 嵌套写法。"""
    out: dict = {}
    for k, v in obj.items():
        if isinstance(v, dict):
            v = _expand_dotted(v)
        if "." in k:
            tmp: dict = {}
            _set(tmp, k, v)
            _deep_merge(out, tmp)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _check_against_defaults(obj: dict, defaults: dict, where: str, problems: list, prefix: str = "") -> None:
    """obj 里的键必须在 DEFAULTS 里有（拼错了写进配置也不会生效，还会被 doctor 报「不是已知的键」）；时刻字符串必须是 HH:MM。"""
    for k, v in obj.items():
        if k.startswith("_"):
            continue
        key = prefix + k
        if not isinstance(defaults, dict) or k not in defaults:
            problems.append(f"{where} 里的 {key} 不是已知的配置键（拼错了？）")
            continue
        if isinstance(v, dict):
            if not isinstance(defaults[k], dict):
                problems.append(f"{where} 里的 {key} 应该是一个值，不是一段配置")
            else:
                _check_against_defaults(v, defaults[k], where, problems, key + ".")
        elif isinstance(defaults[k], dict):
            problems.append(f"{where} 里的 {key} 应该是一段配置（含子键），不是单个值")
        elif key.startswith(("schedule.", "quiet.")):
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, str) and x.strip():
                    try:
                        parse_hm(x, key)
                    except ValueError:
                        problems.append(f"{where} 里的 {key} 不是 HH:MM 格式的时刻：{x!r}")


def read_json_file(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ============================================================================ 答案 → 配置
def build(answers: dict, existing: dict, defaults: dict, *, env_key: str = "MINIMAX_API_KEY", default_owner: str = "", default_python: str = "") -> dict:
    """纯函数：答案 + 现有配置（dict）→ {config, secrets, devices, notes}。不碰磁盘。
    default_owner：答案和现有配置都没有称呼时用它（系统用户名）；default_python：没有 tools.python 时写进去的解释器（运行 setup 的这个）。
    答案不合格抛 AnswersError（一次列出全部问题）。"""
    problems: list = []
    notes: list = []
    known = {n for n, *_ in FIELDS} | {"_说明"}
    for k in answers:
        if k not in known:
            problems.append(f"答案里有不认识的字段 {k!r}（可用：{', '.join(n for n, *_ in FIELDS)}）")
    cfg = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    cfg.setdefault("schema", defaults.get("schema", 1))
    secrets: dict = {}

    def s(name):
        v = answers.get(name)
        if v is None:
            return None
        if not isinstance(v, str):
            problems.append(f"{name} 应该是文字")
            return None
        return v.strip()

    name = s("owner_name")
    if name is not None:
        if not name or "REPLACE_ME" in name:
            problems.append("owner_name 不能是空的或还是占位 REPLACE_ME")
        else:
            _set(cfg, "owner.name", name)
    elif default_owner and not str((cfg.get("owner") or {}).get("name") or "").strip():       # 答案没给、现有配置里也没有：取系统用户名，不让 doctor 之后才报红
        _set(cfg, "owner.name", default_owner)
        notes.append(f"没给 owner_name，称呼先取系统用户名「{default_owner}」。要换：在答案里写 owner_name 再跑一次 setup（会写进所有提示词，用来分清谁是你）")
    if "owner_aliases" in answers:
        v = answers["owner_aliases"]
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            _set(cfg, "owner.aliases", [x.strip() for x in v if x.strip()])
        else:
            problems.append("owner_aliases 应该是文字列表")
    addr = s("owner_address")
    if addr is not None:
        _set(cfg, "owner.address", addr)

    dd = s("data_dir")
    if dd is not None:
        if not dd or "REPLACE_ME" in dd:
            problems.append("data_dir 不能是空的或还是占位")
        else:
            _set(cfg, "paths.data_root", dd if dd.startswith("~") else os.path.abspath(dd))

    if "lines" in answers:
        v = answers["lines"]
        chosen = None
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            chosen = {x.strip().lower() for x in v}
        elif isinstance(v, dict) and all(isinstance(x, bool) for x in v.values()):
            chosen = {k.lower() for k, on in v.items() if on}
        else:
            problems.append("lines 应该是线名列表（例 [\"phone\", \"app\"]）或 {线名: true/false}")
        if chosen is not None:
            bad = chosen - set(LINE_KEYS)
            if bad:
                problems.append(f"lines 里有不认识的线：{', '.join(sorted(bad))}（可用：{', '.join(LINE_KEYS)}）")
            else:
                for ln in LINE_KEYS:
                    _set(cfg, f"lines.{ln}", ln in chosen)

    if "notify" in answers:
        nt = answers["notify"]
        if not isinstance(nt, dict):
            problems.append("notify 应该是 {\"kind\": ...}")
        else:
            kind = nt.get("kind", "file")
            if kind not in NOTIFY_KINDS:
                problems.append(f"notify.kind 只能是 {'/'.join(NOTIFY_KINDS)}，收到 {kind!r}")
            else:
                _set(cfg, "notify.kind", kind)
                lk = nt.get("lark") or {}
                if kind == "lark":
                    for key in ("profile", "chat_id", "owner_open_id"):
                        val = lk.get(key) if isinstance(lk, dict) else None
                        if not val or "REPLACE_ME" in str(val):
                            if key != "profile":
                                problems.append(f"notify.kind=lark 时 notify.lark.{key} 必填")
                        else:
                            _set(cfg, f"notify.lark.{key}", str(val))
                elif isinstance(lk, dict):
                    for key in ("profile", "chat_id", "owner_open_id"):
                        if lk.get(key):
                            _set(cfg, f"notify.lark.{key}", str(lk[key]))
                for k in nt:
                    if k not in ("kind", "lark"):
                        problems.append(f"notify 里有不认识的字段 {k!r}")

    key = s("asr_api_key")
    if key:
        if "REPLACE_ME" in key:
            problems.append("asr_api_key 还是占位 REPLACE_ME")
        else:
            secrets[env_key] = key
    if "secrets" in answers:
        sec = answers["secrets"]
        if isinstance(sec, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in sec.items()):
            for k, v in sec.items():
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                    problems.append(f"secrets 里的变量名 {k!r} 不合法")
                elif v.strip() and "REPLACE_ME" not in v:
                    secrets[k] = v.strip()
        else:
            problems.append("secrets 应该是 {变量名: 值}")

    la = s("llm_auth")
    if la is not None:
        if la not in LLM_AUTH:
            problems.append(f"llm_auth 只能是 {'/'.join(LLM_AUTH)}，收到 {la!r}")
        else:
            _set(cfg, "llm.auth_source", la)

    devices = None
    if "devices" in answers:
        dv = answers["devices"]
        if isinstance(dv, dict) and dv and all(isinstance(v, dict) for k, v in dv.items() if not k.startswith("_")):
            devices = {}
            for k, v in dv.items():
                if k.startswith("_"):
                    continue
                d = dict(v)
                d.setdefault("suffix", f"_{k}")
                d.setdefault("size", [1080, 2400])
                d.setdefault("lan", None)
                if not d.get("label"):
                    problems.append(f"devices.{k}.label 必填（它会成为数据目录里的文件夹名，起好别改）")
                for fk, fv in d.items():
                    if PLACEHOLDER in json.dumps(fv, ensure_ascii=False):
                        problems.append(f"devices.{k}.{fk} 还是占位 REPLACE_ME，换成真值（手机还没连上就把整个 devices 删掉，连上再补）")
                devices[k] = d
        else:
            problems.append("devices 应该是 {\"main\": {...}} 这样的手机清单")
    dev_default = s("default_device")
    if dev_default is not None:
        if devices is not None and dev_default not in devices:
            problems.append(f"default_device={dev_default!r} 不在 devices 里（有：{', '.join(devices)}）")
        _set(cfg, "devices.default", dev_default)
    elif devices is not None and len(devices) == 1:
        _set(cfg, "devices.default", next(iter(devices)))

    vault = s("vault")
    if vault is not None:
        _set(cfg, "paths.vault", vault)
        if not vault:
            notes.append("vault 留空：不写知识库（features.writeback 等写回功能保持关）")
    if "web_remote" in answers:
        if isinstance(answers["web_remote"], bool):
            _set(cfg, "web.remote", answers["web_remote"])
        else:
            problems.append("web_remote 应该是 true 或 false")
    py = s("python")
    if py:
        _set(cfg, "tools.python", py)
    elif default_python:        # 把运行 setup 的这个 python 固定下来：定时任务（plist）、体检、电脑线给模型的允许命令都用它，不再各找各的
        cur = str((cfg.get("tools") or {}).get("python") or "").strip()
        if not cur or not os.path.exists(os.path.expanduser(cur)):
            _set(cfg, "tools.python", default_python)
    lp = s("label_prefix")
    if lp:
        _set(cfg, "launchd.label_prefix", lp.strip("."))

    if "schedule" in answers:
        sc = answers["schedule"]
        if isinstance(sc, dict):
            sc = _expand_dotted(sc)
            _check_against_defaults(sc, defaults.get("schedule", {}), "schedule", problems, "schedule.")
            _deep_merge(cfg.setdefault("schedule", {}), sc)
        else:
            problems.append("schedule 应该是一段配置")
    if "config" in answers:
        extra = answers["config"]
        if isinstance(extra, dict):
            extra = _expand_dotted(extra)
            _check_against_defaults(extra, defaults, "config", problems)
            _deep_merge(cfg, extra)
        else:
            problems.append("config 应该是一段配置")

    if problems:
        raise AnswersError(problems)
    return {"config": cfg, "secrets": secrets, "devices": devices, "notes": notes}


# ============================================================================ 写盘
def merge_env_text(old: str, new: dict) -> str:
    """把 new 里的 KEY=VALUE 合进 .env 文本：已有的行原地改，没有的追加；注释和别的行不动。"""
    lines = old.splitlines()
    done = set()
    for i, line in enumerate(lines):
        t = line.strip()
        if not t or t.startswith("#") or "=" not in t:
            continue
        t2 = t[7:].lstrip() if t.startswith("export ") else t
        k = t2.split("=", 1)[0].strip()
        if k in new:
            lines[i] = f"{k}={new[k]}"
            done.add(k)
    for k, v in new.items():
        if k not in done:
            lines.append(f"{k}={v}")
    return "\n".join(lines).rstrip("\n") + "\n"


def default_config_path(env: dict, home: str) -> str:
    pc = (env.get("PR_CONFIG") or "").strip()
    if pc:
        return os.path.abspath(os.path.expanduser(pc))
    return os.path.join(home, ".config", "personal-record", "config.json")


def system_user(env: dict) -> str:
    """称呼的缺省值：系统用户名（USER / USERNAME，再不行 getpass）；取不到返回空串。"""
    name = (env.get("USER") or env.get("USERNAME") or "").strip()
    if not name:
        try:
            name = getpass.getuser()
        except Exception:      # noqa: BLE001  容器里可能没有用户名
            name = ""
    return name.strip()


def _expand_home(text: str, home: str) -> str:
    text = str(text)
    return home + text[1:] if text == "~" or text.startswith("~/") else text


def people_path(cfg_dict: dict, cfg0, home: str) -> str:
    """时间线/people.json 在哪：paths.tl_root 配了用它，否则 <data_root>/<base_dir_name>/时间线（和 prconfig 推出来的一致）。data_root 没有返回空串。"""
    paths = cfg_dict.get("paths") if isinstance(cfg_dict.get("paths"), dict) else {}
    tl = paths.get("tl_root") or cfg0.get("paths.tl_root")
    if not tl:
        root = paths.get("data_root") or cfg0.get("paths.data_root")
        if not root:
            return ""
        tl = os.path.join(_expand_home(root, home), str(paths.get("base_dir_name") or cfg0.get("paths.base_dir_name") or "个人记录"), "时间线")
    return os.path.join(_expand_home(tl, home), "people.json")


def phones_root(cfg_dict: dict, cfg0, home: str) -> str:
    """手机数据根（<总目录>/手机）：paths.phones_root 配了用它，否则 <data_root>/<base_dir_name>/手机。data_root 没有返回空串。"""
    paths = cfg_dict.get("paths") if isinstance(cfg_dict.get("paths"), dict) else {}
    pr = paths.get("phones_root") or cfg0.get("paths.phones_root")
    if pr:
        return _expand_home(pr, home)
    root = paths.get("data_root") or cfg0.get("paths.data_root")
    if not root:
        return ""
    return os.path.join(_expand_home(root, home), str(paths.get("base_dir_name") or cfg0.get("paths.base_dir_name") or "个人记录"), "手机")


def default_label(cfg_dict: dict, devices: dict) -> str:
    """登记的手机里默认那台的 label（数据盘上的目录名）；没有默认就取第一台。"""
    key = (cfg_dict.get("devices") or {}).get("default") if isinstance(cfg_dict.get("devices"), dict) else None
    dev = devices.get(key) if key in devices else next(iter(devices.values()), {})
    return str((dev or {}).get("label") or "").strip()


UNREGISTERED_KEY = "main"        # 手机还没登记时，网页反馈等落在 手机/main/（tl/core.phone_base 的缺省键名）


def unregistered_files(phones: str, label: str) -> list:
    """登记手机之前落在 手机/main/ 下的文件（相对路径）；label 就是 main、或目录不在，返回空。"""
    src = os.path.join(phones, UNREGISTERED_KEY)
    if not label or label == UNREGISTERED_KEY or not os.path.isdir(src):
        return []
    return sorted(os.path.relpath(os.path.join(dp, f), src) for dp, _d, fs in os.walk(src) for f in fs)


def migrate_unregistered(phones: str, label: str) -> tuple:
    """把登记手机之前落在 手机/main/ 下的东西（主要是网页反馈 reports/answers.jsonl、待办标签）搬到 手机/<label>/：
    目标没有的文件直接搬；两边都有的 .jsonl 把 main 里的行并到目标末尾；别的同名文件不覆盖、留在 main 里并报出来。返回 (搬了的相对路径, 没搬的相对路径)。"""
    import shutil
    src, dst = os.path.join(phones, UNREGISTERED_KEY), os.path.join(phones, label)
    moved, left = [], []
    for rel in unregistered_files(phones, label):
        s, t = os.path.join(src, rel), os.path.join(dst, rel)
        os.makedirs(os.path.dirname(t), exist_ok=True)
        if not os.path.exists(t):
            shutil.move(s, t)
            moved.append(rel)
        elif rel.endswith(".jsonl"):
            with open(s, encoding="utf-8") as f:
                add = f.read()
            with open(t, "a", encoding="utf-8") as f:
                if os.path.getsize(t) and not _ends_nl(t):
                    f.write("\n")
                f.write(add)
            os.remove(s)
            moved.append(rel)
        else:
            left.append(rel)
    for dp, _d, _f in sorted(os.walk(src), key=lambda x: -len(x[0])):       # 空目录收掉
        try:
            os.rmdir(dp)
        except OSError:
            pass
    return moved, left


def _ends_nl(path: str) -> bool:
    with open(path, "rb") as f:
        f.seek(-1, os.SEEK_END)
        return f.read(1) == b"\n"


def owner_card(cfg_dict: dict) -> dict:
    ow = cfg_dict.get("owner") if isinstance(cfg_dict.get("owner"), dict) else {}
    return {"name": str(ow.get("name") or ""), "role": "本人", "aliases": [x for x in (ow.get("aliases") or []) if isinstance(x, str)],
            "notes": "本人这张卡由 daily-pilot full setup 建；别人的卡之后由整理按反馈补，也可以手改"}


def mask(secrets: dict) -> dict:
    return {k: "***（已隐藏）" for k in secrets}


def apply(answers: dict, *, config_path: str | None = None, secrets_path: str | None = None, dry_run: bool = False,
          env: dict | None = None) -> dict:
    """读现有配置 → 合并答案 → 写 config.json / secrets.env / devices.json → 用 prconfig 读回校验。返回结果摘要。"""
    import prconfig
    e = dict(os.environ if env is None else env)
    cfg0 = prconfig.Config(env=e, strict=False)
    home = cfg0.home
    config_path = os.path.abspath(os.path.expanduser(config_path)) if config_path else default_config_path(e, home)
    secrets_path = os.path.abspath(os.path.expanduser(secrets_path)) if secrets_path else cfg0.path("paths.secrets_file")
    existing: dict = {}
    if os.path.isfile(config_path):
        try:
            existing = read_json_file(config_path)
            if not isinstance(existing, dict):
                raise ValueError("最外层必须是 JSON 对象")
        except (OSError, ValueError) as ex:
            raise AnswersError([f"现有配置 {config_path} 读不出来：{ex}（先修好或改个路径 --config-path）"]) from None
    built = build(answers, existing, prconfig.DEFAULTS, env_key=str(cfg0.get("asr.env_key", "MINIMAX_API_KEY") or "MINIMAX_API_KEY"),
                  default_owner=system_user(e), default_python=sys.executable)
    new_cfg = built["config"]
    if "_说明" not in new_cfg:
        new_cfg = {"_说明": "Daily Pilot 的本机配置，由 daily-pilot full setup 生成；可以手改。键的含义见 config/personal-record.example.json。以 _ 开头的键会被忽略。", **new_cfg}
    result = {"config_path": config_path, "secrets_path": secrets_path, "secrets": sorted(built["secrets"]), "devices_path": "",
              "notes": built["notes"], "written": [], "dry_run": dry_run}

    devices_path = ""
    if built["devices"]:
        devices_path = os.path.join(os.path.dirname(config_path), "devices.json")
        _set(new_cfg, "devices.file", devices_path if not devices_path.startswith(home + os.sep) else "~" + devices_path[len(home):])
        result["devices_path"] = devices_path

    result["config"] = new_cfg
    ppath = people_path(new_cfg, cfg0, home) if str((new_cfg.get("owner") or {}).get("name") or "").strip() else ""
    result["people_path"] = ppath
    phones = phones_root(new_cfg, cfg0, home) if built["devices"] else ""
    label = default_label(new_cfg, built["devices"]) if phones else ""
    pending = unregistered_files(phones, label) if phones else []
    if pending:
        result["notes"].append(f"手机登记之前网页上交的反馈等 {len(pending)} 个文件在 {os.path.join(phones, UNREGISTERED_KEY)} 里，"
                               + ("真跑时会搬到" if dry_run else "会搬到") + f" {os.path.join(phones, label)}（整理只读登记后的目录）")
    if dry_run:
        return result

    # 数据目录和日志目录先建好（doctor 要看「数据目录可写」）
    root = os.path.expanduser(str(new_cfg["paths"]["data_root"])) if _has(new_cfg, ["paths", "data_root"]) else ""
    if root.startswith("~"):
        root = home + root[1:]
    if root:
        os.makedirs(os.path.join(root, "logs"), exist_ok=True)

    def write_if_changed(path, text, backup=False):
        old_text = ""
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                old_text = f.read()
        if text == old_text:
            return
        if backup and old_text:
            portable.atomic_write(path + ".bak", old_text, mode=0o600)
        portable.atomic_write(path, text, mode=0o600)
        result["written"].append(path)

    write_if_changed(config_path, json.dumps(new_cfg, ensure_ascii=False, indent=2) + "\n", backup=True)
    if built["secrets"]:
        old_env = ""
        if os.path.isfile(secrets_path):
            with open(secrets_path, encoding="utf-8") as f:
                old_env = f.read()
        write_if_changed(secrets_path, merge_env_text(old_env, built["secrets"]))
    if built["devices"]:
        merged = {}
        if os.path.isfile(devices_path):
            try:
                merged = read_json_file(devices_path)
            except (OSError, ValueError):
                merged = {}
        merged.update(built["devices"])
        write_if_changed(devices_path, json.dumps(merged, ensure_ascii=False, indent=2) + "\n")

    if pending:
        moved, left = migrate_unregistered(phones, label)
        result["migrated"] = moved
        result["notes"].append(f"已把手机登记之前落在 {os.path.join(phones, UNREGISTERED_KEY)} 的 {len(moved)} 个文件（网页反馈等）搬到 {os.path.join(phones, label)}"
                               + (f"；{len(left)} 个同名文件没覆盖，仍在原处：{'、'.join(left[:5])}" if left else ""))

    if ppath:         # 时间线/people.json 里要有本人这张卡（doctor 要求；整理读它分清「谁是你」）。已有的人物卡不动，只在没有本人卡时补一张
        card = owner_card(new_cfg)
        try:
            doc = read_json_file(ppath) if os.path.isfile(ppath) else None
        except (OSError, ValueError):
            doc = False
        if doc is None:
            doc = {"说明": "人物卡：整理时用来认人。role=本人 的是你自己；别人的卡由整理按反馈逐步补，也可以手改。", "people": [card]}
            write_if_changed(ppath, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        elif doc is False or not isinstance(doc, dict) or not isinstance(doc.get("people", []), list):
            result["notes"].append(f"{ppath} 已有但读不出来或格式不对，没有动它；要有一张 role=本人 的卡，手工补")
        elif not any(isinstance(c, dict) and c.get("role") == "本人" for c in doc.get("people", [])):
            doc.setdefault("people", []).append(card)
            write_if_changed(ppath, json.dumps(doc, ensure_ascii=False, indent=2) + "\n", backup=True)

    # 用 prconfig 读回来校验：能读、没有错误、没有未知键
    chk = prconfig.Config(env={**e, "PR_CONFIG": config_path}, strict=False)
    result["read_back_errors"] = [f"{w}：{m}" for w, m in chk.errors]
    result["unknown_keys"] = [k for _, k in chk.unknown]
    return result


# ============================================================================ 交互
def interactive(ask=input, ask_secret=None) -> dict:
    """在终端里问最必要的几件事，返回答案 dict。ask / ask_secret 可替换，测试用。"""
    import getpass
    ask_secret = ask_secret or getpass.getpass

    def q(prompt, default=""):
        v = ask(f"{prompt}" + (f"（回车 = {default}）" if default else "") + "：").strip()
        return v or default

    me = system_user(os.environ)
    ans: dict = {"owner_name": q("1/5 怎么称呼你（会写进提示词）", me)}
    while not ans["owner_name"]:           # 取不到系统用户名、又什么都没输入时才会再问
        ans["owner_name"] = q("1/5 怎么称呼你（会写进提示词）")
    ans["data_dir"] = q("2/5 数据放哪", "~/DailyPilotData/full")
    lines = q("3/5 装哪几条线（phone 手机、app 手机端 App、glasses 眼镜、pc 电脑、wechat 微信、calls 通话，逗号分隔）", "phone,app,calls")
    ans["lines"] = [x.strip() for x in lines.replace("，", ",").split(",") if x.strip()]
    kind = q("4/5 推送到哪（file 只存本机 / lark 飞书 / none 不推）", "file")
    ans["notify"] = {"kind": kind}
    if kind == "lark":
        ans["notify"]["lark"] = {"profile": q("   lark-cli 的 profile 名", "default"), "chat_id": q("   飞书单聊 chat_id（oc_ 开头）"),
                                 "owner_open_id": q("   你的飞书 open_id（ou_ 开头）")}
    key = ask_secret("5/5 转文字（语音识别）的 key，回车跳过（输入不显示）：").strip()
    if key:
        ans["asr_api_key"] = key
    return ans
