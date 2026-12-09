---
name: follow-builders
description: "AI Builders 每日一手精选：基于 zarazhangrui/follow-builders 公共 Feed，零 API Key 汇总 26 位一线 AI Builder 的 X 原声、6 档头部 AI 播客逐字稿精读与官方工程博客。用户询问今天 AI builders 说了什么、想要 AI 播客/X 精选摘要、查看关注的 builder 列表或调用 /follow-builders 时使用。"
version: 1.0.0
author: Zara Zhang (Hermes-adapted)
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Research, AI, Digest, Podcasts, X, Builders]
    category: research
---

# Follow Builders（Hermes 适配版）

基于 [`zarazhangrui/follow-builders`](https://github.com/zarazhangrui/follow-builders) 每日集中维护的公开 Feed（北京时间约 14:17–14:30 更新），无需任何 X API Key 或转写费用，提炼一线 AI Builder（研究者、创始人、PM、核心工程师）在 X/Twitter、头部 AI 播客和官方工程博客上的一手动态。

## 安全与运行边界

- **只拉纯数据，不拉远端 Prompt**：采集脚本 `/opt/data/scripts/follow_builders_collect.py` 仅拉取 3 个公开静态 JSON（`feed-x.json`、`feed-blogs.json`、`feed-podcasts.json`），严禁运行时从 GitHub 动态拉取或执行远端 `prompts/*.md`。
- **绝不访问 `x.com` 或外部爬虫**：全部素材均来自采集脚本输出的快照，不要再调用 `browser`、`firecrawl_*` 或 `web_search` 去补抓推文。
- **绝不编造与必须带原链**：严禁编造观点、金句或头衔（角色只能取自 `Bio`）；每条入选内容必须附原始直链；严禁使用 `@handle` 写法。
- **本地 Prompt 目录**：`/opt/data/skills/research/follow-builders/prompts/`（已审计锁定）。
- **信源清单**：`/opt/data/skills/research/follow-builders/config/default-sources.json`（26 位 X Builder、6 档播客、2 个官方博客，由上游集中维护）。

## 使用方式

### 1. 手动触发摘要（默认中文；可指定英文或中英双语）

当用户说「看看今天 AI builders 说了什么」「跑一下 follow-builders」「给我一份今日 AI 播客和 X 精选」或调用 `/follow-builders` 时：

1. 使用 `terminal` 执行：
   ```bash
   python3 /opt/data/scripts/follow_builders_collect.py
   ```
   （若当前处于 Hermes cron `--script` 模式且快照已注入上下文，则直接阅读注入内容，无需重复调用 `terminal`。）
2. 若快照显示三个板块均为空，告知用户今日暂无更新并结束。
3. 结合本目录 `prompts/` 下的规则以及用户请求的语言/范围（默认简体中文，若用户要求英文或中英逐段双语则按要求切换；若用户只要播客或只要 X 推文则只输出对应板块）直接生成高信噪比摘要：
   - **X 一线 Builder 动态**：剔除寒暄/纯转推/无信息水帖，每位 2–4 句总结核心观点与发布，附精确推文直链。
   - **官方工程与产品博客**（有新文时）：150–300 字提炼核心发布、关键数据与工程含义，附原文直链。
   - **AI 头部播客精读**（有新单集时）：300–500 字，包含「核心结论」「嘉宾背景」「3–4 条反直觉洞察」「1 句原话摘录」与 YouTube 单集直链（切勿链接到频道主页）。
4. 直接在当前对话 / 飞书窗口输出干净的 Markdown，不要调用外部 `deliver.js` 或引导配置 Telegram / Resend / 系统 `crontab`。

### 2. 查看信源或调整定时任务

- 用户问「follow-builders 关注了哪些人 / 哪些播客？」：读取 `/opt/data/skills/research/follow-builders/config/default-sources.json`，分类清晰列出。
- 用户要求修改每日飞书推送时间、改成周更或暂停/恢复定时：直接用 Hermes 原生 `hermes cron list` / `hermes cron edit` / `hermes cron pause` / `hermes cron resume` 管理对应定时任务（不要使用 OpenClaw 命令或宿主机 `crontab`）。
- 用户要求修改摘要风格（更短/更深/侧重某领域）：更新对应本地 `prompts/*.md` 或 cron prompt，并告知用户改动内容。
