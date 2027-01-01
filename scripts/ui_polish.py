#!/usr/bin/env python3
"""Ecosystem polish helpers for v3.2.0 Web UI (#318).

Provides:
- Council Visual Diff aggregation (`collect_council_runs`)
- 4-Host Live Status & Interactive `init-host` command builder (`collect_host_status`, `build_init_host_command`)
- Storage Hygiene inspection & safe cleanup (`collect_storage_stats`, `cleanup_storage`)
- Sanitized Config Export (`export_sanitized_config`)
- Fail-closed Backup Restore (`restore_config_backup`)

Architecture boundary: strict leaf module (`LEAF_MODULES` compliant: imports ONLY
stdlib + `audit`, `backends`, `budget`, `guard_policy`, `host_compiler`, `job_store`,
`platform_io`, `routing_attribution`, `routing_optimizer`, `ui_auth`, `ui_control`;
never imports `runner`, `jobs`, `council`, `mcp_server`, `ui`, or `offload`, and
NEVER imported by `pre_tool_guard.py`).
"""

from __future__ import annotations

import datetime
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import shlex
import stat
import time
import urllib.parse
from typing import Any

import audit
import backends
import guard_policy
import host_compiler
import job_store
import platform_io
import routing_optimizer
import ui_auth
import ui_control

SUPPORTED_HOST_ORDER: tuple[str, ...] = ("antigravity", "claude-code", "codex", "cursor")
HOST_LABELS: dict[str, str] = {
    "antigravity": "Antigravity",
    "claude-code": "Claude Code",
    "codex": "Codex",
    "cursor": "Cursor",
}
VALID_HOOK_PROFILES: frozenset[str] = frozenset({"full", "subagent-only"})
_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,120}$")
_SAFE_REL_PATH_RE = re.compile(r"^[A-Za-z0-9._/@~ -]{1,240}$")
_ACTIVE_JOB_STATUSES: frozenset[str] = frozenset({"starting", "working", "queued", "running", "needs_input"})
_PROTECTED_FILENAMES: frozenset[str] = frozenset({
    "audit.jsonl",
    "audit.jsonl.1",
    "config.json",
    "ui_token",
    "ui_web_key",
    "budget.json",
    "peers.json",
    "guard_policy.json",
    "native_agents.json",
    "prompt_cache.json",
    "breaker.json",
    "rounds.json",
})

# Strict schema allowlist for GET /api/config/export (NEVER exports backends.custom.cmd, peers.clients, or raw secrets)
_EXPORT_TOP_ALLOWLIST: frozenset[str] = frozenset({
    "version",
    "default_backend",
    "role_pool",
    "route_groups",
    "routing_pins",
    "routing_prefs",
    "routing_slos",
    "optimization",
    "budget",
    "stall_guard",
    "cooldown",
    "guardrails",
    "cache",
    "receipt",
    "ui",
    "update",
    "forbidden_models",
    "model_overrides",
    "billing",
})

_EXPORT_BACKEND_KEY_ALLOWLIST: frozenset[str] = frozenset({
    "model",
    "worker_model",
    "fast_model",
    "provider",
    "base_url",
    "api_key_env",
    "timeout_sec",
    "thinking",
    "billing",
    "enabled",
    "capability_band",
    "models",
    "default_model",
})

_EXPORT_PEER_REMOTE_ALLOWLIST: frozenset[str] = frozenset({
    "url",
    "peer_id",
    "token_env",
    "tls_cert_sha256",
    "allow_insecure_http",
    "default_model",
    "capability_band",
    "billing",
    "allowed_scenes",
    "allow_l2_patch",
})

_SECRET_FIELD_KEY_RE = re.compile(
    r"(?i)(?:^|_)(?:api_key|secret|password|passwd|token|cookie|authorization|private_key)(?:$|_)"
)
_ENV_REF_KEY_RE = re.compile(r"(?i)(?:_env|^env_var)$")
_RAW_SECRET_VALUE_RE = re.compile(
    r"(?i)(?:\bsk-[A-Za-z0-9_\-]{12,}|\bghp_[A-Za-z0-9]{16,}|\bgho_[A-Za-z0-9]{16,}|"
    r"\bgithub_pat_[A-Za-z0-9_]{16,}|\bAIza[0-9A-Za-z\-_]{20,}|\bxox[baprs]-[A-Za-z0-9\-]{12,}|"
    r"authorization\s*:\s*bearer\s+[A-Za-z0-9._~+/=-]{8,})"
)


