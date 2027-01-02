# Claude Box（macOS 双容器网络与环境隔离方案）

面向 **个人合规主力账号**、同时覆盖 **Claude Code CLI + 官方 Claude Desktop（Linux Beta）+ 认证用 Chromium** 的轻量级双容器隔离方案（推荐在 Apple Silicon 上配合 **OrbStack** 运行原生 `linux/arm64` 镜像）。

> **技术边界与非保证声明**：本方案仅在本地验证并强制执行**网络单出口硬断流、零明文代理变量、纯美区/ISP 一致环境约束、实例级状态隔离与运行期 IP 漂移熔断**，以降低网络与环境侧异常信号。**任何本地工程方案都无法证明或保证账号一定不触发平台风控**（平台风控同时涉及账号历史、支付账单、使用行为及服务端策略变更）。另据 Anthropic 官方说明，Linux 版 Claude Desktop 当前为 **Beta**（要求 Debian 12+ / Ubuntu 22.04+，支持 arm64/x64），且 **不支持 Computer Use**。

- **宿主机日常零干扰与最小工作区暴露**：不改写 Clash Verge 日常分流与公司内网，不开启宿主机免密 SSH（零 `hostrun` 宿主机权限暴露）；通过 `CODE_DIRS` 数组仅显式挂载你指定的专用工作区或单个项目目录到 `/workspace/<项目名>`（也向后兼容单目录 `CODE_DIR` 挂载到 `/workspace/code`），校验器会逐项拦截 `$HOME`、`~/.ssh`、`~/.config` 等高危宽路径、重名挂载及父子嵌套目录，日常在 Ghostty 终端用 `claude-box` 自动映射宿主机当前目录并直连容器内官方 `claude` CLI，Xcode / DevEco / Android Studio 继续在宿主机原生运行。
- **底座强摘要固定 + 显式依赖 + 应用层版本留痕**：`net` 底座强制校验 `@sha256:` 摘要（默认 `ghcr.io/sagernet/sing-box:v1.14.13@sha256:...`）并显式安装 `iproute2`、`netcat-openbsd`、`nftables`；`desktop` 底座强制校验 `@sha256:` 摘要（默认 `lscr.io/linuxserver/webtop:debian-xfce-51e92fb6-ls231@sha256:...`），彻底拒绝 `:latest` / `:main` / `:1.14.13` 等无摘要浮动标签。应用层（`claude-desktop`、`chromium`、`claude` CLI）因上游官方源滚动淘汰旧包且服务端会拒绝过旧客户端，默认在构建时写入 `/etc/claude-box-build-manifest.txt` 留痕并禁止运行期静默升级（亦支持通过 `CLAUDE_DESKTOP_VERSION` / `CHROMIUM_VERSION` 构建参数按需指定版本）。
- **保留 Chromium / Electron 内层沙箱（无 `--no-sandbox`）**：`desktop` 挂载基于 Moby v27.5.1 默认白名单（`SCMP_ACT_ERRNO`）派生的最小定制 [seccomp-chromium.json](docker/desktop/seccomp-chromium.json)，在不授予 `CAP_SYS_ADMIN`、不开启 `seccomp=unconfined` 的前提下仅放行 user-namespace 沙箱必需系统调用（`clone`、`clone3`、`unshare`、`setns`、`chroot`），让 Claude Desktop 与 Chromium 保持内层进程沙箱开启。
- **内核级单目标硬件断流（零 `HTTP_PROXY` 环境变量）**：`net` 容器在启动 `sing-box` 之前先挂载默认拒绝（`policy drop`）的 `nftables` 规则——`eth0` 主动出站**仅放行带 `0x29a` 标记且目标严格等于 `<RELAY_IP>:<RELAY_PORT>` 的加密隧道包**，其余 IPv4/IPv6/UDP/ICMP/LAN/`host.docker.internal`/国内 DNS 全部在内核层丢弃，并执行启动期裸连自检；`desktop` 共用 `net` 网络命名空间且无 `NET_ADMIN`/`SYS_ADMIN`（按 Moby `daemon/container_operations.go` 实现，在 `network_mode: service:net` 下 `net` 的 `BOX_HOSTNAME` 与 `/etc/hostname` 会同步到 `desktop`，并由 `box-audit` 在运行态实测断言），容器内零 `HTTP_PROXY` 环境变量，哪怕 `sing-box` 崩溃或配错也绝不漏包。
- **脱离日常分流、严格单出口**：`net` 容器直连你现有的专用单跳加密 ISP 中转节点（字面 IPv4、锁 IPv4、禁 UDP/QUIC、无 `DIRECT`/fallback、远端 DoH 经同隧道出站、零国内 bootstrap DNS），仅需在宿主机 Clash Verge TUN 排除 `<RELAY_IP>/32`；同时预留 `templates/sing-box-wireguard.json.tmpl` 供未来升级自建家宽/双 ISP 三层 WireGuard 落地。
- **全美区 / 与 ISP 一致的纯净环境（零中国特征）**：
  - 首次启动经隔离隧道并发查询 3 个 GeoIP 源，执行**严格多数共识投票（必须至少 2/3 独立源对国家+城市 IANA 时区完全一致，否则 fail-closed 拒启并要求人工固定 `LOCK_COUNTRY`/`LOCK_TZ`）**，精确锁定后永久写入 `/config/.region`（遇到不受支持地区或 IP 与 `EXPECTED_ISP_IP` 不符直接阻断）；
  - 全链路锁定纯英文 locale（美区自动锁定 `en_US.UTF-8` / `en-US`）与美式键盘布局（`XKBLAYOUT="us"` + `setxkbmap us`），Chromium 托管策略强锁英文并禁用账号偏好同步、DoH、QUIC、非代理 WebRTC UDP；
  - 容器镜像**严禁任何中文输入法与中文 locale**：不安装 `fcitx5`/`ibus` 等输入法、不生成 `zh_*` locale、不访问国内探测站点；仅保留标准 `fonts-noto-cjk` 显示字体以便正常阅读中文内容与回复；
  - 每个实例拥有独立 `external` 保护数据卷、独立持久化随机 `hostname` 和 `machine-id`，支持多实例状态与身份隔离（默认 `main`，后续新增或更换账号时可独立创建新实例）。
