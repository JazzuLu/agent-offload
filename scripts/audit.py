#!/usr/bin/env python3
"""Per-run JSONL audit ledger and cumulative token/cost savings stats (agent-offload v1.3)."""

from __future__ import annotations

import json
import math
import os
import pathlib
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import platform_io  # noqa: E402
from i18n import t  # noqa: E402

from catalog import (  # noqa: E402
    CATALOG_VERSION,
    estimate_cost_usd,
    estimate_tokens,
    get_brain_billing,
    get_reference_brain,
    get_worker_billing,
    lookup_model,
    normalize_billing_mode,
    resolve_model_pricing,
)

AUDIT_SCHEMA_VERSION = 1
LOW_ROI_SCENES = frozenset({"research", "exec"})
LOW_ROI_MIN_BRIEF_TOKENS = 80
_AUDIT_THREAD_LOCK = threading.Lock()


def is_low_roi_run(
    *,
    scene: str,
    outcome: str,
    worker_total: int,
    brief_tokens_est: int,
    shielded_tokens: int | None,
) -> bool:
    """Flag completed small-task offloads that shielded negligible Brain context (#109)."""
    if scene not in LOW_ROI_SCENES or outcome != "ok":
        return False
    if worker_total <= 0 or shielded_tokens is None:
        return False
    if shielded_tokens <= 0:
        return True
    return brief_tokens_est >= LOW_ROI_MIN_BRIEF_TOKENS and brief_tokens_est >= shielded_tokens


