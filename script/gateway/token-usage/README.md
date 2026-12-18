# Token 用量日报

本目录保留 [daily/](daily/) 日报工具，统一统计美西、东京的人员及业务组用量。

| 文件 | 用途 |
| --- | --- |
| [email_daily_report.py](daily/email_daily_report.py) | 定时任务入口，生成日报图片并发送邮件 |
| [sub2api_daily_person_token_usage.py](daily/sub2api_daily_person_token_usage.py) | 查询两端数据、汇总人员和业务组用量；独立运行时可生成 Excel 并上传腾讯文档 |
| [person_name_aliases.csv](daily/person_name_aliases.csv) | 可选邮箱前缀到中文姓名的显示对照表（未登记新人自动兜底，不阻塞日报） |
| [person_group_mapping.csv](daily/person_group_mapping.csv) | 历史单库时期的 Key 映射档案（多库架构下已不再强制依赖） |
| [build_sub2api_daily_person_token_usage.mjs](daily/build_sub2api_daily_person_token_usage.mjs) | 手动 Excel 流程的构建器，邮件定时任务不调用 |
| [ai-gateway-token-usage.cron.example](daily/ai-gateway-token-usage.cron.example) | GPU 服务器的 cron 配置示例 |
| [.env.email.example](daily/.env.email.example) | 邮件配置模板 |

## 定时任务

定时任务部署在 GPU 服务器 `qiyuan-gpu`，每天北京时间 **09:00** 统计前一天数据。美西、东京作为数据源，通过 SSH 查询；两端没有这套日报 cron。

- cron 配置：`/etc/cron.d/ai-gateway-token-usage`
- 程序目录：`/data/ai-gateway-token-usage/`，对应本地 `daily/` 中的邮件脚本、统计脚本和人员映射。
- 入口：`/data/ai-gateway-token-usage/email_daily_report.py`
- 邮件配置：`/data/ai-gateway-token-usage/.env.email`
- 运行日志：`/data/ai-gateway-token-usage/email-daily.log`

邮件脚本调用同目录统计模块和人员映射，生成 PNG 日报后通过 SMTP 发送。该流程使用 Python、Pillow、中文字体以及两端 SSH 访问配置。

## 当前统计口径（2026-12-18 多组独立库迁移后）

- **多组独立数据源**：美西通过单条 SSH 连接查询 `team-gw-postgres` 中的 `sub2api_wcan`（`研发-wcan`）、`sub2api_dpad`（`研发-dpad`）、`sub2api_ecube`（`研发-ecube`）；东京通过单条 SSH 连接查询 `team-gw-postgres` 中的 `sub2api_bd`（`架构与大数据`）、`sub2api_iot`（`嵌入式`）、`sub2api_pm`（`产品`）、`sub2api_ops`（`端边与运营`）、`sub2api_qa`（`测试`）。两端内部中转用的 `sub2api_cn_model_pool` **不重复纳入汇总**，避免 DeepSeek 调用在业务库和国模池两边重复记账。
- **自动按组归属**：8 个独立业务库天然对应 8 个业务组，不再依赖手动维护 `person_group_mapping.csv`。各组新增人员、新建/删除/改名 Key 均自动归入本组统计。
- **人员识别与名称美化**：各组默认按 `usage_logs.user_id` 合并同一账号的多把 Key（兼容组内 `admin` 与 `user`）；对已知代建多名同事 Key 的管理员账号（美西 `ecube/guhouquan`、东京 `bd/liangbo01` 与 `iot/liuxiaolong`）按 `api_keys.name` 拆分至真实使用人，并在同组内自动与该同事的个人账号合并；对空用户名或纯拼音账号，通过可选的 `person_name_aliases.csv`（邮箱前缀 → 中文名）美化显示，未登记新人自动兜底使用原始用户名或邮箱前缀，绝不报错中断邮件。
- **张成继续不纳入统计**：按姓名 `张成` 及邮箱前缀 `zhangcheng` 排除；`研发Claude` 排除规则继续保留。三张邮件图片按节点+模型汇总、8 个业务组和人员排行输出。
- **模型汇总与严格失败兜底**：邮件总量表在东京、美西各自总量下面列出 **GPT 系列**（含 GPT、Codex、Claude）和 **DeepSeek** 的请求数、各类 Token 与实际费用；其他或缺失模型归入“其他”，仅有数据时显示。分类合计必须与节点总量一致，且每台机所有配置的小组库均须返回完整起止标记与完整 CSV 表头/行，任一库异常或截断均立即中止，不生成或发送误报邮件。

修改统计代码时需同时同步 GPU 上的两个 Python 脚本，并在 cron 使用的同一把锁下替换，保留原文件以便恢复。部署前后对固定历史日期只读对账；使用 `--dry-run` 生成三张图片并检查姓名、分组、排除项和合计，不连接 SMTP。定时任务、邮件凭据和人员 CSV 无须随本次美西迁移调整；东京新增人员仍需补齐本地与 GPU 的人员 CSV 映射。

2026-10-10 09:36 已完成这次适配并从正式入口通过 dry-run：10 月 9 日美西为 67 条 Key／日期汇总、21,709 次请求、3,757,534,048 Token，东京为 55 条汇总且与旧脚本结果一致；张成已排除，未映射与姓名差异均为 0。17 项回归检查及 PostgreSQL 只读归属测试通过。当天 09:00 旧版邮件误报美西为零，本次未补发邮件。部署证据在 GPU `/data/ai-gateway-token-usage/personal-account-migration-20261010.json`，正式任务仍为每天北京时间 09:00。