- **运行期最严 fail-closed 看门狗**：宿主机 `LaunchAgent` 每 60 秒低频通过隔离隧道核对出口 IP，专防“隧道未断但远端出口 IP 运行中途悄悄漂移”的隐形风险。一旦漂移或失联，立刻 **① 向 `net` 插入 `nftables` 阻断规则毫秒级断网 → ② 自动强停 `desktop`/`net` 双容器终结全部 Claude 会话 → ③ 写入 `watchdog.tripped` 锁文件 → ④ 弹 macOS 通知告警**。

> **隐私约定**：本目录所有模板、脚本、文档与测试仅使用占位符（如 `<RELAY_IP>`、`<RELAY_PORT>`、`<EXPECTED_ISP_IP>`）。所有真实节点参数、IP、凭据与实例状态一律保存在仓库外的 `~/.config/claude-box/`（`chmod 700 / 600`），严禁提交到 Git 仓库。

---

## 一、五层架构图

```mermaid
flowchart TD
    Daily["宿主机日常软件 / Xcode / DevEco / 日常 Chrome"] --> CV["Clash Verge Rev (日常分流 / 国内直连 / 公司内网)"]
    CV -. "TUN 路由排除 <RELAY_IP>/32 避免双层套娃" .-> NIC["Mac 物理网卡"]

    Ghostty["Ghostty 终端: claude-box"] --> L1["第 1 层: 宿主机启动防呆\n校验 watchdog.tripped + config/sing-box 不变量 + <RELAY_IP> 不走 TUN + 出口 IP"]
    Browser["本机浏览器: http://127.0.0.1:13000\n(仅访问 Selkies 隔离桌面)"] --> L1

    L1 --> Desk["第 4 层: desktop 容器 (arm64 Debian XFCE, 无 NET_ADMIN/SYS_ADMIN)\nClaude Desktop + Claude Code CLI + Auth Chromium\n纯美区 en_US / ISP 城市时区 / 美式键盘 / 零 CJK 字体与输入法 / 零 HTTP_PROXY"]
    Desk -- "network_mode: service:net" --> Tun["第 3 层: net 容器 sing-box 透明网关 (tun0)\nipv4_only | 远端 DoH (1.1.1.1 detour isp-exit) | UDP/IPv6 REJECT | mark 0x29a"]
    Tun --> Nft["第 2 层: net 容器内核 nftables 默认丢弃 (policy drop)\neth0 主动出站仅放行 mark 0x29a -> <RELAY_IP>:<RELAY_PORT>/tcp\n其余公网 / LAN / host.docker.internal / IPv6 / UDP / 国内 DNS 全丢弃"]
    Nft --> Relay["专用单跳加密 ISP 中转 (<RELAY_IP>:<RELAY_PORT>, 远端 UDP blocked + 零回落)"]
    Relay --> ISP["独享静态住宅 ISP 出口 (EXPECTED_ISP_IP)"]

    WD["第 5 层: 宿主机 60s 运行期看门狗 (LaunchAgent)\n定时经容器隧道校验出口 IP == EXPECTED_ISP_IP"] -. "漂移/失联 -> 毫秒插 nft drop + 强停双容器 + 锁文件 + 通知" .-> Nft
```

