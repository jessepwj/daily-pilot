# 外网 / 4G-5G 远程加速：代理分流、IPv6 与自建私有 Tailscale DERP 中继

本文面向 **执行部署的 AI 助手**。当用户反馈「出门用 4G/5G 远程控制电脑 / 看 AI 对话很慢、经常卡顿或重连」，或者「有云服务器 / 愿意租一台轻量服务器把外网远程速度拉满」时，按本文完成诊断、选型、安全部署与多轮验收。

> **先说清一个误区**：**不要建议用户花钱开 Tailscale 会员来提速**。Tailscale 官方明确不按免费 / 付费区分网速和带宽，付费版与免费版共用同一批海外公共 DERP 中继服务器（中国大陆无官方节点）。真正解决国内蜂窝网络慢的办法是：**改善直连打洞（代理排除 + IPv6）** 或 **自建一台就近的私有 DERP 中继节点**。

---

## 一、先诊断瓶颈，再让用户选方案

1. **检查客户端当前链路与延迟**：
   - 电脑端执行 `tailscale status --json` 与 `tailscale netcheck`（macOS App 版路径通常为 `/Applications/Tailscale.app/Contents/MacOS/Tailscale`）。
   - 看 3 个关键指标：
     - `Peer.CurAddr` 是否为局域网直连（同 Wi-Fi 下应为局域网 IP，延迟通常 `< 30ms`）；
     - `Self.Relay` 与 `Peer.Relay` 是否落在了海外节点（如 `sfo` / `lax` / `hkg` / `tok` 延迟 `150–300ms+`）；
     - `IPv6` 是否为 `no`，以及本机代理软件（Clash Verge / Mihomo 等）是否开了 TUN 模式把 Tailscale 流量或域名拽进了代理 / `fake-ip`。
2. **确认 App / Hub 侧基线（Daily Pilot 已内置，无需重复造轮子）**：
   - Daily Pilot Companion / AI Hub 已内置：同 `/24` 局域网始终优先（不死守上次的 Tailscale 路由）、切网 `NetworkCallback` 瞬时清缓存、禁止超时原地双倍重试、`compact=1` + `/hub/step` 历史步骤懒加载、`from_seq` 增量拉取、`before_seq` 真游标翻页、`wait` 条件长轮询与即时 `hubCancel`、前端按 `data-msg-seq` 增量 DOM Patch。
   - **因此如果用户只在 4G/5G 下慢、同 Wi-Fi 下很快，主因几乎一定是 Tailscale 绕道海外公共 DERP 或本机代理 TUN 干扰。**
3. **给用户摆清三档方案**（涉及花钱、账号登录或动服务器前先让用户确认）：
   - **档 A（零成本，先做）**：本机代理软件放行 Tailscale 进程与私网网段直连 + 给家里路由器开启公网 IPv6（4G/5G 手机普遍自带 IPv6，双端有 IPv6 时可直接 P2P 打洞直连，不走中继）。
   - **档 B（最推荐，稳如局域网）**：**自建就近私有 Tailscale DERP 中继**。
     - **一次部署，全套受益**：AI 指挥台、远程桌面、ADB 控手机、多台电脑互通全部提速；中继只转发 WireGuard 密文，服务器看不到对话内容；开启 `-verify-clients` 后仅允许本账号设备使用。
     - **选机原则**：
       - **首选**：离用户日常所在城市最近的**轻量应用服务器**（如 2C2G/2C4G、大带宽峰值 30–200Mbps、大/不限流量）。
       - **避坑**：如果复用已有服务器，优先选**大带宽、低负载**的机器；**避免**选用 1–3Mbps 固定窄带宽且承载线上用户上传下载的繁忙服务器（既卡又可能挤爆线上带宽）。
       - **域名与证书**：需要一个归属用户自己的域名子域（如 `<your-derp-domain>`）指向该服务器公网 IP `<server-public-ip>`（国内机房需用已备案域名走 443 端口；不走 CDN/代理的“仅 DNS”解析）。
   - **档 C（备选，不推荐作为主力）**：传统 `frp` 端口转发。不管能否 P2P 直连，所有流量都会死磕服务器带宽，且只覆盖单个端口，综合体验不如 Tailscale + 私有 DERP。

---

## 二、安全隔离与硬红线（复用到已有生产服务器时必守）

