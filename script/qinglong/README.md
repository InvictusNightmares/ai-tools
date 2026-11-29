# 青龙脚本

青龙面板相关脚本按任务分目录维护：

| 目录 | 任务 | 说明 |
| --- | --- | --- |
| `common/` | 青龙共用辅助脚本 | 飞书私聊推送（`feishu_private_notify.js`）、每日签到通用封装（`daily_checkin_common.js`）与蔚来签到包装器（`weilai_checkin.js`） |
| `bing-rewards/` | 微软 Rewards 每日任务 | 自定义青龙 Playwright 镜像、`v5` 补丁、09:15–12:15 随机启动、慢速防风控配置、验证码桥接与飞书汇总 |
| `glados-checkin/` | GLaDOS 每日签到 | 纯 API + 远程 Browserless，自动处理 Turnstile |
| `perkradar/` | PerkRadar 采集与飞书推送 | 常驻采集器 + 青龙定时推送 |
| `cmcc-checkin/` | 中国移动江苏 act2510 签到 | 自动续期：autoLogin → QWHD → 039014 → 江苏 Cookie |
| `sf-checkin/` | 顺丰 App 签到 | App 自动取票 + 会员签到 |

各目录的 README 说明部署、配置、运行模式和验收方式。真实 Cookie、令牌、Open ID、私有配置文件只放青龙环境变量或 `0600` 私有文件，不入库。

通用约定：

- 定时任务命令使用 `task <相对路径>`，例如 `task glados-checkin/glados_checkin.py`。
- 通知复用青龙现有飞书私聊变量 `QL_FEISHU_APP_ID`、`QL_FEISHU_APP_SECRET`、`QL_FEISHU_OPEN_ID`。
- 脚本内的相对私有配置路径以**部署后的脚本目录**为准，不以仓库目录为准。
- **青龙 2.24.0 定时任务代理**：PM2 调起 `task` 时会清空容器环境的 `HTTP_PROXY`/`HTTPS_PROXY`，需在 `/ql/data/config/config.sh` 显式 `export HTTP_PROXY/HTTPS_PROXY/http_proxy/https_proxy="http://172.18.0.1:7898"` 及完整 `NO_PROXY`/`no_proxy`（含 `172.18.0.0/16,172.19.0.0/16,.ts.net,perkradar,agentbox-headless-chrome,headless-chrome`），模板见 [common/README.md](./common/README.md)。
