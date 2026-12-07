# 微信线（可选）安装说明

写给替用户安装的 AI。微信线把用户和真人的微信聊天收进来，逐人写摘要，交给整理。不装就不用看，装不了也不影响别的线（整理里微信那一路画灰）。

## 0. 边界（先和用户说清）

- 只处理用户自己的微信数据，只在用户本人认识的人之间用，不转发、不对外介绍。
- 聊天文字会发给模型服务做摘要，语音会发给转写服务；用户不愿意就不要装。
- 需要一台 **Windows 电脑，上面开着 PC 微信并保持登录**；手机上的消息只有同步到这台电脑上才读得到。电脑休眠、没开微信、断网的时段，覆盖说明会如实写成缺口，不会当成「没人聊」。
- 其它账号的聊天、别人的电脑，一律不碰。

## 1. 先问用户的几件事（别的都自己决定）

1. 开着 PC 微信的 Windows 就是装 Daily Pilot 的这台，还是另一台？前者选 `local`，后者选 `remote`（Daily Pilot 装在 Mac 上时只能 `remote`）。
2. 那台 Windows 上的 PC 微信现在登录着吗？能保持常开吗（睡眠改成「从不」，至少覆盖整理前的时段）？
3. `remote` 才问：那台 Windows 的地址（或 ssh 别名）、登录用户；是否已经能用密钥 ssh 进去（见 §4）。
4. 可选：用户的微信昵称、微信号（`owner.wechat.nick`、`owner.wechat.wxids`）；有没有不想收的群（`wechat.group.exclude`）。
5. 转写服务的 key（`asr.env_key` 指的那个变量，缺省 `MINIMAX_API_KEY`，放 `secrets.env`）；没有也能装，语音只留 `[语音]` 占位。

## 2. 先把仓库放到 Windows 上

`local`：整个仓库就在这台 Windows 上，不用再拷。
`remote`：只需要把 `wechat_line/windows/`、`wechat_line/remote_export.py`、`third_party/wechat-decrypt/` 带到那台 Windows 上（目录结构保持不变），`prepare.py` 要用；日常每天的导出是 Daily Pilot 这边把 `remote_export.py` 通过 ssh 送过去执行的，那台 Windows 上不会常驻任何进程、不开端口。

## 3. 在 Windows 上一步准备好

在 Windows 上，PC 微信登录着的时候，在仓库根目录执行（`py -3` 或 `python` 都行，要 Python 3.10 以上，没有就 `winget install Python.Python.3.12`）：

```
py -3 wechat_line\windows\prepare.py            # remote 的那台 Windows 加 --remote
```

它依次做：把需要的三个上游文件复制到运行目录（缺省 `%LOCALAPPDATA%\DailyPilot\wechat-decrypt`，在仓库之外，凭据和配置不会进仓库）、建 venv 装三个依赖（`pycryptodome`、`zstandard`、`silk-python`）、找到微信数据目录写进运行目录的 `config.json`、取一次数据库访问凭据、用 `probe` 自检（只数联系人和库文件，不读聊天内容），最后打印要合并进 Daily Pilot 配置的 `wechat` 节。每一步幂等，可以重复跑。

- 找到不止一个微信账号目录时它会列出来，加 `--db-dir <...\xwechat_files\账号\db_storage>` 指定。
- 网络慢加 `--pip-index <镜像地址>`；只想看现状加 `--check`。
- **管理员**：只有「取一次凭据」这一步可能要管理员窗口。脚本先用当前权限试；被拦了会明说，这时让用户右键 PowerShell →「以管理员身份运行」，再跑一次并加 `--force-keys`。以后每天的导出只读文件，不需要管理员。微信升级、换号、重新登录后凭据可能失效，同样重跑 `--force-keys`。
- 退出码：0 好了；2 前提不满足（不是 Windows、Python 太旧、微信没开、找不到数据目录、依赖装不上）；3 没取全凭据或自检没过。报错原文照实转告用户，不要猜。
- 没有放进运行目录、也不会安装的上游部分（常驻监听、网页、对话接口等）见 `third_party/wechat-decrypt/README-Daily Pilot.md`。