1. **零侵入现有业务**：绝不修改服务器上既有业务代码、运行中容器、既有站点 Nginx 配置或 `/etc/resolv.conf`。新增内容全部放在独立文件：
   - 独立子域：`<your-derp-domain>` -> `<server-public-ip>`
   - 独立 Nginx 站点文件（如 `/etc/nginx/sites-available/<your-derp-domain>`）+ 独立 Upgrade `map` 文件（如 `/etc/nginx/conf.d/derp-upgrade-map.conf`，仅在现有配置未定义 `$connection_upgrade` 时新建）
   - 独立 `systemd` 服务：`tailscale-derper.service`
2. **服务器 Tailscale 节点最小权限**：
   ```bash
   tailscale up \
     --shields-up \
     --accept-routes=false \
     --accept-dns=false \
     --ssh=false \
     --hostname=<derp-node>
   ```
   - `--shields-up` 屏蔽来自 tailnet 的入站连接，不向其他设备暴露服务器端口；
   - `--accept-routes=false --accept-dns=false` 不改动服务器路由表和 DNS；
   - `--ssh=false` 不开放 Tailscale SSH。
3. **强制客户端鉴权**：`derper` **必须开启 `-verify-clients`**（连接本机 `tailscaled.sock` 校验节点归属），绝不在公网裸跑无鉴权的 DERP 中继（防被扫描白嫖带宽）。
4. **Nginx 与端口最小暴露面**：
   - Nginx 443 TLS 仅反代 `/derp`（含子路径）、`/generate_204`、`/bootstrap-dns` 到本机 `derper` HTTP 端口（如 `127.0.0.1:33445`），**根路径 `/` 直接返回 `404`**，减少扫描暴露面。
   - `/derp` 必须使用 `proxy_http_version 1.1`、`Upgrade $http_upgrade`、`Connection $connection_upgrade`、`proxy_buffering off`、`proxy_read_timeout 600s`、`proxy_send_timeout 600s`。
   - 当 `derper` 为启用 STUN 而使用 `-a=:<http-port>` 时，**必须用宿主机防火墙（`iptables`/`nftables`/`ufw`）阻断外部直连该 TCP 端口**（仅放行 `lo` 供 Nginx 反代），云防火墙仅额外放通 **`UDP 3478`**（无状态 STUN 测速包）。
5. **`systemd` 资源硬限制与沙箱**：设置 `MemoryMax=150M`、`CPUQuota=25%`、`NoNewPrivileges=true`、`PrivateTmp=true`、`ProtectSystem=strict`、`ProtectHome=true`、`StateDirectory=derper`、`ReadWritePaths=/var/lib/derper /var/run/tailscale`、`Restart=always`，保证中继绝不会拖垮服务器其他业务。
6. **高可用兜底**：Tailscale ACL 的 `derpMap` **保持 `"OmitDefaultRegions": false`**，保留官方海外节点作容灾兜底；若自建节点维护或重启，网络不会断死。

---

## 三、参考部署步骤（AI 按目标机环境灵活适配）

### 1. 服务器端安装 `tailscale` 并编译官方 `derper`
- 安装 `tailscale`（若国内服务器访问 `tailscale.com` 超时，可直接配置 `pkgs.tailscale.com/stable/` 对应系统源安装；安装后 `systemctl enable --now tailscaled`）。
- 临时目录编译单文件 `/usr/local/bin/derper`（不污染系统环境）：
  - 在 `/tmp/go-build` 解压新版 Go tarball（国内可从镜像源下载，配合 `GOPROXY=https://goproxy.cn,direct`）；
  - 执行 `go install -ldflags="-s -w" tailscale.com/cmd/derper@latest`，拷贝到 `/usr/local/bin/derper`（`chmod 755`），完成后删除 `/tmp/go-build`。
- **动手写 `systemd` 前先跑 `/usr/local/bin/derper --help`**，核实当前版本的精确参数名（重点确认 `-a`、`-http-port`、`-stun`、`-stun-port`、`-verify-clients`、`-home`、`-hostname`）。

### 2. 登录授权与独立 DNS / TLS 证书
- 运行 `tailscale up --shields-up --accept-routes=false --accept-dns=false --ssh=false --hostname=<derp-node>` 获取登录授权 URL，由用户在 Tailscale 后台批准（若浏览器已登录可直接点 `Connect`）。
- 在域名 DNS 控制台添加 A 记录：`<derp-subdomain>` -> `<server-public-ip>`（TTL 600，仅 DNS 不套 CDN）。确认 `dig +short <your-derp-domain>`（或公共 DNS）已生效。
- 先配置 80 端口 `/.well-known/acme-challenge/` 指向 webroot（如 `/var/www/html`），`nginx -t && systemctl reload nginx`；用 `certbot certonly --webroot` 签发 Let's Encrypt 正式证书（或按服务器既有证书工具适配），再补齐 443 SSL 反代配置并 `nginx -t && systemctl reload nginx`。