本次暂存目录和临时脚本回退副本已在验收后清理。三张正式入口验证图片保留在 GPU `/data/ai-gateway-token-usage/email-runs/validation-personal-20261010/`，与已验收暂存版的图片摘要逐一一致；验证材料不包含 API Key 或 SMTP 密码。

2026-10-10 09:46 已补齐东京 4000 的任宇帆（Key 148）、王晨（Key 149），日报业务组均为 **测试**。本地与 GPU 映射一致，共 218 条；正式邮件入口 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时两人当天尚无用量，产生调用后纳入对应日期的日报。

2026-10-14 已补齐东京华婷（Key 151）、李永琪（Key 152）的 **测试** 分类，以及罗明（Key 150）的 **架构** 分类。本地与 GPU 映射一致，共 221 条；正式邮件入口对 10 月 13～14 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。华婷、李永琪核对时尚无调用记录，产生用量后自动归入测试。验证摘要见 GPU `/data/ai-gateway-token-usage/tokyo-members-and-wangqian-20261014.json`。

2026-10-22 已补齐东京 4000 沈洪宇（Key 153）的 **大数据** 分类。线上已有 Key 为 active，资源组为 `codex-D`（group ID 200）。本地与 GPU 映射一致，共 222 条；正式日报入口对 10 月 22 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时沈洪宇当天尚无计入日报的用量，产生用量后自动归入大数据。验证摘要见 GPU `/data/ai-gateway-token-usage/ops/add-tokyo153-20261022-091407/verification.json`。

2026-10-30 已补齐东京 4000 高倩倩（Key 154）的 **测试** 分类。线上已有 Key 为 active，资源组为 `codex-A`（group ID 11）。本地与 GPU 映射一致，共 223 条；正式日报入口对 10 月 30 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时高倩倩当天尚无计入日报的用量，产生用量后自动归入测试。

2026-10-30 已补齐东京 4000 尹协邦（Key 155）的 **产品** 分类。线上已有 Key 为 active，资源组为 `codex-C-3`（group ID 594）。本地与 GPU 映射一致，共 224 条；正式日报入口对 10 月 30 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时尹协邦当天尚无计入日报的用量，产生用量后自动归入产品。

2026-11-02 已验证美西新增普通用户 ID 80 的日报归属。正式脚本通过 `usage_logs.user_id` 关联个人账号，后续所有 Key 的用量自动按本人汇总，业务组为 **研发**；无需新增 CSV 映射。11 月 2 日正式日报入口 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时该用户尚无调用记录，产生用量后会出现在对应日期的日报。验证摘要见 GPU `/data/ai-gateway-token-usage/ops/add-west-user80-20261102/verification.json`。

2026-11-10 已补齐东京 4000 方建军（Key 158）的 **测试** 分类。线上已有 Key 为 active，资源组为 `codex-A`（group ID 11）。本地与 GPU 映射一致，共 227 条；正式日报入口对 11 月 10 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时方建军当天已有 4 次 `codex-auto-review` 调用，已纳入测试组统计。

2026-11-10 已补齐东京 4000 罗来成（Key 159）的 **嵌入式** 分类。线上已有 Key 为 active，资源组为 `codex-A`（group ID 11）。本地与 GPU 映射一致，共 228 条；正式日报入口对 11 月 10 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时罗来成当天尚无计入日报的用量，产生用量后自动归入嵌入式。

2026-11-11 已补齐东京 4000 王亚新（Key 160）的 **产品** 分类；线上已有 Key 为 active，资源组为 `codex-B`。同时确认美西 4001 周曙天（用户 ID 81）通过 `usage_logs.user_id` 按个人账号自动归入 **研发**，后续所有个人 Key 的用量合并到本人，无需新增 CSV 映射。本地与 GPU 映射一致，共 229 条；正式日报入口对 11 月 11 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时两人当天尚无调用记录，产生用量后纳入对应日期日报。验证摘要见 GPU `/data/ai-gateway-token-usage/ops/add-west81-tokyo160-20261111/verification.json`。

2026-11-25 已补齐东京 4000 孙莹莹（Key 161）的 **产品** 分类；线上已有 Key 为 active，资源组为 `codex-A`。本地与 GPU 映射一致，共 230 条；正式日报入口对 11 月 25 日的 dry-run 通过，未映射与姓名差异均为 0，三张图片校验通过，未发送验证邮件。核对时孙莹莹当天尚无调用记录，产生用量后纳入产品组统计。验证摘要见 GPU `/data/ai-gateway-token-usage/ops/add-tokyo161-20261125/verification.json`。

回归检查（运行环境需安装 Pillow）：

```sh
python3 -B -m unittest discover -s script/gateway/token-usage/daily -p 'test_*.py' -v
```

## 使用

从仓库根目录运行：

```sh
python3 script/gateway/token-usage/daily/email_daily_report.py --help
python3 script/gateway/token-usage/daily/sub2api_daily_person_token_usage.py --help
```

日期按默认 `Asia/Shanghai` 时区计算，起止日期均包含；可通过 `--timezone` 调整。不传日期时默认统计昨天。

独立运行统计脚本的 Excel 流程另需 Node.js 和 `@oai/artifact-tool`；可使用 `SUB2API_NODE`、`SUB2API_NODE_MODULES` 指定运行时路径。Excel 默认输出到 `daily/outputs/`，腾讯文档上传参数见脚本帮助。

私有配置 `daily/.env.tencent-docs`、`daily/.env.email` 及邮件运行目录 `daily/email-runs/` 由仓库 `.gitignore` 排除。邮件配置文件需设为仅所有者可读写（`600`）。
