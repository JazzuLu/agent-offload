"""Zero-dependency i18n catalog for agent-offload CLI reports.

Design rules:
- ``en`` output MUST stay byte-identical to the historical English reports.
- Machine-readable payloads (``--json``), dict keys, error codes and markers
  (``[TRUST_VIOLATION]``, ``[BUDGET_EXCEEDED]``, ``[BUDGET_WARNING]``) are NEVER localized.
"""

from __future__ import annotations

import os

SUPPORTED_LANGS = ("en", "zh")


def resolve_lang(cli_lang: str | None = None) -> str:
    """Resolve the active language: explicit CLI value > env var > ``"en"``."""
    raw = cli_lang
    if raw is None or str(raw).strip() == "":
        raw = os.environ.get("AGENT_OFFLOAD_LANG")
    if raw is None:
        return "en"
    token = str(raw).strip().lower()
    if token.startswith("zh"):
        return "zh"
    return "en"


CATALOG: dict[str, dict[str, str]] = {
    "en": {
        # ---- doctor -------------------------------------------------------
        "doctor.title": "# agent-offload Doctor — {verdict}",
        "doctor.verdict_issues": "ISSUES FOUND",
        "doctor.verdict_warnings": "WARNINGS",
        "doctor.verdict_healthy": "HEALTHY",
        "doctor.summary": (
            "- Summary: **{pass_n} PASS** · **{warn_n} WARN** · **{fail_n} FAIL** "
            "(Python {python}, {platform})"
        ),
        "doctor.check_line": "- {icon} **{name}** [{status}]: {detail}",
        "doctor.fix": "  - Fix: {fix}",
        "doctor.status.PASS": "PASS",
        "doctor.status.WARN": "WARN",
        "doctor.status.FAIL": "FAIL",
        "doctor.check.python_version": "Python version",
        "doctor.check.path_and_nvm": "PATH & nvm environment",
        "doctor.check.backends_and_role_pool": "Backends & role pool",
        "doctor.check.config_and_state_perms": "Config & state permissions",
        "doctor.check.mcp_boot_self_test": "MCP boot self-test",
        "doctor.check.guardrails_and_hooks": "Guardrails & hooks",
        # ---- stats --------------------------------------------------------
        "stats.title": "# agent-offload Stats ({window})",
        "stats.ledger": "- Ledger: `{path}`",
        "stats.no_events": "- No audit events recorded in this window yet.",
        "stats.skipped_note": "- Note: skipped {count} malformed JSONL line(s).",
        "stats.runs": (
            "- Runs: **{total}** (ok={ok}, partial={partial}, escalated={escalated}, "
            "stopped={stopped}, failed={failed}{fallback_note}) · total {seconds:.1f}s"
        ),
        "stats.shielded": (
            "- Brain context shielded (est.): **~{tokens} tok** "
            "across {measured} measured run(s){unmeasured_note}"
        ),
        "stats.unmeasured_note": " ({count} run(s) had no token telemetry)",
        "stats.kv": "- Worker KV cache hit rate: **{rate:.1f}%**",
        "stats.cost": (
            "- Cost & savings (est. vs `{refs}`): worker `${worker:.4f}` · "
            "flagship avoided (est.) `${brain:.4f}` · **saved (est.) `${saved:.4f}`**"
        ),
        "stats.quota_primary": (
            "- Quota protection (`brain={brain_billing}`): **{calls}** flagship call(s) offloaded · "
            "**~{tokens} tok** shielded{worker_mix}"
        ),
        "stats.worker_mix": " (workers: {mix})",
        "stats.cost_ref": (
            "- API cost reference (vs `{refs}`): worker `${worker:.4f}` · ref saved `${saved:.4f}`"
        ),
        "stats.low_roi_line": (
            "- Low-ROI small offloads: **{count}** run(s) shielded negligible context "
            "(consider keeping tiny edits/reads in Brain to avoid double-planning)"
        ),
        "stats.native_line": (
            "- Native cheap subagent dispatches: **{count}** (unmetered, uses host subscription quota)"
        ),
        "stats.wasted_line": "- Wasted spend (failed/timed-out/violated runs): `${wasted:.4f}`",
        "stats.unmetered_line": "- Unmetered runs (no token/cost telemetry): **{count}** (not covered by USD/token caps)",
        "stats.guardrails": "- Guardrail catches ({count}): {catches}",
        "stats.guardrails_none": "- Guardrail catches: 0",
        "stats.by_scene": "\n## By Scene",
        "stats.by_backend": "\n## By Backend",
        "stats.bucket_line": (
            "- `{name}`: {runs} runs ({ok} ok) | shielded≈{shielded} tok | "
            "worker=${worker:.4f} | saved(est.)=${saved:.4f}"
        ),
        "stats.funnel_header": "\n## Scene Attribution Funnel",
        "stats.funnel_line": (
            "- `{scene}`: {runs} runs ({ok} ok, {failed} fail{extra}) | "
            "time={dur_s:.1f}s ({dur_pct:.1f}%, med {med_s:.1f}s) | "
            "tok={tokens} ({tok_pct:.1f}%) | shielded≈{shielded} ({sh_pct:.1f}%){cost_part}"
        ),
        "stats.funnel_empty": "- No scene runs recorded in this window.",
        "stats.chains_header": "\n## Task Chains (session / handoff)",
        "stats.chain_line": (
            "- `{chain_id}` [{repo}]: {stages} ({steps} steps) | "
            "time={dur_s:.1f}s | tok={tokens} | shielded≈{shielded}{extra}"
        ),
        "stats.chains_empty": "- No multi-step task chains recorded (pass `--session-id` or `--handoff-from` to link phases).",
        "stats.skipped_footer": "\n> Note: skipped {count} malformed JSONL line(s) in ledger.",
        "stats.default_refs": "default",
        # ---- budget -------------------------------------------------------
        "budget.title": "Budget ledger (cross-CLI)",
        "budget.ledger": "  ledger:   {path}",
        "budget.day": (
            "  day:      {key}  usd=${usd:.4f}  tokens={tokens}  runs={runs}"
        ),
        "budget.session": (
            "  session:  {key}  usd=${usd:.4f}  tokens={tokens}  runs={runs}"
        ),
        "budget.limits": "  limits:   {limits}",
        "budget.by_backend": "  today by backend:",
        "budget.recent": "  recent days:",
        "budget.entry": "    {name}: usd=${usd:.4f}  tokens={tokens}  runs={runs}",
        "budget.unmetered_tag": "[unmetered={count}]",
        "budget.unmetered_warn": "  note:     unmetered runs (day={daily}, session={session}) lacked token/cost telemetry and are not bounded by USD/token caps.",
        "budget.reset": "Budget reset ({scope}): {path}",
        # ---- role pool wizard ---------------------------------------------
        "wizard.title": "agent-offload setup — choice-first role pools (no free-text model entry)",
        "wizard.flagships": "Auto-protected flagships (added to forbidden_models): {models}",
        "wizard.recommended": "  recommended: {names} (press Enter to accept)",
        "wizard.section_brain": "(1) Brain reference model",
        "wizard.section_worker": "(2) Worker role pool",
        "wizard.section_fast": "(3) Fast role pool",
        "wizard.section_review": "(4) Optional heterogeneous Review pool",
        "wizard.prompt_brain": "Select brain reference [Enter=recommended]: ",
        "wizard.prompt_pool": "Select {role} pool [{hint}]: ",
        "wizard.prompt_brain_billing": "Brain billing mode (1=api, 2=subscription, 3=free) [Enter={default}]: ",
        "wizard.prompt_worker_billing": "Worker billing mode (1=api, 2=subscription, 3=free) [Enter={default}]: ",
        "wizard.hint_pool": "comma-separated numbers, Enter=recommended",
        "wizard.hint_skip": ", 0=skip",
        "wizard.invalid": (
            "  invalid selection {text!r}; enter numbers like '{example}'{skip_hint}."
        ),
        "wizard.too_many": "  too many invalid attempts; using the recommendation.",
        "wizard.saved": "Saved.",
        "wizard.dry_run": "Dry-run only (not written).",
        # ---- discovery ----------------------------------------------------
        "discovery.backends": "## Installed Backends",
        "discovery.unbound": "UNBOUND (run setup to bind cheap models)",
        "discovery.models": "worker={worker}, fast={fast}",
        "discovery.unbound_note": (
            "\n> Note: Unbound backend(s) ({names}) are blocked from bare default runs. "
            "Run `python3 {script} setup --write` to bind cheap models."
        ),
        "discovery.scenes": "\n## Available Scenes",
        "discovery.not_found": "not found",
        # ---- setup report -------------------------------------------------
        "setup.title": "# agent-offload Setup Report",
        "setup.status": "- Status: **{badge}**",
        "setup.badge_ready": "READY",
        "setup.badge_not_ready": "NOT READY (action required)",
        "setup.config_path": "- Config path: `{path}` ({state})",
        "setup.cfg_written": "WRITTEN",
        "setup.cfg_not_written": "NOT WRITTEN — {reason}",
        "setup.cfg_dry_run": "dry-run — pass --write / write=true to save",
        "setup.default_backend": "- Recommended default backend: `{backend}`",
        "setup.none": "none",
        "setup.warning": "- ⚠️ {warning}",
        "setup.backends_header": "## Installed Backends & Model Scan",
        "setup.choices_header": "## Role Pool Choices",
        "setup.brain_ref": "- Brain reference: `{model}`",
        "setup.flagships": "- Detected flagships (never auto-bound): {models}",
        "setup.flagships_more": " (+{count} more)",
        "setup.recommended_pool": "- Recommended {label} pool: {models}",
        "setup.recommended_pool_none": "- Recommended {label} pool: none",
        "setup.not_installed": "- — `{name}`: not installed",
        "setup.scan_line": (
            "- {icon} `{name}` (`{binary}`) — status=`{status}`, "
            "models={models} (cheap/fast={cheap}, unclassified={unclassified}, "
            "flagship_blocked={flagship})"
        ),
        "setup.cold_start": "  - Cold-start & guardrails: {note}",
        "setup.scan_issue": "  - Scan issue: `{error}`",
        "setup.scan_note": "  - Note: {note}",
        "setup.recommended_models": (
            "  - Recommended{fb_tag}: `worker_model={worker}`, `fast_model={fast}`"
        ),
        "setup.unclassified": "  - Unclassified models: {models}",
        "setup.flagship_blocked": "  - Flagship flagged/blocked: {models}",
        "setup.flagship_only_action": (
            "  - Action: Only flagship models were found here (offloading to flagship burns quota twice). "
            "Add a cheap/local model (e.g. Ollama) or pass `--allow-brain` explicitly if you only want context isolation."
        ),
        "setup.quick_bind": "  - Quick bind: `python3 {script} setup --bind {example} --write`",
        "setup.no_cli_header": "\n## No Supported CLI Found — Quick `custom` / Ollama Example",
        "setup.no_cli_body": (
            "Install `pi` / `opencode` / `claude` / `codex` / `kimi`, or wire any local runner (e.g. Ollama or aider) via `custom`:"
        ),
        "setup.proposed_config_header": "\n## Proposed Local Config (`~/.config/agent-offload/config.json`)",
        "setup.smoke_header": "\n## Smoke Test",
        "setup.smoke_ok": (
            "- ✅ `{backend}` (`{model}`) responded `{reply}` in {seconds:.1f}s"
        ),
        "setup.smoke_fail": "- ❌ `{backend}` (`{model}`) failed: {error}",
        "setup.default_model": "default",
        "setup.mcp_header": "\n## Ready-to-Use MCP Registration Snippets (Local Absolute Paths)",
        "setup.mcp_antigravity": "### Antigravity (`mcp_config.json`)",
        "setup.mcp_claude_code": "### Claude Code",
        "setup.mcp_hook": "### Claude Code PreToolUse Hook (`~/.claude/settings.json`)",
        "setup.mcp_codex": "### Codex (`~/.codex/config.toml`)",
        # ---- show (self-describing CLI-First summary) ---------------------
        "show.title": "# agent-offload Runtime Summary (`show`)",
        "show.workers_header": "## Bound Cheap Workers",
        "show.pool_line": "- `{role}` pool: {entries}",
        "show.ready_backends": "- Ready backends: {backends}",
        "show.billing_line": "- Billing mode: brain=`{brain}`{workers}",
        "show.unbound_hint": "- Unbound / setup: run `python3 {script} setup -i --write --smoke`",
        "show.none": "none",
        "show.scenes_header": "## Available Scenes",
        "show.scene_meta": "access={access}, trust={trust}, tools={tools}{rounds}",
        "show.guardrails_header": "## Active Guardrails",
        "show.guardrail_flagship": "- Flagship protection: bare CLI defaults & frontier models blocked in code",
        "show.guardrail_trust": "- Project scenes (`.agent-offload/scenes/`): zero-trust default-deny unless SHA-256 pinned via `trust-repo` ({trusted_count} pinned for cwd)",
        "show.guardrail_policy": "- Standalone guard policy: profile={profile} (source={source})",
        "show.guardrail_dispatch": "- Dispatch mode: {mode} (native hosts: {hosts}; compiled agents: {agent_count})",
        "show.guardrail_budget": "- Budget caps: daily={daily}, session={session}",
        "show.commands_header": "## Quick CLI Commands (CLI-First · 0 MCP schema tokens)",
        "show.cmd_run": "- Sync task:  `python3 {script} run -s <scene> -p \"<brief>\" --cwd <dir> [--files ...]`",
        "show.cmd_long": "- Long task (>host shell timeout): `python3 {script} start -s <scene> -p \"<brief>\"` -> `status <id>` -> `result <id>`",
        "show.cmd_trust": "- Pin repo scenes / inspect UI: `python3 {script} trust-repo [<dir>]` | `python3 {script} ui`",
        "show.cmd_policy": "- Standalone guard policy: `python3 {script} policy show|set|clear`",
        "show.cmd_init_host": "- Host-native cheap subagents (zero external CLI): `python3 {script} init-host <cursor|claude-code|codex|antigravity> --mode native`",
        "show.cmd_update": "- Check updates / snooze: `python3 {script} update [--check|--snooze <X.Y.Z>|--disable]`",
        # ---- uninstall ----------------------------------------------------
        "uninstall.header_dry": "# agent-offload `uninstall` (dry-run preview — no files modified)",
        "uninstall.header_done": "# agent-offload `uninstall` complete",
        "uninstall.actions_title": "- Actions ({count}):",
        "uninstall.nothing_to_do": "- Nothing to uninstall (no agent-offload hooks, native agents, or managed install detected).",
        "uninstall.backups": "- Backups created: {paths}",
        "uninstall.preserved": "- Preserved user config/state (pass `--purge` to also remove): {paths}",
        "uninstall.skipped_dev": "- Protected git checkout(s) skipped (not deleted):",
        "uninstall.manual_steps": "- Manual host UI cleanup required:",
        "uninstall.cancelled": "Uninstall cancelled.",
    },
    "zh": {
        # ---- doctor -------------------------------------------------------
        "doctor.title": "# agent-offload 诊断 — {verdict}",
        "doctor.verdict_issues": "发现问题",
        "doctor.verdict_warnings": "存在警告",
        "doctor.verdict_healthy": "健康",
        "doctor.summary": (
            "- 摘要: **{pass_n} 通过** · **{warn_n} 警告** · **{fail_n} 失败** "
            "(Python {python}, {platform})"
        ),
        "doctor.check_line": "- {icon} **{name}** [{status}]: {detail}",
        "doctor.fix": "  - 修复建议: {fix}",
        "doctor.status.PASS": "通过",
        "doctor.status.WARN": "警告",
        "doctor.status.FAIL": "失败",
        "doctor.check.python_version": "Python 版本",
        "doctor.check.path_and_nvm": "PATH 与 nvm 环境",
        "doctor.check.backends_and_role_pool": "后端与角色池",
        "doctor.check.config_and_state_perms": "配置与状态文件权限",
        "doctor.check.mcp_boot_self_test": "MCP 启动自检",
        "doctor.check.guardrails_and_hooks": "护栏与钩子",
        # ---- stats --------------------------------------------------------
        "stats.title": "# agent-offload 统计 ({window})",
        "stats.ledger": "- 账本: `{path}`",
        "stats.no_events": "- 该时间窗口内尚无审计事件。",
        "stats.skipped_note": "- 注意: 已跳过 {count} 行格式错误的 JSONL。",
        "stats.runs": (
            "- 运行: **{total}** (ok={ok}, partial={partial}, escalated={escalated}, "
            "stopped={stopped}, failed={failed}{fallback_note}) · 总耗时 {seconds:.1f}s"
        ),
        "stats.shielded": (
            "- Brain 上下文屏蔽量 (估算): **~{tokens} tok**，"
            "覆盖 {measured} 次有测量的运行{unmeasured_note}"
        ),
        "stats.unmeasured_note": "（{count} 次运行无 token 遥测）",
        "stats.kv": "- Worker KV 缓存命中率: **{rate:.1f}%**",
        "stats.cost": (
            "- 成本与节省 (对比 `{refs}` 估算): Worker `${worker:.4f}` · "
            "已避免旗舰模型成本 (估算) `${brain:.4f}` · **已节省 (估算) `${saved:.4f}`**"
        ),
        "stats.quota_primary": (
            "- 额度保护 (`brain={brain_billing}`): 已替旗舰分担 **{calls}** 次调用 · "
            "屏蔽 **~{tokens} tok**{worker_mix}"
        ),
        "stats.worker_mix": "（Worker：{mix}）",
        "stats.cost_ref": (
            "- API 费用参考 (对比 `{refs}`): Worker `${worker:.4f}` · 参考节省 `${saved:.4f}`"
        ),
        "stats.low_roi_line": (
            "- 低性价比小任务卸载: **{count}** 次仅屏蔽极少上下文（小改/单文件建议留给 Brain，避免双边规划开销）"
        ),
        "stats.native_line": (
            "- 宿主原生便宜子代理派工: **{count}** 次（不计外部 API 费，走宿主订阅额度）"
        ),
        "stats.wasted_line": "- 失败/超时/违规损耗: `${wasted:.4f}`",
        "stats.unmetered_line": "- 无遥测运行 (unmetered，无 token/成本上报): **{count}** 次（不受美元/token 硬上限约束）",
        "stats.guardrails": "- 护栏拦截 ({count}): {catches}",
        "stats.guardrails_none": "- 护栏拦截: 0",
        "stats.by_scene": "\n## 按场景",
        "stats.by_backend": "\n## 按后端",
        "stats.bucket_line": (
            "- `{name}`: {runs} 次运行 ({ok} 成功) | 屏蔽≈{shielded} tok | "
            "worker=${worker:.4f} | 节省(估算)=${saved:.4f}"
        ),
        "stats.funnel_header": "\n## 场景耗时与 Token 归因漏斗",
        "stats.funnel_line": (
            "- `{scene}`: {runs} 次 ({ok} 成功, {failed} 失败{extra}) | "
            "耗时={dur_s:.1f}s ({dur_pct:.1f}%, 中位 {med_s:.1f}s) | "
            "Token={tokens} ({tok_pct:.1f}%) | 屏蔽≈{shielded} ({sh_pct:.1f}%){cost_part}"
        ),
        "stats.funnel_empty": "- 当前时间窗口暂无场景运行记录。",
        "stats.chains_header": "\n## 多阶段任务链 (session / handoff)",
        "stats.chain_line": (
            "- `{chain_id}` [{repo}]: {stages} ({steps} 步) | "
            "耗时={dur_s:.1f}s | Token={tokens} | 屏蔽≈{shielded}{extra}"
        ),
        "stats.chains_empty": "- 暂无多阶段任务链记录（使用 `--session-id` 或 `--handoff-from` 可自动串联阶段）。",
        "stats.skipped_footer": "\n> 注意: 账本中已跳过 {count} 行格式错误的 JSONL。",
        "stats.default_refs": "默认",
        # ---- budget -------------------------------------------------------
        "budget.title": "预算账本 (跨 CLI)",
        "budget.ledger": "  账本:     {path}",
        "budget.day": (
            "  当日:     {key}  usd=${usd:.4f}  tokens={tokens}  runs={runs}"
        ),
        "budget.session": (
            "  会话:     {key}  usd=${usd:.4f}  tokens={tokens}  runs={runs}"
        ),
        "budget.limits": "  上限:     {limits}",
        "budget.by_backend": "  今日按后端:",
        "budget.recent": "  最近几天:",
        "budget.entry": "    {name}: usd=${usd:.4f}  tokens={tokens}  runs={runs}",
        "budget.unmetered_tag": "[unmetered={count}]",
        "budget.unmetered_warn": "  提示:     无遥测运行 (当日={daily}, 会话={session}) 缺少 token/成本上报，不受美元/token 预算上限约束。",
        "budget.reset": "预算已重置 ({scope}): {path}",
        # ---- role pool wizard ---------------------------------------------
        "wizard.title": "agent-offload setup — 选项式角色池 (无需手动输入模型名)",
        "wizard.flagships": "自动保护的旗舰模型 (已加入 forbidden_models): {models}",
        "wizard.recommended": "  推荐: {names} (回车接受)",
        "wizard.section_brain": "(1) Brain 参考模型",
        "wizard.section_worker": "(2) Worker 角色池",
        "wizard.section_fast": "(3) Fast 角色池",
        "wizard.section_review": "(4) 可选的异构 Review 池",
        "wizard.prompt_brain": "选择 Brain 参考模型 [回车=推荐]: ",
        "wizard.prompt_pool": "选择 {role} 池 [{hint}]: ",
        "wizard.prompt_brain_billing": "Brain 计费模式 (1=api, 2=subscription, 3=free) [回车={default}]: ",
        "wizard.prompt_worker_billing": "Worker 计费模式 (1=api, 2=subscription, 3=free) [回车={default}]: ",
        "wizard.hint_pool": "逗号分隔的数字，回车=推荐",
        "wizard.hint_skip": "，0=跳过",
        "wizard.invalid": "  无效选择 {text!r}；请输入类似 '{example}' 的数字{skip_hint}。",
        "wizard.too_many": "  无效尝试次数过多；改用推荐项。",
        "wizard.saved": "已保存。",
        "wizard.dry_run": "仅试运行 (未写入)。",
        # ---- discovery ----------------------------------------------------
        "discovery.backends": "## 已安装后端",
        "discovery.unbound": "未绑定 (运行 setup 绑定低成本模型)",
        "discovery.models": "worker={worker}, fast={fast}",
        "discovery.unbound_note": (
            "\n> 注意: 未绑定的后端 ({names}) 会被裸默认运行拦截。"
            "运行 `python3 {script} setup --write` 绑定低成本模型。"
        ),
        "discovery.scenes": "\n## 可用场景",
        "discovery.not_found": "未找到",
        # ---- setup report -------------------------------------------------
        "setup.title": "# agent-offload 安装报告",
        "setup.status": "- 状态: **{badge}**",
        "setup.badge_ready": "就绪",
        "setup.badge_not_ready": "未就绪 (需要处理)",
        "setup.config_path": "- 配置文件: `{path}` ({state})",
        "setup.cfg_written": "已写入",
        "setup.cfg_not_written": "未写入 — {reason}",
        "setup.cfg_dry_run": "试运行 — 传入 --write / write=true 以保存",
        "setup.default_backend": "- 推荐默认后端: `{backend}`",
        "setup.none": "无",
        "setup.warning": "- ⚠️ {warning}",
        "setup.backends_header": "## 已安装后端与模型扫描",
        "setup.choices_header": "## 角色池选择",
        "setup.brain_ref": "- Brain 参考模型: `{model}`",
        "setup.flagships": "- 检测到的旗舰模型 (永不自动绑定): {models}",
        "setup.flagships_more": " (另有 {count} 个)",
        "setup.recommended_pool": "- 推荐 {label} 池: {models}",
        "setup.recommended_pool_none": "- 推荐 {label} 池: 无",
        "setup.not_installed": "- — `{name}`: 未安装",
        "setup.scan_line": (
            "- {icon} `{name}` (`{binary}`) — 状态=`{status}`, "
            "模型={models} (cheap/fast={cheap}, 未分类={unclassified}, "
            "旗舰拦截={flagship})"
        ),
        "setup.cold_start": "  - 冷启动与护栏: {note}",
        "setup.scan_issue": "  - 扫描问题: `{error}`",
        "setup.scan_note": "  - 备注: {note}",
        "setup.recommended_models": (
            "  - 推荐{fb_tag}: `worker_model={worker}`, `fast_model={fast}`"
        ),
        "setup.unclassified": "  - 未分类模型: {models}",
        "setup.flagship_blocked": "  - 旗舰模型已标记/拦截: {models}",
        "setup.flagship_only_action": (
            "  - 建议: 此处只发现旗舰模型 (把任务卸载到旗舰模型会双倍消耗配额)。"
            "请添加低成本/本地模型 (例如 Ollama)，或在仅需上下文隔离时显式传入 `--allow-brain`。"
        ),
        "setup.quick_bind": "  - 快速绑定: `python3 {script} setup --bind {example} --write`",
        "setup.no_cli_header": "\n## 未找到受支持的 CLI — `custom` / Ollama 快速示例",
        "setup.no_cli_body": (
            "请安装 `pi` / `opencode` / `claude` / `codex` / `kimi`，或通过 `custom` 接入任意本地运行器 (例如 Ollama 或 aider):"
        ),
        "setup.proposed_config_header": "\n## 建议的本地配置 (`~/.config/agent-offload/config.json`)",
        "setup.smoke_header": "\n## 连通性测试",
        "setup.smoke_ok": (
            "- ✅ `{backend}` (`{model}`) 已响应 `{reply}`，耗时 {seconds:.1f}s"
        ),
        "setup.smoke_fail": "- ❌ `{backend}` (`{model}`) 失败: {error}",
        "setup.default_model": "默认",
        "setup.mcp_header": "\n## 可直接使用的 MCP 注册片段 (本地绝对路径)",
        "setup.mcp_antigravity": "### Antigravity (`mcp_config.json`)",
        "setup.mcp_claude_code": "### Claude Code",
        "setup.mcp_hook": "### Claude Code PreToolUse Hook (`~/.claude/settings.json`)",
        "setup.mcp_codex": "### Codex (`~/.codex/config.toml`)",
        # ---- show (self-describing CLI-First summary) ---------------------
        "show.title": "# agent-offload 运行时概览 (`show`)",
        "show.workers_header": "## 已绑定低成本 Worker",
        "show.pool_line": "- `{role}` 池: {entries}",
        "show.ready_backends": "- 就绪后端: {backends}",
        "show.billing_line": "- 计费模式: brain=`{brain}`{workers}",
        "show.unbound_hint": "- 未绑定 / 配置: 运行 `python3 {script} setup -i --write --smoke --lang zh`",
        "show.none": "无",
        "show.scenes_header": "## 可用场景",
        "show.scene_meta": "权限={access}, 信任={trust}, 需工具={tools}{rounds}",
        "show.guardrails_header": "## 当前生效护栏",
        "show.guardrail_flagship": "- 防烧旗舰: 代码级拦截裸默认模型与旗舰模型",
        "show.guardrail_trust": "- 项目场景 (`.agent-offload/scenes/`): 默认零信任禁载，需经 `trust-repo` 按 SHA-256 钉死 (当前目录已钉死 {trusted_count} 个)",
        "show.guardrail_policy": "- 独立护栏策略: 档位={profile} (来源={source})",
        "show.guardrail_dispatch": "- 派工模式: {mode} (原生宿主: {hosts}; 已编译子代理: {agent_count} 个)",
        "show.guardrail_budget": "- 预算上限: 每日={daily}, 单会话={session}",
        "show.commands_header": "## 常用 CLI 命令 (CLI-First · 0 MCP Schema 税)",
        "show.cmd_run": "- 同步派工:  `python3 {script} run -s <scene> -p \"<任务简报>\" --cwd <dir> [--files ...]`",
        "show.cmd_long": "- 长任务 (超宿主 Shell 超时): `python3 {script} start -s <scene> -p \"<任务简报>\"` -> `status <id>` -> `result <id>`",
        "show.cmd_trust": "- 信任项目场景 / 看板: `python3 {script} trust-repo [<dir>]` | `python3 {script} ui`",
        "show.cmd_policy": "- 独立护栏策略: `python3 {script} policy show|set|clear`",
        "show.cmd_init_host": "- 宿主原生便宜子代理 (零外部 CLI): `python3 {script} init-host <cursor|claude-code|codex|antigravity> --mode native`",
        "show.cmd_update": "- 检查更新 / 静音提醒: `python3 {script} update [--check|--snooze <X.Y.Z>|--disable]`",
        # ---- uninstall ----------------------------------------------------
        "uninstall.header_dry": "# agent-offload `uninstall`（干跑预览 — 未修改任何文件）",
        "uninstall.header_done": "# agent-offload `uninstall` 已完成",
        "uninstall.actions_title": "- 执行动作（{count} 项）：",
        "uninstall.nothing_to_do": "- 无需卸载（未检测到 agent-offload 钩子、原生子代理或托管安装目录）。",
        "uninstall.backups": "- 已创建备份：{paths}",
        "uninstall.preserved": "- 已保留用户配置与状态（如需一并清除请加 `--purge`）：{paths}",
        "uninstall.skipped_dev": "- 已保护并跳过的 git 开发仓（未删除）：",
        "uninstall.manual_steps": "- 需在宿主设置界面手动清理：",
        "uninstall.cancelled": "已取消卸载。",
    },
}


def t(_key: str, _lang: str = "en", /, *, lang: str | None = None, **kwargs: object) -> str:
    """Translate ``_key`` into ``lang`` (falls back to English, then the key itself)."""
    chosen = lang if lang is not None else _lang
    norm = resolve_lang(chosen) if chosen not in CATALOG else chosen
    template = CATALOG.get(norm, {}).get(_key)
    if template is None:
        template = CATALOG["en"].get(_key, _key)
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return template
