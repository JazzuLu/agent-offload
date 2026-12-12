#!/usr/bin/env python3
"""Core multi-backend, scene-driven offloading engine for agent-offload (v1.0).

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

import argparse
import codecs
import concurrent.futures
import contextlib
import hashlib
import json
import os
import pathlib
import re
import selectors
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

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
    save_user_config,
    scan_all_backends,
    user_config_path,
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

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
_DEFAULT_STATE_ROOT = default_state_root()
STATE_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_STATE_DIR", str(_DEFAULT_STATE_ROOT / "state")))
LOG_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_LOG_DIR", str(_DEFAULT_STATE_ROOT / "logs")))
SESSION_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_SESSION_DIR", str(_DEFAULT_STATE_ROOT / "sessions")))

LOG_RETENTION_DAYS = 7
LOG_MAX_FILES = 200
SESSION_RETENTION_SECONDS = 3600
SESSION_MAX_FILES = 50
ROUNDS_TTL_SECONDS = 7200
ROUNDS_MAX_ENTRIES = 500
GIT_HASH_MAX_FILES = 200
GIT_HASH_MAX_BYTES = 2 * 1024 * 1024

DEFAULT_TIMEOUTS = {"read": 150, "write": 150, "fast": 60}
BREAKER_TTL_SECONDS = 1800
BREAKER_FAILURE_THRESHOLD = 2

_BREAKER_THREAD_LOCK = threading.Lock()


class OffloadPolicyError(ValueError):
    """Raised when an offload request violates routing, overlap, or safety policy."""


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
    cost_usd: float = 0.0
    shielded_tokens: int | None = None
    est_saved_usd: float = 0.0
    stop_reason: str | None = None
    turn_durations_ms: list[int] = field(default_factory=list)
    session_id: str | None = None
    resume_id: str | None = None
    dirty_tree: str | None = None
    truncated: bool = False
    log_path: str | None = None
    trace_path: str | None = None
    circuit_breaker_tripped: bool = False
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
    round_num: int = 0
    worktree_path: str | None = None

    def format_for_brain(self) -> str:
        parts: list[str] = []
        if self.circuit_breaker_tripped:
            parts.append("[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]")
        elif self.read_only_violation:
            parts.append("[READ_ONLY_VIOLATION]")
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
        footer = (
            f"[offload:{self.scene} | backend={self.backend} | model={model_label} | {sec:.1f}s | "
            f"turns={self.turns} | tools={self.tool_calls} | {tok_part}{shielded_part}{cost_part}{status_part} | "
            f"session={sess}{trace_part}]"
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
        target_model = f"{self.model}:{self.thinking}" if self.model else f"default:{self.thinking}"
        target = f"{self.backend}/{target_model}"
        status_note = ""
        if self.needs_brain_decision:
            status_note = "escalated"
        elif self.partial:
            status_note = "partial"
        elif not self.ok:
            status_note = "failed"
        parts.append(
            format_ao_receipt(
                1,
                [target],
                duration_ms=self.duration_ms,
                shielded_tokens=self.shielded_tokens or 0,
                cost_usd=self.cost_usd,
                label="worker",
                status_note=status_note,
            )
        )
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
            "stop_reason": self.stop_reason,
            "turn_durations_ms": self.turn_durations_ms,
            "session_id": self.session_id,
            "resume_id": self.resume_id,
            "dirty_tree": self.dirty_tree,
            "truncated": self.truncated,
            "log_path": self.log_path,
            "trace_path": self.trace_path,
            "circuit_breaker_tripped": self.circuit_breaker_tripped,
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
        }


def _fmt_k(n: int) -> str:
    return f"{n / 1000.0:.1f}k" if n >= 1000 else str(n)


def _sanitize_session_id(session_id: str | None) -> str | None:
    if not session_id:
        return None
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "-", session_id.strip())
    return cleaned[:64] if cleaned else None


def _ensure_private_dir(path: pathlib.Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def resolve_model_and_thinking(
    scene: SceneSpec,
    backend: BackendInfo,
    *,
    model_override: str | None = None,
    thinking_override: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
) -> tuple[str | None, str]:
    default_model = (
        (backend.default_fast_model or backend.default_worker_model)
        if scene.tier == "fast"
        else backend.default_worker_model
    )
    model = (model_override or default_model or "").strip() or None
    explicit_thinking = (thinking_override or "").strip()
    thinking = (explicit_thinking or scene.default_thinking or ("low" if scene.tier == "fast" else "high")).strip().lower()

    if not model and backend.name != "custom" and not allow_default_model:
        offload_script = pathlib.Path(__file__).resolve()
        tier_key = "fast_model" if scene.tier == "fast" else "worker_model"
        hint = NON_LISTABLE_HINTS.get(backend.name)
        cfg_exists = user_config_path().exists()
        if hint or cfg_exists:
            bind_ex = hint["bind_example"] if hint else f"{backend.name}=<cheap-model>"
            fix_line = (
                f"Fix: bind a cheap model via `python3 {offload_script} setup --bind {bind_ex} --write`, "
                f"set `backends.{backend.name}.{tier_key}` in `{user_config_path()}`, "
                "or pass `--model <cheap-model>` / `--allow-default-model` explicitly."
            )
        else:
            fix_line = (
                f"Fix: run `python3 {offload_script} setup --write`, "
                f"bind `backends.{backend.name}.{tier_key}` in `{user_config_path()}`, "
                "or pass `--model <cheap-model>` / `--allow-default-model` explicitly."
            )
        raise OffloadPolicyError(
            f"Blocked unbound default model on backend '{backend.name}' (tier={scene.tier}): "
            "omitting `--model` risks silently burning the CLI's flagship default model.\n"
            + fix_line
        )

    if model and not allow_brain:
        hit, bad = is_forbidden_model(model)
        if hit:
            raise OffloadPolicyError(
                f"Blocked model {model!r}: offloading from Brain to frontier tier {bad!r} burns quota twice. "
                "Use a cheap worker/fast model (or pass allow_brain=True explicitly)."
            )

    if thinking not in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
        raise OffloadPolicyError(f"Unsupported thinking level: {thinking!r}")

    # Thinking-cliff protection: never allow disabling reasoning (off/minimal) on worker scenes,
    # and guard low default_thinking when not explicitly overridden — clamp to "medium" (never silently
    # escalate explicit thinking="low" back up to "high").
    if scene.tier == "worker":
        if thinking in ("off", "minimal"):
            thinking = "medium"
        elif thinking == "low" and not explicit_thinking:
            thinking = "medium"

    return model, thinking


def _task_fingerprint(scene: str, backend: str, cwd: str, prompt: str, session_id: str | None) -> str:
    norm = re.sub(r"\s+", " ", prompt.strip().lower())
    raw = f"{scene}|{backend}|{os.path.realpath(cwd)}|{session_id or ''}|{norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _error_signature(error: str | None, text: str) -> str:
    basis = f"{error or ''}|{(text or '')[:240]}"
    norm = re.sub(r"\b\d+\b", "N", re.sub(r"\s+", " ", basis.strip().lower()))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _breaker_path() -> pathlib.Path:
    _ensure_private_dir(STATE_DIR)
    return STATE_DIR / "breaker.json"


@contextlib.contextmanager
def _breaker_lock():
    with _BREAKER_THREAD_LOCK:
        _ensure_private_dir(STATE_DIR)
        lock_file = STATE_DIR / "breaker.lock"
        fh = None
        try:
            fh = lock_file.open("a+", encoding="utf-8")
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except Exception:
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
                fh = None
        try:
            yield
        finally:
            if fh is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
                try:
                    fh.close()
                except Exception:
                    pass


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


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    _ensure_private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _save_breaker_state(state: dict[str, Any]) -> None:
    _atomic_write_json(_breaker_path(), state)


def _rounds_path() -> pathlib.Path:
    _ensure_private_dir(STATE_DIR)
    return STATE_DIR / "rounds.json"


def _session_index_path() -> pathlib.Path:
    _ensure_private_dir(STATE_DIR)
    return STATE_DIR / "session-index.json"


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


def _gc_old_logs() -> None:
    try:
        entries = list(LOG_DIR.glob("*.md"))
        if len(entries) <= LOG_MAX_FILES:
            cutoff = time.time() - LOG_RETENTION_DAYS * 86400
            for p in entries:
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass
            return
        entries.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
        for p in entries[LOG_MAX_FILES:]:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass


def _gc_old_sessions() -> None:
    try:
        if not SESSION_DIR.exists():
            return
        entries = list(SESSION_DIR.rglob("*.jsonl"))
        cutoff = time.time() - SESSION_RETENTION_SECONDS
        survivors: list[tuple[float, pathlib.Path]] = []
        for p in entries:
            try:
                mt = p.stat().st_mtime
                if mt < cutoff:
                    p.unlink(missing_ok=True)
                else:
                    survivors.append((mt, p))
            except OSError:
                pass
        if len(survivors) > SESSION_MAX_FILES:
            survivors.sort(key=lambda item: item[0], reverse=True)
            for _, p in survivors[SESSION_MAX_FILES:]:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
    except Exception:
        pass


def _hash_small_file(path: pathlib.Path) -> str | None:
    return hash_small_file(path, max_bytes=GIT_HASH_MAX_BYTES)


def _snapshot_git_state(work_dir: str) -> dict[str, Any]:
    """Capture `git --no-optional-locks status --porcelain` + SHA-256 hashes of dirty files."""
    return snapshot_git_state(
        work_dir,
        max_files=GIT_HASH_MAX_FILES,
        max_bytes=GIT_HASH_MAX_BYTES,
    )


def _diff_git_state(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return diff_workspace_snapshots(before, after)


def _git_dirty_summary(work_dir: str, max_lines: int = 12) -> str | None:
    return git_dirty_summary(work_dir, max_lines=max_lines)


def _internal_offload_paths() -> list[pathlib.Path]:
    """Return resolved internal state/log/session/audit/budget paths to exclude from workspace snapshots."""
    import budget as _budget

    internal: list[pathlib.Path] = []
    for p in (
        STATE_DIR,
        LOG_DIR,
        SESSION_DIR,
        resolve_audit_path(STATE_DIR),
        _budget.resolve_budget_path(STATE_DIR),
        _budget.resolve_budget_path(STATE_DIR).with_name("budget.json.lock"),
    ):
        try:
            internal.append(pathlib.Path(p).resolve())
        except OSError:
            pass
    return internal


def _save_log(prefix: str, content: str) -> str:
    _ensure_private_dir(LOG_DIR)
    ts = time.strftime("%Y%m%d-%H%M%S")
    path = LOG_DIR / f"{ts}-{prefix}-{uuid.uuid4().hex[:6]}.md"
    path.write_text(redact_secrets(content), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    _gc_old_logs()
    return str(path)


def truncate_output(text: str, max_chars: int, prefix: str) -> tuple[str, bool, str | None]:
    if len(text) <= max_chars:
        return text, False, None
    log_path = _save_log(prefix, text)
    marker_reserve = 64
    budget = max(40, max_chars - marker_reserve)
    head_budget = int(budget * 0.68)
    tail_budget = max(20, budget - head_budget)

    # Prefer cutting cleanly on line boundaries when feasible
    nl_head = text.rfind("\n", 0, head_budget)
    head_cut = nl_head if nl_head >= max(1, int(head_budget * 0.4)) else head_budget
    head = text[:head_cut].rstrip()

    raw_tail_start = max(head_cut, len(text) - tail_budget)
    nl_tail = text.find("\n", raw_tail_start)
    tail_start = (nl_tail + 1) if (nl_tail != -1 and len(text) - (nl_tail + 1) >= max(1, int(tail_budget * 0.35))) else raw_tail_start
    tail = text[tail_start:].lstrip()

    omitted = max(0, len(text) - len(head) - len(tail))
    marker = f"\n\n... [omitted {omitted} chars] ...\n\n"
    trimmed = f"{head}{marker}{tail}"
    if len(trimmed) > max_chars:
        avail = max(16, max_chars - len(marker))
        h2 = int(avail * 0.68)
        t2 = max(0, avail - h2)
        head = text[:h2].rstrip()
        tail = text[-t2:].lstrip() if t2 > 0 else ""
        omitted = max(0, len(text) - len(head) - len(tail))
        marker = f"\n\n... [omitted {omitted} chars] ...\n\n"
        trimmed = f"{head}{marker}{tail}"[:max_chars]
    return trimmed, True, log_path


def _apply_stop_reason_status(
    stop_reason: str | None,
    err: str | None,
    warnings: list[str],
) -> tuple[str | None, bool]:
    """Surface explicit model refusal errors and token-limit truncation warnings."""
    if is_refusal_stop_reason(stop_reason) and not err:
        err = f"model_refusal: request refused by model (stop_reason={stop_reason})"
    stop_truncated = is_truncation_stop_reason(stop_reason)
    if stop_truncated:
        warnings.append(
            f"Output truncated by model token limit (stop_reason={stop_reason})."
        )
    return err, stop_truncated


def _extract_text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        item["text"] for item in content
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
    ).strip()


def _extract_tool_calls(content: Any) -> list[str]:
    if not isinstance(content, list):
        return []
    calls: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") in ("toolCall", "tool_use"):
            name = item.get("name") or "tool"
            args = item.get("arguments") or item.get("input") or {}
            calls.append(f"{name}({json.dumps(args, ensure_ascii=False)[:160]})")
    return calls


def parse_pi_ndjson(raw_stdout: str) -> dict[str, Any]:
    last_text = ""
    turns = 0
    tool_calls = 0
    edit_write_calls = 0
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    cache_write_tokens = 0
    cost_usd = 0.0
    duration_ms = 0
    turn_durations_ms: list[int] = []
    stop_reason = None
    error_msg = None
    text_deltas: list[str] = []
    current_turn_deltas: list[str] = []
    thinking_chars = 0
    wrapup_triggered = False
    trace_lines: list[str] = []
    last_tool: str | None = None
    in_flight_tool: str | None = None
    pending_assistant_msg: dict[str, Any] | None = None

    def _cw(u: dict[str, Any]) -> int:
        return int(u.get("cacheWrite") or u.get("cacheCreation") or u.get("cache_creation_input_tokens") or 0)

    for line in raw_stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type")
        if etype == "message_start":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                current_turn_deltas.clear()
        elif etype == "message_update":
            ame = ev.get("assistantMessageEvent") or {}
            if ame.get("type") == "text_delta" and isinstance(ame.get("delta"), str):
                text_deltas.append(ame["delta"])
                current_turn_deltas.append(ame["delta"])
            elif ame.get("type") == "thinking_delta" and isinstance(ame.get("delta"), str):
                thinking_chars += len(ame["delta"])
        elif etype == "message_end":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                pending_assistant_msg = msg
                current_turn_deltas.clear()
        elif etype == "tool_execution_start":
            sig = f"{ev.get('toolName') or 'tool'}({json.dumps(ev.get('args') or {}, ensure_ascii=False)[:140]})"
            in_flight_tool = sig
            last_tool = sig
        elif etype == "tool_execution_end":
            in_flight_tool = None
            res_obj = ev.get("result")
            if isinstance(res_obj, dict):
                for item in res_obj.get("content") or []:
                    if isinstance(item, dict) and "WRAP_UP_NOW" in str(item.get("text") or ""):
                        wrapup_triggered = True
                        break
        elif etype == "turn_end":
            turns += 1
            pending_assistant_msg = None
            in_flight_tool = None
            current_turn_deltas.clear()
            msg = ev.get("message") or {}
            usage = msg.get("usage") or {}
            input_tokens += int(usage.get("input") or 0)
            output_tokens += int(usage.get("output") or 0)
            cache_read_tokens += int(usage.get("cacheRead") or 0)
            cache_write_tokens += _cw(usage)
            cost_usd += float((usage.get("cost") or {}).get("total") or 0.0)
            turn_dur = int(msg.get("durationMs") or 0)
            duration_ms += turn_dur
            turn_durations_ms.append(turn_dur)
            stop_reason = msg.get("stopReason") or stop_reason
            if msg.get("errorMessage"):
                error_msg = str(msg.get("errorMessage"))
            tool_results = ev.get("toolResults") or []
            tool_calls += len(tool_results)
            dur_tag = f" ({turn_dur / 1000.0:.1f}s)" if turn_dur > 0 else ""
            for tc in _extract_tool_calls(msg.get("content")):
                trace_lines.append(f"T{turns}{dur_tag} CALL: {tc}")
                last_tool = tc
                if tc.startswith(("edit(", "write(")):
                    edit_write_calls += 1
            for tr in tool_results:
                if isinstance(tr, dict):
                    tname = tr.get("toolName") or tr.get("name") or "tool"
                    trace_lines.append(f"T{turns} RES : {tname} ({'ERROR' if tr.get('isError') else 'ok'})")
            extracted = _extract_text_blocks(msg.get("content"))
            if extracted:
                last_text = extracted
        elif etype == "agent_end":
            for m in reversed(ev.get("messages") or []):
                if m.get("role") == "assistant":
                    extracted = _extract_text_blocks(m.get("content"))
                    if extracted:
                        last_text = extracted
                        break
        elif etype == "error":
            error_msg = str(ev.get("message") or ev.get("error") or ev)

    if pending_assistant_msg is not None:
        turns += 1
        usage = pending_assistant_msg.get("usage") or {}
        input_tokens += int(usage.get("input") or 0)
        output_tokens += int(usage.get("output") or 0)
        cache_read_tokens += int(usage.get("cacheRead") or 0)
        cache_write_tokens += _cw(usage)
        cost_usd += float((usage.get("cost") or {}).get("total") or 0.0)
        turn_dur = int(pending_assistant_msg.get("durationMs") or 0)
        duration_ms += turn_dur
        turn_durations_ms.append(turn_dur)
        stop_reason = pending_assistant_msg.get("stopReason") or stop_reason
        dur_tag = f" ({turn_dur / 1000.0:.1f}s)" if turn_dur > 0 else ""
        for tc in _extract_tool_calls(pending_assistant_msg.get("content")):
            trace_lines.append(f"T{turns}{dur_tag} CALL (in-flight): {tc}")
            last_tool = tc
            tool_calls += 1
            if tc.startswith(("edit(", "write(")):
                edit_write_calls += 1
        extracted = _extract_text_blocks(pending_assistant_msg.get("content"))
        if extracted:
            last_text = extracted
    elif in_flight_tool:
        trace_lines.append(f"T{turns + 1} IN-FLIGHT: {in_flight_tool}")

    in_progress_text = "".join(current_turn_deltas).strip()
    if in_progress_text and (not last_text or len(in_progress_text) >= 40):
        last_text = in_progress_text
    elif not last_text and text_deltas:
        last_text = "".join(text_deltas)

    return {
        "text": last_text,
        "turns": turns,
        "tool_calls": tool_calls,
        "edit_write_calls": edit_write_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
        "cost_usd": cost_usd,
        "duration_ms": duration_ms,
        "turn_durations_ms": turn_durations_ms,
        "stop_reason": stop_reason,
        "error": error_msg,
        "trace_lines": trace_lines,
        "last_tool": last_tool,
        "in_flight_tool": in_flight_tool,
        "thinking_chars": thinking_chars,
        "wrapup_triggered": wrapup_triggered,
        "backend_session_id": None,
    }


def _write_trace_card(
    scene: str,
    backend: str,
    model: str,
    thinking: str,
    cwd: str,
    prompt: str,
    parsed: dict[str, Any],
    session_id: str | None,
) -> str:
    trace_block = "\n".join(parsed.get("trace_lines") or ["(no tool calls)"])
    inp = int(parsed.get("input_tokens") or 0)
    cr = int(parsed.get("cache_read_tokens") or 0)
    cw = int(parsed.get("cache_write_tokens") or 0)
    out = int(parsed.get("output_tokens") or 0)
    total_in = inp + cr + cw
    hit_pct = int(round(100.0 * cr / max(1, total_in))) if total_in > 0 else 0
    durs = ", ".join(f"{d}ms" for d in (parsed.get("turn_durations_ms") or [])) or "n/a"
    body = (
        f"# Agent Offload Trace Card\n\n"
        f"- Scene: `{scene}` | Backend: `{backend}` | Model: `{model or 'default'}:{thinking}`\n"
        f"- CWD: `{cwd}` | Session: `{session_id or 'ephemeral'}`\n"
        f"- Turns: {parsed['turns']} | Tools: {parsed['tool_calls']} | Stop: `{parsed.get('stop_reason') or 'unknown'}`\n"
        f"- Tokens: {total_in} total_in (uncached={inp}, cache_read={cr}, cache_write={cw}, hit={hit_pct}%) / {out} out\n"
        f"- Cost USD: ${float(parsed.get('cost_usd') or 0.0):.6f} | Turn Durations: {durs}\n\n"
        f"## Brief\n\n{prompt.strip()}\n\n"
        f"## Tool Trace\n\n```text\n{trace_block}\n```\n\n"
        f"## Full Output\n\n{parsed['text']}\n"
    )
    return _save_log(f"trace-{scene}", body)


def _decode_stream(data: str | bytes | None) -> str:
    if data is None:
        return ""
    return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)


PARTIAL_HARVEST_MIN_CHARS = 200
TOOL_BATCH_BUFFER_SEC = 8


def _compute_wrapup_budget(timeout_sec: int, max_chars: int) -> dict[str, int]:
    """Compute wrap-up gate timings leaving headroom for reasoning spikes and brief synthesis (#56)."""
    t = max(15, int(timeout_sec))
    buffer_sec = min(TOOL_BATCH_BUFFER_SEC, max(2, t // 5))
    brief_sec = min(45, max(30, int(t * 0.34))) if t >= 60 else max(10, int(t * 0.35))
    wrapup_sec = max(10, t - buffer_sec - brief_sec)
    # Keep sum exact (wrapup + buffer + brief == t) even on small timeouts near 60s.
    if wrapup_sec + buffer_sec + brief_sec > t:
        brief_sec = max(10, t - buffer_sec - wrapup_sec)
    hard_grace_sec = min(20, max(8, int(brief_sec * 0.4)))
    warn_before_sec = min(15, max(6, int(wrapup_sec * 0.25)))
    return {
        "buffer_sec": buffer_sec,
        "brief_sec": brief_sec,
        "wrapup_sec": wrapup_sec,
        "hard_grace_ms": hard_grace_sec * 1000,
        "warn_before_ms": warn_before_sec * 1000,
        "brief_max_chars": max(600, min(int(max_chars), 2400)),
    }


class _StreamHarvester:
    """Continuously drains subprocess stdout/stderr on daemon threads so timeout/cancel never drops streamed output."""

    def __init__(
        self,
        proc: subprocess.Popen[bytes],
        use_pg: bool,
        on_stdout_chunk: Callable[[str], None] | None = None,
    ) -> None:
        self._proc = proc
        self._use_pg = use_pg
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._out_chunks: list[str] = []
        self._err_chunks: list[str] = []
        self._out_eof = False
        self._err_eof = False
        self._threads: list[threading.Thread] = []
        if proc.stdout is not None:
            t_out = threading.Thread(
                target=self._drain_stream,
                args=(proc.stdout, self._out_chunks, True, on_stdout_chunk),
                daemon=True,
                name=f"offload-stdout-{proc.pid}",
            )
            t_out.start()
            self._threads.append(t_out)
        if proc.stderr is not None:
            t_err = threading.Thread(
                target=self._drain_stream,
                args=(proc.stderr, self._err_chunks, False, None),
                daemon=True,
                name=f"offload-stderr-{proc.pid}",
            )
            t_err.start()
            self._threads.append(t_err)

    def _drain_stream(
        self,
        stream: Any,
        chunks: list[str],
        is_stdout: bool,
        on_chunk: Callable[[str], None] | None,
    ) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            fd = stream.fileno()
        except (OSError, ValueError):
            return
        sel = selectors.DefaultSelector()
        try:
            sel.register(fd, selectors.EVENT_READ)
            post_stop_reads = 0
            while True:
                stopping = self._stop.is_set()
                if stopping and post_stop_reads >= 8:
                    break
                wait_sec = 0.0 if stopping else 0.05
                events = sel.select(timeout=wait_sec)
                if not events:
                    if stopping:
                        break
                    continue
                if stopping:
                    post_stop_reads += 1
                try:
                    data = os.read(fd, 8192)
                except OSError:
                    break
                if not data:
                    tail = decoder.decode(b"", final=True)
                    if tail:
                        with self._lock:
                            chunks.append(tail)
                        if on_chunk is not None:
                            try:
                                on_chunk(tail)
                            except Exception:
                                pass
                    with self._lock:
                        if is_stdout:
                            self._out_eof = True
                        else:
                            self._err_eof = True
                    break
                text = decoder.decode(data, final=False)
                if text:
                    with self._lock:
                        chunks.append(text)
                    if on_chunk is not None:
                        try:
                            on_chunk(text)
                        except Exception:
                            pass
        finally:
            sel.close()

    def snapshot(self) -> tuple[str, str]:
        with self._lock:
            return "".join(self._out_chunks), "".join(self._err_chunks)

    def terminate(self, grace: float = 1.0) -> None:
        proc = self._proc
        if proc.poll() is None:
            try:
                if self._use_pg:
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                try:
                    if self._use_pg:
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except (ProcessLookupError, PermissionError, OSError):
                    try:
                        proc.kill()
                    except Exception:
                        pass
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass

    def finalize(self, drain_timeout: float = 0.5, *, stop_immediately: bool = False) -> tuple[str, str]:
        if stop_immediately:
            self._stop.set()
        deadline = time.monotonic() + max(0.05, drain_timeout)
        for t in self._threads:
            rem = max(0.0, deadline - time.monotonic())
            t.join(timeout=rem)
        if any(t.is_alive() for t in self._threads):
            self._stop.set()
            for t in self._threads:
                t.join(timeout=0.3)
        for stream in (self._proc.stdout, self._proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        return self.snapshot()


def _run_subprocess_pgkill(
    cmd: list[str],
    cwd: str,
    env: dict[str, str],
    timeout: int,
    *,
    on_stdout_chunk: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    use_pg = hasattr(os, "killpg")
    proc: subprocess.Popen[bytes] = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=use_pg,
    )
    harvester = _StreamHarvester(proc, use_pg=use_pg, on_stdout_chunk=on_stdout_chunk)
    try:
        proc.wait(timeout=timeout)
        stdout, stderr = harvester.finalize(drain_timeout=0.5)
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        harvester.terminate(grace=1.0)
        partial_out, partial_err = harvester.finalize(drain_timeout=0.3, stop_immediately=True)
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout, output=partial_out, stderr=partial_err)
    except BaseException:
        # SIGTERM/SystemExit and any other escape must still kill the inner CLI
        # session. The worker's own session is a different process group, so a
        # cancel that only signals the worker would otherwise orphan this child.
        if proc.poll() is None:
            harvester.terminate(grace=1.0)
            harvester.finalize(drain_timeout=0.3, stop_immediately=True)
        raise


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
        append_audit_event(event, audit_path=resolve_audit_path(STATE_DIR))
    except Exception:
        pass


def _record_budget_safe(
    event: dict[str, Any],
    *,
    session_key: str | None = None,
    cwd: str | None = None,
) -> None:
    try:
        if event.get("event") != "run":
            return
        import budget as _budget
        tokens = int(((event.get("worker_tokens") or {}).get("total")) or 0)
        cost_usd = float(event.get("worker_cost_usd") or 0.0)
        outcome = str(event.get("outcome") or "")
        # Pre-execution blocks never spawned a billable worker; do not inflate unmetered counts.
        if (
            tokens == 0
            and cost_usd == 0.0
            and outcome in ("circuit_breaker_tripped", "config_error", "max_rounds_exceeded")
        ):
            return
        backend_name = str(event.get("backend") or "unknown")
        raw_metered = event.get("metered")
        metered = bool(tokens > 0 or cost_usd > 0.0) if raw_metered is None else bool(raw_metered)
        _budget.record_spend(
            backend=backend_name,
            cost_usd=cost_usd,
            tokens=tokens,
            metered=metered,
            session_key=_sanitize_session_id(session_key),
            cwd=os.path.abspath(cwd or os.getcwd()),
            budget_path=_budget.resolve_budget_path(STATE_DIR),
        )
    except Exception:
        pass


_VERIFIED_TAG_RE = re.compile(r"\[VERIFIED\]", re.IGNORECASE)
_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_CITED_PATH_LINE_RE = re.compile(
    r"(?<![A-Za-z0-9_./\\-])"
    r"((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+|"
    r"[A-Za-z0-9_-]+\.(?:py|ts|tsx|js|jsx|mjs|cjs|md|json|ya?ml|toml|sh|go|rs|java|kt|c|h|cpp|hpp|rb|php|css|html|sql|txt|cfg|ini|xml))"
    r":(\d+)(?:-(\d+))?"
)
_API_NEVER_INLINE_SCENES: frozenset[str] = frozenset({
    "review-diff",
    "check-plan",
    "fact-check",
    "independent-plan",
    "exec",
})


def verify_cited_paths(text: str, cwd: str) -> list[str]:
    """Verify local `path:line` pointers cited on `[VERIFIED]` lines against `cwd`.

    Command outputs and URLs without local `path:line` pointers are ignored (zero
    false positives); missing files or out-of-range line numbers are returned as
    concise failure descriptions so Brain sees an explicit `[UNVERIFIED_PATH]` flag.
    """
    if not text or not cwd:
        return []
    try:
        root = pathlib.Path(cwd).expanduser().resolve()
    except OSError:
        return []
    if not root.is_dir():
        return []

    line_counts: dict[pathlib.Path, int] = {}
    issues: list[str] = []
    seen: set[str] = set()

    for raw_line in text.splitlines():
        if not _VERIFIED_TAG_RE.search(raw_line):
            continue
        cleaned = _URL_STRIP_RE.sub("", raw_line)
        for m in _CITED_PATH_LINE_RE.finditer(cleaned):
            rel_str, start_s, end_s = m.group(1), m.group(2), m.group(3)
            start_ln = int(start_s)
            end_ln = int(end_s) if end_s else None
            label = f"{rel_str}:{start_ln}" + (f"-{end_ln}" if end_ln is not None else "")
            if label in seen:
                continue
            seen.add(label)

            try:
                cand = (root / rel_str).resolve()
                cand.relative_to(root)
            except (OSError, ValueError):
                issues.append(f"{label} (outside workspace)")
                continue

            if not cand.is_file():
                issues.append(f"{label} (file not found)")
                continue

            if cand not in line_counts:
                try:
                    line_counts[cand] = len(cand.read_text(encoding="utf-8", errors="replace").splitlines())
                except OSError:
                    issues.append(f"{label} (unreadable)")
                    continue
            total = line_counts[cand]
            if start_ln < 1 or start_ln > total:
                issues.append(f"{label} (line {start_ln} > {total})")
            elif end_ln is not None and (end_ln < start_ln or end_ln > total):
                issues.append(f"{label} (invalid line range {start_ln}-{end_ln} for 1..{total})")
    return issues


def _check_api_tool_requirement(
    scene_spec: SceneSpec,
    files: list[str] | None,
    work_dir: str,
) -> None:
    """Reject tool-less `backend='api'` on tool-dependent scenes without complete inline context."""
    if not scene_spec.requires_tools:
        return
    if scene_spec.name in _API_NEVER_INLINE_SCENES:
        raise OffloadPolicyError(
            f"[API_REQUIRES_TOOLS] Scene '{scene_spec.name}' requires agent tools (git/search/web/repo inspection) "
            "that tool-less backend='api' cannot execute. Use a CLI worker backend (pi, claude, codex, opencode, gemini) "
            "or scene='fast'."
        )
    if not files:
        raise OffloadPolicyError(
            f"[API_REQUIRES_TOOLS] Scene '{scene_spec.name}' requires tools and no explicit files were supplied "
            "for complete inline context. Pass a tool-capable CLI backend, use scene='fast', or supply explicit small files."
        )
    root = pathlib.Path(work_dir).resolve()
    total_bytes = 0
    for f in files:
        raw_p = pathlib.Path(f)
        cand = raw_p if raw_p.is_absolute() else (root / raw_p)
        try:
            resolved = cand.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise OffloadPolicyError(
                f"[API_REQUIRES_TOOLS] Target file {f!r} escapes workspace {work_dir!r}."
            ) from exc
        if resolved.is_dir():
            raise OffloadPolicyError(
                f"[API_REQUIRES_TOOLS] Scene '{scene_spec.name}' cannot inline directory {f!r} on tool-less backend='api'. "
                "Use a tool-capable CLI backend."
            )
        if not resolved.is_file():
            raise OffloadPolicyError(
                f"[API_REQUIRES_TOOLS] Target file {f!r} does not exist for inline context on backend='api'."
            )
        if is_sensitive_path(resolved):
            raise OffloadPolicyError(
                f"[API_REQUIRES_TOOLS] Target file {f!r} is blocked as a sensitive path on backend='api'."
            )
        try:
            size = resolved.stat().st_size
        except OSError as exc:
            raise OffloadPolicyError(
                f"[API_REQUIRES_TOOLS] Cannot stat target file {f!r} for backend='api'."
            ) from exc
        total_bytes += size
        if total_bytes > API_INLINE_MAX_BYTES:
            raise OffloadPolicyError(
                f"[API_REQUIRES_TOOLS] Declared files exceed backend='api' {API_INLINE_MAX_BYTES // 1024} KiB inline cap "
                f"for tool-dependent scene '{scene_spec.name}'. Use a tool-capable CLI backend."
            )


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
    extra_warnings: list[str] | None = None,
    _skip_read_only_git_check: bool = False,
    _skip_scoped_write_git_check: bool = False,
    _other_write_scopes: list[str] | None = None,
    _skip_round_check: bool = False,
    _round_num: int | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    _capture_stream: list[str] | None = None,
) -> OffloadResult:
    resolved_handoff_id: str | None = None
    effective_prompt = prompt

    role = "fast" if scene == "fast" else "worker"
    user_cfg = load_user_config()
    try:
        resolved_scene_access = get_scene(scene, cwd=cwd).access
    except Exception:
        resolved_scene_access = "write" if (scene or "").strip().lower() == "exec" else "read"

    candidates: list[dict[str, str]] = []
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
            else:
                filtered = list(pool)
                min_needed = 1
            if len(filtered) >= min_needed:
                # Never escalate to a flagship model as a "cheap" fallback.
                candidates = [e for e in filtered if not is_forbidden_model(e["model"])[0]]
                # Never auto-fallback on non-idempotent write scenes (keep primary pool model only).
                if resolved_scene_access == "write" and candidates:
                    candidates = candidates[:1]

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
            for idx, cand in enumerate(candidates):
                attempt_kwargs = dict(call_kwargs)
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
                    if idx < len(candidates) - 1:
                        outage = classify_outage_error(str(exc))
                        if outage:
                            if idx == 0:
                                primary_label = f"{cand['backend']}:{cand['model']}"
                            first_outage_reason = first_outage_reason or outage
                            continue
                    raise
                if res is None:  # pragma: no cover - defensive
                    continue
                if res.round_num > 0:
                    last_round_num = res.round_num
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
                )
                if outage is None:
                    # Not an outage: do not fall back, return this result as-is.
                    break
                prior_cost_usd += float(res.cost_usd or 0.0)
                prior_input_tokens += int(res.input_tokens or 0)
                prior_output_tokens += int(res.output_tokens or 0)
                prior_cache_read += int(res.cache_read_tokens or 0)
                prior_cache_write += int(res.cache_write_tokens or 0)
                if idx == 0:
                    primary_label = f"{cand['backend']}:{cand['model']}"
                first_outage_reason = first_outage_reason or outage
            if res is None:  # pragma: no cover - defensive
                raise RuntimeError("No offload candidate produced a result")
        else:
            res = _run_offload_impl(effective_prompt, backend=backend, model=model, **call_kwargs)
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
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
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
            )
            _record_audit_safe(cancel_evt)
            _record_budget_safe(cancel_evt, session_key=session_id, cwd=cwd)
        raise
    if resolved_handoff_id:
        res.handoff_from = resolved_handoff_id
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
    )
    res.shielded_tokens = evt["shielded_tokens"]
    res.est_saved_usd = evt["est_saved_usd"]
    _record_audit_safe(evt)
    _record_budget_safe(evt, session_key=session_id, cwd=cwd)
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
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    _capture_stream: list[str] | None = None,
) -> OffloadResult:
    wt_holder: dict[str, Any] = {"info": None, "keep": False}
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
            on_progress=on_progress,
            _capture_stream=_capture_stream,
            _wt_holder=wt_holder,
        )
    finally:
        if wt_holder["info"] is not None and not wt_holder["keep"]:
            remove_isolated_worktree(wt_holder["info"])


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
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    _capture_stream: list[str] | None = None,
    _wt_holder: dict[str, Any] | None = None,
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

    clean_verify_cmd = (verify_cmd or "").strip() or None
    if worktree and scene_spec.access != "write":
        raise OffloadPolicyError(
            f"`--worktree` is only supported for write scenes (got read-only scene '{scene_spec.name}')."
        )
    if clean_verify_cmd and scene_spec.access != "write":
        raise OffloadPolicyError(
            f"`--verify-cmd` is only supported for write scenes (got read-only scene '{scene_spec.name}')."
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

    if not worktree and scene_spec.trust == "scoped-write" and declared_scope:
        dirty_targets = check_target_files_dirty(work_dir, declared_scope)
        if dirty_targets:
            shown_dt = ", ".join(dirty_targets[:8])
            more_dt = f" (+{len(dirty_targets) - 8} more)" if len(dirty_targets) > 8 else ""
            policy_warnings.append(
                f"[DIRTY_TARGET_FILES] Declared target file(s) already have uncommitted edits: {shown_dt}{more_dt}. "
                "Use `--worktree` for isolated editing or verify `git diff` carefully."
            )

    budget_check = _budget.check_budget(
        load_user_config(),
        session_key=_sanitize_session_id(session_id),
        cwd=work_dir,
        budget_path=_budget.resolve_budget_path(STATE_DIR),
    )
    if not budget_check["allowed"]:
        raise OffloadPolicyError(str(budget_check["hard_block_reason"]))
    policy_warnings.extend(budget_check["warnings"])

    try:
        backend_info = resolve_backend(backend or scene_spec.preferred_backend)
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

    default_to = DEFAULT_TIMEOUTS["fast"] if scene_spec.tier == "fast" else DEFAULT_TIMEOUTS[scene_spec.access]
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

    effective_resume_id: str | None = clean_session
    if backend_info.name == "pi":
        if clean_session:
            _ensure_private_dir(SESSION_DIR)
            _gc_old_sessions()
        elif scene_spec.tier != "fast":
            _ensure_private_dir(SESSION_DIR)
            _gc_old_sessions()
            effective_resume_id = f"{scene_spec.name[0]}-{uuid.uuid4().hex[:8]}"

    sys_prompt = scene_spec.prompt_for_round(active_round)
    if scene_spec.tier != "fast" or scene_spec.trust in ("scoped-write", "external"):
        sys_prompt += "\n\n" + _trust.format_trust_prompt_constraint(scene_spec.trust, declared_scope)
    if scene_spec.tier != "fast":
        sys_prompt += (
            f"\n\nTime budget: ~{effective_timeout}s wall clock total. "
            "Keep exploration lean and finish with a concise final report before timeout."
        )

    final_prompt = prompt.strip()
    at_files: list[str] = []
    warnings: list[str] = list(extra_warnings or []) + policy_warnings

    if backend_info.name == "api":
        try:
            api_res = call_api_backend(
                sys_prompt=sys_prompt,
                user_prompt=final_prompt,
                model=resolved_model or "",
                cwd=work_dir,
                files=files,
                max_chars=effective_max_chars,
                timeout=effective_timeout,
                user_config=load_user_config(),
            )
        except ApiPolicyError as exc:
            if round_key:
                decrement_round(round_key)
            raise OffloadPolicyError(str(exc)) from exc

        warnings.extend(api_res.get("warnings") or [])
        parsed_api = api_res["parsed"]
        dur_ms = int(api_res.get("duration_ms") or parsed_api.get("duration_ms") or 0)
        stop_reason_api = parsed_api.get("stop_reason")
        api_err, stop_truncated = _apply_stop_reason_status(
            stop_reason_api, api_res.get("error"), warnings
        )
        if api_res.get("config_error"):
            if round_key:
                decrement_round(round_key)
            cfg_msg = f"Non-retryable configuration/auth error on backend 'api': {api_res['config_error']}."
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend="api",
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=cfg_msg,
                duration_ms=dur_ms,
                session_id=clean_session,
                config_error=True,
                error="config_error",
                warnings=warnings,
            )
        if api_res.get("timed_out"):
            err_msg = str(api_res.get("error") or f"API request timed out after {effective_timeout}s")
            record_breaker_outcome(
                fp, session_key, ok=False, err_sig=_error_signature("timeout", err_msg),
                err_msg=err_msg, access=scene_spec.access, cwd=work_dir,
            )
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend="api",
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=err_msg,
                duration_ms=dur_ms,
                session_id=clean_session,
                timed_out=True,
                error=err_msg,
                warnings=warnings,
            )
        if not api_res.get("ok") or is_refusal_stop_reason(stop_reason_api):
            err_msg = str(api_err or "api_error")
            record_breaker_outcome(
                fp, session_key, ok=False, err_sig=_error_signature(err_msg, ""),
                err_msg=err_msg, access=scene_spec.access, cwd=work_dir,
            )
            err_body = (parsed_api.get("text") or "").strip() or err_msg
            trimmed, char_truncated, _ = truncate_output(err_body, effective_max_chars, f"{scene_spec.name}-err-txt")
            return OffloadResult(
                ok=False,
                scene=scene_spec.name,
                access=scene_spec.access,
                backend="api",
                model=resolved_model or "default",
                thinking=resolved_thinking,
                text=trimmed,
                duration_ms=dur_ms,
                turns=parsed_api.get("turns", 0),
                tool_calls=0,
                input_tokens=parsed_api.get("input_tokens", 0),
                output_tokens=parsed_api.get("output_tokens", 0),
                cache_read_tokens=parsed_api.get("cache_read_tokens", 0),
                cache_write_tokens=parsed_api.get("cache_write_tokens", 0),
                cost_usd=parsed_api.get("cost_usd", 0.0),
                stop_reason=stop_reason_api,
                session_id=clean_session,
                truncated=char_truncated or stop_truncated,
                error=err_msg,
                warnings=warnings,
            )
        text = parsed_api["text"]
        unverified_paths = verify_cited_paths(text, work_dir) if scene_spec.tier != "fast" else []
        needs_decision = "[NEEDS_BRAIN_DECISION]" in text
        if not needs_decision:
            record_breaker_outcome(fp, session_key, ok=True, access=scene_spec.access, cwd=work_dir)
        trimmed, char_truncated, log_path = truncate_output(text, effective_max_chars, scene_spec.name)
        return OffloadResult(
            ok=True,
            scene=scene_spec.name,
            access=scene_spec.access,
            backend="api",
            model=resolved_model or "default",
            thinking=resolved_thinking,
            text=trimmed,
            duration_ms=dur_ms,
            turns=parsed_api["turns"],
            tool_calls=0,
            input_tokens=parsed_api["input_tokens"],
            output_tokens=parsed_api["output_tokens"],
            cache_read_tokens=parsed_api["cache_read_tokens"],
            cache_write_tokens=parsed_api["cache_write_tokens"],
            cost_usd=parsed_api["cost_usd"],
            stop_reason=stop_reason_api,
            session_id=clean_session,
            truncated=char_truncated or stop_truncated,
            log_path=log_path,
            needs_brain_decision=needs_decision,
            after_note=scene_spec.after if getattr(scene_spec, "trusted", True) else "",
            warnings=warnings,
            unverified_paths=unverified_paths,
            round_num=active_round if scene_spec.max_rounds > 0 else 0,
        )

    wt_info: dict[str, Any] | None = None
    if worktree:
        try:
            wt_info = create_isolated_worktree(work_dir)
        except (ValueError, RuntimeError) as exc:
            if round_key:
                decrement_round(round_key)
            raise OffloadPolicyError(str(exc)) from exc
        if _wt_holder is not None:
            _wt_holder["info"] = wt_info

    exec_cwd = wt_info["worktree_cwd"] if wt_info else work_dir
    orig_work_root = pathlib.Path(work_dir).resolve()
    work_root = pathlib.Path(exec_cwd).resolve()

    def _resolve_safe_workspace_file(raw_file: str) -> tuple[pathlib.Path | None, str | None]:
        raw_p = pathlib.Path(raw_file)
        if raw_p.is_absolute():
            try:
                resolved_orig = raw_p.resolve()
            except OSError:
                return None, "unresolvable path"
            if wt_info is not None:
                try:
                    rel_to_orig = resolved_orig.relative_to(orig_work_root)
                    candidate = work_root / rel_to_orig
                except ValueError:
                    candidate = resolved_orig
            else:
                candidate = resolved_orig
        else:
            candidate = work_root / raw_p
        try:
            resolved = candidate.resolve()
        except OSError:
            return None, "unresolvable path"
        try:
            resolved.relative_to(work_root)
        except ValueError:
            return None, "outside workspace"
        if is_sensitive_path(raw_file) or is_sensitive_path(resolved):
            return None, "sensitive file blocked"
        return resolved, None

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
    cmd, use_guard_ext, build_warns = build_backend_command(
        backend_info,
        access=scene_spec.access,
        tier=scene_spec.tier,
        sys_prompt=sys_prompt,
        final_prompt=final_prompt,
        model=resolved_model,
        thinking=resolved_thinking,
        session_dir=SESSION_DIR,
        session_id=effective_resume_id if backend_info.name == "pi" else clean_session,
        allow_read=allow_read,
        web=web,
        fff=use_fff,
        context_files=context_files,
        at_files=at_files,
    )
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

    def _parse(out: str) -> dict[str, Any]:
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

    chunk_cb: Callable[[str], None] | None = None
    if _capture_stream is not None or (on_progress is not None and backend_info.name == "pi"):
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
        if chunk_cb is not None:
            proc = _run_subprocess_pgkill(cmd, cwd=exec_cwd, env=env, timeout=effective_timeout, on_stdout_chunk=chunk_cb)
        else:
            proc = _run_subprocess_pgkill(cmd, cwd=exec_cwd, env=env, timeout=effective_timeout)
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        partial = _decode_stream(exc.stdout)
        stderr_partial = _decode_stream(exc.stderr)
        parsed = _parse(partial)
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
        timeout_resume = effective_resume_id or parsed.get("backend_session_id")
        if timeout_resume and backend_info.supports_resume:
            record_session_backend(timeout_resume, backend_info.name, work_dir)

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
                cost_usd=parsed["cost_usd"],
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
            )

        recent_cwd_failures = record_breaker_outcome(
            fp, session_key, ok=False, err_sig=_error_signature("timeout", err_msg),
            err_msg=err_msg, log_path=log_path, access=scene_spec.access, cwd=work_dir,
        )
        bits = [f"Progress before timeout: {parsed['turns']} turns, {parsed['tool_calls']} tools"]
        if scene_spec.access == "write":
            bits[0] += f" ({parsed['edit_write_calls']} edits/writes)"
        if parsed.get("in_flight_tool"):
            bits.append(f"Interrupted during: {parsed['in_flight_tool']}")
        elif parsed.get("thinking_chars", 0) >= 1000 and not partial_text:
            max_turn_ms = max(parsed.get("turn_durations_ms") or [0])
            turn_note = f"; slowest turn {max_turn_ms / 1000.0:.1f}s" if max_turn_ms >= 15000 else ""
            wrap_note = " after WRAP_UP_NOW" if parsed.get("wrapup_triggered") else ""
            bits.append(
                f"Interrupted mid-thinking{wrap_note} (~{_fmt_k(parsed['thinking_chars'])} thinking chars streamed, no final text yet{turn_note} — "
                "model over-thought on a single turn; tip: split into smaller scoped slices or lower thinking level)"
            )
        elif parsed.get("last_tool"):
            bits.append(f"Last tool: {parsed['last_tool']}")
        if ro_violated:
            bits.append(
                "[READ_ONLY_VIOLATION] Read-only worker mutated workspace files before timeout:\n"
                + "\n".join(f"- {p}" for p in ro_files)
            )
        if dirty_tree:
            bits.append(f"\nWorking tree status after timeout (verify before retrying):\n{dirty_tree}")
        if partial_text:
            snippet = partial_text[-1200:]
            lbl = "Last assistant preamble before timeout:" if len(snippet) < 160 and parsed["tool_calls"] > 0 else "Last assistant output before timeout:"
            bits.append(f"\n{lbl}\n{snippet}")
        if recent_cwd_failures >= BREAKER_FAILURE_THRESHOLD:
            bits.append(
                f"[HINT] write offload has failed {recent_cwd_failures} times recently in this repo; "
                "escalate to Brain directly (edit guard auto-relaxed for 10m)."
            )
        elif scene_spec.access == "read":
            advice = (
                "Narrow scope, pass exact files/line slices, or try thinking='medium'"
                if resolved_thinking == "high"
                else "Split into smaller file groups or narrow the question scope"
            )
            bits.append(f"{advice} (read guard auto-relaxed for 10m so Brain can inspect directly).")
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
            cost_usd=parsed["cost_usd"],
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

    resolved_resume = effective_resume_id or parsed.get("backend_session_id")
    if resolved_resume and backend_info.supports_resume:
        record_session_backend(resolved_resume, backend_info.name, work_dir)

    ro_violated, ro_files, ro_note = _check_read_only_mutation()
    if ro_note:
        warnings.append(ro_note)

    if not ok:
        cfg_reason = classify_config_error(proc.stderr or "", proc.returncode, err or "")
        log_path = _save_log(
            f"{scene_spec.name}-err",
            f"BACKEND: {backend_info.name}\nCMD: {cmd}\nEXIT: {proc.returncode}\nERROR: {err}\n\nTEXT:\n{text}\n\nSTDERR:\n{proc.stderr}\n\nRAW_STDOUT:\n{proc.stdout}",
        )
        if cfg_reason:
            if round_key:
                decrement_round(round_key)
            alts = _ready_fallback_backends(exclude=backend_info.name)
            offload_script = pathlib.Path(__file__).resolve()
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
            )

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
            cost_usd=parsed["cost_usd"],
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
        )

    needs_decision = "[NEEDS_BRAIN_DECISION]" in text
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

    final_ok = not ro_violated and not scope_violations and not verify_failed
    if final_ok and not needs_decision:
        record_breaker_outcome(fp, session_key, ok=True, access=scene_spec.access, cwd=work_dir)

    wt_path_out: str | None = None
    if wt_info is not None:
        if _git_dirty_summary(exec_cwd):
            if _wt_holder is not None:
                _wt_holder["keep"] = True
            wt_path_out = wt_info["worktree_root"]
        else:
            warnings.append("[WORKTREE_CLEAN] Worker produced no changes; temporary worktree removed.")

    unverified_paths = verify_cited_paths(text, exec_cwd) if scene_spec.tier != "fast" else []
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
        cost_usd=parsed["cost_usd"],
        stop_reason=stop_reason,
        turn_durations_ms=parsed["turn_durations_ms"],
        session_id=clean_session,
        resume_id=resolved_resume,
        truncated=char_truncated or stop_truncated,
        log_path=log_path or (trace_path if char_truncated else None),
        trace_path=trace_path,
        needs_brain_decision=needs_decision,
        read_only_violation=ro_violated,
        error=(
            "read_only_violation"
            if ro_violated
            else ("trust_violation" if scope_violations else (verify_err if verify_failed else None))
        ),
        after_note=scene_spec.after if getattr(scene_spec, "trusted", True) else "",
        warnings=warnings,
        unverified_paths=unverified_paths,
        round_num=active_round if scene_spec.max_rounds > 0 else 0,
        worktree_path=wt_path_out,
    )


