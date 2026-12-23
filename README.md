# Daily Pilot

**构建你的个人本体论——个人 AI-Native 的第一步。**

想让 AI 真正懂你、随时快速拿到你的个人上下文，第一步就是把每天真实发生的事沉淀成一份本地知识库。Daily Pilot 每天自动收集你手机（默认开启全天录音、通知与定位）、微信和电脑上发生的事，整理进你自己的本地知识库，并顺手画成一篇每天可看的连环画。所有内容只存在你自己的电脑和手机上。

![今日放映：你的一天自己播成一段小片，可爱、科幻、像素三种口味](docs/images/play.webp)

## 四个核心功能

1. **自动采集并沉淀进个人知识库（你的个人本体论）**
   默认开启手机全天录音、通知与定位，结合电脑活动和微信聊天记录，每天自动提炼出你的**每日记录、待办与承诺、重要决定、人物档案**，写入本地 Obsidian 兼容的 Markdown 知识库（兼容 `claude-obsidian`）。数据全在本地，你的任何 AI 助手都能随时直接读取和检索，不用每次从零解释你是谁。
2. **每天自动生成个人连环画与多维回顾**
   把一天的记录画成一篇每天中午和晚上自动更新的连环画，支持一键「放映」、周/月回顾、人物页、海报和手机 App 查看；你答应过别人的事会一直记着，直到做完。
3. **让 AI 真正接管日常：随时查记录 + 帮你操作手机**
   基于你的个人知识库，随时可以问 AI「我最近答应过谁什么」「上周三跟谁聊了什么」「还有什么没做」；连上手机后，还能直接让 AI 替你在手机上查东西、点操作、发消息。它一动手，你的电脑上就会弹出一个窗口，实时显示手机画面，看得见它点了什么；窗口只能看、不能点，你自己关就行。
4. **在手机上继续用电脑里的 AI**
   躺着、在路上，打开手机 App 的「电脑」页，就能看电脑上 Claude、Codex、Antigravity、Gemini 的对话，发消息、发图、停下、新建，也能看一眼电脑桌面。别的 AI 对话软件（Cursor、WorkBuddy、豆包、Kimi……）在电脑上打开，大多会自动出现；没出现的可以自己加，认错了点「让 AI 修」。Mac 和 Windows 都行，一部手机可以配多台电脑。手机和电脑直接加密连接，不经过我们的任何服务器。对 AI 助手说「我想在手机上用电脑里的 AI」就会帮你开好，手机扫一下电脑屏幕上的二维码就连上。

## 怎么装：把这句话发给你的 AI 助手

> 请帮我安装 Daily Pilot：https://github.com/jessepwj/daily-pilot ，照仓库里的 AGENTS.md 一步步做，能替我做的都替我做。

Claude Code、Codex、Cursor、Antigravity 这类**能在你电脑上执行命令的 AI 助手**都可以。它会自己下载、安装，带你把手机连上、配好录音转文字，最后写入你的个人知识库并画出第一篇连环画。整个过程大约 10 分钟，装的时候只问你一个问题：手机是什么牌子。

想先看看效果再决定？装的第一步就是打开一篇示例给你看。

<details>
<summary>我想自己动手装</summary>

需要 Python 3.10 或更新的版本。

```bash
git clone --depth 1 https://github.com/jessepwj/daily-pilot.git
cd daily-pilot
bash scripts/install.sh                                          # macOS / Linux
powershell -ExecutionPolicy Bypass -File scripts\install.ps1     # Windows
daily-pilot story demo --open                                    # 先看示例：它会自己把今天播一遍，播完能翻一整周
```

安装脚本不联网、几秒钟装完。之后打开你的 AI 助手说一句「帮我配置 Daily Pilot」，接手机、配录音转文字、接微信、定时整理都由它带着做。

</details>

## 每天看到什么

每天中午和晚上自动整理两件事：一边把结构化事实写进你的**本地知识库**供 AI 随时调用，一边画成一篇**连环画**送到电脑和手机上；答应过的事做完了会自动认出来，没做完的会一直留在末尾和手机提醒里。

![Daily Pilot 每天画给你的连环画](docs/images/hero.webp)

<details>
<summary>展开查看连环画玩法、四种风格、周/月回顾、手机 App 与详细模式</summary>

- **一键「放映」**：像刷短视频一样一分钟看完一天；每周还有一段「一周放映」，手机端整屏播放。
- **四种口味，十三套样式**：可爱的（主角橘猫小航）、清爽的、科幻的（全息终端、神经网络、极光、星图）、还有把你的一天在地图上走出来的**像素小镇**。每天按内容自动挑一套，也可固定或对 AI 说「我要科幻风」「我要像素小镇」。

![可爱和清爽口味的几套样式](docs/images/looks.webp)

![科幻口味的四套样式](docs/images/scifi.webp)

![像素小镇：一天在小镇地图上重演](docs/images/pixel.webp)

- **周回顾、月日历墙与人物页**：每周自动出一页总结，每月自动出一面日历墙；「这些日子里的人」自动排出来往最多的人、久未联系的人和未办完的承诺。

![每周回顾，三种口味各一版](docs/images/week.webp)

![月回顾和人物页](docs/images/month.webp)

- **手机 App、桌面小组件与一键海报**：手机上随时看当天连环画、周/月回顾、人物页和待办，支持桌面小组件与待办早间提醒；点「海报」一键生成竖版今日海报发朋友圈。

![手机 App](docs/images/app.webp)

![今日海报，三种口味](docs/images/poster.webp)

- **越用越懂你 & 随时纠偏**：画册越攒越厚，随时翻回过去任何一天；在每篇末尾「说一句」或直接告诉 AI「多写孩子的事」「工作细节少写」，下一次就照着改。
- **随时切到专业详细版**：每篇连环画底部都能点进「详细记录」，手机 App 也可一键切换专业模式，查看每一项原始记录与开关。

</details>

## 需要什么

- 一台电脑：Windows 10/11 或 macOS。
- 一部安卓手机：安卓 8.0 以上（小米、华为、荣耀、OPPO、vivo、三星等）。**不支持 iPhone，也不支持纯血鸿蒙（HarmonyOS NEXT）。**
- 一个能在电脑上执行命令的 AI 助手。
- Windows 接好电脑微信后，安装向导会打开一次「微信消息」页：按日期看会话，取用已经下载的附件和保存过的原图，之后随时能让 AI 助手打开。
- 读电脑微信的聊天记录只在 Windows 上可用。没有 Windows 电脑也行：微信每来一条新消息，手机 App 会从通知里记下是谁发来的、开头的一行（最多 80 个字，不是完整聊天），整理时照样知道今天谁找过你。不想记，装的时候说一声，或者之后在手机 App 的设置里把「微信消息记到哪一步」改成「只记条数」。

## 两档：简单档和完整档

装好以后默认是**简单档**：Daily Pilot 在后台收集（含手机全天录音、通知、定位与电脑/微信记录），每天由你平时用的 AI 助手整理进本地知识库并画出连环画。什么电脑都能用，花费就是你的 AI 平时的额度。

想要更细，可以升到**完整档**：录音转写（带声纹分人）、通话、电脑、微信都接进来，每天中午和凌晨自动整理，不用你开对话；每条决定和待办都带原话和出处，写回人物页和项目页，还会替你跟进。它要一台常开的电脑、能无人值守调用的 AI 命令行（Claude Code；Codex 还在试验）、一部接好的安卓手机、语音转文字；按量计费时一天大约几美元到十几美元。

不确定选哪个，对你的 AI 助手说「看看我适合哪一档」：它会运行 `daily-pilot tier`，按你这台电脑有什么给出建议，缺什么也会说清楚。两档用同一个手机 App、同一个知识库，升上去或退回来都不丢东西。完整档的说明在 [`docs/full/`](docs/full/README.md)。

## 常见问题

