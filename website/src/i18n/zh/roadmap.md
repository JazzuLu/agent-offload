# `agent-offload` 路线图与里程碑

> **产品北极星：** 把**任意编程 harness** 变成自律、低成本的 Brain–Hands 个人代理——零第三方依赖、Brain KV 缓存不中断、护栏由代码强制执行。
>
> 本文件同时是**跨会话的实时 TODO**。新开发会话请从下方下一个未勾选的 `[ ]` 开始，并在独立 git worktree 中实现（见文末自迭代协议）。

---

## 已交付 · v1.2（基础 — 公开 OSS 发布）✅

- [x] 任意 Brain（MCP/CLI）× 任意 Worker（`pi`、`opencode`、`kimi`、`claude`、`codex`、`custom`）
- [x] 6 个内置 Markdown 场景（`research`、`exec`、`fast`、`independent-plan`、`review-diff`、`fact-check`）+ 项目/用户覆盖注册表
- [x] 首次 `setup` 模型扫描（`--write`、`--smoke`、不可列举 CLI 的 `--bind`，以及单模型 / Ollama / 仅旗舰 / 零 CLI）
- [x] 6 条机械护栏：裸默认拦截 + 分段禁配、Pi 运行时守卫 + 通用 git porcelain/SHA-256 只读校验、`session↔backend` 绑定、`max_rounds` 硬计数（`rounds.json`）、`config_error` 快速失败、并行写重叠硬拦截
- [x] XDG 私有状态目录（`~/.local/state/agent-offload/`）、行边界截断、`$cost` 页脚、17/17 单元测试、Ubuntu + macOS CI

---

## 已交付 · v1.3 —「Muse 式异步卸载与自有供应商廉价模型」✅

*目标：无常驻守护进程地实现「立刻派发、继续对话」，修超时边界，并以零 CLI 冷启动调用自有供应商的廉价模型。*

- [x] **非阻塞异步派发**（`offload_start` / `offload_status` / `offload_result` / `offload_cancel`）：脱离的 worker + `jobs/<job_id>.json` 单写者状态机；六态看板在 `<50ms` 内返回 `job_id`；取消时保留已有部分摘要
- [x] **超时收割与收尾加固**：超时保留流式部分输出；收紧 `pi_guard_ext.ts` 收尾预算；长同步调用发送 MCP `notifications/progress`
- [x] **审计账本、共享 `MODEL_CATALOG` 与节省统计**（`audit.jsonl` + `offload.py stats`）：零依赖价目与分级目录；每次运行追加场景/后端/token/**被屏蔽的 Brain 上下文**与估算节省；页脚 `shielded≈124k tok`；`stats [--today|--7d|--all|--json]`
- [x] **零冷启动廉价后端**：`backend="gemini"`；`backend="api"` 纯标准库 HTTP（OpenAI 兼容 / Anthropic / Gemini / Ollama），`fast` 与纯文本卸载 `<1s`
- [x] **选择优先的 `setup` 向导与多 Worker 角色池**：旗舰自动保护 × `worker` / `fast` / 可选异构 `review_pool`；编号选择而非手输模型；仅在外部不可用（`429`/5xx/配额/CLI 缺失）时 `primary -> backup`，永不因超时或失败升级到旗舰，页脚标记 `[FALLBACK: A -> B]`
- [x] **抗上下文腐烂与交接胶囊**：`handoff_from=<job_id>` 把阶段 1 蒸馏结果直接交给阶段 2；`offload.py doctor` 一键环境自检

---

## 已交付 · v1.4 —「跨宿主护栏、成本治理与本地审计 Web UI」✅

- [x] **统一多宿主 `pre_tool_guard.py`**：归一化 Antigravity、Claude Code、Codex 钩子；附带 `hooks/antigravity.json`、`hooks/claude-code.json`
- [x] **跨 CLI 预算账本（`budget.json`）**：按会话/按日累计 USD 与 token；软警告 + 硬上限
- [x] **异构 diff 评审（`review-diff --council`）**：两个不同廉价模型族并行看同一 diff，Brain 在 `max_rounds=2` 内裁决
- [x] **三档场景信任策略**：frontmatter `trust: read | scoped-write | external`
- [x] **轻量本地看板（`offload.py ui`）**：按需 `127.0.0.1` 标准库服务，无常驻进程、无云上传。四视图：节省与 ROI、六态异步任务、审计时间线、后端与护栏面板

---

## 已交付 · v1.5 —「看板工艺、中文 i18n 与 AO 可见性」✅

- [x] **看板工艺（`#6`）**：右侧 Detail Drawer、深/浅色、`tabular-nums`、URL 深链筛选、`/` 与 `Esc`
- [x] **Web `中文 / EN`（`#7`）**：内嵌 110 键双语词典（`navigator.language` + `localStorage`），键与占位符 100% 对齐
- [x] **CLI 中文（`#8`）**：零依赖 `scripts/i18n.py`，`AGENT_OFFLOAD_LANG` / `--lang zh|en` 覆盖 `doctor`、`stats`、`budget`、`discover`、`setup --interactive`（JSON 与护栏标记保持英文）
- [x] **AO 用户可见性（`#12`）**：单次/批量/council 输出中可复制的 `⚡ AO:` 回执，MCP 进度前缀 `⚡ [agent-offload]`，并写入 `rules/AGENTS.md`
- [x] **v1.5.1 快速上手与 thinking 传递（`#23`、`#24`）**：AI/人类双轨安装（`AGENT-INSTALL-PROMPT.md`、`scripts/install.sh`）及显式 `thinking` 覆盖修复
- [x] **v1.5.2 安全与可靠性（`#32`–`#36`）**：场景 trust/access 不变量、回环 Web UI DNS Rebinding 与 GET API 认证、nonce 帧 `handoff_capsule` 与日志脱敏、锁定的异步任务状态机与 Pi NDJSON 取消收割、写安全的角色池回退、诚实的节省记账、锁定的 `audit.jsonl` 轮转

---

## 已交付 · v1.6.0 —「瘦身、信任与并发 MCP」✅

*目标：常驻 Brain 上下文降到 `CLI-First <800 tok`、`Slim 3-tool MCP ~1,350 tok`；加固场景协议与 SHA-256 零信任；MCP **BREAKING**（仅 MCP），CLI 100% 向后兼容。*

- [x] **场景协议与 SHA-256 零信任项目场景（`#45`，PR #51）**：`review-diff` 去权能 + `=== ROUND 2 ===`；`[VERIFIED]`/`[INFERRED]` 与机械 `[UNVERIFIED_PATH]`；新场景 `check-plan`；默认拒绝 `.agent-offload/scenes/*.md`，经 `offload.py trust-repo` 做规范 SHA-256 钉扎
- [x] **无工具 API 守卫与 council 解析加固（`#37`，PR #51）**：依赖读工具的场景拒绝无工具 `backend="api"`（`[API_REQUIRES_TOOLS]`）
- [x] **可观测性诚实化（`#46`，PR #53）**：失败/超时/违规运行显式 `wasted_usd`，以及 `unmetered` 跟踪
- [x] **Pi 守卫与分级只读矩阵（`#25`，PR #54）**：Windows 路径规范化、运行时 `exec` 写范围与凭证拒绝列表
- [x] **自描述 `offload.py show` 与 CLI-First（`#47`，PR #52）**：`rules/AGENTS.md <= 2,200` 字符；零 MCP 的 `--mode cli` 安装
- [x] **POSIX 工作区快照、`--worktree` 与 `--verify-cmd`（`#49`，PR #55）**
- [x] **硬收尾门（`#56`，PR #57）**：`setActiveTools([])`、动态关闭 thinking、两阶段 `exec` 软收尾，以及 `[WRAP_UP_SOON]` / `[FINAL_REPORT_REQUIRED]`
- [x] **消除循环 `offload` 导入并抽出 `runner.py`（`#38`，PR #58）**：AST CI 门禁；叶子模块 `job_store.py` + `runner.py`
- [x] **并发 MCP + 9→3 工具瘦身（`#27`，PR #59，MCP `BREAKING`）**：`ThreadPoolExecutor`、`notifications/cancelled`、原子预算预留；工具 `offload` / `offload_batch` / `offload_job`
- [x] **v1.6.1 二维决策边界与独立 `guard_policy.py`（`#61`，PR #62）**：高密度原文 vs 低信噪比；`offload.py policy`；CJK 友好的散文/代码分桶；`[PROXY_MASKING_DETECTED]`
- [x] **v1.6.1 三宿主前沿子代理（`#63`，PR #64）**：`[ALLOW_FRONTIER_SUBAGENT]`、`prose` sidecar、`doctor` 上游代理伪装检查
- [x] **v1.6.2 五个已验证缺陷修复（`#66`，PR #67）**：3+ 回退计费、`cancel_job` 晚到 PID、思考中超时诊断、安全 glob、`O_EXCL` `0o600` 损坏账本备份

---

## 已交付 · v1.7 —「原生 Windows 与 ACP 运行时」✅

- [x] **原生 Windows 基底与 CI（`#26`，PR #69）**：`scripts/platform_io.py`（锁、原子替换、管道泵、`taskkill /T /F`）、`.cmd`/`.bat` 提示外溢、UTF-8、`windows-latest` CI
- [x] **标准库 ACP Worker 适配器（`#9`，PR #70）**：`scripts/acp_client.py` + 声明式 `agents.json`；**失败即关闭**的回读模型校验；未计量硬顶；`session/request_permission` 拦截 + 快照；`opencode acp` 实机冒烟
- [x] **v1.7.1 MCP 2025-03-26 工具注解（PR #72）**：3 个瘦工具的显式布尔注解
- [x] **v1.7.2 切片 `read_file` 抗上下文腐烂（`#74`，PR #75）**：`<=120` 行切片豁免；过宽/无界/畸形切片按估算字节计入一次性软提醒

---

## 已交付 · v1.8.0 —「Windows 体验、Cursor 钩子与宿主原生廉价子代理」✅

*第二核心支柱：**零外部 CLI 的宿主原生廉价子代理卸载**（`docs/specs/native-subagent-offload.md`）。*

- [x] **Cursor 钩子与子代理递归基础（`#28`，PR #84）**：`PreToolUse` / `SubagentStart` 归一化、`hooks/cursor.json`、按 `(host, conv_id, agent_id)` 隔离的 Tier-1/Tier-2
- [x] **原生 Windows 安装与宿主体验收口（`#77`，PR #85）**：`scripts/install.ps1`、严格 shell 允许列表、`%APPDATA%\npm` 与 `nvm-windows` 发现
- [x] **宿主原生廉价子代理 MVP（`#78`，PR #86）**：`offload.py init-host <cursor|claude-code|antigravity>` 编译只读 `ao-research`、`ao-review-diff`、可选 `ao-plan`（禁用 `fast`）；SHA-256 `native_agents.json` 防影子（`[UNTRUSTED_NATIVE_AGENT]`）；`external`/`native`/`hybrid` 路由
- [x] **Codex 原生子代理与原生 `max_rounds=2`（`#79`，PR #87）**：`~/.codex/agents/ao-*.toml`（`sandbox_mode = "read-only"`）；`[MAX_ROUNDS_EXCEEDED]` 失败即关闭

---

## 已交付 · v1.9.0 —「聚焦分发与多注册表发布」✅

- [x] **多注册表清单与命名空间（`#13`，PR #95）**：全局 slug `io.github.JazzuLu/agent-offload`、`JazzuLu/agent-offload`、`jazzulu-agent-offload`；`scripts/build_mcpb.py`；`SKILL.md`、Claude 插件清单、Official MCP Registry `server.json`
- [x] **`skills.sh` 上的 CLI-First Skill（`#14`，PR #96）**：`npx skills add JazzuLu/agent-offload`；修复 Snyk `E004`/`W011`/`W013`
- [x] **Official MCP Registry 与 Claude Code Marketplace 上线（`#15`，`p2`）**：OIDC `mcp-publisher`（`publish-mcp.yml` + `release.yml`），`v1.9.1` `.mcpb`
- [x] **自动更新检查与每次调用的更新/重启提醒（`#82`，PR #89，随 `v1.8.1` 交付）**：热路径 `<2ms` 只读缓存、仅跟随重定向的三段 SemVer 探针、无守护进程的异步刷新、`⚡ AO:` 回执段与 MCP `update_notice`

---

## 已交付 · v1.10.0 —「订阅配额体验、停滞守卫、归因漏斗与社区加固」✅

- [x] **运行中停滞与重复失败检测（`#108`，PR #123）**：相同失败 `N=3`、零进展循环 `M=4`，经 `[STALL_DETECTED: ESCALATE_TO_BRAIN]` 升级，不误伤慢命令与多分片读取
- [x] **订阅/免费计费模式与低 ROI 信号（`#109`，PR #124）**：Brain 与 worker 可选 `billing: subscription|free|api`；配额优先的回执/统计/UI；非阻塞 `low_roi`
- [x] **按场景与任务链归因漏斗（`#110`，PR #125）**：`offload.py stats --breakdown [--json]`；纯 HTML/CSS/SVG 漏斗与 `session_key`/`handoff_from` 任务链抽屉（可分享 SVG/PNG 导出明确推迟）
- [x] **一键卸载（`#115`，PR #120）**：`offload.py uninstall` / `install.sh --uninstall` / `install.ps1 -Uninstall`，支持 `--dry-run`、`--purge`、`--host`、`.bak` 与开发检出保护
- [x] **宿主原生体感与 `runner.py` 拆分（`#111`–`#114`，PR #116、#119、#121、#122）**：Cursor User Rules（`v1.9.3`）、可重复 `--scene-model`、低延迟 `--hook-profile subagent-only` + `--dry-run`；叶子模块 `stream_parser.py`、`setup_wizard.py`、`worktree.py`；`runner.py` `130 KB` 架构门禁
- [x] **文档与官方配方（`#107`，PR #118）**：会话中途切换 `effort` 会使 KV 缓存失效的警告、配方 A/B，以及网页聊天反向代理明确非目标

---

## 已交付 · v1.11.0 —「路由智能、经验 Beta 评分、虚拟路由组与透明回执」✅

- [x] **规范路由说明与 2×2 反囤积守卫（`#130`，PR #133、#134、#136）**：`docs/specs/routing-intelligence.md`；跨平台 `classify_shell()`；`shell_explore_burst`；仅编辑的 `l0_drift` + `edit_burst` 去重；无锁 `last_offload_<sha>.ts`；Tier-0 `AGENT_OFFLOAD_DEPTH` 豁免；`AGENTS.md` 保持 `<= 2,200` 字符
- [x] **可读本地化 `⚡ AO:` v2 回执与隐私开关（`#129`，PR #135）**：`receipt`（`style: v1|v2`、`mode`、`lang`、`redact_targets`）与 `telemetry`（`local_learning`、`community_opt_in=false`）；批量只出一张回执；`run=<id>`；`subagent-only` 下直接工具比为 `n/a`
- [x] **经验 Beta 评分、顶层 `route_groups` 与两类回退（`#131`，PR #137）**：`scripts/routing_scores.py`（14 日衰减 Beta 后验、`scene@gray`、反橡皮图章）；失败即关闭的 `"group:<id>"`（`[FLAGSHIP_LEAK_DETECTED]`、30% 漂移份额、`[COUNCIL_FAMILY_UNVERIFIED]`）；A 类可用性冷却 + 同网关跳过，B 类可选 `auto_same_tier` 降级与金丝雀恢复；`scores` / `feedback` CLI
- [x] **四档基线量规与冷路径 `inventory`/`tune`（`#132`，PR #138）**：`docs/routing-baseline.md`、`scripts/routing_tune.py`；脱敏离线 `inventory --json`；CAS/TTY 门控的 `tune --validate|--apply|--rollback`

---

## 已交付 · v1.12.0 —「零依赖双语文档门户与自动化 SSOT 同步」✅

- [x] **零依赖双语文档门户（`#17`，PR #146）**：纯 Python 3.10+ 标准库 `scripts/build_portal.py`，从仓库 SSOT 编译 10 个确定的 EN/ZH 页面（首页、文档、2×2 路由与兼容矩阵、变更日志、路线图）；失败即关闭的 `--check` 链接/HTML/XSS 审计；排除 `.mcpb` 运行时。站点：`https://jazzulu.github.io/agent-offload/`
- [x] **GitHub Pages 与 PR CI 自动同步（`#18`，PR #146）**：OIDC `pages.yml`（`actions/deploy-pages@v4`）在 `main` 推送与 `v*` 标签发布时触发（无 `gh-pages` 分支）；`test.yml` 中四平台 `build_portal.py --check` 门禁

---

## 已交付 · v2.0.0 —「插件微内核、双语市场、内置角色包与多角色盲审委员会」✅

*目标：在 100% 纯标准库与 v1.x 配置零破坏前提下，完成插件微内核、双端插件市场、薄分发解耦与 8 角色共享轮次多角色盲审委员会（Milestone M1 + M2）。*

- [x] **叶模块插件注册表、SHA-256 锁文件与 CLI 生命周期（`#207`，PR #219）**：`scripts/plugin_registry.py`（仅依赖 `platform_io`）、`plugins-lock.json` 全树 SHA-256 与执行前校验、`pre_tool_guard.py` 热路径 AST 静态禁令，以及 `offload.py plugin` 全套管理命令
- [x] **规范 `registry/` 目录与双语公开插件市场（`#208`–`#209`，PR #220–#221）**：23 份内置与 5 份官方清单、确定性编译器与 CI 门禁、`.mcpb` 打包接入、`/plugins/` 与 `/zh/plugins/` 双语插件市场及 10 篇 SSOT 插件文档
- [x] **按请求 Nonce CSP 加固与本地 Plugins Center（`#210`，PR #222）**：`scripts/ui.py` 清除内联 `onclick=`、按请求生成随机 nonce CSP、安全 DOM 渲染、本地内置角色开关与 CLI 门控安装弹窗
- [x] **清单驱动薄分发解耦与 `grok` 双处 SSOT 漂移修复（`#211`，PR #224）**：`backends.py`/`host_compiler.py`/`sync_docs_ssot.py` 从 `registry/plugins/builtin/*.json` 派生元数据、`runner.py` 跨平台（含 Windows CRLF）严格低于 130KB、MCP `backend` 放宽支持 `plugin:<id>`（`tools/list` 3,460 < 3,600 字符）、修复 `grok` 矩阵与 `OFFLOAD_BACKEND` 文档漂移
- [x] **8 角色内置角色包与共享单轮次多角色 `council.py`（`#212`，PR #225）**：新增 `scenes/ux-ui-review.md`（`builtin/ux-ui-reviewer`）、`--role` 别名、`builtin/pack-spec-review` 与 `--roles`/`--pack` 共享单轮次多角色盲审（`max_rounds=2`、严格 `access=read && trust=read` 闸门）；旧 `#10` 场景包安装器已由上述插件与角色包体系完整替代关闭

---

## 已交付 · v2.1.0（M3）—「Tier-2 RPC、链接式人工恢复、插件开发套件与官方连接器」✅

*目标：在零依赖核心、空环境白名单与双 SHA-256 校验护栏下开放 Tier-2 `stdio-rpc` 与链接式 `needs_input` 恢复，并交付独立官方插件单仓。*

- [x] **链接式 `needs_input` 恢复流与 TTY 人工确认门禁（`#213`，PR #227）**：`offload.py resume` + MCP `clarification` 恢复、防 AI 自批的 `[HUMAN_APPROVAL_REQUIRED]` 门禁、SSRF 加固 `validate_action_url` 与 `ui.py` 琥珀色暂停卡
- [x] **叶模块 `plugin_rpc.py`、出站防外泄与斜杠安全评分键（`#214`，PR #228）**：严格叶模块 `scripts/plugin_rpc.py`（`env={}` 白名单、执行前 `tree_sha256`、5 方法流式 JSON-RPC、Win32 安全熔断器）、`handoff.py` 出站扫描与防注入胶囊、`routing_scores.py` `~` 编码插件评分键
- [x] **Plugin Dev Kit、安全远端 tarball 安装与官方插件单仓（`#215`，PR #229–#230）**：`scripts/plugin_devkit.py`（`scaffold`/`validate --conformance`/`doctor`）、独立仓 `JazzuLu/agent-offload-plugins@v0.1.0`（`official/magpie-bridge` 与 `official/grok-bot`）、Monorepo `//subdir@sha` 与双 SHA-256 HTTPS tarball 安全安装

---

## 已交付 · v2.2.0（M4）—「Wave-2 Personal Agents、扩展角色包与二层评分」✅

- [x] **M4 · Pre-M4 可行性调研（`#216`，PR #234）**：Magpie 独立插件候选、Muse / Gemini App / Hark 可行性与 Option A 二层评分架构
- [x] **M4 · Wave-2 Personal Agents（`#217`，收口 `#16`，PR #235）**：交付 `official/muse`、`official/gemini-app`、`official/pack-free-quota-personal-agents` 与 Hark 评估（`v0.2.0`）
- [x] **M4 · 扩展市场角色包与二层评分上线（`#218`，PR #237）**：交付 `official/websearch` 与 4 个扩展角色包（`v0.3.0`，共 33 个插件）及 `scripts/sync_ratings.py`

---

## 已交付 · v2.3.0 —「无感后台自动升级、关联插件安全跟进与 Web 看板开关」✅

- [x] **无感后台自动升级与一次性升级提示（`#128`，PR #241）**：叶模块 `scripts/auto_upgrade.py`、非阻塞锁 `try_file_lock`、干净默认分支 `git pull --ff-only`、连接层对端 IP 防 SSRF + `SHA256SUMS.txt` 校验 + 原子替换/回滚/崩溃自愈、`update_check.mode`（`auto|notify|off`）与 `restart_required` → 一次性 `just_upgraded` 通知闭环
- [x] **远端关联插件安全自动升级与 Web 看板策略开关（PR #242）**：远端 `plugin_registry.update_plugin()` 双 SHA-256 更新（严格拦截提权与撤回插件）、独立退避与核心+插件合并提示，以及 `scripts/ui.py` 纯 DOM/严格 CSP 自动升级开关卡片（`POST /api/update/prefs`）

---

## 已交付 · v2.4.0 —「可选原生 `ao-exec` 限域写护栏」✅

- [x] **可选原生 `ao-exec` 限域写护栏（`#80`，PR #244）**：显式 `--include-exec` 编译（Cursor / Claude Code / Codex，强制 `--hook-profile full`）、强制 `Owned files:` 白名单 + 并发重叠拦截、按 `agent_id` 的 Layer-2 `PreToolUse` 路径与验证 Shell 硬约束（防软链逃逸/壳包装器/环境变量注入/嵌套卸载）以及懒加载 `snapshot.py` Layer-3 `SubagentStop`/`PostToolUse` 快照审计

---

## 已交付 · v2.5.0 —「本地看板 13-PorscheChalk 视觉对齐、门户同步与 SSOT CLI 漂移守卫」✅

- [x] **13-PorscheChalk 本地看板、抽屉溢出修复与内置目录回退（`#251`，PR #253）**：对齐深浅色板、建筑网格、胭脂红复选框与 `ao•` 品牌标记；消除 `#detail-drawer` 横向溢出；插件中心只读回退 `registry/dist/index.json`；刷新脱敏中英截图
- [x] **门户市场 KPI/文案对齐、Landing v2.4+ 亮点与跨页导航/主题同步（`#250`，PR #254）**：官方插件数 10 与动态角色数 12，清除过期 `M3+` / `provider: "none"` 文案，落地页卡片 `07`、桌面+移动 Plugins 导航，统一 `starlight-theme` ↔ `ao-theme`
- [x] **CLI 参考对齐、`offload.py ui` 端口 `8765` 文档、8 场景侧栏与机械漂移守卫（`#249`，PR #252）**：文档化 `http://127.0.0.1:8765` 与 `--host`/`--port`/`--cwd`/`--no-open`，移除臆造参数，侧栏与双语 README 同步全部 8 个场景，并加入 AST/loader 漂移守卫测试

---

## 已交付 · v2.6.0 —「本地 Web 看板 v2 全面重构」✅

- [x] **4 标签信息架构、真分页、差异轮询与无障碍闭环（`#256`，PR #257）**：`127.0.0.1:8765` 拆为「概览 / 任务与流水 / 插件中心 / 系统与接入」四视图，接入 15 条/页真分页与 `total_events`、`.pill-group` 间距、结构化路由池卡片、翠绿/灰 Toggle Switch、两击确认与 Toast、抽屉 Tab 焦点闭环及全量中英对齐

---

## 已交付 · v2.7.0 —「本地看板组件级精修与全局 Tooltip」✅

- [x] **纯 CSS 进度条、自定义下拉菜单、插件分类 Chips 与全局去晦涩 Tooltip（`#259`，PR #260）**：彻底淘汰拉伸 SVG 与原生 `<select>`，统一 `32px` 控件高度与单行表格、插件分类 Chips + 3 态预设、inline `<code>`、抽屉复制与全局 `?` 提示

---

## 已交付 · v2.8.0 —「v5 官网重力剧场与单实例自启看板守护」✅

- [x] **Portal v5 Living Gravity Theater（`#268`，PR #269）**：围绕小A（大脑）+ 小O（手脚）双子星重构 `agentoffload.dev` 中英文暗亮双主题官网、插件市场与文档门户
- [x] **单实例自启本地看板守护（`#270`，PR #271）**：支持 `offload.py ui [start|stop|status|on|off]`、持久化 `0600` token 与防重复端口锁

---

## 已交付 · v2.9.0–v2.12.2 —「可视化控制平面、左侧分组壳层与表格统一交互」✅

- [x] **交互式模型路由控制平面与 👍/👎 反馈闭环（`#273`，PR #276）**：`role_pool` 调序/探活、实证评分卡、`route_groups` 卡片与 `<640px` 移动端适配
- [x] **4 文件模块化拆分、离线 SVG 图标与简明/专家双模式（`#279`，PR #280）**：彻底清除 Emoji，`ui_control.py`/`ui_template.py` 严格叶模块约束，3 秒总览 Verdict Hero
- [x] **可折叠左侧分组侧边栏、表格排序分页与免 token 回环入口（`#282`–`#293`，PR #283/#288/#291/#294）**：9 张数据表统一搜索/筛选/SVG 排序、64px 桌面图标轨、手机抽屉与持久化会话 Cookie

---

## 已交付 · v2.13.0–v2.14.1 —「4 通道 SLO 诊断与冲突安全自优化控制平面」✅

- [x] **确定性热路径、Scene Pins 与 4 通道冷路径 SLO（`#296`，PR #297）**：统一评估直连模型与 `group:*` 虚拟路由组的 `safety`/`availability`/`contract`/`integrity` 四通道，支持 `plan_hash` 预览再应用与非破坏性重置水位线
- [x] **冲突安全 `offload.py optimize` 与 `needs_input` 生命周期闭环（`#301`、`#302`，PR #303/#305）**：`notify`/`auto`/`off` 三模式策略、统一 `config.json.lock`、追加式审计日志、三路冲突安全回滚、14 天人工抑制墓碑与 24h 过期 `needs_input` 一键关闭

---

## 已交付 · v3.0.0 —「本地 / 远程双模 Web 控制平面与动态权限门禁」✅

- [x] **双模鉴权与动态 L1/R0 权限锁（`#308`，PR #311）**：严格叶模块 `ui_auth.py`，显式支持 `--lan`/`--tls-cert`/`--public-url`/`--trust-proxy`，高熵密钥 + 无状态 HMAC Cookie + CSRF + `/64` 限流 + 远程写操作强制 `403 remote_privilege_locked` 与递归路径/密钥脱敏
- [x] **全功能配置工作台、6 级只读徽章、只读 Playground A/B 与实时 Doctor（`#309`、`#310`，PR #312/#313）**：隔离只读 A/B 对比、多工作区 `guard_policy.json` 管理、实时 Doctor 面板、仅限 `clarification` 的页面内续跑与插件评分/计费/信任筛选

---

## 已交付 · v3.1.0 —「上游异常归因引擎与防抖动门禁」✅

- [x] **冷路径 5 类概率异常归因（`#278`，PR #315）**：严格叶模块 `routing_attribution.py`（区分网关抖动、额度池限流、疑似静默换模、上游退化与场景能力不匹配），叠加优化器防拉锯门禁、`doctor` 异常体检与远程内部网关哈希脱敏（`gw#`）

---

## 已交付 · v3.2.0 —「双向远程 CLI 对等卸载与生态打磨」✅

- [x] **双向远程 CLI 对等卸载（`#317`，PR #319）**：严格叶模块 `peer_offload.py`，支持 `offload.py serve` 与对称消费端 `backend="remote"` / `peer:<id>`（默认 L1 只读、可选 L2 沙箱补丁、TLS 钉扎、SSRF 防重绑定、每节点配额、不导出任何凭据）
- [x] **Council 可视化 Diff、4 宿主配置生成器、存储清理、`Cmd+K` 与脱敏 ROI SVG 卡（`#318`，PR #320）**：严格叶模块 `ui_polish.py` 全量落地并通过真机 `ego-browser` 多端回归

---

## 已交付 · v3.2.1 —「审计状态根隔离一致化与双语 README/门户全面升级」✅

- [x] **审计状态根隔离与无 HOME 回退一致化（PR #325）**：`audit.resolve_audit_path()` 对齐 `platform_io.default_state_root() / "audit.jsonl"`（响应 `AGENT_OFFLOAD_STATE_ROOT`），并在 `platform_io.default_state_root()` 补齐无 `HOME` 临时目录回退
- [x] **双语 README、门户 SSOT 与 v3.2 配图全面刷新（PR #324）**：新增独立插件系统与市场章节、补齐 v2.3–v3.2 双语说明与 `sync_docs_ssot.py` 动态计数，刷新 4 张脱敏 v3.2 配图
- [x] **代码清理（PR #323）**：移除未用导入并显式标注 `jobs.py` 兼容再导出

## 下一站 · 延迟待办

- [ ] **Mira 插件打包（`#127`，`p2`）**：为 Mira 工作区分发打包 `agent-offload`
- [ ] **原生 MCP Tasks 桥（`#11`，`p2`）**：待主流宿主 GA 后将文件型异步任务桥接至 `io.modelcontextprotocol/tasks`

---

## 反路线图（明确不做）

为保持快速、可审计、在任意 harness 上即装即用，我们**故意不做**：

- 第三方 Python/Node 运行时依赖（核心保持 100% 标准库）
- 7×24 常驻聊天机器人/外部编排守护进程、systemd 监督或 cron/心跳调度（注：`offload.py ui` 默认为轻量本机 `127.0.0.1:8765` 单实例面板并支持显式远程鉴权，而所有 CLI/MCP/Tier-2 插件手脚均严格为短生命周期单轮子进程）
- IM/聊天桥（WhatsApp / Telegram / Slack / 微信网关）
- 按会话 Docker / 安全 VM 沙箱
- 向量数据库或云同步记忆仓

---

## 自迭代（RSI）开发协议

本项目用自身开发自身。直接改正在使用的插件检出，可能让半成品的 `pre_tool_guard.py` 或 `offload.py` 打断当前工具，且运行中的 stdio MCP 会一直持有旧字节码。

**始终使用蓝绿 worktree：**

1. **让 `main` 永久保持绿色：** 活动插件符号链接指向干净的 `main`，飞行中不要改它。
2. **在隔离 worktree 中开发：** `git worktree add ../agent-offload-dev -b feat/<milestone>`，用稳定的 `agent-offload` 在其中编辑、测试、`review-diff`。
3. **原子晋升：** 仅当 `python3 -m unittest discover -s tests -v`、`review-diff` 与实机冒烟通过后，勾选 `ROADMAP.md`、合并并推送 `main`、删除 worktree，并重启宿主 MCP。
