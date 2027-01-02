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
        "stats.direct_ratio_line": (
            "- Hook-observed direct tool ratio: **{pct:.1f}%** ({direct} direct tool call(s) / {denom} total)"
        ),
        "stats.direct_ratio_na": (
            "- Hook-observed direct tool ratio: **n/a** (hook profile `{profile}` does not observe direct tools)"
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
        "show.guardrail_receipt_telemetry": (
            "- Receipt & telemetry: style={style}, mode={mode}, redact_targets={redact}, "
            "local_learning={local}, community_opt_in={community}"
        ),
        "show.commands_header": "## Quick CLI Commands (CLI-First · 0 MCP schema tokens)",
        "show.cmd_run": "- Sync task:  `python3 {script} run -s <scene> -p \"<brief>\" --cwd <dir> [--files ...]`",
        "show.cmd_long": "- Long task (>host shell timeout): `python3 {script} start -s <scene> -p \"<brief>\"` -> `status <id>` -> `result <id>`",
        "show.cmd_trust": "- Pin repo scenes / inspect UI: `python3 {script} trust-repo [<dir>]` | `python3 {script} ui`",
        "show.cmd_policy": "- Standalone guard policy: `python3 {script} policy show|set|clear`",
        "show.cmd_init_host": "- Host-native cheap subagents (zero external CLI): `python3 {script} init-host <cursor|claude-code|codex|antigravity> --mode native`",
        "show.cmd_update": "- Check / configure updates: `python3 {script} update [--check|--mode auto|notify|off|--apply|--snooze <X.Y.Z>]`",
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
        "stats.direct_ratio_line": (
            "- Hook 实测直办工具占比: **{pct:.1f}%**（{direct} 次直办工具调用 / 共 {denom} 次）"
        ),
        "stats.direct_ratio_na": (
            "- Hook 实测直办工具占比: **n/a**（当前 Hook 档位 `{profile}` 不观测直办工具调用）"
        ),
        "stats.wasted_line": "- 失败/超时/违规损耗: `${wasted:.4f}`",
        "stats.unmetered_line": "- 无遥测运行 (unmetered，无 token/成本上报): **{count}** 次（不受美元/token 硬上限约束）",
        "stats.guardrails": "- 护栏拦截 ({count}): {catches}",
        "stats.guardrails_none": "- 护栏拦截: 0",
        "stats.by_scene": "\n## 按场景",
        "stats.by_backend": "\n## 按后端",
        "stats.bucket_line": (
            "- `{name}`: {runs} 次运行 ({ok} 成功) | 主脑省≈{shielded} tok | "
            "worker=${worker:.4f} | 节省(估算)=${saved:.4f}"
        ),
        "stats.funnel_header": "\n## 场景耗时与 Token 归因漏斗",
        "stats.funnel_line": (
            "- `{scene}`: {runs} 次 ({ok} 成功, {failed} 失败{extra}) | "
            "耗时={dur_s:.1f}s ({dur_pct:.1f}%, 中位 {med_s:.1f}s) | "
            "Token={tokens} ({tok_pct:.1f}%) | 主脑省≈{shielded} ({sh_pct:.1f}%){cost_part}"
        ),
        "stats.funnel_empty": "- 当前时间窗口暂无场景运行记录。",
        "stats.chains_header": "\n## 多阶段任务链 (session / handoff)",
        "stats.chain_line": (
            "- `{chain_id}` [{repo}]: {stages} ({steps} 步) | "
            "耗时={dur_s:.1f}s | Token={tokens} | 主脑省≈{shielded}{extra}"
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
        "show.guardrail_receipt_telemetry": (
            "- 回显与遥测: 样式={style}, 模式={mode}, 脱敏目标={redact}, "
            "本地学习={local}, 社区遥测={community}"
        ),
        "show.commands_header": "## 常用 CLI 命令 (CLI-First · 0 MCP Schema 税)",
        "show.cmd_run": "- 同步派工:  `python3 {script} run -s <scene> -p \"<任务简报>\" --cwd <dir> [--files ...]`",
        "show.cmd_long": "- 长任务 (超宿主 Shell 超时): `python3 {script} start -s <scene> -p \"<任务简报>\"` -> `status <id>` -> `result <id>`",
        "show.cmd_trust": "- 信任项目场景 / 看板: `python3 {script} trust-repo [<dir>]` | `python3 {script} ui`",
        "show.cmd_policy": "- 独立护栏策略: `python3 {script} policy show|set|clear`",
        "show.cmd_init_host": "- 宿主原生便宜子代理 (零外部 CLI): `python3 {script} init-host <cursor|claude-code|codex|antigravity> --mode native`",
        "show.cmd_update": "- 检查 / 配置更新: `python3 {script} update [--check|--mode auto|notify|off|--apply|--snooze <X.Y.Z>]`",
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


# ---- Receipt & Telemetry declarative config + v2 echo formatter (#129) ----

_SCENE_ZH_LABELS: dict[str, str] = {
    "research": "调研",
    "exec": "执行",
    "fast": "快算",
    "review-diff": "代码审查",
    "check-plan": "方案核查",
    "independent-plan": "独立规划",
    "fact-check": "事实核查",
}


def detect_text_lang(text: str | None) -> str | None:
    """Return ``"zh"`` if ``text`` contains >= 2 CJK ideographs, else ``None``.

    Purely content-driven (never reads OS locale), deterministic across CI hosts.
    """
    if not text:
        return None
    cjk = 0
    for ch in text:
        code = ord(ch)
        if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
            cjk += 1
            if cjk >= 2:
                return "zh"
    return None


def get_receipt_config(
    user_config: dict[str, object] | None = None,
    *,
    cli_lang: str | None = None,
    sample_text: str = "",
) -> dict[str, object]:
    """Normalize declarative ``receipt`` settings from config.json (never mutates input).

    ``receipt.style`` defaults to ``"v2"`` (explicit ``"v1"`` opt-out preserved).
    Language precedence: explicit ``cli_lang`` -> ``config.receipt.lang`` ->
    ``AGENT_OFFLOAD_LANG`` -> content CJK detection (``sample_text``) -> ``"en"``.
    """
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = cfg.get("receipt")
    rec = raw if isinstance(raw, dict) else {}

    style = str(rec.get("style") or "v2").strip().lower()
    if style not in ("v1", "v2"):
        style = "v2"

    mode = str(rec.get("mode") or "compact").strip().lower()
    if mode not in ("compact", "verbose"):
        mode = "compact"

    raw_cli = str(cli_lang or "").strip().lower()
    raw_lang = str(rec.get("lang") or "auto").strip().lower()
    if raw_lang in ("en", "zh"):
        lang_setting = raw_lang
    else:
        lang_setting = "auto"

    if raw_cli:
        resolved_lang = resolve_lang(raw_cli)
    elif lang_setting in ("en", "zh"):
        resolved_lang = lang_setting
    else:
        env_lang = os.environ.get("AGENT_OFFLOAD_LANG")
        if env_lang and env_lang.strip():
            resolved_lang = resolve_lang(env_lang)
        else:
            resolved_lang = detect_text_lang(sample_text) or "en"

    show_score = bool(rec.get("show_score", True))
    redact_targets = bool(rec.get("redact_targets", True))
    return {
        "style": style,
        "mode": mode,
        "lang": lang_setting,
        "resolved_lang": resolved_lang,
        "show_score": show_score,
        "redact_targets": redact_targets,
    }


def get_telemetry_config(user_config: dict[str, object] | None = None) -> dict[str, bool]:
    """Normalize declarative ``telemetry`` switches from config.json (never mutates input)."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = cfg.get("telemetry")
    tel = raw if isinstance(raw, dict) else {}
    return {
        "local_learning": bool(tel.get("local_learning", True)),
        "community_opt_in": bool(tel.get("community_opt_in", False)),
    }


def redact_receipt_target(
    target: str,
    *,
    capability_band: str = "",
    redact_targets: bool = True,
) -> str:
    """Redact private route_group aliases in copy-ready receipts when ``redact_targets=True``."""
    raw = (target or "").strip()
    if not raw or not redact_targets:
        return raw
    band = (capability_band or "worker").strip().lower() or "worker"
    if raw.startswith("group:"):
        return f"group:{band}"
    parts = raw.split("/", 1)
    if len(parts) == 2:
        backend, rest = parts[0], parts[1]
        rest_no_think = rest.split(":", 1)[0]
        if rest.startswith("group:") or "/group/" in rest_no_think or rest_no_think.startswith("group/"):
            return f"{backend}/group:{band}"
    return raw


def _fmt_k_receipt(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000.0:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000.0:.1f}k"
    return str(n)


def format_ao_receipt_v2(
    workers: int,
    targets: list[str],
    *,
    scene: str = "",
    duration_ms: int = 0,
    shielded_tokens: int = 0,
    cost_usd: float | None = 0.0,
    cost_status: str = "",
    label: str = "worker",
    status_note: str = "",
    update_notice: str | None = None,
    brain_billing: str = "api",
    worker_billing: str = "api",
    mode: str = "compact",
    lang: str = "en",
    score: float | None = None,
    score_delta: float | None = None,
    tune_hint: str = "",
    fallback_tag: str = "",
    demoted_tag: str = "",
    escalated_tag: str = "",
    redact_targets: bool = True,
    capability_band: str = "",
    run_id: str = "",
    why_note: str = "",
    session_tag: str = "",
) -> str:
    """Render readable & localized v2 ``⚡ AO:`` receipt (compact 1-line or verbose 2-line).

    Machine-parseable guardrail/fallback/reason markers ALWAYS remain English.
    ``⚡ AO:`` head and trailing ``update_notice`` segment stay pinned for parser stability.
    """
    loc = "zh" if str(lang or "").strip().lower().startswith("zh") else "en"
    seen: list[str] = []
    for raw in targets:
        item = redact_receipt_target(raw, capability_band=capability_band, redact_targets=redact_targets)
        if item and item not in seen:
            seen.append(item)
    if not seen:
        target_str = "auto"
    elif len(seen) <= 2:
        target_str = ", ".join(seen)
    else:
        target_str = f"{seen[0]}, {seen[1]} +{len(seen) - 2}"

    clean_scene = (scene or "").strip()
    if clean_scene:
        scene_label = _SCENE_ZH_LABELS.get(clean_scene, clean_scene) if loc == "zh" else clean_scene
    else:
        unit = "worker" if label == "worker" and workers == 1 else ("workers" if label == "worker" else label)
        scene_label = f"{workers} {unit}"

    clean_esc = (escalated_tag or "").strip()
    clean_fb = (fallback_tag or "").strip()
    clean_dem = (demoted_tag or "").strip()

    if clean_esc:
        takeover = "主脑接管" if loc == "zh" else "Brain takeover"
        head = f"⚡ AO: {scene_label} → {takeover} {clean_esc}"
    else:
        marker_suffix = ""
        if clean_fb:
            marker_suffix += f" {clean_fb}"
        if clean_dem:
            marker_suffix += f" {clean_dem}"
        head = f"⚡ AO: {scene_label} → {target_str}{marker_suffix}"

    segments: list[str] = [head]
    if duration_ms > 0:
        segments.append(f"{duration_ms / 1000.0:.1f}s")
    is_unpriced = str(cost_status or "").strip().lower() == "unpriced" or cost_usd is None
    eff_cost = 0.0 if cost_usd is None else float(cost_usd)
    if is_unpriced and worker_billing not in ("subscription", "free"):
        segments.append("unpriced")
    if shielded_tokens > 0:
        sh_k = _fmt_k_receipt(shielded_tokens)
        segments.append(f"主脑省≈{sh_k} tok" if loc == "zh" else f"shielded≈{sh_k} tok")
    if brain_billing in ("subscription", "free"):
        if loc == "zh":
            segments.append("订阅额度模式" if brain_billing == "subscription" else "免费额度模式")
        else:
            segments.append(f"quota protected ({brain_billing})")
    if worker_billing in ("subscription", "free"):
        segments.append(f"worker:{worker_billing}")
        if eff_cost > 0 and brain_billing == "api":
            segments.append(f"ref ${eff_cost:.2f}" if eff_cost >= 0.01 else f"ref ${eff_cost:.4f}")
    elif not is_unpriced and eff_cost > 0:
        prefix = "ref " if brain_billing in ("subscription", "free") else ""
        segments.append(f"{prefix}${eff_cost:.2f}" if eff_cost >= 0.01 else f"{prefix}${eff_cost:.4f}")
    if score is not None:
        s_val = int(round(score)) if abs(score - round(score)) < 0.05 else round(score, 1)
        if score_delta is not None:
            sign = "+" if score_delta >= 0 else ""
            delta_str = f" ({sign}{score_delta:.1f})"
        else:
            delta_str = ""
        segments.append(f"评分 {s_val}{delta_str}" if loc == "zh" else f"score {s_val}{delta_str}")
    if status_note:
        segments.append(status_note)
    clean_tune = (tune_hint or "").strip()
    if clean_tune:
        if loc == "zh" and clean_tune == "⚠ run 'offload tune'":
            clean_tune = "⚠ 建议运行 'offload tune'"
        segments.append(clean_tune)
    clean_sess_tag = (session_tag or "").strip()
    if clean_sess_tag:
        segments.append(clean_sess_tag)
    clean_notice = (update_notice or "").strip()
    if clean_notice:
        segments.append(clean_notice)

    line1 = " · ".join(segments)
    if str(mode or "compact").strip().lower() != "verbose":
        return line1

    detail_parts: list[str] = []
    clean_run = (run_id or "").strip()
    if clean_run:
        detail_parts.append(f"run={clean_run}")
    clean_why = (why_note or "").strip()
    if clean_why:
        detail_parts.append(f"原因: {clean_why}" if loc == "zh" else f"why: {clean_why}")
    if clean_run:
        detail_parts.append(f"feedback: offload feedback --down {clean_run}")
    if not detail_parts:
        return line1
    return f"{line1}\n  ↳ {' · '.join(detail_parts)}"


def format_ao_receipt(
    workers: int,
    targets: list[str],
    *,
    duration_ms: int = 0,
    shielded_tokens: int = 0,
    cost_usd: float | None = 0.0,
    cost_status: str = "",
    label: str = "worker",
    status_note: str = "",
    update_notice: str | None = None,
    brain_billing: str = "api",
    worker_billing: str = "api",
    style: str = "v1",
    mode: str = "compact",
    lang: str = "en",
    scene: str = "",
    score: float | None = None,
    score_delta: float | None = None,
    tune_hint: str = "",
    fallback_tag: str = "",
    demoted_tag: str = "",
    escalated_tag: str = "",
    redact_targets: bool = False,
    capability_band: str = "",
    run_id: str = "",
    why_note: str = "",
    session_tag: str = "",
) -> str:
    """Format a copy-ready 1-line (or verbose 2-line) user-facing ⚡ AO receipt (v1 or v2)."""
    if str(style or "v1").strip().lower() == "v2":
        return format_ao_receipt_v2(
            workers,
            targets,
            scene=scene,
            duration_ms=duration_ms,
            shielded_tokens=shielded_tokens,
            cost_usd=cost_usd,
            cost_status=cost_status,
            label=label,
            status_note=status_note,
            update_notice=update_notice,
            brain_billing=brain_billing,
            worker_billing=worker_billing,
            mode=mode,
            lang=lang,
            score=score,
            score_delta=score_delta,
            tune_hint=tune_hint,
            fallback_tag=fallback_tag,
            demoted_tag=demoted_tag,
            escalated_tag=escalated_tag,
            redact_targets=redact_targets,
            capability_band=capability_band,
            run_id=run_id,
            why_note=why_note,
            session_tag=session_tag,
        )
    unit = "worker" if label == "worker" and workers == 1 else ("workers" if label == "worker" else label)
    seen: list[str] = []
    for raw in targets:
        item = (raw or "").strip()
        if item and redact_targets:
            item = redact_receipt_target(item, capability_band=capability_band, redact_targets=True)
        if item and item not in seen:
            seen.append(item)
    if not seen:
        target_str = "auto"
    elif len(seen) <= 2:
        target_str = ", ".join(seen)
    else:
        target_str = f"{seen[0]}, {seen[1]} +{len(seen) - 2}"

    segments = [f"⚡ AO: {workers} {unit} ({target_str})"]
    if duration_ms > 0:
        segments.append(f"{duration_ms / 1000.0:.1f}s")
    is_unpriced = str(cost_status or "").strip().lower() == "unpriced" or cost_usd is None
    eff_cost = 0.0 if cost_usd is None else float(cost_usd)
    if is_unpriced and worker_billing not in ("subscription", "free"):
        segments.append("unpriced")
    if shielded_tokens > 0:
        segments.append(f"shielded≈{_fmt_k_receipt(shielded_tokens)} tok")
    if brain_billing in ("subscription", "free"):
        segments.append(f"quota protected ({brain_billing})")
    if worker_billing in ("subscription", "free"):
        segments.append(f"worker:{worker_billing}")
        if eff_cost > 0 and brain_billing == "api":
            segments.append(f"ref ${eff_cost:.2f}" if eff_cost >= 0.01 else f"ref ${eff_cost:.4f}")
    elif not is_unpriced and eff_cost > 0:
        prefix = "ref " if brain_billing in ("subscription", "free") else ""
        segments.append(f"{prefix}${eff_cost:.2f}" if eff_cost >= 0.01 else f"{prefix}${eff_cost:.4f}")
    if status_note:
        segments.append(status_note)
    clean_sess_tag = (session_tag or "").strip()
    if clean_sess_tag:
        segments.append(clean_sess_tag)
    clean_notice = (update_notice or "").strip()
    if clean_notice:
        segments.append(clean_notice)
    return " · ".join(segments)


def format_batch_summary(
    items: list[tuple[str, object]],
    *,
    wall_ms: int | None = None,
    update_notice: str | None = None,
    user_config: dict[str, object] | None = None,
    lang: str | None = None,
) -> str:
    """Format multi-task batch output with strictly ONE summary ⚡ AO receipt."""
    esc_count = sum(1 for _, r in items if getattr(r, "ok", False) and getattr(r, "needs_brain_decision", False))
    ok_count = sum(1 for _, r in items if getattr(r, "ok", False) and not getattr(r, "needs_brain_decision", False))
    partial_count = sum(1 for _, r in items if not getattr(r, "ok", False) and getattr(r, "partial", False))
    esc_part = f", {esc_count} escalated [NEEDS_BRAIN_DECISION]" if esc_count else ""
    partial_part = f", {partial_count} partial" if partial_count else ""
    sections = [f"=== offload_batch complete: {ok_count}/{len(items)} succeeded{partial_part}{esc_part} ==="]
    for label, res in items:
        sections.append(f"\n## [{label}]\n{res.format_for_brain(include_receipt=False)}")
    if items:
        targets = [
            f"{r.backend}/{f'{r.model}:{r.thinking}' if r.model else f'default:{r.thinking}'}"
            for _, r in items
        ]
        total_shielded = sum(getattr(r, "shielded_tokens", 0) or 0 for _, r in items)
        total_cost = sum(getattr(r, "cost_usd", 0.0) for _, r in items if getattr(r, "cost_usd", 0.0) > 0)
        elapsed_ms = wall_ms if wall_ms is not None else max((getattr(r, "duration_ms", 0) for _, r in items), default=0)
        status_note = f"{ok_count}/{len(items)} ok" if ok_count < len(items) else ""
        sample = "\n".join(
            f"{getattr(r, 'lang_hint', '') or ''} {getattr(r, 'text', '') or ''}"[:400]
            for _, r in items
        )
        rec_cfg = get_receipt_config(user_config, cli_lang=lang, sample_text=sample)
        sections.append(
            "\n"
            + format_ao_receipt(
                len(items),
                targets,
                duration_ms=elapsed_ms,
                shielded_tokens=total_shielded,
                cost_usd=total_cost,
                label="worker",
                status_note=status_note,
                update_notice=update_notice,
                style=str(rec_cfg["style"]),
                mode=str(rec_cfg["mode"]),
                lang=str(rec_cfg["resolved_lang"]),
                redact_targets=bool(rec_cfg["redact_targets"]),
            )
        )
        try:
            import session_hygiene as _sh

            disps = [getattr(r, "hygiene_disposition", None) for _, r in items]
            h_note = _sh.format_batch_hygiene_notice(disps, lang=str(rec_cfg["resolved_lang"]))
            if h_note:
                sections.append(h_note)
        except Exception:
            pass
    return "\n".join(sections)