## 4. remote 才要：让 Daily Pilot 能 ssh 进那台 Windows

在那台 Windows 上（管理员 PowerShell，一次）：

```
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service sshd -StartupType Automatic; Start-Service sshd
```

再把 Daily Pilot 所在电脑的公钥放进该用户的 `%USERPROFILE%\.ssh\authorized_keys`（管理员账号则是 `C:\ProgramData\ssh\administrators_authorized_keys`，文件权限只留 SYSTEM 和 Administrators）。登录用户必须就是能读微信数据目录的那个，最省事是开着微信的同一个账号。Daily Pilot 这边用 `BatchMode`，缺密钥时直接失败而不是卡着等密码，所以先在终端里手动 `ssh <用户>@<地址> echo ok` 确认通了。

## 5. 写配置

配置文件 `~/.config/personal-record/config.json`（Windows 是 `%USERPROFILE%\.config\personal-record\config.json`），把 `prepare.py` 最后打印的那段合并进去；也可以用环境变量 `PR__WECHAT__MODE=local` 这种写法。

本机（local）：

```json
{ "lines": {"wechat": true},
  "wechat": {"mode": "local"} }
```

远程（remote，Mac 经 SSH 读另一台 Windows）：

```json
{ "lines": {"wechat": true},
  "wechat": {"mode": "remote",
             "decrypt_dir": "C:\\Users\\<用户>\\AppData\\Local\\DailyPilot\\wechat-decrypt",
             "remote": {"host": "<地址或 ssh 别名>", "user": "<用户>"}} }
```

另外要有：`owner.name`（提示词里的「本人」）、`paths.data_root`（交付放哪）、`claude` 命令可用并已登录（摘要用 `claude -p`）、`secrets.env` 里的转写 key（可选）。`wechat.mode` 留空 = 没装：所有入口正常退出，覆盖说明写「未启用」。

| 键 | 缺省 | 含义 |
|---|---|---|
| `wechat.mode` | `""` | `""` 没装；`local` 本机就是开着微信的 Windows；`remote` 经 SSH 读另一台 |
| `wechat.decrypt_dir` | `""` | Windows 上 `prepare.py` 的运行目录；local 缺省 `%LOCALAPPDATA%\DailyPilot\wechat-decrypt`，remote 必填 |
| `wechat.python` | `""` | 上面目录里 venv 的 python；空 = `<decrypt_dir>\.venv\Scripts\python.exe` |
| `wechat.remote.host/user/port/key/ssh` | 空/空/0/空/`ssh` | remote 的 SSH 参数；`key` 空 = ssh 默认；`user` 可留给 `~/.ssh/config` |
| `wechat.group.mode` | `involved` | `involved` 只收本人发的、@本人的、回复本人的，加前后文；`none` 不收群聊 |
| `wechat.group.exclude` | `[]` | 不收的群（群名含这些字，或群 ID 相同） |
| `wechat.group.drop_at_all` / `drop_bots` | `true` | 别人发的 @所有人、群机器人的消息不收 |
| `wechat.group.before_n/before_secs/after_n/after_secs` | `8/1200/4/180` | 锚点消息前后各带多少条、多少秒内的上下文 |
| `wechat.voice` | `true` | 取语音并转写；没配转写 key 时自动不取 |
| `wechat.ad_words_extra` | `[]` | 广告词表之外追加的词 |
| `owner.wechat.nick` / `wxids` | 空 | 用户的昵称、微信号（可选；不填则从账号目录名推出） |
| `retention.wechat_days` | `15` | 原料保留天数（那天摘要没交齐不删） |
| `schedule.lines.wechat.*` | 见 §7 | 各定时任务的时刻 |
| `notify.*` | | 出问题时怎么通知用户：`lark` / `file`（写到 `<state_dir>/outbox`）/ `none`（只写日志） |
| `llm.wechat_backend` | `claude` | 摘要后端 |

## 6. 体检、试跑

```
python3 wechat_line/run_line.py --check            # 静态体检：配置、工具、路径（不连 Windows）
python3 wechat_line/run_line.py --check --live     # 再连 Windows 探一下：微信在不在、联系人表读不读得出、消息库密钥齐不齐
python3 wechat_line/run_line.py --dry-run          # 只说明这一轮会做什么，不连、不调模型、不写盘
```