def _paths_overlap(a: pathlib.Path, b: pathlib.Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def _check_parallel_write_overlap(tasks: list[dict[str, Any]], default_cwd: str | None) -> None:
    write_entries: list[tuple[str, str, list[pathlib.Path]]] = []
    for idx, spec in enumerate(tasks):
        base_cwd = os.path.realpath(os.path.abspath(spec.get("cwd") or default_cwd or os.getcwd()))
        scene_name = str(spec.get("scene") or spec.get("mode") or "research")
        try:
            sc = get_scene(scene_name, cwd=base_cwd)
        except ValueError:
            continue
        if sc.access != "write":
            continue
        label = str(spec.get("label") or f"task-{idx + 1}")
        norm_paths: list[pathlib.Path] = []
        seen: set[pathlib.Path] = set()
        for f in spec.get("files") or []:
            p = pathlib.Path(str(f))
            if not p.is_absolute():
                p = pathlib.Path(base_cwd) / p
            rp = pathlib.Path(os.path.realpath(str(p)))
            if rp not in seen:
                seen.add(rp)
                norm_paths.append(rp)
        write_entries.append((label, base_cwd, norm_paths))

    if len(write_entries) < 2:
        return

    by_cwd: dict[str, list[tuple[str, list[pathlib.Path]]]] = {}
    for label, base_cwd, paths in write_entries:
        by_cwd.setdefault(base_cwd, []).append((label, paths))
    for base_cwd, group in by_cwd.items():
        if len(group) > 1:
            missing = [lbl for lbl, paths in group if not paths]
            if missing:
                raise OffloadPolicyError(
                    f"Parallel write tasks in the same cwd ({base_cwd}) must declare disjoint `files` "
                    f"(missing `files` on: {', '.join(missing)})."
                )

    conflicts: list[str] = []
    for i in range(len(write_entries)):
        lbl_a, cwd_a, paths_a = write_entries[i]
        eff_a = paths_a or [pathlib.Path(cwd_a)]
        for j in range(i + 1, len(write_entries)):
            lbl_b, cwd_b, paths_b = write_entries[j]
            eff_b = paths_b or [pathlib.Path(cwd_b)]
            for pa in eff_a:
                for pb in eff_b:
                    if _paths_overlap(pa, pb):
                        desc = str(pa) if pa == pb else f"{pa} <-> {pb}"
                        conflicts.append(f"{desc} ({lbl_a}, {lbl_b})")

    if conflicts:
        raise OffloadPolicyError(
            f"Overlapping files/directories assigned to parallel write tasks: {'; '.join(conflicts)}. "
            "Split disjoint file ownership or run sequentially."
        )


def run_batch(
    tasks: list[dict[str, Any]],
    default_cwd: str | None = None,
    max_concurrency: int = 4,
    *,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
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
        bpath = _budget.resolve_budget_path(STATE_DIR)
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
            )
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


def format_ao_receipt(
    workers: int,
    targets: list[str],
    *,
    duration_ms: int = 0,
    shielded_tokens: int = 0,
    cost_usd: float = 0.0,
    label: str = "worker",
    status_note: str = "",
) -> str:
    """Format a copy-ready 1-line user-facing ⚡ AO receipt."""
    unit = "worker" if label == "worker" and workers == 1 else ("workers" if label == "worker" else label)
    seen: list[str] = []
    for raw in targets:
        item = (raw or "").strip()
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
    if shielded_tokens > 0:
        segments.append(f"shielded≈{_fmt_k(shielded_tokens)} tok")
    if cost_usd > 0:
        segments.append(f"${cost_usd:.2f}" if cost_usd >= 0.01 else f"${cost_usd:.4f}")
    if status_note:
        segments.append(status_note)
    return " · ".join(segments)


def format_batch_for_brain(
    items: list[tuple[str, OffloadResult]],
    *,
    wall_ms: int | None = None,
) -> str:
    esc_count = sum(1 for _, r in items if r.ok and r.needs_brain_decision)
    ok_count = sum(1 for _, r in items if r.ok and not r.needs_brain_decision)
    partial_count = sum(1 for _, r in items if not r.ok and r.partial)
    esc_part = f", {esc_count} escalated [NEEDS_BRAIN_DECISION]" if esc_count else ""
    partial_part = f", {partial_count} partial" if partial_count else ""
    sections = [f"=== offload_batch complete: {ok_count}/{len(items)} succeeded{partial_part}{esc_part} ==="]
    for label, res in items:
        sections.append(f"\n## [{label}]\n{res.format_for_brain()}")
    if items:
        targets = [
            f"{r.backend}/{f'{r.model}:{r.thinking}' if r.model else f'default:{r.thinking}'}"
            for _, r in items
        ]
        total_shielded = sum(r.shielded_tokens or 0 for _, r in items)
        total_cost = sum(r.cost_usd for _, r in items if r.cost_usd > 0)
        elapsed_ms = wall_ms if wall_ms is not None else max((r.duration_ms for _, r in items), default=0)
        status_note = f"{ok_count}/{len(items)} ok" if ok_count < len(items) else ""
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
            )
        )
    return "\n".join(sections)