---

## 二、目录结构

```text
script/claude-box/
├── README.md                                  # 本说明文档、部署步骤与全链路防封清单
├── docker/
│   ├── compose.yaml                           # 标准双容器编排（兼容 OrbStack / Colima / Docker Desktop）
│   ├── net/
│   │   ├── Dockerfile                         # 固定摘要 sing-box v1.14.13 + 显式安装 iproute2/netcat-openbsd/nftables
│   │   ├── net-entrypoint.sh                  # 单目标 nftables 硬件断流 + 裸连自检 + TUN 网段避让
│   │   └── resolv.conf                        # 只读 1.1.1.1 / 8.8.8.8（由 tun0 劫持走远端 DoH）
│   └── desktop/
│       ├── Dockerfile                         # 原生 arm64（兼容 amd64）：官方 claude-desktop + Chromium + 基础显示字体 + 版本清单留痕
│       ├── seccomp-chromium.json              # Moby 默认白名单（SCMP_ACT_ERRNO）+ 最小 userns 沙箱系统调用放行（免 --no-sandbox）
│       └── root/
│           ├── custom-cont-init.d/
│           │   ├── 05-region-lock             # 首次 3 源 GeoIP 投票永久锁定 ISP 城市级时区与英文策略
│           │   ├── 10-identity-lock           # 持久化每实例随机 machine-id
│           │   └── 20-user-setup              # GNOME 钥匙环、桌面图标、HiDPI、美式键盘与 Chromium 加固
│           ├── defaults/startwm.sh            # 桌面会话启动前清洗容器/代理/IME 环境变量
│           └── usr/local/
│               ├── lib/region.sh              # 不支持地区拦截、城市级时区投票与英文策略生成
│               └── bin/
│                   ├── claude-cli-entry       # 干净环境官方 Claude Code CLI / --shell 入口
│                   ├── claude-desktop-launch  # 解锁钥匙环并启动官方 Claude Desktop
│                   ├── box-audit              # 容器内防泄漏 + 零中文/CJK 特征自查脚本
│                   └── box-update             # 手动升级 Claude Desktop / CLI / Chromium
├── templates/
│   ├── instance.env.example                   # 单实例私有参数模板（仅占位符）
│   ├── sing-box-single-hop.json.tmpl          # 模式 A：专用单跳加密 ISP 中转模板
│   ├── sing-box-wireguard.json.tmpl           # 模式 B（预留）：前置中转 + 自建家宽 WireGuard 三层落地模板
│   └── local.claude-box-watchdog.plist.tmpl   # 宿主机 60s 看门狗 LaunchAgent 模板
├── scripts/
│   ├── render-config.py                       # 私有配置渲染器与 fail-closed 不变量校验器
│   ├── watchdog.py                            # 60s 持续出口 IP 漂移熔断看门狗
│   ├── install.sh                             # 幂等安装脚本（初始化 main 实例并挂接 ~/.local/bin）
│   └── uninstall.sh                           # 清理与回滚脚本
├── bin/
│   ├── claude-box                             # Ghostty 原生终端直连容器内官方 Claude Code CLI
│   ├── claude-box-ctl                         # 实例生命周期管理（init/build/up/down/open/status/audit 等）
│   └── claude-box-check                       # 自动化防泄漏体检与破坏性故障注入验收工具
└── tests/
    └── test_claude_box.py                     # 离线单元测试（配置校验、单目标一致性、看门狗熔断、零 CJK 审计、隐私审计）
```

