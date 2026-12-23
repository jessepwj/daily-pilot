# 在手机上用电脑里的 AI（手机 App 的「电脑」页）

用户想躺着、在外面，用手机继续和电脑上的 Claude、Codex、Cursor 这些 AI 说话时，照这里开通和修理。

## 做到什么算好

- 手机「电脑」页能看到电脑上开着的 AI 软件和对话，能发一句、看到回答、停下、新建。
- 右边「看桌面」能看到一张电脑画面。
- 电脑重启并登录以后，不用人管它自己就在。
- `daily-pilot doctor --json` 里 `remote_control` 是绿的。只有「没权限」这一条是黄的、手机上却正常，也算好：那是跑命令的这个终端没有权限，不是遥控坏了。

## 不能碰的

- 测试消息只发在**新建的对话**里，不往用户已有的对话里发，不替他点「允许、同意、付款、登录」。
- 微信、飞书、钉钉这类和真人聊天的软件不接（程序也会拦）。
- **不要自己跑 `screencapture` 去看 Mac 的桌面。** 显示器熄着的时候截屏会卡死屏幕服务，两分钟后整台 Mac 重启（实测过）。要看桌面就用手机上的「看桌面」：它会先点亮屏幕，点不亮就不截。
- 访问令牌、配对内容不贴进对话。

## 先分清要哪一种

| 用户想要 | 用什么 |
|---|---|
| 和电脑上的 AI 说话，偶尔看一眼桌面 | AI Hub（下面这套）。不用装别的软件，Mac、Windows 都行 |
| 在手机上点鼠标、整屏操作电脑 | `daily-pilot pc setup --json`：另装开源的 OpenUU（要联网下载），同时把 AI Hub 和配对也做了 |

拿不准就先开第一种。

## 开通

手机要先装好 App 并和这台电脑连着（主安装流程第 2 步）。命令在用户平时登录的那个桌面账号里跑，不要在只有 SSH 的账号里跑：它要操作的是桌面上的软件。

**Mac**

1. 先看编译工具在不在：`xcode-select -p`。没有就运行 `xcode-select --install`，请用户在弹窗里点「安装」（几分钟）。第一次读窗口时会用它编译一个小程序。
2. `daily-pilot pc hub start --json`。结果里 `method` 是 `launch_agent`，表示开机自启、掉了自己拉起；是 `background_process` 说明自启没装上，重启后就没了，看日志找原因。
3. 开两个权限：「系统设置 → 隐私与安全性」里的「辅助功能」（读写 AI 软件的窗口）和「屏幕录制」（看桌面）。系统不会自己弹窗来问，要手动点「＋」加进去。加的是运行 Hub 的那个 Python 的真实路径，用仓库里的环境问出来：`<仓库>/.venv/bin/python -c "import os,sys;print(os.path.realpath(sys.executable))"`。加完 `pc hub stop` 再 `pc hub start`。这一步要用户本人开开关，可能要输密码。
4. `daily-pilot pc pair --json`，看到 `verified_on_phone: true` 就是配好了。

**Windows**（10/11，不需要 openssl，不需要另装软件）

1. `daily-pilot pc hub start --json`。`method` 是 `startup`，表示登录后自动起来、掉了自己拉起。
2. 结果里 `firewall_open` 是假，就先跟用户说「一会儿会弹一个系统确认，请点『是』」，再运行 `daily-pilot pc hub open-firewall --json`。只放行同一网络和 Tailscale 来的这一个端口。没有管理员密码的电脑要请管理员来点。
3. `daily-pilot pc pair --json`，同上。

**最后真的用一次**：打开手机「电脑」页，确认看得到软件和对话；再在电脑上 `daily-pilot pc hub check <软件短名> --send`（会新建对话发一句测试，用掉一次额度；报没权限就改在手机上新建一个对话发一句）。

## 一部手机配多台电脑

在第二台电脑上装好 Daily Pilot，用数据线连一次手机（手机上点「允许 USB 调试」），然后**只做**：`daily-pilot phone ensure-adb`、`daily-pilot pc hub start`（Windows 加 `open-firewall`）、`daily-pilot pc pair`。

- **第二台上不要跑 `phone setup`、`phone wireless`、`phone bridge pair`**：手机只认一个无线口令，新电脑会写进自己的，第一台那条「无线桥接」就断了，拔线或手机重启后可能连不上。`pc pair` 失败时的报错会叫你跑它们，别照做，去查数据线和「允许 USB 调试」。已经跑了，就在第一台上插线重跑一次 `daily-pilot phone wireless`。
- 配了两台以后，手机「电脑」页右上角点电脑的名字就能换（手机 App 1.21.14 起）。新配的不会抢走原来那台的位置。
- 每天整理只在一台上开，别两台都装后台收集。

## 平时是怎么工作的（用户问起时）

- **软件自动出现**：电脑上打开一个 AI 对话软件，手机上就多一个标签；关掉就没了。没认出来的，点左上角菜单里的「管理软件」添加，也能在那里隐藏。命令行：`daily-pilot pc hub apps --show "<软件名>"`。
- **认错了**：手机上会出一条提示和「让 AI 修」，点了会在电脑的 Claude、Codex 或 Antigravity 里新开一个对话去修。你被叫来修时，照仓库里的 `docs/ANY_AGENT.md` 做。
- **它正在回复时再发一句**：Claude 是插话，忙完手上这一步就会看；其他软件是排队，这轮答完再发，点「立即发送」会先停下它再发。
- **暂时没发出去**：有人正在电脑上打字、电脑锁屏时，消息会留着，等停手或解锁后自动发。
- 出门用手机流量也能连，要两边都有 Tailscale（`daily-pilot phone remote-setup --json`）。慢就看同目录的 `remote-derp-acceleration.md`。

## 不对劲时

先跑 `daily-pilot doctor --json` 看 `remote_control`，再跑 `daily-pilot pc hub status --json`；日志在 `~/.daily-pilot/logs/hub.log`。

| 看到的 | 多半是 | 怎么办 |
|---|---|---|
| 手机说「暂时连不上电脑」 | Hub 没起、不在同一网络、防火墙没放行、电脑睡着了 | 看 `running`；手机和电脑连同一个 Wi-Fi；Windows 看 `firewall_open`；手机记的是配对时的地址，电脑换过网络就重跑 `pc pair` |
| `pc hub apps` 说「没有」，软件明明开着 | Mac 没有编译工具，小程序编译不出来（命令不会说明原因） | 查 `xcode-select -p`，装好再试 |
| 提示没有「辅助功能」权限 | Mac 没给，或 Python 升级后路径变了 | 按上面第 3 步重新加。在终端或 AI 软件里跑 `check`、`doctor` 报这个，可能只是那个终端没权限，以手机上的结果为准 |
| 「这台 Windows 没有自带的编译器」 | 缺 .NET Framework 4（Win10/11 本来自带，精简过的系统会少） | 把 .NET Framework 4.8 装回来 |
| 看桌面说没给屏幕录制权限 / 锁着屏 | 如字面 | 开权限；Windows 要先解锁 |
| 软件开着但发不了 | 没登录，或弹着窗口 | 手机上「看桌面」看一眼，请用户处理 |
| `status` 说在运行，`tools` 却是空的 | 刚跑过 `rotate-token`，运行中的 Hub 还拿着旧令牌 | `pc hub stop`、`pc hub start`、`pc pair` 依次跑。想换令牌，在手机「连接设置」里点「轮换令牌」更省事 |
| 更新了 Daily Pilot 但没变化 | Hub 等没人用时才自己换新 | 等一分钟，或 `pc hub stop` 再 `start` |

`pc hub stop` 只停这一次，下次登录还会起来。彻底关掉要把自启也去掉：Mac 删 `~/Library/LaunchAgents/app.dailypilot.hub.plist`；Windows 删注册表 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 里的 `DailyPilotHub`。
