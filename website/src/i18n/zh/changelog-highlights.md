# 版本亮点

自 `agent-offload` 公开发布以来的浓缩变更。完整记录见英文 `CHANGELOG.md`。版本号遵循语义化版本。

## v3.4.2 — 2027-01-02

**补丁版本：修复 `sessions policy` CLI 缺失导入与 Grok 备份正文完整捕获（PR #339、#340）**

- **修复 `offload.py sessions policy` 保存报错（PR #340）**：真机 CLI 闭环抓出 `save_user_config` 未导入导致的 `NameError`，已补齐导入并新增真实子进程 CLI 回归测试。
- **补全本地备份输出正文与 `grok export` 兜底（PR #340）**：即使默认关闭自动清理，任务完成时仍会按 `backup_before_delete` 留存轻量可读备份；对手动或历史未托管 Grok 会话执行清理前自动调官方 `grok export` 抓取完整 Markdown 对话。
- **官方插件目录同步（PR #339）**：同步官方插件仓库 `v0.5.0` 目录更新。

## v3.4.1 — 2027-01-02

**补丁版本：子代理会话备份抽屉修复与中英文 Tooltips/样式打磨（PR #337）**

- **修复查看备份抽屉静默失败（PR #337）**：真机 `ego-browser` E2E 闭环定位并修复 `openSessionBackupDrawer()` 误调不存在函数 `openDrawer()` 的缺陷（改为 `drawerState = ...; showDrawer();`），同步新增静态回归测试锁死防复发。
- **Web UI Tooltips 与中文化打磨（PR #337）**：补齐中文界面 `自动清理：已开/关` 与 `存留中 · 已备份` 统计文案，将注意事项 Tips 拆分为 3 条清晰要点，统一深色下拉框/输入框样式，并为全部行操作按钮补充悬停提示及永久删备份二次确认。

## v3.4.0 — 2027-01-02

**功能版本：子代理会话自动清理、SQLite 7 天本地备份、非黑盒回执与 Web UI 透明控制（`#334`；PR #335）**

- **子代理会话台账与 SQLite 7 天压缩备份（PR #335）**：新增零依赖严格叶模块 `scripts/session_hygiene.py`，用 `STATE_DIR/sessions.db`（WAL、`0600`）+ `session-backups/*.json.gz` 本地留存 AO 自建子代理会话与备份（默认保留 7 天自动过期，支持单条固定永不过期）。
- **默认关闭的可选自动清理 + 5 条硬门禁（PR #335）**：`session_hygiene.auto_cleanup` 默认关闭，开启后默认走「冷却 10 分钟后清理（保追问与 270s KV 缓存）」，亦可选立即清理；硬性拒绝误删用户 `--session-id`、运行中、`needs_input`、报错/脏现场、热缓存租约（fail-closed）及侧边栏人工续聊接管会话；为 `grok` 预分配 `-s <uuid>`，并仅调用官方删除/导出/导入命令（OpenCode/Pi 支持无损还原，Grok 等支持网页回看与一键复制上下文续聊）。
- **绝不黑盒的对话回执与 `offload.py sessions` CLI（PR #335）**：`⚡ AO:` 回执与下方提示行显式告知子代理会话去向（存留 / 10 分钟后清理 / 已清理并备份 7 天）及 Web UI 开关入口（多子代理自动汇总为一行）；新增 `offload.py sessions list|show|prune|restore|pin|unpin|policy`。
- **Web UI 全透明开关、详细中英文 Tooltips 与会话全景台（PR #335）**：`System` 页新增子代理会话清理设置卡（每项均配清晰中英文 `?` Tooltip 与注意事项 Tips 卡）；`Activity` 页新增「子代理会话」视图（存留中 / 冷却倒计时 / 已清理·已备份 / 已固定 / 历史遗留扫描），全部 `/api/sessions/*` 路由锁定 `local_only` 并在远程视图脱敏隐藏。

## v3.3.0 — 2027-01-02

**功能版本：官方插件目录自动同步、SemVer/回滚更新引擎加固与本地 Web UI 一键安全更新（`#329`、`#331`；PR #327、#328、#330、#332）**

- **官方插件目录自动同步与混合风控门禁（PR #330）**：新增纯标准库 `scripts/sync_official_plugins.py` 与 `.github/workflows/sync-official-plugins.yml`（支持插件仓发版 `repository_dispatch` 实时触发与 6 小时定时兜底），下载并独立重算 `archive_sha256` 与 `tree_sha256`，仅纯安全补丁允许自动合并，新插件/新增权限/破坏性变更/`yanked_security` 强制人工审核；同步纳入 `official/grok-bot@0.2.0`（含 `breaking` 与 `auth_migration` 提示）。
- **插件更新引擎加固与单代代码回滚（PR #330）**：修复安全撤回（yank）OR 判定逻辑，新增 SemVer 防降级与跳过预发版、`breaking_blocked`、`--expected-sha256` 哈希锁定、`offload.py plugin check|pin|rollback`（哈希校验单代代码回滚并自动锁定版本）与 `offload.py show` 零联网一行更新提示。
- **本地 Web UI 一键安全更新与 Diff 审查抽屉（PR #332）**：仅本机回环开放 `/api/plugins/update|check-updates|pin|rollback`（硬编码禁止 HTTP 提权与破坏性更新，保留 `install|rm` 仅终端执行）；新增 Plugins 侧栏红点角标、一键安全更新、权限与破坏性变更 Diff 抽屉（附锁定哈希终端命令一键复制）、版本锁定、代码回滚与更新后重登提醒。
- **文档站整理（PR #327、#328）**：公开门户移除内部 Roadmap 入口改指 GitHub，并同步双语跨仓链接。

## v3.2.1 — 2027-01-02

**补丁版本：审计路径状态根隔离修复、双语 README 与插件系统全面升级及门户配图刷新（PR #323、#324、#325）**

- **审计日志状态根隔离与无 HOME 回退一致化（PR #325）**：`audit.resolve_audit_path()` 改为复用 `platform_io.default_state_root() / "audit.jsonl"`，与 `budget.resolve_budget_path()` 一致响应 `AGENT_OFFLOAD_STATE_ROOT` 并处理空白覆盖值与 `str` 参数；同时在 `platform_io.default_state_root()` 补齐与 `backends.default_state_root()` 一致的无 `HOME` 临时目录回退，避免审计与预算账本分叉。
- **双语 README、门户 SSOT 与 v3.2 配图全面刷新（PR #324）**：新增「插件系统与插件市场」独立章节（33 个注册插件、4 轴扩展模型、Tier-2 `stdio-rpc` 诚实安全边界、`needs_input` 人工审批续跑、多角色审查委员会与开发套件），全面补齐双模 Web 控制平面、双向远程 Peer 卸载、上游异常归因与 `optimize`、原生 `ao-exec` 与后台自动升级说明；`sync_docs_ssot.py` 改为动态读取注册表插件总数，并刷新 4 张脱敏 v3.2 配图。
- **代码清理（PR #323）**：移除未用导入并显式标注 `jobs.py` 兼容再导出。

