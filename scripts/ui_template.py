#!/usr/bin/env python3
"""Self-contained bilingual I18N, SVG iconfont, and HTML/CSS/JS template for local Web UI.

Strict leaf module (`LEAF_MODULES` compliant: pure Python stdlib only).
"""

from __future__ import annotations

import json
import pathlib
import secrets


def _load_ui_version() -> str:
    try:
        meta = json.loads((pathlib.Path(__file__).resolve().parent.parent / "plugin.json").read_text(encoding="utf-8"))
        ver = str(meta.get("version") or "").strip()
        if ver:
            return ver
    except Exception:
        pass
    return "2.10.0"


_UI_VERSION = _load_ui_version()

I18N: dict[str, dict[str, str]] = {
    "en": {
        "app.title": "agent-offload",
        "app.pageTitle": "agent-offload · Local Audit Dashboard",
        "app.badge": f"v{_UI_VERSION} · local-only",
        "nav.overview": "Overview",
        "nav.activity": "Activity",
        "nav.plugins": "Plugins",
        "nav.system": "System",
        "header.today": "Today",
        "header.7d": "7d",
        "header.all": "All",
        "header.auto": "Live 3s",
        "header.refresh": "Refresh",
        "header.theme": "Toggle theme",
        "header.lang": "中文 / EN",
        "kpi.shielded": "Brain Tokens Saved",
        "kpi.saved": "Est. USD Saved",
        "kpi.quotaProtected": "Flagship Calls Offloaded",
        "kpi.refSaved": "ref saved",
        "kpi.lowRoi": "low ROI",
        "kpi.billing": "billing",
        "kpi.cache": "KV Cache Hit Rate",
        "kpi.guardrails": "Safety Catches",
        "kpi.viewGuardrails": "View details →",
        "kpi.spend": "Cross-CLI Today Spend",
        "kpi.runs": "runs",
        "kpi.workerSpent": "Worker spent",
        "kpi.wasted": "Wasted",
        "kpi.unmetered": "unreported",
        "kpi.native": "Native",
        "kpi.fallbacks": "Fallbacks",
        "kpi.clean": "clean",
        "kpi.tokens": "tok",
        "kpi.cap": "cap",
        "kpi.unlimited": "no cap",
        "tip.kpiShielded": "Context tokens (file scans, diffs, logs) handled by cheap workers instead of filling your flagship Brain context window.",
        "tip.kpiSaved": "Estimated cost avoided compared to running those same reads/reviews directly on your flagship Brain model.",
        "tip.kpiCache": "Percentage of worker input tokens served from prompt KV cache. Higher hit rate means faster responses and lower input cost.",
        "tip.kpiGuardrails": "Code-enforced safety interceptions (read-only violations, review round caps, burst nudges, or flagship leaks).",
        "tip.kpiSpend": "Combined local worker API spend recorded today across all coding CLIs (pi, codex, grok, claude, etc.).",
        "tip.funnel": "Breakdown of time, tokens kept off your Brain, and failure/waste share grouped by task scene (research, exec, review-diff, etc.).",
        "tip.funnelDuration": "Share of total worker execution time spent in each scene, plus median run latency.",
        "tip.funnelTokens": "Total worker tokens processed and how much context was kept out of the flagship Brain.",
        "tip.funnelWaste": "Failed or timed-out runs and their share of wasted spend.",
        "tip.chains": "Multi-step workflows linked together via --session-id or --handoff-from.",
        "tip.traces": "Full per-turn execution logs (prompts, tool calls, timing) saved locally for debugging.",
        "tip.preset": "Quickly toggle built-in specialist roles: Essentials (balanced defaults), Minimal (core only), or All (every built-in role enabled).",
        "tip.pools": "Ordered fallback model pools used when dispatching worker, review, or fast tasks.",
        "tip.guardrails": "Circuit breaker pauses failing backends temporarily; Review Rounds enforces the max_rounds=2 anti-loop cap.",
        "tip.sh.master": "Opt-in cleanup for worker sessions created by agent-offload (default OFF). ONLY touches sessions created by AO itself — never touches your manual interactive chats or sessions passed via --session-id.",
        "tip.sh.timing": "Cooling 10 min (Recommended): keeps the worker session briefly so follow-ups and 270s Warm-Session KV Cache still work, then backs up & removes it automatically. Immediate: removes right after clean completion (gives up 270s KV cache reuse on that backend).",
        "tip.sh.backup": "Before removing any session from an external CLI sidebar, AO saves metadata to local SQLite (sessions.db) and the transcript/snapshot to a compressed backup for N days (default 7d). OpenCode & Pi support lossless CLI restore; Grok/Claude/Codex/Gemini support full reading + 1-click context carry-over.",
        "tip.sh.keepError": "When ON (recommended), failed, timed-out, guard-violation, or dirty-worktree runs are NEVER auto-deleted so debugging evidence stays intact.",
        "tip.sh.keepNeedsInput": "When ON (recommended), paused needs_input checkpoints are NEVER auto-deleted until resumed or dismissed, preventing wasted tokens.",
        "tip.sh.keepTakeover": "When ON (recommended), AO checks if you opened and continued chatting in the sidebar after AO finished; if modified, auto-cleanup is immediately cancelled and the session is protected as User Takeover.",
        "tip.sh.sessionsView": "Zero black-box transparency: inspect every external worker session AO created — still active in CLI, cooling down, backed up locally (with expiry countdown), pinned, or unmanaged historical headless runs.",
        "tip.sh.unmanaged": "Pre-existing headless sessions (e.g., older Grok headless runs or dead .worktrees/ao-* folders) created before AO tracked them. Never auto-deleted — clean only on explicit confirmation.",
        "audit.viewSessions": "Worker Sessions",
        "sh.title": "Worker Session Hygiene & Local Backup",
        "sh.desc": "Control whether AO automatically removes its own disposable subagent chats from external CLI sidebars (Grok / OpenCode / Gemini / Pi) after backing them up locally.",
        "sh.autoCleanup": "Auto-cleanup AO-created worker sessions",
        "sh.timing": "Cleanup timing",
        "sh.timingIdle": "After cooling window (Recommended — keeps follow-ups & 270s KV cache)",
        "sh.timingImmediate": "Immediately after completion (gives up 270s KV cache reuse)",
        "sh.graceMin": "Cooling window (minutes)",
        "sh.backupBefore": "Back up to local SQLite + gzip before removing",
        "sh.retentionDays": "Local backup retention",
        "sh.days": "{d} days",
        "sh.keepError": "Keep failed / timed-out / dirty-tree sessions for debugging",
        "sh.keepNeedsInput": "Keep paused needs_input sessions awaiting resume",
        "sh.keepTakeover": "Cancel auto-cleanup if you reply in that sidebar chat manually",
        "sh.saveBtn": "Save Hygiene Settings",
        "sh.saved": "Worker session hygiene settings saved.",
        "sh.tipsTitle": "Important Tips & Trade-offs",
        "sh.tipsBody": "• Scope: Only AO-created sessions are eligible — manual chats and explicit --session-id sessions are NEVER touched.\n• Cache & Usage: Immediate mode skips 270s Warm-Session KV cache reuse; third-party local usage stats (e.g. `grok usage`) may exclude deleted chats.\n• Backup & Restore: Stored locally in SQLite + gzip for {d}d (pin any item to keep forever). OpenCode & Pi restore losslessly; Grok/Claude/Codex/Gemini restore via readable transcript + 1-click context carry-over.",
        "sh.autoOn": "AUTO: ON",
        "sh.autoOff": "AUTO: OFF",
        "sh.statSummary": "{a} active · {b} backed up · {sz}",
        "sh.confirmDelBak": "Permanently delete this local backup? This cannot be undone.",
        "sh.tipActView": "Inspect the saved prompt & worker output in the side drawer",
        "sh.tipActPin": "Protect from auto-cleanup and 7-day backup expiry",
        "sh.tipActClean": "Back up locally first, then remove from the external CLI sidebar",
        "sh.tipActRestore": "Import this backup back into the native CLI store",
        "sh.tipActCarryover": "Copy a context carry-over prompt to continue without re-scanning",
        "sh.tipActDelBak": "Permanently remove this local backup archive",
        "sh.capsTitle": "Backend Cleanup & Restore Support",
        "sh.filterAll": "All",
        "sh.filterActive": "Active in CLI",
        "sh.filterCooling": "Cooling",
        "sh.filterBackedUp": "Backed Up",
        "sh.filterPinned": "Pinned",
        "sh.filterUnmanaged": "Unmanaged History",
        "sh.pruneUnmanagedBtn": "Backup & Clean Unmanaged",
        "sh.pruneDeadWtBtn": "Clean Dead Worktrees Only",
        "sh.empty": "No AO worker sessions tracked yet. Dispatch a task to see live status & backup state here.",
        "sh.emptyUnmanaged": "No unmanaged historical headless sessions found.",
        "sh.colBackend": "Backend",
        "sh.colTitle": "Session / Task",
        "sh.colState": "Status",
        "sh.colBackup": "Backup",
        "sh.colActions": "Actions",
        "sh.stateActive": "Running / Active",
        "sh.stateCooling": "Cooling ({m}m left)",
        "sh.stateKept": "Kept in CLI",
        "sh.stateBackedUp": "Cleaned · Backed Up",
        "sh.statePurged": "Purged",
        "sh.stateTakeover": "User Takeover (Protected)",
        "sh.stateUnsupported": "Kept (CLI has no delete)",
        "sh.backupNone": "Not backed up",
        "sh.backupDays": "{d}d left · {sz}",
        "sh.backupPinned": "Pinned forever · {sz}",
        "sh.btnView": "View",
        "sh.btnPin": "Pin",
        "sh.btnUnpin": "Unpin",
        "sh.btnClean": "Backup & Clean",
        "sh.btnRestore": "Restore to CLI",
        "sh.btnCarryover": "Copy Context",
        "sh.btnDelBak": "Delete Backup",
        "sh.drawerTitle": "Worker Session Backup",
        "sh.carryoverCopied": "Restored context carry-over prompt copied to clipboard.",
        "sh.restoredOk": "Session restored successfully.",
        "sh.cleanedOk": "Session backed up & removed from external CLI.",
        "sh.prunedMsg": "Cleaned {n} session(s) (backed up for {d}d).",
        "sh.confirmPrune": "Backup & remove {n} historical headless session(s) from external CLI sidebars? (Manual interactive chats are excluded.)",
        "sh.colCwd": "Workspace / CWD",
        "sh.tagDeadWt": "Dead Worktree",
        "sh.tagHeadless": "Headless",
        "sh.tagPin": "PIN",
        "sh.drawerPrompt": "Prompt",
        "sh.drawerOutput": "Worker Output",
        "sh.remoteHidden": "Worker session transcripts & cleanup actions are localhost-only and hidden in remote view.",
        "sh.capAutoRestore": "auto + restore",
        "sh.capAutoBackup": "auto + backup",
        "sh.capZero": "0-footprint",
        "sh.capNoDelete": "no CLI delete",
        "overview.runningTitle": "Active & Attention-Needed Jobs",
        "overview.openActivity": "Open Jobs →",
        "overview.recentTitle": "Recent Activity",
        "overview.viewAll": "View all",
        "overview.recentEmpty": "No offload runs recorded in this time range yet.",
        "jobs.title": "Async Jobs",
        "jobs.jobId": "Job ID",
        "jobs.status": "Status",
        "jobs.scene": "Scene",
        "jobs.pid": "PID",
        "jobs.note": "Note",
        "jobs.actions": "Actions",
        "jobs.count": "jobs",
        "jobs.empty": "No async jobs yet. Dispatch one via `offload.py start` or `offload_start`.",
        "jobs.brief": "Brief",
        "jobs.cancel": "Cancel",
        "jobs.partial": "partial harvested",
        "jobs.detail": "Job detail",
        "jobs.filterAll": "All",
        "jobs.filterActive": "Active & Needs Input",
        "jobs.filterCompleted": "Completed",
        "jobs.filterFailed": "Failed & Stopped",
        "jobs.searchPlaceholder": "Search jobs…",
        "jobs.pause.title": "Paused — Action Required",
        "jobs.pause.clarification": "Clarification",
        "jobs.pause.authLogin": "Auth Login",
        "jobs.pause.captcha": "CAPTCHA",
        "jobs.pause.approval": "Human Approval",
        "jobs.pause.choicesHint": "Pick a choice to fill the resume command:",
        "jobs.pause.brainHint": "Brain can also resume clarification programmatically via offload(resume_from_job=\"...\").",
        "jobs.pause.ttyHint": "Human TTY confirmation required — MCP programmatic approval is blocked.",
        "jobs.pause.externalUrlWarn": "External HTTPS action URL (verify domain before opening manually):",
        "jobs.pause.blockedUrlWarn": "Blocked unsafe/local action_url (only external https:// URLs are shown).",
        "jobs.pause.expiresIn": "Expires in",
        "jobs.pause.expired": "Expired — start a fresh job",
        "jobs.pause.resumedBy": "Resumed by",
        "jobs.pause.copyCmd": "Copy CLI Command",
        "jobs.pause.copyUrl": "Copy URL",
        "audit.title": "Activity & Traces",
        "audit.viewEvents": "Events",
        "audit.viewChains": "Task Chains",
        "audit.viewJobs": "Async Jobs",
        "audit.chainId": "Chain",
        "audit.chainStages": "Stages",
        "audit.chainSteps": "Steps",
        "audit.chainsEmpty": "No multi-step task chains yet (link phases with --session-id or --handoff-from).",
        "audit.time": "Time",
        "audit.repo": "Repo",
        "audit.scene": "Scene",
        "audit.backendModel": "Backend / Model",
        "audit.outcome": "Outcome",
        "audit.durTurns": "Dur / Turns",
        "audit.cacheShielded": "Cache / Saved",
        "audit.cost": "Cost",
        "audit.message": "Message",
        "audit.empty": "No matching audit events.",
        "audit.tracePicker": "Recent traces",
        "audit.pickTrace": "Traces",
        "audit.noTraces": "No trace files found",
        "funnel.title": "Usage by Scene",
        "funnel.scene": "Scene",
        "funnel.scenesUnit": "scenes",
        "funnel.duration": "Time Share",
        "funnel.tokens": "Tokens (Brain Saved)",
        "funnel.waste": "Failures & Waste",
        "funnel.median": "med",
        "funnel.ok": "ok",
        "funnel.shielded": "saved",
        "funnel.stall": "stalled",
        "funnel.empty": "No scene usage data in this window.",
        "filters.allRepos": "All repos",
        "filters.allScenes": "All scenes",
        "filters.allBackends": "All backends",
        "filters.allOutcomes": "All outcomes",
        "filters.guardrailOnly": "Safety catches only",
        "filters.search": "Search",
        "filters.searchPlaceholder": "Search events…",
        "filters.reset": "Reset",
        "pager.showing": "Showing",
        "pager.of": "of",
        "pager.total": "total in window",
        "pager.prev": "Prev",
        "pager.next": "Next",
        "pager.page": "Page",
        "backends.title": "Backends & Model Pools",
        "backends.backend": "Backend",
        "backends.status": "Status",
        "backends.boundWorker": "Bound Worker",
        "backends.notes": "Cold-Start & Guard Notes",
        "backends.poolsHeading": "Fallback Model Pools",
        "backends.workerPool": "worker_pool",
        "backends.reviewPool": "review_pool",
        "backends.fastPool": "fast_pool",
        "backends.poolEmpty": "Not configured",
        "backends.rawPools": "Raw role_pool JSON",
        "billing.api": "API",
        "billing.subscription": "Subscription",
        "billing.free": "Free",
        "billing.unknown": "Unknown",
        "guard.title": "Safety, Updates & Host Setup",
        "guard.sectionGuardrails": "Safety State & Resets",
        "guard.resetBreaker": "Reset Breaker",
        "guard.resetRounds": "Reset Rounds",
        "guard.resetBudget": "Reset Today Budget",
        "guard.confirmAgain": "Confirm reset?",
        "guard.breakerSummary": "Circuit breaker entries",
        "guard.roundsSummary": "Tracked review loops",
        "guard.rawState": "Raw breaker.json & rounds.json",
        "guard.stateDir": "State directory",
        "guard.snippets": "Host MCP & Hook Snippets",
        "guard.antigravity": "Antigravity MCP",
        "guard.claudeCode": "Claude Code MCP",
        "guard.codex": "Codex MCP",
        "guard.claudeHook": "Claude Code Hook",
        "guard.cursor": "Cursor MCP",
        "guard.cursorHook": "Cursor Hook",
        "drawer.title": "Details",
        "drawer.close": "Close (Esc)",
        "drawer.eventDetail": "Audit event",
        "drawer.jobDetail": "Job detail",
        "drawer.chainDetail": "Task chain",
        "drawer.chainStages": "Stage breakdown",
        "drawer.timestamp": "Timestamp",
        "drawer.repo": "Repo",
        "drawer.scene": "Scene",
        "drawer.backend": "Backend",
        "drawer.model": "Model",
        "drawer.duration": "Duration",
        "drawer.turns": "Turns",
        "drawer.shielded": "Brain tokens saved",
        "drawer.cost": "Cost",
        "drawer.wasted": "Wasted (USD)",
        "drawer.telemetry": "Usage reporting",
        "drawer.metered": "reported",
        "drawer.unmetered": "unreported",
        "drawer.cacheHit": "Cache hit",
        "drawer.status": "Status",
        "drawer.guardrail": "Safety message",
        "drawer.rawJson": "Raw JSON",
        "drawer.copyJson": "Copy JSON",
        "drawer.copyBrief": "Copy Brief",
        "drawer.copyTrace": "Copy Trace",
        "drawer.brief": "Brief",
        "drawer.turnDurations": "Turn durations",
        "drawer.loadTrace": "Load trace",
        "drawer.noTrace": "No trace attached to this job.",
        "drawer.traceCard": "Trace log",
        "drawer.empty": "Nothing selected.",
        "hint.slash": "Press / to search",
        "hint.esc": "Press Esc to close",
        "status.working": "working",
        "status.completed": "completed",
        "status.needs_input": "needs input",
        "status.escalated": "escalated",
        "status.partial_timeout": "partial timeout",
        "status.failed": "failed",
        "status.blocked": "blocked",
        "status.interrupted": "interrupted",
        "status.stopped": "stopped",
        "status.timeout": "timeout",
        "status.ready": "ready",
        "status.unbound": "unbound",
        "status.missing": "missing",
        "status.ok": "ok",
        "status.error": "error",
        "status.config_error": "config error",
        "status.read_only_violation": "read-only violation",
        "status.max_rounds_exceeded": "max rounds",
        "status.circuit_breaker_tripped": "breaker tripped",
        "status.stall_detected": "stalled",
        "status.stall_escalated": "stalled",
        "status.guardrail": "safety",
        "status.disabled": "disabled",
        "status.needs_login": "needs login",
        "status.runtime_missing": "runtime missing",
        "status.hash_mismatch": "hash mismatch",
        "status.quarantined": "quarantined",
        "status.quota_cooldown": "quota cooldown",
        "status.deprecated": "deprecated",
        "status.yanked": "yanked",
        "status.up_to_date": "up to date",
        "status.update_available": "update available",
        "status.restart_required": "restart required",
        "status.just_upgraded": "just upgraded",
        "plugins.title": "Plugins Center (Local-Only)",
        "plugins.preset": "Built-in Preset",
        "plugins.preset.essentials": "Essentials",
        "plugins.preset.minimal": "Minimal",
        "plugins.preset.all": "All",
        "plugins.presetConfirm": "Apply preset",
        "plugins.presetCancel": "Cancel",
        "plugins.searchPlaceholder": "Search plugins…",
        "plugins.kindAll": "All",
        "plugins.kindConnector": "Connectors",
        "plugins.kindRole": "Roles",
        "plugins.kindPack": "Packs",
        "plugins.kindHost": "Hosts",
        "plugins.browse": "Browse Marketplace ↗",
        "plugins.cliGuide": "Install via CLI",
        "plugins.colName": "Plugin & Kind",
        "plugins.colToggle": "Status",
        "plugins.colHealth": "Health",
        "plugins.colActions": "Inspect",
        "plugins.builtinGroup": "Built-in Plugins",
        "plugins.externalGroup": "Installed External Plugins",
        "plugins.noExternal": "No external plugins installed yet. Browse agentoffload.dev/plugins/ and install via CLI.",
        "plugins.noMatch": "No plugins match the current search or category filter.",
        "plugins.cacheMissing": "No local catalog cache. Run `offload.py plugin refresh` or browse agentoffload.dev/plugins/.",
        "plugins.cacheOffline": "Offline cache",
        "plugins.cacheBundled": "Bundled read-only catalog · run `offload.py plugin refresh` to sync latest",
        "plugins.inspect": "Audit",
        "plugins.enable": "On",
        "plugins.disable": "Off",
        "plugins.drawerTitle": "Plugin Security & Diagnostic Audit",
        "plugins.drawerPermissions": "Approved Permissions",
        "plugins.drawerTelemetry": "Local Empirical Score",
        "plugins.drawerNoScore": "No local runs recorded yet (`offload.py scores list`).",
        "plugins.drawerCliTitle": "CLI-Gated Install & Removal (Zero HTTP RCE)",
        "plugins.drawerCliNote": "Remote downloads, updates, and credential purges are strictly CLI/TTY-gated. Copy a command below to run in your terminal:",
        "plugins.field.id": "Plugin ID",
        "plugins.field.origin": "Origin",
        "plugins.field.kind": "Kind / Subtype",
        "plugins.field.version": "Version",
        "plugins.field.health": "Health",
        "plugins.field.trustTier": "Trust Tier",
        "plugins.field.transport": "Transport",
        "plugins.field.sha256": "Tree SHA-256",
        "plugins.field.detail": "Diagnostic Detail",
        "plugins.copy": "Copy",
        "plugins.copied": "Copied",
        "plugins.toggleBlocked": "Toggle refused",
        "plugins.checkNow": "Check updates",
        "plugins.checking": "Checking…",
        "plugins.updateAll": "Update all ({n})",
        "plugins.updateOne": "Update",
        "plugins.updating": "Updating…",
        "plugins.reviewUpdate": "Review update",
        "plugins.pin": "Pin version",
        "plugins.unpin": "Unpin",
        "plugins.pinnedBadge": "Pinned",
        "plugins.localDevBadge": "Local / Dev",
        "plugins.updateAvailBadge": "Update {ver}",
        "plugins.breakingBadge": "Breaking",
        "plugins.escalationBadge": "New perms",
        "plugins.rollback": "Rollback ({ver})",
        "plugins.rollbackNote": "Code-only rollback to verified backup (auto-pins version; plugin data and credentials are preserved).",
        "plugins.drawerUpdateTitle": "Update Available",
        "plugins.drawerSafeNote": "Zero permission escalation and non-breaking. Safe to update in 1 click.",
        "plugins.drawerReviewNote": "Requires terminal approval due to new permissions or breaking/auth changes. Copy this hash-pinned command:",
        "plugins.drawerEscalations": "New permissions requested",
        "plugins.drawerBreaking": "Breaking / Auth migration notes",
        "plugins.releaseNotes": "View Release Notes ↗",
        "plugins.authMigrationBanner": "Re-authentication required after update: {ids}. Run plugin login / doctor in your terminal.",
        "plugins.checkedUpToDate": "All plugins are up to date.",
        "plugins.checkedFound": "Found {n} plugin update(s).",
        "plugins.updateSuccess": "Updated {n} plugin(s).",
        "plugins.updatePartial": "Updated {ok}; {blocked} require CLI review.",
        "plugins.rollbackDone": "Rolled back {id} to {ver} (pinned).",
        "plugins.pinSaved": "Pin status updated.",
        "update.policyTitle": "Auto-Upgrade Policy",
        "update.modeLabel": "Core update mode",
        "update.modeAuto": "Auto",
        "update.modeNotify": "Notify",
        "update.modeOff": "Off",
        "update.pluginsToggle": "Auto-upgrade installed plugins",
        "update.pluginsHint": "Privilege escalations & yanked plugins are never auto-approved.",
        "update.cliApplyNote": "Manual apply (CLI-gated):",
        "update.saved": "Saved",
        "update.saveFailed": "Save failed",
        "update.lastStatus": "Status",
        "toast.copied": "Copied to clipboard",
        "toast.copyFailed": "Clipboard copy failed",
        "toast.resetDone": "Safety state reset",
        "toast.jobCancelled": "Job cancel signal sent",
        "toast.pluginUpdated": "Plugin state updated",
        "toast.presetApplied": "Preset applied",
        "toast.refreshFailed": "Refresh failed",
        "toast.actionFailed": "Action failed",
        "guardReason.edit_burst": "edit burst",
        "guardReason.shell_explore_burst": "explore burst",
        "guardReason.context_rot_nudge": "large read nudge",
        "guardReason.read_only_violation": "read-only violation",
        "guardReason.max_rounds_exceeded": "max rounds",
        "guardReason.stall_detected": "stalled",
        "guardReason.inherit_subagent_blocked": "bare inherit blocked",
        "guardReason.l0_drift": "tiny-task nudge",
        "guardReason.policy_error": "policy error",
        "guardReason.headless_mcp_permission_blocked": "headless MCP blocked",
        "guardReason.circuit_breaker_tripped": "breaker tripped",
        "guardReason.config_error": "config error",
        "guardReason.flagship_leak_detected": "flagship leak blocked",
        "pulse.kvWarm": "Brain KV Warm",
        "pulse.kvCooling": "Brain KV Cooling",
        "pulse.workersReady": "workers ready",
        "pulse.noWorkers": "No ready workers",
        "pulse.sceneHint": "Click a scene to inspect runs",
        "uiSvc.title": "Local Dashboard Service",
        "uiSvc.statusRunning": "Running",
        "uiSvc.autoStart": "Auto-start with agent-offload",
        "uiSvc.autoStartHint": "Keep a single local instance ready on CLI/MCP use (zero duplicate ports).",
        "uiSvc.idleLabel": "Auto-stop when idle",
        "uiSvc.idleAlways": "Always on",
        "uiSvc.idle30": "30m",
        "uiSvc.idle60": "60m",
        "uiSvc.stopBtn": "Stop Service",
        "uiSvc.stopConfirm": "Confirm Stop?",
        "uiSvc.stoppedToast": "Dashboard service stopping — run `offload.py ui` to reopen.",
        "uiSvc.savedToast": "Dashboard service settings saved",
        "nav.models": "Models",
        "nav.short.overview": "Home",
        "nav.short.models": "Models",
        "nav.short.activity": "Logs",
        "nav.short.plugins": "Plugins",
        "nav.short.system": "System",
        "kpi.directRatio": "Brain Direct Ratio",
        "kpi.directRatioOffloaded": "Offloaded",
        "kpi.directRatioNa": "n/a (subagent-only)",
        "tip.kpiDirectRatio": "Share of observed file reads/edits handled directly by the flagship Brain vs offloaded to cheap workers. Lower means better context shielding.",
        "action.title": "Needs Your Attention",
        "action.degraded": "Degraded model: {target} @ {scene} (score {score})",
        "action.switchModel": "Switch Model →",
        "action.fallbackWarn": "Routing warning: {msg}",
        "action.managePools": "Manage Pools →",
        "action.budgetWarn": "Today's spend reached {pct}% of your daily budget cap.",
        "onboard.title": "Get Started in 3 Steps",
        "onboard.sub": "Bind cheap worker models, connect your IDE, and verify with a 2s smoke test.",
        "onboard.step1": "1. Scan & pick cheap models",
        "onboard.step2": "2. Connect host IDE snippets",
        "onboard.step3": "3. Run a 2s smoke check",
        "onboard.scanBtn": "Scan Models Now",
        "onboard.hostBtn": "Open Host Setup",
        "breakdown.title": "Performance Breakdown",
        "breakdown.byModel": "By Model",
        "breakdown.byRepo": "By Repo",
        "breakdown.model": "Model",
        "breakdown.repo": "Repository",
        "breakdown.runs": "Runs (OK/Fail)",
        "breakdown.avgDur": "Avg Dur",
        "breakdown.shielded": "Shielded",
        "breakdown.cost": "Cost",
        "breakdown.cache": "Cache",
        "breakdown.empty": "No runs in this window yet.",
        "models.title": "Models & Routing Control",
        "models.demotionLabel": "Quality Demotion",
        "models.demotionWarn": "Warn Only",
        "models.demotionAuto": "Auto Same-Tier",
        "models.demotionSaved": "Quality demotion set to {mode}",
        "models.scanBtn": "Scan Installed Models",
        "models.scanning": "Scanning…",
        "models.scanDone": "Found {count} safe cheap candidates",
        "models.poolsTitle": "Role Pools (Primary → Backup)",
        "models.poolsHint": "Set primary, reorder fallback priority, add discovered cheap models, or run a 2s smoke check. Flagship models are blocked in code.",
        "models.primaryBadge": "Primary",
        "models.backupBadge": "Backup #{n}",
        "models.setPrimary": "Primary",
        "models.moveUp": "Up",
        "models.moveDown": "Down",
        "models.smokeBtn": "Test",
        "models.testing": "Testing…",
        "models.smokeOk": "OK · {ms}",
        "models.smokeFail": "Failed: {err}",
        "models.removeBtn": "Remove",
        "models.addPlaceholder": "Pick a safe model to add…",
        "models.addBtn": "+ Add",
        "models.poolSaved": "Updated {role} pool",
        "models.scorecardTitle": "4-Channel SLO Health",
        "models.scoreFilterAll": "All",
        "models.scoreFilterDegraded": "Degraded",
        "models.scoreFilterTrusted": "Trusted",
        "models.scoreFilterBlocked": "Blocked",
        "models.resetAllScores": "Reset All Scores",
        "models.resetAllConfirm": "Confirm Reset All?",
        "models.colTarget": "Target",
        "models.colScene": "Scene",
        "models.colScore": "Score",
        "models.colBand": "Band",
        "models.colSamples": "Samples",
        "models.colReliability": "Reliability",
        "models.colEwma": "Avg Speed / Cost",
        "models.colActions": "Actions",
        "models.band.trusted": "Trusted",
        "models.band.standard": "Standard",
        "models.band.degraded": "Degraded",
        "models.leakBlocked": "Flagship Leak Blocked",
        "models.unblockBtn": "Unblock",
        "models.unblockDone": "Cleared leak breaker for {target}",
        "models.resetBtn": "Reset",
        "models.resetConfirm": "Confirm?",
        "models.resetDone": "Reset score for {target}",
        "models.resetAllDone": "All empirical scores cleared",
        "models.noScores": "No empirical scores recorded yet. Complete runs or rate outputs in Activity.",
        "models.routeGroupsTitle": "Route Groups (Model Gateways)",
        "models.noRouteGroups": "No virtual route groups configured.",
        "models.observable": "Observable",
        "models.opaque": "Opaque upstream",
        "models.sticky": "Cache sticky",
        "feedback.prompt": "Rate this worker output",
        "feedback.up": "Helpful",
        "feedback.down": "Poor",
        "feedback.savedUp": "Upvoted · score {score} ({delta})",
        "feedback.savedDown": "Downvoted · score {score} ({delta})",
        "feedback.already": "You already submitted this vote for this run.",
        "feedback.disabled": "Local learning is disabled in config.",
        "verdict.healthyTitle": "Everything looks healthy",
        "verdict.healthySub": "KV cache {kv}% · {ready}/{total} workers ready.",
        "verdict.actionTitle": "Action recommended",
        "verdict.attentionTitle": "Worth a quick check",
        "verdict.emptyTitle": "Ready to offload in 1 step",
        "verdict.emptySub": "Scan installed cheap models or connect your host IDE to start shielding Brain context.",
        "verdict.optimizeBtn": "Diagnose & Fix",
        "verdict.guardrailsChip": "{count} safety catches",
        "verdict.viewCatches": "Inspect catches",
        "models.expertMode": "Expert Mode",
        "models.simpleSub": "3 everyday intents at a glance. Toggle Expert Mode for manual pool order, full scorecard & gateways.",
        "models.intent.worker": "Coding & Exploration",
        "models.intent.workerDesc": "Multi-file research, scoped edits & general worker tasks",
        "models.intent.review_pool": "Code Review & Audits",
        "models.intent.review_poolDesc": "Adversarial diff review, plan checks & blind architecture plans",
        "models.intent.fast": "Fast Summaries",
        "models.intent.fastDesc": "Tool-less extraction, formatting & <1s API tasks",
        "models.statusHealthy": "Healthy",
        "models.statusWarn": "No backup",
        "models.statusDegraded": "Needs attention",
        "models.statusEmpty": "Not configured",
        "models.scoreFilterTimeout": "Timeout-Starved",
        "models.scoreFilterTransport": "Transport / Defect",
        "models.scoreFilterHealthy": "Healthy",
        "models.demotionOff": "Deterministic",
        "models.deterministicBadge": "Deterministic Priority · Outage Failover Only",
        "models.pinsLabel": "Scene Pins",
        "models.pinBadge": "Pinned",
        "models.unpinBtn": "Unpin",
        "models.unpinnedToast": "Cleared scene pin for {scene}",
        "slo.colTarget": "Target",
        "slo.colScene": "Scene",
        "slo.colStatus": "SLO Diagnosis",
        "slo.colSuccess": "Success (N)",
        "slo.colChannels": "Timeouts / Outages / Defects",
        "slo.colLatency": "p50 / p90 · Cost",
        "slo.colActions": "Actions",
        "slo.status.healthy": "Healthy",
        "slo.status.warming_up": "Warming Up",
        "slo.status.timeout_starved": "Timeout-Starved",
        "slo.status.flaky_transport": "Flaky Transport",
        "slo.status.defect_prone": "Defect-Prone",
        "slo.status.blocked": "Blocked",
        "slo.contract.mcpUnsuitable": "MCP >165s",
        "slo.contract.tight": "Tight SLA",
        "slo.resetBtn": "Reset Window",
        "slo.resetConfirm": "Confirm Reset?",
        "slo.resetAllBtn": "Reset All Windows",
        "slo.resetAllConfirm": "Confirm Reset All?",
        "slo.resetDone": "Reset diagnostic window for {target} (audit history preserved)",
        "slo.resetAllDone": "Reset all diagnostic windows (audit history preserved)",
        "slo.issue.timeout_starved": "Timeout-starved: {target} @ {scene} ({rate}% timeout · p90 {p90})",
        "slo.issue.flaky_transport": "Flaky transport: {target} @ {scene} ({rate}% outages)",
        "slo.issue.defect_prone": "Defect-prone: {target} @ {scene} ({rate}% defects)",
        "slo.issue.safety_blocked": "Safety blocked: {target} @ {scene}",
        "opt.drawerTitle": "Diagnose & Fix",
        "opt.empty": "All active pools look healthy — no config changes needed.",
        "opt.applyBtn": "Apply Selected",
        "opt.applying": "Applying…",
        "opt.noneSelected": "Select at least one action to apply.",
        "opt.appliedToast": "Applied {count} fix(es) and persisted to config.",
        "opt.staleToast": "Plan changed since load — refreshed latest proposals.",
        "opt.advisoriesTitle": "Read-Only Advisories",
        "opt.before": "Before",
        "opt.after": "After",
        "opt.recommended": "Recommended",
        "opt.act.pinFastScene": "Pin {scene} to fast backup ({candidate})",
        "opt.act.raiseGroupTimeout": "Raise CLI/async min timeout for group:{group_id} to {min_timeout_sec}s",
        "opt.act.raiseSceneTimeout": "Raise CLI/async timeout for {scene} to {timeout_sec}s",
        "opt.act.promoteBackup": "Promote healthy backup {candidate} to {role} primary",
        "opt.act.disableLegacyDemotion": "Switch hot path to deterministic priority (disable legacy auto_same_tier)",
        "opt.act.resetSloWindow": "Reset diagnostic SLO window for {target_key} @ {scene}",
        "opt.adv.timeoutContract": "{target} @ {scene} repeatedly hits the {budget}s timeout wall. Note: MCP sync is hard-capped at 165s; pin a fast worker for sync or lower upstream thinking effort / use async `start`.",
        "opt.adv.safetyBlocker": "{target} @ {scene} is blocked by a hard safety/auth rule — audit and unblock manually after fixing the upstream cause.",
        "models.backupsCountOne": "1 backup ready",
        "models.backupsCount": "{count} backups ready",
        "models.noBackup": "Single model (no backup)",
        "models.noSceneData": "No scored runs yet — ready for tasks.",
        "models.openExpert": "Manage in Expert",
        "models.lowSampleHint": "Effective samples < 5 — held at Standard until enough runs accumulate.",
        "kpi.runOne": "run",
        "scenes.filterWrite": "Write access",
        "scenes.access.read": "read",
        "scenes.access.write": "write",
        "scenes.trust.read": "read",
        "scenes.trust.scoped-write": "scoped-write",
        "scenes.trust.external": "external",
        "scenes.source.builtin": "builtin",
        "scenes.source.project": "project",
        "scenes.source.user": "user",
        "scenes.desc.check-plan": "Fact-check Brain's finished plan against repo files before coding",
        "scenes.desc.exec": "Scoped multi-file code edits and targeted tests",
        "scenes.desc.fact-check": "External web verification and evidence table",
        "scenes.desc.fast": "Tool-less text extraction, formatting and <1s API summaries",
        "scenes.desc.independent-plan": "Blind parallel architecture design without Brain's draft",
        "scenes.desc.research": "Read-only multi-file codebase and log exploration",
        "scenes.desc.review-diff": "Adversarial diff audit with HIGH/MEDIUM/LOW findings",
        "scenes.desc.ux-ui-review": "Visual and interaction UX audit for web and UI changes",
        "backends.note.pi": "Lowest cold-start context (~7k tok) + full runtime guard extension (path sandbox, exec write-scope, read-only bash, credential block, wrap-up gate).",
        "backends.note.opencode": "Higher cold-start context (~50k tok, ~7x pi); no native read-only CLI flag or runtime hook (post-run git porcelain/SHA-256 audit only).",
        "backends.note.kimi": "Requires local `/login` and configured model; omits `--auto` on read, no runtime hook (post-run git audit only).",
        "backends.note.claude": "Uses CLI `--permission-mode plan` for read-only scenes + post-run git audit.",
        "backends.note.grok": "Native Grok Build CLI (`grok -p --output-format json`) with `--permission-mode plan` + read-only tool allowlist + native session resume & high KV cache affinity.",
        "backends.note.codex": "Uses OS sandbox (`--sandbox read-only` / `workspace-write`) + post-run git audit; session resume not supported.",
        "backends.note.gemini": "Headless `gemini -p --output-format json` for read-only scenes (never passes `--yolo`; write scenes blocked; post-run git audit).",
        "backends.note.api": "Zero-cold-start stdlib HTTP adapter (<1s for `fast`/pure-text across OpenAI-compat, Anthropic, Gemini, Ollama); tool-less read-only.",
        "backends.note.acp": "Generic ACP protocol worker (JSON-RPC over stdio) with ACP permission callbacks + post-run git audit.",
        "backends.note.custom": "User-defined CLI/ACP command via `OFFLOAD_CUSTOM_CMD` (e.g. Ollama / aider); post-run git audit only.",
        "plugins.cliGuideTitle": "CLI Install Guide",
        "drawer.turnSummary": "{count} turns · avg {avg} · max {max}",
        "drawer.jobTitle": "Job · {id}",
        "drawer.eventTitle": "Event · {scene}",
        "drawer.pluginTitle": "Plugin · {id}",
        "drawer.traceTitle": "Trace · {name}",
        "drawer.chainTitle": "Chain · {id}",
        "models.optimizeHealthyToast": "All active pools look healthy — no swap needed.",
        "models.optimizeHintToast": "Opened Expert Mode to review {count} item(s) needing attention.",
        "settings.title": "Settings & Host Setup",
        "settings.close": "Done",
        "audit.viewScenes": "By Scene",
        "nav.group.workspace": "Workspace",
        "nav.group.routing": "Models & Routing",
        "nav.group.extensions": "Extensions",
        "nav.group.system": "System",
        "nav.collapse": "Collapse sidebar",
        "nav.menu": "Open menu",
        "models.scoreFilterActive": "Active in Pool",
        "models.scoreSearchPlaceholder": "Filter target or scene…",
        "models.noScoresMatch": "No scores match the current filter.",
        "models.resetNone": "No score entry found for {target}.",
        "models.historicalBadge": "Historical",
        "breakdown.searchPlaceholder": "Filter model or repo…",
        "funnel.searchPlaceholder": "Filter scene…",
        "scenes.searchPlaceholder": "Filter scenes…",
        "scenes.filterAll": "All",
        "backends.filterAll": "All",
        "backends.empty": "No backends match the current filter.",
        "jobs.noMatch": "No jobs match the current filter.",
        "chains.noMatch": "No task chains match the current filter.",
        "drawer.thinking": "Thinking",
        "drawer.cacheTokens": "Cache Read / Write",
        "drawer.grayZone": "Gray Zone",
        "drawer.routeGroup": "Route Group",
        "drawer.runId": "Run ID",
        "drawer.targetKey": "Score Target",
        "drawer.observable": "Upstream Model",
        "plugins.subPlugins": "Plugins",
        "plugins.subScenes": "Scenes",
        "scenes.colName": "Scene",
        "scenes.colPool": "Pool",
        "scenes.colAccess": "Access",
        "scenes.colTrust": "Trust Tier",
        "scenes.colRounds": "Max Rounds",
        "scenes.colSource": "Source",
        "scenes.colDesc": "Description",
        "scenes.empty": "No scenes discovered.",
        "opt.bannerTitle": "Auto-optimization applied ({count})",
        "opt.bannerSub": "{tx} · {reason}",
        "opt.bannerViewHistory": "View History",
        "opt.bannerRollback": "Rollback",
        "opt.bannerDismiss": "Dismiss",
        "opt.historyTitle": "Optimization History & Rollback",
        "opt.historyEmpty": "No optimization changes recorded yet.",
        "opt.historyActor.auto": "Auto",
        "opt.historyActor.web_ui": "Web UI",
        "opt.historyActor.agent_cli": "Agent",
        "opt.historyActor.human_cli": "CLI",
        "opt.status.applied": "Applied",
        "opt.status.rolled_back": "Rolled Back",
        "opt.status.partial_rollback": "Partial Rollback",
        "opt.status.superseded_by_tx": "Superseded",
        "opt.status.superseded_by_manual_edit": "Manual Edit",
        "opt.status.superseded_by_rollback": "Overwritten",
        "opt.rollbackBtn": "Rollback",
        "opt.rollbackOk": "Rolled back {tx} ({count} change(s) reverted).",
        "opt.rollbackFailed": "Rollback failed",
        "opt.conflictTitle": "Rollback Conflict Detected",
        "opt.conflictDesc": "One or more fields were modified after this optimization. Choose how to resolve each conflict:",
        "opt.colPath": "Config Key",
        "opt.colOriginal": "Original",
        "opt.colApplied": "Auto Applied",
        "opt.colCurrent": "Current Value",
        "opt.keepCurrentBtn": "Keep Current & Rollback Others",
        "opt.forceRestoreBtn": "Force Restore Original",
        "opt.tombstoneTitle": "Auto-opt paused by human intent:",
        "opt.tombstoneItem": "{kind} ({scene}) until {until}",
        "opt.reenableBtn": "Re-enable",
        "opt.reenabledToast": "Re-enabled auto-optimization for {key}.",
        "opt.policyTitle": "Auto-Optimization Policy",
        "opt.policyModeLabel": "Mode",
        "opt.modeNotify": "Notify (Default)",
        "opt.modeAuto": "Auto",
        "opt.modeOff": "Off",
        "opt.policyGuardSummary": "Trigger: ≥{n} runs & ≥{pct}% timeout · Same billing tier locked · {days}d anti-ping-pong protection",
        "opt.policySaved": "Auto-optimization mode updated.",
        "jobs.dismiss": "Dismiss",
        "jobs.dismissStale": "Dismiss Stale ({count})",
        "jobs.staleBanner": "{count} stale paused job(s) (>24h old) are no longer counted in the live badge.",
        "jobs.dismissedToast": "Paused job dismissed.",
        "jobs.staleDismissedToast": "Dismissed {count} stale paused job(s).",
        "jobs.staleTag": "Stale >24h",
        "jobs.resumedTag": "Resumed",
        "ctx.local": "Local",
        "ctx.remote": "Remote · Guarded",
        "ctx.logout": "Sign Out",
        "ctx.lockedTip": "Locked to localhost (127.0.0.1) for security",
        "ctx.remoteLockedToast": "This high-risk control is locked to localhost (127.0.0.1).",
        "remote.title": "Remote & Mobile Access",
        "remote.desc": "Loopback-only by default. Enable opt-in LAN / TLS / Reverse Proxy access with high-entropy auth and automatic remote privilege locking.",
        "remote.modeLabel": "Listen Mode",
        "remote.modeLoopback": "Loopback Only (127.0.0.1)",
        "remote.modeLan": "LAN Dual-Mode (0.0.0.0)",
        "remote.modeProxy": "Reverse Proxy",
        "remote.tlsOn": "TLS Active",
        "remote.tlsOff": "Plain HTTP",
        "remote.keyLabel": "Web Key",
        "remote.keyEnv": "Env-managed (AGENT_OFFLOAD_WEB_KEY)",
        "remote.keyFile": "Local 256-bit key file",
        "remote.keyNone": "Not generated yet",
        "remote.mobileLabel": "5-Min Mobile Bootstrap Link",
        "remote.mobileHint": "Carries a short-lived 5-minute bootstrap ticket (never the master key). Refresh page to mint a fresh link.",
        "remote.revealBtn": "Reveal Link",
        "remote.hideBtn": "Hide",
        "remote.copyLinkBtn": "Copy Link",
        "remote.rotateBtn": "Rotate Web Key",
        "remote.rotateConfirm": "Confirm Rotate (Revokes Sessions)",
        "remote.rotateDone": "Web Key rotated. All remote sessions have been signed out.",
        "remote.rotateEnvBlocked": "Key is managed by AGENT_OFFLOAD_WEB_KEY; update the env var and restart.",
        "remote.cliLabel": "CLI Launch Example",
        "remote.remoteHiddenNote": "Bootstrap link and key rotation are hidden in remote sessions and available only from localhost (127.0.0.1).",
        "remote.snippetsHiddenNote": "Host MCP/Hook setup snippets are hidden in remote sessions.",
        "ro.col": "RO Guard",
        "ro.os_sandbox": "OS Sandbox",
        "ro.runtime_hook": "Runtime Hook",
        "ro.acp_permission": "ACP Permission",
        "ro.cli_plan": "CLI Plan Mode",
        "ro.toolless_api": "Tool-less API",
        "ro.post_run_audit": "Post-Run Audit",
        "pg.title": "Read-Only Playground & A/B Compare",
        "pg.desc": "Compare 1–2 bound cheap workers side-by-side in an isolated read-only tool-less fast probe (max 20s, budget-checked).",
        "pg.targetA": "Model A",
        "pg.targetB": "Model B (optional)",
        "pg.noneOpt": "None (single run)",
        "pg.promptPlaceholder": "Enter a short read-only prompt (e.g. Summarize the difference between TCP and UDP in 2 bullets)…",
        "pg.runBtn": "Run Compare",
        "pg.running": "Running…",
        "pg.emptyTargets": "Bind at least one cheap worker first to use Playground.",
        "pg.promptRequired": "Enter a prompt (1–1000 chars).",
        "wb.backendsTitle": "Backends Setup (API & ACP)",
        "wb.apiSub": "HTTP API Backend (Env-Only Secrets)",
        "wb.provider": "Provider",
        "wb.baseUrl": "Base URL",
        "wb.apiKeyEnv": "API Key Env Var",
        "wb.envSet": "Env Set",
        "wb.envUnset": "Env Unset",
        "wb.workerModel": "Worker Model",
        "wb.fastModel": "Fast Model",
        "wb.billing": "Billing",
        "wb.acpSub": "ACP Backend",
        "wb.acpAgent": "Default Agent",
        "wb.customNote": "Custom backend command (`backends.custom.cmd`) is strictly CLI-only for host safety.",
        "wb.saveBtn": "Save",
        "wb.saved": "Configuration saved.",
        "wb.policyTitle": "Multi-Workspace Guard Policy",
        "wb.policyDesc": "Configure PreToolUse guard profiles and exempt read/edit globs per workspace (`guard_policy.json`).",
        "wb.scopeDefault": "Global Default",
        "wb.profile": "Profile",
        "wb.dispatch": "Dispatch Mode",
        "wb.allowFrontier": "Allow Clean Frontier Subagent",
        "wb.readGlobs": "Exempt Read Globs (comma-separated)",
        "wb.editGlobs": "Exempt Edit Globs (comma-separated)",
        "wb.wsPath": "Workspace Directory Path",
        "wb.addWsBtn": "Save Workspace Override",
        "wb.removeBtn": "Remove",
        "wb.guardrailsTitle": "Runtime Guardrails & Budget Caps",
        "wb.repeatFail": "Stall Repeat-Fail Limit (0–10)",
        "wb.zeroProg": "Stall Zero-Progress Limit (0–20)",
        "wb.outageCd": "Outage Cooldown (sec)",
        "wb.rateCd": "Rate-Limit Cooldown (sec)",
        "wb.dailyUsd": "Daily USD Cap (blank = none)",
        "wb.sessionUsd": "Session USD Cap (blank = none)",
        "wb.dailyTok": "Daily Token Cap (blank = none)",
        "wb.sessionTok": "Session Token Cap (blank = none)",
        "wb.warnRatio": "Warn Ratio (0.10–0.99)",
        "wb.envOverride": "ENV override active",
        "doc.title": "System Health (Doctor)",
        "doc.runBtn": "Run Check",
        "doc.running": "Checking…",
        "doc.pass": "Pass",
        "doc.warn": "Warn",
        "doc.fail": "Fail",
        "doc.empty": "Click Run Check to inspect local environment health.",
        "jobs.resumePlaceholder": "Type your clarification reply to resume this job…",
        "jobs.resumeBtn": "Send & Resume",
        "jobs.resuming": "Resuming…",
        "jobs.resumeOk": "Resumed as child job {child}.",
        "jobs.resumeEmpty": "Enter a reply before resuming.",
        "plugins.billAll": "All Billing",
        "plugins.trustAll": "All Trust",
        "plugins.colRating": "Rating",
        "plugins.rateLink": "View Community Ratings ↗",
        "plugins.noRating": "No ratings",
        "update.snoozeBtn": "Snooze v{ver}",
        "update.unsnoozeBtn": "Unsnooze",
        "update.snoozedToast": "Snoozed update notice for v{ver}.",
        "update.unsnoozedToast": "Update snooze cleared.",
        "anom.suspected_network_or_gateway": "Suspected Network / Gateway",
        "anom.suspected_account_or_quota": "Suspected Account / Quota",
        "anom.suspected_model_substitution": "Suspected Model Drift",
        "anom.suspected_upstream_degradation": "Suspected Degradation",
        "anom.task_capability_mismatch": "Task Capability Mismatch",
        "anom.conf.high": "High",
        "anom.conf.medium": "Medium",
        "peers.title": "Remote CLI Peers (Bidirectional)",
        "peers.empty": "No remote peers configured (`config.peers.remotes`). Run `offload.py serve` on another machine you own to share cheap CLIs without exporting credentials.",
        "peers.probeBtn": "Probe",
        "peers.probeOk": "Online ({ms})",
        "peers.probeFail": "Offline: {err}",
        "peers.l2On": "L2 Patch",
        "peers.l1Only": "L1 Read-Only",
        "peers.tokenSet": "Token Env Set",
        "peers.tokenMissing": "Token Env Missing",
        "audit.viewCouncils": "Councils",
        "council.empty": "No multi-family council runs recorded in this window yet. Run `offload.py run -s review-diff --council` to compare reviewers side-by-side.",
        "council.colScene": "Scene / Committee",
        "council.colAgreement": "Agreement",
        "council.colFindings": "Findings (H/M/L)",
        "council.colReviewers": "Reviewers",
        "council.colCost": "Cost / Shielded",
        "council.drawerTitle": "Council Visual Diff · {id}",
        "council.consensus": "Consensus",
        "council.divergent": "Divergent — Brain Adjudication Needed",
        "council.diversityOk": "Verified Multi-Family",
        "council.diversityWarn": "Diversity Notice",
        "council.noExcerpt": "No severity excerpt captured.",
        "hosts.title": "4-Host Live Status & init-host Builder",
        "hosts.desc": "Read-only inspection of compiled native agents and guard hooks across supported hosts. Copy the generated CLI command to install or refresh.",
        "hosts.statusOk": "Installed",
        "hosts.statusDrift": "Drift Detected",
        "hosts.statusMissing": "Not Installed",
        "hosts.agentsCount": "{n} agents",
        "hosts.hookProfile": "Hook",
        "hosts.builderTitle": "Interactive init-host Command Builder",
        "hosts.optHost": "Host",
        "hosts.optHook": "Hook Profile",
        "hosts.optModel": "Cheap Model (optional)",
        "hosts.optPlan": "Include Plan (--include-plan)",
        "hosts.optExec": "Include Exec (--include-exec)",
        "hosts.optProjectRules": "Cursor Project Rules Path",
        "storage.title": "Storage Hygiene, Export & Backup Restore",
        "storage.desc": "Prune stale traces/sessions safely (active jobs and prompt-cache leases are always protected), download a sanitized config bundle, or restore a verified backup.",
        "storage.traces": "Trace Logs",
        "storage.sessions": "Job Sessions",
        "storage.audit": "Audit Ledger",
        "storage.cache": "Prompt Cache Leases",
        "storage.activeProtected": "{n} active protected",
        "storage.retention": "Older than",
        "storage.days": "{d} days",
        "storage.dryRunBtn": "Dry Run",
        "storage.pruneBtn": "Prune Stale",
        "storage.cleanupDone": "Removed {traces} traces and {sessions} sessions (freed {bytes}, protected {active} active jobs).",
        "storage.cleanupDry": "Dry run: would remove {traces} traces and {sessions} sessions ({bytes}).",
        "storage.exportBtn": "Download Sanitized Config",
        "storage.exportDone": "Sanitized config exported ({ctx}).",
        "storage.backupsTitle": "Verified Config Backups",
        "storage.noBackups": "No config backups found yet.",
        "storage.restoreBtn": "Restore",
        "storage.restoreConfirm": "Confirm Restore",
        "storage.restoreDone": "Restored from {name} (pre-restore backup saved, tx {tx}).",
        "storage.remoteLocked": "Storage cleanup and backup restore are locked to localhost (127.0.0.1).",
        "cmd.trigger": "Command Palette",
        "cmd.placeholder": "Type a command or jump to a view…",
        "cmd.empty": "No matching commands.",
        "cmd.hint": "↑↓ navigate · Enter run · Esc close",
        "cmd.goOverview": "Go to Overview",
        "cmd.goActivity": "Go to Activity & Traces",
        "cmd.goCouncils": "Go to Council Visual Diff",
        "cmd.goModels": "Go to Models & Routing",
        "cmd.goPlugins": "Go to Plugins Center",
        "cmd.goSystem": "Go to System & Host Setup",
        "cmd.openRoi": "Open Shareable ROI Card (SVG)",
        "cmd.smartOpt": "Open Smart Optimize Plan",
        "cmd.runDoctor": "Run System Doctor Check",
        "cmd.exportCfg": "Download Sanitized Config JSON",
        "cmd.toggleTheme": "Toggle Dark / Light Theme",
        "cmd.toggleLang": "Switch Language (EN / 中文)",
        "cmd.toggleExpert": "Toggle Models Expert Mode",
        "cmd.refresh": "Refresh Dashboard Snapshot",
        "roi.btn": "Share ROI Card",
        "roi.drawerTitle": "Shareable Sanitized ROI Card (SVG)",
        "roi.desc": "Zero-leak vector card (1200x630). Contains only aggregated window metrics — no repo names, local paths, gateway URLs, or user identifiers.",
        "roi.copySvg": "Copy SVG",
        "roi.downloadSvg": "Download SVG",
        "roi.downloaded": "Downloaded agent-offload-roi.svg.",
        "hint.cmdk": "Press Cmd/Ctrl+K for commands",
    },
    "zh": {
        "app.title": "agent-offload",
        "app.pageTitle": "agent-offload · 本地审计看板",
        "app.badge": f"v{_UI_VERSION} · 仅本机",
        "nav.overview": "概览",
        "nav.activity": "任务与流水",
        "nav.plugins": "插件中心",
        "nav.system": "系统与接入",
        "header.today": "今天",
        "header.7d": "7 天",
        "header.all": "全部",
        "header.auto": "自动刷新 3s",
        "header.refresh": "刷新",
        "header.theme": "切换主题",
        "header.lang": "中文 / EN",
        "kpi.shielded": "主脑免读 Token",
        "kpi.saved": "预估节省费用",
        "kpi.quotaProtected": "替主脑分担调用",
        "kpi.refSaved": "参考节省",
        "kpi.lowRoi": "低性价比",
        "kpi.billing": "计费",
        "kpi.cache": "缓存命中率",
        "kpi.guardrails": "安全拦截",
        "kpi.viewGuardrails": "查看明细 →",
        "kpi.spend": "今日跨 CLI 花费",
        "kpi.runs": "次运行",
        "kpi.workerSpent": "子代理实付",
        "kpi.wasted": "失败损耗",
        "kpi.unmetered": "未上报用量",
        "kpi.native": "原生子代理",
        "kpi.fallbacks": "故障切备",
        "kpi.clean": "无拦截",
        "kpi.tokens": "token",
        "kpi.cap": "上限",
        "kpi.unlimited": "未设上限",
        "tip.kpiShielded": "原本要塞进昂贵旗舰主脑的文件扫描、Diff 和日志，改由便宜子代理消化后替主脑省下的上下文总量。",
        "tip.kpiSaved": "相对直接在旗舰主脑里跑同样任务，预估帮你省下的模型调用费用。",
        "tip.kpiCache": "子代理输入中命中 Prompt KV 缓存的比例；越高说明重复前缀复用越好、响应更快且更省钱。",
        "tip.kpiGuardrails": "代码级安全护栏拦下的风险动作（如只读任务越界改文件、超过最大审查轮次、探索循环提醒或误用旗舰模型）。",
        "tip.kpiSpend": "今天在本机所有编程 CLI（pi / codex / grok / claude 等）上记录到的子代理花费合计。",
        "tip.funnel": "按任务场景（如调研、代码修改、Diff 审查）汇总耗时、替主脑省下的 Token 以及失败损耗占比。",
        "tip.funnelDuration": "该场景在所有运行总耗时中的占比，以及单次运行的中位耗时。",
        "tip.funnelTokens": "该场景消耗的子代理 Token 总量，以及替主脑免读的上下文占比。",
        "tip.funnelWaste": "该场景中失败或超时任务的次数，以及对应损耗费用占比。",
        "tip.chains": "通过 --session-id 或 --handoff-from 串联起来的多步骤连续任务链路。",
        "tip.traces": "单次执行完整留痕日志（包含每轮工具调用与耗时），仅保存在本机便于排障。",
        "tip.preset": "一键切换内置专家角色组合：精选（推荐常用）、精简（仅保留核心）或全部启用。",
        "tip.pools": "按优先级排列的便宜模型备选池；主模型限流或不可用时自动按顺序切备。",
        "tip.guardrails": "熔断器在后端连续报错时自动暂停派发；审查轮次用于硬限制最多 2 轮互审防止死循环。",
        "tip.sh.master": "可选开关（默认关闭）：仅清理由 agent-offload 自己派发子代理产生的外部会话，绝不触碰你的手动对话、显式传入 --session-id 的会话，也不扫描普通聊天目录。",
        "tip.sh.timing": "冷却 10 分钟后清理（推荐）：任务完成后先暂留 10 分钟，保留追问窗口和 270 秒 Warm-Session KV 缓存复用，超时无续聊再自动备份并移除。立即清理：任务干净完成后当场备份并从侧边栏删除（会放弃该后端 270 秒缓存复用）。",
        "tip.sh.backup": "从第三方 CLI 侧边栏删除前，先将索引写入 AO 本地 SQLite（sessions.db），对话与快照压缩保存到 session-backups/，默认保留 7 天后自动过期清理（可单条固定永不过期）。OpenCode 与 Pi 支持无损还原回原 CLI；Grok/Claude/Codex/Gemini 支持网页完整回看与一键复制上下文续聊。",
        "tip.sh.keepError": "开启后（推荐），凡执行报错、超时中断、触发越权告警或留下脏工作区的子代理会话绝不自动删除，保留现场便于排障。",
        "tip.sh.keepNeedsInput": "开启后（推荐），处于等待主脑/人工决策（needs_input）的暂停会话绝不自动删除，确保断点续聊不浪费 Token。",
        "tip.sh.keepTakeover": "开启后（推荐），自动清理前会校验文件最后修改时间：如果任务结束后你自己在侧边栏点开并继续聊过天，AO 会立刻取消自动删除并标记为「人工已接管」，永久保护。",
        "tip.sh.sessionsView": "全透明子代理会话台（绝不黑盒）：一眼看清 AO 开启了哪些子代理会话、哪些还留在第三方侧边栏、哪些正在冷却倒计时、哪些已备份及剩余天数，并支持一键固定、立即清理、回看或还原。",
        "tip.sh.unmanaged": "历史遗留的 headless 会话（例如开启本功能前产生的 Grok 记录或已销毁的 .worktrees/ao-* 孤儿目录）。AO 绝不会自动删它们，只在你点击确认后才先备份再清理。",
        "audit.viewSessions": "子代理会话",
        "sh.title": "子代理会话自动清理与本地备份",
        "sh.desc": "控制 AO 是否在完成任务并本地备份后，自动移除由 AO 自己创建的外部 CLI 侧边栏会话（Grok / OpenCode / Gemini / Pi）。",
        "sh.autoCleanup": "开启自动清理 AO 创建的子代理会话",
        "sh.timing": "清理时机",
        "sh.timingIdle": "冷却后自动清理（推荐：保留追问窗口与 270s KV 缓存）",
        "sh.timingImmediate": "任务完成后立即清理（放弃 270s 缓存复用）",
        "sh.graceMin": "冷却时间（分钟）",
        "sh.backupBefore": "删除前先备份到本地 SQLite + 压缩归档",
        "sh.retentionDays": "本地备份保留天数",
        "sh.days": "{d} 天",
        "sh.keepError": "报错 / 超时 / 留脏工作区的会话不自动删（便于排查）",
        "sh.keepNeedsInput": "等待续聊（needs_input）的会话不自动删",
        "sh.keepTakeover": "若你在侧边栏人工续聊过，自动取消清理并保护",
        "sh.saveBtn": "保存会话清理设置",
        "sh.saved": "子代理会话清理设置已保存。",
        "sh.tipsTitle": "注意事项与 Tips",
        "sh.tipsBody": "• 清理边界：仅作用于 AO 自己新建的子代理会话——你的手动对话与显式 --session-id 会话绝不触碰。\n• 缓存与用量：若选「立即清理」，会放弃对应后端 270s Warm-Session 缓存复用，且 `grok usage` 等第三方本地统计可能不再计入已删会话。\n• 备份与恢复：删除前自动备份到本地 SQLite + gzip 保留 {d} 天（重要记录可单条「固定」永不过期）。OpenCode / Pi 支持无损还原回原 CLI；Grok / Claude / Codex / Gemini 支持网页回看与一键复制上下文续聊。",
        "sh.autoOn": "自动清理：已开",
        "sh.autoOff": "自动清理：已关",
        "sh.statSummary": "{a} 存留中 · {b} 已备份 · {sz}",
        "sh.confirmDelBak": "确定永久删除这条本地备份吗？删除后无法恢复。",
        "sh.tipActView": "在右侧抽屉查看本地保存的完整任务提示词与输出结果",
        "sh.tipActPin": "固定保留：免于自动清理，且本地备份永不随 7 天到期删除",
        "sh.tipActClean": "先本地压缩备份，再从第三方 CLI 侧边栏移除该会话",
        "sh.tipActRestore": "将本地备份无损导入还原回原 CLI 会话列表",
        "sh.tipActCarryover": "复制带上下文续聊提示词，免重复调研直接续跑",
        "sh.tipActDelBak": "立即从本地回收站彻底删除该备份文件",
        "sh.capsTitle": "各后端清理与恢复能力一览",
        "sh.filterAll": "全部",
        "sh.filterActive": "侧边栏存留中",
        "sh.filterCooling": "冷却倒计时",
        "sh.filterBackedUp": "已清理·已备份",
        "sh.filterPinned": "已固定",
        "sh.filterUnmanaged": "历史遗留扫描",
        "sh.pruneUnmanagedBtn": "备份并清理历史遗留",
        "sh.pruneDeadWtBtn": "仅清理已销毁 Worktree 孤儿",
        "sh.empty": "暂无追踪到的 AO 子代理会话。派发一次任务后即可在此透明查看状态与备份。",
        "sh.emptyUnmanaged": "未发现未托管的历史 headless 会话。",
        "sh.colBackend": "后端",
        "sh.colTitle": "会话 / 任务摘要",
        "sh.colState": "当前状态",
        "sh.colBackup": "本地备份",
        "sh.colActions": "操作",
        "sh.stateActive": "运行中 / 存留",
        "sh.stateCooling": "冷却中（剩 {m} 分钟）",
        "sh.stateKept": "保留在侧边栏",
        "sh.stateBackedUp": "已移除 · 已备份",
        "sh.statePurged": "已彻底清理",
        "sh.stateTakeover": "人工已接管（受保护）",
        "sh.stateUnsupported": "留存（CLI 暂不支持删）",
        "sh.backupNone": "未备份",
        "sh.backupDays": "剩 {d} 天 · {sz}",
        "sh.backupPinned": "永久固定 · {sz}",
        "sh.btnView": "查看记录",
        "sh.btnPin": "固定保留",
        "sh.btnUnpin": "取消固定",
        "sh.btnClean": "立即备份并清理",
        "sh.btnRestore": "还原回原 CLI",
        "sh.btnCarryover": "复制上下文续聊",
        "sh.btnDelBak": "彻底删备份",
        "sh.drawerTitle": "子代理会话本地备份",
        "sh.carryoverCopied": "已复制带上下文续聊提示词，可直接粘贴继续任务。",
        "sh.restoredOk": "会话已成功还原。",
        "sh.cleanedOk": "已本地备份并从外部 CLI 侧边栏移除。",
        "sh.prunedMsg": "已清理 {n} 条会话（本地备份保留 {d} 天）。",
        "sh.confirmPrune": "确定先备份再从外部 CLI 侧边栏清理这 {n} 条历史 headless 会话吗？（仅限 headless 自动化记录，不含手动交互聊天。）",
        "sh.colCwd": "工作区路径",
        "sh.tagDeadWt": "已销毁 Worktree",
        "sh.tagHeadless": "Headless 历史",
        "sh.tagPin": "已固定",
        "sh.drawerPrompt": "原始任务提示词",
        "sh.drawerOutput": "子代理输出结果",
        "sh.remoteHidden": "子代理会话记录与清理操作仅限本机访问，远程视图下已脱敏隐藏。",
        "sh.capAutoRestore": "自动清理+无损还原",
        "sh.capAutoBackup": "自动清理+本地备份",
        "sh.capZero": "零侧边栏足迹",
        "sh.capNoDelete": "CLI 暂不支持删",
        "overview.runningTitle": "进行中 / 待处理任务",
        "overview.openActivity": "查看任务 →",
        "overview.recentTitle": "最近活动",
        "overview.viewAll": "查看全部",
        "overview.recentEmpty": "当前时间范围内暂无运行记录。",
        "jobs.title": "异步任务",
        "jobs.jobId": "任务 ID",
        "jobs.status": "状态",
        "jobs.scene": "场景",
        "jobs.pid": "进程号",
        "jobs.note": "备注",
        "jobs.actions": "操作",
        "jobs.count": "个任务",
        "jobs.empty": "暂无异步任务。可通过 `offload.py start` 或 `offload_start` 派发。",
        "jobs.brief": "简报",
        "jobs.cancel": "取消",
        "jobs.partial": "已收集部分结果",
        "jobs.detail": "任务详情",
        "jobs.filterAll": "全部",
        "jobs.filterActive": "进行中与待处理",
        "jobs.filterCompleted": "已完成",
        "jobs.filterFailed": "失败与已中止",
        "jobs.searchPlaceholder": "搜索任务 ID、场景或备注…",
        "jobs.pause.title": "已暂停 — 等待处理",
        "jobs.pause.clarification": "补充澄清",
        "jobs.pause.authLogin": "登录认证",
        "jobs.pause.captcha": "人机验证",
        "jobs.pause.approval": "人工审批",
        "jobs.pause.choicesHint": "点击选项预填恢复命令：",
        "jobs.pause.brainHint": "主脑也可通过 offload(resume_from_job=\"...\") 自动恢复澄清类暂停。",
        "jobs.pause.ttyHint": "必须在交互式终端由人工确认 — MCP 自动审批已硬拦截。",
        "jobs.pause.externalUrlWarn": "外部 HTTPS 链接（手动打开前请核对域名）：",
        "jobs.pause.blockedUrlWarn": "已拦截不安全或本机 action_url（仅展示外部 https:// 链接）。",
        "jobs.pause.expiresIn": "剩余有效期",
        "jobs.pause.expired": "已过期 — 请重新发起任务",
        "jobs.pause.resumedBy": "已恢复至子任务",
        "jobs.pause.copyCmd": "复制 CLI 命令",
        "jobs.pause.copyUrl": "复制链接",
        "audit.title": "任务与执行流水",
        "audit.viewEvents": "执行流水",
        "audit.viewChains": "任务链",
        "audit.viewJobs": "异步任务",
        "audit.chainId": "链路 ID",
        "audit.chainStages": "阶段流转",
        "audit.chainSteps": "步数",
        "audit.chainsEmpty": "暂无多阶段任务链（通过 --session-id 或 --handoff-from 可串联阶段）。",
        "audit.time": "时间",
        "audit.repo": "仓库",
        "audit.scene": "场景",
        "audit.backendModel": "后端 / 模型",
        "audit.outcome": "结果",
        "audit.durTurns": "耗时 / 轮次",
        "audit.cacheShielded": "缓存 / 免读",
        "audit.cost": "成本",
        "audit.message": "说明",
        "audit.empty": "没有匹配的执行记录。",
        "audit.tracePicker": "查看执行留痕日志 (Trace)",
        "audit.pickTrace": "执行日志",
        "audit.noTraces": "暂无日志文件",
        "funnel.title": "按场景统计（耗时 · 省流 · 失败）",
        "funnel.scene": "场景",
        "funnel.scenesUnit": "个场景",
        "funnel.duration": "耗时占比",
        "funnel.tokens": "Token（主脑免读）",
        "funnel.waste": "失败与损耗",
        "funnel.median": "中位",
        "funnel.ok": "成功",
        "funnel.shielded": "免读",
        "funnel.stall": "卡顿",
        "funnel.empty": "当前窗口暂无场景统计数据。",
        "filters.allRepos": "全部仓库",
        "filters.allScenes": "全部场景",
        "filters.allBackends": "全部后端",
        "filters.allOutcomes": "全部结果",
        "filters.guardrailOnly": "仅安全拦截",
        "filters.search": "搜索",
        "filters.searchPlaceholder": "搜索仓库、场景、模型或说明…",
        "filters.reset": "重置",
        "pager.showing": "显示",
        "pager.of": "共",
        "pager.total": "窗口总记录",
        "pager.prev": "上一页",
        "pager.next": "下一页",
        "pager.page": "第",
        "backends.title": "后端与模型备选池",
        "backends.backend": "后端",
        "backends.status": "状态",
        "backends.boundWorker": "绑定模型",
        "backends.notes": "冷启动与隔离说明",
        "backends.poolsHeading": "模型备选池",
        "backends.workerPool": "worker_pool",
        "backends.reviewPool": "review_pool",
        "backends.fastPool": "fast_pool",
        "backends.poolEmpty": "未配置",
        "backends.rawPools": "查看原始 role_pool JSON",
        "billing.api": "按量 API",
        "billing.subscription": "订阅额度",
        "billing.free": "免费额度",
        "billing.unknown": "未知",
        "guard.title": "安全保护、自动升级与宿主接入",
        "guard.sectionGuardrails": "安全保护状态与重置",
        "guard.resetBreaker": "重置熔断器",
        "guard.resetRounds": "重置审查轮次",
        "guard.resetBudget": "重置今日预算",
        "guard.confirmAgain": "再次点击确认",
        "guard.breakerSummary": "熔断记录条目",
        "guard.roundsSummary": "审查轮次记录",
        "guard.rawState": "查看原始 breaker.json / rounds.json",
        "guard.stateDir": "状态目录",
        "guard.snippets": "宿主 MCP / Hook 接入片段",
        "guard.antigravity": "Antigravity MCP",
        "guard.claudeCode": "Claude Code MCP",
        "guard.codex": "Codex MCP",
        "guard.claudeHook": "Claude Code Hook",
        "guard.cursor": "Cursor MCP",
        "guard.cursorHook": "Cursor Hook",
        "drawer.title": "详情",
        "drawer.close": "关闭 (Esc)",
        "drawer.eventDetail": "执行详情",
        "drawer.jobDetail": "任务详情",
        "drawer.chainDetail": "任务链详情",
        "drawer.chainStages": "分阶段明细",
        "drawer.timestamp": "时间戳",
        "drawer.repo": "仓库",
        "drawer.scene": "场景",
        "drawer.backend": "后端",
        "drawer.model": "模型",
        "drawer.duration": "耗时",
        "drawer.turns": "轮次",
        "drawer.shielded": "主脑免读 Token",
        "drawer.cost": "成本",
        "drawer.wasted": "失败损耗 (USD)",
        "drawer.telemetry": "用量上报",
        "drawer.metered": "已上报",
        "drawer.unmetered": "未上报用量",
        "drawer.cacheHit": "缓存命中",
        "drawer.status": "状态",
        "drawer.guardrail": "安全拦截说明",
        "drawer.rawJson": "原始 JSON",
        "drawer.copyJson": "复制 JSON",
        "drawer.copyBrief": "复制简报",
        "drawer.copyTrace": "复制日志",
        "drawer.brief": "简报",
        "drawer.turnDurations": "各轮耗时",
        "drawer.loadTrace": "查看执行日志",
        "drawer.noTrace": "该任务没有关联日志。",
        "drawer.traceCard": "执行留痕日志",
        "drawer.empty": "尚未选择任何内容。",
        "hint.slash": "按 / 快捷搜索",
        "hint.esc": "按 Esc 关闭菜单、抽屉或取消确认",
        "status.working": "运行中",
        "status.completed": "已完成",
        "status.needs_input": "需要输入",
        "status.escalated": "已升级",
        "status.partial_timeout": "部分超时",
        "status.failed": "失败",
        "status.blocked": "已阻止",
        "status.interrupted": "已中断",
        "status.stopped": "已停止",
        "status.timeout": "超时",
        "status.ready": "就绪",
        "status.unbound": "未绑定",
        "status.missing": "缺失",
        "status.ok": "正常",
        "status.error": "错误",
        "status.config_error": "配置错误",
        "status.read_only_violation": "只读越界",
        "status.max_rounds_exceeded": "达到轮次上限",
        "status.circuit_breaker_tripped": "已触发熔断",
        "status.stall_detected": "卡顿转回主脑",
        "status.stall_escalated": "卡顿转回主脑",
        "status.guardrail": "安全拦截",
        "status.disabled": "已停用",
        "status.needs_login": "待登录",
        "status.runtime_missing": "缺少运行时",
        "status.hash_mismatch": "哈希不匹配",
        "status.quarantined": "已隔离熔断",
        "status.quota_cooldown": "额度冷却中",
        "status.deprecated": "已弃用",
        "status.yanked": "安全撤回",
        "status.up_to_date": "已是最新",
        "status.update_available": "有新版本",
        "status.restart_required": "待重启生效",
        "status.just_upgraded": "刚完成升级",
        "plugins.title": "本地插件管理中心（仅本机）",
        "plugins.preset": "内置预设",
        "plugins.preset.essentials": "精选",
        "plugins.preset.minimal": "精简",
        "plugins.preset.all": "全部",
        "plugins.presetConfirm": "确认切换预设",
        "plugins.presetCancel": "取消",
        "plugins.searchPlaceholder": "搜索插件名称、ID 或类型…",
        "plugins.kindAll": "全部",
        "plugins.kindConnector": "连接器",
        "plugins.kindRole": "专家角色",
        "plugins.kindPack": "组合包",
        "plugins.kindHost": "宿主桥接",
        "plugins.browse": "浏览插件市场 ↗",
        "plugins.cliGuide": "CLI 安装引导",
        "plugins.colName": "插件与类型",
        "plugins.colToggle": "启停开关",
        "plugins.colHealth": "健康状态",
        "plugins.colActions": "审计",
        "plugins.builtinGroup": "内置官方插件",
        "plugins.externalGroup": "已装外部插件",
        "plugins.noExternal": "暂未安装外部插件。可浏览 agentoffload.dev/plugins/ 并通过 CLI 安装。",
        "plugins.noMatch": "没有匹配当前搜索或分类的插件。",
        "plugins.cacheMissing": "尚无本地目录缓存。请运行 `offload.py plugin refresh` 或浏览 agentoffload.dev/plugins/。",
        "plugins.cacheOffline": "离线目录缓存",
        "plugins.cacheBundled": "随仓内置只读目录 · 可运行 `offload.py plugin refresh` 同步最新远端目录",
        "plugins.inspect": "审计详情",
        "plugins.enable": "已启用",
        "plugins.disable": "已停用",
        "plugins.drawerTitle": "插件安全与诊断审计",
        "plugins.drawerPermissions": "已批准权限清单",
        "plugins.drawerTelemetry": "本机实测评分",
        "plugins.drawerNoScore": "暂无本机实测记录（可查 `offload.py scores list`）。",
        "plugins.drawerCliTitle": "CLI 终端确认安装与卸载（零浏览器 RCE）",
        "plugins.drawerCliNote": "远程下载、权限升级与凭证清除仅允许在终端 CLI 执行。可一键复制命令后在终端运行：",
        "plugins.field.id": "插件 ID",
        "plugins.field.origin": "来源",
        "plugins.field.kind": "类型 / 子类",
        "plugins.field.version": "版本",
        "plugins.field.health": "健康状态",
        "plugins.field.trustTier": "信任级别",
        "plugins.field.transport": "传输协议",
        "plugins.field.sha256": "全树 SHA-256",
        "plugins.field.detail": "诊断说明",
        "plugins.copy": "复制",
        "plugins.copied": "已复制",
        "plugins.toggleBlocked": "切换被拦截",
        "plugins.checkNow": "检查更新",
        "plugins.checking": "检查中…",
        "plugins.updateAll": "全部安全更新 ({n})",
        "plugins.updateOne": "更新",
        "plugins.updating": "更新中…",
        "plugins.reviewUpdate": "查看升级说明",
        "plugins.pin": "锁定版本",
        "plugins.unpin": "解除锁定",
        "plugins.pinnedBadge": "已锁定",
        "plugins.localDevBadge": "本地 / 开发版",
        "plugins.updateAvailBadge": "可升 {ver}",
        "plugins.breakingBadge": "破坏性变更",
        "plugins.escalationBadge": "新增权限",
        "plugins.rollback": "回滚 ({ver})",
        "plugins.rollbackNote": "仅回滚已校验代码快照并自动锁定版本（不改动插件数据与凭据）。",
        "plugins.drawerUpdateTitle": "发现新版本",
        "plugins.drawerSafeNote": "无新增权限且非破坏性变更，支持一键安全更新。",
        "plugins.drawerReviewNote": "因涉及新增权限或破坏性/认证迁移变更，需在终端确认执行（已锁定全树哈希）：",
        "plugins.drawerEscalations": "新增权限请求",
        "plugins.drawerBreaking": "破坏性变更 / 认证迁移说明",
        "plugins.releaseNotes": "查看发布说明 ↗",
        "plugins.authMigrationBanner": "更新后需重新登录认证：{ids}。请在终端执行登录或 doctor 检查。",
        "plugins.checkedUpToDate": "所有插件已是最新版本。",
        "plugins.checkedFound": "发现 {n} 个插件更新。",
        "plugins.updateSuccess": "已更新 {n} 个插件。",
        "plugins.updatePartial": "已更新 {ok} 个；另有 {blocked} 个需终端审查。",
        "plugins.rollbackDone": "已回滚 {id} 至 {ver} 并自动锁定。",
        "plugins.pinSaved": "版本锁定状态已更新。",
        "update.policyTitle": "无感自动升级策略",
        "update.modeLabel": "核心升级模式",
        "update.modeAuto": "自动升级",
        "update.modeNotify": "仅提醒",
        "update.modeOff": "关闭",
        "update.pluginsToggle": "同步自动升级关联插件",
        "update.pluginsHint": "新增权限或安全撤回的插件永不静默放行，需终端确认。",
        "update.cliApplyNote": "手动立即升级（仅终端执行）：",
        "update.saved": "已保存",
        "update.saveFailed": "保存失败",
        "update.lastStatus": "当前状态",
        "toast.copied": "已复制到剪贴板",
        "toast.copyFailed": "复制失败，请手动选中复制",
        "toast.resetDone": "安全状态已重置",
        "toast.jobCancelled": "已发送取消任务信号",
        "toast.pluginUpdated": "插件状态已更新",
        "toast.presetApplied": "内置预设已应用",
        "toast.refreshFailed": "数据刷新失败",
        "toast.actionFailed": "操作失败",
        "guardReason.edit_burst": "连续编辑提醒",
        "guardReason.shell_explore_burst": "高频探索提醒",
        "guardReason.context_rot_nudge": "大文件读提醒",
        "guardReason.read_only_violation": "只读越界拦截",
        "guardReason.max_rounds_exceeded": "超出审查轮次",
        "guardReason.stall_detected": "卡顿转回主脑",
        "guardReason.inherit_subagent_blocked": "拦裸子代理",
        "guardReason.l0_drift": "极小任务提醒",
        "guardReason.policy_error": "策略配置错误",
        "guardReason.headless_mcp_permission_blocked": "无头权限拦截",
        "guardReason.circuit_breaker_tripped": "熔断触发",
        "guardReason.config_error": "配置错误拦截",
        "guardReason.flagship_leak_detected": "拦截旗舰误派",
        "pulse.kvWarm": "主脑缓存温热",
        "pulse.kvCooling": "主脑缓存偏冷",
        "pulse.workersReady": "个后端就绪",
        "pulse.noWorkers": "暂无就绪后端",
        "pulse.sceneHint": "点击场景可直达对应流水",
        "uiSvc.title": "本地监控服务",
        "uiSvc.statusRunning": "运行中",
        "uiSvc.autoStart": "随 agent-offload 自动开启",
        "uiSvc.autoStartHint": "使用 CLI / MCP 时自动保活单实例后台服务（防重复占端口）。",
        "uiSvc.idleLabel": "无访问自动关闭",
        "uiSvc.idleAlways": "常驻",
        "uiSvc.idle30": "30 分钟",
        "uiSvc.idle60": "60 分钟",
        "uiSvc.stopBtn": "停止服务",
        "uiSvc.stopConfirm": "确认停止？",
        "uiSvc.stoppedToast": "监控服务正在关闭，随时运行 offload.py ui 可重新打开。",
        "uiSvc.savedToast": "监控服务设置已保存",
        "nav.models": "模型与路由",
        "nav.short.overview": "概览",
        "nav.short.models": "模型",
        "nav.short.activity": "流水",
        "nav.short.plugins": "插件",
        "nav.short.system": "系统",
        "kpi.directRatio": "主脑直读占比",
        "kpi.directRatioOffloaded": "已卸载",
        "kpi.directRatioNa": "无数据（仅子代理）",
        "tip.kpiDirectRatio": "钩子观测到的主脑直接读写占比 vs 卸载给子代理占比；越低说明主脑上下文越干净。",
        "action.title": "需要你处理",
        "action.degraded": "模型退化：{target} @ {scene}（{score} 分）",
        "action.switchModel": "去切换主力 →",
        "action.fallbackWarn": "路由告警：{msg}",
        "action.managePools": "去调整模型池 →",
        "action.budgetWarn": "今日花费已达到预算上限的 {pct}%。",
        "onboard.title": "3 步快速上手",
        "onboard.sub": "绑定低成本子模型、接入你的 IDE，再做一次 2 秒测速即可开始省 Token。",
        "onboard.step1": "1. 扫描并选定廉价模型",
        "onboard.step2": "2. 复制接入你的宿主 IDE",
        "onboard.step3": "3. 点一下 2 秒测速探活",
        "onboard.scanBtn": "立即扫描模型",
        "onboard.hostBtn": "查看宿主接入",
        "breakdown.title": "多维表现横评",
        "breakdown.byModel": "按模型",
        "breakdown.byRepo": "按仓库",
        "breakdown.model": "模型",
        "breakdown.repo": "仓库",
        "breakdown.runs": "次数（成/败）",
        "breakdown.avgDur": "平均耗时",
        "breakdown.shielded": "主脑免读",
        "breakdown.cost": "实付费用",
        "breakdown.cache": "缓存命中",
        "breakdown.empty": "当前时间窗暂无运行记录。",
        "models.title": "模型池与路由控制",
        "models.demotionLabel": "低分自动降级",
        "models.demotionWarn": "仅告警",
        "models.demotionAuto": "同档自动切备选",
        "models.demotionSaved": "低分降级策略已切为 {mode}",
        "models.scanBtn": "扫描已装模型",
        "models.scanning": "扫描中…",
        "models.scanDone": "发现 {count} 个可用廉价模型",
        "models.poolsTitle": "角色模型池（主力 → 备选）",
        "models.poolsHint": "一键设为主力、上下调整主备顺序、添加已扫描廉价模型或 2 秒测速探活；旗舰模型在代码层强制拦截。",
        "models.primaryBadge": "主力",
        "models.backupBadge": "备选 #{n}",
        "models.setPrimary": "设为主力",
        "models.moveUp": "上移",
        "models.moveDown": "下移",
        "models.smokeBtn": "测速",
        "models.testing": "测速中…",
        "models.smokeOk": "正常 · {ms}",
        "models.smokeFail": "失败：{err}",
        "models.removeBtn": "移除",
        "models.addPlaceholder": "选择一个廉价模型加入此池…",
        "models.addBtn": "+ 加入",
        "models.poolSaved": "已更新 {role} 模型池",
        "models.scorecardTitle": "四通道健康诊断（SLO）",
        "models.scoreFilterAll": "全部",
        "models.scoreFilterDegraded": "已退化",
        "models.scoreFilterTrusted": "已信任",
        "models.scoreFilterBlocked": "已熔断",
        "models.resetAllScores": "重置全部评分",
        "models.resetAllConfirm": "确认清空全部？",
        "models.colTarget": "模型目标",
        "models.colScene": "场景",
        "models.colScore": "经验分",
        "models.colBand": "评级",
        "models.colSamples": "有效样本",
        "models.colReliability": "返工 / 卡死",
        "models.colEwma": "均耗 / 均价",
        "models.colActions": "操作",
        "models.band.trusted": "可信任",
        "models.band.standard": "正常",
        "models.band.degraded": "已退化",
        "models.leakBlocked": "旗舰泄露熔断",
        "models.unblockBtn": "解除熔断",
        "models.unblockDone": "已解除 {target} 的旗舰泄露熔断",
        "models.resetBtn": "重置",
        "models.resetConfirm": "确认？",
        "models.resetDone": "已重置 {target} 评分",
        "models.resetAllDone": "已清空全部模型评分",
        "models.noScores": "暂无经验评分。完成卸载任务或在「任务与流水」中点赞或点踩即可累计。",
        "models.routeGroupsTitle": "路由网关组（Route Groups）",
        "models.noRouteGroups": "暂未配置虚拟路由组。",
        "models.observable": "上游可观测",
        "models.opaque": "上游不透明",
        "models.sticky": "缓存粘性",
        "feedback.prompt": "这次子代理产出如何？",
        "feedback.up": "好用",
        "feedback.down": "不满意",
        "feedback.savedUp": "已赞 · 当前分 {score} ({delta})",
        "feedback.savedDown": "已踩 · 当前分 {score} ({delta})",
        "feedback.already": "你已对此次运行提交过相同评价。",
        "feedback.disabled": "本地学习已在配置中关闭。",
        "verdict.healthyTitle": "运行健康，一切正常",
        "verdict.healthySub": "缓存命中 {kv}% · {ready}/{total} 个后端就绪。",
        "verdict.actionTitle": "建议立即处理",
        "verdict.attentionTitle": "有几项值得留意",
        "verdict.emptyTitle": "1 步开启低成本卸载",
        "verdict.emptySub": "扫描本机廉价模型或接入宿主 IDE，即可开始为主脑节省上下文与额度。",
        "verdict.optimizeBtn": "诊断与修复",
        "verdict.guardrailsChip": "{count} 次安全拦截",
        "verdict.viewCatches": "查看拦截",
        "models.expertMode": "专家模式",
        "models.simpleSub": "默认用 3 张意图卡看清谁在干活；打开「专家模式」可手动调序、看完整评分榜与网关组。",
        "models.intent.worker": "日常写码与探索",
        "models.intent.workerDesc": "多文件调研、限定范围改代码与常规子代理任务",
        "models.intent.review_pool": "代码审查与核查",
        "models.intent.review_poolDesc": "对抗式 Diff 审查、方案核查与盲审架构对比",
        "models.intent.fast": "极速摘要与提取",
        "models.intent.fastDesc": "无工具纯文本提取、格式化与毫秒级 API 摘要",
        "models.statusHealthy": "健康",
        "models.statusWarn": "缺备选",
        "models.statusDegraded": "需处理",
        "models.statusEmpty": "未配置",
        "models.scoreFilterTimeout": "超时饥饿",
        "models.scoreFilterTransport": "故障与缺陷",
        "models.scoreFilterHealthy": "健康",
        "models.demotionOff": "确定性(推荐)",
        "models.deterministicBadge": "确定性优先调度 · 仅故障自动切备选",
        "models.pinsLabel": "场景固定 Pin",
        "models.pinBadge": "已固定",
        "models.unpinBtn": "取消固定",
        "models.unpinnedToast": "已取消场景 {scene} 的固定绑定",
        "slo.colTarget": "目标",
        "slo.colScene": "场景",
        "slo.colStatus": "诊断状态",
        "slo.colSuccess": "成功率 (样本)",
        "slo.colChannels": "超时 / 故障 / 缺陷",
        "slo.colLatency": "耗时 p50/p90 · 均价",
        "slo.colActions": "操作",
        "slo.status.healthy": "健康",
        "slo.status.warming_up": "预热中",
        "slo.status.timeout_starved": "超时饥饿",
        "slo.status.flaky_transport": "传输抖动",
        "slo.status.defect_prone": "缺陷偏高",
        "slo.status.blocked": "已拦截",
        "slo.contract.mcpUnsuitable": "超出 MCP 165s",
        "slo.contract.tight": "余量偏紧",
        "slo.resetBtn": "重置窗口",
        "slo.resetConfirm": "确认重置？",
        "slo.resetAllBtn": "重置全部窗口",
        "slo.resetAllConfirm": "确认重置全部？",
        "slo.resetDone": "已重置 {target} 诊断窗口（保留历史节省统计）",
        "slo.resetAllDone": "已重置全部诊断窗口（保留历史节省统计）",
        "slo.issue.timeout_starved": "超时饥饿: {target} @ {scene}（{rate}% 超时 · p90 {p90}）",
        "slo.issue.flaky_transport": "传输抖动: {target} @ {scene}（{rate}% 故障）",
        "slo.issue.defect_prone": "缺陷偏高: {target} @ {scene}（{rate}% 缺陷）",
        "slo.issue.safety_blocked": "安全拦截: {target} @ {scene}",
        "opt.drawerTitle": "诊断与修复方案",
        "opt.empty": "当前活跃模型池运行健康，无需变更配置。",
        "opt.applyBtn": "确认并应用所选方案",
        "opt.applying": "正在应用…",
        "opt.noneSelected": "请至少勾选一条要执行的方案。",
        "opt.appliedToast": "已应用 {count} 项优化并持久化写入配置。",
        "opt.staleToast": "方案已过期，已为你刷新最新诊断建议。",
        "opt.advisoriesTitle": "只读建议（不自动改外部配置）",
        "opt.before": "变更前",
        "opt.after": "变更后",
        "opt.recommended": "推荐",
        "opt.act.pinFastScene": "将 {scene} 场景固定到快备选（{candidate}）",
        "opt.act.raiseGroupTimeout": "提高路由组 group:{group_id} 的 CLI/异步超时下限至 {min_timeout_sec}s",
        "opt.act.raiseSceneTimeout": "提高 {scene} 场景的 CLI/异步超时上限至 {timeout_sec}s",
        "opt.act.promoteBackup": "将健康备选 {candidate} 提升为 {role} 主力",
        "opt.act.disableLegacyDemotion": "切换为确定性优先调度（关闭旧版 auto_same_tier 自动降级）",
        "opt.act.resetSloWindow": "重置 {target_key} @ {scene} 的诊断窗口（不删历史流水）",
        "opt.adv.timeoutContract": "{target} @ {scene} 频繁撞上 {budget}s 超时墙。注意：MCP 同步调用硬顶为 165s，建议为同步场景固定更快的备选模型、调低上游思考档位，或长任务改用异步 `start`。",
        "opt.adv.safetyBlocker": "{target} @ {scene} 触发了硬安全/鉴权拦截，请排查上游原因后再手动解封。",
        "models.backupsCountOne": "1 个备选待命",
        "models.backupsCount": "{count} 个备选待命",
        "models.noBackup": "单模型运行（无备选）",
        "models.noSceneData": "暂无评分样本，随时可用。",
        "models.openExpert": "在专家模式调整",
        "models.lowSampleHint": "有效样本不足 5 次，暂维持正常评级而不触发自动退化。",
        "kpi.runOne": "次运行",
        "scenes.filterWrite": "仅写权限",
        "scenes.access.read": "只读",
        "scenes.access.write": "可写",
        "scenes.trust.read": "只读",
        "scenes.trust.scoped-write": "限定写",
        "scenes.trust.external": "外部联网",
        "scenes.source.builtin": "内置",
        "scenes.source.project": "项目",
        "scenes.source.user": "用户",
        "scenes.desc.check-plan": "编码前对照仓库源码核验主脑方案可行性与边界",
        "scenes.desc.exec": "限定文件范围的多文件代码修改与定向单测",
        "scenes.desc.fact-check": "联网查证外部事实并输出带来源的核验表",
        "scenes.desc.fast": "无工具纯文本提取、格式化与毫秒级 API 摘要",
        "scenes.desc.independent-plan": "不看主脑草稿的盲审并行架构设计对比",
        "scenes.desc.research": "只读多文件代码库、调用链与日志深度调研",
        "scenes.desc.review-diff": "对抗式 Diff 审查，按高/中/低分级抓虫",
        "scenes.desc.ux-ui-review": "面向 Web/UI 改动的视觉与交互体验审查",
        "backends.note.pi": "冷启动上下文最低（~7k tok），内置完整运行时护栏（路径沙盒、写范围锁、只读命令、密钥拦截与收口门禁）。",
        "backends.note.opencode": "冷启动上下文较高（~50k tok，约 pi 的 7 倍）；无原生只读 CLI 开关或运行时 Hook（仅事后 git 审计）。",
        "backends.note.kimi": "需本地执行 `/login` 并配置模型；只读场景省略 `--auto`，无运行时 Hook（仅事后 git 审计）。",
        "backends.note.claude": "只读场景使用 `--permission-mode plan` 隔离 + 事后 git 审计。",
        "backends.note.grok": "原生 Grok Build CLI（`grok -p --output-format json`），支持 `--permission-mode plan`、只读工具白名单、会话续接与高 KV 缓存亲和。",
        "backends.note.codex": "使用 OS 级沙盒（`--sandbox read-only` / `workspace-write`）+ 事后 git 审计；不支持会话续接。",
        "backends.note.gemini": "只读场景使用无头 `gemini -p --output-format json`（永不传 `--yolo`；写场景拦截；事后 git 审计）。",
        "backends.note.api": "零冷启动标准库 HTTP 适配器（`fast`/纯文本 <1s，兼容 OpenAI/Anthropic/Gemini/Ollama），无工具只读。",
        "backends.note.acp": "通用 ACP 协议执行器（stdio JSON-RPC），支持 ACP 权限回调拦截与事后 git 审计。",
        "backends.note.custom": "通过 `OFFLOAD_CUSTOM_CMD` 自定义 CLI/ACP 命令（如 Ollama / aider）；仅事后 git 审计。",
        "plugins.cliGuideTitle": "CLI 安装引导",
        "drawer.turnSummary": "共 {count} 轮 · 平均 {avg} · 最长 {max}",
        "drawer.jobTitle": "任务详情 · {id}",
        "drawer.eventTitle": "事件详情 · {scene}",
        "drawer.pluginTitle": "插件审计 · {id}",
        "drawer.traceTitle": "执行日志 · {name}",
        "drawer.chainTitle": "任务链 · {id}",
        "models.optimizeHealthyToast": "当前模型池运行健康，无需调整。",
        "models.optimizeHintToast": "已展开专家模式，请核对 {count} 项待处理建议。",
        "settings.title": "系统与接入",
        "settings.close": "完成",
        "audit.viewScenes": "按场景",
        "nav.group.workspace": "工作台",
        "nav.group.routing": "模型与路由",
        "nav.group.extensions": "扩展与能力",
        "nav.group.system": "系统",
        "nav.collapse": "收起侧边栏",
        "nav.menu": "打开菜单",
        "models.scoreFilterActive": "仅活跃池",
        "models.scoreSearchPlaceholder": "按模型或场景搜索…",
        "models.noScoresMatch": "当前筛选下暂无评分记录。",
        "models.resetNone": "未找到 {target} 的评分记录。",
        "models.historicalBadge": "历史",
        "breakdown.searchPlaceholder": "按模型或仓库搜索…",
        "funnel.searchPlaceholder": "按场景搜索…",
        "scenes.searchPlaceholder": "搜索场景名称或说明…",
        "scenes.filterAll": "全部",
        "backends.filterAll": "全部",
        "backends.empty": "当前筛选下暂无后端。",
        "jobs.noMatch": "当前筛选下暂无异步任务。",
        "chains.noMatch": "当前筛选下暂无任务链。",
        "drawer.thinking": "思考档位",
        "drawer.cacheTokens": "缓存读 / 写 Token",
        "drawer.grayZone": "灰区卸载",
        "drawer.routeGroup": "所属路由组",
        "drawer.runId": "运行 ID",
        "drawer.targetKey": "评分键",
        "drawer.observable": "上游解析模型",
        "plugins.subPlugins": "插件列表",
        "plugins.subScenes": "场景目录",
        "scenes.colName": "场景",
        "scenes.colPool": "目标池",
        "scenes.colAccess": "读写权限",
        "scenes.colTrust": "信任层级",
        "scenes.colRounds": "轮次上限",
        "scenes.colSource": "来源",
        "scenes.colDesc": "说明",
        "scenes.empty": "暂未发现场景定义。",
        "opt.bannerTitle": "自动优化已生效（{count} 条未确认）",
        "opt.bannerSub": "{tx} · {reason}",
        "opt.bannerViewHistory": "查看变更历史",
        "opt.bannerRollback": "一键回滚",
        "opt.bannerDismiss": "知道了",
        "opt.historyTitle": "优化变更历史与回滚",
        "opt.historyEmpty": "暂无优化或路由变更记录。",
        "opt.historyActor.auto": "自动",
        "opt.historyActor.web_ui": "网页",
        "opt.historyActor.agent_cli": "AI 助手",
        "opt.historyActor.human_cli": "CLI",
        "opt.status.applied": "已生效",
        "opt.status.rolled_back": "已回滚",
        "opt.status.partial_rollback": "部分回滚",
        "opt.status.superseded_by_tx": "已被新变更覆盖",
        "opt.status.superseded_by_manual_edit": "已人工修改",
        "opt.status.superseded_by_rollback": "已被回滚覆盖",
        "opt.rollbackBtn": "回滚",
        "opt.rollbackOk": "已回滚 {tx}（恢复 {count} 项配置）。",
        "opt.rollbackFailed": "回滚失败",
        "opt.conflictTitle": "检测到回滚冲突",
        "opt.conflictDesc": "以下配置项在该次优化之后被你或其他终端修改过，请选择处理方式：",
        "opt.colPath": "配置键",
        "opt.colOriginal": "原值",
        "opt.colApplied": "优化写入",
        "opt.colCurrent": "当前值",
        "opt.keepCurrentBtn": "保留当前值（仅回滚无冲突项）",
        "opt.forceRestoreBtn": "强制恢复原值",
        "opt.tombstoneTitle": "已按人工意愿暂停自动优化：",
        "opt.tombstoneItem": "{kind}（{scene}）至 {until}",
        "opt.reenableBtn": "重新允许",
        "opt.reenabledToast": "已重新允许 {key} 的自动优化。",
        "opt.policyTitle": "自动优化策略",
        "opt.policyModeLabel": "运行模式",
        "opt.modeNotify": "仅提示（默认）",
        "opt.modeAuto": "自动优化",
        "opt.modeOff": "关闭",
        "opt.policyGuardSummary": "触发阈值：样本 ≥{n} 且超时率 ≥{pct}% · 强制同计费档位 · {days} 天防拉锯保护",
        "opt.policySaved": "自动优化策略已保存。",
        "jobs.dismiss": "关闭",
        "jobs.dismissStale": "一键清理过期（{count}）",
        "jobs.staleBanner": "有 {count} 条超过 24 小时的历史待确认任务（已不再计入侧栏活动角标）。",
        "jobs.dismissedToast": "已关闭该待确认任务。",
        "jobs.staleDismissedToast": "已清理 {count} 条过期历史任务。",
        "jobs.staleTag": "已过期 >24h",
        "jobs.resumedTag": "已续跑",
        "ctx.local": "本机",
        "ctx.remote": "远程 · 受限模式",
        "ctx.logout": "退出登录",
        "ctx.lockedTip": "高风险安全项仅限本机 (127.0.0.1) 修改",
        "ctx.remoteLockedToast": "该高风险配置仅限本机 (127.0.0.1) 修改。",
        "remote.title": "远程与移动端安全访问",
        "remote.desc": "默认仅监听本机环回。显式开启 LAN / TLS / 反向代理后，远程会话将强制高熵鉴权并自动锁定高风险主机配置。",
        "remote.modeLabel": "监听模式",
        "remote.modeLoopback": "仅本机环回 (127.0.0.1)",
        "remote.modeLan": "局域网双模 (0.0.0.0)",
        "remote.modeProxy": "反向代理接入",
        "remote.tlsOn": "已启用 TLS",
        "remote.tlsOff": "明文 HTTP",
        "remote.keyLabel": "访问密钥",
        "remote.keyEnv": "环境变量托管 (AGENT_OFFLOAD_WEB_KEY)",
        "remote.keyFile": "本机 256-bit 密钥文件",
        "remote.keyNone": "尚未生成",
        "remote.mobileLabel": "5 分钟移动端直连链接",
        "remote.mobileHint": "仅携带 5 分钟短期引导票据（永不暴露主密钥）；刷新页面可生成新链接。",
        "remote.revealBtn": "显示链接",
        "remote.hideBtn": "隐藏",
        "remote.copyLinkBtn": "复制链接",
        "remote.rotateBtn": "轮换 Web Key",
        "remote.rotateConfirm": "确认轮换（旧远程会话立即失效）",
        "remote.rotateDone": "Web Key 已轮换，所有历史远程会话均已失效。",
        "remote.rotateEnvBlocked": "密钥由环境变量 AGENT_OFFLOAD_WEB_KEY 托管，请更新环境变量后重启。",
        "remote.cliLabel": "命令行启动示例",
        "remote.remoteHiddenNote": "移动端直连链接与密钥轮换仅在本机 (127.0.0.1) 可见和操作。",
        "remote.snippetsHiddenNote": "宿主 MCP / Hook 接入配置在远程会话中已自动隐藏。",
        "ro.col": "只读护栏等级",
        "ro.os_sandbox": "OS 沙箱",
        "ro.runtime_hook": "运行时 Hook",
        "ro.acp_permission": "ACP 权限拦截",
        "ro.cli_plan": "CLI 规划模式",
        "ro.toolless_api": "无工具 API",
        "ro.post_run_audit": "事后盘点审计",
        "pg.title": "只读演练场 & A/B 对比",
        "pg.desc": "在隔离空目录与无工具 fast 模式下并发对比 1–2 个已绑定便宜 Worker（最长 20s，受预算门禁约束）。",
        "pg.targetA": "模型 A",
        "pg.targetB": "模型 B（可选）",
        "pg.noneOpt": "无（单模型测试）",
        "pg.promptPlaceholder": "输入简短只读测试词（如：用两句话总结 TCP 与 UDP 的区别）…",
        "pg.runBtn": "开始对比",
        "pg.running": "执行中…",
        "pg.emptyTargets": "请先绑定至少一个便宜 Worker 后再使用演练场。",
        "pg.promptRequired": "请输入 1–1000 字测试提示词。",
        "wb.backendsTitle": "后端配置中心（API & ACP）",
        "wb.apiSub": "HTTP API 后端（仅引用环境变量密钥）",
        "wb.provider": "协议提供方",
        "wb.baseUrl": "接口地址 (Base URL)",
        "wb.apiKeyEnv": "密钥环境变量名",
        "wb.envSet": "环境变量已设",
        "wb.envUnset": "环境变量未设",
        "wb.workerModel": "Worker 模型",
        "wb.fastModel": "Fast 模型",
        "wb.billing": "计费模式",
        "wb.acpSub": "ACP 协议后端",
        "wb.acpAgent": "默认 ACP Agent",
        "wb.customNote": "自定义命令后端（`backends.custom.cmd`）因涉及命令执行，仅限本机终端配置。",
        "wb.saveBtn": "保存配置",
        "wb.saved": "配置已保存。",
        "wb.policyTitle": "多工作区护栏策略 (Guard Policy)",
        "wb.policyDesc": "按全局或具体工作区目录配置 PreToolUse 护栏档位与读写豁免 Glob（`guard_policy.json`）。",
        "wb.scopeDefault": "全局默认",
        "wb.profile": "策略档位",
        "wb.dispatch": "调度模式",
        "wb.allowFrontier": "允许干净上下文旗舰子 Agent",
        "wb.readGlobs": "只读豁免 Glob（逗号分隔）",
        "wb.editGlobs": "编辑豁免 Glob（逗号分隔）",
        "wb.wsPath": "工作区目录绝对路径",
        "wb.addWsBtn": "保存工作区策略",
        "wb.removeBtn": "移除",
        "wb.guardrailsTitle": "运行时防卡死、冷却与预算阈值",
        "wb.repeatFail": "重复报错熔断次数 (0–10)",
        "wb.zeroProg": "零进展循环熔断次数 (0–20)",
        "wb.outageCd": "宕机冷却时间（秒）",
        "wb.rateCd": "限流冷却时间（秒）",
        "wb.dailyUsd": "日预算上限 USD（留空不限）",
        "wb.sessionUsd": "会话预算上限 USD（留空不限）",
        "wb.dailyTok": "日 Token 上限（留空不限）",
        "wb.sessionTok": "会话 Token 上限（留空不限）",
        "wb.warnRatio": "预警比例 (0.10–0.99)",
        "wb.envOverride": "环境变量优先覆盖中",
        "doc.title": "环境体检面板 (Doctor)",
        "doc.runBtn": "立即体检",
        "doc.running": "检测中…",
        "doc.pass": "通过",
        "doc.warn": "提醒",
        "doc.fail": "异常",
        "doc.empty": "点击「立即体检」检测本机环境与护栏健康度。",
        "jobs.resumePlaceholder": "输入补充说明以直接续跑该任务…",
        "jobs.resumeBtn": "发送并续跑",
        "jobs.resuming": "续跑中…",
        "jobs.resumeOk": "已派发续跑子任务 {child}。",
        "jobs.resumeEmpty": "请先输入回复内容再续跑。",
        "plugins.billAll": "全部计费",
        "plugins.trustAll": "全部信任级",
        "plugins.colRating": "社区评分",
        "plugins.rateLink": "查看社区评分讨论 ↗",
        "plugins.noRating": "暂无评分",
        "update.snoozeBtn": "暂缓提醒 v{ver}",
        "update.unsnoozeBtn": "恢复提醒",
        "update.snoozedToast": "已暂缓 v{ver} 更新提醒。",
        "update.unsnoozedToast": "已清除更新暂缓状态。",
        "anom.suspected_network_or_gateway": "疑似网络/网关故障",
        "anom.suspected_account_or_quota": "疑似账号/额度限流",
        "anom.suspected_model_substitution": "疑似上游换模/漂移",
        "anom.suspected_upstream_degradation": "疑似上游质量下降",
        "anom.task_capability_mismatch": "疑似任务超纲",
        "anom.conf.high": "高置信",
        "anom.conf.medium": "中置信",
        "peers.title": "远程对等 CLI 节点 (Peers)",
        "peers.empty": "尚未配置远程对等节点（`config.peers.remotes`）。在另一台自有机器运行 `offload.py serve` 即可免导凭据安全共享便宜 CLI。",
        "peers.probeBtn": "探活",
        "peers.probeOk": "在线 ({ms})",
        "peers.probeFail": "离线：{err}",
        "peers.l2On": "允许 L2 补丁",
        "peers.l1Only": "L1 仅只读",
        "peers.tokenSet": "令牌变量已设",
        "peers.tokenMissing": "缺少令牌变量",
        "audit.viewCouncils": "多模型评审",
        "council.empty": "当前时间窗口内暂无多家族 Council 评审记录。可运行 `offload.py run -s review-diff --council` 生成并排对比。",
        "council.colScene": "场景 / 委员会",
        "council.colAgreement": "共识状态",
        "council.colFindings": "发现数 (高/中/低)",
        "council.colReviewers": "评审模型",
        "council.colCost": "费用 / 屏蔽量",
        "council.drawerTitle": "Council 并排对比 · {id}",
        "council.consensus": "达成共识",
        "council.divergent": "存在分歧 — 需主脑裁决",
        "council.diversityOk": "已验证异构多家族",
        "council.diversityWarn": "多样性提示",
        "council.noExcerpt": "未记录严重级别摘要。",
        "hosts.title": "4 宿主实时状态与 init-host 命令生成器",
        "hosts.desc": "只读检查各支持宿主的原生子代理与安全钩子状态；复制下方生成的 CLI 命令即可在终端安装或刷新。",
        "hosts.statusOk": "已安装",
        "hosts.statusDrift": "检测到漂移",
        "hosts.statusMissing": "未安装",
        "hosts.agentsCount": "{n} 个代理",
        "hosts.hookProfile": "钩子配置",
        "hosts.builderTitle": "交互式 init-host 命令生成器",
        "hosts.optHost": "目标宿主",
        "hosts.optHook": "钩子模式",
        "hosts.optModel": "低价模型（可选）",
        "hosts.optPlan": "包含规划角色 (--include-plan)",
        "hosts.optExec": "包含执行角色 (--include-exec)",
        "hosts.optProjectRules": "Cursor 项目规则路径",
        "storage.title": "存储清理、脱敏导出与安全备份恢复",
        "storage.desc": "安全清理过期日志与历史会话（始终保护活跃/待恢复任务与缓存租约），支持下载脱敏配置包或恢复已校验备份。",
        "storage.traces": "追踪日志",
        "storage.sessions": "异步会话",
        "storage.audit": "审计账本",
        "storage.cache": "缓存租约",
        "storage.activeProtected": "保护 {n} 个活跃任务",
        "storage.retention": "清理早于",
        "storage.days": "{d} 天",
        "storage.dryRunBtn": "演练预览",
        "storage.pruneBtn": "清理过期文件",
        "storage.cleanupDone": "已清理 {traces} 个日志与 {sessions} 个会话（释放 {bytes}，保护 {active} 个活跃任务）。",
        "storage.cleanupDry": "演练结果：预计清理 {traces} 个日志与 {sessions} 个会话（{bytes}）。",
        "storage.exportBtn": "下载脱敏配置",
        "storage.exportDone": "已导出脱敏配置（{ctx}）。",
        "storage.backupsTitle": "已校验的配置备份",
        "storage.noBackups": "暂无可恢复的配置备份。",
        "storage.restoreBtn": "恢复",
        "storage.restoreConfirm": "确认恢复",
        "storage.restoreDone": "已从 {name} 恢复（已生成前置备份，事务 {tx}）。",
        "storage.remoteLocked": "存储清理与备份恢复仅限本机（127.0.0.1）操作。",
        "cmd.trigger": "命令面板",
        "cmd.placeholder": "输入命令或快速跳转页面…",
        "cmd.empty": "无匹配命令。",
        "cmd.hint": "↑↓ 选择 · Enter 执行 · Esc 关闭",
        "cmd.goOverview": "跳转到 概览",
        "cmd.goActivity": "跳转到 任务与流水",
        "cmd.goCouncils": "跳转到 Council 并排对比",
        "cmd.goModels": "跳转到 模型与路由",
        "cmd.goPlugins": "跳转到 插件中心",
        "cmd.goSystem": "跳转到 系统与接入",
        "cmd.openRoi": "打开脱敏 ROI 分享卡片 (SVG)",
        "cmd.smartOpt": "打开智能调优方案",
        "cmd.runDoctor": "运行系统自检 (Doctor)",
        "cmd.exportCfg": "下载脱敏配置 JSON",
        "cmd.toggleTheme": "切换 深色 / 浅色 主题",
        "cmd.toggleLang": "切换界面语言 (EN / 中文)",
        "cmd.toggleExpert": "切换模型专家模式",
        "cmd.refresh": "刷新看板快照",
        "roi.btn": "分享 ROI 卡片",
        "roi.drawerTitle": "脱敏 ROI 分享卡片 (SVG)",
        "roi.desc": "零泄漏矢量卡片（1200x630）。仅包含当前窗口汇总指标，不含仓库名、本地路径、内部网关地址或用户信息。",
        "roi.copySvg": "复制 SVG",
        "roi.downloadSvg": "下载 SVG",
        "roi.downloaded": "已下载 agent-offload-roi.svg。",
        "hint.cmdk": "按 Cmd/Ctrl+K 打开命令面板",
    },
}

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" fill="none">'
    '<defs>'
    '<radialGradient id="fa" cx="32%" cy="22%" r="76%">'
    '<stop offset="0%" stop-color="#FFFFFF"/><stop offset="56%" stop-color="#F2EFE8"/><stop offset="100%" stop-color="#C8C2B4"/>'
    '</radialGradient>'
    '<radialGradient id="fo" cx="32%" cy="24%" r="74%">'
    '<stop offset="0%" stop-color="#FFABB9"/><stop offset="36%" stop-color="#FF4769"/><stop offset="100%" stop-color="#9A0B26"/>'
    '</radialGradient>'
    '</defs>'
    '<rect x="1" y="1" width="62" height="62" rx="15" fill="#06080D" stroke="#4AD8A8" stroke-opacity="0.38" stroke-width="2"/>'
    '<g transform="translate(6 15) scale(0.56)">'
    '<path d="M36 10 C39.6 10, 42 12.4, 42 16 L42 39.5 C42 42.8, 39.4 45.2, 35.8 45.2 C32.6 45.2, 30.2 43.2, 29.8 40.4 C26.8 43.8, 22.3 45.8, 17 45.8 C7.5 45.8, 0.5 38.6, 0.5 28.6 C0.5 18.6, 7.6 11.2, 17.4 11.2 C22.4 11.2, 26.8 13.2, 29.8 16.4 L29.8 15.8 C29.8 12.5, 32.4 10, 36 10 Z" fill="url(#fa)"/>'
    '<rect x="12.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/><rect x="21.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/>'
    '<path d="M68 11.5 C69.2 6.5, 72.8 3.6, 76.8 1.8 C74.6 6, 75.5 7.5, 78.6 7.2 C75.2 10.2, 72.2 12, 70.6 13.8 Z" fill="#FDE047"/>'
    '<circle cx="69.5" cy="29.5" r="17.2" fill="url(#fo)"/>'
    '<rect x="62" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/><rect x="72" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/>'
    '</g></svg>'
)

_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<meta name="theme-color" id="ao-theme-color" content="#06080d" />
<link rel="icon" type="image/svg+xml" href="/favicon.svg" />
<title>agent-offload · Local Audit Dashboard</title>
<style>
  :root, [data-theme="dark"] {
    color-scheme: dark;
    --bg: #06080d; --panel: #0b0f18; --panel2: #111725; --panel3: #172033;
    --header-bg: rgba(6, 8, 13, 0.78);
    --border: rgba(255, 255, 255, 0.085); --border-strong: rgba(255, 255, 255, 0.16);
    --text: #f3f5fa; --muted: #8f9bb0; --muted-dim: #606d84;
    --accent: #4ad8a8; --accent-fg: #4ad8a8; --accent-rgb: 74, 216, 168; --accent-soft: rgba(74, 216, 168, 0.13);
    --ice: #56c2ff; --ice-rgb: 86, 194, 255; --ice-soft: rgba(86, 194, 255, 0.13);
    --ok: #4ad8a8; --ok-soft: rgba(74, 216, 168, 0.13);
    --warn: #fbbf24; --warn-rgb: 251, 191, 36; --warn-soft: rgba(251, 191, 36, 0.11);
    --err: #ff4f73; --err-rgb: 255, 79, 115; --err-soft: rgba(255, 79, 115, 0.13);
    --violet: #a78bfa; --violet-soft: rgba(167, 139, 250, 0.13);
    --mascot-rim: transparent;
    --btn-primary-bg: #f6f8fc; --btn-primary-ink: #07090f;
    --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
    --shadow: 0 24px 60px rgba(0, 0, 0, .68);
    --menu-shadow: 0 14px 36px rgba(0, 0, 0, .62);
    --hover: rgba(255, 255, 255, .038);
    --ctrl-h: 32px;
    --space-1: 4px; --space-2: 8px; --space-3: 12px; --space-4: 16px; --space-5: 20px; --space-6: 24px; --space-7: 28px;
    --sidebar-w: 236px; --sidebar-rail-w: 64px; --topbar-h: 56px;
  }
  [data-theme="light"] {
    color-scheme: light;
    --bg: #f5f4ef; --panel: #ffffff; --panel2: #eeede6; --panel3: #e4e2d8;
    --header-bg: rgba(245, 244, 239, 0.84);
    --border: rgba(17, 20, 28, 0.095); --border-strong: rgba(17, 20, 28, 0.19);
    --text: #11141c; --muted: #4f586a; --muted-dim: #757f94;
    --accent: #0d9488; --accent-fg: #0d9488; --accent-rgb: 13, 148, 136; --accent-soft: rgba(13, 148, 136, 0.11);
    --ice: #0284c7; --ice-rgb: 2, 132, 199; --ice-soft: rgba(2, 132, 199, 0.10);
    --ok: #0d9488; --ok-soft: rgba(13, 148, 136, 0.11);
    --warn: #b45309; --warn-rgb: 180, 83, 9; --warn-soft: rgba(180, 83, 9, 0.09);
    --err: #d91b40; --err-rgb: 217, 27, 64; --err-soft: rgba(217, 27, 64, 0.10);
    --violet: #6d28d9; --violet-soft: rgba(109, 40, 217, 0.10);
    --mascot-rim: rgba(17, 20, 28, 0.24);
    --btn-primary-bg: #11141c; --btn-primary-ink: #f5f4ef;
    --shadow: 0 20px 50px rgba(17, 20, 28, .12);
    --menu-shadow: 0 12px 30px rgba(17, 20, 28, .15);
    --hover: rgba(17, 20, 28, .035);
  }
  * { box-sizing: border-box; scrollbar-width: thin; scrollbar-color: var(--border-strong) transparent; }
  html, body { height: 100%; overflow-x: clip; max-width: 100%; }
  body { margin: 0; font-family: Inter, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background-color: var(--bg); background-image: radial-gradient(56% 360px at 78% 0%, rgba(var(--accent-rgb), 0.10), transparent 72%), radial-gradient(40% 300px at 16% 0%, rgba(var(--err-rgb), 0.055), transparent 70%); background-repeat: no-repeat; color: var(--text); font-size: 13px; line-height: 1.5; -webkit-font-smoothing: antialiased; }
  [data-theme="light"] body { background-image: radial-gradient(56% 340px at 78% 0%, rgba(var(--accent-rgb), 0.07), transparent 72%), radial-gradient(40% 280px at 16% 0%, rgba(var(--err-rgb), 0.035), transparent 70%); }
  .sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
  header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px 14px; padding: 11px 22px; border-bottom: 1px solid var(--border); background: var(--header-bg); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); position: sticky; top: 0; z-index: 25; }
  .brand { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-weight: 650; font-size: 14.5px; letter-spacing: -.02em; min-width: 0; }
  .brand-title { display: inline-flex; align-items: center; gap: 9px; cursor: default; }
  .ao-mark { display: inline-flex; align-items: center; justify-content: center; width: 42px; height: 24px; flex-shrink: 0; }
  .ao-mark svg { width: 42px; height: 24px; display: block; overflow: visible; }
  .ao-mark .mini-o { transform-box: fill-box; transform-origin: 50% 92%; transition: transform .3s cubic-bezier(0.34, 1.56, 0.64, 1); }
  .brand-title:hover .ao-mark .mini-o { animation: aoNavHop .7s cubic-bezier(0.34, 1.56, 0.64, 1); }
  @keyframes aoNavHop { 0%, 100% { transform: translateY(0) scale(1, 1); } 25% { transform: translateY(1.5px) scale(1.15, 0.85); } 55% { transform: translateY(-6px) scale(0.9, 1.12); } 80% { transform: translateY(1px) scale(1.08, 0.92); } }
  .ao-dot { fill: #ffffff; opacity: 0.9; }
  [data-theme="light"] .paper-safe-a { stroke: var(--mascot-rim); stroke-width: 1.5; }
  .badge { display: inline-flex; align-items: center; height: 24px; font-size: 11px; padding: 0 9px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .ver-badge { background: var(--accent-soft); border-color: rgba(var(--accent-rgb), 0.34); color: var(--accent-fg); }
  .tab-nav { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 3px; height: var(--ctrl-h); padding: 2px; border-radius: 9px; background: var(--panel2); border: 1px solid var(--border); }
  .tab-btn { display: inline-flex; align-items: center; gap: 6px; height: 26px; background: transparent; border: 1px solid transparent; color: var(--muted); border-radius: 7px; padding: 0 12px; font-size: 12px; font-weight: 500; cursor: pointer; transition: color .14s ease, background .14s ease, border-color .14s ease; }
  .tab-btn:hover { color: var(--text); background: var(--hover); }
  .tab-btn.active { background: var(--accent-soft); color: var(--accent-fg); border-color: rgba(var(--accent-rgb), 0.36); font-weight: 600; }
  .tab-count { display: none; align-items: center; justify-content: center; min-width: 16px; height: 16px; padding: 0 5px; border-radius: 999px; font-family: var(--mono); font-size: 10px; font-weight: 700; line-height: 1; background: var(--warn); color: #07090f; font-variant-numeric: tabular-nums; flex-shrink: 0; }
  .tab-count.has-count { display: inline-flex; }
  [data-theme="light"] .tab-count { color: #ffffff; }
  .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .seg-group { display: inline-flex; align-items: center; gap: 2px; height: var(--ctrl-h); padding: 2px; border-radius: 9px; background: var(--panel2); border: 1px solid var(--border); }
  .seg-btn { display: inline-flex; align-items: center; justify-content: center; gap: 5px; height: 26px; background: transparent; border: 1px solid transparent; color: var(--muted); border-radius: 7px; padding: 0 10px; font-size: 12px; font-weight: 500; cursor: pointer; white-space: nowrap; transition: all .14s ease; }
  .seg-btn:hover { color: var(--text); }
  .seg-btn.active { background: var(--panel); color: var(--text); border-color: var(--border-strong); font-weight: 600; }
  button, input[type="search"] { height: var(--ctrl-h); background: var(--panel2); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 0 11px; font-size: 12px; font-family: inherit; display: inline-flex; align-items: center; justify-content: center; gap: 6px; cursor: pointer; transition: border-color .15s ease, background .15s ease, color .15s ease, opacity .15s ease; }
  button.btn-sm { height: 26px; padding: 0 9px; font-size: 11.5px; border-radius: 6px; }
  .search-wrap { position: relative; display: inline-flex; align-items: center; flex: 1 1 180px; max-width: 240px; min-width: 150px; }
  .card-head .search-wrap { flex: 0 1 188px; max-width: 188px; min-width: 140px; }
  .search-wrap svg { position: absolute; left: 10px; width: 14px; height: 14px; color: var(--muted); pointer-events: none; }
  .search-wrap input[type="search"] { width: 100%; padding: 0 10px 0 30px; cursor: text; justify-content: flex-start; }
  button:hover:not(:disabled), input[type="search"]:focus { border-color: var(--border-strong); outline: none; }
  input[type="search"]:focus { border-color: var(--accent); }
  button:focus-visible, input:focus-visible, tr.row-click:focus-visible, a:focus-visible, .ao-select-trigger:focus-visible, .tip-btn:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
  button:disabled { opacity: .52; cursor: not-allowed; }
  button.primary { background: var(--btn-primary-bg); border-color: transparent; color: var(--btn-primary-ink); font-weight: 600; }
  button.primary:hover:not(:disabled) { opacity: .92; }
  button.ghost { background: transparent; border-color: transparent; color: var(--muted); }
  button.ghost:hover:not(:disabled) { background: var(--panel2); color: var(--text); border-color: var(--border); }
  button.active { background: var(--accent-soft); border-color: rgba(var(--accent-rgb), 0.36); color: var(--accent-fg); font-weight: 600; }
  button.danger { color: var(--err); border-color: rgba(var(--err-rgb), 0.28); background: transparent; }
  button.danger:hover:not(:disabled) { border-color: var(--err); background: var(--err-soft); }
  button.danger.armed { background: var(--err); border-color: var(--err); color: #fff; font-weight: 600; }
  .link-btn { height: auto; background: transparent; border: none; padding: 2px 4px; color: var(--accent-fg); font-size: 12px; font-weight: 500; cursor: pointer; }
  .link-btn:hover { text-decoration: underline; border-color: transparent; }

  /* Custom Popover Select Menu (replaces unstyled native <select>) */
  .ao-select { position: relative; display: inline-flex; align-items: center; }
  .ao-select-trigger { height: var(--ctrl-h); min-width: 112px; max-width: 200px; padding: 0 30px 0 11px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); color: var(--text); font-size: 12px; display: inline-flex; align-items: center; justify-content: flex-start; position: relative; cursor: pointer; white-space: nowrap; transition: border-color .14s ease, background .14s ease; }
  .ao-select-trigger:hover { border-color: var(--border-strong); }
  .ao-select.open .ao-select-trigger { border-color: var(--accent); background: var(--panel3); }
  .ao-select-trigger.has-val { border-color: rgba(var(--accent-rgb), 0.42); background: var(--accent-soft); color: var(--text); }
  .ao-select-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ao-select-caret { position: absolute; right: 0; top: 0; bottom: 0; width: 26px; display: inline-flex; align-items: center; justify-content: center; border-left: 1px solid var(--border); color: var(--muted); pointer-events: none; transition: transform .15s ease, color .15s ease; }
  .ao-select-caret svg { width: 12px; height: 12px; transition: transform .15s ease; }
  .ao-select.open .ao-select-caret { color: var(--text); }
  .ao-select.open .ao-select-caret svg { transform: rotate(180deg); }
  .ao-menu { position: absolute; top: calc(100% + 5px); left: 0; min-width: max(100%, 190px); max-width: 340px; max-height: 270px; overflow-y: auto; padding: 4px; border-radius: 10px; background: var(--panel); border: 1px solid var(--border-strong); box-shadow: var(--menu-shadow); z-index: 60; display: none; flex-direction: column; gap: 2px; }
  .ao-select.align-right .ao-menu { left: auto; right: 0; }
  .ao-select.open .ao-menu { display: flex; }
  .ao-opt { width: 100%; height: auto; min-height: 30px; padding: 6px 10px; border-radius: 6px; border: none; background: transparent; color: var(--text); font-size: 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px; text-align: left; cursor: pointer; }
  .ao-opt:hover, .ao-opt:focus { background: var(--panel2); border-color: transparent; outline: none; }
  .ao-opt.selected { background: var(--accent-soft); color: var(--accent-fg); font-weight: 600; }
  .ao-opt-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ao-opt-check { color: var(--ok); font-size: 11px; flex-shrink: 0; }
  .ao-opt-empty { padding: 10px; color: var(--muted); font-size: 12px; text-align: center; }

  /* Filter Chips Bar (Plugins categories & Host Snippets) */
  .chip-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  .chip-btn { height: var(--ctrl-h); padding: 0 12px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-size: 12px; font-weight: 500; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; white-space: nowrap; transition: all .14s ease; }
  .chip-btn:hover { color: var(--text); border-color: var(--border-strong); }
  .chip-btn.active { background: var(--accent-soft); color: var(--accent-fg); border-color: rgba(var(--accent-rgb), 0.42); font-weight: 600; }
  .chip-cnt { font-family: var(--mono); font-size: 10.5px; padding: 1px 6px; border-radius: 999px; background: var(--panel); color: var(--muted); font-variant-numeric: tabular-nums; }
  .chip-btn.active .chip-cnt { background: rgba(var(--accent-rgb), 0.16); color: var(--accent-fg); }

  /* Global Accessible Tooltip (? icon + floating #ao-tooltip) */
  .with-tip { display: inline-flex; align-items: center; gap: 5px; }
  .tip-btn { width: 16px; height: 16px; min-width: 16px; padding: 0; border-radius: 50%; border: 1px solid var(--border-strong); background: var(--panel2); color: var(--muted); font-family: var(--mono); font-size: 10px; font-weight: 700; line-height: 1; display: inline-flex; align-items: center; justify-content: center; cursor: help; flex-shrink: 0; }
  .tip-btn:hover, .tip-btn:focus-visible { color: var(--accent-fg); border-color: var(--accent-fg); background: var(--accent-soft); }
  .ao-tooltip { position: fixed; z-index: 90; max-width: 280px; padding: 9px 12px; border-radius: 9px; background: var(--panel3); color: var(--text); border: 1px solid var(--border-strong); box-shadow: var(--menu-shadow); font-size: 12px; line-height: 1.48; pointer-events: none; opacity: 0; transition: opacity .12s ease; }
  .ao-tooltip.show { opacity: 1; }

  /* Semantic Toggle Switch */
  .switch-btn { height: 26px; display: inline-flex; align-items: center; gap: 7px; padding: 0 9px 0 5px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-size: 11.5px; font-weight: 500; cursor: pointer; }
  .switch-btn:hover:not(:disabled) { border-color: var(--border-strong); color: var(--text); }
  .switch-track { position: relative; display: inline-block; width: 28px; height: 16px; border-radius: 999px; background: var(--border-strong); transition: background .16s ease; flex-shrink: 0; }
  .switch-knob { position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #fff; transition: transform .16s ease; box-shadow: 0 1px 2px rgba(0,0,0,.35); }
  .switch-btn.is-on { border-color: rgba(var(--accent-rgb), 0.38); background: var(--ok-soft); color: var(--ok); }
  .switch-btn.is-on .switch-track { background: var(--ok); }
  .switch-btn.is-on .switch-knob { transform: translateX(12px); }

  .auto { height: var(--ctrl-h); display: inline-flex; align-items: center; gap: 6px; padding: 0 10px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); font-size: 12px; color: var(--muted); cursor: pointer; user-select: none; transition: border-color .14s ease, color .14s ease; }
  .auto:hover { border-color: var(--border-strong); color: var(--text); }
  .auto:focus-within { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
  .auto input { position: absolute; width: 1px; height: 1px; margin: 0; overflow: hidden; clip: rect(0, 0, 0, 0); pointer-events: none; }
  .live-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); flex-shrink: 0; transition: background .16s ease, box-shadow .16s ease; }
  .auto:has(input:checked) { color: var(--text); border-color: rgba(var(--accent-rgb), 0.36); background: var(--accent-soft); }
  .auto:has(input:checked) .live-dot { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); animation: livePulse 2.4s ease-in-out infinite; }
  @keyframes livePulse { 0%, 100% { box-shadow: 0 0 0 2px var(--ok-soft); } 50% { box-shadow: 0 0 0 5px var(--ok-soft); } }
  /* Strict 8px Spacing System & Left-Sidebar App Shell */
  .app-shell { display: flex; min-height: 100vh; width: 100%; }
  .sidebar-backdrop { position: fixed; inset: 0; background: rgba(4, 6, 12, .62); backdrop-filter: blur(2px); z-index: 50; opacity: 0; pointer-events: none; transition: opacity .18s ease; }
  .sidebar-backdrop.open { opacity: 1; pointer-events: auto; }
  .app-sidebar { width: var(--sidebar-w); flex: 0 0 var(--sidebar-w); position: sticky; top: 0; height: 100vh; display: flex; flex-direction: column; border-right: 1px solid var(--border); background: var(--panel); padding: var(--space-4) var(--space-3); gap: var(--space-4); overflow-y: auto; z-index: 55; transition: width .18s ease, flex-basis .18s ease, transform .2s ease; }
  .sidebar-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); padding: 0 var(--space-1); min-height: 36px; }
  .sidebar-brand-meta { display: flex; align-items: center; gap: var(--space-2); padding: 0 var(--space-1); }
  .sidebar-nav { display: flex; flex-direction: column; gap: var(--space-4); flex: 1 1 auto; }
  .nav-group { display: flex; flex-direction: column; gap: var(--space-1); }
  .nav-group-label { font-size: 10.5px; font-weight: 650; text-transform: uppercase; letter-spacing: .07em; color: var(--muted-dim); padding: 0 var(--space-2) var(--space-1); }
  .sidebar-item { position: relative; width: 100%; height: 36px; padding: 0 var(--space-3); border-radius: 8px; border: 1px solid transparent; background: transparent; color: var(--muted); font-size: 13px; font-weight: 500; display: flex; align-items: center; justify-content: flex-start; gap: var(--space-3); cursor: pointer; text-align: left; transition: background .14s ease, color .14s ease, border-color .14s ease; }
  .sidebar-item:hover { background: var(--hover); color: var(--text); border-color: transparent; }
  .sidebar-item.active { background: var(--accent-soft); color: var(--accent-fg); border-color: rgba(var(--accent-rgb), 0.32); font-weight: 600; }
  .sidebar-item .nav-label { flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sidebar-footer { margin-top: auto; padding-top: var(--space-3); border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: var(--space-2); }
  .sidebar-util-row { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; padding-top: var(--space-1); }
  .sidebar-util-row .auto { width: 100%; justify-content: center; }
  .app-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; }
  header.page-topbar { display: block; padding: 0; height: var(--topbar-h); border-bottom: 1px solid var(--border); background: var(--header-bg); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); position: sticky; top: 0; z-index: 25; }
  .page-topbar-inner { max-width: 1180px; width: 100%; height: 100%; margin: 0 auto; padding: 0 var(--space-7); display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
  .page-topbar-left { display: flex; align-items: center; gap: var(--space-3); min-width: 0; }
  .page-title { margin: 0; font-size: 16px; font-weight: 650; letter-spacing: -.02em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .mobile-menu-btn { display: none; width: 36px; padding: 0; flex-shrink: 0; }
  .sidebar-collapse-btn { width: 28px; height: 28px; padding: 0; border-radius: 7px; flex-shrink: 0; }
  .icon-btn.sidebar-close-btn { display: none; width: 30px; height: 30px; padding: 0; border-radius: 7px; flex-shrink: 0; }
  .mobile-win-bar { display: none; }
  .filter-sep, .chip-sep { display: inline-block; width: 1px; height: 18px; background: var(--border-strong); margin: 0 2px; flex-shrink: 0; }
  .pool-row-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; width: 100%; flex-wrap: wrap; }
  .pool-row-model { font-family: var(--mono); font-size: 11.5px; color: var(--text); overflow-wrap: anywhere; word-break: break-word; width: 100%; }
  .turn-bars-meta { font-size: 11px; color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; margin-top: 4px; }
  .rm-sublist { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; }
  .rm-chip { display: inline-flex; align-items: center; gap: 4px; padding: 1px 6px; border-radius: 5px; font-family: var(--mono); font-size: 10px; background: var(--panel3); border: 1px solid var(--border); color: var(--muted); }
  .pin-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 10px; padding: 8px 10px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); font-size: 11.5px; }
  .pin-chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 8px; border-radius: 6px; background: var(--accent-soft); border: 1px solid rgba(var(--accent-rgb), 0.35); color: var(--accent-fg); font-family: var(--mono); font-size: 11px; }
  .pin-chip button { height: 18px; min-height: 18px; width: 18px; padding: 0; border: none; background: transparent; color: inherit; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; border-radius: 4px; }
  .pin-chip button:hover { background: rgba(var(--err-rgb), 0.2); color: var(--err); }
  .opt-list { display: flex; flex-direction: column; gap: 10px; margin: 10px 0 14px; }
  .opt-card { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 10px 12px; display: flex; gap: 10px; align-items: flex-start; cursor: pointer; }
  .opt-card:hover { border-color: var(--border-strong); }
  .opt-card input[type="checkbox"] { margin-top: 3px; flex: 0 0 auto; width: 16px; height: 16px; accent-color: var(--accent); }
  .opt-body { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
  .opt-title { font-size: 12.5px; font-weight: 600; color: var(--text); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .opt-diff { font-family: var(--mono); font-size: 11px; color: var(--muted); display: flex; flex-direction: column; gap: 2px; overflow-wrap: anywhere; }
  .opt-diff .after { color: var(--ok); }
  .opt-adv-box { border: 1px dashed var(--border-strong); border-radius: 9px; background: var(--panel2); padding: 10px 12px; margin-top: 12px; display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: var(--muted); }
  .opt-actions-bar { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border); }
  /* Collapsed desktop rail (64px) */
  .app-shell.rail .app-sidebar { width: var(--sidebar-rail-w); flex-basis: var(--sidebar-rail-w); padding: var(--space-4) var(--space-2); }
  .app-shell.rail .brand-text, .app-shell.rail .sidebar-brand-meta, .app-shell.rail .nav-group-label, .app-shell.rail .nav-label, .app-shell.rail .sidebar-util-row .auto span:last-child { display: none; }
  .app-shell.rail .sidebar-head { justify-content: center; flex-direction: column; gap: var(--space-2); padding: 0; }
  .app-shell.rail .sidebar-item { justify-content: center; padding: 0; }
  .app-shell.rail .sidebar-item .tab-count.has-count { position: absolute; top: 2px; right: 5px; min-width: 14px; height: 14px; padding: 0 3px; font-size: 9px; box-shadow: 0 0 0 2px var(--panel); pointer-events: none; }
  .app-shell.rail .sidebar-util-row { justify-content: center; }
  .app-shell.rail .sidebar-util-row .auto { width: 36px; padding: 0; flex: 0 0 auto; }
  main { max-width: 1180px; width: 100%; margin: 0 auto; padding: var(--space-6) var(--space-7) 64px; display: flex; flex-direction: column; gap: var(--space-5); }
  .view-panel { display: flex; flex-direction: column; gap: var(--space-5); min-width: 0; }
  #expertModelsView { display: flex; flex-direction: column; gap: var(--space-5); min-width: 0; }
  .tab-hidden { display: none !important; }

  /* Living Duo Pulse Ribbon (Overview Mission Control) */
  .duo-ribbon { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px 18px; padding: 11px 16px; border-radius: 12px; background: var(--panel); border: 1px solid var(--border); position: relative; overflow: hidden; }
  .duo-ribbon::before { content: ""; position: absolute; inset: 0 0 auto; height: 1px; background: linear-gradient(90deg, transparent, rgba(var(--accent-rgb), 0.45), transparent); pointer-events: none; }
  .duo-ribbon-left { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; min-width: 0; }
  .pulse-bars { display: inline-flex; align-items: flex-end; gap: 3px; height: 15px; }
  .pulse-bars i { display: block; width: 2.5px; height: 10px; border-radius: 2px; background: var(--ok); opacity: .85; transform-origin: bottom center; animation: kvRibbon 2.2s ease-in-out infinite; }
  .pulse-bars i:nth-child(2n) { height: 14px; animation-delay: -.4s; }
  .pulse-bars i:nth-child(3n) { height: 8px; animation-delay: -.9s; }
  .pulse-bars i:nth-child(4n) { height: 15px; animation-delay: -1.3s; }
  .pulse-bars.cooling i { background: var(--warn); }
  @keyframes kvRibbon { 0%, 100% { transform: scaleY(.62); opacity: .55; } 50% { transform: scaleY(1); opacity: 1; } }
  .duo-ribbon-status { font-size: 12.5px; font-weight: 600; color: var(--text); display: inline-flex; align-items: center; gap: 8px; }
  .duo-ribbon-sub { font-family: var(--mono); font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .duo-workers { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .worker-chip { height: 25px; padding: 0 10px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--text); font-family: var(--mono); font-size: 11px; font-weight: 500; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .worker-chip:hover { border-color: rgba(var(--accent-rgb), 0.45); background: var(--accent-soft); color: var(--accent-fg); }
  .worker-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--ok); box-shadow: 0 0 6px rgba(var(--accent-rgb), 0.65); }

  .strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: var(--space-4); }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: var(--space-4) var(--space-5); min-height: 112px; display: flex; flex-direction: column; justify-content: space-between; gap: var(--space-2); min-width: 0; transition: border-color .16s ease; }
  .kpi:hover { border-color: var(--border-strong); }
  .kpi.kpi-hero { border-color: rgba(var(--accent-rgb), 0.24); background: linear-gradient(180deg, rgba(var(--accent-rgb), 0.055), var(--panel) 55%); }
  .kpi .lbl { color: var(--muted); font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .045em; display: inline-flex; align-items: center; gap: 5px; }
  .kpi .val { font-size: 24px; font-weight: 700; line-height: 1.12; font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -.025em; }
  .kpi .sub { color: var(--muted); font-size: 11.5px; line-height: 1.45; font-variant-numeric: tabular-nums; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; }
  .ok { color: var(--ok); } .warn { color: var(--warn); } .err { color: var(--err); } .acc { color: var(--accent-fg); } .ice { color: var(--ice); }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: var(--space-5); min-width: 0; }
  .card-head { display: flex; justify-content: space-between; align-items: center; gap: var(--space-3) var(--space-4); margin-bottom: var(--space-4); flex-wrap: wrap; }
  .card h2 { margin: 0; font-size: 14.5px; font-weight: 650; letter-spacing: -.015em; display: inline-flex; align-items: center; gap: 6px; }
  .card h3 { margin: var(--space-5) 0 var(--space-2); font-size: 11px; font-weight: 650; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; display: inline-flex; align-items: center; gap: 6px; }
  .card-head h3 { margin: 0; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(460px, 100%), 1fr)); gap: 16px; }
  .grid-2 > * { min-width: 0; }
  .filters { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }
  .table-scroll { width: 100%; overflow-x: auto; border-radius: 8px; }
  .table-scroll.tall { max-height: 66vh; overflow-y: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 8px 7px; border-bottom: 1px solid var(--border); vertical-align: middle; }
  th { color: var(--muted); font-weight: 600; font-size: 11px; letter-spacing: .035em; white-space: nowrap; }
  th.sortable { padding: 4px 4px; }
  .th-sort-btn { height: 24px; padding: 0 5px; border: none; background: transparent; color: inherit; font: inherit; letter-spacing: inherit; display: inline-flex; align-items: center; gap: 4px; border-radius: 5px; cursor: pointer; }
  .th-sort-btn:hover { background: var(--hover); color: var(--text); border-color: transparent; }
  .th-sort-btn.is-sorted { color: var(--accent-fg); }
  .th-sort-btn .sort-ico { width: 11px; height: 11px; opacity: .35; transition: opacity .12s ease; }
  .th-sort-btn.is-sorted .sort-ico { opacity: 1; }
  .table-scroll thead th { position: sticky; top: 0; background: var(--panel); z-index: 2; box-shadow: inset 0 -1px 0 var(--border); }
  tbody tr:hover { background: var(--hover); }
  tr.row-click { cursor: pointer; }
  tr.row-dim { opacity: .66; transition: opacity .15s ease; }
  tr.row-dim:hover { opacity: 1; }
  td.num, .mono, .num { font-family: var(--mono); font-variant-numeric: tabular-nums; }
  .nowrap { white-space: nowrap; }
  .trunc-cell { max-width: 132px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .msg-cell { max-width: 148px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .pill-group { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px 6px; }
  .pill-group.nowrap { flex-wrap: nowrap; }
  .pill { display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 6px; font-size: 10.5px; line-height: 1.38; font-family: var(--mono); border: 1px solid var(--border); background: var(--panel2); color: var(--muted); white-space: nowrap; margin: 2px 4px 2px 0; vertical-align: middle; }
  .pill-group .pill { margin: 0; }
  .st-working { color: var(--ice); border-color: rgba(var(--ice-rgb), 0.36); background: var(--ice-soft); }
  .st-completed, .st-ok, .st-ready { color: var(--ok); border-color: rgba(var(--accent-rgb), 0.36); background: var(--ok-soft); }
  .st-needs_input, .st-escalated, .st-partial_timeout, .st-unbound, .st-unmetered, .st-needs_login, .st-deprecated, .st-quota_cooldown, .st-blocked, .st-guardrail { color: var(--warn); border-color: rgba(var(--warn-rgb), 0.34); background: var(--warn-soft); }
  .st-failed, .st-interrupted, .st-stopped, .st-timeout, .st-missing, .st-stall_detected, .st-stall_escalated, .st-hash_mismatch, .st-yanked, .st-quarantined, .st-runtime_missing, .st-error, .st-config_error, .st-read_only_violation, .st-max_rounds_exceeded, .st-circuit_breaker_tripped { color: var(--err); border-color: rgba(var(--err-rgb), 0.36); background: var(--err-soft); }
  .st-disabled { color: var(--muted); border-color: var(--border); background: transparent; }

  /* Plugins color-coded category glyphs (matches agentoffload.dev/plugins/) */
  .plug-id-wrap { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .plug-glyph { width: 30px; height: 30px; border-radius: 8px; border: 1px solid rgba(var(--accent-rgb), 0.3); background: var(--accent-soft); color: var(--accent-fg); display: inline-flex; align-items: center; justify-content: center; font-family: var(--mono); font-size: 10.5px; font-weight: 700; flex: 0 0 auto; }
  .plug-glyph[data-g="PA"] { border-color: rgba(var(--err-rgb), 0.35); background: var(--err-soft); color: var(--err); }
  .plug-glyph[data-g="CLI"] { border-color: rgba(var(--ice-rgb), 0.35); background: var(--ice-soft); color: var(--ice); }
  .plug-glyph[data-g="BR"] { border-color: rgba(167, 139, 250, 0.35); background: var(--violet-soft); color: var(--violet); }
  .plug-glyph[data-g="PK"], .plug-glyph[data-g="HS"] { border-color: rgba(var(--warn-rgb), 0.35); background: var(--warn-soft); color: var(--warn); }
  .ext-empty-strip { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 9px 13px; border-radius: 8px; border: 1px dashed var(--border-strong); background: var(--panel2); color: var(--muted); font-size: 12px; margin-bottom: 12px; }

  .chain-flow { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px 5px; }
  .chain-arrow { color: var(--muted); font-family: var(--mono); font-size: 11px; }
  .pager { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border); font-size: 12px; color: var(--muted); }
  .pager-controls { display: inline-flex; align-items: center; gap: 8px; }
  .alert-strip { background: var(--warn-soft); border: 1px solid rgba(var(--warn-rgb), 0.42); border-radius: 10px; padding: 12px 15px; display: flex; flex-direction: column; gap: 10px; }
  .alert-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
  .plugin-banner { padding: 9px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel2); color: var(--muted); font-size: 12px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
  .inline-code { font-family: var(--mono); font-size: 11px; padding: 1px 6px; border-radius: 5px; background: var(--panel3); border: 1px solid var(--border); color: var(--text); }
  .preset-confirm { padding: 9px 12px; border-radius: 8px; border: 1px solid rgba(var(--warn-rgb), 0.48); background: var(--warn-soft); color: var(--text); font-size: 12px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
  .plugin-err { color: var(--err); font-size: 12px; margin-bottom: 8px; }
  .ext-link { height: var(--ctrl-h); display: inline-flex; align-items: center; color: var(--accent-fg); text-decoration: none; font-size: 12px; font-weight: 500; padding: 0 12px; border: 1px solid rgba(var(--accent-rgb), 0.36); border-radius: 8px; background: var(--accent-soft); white-space: nowrap; transition: border-color .14s ease, background .14s ease; }
  .ext-link:hover { border-color: var(--accent); }

  /* Pure CSS distortion-free Progress Bars (zero stretched SVG!) */
  .bar-track { width: 100%; max-width: 240px; height: 6px; border-radius: 999px; background: var(--panel2); overflow: hidden; }
  .bar-track .bar-fill { height: 100%; border-radius: 999px; transition: width .25s ease; }
  .bar-fill.accent { background: var(--accent); }
  .bar-fill.ice { background: var(--ice); }
  .bar-fill.ok { background: var(--ok); }
  .bar-fill.err { background: var(--err); }
  .bar-fill.warn { background: var(--warn); }
  .funnel-meta { font-size: 11px; color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; margin-top: 5px; }
  .bar-wrap { background: var(--panel2); border-radius: 999px; height: 6px; overflow: hidden; margin-top: 4px; }
  .bar-wrap .bar-fill { height: 100%; border-radius: 999px; background: var(--accent); transition: width .25s ease; }

  .pool-grid { display: flex; flex-direction: column; gap: 10px; margin-top: 8px; }
  .pool-card { background: var(--panel2); border: 1px solid var(--border); border-radius: 9px; padding: 10px 12px; min-width: 0; }
  .pool-card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
  .pool-title { font-family: var(--mono); font-size: 11.5px; font-weight: 600; color: var(--text); }
  .summary-list { display: flex; flex-wrap: wrap; gap: 8px 16px; padding: 10px 12px; border-radius: 9px; background: var(--panel2); border: 1px solid var(--border); font-size: 12px; margin-bottom: 10px; }
  details.raw-details { margin-top: 10px; }
  details.raw-details summary { cursor: pointer; font-size: 11.5px; color: var(--muted); user-select: none; }
  details.raw-details summary:hover { color: var(--text); }
  .code-box { border: 1px solid var(--border); border-radius: 9px; background: var(--panel2); overflow: hidden; margin-top: 8px; }
  .code-box-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 6px 10px; border-bottom: 1px solid var(--border); background: var(--panel3); font-size: 11px; color: var(--muted); }
  .code-box pre { border: none; border-radius: 0; margin: 0; background: transparent; }
  pre { background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; padding: 10px; overflow: auto; max-width: 100%; max-height: 320px; font-family: var(--mono); font-size: 11.5px; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; margin: 8px 0 0; font-variant-numeric: tabular-nums; }
  .upd-policy { background: var(--panel2); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 10px; }
  .upd-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  .upd-msg { font-size: 11.5px; color: var(--muted); overflow-wrap: anywhere; }
  .turn-bars { display: flex; gap: 3px; align-items: flex-end; height: 48px; margin: 10px 0; }
  .tbar { background: var(--ice); min-width: 12px; border-radius: 3px 3px 0 0; }
  .muted { color: var(--muted); }
  .empty { color: var(--muted); padding: 20px 0; text-align: center; }
  .hints { display: flex; gap: 16px; color: var(--muted); font-size: 11px; flex-wrap: wrap; }
  .drawer-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.52); backdrop-filter: blur(3px); opacity: 0; pointer-events: none; transition: opacity .18s ease; z-index: 40; }
  .drawer-backdrop.open { opacity: 1; pointer-events: auto; }
  .drawer { position: fixed; top: 0; right: 0; height: 100vh; width: min(600px, 94vw); background: var(--panel); border-left: 1px solid var(--border-strong); box-shadow: var(--shadow); transform: translateX(102%); visibility: hidden; pointer-events: none; transition: transform .22s cubic-bezier(.2,.8,.2,1), visibility 0s linear .22s; z-index: 50; display: flex; flex-direction: column; }
  .drawer.open { transform: translateX(0); visibility: visible; pointer-events: auto; transition: transform .22s cubic-bezier(.2,.8,.2,1), visibility 0s linear 0s; }
  .drawer-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 14px 18px; border-bottom: 1px solid var(--border); }
  .drawer-head h2 { margin: 0; font-size: 14px; font-weight: 600; }
  .drawer-body { padding: 14px 18px 40px; overflow: auto; }
  .drawer-sub { font-size: 11px; text-transform: uppercase; letter-spacing: .05em; margin-bottom: 8px; }
  .kv-list { display: flex; flex-direction: column; }
  .kv { display: grid; grid-template-columns: 150px 1fr; gap: 10px; padding: 6px 0; border-bottom: 1px solid var(--border); }
  .kv .k { color: var(--muted); font-size: 11px; }
  .kv .v { font-family: var(--mono); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; word-break: break-word; }
  .guard-block { border: 1px solid rgba(var(--warn-rgb), 0.45); border-radius: 8px; padding: 10px 12px; margin: 4px 0 14px; background: var(--warn-soft); }
  .guard-title { font-size: 11px; text-transform: uppercase; letter-spacing: .05em; color: var(--warn); margin-bottom: 4px; font-weight: 600; }
  .guard-msg { font-family: var(--mono); font-size: 12px; white-space: pre-wrap; }
  .pause-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; }
  .pause-card { border: 1px solid rgba(var(--warn-rgb), 0.45); background: var(--warn-soft); border-radius: 10px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
  .pause-card.expired { border-color: rgba(var(--err-rgb), 0.45); background: var(--err-soft); opacity: .88; }
  .pause-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  .pause-kind { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; padding: 2px 8px; border-radius: 999px; border: 1px solid rgba(var(--warn-rgb), 0.45); color: var(--warn); }
  .pause-expiry { font-family: var(--mono); font-size: 11px; color: var(--warn); }
  .pause-expiry.expired { color: var(--err); font-weight: 600; }
  .pause-prompt { font-size: 13px; line-height: 1.45; white-space: pre-wrap; word-break: break-word; }
  .pause-choices { display: flex; flex-wrap: wrap; gap: 6px; }
  .choice-chip { height: 28px; font-size: 12px; padding: 0 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel2); cursor: pointer; }
  .choice-chip.active { border-color: var(--accent); color: var(--accent-fg); background: var(--accent-soft); }
  .pause-cmd-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .pause-cmd { font-family: var(--mono); font-size: 11.5px; background: var(--panel2); border: 1px solid var(--border); border-radius: 7px; padding: 6px 10px; word-break: break-all; flex: 1 1 260px; }
  .pause-warn { font-size: 11.5px; color: var(--warn); }
  .pause-note { font-size: 11.5px; color: var(--muted); }
  .toast { position: fixed; right: 20px; bottom: 20px; z-index: 80; max-width: 360px; padding: 10px 14px; border-radius: 10px; background: var(--panel); color: var(--text); border: 1px solid var(--border-strong); box-shadow: var(--shadow); font-size: 12.5px; opacity: 0; transform: translateY(10px); pointer-events: none; transition: opacity .18s ease, transform .18s ease; }
  .toast.show { opacity: 1; transform: translateY(0); }
  .toast.ok { border-color: var(--ok); }
  .toast.err { border-color: var(--err); }
  /* v2.9 Control Plane Components */
  .action-list { display: flex; flex-direction: column; gap: 8px; }
  .action-item { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 12px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); font-size: 12.5px; }
  .action-item.warn { border-color: rgba(245, 158, 11, 0.45); background: var(--warn-soft); }
  .action-item.err { border-color: rgba(239, 68, 68, 0.45); background: var(--err-soft); }
  .onboard-card { border: 1px solid rgba(var(--accent-rgb), 0.36); background: linear-gradient(135deg, var(--accent-soft), var(--panel)); border-radius: 12px; padding: 16px 18px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 10px; }
  .onboard-steps { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }
  .onboard-step { padding: 8px 10px; border-radius: 8px; background: var(--panel); border: 1px solid var(--border); font-size: 12px; color: var(--text); }
  .pool-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; margin-bottom: 14px; }
  .pool-editor { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 12px; display: flex; flex-direction: column; gap: 8px; }
  .pool-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; padding: 8px 10px; border-radius: 8px; background: var(--panel); border: 1px solid var(--border); }
  .pool-row.primary { border-color: rgba(var(--accent-rgb), 0.45); }
  .pool-row-main { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; flex: 1 1 160px; }
  .pool-row-acts { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
  .pool-add-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 2px; }
  .pool-select { flex: 1 1 180px; min-width: 0; height: var(--ctrl-h); background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 0 10px; font-family: var(--mono); font-size: 12px; }
  .smoke-chip { font-family: var(--mono); font-size: 11px; padding: 2px 7px; border-radius: 999px; border: 1px solid var(--border); }
  .smoke-chip.ok { border-color: var(--ok); color: var(--ok); }
  .smoke-chip.err { border-color: var(--err); color: var(--err); }
  .score-bar-wrap { display: flex; align-items: center; gap: 8px; min-width: 110px; }
  .band-trusted { border-color: var(--ok); color: var(--ok); background: rgba(74, 216, 168, 0.12); }
  .band-standard { border-color: var(--border-strong); color: var(--text); }
  .band-degraded { border-color: var(--err); color: var(--err); background: var(--err-soft); }
  .fb-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 12px; margin-bottom: 12px; border-radius: 8px; border: 1px solid var(--border-strong); background: var(--panel2); }
  .fb-btn { display: inline-flex; align-items: center; gap: 5px; height: var(--ctrl-h); padding: 0 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel); color: var(--text); font-size: 12px; font-weight: 500; cursor: pointer; touch-action: manipulation; }
  .fb-btn:hover { border-color: var(--accent); }
  .fb-btn.voted-up { border-color: var(--ok); color: var(--ok); background: rgba(74, 216, 168, 0.14); font-weight: 600; }
  .fb-btn.voted-down { border-color: var(--err); color: var(--err); background: var(--err-soft); font-weight: 600; }
  .rg-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 10px; }
  .rg-card { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; }
  button, a, select, input { touch-action: manipulation; }
  /* Unified offline SVG iconfont system (zero emoji) */
  .ao-ico { width: 15px; height: 15px; display: inline-block; vertical-align: -0.18em; flex-shrink: 0; stroke: currentColor; fill: none; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
  .ao-ico-sm { width: 13px; height: 13px; }
  .ao-ico-lg { width: 18px; height: 18px; }
  .icon-btn { display: inline-flex; align-items: center; justify-content: center; gap: 5px; }
  .icon-btn.mobile-menu-btn { display: none; width: 36px; padding: 0; flex-shrink: 0; }
  .gear-btn { width: var(--ctrl-h); padding: 0; justify-content: center; }
  .gear-btn.active { border-color: rgba(var(--accent-rgb), 0.55); background: var(--accent-soft); color: var(--accent-fg); }
  /* v2.11 Verdict Hero (zero outer margin; parent .view-panel gap governs rhythm) */
  .verdict-hero { border: 1px solid var(--border-strong); border-radius: 12px; background: var(--panel); padding: var(--space-4) var(--space-5); margin: 0; display: flex; flex-direction: column; gap: var(--space-3); }
  .verdict-hero.st-healthy { border-color: rgba(74, 216, 168, 0.32); background: linear-gradient(135deg, rgba(74, 216, 168, 0.07), var(--panel)); }
  .verdict-hero.st-attention { border-color: rgba(245, 158, 11, 0.42); background: linear-gradient(135deg, var(--warn-soft), var(--panel)); }
  .verdict-hero.st-action_needed { border-color: rgba(239, 68, 68, 0.45); background: linear-gradient(135deg, var(--err-soft), var(--panel)); }
  .verdict-hero.st-empty { border-color: rgba(var(--accent-rgb), 0.4); background: linear-gradient(135deg, var(--accent-soft), var(--panel)); }
  .verdict-top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
  .verdict-main { display: flex; align-items: flex-start; gap: 10px; min-width: 0; flex: 1 1 240px; }
  .verdict-dot { width: 28px; height: 28px; border-radius: 8px; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; background: var(--panel2); border: 1px solid var(--border); }
  .verdict-hero.st-healthy .verdict-dot { color: var(--ok); border-color: rgba(74, 216, 168, 0.35); }
  .verdict-hero.st-attention .verdict-dot { color: var(--warn); border-color: rgba(245, 158, 11, 0.45); }
  .verdict-hero.st-action_needed .verdict-dot { color: var(--err); border-color: rgba(239, 68, 68, 0.45); }
  .verdict-hero.st-empty .verdict-dot { color: var(--accent-fg); border-color: rgba(var(--accent-rgb), 0.45); }
  .verdict-title { font-size: 15px; font-weight: 600; line-height: 1.3; }
  .verdict-sub { font-size: 12.5px; color: var(--muted); margin-top: 2px; line-height: 1.45; }
  .verdict-chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .verdict-chips .pill { white-space: normal; overflow-wrap: anywhere; max-width: 100%; line-height: 1.35; }
  /* v2.10 Simple Mode 3 Intent Cards on Models */
  .intent-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
  .intent-card { border: 1px solid var(--border); border-radius: 11px; background: var(--panel2); padding: 14px; display: flex; flex-direction: column; gap: 10px; }
  .intent-card.st-degraded { border-color: rgba(239, 68, 68, 0.42); }
  .intent-card.st-warn { border-color: rgba(245, 158, 11, 0.4); }
  .intent-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
  .intent-title { font-size: 14px; font-weight: 600; }
  .intent-desc { font-size: 11.5px; color: var(--muted); margin-top: 2px; }
  .intent-primary { font-family: var(--mono); font-size: 12.5px; padding: 7px 10px; border-radius: 8px; background: var(--panel); border: 1px solid var(--border); overflow-wrap: anywhere; }
  .intent-scenes { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
  .intent-scene-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 3px 0; border-bottom: 1px dashed var(--border); }
  .intent-scene-row:last-child { border-bottom: none; }
  .intent-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-top: auto; padding-top: 4px; }
  .expert-toggle-wrap { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--muted); }
  .mobile-settings-bar { display: none; }
  /* Mobile fixed bottom nav (hidden on desktop >= 721px) */
  .mobile-nav { display: none; }
  @media (min-width: 721px) and (max-width: 1023px) {
    .grid-2 { grid-template-columns: 1fr; }
    .app-sidebar { width: var(--sidebar-rail-w); flex-basis: var(--sidebar-rail-w); padding: var(--space-4) var(--space-2); }
    .app-sidebar .brand-text, .app-sidebar .sidebar-brand-meta, .app-sidebar .nav-group-label, .app-sidebar .nav-label, .app-sidebar .sidebar-util-row .auto span:last-child, .sidebar-collapse-btn { display: none; }
    .app-sidebar .sidebar-head { justify-content: center; padding: 0; }
    .app-sidebar .sidebar-item { justify-content: center; padding: 0; }
    .app-sidebar .sidebar-item .tab-count.has-count { position: absolute; top: 2px; right: 5px; min-width: 14px; height: 14px; padding: 0 3px; font-size: 9px; box-shadow: 0 0 0 2px var(--panel); pointer-events: none; }
    .app-sidebar .sidebar-util-row { justify-content: center; }
    .app-sidebar .sidebar-util-row .auto { width: 36px; padding: 0; flex: 0 0 auto; }
    .page-topbar-inner { padding: 0 var(--space-4); }
    main { padding: var(--space-5) var(--space-4) 56px; }
    .strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 820px) {
    .kv { grid-template-columns: 1fr; gap: 2px; }
  }
  @media (max-width: 720px) {
    .grid-2 { grid-template-columns: 1fr; }
    .icon-btn.mobile-menu-btn { display: inline-flex; width: 40px; }
    .sidebar-collapse-btn { display: none; }
    /* Slide-in grouped sidebar drawer on mobile & narrow IDE panes (always full-width even if desktop rail was saved) */
    .app-sidebar, .app-shell.rail .app-sidebar { position: fixed; top: 0; left: 0; bottom: 0; width: min(272px, 84vw); flex: none; flex-basis: auto; transform: translateX(-106%); box-shadow: var(--shadow); padding: var(--space-4) var(--space-3) calc(var(--space-4) + env(safe-area-inset-bottom, 0px)); }
    .app-shell.sidebar-open .app-sidebar { transform: translateX(0); }
    .app-shell.rail .brand-text, .app-shell.rail .sidebar-brand-meta, .app-shell.rail .nav-group-label, .app-shell.rail .nav-label, .app-shell.rail .sidebar-util-row .auto span:last-child { display: revert; }
    .app-shell.rail .sidebar-head { flex-direction: row; justify-content: space-between; padding: 0 var(--space-1); }
    .app-shell.rail .sidebar-item { justify-content: flex-start; padding: 0 10px; }
    .app-shell.rail .sidebar-item .tab-count.has-count { position: static; margin-left: auto; min-width: 18px; height: 18px; padding: 0 5px; font-size: 10.5px; box-shadow: none; }
    .app-shell.rail .sidebar-util-row { justify-content: flex-start; }
    .app-shell.rail .sidebar-util-row .auto { width: 100%; padding: 0 10px; flex: 1 1 auto; }
    .icon-btn.sidebar-close-btn { display: inline-flex; width: 32px; height: 32px; min-height: 32px; }
    .filter-sep { display: none; }
    header.page-topbar { height: 52px; }
    .page-topbar-inner { padding: 0 var(--space-3); gap: var(--space-2); }
    .page-topbar #winControls, .page-topbar #theme-toggle, .page-topbar #lang-toggle, .hide-narrow, .hints { display: none !important; }
    .mobile-win-bar { display: flex; align-items: center; justify-content: flex-start; padding: 8px var(--space-3) 0; }
    .mobile-win-bar .seg-group { width: 100%; }
    .mobile-win-bar .seg-btn { flex: 1 1 0; justify-content: center; min-height: 34px; }
    .mobile-settings-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin-bottom: var(--space-4); padding-bottom: var(--space-3); border-bottom: 1px solid var(--border); }
    .search-wrap { max-width: none; width: 100%; flex: 1 1 100%; }
    main { padding: var(--space-4) var(--space-3) calc(76px + env(safe-area-inset-bottom, 0px)); gap: var(--space-4); }
    .view-panel, #expertModelsView { gap: var(--space-4); }
    .strip { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-2); }
    .kpi { padding: var(--space-3); min-height: 98px; }
    .kpi .val { font-size: 20px; }
    .card { padding: var(--space-4); }
    .verdict-hero { padding: var(--space-3) var(--space-4); }
    .verdict-top > button { width: 100%; justify-content: center; }
    .pool-grid, .rg-grid, .intent-grid { grid-template-columns: 1fr; }
    .seg-group { height: auto; }
    .pool-row-main .mono { overflow-wrap: anywhere; word-break: break-word; }
    button, .seg-btn, .chip-btn, .fb-btn, .btn-sm, .ao-select-trigger, .pool-select { min-height: 40px; }
    .switch-btn { min-height: 26px; height: 26px; width: auto; flex-shrink: 0; }
    .mobile-menu-btn { width: 40px; }
    .tip-btn { width: 20px; height: 20px; min-height: 20px; font-size: 11px; flex-shrink: 0; }
    input[type="search"], input[type="text"], select { font-size: 16px; min-height: 42px; }
    /* Bottom-sheet drawer on mobile & narrow IDE panes */
    .drawer { top: auto; left: 0; right: 0; bottom: 0; width: 100%; max-width: 100vw; height: auto; max-height: 86dvh; border-left: none; border-top: 1px solid var(--border-strong); border-radius: 16px 16px 0 0; transform: translateY(104%); padding-bottom: env(safe-area-inset-bottom, 0px); }
    .drawer.open { transform: translateY(0); }
    .toast { left: 12px; right: 12px; bottom: calc(68px + env(safe-area-inset-bottom, 0px)); max-width: none; }
    /* Fixed 4-Tab Bottom Bar */
    .mobile-nav { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); position: fixed; left: 0; right: 0; bottom: 0; z-index: 45; background: var(--panel); border-top: 1px solid var(--border-strong); padding: 4px 4px calc(4px + env(safe-area-inset-bottom, 0px)); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); }
    .mobile-nav-btn { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px; min-height: 48px; padding: 4px 2px; border: none; border-radius: 8px; background: transparent; color: var(--muted); font-size: 10.5px; font-weight: 500; position: relative; }
    .mobile-nav-btn svg { width: 18px; height: 18px; }
    .mobile-nav-btn.active { color: var(--accent-fg); background: var(--accent-soft); font-weight: 600; }
    .mobile-nav-btn .tab-count.has-count { position: absolute; top: 3px; right: 16%; min-width: 14px; height: 14px; padding: 0 3px; font-size: 9px; box-shadow: 0 0 0 2px var(--panel); }
    /* Responsive Table -> Stacked Cards on <=720px */
    .table-scroll { overflow-x: visible; }
    table.mobile-cards thead { display: none; }
    table.mobile-cards, table.mobile-cards tbody, table.mobile-cards tr, table.mobile-cards td { display: block; width: 100%; }
    table.mobile-cards tr { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 8px 10px; margin-bottom: 8px; }
    table.mobile-cards td { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 5px 0; border-bottom: 1px dashed var(--border); text-align: right; white-space: normal; max-width: none !important; overflow: visible !important; text-overflow: clip !important; overflow-wrap: anywhere; word-break: break-word; }
    table.mobile-cards td .trunc-cell, table.mobile-cards td .msg-cell, table.mobile-cards td .nowrap { max-width: none !important; white-space: normal !important; overflow: visible !important; text-overflow: clip !important; }
    table.mobile-cards td .pill-group { justify-content: flex-end; flex-wrap: wrap; }
    table.mobile-cards td:last-child { border-bottom: none; }
    table.mobile-cards td::before { content: attr(data-label); color: var(--muted); font-size: 11px; font-family: var(--sans); font-weight: 500; text-align: left; flex: 0 0 auto; max-width: 42%; }
  }
  @media (max-width: 480px) {
    .card-head .seg-btn { padding: 0 7px; font-size: 11px; min-height: 34px; }
  }
  /* Legacy mobile breakpoint marker retained for test compatibility */
  @media (max-width: 640px) {
    .strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (prefers-reduced-motion: reduce) {
    .ao-mark .mini-o, .pulse-bars i, .live-dot { animation: none !important; }
  }
  .auto-opt-banner { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 12px 14px; margin-bottom: 12px; border-radius: 12px; background: var(--accent-soft); border: 1px solid rgba(var(--accent-rgb), 0.32); }
  .auto-opt-banner-copy { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1 1 260px; }
  .auto-opt-banner-title { font-size: 13px; font-weight: 600; color: var(--fg); }
  .auto-opt-banner-sub { font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
  .tombstone-strip { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 10px; margin-bottom: 10px; border-radius: 8px; background: var(--panel2); border: 1px dashed var(--border); font-size: 12px; }
  .opt-hist-list { display: flex; flex-direction: column; gap: 8px; }
  .opt-hist-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 10px 12px; border-radius: 10px; background: var(--panel2); border: 1px solid var(--border); }
  .opt-hist-main { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1 1 280px; }
  .opt-hist-meta { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; }
  .opt-hist-ops { display: flex; flex-direction: column; gap: 2px; font-size: 11px; color: var(--muted); font-family: var(--mono); overflow-wrap: anywhere; }
  .stale-jobs-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 8px 12px; margin-bottom: 10px; border-radius: 10px; background: var(--panel2); border: 1px solid var(--border); font-size: 12px; color: var(--muted); }
  .conflict-table { width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 12px; }
  .conflict-table th, .conflict-table td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); vertical-align: top; overflow-wrap: anywhere; }
  .conflict-table td:first-child { white-space: nowrap; }
  .conflict-table th { color: var(--muted); font-weight: 500; }
  .council-diff-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; margin-top: 10px; }
  .council-col { background: var(--panel2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  .council-excerpt { margin: 0; padding: 8px; border-radius: 8px; background: var(--panel); border: 1px solid var(--border); font-family: var(--mono); font-size: 11px; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 220px; overflow-y: auto; }
  .host-status-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; margin-bottom: 12px; }
  .host-card { background: var(--panel2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  .storage-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 8px; margin-bottom: 10px; }
  .storage-stat { background: var(--panel2); border: 1px solid var(--border); border-radius: 9px; padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; }
  .roi-preview-wrap { width: 100%; border-radius: 12px; overflow: hidden; border: 1px solid var(--border-strong); background: #06080d; margin: 10px 0; }
  .roi-preview-wrap svg { display: block; width: 100%; height: auto; }
  .cmd-overlay { position: fixed; inset: 0; z-index: 1200; background: rgba(4, 7, 13, 0.62); backdrop-filter: blur(4px); display: flex; align-items: flex-start; justify-content: center; padding: 12vh 14px 20px; }
  .cmd-overlay.tab-hidden { display: none; }
  .cmd-dialog { width: min(560px, 100%); background: var(--panel); border: 1px solid var(--border-strong); border-radius: 14px; box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55); overflow: hidden; display: flex; flex-direction: column; }
  .cmd-input-row { display: flex; align-items: center; gap: 8px; padding: 12px 14px; border-bottom: 1px solid var(--border); }
  .cmd-input-row input { flex: 1 1 auto; min-width: 0; border: none; background: transparent; color: var(--text); font-size: 14px; outline: none; }
  .cmd-list { max-height: 320px; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 2px; }
  .cmd-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; text-align: left; padding: 9px 10px; border-radius: 8px; border: 1px solid transparent; background: transparent; color: var(--text); font-size: 13px; cursor: pointer; }
  .cmd-item:hover, .cmd-item.is-active { background: var(--panel2); border-color: rgba(var(--accent-rgb), 0.35); }
  .cmd-foot { display: flex; align-items: center; justify-content: space-between; padding: 8px 14px; border-top: 1px solid var(--border); font-size: 11px; color: var(--muted); }
  .kbd-pill { font-family: var(--mono); font-size: 11px; padding: 1px 6px; border-radius: 5px; border: 1px solid var(--border-strong); color: var(--muted); background: var(--panel2); }
</style>
</head>
<body>
<!-- Offline inline SVG iconfont sprite (zero external requests, zero emoji) -->
<svg id="ao-icon-sprite" xmlns="http://www.w3.org/2000/svg" style="display:none;" aria-hidden="true">
  <symbol id="ico-home" viewBox="0 0 24 24"><rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="5" rx="2"/><rect x="13" y="10" width="8" height="11" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/></symbol>
  <symbol id="ico-models" viewBox="0 0 24 24"><circle cx="6" cy="6" r="3"/><circle cx="18" cy="6" r="3"/><circle cx="12" cy="18" r="3"/><path d="M8.5 7.5L11 15M15.5 7.5L13 15"/></symbol>
  <symbol id="ico-activity" viewBox="0 0 24 24"><path d="M3 12h4l3-7 4 14 3-7h4"/></symbol>
  <symbol id="ico-plugins" viewBox="0 0 24 24"><path d="M12 2l8 4.5v11L12 22l-8-4.5v-11L12 2z"/></symbol>
  <symbol id="ico-gear" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></symbol>
  <symbol id="ico-bolt" viewBox="0 0 24 24"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></symbol>
  <symbol id="ico-sliders" viewBox="0 0 24 24"><line x1="4" y1="6" x2="20" y2="6"/><circle cx="9" cy="6" r="2"/><line x1="4" y1="12" x2="20" y2="12"/><circle cx="15" cy="12" r="2"/><line x1="4" y1="18" x2="20" y2="18"/><circle cx="11" cy="18" r="2"/></symbol>
  <symbol id="ico-thumb-up" viewBox="0 0 24 24"><path d="M7 10v12"/><path d="M15 5.88L14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88z"/></symbol>
  <symbol id="ico-thumb-down" viewBox="0 0 24 24"><path d="M17 14V2"/><path d="M9 18.12L10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88z"/></symbol>
  <symbol id="ico-check" viewBox="0 0 24 24"><polyline points="20 6 9 17 4 12"/></symbol>
  <symbol id="ico-check-circle" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><polyline points="9 12 11 14 15 10"/></symbol>
  <symbol id="ico-alert" viewBox="0 0 24 24"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></symbol>
  <symbol id="ico-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></symbol>
  <symbol id="ico-moon" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></symbol>
  <symbol id="ico-refresh" viewBox="0 0 24 24"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></symbol>
  <symbol id="ico-x" viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></symbol>
  <symbol id="ico-up" viewBox="0 0 24 24"><polyline points="18 15 12 9 6 15"/></symbol>
  <symbol id="ico-down" viewBox="0 0 24 24"><polyline points="6 9 12 15 18 9"/></symbol>
  <symbol id="ico-menu" viewBox="0 0 24 24"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></symbol>
  <symbol id="ico-sidebar" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="9" y1="3" x2="9" y2="21"/></symbol>
  <symbol id="ico-lock" viewBox="0 0 24 24"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></symbol>
  <symbol id="ico-logout" viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></symbol>
  <symbol id="ico-star" viewBox="0 0 24 24"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></symbol>
</svg>
<div id="drawer-backdrop" class="drawer-backdrop" data-act="close-drawer"></div>
<div id="cmdPaletteOverlay" class="cmd-overlay tab-hidden" role="dialog" aria-modal="true" aria-label="Command Palette" data-act="close-cmd-palette">
  <div class="cmd-dialog" data-stop-close="1">
    <div class="cmd-input-row">
      <input id="cmdPaletteInput" type="search" autocomplete="off" data-i18n-placeholder="cmd.placeholder" placeholder="Type a command or jump to a view…" />
      <span class="kbd-pill">Esc</span>
    </div>
    <div id="cmdPaletteList" class="cmd-list" role="listbox"></div>
    <div class="cmd-foot">
      <span data-i18n="cmd.hint">↑↓ navigate · Enter run · Esc close</span>
      <span class="kbd-pill">Cmd/Ctrl+K</span>
    </div>
  </div>
</div>
<aside id="detail-drawer" class="drawer" role="dialog" aria-modal="false" aria-labelledby="drawer-title" aria-hidden="true">
  <div class="drawer-head">
    <h2 id="drawer-title" data-i18n="drawer.title">Details</h2>
    <button id="drawer-close" class="btn-sm icon-btn" type="button" data-i18n-title="drawer.close" aria-label="Close" data-act="close-drawer"><svg class="ao-ico" aria-hidden="true"><use href="#ico-x"/></svg></button>
  </div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>
<div id="ao-tooltip" class="ao-tooltip" role="tooltip" aria-hidden="true"></div>
<div id="ao-toast" class="toast" role="status" aria-live="polite"></div>

<div id="sidebarBackdrop" class="sidebar-backdrop" data-act="close-sidebar"></div>
<div id="appShell" class="app-shell">
  <aside id="appSidebar" class="app-sidebar" aria-label="Primary navigation">
    <div class="sidebar-head">
      <span class="brand-title"><span class="ao-mark" aria-hidden="true"><svg viewBox="0 0 92 52" width="42" height="24"><defs><radialGradient id="uiNavA" cx="32%" cy="22%" r="76%"><stop offset="0%" stop-color="#FFFFFF"/><stop offset="56%" stop-color="#F2EFE8"/><stop offset="100%" stop-color="#C8C2B4"/></radialGradient><radialGradient id="uiNavO" cx="32%" cy="24%" r="74%"><stop offset="0%" stop-color="#FFABB9"/><stop offset="36%" stop-color="#FF4769"/><stop offset="100%" stop-color="#9A0B26"/></radialGradient></defs><path class="paper-safe-a" d="M36 10 C39.6 10, 42 12.4, 42 16 L42 39.5 C42 42.8, 39.4 45.2, 35.8 45.2 C32.6 45.2, 30.2 43.2, 29.8 40.4 C26.8 43.8, 22.3 45.8, 17 45.8 C7.5 45.8, 0.5 38.6, 0.5 28.6 C0.5 18.6, 7.6 11.2, 17.4 11.2 C22.4 11.2, 26.8 13.2, 29.8 16.4 L29.8 15.8 C29.8 12.5, 32.4 10, 36 10 Z" fill="url(#uiNavA)"/><rect x="12.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/><rect x="21.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/><circle cx="13.5" cy="26" r="1.3" fill="#FFFFFF"/><circle cx="22.5" cy="26" r="1.3" fill="#FFFFFF"/><g class="mini-o"><path d="M68 11.5 C69.2 6.5, 72.8 3.6, 76.8 1.8 C74.6 6, 75.5 7.5, 78.6 7.2 C75.2 10.2, 72.2 12, 70.6 13.8 Z" fill="#FDE047"/><circle cx="69.5" cy="29.5" r="17.2" fill="url(#uiNavO)"/><ellipse cx="63" cy="19.6" rx="6.6" ry="3.5" transform="rotate(-26 63 19.6)" fill="#FFFFFF" opacity="0.52"/><rect x="62" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/><rect x="72" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/><circle class="ao-dot" cx="63.4" cy="26.8" r="1.35"/><circle class="ao-dot" cx="73.4" cy="26.8" r="1.35"/></g></svg></span><span class="brand-text" data-i18n="app.title">agent-offload</span></span>
      <button id="sidebarCollapseBtn" class="ghost icon-btn sidebar-collapse-btn" type="button" data-act="toggle-rail" data-i18n-title="nav.collapse" aria-label="Collapse sidebar"><svg class="ao-ico" aria-hidden="true"><use href="#ico-sidebar"/></svg></button>
      <button id="sidebarCloseBtn" class="ghost icon-btn sidebar-close-btn" type="button" data-act="close-sidebar" data-i18n-title="drawer.close" aria-label="Close menu"><svg class="ao-ico" aria-hidden="true"><use href="#ico-x"/></svg></button>
    </div>
    <div class="sidebar-brand-meta">
      <span class="badge ver-badge" data-i18n="app.badge">local-only</span>
    </div>

    <nav class="sidebar-nav" role="tablist" aria-label="Dashboard sections">
      <div class="nav-group">
        <div class="nav-group-label" data-i18n="nav.group.workspace">Workspace</div>
        <button id="tab-btn-overview" class="sidebar-item active" type="button" role="tab" aria-selected="true" data-act="set-tab" data-tab="overview" data-i18n-title="nav.overview"><svg class="ao-ico" aria-hidden="true"><use href="#ico-home"/></svg><span class="nav-label" data-i18n="nav.overview">Overview</span></button>
        <button id="tab-btn-activity" class="sidebar-item" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="activity" data-i18n-title="nav.activity"><svg class="ao-ico" aria-hidden="true"><use href="#ico-activity"/></svg><span class="nav-label" data-i18n="nav.activity">Activity</span><span id="activityLiveBadge" class="tab-count">0</span></button>
      </div>

      <div class="nav-group">
        <div class="nav-group-label" data-i18n="nav.group.routing">Models &amp; Routing</div>
        <button id="tab-btn-models" class="sidebar-item" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="models" data-i18n-title="nav.models"><svg class="ao-ico" aria-hidden="true"><use href="#ico-models"/></svg><span class="nav-label" data-i18n="nav.models">Models</span><span id="modelsAlertBadge" class="tab-count">0</span></button>
      </div>

      <div class="nav-group">
        <div class="nav-group-label" data-i18n="nav.group.extensions">Extensions</div>
        <button id="tab-btn-plugins" class="sidebar-item" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="plugins" data-i18n-title="nav.plugins"><svg class="ao-ico" aria-hidden="true"><use href="#ico-plugins"/></svg><span class="nav-label" data-i18n="nav.plugins">Plugins</span><span id="pluginsUpdateBadge" class="tab-count">0</span></button>
      </div>
    </nav>

    <div class="sidebar-footer">
      <div class="nav-group-label" data-i18n="nav.group.system">System</div>
      <button id="tab-btn-system" class="sidebar-item" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="system" data-i18n-title="settings.title"><svg class="ao-ico" aria-hidden="true"><use href="#ico-gear"/></svg><span class="nav-label" data-i18n="nav.system">System</span></button>
      <div class="sidebar-util-row">
        <label class="auto" title="Live 3s"><input type="checkbox" id="autoPoll" checked /><span class="live-dot" aria-hidden="true"></span><span data-i18n="header.auto">Live 3s</span></label>
      </div>
    </div>
  </aside>

  <div class="app-main">
    <header class="page-topbar">
      <div class="page-topbar-inner">
        <div class="page-topbar-left">
          <button id="mobileMenuBtn" class="icon-btn mobile-menu-btn" type="button" data-act="open-sidebar" data-i18n-title="nav.menu" aria-label="Menu"><svg class="ao-ico" aria-hidden="true"><use href="#ico-menu"/></svg></button>
          <h1 id="pageTitle" class="page-title" data-i18n="nav.overview">Overview</h1>
          <span class="badge" id="accessCtxBadge" style="display:none;"></span>
          <button id="remoteLogoutBtn" class="btn-sm icon-btn" type="button" data-act="remote-logout" style="display:none;"><svg class="ao-ico ao-ico-sm" aria-hidden="true"><use href="#ico-logout"/></svg><span data-i18n="ctx.logout">Sign Out</span></button>
          <span class="badge" id="updateBadge" style="display:none;border-color:var(--warn);color:var(--warn);"></span>
        </div>
        <div class="controls">
          <div id="winControls" class="seg-group">
            <button class="seg-btn" type="button" data-win="today" data-act="set-win" data-i18n="header.today">Today</button>
            <button class="seg-btn" type="button" data-win="7d" data-act="set-win" data-i18n="header.7d">7d</button>
            <button class="seg-btn active" type="button" data-win="all" data-act="set-win" data-i18n="header.all">All</button>
          </div>
          <button id="cmdPaletteBtn" type="button" class="icon-btn" data-act="open-cmd-palette" data-i18n-title="cmd.trigger" aria-label="Command Palette"><span class="kbd-pill">⌘K</span></button>
          <button type="button" class="icon-btn" data-act="refresh" data-i18n-title="header.refresh" aria-label="Refresh"><svg class="ao-ico" aria-hidden="true"><use href="#ico-refresh"/></svg><span class="hide-narrow" data-i18n="header.refresh">Refresh</span></button>
          <button id="theme-toggle" class="icon-btn" type="button" data-act="toggle-theme" data-i18n-title="header.theme" aria-label="Theme"><svg class="ao-ico" aria-hidden="true"><use href="#ico-moon"/></svg></button>
          <button id="lang-toggle" type="button" data-act="toggle-lang" data-i18n-title="header.lang">中文 / EN</button>
        </div>
      </div>
    </header>
    <div id="mobileWinBar" class="mobile-win-bar">
      <div class="seg-group">
        <button class="seg-btn" type="button" data-win="today" data-act="set-win" data-i18n="header.today">Today</button>
        <button class="seg-btn" type="button" data-win="7d" data-act="set-win" data-i18n="header.7d">7d</button>
        <button class="seg-btn active" type="button" data-win="all" data-act="set-win" data-i18n="header.all">All</button>
      </div>
    </div>

<main>
  <!-- TAB 1: OVERVIEW (3 clean blocks: Verdict Hero + 4 KPIs + Recent Activity) -->
  <div id="tab-overview" class="view-panel">
    <div id="verdictHero" class="verdict-hero st-healthy"></div>
    <div id="autoOptBanner" class="tab-hidden"></div>
    <div id="duoPulseRibbon" class="duo-ribbon tab-hidden"></div>
    <div id="onboardingSlot" class="tab-hidden"></div>
    <div id="overviewAlertSlot" class="tab-hidden"></div>
    <section class="strip" id="kpiStrip"></section>

    <section class="card" id="recentCard">
      <div class="card-head">
        <h2 data-i18n="overview.recentTitle">Recent Activity</h2>
        <div class="controls">
          <button id="shareRoiBtn" type="button" class="btn-sm" data-act="open-roi-card" data-i18n="roi.btn">Share ROI Card</button>
          <button id="recentViewAllBtn" type="button" class="link-btn" data-act="goto-activity" data-i18n="overview.viewAll">View all</button>
        </div>
      </div>
      <div id="recentBody" class="table-scroll"></div>
    </section>
  </div>

  <!-- TAB 2: MODELS (Simple 3 Intent Cards by default; Expert Mode toggle expands full workbench) -->
  <div id="tab-models" class="view-panel tab-hidden">
    <section class="card">
      <div class="card-head">
        <div>
          <h2 data-i18n="models.title">Models &amp; Routing Control</h2>
          <div class="muted" style="font-size:12px;margin-top:2px;" data-i18n="models.simpleSub">3 everyday intents at a glance. Toggle Expert Mode for manual pool order, full scorecard &amp; gateways.</div>
        </div>
        <div class="controls">
          <button id="smartOptimizeBtn" class="primary icon-btn" type="button" data-act="smart-optimize"><svg class="ao-ico" aria-hidden="true"><use href="#ico-bolt"/></svg><span data-i18n="verdict.optimizeBtn">Smart Optimize</span></button>
          <span class="expert-toggle-wrap">
            <button id="expertModeToggle" class="switch-btn" type="button" role="switch" aria-checked="false" data-act="toggle-expert-mode" aria-label="Expert Mode"><span class="switch-track"><span class="switch-knob"></span></span><span data-i18n="models.expertMode">Expert Mode</span></button>
          </span>
        </div>
      </div>
      <div id="simpleModelsView" class="intent-grid"></div>
    </section>

    <section class="card" id="fingerprintCard">
      <div class="card-head">
        <div>
          <h3 id="fpCardTitle">Model Fingerprint &amp; Degradation</h3>
          <div class="muted" id="fpCardSub" style="font-size:12px;margin-top:2px;">Keyless active oracle (JSD self-baseline + side-channel + randomized IQ canary). Toggleable hot-plug diagnostic plugin.</div>
        </div>
        <div class="controls" id="fpHeaderControls"></div>
      </div>
      <div id="fingerprintBody"></div>
    </section>

    <section class="card" id="optHistoryCard">
      <div class="card-head">
        <h3 data-i18n="opt.historyTitle">Optimization History &amp; Rollback</h3>
      </div>
      <div id="optTombstonesBar" class="tombstone-strip tab-hidden"></div>
      <div id="optHistoryBody"></div>
    </section>

    <section class="card" id="playgroundCard">
      <div class="card-head">
        <h3 data-i18n="pg.title">Read-Only Playground &amp; A/B Compare</h3>
      </div>
      <div class="muted" style="font-size:12px;margin-bottom:10px;" data-i18n="pg.desc">Compare 1–2 bound cheap workers side-by-side in an isolated read-only tool-less fast probe (max 20s, budget-checked).</div>
      <div id="playgroundBody"></div>
    </section>

    <div id="expertModelsView" class="tab-hidden">
      <section class="card">
        <div class="card-head">
          <h3 data-i18n="models.poolsTitle">Role Pools (Primary → Backup)</h3>
          <div class="controls">
            <span class="muted" style="font-size:12px;" data-i18n="models.demotionLabel">Quality Demotion</span>
            <div id="demotionSeg" class="seg-group">
              <button class="seg-btn" type="button" data-act="set-demotion" data-mode="off" data-i18n="models.demotionOff">Deterministic</button>
              <button class="seg-btn" type="button" data-act="set-demotion" data-mode="warn" data-i18n="models.demotionWarn">Warn Only</button>
              <button class="seg-btn" type="button" data-act="set-demotion" data-mode="auto_same_tier" data-i18n="models.demotionAuto">Auto Same-Tier</button>
            </div>
            <button id="scanModelsBtn" type="button" data-act="scan-models" data-i18n="models.scanBtn">Scan Installed Models</button>
          </div>
        </div>
        <div class="muted" style="font-size:12px;margin-bottom:10px;" data-i18n="models.poolsHint">Set primary, reorder fallback priority, add discovered cheap models, or run a 2s smoke check.</div>
        <div id="routingPinsBar" class="pin-bar tab-hidden"></div>
        <div id="rolePoolsEditor" class="pool-grid"></div>
      </section>

      <section class="card">
        <div class="card-head">
          <div class="controls">
            <h2 data-i18n="models.scorecardTitle">4-Channel SLO Health</h2>
            <div id="scoreFilterChips" class="chip-bar">
              <button class="chip-btn active" type="button" data-act="set-score-filter" data-sfilter="all" data-i18n="models.scoreFilterAll">All</button>
              <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="active" data-i18n="models.scoreFilterActive">Active in Pool</button>
              <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="timeout_starved" data-i18n="models.scoreFilterTimeout">Timeout-Starved</button>
              <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="issues" data-i18n="models.scoreFilterTransport">Transport / Defect</button>
              <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="blocked" data-i18n="models.scoreFilterBlocked">Blocked</button>
              <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="healthy" data-i18n="models.scoreFilterHealthy">Healthy</button>
            </div>
          </div>
          <div class="controls" style="flex-wrap:nowrap;">
            <span class="search-wrap" style="max-width:200px;">
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
              <input id="scorecard-search" type="search" data-i18n-placeholder="models.scoreSearchPlaceholder" placeholder="Filter target or scene…" />
            </span>
            <button id="resetAllScoresBtn" class="danger btn-sm nowrap" type="button" data-act="reset-all-scores" data-i18n="slo.resetAllBtn">Reset All Windows</button>
          </div>
        </div>
        <div id="scorecardBody" class="table-scroll"></div>
        <div id="scorecardPager" class="pager tab-hidden"></div>
      </section>

      <section class="card" id="breakdownCard">
        <div class="card-head">
          <div class="controls">
            <h2 data-i18n="breakdown.title">Performance Breakdown</h2>
            <div class="seg-group" role="tablist">
              <button id="bd-model-btn" class="seg-btn active" type="button" data-act="set-breakdown" data-mode="model" data-i18n="breakdown.byModel">By Model</button>
              <button id="bd-repo-btn" class="seg-btn" type="button" data-act="set-breakdown" data-mode="repo" data-i18n="breakdown.byRepo">By Repo</button>
            </div>
          </div>
          <div class="controls">
            <span class="search-wrap">
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
              <input id="breakdown-search" type="search" data-i18n-placeholder="breakdown.searchPlaceholder" placeholder="Filter model or repo…" />
            </span>
            <span class="muted mono num" id="breakdownCount"></span>
          </div>
        </div>
        <div id="breakdownBody" class="table-scroll"></div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 data-i18n="models.routeGroupsTitle">Route Groups (Model Gateways)</h2>
          <span class="muted mono num" id="routeGroupsCount"></span>
        </div>
        <div id="routeGroupsBody"></div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 data-i18n="peers.title">Remote CLI Peers (Bidirectional)</h2>
          <span class="muted mono num" id="peersCount"></span>
        </div>
        <div id="peersBody"></div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2><span data-i18n="backends.title">Backends &amp; Model Pools</span><button type="button" class="tip-btn" data-tip-key="tip.pools" aria-label="Model pools help">?</button></h2>
          <div id="backendsFilterChips" class="chip-bar">
            <button class="chip-btn active" type="button" data-act="set-backends-filter" data-bfilter="all" data-i18n="backends.filterAll">All</button>
            <button class="chip-btn" type="button" data-act="set-backends-filter" data-bfilter="ready" data-i18n="status.ready">ready</button>
            <button class="chip-btn" type="button" data-act="set-backends-filter" data-bfilter="unbound" data-i18n="status.unbound">unbound</button>
            <button class="chip-btn" type="button" data-act="set-backends-filter" data-bfilter="missing" data-i18n="status.missing">missing</button>
          </div>
        </div>
        <div id="backendsBody"></div>
      </section>
    </div>
  </div>

  <!-- TAB 3: ACTIVITY (EVENTS / CHAINS / ASYNC JOBS / BY SCENE) -->
  <section id="tab-activity" class="card view-panel tab-hidden">
    <div class="card-head">
      <div class="controls">
        <h2 data-i18n="audit.title">Activity &amp; Traces</h2>
        <div class="seg-group" role="tablist">
          <button id="view-events" class="seg-btn active" type="button" data-act="set-timeline" data-mode="events" data-i18n="audit.viewEvents">Events</button>
          <button id="view-chains" class="seg-btn" type="button" data-act="set-timeline" data-mode="chains"><span data-i18n="audit.viewChains">Task Chains</span></button>
          <button id="view-jobs" class="seg-btn" type="button" data-act="set-timeline" data-mode="jobs"><span data-i18n="audit.viewJobs">Async Jobs</span> <span id="jobCount" class="mono muted"></span></button>
          <button id="view-scenes" class="seg-btn" type="button" data-act="set-timeline" data-mode="scenes"><span data-i18n="audit.viewScenes">By Scene</span> <span id="funnelCount" class="mono muted"></span></button>
          <button id="view-councils" class="seg-btn" type="button" data-act="set-timeline" data-mode="councils"><span data-i18n="audit.viewCouncils">Councils</span> <span id="councilCount" class="mono muted"></span></button>
          <button id="view-sessions" class="seg-btn" type="button" data-act="set-timeline" data-mode="sessions"><span data-i18n="audit.viewSessions">Worker Sessions</span> <span id="sessionCount" class="mono muted"></span></button>
        </div>
        <button type="button" class="tip-btn" data-tip-key="tip.sh.sessionsView" aria-label="Worker sessions transparency info">?</button>
      </div>
    </div>

    <div id="eventsFilterBar" class="filters">
      <span class="search-wrap">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
        <input id="filter-search" type="search" data-i18n-placeholder="filters.searchPlaceholder" placeholder="Search events…" />
      </span>
      <!-- Accessible synced native selects (hidden visually) + custom popover menu triggers -->
      <select id="fRepo" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allRepos">All repos</option></select>
      <select id="fScene" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allScenes">All scenes</option></select>
      <select id="fBackend" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allBackends">All backends</option></select>
      <select id="fOutcome" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allOutcomes">All outcomes</option></select>
      <select id="trace-picker" class="sr-only" tabindex="-1" data-i18n-title="audit.tracePicker"></select>
      <div id="customFilterMenus" class="controls"></div>
      <button type="button" class="ghost" data-act="reset-filters" data-i18n="filters.reset">Reset</button>
    </div>

    <div id="jobsFilterBar" class="filters tab-hidden">
      <span class="search-wrap">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
        <input id="jobs-search" type="search" data-i18n-placeholder="jobs.searchPlaceholder" placeholder="Search jobs…" />
      </span>
      <div class="chip-bar">
        <button class="chip-btn active" type="button" data-act="set-job-filter" data-jfilter="all" data-i18n="jobs.filterAll">All</button>
        <button class="chip-btn" type="button" data-act="set-job-filter" data-jfilter="active" data-i18n="jobs.filterActive">Active &amp; Needs Input</button>
        <button class="chip-btn" type="button" data-act="set-job-filter" data-jfilter="completed" data-i18n="jobs.filterCompleted">Completed</button>
        <button class="chip-btn" type="button" data-act="set-job-filter" data-jfilter="failed" data-i18n="jobs.filterFailed">Failed &amp; Stopped</button>
      </div>
    </div>

    <div id="staleJobsBar" class="stale-jobs-bar tab-hidden"></div>
    <div id="jobsPauseList" class="pause-list tab-hidden"></div>
    <div id="eventsBody" class="table-scroll tall"></div>
    <div id="jobsBody" class="table-scroll tall tab-hidden"></div>
    <div id="councilsBody" class="table-scroll tall tab-hidden"></div>
    <div id="sessionsFilterBar" class="filters tab-hidden">
      <div class="chip-bar">
        <button class="chip-btn active" type="button" data-act="set-session-filter" data-sfilter="all" data-i18n="sh.filterAll">All</button>
        <button class="chip-btn" type="button" data-act="set-session-filter" data-sfilter="active" data-i18n="sh.filterActive">Active in CLI</button>
        <button class="chip-btn" type="button" data-act="set-session-filter" data-sfilter="cooling" data-i18n="sh.filterCooling">Cooling</button>
        <button class="chip-btn" type="button" data-act="set-session-filter" data-sfilter="backed_up" data-i18n="sh.filterBackedUp">Backed Up</button>
        <button class="chip-btn" type="button" data-act="set-session-filter" data-sfilter="pinned" data-i18n="sh.filterPinned">Pinned</button>
        <button class="chip-btn" type="button" data-act="set-session-filter" data-sfilter="unmanaged"><span data-i18n="sh.filterUnmanaged">Unmanaged History</span> <span id="unmanagedCount" class="mono muted"></span></button>
      </div>
      <button type="button" class="tip-btn" data-tip-key="tip.sh.unmanaged" aria-label="Unmanaged history help">?</button>
    </div>
    <div id="sessionsBody" class="table-scroll tall tab-hidden"></div>
    <div id="funnelCard" class="tab-hidden">
      <div class="filters">
        <span class="search-wrap">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
          <input id="funnel-search" type="search" data-i18n-placeholder="funnel.searchPlaceholder" placeholder="Filter scene…" />
        </span>
      </div>
      <div id="funnelBody" class="table-scroll"></div>
    </div>
    <div id="activityPager" class="pager tab-hidden"></div>
  </section>

  <!-- TAB 3: PLUGINS CENTER & SCENES -->
  <section id="tab-plugins" class="card view-panel tab-hidden">
    <div class="card-head">
      <div class="controls">
        <h2 data-i18n="plugins.title">Plugins Center (Local-Only)</h2>
        <div class="seg-group" role="tablist">
          <button id="sub-plugins-btn" class="seg-btn active" type="button" data-act="set-plugins-sub" data-sub="plugins" data-i18n="plugins.subPlugins">Plugins</button>
          <button id="sub-scenes-btn" class="seg-btn" type="button" data-act="set-plugins-sub" data-sub="scenes"><span data-i18n="plugins.subScenes">Scenes</span> <span id="scenesSubCount" class="mono muted"></span></button>
        </div>
      </div>
      <div id="pluginsHeadControls" class="controls">
        <span class="with-tip muted" style="font-size:12px;">
          <span data-i18n="plugins.preset">Built-in Preset</span>
          <button type="button" class="tip-btn" data-tip-key="tip.preset" aria-label="Preset help">?</button>
        </span>
        <select id="pluginPreset" class="sr-only" tabindex="-1">
          <option value="essentials" data-i18n="plugins.preset.essentials">Essentials</option>
          <option value="minimal" data-i18n="plugins.preset.minimal">Minimal</option>
          <option value="all" data-i18n="plugins.preset.all">All</option>
        </select>
        <div id="presetSeg" class="seg-group">
          <button class="seg-btn" type="button" data-act="pick-preset" data-preset="essentials" data-i18n="plugins.preset.essentials">Essentials</button>
          <button class="seg-btn" type="button" data-act="pick-preset" data-preset="minimal" data-i18n="plugins.preset.minimal">Minimal</button>
          <button class="seg-btn" type="button" data-act="pick-preset" data-preset="all" data-i18n="plugins.preset.all">All</button>
        </div>
        <button id="checkPluginUpdatesBtn" type="button" data-act="check-plugin-updates" data-i18n="plugins.checkNow">Check updates</button>
        <button id="updateAllPluginsBtn" type="button" class="btn-primary tab-hidden" data-act="update-all-plugins"></button>
        <button type="button" data-act="open-cli-guide" data-i18n="plugins.cliGuide">Install via CLI</button>
        <a class="ext-link" href="https://agentoffload.dev/plugins/" target="_blank" rel="noopener noreferrer" data-i18n="plugins.browse">Browse Marketplace ↗</a>
      </div>
    </div>
    <div id="pluginsWrap">
    <div id="presetConfirmBar" class="preset-confirm tab-hidden"></div>
    <div id="pluginsAuthNotice" class="plugin-banner tab-hidden"></div>
    <div class="filters">
      <span class="search-wrap">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
        <input id="plugins-search" type="search" data-i18n-placeholder="plugins.searchPlaceholder" placeholder="Search plugins…" />
      </span>
      <div id="pluginKindChips" class="chip-bar" role="group" aria-label="Plugin categories"></div>
      <div id="pluginBillingChips" class="chip-bar" role="group" aria-label="Plugin billing"></div>
      <div id="pluginTrustChips" class="chip-bar" role="group" aria-label="Plugin trust tier"></div>
    </div>
    <div id="pluginsBanner" class="plugin-banner"></div>
    <div id="pluginsError" class="plugin-err" style="display:none;"></div>
    <div id="pluginsBody"></div>
    <div id="pluginsPager" class="pager tab-hidden"></div>
    </div>
    <div id="scenesWrap" class="tab-hidden">
      <div class="filters">
        <span class="search-wrap">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
          <input id="scenes-search" type="search" data-i18n-placeholder="scenes.searchPlaceholder" placeholder="Filter scenes…" />
        </span>
        <div id="scenesFilterChips" class="chip-bar">
          <button class="chip-btn active" type="button" data-act="set-scenes-filter" data-scfilter="all" data-i18n="scenes.filterAll">All</button>
          <button class="chip-btn" type="button" data-act="set-scenes-filter" data-scfilter="worker">worker</button>
          <button class="chip-btn" type="button" data-act="set-scenes-filter" data-scfilter="review_pool">review_pool</button>
          <button class="chip-btn" type="button" data-act="set-scenes-filter" data-scfilter="fast">fast</button>
          <span class="chip-sep" aria-hidden="true"></span>
          <button class="chip-btn" type="button" data-act="set-scenes-filter" data-scfilter="write" data-i18n="scenes.filterWrite">Write access</button>
        </div>
      </div>
      <div id="scenesBody" class="table-scroll"></div>
    </div>
  </section>

  <!-- SETTINGS SHEET (opened via Header Gear #tab-btn-system or ?tab=system) -->
  <div id="tab-system" class="view-panel tab-hidden">
    <section class="card">
      <div class="card-head">
        <h2><span data-i18n="settings.title">Settings &amp; Host Setup</span><button type="button" class="tip-btn" data-tip-key="tip.guardrails" aria-label="Safety help">?</button></h2>
      </div>
      <div class="mobile-settings-bar">
        <div class="seg-group">
          <button class="seg-btn" type="button" data-win="today" data-act="set-win" data-i18n="header.today">Today</button>
          <button class="seg-btn" type="button" data-win="7d" data-act="set-win" data-i18n="header.7d">7d</button>
          <button class="seg-btn active" type="button" data-win="all" data-act="set-win" data-i18n="header.all">All</button>
        </div>
        <button type="button" class="icon-btn" data-act="toggle-theme" data-i18n-title="header.theme"><svg class="ao-ico" aria-hidden="true"><use href="#ico-moon"/></svg><span data-i18n="header.theme">Theme</span></button>
        <button type="button" data-act="toggle-lang" data-i18n-title="header.lang">中文 / EN</button>
      </div>
      <div id="uiServiceBody"></div>
      <div id="remoteAccessBody"></div>
      <div id="doctorBody"></div>
      <div id="hostStatusBody"></div>
      <div id="sessionHygieneBody"></div>
      <div id="storageHygieneBody"></div>
      <div id="backendsConfigBody"></div>
      <div id="guardPolicyBody"></div>
      <div id="guardrailsConfigBody"></div>
      <div id="updatePolicyBody"></div>
      <div id="optPolicyBody"></div>
      <h3 data-i18n="guard.sectionGuardrails">Safety State &amp; Resets</h3>
      <div class="controls" style="margin-bottom:10px;">
        <button class="danger" type="button" data-act="reset-guardrail" data-target="breaker" data-i18n="guard.resetBreaker">Reset Breaker</button>
        <button class="danger" type="button" data-act="reset-guardrail" data-target="rounds" data-i18n="guard.resetRounds">Reset Rounds</button>
        <button class="danger" type="button" data-act="reset-guardrail" data-target="budget" data-i18n="guard.resetBudget">Reset Today Budget</button>
      </div>
      <div id="guardrailsBody"></div>
      <h3 data-i18n="guard.snippets">Host MCP &amp; Hook Snippets</h3>
      <div id="snippetsBody"></div>
    </section>
  </div>

  <footer class="hints">
    <span data-i18n="hint.cmdk">Press Cmd/Ctrl+K for commands</span>
    <span data-i18n="hint.slash">Press / to search</span>
    <span data-i18n="hint.esc">Press Esc to close</span>
  </footer>
</main>
  </div>
</div>

<nav id="mobileBottomNav" class="mobile-nav" role="tablist" aria-label="Mobile navigation">
  <button class="mobile-nav-btn active" type="button" role="tab" aria-selected="true" data-act="set-tab" data-tab="overview">
    <svg class="ao-ico ao-ico-lg" aria-hidden="true"><use href="#ico-home"/></svg>
    <span data-i18n="nav.short.overview">Home</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="activity">
    <svg class="ao-ico ao-ico-lg" aria-hidden="true"><use href="#ico-activity"/></svg>
    <span data-i18n="nav.short.activity">Logs</span>
    <span id="mobileActivityLiveBadge" class="tab-count">0</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="models">
    <svg class="ao-ico ao-ico-lg" aria-hidden="true"><use href="#ico-models"/></svg>
    <span data-i18n="nav.short.models">Models</span>
    <span id="mobileModelsAlertBadge" class="tab-count">0</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="plugins">
    <svg class="ao-ico ao-ico-lg" aria-hidden="true"><use href="#ico-plugins"/></svg>
    <span data-i18n="nav.short.plugins">Plugins</span>
  </button>
</nav>
<script type="application/json" id="ao-i18n">__I18N_JSON__</script>
<script nonce="__CSP_NONCE__">
const I18N = JSON.parse(document.getElementById('ao-i18n').textContent);
const CSRF_TOKEN = __CSRF_JSON__;
if (window.history && window.location && window.location.search.indexOf('token=') !== -1) {
  try {
    const _cleanUrl = new URL(window.location.href);
    _cleanUrl.searchParams.delete('token');
    window.history.replaceState(null, '', _cleanUrl.pathname + (_cleanUrl.search || '') + (_cleanUrl.hash || ''));
  } catch (e) {}
}

const PAGE_SIZE = 15;
const state = { repo: '', scene: '', backend: '', outcome: '', q: '', jobsQ: '', jobFilter: 'all', pluginsQ: '', pluginsKind: '' };
const pages = { events: 1, chains: 1, jobs: 1, plugins: 1, scores: 1 };
let curWin = 'all';
let curTab = 'overview';
let timelineMode = 'events';
let activeSnipKey = 'antigravity';
let selectedTraceName = '';
let openMenuId = '';
let snap = null;
let refreshSeq = 0;
let filteredEvents = [];
let filteredChains = [];
let filteredJobs = [];
let drawerState = null;
let lastFocusedEl = null;
let armedResetTarget = '';
let armedResetTimer = null;
let armedScoreResetKey = '';
let armedScoreResetTimer = null;
let pendingPreset = '';
let toastTimer = null;
let lang = 'en';
let theme = 'dark';
const _sigs = {};
const sortState = {};
const tableFilter = { scoresQ: '', breakdownQ: '', funnelQ: '', scenesQ: '', scenesF: 'all', backendsF: 'all' };

function readLs(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
function t(key, vars) {
  const d = I18N[lang] || I18N.en || {};
  const en = I18N.en || {};
  let s = d[key] != null ? d[key] : (en[key] != null ? en[key] : key);
  if (vars && typeof vars === 'object') {
    Object.keys(vars).forEach(function (vk) {
      const val = vars[vk] != null ? String(vars[vk]) : '';
      s = s.replace(new RegExp('\\{' + vk + '\\}', 'g'), function () { return val; });
    });
  }
  return s;
}
function statusLabel(s) {
  const d = I18N[lang] || I18N.en || {};
  const k = 'status.' + String(s || '');
  return d[k] != null ? d[k] : String(s || '-');
}
function billingLabel(b) {
  const k = 'billing.' + String(b || 'unknown').toLowerCase();
  const d = I18N[lang] || I18N.en || {};
  return d[k] != null ? d[k] : String(b || '-');
}
function guardReasonLabel(r) {
  const k = 'guardReason.' + String(r || '');
  const d = I18N[lang] || I18N.en || {};
  return d[k] != null ? d[k] : String(r || '-');
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
  });
}
function renderInlineCodeHtml(str) {
  const parts = String(str || '').split(/`([^`]+)`/g);
  let out = '';
  for (let i = 0; i < parts.length; i++) {
    out += (i % 2 === 1) ? ('<code class="inline-code">' + esc(parts[i]) + '</code>') : esc(parts[i]);
  }
  return out;
}
function clampPct(n) { n = Number(n); if (!isFinite(n)) return 0; return Math.min(100, Math.max(0, n)); }
function fmtTok(n) {
  n = Number(n || 0);
  if (!isFinite(n)) n = 0;
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return String(n);
}
function fmtMs(ms) { ms = Number(ms || 0); if (!isFinite(ms) || ms <= 0) return '-'; return ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : Math.round(ms) + 'ms'; }
function fmtUsd(v) { return '$' + Number(v || 0).toFixed(4); }
function trunc(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, n) + '…' : s; }
function fmtLocalTs(e) {
  const dt = new Date(e.ts_iso || (e.ts ? e.ts * 1000 : 0));
  if (!isFinite(dt.getTime())) return '-';
  const p2 = function (n) { return String(n).padStart(2, '0'); };
  return p2(dt.getMonth() + 1) + '-' + p2(dt.getDate()) + ' ' + p2(dt.getHours()) + ':' + p2(dt.getMinutes()) + ':' + p2(dt.getSeconds());
}
function _userInteracting() {
  if (openMenuId) return true;
  if (armedScoreResetKey || armedResetTarget || (typeof armedStopUi !== 'undefined' && armedStopUi)) return true;
  const tip = document.getElementById('ao-tooltip');
  if (tip && tip.classList.contains('show')) return true;
  const ae = document.activeElement;
  if (ae && ae !== document.body) {
    const tag = String(ae.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'select' || tag === 'textarea') return true;
    if (ae.classList && ae.classList.contains('tip-btn')) return true;
  }
  try {
    const sel = window.getSelection ? String(window.getSelection() || '').trim() : '';
    if (sel.length > 0) return true;
  } catch (e) {}
  return false;
}
function _clearSigs() {
  Object.keys(_sigs).forEach(function (k) { delete _sigs[k]; });
}
function _changed(key, val) {
  let s = '';
  try { s = JSON.stringify(val); } catch (e) { s = String(Date.now()); }
  if (_sigs[key] === s) return false;
  _sigs[key] = s;
  return true;
}

let _tipAnchor = null;
function showTooltip(anchor, tipKey) {
  const tip = document.getElementById('ao-tooltip');
  if (!tip || !anchor || !tipKey) return;
  if (_tipAnchor && _tipAnchor !== anchor) _tipAnchor.removeAttribute('aria-describedby');
  _tipAnchor = anchor;
  anchor.setAttribute('aria-describedby', 'ao-tooltip');
  tip.textContent = t(tipKey);
  tip.classList.add('show');
  tip.setAttribute('aria-hidden', 'false');
  const ar = anchor.getBoundingClientRect();
  const tr = tip.getBoundingClientRect();
  let top = ar.bottom + 8;
  if (top + tr.height > window.innerHeight - 10) top = Math.max(8, ar.top - tr.height - 8);
  let left = ar.left + ar.width / 2 - tr.width / 2;
  left = Math.max(10, Math.min(window.innerWidth - tr.width - 10, left));
  tip.style.top = Math.round(top) + 'px';
  tip.style.left = Math.round(left) + 'px';
}
function hideTooltip() {
  if (_tipAnchor) {
    _tipAnchor.removeAttribute('aria-describedby');
    _tipAnchor = null;
  }
  const tip = document.getElementById('ao-tooltip');
  if (!tip) return;
  tip.classList.remove('show');
  tip.setAttribute('aria-hidden', 'true');
}
function closeAllMenus(restoreFocus) {
  if (!openMenuId) return;
  openMenuId = '';
  document.querySelectorAll('.ao-select.open').forEach(function (el) {
    const trig = el.querySelector('.ao-select-trigger');
    const hadFocus = el.contains(document.activeElement);
    el.classList.remove('open');
    if (trig) {
      trig.setAttribute('aria-expanded', 'false');
      if (restoreFocus && hadFocus && trig.focus) trig.focus();
    }
  });
}

function icoEl(name, extraCls) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'ao-ico' + (extraCls ? (' ' + extraCls) : ''));
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', '#ico-' + name);
  svg.appendChild(use);
  return svg;
}
function icoHtml(name, extraCls) {
  return '<svg class="ao-ico' + (extraCls ? (' ' + esc(extraCls)) : '') + '" aria-hidden="true"><use href="#ico-' + esc(name) + '"/></svg>';
}

function applyTheme(th) {
  theme = th === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  lsSet('ao_theme', theme);
  const mc = document.getElementById('ao-theme-color');
  if (mc) mc.setAttribute('content', theme === 'light' ? '#f5f4ef' : '#06080d');
  const icoName = theme === 'dark' ? 'moon' : 'sun';
  const btn = document.getElementById('theme-toggle');
  if (btn) {
    btn.textContent = '';
    btn.appendChild(icoEl(icoName));
  }
}
function toggleTheme() { applyTheme(theme === 'dark' ? 'light' : 'dark'); }
function applyI18n() {
  document.documentElement.setAttribute('lang', lang === 'zh' ? 'zh-CN' : 'en');
  document.title = t('app.pageTitle');
  document.querySelectorAll('[data-i18n]').forEach(function (el) { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) { el.placeholder = t(el.dataset.i18nPlaceholder); });
  document.querySelectorAll('[data-i18n-title]').forEach(function (el) { el.title = t(el.dataset.i18nTitle); });
  const lb = document.getElementById('lang-toggle');
  if (lb) lb.title = t('header.lang');
  updatePageTitle();
  clearArmedReset();
  _clearSigs();
  if (snap) renderAll(true);
  if (drawerState) renderDrawer();
}
function toggleLang() { lang = lang === 'zh' ? 'en' : 'zh'; lsSet('ao_lang', lang); applyI18n(); }

function setSidebarOpen(open) {
  const sh = document.getElementById('appShell');
  const bd = document.getElementById('sidebarBackdrop');
  if (sh) sh.classList.toggle('sidebar-open', !!open);
  if (bd) bd.classList.toggle('open', !!open);
}
function setSidebarRail(on, skipSave) {
  const sh = document.getElementById('appShell');
  if (sh) sh.classList.toggle('rail', !!on);
  if (!skipSave) lsSet('ao_rail', on ? '1' : '0');
}
function updatePageTitle() {
  const pt = document.getElementById('pageTitle');
  if (!pt) return;
  const map = { overview: 'nav.overview', models: 'nav.models', activity: 'nav.activity', plugins: 'nav.plugins', system: 'settings.title' };
  pt.textContent = t(map[curTab] || 'nav.overview');
}

function setMainTab(tab, skipSync) {
  closeAllMenus();
  hideTooltip();
  setSidebarOpen(false);
  curTab = (tab === 'models' || tab === 'activity' || tab === 'plugins' || tab === 'system') ? tab : 'overview';
  ['overview', 'models', 'activity', 'plugins', 'system'].forEach(function (name) {
    const panel = document.getElementById('tab-' + name);
    const btn = document.getElementById('tab-btn-' + name);
    const active = curTab === name;
    if (panel) panel.classList.toggle('tab-hidden', !active);
    if (btn) {
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    }
  });
  document.querySelectorAll('#mobileBottomNav button[data-tab]').forEach(function (b) {
    const active = b.dataset.tab === curTab;
    b.classList.toggle('active', active);
    b.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  updatePageTitle();
  const hideWin = curTab === 'plugins' || curTab === 'system' || curTab === 'models';
  const wc = document.getElementById('winControls');
  if (wc) wc.classList.toggle('tab-hidden', hideWin);
  const mwb = document.getElementById('mobileWinBar');
  if (mwb) mwb.classList.toggle('tab-hidden', hideWin);
  if (!skipSync) syncUrl();
}

function _sortRows(rows, tableId, getters, defaultKey, defaultDir) {
  const st = sortState[tableId] || (defaultKey ? { key: defaultKey, dir: defaultDir || 'desc' } : null);
  if (!st || !st.key || !getters || !getters[st.key]) return rows.slice();
  const getter = getters[st.key];
  const mul = st.dir === 'asc' ? 1 : -1;
  return rows.slice().sort(function (a, b) {
    const va = getter(a);
    const vb = getter(b);
    if (va === vb) return 0;
    if (va == null || va === '') return 1;
    if (vb == null || vb === '') return -1;
    if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * mul;
    return String(va).localeCompare(String(vb), undefined, { numeric: true, sensitivity: 'base' }) * mul;
  });
}
function sortThHtml(tableId, colKey, label, defaultKey, defaultDir) {
  const st = sortState[tableId] || (defaultKey ? { key: defaultKey, dir: defaultDir || 'desc' } : null);
  const active = !!(st && st.key === colKey);
  const dir = active ? st.dir : '';
  const aria = active ? (dir === 'asc' ? 'ascending' : 'descending') : 'none';
  const ico = active ? (dir === 'asc' ? 'up' : 'down') : 'down';
  return '<th class="sortable" aria-sort="' + aria + '"><button type="button" class="th-sort-btn' + (active ? ' is-sorted' : '') + '" data-act="sort-table" data-table="' + esc(tableId) + '" data-col="' + esc(colKey) + '"><span>' + esc(label) + '</span>' + icoHtml(ico, 'sort-ico') + '</button></th>';
}
function _sortThEl(tableId, colKey, label, defaultKey, defaultDir) {
  const st = sortState[tableId] || (defaultKey ? { key: defaultKey, dir: defaultDir || 'desc' } : null);
  const active = !!(st && st.key === colKey);
  const dir = active ? st.dir : '';
  const th = _el('th', 'sortable');
  th.setAttribute('aria-sort', active ? (dir === 'asc' ? 'ascending' : 'descending') : 'none');
  const btn = _el('button', 'th-sort-btn' + (active ? ' is-sorted' : ''));
  btn.type = 'button';
  btn.dataset.act = 'sort-table';
  btn.dataset.table = tableId;
  btn.dataset.col = colKey;
  btn.appendChild(_el('span', '', label));
  btn.appendChild(icoEl(active ? (dir === 'asc' ? 'up' : 'down') : 'down', 'sort-ico'));
  th.appendChild(btn);
  return th;
}
function toggleTableSort(tableId, colKey) {
  const cur = sortState[tableId];
  const nextDir = (cur && cur.key === colKey && cur.dir === 'desc') ? 'asc' : 'desc';
  sortState[tableId] = { key: colKey, dir: nextDir };
  if (tableId === 'events') { pages.events = 1; renderEvents(true); }
  else if (tableId === 'chains') { pages.chains = 1; renderChains(true); }
  else if (tableId === 'jobs') { pages.jobs = 1; renderJobs(true); }
  else if (tableId === 'funnel') { renderFunnel(true); }
  else if (tableId === 'scorecard') { pages.scores = 1; renderModelsTab(true); }
  else if (tableId === 'breakdown') { renderBreakdown(true); }
  else if (tableId === 'plugins_ext' || tableId === 'plugins_builtin') { renderPlugins(true); }
  else if (tableId === 'scenes') { renderScenesCatalog(true); }
  else if (tableId === 'backends') { renderBackends(true); }
}

async function api(path, opts) {
  opts = opts || {};
  const headers = Object.assign({ 'X-Offload-Token': CSRF_TOKEN }, opts.headers || {});
  const res = await fetch(path, Object.assign({}, opts, { headers: headers }));
  const txt = await res.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : {}; } catch (e) { data = { ok: false, error: 'HTTP ' + res.status }; }
  if (!res.ok && data && data.ok === undefined) data.ok = false;
  if (!res.ok && data && !data.error) data.error = 'HTTP ' + res.status;
  return data;
}
function renderAll(force) {
  renderUpdateBadge();
  renderModelsBadge();
  renderPluginsBadge();
  renderActivityBadge();
  renderVerdictHero(force);
  renderAutoOptBanner(force);
  renderKPIs(force);
  renderFunnel(force);
  renderBreakdown(force);
  renderRecentActivity(force);
  renderSimpleModels(force);
  renderFingerprintCard(force);
  renderPlayground(force);
  renderOptimizationHistory(force);
  renderModelsTab(force);
  populateFilters(force);
  renderActivityView(force);
  renderBackends(force);
  renderAccessContext();
  renderUiService(force);
  renderRemoteAccess(force);
  renderDoctorPanel(force);
  renderHostStatus(force);
  renderSessionHygieneSettings(force);
  renderStorageHygiene(force);
  renderWorkbench(force);
  renderUpdatePolicy(force);
  renderOptPolicy(force);
  renderGuardrails(force);
  renderPlugins(force);
  renderScenesCatalog(force);
  applyRemotePrivilegeLocks();
}
async function refresh(isPoll) {
  if (isPoll && _userInteracting()) return;
  const mySeq = ++refreshSeq;
  try {
    const nextSnap = await api('/api/overview?window=' + encodeURIComponent(curWin));
    if (mySeq !== refreshSeq) return;
    if (!nextSnap || nextSnap.ok === false) {
      if (!isPoll) showToast((nextSnap && nextSnap.error) || t('toast.refreshFailed'), 'err');
      return;
    }
    snap = nextSnap;
    renderAll(!isPoll);
    if (drawerState && drawerState.kind === 'job' && drawerState.data && drawerState.data.job_id) {
      const updated = ((snap && snap.jobs) || []).find(function (j) { return j.job_id === drawerState.data.job_id; });
      if (updated && (updated.status !== drawerState.data.status || updated.updated_at !== drawerState.data.updated_at)) {
        const fresh = await api('/api/jobs/' + encodeURIComponent(updated.job_id));
        if (fresh && drawerState && drawerState.kind === 'job' && drawerState.data.job_id === updated.job_id) {
          drawerState.data = fresh;
          renderDrawer();
        }
      }
    }
    if (!isPoll) syncUrl();
  } catch (err) {
    console.error(err);
    if (!isPoll) showToast(t('toast.refreshFailed'), 'err');
  }
}
function setWin(w) {
  curWin = (w === 'today' || w === '7d' || w === 'all') ? w : 'all';
  document.querySelectorAll('button[data-win]').forEach(function (b) { b.classList.toggle('active', b.dataset.win === curWin); });
  pages.events = 1;
  pages.chains = 1;
  _clearSigs();
  syncUrl();
  refresh(false);
}

function renderUpdateBadge() {
  const el = document.getElementById('updateBadge');
  if (!el) return;
  const upd = (snap && snap.update) || {};
  if ((upd.status === 'update_available' || upd.status === 'restart_required' || upd.status === 'just_upgraded') && upd.receipt_segment) {
    el.textContent = upd.receipt_segment;
    el.title = upd.action_hint || '';
    el.style.display = 'inline-flex';
  } else {
    el.style.display = 'none';
  }
}

function _jobNeedsAttention(j) {
  if (!j) return false;
  if (typeof j.needs_attention === 'boolean') return j.needs_attention;
  return j.status === 'working' || j.status === 'starting' || j.status === 'needs_input';
}

function _jobActionableNeedsInput(j) {
  if (!j) return false;
  if (typeof j.is_actionable_needs_input === 'boolean') return j.is_actionable_needs_input;
  return j.status === 'needs_input' && !j.resumed_by && !j.checkpoint_consumed && !j.dismissed_at;
}

function renderActivityBadge() {
  const list = (snap && snap.jobs) || [];
  const activeCount = list.filter(_jobNeedsAttention).length;
  ['activityLiveBadge', 'mobileActivityLiveBadge'].forEach(function (bid) {
    const badge = document.getElementById(bid);
    if (badge) {
      badge.textContent = String(activeCount);
      badge.classList.toggle('has-count', activeCount > 0);
    }
  });
  const jcnt = document.getElementById('jobCount');
  if (jcnt) jcnt.textContent = '(' + list.length + ')';
}

function renderDuoPulse(force) {
  const host = document.getElementById('duoPulseRibbon');
  if (!host) return;
  const st = (snap && snap.stats) || {};
  const backends = (snap && snap.backends) || [];
  const ready = backends.filter(function (b) { return (b.status || (b.available ? 'ready' : 'missing')) === 'ready'; });
  const cachePct = clampPct(st.kv_cache_hit_rate_pct);
  const sig = { lang: lang, kv: cachePct.toFixed(1), ready: ready.map(function (b) { return b.name; }), total: backends.length };
  if (!_changed('duo_pulse', sig) && !force) return;
  host.textContent = '';

  const left = _el('div', 'duo-ribbon-left');
  const bars = _el('div', 'pulse-bars' + (cachePct < 60 && (st.runs_total || 0) > 0 ? ' cooling' : ''));
  bars.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < 8; i++) bars.appendChild(_el('i'));
  left.appendChild(bars);

  const warm = cachePct >= 60 || (st.runs_total || 0) === 0;
  const statusEl = _el('span', 'duo-ribbon-status');
  statusEl.appendChild(_el('span', warm ? 'ok' : 'warn', warm ? t('pulse.kvWarm') : t('pulse.kvCooling')));
  statusEl.appendChild(_el('span', 'duo-ribbon-sub', 'KV ' + cachePct.toFixed(1) + '% · ' + ready.length + '/' + backends.length + ' ' + t('pulse.workersReady')));
  left.appendChild(statusEl);
  host.appendChild(left);

  const right = _el('div', 'duo-workers');
  if (ready.length) {
    ready.slice(0, 6).forEach(function (b) {
      const chip = _el('button', 'worker-chip');
      chip.type = 'button';
      chip.dataset.act = 'set-tab';
      chip.dataset.tab = 'system';
      chip.title = (b.name || '') + (b.default_worker_model ? (' · ' + b.default_worker_model) : '');
      chip.appendChild(_el('span', 'worker-dot'));
      chip.appendChild(_el('span', '', b.name || '-'));
      right.appendChild(chip);
    });
  } else {
    right.appendChild(_el('span', 'duo-ribbon-sub', t('pulse.noWorkers')));
  }
  host.appendChild(right);
}

function renderOverviewAlerts(force) {
  const host = document.getElementById('overviewAlertSlot');
  if (!host) return;
  const list = (snap && snap.jobs) || [];
  const activeJobs = list.filter(_jobNeedsAttention);
  const degraded = ((snap && snap.scores) || []).filter(function (s) { return s.band === 'degraded' || s.flagship_leak_blocked; });
  const fbWarns = Array.isArray(snap && snap.fallback_warnings) ? snap.fallback_warnings : [];
  const bud = (snap && snap.budget) || {};
  const dailyCap = (bud.limits || {}).daily_usd;
  const dailyPct = dailyCap ? clampPct((Number((bud.daily || {}).usd || 0) / Number(dailyCap)) * 100) : 0;
  const hasBudWarn = !!dailyCap && dailyPct >= 80;
  const sig = {
    lang: lang,
    jobs: activeJobs.map(function (j) { return [j.job_id, j.status, j.updated_at, j.resumed_by, !!j.input_request]; }),
    deg: degraded.map(function (s) { return [s.target_key, s.bucket, s.score, !!s.flagship_leak_blocked]; }),
    fb: fbWarns.slice(0, 4),
    bw: hasBudWarn ? Math.round(dailyPct) : 0
  };
  if (!_changed('ov_alerts', sig) && !force) return;
  host.textContent = '';
  if (!activeJobs.length && !degraded.length && !fbWarns.length && !hasBudWarn) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');

  if (degraded.length || fbWarns.length || hasBudWarn) {
    const actWrap = _el('div', 'alert-strip');
    const actHead = _el('div', 'alert-head');
    actHead.appendChild(_el('strong', '', t('action.title') + ' (' + (degraded.length + Math.min(fbWarns.length, 3) + (hasBudWarn ? 1 : 0)) + ')'));
    actWrap.appendChild(actHead);
    const items = _el('div', 'action-list');
    degraded.slice(0, 3).forEach(function (s) {
      const row = _el('div', 'action-item ' + (s.flagship_leak_blocked ? 'err' : 'warn'));
      const txt = s.flagship_leak_blocked
        ? (t('models.leakBlocked') + ': ' + (s.target_key || '-'))
        : t('action.degraded', { target: s.target_key || '-', scene: s.bucket || '-', score: Number(s.score || 0).toFixed(1) });
      row.appendChild(_el('span', 'mono', txt));
      const cta = _el('button', 'btn-sm', t('action.switchModel'));
      cta.type = 'button';
      cta.dataset.act = 'set-tab';
      cta.dataset.tab = 'models';
      row.appendChild(cta);
      items.appendChild(row);
    });
    fbWarns.slice(0, 2).forEach(function (w) {
      const wMsg = typeof w === 'string' ? w : (w.message || w.code || JSON.stringify(w));
      const row = _el('div', 'action-item warn');
      row.appendChild(_el('span', '', t('action.fallbackWarn', { msg: trunc(wMsg, 120) })));
      const cta = _el('button', 'btn-sm', t('action.managePools'));
      cta.type = 'button';
      cta.dataset.act = 'set-tab';
      cta.dataset.tab = 'models';
      row.appendChild(cta);
      items.appendChild(row);
    });
    if (hasBudWarn) {
      const row = _el('div', 'action-item ' + (dailyPct >= 100 ? 'err' : 'warn'));
      row.appendChild(_el('span', '', t('action.budgetWarn', { pct: Math.round(dailyPct) })));
      const cta = _el('button', 'btn-sm', t('nav.system'));
      cta.type = 'button';
      cta.dataset.act = 'set-tab';
      cta.dataset.tab = 'system';
      row.appendChild(cta);
      items.appendChild(row);
    }
    actWrap.appendChild(items);
    host.appendChild(actWrap);
  }

  if (activeJobs.length) {
    const wrap = _el('div', 'alert-strip');
    const head = _el('div', 'alert-head');
    head.appendChild(_el('strong', '', t('overview.runningTitle') + ' (' + activeJobs.length + ')'));
    const jump = _el('button', 'link-btn', t('overview.openActivity'));
    jump.type = 'button';
    jump.dataset.act = 'goto-jobs';
    head.appendChild(jump);
    wrap.appendChild(head);

    const chipJobs = activeJobs.filter(function (j) { return j.status === 'working' || j.status === 'starting' || (_jobActionableNeedsInput(j) && !j.input_request); });
    if (chipJobs.length) {
      const row = _el('div', 'pill-group');
      chipJobs.slice(0, 8).forEach(function (j) {
        const btn = _el('button', 'btn-sm', j.job_id + ' · ' + (j.scene || '-') + ' (' + statusLabel(j.status) + ')');
        btn.type = 'button';
        btn.dataset.act = 'open-job';
        btn.dataset.jobId = j.job_id;
        row.appendChild(btn);
      });
      wrap.appendChild(row);
    }
    activeJobs.filter(function (j) { return _jobActionableNeedsInput(j) && j.input_request; }).forEach(function (j) {
      wrap.appendChild(_buildNeedsInputPauseCard(j));
    });
    host.appendChild(wrap);
  }
}

function tipIconHtml(tipKey) {
  return '<button type="button" class="tip-btn" data-tip-key="' + esc(tipKey) + '" aria-label="Help">?</button>';
}

function renderKPIs(force) {
  const st = (snap && snap.stats) || {};
  const bud = (snap && snap.budget) || {};
  const billingCfg = (snap && snap.billing) || {};
  if (!_changed('kpi', { lang: lang, win: curWin, st: st, bud: bud, b: billingCfg.brain }) && !force) return;

  const daily = bud.daily || {};
  const limits = bud.limits || {};
  const gMap = st.guardrail_catches || {};
  const gEntries = Object.entries(gMap).sort(function (a, b) { return Number(b[1] || 0) - Number(a[1] || 0); });
  const gCount = gEntries.reduce(function (a, kv) { return a + Number(kv[1] || 0); }, 0);
  const dailyCap = limits.daily_usd;
  const pct = dailyCap ? clampPct((Number(daily.usd || 0) / Number(dailyCap)) * 100) : 0;
  const barCls = pct >= 100 ? 'err' : (pct >= 80 ? 'warn' : 'accent');
  const gTop2 = gEntries.slice(0, 2).map(function (kv) { return '<span class="pill" title="' + esc(kv[0]) + '">' + esc(guardReasonLabel(kv[0])) + ': ' + esc(kv[1]) + '</span>'; }).join('');
  const gSubHtml = gCount > 0
    ? ('<div class="pill-group">' + gTop2 + '</div><button type="button" class="link-btn" data-act="view-guardrails">' + esc(t('kpi.viewGuardrails')) + '</button>')
    : esc(t('kpi.clean'));
  const capTxt = dailyCap ? ('$' + dailyCap) : t('kpi.unlimited');
  const wastedUsd = Number(st.total_wasted_usd || 0);
  const wastedSub = wastedUsd > 0 ? ('<span class="warn">' + esc(t('kpi.wasted')) + ': ' + fmtUsd(wastedUsd) + '</span>') : '';
  const unmDaily = Number(daily.unmetered_runs || 0);
  const unmSub = unmDaily > 0 ? ('<span class="pill st-unmetered">' + unmDaily + ' ' + esc(t('kpi.unmetered')) + '</span>') : '';
  const nativeRuns = Number(st.native_runs || 0);
  const nativeSub = nativeRuns > 0 ? ('<span class="pill st-working">' + nativeRuns + ' ' + esc(t('kpi.native')) + '</span>') : '';
  const lowRoiRuns = Number(st.low_roi_runs || 0);
  const lowRoiSub = lowRoiRuns > 0 ? ('<span class="pill st-partial_timeout">' + lowRoiRuns + ' ' + esc(t('kpi.lowRoi')) + '</span>') : '';
  const brainBill = st.brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const wbCounts = st.worker_billing_counts || {};
  const hasApiWorkers = Number(wbCounts.api || 0) > 0;
  const offloadedCalls = Number(st.flagship_calls_offloaded != null ? st.flagship_calls_offloaded : (st.runs_ok || 0));
  const cachePct = clampPct(st.kv_cache_hit_rate_pct);
  const cacheValCls = cachePct >= 80 ? 'ok' : '';
  const card2Html = isQuotaFirst
    ? ('<div class="kpi kpi-hero"><div class="lbl">' + esc(t('kpi.quotaProtected')) + tipIconHtml('tip.kpiSaved') + '</div><div class="val ok">' + offloadedCalls + '</div><div class="sub"><span>' + esc(t('kpi.billing')) + ': ' + esc(billingLabel(brainBill)) + '</span>' + (hasApiWorkers && Number(st.total_est_saved_usd || 0) > 0 ? ('<span>· ' + esc(t('kpi.refSaved')) + ' ' + fmtUsd(st.total_est_saved_usd) + '</span>') : '') + wastedSub + '</div></div>')
    : ('<div class="kpi kpi-hero"><div class="lbl">' + esc(t('kpi.saved')) + tipIconHtml('tip.kpiSaved') + '</div><div class="val ok">' + fmtUsd(st.total_est_saved_usd) + '</div><div class="sub"><span>' + esc(t('kpi.workerSpent')) + ': ' + fmtUsd(st.total_worker_cost_usd) + '</span>' + wastedSub + '</div></div>');
  const direct = st.hook_observed_direct_ratio;
  let directVal = 'n/a';
  let directCls = 'muted';
  let directSub = esc(t('kpi.directRatioNa'));
  if (direct && typeof direct === 'object' && direct.ratio_pct != null) {
    const dp = clampPct(direct.ratio_pct);
    directVal = dp.toFixed(1) + '%';
    directCls = dp <= 35 ? 'ok' : (dp <= 60 ? '' : 'warn');
    directSub = '<span>' + esc(t('kpi.directRatioOffloaded')) + ': ' + (100 - dp).toFixed(1) + '% (' + (direct.offload_runs || 0) + '/' + (direct.denominator || 0) + ')</span>';
  }
  const savedInline = isQuotaFirst
    ? ('<span>' + esc(t('kpi.quotaProtected')) + ': ' + offloadedCalls + '</span>')
    : ('<span>' + esc(t('kpi.saved')) + ': ' + fmtUsd(st.total_est_saved_usd) + '</span>');
  const runsTotal = Number(st.runs_total || 0);
  const runsLbl = runsTotal === 1 ? t('kpi.runOne') : t('kpi.runs');
  document.getElementById('kpiStrip').innerHTML =
    '<div class="kpi kpi-hero"><div class="lbl">' + esc(t('kpi.shielded')) + tipIconHtml('tip.kpiShielded') + '</div><div class="val ok">' + fmtTok(st.total_shielded_tokens) + '</div><div class="sub">' + savedInline + '<span>' + runsTotal + ' ' + esc(runsLbl) + '</span>' + nativeSub + lowRoiSub + '</div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.spend')) + tipIconHtml('tip.kpiSpend') + '</div><div class="val">' + fmtUsd(daily.usd) + '</div><div class="sub"><span>' + fmtTok(daily.tokens) + ' ' + esc(t('kpi.tokens')) + ' · ' + esc(t('kpi.cap')) + ': ' + esc(capTxt) + '</span>' + wastedSub + unmSub + '</div>' + (dailyCap ? '<div class="bar-wrap"><div class="bar-fill ' + barCls + '" style="width:' + pct + '%"></div></div>' : '') + '</div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.cache')) + tipIconHtml('tip.kpiCache') + '</div><div class="val ' + cacheValCls + '">' + cachePct.toFixed(1) + '%</div><div class="sub"><span>' + esc(t('kpi.fallbacks')) + ': ' + (st.fallback_runs || 0) + '</span></div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.directRatio')) + tipIconHtml('tip.kpiDirectRatio') + '</div><div class="val ' + directCls + '">' + directVal + '</div><div class="sub">' + directSub + '</div></div>';
}

function _isSafeExternalHttpsUrl(raw) {
  if (!raw || typeof raw !== 'string') return false;
  if (/[\r\n\t\s]/.test(raw.trim())) return false;
  try {
    const u = new URL(raw.trim());
    if (u.protocol !== 'https:' || u.username || u.password) return false;
    const host = (u.hostname || '').toLowerCase().replace(/^\[|\]$/g, '').replace(/\.$/, '');
    if (!host) return false;
    if (host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal')) return false;
    if (host === '::1' || host === '0.0.0.0' || host.startsWith('127.') || host.startsWith('10.') || host.startsWith('192.168.') || host.startsWith('169.254.')) return false;
    if (/^172\.(1[6-9]|2\d|3[01])\./.test(host) || /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(host)) return false;
    if (/^(fc|fd|fe80|::ffff:)/i.test(host)) return false;
    if (!host.includes('.') && !host.includes(':')) return false;
    return true;
  } catch (e) {
    return false;
  }
}

function _formatPauseExpiry(expiresAt) {
  if (!expiresAt || typeof expiresAt !== 'string') return { expired: false, label: '' };
  const ts = Date.parse(expiresAt);
  if (!isFinite(ts)) return { expired: false, label: '' };
  const diffSec = Math.floor((ts - Date.now()) / 1000);
  if (diffSec <= 0) return { expired: true, label: t('jobs.pause.expired') };
  const hrs = Math.floor(diffSec / 3600);
  const mins = Math.floor((diffSec % 3600) / 60);
  const secs = diffSec % 60;
  const dur = hrs > 0 ? (hrs + 'h ' + mins + 'm') : (mins + 'm ' + secs + 's');
  return { expired: false, label: t('jobs.pause.expiresIn') + ' ' + dur };
}

function _shellQuoteArg(s) {
  const clean = String(s || '').replace(/[\r\n]+/g, ' ');
  return "'" + clean.replace(/'/g, "'\\''") + "'";
}

function _buildNeedsInputPauseCard(job) {
  const ir = (job && job.input_request) || {};
  const kind = String(ir.kind || 'clarification');
  const jobId = String((job && job.job_id) || '');
  const exp = _formatPauseExpiry(ir.expires_at);
  const resumedBy = job && job.resumed_by ? String(job.resumed_by) : '';

  const card = _el('div', 'pause-card' + (exp.expired ? ' expired' : ''));
  card.dataset.jobId = jobId;

  const head = _el('div', 'pause-head');
  const left = _el('div', 'pill-group');
  const kindMap = {
    clarification: t('jobs.pause.clarification'),
    auth_login: t('jobs.pause.authLogin'),
    captcha: t('jobs.pause.captcha'),
    approval: t('jobs.pause.approval'),
    secret_form: 'Secret Credentials',
  };
  left.appendChild(_el('span', 'pause-kind', kindMap[kind] || kind));
  left.appendChild(_el('span', 'mono', jobId));
  if (resumedBy) {
    left.appendChild(_el('span', 'pill', t('jobs.pause.resumedBy') + ': ' + resumedBy));
  }
  head.appendChild(left);
  if (exp.label) {
    head.appendChild(_el('span', 'pause-expiry' + (exp.expired ? ' expired' : ''), exp.label));
  }
  if (_jobActionableNeedsInput(job)) {
    const disBtn = _el('button', 'btn-sm', t('jobs.dismiss'));
    disBtn.type = 'button';
    disBtn.dataset.act = 'dismiss-job';
    disBtn.dataset.jobId = jobId;
    head.appendChild(disBtn);
  }
  card.appendChild(head);

  if (ir.prompt) {
    card.appendChild(_el('div', 'pause-prompt', String(ir.prompt)));
  }

  if (kind === 'clarification') {
    const choices = Array.isArray(ir.choices) ? ir.choices : [];
    const defaultChoice = choices.length ? String(choices[0]) : '<your reply>';
    const defaultCmd = 'python3 scripts/offload.py resume ' + jobId + ' --input ' + _shellQuoteArg(defaultChoice);
    if (choices.length && !exp.expired && !resumedBy) {
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.choicesHint')));
      const row = _el('div', 'pause-choices');
      choices.forEach(function (ch, idx) {
        const btn = _el('button', 'choice-chip' + (idx === 0 ? ' active' : ''), String(ch));
        btn.type = 'button';
        btn.dataset.act = 'pick-pause-choice';
        btn.dataset.jobId = jobId;
        btn.dataset.choice = String(ch);
        row.appendChild(btn);
      });
      card.appendChild(row);
    }
    if (!exp.expired && !resumedBy) {
      const replyBox = _el('div', 'controls');
      replyBox.style.marginTop = '8px';
      replyBox.style.alignItems = 'flex-end';
      const ta = _el('textarea', '');
      ta.className = 'pause-reply-input';
      ta.rows = 2;
      ta.maxLength = 4000;
      ta.placeholder = t('jobs.resumePlaceholder');
      ta.dataset.jobId = jobId;
      if (choices.length) ta.value = String(choices[0]);
      ta.style.flex = '1';
      ta.style.minWidth = '200px';
      replyBox.appendChild(ta);
      const sendBtn = _el('button', 'primary btn-sm', t('jobs.resumeBtn'));
      sendBtn.type = 'button';
      sendBtn.dataset.act = 'resume-job';
      sendBtn.dataset.jobId = jobId;
      replyBox.appendChild(sendBtn);
      card.appendChild(replyBox);

      const cmdRow = _el('div', 'pause-cmd-row');
      cmdRow.appendChild(_el('code', 'pause-cmd', defaultCmd));
      const copyBtn = _el('button', 'btn-sm', t('jobs.pause.copyCmd'));
      copyBtn.type = 'button';
      copyBtn.dataset.act = 'copy-text';
      copyBtn.dataset.copyText = defaultCmd;
      copyBtn.dataset.origLabel = t('jobs.pause.copyCmd');
      cmdRow.appendChild(copyBtn);
      card.appendChild(cmdRow);
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.brainHint')));
    }
  } else {
    if (ir.action_url && _isSafeExternalHttpsUrl(ir.action_url)) {
      card.appendChild(_el('div', 'pause-warn', t('jobs.pause.externalUrlWarn')));
      const urlRow = _el('div', 'pause-cmd-row');
      urlRow.appendChild(_el('code', 'pause-cmd', String(ir.action_url)));
      const copyUrlBtn = _el('button', 'btn-sm', t('jobs.pause.copyUrl'));
      copyUrlBtn.type = 'button';
      copyUrlBtn.dataset.act = 'copy-text';
      copyUrlBtn.dataset.copyText = String(ir.action_url);
      copyUrlBtn.dataset.origLabel = t('jobs.pause.copyUrl');
      urlRow.appendChild(copyUrlBtn);
      card.appendChild(urlRow);
    } else if (ir.action_url_blocked) {
      card.appendChild(_el('div', 'pause-warn', t('jobs.pause.blockedUrlWarn')));
    }
    if (!exp.expired && !resumedBy) {
      const secretFields = Array.isArray(ir.secret_fields) ? ir.secret_fields : [];
      if (secretFields.length) {
        const formBox = _el('div', 'pause-secret-form');
        formBox.style.display = 'flex';
        formBox.style.flexDirection = 'column';
        formBox.style.gap = '6px';
        formBox.style.marginTop = '8px';
        secretFields.forEach(function (sf) {
          if (!sf || !sf.name) return;
          const row = _el('label', 'pause-secret-row');
          row.style.display = 'flex';
          row.style.flexDirection = 'column';
          row.style.gap = '3px';
          row.appendChild(_el('span', 'pause-note', String(sf.label || sf.name) + (sf.required === false ? '' : ' *')));
          const inp = document.createElement("input");
          inp.type = sf.secret === false ? 'text' : 'password';
          inp.className = 'pause-secret-input';
          inp.autocomplete = 'off';
          inp.spellcheck = false;
          inp.dataset.fieldName = String(sf.name);
          if (sf.hint) inp.placeholder = String(sf.hint);
          row.appendChild(inp);
          formBox.appendChild(row);
        });
        const actRow = _el('div', 'controls');
        actRow.style.marginTop = '4px';
        const saveBtn = _el('button', 'primary btn-sm', 'Save Credentials & Resume');
        saveBtn.type = 'button';
        saveBtn.dataset.act = 'submit-job-secret';
        saveBtn.dataset.jobId = jobId;
        actRow.appendChild(saveBtn);
        formBox.appendChild(actRow);
        card.appendChild(formBox);
      } else if (kind === 'approval' || kind === 'auth_login') {
        const actRow = _el('div', 'controls');
        actRow.style.marginTop = '8px';
        const approveBtn = _el('button', 'primary btn-sm', kind === 'approval' ? 'Approve & Resume' : 'Confirm Signed In & Resume');
        approveBtn.type = 'button';
        approveBtn.dataset.act = 'approve-job';
        approveBtn.dataset.jobId = jobId;
        actRow.appendChild(approveBtn);
        const rejectBtn = _el('button', 'btn-sm', 'Reject / Dismiss');
        rejectBtn.type = 'button';
        rejectBtn.dataset.act = 'dismiss-job';
        rejectBtn.dataset.jobId = jobId;
        actRow.appendChild(rejectBtn);
        card.appendChild(actRow);
      }
      const ttyCmd = 'python3 scripts/offload.py resume ' + jobId + ' --confirmed';
      const cmdRow = _el('div', 'pause-cmd-row');
      cmdRow.appendChild(_el('code', 'pause-cmd', ttyCmd));
      const copyBtn = _el('button', 'btn-sm', t('jobs.pause.copyCmd'));
      copyBtn.type = 'button';
      copyBtn.dataset.act = 'copy-text';
      copyBtn.dataset.copyText = ttyCmd;
      copyBtn.dataset.origLabel = t('jobs.pause.copyCmd');
      cmdRow.appendChild(copyBtn);
      card.appendChild(cmdRow);
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.ttyHint')));
    }
  }
  return card;
}

function progressBarHtml(pct, toneCls) {
  const w = clampPct(pct);
  const visW = w > 0 ? Math.max(2, w) : 0;
  return '<div class="bar-track" aria-hidden="true"><div class="bar-fill ' + esc(toneCls || 'accent') + '" style="width:' + visW.toFixed(1) + '%"></div></div>';
}

function renderFunnel(force) {
  const body = document.getElementById('funnelBody');
  const cnt = document.getElementById('funnelCount');
  if (!body) return;
  const attr = (snap && snap.attribution) || {};
  const rawList = attr.scene_funnel || [];
  const fq = (tableFilter.funnelQ || '').toLowerCase();
  const list = _sortRows(
    rawList.filter(function (it) { return !fq || String(it.scene || '').toLowerCase().indexOf(fq) >= 0; }),
    'funnel',
    {
      scene: function (x) { return String(x.scene || ''); },
      duration: function (x) { return Number(x.duration_ms || 0); },
      tokens: function (x) { return Number(x.shielded_tokens || x.total_tokens || 0); },
      waste: function (x) { return Number(x.waste_share_pct || 0); }
    },
    'duration',
    'desc'
  );
  if (cnt) cnt.textContent = '(' + rawList.length + ')';
  if (!_changed('funnel', { lang: lang, fq: fq, sort: sortState.funnel || null, list: list, brain: (snap && snap.billing && snap.billing.brain) || '' }) && !force) return;
  if (!list.length) {
    body.innerHTML = '<div class="empty">' + esc(t('funnel.empty')) + '</div>';
    return;
  }
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = ((snap && snap.stats) || {}).brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const rows = list.map(function (item) {
    const badges = (item.stall_runs ? '<span class="pill st-stall_detected">' + esc(t('funnel.stall')) + ': ' + item.stall_runs + '</span>' : '') +
      (item.low_roi_runs ? '<span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + ': ' + item.low_roi_runs + '</span>' : '');
    const wasteMeta = isQuotaFirst
      ? (item.failed + '/' + item.runs + ' (' + clampPct(item.waste_share_pct).toFixed(1) + '%)')
      : (fmtUsd(item.wasted_usd) + ' · ' + item.failed + '/' + item.runs + ' (' + clampPct(item.waste_share_pct).toFixed(1) + '%)');
    return '<tr class="row-click" tabindex="0" data-act="filter-scene" data-scene="' + esc(item.scene) + '">' +
      '<td><div class="pill-group"><span class="pill">' + esc(item.scene) + '</span>' + badges + '</div><div class="funnel-meta">' + item.runs + ' ' + esc(Number(item.runs) === 1 ? t('kpi.runOne') : t('kpi.runs')) + ' · ' + item.ok + ' ' + esc(t('funnel.ok')) + '</div></td>' +
      '<td>' + progressBarHtml(item.duration_share_pct, 'ice') + '<div class="funnel-meta">' + fmtMs(item.duration_ms) + ' (' + clampPct(item.duration_share_pct).toFixed(1) + '%) · ' + esc(t('funnel.median')) + ' ' + fmtMs(item.median_duration_ms) + '</div></td>' +
      '<td>' + progressBarHtml(item.shielded_share_pct || item.token_share_pct, 'ok') + '<div class="funnel-meta">' + fmtTok(item.total_tokens) + ' ' + esc(t('kpi.tokens')) + ' (' + clampPct(item.token_share_pct).toFixed(1) + '%) · ' + esc(t('funnel.shielded')) + ' ' + fmtTok(item.shielded_tokens) + ' (' + clampPct(item.shielded_share_pct).toFixed(1) + '%)</div></td>' +
      '<td>' + progressBarHtml(item.waste_share_pct, 'err') + '<div class="funnel-meta">' + esc(wasteMeta) + '</div></td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr>' +
    sortThHtml('funnel', 'scene', t('funnel.scene'), 'duration', 'desc') +
    sortThHtml('funnel', 'duration', t('funnel.duration'), 'duration', 'desc') +
    sortThHtml('funnel', 'tokens', t('funnel.tokens'), 'duration', 'desc') +
    sortThHtml('funnel', 'waste', t('funnel.waste'), 'duration', 'desc') +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
}

function renderRecentActivity(force) {
  const body = document.getElementById('recentBody');
  const btn = document.getElementById('recentViewAllBtn');
  if (!body) return;
  const evs = (snap && snap.events) || [];
  const totalCount = Number((snap && snap.total_events != null) ? snap.total_events : evs.length);
  if (btn) btn.textContent = t('overview.viewAll') + ' (' + totalCount + ') →';
  const top5 = evs.slice(0, 5);
  if (!_changed('recent5', { lang: lang, total: totalCount, rows: top5.map(function (e) { return [e.ts, e.scene, e.outcome, e.duration_ms]; }) }) && !force) return;
  if (!top5.length) {
    body.innerHTML = '<div class="empty">' + esc(t('overview.recentEmpty')) + '</div>';
    return;
  }
  const fbMap = (snap && snap.feedback_applied) || {};
  const rows = top5.map(function (e, i) {
    const votes = (e.run_id && fbMap[e.run_id]) || [];
    const voteBadge = votes.map(function (v) { return '<span class="pill ' + (v === 'up' ? 'band-trusted' : 'band-degraded') + '">' + icoHtml(v === 'up' ? 'thumb-up' : 'thumb-down', 'ao-ico-sm') + '</span>'; }).join('');
    return '<tr class="row-click" tabindex="0" data-act="open-recent" data-ridx="' + i + '">' +
      '<td class="mono num muted nowrap" data-label="' + esc(t('audit.time')) + '">' + esc(fmtLocalTs(e)) + '</td>' +
      '<td class="trunc-cell" data-label="' + esc(t('audit.repo')) + '" title="' + esc(e.cwd_name || '-') + '">' + esc(e.cwd_name || '-') + '</td>' +
      '<td data-label="' + esc(t('audit.scene')) + '"><span class="pill">' + esc(e.scene || '-') + '</span></td>' +
      '<td class="mono trunc-cell" data-label="' + esc(t('audit.backendModel')) + '" title="' + esc((e.backend || '-') + ' / ' + (e.model || '-')) + '">' + esc((e.backend || '-') + ' / ' + (e.model || '-')) + '</td>' +
      '<td data-label="' + esc(t('audit.outcome')) + '"><div class="pill-group nowrap"><span class="pill st-' + esc(e.outcome) + '">' + esc(statusLabel(e.outcome)) + '</span>' + voteBadge + '</div></td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('drawer.duration')) + '">' + fmtMs(e.duration_ms) + '</td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('drawer.shielded')) + '">' + fmtTok(e.shielded_tokens) + '</td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table class="mobile-cards"><thead><tr><th>' + esc(t('audit.time')) + '</th><th>' + esc(t('audit.repo')) + '</th><th>' + esc(t('audit.scene')) + '</th><th>' + esc(t('audit.backendModel')) + '</th><th>' + esc(t('audit.outcome')) + '</th><th>' + esc(t('drawer.duration')) + '</th><th>' + esc(t('drawer.shielded')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function populateFilters(force) {
  const evs = (snap && snap.events) || [];
  const traces = (snap && snap.traces) || [];
  const keyObj = {
    lang: lang,
    repos: Array.from(new Set(evs.map(function (e) { return e.cwd_name; }).filter(Boolean))).sort(),
    scenes: Array.from(new Set(evs.map(function (e) { return e.scene; }).filter(Boolean))).sort(),
    backends: Array.from(new Set(evs.map(function (e) { return e.backend; }).filter(Boolean))).sort(),
    outcomes: Array.from(new Set(evs.map(function (e) { return e.outcome; }).filter(Boolean))).sort(),
    traces: traces.map(function (tr) { return tr.name; }),
    st: [state.repo, state.scene, state.backend, state.outcome, selectedTraceName]
  };
  if (!_changed('filters', keyObj) && !force) return;

  const spec = [
    ['fRepo', 'filters.allRepos', 'repo', keyObj.repos],
    ['fScene', 'filters.allScenes', 'scene', keyObj.scenes],
    ['fBackend', 'filters.allBackends', 'backend', keyObj.backends],
    ['fOutcome', 'filters.allOutcomes', 'outcome', keyObj.outcomes]
  ];
  spec.forEach(function (row) {
    const el = document.getElementById(row[0]);
    if (!el) return;
    let extra = '';
    if (row[0] === 'fOutcome') {
      extra = '<option value="__guardrail__">' + esc(t('filters.guardrailOnly')) + '</option>';
    }
    el.innerHTML = '<option value="">' + esc(t(row[1])) + '</option>' + extra + row[3].map(function (v) {
      return '<option value="' + esc(v) + '">' + esc(row[0] === 'fOutcome' ? statusLabel(v) : v) + '</option>';
    }).join('');
    el.value = state[row[2]] || '';
  });
  const tp = document.getElementById('trace-picker');
  if (tp) {
    tp.innerHTML = '<option value="">' + esc(t('audit.pickTrace')) + '</option>' + traces.map(function (tr) {
      return '<option value="' + esc(tr.name) + '">' + esc(tr.name) + '</option>';
    }).join('');
    tp.value = selectedTraceName || '';
  }

  // Render custom zero-dep Popover Select Menus cleanly (with crisp right-side chevron zone)
  const host = document.getElementById('customFilterMenus');
  if (!host) return;
  host.textContent = '';
  const isChains = timelineMode === 'chains';
  spec.forEach(function (row) {
    if (isChains && (row[0] === 'fBackend' || row[0] === 'fOutcome')) return;
    const opts = [{ value: '', label: t(row[1]) }];
    if (row[0] === 'fOutcome') {
      opts.push({ value: '__guardrail__', label: t('filters.guardrailOnly') });
    }
    row[3].forEach(function (v) {
      opts.push({ value: v, label: row[0] === 'fOutcome' ? statusLabel(v) : v });
    });
    const curVal = state[row[2]] || '';
    host.appendChild(_buildCustomSelect(row[0], t(row[1]), opts, curVal, 'select-filter', false));
  });
  if (!isChains) {
    const sep = _el('span', 'filter-sep');
    sep.setAttribute('aria-hidden', 'true');
    host.appendChild(sep);
    const traceOpts = traces.map(function (tr) { return { value: tr.name, label: tr.name }; });
    const traceLabel = t('audit.pickTrace') + (traces.length ? (' (' + traces.length + ')') : '');
    host.appendChild(_buildCustomSelect('trace-picker', traceLabel, traceOpts, '', 'select-trace', true));
  }
}

function setTimelineMode(mode, skipSync) {
  closeAllMenus();
  timelineMode = (mode === 'chains' || mode === 'jobs' || mode === 'scenes' || mode === 'councils' || mode === 'sessions') ? mode : 'events';
  ['events', 'chains', 'jobs', 'scenes', 'councils', 'sessions'].forEach(function (m) {
    const b = document.getElementById('view-' + m);
    if (b) b.classList.toggle('active', timelineMode === m);
  });
  populateFilters(true);
  const ef = document.getElementById('eventsFilterBar');
  const jf = document.getElementById('jobsFilterBar');
  const sf = document.getElementById('sessionsFilterBar');
  const sb = document.getElementById('staleJobsBar');
  const jp = document.getElementById('jobsPauseList');
  const eb = document.getElementById('eventsBody');
  const jb = document.getElementById('jobsBody');
  const cb = document.getElementById('councilsBody');
  const seb = document.getElementById('sessionsBody');
  const fc = document.getElementById('funnelCard');
  const pg = document.getElementById('activityPager');
  const isJobs = timelineMode === 'jobs';
  const isScenes = timelineMode === 'scenes';
  const isCouncils = timelineMode === 'councils';
  const isSessions = timelineMode === 'sessions';
  if (ef) ef.classList.toggle('tab-hidden', isJobs || isScenes || isCouncils || isSessions);
  if (jf) jf.classList.toggle('tab-hidden', !isJobs);
  if (sf) sf.classList.toggle('tab-hidden', !isSessions);
  if (sb && !isJobs) sb.classList.add('tab-hidden');
  if (jp) jp.classList.toggle('tab-hidden', !isJobs);
  if (eb) eb.classList.toggle('tab-hidden', isJobs || isScenes || isCouncils || isSessions);
  if (jb) jb.classList.toggle('tab-hidden', !isJobs);
  if (cb) cb.classList.toggle('tab-hidden', !isCouncils);
  if (seb) seb.classList.toggle('tab-hidden', !isSessions);
  if (fc) fc.classList.toggle('tab-hidden', !isScenes);
  if (pg && (isScenes || isCouncils || isSessions)) pg.classList.add('tab-hidden');
  if (!skipSync) syncUrl();
  renderActivityView(true);
}

function renderActivityView(force) {
  const ccEl = document.getElementById('councilCount');
  const cRuns = (snap && snap.council_runs) || [];
  if (ccEl) ccEl.textContent = cRuns.length ? ('(' + cRuns.length + ')') : '';
  const scEl = document.getElementById('sessionCount');
  const shSnap = (snap && snap.session_hygiene) || {};
  const shCounts = shSnap.counts || {};
  const totSh = (shCounts.total || 0) + (shCounts.unmanaged || 0);
  if (scEl) scEl.textContent = totSh ? ('(' + totSh + ')') : '';
  const umEl = document.getElementById('unmanagedCount');
  if (umEl) umEl.textContent = shCounts.unmanaged ? ('(' + shCounts.unmanaged + ')') : '';
  if (timelineMode === 'scenes') { renderFunnel(force); return; }
  if (timelineMode === 'jobs') { renderJobs(force); return; }
  if (timelineMode === 'chains') { renderChains(force); return; }
  if (timelineMode === 'councils') { renderCouncils(force); return; }
  if (timelineMode === 'sessions') { renderWorkerSessions(force); return; }
  renderEvents(force);
}

function _renderPager(hostId, target, total, page, totalInWindow) {
  const host = document.getElementById(hostId);
  if (!host) return;
  host.textContent = '';
  if (total <= PAGE_SIZE && (!totalInWindow || totalInWindow <= total)) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const start = total === 0 ? 0 : ((page - 1) * PAGE_SIZE + 1);
  const end = Math.min(total, page * PAGE_SIZE);
  let info = t('pager.showing') + ' ' + start + '–' + end + ' / ' + t('pager.of') + ' ' + total;
  if (totalInWindow && totalInWindow > total) {
    info += ' (' + totalInWindow + ' ' + t('pager.total') + ')';
  }
  host.appendChild(_el('span', 'mono num', info));
  const ctrls = _el('div', 'pager-controls');
  const prev = _el('button', 'btn-sm', t('pager.prev'));
  prev.type = 'button';
  prev.disabled = page <= 1;
  prev.dataset.act = 'page-step';
  prev.dataset.target = target;
  prev.dataset.page = String(Math.max(1, page - 1));
  const next = _el('button', 'btn-sm', t('pager.next'));
  next.type = 'button';
  next.disabled = page >= totalPages;
  next.dataset.act = 'page-step';
  next.dataset.target = target;
  next.dataset.page = String(Math.min(totalPages, page + 1));
  ctrls.appendChild(prev);
  ctrls.appendChild(_el('span', 'mono num', t('pager.page') + ' ' + page + ' / ' + totalPages));
  ctrls.appendChild(next);
  host.appendChild(ctrls);
}

function renderJobs(force) {
  const raw = (snap && snap.jobs) || [];
  const pauseHost = document.getElementById('jobsPauseList');
  const activePauses = raw.filter(function (j) { return _jobActionableNeedsInput(j) && j.input_request; });
  if (pauseHost && (_changed('jobs_pause', { lang: lang, p: activePauses.map(function (j) { return [j.job_id, j.updated_at, j.resumed_by, j.dismissed_at]; }) }) || force)) {
    pauseHost.textContent = '';
    activePauses.forEach(function (j) { pauseHost.appendChild(_buildNeedsInputPauseCard(j)); });
  }

  const staleBar = document.getElementById('staleJobsBar');
  const staleList = raw.filter(function (j) { return !!j.is_stale_needs_input; });
  if (staleBar) {
    if (timelineMode === 'jobs' && staleList.length) {
      staleBar.classList.remove('tab-hidden');
      if (_changed('jobs_stale_bar', { lang: lang, n: staleList.length }) || force) {
        staleBar.textContent = '';
        staleBar.appendChild(_el('span', '', t('jobs.staleBanner', { count: staleList.length })));
        const clrBtn = _el('button', 'btn-sm', t('jobs.dismissStale', { count: staleList.length }));
        clrBtn.type = 'button';
        clrBtn.dataset.act = 'dismiss-stale-jobs';
        staleBar.appendChild(clrBtn);
      }
    } else {
      staleBar.classList.add('tab-hidden');
    }
  }

  const q = (state.jobsQ || '').toLowerCase();
  const f = state.jobFilter || 'all';
  const filteredJ = raw.filter(function (j) {
    const st = String(j.status || '');
    if (f === 'active' && !_jobNeedsAttention(j) && !j.is_stale_needs_input) return false;
    if (f === 'completed' && st !== 'completed') return false;
    if (f === 'failed' && !(st === 'failed' || st === 'interrupted' || (st === 'stopped' && j.dismissed_from !== 'needs_input'))) return false;
    if (q) {
      const hay = [j.job_id, j.status, j.scene, j.pid, j.error, j.cwd].join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  });
  const list = sortState.jobs
    ? _sortRows(filteredJ, 'jobs', {
        id: function (j) { return String(j.job_id || ''); },
        status: function (j) { return String(j.status || ''); },
        scene: function (j) { return String(j.scene || ''); },
        pid: function (j) { return Number(j.pid || 0); }
      })
    : filteredJ.sort(function (a, b) {
        const prio = function (j) {
          if (_jobNeedsAttention(j)) return 0;
          if (j.is_stale_needs_input) return 1;
          return 2;
        };
        const pa = prio(a), pb = prio(b);
        if (pa !== pb) return pa - pb;
        return String(b.updated_at || b.created_at || '').localeCompare(String(a.updated_at || a.created_at || ''));
      });
  filteredJobs = list;
  const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  if (pages.jobs > totalPages) pages.jobs = totalPages;
  if (pages.jobs < 1) pages.jobs = 1;

  if (!_changed('jobs_tbl', { lang: lang, f: f, q: q, sort: sortState.jobs || null, p: pages.jobs, ids: list.map(function (j) { return [j.job_id, j.status, j.updated_at, !!j.needs_attention, !!j.is_stale_needs_input, j.dismissed_at || '']; }) }) && !force) return;
  const body = document.getElementById('jobsBody');
  if (!list.length) {
    const emptyMsg = (q || f !== 'all') && raw.length ? esc(t('jobs.noMatch')) : renderInlineCodeHtml(t('jobs.empty'));
    body.innerHTML = '<div class="empty">' + emptyMsg + '</div>';
    _renderPager('activityPager', 'jobs', 0, 1, 0);
    return;
  }
  const offset = (pages.jobs - 1) * PAGE_SIZE;
  const slice = list.slice(offset, offset + PAGE_SIZE);
  const rows = slice.map(function (j) {
    const note = j.dismissed_reason || j.error || (j.partial ? t('jobs.partial') : '');
    const extraPill = j.is_stale_needs_input
      ? ' <span class="pill">' + esc(t('jobs.staleTag')) + '</span>'
      : (j.resumed_by ? ' <span class="pill">' + esc(t('jobs.resumedTag')) + '</span>' : '');
    const cancelBtn = (j.status === 'working' || j.status === 'starting')
      ? '<button class="btn-sm danger" type="button" data-act="cancel-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.cancel')) + '</button>'
      : (_jobActionableNeedsInput(j)
          ? '<button class="btn-sm" type="button" data-act="dismiss-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.dismiss')) + '</button>'
          : '');
    return '<tr class="row-click" tabindex="0" data-act="open-job" data-job-id="' + esc(j.job_id) + '">' +
      '<td class="mono nowrap">' + esc(j.job_id) + '</td>' +
      '<td><span class="pill st-' + esc(j.status) + '">' + esc(statusLabel(j.status)) + '</span>' + extraPill + '</td>' +
      '<td><span class="pill">' + esc(j.scene || '-') + '</span></td>' +
      '<td class="mono num nowrap">' + esc(j.pid || '-') + '</td>' +
      '<td class="muted msg-cell" title="' + esc(note) + '">' + esc(note || '-') + '</td>' +
      '<td><div class="controls"><button class="btn-sm" type="button" data-act="open-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.brief')) + '</button>' + cancelBtn + '</div></td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr>' +
    sortThHtml('jobs', 'id', t('jobs.jobId')) +
    sortThHtml('jobs', 'status', t('jobs.status')) +
    sortThHtml('jobs', 'scene', t('jobs.scene')) +
    sortThHtml('jobs', 'pid', t('jobs.pid')) +
    '<th>' + esc(t('jobs.note')) + '</th><th>' + esc(t('jobs.actions')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
  _renderPager('activityPager', 'jobs', list.length, pages.jobs, 0);
}

async function dismissJobUi(id, btn) {
  if (!id) return;
  if (btn) btn.disabled = true;
  refreshSeq++;
  try {
    const res = await api('/api/jobs/' + encodeURIComponent(id) + '/dismiss', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: 'dismissed from Web UI' })
    });
    if (!res || res.error) { showToast((res && res.error) || t('toast.actionFailed'), 'err'); }
    else {
      showToast(t('jobs.dismissedToast'), 'ok');
      if (drawerState && drawerState.kind === 'job' && drawerState.data && drawerState.data.job_id === id) {
        closeDrawer();
      }
    }
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function dismissStaleJobsUi(btn) {
  if (btn) btn.disabled = true;
  refreshSeq++;
  try {
    const res = await api('/api/jobs/dismiss-stale', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    });
    if (!res || !res.ok) { showToast((res && res.error) || t('toast.actionFailed'), 'err'); }
    else { showToast(t('jobs.staleDismissedToast', { count: Number(res.count || 0) }), 'ok'); }
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function cancelJob(id, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/jobs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' });
    if (!res || res.error) { showToast(t('toast.actionFailed'), 'err'); }
    else { showToast(t('toast.jobCancelled'), 'ok'); }
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderChains(force) {
  const body = document.getElementById('eventsBody');
  const q = (state.q || '').toLowerCase();
  const rawChains = ((snap && snap.attribution) || {}).task_chains || [];
  const chains = _sortRows(
    rawChains.filter(function (c) {
      if (state.repo && c.cwd_name !== state.repo) return false;
      if (state.scene && (c.stages || []).indexOf(state.scene) < 0) return false;
      if (q) {
        const hay = [c.chain_id, c.cwd_name].concat(c.stages || []).join(' ').toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    }),
    'chains',
    {
      id: function (c) { return String(c.chain_id || ''); },
      repo: function (c) { return String(c.cwd_name || ''); },
      steps: function (c) { return Number(c.steps_count || 0); },
      dur: function (c) { return Number(c.total_duration_ms || 0); },
      shielded: function (c) { return Number(c.total_shielded_tokens || 0); },
      cost: function (c) { return Number(c.total_cost_usd || 0); }
    }
  );
  filteredChains = chains;
  const totalPages = Math.max(1, Math.ceil(chains.length / PAGE_SIZE));
  if (pages.chains > totalPages) pages.chains = totalPages;
  if (pages.chains < 1) pages.chains = 1;
  const offset = (pages.chains - 1) * PAGE_SIZE;
  const pageChains = chains.slice(offset, offset + PAGE_SIZE);
  const cSig = pageChains.map(function (c) { return [c.chain_id, c.steps_count, c.total_duration_ms, c.total_cost_usd]; });
  if (!_changed('chains_tbl', { lang: lang, p: pages.chains, q: q, repo: state.repo, sc: state.scene, sort: sortState.chains || null, n: chains.length, rows: cSig }) && !force) return;
  const efBar = document.getElementById('eventsFilterBar');
  if (efBar && timelineMode === 'chains') {
    efBar.classList.toggle('tab-hidden', !rawChains.length && !q && !state.repo && !state.scene);
  }
  if (!chains.length) {
    const emptyKey = (q || state.repo || state.scene) && rawChains.length ? 'chains.noMatch' : 'audit.chainsEmpty';
    body.innerHTML = '<div class="empty">' + esc(t(emptyKey)) + '</div>';
    _renderPager('activityPager', 'chains', 0, 1, 0);
    return;
  }
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = ((snap && snap.stats) || {}).brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const rows = pageChains.map(function (c, i) {
    const gIdx = offset + i;
    const flow = (c.stages || []).map(function (s) { return '<span class="pill">' + esc(s) + '</span>'; }).join('<span class="chain-arrow">→</span>');
    const flags = (c.stall_steps ? '<span class="pill st-stall_detected">' + esc(t('funnel.stall')) + ': ' + c.stall_steps + '</span>' : '') +
      (c.low_roi_steps ? '<span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + ': ' + c.low_roi_steps + '</span>' : '');
    const costTxt = isQuotaFirst ? (fmtTok(c.total_shielded_tokens) + ' ' + t('funnel.shielded')) : fmtUsd(c.total_cost_usd);
    return '<tr class="row-click" tabindex="0" data-act="open-chain" data-cidx="' + gIdx + '">' +
      '<td class="mono nowrap">' + esc(c.chain_id) + '</td>' +
      '<td class="trunc-cell" title="' + esc(c.cwd_name || '-') + '">' + esc(c.cwd_name || '-') + '</td>' +
      '<td><div class="chain-flow">' + flow + flags + '</div></td>' +
      '<td class="mono num nowrap">' + (c.steps_count || 0) + '</td>' +
      '<td class="mono num nowrap">' + fmtMs(c.total_duration_ms) + '</td>' +
      '<td class="mono num nowrap">' + fmtTok(c.total_tokens) + ' · ' + fmtTok(c.total_shielded_tokens) + '</td>' +
      '<td class="mono num nowrap">' + esc(costTxt) + '</td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr>' +
    sortThHtml('chains', 'id', t('audit.chainId')) +
    sortThHtml('chains', 'repo', t('audit.repo')) +
    '<th>' + esc(t('audit.chainStages')) + '</th>' +
    sortThHtml('chains', 'steps', t('audit.chainSteps')) +
    sortThHtml('chains', 'dur', t('drawer.duration')) +
    sortThHtml('chains', 'shielded', t('audit.cacheShielded')) +
    sortThHtml('chains', 'cost', t('audit.cost')) +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
  _renderPager('activityPager', 'chains', chains.length, pages.chains, 0);
}

function openChainRow(el) {
  const i = Number(el.dataset.cidx);
  const c = filteredChains[i];
  if (!c) return;
  drawerState = { kind: 'chain', data: c };
  showDrawer();
}

function renderEvents(force) {
  const q = (state.q || '').toLowerCase();
  const rawEvs = (snap && snap.events) || [];
  const evs = _sortRows(
    rawEvs.filter(function (e) {
      if (state.repo && e.cwd_name !== state.repo) return false;
      if (state.scene && e.scene !== state.scene) return false;
      if (state.backend && e.backend !== state.backend) return false;
      if (state.outcome === '__guardrail__') {
        if (e.event !== 'guardrail') return false;
      } else if (state.outcome && e.outcome !== state.outcome) {
        return false;
      }
      if (q) {
        const hay = [e.cwd_name, e.scene, e.backend, e.model, e.outcome, e.event, e.message, e.error].join(' ').toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    }),
    'events',
    {
      time: function (e) { return Number(e.ts || 0); },
      repo: function (e) { return String(e.cwd_name || ''); },
      scene: function (e) { return String(e.scene || ''); },
      model: function (e) { return String((e.backend || '') + '/' + (e.model || '')); },
      outcome: function (e) { return String(e.outcome || ''); },
      dur: function (e) { return Number(e.duration_ms || 0); },
      shielded: function (e) { return Number(e.shielded_tokens || 0); },
      cost: function (e) { return Number(e.worker_cost_usd || 0); }
    },
    'time',
    'desc'
  );
  filteredEvents = evs;
  const totalPages = Math.max(1, Math.ceil(evs.length / PAGE_SIZE));
  if (pages.events > totalPages) pages.events = totalPages;
  if (pages.events < 1) pages.events = 1;

  const offset = (pages.events - 1) * PAGE_SIZE;
  const pageEvs = filteredEvents.slice(offset, offset + PAGE_SIZE);
  const eSig = pageEvs.map(function (e) { return [e.ts, e.outcome, e.duration_ms, e.message || '']; });
  if (!_changed('events_tbl', { lang: lang, p: pages.events, sort: sortState.events || null, st: [state.repo, state.scene, state.backend, state.outcome, q], n: evs.length, rows: eSig }) && !force) return;
  const body = document.getElementById('eventsBody');
  const totalWindow = Number((snap && snap.total_events != null) ? snap.total_events : rawEvs.length);
  const hasFilters = !!(state.repo || state.scene || state.backend || state.outcome || q);
  if (!filteredEvents.length) {
    body.innerHTML = '<div class="empty">' + esc(t('audit.empty')) + '</div>';
    _renderPager('activityPager', 'events', 0, 1, 0);
    return;
  }
  const rows = pageEvs.map(function (e, i) {
    const gIdx = offset + i;
    const tok = e.worker_tokens || {};
    const denom = (tok.input || 0) + (tok.cache_read || 0) + (tok.cache_write || 0);
    const cachePct = clampPct(e.cache_hit_pct != null ? e.cache_hit_pct : (denom ? ((tok.cache_read || 0) / denom) * 100 : 0));
    const msg = e.message || '';
    const isSoftGuard = e.outcome === 'blocked' || e.outcome === 'guardrail';
    const isHardErr = e.outcome === 'failed' || e.outcome === 'error' || e.outcome === 'timeout' || e.outcome === 'read_only_violation' || e.outcome === 'circuit_breaker_tripped' || e.outcome === 'config_error';
    const msgTone = isHardErr ? 'err' : (isSoftGuard ? 'warn' : 'muted');
    const msgCell = msg
      ? '<td class="msg-cell ' + msgTone + '" title="' + esc(msg) + '">' + esc(trunc(msg, 60)) + '</td>'
      : '<td class="muted">-</td>';
    const preExecBlock = e.outcome === 'circuit_breaker_tripped' || e.outcome === 'config_error' || e.outcome === 'max_rounds_exceeded';
    const isUnmetered = e.event === 'run' && (e.metered === false || (e.metered === undefined && !preExecBlock && !(Number(tok.total) > 0) && !(Number(e.worker_cost_usd) > 0)));
    const wastedRow = Number(e.wasted_usd || 0);
    const isNative = e.execution_mode === 'host_native' || String(e.backend || '').indexOf('native:') === 0;
    const wBill = e.worker_billing || (isNative ? 'subscription' : '');
    const billTag = (wBill === 'subscription' || wBill === 'free') ? ('<span class="pill">' + esc(billingLabel(wBill)) + '</span>') : '';
    const costVal = Number(e.worker_cost_usd || 0);
    const costInner = isUnmetered
      ? (billTag + '<span class="pill st-unmetered">' + esc(t('kpi.unmetered')) + '</span>')
      : (billTag && costVal === 0 && wastedRow === 0
        ? billTag
        : (billTag + '<span class="nowrap">' + fmtUsd(e.worker_cost_usd) + (wastedRow > 0 ? ' <span class="warn" title="' + esc(t('kpi.wasted')) + '">(' + esc(t('kpi.wasted')) + ')</span>' : '') + '</span>'));
    const nativePill = isNative ? '<span class="pill st-working">' + esc(t('kpi.native')) + '</span>' : '';
    const lowRoiPill = e.low_roi ? '<span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + '</span>' : '';
    const bmText = (e.backend || '-') + ' / ' + (e.model || '-');
    const fbMap = (snap && snap.feedback_applied) || {};
    const votes = (e.run_id && fbMap[e.run_id]) || [];
    const voteBadge = votes.map(function (v) { return '<span class="pill ' + (v === 'up' ? 'band-trusted' : 'band-degraded') + '">' + icoHtml(v === 'up' ? 'thumb-up' : 'thumb-down', 'ao-ico-sm') + '</span>'; }).join('');
    const msgCellTagged = msg
      ? '<td class="msg-cell ' + msgTone + '" data-label="' + esc(t('audit.message')) + '" title="' + esc(msg) + '">' + esc(trunc(msg, 60)) + '</td>'
      : '<td class="muted" data-label="' + esc(t('audit.message')) + '">-</td>';
    return '<tr class="row-click" tabindex="0" data-act="open-event" data-idx="' + gIdx + '">' +
      '<td class="mono num muted nowrap" data-label="' + esc(t('audit.time')) + '" title="' + esc(e.ts_iso || '') + '">' + esc(fmtLocalTs(e)) + '</td>' +
      '<td class="trunc-cell" data-label="' + esc(t('audit.repo')) + '" title="' + esc(e.cwd_name || '-') + '">' + esc(e.cwd_name || '-') + '</td>' +
      '<td data-label="' + esc(t('audit.scene')) + '"><div class="pill-group nowrap"><span class="pill">' + esc(e.scene || '-') + '</span>' + nativePill + '</div></td>' +
      '<td class="mono trunc-cell" data-label="' + esc(t('audit.backendModel')) + '" title="' + esc(bmText) + '">' + esc(bmText) + '</td>' +
      '<td data-label="' + esc(t('audit.outcome')) + '"><div class="pill-group nowrap"><span class="pill st-' + esc(e.outcome) + '">' + esc(statusLabel(e.outcome)) + '</span>' + lowRoiPill + voteBadge + '</div></td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('audit.durTurns')) + '">' + (Number(e.turns) > 0 ? (fmtMs(e.duration_ms) + ' · T' + Number(e.turns)) : fmtMs(e.duration_ms)) + '</td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('audit.cacheShielded')) + '">' + cachePct.toFixed(1) + '% · ' + fmtTok(e.shielded_tokens) + '</td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('audit.cost')) + '"><div class="pill-group nowrap">' + costInner + '</div></td>' +
      msgCellTagged +
      '</tr>';
  }).join('');
  body.innerHTML = '<table class="mobile-cards"><thead><tr>' +
    sortThHtml('events', 'time', t('audit.time'), 'time', 'desc') +
    sortThHtml('events', 'repo', t('audit.repo'), 'time', 'desc') +
    sortThHtml('events', 'scene', t('audit.scene'), 'time', 'desc') +
    sortThHtml('events', 'model', t('audit.backendModel'), 'time', 'desc') +
    sortThHtml('events', 'outcome', t('audit.outcome'), 'time', 'desc') +
    sortThHtml('events', 'dur', t('audit.durTurns'), 'time', 'desc') +
    sortThHtml('events', 'shielded', t('audit.cacheShielded'), 'time', 'desc') +
    sortThHtml('events', 'cost', t('audit.cost'), 'time', 'desc') +
    '<th>' + esc(t('audit.message')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
  _renderPager('activityPager', 'events', filteredEvents.length, pages.events, hasFilters ? 0 : totalWindow);
}

function openEventRow(el) {
  const i = Number(el.dataset.idx);
  const e = filteredEvents[i];
  if (!e) return;
  drawerState = { kind: 'event', data: e };
  showDrawer();
}

function openRecentRow(el) {
  const i = Number(el.dataset.ridx);
  const e = ((snap && snap.events) || [])[i];
  if (!e) return;
  drawerState = { kind: 'event', data: e };
  showDrawer();
}

async function openJobDetail(id) {
  let data = null;
  try { data = await api('/api/jobs/' + encodeURIComponent(id)); } catch (err) { data = { error: String(err) }; }
  drawerState = { kind: 'job', data: data || {} };
  showDrawer();
}

async function openTrace(name) {
  if (!name) return;
  selectedTraceName = name;
  let data = null;
  try { data = await api('/api/trace?name=' + encodeURIComponent(name)); } catch (err) { data = { name: name, error: String(err) }; }
  drawerState = { kind: 'trace', data: data || {} };
  showDrawer();
}
function onTracePick(name) { if (name) openTrace(name); }

function showDrawer() {
  closeAllMenus();
  hideTooltip();
  lastFocusedEl = document.activeElement;
  const dr = document.getElementById('detail-drawer');
  dr.classList.add('open');
  dr.setAttribute('aria-hidden', 'false');
  dr.setAttribute('aria-modal', 'true');
  document.getElementById('drawer-backdrop').classList.add('open');
  renderDrawer();
  const cb = document.getElementById('drawer-close');
  if (cb && cb.focus) cb.focus();
}
function closeDrawer() {
  const dr = document.getElementById('detail-drawer');
  if (!dr || !dr.classList.contains('open')) return;
  dr.classList.remove('open');
  dr.setAttribute('aria-hidden', 'true');
  dr.setAttribute('aria-modal', 'false');
  document.getElementById('drawer-backdrop').classList.remove('open');
  if (lastFocusedEl && typeof lastFocusedEl.focus === 'function') {
    try { lastFocusedEl.focus(); } catch (e) {}
  }
  lastFocusedEl = null;
}

function kv(k, v) {
  return '<div class="kv"><span class="k">' + esc(k) + '</span><span class="v">' + esc(v) + '</span></div>';
}
function turnBars(items) {
  if (!items || !items.length) return '';
  const vals = items.map(function (b) { return Number(b.ms) || 0; });
  const max = Math.max.apply(null, [1].concat(vals));
  const avg = vals.reduce(function (a, b) { return a + b; }, 0) / vals.length;
  const meta = '<div class="turn-bars-meta">' + esc(t('drawer.turnSummary', { count: items.length, avg: fmtMs(avg), max: fmtMs(max) })) + '</div>';
  return meta + '<div class="turn-bars">' + items.map(function (b) {
    const h = Math.max(8, Math.round(((Number(b.ms) || 0) / max) * 100));
    return '<div class="tbar" style="height:' + h + '%" title="' + esc(b.turn) + ': ' + esc(fmtMs(b.ms)) + '"></div>';
  }).join('') + '</div>';
}
function codeBoxHtml(titleText, copyText, copyLabelKey) {
  const lbl = t(copyLabelKey || 'plugins.copy');
  return '<div class="code-box"><div class="code-box-head"><span class="mono">' + esc(titleText) + '</span>' +
    '<button type="button" class="btn-sm" data-act="copy-text" data-copy-text="' + esc(copyText) + '" data-orig-label="' + esc(lbl) + '">' + esc(lbl) + '</button>' +
    '</div><pre class="mono">' + esc(copyText) + '</pre></div>';
}
function eventDetailHtml(e) {
  const wt = e.worker_tokens || {};
  const denom = (wt.input || 0) + (wt.cache_read || 0) + (wt.cache_write || 0);
  const cache = clampPct(e.cache_hit_pct != null ? e.cache_hit_pct : (denom ? ((wt.cache_read || 0) / denom) * 100 : 0));
  const ts = e.ts_iso || (e.ts ? new Date(e.ts * 1000).toLocaleString() : '-');
  const msg = e.message || '';
  const guard = (e.event === 'guardrail' || !!msg)
    ? '<div class="guard-block"><div class="guard-title">' + esc(t('drawer.guardrail')) + '</div><div class="guard-msg">' + esc(msg || e.event || '') + '</div></div>'
    : '';
  const rawJson = JSON.stringify(e, null, 2);
  const fbMap = (snap && snap.feedback_applied) || {};
  const votes = (e.run_id && fbMap[e.run_id]) || [];
  const upCls = votes.indexOf('up') !== -1 ? ' voted-up' : '';
  const downCls = votes.indexOf('down') !== -1 ? ' voted-down' : '';
  const fbBar = e.run_id
    ? '<div class="fb-bar"><span>' + esc(t('feedback.prompt')) + '</span><div class="controls">' +
      '<button type="button" class="fb-btn' + upCls + '" data-act="vote-feedback" data-dir="up" data-run-id="' + esc(e.run_id) + '" data-target-key="' + esc(e.target_key || '') + '" data-scene="' + esc(e.scene || '') + '" data-gray="' + (e.is_gray ? '1' : '0') + '">' + icoHtml('thumb-up') + '<span>' + esc(t('feedback.up')) + '</span></button>' +
      '<button type="button" class="fb-btn' + downCls + '" data-act="vote-feedback" data-dir="down" data-run-id="' + esc(e.run_id) + '" data-target-key="' + esc(e.target_key || '') + '" data-scene="' + esc(e.scene || '') + '" data-gray="' + (e.is_gray ? '1' : '0') + '">' + icoHtml('thumb-down') + '<span>' + esc(t('feedback.down')) + '</span></button>' +
      '</div></div>'
    : '';
  const cacheTokTxt = fmtTok(wt.cache_read || 0) + ' / ' + fmtTok(wt.cache_write || 0);
  const obsTxt = e.resolved_model
    ? (e.resolved_model + (e.resolved_model_observable === false ? ' (' + t('models.opaque') + ')' : ''))
    : (e.resolved_model_observable === false ? t('models.opaque') : '');
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.eventDetail')) + '</div>' + fbBar + guard +
    '<div class="kv-list">' +
    kv(t('drawer.timestamp'), ts) +
    (e.run_id ? kv(t('drawer.runId'), e.run_id) : '') +
    kv(t('drawer.repo'), e.cwd_name || '-') +
    kv(t('drawer.scene'), e.scene || '-') +
    kv(t('drawer.backend'), e.backend || '-') +
    kv(t('drawer.model'), e.model || '-') +
    (e.thinking ? kv(t('drawer.thinking'), String(e.thinking)) : '') +
    (e.group_id ? kv(t('drawer.routeGroup'), 'group:' + e.group_id) : '') +
    (obsTxt ? kv(t('drawer.observable'), obsTxt) : '') +
    (e.is_gray ? kv(t('drawer.grayZone'), 'true') : '') +
    (e.target_key ? kv(t('drawer.targetKey'), e.target_key) : '') +
    kv(t('drawer.duration'), fmtMs(e.duration_ms)) +
    kv(t('drawer.turns'), String(e.turns || 0)) +
    kv(t('drawer.shielded'), fmtTok(e.shielded_tokens)) +
    kv(t('drawer.cost'), fmtUsd(e.worker_cost_usd)) +
    (Number(e.wasted_usd || 0) > 0 ? kv(t('drawer.wasted'), fmtUsd(e.wasted_usd)) : '') +
    kv(t('drawer.telemetry'), (e.metered === false ? t('drawer.unmetered') : t('drawer.metered'))) +
    kv(t('drawer.cacheHit'), cache.toFixed(1) + '%') +
    kv(t('drawer.cacheTokens'), cacheTokTxt) +
    kv(t('drawer.status'), statusLabel(e.outcome || '-')) +
    '</div><details class="raw-details"><summary>' + esc(t('drawer.rawJson')) + '</summary>' +
    codeBoxHtml('event.json', rawJson, 'drawer.copyJson') + '</details>';
}
function jobDetailHtml(d) {
  const res = d.result || {};
  const text = res.brain_text || d.partial_text || d.error || '';
  const durs = Array.isArray(res.turn_durations_ms) ? res.turn_durations_ms : [];
  const bars = turnBars(durs.map(function (ms, i) { return { turn: 'T' + (i + 1), ms: ms }; }));
  const traceName = d.trace_path ? String(d.trace_path).split(/[\\/]/).pop() : '';
  const traceBtn = traceName
    ? '<button type="button" style="margin-top:8px;" data-act="open-trace" data-trace="' + esc(traceName) + '">' + esc(t('drawer.loadTrace')) + '</button>'
    : '<div class="muted" style="margin-top:8px;">' + esc(t('drawer.noTrace')) + '</div>';
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.jobDetail')) + ' · ' + esc(statusLabel(d.status || '-')) + '</div>' +
    codeBoxHtml(t('drawer.brief'), text || '-', 'drawer.copyBrief') +
    '<h3>' + esc(t('drawer.turnDurations')) + '</h3>' + (bars || '<div class="muted">-</div>') + traceBtn;
}
function traceDetailHtml(d) {
  const bars = turnBars(d.turn_bars || []);
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.traceCard')) + ' · ' + esc(d.name || '') + '</div>' + bars +
    codeBoxHtml(d.name || 'trace.md', d.content || d.error || '', 'drawer.copyTrace');
}
function chainDetailHtml(c) {
  const steps = Array.isArray(c.steps) ? c.steps : [];
  const rows = steps.map(function (s, idx) {
    return '<tr><td class="mono num">' + (idx + 1) + '</td>' +
      '<td><span class="pill">' + esc(s.scene || '-') + '</span></td>' +
      '<td class="mono">' + esc(s.backend || '-') + '/' + esc(s.model || '-') + '</td>' +
      '<td><span class="pill st-' + esc(s.outcome) + '">' + esc(statusLabel(s.outcome)) + '</span></td>' +
      '<td class="mono num nowrap">' + fmtMs(s.duration_ms) + '</td>' +
      '<td class="mono num nowrap">' + fmtTok(s.shielded_tokens) + '</td></tr>';
  }).join('');
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.chainDetail')) + ' · ' + esc(c.chain_id || '-') + '</div>' +
    '<div class="kv-list">' +
    kv(t('drawer.repo'), c.cwd_name || '-') +
    kv(t('audit.chainSteps'), String(c.steps_count || steps.length)) +
    kv(t('drawer.duration'), fmtMs(c.total_duration_ms)) +
    kv(t('drawer.shielded'), fmtTok(c.total_shielded_tokens)) +
    kv(t('drawer.cost'), fmtUsd(c.total_cost_usd)) +
    '</div><h3>' + esc(t('drawer.chainStages')) + '</h3>' +
    '<table><thead><tr><th>#</th><th>' + esc(t('audit.scene')) + '</th><th>' + esc(t('audit.backendModel')) + '</th><th>' + esc(t('audit.outcome')) + '</th><th>' + esc(t('drawer.duration')) + '</th><th>' + esc(t('drawer.shielded')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function _el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}

function _appendInlineCode(parent, rawText) {
  const parts = String(rawText || '').split(/`([^`]+)`/g);
  for (let i = 0; i < parts.length; i++) {
    if (i % 2 === 1) parent.appendChild(_el('code', 'inline-code', parts[i]));
    else if (parts[i]) parent.appendChild(document.createTextNode(parts[i]));
  }
}

function _buildChevronSvg() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 12 12');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(ns, 'path');
  p.setAttribute('d', 'M2.5 4.25L6 7.75L9.5 4.25');
  p.setAttribute('stroke-linecap', 'round');
  p.setAttribute('stroke-linejoin', 'round');
  svg.appendChild(p);
  return svg;
}

function _buildCustomSelect(menuId, fallbackLabel, options, selectedVal, itemAct, alignRight) {
  const wrap = _el('div', 'ao-select' + (alignRight ? ' align-right' : '') + (openMenuId === menuId ? ' open' : ''));
  wrap.dataset.menuId = menuId;

  const matched = options.find(function (o) { return o.value === selectedVal && selectedVal !== ''; });
  const trig = _el('button', 'ao-select-trigger' + (matched ? ' has-val' : ''));
  trig.type = 'button';
  trig.setAttribute('aria-haspopup', 'listbox');
  trig.setAttribute('aria-expanded', openMenuId === menuId ? 'true' : 'false');
  trig.dataset.act = 'toggle-menu';
  trig.dataset.menuId = menuId;
  trig.appendChild(_el('span', 'ao-select-label', matched ? matched.label : fallbackLabel));
  const caret = _el('span', 'ao-select-caret');
  caret.appendChild(_buildChevronSvg());
  trig.appendChild(caret);
  wrap.appendChild(trig);

  const menu = _el('div', 'ao-menu');
  menu.setAttribute('role', 'listbox');
  if (!options.length) {
    menu.appendChild(_el('div', 'ao-opt-empty', t('audit.noTraces')));
  } else {
    options.forEach(function (opt) {
      const isSel = opt.value === selectedVal && (opt.value !== '' || itemAct === 'select-filter');
      const b = _el('button', 'ao-opt' + (isSel ? ' selected' : ''));
      b.type = 'button';
      b.setAttribute('role', 'option');
      b.setAttribute('aria-selected', isSel ? 'true' : 'false');
      b.dataset.act = itemAct;
      b.dataset.menuId = menuId;
      b.dataset.val = opt.value;
      b.appendChild(_el('span', 'ao-opt-text', opt.label));
      if (isSel) {
        const ck = _el('span', 'ao-opt-check');
        ck.appendChild(icoEl('check', 'ao-ico-sm'));
        b.appendChild(ck);
      }
      menu.appendChild(b);
    });
  }
  wrap.appendChild(menu);
  return wrap;
}

function showToast(msg, kind) {
  const el = document.getElementById('ao-toast');
  if (!el) return;
  el.textContent = String(msg || '');
  el.className = 'toast show' + (kind === 'ok' ? ' ok' : (kind === 'err' ? ' err' : ''));
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(function () { el.classList.remove('show'); }, 2600);
}

function _buildSwitchBtn(enabled, act, datasetMap) {
  const btn = _el('button', 'switch-btn' + (enabled ? ' is-on' : ''));
  btn.type = 'button';
  btn.setAttribute('role', 'switch');
  btn.setAttribute('aria-checked', enabled ? 'true' : 'false');
  btn.dataset.act = act;
  Object.keys(datasetMap || {}).forEach(function (k) { btn.dataset[k] = datasetMap[k]; });
  const track = _el('span', 'switch-track');
  track.appendChild(_el('span', 'switch-knob'));
  btn.appendChild(track);
  btn.appendChild(_el('span', '', enabled ? t('plugins.enable') : t('plugins.disable')));
  return btn;
}

function _pluginDisplayName(p) {
  const n = p && p.name;
  if (n && typeof n === 'object') {
    if (lang === 'zh' && n.zh) return String(n.zh);
    if (n.en) return String(n.en);
  }
  return String((p && p.id) || '-');
}

function _pluginSummary(p) {
  const s = p && p.summary;
  if (s && typeof s === 'object') {
    if (lang === 'zh' && s.zh) return String(s.zh);
    if (s.en) return String(s.en);
  }
  return '';
}

function _pluginBreakingText(p) {
  const bn = p && p.breaking_notes;
  if (!bn) return '';
  if (typeof bn === 'string') return bn;
  if (typeof bn === 'object') return String(bn[lang] || bn.en || bn.zh || '');
  return '';
}

function renderPluginDrawer(box, p) {
  box.textContent = '';
  box.appendChild(_el('div', 'drawer-sub mono muted', t('plugins.drawerTitle') + ' · ' + (p.id || '-')));

  if (p.update_available && !p.is_dev && !p.is_local_dir) {
    const updCard = _el('div', 'plugin-banner');
    updCard.style.marginBottom = '12px';
    updCard.style.display = 'flex';
    updCard.style.flexDirection = 'column';
    updCard.style.gap = '8px';
    const updHead = _el('div', '');
    updHead.style.display = 'flex';
    updHead.style.alignItems = 'center';
    updHead.style.justifyContent = 'space-between';
    updHead.style.gap = '8px';
    updHead.appendChild(_el('strong', '', t('plugins.drawerUpdateTitle') + ': ' + (p.version || '-') + ' → ' + (p.latest_version || '-')));
    if (p.release_notes_url && String(p.release_notes_url).startsWith('https://github.com/')) {
      const rnLink = _el('a', 'ext-link', t('plugins.releaseNotes'));
      rnLink.href = String(p.release_notes_url);
      rnLink.target = '_blank';
      rnLink.rel = 'noopener noreferrer';
      updHead.appendChild(rnLink);
    }
    updCard.appendChild(updHead);

    const escs = Array.isArray(p.escalation_reasons) ? p.escalation_reasons : [];
    if (escs.length) {
      updCard.appendChild(_el('div', '', t('plugins.drawerEscalations') + ':'));
      const ul = _el('ul', 'mono');
      ul.style.margin = '0';
      ul.style.paddingLeft = '18px';
      escs.forEach(function (r) { ul.appendChild(_el('li', '', String(r))); });
      updCard.appendChild(ul);
    }
    const bNote = _pluginBreakingText(p);
    const am = p.auth_migration && typeof p.auth_migration === 'object' ? p.auth_migration : null;
    if (p.breaking || bNote || am) {
      updCard.appendChild(_el('div', '', t('plugins.drawerBreaking') + ':'));
      if (bNote) updCard.appendChild(_el('div', 'muted', bNote));
      if (am && (am.from || am.to)) {
        updCard.appendChild(_el('div', 'mono muted', 'auth_migration: ' + (am.from || '?') + ' → ' + (am.to || '?')));
      }
    }

    if (p.safe_to_auto_update) {
      updCard.appendChild(_el('div', 'muted', t('plugins.drawerSafeNote')));
      const uBtn = _el('button', 'btn-sm btn-primary', t('plugins.updateOne') + ' (' + (p.latest_version || '') + ')');
      uBtn.type = 'button';
      uBtn.dataset.act = 'update-plugin';
      uBtn.dataset.pluginId = p.id;
      updCard.appendChild(uBtn);
    } else {
      updCard.appendChild(_el('div', 'muted', t('plugins.drawerReviewNote')));
      const uCmd = p.cli_update_cmd || ('offload.py plugin update ' + p.id + ' --yes');
      const ucb = _el('div', 'code-box');
      const uch = _el('div', 'code-box-head');
      uch.appendChild(_el('span', 'mono', 'CLI'));
      const ucpBtn = _el('button', 'btn-sm', t('plugins.copy'));
      ucpBtn.type = 'button';
      ucpBtn.dataset.act = 'copy-text';
      ucpBtn.dataset.copyText = uCmd;
      ucpBtn.dataset.origLabel = t('plugins.copy');
      uch.appendChild(ucpBtn);
      ucb.appendChild(uch);
      ucb.appendChild(_el('pre', 'mono', uCmd));
      updCard.appendChild(ucb);
    }
    box.appendChild(updCard);
  }

  if (p.origin !== 'builtin') {
    const ctrlRow = _el('div', '');
    ctrlRow.style.display = 'flex';
    ctrlRow.style.flexWrap = 'wrap';
    ctrlRow.style.gap = '8px';
    ctrlRow.style.marginBottom = '10px';
    const pinBtn = _el('button', 'btn-sm', p.pinned ? t('plugins.unpin') : t('plugins.pin'));
    pinBtn.type = 'button';
    pinBtn.dataset.act = 'pin-plugin';
    pinBtn.dataset.pluginId = p.id;
    pinBtn.dataset.nextPin = p.pinned ? '0' : '1';
    ctrlRow.appendChild(pinBtn);
    if (p.rollback_available) {
      const rbBtn = _el('button', 'btn-sm', t('plugins.rollback', { ver: p.backup_version || '?' }));
      rbBtn.type = 'button';
      rbBtn.dataset.act = 'rollback-plugin';
      rbBtn.dataset.pluginId = p.id;
      ctrlRow.appendChild(rbBtn);
    }
    box.appendChild(ctrlRow);
    if (p.rollback_available) {
      box.appendChild(_el('div', 'muted', t('plugins.rollbackNote')));
    }
  }

  const kvWrap = _el('div', 'kv-list');
  const pairs = [
    [t('plugins.field.id'), p.id || '-'],
    [t('plugins.field.origin'), p.origin || '-'],
    [t('plugins.field.kind'), (p.kind || '-') + ' / ' + (p.subtype || '-')],
    [t('plugins.field.version'), p.version || '-'],
    [t('plugins.field.health'), statusLabel(p.health || 'ready')],
    [t('plugins.field.trustTier'), p.trust_tier || '-'],
    [t('plugins.field.transport'), p.transport_type || '-'],
    [t('plugins.field.sha256'), p.tree_sha256 || 'builtin'],
  ];
  if (p.health_detail) pairs.push([t('plugins.field.detail'), p.health_detail]);
  const rat = (p && p.ratings) || {};
  if (rat.average != null && Number(rat.count || 0) > 0) {
    pairs.push([t('plugins.colRating'), Number(rat.average).toFixed(1) + ' (' + Number(rat.count) + ')']);
  }
  pairs.forEach(function (pair) {
    const row = _el('div', 'kv');
    row.appendChild(_el('div', 'k', pair[0]));
    row.appendChild(_el('div', 'v', pair[1]));
    kvWrap.appendChild(row);
  });
  box.appendChild(kvWrap);

  const sumText = _pluginSummary(p);
  if (sumText) {
    box.appendChild(_el('p', 'muted', sumText));
  }

  box.appendChild(_el('h3', '', t('plugins.drawerPermissions')));
  box.appendChild(_el('pre', 'mono', JSON.stringify(p.permissions || {}, null, 2)));

  box.appendChild(_el('h3', '', t('plugins.drawerTelemetry')));
  if (p.local_score && p.local_score.score != null) {
    box.appendChild(_el('pre', 'mono', JSON.stringify(p.local_score, null, 2)));
  } else {
    const nsEl = _el('div', 'muted');
    _appendInlineCode(nsEl, t('plugins.drawerNoScore'));
    box.appendChild(nsEl);
  }

  box.appendChild(_el('h3', '', t('plugins.drawerCliTitle')));
  box.appendChild(_el('div', 'muted', t('plugins.drawerCliNote')));
  const cliLines = [p.cli_manage_cmd || ('offload.py plugin info ' + p.id)];
  if (p.cli_remove_cmd) cliLines.push(p.cli_remove_cmd, p.cli_remove_cmd + ' --purge-data');
  if (rat.ratings_ref && String(rat.ratings_ref).startsWith('https://github.com/')) {
    const rLink = _el('a', 'ext-link', t('plugins.rateLink'));
    rLink.href = String(rat.ratings_ref);
    rLink.target = '_blank';
    rLink.rel = 'noopener noreferrer';
    rLink.style.display = 'inline-block';
    rLink.style.marginBottom = '10px';
    box.appendChild(rLink);
  }
  const cb = _el('div', 'code-box');
  const ch = _el('div', 'code-box-head');
  ch.appendChild(_el('span', 'mono', 'CLI'));
  const cpBtn = _el('button', 'btn-sm', t('plugins.copy'));
  cpBtn.type = 'button';
  cpBtn.dataset.act = 'copy-text';
  cpBtn.dataset.copyText = cliLines[0];
  cpBtn.dataset.origLabel = t('plugins.copy');
  ch.appendChild(cpBtn);
  cb.appendChild(ch);
  cb.appendChild(_el('pre', 'mono', cliLines.join('\n')));
  box.appendChild(cb);
}

function renderCliGuideDrawer(box) {
  box.textContent = '';
  box.appendChild(_el('div', 'drawer-sub mono muted', t('plugins.drawerCliTitle')));
  box.appendChild(_el('p', 'muted', t('plugins.drawerCliNote')));
  const cmds = [
    'offload.py plugin refresh',
    'offload.py plugin search --billing free-quota',
    'offload.py plugin add <registry-id | ./local-dir>',
    'offload.py plugin dump',
  ].join('\n');
  const cb = _el('div', 'code-box');
  const ch = _el('div', 'code-box-head');
  ch.appendChild(_el('span', 'mono', 'CLI'));
  const cpBtn = _el('button', 'btn-sm', t('plugins.copy'));
  cpBtn.type = 'button';
  cpBtn.dataset.act = 'copy-text';
  cpBtn.dataset.copyText = cmds;
  cpBtn.dataset.origLabel = t('plugins.copy');
  ch.appendChild(cpBtn);
  cb.appendChild(ch);
  cb.appendChild(_el('pre', 'mono', cmds));
  box.appendChild(cb);
}

function openPluginDetail(pid) {
  const pc = (snap && snap.plugins_center) || {};
  const list = Array.isArray(pc.plugins) ? pc.plugins : [];
  const found = list.find(function (x) { return x.id === pid; });
  if (!found) return;
  drawerState = { kind: 'plugin', data: found };
  showDrawer();
}

function openCliGuide() {
  drawerState = { kind: 'cli_guide', data: {} };
  showDrawer();
}

let pluginActionBusy = false;

function _syncOpenPluginDrawer() {
  if (!drawerState || drawerState.kind !== 'plugin' || !drawerState.data) return;
  const pc = (snap && snap.plugins_center) || {};
  const list = Array.isArray(pc.plugins) ? pc.plugins : [];
  const updated = list.find(function (x) { return x.id === drawerState.data.id; });
  if (updated) {
    drawerState = { kind: 'plugin', data: updated };
    renderDrawer();
  }
}

function _renderPostUpdateAuthNotice(items) {
  const el = document.getElementById('pluginsAuthNotice');
  if (!el) return;
  if (!Array.isArray(items) || !items.length) {
    el.textContent = '';
    el.classList.add('tab-hidden');
    return;
  }
  const ids = items.map(function (x) { return String(x.id || ''); }).filter(Boolean);
  el.textContent = '';
  el.classList.remove('tab-hidden');
  el.appendChild(_el('span', '', t('plugins.authMigrationBanner', { ids: ids.join(', ') })));
}

async function checkPluginUpdatesUi(btn) {
  if (pluginActionBusy) return;
  pluginActionBusy = true;
  const origLabel = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = t('plugins.checking'); }
  try {
    const res = await api('/api/plugins/check-updates', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh: true }),
    });
    if (!res || !res.ok) {
      showToast(String((res && res.error) || t('toast.actionFailed')), 'err');
      return;
    }
    const cnt = Number(res.updates_available || 0);
    showToast(cnt > 0 ? t('plugins.checkedFound', { n: cnt }) : t('plugins.checkedUpToDate'), 'ok');
    _clearSigs();
    await refresh(false);
    _syncOpenPluginDrawer();
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    pluginActionBusy = false;
    if (btn) { btn.disabled = false; btn.textContent = origLabel || t('plugins.checkNow'); }
  }
}

async function updatePluginUi(pid, btn) {
  if (pluginActionBusy) return;
  pluginActionBusy = true;
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  const origLabel = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = t('plugins.updating'); }
  try {
    const res = await api('/api/plugins/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(pid ? { id: pid } : {}),
    });
    const authList = (res && Array.isArray(res.post_update_auth)) ? res.post_update_auth : [];
    if (authList.length) _renderPostUpdateAuthNotice(authList);
    if (!res || (res.ok === false && res.error === 'cli_review_required')) {
      showToast(t('plugins.drawerReviewNote'), 'err');
      if (pid) openPluginDetail(pid);
      return;
    }
    if (!res.ok && !(res.updated && res.updated.length)) {
      const msg = String(res.error || ((res.errors && res.errors[0] && res.errors[0].error) || t('toast.actionFailed')));
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      showToast(msg, 'err');
      return;
    }
    const okCnt = Array.isArray(res.updated) ? res.updated.length : 0;
    const blkCnt = (Array.isArray(res.escalations_blocked) ? res.escalations_blocked.length : 0) +
      (Array.isArray(res.breaking_blocked) ? res.breaking_blocked.length : 0);
    if (blkCnt > 0) {
      showToast(t('plugins.updatePartial', { ok: okCnt, blocked: blkCnt }), 'ok');
    } else {
      showToast(t('plugins.updateSuccess', { n: okCnt }), 'ok');
    }
    _clearSigs();
    await refresh(false);
    _syncOpenPluginDrawer();
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    pluginActionBusy = false;
    if (btn) { btn.disabled = false; btn.textContent = origLabel || t('plugins.updateOne'); }
  }
}

async function pinPluginUi(pid, nextPin, btn) {
  if (pluginActionBusy) return;
  pluginActionBusy = true;
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/plugins/pin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: pid, pinned: !!nextPin }),
    });
    if (!res || !res.ok) {
      showToast(String((res && res.error) || t('toast.actionFailed')), 'err');
      return;
    }
    showToast(t('plugins.pinSaved'), 'ok');
    _clearSigs();
    await refresh(false);
    _syncOpenPluginDrawer();
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    pluginActionBusy = false;
    if (btn) btn.disabled = false;
  }
}

async function rollbackPluginUi(pid, btn) {
  if (pluginActionBusy) return;
  pluginActionBusy = true;
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/plugins/rollback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: pid }),
    });
    if (!res || !res.ok) {
      showToast(String((res && res.error) || t('toast.actionFailed')), 'err');
      return;
    }
    showToast(t('plugins.rollbackDone', { id: pid, ver: String(res.to_version || '?') }), 'ok');
    _clearSigs();
    await refresh(false);
    _syncOpenPluginDrawer();
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    pluginActionBusy = false;
    if (btn) btn.disabled = false;
  }
}

async function togglePluginState(pid, nextEnabled, btn) {
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/plugins/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: pid, enabled: !!nextEnabled }),
    });
    if (!res || !res.ok) {
      const msg = t('plugins.toggleBlocked') + ': ' + ((res && res.error) || 'error');
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      showToast(msg, 'err');
      return;
    }
    showToast(t('toast.pluginUpdated'), 'ok');
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _syncPresetUi(activePreset) {
  const sel = document.getElementById('pluginPreset');
  if (sel && activePreset) sel.value = activePreset;
  document.querySelectorAll('#presetSeg button[data-preset]').forEach(function (b) {
    const on = b.dataset.preset === activePreset;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

function requestPluginPreset(presetName) {
  const pc = (snap && snap.plugins_center) || {};
  if (!presetName || presetName === pc.preset) {
    cancelPluginPreset();
    return;
  }
  pendingPreset = presetName;
  _syncPresetUi(presetName);
  const bar = document.getElementById('presetConfirmBar');
  if (!bar) return;
  bar.textContent = '';
  bar.classList.remove('tab-hidden');
  bar.appendChild(_el('span', '', t('plugins.presetConfirm') + ': ' + t('plugins.preset.' + presetName) + ' (' + presetName + ')'));
  const ctrls = _el('div', 'controls');
  const okBtn = _el('button', 'btn-sm primary', t('plugins.presetConfirm'));
  okBtn.type = 'button';
  okBtn.dataset.act = 'confirm-preset';
  const cancelBtn = _el('button', 'btn-sm', t('plugins.presetCancel'));
  cancelBtn.type = 'button';
  cancelBtn.dataset.act = 'cancel-preset';
  ctrls.appendChild(okBtn);
  ctrls.appendChild(cancelBtn);
  bar.appendChild(ctrls);
}

function cancelPluginPreset() {
  pendingPreset = '';
  const bar = document.getElementById('presetConfirmBar');
  if (bar) { bar.textContent = ''; bar.classList.add('tab-hidden'); }
  const pc = (snap && snap.plugins_center) || {};
  if (pc.preset) _syncPresetUi(pc.preset);
}

async function confirmPluginPreset(btn) {
  const presetName = pendingPreset;
  if (!presetName) return;
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/plugins/preset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preset: presetName }),
    });
    if (!res || !res.ok) {
      const msg = String((res && res.error) || 'error');
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      showToast(msg, 'err');
      cancelPluginPreset();
      return;
    }
    pendingPreset = '';
    const bar = document.getElementById('presetConfirmBar');
    if (bar) { bar.textContent = ''; bar.classList.add('tab-hidden'); }
    showToast(t('toast.presetApplied'), 'ok');
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
    cancelPluginPreset();
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _pluginGlyphCode(p) {
  if (p.subtype === 'personal-agent') return 'PA';
  if (p.subtype === 'gateway-bridge') return 'BR';
  if (p.kind === 'connector') return 'CLI';
  if (p.kind === 'role') return 'RL';
  if (p.kind === 'host') return 'HS';
  return 'PK';
}

function _buildPluginTable(items, tableId) {
  const wrap = _el('div', 'table-scroll');
  const tbl = _el('table');
  const thead = _el('thead');
  const hr = _el('tr');
  const baseSorted = _sortRows(items, tableId, {
    name: function (p) { return _pluginDisplayName(p); },
    status: function (p) { return p.enabled ? 1 : 0; },
    health: function (p) { return String(p.health || 'ready'); }
  });
  const sorted = tableId === 'plugins_ext'
    ? baseSorted.slice().sort(function (a, b) {
        const ua = a.update_available ? 1 : 0;
        const ub = b.update_available ? 1 : 0;
        if (ua !== ub) return ub - ua;
        const sa = a.safe_to_auto_update ? 1 : 0;
        const sb = b.safe_to_auto_update ? 1 : 0;
        return sb - sa;
      })
    : baseSorted;
  hr.appendChild(_sortThEl(tableId, 'name', t('plugins.colName')));
  hr.appendChild(_sortThEl(tableId, 'status', t('plugins.colToggle')));
  hr.appendChild(_sortThEl(tableId, 'health', t('plugins.colHealth')));
  hr.appendChild(_el('th', '', t('plugins.colRating')));
  hr.appendChild(_el('th', '', t('plugins.colActions')));
  thead.appendChild(hr);
  tbl.appendChild(thead);

  const tbody = _el('tbody');
  sorted.forEach(function (p) {
    const tr = _el('tr');
    const tdName = _el('td');
    const idWrap = _el('div', 'plug-id-wrap');
    const gCode = _pluginGlyphCode(p);
    const glyph = _el('span', 'plug-glyph', gCode);
    glyph.dataset.g = gCode;
    idWrap.appendChild(glyph);
    const txtBox = _el('div', '');
    const titleRow = _el('div', '');
    titleRow.style.display = 'flex';
    titleRow.style.alignItems = 'center';
    titleRow.style.flexWrap = 'wrap';
    titleRow.style.gap = '6px';
    titleRow.appendChild(_el('span', '', _pluginDisplayName(p)));
    if (p.default_install && p.removable) {
      titleRow.appendChild(_el('span', 'pill', lang === 'zh' ? '默认可选' : 'Default Optional'));
    }
    if (p.is_dev || p.is_local_dir) {
      titleRow.appendChild(_el('span', 'pill', t('plugins.localDevBadge')));
    }
    if (p.pinned) {
      titleRow.appendChild(_el('span', 'pill', t('plugins.pinnedBadge')));
    }
    if (p.update_available) {
      titleRow.appendChild(_el('span', 'pill st-warn', t('plugins.updateAvailBadge', { ver: p.latest_version || '?' })));
      if (p.breaking) titleRow.appendChild(_el('span', 'pill st-yanked', t('plugins.breakingBadge')));
      if (Array.isArray(p.escalation_reasons) && p.escalation_reasons.length) {
        titleRow.appendChild(_el('span', 'pill st-yanked', t('plugins.escalationBadge')));
      }
    }
    txtBox.appendChild(titleRow);
    txtBox.appendChild(_el('div', 'muted mono', (p.id || '-') + ' · v' + (p.version || '-') + ' · ' + (p.kind || '-') + '/' + (p.subtype || '-') + ' · ' + (p.billing_hint || 'local-free') + ' · ' + (p.trust_tier || 'read')));
    idWrap.appendChild(txtBox);
    tdName.appendChild(idWrap);
    tr.appendChild(tdName);

    const tdToggle = _el('td');
    tdToggle.appendChild(_buildSwitchBtn(!!p.enabled, 'toggle-plugin', { pluginId: p.id, nextEnabled: p.enabled ? '0' : '1' }));
    tr.appendChild(tdToggle);

    const tdHealth = _el('td');
    const h = p.health || 'ready';
    const pill = _el('span', 'pill st-' + h, statusLabel(h));
    if (p.health_detail) pill.title = String(p.health_detail);
    tdHealth.appendChild(pill);
    tr.appendChild(tdHealth);

    const tdRat = _el('td');
    const r = (p && p.ratings) || {};
    if (r.average != null && Number(r.count || 0) > 0) {
      const rSpan = _el('span', 'pill');
      rSpan.style.display = 'inline-flex';
      rSpan.style.alignItems = 'center';
      rSpan.style.gap = '4px';
      rSpan.appendChild(icoEl('star', 'ao-ico-sm'));
      rSpan.appendChild(document.createTextNode(Number(r.average).toFixed(1) + ' (' + Number(r.count) + ')'));
      tdRat.appendChild(rSpan);
    } else {
      tdRat.appendChild(_el('span', 'muted', '—'));
    }
    tr.appendChild(tdRat);

    const tdAct = _el('td');
    const actRow = _el('div', '');
    actRow.style.display = 'inline-flex';
    actRow.style.flexWrap = 'wrap';
    actRow.style.gap = '6px';
    if (p.update_available && p.safe_to_auto_update) {
      const ubtn = _el('button', 'btn-sm btn-primary', t('plugins.updateOne'));
      ubtn.type = 'button';
      ubtn.dataset.act = 'update-plugin';
      ubtn.dataset.pluginId = p.id;
      actRow.appendChild(ubtn);
    } else if (p.update_available) {
      const rbtn = _el('button', 'btn-sm', t('plugins.reviewUpdate'));
      rbtn.type = 'button';
      rbtn.dataset.act = 'open-plugin';
      rbtn.dataset.pluginId = p.id;
      actRow.appendChild(rbtn);
    }
    const ibtn = _el('button', 'btn-sm', t('plugins.inspect'));
    ibtn.type = 'button';
    ibtn.dataset.act = 'open-plugin';
    ibtn.dataset.pluginId = p.id;
    actRow.appendChild(ibtn);
    tdAct.appendChild(actRow);
    tr.appendChild(tdAct);

    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  wrap.appendChild(tbl);
  return wrap;
}

function renderPlugins(force) {
  const pc = (snap && snap.plugins_center) || {};
  const banner = document.getElementById('pluginsBanner');
  const body = document.getElementById('pluginsBody');
  if (pc.preset && !pendingPreset) _syncPresetUi(pc.preset);

  const q = (state.pluginsQ || '').toLowerCase();
  const kindF = state.pluginsKind || '';
  const billF = state.pluginsBilling || '';
  const trustF = state.pluginsTrust || '';
  const allRaw = Array.isArray(pc.plugins) ? pc.plugins : [];

  // Build Filter Chips with live counts (computed over search-filtered items)
  const searchMatched = allRaw.filter(function (p) {
    if (!q) return true;
    const hay = [p.id, _pluginDisplayName(p), _pluginSummary(p), p.kind, p.subtype, p.origin, p.billing_hint, p.trust_tier].join(' ').toLowerCase();
    return hay.indexOf(q) >= 0;
  });
  const kindCounts = { '': searchMatched.length, connector: 0, role: 0, pack: 0, host: 0 };
  searchMatched.forEach(function (p) {
    if (kindCounts[p.kind] != null) kindCounts[p.kind]++;
  });

  const all = searchMatched.filter(function (p) {
    if (kindF && p.kind !== kindF) return false;
    if (billF && (p.billing_hint || 'local-free') !== billF) return false;
    if (trustF && (p.trust_tier || 'read') !== trustF) return false;
    return true;
  });
  const externals = all.filter(function (p) { return p.origin !== 'builtin'; });
  const builtins = all.filter(function (p) { return p.origin === 'builtin'; });
  const totalPages = Math.max(1, Math.ceil(builtins.length / PAGE_SIZE));
  if (pages.plugins > totalPages) pages.plugins = totalPages;
  if (pages.plugins < 1) pages.plugins = 1;

  const safeCnt = Number(pc.safe_updates || 0);
  const updAllBtn = document.getElementById('updateAllPluginsBtn');
  if (updAllBtn) {
    if (safeCnt > 0) {
      updAllBtn.textContent = t('plugins.updateAll', { n: safeCnt });
      updAllBtn.classList.remove('tab-hidden');
    } else {
      updAllBtn.classList.add('tab-hidden');
    }
  }

  if (!_changed('plugins', { lang: lang, preset: pc.preset, cache: pc.registry_cache, q: q, kind: kindF, bill: billF, trust: trustF, p: pages.plugins, counts: kindCounts, upd: pc.updates_available, safe: safeCnt, rows: all.map(function (x) { return [x.id, x.version, x.latest_version, x.enabled, x.health, x.update_available, x.safe_to_auto_update, x.breaking, (x.escalation_reasons || []).length, x.pinned, x.rollback_available]; }) }) && !force) return;

  const billHost = document.getElementById('pluginBillingChips');
  if (billHost) {
    billHost.textContent = '';
    [['', t('plugins.billAll')], ['local-free', 'local-free'], ['free-quota', 'free-quota'], ['subscription', 'subscription'], ['api', 'api']].forEach(function (pair) {
      const chip = _el('button', 'chip-btn' + (billF === pair[0] ? ' active' : ''), pair[1]);
      chip.type = 'button';
      chip.dataset.act = 'set-plugin-billing';
      chip.dataset.billing = pair[0];
      billHost.appendChild(chip);
    });
  }
  const trustHost = document.getElementById('pluginTrustChips');
  if (trustHost) {
    trustHost.textContent = '';
    [['', t('plugins.trustAll')], ['read', 'read'], ['scoped-write', 'scoped-write'], ['external', 'external']].forEach(function (pair) {
      const chip = _el('button', 'chip-btn' + (trustF === pair[0] ? ' active' : ''), pair[1]);
      chip.type = 'button';
      chip.dataset.act = 'set-plugin-trust';
      chip.dataset.trust = pair[0];
      trustHost.appendChild(chip);
    });
  }

  const chipsHost = document.getElementById('pluginKindChips');
  if (chipsHost) {
    chipsHost.textContent = '';
    [
      ['', 'plugins.kindAll'],
      ['connector', 'plugins.kindConnector'],
      ['role', 'plugins.kindRole'],
      ['pack', 'plugins.kindPack'],
      ['host', 'plugins.kindHost'],
    ].forEach(function (pair) {
      const k = pair[0];
      const chip = _el('button', 'chip-btn' + (kindF === k ? ' active' : ''));
      chip.type = 'button';
      chip.setAttribute('aria-pressed', kindF === k ? 'true' : 'false');
      chip.dataset.act = 'set-plugin-kind';
      chip.dataset.kind = k;
      chip.appendChild(_el('span', '', t(pair[1])));
      chip.appendChild(_el('span', 'chip-cnt', String(kindCounts[k] || 0)));
      chipsHost.appendChild(chip);
    });
  }

  if (banner) {
    banner.textContent = '';
    const cache = pc.registry_cache || {};
    const span = _el('span', '');
    if (cache.exists && cache.source === 'bundled') {
      _appendInlineCode(span, t('plugins.cacheBundled') + ' (' + (cache.entry_count || 0) + ')');
    } else if (cache.exists && cache.fetched_at) {
      span.className = 'mono';
      span.textContent = t('plugins.cacheOffline') + ': ' + cache.fetched_at + ' (' + (cache.entry_count || 0) + ')';
    } else {
      _appendInlineCode(span, t('plugins.cacheMissing'));
    }
    banner.appendChild(span);
  }
  if (!body) return;
  body.textContent = '';

  const hasFilter = !!(q || kindF);
  if (externals.length) {
    body.appendChild(_el('h3', '', t('plugins.externalGroup') + ' (' + externals.length + ')'));
    body.appendChild(_buildPluginTable(externals, 'plugins_ext'));
  } else {
    const extStrip = _el('div', 'ext-empty-strip');
    extStrip.appendChild(_el('span', '', t('plugins.externalGroup') + ' (0) · ' + (hasFilter ? t('plugins.noMatch') : t('plugins.noExternal'))));
    body.appendChild(extStrip);
  }

  body.appendChild(_el('h3', '', t('plugins.builtinGroup') + ' (' + builtins.length + ')'));
  if (builtins.length) {
    const sortedBuiltins = _sortRows(builtins, 'plugins_builtin', {
      name: function (p) { return _pluginDisplayName(p); },
      status: function (p) { return p.enabled ? 1 : 0; },
      health: function (p) { return String(p.health || 'ready'); }
    });
    const offset = (pages.plugins - 1) * PAGE_SIZE;
    body.appendChild(_buildPluginTable(sortedBuiltins.slice(offset, offset + PAGE_SIZE), 'plugins_builtin'));
    _renderPager('pluginsPager', 'plugins', sortedBuiltins.length, pages.plugins, 0);
  } else {
    body.appendChild(_el('div', 'empty', t('plugins.noMatch')));
    _renderPager('pluginsPager', 'plugins', 0, 1, 0);
  }
}

let armedStopUi = false;
let armedStopUiTimer = null;

function clearArmedStopUi() {
  armedStopUi = false;
  if (armedStopUiTimer) { clearTimeout(armedStopUiTimer); armedStopUiTimer = null; }
  const b = document.getElementById('stopUiSvcBtn');
  if (b) { b.classList.remove('armed'); b.textContent = t('uiSvc.stopBtn'); }
}

function renderUiService(force) {
  const host = document.getElementById('uiServiceBody');
  if (!host) return;
  const svc = (snap && snap.ui_service) || {};
  const autoStart = svc.auto_start !== false;
  const idleMin = Number(svc.idle_shutdown_min || 0);
  if (!_changed('ui_svc', { lang: lang, a: autoStart, i: idleMin, pid: svc.pid }) && !force) return;
  clearArmedStopUi();
  host.textContent = '';

  const box = _el('div', 'upd-policy');
  const head = _el('div', 'upd-row');
  head.appendChild(_el('strong', '', t('uiSvc.title')));
  const stBadge = _el('span', 'badge ver-badge', t('uiSvc.statusRunning') + (svc.pid ? (' · PID ' + svc.pid) : ''));
  head.appendChild(stBadge);
  box.appendChild(head);

  const autoRow = _el('div', 'upd-row');
  const autoLeft = _el('div', '');
  autoLeft.appendChild(_el('div', '', t('uiSvc.autoStart')));
  autoLeft.appendChild(_el('div', 'upd-msg', t('uiSvc.autoStartHint')));
  autoRow.appendChild(autoLeft);
  autoRow.appendChild(_buildSwitchBtn(autoStart, 'toggle-ui-autostart', { nextEnabled: autoStart ? '0' : '1' }));
  box.appendChild(autoRow);

  const idleRow = _el('div', 'upd-row');
  idleRow.appendChild(_el('span', 'muted', t('uiSvc.idleLabel')));
  const seg = _el('div', 'seg-group');
  [
    { v: 0, key: 'uiSvc.idleAlways' },
    { v: 30, key: 'uiSvc.idle30' },
    { v: 60, key: 'uiSvc.idle60' },
  ].forEach(function (opt) {
    const b = _el('button', 'seg-btn' + (idleMin === opt.v ? ' active' : ''), t(opt.key));
    b.type = 'button';
    b.dataset.act = 'set-ui-idle';
    b.dataset.idleMin = String(opt.v);
    seg.appendChild(b);
  });
  idleRow.appendChild(seg);
  box.appendChild(idleRow);

  const actRow = _el('div', 'upd-row');
  const cliNote = _el('span', 'upd-msg');
  cliNote.appendChild(_el('code', 'inline-code', 'offload.py ui on | off | stop'));
  actRow.appendChild(cliNote);
  const stopBtn = _el('button', 'btn-sm danger', t('uiSvc.stopBtn'));
  stopBtn.id = 'stopUiSvcBtn';
  stopBtn.type = 'button';
  stopBtn.dataset.act = 'stop-ui-service';
  actRow.appendChild(stopBtn);
  box.appendChild(actRow);

  host.appendChild(box);
}

async function saveUiPrefs(patch, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/ui/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {}),
    });
    if (!res || !res.ok) {
      showToast(t('update.saveFailed') + ': ' + String((res && res.error) || 'error'), 'err');
      return;
    }
    if (snap && res.ui) {
      snap.ui_service = Object.assign({}, snap.ui_service || {}, res.ui);
    }
    _clearSigs();
    renderUiService(true);
    showToast(t('uiSvc.savedToast'), 'ok');
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function stopUiService(btn) {
  if (!armedStopUi) {
    armedStopUi = true;
    if (btn) { btn.classList.add('armed'); btn.textContent = t('uiSvc.stopConfirm'); }
    armedStopUiTimer = setTimeout(clearArmedStopUi, 4000);
    return;
  }
  clearArmedStopUi();
  if (btn) btn.disabled = true;
  try {
    const box = document.getElementById('autoPoll');
    if (box) box.checked = false;
    await api('/api/ui/stop', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    showToast(t('uiSvc.stoppedToast'), 'ok');
  } catch (err) {
    showToast(t('uiSvc.stoppedToast'), 'ok');
  }
}

function renderUpdatePolicy(force) {
  const host = document.getElementById('updatePolicyBody');
  if (!host) return;
  const upd = (snap && snap.update) || {};
  if (!_changed('upd_pol', { lang: lang, mode: upd.mode, pa: upd.plugins_auto_update, st: upd.status, v: upd.running_version }) && !force) return;
  host.textContent = '';
  const mode = upd.mode || 'notify';
  const pluginsAuto = upd.plugins_auto_update !== false;

  const box = _el('div', 'upd-policy');

  const head = _el('div', 'upd-row');
  head.appendChild(_el('strong', '', t('update.policyTitle')));
  const statusPill = _el('span', 'badge', t('update.lastStatus') + ': ' + statusLabel(upd.status || 'up_to_date') + ' · v' + String(upd.running_version || ''));
  head.appendChild(statusPill);
  box.appendChild(head);

  const modeRow = _el('div', 'upd-row');
  modeRow.appendChild(_el('span', 'muted', t('update.modeLabel')));
  const seg = _el('div', 'seg-group');
  [
    { id: 'auto', key: 'update.modeAuto' },
    { id: 'notify', key: 'update.modeNotify' },
    { id: 'off', key: 'update.modeOff' },
  ].forEach(function (opt) {
    const b = _el('button', 'seg-btn' + (mode === opt.id ? ' active' : ''), t(opt.key));
    b.type = 'button';
    b.dataset.act = 'set-update-mode';
    b.dataset.mode = opt.id;
    seg.appendChild(b);
  });
  modeRow.appendChild(seg);
  box.appendChild(modeRow);

  const plugRow = _el('div', 'upd-row');
  const plugLeft = _el('div', '');
  plugLeft.appendChild(_el('div', '', t('update.pluginsToggle')));
  plugLeft.appendChild(_el('div', 'upd-msg', t('update.pluginsHint')));
  plugRow.appendChild(plugLeft);
  plugRow.appendChild(_buildSwitchBtn(pluginsAuto && mode === 'auto', 'toggle-plugins-auto', { nextEnabled: pluginsAuto ? '0' : '1' }));
  box.appendChild(plugRow);

  const cliRow = _el('div', 'upd-row');
  const cliCmd = 'python3 scripts/offload.py update --apply';
  const cliLabel = _el('span', 'upd-msg');
  cliLabel.appendChild(document.createTextNode(t('update.cliApplyNote') + ' '));
  cliLabel.appendChild(_el('code', 'inline-code', cliCmd));
  cliRow.appendChild(cliLabel);
  const cliBtns = _el('div', 'controls');
  if (upd.status === 'update_available' && upd.latest_version) {
    const snzBtn = _el('button', 'btn-sm', t('update.snoozeBtn', { ver: upd.latest_version }));
    snzBtn.type = 'button';
    snzBtn.dataset.act = 'snooze-update';
    snzBtn.dataset.version = String(upd.latest_version);
    cliBtns.appendChild(snzBtn);
  }
  if (upd.status === 'snoozed') {
    const unsBtn = _el('button', 'btn-sm', t('update.unsnoozeBtn'));
    unsBtn.type = 'button';
    unsBtn.dataset.act = 'unsnooze-update';
    cliBtns.appendChild(unsBtn);
  }
  const copyBtn = _el('button', 'btn-sm', t('plugins.copy'));
  copyBtn.type = 'button';
  copyBtn.dataset.act = 'copy-text';
  copyBtn.dataset.copyText = cliCmd;
  copyBtn.dataset.origLabel = t('plugins.copy');
  cliBtns.appendChild(copyBtn);
  cliRow.appendChild(cliBtns);
  box.appendChild(cliRow);

  const msgEl = _el('div', 'upd-msg', '');
  msgEl.id = 'updatePolicyMsg';
  box.appendChild(msgEl);
  host.appendChild(box);
}

async function saveUpdatePrefs(patch, btn) {
  const msgEl = document.getElementById('updatePolicyMsg');
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/update/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {}),
    });
    if (!res || !res.ok) {
      const em = t('update.saveFailed') + ': ' + String((res && res.error) || 'error');
      if (msgEl) msgEl.textContent = em;
      showToast(em, 'err');
      return;
    }
    showToast(t('update.saved'), 'ok');
    if (snap && res.update) {
      snap.update = res.update;
      renderUpdateBadge();
      renderUpdatePolicy(true);
    } else {
      await refresh(false);
    }
    const msgAfter = document.getElementById('updatePolicyMsg');
    if (msgAfter) msgAfter.textContent = t('update.saved');
  } catch (err) {
    const em = t('update.saveFailed') + ': ' + String(err);
    if (msgEl) msgEl.textContent = em;
    showToast(em, 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderDrawer() {
  const box = document.getElementById('drawer-body');
  const titleEl = document.getElementById('drawer-title');
  if (!drawerState) {
    if (titleEl) titleEl.textContent = t('drawer.title');
    box.textContent = '';
    box.appendChild(_el('div', 'empty', t('drawer.empty')));
    return;
  }
  const d = drawerState.data || {};
  if (titleEl) {
    if (drawerState.kind === 'optimize') titleEl.textContent = t('opt.drawerTitle');
    else if (drawerState.kind === 'conflict') titleEl.textContent = t('opt.conflictTitle');
    else if (drawerState.kind === 'plugin') titleEl.textContent = d.id ? t('drawer.pluginTitle', { id: d.id }) : t('drawer.title');
    else if (drawerState.kind === 'cli_guide') titleEl.textContent = t('plugins.cliGuideTitle');
    else if (drawerState.kind === 'council') titleEl.textContent = t('council.drawerTitle', { id: d.council_id || d.scene || '-' });
    else if (drawerState.kind === 'session_backup') titleEl.textContent = t('sh.drawerTitle');
    else if (drawerState.kind === 'roi') titleEl.textContent = t('roi.drawerTitle');
    else if (drawerState.kind === 'event') titleEl.textContent = d.scene ? t('drawer.eventTitle', { scene: d.scene }) : t('drawer.title');
    else if (drawerState.kind === 'job') titleEl.textContent = d.job_id ? t('drawer.jobTitle', { id: d.job_id }) : t('drawer.title');
    else if (drawerState.kind === 'chain') titleEl.textContent = d.chain_id ? t('drawer.chainTitle', { id: d.chain_id }) : t('drawer.title');
    else titleEl.textContent = d.name ? t('drawer.traceTitle', { name: d.name }) : t('drawer.title');
  }
  if (drawerState.kind === 'optimize') { renderOptimizeDrawer(box, d); return; }
  if (drawerState.kind === 'conflict') { renderConflictDrawer(box, d); return; }
  if (drawerState.kind === 'plugin') { renderPluginDrawer(box, d); return; }
  if (drawerState.kind === 'cli_guide') { renderCliGuideDrawer(box); return; }
  if (drawerState.kind === 'council') { renderCouncilDrawer(box, d); return; }
  if (drawerState.kind === 'session_backup') { renderSessionBackupDrawer(box, d); return; }
  if (drawerState.kind === 'roi') { renderRoiDrawer(box); return; }
  if (drawerState.kind === 'event') box.innerHTML = eventDetailHtml(d);
  else if (drawerState.kind === 'job') {
    box.innerHTML = jobDetailHtml(d);
    if (_jobActionableNeedsInput(d)) {
      if (d.input_request) {
        box.prepend(_buildNeedsInputPauseCard(d));
      } else {
        const bar = _el('div', 'stale-jobs-bar');
        bar.appendChild(_el('span', '', d.is_stale_needs_input ? t('jobs.staleTag') : statusLabel(d.status)));
        const db = _el('button', 'btn-sm', t('jobs.dismiss'));
        db.type = 'button';
        db.dataset.act = 'dismiss-job';
        db.dataset.jobId = d.job_id || '';
        bar.appendChild(db);
        box.prepend(bar);
      }
    }
  }
  else if (drawerState.kind === 'chain') box.innerHTML = chainDetailHtml(d);
  else box.innerHTML = traceDetailHtml(d);
}

/* === v2.10 Simplicity Without Losing Depth & Control Plane Renderers (DOM-only, zero innerHTML) === */
let curBreakdown = 'model';
let curScoreFilter = 'all';
let curPluginsSub = 'plugins';
let expertMode = readLs('ao_expert') === '1';
let discoveredCandidates = [];
const smokeResults = {};

function setExpertMode(on, skipSave) {
  expertMode = !!on;
  if (!skipSave) lsSet('ao_expert', expertMode ? '1' : '0');
  const sw = document.getElementById('expertModeToggle');
  if (sw) {
    sw.classList.toggle('is-on', expertMode);
    sw.setAttribute('aria-checked', expertMode ? 'true' : 'false');
  }
  const ex = document.getElementById('expertModelsView');
  if (ex) ex.classList.toggle('tab-hidden', !expertMode);
  renderSimpleModels(true);
}

function _sloPillClass(st) {
  if (st === 'healthy') return 'band-trusted';
  if (st === 'blocked') return 'band-degraded';
  if (st === 'timeout_starved' || st === 'flaky_transport' || st === 'defect_prone') return 'st-partial_timeout';
  return 'band-standard';
}

function renderOptimizeDrawer(box, plan) {
  box.textContent = '';
  const actions = Array.isArray(plan && plan.actions) ? plan.actions : [];
  const advisories = Array.isArray(plan && plan.advisories) ? plan.advisories : [];
  if (!actions.length) {
    box.appendChild(_el('div', 'empty', t('opt.empty')));
  } else {
    const list = _el('div', 'opt-list');
    actions.forEach(function (act) {
      const card = _el('label', 'opt-card');
      const cb = _el('input', 'opt-action-cb');
      cb.type = 'checkbox';
      cb.value = act.id || '';
      cb.checked = !!act.recommended;
      card.appendChild(cb);
      const body = _el('div', 'opt-body');
      const titleRow = _el('div', 'opt-title');
      titleRow.appendChild(_el('span', '', t(act.title_key || '', act.params || {})));
      if (act.recommended) titleRow.appendChild(_el('span', 'pill band-trusted', t('opt.recommended')));
      body.appendChild(titleRow);
      const diff = _el('div', 'opt-diff');
      if (act.before) diff.appendChild(_el('span', '', t('opt.before') + ': ' + act.before));
      if (act.after) diff.appendChild(_el('span', 'after', t('opt.after') + ': ' + act.after));
      body.appendChild(diff);
      card.appendChild(body);
      list.appendChild(card);
    });
    box.appendChild(list);

    const bar = _el('div', 'opt-actions-bar');
    const cancelBtn = _el('button', 'btn-sm', t('drawer.close'));
    cancelBtn.type = 'button';
    cancelBtn.dataset.act = 'close-drawer';
    bar.appendChild(cancelBtn);
    const applyBtn = _el('button', 'primary icon-btn');
    applyBtn.id = 'applyOptimizeBtn';
    applyBtn.type = 'button';
    applyBtn.dataset.act = 'apply-optimize-plan';
    applyBtn.dataset.planHash = String((plan && plan.plan_hash) || '');
    applyBtn.appendChild(icoEl('bolt', 'ao-ico-sm'));
    applyBtn.appendChild(_el('span', '', t('opt.applyBtn')));
    bar.appendChild(applyBtn);
    box.appendChild(bar);
  }
  if (advisories.length) {
    const advBox = _el('div', 'opt-adv-box');
    advBox.appendChild(_el('strong', '', t('opt.advisoriesTitle')));
    advisories.forEach(function (adv) {
      advBox.appendChild(_el('div', '', t(adv.key || '', adv.params || {})));
    });
    box.appendChild(advBox);
  }
}

async function smartOptimizeAction() {
  const v = (snap && snap.verdict) || {};
  if (v.status === 'empty') {
    setMainTab('models');
    setExpertMode(true);
    scanInstalledModelsUi(document.getElementById('scanModelsBtn'));
    return;
  }
  try {
    const plan = await api('/api/optimize/plan');
    if (!plan || !plan.ok) {
      showToast((plan && plan.error) || 'Failed to compute plan', 'err');
      return;
    }
    drawerState = { kind: 'optimize', data: plan };
    showDrawer();
  } catch (err) {
    showToast(String(err), 'err');
  }
}

async function applyOptimizePlanUi(btnEl) {
  const planHash = (btnEl && btnEl.dataset.planHash) || '';
  const ids = Array.from(document.querySelectorAll('#drawer-body input.opt-action-cb:checked')).map(function (cb) {
    return cb.value;
  }).filter(Boolean);
  if (!ids.length) {
    showToast(t('opt.noneSelected'), 'err');
    return;
  }
  if (btnEl) btnEl.disabled = true;
  refreshSeq++;
  try {
    const res = await fetch('/api/optimize/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Offload-Token': CSRF_TOKEN },
      body: JSON.stringify({ action_ids: ids, expected_plan_hash: planHash })
    });
    const data = await res.json().catch(function () { return {}; });
    if (res.status === 409 && data.error === 'plan_stale') {
      showToast(t('opt.staleToast'), 'err');
      await smartOptimizeAction();
      return;
    }
    if (!res.ok || !data.ok) {
      showToast(data.message || data.error || ('HTTP ' + res.status), 'err');
      return;
    }
    const cnt = Array.isArray(data.applied) ? data.applied.length : ids.length;
    showToast(t('opt.appliedToast', { count: cnt }), 'ok');
    closeDrawer();
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function unpinSceneUi(sceneName, btnEl) {
  if (!sceneName) return;
  if (btnEl) btnEl.disabled = true;
  refreshSeq++;
  try {
    const res = await api('/api/routing/pin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scene: sceneName, candidate: '' })
    });
    if (res && res.ok) {
      showToast(t('models.unpinnedToast', { scene: sceneName }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Unpin failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function renderAutoOptBanner(force) {
  const host = document.getElementById('autoOptBanner');
  if (!host) return;
  const hist = (snap && snap.optimization_history) || {};
  const cnt = Number(hist.unacked_auto_count || 0);
  const latest = hist.latest_unacked_auto || null;
  if (!_changed('auto_opt_banner', { lang: lang, cnt: cnt, tx: latest && latest.tx_id }) && !force) return;
  host.textContent = '';
  if (!cnt || !latest) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');
  const box = _el('div', 'auto-opt-banner');
  const copy = _el('div', 'auto-opt-banner-copy');
  copy.appendChild(_el('div', 'auto-opt-banner-title', t('opt.bannerTitle', { count: cnt })));
  copy.appendChild(_el('div', 'auto-opt-banner-sub', t('opt.bannerSub', { tx: latest.tx_id || '', reason: latest.trigger_reason || '' })));
  box.appendChild(copy);
  const ctrls = _el('div', 'controls');
  const viewBtn = _el('button', 'btn-sm', t('opt.bannerViewHistory'));
  viewBtn.type = 'button';
  viewBtn.dataset.act = 'goto-opt-history';
  ctrls.appendChild(viewBtn);
  if (latest.can_rollback) {
    const rbBtn = _el('button', 'btn-sm', t('opt.bannerRollback'));
    rbBtn.type = 'button';
    rbBtn.dataset.act = 'opt-rollback';
    rbBtn.dataset.txId = latest.tx_id || '';
    rbBtn.dataset.strategy = 'fail_closed';
    ctrls.appendChild(rbBtn);
  }
  const ackBtn = _el('button', 'btn-sm ghost', t('opt.bannerDismiss'));
  ackBtn.type = 'button';
  ackBtn.dataset.act = 'opt-ack';
  ctrls.appendChild(ackBtn);
  box.appendChild(ctrls);
  host.appendChild(box);
}

function renderOptimizationHistory(force) {
  const host = document.getElementById('optHistoryBody');
  const tbar = document.getElementById('optTombstonesBar');
  if (!host) return;
  const hist = (snap && snap.optimization_history) || {};
  const items = Array.isArray(hist.items) ? hist.items : [];
  const tombs = Array.isArray(hist.active_tombstones) ? hist.active_tombstones : [];
  if (!_changed('opt_hist', {
    lang: lang,
    items: items.slice(0, 12).map(function (x) { return [x.tx_id, x.status, !!x.can_rollback]; }),
    tombs: tombs.map(function (x) { return [x.key, x.suppressed_until_iso]; })
  }) && !force) return;

  if (tbar) {
    tbar.textContent = '';
    if (tombs.length) {
      tbar.classList.remove('tab-hidden');
      tbar.appendChild(_el('span', 'muted', t('opt.tombstoneTitle')));
      tombs.forEach(function (tb) {
        const chip = _el('span', 'pill-group');
        const untilShort = String(tb.suppressed_until_iso || '').slice(0, 10);
        chip.appendChild(_el('span', 'pill', t('opt.tombstoneItem', { kind: tb.action_kind || '-', scene: tb.scene || '*', until: untilShort })));
        const btn = _el('button', 'btn-sm', t('opt.reenableBtn'));
        btn.type = 'button';
        btn.dataset.act = 'opt-clear-tombstone';
        btn.dataset.tombKey = tb.key || '';
        chip.appendChild(btn);
        tbar.appendChild(chip);
      });
    } else {
      tbar.classList.add('tab-hidden');
    }
  }

  host.textContent = '';
  if (!items.length) {
    host.appendChild(_el('div', 'empty', t('opt.historyEmpty')));
    return;
  }
  const list = _el('div', 'opt-hist-list');
  items.slice(0, 12).forEach(function (it) {
    const row = _el('div', 'opt-hist-row');
    const main = _el('div', 'opt-hist-main');
    const meta = _el('div', 'opt-hist-meta');
    const actorKey = 'opt.historyActor.' + String(it.actor || 'web_ui');
    const stKey = 'opt.status.' + String(it.status || 'applied');
    meta.appendChild(_el('span', 'pill ' + (it.actor === 'auto' ? 'band-trusted' : 'band-standard'), t(actorKey)));
    meta.appendChild(_el('span', 'pill ' + (it.status === 'applied' ? 'band-trusted' : 'band-standard'), t(stKey)));
    meta.appendChild(_el('span', 'mono', String(it.tx_id || '')));
    meta.appendChild(_el('span', 'muted mono', String(it.ts_iso || '').replace('T', ' ').replace('Z', '')));
    main.appendChild(meta);
    if (it.trigger_reason) {
      main.appendChild(_el('div', 'muted', String(it.trigger_reason)));
    }
    const opsBox = _el('div', 'opt-hist-ops');
    (it.ops || []).forEach(function (op) {
      const pstr = Array.isArray(op.path) ? op.path.join('.') : '';
      const bStr = op.before_exists ? JSON.stringify(op.before) : '∅';
      const aStr = op.after_exists ? JSON.stringify(op.after) : '∅';
      opsBox.appendChild(_el('div', '', pstr + ': ' + bStr + ' → ' + aStr));
    });
    main.appendChild(opsBox);
    row.appendChild(main);

    if (it.can_rollback) {
      const rb = _el('button', 'btn-sm', t('opt.rollbackBtn'));
      rb.type = 'button';
      rb.dataset.act = 'opt-rollback';
      rb.dataset.txId = it.tx_id || '';
      rb.dataset.strategy = 'fail_closed';
      row.appendChild(rb);
    }
    list.appendChild(row);
  });
  host.appendChild(list);
}

function renderConflictDrawer(box, data) {
  box.textContent = '';
  const txId = String((data && data.tx_id) || '');
  const conflicts = Array.isArray(data && data.conflicts) ? data.conflicts : [];
  box.appendChild(_el('div', 'muted', t('opt.conflictDesc')));

  const tbl = _el('table', 'conflict-table');
  const thead = _el('thead', '');
  const hr = _el('tr', '');
  [t('opt.colPath'), t('opt.colOriginal'), t('opt.colApplied'), t('opt.colCurrent')].forEach(function (h) {
    hr.appendChild(_el('th', '', h));
  });
  thead.appendChild(hr);
  tbl.appendChild(thead);

  const tbody = _el('tbody', '');
  conflicts.forEach(function (c) {
    const tr = _el('tr', '');
    tr.appendChild(_el('td', 'mono', String(c.path_str || '')));
    tr.appendChild(_el('td', 'mono', c.original_exists ? JSON.stringify(c.original) : '∅'));
    tr.appendChild(_el('td', 'mono', c.auto_applied_exists ? JSON.stringify(c.auto_applied) : '∅'));
    tr.appendChild(_el('td', 'mono', c.current_exists ? JSON.stringify(c.current) : '∅'));
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  box.appendChild(tbl);

  const bar = _el('div', 'opt-actions-bar');
  const keepBtn = _el('button', 'btn-sm primary', t('opt.keepCurrentBtn'));
  keepBtn.type = 'button';
  keepBtn.dataset.act = 'opt-rollback';
  keepBtn.dataset.txId = txId;
  keepBtn.dataset.strategy = 'keep_current';
  const forceBtn = _el('button', 'btn-sm danger', t('opt.forceRestoreBtn'));
  forceBtn.type = 'button';
  forceBtn.dataset.act = 'opt-rollback';
  forceBtn.dataset.txId = txId;
  forceBtn.dataset.strategy = 'force';
  const cancelBtn = _el('button', 'btn-sm', t('drawer.close'));
  cancelBtn.type = 'button';
  cancelBtn.dataset.act = 'close-drawer';
  bar.appendChild(keepBtn);
  bar.appendChild(forceBtn);
  bar.appendChild(cancelBtn);
  box.appendChild(bar);
}

function renderOptPolicy(force) {
  const host = document.getElementById('optPolicyBody');
  if (!host) return;
  const hist = (snap && snap.optimization_history) || {};
  const pol = hist.policy || { mode: 'notify', min_samples: 5, timeout_rate_threshold: 0.4, suppression_days: 14 };
  if (!_changed('opt_pol', { lang: lang, mode: pol.mode, n: pol.min_samples, th: pol.timeout_rate_threshold, d: pol.suppression_days }) && !force) return;
  host.textContent = '';

  const box = _el('div', 'upd-policy');
  const head = _el('div', 'upd-row');
  head.appendChild(_el('strong', '', t('opt.policyTitle')));
  const modeLbl = pol.mode === 'auto' ? t('opt.modeAuto') : (pol.mode === 'off' ? t('opt.modeOff') : t('opt.modeNotify'));
  head.appendChild(_el('span', 'badge', modeLbl));
  box.appendChild(head);

  const modeRow = _el('div', 'upd-row');
  modeRow.appendChild(_el('span', 'muted', t('opt.policyModeLabel')));
  const seg = _el('div', 'seg-group');
  [
    { id: 'notify', key: 'opt.modeNotify' },
    { id: 'auto', key: 'opt.modeAuto' },
    { id: 'off', key: 'opt.modeOff' },
  ].forEach(function (opt) {
    const b = _el('button', 'seg-btn' + (pol.mode === opt.id ? ' active' : ''), t(opt.key));
    b.type = 'button';
    b.dataset.act = 'set-opt-mode';
    b.dataset.mode = opt.id;
    seg.appendChild(b);
  });
  modeRow.appendChild(seg);
  box.appendChild(modeRow);

  box.appendChild(_el('div', 'upd-msg', t('opt.policyGuardSummary', {
    n: pol.min_samples || 5,
    pct: Math.round(Number(pol.timeout_rate_threshold || 0.4) * 100),
    days: pol.suppression_days || 14
  })));
  host.appendChild(box);
}

async function rollbackOptUi(txId, strategy, btnEl) {
  if (!txId) return;
  if (btnEl) btnEl.disabled = true;
  refreshSeq++;
  try {
    const res = await fetch('/api/optimize/rollback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Offload-Token': CSRF_TOKEN },
      body: JSON.stringify({ tx_id: txId, strategy: strategy || 'fail_closed' })
    });
    const data = await res.json().catch(function () { return {}; });
    if (res.status === 409 && data && data.conflict) {
      drawerState = { kind: 'conflict', data: data };
      showDrawer();
      return;
    }
    if (!res.ok || !data.ok) {
      showToast(t('opt.rollbackFailed') + ': ' + String((data && data.error) || ('HTTP ' + res.status)), 'err');
      return;
    }
    showToast(t('opt.rollbackOk', { tx: txId, count: Number(data.reverted_count || 0) }), 'ok');
    if (drawerState && drawerState.kind === 'conflict') closeDrawer();
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function ackAutoOptUi(btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    await api('/api/optimize/ack', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    _clearSigs();
    await refresh(false);
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function saveOptPolicyUi(mode, btnEl) {
  if (btnEl) btnEl.disabled = true;
  refreshSeq++;
  try {
    const res = await api('/api/optimize/policy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: mode })
    });
    if (!res || !res.ok) {
      showToast((res && res.error) || t('toast.actionFailed'), 'err');
      return;
    }
    showToast(t('opt.policySaved'), 'ok');
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function clearTombstoneUi(key, btnEl) {
  if (!key) return;
  if (btnEl) btnEl.disabled = true;
  refreshSeq++;
  try {
    const res = await api('/api/optimize/tombstone/clear', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: key })
    });
    if (res && res.ok) {
      showToast(t('opt.reenabledToast', { key: key }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || t('toast.actionFailed'), 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function renderVerdictHero(force) {
  const host = document.getElementById('verdictHero');
  if (!host) return;
  const v = (snap && snap.verdict) || {};
  const st = (snap && snap.stats) || {};
  const jobsList = (snap && snap.jobs) || [];
  const activeJobs = jobsList.filter(_jobNeedsAttention);
  const status = v.status || 'healthy';
  const issues = Array.isArray(v.issues) ? v.issues : [];
  const cachePct = clampPct(st.kv_cache_hit_rate_pct);
  const sig = { lang: lang, status: status, kv: cachePct.toFixed(1), ready: v.ready_workers, total: v.total_backends, opt: v.optimize_count || 0, issues: issues, jobs: activeJobs.map(function (j) { return [j.job_id, j.status, j.updated_at]; }) };
  if (!_changed('verdict_hero', sig) && !force) return;

  host.className = 'verdict-hero st-' + status;
  host.textContent = '';

  const top = _el('div', 'verdict-top');
  const main = _el('div', 'verdict-main');
  const dot = _el('span', 'verdict-dot');
  dot.appendChild(icoEl(status === 'healthy' ? 'check-circle' : (status === 'empty' ? 'bolt' : 'alert')));
  main.appendChild(dot);

  const copy = _el('div');
  const titleKey = status === 'empty' ? 'verdict.emptyTitle' : (status === 'action_needed' ? 'verdict.actionTitle' : (status === 'attention' ? 'verdict.attentionTitle' : 'verdict.healthyTitle'));
  copy.appendChild(_el('div', 'verdict-title', t(titleKey)));
  const subText = status === 'empty'
    ? t('verdict.emptySub')
    : t('verdict.healthySub', { kv: cachePct.toFixed(1), ready: v.ready_workers || 0, total: v.total_backends || 0 });
  copy.appendChild(_el('div', 'verdict-sub', subText));
  main.appendChild(copy);
  top.appendChild(main);

  // At most 1 primary CTA button
  if (v.primary_action === 'scan') {
    const btn = _el('button', 'primary icon-btn');
    btn.type = 'button';
    btn.appendChild(icoEl('bolt'));
    btn.appendChild(_el('span', '', t('onboard.scanBtn')));
    btn.dataset.act = 'onboard-scan';
    top.appendChild(btn);
  } else if (v.primary_action === 'optimize') {
    const btn = _el('button', 'primary icon-btn');
    btn.type = 'button';
    btn.appendChild(icoEl('bolt'));
    const optN = Number(v.optimize_count || 0);
    btn.appendChild(_el('span', '', t('verdict.optimizeBtn') + (optN > 0 ? (' (' + optN + ')') : '')));
    btn.dataset.act = 'smart-optimize';
    top.appendChild(btn);
  } else if (v.primary_action === 'jobs') {
    const btn = _el('button', 'primary icon-btn');
    btn.type = 'button';
    btn.appendChild(icoEl('activity'));
    btn.appendChild(_el('span', '', t('overview.openActivity')));
    btn.dataset.act = 'goto-jobs';
    top.appendChild(btn);
  }
  host.appendChild(top);

  // Compact causal issue, anomaly attribution & active-job chips (only when non-empty)
  const anomalies = Array.isArray(snap && snap.anomalies) ? snap.anomalies : [];
  if (issues.length || anomalies.length || activeJobs.length) {
    const chips = _el('div', 'verdict-chips');
    anomalies.slice(0, 3).forEach(function (an) {
      const mKey = 'anom.' + String(an.marker || '');
      const cKey = 'anom.conf.' + String(an.confidence || 'medium');
      const aChip = _el('span', 'pill st-partial_timeout', t(mKey) + ' · ' + t(cKey));
      const sumTxt = (lang === 'zh' ? an.summary_zh : an.summary_en) || '';
      const nextTxt = (lang === 'zh' ? an.suggested_next_step_zh : an.suggested_next_step_en) || '';
      aChip.title = sumTxt + (nextTxt ? (' — ' + nextTxt) : '');
      chips.appendChild(aChip);
    });
    issues.slice(0, 4).forEach(function (iss) {
      if (iss.kind === 'leak_blocked') {
        chips.appendChild(_el('span', 'pill band-degraded', t('models.leakBlocked') + ': ' + iss.target));
      } else if (iss.kind === 'safety_blocked') {
        chips.appendChild(_el('span', 'pill band-degraded', t('slo.issue.safety_blocked', { target: iss.target, scene: iss.scene })));
      } else if (iss.kind === 'timeout_starved') {
        chips.appendChild(_el('span', 'pill st-partial_timeout', t('slo.issue.timeout_starved', { target: iss.target, scene: iss.scene, rate: Math.round(Number(iss.timeout_rate_pct || 0)), p90: fmtMs(iss.p90_ms) })));
      } else if (iss.kind === 'flaky_transport') {
        chips.appendChild(_el('span', 'pill st-partial_timeout', t('slo.issue.flaky_transport', { target: iss.target, scene: iss.scene, rate: Math.round(Number(iss.outage_rate_pct || 0)) })));
      } else if (iss.kind === 'defect_prone') {
        chips.appendChild(_el('span', 'pill st-partial_timeout', t('slo.issue.defect_prone', { target: iss.target, scene: iss.scene, rate: Math.round(Number(iss.defect_rate_pct || 0)) })));
      } else if (iss.kind === 'degraded') {
        chips.appendChild(_el('span', 'pill band-degraded', t('action.degraded', { target: iss.target, scene: iss.scene, score: Number(iss.score || 0).toFixed(1) })));
      } else if (iss.kind === 'fallback_warning') {
        chips.appendChild(_el('span', 'pill ' + (iss.severity === 'err' ? 'band-degraded' : 'st-partial_timeout'), trunc(iss.msg || '', 90)));
      } else if (iss.kind === 'budget_warn') {
        chips.appendChild(_el('span', 'pill ' + (iss.severity === 'err' ? 'band-degraded' : 'st-partial_timeout'), t('action.budgetWarn', { pct: iss.pct || 0 })));
      } else if (iss.kind === 'guardrails') {
        const gb = _el('button', 'btn-sm', t('verdict.guardrailsChip', { count: iss.count || 0 }) + ' · ' + t('verdict.viewCatches'));
        gb.type = 'button';
        gb.dataset.act = 'view-guardrails';
        chips.appendChild(gb);
      }
    });
    activeJobs.slice(0, 3).forEach(function (j) {
      const jb = _el('button', 'btn-sm', j.job_id + ' · ' + (j.scene || '-') + ' (' + statusLabel(j.status) + ')');
      jb.type = 'button';
      jb.dataset.act = 'open-job';
      jb.dataset.jobId = j.job_id;
      chips.appendChild(jb);
    });
    host.appendChild(chips);
  }
  activeJobs.filter(function (j) { return _jobActionableNeedsInput(j) && j.input_request; }).forEach(function (j) {
    host.appendChild(_buildNeedsInputPauseCard(j));
  });
}

function _fpVerdictPillClass(vd) {
  if (vd === 'verified') return 'band-trusted';
  if (vd === 'suspected_swap' || vd === 'iq_drop') return 'band-degraded';
  if (vd === 'drift') return 'st-partial_timeout';
  return 'band-standard';
}
function _fpVerdictLabel(vd) {
  const zh = lang === 'zh';
  if (vd === 'verified') return zh ? '已验真' : 'Verified';
  if (vd === 'drift') return zh ? '轻度漂移' : 'Drift';
  if (vd === 'suspected_swap') return zh ? '疑似偷换' : 'Suspected Swap';
  if (vd === 'iq_drop') return zh ? '疑似降智' : 'IQ Drop';
  if (vd === 'opaque_mixture') return zh ? '混合路由' : 'Opaque Mixture';
  if (vd === 'inconclusive') return zh ? '样本不足' : 'Inconclusive';
  return zh ? '未探测' : 'Unprobed';
}
async function runFingerprintUi(targetKey, isBaseline, btnEl) {
  const zh = lang === 'zh';
  if (btnEl) btnEl.disabled = true;
  try {
    const ep = isBaseline ? '/api/fingerprint/baseline' : '/api/fingerprint/run';
    const res = await api(ep, { method: 'POST', body: JSON.stringify({ target: targetKey, mode: isBaseline ? 'baseline' : 'quick' }) });
    if (res && res.ok) {
      const vd = (((res.record || {}).latest || {}).verdict) || 'done';
      showToast((zh ? '指纹探测完成：' : 'Fingerprint probe done: ') + _fpVerdictLabel(vd), 'ok');
      await refresh(false);
    } else {
      showToast((res && res.error) || (zh ? '指纹探测失败' : 'Fingerprint probe failed'), 'err');
    }
  } catch (err) {
    showToast(String(err || 'error'), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}
function renderFingerprintCard(force) {
  const card = document.getElementById('fingerprintCard');
  const headCtrl = document.getElementById('fpHeaderControls');
  const body = document.getElementById('fingerprintBody');
  const titleEl = document.getElementById('fpCardTitle');
  const subEl = document.getElementById('fpCardSub');
  if (!card || !headCtrl || !body) return;
  const fp = (snap && snap.fingerprint) || { plugin_id: 'official/model-fingerprint', installed: false, enabled: false, targets: {} };
  const rolePool = (snap && snap.role_pool) || {};
  const routeGroups = (snap && snap.route_groups) || [];
  if (!_changed('fingerprint_card', { lang: lang, fp: fp, rp: rolePool, rg: routeGroups }) && !force) return;

  const zh = lang === 'zh';
  if (titleEl) titleEl.textContent = zh ? '模型指纹与降智检测' : 'Model Fingerprint & Degradation';
  if (subEl) subEl.textContent = zh
    ? '零密钥主动探针（自基线 JSD 漂移 + 旁路信号 + 随机种子 IQ 金丝雀），插件热插拔、随时开关。'
    : 'Keyless active oracle (JSD self-baseline + side-channel + randomized IQ canary). Hot-pluggable diagnostic plugin.';

  headCtrl.textContent = '';
  if (fp.installed) {
    const swWrap = _el('span', 'expert-toggle-wrap');
    const swLabel = _el('span', 'muted', zh ? '指纹开关' : 'Fingerprint');
    swLabel.style.fontSize = '12px';
    swWrap.appendChild(swLabel);
    swWrap.appendChild(_buildSwitchBtn(!!fp.enabled, 'toggle-plugin', { pluginId: fp.plugin_id || 'official/model-fingerprint', nextEnabled: fp.enabled ? '0' : '1' }));
    headCtrl.appendChild(swWrap);
  } else {
    headCtrl.appendChild(_el('span', 'pill band-standard', zh ? '未安装（可选插件）' : 'Not Installed (Optional)'));
  }

  body.textContent = '';
  if (!fp.installed) {
    body.appendChild(_el('div', 'muted', zh
      ? '可选插件 official/model-fingerprint 未安装。执行 `offload.py plugin add official/model-fingerprint` 即可热插拔启用。'
      : 'Optional plugin official/model-fingerprint is not installed. Run `offload.py plugin add official/model-fingerprint` to hot-plug it.'));
    return;
  }
  if (!fp.enabled) {
    body.appendChild(_el('div', 'muted', zh
      ? '指纹检测开关已关闭（零额外消耗）。点击右上角开关即可即时热启用。'
      : 'Fingerprint detection is switched OFF (zero overhead). Toggle the switch above to re-enable immediately.'));
    return;
  }

  const seen = {};
  const list = [];
  (Array.isArray(routeGroups) ? routeGroups : []).forEach(function (g) {
    const gname = (g && (g.group_id || g.id || g.name)) || '';
    const tk = (g && g.target_key) || (gname ? ('group:' + (g.backend || 'pi') + '/' + gname) : '');
    if (!tk) return;
    if (!seen[tk]) { seen[tk] = 1; list.push({ tk: tk, label: gname ? ('group:' + gname) : tk, kind: 'group' }); }
  });
  Object.keys(rolePool).forEach(function (rk) {
    (rolePool[rk] || []).forEach(function (e) {
      if (!e || !e.backend || !e.model) return;
      const tk = e.target_key || ('ext:' + e.backend + '/' + e.model);
      if (!seen[tk]) { seen[tk] = 1; list.push({ tk: tk, label: e.backend + ':' + e.model, kind: 'direct' }); }
    });
  });
  const fpTargets = fp.targets || {};
  Object.keys(fpTargets).forEach(function (tk) {
    if (!seen[tk]) { seen[tk] = 1; list.push({ tk: tk, label: tk, kind: fpTargets[tk].target_kind || 'direct' }); }
  });

  if (!list.length) {
    body.appendChild(_el('div', 'muted', zh ? '暂未发现已绑定的模型目标。' : 'No bound model targets found yet.'));
    return;
  }

  const tbl = _el('table', 'data-table');
  const thead = _el('thead');
  const htr = _el('tr');
  [zh ? '目标模型 / 路由组' : 'Target / Route Group', zh ? '指纹结论' : 'Verdict', zh ? 'JSD / IQ 指标' : 'JSD / IQ', zh ? '操作' : 'Actions'].forEach(function (lbl) {
    htr.appendChild(_el('th', '', lbl));
  });
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = _el('tbody');
  list.forEach(function (row) {
    const info = fpTargets[row.tk] || {};
    const vd = info.verdict || 'unprobed';
    const tr = _el('tr');

    const tdTarget = _el('td');
    tdTarget.appendChild(_el('div', 'mono', row.label));
    if (info.summary && (info.summary[lang] || info.summary.en)) {
      const sdiv = _el('div', 'muted', info.summary[lang] || info.summary.en);
      sdiv.style.fontSize = '11px';
      tdTarget.appendChild(sdiv);
    }
    tr.appendChild(tdTarget);

    const tdVd = _el('td');
    tdVd.appendChild(_el('span', 'pill ' + _fpVerdictPillClass(vd), _fpVerdictLabel(vd)));
    if (info.has_baseline) {
      const bpill = _el('span', 'pill', zh ? '已锁基线' : 'Baseline');
      bpill.style.marginLeft = '4px';
      tdVd.appendChild(bpill);
    }
    tr.appendChild(tdVd);

    const tdMetric = _el('td', 'mono');
    const layers = info.layers || {};
    const jsd = layers.jsd_drift && layers.jsd_drift.mean_jsd != null ? ('JSD=' + Number(layers.jsd_drift.mean_jsd).toFixed(3)) : '';
    const iq = layers.iq_canary && layers.iq_canary.pass_rate != null ? ('IQ=' + Math.round(Number(layers.iq_canary.pass_rate) * 100) + '%') : '';
    tdMetric.textContent = [jsd, iq].filter(Boolean).join(' · ') || '—';
    tr.appendChild(tdMetric);

    const tdAct = _el('td');
    const actWrap = _el('div', 'pool-row-acts');
    const bProbe = _el('button', 'btn sm', zh ? '探测' : 'Probe');
    bProbe.type = 'button';
    bProbe.dataset.act = 'fp-probe';
    bProbe.dataset.target = row.tk;
    actWrap.appendChild(bProbe);
    const bBase = _el('button', 'btn sm', zh ? '锁基线' : 'Pin Baseline');
    bBase.type = 'button';
    bBase.dataset.act = 'fp-baseline';
    bBase.dataset.target = row.tk;
    actWrap.appendChild(bBase);
    tdAct.appendChild(actWrap);
    tr.appendChild(tdAct);
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  body.appendChild(tbl);
}

function renderSimpleModels(force) {
  const host = document.getElementById('simpleModelsView');
  if (!host) return;
  const v = (snap && snap.verdict) || {};
  const ph = v.pool_health || {};
  if (!_changed('simple_models', { lang: lang, expert: expertMode, ph: ph, smoke: smokeResults }) && !force) return;
  host.textContent = '';

  const intents = [
    ['worker', 'models.intent.worker', 'models.intent.workerDesc'],
    ['review_pool', 'models.intent.review_pool', 'models.intent.review_poolDesc'],
    ['fast', 'models.intent.fast', 'models.intent.fastDesc']
  ];
  intents.forEach(function (item) {
    const roleKey = item[0];
    const info = ph[roleKey] || { status: 'empty', diagnosis: 'empty', primary_id: '', primary_label: '', backup_count: 0, scene_lines: [] };
    const diag = info.diagnosis || info.status || 'empty';
    const cardState = diag === 'blocked' ? 'degraded' : ((diag === 'timeout_starved' || diag === 'flaky_transport' || diag === 'defect_prone') ? 'warn' : (info.status || 'empty'));
    const card = _el('div', 'intent-card st-' + cardState);

    const head = _el('div', 'intent-head');
    const titleBox = _el('div');
    titleBox.appendChild(_el('div', 'intent-title', t(item[1])));
    titleBox.appendChild(_el('div', 'intent-desc', t(item[2])));
    head.appendChild(titleBox);
    const stKey = (diag === 'timeout_starved' || diag === 'flaky_transport' || diag === 'defect_prone' || diag === 'blocked')
      ? ('slo.status.' + diag)
      : (info.status === 'healthy' ? 'models.statusHealthy' : (info.status === 'degraded' ? 'models.statusDegraded' : (info.status === 'warn' ? 'models.statusWarn' : 'models.statusEmpty')));
    const stCls = (diag === 'timeout_starved' || diag === 'flaky_transport' || diag === 'defect_prone')
      ? 'st-partial_timeout'
      : (info.status === 'healthy' ? 'band-trusted' : (info.status === 'degraded' ? 'band-degraded' : 'band-standard'));
    head.appendChild(_el('span', 'pill ' + stCls, t(stKey)));
    card.appendChild(head);

    card.appendChild(_el('div', 'intent-primary', info.primary_label || t('backends.poolEmpty')));

    // Truthful per-scene SLO lines (never hides divergence inside one pool)
    const scenesBox = _el('div', 'intent-scenes');
    const slines = Array.isArray(info.scene_lines) ? info.scene_lines : [];
    if (!slines.length) {
      scenesBox.appendChild(_el('div', 'muted', t('models.noSceneData')));
    } else {
      slines.slice(0, 3).forEach(function (sl) {
        const srow = _el('div', 'intent-scene-row');
        const left = _el('div', 'pill-group');
        left.appendChild(_el('span', 'mono', sl.scene));
        if (sl.is_pinned) left.appendChild(_el('span', 'pill band-trusted', t('models.pinBadge')));
        srow.appendChild(left);
        if (sl.status) {
          const pCls = _sloPillClass(sl.status);
          let detail = t('slo.status.' + sl.status);
          if (sl.status === 'timeout_starved') detail += ' · ' + Math.round(Number(sl.timeout_rate_pct || 0)) + '%';
          else if (sl.status === 'healthy') detail += ' · ' + Math.round(Number(sl.ok_rate_pct || 0)) + '%' + (sl.p50_ms ? (' · ' + fmtMs(sl.p50_ms)) : '');
          else if (sl.status === 'warming_up') detail += ' (' + (sl.runs || 0) + ')';
          srow.appendChild(_el('span', 'pill ' + pCls, detail));
        } else {
          const bCls = sl.band === 'trusted' ? 'band-trusted' : ((sl.band === 'degraded' || sl.band === 'blocked') ? 'band-degraded' : 'band-standard');
          srow.appendChild(_el('span', 'pill ' + bCls, Number(sl.score || 0).toFixed(1) + ' · ' + (sl.band === 'blocked' ? t('models.leakBlocked') : t('models.band.' + (sl.band || 'standard')))));
        }
        scenesBox.appendChild(srow);
      });
    }
    card.appendChild(scenesBox);

    const foot = _el('div', 'intent-foot');
    const bkTxt = info.backup_count === 1
      ? t('models.backupsCountOne')
      : (info.backup_count > 1 ? t('models.backupsCount', { count: info.backup_count }) : t('models.noBackup'));
    foot.appendChild(_el('span', 'muted', bkTxt));
    const acts = _el('div', 'pool-row-acts');
    if (info.primary_id) {
      const sm = smokeResults[info.primary_id];
      if (sm) {
        acts.appendChild(_el('span', 'smoke-chip ' + (sm.ok ? 'ok' : 'err'), sm.ok ? t('models.smokeOk', { ms: fmtMs(sm.duration_ms) }) : t('models.smokeFail', { err: trunc(sm.error || 'err', 22) })));
      }
      const testBtn = _el('button', 'btn-sm icon-btn');
      testBtn.type = 'button';
      testBtn.appendChild(icoEl('bolt', 'ao-ico-sm'));
      testBtn.appendChild(_el('span', '', t('models.smokeBtn')));
      testBtn.dataset.act = 'pool-smoke';
      testBtn.dataset.target = info.primary_id;
      acts.appendChild(testBtn);
    }
    if (!expertMode && (info.status === 'degraded' || info.status === 'empty')) {
      const expBtn = _el('button', 'btn-sm', t('models.openExpert'));
      expBtn.type = 'button';
      expBtn.dataset.act = 'open-expert-models';
      acts.appendChild(expBtn);
    }
    foot.appendChild(acts);
    card.appendChild(foot);
    host.appendChild(card);
  });
}

function renderPluginsBadge() {
  const pc = (snap && snap.plugins_center) || {};
  const cnt = Number(pc.updates_available || 0);
  const el = document.getElementById('pluginsUpdateBadge');
  if (el) {
    el.textContent = String(cnt);
    el.classList.toggle('has-count', cnt > 0);
  }
}

function renderModelsBadge() {
  const v = (snap && snap.verdict) || {};
  let alertCnt = 0;
  if (typeof v.model_alert_count === 'number') {
    alertCnt = v.model_alert_count;
  } else {
    const scores = (snap && snap.scores) || [];
    alertCnt = scores.filter(function (s) {
      return (s.in_active_pool !== false) && (s.band === 'degraded' || s.flagship_leak_blocked);
    }).length;
  }
  ['modelsAlertBadge', 'mobileModelsAlertBadge'].forEach(function (bid) {
    const el = document.getElementById(bid);
    if (el) {
      el.textContent = String(alertCnt);
      el.classList.toggle('has-count', alertCnt > 0);
    }
  });
}

function renderOnboarding(force) {
  const host = document.getElementById('onboardingSlot');
  if (!host) return;
  const st = (snap && snap.stats) || {};
  const bks = (snap && snap.backends) || [];
  const readyCnt = bks.filter(function (b) { return (b.status || (b.available ? 'ready' : 'missing')) === 'ready'; }).length;
  const show = Number(st.runs_total || 0) === 0 || readyCnt === 0;
  if (!_changed('onboard', { lang: lang, show: show, ready: readyCnt }) && !force) return;
  host.textContent = '';
  if (!show) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');
  const card = _el('div', 'onboard-card');
  const head = _el('div', 'card-head');
  const titleWrap = _el('div');
  titleWrap.appendChild(_el('h2', '', t('onboard.title')));
  titleWrap.appendChild(_el('div', 'muted', t('onboard.sub')));
  head.appendChild(titleWrap);
  const acts = _el('div', 'controls');
  const b1 = _el('button', 'primary', t('onboard.scanBtn'));
  b1.type = 'button';
  b1.dataset.act = 'onboard-scan';
  const b2 = _el('button', '', t('onboard.hostBtn'));
  b2.type = 'button';
  b2.dataset.act = 'set-tab';
  b2.dataset.tab = 'system';
  acts.appendChild(b1);
  acts.appendChild(b2);
  head.appendChild(acts);
  card.appendChild(head);
  const steps = _el('div', 'onboard-steps');
  steps.appendChild(_el('div', 'onboard-step', t('onboard.step1')));
  steps.appendChild(_el('div', 'onboard-step', t('onboard.step2')));
  steps.appendChild(_el('div', 'onboard-step', t('onboard.step3')));
  card.appendChild(steps);
  host.appendChild(card);
}

function setBreakdownMode(mode) {
  curBreakdown = mode === 'repo' ? 'repo' : 'model';
  const mb = document.getElementById('bd-model-btn');
  const rb = document.getElementById('bd-repo-btn');
  if (mb) mb.classList.toggle('active', curBreakdown === 'model');
  if (rb) rb.classList.toggle('active', curBreakdown === 'repo');
  renderBreakdown(true);
}

function renderBreakdown(force) {
  const host = document.getElementById('breakdownBody');
  const cntEl = document.getElementById('breakdownCount');
  if (!host) return;
  const bd = (snap && snap.breakdowns) || {};
  const rawRows = curBreakdown === 'repo' ? (bd.by_repo || []) : (bd.by_model || []);
  const bq = (tableFilter.breakdownQ || '').toLowerCase();
  const rows = _sortRows(
    rawRows.filter(function (r) {
      if (!bq) return true;
      const hay = curBreakdown === 'repo' ? String(r.repo || '') : String(r.key || '');
      return hay.toLowerCase().indexOf(bq) >= 0;
    }),
    'breakdown',
    {
      name: function (r) { return curBreakdown === 'repo' ? String(r.repo || '') : String(r.key || ''); },
      runs: function (r) { return Number(r.runs || 0); },
      dur: function (r) { return Number(r.avg_duration_ms || 0); },
      shielded: function (r) { return Number(r.shielded_tokens || 0); },
      cost: function (r) { return Number(r.worker_cost_usd || 0); },
      cache: function (r) { return r.cache_hit_pct != null ? Number(r.cache_hit_pct) : -1; }
    },
    'runs',
    'desc'
  );
  if (!_changed('breakdown', { lang: lang, mode: curBreakdown, bq: bq, sort: sortState.breakdown || null, rows: rows }) && !force) return;
  host.textContent = '';
  if (cntEl) cntEl.textContent = String(rows.length);
  if (!rows.length) {
    host.appendChild(_el('div', 'empty', t('breakdown.empty')));
    return;
  }
  const tbl = _el('table', 'mobile-cards');
  const thead = _el('thead');
  const htr = _el('tr');
  const colSpecs = curBreakdown === 'repo'
    ? [['name', t('breakdown.repo')], ['runs', t('breakdown.runs')], ['dur', t('breakdown.avgDur')], ['shielded', t('breakdown.shielded')], ['cost', t('breakdown.cost')]]
    : [['name', t('breakdown.model')], ['runs', t('breakdown.runs')], ['dur', t('breakdown.avgDur')], ['shielded', t('breakdown.shielded')], ['cost', t('breakdown.cost')], ['cache', t('breakdown.cache')]];
  colSpecs.forEach(function (cs) { htr.appendChild(_sortThEl('breakdown', cs[0], cs[1], 'runs', 'desc')); });
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = _el('tbody');
  rows.forEach(function (r) {
    const tr = _el('tr');
    const c1 = _el('td', 'mono trunc-cell', curBreakdown === 'repo' ? (r.repo || '-') : (r.key || '-'));
    c1.dataset.label = colSpecs[0][1];
    tr.appendChild(c1);
    const c2 = _el('td', 'mono num nowrap', String(r.runs || 0) + ' (' + String(r.ok || 0) + '/' + String(r.failed || 0) + ')');
    c2.dataset.label = colSpecs[1][1];
    tr.appendChild(c2);
    const c3 = _el('td', 'mono num nowrap', fmtMs(r.avg_duration_ms));
    c3.dataset.label = colSpecs[2][1];
    tr.appendChild(c3);
    const c4 = _el('td', 'mono num nowrap', fmtTok(r.shielded_tokens));
    c4.dataset.label = colSpecs[3][1];
    tr.appendChild(c4);
    const c5 = _el('td', 'mono num nowrap', fmtUsd(r.worker_cost_usd));
    c5.dataset.label = colSpecs[4][1];
    tr.appendChild(c5);
    if (curBreakdown !== 'repo') {
      const c6 = _el('td', 'mono num nowrap', r.cache_hit_pct != null ? (Number(r.cache_hit_pct).toFixed(1) + '%') : '-');
      c6.dataset.label = colSpecs[5][1];
      tr.appendChild(c6);
    }
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  host.appendChild(tbl);
}

function _poolEntryId(entry) {
  if (typeof entry === 'string') return entry;
  if (entry && entry.group_id) return 'group:' + entry.group_id;
  if (entry && entry.backend && entry.model) return entry.backend + ':' + entry.model;
  return '';
}

function _allSelectableCandidates() {
  const base = Array.isArray(snap && snap.available_candidates) ? snap.available_candidates : [];
  const merged = [];
  const seen = {};
  base.concat(discoveredCandidates || []).forEach(function (c) {
    if (c && !seen[c]) { seen[c] = true; merged.push(c); }
  });
  return merged;
}

function _scoreSummaryForEntry(entry) {
  const scores = (snap && snap.scores) || [];
  if (!scores.length || !entry) return null;
  const b = String(entry.backend || '').toLowerCase();
  const m = String(entry.model || '').toLowerCase();
  const gid = entry.group_id ? String(entry.group_id).toLowerCase() : '';
  const sepIdx = m.indexOf(':');
  const mBase = sepIdx !== -1 ? m.slice(0, sepIdx) : m;
  const hits = scores.filter(function (s) {
    const tk = String(s.target_key || '').toLowerCase();
    if (gid && tk === ('group:' + b + '/' + gid)) return true;
    return tk.indexOf(':' + b + '/') !== -1 && (mBase && tk.indexOf(mBase) !== -1);
  });
  if (!hits.length) return null;
  hits.sort(function (a, b2) { return Number(a.score || 0) - Number(b2.score || 0); });
  return hits[0];
}

function _sloSummaryForEntry(entry, roleKey) {
  const slos = (snap && snap.slo_rows) || [];
  if (!slos.length) return null;
  const targetPrefix = entry.group_id
    ? ('group:' + (entry.backend || '') + '/' + entry.group_id)
    : ('ext:' + (entry.backend || '') + '/' + String(entry.model || '').split("/").pop().split(":")[0]);
  let hits = slos.filter(function (r) {
    return String(r.target_key || '').toLowerCase() === targetPrefix.toLowerCase() && (!roleKey || r.owned_role === roleKey);
  });
  if (!hits.length) {
    hits = slos.filter(function (r) {
      return String(r.target_key || '').toLowerCase() === targetPrefix.toLowerCase();
    });
  }
  if (!hits.length) return null;
  // Rank real issues first, then proven healthy ahead of warming_up so a 30-run healthy model is not hidden by a 4-run warming scene.
  const rank = { blocked: 0, defect_prone: 1, flaky_transport: 2, timeout_starved: 3, healthy: 4, warming_up: 5 };
  hits.sort(function (a, b2) { return (rank[a.status] != null ? rank[a.status] : 9) - (rank[b2.status] != null ? rank[b2.status] : 9); });
  return hits[0];
}

function renderModelsTab(force) {
  const editorHost = document.getElementById('rolePoolsEditor');
  const scHost = document.getElementById('scorecardBody');
  const rgHost = document.getElementById('routeGroupsBody');
  if (!editorHost || !scHost || !rgHost) return;

  const pools = (snap && snap.role_pool) || {};
  const slos = Array.isArray(snap && snap.slo_rows) ? snap.slo_rows : [];
  const scores = (snap && snap.scores) || [];
  const pins = (snap && snap.routing_pins) || {};
  const rgs = (snap && snap.route_groups) || [];
  const rPrefs = (snap && snap.routing_prefs) || {};
  const demotion = (rPrefs.quality_demotion === 'auto_same_tier' || rPrefs.quality_demotion === 'warn') ? rPrefs.quality_demotion : 'off';
  const allCands = _allSelectableCandidates();

  document.querySelectorAll('#demotionSeg button[data-mode]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.mode === demotion);
  });
  document.querySelectorAll('#scoreFilterChips button[data-sfilter]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.sfilter === curScoreFilter);
  });

  const stableSlos = slos.map(function (r) {
    return [
      r.target_key, r.scene, r.status, r.contract_fit, !!r.flagship_leak_blocked,
      !!r.in_active_pool, !!r.is_primary, r.runs || 0, r.active_timeouts || 0,
      r.outages || 0, r.defects || 0, Math.round(Number(r.p90_ms || 0))
    ];
  });
  const sig = {
    lang: lang,
    pools: pools,
    pins: pins,
    slos: stableSlos,
    scoresN: scores.length,
    rgs: rgs,
    demotion: demotion,
    sf: curScoreFilter,
    sq: tableFilter.scoresQ || '',
    sp: pages.scores,
    sort: sortState.scorecard || null,
    armed: armedScoreResetKey,
    cands: allCands,
    smoke: smokeResults
  };
  if (!_changed('models_tab', sig) && !force) return;

  // 0) Active Scene Pins bar (routing_pins.<scene>)
  const pinBar = document.getElementById('routingPinsBar');
  if (pinBar) {
    const pinEntries = Object.entries(pins || {});
    pinBar.textContent = '';
    if (!pinEntries.length) {
      pinBar.classList.add('tab-hidden');
    } else {
      pinBar.classList.remove('tab-hidden');
      pinBar.appendChild(_el('span', 'muted', t('models.pinsLabel') + ':'));
      pinEntries.forEach(function (kv) {
        const chip = _el('span', 'pin-chip');
        chip.appendChild(_el('span', '', kv[0] + ' → ' + kv[1]));
        const ub = _el('button', '');
        ub.type = 'button';
        ub.title = t('models.unpinBtn');
        ub.setAttribute('aria-label', t('models.unpinBtn'));
        ub.dataset.act = 'unpin-scene';
        ub.dataset.scene = kv[0];
        ub.appendChild(icoEl('x', 'ao-ico-sm'));
        chip.appendChild(ub);
        pinBar.appendChild(chip);
      });
    }
  }

  // 1) Interactive Role Pools Editor
  editorHost.textContent = '';
  const roleDefs = [
    ['worker', 'backends.workerPool'],
    ['review_pool', 'backends.reviewPool'],
    ['fast', 'backends.fastPool']
  ];
  roleDefs.forEach(function (rd) {
    const roleKey = rd[0];
    const titleKey = rd[1];
    const items = Array.isArray(pools[roleKey]) ? pools[roleKey] : [];
    const currentIds = items.map(_poolEntryId).filter(Boolean);
    const card = _el('div', 'pool-editor');
    const head = _el('div', 'pool-card-head');
    head.appendChild(_el('span', 'pool-title', t('models.intent.' + roleKey) + ' · ' + t(titleKey)));
    head.appendChild(_el('span', 'badge', String(items.length)));
    card.appendChild(head);

    if (!items.length) {
      card.appendChild(_el('div', 'muted', t('backends.poolEmpty')));
    } else {
      items.forEach(function (entry, idx) {
        const cid = _poolEntryId(entry);
        const row = _el('div', 'pool-row' + (idx === 0 ? ' primary' : ''));
        const main = _el('div', 'pool-row-main');
        const topLine = _el('div', 'pool-row-top');
        const leftTags = _el('div', 'pill-group');
        const rankPill = _el('span', 'pill' + (idx === 0 ? ' band-trusted' : ''), idx === 0 ? t('models.primaryBadge') : t('models.backupBadge', { n: idx }));
        leftTags.appendChild(rankPill);
        if (entry.billing) leftTags.appendChild(_el('span', 'pill', billingLabel(entry.billing)));
        topLine.appendChild(leftTags);
        const sloSum = _sloSummaryForEntry(entry, roleKey);
        if (sloSum) {
          topLine.appendChild(_el('span', 'pill ' + _sloPillClass(sloSum.status), t('slo.status.' + sloSum.status)));
        }
        main.appendChild(topLine);
        const labelTxt = entry.group_id
          ? ('group:' + entry.group_id + ' → ' + (entry.backend || '-') + '/' + (entry.model || '-'))
          : ((entry.backend || '-') + ':' + (entry.model || '-'));
        main.appendChild(_el('div', 'pool-row-model', labelTxt));
        const sm = smokeResults[cid];
        if (sm) {
          const smEl = _el('span', 'smoke-chip ' + (sm.ok ? 'ok' : 'err'), sm.ok ? t('models.smokeOk', { ms: fmtMs(sm.duration_ms) }) : t('models.smokeFail', { err: trunc(sm.error || 'err', 28) }));
          main.appendChild(smEl);
        }
        row.appendChild(main);

        const acts = _el('div', 'pool-row-acts');
        if (idx > 0) {
          const pBtn = _el('button', 'btn-sm', t('models.setPrimary'));
          pBtn.type = 'button';
          pBtn.dataset.act = 'pool-primary';
          pBtn.dataset.role = roleKey;
          pBtn.dataset.idx = String(idx);
          acts.appendChild(pBtn);

          const uBtn = _el('button', 'btn-sm icon-btn');
          uBtn.type = 'button';
          uBtn.title = t('models.moveUp');
          uBtn.setAttribute('aria-label', t('models.moveUp'));
          uBtn.appendChild(icoEl('up', 'ao-ico-sm'));
          uBtn.dataset.act = 'pool-move';
          uBtn.dataset.role = roleKey;
          uBtn.dataset.idx = String(idx);
          uBtn.dataset.delta = '-1';
          acts.appendChild(uBtn);
        }
        if (idx < items.length - 1) {
          const dBtn = _el('button', 'btn-sm icon-btn');
          dBtn.type = 'button';
          dBtn.title = t('models.moveDown');
          dBtn.setAttribute('aria-label', t('models.moveDown'));
          dBtn.appendChild(icoEl('down', 'ao-ico-sm'));
          dBtn.dataset.act = 'pool-move';
          dBtn.dataset.role = roleKey;
          dBtn.dataset.idx = String(idx);
          dBtn.dataset.delta = '1';
          acts.appendChild(dBtn);
        }
        const tBtn = _el('button', 'btn-sm icon-btn');
        tBtn.type = 'button';
        tBtn.appendChild(icoEl('bolt', 'ao-ico-sm'));
        tBtn.appendChild(_el('span', '', t('models.smokeBtn')));
        tBtn.dataset.act = 'pool-smoke';
        tBtn.dataset.target = cid;
        acts.appendChild(tBtn);

        if (roleKey === 'review_pool' || items.length > 1) {
          const rmBtn = _el('button', 'btn-sm danger icon-btn');
          rmBtn.type = 'button';
          rmBtn.title = t('models.removeBtn');
          rmBtn.setAttribute('aria-label', t('models.removeBtn'));
          rmBtn.appendChild(icoEl('x', 'ao-ico-sm'));
          rmBtn.dataset.act = 'pool-remove';
          rmBtn.dataset.role = roleKey;
          rmBtn.dataset.idx = String(idx);
          acts.appendChild(rmBtn);
        }
        row.appendChild(acts);
        card.appendChild(row);
      });
    }

    // Add candidate row
    const addChoices = allCands.filter(function (c) { return currentIds.indexOf(c) === -1; });
    const addRow = _el('div', 'pool-add-row');
    const sel = _el('select', 'pool-select');
    sel.id = 'pool-add-select-' + roleKey;
    const ph = _el('option', '', t('models.addPlaceholder'));
    ph.value = '';
    sel.appendChild(ph);
    addChoices.forEach(function (c) {
      const opt = _el('option', '', c);
      opt.value = c;
      sel.appendChild(opt);
    });
    const addBtn = _el('button', 'btn-sm', t('models.addBtn'));
    addBtn.type = 'button';
    addBtn.dataset.act = 'pool-add';
    addBtn.dataset.role = roleKey;
    if (!addChoices.length) addBtn.disabled = true;
    addRow.appendChild(sel);
    addRow.appendChild(addBtn);
    card.appendChild(addRow);
    editorHost.appendChild(card);
  });

  // 2) 4-Channel SLO Health Diagnostics Table (factual metrics + group:* resolved_model breakdown)
  scHost.textContent = '';
  const sq = (tableFilter.scoresQ || '').toLowerCase();
  const baseFiltered = slos.filter(function (r) {
    if (curScoreFilter === 'active' && !r.in_active_pool) return false;
    if (curScoreFilter === 'timeout_starved' && r.status !== 'timeout_starved') return false;
    if (curScoreFilter === 'issues' && r.status !== 'flaky_transport' && r.status !== 'defect_prone') return false;
    if (curScoreFilter === 'blocked' && r.status !== 'blocked' && !r.flagship_leak_blocked) return false;
    if (curScoreFilter === 'healthy' && r.status !== 'healthy') return false;
    if (sq) {
      const rmNames = (r.resolved_models || []).map(function (x) { return x.model; }).join(' ');
      const hay = [r.target_key, r.scene, r.status, r.contract_fit, rmNames].join(' ').toLowerCase();
      if (hay.indexOf(sq) < 0) return false;
    }
    return true;
  });
  const sloRank = function (r) {
    const m = { blocked: 0, defect_prone: 1, flaky_transport: 2, timeout_starved: 3, warming_up: 4, healthy: 5 };
    return m[r.status] != null ? m[r.status] : 9;
  };
  const filteredSlos = sortState.scorecard
    ? _sortRows(baseFiltered, 'scorecard', {
        target: function (r) { return String(r.target_key || ''); },
        scene: function (r) { return String(r.scene || ''); },
        status: function (r) { return sloRank(r); },
        success: function (r) { return Number(r.ok_rate_pct || 0); },
        channels: function (r) { return Number(r.active_timeouts || 0) + Number(r.outages || 0) + Number(r.defects || 0); },
        latency: function (r) { return Number(r.p90_ms || r.p50_ms || 0); }
      })
    : baseFiltered.slice();

  const scTotalPages = Math.max(1, Math.ceil(filteredSlos.length / PAGE_SIZE));
  if (pages.scores > scTotalPages) pages.scores = scTotalPages;
  if (pages.scores < 1) pages.scores = 1;

  if (!filteredSlos.length) {
    const scEmptyKey = (slos.length && (sq || curScoreFilter !== 'all')) ? 'models.noScoresMatch' : 'models.noScores';
    scHost.appendChild(_el('div', 'empty', t(scEmptyKey)));
    _renderPager('scorecardPager', 'scores', 0, 1, 0);
  } else {
    const tbl = _el('table', 'mobile-cards');
    const thead = _el('thead');
    const htr = _el('tr');
    const hCols = [
      t('slo.colTarget'), t('slo.colScene'), t('slo.colStatus'),
      t('slo.colSuccess'), t('slo.colChannels'), t('slo.colLatency'),
      t('slo.colActions')
    ];
    const sortKeys = ['target', 'scene', 'status', 'success', 'channels', 'latency'];
    sortKeys.forEach(function (sk, idx) { htr.appendChild(_sortThEl('scorecard', sk, hCols[idx])); });
    htr.appendChild(_el('th', '', hCols[6]));
    thead.appendChild(htr);
    tbl.appendChild(thead);
    const tbody = _el('tbody');
    const scOffset = (pages.scores - 1) * PAGE_SIZE;
    filteredSlos.slice(scOffset, scOffset + PAGE_SIZE).forEach(function (r) {
      const tr = _el('tr');
      const tdT = _el('td', 'mono');
      tdT.dataset.label = hCols[0];
      const topWrap = _el('div', 'pill-group');
      topWrap.appendChild(_el('span', '', r.target_key || '-'));
      if (!r.in_active_pool) topWrap.appendChild(_el('span', 'pill', t('models.historicalBadge')));
      if (r.is_pinned) topWrap.appendChild(_el('span', 'pill band-trusted', t('models.pinBadge')));
      if (r.flagship_leak_blocked) topWrap.appendChild(_el('span', 'pill band-degraded', t('models.leakBlocked')));
      tdT.appendChild(topWrap);
      if (r.is_group && Array.isArray(r.resolved_models) && r.resolved_models.length) {
        const sub = _el('div', 'rm-sublist');
        r.resolved_models.slice(0, 3).forEach(function (rm) {
          const txt = rm.model + ' · ' + rm.ok + '/' + rm.runs + (rm.timeouts ? (' (' + rm.timeouts + 'T/O)') : '');
          sub.appendChild(_el('span', 'rm-chip', txt));
        });
        tdT.appendChild(sub);
      }
      tr.appendChild(tdT);

      const tdS = _el('td');
      tdS.dataset.label = hCols[1];
      tdS.appendChild(_el('span', 'pill', r.scene || '-'));
      tr.appendChild(tdS);

      const tdSt = _el('td');
      tdSt.dataset.label = hCols[2];
      const stWrap = _el('div', 'pill-group');
      stWrap.appendChild(_el('span', 'pill ' + _sloPillClass(r.status), t('slo.status.' + (r.status || 'healthy'))));
      if (r.contract_fit === 'unschedulable_for_mcp_sync') {
        stWrap.appendChild(_el('span', 'pill st-partial_timeout', t('slo.contract.mcpUnsuitable')));
      } else if (r.contract_fit === 'tight') {
        stWrap.appendChild(_el('span', 'pill', t('slo.contract.tight')));
      }
      if (r.anomaly && r.anomaly.marker) {
        const an = r.anomaly;
        const aPill = _el('span', 'pill st-partial_timeout', t('anom.' + String(an.marker)) + ' (' + t('anom.conf.' + String(an.confidence || 'medium')) + ')');
        const sumTxt = (lang === 'zh' ? an.summary_zh : an.summary_en) || '';
        const nextTxt = (lang === 'zh' ? an.suggested_next_step_zh : an.suggested_next_step_en) || '';
        aPill.title = sumTxt + (nextTxt ? (' — ' + nextTxt) : '');
        stWrap.appendChild(aPill);
      }
      tdSt.appendChild(stWrap);
      tr.appendChild(tdSt);

      const okPct = clampPct(Number(r.ok_rate_pct || 0));
      const tdOk = _el('td', 'mono num');
      tdOk.dataset.label = hCols[3];
      const sw = _el('div', 'score-bar-wrap');
      const track = _el('div', 'bar-track');
      const fill = _el('div', 'bar-fill ' + (r.status === 'blocked' ? 'err' : (r.status === 'healthy' ? 'ok' : (r.status === 'warming_up' ? 'accent' : 'warn'))));
      fill.style.width = okPct + '%';
      track.appendChild(fill);
      sw.appendChild(track);
      sw.appendChild(_el('span', 'nowrap', Math.round(okPct) + '% (' + String(r.runs || 0) + ')'));
      tdOk.appendChild(sw);
      tr.appendChild(tdOk);

      const tdCh = _el('td', 'mono num nowrap', String(r.active_timeouts || 0) + ' / ' + String(r.outages || 0) + ' / ' + String(r.defects || 0));
      tdCh.dataset.label = hCols[4];
      tr.appendChild(tdCh);

      const p50Txt = r.p50_ms != null ? fmtMs(r.p50_ms) : '-';
      const p90Txt = r.p90_ms != null ? fmtMs(r.p90_ms) : '-';
      const costTxt = r.avg_cost_usd != null ? fmtUsd(r.avg_cost_usd) : '-';
      const tdLat = _el('td', 'mono num nowrap', p50Txt + ' / ' + p90Txt + ' · ' + costTxt);
      tdLat.dataset.label = hCols[5];
      tr.appendChild(tdLat);

      const tdA = _el('td');
      tdA.dataset.label = hCols[6];
      const actWrap = _el('div', 'pool-row-acts');
      if (r.flagship_leak_blocked) {
        const ub = _el('button', 'btn-sm', t('models.unblockBtn'));
        ub.type = 'button';
        ub.dataset.act = 'score-unblock';
        ub.dataset.targetKey = r.target_key || '';
        actWrap.appendChild(ub);
      }
      const armKey = 'one:' + String(r.target_key || '') + '::' + String(r.scene || '');
      const isArmedRow = armedScoreResetKey === armKey;
      const rb = _el('button', 'btn-sm danger nowrap' + (isArmedRow ? ' armed' : ''), isArmedRow ? t('slo.resetConfirm') : t('slo.resetBtn'));
      rb.type = 'button';
      rb.dataset.act = 'score-reset';
      rb.dataset.targetKey = r.target_key || '';
      rb.dataset.scene = r.scene || '';
      actWrap.appendChild(rb);
      tdA.appendChild(actWrap);
      tr.appendChild(tdA);
      tbody.appendChild(tr);
    });
    tbl.appendChild(tbody);
    scHost.appendChild(tbl);
    _renderPager('scorecardPager', 'scores', filteredSlos.length, pages.scores, 0);
  }

  // 3) Route Groups
  rgHost.textContent = '';
  const rgCnt = document.getElementById('routeGroupsCount');
  if (rgCnt) rgCnt.textContent = String(rgs.length);
  if (!rgs.length) {
    rgHost.appendChild(_el('div', 'empty', t('models.noRouteGroups')));
  } else {
    const grid = _el('div', 'rg-grid');
    rgs.forEach(function (g) {
      const card = _el('div', 'rg-card');
      const head = _el('div', 'pool-card-head');
      head.appendChild(_el('span', 'mono pool-title', 'group:' + (g.group_id || '-')));
      head.appendChild(_el('span', 'pill', g.capability_band || 'read'));
      card.appendChild(head);
      card.appendChild(_el('div', 'mono muted', (g.backend || '-') + ' / ' + (g.model || '-')));
      const pills = _el('div', 'pill-group');
      if (g.billing) pills.appendChild(_el('span', 'pill', billingLabel(g.billing)));
      if (g.cache_sticky === true) pills.appendChild(_el('span', 'pill band-trusted', t('models.sticky')));
      if (g.resolved_model_observable === true) pills.appendChild(_el('span', 'pill band-trusted', t('models.observable')));
      else if (g.resolved_model_observable === false) pills.appendChild(_el('span', 'pill', t('models.opaque')));
      card.appendChild(pills);
      grid.appendChild(card);
    });
    rgHost.appendChild(grid);
  }
  renderPeersCards(force);
}

let peerProbeResults = {};
function renderPeersCards(force) {
  const host = document.getElementById('peersBody');
  const cnt = document.getElementById('peersCount');
  if (!host) return;
  const peers = Array.isArray(snap && snap.peers) ? snap.peers : [];
  if (cnt) cnt.textContent = String(peers.length);
  if (!_changed('peers_cards', { lang: lang, peers: peers, probes: peerProbeResults }) && !force) return;
  host.textContent = '';
  if (!peers.length) {
    const emp = _el('div', 'empty');
    _appendInlineCode(emp, t('peers.empty'));
    host.appendChild(emp);
    return;
  }
  const grid = _el('div', 'rg-grid');
  peers.forEach(function (p) {
    const card = _el('div', 'rg-card');
    const head = _el('div', 'pool-card-head');
    head.appendChild(_el('span', 'mono pool-title', 'peer:' + (p.id || '-')));
    const pBtn = _el('button', 'btn-sm', t('peers.probeBtn'));
    pBtn.type = 'button';
    pBtn.dataset.act = 'probe-peer';
    pBtn.dataset.peerId = String(p.id || '');
    pBtn.dataset.localOnly = '1';
    head.appendChild(pBtn);
    card.appendChild(head);
    card.appendChild(_el('div', 'mono muted', String(p.url || '-') + (p.default_model ? (' · ' + p.default_model) : '')));
    const pills = _el('div', 'pill-group');
    pills.appendChild(_el('span', 'pill', p.capability_band || 'read'));
    pills.appendChild(_el('span', 'pill', p.allow_l2_patch ? t('peers.l2On') : t('peers.l1Only')));
    pills.appendChild(_el('span', 'pill ' + (p.token_env_set ? 'band-trusted' : 'st-missing'), p.token_env_set ? t('peers.tokenSet') : t('peers.tokenMissing')));
    const pr = peerProbeResults[p.id];
    if (pr) {
      pills.appendChild(_el('span', 'pill ' + (pr.ok ? 'band-trusted' : 'band-degraded'), pr.ok ? t('peers.probeOk', { ms: fmtMs(pr.latency_ms) }) : t('peers.probeFail', { err: trunc(pr.error || 'err', 30) })));
    }
    card.appendChild(pills);
    grid.appendChild(card);
  });
  host.appendChild(grid);
}

async function probePeerUi(peerId, btnEl) {
  if (!peerId) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/peers/probe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ peer_id: peerId })
    });
    peerProbeResults[peerId] = res || { ok: false, error: 'no_response' };
    renderPeersCards(true);
    showToast(res && res.ok ? t('peers.probeOk', { ms: fmtMs(res.latency_ms) }) : t('peers.probeFail', { err: (res && res.error) || 'err' }), res && res.ok ? 'ok' : 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function setPluginsSub(sub) {
  curPluginsSub = sub === 'scenes' ? 'scenes' : 'plugins';
  const pb = document.getElementById('sub-plugins-btn');
  const sb = document.getElementById('sub-scenes-btn');
  const pw = document.getElementById('pluginsWrap');
  const hc = document.getElementById('pluginsHeadControls');
  const sw = document.getElementById('scenesWrap');
  if (pb) pb.classList.toggle('active', curPluginsSub === 'plugins');
  if (sb) sb.classList.toggle('active', curPluginsSub === 'scenes');
  if (pw) pw.classList.toggle('tab-hidden', curPluginsSub !== 'plugins');
  if (hc) hc.classList.toggle('tab-hidden', curPluginsSub !== 'plugins');
  if (sw) sw.classList.toggle('tab-hidden', curPluginsSub !== 'scenes');
  renderScenesCatalog(true);
}

function renderScenesCatalog(force) {
  const host = document.getElementById('scenesBody');
  const cntEl = document.getElementById('scenesSubCount');
  if (!host) return;
  const rawList = Array.isArray(snap && snap.scenes) ? snap.scenes : [];
  if (cntEl) cntEl.textContent = '(' + rawList.length + ')';
  document.querySelectorAll('#scenesFilterChips button[data-scfilter]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.scfilter === tableFilter.scenesF);
  });
  const sq = (tableFilter.scenesQ || '').toLowerCase();
  const sf = tableFilter.scenesF || 'all';
  const enriched = rawList.map(function (sc) {
    const sname = sc.name || '-';
    const poolName = sname === 'fast' ? 'fast' : ((sname === 'review-diff' || sname === 'check-plan' || sname === 'independent-plan') ? 'review_pool' : 'worker');
    return Object.assign({}, sc, { _pool: poolName });
  }).filter(function (sc) {
    if (sf === 'write' && sc.access !== 'write') return false;
    if (sf !== 'all' && sf !== 'write' && sc._pool !== sf) return false;
    if (sq) {
      const hay = [sc.name, sc._pool, sc.access, sc.trust, sc.source, sc.description].join(' ').toLowerCase();
      if (hay.indexOf(sq) < 0) return false;
    }
    return true;
  });
  const list = _sortRows(enriched, 'scenes', {
    name: function (s) { return String(s.name || ''); },
    pool: function (s) { return String(s._pool || ''); },
    access: function (s) { return String(s.access || 'read'); },
    trust: function (s) { return String(s.trust || 'read'); },
    rounds: function (s) { return Number(s.max_rounds || 0); },
    source: function (s) { return String(s.source || 'builtin'); }
  }, 'name', 'asc');
  const scSig = list.map(function (s) { return [s.name, s.access, s.trust, s.max_rounds, s.source, s.description]; });
  if (!_changed('scenes_cat', { lang: lang, sub: curPluginsSub, sq: sq, sf: sf, sort: sortState.scenes || null, rows: scSig }) && !force) return;
  host.textContent = '';
  if (!list.length) {
    host.appendChild(_el('div', 'empty', t('scenes.empty')));
    return;
  }
  const tbl = _el('table', 'mobile-cards');
  const thead = _el('thead');
  const htr = _el('tr');
  const cols = [t('scenes.colName'), t('scenes.colPool'), t('scenes.colAccess'), t('scenes.colTrust'), t('scenes.colRounds'), t('scenes.colSource'), t('scenes.colDesc')];
  ['name', 'pool', 'access', 'trust', 'rounds', 'source'].forEach(function (k, idx) {
    htr.appendChild(_sortThEl('scenes', k, cols[idx], 'name', 'asc'));
  });
  htr.appendChild(_el('th', '', cols[6]));
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = _el('tbody');
  list.forEach(function (sc) {
    const tr = _el('tr');
    const td1 = _el('td', 'mono'); td1.dataset.label = cols[0]; td1.appendChild(_el('span', 'pill', sc.name || '-')); tr.appendChild(td1);
    const td2 = _el('td', 'mono', sc._pool); td2.dataset.label = cols[1]; tr.appendChild(td2);
    const accVal = sc.access || 'read';
    const accLbl = (lang === 'zh' && I18N.zh['scenes.access.' + accVal]) ? I18N.zh['scenes.access.' + accVal] : accVal;
    const td3 = _el('td'); td3.dataset.label = cols[2]; td3.appendChild(_el('span', 'pill', accLbl)); tr.appendChild(td3);
    const trustVal = sc.trust || 'read';
    const trustLbl = (lang === 'zh' && I18N.zh['scenes.trust.' + trustVal]) ? I18N.zh['scenes.trust.' + trustVal] : trustVal;
    const td4 = _el('td'); td4.dataset.label = cols[3]; td4.appendChild(_el('span', 'pill', trustLbl)); tr.appendChild(td4);
    const td5 = _el('td', 'mono num', sc.max_rounds ? String(sc.max_rounds) : '-'); td5.dataset.label = cols[4]; tr.appendChild(td5);
    const srcVal = sc.source || 'builtin';
    const srcLbl = (lang === 'zh' && I18N.zh['scenes.source.' + srcVal]) ? I18N.zh['scenes.source.' + srcVal] : srcVal;
    const td6 = _el('td', 'mono muted', srcLbl); td6.dataset.label = cols[5]; tr.appendChild(td6);
    const descKey = 'scenes.desc.' + (sc.name || '');
    const dictDesc = (I18N[lang] && I18N[lang][descKey]) || (I18N.en && I18N.en[descKey]) || '';
    const td7 = _el('td', '', sc.description || dictDesc || '-'); td7.dataset.label = cols[6]; tr.appendChild(td7);
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  host.appendChild(tbl);
}

async function submitFeedback(runId, dir, targetKey, scene, isGray, btnEl) {
  if (!runId || !dir) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ run_id: runId, direction: dir, target_key: targetKey || undefined, scene: scene || undefined, gray: !!isGray })
    });
    if (res && res.ok) {
      const deltaStr = (Number(res.score_delta || 0) >= 0 ? '+' : '') + Number(res.score_delta || 0).toFixed(1);
      showToast(t(dir === 'up' ? 'feedback.savedUp' : 'feedback.savedDown', { score: Number(res.score || 0).toFixed(1), delta: deltaStr }), 'ok');
      _clearSigs();
      await refresh(false);
      if (drawerState && drawerState.kind === 'event') renderDrawer();
    } else if (res && res.reason === 'already_recorded') {
      showToast(t('feedback.already'), 'ok');
    } else if (res && res.reason === 'local_learning_disabled') {
      showToast(t('feedback.disabled'), 'err');
    } else {
      showToast((res && (res.error || res.reason)) || 'Error', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function updatePoolCandidates(role, nextIds, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/pools/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: role, candidates: nextIds })
    });
    if (res && res.ok) {
      showToast(t('models.poolSaved', { role: role }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Failed to update pool', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function runSmokeProbeUi(target, btnEl) {
  if (!target) return;
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('models.testing'); }
  try {
    const res = await api('/api/pools/smoke', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: target })
    });
    smokeResults[target] = res || { ok: false, error: 'no_response' };
    showToast(res && res.ok ? t('models.smokeOk', { ms: fmtMs(res.duration_ms) }) : t('models.smokeFail', { err: (res && res.error) || 'error' }), res && res.ok ? 'ok' : 'err');
    renderSimpleModels(true);
    renderModelsTab(true);
  } catch (err) {
    smokeResults[target] = { ok: false, error: String(err) };
    showToast(String(err), 'err');
    renderSimpleModels(true);
    renderModelsTab(true);
  }
}

async function scanInstalledModelsUi(btnEl) {
  const orig = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('models.scanning'); }
  try {
    const res = await api('/api/pools/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    });
    if (res && res.ok) {
      discoveredCandidates = Array.isArray(res.candidates) ? res.candidates : [];
      showToast(t('models.scanDone', { count: discoveredCandidates.length }), 'ok');
      renderModelsTab(true);
    } else {
      showToast((res && res.error) || 'Scan failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

async function saveDemotionPrefUi(mode, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/routing/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ quality_demotion: mode })
    });
    if (res && res.ok) {
      showToast(t('models.demotionSaved', { mode: mode }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function clearArmedScoreReset() {
  armedScoreResetKey = '';
  if (armedScoreResetTimer) { clearTimeout(armedScoreResetTimer); armedScoreResetTimer = null; }
  document.querySelectorAll('button[data-act="score-reset"], button[data-act="reset-all-scores"]').forEach(function (b) {
    b.classList.remove('armed');
    if (b.dataset.act === 'reset-all-scores') b.textContent = t('slo.resetAllBtn');
    else b.textContent = t('slo.resetBtn');
  });
}

async function resetScoreUi(targetKey, allFlag, btnEl, sceneName) {
  if (!btnEl) return;
  const armId = allFlag ? '__ALL__' : ('one:' + String(targetKey || '') + '::' + String(sceneName || ''));
  if (armedScoreResetKey !== armId) {
    clearArmedScoreReset();
    armedScoreResetKey = armId;
    btnEl.classList.add('armed');
    btnEl.textContent = allFlag ? t('slo.resetAllConfirm') : t('slo.resetConfirm');
    armedScoreResetTimer = setTimeout(clearArmedScoreReset, 5000);
    return;
  }
  clearArmedScoreReset();
  btnEl.disabled = true;
  refreshSeq++;
  try {
    const res = await api('/api/slo/reset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(allFlag ? { all: true } : { target_key: targetKey, scene: sceneName || '' })
    });
    if (res && res.ok) {
      showToast(allFlag ? t('slo.resetAllDone') : t('slo.resetDone', { target: targetKey + (sceneName ? (' @ ' + sceneName) : '') }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Reset failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    btnEl.disabled = false;
  }
}

async function unblockScoreUi(targetKey, btnEl) {
  if (!targetKey) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/scores/unblock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_key: targetKey })
    });
    if (res && res.ok) {
      showToast(t('models.unblockDone', { target: targetKey }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Unblock failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function _formatPoolCard(titleKey, items) {
  const list = Array.isArray(items) ? items : [];
  let inner = '';
  if (!list.length) {
    inner = '<span class="muted">' + esc(t('backends.poolEmpty')) + '</span>';
  } else {
    inner = '<div class="pill-group">' + list.map(function (entry) {
      if (typeof entry === 'string') return '<span class="pill">' + esc(entry) + '</span>';
      const label = entry.group_id
        ? ('group:' + entry.group_id + ' → ' + (entry.backend || '-') + '/' + (entry.model || '-'))
        : ((entry.backend || '-') + '/' + (entry.model || '-'));
      const band = entry.capability_band ? (' · ' + entry.capability_band) : '';
      return '<span class="pill">' + esc(label + band) + '</span>';
    }).join('') + '</div>';
  }
  return '<div class="pool-card"><div class="pool-card-head"><span class="pool-title">' + esc(t(titleKey)) + '</span><span class="badge">' + list.length + '</span></div>' + inner + '</div>';
}

function renderBackends(force) {
  const list = (snap && snap.backends) || [];
  const pools = (snap && snap.role_pool) || {};
  const bf = tableFilter.backendsF || 'all';
  document.querySelectorAll('#backendsFilterChips button[data-bfilter]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.bfilter === bf);
  });
  if (!_changed('backends', { lang: lang, bf: bf, sort: sortState.backends || null, list: list, pools: pools }) && !force) return;
  const filtered = list.filter(function (b) {
    const st = b.status || (b.available ? 'ready' : 'missing');
    return bf === 'all' || st === bf;
  });
  const sorted = sortState.backends
    ? _sortRows(filtered, 'backends', {
        name: function (b) { return String(b.name || ''); },
        status: function (b) { return String(b.status || (b.available ? 'ready' : 'missing')); },
        worker: function (b) { return String(b.default_worker_model || ''); }
      })
    : filtered.slice().sort(function (a, b) {
        const sa = (a.status || (a.available ? 'ready' : 'missing')) === 'ready' ? 0 : 1;
        const sb = (b.status || (b.available ? 'ready' : 'missing')) === 'ready' ? 0 : 1;
        return sa - sb;
      });
  const tblHtml = !sorted.length
    ? '<div class="empty">' + esc(t('backends.empty')) + '</div>'
    : ('<div class="table-scroll"><table class="mobile-cards"><thead><tr>' +
      sortThHtml('backends', 'name', t('backends.backend')) +
      sortThHtml('backends', 'status', t('backends.status')) +
      '<th>' + esc(t('ro.col')) + '</th>' +
      sortThHtml('backends', 'worker', t('backends.boundWorker')) +
      '<th>' + esc(t('backends.notes')) + '</th></tr></thead><tbody>' +
      sorted.map(function (b) {
        const st = b.status || (b.available ? 'ready' : 'missing');
        const rowCls = st === 'ready' ? '' : ' class="row-dim"';
        const billPill = (b.billing && b.billing !== 'api') ? ('<span class="pill">' + esc(billingLabel(b.billing)) + '</span>') : '';
        const roTier = String(b.ro_guard_tier || 'post_run_audit');
        const roCls = (roTier === 'os_sandbox' || roTier === 'runtime_hook' || roTier === 'toolless_api') ? ' band-trusted' : '';
        const roLabel = t('ro.' + roTier) !== ('ro.' + roTier) ? t('ro.' + roTier) : roTier;
        const locNote = (lang === 'zh' && I18N.zh['backends.note.' + b.name]) ? I18N.zh['backends.note.' + b.name] : (b.cold_start_note || '-');
        return '<tr' + rowCls + '><td data-label="' + esc(t('backends.backend')) + '"><div class="pill-group"><span class="mono">' + esc(b.name) + '</span>' + billPill + '</div></td>' +
          '<td data-label="' + esc(t('backends.status')) + '"><span class="pill st-' + esc(st) + '">' + esc(statusLabel(st)) + '</span></td>' +
          '<td data-label="' + esc(t('ro.col')) + '"><span class="pill' + roCls + '">' + esc(roLabel) + '</span></td>' +
          '<td class="mono nowrap" data-label="' + esc(t('backends.boundWorker')) + '">' + esc(b.default_worker_model || '-') + '</td>' +
          '<td class="muted" data-label="' + esc(t('backends.notes')) + '">' + renderInlineCodeHtml(locNote) + '</td></tr>';
      }).join('') + '</tbody></table></div>');
  const poolDetails = '<details class="raw-details"><summary>' + esc(t('backends.rawPools')) + '</summary><pre class="mono">' + esc(JSON.stringify(pools, null, 2)) + '</pre></details>';
  document.getElementById('backendsBody').innerHTML = tblHtml + poolDetails;
}

function renderGuardrails(force) {
  const g = (snap && snap.guardrails) || {};
  const sn = (snap && snap.snippets) || {};
  if (!_changed('guardrails', { lang: lang, g: g, snip: activeSnipKey }) && !force) return;
  clearArmedReset();
  const breakerEntries = Object.keys((g.breaker && g.breaker.entries) || {}).length;
  const roundsEntries = Object.keys(g.rounds || {}).length;
  document.getElementById('guardrailsBody').innerHTML =
    '<div class="summary-list">' +
    '<span>' + esc(t('guard.breakerSummary')) + ': <strong class="mono num">' + breakerEntries + '</strong></span>' +
    '<span>' + esc(t('guard.roundsSummary')) + ': <strong class="mono num">' + roundsEntries + '</strong></span>' +
    '</div>' +
    '<div class="controls" style="justify-content:space-between;gap:8px;margin-top:4px;"><div class="muted mono" style="font-size:11px;overflow-wrap:anywhere;">' + esc(t('guard.stateDir')) + ': ' + esc(g.state_dir || '-') + '</div>' +
    (g.state_dir ? ('<button type="button" class="btn-sm" data-act="copy-text" data-copy-text="' + esc(g.state_dir) + '" data-orig-label="' + esc(t('plugins.copy')) + '">' + esc(t('plugins.copy')) + '</button>') : '') + '</div>' +
    '<details class="raw-details"><summary>' + esc(t('guard.rawState')) + '</summary><pre class="mono">breaker.json: ' + esc(JSON.stringify(g.breaker || {}, null, 2)) + '\n\nrounds.json: ' + esc(JSON.stringify(g.rounds || {}, null, 2)) + '</pre></details>';

  const snipKeys = [
    ['antigravity', 'guard.antigravity'],
    ['claude_code', 'guard.claudeCode'],
    ['codex', 'guard.codex'],
    ['claude_code_hook', 'guard.claudeHook'],
    ['cursor', 'guard.cursor'],
    ['cursor_hook', 'guard.cursorHook']
  ];
  const activePair = snipKeys.find(function (p) { return p[0] === activeSnipKey; }) || snipKeys[0];
  const chips = snipKeys.map(function (pair) {
    const on = activeSnipKey === pair[0];
    return '<button type="button" class="chip-btn' + (on ? ' active' : '') + '" aria-pressed="' + (on ? 'true' : 'false') + '" data-act="show-snip" data-snip="' + pair[0] + '">' + esc(t(pair[1])) + '</button>';
  }).join('');
  const snipText = sn[activeSnipKey] || sn.antigravity || '';
  if (snap && snap.access_context === 'remote' && !Object.keys(sn || {}).length) {
    document.getElementById('snippetsBody').innerHTML = '<div class="muted" style="font-size:12px;">' + esc(t('remote.snippetsHiddenNote')) + '</div>';
  } else {
    document.getElementById('snippetsBody').innerHTML =
      '<div class="chip-bar" style="margin-bottom:8px;">' + chips + '</div>' +
      '<div class="code-box"><div class="code-box-head"><span class="mono">' + esc(t(activePair[1])) + '</span>' +
      '<button type="button" class="btn-sm" id="snipCopyBtn" data-act="copy-text" data-copy-text="' + esc(snipText) + '" data-orig-label="' + esc(t('plugins.copy')) + '">' + esc(t('plugins.copy')) + '</button>' +
      '</div><pre id="snipCode" class="mono">' + esc(snipText) + '</pre></div>';
  }
}

let mobileLinkRevealed = false;
let armedRotateKey = false;
let armedRotateTimer = null;

function renderAccessContext() {
  const ctx = (snap && snap.access_context) || 'local';
  const isRemote = ctx === 'remote';
  const badge = document.getElementById('accessCtxBadge');
  const logoutBtn = document.getElementById('remoteLogoutBtn');
  if (badge) {
    badge.textContent = '';
    badge.style.display = 'inline-flex';
    badge.style.alignItems = 'center';
    badge.style.gap = '4px';
    if (isRemote) {
      badge.appendChild(icoEl('lock', 'ao-ico-sm'));
      badge.appendChild(document.createTextNode(t('ctx.remote')));
      badge.style.borderColor = 'var(--warn)';
      badge.style.color = 'var(--warn)';
    } else {
      badge.textContent = t('ctx.local');
      badge.style.borderColor = '';
      badge.style.color = '';
    }
  }
  if (logoutBtn) {
    logoutBtn.style.display = isRemote ? 'inline-flex' : 'none';
  }
  const verBadge = document.querySelector('.sidebar-brand-meta .ver-badge');
  if (verBadge) {
    verBadge.textContent = isRemote ? (t('ctx.remote')) : t('app.badge');
  }
}

function renderRemoteAccess(force) {
  const host = document.getElementById('remoteAccessBody');
  if (!host) return;
  const ctx = (snap && snap.access_context) || 'local';
  const isRemote = ctx === 'remote';
  const ra = (snap && snap.remote_access) || {};
  const sig = { lang: lang, ctx: ctx, ra: ra, rev: mobileLinkRevealed, armed: armedRotateKey };
  if (!_changed('remote_access', sig) && !force) return;
  host.textContent = '';
  const box = _el('div', 'policy-card');
  box.style.marginBottom = '14px';
  const head = _el('div', 'card-head');
  const h3 = _el('h3', '', t('remote.title'));
  h3.style.margin = '0';
  head.appendChild(h3);
  const modeText = ra.lan ? t('remote.modeLan') : (ra.public_url ? t('remote.modeProxy') : t('remote.modeLoopback'));
  const pills = _el('div', 'pill-group');
  pills.appendChild(_el('span', 'pill' + (ra.lan || ra.public_url ? ' band-trusted' : ''), modeText));
  pills.appendChild(_el('span', 'pill', ra.tls ? t('remote.tlsOn') : t('remote.tlsOff')));
  head.appendChild(pills);
  box.appendChild(head);
  const desc = _el('div', 'muted', t('remote.desc'));
  desc.style.fontSize = '12px';
  desc.style.margin = '6px 0 10px';
  box.appendChild(desc);

  const keyTxt = ra.key_source === 'env' ? t('remote.keyEnv') : (ra.key_source === 'file' ? t('remote.keyFile') : t('remote.keyNone'));
  const metaRow = _el('div', 'summary-list');
  const kSpan = _el('span', '', t('remote.keyLabel') + ': ');
  kSpan.appendChild(_el('strong', 'mono', keyTxt));
  metaRow.appendChild(kSpan);
  if (ra.public_url) {
    const pSpan = _el('span', '', 'URL: ');
    pSpan.appendChild(_el('strong', 'mono', String(ra.public_url)));
    metaRow.appendChild(pSpan);
  }
  box.appendChild(metaRow);

  if (isRemote) {
    const note = _el('div', 'muted', t('remote.remoteHiddenNote'));
    note.style.fontSize = '12px';
    note.style.marginTop = '8px';
    box.appendChild(note);
  } else {
    const actions = _el('div', 'controls');
    actions.style.marginTop = '10px';
    actions.style.flexWrap = 'wrap';
    if (ra.mobile_url) {
      const revBtn = _el('button', 'btn-sm', mobileLinkRevealed ? t('remote.hideBtn') : t('remote.revealBtn'));
      revBtn.type = 'button';
      revBtn.dataset.act = 'toggle-mobile-link';
      actions.appendChild(revBtn);
      const cpBtn = _el('button', 'btn-sm', t('remote.copyLinkBtn'));
      cpBtn.type = 'button';
      cpBtn.dataset.act = 'copy-text';
      cpBtn.dataset.copyText = String(ra.mobile_url);
      cpBtn.dataset.origLabel = t('remote.copyLinkBtn');
      actions.appendChild(cpBtn);
    }
    if (ra.key_source !== 'env') {
      const rotBtn = _el('button', 'btn-sm danger' + (armedRotateKey ? ' armed' : ''), armedRotateKey ? t('remote.rotateConfirm') : t('remote.rotateBtn'));
      rotBtn.type = 'button';
      rotBtn.dataset.act = 'rotate-web-key';
      rotBtn.dataset.localOnly = '1';
      actions.appendChild(rotBtn);
    }
    box.appendChild(actions);

    if (ra.mobile_url && mobileLinkRevealed) {
      const mBox = _el('div', 'code-box');
      mBox.style.marginTop = '8px';
      const pre = _el('pre', 'mono', String(ra.mobile_url));
      pre.style.whiteSpace = 'pre-wrap';
      pre.style.wordBreak = 'break-all';
      mBox.appendChild(pre);
      box.appendChild(mBox);
      const mHint = _el('div', 'muted', t('remote.mobileHint'));
      mHint.style.fontSize = '11px';
      mHint.style.marginTop = '4px';
      box.appendChild(mHint);
    }

    const cliCmd = 'python3 scripts/offload.py ui --lan --tls-cert /path/to/cert.pem --tls-key /path/to/key.pem';
    const cliRow = _el('div', 'code-box');
    cliRow.style.marginTop = '10px';
    const cliHead = _el('div', 'code-box-head');
    cliHead.appendChild(_el('span', 'mono', t('remote.cliLabel')));
    const cliCp = _el('button', 'btn-sm', t('plugins.copy'));
    cliCp.type = 'button';
    cliCp.dataset.act = 'copy-text';
    cliCp.dataset.copyText = cliCmd;
    cliCp.dataset.origLabel = t('plugins.copy');
    cliHead.appendChild(cliCp);
    cliRow.appendChild(cliHead);
    cliRow.appendChild(_el('pre', 'mono', cliCmd));
    box.appendChild(cliRow);
  }
  host.appendChild(box);
}

function applyRemotePrivilegeLocks() {
  const isRemote = Boolean(snap && snap.access_context === 'remote');
  const selectors = [
    '[data-local-only="1"]',
    '#uiServiceBody button, #uiServiceBody input, #uiServiceBody select',
    '#updatePolicyBody button, #updatePolicyBody input, #updatePolicyBody select',
    '#optPolicyBody button, #optPolicyBody input, #optPolicyBody select',
    'button[data-act="reset-guardrail"]',
    'button[data-act="score-unblock"]',
    'button[data-act="pool-primary"]',
    'button[data-act="pool-up"]',
    'button[data-act="pool-down"]',
    'button[data-act="pool-remove"]',
    'button[data-act="pool-add"]',
    'button[data-act="pool-smoke"]',
    'button[data-act="pool-discover"]',
    'button[data-act="opt-clear-tombstone"]',
    'button[data-act="plugin-toggle"]',
    'button[data-act="plugin-preset"]',
    'input[data-act="plugin-toggle"]'
  ];
  document.querySelectorAll(selectors.join(', ')).forEach(function (el) {
    if (isRemote) {
      el.disabled = true;
      el.setAttribute('aria-disabled', 'true');
      el.title = t('ctx.lockedTip');
      el.classList.add('remote-locked');
    } else if (el.classList.contains('remote-locked')) {
      el.disabled = false;
      el.removeAttribute('aria-disabled');
      el.classList.remove('remote-locked');
    }
  });
}

async function rotateWebKeyUi(btnEl) {
  if (!armedRotateKey) {
    armedRotateKey = true;
    if (armedRotateTimer) clearTimeout(armedRotateTimer);
    armedRotateTimer = setTimeout(function () { armedRotateKey = false; renderRemoteAccess(true); }, 5000);
    renderRemoteAccess(true);
    return;
  }
  armedRotateKey = false;
  if (armedRotateTimer) { clearTimeout(armedRotateTimer); armedRotateTimer = null; }
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/ui/rotate-key', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    if (res && res.ok) {
      showToast(t('remote.rotateDone'), 'ok');
      _clearSigs();
      await refresh(false);
    } else if (res && res.error === 'env_managed_web_key') {
      showToast(t('remote.rotateEnvBlocked'), 'err');
    } else {
      showToast((res && res.error) || 'Failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function logoutRemoteUi() {
  try {
    await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' });
  } catch (_e) {}
  window.location.replace('/');
}

let pgState = { targetA: '', targetB: '', prompt: '', running: false, results: [] };
let wbData = null;
let wbLoaded = false;
let doctorData = null;
let doctorLoading = false;

async function loadDoctorReport(force) {
  if (doctorLoading) return;
  doctorLoading = true;
  renderDoctorPanel(true);
  try {
    const res = await api('/api/doctor' + (force ? '?force=1' : ''));
    if (res && typeof res === 'object' && Array.isArray(res.checks)) {
      doctorData = res;
    } else {
      showToast((res && res.error) || 'Doctor check failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    doctorLoading = false;
    renderDoctorPanel(true);
  }
}

function renderDoctorPanel(force) {
  const host = document.getElementById('doctorBody');
  if (!host) return;
  const sig = { lang: lang, loading: doctorLoading, data: doctorData };
  if (!_changed('doctor_panel', sig) && !force) return;
  host.textContent = '';
  const card = _el('div', 'policy-card');
  card.style.marginBottom = '14px';
  const head = _el('div', 'card-head');
  const h3 = _el('h3', '', t('doc.title'));
  h3.style.margin = '0';
  head.appendChild(h3);
  const ctrls = _el('div', 'controls');
  if (doctorData && doctorData.counts) {
    const c = doctorData.counts;
    ctrls.appendChild(_el('span', 'pill band-trusted', t('doc.pass') + ': ' + Number(c.pass || 0)));
    if (Number(c.warn || 0) > 0) ctrls.appendChild(_el('span', 'pill st-partial_timeout', t('doc.warn') + ': ' + Number(c.warn || 0)));
    if (Number(c.fail || 0) > 0) ctrls.appendChild(_el('span', 'pill band-degraded', t('doc.fail') + ': ' + Number(c.fail || 0)));
  }
  const runBtn = _el('button', 'btn-sm', doctorLoading ? t('doc.running') : t('doc.runBtn'));
  runBtn.type = 'button';
  runBtn.dataset.act = 'run-doctor';
  runBtn.disabled = doctorLoading;
  ctrls.appendChild(runBtn);
  head.appendChild(ctrls);
  card.appendChild(head);

  if (!doctorData || !Array.isArray(doctorData.checks)) {
    const empty = _el('div', 'muted', t('doc.empty'));
    empty.style.fontSize = '12px';
    empty.style.marginTop = '8px';
    card.appendChild(empty);
  } else {
    const list = _el('div', '');
    list.style.marginTop = '10px';
    list.style.display = 'flex';
    list.style.flexDirection = 'column';
    list.style.gap = '6px';
    doctorData.checks.forEach(function (ck) {
      const st = String(ck.status || 'pass').toLowerCase();
      const row = _el('div', 'pool-row');
      row.style.display = 'flex';
      row.style.alignItems = 'flex-start';
      row.style.gap = '8px';
      const icoName = st === 'pass' ? 'check-circle' : (st === 'warn' ? 'alert' : 'x');
      const icoSpan = _el('span', 'pill ' + (st === 'pass' ? 'band-trusted' : (st === 'warn' ? 'st-partial_timeout' : 'band-degraded')));
      icoSpan.appendChild(icoEl(icoName, 'ao-ico-sm'));
      row.appendChild(icoSpan);
      const txt = _el('div', '');
      txt.style.flex = '1';
      txt.style.minWidth = '0';
      txt.appendChild(_el('div', 'mono', String(ck.name || ck.id || '')));
      if (ck.detail) {
        const dEl = _el('div', 'muted', String(ck.detail));
        dEl.style.fontSize = '12px';
        txt.appendChild(dEl);
      }
      if (ck.fix && st !== 'pass') {
        const fEl = _el('div', 'mono muted', String(ck.fix));
        fEl.style.fontSize = '11px';
        fEl.style.marginTop = '2px';
        txt.appendChild(fEl);
      }
      row.appendChild(txt);
      list.appendChild(row);
    });
    card.appendChild(list);
  }
  host.appendChild(card);
}

async function resumeClarificationJobUi(jobId, btnEl) {
  if (!jobId) return;
  const card = btnEl && btnEl.closest ? btnEl.closest(".pause-card") : null;
  const ta = card ? card.querySelector('textarea.pause-reply-input') : null;
  const text = ta ? ta.value.trim() : '';
  if (!text) { showToast(t('jobs.resumeEmpty'), 'err'); return; }
  const orig = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('jobs.resuming'); }
  try {
    const res = await api('/api/jobs/' + encodeURIComponent(jobId) + '/resume', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_input: text })
    });
    if (res && res.ok) {
      showToast(t('jobs.resumeOk', { child: res.job_id || '' }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && (res.message || res.error)) || 'Resume failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

async function approveJobUi(jobId, btnEl) {
  if (!jobId) return;
  const orig = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('jobs.resuming'); }
  try {
    const res = await api('/api/jobs/' + encodeURIComponent(jobId) + '/resume', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmed: true })
    });
    if (res && res.ok) {
      showToast(t('jobs.resumeOk', { child: res.job_id || '' }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && (res.message || res.error)) || 'Approval failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

async function submitJobSecretUi(jobId, btnEl) {
  if (!jobId) return;
  const card = btnEl && btnEl.closest ? btnEl.closest(".pause-card") : null;
  const inputs = card ? card.querySelectorAll('input.pause-secret-input') : [];
  const fields = {};
  inputs.forEach(function (inp) {
    const k = inp.dataset.fieldName;
    if (k && inp.value.trim()) fields[k] = inp.value.trim();
  });
  if (!Object.keys(fields).length) { showToast('Enter at least one credential field', 'err'); return; }
  const orig = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('jobs.resuming'); }
  try {
    const res = await api('/api/jobs/' + encodeURIComponent(jobId) + '/secret', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fields: fields, auto_resume: true })
    });
    inputs.forEach(function (inp) { inp.value = ''; });
    if (res && res.ok) {
      showToast(t('jobs.resumeOk', { child: res.job_id || '' }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && (res.message || res.error)) || 'Secret submission failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

async function snoozeUpdateUi(version, clearFlag, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/update/snooze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(clearFlag ? { clear: true } : { version: version })
    });
    if (res && res.ok) {
      showToast(clearFlag ? t('update.unsnoozedToast') : t('update.snoozedToast', { ver: version }), 'ok');
      if (snap && res.update) {
        snap.update = res.update;
        renderUpdateBadge();
        renderUpdatePolicy(true);
      } else {
        await refresh(false);
      }
    } else {
      showToast((res && (res.message || res.error)) || 'Snooze failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function _boundCheapTargetsForPg() {
  const out = [];
  const seen = {};
  const pools = (snap && (snap.role_pool || snap.pools)) || {};
  ['fast', 'worker', 'review_pool'].forEach(function (rk) {
    (pools[rk] || []).forEach(function (ent) {
      const id = ent.group_id ? ('group:' + ent.group_id) : ((ent.backend && ent.model) ? (ent.backend + ':' + ent.model) : '');
      if (id && !seen[id]) { seen[id] = true; out.push(id); }
    });
  });
  return out;
}

function renderPlayground(force) {
  const host = document.getElementById('playgroundBody');
  if (!host) return;
  const targets = _boundCheapTargetsForPg();
  if (!pgState.targetA && targets.length) pgState.targetA = targets[0];
  if (!pgState.targetB && targets.length > 1) pgState.targetB = targets[1];
  const sig = { lang: lang, targets: targets, a: pgState.targetA, b: pgState.targetB, run: pgState.running, res: pgState.results };
  if (!_changed('playground', sig) && !force) return;
  host.textContent = '';
  if (!targets.length) {
    host.appendChild(_el('div', 'muted', t('pg.emptyTargets')));
    return;
  }
  const row = _el('div', 'controls');
  row.style.flexWrap = 'wrap';
  row.style.gap = '10px';
  row.style.marginBottom = '10px';

  function mkSel(id, labelKey, val, allowEmpty) {
    const wrap = _el('label', '');
    wrap.style.display = 'flex';
    wrap.style.flexDirection = 'column';
    wrap.style.gap = '4px';
    wrap.style.fontSize = '12px';
    wrap.appendChild(_el('span', 'muted', t(labelKey)));
    const sel = _el('select', '');
    sel.id = id;
    if (allowEmpty) {
      const opt0 = _el('option', '', t('pg.noneOpt'));
      opt0.value = '';
      sel.appendChild(opt0);
    }
    targets.forEach(function (tg) {
      const opt = _el('option', '', tg);
      opt.value = tg;
      if (tg === val) opt.selected = true;
      sel.appendChild(opt);
    });
    if (allowEmpty && !val) sel.value = '';
    wrap.appendChild(sel);
    return wrap;
  }
  row.appendChild(mkSel('pgTargetA', 'pg.targetA', pgState.targetA, false));
  row.appendChild(mkSel('pgTargetB', 'pg.targetB', pgState.targetB, true));
  host.appendChild(row);

  const ta = _el('textarea', '');
  ta.id = 'pgPromptInput';
  ta.rows = 2;
  ta.maxLength = 1000;
  ta.placeholder = t('pg.promptPlaceholder');
  ta.value = pgState.prompt || '';
  ta.style.width = '100%';
  ta.style.marginBottom = '8px';
  host.appendChild(ta);

  const actRow = _el('div', 'controls');
  const runBtn = _el('button', 'primary btn-sm', pgState.running ? t('pg.running') : t('pg.runBtn'));
  runBtn.type = 'button';
  runBtn.id = 'pgRunBtn';
  runBtn.dataset.act = 'run-playground';
  runBtn.disabled = Boolean(pgState.running);
  actRow.appendChild(runBtn);
  host.appendChild(actRow);

  if (pgState.results && pgState.results.length) {
    const grid = _el('div', 'grid-2');
    grid.style.marginTop = '12px';
    pgState.results.forEach(function (r) {
      const card = _el('div', 'policy-card');
      const head = _el('div', 'card-head');
      head.appendChild(_el('span', 'mono', String(r.target || '')));
      head.appendChild(_el('span', 'pill ' + (r.ok ? 'st-ready' : 'st-missing'), r.ok ? fmtMs(r.latency_ms) : 'ERR'));
      card.appendChild(head);
      const meta = _el('div', 'muted mono', 'tok ' + (r.tokens_in || 0) + '/' + (r.tokens_out || 0) + ' · $' + Number(r.cost_usd || 0).toFixed(4));
      meta.style.fontSize = '11px';
      meta.style.margin = '4px 0 8px';
      card.appendChild(meta);
      const pre = _el('pre', 'mono', r.ok ? String(r.output_preview || '') : String(r.error || 'error'));
      pre.style.whiteSpace = 'pre-wrap';
      pre.style.fontSize = '12px';
      pre.style.maxHeight = '180px';
      pre.style.overflow = 'auto';
      card.appendChild(pre);
      grid.appendChild(card);
    });
    host.appendChild(grid);
  }
}

async function runPlaygroundUi(btnEl) {
  const selA = document.getElementById('pgTargetA');
  const selB = document.getElementById('pgTargetB');
  const ta = document.getElementById('pgPromptInput');
  const tA = selA ? selA.value : '';
  const tB = selB ? selB.value : '';
  const pr = ta ? ta.value.trim() : '';
  pgState.targetA = tA;
  pgState.targetB = tB;
  pgState.prompt = pr;
  if (!pr) { showToast(t('pg.promptRequired'), 'err'); return; }
  const tgs = tB && tB !== tA ? [tA, tB] : [tA];
  pgState.running = true;
  renderPlayground(true);
  try {
    const res = await api('/api/playground/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets: tgs, prompt: pr })
    });
    if (res && res.ok) {
      pgState.results = Array.isArray(res.results) ? res.results : [];
    } else {
      showToast((res && (res.message || res.error)) || 'Playground failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    pgState.running = false;
    renderPlayground(true);
  }
}

async function loadWorkbenchConfig(force) {
  if (wbLoaded && !force) return;
  try {
    const res = await api('/api/config/workbench');
    if (res && res.ok) {
      wbData = res;
      wbLoaded = true;
      renderWorkbench(true);
      applyRemotePrivilegeLocks();
    }
  } catch (_e) {}
}

function renderWorkbench(force) {
  const bHost = document.getElementById('backendsConfigBody');
  const pHost = document.getElementById('guardPolicyBody');
  const gHost = document.getElementById('guardrailsConfigBody');
  if (!bHost || !pHost || !gHost) return;
  if (!wbData) {
    if (curTab === 'system') loadWorkbenchConfig(false);
    return;
  }
  const sig = { lang: lang, ctx: (snap && snap.access_context) || 'local', wb: wbData };
  if (!_changed('workbench', sig) && !force) return;

  // 1) Backends Setup Card (API + ACP; Custom CLI-only)
  bHost.textContent = '';
  const bc = wbData.backends_config || {};
  const apiC = bc.api || {};
  const acpC = bc.acp || {};
  const bCard = _el('div', 'policy-card');
  bCard.style.marginBottom = '14px';
  bCard.appendChild(_el('h3', '', t('wb.backendsTitle')));
  const apiHead = _el('div', 'card-head');
  apiHead.appendChild(_el('strong', '', t('wb.apiSub')));
  apiHead.appendChild(_el('span', 'pill ' + (apiC.api_key_env_set ? 'st-ready' : 'st-missing'), apiC.api_key_env_set ? t('wb.envSet') : t('wb.envUnset')));
  bCard.appendChild(apiHead);

  const apiGrid = _el('div', 'grid-2');
  apiGrid.style.gap = '8px';
  apiGrid.style.margin = '8px 0';
  function mkField(id, labelKey, val, type) {
    const lb = _el('label', '');
    lb.style.display = 'flex';
    lb.style.flexDirection = 'column';
    lb.style.gap = '3px';
    lb.style.fontSize = '12px';
    lb.appendChild(_el('span', 'muted', t(labelKey)));
    const inp = _el('input', '');
    inp.id = id;
    inp.type = type || 'text';
    inp.value = val != null ? String(val) : '';
    inp.dataset.localOnly = '1';
    lb.appendChild(inp);
    return lb;
  }
  function mkSelectField(id, labelKey, val, options) {
    const lb = _el('label', '');
    lb.style.display = 'flex';
    lb.style.flexDirection = 'column';
    lb.style.gap = '3px';
    lb.style.fontSize = '12px';
    lb.appendChild(_el('span', 'muted', t(labelKey)));
    const sel = _el('select', '');
    sel.id = id;
    sel.dataset.localOnly = '1';
    options.forEach(function (o) {
      const opt = _el('option', '', o);
      opt.value = o;
      if (o === val) opt.selected = true;
      sel.appendChild(opt);
    });
    lb.appendChild(sel);
    return lb;
  }
  apiGrid.appendChild(mkSelectField('wbApiProvider', 'wb.provider', apiC.provider || 'openai', ['openai', 'anthropic', 'gemini', 'ollama']));
  apiGrid.appendChild(mkField('wbApiBaseUrl', 'wb.baseUrl', apiC.base_url || ''));
  apiGrid.appendChild(mkField('wbApiKeyEnv', 'wb.apiKeyEnv', apiC.api_key_env || ''));
  apiGrid.appendChild(mkSelectField('wbApiBilling', 'wb.billing', apiC.billing || 'api', ['api', 'subscription', 'free']));
  apiGrid.appendChild(mkField('wbApiWorkerModel', 'wb.workerModel', apiC.worker_model || ''));
  apiGrid.appendChild(mkField('wbApiFastModel', 'wb.fastModel', apiC.fast_model || ''));
  bCard.appendChild(apiGrid);
  const saveApiBtn = _el('button', 'primary btn-sm', t('wb.saveBtn'));
  saveApiBtn.type = 'button';
  saveApiBtn.dataset.act = 'wb-save-api';
  saveApiBtn.dataset.localOnly = '1';
  bCard.appendChild(saveApiBtn);

  const acpSep = _el('div', 'muted', t('wb.acpSub'));
  acpSep.style.fontWeight = '600';
  acpSep.style.margin = '14px 0 6px';
  bCard.appendChild(acpSep);
  const acpGrid = _el('div', 'grid-2');
  acpGrid.style.gap = '8px';
  acpGrid.style.marginBottom = '8px';
  const acpIds = [''].concat((acpC.agents || []).map(function (a) { return a.id; }));
  acpGrid.appendChild(mkSelectField('wbAcpAgent', 'wb.acpAgent', acpC.agent || '', acpIds));
  acpGrid.appendChild(mkField('wbAcpWorkerModel', 'wb.workerModel', acpC.worker_model || ''));
  acpGrid.appendChild(mkField('wbAcpFastModel', 'wb.fastModel', acpC.fast_model || ''));
  bCard.appendChild(acpGrid);
  const saveAcpBtn = _el('button', 'btn-sm', t('wb.saveBtn'));
  saveAcpBtn.type = 'button';
  saveAcpBtn.dataset.act = 'wb-save-acp';
  saveAcpBtn.dataset.localOnly = '1';
  bCard.appendChild(saveAcpBtn);
  const custNote = _el('div', 'muted', t('wb.customNote'));
  custNote.style.fontSize = '11px';
  custNote.style.marginTop = '8px';
  bCard.appendChild(custNote);
  bHost.appendChild(bCard);

  // 2) Multi-Workspace Guard Policy Card
  pHost.textContent = '';
  const gp = wbData.guard_policy || {};
  const defP = gp.default || {};
  const pCard = _el('div', 'policy-card');
  pCard.style.marginBottom = '14px';
  pCard.appendChild(_el('h3', '', t('wb.policyTitle')));
  const pDesc = _el('div', 'muted', t('wb.policyDesc'));
  pDesc.style.fontSize = '12px';
  pDesc.style.marginBottom = '8px';
  pCard.appendChild(pDesc);
  const defGrid = _el('div', 'grid-2');
  defGrid.style.gap = '8px';
  defGrid.style.marginBottom = '8px';
  defGrid.appendChild(mkSelectField('wbDefProfile', 'wb.profile', defP.profile || 'balanced', gp.valid_profiles || ['balanced', 'prose', 'bypass', 'permissive-read']));
  defGrid.appendChild(mkSelectField('wbDefDispatch', 'wb.dispatch', defP.dispatch_mode || 'external', gp.valid_dispatch_modes || ['external', 'native', 'hybrid']));
  defGrid.appendChild(mkField('wbDefReadGlobs', 'wb.readGlobs', (defP.exempt_read_globs || []).join(', ')));
  defGrid.appendChild(mkField('wbDefEditGlobs', 'wb.editGlobs', (defP.exempt_edit_globs || []).join(', ')));
  pCard.appendChild(defGrid);
  const defChkWrap = _el('label', '');
  defChkWrap.style.display = 'inline-flex';
  defChkWrap.style.alignItems = 'center';
  defChkWrap.style.gap = '6px';
  defChkWrap.style.fontSize = '12px';
  defChkWrap.style.marginRight = '12px';
  const defChk = _el('input', '');
  defChk.id = 'wbDefFrontier';
  defChk.type = 'checkbox';
  defChk.checked = Boolean(defP.allow_frontier_subagent);
  defChk.dataset.localOnly = '1';
  defChkWrap.appendChild(defChk);
  defChkWrap.appendChild(_el('span', '', t('wb.allowFrontier')));
  pCard.appendChild(defChkWrap);
  const saveDefBtn = _el('button', 'primary btn-sm', t('wb.saveBtn') + ' (' + t('wb.scopeDefault') + ')');
  saveDefBtn.type = 'button';
  saveDefBtn.dataset.act = 'wb-save-policy-default';
  saveDefBtn.dataset.localOnly = '1';
  pCard.appendChild(saveDefBtn);

  const wsList = Array.isArray(gp.workspaces) ? gp.workspaces : [];
  if (wsList.length) {
    const tblWrap = _el('div', 'table-scroll');
    tblWrap.style.marginTop = '10px';
    const tbl = _el('table', 'mobile-cards');
    const tb = _el('tbody', '');
    wsList.forEach(function (w) {
      const tr = _el('tr', '');
      tr.appendChild(_el('td', 'mono', String(w.path || '')));
      tr.appendChild(_el('td', '', String(w.profile || 'balanced') + ' · ' + String(w.dispatch_mode || 'external')));
      const actTd = _el('td', '');
      const rmBtn = _el('button', 'danger btn-sm', t('wb.removeBtn'));
      rmBtn.type = 'button';
      rmBtn.dataset.act = 'wb-clear-policy';
      rmBtn.dataset.wsPath = String(w.path || '');
      rmBtn.dataset.localOnly = '1';
      actTd.appendChild(rmBtn);
      tr.appendChild(actTd);
      tb.appendChild(tr);
    });
    tbl.appendChild(tb);
    tblWrap.appendChild(tbl);
    pCard.appendChild(tblWrap);
  }
  const wsGrid = _el('div', 'grid-2');
  wsGrid.style.gap = '8px';
  wsGrid.style.margin = '10px 0 8px';
  wsGrid.appendChild(mkField('wbWsPath', 'wb.wsPath', ''));
  wsGrid.appendChild(mkSelectField('wbWsProfile', 'wb.profile', 'balanced', gp.valid_profiles || ['balanced', 'prose', 'bypass', 'permissive-read']));
  wsGrid.appendChild(mkField('wbWsReadGlobs', 'wb.readGlobs', ''));
  wsGrid.appendChild(mkField('wbWsEditGlobs', 'wb.editGlobs', ''));
  pCard.appendChild(wsGrid);
  const saveWsBtn = _el('button', 'btn-sm', t('wb.addWsBtn'));
  saveWsBtn.type = 'button';
  saveWsBtn.dataset.act = 'wb-save-policy-ws';
  saveWsBtn.dataset.localOnly = '1';
  pCard.appendChild(saveWsBtn);
  pHost.appendChild(pCard);

  // 3) Runtime Guardrails & Budget Caps Card
  gHost.textContent = '';
  const gc = wbData.guardrails_config || {};
  const sg = gc.stall_guard || {};
  const fb = gc.fallback || {};
  const bd = gc.budget || {};
  const gCard = _el('div', 'policy-card');
  gCard.style.marginBottom = '14px';
  gCard.appendChild(_el('h3', '', t('wb.guardrailsTitle')));
  const gGrid = _el('div', 'grid-2');
  gGrid.style.gap = '8px';
  gGrid.style.margin = '8px 0';
  gGrid.appendChild(mkField('wbRepeatFail', 'wb.repeatFail', sg.repeat_fail_threshold, 'number'));
  gGrid.appendChild(mkField('wbZeroProg', 'wb.zeroProg', sg.zero_progress_threshold, 'number'));
  gGrid.appendChild(mkField('wbOutageCd', 'wb.outageCd', fb.outage_cooldown_sec, 'number'));
  gGrid.appendChild(mkField('wbRateCd', 'wb.rateCd', fb.rate_limit_cooldown_sec, 'number'));
  gGrid.appendChild(mkField('wbDailyUsd', 'wb.dailyUsd', bd.daily_usd != null ? bd.daily_usd : '', 'number'));
  gGrid.appendChild(mkField('wbSessionUsd', 'wb.sessionUsd', bd.session_usd != null ? bd.session_usd : '', 'number'));
  gGrid.appendChild(mkField('wbDailyTok', 'wb.dailyTok', bd.daily_tokens != null ? bd.daily_tokens : '', 'number'));
  gGrid.appendChild(mkField('wbSessionTok', 'wb.sessionTok', bd.session_tokens != null ? bd.session_tokens : '', 'number'));
  gGrid.appendChild(mkField('wbWarnRatio', 'wb.warnRatio', bd.warn_ratio, 'number'));
  gCard.appendChild(gGrid);
  const envOv = bd.env_overrides || {};
  const activeOv = Object.keys(envOv).filter(function (k) { return envOv[k]; });
  if (activeOv.length) {
    const ovNote = _el('div', 'muted mono', t('wb.envOverride') + ': ' + activeOv.join(', '));
    ovNote.style.fontSize = '11px';
    ovNote.style.marginBottom = '8px';
    gCard.appendChild(ovNote);
  }
  const saveGBtn = _el('button', 'primary btn-sm', t('wb.saveBtn'));
  saveGBtn.type = 'button';
  saveGBtn.dataset.act = 'wb-save-guardrails';
  saveGBtn.dataset.localOnly = '1';
  gCard.appendChild(saveGBtn);
  gHost.appendChild(gCard);
}

function _parseCsvGlobs(id) {
  const el = document.getElementById(id);
  const raw = el ? el.value : '';
  return raw.split(",").map(function (s) { return s.trim(); }).filter(Boolean);
}

async function saveApiBackendUi(btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/backends/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        backend: 'api',
        provider: (document.getElementById('wbApiProvider') || {}).value || 'openai',
        base_url: (document.getElementById('wbApiBaseUrl') || {}).value || '',
        api_key_env: (document.getElementById('wbApiKeyEnv') || {}).value || '',
        billing: (document.getElementById('wbApiBilling') || {}).value || 'api',
        worker_model: (document.getElementById('wbApiWorkerModel') || {}).value || '',
        fast_model: (document.getElementById('wbApiFastModel') || {}).value || ''
      })
    });
    if (res && res.ok) { showToast(t('wb.saved'), 'ok'); await loadWorkbenchConfig(true); _clearSigs(); await refresh(false); }
    else showToast((res && (res.message || res.error)) || 'Save failed', 'err');
  } finally { if (btnEl) btnEl.disabled = false; }
}

async function saveAcpBackendUi(btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/backends/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        backend: 'acp',
        agent: (document.getElementById('wbAcpAgent') || {}).value || '',
        worker_model: (document.getElementById('wbAcpWorkerModel') || {}).value || '',
        fast_model: (document.getElementById('wbAcpFastModel') || {}).value || ''
      })
    });
    if (res && res.ok) { showToast(t('wb.saved'), 'ok'); await loadWorkbenchConfig(true); _clearSigs(); await refresh(false); }
    else showToast((res && (res.message || res.error)) || 'Save failed', 'err');
  } finally { if (btnEl) btnEl.disabled = false; }
}

async function saveGuardPolicyUi(scope, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const body = scope === 'default'
      ? {
          scope: 'default',
          profile: (document.getElementById('wbDefProfile') || {}).value || 'balanced',
          dispatch_mode: (document.getElementById('wbDefDispatch') || {}).value || 'external',
          allow_frontier_subagent: Boolean((document.getElementById('wbDefFrontier') || {}).checked),
          exempt_read_globs: _parseCsvGlobs('wbDefReadGlobs'),
          exempt_edit_globs: _parseCsvGlobs('wbDefEditGlobs')
        }
      : {
          scope: 'workspace',
          workspace_path: ((document.getElementById('wbWsPath') || {}).value || '').trim(),
          profile: (document.getElementById('wbWsProfile') || {}).value || 'balanced',
          exempt_read_globs: _parseCsvGlobs('wbWsReadGlobs'),
          exempt_edit_globs: _parseCsvGlobs('wbWsEditGlobs')
        };
    const res = await api('/api/policy/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    if (res && res.ok) { showToast(t('wb.saved'), 'ok'); await loadWorkbenchConfig(true); }
    else showToast((res && (res.message || res.error)) || 'Save failed', 'err');
  } finally { if (btnEl) btnEl.disabled = false; }
}

async function clearGuardPolicyUi(wsPath, btnEl) {
  if (!wsPath) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/policy/clear', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspace_path: wsPath })
    });
    if (res && res.ok) { showToast(t('wb.saved'), 'ok'); await loadWorkbenchConfig(true); }
    else showToast((res && (res.message || res.error)) || 'Remove failed', 'err');
  } finally { if (btnEl) btnEl.disabled = false; }
}

async function saveGuardrailsConfigUi(btnEl) {
  if (btnEl) btnEl.disabled = true;
  function numOrNull(id, isInt) {
    const v = ((document.getElementById(id) || {}).value || '').trim();
    if (!v) return null;
    return isInt ? parseInt(v, 10) : parseFloat(v);
  }
  try {
    const res = await api('/api/guardrails/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        stall_guard: {
          repeat_fail_threshold: numOrNull('wbRepeatFail', true),
          zero_progress_threshold: numOrNull('wbZeroProg', true)
        },
        fallback: {
          outage_cooldown_sec: numOrNull('wbOutageCd', false),
          rate_limit_cooldown_sec: numOrNull('wbRateCd', false)
        },
        budget: {
          daily_usd: numOrNull('wbDailyUsd', false),
          session_usd: numOrNull('wbSessionUsd', false),
          daily_tokens: numOrNull('wbDailyTok', true),
          session_tokens: numOrNull('wbSessionTok', true),
          warn_ratio: numOrNull('wbWarnRatio', false)
        }
      })
    });
    if (res && res.ok) { showToast(t('wb.saved'), 'ok'); await loadWorkbenchConfig(true); _clearSigs(); await refresh(false); }
    else showToast((res && (res.message || res.error)) || 'Save failed', 'err');
  } finally { if (btnEl) btnEl.disabled = false; }
}
function showSnip(k) {
  activeSnipKey = k || 'antigravity';
  renderGuardrails(true);
}

function clearArmedReset() {
  armedResetTarget = '';
  if (armedResetTimer) { clearTimeout(armedResetTimer); armedResetTimer = null; }
  document.querySelectorAll('button[data-act="reset-guardrail"]').forEach(function (b) {
    b.classList.remove('armed');
    if (b.dataset.i18n) b.textContent = t(b.dataset.i18n);
  });
}

async function resetGuardrail(target, btn) {
  if (armedResetTarget !== target) {
    clearArmedReset();
    armedResetTarget = target;
    if (btn) {
      btn.classList.add('armed');
      btn.textContent = t('guard.confirmAgain');
    }
    armedResetTimer = setTimeout(clearArmedReset, 4000);
    return;
  }
  clearArmedReset();
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/reset/' + encodeURIComponent(target), { method: 'POST' });
    if (!res || res.error) { showToast(t('toast.actionFailed'), 'err'); }
    else { showToast(t('toast.resetDone'), 'ok'); }
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function onFilterChange() {
  state.repo = document.getElementById('fRepo').value;
  state.scene = document.getElementById('fScene').value;
  state.backend = document.getElementById('fBackend').value;
  state.outcome = document.getElementById('fOutcome').value;
  pages.events = 1;
  pages.chains = 1;
  populateFilters(true);
  syncUrl();
  renderActivityView(true);
}
function onSearch() {
  state.q = document.getElementById('filter-search').value;
  pages.events = 1;
  pages.chains = 1;
  syncUrl();
  renderActivityView(true);
}
function resetFilters() {
  closeAllMenus();
  state.repo = ''; state.scene = ''; state.backend = ''; state.outcome = ''; state.q = '';
  pages.events = 1; pages.chains = 1;
  const s = document.getElementById('filter-search');
  if (s) s.value = '';
  populateFilters(true);
  syncUrl();
  renderActivityView(true);
}
function syncUrl() {
  const p = new URLSearchParams();
  p.append('window', curWin);
  if (curTab !== 'overview') p.append('tab', curTab);
  if (curTab === 'activity' && timelineMode !== 'events') p.append('view', timelineMode);
  if (state.repo) p.append('repo', state.repo);
  if (state.scene) p.append('scene', state.scene);
  if (state.backend) p.append('backend', state.backend);
  if (state.outcome) p.append('outcome', state.outcome);
  if (state.q) p.append('q', state.q);
  if (pages.events > 1) p.append('events_page', String(pages.events));
  if (pages.chains > 1) p.append('chains_page', String(pages.chains));
  if (pages.jobs > 1) p.append('jobs_page', String(pages.jobs));
  if (pages.plugins > 1) p.append('plugins_page', String(pages.plugins));
  const qs = p.toString();
  try { history.replaceState(null, '', qs ? ('?' + qs) : location.pathname); } catch (e) {}
}
function restoreFromUrl() {
  const p = new URLSearchParams(location.search);
  const w = p.getAll('window')[0];
  curWin = (w === 'today' || w === '7d' || w === 'all') ? w : 'all';
  const tb = p.getAll('tab')[0];
  curTab = (tb === 'models' || tb === 'activity' || tb === 'plugins' || tb === 'system') ? tb : 'overview';
  const vw = p.getAll('view')[0];
  timelineMode = (vw === 'chains' || vw === 'jobs' || vw === 'scenes') ? vw : 'events';
  state.repo = p.getAll('repo')[0] || '';
  state.scene = p.getAll('scene')[0] || '';
  state.backend = p.getAll('backend')[0] || '';
  state.outcome = p.getAll('outcome')[0] || '';
  state.q = p.getAll('q')[0] || '';
  pages.events = Math.max(1, parseInt(p.getAll('events_page')[0] || '1', 10) || 1);
  pages.chains = Math.max(1, parseInt(p.getAll('chains_page')[0] || '1', 10) || 1);
  pages.jobs = Math.max(1, parseInt(p.getAll('jobs_page')[0] || '1', 10) || 1);
  pages.plugins = Math.max(1, parseInt(p.getAll('plugins_page')[0] || '1', 10) || 1);
  const s = document.getElementById('filter-search');
  if (s) s.value = state.q;
  document.querySelectorAll('button[data-win]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.win === curWin);
  });
  setMainTab(curTab, true);
  setTimelineMode(timelineMode, true);
}

// Tooltip hover & keyboard focus handlers
document.addEventListener('pointerover', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) showTooltip(btn, btn.dataset.tipKey);
});
document.addEventListener('pointerout', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) hideTooltip();
});
document.addEventListener('focusin', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) showTooltip(btn, btn.dataset.tipKey);
});
document.addEventListener('focusout', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) hideTooltip();
});

// Delegated click listeners (zero inline on*= attributes; compatible with strict nonce CSP)
document.addEventListener('click', function (ev) {
  const inSelect = ev.target && ev.target.closest ? ev.target.closest(".ao-select") : null;
  if (!inSelect) closeAllMenus();

  const tEl = ev.target && ev.target.closest ? ev.target.closest("[data-act]") : null;
  if (!tEl) return;
  const act = tEl.dataset.act;
  if (act === 'toggle-menu') {
    const mid = tEl.dataset.menuId || '';
    const wasOpen = openMenuId === mid;
    closeAllMenus();
    if (!wasOpen && mid) {
      openMenuId = mid;
      const box = tEl.closest(".ao-select");
      if (box) {
        box.classList.add('open');
        tEl.setAttribute('aria-expanded', 'true');
      }
    }
    return;
  }
  if (act === 'select-filter') {
    const mid = tEl.dataset.menuId || '';
    const val = tEl.dataset.val != null ? tEl.dataset.val : '';
    const sel = document.getElementById(mid);
    if (sel) sel.value = val;
    closeAllMenus();
    onFilterChange();
    return;
  }
  if (act === 'select-trace') {
    const val = tEl.dataset.val || '';
    closeAllMenus();
    if (val) openTrace(val);
    return;
  }
  if (act === 'close-drawer') { closeDrawer(); return; }
  if (act === 'remote-logout') { logoutRemoteUi(); return; }
  if (act === 'toggle-mobile-link') { mobileLinkRevealed = !mobileLinkRevealed; renderRemoteAccess(true); return; }
  if (act === 'rotate-web-key') { rotateWebKeyUi(tEl); return; }
  if (act === 'run-playground') { runPlaygroundUi(tEl); return; }
  if (act === 'wb-save-api') { saveApiBackendUi(tEl); return; }
  if (act === 'wb-save-acp') { saveAcpBackendUi(tEl); return; }
  if (act === 'wb-save-policy-default') { saveGuardPolicyUi('default', tEl); return; }
  if (act === 'wb-save-policy-ws') { saveGuardPolicyUi('workspace', tEl); return; }
  if (act === 'wb-clear-policy') { clearGuardPolicyUi(tEl.dataset.wsPath, tEl); return; }
  if (act === 'wb-save-guardrails') { saveGuardrailsConfigUi(tEl); return; }
  if (act === 'probe-peer') { probePeerUi(tEl.dataset.peerId, tEl); return; }
  if (act === 'run-doctor') { loadDoctorReport(true); return; }
  if (act === 'resume-job') { resumeClarificationJobUi(tEl.dataset.jobId, tEl); return; }
  if (act === 'approve-job') { approveJobUi(tEl.dataset.jobId, tEl); return; }
  if (act === 'submit-job-secret') { submitJobSecretUi(tEl.dataset.jobId, tEl); return; }
  if (act === 'snooze-update') { snoozeUpdateUi(tEl.dataset.version, false, tEl); return; }
  if (act === 'unsnooze-update') { snoozeUpdateUi('', true, tEl); return; }
  if (act === 'set-plugin-billing') { state.pluginsBilling = tEl.dataset.billing || ''; pages.plugins = 1; renderPlugins(true); return; }
  if (act === 'set-plugin-trust') { state.pluginsTrust = tEl.dataset.trust || ''; pages.plugins = 1; renderPlugins(true); return; }
  if (act === 'set-tab') { setMainTab(tEl.dataset.tab); if (tEl.dataset.tab === 'system') { loadWorkbenchConfig(false); if (!doctorData) loadDoctorReport(false); } return; }
  if (act === 'set-win') { setWin(tEl.dataset.win); return; }
  if (act === 'refresh') { _clearSigs(); refresh(false); return; }
  if (act === 'toggle-theme') { toggleTheme(); return; }
  if (act === 'toggle-lang') { toggleLang(); return; }
  if (act === 'set-timeline') { setTimelineMode(tEl.dataset.mode); return; }
  if (act === 'goto-activity') { setMainTab('activity'); setTimelineMode('events'); return; }
  if (act === 'goto-jobs') { setMainTab('activity'); setTimelineMode('jobs'); return; }
  if (act === 'goto-opt-history') { setMainTab('models'); const el = document.getElementById('optHistoryCard'); if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); return; }
  if (act === 'opt-rollback') { rollbackOptUi(tEl.dataset.txId, tEl.dataset.strategy || 'fail_closed', tEl); return; }
  if (act === 'opt-ack') { ackAutoOptUi(tEl); return; }
  if (act === 'set-opt-mode') { saveOptPolicyUi(tEl.dataset.mode, tEl); return; }
  if (act === 'opt-clear-tombstone') { clearTombstoneUi(tEl.dataset.tombKey, tEl); return; }
  if (act === 'dismiss-job') { ev.stopPropagation(); dismissJobUi(tEl.dataset.jobId, tEl); return; }
  if (act === 'dismiss-stale-jobs') { dismissStaleJobsUi(tEl); return; }
  if (act === 'filter-scene') {
    state.scene = tEl.dataset.scene || '';
    pages.events = 1;
    setMainTab('activity');
    setTimelineMode('events');
    populateFilters(true);
    renderEvents(true);
    syncUrl();
    return;
  }
  if (act === 'view-guardrails') {
    state.outcome = '__guardrail__';
    pages.events = 1;
    setMainTab('activity');
    setTimelineMode('events');
    populateFilters(true);
    renderEvents(true);
    syncUrl();
    return;
  }
  if (act === 'set-job-filter') {
    state.jobFilter = tEl.dataset.jfilter || 'all';
    pages.jobs = 1;
    document.querySelectorAll('button[data-act="set-job-filter"]').forEach(function (b) {
      b.classList.toggle('active', b.dataset.jfilter === state.jobFilter);
    });
    syncUrl();
    renderJobs(true);
    return;
  }
  if (act === 'set-plugin-kind') {
    state.pluginsKind = tEl.dataset.kind || '';
    pages.plugins = 1;
    syncUrl();
    renderPlugins(true);
    return;
  }
  if (act === 'pick-preset') {
    requestPluginPreset(tEl.dataset.preset || '');
    return;
  }
  if (act === 'page-step') {
    const tgt = tEl.dataset.target;
    const nextP = Math.max(1, parseInt(tEl.dataset.page || '1', 10) || 1);
    if (tgt && pages[tgt] != null) {
      pages[tgt] = nextP;
      syncUrl();
      if (tgt === 'plugins') renderPlugins(true);
      else if (tgt === 'scores') renderModelsTab(true);
      else renderActivityView(true);
    }
    return;
  }
  if (act === 'sort-table') { toggleTableSort(tEl.dataset.table || '', tEl.dataset.col || ''); return; }
  if (act === 'set-scenes-filter') { tableFilter.scenesF = tEl.dataset.scfilter || 'all'; renderScenesCatalog(true); return; }
  if (act === 'set-backends-filter') { tableFilter.backendsF = tEl.dataset.bfilter || 'all'; renderBackends(true); return; }
  if (act === 'reset-filters') { resetFilters(); return; }
  if (act === 'reset-guardrail') { resetGuardrail(tEl.dataset.target, tEl); return; }
  if (act === 'toggle-ui-autostart') { saveUiPrefs({ auto_start: tEl.dataset.nextEnabled === '1' }, tEl); return; }
  if (act === 'set-ui-idle') { saveUiPrefs({ idle_shutdown_min: parseInt(tEl.dataset.idleMin || '0', 10) || 0 }, tEl); return; }
  if (act === 'stop-ui-service') { stopUiService(tEl); return; }
  if (act === 'set-update-mode') { saveUpdatePrefs({ mode: tEl.dataset.mode }, tEl); return; }
  if (act === 'toggle-plugins-auto') { saveUpdatePrefs({ plugins_auto_update: tEl.dataset.nextEnabled === '1' }, tEl); return; }
  if (act === 'cancel-job') { ev.stopPropagation(); cancelJob(tEl.dataset.jobId, tEl); return; }
  if (act === 'open-job') { ev.stopPropagation(); openJobDetail(tEl.dataset.jobId); return; }
  if (act === 'open-chain') { openChainRow(tEl); return; }
  if (act === 'open-event') { openEventRow(tEl); return; }
  if (act === 'open-recent') { openRecentRow(tEl); return; }
  if (act === 'open-trace') { openTrace(tEl.dataset.trace); return; }
  if (act === 'show-snip') { showSnip(tEl.dataset.snip); return; }
  if (act === 'toggle-plugin') { togglePluginState(tEl.dataset.pluginId, tEl.dataset.nextEnabled === '1', tEl); return; }
  if (act === 'fp-probe') { runFingerprintUi(tEl.dataset.target, false, tEl); return; }
  if (act === 'fp-baseline') { runFingerprintUi(tEl.dataset.target, true, tEl); return; }
  if (act === 'check-plugin-updates') { checkPluginUpdatesUi(tEl); return; }
  if (act === 'update-all-plugins') { updatePluginUi(null, tEl); return; }
  if (act === 'update-plugin') { updatePluginUi(tEl.dataset.pluginId, tEl); return; }
  if (act === 'pin-plugin') { pinPluginUi(tEl.dataset.pluginId, tEl.dataset.nextPin === '1', tEl); return; }
  if (act === 'rollback-plugin') { rollbackPluginUi(tEl.dataset.pluginId, tEl); return; }
  if (act === 'confirm-preset') { confirmPluginPreset(tEl); return; }
  if (act === 'cancel-preset') { cancelPluginPreset(); return; }
  if (act === 'open-plugin') { openPluginDetail(tEl.dataset.pluginId); return; }
  if (act === 'open-cli-guide') { openCliGuide(); return; }
  if (act === 'set-breakdown') { setBreakdownMode(tEl.dataset.mode); return; }
  if (act === 'set-plugins-sub') { setPluginsSub(tEl.dataset.sub); return; }
  if (act === 'set-score-filter') { curScoreFilter = tEl.dataset.sfilter || 'all'; pages.scores = 1; renderModelsTab(true); return; }
  if (act === 'set-demotion') { saveDemotionPrefUi(tEl.dataset.mode, tEl); return; }
  if (act === 'scan-models') { scanInstalledModelsUi(tEl); return; }
  if (act === 'onboard-scan') { setMainTab('models'); setExpertMode(true); scanInstalledModelsUi(document.getElementById('scanModelsBtn')); return; }
  if (act === 'toggle-expert-mode') { setExpertMode(!expertMode); return; }
  if (act === 'open-expert-models') {
    setMainTab('models');
    setExpertMode(true);
    const ex = document.getElementById('expertModelsView');
    if (ex && ex.scrollIntoView) ex.scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  if (act === 'smart-optimize') { smartOptimizeAction(); return; }
  if (act === 'apply-optimize-plan') { applyOptimizePlanUi(tEl); return; }
  if (act === 'unpin-scene') { unpinSceneUi(tEl.dataset.scene, tEl); return; }
  if (act === 'open-sidebar') { setSidebarOpen(true); return; }
  if (act === 'close-sidebar') { setSidebarOpen(false); return; }
  if (act === 'toggle-rail') {
    const sh = document.getElementById('appShell');
    setSidebarRail(!(sh && sh.classList.contains('rail')));
    return;
  }
  if (act === 'vote-feedback') {
    submitFeedback(tEl.dataset.runId, tEl.dataset.dir, tEl.dataset.targetKey, tEl.dataset.scene, tEl.dataset.gray === '1', tEl);
    return;
  }
  if (act === 'pool-smoke') { runSmokeProbeUi(tEl.dataset.target, tEl); return; }
  if (act === 'pool-primary' || act === 'pool-move' || act === 'pool-remove' || act === 'pool-add') {
    const role = tEl.dataset.role || '';
    const list = (((snap && snap.role_pool) || {})[role] || []).map(_poolEntryId).filter(Boolean);
    const idx = parseInt(tEl.dataset.idx || '-1', 10);
    if (act === 'pool-primary' && idx > 0 && idx < list.length) {
      const picked = list.splice(idx, 1)[0];
      list.unshift(picked);
      updatePoolCandidates(role, list, tEl);
    } else if (act === 'pool-move' && idx >= 0 && idx < list.length) {
      const d = parseInt(tEl.dataset.delta || '0', 10);
      const ni = idx + d;
      if (ni >= 0 && ni < list.length) {
        const tmp = list[idx]; list[idx] = list[ni]; list[ni] = tmp;
        updatePoolCandidates(role, list, tEl);
      }
    } else if (act === 'pool-remove' && idx >= 0 && idx < list.length) {
      list.splice(idx, 1);
      updatePoolCandidates(role, list, tEl);
    } else if (act === 'pool-add') {
      const sel = document.getElementById('pool-add-select-' + role);
      const val = sel ? String(sel.value || '').trim() : '';
      if (val && list.indexOf(val) === -1) {
        list.push(val);
        updatePoolCandidates(role, list, tEl);
      }
    }
    return;
  }
  if (act === 'score-reset') { resetScoreUi(tEl.dataset.targetKey, false, tEl, tEl.dataset.scene || ''); return; }
  if (act === 'reset-all-scores') { resetScoreUi('', true, tEl, ''); return; }
  if (act === 'score-unblock') { unblockScoreUi(tEl.dataset.targetKey, tEl); return; }
  if (act === 'pick-pause-choice') {
    let card = tEl;
    while (card && !(card.classList && card.classList.contains('pause-card'))) {
      card = card.parentElement;
    }
    if (card) {
      const jid = tEl.dataset.jobId || card.dataset.jobId || '';
      const choice = tEl.dataset.choice || '';
      const cmd = 'python3 scripts/offload.py resume ' + jid + ' --input ' + _shellQuoteArg(choice);
      card.querySelectorAll('.choice-chip').forEach(function (c) { c.classList.toggle('active', c === tEl); });
      const codeEl = card.querySelector('.pause-cmd');
      if (codeEl) codeEl.textContent = cmd;
      const copyBtn = card.querySelector('[data-act="copy-text"]');
      if (copyBtn) copyBtn.dataset.copyText = cmd;
    }
    return;
  }
  if (act === 'copy-text') {
    const txt = tEl.dataset.copyText || '';
    const orig = tEl.dataset.origLabel || tEl.textContent || t('plugins.copy');
    tEl.dataset.origLabel = orig;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(function () {
        tEl.textContent = t('plugins.copied');
        showToast(t('toast.copied'), 'ok');
        setTimeout(function () { tEl.textContent = tEl.dataset.origLabel || orig; }, 1400);
      }).catch(function () {
        showToast(t('toast.copyFailed'), 'err');
      });
    } else {
      showToast(t('toast.copyFailed'), 'err');
    }
    return;
  }
  if (act === 'open-council') {
    const cid = tEl.dataset.councilId || '';
    const found = ((snap && snap.council_runs) || []).find(function (c) { return String(c.council_id || "") === cid; });
    if (found) { drawerState = { kind: 'council', data: found }; showDrawer(); }
    return;
  }
  if (act === 'open-roi-card') {
    drawerState = { kind: 'roi', data: {} };
    showDrawer();
    return;
  }
  if (act === 'download-roi-svg') {
    const svgText = buildSanitizedRoiSvg();
    const a = document.createElement("a");
    a.href = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgText);
    a.download = 'agent-offload-roi.svg';
    document.body.appendChild(a);
    a.click();
    a.remove();
    showToast(t('roi.downloaded'), 'ok');
    return;
  }
  if (act === 'open-cmd-palette') { openCmdPalette(); return; }
  if (act === 'close-cmd-palette') {
    if (ev.target && ev.target.closest && ev.target.closest("[data-stop-close]")) return;
    closeCmdPalette();
    return;
  }
  if (act === 'run-cmd-item') {
    const cid = tEl.dataset.cmdId || '';
    executeCmdPaletteItem(cid);
    return;
  }
  if (act === 'storage-cleanup') {
    runStorageCleanupUi(tEl.dataset.dryRun === '1', tEl);
    return;
  }
  if (act === 'set-session-filter') {
    sessionFilterMode = tEl.dataset.sfilter || 'all';
    document.querySelectorAll('#sessionsFilterBar .chip-btn').forEach(function (b) {
      b.classList.toggle('active', (b.dataset.sfilter || 'all') === sessionFilterMode);
    });
    renderWorkerSessions(true);
    return;
  }
  if (act === 'save-session-hygiene') {
    saveSessionHygieneUi(tEl);
    return;
  }
  if (act === 'session-view') {
    openSessionBackupDrawer(tEl.dataset.skey || '');
    return;
  }
  if (act === 'session-pin') {
    runSessionActionUi('/api/sessions/pin', { session_key: tEl.dataset.skey || '', pinned: tEl.dataset.pin === '1' }, tEl);
    return;
  }
  if (act === 'session-clean') {
    runSessionActionUi('/api/sessions/clean', { session_key: tEl.dataset.skey || '' }, tEl, t('sh.cleanedOk'));
    return;
  }
  if (act === 'session-restore') {
    runSessionRestoreUi(tEl.dataset.skey || '', tEl);
    return;
  }
  if (act === 'session-del-backup') {
    if (!window.confirm(t('sh.confirmDelBak'))) return;
    runSessionActionUi('/api/sessions/delete-backup', { session_key: tEl.dataset.skey || '' }, tEl);
    return;
  }
  if (act === 'session-prune-unmanaged') {
    runPruneUnmanagedUi(tEl.dataset.deadWt === '1', tEl);
    return;
  }
  if (act === 'export-config') {
    runExportConfigUi(tEl);
    return;
  }
  if (act === 'restore-backup') {
    runRestoreBackupUi(tEl.dataset.backupName || '', tEl);
    return;
  }
});

/* === v3.2.0 Ecosystem Polish: Councils, 4-Host Builder, Storage/Export/Restore, Cmd+K, SVG ROI === */
let sessionFilterMode = 'all';

function _mkTipBtn(tipKey) {
  const b = _el('button', 'tip-btn', '?');
  b.type = 'button';
  b.dataset.tipKey = tipKey;
  b.setAttribute('aria-label', tipKey);
  return b;
}

function renderSessionHygieneSettings(force) {
  const host = document.getElementById('sessionHygieneBody');
  if (!host) return;
  const sh = (snap && snap.session_hygiene) || {};
  const cfg = sh.config || {};
  const caps = sh.capabilities || {};
  const counts = sh.counts || {};
  const isRemote = (snap && snap.access_context) === 'remote';
  const sig = { lang: lang, cfg: cfg, counts: counts, isRemote: isRemote };
  if (!_changed('session_hygiene_cfg', sig) && !force) return;
  host.textContent = '';

  const wrap = _el('div', 'policy-card');
  wrap.style.marginBottom = '14px';

  const hd = _el('div', 'card-head');
  const h3 = _el('h3', '');
  h3.appendChild(document.createTextNode(t('sh.title') + ' '));
  h3.appendChild(_mkTipBtn('tip.sh.master'));
  hd.appendChild(h3);
  const badge = _el('span', 'pill ' + (cfg.auto_cleanup ? 'ok' : ''), cfg.auto_cleanup ? t('sh.autoOn') : t('sh.autoOff'));
  hd.appendChild(badge);
  wrap.appendChild(hd);

  const desc = _el('div', 'muted', t('sh.desc'));
  desc.style.fontSize = '12px';
  desc.style.marginBottom = '10px';
  wrap.appendChild(desc);

  const mkCheckRow = function (id, labelKey, tipKey, checked) {
    const row = _el('label', 'controls');
    row.style.marginBottom = '8px';
    row.style.display = 'flex';
    row.style.alignItems = 'center';
    row.style.gap = '6px';
    const cb = document.createElement("input");
    cb.type = 'checkbox';
    cb.id = id;
    cb.checked = !!checked;
    if (isRemote) cb.disabled = true;
    row.appendChild(cb);
    row.appendChild(_el('span', '', t(labelKey)));
    row.appendChild(_mkTipBtn(tipKey));
    return row;
  };

  wrap.appendChild(mkCheckRow('shAutoCleanup', 'sh.autoCleanup', 'tip.sh.master', cfg.auto_cleanup));

  const grid = _el('div', 'controls');
  grid.style.flexWrap = 'wrap';
  grid.style.gap = '12px';
  grid.style.marginBottom = '10px';

  const timingBox = _el('div', 'controls');
  timingBox.appendChild(_el('span', 'muted', t('sh.timing')));
  timingBox.appendChild(_mkTipBtn('tip.sh.timing'));
  const selTiming = document.createElement("select");
  selTiming.id = 'shCleanupTiming';
  selTiming.style.cssText = 'background:var(--panel2);color:var(--text);border:1px solid var(--border);border-radius:7px;padding:4px 8px;font-size:12px;';
  if (isRemote) selTiming.disabled = true;
  [['after_idle', t('sh.timingIdle')], ['immediate', t('sh.timingImmediate')]].forEach(function (pair) {
    const o = document.createElement("option");
    o.value = pair[0];
    o.textContent = pair[1];
    o.selected = (cfg.cleanup_timing || 'after_idle') === pair[0];
    selTiming.appendChild(o);
  });
  timingBox.appendChild(selTiming);
  grid.appendChild(timingBox);

  const graceBox = _el('div', 'controls');
  graceBox.appendChild(_el('span', 'muted', t('sh.graceMin')));
  const inGrace = document.createElement("input");
  inGrace.type = 'number';
  inGrace.id = 'shIdleGraceMin';
  inGrace.min = '1';
  inGrace.max = '1440';
  inGrace.style.cssText = 'width:76px;background:var(--panel2);color:var(--text);border:1px solid var(--border);border-radius:7px;padding:4px 8px;font-size:12px;';
  inGrace.value = String(cfg.idle_grace_minutes || 10);
  if (isRemote) inGrace.disabled = true;
  graceBox.appendChild(inGrace);
  grid.appendChild(graceBox);

  const retBox = _el('div', 'controls');
  retBox.appendChild(_el('span', 'muted', t('sh.retentionDays')));
  retBox.appendChild(_mkTipBtn('tip.sh.backup'));
  const selRet = document.createElement("select");
  selRet.id = 'shRetentionDays';
  selRet.style.cssText = 'background:var(--panel2);color:var(--text);border:1px solid var(--border);border-radius:7px;padding:4px 8px;font-size:12px;';
  if (isRemote) selRet.disabled = true;
  [3, 7, 14, 30].forEach(function (d) {
    const o = document.createElement("option");
    o.value = String(d);
    o.textContent = t('sh.days', { d: d });
    o.selected = Number(cfg.backup_retention_days || 7) === d;
    selRet.appendChild(o);
  });
  retBox.appendChild(selRet);
  grid.appendChild(retBox);
  wrap.appendChild(grid);

  wrap.appendChild(mkCheckRow('shBackupBefore', 'sh.backupBefore', 'tip.sh.backup', cfg.backup_before_delete !== false));
  wrap.appendChild(mkCheckRow('shKeepError', 'sh.keepError', 'tip.sh.keepError', cfg.keep_on_error !== false));
  wrap.appendChild(mkCheckRow('shKeepNeedsInput', 'sh.keepNeedsInput', 'tip.sh.keepNeedsInput', cfg.keep_on_needs_input !== false));
  wrap.appendChild(mkCheckRow('shKeepTakeover', 'sh.keepTakeover', 'tip.sh.keepTakeover', cfg.keep_on_user_takeover !== false));

  const tipsBox = _el('div', 'storage-stat');
  tipsBox.style.margin = '10px 0';
  tipsBox.style.padding = '10px 12px';
  tipsBox.appendChild(_el('strong', '', t('sh.tipsTitle')));
  const tipsTxt = _el('div', 'muted', t('sh.tipsBody', { d: cfg.backup_retention_days || 7 }));
  tipsTxt.style.fontSize = '12px';
  tipsTxt.style.lineHeight = '1.65';
  tipsTxt.style.marginTop = '6px';
  tipsTxt.style.whiteSpace = 'pre-line';
  tipsBox.appendChild(tipsTxt);
  wrap.appendChild(tipsBox);

  const capHd = _el('div', 'muted', t('sh.capsTitle'));
  capHd.style.fontSize = '11.5px';
  capHd.style.marginBottom = '6px';
  wrap.appendChild(capHd);
  const capRow = _el('div', 'controls');
  capRow.style.flexWrap = 'wrap';
  capRow.style.gap = '6px';
  capRow.style.marginBottom = '10px';
  Object.keys(caps).forEach(function (bk) {
    const c = caps[bk] || {};
    const cls = c.tier === 'isolated' || c.tier === 'zero' ? 'ok' : (c.supports_auto_delete ? '' : 'warn');
    const lbl = bk + ': ' + (c.supports_lossless_restore ? t('sh.capAutoRestore') : (c.supports_auto_delete ? t('sh.capAutoBackup') : (c.tier === 'zero' ? t('sh.capZero') : t('sh.capNoDelete'))));
    const pill = _el('span', 'pill ' + cls, lbl);
    pill.title = lang === 'zh' ? (c.note_zh || c.note_en || '') : (c.note_en || '');
    capRow.appendChild(pill);
  });
  wrap.appendChild(capRow);

  const saveRow = _el('div', 'controls');
  const saveBtn = _el('button', 'btn-sm primary', t('sh.saveBtn'));
  saveBtn.type = 'button';
  saveBtn.id = 'saveSessionHygieneBtn';
  saveBtn.dataset.act = 'save-session-hygiene';
  if (isRemote) saveBtn.disabled = true;
  saveRow.appendChild(saveBtn);
  const statNote = _el('span', 'muted mono', t('sh.statSummary', { a: counts.active || 0, b: counts.backed_up || 0, sz: _fmtBytes(sh.backup_total_bytes || 0) }));
  statNote.style.fontSize = '11.5px';
  saveRow.appendChild(statNote);
  wrap.appendChild(saveRow);
  host.appendChild(wrap);
}

async function saveSessionHygieneUi(btn) {
  const payload = {
    auto_cleanup: !!(document.getElementById('shAutoCleanup') && document.getElementById('shAutoCleanup').checked),
    cleanup_timing: (document.getElementById('shCleanupTiming') && document.getElementById('shCleanupTiming').value) || 'after_idle',
    idle_grace_minutes: Number((document.getElementById('shIdleGraceMin') && document.getElementById('shIdleGraceMin').value) || 10),
    backup_before_delete: !!(document.getElementById('shBackupBefore') && document.getElementById('shBackupBefore').checked),
    backup_retention_days: Number((document.getElementById('shRetentionDays') && document.getElementById('shRetentionDays').value) || 7),
    keep_on_error: !!(document.getElementById('shKeepError') && document.getElementById('shKeepError').checked),
    keep_on_needs_input: !!(document.getElementById('shKeepNeedsInput') && document.getElementById('shKeepNeedsInput').checked),
    keep_on_user_takeover: !!(document.getElementById('shKeepTakeover') && document.getElementById('shKeepTakeover').checked),
  };
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/sessions/policy', { method: 'POST', body: JSON.stringify(payload) });
    if (res && res.ok) {
      showToast(t('sh.saved'), 'ok');
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Failed', 'err');
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _shStateBadge(s) {
  const st = s.hygiene_state || 'kept';
  if (st === 'active') return _el('span', 'pill ok', t('sh.stateActive'));
  if (st === 'cooling') {
    const mins = Math.max(1, Math.ceil(Number(s.cooling_remaining_sec || 0) / 60));
    return _el('span', 'pill warn', t('sh.stateCooling', { m: mins }));
  }
  if (st === 'backed_up') return _el('span', 'pill', t('sh.stateBackedUp'));
  if (st === 'takeover') return _el('span', 'pill ok', t('sh.stateTakeover'));
  if (st === 'unsupported') return _el('span', 'pill warn', t('sh.stateUnsupported'));
  if (st === 'purged') return _el('span', 'pill', t('sh.statePurged'));
  return _el('span', 'pill', t('sh.stateKept'));
}

function renderWorkerSessions(force) {
  const host = document.getElementById('sessionsBody');
  if (!host) return;
  const sh = (snap && snap.session_hygiene) || {};
  const isRemote = (snap && snap.access_context) === 'remote' || !!sh.remote_redacted;
  const sessions = sh.sessions || [];
  const unmanaged = sh.unmanaged || [];
  const sig = { lang: lang, isRemote: isRemote, mode: sessionFilterMode, n: sessions.length, u: unmanaged.length, cfg: sh.config || {}, ts: sessions.slice(0, 8).map(function (x) { return [x.session_key, x.hygiene_state, x.pinned, x.backup_size_bytes]; }) };
  if (!_changed('worker_sessions', sig) && !force) return;
  host.textContent = '';

  if (isRemote) {
    host.appendChild(_el('div', 'empty', t('sh.remoteHidden')));
    return;
  }

  if (sessionFilterMode === 'unmanaged') {
    const bar = _el('div', 'controls');
    bar.style.marginBottom = '10px';
    const bAll = _el('button', 'btn-sm danger', t('sh.pruneUnmanagedBtn') + ' (' + unmanaged.length + ')');
    bAll.type = 'button';
    bAll.dataset.act = 'session-prune-unmanaged';
    bAll.dataset.deadWt = '0';
    bAll.disabled = unmanaged.length === 0;
    bar.appendChild(bAll);
    const deadCnt = unmanaged.filter(function (u) { return !!u.is_dead_worktree; }).length;
    const bWt = _el('button', 'btn-sm', t('sh.pruneDeadWtBtn') + ' (' + deadCnt + ')');
    bWt.type = 'button';
    bWt.dataset.act = 'session-prune-unmanaged';
    bWt.dataset.deadWt = '1';
    bWt.disabled = deadCnt === 0;
    bar.appendChild(bWt);
    host.appendChild(bar);
    if (!unmanaged.length) {
      host.appendChild(_el('div', 'empty', t('sh.emptyUnmanaged')));
      return;
    }
    const tbl = document.createElement("table");
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    [t('sh.colBackend'), t('sh.colTitle'), t('sh.colCwd'), t('sh.colState')].forEach(function (h) { hr.appendChild(_el('th', '', h)); });
    thead.appendChild(hr);
    tbl.appendChild(thead);
    const tbody = document.createElement("tbody");
    unmanaged.forEach(function (u) {
      const tr = document.createElement("tr");
      tr.appendChild(_el('td', 'mono', u.backend || ''));
      tr.appendChild(_el('td', '', u.title || u.session_id || ''));
      tr.appendChild(_el('td', 'mono muted', u.cwd || ''));
      tr.appendChild(_el('td', '', u.is_dead_worktree ? t('sh.tagDeadWt') : t('sh.tagHeadless')));
      tbody.appendChild(tr);
    });
    tbl.appendChild(tbody);
    host.appendChild(tbl);
    return;
  }

  const filtered = sessions.filter(function (s) {
    if (sessionFilterMode === 'active') return ['active', 'cooling', 'kept', 'takeover', 'unsupported'].indexOf(s.hygiene_state) >= 0;
    if (sessionFilterMode === 'cooling') return s.hygiene_state === 'cooling';
    if (sessionFilterMode === 'backed_up') return s.hygiene_state === 'backed_up' && !!s.backup_path;
    if (sessionFilterMode === 'pinned') return !!s.pinned;
    return true;
  });

  if (!filtered.length) {
    host.appendChild(_el('div', 'empty', t('sh.empty')));
    return;
  }

  const tbl = document.createElement("table");
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  [t('sh.colBackend'), t('sh.colTitle'), t('sh.colState'), t('sh.colBackup'), t('sh.colActions')].forEach(function (h) { hr.appendChild(_el('th', '', h)); });
  thead.appendChild(hr);
  tbl.appendChild(thead);
  const tbody = document.createElement("tbody");
  filtered.forEach(function (s) {
    const tr = document.createElement("tr");
    const tdB = _el('td', 'mono');
    tdB.appendChild(_el('span', 'pill', s.backend || ''));
    tr.appendChild(tdB);

    const tdT = _el('td', '');
    tdT.appendChild(_el('div', '', s.title || s.session_id || ''));
    const sub = _el('div', 'mono muted', (s.session_id || '').slice(0, 14) + (s.scene ? (' · ' + s.scene) : ''));
    sub.style.fontSize = '11px';
    tdT.appendChild(sub);
    tr.appendChild(tdT);

    const tdS = _el('td', '');
    tdS.appendChild(_shStateBadge(s));
    if (s.pinned) {
      const pTag = _el('span', 'pill ok', t('sh.tagPin'));
      pTag.style.marginLeft = '4px';
      tdS.appendChild(pTag);
    }
    tr.appendChild(tdS);

    const tdBak = _el('td', 'mono muted');
    if (s.backup_path) {
      const sz = _fmtBytes(s.backup_size_bytes || 0);
      if (s.pinned) {
        tdBak.textContent = t('sh.backupPinned', { sz: sz });
      } else {
        const dLeft = Math.max(1, Math.ceil(Number(s.backup_remaining_sec || 0) / 86400));
        tdBak.textContent = t('sh.backupDays', { d: dLeft, sz: sz });
      }
    } else {
      tdBak.textContent = t('sh.backupNone');
    }
    tr.appendChild(tdBak);

    const tdAct = _el('td', '');
    const acts = _el('div', 'controls');
    acts.style.gap = '4px';
    if (s.backup_path) {
      const vBtn = _el('button', 'btn-sm', t('sh.btnView'));
      vBtn.type = 'button';
      vBtn.title = t('sh.tipActView');
      vBtn.dataset.act = 'session-view';
      vBtn.dataset.skey = s.session_key;
      acts.appendChild(vBtn);
    }
    const pinBtn = _el('button', 'btn-sm', s.pinned ? t('sh.btnUnpin') : t('sh.btnPin'));
    pinBtn.type = 'button';
    pinBtn.title = t('sh.tipActPin');
    pinBtn.dataset.act = 'session-pin';
    pinBtn.dataset.skey = s.session_key;
    pinBtn.dataset.pin = s.pinned ? '0' : '1';
    acts.appendChild(pinBtn);

    if (s.supports_auto_delete && s.origin !== 'user' && s.status !== 'running' && s.status !== 'needs_input' && ['cooling', 'kept'].indexOf(s.hygiene_state) >= 0) {
      const cBtn = _el('button', 'btn-sm danger', t('sh.btnClean'));
      cBtn.type = 'button';
      cBtn.title = t('sh.tipActClean');
      cBtn.dataset.act = 'session-clean';
      cBtn.dataset.skey = s.session_key;
      acts.appendChild(cBtn);
    }
    if (s.backup_path && s.hygiene_state === 'backed_up') {
      const rBtn = _el('button', 'btn-sm', s.backup_restorable ? t('sh.btnRestore') : t('sh.btnCarryover'));
      rBtn.type = 'button';
      rBtn.title = s.backup_restorable ? t('sh.tipActRestore') : t('sh.tipActCarryover');
      rBtn.dataset.act = 'session-restore';
      rBtn.dataset.skey = s.session_key;
      acts.appendChild(rBtn);
      const dBtn = _el('button', 'btn-sm danger', t('sh.btnDelBak'));
      dBtn.type = 'button';
      dBtn.title = t('sh.tipActDelBak');
      dBtn.dataset.act = 'session-del-backup';
      dBtn.dataset.skey = s.session_key;
      acts.appendChild(dBtn);
    }
    tdAct.appendChild(acts);
    tr.appendChild(tdAct);
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  host.appendChild(tbl);
}

async function openSessionBackupDrawer(skey) {
  if (!skey) return;
  const res = await api('/api/sessions/detail?key=' + encodeURIComponent(skey));
  if (!res || !res.ok || !res.session) {
    showToast((res && res.error) || 'Failed to load backup', 'err');
    return;
  }
  drawerState = { kind: 'session_backup', data: res.session };
  showDrawer();
}

function renderSessionBackupDrawer(box, s) {
  box.textContent = '';
  const bak = s.backup || {};
  const meta = _el('div', 'storage-stat');
  meta.style.marginBottom = '10px';
  meta.appendChild(_el('div', 'mono', (s.backend || '') + ' · ' + (s.session_id || '')));
  meta.appendChild(_el('div', 'muted', (s.cwd || '') + (s.notes ? (' · ' + s.notes) : '')));
  box.appendChild(meta);

  if (bak.prompt) {
    box.appendChild(_el('h4', '', t('sh.drawerPrompt')));
    const pPre = _el('pre', 'mono', String(bak.prompt).slice(0, 6000));
    pPre.style.whiteSpace = 'pre-wrap';
    box.appendChild(pPre);
  }
  if (bak.output) {
    box.appendChild(_el('h4', '', t('sh.drawerOutput')));
    const oPre = _el('pre', 'mono', String(bak.output).slice(0, 14000));
    oPre.style.whiteSpace = 'pre-wrap';
    box.appendChild(oPre);
  }
}

async function runSessionActionUi(url, payload, btn, okMsg) {
  if (btn) btn.disabled = true;
  try {
    const res = await api(url, { method: 'POST', body: JSON.stringify(payload) });
    if (res && res.ok) {
      showToast(okMsg || 'OK', 'ok');
      await refresh(false);
    } else {
      showToast((res && (res.error || res.message || res.reason)) || 'Action failed', 'err');
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runSessionRestoreUi(skey, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/sessions/restore', { method: 'POST', body: JSON.stringify({ session_key: skey }) });
    if (res && res.ok) {
      if (res.mode === 'context_carryover' && res.carryover_prompt) {
        try { await navigator.clipboard.writeText(res.carryover_prompt); } catch (e) {}
        showToast(t('sh.carryoverCopied'), 'ok');
      } else {
        showToast(t('sh.restoredOk'), 'ok');
      }
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Restore failed', 'err');
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runPruneUnmanagedUi(onlyDeadWt, btn) {
  const sh = (snap && snap.session_hygiene) || {};
  const list = (sh.unmanaged || []).filter(function (u) { return !onlyDeadWt || !!u.is_dead_worktree; });
  if (!list.length) return;
  if (!window.confirm(t('sh.confirmPrune', { n: list.length }))) return;
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/sessions/prune', {
      method: 'POST',
      body: JSON.stringify({ apply: true, only_unmanaged: true, only_dead_worktrees: onlyDeadWt }),
    });
    if (res && res.ok) {
      showToast(t('sh.prunedMsg', { n: res.cleaned_count || 0, d: res.backup_retention_days || 7 }), 'ok');
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Prune failed', 'err');
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}
let hostBuilderState = { host: 'antigravity', hookProfile: 'full', includePlan: false, includeExec: false, model: '', projectRules: '' };
let storageCleanupMsg = '';
let armedRestoreName = '';
let armedRestoreTimer = null;
let cmdPaletteOpen = false;
let cmdPaletteActiveIdx = 0;

function _fmtBytes(n) {
  const v = Math.max(0, Number(n || 0));
  if (v < 1024) return v + ' B';
  if (v < 1048576) return (v / 1024).toFixed(1) + ' KB';
  return (v / 1048576).toFixed(2) + ' MB';
}

function _xmlEsc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function _buildInitHostCmdLocal(st) {
  const h = st.host || 'antigravity';
  const parts = ['python3', 'scripts/offload.py', 'init-host', h];
  if (st.hookProfile && st.hookProfile !== 'full') { parts.push('--hook-profile', st.hookProfile); }
  if (st.includePlan) parts.push('--include-plan');
  if (st.includeExec) parts.push('--include-exec');
  const m = String(st.model || '').trim();
  if (m && /^[A-Za-z0-9._:/-]{1,120}$/.test(m)) { parts.push('--model', _shellQuoteArg(m)); }
  const pr = String(st.projectRules || '').trim();
  if (h === 'cursor' && pr && pr.indexOf("..") === -1) { parts.push('--project-rules', _shellQuoteArg(pr)); }
  return parts.join(' ');
}

function renderCouncils(force) {
  const host = document.getElementById('councilsBody');
  if (!host) return;
  const runs = (snap && snap.council_runs) || [];
  const sig = { lang: lang, n: runs.length, first: runs[0] ? runs[0].council_id : '' };
  if (!_changed('councils_tbl', sig) && !force) return;
  host.textContent = '';
  if (!runs.length) {
    host.appendChild(_el('div', 'empty', t('council.empty')));
    return;
  }
  const tbl = _el('table', '');
  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  [t('council.colScene'), t('council.colAgreement'), t('council.colFindings'), t('council.colReviewers'), t('council.colCost'), t('audit.time')].forEach(function (lbl) {
    htr.appendChild(_el('th', '', lbl));
  });
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = document.createElement("tbody");
  runs.forEach(function (r) {
    const tr = _el('tr', 'row-click');
    tr.tabIndex = 0;
    tr.dataset.act = 'open-council';
    tr.dataset.councilId = r.council_id || '';
    const tdScene = _el('td', 'mono');
    tdScene.textContent = (r.scene || 'review-diff') + ' (R' + (r.round || 1) + '/' + (r.max_rounds || 2) + ')';
    tr.appendChild(tdScene);

    const tdAg = _el('td', '');
    const agCls = r.agreement === 'unanimous_pass' ? 'band-trusted' : (r.disagreement ? 'st-partial_timeout' : 'band-degraded');
    tdAg.appendChild(_el('span', 'pill ' + agCls, String(r.agreement || 'unknown')));
    tr.appendChild(tdAg);

    const tot = r.totals || {};
    const tdF = _el('td', 'mono num', 'H:' + (tot.high || 0) + ' M:' + (tot.medium || 0) + ' L:' + (tot.low || 0));
    tr.appendChild(tdF);

    const revText = (r.members || []).map(function (m) {
      return (m.role_id || m.family || m.backend) + ':' + (m.model || '-');
    }).join(' | ');
    tr.appendChild(_el('td', 'mono', revText));

    tr.appendChild(_el('td', 'mono num', '$' + Number(r.total_cost_usd || 0).toFixed(4) + ' · ' + fmtTok(r.total_shielded_tokens || 0)));
    tr.appendChild(_el('td', 'mono muted', fmtLocalTs(r)));
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  host.appendChild(tbl);
}

function renderCouncilDrawer(box, run) {
  box.textContent = '';
  const summary = _el('div', 'policy-card');
  summary.style.marginBottom = '10px';
  const topRow = _el('div', 'controls');
  topRow.style.justifyContent = 'space-between';
  const agLabel = run.disagreement ? t('council.divergent') : t('council.consensus');
  const agPill = _el('span', 'pill ' + (run.disagreement ? 'st-partial_timeout' : 'band-trusted'), agLabel + ' (' + (run.agreement || 'unknown') + ')');
  topRow.appendChild(agPill);
  const divPill = _el('span', 'pill ' + (run.diversity_verified ? 'band-trusted' : 'st-partial_timeout'), run.diversity_verified ? t('council.diversityOk') : (run.diversity_warning || t('council.diversityWarn')));
  topRow.appendChild(divPill);
  summary.appendChild(topRow);
  const metaLine = _el('div', 'mono muted', (run.scene || 'review-diff') + ' · R' + (run.round || 1) + '/' + (run.max_rounds || 2) + ' · $' + Number(run.total_cost_usd || 0).toFixed(4) + ' · ' + fmtTok(run.total_shielded_tokens || 0));
  metaLine.style.fontSize = '12px';
  metaLine.style.marginTop = '6px';
  summary.appendChild(metaLine);
  box.appendChild(summary);

  const grid = _el('div', 'council-diff-grid');
  (run.members || []).forEach(function (m) {
    const col = _el('div', 'council-col');
    const head = _el('div', 'controls');
    head.style.justifyContent = 'space-between';
    const title = _el('strong', 'mono', (m.role_id ? (m.role_id + ' · ') : '') + (m.backend || '-') + '/' + (m.model || '-'));
    title.style.fontSize = '12px';
    head.appendChild(title);
    const vCls = m.verdict === 'PASS' ? 'band-trusted' : (m.verdict === 'NEEDS_FIX' ? 'band-degraded' : 'band-standard');
    head.appendChild(_el('span', 'pill ' + vCls, m.ok ? (m.verdict || 'UNKNOWN') : ('ERR')));
    col.appendChild(head);

    const pills = _el('div', 'controls');
    pills.style.gap = '6px';
    if (m.family) pills.appendChild(_el('span', 'badge', m.family));
    pills.appendChild(_el('span', 'badge', 'H:' + (m.high || 0) + ' M:' + (m.medium || 0) + ' L:' + (m.low || 0)));
    pills.appendChild(_el('span', 'muted mono', (m.duration_ms || 0) + 'ms · $' + Number(m.cost_usd || 0).toFixed(4)));
    col.appendChild(pills);

    const pre = _el('pre', 'council-excerpt', m.excerpt || m.error || t('council.noExcerpt'));
    col.appendChild(pre);
    grid.appendChild(col);
  });
  box.appendChild(grid);
}

function renderHostStatus(force) {
  const host = document.getElementById('hostStatusBody');
  if (!host) return;
  const hs = (snap && snap.host_status) || {};
  const rows = hs.hosts || [];
  const sig = { lang: lang, rows: rows, hb: hostBuilderState };
  if (!_changed('host_status', sig) && !force) return;
  host.textContent = '';

  const wrap = _el('div', 'policy-card');
  wrap.style.marginBottom = '14px';
  const hd = _el('div', 'card-head');
  hd.appendChild(_el('h3', '', t('hosts.title')));
  wrap.appendChild(hd);
  const desc = _el('div', 'muted', t('hosts.desc'));
  desc.style.fontSize = '12px';
  desc.style.marginBottom = '10px';
  wrap.appendChild(desc);

  const grid = _el('div', 'host-status-grid');
  rows.forEach(function (r) {
    const card = _el('div', 'host-card');
    const top = _el('div', 'controls');
    top.style.justifyContent = 'space-between';
    top.appendChild(_el('strong', '', r.label || r.host));
    const stCls = r.status === 'ok' ? 'band-trusted' : (r.status === 'drift' ? 'st-partial_timeout' : 'band-standard');
    const stLbl = r.status === 'ok' ? t('hosts.statusOk') : (r.status === 'drift' ? t('hosts.statusDrift') : t('hosts.statusMissing'));
    top.appendChild(_el('span', 'pill ' + stCls, stLbl));
    card.appendChild(top);
    card.appendChild(_el('div', 'mono muted', t('hosts.agentsCount', { n: r.agent_count || 0 }) + ' · ' + t('hosts.hookProfile') + ': ' + (r.hook_profile || 'none')));
    if (r.issues && r.issues.length) {
      const iss = _el('div', '', r.issues[0]);
      iss.style.fontSize = '11px';
      iss.style.color = 'var(--warn)';
      card.appendChild(iss);
    }
    grid.appendChild(card);
  });
  wrap.appendChild(grid);

  // Interactive init-host CLI command builder
  const bTitle = _el('div', '', t('hosts.builderTitle'));
  bTitle.style.fontWeight = '600';
  bTitle.style.fontSize = '12px';
  bTitle.style.marginBottom = '8px';
  wrap.appendChild(bTitle);

  const formRow = _el('div', 'controls');
  formRow.style.flexWrap = 'wrap';
  formRow.style.gap = '8px';
  formRow.style.marginBottom = '8px';

  const selHost = document.createElement("select");
  selHost.id = 'hb-host';
  (hs.supported_hosts || ['antigravity', 'claude-code', 'codex', 'cursor']).forEach(function (h) {
    const o = document.createElement("option");
    o.value = h;
    o.textContent = h;
    o.selected = hostBuilderState.host === h;
    selHost.appendChild(o);
  });
  formRow.appendChild(selHost);

  const selHook = document.createElement("select");
  selHook.id = 'hb-hook';
  ['full', 'subagent-only'].forEach(function (hp) {
    const o = document.createElement("option");
    o.value = hp;
    o.textContent = hp;
    o.selected = hostBuilderState.hookProfile === hp;
    selHook.appendChild(o);
  });
  formRow.appendChild(selHook);

  const inpModel = document.createElement("input");
  inpModel.id = 'hb-model';
  inpModel.type = 'text';
  inpModel.placeholder = t('hosts.optModel');
  inpModel.value = hostBuilderState.model || '';
  inpModel.style.maxWidth = '180px';
  formRow.appendChild(inpModel);

  const lblPlan = document.createElement("label");
  lblPlan.style.fontSize = '12px';
  const chkPlan = document.createElement("input");
  chkPlan.id = 'hb-plan';
  chkPlan.type = 'checkbox';
  chkPlan.checked = !!hostBuilderState.includePlan;
  lblPlan.appendChild(chkPlan);
  lblPlan.appendChild(document.createTextNode(' ' + t('hosts.optPlan')));
  formRow.appendChild(lblPlan);

  const lblExec = document.createElement("label");
  lblExec.style.fontSize = '12px';
  const chkExec = document.createElement("input");
  chkExec.id = 'hb-exec';
  chkExec.type = 'checkbox';
  chkExec.checked = !!hostBuilderState.includeExec;
  lblExec.appendChild(chkExec);
  lblExec.appendChild(document.createTextNode(' ' + t('hosts.optExec')));
  formRow.appendChild(lblExec);

  if (hostBuilderState.host === 'cursor') {
    const inpRules = document.createElement("input");
    inpRules.id = 'hb-rules';
    inpRules.type = 'text';
    inpRules.placeholder = t('hosts.optProjectRules');
    inpRules.value = hostBuilderState.projectRules || '';
    inpRules.style.maxWidth = '200px';
    formRow.appendChild(inpRules);
  }
  wrap.appendChild(formRow);

  const cmd = _buildInitHostCmdLocal(hostBuilderState);
  const cbox = _el('div', 'code-box');
  const chead = _el('div', 'code-box-head');
  chead.appendChild(_el('span', 'mono', 'CLI'));
  const copyBtn = _el('button', 'btn-sm', t('plugins.copy'));
  copyBtn.type = 'button';
  copyBtn.id = 'hb-copy-btn';
  copyBtn.dataset.act = 'copy-text';
  copyBtn.dataset.copyText = cmd;
  copyBtn.dataset.origLabel = t('plugins.copy');
  chead.appendChild(copyBtn);
  cbox.appendChild(chead);
  const pre = _el('pre', 'mono', cmd);
  pre.id = 'hb-cmd-preview';
  cbox.appendChild(pre);
  wrap.appendChild(cbox);

  host.appendChild(wrap);
}

function renderStorageHygiene(force) {
  const host = document.getElementById('storageHygieneBody');
  if (!host) return;
  const st = (snap && snap.storage_stats) || {};
  const isRemote = (snap && snap.access_context) === 'remote';
  const sig = { lang: lang, st: st, isRemote: isRemote, msg: storageCleanupMsg, armed: armedRestoreName };
  if (!_changed('storage_hygiene', sig) && !force) return;
  host.textContent = '';

  const wrap = _el('div', 'policy-card');
  wrap.style.marginBottom = '14px';
  const hd = _el('div', 'card-head');
  hd.appendChild(_el('h3', '', t('storage.title')));
  const expBtn = _el('button', 'btn-sm', t('storage.exportBtn'));
  expBtn.type = 'button';
  expBtn.id = 'exportSanitizedCfgBtn';
  expBtn.dataset.act = 'export-config';
  hd.appendChild(expBtn);
  wrap.appendChild(hd);

  const desc = _el('div', 'muted', t('storage.desc'));
  desc.style.fontSize = '12px';
  desc.style.marginBottom = '10px';
  wrap.appendChild(desc);

  const sgrid = _el('div', 'storage-grid');
  const traces = st.traces || {};
  const sess = st.sessions || {};
  const pcache = st.prompt_cache || {};
  [
    [t('storage.traces'), (traces.count || 0) + ' · ' + _fmtBytes(traces.bytes)],
    [t('storage.sessions'), (sess.count || 0) + ' (' + t('storage.activeProtected', { n: sess.active_or_resumable || 0 }) + ')'],
    [t('storage.audit'), _fmtBytes(st.audit_bytes)],
    [t('storage.cache'), (pcache.leases || 0) + ' · ' + _fmtBytes(pcache.bytes)],
  ].forEach(function (pair) {
    const box = _el('div', 'storage-stat');
    box.appendChild(_el('span', 'muted', pair[0]));
    box.appendChild(_el('strong', 'mono', pair[1]));
    sgrid.appendChild(box);
  });
  wrap.appendChild(sgrid);

  const ctrl = _el('div', 'controls');
  ctrl.style.marginBottom = '10px';
  ctrl.appendChild(_el('span', 'muted', t('storage.retention')));
  const selDays = document.createElement("select");
  selDays.id = 'storageRetentionDays';
  [7, 14, 30, 0].forEach(function (d) {
    const o = document.createElement("option");
    o.value = String(d);
    o.textContent = t('storage.days', { d: d });
    selDays.appendChild(o);
  });
  ctrl.appendChild(selDays);

  const dryBtn = _el('button', 'btn-sm', t('storage.dryRunBtn'));
  dryBtn.type = 'button';
  dryBtn.dataset.act = 'storage-cleanup';
  dryBtn.dataset.dryRun = '1';
  dryBtn.dataset.remoteLockGroup = 'storage_cleanup';
  if (isRemote) { dryBtn.disabled = true; dryBtn.title = t('storage.remoteLocked'); }
  ctrl.appendChild(dryBtn);

  const pruneBtn = _el('button', 'btn-sm danger', t('storage.pruneBtn'));
  pruneBtn.type = 'button';
  pruneBtn.dataset.act = 'storage-cleanup';
  pruneBtn.dataset.dryRun = '0';
  pruneBtn.dataset.remoteLockGroup = 'storage_cleanup';
  if (isRemote) { pruneBtn.disabled = true; pruneBtn.title = t('storage.remoteLocked'); }
  ctrl.appendChild(pruneBtn);
  wrap.appendChild(ctrl);

  if (storageCleanupMsg) {
    const msgEl = _el('div', 'mono', storageCleanupMsg);
    msgEl.style.fontSize = '12px';
    msgEl.style.marginBottom = '10px';
    msgEl.style.color = 'var(--accent)';
    wrap.appendChild(msgEl);
  }

  // Verified backups list
  const bHead = _el('div', '', t('storage.backupsTitle'));
  bHead.style.fontWeight = '600';
  bHead.style.fontSize = '12px';
  bHead.style.marginBottom = '6px';
  wrap.appendChild(bHead);

  const backups = st.backups || [];
  if (!backups.length) {
    wrap.appendChild(_el('div', 'muted', t('storage.noBackups')));
  } else {
    const list = _el('div', 'opt-hist-list');
    backups.slice(0, 8).forEach(function (bk) {
      const row = _el('div', 'opt-hist-row');
      const main = _el('div', 'opt-hist-main');
      main.appendChild(_el('span', 'mono', bk.name));
      main.appendChild(_el('span', 'muted mono', (bk.mtime_iso || '') + ' · ' + _fmtBytes(bk.size_bytes)));
      row.appendChild(main);
      const rbtn = _el('button', armedRestoreName === bk.name ? 'btn-sm danger' : 'btn-sm', armedRestoreName === bk.name ? t('storage.restoreConfirm') : t('storage.restoreBtn'));
      rbtn.type = 'button';
      rbtn.dataset.act = 'restore-backup';
      rbtn.dataset.backupName = bk.name;
      rbtn.dataset.remoteLockGroup = 'config_restore_backup';
      if (isRemote) { rbtn.disabled = true; rbtn.title = t('storage.remoteLocked'); }
      row.appendChild(rbtn);
      list.appendChild(row);
    });
    wrap.appendChild(list);
  }
  host.appendChild(wrap);
}

async function runStorageCleanupUi(dryRun, btn) {
  const sel = document.getElementById('storageRetentionDays');
  const days = sel ? parseInt(sel.value || '7', 10) : 7;
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/storage/cleanup', {
      method: 'POST',
      body: JSON.stringify({ older_than_days: days, dry_run: !!dryRun }),
    });
    if (!res || !res.ok) {
      showToast((res && (res.message || res.error)) || 'Cleanup failed', 'err');
      return;
    }
    storageCleanupMsg = dryRun
      ? t('storage.cleanupDry', { traces: res.deleted_traces || 0, sessions: res.deleted_sessions || 0, bytes: _fmtBytes(res.freed_bytes || 0) })
      : t('storage.cleanupDone', { traces: res.deleted_traces || 0, sessions: res.deleted_sessions || 0, bytes: _fmtBytes(res.freed_bytes || 0), active: res.protected_active_jobs || 0 });
    showToast(storageCleanupMsg, 'ok');
    renderStorageHygiene(true);
    if (!dryRun) refresh(false);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runExportConfigUi(btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/config/export');
    if (!res || !res.ok) {
      showToast((res && res.error) || 'Export failed', 'err');
      return;
    }
    const jsonStr = JSON.stringify(res, null, 2);
    const a = document.createElement("a");
    a.href = 'data:application/json;charset=utf-8,' + encodeURIComponent(jsonStr);
    a.download = 'agent-offload-config-export.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    showToast(t('storage.exportDone', { ctx: res.access_context || 'local' }), 'ok');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runRestoreBackupUi(backupName, btn) {
  if (!backupName) return;
  if (armedRestoreName !== backupName) {
    armedRestoreName = backupName;
    if (armedRestoreTimer) clearTimeout(armedRestoreTimer);
    armedRestoreTimer = setTimeout(function () { armedRestoreName = ''; renderStorageHygiene(true); }, 6000);
    renderStorageHygiene(true);
    return;
  }
  armedRestoreName = '';
  if (armedRestoreTimer) clearTimeout(armedRestoreTimer);
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/config/restore-backup', {
      method: 'POST',
      body: JSON.stringify({ backup_name: backupName }),
    });
    if (!res || !res.ok) {
      showToast((res && (res.message || res.error)) || 'Restore failed', 'err');
      return;
    }
    showToast(t('storage.restoreDone', { name: res.restored_from || backupName, tx: res.tx_id || '-' }), 'ok');
    refresh(false);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function buildSanitizedRoiSvg() {
  const st = (snap && snap.stats) || {};
  const runs = Number(st.runs_total || 0);
  const okRuns = Number(st.runs_ok || 0);
  const okPct = runs > 0 ? Math.round((okRuns / runs) * 100) + '%' : '—';
  const shielded = fmtTok(st.total_shielded_tokens || 0);
  const savedUsd = '$' + Number(st.total_est_saved_usd || 0).toFixed(2);
  const workerUsd = '$' + Number(st.total_worker_cost_usd || 0).toFixed(4);
  const cachePct = st.kv_cache_hit_rate_pct != null ? (Math.round(Number(st.kv_cache_hit_rate_pct)) + '%') : '—';
  const winLabel = curWin === 'today' ? 'TODAY' : (curWin === '7d' ? 'LAST 7 DAYS' : 'ALL TIME');
  const bySceneObj = (st && st.by_scene) || {};
  const scenesList = Object.keys(bySceneObj).slice(0, 3).map(function (k) {
    const rec = bySceneObj[k] || {};
    return String(k) + ' (' + Number(rec.runs || 0) + ')';
  }).join('  ·  ') || 'Brain-Hands Offload';

  return (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 630" width="1200" height="630" role="img" aria-label="agent-offload ROI card">' +
    '<defs>' +
    '<linearGradient id="roiBg" x1="0" y1="0" x2="1" y2="1">' +
    '<stop offset="0%" stop-color="#06080d"/><stop offset="55%" stop-color="#0b1220"/><stop offset="100%" stop-color="#091622"/>' +
    '</linearGradient>' +
    '<linearGradient id="roiAccent" x1="0" y1="0" x2="1" y2="0">' +
    '<stop offset="0%" stop-color="#4ad8a8"/><stop offset="100%" stop-color="#56c2ff"/>' +
    '</linearGradient>' +
    '</defs>' +
    '<rect width="1200" height="630" rx="28" fill="url(#roiBg)"/>' +
    '<rect x="24" y="24" width="1152" height="582" rx="22" fill="none" stroke="#4ad8a8" stroke-opacity="0.28" stroke-width="2"/>' +
    '<text x="72" y="102" fill="#4ad8a8" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="22" font-weight="700">AGENT-OFFLOAD · BRAIN-HANDS TELEMETRY</text>' +
    '<rect x="920" y="72" width="208" height="42" rx="21" fill="#111b2c" stroke="#56c2ff" stroke-opacity="0.45"/>' +
    '<text x="1024" y="99" text-anchor="middle" fill="#56c2ff" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="16" font-weight="700">' + _xmlEsc(winLabel) + '</text>' +
    '<text x="72" y="176" fill="#f3f5fa" font-family="system-ui,-apple-system,Segoe UI,sans-serif" font-size="48" font-weight="800">Context Shielded &amp; Savings</text>' +
    '<rect x="72" y="220" width="510" height="164" rx="18" fill="#101828" stroke="#ffffff" stroke-opacity="0.1"/>' +
    '<text x="104" y="266" fill="#8f9bb0" font-family="system-ui,-apple-system,sans-serif" font-size="20">BRAIN TOKENS SHIELDED</text>' +
    '<text x="104" y="344" fill="url(#roiAccent)" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="64" font-weight="800">' + _xmlEsc(shielded) + '</text>' +
    '<rect x="618" y="220" width="510" height="164" rx="18" fill="#101828" stroke="#ffffff" stroke-opacity="0.1"/>' +
    '<text x="650" y="266" fill="#8f9bb0" font-family="system-ui,-apple-system,sans-serif" font-size="20">ESTIMATED SAVED (USD)</text>' +
    '<text x="650" y="344" fill="#4ad8a8" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="64" font-weight="800">' + _xmlEsc(savedUsd) + '</text>' +
    '<rect x="72" y="412" width="336" height="114" rx="16" fill="#0d1422" stroke="#ffffff" stroke-opacity="0.08"/>' +
    '<text x="100" y="452" fill="#8f9bb0" font-family="system-ui,-apple-system,sans-serif" font-size="16">OFFLOAD RUNS / SUCCESS</text>' +
    '<text x="100" y="500" fill="#f3f5fa" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="34" font-weight="700">' + _xmlEsc(String(runs) + ' · ' + okPct) + '</text>' +
    '<rect x="432" y="412" width="336" height="114" rx="16" fill="#0d1422" stroke="#ffffff" stroke-opacity="0.08"/>' +
    '<text x="460" y="452" fill="#8f9bb0" font-family="system-ui,-apple-system,sans-serif" font-size="16">WORKER SPEND</text>' +
    '<text x="460" y="500" fill="#56c2ff" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="34" font-weight="700">' + _xmlEsc(workerUsd) + '</text>' +
    '<rect x="792" y="412" width="336" height="114" rx="16" fill="#0d1422" stroke="#ffffff" stroke-opacity="0.08"/>' +
    '<text x="820" y="452" fill="#8f9bb0" font-family="system-ui,-apple-system,sans-serif" font-size="16">PROMPT CACHE HIT</text>' +
    '<text x="820" y="500" fill="#a78bfa" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="34" font-weight="700">' + _xmlEsc(cachePct) + '</text>' +
    '<text x="72" y="572" fill="#606d84" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="16">' + _xmlEsc('Sanitized summary · ' + scenesList + ' · zero paths/repos/secrets') + '</text>' +
    '</svg>'
  );
}

function renderRoiDrawer(box) {
  box.textContent = '';
  const desc = _el('div', 'muted', t('roi.desc'));
  desc.style.fontSize = '12px';
  box.appendChild(desc);

  const svgStr = buildSanitizedRoiSvg();
  const wrap = _el('div', 'roi-preview-wrap');
  try {
    const parsed = new DOMParser().parseFromString(svgStr, "image/svg+xml");
    if (parsed && parsed.documentElement && parsed.documentElement.tagName.toLowerCase() === 'svg') {
      wrap.appendChild(document.importNode(parsed.documentElement, true));
    }
  } catch (e) {
    wrap.appendChild(_el('div', 'empty', 'SVG preview unavailable'));
  }
  box.appendChild(wrap);

  const actions = _el('div', 'controls');
  const copyBtn = _el('button', 'btn-sm', t('roi.copySvg'));
  copyBtn.type = 'button';
  copyBtn.dataset.act = 'copy-text';
  copyBtn.dataset.copyText = svgStr;
  copyBtn.dataset.origLabel = t('roi.copySvg');
  actions.appendChild(copyBtn);

  const dlBtn = _el('button', 'btn-sm primary', t('roi.downloadSvg'));
  dlBtn.type = 'button';
  dlBtn.dataset.act = 'download-roi-svg';
  actions.appendChild(dlBtn);
  box.appendChild(actions);
}

function _getCmdPaletteItems() {
  const items = [
    { id: 'go-overview', label: t('cmd.goOverview'), tag: 'Nav' },
    { id: 'go-activity', label: t('cmd.goActivity'), tag: 'Nav' },
    { id: 'go-councils', label: t('cmd.goCouncils'), tag: 'Nav' },
    { id: 'go-models', label: t('cmd.goModels'), tag: 'Nav' },
    { id: 'go-plugins', label: t('cmd.goPlugins'), tag: 'Nav' },
    { id: 'go-system', label: t('cmd.goSystem'), tag: 'Nav' },
    { id: 'open-roi', label: t('cmd.openRoi'), tag: 'Share' },
    { id: 'smart-opt', label: t('cmd.smartOpt'), tag: 'Action' },
    { id: 'run-doctor', label: t('cmd.runDoctor'), tag: 'System' },
    { id: 'export-cfg', label: t('cmd.exportCfg'), tag: 'System' },
    { id: 'toggle-theme', label: t('cmd.toggleTheme'), tag: 'UI' },
    { id: 'toggle-lang', label: t('cmd.toggleLang'), tag: 'UI' },
    { id: 'toggle-expert', label: t('cmd.toggleExpert'), tag: 'UI' },
    { id: 'refresh', label: t('cmd.refresh'), tag: 'UI' },
  ];
  ((snap && snap.council_runs) || []).slice(0, 5).forEach(function (c) {
    items.push({
      id: 'council:' + (c.council_id || ''),
      label: 'Council: ' + (c.scene || 'review-diff') + ' · ' + (c.agreement || ''),
      tag: 'Diff',
    });
  });
  return items;
}

function renderCmdPaletteList() {
  const listEl = document.getElementById('cmdPaletteList');
  const inp = document.getElementById('cmdPaletteInput');
  if (!listEl) return;
  const q = String((inp && inp.value) || '').trim().toLowerCase();
  const filtered = _getCmdPaletteItems().filter(function (it) {
    return !q || it.label.toLowerCase().indexOf(q) !== -1 || it.tag.toLowerCase().indexOf(q) !== -1;
  });
  if (cmdPaletteActiveIdx >= filtered.length) cmdPaletteActiveIdx = Math.max(0, filtered.length - 1);
  listEl.textContent = '';
  if (!filtered.length) {
    listEl.appendChild(_el('div', 'empty', t('cmd.empty')));
    return;
  }
  filtered.forEach(function (it, idx) {
    const btn = _el('button', 'cmd-item' + (idx === cmdPaletteActiveIdx ? ' is-active' : ''));
    btn.type = 'button';
    btn.setAttribute('role', 'option');
    btn.dataset.act = 'run-cmd-item';
    btn.dataset.cmdId = it.id;
    btn.appendChild(_el('span', '', it.label));
    btn.appendChild(_el('span', 'kbd-pill', it.tag));
    listEl.appendChild(btn);
  });
}

function openCmdPalette() {
  const ov = document.getElementById('cmdPaletteOverlay');
  const inp = document.getElementById('cmdPaletteInput');
  if (!ov) return;
  cmdPaletteOpen = true;
  cmdPaletteActiveIdx = 0;
  ov.classList.remove('tab-hidden');
  if (inp) { inp.value = ''; inp.focus(); }
  renderCmdPaletteList();
}

function closeCmdPalette() {
  const ov = document.getElementById('cmdPaletteOverlay');
  if (!ov) return;
  cmdPaletteOpen = false;
  ov.classList.add('tab-hidden');
}

function executeCmdPaletteItem(id) {
  closeCmdPalette();
  if (id === 'go-overview') { setMainTab('overview'); return; }
  if (id === 'go-activity') { setMainTab('activity'); return; }
  if (id === 'go-councils') { setMainTab('activity'); setTimelineMode('councils'); return; }
  if (id === 'go-models') { setMainTab('models'); return; }
  if (id === 'go-plugins') { setMainTab('plugins'); return; }
  if (id === 'go-system') { setMainTab('system'); return; }
  if (id === 'open-roi') { drawerState = { kind: 'roi', data: {} }; showDrawer(); return; }
  if (id === 'smart-opt') { smartOptimizeAction(); return; }
  if (id === 'run-doctor') { setMainTab('system'); loadDoctorReport(true); return; }
  if (id === 'export-cfg') { runExportConfigUi(null); return; }
  if (id === 'toggle-theme') { toggleTheme(); return; }
  if (id === 'toggle-lang') { toggleLang(); return; }
  if (id === 'toggle-expert') { setMainTab('models'); setExpertMode(!expertMode); return; }
  if (id === 'refresh') { refresh(false); return; }
  if (id && id.indexOf("council:") === 0) {
    const cid = id.slice(8);
    const found = ((snap && snap.council_runs) || []).find(function (c) { return String(c.council_id || "") === cid; });
    if (found) { drawerState = { kind: 'council', data: found }; showDrawer(); }
  }
}

document.addEventListener('change', function (ev) {
  const id = ev.target && ev.target.id;
  if (id === 'fRepo' || id === 'fScene' || id === 'fBackend' || id === 'fOutcome') { onFilterChange(); return; }
  if (id === 'trace-picker') { onTracePick(ev.target.value); return; }
  if (id === 'pluginPreset') { requestPluginPreset(ev.target.value); return; }
  if (id === 'hb-host') { hostBuilderState.host = ev.target.value || 'antigravity'; renderHostStatus(true); return; }
  if (id === 'hb-hook') { hostBuilderState.hookProfile = ev.target.value || 'full'; renderHostStatus(true); return; }
  if (id === 'hb-plan') { hostBuilderState.includePlan = !!ev.target.checked; renderHostStatus(true); return; }
  if (id === 'hb-exec') { hostBuilderState.includeExec = !!ev.target.checked; renderHostStatus(true); return; }
});

document.addEventListener('input', function (ev) {
  const id = ev.target && ev.target.id;
  if (id === 'cmdPaletteInput') { cmdPaletteActiveIdx = 0; renderCmdPaletteList(); return; }
  if (id === 'hb-model') {
    hostBuilderState.model = ev.target.value || '';
    const cmd = _buildInitHostCmdLocal(hostBuilderState);
    const pv = document.getElementById('hb-cmd-preview'); if (pv) pv.textContent = cmd;
    const cb = document.getElementById('hb-copy-btn'); if (cb) cb.dataset.copyText = cmd;
    return;
  }
  if (id === 'hb-rules') {
    hostBuilderState.projectRules = ev.target.value || '';
    const cmd = _buildInitHostCmdLocal(hostBuilderState);
    const pv = document.getElementById('hb-cmd-preview'); if (pv) pv.textContent = cmd;
    const cb = document.getElementById('hb-copy-btn'); if (cb) cb.dataset.copyText = cmd;
    return;
  }
  if (id === 'filter-search') { onSearch(); return; }
  if (id === 'jobs-search') { state.jobsQ = ev.target.value || ''; pages.jobs = 1; syncUrl(); renderJobs(true); return; }
  if (id === 'plugins-search') { state.pluginsQ = ev.target.value || ''; pages.plugins = 1; syncUrl(); renderPlugins(true); return; }
  if (id === 'scorecard-search') { tableFilter.scoresQ = ev.target.value || ''; pages.scores = 1; renderModelsTab(true); return; }
  if (id === 'breakdown-search') { tableFilter.breakdownQ = ev.target.value || ''; renderBreakdown(true); return; }
  if (id === 'funnel-search') { tableFilter.funnelQ = ev.target.value || ''; renderFunnel(true); return; }
  if (id === 'scenes-search') { tableFilter.scenesQ = ev.target.value || ''; renderScenesCatalog(true); return; }
});

document.addEventListener('keydown', function (ev) {
  if ((ev.metaKey || ev.ctrlKey) && String(ev.key || '').toLowerCase() === 'k') {
    ev.preventDefault();
    if (cmdPaletteOpen) closeCmdPalette();
    else openCmdPalette();
    return;
  }
  if (cmdPaletteOpen) {
    if (ev.key === 'Escape') { ev.preventDefault(); closeCmdPalette(); return; }
    const items = Array.from(document.querySelectorAll('#cmdPaletteList .cmd-item'));
    if (ev.key === 'ArrowDown' && items.length) {
      ev.preventDefault();
      cmdPaletteActiveIdx = (cmdPaletteActiveIdx + 1) % items.length;
      renderCmdPaletteList();
      return;
    }
    if (ev.key === 'ArrowUp' && items.length) {
      ev.preventDefault();
      cmdPaletteActiveIdx = (cmdPaletteActiveIdx - 1 + items.length) % items.length;
      renderCmdPaletteList();
      return;
    }
    if (ev.key === 'Enter' && items.length) {
      ev.preventDefault();
      const active = items[cmdPaletteActiveIdx] || items[0];
      if (active) executeCmdPaletteItem(active.dataset.cmdId || '');
      return;
    }
    return;
  }
  if (openMenuId && (ev.key === 'ArrowDown' || ev.key === 'ArrowUp')) {
    const box = document.querySelector('.ao-select.open');
    if (box) {
      const opts = Array.from(box.querySelectorAll('.ao-opt'));
      if (opts.length) {
        ev.preventDefault();
        const cur = opts.indexOf(document.activeElement);
        const dir = ev.key === 'ArrowDown' ? 1 : -1;
        const nextIdx = cur < 0 ? 0 : (cur + dir + opts.length) % opts.length;
        opts[nextIdx].focus();
        return;
      }
    }
  }
  const dr = document.getElementById('detail-drawer');
  if (ev.key === 'Tab' && dr && dr.classList.contains('open')) {
    const focusables = Array.from(dr.querySelectorAll('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])')).filter(function (n) { return n.offsetParent !== null; });
    if (focusables.length) {
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); return; }
      if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); return; }
      if (!dr.contains(document.activeElement)) { ev.preventDefault(); first.focus(); return; }
    }
  }
  const el = ev.target || {};
  const tag = String(el.tagName || '').toLowerCase();
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable === true;
  if (ev.key === 'Escape') {
    if (openMenuId) { closeAllMenus(true); return; }
    hideTooltip();
    closeDrawer();
    clearArmedReset();
    clearArmedScoreReset();
    clearArmedStopUi();
    cancelPluginPreset();
    return;
  }
  if ((ev.key === 'Enter' || ev.key === ' ') && !typing && el.matches && el.matches('tr.row-click[data-act]')) {
    ev.preventDefault();
    el.click();
    return;
  }
  if (ev.key === '/' && !typing) {
    ev.preventDefault();
    if (curTab === 'plugins') {
      const targetId = curPluginsSub === 'scenes' ? 'scenes-search' : 'plugins-search';
      const ps = document.getElementById(targetId);
      if (ps) ps.focus();
      return;
    }
    if (curTab === 'models' && expertMode) {
      const sc = document.getElementById('scorecard-search');
      if (sc) { sc.focus(); return; }
    }
    if (curTab !== 'activity') setMainTab('activity');
    if (timelineMode === 'jobs') {
      const js = document.getElementById('jobs-search');
      if (js) js.focus();
    } else if (timelineMode === 'scenes') {
      const fs = document.getElementById('funnel-search');
      if (fs) fs.focus();
    } else {
      const s = document.getElementById('filter-search');
      if (s) s.focus();
    }
  }
});

lang = readLs('ao_lang') || (((navigator.language || '').toLowerCase().indexOf('zh') === 0) ? 'zh' : 'en');
if (lang !== 'zh' && lang !== 'en') lang = 'en';
applyTheme(readLs('ao_theme') || 'dark');
setSidebarRail(readLs('ao_rail') === '1', true);
setExpertMode(expertMode, true);
restoreFromUrl();
applyI18n();
refresh(false);
setInterval(function () {
  const box = document.getElementById('autoPoll');
  if (box && box.checked) refresh(true);
}, 3000);
</script>
</body>
</html>
"""

def render_dashboard_html(csrf_token: str, *, csp_nonce: str | None = None) -> str:
    """Return the self-contained single-file HTML/CSS/JS dashboard with nonce CSP."""
    nonce = csp_nonce or secrets.token_urlsafe(16)
    i18n_json = json.dumps(I18N, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = _DASHBOARD_TEMPLATE
    page = page.replace("__CSP_NONCE__", nonce)
    page = page.replace("__CSRF_JSON__", json.dumps(str(csrf_token)))
    page = page.replace("__I18N_JSON__", i18n_json)
    return page


def build_csp_header(nonce: str) -> str:
    return (
        f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )


