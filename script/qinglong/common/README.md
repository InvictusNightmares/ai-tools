# 青龙共用辅助脚本

本目录保存青龙面板根目录（`/ql/data/scripts/`）使用的共用脚本与蔚来签到包装器，供 `sf_checkin.js`、`bing_rewards_notify.js` 等任务直接通过相对路径 `require('./feishu_private_notify')` / `require('./daily_checkin_common')` 引用：

| 文件 | 作用 | 部署路径 |
| --- | --- | --- |
| `feishu_private_notify.js` | 飞书应用私聊推送（基于 `QL_FEISHU_APP_ID` / `QL_FEISHU_APP_SECRET` / `QL_FEISHU_OPEN_ID`），内置瞬态网络/DNS 与 429/5xx 错误 2 次退避重试（同消息 `uuid` 幂等） | `/ql/data/scripts/feishu_private_notify.js` |
| `daily_checkin_common.js` | 每日签到通用随机等待、脱敏与飞书结果推送封装，`postJson` 支持瞬态网络/DNS 错误 2 次退避重试 | `/ql/data/scripts/daily_checkin_common.js` |
| `weilai_checkin.js` | 蔚来签到包装器（08:30–08:45 随机启动、凭据隔离与飞书通知，调用订阅仓库 `smallfawn_QLScriptPublic_main/daily/weilai.js`），遇 `EAI_AGAIN`/`ETIMEDOUT`/`ECONNRESET`/`ECONNREFUSED` 或超时自动退避重试最多 2 次 | `/ql/data/scripts/weilai_checkin.js` |
| `common_retry.test.js` | 仅仓库离线回归，覆盖三个脚本的瞬态重试、非瞬态不重试、飞书 `uuid` 幂等与脱敏 | 不部署至服务器 |

测试飞书私聊连通性与离线回归：

```bash
# 离线单测（仓库目录）
node --test script/qinglong/common/common_retry.test.js

# 容器内飞书私聊连通性测试
node /ql/data/scripts/feishu_private_notify.js --test
```

## 青龙 2.24.0 定时任务代理配置

青龙 2.24.0 由 PM2 调起定时任务时会清空 `HTTP_PROXY`/`HTTPS_PROXY`，请在 `/ql/data/config/config.sh`（不要写 `extra.sh`，也不要只配置 `ProxyUrl`）显式导出代理与容器内网直连列表：

```bash
export HTTP_PROXY="http://172.18.0.1:7898"
export HTTPS_PROXY="http://172.18.0.1:7898"
export http_proxy="http://172.18.0.1:7898"
export https_proxy="http://172.18.0.1:7898"
export NO_PROXY="localhost,127.0.0.1,::1,172.18.0.0/16,172.19.0.0/16,.ts.net,perkradar,agentbox-headless-chrome,headless-chrome"
export no_proxy="$NO_PROXY"
```
