# agent-offload

[![Test](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml/badge.svg)](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(Python%20stdlib)-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)
[![Release](https://img.shields.io/badge/release-v3.2.1-blue)](https://github.com/JazzuLu/agent-offload/releases)
[![文档门户](https://img.shields.io/badge/%E6%96%87%E6%A1%A3-EN%20%7C%20%E4%B8%AD%E6%96%87-10b981)](https://agentoffload.dev/zh/)
[![插件市场](https://img.shields.io/badge/%E6%8F%92%E4%BB%B6%E5%B8%82%E5%9C%BA-33%20%E4%B8%AA%E5%B7%B2%E6%B3%A8%E5%86%8C-6366f1)](https://agentoffload.dev/zh/plugins/)

[English](README.md) | **简体中文** | [双语文档门户](https://agentoffload.dev/zh/) | [插件市场](https://agentoffload.dev/zh/plugins/)

> **任意大脑 × 任意手脚（Any Brain × Any Worker）：旗舰大脑锁死单一模型不断 KV Cache；把大文件扫描、对抗审查、限定范围编辑与 Personal Agent 深度调研交给便宜本地 CLI、插件或局域网对等节点，并用代码级护栏兜底。**

`agent-offload` 是一个 **100% Python 3.10+ 标准库零依赖**的大脑-手脚（Brain-Hands）微内核、CLI 与可选 3 工具 MCP Server，适配 **Antigravity**、**Claude Code**、**Codex CLI**、**Cursor** 及任意 MCP/CLI 宿主。当前版本 **v3.2.1**。

- **微内核插件系统与双端插件市场：** 4 类正交扩展点（`connector`、`role`、`host`、`pack`），内置标准类型化注册表共 **33 个插件**（23 个可开关 `builtin/*` + 10 个官方 `official/*`，独立维护于 [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins)）；支持 Tier-1 声明式专家角色与多角色审查委员会（`--roles`）、Tier-2 进程外 `stdio-rpc`（`env={}` 空环境隔离 + 执前 `tree_sha256` 校验）、官方 Personal Agent 额度接入（`grok-bot`、`gemini-app`、`muse`、`websearch`、`magpie-bridge`）、`needs_input` 人工审批续跑（`resume`）及全套开发套件（`scaffold` / `validate --conformance` / `doctor`）。
- **三平面执行 — 本地 CLI/ACP + 宿主原生子代理 + 远程对等节点：** 既可派发本机 CLI（`pi`、`codex`、`claude`、`opencode`、`kimi`、`gemini`、`grok`、`<1s` 纯 HTTP `api`、标准库 `acp`、`custom`），也可通过 `init-host` 一键编译宿主原生便宜子代理（`ao-research`、`ao-review-diff`、可选 `ao-plan` 与 Layer-2/3 限域写保护的 `ao-exec --include-exec`），还支持 **双向远程 CLI 对等卸载**（`offload.py serve` + `backend=remote` / `peer:<id>`），跨机器共享空闲额度而不导出任何凭据。
- **4 通道 SLO、上游异常归因与冲突安全自优化（`optimize`）：** 14 天半衰期衰减 Beta 后验评分、Fail-Closed 虚拟 `route_groups` 与运行时 `[FLAGSHIP_LEAK_DETECTED]` 拦截、冷路径 5 类上游异常归因（`routing_attribution.py`）防抖动门禁，以及 `offload.py optimize`（`notify` / `auto` / `off`）三路冲突安全回滚与 14 天人工抑制墓碑。
- **本地 / 远程双模 Web 控制平面（`offload.py ui`）：** 零依赖默认本机回环 `http://127.0.0.1:8765`（内置单实例自启守护），支持显式开启 `--lan` / `--tls-cert` / `--public-url` 远程/手机访问与动态 L1/R0 权限门禁（远程写操作强制 `403 remote_privilege_locked`）；集成 Simple/Expert 模型路由、只读 Playground A/B、Council 可视化 Diff、4 宿主状态与 `init-host` 命令生成器、实时 Doctor、`Cmd+K` 命令面板与可分享脱敏 ROI SVG 卡片。
- **4 宿主统一 `PreToolUse` 护栏与无感后台升级：** 统一适配 Antigravity、Claude Code、Cursor、Codex（`scripts/pre_tool_guard.py` `<20ms` 热路径、独立 `offload.py policy`、Windows 原生 `scripts/install.ps1`、`--hook-profile subagent-only`），并支持可选核心+插件无感后台升级（`offload.py update --mode auto|notify|off`）与私有 XDG 状态目录（`~/.local/state/agent-offload/`，`0700`/`0600`）。

比起在会话中途切模型——包括干完活切便宜模型收尾，或在同一旗舰模型内切换推理 `effort` 档位（同样会击穿前缀 KV Cache）——或者为了 30–90 秒的查代码/审 diff 启动笨重的 `git worktree` 编排工厂，`agent-offload` 用轻量隔离进程与代码级护栏承接所有高噪音工作，让旗舰大脑始终专注且保持热缓存。

---

## 60 秒快速安装（给 AI · 给人）

### 方式 A — 🤖 直接交给你的 AI 自动安装（推荐）

把下面这一段提示词直接复制发给 **Antigravity、Claude Code、Codex 或 Cursor**：

```text
请严格按照 https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md 安装并配置 agent-offload：只需向我确认一次便宜 worker/fast 模型绑定和宿主 MCP/Hook 接入方案，完成后运行 `offload.py doctor` 自检并汇总结果。
```

> 完整机器可读安装手册（含安全红线、旗舰防误烧、改前备份）：**[AGENT-INSTALL-PROMPT.md](AGENT-INSTALL-PROMPT.md)**。

### 方式 B — 👤 手动安装（Skill 目录、一行脚本或 3 步命令）

**通过 [skills.sh](https://skills.sh/jazzulu/agent-offload/agent-offload) 安装 CLI-First Skill**（0 MCP schema 税；为 Claude Code、Cursor、Codex、Antigravity 等宿主安装 `skills/agent-offload/SKILL.md`，配合下方零依赖安装脚本获取 `<ao>/scripts/offload.py` 本地运行时）：

```bash
npx skills add JazzuLu/agent-offload
```

**Claude Code 插件市场一键安装**（含 Skill + 平衡态 `PreToolUse`/`SubagentStart`/`SubagentStop` Hook + 3 工具 MCP Server）：

```text
/plugin marketplace add JazzuLu/agent-offload
/plugin install agent-offload@jazzulu-agent-offload
```

**官方 MCP Registry**（含 GitHub Releases SHA-256 校验的 3 工具 stdio `.mcpb` 包）：在 [`registry.modelcontextprotocol.io`](https://registry.modelcontextprotocol.io/v0/servers?search=agent-offload) 搜索 `io.github.JazzuLu/agent-offload`，或从 [GitHub Releases](https://github.com/JazzuLu/agent-offload/releases) 下载 `agent-offload-vX.Y.Z.mcpb`。

**一行零依赖安装脚本**（默认 **CLI-First** 模式；桌面端或严格 Bash 宿主可追加 `--mode mcp` / `-Mode mcp` 启用可选 3 工具 MCP）：

```bash
# macOS / Linux / WSL — CLI-First（默认 · 0 MCP schema token）：
curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --lang zh

# macOS / Linux / WSL — 可选 MCP 模式：
curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --mode mcp --lang zh
```

```powershell
# 原生 Windows（PowerShell 5.1+ / 7+）— CLI-First：
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1))) -Lang zh

# 原生 Windows — 可选 MCP 模式：
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1))) -Mode mcp -Lang zh
```

或直接执行 **3 步命令**：

```bash
git clone https://github.com/JazzuLu/agent-offload.git ~/.local/share/agent-offload
python3 ~/.local/share/agent-offload/scripts/offload.py setup -i --write --smoke --lang zh
python3 ~/.local/share/agent-offload/scripts/offload.py show --lang zh
```

> **上下文税透明账单：**
> - **CLI-First（`Skill + offload.py show`，默认）：** 常驻 **< 800 tokens**（`rules/AGENTS.md <= 2,200 字符` / ~550 tok，0 MCP schema）。`skills/agent-offload/SKILL.md` 仅按需加载。在宿主 Shell 白名单放行 `python3 ~/.local/share/agent-offload/scripts/offload.py *` 即可免弹窗，长任务走 `start`/`status`/`result`。
> - **可选 MCP 模式（`--mode mcp`）：** 极简 **3 工具**并发 stdio MCP（`offload`、`offload_batch`、`offload_job`，schema `<= 3,600 字符`，较 v1.5 缩小 **71.5%**），适合桌面端/严格审批宿主（常驻约 ~1,350 tokens）。

安装后运行 `python3 ~/.local/share/agent-offload/scripts/offload.py doctor --lang zh` 做环境体检，执行 `python3 ~/.local/share/agent-offload/scripts/offload.py ui` 打开控制平面。更多配置见下方 **[快速上手](#快速上手)**。

---

![agent-offload v3.2 微内核与多平面架构](docs/assets/architecture.png)

## 插件系统与插件市场

`agent-offload` 核心严格守住 **100% Python 3.10+ 标准库零依赖、厂商中立**的红线，采用**微内核 + 4 类正交扩展点**（`ao-plugin.json`）架构，标准类型化注册表已收录 **33 个插件**（23 个 `builtin/*` + 10 个 `official/*`）：

| 扩展轴 | 类型 (`kind`) | 传输层级 | 扩展能力 |
| --- | --- | --- | --- |
| **执行器连接器** | `connector` | Tier-1 声明式 **或** Tier-2 进程外 `stdio-rpc` | 编程 CLI、官方 Personal Agent（`grok-bot`、`gemini-app`、`muse`）、联网搜索、本地网关桥接 |
| **专家角色** | `role` | **100% Tier-1 声明式**（Markdown + YAML） | 增强版 `SceneSpec` 审查/规划角色，支持 `--role` 单跑或 `--roles` 多角色并行委员会 |
| **宿主桥接** | `host` | 核心维护 / Tier-1 声明式 | 主脑宿主接入（`builtin/host-antigravity`、`claude-code`、`codex`、`cursor`） |
| **场景组合包** | `pack` | **100% Tier-1 声明式** | 一键安装的工作流系列与专家委员会合集 |

### 官方插件（[`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins)）

可在 **[双语公共插件市场](https://agentoffload.dev/zh/plugins/)**（含零运维 GitHub Discussions 评分）浏览全部 33 个插件，或在本地 `offload.py ui` → **插件中心**管理启停：

| 插件 ID | 类型 | 简介 |
| --- | --- | --- |
| `official/grok-bot` | `connector` (`personal-agent`) | 通过官方 xAI Responses API（`web_search` + `x_search`）异步深度调研 X 与全网，支持 `needs_input` 续跑与来源引用 |
| `official/gemini-app` | `connector` (`personal-agent`) | 通过官方 Google Interactions API 执行 Gemini Deep Research，支持后台轮询与 `previous_interaction_id` 续跑 |
| `official/muse` | `connector` (`personal-agent`) | 通过官方 Meta Model API（`muse-spark` / `muse-wonder-1.0`）执行异步调研与代理任务，支持 `needs_input` 续跑 |
| `official/websearch` | `connector` (`gateway-bridge`) | 100% 标准库多引擎联网搜索（Tavily / Jina / Serper），显式环境变量 Key 隔离 |
| `official/magpie-bridge` | `connector` (`gateway-bridge`) | 桥接本地 Magpie CLI 工具、路由组与脱敏额度摘要，绝不读取私有鉴权文件 |
| `official/pack-free-quota-personal-agents` | `pack` (`bundle`) | 打包上述官方 Personal Agent 与桥接连接器的一键精选系列 |
| `official/role-python-core`、`role-security-yagni`、`role-dx-advocate`、`role-deep-research-desk` | `role`（4 个专家角色） | 声明式专家审查与深度综合角色，可自由编入 `--roles` 并行委员会 |

### 诚实的安全边界、`needs_input` 人工审批续跑与开发套件

- **安全模型（绝不吹嘘假沙箱）：** 所有安全裁决均留在核心微内核——旗舰保护、三层 `trust`、出站防泄密扫描（`--allow-external`）、防注入随机数 `handoff_capsule` 封装，以及 `plugins-lock.json` 执前全树 `tree_sha256` 校验。Tier-2 `stdio-rpc` 插件以**短生命周期单轮子进程**运行在空环境变量白名单（`env={}`）与独立熔断器下——不做 24/7 常驻进程、不做浏览器 Cookie 爬虫，也明确**不是** OS VM/seccomp 沙箱（信任源自代码审计 + 显式安装授权 + SHA-256 锁定 + 环境隔离）。
- **无复制粘贴的 `needs_input` 续跑：** 当 Personal Agent 遇到登录、审批或澄清检查点时，任务干净落为 `needs_input` 并签发一次性 `checkpoint_token`。人工在终端执行 `offload.py resume <job_id> --confirmed`（`approval`/`auth_login`/`captcha` 强制 TTY 门禁 `[HUMAN_APPROVAL_REQUIRED]`，MCP 仅允许 `clarification`）即可拉起关联子任务接续远端会话。
- **零门槛开发与社区注册：** 社区插件直接放在**你自己的 GitHub 仓库**（无需向 `agent-offload-plugins` 提 PR），用内置开发套件完成脚手架、离线 + 实时金丝雀防泄密一致性测试后，向主仓 `registry/plugins/community/` 提交登记即可：

```bash
# 查看、搜索、安装与体检插件
python3 scripts/offload.py plugin list
python3 scripts/offload.py plugin search grok
python3 scripts/offload.py plugin add official/grok-bot
python3 scripts/offload.py plugin doctor

# 多角色并行审查委员会（共享 max_rounds=2 硬上限）
python3 scripts/offload.py run -s review-diff --roles builtin/code-reviewer,official/role-python-core -p "审查 git diff main...HEAD"

# 开发与一致性校验（含实时 RPC 与金丝雀密钥防泄漏测试）
python3 scripts/offload.py plugin scaffold connector my-research-bot
python3 scripts/offload.py plugin validate ./my-research-bot --conformance
```

---

## 本地审计与远程双模控制平面（`offload.py ui`）

![agent-offload v3.2 本地与远程双模 Web 控制平面](docs/assets/dashboard-zh.png)

- **零依赖默认本机回环 + 可选远程双模：** 默认运行于 `http://127.0.0.1:8765`（内置单实例自启守护 `offload.py ui [start|stop|status|on|off|rotate-key]`，支持 `--host`、`--port`、`--no-open`、深浅色切换、`中文 / EN` 实时切换与左侧分组导航壳层）。显式开启 `--lan`、`--tls-cert`/`--tls-key` 或 `--public-url` + `--trust-proxy` 后，自动切换为远程鉴权模式：高熵密钥、无状态 HMAC Cookie、CSRF、`/64` 限流、递归远程路径/密钥脱敏，以及 fail-closed **Tier L1/R0 动态权限锁**（远程禁止本地写操作并返回 `403 remote_privilege_locked`）。
- **模型路由、4 通道 SLO 与冲突安全自优化：** **简明模式** 3 张场景意图卡一眼看清健康度；切到 **专家模式** 解锁 `role_pool`、`route_groups`、Scene Pins、4 通道 SLO 诊断表、5 类**上游异常归因**徽章、行内 👍/👎 实证反馈，以及 **优化历史与三路冲突解决抽屉**。
- **全能工作台工具集：** 隔离只读 **Playground A/B**、**Council 可视化 Diff** 并排对比、**4 宿主实时状态与 `init-host` 命令生成器**、**实时 Doctor 体检**、**插件中心**（含计费/信任筛选与评分）、**存储清理与脱敏配置导出/恢复**、**`Cmd+K` / `Ctrl+K`** 命令面板，以及一键生成**可分享脱敏 `1200×630` SVG ROI 卡片**。

---

## 双向远程 CLI 对等卸载（`offload.py serve` & `peer:<id>`）

在局域网或私有组网内的多台机器之间共享空闲 CLI 订阅额度或高配主机算力，**全程不导出任何 API Key 或登录态**：

- **服务端（`offload.py serve`）：** 可选 HTTP/TLS 对等服务端（`--host`、`--port 8766`、`--lan`、`--tls-cert`/`--tls-key`、`--allow-scene`、`--max-daily-runs`、`--max-rpm`），内置 SHA-256 常量时间鉴权、速率限制、`X-AO-Peer-Hop` 防环路、旗舰禁烧、环境清洗与原子 `peer_quota.json` 限额。默认仅放行 **L1 无状态只读场景**；显式加 `--allow-l2-patch` 后允许在沙箱后端上返回限域 `git diff` 补丁。
- **消费端（`backend=remote` / `peer:<id>`）：** 仅通过环境变量读取 `token_env`，支持 TLS 叶子证书 SHA-256 指纹钉扎、连接后 `getpeername()` 防 DNS 重绑定 SSRF 检查、响应密钥脱敏，无缝融入 `role_pool` / `routing_scores` 故障切备，并在 `offload.py ui` 中提供 Peer 连通性探活卡片。

---

## `agent-offload` 从哪来

项目源于两个一线观察：

1. **Token 与 KV Cache 经济学：** 用旗舰模型直接扫 10 万 token 的代码库、刷 CI 日志或跑重复改测循环极烧额度；而中途切便宜模型（哪怕是收尾小活）或切换推理 `effort` 档位，都会打断前缀 KV Cache 导致全量重算。
2. **用微内核把任何现有宿主变成 Personal Agent：** Personal Agent 用着顺手是因为主对话始终是纯粹的**大脑**，脏活累活由后台手脚吸收。与其不断安装新的独立“X-Bot”套壳 App 承受锁死风险，不如在**你已经在用的任意编程宿主**上叠加零依赖 Brain-Hands 微内核——再通过 v2+ 插件系统，把你已有的官方 Personal Agent 额度（Grok、Gemini Deep Research、Muse、Web Search）无缝并入同一主脑会话，彻底消灭跨窗口复制粘贴。

*（诚实边界：`agent-offload` 专注活跃会话内的 Brain-Hands 委派、上下文隔离、插件单轮 RPC 与确定性护栏；24/7 常驻聊天机器人、定时心跳与 IM 桥接不在本仓目标内，见 `ROADMAP.md` Anti-Roadmap。）*

---

## Any Brain × Any Worker（支持矩阵）

微内核、CLI 与 MCP Server 两端彻底解耦——跨厂商、跨宿主、跨计费池、跨官方插件与远程对等节点自由混搭，始终保持大脑单一模型与热 KV Cache。

### 支持的 Brain（宿主）

| Brain / 宿主 | MCP + CLI | `PreToolUse` 护栏 Hook 与原生子代理 | 状态 |
| --- | :---: | :---: | --- |
| **Antigravity** | ✅ | ✅ 原生支持（`hooks/antigravity.json`、`init-host antigravity`） | 已上线 |
| **Claude Code** | ✅ | ✅ 原生支持（`hooks/claude-code.json`、`init-host claude-code` + 可选 `--include-exec`） | 已上线 |
| **Codex CLI** | ✅ | ✅ 自动归一化 `apply_patch`/`Bash`/`spawn_agent`（`init-host codex` + 可选 `--include-exec`） | 已上线 |
| **Cursor** | ✅ | ✅ 原生支持（`hooks/cursor.json`、`init-host cursor`；只读子代理可用 `--hook-profile subagent-only`，`ao-exec` 需 `--hook-profile full --include-exec`） | 已上线 |
| **Windsurf / Cline / Roo Code / OpenCode / CI** | ✅ | —（CLI `--json` + 可选 3 工具 MCP） | 已上线 |

### 支持的 Worker（Backend 与插件执行面）

| Worker / 执行平面 | 状态 | 只读护栏级别 | 自动模型扫描 | 说明 |
| --- | :---: | --- | --- | --- |
| **`codex`** | ✅ 已上线 | **OS 沙箱**（`--sandbox read-only`）+ 事后 git 审计 | 手动绑定（`--bind codex=<model>`） | 最强事前 OS 隔离；不支持会话续跑 |
| **`pi`** | ✅ 已上线 | **运行时 Hook**（`pi_guard_ext.ts`）+ 事后 git 审计 | ✅ `pi --list-models` | 首推：冷启动最轻（~7k tok）+ 路径/bash/`exec` 写边界与凭据防泄密拦截 |
| **`claude`** | ✅ 已上线 | **CLI Plan 模式**（`--permission-mode plan`）+ 事后 git 审计 | 手动绑定（`--bind claude=haiku`） | 支持原生 `--resume` |
| **`api`**（直连 HTTP 便宜模型） | ✅ 已上线 | **无工具纯文本 API**（无 shell/文件工具） | 服务商模型 | 零依赖 `urllib`（`fast`/纯文本 `<1s`）；需文件工具场景自动拦截（`[API_REQUIRES_TOOLS]`） |
| **`acp`**（通用 Agent Client Protocol） | ✅ 已上线 | **Layer-2 权限拦截** + 事后审计 | 声明式 `agents.json` | 标准库 JSON-RPC stdio 适配器（`scripts/acp_client.py`）+ Fail-Closed 便宜模型门禁 |
| **`opencode`** | ✅ 已上线 | **事后审计**（`git porcelain` + SHA-256） | ✅ `opencode models` | 多服务商 JSON（~50k tok 冷启动）；退出后校验改写 |
| **`kimi` / `gemini` / `grok` CLI** | ✅ 已上线 | **事后审计**（只读省略自动写参数 + git/SHA-256） | 手动 / CLI 参数 | 无头便宜 CLI 适配（`config_error` 极速失败、`grok` 热缓存优势） |
| **`custom`**（Ollama / aider / 任意 CLI） | ✅ 已上线 | **事后审计**（取决于被包装 CLI） | 用户模板 | 通过 `OFFLOAD_CUSTOM_CMD` 接入（豁免裸默认拦截；仅限 CLI 配置） |
| **`remote`（`peer:<id>`）** | ✅ 已上线 (v3.2) | **远端 L1 / 沙箱 L2** + TLS 钉扎 & SSRF 防护 | 已配置 Peer | 派发至另一台机器的 `offload.py serve`，绝不导出凭据 |
| **`plugin:<id>`**（官方与社区插件） | ✅ 已上线 (v2.1+) | **内核出站防泄密 + `env={}` + `tree_sha256`** | `plugin list/search` | Tier-2 `stdio-rpc` 个人 Agent（`official/grok-bot`、`gemini-app`、`muse`、`websearch`、`magpie-bridge`） |

完整里程碑与非目标清单见 **[ROADMAP.md](ROADMAP.md)**（已交付 `v1.3`–`v3.2.1`）。

---

## 和谁比、什么时候选它

基于真实仓库文档与公开 Issue 的坦诚对比：

| 项目 | Brain / 宿主 | Worker / 执行端 | 机械只读护栏 | 禁裸默认旗舰 & 轮次硬上限 | 运行依赖 |
| --- | --- | --- | --- | --- | --- |
| **`agent-offload`** | **任意 MCP / CLI 宿主**（Antigravity、Claude Code、Codex、Cursor 等） | **本地 CLI、ACP、HTTP API、Tier-2 插件与远程 Peer** | **分级执行** — OS 沙箱（`codex`）、运行时 Hook（`pi`）、CLI Plan（`claude`）、Layer-2 ACP/原生 `ao-exec`、无工具 `api`，外加全后端事后 `git porcelain` + SHA-256 审计 | **是** — 拒跑未绑定裸默认 + 持久化 `rounds.json`（`max_rounds=2`）+ `config_error` 极速失败 + 上游异常防抖动 | **零依赖**（Python 3.10+ 标准库 + 可选 Node TS 扩展） |
| [`pal-mcp-server`](https://github.com/BeehiveInnovations/pal-mcp-server) *（原 `zen-mcp-server`）* | 多宿主 MCP | 模型 API（50+）+ `clink` CLI 桥接 | **无** — `clink` 默认放开写权限（[issue #389](https://github.com/BeehiveInnovations/pal-mcp-server/issues/389)） | **无** — 步数靠主脑自报，无硬轮次上限或裸默认拦截 | Python 3.10+、`uvx`、pydantic |
| [`oh-my-openagent`](https://github.com/code-yeongyu/oh-my-openagent) *（包名 `oh-my-opencode`）* | 多宿主（OpenCode、Codex 等） | 宿主托管角色与便宜模型路由 | 宿主作用域生命周期 Hook（非跨外部 CLI） | 无跨 CLI 裸默认拦截或持久化轮次计数 | Node/Bun + 内置 MCP |
| [`oh-my-claudecode`](https://github.com/Yeachan-Heo/oh-my-claudecode) | Claude Code 插件 | Claude 模型 + tmux 流水线 | 部分 — 可选 PreToolUse 限额 Hook | 无跨提示持久化 `max_rounds` | Node/npm 插件 |
| [`claude-code-router`](https://github.com/musistudio/claude-code-router) | 多客户端 API 代理 | 本地 Anthropic 协议网关 → 外部 API | 无（纯 HTTP 路由，非隔离执行器） | 按规则路由，无沙箱与轮次上限 | Node、PM2/Docker |
| [`vibe-kanban`](https://github.com/BloopAI/vibe-kanban) \* / [`claude-squad`](https://github.com/smtg-ai/claude-squad) / [`agent-deck`](https://github.com/asheshgoplani/agent-deck) | 独立 UI / tmux TUI | `git worktree` / tmux 并行 CLI（小时级任务） | Worktree 隔离（冷启动偏重） | 无裸默认禁烧或审查轮次上限 | Rust/TS（`npx`）或 Go + tmux |
| **宿主自带 Subagent** *（Claude Code `Agent`、OpenCode）* | 绑定单一宿主 | 同宿主 / 同计费池 | OpenCode 支持 `deny`；Claude Code 靠权限规则 | 不支持跨 CLI、插件生态、远程 Peer 或持久化 `max_rounds` | 随宿主内置 |

<sub>\* 注：Vibe Kanban 公司已于 2026-04-10 宣布关停，仓库目前由开源社区维护。</sub>

### 什么时候用它，什么时候换工具

- **选 `agent-offload`**：需要 **30–90 秒级、零依赖、跨 CLI / 插件 / 远程 Peer 卸载**，且看重**代码级机械护栏**（禁烧裸默认旗舰、全后端只读与 `ao-exec` 写边界审计、`max_rounds=2`、上游异常防抖动，以及官方 Personal Agent 额度复用）。
- **选 `pal-mcp-server`**：只想通过纯 API 跑多模型盲评辩论，不需要调起本地编程 CLI。
- **选 `vibe-kanban` / `claude-squad` / `agent-deck`**：需要**多小时级并行功能分支**和带独立人工评审界面的 `git worktree` 工厂。
- **直接用宿主自带 Subagent**：全流程都在**单一厂商单一计费池**内，不想做任何额外配置。
- **明确的非目标（绝不做消费级网页逆向代理）：** 本项目**拒绝**通过浏览器自动化或 Cookie 爬虫驱动消费级网页聊天（封号风险高且破坏零依赖边界），所有官方连接器仅对接官方 API、官方 CLI、ACP 或用户显式授权的本地桥接。

---

## 实战验证的多模型分工配方与 KV-Cache 注意事项

> **实测前缀 KV-Cache 避坑铁律（收尾切模型与切 `effort` 同样失效）：** 在同一主对话内切到便宜模型做收尾小活，或在**同一个**旗舰模型内中途切换推理 `effort` 档位，都会击穿前缀 KV Cache 触发昂贵重算。主脑务必锁死单一旗舰模型**与**单一推理档位，把杂活、扫描、审查与外部调研交给 `agent-offload`。

1. **配方 A — 旗舰主写 + 异构多角色审查（复杂核心功能首选）：**
   - 架构、并发/安全细节与核心代码留在旗舰大脑直接写。
   - 合入前跑 `offload.py run -s review-diff --council` 或 `--roles official/role-security-yagni,official/role-python-core`（共享 `max_rounds=2`），在 **Council 可视化 Diff** 中快速裁决共识与分歧。
2. **配方 B — 便宜先上 + 结构化升级主脑（限域重构与脏活首选）：**
   - 多文件只读调研（`research`）或明确边界的改测循环（`exec --files ... --verify-cmd ...` / 原生 `ao-exec`）先派便宜手脚，只给**目标、约束与精确文件路径**（不要写几百行伪代码）。
   - 手脚遇阻或卡顿时自动升级回主脑（`[NEEDS_BRAIN_DECISION]`、`[STALL_DETECTED: ESCALATE_TO_BRAIN]`、`[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`）。
3. **配方 C — Personal Agent 异步深度调研 → 主脑定稿（写作与专题研究）：**
   - 异步派发 `offload.py start -b plugin:official/grok-bot -s research --allow-external -p "..."`（或 `gemini-app` / `muse`）；如触发 `needs_input`，经 `offload.py resume <job_id> --confirmed` 放行后，直接将防注入 `handoff_capsule` 交给主脑成稿。

---

## 实测冷启动与自举基准

`agent-offload` 真实自举实测数据（可通过 `benchmarks/cache_bench.py` 复现）：

| 场景 | 后端 / 配置 | 实测结果 |
| --- | --- | --- |
| **原生 Harness 热缓存 A/B** | `grok`（`grok-4.7-build-fast:low`，3 轮 `research`） | **67.0% → 93.2% 总体 / 96.5% 热 KV 命中**，未命中输入 **-79.8%**，p90 延迟 **-64.5%**（`15.0s`），费用 **-40.1%**，**0%** 超时 |
| **多服务商热缓存 A/B** | `pi`（快池，`research` & 第 2 轮 `review-diff`） | **55.0% → 83.8%**（热续跑 `87.6%`，第 2 轮 `review-diff` **91%**），p50 **9.76s**，**0%** 超时 |
| 极简读文件（`plugin.json` 6 行） | `pi` vs `opencode` | **`pi`：4.4s / 6.9k tok** vs `opencode`：14.0s / 51.1k tok（**冷启动上下文税低 7.4 倍**） |
| 3 路并行调研 + 代码审计 | `offload.py batch`（`pi`，`medium`） | **1 分 42 秒**（3/3 成功，较串行提速 ~2.2×，**73% KV 命中**） |
| 对抗式自我审查（`review-diff`） | `offload.py run -s review-diff`（`pi`，`medium`） | **66.6s**，**88% KV 命中**（237.6k 缓存读），实抓 **3 个真实 Bug** |
| 未配置 CLI 极速失败 | 未 `/login` 的 `kimi` | **0.7s** `[CONFIG_ERROR]` 极速失败（不污染熔断器，自动建议 `--backend pi`） |
| 连通性冒烟测试 | `setup --write --smoke`（`pi`，`fast`） | **1.1s–2.9s** `OK` |

---

## 机械护栏与成本治理

![agent-offload v3.2 机械护栏实战效果](docs/assets/guardrails-demo.png)

1. **首次 `setup` 扫描与裸默认旗舰禁烧：** 并行扫描 CLI 与模型，自动区分便宜候选与旗舰；未绑定模型时拒跑裸默认 CLI（除非显式 `--allow-default-model`），并用词边界匹配 `forbidden_models` + 虚拟 `route_groups` 运行时 `[FLAGSHIP_LEAK_DETECTED]` 拦截。
2. **6 级只读隔离与原生 `ao-exec` 写边界保护：** 组合 OS 沙箱（`codex`）、运行时 Hook（`pi_guard_ext.ts`）、CLI Plan（`claude`）、Layer-2 ACP 与 `PreToolUse` 路径/命令门禁（`ao-exec` 强制 `Owned files:` 白名单，拦 `.git/`、符号链接、通配符与并行写重叠）、无工具 `api`，以及全后端事后 `git status --porcelain` + SHA-256 快照比对（`[READ_ONLY_VIOLATION]` / `[SCOPED_WRITE_VIOLATION]`）。
3. **插件零信任与 `needs_input` 人工审批门禁：** `plugins-lock.json` 执前校验全树 `tree_sha256`、Tier-2 `stdio-rpc` 空环境（`env={}`）拉起、出站密钥防泄漏扫描（`--allow-external`）、防注入 `handoff_capsule` 封装，以及 `approval`/`auth_login`/`captcha` 续跑强制 TTY 人工确认（`[HUMAN_APPROVAL_REQUIRED]`）。
4. **代码级 `max_rounds=2` 与运行中卡顿熔断：** 持久化 `rounds.json` 锁死审查轮次上限，换提示词也无法绕过（`[MAX_ROUNDS_EXCEEDED]`）；原地打转或连续失败触发 `[STALL_DETECTED: ESCALATE_TO_BRAIN]` 及时止损。
5. **非重试 `config_error` 极速失败与上游异常防抖动：** 鉴权/登录错误 `<1s` 快速失败且不污染 30 分钟熔断器；冷路径 5 类上游异常归因在网关抖动或同额度池限流时按住切换，避免盲目在健康模型间来回横跳。
6. **冲突安全自优化与远程权限锁定：** `offload.py optimize` 全链路走 `config.json.lock` 与追加式 `optimization_history.jsonl`，严禁无感从免费/订阅升级到按量 API，支持三路冲突安全回滚；开启 `ui --lan` / `--public-url` 后远程端所有 Tier L1 本地变更一律锁定（`403 remote_privilege_locked`）。
7. **跨 CLI 预算账本、三层场景信任与 4 宿主统一 Hook：** 原子 `budget.json` 每日/会话硬顶（`[BUDGET_EXCEEDED]`）、`trust: read | scoped-write | external`（`[TRUST_VIOLATION]`）、`trust-repo` SHA-256 项目场景零信任，以及 `<20ms` AST 守卫的 4 宿主统一 `pre_tool_guard.py`。

---

## 快速上手

### 1. 任意位置克隆，然后 `setup`

```bash
git clone https://github.com/JazzuLu/agent-offload.git
cd agent-offload

# 交互式编号向导（扫描已装 CLI、绑定便宜角色池并冒烟验证）
python3 scripts/offload.py setup -i --write --smoke --lang zh

# 无法列模型的 CLI（Claude Code / Codex）：一行绑定便宜别名
python3 scripts/offload.py setup --bind claude=haiku --write --smoke
python3 scripts/offload.py setup --bind codex=gpt-5-mini --write

# 编译宿主原生便宜子代理（追加 --include-exec 可按需开启限域写 ao-exec）
python3 scripts/offload.py init-host cursor --mode native
python3 scripts/offload.py init-host claude-code --mode hybrid --include-exec

# 一键环境自检（Python、PATH/nvm、后端、Hook、上游异常、MCP 启动）
python3 scripts/offload.py doctor --lang zh
```

`setup --interactive` 绑定的 `role_pool`（`worker`、`fast`、可选 `review_pool`）采用**仅宕机切备**策略——仅在只读场景遭遇 `429` / `5xx` / 额度耗尽 / CLI 缺失时切备选，绝不在写场景、超时或质量失败时静默升级旗舰。若本机只有 Ollama/aider，可通过 `export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"` 接入 `custom`。

![agent-offload 首次 setup 与冒烟验证](docs/assets/setup-smoke.png)

### 2. 手写配置（`~/.config/agent-offload/config.json`）

严格存放在 git 仓库外（可用 `AGENT_OFFLOAD_CONFIG` 覆盖路径）：

```json
{
  "default_backend": "pi",
  "forbidden_models": ["my-proxy/flagship-tier"],
  "backends": {
    "pi": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "google/gemini-2.5-flash"
    },
    "codex": {
      "worker_model": "gpt-5-mini",
      "fast_model": "gpt-5-mini"
    },
    "claude": {
      "worker_model": "haiku",
      "fast_model": "haiku"
    }
  }
}
```

常用环境变量覆盖：`OFFLOAD_BACKEND`、`OFFLOAD_WORKER_MODEL`、`OFFLOAD_FAST_MODEL`、`OFFLOAD_CUSTOM_CMD`、`OFFLOAD_FORBIDDEN_MODELS`、`AGENT_OFFLOAD_CONFIG`、`AGENT_OFFLOAD_STATE_ROOT`、`AGENT_OFFLOAD_LANG`、`AGENT_OFFLOAD_AUTO_UPDATE`。

### 3. 日常高频 CLI（Scene、插件、自优化、控制平面与远程 Peer）

```bash
# 快速只读调研 & 异构双模型对抗审查（自动执行 max_rounds=2）
python3 scripts/offload.py run -s research --thinking medium --cwd /path/to/repo -p "梳理鉴权 token 校验链"
python3 scripts/offload.py run -s review-diff --council -p "审查 git diff HEAD~1"

# 插件安装、Personal Agent 异步调研与人工审批续跑
python3 scripts/offload.py plugin add official/grok-bot
python3 scripts/offload.py start -b plugin:official/grok-bot -s research --allow-external -p "整理 MCP 2026 协议更新" --json
python3 scripts/offload.py status <job_id> --json
python3 scripts/offload.py resume <job_id> --confirmed
python3 scripts/offload.py result <job_id> --json

# 独立 git worktree 限域写 + 独立验收命令 + 阶段交接胶囊
python3 scripts/offload.py run -s exec --worktree --verify-cmd "python3 -m unittest -q" --files scripts/app.py -p "修复边界条件"
python3 scripts/offload.py run -s exec --handoff-from <job_id> --files scripts/app.py -p "按调研结果实施修复"

# Web 控制平面（默认本机 http://127.0.0.1:8765；支持 --lan / --port / --host / --tls-cert）
python3 scripts/offload.py ui
python3 scripts/offload.py ui --lan --tls-cert cert.pem --tls-key key.pem --port 8765

# 冷路径 SLO 诊断、冲突安全优化、预算、统计与自动升级策略
python3 scripts/offload.py optimize --plan
python3 scripts/offload.py stats --7d --breakdown --lang zh
python3 scripts/offload.py budget
python3 scripts/offload.py update --mode auto --plugins-auto

# 双向远程对等卸载（A 机提供服务，B 机按需调用）
python3 scripts/offload.py serve --lan --tls-cert peer.pem --tls-key peer.key --port 8766 --allow-scene research,review-diff,fast
python3 scripts/offload.py run -b peer:peer-lab -s research -p "梳理仓库整体架构"
```

> **zsh/bash 提示：** 含反引号或 `$` 的长 prompt 请用单引号 heredoc（`PROMPT=$(cat <<'EOF' ... EOF)`）后再传 `-p "$PROMPT"`，避免 Shell 提前展开。

### 4. 注册为 MCP Server 或宿主插件

> **CLI-First 默认（0 常驻闲置 MCP 进程、0 MCP schema 税）：** 将仓库链接或复制到 `~/.gemini/config/plugins/agent-offload` 会自动激活 `rules/AGENTS.md`、`skills/agent-offload/SKILL.md` 与 `hooks.json`（`pre_tool_guard.py`），**不会**自动拉起 `scripts/mcp_server.py`。如需启用 MCP，可通过 `setup` 打印的配置片段、`install.sh --mode mcp` / `install.ps1 -Mode mcp`、[`docs/templates/mcp_config.json`](docs/templates/mcp_config.json)、官方 MCP Registry `.mcpb` 或 Claude Code 插件市场显式开启。

运行 `python3 scripts/offload.py setup` 会直接输出带本机真实绝对路径的接入片段，覆盖 **Antigravity**（`~/.gemini/config/mcp_config.json`）、**Claude Code**（`claude mcp add` + `~/.claude/settings.json`）、**Codex**（`~/.codex/config.toml`）与 **Cursor**（`~/.cursor/mcp.json` + `~/.cursor/hooks.json`）。

暴露的 MCP 工具（共 3 个 · **并发多线程 stdio**，schema `< 3,600` 字符）：
- **`offload`**：单任务派发，涵盖 `run`、`scene="fast"`、`council`、`worktree`、`verify_cmd`、`resume_from_job` 及非阻塞 `async=true`（`<50ms` 返回，不受 165s 同步上限约束）。
- **`offload_batch`**：1–6 路并行任务，自动阻断文件写重叠、执行单任务限域写检查与波次超时限制。
- **`offload_job`**：精简异步任务控制器（`action: "status" | "result" | "cancel"`，`job_id?`），跟踪 6 种状态（`working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`）。

> **断代迁移（v1.6.0，仅影响 MCP，CLI 不变）：** 原 9 个旧 MCP 工具名（`offload_discover`、`offload_setup`、`offload_run`、`offload_fast`、`offload_start`、`offload_status`、`offload_result`、`offload_cancel`）已移除并由 `offload`、`offload_batch`、`offload_job` 替换。

---

## 内置 Markdown Scene

可将自定义 `.md` 放入 `~/.config/agent-offload/scenes/`（用户级），通过 `offload.py trust-repo <repo>` 对项目级 `<repo>/.agent-offload/scenes/` 做 SHA-256 零信任锁定，或通过 `offload.py plugin add` 安装专家 `role` 插件：

| Scene | 访问级别 | 信任级别 | 档位 | 默认思考 | 硬限制 | 适用场景 |
| --- | --- | --- | --- | --- | --- | --- |
| `research` | `read` | `read` | `worker` | `medium` | `max_turns=10` | 多文件调研、代码库梳理、信息检索（`[VERIFIED]`/`[INFERRED]`） |
| `exec` | `write` | `scoped-write` | `worker` | `high` | `max_turns=16` | 限域改代码、重构、定向测试修复循环（可选 `--worktree` + `--verify-cmd`） |
| `fast` | `read` | `read` | `fast` | `low` | `max_turns=6` | 摘要、提取、日志过滤、格式整理（走 HTTP `api` 可 `<1s`） |
| `independent-plan` | `read` | `read` | `worker` | `high` | `max_turns=10` | 编码前无锚定独立方案盲拟 + 显式暴露 `Implicit Decisions` |
| `check-plan` | `read` | `read` | `worker` | `medium` | `max_turns=10`、**`max_rounds=2`** | 编码前对照真实代码核验方案可行性（`=== ROUND 2 ===`） |
| `review-diff` | `read` | `read` | `worker` | `medium` | `max_turns=10`、**`max_rounds=2`** | 去迎合对抗式 Diff 与 PR 审查（支持 `--council` / `--roles`） |
| `ux-ui-review` | `read` | `read` | `worker` | `high` | `max_turns=10`、**`max_rounds=2`** | 专职 UX/UI 产品审查（链路、信息层级、中英一致与可访问性） |
| `fact-check` | `read` | `external` | `worker` | `medium` | `max_turns=10` | 逐条事实核验与来源引用 |

---

## 常见问题（Linux / `nvm` / Windows / 非 git）

- **SSH / MCP 非交互环境下 Node CLI（`pi`、`claude`、`codex`）报 `env: 'node': No such file or directory`：** Linux 非交互 Shell 不会加载 `~/.bashrc`，请把 `nvm` 的 `bin` 目录加入 `PATH`，或将 `node` 与 CLI 软链到 `/usr/local/bin` 或 `~/.local/bin`。
- **大任务在 `mid-thinking` 超时：** 拆成更小的单文件子任务、明确列出 `--files`，或降低到 `--thinking medium`。
- **非 git 目录：** 自动退回 `os.walk` + SHA-256 快照比对以捕获只读与限域写越界（仅快照失败时提示 `[READ_ONLY_UNVERIFIED]`）。
- **Windows：** 已原生支持（`scripts/install.ps1`、`msvcrt` 锁、`PipeStreamPump`、Win32 进程生命周期、`.cmd`/`.bat` 长参数落盘、`%APPDATA%\npm` 与 `nvm-windows` 探测），同样支持 **WSL**；配置与状态位于 `%USERPROFILE%\.config\agent-offload\` 与 `%USERPROFILE%\.local\state\agent-offload\`。
- **Windows 企业杀软低延迟 Hook（`--hook-profile subagent-only`）：** 执行 `offload.py init-host cursor --hook-profile subagent-only`（先加 `--dry-run` 预览），消除每次 `Read`/`Edit`/`Shell` 的 Python 子进程拉起，同时保留完整子代理治理。
- **Clash/Surge/Mihomo Fake-IP TUN 代理下安装远程插件：** 原生兼容（允许 RFC 2544 `198.18.0.0/15` DNS 解析，同时继续拦截字面量私网/回环/元数据 IP 与通配符反射域名）。

---

## 测试

```bash
python3 -m unittest discover -s tests -v
```

## 社区交流

欢迎在 [GitHub Discussions](https://github.com/JazzuLu/agent-offload/discussions)、[LINUX DO](https://linux.do/) 与 [GitHub Issues](https://github.com/JazzuLu/agent-offload/issues) 交流经验、提交插件创意与评分反馈。

## 许可证

MIT