## v3.2.0 — 2027-01-01

**功能版本：跨机双向远程 CLI 对等卸载（Peer Offload）与 Web 看板生态打磨（`#317`、`#318`；PR #319、#320）**

- **双向远程 CLI 对等卸载（`#317`，PR #319）**：新增严格叶模块 `peer_offload.py`（零第三方依赖），支持显式 `offload.py serve`（SHA-256 恒定时间鉴权 + `AuthRateLimiter`、`X-AO-Peer-Hop` 与线程级跨节点防环、场景能力白名单、子进程环境变量清洗、L2 沙箱后端白名单与严格 `git diff` 越权/符号链接拦截、旗舰模型硬拦、原子 `peer_quota.json` 日/分钟配额预扣）与对称消费端 `backend="remote"` / `peer:<id>`（仅环境变量 `token_env`、TLS 证书指纹固定、建连后 `getpeername()` 防 DNS 重绑定 SSRF、响应密钥脱敏、原生接入 `role_pool`/`routing_scores`/故障回退与 Web UI Peer 探活卡片），不修改 23 个内置插件契约且将 `runner.py` CRLF 体积压缩至 `127,855 B`。
- **Web 看板生态打磨（`#318`，PR #320）**：新增严格叶模块 `ui_polish.py` 并落地 4 项高频能力——① **多模型 Council 并排 Visual Diff**（`council.py` 写入不重复计数的 `event="council"` 审计摘要，抽屉并排对比各评审模型结论/严重级别/分歧）；② **4 宿主实时状态与交互式 `init-host` 命令生成器**（只读检查 Antigravity / Claude Code / Codex / Cursor 钩子与漂移状态）；③ **存储清理、脱敏配置导出与安全备份恢复**（`POST /api/storage/cleanup` 保护活跃任务与 `prompt_cache` 租约且拒符号链接，`GET /api/config/export` 白名单剥离 `custom.cmd`/`peers.clients`/密钥并做远程 `gw#`/`ws#` 脱敏，`POST /api/config/restore-backup` 锚定文件名正则、拦截明文密钥与 `backends.custom` 变更并记入配置锁审计账本）；④ **`Cmd+K`/`Ctrl+K` 键盘命令面板与脱敏矢量 SVG ROI 分享卡片**（零路径/仓库/密钥泄漏、符合 nonce CSP）。并在 `ego-browser` 真机多端实测中定位并修复 2 处 JS 运行期引用错误。

## v3.1.0 — 2027-01-01

**功能版本：上游异常归因引擎、优化器防拉锯门禁与真机浏览器 TestLoop 修复（`#278`，PR #315）**

- **冷路径上游异常归因引擎（`#278`，PR #315）**：新增严格叶模块 `routing_attribution.py`（零热路径开销），基于本地遥测（`audit.jsonl` + 脱敏 `error`/`fallback_reason`、`worker_tokens`、`routing_scores` 冷却与反馈、配置 `base_url`/`quota_pool` 回填）区分 5 类概率性归因（`suspected_network_or_gateway`、`suspected_account_or_quota`、`suspected_model_substitution`、`suspected_upstream_degradation`、`task_capability_mismatch`），配合不重叠基线/近期窗口与 `>=3` 缺陷下限防误报；优化器自动按归因暂缓瞬态网络/同池限流切模、拦截故障网关备选、对疑似换模强制人工确认并把「任务超纲」严格限定在单重型场景（保护轻量场景与 MCP 165s 契约）；同步接入 `doctor`、`inventory --json`、远程内网/IPv6 网关哈希脱敏与 Web 看板概览/SLO 徽标。
- **真机浏览器 TestLoop 修复（PR #315）**：在 `ego-browser` 多视口双模实测中定位并修复 3 项前端缺陷——Playground 读取 `snap.role_pool`、Doctor 面板兼容大写 `PASS`/`WARN`/`FAIL` 图标与远程侧栏 `Remote · Guarded` 徽章同步。

## v3.0.0 — 2027-01-01

**大版本发布：本地/远端双模 Web UI 动态权限门禁与全量可视化配置中心（`#308`、`#309`、`#310`；PR #311–#313）**

- **本地/远端双模 Web UI 与动态权限门禁（`#308`，PR #311）**：新增严格叶模块 `ui_auth.py`，默认保持本机 `127.0.0.1` 零侵入；显式支持 `--lan`、`--tls-cert`/`--tls-key`（TLS >= 1.2 + 证书 SHA-256 固定校验）、`--public-url`/`AGENT_OFFLOAD_WEB_URL`、`--trust-proxy`、`--allow-host` 及高熵 `AGENT_OFFLOAD_WEB_KEY` / `offload.py ui rotate-key` 即时轮换失效；实现不可伪造的 `local` / `remote` 分类、无状态 HMAC 远程 Cookie + 派生 CSRF + 防链接预览机器人 5 分钟 `?ticket=` 引导链接、IPv6 `/64` 防爆破限流、声明式 `ENDPOINT_POLICY` 远程高风险门禁（403 自动锁定主机/后端/护栏配置）与递归键值路径/密钥脱敏。
- **全量配置工作台、6 级 RO 护栏徽章与隔离 Playground A/B（`#309`，PR #312）**：新增叶模块 `ui_workbench.py`，提供 API（仅环境变量密钥、拒绝明文 `api_key`）与 ACP 后端可视化配置（`custom` 保持 CLI 专属防 RCE）、多工作区 `guard_policy.json` 与免检 Glob 编辑器（补齐 `guard_policy.json.lock` 并发锁）、防卡死/冷却/预算上限编辑器、后端表 6 级只读护栏矩阵徽章，以及基于隔离空目录 + 原子预算预占 + 远程纯 HTTP `api` 限制的只读 Playground A/B 对比。
- **实时 Doctor 面板、`clarification` 网页续跑、插件评分筛选与 Update Snooze（`#310`，PR #313）**：新增单飞缓存防击穿的 `GET /api/doctor` 系统体检卡片、`POST /api/jobs/{id}/resume`（仅允许 `clarification`，`approval`/`auth_login`/`captcha` 永久 403 仅限终端 TTY，远程再锁只读非外网父任务）、插件 Billing/Trust 筛选芯片与校验过的 GitHub Discussions Layer-2 评分，以及 `POST /api/update/snooze` 版本暂缓提醒。

