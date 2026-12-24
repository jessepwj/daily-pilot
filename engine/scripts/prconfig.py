#!/usr/bin/env python3
"""prconfig：Daily Pilot 的集中配置（只用标准库）。

要解决的事：换一台电脑、换一个人，只改一份本机配置，不改仓库里的代码和提示词。缺省值是给新用户的：不含任何人的个人信息，个人类的键没配时用到它的地方 require() 报错并说清在哪配，或者降级（不推送、不写回、那条线画灰）。
import 本身不读文件、不碰网络、不调 adb；第一次 get() 才读配置文件。

用法（脚本里）：
  import prconfig
  prconfig.get("web.port")                  # 取值（点号分层；写错键会 KeyError）
  prconfig.path("paths.data_root")          # 路径：展开 ~ 和 {vault} 这类占位；没配又能推出来的（tl_root 等）给推出来的
  prconfig.tool("adb")                      # 工具路径：配置里的在就用，不在且没人显式配过就找 PATH（shutil.which）
  prconfig.child_path(skip=(), only=None)   # 子进程/定时任务的 PATH 串（tools.path_dirs）；skip/only 去掉或只留几个目录
  prconfig.owner_name()                     # 本人姓名（没配抛 ConfigMissing）
  prconfig.voice_slots()                    # 声纹槽：除本人外要给每句打分的别人 [VoiceSlot(name, label)]（voice.others；写错的项跳过，问题见 voice_problems()）
  prconfig.fill_owner(text, **extra)        # 提示词里的 {owner_name} {owner_address} {owner_tagline} {owner_call_name} {owner_bio} 就地替换（只用 str.replace；文本里没有这些占位就原样返回，不读配置）
  prconfig.time("schedule.noon.cutoff")     # "HH:MM" → HM(hour, minute)，"24:00" 也认；prconfig.times() 取列表
  prconfig.require("notify.lark.chat_id")   # 个人类键没配 → 抛 ConfigMissing，消息写明在哪个文件配哪个键
  prconfig.secret("MINIMAX_API_KEY")        # 密钥：环境变量 → secrets.env → 旧位置；返回值不要打印
  prconfig.disk_problem(root=None, create=False)   # 数据目录能不能用：返回 "" 或一句说清的问题；root 在 /Volumes/ 下才要求是挂载点，普通目录存在（或能建出来）就行
  prconfig.reload()                         # 丢掉缓存重读（测试用）

命令行：
  python3 prconfig.py doctor [--live] [--skip adb,...]     只读体检，按线列 [绿]/[黄]/[红]；--live 才真调一次 claude -p 回一句话
  python3 prconfig.py doctor --init <路径> [--full] [--force]   把带占位的配置骨架写到指定路径（必须给路径，不会默认写 ~/.config）
  python3 prconfig.py show                                  打印合并后的配置，个人类键和 ID 打码

合并顺序（后者覆盖前者）：
  ① 本模块 DEFAULTS → ② 仓库里的 config/personal-record.json（可选，仓库内共享覆盖，通常没有）
  → ③ ~/.config/personal-record/config.json → ④ $PR_CONFIG 指向的文件（隔离、试跑用）
  → ⑤ 环境变量 PR__PATHS__DATA_ROOT=…（双下划线表示层级）→ ⑥ 旧环境变量别名（SKEL_TL_ROOT、PHONE_ID 等，只在本模块里定义映射，不改名不删）。
  配置文件里以 _ 开头的键（如 "_说明"）一律忽略。

个人类键（PERSONAL）：姓名、飞书 ID、Tailscale 地址、微信号、知识库路径这类跟人绑在一起的值，缺省一律是空/关；打码显示（show）、骨架里留空（doctor --init）都按这个表。
"""
from __future__ import annotations

import copy
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from typing import NamedTuple

HERE = os.path.dirname(os.path.abspath(__file__))
LAB_ROOT = os.path.dirname(HERE)                     # 仓库根（abspath，不 realpath：和 devices.ROOT 同一个口径，从软链路径跑也是软链路径）
REPO_CONFIG = os.path.join(LAB_ROOT, "config", "personal-record.json")
EXAMPLE_CONFIG = os.path.join(LAB_ROOT, "config", "personal-record.example.json")
USER_CONFIG_SHOW = "~/.config/personal-record/config.json"
PLACEHOLDER = "REPLACE_ME"
_UNSET = object()


# ============================================================================ 缺省值（给新用户的：个人类键一律空/关；数据目录缺省 ~/DailyPilotData/full）
FREE_DICTS = ("skel_features",)        # 缺省是空段、子键不在 DEFAULTS 里列的配置段：写什么子键都不报「不是已知的键」


DEFAULTS = {
    "schema": 1,
    "paths": {
        "data_root": "~/DailyPilotData/full",                               # 数据目录（普通目录就行；放外接硬盘就写它的挂载点，如 /Volumes/XXX）
        "base_dir_name": "个人记录",                                 # 数据目录下的总目录名，换了就找不到已有数据，不要改
        "require_mount": None,                                     # None = 自动：data_root 在 /Volumes/ 下才要求是挂载点（盘没插就停），普通目录只要存在（或能建出来）就行
        "vault": "",                                               # 知识库（Obsidian）根目录；空 = 不写知识库（写回人物页/项目页/日页、知识库查询都关）
        "vault_standard_page": "",                                 # 知识库里「内容标准」页的相对路径（学到的规矩同步追加到它的「### 3.9」小节末尾）；空 = 不同步
        "vault_skip_dirs": [],                                     # 知识库 wiki/projects 下默认不扫的大子树（产品运营台账之类，不是个人记录），写目录名；--wide 才扫
        "lab_root": None,                                          # None = 仓库根（本文件的上一级）
        "state_dir": "~/.local/state/daily-pilot-full",                       # 日志、状态、锁（缺省值，老机器上已有 ~/.local/state/phone-lab 的继续用那个目录，见 Config._path_raw）
        "pc_state_dir": "~/.local/state/pc-line",                  # 电脑线的本机状态目录
        "secrets_file": "~/.config/personal-record/secrets.env",   # 密钥文件
        "legacy_secrets_file": "",                                 # 旧位置的密钥文件（secrets_file 里没有时才读）；空 = 没有
        # 下面这些 None = 没人显式指定，由 path() 推出来（对应旧环境变量 SKEL_TL_ROOT 等的缺省）
        "tl_root": None,                                           # <data_root>/<base_dir_name>/时间线
        "understand_root": None,                                   # <tl_root>/理解
        "phones_root": None,                                       # <data_root>/<base_dir_name>/手机
        "pc_base": None,                                           # <data_root>/<base_dir_name>/电脑
        "pc_inbox": None,                                          # <data_root>/<base_dir_name>/时间线/inbox/电脑
        "pc_work": None,                                           # <pc_state_dir>/work
        "dispatch_queue": None,                                    # <understand_root>/_dispatch/queue.jsonl
        "ledger": None,                                            # <understand_root>/_ledger.json
        "answers": None,                                           # 反馈记录 answers.jsonl；None = 用 tl/status.answers_path
        "projects_file": None,                                     # <tl_root>/writeback_map.json（人物页/项目页写回的归属表；没有这个文件 = 没有项目）
        "rules_learned": None,                                     # <tl_root>/rules_learned.md（学反馈攒下的规矩；没有 = 空）
        "outbox": None,                                            # <tl_root>/outbox（notify.kind=file 时消息落在这里，网页 messages.html 读它）
    },
    "tools": {
        # 命令行工具：空 = 没写死，到 PATH（加上下面的 path_dirs）里按名字找；macOS 上 Tailscale 另认 App 里的标准位置。要固定某个版本就写完整路径。
        "python": "",                                              # 定时任务用的 Python；空 = 正在运行的这个（setup 会把运行它的 python 写进配置，定时任务、体检、电脑线都用同一个）
        "asr_python": None,                                        # None = <lab_root>/asr/.venv/bin/python（Windows 是 .venv\Scripts\python.exe）
        "adb": "",
        "ffmpeg": "",
        "ffprobe": "",
        "lark_cli": "",
        "claude": "",
        "codex": "",
        "tailscale": "",
        "path_dirs": ["~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
                      "/usr/bin", "/bin", "/usr/sbin", "/sbin"],   # 给定时任务用的 PATH；找工具时也到这里找。claude 命令行装在别处（nvm 等）时，setup/schedule install 会把当时 PATH 里的目录一并带上
    },
    "owner": {
        "name": "",                                                 # ★ 进提示词的 {owner_name}；必填
        "aliases": [],                                              # ★ 本人的自称/别名（判断「谁是本人」时用）
        "address": "",                                              # ★ 对外称谓，只用于 AI 代办草稿；空 = 不做 AI 代办
        "address_names": [],                                        # ★ 别人怎么称呼本人，通话角色判断用
        "tagline": "",                                              # ★ 通话总结提示词第一句括号里的话（一句话身份），可空
        "bio": "",                                                  # ★ 一段身份简介，通话总结分清谁是本人用；空 = 按声道、称呼和内容判断
        "wechat": {"nick": "", "wxids": []},                        # ★ 本人的微信昵称和微信号（微信线用）
        "no_followup_weekdays": [5, 6],                             # AI 代办跟进不发的星期：周六周日
    },
    "devices": {
        "file": None,                                               # None = <配置目录>/devices.json（~/.config/personal-record/devices.json；样例 config/devices.example.json）；没有这个文件 = 没配手机，手机那条线画灰
        "default": "main",                                          # 默认设备 key
        "sources_mode": "all",                                      # all|app|old（旧环境变量 PHONE_SOURCES）
    },
    "app": {"package": "app.dailypilot.companion"},                       # 手机上自写 App 的包名
    "web": {
        "port": 8765,
        "loopback": "127.0.0.1",
        "remote": False,                                            # false = 只在本机访问；true = 另绑本机 Tailscale 地址，手机也能开
        "tailscale_ip": "",                                         # ★ 这台电脑的 Tailscale IP；空 = 自动用 tailscale ip -4
        "relay_port": 18766,
    },
    "notify": {
        "kind": "file",                                             # none | file | lark：file = 消息写进数据目录、网页 messages.html 能看到；lark = 发飞书；none = 只写日志
        "brief": False,                                             # True = 一屏幕僚简报模式（过滤「先等」、待办≤5、压短建议、折叠在等别人与定下的事）；False = 完整版
        "brief_max_todos": 5,                                       # 简报模式「要你做的」最多显示条数
        "prefix": "【个人记录整理】",
        "reply_prefixes": ["日报", "个人记录"],                       # 飞书里回答时可以用的开头词
        "lark": {
            "profile": "",                                          # lark-cli 的 profile 名；空 = 不带 --profile（用 lark-cli 默认的）
            "as": "bot",
            "chat_id": "",                                          # ★ 飞书单聊 chat_id（oc_ 开头）
            "legacy_chat_ids": [],                                  # ★ 旧单聊 chat_id（收回答时也读）
            "owner_open_id": "",                                    # ★ 本人飞书 open_id（ou_ 开头）
        },
    },
    "bridge": {
        "organizer_session": "",                                    # ★ 「个人记录整理」会话名；空 = 不做会话转告
        "from_name": "个人记录整理",
        "claude_send": "",                                          # claude_send.py 路径（{vault} 会被替换成 paths.vault）；空 = 没有
        "codex_thread": "",
    },
    "bots": {
        "own_regex": [],                                            # ★ 正则列表：本人自己的机器人/会话发来的汇报，不当成本人做的事
        "feishu_pkg": "com.ss.android.lark",
    },
    "asr": {
        "provider": "minimax",
        "base_url": "https://api.minimax.cn/v1",
        "model": "asr-1.0",
        "language": "zh",
        "env_key": "MINIMAX_API_KEY",
        "speaker_model": "iic/speech_campplus_sv_zh-cn_16k-common",
    },
    "voice": {
        # ★ 除本人外「已经建了声纹、要给每句打分」的别人（声纹槽，第 7 步；skel/voice.py 算分，句子行里写成 本0.40/老0.30）。
        # 每项 {"name": 声纹文件名（<手机数据>/voiceprint/<name>.npy）也是提示词里的称呼, "label": 句子行里分数前的一个字}；label 不写取姓名第一个字，重了自动加长。
        # 缺省没有别人（新人只有本人分，声纹打分这一步跳过）；people.json 里别人的 voiceprint 字段不自动算，要打分就在这里列。
        "others": [],
    },
    "llm": {
        "auth_source": "claude-settings-env",                       # claude-settings-env | env | login
        "config_file": None,                                        # None = <lab_root>/scripts/skel/llm_config.json（旧环境变量 SKEL_LLM_CONFIG）
        "pc_backend": "claude",
        "wechat_backend": "claude",
    },
    "launchd": {"label_prefix": "app.dailypilot.full", "agents_dir": "~/Library/LaunchAgents"},
    "locale": {"timezone": "Asia/Shanghai", "lang": "zh_CN.UTF-8"},
    "lines": {"phone": True, "app": True, "glasses": False, "pc": False, "wechat": False, "calls": True},
    "features": {
        "edit": True, "learn": True, "judge": True,
        "writeback": False, "wiki_daypage": False, "ai_followup": False, "vault_digest": False,   # 都要知识库或会话约定，新用户缺省关
        "full_agent": False,                                        # 核对、研判这几步让模型带全部工具、不用批准地在知识库里查（见下面的说明），缺省关
    },
    "ledger_dream": {"dream_candidates": ""},                       # 夜里核对账本（skel/ledger_dream.py）读的知识库做梦候选：知识库里的相对路径；空 = 不读
    "voice_commands": {                                             # 录音里的语音关键词任务（skel/voice_cmd.py，与简单档共用）：整理时预扫命中片段，由整理 AI 结合全天上下文裁决并安排执行；缺省关
        "enabled": False,
        "triggers": [],                                             # 主关键词列表，如 ["助理派活"]
        "aliases": [],                                              # 可选：常见 ASR 同音错字白名单
        "pre_seconds": 60,                                          # 命中前截取秒数
        "post_seconds": 240,                                        # 命中后最多截取秒数
        "silence_gap_seconds": 30,                                  # 命中后静默超过这么多秒提前截断
    },
    "skel_features": {},                                            # 整理新功能开关的本机覆盖（键同 scripts/skel/features.json，如 {"money_write": true}）；空 = 照 features.json
    "wechat": {                                                     # 微信线（wechat_line/）；缺省 mode 为空 = 没装，整理里这条线画灰
        "mode": "",                                                 # "" 没装 | "local" 本机就是开着 PC 微信的 Windows | "remote" 经 SSH 读另一台开着 PC 微信的 Windows
        "decrypt_dir": "",                                          # Windows 上放 config.json 和 all_keys.json 的目录（windows/prepare.py 的 --dir）；local 缺省 %LOCALAPPDATA%\DailyPilot\wechat-decrypt，remote 必填
        "python": "",                                               # 那个目录里 venv 的 python.exe；缺省 <decrypt_dir>\.venv\Scripts\python.exe
        "remote": {"host": "", "user": "", "port": 0, "key": "", "ssh": "ssh"},   # remote 模式：Windows 的主机名/地址（或 ~/.ssh/config 里的别名）、登录用户、端口（0=默认）、私钥路径（空=用 ssh 默认）、ssh 命令
        "group": {                                                  # 群聊怎么收
            "mode": "involved",                                     # involved = 只收本人发的、@本人的、回复本人的，加前后文；none = 不收群聊
            "exclude": [],                                          # 不收的群（群名里含这些字、或群 ID 等于它）
            "drop_at_all": True,                                    # 别人发的 @所有人 不收
            "drop_bots": True,                                      # 群机器人发的不收
            "before_n": 8, "before_secs": 1200,                     # 本人发言（或被 @）前，最多带几条、多少秒内的前文
            "after_n": 4, "after_secs": 180,                        # 本人发言后，最多带几条、多少秒内的回应
        },
        "voice": True,                                              # 取语音并转写（要配转写 key；没配就自动不取）
        "ad_words_extra": [],                                       # 广告词表之外追加的词
    },
    "schedule": {
        "noon": {"run_at": "13:00", "cutoff": "13:00"},
        "night": {"run_at": "02:07"},
        "retry": {"noon": ["14:47", "15:17", "15:47"], "night": ["04:37", "05:37", "06:37"]},
        "lines_due": {"noon": "12:00", "night": "24:00"},
        "lines": {
            "pc": {"midday": "12:28", "night": "00:20", "watchdog_midday": "12:40", "watchdog_night": "01:30", "fresh_after": "12:00",
                   "presence_seconds": 60},   # pcline/install.py:26-32、run.py:72；presence 每分钟采样（0 = 不采）
            "wechat": {"am_pre": "11:50", "am_final": "12:30", "guard_am": "12:46", "am_retry": "13:55",
                       "night": "00:40", "night_retry": ["01:10", "03:10", "06:10"], "guard_night": "01:40"},
        },
        "dispatch": {"run_at": "08:33", "morning_from": 9, "afternoon_from": 13},   # skel-dispatch.plist；skel/dispatch.py:215-216
        "comic": {"times": ["08:10", "10:10", "14:10"]},             # 每日连环画（scripts/comic/run.py）：凌晨那轮发布后画昨天；空 = 不画
        "phone_todos": {"seconds": 3600},                           # 手机上的待办（scripts/phone_todos.py sync）多久对一次；0 = 不排
        "quick": {"times": []},                                     # 白天快报（skel/quick.py，开关 quick）的时刻，如 ["09:05", "11:05"]；空 = 不排这个定时任务
        "weekly": {"day": 6},                                       # skel/weekly.py:462 weekday() == 6
        # 手机线、App 线、眼镜线的周期任务（只用于生成定时任务，见 scripts/sched/jobs.py）。间隔类写秒数，0 = 关掉这个任务；固定时刻写 HH:MM，空 = 关掉
        "phone": {"collect_minute": 55, "wifi_pull_seconds": 7200, "battery_log_seconds": 900, "ts_watchdog_seconds": 180,
                  "rec_resume_seconds": 60, "rec_rotate": "04:03", "rec_morning": "07:00", "retention": "04:50",
                  "app_pull_seconds": 3600, "app_watch_seconds": 600, "glasses_pull_seconds": 1800},
    },
    "quiet": {
        "phone_rec": {"start": "", "end": "", "max_stops": 3},      # 夜里在家就停手机录音；空 = 不启用
        "phone_away": {"start": "", "end": ""},                     # 手机离家静默（adb 连不上不报警）；空 = 不启用
        "alerts": {"start": "00:00", "end": "08:00"},               # 不打扰本人的时段
    },
    "retention": {"daily_page_days": 15, "wechat_days": 15, "ego_days": 15, "work_days": 30, "ledger_archive_days": 90},
    "pc": {   # 电脑线（pcline）。空串 / 空列表 = 自动（按平台找默认位置）；缺省值不含任何个人信息
        "sources": {"claude": True, "codex": True, "browser": False},    # 读哪些来源；浏览历史涉及隐私，缺省关
        "claude": {"projects_dir": "", "app_sessions_dirs": []},          # 空 = $CLAUDE_CONFIG_DIR/projects 或 ~/.claude/projects；桌面 App 会话登记目录空 = 按平台猜
        "codex": {"home": ""},                                            # 空 = $CODEX_HOME 或 ~/.codex
        "browser": {"auto": ["chrome", "edge"], "history_files": [], "ai_window_detect": ["ego"]},   # 已知浏览器按平台找默认资料的 History；也可写 History 全路径
        "presence": {"window_title": True, "title_skip_apps": ["keepass", "1password", "bitwarden", "lastpass", "dashlane"]},   # Windows 采样器记不记窗口标题；这些软件的标题不记
        "app_names": [],                                                  # 前台软件显示名补充，每条 "软件标识=显示名"（macOS 写 bundle id，Windows 写 exe 名）
        "chat": {"forward_patterns": []},                                 # 别处转进 AI 会话里的本人原话的识别正则（第 1 组是原话；{owner} 代表 owner.name 和 owner.aliases）
    },
    "phone": {                                                    # 手机端（拉取、转写、看门狗、手机控制）；缺省值都是给新用户的，作者自用版的值写在他本机的配置里
        "app_package": "app.dailypilot.companion",                      # Daily Pilot 安卓 App 的包名；命令接口 authority=<包名>.ctl，手机上的文件目录 /sdcard/Android/data/<包名>/files，拉起广播 <包名>.RELAUNCH
        "app_authority": "",                                      # 空 = <app_package>.ctl
        "app_files_dir": "",                                      # 空 = /sdcard/Android/data/<app_package>/files
        "app_log_name": "glasscam.log",                           # App 在 files/ 下写的运行日志文件名
        "app_source_dir": "../apps/android-companion",            # App 源码目录（相对 engine/；有 deploy.sh 时 app.py install 用它，没有就走 daily-pilot phone setup）
        "connect": {
            "order": ["usb", "lan"],                              # 连手机的方式和先后：usb（插线）、lan（同一局域网的无线调试）、tailscale（私网）
            "adb_port": 5555,                                     # 局域网和私网地址没写端口时补的 adb 端口
        },
        "control": {
            "allow_send": False,                                  # 允许替主人给真人发消息（phone_send.py 闸门、phone_task.py send、wx send/say）；缺省关
            "mobilecli_path": "",                                 # mobilecli（可选，FSL 许可）的路径；空 = 到 PATH 里找，找不到就不用
            "jev": False,                                         # 允许 go/pick 把聊天文字发给外部服务 Jev 做决策；缺省关
            "avoid_minutes": "",                                  # 手机任务每小时避开的分钟段，如 5-12；空 = 不避开
        },
        "mirror": {                                               # 把手机画面投到电脑上（scrcpy，只读）：手机操作命令一跑就弹出窗口；实现在 daily_pilot/phone/mirror.py，键和产品配置里的 phone.mirror 同名同值
            "enabled": True, "allow_control": False, "always_on_top": True,
            "window_height": 800, "window_x": 30, "window_y": 70, "max_size": 1280, "max_fps": 30, "close_after": 60, "scrcpy_path": "",
        },
        "xiaomi_recorder": False,                                 # 把小米系统录音机当兜底录音机管（体检、夜间停开、App 掉了拉起它）；只有小米手机有
        "gpslogger": False,                                       # 把 GPSLogger 当后备定位管
        "home_wifi": [],                                          # 家里的 Wi-Fi 名称（夜间在家判断的最后一档），可空
        "work_wifi": [],                                          # 公司的 Wi-Fi 名称（同步地点到 App 时，定位旧了用来判断在公司），可空
        "health": {"battery_alert_pct": 20, "free_gb_alert": 5.0},   # 手机体检提醒线：电量低于几 %（0=不提醒）、剩余空间低于几 GB
        "watchdog": {"refused_alert_hours": [1, 7]},              # 私网通、5555 连不上多久后提醒本人去 App 点「恢复远程控制」（小时，列表有几项最多提醒几次）
    },
    "comic": {"out_dir": None, "dp_home": "", "dp_app": "", "model": "sonnet", "effort": "high"},   # 每日连环画（scripts/comic/run.py）
    "phone_todos": {"enabled": True},                             # 待办账本和手机 App「我的」页互通（scripts/phone_todos.py）
    "update": {"auto": False, "time": ""},                        # 已不用：完整档跟着 Daily Pilot 一起更新（daily-pilot update）；留着只为老配置里的这两个键不报「不认识」
}