def format_discovery(cwd: str | None = None, *, lang: str = "en") -> str:
    from i18n import t

    backends = discover_backends()
    scenes = list_scenes_summary(cwd)
    lines = [t("discovery.backends", lang)]
    unbound_installed: list[str] = []
    for b in backends:
        mark = "✅" if b.available else "—"
        guard = "guard=yes" if b.supports_runtime_guard else "guard=no"
        resume = "resume=yes" if b.supports_resume else "resume=no"
        if b.available and b.name != "custom" and not (b.default_worker_model or b.default_fast_model):
            unbound_installed.append(b.name)
            models = t("discovery.unbound", lang)
        else:
            models = t(
                "discovery.models",
                lang,
                worker=b.default_worker_model or "unbound",
                fast=b.default_fast_model or "unbound",
            )
        lines.append(
            f"- {mark} `{b.name}` ({guard}, {resume}, {models}) — "
            f"{b.binary or t('discovery.not_found', lang)}"
        )
    if unbound_installed:
        offload_script = pathlib.Path(__file__).resolve()
        lines.append(
            t(
                "discovery.unbound_note",
                lang,
                names=", ".join(unbound_installed),
                script=offload_script,
            )
        )
    lines.append(t("discovery.scenes", lang))
    for s in scenes:
        rounds_part = f", max_rounds={s['max_rounds']}" if s.get("max_rounds") else ""
        lines.append(
            f"- `{s['name']}` (access={s['access']}, tier={s['tier']}, default_thinking={s['default_thinking']}, "
            f"max_turns={s['max_turns']}{rounds_part})"
        )
    return "\n".join(lines)


