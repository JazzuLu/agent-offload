#!/usr/bin/env python3
"""Core multi-backend, scene-driven offloading runner engine for agent-offload (#38).

Design:
- Pluggable backends (`pi`, `opencode`, `kimi`, `claude`, `codex`, `custom`) with
  auto-discovery and zero hardcoded private routes.
- Markdown-defined scenes (`scenes/*.md` + project `.agent-offload/scenes/*.md`):
  research, exec, fast, independent-plan, review-diff, fact-check, or custom.
- Deterministic safety floor:
  * Runtime guard extension (path sandbox, read-only bash, wrap-up gate on Pi)
  * Hard model allowlist / forbidden frontier-model guard + thinking-cliff protection
  * Process-group kill on timeout + dirty git tree check on write timeouts
  * First-class `[NEEDS_BRAIN_DECISION]` escalation & anti-loop circuit breaker (flock)
  * Short-TTL (1h auto-GC) `resume_id` for warm-cache follow-up without breaking fresh-by-default
  * Cache read/write hit rate + mid-thinking timeout diagnostics + private 0700/0600 logs
  * Parallel write overlap hard-block across files, parent/child dirs, and undeclared cwds
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import inspect
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backends import (  # noqa: E402
    BackendInfo,
    NON_LISTABLE_HINTS,
    build_backend_command,
    classify_config_error,
    default_state_root,
    discover_backends,
    generate_mcp_snippets,
    get_forbidden_models,
    is_forbidden_model,
    load_user_config,
    parse_generic_output,
    resolve_backend,
    resolve_transport_dispatch,
    save_user_config,
    scan_all_backends,
    user_config_path,
)
from acp_client import (  # noqa: E402
    AcpPolicyError,
    call_acp_backend,
    check_acp_budget_and_control_gate,
    resolve_acp_agent,
)
from api_client import (  # noqa: E402
    API_INLINE_MAX_BYTES,
    ApiPolicyError,
    call_api_backend,
    is_refusal_stop_reason,
    is_sensitive_path,
    is_truncation_stop_reason,
    redact_secrets,
)
from audit import (  # noqa: E402
    append_audit_event,
    build_guardrail_event,
    build_run_event,
    classify_policy_error_reason,
    compute_stats,
    format_stats_report,
    resolve_audit_path,
)
from scenes import (  # noqa: E402
    SceneSpec,
    get_scene,
    list_project_scene_trust_status,
    list_scenes_summary,
    trust_project_repo,
    untrust_project_repo,
)
from role_pool import (  # noqa: E402
    apply_role_pool_to_config,
    build_setup_choices,
    classify_outage_error,
    get_role_pool,
    role_for_scene,
    run_interactive_setup_wizard,
)
from snapshot import (  # noqa: E402
    WALK_MAX_FILES,
    check_target_files_dirty,
    create_isolated_worktree,
    diff_workspace_snapshots,
    git_dirty_summary,
    git_toplevel,
    hash_small_file,
    remove_isolated_worktree,
    run_verify_cmd,
    snapshot_git_state,
    snapshot_workspace,
)

import platform_io  # noqa: E402
import job_store  # noqa: E402
from job_store import (  # noqa: E402
    OffloadCancelledError,
    OffloadPolicyError,
    PLUGIN_ROOT,
    _atomic_write_json,
    _ensure_private_dir,
)
import setup_wizard as _setup_wizard  # noqa: E402
from setup_wizard import (  # noqa: E402
    OFFLOAD_CLI_SCRIPT,
    _parse_bind_specs,
    format_setup_report,
    format_show_report,
)
from stream_parser import (  # noqa: E402
    DEFAULT_STALL_REPEAT_FAIL_THRESHOLD,
    DEFAULT_STALL_ZERO_PROGRESS_THRESHOLD,
    InRunStallMonitor,
    LOG_MAX_FILES,
    LOG_RETENTION_DAYS,
    PARTIAL_HARVEST_MIN_CHARS,
    STALL_MARKER,
    TOOL_BATCH_BUFFER_SEC,
    _StreamHarvester,
    _apply_stop_reason_status,
    _compute_wrapup_budget,
    _decode_stream,
    _extract_text_blocks,
    _extract_tool_calls,
    _fmt_k,
    _gc_old_logs,
    _prepare_cli_prompt,
    _run_subprocess_pgkill,
    _save_log,
    detect_headless_mcp_block,
    resolve_observed_model,
    _write_trace_card,
    build_mid_thinking_diagnostic,
    normalize_stall_error,
    parse_pi_ndjson,
    truncate_output,
)
from worktree import (  # noqa: E402
    GIT_HASH_MAX_BYTES,
    GIT_HASH_MAX_FILES,
    _diff_git_state,
    _git_dirty_summary,
    _hash_small_file,
    _internal_offload_paths,
    _snapshot_git_state,
    dirty_target_files_warning,
    finalize_ephemeral_worktree_on_success,
    resolve_safe_workspace_file,
    setup_ephemeral_worktree,
    validate_write_only_flags,
)

SESSION_RETENTION_SECONDS = 3600
SESSION_MAX_FILES = 50
ROUNDS_TTL_SECONDS = 7200
ROUNDS_MAX_ENTRIES = 500

DEFAULT_TIMEOUTS = {"read": 150, "write": 150, "fast": 60}
BREAKER_TTL_SECONDS = 1800
BREAKER_FAILURE_THRESHOLD = 2


def _resolve_scene_default_timeout(
    scene_spec: Any,
    *,
    user_config: dict[str, Any] | None = None,
    candidate: dict[str, Any] | None = None,
) -> int:
    from scenes import resolve_scene_default_timeout as _r
    base = _r(scene_spec, DEFAULT_TIMEOUTS)
    if user_config is None and candidate is None:
        return base
    import routing_slos as _rslo
    sc_name = str(getattr(scene_spec, "name", "") or "research")
    return _rslo.resolve_scene_budget_sec(sc_name, user_config=user_config, group_def=candidate)


def _should_respect_cooldown(user_cfg: dict[str, Any] | None) -> bool:
    import role_pool as _rp
    return _rp.should_respect_cooldown(user_cfg)




@dataclass
class OffloadResult:
    ok: bool
    scene: str
    access: str
    backend: str
    model: str
    thinking: str
    text: str
    duration_ms: int = 0
    turns: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    cost_from_provider: bool | None = None
    cost_status: str = ""
    shielded_tokens: int | None = None
    est_saved_usd: float | None = 0.0
    brain_billing: str = "api"
    worker_billing: str = "api"
    low_roi: bool = False
    stop_reason: str | None = None
    turn_durations_ms: list[int] = field(default_factory=list)
    session_id: str | None = None
    resume_id: str | None = None
    dirty_tree: str | None = None
    truncated: bool = False
    log_path: str | None = None
    trace_path: str | None = None
    circuit_breaker_tripped: bool = False
    stall_detected: bool = False
    needs_brain_decision: bool = False
    config_error: bool = False
    read_only_violation: bool = False
    partial: bool = False
    timed_out: bool = False
    after_note: str = ""
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    fallback_from: str | None = None
    fallback_to: str | None = None
    fallback_reason: str | None = None
    handoff_from: str | None = None
    unverified_paths: list[str] = field(default_factory=list)
    proxy_masking_notes: list[str] = field(default_factory=list)
    round_num: int = 0
    worktree_path: str | None = None
    run_id: str = ""
    score: float | None = None
    score_delta: float | None = None
    tune_hint: str = ""
    demoted_tag: str = ""
    escalated_tag: str = ""
    resolved_model: str | None = None
    resolved_model_observable: bool | None = None
    flagship_leak_detected: bool = False
    headless_mcp_blocked: bool = False
    group_id: str | None = None
    capability_band: str | None = None
    is_gray: bool = False
    demoted_primary_key: str | None = None
    is_canary_run: bool = False
    base_url: str | None = None
    exit_code: int | None = None
    verified_citations: int = 0
    structured_review: bool = False
    touched_files: list[str] = field(default_factory=list)
    repo_root: str | None = None
    lang_hint: str = ""
    hygiene_disposition: dict[str, Any] | None = None
    input_request: dict[str, Any] | None = None
    checkpoint_token: str | None = None
    remote_session_id: str | None = None

    def format_for_brain(
        self,
        *,
        update_notice: str | None = None,
        include_receipt: bool = True,
        lang: str | None = None,
    ) -> str:
        parts: list[str] = []
        if self.circuit_breaker_tripped:
            parts.append("[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]")
        elif self.flagship_leak_detected:
            parts.append("[FLAGSHIP_LEAK_DETECTED]")
        elif self.stall_detected:
            if STALL_MARKER not in (self.text or ""):
                parts.append(STALL_MARKER)
        elif self.read_only_violation:
            parts.append("[READ_ONLY_VIOLATION]")
        elif self.headless_mcp_blocked:
            parts.append(f"[HEADLESS_MCP_BLOCKED] {self.error or 'headless_mcp_permission_blocked'}")
        elif self.config_error:
            parts.append(f"[CONFIG_ERROR: {self.error or 'config_error'}]")
        elif self.needs_brain_decision:
            parts.append("[NEEDS_BRAIN_DECISION: WORKER_ESCALATED]")
        elif self.partial:
            parts.append(f"[PARTIAL_BRIEF: {self.error or 'timeout'} — harvested from stream, unverified]")
        elif not self.ok:
            parts.append(f"[OFFLOAD_WORKER_ERROR: {self.error or 'unknown error'}]")

        for w in self.warnings:
            parts.append(f"[WARNING] {w}")

        if self.text:
            parts.append(self.text.strip())

        if self.truncated and self.log_path:
            parts.append(f"\n[TRUNCATED: full output saved to {self.log_path}]")
        elif self.truncated:
            parts.append(
                f"\n[TRUNCATED: output reached stop_reason={self.stop_reason or 'limit'}]"
            )
        elif not self.ok and self.log_path:
            parts.append(f"\n[RAW_LOG: {self.log_path}]")

        if self.ok and self.after_note and not self.circuit_breaker_tripped:
            parts.append(f"\n[AFTER] {self.after_note}")

        if self.unverified_paths:
            shown = "; ".join(self.unverified_paths[:5])
            more = f" (+{len(self.unverified_paths) - 5} more)" if len(self.unverified_paths) > 5 else ""
            parts.append(f"[UNVERIFIED_PATH] Cited [VERIFIED] path(s) failed local check: {shown}{more}")

        if self.proxy_masking_notes:
            notes = "; ".join(self.proxy_masking_notes[:3])
            parts.append(
                f"[PROXY_MASKING_DETECTED] {notes}. Read primary files directly to verify names/URLs/details."
            )

        if self.session_id:
            sess = self.session_id
        elif self.resume_id:
            sess = f"fresh(resume={self.resume_id})"
        else:
            sess = "ephemeral"

        total_in = self.input_tokens + self.cache_read_tokens + self.cache_write_tokens
        tok_in = _fmt_k(total_in)
        tok_out = _fmt_k(self.output_tokens)
        if self.cache_read_tokens > 0 or self.cache_write_tokens > 0:
            hit_pct = int(round(100.0 * self.cache_read_tokens / max(1, total_in)))
            tok_part = (
                f"tok={tok_in}/{tok_out} "
                f"(cache={hit_pct}% r:{_fmt_k(self.cache_read_tokens)} w:{_fmt_k(self.cache_write_tokens)})"
            )
        else:
            tok_part = f"tok={tok_in}/{tok_out}"

        sec = self.duration_ms / 1000.0
        trace_part = f" | trace={self.trace_path}" if self.trace_path else ""
        if self.needs_brain_decision:
            status_part = " | status=escalated"
        elif self.partial:
            status_part = " | status=partial"
        elif is_refusal_stop_reason(self.stop_reason):
            status_part = " | status=refused"
        elif self.truncated:
            status_part = " | status=truncated"
        else:
            status_part = ""
        cost_part = f" | ${self.cost_usd:.4f}" if self.cost_usd > 0 else ""
        shielded_part = (
            f" | shielded≈{_fmt_k(self.shielded_tokens)} tok"
            if (self.shielded_tokens is not None and self.shielded_tokens > 0)
            else ""
        )
        model_label = f"{self.model}:{self.thinking}" if self.model else f"default:{self.thinking}"
        run_part = f" | run={self.run_id}" if self.run_id else ""
        footer = (
            f"[offload:{self.scene} | backend={self.backend} | model={model_label} | {sec:.1f}s | "
            f"turns={self.turns} | tools={self.tool_calls} | {tok_part}{shielded_part}{cost_part}{status_part} | "
            f"session={sess}{run_part}{trace_part}]"
        )
        parts.append(footer)
        if self.handoff_from:
            parts.append(f"[HANDOFF_FROM: {self.handoff_from}]")
        if self.worktree_path:
            parts.append(
                f"[WORKTREE: {self.worktree_path} | inspect: git -C {self.worktree_path} diff | "
                f"cleanup: git worktree remove --force {self.worktree_path}]"
            )
        if self.fallback_from and self.fallback_to:
            parts.append(f"[FALLBACK: {self.fallback_from} -> {self.fallback_to}]")
        if include_receipt:
            target_model = f"{self.model}:{self.thinking}" if self.model else f"default:{self.thinking}"
            target = f"{self.backend}/{target_model}"
            status_note = ""
            if self.stall_detected:
                status_note = "stall_escalated"
            elif self.needs_brain_decision:
                status_note = "escalated"
            elif self.partial:
                status_note = "partial"
            elif not self.ok:
                status_note = "failed"
            elif self.low_roi:
                status_note = "low_roi"
            from i18n import get_receipt_config
            sample_txt = f"{self.lang_hint}\n{(self.text or '')[:400]}"
            rec_cfg = get_receipt_config(load_user_config(), cli_lang=lang, sample_text=sample_txt)
            fb_tag = (
                f"[FALLBACK: {self.fallback_from} -> {self.fallback_to}"
                f"{f' ({self.fallback_reason})' if self.fallback_reason else ''}]"
                if (self.fallback_from and self.fallback_to)
                else ""
            )
            import session_hygiene as _sh
            _rlang = str(rec_cfg["resolved_lang"])
            _sess_tag = _sh.format_hygiene_receipt_segment(self.hygiene_disposition, lang=_rlang)
            parts.append(
                format_ao_receipt(
                    1,
                    [target],
                    duration_ms=self.duration_ms,
                    shielded_tokens=self.shielded_tokens or 0,
                    cost_usd=self.cost_usd,
                    cost_status=self.cost_status,
                    label="worker",
                    status_note=status_note,
                    update_notice=update_notice,
                    brain_billing=self.brain_billing,
                    worker_billing=self.worker_billing,
                    style=str(rec_cfg["style"]),
                    mode=str(rec_cfg["mode"]),
                    lang=_rlang,
                    scene=self.scene,
                    score=(self.score if rec_cfg.get("show_score", True) else None),
                    score_delta=(self.score_delta if rec_cfg.get("show_score", True) else None),
                    tune_hint=self.tune_hint,
                    fallback_tag=fb_tag,
                    demoted_tag=self.demoted_tag,
                    escalated_tag=self.escalated_tag,
                    redact_targets=bool(rec_cfg["redact_targets"]),
                    capability_band=("exec" if self.access == "write" else ("fast" if self.scene == "fast" else "read")),
                    run_id=self.run_id,
                    session_tag=_sess_tag,
                )
            )
            _h_notice = _sh.format_hygiene_notice(self.hygiene_disposition, lang=_rlang)
            if _h_notice:
                parts.append(_h_notice)
        return "\n".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "scene": self.scene,
            "access": self.access,
            "backend": self.backend,
            "model": self.model,
            "thinking": self.thinking,
            "text": self.text,
            "duration_ms": self.duration_ms,
            "turns": self.turns,
            "tool_calls": self.tool_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cost_usd": self.cost_usd,
            "shielded_tokens": self.shielded_tokens,
            "est_saved_usd": self.est_saved_usd,
            "brain_billing": self.brain_billing,
            "worker_billing": self.worker_billing,
            "low_roi": self.low_roi,
            "run_id": self.run_id,
            "stop_reason": self.stop_reason,
            "turn_durations_ms": self.turn_durations_ms,
            "session_id": self.session_id,
            "resume_id": self.resume_id,
            "hygiene_disposition": self.hygiene_disposition,
            "dirty_tree": self.dirty_tree,
            "truncated": self.truncated,
            "log_path": self.log_path,
            "trace_path": self.trace_path,
            "circuit_breaker_tripped": self.circuit_breaker_tripped,
            "stall_detected": self.stall_detected,
            "needs_brain_decision": self.needs_brain_decision,
            "config_error": self.config_error,
            "read_only_violation": self.read_only_violation,
            "partial": self.partial,
            "timed_out": self.timed_out,
            "after_note": self.after_note,
            "error": self.error,
            "warnings": self.warnings,
            "fallback_from": self.fallback_from,
            "fallback_to": self.fallback_to,
            "fallback_reason": self.fallback_reason,
            "handoff_from": self.handoff_from,
            "proxy_masking_notes": self.proxy_masking_notes,
            "worktree_path": self.worktree_path,
        }


def _sanitize_session_id(session_id: str | None) -> str | None:
    if not session_id:
        return None
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "-", session_id.strip())
    return cleaned[:64] if cleaned else None


def resolve_model_and_thinking(
    scene: SceneSpec,
    backend: BackendInfo,
    *,
    model_override: str | None = None,
    thinking_override: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
) -> tuple[str | None, str]:
    from backends import resolve_model_and_thinking as _resolve_mt

    try:
        return _resolve_mt(
            scene.tier,
            scene.default_thinking,
            backend,
            model_override=model_override,
            thinking_override=thinking_override,
            allow_brain=allow_brain,
            allow_default_model=allow_default_model,
            offload_cli_script=str(OFFLOAD_CLI_SCRIPT),
            is_forbidden_fn=is_forbidden_model,
            user_config_path_fn=user_config_path,
        )
    except ValueError as exc:
        raise OffloadPolicyError(str(exc)) from exc


def _task_fingerprint(scene: str, backend: str, cwd: str, prompt: str, session_id: str | None) -> str:
    norm = re.sub(r"\s+", " ", prompt.strip().lower())
    raw = f"{scene}|{backend}|{os.path.realpath(cwd)}|{session_id or ''}|{norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _error_signature(error: str | None, text: str) -> str:
    basis = f"{error or ''}|{(text or '')[:240]}"
    norm = re.sub(r"\b\d+\b", "N", re.sub(r"\s+", " ", basis.strip().lower()))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _breaker_path() -> pathlib.Path:
    _ensure_private_dir(job_store.STATE_DIR)
    return job_store.STATE_DIR / "breaker.json"


@contextlib.contextmanager
def _breaker_lock():
    _ensure_private_dir(job_store.STATE_DIR)
    with platform_io.file_lock(job_store.STATE_DIR / "breaker.lock", fail_open=True):
        yield


def _load_breaker_state() -> dict[str, Any]:
    path = _breaker_path()
    if not path.exists():
        return {"entries": {}, "exec_cwd_failures": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        now = time.time()
        entries = {
            k: v for k, v in data.get("entries", {}).items()
            if now - float(v.get("updated_at", 0)) < BREAKER_TTL_SECONDS
        }
        exec_cwd = {
            k: v for k, v in data.get("exec_cwd_failures", {}).items()
            if isinstance(v, dict) and now - float(v.get("updated_at", 0)) < 600
        }
        out: dict[str, Any] = {"entries": entries, "exec_cwd_failures": exec_cwd}
        for ts_key in ("last_exec_failure_at", "last_research_failure_at"):
            val = float(data.get(ts_key) or 0)
            if val > 0 and now - val <= 600:
                out[ts_key] = val
        return out
    except Exception:
        return {"entries": {}, "exec_cwd_failures": {}}


def _save_breaker_state(state: dict[str, Any]) -> None:
    _atomic_write_json(_breaker_path(), state)


def _rounds_path() -> pathlib.Path:
    _ensure_private_dir(job_store.STATE_DIR)
    return job_store.STATE_DIR / "rounds.json"


def _session_index_path() -> pathlib.Path:
    _ensure_private_dir(job_store.STATE_DIR)
    return job_store.STATE_DIR / "session-index.json"


def _round_key(scene_name: str, work_dir: str, session_id: str | None) -> str:
    if session_id:
        return f"scene:{scene_name}|sess:{session_id}"
    return f"scene:{scene_name}|cwd:{os.path.realpath(work_dir)}"


def _load_pruned_entries(path: pathlib.Path, ttl_seconds: int, max_entries: int) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = data.get("entries", {}) if isinstance(data, dict) else {}
        if not isinstance(raw, dict):
            return {}
        now = time.time()
        kept = {
            k: v for k, v in raw.items()
            if isinstance(v, dict) and now - float(v.get("updated_at", v.get("created_at", 0))) < ttl_seconds
        }
        if len(kept) > max_entries:
            ranked = sorted(
                kept.items(),
                key=lambda kv: float(kv[1].get("updated_at", kv[1].get("created_at", 0))),
                reverse=True,
            )
            kept = dict(ranked[:max_entries])
        return kept
    except Exception:
        return {}


def peek_round_count(key: str) -> int:
    """Read the current non-expired round counter without mutating rounds.json."""
    with _breaker_lock():
        entries = _load_pruned_entries(_rounds_path(), ROUNDS_TTL_SECONDS, ROUNDS_MAX_ENTRIES)
        rec = entries.get(key) or {}
        try:
            return int(rec.get("count", 0))
        except (TypeError, ValueError):
            return 0


def check_and_increment_round(key: str, max_rounds: int, *, force: bool = False) -> tuple[bool, int]:
    """Atomically check & increment scene round counter under cross-process lock."""
    with _breaker_lock():
        path = _rounds_path()
        entries = _load_pruned_entries(path, ROUNDS_TTL_SECONDS, ROUNDS_MAX_ENTRIES)
        now = time.time()
        if force:
            entries[key] = {"count": 1, "first_at": now, "updated_at": now}
            _atomic_write_json(path, {"entries": entries})
            return True, 1
        rec = entries.get(key) or {}
        cur = int(rec.get("count", 0))
        if cur >= max_rounds:
            return False, cur
        new_count = cur + 1
        entries[key] = {
            "count": new_count,
            "first_at": float(rec.get("first_at") or now),
            "updated_at": now,
        }
        _atomic_write_json(path, {"entries": entries})
        return True, new_count


def decrement_round(key: str) -> None:
    """Roll back an incremented round when a run fails pre-execution with config_error."""
    with _breaker_lock():
        path = _rounds_path()
        entries = _load_pruned_entries(path, ROUNDS_TTL_SECONDS, ROUNDS_MAX_ENTRIES)
        rec = entries.get(key)
        if not rec:
            return
        cur = int(rec.get("count", 0))
        if cur <= 1:
            entries.pop(key, None)
        else:
            rec["count"] = cur - 1
            rec["updated_at"] = time.time()
            entries[key] = rec
        _atomic_write_json(path, {"entries": entries})


def record_session_backend(session_id: str, backend_name: str, cwd: str) -> None:
    key = _sanitize_session_id(session_id)
    if not key:
        return
    with _breaker_lock():
        path = _session_index_path()
        entries = _load_pruned_entries(path, SESSION_RETENTION_SECONDS, max(SESSION_MAX_FILES * 4, 200))
        now = time.time()
        entries[key] = {
            "backend": backend_name,
            "cwd": os.path.realpath(cwd),
            "created_at": float((entries.get(key) or {}).get("created_at") or now),
            "updated_at": now,
        }
        _atomic_write_json(path, {"entries": entries})


def lookup_session_backend(session_id: str) -> dict[str, Any] | None:
    key = _sanitize_session_id(session_id)
    if not key:
        return None
    with _breaker_lock():
        path = _session_index_path()
        entries = _load_pruned_entries(path, SESSION_RETENTION_SECONDS, max(SESSION_MAX_FILES * 4, 200))
        rec = entries.get(key)
        return dict(rec) if isinstance(rec, dict) else None


def check_circuit_breaker(fp: str, session_key: str | None) -> dict[str, Any] | None:
    with _breaker_lock():
        state = _load_breaker_state()
        for key in [k for k in (fp, session_key) if k]:
            rec = state["entries"].get(key)
            if rec and int(rec.get("failures", 0)) >= BREAKER_FAILURE_THRESHOLD:
                return rec
        return None


def record_breaker_outcome(
    fp: str,
    session_key: str | None,
    ok: bool,
    err_sig: str | None = None,
    err_msg: str | None = None,
    log_path: str | None = None,
    *,
    access: str = "read",
    cwd: str | None = None,
) -> int:
    with _breaker_lock():
        state = _load_breaker_state()
        entries = state["entries"]
        exec_cwd = state.setdefault("exec_cwd_failures", {})
        now = time.time()
        keys = [k for k in (fp, session_key) if k]
        cwd_key = os.path.realpath(cwd) if cwd else None
        recent_cwd_failures = 0

        if ok:
            for k in keys:
                entries.pop(k, None)
            if access == "write":
                if cwd_key:
                    exec_cwd.pop(cwd_key, None)
                if not exec_cwd:
                    state.pop("last_exec_failure_at", None)
            else:
                state.pop("last_research_failure_at", None)
        else:
            for k in keys:
                prev = entries.get(k, {})
                failures = int(prev.get("failures", 0)) + 1 if (k == fp or prev.get("last_error_sig") == err_sig) else 1
                entries[k] = {
                    "failures": failures,
                    "last_error_sig": err_sig,
                    "last_error": (err_msg or "")[:300],
                    "log_path": log_path,
                    "updated_at": now,
                }
            if access == "write":
                state["last_exec_failure_at"] = now
                if cwd_key:
                    prev_cwd = exec_cwd.get(cwd_key, {})
                    recent_cwd_failures = int(prev_cwd.get("count", 0)) + 1
                    exec_cwd[cwd_key] = {
                        "count": recent_cwd_failures,
                        "last_error": (err_msg or "")[:300],
                        "updated_at": now,
                    }
            else:
                state["last_research_failure_at"] = now
        _save_breaker_state(state)
        return recent_cwd_failures


def _gc_old_sessions() -> None:
    job_store.gc_old_sessions(
        job_store.SESSION_DIR,
        retention_seconds=SESSION_RETENTION_SECONDS,
        max_files=SESSION_MAX_FILES,
    )


def _ready_fallback_backends(exclude: str) -> list[str]:
    ready: list[str] = []
    for b in discover_backends():
        if not b.available or b.name == exclude:
            continue
        if b.default_worker_model or b.default_fast_model or b.name == "custom":
            ready.append(b.name)
    return ready


def _record_audit_safe(event: dict[str, Any]) -> None:
    try:
        append_audit_event(event, audit_path=resolve_audit_path(job_store.STATE_DIR))
    except Exception:
        pass


def _record_budget_safe(
    event: dict[str, Any],
    *,
    session_key: str | None = None,
    cwd: str | None = None,
    reservation_id: str | None = None,
) -> None:
    try:
        import budget as _budget
        _budget.record_event_budget_safe(
            event,
            state_dir=job_store.STATE_DIR,
            session_key=_sanitize_session_id(session_key),
            cwd=cwd,
            reservation_id=reservation_id,
            config=load_user_config(),
        )
    except Exception:
        pass


_API_NEVER_INLINE_SCENES: frozenset[str] = frozenset({
    "review-diff",
    "check-plan",
    "fact-check",
    "independent-plan",
    "exec",
})


def verify_cited_paths(text: str, cwd: str) -> list[str]:
    from snapshot import verify_cited_paths as _v
    return _v(text, cwd)


def _collect_local_source_samples(
    text: str, cwd: str, files: list[str] | None = None, *, max_files: int = 12, max_bytes: int = 200_000
) -> list[str]:
    from snapshot import _collect_local_source_samples as _impl
    return _impl(text, cwd, files=files, max_files=max_files, max_bytes=max_bytes)


def detect_proxy_masking_artifacts(text: str, cwd: str, files: list[str] | None = None) -> list[str]:
    from snapshot import detect_proxy_masking_artifacts as _impl
    return _impl(text, cwd, files=files)


def _check_api_tool_requirement(scene_spec: SceneSpec, files: list[str] | None, work_dir: str) -> None:
    from api_client import validate_api_tool_requirement

    err = validate_api_tool_requirement(
        scene_spec.name, bool(scene_spec.requires_tools), files, work_dir,
        never_inline_scenes=_API_NEVER_INLINE_SCENES, is_sensitive_fn=is_sensitive_path,
    )
    if err:
        raise OffloadPolicyError(err)


def _normalize_explicit_backend(raw: str | None) -> str | None:
    """Resolve explicit plugin backends ('plugin:<id>') to their canonical backend name."""
    if raw is None or not str(raw).strip() or str(raw).strip().lower() == "auto":
        return raw
    try:
        resolved = resolve_transport_dispatch(str(raw))
    except ValueError as exc:
        raise OffloadPolicyError(str(exc)) from exc
    return resolved["backend"]


def run_offload(
    prompt: str,
    *,
    scene: str = "research",
    cwd: str | None = None,
    backend: str | None = None,
    files: list[str] | None = None,
    web: bool = False,
    fff: bool | None = None,
    allow_read: bool = False,
    context_files: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
    max_chars: int | None = None,
    timeout: int | None = None,
    force: bool = False,
    handoff_from: str | None = None,
    allow_cross_repo: bool = False,
    allow_external: bool = False,
    worktree: bool = False,
    verify_cmd: str | None = None,
    gray: bool = False,
    extra_warnings: list[str] | None = None,
    _skip_read_only_git_check: bool = False,
    _skip_scoped_write_git_check: bool = False,
    _other_write_scopes: list[str] | None = None,
    _skip_round_check: bool = False,
    _round_num: int | None = None,
    _in_batch: bool = False,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    _capture_stream: list[str] | None = None,
    cancel_event: threading.Event | None = None,
    _route_group_def: dict[str, Any] | None = None,
    remote_session_id: str | None = None,
    resume_payload: dict[str, Any] | None = None,
) -> OffloadResult:
    resolved_handoff_id: str | None = None
    effective_prompt = prompt
    platform_io.touch_last_offload_marker(cwd=cwd, state_dir=job_store.STATE_DIR)

    user_cfg = load_user_config()
    role = role_for_scene(scene, user_cfg)
    try:
        resolved_scene_access = get_scene(scene, cwd=cwd).access
    except Exception:
        resolved_scene_access = "write" if (scene or "").strip().lower() == "exec" else "read"

    candidates: list[dict[str, Any]] = []
    demoted_tag = ""
    backend = _normalize_explicit_backend(backend)
    if not (model or "").strip():
        pool = get_role_pool(role, user_cfg)
        if pool:
            explicit_backend = str(backend or "").strip().lower()
            if explicit_backend and explicit_backend != "auto":
                filtered = [
                    e
                    for e in pool
                    if str(e.get("backend") or "").strip().lower() == explicit_backend
                ]
                min_needed = 2
                if len(filtered) < min_needed and role == "review_pool":
                    worker_pool = get_role_pool("worker", user_cfg)
                    filtered = [
                        e
                        for e in worker_pool
                        if str(e.get("backend") or "").strip().lower() == explicit_backend
                    ]
            else:
                filtered = list(pool)
                min_needed = 1
            if len(filtered) >= min_needed:
                # Never escalate to a flagship model as a "cheap" fallback.
                safe_filtered = [e for e in filtered if not is_forbidden_model(e["model"])[0]]
                import role_pool as _rp
                try:
                    req_tools = bool(get_scene(scene, cwd=cwd).requires_tools)
                except Exception:
                    req_tools = (scene or "").strip().lower() != "fast"
                candidates, _skipped_fb, demoted_tag = _rp.select_fallback_candidates(
                    safe_filtered,
                    scene=scene,
                    requires_tools=req_tools,
                    state_dir=job_store.STATE_DIR,
                    user_config=user_cfg,
                    respect_cooldown=_should_respect_cooldown(user_cfg),
                )
                # Keep primary-only on write scenes unless pre-mutation check confirms clean workspace.
                if resolved_scene_access == "write" and candidates:
                    candidates = candidates[:1]
                if timeout is None and candidates:
                    try:
                        timeout = _resolve_scene_default_timeout(
                            get_scene(scene, cwd=cwd),
                            user_config=user_cfg,
                            candidate=candidates[0],
                        )
                    except Exception:
                        pass

    budget_res: dict[str, Any] = {"id": None, "path": None}
    completed_try = False
    call_kwargs: dict[str, Any] = {
        "scene": scene,
        "cwd": cwd,
        "files": files,
        "web": web,
        "fff": fff,
        "allow_read": allow_read,
        "context_files": context_files,
        "session_id": session_id,
        "thinking": thinking,
        "allow_brain": allow_brain,
        "allow_default_model": allow_default_model,
        "allow_external": allow_external,
        "worktree": worktree,
        "verify_cmd": verify_cmd,
        "max_chars": max_chars,
        "timeout": timeout,
        "force": force,
        "extra_warnings": extra_warnings,
        "_skip_read_only_git_check": _skip_read_only_git_check,
        "_skip_scoped_write_git_check": _skip_scoped_write_git_check,
        "_other_write_scopes": _other_write_scopes,
        "_skip_round_check": _skip_round_check,
        "_round_num": _round_num,
        "on_progress": on_progress,
        "_capture_stream": _capture_stream,
    }
    if cancel_event is not None:
        call_kwargs["cancel_event"] = cancel_event
    if remote_session_id is not None:
        call_kwargs["remote_session_id"] = remote_session_id
    if resume_payload is not None:
        call_kwargs["resume_payload"] = resume_payload
    # Pass shared reservation holder only when using the real _run_offload_impl (keeps test mocks simple).
    _use_budget_holder = _run_offload_impl is _REAL_RUN_OFFLOAD_IMPL
    if _use_budget_holder:
        call_kwargs["_budget_res"] = budget_res
        if _in_batch:
            call_kwargs["_in_batch"] = True
    try:
        if handoff_from and str(handoff_from).strip():
            import handoff as _handoff
            try:
                capsule = _handoff.resolve_handoff_capsule(
                    str(handoff_from).strip(),
                    target_cwd=cwd,
                    allow_cross_repo=bool(allow_cross_repo),
                )
            except _handoff.HandoffError as exc:
                raise OffloadPolicyError(f"Invalid handoff_from: {exc}") from exc
            resolved_handoff_id = capsule["job_id"]
            effective_prompt = _handoff.inject_handoff_capsule(prompt, capsule)

        if candidates:
            res: OffloadResult | None = None
            primary_label = ""
            first_outage_reason: str | None = None
            prior_cost_usd = 0.0
            prior_input_tokens = 0
            prior_output_tokens = 0
            prior_cache_read = 0
            prior_cache_write = 0
            last_round_num: int | None = _round_num
            import role_pool as _rp
            failed_cand_for_gw: dict[str, Any] | None = None
            dem_prim_key = str(candidates[0].get("_demoted_primary_key") or "") or None
            for idx, cand in enumerate(candidates):
                if failed_cand_for_gw is not None and _rp.should_skip_same_gateway(failed_cand_for_gw, cand, user_config=user_cfg):
                    continue
                attempt_kwargs = dict(call_kwargs)
                if _use_budget_holder:
                    attempt_kwargs["_fallback_idx"] = idx
                    if cand.get("kind") == "route_group":
                        attempt_kwargs["_route_group_def"] = cand
                if idx > 0:
                    # Do not double-count max_rounds when retrying an external outage on a backup model.
                    attempt_kwargs["_skip_round_check"] = True
                    if last_round_num is not None:
                        attempt_kwargs["_round_num"] = last_round_num
                try:
                    res = _run_offload_impl(
                        effective_prompt,
                        backend=cand["backend"],
                        model=cand["model"],
                        **attempt_kwargs,
                    )
                except OffloadPolicyError:
                    raise
                except RuntimeError as exc:
                    outage = classify_outage_error(str(exc))
                    if outage:
                        try:
                            import routing_scores as _rs
                            _rs.record_run_outcome(
                                {"ok": False, "outcome": "failed", "error": str(exc), "turns": 0},
                                target_key=_rp.candidate_target_key(cand),
                                scene=scene,
                                gray=gray,
                                is_canary_run=bool(cand.get("_is_canary_run")),
                                state_dir=job_store.STATE_DIR,
                                user_config=user_cfg,
                            )
                        except Exception:
                            pass
                        if idx < len(candidates) - 1:
                            failed_cand_for_gw = cand
                            if idx == 0:
                                primary_label = f"{cand['backend']}:{cand['model']}"
                            first_outage_reason = first_outage_reason or outage
                            continue
                    raise
                if res is None:  # pragma: no cover - defensive
                    continue
                if cand.get("kind") == "route_group" or cand.get("group_id"):
                    res.group_id = str(cand.get("group_id") or "") or None
                if cand.get("capability_band"):
                    res.capability_band = str(cand.get("capability_band"))
                if cand.get("base_url"):
                    res.base_url = str(cand.get("base_url"))
                if demoted_tag and idx == 0:
                    res.demoted_tag = demoted_tag
                if dem_prim_key and _rp.candidate_target_key(cand) != dem_prim_key:
                    res.demoted_primary_key = dem_prim_key
                if cand.get("_is_canary_run"):
                    res.is_canary_run = True
                if res.round_num > 0:
                    last_round_num = res.round_num
                # Snapshot raw attempt spend BEFORE mutating res.* with cumulative prior_* totals below.
                attempt_cost = float(res.cost_usd or 0.0)
                attempt_in = int(res.input_tokens or 0)
                attempt_out = int(res.output_tokens or 0)
                attempt_cr = int(res.cache_read_tokens or 0)
                attempt_cw = int(res.cache_write_tokens or 0)
                if idx > 0:
                    res.fallback_from = primary_label
                    res.fallback_to = f"{cand['backend']}:{cand['model']}"
                    res.fallback_reason = first_outage_reason
                    # Preserve cumulative cost & token spend from failed primary outage attempts.
                    res.cost_usd = round((res.cost_usd or 0.0) + prior_cost_usd, 6)
                    res.input_tokens = (res.input_tokens or 0) + prior_input_tokens
                    res.output_tokens = (res.output_tokens or 0) + prior_output_tokens
                    res.cache_read_tokens = (res.cache_read_tokens or 0) + prior_cache_read
                    res.cache_write_tokens = (res.cache_write_tokens or 0) + prior_cache_write
                if res.ok or idx == len(candidates) - 1:
                    break
                # Never classify outage from arbitrary worker prose (`res.text`); inspect `res.error` only.
                outage = classify_outage_error(
                    res.error,
                    timed_out=res.timed_out,
                    config_error=res.config_error,
                    read_only_violation=res.read_only_violation,
                    circuit_breaker_tripped=res.circuit_breaker_tripped,
                    flagship_leak_detected=res.flagship_leak_detected,
                    stall_detected=res.stall_detected,
                    turns=res.turns,
                    total_tokens=(res.input_tokens or 0) + (res.output_tokens or 0),
                    exit_code=res.exit_code,
                )
                if outage is None:
                    # Not an outage: do not fall back, return this result as-is.
                    break
                failed_cand_for_gw = cand
                try:
                    import routing_scores as _rs
                    _rs.record_run_outcome(
                        {"ok": False, "outcome": "failed", "error": res.error or outage, "turns": res.turns},
                        target_key=_rp.candidate_target_key(cand),
                        scene=scene,
                        gray=gray,
                        is_canary_run=bool(cand.get("_is_canary_run")),
                        state_dir=job_store.STATE_DIR,
                        user_config=user_cfg,
                    )
                except Exception:
                    pass
                prior_cost_usd += float(attempt_cost or 0.0)
                prior_input_tokens += int(attempt_in or 0)
                prior_output_tokens += int(attempt_out or 0)
                prior_cache_read += int(attempt_cr or 0)
                prior_cache_write += int(attempt_cw or 0)
                if idx == 0:
                    primary_label = f"{cand['backend']}:{cand['model']}"
                first_outage_reason = first_outage_reason or outage
            if res is None:  # pragma: no cover - defensive
                raise RuntimeError("No offload candidate produced a result")
        else:
            matched_rg = (
                dict(_route_group_def)
                if (
                    isinstance(_route_group_def, dict)
                    and _route_group_def.get("kind") == "route_group"
                    and str(_route_group_def.get("backend") or "").strip().lower()
                    == str(backend or "").strip().lower()
                    and str(_route_group_def.get("model") or "").strip() == str(model or "").strip()
                )
                else None
            )
            if matched_rg is not None:
                call_kwargs["_route_group_def"] = matched_rg
            res = _run_offload_impl(effective_prompt, backend=backend, model=model, **call_kwargs)
            if matched_rg is not None:
                if matched_rg.get("group_id"):
                    res.group_id = str(matched_rg.get("group_id") or "") or None
                if matched_rg.get("capability_band"):
                    res.capability_band = str(matched_rg.get("capability_band"))
                if matched_rg.get("base_url"):
                    res.base_url = str(matched_rg.get("base_url"))
        completed_try = True
    except OffloadPolicyError as exc:
        _record_audit_safe(
            build_guardrail_event(
                reason=classify_policy_error_reason(str(exc)),
                scene=scene,
                backend=str(backend or ""),
                model=str(model or ""),
                message=str(exc),
                cwd=cwd,
            )
        )
        raise
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit, OffloadCancelledError)):
            cancel_evt = build_run_event(
                scene=scene,
                access=resolved_scene_access,
                backend=str(backend or ""),
                model=str(model or ""),
                thinking=str(thinking or ""),
                ok=False,
                partial=False,
                timed_out=False,
                needs_brain_decision=False,
                config_error=False,
                read_only_violation=False,
                circuit_breaker_tripped=False,
                error="stopped",
                duration_ms=0,
                turns=0,
                tool_calls=0,
                input_tokens=0,
                output_tokens=0,
                cache_read_tokens=0,
                cache_write_tokens=0,
                worker_cost_usd=0.0,
                returned_text="",
                cwd=cwd,
                user_config=load_user_config(),
                session_key=session_id,
            )
            _record_audit_safe(cancel_evt)
            _record_budget_safe(cancel_evt, session_key=session_id, cwd=cwd)
        raise
    finally:
        if budget_res["id"] and not completed_try:
            try:
                import budget as _budget
                _budget.release_budget_reservation(budget_res["id"], budget_path=budget_res["path"])
            except Exception:
                pass
            budget_res["id"] = None
    if resolved_handoff_id:
        res.handoff_from = resolved_handoff_id
    if gray:
        res.is_gray = True
    if not res.lang_hint and prompt:
        res.lang_hint = prompt[:400]
    evt = build_run_event(
        scene=res.scene,
        access=res.access,
        backend=res.backend,
        model=res.model,
        thinking=res.thinking,
        ok=res.ok,
        partial=res.partial,
        timed_out=res.timed_out,
        needs_brain_decision=res.needs_brain_decision,
        config_error=res.config_error,
        read_only_violation=res.read_only_violation,
        circuit_breaker_tripped=res.circuit_breaker_tripped,
        stall_detected=res.stall_detected,
        error=res.error,
        duration_ms=res.duration_ms,
        turns=res.turns,
        tool_calls=res.tool_calls,
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
        cache_read_tokens=res.cache_read_tokens,
        cache_write_tokens=res.cache_write_tokens,
        worker_cost_usd=res.cost_usd,
        returned_text=res.text,
        cwd=cwd,
        user_config=load_user_config(),
        fallback_from=res.fallback_from,
        fallback_to=res.fallback_to,
        fallback_reason=res.fallback_reason,
        handoff_from=res.handoff_from,
        session_key=session_id or res.session_id,
        group_id=res.group_id,
        resolved_model=res.resolved_model,
        resolved_model_observable=res.resolved_model_observable,
        cost_from_provider=res.cost_from_provider,
        reasoning_tokens=res.reasoning_tokens,
        is_gray=res.is_gray,
        state_dir=job_store.STATE_DIR,
    )
    res.shielded_tokens = evt["shielded_tokens"]
    res.est_saved_usd = evt["est_saved_usd"]
    res.cost_status = str(evt.get("cost_status") or "")
    res.brain_billing = evt["brain_billing"]
    res.worker_billing = evt["worker_billing"]
    res.low_roi = evt["low_roi"]
    res.run_id = str(evt.get("run_id") or "")
    evt["verified_citations"] = int(res.verified_citations or 0)
    evt["structured_review"] = bool(res.structured_review)
    evt["unverified_paths"] = list(res.unverified_paths or [])
    evt["proxy_masking_notes"] = list(res.proxy_masking_notes or [])
    try:
        evt["scene_timeout_sec"] = int(timeout or _resolve_scene_default_timeout(get_scene(res.scene, cwd=cwd)))
    except Exception:
        evt["scene_timeout_sec"] = int(timeout or DEFAULT_TIMEOUTS.get("fast" if (res.scene or "").strip().lower() == "fast" else res.access, DEFAULT_TIMEOUTS["read"]))
    if res.headless_mcp_blocked:
        evt["headless_mcp_blocked"] = True
        evt["guardrail_reason"] = "headless_mcp_permission_blocked"
    if res.base_url:
        evt["base_url"] = res.base_url
    if res.resolved_model and is_forbidden_model(res.resolved_model)[0]:
        res.ok = False
        res.flagship_leak_detected = True
        res.error = f"[FLAGSHIP_LEAK_DETECTED] Resolved upstream model {res.resolved_model!r} is forbidden."
        evt["flagship_leak_detected"] = True
        evt["outcome"] = "flagship_leak_detected"
        evt["guardrail_reason"] = "flagship_leak_detected"
    _record_audit_safe(evt)
    _record_budget_safe(evt, session_key=session_id, cwd=cwd, reservation_id=budget_res["id"])
    platform_io.touch_last_offload_marker(cwd=cwd, state_dir=job_store.STATE_DIR)
    try:
        import routing_scores as _rs
        _rs.fold_and_record_result(res, evt, state_dir=job_store.STATE_DIR, user_config=user_cfg)
    except Exception:
        pass
    try:
        import session_hygiene as _sh
        res.hygiene_disposition = _sh.finalize_result_safe(
            res, prompt=prompt, session_id=session_id, cwd=cwd, user_config=user_cfg, state_root=job_store.STATE_DIR
        )
    except Exception:
        pass
    budget_res["id"] = None
    return res


def _run_offload_impl(
    prompt: str,
    *,
    scene: str = "research",
    cwd: str | None = None,
    backend: str | None = None,
    files: list[str] | None = None,
    web: bool = False,
    fff: bool | None = None,
    allow_read: bool = False,
    context_files: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
    allow_external: bool = False,
    worktree: bool = False,
    verify_cmd: str | None = None,
    max_chars: int | None = None,
    timeout: int | None = None,
    force: bool = False,
    extra_warnings: list[str] | None = None,
    _skip_read_only_git_check: bool = False,
    _skip_scoped_write_git_check: bool = False,
    _other_write_scopes: list[str] | None = None,
    _skip_round_check: bool = False,
    _round_num: int | None = None,
    _in_batch: bool = False,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    _capture_stream: list[str] | None = None,
    cancel_event: threading.Event | None = None,
    _budget_res: dict[str, Any] | None = None,
    _fallback_idx: int = 0,
    _route_group_def: dict[str, Any] | None = None,
    remote_session_id: str | None = None,
    resume_payload: dict[str, Any] | None = None,
) -> OffloadResult:
    wt_holder: dict[str, Any] = {"info": None, "keep": False}
    warm_holder: dict[str, Any] = {}
    owns_budget = _budget_res is None
    budget_holder = _budget_res if _budget_res is not None else {"id": None, "path": None}
    try:
        return _run_offload_impl_body(
            prompt,
            scene=scene,
            cwd=cwd,
            backend=backend,
            files=files,
            web=web,
            fff=fff,
            allow_read=allow_read,
            context_files=context_files,
            session_id=session_id,
            model=model,
            thinking=thinking,
            allow_brain=allow_brain,
            allow_default_model=allow_default_model,
            allow_external=allow_external,
            worktree=worktree,
            verify_cmd=verify_cmd,
            max_chars=max_chars,
            timeout=timeout,
            force=force,
            extra_warnings=extra_warnings,
            _skip_read_only_git_check=_skip_read_only_git_check,
            _skip_scoped_write_git_check=_skip_scoped_write_git_check,
            _other_write_scopes=_other_write_scopes,
            _skip_round_check=_skip_round_check,
            _round_num=_round_num,
            _in_batch=_in_batch,
            on_progress=on_progress,
            _capture_stream=_capture_stream,
            cancel_event=cancel_event,
            _wt_holder=wt_holder,
            _budget_res=budget_holder,
            _fallback_idx=_fallback_idx,
            _route_group_def=_route_group_def,
            _warm_holder=warm_holder,
            remote_session_id=remote_session_id,
            resume_payload=resume_payload,
        )
    finally:
        if warm_holder.get("lease_id"):
            import prompt_cache as _pc
            _pc.finalize_warm_holder(warm_holder, state_dir=job_store.STATE_DIR)
        if wt_holder["info"] is not None and not wt_holder["keep"]:
            remove_isolated_worktree(wt_holder["info"])
        if owns_budget and budget_holder["id"]:
            try:
                import budget as _budget
                _budget.release_budget_reservation(budget_holder["id"], budget_path=budget_holder["path"])
            except Exception:
                pass
            budget_holder["id"] = None


_REAL_RUN_OFFLOAD_IMPL = _run_offload_impl


def _run_offload_impl_body(
    prompt: str,
    *,
    scene: str = "research",
    cwd: str | None = None,
    backend: str | None = None,
    files: list[str] | None = None,
    web: bool = False,
    fff: bool | None = None,
    allow_read: bool = False,
    context_files: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
    allow_external: bool = False,
    worktree: bool = False,
    verify_cmd: str | None = None,
    max_chars: int | None = None,
    timeout: int | None = None,
    force: bool = False,
    extra_warnings: list[str] | None = None,
    _skip_read_only_git_check: bool = False,
    _skip_scoped_write_git_check: bool = False,
    _other_write_scopes: list[str] | None = None,
    _skip_round_check: bool = False,
    _round_num: int | None = None,
    _in_batch: bool = False,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    _capture_stream: list[str] | None = None,
    cancel_event: threading.Event | None = None,
    _wt_holder: dict[str, Any] | None = None,
    _budget_res: dict[str, Any] | None = None,
    _fallback_idx: int = 0,
    _route_group_def: dict[str, Any] | None = None,
    _warm_holder: dict[str, Any] | None = None,
    remote_session_id: str | None = None,
    resume_payload: dict[str, Any] | None = None,
) -> OffloadResult:
    if int(os.environ.get("AGENT_OFFLOAD_DEPTH", "0")) >= 1:
        raise OffloadPolicyError("Nested offload invocation blocked (depth >= 1).")

    if not prompt or not prompt.strip():
        raise OffloadPolicyError("Prompt must be non-empty.")

    work_dir = os.path.abspath(cwd or os.getcwd())
    if not os.path.isdir(work_dir):
        raise OffloadPolicyError(f"Working directory does not exist: {work_dir}")

    try:
        scene_spec = get_scene(scene, cwd=work_dir)
    except ValueError as exc:
        raise OffloadPolicyError(str(exc)) from exc

    clean_verify_cmd = validate_write_only_flags(
        scene_name=scene_spec.name,
        access=scene_spec.access,
        worktree=worktree,
        verify_cmd=verify_cmd,
    )

    import budget as _budget
    import trust as _trust

    trust_eval = _trust.evaluate_pre_run_trust(
        scene_name=scene_spec.name,
        trust=scene_spec.trust,
        access=scene_spec.access,
        files=files,
        cwd=work_dir,
        web=web,
        allow_external=allow_external,
    )
    if not trust_eval["allowed"]:
        raise OffloadPolicyError(str(trust_eval["error"]))
    web = bool(trust_eval["effective_web"])
    declared_scope: list[str] = list(trust_eval["declared_files"])
    policy_warnings: list[str] = list(trust_eval["warnings"])

    dirty_warn = dirty_target_files_warning(
        work_dir=work_dir,
        worktree=worktree,
        trust=scene_spec.trust,
        declared_scope=declared_scope,
    )
    if dirty_warn:
        policy_warnings.append(dirty_warn)

    bpath = _budget.resolve_budget_path(job_store.STATE_DIR)
    if not (_budget_res is not None and _budget_res.get("id")):
        budget_check = _budget.reserve_budget(
            load_user_config(),
            session_key=_sanitize_session_id(session_id),
            cwd=work_dir,
            budget_path=bpath,
            ttl_sec=max(300.0, float(timeout or 150) + 60.0),
        )
        if not budget_check["allowed"]:
            raise OffloadPolicyError(str(budget_check["hard_block_reason"]))
        if _budget_res is not None and budget_check.get("reservation_id"):
            _budget_res["id"] = budget_check["reservation_id"]
            _budget_res["path"] = bpath
        policy_warnings.extend(budget_check["warnings"])

    import plugin_dispatch as _pd
    try:
        rpc_target = _pd.resolve_stdio_rpc_target(backend)
    except ValueError as exc:
        raise OffloadPolicyError(str(exc)) from exc
    if rpc_target is not None:
        try:
            rpc_out = _pd.dispatch_stdio_rpc(
                rpc_target,
                prompt=prompt.strip(),
                scene_name=scene_spec.name,
                scene_access=scene_spec.access,
                cwd=work_dir,
                allow_external=allow_external,
                target_alias=(model or "default"),
                timeout_sec=float(timeout or 180),
                remote_session_id=remote_session_id,
                resume_payload=resume_payload,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
        except ValueError as exc:
            raise OffloadPolicyError(str(exc)) from exc
        return OffloadResult(
            ok=bool(rpc_out.get("ok")),
            scene=scene_spec.name,
            access=scene_spec.access,
            backend=rpc_target["backend"],
            model=model or "default",
            thinking=thinking or "medium",
            text=str(rpc_out.get("text") or ""),
            duration_ms=int(rpc_out.get("duration_ms") or 0),
            needs_brain_decision=bool(rpc_out.get("needs_input")),
            config_error=bool(rpc_out.get("config_error")),
            timed_out=bool(rpc_out.get("timed_out")),
            error=rpc_out.get("error"),
            warnings=policy_warnings + list(extra_warnings or []) + list(rpc_out.get("warnings") or []),
            input_request=rpc_out.get("input_request"),
            checkpoint_token=rpc_out.get("checkpoint_token"),
            remote_session_id=rpc_out.get("remote_session_id"),
        )

    try:
        backend_info = resolve_backend(_normalize_explicit_backend(backend) or scene_spec.preferred_backend)
    except (ValueError, RuntimeError) as exc:
        raise OffloadPolicyError(str(exc)) from exc

    resolved_model, resolved_thinking = resolve_model_and_thinking(
        scene_spec,
        backend_info,
        model_override=model,
        thinking_override=thinking,
        allow_brain=allow_brain,
        allow_default_model=allow_default_model,
    )
    if backend_info.name == "api" and scene_spec.access == "write":
        raise OffloadPolicyError(
            f"Backend 'api' is read-only/pure-text and cannot execute write scene '{scene_spec.name}'. "
            "Use a tool-capable CLI backend (pi, opencode, claude, codex)."
        )
    if backend_info.name == "api":
        _check_api_tool_requirement(scene_spec, files, work_dir)
    if backend_info.name == "gemini" and scene_spec.access == "write":
        raise OffloadPolicyError(
            f"Backend 'gemini' headless write requires --yolo which bypasses safety guardrails; "
            f"cannot execute write scene '{scene_spec.name}'. Use pi, opencode, claude, or codex for write scenes."
        )
    has_hard_budget = _budget.has_hard_budget_cap(_budget.load_budget_limits(load_user_config()))
    if backend_info.name == "acp":
        acp_cfg = load_user_config()
        acp_spec, _acp_exe = resolve_acp_agent(user_config=acp_cfg)
        if acp_spec is not None:
            try:
                check_acp_budget_and_control_gate(
                    acp_spec,
                    model=resolved_model,
                    has_hard_budget=has_hard_budget,
                    user_config=acp_cfg,
                )
            except AcpPolicyError as exc:
                raise OffloadPolicyError(str(exc)) from exc
    clean_session = _sanitize_session_id(session_id)
    if clean_session:
        if not backend_info.supports_resume:
            raise OffloadPolicyError(
                f"Backend '{backend_info.name}' does not support session resume (session_id={clean_session!r}). "
                "Omit session_id or choose a resumable backend."
            )
        owner = lookup_session_backend(clean_session)
        if owner and owner.get("backend") and owner["backend"] != backend_info.name:
            raise OffloadPolicyError(
                f"Session {clean_session!r} belongs to backend '{owner['backend']}', "
                f"cannot resume on '{backend_info.name}'. "
                f"Pass --backend {owner['backend']} or omit session_id for a fresh session."
            )

    default_to = _resolve_scene_default_timeout(scene_spec)
    effective_timeout = int(timeout or default_to)
    effective_max_chars = int(max_chars or scene_spec.max_chars)

    fp = _task_fingerprint(scene_spec.name, backend_info.name, work_dir, prompt, clean_session)
    session_key = f"sess:{clean_session}" if clean_session else None

    if not force:
        tripped = check_circuit_breaker(fp, session_key)
        if tripped:
            msg = (
                f"Circuit breaker tripped after {tripped['failures']} recent failures on this task/session.\n"
                f"Last error: {tripped.get('last_error') or 'unknown'}\n"
                "Action required: Inspect the root cause as Brain before retrying or redesigning (pass force=true only after changing strategy)."
            )
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend=backend_info.name,
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=msg,
                session_id=clean_session,
                log_path=tripped.get("log_path"),
                circuit_breaker_tripped=True,
                error="circuit_breaker_tripped",
            )

    round_key: str | None = None
    active_round = int(_round_num) if _round_num and _round_num >= 1 else 1
    if scene_spec.max_rounds > 0:
        rk = _round_key(scene_spec.name, work_dir, clean_session)
        if not _skip_round_check:
            round_key = rk
            allowed_round, cur_round = check_and_increment_round(round_key, scene_spec.max_rounds, force=force)
            active_round = cur_round
            if not allowed_round:
                msg = (
                    f"[MAX_ROUNDS_EXCEEDED] Scene '{scene_spec.name}' reached its hard round limit "
                    f"({cur_round}/{scene_spec.max_rounds}) for this session/repo.\n"
                    "Action required: Brain must decide/merge/stop rather than looping further "
                    "(pass force=true only to explicitly start a fresh round cycle)."
                )
                return OffloadResult(
                    ok=False,
                    scene=scene_spec.name,
                    access=scene_spec.access,
                    backend=backend_info.name,
                    model=resolved_model or "default",
                    thinking=resolved_thinking,
                    text=msg,
                    session_id=clean_session,
                    needs_brain_decision=True,
                    error="max_rounds_exceeded",
                )
        elif _round_num is None:
            active_round = max(1, peek_round_count(rk))

    import prompt_cache as _pc
    _user_cfg_pc = load_user_config()
    _trust_txt = (
        _trust.format_trust_prompt_constraint(scene_spec.trust, declared_scope)
        if (scene_spec.tier != "fast" or scene_spec.trust in ("scoped-write", "external"))
        else ""
    )
    sys_prompt, final_prompt, _warm_info = _pc.prepare_warm_prompt(
        state_dir=job_store.STATE_DIR, scene_name=scene_spec.name, scene_tier=scene_spec.tier,
        scene_prompt=scene_spec.prompt, round2_prompt=scene_spec.round2_prompt,
        base_prompt=prompt.strip(), trust_txt=_trust_txt, work_dir=work_dir,
        backend_name=backend_info.name, backend_binary=backend_info.binary,
        supports_resume=backend_info.supports_resume, model=resolved_model or "default",
        thinking=resolved_thinking, clean_session=clean_session, active_round=active_round,
        effective_timeout=effective_timeout, files=files, worktree=worktree, in_batch=_in_batch,
        fallback_idx=_fallback_idx, route_group_def=_route_group_def, user_config=_user_cfg_pc,
        warm_holder=_warm_holder,
    )
    effective_resume_id: str | None = clean_session or _warm_info.get("session_id")
    if backend_info.name == "pi":
        if effective_resume_id or scene_spec.tier != "fast":
            _ensure_private_dir(job_store.SESSION_DIR)
            _gc_old_sessions()
        if not effective_resume_id and scene_spec.tier != "fast":
            effective_resume_id = f"{scene_spec.name[0]}-{uuid.uuid4().hex[:8]}"
    at_files: list[str] = []
    warnings: list[str] = list(extra_warnings or []) + policy_warnings

    if backend_info.name in ("api", "remote"):
        try:
            if backend_info.name == "remote":
                import peer_offload as _po
                api_res = _po.dispatch_remote_peer(
                    backend=backend, resolved_model=resolved_model, scene=scene_spec.name, access=scene_spec.access,
                    prompt=prompt.strip(), cwd=work_dir, files=files, max_chars=effective_max_chars,
                    timeout=effective_timeout, user_config=_user_cfg_pc,
                )
            else:
                api_res = call_api_backend(
                    sys_prompt=sys_prompt, user_prompt=final_prompt, model=resolved_model or "",
                    cwd=work_dir, files=files, max_chars=effective_max_chars, timeout=effective_timeout,
                    user_config=_user_cfg_pc, prompt_cache_key=_pc.compute_prompt_cache_key(work_dir, scene_spec.name),
                )
        except Exception as exc:
            if type(exc).__name__ not in ("ApiPolicyError", "PeerOffloadError"):
                raise
            if round_key:
                decrement_round(round_key)
            raise OffloadPolicyError(str(exc)) from exc

        warnings.extend(api_res.get("warnings") or [])
        parsed_api = api_res["parsed"]
        dur_ms = int(api_res.get("duration_ms") or parsed_api.get("duration_ms") or 0)
        stop_reason_api = parsed_api.get("stop_reason")
        api_err, stop_truncated = _apply_stop_reason_status(stop_reason_api, api_res.get("error"), warnings)
        obs_api_model, obs_api_flag = resolve_observed_model(
            parsed_api.get("resolved_model"), requested_model=resolved_model, is_route_group=bool(_route_group_def)
        )
        _common = dict(
            scene=scene_spec.name, access=scene_spec.access, backend=backend_info.name,
            model=resolved_model or "default", thinking=resolved_thinking, duration_ms=dur_ms,
            session_id=clean_session, warnings=warnings, resolved_model=obs_api_model,
            resolved_model_observable=obs_api_flag,
        )
        if api_res.get("config_error"):
            if round_key:
                decrement_round(round_key)
            return OffloadResult(
                ok=False, text=f"Non-retryable configuration/auth error on backend '{backend_info.name}': {api_res['config_error']}.",
                config_error=True, error="config_error", **_common,
            )
        if api_res.get("timed_out"):
            err_msg = str(api_res.get("error") or f"API request timed out after {effective_timeout}s")
            record_breaker_outcome(fp, session_key, ok=False, err_sig=_error_signature("timeout", err_msg), err_msg=err_msg, access=scene_spec.access, cwd=work_dir)
            return OffloadResult(ok=False, text=err_msg, timed_out=True, error=err_msg, **_common)
        if not api_res.get("ok") or is_refusal_stop_reason(stop_reason_api):
            err_msg = str(api_err or "api_error")
            record_breaker_outcome(fp, session_key, ok=False, err_sig=_error_signature(err_msg, ""), err_msg=err_msg, access=scene_spec.access, cwd=work_dir)
            err_body = (parsed_api.get("text") or "").strip() or err_msg
            trimmed, char_truncated, _ = truncate_output(err_body, effective_max_chars, f"{scene_spec.name}-err-txt")
            return OffloadResult(
                ok=False, text=trimmed, turns=parsed_api.get("turns", 0), tool_calls=0,
                input_tokens=parsed_api.get("input_tokens", 0), output_tokens=parsed_api.get("output_tokens", 0),
                cache_read_tokens=parsed_api.get("cache_read_tokens", 0), cache_write_tokens=parsed_api.get("cache_write_tokens", 0),
                reasoning_tokens=int(parsed_api.get("reasoning_tokens") or 0), cost_usd=parsed_api.get("cost_usd", 0.0),
                cost_from_provider=parsed_api.get("cost_from_provider"), stop_reason=stop_reason_api,
                truncated=char_truncated or stop_truncated, error=err_msg, **_common,
            )
        text = parsed_api["text"]
        unverified_paths = verify_cited_paths(text, work_dir) if scene_spec.tier != "fast" else []
        proxy_masking_notes = detect_proxy_masking_artifacts(text, work_dir, files=files) if scene_spec.tier != "fast" else []
        needs_decision = "[NEEDS_BRAIN_DECISION]" in text
        if not needs_decision:
            record_breaker_outcome(fp, session_key, ok=True, access=scene_spec.access, cwd=work_dir)
        trimmed, char_truncated, log_path = truncate_output(text, effective_max_chars, scene_spec.name)
        return OffloadResult(
            ok=True, text=trimmed, turns=parsed_api["turns"], tool_calls=0,
            input_tokens=parsed_api["input_tokens"], output_tokens=parsed_api["output_tokens"],
            cache_read_tokens=parsed_api["cache_read_tokens"], cache_write_tokens=parsed_api["cache_write_tokens"],
            reasoning_tokens=int(parsed_api.get("reasoning_tokens") or 0), cost_usd=parsed_api["cost_usd"],
            cost_from_provider=parsed_api.get("cost_from_provider"), stop_reason=stop_reason_api,
            truncated=char_truncated or stop_truncated, log_path=log_path, needs_brain_decision=needs_decision,
            after_note=scene_spec.after if getattr(scene_spec, "trusted", True) else "",
            unverified_paths=unverified_paths, proxy_masking_notes=proxy_masking_notes,
            round_num=active_round if scene_spec.max_rounds > 0 else 0, **_common,
        )

    wt_info: dict[str, Any] | None = (
        setup_ephemeral_worktree(
            work_dir,
            wt_holder=_wt_holder,
            on_error=(lambda: decrement_round(round_key)) if round_key else None,
        )
        if worktree
        else None
    )

    exec_cwd = wt_info["worktree_cwd"] if wt_info else work_dir
    orig_work_root = pathlib.Path(work_dir).resolve()
    work_root = pathlib.Path(exec_cwd).resolve()

    def _resolve_safe_workspace_file(raw_file: str) -> tuple[pathlib.Path | None, str | None]:
        return resolve_safe_workspace_file(
            raw_file,
            orig_work_root=orig_work_root,
            work_root=work_root,
            in_worktree=wt_info is not None,
        )

    if files:
        if scene_spec.tier == "fast" and not allow_read and backend_info.name == "pi":
            for f in files:
                resolved_p, reject_reason = _resolve_safe_workspace_file(str(f))
                if reject_reason is not None or resolved_p is None:
                    warnings.append(f"Skipped @{f} ({reject_reason}); only non-sensitive workspace files may be attached.")
                    continue
                if resolved_p.exists() and resolved_p.is_file() and resolved_p.stat().st_size <= 120_000:
                    at_files.append(f"@{resolved_p}")
                else:
                    warnings.append(f"Skipped @{f} (>120KB or missing); use allow_read=true for large files.")
        else:
            safe_pointers: list[str] = []
            for f in files:
                resolved_p, reject_reason = _resolve_safe_workspace_file(str(f))
                if reject_reason is not None or resolved_p is None:
                    warnings.append(f"Skipped file pointer {f} ({reject_reason}); only non-sensitive workspace files may be passed.")
                    continue
                safe_pointers.append(resolved_p.relative_to(work_root).as_posix() if wt_info is not None else str(f))
            if safe_pointers:
                pointer_list = "\n".join(f"- {f}" for f in safe_pointers)
                final_prompt = f"{final_prompt}\n\nPriority files to inspect (read slices as needed):\n{pointer_list}"

    use_fff = (scene_spec.access == "read" and scene_spec.tier != "fast") if fff is None else bool(fff)
    prealloc_sid: str | None = None
    if backend_info.name == "acp":
        cmd = []
        use_guard_ext = False
        build_warns = []
        prompt_spill = platform_io.SpilledPrompt(argv_prompt="", spilled=False)
    else:
        import session_hygiene as _sh_pre
        prealloc_sid = _sh_pre.pre_spawn_register_safe(
            backend_name=backend_info.name, clean_session=clean_session, warm_reused=bool(_warm_info.get("reused")),
            effective_resume_id=effective_resume_id, scene=scene_spec.name, model=resolved_model or "",
            cwd=exec_cwd, wt_info=wt_info, prompt=prompt, state_root=job_store.STATE_DIR,
        )
        sys_prompt, final_prompt, at_files, prompt_spill = _prepare_cli_prompt(
            backend_info,
            sys_prompt=sys_prompt,
            final_prompt=final_prompt,
            at_files=at_files,
            spill_dir=job_store.STATE_DIR / "prompts",
        )
        try:
            cmd, use_guard_ext, build_warns = build_backend_command(
                backend_info,
                access=scene_spec.access,
                tier=scene_spec.tier,
                sys_prompt=sys_prompt,
                final_prompt=final_prompt,
                model=resolved_model,
                thinking=resolved_thinking,
                session_dir=job_store.SESSION_DIR,
                session_id=effective_resume_id if (backend_info.name == "pi" or _warm_info.get("reused")) else clean_session,
                allow_read=allow_read,
                web=web,
                fff=use_fff,
                context_files=context_files,
                at_files=at_files,
                preallocate_session_id=prealloc_sid,
            )
        except BaseException:
            prompt_spill.cleanup()
            raise
    warnings.extend(build_warns)

    env = os.environ.copy()
    env["AGENT_OFFLOAD_DEPTH"] = "1"
    env.setdefault("NO_COLOR", "1")
    if use_guard_ext:
        # Never expose global LOG_DIR to repo workers (prevents cross-repo log leakage).
        allowed_paths: list[str] = []
        if files:
            for f in files:
                resolved_p, reject_reason = _resolve_safe_workspace_file(str(f))
                if reject_reason is None and resolved_p is not None:
                    allowed_paths.append(str(resolved_p))
        if prompt_spill.spill_path is not None:
            allowed_paths.append(str(prompt_spill.spill_path.resolve()))
        budget = _compute_wrapup_budget(effective_timeout, effective_max_chars)
        env["PI_GUARD_MODE"] = "exec" if scene_spec.access == "write" else ("fast" if scene_spec.tier == "fast" else "research")
        env["PI_GUARD_CWD"] = exec_cwd
        env["PI_GUARD_ALLOWED_PATHS"] = json.dumps(allowed_paths)
        if scene_spec.trust == "scoped-write" and declared_scope:
            write_scope_paths: list[str] = []
            for f in declared_scope:
                resolved_p, reject_reason = _resolve_safe_workspace_file(str(f))
                if reject_reason is None and resolved_p is not None:
                    write_scope_paths.append(str(resolved_p))
            env["PI_GUARD_WRITE_SCOPE"] = json.dumps(write_scope_paths)
        env["PI_GUARD_WRAPUP_AT_MS"] = str(int((time.time() + budget["wrapup_sec"]) * 1000))
        env["PI_GUARD_HARD_WRAP_MS"] = str(budget["hard_grace_ms"])
        env["PI_GUARD_WARN_BEFORE_MS"] = str(budget["warn_before_ms"])
        env["PI_GUARD_BRIEF_MAX_CHARS"] = str(budget["brief_max_chars"])
        env["PI_GUARD_MAX_TURNS"] = str(scene_spec.max_turns)
        stall_cfg = load_user_config().get("stall_guard")
        if isinstance(stall_cfg, dict):
            if stall_cfg.get("repeat_fail_threshold") is not None:
                env["AO_STALL_REPEAT_FAIL_THRESHOLD"] = str(int(stall_cfg["repeat_fail_threshold"]))
            if stall_cfg.get("zero_progress_threshold") is not None:
                env["AO_STALL_ZERO_PROGRESS_THRESHOLD"] = str(int(stall_cfg["zero_progress_threshold"]))
        env.setdefault("AO_STALL_REPEAT_FAIL_THRESHOLD", str(DEFAULT_STALL_REPEAT_FAIL_THRESHOLD))
        env.setdefault("AO_STALL_ZERO_PROGRESS_THRESHOLD", str(DEFAULT_STALL_ZERO_PROGRESS_THRESHOLD))

    acp_parsed_holder: list[dict[str, Any]] = []

    def _parse(out: str) -> dict[str, Any]:
        if acp_parsed_holder:
            return acp_parsed_holder[-1]
        return parse_pi_ndjson(out) if backend_info.name == "pi" else parse_generic_output(backend_info.name, out)

    internal_paths = _internal_offload_paths()
    other_scope_paths: list[pathlib.Path] = []
    for raw_os in _other_write_scopes or []:
        try:
            other_scope_paths.append(pathlib.Path(raw_os).resolve())
        except OSError:
            continue

    git_before: dict[str, Any] | None = (
        snapshot_workspace(
            exec_cwd,
            max_git_files=GIT_HASH_MAX_FILES,
            max_bytes=GIT_HASH_MAX_BYTES,
            exclude_paths=internal_paths,
        )
        if (scene_spec.access == "read" and not _skip_read_only_git_check)
        else None
    )
    scoped_write_git_before: dict[str, Any] | None = (
        snapshot_workspace(
            exec_cwd,
            max_git_files=GIT_HASH_MAX_FILES,
            max_bytes=GIT_HASH_MAX_BYTES,
            exclude_paths=internal_paths,
        )
        if (
            scene_spec.trust == "scoped-write"
            and bool(declared_scope)
            and not _skip_scoped_write_git_check
        )
        else None
    )

    scoped_mutated_rels: list[str] = []

    def _check_scoped_write_mutation() -> tuple[list[str], str | None]:
        if scoped_write_git_before is None:
            return [], None
        b_kind = scoped_write_git_before.get("kind") or ("git" if scoped_write_git_before.get("is_git") else "unverified")
        if b_kind not in ("git", "fs_walk"):
            return [], "[SCOPED_WRITE_UNVERIFIED: workspace snapshot unavailable]"
        after = snapshot_workspace(
            exec_cwd,
            max_git_files=GIT_HASH_MAX_FILES,
            max_bytes=GIT_HASH_MAX_BYTES,
            exclude_paths=internal_paths,
        )
        a_kind = after.get("kind") or ("git" if after.get("is_git") else "unverified")
        if a_kind != b_kind:
            return [], "[SCOPED_WRITE_UNVERIFIED: workspace snapshot kind changed]"
        mutated = diff_workspace_snapshots(scoped_write_git_before, after)
        scoped_mutated_rels[:] = list(mutated)
        note: str | None = None
        if scoped_write_git_before.get("walk_capped") or after.get("walk_capped"):
            note = f"[SCOPED_WRITE_PARTIAL: walked first {WALK_MAX_FILES} files; extra files unhashed]"
        if not mutated:
            return [], note
        repo_root = pathlib.Path(
            scoped_write_git_before.get("repo_root") or after.get("repo_root") or exec_cwd
        ).resolve()
        filtered: list[str] = []
        for rel in mutated:
            abs_p = (repo_root / rel).resolve()
            if any(abs_p == ip or ip in abs_p.parents for ip in internal_paths):
                continue
            if other_scope_paths and any(abs_p == op or op in abs_p.parents for op in other_scope_paths):
                continue
            filtered.append(str(abs_p))
        return _trust.check_scoped_write_violations(filtered, declared_scope, cwd=exec_cwd), note

    def _check_read_only_mutation() -> tuple[bool, list[str], str | None]:
        if git_before is None:
            return False, [], None
        b_kind = git_before.get("kind") or ("git" if git_before.get("is_git") else "unverified")
        if b_kind not in ("git", "fs_walk"):
            if not use_guard_ext:
                return False, [], "[READ_ONLY_UNVERIFIED: workspace snapshot unavailable]"
            return False, [], None
        after = snapshot_workspace(
            exec_cwd,
            max_git_files=GIT_HASH_MAX_FILES,
            max_bytes=GIT_HASH_MAX_BYTES,
            exclude_paths=internal_paths,
        )
        a_kind = after.get("kind") or ("git" if after.get("is_git") else "unverified")
        if a_kind != b_kind:
            if not use_guard_ext:
                return False, [], "[READ_ONLY_UNVERIFIED: workspace snapshot kind changed]"
            return False, [], None
        mutated = diff_workspace_snapshots(git_before, after)
        repo_root = pathlib.Path(
            git_before.get("repo_root") or after.get("repo_root") or exec_cwd
        ).resolve()
        filtered_mutated: list[str] = []
        for rel in mutated:
            abs_p = (repo_root / rel).resolve()
            if any(abs_p == ip or ip in abs_p.parents for ip in internal_paths):
                continue
            filtered_mutated.append(rel)
        note: str | None = None
        if git_before.get("hash_capped") or after.get("hash_capped"):
            note = f"[READ_ONLY_PARTIAL: hashed first {GIT_HASH_MAX_FILES} dirty files; extra pre-existing dirty files unhashed]"
        elif git_before.get("walk_capped") or after.get("walk_capped"):
            note = f"[READ_ONLY_PARTIAL: walked first {WALK_MAX_FILES} files; extra files unhashed]"
        if filtered_mutated:
            return True, filtered_mutated, note
        return False, [], note

    stall_cfg_run = load_user_config().get("stall_guard")
    stall_fail_limit = (
        int(stall_cfg_run["repeat_fail_threshold"])
        if isinstance(stall_cfg_run, dict) and stall_cfg_run.get("repeat_fail_threshold") is not None
        else DEFAULT_STALL_REPEAT_FAIL_THRESHOLD
    )
    stall_monitor = (
        InRunStallMonitor(repeat_fail_threshold=stall_fail_limit)
        if not use_guard_ext and stall_fail_limit > 0
        else None
    )
    stall_cancel_event = threading.Event() if stall_monitor is not None else None

    chunk_cb: Callable[[str], None] | None = None
    if (
        _capture_stream is not None
        or stall_monitor is not None
        or (on_progress is not None and backend_info.name == "pi")
    ):
        line_buf = ""
        live_turns = 0
        live_tools = 0

        def _on_pi_chunk(chunk: str) -> None:
            nonlocal line_buf, live_turns, live_tools
            if _capture_stream is not None:
                _capture_stream.append(chunk)
                if on_progress is not None:
                    try:
                        on_progress({"stream_text": chunk})
                    except Exception:
                        pass
            if stall_monitor is not None and stall_monitor.feed_chunk(chunk):
                if stall_cancel_event is not None:
                    stall_cancel_event.set()
            if on_progress is None or backend_info.name != "pi":
                return
            line_buf += chunk
            changed = False
            while "\n" in line_buf:
                raw_line, line_buf = line_buf.split("\n", 1)
                raw_line = raw_line.strip()
                if not raw_line.startswith("{"):
                    continue
                if '"turn_end"' in raw_line or '"tool_execution_start"' in raw_line:
                    try:
                        ev = json.loads(raw_line)
                    except json.JSONDecodeError:
                        continue
                    et = ev.get("type")
                    if et == "turn_end":
                        live_turns += 1
                        changed = True
                    elif et == "tool_execution_start":
                        live_tools += 1
                        changed = True
            if changed:
                on_progress({"turns": live_turns, "tool_calls": live_tools, "scene": scene_spec.name})

        chunk_cb = _on_pi_chunk

    t0 = time.monotonic()
    try:
        try:
            if cancel_event is not None and cancel_event.is_set():
                raise OffloadCancelledError("Offload request cancelled by client.")
            if backend_info.name == "acp":
                try:
                    acp_res = call_acp_backend(
                        sys_prompt=sys_prompt,
                        user_prompt=final_prompt,
                        model=resolved_model,
                        cwd=exec_cwd,
                        trust=scene_spec.trust,
                        access=scene_spec.access,
                        declared_scope=declared_scope,
                        allow_external=bool(allow_external or web),
                        allow_brain=allow_brain,
                        has_hard_budget=has_hard_budget,
                        timeout=effective_timeout,
                        user_config=load_user_config(),
                        is_forbidden_fn=is_forbidden_model,
                        on_stdout_chunk=(_capture_stream.append if _capture_stream is not None else None),
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                        scene_name=scene_spec.name,
                    )
                except AcpPolicyError as exc:
                    if round_key:
                        decrement_round(round_key)
                    raise OffloadPolicyError(str(exc)) from exc
                warnings.extend(acp_res.get("warnings") or [])
                if acp_res.get("cancelled"):
                    raise OffloadCancelledError("Offload request cancelled by client.")
                if acp_res.get("timed_out"):
                    acp_parsed_holder.append(acp_res["parsed"])
                    raise subprocess.TimeoutExpired(
                        cmd=["acp"],
                        timeout=effective_timeout,
                        output=acp_res["parsed"].get("text", ""),
                        stderr=acp_res.get("stderr", ""),
                    )
                if acp_res.get("config_error"):
                    if round_key:
                        decrement_round(round_key)
                    cfg_msg = f"Non-retryable configuration/auth error on backend 'acp': {acp_res['config_error']}."
                    return OffloadResult(
                        ok=False,
                        scene=scene_spec.name,
                        access=scene_spec.access,
                        backend="acp",
                        model=resolved_model or "default",
                        thinking=resolved_thinking,
                        text=cfg_msg,
                        duration_ms=int(acp_res.get("duration_ms") or 0),
                        session_id=clean_session,
                        config_error=True,
                        error="config_error",
                        warnings=warnings,
                    )
                acp_parsed_holder.append(acp_res["parsed"])
                proc = subprocess.CompletedProcess(
                    ["acp"],
                    0 if acp_res.get("ok") else 1,
                    acp_res.get("stdout", ""),
                    acp_res.get("stderr", "") or acp_res.get("error", ""),
                )
            else:
                sub_kwargs: dict[str, Any] = {}
                _pgkill_target = getattr(_run_subprocess_pgkill, "side_effect", None)
                if not callable(_pgkill_target):
                    _pgkill_target = _run_subprocess_pgkill
                try:
                    _pgkill_params = inspect.signature(_pgkill_target).parameters
                    _has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in _pgkill_params.values())
                    _accepts_chunk = _has_varkw or "on_stdout_chunk" in _pgkill_params
                    _accepts_cancel = _has_varkw or "cancel_event" in _pgkill_params
                except (TypeError, ValueError):
                    _accepts_chunk = True
                    _accepts_cancel = True
                if chunk_cb is not None and (_accepts_chunk or _capture_stream is not None or on_progress is not None):
                    sub_kwargs["on_stdout_chunk"] = chunk_cb
                effective_cancel = cancel_event
                if stall_cancel_event is not None and _accepts_cancel:
                    if cancel_event is not None:
                        class _CombinedEvent:
                            def is_set(self) -> bool:
                                return cancel_event.is_set() or stall_cancel_event.is_set()

                            def wait(self, timeout: float | None = None) -> bool:
                                if self.is_set():
                                    return True
                                if timeout is None:
                                    while not self.is_set():
                                        stall_cancel_event.wait(0.02)
                                    return True
                                deadline = time.monotonic() + max(0.0, float(timeout))
                                while not self.is_set():
                                    rem = deadline - time.monotonic()
                                    if rem <= 0:
                                        return self.is_set()
                                    stall_cancel_event.wait(min(0.01, rem))
                                return True

                        effective_cancel = _CombinedEvent()  # type: ignore[assignment]
                    else:
                        effective_cancel = stall_cancel_event
                if effective_cancel is not None and (_accepts_cancel or cancel_event is not None):
                    sub_kwargs["cancel_event"] = effective_cancel
                try:
                    proc = _run_subprocess_pgkill(cmd, cwd=exec_cwd, env=env, timeout=effective_timeout, **sub_kwargs)
                except OffloadCancelledError:
                    if stall_monitor is not None and stall_monitor.tripped and not (cancel_event and cancel_event.is_set()):
                        elapsed_ms = int((time.monotonic() - t0) * 1000)
                        partial_s = "".join(_capture_stream) if _capture_stream is not None else ""
                        ro_violated_s, ro_files_s, ro_note_s = _check_read_only_mutation()
                        if ro_note_s:
                            warnings.append(ro_note_s)
                        dirty_s = _git_dirty_summary(exec_cwd) if scene_spec.access == "write" else None
                        wt_out_s: str | None = None
                        if wt_info is not None and dirty_s:
                            if _wt_holder is not None:
                                _wt_holder["keep"] = True
                            wt_out_s = wt_info["worktree_root"]
                        esc_text = stall_monitor.format_escalation(partial_s)
                        if ro_violated_s:
                            esc_text = (
                                "[READ_ONLY_VIOLATION] Read-only worker modified files before stall:\n"
                                + "\n".join(f"- {p}" for p in ro_files_s)
                                + "\n\n"
                                + esc_text
                            )
                        parsed_s = _parse(partial_s)
                        obs_s_model, obs_s_flag = resolve_observed_model(
                            parsed_s.get("resolved_model"),
                            requested_model=resolved_model,
                            is_route_group=bool(_route_group_def),
                        )
                        return OffloadResult(
                            ok=False,
                            scene=scene_spec.name,
                            access=scene_spec.access,
                            backend=backend_info.name,
                            model=resolved_model or "default",
                            thinking=resolved_thinking,
                            text=esc_text,
                            duration_ms=elapsed_ms,
                            cost_usd=parsed_s["cost_usd"],
                            cost_from_provider=parsed_s.get("cost_from_provider"),
                            reasoning_tokens=int(parsed_s.get("reasoning_tokens") or 0),
                            session_id=clean_session,
                            dirty_tree=dirty_s,
                            read_only_violation=ro_violated_s,
                            stall_detected=True,
                            error="read_only_violation" if ro_violated_s else "stall_detected",
                            warnings=warnings,
                            worktree_path=wt_out_s,
                            resolved_model=obs_s_model,
                            resolved_model_observable=obs_s_flag,
                        )
                    raise
        finally:
            prompt_spill.cleanup()
    except OffloadCancelledError:
        if round_key:
            decrement_round(round_key)
        raise
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        partial = _decode_stream(exc.stdout)
        stderr_partial = _decode_stream(exc.stderr)
        parsed = _parse(partial)
        obs_to_model, obs_to_flag = resolve_observed_model(
            parsed.get("resolved_model"),
            requested_model=resolved_model,
            is_route_group=bool(_route_group_def),
        )
        ro_violated, ro_files, ro_note = _check_read_only_mutation()
        if ro_note:
            warnings.append(ro_note)
        log_path = _save_log(
            f"{scene_spec.name}-timeout",
            f"TIMEOUT after {effective_timeout}s ({backend_info.name})\n\nSTDOUT:\n{partial}\n\nSTDERR:\n{stderr_partial}",
        )
        trace_path = _write_trace_card(
            f"{scene_spec.name}-timeout", backend_info.name, resolved_model or "default",
            resolved_thinking, exec_cwd, prompt, parsed, effective_resume_id,
        )
        err_msg = f"Offload worker ({backend_info.name}) timed out after {effective_timeout}s"
        partial_text = (parsed.get("text") or "").strip()
        has_substantial_partial = (
            not ro_violated
            and len(re.sub(r"\s+", "", partial_text)) >= PARTIAL_HARVEST_MIN_CHARS
        )
        dirty_tree = _git_dirty_summary(exec_cwd) if scene_spec.access == "write" else None
        timeout_wt_path: str | None = None
        if wt_info is not None and dirty_tree:
            if _wt_holder is not None:
                _wt_holder["keep"] = True
            timeout_wt_path = wt_info["worktree_root"]
        timeout_resume = effective_resume_id or prealloc_sid or parsed.get("backend_session_id")
        if timeout_resume and backend_info.supports_resume:
            record_session_backend(timeout_resume, backend_info.name, work_dir)
        _pc.mark_warm_holder(
            _warm_holder, parsed=parsed, session_id=timeout_resume,
            backend_name=backend_info.name, timed_out=True, poisoned=bool(ro_violated),
        )

        if has_substantial_partial:
            # Neutral for circuit breaker (do not increment or reset); keep max_rounds consumed.
            trimmed_partial, was_truncated, trunc_log = truncate_output(
                partial_text, effective_max_chars, f"{scene_spec.name}-partial"
            )
            diag_bits = [f"Progress before timeout: {parsed['turns']} turns, {parsed['tool_calls']} tools"]
            if scene_spec.access == "write":
                diag_bits[0] += f" ({parsed['edit_write_calls']} edits/writes)"
            if parsed.get("in_flight_tool"):
                diag_bits.append(f"Interrupted during: {parsed['in_flight_tool']}")
            elif parsed.get("last_tool"):
                diag_bits.append(f"Last tool: {parsed['last_tool']}")
            if scene_spec.access == "write":
                diag_bits.append("[PARTIAL_WRITE: verify git diff before continuing]")
                if dirty_tree:
                    diag_bits.append(f"Working tree status:\n{dirty_tree}")
            composed = f"{trimmed_partial}\n\n[DIAGNOSTICS]\n" + "\n".join(diag_bits)
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend=backend_info.name,
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=composed,
                duration_ms=elapsed_ms,
                turns=parsed["turns"],
                tool_calls=parsed["tool_calls"],
                input_tokens=parsed["input_tokens"],
                output_tokens=parsed["output_tokens"],
                cache_read_tokens=parsed["cache_read_tokens"],
                cache_write_tokens=parsed["cache_write_tokens"],
                reasoning_tokens=int(parsed.get("reasoning_tokens") or 0),
                cost_usd=parsed["cost_usd"],
                cost_from_provider=parsed.get("cost_from_provider"),
                stop_reason=parsed["stop_reason"],
                turn_durations_ms=parsed["turn_durations_ms"],
                session_id=clean_session,
                resume_id=timeout_resume,
                dirty_tree=dirty_tree,
                truncated=was_truncated,
                log_path=trunc_log or log_path,
                trace_path=trace_path,
                read_only_violation=False,
                partial=True,
                timed_out=True,
                error=f"TIMEOUT @{effective_timeout}s",
                warnings=warnings,
                worktree_path=timeout_wt_path,
                resolved_model=obs_to_model,
                resolved_model_observable=obs_to_flag,
            )

        if round_key and not ro_violated:
            decrement_round(round_key)
        recent_cwd_failures = record_breaker_outcome(
            fp, session_key, ok=False, err_sig=_error_signature("timeout", err_msg),
            err_msg=err_msg, log_path=log_path, access=scene_spec.access, cwd=work_dir,
        )
        bits = build_mid_thinking_diagnostic(
            parsed,
            access=scene_spec.access,
            resolved_thinking=resolved_thinking,
            ro_violated=ro_violated,
            ro_files=ro_files,
            dirty_tree=dirty_tree,
            partial_text=partial_text,
            recent_cwd_failures=recent_cwd_failures,
            breaker_threshold=BREAKER_FAILURE_THRESHOLD,
        )
        return OffloadResult(
            ok=False,
            scene=scene_spec.name,
            access=scene_spec.access,
            backend=backend_info.name,
            model=resolved_model or "default",
            thinking=resolved_thinking,
            text="\n".join(bits),
            duration_ms=elapsed_ms,
            turns=parsed["turns"],
            tool_calls=parsed["tool_calls"],
            input_tokens=parsed["input_tokens"],
            output_tokens=parsed["output_tokens"],
            cache_read_tokens=parsed["cache_read_tokens"],
            cache_write_tokens=parsed["cache_write_tokens"],
            reasoning_tokens=int(parsed.get("reasoning_tokens") or 0),
            cost_usd=parsed["cost_usd"],
            cost_from_provider=parsed.get("cost_from_provider"),
            stop_reason=parsed["stop_reason"],
            turn_durations_ms=parsed["turn_durations_ms"],
            session_id=clean_session,
            resume_id=timeout_resume,
            dirty_tree=dirty_tree,
            log_path=log_path,
            trace_path=trace_path,
            read_only_violation=ro_violated,
            partial=False,
            timed_out=True,
            error="read_only_violation" if ro_violated else err_msg,
            warnings=warnings,
            worktree_path=timeout_wt_path,
            resolved_model=obs_to_model,
            resolved_model_observable=obs_to_flag,
        )
    except FileNotFoundError:
        if round_key:
            decrement_round(round_key)
        return OffloadResult(
            ok=False,
            scene=scene_spec.name,
            access=scene_spec.access,
            backend=backend_info.name,
            model=resolved_model or "default",
            thinking=resolved_thinking,
            text=f"Backend binary not found: {backend_info.binary}",
            session_id=clean_session,
            config_error=True,
            error="config_error",
            warnings=warnings,
        )

    wall_ms = int((time.monotonic() - t0) * 1000)
    parsed = _parse(proc.stdout)
    obs_cli_model, obs_cli_flag = resolve_observed_model(
        parsed.get("resolved_model"),
        requested_model=resolved_model,
        is_route_group=bool(_route_group_def),
    )
    text = parsed["text"]
    err = parsed["error"]
    stop_reason = parsed.get("stop_reason")
    if proc.returncode != 0 and not err:
        snip = (proc.stderr or "").strip()[:400]
        err = f"exit_code={proc.returncode}" + (f": {snip}" if snip else "")

    err, stop_truncated = _apply_stop_reason_status(stop_reason, err, warnings)
    ok = proc.returncode == 0 and not err and bool(text.strip()) and not is_refusal_stop_reason(stop_reason)
    if not ok and not err:
        err = "empty_response"

    resolved_resume = effective_resume_id or prealloc_sid or parsed.get("backend_session_id")
    if resolved_resume and backend_info.supports_resume:
        record_session_backend(resolved_resume, backend_info.name, work_dir)

    ro_violated, ro_files, ro_note = _check_read_only_mutation()
    if ro_note:
        warnings.append(ro_note)

    if not ok:
        mcp_tool = (
            detect_headless_mcp_block(err, proc.stderr, turns=parsed["turns"], output_tokens=parsed["output_tokens"])
            if backend_info.name == "grok"
            else None
        )
        cfg_reason = classify_config_error(proc.stderr or "", proc.returncode, err or "")
        log_path = _save_log(
            f"{scene_spec.name}-err",
            f"BACKEND: {backend_info.name}\nCMD: {cmd}\nEXIT: {proc.returncode}\nERROR: {err}\n\nTEXT:\n{text}\n\nSTDERR:\n{proc.stderr}\n\nRAW_STDOUT:\n{proc.stdout}",
        )
        if mcp_tool:
            if round_key:
                decrement_round(round_key)
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend=backend_info.name,
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=(
                    f"[HEADLESS_MCP_BLOCKED] Host MCP tool `{mcp_tool}` aborted headless execution "
                    f"(permission required: {mcp_tool}). Disable or restrict host MCP tools in headless mode."
                ),
                duration_ms=parsed["duration_ms"] or wall_ms,
                turns=parsed["turns"],
                tool_calls=parsed["tool_calls"],
                input_tokens=parsed["input_tokens"],
                output_tokens=parsed["output_tokens"],
                cache_read_tokens=parsed["cache_read_tokens"],
                cache_write_tokens=parsed["cache_write_tokens"],
                reasoning_tokens=int(parsed.get("reasoning_tokens") or 0),
                cost_usd=parsed["cost_usd"],
                cost_from_provider=parsed.get("cost_from_provider"),
                session_id=clean_session,
                resume_id=resolved_resume,
                log_path=log_path,
                config_error=True,
                headless_mcp_blocked=True,
                read_only_violation=ro_violated,
                error=f"headless_mcp_permission_blocked: permission required: {mcp_tool}",
                warnings=warnings,
                resolved_model=obs_cli_model,
                resolved_model_observable=obs_cli_flag,
            )
        if cfg_reason:
            if round_key:
                decrement_round(round_key)
            alts = _ready_fallback_backends(exclude=backend_info.name)
            offload_script = OFFLOAD_CLI_SCRIPT
            alt_hint = f" Or switch to a ready backend: {', '.join('--backend ' + a for a in alts)}." if alts else ""
            cfg_msg = (
                f"Non-retryable configuration/auth error on backend '{backend_info.name}': {cfg_reason}.\n"
                f"Fix: run `python3 {offload_script} setup` to check login/models.{alt_hint}"
            )
            if (proc.stderr or "").strip():
                cfg_msg += f"\nDetails: {(proc.stderr or '').strip()[:300]}"
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend=backend_info.name,
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=cfg_msg,
                duration_ms=parsed["duration_ms"] or wall_ms,
                turns=parsed["turns"],
                tool_calls=parsed["tool_calls"],
                session_id=clean_session,
                resume_id=resolved_resume,
                log_path=log_path,
                config_error=True,
                read_only_violation=ro_violated,
                error="config_error",
                warnings=warnings,
                resolved_model=obs_cli_model,
                resolved_model_observable=obs_cli_flag,
                cost_from_provider=parsed.get("cost_from_provider"),
            )

        if round_key and not (text or "").strip():
            decrement_round(round_key)
        err_trace = (
            _write_trace_card(
                f"{scene_spec.name}-err", backend_info.name, resolved_model or "default",
                resolved_thinking, work_dir, prompt, parsed, resolved_resume,
            )
            if scene_spec.tier != "fast" and (parsed["turns"] > 0 or parsed["tool_calls"] > 0)
            else None
        )
        recent_cwd_failures = record_breaker_outcome(
            fp, session_key, ok=False, err_sig=_error_signature(err, text),
            err_msg=err, log_path=log_path, access=scene_spec.access, cwd=work_dir,
        )
        if recent_cwd_failures >= BREAKER_FAILURE_THRESHOLD:
            warnings.append(
                f"write offload failed {recent_cwd_failures} times recently in this repo; "
                "escalate to Brain directly (edit guard auto-relaxed for 10m)."
            )
        err_body = text or (proc.stderr or "").strip()
        if ro_violated:
            err_body = (
                "[READ_ONLY_VIOLATION] Read-only worker mutated workspace files:\n"
                + "\n".join(f"- {p}" for p in ro_files)
                + (f"\n\n{err_body}" if err_body else "")
            )
        trimmed, char_truncated, _ = truncate_output(err_body, effective_max_chars, f"{scene_spec.name}-err-txt")
        if _warm_holder is not None and _warm_holder.get("lease_id"):
            _warm_holder["poisoned"] = True
        err_wt_path: str | None = None
        if wt_info is not None and _git_dirty_summary(exec_cwd):
            if _wt_holder is not None:
                _wt_holder["keep"] = True
            err_wt_path = wt_info["worktree_root"]
        return OffloadResult(
            ok=False,
            scene=scene_spec.name,
            access=scene_spec.access,
            backend=backend_info.name,
            model=resolved_model or "default",
            thinking=resolved_thinking,
            text=trimmed,
            duration_ms=parsed["duration_ms"] or wall_ms,
            turns=parsed["turns"],
            tool_calls=parsed["tool_calls"],
            input_tokens=parsed["input_tokens"],
            output_tokens=parsed["output_tokens"],
            cache_read_tokens=parsed["cache_read_tokens"],
            cache_write_tokens=parsed["cache_write_tokens"],
            reasoning_tokens=int(parsed.get("reasoning_tokens") or 0),
            cost_usd=parsed["cost_usd"],
            cost_from_provider=parsed.get("cost_from_provider"),
            stop_reason=stop_reason,
            turn_durations_ms=parsed["turn_durations_ms"],
            session_id=clean_session,
            resume_id=resolved_resume,
            truncated=char_truncated or stop_truncated,
            log_path=log_path,
            trace_path=err_trace,
            read_only_violation=ro_violated,
            error="read_only_violation" if ro_violated else err,
            warnings=warnings,
            worktree_path=err_wt_path,
            exit_code=proc.returncode,
            resolved_model=obs_cli_model,
            resolved_model_observable=obs_cli_flag,
        )

    if stall_monitor is not None:
        stall_monitor.flush()
    needs_decision = "[NEEDS_BRAIN_DECISION]" in text
    stall_marker_in_text = bool(
        re.search(r"(?m)^\s*\[STALL_DETECTED:\s*ESCALATE_TO_BRAIN\]", text or "")
    )
    stall_detected = bool(parsed.get("stall_detected")) or stall_marker_in_text or bool(
        stall_monitor is not None and stall_monitor.tripped
    )
    if stall_detected and STALL_MARKER not in text and stall_monitor is not None and stall_monitor.tripped:
        text = stall_monitor.format_escalation(text)
    trace_path = (
        _write_trace_card(
            scene_spec.name, backend_info.name, resolved_model or "default",
            resolved_thinking, exec_cwd, prompt, parsed, resolved_resume,
        )
        if scene_spec.tier != "fast"
        else None
    )
    if ro_violated:
        violation_banner = (
            "[READ_ONLY_VIOLATION] Read-only worker modified files in the workspace "
            f"(backend={backend_info.name}, scene={scene_spec.name}):\n"
            + "\n".join(f"- {p}" for p in ro_files)
            + "\nReview `git diff` / `git status` and revert unintended changes immediately.\n\n"
        )
        text = violation_banner + text
    scope_violations, scope_note = _check_scoped_write_mutation()
    if scope_note:
        warnings.append(scope_note)
    if scope_violations:
        scope_banner = _trust.format_trust_violation(
            scene_spec.name, scene_spec.trust, scope_violations, declared_scope
        )
        text = scope_banner + "\n\n" + text

    verify_failed = False
    verify_err: str | None = None
    if clean_verify_cmd and not ro_violated and not scope_violations:
        vres = run_verify_cmd(clean_verify_cmd, exec_cwd, timeout=min(effective_timeout, 120))
        v_out = redact_secrets(str(vres.get("output") or "").strip())
        if vres["ok"]:
            text = f"{text.rstrip()}\n\n[VERIFY_OK] `{clean_verify_cmd}` exited 0."
        else:
            verify_failed = True
            verify_err = "verify_cmd_timeout" if vres.get("timed_out") else "verify_cmd_failed"
            v_banner = (
                f"[VERIFY_FAILED: exit={vres.get('returncode')}] Independent verification failed: `{clean_verify_cmd}`\n"
                + (f"{v_out}\n\n" if v_out else "\n")
            )
            text = v_banner + text
            record_breaker_outcome(
                fp, session_key, ok=False, err_sig=_error_signature(verify_err, clean_verify_cmd),
                err_msg=f"{verify_err}: {clean_verify_cmd}", access=scene_spec.access, cwd=work_dir,
            )

    final_ok = not ro_violated and not scope_violations and not verify_failed and not stall_detected
    if final_ok and not needs_decision:
        record_breaker_outcome(fp, session_key, ok=True, access=scene_spec.access, cwd=work_dir)
    _pc.mark_warm_holder(
        _warm_holder, parsed=parsed, session_id=resolved_resume, backend_name=backend_info.name,
        ok=bool(final_ok and not needs_decision), poisoned=bool(ro_violated or scope_violations or stall_detected),
    )

    wt_path_out, wt_clean_warn = finalize_ephemeral_worktree_on_success(
        wt_info, exec_cwd, wt_holder=_wt_holder
    )
    if wt_clean_warn:
        warnings.append(wt_clean_warn)

    unverified_paths = verify_cited_paths(text, exec_cwd) if scene_spec.tier != "fast" else []
    proxy_masking_notes = detect_proxy_masking_artifacts(text, exec_cwd, files=files) if scene_spec.tier != "fast" else []
    verified_cites = 0
    struct_rev = False
    if scene_spec.name in ("review-diff", "check-plan"):
        from snapshot import count_verified_file_line_citations, has_structured_review_signal

        verified_cites = count_verified_file_line_citations(text, exec_cwd)
        struct_rev = has_structured_review_signal(text, scene=scene_spec.name)
        if scene_spec.name == "check-plan" and not struct_rev and verified_cites >= 1 and not unverified_paths:
            struct_rev = True
    touched_out: list[str] = []
    repo_root_out: str | None = None
    if scene_spec.access == "write" and final_ok:
        from snapshot import git_toplevel as _git_toplevel

        repo_root_out = str(_git_toplevel(exec_cwd) or pathlib.Path(exec_cwd).resolve())
        touched_out = list(scoped_mutated_rels) if scoped_mutated_rels else [str(f) for f in (files or []) if f]
    trimmed, char_truncated, log_path = truncate_output(text, effective_max_chars, scene_spec.name)
    return OffloadResult(
        ok=final_ok,
        scene=scene_spec.name,
        access=scene_spec.access,
        backend=backend_info.name,
        model=resolved_model or "default",
        thinking=resolved_thinking,
        text=trimmed,
        duration_ms=parsed["duration_ms"] or wall_ms,
        turns=parsed["turns"],
        tool_calls=parsed["tool_calls"],
        input_tokens=parsed["input_tokens"],
        output_tokens=parsed["output_tokens"],
        cache_read_tokens=parsed["cache_read_tokens"],
        cache_write_tokens=parsed["cache_write_tokens"],
        reasoning_tokens=int(parsed.get("reasoning_tokens") or 0),
        cost_usd=parsed["cost_usd"],
        cost_from_provider=parsed.get("cost_from_provider"),
        stop_reason=stop_reason,
        turn_durations_ms=parsed["turn_durations_ms"],
        session_id=clean_session,
        resume_id=resolved_resume,
        truncated=char_truncated or stop_truncated,
        log_path=log_path or (trace_path if char_truncated else None),
        trace_path=trace_path,
        stall_detected=stall_detected,
        needs_brain_decision=needs_decision,
        read_only_violation=ro_violated,
        error=(
            "read_only_violation"
            if ro_violated
            else (
                "stall_detected"
                if stall_detected
                else ("trust_violation" if scope_violations else (verify_err if verify_failed else None))
            )
        ),
        after_note=scene_spec.after if getattr(scene_spec, "trusted", True) else "",
        warnings=warnings,
        unverified_paths=unverified_paths,
        proxy_masking_notes=proxy_masking_notes,
        round_num=active_round if scene_spec.max_rounds > 0 else 0,
        worktree_path=wt_path_out,
        verified_citations=verified_cites,
        structured_review=struct_rev,
        touched_files=touched_out,
        repo_root=repo_root_out,
        resolved_model=obs_cli_model,
        resolved_model_observable=obs_cli_flag,
    )


def _paths_overlap(a: pathlib.Path, b: pathlib.Path) -> bool:
    from snapshot import paths_overlap

    return paths_overlap(a, b)


def _check_parallel_write_overlap(tasks: list[dict[str, Any]], default_cwd: str | None) -> None:
    from snapshot import check_parallel_write_overlap

    err = check_parallel_write_overlap(tasks, default_cwd, get_scene_fn=get_scene)
    if err:
        raise OffloadPolicyError(err)


def run_batch(
    tasks: list[dict[str, Any]],
    default_cwd: str | None = None,
    max_concurrency: int = 4,
    *,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[tuple[str, OffloadResult]]:
    if not tasks:
        raise OffloadPolicyError("Batch tasks list cannot be empty.")
    if len(tasks) > 6:
        raise OffloadPolicyError("Batch supports at most 6 concurrent tasks per call.")

    try:
        _check_parallel_write_overlap(tasks, default_cwd)
    except OffloadPolicyError as exc:
        _record_audit_safe(
            build_guardrail_event(
                reason="parallel_write_overlap",
                scene="batch",
                message=str(exc),
                cwd=default_cwd,
            )
        )
        raise
    # Track non-worktree write tasks by their snapshot domain (git repo root or cwd)
    # so parallel disjoint writes still run scoped-write diff verification (#49).
    write_domains: list[tuple[int, pathlib.Path, list[pathlib.Path]]] = []
    for i, spec in enumerate(tasks):
        if bool(spec.get("worktree", False)):
            continue
        base_cwd = os.path.realpath(os.path.abspath(spec.get("cwd") or default_cwd or os.getcwd()))
        sc_name = str(spec.get("scene") or spec.get("mode") or "research")
        try:
            if get_scene(sc_name, cwd=base_cwd).access == "write":
                domain_root = git_toplevel(base_cwd) or pathlib.Path(base_cwd)
                norm_files: list[pathlib.Path] = []
                for f in spec.get("files") or []:
                    p = pathlib.Path(str(f))
                    if not p.is_absolute():
                        p = pathlib.Path(base_cwd) / p
                    norm_files.append(pathlib.Path(os.path.realpath(str(p))))
                write_domains.append((i, domain_root, norm_files))
        except ValueError:
            continue

    # Pre-check budget before launching parallel batch; if a hard budget cap is active,
    # serialize execution so concurrent tasks cannot overshoot the cap up to 6x.
    import budget as _budget

    batch_cfg = load_user_config()
    batch_limits = _budget.load_budget_limits(batch_cfg)
    has_hard_budget_cap = any(
        batch_limits.get(k) is not None and float(batch_limits.get(k) or 0) > 0
        for k in ("daily_usd", "session_usd", "daily_tokens", "session_tokens")
    )
    if has_hard_budget_cap:
        bpath = _budget.resolve_budget_path(job_store.STATE_DIR)
        checked_scopes: set[tuple[str, str]] = set()
        for spec in tasks:
            t_cwd = str(spec.get("cwd") or default_cwd or os.getcwd())
            t_sess = str(spec.get("session_id") or "")
            scope_key = (t_sess, t_cwd)
            if scope_key in checked_scopes:
                continue
            checked_scopes.add(scope_key)
            bcheck = _budget.check_budget(
                batch_cfg,
                session_key=spec.get("session_id"),
                cwd=t_cwd,
                budget_path=bpath,
            )
            if not bcheck["allowed"]:
                raise OffloadPolicyError(bcheck["hard_block_reason"])

    workers = 1 if (has_hard_budget_cap and len(tasks) > 1) else max(1, min(int(max_concurrency), len(tasks), 6))
    results: list[tuple[str, OffloadResult] | None] = [None] * len(tasks)

    def _one(idx: int, spec: dict[str, Any]) -> tuple[int, str, OffloadResult]:
        if cancel_event is not None and cancel_event.is_set():
            raise OffloadCancelledError("Offload batch cancelled by client.")
        label = str(spec.get("label") or f"task-{idx + 1}")
        scene_name = str(spec.get("scene") or spec.get("mode") or "research")
        task_cwd = spec.get("cwd") or default_cwd
        task_real = pathlib.Path(os.path.realpath(os.path.abspath(task_cwd or os.getcwd())))
        task_domain = git_toplevel(str(task_real)) or task_real
        task_worktree = bool(spec.get("worktree", False))
        skip_ro_git = False
        skip_scoped_write_git = False
        other_write_scopes: list[str] = []
        batch_warns: list[str] = []
        try:
            sc_obj = get_scene(scene_name, cwd=str(task_real))
            if write_domains and sc_obj.access == "read":
                if any(_paths_overlap(task_domain, dom) for _, dom, _ in write_domains):
                    skip_ro_git = True
                    batch_warns.append("[READ_ONLY_GIT_CHECK_DEFERRED: concurrent write task active in same repo]")
            elif sc_obj.access == "write" and not task_worktree:
                for other_idx, other_dom, other_files in write_domains:
                    if other_idx == idx:
                        continue
                    if _paths_overlap(task_domain, other_dom):
                        if not other_files:
                            skip_scoped_write_git = True
                            break
                        other_write_scopes.extend(str(p) for p in other_files)
        except ValueError:
            pass
        try:
            res = run_offload(
                prompt=str(spec.get("prompt") or ""),
                scene=scene_name,
                cwd=task_cwd,
                backend=spec.get("backend"),
                files=spec.get("files"),
                web=bool(spec.get("web", False)),
                fff=spec.get("fff"),
                allow_read=bool(spec.get("allow_read", False)),
                context_files=bool(spec.get("context_files", False)),
                session_id=spec.get("session_id"),
                model=spec.get("model"),
                thinking=spec.get("thinking"),
                allow_brain=bool(spec.get("allow_brain", False)),
                allow_default_model=bool(spec.get("allow_default_model", False)),
                allow_external=bool(spec.get("allow_external", False)),
                worktree=task_worktree,
                verify_cmd=spec.get("verify_cmd"),
                max_chars=spec.get("max_chars"),
                timeout=spec.get("timeout"),
                force=bool(spec.get("force", False)),
                extra_warnings=batch_warns or None,
                _skip_read_only_git_check=skip_ro_git,
                _skip_scoped_write_git_check=skip_scoped_write_git,
                _other_write_scopes=other_write_scopes or None,
                _in_batch=True,
                cancel_event=cancel_event,
            )
        except OffloadCancelledError:
            raise
        except Exception as exc:
            res = OffloadResult(
                ok=False,
                scene=scene_name,
                access="read",
                backend=str(spec.get("backend") or "auto"),
                model=str(spec.get("model") or "unknown"),
                thinking=str(spec.get("thinking") or "unknown"),
                text=str(exc),
                error=type(exc).__name__,
            )
        return idx, label, res

    done_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_one, i, t) for i, t in enumerate(tasks)]
        for fut in concurrent.futures.as_completed(futs):
            idx, label, res = fut.result()
            results[idx] = (label, res)
            done_count += 1
            if on_progress is not None:
                try:
                    on_progress({"done": done_count, "total_tasks": len(tasks), "last_label": label})
                except Exception:
                    pass

    return [r for r in results if r is not None]


def format_ao_receipt(*args: Any, **kwargs: Any) -> str:
    """Compatibility wrapper delegating copy-ready ⚡ AO receipt formatting to leaf ``i18n.py``."""
    from i18n import format_ao_receipt as _format_ao_receipt

    return _format_ao_receipt(*args, **kwargs)


def format_batch_for_brain(
    items: list[tuple[str, OffloadResult]],
    *,
    wall_ms: int | None = None,
    update_notice: str | None = None,
    lang: str | None = None,
) -> str:
    from i18n import format_batch_summary

    return format_batch_summary(
        items, wall_ms=wall_ms, update_notice=update_notice, user_config=load_user_config(), lang=lang
    )


def format_discovery(cwd: str | None = None, *, lang: str = "en") -> str:
    return _setup_wizard.format_discovery(
        cwd=cwd, lang=lang, discover_backends_fn=discover_backends
    )


def _run_smoke_probe(backend_name: str, model: str | None, timeout: int = 25) -> dict[str, Any]:
    return _setup_wizard._run_smoke_probe(
        backend_name,
        model,
        timeout=timeout,
        resolve_backend_fn=resolve_backend,
        run_subprocess_fn=_run_subprocess_pgkill,
        call_api_fn=call_api_backend,
    )


def run_setup(
    *,
    write: bool = False,
    smoke: bool = False,
    default_backend: str | None = None,
    bind: list[str] | None = None,
    timeout: int = 8,
    smoke_timeout: int = 25,
    brain_model: str | None = None,
    worker_pool: list[str] | None = None,
    fast_pool: list[str] | None = None,
    review_pool: list[str] | None = None,
    brain_billing: str | None = None,
    worker_billing: str | None = None,
    probe: bool = False,
    probe_timeout: float = 2.0,
) -> dict[str, Any]:
    return _setup_wizard.run_setup(
        write=write,
        smoke=smoke,
        default_backend=default_backend,
        bind=bind,
        timeout=timeout,
        smoke_timeout=smoke_timeout,
        brain_model=brain_model,
        worker_pool=worker_pool,
        fast_pool=fast_pool,
        review_pool=review_pool,
        brain_billing=brain_billing,
        worker_billing=worker_billing,
        probe=probe,
        probe_timeout=probe_timeout,
        scan_all_backends_fn=scan_all_backends,
        smoke_probe_fn=_run_smoke_probe,
        load_user_config_fn=load_user_config,
    )


def build_show_payload(cwd: str | None = None) -> dict[str, Any]:
    return _setup_wizard.build_show_payload(
        cwd=cwd,
        load_user_config_fn=load_user_config,
        discover_backends_fn=discover_backends,
    )