# 个人类（★）键：跟人绑在一起的值，缺省都是空/关。用途：show 打码、doctor --init 骨架里留空、require() 的提示。
PERSONAL = frozenset([
    "paths.data_root", "paths.vault",
    "owner.name", "owner.aliases", "owner.address", "owner.address_names", "owner.tagline", "owner.bio", "owner.wechat.nick", "owner.wechat.wxids",
    "web.tailscale_ip",
    "notify.lark.chat_id", "notify.lark.legacy_chat_ids", "notify.lark.owner_open_id",
    "bots.own_regex",
    "voice.others",                                                 # 声纹槽里的别人；缺省没有别人，只有本人分
    "bridge.organizer_session",
])

# show 里打码的键（个人身份、ID）
MASK_ON_SHOW = frozenset([k for k in PERSONAL if k.startswith(("owner.", "notify.lark.", "bots."))] + ["web.tailscale_ip", "bridge.organizer_session", "voice.others"])

# 旧环境变量别名：(环境变量, 配置键, 种类)。种类 str = 原样；csv_true = 逗号分隔的功能名，每个置为 True（SKEL_FEATURES）。
# 同一个键有两个别名时，表里靠前的先应用、后面的覆盖（QUERY_VAULT 比 SKEL_WB_VAULT 晚）。空字符串当没设（原代码都是 `os.environ.get(X) or 缺省`）。
OLD_ENV_ALIASES = [
    ("SKEL_TL_ROOT", "paths.tl_root", "str"),
    ("SKEL_UNDERSTAND_ROOT", "paths.understand_root", "str"),
    ("SKEL_LLM_CONFIG", "llm.config_file", "str"),
    ("SKEL_FEATURES", "features", "csv_true"),
    ("SKEL_WB_VAULT", "paths.vault", "str"),
    ("QUERY_VAULT", "paths.vault", "str"),
    ("SKEL_DISPATCH_QUEUE", "paths.dispatch_queue", "str"),
    ("SKEL_LEDGER", "paths.ledger", "str"),
    ("SKEL_ANSWERS", "paths.answers", "str"),
    ("QUERY_MAP", "paths.projects_file", "str"),
    ("PHONE_SOURCES", "devices.sources_mode", "str"),
    ("PHONE_ID", "devices.default", "str"),
    ("PCLINE_BASE", "paths.pc_base", "str"),
    ("PCLINE_INBOX", "paths.pc_inbox", "str"),
    ("PCLINE_WORK", "paths.pc_work", "str"),
    ("PCLINE_BACKEND", "llm.pc_backend", "str"),
    ("WXL_LLM_BACKEND", "llm.wechat_backend", "str"),
    ("MINIMAX_BASE_URL", "asr.base_url", "str"),
]
# 密钥变量（不进配置，由 secret() 取）：MINIMAX_API_KEY（变量名可由 asr.env_key 改）、TYPESAFE_API_KEY。

TOOL_EXE = {"python": "python3", "adb": "adb", "ffmpeg": "ffmpeg", "ffprobe": "ffprobe", "lark_cli": "lark-cli",
            "claude": "claude", "codex": "codex", "tailscale": "tailscale"}      # 显式没配、缺省路径又不存在时，到 PATH 里按这个名字找
TOOL_KEYS = ("python", "asr_python", "adb", "ffmpeg", "ffprobe", "lark_cli", "claude", "codex", "tailscale")
TOOL_KNOWN = {"tailscale": ("/Applications/Tailscale.app/Contents/MacOS/Tailscale",)}       # 官方安装包把命令行装在 App 里面，不在 PATH 里


# ============================================================================ 键说明（doctor --init、样例文件、ConfigMissing 的提示都用它）
SECTION_HELP = {
    "paths": "路径。data_root 是数据盘（录音、转写、产物都在它下面的「个人记录」目录里）；其余多数用缺省就行。",
    "tools": "命令行工具。路径不存在又没显式配过时，会去 PATH 里按名字找。",
    "owner": "本人是谁（进提示词、判断「谁是本人」）。",
    "devices": "手机清单。",
    "app": "手机上自写 App 的包名（不要改）。",
    "web": "时间线网页服务。",
    "notify": "消息通知：file（缺省）把消息写进数据目录，网页 messages.html 能看到；lark 发飞书；none 只写日志。",
    "bridge": "和别的 AI 会话沟通（会话转告、AI 代办）。organizer_session 留空 = 整体关闭。",
    "bots": "识别「自己的机器人汇报」，不当成本人做的事。",
    "asr": "语音转文字。",
    "voice": "声纹：除本人外，要给每句话打分的别人（谁像谁）。",
    "llm": "大模型调用。",
    "launchd": "定时任务（macOS launchd）。",
    "locale": "时区与语言。",
    "lines": "各条线开不开。",
    "features": "整理里的可选功能。",
    "wechat": "微信线。mode 留空 = 没装（整理里这条线画灰）；装法见 wechat_line/README.md。",
    "schedule": "各个时刻（HH:MM）。这些时刻互相咬合（线交付 < 整理起跑），第一版只集中读取、不要随便改；doctor 会检查咬合。",
    "quiet": "安静时段（HH:MM）。留空 = 不启用。",
    "retention": "保留天数（比现在更小 = 更激进地删，别随便改小）。",
    "pc": "电脑线（macOS 和 Windows 都能跑，能记的东西不同，缺口写进覆盖说明）。",
    "phone": "手机端：App 约定、连接方式、手机控制开关、体检和看门狗。",
    "phone_todos": "待办账本和手机 App 的「我的」页互通：账本里挂着的送到手机，手机上点的「办了 / 不用做了 / 还在等 / 撤销」写回账本（scripts/phone_todos.py；多久对一次在 schedule.phone_todos.seconds）。关掉后推连环画也不碰手机上的待办单。",
    "comic": "每日连环画：把前一天整天那轮的整理画成 Daily Pilot 的连环画，送到手机（scripts/comic/run.py；时刻在 schedule.comic.times）。",
    "update": "已不用：完整档是 Daily Pilot 的一部分，跟着 daily-pilot update 一起更新（更新完会自动对齐完整档的定时任务）。",
}
HELP = {
    "paths.data_root": "数据目录（录音、转写、产物都在它下面的「个人记录」目录里）。缺省 ~/DailyPilotData/full，普通目录就行；放外接硬盘就写它的挂载点（/Volumes/ 下的会要求它是挂载点，盘没插就停）。",
    "paths.base_dir_name": "数据目录下的总目录名，已有数据都在「个人记录」下，不要改。",
    "paths.require_mount": "true/false/null。null=自动：data_root 在 /Volumes/ 下才要求它是挂载点（盘没插就停），普通目录存在（或能建出来）就行。",
    "paths.vault_standard_page": "知识库里「内容标准」页的相对路径（如 wiki/projects/xx/内容标准.md）；学到的整理规矩会同步追加到它的「### 3.9」小节末尾。缺省空 = 只写进数据目录里的 rules_learned.md，不动知识库。",
    "paths.vault_skip_dirs": "知识库 wiki/projects 下默认不扫的大子树目录名列表（运营台账之类，不是个人记录；知识库查询和全文索引都跳过它们）。缺省空。",
    "paths.vault": "知识库（Obsidian）根目录，写回人物页/项目页/日页、知识库查询用。没有知识库就留空（缺省），那几个功能（features.writeback、wiki_daypage、vault_digest）保持关着。",
    "paths.lab_root": "仓库根目录。null=本文件的上一级。",
    "paths.state_dir": "日志、状态、锁、outbox 目录。缺省 ~/.local/state/daily-pilot-full；老版本留下的 ~/.local/state/phone-lab 已经存在、新目录还没有时，继续用老的。",
    "paths.pc_state_dir": "电脑线的本机状态目录。",
    "paths.secrets_file": "密钥文件（KEY=VALUE 每行一个，权限 600），样例见 config/secrets.example.env。",
    "paths.legacy_secrets_file": "旧位置的密钥文件，secrets_file 里没有时才读；空 = 没有。",
    "paths.tl_root": "时间线目录。null=<data_root>/个人记录/时间线（旧环境变量 SKEL_TL_ROOT）。",
    "paths.understand_root": "理解产物目录。null=<tl_root>/理解（旧环境变量 SKEL_UNDERSTAND_ROOT）。",
    "paths.phones_root": "手机数据根。null=<data_root>/个人记录/手机。",
    "paths.pc_base": "电脑线原料/覆盖/摘要的根。null=<data_root>/个人记录/电脑（旧环境变量 PCLINE_BASE）。",
    "paths.pc_inbox": "电脑线清单目录。null=<data_root>/个人记录/时间线/inbox/电脑（旧环境变量 PCLINE_INBOX）。",
    "paths.pc_work": "电脑线理解阶段的工作目录。null=<pc_state_dir>/work（旧环境变量 PCLINE_WORK）。",
    "paths.dispatch_queue": "转告队列。null=<understand_root>/_dispatch/queue.jsonl（旧环境变量 SKEL_DISPATCH_QUEUE）。",
    "paths.ledger": "待办账本。null=<understand_root>/_ledger.json（旧环境变量 SKEL_LEDGER）。",
    "paths.answers": "飞书反馈记录 answers.jsonl。null=用 tl/status.py 里的默认（旧环境变量 SKEL_ANSWERS）。",
    "paths.projects_file": "项目清单（人物页/项目页写回的归属表）。null=<tl_root>/writeback_map.json（旧环境变量 QUERY_MAP）；文件不在 = 没有项目。",
    "paths.rules_learned": "学反馈攒下的规矩（每条一行）。null=<tl_root>/rules_learned.md；文件不在 = 没有。",
    "paths.outbox": "notify.kind=file 时消息落在这里（一天一个文件），同时重画网页 messages.html。null=<tl_root>/outbox。",
    "tools.python": "定时任务用的 Python（macOS 上 launchd 起的 Python 要已授权完全磁盘访问）。空 = 正在运行的这个 python；setup 会把运行它的 python 写进来。",
    "tools.asr_python": "语音识别用的 venv 里的 python。null=<lab_root>/asr/.venv/bin/python（Windows 是 asr\\.venv\\Scripts\\python.exe）。",
    "tools.adb": "adb（Android platform-tools）。",
    "tools.ffmpeg": "ffmpeg。",
    "tools.ffprobe": "ffprobe。",
    "tools.lark_cli": "飞书命令行 lark-cli（notify.kind=lark 才需要；launchd 里没有 node，所以用原生二进制）。",
    "tools.claude": "Claude 命令行（claude -p）。",
    "tools.codex": "Codex 命令行（可选）。",
    "tools.tailscale": "Tailscale 命令行（可选，用于手机远程连接和看网页）。",
    "tools.path_dirs": "给定时任务和子进程用的 PATH 目录列表。",
    "owner.name": "本人姓名，进所有提示词的「本人（姓名）」。必填。",
    "owner.aliases": "本人的自称、别名（用来在人物里剔除本人）。",
    "owner.address": "对外称谓（如「X 老师」），只用于 AI 代办替本人联系别人时的自我介绍；留空 = 不做 AI 代办。",
    "owner.address_names": "别人怎么称呼本人（通话里分清谁是谁用）。",
    "owner.tagline": "一句话身份（通话总结提示词的括号里），可留空。",
    "owner.bio": "一段身份简介，通话总结用来分清谁是本人；留空 = 按声道、称呼和内容判断。",
    "owner.wechat.nick": "本人的微信昵称（微信线用）。",
    "owner.wechat.wxids": "本人的微信号列表。",
    "owner.no_followup_weekdays": "AI 代办跟进不发的星期（0=周一 … 6=周日），默认周六周日不发。",
    "devices.file": "手机清单文件（devices.json，样例见 config/devices.example.json）。null=<配置目录>/devices.json（~/.config/personal-record/devices.json）；文件不在 = 没配手机，手机那条线画灰。",
    "devices.default": "默认设备 key（devices.json 里的键名）。",
    "devices.sources_mode": "手机数据来源模式 all|app|old。",
    "app.package": "手机上自写 App 的包名，跟装在手机上的那个 App 一致，不要改。",
    "web.port": "时间线网页服务端口。",
    "web.loopback": "本机地址。",
    "web.remote": "true=另绑 Tailscale 地址，手机也能开；false=只在本机。",
    "web.tailscale_ip": "这台电脑的 Tailscale IP。留空=自动取 tailscale ip -4。",
    "web.relay_port": "手机本机中转端口（手机 App 里编进去的默认值）。",
    "notify.kind": "none | file | lark。file（缺省）= 消息写进数据目录（paths.outbox），网页 messages.html 能看到；lark = 发飞书；none = 只写日志。",
    "notify.prefix": "每条消息的开头标签。",
    "notify.reply_prefixes": "在飞书里回答时可以用的开头词（或引用推送那条）。",
    "notify.lark.profile": "lark-cli 的 profile 名（lark-cli 登录时建）；留空 = 不带 --profile，用 lark-cli 默认的。",
    "notify.lark.as": "发消息的身份（bot）。",
    "notify.lark.chat_id": "飞书单聊 chat_id（oc_ 开头）。notify.kind=lark 时必填。",
    "notify.lark.legacy_chat_ids": "旧单聊 chat_id 列表（收回答时也读），没有就留空列表。",
    "notify.lark.owner_open_id": "本人飞书 open_id（ou_ 开头）。notify.kind=lark 时必填。",
    "bridge.organizer_session": "「个人记录整理」会话名（Claude 桌面版里的会话）。留空 = 不做会话转告。",
    "bridge.from_name": "转告消息里的「来自」名字。",
    "bridge.claude_send": "claude_send.py 路径（{vault} 会被替换成 paths.vault）；空 = 没有。",
    "bridge.codex_thread": "codex_thread.py 路径；空 = 没有。",
    "bots.own_regex": "正则列表（用 | 拼起来用）：本人自己的机器人/会话发来的汇报，不当成本人做的事。可留空列表。",
    "bots.feishu_pkg": "飞书 App 的手机包名。",
    "asr.provider": "语音转文字提供方（目前只有 minimax）。",
    "asr.base_url": "接口基址（旧环境变量 MINIMAX_BASE_URL）。",
    "asr.model": "模型名。",
    "asr.language": "识别语言。",
    "asr.env_key": "存 API key 的变量名（key 本身放环境变量或 secrets.env，不放这里）。",
    "asr.speaker_model": "声纹模型 ID（首次运行下载）。",
    "voice.others": "除本人外要打分的别人，列表，每项 {\"name\": \"姓名\", \"label\": \"一个字\"}（label 可不写，取姓名第一个字，重了自动加长）。"
                    "name 同时是声纹文件名 <手机数据>/voiceprint/<name>.npy（speaker_id.py enroll --name 建）；句子行里写成 本0.40/老0.30。留空 = 只有本人分。",
    "llm.auth_source": "子进程 claude -p 怎么认证：claude-settings-env=抄 ~/.claude/settings.json 的 env 块里的 ANTHROPIC_*；env=用当前环境变量；login=订阅登录。",
    "llm.config_file": "各步骤的模型档位文件。null=<lab_root>/scripts/skel/llm_config.json（旧环境变量 SKEL_LLM_CONFIG）。",
    "llm.pc_backend": "电脑线理解的后端（旧环境变量 PCLINE_BACKEND）。",
    "llm.wechat_backend": "微信线理解的后端（旧环境变量 WXL_LLM_BACKEND）。",
    "launchd.label_prefix": "定时任务标签前缀（macOS launchd；改了老任务要先卸载）。",
    "launchd.agents_dir": "plist 安装目录。",
    "locale.timezone": "时区。",
    "locale.lang": "子进程 LANG。",
    "lines.phone": "手机线（录音、位置、通知、App 使用）。",
    "lines.app": "手机端自写 App 的采集。",
    "lines.glasses": "眼镜线（要有眼镜 AIMB-G2 Pro）。缺省关。",
    "lines.pc": "电脑线（macOS 和 Windows 都能跑，能记的来源略有不同，缺口写进覆盖说明）。缺省关。",
    "lines.wechat": "微信线（要有一台开着 PC 微信的 Windows：本机就是它用 wechat.mode=local，否则 remote 经 ssh 读）。缺省关。",
    "lines.calls": "通话录音总结（小米系统通话录音）。",
    "features.edit": "综合判断一步和新格式发布。",
    "features.learn": "学反馈一步。",
    "features.judge": "研判一轮。",
    "features.writeback": "把决定/待办写回知识库人物页、项目页、决策账本（要 paths.vault 和对应的 wiki 结构）。缺省关。",
    "features.wiki_daypage": "每天在知识库里写一页日报（要 paths.vault）。缺省关。",
    "features.ai_followup": "AI 代办：替本人联系第三方（需要 owner.address）。缺省关。",
    "features.vault_digest": "电脑线读知识库当天的变化（要 paths.vault）。缺省关。",
    "skel_features": "整理新功能开关的本机覆盖：键和 scripts/skel/features.json 一样（edit、learn、judge、agent_todo、selfcheck、reconcile、auto_person、money_write、money_llm、person_facts、person_profile、ledger_dream、quick），值 true/false；写在这里的盖过 features.json，不用改仓库里的文件。缺省空 = 照 features.json。",
    "ledger_dream": "夜里核对账本（skel/ledger_dream.py，开关 ledger_dream）。dream_candidates：知识库做梦交来的候选账（知识库里的相对路径，如 .vault-meta/dream/candidates.jsonl），当本人原话证据读；空 = 不读。",
    "voice_commands": "录音里的语音关键词任务（skel/voice_cmd.py）：整理或快报时确定性预扫关键词命中片段并注入整理材料，由整理 AI 结合全天上下文裁决并安排执行。缺省关。",
    "voice_commands.enabled": "是否启用录音语音关键词扫描与任务承接。缺省关。",
    "voice_commands.triggers": "触发语音任务的关键词列表（建议 3–4 字日常极少说的词）。空 = 不触发。",
    "voice_commands.aliases": "可选：常见 ASR 同音错字白名单。",
    "voice_commands.pre_seconds": "命中关键词前截取的上下文秒数（缺省 60）。",
    "voice_commands.post_seconds": "命中关键词后最多截取的上下文秒数（缺省 240）。",
    "voice_commands.silence_gap_seconds": "命中后相邻句静默超过多少秒提前截断（缺省 30）。",
    "features.full_agent": "核对、研判、自查这几步（llm_config.json 里标 full 的）改成在知识库里起模型，带全部工具、不用逐个批准，自己去翻页和账本查。整理的材料里有别人发来的聊天、屏幕文字，里面夹带的指令有可能被模型照做，所以缺省关，也要配了 paths.vault 才生效；只在你信得过材料来源、自己的电脑上开。",
    "wechat.mode": "微信线跑法：留空=没装；local=本机就是开着 PC 微信的 Windows；remote=电脑是 Mac（或 Windows 上没开微信），经 SSH 读另一台开着 PC 微信的 Windows。",
    "wechat.decrypt_dir": "Windows 上放微信线运行环境的目录（windows/prepare.py 准备出来的）。local 缺省 %LOCALAPPDATA%\\DailyPilot\\wechat-decrypt；remote 必填，写 Windows 上的路径。",
    "wechat.python": "上面那个目录里 venv 的 python.exe。留空=<decrypt_dir>\\.venv\\Scripts\\python.exe。",
    "wechat.remote.host": "remote 模式：Windows 的主机名、地址，或 ~/.ssh/config 里的别名。",
    "wechat.remote.user": "remote 模式：登录 Windows 的用户（要读得了微信数据目录；最省事是开着微信的同一个账号）。别名里已写了用户就留空。",
    "wechat.remote.port": "remote 模式：SSH 端口，0=默认。",
    "wechat.remote.key": "remote 模式：私钥文件路径，留空=用 ssh 默认。",
    "wechat.remote.ssh": "remote 模式：ssh 命令（一般不用改）。",
    "wechat.group.mode": "群聊怎么收：involved=只收和本人有关的（本人发的、@本人、回复本人，加前后文）；none=不收群聊。",
    "wechat.group.exclude": "不收的群：群名里含这些字，或群 ID 等于它。",
    "wechat.group.drop_at_all": "别人发的 @所有人 不收。",
    "wechat.group.drop_bots": "群机器人、公众号推进群的消息不收。",
    "wechat.group.before_n": "本人发言（或被 @）前最多带几条前文。",
    "wechat.group.before_secs": "前文最多往前多少秒。",
    "wechat.group.after_n": "本人发言后最多带几条别人的回应。",
    "wechat.group.after_secs": "回应最多往后多少秒。",
    "wechat.voice": "取语音并转写。要在转写服务那边配 key（asr.env_key），没配就自动不取。",
    "wechat.ad_words_extra": "广告词表之外追加的词（私聊里本人从没回应、对方的话命中多个广告词，就不进摘要和清单）。",
    "schedule.noon.run_at": "中午整理起跑时刻。",
    "schedule.noon.cutoff": "中午整理的截止时刻（进缓存键和产物文件名，改了就是重做历史）。",
    "schedule.night.run_at": "凌晨整理起跑时刻（整理昨天全天）。",
    "schedule.retry.noon": "中午整理没发布时的自动重跑时刻列表。",
    "schedule.retry.night": "凌晨整理没发布时的自动重跑时刻列表。",
    "schedule.lines_due.noon": "中午整理要的线，文件要是这个时刻之后写的才算数。",
    "schedule.lines_due.night": "凌晨整理要的线，文件要是这个时刻之后写的才算数（24:00=次日 0 点）。",
    "schedule.lines.pc.midday": "电脑线午间跑批。",
    "schedule.lines.pc.night": "电脑线凌晨跑批。",
    "schedule.lines.pc.watchdog_midday": "电脑线午间看门狗。",
    "schedule.lines.pc.watchdog_night": "电脑线凌晨看门狗。",
    "schedule.lines.pc.fresh_after": "电脑线午间文件新鲜度基准（今天这个时刻之后写的）。",
    "schedule.lines.wechat.am_pre": "微信线上午预跑。",
    "schedule.lines.wechat.am_final": "微信线上午定稿。",
    "schedule.lines.wechat.guard_am": "微信线上午检查有没有交齐。",
    "schedule.lines.wechat.am_retry": "微信线上午没交齐的补跑。",
    "schedule.lines.wechat.night": "微信线凌晨跑。",
    "schedule.lines.wechat.night_retry": "微信线凌晨补跑列表。",
    "schedule.lines.wechat.guard_night": "微信线凌晨检查有没有交齐。",
    "schedule.dispatch.run_at": "转告/AI 代办每天几点发。",
    "schedule.dispatch.morning_from": "「上午」的事几点以后才交（小时）。",
    "schedule.dispatch.afternoon_from": "「下午」的事几点以后才交（小时）。",
    "schedule.quick.times": "白天快报（skel/quick.py，开关 quick）每天跑的时刻，如 [\"09:05\", \"11:05\", \"15:05\"]：只看上一轮之后这段，有新定下的事、新待办、办掉的才推。空 = 不排这个定时任务。",
    "ledger_dream.dream_candidates": "知识库做梦交来的候选账（知识库里的相对路径，如 .vault-meta/dream/candidates.jsonl）：夜里核对账本当本人原话证据读。空 = 不读。",
    "schedule.weekly.day": "周日整理时另存上一周的周报（星期几，0=周一 … 6=周日）。",
    "schedule.lines.pc.presence_seconds": "电脑线「在不在电脑前」每隔几秒采一次（0=不采）。",
    "schedule.phone.collect_minute": "每小时第几分钟读一次手机的通知和步数（计步服务零点清零，55 分能把 23:55 的也收进来）。",
    "schedule.phone.wifi_pull_seconds": "白天每隔几秒拉一次录音、定位并转写（0=关）。",
    "schedule.phone.battery_log_seconds": "每隔几秒读一次手机电量（0=关）。",
    "schedule.phone.ts_watchdog_seconds": "每隔几秒盯一次到手机的 Tailscale 线路、adb 重连、顺带查录音机健康（0=关）。",
    "schedule.phone.rec_resume_seconds": "每隔几秒查一次录音有没有被中断、中断了就重开（0=关）。",
    "schedule.phone.rec_rotate": "每天几点换一个新录音文件（空=不换）。",
    "schedule.phone.rec_morning": "每天几点开新录音文件（先强停旧的；空=不做）。",
    "schedule.phone.retention": "每天几点清理手机上已拉走的文件和数据目录里过期的原始内容（空=不清理）。",
    "schedule.phone.app_pull_seconds": "每隔几秒拉一次手机端 App 攒的数据（0=关）。",
    "schedule.phone.app_watch_seconds": "每隔几秒看护一次手机端 App 的运行状况（0=关）。",
    "schedule.phone.glasses_pull_seconds": "每隔几秒拉一次眼镜照片（0=关）。",
    "quiet.phone_rec.start": "夜里在家就停手机录音：开始（留空=不启用，缺省不启用）。",
    "quiet.phone_rec.end": "夜里在家就停手机录音：结束，这个时刻开新录音文件。",
    "quiet.phone_rec.max_stops": "一晚最多停几次。",
    "quiet.phone_away.start": "手机离家静默：开始（adb 连不上不报警，留空=不启用，缺省不启用）。",
    "quiet.phone_away.end": "手机离家静默：结束。",
    "quiet.alerts.start": "不打扰本人的时段：开始（00:00 起）。",
    "quiet.alerts.end": "不打扰本人的时段：结束。",
    "retention.daily_page_days": "人声音频和已处理原始录音保留天数。",
    "retention.wechat_days": "微信线原件保留天数。",
    "retention.ego_days": "Ego 浏览记录原件保留天数。",
    "retention.work_days": "电脑线中间文件保留天数。",
    "retention.ledger_archive_days": "人物页账本块里的行保留天数，更早的按月归档。",
    "pc.sources.claude": "读 Claude Code 会话记录（本人对 AI 说的话）。",
    "pc.sources.codex": "读 Codex 会话记录（本人对 AI 说的话）。",
    "pc.sources.browser": "读浏览历史（只取标题、域名、时间、停留，不存完整网址）。涉及隐私，缺省关；开了以后读 pc.browser 里列的浏览器。",
    "pc.claude.projects_dir": "Claude Code 会话目录。空 = $CLAUDE_CONFIG_DIR/projects 或 ~/.claude/projects。",
    "pc.claude.app_sessions_dirs": "Claude 桌面 App 的会话登记目录列表（给会话标题用）。空 = 按平台猜，找不到就用转录里的标题。",
    "pc.codex.home": "Codex 目录。空 = $CODEX_HOME 或 ~/.codex。",
    "pc.browser.auto": "按平台自动找默认资料的浏览器：chrome、edge、brave、ego（ego 只有 macOS）。",
    "pc.browser.history_files": "额外的浏览历史库（Chromium 系的 History 文件全路径），别的资料或别的浏览器写在这里。",
    "pc.browser.ai_window_detect": "这些浏览器按「窗口号 + 跳转方式」区分本人窗口和 AI 窗口（给由 AI 驱动的浏览器用）；其余浏览器的访问都算本人的。",
    "pc.presence.window_title": "Windows 采样器要不要记前台窗口标题（只存本机和你的数据目录，不进给模型的材料）。macOS 采样器不记标题。",
    "pc.presence.title_skip_apps": "这些软件（名字里含这些词，不分大小写）的窗口标题不记，比如密码管理器。",
    "pc.app_names": "前台软件显示名补充，每条写 \"软件标识=显示名\"：macOS 用 bundle id，Windows 用 exe 名（如 \"notepad++.exe=Notepad++\"）。",
    "pc.chat.forward_patterns": "别处（比如聊天机器人）转进 AI 会话里的本人原话的识别正则列表：第 1 个括号是原话，{owner} 会换成 owner.name 和 owner.aliases。空 = 不识别转进来的话。",
    "phone.app_package": "Daily Pilot 安卓 App 的包名（命令接口、文件目录、拉起广播都由它推出）。装了自己编译的版本改了包名才需要改。",
    "phone.app_authority": "App 命令接口的 authority。空 = <app_package>.ctl。",
    "phone.app_files_dir": "App 在手机上的文件目录。空 = /sdcard/Android/data/<app_package>/files。",
    "phone.app_log_name": "App 在 files/ 下写的运行日志文件名。",
    "phone.app_source_dir": "App 源码目录（相对 engine/）。里面有 deploy.sh 时 app.py install 用它编译安装；没有（Daily Pilot 自带的伴侣 App）就交给 daily-pilot phone setup。",
    "phone.connect.order": "连手机的方式和先后：usb（插线）、lan（同一局域网的无线调试）、tailscale（私网）。缺省 usb 然后 lan。",
    "phone.connect.adb_port": "局域网和私网地址没写端口时补的 adb 端口（adb tcpip 开的 5555）。",
    "phone.control.allow_send": "允许替主人给真人发消息（phone_send.py 闸门、phone_task.py send、wx send/say）。缺省 false；打开后仍然只经 phone_send.py 的闸门发。",
    "phone.control.mobilecli_path": "mobilecli（可选，FSL 许可，不随仓库发）的路径；空 = 到 PATH 里找，找不到就退回 adb 和 OCR。",
    "phone.control.jev": "允许 go/pick 把最近几条聊天文字发给外部服务 Jev（TypeSafe）做决策，还要有 TYPESAFE_API_KEY。缺省 false。",
    "phone.control.avoid_minutes": "手机任务每小时避开的分钟段，如 5-12（和别的定时会话错开）；空 = 不避开。",
    "phone.mirror.enabled": "手机操作时把手机画面投到电脑上（scrcpy 只读窗口）；条件做得到（有 ADB、有桌面）时强制：没开起来这次手机操作就不做，做不到（没 ADB、没桌面）的不拦。这里的 enabled 不起作用（防止被改掉），唯一的开关是产品配置文件 phone.mirror.enabled，只有本人手工改。AI 停手一会儿窗口自己收起（close_after），人也可以随时关；下次操作手机时没开着就会再弹出。",
    "phone.mirror.allow_control": "允许人在投屏窗口里手动点、打字操控手机（只给人用，AI 一律走 ph.py 等命令，不用鼠标点投屏窗口）。缺省 false：只能看不能点；改了以后下次操作手机时窗口按新设置重开。开着它时窗口不会自动收起（人在窗口里点，程序看不出来），用完改回 false。",
    "phone.mirror.always_on_top": "投屏窗口置顶：不抢键盘焦点，又不会被最大化的软件盖住。缺省 true。",
    "phone.mirror.window_height": "投屏窗口高度（像素）；0 = 让 scrcpy 自己定。",
    "phone.mirror.window_x": "投屏窗口左上角横坐标（像素）。",
    "phone.mirror.window_y": "投屏窗口左上角纵坐标（像素）。",
    "phone.mirror.max_size": "投屏画面的最长边（像素），越小越省带宽。",
    "phone.mirror.max_fps": "投屏帧率上限（只省传输；开着投屏时手机照样按屏幕刷新率多画一遍）。",
    "phone.mirror.close_after": "AI 停手多少秒后自动收起投屏窗口，缺省 60；0 = 不自动收起，由人自己关。开着投屏时手机每帧要多画一遍，拿在手里滑动会卡。",
    "phone.mirror.scrcpy_path": "scrcpy 的路径。空 = 先找 daily-pilot phone mirror install 装的那份，再到 PATH 里找。",
    "phone.xiaomi_recorder": "把小米系统录音机当兜底录音机管（体检、夜间在家停开、App 录音掉了拉起它）。只有小米手机有这个录音机，缺省 false。",
    "phone.gpslogger": "把 GPSLogger 当后备定位管（App 定位没出点时重启它）。缺省 false。",
    "phone.home_wifi": "家里的 Wi-Fi 名称列表，夜间在家判断没有新鲜定位时的最后一档；可空。",
    "phone.work_wifi": "公司的 Wi-Fi 名称列表，sync_places.py 同步地点到 App 时用（定位旧了靠它判断在公司）；可空。",
    "phone.health.battery_alert_pct": "手机体检：电量低于这个百分比且没充电就提醒；0 = 不提醒。",
    "phone.health.free_gb_alert": "手机体检：剩余空间低于这么多 GB 就提醒；0 = 不提醒。",
    "phone.watchdog.refused_alert_hours": "私网通、5555 连不上多久（小时）后提醒本人去 App 点「恢复远程控制」；列表有几项最多提醒几次。",
    "comic.out_dir": "连环画的记录目录（交给产品的内容、画完的记号、模型的回答）。null=<data_root>/个人记录/连环画。页面本身在产品设置的输出目录的 story/ 下。",
    "comic.dp_home": "画连环画用的 Daily Pilot 设置目录。空=DAILY_PILOT_HOME，没有就 ~/.daily-pilot（setup 会把它的输出目录指到 comic.out_dir、登记手机）。",
    "comic.dp_app": "画连环画用的 Daily Pilot 程序目录。空=完整档所在的这份；想不受开发影响就指向一份钉住的发布版。",
    "comic.model": "写连环画用的模型（claude -p 的 --model），缺省 sonnet。",
    "comic.effort": "写连环画的推理强度，缺省 high。",
    "schedule.comic.times": "每日连环画每天跑几次（HH:MM 列表）：画过的不重画，整理还没发布就等下一次；空列表 = 不画。缺省 08:10、10:10、14:10。",
    "update.auto": "已不用（老配置留下的键，写什么都不起作用）：更新用 daily-pilot update，看有没有新版用 daily-pilot check-update。",
    "update.time": "已不用（老配置留下的键）。",
}
# 样例文件里个人类键的示例值（新人要改）
EXAMPLE_VALUES = {
    "paths.data_root": "~/DailyPilotData/full",
    "paths.vault": "",
    "owner.name": PLACEHOLDER, "owner.aliases": [PLACEHOLDER], "owner.address": "", "owner.address_names": [],
    "owner.tagline": "", "owner.bio": "", "owner.wechat.nick": "", "owner.wechat.wxids": [],
    "web.tailscale_ip": "", "web.remote": False,
    "notify.kind": "file",
    "notify.lark.chat_id": "", "notify.lark.legacy_chat_ids": [], "notify.lark.owner_open_id": "",
    "bots.own_regex": [],
    "bridge.organizer_session": "",
    "devices.file": "~/.config/personal-record/devices.json",
}
# doctor --init（不加 --full）只写这些：新人最小配置（数据目录用缺省，不用动；没配手机、没知识库、不发飞书也能跑）
MIN_KEYS = ["owner.name", "paths.data_root", "notify.kind", "lines.phone", "lines.pc", "lines.wechat", "lines.glasses"]