def _run_smoke_probe(backend_name: str, model: str | None, timeout: int = 25) -> dict[str, Any]:
    """Run a tiny isolated connectivity check without polluting circuit breaker or round counters."""
    try:
        binfo = resolve_backend(backend_name)
    except Exception as exc:
        return {"ok": False, "backend": backend_name, "model": model, "error": str(exc)}
    if not model and binfo.name != "custom":
        return {"ok": False, "backend": backend_name, "model": None, "error": "no cheap model bound for smoke test"}

    if binfo.name == "api":
        try:
            api_res = call_api_backend(
                sys_prompt="Connectivity check. Reply with exactly: OK",
                user_prompt="Reply with exactly: OK",
                model=model or "",
                cwd=os.getcwd(),
                files=None,
                max_chars=200,
                timeout=timeout,
                user_config=load_user_config(),
            )
        except ApiPolicyError as exc:
            return {"ok": False, "backend": "api", "model": model, "error": str(exc)}
        return {
            "ok": bool(api_res.get("ok")),
            "backend": "api",
            "model": model,
            "duration_ms": int(api_res.get("duration_ms") or 0),
            "reply": (api_res["parsed"].get("text") or "")[:120],
            "error": api_res.get("config_error") or api_res.get("error"),
        }

    cmd, _, _ = build_backend_command(
        binfo,
        access="read",
        tier="fast",
        sys_prompt="Connectivity check. Reply with exactly: OK",
        final_prompt="Reply with exactly: OK",
        model=model,
        thinking="low",
        session_dir=SESSION_DIR,
        session_id=None,
        allow_read=False,
        web=False,
        fff=False,
        context_files=False,
        at_files=[],
    )
    env = os.environ.copy()
    env["AGENT_OFFLOAD_DEPTH"] = "1"
    env.setdefault("NO_COLOR", "1")
    t0 = time.monotonic()
    try:
        proc = _run_subprocess_pgkill(cmd, cwd=os.getcwd(), env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "backend": binfo.name,
            "model": model,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "error": f"smoke test timed out after {timeout}s",
        }
    except OSError as exc:
        return {"ok": False, "backend": binfo.name, "model": model, "error": str(exc)}

    dur_ms = int((time.monotonic() - t0) * 1000)
    parsed = parse_pi_ndjson(proc.stdout) if binfo.name == "pi" else parse_generic_output(binfo.name, proc.stdout)
    err = parsed.get("error")
    cfg_err = classify_config_error(proc.stderr or "", proc.returncode, err or "")
    text = (parsed.get("text") or "").strip()
    ok = proc.returncode == 0 and not err and not cfg_err and bool(text)
    return {
        "ok": ok,
        "backend": binfo.name,
        "model": model,
        "duration_ms": parsed.get("duration_ms") or dur_ms,
        "reply": text[:120],
        "error": cfg_err or err or (f"exit_code={proc.returncode}" if proc.returncode != 0 else (None if ok else "empty_response")),
    }


def _parse_bind_specs(bind: list[str] | None) -> dict[str, tuple[str, str]]:
    """Parse `--bind backend=worker[:fast]` items (e.g. `claude=haiku` or `pi=m1:m2`)."""
    parsed: dict[str, tuple[str, str]] = {}
    for raw in bind or []:
        s = str(raw).strip()
        if not s:
            continue
        if "=" not in s:
            raise OffloadPolicyError(f"Invalid --bind format {s!r}: expected `backend=model` (e.g. `claude=haiku`).")
        bname, mspec = s.split("=", 1)
        bname = bname.strip().lower()
        mspec = mspec.strip()
        if not bname or not mspec:
            raise OffloadPolicyError(f"Invalid --bind format {s!r}: backend and model must both be non-empty.")
        if ":" in mspec and mspec.count(":") == 1 and "/" not in mspec.split(":", 1)[1]:
            # Avoid splitting Ollama tags like `ollama/llama3.1:8b` unless both halves look like model ids?
            # Use comma `worker,fast` if user wants distinct worker & fast models without breaking Ollama tags!
            w_mod, f_mod = mspec, mspec
        elif "," in mspec:
            w_part, f_part = mspec.split(",", 1)
            w_mod = w_part.strip()
            f_mod = f_part.strip() or w_mod
        else:
            w_mod, f_mod = mspec, mspec
        for candidate in (w_mod, f_mod):
            hit, bad = is_forbidden_model(candidate)
            if hit:
                raise OffloadPolicyError(
                    f"Refused --bind {s!r}: model {candidate!r} matches forbidden frontier tier {bad!r}."
                )
        parsed[bname] = (w_mod, f_mod)
    return parsed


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
    probe: bool = False,
    probe_timeout: float = 2.0,
) -> dict[str, Any]:
    explicit_binds = _parse_bind_specs(bind)
    scans = scan_all_backends(timeout=timeout)
    existing = load_user_config()
    proposed: dict[str, Any] = dict(existing)
    backends_cfg: dict[str, Any] = dict(existing.get("backends") or {})

    installed_names: list[str] = []
    installed_ready: list[str] = []
    needs_manual_bind: list[str] = []
    flagship_only_backends: list[str] = []
    setup_warnings: list[str] = []

    for bname, (w_mod, f_mod) in explicit_binds.items():
        cur = dict(backends_cfg.get(bname) or {}) if isinstance(backends_cfg.get(bname), dict) else {}
        cur["worker_model"] = w_mod
        cur["fast_model"] = f_mod
        backends_cfg[bname] = cur

    for item in scans:
        if not item.get("installed"):
            continue
        name = item["name"]
        installed_names.append(name)
        recs = item.get("recommendations") or {}
        cur = dict(backends_cfg.get(name) or {}) if isinstance(backends_cfg.get(name), dict) else {}
        rec_worker = recs.get("worker_model")
        rec_fast = recs.get("fast_model")
        if rec_worker and not cur.get("worker_model"):
            cur["worker_model"] = rec_worker
        if rec_fast and not cur.get("fast_model"):
            cur["fast_model"] = rec_fast
        if cur:
            backends_cfg[name] = cur
        if recs.get("fallback_reason") == "only_non_flagship_model" and name not in explicit_binds:
            setup_warnings.append(
                f"Backend '{name}' only exposed unclassified model(s); bound `{rec_worker}` (`only_non_flagship_model`). "
                "Verify it is a cheap/local model before heavy runs."
            )
        if cur.get("worker_model") or cur.get("fast_model") or name == "custom":
            installed_ready.append(name)
        elif recs.get("fallback_reason") == "flagship_only" or item.get("auth_status") == "flagship_only":
            flagship_only_backends.append(name)
        else:
            needs_manual_bind.append(name)

    chosen_default: str | None = (default_backend or "").strip().lower() or None
    if chosen_default and chosen_default not in installed_ready:
        setup_warnings.append(
            f"Requested default backend '{chosen_default}' is not bound/ready yet."
        )
    if not chosen_default:
        prev_def = str(existing.get("default_backend") or "").strip().lower()
        if prev_def and prev_def in installed_ready:
            chosen_default = prev_def
        elif "pi" in installed_ready:
            chosen_default = "pi"
        elif installed_ready:
            chosen_default = installed_ready[0]
        else:
            chosen_default = None

    ready = bool(chosen_default and chosen_default in installed_ready)
    if chosen_default:
        proposed["default_backend"] = chosen_default
    else:
        proposed.pop("default_backend", None)
    proposed["backends"] = backends_cfg

    choices = build_setup_choices(
        scans,
        installed_names,
        user_config=existing,
        probe=probe,
        probe_timeout=probe_timeout,
    )
    if brain_model or worker_pool or fast_pool or review_pool or choices.get("detected_flagships"):
        proposed = apply_role_pool_to_config(
            proposed,
            brain_model=brain_model,
            worker_pool=worker_pool,
            fast_pool=fast_pool,
            review_pool=review_pool,
            detected_flagships=choices.get("detected_flagships") or None,
        )

    written_path: str | None = None
    write_skipped_reason: str | None = None
    if write:
        if ready:
            written_path = str(save_user_config(proposed))
        else:
            write_skipped_reason = (
                "No runnable backend with a bound cheap model yet — skipped writing an unusable config. "
                "Pass `--bind <backend>=<cheap-model> --write` or configure `custom`."
            )

    smoke_result: dict[str, Any] | None = None
    if smoke:
        if not ready or not chosen_default:
            smoke_result = {
                "ok": False,
                "backend": chosen_default or "none",
                "model": None,
                "error": "no ready backend with a bound model for smoke test (run with `--bind <backend>=<model> --write` first)",
            }
        else:
            t_cfg = backends_cfg.get(chosen_default) or {}
            smoke_model = t_cfg.get("fast_model") or t_cfg.get("worker_model")
            smoke_result = _run_smoke_probe(chosen_default, smoke_model, timeout=smoke_timeout)

    snippets = generate_mcp_snippets(PLUGIN_ROOT)
    return {
        "ready": ready,
        "config_path": str(user_config_path()),
        "written": bool(written_path),
        "written_path": written_path,
        "write_skipped_reason": write_skipped_reason,
        "default_backend": chosen_default,
        "installed_backends": installed_names,
        "ready_backends": installed_ready,
        "needs_manual_bind": needs_manual_bind,
        "flagship_only_backends": flagship_only_backends,
        "warnings": setup_warnings,
        "scans": scans,
        "choices": choices,
        "proposed_config": proposed,
        "smoke": smoke_result,
        "mcp_snippets": snippets,
    }


def format_setup_report(report: dict[str, Any], *, lang: str = "en") -> str:
    from i18n import t

    offload_script = pathlib.Path(__file__).resolve()
    lines: list[str] = [t("setup.title", lang), ""]
    status_badge = t("setup.badge_ready", lang) if report.get("ready") else t("setup.badge_not_ready", lang)
    lines.append(t("setup.status", lang, badge=status_badge))
    if report["written"]:
        cfg_state = t("setup.cfg_written", lang)
    elif report.get("write_skipped_reason"):
        cfg_state = t("setup.cfg_not_written", lang, reason=report["write_skipped_reason"])
    else:
        cfg_state = t("setup.cfg_dry_run", lang)
    lines.append(t("setup.config_path", lang, path=report["config_path"], state=cfg_state))
    lines.append(
        t("setup.default_backend", lang, backend=report["default_backend"] or t("setup.none", lang))
    )
    for w in report.get("warnings") or []:
        lines.append(t("setup.warning", lang, warning=w))
    lines.append("")
    lines.append(t("setup.backends_header", lang))

    choices = report.get("choices") or {}
    if choices:
        lines.append("")
        lines.append(t("setup.choices_header", lang))
        brain_ref = choices.get("brain_reference")
        brain_rec = brain_ref.get("recommended") if isinstance(brain_ref, dict) else brain_ref
        lines.append(t("setup.brain_ref", lang, model=brain_rec or t("setup.none", lang)))
        flagships = choices.get("detected_flagships") or []
        lines.append(
            t(
                "setup.flagships",
                lang,
                models=(
                    ", ".join(f"`{m}`" for m in flagships[:8])
                    if flagships
                    else t("setup.none", lang)
                )
                + (
                    t("setup.flagships_more", lang, count=len(flagships) - 8)
                    if len(flagships) > 8
                    else ""
                ),
            )
        )
        for key, label in (
            ("worker", "worker"),
            ("fast", "fast"),
            ("review_pool", "review"),
        ):
            raw_pool = choices.get(key)
            if isinstance(raw_pool, dict):
                pool = list(raw_pool.get("recommended") or [])
            elif isinstance(raw_pool, list):
                pool = raw_pool
            else:
                pool = []
            if not pool:
                lines.append(t("setup.recommended_pool_none", lang, label=label))
                continue
            rendered = []
            for entry in pool[:6]:
                if isinstance(entry, dict):
                    b = entry.get("backend") or "?"
                    m = entry.get("model") or "?"
                    rendered.append(f"`{b}:{m}`")
                else:
                    rendered.append(f"`{entry}`")
            extra = t("setup.flagships_more", lang, count=len(pool) - 6) if len(pool) > 6 else ""
            lines.append(
                t("setup.recommended_pool", lang, label=label, models=", ".join(rendered) + extra)
            )
    lines.append("")

    ready_set = set(report.get("ready_backends") or [])
    for s in report["scans"]:
        name = s["name"]
        if not s.get("installed"):
            lines.append(t("setup.not_installed", lang, name=name))
            continue
        recs = s.get("recommendations") or {}
        cheap_n = len(recs.get("cheap") or []) + len(recs.get("fast") or [])
        flag_n = len(recs.get("flagship") or [])
        uncl_list = recs.get("unclassified") or []
        status = s.get("auth_status") or "unknown"
        icon = "✅" if name in ready_set else "⚠️"
        lines.append(
            t(
                "setup.scan_line",
                lang,
                icon=icon,
                name=name,
                binary=s.get("binary"),
                status=status,
                models=len(s.get("models") or []),
                cheap=cheap_n,
                unclassified=len(uncl_list),
                flagship=flag_n,
            )
        )
        if s.get("cold_start_note"):
            lines.append(t("setup.cold_start", lang, note=s["cold_start_note"]))
        if s.get("scan_error"):
            lines.append(t("setup.scan_issue", lang, error=s["scan_error"]))
        if s.get("scan_note"):
            lines.append(t("setup.scan_note", lang, note=s["scan_note"]))
        if recs.get("worker_model") or recs.get("fast_model"):
            fb_tag = f" ({recs['fallback_reason']})" if recs.get("fallback_reason") else ""
            lines.append(
                t(
                    "setup.recommended_models",
                    lang,
                    fb_tag=fb_tag,
                    worker=recs.get("worker_model") or t("setup.none", lang),
                    fast=recs.get("fast_model") or t("setup.none", lang),
                )
            )
        if uncl_list:
            u_prev = ", ".join(f"`{m}`" for m in uncl_list[:6])
            u_extra = t("setup.flagships_more", lang, count=len(uncl_list) - 6) if len(uncl_list) > 6 else ""
            lines.append(t("setup.unclassified", lang, models=u_prev + u_extra))
        if recs.get("flagship"):
            preview = ", ".join(f"`{m}`" for m in recs["flagship"][:6])
            extra = (
                t("setup.flagships_more", lang, count=len(recs["flagship"]) - 6)
                if len(recs["flagship"]) > 6
                else ""
            )
            lines.append(t("setup.flagship_blocked", lang, models=preview + extra))
        if recs.get("fallback_reason") == "flagship_only":
            lines.append(t("setup.flagship_only_action", lang))
        hint = s.get("manual_bind_hint")
        if hint and name not in ready_set:
            lines.append(
                t(
                    "setup.quick_bind",
                    lang,
                    script=offload_script,
                    example=hint["bind_example"],
                )
            )

    if not report.get("installed_backends"):
        lines.append(t("setup.no_cli_header", lang))
        lines.append(t("setup.no_cli_body", lang))
        lines.append("```bash")
        lines.append('export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"')
        lines.append("```")

    lines.append(t("setup.proposed_config_header", lang))
    lines.append("```json")
    lines.append(json.dumps(report["proposed_config"], ensure_ascii=False, indent=2))
    lines.append("```")

    if report.get("smoke") is not None:
        sm = report["smoke"]
        lines.append(t("setup.smoke_header", lang))
        if sm.get("ok"):
            lines.append(
                t(
                    "setup.smoke_ok",
                    lang,
                    backend=sm["backend"],
                    model=sm.get("model") or t("setup.default_model", lang),
                    reply=sm.get("reply"),
                    seconds=float(sm.get("duration_ms") or 0) / 1000.0,
                )
            )
        else:
            lines.append(
                t(
                    "setup.smoke_fail",
                    lang,
                    backend=sm["backend"],
                    model=sm.get("model") or t("setup.default_model", lang),
                    error=sm.get("error"),
                )
            )

    snips = report["mcp_snippets"]
    lines.append(t("setup.mcp_header", lang))
    lines.append(t("setup.mcp_antigravity", lang))
    lines.append("```json")
    lines.append(snips["antigravity"])
    lines.append("```")
    lines.append(t("setup.mcp_claude_code", lang))
    lines.append("```bash")
    lines.append(snips["claude_code"])
    lines.append("```")
    if snips.get("claude_code_hook"):
        lines.append(t("setup.mcp_hook", lang))
        lines.append("```json")
        lines.append(snips["claude_code_hook"])
        lines.append("```")
    lines.append(t("setup.mcp_codex", lang))
    lines.append("```toml")
    lines.append(snips["codex"].rstrip())
    lines.append("```")
    return "\n".join(lines)