---

## 三、部署与启用步骤

### 1. 安装并启动 OrbStack

```zsh
brew install --cask orbstack
open -a OrbStack
```

打开 OrbStack 完成首次初始化，确认终端里 `docker info` 返回正常。

### 2. 初始化 Claude Box 命令与默认实例 `main`

```zsh
cd script/claude-box
./scripts/install.sh
```

这一步会：
- 在 `~/.local/bin/` 建立 `claude-box`、`claude-box-ctl`、`claude-box-check` 软链；
- 创建本机私有配置目录 `~/.config/claude-box/instances/main/`（`chmod 700`）并生成 `instance.env`、`sing-box.json`（`chmod 600`），同时自动为该实例生成一个持久化随机写实主机名（如 `maya-desktop-42`）。

### 3. 在 Clash Verge Rev 排除中转入口（防双层套娃）

打开 **Clash Verge Rev → 设置 → TUN 设置 → 路由排除地址（`route-exclude-address`）**，追加 `<RELAY_IP>/32`（你专用单跳加密中转机的字面 IPv4）。

### 4. 填入本机私有参数（仅存 `~/.config/claude-box/`，绝不入库）

1. 编辑 `~/.config/claude-box/instances/main/instance.env`：
   - 填写 `RELAY_IP`、`RELAY_PORT`、`EXPECTED_ISP_IP`；
   - 核对 `CODE_DIRS` 数组（默认仅包含 `$HOME/Github/workspace`，按需追加具体项目目录如 `"$HOME/Github/ecube-app"`，重名目录可用 `"宿主机路径:容器挂载名"` 区分；亦向后兼容单目录 `CODE_DIR`；每次调整后运行 `claude-box-ctl restart` 生效，无需重建镜像）；
   - 如构建镜像拉取官方源需要临时加速，可填 `BUILD_HTTP_PROXY`（仅在 `docker build` 阶段使用，绝不注入运行期容器）；
   - 地区默认 `LOCK_COUNTRY="auto"`、`LOCK_TZ="auto"`（首次启动自动按你美国 ISP 锁定精确城市时区与 `en_US.UTF-8`）。
2. 编辑 `~/.config/claude-box/instances/main/sing-box.json`：
   - 将模板中的 `<RELAY_IP>`、`server_port`、`<RELAY_UUID>`、`<RELAY_SNI_HOST>`、`<RELAY_REALITY_PUBLIC_KEY>`、`<RELAY_REALITY_SHORT_ID>` 替换为你的专用单跳 ISP 中转参数；
   - 必须保证 `server` 与 `server_port` 和 `instance.env` 中的 `RELAY_IP`/`RELAY_PORT` 完全一致，否则校验器会直接拒绝启动。

### 5. 校验、构建并启动

```zsh
claude-box-ctl verify-config
claude-box-ctl build
claude-box-ctl up
```

启动流程会自动执行：
1. 校验 `instance.env`、`sing-box.json` 所有防泄露不变量，以及 `<RELAY_IP>` 未落入 `utun*`；
2. 创建 `external` 保护数据卷 `claude-box`；
3. 拉起 `net`（先装单目标 `nftables` + 裸连自检，再起 `sing-box`）与 `desktop`（首次启动锁定城市级美区时区、英文策略与持久化 `machine-id`）；
4. 通过隔离隧道实测出口 IP 严格等于 `EXPECTED_ISP_IP`（不匹配直接自动停容器）；
5. 自动加载宿主机 60 秒看门狗 `local.claude-box-watchdog.main`。

### 6. 日常使用方式

- **Ghostty 终端直连 Claude Code CLI**（推荐日常主力，原生终端手感、零视频开销、自动把宿主机当前所在挂载项目目录映射到容器 `/workspace/<项目名>/...`）：
  ```zsh
  cd ~/Github/ecube-app
  claude-box
  ```
- **打开隔离桌面（使用 Claude Desktop 或用 Chromium 做 OAuth 登录）**：
  ```zsh
  claude-box-ctl open
  ```
  在桌面双击 `Claude Desktop` 或 `Chromium` 完成登录。登录态保存在保护卷 `claude-box` 中，重建镜像也不会丢失。
- **需要新建独立实例（备用号 / 更换账号）时**（独立设备标识、独立数据卷、独立端口、独立节点）：
  ```zsh
  claude-box-ctl init backup
  # 编辑 ~/.config/claude-box/instances/backup/{instance.env,sing-box.json}
  claude-box-ctl up -i backup
  ```

---

## 四、分层验证与故障注入验收

### 0. 仓库内离线单元测试（无需启动 Docker）

```zsh
cd script/claude-box
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

### 1. 标准全量防泄漏与美区纯净度体检

```zsh
claude-box-check
```

会逐项核验：
- Clash Verge TUN 未劫持 `<RELAY_IP>`；
- `net` 容器内核 `nftables` 为全链 `policy drop`，且仅放行 `<RELAY_IP>:<RELAY_PORT>`；
- `desktop` 无 `CAP_NET_ADMIN`/`CAP_SYS_ADMIN`，零 `HTTP_PROXY` 环境变量，IPv6 与非 DNS UDP（STUN/QUIC）均被阻断；
- 容器内时区与活体 ISP 城市一致、`LANG/LC_ALL` 为纯英文、键盘为 `us`、**零中文输入法包与进程 / 零 `zh_*` locale**；
- 60s 看门狗已加载且 `claude-box` 终端 stdin 透传正常。

### 2. 破坏性故障注入验收（强烈建议首次启用前实跑一次）

```zsh
claude-box-check --real-acceptance
```

依次真实演练：
1. **故障注入 A（内核断流验证）**：向 `net` 注入隧道切断规则，验证 `desktop` 内访问域名与直连 `1.1.1.1` 100% 失败、零回落，随后自动恢复；
2. **故障注入 B（看门狗熔断验证）**：触发 `watchdog.py --force-trip`，验证 `nftables` 秒断、`desktop` 与 `net` 双容器被停、`watchdog.tripped` 锁文件生效且 `claude-box` 拒绝启动，随后自动解锁并恢复。

### 3. 浏览器侧人工复核（打开隔离桌面里的 `Chromium`）

依次访问：
- `https://browserleaks.com/ip`：IPv4 必须等于 `EXPECTED_ISP_IP`，IPv6 为未检测到；
- `https://browserleaks.com/webrtc`：无真实公网 IP 与宿主机局域网 IP 泄漏；
- `https://browserleaks.com/dns`：无国内宽带 DNS 泄漏；
- `https://browserleaks.com/javascript`：核对 `TimeZone` 为美国 ISP 所在城市时区、`Languages` 为 `en-US, en`。

### 4. 主力账号上线前必过 7 项真机门禁（安装 OrbStack 后逐项勾选）

在未完成以下全部真机验证前，**不要**登录主力账号：

