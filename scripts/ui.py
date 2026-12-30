#!/usr/bin/env python3
"""Zero-dependency on-demand local Web Dashboard for agent-offload (`offload.py ui`, v1.4).

Serves a single self-contained HTML/CSS/JS app over 127.0.0.1 using Python stdlib
`http.server`, backed directly by `~/.local/state/agent-offload/` JSON/JSONL files.
No build step, no resident daemon, no external network calls.
"""

from __future__ import annotations

import html
import http.cookies
import http.server
import json
import os
import pathlib
import re
import secrets
import sys
import time
import urllib.parse
import webbrowser
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audit  # noqa: E402
import backends  # noqa: E402
import budget  # noqa: E402
import jobs  # noqa: E402
import role_pool  # noqa: E402
import scenes  # noqa: E402
import update_check  # noqa: E402

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _load_ui_version() -> str:
    try:
        meta = json.loads((pathlib.Path(__file__).resolve().parent.parent / "plugin.json").read_text(encoding="utf-8"))
        ver = str(meta.get("version") or "").strip()
        if ver:
            return ver
    except Exception:
        pass
    return "1.11.0"


_UI_VERSION = _load_ui_version()
LAUNCH_ROOT = pathlib.Path(__file__).resolve().parent.parent
try:
    RUNNING_VERSION = update_check.read_disk_plugin_version(LAUNCH_ROOT) or _UI_VERSION
except Exception:
    RUNNING_VERSION = _UI_VERSION
SESSION_COOKIE_NAME = "offload_session"
_TURN_LINE_RE = re.compile(r"T(\d+)[^\d]*?([\d.]+)\s*(ms|s)", re.IGNORECASE)


def _safe_read_json(path: pathlib.Path) -> dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _read_audit_events(audit_path: pathlib.Path) -> list[dict[str, Any]]:
    if not audit_path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                if isinstance(ev, dict):
                    out.append(ev)
            except ValueError:
                continue
    except OSError:
        return []
    return out