## v2.14.1 — 2027-01-01

**补丁版本：修复已续跑 `needs_input` 父任务落入「失败与已停止」筛选页（PR #305）**

- **TestLoop 实测回归修复（PR #305）**：将 `renderJobs()` 的「失败与已停止」筛选改为显式白名单匹配（仅含 `failed`、`interrupted` 与非关闭来源的 `stopped`），避免已续跑成功的 `needs_input` 父任务被误归类为失败任务。

## v2.14.0 — 2027-01-01

**功能版本：冲突安全的自动优化控制面、Agent 内直操闭环与异步任务「幽灵角标」根治（`#301`、`#302`，PR #303）**

- **Agent 内直操与三态自动优化策略（`#301`，PR #303）**：新增叶模块 `routing_optimizer.py` 与 `offload.py optimize` CLI（`--plan / --apply / --history / --rollback / --mode / --dismiss / --reenable`）；推出 `notify（默认）| auto（可选）| off` 三态模式，内置显式计费档位门禁（拒绝未知或免费/订阅静默切按量付费 API）、不可伪造的 TTY/AI 权限分级（非交互式 AI 禁 `--force` 回滚与擅开 `auto`），并复用单行节流机制将提醒或自动优化回执挂入 `⚡ AO:` 尾行。
- **统一配置锁、网页留痕与键级三方冲突安全回滚（`#301`，PR #303）**：统一网页/CLI/调优共用 `config.json.lock` 并支持同线程安全重入；所有优化/固定/回滚写入追加式账本 `optimization_history.jsonl`，网页新增首页冷静留痕横幅、模型页「优化变更历史与回滚」卡片、三方冲突解决抽屉（原值 / 自动写入 / 当前值，支持「保留当前值仅回滚无冲突项」或「强制恢复原值」）以及设置页三态开关；人工回滚、取消固定或手工修改配置自动写入 14 天防拉锯保护墓碑。
- **异步任务 `needs_input` 生命周期与「任务流水 `1` 幽灵角标」根治（`#302`，PR #303）**：修复历史/已续跑 `needs_input` 任务永不退出活动角标且无法关闭的五层根因——兼容老格式 `+0800` 时间戳与 24 小时过期衰减，新增 `dismiss_job()` / `dismiss_stale_jobs()`、`offload.py cancel --stale` 以及网页一键「关闭 / 一键清理过期」按钮，全量迁移侧栏角标、概览告警与任务抽屉判定逻辑。

## v2.13.1 — 2026-12-31

**补丁版本：修复快照刷新重置 `确定性` 调度状态与角色池健康徽标排序（PR #299）**

- **E2E 实测回归修复（PR #299）**：修复 `ui_snapshot.py` 将已持久化的 `quality_demotion="off"` 折回 `"warn"` 导致前端「确定性(推荐)」按钮回弹的问题；角色池卡片 SLO 徽标按所属池过滤且将已验证 `健康` 排在 `预热中` 之前，避免少量预热场景盖住 30 次健康运行。

## v2.13.0 — 2026-12-31

**功能版本：确定性热路径调度、四通道契约 SLO 诊断与真实「诊断与修复」控制面（`#296`，PR #297）**

- **确定性热路径与场景固定 Pin（`#296`，PR #297）**：正式接线 `routing_pins.<scene>` 前置调度（保留池内备选防单点、免受重排与降级干扰）；委托路由组（`group:*`，如 Magpie 路由组）永不被旧版 Beta 分数静默降级；新增声明式 `timeouts` 与 `route_groups.<id>.min_timeout_sec` 超时配置。
- **四通道冷路径 SLO 引擎与无损身份（`#296`，PR #297）**：新增 `routing_health.py` 与 `routing_slos.py`，基于 `audit.jsonl` 尾部与 `.1` 轮转续读统一评估单模型与路由组的四条正交通道（`安全拦截 / 传输可用性 / 传输感知的同步时间契约（区分 MCP 165s 硬顶）/ 真实执行缺陷`），支持 `group:*` 按 `resolved_model` 下钻与无损 `reset_after_ts` 窗口重置；`make_target_key` 与模糊定价前缀彻底脱钩，根治 `kimi-k2.7-code` 撞 `kimi-k2` 历史烂分。
- **Web UI 全面升级与真实「诊断与修复」（`#296`，PR #297）**：删掉只跳页不改配置的假「智能优化」，上线 `GET /api/optimize/plan` + `POST /api/optimize/apply` 预览→确认应用抽屉（单锁 `plan_hash` 防竞态、`.bak` 自动备份持久化）；首页结论卡按主力和归属场景严格分级、简版意图卡与专家四通道 SLO 诊断表全面展示真实指标与场景 Pin 管理。

## v2.12.2 — 2026-12-31

**补丁版本：本机回环直开面板免 403 与持久化会话 Cookie（`#293`，PR #294）**

- **本机免 403 直开与持久化 Cookie（`#293`，PR #294）**：本机 `127.0.0.1` / `localhost` / `::1` 直接访问 `GET /`（且非 `Sec-Fetch-Site: cross-site`、非错误显式 `?token=`）自动放行并种下 1 年有效期的 `HttpOnly; SameSite=Strict` 持久化 Cookie，彻底解决重启浏览器或点击裸书签反复 403 的问题；非本机/局域网访问、跨站请求、DNS Rebinding 及全部 `/api/*` 读写鉴权与 CSRF/Origin 校验保持严格拦截不变。

## v2.12.1 — 2026-12-31

**补丁版本：Web UI 移动端抽屉/溢出修复、后端与场景全面中文化及细节打磨（`#290`，PR #291）**