### 3. 启动 `tailscale-derper.service` 并放通防火墙
参考单元要点（端口按实际情况调整）：
```ini
[Unit]
Description=Tailscale private DERP relay (TCP behind Nginx, UDP 3478 STUN)
After=network.target tailscaled.service
Wants=tailscaled.service

[Service]
Type=simple
StateDirectory=derper
ExecStart=/usr/local/bin/derper \
  -hostname=<your-derp-domain> \
  -a=:<derper-local-port> \
  -http-port=-1 \
  -stun=true \
  -stun-port=3478 \
  -verify-clients \
  -home=blank
Restart=always
RestartSec=5
MemoryMax=150M
CPUQuota=25%
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/derper /var/run/tailscale

[Install]
WantedBy=multi-user.target
```
- 宿主机 `iptables` 阻断非 `lo` 访问 `TCP <derper-local-port>`（并持久化）。
- 云平台安全组 / 轻量防火墙放通入站 `UDP 3478`（TCP 443 通常已开）。

### 4. 配置 Tailscale ACL `derpMap`
在 Tailscale 管理后台 JSON Policy Editor（保留所有原有 `tagOwners` / `grants` / `acls` / `ssh` / `tests` 不动）中增量加入：
```json
"derpMap": {
  "OmitDefaultRegions": false,
  "Regions": {
    "901": {
      "RegionID":   901,
      "RegionCode": "<region-code>",
      "RegionName": "<Region Display Name>",
      "Nodes": [
        {
          "Name":     "901a",
          "RegionID": 901,
          "HostName": "<your-derp-domain>",
          "IPv4":     "<server-public-ip>",
          "DERPPort": 443,
          "STUNPort": 3478
        }
      ]
    }
  }
}
```
保存后确认 `Save` 按钮置灰且无校验报错；在客户端执行 `tailscale debug derp-map` 确认已同步到 Region `901`。

### 5. 客户端代理分流（如 Clash Verge / Mihomo 等开启 TUN 或 `fake-ip` 的电脑）
- 修改前先备份对应配置文件。
- **TUN 排除网段**：在 `tun.route-exclude-address` 中加入 `100.64.0.0/10` 与 `<server-public-ip>/32`。
- **置顶直连规则**：加入 `DOMAIN,<your-derp-domain>,DIRECT`、`IP-CIDR,<server-public-ip>/32,DIRECT,no-resolve`，以及 Tailscale 进程直连（如 macOS：`PROCESS-NAME,Tailscale,DIRECT`、`PROCESS-NAME,IPNExtension,DIRECT`；Windows/Linux 按实际进程名适配）。
- **`dns.fake-ip-filter`**：加入 `<your-derp-domain>`（以及需要直连解析的根域），**保留原有内置条目**（如 `*.lan`、`*.local`、`localhost.ptlogin2.qq.com` 等）。
- **改后必须重启 / 重载代理核验运行态规则已生效**，并同时验证外网代理（如 Google）和国内站点（及 `<your-derp-domain>`）都能正常访问。

---

## 四、实测必踩坑与排查清单（血泪经验）

1. **云厂商内网 VPC DNS 被 `tailscaled` 误拦（严重！）**：
   - 现象：`tailscale up` 后服务器对外网直连业务从外部看正常，但**服务器本机解析域名全部超时**。
   - 根因：部分云厂商内网 DNS / 元数据地址（如阿里云 `100.100.2.136/138`、`100.100.100.200`）落在 `100.64.0.0/10`（CGNAT 段），被 `tailscaled` 写入的 `ts-input` 规则（`-s 100.64.0.0/10 ! -i tailscale0 -j DROP`）直接丢弃。
   - 解法：在 `INPUT` 链第 1 位（`ts-input` 之前）放行云内网网段入站（如 `iptables -I INPUT 1 -s 100.100.0.0/16 -i <eth-if> -j ACCEPT`），并仅对具体的内网 DNS / 元数据 `/32` IP 添加 `ip rule add to <ip>/32 lookup main priority 5000`（**不要**粗暴覆盖整个 `100.100.0.0/16`，避免遮蔽 Tailscale MagicDNS `100.100.100.100`）；写成 `oneshot` `systemd` 服务持久化。每次 `tailscale up` 后务必在服务器本机实测 `dig` 和 `curl`。