def _utc_iso(ts: float | None = None) -> str:
    val = time.time() if ts is None else float(ts)
    return datetime.datetime.fromtimestamp(val, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _short_hash(text: str, prefix: str = "gw") -> str:
    return f"{prefix}#{hashlib.sha256(text.encode('utf-8', errors='replace')).hexdigest()[:8]}"


def _is_symlink_path(path: pathlib.Path) -> bool:
    try:
        st = os.lstat(path)
        return stat.S_ISLNK(st.st_mode)
    except OSError:
        return False


def _is_public_hostname(host: str) -> bool:
    h = str(host or "").strip().lower().strip("[]")
    if not h or h in ("localhost", "localhost.localdomain") or h.endswith(".local") or h.endswith(".internal") or h.endswith(".lan"):
        return False
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_global and not ip.is_private and not ip.is_loopback and not ip.is_link_local
    except ValueError:
        return "." in h


def _redact_url_for_remote(raw_url: str) -> str:
    s = str(raw_url or "").strip()
    if not s:
        return ""
    try:
        parsed = urllib.parse.urlsplit(s)
    except ValueError:
        return _short_hash(s, "gw")
    host = parsed.hostname or ""
    if not host:
        return _short_hash(s, "gw")
    if not _is_public_hostname(host):
        scheme = parsed.scheme or "https"
        return f"{scheme}://{_short_hash(host, 'gw')}"
    # Strip any credentials/query/fragment even on public URLs
    port_part = f":{parsed.port}" if parsed.port else ""
    path_part = parsed.path or ""
    return f"{parsed.scheme}://{host}{port_part}{path_part}"


def _redact_secrets_only(text: str) -> str:
    out = str(text or "")
    for pat, repl in ui_auth._SECRET_REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _scrub_secret_fields(obj: Any) -> Any:
    """Recursively strip any raw secret keys/values while preserving *_env references."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _SECRET_FIELD_KEY_RE.search(ks) and not _ENV_REF_KEY_RE.search(ks):
                continue
            out[ks] = _scrub_secret_fields(v)
        return out
    if isinstance(obj, list):
        return [_scrub_secret_fields(item) for item in obj]
    if isinstance(obj, str):
        return _redact_secrets_only(obj)
    return obj


def _contains_raw_secret(obj: Any) -> str | None:
    """Return offending key/reason if obj contains inline raw secrets (env-var refs allowed)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            if _SECRET_FIELD_KEY_RE.search(ks) and not _ENV_REF_KEY_RE.search(ks):
                if isinstance(v, str) and v.strip():
                    return f"raw secret field '{ks}'"
            nested = _contains_raw_secret(v)
            if nested:
                return nested
    elif isinstance(obj, list):
        for item in obj:
            nested = _contains_raw_secret(item)
            if nested:
                return nested
    elif isinstance(obj, str):
        if _RAW_SECRET_VALUE_RE.search(obj):
            return "inline credential pattern"
    return None


# ---------------------------------------------------------------------------
# 1. Multi-Role Council Visual Diff
# ---------------------------------------------------------------------------

def collect_council_runs(
    raw_events: list[dict[str, Any]],
    *,
    limit: int = 20,
    access_context: str = "local",
) -> list[dict[str, Any]]:
    """Aggregate recent `event='council'` records for side-by-side Visual Diff."""
    remote = str(access_context or "local").lower() == "remote"
    cap = max(1, min(100, int(limit)))
    rows: list[dict[str, Any]] = []
    for ev in reversed(raw_events or []):
        if not isinstance(ev, dict) or ev.get("event") != "council":
            continue
        raw_members = ev.get("members") if isinstance(ev.get("members"), list) else []
        members: list[dict[str, Any]] = []
        tot_high = 0
        tot_med = 0
        tot_low = 0
        verdict_counts: dict[str, int] = {}
        distinct_verdicts: set[str] = set()
        for m in raw_members:
            if not isinstance(m, dict):
                continue
            verdict = str(m.get("verdict") or "UNKNOWN").upper()
            high = max(0, int(m.get("high") or 0))
            med = max(0, int(m.get("medium") or 0))
            low = max(0, int(m.get("low") or 0))
            tot_high += high
            tot_med += med
            tot_low += low
            verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
            if verdict and verdict != "UNKNOWN":
                distinct_verdicts.add(verdict)
            excerpt = _redact_secrets_only(str(m.get("excerpt") or ""))[:480]
            if remote:
                excerpt = ui_auth.redact_remote_text(excerpt)
            members.append({
                "role_id": str(m.get("role_id") or ""),
                "scene": str(m.get("scene") or ev.get("scene") or "review-diff"),
                "backend": str(m.get("backend") or ""),
                "model": str(m.get("model") or ""),
                "family": str(m.get("family") or ""),
                "ok": bool(m.get("ok")),
                "error": _redact_secrets_only(str(m.get("error") or ""))[:160],
                "verdict": verdict,
                "high": high,
                "medium": med,
                "low": low,
                "duration_ms": max(0, int(m.get("duration_ms") or 0)),
                "cost_usd": round(max(0.0, float(m.get("cost_usd") or 0.0)), 6),
                "shielded_tokens": max(0, int(m.get("shielded_tokens") or 0)),
                "trace_name": "" if remote else str(m.get("trace_name") or ""),
                "excerpt": excerpt,
            })
        repo_raw = str(ev.get("repo") or "")
        repo_val = _short_hash(repo_raw, "repo") if (remote and repo_raw) else repo_raw
        agreement = str(ev.get("agreement") or "unknown")
        disagreement = agreement in ("divergent", "partial") or len(distinct_verdicts) > 1
        rows.append({
            "council_id": str(ev.get("council_id") or ""),
            "ts": float(ev.get("ts") or 0.0),
            "ts_iso": str(ev.get("ts_iso") or ""),
            "scene": str(ev.get("scene") or "review-diff"),
            "repo": repo_val,
            "round": int(ev.get("round") or 0),
            "max_rounds": int(ev.get("max_rounds") or 2),
            "agreement": agreement,
            "ok": bool(ev.get("ok")),
            "disagreement": disagreement,
            "needs_brain_decision": bool(ev.get("needs_brain_decision")),
            "diversity_verified": bool(ev.get("diversity_verified", True)),
            "diversity_warning": str(ev.get("diversity_warning") or ""),
            "total_cost_usd": round(max(0.0, float(ev.get("total_cost_usd") or 0.0)), 6),
            "total_shielded_tokens": max(0, int(ev.get("total_shielded_tokens") or 0)),
            "totals": {
                "high": tot_high,
                "medium": tot_med,
                "low": tot_low,
                "verdicts": verdict_counts,
            },
            "members": members,
        })
        if len(rows) >= cap:
            break
    return rows


# ---------------------------------------------------------------------------
# 2. 4-Host Live Status & Interactive `init-host` Command Builder
# ---------------------------------------------------------------------------

def build_init_host_command(
    host: str,
    *,
    hook_profile: str = "full",
    include_plan: bool = False,
    include_exec: bool = False,
    model: str | None = None,
    project_rules: str | None = None,
) -> str:
    """Build a strictly validated, shell-quoted `offload.py init-host` CLI command."""
    h = str(host or "").strip().lower()
    if h not in SUPPORTED_HOST_ORDER:
        raise ValueError(f"unsupported host: {host!r}")
    hp = str(hook_profile or "full").strip().lower()
    if hp not in VALID_HOOK_PROFILES:
        raise ValueError(f"unsupported hook_profile: {hook_profile!r}")
    parts = ["python3", "scripts/offload.py", "init-host", h]
    if hp != "full":
        parts.extend(["--hook-profile", hp])
    if include_plan:
        parts.append("--include-plan")
    if include_exec:
        parts.append("--include-exec")
    if model is not None and str(model).strip():
        m = str(model).strip()
        if not _SAFE_MODEL_RE.match(m):
            raise ValueError(f"invalid model identifier: {model!r}")
        parts.extend(["--model", m])
    if h == "cursor" and project_rules is not None and str(project_rules).strip():
        pr = str(project_rules).strip()
        if not _SAFE_REL_PATH_RE.match(pr) or ".." in pathlib.PurePosixPath(pr).parts:
            raise ValueError(f"invalid project_rules path: {project_rules!r}")
        parts.extend(["--project-rules", pr])
    return " ".join(shlex.quote(p) for p in parts)


def _host_hook_present(host: str, home: pathlib.Path) -> bool:
    candidates: dict[str, tuple[pathlib.Path, ...]] = {
        "antigravity": (home / ".gemini" / "antigravity" / "hooks.json", home / ".gemini" / "settings.json"),
        "claude-code": (home / ".claude" / "settings.json",),
        "codex": (home / ".codex" / "hooks.json", home / ".codex" / "config.toml"),
        "cursor": (home / ".cursor" / "hooks.json",),
    }
    for p in candidates.get(host, ()):
        try:
            if not _is_symlink_path(p) and p.is_file():
                text = p.read_text(encoding="utf-8", errors="replace")[:65536]
                if "pre_tool_guard" in text or "agent-offload" in text:
                    return True
        except OSError:
            continue
    return False


def collect_host_status(
    *,
    cwd: str | None = None,
    config_dir: pathlib.Path | None = None,
    home_dir: str | pathlib.Path | None = None,
    access_context: str = "local",
) -> dict[str, Any]:
    """Inspect 4-host native agent & hook installation status read-only."""
    remote = str(access_context or "local").lower() == "remote"
    manifest_path = (
        (pathlib.Path(config_dir) / "native_agents.json")
        if config_dir is not None
        else host_compiler.resolve_manifest_path()
    )
    home = pathlib.Path(home_dir).expanduser() if home_dir is not None else pathlib.Path.home()
    manifest = host_compiler.load_native_manifest(manifest_path)
    drift = host_compiler.check_native_agents_drift(
        cwd=cwd,
        manifest_path=manifest_path,
        home_dir=home,
    )
    hosts_map = manifest.get("hosts") if isinstance(manifest.get("hosts"), dict) else {}
    agents_map = manifest.get("agents") if isinstance(manifest.get("agents"), dict) else {}
    all_issues = [str(x) for x in (drift.get("issues") or [])]
    all_notes = [str(x) for x in (drift.get("notes") or [])]

    rows: list[dict[str, Any]] = []
    for host in SUPPORTED_HOST_ORDER:
        meta = hosts_map.get(host) if isinstance(hosts_map.get(host), dict) else {}
        host_agents: list[dict[str, Any]] = []
        for _k, rec in sorted(agents_map.items()):
            if not isinstance(rec, dict):
                continue
            if str(rec.get("host") or "").strip().lower() != host:
                continue
            host_agents.append({
                "name": str(rec.get("name") or ""),
                "scene": str(rec.get("scene") or ""),
                "model": str(rec.get("model") or ""),
                "ao_version": str(rec.get("ao_version") or ""),
            })
        installed = bool(meta) or len(host_agents) > 0
        hook_detected = _host_hook_present(host, home)
        # Match drift issues belonging to this host or its agent keys
        host_issues = [
            msg
            for msg in all_issues
            if (host in msg.lower()) or any(a["name"] and a["name"].lower() in msg.lower() for a in host_agents)
        ]
        host_notes = [msg for msg in all_notes if host in msg.lower()]
        if remote:
            host_issues = [ui_auth.redact_remote_text(m) for m in host_issues]
            host_notes = [ui_auth.redact_remote_text(m) for m in host_notes]
        if not installed:
            status = "not_installed"
        elif host_issues:
            status = "drift"
        else:
            status = "ok"
        hook_profile = str(meta.get("hook_profile") or ("full" if hook_detected else "none"))
        rows.append({
            "host": host,
            "label": HOST_LABELS.get(host, host),
            "installed": installed,
            "hook_detected": hook_detected,
            "hook_profile": hook_profile,
            "status": status,
            "agent_count": len(host_agents),
            "agents": host_agents,
            "default_model": host_compiler.DEFAULT_CHEAP_MODEL_BY_HOST.get(host, ""),
            "issues": host_issues,
            "notes": host_notes,
            "recommended_cmd": build_init_host_command(host),
        })

    return {
        "hosts": rows,
        "configured_count": sum(1 for r in rows if r["installed"]),
        "drift_count": sum(1 for r in rows if r["status"] == "drift"),
        "supported_hosts": list(SUPPORTED_HOST_ORDER),
        "hook_profiles": sorted(VALID_HOOK_PROFILES),
        "default_models": dict(host_compiler.DEFAULT_CHEAP_MODEL_BY_HOST),
    }


# ---------------------------------------------------------------------------
# 3. Storage Hygiene Stats & Safe Cleanup (Tier L1 local_only)
# ---------------------------------------------------------------------------

def _backup_filename_re(cfg_p: pathlib.Path) -> re.Pattern[str]:
    return re.compile(r"^" + re.escape(cfg_p.name) + r"\.bak\.\d{8}T\d{6,12}Z$")


def _resolve_jobs_dir(state_dir: pathlib.Path | None) -> pathlib.Path:
    if state_dir is not None:
        return pathlib.Path(state_dir) / "jobs"
    return job_store.jobs_dir()


def _collect_prompt_cache_leases(state_dir: pathlib.Path) -> tuple[set[str], int, int]:
    """Read prompt_cache.json safely (skipping symlinks) to gather protected lease tokens."""
    protected: set[str] = set()
    p = state_dir / "prompt_cache.json"
    if _is_symlink_path(p) or not p.is_file():
        return protected, 0, 0
    try:
        st = os.lstat(p)
        size = int(st.st_size)
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return protected, 0, 0
    if not isinstance(raw, dict):
        return protected, 0, size
    entries = raw.get("entries") if isinstance(raw.get("entries"), dict) else raw
    lease_count = 0
    for k, rec in entries.items():
        if not isinstance(rec, dict):
            continue
        lease_count += 1
        if isinstance(k, str) and k.strip():
            protected.add(k.strip())
        for field_name in ("session_id", "job_id", "trace_path", "lease_id", "holder"):
            val = rec.get(field_name)
            if isinstance(val, str) and val.strip():
                protected.add(val.strip())
                protected.add(os.path.basename(val.strip()))
    return protected, lease_count, size


def _inspect_active_jobs(jdir: pathlib.Path) -> tuple[set[str], set[str], int, int, int]:
    """Inspect jobs dir (skipping symlinks).

    Returns `(protected_job_ids, protected_trace_names, total_jobs, active_jobs, total_bytes)`.
    """
    protected_ids: set[str] = set()
    protected_traces: set[str] = set()
    total_jobs = 0
    active_jobs = 0
    total_bytes = 0
    if _is_symlink_path(jdir) or not jdir.is_dir():
        return protected_ids, protected_traces, 0, 0, 0
    try:
        entries = list(jdir.iterdir())
    except OSError:
        return protected_ids, protected_traces, 0, 0, 0
    for entry in entries:
        if _is_symlink_path(entry):
            continue
        try:
            st = os.lstat(entry)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        total_bytes += int(st.st_size)
        if not entry.name.endswith(".json"):
            continue
        total_jobs += 1
        jid = entry.stem
        try:
            rec = json.loads(entry.read_text(encoding="utf-8"))
        except Exception:
            rec = {}
        if not isinstance(rec, dict):
            rec = {}
        status = str(rec.get("status") or "").strip().lower()
        pid = rec.get("pid")
        pid_running = isinstance(pid, int) and job_store.pid_alive(pid)
        if status in _ACTIVE_JOB_STATUSES or pid_running:
            active_jobs += 1
            protected_ids.add(jid)
            if isinstance(rec.get("job_id"), str) and rec["job_id"].strip():
                protected_ids.add(rec["job_id"].strip())
            tp = rec.get("trace_path")
            if isinstance(tp, str) and tp.strip():
                protected_traces.add(os.path.basename(tp.strip()))
            res_obj = rec.get("result")
            if isinstance(res_obj, dict) and isinstance(res_obj.get("trace_path"), str) and res_obj["trace_path"].strip():
                protected_traces.add(os.path.basename(res_obj["trace_path"].strip()))
    return protected_ids, protected_traces, total_jobs, active_jobs, total_bytes


def list_config_backups(config_path: str | pathlib.Path | None = None) -> list[dict[str, Any]]:
    """List verified, non-symlink config backups anchored to `cfg_p.name`."""
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    parent = cfg_p.parent
    if _is_symlink_path(parent) or not parent.is_dir():
        return []
    pat = _backup_filename_re(cfg_p)
    rows: list[dict[str, Any]] = []
    try:
        entries = list(parent.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not pat.match(entry.name):
            continue
        if _is_symlink_path(entry):
            continue
        try:
            st = os.lstat(entry)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        rows.append({
            "name": entry.name,
            "size_bytes": int(st.st_size),
            "mtime": float(st.st_mtime),
            "mtime_iso": _utc_iso(st.st_mtime),
        })
    rows.sort(key=lambda r: (r["mtime"], r["name"]), reverse=True)
    return rows[:25]


def collect_storage_stats(
    *,
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    access_context: str = "local",
) -> dict[str, Any]:
    """Summarize local traces, sessions, audit log, prompt cache, and config backups."""
    sdir = pathlib.Path(state_dir) if state_dir is not None else job_store.STATE_DIR
    ldir = pathlib.Path(log_dir) if log_dir is not None else job_store.LOG_DIR
    jdir = _resolve_jobs_dir(state_dir)
    audit_path = audit.resolve_audit_path(sdir)
    remote = str(access_context or "local").lower() == "remote"

    trace_count = 0
    trace_bytes = 0
    if not _is_symlink_path(ldir) and ldir.is_dir():
        try:
            for entry in ldir.iterdir():
                if _is_symlink_path(entry):
                    continue
                try:
                    st = os.lstat(entry)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    trace_count += 1
                    trace_bytes += int(st.st_size)
        except OSError:
            pass

    _pids, _ptraces, total_jobs, active_jobs, jobs_bytes = _inspect_active_jobs(jdir)
    _leases, lease_count, cache_bytes = _collect_prompt_cache_leases(sdir)

    audit_bytes = 0
    for ap in (audit_path, audit_path.with_name(f"{audit_path.name}.1")):
        if not _is_symlink_path(ap) and ap.is_file():
            try:
                audit_bytes += int(os.lstat(ap).st_size)
            except OSError:
                pass

    backups = list_config_backups(config_path)
    return {
        "traces": {"count": trace_count, "bytes": trace_bytes},
        "sessions": {
            "count": total_jobs,
            "active_or_resumable": active_jobs,
            "stale": max(0, total_jobs - active_jobs),
            "bytes": jobs_bytes,
        },
        "audit_bytes": audit_bytes,
        "prompt_cache": {"leases": lease_count, "bytes": cache_bytes},
        "total_cleanable_bytes": trace_bytes + jobs_bytes,
        "backups": backups,
        "config_name": (pathlib.Path(config_path).name if config_path is not None else backends.user_config_path().name),
        "remote_locked": remote,
    }


def cleanup_storage(
    *,
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    older_than_days: int = 7,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Safely prune stale trace logs & inactive job sessions while protecting active state."""
    if isinstance(older_than_days, bool) or not isinstance(older_than_days, int):
        raise ValueError("older_than_days must be an integer")
    if not (0 <= older_than_days <= 365):
        raise ValueError("older_than_days must be between 0 and 365")

    sdir = pathlib.Path(state_dir) if state_dir is not None else job_store.STATE_DIR
    ldir = pathlib.Path(log_dir) if log_dir is not None else job_store.LOG_DIR
    jdir = _resolve_jobs_dir(state_dir)

    for d_label, d_path in (("state_dir", sdir), ("log_dir", ldir), ("jobs_dir", jdir)):
        if _is_symlink_path(d_path):
            raise ValueError(f"refusing symlinked storage directory: {d_label}")

    cutoff = time.time() - (older_than_days * 86400.0)
    lease_tokens, _lease_count, _cache_bytes = _collect_prompt_cache_leases(sdir)
    protected_ids, protected_traces, _total_jobs, active_jobs, _jobs_bytes = _inspect_active_jobs(jdir)

    deleted_traces = 0
    deleted_sessions = 0
    freed_bytes = 0
    skipped_symlinks = 0
    protected_skipped = 0

    # 1) Prune stale inactive sessions in jobs_dir
    if jdir.is_dir():
        for entry in list(jdir.iterdir()):
            if _is_symlink_path(entry):
                skipped_symlinks += 1
                continue
            if entry.name in _PROTECTED_FILENAMES:
                protected_skipped += 1
                continue
            try:
                st = os.lstat(entry)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            base_id = entry.name
            for suf in (".json.lock", ".json", ".lock", ".cancel"):
                if base_id.endswith(suf):
                    base_id = base_id[:-len(suf)]
                    break
            if base_id in protected_ids or base_id in lease_tokens or entry.name in lease_tokens:
                protected_skipped += 1
                continue
            if st.st_mtime > cutoff:
                continue
            size = int(st.st_size)
            if not dry_run:
                try:
                    entry.unlink()
                except OSError:
                    continue
            if entry.name.endswith(".json"):
                deleted_sessions += 1
            freed_bytes += size

    # 2) Prune stale trace logs in log_dir
    if ldir.is_dir():
        for entry in list(ldir.iterdir()):
            if _is_symlink_path(entry):
                skipped_symlinks += 1
                continue
            if entry.name in _PROTECTED_FILENAMES or entry.name in protected_traces or entry.name in lease_tokens:
                protected_skipped += 1
                continue
            if any(pid and pid in entry.name for pid in protected_ids):
                protected_skipped += 1
                continue
            try:
                st = os.lstat(entry)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_mtime > cutoff:
                continue
            size = int(st.st_size)
            if not dry_run:
                try:
                    entry.unlink()
                except OSError:
                    continue
            deleted_traces += 1
            freed_bytes += size

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "older_than_days": older_than_days,
        "deleted_traces": deleted_traces,
        "deleted_sessions": deleted_sessions,
        "freed_bytes": freed_bytes,
        "protected_active_jobs": active_jobs,
        "protected_skipped": protected_skipped,
        "skipped_symlinks": skipped_symlinks,
    }


# ---------------------------------------------------------------------------
# 4. Sanitized Config Export (Tier R0 read_safe)
# ---------------------------------------------------------------------------

def _sanitize_url_fields_remote(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if ks in ("base_url", "url", "endpoint") and isinstance(v, str) and v.strip():
                out[ks] = _redact_url_for_remote(v)
            else:
                out[ks] = _sanitize_url_fields_remote(v)
        return out
    if isinstance(obj, list):
        return [_sanitize_url_fields_remote(i) for i in obj]
    return obj


def export_sanitized_config(
    *,
    config_path: str | pathlib.Path | None = None,
    policy_path: str | pathlib.Path | None = None,
    access_context: str = "local",
) -> dict[str, Any]:
    """Build a strict-allowlist sanitized export of config.json + guard_policy."""
    remote = str(access_context or "local").lower() == "remote"
    raw_cfg = ui_control._load_config_at(config_path)

    exported_cfg: dict[str, Any] = {}
    for top_key in sorted(_EXPORT_TOP_ALLOWLIST):
        if top_key in raw_cfg:
            exported_cfg[top_key] = _scrub_secret_fields(raw_cfg[top_key])

    # Strictly allowlist backends (OMIT backends.custom completely and omit cmd/args/env everywhere)
    raw_backends = raw_cfg.get("backends") if isinstance(raw_cfg.get("backends"), dict) else {}
    safe_backends: dict[str, Any] = {}
    for bname, bcfg in sorted(raw_backends.items()):
        bn = str(bname).strip().lower()
        if not bn or bn == "custom" or not isinstance(bcfg, dict):
            continue
        cleaned_b: dict[str, Any] = {}
        for bk, bv in bcfg.items():
            if str(bk) in _EXPORT_BACKEND_KEY_ALLOWLIST:
                cleaned_b[str(bk)] = _scrub_secret_fields(bv)
        if cleaned_b:
            safe_backends[bn] = cleaned_b
    if safe_backends:
        exported_cfg["backends"] = safe_backends

    # Strictly allowlist peers.remotes (NEVER export peers.clients)
    raw_peers = raw_cfg.get("peers") if isinstance(raw_cfg.get("peers"), dict) else {}
    raw_remotes = raw_peers.get("remotes") if isinstance(raw_peers.get("remotes"), dict) else {}
    safe_remotes: dict[str, Any] = {}
    for pid, pcfg in sorted(raw_remotes.items()):
        if not isinstance(pcfg, dict):
            continue
        cleaned_p: dict[str, Any] = {}
        for pk, pv in pcfg.items():
            if str(pk) in _EXPORT_PEER_REMOTE_ALLOWLIST:
                cleaned_p[str(pk)] = _scrub_secret_fields(pv)
        if cleaned_p:
            safe_remotes[str(pid)] = cleaned_p
    if safe_remotes:
        exported_cfg["peers"] = {"remotes": safe_remotes}

    # Sanitized guard_policy summary
    raw_gp = guard_policy.load_guard_policy(policy_path=policy_path) if hasattr(guard_policy, "load_guard_policy") else {}
    gp_export: dict[str, Any] = {}
    if isinstance(raw_gp, dict):
        if "default" in raw_gp:
            gp_export["default"] = _scrub_secret_fields(raw_gp["default"])
        ws_map = raw_gp.get("workspaces") if isinstance(raw_gp.get("workspaces"), dict) else {}
        if ws_map:
            cleaned_ws: dict[str, Any] = {}
            for ws_key, ws_val in sorted(ws_map.items()):
                out_k = _short_hash(str(ws_key), "ws") if remote else str(ws_key)
                cleaned_ws[out_k] = _scrub_secret_fields(ws_val)
            gp_export["workspaces"] = cleaned_ws

    if remote:
        exported_cfg = _sanitize_url_fields_remote(exported_cfg)
        exported_cfg = ui_auth.redact_remote_payload(exported_cfg)
        gp_export = ui_auth.redact_remote_payload(gp_export)

    return {
        "ok": True,
        "schema_version": 1,
        "exported_at_iso": _utc_iso(),
        "access_context": "remote" if remote else "local",
        "redacted_for_remote": remote,
        "omitted_sections": ["backends.custom", "peers.clients", "raw_secrets"],
        "config": exported_cfg,
        "guard_policy": gp_export,
    }


# ---------------------------------------------------------------------------
# 5. Safe Backup Restore (Tier L1 local_only)
# ---------------------------------------------------------------------------

def restore_config_backup(
    backup_name: str,
    *,
    config_path: str | pathlib.Path | None = None,
    state_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Fail-closed restore of a verified config backup under `config.json.lock`."""
    name = str(backup_name or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError("invalid_backup_name")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    pat = _backup_filename_re(cfg_p)
    if not pat.match(name):
        raise ValueError(f"invalid_backup_name: must match {cfg_p.name}.bak.<UTC_TS>Z")

    parent = cfg_p.parent
    if _is_symlink_path(parent):
        raise ValueError("symlink_rejected: config directory is a symlink")
    if _is_symlink_path(cfg_p):
        raise ValueError("symlink_rejected: config file is a symlink")

    bak_p = parent / name
    if _is_symlink_path(bak_p):
        raise ValueError("symlink_rejected: backup file is a symlink")
    if not bak_p.is_file():
        raise ValueError(f"backup_not_found: {name}")
    try:
        if bak_p.resolve().parent != parent.resolve():
            raise ValueError("invalid_backup_name: escapes config directory")
    except OSError as exc:
        raise ValueError(f"backup_unreadable: {exc}") from exc

    parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        # Re-check symlinks inside lock
        if _is_symlink_path(cfg_p) or _is_symlink_path(bak_p):
            raise ValueError("symlink_rejected")
        cur_bytes = cfg_p.read_bytes() if cfg_p.is_file() else b"{}"
        try:
            cur_cfg = json.loads(cur_bytes.decode("utf-8"))
        except Exception:
            cur_cfg = {}
        if not isinstance(cur_cfg, dict):
            cur_cfg = {}

        try:
            bak_bytes = bak_p.read_bytes()
            bak_cfg = json.loads(bak_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"backup_invalid_json: {exc}") from exc
        if not isinstance(bak_cfg, dict):
            raise ValueError("backup_invalid_json: root must be a JSON object")

        secret_reason = _contains_raw_secret(bak_cfg)
        if secret_reason:
            raise ValueError(f"backup_contains_raw_secrets: {secret_reason}")

        cur_custom = (cur_cfg.get("backends") or {}).get("custom") if isinstance(cur_cfg.get("backends"), dict) else None
        bak_custom = (bak_cfg.get("backends") or {}).get("custom") if isinstance(bak_cfg.get("backends"), dict) else None
        if cur_custom != bak_custom:
            raise PermissionError(
                "custom_backend_diff_cli_only: restoring a backup that modifies backends.custom is restricted to CLI."
            )

        # Create pre-restore safety backup (matching the anchored backup regex)
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        stamp = now_dt.strftime("%Y%m%dT%H%M%S%f")[:-2] + "Z"  # 10 digits after T -> matches \d{6,12}Z
        pre_bak_p = parent / f"{cfg_p.name}.bak.{stamp}"
        if pre_bak_p.exists():
            stamp = now_dt.strftime("%Y%m%dT%H%M%S%f") + "Z"  # 12 digits after T
            pre_bak_p = parent / f"{cfg_p.name}.bak.{stamp}"
        if cfg_p.is_file():
            ui_control._atomic_write_text(pre_bak_p, cur_bytes.decode("utf-8", errors="replace"), private=True)
            pre_bak_name = pre_bak_p.name
        else:
            pre_bak_name = ""

        rendered = json.dumps(bak_cfg, ensure_ascii=False, indent=2) + "\n"
        ui_control._atomic_write_text(cfg_p, rendered, private=True)

        sha_before = _sha256_bytes(cur_bytes)
        sha_after = _sha256_bytes(rendered.encode("utf-8"))
        now_ts = time.time()
        journal_entry = routing_optimizer._record_journal_mutation_locked(
            kind="restore_backup",
            actor="user",
            surface="ui",
            trigger_reason=f"restore:{name}",
            cfg_p=cfg_p,
            cfg_sha_before=sha_before,
            cfg_sha_after=sha_after,
            backup_path=str(pre_bak_p) if pre_bak_name else None,
            ops=[],
            state_dir=state_dir,
            now_ts=now_ts,
        )

    return {
        "ok": True,
        "restored_from": name,
        "pre_restore_backup": pre_bak_name,
        "tx_id": str(journal_entry.get("tx_id") or ""),
        "config_sha_before": sha_before,
        "config_sha_after": sha_after,
    }