def _list_trace_files(log_dir: pathlib.Path, limit: int = 80) -> list[dict[str, Any]]:
    if not log_dir.exists() or not log_dir.is_dir():
        return []
    files = sorted(
        (p for p in log_dir.glob("*-trace-*.md") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    out: list[dict[str, Any]] = []
    for p in files:
        try:
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            continue
    return out


def _read_trace_safe(log_dir: pathlib.Path, name: str) -> dict[str, Any] | None:
    """Safely read a trace/log file strictly inside log_dir (blocks path traversal)."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = log_dir.resolve()
    target = (base / name).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if not target.is_file():
        return None
    content = target.read_text(encoding="utf-8", errors="replace")
    # Collapse repeated tool lines for the same turn; keep max duration, sort by index.
    best_ms: dict[int, int] = {}
    for m in _TURN_LINE_RE.finditer(content):
        t_idx = int(m.group(1))
        val = float(m.group(2))
        unit = m.group(3).lower()
        ms = int(val if unit == "ms" else val * 1000)
        prev = best_ms.get(t_idx)
        if prev is None or ms > prev:
            best_ms[t_idx] = ms
    turns = [{"turn": f"T{idx}", "ms": best_ms[idx]} for idx in sorted(best_ms)]
    return {
        "name": target.name,
        "size": target.stat().st_size,
        "content": content[:60_000],
        "truncated": len(content) > 60_000,
        "turn_bars": turns[:40],
    }


def _mcp_snippets() -> dict[str, str]:
    """Single source of truth for MCP/hook config snippets (delegates to backends.generate_mcp_snippets)."""
    import job_store

    all_sn = backends.generate_mcp_snippets(job_store.PLUGIN_ROOT)
    return {
        "antigravity": all_sn["antigravity"],
        "claude_code": all_sn["claude_code"],
        "codex": all_sn["codex"],
        "claude_code_hook": all_sn["claude_code_hook"],
        "cursor": all_sn["cursor"],
        "cursor_hook": all_sn["cursor_hook"],
    }


def _cache_hit_pct(event: dict[str, Any]) -> float:
    """KV cache hit %: cache_read / (input + cache_read + cache_write), clamped to [0, 100]."""
    wt = event.get("worker_tokens")
    if not isinstance(wt, dict):
        wt = {}

    def _num(key: str) -> float:
        try:
            return float(wt.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    denom = _num("input") + _num("cache_read") + _num("cache_write")
    pct = round(_num("cache_read") / denom * 100.0, 1) if denom > 0 else 0.0
    if pct < 0.0:
        return 0.0
    if pct > 100.0:
        return 100.0
    return pct


def _collect_plugins_snapshot(
    *,
    config_dir: pathlib.Path | None = None,
    state_root: pathlib.Path | None = None,
    scores_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect local-only plugin inventory, SHA-256 health & empirical scores (zero network calls)."""
    import plugin_registry as _pr

    dump = _pr.dump_plugins(config_dir=config_dir, state_root=state_root)
    listed = {
        row["id"]: row
        for row in _pr.list_plugins(config_dir=config_dir, state_root=state_root)
    }
    score_by_prefix: dict[str, dict[str, Any]] = {}
    for row in scores_rows or []:
        tk = str(row.get("target_key") or "")
        if tk.startswith("plugin:"):
            prefix = tk.split("/", 1)[0]
            if prefix not in score_by_prefix:
                score_by_prefix[prefix] = {
                    "target_key": tk,
                    "score": row.get("score"),
                    "n_eff": row.get("n_eff"),
                    "bucket": row.get("bucket"),
                }

    plugins: list[dict[str, Any]] = []
    for item in dump.get("plugins") or []:
        pid = str(item.get("id") or "")
        meta = listed.get(pid, {})
        enc = _pr.encode_plugin_id(pid) if _pr.validate_plugin_id(pid) else ""
        origin = str(item.get("origin") or "external")
        cli_manage = f"offload.py plugin {'on' if origin == 'builtin' else 'add'} {pid}"
        cli_remove = "" if origin == "builtin" else f"offload.py plugin rm {pid}"
        plugins.append({
            "id": pid,
            "origin": origin,
            "kind": item.get("kind") or meta.get("kind") or "-",
            "subtype": meta.get("subtype") or "-",
            "version": item.get("version") or meta.get("version") or "-",
            "enabled": bool(item.get("enabled", True)),
            "health": str(item.get("health") or "ready"),
            "health_detail": item.get("health_detail"),
            "trust_tier": item.get("trust_tier") or meta.get("trust_tier") or "read",
            "billing_hint": meta.get("billing_hint") or "local-free",
            "transport_type": item.get("transport_type") or (meta.get("transport") or {}).get("type") or "declarative",
            "tree_sha256": item.get("tree_sha256"),
            "install_path": item.get("install_path"),
            "permissions": item.get("permissions") or {},
            "name": meta.get("name") or {"en": pid},
            "summary": meta.get("summary") or {"en": ""},
            "local_score": score_by_prefix.get(f"plugin:{enc}") if enc else None,
            "cli_manage_cmd": cli_manage,
            "cli_remove_cmd": cli_remove,
        })

    reg_cache = dump.get("registry_cache") or {"exists": False, "entry_count": 0}
    if not reg_cache.get("exists"):
        bundled_idx = pathlib.Path(__file__).resolve().parent.parent / "registry" / "dist" / "index.json"
        try:
            if bundled_idx.is_file():
                raw_idx = json.loads(bundled_idx.read_text(encoding="utf-8"))
                if isinstance(raw_idx, dict) and isinstance(raw_idx.get("plugins"), list):
                    reg_cache = {
                        "exists": True,
                        "source": "bundled",
                        "fetched_at": str(raw_idx.get("generated_at") or "bundled"),
                        "entry_count": len(raw_idx["plugins"]),
                    }
        except (OSError, ValueError):
            pass

    return {
        "preset": dump.get("preset", "essentials"),
        "config_dir": dump.get("config_dir"),
        "lockfile": dump.get("lockfile"),
        "precedence": dump.get("precedence") or [],
        "registry_cache": reg_cache,
        "marketplace_url": "https://agentoffload.dev/plugins/",
        "plugins": plugins,
    }


def _derive_state_root(state_dir: pathlib.Path | None) -> pathlib.Path | None:
    if state_dir is None:
        return None
    return state_dir.parent if state_dir.name == "state" else state_dir


def collect_dashboard_snapshot(
    *,
    window: str = "all",
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    limit_events: int = 200,
) -> dict[str, Any]:
    """Build complete JSON snapshot for all dashboard views (including local Plugins Center)."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    ldir = log_dir or job_store.LOG_DIR
    st_root = _derive_state_root(state_dir)
    win = window if window in ("today", "7d", "all") else "all"

    audit_path = audit.resolve_audit_path(sdir)
    raw_events, skipped_lines = audit.read_audit_events(audit_path)
    cfg = backends.load_user_config()
    stats = audit.compute_stats_from_events(
        raw_events,
        audit_path=audit_path,
        window=win,
        skipped_lines=skipped_lines,
        user_config=cfg,
    )
    cutoff = audit._window_cutoff(win, time.time())
    if cutoff is None:
        windowed_events = raw_events
    else:
        windowed_events = []
        for ev in raw_events:
            try:
                ev_ts = float(ev.get("ts") or 0)
            except (TypeError, ValueError):
                ev_ts = 0.0
            if ev_ts >= cutoff:
                windowed_events.append(ev)
    recent_events = list(reversed(windowed_events[-limit_events:]))
    for ev in recent_events:
        ev["cache_hit_pct"] = _cache_hit_pct(ev)

    b_summary = budget.get_budget_summary(
        cfg,
        cwd=cwd or os.getcwd(),
        budget_path=budget.resolve_budget_path(sdir),
    )

    try:
        all_jobs = jobs.job_status(None)
        if not isinstance(all_jobs, list):
            all_jobs = []
    except Exception:
        all_jobs = []

    breaker = _safe_read_json(sdir / "breaker.json")
    rounds = _safe_read_json(sdir / "rounds.json")

    import catalog as _catalog

    discovered = [b.to_dict() for b in backends.discover_backends()]
    worker_billing_map: dict[str, str] = {}
    for b in discovered:
        b["cold_start_note"] = backends.COLD_START_NOTES.get(b["name"], "")
        b["billing"] = _catalog.get_worker_billing(
            b["name"],
            b.get("default_worker_model") or b.get("default_fast_model"),
            cfg,
        )
        worker_billing_map[b["name"]] = b["billing"]
        b["status"] = (
            "ready"
            if b["available"] and b.get("default_worker_model")
            else ("unbound" if b["available"] else "missing")
        )

    pools = {
        "worker": role_pool.get_role_pool("worker", cfg),
        "fast": role_pool.get_role_pool("fast", cfg),
        "review_pool": role_pool.get_role_pool("review_pool", cfg),
    }

    attribution = audit.compute_attribution_from_events(raw_events, window=win)
    import routing_scores as _rs

    scores_rows = _rs.list_scores(state_dir=sdir, user_config=cfg)
    obs_by_tk = {
        str(r.get("target_key") or ""): r.get("resolved_model_observable")
        for r in scores_rows
        if r.get("resolved_model_observable") is not None
    }
    rg_rows = []
    for gid, gdef in sorted(role_pool.get_route_groups(cfg).items()):
        gtk = role_pool.candidate_target_key(gdef)
        row = dict(gdef)
        row["target_key"] = gtk
        row["billing"] = _catalog.get_worker_billing(gdef["backend"], gdef["model"], cfg, group_id=gid)
        row["resolved_model_observable"] = obs_by_tk.get(gtk)
        rg_rows.append(row)
    fb_warnings = role_pool.audit_fallback_readiness(cfg, state_dir=sdir)
    return {
        "window": win,
        "stats": stats,
        "attribution": attribution,
        "billing": {
            "brain": _catalog.get_brain_billing(cfg),
            "workers": worker_billing_map,
        },
        "budget": b_summary,
        "jobs": all_jobs,
        "events": recent_events,
        "traces": _list_trace_files(ldir),
        "backends": discovered,
        "role_pool": pools,
        "route_groups": rg_rows,
        "scores": scores_rows,
        "fallback_warnings": fb_warnings,
        "scenes": scenes.list_scenes_summary(cwd),
        "guardrails": {
            "breaker": breaker,
            "rounds": rounds,
            "state_dir": str(sdir),
            "audit_path": str(audit_path),
            "budget_path": str(budget.resolve_budget_path(sdir)),
        },
        "snippets": _mcp_snippets(),
        "plugins_center": _collect_plugins_snapshot(
            config_dir=config_dir,
            state_root=st_root,
            scores_rows=scores_rows,
        ),
        "update": update_check.check_update_status(
            running_version=RUNNING_VERSION,
            launch_root=LAUNCH_ROOT,
            state_dir=sdir,
            config=cfg,
            trigger_async="thread",
        ),
    }


def reset_guardrail_state(
    target: str,
    *,
    state_dir: pathlib.Path | None = None,
    scope: str = "today",
) -> dict[str, Any]:
    """Reset breaker.json, rounds.json, or budget.json safely."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    if target == "breaker":
        bf = sdir / "breaker.json"
        if bf.exists():
            bf.unlink()
        return {"ok": True, "target": "breaker", "cleared": True}
    if target == "rounds":
        rf = sdir / "rounds.json"
        if rf.exists():
            rf.unlink()
        return {"ok": True, "target": "rounds", "cleared": True}
    if target == "budget":
        return budget.reset_budget(scope=scope, budget_path=budget.resolve_budget_path(sdir))
    raise ValueError(f"Unknown reset target: {target!r}")


I18N: dict[str, dict[str, str]] = {
    "en": {
        "app.title": "agent-offload",
        "app.badge": f"v{_UI_VERSION} · local-only",
        "header.today": "Today",
        "header.7d": "7d",
        "header.all": "All",
        "header.auto": "Auto 3s",
        "header.refresh": "Refresh",
        "header.theme": "Toggle theme",
        "header.lang": "中文 / EN",
        "kpi.shielded": "Brain Tokens Shielded",
        "kpi.saved": "Est. USD Saved",
        "kpi.quotaProtected": "Flagship Calls Offloaded",
        "kpi.refSaved": "ref saved",
        "kpi.lowRoi": "low ROI",
        "kpi.billing": "billing",
        "kpi.cache": "Avg KV Cache Hit",
        "kpi.guardrails": "Guardrail Catches",
        "kpi.spend": "Cross-CLI Today Spend",
        "kpi.runs": "runs",
        "kpi.workerSpent": "Worker spent",
        "kpi.wasted": "Wasted",
        "kpi.unmetered": "unmetered",
        "kpi.native": "Native",
        "kpi.fallbacks": "Fallbacks",
        "kpi.clean": "clean",
        "kpi.tokens": "tok",
        "kpi.cap": "cap",
        "kpi.unlimited": "unlimited",
        "jobs.title": "2. Live Async Job Board (6-State)",
        "jobs.jobId": "Job ID",
        "jobs.status": "Status",
        "jobs.scene": "Scene",
        "jobs.pid": "PID",
        "jobs.note": "Note",
        "jobs.actions": "Actions",
        "jobs.count": "jobs",
        "jobs.empty": "No async jobs yet. Dispatch one via offload_start.",
        "jobs.brief": "Brief",
        "jobs.cancel": "Cancel",
        "jobs.partial": "partial harvested",
        "jobs.detail": "Job detail",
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
        "audit.title": "3. Audit Timeline & Trace Inspector",
        "audit.viewEvents": "Events",
        "audit.viewChains": "Task Chains",
        "audit.chainId": "Chain",
        "audit.chainStages": "Stages",
        "audit.chainSteps": "Steps",
        "audit.chainsEmpty": "No multi-step task chains yet (link phases with --session-id or --handoff-from).",
        "funnel.title": "2b. Scene Attribution Funnel",
        "funnel.scene": "Scene",
        "funnel.duration": "Duration Share",
        "funnel.tokens": "Token / Shielded Share",
        "funnel.waste": "Waste / Fail Share",
        "funnel.median": "med",
        "funnel.empty": "No scene attribution data in this window.",
        "drawer.chainDetail": "Task chain",
        "drawer.chainStages": "Stage breakdown",
        "audit.time": "Time (Local)",
        "audit.repo": "Repo",
        "audit.scene": "Scene",
        "audit.backendModel": "Backend / Model",
        "audit.outcome": "Outcome",
        "audit.durTurns": "Dur / Turns",
        "audit.cacheShielded": "Cache / Shielded",
        "audit.cost": "Cost",
        "audit.message": "Message",
        "audit.empty": "No matching audit events.",
        "audit.tracePicker": "Recent traces",
        "audit.pickTrace": "Select a trace…",
        "filters.allRepos": "All repos",
        "filters.allScenes": "All scenes",
        "filters.allBackends": "All backends",
        "filters.allOutcomes": "All outcomes",
        "filters.search": "Search",
        "filters.searchPlaceholder": "Search events…",
        "filters.reset": "Reset filters",
        "backends.title": "4a. Backends, Role Pools & Cold-Start",
        "backends.backend": "Backend",
        "backends.status": "Status",
        "backends.boundWorker": "Bound Worker",
        "backends.notes": "Cold-Start & Guard Notes",
        "backends.workerPool": "worker_pool",
        "backends.reviewPool": "review_pool",
        "guard.title": "4b. Guardrails, Budget & MCP Snippets",
        "guard.resetBreaker": "Reset Breaker",
        "guard.resetRounds": "Reset Rounds",
        "guard.resetBudget": "Reset Today Budget",
        "guard.stateDir": "state_dir",
        "guard.snippets": "MCP snippets",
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
        "drawer.timestamp": "Timestamp",
        "drawer.repo": "Repo",
        "drawer.scene": "Scene",
        "drawer.backend": "Backend",
        "drawer.model": "Model",
        "drawer.duration": "Duration",
        "drawer.turns": "Turns",
        "drawer.shielded": "Shielded tokens",
        "drawer.cost": "Cost",
        "drawer.wasted": "Wasted (USD)",
        "drawer.telemetry": "Telemetry",
        "drawer.metered": "metered",
        "drawer.unmetered": "unmetered",
        "drawer.cacheHit": "Cache hit",
        "drawer.status": "Status",
        "drawer.guardrail": "Guardrail message",
        "drawer.rawJson": "Raw JSON",
        "drawer.brief": "Brief",
        "drawer.turnDurations": "Turn durations",
        "drawer.loadTrace": "Load trace",
        "drawer.noTrace": "No trace attached to this job.",
        "drawer.traceCard": "Trace card",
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
        "status.stall_detected": "stall escalated",
        "status.stall_escalated": "stall escalated",
        "status.guardrail": "guardrail",
        "status.disabled": "disabled",
        "status.needs_login": "needs login",
        "status.runtime_missing": "runtime missing",
        "status.hash_mismatch": "hash mismatch",
        "status.quarantined": "quarantined",
        "status.quota_cooldown": "quota cooldown",
        "status.deprecated": "deprecated",
        "status.yanked": "yanked",
        "nav.overview": "Overview",
        "nav.plugins": "Plugins",
        "plugins.title": "Plugins Center (Local-Only)",
        "plugins.preset": "Built-in Preset",
        "plugins.browse": "Browse Marketplace ↗",
        "plugins.cliGuide": "Install via CLI",
        "plugins.colName": "Plugin & Kind",
        "plugins.colToggle": "Status",
        "plugins.colHealth": "Health",
        "plugins.colActions": "Inspect",
        "plugins.builtinGroup": "Built-in Plugins",
        "plugins.externalGroup": "Installed External Plugins",
        "plugins.noExternal": "No external plugins installed yet. Browse agentoffload.dev/plugins/ and install via CLI.",
        "plugins.cacheMissing": "No local catalog cache. Run `offload.py plugin refresh` or browse agentoffload.dev/plugins/.",
        "plugins.cacheOffline": "Offline cache",
        "plugins.cacheBundled": "Bundled catalog (read-only · run `offload.py plugin refresh` to sync latest)",
        "plugins.inspect": "Audit",
        "plugins.enable": "On",
        "plugins.disable": "Off",
        "plugins.drawerTitle": "Plugin Security & Diagnostic Audit",
        "plugins.drawerPermissions": "Approved Permissions",
        "plugins.drawerTelemetry": "Local Empirical Score",
        "plugins.drawerNoScore": "No local runs recorded yet (`offload.py scores list`).",
        "plugins.drawerCliTitle": "CLI-Gated Install & Removal (Zero HTTP RCE)",
        "plugins.drawerCliNote": "Remote downloads, updates, and credential purges are strictly CLI/TTY-gated. Copy a command below to run in your terminal:",
        "plugins.copy": "Copy",
        "plugins.copied": "Copied ✓",
        "plugins.toggleBlocked": "Toggle refused",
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
    },
    "zh": {
        "app.title": "agent-offload",
        "app.badge": f"v{_UI_VERSION} · 仅本机",
        "header.today": "今天",
        "header.7d": "7 天",
        "header.all": "全部",
        "header.auto": "自动 3 秒",
        "header.refresh": "刷新",
        "header.theme": "切换主题",
        "header.lang": "中文 / EN",
        "kpi.shielded": "节省的 Brain Token",
        "kpi.saved": "预估节省 (USD)",
        "kpi.quotaProtected": "替旗舰分担调用",
        "kpi.refSaved": "参考节省",
        "kpi.lowRoi": "低性价比",
        "kpi.billing": "计费",
        "kpi.cache": "平均 KV 缓存命中",
        "kpi.guardrails": "护栏拦截",
        "kpi.spend": "今日跨 CLI 花费",
        "kpi.runs": "次运行",
        "kpi.workerSpent": "Worker 花费",
        "kpi.wasted": "失败损耗",
        "kpi.unmetered": "无遥测",
        "kpi.native": "原生子代理",
        "kpi.fallbacks": "回退次数",
        "kpi.clean": "无",
        "kpi.tokens": "token",
        "kpi.cap": "上限",
        "kpi.unlimited": "不限",
        "jobs.title": "2. 实时异步任务面板（6 状态）",
        "jobs.jobId": "任务 ID",
        "jobs.status": "状态",
        "jobs.scene": "场景",
        "jobs.pid": "进程号",
        "jobs.note": "备注",
        "jobs.actions": "操作",
        "jobs.count": "个任务",
        "jobs.empty": "暂无异步任务。可通过 offload_start 派发。",
        "jobs.brief": "简报",
        "jobs.cancel": "取消",
        "jobs.partial": "已收集部分结果",
        "jobs.detail": "任务详情",
        "jobs.pause.title": "已暂停 — 等待处理",
        "jobs.pause.clarification": "补充澄清",
        "jobs.pause.authLogin": "登录认证",
        "jobs.pause.captcha": "人机验证",
        "jobs.pause.approval": "人工审批",
        "jobs.pause.choicesHint": "点击选项预填恢复命令：",
        "jobs.pause.brainHint": "Brain 也可通过 offload(resume_from_job=\"...\") 自动恢复澄清类暂停。",
        "jobs.pause.ttyHint": "必须在交互式 TTY 中由人工确认 — MCP 自动审批已硬拦截。",
        "jobs.pause.externalUrlWarn": "外部 HTTPS 链接（手动打开前请核对域名）：",
        "jobs.pause.blockedUrlWarn": "已拦截不安全或本机 action_url（仅展示外部 https:// 链接）。",
        "jobs.pause.expiresIn": "剩余有效期",
        "jobs.pause.expired": "已过期 — 请重新发起任务",
        "jobs.pause.resumedBy": "已恢复至子任务",
        "jobs.pause.copyCmd": "复制 CLI 命令",
        "jobs.pause.copyUrl": "复制链接",
        "audit.title": "3. 审计时间线与 Trace 检查器",
        "audit.viewEvents": "单次事件",
        "audit.viewChains": "任务链",
        "audit.chainId": "链路 ID",
        "audit.chainStages": "阶段流转",
        "audit.chainSteps": "步数",
        "audit.chainsEmpty": "暂无多阶段任务链（通过 --session-id 或 --handoff-from 可串联阶段）。",
        "funnel.title": "2b. 场景耗时与 Token 归因漏斗",
        "funnel.scene": "场景",
        "funnel.duration": "耗时占比",
        "funnel.tokens": "Token / 屏蔽占比",
        "funnel.waste": "失败/损耗占比",
        "funnel.median": "中位",
        "funnel.empty": "当前窗口暂无场景归因数据。",
        "drawer.chainDetail": "任务链详情",
        "drawer.chainStages": "分阶段明细",
        "audit.time": "时间（本地）",
        "audit.repo": "仓库",
        "audit.scene": "场景",
        "audit.backendModel": "后端 / 模型",
        "audit.outcome": "结果",
        "audit.durTurns": "耗时 / 轮次",
        "audit.cacheShielded": "缓存 / 节省",
        "audit.cost": "成本",
        "audit.message": "消息",
        "audit.empty": "没有匹配的审计事件。",
        "audit.tracePicker": "最近 Trace",
        "audit.pickTrace": "选择 Trace…",
        "filters.allRepos": "全部仓库",
        "filters.allScenes": "全部场景",
        "filters.allBackends": "全部后端",
        "filters.allOutcomes": "全部结果",
        "filters.search": "搜索",
        "filters.searchPlaceholder": "搜索事件…",
        "filters.reset": "重置筛选",
        "backends.title": "4a. 后端、角色池与冷启动",
        "backends.backend": "后端",
        "backends.status": "状态",
        "backends.boundWorker": "绑定 Worker",
        "backends.notes": "冷启动与护栏说明",
        "backends.workerPool": "worker_pool",
        "backends.reviewPool": "review_pool",
        "guard.title": "4b. 护栏、预算与 MCP 片段",
        "guard.resetBreaker": "重置熔断器",
        "guard.resetRounds": "重置轮次",
        "guard.resetBudget": "重置今日预算",
        "guard.stateDir": "状态目录",
        "guard.snippets": "MCP 片段",
        "guard.antigravity": "Antigravity MCP",
        "guard.claudeCode": "Claude Code MCP",
        "guard.codex": "Codex MCP",
        "guard.claudeHook": "Claude Code Hook",
        "guard.cursor": "Cursor MCP",
        "guard.cursorHook": "Cursor Hook",
        "drawer.title": "详情",
        "drawer.close": "关闭 (Esc)",
        "drawer.eventDetail": "审计事件",
        "drawer.jobDetail": "任务详情",
        "drawer.timestamp": "时间戳",
        "drawer.repo": "仓库",
        "drawer.scene": "场景",
        "drawer.backend": "后端",
        "drawer.model": "模型",
        "drawer.duration": "耗时",
        "drawer.turns": "轮次",
        "drawer.shielded": "节省 Token",
        "drawer.cost": "成本",
        "drawer.wasted": "失败损耗 (USD)",
        "drawer.telemetry": "遥测状态",
        "drawer.metered": "已计量",
        "drawer.unmetered": "无遥测",
        "drawer.cacheHit": "缓存命中",
        "drawer.status": "状态",
        "drawer.guardrail": "护栏消息",
        "drawer.rawJson": "原始 JSON",
        "drawer.brief": "简报",
        "drawer.turnDurations": "各轮耗时",
        "drawer.loadTrace": "加载 Trace",
        "drawer.noTrace": "该任务没有关联 Trace。",
        "drawer.traceCard": "Trace 卡片",
        "drawer.empty": "尚未选择任何内容。",
        "hint.slash": "按 / 搜索",
        "hint.esc": "按 Esc 关闭",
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
        "status.stall_detected": "空转升级",
        "status.stall_escalated": "空转升级",
        "status.guardrail": "护栏",
        "status.disabled": "已停用",
        "status.needs_login": "待登录",
        "status.runtime_missing": "缺少运行时",
        "status.hash_mismatch": "哈希不匹配",
        "status.quarantined": "已隔离熔断",
        "status.quota_cooldown": "额度冷却中",
        "status.deprecated": "已弃用",
        "status.yanked": "安全撤回",
        "nav.overview": "总览",
        "nav.plugins": "插件中心",
        "plugins.title": "本地插件管理中心（仅本机）",
        "plugins.preset": "内置预设",
        "plugins.browse": "浏览插件市场 ↗",
        "plugins.cliGuide": "CLI 安装引导",
        "plugins.colName": "插件与类型",
        "plugins.colToggle": "启停开关",
        "plugins.colHealth": "健康状态",
        "plugins.colActions": "审计",
        "plugins.builtinGroup": "内置官方插件",
        "plugins.externalGroup": "已装外部插件",
        "plugins.noExternal": "暂未安装外部插件。可浏览 agentoffload.dev/plugins/ 并通过 CLI 安装。",
        "plugins.cacheMissing": "尚无本地目录缓存。请运行 `offload.py plugin refresh` 或浏览 agentoffload.dev/plugins/。",
        "plugins.cacheOffline": "离线目录缓存",
        "plugins.cacheBundled": "随仓内置只读目录（可运行 `offload.py plugin refresh` 同步最新远端目录）",
        "plugins.inspect": "审计详情",
        "plugins.enable": "已启用",
        "plugins.disable": "已停用",
        "plugins.drawerTitle": "插件安全与诊断审计",
        "plugins.drawerPermissions": "已批准权限清单",
        "plugins.drawerTelemetry": "本机实测评分",
        "plugins.drawerNoScore": "暂无本机实测记录（可查 `offload.py scores list`）。",
        "plugins.drawerCliTitle": "CLI 终端确认安装与卸载（零浏览器 RCE）",
        "plugins.drawerCliNote": "远程下载、权限升级与凭证清除仅允许在终端 CLI 执行。可一键复制命令后在终端运行：",
        "plugins.copy": "复制",
        "plugins.copied": "已复制 ✓",
        "plugins.toggleBlocked": "切换被拦截",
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
    },
}


_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>agent-offload · Local Audit Dashboard</title>
<style>
  :root, [data-theme="dark"] {
    --bg: #131314; --panel: #1a1a1c; --panel2: #222225; --border: rgba(234, 232, 225, 0.12);
    --text: #eae8e1; --muted: #9a9890; --accent: #c8102e; --accent-fg: #ff6b7a; --accent-soft: rgba(200, 16, 46, 0.16);
    --ok: #4ade80; --warn: #f5b942; --err: #f87171;
    --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
    --shadow: 0 22px 54px rgba(0, 0, 0, .62);
    --hover: rgba(234, 232, 225, .04);
    --grid-line: rgba(234, 232, 225, .028);
  }
  [data-theme="light"] {
    --bg: #f6f5f0; --panel: #ffffff; --panel2: #eeede6; --border: rgba(22, 22, 24, 0.12);
    --text: #161618; --muted: #5f5e58; --accent: #b30e29; --accent-fg: #b30e29; --accent-soft: rgba(179, 14, 41, 0.10);
    --ok: #15803d; --warn: #b45309; --err: #c8102e;
    --shadow: 0 18px 48px rgba(15, 15, 18, .12);
    --hover: rgba(22, 22, 24, .035);
    --grid-line: rgba(22, 22, 24, .032);
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; overflow-x: clip; max-width: 100%; }
  body { margin: 0; font-family: Inter, "Noto Sans SC", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background-color: var(--bg); background-image: linear-gradient(to right, var(--grid-line) 1px, transparent 1px), linear-gradient(to bottom, var(--grid-line) 1px, transparent 1px); background-size: 48px 48px; color: var(--text); font-size: 13px; line-height: 1.5; -webkit-font-smoothing: antialiased; }
  header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; padding: 12px 20px; border-bottom: 1px solid var(--border); background: var(--panel); position: sticky; top: 0; z-index: 20; }
  .brand { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-weight: 600; font-size: 14px; letter-spacing: -.01em; }
  .brand-title { display: inline-flex; align-items: center; gap: 8px; }
  .ao-mark { display: inline-flex; align-items: center; justify-content: center; gap: 2px; min-width: 26px; height: 24px; padding: 0 6px; border-radius: 6px; background: var(--panel2); border: 1px solid var(--border); font-family: var(--mono); font-size: 11px; font-weight: 700; letter-spacing: -.02em; color: var(--text); }
  .ao-dot { display: inline-block; width: 5px; height: 5px; border-radius: 50%; background: var(--accent); }
  .badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; }
  .upd-policy { background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 8px; }
  .upd-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  .upd-seg { display: inline-flex; gap: 4px; }
  .upd-msg { font-size: 11px; color: var(--muted); }
  .controls { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  button, select, input[type="search"] { background: var(--panel2); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; font-size: 12px; font-family: inherit; cursor: pointer; transition: border-color .15s ease, background .15s ease; }
  button:hover, select:hover, input[type="search"]:focus { border-color: var(--accent); outline: none; }
  button.active { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
  button.danger { color: var(--err); border-color: var(--border); }
  button.danger:hover { border-color: var(--err); }
  .auto { display: flex; align-items: center; gap: 5px; font-size: 12px; color: var(--muted); }
  .auto input { cursor: pointer; accent-color: var(--accent); }
  main { max-width: 1320px; margin: 0 auto; padding: 18px 20px 56px; display: flex; flex-direction: column; gap: 16px; }
  .strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(196px, 1fr)); gap: 10px; }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 13px 14px; }
  .kpi .lbl { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .05em; }
  .kpi .val { font-size: 21px; font-weight: 650; margin-top: 5px; font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -.02em; }
  .kpi .sub { color: var(--muted); font-size: 11px; margin-top: 4px; font-variant-numeric: tabular-nums; }
  .ok { color: var(--ok); } .warn { color: var(--warn); } .err { color: var(--err); } .acc { color: var(--accent-fg); }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 15px; }
  .card-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
  .card h2 { margin: 0; font-size: 13px; font-weight: 600; letter-spacing: -.01em; }
  .card h3 { margin: 14px 0 6px; font-size: 11px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(400px, 100%), 1fr)); gap: 14px; }
  .filters { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-weight: 500; font-size: 10.5px; text-transform: uppercase; letter-spacing: .05em; }
  tbody tr:hover { background: var(--hover); }
  tr.row-click { cursor: pointer; }
  td.num, .mono, .num { font-family: var(--mono); font-variant-numeric: tabular-nums; }
  .msg-cell { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .pill { display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 10.5px; font-family: var(--mono); border: 1px solid var(--border); color: var(--muted); }
  .st-working { color: var(--accent-fg); border-color: var(--accent); }
  .st-completed, .st-ok, .st-ready { color: var(--ok); border-color: var(--ok); }
  .st-needs_input, .st-escalated, .st-partial_timeout, .st-unbound, .st-unmetered, .st-needs_login, .st-deprecated, .st-quota_cooldown { color: var(--warn); border-color: var(--warn); }
  .st-failed, .st-blocked, .st-interrupted, .st-stopped, .st-timeout, .st-missing, .st-guardrail, .st-stall_detected, .st-stall_escalated, .st-hash_mismatch, .st-yanked, .st-quarantined, .st-runtime_missing { color: var(--err); border-color: var(--err); }
  .st-disabled { color: var(--muted); border-color: var(--border); }
  .tab-hidden { display: none !important; }
  .plugin-banner { padding: 8px 12px; border-radius: 6px; border: 1px solid var(--border); background: var(--panel2); color: var(--muted); font-size: 12px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
  .plugin-err { color: var(--err); font-size: 12px; margin-bottom: 8px; }
  .ext-link { color: var(--accent-fg); text-decoration: none; font-size: 12px; padding: 5px 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--panel2); }
  .ext-link:hover { border-color: var(--accent); }
  .funnel-svg { display: block; width: 100%; max-width: 180px; height: 10px; }
  .funnel-meta { font-size: 11px; color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; margin-top: 2px; }
  .chain-arrow { color: var(--muted); margin: 0 3px; }
  .bar-wrap { background: var(--panel2); border-radius: 6px; height: 6px; overflow: hidden; margin-top: 6px; }
  .bar-fill { height: 100%; background: var(--accent); transition: width .25s ease; }
  .bar-fill.warn { background: var(--warn); }
  .bar-fill.err { background: var(--err); }
  pre { background: var(--panel2); border: 1px solid var(--border); border-radius: 6px; padding: 10px; overflow: auto; max-height: 360px; font-family: var(--mono); font-size: 11.5px; white-space: pre-wrap; margin: 8px 0 0; font-variant-numeric: tabular-nums; }
  .turn-bars { display: flex; gap: 3px; align-items: flex-end; height: 48px; margin: 10px 0; }
  .tbar { background: var(--accent); min-width: 12px; border-radius: 2px 2px 0 0; }
  .muted { color: var(--muted); }
  .empty { color: var(--muted); padding: 16px 0; text-align: center; }
  .hints { display: flex; gap: 16px; color: var(--muted); font-size: 11px; }
  .drawer-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.42); opacity: 0; pointer-events: none; transition: opacity .18s ease; z-index: 40; }
  .drawer-backdrop.open { opacity: 1; pointer-events: auto; }
  .drawer { position: fixed; top: 0; right: 0; height: 100vh; width: min(600px, 94vw); background: var(--panel); border-left: 1px solid var(--border); box-shadow: var(--shadow); transform: translateX(102%); visibility: hidden; pointer-events: none; transition: transform .22s cubic-bezier(.2,.8,.2,1), visibility 0s linear .22s; z-index: 50; display: flex; flex-direction: column; }
  .drawer.open { transform: translateX(0); visibility: visible; pointer-events: auto; transition: transform .22s cubic-bezier(.2,.8,.2,1), visibility 0s linear 0s; }
  .drawer-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 14px 18px; border-bottom: 1px solid var(--border); }
  .drawer-head h2 { margin: 0; font-size: 14px; font-weight: 600; }
  .drawer-body { padding: 14px 18px 40px; overflow: auto; }
  .drawer-sub { font-size: 11px; text-transform: uppercase; letter-spacing: .05em; margin-bottom: 8px; }
  .kv-list { display: flex; flex-direction: column; }
  .kv { display: grid; grid-template-columns: 150px 1fr; gap: 10px; padding: 5px 0; border-bottom: 1px solid var(--border); }
  .kv .k { color: var(--muted); font-size: 11px; }
  .kv .v { font-family: var(--mono); font-variant-numeric: tabular-nums; word-break: break-word; }
  .guard-block { border: 1px solid var(--err); border-radius: 6px; padding: 10px 12px; margin: 4px 0 14px; }
  .guard-title { font-size: 11px; text-transform: uppercase; letter-spacing: .05em; color: var(--err); margin-bottom: 4px; }
  .guard-msg { font-family: var(--mono); font-size: 12px; white-space: pre-wrap; }
  .pause-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; }
  .pause-card { border: 1px solid var(--warn); background: rgba(245, 158, 11, 0.08); border-radius: 8px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
  .pause-card.expired { border-color: var(--err); background: rgba(239, 68, 68, 0.08); opacity: .88; }
  .pause-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  .pause-kind { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--warn); color: var(--warn); }
  .pause-expiry { font-family: var(--mono); font-size: 11px; color: var(--warn); }
  .pause-expiry.expired { color: var(--err); font-weight: 600; }
  .pause-prompt { font-size: 13px; line-height: 1.45; white-space: pre-wrap; word-break: break-word; }
  .pause-choices { display: flex; flex-wrap: wrap; gap: 6px; }
  .choice-chip { font-size: 12px; padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel2); cursor: pointer; }
  .choice-chip.active { border-color: var(--accent); color: var(--accent-fg); }
  .pause-cmd-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .pause-cmd { font-family: var(--mono); font-size: 11.5px; background: var(--panel2); border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; word-break: break-all; flex: 1 1 260px; }
  .pause-warn { font-size: 11.5px; color: var(--warn); }
  .pause-note { font-size: 11.5px; color: var(--muted); }
