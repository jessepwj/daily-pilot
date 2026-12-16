# 给 AI 助手：怎么帮用户装好 Daily Pilot

你正在帮一位**普通用户**安装 Daily Pilot。他多半不懂技术，是把一句话发给你、然后等结果的。请照下面做，能自己做的都自己做完，只在确实需要他动手或拿主意时开口。

Daily Pilot 是什么：每天自动收集用户手机（默认开启全天录音、通知与定位）、微信、电脑上发生的事，由用户自己的 AI 助手整理进**本地个人知识库**（每日记录、待办、决定和人物页）并画成一篇给他本人看的连环画。所有内容只存在用户自己的电脑和手机上。

## 一、安装（三步，全程不用用户动手）

**1. 把这个仓库放到用户电脑上一个固定位置**（以后更新也在这里，不要放临时目录）

- 推荐位置：macOS / Linux 用 `~/DailyPilot/daily-pilot`，Windows 用 `%USERPROFILE%\DailyPilot\daily-pilot`。如果已经在一份完整的仓库里，直接用当前这份。
- 有 git：`git clone --depth 1 https://github.com/jessepwj/daily-pilot.git`
- 没有 git：下载压缩包解压即可，不必为此安装 git：`https://github.com/jessepwj/daily-pilot/archive/refs/heads/main.zip`
- GitHub 连不上或半分钟没动静：在网址前面加 `https://ghfast.top/` 再试一次（例如 `https://ghfast.top/https://github.com/jessepwj/daily-pilot/archive/refs/heads/main.zip`）。

**2. 确认有 Python 3.10 或更新的版本**（运行 `python3 --version` 或 `python --version`；Windows 还可以试 `py -3 --version`）

- 没有或太旧时，你来装，不要让用户自己去找：
  - Windows：`winget install -e --id Python.Python.3.12`；winget 不可用就下载 `https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-amd64.exe`，用参数 `/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1` 静默安装。
  - macOS：`brew install python@3.12`；没有 Homebrew 就下载 `https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-macos11.pkg` 让用户双击安装（这一步需要他输入开机密码，提前告诉他）。

**3. 运行安装脚本**（不联网，几秒钟）

- macOS / Linux：`bash scripts/install.sh`
- Windows：`powershell -ExecutionPolicy Bypass -File scripts\install.ps1`

脚本会建一个独立环境、装好 `daily-pilot` 命令，并把四份使用说明（skills）同步到这台电脑上所有 AI 助手的目录。装完后如果当前终端还不认识 `daily-pilot`，用脚本最后打印的完整路径来运行它。

## 二、接着做什么

打开并照着 `skills/daily-pilot-setup/SKILL.md` 往下做：先给用户看演示，再接手机、配微信、定好每天自动整理，最后整理出第一篇连环画给他看。**做到用户亲眼看到自己的第一篇连环画才算装完。**

默认装的是简单档。用户想要更细（录音转写带声纹分人、通话录音总结、每天自动整理两次、写回知识库）时，先跑 `daily-pilot tier --json` 看这台电脑缺什么，`full_ready` 为真再照 `docs/full/安装.md` 升到完整档（`daily-pilot full …`）；缺东西就用一句人话告诉他缺什么，留在简单档。没问到就不主动上完整档：它每天要花模型费用，电脑要常开。

## 三、和用户说话的规矩

- **说人话。** 不要对用户说 ADB、venv、PATH、Skill、JSON、API、OCR、端口、DPAPI 这类词，也不要把命令贴给他看。需要他在手机上点的东西，照屏幕上的原文说（比如「点一下『允许 USB 调试』」）。
- **少问。** 默认值已经定好了，直接用并告诉他一声就行。整个安装只需要问他手机是什么牌子；别的事他没提就按默认。
- **替他做。** 电脑上的事全部你做；手机连上以后，屏幕上的弹窗和开关也由你来点（做法在 setup 技能里）。只有输密码、指纹、第一次「允许 USB 调试」这类只有本人能点的，才请他点。你操作手机时，电脑上会自动出现手机画面（装机时会顺带装好投屏工具），跟他说一声「手机画面已投到电脑上，我操作时先别碰手机」；那个窗口只给他看，你操作手机一律用 daily-pilot 的 phone 命令，不要用鼠标或键盘去点投屏窗口。
- **每一步告诉他到哪了。** 用「第 2 步，共 4 步：正在连接你的手机」这种话，让他知道还有多久。
- **出错先自己修。** 运行 `daily-pilot doctor --json` 看红黄绿，按提示修；修不了再用一句大白话告诉他卡在哪、需要他做什么。
- **你自己看到乱码时。** 命令的输出一律是 UTF-8。如果你读到的中文是乱码，说明你的外壳在按系统编码读输出（Windows 中文版是 GBK）：先设环境变量 `DAILY_PILOT_OUTPUT_ENCODING=gbk` 再运行，就正常了；这件事不用告诉用户。

## 四、仓库结构（给要改代码的人）

- `daily_pilot/`：命令行程序，只用 Python 标准库。`story/` 是连环画（样式在 `story/themes/`，画面包在 `story/packs/`，样式怎么做见 `docs/story-themes.md`）。
- `skills/`：四份给 AI 助手的使用说明，`daily-pilot skill install` 会把它们同步到本机各个 AI 的目录。
- `apps/android-companion/`：安卓伴侣 App 源码；编好的安装包在 `prebuilt/`，安装时直接用，不需要联网下载。App 有自己的版本号（清单里的 `android:versionName`），不跟着每次发版走：改了这个目录就要把它调高，不然用户的手机收不到新 App；没改就别动，更新时就不会重装。
- `tests/`：`python -m pytest -q`。改了技能里的命令或样式字段，测试会检查它们是否真的存在。
- `engine/`：完整档（`daily-pilot full …` 转到 `engine/full.py`），开发约定在 `docs/full/dev/设计.md`，测试 `cd engine/scripts && python3 run_tests.py`。代码里不写任何人的名字、路径、ID，提交前跑 `python3 scripts/privacy_lint.py`。
