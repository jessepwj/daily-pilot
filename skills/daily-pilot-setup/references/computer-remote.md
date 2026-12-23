# 在手机上用电脑里的 AI（手机 App 的「电脑」页）

用户想躺着、在外面，用手机继续和电脑上的 Claude、Codex、Cursor 这些 AI 说话时，照这里开通和修理。

## 做到什么算好

- 手机「电脑」页能看到电脑上开着的 AI 软件和对话，能发一句、看到回答、停下、新建。
- 右边「看桌面」能看到一张电脑画面。
- 电脑重启并登录以后，不用人管它自己就在。
- `daily-pilot doctor --json` 里 `remote_control` 是绿的。它说「这个终端没有「辅助功能」权限，在这里看不了」不算毛病，以手机上显示的为准。

## 不能碰的

- 测试消息只发在**新建的对话**里，不往用户已有的对话里发，不替他点「允许、同意、付款、登录」。
- 微信、飞书、钉钉这类和真人聊天的软件不接（程序也会拦）。
- **不要自己跑 `screencapture` 去看 Mac 的桌面。** 显示器熄着的时候截屏会卡死屏幕服务，两分钟后整台 Mac 重启（实测过）。要看桌面就用手机上的「看桌面」：它会先点亮屏幕，点不亮就不截。
- 访问令牌、配对内容不贴进对话。`pc link` 给的链接里没有令牌，可以单独发给用户本人，别发到群里：谁先用它，谁的手机就能指挥这台电脑里的 AI。

## 先分清要哪一种

| 用户想要 | 用什么 |
|---|---|
| 和电脑上的 AI 说话，偶尔看一眼桌面 | AI Hub（下面这套）。不用装别的软件，Mac、Windows 都行 |
| 在手机上点鼠标、整屏操作电脑（「整屏实时控制」） | `daily-pilot pc setup --json`：另装开源的 OpenUU（要下载约 85MB），同时把 AI Hub 和配对也做了 |

拿不准就先开第一种。

**用户说「装上整屏实时控制」「打开整屏实时控制」**（手机上没装时会教他这么说）：

1. 手机已经在「电脑」页连着这台电脑的，运行 `daily-pilot pc setup --skip-pair --json`，不用重新扫码：手机下次点「整屏实时控制」时会自己取到口令（手机 App 1.21.22 起）。已经装过、只是没在运行，用 `daily-pilot pc start --json`。
2. 下载时 stderr 每 5 秒报一次进度，断了会接着下、太慢会换镜像。都不行就照报错里给的网址和路径，换个办法把文件放过去再跑一次（会核对 SHA-256）。
3. **Windows 会弹一次系统确认**，先跟用户说「一会儿会弹一个窗口问要不要允许更改，点『是』」，再运行。它装成系统服务（服务名 `OpenUUService`，程序在 `C:\Program Files\DailyPilot\OpenUU`），所以锁屏、弹管理员确认时手机上也看得见、点得动；只放行同一网络和 Tailscale 来的连接。要在用户的桌面里跑，SSH 里弹不出那个窗口。
4. **做到什么算好**：`daily-pilot pc status --json` 里 `running` 和 `udp_listening` 都是真；再请用户在手机「电脑」页点「看桌面」→「整屏实时控制」，看到画面、点得动。
5. 不想要了：Windows 用管理员运行 `C:\Program Files\DailyPilot\OpenUU\<版本>\OpenUU.exe --uninstall-service`，再删掉 `C:\Program Files\DailyPilot`、`C:\ProgramData\OpenUU` 和防火墙规则 `Daily Pilot Remote`；Mac 用 `daily-pilot pc stop`。

## 开通

手机上要有 App（没有就先走主安装流程第 2 步）；和这台电脑连着线最省事，没连着也行，最后一步扫码。命令在用户平时登录的那个桌面账号里跑，不要在只有 SSH 的账号里跑：它要操作的是桌面上的软件。

**Mac**

1. 先看编译工具在不在：`xcode-select -p`。没有就运行 `xcode-select --install`，请用户在弹窗里点「安装」（几分钟）。第一次读窗口时会用它编译一个小程序。
2. `daily-pilot pc hub start --json`。结果里 `method` 是 `launch_agent`，表示开机自启、掉了自己拉起；是 `background_process` 说明自启没装上，重启后就没了，原因在 `warning` 里。
3. 开两个权限：「辅助功能」（读写 AI 软件的窗口）和「屏幕录制」（看桌面）。先跟用户说「一会儿会弹两个窗口，点『打开系统设置』，把 Python 那一行的开关打开」，再运行 `daily-pilot pc hub permissions --ask`。这一步要用户本人动手，可能要输密码。开完 `pc hub stop` 再 `pc hub start`，`daily-pilot pc hub permissions` 返回 `ok` 就齐了。
   - 列表里没有 Python 这一行，才手动点「＋」加：路径用 `<仓库>/.venv/bin/python -c "import os,sys;print(os.path.realpath(sys.executable))"` 问出来。
4. 和手机连上，见下面「连上手机」。

**Windows**（10/11，不需要 openssl，不需要另装软件）