</style>
</head>
<body>
<div id="drawer-backdrop" class="drawer-backdrop" data-act="close-drawer"></div>
<aside id="detail-drawer" class="drawer" aria-hidden="true">
  <div class="drawer-head">
    <h2 id="drawer-title" data-i18n="drawer.title">Details</h2>
    <button id="drawer-close" data-i18n-title="drawer.close" data-act="close-drawer">✕</button>
  </div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>
<header>
  <div class="brand">
    <span class="brand-title"><span class="ao-mark" aria-hidden="true">ao<i class="ao-dot"></i></span><span data-i18n="app.title">agent-offload</span></span>
    <span class="badge" data-i18n="app.badge">local-only</span>
    <span class="badge" id="updateBadge" style="display:none;border-color:var(--warn);color:var(--warn);"></span>
    <div class="controls" style="margin-left:8px;">
      <button id="tab-btn-overview" class="active" data-act="set-tab" data-tab="overview" data-i18n="nav.overview">Overview</button>
      <button id="tab-btn-plugins" data-act="set-tab" data-tab="plugins" data-i18n="nav.plugins">Plugins</button>
    </div>
  </div>
  <div class="controls">
    <button data-win="today" data-act="set-win" data-i18n="header.today">Today</button>
    <button data-win="7d" data-act="set-win" data-i18n="header.7d">7d</button>
    <button data-win="all" class="active" data-act="set-win" data-i18n="header.all">All</button>
    <label class="auto"><input type="checkbox" id="autoPoll" checked /><span data-i18n="header.auto">Auto 3s</span></label>
    <button data-act="refresh" data-i18n="header.refresh">Refresh</button>
    <button id="theme-toggle" data-act="toggle-theme" data-i18n-title="header.theme">☾</button>
    <button id="lang-toggle" data-act="toggle-lang" data-i18n-title="header.lang">中文 / EN</button>
  </div>
