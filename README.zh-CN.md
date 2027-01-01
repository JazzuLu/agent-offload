# agent-offload

[![Test](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml/badge.svg)](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(Python%20stdlib)-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)
[![Release](https://img.shields.io/badge/release-v2.14.0-blue)](https://github.com/JazzuLu/agent-offload/releases)
[![Docs Portal](https://img.shields.io/badge/docs-EN%20%7C%20%E4%B8%AD%E6%96%87-10b981)](https://agentoffload.dev/zh/)

[English](README.md) | **简体中文** | [文档门户](https://agentoffload.dev/zh/)

> **Any Brain × Any Worker：** 旗舰 Brain 钉在同一个模型上，前缀 KV Cache 不断；重读、审查和限定范围的修改，卸载到任意廉价本地 agent CLI，并由代码级护栏兜底。

`agent-offload` 是面向 AI 编程助手（Antigravity、Claude Code、Codex、Cursor，以及任意 MCP 客户端）的**零第三方依赖** MCP Server、CLI 与**宿主原生便宜子代理护栏引擎**，附带统一四宿主 `PreToolUse` 护栏、经验路由评分引擎、双语本地审计看板与可读 `⚡ AO` 透明回执。当前版本 **v2.14.0**。

- **路由护城河、经验 Beta 评分与虚拟路由组（v1.11）：** 正式落地 2×2 Brain-Worker 路由矩阵与跨平台 Shell 探索/编辑漂移门禁；14 天半衰期衰减 Beta 后验评分（`scripts/routing_scores.py`，根治固定加减分把空转模型抬进信任区）；顶层 fail-closed `route_groups` 网关抽象 + 运行时 `[FLAGSHIP_LEAK_DETECTED]` 熔断；可用性容灾 + 可选同档质量降级双类 Fallback；中英文可读 `⚡ AO:` v2 回显与冷路径脱敏 `inventory` / CAS+TTY `tune`。
- **订阅额度视角、防空转守卫与场景归因漏斗（v1.10）：** 运行中空转/重复失败自动熔断升级（`[STALL_DETECTED: ESCALATE_TO_BRAIN]`），Brain + Worker 双侧 `subscription`/`free`/`api` 计费模式，`stats --breakdown` 与 Web UI 零依赖纯 SVG 场景归因漏斗 + 任务链抽屉，`--scene-model` / `--hook-profile subagent-only`，以及一键安全卸载 `offload.py uninstall`。
- **双核派工 — 外部 CLI/ACP + 宿主原生便宜子代理：** 既可派给本机廉价 CLI（`pi`、`opencode`、`kimi`、`claude`、`codex`、`gemini`、HTTP **`api`**、标准库 **`acp`**），也可运行 `offload.py init-host <cursor|claude-code|codex|antigravity> --mode native` 一键编译用户级只读便宜子代理（`ao-research`、`ao-review-diff`、可选 `ao-plan`），无需额外 API Key，自带 SHA-256 防劫持校验（`[UNTRUSTED_NATIVE_AGENT]`）、fail-closed `max_rounds=2` 门禁（`[MAX_ROUNDS_EXCEEDED]`）与诚实未计费原生遥测。
- **统一四宿主 `PreToolUse` 护栏、原生 Windows 安装器与独立策略：** 覆盖 `hooks/antigravity.json`、`hooks/claude-code.json`、`hooks/cursor.json` 与 Codex `apply_patch` / `Bash` / `spawn_agent`（含 Tier-0/1/2 子代理递归隔离、懒加载低延迟启动与零依赖 PowerShell `scripts/install.ps1`），配合独立 `offload.py policy`（`balanced` / `prose` / `bypass`）与干净旗舰子代理（`[ALLOW_FRONTIER_SUBAGENT]`）。
- **本地 Web 看板（`offload.py ui`）：** 零依赖、仅本机回环，内置订阅额度保护 KPI、场景耗时与 Token 归因漏斗 SVG、多阶段任务链、右侧 Detail Drawer、深浅双主题、`中文 / EN` 实时切换、URL 筛选同步、异步任务板与审计 Trace。
- **私有 XDG 状态目录：** 日志、trace 卡片、熔断器、轮次计数、路由评分、预算账本和会话索引默认落在 `$XDG_STATE_HOME/agent-offload`（`~/.local/state/agent-offload/`，权限 `0700`/`0600`），不进共享 `/tmp`。

与其在对话中途换模型（包括干完主任务后，为了省点额度在当前对话切便宜模型做收尾或简单修改——这同样会让前面攒好的前缀 KV Cache 直接作废），或为一次 30–90 秒的搜索 / diff 审查拉起沉重的 `git worktree` 工厂，`agent-offload` 把高 token 的阅读、独立方案、对抗式 diff 审查、收尾简单活和限定范围的改测循环，派给**你机器上已经装好的廉价 agent CLI**（`pi`、`opencode`、`kimi`、`claude`、`codex`、`gemini`、零冷启动 HTTP `api`，或任意 `custom` / ACP 命令），跑在隔离的子进程里。

## 60 秒快速安装（给 AI · 给人）

### 方式 A — 🤖 直接交给你的 AI 自动安装（推荐）

复制下面这一句话，发给 **Antigravity / Claude Code / Codex / Cursor** 即可：

```text
请严格按照 https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md 帮我安装并配置 agent-offload：扫描便宜模型后只问我一次确认绑定与宿主 MCP/Hook 写入，最后运行 `offload.py doctor --lang zh` 验证并汇总结果。
```

> 完整机读安装手册（含零第三方依赖、旗舰模型保护、改配置前备份约束）：**[AGENT-INSTALL-PROMPT.md](AGENT-INSTALL-PROMPT.md)**。

### 方式 B — 👤 手动安装（Skill 目录、一行脚本或 3 步命令）

**通过 [skills.sh](https://skills.sh/jazzulu/agent-offload/agent-offload) 安装 CLI-First Skill**（0 MCP Schema 税；为 Claude Code、Cursor、Codex、Antigravity 等 Agent Skills 宿主安装 `skills/agent-offload/SKILL.md`——请配合下方一键运行时脚本，使 `<ao>/scripts/offload.py` 在本机可用）：

```bash
npx skills add JazzuLu/agent-offload
```

**Claude Code 插件市场**（完整插件包：Skill + 均衡 `PreToolUse`/`SubagentStart`/`SubagentStop` 护栏 Hook + 3 工具 MCP Server）：

```text
/plugin marketplace add JazzuLu/agent-offload
/plugin install agent-offload@jazzulu-agent-offload
```

**Official MCP Registry（官方 MCP 目录）**（3 工具 stdio MCPB 包，GitHub Release 附带 SHA-256 校验）：在 [`registry.modelcontextprotocol.io`](https://registry.modelcontextprotocol.io/v0/servers?search=agent-offload) 搜索 `io.github.JazzuLu/agent-offload`（或从 [GitHub Releases](https://github.com/JazzuLu/agent-offload/releases) 直接下载 `agent-offload-vX.Y.Z.mcpb`）。

**零依赖一键脚本**（安装完整本机运行时与护栏 Hook；默认 **CLI-First 零 MCP 模式**，桌面/严审 Bash 宿主可加 `--mode mcp` / `-Mode mcp`）：

```bash
# macOS / Linux / WSL — CLI-First（默认 · 0 MCP Schema 税）：
curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --lang zh

# macOS / Linux / WSL — 可选 MCP 模式（桌面端 / 严格 Bash 审批宿主）：
curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --lang zh --mode mcp
```

```powershell
# 原生 Windows（PowerShell 5.1+ / 7+）— CLI-First：
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1))) -Lang zh

# 原生 Windows — 可选 MCP 模式：
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1))) -Mode mcp -Lang zh
```

或者直接跑 **3 步命令**：

```bash
git clone https://github.com/JazzuLu/agent-offload.git ~/.local/share/agent-offload
python3 ~/.local/share/agent-offload/scripts/offload.py setup -i --write --smoke --lang zh
python3 ~/.local/share/agent-offload/scripts/offload.py show --lang zh
```

> **上下文税透明口径：**
> - **CLI-First（`Skill + offload.py show`，默认）：** 常驻 **< 800 tokens**（`rules/AGENTS.md <= 2,200 字符` / ~550 tok，0 MCP schema 税）；`skills/agent-offload/SKILL.md`（~1.5k–2k tok）仅在需要模板或排障时按需触发。建议在宿主 Shell 权限里放行 `python3 ~/.local/share/agent-offload/scripts/offload.py *` 避免逐次弹窗，超长任务走 `start`/`status`/`result`。
> - **可选 MCP 模式（`--mode mcp`）：** **3 工具**并发线程池 stdio MCP（`offload`、`offload_batch`、`offload_job`；schema 仅 `3,215 字符` / ~800 tok，比 v1.5 瘦身 **71.5%**），换取桌面/沙箱宿主免终端审批弹窗（常驻总计 ~1,350 tok）。

随后可运行 `python3 ~/.local/share/agent-offload/scripts/offload.py doctor --lang zh` 做环境自检，或运行 `python3 ~/.local/share/agent-offload/scripts/offload.py ui` 打开看板。进阶用法（`--bind`、Ollama/`custom`、手动 JSON 配置）见下方 **[快速开始](#快速开始)**。

---

![agent-offload 架构图](docs/assets/architecture.png)

## 本地审计与省钱看板（`offload.py ui`）

```bash
python3 scripts/offload.py ui
```

![agent-offload 本地 Web 看板](docs/assets/dashboard-zh.png)

按需拉起的 stdlib HTTP 服务，默认监听 `http://127.0.0.1:8765`（仅允许 `127.0.0.1` / `localhost` / `::1`，支持 `--port 8765`、`--host`、`--cwd`、`--no-open`），无额外包，动作带 CSRF 防护。四块视图：

- **省钱与预算条：** ROI、相对旗舰模型的估算节省，以及跨 CLI 预算条。
- **6 态异步任务板：** `working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`，支持一键取消和 brief 预览。
- **审计时间线与 Trace 检查器：** 可筛选的审计时间线，加上 turn-bar Trace 检查器。
- **Backend 与护栏重置面板：** 熔断器、`rounds`、预算一键重置，并提供可复制的 MCP / Hook 片段。

---

## `agent-offload` 从哪来

起点是两件反复碰到的事：

1. **Token 与 KV Cache 账：** 用旗舰模型直接扫 10 万 token 的文件、跑网页清扫或反复改测，额度烧得很快；线程中途换模型，前缀 KV Cache 也会断。
2. **Personal Agent 体验，但不要再装一个「X-Bot」：** Meta Muse 这类 Personal Agent 之所以省心，是因为主线程只当 **Brain**：你给目标，它把执行派到后台 Worker，主对话保持干净。每当新模型或新 harness 起来，就会冒出一波笨重的独立「X-Bot」壳——各自一套 App、daemon、配置格式和锁定。

**`agent-offload` 的判断：** 你不需要又一个单体 Personal Agent。把一层零依赖的 Brain-Hands 卸载层放进**你已经在用的编程 harness**（Claude Code、Codex、Antigravity、Cursor、OpenCode），这个 harness 自己就成为有纪律的 Brain-Hands Personal Agent——编辑器、仓库、MCP 和模型选择都留着，再补上确定性的代码级护栏。

*（边界说清楚：`agent-offload` 通过 MCP / CLI 给当前会话补上 Brain-Hands 委派、上下文隔离和安全护栏。真正 7×24 的 Personal Agent 平台，仍然自己管常驻 daemon、cron 心跳，以及手机 / IM 桥。）*

---

## Any Brain × Any Worker（支持矩阵）

MCP Server 和 CLI 两端完全解耦。厂商、harness、账单池可以混用，Brain 始终钉在一个模型上，KV Cache 保持热的。

### 支持的 Brain（宿主）

| Brain / Host | MCP + CLI | PreToolUse 护栏 | 状态 |
| --- | :---: | :---: | --- |
| **Antigravity** | ✅ | ✅ 原生（`hooks/antigravity.json` / `hooks.json`） | 已上线 (v1.4) |
| **Claude Code** | ✅ | ✅ **原生（`hooks/claude-code.json`）已上线 (v1.4)** | 已上线 (v1.4) |
| **Codex CLI** | ✅ | ✅ **Hook 归一化已上线 (v1.4)**（`scripts/pre_tool_guard.py`） | 已上线 (v1.4) |
| **Cursor / Windsurf / Cline / Roo Code / OpenCode** | ✅ | —（MCP + CLI） | 已上线 (v1.2) |
| **任意自定义脚本 / CI / workflow** | ✅ CLI（`--json`） | — | 已上线 (v1.2) |

### 支持的 Worker（Backend）

| Worker Backend | 状态 | 只读护栏级别（Read-Only Tier） | 模型自动扫描 | 说明 |
| --- | :---: | --- | :---: | --- |
| **`codex`** | ✅ 已上线 | **OS 沙箱**（`--sandbox read-only`）+ 事后 git 审计 | 手动（`--bind codex=<model>`） | 最强执行前 OS 级隔离；不支持会话 resume |
| **`pi`** | ✅ 已上线 | **运行时 Hook**（`pi_guard_ext.ts`）+ 事后 git 审计 | ✅ `pi --list-models` | 推荐：冷启动最低（~7k tok）+ 路径/bash/`exec` 写入范围与凭证拦截 |
| **`claude`** | ✅ 已上线 | **CLI Plan 模式**（`--permission-mode plan`）+ 事后 git 审计 | 手动（`--bind claude=haiku`） | 支持原生 `--resume` |
| **`api`**（直连 HTTP 廉价模型） | ✅ 已上线 (v1.3) | **无工具 API**（无文件/Shell 工具） | 供应商模型列表 | 零依赖 `urllib`（`fast`/纯文本 `<1s`）；工具依赖场景自动快失败（`[API_REQUIRES_TOOLS]`） |
| **`opencode`** | ✅ 已上线 | **事后审计**（仅 `git porcelain` + SHA-256） | ✅ `opencode models` | 多供应商 JSON（冷启动 ~50k tok）；事后检出突变，不作执行前阻断 |
| **`kimi`** | ✅ 已上线 | **事后审计**（仅 `git porcelain` + SHA-256） | 手动（`--bind kimi=<model>`） | 只读省去 `--auto` + `config_error` 快失败；事后检出突变 |
| **`gemini` CLI** | ✅ 已上线 (v1.3) | **事后审计**（不传 `--yolo`，写场景禁跑） | 手动 | 直接调 Gemini CLI 廉价模型（`gemini-2.5-flash`） |
| **`custom`**（Ollama / aider / 任意 CLI） | ✅ 已上线 | **事后审计**（取决于被包装命令） | 用户模板 | 经 `OFFLOAD_CUSTOM_CMD`（不受裸默认拦截） |
| **`acp`**（Universal Agent Client Protocol） | ✅ 已上线 (v1.7) | **二层权限拦截** + 事后审计 | 声明式 `agents.json` | 标准库 JSON-RPC stdio 适配（`scripts/acp_client.py`）+ fail-closed 回读便宜模型门禁（`#9`） |

完整里程碑见 **[ROADMAP.md](ROADMAP.md)**（已交付 `v1.3`–`v2.14.0`）。非目标也写在同一份路线图里。

---

## 和谁比、什么时候选它

对照真实在用的多 Agent 工具（按各仓库文档与 issue 核对，不吹）：

| 项目 | Brain / 宿主 | Worker / Backend | 机械只读护栏 | 拦截未绑定旗舰默认值并封顶轮次 | 运行时依赖 |
| --- | --- | --- | --- | --- | --- |
| **`agent-offload`** | **任意 MCP / CLI 宿主**（Antigravity、Claude Code、Codex、Cursor 等） | **任意本地 CLI**（`pi`、`opencode`、`kimi`、`claude`、`codex`、`gemini`、`api`、`custom` / Ollama） | **分级执行** — OS 沙箱（`codex`）、运行时 Hook（`pi`）、CLI plan（`claude`）、无工具（`api`），以及事后 `git porcelain` + SHA-256 审计（`opencode`/`kimi`/`gemini`/`custom`） | **有** — 拒绝未绑定的 CLI 默认模型 + 持久化 `rounds.json`（`max_rounds`）+ `config_error` 快失败 | **零**（Python stdlib + 可选 Node TS guard） |
| [`pal-mcp-server`](https://github.com/BeehiveInnovations/pal-mcp-server) *（原 `zen-mcp-server`）* | 多宿主 MCP（Claude Code、Gemini CLI、Codex、Cursor 等） | 供应商 API（50+ 模型）+ `clink` CLI 桥（`gemini` / `codex` / `claude`） | **无** — `clink` 用偏宽松的写权限跑外部 CLI（[issue #389](https://github.com/BeehiveInnovations/pal-mcp-server/issues/389)） | **无** — 步数由 Brain 自报，没有硬轮次上限，也没有未绑定默认值闸门 | Python 3.10+、`uvx`、pydantic |
| [`oh-my-openagent`](https://github.com/code-yeongyu/oh-my-openagent) *（包名 `oh-my-opencode`）* | 多 harness（OpenCode、Codex、独立 `omo`） | 宿主管理的 agent 角色与廉价模型路由 | 仅宿主生命周期 Hook（盖不到任意外部 CLI） | 没有跨 CLI 的裸默认拦截，也没有持久化轮次计数 | Node/Bun + 捆绑 MCP |
| [`oh-my-claudecode`](https://github.com/Yeachan-Heo/oh-my-claudecode) | Claude Code 插件 | Claude 模型与 tmux Worker 流水线 | 部分 — 可选 PreToolUse Hook（会话 / 5 小时限额） | 没有跨 prompt 持久化的 `max_rounds` | Node/npm 插件 |
| [`claude-code-router`](https://github.com/musistudio/claude-code-router) | 多客户端 API 代理（Claude Code、Codex、OpenCode、Pi、Kimi、Grok CLI） | 本地 Anthropic 规范网关 → 外部 API | 无（纯 HTTP 转发，不是隔离 runner） | 按规则路由；没有沙箱或循环上限 | Node、PM2/Docker |
| [`vibe-kanban`](https://github.com/BloopAI/vibe-kanban) \* / [`claude-squad`](https://github.com/smtg-ai/claude-squad) / [`agent-deck`](https://github.com/asheshgoplani/agent-deck) | 独立 UI / tmux TUI，管理多个会话 | `git worktree` / tmux 窗格里的并行 CLI（分钟到小时级任务） | worktree 隔离（冷启动重；`vibe-kanban` 不能关掉 worktree） | 没有未绑定旗舰拦截，也没有审查轮次上限 | Rust/TS（`npx`）或 Go + tmux |
| **内置 Subagent** *（Claude Code `Agent`、OpenCode subagent）* | 宿主原生 | 同一宿主 / 同一账单池（只是模型别名） | OpenCode：有（`permissions: deny`）；Claude Code：权限规则 | 没有跨 CLI 异构，也没有持久化 `max_rounds` | 随宿主自带 |

<sub>\* 注：Vibe Kanban 所属公司于 2026-04-10 宣布停运，仓库以社区维护的开源项目继续。</sub>

### 什么时候用它，什么时候换工具

- **选 `agent-offload`：** 你要的是 **30–90 秒、零依赖、跨 CLI 卸载**（Claude / Codex / Pi / OpenCode / Ollama 混用不同账单池），并且护栏由代码执行——拦住未绑定的旗舰默认值，在*每个* backend 上抓住只读突变，用 `rounds.json` 封顶审查循环，认证 / 配置错误 **<1s** 快失败。v1.4 再加跨 CLI `budget.json` 硬上限、三级 Scene `trust`，以及 `review-diff --council`。
- **选 `pal-mcp-server`：** 你要的是直接打 LLM API 的 **N 模型盲评共识**，不想拉起本地编程 CLI。
- **选 `vibe-kanban` / `claude-squad` / `agent-deck`：** 你要的是 **数小时并行功能分支**、隔离 `git worktree`，外加给人看的审查 UI（冷启动开销无所谓）。
- **留在内置 subagent：** 你始终待在**同一厂商、同一账单池**，并且不想多装任何东西。
- **明确不做的边界（不碰网页版反代/自动化）：** `agent-offload` **刻意不做**消费级网页对话反代或浏览器自动化指挥（如通过脚本/反代让网页版 Gemini/ChatGPT 驱动本地 CLI）——此类方案封号风险高且破坏零依赖轻量定位，核心始终只对接标准 CLI、HTTP API、ACP 与宿主原生 subagent 协议。

---

## 实战验证的多模型分工配方与 KV-Cache 注意事项

> **实测共识（收尾切便宜模型、切 `effort` 都会打碎 Prefix KV Cache）：** 干完主任务后为了省额度在当前对话里切换便宜模型做收尾/简单杂活，或者哪怕留在**同一个**旗舰模型上中途切换推理档位（`effort` / thinking tier），都会直接打碎前缀 KV Cache，导致后续上下文重算。保持 Brain 固定在同一旗舰模型与固定档位，把收尾简单活、低信噪比读取或对抗审查任务交给 `agent-offload` 廉价 worker。

1. **配方 A — 旗舰主写 + 便宜异构 `review-diff` 找虫（适合复杂核心改动）：**
   - 架构设计、复杂并发/安全逻辑与核心实现留在旗舰 Brain 直接完成（避免“主模型写细方案 + 下游冷启动重读”的双边规划费）。
   - 合并前跑 `offload.py run -s review-diff --council`（或单个不同家族便宜模型），在 `max_rounds=2` 硬上限内做对抗式查错，再由 Brain 核实并裁决。
2. **配方 B — 便宜先冲 + 卡壳带报错升级 Brain（适合边界清晰的重构/批量活）：**
   - 边界明确的多文件探索（`research`）或限定文件改动 + 定向测试（`exec --files ... --verify-cmd ...`）先交便宜 worker；brief 只传**目标、约束与文件路径**，不贴长篇逐行伪代码。
   - 一旦卡壳或重复失败，通过 `[NEEDS_BRAIN_DECISION]` / `[STALL_DETECTED: ESCALATE_TO_BRAIN]` / `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]` 携带精确报错与已试路径升级回 Brain，把旗舰额度只花在真正难的地方。

---

## 实测冷启动与自举基准

以下为 `agent-offload`（`v1.1` → `v1.13`）在自身仓库上自举测得的真实数据（`v1.13` A/B 可通过 `benchmarks/cache_bench.py` 复现）：

| 负载 | Backend / 设置 | 结果 |
| --- | --- | --- |
| **原生 Harness 暖会话 A/B（`v1.13`）** | `grok`（`grok-4.7-build-fast:low`，3 轮 `research`） | **KV 命中 67.0% → 93.2% 整体 / 96.5% 暖续接**，未缓存输入 **-79.8%**，p90 延迟 **-64.5%**（`15.0s`），费用 **-40.1%**，超时 **0%** |
| **多节点快池暖会话 A/B（`v1.13`）** | `pi`（快模型池，`research` & Round-2 `review-diff`） | **KV 命中 55.0% → 83.8%**（暖续接 **87.6%**，Round-2 `review-diff` 实测 **91%**），p50 **9.76s**，超时 **0%** |
| 最小文件读取（`plugin.json`，6 行） | `pi` vs `opencode` | **`pi`：4.4s / 6.9k tok**；`opencode`：14.0s / 51.1k tok（**冷启动上下文税低 7.4×**） |
| 三路并行市场调研 + 代码审计 | `offload.py batch`（`pi`，`medium`） | **墙钟 1m42s**（3/3 成功，相对串行约 2.2×，代码审计 **KV Cache 命中 73%**） |
| 对抗式自审（`review-diff`，v1.1） | `offload.py run -s review-diff`（`pi`，`medium`） | **66.6s**，**KV Cache 命中 88%**（缓存读 237.6k），在我们自己的 v1.1 diff 里抓到 **3 个真 bug** |
| 未配置 CLI 快失败 | 未 `/login` 的 `kimi` | **0.7s** `[CONFIG_ERROR]` 快失败（不计入熔断器，并建议 `--backend pi`） |
| 连通性冒烟 | `setup --write --smoke`（`pi`，`fast`） | **1.1s–2.9s** `OK` |

---

## 机械护栏与成本治理（v1.4）

![agent-offload 护栏实况](docs/assets/guardrails-demo.png)

1. **首次 `setup` 模型扫描（单 CLI、单模型、Ollama 都能处理）：** 并行扫描可列举的 CLI（`pi --list-models`、`opencode models`），把廉价 / 快速候选和旗舰模型分开。用户只有 1 个非旗舰本地模型（例如 `ollama/llama3.1:8b`）时干净回退；只有旗舰时直接标出，不写成死胡同配置。不可列举的 CLI（`claude`、`codex`、`kimi`）用 `--bind <backend>=<model>`。可选隔离冒烟，并打印已解析成本地绝对路径、可直接粘贴的 MCP 片段。
2. **裸默认旗舰拦截 + 分段边界禁跑匹配：** 未绑定的 CLI 默认模型（`pi` / `opencode` / `kimi` / `claude` / `codex`）拒绝运行，除非经 `setup` / 环境变量绑定，或显式 `--allow-default-model`。内置禁跑档对准通用旗舰层（`claude-opus`、`opus`、`gpt-5-pro`、`o1-pro`、`o3-pro`、`gemini-2.5-pro`、`gemini-3-pro`）；也可在 `~/.config/agent-offload/config.json` 的 `forbidden_models` 里追加自定义路由名。匹配按路径 / token 边界：`claude-opus-4` 拦截，`octopus-flash` 放行。
3. **通用只读 git 校验：** Pi 运行时护栏扩展（`scripts/pi_guard_ext.ts` — 路径沙箱、只读 bash、收尾闸门）加上**全后端**跑前 / 跑后的 `git status --porcelain` 与脏文件 SHA-256（`[READ_ONLY_VIOLATION]`）。同一仓库的 batch 里若有并发写任务，只读任务自动推迟。非 git 目录且没有运行时护栏时，输出 `[READ_ONLY_UNVERIFIED: not a git repo]`。
4. **Session 与 backend 绑定：** `session-index.json`（1 小时 TTL）持久化 `resume_id → backend`。跨 backend 复用会话，或不支持 resume 的尝试（`codex`、`custom`），在拉起进程前干净失败。
5. **代码强制的 `max_rounds` 硬计数：** 声明了 `max_rounds` 的 Scene（如 `review-diff: 2`）按 `session_id` 或 `(scene, cwd)` 原子写入 `rounds.json`。改 prompt 绕不过，到顶即升级回 Brain（`force=true` 重置）。
6. **不可重试的 `config_error` 秒级快失败：** 认证 / 登录 / 模型错误（`401` / `403`、`No model configured`、`not logged in`）只从失败 `stderr` / 退出码判定，不看正常助手正文。立即失败，不污染 30 分钟熔断器，并给出可用的后备 backend。
7. **统一多宿主 `pre_tool_guard.py`：** 一个零依赖归一化脚本，加上 `hooks/antigravity.json` 与 `hooks/claude-code.json`（含 Codex `apply_patch` / `Bash`）。根目录 `hooks.json` 保持向后兼容。Antigravity 走 `toolCall` camelCase，Claude Code 走 `tool_name` / `tool_input` snake_case 与 `hookSpecificOutput`，Codex 解析多文件补丁。
8. **跨 CLI 预算账本：** 按日、按会话累计 USD 与 token，锁写入 `budget.json`（`0600`）。`offload.py budget` 提供软警告与硬上限（`[BUDGET_EXCEEDED]`），支持 `budget --reset today|session|all`。
9. **三级 Scene `trust` 策略：** frontmatter `trust: read | scoped-write | external`。`read` 自动放行；`scoped-write` 把修改限制在声明的文件内，越界即 `[TRUST_VIOLATION]`；`external` 默认拦截网络 / 发布，除非显式授权（只读外部用 `web=true`，可写外部用 `allow_external=true`）。
10. **异构双模型 diff 审查：** `review-diff --council` 在同一份 diff 上并行跑 2 个廉价、且模型家族不同的 worker，共享一个 `max_rounds=2`。返回共识与分歧，交给 Brain 裁决。CLI：`--council` / `--council-models`；MCP：`council` / `council_models`。

---

## 快速上手

### 1. 任意位置克隆，然后 `setup`

```bash
git clone https://github.com/JazzuLu/agent-offload.git
cd agent-offload

# Dry-run scan: inspect installed CLIs, cheap vs flagship models, and local-path MCP snippets
python3 scripts/offload.py setup

# Atomically write ~/.config/agent-offload/config.json and run a live smoke test
python3 scripts/offload.py setup --write --smoke

# Only have Claude Code or Codex installed? Bind a cheap alias in one command:
python3 scripts/offload.py setup --bind claude=haiku --write --smoke
# Or for Codex:
python3 scripts/offload.py setup --bind codex=gpt-5-mini --write

# Choice-first numbered wizard (no free-text model typing)
python3 scripts/offload.py setup --interactive

# One-command environment self-check (Python, PATH/nvm, backends, perms, MCP boot)
python3 scripts/offload.py doctor

# Stage 1 -> Stage 2 handoff capsule (pass distilled job output without inflating Brain context)
python3 scripts/offload.py run --scene exec --handoff-from <job_id> --cwd /path/to/repo --prompt "Implement the fix"

# Only have local Ollama / aider (no supported CLI)? Use `custom`:
export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"

# Quick status check of backends and scenes
python3 scripts/offload.py discover
```

`setup --interactive` 是纯数字选项的向导（`setup --json` 返回同一份结构化 `choices` 供 AI 安装器渲染）。它会为 `worker`、`fast` 以及可选的 `review_pool` 绑定廉价模型 `role_pool`。池内顺序只是故障转移 `primary -> backup`，**严格**只在只读场景遇到 `429` / 5xx / 额度耗尽 / CLI 缺失时切换——写场景、超时、任务失败或旗舰升级都不换——并在页脚和 `audit.jsonl` 里打上 `[FALLBACK: A -> B]`。

![agent-offload setup 与冒烟测试](docs/assets/setup-smoke.png)

### 2. 手写配置（`~/.config/agent-offload/config.json`）

严格放在 git 之外（也可用 `AGENT_OFFLOAD_CONFIG` 改路径）：

```json
{
  "default_backend": "pi",
  "forbidden_models": ["my-proxy/flagship-tier"],
  "backends": {
    "pi": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "google/gemini-2.5-flash"
    },
    "opencode": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "deepseek/deepseek-chat"
    },
    "claude": {
      "worker_model": "haiku",
      "fast_model": "haiku"
    }
  }
}
```

支持的环境变量覆盖：`OFFLOAD_BACKEND`、`OFFLOAD_WORKER_MODEL`、`OFFLOAD_FAST_MODEL`、`OFFLOAD_PI_WORKER_MODEL`、`OFFLOAD_OPENCODE_MODEL`、`OFFLOAD_KIMI_MODEL`、`OFFLOAD_CUSTOM_CMD`、`OFFLOAD_FORBIDDEN_MODELS`、`OFFLOAD_PI_FFF_EXT`、`OFFLOAD_PI_WEB_EXT`、`AGENT_OFFLOAD_STATE_ROOT`。

### 3. 用 CLI 跑 Scene

```bash
# Fast read-only codebase research
python3 scripts/offload.py run --scene research --thinking medium --cwd /path/to/repo -p "Map where auth tokens are validated"

# Adversarial diff review (enforces max_rounds=2 automatically)
python3 scripts/offload.py run --scene review-diff --cwd /path/to/repo -p "Review git diff HEAD~1"

# Heterogeneous diff review (2 different cheap model families, shared max_rounds=2)
python3 scripts/offload.py run --scene review-diff --council -p "Review git diff"

# 本地审计与省钱看板（零依赖，默认 http://127.0.0.1:8765，支持 --port / --host / --no-open）
python3 scripts/offload.py ui

# 近 7 天省钱审计 & 中文 CLI 报告（--lang zh|en 或 AGENT_OFFLOAD_LANG=zh）
python3 scripts/offload.py stats --7d
python3 scripts/offload.py doctor --lang zh

# Cross-CLI budget ledger (soft warning + hard cap)
python3 scripts/offload.py budget

# Parallel read/research batch from stdin
python3 scripts/offload.py batch --cwd /path/to/repo --tasks-json - <<'EOF'
[
  {"label": "auth", "scene": "research", "thinking": "medium", "prompt": "Trace token verification"},
  {"label": "tests", "scene": "research", "thinking": "medium", "prompt": "Find missing edge-case tests"}
]
EOF

# 在隔离 git worktree 中做限定修改并独立运行验证命令（v1.6）
python3 scripts/offload.py run --scene exec --worktree --verify-cmd "python3 -m unittest -q" --files scripts/app.py --cwd /path/to/repo -p "Fix edge case in app.py"

# Non-blocking dispatch (returns a job_id in <50ms; no resident daemon)
python3 scripts/offload.py start --scene research --cwd /path/to/repo -p "Map where auth tokens are validated" --json
python3 scripts/offload.py status <job_id> --json
python3 scripts/offload.py result <job_id> --json
python3 scripts/offload.py cancel <job_id> --json
```

> **zsh / bash 提示：** prompt 里若有反引号或 `$`，先放进单引号 heredoc（`PROMPT=$(cat <<'EOF' ... EOF)`），再 `-p "$PROMPT"`，避免 shell 展开。

### 4. 注册为 MCP Server 或插件

> **默认纯 CLI-First（0 空闲 MCP 进程、0 MCP Schema 税）：** 将仓库根目录软链或复制到 `~/.gemini/config/plugins/agent-offload` 只会激活 `rules/AGENTS.md`、`skills/agent-offload/SKILL.md` 与 `hooks.json`（`pre_tool_guard.py`），**不会**再为每个会话自动拉起空闲的 `scripts/mcp_server.py`。如需 MCP 工具，可通过 `setup` 片段、`install.sh --mode mcp` / `install.ps1 -Mode mcp`、参考模板 [`docs/templates/mcp_config.json`](docs/templates/mcp_config.json)、Official MCP Registry `.mcpb` 或 Claude Code Marketplace（`.claude-plugin/plugin.json`）显式启用。

`python3 scripts/offload.py setup` 会按你的克隆位置打印可粘贴片段（本地绝对路径，换目录也能用）：

- **Antigravity：** 把本目录软链（Windows 无管理员/开发者模式时直接复制目录）到 `~/.gemini/config/plugins/agent-offload`，即可启用纯 CLI-First 规则、Skill 与 `PreToolUse` 护栏。如需显式启用 MCP 工具（含 `<= v1.11.1` 旧版通过插件软链使用 MCP 的用户升级迁移），请将 `offload.py setup` 打印出的 `mcpServers` 块（或参考模板 [`docs/templates/mcp_config.json`](docs/templates/mcp_config.json)）粘贴到 `~/.gemini/config/mcp_config.json`（或 `~/.gemini/antigravity/mcp_config.json`）。
- **Claude Code MCP 与 Hook：**

```bash
claude mcp add agent-offload -- python3 /abs/path/to/agent-offload/scripts/mcp_server.py
```

把 `python3 scripts/offload.py setup` 打印的、已解析为**绝对路径**的 `Claude Code PreToolUse Hook` JSON 粘贴进 `~/.claude/settings.json`，即可启用原生 `PreToolUse` 护栏（v1.4 已上线）。仓库自带的 `hooks/claude-code.json` 只是参考模板，其中的 `./scripts/pre_tool_guard.py` 在全局设置里必须改成绝对路径。

- **Codex：** 把打印出的 `[mcp_servers.agent-offload]` 块加进 `~/.codex/config.toml`。Codex 的 `Bash` / `shell` / `apply_patch` 由 `scripts/pre_tool_guard.py` 归一化（v1.4 已上线）。
- **Cursor：** 把打印出的 `Cursor MCP` 块贴进 `~/.cursor/mcp.json`，把已解析为绝对路径的 `Cursor PreToolUse Hook` JSON（仓库 `hooks/cursor.json` 为参考模板）贴进 `~/.cursor/hooks.json`。

对外 MCP 工具（3 个 · **并发线程池 stdio**，`tools/list` 仅 3,215 字符）：
- **`offload`**：单任务派发，统一覆盖同步 `run`、`scene="fast"`、`council`、`worktree`、`verify_cmd` 与非阻塞 `async=true`（`<50ms` 返回 `{job_id}`，不受 165 秒同步预算限制）。
- **`offload_batch`**：1–6 个并行任务，含写路径重叠硬拦截、并发写逐任务 scoped-write diff 校验与分波超时钳制。
- **`offload_job`**：极简 2 字段异步任务控制（`action: "status" | "result" | "cancel"`，`job_id?`）；状态存放在 `jobs/<job_id>.json`（`working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`）。

> **BREAKING（v1.6.0，仅 MCP 断代，CLI 100% 向后兼容）：** 旧版 9 个 MCP 工具名（`offload_discover`、`offload_setup`、`offload_run`、`offload_fast`、`offload_start`、`offload_status`、`offload_result`、`offload_cancel`）已移除并替换为 `offload`、`offload_batch`、`offload_job`（引导初始化收口到 CLI `offload.py show` / `offload.py setup`）。原生支持 `notifications/cancelled` 进程组中止与硬预算原子预占。

---

## 内置 Markdown Scene

把 `.md` 丢进 `~/.config/agent-offload/scenes/`（用户级），或在受信任仓库中用 `offload.py trust-repo <repo>` 对 `<repo>/.agent-offload/scenes/` 钉住 SHA-256 哈希（默认零信任拒载）：

| Scene | Access | Trust | Tier | 默认 Thinking | 硬限制 | 适合 |
| --- | --- | --- | --- | --- | --- | --- |
| `research` | `read` | `read` | `worker` | `medium` | `max_turns=10` | 多文件摸底、代码地图、网页调研（`[VERIFIED]`/`[INFERRED]`） |
| `exec` | `write` | `scoped-write` | `worker` | `high` | `max_turns=16` | 限定范围修改、重构、针对性改测循环（可选 `--worktree` + `--verify-cmd`） |
| `fast` | `read` | `read` | `fast` | `low` | `max_turns=6` | 摘要、抽取、日志过滤、格式化 |
| `independent-plan` | `read` | `read` | `worker` | `high` | `max_turns=10` | 动手前盲评架构 / PM 第二意见 |
| `check-plan` | `read` | `read` | `worker` | `medium` | `max_turns=10`，**`max_rounds=2`** | 写代码前对照仓库代码核查方案（含 `=== ROUND 2 ===`） |
| `review-diff` | `read` | `read` | `worker` | `medium` | `max_turns=10`，**`max_rounds=2`** | 去权对抗式 diff 与 PR 审查（含 `=== ROUND 2 ===`） |
| `ux-ui-review` | `read` | `read` | `worker` | `high` | `max_turns=10`，**`max_rounds=2`** | 专职 UX / UI 产品批判官（路径、信息层级、中英对齐与无障碍） |
| `fact-check` | `read` | `external` | `worker` | `medium` | `max_turns=10` | 逐条事实核对，并给出出处 |

`trust: read | scoped-write | external`：`read` 自动放行；`scoped-write` 把改动限制在声明的 `files`；`external`（如 `fact-check`）默认拦住网络 / 发布，须显式授权。

---

## 常见问题（Linux / `nvm` / Windows / 非 git）

- **基于 Node 的 CLI（`pi`、`claude`、`codex`）在非交互 SSH / MCP 里报 `env: 'node': No such file or directory`：** Linux 上用 `nvm` 时，非交互 shell 不会 source `~/.bashrc`。把 nvm 的 bin 目录（例如 `$HOME/.nvm/versions/node/<ver>/bin`）放进 `PATH`，或把 `node` 和这些 CLI 软链到 `/usr/local/bin` / `~/.local/bin`。
- **Worker 在超大修改 brief 上 `mid-thinking` 超时：** 拆成更小的单文件或增量 brief，写明 `--files`，或把 `--thinking` 降到 `medium`。
- **非 git 工作区：** `v1.6` 起自动回退到 `os.walk` + SHA-256 快照（仅快照不可用时才告警 `[READ_ONLY_UNVERIFIED]`），在非 git 目录也能检出只读/越界修改；如需执行前硬阻断请优先用 `pi`。
- **Windows：** 已**原生支持 Windows 10/11**（PowerShell `scripts/install.ps1`、`msvcrt` 锁、`PipeStreamPump` 流式传输、Win32 进程生命周期、`.cmd`/`.bat` 长 prompt 自动落盘、`%APPDATA%\npm` 与 `nvm-windows` 发现），同时也支持 **WSL**。配置与状态路径统一保留在 `%USERPROFILE%\.config\agent-offload\` 与 `%USERPROFILE%\.local\state\agent-offload\`；若无 `python3` 可用 `py -3` 或 `python`，无管理员软链权限时直接复制目录即可。
- **Windows / 企业杀软低延迟钩子（`--hook-profile subagent-only`）：** 在企业终端杀软扫描每个子进程的 Windows 环境下，推荐使用 `offload.py init-host cursor --hook-profile subagent-only`（可先加 `--dry-run` 预览 `hooks.json` 精确 diff），避免每次 `Read`/`Edit`/`Shell` 启 Python，同时完整保留子代理防劫持（`[UNTRUSTED_NATIVE_AGENT]`）、反 `inherit`、原生 `max_rounds=2` 与原生遥测。

---

## 测试

```bash
python3 -m unittest discover -s tests -v
```

## 社区交流

欢迎在 [LINUX DO](https://linux.do/) 社区或 [GitHub Issues](https://github.com/JazzuLu/agent-offload/issues) 交流使用体验、提交问题与建议。

## 许可证

MIT