2. **`STUNPort: -1` 导致 `netcheck` 忽略私有 DERP**：
   - 现象：ACL 已经配好、`https://<your-derp-domain>/derp/latency-check` 也很快，但 `tailscale netcheck` 里自建节点延迟永远为空，`netcheck --verbose` 报 `named node "901a" has no v4 address`，设备继续选海外节点。
   - 解法：必须启用 `-stun=true -stun-port=3478`、云防火墙放通 `UDP 3478`、ACL 改为 `"STUNPort": 3478`。注意 `derper` 的 `-stun-port` 绑定在与 `-a` 相同的 IP 上，所以 `-a=127.0.0.1:33445` 会导致 STUN 也只绑在 `127.0.0.1` 外网连不到；须用 `-a=:<port>` 并靠宿主机防火墙阻断非 `lo` 的 `TCP <port>`。
3. **`ProtectSystem=strict` 导致 `derper` 反复重启**：
   - 日志报 `mkdir /var/lib/derper: read-only file system`。解法：加 `StateDirectory=derper` 与 `ReadWritePaths=/var/lib/derper /var/run/tailscale`。
4. **Nginx 反代必须走 `HTTP/1.1` Upgrade**：
   - 测试验证：`curl -v --http1.1 --max-time 3 -H "Connection: Upgrade" -H "Upgrade: DERP" -H "Derp-Fast-Start: 1" https://<your-derp-domain>/derp`；`derper` 日志应出现 `receive client key: EOF`（证明 Upgrade 穿透成功且未授权探测无法进入转发）。
5. **代理软件改错配置文件（如 Clash Verge）**：
   - 改了通用的 `Merge.yaml` 但当前激活 profile 实际上绑定了独立的 `rules` / `merge` 文件（需查 `profiles.yaml` 里 `current` 对应的 `option.merge` / `option.rules`）。改完务必调核心控制接口（如 `/rules`、`/configs`）或查看运行态确认规则数与内容真正生效，并 `dig +short <your-derp-domain>` 确认返回真实 IP 而非 `198.18.x.x`。
6. **云控制台表单限制**：
   - 添加 DNS 记录时，部分云厂商备注字段不允许英文括号等符号（如 `InvalidRemark.Format`），只用中英文、数字或下划线即可；添加防火墙规则后需确认弹窗中协议已真实变为 `UDP` 且确认按钮可点。

---

## 五、客观验收标准

全部满足才算完成：
1. **业务零影响**：若复用已有服务器，所有原有站点 HTTP 200 且核心服务 `active`；服务器本机 DNS 解析正常；`/etc/resolv.conf` 未被改写。
2. **中继安全边界**：
   - 外部直连 `TCP <derper-local-port>` 被阻断（timeout / refused）；
   - `https://<your-derp-domain>/` 返回 `404`；
   - `https://<your-derp-domain>/generate_204` 返回 `204`；
   - `https://<your-derp-domain>/derp/latency-check` 返回 `200`；
   - `derper` 启动参数确认包含 `-verify-clients` 且 `tailscale-derper.service` 处于 `active`（受 `MemoryMax`/`CPUQuota` 约束）。
3. **客户端真实提速**：
   - `tailscale netcheck` 显示 `Nearest DERP` 为自建节点且延迟明显低于海外节点（同城/邻省通常 `15–40ms`）；
   - `tailscale status --json` 中目标手机/电脑的 `Relay` 自动切换到自建 `<region-code>`（或同 Wi-Fi 下直接显示局域网 `CurAddr`）；
   - 若修改了客户端代理配置，外网代理与国内直连均已实测通过。

---

## 六、AI 跨环境自检与兜底修复要求

- 本参考面向不同操作系统（Ubuntu / Debian / CentOS / Rocky）、不同云厂商（阿里云 / 腾讯云 / 华为云 / 国际 VPS）、不同 Web 反代（Nginx / Caddy / 独立端口直连）、不同防火墙（`iptables` / `nftables` / `ufw` / `firewalld`）和不同客户端代理（Clash Verge / Mihomo / Surge / Shadowrocket / 无代理）。
- 执行时**不要死抄固定路径和命令**：先探测目标机实际网卡名、DNS 上游、既有端口占用、防火墙框架、代理软件当前激活配置文件和 `derper --help` 参数。
- 遇到端口冲突、DNS 劫持、权限拦截、证书工具差异、代理规则不生效等边角问题，在**不触碰用户现有业务、不关闭鉴权、不裸露管理端口**的安全边界内主动排查、自行修复并多轮复测达标；需要花钱买服务器、账号扫码登录、高危或不可逆操作前，停下来请用户确认或完成那一下点击。