</header>
<main>
  <div id="tab-overview" style="display:flex;flex-direction:column;gap:16px;">
  <section class="strip" id="kpiStrip"></section>

  <section class="card">
    <div class="card-head">
      <h2 data-i18n="jobs.title">2. Live Async Job Board (6-State)</h2>
      <span class="muted mono num" id="jobCount"></span>
    </div>
    <div id="jobsPauseList" class="pause-list"></div>
    <div id="jobsBody"></div>
  </section>

  <section class="card" id="funnelCard">
    <div class="card-head">
      <h2 data-i18n="funnel.title">2b. Scene Attribution Funnel</h2>
      <span class="muted mono num" id="funnelCount"></span>
    </div>
    <div id="funnelBody"></div>
  </section>

  <section class="card">
    <div class="card-head">
      <h2 data-i18n="audit.title">3. Audit Timeline &amp; Trace Inspector</h2>
      <div class="filters">
        <button id="view-events" class="active" data-act="set-timeline" data-mode="events" data-i18n="audit.viewEvents">Events</button>
        <button id="view-chains" data-act="set-timeline" data-mode="chains" data-i18n="audit.viewChains">Task Chains</button>
        <input id="filter-search" type="search" data-i18n-placeholder="filters.searchPlaceholder" placeholder="Search events…" />
        <select id="fRepo"><option value="" data-i18n="filters.allRepos">All repos</option></select>
        <select id="fScene"><option value="" data-i18n="filters.allScenes">All scenes</option></select>
        <select id="fBackend"><option value="" data-i18n="filters.allBackends">All backends</option></select>
        <select id="fOutcome"><option value="" data-i18n="filters.allOutcomes">All outcomes</option></select>
        <button data-act="reset-filters" data-i18n="filters.reset">Reset filters</button>
        <select id="trace-picker" data-i18n-title="audit.tracePicker"></select>
      </div>
    </div>
    <div id="eventsBody"></div>
  </section>

  <section class="grid-2">
    <div class="card">
      <div class="card-head">
        <h2 data-i18n="backends.title">4a. Backends, Role Pools &amp; Cold-Start</h2>
      </div>
      <div id="backendsBody"></div>
    </div>
    <div class="card">
      <div class="card-head">
        <h2 data-i18n="guard.title">4b. Guardrails, Budget &amp; MCP Snippets</h2>
        <div class="controls">
          <button class="danger" data-act="reset-guardrail" data-target="breaker" data-i18n="guard.resetBreaker">Reset Breaker</button>
          <button class="danger" data-act="reset-guardrail" data-target="rounds" data-i18n="guard.resetRounds">Reset Rounds</button>
          <button class="danger" data-act="reset-guardrail" data-target="budget" data-i18n="guard.resetBudget">Reset Today Budget</button>
        </div>
      </div>
      <div id="updatePolicyBody"></div>
      <div id="guardrailsBody"></div>
      <div id="snippetsBody" style="margin-top:12px;"></div>
    </div>
  </section>
  </div>

  <section id="tab-plugins" class="card tab-hidden">
    <div class="card-head">
      <h2 data-i18n="plugins.title">Plugins Center (Local-Only)</h2>
      <div class="controls">
        <label class="auto"><span data-i18n="plugins.preset">Built-in Preset</span>
          <select id="pluginPreset">
            <option value="essentials">essentials</option>
            <option value="minimal">minimal</option>
            <option value="all">all</option>
          </select>
        </label>
        <button data-act="open-cli-guide" data-i18n="plugins.cliGuide">Install via CLI</button>
        <a class="ext-link" href="https://agentoffload.dev/plugins/" target="_blank" rel="noopener noreferrer" data-i18n="plugins.browse">Browse Marketplace ↗</a>
      </div>
    </div>
    <div id="pluginsBanner" class="plugin-banner"></div>
    <div id="pluginsError" class="plugin-err" style="display:none;"></div>
    <div id="pluginsBody"></div>
  </section>

  <footer class="hints">
    <span data-i18n="hint.slash">Press / to search</span>
    <span data-i18n="hint.esc">Press Esc to close</span>
  </footer>
</main>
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
const state = { repo: '', scene: '', backend: '', outcome: '', q: '' };
let curWin = 'all';
let snap = null;
let filteredEvents = [];
let filteredChains = [];
let timelineMode = 'events';
let drawerState = null;
let lang = 'en';
let theme = 'dark';

function readLs(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
function t(key) {
  const d = I18N[lang] || I18N.en || {};
  if (d[key] != null) return d[key];
  const en = I18N.en || {};
  return en[key] != null ? en[key] : key;
}
function statusLabel(s) {
  const d = I18N[lang] || I18N.en || {};
  const k = 'status.' + String(s || '');
  return d[k] != null ? d[k] : String(s || '-');
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
  });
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

function applyTheme(th) {
  theme = th === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  lsSet('ao_theme', theme);
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.textContent = theme === 'dark' ? '☾' : '☀';
}
function toggleTheme() { applyTheme(theme === 'dark' ? 'light' : 'dark'); }
function applyI18n() {
  document.documentElement.setAttribute('lang', lang === 'zh' ? 'zh-CN' : 'en');
  document.querySelectorAll('[data-i18n]').forEach(function (el) { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) { el.placeholder = t(el.dataset.i18nPlaceholder); });
  document.querySelectorAll('[data-i18n-title]').forEach(function (el) { el.title = t(el.dataset.i18nTitle); });
  const lb = document.getElementById('lang-toggle');
  if (lb) lb.title = t('header.lang');
  if (snap) { renderKPIs(); renderJobs(); renderFunnel(); populateFilters(); renderEvents(); renderBackends(); renderUpdatePolicy(); renderGuardrails(); renderPlugins(); }
  if (drawerState) renderDrawer();
}
function toggleLang() { lang = lang === 'zh' ? 'en' : 'zh'; lsSet('ao_lang', lang); applyI18n(); }

let curTab = 'overview';
function setMainTab(tab) {
  curTab = tab === 'plugins' ? 'plugins' : 'overview';
  const ov = document.getElementById('tab-overview');
  const pl = document.getElementById('tab-plugins');
  if (ov) ov.classList.toggle('tab-hidden', curTab !== 'overview');
  if (pl) pl.classList.toggle('tab-hidden', curTab !== 'plugins');
  const bo = document.getElementById('tab-btn-overview');
  const bp = document.getElementById('tab-btn-plugins');
  if (bo) bo.classList.toggle('active', curTab === 'overview');
  if (bp) bp.classList.toggle('active', curTab === 'plugins');
  syncUrl();
}

async function api(path, opts) {
  opts = opts || {};
  const headers = Object.assign({ 'X-Offload-Token': CSRF_TOKEN }, opts.headers || {});
  const res = await fetch(path, Object.assign({}, opts, { headers: headers }));
  return res.json();
}
async function refresh() {
  try {
    snap = await api('/api/overview?window=' + encodeURIComponent(curWin));
    renderUpdateBadge();
    renderKPIs();
    renderJobs();
    renderFunnel();
    populateFilters();
    renderEvents();
    renderBackends();
    renderUpdatePolicy();
    renderGuardrails();
    renderPlugins();
    syncUrl();
  } catch (err) { console.error(err); }
}
function setWin(w) {
  curWin = w;
  document.querySelectorAll('button[data-win]').forEach(function (b) { b.classList.toggle('active', b.dataset.win === w); });
  syncUrl();
  refresh();
}

function renderUpdateBadge() {
  const el = document.getElementById('updateBadge');
  if (!el) return;
  const upd = (snap && snap.update) || {};
  if ((upd.status === 'update_available' || upd.status === 'restart_required' || upd.status === 'just_upgraded') && upd.receipt_segment) {
    el.textContent = upd.receipt_segment;
    el.title = upd.action_hint || '';
    el.style.display = 'inline-block';
  } else {
    el.style.display = 'none';
  }
}