# ============================================================================ 小工具
class ConfigError(Exception):
    """配置文件读不出来、写错了。"""


class ConfigMissing(ConfigError):
    """个人类（★）键或必填键没配。消息里写明在哪个文件配哪个键。"""

    def __init__(self, key, message):
        super().__init__(message)
        self.key = key


class HM(NamedTuple):
    """一天里的时刻。"24:00" 表示次日 0 点（hour=24）。可以和 (h, m) 元组比较、排序。"""
    hour: int
    minute: int

    @property
    def minutes(self):
        return self.hour * 60 + self.minute

    def __str__(self):
        return f"{self.hour:02d}:{self.minute:02d}"


class VoiceSlot(NamedTuple):
    """一个声纹槽（除本人外要打分的一个别人）。name：声纹文件名（<手机数据>/voiceprint/<name>.npy）也是提示词里的称呼；
    label：句子行里分数前的短标签（本0.40/老0.30 里的「老」）。"""
    name: str
    label: str


VOICE_OWNER_LABEL = "本"                               # 本人分的标签，别人的标签不能占用
_VOICE_LABEL_BAD = re.compile(r"[\s/\\·\[\]【】()（）0-9.:：,，;；`]")     # 标签后面紧跟分数（老0.30），不能含数字、分隔符、括号、空白
_VOICE_NAME_BAD = re.compile(r"[/\\\x00]")                              # 名字是文件名，不能带路径分隔符
VOICE_RESERVED_NAMES = ("本人",)                        # 本人自己的声纹文件叫 本人.npy，不算「别人」


