#!/usr/bin/env python3
"""Thin CLI entrypoint for agent-offload (#38).

All execution logic lives in `runner.py` and leaf job/state storage in `job_store.py`.
Sibling modules MUST NOT import `offload` (enforced by `tests/test_architecture.py`).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import job_store  # noqa: E402
from audit import compute_stats, format_stats_report, resolve_audit_path  # noqa: E402
from backends import discover_backends, load_user_config  # noqa: E402
from role_pool import run_interactive_setup_wizard  # noqa: E402
from runner import (  # noqa: E402, F401
    BREAKER_FAILURE_THRESHOLD,
    BREAKER_TTL_SECONDS,
    DEFAULT_TIMEOUTS,
    GIT_HASH_MAX_BYTES,
    GIT_HASH_MAX_FILES,
    LOG_MAX_FILES,
    LOG_RETENTION_DAYS,
    OFFLOAD_CLI_SCRIPT,
    PARTIAL_HARVEST_MIN_CHARS,
    PLUGIN_ROOT,
    ROUNDS_MAX_ENTRIES,
    ROUNDS_TTL_SECONDS,
    SESSION_MAX_FILES,
    SESSION_RETENTION_SECONDS,
    OffloadCancelledError,
    OffloadPolicyError,
    OffloadResult,
    _apply_stop_reason_status,
    _atomic_write_json,
    _check_api_tool_requirement,
    _check_parallel_write_overlap,
    _compute_wrapup_budget,
    _diff_git_state,
    _ensure_private_dir,
    _git_dirty_summary,
    _hash_small_file,
    _round_key,
    _run_offload_impl,
    _run_smoke_probe,
    _run_subprocess_pgkill,
    _save_log,
    _snapshot_git_state,
    build_show_payload,
    check_and_increment_round,
    check_circuit_breaker,
    decrement_round,
    detect_proxy_masking_artifacts,
    format_ao_receipt,
    format_batch_for_brain,
    format_discovery,
    format_setup_report,
    format_show_report,
    lookup_session_backend,
    parse_pi_ndjson,
    peek_round_count,
    record_breaker_outcome,
    record_session_backend,
    resolve_model_and_thinking,
    run_batch,
    run_offload,
    run_setup,
    truncate_output,
    verify_cited_paths,
)
from scenes import (  # noqa: E402
    list_project_scene_trust_status,
    list_scenes_summary,
    trust_project_repo,
    untrust_project_repo,
)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="agent-offload: multi-backend Brain-Hands task offloading CLI.")
    parser.add_argument(
        "--lang",
        choices=["en", "zh"],
        default=None,
        help="Report language: en (default) or zh (Chinese). Also honours AGENT_OFFLOAD_LANG.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    pd = sub.add_parser("discover", help="Scan installed backends and available scenes")
    pd.add_argument("--cwd", default=None)
    pd.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    pd.add_argument("--json", action="store_true")

    pshow = sub.add_parser("show", help="Print compact self-describing summary of scenes, bound workers, guardrails, and CLI syntax")
    pshow.add_argument("--cwd", default=None)
    pshow.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    pshow.add_argument("--json", action="store_true")

    ps = sub.add_parser("setup", help="Scan models, recommend cheap worker/fast bindings, write config, smoke-test, and print MCP snippets")
    ps.add_argument("--write", action="store_true", help="Atomically write recommended bindings to ~/.config/agent-offload/config.json")
    ps.add_argument("--smoke", action="store_true", help="Run a short connectivity smoke test on the chosen default backend")
    ps.add_argument("--default-backend", default=None, help="Preferred default backend (pi|opencode|kimi|claude|grok|codex|gemini|api|acp|custom)")
    ps.add_argument("--bind", action="append", default=None, help="Manually bind a cheap model for a backend, e.g. `--bind claude=haiku` or `--bind codex=worker,fast` (repeatable)")
    ps.add_argument("--timeout", type=int, default=8, help="Per-CLI model scan timeout in seconds (default 8)")
    ps.add_argument("-i", "--interactive", action="store_true", help="After the dry-run report, launch the interactive role-pool setup wizard")
    ps.add_argument("--brain", default=None, help="Brain model reference to record in config (e.g. anthropic:claude-sonnet-4)")
    ps.add_argument("--brain-billing", choices=["api", "subscription", "free"], default=None, help="Brain billing mode: api (default) | subscription | free")
    ps.add_argument("--worker-billing", choices=["api", "subscription", "free"], default=None, help="Default billing mode for bound workers: api (default) | subscription | free")
    ps.add_argument("--worker-pool", action="append", default=None, help="Worker pool entries, comma-separated or repeatable, e.g. `--worker-pool ollama:qwen2.5-coder:7b`")
    ps.add_argument("--fast-pool", action="append", default=None, help="Fast pool entries, comma-separated or repeatable")
    ps.add_argument("--review-pool", action="append", default=None, help="Review pool entries, comma-separated or repeatable")
    ps.add_argument("--probe", action="store_true", help="Probe candidate models while building role pool choices (slower)")
    ps.add_argument("--migrate-groups", action="store_true", help="Register unmigrated gateway group aliases into route_groups and rewrite role_pool refs")
    ps.add_argument("--no-default-plugins", action="store_true", help="Skip installing default-optional plugins (e.g. official/model-fingerprint)")
    ps.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    ps.add_argument("--json", action="store_true")

    pr = sub.add_parser("run", help="Run a single offloaded task using any scene/role & backend")
    pr.add_argument("--scene", "-s", default=None, help="Scene/role name (research|exec|fast|independent-plan|check-plan|review-diff|ux-ui-review|fact-check|builtin/<role>)")
    pr.add_argument("--role", default=None, help="Alias for --scene (accepts legacy scene slugs or builtin/<role> IDs)")
    pr.add_argument("--roles", action="append", default=None, help="Comma-separated or repeatable read-only roles for shared-round multi-role review committee")
    pr.add_argument("--pack", default=None, help="Committee role pack ID (e.g. builtin/pack-spec-review) for shared-round multi-role review")
    pr.add_argument("--prompt", "-p", required=True)
    pr.add_argument("--cwd", default=None)
    pr.add_argument("--backend", "-b", default=None, help="Backend override: auto|pi|opencode|kimi|claude|grok|codex|gemini|api|acp|custom")
    pr.add_argument("--files", nargs="*", default=None)
    pr.add_argument("--web", action="store_true")
    pr.add_argument("--fff", action=argparse.BooleanOptionalAction, default=None)
    pr.add_argument("--allow-read", action="store_true")
    pr.add_argument("--context-files", action="store_true")
    pr.add_argument("--session-id", default=None)
    pr.add_argument("--model", default=None)
    pr.add_argument("--thinking", default=None)
    pr.add_argument("--allow-brain", action="store_true")
    pr.add_argument("--allow-default-model", action="store_true", help="Explicitly permit running a backend's unbound CLI default model")
    pr.add_argument("--max-chars", type=int, default=None)
    pr.add_argument("--timeout", type=int, default=None)
    pr.add_argument("--force", action="store_true")
    pr.add_argument("--handoff-from", default=None, help="Inject distilled Stage-1 brief directly from a completed job_id")
    pr.add_argument("--allow-cross-repo", action="store_true", help="Permit handoff_from across different git repositories")
    pr.add_argument("--allow-external", action="store_true", help="Explicitly grant external/network/publish access for trust=external scenes")
    pr.add_argument("--worktree", action="store_true", help="Run write scene in an isolated detached git worktree (main working tree stays clean)")
    pr.add_argument("--verify-cmd", default=None, help="Independent post-exec verification command run by offload after worker completes")
    pr.add_argument("--council", action="store_true", help="For review-diff: dispatch 2 different cheap model families in parallel under max_rounds=2")
    pr.add_argument("--council-models", action="append", default=None, help="Explicit heterogeneous reviewer pairs, e.g. pi:deepseek-v3,opencode:qwen3-coder")
    pr.add_argument("--gray", action="store_true", help="Isolate empirical scoring into the `scene@gray` bucket")
    pr.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Receipt language: en|zh")
    pr.add_argument("--json", action="store_true")

    pb = sub.add_parser("batch", help="Run 1-6 offloaded tasks concurrently")
    pb.add_argument("--tasks-json", required=True, help="Path to JSON array of task dicts or '-' for stdin")
    pb.add_argument("--cwd", default=None)
    pb.add_argument("--max-concurrency", type=int, default=4)
    pb.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Receipt language: en|zh")
    pb.add_argument("--json", action="store_true")

    pstart = sub.add_parser("start", help="Dispatch one offloaded task in the background and return a job_id immediately (<50ms)")
    pstart.add_argument("--scene", "-s", default=None)
    pstart.add_argument("--role", default=None, help="Alias for --scene (accepts legacy scene slugs or builtin/<role> IDs)")
    pstart.add_argument("--prompt", "-p", required=True)
    pstart.add_argument("--cwd", default=None)
    pstart.add_argument("--backend", "-b", default=None)
    pstart.add_argument("--files", nargs="*", default=None)
    pstart.add_argument("--web", action="store_true")
    pstart.add_argument("--fff", action=argparse.BooleanOptionalAction, default=None)
    pstart.add_argument("--allow-read", action="store_true")
    pstart.add_argument("--context-files", action="store_true")
    pstart.add_argument("--session-id", default=None)
    pstart.add_argument("--model", default=None)
    pstart.add_argument("--thinking", default=None)
    pstart.add_argument("--allow-brain", action="store_true")
    pstart.add_argument("--allow-default-model", action="store_true")
    pstart.add_argument("--max-chars", type=int, default=None)
    pstart.add_argument("--timeout", type=int, default=None)
    pstart.add_argument("--force", action="store_true")
    pstart.add_argument("--handoff-from", default=None, help="Inject distilled Stage-1 brief directly from a completed job_id")
    pstart.add_argument("--allow-cross-repo", action="store_true", help="Permit handoff_from across different git repositories")
    pstart.add_argument("--allow-external", action="store_true", help="Explicitly grant external/network/publish access for trust=external scenes")
    pstart.add_argument("--worktree", action="store_true", help="Run write scene in an isolated detached git worktree (main working tree stays clean)")
    pstart.add_argument("--verify-cmd", default=None, help="Independent post-exec verification command run by offload after worker completes")
    pstart.add_argument("--json", action="store_true")

    pstatus = sub.add_parser("status", help="Show one async job (or every job when no id is given); self-heals dead workers to interrupted")
    pstatus.add_argument("job_id", nargs="?", default=None)
    pstatus.add_argument("--json", action="store_true")

    presult = sub.add_parser("result", help="Print a finished job's brief (non-blocking: reports 'still working' otherwise)")
    presult.add_argument("job_id")
    presult.add_argument("--json", action="store_true")

    pcancel = sub.add_parser("cancel", help="Stop a running job, close an unresumed needs_input job, or dismiss all stale paused jobs")
    pcancel.add_argument("job_id", nargs="?", default=None)
    pcancel.add_argument("--stale", action="store_true", help="Dismiss all stale (>24h) unresumed needs_input jobs")
    pcancel.add_argument("--json", action="store_true")

    presume = sub.add_parser("resume", help="Resume a needs_input job by spawning a linked child job (TTY required for approval/auth/captcha)")
    presume.add_argument("job_id")
    presume.add_argument("--input", default=None, help="Clarification text for kind=clarification pauses")
    presume.add_argument("--confirmed", action="store_true", help="Confirm completion of auth_login/captcha/approval in an interactive TTY")
    presume.add_argument("--json", action="store_true")

    pworker = sub.add_parser("_job-worker", help=argparse.SUPPRESS)
    pworker.add_argument("job_id")

    pst = sub.add_parser("stats", help="Show cumulative Brain tokens shielded, KV cache hit rate, estimated savings, and guardrail catches")
    win_grp = pst.add_mutually_exclusive_group()
    win_grp.add_argument("--today", action="store_true", help="Filter events since local midnight today")
    win_grp.add_argument("--7d", dest="last_7d", action="store_true", help="Filter events from the last 7 days")
    win_grp.add_argument("--all", dest="all_time", action="store_true", help="Include all recorded events (default)")
    pst.add_argument("--breakdown", action="store_true", help="Include per-scene time/token/waste attribution funnel and multi-step task chains")
    pst.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    pst.add_argument("--json", action="store_true")

    pdoc = sub.add_parser("doctor", help="One-command environment self-check (Python, PATH/nvm, backends, permissions, MCP boot, guardrails)")
    pdoc.add_argument("--cwd", default=None)
    pdoc.add_argument("--no-mcp", action="store_true", help="Skip spawning mcp_server.py stdio handshake self-test")
    pdoc.add_argument("--timeout", type=float, default=5.0, help="MCP boot self-test timeout in seconds (default 5)")
    pdoc.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    pdoc.add_argument("--json", action="store_true")

    pbud = sub.add_parser("budget", help="Inspect or reset the cross-CLI USD/token budget ledger (budget.json)")
    pbud.add_argument("--cwd", default=None)
    pbud.add_argument("--session-id", default=None)
    pbud.add_argument("--reset", choices=["today", "daily", "session", "all"], default=None, help="Reset budget counters for the given scope")
    pbud.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    pbud.add_argument("--json", action="store_true")

    pui = sub.add_parser("ui", help="Manage or launch the Web Dashboard (loopback 127.0.0.1 by default; opt-in --lan / --tls-cert / --public-url)")
    pui.add_argument("ui_action", nargs="?", choices=["start", "stop", "status", "on", "off", "rotate-key"], default="start", help="start (default) | stop | status | on | off | rotate-key")
    pui.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1; with --lan defaults to 0.0.0.0)")
    pui.add_argument("--port", type=int, default=None, help="Port number (default from config or 8765)")
    pui.add_argument("--cwd", default=None)
    pui.add_argument("--no-open", action="store_true", help="Do not auto-open browser window")
    pui.add_argument("--foreground", action="store_true", help="Run blocking in foreground until Ctrl+C")
    pui.add_argument("--idle-minutes", type=int, default=None, help="Auto-stop after N idle minutes (0 = always on)")
    pui.add_argument("--lan", action="store_true", help="Opt-in LAN listening (binds 0.0.0.0/:: with high-entropy remote auth & privilege locking)")
    pui.add_argument("--tls-cert", default=None, help="Path to TLS certificate PEM file (requires --tls-key)")
    pui.add_argument("--tls-key", default=None, help="Path to TLS private key PEM file (requires --tls-cert)")
    pui.add_argument("--public-url", default=None, help="Public reverse-proxy URL (or AGENT_OFFLOAD_WEB_URL, e.g. https://ao.example.com)")
    pui.add_argument("--trust-proxy", action="store_true", help="Trust X-Forwarded-For / X-Forwarded-Proto from loopback reverse proxy only")
    pui.add_argument("--allow-host", action="append", default=[], help="Additional allowed Host header hostname/IP in --lan mode (repeatable or comma-separated)")
    pui.add_argument("--json", action="store_true")
    pui.add_argument("--daemon-child", action="store_true", help=argparse.SUPPRESS)

    psrv = sub.add_parser("serve", help="Run opt-in remote CLI peer offload server (L1 stateless / opt-in L2 patch)")
    psrv.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1; with --lan defaults to 0.0.0.0)")
    psrv.add_argument("--port", type=int, default=8766, help="Peer server port (default 8766)")
    psrv.add_argument("--lan", action="store_true", help="Allow LAN bind (requires --tls-cert/--tls-key unless --allow-insecure-lan)")
    psrv.add_argument("--tls-cert", default=None, help="TLS certificate PEM path")
    psrv.add_argument("--tls-key", default=None, help="TLS private key PEM path")
    psrv.add_argument("--allow-insecure-lan", action="store_true", help="Explicitly permit plaintext HTTP on --lan")
    psrv.add_argument("--allow-scene", default="fast,research,review-diff,check-plan,independent-plan", help="Comma-separated allowed L1 scenes")
    psrv.add_argument("--allow-l2-patch", action="store_true", help="Opt-in L2 scoped unified-diff patch mode (requires sandboxed backend)")
    psrv.add_argument("--backend", default=None, help="Local non-remote backend to execute peer requests on")
    psrv.add_argument("--max-daily-runs", type=int, default=100, help="Per-peer UTC daily run limit")
    psrv.add_argument("--max-rpm", type=int, default=12, help="Per-peer requests-per-minute limit")
    psrv.add_argument("--peers-file", default=None, help="Path to peers.json (default ~/.config/agent-offload/peers.json)")

    ptrust = sub.add_parser(
        "trust-repo",
        help="Pin or inspect per-file SHA-256 hashes for project scenes in <repo>/.agent-offload/scenes/",
    )
    ptrust.add_argument("path", nargs="?", default=None, help="Repository path (defaults to current working directory)")
    ptrust.add_argument("--revoke", action="store_true", help="Revoke project scene trust for this repository")
    ptrust.add_argument("--status", action="store_true", help="Inspect pinned vs untrusted/modified project scenes without modifying config")
    ptrust.add_argument("--json", action="store_true")

    ppol = sub.add_parser(
        "policy",
        help="Inspect or configure standalone PreToolUse guard policies (~/.config/agent-offload/guard_policy.json)",
    )
    ppol_sub = ppol.add_subparsers(dest="policy_action", required=True)
    ppol_show = ppol_sub.add_parser("show", help="Show effective guard policy for cwd and all saved entries")
    ppol_show.add_argument("--cwd", default=None)
    ppol_show.add_argument("--json", action="store_true")

    ppol_set = ppol_sub.add_parser("set", help="Set standalone guard policy for a workspace or global default")
    ppol_set.add_argument("workspace", nargs="?", default=None, help="Workspace path (defaults to cwd unless --default)")
    ppol_set.add_argument("--default", action="store_true", dest="is_default", help="Update the global default policy")
    ppol_set.add_argument(
        "--profile",
        choices=["balanced", "prose", "bypass", "permissive-read"],
        default=None,
        help="Guard profile: balanced | prose (docs+sidecars & clean frontier subagents) | bypass (no soft nudges & clean frontier subagents; explore/STRICT still enforced) | permissive-read",
    )
    ppol_frontier = ppol_set.add_mutually_exclusive_group()
    ppol_frontier.add_argument(
        "--allow-frontier-subagent",
        action="store_true",
        dest="allow_frontier_subagent",
        default=None,
        help="Allow non-explore clean-context frontier subagents without [ALLOW_FRONTIER_SUBAGENT]",
    )
    ppol_frontier.add_argument(
        "--no-allow-frontier-subagent",
        action="store_false",
        dest="allow_frontier_subagent",
        help="Require explicit [ALLOW_FRONTIER_SUBAGENT] for all frontier subagents",
    )
    ppol_set.add_argument(
        "--exempt-read",
        action="append",
        default=None,
        help="Workspace-relative glob pattern to exempt from read soft-nudges (repeatable)",
    )
    ppol_set.add_argument(
        "--exempt-edit",
        action="append",
        default=None,
        help="Workspace-relative glob pattern to exempt from edit soft-nudges (repeatable)",
    )
    ppol_set.add_argument(
        "--dispatch-mode",
        choices=["external", "native", "hybrid"],
        default=None,
        help="Dispatch routing preset: external (default CLI/ACP/API) | native (host-native cheap subagents) | hybrid",
    )
    ppol_set.add_argument(
        "--cheap-subagent-model",
        action="append",
        dest="cheap_subagent_models",
        default=None,
        help="Allow an extra non-flagship cheap model ID for host-native subagents (repeatable)",
    )
    ppol_set.add_argument("--json", action="store_true")

    ppol_clear = ppol_sub.add_parser("clear", help="Remove a workspace guard policy or reset default to balanced")
    ppol_clear.add_argument("workspace", nargs="?", default=None, help="Workspace path (defaults to cwd unless --default)")
    ppol_clear.add_argument("--default", action="store_true", dest="is_default", help="Reset global default policy")
    ppol_clear.add_argument("--json", action="store_true")

    pinit = sub.add_parser(
        "init-host",
        help="Compile user-scope host-native cheap subagents, rules, hooks, and zero-trust SHA-256 manifest",
    )
    pinit.add_argument(
        "host",
        choices=["cursor", "claude-code", "codex", "antigravity"],
        help="Target host IDE/CLI",
    )
    pinit.add_argument(
        "--mode",
        choices=["native", "hybrid", "external"],
        default="native",
        help="Dispatch mode preset (default: native)",
    )
    pinit.add_argument("--cheap-model", default=None, help="Default cheap model tier/ID (e.g. fast, haiku, flash, mini)")
    pinit.add_argument(
        "--scene-model",
        action="append",
        default=None,
        metavar="SCENE=MODEL",
        help="Repeatable per-scene cheap model override (e.g. research=claude-haiku-5-5-thinking-high)",
    )
    pinit.add_argument("--include-plan", action="store_true", help="Also compile optional read-only ao-plan agent")
    pinit.add_argument(
        "--include-exec",
        action="store_true",
        help="Opt-in: also compile scoped-write ao-exec agent (requires --hook-profile full; not supported on antigravity)",
    )
    pinit.add_argument("--no-hooks", action="store_true", help="Compile agents/manifest without editing host hook config")
    pinit.add_argument(
        "--hook-profile",
        choices=["full", "subagent-only"],
        default="full",
        help="Hook scope: 'full' (all tool guards, default) or 'subagent-only' (low-latency for Windows/corporate AV)",
    )
    pinit.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned files and hook config diff without modifying disk",
    )
    pinit.add_argument(
        "--print-user-rules",
        action="store_true",
        help="Print ready-to-paste Cursor User Rules block without writing files (cursor only)",
    )
    pinit.add_argument(
        "--project-rules",
        default=None,
        metavar="REPO",
        help="Write workspace-level <REPO>/.cursor/rules/agent-offload.mdc instead of User Rules instructions (cursor only)",
    )
    pinit.add_argument("--uninstall", action="store_true", help="Remove compiled ao-* agents & manifest entries for this host")
    pinit.add_argument("--json", action="store_true")

    pupd = sub.add_parser(
        "update",
        help="Check release update status, configure auto/notify/off mode, plugin auto-update, snooze, or apply upgrade",
    )
    pupd.add_argument("--check", action="store_true", help="Force a live redirect check against GitHub releases/latest")
    pupd.add_argument("--mode", choices=["auto", "notify", "off"], default=None, help="Set update mode in config.json: auto | notify | off")
    pupd_plg = pupd.add_mutually_exclusive_group()
    pupd_plg.add_argument("--plugins-auto", action="store_true", dest="plugins_auto", default=None, help="Enable automatic upgrades for installed non-dev plugins")
    pupd_plg.add_argument("--no-plugins-auto", action="store_false", dest="plugins_auto", help="Disable automatic upgrades for installed plugins")
    pupd.add_argument("--apply", action="store_true", help="Run a safe lock-protected core + plugin upgrade immediately")
    pupd.add_argument("--no-plugins", action="store_true", help="With --apply, skip upgrading installed plugins")
    pupd.add_argument("--snooze", default=None, metavar="X.Y.Z", help="Snooze update reminder for a specific SemVer version")
    pupd.add_argument("--clear-snooze", action="store_true", help="Clear any snoozed version")
    pupd.add_argument("--disable", action="store_true", help="Disable automatic update checks in config.json")
    pupd.add_argument("--enable", action="store_true", help="Re-enable automatic update checks in config.json")
    pupd.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Output language: en|zh")
    pupd.add_argument("--json", action="store_true")

    pun = sub.add_parser(
        "uninstall",
        help="Safely uninstall agent-offload hooks, native subagents, plugin links, and (with --purge) config/state",
    )
    pun.add_argument(
        "--host",
        action="append",
        choices=["cursor", "claude-code", "codex", "antigravity"],
        default=None,
        help="Limit uninstall to specific host(s); defaults to all detected hosts",
    )
    pun.add_argument("--dry-run", action="store_true", help="Preview every planned removal without modifying disk")
    pun.add_argument("--purge", action="store_true", help="Also remove ~/.config/agent-offload and ~/.local/state/agent-offload")
    pun.add_argument("--yes", "-y", action="store_true", help="Skip interactive confirmation prompt")
    pun.add_argument("--install-dir", default=None, help="Explicit install directory to unlink/remove (dev checkouts protected)")
    pun.add_argument("--json", action="store_true")
    pun.add_argument("--lang", choices=["en", "zh"], default=None, help="Output language (en|zh)")

    psc = sub.add_parser("scores", help="Inspect, reset, or unblock local empirical routing scores (#131)")
    psc.add_argument("action", nargs="?", choices=["list", "reset", "unblock"], default="list")
    psc.add_argument("target", nargs="?", default=None, help="Optional target_key to reset/unblock (or --all)")
    psc.add_argument("--all", action="store_true", help="Reset all stored routing scores")
    psc.add_argument("--json", action="store_true")

    pfb = sub.add_parser("feedback", help="Record explicit user/brain feedback for a run_id (#131)")
    pfb_grp = pfb.add_mutually_exclusive_group(required=True)
    pfb_grp.add_argument("--up", action="store_true", help="Positive quality signal")
    pfb_grp.add_argument("--down", action="store_true", help="Negative quality signal")
    pfb.add_argument("run_id", help="Run ID shown in [offload:... | run=<id>]")
    pfb.add_argument("--target", default=None, help="Optional target_key override (auto-resolved from audit.jsonl)")
    pfb.add_argument("--scene", default=None, help="Optional scene override")
    pfb.add_argument("--source", choices=["user", "brain"], default=None)
    pfb.add_argument("--json", action="store_true")

    pinv = sub.add_parser("inventory", help="Emit sanitized deterministic local routing inventory for cold-path setup/tune (#132)")
    pinv.add_argument("--cwd", default=None)
    pinv.add_argument("--smoke", action="store_true", help="Include bounded 2s latency smoke probes")
    pinv.add_argument("--json", action="store_true", help="Print schema-versioned JSON packet (default)")

    ptun = sub.add_parser("tune", help="Validate, apply, or rollback a Brain-synthesized routing tune plan (#132)")
    ptun_grp = ptun.add_mutually_exclusive_group(required=True)
    ptun_grp.add_argument("--validate", default=None, metavar="PLAN_JSON", help="Validate plan.json fail-closed without writing")
    ptun_grp.add_argument("--apply", default=None, metavar="PLAN_JSON", help="Validate, backup, and atomically apply plan.json")
    ptun_grp.add_argument("--rollback", action="store_true", help="Restore config.json from latest timestamped backup")
    ptun.add_argument("--json", action="store_true")

    popt = sub.add_parser("optimize", help="Diagnose, apply, inspect history, or conflict-safely rollback SLO optimizations (#301)")
    popt_grp = popt.add_mutually_exclusive_group(required=True)
    popt_grp.add_argument("--plan", action="store_true", help="Preview deterministic Diagnose & Fix plan (read-only)")
    popt_grp.add_argument("--apply", action="store_true", help="Apply selected or recommended actions from a previewed plan")
    popt_grp.add_argument("--history", action="store_true", help="Show optimization & rollback audit history")
    popt_grp.add_argument("--rollback", default=None, metavar="TX_ID", help="Surgically roll back a recorded optimization transaction")
    popt_grp.add_argument("--mode", choices=["notify", "auto", "off"], default=None, help="Set optimization policy mode: notify|auto|off")
    popt_grp.add_argument("--dismiss", default=None, metavar="ACTION_KEY", help="Mute notify nudges for target|scene or '*' for N days")
    popt_grp.add_argument("--reenable", default=None, metavar="TOMBSTONE_KEY", help="Clear a human suppression tombstone (or '*' for all)")
    popt.add_argument("--hash", dest="plan_hash", default=None, help="Expected plan_hash from --plan (required in non-TTY)")
    popt.add_argument("--ids", default=None, help="Comma-separated action IDs to apply (defaults to recommended actions)")
    popt.add_argument("--allow-billing-escalation", action="store_true", help="Interactive human TTY only: allow cross-tier billing changes")
    popt.add_argument("--keep-current", action="store_true", help="On rollback conflict, keep manually edited keys and revert clean ops only")
    popt.add_argument("--force", action="store_true", help="Interactive human TTY only: force-restore original values on rollback conflict")
    popt.add_argument("--limit", type=int, default=20, help="Max history entries to return (default 20)")
    popt.add_argument("--days", type=int, default=7, help="Days to mute with --dismiss (default 7)")
    popt.add_argument("--cwd", default=None, help="Workspace path context")
    popt.add_argument("--json", action="store_true")

    pcat = sub.add_parser("catalog", help="Opt-in cold-path public model pricing sync & cache status (#176)")
    pcat.add_argument("action", nargs="?", choices=["sync", "status"], default="status")
    pcat.add_argument("--source", choices=["openrouter", "models.dev", "all"], default="openrouter")
    pcat.add_argument("--timeout", type=float, default=15.0)
    pcat.add_argument("--json", action="store_true")

    pplg = sub.add_parser("plugin", help="Manage built-in and Marketplace plugins (#207)")
    pplg_sub = pplg.add_subparsers(dest="plugin_action", required=True)

    pl_list = pplg_sub.add_parser("list", help="List built-in and installed plugins")
    pl_list.add_argument("--installed", action="store_true")
    pl_list.add_argument("--builtin", action="store_true")
    pl_list.add_argument("--kind", choices=["connector", "role", "host", "pack", "diagnostic"], default=None)
    pl_list.add_argument("--json", action="store_true")

    pl_search = pplg_sub.add_parser("search", help="Search local/cached plugin catalog")
    pl_search.add_argument("query", nargs="?", default="")
    pl_search.add_argument("--kind", choices=["connector", "role", "host", "pack", "diagnostic"], default=None)
    pl_search.add_argument("--billing", choices=["free-quota", "subscription", "api", "local-free"], default=None)
    pl_search.add_argument("--trust", choices=["read", "scoped-write", "external"], default=None)
    pl_search.add_argument("--json", action="store_true")

    pl_info = pplg_sub.add_parser("info", help="Show detailed metadata for a plugin")
    pl_info.add_argument("plugin_id")
    pl_info.add_argument("--json", action="store_true")

    pl_on = pplg_sub.add_parser("on", help="Enable a built-in or installed plugin")
    pl_on.add_argument("plugin_id")
    pl_on.add_argument("--json", action="store_true")

    pl_off = pplg_sub.add_parser("off", help="Disable a built-in or installed plugin")
    pl_off.add_argument("plugin_id")
    pl_off.add_argument("--json", action="store_true")

    pl_add = pplg_sub.add_parser("add", help="Install or update a plugin transactionally")
    pl_add.add_argument("source", help="Registry ID, local directory, or github:owner/repo@<40-sha>")
    pl_add.add_argument("--dev", action="store_true")
    pl_add.add_argument("--yes", "-y", action="store_true", help="Approve privilege escalation on upgrade")
    pl_add.add_argument("--sha256", default=None, help="Expected tree SHA-256 digest")
    pl_add.add_argument("--json", action="store_true")

    pl_rm = pplg_sub.add_parser("rm", help="Uninstall an external plugin")
    pl_rm.add_argument("plugin_id")
    pl_rm.add_argument("--purge-data", action="store_true", help="Also delete plugin-data credentials/state")
    pl_rm.add_argument("--json", action="store_true")

    pl_upd = pplg_sub.add_parser("update", help="Update one or all installed plugins")
    pl_upd.add_argument("plugin_id", nargs="?", default=None)
    pl_upd.add_argument("--expected-sha256", dest="expected_sha256", default=None, help="Pin expected target tree SHA-256")
    pl_upd.add_argument("--dry-run", action="store_true", help="Preview version/permission/breaking diff without installing")
    pl_upd.add_argument("--yes", "-y", action="store_true", help="Approve privilege escalations and breaking updates")
    pl_upd.add_argument("--json", action="store_true")

    pl_chk = pplg_sub.add_parser("check", help="Check installed plugins for available updates, permission diffs, and breaking flags")
    pl_chk.add_argument("--refresh", action="store_true", help="Refresh remote registry cache before checking")
    pl_chk.add_argument("--json", action="store_true")

    pl_pin = pplg_sub.add_parser("pin", help="Pin or unpin an installed plugin version against batch/auto updates")
    pl_pin.add_argument("plugin_id")
    pl_pin.add_argument("--unpin", action="store_true", help="Remove version pin")
    pl_pin.add_argument("--json", action="store_true")

    pl_rb = pplg_sub.add_parser("rollback", help="Roll back an installed plugin to its previous verified code snapshot (auto-pins)")
    pl_rb.add_argument("plugin_id")
    pl_rb.add_argument("--json", action="store_true")

    pl_pre = pplg_sub.add_parser("preset", help="Apply a built-in role preset (essentials|minimal|all)")
    pl_pre.add_argument("preset_name", choices=["essentials", "minimal", "all"])
    pl_pre.add_argument("--json", action="store_true")

    pl_dump = pplg_sub.add_parser("dump", help="Dump layered plugin origins, SHA-256, cache age & permissions")
    pl_dump.add_argument("--json", action="store_true")

    pl_ref = pplg_sub.add_parser("refresh", help="Refresh local registry_cache.json")
    pl_ref.add_argument("--url", default=None)
    pl_ref.add_argument("--timeout", type=float, default=15.0)
    pl_ref.add_argument("--json", action="store_true")

    pl_val = pplg_sub.add_parser("validate", help="Validate a plugin directory offline (add --conformance for live Tier-2 RPC suite)")
    pl_val.add_argument("path")
    pl_val.add_argument("--conformance", action="store_true", help="Run full offline Plugin Conformance Suite (incl. Tier-2 stdio-rpc checks)")
    pl_val.add_argument("--timeout", type=float, default=10.0)
    pl_val.add_argument("--json", action="store_true")

    pl_doc = pplg_sub.add_parser("doctor", help="Check installed plugin runtimes, SHA-256 pins, circuit breaker & Tier-2 handshake")
    pl_doc.add_argument("plugin_id", nargs="?", default=None)
    pl_doc.add_argument("--timeout", type=float, default=3.0)
    pl_doc.add_argument("--json", action="store_true")

    pl_scaf = pplg_sub.add_parser("scaffold", help="Generate a starter connector, role, or pack plugin directory")
    pl_scaf.add_argument("kind", choices=["connector", "role", "pack"])
    pl_scaf.add_argument("name")
    pl_scaf.add_argument("--out", default=None, help="Parent directory for scaffolded plugin (default: cwd)")
    pl_scaf.add_argument("--force", action="store_true", help="Overwrite non-empty target directory")
    pl_scaf.add_argument("--json", action="store_true")

    pl_rec = pplg_sub.add_parser("reconcile-defaults", help="Install default-optional plugins unless user-removed or opted out (#348)")
    pl_rec.add_argument("--no-default-plugins", action="store_true", help="Skip default-optional installation")
    pl_rec.add_argument("--json", action="store_true")

    pfp = sub.add_parser("fingerprint", help="Run or inspect model fingerprint & degradation checks (Spec 06 / #348)")
    pfp_sub = pfp.add_subparsers(dest="fp_action", required=True)
    pfp_run = pfp_sub.add_parser("run", help="Run active fingerprint & IQ canary probe on one or all targets")
    pfp_run.add_argument("target", nargs="?", default=None, help="Target key or backend:model (omit to probe all configured targets)")
    pfp_run.add_argument("--mode", choices=["quick", "baseline", "iq", "identity"], default="quick")
    pfp_run.add_argument("--pin-baseline", action="store_true", help="Overwrite Day-1 baseline anchor with this run")
    pfp_run.add_argument("--seed", type=int, default=None, help="Deterministic seed for IQ canary generation")
    pfp_run.add_argument("--json", action="store_true")

    pfp_base = pfp_sub.add_parser("baseline", help="Probe and pin Day-1 fingerprint baseline for one or all targets")
    pfp_base.add_argument("target", nargs="?", default=None)
    pfp_base.add_argument("--mode", choices=["baseline", "quick"], default="baseline")
    pfp_base.add_argument("--seed", type=int, default=None)
    pfp_base.add_argument("--json", action="store_true")

    pfp_st = pfp_sub.add_parser("status", help="Show fingerprint plugin status and latest verdicts")
    pfp_st.add_argument("target", nargs="?", default=None)
    pfp_st.add_argument("--json", action="store_true")

    psess = sub.add_parser("sessions", help="Inspect, back up, restore, pin, or prune AO-created external worker sessions (#334)")
    psess_sub = psess.add_subparsers(dest="sessions_action", required=True)
    ps_list = psess_sub.add_parser("list", help="List tracked AO worker sessions and unmanaged headless history")
    ps_list.add_argument("--state", choices=["all", "active", "cooling", "backed_up", "pinned", "purged"], default="all")
    ps_list.add_argument("--backend", default=None)
    ps_list.add_argument("--unmanaged", action="store_true", help="Also scan unmanaged headless CLI sessions")
    ps_list.add_argument("--limit", type=int, default=50)
    ps_list.add_argument("--json", action="store_true")
    ps_show = psess_sub.add_parser("show", help="Show full details and backup excerpt for a worker session key")
    ps_show.add_argument("session_key", help="Session key (<backend>:<session_id>)")
    ps_show.add_argument("--json", action="store_true")
    ps_prune = psess_sub.add_parser("prune", help="Preview (--dry-run default) or clean AO-created external worker sessions")
    ps_prune.add_argument("--apply", action="store_true", help="Execute backup + official CLI deletion (default is dry-run preview)")
    ps_prune.add_argument("--unmanaged", action="store_true", help="Include unmanaged historical headless sessions (e.g. pre-existing Grok headless runs)")
    ps_prune.add_argument("--dead-worktrees", action="store_true", help="Only target sessions whose worktree/cwd no longer exists on disk")
    ps_prune.add_argument("--backend", default=None)
    ps_prune.add_argument("--json", action="store_true")
    ps_restore = psess_sub.add_parser("restore", help="Restore a backed-up session (native CLI import for OpenCode/Pi; context carry-over for others)")
    ps_restore.add_argument("session_key")
    ps_restore.add_argument("--json", action="store_true")
    ps_pin = psess_sub.add_parser("pin", help="Pin a worker session so auto-cleanup and 7-day backup expiry never remove it")
    ps_pin.add_argument("session_key")
    ps_pin.add_argument("--json", action="store_true")
    ps_unpin = psess_sub.add_parser("unpin", help="Remove pin from a worker session")
    ps_unpin.add_argument("session_key")
    ps_unpin.add_argument("--json", action="store_true")
    ps_pol = psess_sub.add_parser("policy", help="Show or update session_hygiene settings")
    ps_pol.add_argument("--auto-cleanup", choices=["on", "off"], default=None)
    ps_pol.add_argument("--timing", choices=["after_idle", "immediate"], default=None)
    ps_pol.add_argument("--grace-minutes", type=int, default=None)
    ps_pol.add_argument("--retention-days", type=int, default=None)
    ps_pol.add_argument("--json", action="store_true")

    args = parser.parse_args()
    from i18n import resolve_lang
    import update_check as _update_check

    lang = resolve_lang(getattr(args, "lang", None))
    import jobs

    if args.cmd in ("run", "start", "batch", "show", "doctor", "setup"):
        try:
            import ui as _ui_boot

            _ui_boot.maybe_autostart_dashboard(cwd=getattr(args, "cwd", None))
        except Exception:
            pass

    def _cli_update_status(*, allow_refresh: bool = True, consume_notice: bool = False) -> dict[str, Any]:
        return _update_check.check_update_status(
            state_dir=job_store.STATE_DIR,
            trigger_async="subprocess" if allow_refresh else None,
            consume_notice=consume_notice,
            lang=lang,
        )

    try:
        if args.cmd == "sessions":
            import session_hygiene as _sh

            act = args.sessions_action
            ucfg = load_user_config()
            if act == "list":
                rows = _sh.list_sessions(state_filter=args.state, backend=args.backend, limit=args.limit, state_root=job_store.STATE_DIR)
                unmanaged = _sh.scan_unmanaged_sessions(backend=args.backend, state_root=job_store.STATE_DIR) if args.unmanaged else []
                payload = {"sessions": rows, "unmanaged": unmanaged, "config": _sh.get_hygiene_config(ucfg)}
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                else:
                    print(f"Tracked worker sessions: {len(rows)} (auto_cleanup={'ON' if payload['config']['auto_cleanup'] else 'OFF'}, timing={payload['config']['cleanup_timing']})")
                    for r in rows:
                        pin_tag = " [PINNED]" if r.get("pinned") else ""
                        bak_tag = " [BACKUP]" if r.get("backup_path") else ""
                        print(f"  {r['session_key']}  state={r['hygiene_state']}{pin_tag}{bak_tag}  {r.get('title','')[:60]}")
                    if unmanaged:
                        print(f"\nUnmanaged headless sessions found: {len(unmanaged)} (run `offload.py sessions prune --unmanaged` to preview)")
                        for u in unmanaged[:20]:
                            wt_tag = " [DEAD-WORKTREE]" if u.get("is_dead_worktree") else ""
                            print(f"  {u['session_key']}{wt_tag}  {u.get('title','')[:60]}")
                return 0
            if act == "show":
                det = _sh.get_session_detail(args.session_key, include_backup=True, state_root=job_store.STATE_DIR)
                if det is None:
                    print(f"Session not found: {args.session_key}", file=sys.stderr)
                    return 1
                print(json.dumps(det, ensure_ascii=False, indent=2))
                return 0
            if act == "prune":
                res = _sh.prune_sessions(
                    apply=bool(args.apply),
                    include_unmanaged=bool(args.unmanaged),
                    only_dead_worktrees=bool(args.dead_worktrees),
                    backend=args.backend,
                    user_config=ucfg,
                    state_root=job_store.STATE_DIR,
                )
                if args.json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                elif res.get("dry_run"):
                    print(f"[DRY-RUN] {res['count']} session(s) eligible for backup & cleanup (pass --apply to execute):")
                    for c in res.get("candidates", [])[:30]:
                        print(f"  - {c['session_key']} ({c['source']}) {c.get('title','')[:60]}")
                else:
                    print(
                        f"Cleaned {res['cleaned_count']} session(s), {res['failed_count']} failed "
                        f"(backups kept for {res['backup_retention_days']}d; expired backups purged: {res['expired_backups']})."
                    )
                return 0
            if act == "restore":
                res = _sh.restore_session_backup(args.session_key, state_root=job_store.STATE_DIR)
                if args.json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                elif res.get("ok"):
                    print(res.get("message", "Restored."))
                    if res.get("carryover_prompt"):
                        print("\n" + res["carryover_prompt"])
                else:
                    print(res.get("error", "Restore failed"), file=sys.stderr)
                    return 1
                return 0
            if act in ("pin", "unpin"):
                res = _sh.set_session_pinned(args.session_key, act == "pin", state_root=job_store.STATE_DIR)
                print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"{act}: {res}")
                return 0 if res.get("ok") else 1
            if act == "policy":
                patch: dict[str, Any] = {}
                if args.auto_cleanup is not None:
                    patch["auto_cleanup"] = args.auto_cleanup == "on"
                if args.timing is not None:
                    patch["cleanup_timing"] = args.timing
                if args.grace_minutes is not None:
                    patch["idle_grace_minutes"] = args.grace_minutes
                if args.retention_days is not None:
                    patch["backup_retention_days"] = args.retention_days
                if patch:
                    cleaned, errs = _sh.validate_hygiene_patch(patch)
                    if errs:
                        print("; ".join(errs), file=sys.stderr)
                        return 2
                    cur = _sh.get_hygiene_config(ucfg)
                    cur.update(cleaned)
                    ucfg["session_hygiene"] = cur
                    from backends import save_user_config as _save_user_cfg

                    _save_user_cfg(ucfg)
                eff = _sh.get_hygiene_config(ucfg)
                print(json.dumps(eff, ensure_ascii=False, indent=2))
                return 0

        if args.cmd == "plugin":
            import plugin_registry as _pr

            act = args.plugin_action
            try:
                if act == "list":
                    rows = _pr.list_plugins(
                        installed_only=bool(args.installed),
                        builtin_only=bool(args.builtin),
                        kind=args.kind,
                    )
                    if args.json:
                        print(json.dumps({"plugins": rows}, ensure_ascii=False, indent=2))
                    else:
                        for r in rows:
                            mark = "on " if r.get("enabled") else "off"
                            title, fb = _pr.resolve_localized(r.get("name"), lang)
                            fb_s = " [EN]" if fb else ""
                            print(f"{mark}  {r['id']}  ({r.get('kind')}/{r.get('subtype')}, {r.get('trust_tier')})  {title}{fb_s}")
                    return 0
                if act == "search":
                    rows = _pr.search_plugins(
                        args.query,
                        kind=args.kind,
                        billing=args.billing,
                        trust=args.trust,
                    )
                    if args.json:
                        print(json.dumps({"plugins": rows}, ensure_ascii=False, indent=2))
                    else:
                        if not rows:
                            print("No matching plugins found.")
                        for r in rows:
                            title, fb = _pr.resolve_localized(r.get("name"), lang)
                            fb_s = " [EN]" if fb else ""
                            inst = "installed" if r.get("installed") else r.get("status", "available")
                            print(f"{r['id']}  [{inst}]  {title}{fb_s}")
                    return 0
                if act == "reconcile-defaults":
                    res = _pr.reconcile_default_optional_plugins(
                        no_default_plugins=bool(args.no_default_plugins),
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        inst = ", ".join(res.get("installed") or []) or "none"
                        print(f"Default-optional plugins installed: {inst}")
                        for w in res.get("warnings") or []:
                            print(f"  warning: {w}")
                    return 0
                if act == "info":
                    info = _pr.get_plugin_info(args.plugin_id)
                    if args.json:
                        print(json.dumps(info, ensure_ascii=False, indent=2))
                    else:
                        print(f"{info['id']} (origin={info.get('origin')}, installed={info.get('installed')}, enabled={info.get('enabled')})")
                    return 0
                if act in ("on", "off"):
                    res = _pr.set_plugin_enabled(args.plugin_id, enabled=(act == "on"))
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"{res['id']}: {'enabled' if res['enabled'] else 'disabled'}")
                    return 0
                if act == "add":
                    res = _pr.install_plugin(
                        args.source,
                        dev=bool(args.dev),
                        approve_escalation=bool(args.yes),
                        expected_sha256=args.sha256,
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        p = res["plugin"]
                        print(f"{res['action']} {p['id']}@{p['version']} (sha256={p['tree_sha256'][:12]}...)")
                    return 0
                if act == "rm":
                    res = _pr.remove_plugin(
                        args.plugin_id,
                        purge_data=bool(args.purge_data),
                        user_config=load_user_config(),
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"removed {res['id']}")
                        for w in res.get("warnings", []):
                            print(f"WARNING: {w}", file=sys.stderr)
                    return 0
                if act == "update":
                    ucfg = load_user_config()
                    custom_regs = ucfg.get("plugin_registries") if isinstance(ucfg, dict) else None
                    res = _pr.update_plugin(
                        args.plugin_id,
                        approve_escalation=bool(args.yes),
                        allow_breaking=bool(args.yes),
                        refresh_remote=True,
                        skip_dev=(args.plugin_id is None),
                        skip_local_dir=(args.plugin_id is None),
                        expected_tree_sha256=getattr(args, "expected_sha256", None),
                        dry_run=bool(getattr(args, "dry_run", False)),
                        custom_registries=custom_regs if isinstance(custom_regs, list) else None,
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    elif getattr(args, "dry_run", False):
                        plan = res.get("dry_run_plan") or []
                        if not plan:
                            print("All installed plugins are up to date.")
                        for item in plan:
                            flags = []
                            if item.get("breaking"):
                                flags.append("BREAKING")
                            if item.get("escalations"):
                                flags.append(f"+perms({len(item['escalations'])})")
                            tag = f" [{' '.join(flags)}]" if flags else " [safe]"
                            print(f"  {item['id']}: {item['from_version']} -> {item['to_version']}{tag}")
                    else:
                        print(
                            f"updated {len(res['updated'])} plugin(s), "
                            f"{len(res.get('escalations_blocked') or [])} escalation-blocked, "
                            f"{len(res.get('breaking_blocked') or [])} breaking-blocked, "
                            f"{len(res['errors'])} error(s)"
                        )
                    return 0 if res["ok"] else 1
                if act == "check":
                    ucfg = load_user_config()
                    custom_regs = ucfg.get("plugin_registries") if isinstance(ucfg, dict) else None
                    res = _pr.check_plugin_updates(
                        refresh_remote=bool(args.refresh),
                        custom_registries=custom_regs if isinstance(custom_regs, list) else None,
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(
                            f"Plugins: {res['updates_available']} update(s) available "
                            f"({res['safe_updates']} safe, {res['review_required']} needs review)"
                        )
                        for it in res["items"]:
                            if not it["update_available"] and not it["yanked_reason"]:
                                continue
                            tags = []
                            if it["yanked_reason"]:
                                tags.append(f"YANKED: {it['yanked_reason']}")
                            if it["breaking"]:
                                tags.append("BREAKING")
                            if it["escalation_reasons"]:
                                tags.append(f"+perms: {', '.join(it['escalation_reasons'])}")
                            if it["pinned"]:
                                tags.append("pinned")
                            if not tags:
                                tags.append("safe")
                            print(f"  {it['id']}: {it['installed_version']} -> {it['latest_version']} [{' | '.join(tags)}]")
                    return 0
                if act == "pin":
                    res = _pr.pin_plugin(args.plugin_id, pinned=not bool(args.unpin))
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        state_lbl = f"pinned at {res['pinned_version']}" if res["pinned"] else "unpinned"
                        print(f"{res['id']}: {state_lbl}")
                    return 0
                if act == "rollback":
                    res = _pr.rollback_plugin(args.plugin_id)
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(
                            f"rolled back {res['id']}: {res['from_version']} -> {res['to_version']} "
                            f"(code-only, auto-pinned)"
                        )
                    return 0
                if act == "preset":
                    res = _pr.apply_preset(args.preset_name)
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"preset applied: {res['preset']} (disabled={len(res['disabled'])})")
                    return 0
                if act == "dump":
                    res = _pr.dump_plugins()
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"preset={res['preset']} lockfile={res['lockfile']} plugins={len(res['plugins'])}")
                        for p in res["plugins"]:
                            sha = (p.get("tree_sha256") or "-")[:12]
                            print(f"  {p['id']}  origin={p['origin']}  health={p['health']}  sha256={sha}")
                    return 0
                if act == "refresh":
                    ucfg = load_user_config()
                    custom_regs = ucfg.get("plugin_registries") if isinstance(ucfg, dict) else None
                    res = _pr.refresh_registry_cache(
                        url=args.url,
                        timeout=args.timeout,
                        custom_registries=custom_regs if isinstance(custom_regs, list) else None,
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"refreshed registry cache ({res['count']} entries) -> {res['path']}")
                    return 0
                if act == "validate":
                    if getattr(args, "conformance", False):
                        import plugin_devkit as _pd
                        res = _pd.run_plugin_conformance(args.path, timeout_sec=float(args.timeout))
                        if args.json:
                            print(json.dumps(res, ensure_ascii=False, indent=2))
                        else:
                            for chk in res["checks"]:
                                print(f"[{chk['status']}] {chk['name']}: {chk['detail']}")
                            if not res["ok"]:
                                for err in res["errors"]:
                                    print(f"ERROR: {err}", file=sys.stderr)
                        return 0 if res["ok"] else 1
                    res = _pr.validate_plugin_dir(args.path)
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        if res["ok"]:
                            print(f"OK: {res['manifest']['id']}@{res['manifest']['version']} (sha256={res['tree_sha256'][:12]}...)")
                        else:
                            for err in res["errors"]:
                                print(f"ERROR: {err}", file=sys.stderr)
                    return 0 if res["ok"] else 1
                if act == "doctor":
                    import plugin_devkit as _pd
                    res = _pd.run_plugin_doctor(args.plugin_id, timeout_sec=float(args.timeout))
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        if not res["plugins"]:
                            print(f"No external plugins installed ({res['builtin_count']} built-in plugins ready).")
                        for p in res["plugins"]:
                            extra = f" ({'; '.join(p['hints'])})" if p.get("hints") else ""
                            print(f"{p['id']}  health={p['health']}  auth={p['auth_status']}{extra}")
                    return 0 if res["ok"] else 1
                if act == "scaffold":
                    import plugin_devkit as _pd
                    res = _pd.scaffold_plugin(
                        args.kind,
                        args.name,
                        output_dir=args.out,
                        force=bool(args.force),
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"scaffolded {res['plugin_id']} ({res['kind']}) -> {res['path']}")
                    return 0
            except _pr.PluginError as exc:
                if getattr(args, "json", False):
                    print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
                else:
                    print(f"Error: {exc}", file=sys.stderr)
                return 1

        if args.cmd == "fingerprint":
            import diagnostic_runner as _dr
            import fingerprint_store as _fs

            fp_act = args.fp_action
            if fp_act == "status":
                st = _dr.get_fingerprint_plugin_status()
                targets_map = _fs.summarize_store_for_ui(state_dir=job_store.STATE_DIR) if st.get("enabled") else {}
                if args.target:
                    targets_map = {k: v for k, v in targets_map.items() if args.target in (k, v.get("declared_model"))}
                payload = {"plugin": st, "targets": targets_map}
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                else:
                    state_s = "enabled" if st.get("enabled") else ("disabled" if st.get("installed") else "not installed")
                    print(f"Fingerprint plugin ({st.get('plugin_id')}): {state_s}")
                    if not targets_map:
                        print("  No fingerprint records yet (run `offload.py fingerprint run`).")
                    else:
                        for tk, info in sorted(targets_map.items()):
                            print(
                                f"  - {tk}: verdict={info.get('verdict')} conf={info.get('confidence')} "
                                f"baseline={'yes' if info.get('has_baseline') else 'no'} probed_at={info.get('probed_at') or '-'}"
                            )
                return 0

            cfg = load_user_config()
            is_base = fp_act == "baseline" or bool(getattr(args, "pin_baseline", False))
            mode = str(getattr(args, "mode", None) or ("baseline" if is_base else "quick"))
            target_list = [args.target] if args.target else [t["target_key"] for t in _dr.list_probable_targets(user_config=cfg)]
            if not target_list:
                print("No configured targets found to probe.", file=sys.stderr)
                return 1
            results = []
            had_error = False
            for tk in target_list:
                try:
                    r = _dr.run_fingerprint_probe(
                        tk,
                        mode=mode,
                        pin_baseline=is_base,
                        seed=getattr(args, "seed", None),
                        user_config=cfg,
                        state_dir=job_store.STATE_DIR,
                    )
                    results.append(r)
                except _dr.DiagnosticError as exc:
                    had_error = True
                    results.append({"ok": False, "target_key": tk, "error": str(exc)})
            if args.json:
                print(json.dumps({"ok": not had_error, "results": results}, ensure_ascii=False, indent=2))
            else:
                for r in results:
                    if not r.get("ok"):
                        print(f"- {r.get('target_key')}: ERROR {r.get('error')}", file=sys.stderr)
                    else:
                        lat = (r.get("record") or {}).get("latest") or {}
                        summ = (lat.get("summary") or {}).get(lang) or (lat.get("summary") or {}).get("en") or ""
                        print(f"- {r['target_key']}: verdict={lat.get('verdict')} conf={lat.get('confidence')} calls={r.get('calls')} · {summ}")
            return 1 if had_error else 0

        if args.cmd == "scores":
            import routing_scores as _rs

            if args.action == "unblock":
                if not args.target:
                    print("Usage: offload.py scores unblock <target_key>", file=sys.stderr)
                    return 2
                res_ub = _rs.unblock_flagship_leak(args.target, state_dir=job_store.STATE_DIR)
                if args.json:
                    print(json.dumps(res_ub, ensure_ascii=False, indent=2))
                else:
                    status_s = "unblocked" if res_ub.get("unblocked") else "no active flagship-leak breaker"
                    print(f"Flagship-leak breaker for {args.target}: {status_s}.")
                return 0
            if args.action == "reset":
                target_arg = None if args.all else args.target
                res_sc = _rs.reset_scores(target_arg, state_dir=job_store.STATE_DIR)
                if args.json:
                    print(json.dumps(res_sc, ensure_ascii=False, indent=2))
                else:
                    print(f"Reset routing scores (scope={res_sc.get('scope')}, removed={res_sc.get('removed')}).")
                return 0
            rows = _rs.list_scores(state_dir=job_store.STATE_DIR, user_config=load_user_config())
            fp_by_tk: dict[str, dict[str, Any]] = {}
            try:
                import diagnostic_runner as _dr
                import fingerprint_store as _fs

                if _dr.resolve_active_fingerprint_plugin():
                    fp_by_tk = _fs.summarize_store_for_ui(state_dir=job_store.STATE_DIR)
            except Exception:
                fp_by_tk = {}
            if args.json:
                payload: dict[str, Any] = {"scores": rows}
                if fp_by_tk:
                    payload["fingerprint"] = fp_by_tk
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                if not rows:
                    print("No local empirical routing scores recorded yet.")
                else:
                    for r in rows:
                        extras: list[str] = []
                        if r.get("ewma_duration_ms") is not None:
                            extras.append(f"ewma={r['ewma_duration_ms'] / 1000.0:.1f}s")
                        if r.get("ewma_cost_usd") is not None:
                            extras.append(f"${r['ewma_cost_usd']:.4f}")
                        if r.get("ewma_cache_hit_pct") is not None:
                            extras.append(f"cache={r['ewma_cache_hit_pct']:.0f}%")
                        if r.get("near_timeout_rate") is not None:
                            extras.append(f"near_to={r['near_timeout_rate'] * 100.0:.0f}%")
                        if r.get("flagship_leak_blocked"):
                            extras.append("FLAGSHIP_LEAK_BLOCKED")
                        if isinstance(r.get("drift_alert"), dict):
                            da = r["drift_alert"]
                            extras.append(f"DRIFT({da.get('model')}@{int(round(float(da.get('share') or 0)*100))}%)")
                        fp_row = fp_by_tk.get(r["target_key"])
                        if fp_row and fp_row.get("verdict") and fp_row.get("verdict") != "unprobed":
                            extras.append(f"fp={fp_row['verdict']}")
                        extra_s = (" · " + " ".join(extras)) if extras else ""
                        print(
                            f"- {r['target_key']} [{r['bucket']}]: score={r['score']:.1f} "
                            f"(band={r['band']}, n_eff={r['n_eff']:.1f}, runs={r['runs_total']}, "
                            f"stalls={r['stalls']}, reworks={r['reworks']}, outages_7d={r['outages_7d']}){extra_s}"
                        )
            return 0
        if args.cmd == "feedback":
            import routing_scores as _rs

            target_key = args.target
            scene_name = args.scene
            is_gray_fb = False
            if not target_key or not scene_name:
                from audit import read_audit_events as _read_audit_events

                events, _ = _read_audit_events(resolve_audit_path(job_store.STATE_DIR))
                for ev in reversed(events):
                    if str(ev.get("run_id") or "") == str(args.run_id):
                        target_key = target_key or _rs.make_target_key(
                            str(ev.get("backend") or ""),
                            str(ev.get("model") or ""),
                            group_id=str(ev.get("group_id") or "") or None,
                        )
                        scene_name = scene_name or str(ev.get("scene") or "research")
                        is_gray_fb = bool(ev.get("is_gray", False))
                        break
            if not target_key:
                raise OffloadPolicyError(f"run_id {args.run_id!r} not found in audit.jsonl; pass --target and --scene.")
            src = args.source
            if not src:
                try:
                    depth = int(os.environ.get("AGENT_OFFLOAD_DEPTH", "0") or 0)
                except ValueError:
                    depth = 0
                src = "brain" if (depth >= 1 or not sys.stdin.isatty()) else "user"
            fb_res = _rs.record_feedback(
                str(args.run_id),
                target_key,
                scene_name or "research",
                "up" if args.up else "down",
                source=src,
                gray=is_gray_fb,
                state_dir=job_store.STATE_DIR,
                user_config=load_user_config(),
            )
            if args.json:
                print(json.dumps(fb_res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"Recorded {fb_res.get('direction')} feedback ({fb_res.get('source')}) for "
                    f"{fb_res.get('target_key')}[{fb_res.get('bucket')}] -> score={fb_res.get('score')} ({fb_res.get('band')})"
                )
            return 0 if fb_res.get("ok") else 1
        if args.cmd == "inventory":
            import routing_tune as _rt

            inv = _rt.build_inventory(cwd=args.cwd, smoke=bool(args.smoke), state_dir=job_store.STATE_DIR)
            print(json.dumps(inv, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "catalog":
            import catalog_sync as _cs

            if args.action == "sync":
                res_cat = _cs.sync_price_catalog(
                    source=args.source, timeout=args.timeout, state_dir=job_store.STATE_DIR
                )
                if args.json:
                    print(json.dumps(res_cat, ensure_ascii=False, indent=2))
                elif res_cat.get("ok"):
                    print(
                        f"Synced {res_cat.get('model_count', 0)} model prices from "
                        f"{', '.join(res_cat.get('sources') or [])} -> {res_cat.get('path')}"
                    )
                else:
                    print(
                        f"Catalog sync skipped/failed ({res_cat.get('reason')}): "
                        f"{res_cat.get('message') or '; '.join(res_cat.get('errors') or [])}",
                        file=sys.stderr,
                    )
                return 0 if res_cat.get("ok") else 1
            st_cat = _cs.get_price_cache_status(state_dir=job_store.STATE_DIR)
            if args.json:
                print(json.dumps(st_cat, ensure_ascii=False, indent=2))
            else:
                age_s = f"{st_cat['age_days']}d" if st_cat.get("age_days") is not None else "n/a"
                print(
                    f"Model price cache: status={st_cat['status']} models={st_cat['model_count']} "
                    f"age={age_s} sources={','.join(st_cat.get('sources') or []) or 'none'} path={st_cat['path']}"
                )
            return 0
        if args.cmd == "tune":
            import routing_tune as _rt

            if args.rollback:
                rb = _rt.rollback_tune_config()
                if args.json:
                    print(json.dumps(rb, ensure_ascii=False, indent=2))
                else:
                    if rb.get("ok"):
                        print(f"Rolled back {rb['config_path']} from {rb['restored_from']}.")
                    else:
                        print(f"Rollback failed: {rb.get('error')}", file=sys.stderr)
                return 0 if rb.get("ok") else 1
            plan_path = pathlib.Path(args.validate or args.apply).expanduser()
            try:
                plan_obj = json.loads(plan_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise OffloadPolicyError(f"Failed to read tune plan {plan_path}: {exc}") from exc
            if args.validate:
                val = _rt.validate_tune_plan(plan_obj)
                out_obj = {k: v for k, v in val.items() if k != "candidate_config"}
                if args.json:
                    print(json.dumps(out_obj, ensure_ascii=False, indent=2))
                else:
                    if val["ok"]:
                        print(f"Tune plan valid ({len(plan_obj.get('ops') or [])} op(s)).")
                    else:
                        print("Tune plan rejected:\n- " + "\n- ".join(val["errors"]), file=sys.stderr)
                return 0 if val["ok"] else 1
            app = _rt.apply_tune_plan(plan_obj)
            if args.json:
                print(json.dumps(app, ensure_ascii=False, indent=2))
            else:
                if app["ok"]:
                    print(f"Applied {app['applied_ops']} op(s) to {app['config_path']} (backup: {app.get('backup_path')}).")
                else:
                    print("Tune apply rejected:\n- " + "\n- ".join(app.get("errors") or []), file=sys.stderr)
            return 0 if app["ok"] else 1
        if args.cmd == "optimize":
            import routing_health as _rh
            import routing_optimizer as _ro

            actor, depth = _ro.detect_cli_actor()
            try:
                if args.plan:
                    plan = _ro.compute_optimize_plan(cwd=args.cwd)
                    if args.json:
                        print(json.dumps(plan, ensure_ascii=False, indent=2))
                    else:
                        acts = plan.get("actions") or []
                        print(f"Plan hash: {plan['plan_hash']} ({len(acts)} action(s), mode={plan['policy']['mode']})")
                        for a in acts:
                            tag = "[auto-ok]" if a.get("auto_eligible") else f"[{a.get('auto_block_reason') or 'manual'}]"
                            rec = "*" if a.get("recommended") else " "
                            print(f"  {rec} {a['id']} {tag}: {a.get('before')} -> {a.get('after')}")
                        if not acts:
                            print("  No routing optimizations recommended.")
                    return 0

                if args.history:
                    hist = _ro.get_optimization_history(limit=args.limit)
                    if args.json:
                        print(json.dumps(hist, ensure_ascii=False, indent=2))
                    else:
                        print(f"Optimization history ({hist['total']} total, mode={hist['policy']['mode']}, unacked_auto={hist['unacked_auto_count']}):")
                        for item in hist.get("items") or []:
                            print(f"  {item['tx_id']} [{item['actor']}/{item['status']}] {item.get('ts_iso')} - {item.get('trigger_reason')}")
                            for op in item.get("ops") or []:
                                print(f"      {'.'.join(op.get('path') or [])}: {op.get('before')!r} -> {op.get('after')!r} ({op.get('op_status')})")
                    return 0

                if args.mode:
                    res = _ro.set_optimization_policy(mode=args.mode, actor=actor, depth=depth)
                    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"optimization.mode = {res['optimization']['mode']}")
                    return 0

                if args.dismiss is not None:
                    _ro.assert_mutation_allowed(actor=actor, depth=depth, requires_human=False, action_label="optimize --dismiss")
                    res = _ro.dismiss_notify_hint(args.dismiss, days=args.days)
                    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Muted notify hints for {res['key']} ({args.days}d).")
                    return 0

                if args.reenable is not None:
                    _ro.assert_mutation_allowed(actor=actor, depth=depth, requires_human=False, action_label="optimize --reenable")
                    res = _rh.clear_suppression_tombstone(args.reenable)
                    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Cleared suppression tombstone {res['key']} (removed={res['removed']}).")
                    return 0

                if args.rollback:
                    if args.keep_current and args.force:
                        raise OffloadPolicyError("Cannot pass both --keep-current and --force.")
                    strat = "force" if args.force else ("keep_current" if args.keep_current else "fail_closed")
                    rb = _ro.rollback_optimization(
                        args.rollback,
                        strategy=strat,
                        actor=actor,
                        surface="cli",
                        depth=depth,
                    )
                    if args.json:
                        print(json.dumps(rb, ensure_ascii=False, indent=2))
                    else:
                        if rb.get("ok"):
                            print(f"Rolled back {rb['tx_id']} (status={rb['status']}, reverted={rb['reverted_count']}, rollback_tx={rb.get('rollback_tx_id')}).")
                        elif rb.get("conflict"):
                            print(f"CONFLICT rolling back {rb['tx_id']}:", file=sys.stderr)
                            for c in rb.get("conflicts") or []:
                                print(
                                    f"  - {c['path_str']}: original={c['original']!r}, applied={c['auto_applied']!r}, current={c['current']!r}",
                                    file=sys.stderr,
                                )
                            print("Re-run with --keep-current (recommended) or use the Web UI / interactive TTY --force.", file=sys.stderr)
                        else:
                            print(f"Rollback failed: {rb.get('error')}", file=sys.stderr)
                    if rb.get("ok"):
                        return 0
                    return 4 if rb.get("conflict") else 1

                if args.apply:
                    _ro.assert_mutation_allowed(
                        actor=actor,
                        depth=depth,
                        requires_human=bool(args.allow_billing_escalation),
                        action_label="optimize --apply --allow-billing-escalation",
                    )
                    plan = _ro.compute_optimize_plan(cwd=args.cwd)
                    expected_hash = (args.plan_hash or "").strip()
                    if not expected_hash:
                        if actor != "human_cli":
                            raise OffloadPolicyError("Non-TTY callers must run `offload.py optimize --plan` first and pass --hash <plan_hash>.")
                        expected_hash = plan["plan_hash"]
                    if args.ids:
                        sel_ids = [x.strip() for x in args.ids.split(",") if x.strip()]
                    else:
                        sel_ids = [a["id"] for a in plan.get("actions") or [] if a.get("recommended")]
                    if not sel_ids:
                        out_empty = {"ok": True, "applied": [], "skipped": [], "tx_id": None}
                        print(json.dumps(out_empty, ensure_ascii=False, indent=2) if args.json else "No recommended actions to apply.")
                        return 0
                    res = _ro.apply_optimize_plan(
                        sel_ids,
                        expected_plan_hash=expected_hash,
                        cwd=args.cwd,
                        actor=actor,
                        surface="cli",
                        allow_billing_escalation=(actor == "human_cli" and bool(args.allow_billing_escalation)),
                        depth=depth,
                    )
                    if args.json:
                        print(json.dumps(res, ensure_ascii=False, indent=2))
                    else:
                        print(f"Applied {len(res['applied'])} action(s) (tx_id={res.get('tx_id')}). Undo: offload.py optimize --rollback {res.get('tx_id')}")
                    return 0
            except _ro.OptimizeAuthorityError as exc:
                if args.json:
                    print(json.dumps({"ok": False, "error": "authority_denied", "message": str(exc)}, ensure_ascii=False, indent=2))
                else:
                    print(str(exc), file=sys.stderr)
                return 4
            except _ro.OptimizePlanStaleError as exc:
                if args.json:
                    print(json.dumps({"ok": False, "error": "plan_stale", "message": str(exc)}, ensure_ascii=False, indent=2))
                else:
                    print(str(exc), file=sys.stderr)
                return 4
        if args.cmd == "update":
            if args.disable or args.enable or args.mode or args.plugins_auto is not None or args.snooze or args.clear_snooze:
                enabled_arg = False if args.disable else (True if args.enable else None)
                try:
                    pref_res = _update_check.update_config_prefs(
                        enabled=enabled_arg,
                        mode=args.mode,
                        plugins_auto_update=args.plugins_auto,
                        snooze_version=args.snooze,
                        clear_snooze=args.clear_snooze,
                    )
                except ValueError as exc:
                    raise OffloadPolicyError(str(exc)) from exc
                if args.json:
                    print(json.dumps(pref_res, ensure_ascii=False, indent=2))
                else:
                    print(f"Updated update_check preferences in {pref_res['config_path']}: {pref_res['update_check']}")
                return 0
            if args.apply:
                import auto_upgrade as _auto_upgrade

                apply_res = _auto_upgrade.run_auto_upgrade(
                    state_dir=job_store.STATE_DIR,
                    force=True,
                    include_plugins=False if args.no_plugins else None,
                )
                if args.json:
                    print(json.dumps(apply_res, ensure_ascii=False, indent=2))
                else:
                    st_name = apply_res.get("status")
                    plug_up = list((apply_res.get("plugins") or {}).get("upgraded") or [])
                    plug_suffix = f" + {len(plug_up)} plugin(s)" if plug_up else ""
                    if st_name == "upgraded":
                        if apply_res.get("install_mode") == "plugins":
                            print(f"✨ Upgraded {len(plug_up)} plugin(s)")
                        else:
                            print(
                                f"✨ Upgraded v{apply_res.get('from_version')} → v{apply_res.get('to_version')} "
                                f"({apply_res.get('install_mode')}){plug_suffix}"
                            )
                    elif st_name == "noop":
                        print(f"agent-offload v{apply_res.get('from_version')} is already up to date.")
                    else:
                        print(
                            f"Auto-upgrade {st_name}: {apply_res.get('reason')} "
                            f"(current v{apply_res.get('from_version')})"
                        )
                return 0 if apply_res.get("ok") else 1
            if args.check:
                _update_check.refresh_cache(state_dir=job_store.STATE_DIR)
            st = _update_check.check_update_status(
                state_dir=job_store.STATE_DIR,
                trigger_async=None,
                consume_notice=not args.json,
                lang=lang,
            )
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                line = _update_check.format_update_notice_line(st, lang=lang)
                if line:
                    print(line)
                else:
                    cur = st.get("running_version")
                    latest = st.get("latest_version")
                    mode_str = st.get("mode") or "notify"
                    suffix = f" (latest cached: v{latest})" if latest else ""
                    print(f"agent-offload v{cur} — {st.get('status')} [mode={mode_str}]{suffix}")
            return 0
        if args.cmd == "discover":
            if args.json:
                print(json.dumps({
                    "backends": [b.to_dict() for b in discover_backends()],
                    "scenes": list_scenes_summary(args.cwd),
                }, ensure_ascii=False, indent=2))
            else:
                print(format_discovery(args.cwd, lang=lang))
            return 0
        if args.cmd == "show":
            if args.json:
                print(json.dumps(build_show_payload(args.cwd), ensure_ascii=False, indent=2))
            else:
                upd = _cli_update_status(consume_notice=True)
                notice_line = _update_check.format_update_notice_line(upd, lang=lang) or None
                print(format_show_report(args.cwd, lang=lang, update_notice_line=notice_line))
                import plugin_registry as _pr
                plg_line = _pr.cached_plugin_update_summary_line()
                if plg_line:
                    print(plg_line)
            return 0
        if args.cmd == "trust-repo":
            target_repo = args.path or os.getcwd()
            if args.status:
                rep = list_project_scene_trust_status(target_repo)
                if args.json:
                    print(json.dumps(rep, ensure_ascii=False, indent=2))
                else:
                    print(f"Repo: {rep['repo']}")
                    print(f"  Trusted (SHA-256 matched): {', '.join(rep['trusted_files']) or '(none)'}")
                    if rep["untrusted_or_modified"]:
                        print(f"  Untrusted / modified:      {', '.join(rep['untrusted_or_modified'])}")
                    if rep["missing_pinned"]:
                        print(f"  Missing pinned files:      {', '.join(rep['missing_pinned'])}")
                    if rep["escaped_symlinks"]:
                        print(f"  Blocked escaping symlinks: {', '.join(rep['escaped_symlinks'])}")
                return 0
            if args.revoke:
                rep = untrust_project_repo(target_repo)
                if args.json:
                    print(json.dumps(rep, ensure_ascii=False, indent=2))
                else:
                    msg = "Revoked" if rep["removed"] else "No trust entry found for"
                    print(f"{msg}: {rep['repo']} (config: {rep['config_path']})")
                return 0
            rep = trust_project_repo(target_repo)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(f"Pinned {len(rep['pinned'])} scene(s) for {rep['repo']}:")
                for fname, digest in sorted(rep["pinned"].items()):
                    print(f"  - {fname}  sha256:{digest[:12]}...")
                if rep["skipped_symlinks"]:
                    print(f"  Skipped escaping symlinks: {', '.join(rep['skipped_symlinks'])}")
                print(f"Saved: {rep['config_path']}")
            return 0
        if args.cmd == "init-host":
            import host_compiler as _host_compiler

            if args.print_user_rules:
                if args.host != "cursor":
                    raise OffloadPolicyError("--print-user-rules is only supported for host 'cursor'.")
                if args.uninstall or args.project_rules or args.dry_run:
                    raise OffloadPolicyError("--print-user-rules cannot be combined with --uninstall, --project-rules, or --dry-run.")
                try:
                    rules_text = _host_compiler.render_cursor_user_rules(
                        mode=args.mode,
                        model=args.cheap_model,
                        include_plan=args.include_plan,
                        include_exec=args.include_exec,
                        scene_models=args.scene_model,
                    )
                except ValueError as exc:
                    raise OffloadPolicyError(str(exc)) from exc
                if args.json:
                    print(json.dumps({"host": "cursor", "mode": args.mode, "user_rules": rules_text}, ensure_ascii=False, indent=2))
                else:
                    print(rules_text, end="")
                return 0
            if args.uninstall:
                if args.project_rules or args.dry_run:
                    raise OffloadPolicyError(
                        "--uninstall cannot be combined with --project-rules or --dry-run "
                        "(use `offload.py uninstall --dry-run` to preview uninstall)."
                    )
                rep = _host_compiler.uninstall_host(args.host)
                if args.json:
                    print(json.dumps(rep, ensure_ascii=False, indent=2))
                else:
                    print(
                        f"Uninstalled host-native agents for {rep['host']} "
                        f"({len(rep['removed_files'])} files removed; manifest: {rep['manifest_path']})"
                    )
                return 0
            try:
                rep = _host_compiler.init_host(
                    args.host,
                    mode=args.mode,
                    cheap_model=args.cheap_model,
                    scene_models=args.scene_model,
                    include_plan=args.include_plan,
                    include_exec=args.include_exec,
                    wire_hooks=not args.no_hooks,
                    hook_profile=args.hook_profile,
                    dry_run=args.dry_run,
                    project_rules_dir=args.project_rules,
                )
            except ValueError as exc:
                raise OffloadPolicyError(str(exc)) from exc
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(_host_compiler.format_init_host_report(rep))
            return 0
        if args.cmd == "uninstall":
            import uninstaller as _uninstaller
            from i18n import t as _t

            if not args.dry_run and not args.yes:
                preview = _uninstaller.run_uninstall(
                    hosts=args.host,
                    purge=args.purge,
                    dry_run=True,
                    install_dir=args.install_dir,
                )
                if not sys.stdin.isatty():
                    print(_uninstaller.format_uninstall_report(preview, lang=lang))
                    print(
                        "Refusing non-interactive uninstall without `--yes` (pass `--yes` to apply or `--dry-run` to preview).",
                        file=sys.stderr,
                    )
                    return 2
                print(_uninstaller.format_uninstall_report(preview, lang=lang))
                if not preview["actions"]:
                    return 0
                try:
                    ans = input("Proceed with uninstall? [y/N]: ").strip().lower()
                except EOFError:
                    print(
                        "Refusing non-interactive uninstall without `--yes` (pass `--yes` to apply or `--dry-run` to preview).",
                        file=sys.stderr,
                    )
                    return 2
                if ans not in ("y", "yes"):
                    print(_t("uninstall.cancelled", lang))
                    return 0
            try:
                rep = _uninstaller.run_uninstall(
                    hosts=args.host,
                    purge=args.purge,
                    dry_run=args.dry_run,
                    install_dir=args.install_dir,
                )
            except ValueError as exc:
                raise OffloadPolicyError(str(exc)) from exc
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(_uninstaller.format_uninstall_report(rep, lang=lang))
            return 0
        if args.cmd == "policy":
            import guard_policy as _guard_policy

            if args.policy_action == "show":
                target_cwd = args.cwd or os.getcwd()
                full_pol = _guard_policy.load_guard_policy()
                eff = _guard_policy.resolve_effective_policy(cwd=target_cwd, policy=full_pol)
                payload = {"cwd": os.path.abspath(target_cwd), "effective": eff, "stored": full_pol}
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                else:
                    print(f"Policy file: {eff['policy_path']}")
                    print(
                        f"Effective ({os.path.abspath(target_cwd)}): profile={eff['profile']} "
                        f"dispatch_mode={eff.get('dispatch_mode', 'external')} "
                        f"allow_frontier_subagent={eff['allow_frontier_subagent']} (source={eff['source']})"
                    )
                    if eff["matched_workspace"]:
                        print(f"  Matched workspace: {eff['matched_workspace']}")
                    if eff["exempt_read_globs"]:
                        print(f"  Exempt read globs: {', '.join(eff['exempt_read_globs'])}")
                    if eff["exempt_edit_globs"]:
                        print(f"  Exempt edit globs: {', '.join(eff['exempt_edit_globs'])}")
                    if full_pol["workspaces"]:
                        print(f"Saved workspaces ({len(full_pol['workspaces'])}):")
                        for ws, rule in sorted(full_pol["workspaces"].items()):
                            print(f"  - {ws}: profile={rule['profile']}")
                return 0
            if args.policy_action == "set":
                if (
                    args.profile is None
                    and args.exempt_read is None
                    and args.exempt_edit is None
                    and args.allow_frontier_subagent is None
                    and args.dispatch_mode is None
                    and args.cheap_subagent_models is None
                ):
                    raise OffloadPolicyError(
                        "Specify at least one of --profile, --dispatch-mode, --cheap-subagent-model, "
                        "--exempt-read, --exempt-edit, or --[no-]allow-frontier-subagent."
                    )
                target_ws = None if args.is_default else (args.workspace or os.getcwd())
                rep = _guard_policy.set_workspace_policy(
                    target_ws,
                    profile=args.profile,
                    exempt_read_globs=args.exempt_read,
                    exempt_edit_globs=args.exempt_edit,
                    allow_frontier_subagent=args.allow_frontier_subagent,
                    dispatch_mode=args.dispatch_mode,
                    allowed_cheap_subagent_models=args.cheap_subagent_models,
                    is_default=args.is_default,
                )
                if args.json:
                    print(json.dumps(rep, ensure_ascii=False, indent=2))
                else:
                    who = "default" if args.is_default else rep["workspace"]
                    print(f"Updated guard policy for {who}: profile={rep['rule']['profile']}")
                    print(f"Saved: {rep['policy_path']}")
                return 0
            if args.policy_action == "clear":
                target_ws = None if args.is_default else (args.workspace or os.getcwd())
                rep = _guard_policy.clear_workspace_policy(target_ws, is_default=args.is_default)
                if args.json:
                    print(json.dumps(rep, ensure_ascii=False, indent=2))
                else:
                    who = "default" if args.is_default else rep["workspace"]
                    status = "Cleared" if rep["removed"] else "No policy entry found for"
                    print(f"{status}: {who} (policy: {rep['policy_path']})")
                return 0
        if args.cmd == "setup":
            def _split_pool(values: list[str] | None) -> list[str] | None:
                out: list[str] = []
                for v in values or []:
                    out.extend(p.strip() for p in str(v).split(",") if p.strip())
                return out or None

            rep = run_setup(
                write=args.write,
                smoke=args.smoke,
                default_backend=args.default_backend,
                bind=args.bind,
                timeout=args.timeout,
                brain_model=args.brain,
                worker_pool=_split_pool(args.worker_pool),
                fast_pool=_split_pool(args.fast_pool),
                review_pool=_split_pool(args.review_pool),
                brain_billing=args.brain_billing,
                worker_billing=args.worker_billing,
                probe=args.probe,
                migrate_groups=args.migrate_groups,
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_setup_report(rep, lang=lang))
            if args.interactive:
                run_interactive_setup_wizard(rep, write=True, lang=lang)
                if args.migrate_groups:
                    import role_pool as _rp
                    mig_after = _rp.build_route_group_migration(load_user_config())
                    if mig_after["added"] or mig_after["rewrites"]:
                        save_user_config(mig_after["config"])
            if (args.write or args.interactive) and not getattr(args, "no_default_plugins", False):
                try:
                    import plugin_registry as _pr
                    _pr.reconcile_default_optional_plugins(no_default_plugins=False)
                except Exception:
                    pass
            if args.write and not rep.get("ready") and not rep.get("written"):
                return 2
            if args.smoke and rep.get("smoke") and not rep["smoke"].get("ok"):
                return 1
            return 0
        if args.cmd == "run":
            if args.scene and args.role and args.scene.strip().lower() != args.role.strip().lower():
                raise OffloadPolicyError(
                    f"[CONFIG_ERROR] Conflicting --scene ({args.scene!r}) and --role ({args.role!r}); pass only one."
                )
            effective_scene = args.role or args.scene or "research"
            roles_list: list[str] = []
            for item in args.roles or []:
                roles_list.extend(p.strip() for p in str(item).split(",") if p.strip())
            if args.council or roles_list or args.pack:
                import council as _council
                if not roles_list and not args.pack:
                    norm_scene = effective_scene.strip().lower()
                    if norm_scene not in ("review-diff", "code-reviewer", "builtin/code-reviewer"):
                        raise OffloadPolicyError(
                            "`--council` is only supported with `--scene review-diff` (or pass `--roles` / `--pack`)."
                        )
                cm_list: list[str] = []
                for item in args.council_models or []:
                    cm_list.extend(p.strip() for p in str(item).split(",") if p.strip())
                cres = _council.run_council_review(
                    prompt=args.prompt,
                    cwd=args.cwd,
                    files=args.files,
                    council_models=cm_list or None,
                    roles=roles_list or None,
                    pack=args.pack,
                    thinking=args.thinking,
                    session_id=args.session_id,
                    allow_brain=args.allow_brain,
                    allow_default_model=args.allow_default_model,
                    max_chars=args.max_chars,
                    timeout=args.timeout,
                    force=args.force,
                    handoff_from=args.handoff_from,
                    allow_cross_repo=args.allow_cross_repo,
                )
                upd_seg = _cli_update_status(consume_notice=not args.json).get("receipt_segment")
                import routing_optimizer as _ro
                opt_seg = _ro.maybe_post_run_optimize_and_notice(
                    scenes=[effective_scene],
                    cwd=args.cwd,
                    lang=getattr(args, "lang", None),
                    gray=False,
                    config_error=bool(getattr(cres, "config_error", False)),
                    consume_notice=not args.json,
                    tail_slot_occupied=bool(upd_seg),
                )
                if args.json:
                    payload = cres.to_dict()
                    if opt_seg:
                        payload["optimization_notice"] = opt_seg
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                else:
                    print(cres.format_for_brain(update_notice=(upd_seg or opt_seg), lang=getattr(args, "lang", None)))
                return 0 if cres.ok else 1
            res = run_offload(
                prompt=args.prompt,
                scene=effective_scene,
                cwd=args.cwd,
                backend=args.backend,
                files=args.files,
                web=args.web,
                fff=args.fff,
                allow_read=args.allow_read,
                context_files=args.context_files,
                session_id=args.session_id,
                model=args.model,
                thinking=args.thinking,
                allow_brain=args.allow_brain,
                allow_default_model=args.allow_default_model,
                max_chars=args.max_chars,
                timeout=args.timeout,
                force=args.force,
                handoff_from=args.handoff_from,
                allow_cross_repo=args.allow_cross_repo,
                allow_external=args.allow_external,
                worktree=args.worktree,
                verify_cmd=args.verify_cmd,
                gray=bool(args.gray),
            )
            upd_seg = _cli_update_status(consume_notice=not args.json).get("receipt_segment")
            import routing_optimizer as _ro
            opt_seg = _ro.maybe_post_run_optimize_and_notice(
                scenes=[effective_scene],
                cwd=args.cwd,
                lang=getattr(args, "lang", None),
                gray=bool(args.gray),
                config_error=bool(getattr(res, "config_error", False)),
                consume_notice=not args.json,
                tail_slot_occupied=bool(upd_seg),
            )
            if args.json:
                payload = res.to_dict()
                if opt_seg:
                    payload["optimization_notice"] = opt_seg
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(res.format_for_brain(update_notice=(upd_seg or opt_seg), lang=getattr(args, "lang", None)))
            return 0 if res.ok else 1
        if args.cmd == "batch":
            raw = sys.stdin.read() if args.tasks_json == "-" else pathlib.Path(args.tasks_json).read_text(encoding="utf-8")
            tasks = json.loads(raw)
            items = run_batch(tasks=tasks, default_cwd=args.cwd, max_concurrency=args.max_concurrency)
            upd_seg = _cli_update_status(consume_notice=not args.json).get("receipt_segment")
            import routing_optimizer as _ro
            opt_seg = _ro.maybe_post_run_optimize_and_notice(
                scenes=[str(r.scene or "") for _, r in items],
                cwd=args.cwd,
                lang=getattr(args, "lang", None),
                gray=False,
                config_error=all(bool(getattr(r, "config_error", False)) for _, r in items),
                consume_notice=not args.json,
                tail_slot_occupied=bool(upd_seg),
            )
            if args.json:
                print(json.dumps({lbl: r.to_dict() for lbl, r in items}, ensure_ascii=False, indent=2))
            else:
                print(format_batch_for_brain(items, update_notice=(upd_seg or opt_seg), lang=getattr(args, "lang", None)))
            return 0 if all(r.ok for _, r in items) else 1
        if args.cmd == "stats":
            win = "today" if args.today else ("7d" if args.last_7d else "all")
            detected_hook_profile: str | None = None
            try:
                import host_compiler as _hc

                manifest = _hc.load_native_manifest()
                hosts_map = manifest.get("hosts") if isinstance(manifest, dict) else None
                if isinstance(hosts_map, dict) and hosts_map:
                    profiles = {
                        str(h.get("hook_profile") or "").strip().lower()
                        for h in hosts_map.values()
                        if isinstance(h, dict) and str(h.get("hook_profile") or "").strip()
                    }
                    if profiles == {"subagent-only"}:
                        detected_hook_profile = "subagent-only"
                    elif "full" in profiles:
                        detected_hook_profile = "full"
            except Exception:
                pass
            summary = compute_stats(
                resolve_audit_path(job_store.STATE_DIR),
                window=win,
                user_config=load_user_config(),
                breakdown=bool(args.breakdown),
                hook_profile=detected_hook_profile,
                state_dir=job_store.STATE_DIR,
            )
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            else:
                print(format_stats_report(summary, lang=lang, breakdown=bool(args.breakdown)))
                notice_line = _update_check.format_update_notice_line(_cli_update_status(consume_notice=True), lang=lang)
                if notice_line:
                    print("\n" + notice_line)
            return 0
        if args.cmd == "doctor":
            import doctor as _doctor
            rep = _doctor.run_doctor(cwd=args.cwd, mcp_self_test=not args.no_mcp, timeout=args.timeout)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                _cli_update_status()
                print(_doctor.format_doctor_report(rep, lang=lang))
            return 0 if rep.get("ok") else 1
        if args.cmd == "budget":
            import budget as _budget
            bpath = _budget.resolve_budget_path(job_store.STATE_DIR)
            if args.reset:
                res_info = _budget.reset_budget(
                    scope=args.reset, session_key=args.session_id, cwd=args.cwd or os.getcwd(), budget_path=bpath
                )
                if args.json:
                    print(json.dumps(res_info, ensure_ascii=False, indent=2))
                else:
                    from i18n import t as _t

                    print(_t("budget.reset", lang, scope=res_info["scope"], path=res_info["budget_path"]))
                return 0
            summary = _budget.get_budget_summary(
                load_user_config(), session_key=args.session_id, cwd=args.cwd or os.getcwd(), budget_path=bpath
            )
            print(_budget.format_budget_report(summary, as_json=args.json, lang=lang))
            return 0
        if args.cmd == "serve":
            import peer_offload as _po

            allowed_sc = tuple(s.strip().lower() for s in str(args.allow_scene or "").split(",") if s.strip())
            srv = _po.create_peer_server(
                run_offload_fn=run_offload,
                host=args.host,
                port=args.port,
                lan=bool(args.lan),
                tls_cert=args.tls_cert,
                tls_key=args.tls_key,
                allow_insecure_lan=bool(args.allow_insecure_lan),
                allowed_scenes=allowed_sc,
                allow_l2_patch=bool(args.allow_l2_patch),
                local_backend=args.backend,
                max_daily_runs=int(args.max_daily_runs),
                max_rpm=int(args.max_rpm),
                peers_file=pathlib.Path(args.peers_file).expanduser() if args.peers_file else None,
            )
            b_host, b_port = srv.server_address[:2]
            scheme = "https" if args.tls_cert else "http"
            print(
                f"agent-offload peer server listening on {scheme}://{b_host}:{b_port} "
                f"(scenes={','.join(allowed_sc)}, l2_patch={bool(args.allow_l2_patch)}; Ctrl+C to stop)",
                flush=True,
            )
            try:
                srv.serve_forever()
            except KeyboardInterrupt:
                print("\nPeer server stopped.", flush=True)
            finally:
                srv.server_close()
            return 0
        if args.cmd == "ui":
            import ui as _ui

            if args.idle_minutes is not None:
                _ui.update_ui_prefs(idle_shutdown_min=args.idle_minutes)
            act = getattr(args, "ui_action", "start") or "start"
            if act == "status":
                st = _ui.probe_dashboard_daemon()
                prefs = _ui.get_ui_prefs()
                out = {**st, "auto_start": prefs["auto_start"], "idle_shutdown_min": prefs["idle_shutdown_min"]}
                if args.json:
                    print(json.dumps(out, ensure_ascii=False, indent=2))
                elif out.get("running"):
                    print(f"agent-offload local dashboard: running (pid={out['pid']}, auto_start={out['auto_start']}, idle_shutdown_min={out['idle_shutdown_min']})\n{out['url']}")
                else:
                    print(f"agent-offload local dashboard: stopped (auto_start={out['auto_start']}, idle_shutdown_min={out['idle_shutdown_min']})")
                return 0
            if act == "stop":
                res = _ui.stop_dashboard_daemon()
                if args.json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                else:
                    print("agent-offload local dashboard stopped." if res.get("was_running") else "agent-offload local dashboard is not running.")
                return 0
            if act == "off":
                _ui.update_ui_prefs(auto_start=False)
                res = _ui.stop_dashboard_daemon()
                out = {"ok": True, "auto_start": False, **res}
                if args.json:
                    print(json.dumps(out, ensure_ascii=False, indent=2))
                else:
                    print("agent-offload local dashboard auto-start disabled and service stopped.")
                return 0
            if act == "rotate-key":
                res = _ui.rotate_dashboard_web_key()
                if args.json:
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                elif res.get("ok"):
                    print("agent-offload remote Web Key rotated; all previous remote sessions have been invalidated.")
                    if res.get("mobile_url"):
                        print(f"Fresh 5-min mobile bootstrap link: {res['mobile_url']}")
                else:
                    print(f"Failed to rotate Web Key: {res.get('error', 'unknown')}", file=sys.stderr)
                    return 1
                return 0
            if act == "on":
                _ui.update_ui_prefs(auto_start=True)
            lan_flag = bool(getattr(args, "lan", False))
            tls_cert = getattr(args, "tls_cert", None)
            tls_key = getattr(args, "tls_key", None)
            public_url = getattr(args, "public_url", None)
            trust_proxy = bool(getattr(args, "trust_proxy", False))
            allow_hosts = tuple(getattr(args, "allow_host", None) or ())
            if lan_flag and not tls_cert and not str(public_url or os.environ.get("AGENT_OFFLOAD_WEB_URL", "")).strip().lower().startswith("https://"):
                if not args.json and not getattr(args, "daemon_child", False):
                    print(
                        "WARNING: --lan enabled without --tls-cert or HTTPS --public-url; LAN traffic will use plaintext HTTP (remote auth & Tier L1 locks remain enforced).",
                        file=sys.stderr,
                    )
            if args.foreground:
                port_use = args.port if args.port is not None else _ui.get_ui_prefs()["port"]
                return _ui.serve_dashboard(
                    host=args.host,
                    port=port_use,
                    open_browser=not args.no_open,
                    cwd=args.cwd,
                    write_daemon_state=bool(getattr(args, "daemon_child", False)),
                    lan=lan_flag,
                    tls_cert=tls_cert,
                    tls_key=tls_key,
                    public_url=public_url,
                    trust_proxy=trust_proxy,
                    allow_hosts=allow_hosts,
                )
            st = _ui.ensure_dashboard_running(
                host=args.host,
                port=args.port,
                cwd=args.cwd,
                force=True,
                wait_ready=True,
                lan=lan_flag,
                tls_cert=tls_cert,
                tls_key=tls_key,
                public_url=public_url,
                trust_proxy=trust_proxy,
                allow_hosts=allow_hosts,
            )
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            elif st.get("running") and st.get("url"):
                mode_note = " (LAN/Remote Guarded)" if (st.get("lan") or st.get("public_url")) else ""
                print(f"agent-offload dashboard{mode_note} running at {st['url']} (pid={st.get('pid')}; stop with `offload.py ui stop` or `offload.py ui off`)")
                if st.get("mobile_url"):
                    print(f"Mobile bootstrap link (valid 5 min): {st['mobile_url']}")
                if not args.no_open:
                    try:
                        import webbrowser as _wb

                        _wb.open(st["url"])
                    except Exception:
                        pass
            else:
                print(f"Failed to start local dashboard: {st.get('error', 'unknown')}", file=sys.stderr)
                return 1
            return 0
        if args.cmd in ("start", "status", "result", "cancel", "resume", "_job-worker"):
            if args.cmd == "start":
                if args.scene and args.role and args.scene.strip().lower() != args.role.strip().lower():
                    raise OffloadPolicyError(
                        f"[CONFIG_ERROR] Conflicting --scene ({args.scene!r}) and --role ({args.role!r}); pass only one."
                    )
                start_scene = args.role or args.scene or "research"
                info = jobs.start_job(
                    prompt=args.prompt, scene=start_scene, cwd=args.cwd, backend=args.backend,
                    files=args.files, web=args.web, fff=args.fff, allow_read=args.allow_read,
                    context_files=args.context_files, session_id=args.session_id, model=args.model,
                    thinking=args.thinking, allow_brain=args.allow_brain,
                    allow_default_model=args.allow_default_model, max_chars=args.max_chars,
                    timeout=args.timeout, force=args.force,
                    handoff_from=args.handoff_from, allow_cross_repo=args.allow_cross_repo,
                    allow_external=args.allow_external, worktree=args.worktree,
                    verify_cmd=args.verify_cmd,
                )
                print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else f"job {info['job_id']} started (pid {info['pid']})")
                return 0
            if args.cmd == "status":
                view = jobs.job_status(args.job_id)
                print(json.dumps(view, ensure_ascii=False, indent=2) if args.json else jobs.format_status(view))
                return 0
            if args.cmd == "result":
                payload = jobs.job_result(args.job_id)
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                else:
                    print(jobs.format_result(payload))
                    notice_line = _update_check.format_update_notice_line(_cli_update_status(consume_notice=True), lang=lang)
                    if notice_line:
                        print("\n" + notice_line)
                return 0 if payload.get("ready") else 3
            if args.cmd == "cancel":
                if getattr(args, "stale", False):
                    res = jobs.dismiss_stale_jobs()
                    print(
                        json.dumps(res, ensure_ascii=False, indent=2)
                        if args.json
                        else f"Dismissed {res['count']} stale needs_input job(s)."
                    )
                    return 0
                if not args.job_id:
                    raise OffloadPolicyError("Provide a job_id or pass --stale.")
                view = jobs.cancel_job(args.job_id)
                print(json.dumps(view, ensure_ascii=False, indent=2) if args.json else jobs.format_status(view))
                return 0
            if args.cmd == "resume":
                info = jobs.resume_job(
                    args.job_id,
                    user_input=args.input,
                    confirmed=bool(args.confirmed),
                    caller="cli",
                )
                print(
                    json.dumps(info, ensure_ascii=False, indent=2)
                    if args.json
                    else f"job {info['job_id']} resumed from {info.get('parent_job_id') or args.job_id} (pid {info['pid']})"
                )
                return 0
            jobs.execute_job(args.job_id)
            return 0
    except (OffloadPolicyError, jobs.JobError) as exc:
        print(f"[POLICY_ERROR] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    import platform_io as _platform_io

    _platform_io.configure_utf8_stdio()
    raise SystemExit(_cli())
