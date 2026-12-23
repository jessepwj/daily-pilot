# 出问题时：按系统差异自检，自己修好

主文件里的步骤在常见的 Mac 和 Windows 上走通过。用户的电脑和手机总有不一样的地方，对不上就照这里排查。目标不变：`daily-pilot doctor --json` 没有红，`daily-pilot verify --json` 的 `ready_to_exit` 为真，用户真的看到、用到了。

## 排查的顺序

1. 有 `~/.daily-pilot/local-notes.md` 先看它：前面的 AI 在这台电脑上踩过的坑。
2. 读命令返回的 `error`、`user_action`、`fix`、`warning`、`hint`，照做一次。
3. 还不行就看现场：日志在 `~/.daily-pilot/logs/`（`collect.*.log` 收集，`organize-日期.log` 自动整理，`hub.log` 电脑遥控，`remote_host.log` 整屏遥控）；命令的写法看 `--help`；手机上的情况用 `phone look`。
4. 找到原因再动手，一次改一处，改完把原来失败的那一步重跑一遍，最后再跑 `doctor` 和 `verify`。
5. 新坑记进 `~/.daily-pilot/local-notes.md`：日期、现象、原因、办法，一条几行。不写密码、密钥、聊天内容。

**不要改仓库文件夹和各 AI 目录里装好的技能。** 仓库里有改动时自动更新会一直停在「工作区存在未提交改动」；装好的技能下次更新会被换成新版（改过的会备份到 `~/.daily-pilot/skill-backups/`）。对别人也有用的发现，问过用户再到 https://github.com/jessepwj/daily-pilot/issues 提，去掉名字、路径、聊天内容；要提代码就另外克隆一份来改。

## 装和跑命令

| 看到的 | 原因 | 办法 |
|---|---|---|
| 不认识 `daily-pilot` | 当前终端还没拿到新的 PATH | 用完整路径：Mac、Linux `~/.local/bin/daily-pilot`；Windows `<仓库>\.venv\Scripts\daily-pilot.cmd` |
| 不知道仓库在哪 | | 各 AI 技能目录里 `daily-pilot-setup/.daily-pilot-skill.json` 的 `source_repo` |
| 中文是乱码（Windows） | 外壳按 GBK 读输出，命令输出的是 UTF-8 | 先设环境变量 `DAILY_PILOT_OUTPUT_ENCODING=gbk` |
| Windows 上传 JSON 报 `JSONDecodeError` | PowerShell 5.1 会吃掉参数里的双引号 | 单个设置用 `setup set 键=值`；一整段就存成 UTF-8 文件，`setup apply --json-data <文件>`、`record publish --input <文件>` 都收文件路径；手机连做几步把 JSON 存成不带 BOM 的 UTF-8 文件，设 `PYTHONUTF8=1` 后用 `cmd /c "daily-pilot phone do - < steps.json"` |
| `pip` 装可选组件没效果 | 装到了别的 Python 里 | 用仓库自己的：Mac `<仓库>/.venv/bin/python -m pip install -r <仓库>/requirements-….txt`；Windows `<仓库>\.venv\Scripts\python.exe -m pip …`。国内慢就加 `-i https://mirrors.aliyun.com/pypi/simple/` |
| Mac 上后台收集一直没动静、没日志 | 仓库放在「文稿」「桌面」「下载」里，系统隐私保护拦住了后台任务 | 搬到 `~/DailyPilot/daily-pilot`，重跑 `bash scripts/install.sh` 和 `daily-pilot collect --install-schedule` |
| `collect --install-schedule` 返回 `ok: false`，`doctor` 却说装好了 | 体检只看配置文件在不在 | 以安装命令的返回为准；Mac 用 `launchctl print gui/$(id -u)/app.dailypilot.collect` 看有没有真的加载 |
| 下载慢或连不上 GitHub | | 网址前加 `https://ghfast.top/`；程序自己的更新会自动换镜像 |

## 手机

| 看到的 | 办法 |
|---|---|
| `ERR_NO_DEVICE` | 换一根能传数据的线；手机通知栏把 USB 用途改成「传输文件」；Windows 看设备管理器有没有黄色感叹号 |
| `ERR_UNAUTHORIZED` | 请用户解锁手机，勾「一律允许」再点「允许」；没弹窗就拔线重插 |
| `ERR_USB_INSTALL_RESTRICTED`、`INSTALL_FAILED_USER_RESTRICTED` | `phone guide --brand <品牌>` 的 `owner_steps` 里有开关没开，或倒计时里没点确认 |
| `ERR_INJECT_EVENTS`（点了没反应） | 同上，差的是「USB 调试（安全设置）」「USB 模拟点击」「禁止权限监控」这一类 |
| 通知或无障碍开关是灰的 | 应用详情右上角「⋮」→「允许受限设置」 |
| `ERR_MIRROR_REQUIRED` | 投屏没开起来，手机操作不会执行。照返回的 `fix` 处理，常见是 `daily-pilot phone mirror install`；不要绕开 |
| `ERR_WIRELESS_5555_LOST`、手机重启后连不上 | `daily-pilot phone restore-wireless --json`；不行就在手机 App 点「恢复远程控制」，再不行插线重跑 `phone wireless` |
| `ERR_ADB_LOCAL_NETWORK`（Mac，`No route to host`） | `daily-pilot collect --install-schedule` 重装一次，或在用户平时的终端里跑 `adb kill-server && adb start-server` |
| 装完权限又没了 | 小米（HyperOS）等系统装完几秒内会重置权限：等一会儿 `daily-pilot phone grant --json`，再看 `phone ctl selftest` |
| 录音没开、夜里停录没设上 | 看 `phone setup` 返回的 `warning`，再 `phone rec status`、`phone privacy show`。用户自己关的不要打开 |

## 每天的整理没来

`daily-pilot record schedule show --json`：`schedule_registered` 是假，说明定时没设；`pending_days` 是落下的日子，按 `daily-pilot-record` 技能补。后台自动整理没跑成，看 `organize-日期.log` 最后几行，多半是 AI 命令没登录、没权限用工具，或换了参数。`daily-pilot tier --json` 里 `current` 是 `full` 的电脑归完整档管：看 `daily-pilot full doctor --json`、`daily-pilot full status --json` 和 `docs/full/常见问题.md`。

## 更新

自动进行，没有开关，不用问用户。命令输出里的 `[daily-pilot:update]`：

- `[AUTO_UPDATED]`：已经更新好了。先做完手上的事，最后说一声到了哪一版、改进了什么。
- `[UPDATE_AVAILABLE]`：写着「请你直接运行 `daily-pilot update`」就照做（压缩包装的，或后台连不上 GitHub）；没写就不用管。
- `[AUTO_UPDATE_FAILED]`：把原因告诉用户；程序过几小时会再试，想马上试就运行 `daily-pilot update`。
- 手机 App 会一起更新。手机上弹出的安装确认由你用 `phone look`、`phone tap` 点掉。

## 卸载

先问要不要留下记录。依次：`daily-pilot collect --uninstall-schedule`；你自己设的定时整理删掉；开过电脑遥控的，按 `computer-remote.md` 最后一段去掉自启；装过完整档的 `daily-pilot full schedule remove`；手机上卸载 Daily Pilot App；删仓库文件夹、`~/.local/bin/daily-pilot` 和 `dp`（Windows 是用户 PATH 里那一项）、各 AI 技能目录里的四个 `daily-pilot-*`。记录在 `daily-pilot vault info --json` 说的文件夹里，素材在 `~/DailyPilotData`，设置在 `~/.daily-pilot`；这三处用户明确说删才删。