_SCENE_WHEN_HINTS: dict[str, dict[str, str]] = {
    "research": {
        "en": "Read-only exploration (>2 files / >200 lines / call-graph / logs); tags [VERIFIED]/[INFERRED]",
        "zh": "只读调研（>2 文件 / >200 行 / 调用链 / 日志）；强制 [VERIFIED]/[INFERRED]",
    },
    "exec": {
        "en": "Scoped multi-file edits + fast targeted tests (declare exact files)",
        "zh": "限定范围的多文件修改 + 快速定向单测（需声明精确 files）",
    },
    "fast": {
        "en": "Pure extraction, summaries, formatting cleanup (tool-less, <1s via api)",
        "zh": "纯文本提取、摘要、格式整理（无需工具，api 后端 <1s）",
    },
    "independent-plan": {
        "en": "Blind parallel architecture proposal (NEVER pass Brain's draft)",
        "zh": "盲出独立架构方案（绝不喂 Brain 草稿）",
    },
    "check-plan": {
        "en": "Fact-check Brain's finished plan against repo files before coding (max 2 rounds)",
        "zh": "编码前对照真实仓库核验方案事实与风险（上限 2 轮）",
    },
    "review-diff": {
        "en": "De-empowered adversarial diff audit (HIGH/MEDIUM/LOW + Round-2 re-check, --council)",
        "zh": "去权对抗式 diff 审查（HIGH/MEDIUM/LOW + 二轮轻量复核，支持 --council）",
    },
    "fact-check": {
        "en": "External web verification table (requires --web or --allow-external)",
        "zh": "外部网页逐条事实核查表（需 --web 或 --allow-external）",
    },
}