**我的内容会传到哪里去？**
不会传给我们，Daily Pilot 没有服务器。素材、本地知识库和连环画都存在你自己的电脑上；连环画会同步一份到你自己的手机里，走家里的 Wi-Fi 或数据线。负责整理的是你自己的 AI 助手，所以它能读到这些内容，和你平时把东西发给它是一样的。插画随软件装好，画的时候不联网。手机 App 只会自己做一件联网的事：每 12 小时去 github.com 看有没有新版并下载（不带你的任何数据；装之前核对校验值和签名）。

**要花钱吗？**
Daily Pilot 本身免费、开源。你的 AI 助手每天整理一两次会用掉它的一点额度。语音转文字有两种选择：用云端服务（效果好，需少量费用），或者用你电脑自己本地转（免费）。

**会录音吗？**
**默认开启全天录音**——对话和口头约定是一天里信息量最大的部分。安装时会设好夜里 23:00–07:00 一律不录，你可以改成只在家才停，也可以随时暂停或关闭。全天录音会录到你身边的人：装之前 AI 助手会请你确认，并请你按所在地的规矩告知常在身边的人（详见 [隐私与边界](docs/full/隐私与边界.md)）。把录音变成文字有两种办法：选云端服务（MiniMax 等），录音会传到那家的服务器上转；选「用这台电脑自己转」，录音不出你的电脑。

**电脑上会记些什么？**
每半小时记一次你正在用哪个软件、窗口标题是什么（比如正在看的网页的名字），用来知道这一天在电脑上忙了什么。不截屏、不记你打的字，标题里的邮箱和长串数字会先抹掉；涉及钱、看病、找工作这类私事，整理时的约定是只用来看懂这一天，不画进连环画。不想记就对 AI 助手说「别记电脑上的活动」（`daily-pilot setup set record.collect_pc_presence=false`）。

**电脑要一直开着吗？**
不用。电脑关着的时候手机先自己存着，开机后会自动补上落下的那几天。

**AI 助手没按时整理怎么办？**
落下的日子不会丢。下次你用任何功能时它都会提醒，并把落下的一起补上；连着好几天没整理，电脑上会弹一条提醒。

**想给朋友演示，又不想露出自己的内容？**
对 AI 助手说「我要演示一下」。它会把电脑和手机上的内容换成一周的示例；演示完说一声，就换回你自己的。

**能发给别人看吗？**
可以。让 AI 助手「把今天的导出成长图」，就能发微信或朋友圈。发之前记得看一眼里面有没有不想让别人看到的内容。

<details>
<summary>给技术用户：命令、结构和扩展</summary>

Daily Pilot 是一个只用 Python 标准库写的命令行程序，加一个安卓伴侣 App 和四份给 AI 助手的使用说明（skills）。AI 助手负责理解和整理，程序负责收集、存储和出图。