- **P0 交互与响应式修复**：修复桌面折叠 64px 窄轨后移动端汉堡抽屉无文字/无关闭按钮的问题；后端表接入 `.mobile-cards` 消除 390px/420px 横向溢出 77–107px；专家模式已开启时自动隐藏「在专家模式调整」按钮，简单模式点击平滑滚动定位。
- **P1 中文化与排版修复**：补齐 `acp` 冷启动说明并中文化全部 10 个 CLI 后端说明；场景目录补全 8 个内置场景中英文描述与本地化标签；修复 1440px 执行流水最右 `说明` 列硬切与移动端卡片截断错位；消除 KPI 折行孤立 `·`；统一移动端底栏顺序并在概览/流水页直接提供 `今天 / 7 天 / 全部` 切换条。
- **P2 体验打磨**：移除设置页遗留 `完成` 按钮并新增状态目录复制按钮；详情抽屉标题动态展示上下文并为各轮耗时图增加轮次/均值/峰值摘要；分离 `执行日志` 入口、清理模型页游离滑块图标与重复只读池卡、补齐低样本评分提示与英文单复数。

## v2.12.0 — 2026-12-31

**功能版本：修复 3 秒轮询吃掉重置确认与历史模型霸屏、主题/中英文移至顶栏与 64px 折叠轨微角标、全站表格统一搜索筛选与点击表头排序（`#285`、`#286`、`#287`）**

- **核心功能可靠性修复（`#285`，PR #288）**：彻底修复模型评分表「重置」二次确认在 3 秒衰减轮询下被 DOM 重建抹掉的问题（JS 持久武装态 + 确认期暂停轮询 + 单调 `refreshSeq` 防旧轮询乱序覆写）；概览结论卡与侧栏角标仅对活跃 `role_pool` 目标告警，不再被已停用历史模型（如旧版 `kimi-k2`）污染。
- **顶栏语言/主题与 64px 折叠轨微角标打磨（`#286`，PR #288）**：将主题与 `中文 / EN` 移回右上顶栏（展开、折叠轨与平板全时段可用）；折叠轨角标升级为右上角 `14×14px` 精致微标，图标严格居中不再挤歪。
- **全站 9 张数据表统一筛选与点击表头排序（`#287`，PR #288）**：全量事件、任务链、异步任务、按场景、模型评分榜（新增搜索/活跃池筛选/分页）、表现横评、插件中心、场景目录与后端列表均支持点击表头升降序（SVG 矢量箭头、3 秒轮询不丢失）与搜索筛选，并清理任务链无效筛选器。

## v2.11.0 — 2026-12-31

**功能版本：可扩展左分组侧栏 App Shell、严格 8px 间距体系与移动端滑入导航抽屉（`#282`）**

- **左分组侧栏大架构（`#282`，PR #283）**：从横向顶栏切换升级为 `236px` 左侧分组侧边栏（`工作台 / 模型与路由 / 扩展与能力 / 系统`），支持桌面一键收起为 `64px` 图标轨、平板（`721–1023px`）自动折叠图标轨，以及手机/IDE 窄窗（`<=720px`）的 `52px` 单行顶栏 + 滑入全量抽屉 + 固定 4-Tab 底栏，为后续自动调优、远程访问与跨机节点预留清晰骨架。
- **严格 8px 空间节奏与对齐修复（`#282`，PR #283）**：引入 `--space-1..7` 间距变量，统一由父容器 `gap: 20px` 控制卡片间距（消除 30px 双重边距与 0px 贴边）、顶栏与正文严格对齐 `1180px` 中轴、修复「专家模式」开关滑块与平板 2×2 KPI 排版。

## v2.10.0 — 2026-12-31

**功能版本：「简约而不简单」本地控制面重构 — 4 模块拆分、4 主 Tab + 齿轮设置抽屉、模型简单/专家双模、0 Emoji 离线 SVG 图标系统与 `<=720px` 窄屏适配（`#279`）**

- **4 模块扁平拆分与 0 Emoji SVG Iconfont（`#279`，PR #280）**：将 6,557 行 `scripts/ui.py` 拆分为 `ui.py / ui_snapshot.py / ui_control.py / ui_template.py` 四个零依赖同级模块；全站清零 Emoji，替换为离线 CSP 安全内联 SVG 矢量图标集（`stroke="currentColor"`）并接入单测门禁。
- **3 秒看懂概览 + 4 主 Tab 与顶栏齿轮设置（`#279`，PR #280）**：主导航精简为 `概览 / 模型 / 流水 / 插件`，低频系统配置收进顶栏齿轮入口（兼容 `?tab=system`）；概览压成「唯一顶部结论卡 + 4 张核心 KPI + 最近流水」，不再信息过载。
- **模型页「简单/专家」双模与 `<=720px` 手机/IDE 窄侧栏（`#279`，PR #280）**：默认只呈现 3 张人话意图卡（真实双行展示同池场景分化、常驻测速与唯一「智能优化」入口），打开「专家模式」按需展开完整调序、评分榜、网关组与多维横评；窄屏断点扩至 `<=720px` 一并覆盖 390px 手机与 420px IDE 侧栏（实测 0 水平溢出）。

## v2.9.0 — 2026-12-31

**功能版本：本地 Web UI 交互式控制面（切模型 / 测速 / 👍👎 打分闭环 / 评分榜）与移动端及窄侧栏重构（`#273`）**

- **5-Tab 交互控制面与北极星观测（`#273`，PR #276）**：本地 `127.0.0.1:8765` 仪表盘升级为 `概览 / 模型与路由 / 任务与流水 / 插件中心 / 系统与接入` 5-Tab 结构；概览页新增顶部「需要你处理」行动建议条（模型退化、单点故障、预算预警、暂停任务直达处理）、主脑直读占比 KPI、`按模型 / 按仓库` 表现横评与新手 3 步冷启动引导；插件中心新增「场景目录」子视图。
- **模型切换工作台 + 👍/👎 打分闭环（`#273`，PR #276）**：新增 `Models` 主页，支持 `worker / review_pool / fast` 池一键设为主力、上下调序、扫描绑定廉价模型、2 秒测速探活、`quality_demotion` 自动降级切换、模型经验评分榜（退化/信任/熔断筛选、解除熔断、二次确认重置）与路由网关组卡片；活动抽屉新增 👍/👎 人工打分条并实时刷新 Beta 评分；新增 7 个受本机 CSRF + 文件锁 + 旗舰强拦截保护的 Tier-A 控制接口。
- **移动端与 IDE 窄侧栏重构（`<640px`，`#273`，PR #276）**：新增单行紧凑顶栏、固定 5-Tab 底部导航栏（含安全区）、宽表自动卡片流（`390×844` 零水平溢出）、底部弹层抽屉（Bottom Sheet）与 `>=40px` 触控热区。

## v2.8.0 — 2026-12-31