体检有 `[红]` 就按提示修，退出码 1。`--live` 说「联系人表读不出来」多半是凭据失效，回 §3 加 `--force-keys` 重跑。

试跑昨天（会真的调模型和转写服务，花一点钱，先和用户说一声）：

```
python3 wechat_line/run_line.py --date <昨天，YYYY-MM-DD>
```

跑完看四样：`<数据盘>/个人记录/微信/覆盖/<日期>.json`（`status` 应为 `complete`，`partial` 就读 `gaps` 和 `notes`）、`摘要/<日期>.md`、`原料/<日期>/`、`../时间线/inbox/微信/<日期>.jsonl`。

## 7. 定时任务

不要自己写 launchd 或任务计划。`lines.wechat` 设为 `true` 后，用 Daily Pilot 的安装入口生成：

```
daily-pilot full schedule install
```

微信线的任务（时刻都在 `schedule.lines.wechat.*` 里改，缺省如下；它们和整理起跑 `schedule.noon.run_at`=13:00、`schedule.night.run_at`=02:07 咬合，不要随便改）：

| 任务 | 缺省时刻 | 做什么 |
|---|---|---|
| `am-pre` / `am-final` | 11:50 / 12:30 | 上午预跑，定稿；定稿赶在 12:45（整理开始读）之前交齐 |
| `guard-am` | 12:46 | 看门：交付不在就通知用户，不重跑 |
| `am-retry` | 13:55 | 上午没交齐或有会话没摘要出来才补跑，否则一行日志就退出 |
| `night` | 00:40 | 昨天全天，赶在 01:45 之前交齐 |
| `night-retry` | 01:10 / 03:10 / 06:10 | 昨天没交齐才补跑 |
| `guard-night` | 01:40 | 看门 |

任务调用的都是 `python3 wechat_line/run_line.py --auto <名字>`；同一时刻只跑一轮，上一轮没跑完会排队，等不到截止就放弃本轮。**跑任务的那台电脑要在这些时刻醒着**：local 是那台 Windows，remote 是装 Daily Pilot 的 Mac（Windows 那台也得醒着并开着微信）。

`wechat_line/jobs.py` 是这些任务的平台无关清单，`install_launchd.py` 是只装微信线这几个任务的 macOS 备用入口（`daily-pilot full schedule` 能用时不需要它）。

## 8. 出了问题

| 现象 | 多半是 | 处理 |
|---|---|---|
| 覆盖说明 `blocked`，原因「没拿到」 | ssh 不通 / 微信没开 / 凭据失效 | `--check --live` 看是哪一步；ssh 手动试一下 |
| 联系人表读不出来、消息库缺密钥 | 微信升级、换号、重新登录 | Windows 上 `prepare.py --force-keys`（可能要管理员窗口） |
| 缺口「PC 微信没在运行 / 才启动 / 休眠」 | 那台电脑夜里睡了 | 改电源设置；缺口是真实的，补不回来 |
| 语音没转写 | 没配转写 key，或 `silk-python` 装不上（缺 VC++ 运行库） | 配 key；装 Microsoft Visual C++ Redistributable 后重跑 `prepare.py` |
| ssh 报 `Permission denied` / 卡住 | 密钥没放对，或密码登录 | §4；Daily Pilot 用 `BatchMode`，不会等输入 |
| 摘要里很多「规则版」 | 模型没调通（`claude` 没登录、额度） | `claude -p` 手动试；下一轮会补，不用手动重跑 |
| 想重做某一天 | | `run_line.py --date <日期> --force`（会重新调模型） |

各任务的日志位置看 `daily-pilot full status`（用 `install_launchd.py` 装的在 `<state_dir>/wechat-line/logs/`）；出事时通知用户的内容只写缺口原因，不含聊天内容。

## 9. 自己改动后

`python3 wechat_line/tests/run_tests.py`：标准库 unittest，全在临时目录里、用虚构数据，不连任何机器、不解密、不调模型、不读真实配置。