function renderKPIs() {
  const st = (snap && snap.stats) || {};
  const bud = (snap && snap.budget) || {};
  const daily = bud.daily || {};
  const limits = bud.limits || {};
  const gMap = st.guardrail_catches || {};
  const gCount = Object.values(gMap).reduce(function (a, b) { return a + Number(b || 0); }, 0);
  const dailyCap = limits.daily_usd;
  const pct = dailyCap ? clampPct((Number(daily.usd || 0) / Number(dailyCap)) * 100) : 0;
  const barCls = pct >= 100 ? 'err' : (pct >= 80 ? 'warn' : '');
  const gSub = Object.entries(gMap).map(function (kv) { return kv[0] + ':' + kv[1]; }).join(', ') || t('kpi.clean');
  const capTxt = dailyCap ? ('$' + dailyCap) : t('kpi.unlimited');
  const wastedUsd = Number(st.total_wasted_usd || 0);
  const wastedSub = wastedUsd > 0 ? (' · <span class="warn">' + esc(t('kpi.wasted')) + ': ' + fmtUsd(wastedUsd) + '</span>') : '';
  const unmDaily = Number(daily.unmetered_runs || 0);
  const unmSub = unmDaily > 0 ? (' · <span class="pill st-unmetered">' + unmDaily + ' ' + esc(t('kpi.unmetered')) + '</span>') : '';
  const nativeRuns = Number(st.native_runs || 0);
  const nativeSub = nativeRuns > 0 ? (' · <span class="pill st-working">' + nativeRuns + ' ' + esc(t('kpi.native')) + '</span>') : '';
  const lowRoiRuns = Number(st.low_roi_runs || 0);
  const lowRoiSub = lowRoiRuns > 0 ? (' · <span class="pill st-partial_timeout">' + lowRoiRuns + ' ' + esc(t('kpi.lowRoi')) + '</span>') : '';
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = st.brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const wbCounts = st.worker_billing_counts || {};
  const hasApiWorkers = Number(wbCounts.api || 0) > 0;
  const offloadedCalls = Number(st.flagship_calls_offloaded != null ? st.flagship_calls_offloaded : (st.runs_ok || 0));
  const card2Html = isQuotaFirst
    ? ('<div class="kpi"><div class="lbl">' + esc(t('kpi.quotaProtected')) + '</div><div class="val ok">' + offloadedCalls + '</div><div class="sub">' + esc(t('kpi.billing')) + ': ' + esc(brainBill) + (hasApiWorkers && Number(st.total_est_saved_usd || 0) > 0 ? (' · ' + esc(t('kpi.refSaved')) + ' ' + fmtUsd(st.total_est_saved_usd)) : '') + wastedSub + '</div></div>')
    : ('<div class="kpi"><div class="lbl">' + esc(t('kpi.saved')) + '</div><div class="val ok">' + fmtUsd(st.total_est_saved_usd) + '</div><div class="sub">' + esc(t('kpi.workerSpent')) + ': ' + fmtUsd(st.total_worker_cost_usd) + wastedSub + '</div></div>');
  document.getElementById('kpiStrip').innerHTML =
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.shielded')) + '</div><div class="val ok">' + fmtTok(st.total_shielded_tokens) + '</div><div class="sub">' + (st.runs_total || 0) + ' ' + esc(t('kpi.runs')) + ' (' + esc(curWin) + ')' + nativeSub + lowRoiSub + '</div></div>' +
    card2Html +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.cache')) + '</div><div class="val acc">' + clampPct(st.kv_cache_hit_rate_pct).toFixed(1) + '%</div><div class="sub">' + esc(t('kpi.fallbacks')) + ': ' + (st.fallback_runs || 0) + '</div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.guardrails')) + '</div><div class="val warn">' + gCount + '</div><div class="sub">' + esc(gSub) + '</div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.spend')) + '</div><div class="val">' + fmtUsd(daily.usd) + '</div><div class="sub">' + fmtTok(daily.tokens) + ' ' + esc(t('kpi.tokens')) + ' · ' + esc(t('kpi.cap')) + ': ' + esc(capTxt) + unmSub + '</div>' + (dailyCap ? '<div class="bar-wrap"><div class="bar-fill ' + barCls + '" style="width:' + pct + '%"></div></div>' : '') + '</div>';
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
  const left = _el('div', 'controls');
  const kindMap = {
    clarification: t('jobs.pause.clarification'),
    auth_login: t('jobs.pause.authLogin'),
    captcha: t('jobs.pause.captcha'),
    approval: t('jobs.pause.approval'),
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
        btn.dataset.act = 'pick-pause-choice';
        btn.dataset.jobId = jobId;
        btn.dataset.choice = String(ch);
        row.appendChild(btn);
      });
      card.appendChild(row);
    }
    if (!exp.expired && !resumedBy) {
      const cmdRow = _el('div', 'pause-cmd-row');
      const codeEl = _el('code', 'pause-cmd', defaultCmd);
      const copyBtn = _el('button', '', t('jobs.pause.copyCmd'));
      copyBtn.dataset.act = 'copy-text';
      copyBtn.dataset.copyText = defaultCmd;
      cmdRow.appendChild(codeEl);
      cmdRow.appendChild(copyBtn);
      card.appendChild(cmdRow);
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.brainHint')));
    }
  } else {
    if (ir.action_url && _isSafeExternalHttpsUrl(ir.action_url)) {
      card.appendChild(_el('div', 'pause-warn', t('jobs.pause.externalUrlWarn')));
      const urlRow = _el('div', 'pause-cmd-row');
      urlRow.appendChild(_el('code', 'pause-cmd', String(ir.action_url)));
      const copyUrlBtn = _el('button', '', t('jobs.pause.copyUrl'));
      copyUrlBtn.dataset.act = 'copy-text';
      copyUrlBtn.dataset.copyText = String(ir.action_url);
      urlRow.appendChild(copyUrlBtn);
      card.appendChild(urlRow);
    } else if (ir.action_url_blocked) {
      card.appendChild(_el('div', 'pause-warn', t('jobs.pause.blockedUrlWarn')));
    }
    if (!exp.expired && !resumedBy) {
      const ttyCmd = 'python3 scripts/offload.py resume ' + jobId + ' --confirmed';
      const cmdRow = _el('div', 'pause-cmd-row');
      cmdRow.appendChild(_el('code', 'pause-cmd', ttyCmd));
      const copyBtn = _el('button', '', t('jobs.pause.copyCmd'));
      copyBtn.dataset.act = 'copy-text';
      copyBtn.dataset.copyText = ttyCmd;
      cmdRow.appendChild(copyBtn);
      card.appendChild(cmdRow);
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.ttyHint')));
    }
  }
  return card;
}

function renderJobs() {
  const list = (snap && snap.jobs) || [];
  document.getElementById('jobCount').textContent = list.length + ' ' + t('jobs.count');
  const pauseHost = document.getElementById('jobsPauseList');
  if (pauseHost) {
    pauseHost.textContent = '';
    list.filter(function (j) { return j.status === 'needs_input' && j.input_request; }).forEach(function (j) {
      pauseHost.appendChild(_buildNeedsInputPauseCard(j));
    });
  }
  if (!list.length) {
    document.getElementById('jobsBody').innerHTML = '<div class="empty">' + esc(t('jobs.empty')) + '</div>';
    return;
  }
  const rows = list.slice(0, 30).map(function (j) {
    const note = j.error || (j.partial ? t('jobs.partial') : '');
    const cancelBtn = j.status === 'working'
      ? '<button class="danger" data-act="cancel-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.cancel')) + '</button>'
      : '';
    return '<tr class="row-click" data-act="open-job" data-job-id="' + esc(j.job_id) + '">' +
      '<td class="mono">' + esc(j.job_id) + '</td>' +
      '<td><span class="pill st-' + esc(j.status) + '">' + esc(statusLabel(j.status)) + '</span></td>' +
      '<td>' + esc(j.scene || '-') + '</td>' +
      '<td class="mono num">' + esc(j.pid || '-') + '</td>' +
      '<td class="muted">' + esc(note) + '</td>' +
      '<td><button data-act="open-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.brief')) + '</button>' + cancelBtn + '</td>' +
      '</tr>';
  }).join('');
  document.getElementById('jobsBody').innerHTML = '<table><thead><tr><th>' + esc(t('jobs.jobId')) + '</th><th>' + esc(t('jobs.status')) + '</th><th>' + esc(t('jobs.scene')) + '</th><th>' + esc(t('jobs.pid')) + '</th><th>' + esc(t('jobs.note')) + '</th><th>' + esc(t('jobs.actions')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

async function cancelJob(id) {
  await api('/api/jobs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' });
  refresh();
}

function populateFilters() {
  const evs = (snap && snap.events) || [];
  const spec = [
    ['fRepo', 'filters.allRepos', 'repo', function (e) { return e.cwd_name; }],
    ['fScene', 'filters.allScenes', 'scene', function (e) { return e.scene; }],
    ['fBackend', 'filters.allBackends', 'backend', function (e) { return e.backend; }],
    ['fOutcome', 'filters.allOutcomes', 'outcome', function (e) { return e.outcome; }]
  ];
  spec.forEach(function (row) {
    const el = document.getElementById(row[0]);
    if (!el) return;
    const uniq = Array.from(new Set(evs.map(row[3]).filter(Boolean))).sort();
    el.innerHTML = '<option value="">' + esc(t(row[1])) + '</option>' + uniq.map(function (v) {
      return '<option value="' + esc(v) + '">' + esc(v) + '</option>';
    }).join('');
    el.value = state[row[2]] || '';
  });
  const tp = document.getElementById('trace-picker');
  if (tp) {
    const traces = (snap && snap.traces) || [];
    tp.innerHTML = '<option value="">' + esc(t('audit.pickTrace')) + '</option>' + traces.map(function (tr) {
      return '<option value="' + esc(tr.name) + '">' + esc(tr.name) + '</option>';
    }).join('');
  }
}

function svgBar(pct, fillVar) {
  const w = clampPct(pct);
  return '<svg class="funnel-svg" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">' +
    '<rect x="0" y="0" width="100" height="8" rx="4" fill="var(--panel2)"/>' +
    '<rect x="0" y="0" width="' + w.toFixed(1) + '" height="8" rx="4" fill="var(' + fillVar + ')"/>' +
    '</svg>';
}