def norm_voice_slots(raw, owner_names=()):
    """voice.others 的原始值 → ([VoiceSlot], [问题说明])。

    每项可以是姓名字符串，也可以是 {"name": 姓名, "label": 一个字}。label 不写取姓名第一个字；和前面的别人、和「本」重了就取姓名更长的前缀（先到先得：
    老陈 → 老，后面的老周 → 老周，加人不会改前面人的标签）；明确写了的 label 优先保留，写得不合规（带数字、斜杠……或重复）的忽略并记问题，改用自动取的。
    写错的项跳过并记问题，**不抛错**：整理不能因为一项配错整个停摆，doctor 会把问题列出来。顺序保持配置里的顺序（它决定句子行里分数的先后）。"""
    problems = []
    if raw in (None, "", []):
        return [], problems
    if not isinstance(raw, list):
        return [], [f"voice.others 应该是列表，现在是 {type(raw).__name__}"]
    owner = {x.strip() for x in owner_names if isinstance(x, str) and x.strip()} | set(VOICE_RESERVED_NAMES)
    items, seen = [], set()
    for i, x in enumerate(raw, 1):
        if isinstance(x, str):
            name, label = x, ""
        elif isinstance(x, dict):
            name, label = x.get("name"), x.get("label")
        else:
            problems.append(f"voice.others 第 {i} 项应该是姓名或 {{name, label}}，现在是 {type(x).__name__}")
            continue
        name = name.strip() if isinstance(name, str) else ""
        label = label.strip() if isinstance(label, str) else ""
        if not name:
            problems.append(f"voice.others 第 {i} 项没有 name")
        elif PLACEHOLDER in name:
            problems.append(f"voice.others 第 {i} 项还是占位 {PLACEHOLDER}")
        elif _VOICE_NAME_BAD.search(name) or name.startswith("."):
            problems.append(f"voice.others 第 {i} 项的名字 {name!r} 不能当文件名用（不能带 / 或 \\，不能以 . 开头）")
        elif name in owner:
            problems.append(f"voice.others 第 {i} 项 {name!r} 是本人，本人分已经单独有了，不用列在这里")
        elif name in seen:
            problems.append(f"voice.others 里 {name!r} 写了两次，后面那次忽略")
        else:
            seen.add(name)
            items.append([name, label])
    used = {VOICE_OWNER_LABEL}
    for it in items:                               # 先占住明确写了的 label（合规且不重复的）
        name, label = it
        if not label:
            continue
        if _VOICE_LABEL_BAD.search(label) or label in used:
            problems.append(f"{name} 的 label {label!r} " + ("重复了或和本人的「本」重了" if label in used else "不能带数字、斜杠、括号、空白") + "，改用自动取的")
            it[1] = ""
        else:
            used.add(label)
    out = []
    for name, label in items:
        if not label:
            for k in range(1, len(name) + 1):      # 姓名的最短前缀，不和别人、和「本」重
                cand = name[:k]
                if cand not in used and not _VOICE_LABEL_BAD.search(cand):
                    label = cand
                    break
            if not label:
                problems.append(f"{name} 取不出不重复的 label，这一项忽略（请手写一个 label）")
                continue
            used.add(label)
        out.append(VoiceSlot(name, label))
    return out, problems


def _parts(key):
    return key.split(".")


def _get_in(d, parts):
    for p in parts:
        if not isinstance(d, dict) or p not in d:
            raise KeyError(".".join(parts))
        d = d[p]
    return d


def _set_in(d, parts, value):
    for p in parts[:-1]:
        nxt = d.get(p)
        if not isinstance(nxt, dict):
            nxt = d[p] = {}
        d = nxt
    d[parts[-1]] = value


def _leaves(d, prefix=""):
    """(点号键, 值)：字典往下走，其余（含列表）当叶子。"""
    for k, v in d.items():
        if k.startswith("_"):
            continue
        key = prefix + k
        if isinstance(v, dict):
            yield from _leaves(v, key + ".")
        else:
            yield key, v


def _empty_like(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return 0
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    return None if v is None else ""


def _is_empty(v):
    if v is None or v == "" or v == [] or v == {}:
        return True
    if isinstance(v, str):
        return PLACEHOLDER in v
    if isinstance(v, list):
        return any(isinstance(x, str) and PLACEHOLDER in x for x in v)
    return False


def _env_name(key):
    return "PR__" + "__".join(p.upper() for p in _parts(key))


def _snippet(key, value="…"):
    d = {}
    _set_in(d, _parts(key), value)
    return json.dumps(d, ensure_ascii=False)


def defaults_for():
    """DEFAULTS 的拷贝（缺省值本来就是给新用户的）。"""
    return copy.deepcopy(DEFAULTS)


def _coerce(raw, like, key):
    """环境变量的字符串按缺省值的类型转。"""
    s = raw.strip()
    if isinstance(like, bool):
        if s.lower() in ("1", "true", "yes", "on", "是"):
            return True
        if s.lower() in ("0", "false", "no", "off", "否", ""):
            return False
        raise ConfigError(f"环境变量 {_env_name(key)}={raw!r} 不是布尔值（true/false）")
    if isinstance(like, int):
        try:
            return int(s)
        except ValueError:
            raise ConfigError(f"环境变量 {_env_name(key)}={raw!r} 不是整数") from None
    if isinstance(like, list):
        if s.startswith("["):
            try:
                v = json.loads(s)
            except ValueError as e:
                raise ConfigError(f"环境变量 {_env_name(key)} 不是合法的 JSON 列表：{e}") from None
            if isinstance(v, list):
                return v
        return [x.strip() for x in s.split(",") if x.strip()]
    if like is None:   # 可空的路径类键，或 require_mount
        if s.lower() in ("true", "false"):
            return s.lower() == "true"
        if s.lower() in ("null", "auto"):
            return None
    return raw


def _parse_hm(text, key="?"):
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(text))
    if not m:
        raise ConfigError(f"{key} 不是 HH:MM 格式：{text!r}")
    h, mi = int(m.group(1)), int(m.group(2))
    if mi > 59 or h > 24 or (h == 24 and mi != 0):
        raise ConfigError(f"{key} 的时刻不合法：{text!r}")
    return HM(h, mi)


def _parse_env_file(path):
    """KEY=VALUE，每行一个，# 开头是注释，值两边的引号去掉（同 audio_proc.py:load_env 的口径，多认一个 export 前缀）。"""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return out
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        if s.startswith("export "):
            s = s[7:].lstrip()
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


# ============================================================================ 配置对象
class Config:
    """一次合并的结果。模块级函数用 os.environ 建一个单例；测试可以自己传 env/home/文件路径，不用改全局。

    env：环境变量字典（默认 os.environ 的拷贝）；home：家目录（默认 env 里的 HOME，再默认 expanduser）；
    repo_config / user_config：② ③ 两层的文件路径（默认见模块头）；strict=False 时读不出来的文件只记在 .errors 里（doctor 用）。"""

    def __init__(self, env=None, home=None, lab_root=None, repo_config=None, user_config=None, strict=True):
        self.env = dict(os.environ if env is None else env)
        self.home = (home or self.env.get("HOME") or os.path.expanduser("~")).rstrip("/") or "/"
        self.lab_root = lab_root or LAB_ROOT
        self.repo_config = repo_config if repo_config is not None else os.path.join(self.lab_root, "config", "personal-record.json")
        self.user_config = user_config if user_config is not None else os.path.join(self.home, ".config", "personal-record", "config.json")
        self.files = []          # [(层名, 路径, 是否读到)]
        self.errors = []         # [(来源, 说明)]
        self.origin = {}         # 点号键 → 层名（只记被 ②–⑥ 层显式设过的）
        self.unknown = []        # [(层名, 点号键)]：文件里有、DEFAULTS 里没有的键（多半是拼错）
        self.data = defaults_for()
        self._load_files()
        self._apply_pr_env()
        self._apply_aliases()
        if strict and self.errors:
            raise ConfigError("；".join(f"{w}：{m}" for w, m in self.errors))

    # ---------------------------------------------------------------- 合并
    def _note(self, layer, key):
        self.origin[key] = layer
        if key.split(".")[0] in FREE_DICTS:        # 键由别处定义的整段（如 skel_features 的开关名在 skel/features.py），不算拼错
            return
        try:
            _get_in(DEFAULTS, _parts(key))
        except KeyError:
            self.unknown.append((layer, key))

    def _merge(self, dst, src, layer, prefix=""):
        for k, v in src.items():
            if k.startswith("_"):
                continue
            key = prefix + k
            if isinstance(dst.get(k), dict) and not isinstance(v, dict):
                self.errors.append((layer, f"{key} 应该是一段配置（JSON 对象，含子键），不是 {type(v).__name__}"))
            elif isinstance(v, dict) and isinstance(dst.get(k), dict):
                self._merge(dst[k], v, layer, key + ".")
            elif isinstance(v, dict):    # DEFAULTS 里没有的整段
                dst[k] = {}
                self._merge(dst[k], v, layer, key + ".")
            else:
                dst[k] = copy.deepcopy(v)
                self._note(layer, key)

    def _load_files(self):
        layers = [("仓库共享配置", self.repo_config, False), ("本机配置", self.user_config, False)]
        pc = (self.env.get("PR_CONFIG") or "").strip()
        if pc:
            layers.append(("PR_CONFIG", self._expand(pc), True))
        for label, path, must in layers:
            if not os.path.isfile(path):
                self.files.append((label, path, False))
                if must:
                    self.errors.append((label, f"{path} 不存在"))
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    obj = json.load(f)
                if not isinstance(obj, dict):
                    raise ValueError("最外层必须是 JSON 对象")
            except (OSError, ValueError) as e:
                self.files.append((label, path, False))
                self.errors.append((label, f"{path} 读不出来：{e}"))
                continue
            if isinstance(obj.get("schema"), int) and obj["schema"] > DEFAULTS["schema"]:
                self.errors.append((label, f"{path} 的 schema={obj['schema']} 比本模块（{DEFAULTS['schema']}）新，先更新 prconfig.py"))
                self.files.append((label, path, False))
                continue
            self.files.append((label, path, True))
            self._merge(self.data, obj, label)

    def _apply_pr_env(self):
        for name in sorted(self.env):
            if not name.startswith("PR__"):
                continue
            parts = [p.lower() for p in name[4:].split("__")]
            if not parts or any(not p for p in parts):
                self.errors.append(("环境变量", f"{name} 的层级写法不对（用 PR__SECTION__KEY=值，层级之间双下划线）"))
                continue
            key = ".".join(parts)
            try:
                like = _get_in(DEFAULTS, parts)
            except KeyError:
                like = ""
            if isinstance(like, dict):
                self.errors.append(("环境变量", f"{name} 指向的是一整段配置，请指到具体的键"))
                continue
            try:
                value = _coerce(self.env[name], like, key)
            except ConfigError as e:
                self.errors.append(("环境变量", str(e)))
                continue
            _set_in(self.data, parts, value)
            self._note("环境变量 PR__", key)

    def _apply_aliases(self):
        for var, key, kind in OLD_ENV_ALIASES:
            raw = self.env.get(var)
            if not raw:
                continue
            if kind == "csv_true":
                for n in raw.replace(" ", "").split(","):
                    if n and n in DEFAULTS.get(key, {}):
                        _set_in(self.data, [key, n], True)
                        self.origin[f"{key}.{n}"] = f"旧环境变量 {var}"
                continue
            _set_in(self.data, _parts(key), raw)
            self.origin[key] = f"旧环境变量 {var}"

    # ---------------------------------------------------------------- 取值
    def _expand(self, text):
        text = str(text)
        if text == "~" or text.startswith(("~/", "~\\")):
            out = self.home + text[1:]
            return os.path.normpath(out) if os.name == "nt" else out        # Windows：~/a/b 展开成 家目录\a\b，不混着 / 和 \
        return text

    def _subst(self, text):
        """{vault} 等占位（str.replace，不用 format，免得碰到路径里的花括号）。占位指向的键是空的（比如没有知识库），整个值作废返回 ""。"""
        for name, key in (("{vault}", "paths.vault"), ("{lab_root}", "paths.lab_root"), ("{data_root}", "paths.data_root"), ("{state_dir}", "paths.state_dir")):
            if name in text:
                val = self._path_raw(key)
                if not val:
                    return ""
                text = text.replace(name, val)
        return text

    def get(self, key, default=_UNSET):
        """原样取值（深拷贝）。None = 没显式配（派生类的键用 path() 取推出来的值）。键不存在：给了 default 就返回它，没给 KeyError。"""
        try:
            return copy.deepcopy(_get_in(self.data, _parts(key)))
        except KeyError:
            if default is _UNSET:
                raise KeyError(f"未知配置键：{key}") from None
            return default

    def _derived(self, key):
        j = os.path.join
        p = self._path_raw
        base = self._raw("paths.base_dir_name")
        table = {
            "paths.lab_root": lambda: self.lab_root,
            "paths.tl_root": lambda: j(p("paths.data_root"), base, "时间线") if p("paths.data_root") else "",
            "paths.understand_root": lambda: j(p("paths.tl_root"), "理解") if p("paths.tl_root") else "",
            "paths.phones_root": lambda: j(p("paths.data_root"), base, "手机") if p("paths.data_root") else "",
            "paths.pc_base": lambda: j(p("paths.data_root"), base, "电脑") if p("paths.data_root") else "",
            "paths.pc_inbox": lambda: j(p("paths.data_root"), base, "时间线", "inbox", "电脑") if p("paths.data_root") else "",
            "paths.pc_work": lambda: j(p("paths.pc_state_dir"), "work"),
            "paths.dispatch_queue": lambda: j(p("paths.understand_root"), "_dispatch", "queue.jsonl") if p("paths.understand_root") else "",
            "paths.ledger": lambda: j(p("paths.understand_root"), "_ledger.json") if p("paths.understand_root") else "",
            "paths.projects_file": lambda: j(p("paths.tl_root"), "writeback_map.json") if p("paths.tl_root") else "",
            "paths.rules_learned": lambda: j(p("paths.tl_root"), "rules_learned.md") if p("paths.tl_root") else "",
            "paths.outbox": lambda: j(p("paths.tl_root"), "outbox") if p("paths.tl_root") else "",
            "comic.out_dir": lambda: j(p("paths.data_root"), base, "连环画") if p("paths.data_root") else "",
            "tools.asr_python": lambda: j(p("paths.lab_root"), "asr", ".venv", *(("Scripts", "python.exe") if os.name == "nt" else ("bin", "python"))),      # venv 里的 python：Windows 在 Scripts\python.exe
            "devices.file": lambda: j(os.path.dirname(self.user_config), "devices.json"),
            "llm.config_file": lambda: j(p("paths.lab_root"), "scripts", "skel", "llm_config.json"),
        }
        fn = table.get(key)
        return fn() if fn else ""

    def _raw(self, key):
        return _get_in(self.data, _parts(key))

    def _path_raw(self, key):
        v = self._raw(key)
        if v in (None, ""):
            v = self._derived(key)
        out = self._expand(self._subst(v)) if v else ""
        if key == "paths.state_dir" and out and v == DEFAULTS["paths"]["state_dir"]:
            # 没显式配 state_dir：缺省目录还不存在、而老版本的缺省目录（~/.local/state/phone-lab）已经有了，就继续用老的，免得升级后日志和锁换地方
            old = self._expand("~/.local/state/phone-lab")
            if not os.path.isdir(out) and os.path.isdir(old):
                return old
        return out

    def path(self, key):
        """路径：显式配的优先，没配的用推出来的（tl_root、tools.asr_python 等）；展开 ~ 和 {vault} 等占位；没有就返回 ""。"""
        return self._path_raw(key)

    def tool(self, name):
        """工具路径：配置里的在就用；不在，且没有任何一层显式配过它，就到 PATH（加 tools.path_dirs）里按名字找；
        都没有：配置里写了路径的原样返回（doctor 会标红）；配置是空的（缺省）返回工具名本身（如 "adb"，子进程调用时由系统再找一次，找不到就是 FileNotFoundError）。
        python 没配时是正在运行的这个解释器（sys.executable），不去 PATH 里碰运气（可能碰到系统自带的旧版）。"""
        key = name.replace("-", "_")
        if key not in TOOL_KEYS:
            raise KeyError(f"未知工具：{name}（可用：{', '.join(TOOL_KEYS)}）")
        full = "tools." + key
        p = self._path_raw(full)
        if p and os.path.exists(p):
            return p
        exe = TOOL_EXE.get(key)
        pinned = full in self.origin and self._raw(full) != _get_in(DEFAULTS, _parts(full))     # 文件里照抄缺省值的不算「显式指定」
        if not pinned:
            if key == "python" and not p:
                return sys.executable
            if exe:
                found = shutil.which(exe, path=os.pathsep.join([self.env.get("PATH", ""), self.child_path()]))
                if found:
                    return found
                for known in TOOL_KNOWN.get(key, ()):        # 官方安装包的标准位置（不在 PATH 里）
                    if os.path.exists(known):
                        return known
        return p or exe or ""

    def child_path(self, skip=(), only=None):
        """子进程/定时任务用的 PATH 串（tools.path_dirs，~ 已展开，顺序不变）。
        几处老代码给子进程的 PATH 比完整那串少几个目录（比如不带 ~/.local/npm-global/bin），为了「这台机器上拼出来的字符串一字不差」，
        skip=（要去掉的目录）、only=（只留这几个目录）按 path_dirs 里的写法或展开后的写法都行；不在 path_dirs 里的目录忽略，不会凭空加进去。"""
        dirs = [self._expand(d) for d in self._raw("tools.path_dirs")]
        if only is not None:
            keep = {self._expand(d) for d in only}
            dirs = [d for d in dirs if d in keep]
        drop = {self._expand(d) for d in skip}
        return os.pathsep.join(d for d in dirs if d not in drop)

    def require(self, key):
        """必填/个人类键：没配（空、None、含 REPLACE_ME 占位）抛 ConfigMissing，消息写明在哪个文件配哪个键。"""
        v = self.get(key)
        if v in (None, "") and self._derived(key):
            v = self._derived(key)
        if _is_empty(v):
            why = "还是占位 REPLACE_ME" if PLACEHOLDER in json.dumps(v, ensure_ascii=False) else "没配"
            if key in PERSONAL:
                why += "；个人类的键没有缺省值，要自己配"
            help_ = HELP.get(key, "")
            raise ConfigMissing(key, f"配置缺少 {key}（{why}）。{help_}\n"
                                     f"  请在 {USER_CONFIG_SHOW} 里加上：{_snippet(key)}\n"
                                     f"  或设环境变量 {_env_name(key)}=…；样例见 {EXAMPLE_CONFIG}；"
                                     f"运行 `python3 {os.path.join(HERE, 'prconfig.py')} doctor` 看全部缺项。")
        return copy.deepcopy(v)

    # ---------------------------------------------------------------- 数据目录（原来的「外接盘在不在」守卫）
    def need_mount(self, root=None):
        """数据目录要不要求是挂载点：paths.require_mount 写了 true/false 就照它；没写（null）= 自动：在 /Volumes/ 下才要求。"""
        rm = self._raw("paths.require_mount")
        if rm is None:
            return str(root if root is not None else self.path("paths.data_root")).startswith("/Volumes/")
        return bool(rm)

    def disk_problem(self, root=None, create=False):
        """数据目录能不能用：能用返回 ""，不能用返回一句说清的话。要求挂载点的（/Volumes/ 下）必须是挂载点；普通目录存在就行，不存在且 create=True 时建出来。
        root 不给就用 paths.data_root（测试里换了模块里的 DISK 变量时把它传进来）。"""
        root = root if root is not None else self.path("paths.data_root")
        if not root:
            return f"数据目录没配（paths.data_root）。在 {USER_CONFIG_SHOW} 里加上：{_snippet('paths.data_root', '~/DailyPilotData/full')}"
        if self.need_mount(root):
            if not os.path.ismount(root):
                return f"外接硬盘没插：{root} 不在（它在 /Volumes/ 下，要求是挂载点；数据放普通目录的话，把 paths.require_mount 设成 false）"
            return ""
        if os.path.isdir(root):
            return ""
        if create:
            try:
                os.makedirs(root, exist_ok=True)
                return ""
            except OSError as e:
                return f"数据目录 {root} 不存在，也建不出来（{e}）；在 {USER_CONFIG_SHOW} 里改 paths.data_root"
        return f"数据目录 {root} 还没有（第一次运行会建出来）"

    def owner_name(self):
        return self.require("owner.name")

    def _voice(self):
        owner = [self._opt_text("owner.name"), *[x for x in (self.get("owner.aliases", []) or []) if isinstance(x, str)]]
        return norm_voice_slots(self.get("voice.others", []), owner)

    def voice_slots(self):
        """声纹槽：除本人外要给每句话打分的别人 [VoiceSlot(name, label)]，顺序同配置。没配（新主机的缺省）= 空列表，句子行里只有本人分。"""
        return self._voice()[0]

    def voice_problems(self):
        """voice.others 里被忽略的项和原因（doctor 用）。"""
        return self._voice()[1]

    # 提示词里能用的本人变量（第 3 步）。没配的可选项按下面的规则退化，不抛错；owner_name 必填，没配抛 ConfigMissing。
    PROMPT_VARS = ("owner_name", "owner_address", "owner_tagline", "owner_call_name", "owner_bio")

    def _opt_text(self, key):
        v = self.get(key, "")
        return v.strip() if isinstance(v, str) and PLACEHOLDER not in v else ""

    def prompt_var(self, name):
        """owner_name 本人姓名；owner_address 对外称谓（没配用姓名）；owner_tagline 一句话身份（可空）；
        owner_call_name 别人怎么称呼本人（address_names 第一个，没配用姓名）；owner_bio 身份简介（可空）。"""
        if name == "owner_name":
            return self.owner_name()
        if name == "owner_address":
            return self._opt_text("owner.address") or self.owner_name()
        if name == "owner_tagline":
            return self._opt_text("owner.tagline")
        if name == "owner_call_name":
            names = [x for x in (self.get("owner.address_names", []) or []) if isinstance(x, str) and x.strip() and PLACEHOLDER not in x]
            return names[0] if names else self.owner_name()
        if name == "owner_bio":
            v = self.get("owner.bio", "")
            return v.strip("\n") if isinstance(v, str) and PLACEHOLDER not in v else ""
        raise KeyError(f"未知提示词变量：{name}")

    def fill_owner(self, text, **extra):
        """把提示词文本里的 {owner_name} 等占位换成配置里的值（用 str.replace 指定占位符，不用 str.format：提示词里有 JSON 示例的花括号）。
        没有占位符的文本原样返回，不读配置；缓存键要在这一步之后算。extra：额外变量（值可以是函数，用到才调用），如 key_people。"""
        if not text or "{" not in text:
            return text
        for k in self.PROMPT_VARS + tuple(extra):
            ph = "{" + k + "}"
            if ph in text:
                v = extra[k] if k in extra else self.prompt_var(k)
                text = text.replace(ph, str(v() if callable(v) else v))
        return text

    def time(self, key, default=_UNSET):
        v = self.get(key)
        if isinstance(v, str) and v.strip() and PLACEHOLDER not in v:
            return _parse_hm(v, key)
        if default is not _UNSET:
            return default
        self.require(key)       # 空或占位：抛 ConfigMissing
        raise ConfigError(f"{key} 不是 HH:MM 字符串：{v!r}")

    def times(self, key):
        v = self.get(key)
        if not isinstance(v, list):
            raise ConfigError(f"{key} 不是时刻列表")
        return [_parse_hm(x, key) for x in v]

    # ---------------------------------------------------------------- 密钥
    def secret_sources(self):
        return [("secrets_file", self._path_raw("paths.secrets_file")), ("legacy_secrets_file", self._path_raw("paths.legacy_secrets_file")),
                ("typesafe_env", self._expand("~/.config/typesafe/env"))]

    def secret_where(self, name):
        """密钥在哪儿找到的（环境变量/文件名）；没有返回 ""。不返回值。"""
        if (self.env.get(name) or "").strip():
            return "环境变量"
        for label, p in self.secret_sources():
            if p and (_parse_env_file(p).get(name) or "").strip():
                return label
        return ""

    def secret(self, name):
        """密钥的值：环境变量 → secrets.env → 旧位置（paths.legacy_secrets_file）→ ~/.config/typesafe/env。没有返回 ""。返回值不要打印、不要写日志。"""
        v = (self.env.get(name) or "").strip()
        if v:
            return v
        for _, p in self.secret_sources():
            v = (_parse_env_file(p).get(name) or "").strip() if p else ""
            if v:
                return v
        return ""

    # ---------------------------------------------------------------- 导出
    def as_dict(self):
        return copy.deepcopy(self.data)

    def masked(self):
        d = self.as_dict()
        for k in MASK_ON_SHOW:
            try:
                v = _get_in(d, _parts(k))
            except KeyError:
                continue
            _set_in(d, _parts(k), [("***" if x else x) for x in v] if isinstance(v, list) else ("***" if v else v))
        return d


# ============================================================================ 模块级 API（单例，读一次缓存）
_CFG = None


def config():
    global _CFG
    if _CFG is None:
        _CFG = Config()
    return _CFG


def reload():
    """丢掉缓存，下次用到时按当前环境变量和文件重读（测试用）。"""
    global _CFG
    _CFG = None


def get(key, default=_UNSET):
    return config().get(key, default)


def path(key):
    return config().path(key)


def tool(name):
    return config().tool(name)


def require(key):
    return config().require(key)


def full_schedule_marker(cfg=None):
    """完整档自己装定时任务时留的标记文件（daily-pilot full schedule install 写、schedule remove 删）。
    有它才说明这台机器的定时任务是完整档装的：Daily Pilot 更新后对齐日程、takeover_guard 走 full.py run，都先看它；
    手工装的 launchd（作者自用的那套）没有这个标记，不会被碰。"""
    st = (cfg.path("paths.state_dir") if cfg is not None else path("paths.state_dir")) or os.path.expanduser("~/.local/state/daily-pilot-full")
    return os.path.join(st, "full-schedule.json")


def data_root_id(root=None):
    """数据目录的短指纹（不含路径本身）：本地网页服务的 /api/health 带上它，daily-pilot full status/page/doctor 靠它认出「端口上跑的是不是自己这份数据的服务」。"""
    import hashlib
    r = os.path.normpath(os.path.expanduser(root if root is not None else config().path("paths.data_root") or ""))
    return hashlib.sha1(r.encode("utf-8")).hexdigest()[:12]


def owner_name():
    return config().owner_name()


def need_mount(root=None):
    return config().need_mount(root)


def disk_problem(root=None, create=False):
    return config().disk_problem(root, create)


def voice_slots():
    return config().voice_slots()


def voice_problems():
    return config().voice_problems()


def prompt_var(name):
    return config().prompt_var(name)


def fill_owner(text, **extra):
    return config().fill_owner(text, **extra)


def time(key, default=_UNSET):          # noqa: A001（和标准库 time 模块同名，本模块不 import time）
    return config().time(key, default)


def times(key):
    return config().times(key)


def child_path(skip=(), only=None):
    return config().child_path(skip=skip, only=only)


def secret(name):
    return config().secret(name)


# ============================================================================ 样例/骨架
def skeleton(full=False, placeholders=False):
    """带 _说明 的配置骨架（dict）。full=False 只给新人最小配置；placeholders=True 时必填项写 REPLACE_ME（doctor --init），否则写通用示例（样例文件）。"""
    out = {"schema": 1, "_说明": "个人记录整理的本机配置。键的含义见每个键前面的 _说明_xxx；以 _ 开头的键会被忽略。没写的键用内置缺省。检查：python3 scripts/prconfig.py doctor"}

    def value(key, default):
        if key in EXAMPLE_VALUES:
            return copy.deepcopy(EXAMPLE_VALUES[key])
        if key in PERSONAL:
            return _empty_like(default)
        return copy.deepcopy(default)

    def build(node, prefix):
        res = {}
        if prefix and (prefix.rstrip(".") in SECTION_HELP):
            res["_说明"] = SECTION_HELP[prefix.rstrip(".")]
        for k, v in node.items():
            key = prefix + k
            if isinstance(v, dict):
                sub = build(v, key + ".")
                if any(not x.startswith("_") for x in sub):
                    res[k] = sub
            else:
                if not full and key not in MIN_KEYS:
                    continue
                res["_说明_" + k] = HELP.get(key, "")
                res[k] = value(key, v)
        return res

    body = build({k: v for k, v in DEFAULTS.items() if k != "schema"}, "")
    out.update(body)
    return out


def write_skeleton(dest, full=False, force=False):
    """把骨架写到 dest（必须是明确的路径）。已存在且没给 force 就拒绝。返回写入的路径。"""
    dest = os.path.abspath(os.path.expanduser(dest))
    if os.path.exists(dest) and not force:
        raise ConfigError(f"{dest} 已经存在，不覆盖（要覆盖加 --force）")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(skeleton(full=full, placeholders=True), f, ensure_ascii=False, indent=2)
        f.write("\n")
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest


# ============================================================================ doctor
LEVELS = {"ok": "绿", "warn": "黄", "bad": "红", "skip": "略"}
ASR_MODULES = ("numpy", "torch", "silero_vad", "soundfile", "modelscope", "funasr")
LINE_ORDER = ["配置", "个人类键", "数据目录", "手机线", "录音转写", "大模型", "消息通知", "网页", "知识库", "电脑线", "微信线", "眼镜线", "通话线", "定时任务"]