**功能版本：`agentoffload.dev` v5 全站重塑（首页 / 插件市场 / 文档）+ 本地监控台 v5 与单实例默认自启守护进程（`#268`、`#270`）**

- **官网 v5 Living Gravity Theater 全站升级（`#268`，PR #269）**：围绕 **小A（主脑）+ 小O（卸载手脚）** 双主角重构首页、插件市场与 Starlight 文档站——首屏 100svh 物理重力网与 60fps 弹簧剧场、三档响应式布局（宽屏 / 820–1079px 半屏双列 / `<820px` 移动端方案 A）、双主题语义色板、Scheme A1 跨屏抛物线跃迁、4 幕实景剧场、交互式 01/02 架构区与 3D 生态轨道，并统一插件市场顶栏抽屉与文档站明暗持久化同步。
- **本地审计监控台 v5 + 默认自启单实例服务（`#270`，PR #271）**：`offload.py ui` 全面对齐官网 v5 视觉底座与四色语义，新增顶部实时脉搏条、场景行一键钻取流水与分色插件徽标；新增默认自启的单实例后台守护进程（`ui.auto_start=true`、默认常驻 `idle_shutdown_min=0`，`0600` 持久化 Token + `ui_daemon.json` 锁探活防重复占端口），支持 `offload.py ui start|stop|status|on|off` 与网页「本地监控服务」卡片开关及一键停止。

## v2.7.2 — 2026-12-30

**补丁版本：官网首页浅/暗色对比度、移动端导航与卡片溢出、七大护栏文案及排版全面修复（`#263`）**

- **浅色/暗色可读性与防闪修复（`#263`，PR #266）**：为深底终端与代码块引入独立 `--term-*` 高对比度色板并移除 `#insReceipt` 行内覆写，彻底解决浅色模式黑底黑字；拆分正文强调色 `--accent-text` 与实底按钮 `--accent`，提升 `--fg-dim` 与 Beta 灰区胶囊对比度（`G-trusted` 对齐翠绿节点），并在 `<head>` 增加阻塞式主题初始化脚本消除浅色首屏闪烁。
- **移动端导航、自适应卡片与动效对齐（`#263`，PR #266）**：护栏卡片改用自适应最小高度并补齐 390px 单行顶栏与 `<=880px` 抽屉菜单；同步中英文「七个代码级硬核护栏」标题、`1/7` 初始进度条与桌面端边缘渐隐引导；修复 Fig. 4 基准卡文字折行撞车、Fig. 1 紫色回流线居中完结、Hero 打字光标跟随及 Safari FAQ 箭头细节。

## v2.7.1 — 2026-12-30

**补丁版本：本地看板 Favicon 路由、官网同款几何 `ao` SVG 徽标、深浅色滚动条与细节对齐（`#262`）**

- **Favicon 与品牌视觉细节补齐（`#262`，PR #264）**：新增带 `sandbox` CSP 的 `/favicon.svg` 与 `/favicon.ico` 路由及动态 `theme-color`；顶栏换上官网同款几何 `ao` SVG Logo、磨砂玻璃底栏（`backdrop-filter: blur(16px)`）与红调版本胶囊；启用 `color-scheme: dark|light` 及细滚动条、中英动态标签页 `<title>`、安全拦截原因人话化、绿点实时刷新指示与 1360px 流水表零横向滚动。

## v2.7.0 — 2026-12-30

**次版本：本地看板组件级精修与全局去晦涩 + Tooltip 体系（纯 CSS 进度条、自定义 Popover 菜单、插件分类 Chips、统一 32px 控件与全局问号提示，`#259`，核心 100% 纯标准库）**

- **核心组件全面重做（`#259`，PR #260）**：以纯 CSS `.bar-track`/`.bar-fill` 彻底替换横向拉伸变形的 SVG 进度条；自建零依赖深/浅色自定义 Popover 下拉菜单（清晰右侧箭头区、勾选标识、键盘导航与 `Esc` 归还焦点、可重复打开同一条 Trace）；插件分类升级为带实时计数的 Filter Chips、预设改为 3 态分段控制；全站控件统一 `--ctrl-h: 32px` 标尺与单行表格排版；修复空告警壳、原始反引号渲染为 `<code>`、系统页代码盒内嵌复制、抽屉一键复制与折叠 JSON 以及窄屏非粘性顶栏。
- **全局去晦涩文案与无障碍 Tooltip（`#259`，PR #260）**：把「场景归因漏斗 / 已屏蔽 / 无遥测 / 空转 / 角色路由池」改写为直观易懂的日常表达，并为全部 KPI、表头与系统控件配上自动避边、动态 `aria-describedby` 且防轮询打断的 `?` 悬浮提示。

## v2.6.0 — 2026-12-30

**次版本：本地 Web 看板 v2 全面重构（4 标签信息架构、真分页、无闪烁差异轮询、Chip/JSON 布局修复与完整双语，`#256`，核心 100% 纯标准库）**

- **4 标签重构与零开发者编号（`#256`，PR #257）**：告别 8.5 屏大杂烩与 `2./2b./3./4a./4b.` 编号，拆分为「概览 / 任务与流水 / 插件中心 / 系统与接入」四视图；首屏压缩至 ~1.4 屏，护栏 KPI 仅示 Top 2 并可一键跳至护栏拦截流水，插件页改用语义化翠绿/灰 Toggle Switch 并支持搜索、类型筛选与预设二次确认，系统页结构化展示 `worker_pool`/`review_pool`/`fast_pool` 并将原始 JSON 收进折叠面板。
- **15 条/页真分页、差异轮询与无障碍闭环（`#256`，PR #257）**：快照默认提升至 500 条并返回 `total_events`，全面接入 15 条/页真分页与 URL 状态同步；通过 `.pill-group` / `.chain-flow` 与 `min-width: 0` 彻底清零 Chip 上下贴死与底部 JSON 穿模；实现细粒度 diff 轮询（输入/划词自动延后重绘）、全局 Toast 反馈、重置两击确认、复制按钮原文恢复、抽屉动态 `aria-modal` 与 Tab 焦点闭环，并刷新脱敏双语截图。

## v2.5.0 — 2026-12-30

**次版本：本地看板 13-PorscheChalk 视觉对齐、抽屉溢出修复、门户市场/主题同步与 SSOT CLI 漂移守卫（`#249`、`#250`、`#251`，核心 100% 纯标准库）**

