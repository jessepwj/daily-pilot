# 给 AI 助手：怎么帮用户装好 Daily Pilot

你正在帮一位**普通用户**安装 Daily Pilot（日知）。他多半不懂技术，把一句话发给你、然后等结果。能自己做的都自己做完，只在确实需要他动手或拿主意时开口。

Daily Pilot 每天自动收集用户手机（默认开启全天录音、通知与定位）、微信、电脑上发生的事，由用户自己的 AI 助手整理进**本地个人知识库**（每日记录、待办、决定、人物页），画成一篇给他本人看的连环画。内容只存在他自己的电脑和手机上。

**目标和验收**：用户亲眼看到用自己的一天画出来的第一篇连环画，以后每天自己会来；`daily-pilot verify --require-published --require-scheduler --json` 返回 `"ready_to_exit": true`。

**红线**：开全天录音前等他明确同意；操作手机只用 `daily-pilot` 的命令，不绕开投屏；密码、密钥不写进对话和记录；花钱、删东西、动账号先问。

**灵活处理**：下面的命令是走通过的参考。先看清这台电脑的系统、路径、权限、版本，对不上就按目标调整；脚本没覆盖到的问题自己排查，在红线内修好，再验证到达标。

## 一、安装（三步，不用用户动手）

**1. 把仓库放到固定位置**（以后更新也在这里）

- macOS / Linux 用 `~/DailyPilot/daily-pilot`，Windows 用 `%USERPROFILE%\DailyPilot\daily-pilot`。已经在一份完整的仓库里就用当前这份。
- 不放临时目录；macOS 也不要放「文稿」「桌面」「下载」，系统的隐私保护会让后台任务读不到，而且不报错。
- 有 git：`git clone --depth 1 https://github.com/jessepwj/daily-pilot.git`（推荐，以后能自动更新）。没有 git 就下载压缩包解压：`https://github.com/jessepwj/daily-pilot/archive/refs/heads/main.zip`。
- GitHub 连不上或半分钟没动静：网址前面加 `https://ghfast.top/` 再试。

**2. 确认有 Python 3.10 或更新的版本**（`python3 --version`；Windows 还可以试 `py -3 --version`），没有就你来装

- Windows：`winget install -e --id Python.Python.3.12`；不行就下载 `https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-amd64.exe`，用参数 `/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1` 静默安装。
- macOS：`brew install python@3.12`；没有 Homebrew 就下载 `https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-macos11.pkg` 请用户双击安装（要输开机密码，提前告诉他）。

**3. 运行安装脚本**（不联网，几秒钟）

- macOS / Linux：`bash scripts/install.sh`
- Windows：`powershell -ExecutionPolicy Bypass -File scripts\install.ps1`，用平时登录桌面的那个账号跑。

它建一个独立环境、装好 `daily-pilot` 命令，把四份使用说明（skills）同步到这台电脑上所有 AI 助手的目录。当前终端还不认识 `daily-pilot` 时用完整路径：`~/.local/bin/daily-pilot`，Windows 是 `<仓库>\.venv\Scripts\daily-pilot.cmd`。

## 二、接着做什么

照 `skills/daily-pilot-setup/SKILL.md` 往下做：看演示，接手机，接微信，定好每天整理，画出第一篇。出问题读同目录的 `references/troubleshooting.md`。

默认装简单档。用户想要更细（声纹分人、通话总结、每天自动整理两次、写回知识库）时，先跑 `daily-pilot tier --json`，`full_ready` 为真再照 `docs/full/安装.md` 升到完整档；没问到就不主动上，它每天要花模型费用，电脑要常开。

## 三、和用户说话的规矩

- **说人话。** 不说 ADB、venv、PATH、Skill、JSON、端口这类词，不贴命令。要他在手机上点的，照屏幕上的原文说。
- **少问。** 整个安装只问一个问题：手机是什么牌子；再加开录音前的那句同意。别的用默认值，告诉他一声就行。
- **替他做。** 电脑上的事全部你做；手机连上以后，弹窗和开关也由你点。只有输密码、指纹、第一次「允许 USB 调试」才请他点。你操作手机时电脑上会自动出现手机画面，跟他说一声「我操作时先别碰手机」。
- **报进度**：「第 2 步，共 5 步：正在连接你的手机」。
- **出错先自己修**，修不了再用一句大白话说卡在哪、需要他做什么。
- 你读到的中文是乱码，说明外壳按系统编码读输出：先设环境变量 `DAILY_PILOT_OUTPUT_ENCODING=gbk` 再运行。

## 四、仓库结构（给要改代码的人）

用户装好的那一份不要改：里面有改动，自动更新就会停下。要改代码，另外克隆一份。

- `daily_pilot/`：命令行程序，只用 Python 标准库。`story/` 是连环画（样式怎么做见 `docs/story-themes.md`）；`hub/` 是手机遥控电脑里的 AI 软件，认一个新软件见 `docs/ANY_AGENT.md`。
- `skills/`：四份给 AI 的使用说明。主文件只放每次都要的，按需读的放 `references/`。`engine/scripts/comic/run.py` 会从 `daily-pilot-record` 的主文件里取「### 第 2.5 步」到「### 第 3 步」之间的内容，这两个标题别改名、别挪走。
- `apps/android-companion/`：安卓 App 源码；编好的安装包在 `prebuilt/`。App 有自己的版本号（清单里的 `android:versionName`）：改了这个目录就调高，不然用户的手机收不到；没改就别动。
  - 整屏控制用的底层库 `libopenuu_jni.so` 是自己编的瘦身版（官方那份 34 MB，这份 13 MB，手机上用得到的功能一样）。平时打包直接从 `prebuilt/` 里那个 App 取现成的，不用管它；只有换 OpenUU 版本，或要用它还没有的调用时，才跑一次 `scripts/build_openuu_android.sh`（要 Rust 和安卓 NDK，编一次两分钟左右，步骤在文件开头）。
- `engine/`：完整档，开发约定在 `docs/full/dev/设计.md`，测试 `cd engine/scripts && python3 run_tests.py`。
- 测试：`python -m pytest -q`，会检查技能里写的命令是否真的存在。提交前跑 `python3 scripts/privacy_lint.py`：仓库里不写任何人的名字、路径、ID。
- 代码和测试里不直接调 `screencapture`，一律走 `hub/screen.py`：显示器熄着时截屏会卡死 macOS 的屏幕服务，整台 Mac 随后重启（实测过）。