def build_show_payload(cwd: str | None = None) -> dict[str, Any]:
    """Build structured self-describing runtime summary for `offload.py show --json`."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    cfg = load_user_config()
    script_path = str(pathlib.Path(__file__).resolve())
    discovered = discover_backends()
    ready = [
        {
            "name": b.name,
            "worker_model": b.default_worker_model,
            "fast_model": b.default_fast_model,
            "supports_resume": b.supports_resume,
        }
        for b in discovered
        if b.available and (b.default_worker_model or b.default_fast_model or b.name == "custom")
    ]
    pools = {
        role: [f"{e['backend']}:{e['model']}" for e in get_role_pool(role, cfg)]
        for role in ("worker", "fast", "review_pool")
    }
    scenes_list = list_scenes_summary(work_dir)
    for sc in scenes_list:
        hints = _SCENE_WHEN_HINTS.get(sc["name"], {})
        sc["when"] = hints.get("en", "")
    trust_status = list_project_scene_trust_status(work_dir, config=cfg)
    bud_cfg = cfg.get("budget") if isinstance(cfg.get("budget"), dict) else {}
    return {
        "script": script_path,
        "cwd": work_dir,
        "ready_backends": ready,
        "pools": pools,
        "scenes": scenes_list,
        "guardrails": {
            "flagship_blocked": True,
            "project_scene_zero_trust": True,
            "trusted_project_scenes_in_cwd": trust_status["trusted_files"],
            "untrusted_project_scenes_in_cwd": trust_status["untrusted_or_modified"],
            "budget_daily_hard_usd": bud_cfg.get("daily_hard_usd"),
            "budget_session_hard_usd": bud_cfg.get("session_hard_usd"),
        },
        "commands": {
            "run": f'python3 "{script_path}" run -s <scene> -p "<brief>" --cwd "{work_dir}"',
            "start": f'python3 "{script_path}" start -s <scene> -p "<brief>" --cwd "{work_dir}"',
            "status": f'python3 "{script_path}" status <job_id>',
            "result": f'python3 "{script_path}" result <job_id>',
            "trust_repo": f'python3 "{script_path}" trust-repo "{work_dir}"',
            "setup": f'python3 "{script_path}" setup -i --write --smoke',
            "ui": f'python3 "{script_path}" ui',
        },
    }


def format_show_report(cwd: str | None = None, *, lang: str = "en") -> str:
    """Render compact self-describing `offload.py show` summary (en|zh)."""
    from i18n import resolve_lang, t

    loc = resolve_lang(lang)
    data = build_show_payload(cwd)
    script = data["script"]
    none_lbl = t("show.none", loc)
    lines: list[str] = [t("show.title", loc), ""]

    lines.append(t("show.workers_header", loc))
    for role in ("worker", "fast", "review_pool"):
        entries = data["pools"].get(role) or []
        val = ", ".join(f"`{e}`" for e in entries) if entries else none_lbl
        lines.append(t("show.pool_line", loc, role=role, entries=val))
    ready_str = (
        ", ".join(
            f"`{b['name']}` ({b['worker_model'] or b['fast_model'] or 'custom'})"
            for b in data["ready_backends"]
        )
        if data["ready_backends"]
        else none_lbl
    )
    lines.append(t("show.ready_backends", loc, backends=ready_str))
    if not data["ready_backends"]:
        lines.append(t("show.unbound_hint", loc, script=script))

    lines.append("")
    lines.append(t("show.scenes_header", loc))
    for sc in data["scenes"]:
        rounds = f", max_rounds={sc['max_rounds']}" if sc.get("max_rounds") else ""
        meta = t(
            "show.scene_meta",
            loc,
            access=sc["access"],
            trust=sc["trust"],
            tools="yes" if sc.get("requires_tools") else "no",
            rounds=rounds,
        )
        hint = (_SCENE_WHEN_HINTS.get(sc["name"]) or {}).get(loc) or ""
        suffix = f" — {hint}" if hint else ""
        lines.append(f"- `{sc['name']}` ({meta}){suffix}")

    lines.append("")
    lines.append(t("show.guardrails_header", loc))
    lines.append(t("show.guardrail_flagship", loc))
    g = data["guardrails"]
    lines.append(t("show.guardrail_trust", loc, trusted_count=len(g["trusted_project_scenes_in_cwd"])))
    daily = f"${g['budget_daily_hard_usd']}" if g.get("budget_daily_hard_usd") else none_lbl
    sess = f"${g['budget_session_hard_usd']}" if g.get("budget_session_hard_usd") else none_lbl
    lines.append(t("show.guardrail_budget", loc, daily=daily, session=sess))

    lines.append("")
    lines.append(t("show.commands_header", loc))
    lines.append(t("show.cmd_run", loc, script=script))
    lines.append(t("show.cmd_long", loc, script=script))
    lines.append(t("show.cmd_trust", loc, script=script))
    return "\n".join(lines)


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
    ps.add_argument("--default-backend", default=None, help="Preferred default backend (pi|opencode|kimi|claude|codex|gemini|api|custom)")
    ps.add_argument("--bind", action="append", default=None, help="Manually bind a cheap model for a backend, e.g. `--bind claude=haiku` or `--bind codex=worker,fast` (repeatable)")
    ps.add_argument("--timeout", type=int, default=8, help="Per-CLI model scan timeout in seconds (default 8)")
    ps.add_argument("-i", "--interactive", action="store_true", help="After the dry-run report, launch the interactive role-pool setup wizard")
    ps.add_argument("--brain", default=None, help="Brain model reference to record in config (e.g. anthropic:claude-sonnet-4)")
    ps.add_argument("--worker-pool", action="append", default=None, help="Worker pool entries, comma-separated or repeatable, e.g. `--worker-pool ollama:qwen2.5-coder:7b`")
    ps.add_argument("--fast-pool", action="append", default=None, help="Fast pool entries, comma-separated or repeatable")
    ps.add_argument("--review-pool", action="append", default=None, help="Review pool entries, comma-separated or repeatable")
    ps.add_argument("--probe", action="store_true", help="Probe candidate models while building role pool choices (slower)")
    ps.add_argument("--lang", choices=["en", "zh"], default=argparse.SUPPRESS, help="Report language: en|zh")
    ps.add_argument("--json", action="store_true")

    pr = sub.add_parser("run", help="Run a single offloaded task using any scene & backend")
    pr.add_argument("--scene", "-s", default="research", help="Scene name (research|exec|fast|independent-plan|review-diff|fact-check|custom)")
    pr.add_argument("--prompt", "-p", required=True)
    pr.add_argument("--cwd", default=None)
    pr.add_argument("--backend", "-b", default=None, help="Backend override: auto|pi|opencode|kimi|claude|codex|gemini|api|custom")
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
    pr.add_argument("--json", action="store_true")

    pb = sub.add_parser("batch", help="Run 1-6 offloaded tasks concurrently")
    pb.add_argument("--tasks-json", required=True, help="Path to JSON array of task dicts or '-' for stdin")
    pb.add_argument("--cwd", default=None)
    pb.add_argument("--max-concurrency", type=int, default=4)
    pb.add_argument("--json", action="store_true")

    pstart = sub.add_parser("start", help="Dispatch one offloaded task in the background and return a job_id immediately (<50ms)")
    pstart.add_argument("--scene", "-s", default="research")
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

    pcancel = sub.add_parser("cancel", help="Stop a running job (SIGTERM, then SIGKILL) keeping any partial summary")
    pcancel.add_argument("job_id")
    pcancel.add_argument("--json", action="store_true")

    pworker = sub.add_parser("_job-worker", help=argparse.SUPPRESS)
    pworker.add_argument("job_id")

    pst = sub.add_parser("stats", help="Show cumulative Brain tokens shielded, KV cache hit rate, estimated savings, and guardrail catches")
    win_grp = pst.add_mutually_exclusive_group()
    win_grp.add_argument("--today", action="store_true", help="Filter events since local midnight today")
    win_grp.add_argument("--7d", dest="last_7d", action="store_true", help="Filter events from the last 7 days")
    win_grp.add_argument("--all", dest="all_time", action="store_true", help="Include all recorded events (default)")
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

    pui = sub.add_parser("ui", help="Launch zero-dependency local Web Dashboard on 127.0.0.1 (on-demand, Ctrl+C to stop)")
    pui.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default 127.0.0.1)")
    pui.add_argument("--port", type=int, default=8765, help="Port number (default 8765)")
    pui.add_argument("--cwd", default=None)
    pui.add_argument("--no-open", action="store_true", help="Do not auto-open browser window")

    ptrust = sub.add_parser(
        "trust-repo",
        help="Pin or inspect per-file SHA-256 hashes for project scenes in <repo>/.agent-offload/scenes/",
    )
    ptrust.add_argument("path", nargs="?", default=None, help="Repository path (defaults to current working directory)")
    ptrust.add_argument("--revoke", action="store_true", help="Revoke project scene trust for this repository")
    ptrust.add_argument("--status", action="store_true", help="Inspect pinned vs untrusted/modified project scenes without modifying config")
    ptrust.add_argument("--json", action="store_true")

    args = parser.parse_args()
    from i18n import resolve_lang

    lang = resolve_lang(getattr(args, "lang", None))
    import jobs
    try:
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
                print(format_show_report(args.cwd, lang=lang))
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
                probe=args.probe,
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_setup_report(rep, lang=lang))
            if args.interactive:
                run_interactive_setup_wizard(rep, write=True, lang=lang)
            if args.write and not rep.get("ready"):
                return 2
            if args.smoke and rep.get("smoke") and not rep["smoke"].get("ok"):
                return 1
            return 0
        if args.cmd == "run":
            if args.council:
                if (args.scene or "research").strip().lower() != "review-diff":
                    raise OffloadPolicyError("`--council` is only supported with `--scene review-diff`.")
                import council as _council
                cm_list: list[str] = []
                for item in args.council_models or []:
                    cm_list.extend(p.strip() for p in str(item).split(",") if p.strip())
                cres = _council.run_council_review(
                    prompt=args.prompt,
                    cwd=args.cwd,
                    files=args.files,
                    council_models=cm_list or None,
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
                print(json.dumps(cres.to_dict(), ensure_ascii=False, indent=2) if args.json else cres.format_for_brain())
                return 0 if cres.ok else 1
            res = run_offload(
                prompt=args.prompt,
                scene=args.scene,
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
            )
            print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2) if args.json else res.format_for_brain())
            return 0 if res.ok else 1
        if args.cmd == "batch":
            raw = sys.stdin.read() if args.tasks_json == "-" else pathlib.Path(args.tasks_json).read_text(encoding="utf-8")
            tasks = json.loads(raw)
            items = run_batch(tasks=tasks, default_cwd=args.cwd, max_concurrency=args.max_concurrency)
            if args.json:
                print(json.dumps({lbl: r.to_dict() for lbl, r in items}, ensure_ascii=False, indent=2))
            else:
                print(format_batch_for_brain(items))
            return 0 if all(r.ok for _, r in items) else 1
        if args.cmd == "stats":
            win = "today" if args.today else ("7d" if args.last_7d else "all")
            summary = compute_stats(resolve_audit_path(STATE_DIR), window=win)
            print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else format_stats_report(summary, lang=lang))
            return 0
        if args.cmd == "doctor":
            import doctor as _doctor
            rep = _doctor.run_doctor(cwd=args.cwd, mcp_self_test=not args.no_mcp, timeout=args.timeout)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else _doctor.format_doctor_report(rep, lang=lang))
            return 0 if rep.get("ok") else 1
        if args.cmd == "budget":
            import budget as _budget
            bpath = _budget.resolve_budget_path(STATE_DIR)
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
        if args.cmd == "ui":
            import ui as _ui
            return _ui.serve_dashboard(
                host=args.host,
                port=args.port,
                open_browser=not args.no_open,
                cwd=args.cwd,
            )
        if args.cmd in ("start", "status", "result", "cancel", "_job-worker"):
            if args.cmd == "start":
                info = jobs.start_job(
                    prompt=args.prompt, scene=args.scene, cwd=args.cwd, backend=args.backend,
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
                print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else jobs.format_result(payload))
                return 0 if payload.get("ready") else 3
            if args.cmd == "cancel":
                view = jobs.cancel_job(args.job_id)
                print(json.dumps(view, ensure_ascii=False, indent=2) if args.json else jobs.format_status(view))
                return 0
            jobs.execute_job(args.job_id)
            return 0
    except (OffloadPolicyError, jobs.JobError) as exc:
        print(f"[POLICY_ERROR] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