- **13-PorscheChalk 本地 Web 看板、抽屉溢出修复与内置目录回退（`scripts/ui.py`、`tests/test_ui.py`、`docs/assets/dashboard*.png`，`#251`，PR #253）**：对齐深/浅色板（`#131314`/`#eae8e1`/`#c8102e` + WCAG AA `--accent-fg: #ff6b7a`）、建筑网格、胭脂红复选框强调与 `ao•` 品牌标记至官方门户（100% 标准库、零外部资源、严格 nonce CSP）；消除 `#detail-drawer` 横向溢出（`overflow-x: clip` + `visibility: hidden`）；插件中心增加只读内置 `registry/dist/index.json` 回退；刷新脱敏中英看板截图。
- **门户市场 KPI/文案对齐、Landing v2.4+ 亮点与跨页导航/主题同步（`website/`、`scripts/sync_docs_ssot.py`，`#250`，PR #254）**：用实时官方插件数（10）与动态 SSOT 角色数（12）替换过期的 `0` 计划 KPI，清除已上线 `github-discussions` 评分仍残留的 `M3+` 与 `provider: "none"` 文案，在 `LandingPage.astro` 增加卡片 `07`（插件微内核与角色），为桌面与移动 Starlight `CustomHeader.astro` 增加 Plugins 导航，并在全部门户页面统一 `starlight-theme`（保留 Auto `""`）↔ `ao-theme`。
- **CLI 参考对齐、`offload.py ui` 端口 `8765` 文档、8 场景侧栏与机械漂移守卫（`scripts/sync_docs_ssot.py`、`website/astro.config.mjs`、`README*.md`、`tests/test_portal.py`，`#249`，PR #252）**：文档化 `http://127.0.0.1:8765` 与 `--host`/`--port`/`--cwd`/`--no-open`，移除臆造参数（`--30d`/`--daily-usd`/`--session-usd`），补齐 v2.x 子命令（`plugin`、`resume`、`catalog`、`update` 自动升级参数、显式 `start` 参数），将 Starlight 侧栏与双语 README 同步至全部 8 个场景（`ux-ui-review`），并新增 AST/loader 漂移守卫测试。

## v2.4.1 — 2026-12-30

**补丁版本：`independent-plan` 场景新增 `Implicit Decisions` 隐性决策清单要求（`#247`）**

- **隐性决策清单与双语门户同步（`#247`，PR #246）**：在 `scenes/independent-plan.md` 中要求独立规划者列出提示词未明说但自行拍板的设计/默认选择及被否备选项（无则写 `None`，整体仍计入 4000 字符上限），同步更新中文文档门户 `website/src/i18n/zh/scenes.json`，并在 `tests/test_trust.py` 补充回归断言。

## v2.4.0 — 2026-12-29

**次版本：可选原生 `ao-exec` 限域写护栏（`--include-exec`、Layer-2 `PreToolUse` 路径/验证 Shell 硬约束与 Layer-3 `SubagentStop` 快照审计，`#80`，核心 100% 纯标准库）**

- **显式 `--include-exec` 编译与零信任门禁（`#80`，PR #244）**：`offload.py init-host <cursor|claude-code|codex> --include-exec` 支持按需编译廉价模型限域写子代理 `ao-exec`（强制要求 `--hook-profile full`，硬拒 `subagent-only`、`--no-hooks` 与 `antigravity`）；`verify_native_agent()` 保持所有非 `ao-exec` 子代理严格 `readonly=True`，并核验 `ao-exec` 元数据、SHA-256 与防仓库劫持。
- **Layer-2 `PreToolUse` 路径与验证 Shell 硬拦截（`#80`，PR #244）**：派发强制声明 `Owned files:` 白名单（阻断缺失 `[SCOPED_WRITE_REQUIRED]`、通配符/符号链接逃逸/`.git`/敏感凭证 `[SCOPED_WRITE_VIOLATION]` 及并发重叠 `[PARALLEL_WRITE_OVERLAP]`）；按 `agent_id` 租约抢在 subagent 豁免前拦截 `Edit`/`MultiEdit`/`Write`/`StrReplace`/`apply_patch` 越界写入，并将 Shell 锁死在只读与测试/lint 命令（拦截重定向、`bash -c` 等壳包装器、`LD_PRELOAD`/`PYTHONPATH`/`NODE_OPTIONS` 环境变量注入、嵌套 `offload.py` 与 `strict_*.flag` 篡改）。
- **Layer-3 `SubagentStop` / `PostToolUse` 快照审计（`#80`，PR #244）**：懒加载 `snapshot.py`（零启动开销）在派发前与结束时比对磁盘快照，任何越界改动直接标记 `[SCOPED_WRITE_VIOLATION]` 并写入审计日志。

## v2.3.0 — 2026-12-29

**次版本：无感后台自动升级、远端插件安全跟进、低噪音一次性升级提示与本地看板开关（`#128`，核心 100% 纯标准库）**

- **无感后台自动升级引擎（`#128`，PR #241）**：新增严格叶模块 `scripts/auto_upgrade.py` 与跨平台非阻塞锁 `platform_io.try_file_lock`（AST 禁止被 `pre_tool_guard.py` 导入，`runner.py` 0 字节增长）；Git 仓仅在干净默认分支且禁 hooks/rebase 下执行 `git pull --ff-only`，独立/符号链接安装校验 `SHA256SUMS.txt`、连接层对端 IP 防 DNS 重绑定（兼容 Fake-IP TUN）、原子替换 + 回滚 + 中断备份自愈。
- **一次性升级提示与三态模式（`#128`，PR #241）**：新增 `update_check.mode`（`auto|notify|off`，默认 `notify` 完全向后兼容）与 `offload.py update --mode / --apply / --lang`；长驻 MCP 未重启时先合显 `↻ Upgraded vX→vY on disk (restart MCP)` 且不消费，新版本生效后仅提示一次 `✨ Upgraded vX→vY` 并附 changelog 链接。
- **远端关联插件安全自动升级与 Web 看板开关（PR #242）**：扩展 `plugin_registry.update_plugin()` 支持远端官方插件双 SHA-256 更新，遇权限升级（`PrivilegeEscalationError`）或安全撤回（`yanked_security`）严格跳过绝不静默提权；`ui.py` 新增纯 DOM / 严格 nonce CSP 自动升级策略卡（`Auto / Notify / Off` + 关联插件开关 + 终端 `--apply` 一键复制），通过 CSRF/Token 保护的 `POST /api/update/prefs` 持久化配置。

## v2.2.1 — 2026-12-29

**补丁：DNS SSRF 防护与 Fake-IP TUN 兼容、Tarball 路径冲突拦截与评分聚合确定性加固**

