# 小组 AI 网关组员接入手册（macOS / Windows · DACS 内外通用）

本手册适用于已开通专属小组网关（以 `<TEAM>` 如 `wcan` 为例）的成员，**完整支持 macOS 与 Windows（PowerShell / CMD）**，无需安装任何私有证书，也不需要修改仓库现有安装脚本。

> **先确认你需不需要接入网关**：
> - 如果你**只在 DACS 外（个人域 / 外网办公机）**使用自己买的 GPT / Claude / Gemini 个人订阅，直接安装官方客户端或打开官网即可，**无需配置网关**。
> - 如果你**需要在 DACS 安全空间内**使用 AI，或需要使用组内共享池，请向本组组长领取你的个人 `API Key`，并确认本组的两个地址：
>   - DACS 外地址：`http://<内网GPU_IP>:<共享端口>/<TEAM>/v1`（例如 `http://<内网GPU_IP>:4001/wcan/v1`）
>   - DACS 内地址：`http://<DACS放行IP>:<共享端口>/<TEAM>/v1`（例如 `http://<DACS放行IP>:4001/wcan/v1`）

---

## 一、Codex / OpenCode 一键安装与切换（复用现网 `install.*`）

将命令中的 `<内网GPU_IP>`、`<DACS放行IP>`、`<共享端口>`（通常为 `4001`）、`<TEAM>`（如 `wcan`）和 `<你的API_Key>` 替换为组长发给你的真实值。

### 1. macOS（终端执行）

```sh
curl -fsSL https://raw.giteeusercontent.com/InvictusNightmares/ai-tools/raw/main/script/code-agent/install.sh | sh -s -- \
  --agents codex,opencode \
  --external-url http://<内网GPU_IP>:4001/wcan/v1 \
  --dacs-url http://<DACS放行IP>:4001/wcan/v1 \
  --api-key <你的API_Key> \
  --yes
```

- **DACS 外启动**：直接运行 `codex` 或 `opencode`
- **DACS 内启动**：运行 `codex-dacs` 或 `opencode-dacs`（自动使用 DACS 可写临时目录与 DACS 内地址）

### 2. Windows PowerShell（推荐）

```powershell
& ([scriptblock]::Create((irm https://raw.giteeusercontent.com/InvictusNightmares/ai-tools/raw/main/script/code-agent/install.ps1))) `
  --agents codex,opencode `
  --external-url http://<内网GPU_IP>:4001/wcan/v1 `
  --dacs-url http://<DACS放行IP>:4001/wcan/v1 `
  --api-key <你的API_Key> `
  --yes
```

### 3. Windows CMD（命令提示符）

```cmd
curl -fsSL https://raw.giteeusercontent.com/InvictusNightmares/ai-tools/raw/main/script/code-agent/install.cmd -o "%TEMP%\ai-install.cmd" && "%TEMP%\ai-install.cmd" --agents codex,opencode --external-url http://<内网GPU_IP>:4001/wcan/v1 --dacs-url http://<DACS放行IP>:4001/wcan/v1 --api-key <你的API_Key> --yes
```

- **Windows 下安装完毕后**：重新打开终端；DACS 外运行 `codex` / `opencode`，DACS 内运行 `codex-dacs` / `opencode-dacs`。
- 如仅切换网关地址且本机已装好 CLI，可追加 `--mode config-only --force` 跳过重新下载安装。

---

## 二、Claude Code 接入（如本组已配 Claude / DeepSeek 上游）

注意：**Claude Code 的 `ANTHROPIC_BASE_URL` 不带末尾 `/v1`**（即填 `http://<IP>:4001/wcan`），模型名请按本组实际开通的 Claude 模型填写（不要沿用旧默认 `gpt-5.5`）。

### 1. macOS（`~/.claude/settings.json` 或临时环境变量）

```sh
# 写入 ~/.claude/settings.json（DACS 外用内网 GPU IP，DACS 内改用 DACS 放行 IP）
mkdir -p ~/.claude
cat > ~/.claude/settings.json <<'EOF'
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://<内网GPU_IP>:4001/wcan",
    "ANTHROPIC_AUTH_TOKEN": "<你的API_Key>",
    "ANTHROPIC_MODEL": "claude-sonnet-4-5"
  }
}
EOF
```

在 DACS 内临时切换运行：
```sh
ANTHROPIC_BASE_URL="http://<DACS放行IP>:4001/wcan" ANTHROPIC_AUTH_TOKEN="<你的API_Key>" claude
```

### 2. Windows PowerShell

```powershell
# 临时在当前窗口运行（DACS 内填 DACS 放行 IP，DACS 外填内网 GPU IP）
$env:ANTHROPIC_BASE_URL = "http://<DACS放行IP>:4001/wcan"
$env:ANTHROPIC_AUTH_TOKEN = "<你的API_Key>"
$env:ANTHROPIC_MODEL = "claude-sonnet-4-5"
claude
```

或持久化写入 `%USERPROFILE%\.claude\settings.json`（格式与上方 macOS JSON 相同）。

### 3. Windows CMD

```cmd
set "ANTHROPIC_BASE_URL=http://<DACS放行IP>:4001/wcan"
set "ANTHROPIC_AUTH_TOKEN=<你的API_Key>"
set "ANTHROPIC_MODEL=claude-sonnet-4-5"
claude
```

---

## 三、Gemini CLI 接入（如本组已配 Gemini API 上游）

### 1. macOS

```sh
export GOOGLE_GEMINI_BASE_URL="http://<DACS放行IP>:4001/wcan"
export GEMINI_API_KEY="<你的API_Key>"
gemini
```

### 2. Windows PowerShell

```powershell
$env:GOOGLE_GEMINI_BASE_URL = "http://<DACS放行IP>:4001/wcan"
$env:GEMINI_API_KEY = "<你的API_Key>"
gemini
```

### 3. Windows CMD

```cmd
set "GOOGLE_GEMINI_BASE_URL=http://<DACS放行IP>:4001/wcan"
set "GEMINI_API_KEY=<你的API_Key>"
gemini
```

---

## 四、快速连通性自检（macOS & Windows 通用）

```sh
# 1. 应返回 200（说明本机 -> GPU -> 美西本组网关链路正常）
curl -i http://<当前环境IP>:4001/wcan/health

# 2. 不带 Key 应返回 401（说明请求已穿过路径剥离到达本组 Sub2API 鉴权）
curl -i -X POST http://<当前环境IP>:4001/wcan/v1/responses -H "Content-Type: application/json" -d "{}"
```