```bash
daily-pilot doctor                      # 红黄绿体检
daily-pilot verify                      # 逐项实测，全部通过才算真的能用
daily-pilot story demo --open [--taste scifi|pixel] [--push]   # 一周示例，打开就自己播（加 --page 直接看长页）；--push 把示例也送到手机（演示模式）
daily-pilot story open [--album]        # 打开最新一篇 / 画册
daily-pilot story open --play [--week]  # 放映：今天（或这一周）自己播成一段竖屏小片
daily-pilot story open --week           # 这一周的回顾；--month 这个月，--people 这些日子里的人
daily-pilot story themes                # 全部样式
daily-pilot story theme <id|auto>       # 固定一种样式 / 改回自动
daily-pilot setup set story.taste=scifi     # 口味：auto / cute 可爱 / clean 清爽 / scifi 科幻 / pixel 像素小镇
daily-pilot setup set story.motion=full     # 动效：auto / full 全开 / calm 克制 / off 关
daily-pilot story push                  # 把连环画送到手机（平时发布后自动送）
daily-pilot story export --format poster   # 一屏海报（1080×1920）；png = 长图，html = 单个网页
daily-pilot setup set story.audience=pro    # 每天默认看专业版
daily-pilot record schedule show        # 上次什么时候整理、落了哪几天
daily-pilot collect --tick              # 立刻收一次素材
daily-pilot record pack                 # 打包当天素材给 AI 读
daily-pilot record publish --input x.json   # 写入记录并画出连环画
daily-pilot record todos [--done|--drop|--wait|--open|--undo 编号或几个字]   # 挂着的事 / 办完了、不做了、在等别人、还没办完、勾错了
daily-pilot record prefs [--add "多写孩子的事"]   # 这个人对整理的要求
daily-pilot vault query "关键词"         # 搜记录
daily-pilot phone look                  # 看手机屏幕
daily-pilot phone tap "发送"            # 在手机上点（电脑上会同时出现手机画面）
daily-pilot phone do '[{"open":"设置"},{"click":"WLAN"}]'   # 几步一次做完
daily-pilot phone mirror status         # 手机画面投到电脑（AI 动手机时强制开着，开不起来就拒绝操作）
daily-pilot pc hub start                # 开「在手机上用电脑里的 AI」：开机自启，掉了自己拉起（Windows 还要 open-firewall）
daily-pilot pc link                     # 电脑上打开一个二维码，手机扫一下就连上这台电脑；多台电脑各扫一次
daily-pilot pc pair                     # 手机插着线或已经无线连着时，不用扫，直接配上
daily-pilot pc hub apps                 # 电脑上开着哪些 AI 软件；--show 加一个，--hide 隐藏一个
daily-pilot pc hub check <软件>          # 看一个软件认得对不对；认错了怎么修见 docs/ANY_AGENT.md
daily-pilot wechat pull --hours 24      # 读最近 24 小时的微信（仅 Windows）
daily-pilot update                      # 立刻更新程序、使用说明和手机 App（平时会自动更新，没有开关）
```

- **记录存在哪**：一个 Obsidian 兼容的本地知识库文件夹（`wiki/daily`、`wiki/todos.md`、`wiki/decisions.md`、`wiki/people/`），兼容 `claude-obsidian`。已经有知识库的话，默认放进它里面单独的 `DailyPilot` 文件夹，不动原有内容。连环画在 `story/` 下，是纯 HTML，可以直接用浏览器打开。
- **自己做样式**：一套样式就是一个文件夹里的 `page.html` + `style.css` + `theme.json`，放进 `~/.daily-pilot/story_themes/` 就生效。字段和写法见 [docs/story-themes.md](docs/story-themes.md)。
- **回顾、人物和放映**：每发布一天就重画它所在的那一周（`story/week/`）、那个月（`story/month/`，一个月里记了三天以上才有）、人物页（`story/people.html`）和放映页（`story/play/`），纯计算，不调用 AI。
- **换主角和画风**：画面包是一个文件夹的图片加一份清单，放进 `~/.daily-pilot/story_packs/`，`daily-pilot story pack <id>` 切换。
- **四份使用说明**：`daily-pilot-setup`（安装和修理）、`daily-pilot-record`（每日整理和查询）、`daily-pilot-phone`（操作手机）、`daily-pilot-wechat`（读微信）。`daily-pilot skill install` 会同步到本机各个 AI 助手的目录。
- **手机遥控电脑里的 AI**：电脑上的 AI Hub（默认端口 18766，令牌加自签证书指纹，只接受局域网和 Tailscale；连的时候扫一次性二维码，10 分钟有效，里面没有令牌）读写 AI 软件的窗口。让它认得一个新软件，写的是一条识别规则，不用改代码，说明见 [docs/ANY_AGENT.md](docs/ANY_AGENT.md)，修好可以提交给大家用。
- **手机端**：伴侣 App 负责全天录音、通知、位置、通话录音拉取，以及拔线后的无线连接；安装包在 `prebuilt/`，源码在 `apps/android-companion/`。
- **语音转文字**：MiniMax、任何兼容 OpenAI 接口的服务，或本地 `faster-whisper`；可选轻量声纹识别，标出哪句是你本人说的。
- **网络**：安装不需要联网。更新时 GitHub 连不上会自动换镜像再试（`update.github_mirrors`，设成 `[]` 可关闭）。
- **开发**：`python -m pytest -q`；给 AI 助手的安装说明见 [AGENTS.md](AGENTS.md)。

</details>

## 许可

MIT。插画由 AI 生成，随软件以同样的许可分发。