def resolve_audit_path(state_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Resolve the private audit.jsonl path (~/.local/state/agent-offload/audit.jsonl)."""
    override = os.environ.get("AGENT_OFFLOAD_AUDIT_PATH")
    if override:
        return pathlib.Path(override).expanduser()
    if state_dir is not None:
        return state_dir.parent / "audit.jsonl"
    xdg = os.environ.get("XDG_STATE_HOME")
    base = pathlib.Path(xdg).expanduser() if xdg else (pathlib.Path.home() / ".local" / "state")
    return base / "agent-offload" / "audit.jsonl"


AUDIT_MAX_BYTES = 10 * 1024 * 1024


def append_audit_event(
    event: dict[str, Any],
    *,
    audit_path: pathlib.Path,
    max_bytes: int = AUDIT_MAX_BYTES,
) -> None:
    """Atomically append one JSONL event with 0600 permissions, locked rotation, and thread+process locking."""
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(audit_path.parent, 0o700)
    except OSError:
        pass
    payload = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    lock_path = audit_path.with_name(f"{audit_path.name}.lock")
    with _AUDIT_THREAD_LOCK:
        with platform_io.file_lock(lock_path):
            if max_bytes and max_bytes > 0:
                try:
                    if audit_path.is_file() and audit_path.stat().st_size >= max_bytes:
                        rotated = audit_path.with_name(f"{audit_path.name}.1")
                        platform_io.atomic_replace(audit_path, rotated)
                except OSError:
                    pass
            fd = os.open(str(audit_path), flags, 0o600)
            try:
                view = memoryview(payload)
                written = 0
                while written < len(payload):
                    n = os.write(fd, view[written:])
                    if n <= 0:
                        break
                    written += n
            finally:
                os.close(fd)
            try:
                os.chmod(audit_path, 0o600)
            except OSError:
                pass


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_PRE_EXEC_BLOCK_OUTCOMES: frozenset[str] = frozenset({
    "circuit_breaker_tripped",
    "config_error",
    "max_rounds_exceeded",
})


def _redact_error_snippet(raw: Any, max_len: int = 240) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = re.sub(r"\b(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z\-_]{20,})", "[REDACTED]", text)
    text = re.sub(r"(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)([?&](?:api_key|key|token)=)[^&\s\"']+", r"\1[REDACTED]", text)
    return text[:max_len]


def build_run_event(
    *,
    scene: str,
    access: str,
    backend: str,
    model: str,
    thinking: str,
    ok: bool,
    partial: bool,
    timed_out: bool,
    needs_brain_decision: bool,
    config_error: bool,
    read_only_violation: bool,
    circuit_breaker_tripped: bool,
    stall_detected: bool = False,
    error: str | None,
    duration_ms: int,
    turns: int,
    tool_calls: int,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    worker_cost_usd: float,
    returned_text: str,
    cwd: str | None = None,
    user_config: dict[str, Any] | None = None,
    fallback_from: str | None = None,
    fallback_to: str | None = None,
    fallback_reason: str | None = None,
    handoff_from: str | None = None,
    session_key: str | None = None,
    group_id: str | None = None,
    resolved_model: str | None = None,
    resolved_model_observable: bool | None = None,
    cost_from_provider: bool | None = None,
    reasoning_tokens: int = 0,
    is_gray: bool = False,
    state_dir: Any = None,
) -> dict[str, Any]:
    if circuit_breaker_tripped:
        outcome = "circuit_breaker_tripped"
        guardrail_reason: str | None = "circuit_breaker_tripped"
    elif stall_detected:
        outcome = "stall_detected"
        guardrail_reason = "stall_detected"
    elif read_only_violation:
        outcome = "read_only_violation"
        guardrail_reason = "read_only_violation"
    elif config_error:
        outcome = "config_error"
        guardrail_reason = "config_error"
    elif error == "max_rounds_exceeded":
        outcome = "max_rounds_exceeded"
        guardrail_reason = "max_rounds_exceeded"
    elif error == "stopped":
        outcome = "stopped"
        guardrail_reason = None
    elif needs_brain_decision:
        outcome = "escalated"
        guardrail_reason = None
    elif partial:
        outcome = "partial_timeout"
        guardrail_reason = None
    elif timed_out:
        outcome = "timeout"
        guardrail_reason = None
    elif ok:
        outcome = "ok"
        guardrail_reason = None
    else:
        outcome = "error"
        guardrail_reason = None

    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    cr_tok = max(0, int(cache_read_tokens))
    cw_tok = max(0, int(cache_write_tokens))
    worker_total = in_tok + cr_tok + cw_tok + out_tok
    brief_tokens_est = estimate_tokens(returned_text)

    ref_brain = get_reference_brain(user_config, state_dir=state_dir)
    brain_billing = get_brain_billing(user_config)
    worker_billing = get_worker_billing(backend, model, user_config, group_id=group_id)

    raw_worker_cost = 0.0 if cost_from_provider is False else max(0.0, float(worker_cost_usd or 0.0))
    effective_worker_cost: float | None
    if raw_worker_cost > 0.0:
        effective_worker_cost = raw_worker_cost
        worker_cost_estimated = False
        cost_status = "provider"
    else:
        cost_status, resolved_pricing = resolve_model_pricing(
            model,
            user_config=user_config,
            worker_billing=worker_billing,
            state_dir=state_dir,
        )
        if cost_status == "free":
            effective_worker_cost = 0.0
            worker_cost_estimated = False
        elif resolved_pricing is not None:
            effective_worker_cost = (
                estimate_cost_usd(
                    resolved_pricing,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=cr_tok,
                    cache_write_tokens=cw_tok,
                )
                if worker_total > 0
                else 0.0
            )
            worker_cost_estimated = worker_total > 0
        else:
            effective_worker_cost = None
            worker_cost_estimated = False

    credit_savings = bool(
        ok
        and not partial
        and not timed_out
        and not read_only_violation
        and not circuit_breaker_tripped
        and not stall_detected
        and not config_error
    )
    if outcome in _PRE_EXEC_BLOCK_OUTCOMES and worker_total == 0 and raw_worker_cost == 0.0:
        metered: bool | None = None
    elif cost_status == "unpriced":
        metered = False
    else:
        metered = bool(worker_total > 0 or raw_worker_cost > 0.0)
    est_saved: float | None
    if worker_total > 0 and credit_savings:
        shielded_tokens: int | None = max(0, worker_total - brief_tokens_est)
        raw_brain_cost = estimate_cost_usd(
            ref_brain["cost_per_1m"],
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cr_tok,
            cache_write_tokens=cw_tok,
        )
        brief_ingest_cost = estimate_cost_usd(
            ref_brain["cost_per_1m"],
            input_tokens=brief_tokens_est,
            output_tokens=0,
        )
        est_brain_cost = round(max(0.0, raw_brain_cost - brief_ingest_cost), 6)
        if effective_worker_cost is None:
            est_saved = None
        else:
            est_saved = round(max(0.0, est_brain_cost - effective_worker_cost), 6)
        wasted_usd = 0.0
    else:
        shielded_tokens = 0 if worker_total > 0 else None
        est_brain_cost = 0.0
        est_saved = 0.0
        wasted_usd = round(effective_worker_cost, 6) if (not credit_savings and effective_worker_cost is not None) else 0.0

    low_roi = is_low_roi_run(
        scene=scene,
        outcome=outcome,
        worker_total=worker_total,
        brief_tokens_est=brief_tokens_est,
        shielded_tokens=shielded_tokens,
    )

    ts = time.time()
    evt: dict[str, Any] = {
        "v": AUDIT_SCHEMA_VERSION,
        "ts": round(ts, 3),
        "ts_iso": _utc_iso(ts),
        "run_id": uuid.uuid4().hex[:12],
        "event": "run",
        "outcome": outcome,
        "scene": scene,
        "access": access,
        "backend": backend,
        "model": model,
        "thinking": thinking,
        "duration_ms": max(0, int(duration_ms)),
        "turns": max(0, int(turns)),
        "tool_calls": max(0, int(tool_calls)),
        "worker_tokens": {
            "input": in_tok,
            "output": out_tok,
            "cache_read": cr_tok,
            "cache_write": cw_tok,
            "total": worker_total,
        },
        "brief_tokens_est": brief_tokens_est,
        "shielded_tokens": shielded_tokens,
        "worker_cost_usd": round(effective_worker_cost, 6) if effective_worker_cost is not None else None,
        "worker_cost_estimated": worker_cost_estimated,
        "cost_status": cost_status,
        "ref_brain_model": ref_brain["canonical"],
        "brain_billing": brain_billing,
        "worker_billing": worker_billing,
        "low_roi": low_roi,
        "est_brain_cost_usd": est_brain_cost,
        "est_saved_usd": est_saved,
        "wasted_usd": wasted_usd,
        "metered": metered,
        "guardrail_reason": guardrail_reason,
        "catalog_version": CATALOG_VERSION,
        "cwd_name": pathlib.Path(cwd).name if cwd else "",
    }
    if fallback_from and fallback_to:
        evt["fallback_from"] = fallback_from
        evt["fallback_to"] = fallback_to
        evt["fallback_reason"] = _redact_error_snippet(fallback_reason)
        evt["fallback_tag"] = f"[FALLBACK: {fallback_from} -> {fallback_to}]"
    if handoff_from:
        evt["handoff_from"] = handoff_from
    if session_key and str(session_key).strip():
        evt["session_key"] = str(session_key).strip()
    if group_id and str(group_id).strip():
        evt["group_id"] = str(group_id).strip()
    if resolved_model and str(resolved_model).strip():
        evt["resolved_model"] = str(resolved_model).strip()
    if resolved_model_observable is not None:
        evt["resolved_model_observable"] = bool(resolved_model_observable)
    if cost_from_provider is not None:
        evt["cost_from_provider"] = bool(cost_from_provider)
    if int(reasoning_tokens or 0) > 0:
        evt["worker_tokens"]["reasoning"] = int(reasoning_tokens)
    if is_gray:
        evt["is_gray"] = True
    if error and str(error).strip():
        evt["error"] = _redact_error_snippet(error)
    return evt


def build_native_dispatch_event(
    *,
    host: str,
    scene: str,
    agent_name: str = "",
    model: str = "",
    duration_ms: int = 0,
    cwd: str | None = None,
) -> dict[str, Any]:
    """Build an honest unmetered audit event for a verified host-native cheap subagent run."""
    ts = time.time()
    host_clean = str(host or "unknown").strip().lower()
    return {
        "v": AUDIT_SCHEMA_VERSION,
        "ts": round(ts, 3),
        "ts_iso": _utc_iso(ts),
        "run_id": uuid.uuid4().hex[:12],
        "event": "run",
        "execution_mode": "host_native",
        "meter_status": "unmetered",
        "outcome": "ok",
        "scene": scene or "research",
        "access": "read",
        "backend": f"native:{host_clean}",
        "model": model or "cheap",
        "agent_name": agent_name,
        "thinking": "",
        "duration_ms": max(0, int(duration_ms or 0)),
        "turns": 0,
        "tool_calls": 0,
        "worker_tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0},
        "brief_tokens_est": 0,
        "shielded_tokens": 0,
        "worker_cost_usd": 0.0,
        "worker_cost_estimated": False,
        "ref_brain_model": "",
        "est_brain_cost_usd": 0.0,
        "est_saved_usd": 0.0,
        "wasted_usd": 0.0,
        "metered": False,
        "guardrail_reason": None,
        "catalog_version": CATALOG_VERSION,
        "cwd_name": pathlib.Path(cwd).name if cwd else "",
    }


def record_native_telemetry(
    event: dict[str, Any],
    *,
    audit_path: pathlib.Path | None = None,
) -> None:
    """Fail-open best-effort append of a native/guardrail telemetry record to audit.jsonl."""
    try:
        target = audit_path or default_audit_path()
        append_audit_event(event, audit_path=target)
    except Exception:
        pass


def build_guardrail_event(
    *,
    reason: str,
    scene: str = "",
    backend: str = "",
    model: str = "",
    message: str = "",
    cwd: str | None = None,
) -> dict[str, Any]:
    ts = time.time()
    return {
        "v": AUDIT_SCHEMA_VERSION,
        "ts": round(ts, 3),
        "ts_iso": _utc_iso(ts),
        "run_id": uuid.uuid4().hex[:12],
        "event": "guardrail",
        "outcome": "blocked",
        "guardrail_reason": reason,
        "scene": scene,
        "backend": backend,
        "model": model,
        "message": (message or "")[:240],
        "catalog_version": CATALOG_VERSION,
        "cwd_name": pathlib.Path(cwd).name if cwd else "",
    }


def classify_policy_error_reason(message: str) -> str:
    low = (message or "").lower()
    if "nested offload" in low:
        return "nested_depth_blocked"
    if "bare cli default" in low or "unbound" in low or "no cheap model bound" in low:
        return "bare_default_blocked"
    if "forbidden" in low or "frontier" in low or "brain model" in low:
        return "forbidden_model_blocked"
    if "overlapping" in low:
        return "parallel_write_overlap"
    if "session" in low and "backend" in low:
        return "session_backend_mismatch"
    if "budget_exceeded" in low or "budget" in low:
        return "budget_exceeded"
    if "trust_violation" in low or "trust=" in low:
        return "trust_violation"
    if "thinking" in low:
        return "invalid_thinking"
    return "policy_error"


def _window_cutoff(window: str, now_ts: float) -> float | None:
    if window == "today":
        lt = time.localtime(now_ts)
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, lt.tm_wday, lt.tm_yday, lt.tm_isdst))
    if window == "7d":
        return now_ts - 7 * 86400.0
    return None


def read_audit_events(
    audit_path: pathlib.Path,
    *,
    include_rotated: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """Read and parse `audit.jsonl` (plus optional `.1` rotated file) in a single pass."""
    events: list[dict[str, Any]] = []
    skipped = 0
    paths: list[pathlib.Path] = []
    if include_rotated:
        rotated = audit_path.with_name(f"{audit_path.name}.1")
        if rotated.is_file():
            paths.append(rotated)
    if audit_path.is_file():
        paths.append(audit_path)
    for p in paths:
        try:
            raw_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw_line in raw_lines:
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if not isinstance(ev, dict):
                skipped += 1
                continue
            events.append(ev)
    return events, skipped


def _median_int(values: list[int]) -> int:
    if not values:
        return 0
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) // 2


def compute_attribution_from_events(
    events: list[dict[str, Any]],
    *,
    window: str = "all",
    now: float | None = None,
    max_chains: int = 20,
) -> dict[str, Any]:
    """Compute per-scene time/token/waste funnel and multi-step task chains (#110)."""
    now_ts = time.time() if now is None else float(now)
    cutoff = _window_cutoff(window, now_ts)

    run_rows: list[dict[str, Any]] = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("event") != "run":
            continue
        ts_val = ev.get("ts")
        if cutoff is not None:
            try:
                if float(ts_val) < cutoff:
                    continue
            except (TypeError, ValueError):
                continue
        wt = ev.get("worker_tokens") if isinstance(ev.get("worker_tokens"), dict) else {}
        try:
            dur_ms = max(0, int(ev.get("duration_ms") or 0))
            in_t = max(0, int(wt.get("input") or 0))
            cr_t = max(0, int(wt.get("cache_read") or 0))
            cw_t = max(0, int(wt.get("cache_write") or 0))
            out_t = max(0, int(wt.get("output") or 0))
            tot_t = max(in_t + cr_t + cw_t + out_t, int(wt.get("total") or 0))
            brief_t = max(0, int(ev.get("brief_tokens_est") or 0))
            sh_raw = ev.get("shielded_tokens")
            sh_t = max(0, int(sh_raw)) if sh_raw is not None else 0
            w_cost = max(0.0, float(ev.get("worker_cost_usd") or 0.0))
            outcome = str(ev.get("outcome") or "error")
            if "wasted_usd" in ev and ev.get("wasted_usd") is not None:
                wasted = max(0.0, float(ev.get("wasted_usd") or 0.0))
            else:
                wasted = w_cost if outcome not in ("ok", "escalated") else 0.0
            if not (math.isfinite(w_cost) and math.isfinite(wasted)):
                continue
        except (TypeError, ValueError):
            continue
        scene = str(ev.get("scene") or "unknown")
        low_roi = (
            bool(ev.get("low_roi"))
            if "low_roi" in ev
            else is_low_roi_run(
                scene=scene,
                outcome=outcome,
                worker_total=tot_t,
                brief_tokens_est=brief_t,
                shielded_tokens=sh_t if sh_raw is not None else None,
            )
        )
        run_rows.append(
            {
                "run_id": str(ev.get("run_id") or ""),
                "ts": float(ts_val or 0.0) if isinstance(ts_val, (int, float)) else 0.0,
                "ts_iso": str(ev.get("ts_iso") or ""),
                "cwd_name": str(ev.get("cwd_name") or ""),
                "scene": scene,
                "backend": str(ev.get("backend") or "unknown"),
                "model": str(ev.get("model") or ""),
                "outcome": outcome,
                "duration_ms": dur_ms,
                "total_tokens": tot_t,
                "shielded_tokens": sh_t,
                "worker_cost_usd": round(w_cost, 6),
                "wasted_usd": round(wasted, 6),
                "low_roi": low_roi,
                "stall": outcome in ("stall_detected", "stall_escalated"),
                "failed": outcome not in ("ok", "escalated"),
                "handoff_from": str(ev.get("handoff_from") or "").strip(),
                "session_key": str(ev.get("session_key") or ev.get("session_id") or "").strip(),
                "job_id": str(ev.get("job_id") or "").strip(),
            }
        )

    total_dur = sum(r["duration_ms"] for r in run_rows)
    total_tok = sum(r["total_tokens"] for r in run_rows)
    total_sh = sum(r["shielded_tokens"] for r in run_rows)
    total_wasted = sum(r["wasted_usd"] for r in run_rows)
    total_failed = sum(1 for r in run_rows if r["failed"])

    buckets: dict[str, dict[str, Any]] = {}
    for r in run_rows:
        b = buckets.setdefault(
            r["scene"],
            {
                "scene": r["scene"],
                "runs": 0,
                "ok": 0,
                "failed": 0,
                "stall_runs": 0,
                "low_roi_runs": 0,
                "duration_ms": 0,
                "_durs": [],
                "total_tokens": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "wasted_usd": 0.0,
            },
        )
        b["runs"] += 1
        if r["outcome"] in ("ok", "escalated"):
            b["ok"] += 1
        if r["failed"]:
            b["failed"] += 1
        if r["stall"]:
            b["stall_runs"] += 1
        if r["low_roi"]:
            b["low_roi_runs"] += 1
        b["duration_ms"] += r["duration_ms"]
        b["_durs"].append(r["duration_ms"])
        b["total_tokens"] += r["total_tokens"]
        b["shielded_tokens"] += r["shielded_tokens"]
        b["worker_cost_usd"] = round(b["worker_cost_usd"] + r["worker_cost_usd"], 6)
        b["wasted_usd"] = round(b["wasted_usd"] + r["wasted_usd"], 6)

    scene_funnel: list[dict[str, Any]] = []
    for b in sorted(buckets.values(), key=lambda x: (-x["duration_ms"], -x["runs"], x["scene"])):
        durs = b.pop("_durs")
        b["median_duration_ms"] = _median_int(durs)
        b["duration_share_pct"] = round(100.0 * b["duration_ms"] / total_dur, 1) if total_dur > 0 else 0.0
        b["token_share_pct"] = round(100.0 * b["total_tokens"] / total_tok, 1) if total_tok > 0 else 0.0
        b["shielded_share_pct"] = round(100.0 * b["shielded_tokens"] / total_sh, 1) if total_sh > 0 else 0.0
        if total_wasted > 0:
            b["waste_share_pct"] = round(100.0 * b["wasted_usd"] / total_wasted, 1)
        elif total_failed > 0:
            b["waste_share_pct"] = round(100.0 * b["failed"] / total_failed, 1)
        else:
            b["waste_share_pct"] = 0.0
        b["low_roi_share_pct"] = round(100.0 * b["low_roi_runs"] / b["runs"], 1) if b["runs"] > 0 else 0.0
        scene_funnel.append(b)

    # Group multi-step task chains via union-find over explicit session_key and handoff_from links.
    n = len(run_rows)
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    id_to_idx: dict[str, int] = {}
    session_first: dict[str, int] = {}
    handoff_first: dict[str, int] = {}
    for i, r in enumerate(run_rows):
        if r["run_id"]:
            id_to_idx[r["run_id"]] = i
        if r["job_id"]:
            id_to_idx[r["job_id"]] = i
        sk = r["session_key"]
        if sk:
            if sk in session_first:
                _union(session_first[sk], i)
            else:
                session_first[sk] = i
    for i, r in enumerate(run_rows):
        hf = r["handoff_from"]
        if not hf:
            continue
        if hf in id_to_idx:
            _union(id_to_idx[hf], i)
        if hf in handoff_first:
            _union(handoff_first[hf], i)
        else:
            handoff_first[hf] = i

    grouped: dict[int, list[dict[str, Any]]] = {}
    for i, r in enumerate(run_rows):
        grouped.setdefault(_find(i), []).append(r)

    task_chains: list[dict[str, Any]] = []
    for steps in grouped.values():
        if len(steps) < 2:
            continue
        steps_sorted = sorted(steps, key=lambda x: (x["ts"], x["ts_iso"]))
        first = steps_sorted[0]
        last = steps_sorted[-1]
        chain_id = (
            next((s["session_key"] for s in steps_sorted if s["session_key"]), "")
            or next((s["handoff_from"] for s in steps_sorted if s["handoff_from"]), "")
            or first["run_id"]
            or "chain"
        )
        task_chains.append(
            {
                "chain_id": chain_id,
                "cwd_name": first["cwd_name"] or next((s["cwd_name"] for s in steps_sorted if s["cwd_name"]), ""),
                "stages": [s["scene"] for s in steps_sorted],
                "steps_count": len(steps_sorted),
                "total_duration_ms": sum(s["duration_ms"] for s in steps_sorted),
                "total_tokens": sum(s["total_tokens"] for s in steps_sorted),
                "total_shielded_tokens": sum(s["shielded_tokens"] for s in steps_sorted),
                "total_cost_usd": round(sum(s["worker_cost_usd"] for s in steps_sorted), 6),
                "total_wasted_usd": round(sum(s["wasted_usd"] for s in steps_sorted), 6),
                "failed_steps": sum(1 for s in steps_sorted if s["failed"]),
                "stall_steps": sum(1 for s in steps_sorted if s["stall"]),
                "low_roi_steps": sum(1 for s in steps_sorted if s["low_roi"]),
                "started_ts": first["ts"],
                "latest_ts": last["ts"],
                "started_ts_iso": first["ts_iso"],
                "steps": [
                    {
                        "run_id": s["run_id"],
                        "ts_iso": s["ts_iso"],
                        "scene": s["scene"],
                        "backend": s["backend"],
                        "model": s["model"],
                        "outcome": s["outcome"],
                        "duration_ms": s["duration_ms"],
                        "total_tokens": s["total_tokens"],
                        "shielded_tokens": s["shielded_tokens"],
                        "worker_cost_usd": s["worker_cost_usd"],
                        "wasted_usd": s["wasted_usd"],
                        "low_roi": s["low_roi"],
                        "handoff_from": s["handoff_from"],
                        "session_key": s["session_key"],
                    }
                    for s in steps_sorted
                ],
            }
        )
    task_chains.sort(key=lambda c: (-c["latest_ts"], c["chain_id"]))
    if max_chains > 0:
        task_chains = task_chains[:max_chains]

    return {
        "scene_funnel": scene_funnel,
        "task_chains": task_chains,
    }


def read_hook_direct_tool_calls(
    state_dir: pathlib.Path | None,
    *,
    repo_key: str | None = None,
) -> int | None:
    """Read hook-observed direct tool-call counts from ``direct_tool_stats.json`` (fail-open)."""
    if state_dir is None:
        return None
    stats_path = state_dir / "direct_tool_stats.json"
    if not stats_path.is_file():
        return None
    try:
        data = json.loads(stats_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    repos = data.get("repos")
    if isinstance(repos, dict):
        if repo_key:
            rec = repos.get(repo_key)
            if isinstance(rec, dict) and isinstance(rec.get("direct_tool_calls"), (int, float)):
                return max(0, int(rec["direct_tool_calls"]))
            return 0
        total = 0
        found = False
        for rec in repos.values():
            if isinstance(rec, dict) and isinstance(rec.get("direct_tool_calls"), (int, float)):
                total += max(0, int(rec["direct_tool_calls"]))
                found = True
        if found:
            return total
    raw_total = data.get("direct_tool_calls")
    if isinstance(raw_total, (int, float)):
        return max(0, int(raw_total))
    return None


def compute_stats(
    audit_path: pathlib.Path,
    *,
    window: str = "all",
    now: float | None = None,
    user_config: dict[str, Any] | None = None,
    breakdown: bool = False,
    hook_profile: str | None = None,
    direct_tool_calls: int | None = None,
    state_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    events, skipped = read_audit_events(audit_path)
    obs_direct = direct_tool_calls
    if obs_direct is None and window == "all":
        resolved_sd = state_dir
        if resolved_sd is None:
            env_sd = os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip()
            if env_sd:
                resolved_sd = pathlib.Path(env_sd).expanduser()
            elif audit_path is not None:
                resolved_sd = audit_path.parent / "state"
        obs_direct = read_hook_direct_tool_calls(resolved_sd)
    return compute_stats_from_events(
        events,
        audit_path=audit_path,
        window=window,
        now=now,
        skipped_lines=skipped,
        user_config=user_config,
        breakdown=breakdown,
        hook_profile=hook_profile,
        direct_tool_calls=obs_direct,
    )


def compute_stats_from_events(
    events: list[dict[str, Any]],
    *,
    audit_path: pathlib.Path | None = None,
    window: str = "all",
    now: float | None = None,
    skipped_lines: int = 0,
    user_config: dict[str, Any] | None = None,
    breakdown: bool = False,
    hook_profile: str | None = None,
    direct_tool_calls: int | None = None,
) -> dict[str, Any]:
    now_ts = time.time() if now is None else float(now)
    cutoff = _window_cutoff(window, now_ts)

    runs_total = 0
    runs_ok = 0
    runs_partial = 0
    runs_failed = 0
    runs_stopped = 0
    runs_escalated = 0
    runs_measured_tokens = 0
    runs_unmeasured_tokens = 0
    fallback_runs = 0
    total_duration_ms = 0
    total_shielded_tokens = 0
    total_brief_tokens_est = 0
    total_worker_input = 0
    total_worker_cache_read = 0
    total_worker_cache_write = 0
    total_worker_output = 0
    total_worker_cost_usd = 0.0
    total_est_brain_cost_usd = 0.0
    total_est_saved_usd = 0.0
    total_wasted_usd = 0.0
    unmetered_runs = 0
    native_runs = 0
    low_roi_runs = 0
    worker_billing_counts: dict[str, int] = {"api": 0, "subscription": 0, "free": 0}
    last_event_brain_billing: str | None = None
    ref_brains: set[str] = set()
    guardrail_catches: dict[str, int] = {}
    by_scene: dict[str, dict[str, Any]] = {}
    by_backend: dict[str, dict[str, Any]] = {}
    events_read = 0

    for ev in events:
        if not isinstance(ev, dict):
            skipped_lines += 1
            continue
        ts = ev.get("ts")
        if cutoff is not None:
            try:
                if float(ts) < cutoff:
                    continue
            except (TypeError, ValueError):
                skipped_lines += 1
                continue
        ev_type = ev.get("event")
        gr = ev.get("guardrail_reason")
        if ev_type != "run":
            events_read += 1
            if isinstance(gr, str) and gr:
                guardrail_catches[gr] = guardrail_catches.get(gr, 0) + 1
            continue

        try:
            wt = ev.get("worker_tokens") or {}
            if not isinstance(wt, dict):
                raise TypeError("worker_tokens must be dict")
            dur_i = max(0, int(ev.get("duration_ms") or 0))
            in_t = max(0, int(wt.get("input") or 0))
            cr_t = max(0, int(wt.get("cache_read") or 0))
            cw_t = max(0, int(wt.get("cache_write") or 0))
            out_t = max(0, int(wt.get("output") or 0))
            brief_t = max(0, int(ev.get("brief_tokens_est") or 0))
            sh_raw = ev.get("shielded_tokens")
            sh_val = max(0, int(sh_raw)) if sh_raw is not None else None
            w_cost = max(0.0, float(ev.get("worker_cost_usd") or 0.0))
            b_cost = max(0.0, float(ev.get("est_brain_cost_usd") or 0.0))
            saved = max(0.0, float(ev.get("est_saved_usd") or 0.0))
            raw_outcome = str(ev.get("outcome") or "error")
            if "wasted_usd" in ev and ev.get("wasted_usd") is not None:
                wasted = max(0.0, float(ev.get("wasted_usd") or 0.0))
            else:
                wasted = w_cost if raw_outcome not in ("ok", "escalated") else 0.0
            if not (
                math.isfinite(w_cost)
                and math.isfinite(b_cost)
                and math.isfinite(saved)
                and math.isfinite(wasted)
            ):
                raise ValueError("non-finite cost")
            if "metered" in ev:
                raw_metered = ev.get("metered")
                ev_metered: bool | None = None if raw_metered is None else bool(raw_metered)
            elif raw_outcome in _PRE_EXEC_BLOCK_OUTCOMES and (in_t + cr_t + cw_t + out_t) == 0 and w_cost == 0.0:
                ev_metered = None
            else:
                ev_metered = bool((in_t + cr_t + cw_t + out_t) > 0 or w_cost > 0.0)
        except (TypeError, ValueError):
            skipped_lines += 1
            continue

        events_read += 1
        if isinstance(gr, str) and gr:
            guardrail_catches[gr] = guardrail_catches.get(gr, 0) + 1

        runs_total += 1
        if ev.get("execution_mode") == "host_native" or str(ev.get("backend") or "").startswith("native:"):
            native_runs += 1
        if ev.get("fallback_from") and ev.get("fallback_to"):
            fallback_runs += 1
        outcome = str(ev.get("outcome") or "error")
        if outcome == "ok":
            runs_ok += 1
        elif outcome == "escalated":
            runs_escalated += 1
        elif outcome == "partial_timeout":
            runs_partial += 1
        elif outcome == "stopped":
            runs_stopped += 1
        else:
            runs_failed += 1

        total_duration_ms += dur_i
        total_worker_input += in_t
        total_worker_cache_read += cr_t
        total_worker_cache_write += cw_t
        total_worker_output += out_t
        total_brief_tokens_est += brief_t

        if sh_val is not None:
            sh_int = sh_val
            total_shielded_tokens += sh_int
            runs_measured_tokens += 1
        else:
            sh_int = 0
            runs_unmeasured_tokens += 1

        total_worker_cost_usd += w_cost
        total_est_brain_cost_usd += b_cost
        total_est_saved_usd += saved
        total_wasted_usd += wasted
        if ev_metered is False:
            unmetered_runs += 1
        ev_brain_bill = ev.get("brain_billing")
        if isinstance(ev_brain_bill, str) and ev_brain_bill.strip():
            last_event_brain_billing = normalize_billing_mode(ev_brain_bill)
        ev_worker_bill_raw = ev.get("worker_billing")
        if isinstance(ev_worker_bill_raw, str) and ev_worker_bill_raw.strip():
            ev_worker_bill = normalize_billing_mode(ev_worker_bill_raw)
        elif ev.get("execution_mode") == "host_native" or str(ev.get("backend") or "").startswith("native:"):
            ev_worker_bill = "subscription"
        else:
            ev_worker_bill = "api"
        worker_billing_counts[ev_worker_bill] = worker_billing_counts.get(ev_worker_bill, 0) + 1
        ev_low_roi = (
            bool(ev.get("low_roi"))
            if "low_roi" in ev
            else is_low_roi_run(
                scene=str(ev.get("scene") or ""),
                outcome=outcome,
                worker_total=in_t + cr_t + cw_t + out_t,
                brief_tokens_est=brief_t,
                shielded_tokens=sh_val,
            )
        )
        if ev_low_roi:
            low_roi_runs += 1
        if ev.get("ref_brain_model"):
            ref_brains.add(str(ev["ref_brain_model"]))

        sc_name = str(ev.get("scene") or "unknown")
        sc_b = by_scene.setdefault(
            sc_name,
            {
                "runs": 0,
                "ok": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "est_saved_usd": 0.0,
                "wasted_usd": 0.0,
                "unmetered_runs": 0,
                "low_roi_runs": 0,
            },
        )
        sc_b["runs"] += 1
        if outcome in ("ok", "escalated"):
            sc_b["ok"] += 1
        sc_b["shielded_tokens"] += sh_int
        sc_b["worker_cost_usd"] = round(sc_b["worker_cost_usd"] + w_cost, 6)
        sc_b["est_saved_usd"] = round(sc_b["est_saved_usd"] + saved, 6)
        sc_b["wasted_usd"] = round(sc_b["wasted_usd"] + wasted, 6)
        if ev_metered is False:
            sc_b["unmetered_runs"] += 1
        if ev_low_roi:
            sc_b["low_roi_runs"] += 1

        bk_name = str(ev.get("backend") or "unknown")
        bk_b = by_backend.setdefault(
            bk_name,
            {
                "runs": 0,
                "ok": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "est_saved_usd": 0.0,
                "wasted_usd": 0.0,
                "unmetered_runs": 0,
            },
        )
        bk_b["runs"] += 1
        if outcome in ("ok", "escalated"):
            bk_b["ok"] += 1
        bk_b["shielded_tokens"] += sh_int
        bk_b["worker_cost_usd"] = round(bk_b["worker_cost_usd"] + w_cost, 6)
        bk_b["est_saved_usd"] = round(bk_b["est_saved_usd"] + saved, 6)
        bk_b["wasted_usd"] = round(bk_b["wasted_usd"] + wasted, 6)
        if ev_metered is False:
            bk_b["unmetered_runs"] += 1

    total_in_all = total_worker_input + total_worker_cache_read + total_worker_cache_write
    kv_hit_pct = round(100.0 * total_worker_cache_read / total_in_all, 1) if total_in_all > 0 else 0.0
    cfg_brain_billing = get_brain_billing(user_config) if user_config is not None else None
    effective_brain_billing = (
        cfg_brain_billing
        if (cfg_brain_billing and cfg_brain_billing != "api")
        else (last_event_brain_billing or cfg_brain_billing or "api")
    )

    norm_hook_profile = (str(hook_profile).strip().lower() if hook_profile else "") or None
    hook_direct_ratio: dict[str, Any] | None = None
    if norm_hook_profile and norm_hook_profile != "full":
        hook_direct_ratio = {
            "status": "n/a",
            "label": "hook-observed",
            "denominator": "tool_calls",
            "hook_profile": norm_hook_profile,
            "direct_tool_calls": None,
            "offload_runs": runs_total,
            "ratio_pct": None,
        }
    elif direct_tool_calls is not None and (direct_tool_calls + runs_total) > 0:
        denom = int(direct_tool_calls) + runs_total
        hook_direct_ratio = {
            "status": "ok",
            "label": "hook-observed",
            "denominator": "tool_calls",
            "hook_profile": norm_hook_profile or "full",
            "direct_tool_calls": int(direct_tool_calls),
            "offload_runs": runs_total,
            "ratio_pct": round(100.0 * int(direct_tool_calls) / denom, 1),
        }

    result = {
        "window": window,
        "audit_path": str(audit_path) if audit_path is not None else "",
        "events_read": events_read,
        "skipped_lines": skipped_lines,
        "runs_total": runs_total,
        "runs_ok": runs_ok,
        "runs_partial": runs_partial,
        "runs_escalated": runs_escalated,
        "runs_failed": runs_failed,
        "runs_stopped": runs_stopped,
        "runs_measured_tokens": runs_measured_tokens,
        "runs_unmeasured_tokens": runs_unmeasured_tokens,
        "fallback_runs": fallback_runs,
        "flagship_calls_offloaded": runs_ok,
        "low_roi_runs": low_roi_runs,
        "brain_billing": effective_brain_billing,
        "worker_billing_counts": worker_billing_counts,
        "total_duration_ms": total_duration_ms,
        "total_shielded_tokens": total_shielded_tokens,
        "total_brief_tokens_est": total_brief_tokens_est,
        "total_worker_input": total_worker_input,
        "total_worker_cache_read": total_worker_cache_read,
        "total_worker_cache_write": total_worker_cache_write,
        "total_worker_output": total_worker_output,
        "kv_cache_hit_rate_pct": kv_hit_pct,
        "total_worker_cost_usd": round(total_worker_cost_usd, 6),
        "total_est_brain_cost_usd": round(total_est_brain_cost_usd, 6),
        "total_est_saved_usd": round(total_est_saved_usd, 6),
        "total_wasted_usd": round(total_wasted_usd, 6),
        "unmetered_runs": unmetered_runs,
        "native_runs": native_runs,
        "hook_observed_direct_ratio": hook_direct_ratio,
        "ref_brain_models": sorted(ref_brains),
        "guardrail_catches": dict(sorted(guardrail_catches.items(), key=lambda kv: (-kv[1], kv[0]))),
        "by_scene": dict(sorted(by_scene.items(), key=lambda kv: (-kv[1]["runs"], kv[0]))),
        "by_backend": dict(sorted(by_backend.items(), key=lambda kv: (-kv[1]["runs"], kv[0]))),
    }
    if breakdown:
        result["attribution"] = compute_attribution_from_events(events, window=window, now=now_ts)
    return result


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000.0:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000.0:.1f}k"
    return str(n)


def format_stats_report(summary: dict[str, Any], *, lang: str = "en", breakdown: bool = False) -> str:
    lines: list[str] = [
        t("stats.title", lang, window=summary["window"]),
        t("stats.ledger", lang, path=summary["audit_path"]),
    ]
    if summary["runs_total"] == 0 and not summary["guardrail_catches"]:
        lines.append(t("stats.no_events", lang))
        if summary["skipped_lines"]:
            lines.append(t("stats.skipped_note", lang, count=summary["skipped_lines"]))
        return "\n".join(lines)

    dur_s = summary["total_duration_ms"] / 1000.0
    fallback_note = (
        f", fallback={summary['fallback_runs']}"
        if summary.get("fallback_runs", 0) > 0
        else ""
    )
    lines.append(
        t(
            "stats.runs",
            lang,
            total=summary["runs_total"],
            ok=summary["runs_ok"],
            partial=summary["runs_partial"],
            escalated=summary["runs_escalated"],
            stopped=summary["runs_stopped"],
            failed=summary["runs_failed"],
            fallback_note=fallback_note,
            seconds=dur_s,
        )
    )
    unm = summary["runs_unmeasured_tokens"]
    unm_note = t("stats.unmeasured_note", lang, count=unm) if unm else ""
    lines.append(
        t(
            "stats.shielded",
            lang,
            tokens=_fmt_tokens(summary["total_shielded_tokens"]),
            measured=summary["runs_measured_tokens"],
            unmeasured_note=unm_note,
        )
    )
    lines.append(t("stats.kv", lang, rate=summary["kv_cache_hit_rate_pct"]))
    refs = ", ".join(summary["ref_brain_models"]) or t("stats.default_refs", lang)
    brain_bill = str(summary.get("brain_billing") or "api")
    wb_counts = summary.get("worker_billing_counts") or {}
    if brain_bill in ("subscription", "free"):
        mix_bits = [f"{k}={v}" for k, v in wb_counts.items() if v]
        worker_mix = t("stats.worker_mix", lang, mix=", ".join(mix_bits)) if mix_bits else ""
        lines.append(
            t(
                "stats.quota_primary",
                lang,
                brain_billing=brain_bill,
                calls=summary.get("flagship_calls_offloaded", summary["runs_ok"]),
                tokens=_fmt_tokens(summary["total_shielded_tokens"]),
                worker_mix=worker_mix,
            )
        )
        if summary["total_worker_cost_usd"] > 0 or summary["total_est_saved_usd"] > 0:
            lines.append(
                t(
                    "stats.cost_ref",
                    lang,
                    refs=refs,
                    worker=summary["total_worker_cost_usd"],
                    saved=summary["total_est_saved_usd"],
                )
            )
    else:
        lines.append(
            t(
                "stats.cost",
                lang,
                refs=refs,
                worker=summary["total_worker_cost_usd"],
                brain=summary["total_est_brain_cost_usd"],
                saved=summary["total_est_saved_usd"],
            )
        )
    if summary.get("low_roi_runs", 0) > 0:
        lines.append(t("stats.low_roi_line", lang, count=summary["low_roi_runs"]))
    if summary.get("total_wasted_usd", 0.0) > 0:
        lines.append(t("stats.wasted_line", lang, wasted=summary["total_wasted_usd"]))
    if summary.get("native_runs", 0) > 0:
        lines.append(t("stats.native_line", lang, count=summary["native_runs"]))
    if summary.get("unmetered_runs", 0) > 0:
        lines.append(t("stats.unmetered_line", lang, count=summary["unmetered_runs"]))
    hdr = summary.get("hook_observed_direct_ratio")
    if isinstance(hdr, dict):
        if hdr.get("status") == "ok" and hdr.get("ratio_pct") is not None:
            direct_n = int(hdr.get("direct_tool_calls") or 0)
            offload_n = int(hdr.get("offload_runs") or 0)
            lines.append(
                t(
                    "stats.direct_ratio_line",
                    lang,
                    pct=float(hdr["ratio_pct"]),
                    direct=direct_n,
                    denom=direct_n + offload_n,
                )
            )
        elif hdr.get("status") == "n/a":
            lines.append(
                t(
                    "stats.direct_ratio_na",
                    lang,
                    profile=str(hdr.get("hook_profile") or "subagent-only"),
                )
            )

    if summary["guardrail_catches"]:
        catches = ", ".join(f"{k}={v}" for k, v in summary["guardrail_catches"].items())
        lines.append(
            t(
                "stats.guardrails",
                lang,
                count=sum(summary["guardrail_catches"].values()),
                catches=catches,
            )
        )
    else:
        lines.append(t("stats.guardrails_none", lang))

    if summary["by_scene"]:
        lines.append(t("stats.by_scene", lang))
        for sc, d in summary["by_scene"].items():
            lines.append(
                t(
                    "stats.bucket_line",
                    lang,
                    name=sc,
                    runs=d["runs"],
                    ok=d["ok"],
                    shielded=_fmt_tokens(d["shielded_tokens"]),
                    worker=d["worker_cost_usd"],
                    saved=d["est_saved_usd"],
                )
            )

    if summary["by_backend"]:
        lines.append(t("stats.by_backend", lang))
        for bk, d in summary["by_backend"].items():
            lines.append(
                t(
                    "stats.bucket_line",
                    lang,
                    name=bk,
                    runs=d["runs"],
                    ok=d["ok"],
                    shielded=_fmt_tokens(d["shielded_tokens"]),
                    worker=d["worker_cost_usd"],
                    saved=d["est_saved_usd"],
                )
            )

    if breakdown or summary.get("attribution"):
        attr = summary.get("attribution") or {}
        funnel = attr.get("scene_funnel") or []
        chains = attr.get("task_chains") or []
        lines.append(t("stats.funnel_header", lang))
        if funnel:
            for item in funnel:
                extra_bits: list[str] = []
                if item.get("stall_runs"):
                    extra_bits.append(f"stall={item['stall_runs']}")
                if item.get("low_roi_runs"):
                    extra_bits.append(f"low_roi={item['low_roi_runs']}")
                extra = (", " + ", ".join(extra_bits)) if extra_bits else ""
                if brain_bill in ("subscription", "free"):
                    cost_part = (
                        f" | ref=${item['worker_cost_usd']:.4f}"
                        if item.get("worker_cost_usd", 0.0) > 0
                        else ""
                    )
                else:
                    waste_note = f" wasted=${item['wasted_usd']:.4f}" if item.get("wasted_usd", 0.0) > 0 else ""
                    cost_part = f" | worker=${item['worker_cost_usd']:.4f}{waste_note}"
                lines.append(
                    t(
                        "stats.funnel_line",
                        lang,
                        scene=item["scene"],
                        runs=item["runs"],
                        ok=item["ok"],
                        failed=item["failed"],
                        extra=extra,
                        dur_s=item["duration_ms"] / 1000.0,
                        dur_pct=item["duration_share_pct"],
                        med_s=item["median_duration_ms"] / 1000.0,
                        tokens=_fmt_tokens(item["total_tokens"]),
                        tok_pct=item["token_share_pct"],
                        shielded=_fmt_tokens(item["shielded_tokens"]),
                        sh_pct=item["shielded_share_pct"],
                        cost_part=cost_part,
                    )
                )
        else:
            lines.append(t("stats.funnel_empty", lang))

        lines.append(t("stats.chains_header", lang))
        if chains:
            for ch in chains:
                c_bits: list[str] = []
                if ch.get("failed_steps"):
                    c_bits.append(f"fail={ch['failed_steps']}")
                if ch.get("stall_steps"):
                    c_bits.append(f"stall={ch['stall_steps']}")
                if ch.get("low_roi_steps"):
                    c_bits.append(f"low_roi={ch['low_roi_steps']}")
                c_extra = (" | " + ", ".join(c_bits)) if c_bits else ""
                lines.append(
                    t(
                        "stats.chain_line",
                        lang,
                        chain_id=ch["chain_id"],
                        repo=ch["cwd_name"] or "-",
                        stages=" -> ".join(ch["stages"]),
                        steps=ch["steps_count"],
                        dur_s=ch["total_duration_ms"] / 1000.0,
                        tokens=_fmt_tokens(ch["total_tokens"]),
                        shielded=_fmt_tokens(ch["total_shielded_tokens"]),
                        extra=c_extra,
                    )
                )
        else:
            lines.append(t("stats.chains_empty", lang))

    if summary["skipped_lines"]:
        lines.append(t("stats.skipped_footer", lang, count=summary["skipped_lines"]))

    return "\n".join(lines)