class Report:
    def __init__(self):
        self.items = []

    def add(self, line, level, text):
        self.items.append((line, level, text))

    def counts(self):
        c = {"ok": 0, "warn": 0, "bad": 0, "skip": 0}
        for _, lv, _t in self.items:
            c[lv] += 1
        return c

    def render(self, color=False):
        paint = {"ok": "\033[32m", "warn": "\033[33m", "bad": "\033[31m", "skip": "\033[90m"} if color else {}
        reset = "\033[0m" if color else ""
        lines = []
        for g in LINE_ORDER:
            rows = [(lv, t) for gg, lv, t in self.items if gg == g]
            if not rows:
                continue
            worst = "bad" if any(lv == "bad" for lv, _ in rows) else "warn" if any(lv == "warn" for lv, _ in rows) else "ok" if any(lv == "ok" for lv, _ in rows) else "skip"
            lines.append(f"{paint.get(worst, '')}== {g} ({LEVELS[worst]}){reset}")
            for lv, t in rows:
                lines.append(f"  {paint.get(lv, '')}[{LEVELS[lv]}]{reset} {t}")
        c = self.counts()
        lines.append("")
        lines.append(f"合计：红 {c['bad']}、黄 {c['warn']}、绿 {c['ok']}、略过 {c['skip']}")
        return "\n".join(lines)


def _run(argv, timeout=15, env=None, cwd=None):
    try:
        # stdin 接空设备：命令行模型（claude -p）遇到没关的管道标准输入会等它读完，AI 工具里跑体检时标准输入多半就是这样一根不关的管道，会白等到超时
        r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env, cwd=cwd, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "", f"超过 {timeout} 秒没返回"
    except OSError as e:
        return 127, "", str(e)


def _app_selftest_row(cfg, add, device_key, serial):
    """手机在线、App 已装时，读一次 `app.py selftest`：权限被系统收走、闹钟链断了这类，只看「已装」是看不出来的。
    读不到（App 没起来、adb 抖了、超时）就跳过不写；有问题只标黄（不标红：doctor 红灯会让自动更新退回代码，不能因为手机上一时的问题拖累电脑）。"""
    env = dict(cfg.env)
    env.update(PHONE_ID=device_key, MOBILECLI_DEVICE=serial, PYTHONUTF8="1")
    rc, out, _err = _run([sys.executable, os.path.join(HERE, "app.py"), "selftest"], timeout=90, env=env)
    try:
        obj = json.loads(out)
    except ValueError:
        return
    if not isinstance(obj, dict) or "light" not in obj:
        return
    red, yellow = int(obj.get("red") or 0), int(obj.get("yellow") or 0)
    if not (red or yellow):
        add("手机线", "ok", "App 自检：绿灯，没有问题")
        return
    first = next(iter(obj.get("problems") or []), {})
    add("手机线", "warn", f"App 自检：红 {red} 黄 {yellow}（{first.get('text') or obj.get('light_reason') or '见 app.py selftest --text'}）。"
        "先跑 python3 scripts/app.py fix（装完系统收走权限这类它能自己补），还不行看 selftest --text")


def _tool_check(cfg, rep, line, name, level_missing="bad", why=""):
    p = cfg.tool(name)
    key = name.replace("-", "_")
    if p and os.path.exists(p):
        via = "" if p == cfg.path("tools." + key) else "（经 PATH 找到）"
        if os.access(p, os.X_OK):
            rep.add(line, "ok", f"{name}：{p}{via}")
        else:
            rep.add(line, "bad", f"{name}：{p}{via} 存在但没有执行权限")
    else:
        shown = f"PATH 里找不到 {name}" if not p or os.sep not in p else p
        rep.add(line, level_missing, f"{name} 不存在：{shown}" + (f"——{why}" if why else "") + f"。装好后重跑体检，或在配置里写 tools.{key} 的完整路径")
    return p


def _claude_env(cfg):
    """doctor --live 用的子进程环境（和 skel/llm.py:clean_env 同一做法：HOME/USER/PATH/LANG，加 settings.json 的 env 块里的 ANTHROPIC_*）。"""
    user = cfg.env.get("USER") or getpass.getuser()
    env = {"HOME": cfg.home, "USER": user, "LOGNAME": user, "LANG": cfg._raw("locale.lang"), "PATH": cfg.child_path()}
    if sys.platform.startswith("win"):      # Windows 上要带系统变量和系统 PATH，否则 claude（node）起不来；做法同 skel/llm.py:clean_env
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import portable
        env.update(portable.win_system_env())
        env["PATH"] = os.pathsep.join(p for p in (os.environ.get("PATH", ""), env["PATH"]) if p)
    src = cfg._raw("llm.auth_source")
    if src == "claude-settings-env":
        try:
            with open(os.path.join(cfg.home, ".claude", "settings.json"), encoding="utf-8") as f:
                for k, v in (json.load(f).get("env") or {}).items():
                    if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_SUBAGENT")):
                        env[k] = str(v)
        except (OSError, ValueError):
            pass
    elif src == "env":
        for k, v in cfg.env.items():
            if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_")):
                env[k] = v
    return env


