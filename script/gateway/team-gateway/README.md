# 多组 Sub2API 网关统一管理工具包（`team-gateway`）

面向管理员统一维护的轻量多组 Sub2API 运维工具（纯 Python 3.6+ 标准库，零第三方依赖），首个试点用于 **`wcan` 组**，后续 `dpad`、`ecube`、`测试` 等组均可直接复用。

## 架构总览

- **客户端 → GPU 转发机**：沿用现有共享 DACS 放行端口（如 `4001`）走 HTTP，按路径前缀隔离各组 API（`/<team>/v1`），**macOS / Windows / DACS 沙箱零证书导入坑、零新增 DACS 端口**；通过可选 `--legacy-upstream` 在过渡期无缝兜底现有老 `4001` 用户。
- **组长管理后台**：在 GPU 内网按组起独立端口（如 `wcan:4011`、`dpad:4012`）以根路径 `/` 提供完整的 Sub2API 网页后台；共享 API 端口上强制屏蔽 `/<team>/admin` 与 `/<team>/api/v1/admin`（返回 `403`）。
- **GPU 转发机 → 海外机（美西 / 东京）**：全程 **HTTPS 双向 mTLS + 固定 SNI（`<team>-gateway.internal`）+ 客户端证书 CN 强绑定（`CN=<team>-front-proxy`）**。整台海外机所有组共用 **1 个海外 HTTPS 端口（默认 `8443`）**，退场旧 `4001` 后可复用原有 1 个 GA 端口，**无需按组申请 GA 端口**。
- **海外机多组隔离**：共享 1 套 `PostgreSQL 18` + `Redis 7` + `Nginx`，每组拥有独立 `sub2api-<team>` App 容器（默认 `ghcr.io/wei-shaw/sub2api:0.2.27`，`RUN_MODE=standard`，`mem_limit: 320m`）、独立 PG 数据库/用户（收回 `PUBLIC` 跨库权限）与独立 Redis DB（`0..15`）。单台 2C4G 退场旧 `4001` 后可稳跑 **6–8 个组**（过渡期并存可先跑 2–3 组）。

## 一、海外机（美西 / 东京）运维流程

### 1. 首次初始化共享底座（只做一次，完全不碰现网 `8080` / `sub2api-next`）

```sh
python3 script/gateway/team-gateway/origin_host.py init-host \
  --public-host <海外公网IP> \
  --https-port 8443
```

### 2. 新增一个业务组（以 `wcan` 为例，随机生成 24 位管理员密码）

```sh
python3 script/gateway/team-gateway/origin_host.py add-team \
  --team wcan \
  --admin-email <组长邮箱>
```

执行完成后会输出两份 `0600` 文件：
- `/opt/team-sub2api/handoffs/wcan-front-handoff.tar.gz`：仅含 `ca.crt` + `wcan` 专属 `client.crt/key` + `handoff.json`（**不含 `ca.key`**），拷贝到国内 GPU 机；
- `/opt/team-sub2api/teams/wcan/credentials.local.txt`：含随机管理员初始密码，交付给 `wcan` 组长登录后修改。

### 3. 海外端安全与健康自检

```sh
python3 script/gateway/team-gateway/origin_host.py doctor --team wcan
```

自动校验：明文 HTTP 被拒、无证 HTTPS 被拒、未知 SNI 被拒、持 `wcan` mTLS 证书调 `/health` 返回 `200`（存在 ≥2 组时额外校验跨组证书返回 `403`）。

## 二、国内 GPU 转发机运维流程

### 1. 首次初始化共享 API 入口（复用 `4001` 且兜底现网老用户）

如果要在现有 `4001` 上无缝挂载 `/wcan/`，可先将旧 `us-sub2api-proxy` 容器映射端口改到本机 `127.0.0.1:14001`（或先在临时端口如 `4010` 灰度验证），再执行：

```sh
python3 script/gateway/team-gateway/front_proxy.py init-front \
  --external-host <内网GPU_IP> \
  --dacs-host <DACS放行公网IP> \
  --api-port 4001 \
  --allow-reserved \
  --admin-listen-host <内网GPU_IP> \
  --legacy-upstream http://host.docker.internal:14001
```

*(若不想改动旧 `us-sub2api-proxy` 端口，也可以直接先用 `--api-port 4010` 测试，或者直接将生成的 `api/routes.d/team-wcan.inc` 纳入既有 Nginx。)*

### 2. 挂载 `wcan` 交接包并端到端验收

```sh
python3 script/gateway/team-gateway/front_proxy.py attach \
  --handoff /tmp/wcan-front-handoff.tar.gz \
  --admin-port 4011

python3 script/gateway/team-gateway/front_proxy.py verify --team wcan
```

`verify` 会自动校验 `/wcan/health`（200）、`/wcan/v1/responses` 无 Key（401）、`/wcan/admin` 屏蔽（403）、`:4011` 后台（200），并直接打印发给组长和 Win/Mac 组员的接入信息。

### 3. 旧 `4001` 退场后一键切回原有 GA 通道（0 新增 GA 端口）

1. 将阿里云 GA 监听回源端口从旧 `8080` 改为 `8443`；
2. 在 GPU 上一条命令批量切换全部小组上游并关闭老 `4001` 兜底：

```sh
python3 script/gateway/team-gateway/front_proxy.py update-upstream --all --upstream <GA_IP>:<GA_PORT>
python3 script/gateway/team-gateway/front_proxy.py set-legacy-upstream --clear
```

## 三、常用运维命令速查

```sh
# 查看全组列表
python3 origin_host.py list
python3 front_proxy.py list

# 备份 / 升级 Sub2API / 清理 30 天前日志（防 40G 小盘爆满）
python3 origin_host.py backup --all
python3 origin_host.py upgrade --all --image ghcr.io/wei-shaw/sub2api:<新版本>
python3 origin_host.py cleanup-logs --all --keep-days 30 --dry-run
python3 origin_host.py cleanup-logs --all --keep-days 30

# mTLS 证书轮换（默认有效期 730 天）
python3 origin_host.py rotate-certs --team wcan
python3 front_proxy.py rotate-certs --team wcan --handoff /tmp/wcan-front-handoff.tar.gz

# 下线单个小组（不影响其他组）
python3 front_proxy.py detach --team wcan
python3 origin_host.py remove-team --team wcan [--drop-db]
```

## 四、交付给业务组的配套文档

- 组长纯网页后台操作手册：[docs/team-leader-guide.md](docs/team-leader-guide.md)
- 组员 Win / Mac 双端接入手册：[docs/member-client-guide.md](docs/member-client-guide.md)

## 五、本地自动化测试

```sh
python3 -B -m unittest discover -s script/gateway/team-gateway/tests -p 'test_*.py' -v
```