1. `daily-pilot pc hub start --json`。`method` 是 `startup`，表示登录后自动起来、掉了自己拉起。
2. 结果里 `firewall_open` 是假，就先跟用户说「一会儿会弹一个系统确认，请点『是』」，再运行 `daily-pilot pc hub open-firewall --json`。只放行同一网络和 Tailscale 来的这一个端口。没有管理员密码的电脑要请管理员来点。
3. 和手机连上，见下面「连上手机」。

**连上手机**，按手机现在够不够得着选一种：

- **手机插着线，或者平时无线连得上**：`daily-pilot pc pair --json`，看到 `verified_on_phone: true` 就好了，用户什么都不用做。
- **够不着，或者用户自己要扫**（换了网络、重装了 App、第二台电脑、说「给我连接手机的二维码」）：`daily-pilot pc link --json`。它会在电脑上打开一页二维码，Hub 没起会先拉起。
  1. 先看 `firewall_open`（Windows）：是假就先放行，不然扫了也连不上。
  2. 对用户说：「打开手机上的 Daily Pilot，点最下面的『电脑』，再点『扫一扫』，对准电脑屏幕上的二维码」。已经连着别的电脑的，在「电脑」页左上角菜单 → 连接设置 → 添加电脑里。
  3. 他不在电脑前，或 `opened` 是假又打不开浏览器：把 `link` 发给他本人，在同一页点「粘贴」；或用 `--text` 在终端里画出二维码。
  4. **核对**：`daily-pilot pc link --check --json`，`connected: true` 就是连上了，`phone` 是哪部手机。还是 `open` 就等他扫完再看；`expired` 就重跑一次 `pc link`。
  - 二维码 10 分钟有效、只能用一次，页面上能点「换一个」。同一台电脑重扫一次只会更新地址，不会多出一台。
  - 手机上没有「扫一扫」：App 太旧。连得上手机就跑 `daily-pilot update`；连不上就让它自己更新（App 开着时每 12 小时查一次新版），或者插一次线。
- 手机上的「手动填写」没有令牌那一格，填完只能整屏操作电脑，和 AI 说话不行。别让用户去填，也不要替他填。

**最后真的用一次**：打开手机「电脑」页，确认看得到软件和对话；再在电脑上 `daily-pilot pc hub check <软件短名> --send`（会新建对话发一句测试，用掉一次额度；报没权限就改在手机上新建一个对话发一句）。

## 一部手机配多台电脑

在第二台电脑上装好 Daily Pilot，`daily-pilot pc hub start`（Windows 加 `open-firewall`），再 `daily-pilot pc link` 让用户扫一下。不用插线。

- 第二台也要能不插线操作手机（不只是手机操作它），用数据线连一次手机，`daily-pilot phone ensure-adb` 再 `daily-pilot phone wireless`：它沿用手机上已有的口令，不影响第一台。
- 配了两台以后，手机「电脑」页右上角点电脑的名字就能换（手机 App 1.21.14 起）。扫码连上的马上就用这台；`pc pair` 配的不会抢走原来那台的位置。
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
| 手机说「暂时连不上电脑」 | Hub 没起、不在同一网络、防火墙没放行、电脑睡着了 | 看 `running`；手机和电脑连同一个 Wi-Fi；Windows 看 `firewall_open`；电脑的地址变了手机会自己跟上（App 1.21.22 起），但得先连上一次：连不上又没有 Tailscale，就重跑 `pc pair`，或者 `pc link` 让用户再扫一次 |
| 扫了二维码说「没找到这台电脑」 | 手机和电脑不在同一个网络，或 Windows 防火墙没放行 | 手机连上同一个 Wi-Fi（不是访客网络），或两边都开 Tailscale；Windows 跑 `pc hub open-firewall`；再点「再试一次」 |
| `pc hub apps` 说看不到电脑上开着哪些软件 | Mac 没有编译工具，小程序编译不出来 | 照它给的 `fix` 装好再试 |
| 手机点「整屏实时控制」说「连接失败」 | 电脑上没在运行、防火墙没放行，或两边不在同一个网络 | `daily-pilot pc status --json` 看 `running`、`udp_listening`；不对就 `pc start`，Windows 再不行重跑 `pc setup --skip-pair --force-install`（会重新放行防火墙） |
| 提示没有「辅助功能」权限 | Mac 没给，或 Python 升级后要重新给 | 以 `daily-pilot pc hub permissions` 的结果为准（它问的是 Hub 自己；在终端里跑 `check` 报没权限，可能只是那个终端没有）。缺就按上面第 3 步再来一次 |
| 「这台 Windows 没有自带的编译器」 | 缺 .NET Framework 4（Win10/11 本来自带，精简过的系统会少） | 把 .NET Framework 4.8 装回来 |
| 看桌面说没给屏幕录制权限 / 锁着屏 | 如字面 | 开权限；Windows 要先解锁 |
| 软件开着但发不了 | 没登录，或弹着窗口 | 手机上「看桌面」看一眼，请用户处理 |
| 换过令牌后手机连不上 | `pc hub rotate-token` 之后旧令牌立刻失效 | 重跑 `pc pair`，或 `pc link` 扫一次。想换令牌，在手机「连接设置」里点「轮换令牌」更省事，不用重新配对 |
| 更新了 Daily Pilot 但没变化 | Hub 等没人用时才自己换新 | 等一分钟，或 `pc hub stop` 再 `start` |

`pc hub stop` 只停这一次，下次登录还会起来；彻底关掉用 `daily-pilot pc hub uninstall-service`。