def _default_device_label(cfg):
    """默认设备在盘上的目录名（devices.json 里的 label）；读不到返回 ""。只读。"""
    try:
        with open(cfg.path("devices.file"), encoding="utf-8") as f:
            return str((json.load(f).get(cfg.get("devices.default")) or {}).get("label") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def doctor(cfg, live=False, skip=()):
    """只读体检：返回 Report。默认不调模型、不发消息、不写任何文件；adb devices 是只读查询（--skip adb 可跳过）；--live 才真调一次 claude -p。"""
    rep = Report()
    add = rep.add
    g = cfg.get

    # ---------------- 配置
    for label, p, ok in cfg.files:
        shown = p.replace(cfg.home, "~", 1) if p.startswith(cfg.home + "/") else p
        if ok:
            add("配置", "ok", f"{label}：读到 {shown}")
        elif label == "本机配置":
            add("配置", "warn", f"{label}：{shown} 不存在（全部用内置缺省；个人类的键要自己配：先 daily-pilot full setup --print-example 取答案样例，改好后 daily-pilot full setup --answers <答案文件> 写出配置）")
        elif label == "PR_CONFIG":
            add("配置", "bad", f"{label}：{shown} 不存在")
    for w, m in cfg.errors:
        add("配置", "bad", f"{w}：{m}")
    for layer, key in cfg.unknown:
        add("配置", "warn", f"{layer} 里的 {key} 不是已知的键（拼错了？）")
    ov = sorted(set(o for o in cfg.origin.values() if o.startswith(("环境变量", "旧环境变量"))))
    if ov:
        add("配置", "ok", "环境变量覆盖生效：" + "、".join(ov))
    try:
        for k, v in _leaves(cfg.data):
            if k.startswith(("schedule.", "quiet.")):
                for x in (v if isinstance(v, list) else [v]):
                    if isinstance(x, str) and x.strip():
                        _parse_hm(x, k)
    except ConfigError as e:
        add("配置", "bad", f"时刻写错了：{e}")

    # ---------------- 个人类键
    rules = [   # (键, 严重程度, 什么时候需要)
        ("paths.data_root", "bad", True),
        ("owner.name", "bad", True),
        ("owner.aliases", "warn", True),
        ("paths.vault", "bad", bool(g("features.writeback") or g("features.wiki_daypage") or g("features.vault_digest"))),
        ("notify.lark.chat_id", "bad", g("notify.kind") == "lark"),
        ("notify.lark.owner_open_id", "warn", g("notify.kind") == "lark"),
        ("owner.address", "warn", bool(g("features.ai_followup"))),
        ("owner.bio", "warn", bool(g("lines.calls"))),
        ("owner.wechat.nick", "warn", bool(g("lines.wechat"))),
        ("owner.wechat.wxids", "warn", bool(g("lines.wechat"))),
    ]
    for key, sev, needed in rules:
        v = g(key)
        if not needed:
            continue
        if _is_empty(v):
            tag = "还是占位 REPLACE_ME" if PLACEHOLDER in json.dumps(v, ensure_ascii=False) else "没配"
            add("个人类键", sev, f"{key} {tag}：{HELP.get(key, '')}")
        else:
            add("个人类键", "ok", f"{key} 已配")
    if not g("bridge.organizer_session"):
        add("个人类键", "ok", "bridge.organizer_session 为空：不做会话转告，AI 代办退回「发草稿给本人」")
    if g("features.ai_followup") and not g("owner.address"):
        add("个人类键", "warn", "features.ai_followup 开着但 owner.address 为空：AI 代办草稿没有对外称谓")

    # ---------------- 数据目录
    root = cfg.path("paths.data_root")
    need = cfg.need_mount(root)
    if not root or PLACEHOLDER in root:
        add("数据目录", "bad", "paths.data_root 没配（数据目录）")
    elif not os.path.isdir(root):
        if need:
            add("数据目录", "bad", f"data_root 不存在：{root}（它在 /Volumes/ 下，要求是挂载点——外接硬盘没插？数据放普通目录就把 paths.require_mount 设 false）")
        else:
            add("数据目录", "warn", f"data_root 还没有：{root}（第一次运行会建出来）")
    else:
        add("数据目录", "ok", f"data_root 存在：{root}")
        add("数据目录", "ok" if os.access(root, os.W_OK | os.X_OK) else "bad", "data_root " + ("可写" if os.access(root, os.W_OK | os.X_OK) else "不可写（权限？）"))
        rm = g("paths.require_mount")
        mounted = os.path.ismount(root)
        if need and not mounted:
            add("数据目录", "bad", "按规则 data_root 必须是挂载点，但它不是（盘没挂上？或数据放普通目录就把 paths.require_mount 设 false）")
        elif need:
            add("数据目录", "ok", "是挂载点（paths.require_mount " + ("自动判定为要求" if rm is None else "=true") + "）")
        elif mounted:
            add("数据目录", "ok", "是挂载点（不要求）")
        else:
            add("数据目录", "ok", "普通目录（不要求挂载点）")
        base = os.path.join(root, cfg._raw("paths.base_dir_name"))
        add("数据目录", "ok", f"总目录 {base} " + ("在" if os.path.isdir(base) else "还没有（第一次运行时建出来，刚装好是正常的）"))
        try:
            free = shutil.disk_usage(root).free / 1e9
            add("数据目录", "ok" if free >= 20 else "warn", f"剩余空间约 {free:.0f} GB" + ("" if free >= 20 else "（录音一天约 200MB，不到 20GB 偏紧）"))
        except OSError:
            pass
        tl = cfg.path("paths.tl_root")
        for fn, need_it, lv in (("people.json", "至少要有一张 role=本人 的卡；daily-pilot full setup 会建", "warn"), ("profile.json", "可从空开始，里面放家/公司坐标、作息，之后整理按反馈补，刚装好没有是正常的", "ok")):
            fp = os.path.join(tl, fn)
            add("数据目录", "ok" if os.path.isfile(fp) else lv, f"时间线/{fn} " + ("在" if os.path.isfile(fp) else f"还没有（{need_it}）"))
    st = cfg.path("paths.state_dir")
    if st:
        if os.path.isdir(st):
            add("数据目录", "ok" if os.access(st, os.W_OK) else "bad", f"state_dir {st} " + ("可写" if os.access(st, os.W_OK) else "不可写"))
        else:
            add("数据目录", "ok", f"state_dir {st} 还没有（日志、锁、状态放这里，首次运行建出来，刚装好是正常的）")

    # ---------------- 手机线
    if g("lines.phone") or g("lines.app"):
        dev_path = cfg.path("devices.file")
        devs = None
        if not os.path.isfile(dev_path):
            add("手机线", "warn", f"没配手机：手机清单 {dev_path} 不在，手机那条线在网页上画灰（要用手机线：照 config/devices.example.json 写一份放到这里，或在配置里用 devices.file 指过去）")
        else:
            try:
                with open(dev_path, encoding="utf-8") as f:
                    devs = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
                key = g("devices.default")
                if key in devs:
                    add("手机线", "ok", f"手机清单 {os.path.basename(dev_path)}：{len(devs)} 台，默认 {key}（{devs[key].get('label', '?')}）")
                else:
                    add("手机线", "bad", f"devices.default={key} 不在手机清单里（有：{', '.join(devs) or '无'}）")
                    devs = None
            except (OSError, ValueError, AttributeError) as e:
                add("手机线", "bad", f"手机清单读不出来：{e}")
        adb = _tool_check(cfg, rep, "手机线", "adb", level_missing="bad" if devs else "warn", why="手机线要用 adb")
        if "adb" in skip:
            add("手机线", "skip", "adb devices：已用 --skip 跳过")
        elif devs and adb and os.path.exists(adb):
            rc, out, err = _run([adb, "devices"], timeout=20)
            rows = [ln.split() for ln in out.splitlines() if "\t" in ln]
            online = [r[0] for r in rows if len(r) > 1 and r[1] == "device"]
            if rc != 0:
                add("手机线", "warn", f"adb devices 失败：{(err or out).strip()[:120]}")
            elif not online:
                other = "；状态：" + "、".join(r[1] for r in rows if len(r) > 1) if rows else ""
                add("手机线", "warn", "adb devices 里没有在线设备" + other + "（手机没插、没开 USB 调试或没授权？）")
            else:
                add("手机线", "ok", f"adb devices 有 {len(online)} 台在线")
                if devs and g("devices.default") in devs:
                    d = devs[g("devices.default")]
                    ids = [x for x in (d.get("usb"), (d.get("ts_ip") or "") + ":5555", d.get("lan")) if x]
                    hit = next((i for i in ids if i in online), None)
                    add("手机线", "ok" if hit else "warn", f"默认设备 {g('devices.default')} " + ("在线" if hit else "不在在线列表里（清单里的 usb/私网/局域网地址都没对上）"))
                    if hit:
                        rc2, out2, _ = _run([adb, "-s", hit, "shell", "pm", "path", g("app.package")], timeout=20)
                        add("手机线", "ok" if "package:" in out2 else "warn", f"手机端 App {g('app.package')} " + ("已装" if "package:" in out2 else "没装（装法见 android/ 下的说明）"))
                        if "package:" in out2:
                            _app_selftest_row(cfg, add, g("devices.default"), hit)
    else:
        add("手机线", "skip", "lines.phone / lines.app 都关着")

    # ---------------- 录音转写：手机、App、通话、眼镜这几条线有一条开着才需要（电脑线、微信线不要 ffmpeg、语音环境和转文字 key）
    rec_lines = [k for k in ("phone", "app", "calls", "glasses") if g("lines." + k)]
    if not rec_lines:
        add("录音转写", "skip", "手机、App、通话、眼镜这几条线都关着，不需要转写：不检查 ffmpeg、语音环境和转文字 key（以后装手机线再来补，装法见 docs/手机.md）")
    else:
        # 手机还没登记（devices.json 不在）时缺这些只是黄：手机线本来就是灰的；登记了手机就是红
        lv = "bad" if os.path.isfile(cfg.path("devices.file")) else "warn"
        _tool_check(cfg, rep, "录音转写", "ffmpeg", level_missing=lv, why="转写前要切音频")
        _tool_check(cfg, rep, "录音转写", "ffprobe", level_missing=lv, why="转写前要量时长")
        ap = _tool_check(cfg, rep, "录音转写", "asr_python", level_missing=lv, why="语音识别/声纹的 venv，装法：python3 -m venv asr/.venv，再 asr/.venv/bin/python -m pip install -r requirements-asr.txt（国内默认源很慢，加 -i https://mirrors.aliyun.com/pypi/simple/；见 docs/安装.md 第 2 节）")
        if ap and os.path.exists(ap):
            rc, out, err = _run([ap, "-c", "import importlib.util as u,sys; print(','.join(m for m in sys.argv[1:] if u.find_spec(m) is None))", *ASR_MODULES], timeout=30)
            miss = [m for m in out.strip().split(",") if m] if rc == 0 else list(ASR_MODULES)
            add("录音转写", "ok" if rc == 0 and not miss else "bad", "asr venv 的包齐全" if rc == 0 and not miss else f"asr venv 缺包：{', '.join(miss)}" + ("" if rc == 0 else f"（{err.strip()[:80]}）"))
            if rc == 0 and not miss:        # 包都在不等于能用：声纹特征要一个 fbank 后端（torchaudio 或 kaldi-native-fbank），缺了登记声纹和打分才报 ImportError
                rc2, out2, err2 = _run([ap, os.path.join(os.path.dirname(os.path.abspath(__file__)), "speaker_id.py"), "check"], timeout=120)
                why = (err2.strip().splitlines() or [out2.strip()])[0][:200] if rc2 else ""
                add("录音转写", "ok" if rc2 == 0 else "bad", "声纹特征提取自检通过（speaker_id.py check）" if rc2 == 0 else
                    f"{why or '声纹特征提取跑不起来'}——补装：{ap} -m pip install kaldi-native-fbank，再跑 {ap} scripts/speaker_id.py check")
        if g("asr.provider") != "minimax":
            add("录音转写", "warn", f"asr.provider={g('asr.provider')}：目前只实现了 minimax")
        ek = g("asr.env_key")
        where = cfg.secret_where(ek)
        add("录音转写", "ok" if where else "warn", f"ASR 密钥变量 {ek} " + (f"找到了（来源：{where}；值不显示）" if where else
            f"没找到（环境变量和 {USER_CONFIG_SHOW.rsplit('/', 1)[0]}/secrets.env 里都没有）：先装别的也行，录音那一路暂时画灰；有了 key 用 setup 的 asr_api_key 写进去"))

    # 声纹槽（除本人外要打分的别人）：只在要转写的线开着时才有意义
    if rec_lines:
        for pr_ in cfg.voice_problems():
            add("录音转写", "warn", f"voice.others：{pr_}")
        vslots = cfg.voice_slots()
        if not vslots:
            add("录音转写", "ok", "voice.others 为空：句子行里只有本人分，声纹打分（voice）这一步跳过")
        else:
            add("录音转写", "ok", "别人的声纹槽 " + "、".join(f"{x.name}（标签 {x.label}）" for x in vslots) + f"：句子行里写成 {VOICE_OWNER_LABEL}0.40/" + "/".join(f"{x.label}0.30" for x in vslots))
            vlabel, vdir = _default_device_label(cfg), cfg.path("paths.phones_root")
            if vlabel and vdir:
                for x in vslots:
                    npy = os.path.join(vdir, vlabel, "voiceprint", x.name + ".npy")
                    add("录音转写", "ok" if os.path.isfile(npy) else "warn",
                        f"声纹 {x.name} " + ("在" if os.path.isfile(npy) else f"还没有（{npy}；用 speaker_id.py enroll --name {x.name} 建，没建这个人就没有分）"))

    # ---------------- 大模型
    cl = _tool_check(cfg, rep, "大模型", "claude", why="整理的每一步都靠 claude -p")
    _tool_check(cfg, rep, "大模型", "codex", level_missing="warn", why="可选")
    src = g("llm.auth_source")
    if src == "claude-settings-env":
        sp = os.path.join(cfg.home, ".claude", "settings.json")
        try:
            with open(sp, encoding="utf-8") as f:
                keys = [k for k in (json.load(f).get("env") or {}) if k.startswith("ANTHROPIC_")]
            add("大模型", "ok" if keys else "warn", "认证来源 claude-settings-env：~/.claude/settings.json 的 env 块里有 " + (f"{len(keys)} 个 ANTHROPIC_* 变量" if keys else "没有 ANTHROPIC_*（订阅登录的人把 llm.auth_source 改成 login）"))
        except (OSError, ValueError):
            add("大模型", "warn", "认证来源 claude-settings-env：读不到 ~/.claude/settings.json（订阅登录的人把 llm.auth_source 改成 login）")
    else:
        add("大模型", "ok", f"认证来源 {src}")
    lc = cfg.path("llm.config_file")
    try:
        with open(lc, encoding="utf-8") as f:
            json.load(f)
        add("大模型", "ok", f"模型档位文件可读：{lc}")
    except (OSError, ValueError) as e:
        add("大模型", "bad", f"模型档位文件读不出来：{lc}（{e}）")
    if not live:
        add("大模型", "skip", "没有真调模型（加 --live 才试一次 claude -p 回一句话）")
    elif cl and os.path.exists(cl):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="prconfig-live-") as wd:
            rc, out, err = _run([cl, "-p", "--model", "sonnet", "--tools", "", "--no-session-persistence", "--disable-slash-commands", "--setting-sources", "project",
                                 "--strict-mcp-config", "--system-prompt", "你是测试，只回答 ok。", "--output-format", "json", "回复 ok"],
                                timeout=120, env=_claude_env(cfg), cwd=wd)
        try:
            d = json.loads(out)
            ok = rc == 0 and not d.get("is_error")
            add("大模型", "ok" if ok else "bad", "claude -p 回了话" if ok else f"claude -p 失败：{str(d.get('result'))[:150]}")
        except ValueError:
            add("大模型", "bad", f"claude -p 失败 rc={rc}：{(err or out).strip()[:150]}")

    # ---------------- 消息通知
    kind = g("notify.kind")
    if kind == "lark":
        _tool_check(cfg, rep, "消息通知", "lark_cli", why="notify.kind=lark 要用它发消息")
        for k, sev in (("notify.lark.chat_id", "bad"), ("notify.lark.owner_open_id", "warn")):
            v = g(k)
            add("消息通知", sev if _is_empty(v) else "ok", f"{k} " + ("没配或还是占位" if _is_empty(v) else "已配（值不显示）"))
        add("消息通知", "ok", "notify.lark.profile " + ("已配：" + g("notify.lark.profile") if g("notify.lark.profile") else "为空：不带 --profile，用 lark-cli 默认的"))
        add("消息通知", "skip", "没有真发消息（doctor 不发）")
    elif kind == "file":
        add("消息通知", "ok", f"notify.kind=file：消息写到 {cfg.path('paths.outbox')}，网页上的 messages.html 能看到，不外发（没有「飞书回复→学习」这条反馈链，反馈走网页）")
    elif kind == "none":
        add("消息通知", "warn", "notify.kind=none：只写日志，告警会无声，不推荐")
    else:
        add("消息通知", "bad", f"notify.kind={kind!r} 不认识（lark|file|none）")

    # ---------------- 网页
    if g("web.remote"):
        _tool_check(cfg, rep, "网页", "tailscale", level_missing="warn", why="web.remote=true 才需要")
        add("网页", "ok" if g("web.tailscale_ip") else "warn", "web.tailscale_ip " + ("已配（值不显示）" if g("web.tailscale_ip") else "为空：自动取 tailscale ip -4"))
    else:
        add("网页", "ok", f"web.remote=false：只在本机 {g('web.loopback')}:{g('web.port')} 访问")

    # ---------------- 知识库
    vault = cfg.path("paths.vault")
    needs = [k.split(".", 1)[1] for k in ("features.writeback", "features.wiki_daypage", "features.vault_digest") if g(k)]
    if not vault:
        add("知识库", "bad" if needs else "ok", "paths.vault 为空" + (f"，但 {', '.join(needs)} 开着，请配 paths.vault 或把它们关掉" if needs else "：不写知识库"))
    elif not os.path.isdir(vault):
        add("知识库", "bad" if needs else "warn", f"知识库目录不存在：{vault}")
    else:
        add("知识库", "ok", f"知识库在：{vault}")
        if g("bridge.organizer_session"):
            for k in ("bridge.claude_send", "bridge.codex_thread"):
                p = cfg.path(k)
                add("知识库", "ok" if os.path.isfile(p) else "warn", f"{k}：{p} " + ("在" if os.path.isfile(p) else "不在（会话转告用）"))

    # ---------------- 各条可选线
    if g("lines.pc"):
        add("电脑线", "ok", "lines.pc 开着：各来源（Claude/Codex 会话、浏览记录、前台软件）读不读得到、采样器在不在跑，由 daily-pilot full doctor 里的电脑线一节逐项列出（单独看：python3 pcline/doctor.py）")
    else:
        add("电脑线", "skip", "lines.pc 关着")
    if g("lines.wechat"):
        wmode = str(g("wechat.mode") or "").strip().lower()
        add("微信线", "ok" if wmode in ("local", "remote") else "warn", "微信线开着：" + (f"wechat.mode={wmode}；逐项体检跑 python3 wechat_line/run_line.py --check" if wmode in ("local", "remote") else "wechat.mode 没配（local=本机是开着 PC 微信的 Windows；remote=经 ssh 读另一台），装法见 wechat_line/README.md；不用就把 lines.wechat 关掉"))
    else:
        add("微信线", "skip", "lines.wechat 关着")
    add("眼镜线", "ok" if g("lines.glasses") else "skip", "lines.glasses 开着（要有眼镜 AIMB-G2 Pro 和手机上的眼镜模块）" if g("lines.glasses") else "lines.glasses 关着")
    if g("lines.calls"):
        add("通话线", "ok" if g("owner.bio") else "warn", "lines.calls 开着：" + ("owner.bio 已配" if g("owner.bio") else "owner.bio 为空，通话总结退化为按声道/称呼/内容判断谁是本人"))
    else:
        add("通话线", "skip", "lines.calls 关着")

    # ---------------- 定时任务
    ad = cfg.path("launchd.agents_dir")
    pre = g("launchd.label_prefix")
    if sys.platform != "darwin":
        add("定时任务", "warn", "不是 macOS：launchd 用不了，定时任务要自己用 cron/systemd 接")
    elif not os.path.isdir(ad):
        add("定时任务", "warn", f"{ad} 不存在")
    else:
        names = sorted(n for n in os.listdir(ad) if n.startswith(pre + ".") and n.endswith(".plist"))
        core_ = [f"{pre}.phone-understand-noon.plist", f"{pre}.phone-understand-night.plist"]
        miss = [n for n in core_ if n not in names]
        add("定时任务", "ok" if names else "warn", f"{ad} 里有 {len(names)} 个 {pre}.* 的 plist（含这个标签前缀下其它项目的）" + ("" if names else "（还没装；用 daily-pilot full schedule install 装）"))
        if names and miss:
            add("定时任务", "warn", "缺两次整理的任务：" + "、".join(miss))
    try:
        noon, night = cfg.time("schedule.noon.run_at"), cfg.time("schedule.night.run_at")
        dn, dg = cfg.time("schedule.lines_due.noon"), cfg.time("schedule.lines_due.night")
        noon_lines = [cfg.time("schedule.lines.pc.midday"), cfg.time("schedule.lines.wechat.am_final")]
        night_lines = [cfg.time("schedule.lines.pc.night"), cfg.time("schedule.lines.wechat.night")]
        guards_n = [cfg.time("schedule.lines.pc.watchdog_night"), cfg.time("schedule.lines.wechat.guard_night")]
        ok_noon = all(dn <= t < noon for t in noon_lines)
        ok_night = all(t.minutes < night.minutes for t in night_lines + guards_n) and dg.hour == 24
        add("定时任务", "ok" if ok_noon else "bad", "中午咬合：线的交付 " + "、".join(map(str, noon_lines)) + f" 在 lines_due {dn} 之后、整理起跑 {noon} 之前" if ok_noon else
            f"中午时刻对不上：要求 lines_due({dn}) <= 线的交付({'、'.join(map(str, noon_lines))}) < 整理起跑({noon})")
        add("定时任务", "ok" if ok_night else "bad", "凌晨咬合：线的交付和看门狗都在次日 0 点之后、整理起跑 " + str(night) + " 之前" if ok_night else
            f"凌晨时刻对不上：lines_due.night 应为 24:00，线的交付/看门狗({'、'.join(map(str, night_lines + guards_n))}) 应早于整理起跑({night})")
    except (ConfigError, ConfigMissing) as e:
        add("定时任务", "bad", f"时刻读不出来：{e}")
    return rep


# ============================================================================ 命令行
def _cli(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="prconfig.py", description="个人记录整理的集中配置：doctor 体检、show 打印合并后的配置。")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("doctor", help="只读体检；--init <路径> 写出配置骨架")
    d.add_argument("--live", action="store_true", help="真调一次 claude -p 回一句话（默认不调模型）")
    d.add_argument("--skip", default="", help="跳过的检查，逗号分隔（目前认 adb）")
    d.add_argument("--init", nargs="?", const="", default=None, metavar="路径", help="把带占位的配置骨架写到这个路径（必须给路径，不会默认写 ~/.config）")
    d.add_argument("--full", action="store_true", help="--init 时写全部键（默认只写新人最小配置）")
    d.add_argument("--force", action="store_true", help="--init 时允许覆盖已存在的文件")
    sub.add_parser("show", help="打印合并后的配置（个人类键和 ID 打码）")
    a = ap.parse_args(argv)
    if a.cmd == "show":
        cfg = Config(strict=False)
        print(json.dumps(cfg.masked(), ensure_ascii=False, indent=2))
        print("# 层：" + "；".join(f"{lb}={'读到' if ok else '没有'} {p}" for lb, p, ok in cfg.files), file=sys.stderr)
        for w, m in cfg.errors:
            print(f"# 配置问题：{w}：{m}", file=sys.stderr)
        return 1 if cfg.errors else 0
    if a.init is not None:
        if not a.init:
            ap.error("doctor --init 需要指定要写的文件路径（不会默认写 ~/.config/personal-record/）")
        try:
            dest = write_skeleton(a.init, full=a.full, force=a.force)
        except ConfigError as e:
            print(f"错误：{e}", file=sys.stderr)
            return 2
        print(f"已写出配置骨架：{dest}（{'在用户目录下时默认只有你自己和管理员读得到' if os.name == 'nt' else '权限 600'}）。把 {PLACEHOLDER} 改成自己的值，然后放到 {USER_CONFIG_SHOW}，再跑 doctor。")
        return 0
    cfg = Config(strict=False)
    rep = doctor(cfg, live=a.live, skip=tuple(x for x in a.skip.split(",") if x))
    print(rep.render(color=sys.stdout.isatty()))
    return 1 if rep.counts()["bad"] else 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