- **DNS SSRF 与本地代理兼容（PR #239）**：`plugin_registry.py` 补齐 DNS 尾部根点清理、`*.nip.io`/`*.sslip.io` 等反射域名拦截及 `socket.getaddrinfo` 解析校验，阻断内网/metadata IP；同时精准放行 DNS 侧 RFC 2544 Fake-IP TUN 段（`198.18.0.0/15`，字面量 IP 仍严禁），保障 Clash/Surge/Mihomo 用户远端装插件零中断。
- **Tarball 解压路径冲突防护（PR #239）**：解压前拦截大小写不敏感的文件/目录同名碰撞（`a` + `a/b`），并将落盘 `OSError` 统一映射为 `PluginIntegrityError`。
- **评分聚合确定性与叶模块门禁（PR #239）**：`sync_ratings.py` 按投票时间排序确定 `for_ao_version`、严格校验 `ratings_ref` 前缀、GraphQL 补防重定向与 `10 MiB` 上限，并纳入 `LEAF_MODULES` 与 `pre_tool_guard.py` AST 禁令。

## v2.2.0 — 2026-12-28

**次版本：Wave-2 Personal Agents、独立多引擎搜索、扩展角色包与二层社区评分（M4，核心 100% 纯标准库）**

- **Pre-M4 可行性调研（`#216`，PR #234）**：盘点 Magpie 社区插件，拍板 Wave-2 Personal Agents 与零运维 GitHub Discussions 二层社区评分（Option A）技术路线。
- **Wave-2 Personal Agents 与 Hark 评估（`#217`，收口 `#16`，PR #235）**：在 `agent-offload-plugins@v0.2.0` 发布 `official/gemini-app`（Interactions API）、`official/muse`（Meta Model API）与 `official/pack-free-quota-personal-agents`。
- **独立搜索、4 个扩展角色包与二层社区评分上线（`#218`，PR #237）**：在 `v0.3.0` 发布 `official/websearch` 与 `role-python-core` / `role-security-yagni` / `role-dx-advocate` / `role-deep-research-desk`（注册表升至 33 个插件），并落地 `scripts/sync_ratings.py`（30 天账号门槛 + 单人单票去重）与双语详情页评分入口。

## v2.1.0 — 2026-12-28

**次版本：Tier-2 插件 stdio JSON-RPC 运行时、链接式 `needs_input` 人工确认恢复、插件开发套件与官方插件单仓（M3，核心 100% 纯标准库）**

- **链接式 `needs_input` 恢复流与 TTY 人工确认门禁（`#213`，PR #227）**：新增 `offload.py resume <job_id>` 与 MCP `offload(resume_from_job=...)`（`tools/list` 3,496 < 3,600 字符），对 `approval`/`auth_login`/`captcha` 强制仅限人工 TTY 确认（防 AI 自批），补齐 `validate_action_url` SSRF 防护与 `ui.py` 纯 DOM 琥珀色暂停卡。
- **叶模块 Tier-2 `plugin_rpc.py`、出站防外泄与斜杠安全评分键（`#214`，PR #228）**：严格叶模块 `scripts/plugin_rpc.py` 实现 `env={}` 最小白名单、执行前 `tree_sha256` 校验、命令/解释器 Containment、5 方法 JSON-RPC 2.0 流式泵与 Win32 安全熔断器；新增 `handoff.py` 出站防外泄与防注入胶囊，及 `routing_scores.py` `~` 编码插件评分键。
- **Plugin Dev Kit 与独立官方插件单仓（`#215`，PR #229–#230）**：新增 `plugin scaffold` / `validate --conformance` / `doctor`；发布独立官方单仓 `JazzuLu/agent-offload-plugins@v0.1.0`（含 `official/magpie-bridge` 与 `official/grok-bot`），主仓补齐双 SHA-256 校验的 HTTPS tarball 安全远端安装与 Monorepo `//subdir@sha` 语法，并在双语市场正式上线 `preview`。

## v2.0.0 — 2026-12-27

**主版本：插件微内核、双语插件市场、本地 Plugins Center、薄分发解耦与 8 角色多角色盲审委员会（M1 + M2，100% 标准库、100% 兼容 v1.x）**

- **插件注册表与双端市场（`#207`–`#210`）**：新增严格叶模块 `scripts/plugin_registry.py`（全树 SHA-256 `plugins-lock.json`、执行前校验、`pre_tool_guard.py` 热路径 AST 静默禁令）、28 份规范 `registry/` 插件清单、双语公开插件市场（`/plugins/` 与 `/zh/plugins/`）以及按请求 Nonce CSP 加固的本地 Dashboard Plugins Center。
- **内部薄分发解耦与 `grok` 双处 SSOT 修复（`#211`）**：连接器/宿主元数据与门户兼容矩阵统一由 `registry/plugins/builtin/*.json` 派生；`runner.py` 跨平台（含 Windows CRLF）严格压在 130KB 以内；MCP `backend` 放宽支持 `plugin:<id>` 且 `tools/list` 降至 3,460 字符；补齐 `grok` 只读机制（`--permission-mode plan`）与中英 `OFFLOAD_BACKEND` 文档。
- **8 角色内置角色包与共享轮次多角色 `council.py`（`#212`）**：新增 `scenes/ux-ui-review.md`（`builtin/ux-ui-reviewer`）、`--role` 别名、`builtin/pack-spec-review` 及 `--roles`/`--pack` 多角色并发盲审（单轮次共享计数、硬上限 `max_rounds=2`、严格 `access=read && trust=read` 只读闸门）；并合入 `#202`/`#203`/`#223` 稳定性修复。

## v1.12.1 — 2026-12-22

**补丁：异步 `⚡ AO` 回执、默认本地化 v2、并行突发合并、零结论 `max_rounds` 回滚与门户 v2**

- 异步 `offload.py result`（含 `--json`）补齐与同步 `run` 一致的尾部 `⚡ AO:` 回执；`shell_explore_burst`、`edit_burst`、`l0_drift` 拒绝写入审计（`#151`，PR #152）。
- 裸引用如 `runner.py:42` 在工作区内按文件名有界解析，消除误报 `[UNVERIFIED_PATH]`，同时保留符号链接约束与行号范围检查。
- 取消、零结论超时、空错误与全失败的 council 会回滚 `rounds.json`，不再耗尽 `max_rounds=2`；同一轮并行工具在首次软提醒后合并，避免整批被拒（`#150`，PR #153）。
- 默认回执升为 v2（仍可显式退回 v1），并按 `--lang` 与中日韩内容自动本地化；门户改为 Astro + Starlight + Pagefind，由 `sync_docs_ssot.py` 同步 SSOT（`#148`，PR #149）。