1. `docker compose -p claude-box --env-file ~/.config/claude-box/instances/main/runtime.env -f docker/compose.yaml -f ~/.config/claude-box/instances/main/compose.override.yaml config` 渲染无报错；
2. `claude-box-ctl build` 成功构建固定摘要的 `arm64` `net` 与 `desktop` 镜像；
3. `claude-box-ctl status` 确认 `net` 内 `nft`、`ip`、`nc`、`sing-box v1.14.13` 与 `tun0` 正常，且 `nftables` 仅放行 `<RELAY_IP>:<RELAY_PORT>`；
4. `claude-box-check` 确认无直连出口、IPv6/UDP 拒通、出口 IP 严格等于 `EXPECTED_ISP_IP`；
5. `claude-box-ctl audit` 确认 `desktop` 内 `hostname` 等于随机 `BOX_HOSTNAME`（非 12 位容器 ID）、持久化 `machine-id` 一致、时区/英文 locale/美式键盘与 ISP 匹配、零中文输入法与 `zh_*` locale；
6. 打开隔离桌面完成 `BrowserLeaks` 复核（`/ip`、`/webrtc`、`/dns`、`/javascript`），确认 Chromium 与 `Claude Desktop` 在**未开启 `--no-sandbox`** 的情况下可正常启动、登录态可持久化，且 `claude-box` 原生终端 CLI 可用；
7. 执行 `claude-box-check --real-acceptance` 验证两组故障注入（内核断流 + 看门狗熔断）均能自动断网并安全恢复。

---

## 五、非技术侧运维合规清单（降低平台风控风险的配套约束）

容器和网络只能约束**本地运行环境层**。配合以下 5 条账号与运维侧约束可进一步降低非技术因素触发风控的概率：

1. **零跨端串台红线**：
   - 该 Claude 主力号**只允许在对应实例的隔离 Docker 容器内登录和使用**；
   - **严禁**在宿主机日常 Chrome、手机 iOS/Android Claude App、或公司/家里其他设备上登录同一个账号（哪怕只是手机随手点开看一眼历史对话，也会瞬间制造双 IP / 双地区 / 手机时区冲突）。
2. **IP 纯净度与独占性**：
   - 保持该静态住宅 ISP 出口**专号专用**，不与第二个 Claude 账号共用同一个出口 IP，也不拿该住宅出口跑高并发爬虫或批量自动化脚本；
   - 若未来需要进一步消除五层代理 TCP 握手与 TLS 延迟差特征，可采购有 root 权限的独享家宽/双 ISP VPS，按 `templates/sing-box-wireguard.json.tmpl` 切换为三层 WireGuard 落地（切勿使用免费共享 Cloudflare WARP 作为 Claude 出口）。
3. **注册与支付一致性**：
   - 注册邮箱优先使用有正常使用历史的主流海外邮箱，避免一次性临时邮箱或接码平台高危号段；
   - 订阅支付方式与账单地区尽量和出口国家（美国）一致，避免频繁换卡、拒付重试或使用风控高发虚拟卡段。
4. **客户端与凭证合规**：
   - 仅使用容器内**官方原版 `claude` CLI、官方 `claude-desktop` 与认证浏览器**；
   - **严禁**把个人 Pro/Max 订阅的 OAuth Token 提取出来接到第三方反代、账号池、聚合网关或基于 Agent SDK 的非官方套壳客户端（这是目前封号率最高的雷区之一）。
5. **异常熔断与换号隔离流程**：
   - 收到看门狗熔断通知时，先检查远端中转与静态住宅 ISP 状态，确认出口 IP 恢复为 `EXPECTED_ISP_IP` 且地区正确后，再执行 `claude-box-ctl up --unlock`；
   - 若某个账号万一触发封控，**绝不要在原实例的数据卷上直接登新号**——务必用 `claude-box-ctl init <new-name>` 创建全新实例（全新随机主机名、全新 `machine-id`、全新数据卷和全新纯净住宅 IP），彻底切断关联。