function renderFunnel() {
  const body = document.getElementById('funnelBody');
  const cnt = document.getElementById('funnelCount');
  if (!body) return;
  const attr = (snap && snap.attribution) || {};
  const list = attr.scene_funnel || [];
  if (cnt) cnt.textContent = list.length + ' ' + t('funnel.scene').toLowerCase();
  if (!list.length) {
    body.innerHTML = '<div class="empty">' + esc(t('funnel.empty')) + '</div>';
    return;
  }
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = ((snap && snap.stats) || {}).brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const rows = list.map(function (item) {
    const badges = (item.stall_runs ? ' <span class="pill st-stall_detected">stall:' + item.stall_runs + '</span>' : '') +
      (item.low_roi_runs ? ' <span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + ':' + item.low_roi_runs + '</span>' : '');
    const wasteMeta = isQuotaFirst
      ? (item.failed + '/' + item.runs + ' (' + clampPct(item.waste_share_pct).toFixed(1) + '%)')
      : (fmtUsd(item.wasted_usd) + ' · ' + item.failed + '/' + item.runs + ' (' + clampPct(item.waste_share_pct).toFixed(1) + '%)');
    return '<tr>' +
      '<td><span class="pill">' + esc(item.scene) + '</span>' + badges + '<div class="funnel-meta">' + item.runs + ' ' + esc(t('kpi.runs')) + ' · ' + item.ok + ' ok</div></td>' +
      '<td>' + svgBar(item.duration_share_pct, '--accent') + '<div class="funnel-meta">' + fmtMs(item.duration_ms) + ' (' + clampPct(item.duration_share_pct).toFixed(1) + '%) · ' + esc(t('funnel.median')) + ' ' + fmtMs(item.median_duration_ms) + '</div></td>' +
      '<td>' + svgBar(item.shielded_share_pct || item.token_share_pct, '--ok') + '<div class="funnel-meta">' + fmtTok(item.total_tokens) + ' tok (' + clampPct(item.token_share_pct).toFixed(1) + '%) · shielded ' + fmtTok(item.shielded_tokens) + ' (' + clampPct(item.shielded_share_pct).toFixed(1) + '%)</div></td>' +
      '<td>' + svgBar(item.waste_share_pct, '--err') + '<div class="funnel-meta">' + esc(wasteMeta) + '</div></td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr><th>' + esc(t('funnel.scene')) + '</th><th>' + esc(t('funnel.duration')) + '</th><th>' + esc(t('funnel.tokens')) + '</th><th>' + esc(t('funnel.waste')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function setTimelineMode(mode) {
  timelineMode = mode === 'chains' ? 'chains' : 'events';
  const be = document.getElementById('view-events');
  const bc = document.getElementById('view-chains');
  if (be) be.classList.toggle('active', timelineMode === 'events');
  if (bc) bc.classList.toggle('active', timelineMode === 'chains');
  renderEvents();
}

function renderChains() {
  const body = document.getElementById('eventsBody');
  const q = (state.q || '').toLowerCase();
  const chains = (((snap && snap.attribution) || {}).task_chains || []).filter(function (c) {
    if (state.repo && c.cwd_name !== state.repo) return false;
    if (state.scene && (c.stages || []).indexOf(state.scene) < 0) return false;
    if (q) {
      const hay = [c.chain_id, c.cwd_name].concat(c.stages || []).join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  });
  filteredChains = chains;
  if (!chains.length) {
    body.innerHTML = '<div class="empty">' + esc(t('audit.chainsEmpty')) + '</div>';
    return;
  }
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = ((snap && snap.stats) || {}).brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const rows = chains.map(function (c, i) {
    const flow = (c.stages || []).map(function (s) { return '<span class="pill">' + esc(s) + '</span>'; }).join('<span class="chain-arrow">→</span>');
    const flags = (c.stall_steps ? ' <span class="pill st-stall_detected">stall:' + c.stall_steps + '</span>' : '') +
      (c.low_roi_steps ? ' <span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + ':' + c.low_roi_steps + '</span>' : '');
    const costTxt = isQuotaFirst ? (fmtTok(c.total_shielded_tokens) + ' shielded') : fmtUsd(c.total_cost_usd);
    return '<tr class="row-click" data-act="open-chain" data-cidx="' + i + '">' +
      '<td class="mono">' + esc(c.chain_id) + '</td>' +
      '<td>' + esc(c.cwd_name || '-') + '</td>' +
      '<td>' + flow + flags + '</td>' +
      '<td class="mono num">' + (c.steps_count || 0) + '</td>' +
      '<td class="mono num">' + fmtMs(c.total_duration_ms) + '</td>' +
      '<td class="mono num">' + fmtTok(c.total_tokens) + ' · ' + fmtTok(c.total_shielded_tokens) + '</td>' +
      '<td class="mono num">' + esc(costTxt) + '</td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr><th>' + esc(t('audit.chainId')) + '</th><th>' + esc(t('audit.repo')) + '</th><th>' + esc(t('audit.chainStages')) + '</th><th>' + esc(t('audit.chainSteps')) + '</th><th>' + esc(t('audit.durTurns')) + '</th><th>' + esc(t('audit.cacheShielded')) + '</th><th>' + esc(t('audit.cost')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function openChainRow(el) {
  const i = Number(el.dataset.cidx);
  const c = filteredChains[i];
  if (!c) return;
  drawerState = { kind: 'chain', data: c };
  showDrawer();
}

function renderEvents() {
  if (timelineMode === 'chains') { renderChains(); return; }
  const q = (state.q || '').toLowerCase();
  const evs = ((snap && snap.events) || []).filter(function (e) {
    if (state.repo && e.cwd_name !== state.repo) return false;
    if (state.scene && e.scene !== state.scene) return false;
    if (state.backend && e.backend !== state.backend) return false;
    if (state.outcome && e.outcome !== state.outcome) return false;
    if (q) {
      const hay = [e.cwd_name, e.scene, e.backend, e.model, e.outcome, e.event, e.message, e.error].join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  });
  filteredEvents = evs.slice(0, 80);
  const body = document.getElementById('eventsBody');
  if (!filteredEvents.length) {
    body.innerHTML = '<div class="empty">' + esc(t('audit.empty')) + '</div>';
    return;
  }
  const rows = filteredEvents.map(function (e, i) {
    const tok = e.worker_tokens || {};
    const denom = (tok.input || 0) + (tok.cache_read || 0) + (tok.cache_write || 0);
    const cachePct = clampPct(e.cache_hit_pct != null ? e.cache_hit_pct : (denom ? ((tok.cache_read || 0) / denom) * 100 : 0));
    const dt = new Date(e.ts_iso || (e.ts ? e.ts * 1000 : 0));
    const p2 = function (n) { return String(n).padStart(2, '0'); };
    const okDate = !isFinite(dt.getTime()) ? false : true;
    const localTs = okDate ? (p2(dt.getMonth() + 1) + '-' + p2(dt.getDate()) + ' ' + p2(dt.getHours()) + ':' + p2(dt.getMinutes()) + ':' + p2(dt.getSeconds())) : '-';
    const msg = e.message || '';
    const isGuard = e.event === 'guardrail' || !!msg;
    const msgCell = msg
      ? '<td class="msg-cell ' + (isGuard ? 'err' : 'muted') + '" title="' + esc(msg) + '">' + esc(trunc(msg, 60)) + '</td>'
      : '<td class="muted">-</td>';
    const preExecBlock = e.outcome === 'circuit_breaker_tripped' || e.outcome === 'config_error' || e.outcome === 'max_rounds_exceeded';
    const isUnmetered = e.event === 'run' && (e.metered === false || (e.metered === undefined && !preExecBlock && !(Number(tok.total) > 0) && !(Number(e.worker_cost_usd) > 0)));
    const wastedRow = Number(e.wasted_usd || 0);
    const isNative = e.execution_mode === 'host_native' || String(e.backend || '').indexOf('native:') === 0;
    const wBill = e.worker_billing || (isNative ? 'subscription' : '');
    const billTag = (wBill === 'subscription' || wBill === 'free') ? ('<span class="pill">' + esc(wBill) + '</span> ') : '';
    const costCell = isUnmetered
      ? (billTag + '<span class="pill st-unmetered">' + esc(t('kpi.unmetered')) + '</span>')
      : (billTag + fmtUsd(e.worker_cost_usd) + (wastedRow > 0 ? ' <span class="warn" title="' + esc(t('kpi.wasted')) + '">(' + esc(t('kpi.wasted')) + ')</span>' : ''));
    const nativePill = isNative ? ' <span class="pill st-working">' + esc(t('kpi.native')) + '</span>' : '';
    const lowRoiPill = e.low_roi ? ' <span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + '</span>' : '';
    return '<tr class="row-click" data-act="open-event" data-idx="' + i + '">' +
      '<td class="mono num muted" title="' + esc(e.ts_iso || '') + '">' + esc(localTs) + '</td>' +
      '<td>' + esc(e.cwd_name || '-') + '</td>' +
      '<td><span class="pill">' + esc(e.scene || '-') + '</span>' + nativePill + '</td>' +
      '<td class="mono">' + esc(e.backend || '-') + ' / ' + esc(e.model || '-') + '</td>' +
      '<td><span class="pill st-' + esc(e.outcome) + '">' + esc(statusLabel(e.outcome)) + '</span>' + lowRoiPill + '</td>' +
      '<td class="mono num">' + fmtMs(e.duration_ms) + ' · T' + (Number(e.turns) || 0) + '</td>' +
      '<td class="mono num">' + cachePct.toFixed(1) + '% · ' + fmtTok(e.shielded_tokens) + '</td>' +
      '<td class="mono num">' + costCell + '</td>' +
      msgCell +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr><th>' + esc(t('audit.time')) + '</th><th>' + esc(t('audit.repo')) + '</th><th>' + esc(t('audit.scene')) + '</th><th>' + esc(t('audit.backendModel')) + '</th><th>' + esc(t('audit.outcome')) + '</th><th>' + esc(t('audit.durTurns')) + '</th><th>' + esc(t('audit.cacheShielded')) + '</th><th>' + esc(t('audit.cost')) + '</th><th>' + esc(t('audit.message')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function openEventRow(el) {
  const i = Number(el.dataset.idx);
  const e = filteredEvents[i];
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
  let data = null;
  try { data = await api('/api/trace?name=' + encodeURIComponent(name)); } catch (err) { data = { name: name, error: String(err) }; }
  drawerState = { kind: 'trace', data: data || {} };
  showDrawer();
}
function onTracePick(name) { if (name) openTrace(name); }

function showDrawer() {
  document.getElementById('detail-drawer').classList.add('open');
  document.getElementById('detail-drawer').setAttribute('aria-hidden', 'false');
  document.getElementById('drawer-backdrop').classList.add('open');
  renderDrawer();
}
function closeDrawer() {
  document.getElementById('detail-drawer').classList.remove('open');
  document.getElementById('detail-drawer').setAttribute('aria-hidden', 'true');
  document.getElementById('drawer-backdrop').classList.remove('open');
}

function kv(k, v) {
  return '<div class="kv"><span class="k">' + esc(k) + '</span><span class="v">' + esc(v) + '</span></div>';
}
function turnBars(items) {
  if (!items || !items.length) return '';
  const max = Math.max.apply(null, [1].concat(items.map(function (b) { return Number(b.ms) || 0; })));
  return '<div class="turn-bars">' + items.map(function (b) {
    const h = Math.max(8, Math.round(((Number(b.ms) || 0) / max) * 100));
    return '<div class="tbar" style="height:' + h + '%" title="' + esc(b.turn) + ': ' + esc(fmtMs(b.ms)) + '"></div>';
  }).join('') + '</div>';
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
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.eventDetail')) + '</div>' + guard +
    '<div class="kv-list">' +
    kv(t('drawer.timestamp'), ts) +
    kv(t('drawer.repo'), e.cwd_name || '-') +
    kv(t('drawer.scene'), e.scene || '-') +
    kv(t('drawer.backend'), e.backend || '-') +
    kv(t('drawer.model'), e.model || '-') +
    kv(t('drawer.duration'), fmtMs(e.duration_ms)) +
    kv(t('drawer.turns'), String(e.turns || 0)) +
    kv(t('drawer.shielded'), fmtTok(e.shielded_tokens)) +
    kv(t('drawer.cost'), fmtUsd(e.worker_cost_usd)) +
    (Number(e.wasted_usd || 0) > 0 ? kv(t('drawer.wasted'), fmtUsd(e.wasted_usd)) : '') +
    kv(t('drawer.telemetry'), (e.metered === false ? t('drawer.unmetered') : t('drawer.metered'))) +
    kv(t('drawer.cacheHit'), cache.toFixed(1) + '%') +
    kv(t('drawer.status'), statusLabel(e.outcome || '-')) +
    '</div><h3>' + esc(t('drawer.rawJson')) + '</h3><pre class="mono">' + esc(JSON.stringify(e, null, 2)) + '</pre>';
}
function jobDetailHtml(d) {
  const res = d.result || {};
  const text = res.brain_text || d.partial_text || d.error || '';
  const durs = Array.isArray(res.turn_durations_ms) ? res.turn_durations_ms : [];
  const bars = turnBars(durs.map(function (ms, i) { return { turn: 'T' + (i + 1), ms: ms }; }));
  const traceName = d.trace_path ? String(d.trace_path).split(/[\\/]/).pop() : '';
  const traceBtn = traceName
    ? '<button data-act="open-trace" data-trace="' + esc(traceName) + '">' + esc(t('drawer.loadTrace')) + '</button>'
    : '<div class="muted">' + esc(t('drawer.noTrace')) + '</div>';
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.jobDetail')) + ' · ' + esc(d.status || '-') + '</div>' +
    '<h3>' + esc(t('drawer.brief')) + '</h3><pre class="mono">' + esc(text || '-') + '</pre>' +
    '<h3>' + esc(t('drawer.turnDurations')) + '</h3>' + (bars || '<div class="muted">-</div>') + traceBtn;
}
function traceDetailHtml(d) {
  const bars = turnBars(d.turn_bars || []);
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.traceCard')) + ' · ' + esc(d.name || '') + '</div>' + bars +
    '<pre class="mono">' + esc(d.content || d.error || '') + '</pre>';
}
function chainDetailHtml(c) {
  const steps = Array.isArray(c.steps) ? c.steps : [];
  const rows = steps.map(function (s, idx) {
    return '<tr><td class="mono num">' + (idx + 1) + '</td>' +
      '<td><span class="pill">' + esc(s.scene || '-') + '</span></td>' +
      '<td class="mono">' + esc(s.backend || '-') + '/' + esc(s.model || '-') + '</td>' +
      '<td><span class="pill st-' + esc(s.outcome) + '">' + esc(statusLabel(s.outcome)) + '</span></td>' +
      '<td class="mono num">' + fmtMs(s.duration_ms) + '</td>' +
      '<td class="mono num">' + fmtTok(s.shielded_tokens) + '</td></tr>';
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

function renderPluginDrawer(box, p) {
  box.textContent = '';
  box.appendChild(_el('div', 'drawer-sub mono muted', t('plugins.drawerTitle') + ' · ' + (p.id || '-')));
  const kvWrap = _el('div', 'kv-list');
  const pairs = [
    ['id', p.id || '-'],
    ['origin', p.origin || '-'],
    ['kind / subtype', (p.kind || '-') + ' / ' + (p.subtype || '-')],
    ['version', p.version || '-'],
    ['health', statusLabel(p.health || 'ready')],
    ['trust_tier', p.trust_tier || '-'],
    ['transport', p.transport_type || '-'],
    ['tree_sha256', p.tree_sha256 || 'builtin'],
  ];
  if (p.health_detail) pairs.push(['detail', p.health_detail]);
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
  const permsPre = _el('pre', 'mono', JSON.stringify(p.permissions || {}, null, 2));
  box.appendChild(permsPre);

  box.appendChild(_el('h3', '', t('plugins.drawerTelemetry')));
  if (p.local_score && p.local_score.score != null) {
    box.appendChild(_el('pre', 'mono', JSON.stringify(p.local_score, null, 2)));
  } else {
    box.appendChild(_el('div', 'muted', t('plugins.drawerNoScore')));
  }

  box.appendChild(_el('h3', '', t('plugins.drawerCliTitle')));
  box.appendChild(_el('div', 'muted', t('plugins.drawerCliNote')));
  const cliLines = [p.cli_manage_cmd || ('offload.py plugin info ' + p.id)];
  if (p.cli_remove_cmd) cliLines.push(p.cli_remove_cmd, p.cli_remove_cmd + ' --purge-data');
  const cmdBlock = _el('pre', 'mono', cliLines.join('\n'));
  box.appendChild(cmdBlock);
  const cpBtn = _el('button', '', t('plugins.copy'));
  cpBtn.style.marginTop = '8px';
  cpBtn.dataset.act = 'copy-text';
  cpBtn.dataset.copyText = cliLines[0];
  box.appendChild(cpBtn);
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
  box.appendChild(_el('pre', 'mono', cmds));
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

async function togglePluginState(pid, nextEnabled) {
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  const res = await api('/api/plugins/toggle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: pid, enabled: !!nextEnabled }),
  });
  if (!res || !res.ok) {
    if (errEl) {
      errEl.textContent = t('plugins.toggleBlocked') + ': ' + ((res && res.error) || 'error');
      errEl.style.display = 'block';
    }
    return;
  }
  refresh();
}

async function changePluginPreset(presetName) {
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  const res = await api('/api/plugins/preset', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preset: presetName }),
  });
  if (!res || !res.ok) {
    if (errEl) {
      errEl.textContent = ((res && res.error) || 'error');
      errEl.style.display = 'block';
    }
    return;
  }
  refresh();
}

function _buildPluginTable(items) {
  const tbl = _el('table');
  const thead = _el('thead');
  const hr = _el('tr');
  [t('plugins.colName'), t('plugins.colToggle'), t('plugins.colHealth'), t('plugins.colActions')].forEach(function (lbl) {
    hr.appendChild(_el('th', '', lbl));
  });
  thead.appendChild(hr);
  tbl.appendChild(thead);

  const tbody = _el('tbody');
  items.forEach(function (p) {
    const tr = _el('tr');
    const tdName = _el('td');
    tdName.appendChild(_el('div', '', _pluginDisplayName(p)));
    tdName.appendChild(_el('div', 'muted mono', (p.id || '-') + ' · ' + (p.kind || '-') + '/' + (p.subtype || '-')));
    tr.appendChild(tdName);

    const tdToggle = _el('td');
    const tbtn = _el('button', p.enabled ? 'active' : '', p.enabled ? t('plugins.enable') : t('plugins.disable'));
    tbtn.dataset.act = 'toggle-plugin';
    tbtn.dataset.pluginId = p.id;
    tbtn.dataset.nextEnabled = p.enabled ? '0' : '1';
    tdToggle.appendChild(tbtn);
    tr.appendChild(tdToggle);

    const tdHealth = _el('td');
    const h = p.health || 'ready';
    const pill = _el('span', 'pill st-' + h, statusLabel(h));
    if (p.health_detail) pill.title = String(p.health_detail);
    tdHealth.appendChild(pill);
    tr.appendChild(tdHealth);

    const tdAct = _el('td');
    const ibtn = _el('button', '', t('plugins.inspect'));
    ibtn.dataset.act = 'open-plugin';
    ibtn.dataset.pluginId = p.id;
    tdAct.appendChild(ibtn);
    tr.appendChild(tdAct);

    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  return tbl;
}

function renderPlugins() {
  const pc = (snap && snap.plugins_center) || {};
  const banner = document.getElementById('pluginsBanner');
  const body = document.getElementById('pluginsBody');
  const sel = document.getElementById('pluginPreset');
  if (sel && pc.preset) sel.value = pc.preset;

  if (banner) {
    banner.textContent = '';
    const cache = pc.registry_cache || {};
    if (cache.exists && cache.source === 'bundled') {
      banner.appendChild(_el('span', 'mono', t('plugins.cacheBundled') + ' (' + (cache.entry_count || 0) + ')'));
    } else if (cache.exists && cache.fetched_at) {
      banner.appendChild(_el('span', 'mono', t('plugins.cacheOffline') + ': ' + cache.fetched_at + ' (' + (cache.entry_count || 0) + ')'));
    } else {
      banner.appendChild(_el('span', '', t('plugins.cacheMissing')));
    }
  }
  if (!body) return;
  body.textContent = '';

  const all = Array.isArray(pc.plugins) ? pc.plugins : [];
  const builtins = all.filter(function (p) { return p.origin === 'builtin'; });
  const externals = all.filter(function (p) { return p.origin !== 'builtin'; });

  body.appendChild(_el('h3', '', t('plugins.externalGroup') + ' (' + externals.length + ')'));
  if (externals.length) {
    body.appendChild(_buildPluginTable(externals));
  } else {
    body.appendChild(_el('div', 'empty', t('plugins.noExternal')));
  }

  body.appendChild(_el('h3', '', t('plugins.builtinGroup') + ' (' + builtins.length + ')'));
  if (builtins.length) {
    body.appendChild(_buildPluginTable(builtins));
  }
}

function renderUpdatePolicy() {
  const host = document.getElementById('updatePolicyBody');
  if (!host) return;
  host.textContent = '';
  const upd = (snap && snap.update) || {};
  const mode = upd.mode || 'notify';
  const pluginsAuto = upd.plugins_auto_update !== false;

  const box = _el('div', 'upd-policy');

  const head = _el('div', 'upd-row');
  head.appendChild(_el('strong', '', t('update.policyTitle')));
  const statusPill = _el('span', 'badge', t('update.lastStatus') + ': ' + String(upd.status || 'up_to_date') + ' · v' + String(upd.running_version || ''));
  head.appendChild(statusPill);
  box.appendChild(head);

  const modeRow = _el('div', 'upd-row');
  modeRow.appendChild(_el('span', 'muted', t('update.modeLabel')));
  const seg = _el('div', 'upd-seg');
  [
    { id: 'auto', key: 'update.modeAuto' },
    { id: 'notify', key: 'update.modeNotify' },
    { id: 'off', key: 'update.modeOff' },
  ].forEach(function (opt) {
    const b = _el('button', mode === opt.id ? 'active' : '', t(opt.key));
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
  const pBtn = _el('button', pluginsAuto && mode === 'auto' ? 'active' : '', pluginsAuto ? t('plugins.enable') : t('plugins.disable'));
  pBtn.type = 'button';
  pBtn.dataset.act = 'toggle-plugins-auto';
  pBtn.dataset.nextEnabled = pluginsAuto ? '0' : '1';
  plugRow.appendChild(pBtn);
  box.appendChild(plugRow);

  const cliRow = _el('div', 'upd-row');
  const cliCmd = 'python3 scripts/offload.py update --apply';
  cliRow.appendChild(_el('span', 'upd-msg mono', t('update.cliApplyNote') + ' ' + cliCmd));
  const copyBtn = _el('button', '', t('plugins.copy'));
  copyBtn.type = 'button';
  copyBtn.dataset.act = 'copy-text';
  copyBtn.dataset.copyText = cliCmd;
  cliRow.appendChild(copyBtn);
  box.appendChild(cliRow);

  const msgEl = _el('div', 'upd-msg', '');
  msgEl.id = 'updatePolicyMsg';
  box.appendChild(msgEl);
  host.appendChild(box);
}

async function saveUpdatePrefs(patch) {
  const msgEl = document.getElementById('updatePolicyMsg');
  try {
    const res = await api('/api/update/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {}),
    });
    if (!res || !res.ok) {
      if (msgEl) msgEl.textContent = t('update.saveFailed') + ': ' + String((res && res.error) || 'error');
      return;
    }
    if (snap && res.update) {
      snap.update = res.update;
      renderUpdateBadge();
      renderUpdatePolicy();
    } else {
      await refresh();
    }
    const msgAfter = document.getElementById('updatePolicyMsg');
    if (msgAfter) msgAfter.textContent = t('update.saved');
  } catch (err) {
    if (msgEl) msgEl.textContent = t('update.saveFailed') + ': ' + String(err);
  }
}

function renderDrawer() {
  const box = document.getElementById('drawer-body');
  if (!drawerState) { box.textContent = ''; box.appendChild(_el('div', 'empty', t('drawer.empty'))); return; }
  if (drawerState.kind === 'plugin') { renderPluginDrawer(box, drawerState.data || {}); return; }
  if (drawerState.kind === 'cli_guide') { renderCliGuideDrawer(box); return; }
  if (drawerState.kind === 'event') box.innerHTML = eventDetailHtml(drawerState.data || {});
  else if (drawerState.kind === 'job') {
    const jd = drawerState.data || {};
    box.innerHTML = jobDetailHtml(jd);
    if (jd.status === 'needs_input' && jd.input_request) {
      box.prepend(_buildNeedsInputPauseCard(jd));
    }
  }
  else if (drawerState.kind === 'chain') box.innerHTML = chainDetailHtml(drawerState.data || {});
  else box.innerHTML = traceDetailHtml(drawerState.data || {});
}

function renderBackends() {
  const list = (snap && snap.backends) || [];
  const rows = list.map(function (b) {
    const st = b.status || (b.available ? 'ready' : 'missing');
    const billPill = (b.billing && b.billing !== 'api') ? (' <span class="pill">' + esc(b.billing) + '</span>') : '';
    return '<tr><td class="mono">' + esc(b.name) + billPill + '</td>' +
      '<td><span class="pill st-' + esc(st) + '">' + esc(statusLabel(st)) + '</span></td>' +
      '<td class="mono">' + esc(b.default_worker_model || '-') + '</td>' +
      '<td class="muted">' + esc(b.cold_start_note || '') + '</td></tr>';
  }).join('');
  const pools = (snap && snap.role_pool) || {};
  const poolHtml = '<div class="muted mono" style="margin-top:10px;">' + esc(t('backends.workerPool')) + ': ' + esc(JSON.stringify(pools.worker || [])) + '<br/>' + esc(t('backends.reviewPool')) + ': ' + esc(JSON.stringify(pools.review_pool || [])) + '</div>';
  document.getElementById('backendsBody').innerHTML = '<table><thead><tr><th>' + esc(t('backends.backend')) + '</th><th>' + esc(t('backends.status')) + '</th><th>' + esc(t('backends.boundWorker')) + '</th><th>' + esc(t('backends.notes')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>' + poolHtml;
}

function renderGuardrails() {
  const g = (snap && snap.guardrails) || {};
  const sn = (snap && snap.snippets) || {};
  document.getElementById('guardrailsBody').innerHTML =
    '<div class="muted mono">' + esc(t('guard.stateDir')) + ': ' + esc(g.state_dir) + '</div>' +
    '<pre>breaker.json: ' + esc(JSON.stringify(g.breaker || {}, null, 2)) + '\n\nrounds.json: ' + esc(JSON.stringify(g.rounds || {}, null, 2)) + '</pre>';
  document.getElementById('snippetsBody').innerHTML =
    '<div class="controls" style="margin-bottom:6px;">' +
    '<button data-act="show-snip" data-snip="antigravity">' + esc(t('guard.antigravity')) + '</button>' +
    '<button data-act="show-snip" data-snip="claude_code">' + esc(t('guard.claudeCode')) + '</button>' +
    '<button data-act="show-snip" data-snip="codex">' + esc(t('guard.codex')) + '</button>' +
    '<button data-act="show-snip" data-snip="claude_code_hook">' + esc(t('guard.claudeHook')) + '</button>' +
    '<button data-act="show-snip" data-snip="cursor">' + esc(t('guard.cursor')) + '</button>' +
    '<button data-act="show-snip" data-snip="cursor_hook">' + esc(t('guard.cursorHook')) + '</button>' +
    '</div><pre id="snipCode" class="mono">' + esc(sn.antigravity || '') + '</pre>';
}
function showSnip(k) {
  document.getElementById('snipCode').textContent = ((snap && snap.snippets) || {})[k] || '';
}
async function resetGuardrail(target) {
  await api('/api/reset/' + encodeURIComponent(target), { method: 'POST' });
  refresh();
}

function onFilterChange() {
  state.repo = document.getElementById('fRepo').value;
  state.scene = document.getElementById('fScene').value;
  state.backend = document.getElementById('fBackend').value;
  state.outcome = document.getElementById('fOutcome').value;
  syncUrl();
  renderEvents();
}
function onSearch() {
  state.q = document.getElementById('filter-search').value;
  syncUrl();
  renderEvents();
}
function resetFilters() {
  state.repo = ''; state.scene = ''; state.backend = ''; state.outcome = ''; state.q = '';
  const s = document.getElementById('filter-search');
  if (s) s.value = '';
  populateFilters();
  syncUrl();
  renderEvents();
}
function syncUrl() {
  const p = new URLSearchParams();
  p.append('window', curWin);
  if (curTab !== 'overview') p.append('tab', curTab);
  if (state.repo) p.append('repo', state.repo);
  if (state.scene) p.append('scene', state.scene);
  if (state.backend) p.append('backend', state.backend);
  if (state.outcome) p.append('outcome', state.outcome);
  if (state.q) p.append('q', state.q);
  const qs = p.toString();
  try { history.replaceState(null, '', qs ? ('?' + qs) : location.pathname); } catch (e) {}
}
function restoreFromUrl() {
  const p = new URLSearchParams(location.search);
  const w = p.getAll('window')[0];
  curWin = (w === 'today' || w === '7d' || w === 'all') ? w : 'all';
  const tb = p.getAll('tab')[0];
  curTab = tb === 'plugins' ? 'plugins' : 'overview';
  state.repo = p.getAll('repo')[0] || '';
  state.scene = p.getAll('scene')[0] || '';
  state.backend = p.getAll('backend')[0] || '';
  state.outcome = p.getAll('outcome')[0] || '';
  state.q = p.getAll('q')[0] || '';
  const s = document.getElementById('filter-search');
  if (s) s.value = state.q;
  document.querySelectorAll('button[data-win]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.win === curWin);
  });
  setMainTab(curTab);
}

// Delegated event listeners (zero inline on*= attributes; compatible with strict nonce CSP)
document.addEventListener('click', function (ev) {
  const tEl = ev.target && ev.target.closest ? ev.target.closest("[data-act]") : null;
  if (!tEl) return;
  const act = tEl.dataset.act;
  if (act === 'close-drawer') { closeDrawer(); return; }
  if (act === 'set-tab') { setMainTab(tEl.dataset.tab); return; }
  if (act === 'set-win') { setWin(tEl.dataset.win); return; }
  if (act === 'refresh') { refresh(); return; }
  if (act === 'toggle-theme') { toggleTheme(); return; }
  if (act === 'toggle-lang') { toggleLang(); return; }
  if (act === 'set-timeline') { setTimelineMode(tEl.dataset.mode); return; }
  if (act === 'reset-filters') { resetFilters(); return; }
  if (act === 'reset-guardrail') { resetGuardrail(tEl.dataset.target); return; }
  if (act === 'set-update-mode') { saveUpdatePrefs({ mode: tEl.dataset.mode }); return; }
  if (act === 'toggle-plugins-auto') { saveUpdatePrefs({ plugins_auto_update: tEl.dataset.nextEnabled === '1' }); return; }
  if (act === 'cancel-job') { ev.stopPropagation(); cancelJob(tEl.dataset.jobId); return; }
  if (act === 'open-job') { ev.stopPropagation(); openJobDetail(tEl.dataset.jobId); return; }
  if (act === 'open-chain') { openChainRow(tEl); return; }
  if (act === 'open-event') { openEventRow(tEl); return; }
  if (act === 'open-trace') { openTrace(tEl.dataset.trace); return; }
  if (act === 'show-snip') { showSnip(tEl.dataset.snip); return; }
  if (act === 'toggle-plugin') { togglePluginState(tEl.dataset.pluginId, tEl.dataset.nextEnabled === '1'); return; }
  if (act === 'open-plugin') { openPluginDetail(tEl.dataset.pluginId); return; }
  if (act === 'open-cli-guide') { openCliGuide(); return; }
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
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(function () {
        tEl.textContent = t('plugins.copied');
        setTimeout(function () { tEl.textContent = t('plugins.copy'); }, 1500);
      }).catch(function () {});
    }
    return;
  }
});

document.addEventListener('change', function (ev) {
  const id = ev.target && ev.target.id;
  if (id === 'fRepo' || id === 'fScene' || id === 'fBackend' || id === 'fOutcome') { onFilterChange(); return; }
  if (id === 'trace-picker') { onTracePick(ev.target.value); return; }
  if (id === 'pluginPreset') { changePluginPreset(ev.target.value); return; }
});

document.addEventListener('input', function (ev) {
  if (ev.target && ev.target.id === 'filter-search') onSearch();
});

document.addEventListener('keydown', function (ev) {
  const el = ev.target || {};
  const tag = String(el.tagName || '').toLowerCase();
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable === true;
  if (ev.key === 'Escape') { closeDrawer(); return; }
  if (ev.key === '/' && !typing) {
    ev.preventDefault();
    const s = document.getElementById('filter-search');
    if (s) s.focus();
  }
});

lang = readLs('ao_lang') || (((navigator.language || '').toLowerCase().indexOf('zh') === 0) ? 'zh' : 'en');
if (lang !== 'zh' && lang !== 'en') lang = 'en';
applyTheme(readLs('ao_theme') || 'dark');
restoreFromUrl();
applyI18n();
refresh();
setInterval(function () {
  const box = document.getElementById('autoPoll');
  if (box && box.checked) refresh();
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


def create_dashboard_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    csrf_token: str | None = None,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    """Create a loopback-only local HTTP dashboard server (does not start serving yet)."""
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Dashboard host must be loopback ({sorted(ALLOWED_LOOPBACK_HOSTS)}), got {host!r}")
    token = csrf_token or secrets.token_hex(16)
    token_bytes = token.encode("utf-8")
    st_root = _derive_state_root(state_dir)

    class DashboardHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_forbidden_html(self, message: str) -> None:
            body = (
                "<!doctype html><html><head><meta charset='utf-8'><title>403 Forbidden</title></head>"
                f"<body><h1>403 Forbidden</h1><p>{html.escape(message)}</p></body></html>"
            ).encode("utf-8")
            self.send_response(403)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self, max_bytes: int = 65536) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None or not raw_len.strip():
                raise ValueError("missing_content_length")
            try:
                length = int(raw_len.strip())
            except ValueError:
                raise ValueError("invalid_content_length")
            if length <= 0 or length > max_bytes:
                raise ValueError("invalid_body_size")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("json_object_required")
            return data

        def _bound_port(self) -> int:
            return int(self.server.server_address[1])

        def _validate_host(self) -> bool:
            host_headers = self.headers.get_all("Host") or []
            if len(host_headers) != 1:
                self._send_json(403, {"ok": False, "error": "invalid_host"})
                return False
            raw_host = host_headers[0].strip().lower()
            bound_port = self._bound_port()
            allowed_hosts = {
                f"127.0.0.1:{bound_port}",
                f"localhost:{bound_port}",
                f"[::1]:{bound_port}",
            }
            if bound_port == 80:
                allowed_hosts.update({"127.0.0.1", "localhost", "[::1]"})
            if raw_host not in allowed_hosts:
                self._send_json(403, {"ok": False, "error": "invalid_host"})
                return False
            return True

        def _validate_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip()
            if not origin:
                return True
            try:
                parsed_origin = urllib.parse.urlparse(origin)
                origin_port = parsed_origin.port
                origin_host = parsed_origin.hostname
            except ValueError:
                self._send_json(403, {"ok": False, "error": "invalid_origin"})
                return False
            bound_port = self._bound_port()
            if origin_port is None:
                origin_port = 80 if parsed_origin.scheme == "http" else (443 if parsed_origin.scheme == "https" else -1)
            if (
                parsed_origin.scheme != "http"
                or origin_host not in ALLOWED_LOOPBACK_HOSTS
                or origin_port != bound_port
            ):
                self._send_json(403, {"ok": False, "error": "invalid_origin"})
                return False
            return True

        def _cookie_token(self) -> str:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return ""
            jar: http.cookies.SimpleCookie = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except http.cookies.CookieError:
                return ""
            morsel = jar.get(SESSION_COOKIE_NAME)
            return morsel.value if morsel is not None else ""

        def _token_matches(self, candidate: str) -> bool:
            if not candidate:
                return False
            return secrets.compare_digest(candidate.encode("utf-8", errors="replace"), token_bytes)

        def _has_valid_header_token(self) -> bool:
            return self._token_matches(self.headers.get("X-Offload-Token", ""))

        def _has_valid_cookie_token(self) -> bool:
            return self._token_matches(self._cookie_token())

        def _require_api_auth(self) -> bool:
            if not self._validate_origin():
                return False
            if self._has_valid_header_token() or self._has_valid_cookie_token():
                return True
            self._send_json(403, {"ok": False, "error": "unauthorized"})
            return False

        def _require_csrf(self) -> bool:
            if not self._validate_origin():
                return False
            if not self._has_valid_header_token():
                self._send_json(403, {"ok": False, "error": "invalid_csrf_token"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._validate_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                q_token = (qs.get("token") or [""])[0]
                via_query = self._token_matches(q_token)
                if not (via_query or self._has_valid_header_token() or self._has_valid_cookie_token()):
                    self._send_forbidden_html(
                        "Authentication required. Open the tokenized URL printed by `offload.py ui`."
                    )
                    return
                req_nonce = secrets.token_urlsafe(16)
                req_page_bytes = render_dashboard_html(token, csp_nonce=req_nonce).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", build_csp_header(req_nonce))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                if via_query:
                    self.send_header(
                        "Set-Cookie",
                        f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/",
                    )
                self.send_header("Content-Length", str(len(req_page_bytes)))
                self.end_headers()
                self.wfile.write(req_page_bytes)
                return

            if path.startswith("/api/"):
                if not self._require_api_auth():
                    return

            if path == "/api/overview":
                win = (qs.get("window") or ["all"])[0]
                snap = collect_dashboard_snapshot(
                    window=win, state_dir=state_dir, log_dir=log_dir, config_dir=config_dir, cwd=cwd
                )
                self._send_json(200, snap)
                return

            if path == "/api/plugins":
                snap_p = _collect_plugins_snapshot(config_dir=config_dir, state_root=st_root)
                self._send_json(200, snap_p)
                return

            if path == "/api/jobs":
                try:
                    self._send_json(200, jobs.job_status(None))
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):]).strip("/")
                try:
                    self._send_json(200, jobs.job_result(job_id))
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path == "/api/trace":
                import job_store

                name = (qs.get("name") or [""])[0]
                ldir = log_dir or job_store.LOG_DIR
                res = _read_trace_safe(ldir, name)
                if res is None:
                    self._send_json(404, {"ok": False, "error": "trace_not_found"})
                else:
                    self._send_json(200, res)
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._validate_host():
                return
            if not self._require_csrf():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/cancel")]).strip("/")
                try:
                    view = jobs.cancel_job(job_id)
                    self._send_json(200, view)
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/reset/"):
                target = path[len("/api/reset/"):].strip("/")
                try:
                    res = reset_guardrail_state(target, state_dir=state_dir)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path in (
                "/api/plugins/install",
                "/api/plugins/add",
                "/api/plugins/rm",
                "/api/plugins/remove",
                "/api/plugins/update",
            ):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "cli_only_mutation",
                        "message": "Remote plugin install, update, and removal are disabled over localhost HTTP; run `offload.py plugin add|update|rm` in your terminal.",
                    },
                )
                return

            if path == "/api/plugins/toggle":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body()
                    pid = str(body.get("id") or "")
                    enabled = bool(body.get("enabled"))
                    res = _pr.set_plugin_enabled(
                        pid,
                        enabled,
                        config_dir=config_dir,
                        state_root=st_root,
                    )
                    self._send_json(200, res)
                except (_pr.PluginTamperedError, _pr.PluginYankedError) as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/update/prefs":
                try:
                    body = self._read_json_body()
                    mode_arg = body.get("mode") if "mode" in body else None
                    plugins_arg = body.get("plugins_auto_update") if "plugins_auto_update" in body else None
                    clear_snooze = bool(body.get("clear_snooze", False))
                    if mode_arg is None and plugins_arg is None and not clear_snooze:
                        raise ValueError("Provide mode, plugins_auto_update, or clear_snooze")
                    if mode_arg is not None and not isinstance(mode_arg, str):
                        raise ValueError("mode must be a string: auto | notify | off")
                    if plugins_arg is not None and not isinstance(plugins_arg, bool):
                        raise ValueError("plugins_auto_update must be a boolean")
                    pref_res = update_check.update_config_prefs(
                        mode=mode_arg,
                        plugins_auto_update=plugins_arg,
                        clear_snooze=clear_snooze,
                        config_path=backends.user_config_path(),
                    )
                    cfg_after = backends.load_user_config()
                    st_after = update_check.check_update_status(
                        running_version=RUNNING_VERSION,
                        launch_root=LAUNCH_ROOT,
                        state_dir=state_dir,
                        config=cfg_after,
                        trigger_async=None,
                        consume_notice=False,
                    )
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "update_check": pref_res["update_check"],
                            "update": st_after,
                        },
                    )
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/plugins/preset":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body()
                    preset = str(body.get("preset") or "")
                    res = _pr.apply_preset(preset, config_dir=config_dir)
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    server = http.server.ThreadingHTTPServer((host, int(port)), DashboardHandler)
    return server, token


def serve_dashboard(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    cwd: str | None = None,
) -> int:
    """Launch the on-demand local dashboard until Ctrl+C."""
    server, token = create_dashboard_server(host=host, port=port, cwd=cwd)
    bound_host, bound_port = server.server_address[:2]
    display_host = f"[{bound_host}]" if ":" in str(bound_host) else str(bound_host)
    url = f"http://{display_host}:{bound_port}/?token={token}"
    print(f"agent-offload local dashboard running at {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.", flush=True)
    finally:
        server.server_close()
    return 0