## v1.12.0 — 2026-12-21

**次版本：零依赖双语 GitHub Pages 门户与 CI SSOT 同步**

- 纯 Python 3.10+ 标准库 `build_portal.py` 从仓库 SSOT 生成 10 个确定的中英页面：首页、文档、2×2 与兼容矩阵、变更日志、路线图（`#17`，PR #146）。
- 深/浅色主题、交互式快速开始、可筛选的矩阵与变更日志，以及防 XSS 的 Markdown 渲染；`--check` 失败即关闭。
- OIDC `actions/deploy-pages@v4` 在每次合并 `main` 与 `v*` 标签时发布，不使用 `gh-pages` 分支，也不引入 Node/pip 锁文件（`#18`，PR #146）。
- 四平台 PR 以 `build_portal.py --check` 把门，`.mcpb` 运行时包排除在门户构建之外。站点：`https://jazzulu.github.io/agent-offload/`。

## v1.11.x — 路由智能与 CLI-First 默认

**v1.11.0（2026-12-18）· v1.11.1（2026-12-18）· v1.11.2（2026-12-21）**

- v1.11.0 固化 2×2 路由坐标与反囤积守卫（`classify_shell()`、`shell_explore_burst`、`l0_drift`），并保持 `AGENTS.md` ≤ 2,200 字符（`#130`，PR #133、#134、#136）。
- 14 日衰减 Beta 后验、顶层 `route_groups`（`[FLAGSHIP_LEAK_DETECTED]`）与两类回退；冷路径提供脱敏 `inventory --json` 与 CAS/TTY 门控的 `tune`（`#131`、`#132`，PR #137、#138）。可读本地化 `⚡ AO:` v2 回执默认仍可切回 v1（`#129`，PR #135）。
- v1.11.1 换上当前看板截图并加硬发布门禁，阻止 README / 路线图 / `ui.py` 中的过期版本文案；Windows 粗粒度计时器下用单调标记保证突发重置确定（PR #140）。
- v1.11.2 默认根插件改为 CLI-First：0 个闲置 `mcp_server.py`、0 MCP schema token；MCP 模板挪到 `docs/templates/mcp_config.json`。从 `<= v1.11.1` 升级且仍依赖 MCP 的 Antigravity 用户需自行粘贴 `mcpServers` 并重启（`#142`，PR #144）。

## v1.10.0 — 2026-12-16

**次版本：订阅配额、运行中停滞守卫、归因漏斗与一键卸载**

- 运行中检测连续相同失败（默认 `N=3`）与零进展循环（默认 `M=4`），经 `[STALL_DETECTED: ESCALATE_TO_BRAIN]` 升级，不误伤慢命令与切片读取（`#108`，PR #123）。
- Brain 与 worker 可选 `billing: subscription|free|api`；回执、统计与 Web UI 优先展示被屏蔽 token，并给出非阻塞 `low_roi`（`#109`，PR #124）。
- `offload.py stats --breakdown` 与纯 HTML/CSS/SVG 场景归因漏斗、任务链抽屉（`session_key` / `handoff_from`）（`#110`，PR #125）。
- 一键卸载（`--dry-run` / `--purge` / `--host`，开发检出保护）（`#115`，PR #120）；`init-host` 支持 `--scene-model` 与 `--hook-profile subagent-only`；`runner.py` 拆出三枚叶子模块并设 `130 KB` 上限（`#111`–`#114`）。

## v1.8 – v1.9 — 宿主原子代理与多注册表发布

**v1.8.0 至 v1.9.3（自动更新检查随 v1.8.1 交付）**

- v1.8.0 落地第二支柱：`init-host` 编译只读廉价子代理 `ao-research` / `ao-review-diff`（可选 `ao-plan`，禁用 `fast`），SHA-256 防影子（`[UNTRUSTED_NATIVE_AGENT]`）（`#78`，PR #86；Codex `#79`，PR #87）。
- Cursor `PreToolUse` / `SubagentStart` 钩子与按会话隔离的子代理递归（`#28`，PR #84）；Windows 用 `install.ps1` 完成原生安装与 shell 允许列表（`#77`，PR #85）。
- v1.9 确定注册表 slug（`io.github.JazzuLu/agent-offload` 等），发布 `.mcpb`、`skills.sh` 列表与 Official MCP Registry / Claude Code Marketplace；OIDC 在稳定版自动发布（`#13`–`#15`，PR #95、#96）。
- 每次调用的更新/重启提醒热路径 `<2ms`，只探测严格三段 SemVer（`#82`，PR #89，`v1.8.1`）。v1.9.3 改为输出可粘贴的 Cursor User Rules，不再默认写不会自动加载的 `~/.cursor/rules`（`#111`，PR #116）。

## v1.4 – v1.7 — 护栏、看板、瘦 MCP 与 Windows/ACP

**v1.4 跨宿主护栏到 v1.7.2 切片读取加固**

- v1.4：统一 `pre_tool_guard.py`（Antigravity / Claude Code / Codex）、跨 CLI `budget.json`、`review-diff --council`、三档 `trust`，以及按需 `127.0.0.1` 本地看板 `offload.py ui`。
- v1.5：看板抽屉与深浅色（`#6`）、110 键中英词典（`#7`）、CLI `--lang`（`#8`）、用户可见的 `⚡ AO:` 回执（`#12`）；v1.5.2 加固回环 UI、交接胶囊脱敏与审计轮转（`#32`–`#36`）。
- v1.6：CLI-First 上下文 `<800 tok`、MCP 由 9 个工具瘦身为 3 个并发工具（**仅 MCP BREAKING**，`#27`，PR #59）；场景 SHA-256 零信任（`#45`）与硬收尾门（`#56`）。v1.6.1/1.6.2 补上独立 `guard_policy.py`、三宿主前沿子代理门与五个计费/取消/glob 修复（`#61`、`#63`、`#66`）。
- v1.7：原生 Windows 锁与 `taskkill` 取消、`windows-latest` CI（`#26`，PR #69）；失败即关闭的标准库 ACP 适配器（`#9`，PR #70）。v1.7.1 为三枚 MCP 工具加上注解（PR #72）；v1.7.2 让 `<=120` 行的 `read_file` 切片豁免上下文腐烂记账（`#74`，PR #75）。
