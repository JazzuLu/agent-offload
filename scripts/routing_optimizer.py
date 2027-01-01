#!/usr/bin/env python3
"""Conflict-safe routing optimization engine, audit journal & post-run controller (#301, v2.14.0).

Strict leaf module (`LEAF_MODULES` compliant: imports ONLY `backends`, `catalog`,
`guard_policy`, `i18n`, `platform_io`, `role_pool`, `routing_health`,
`routing_scores`, `routing_slos`, plus stdlib; NEVER imported by `pre_tool_guard`
and NEVER imports `runner`, `jobs`, `council`, `mcp_server`, `ui`, `offload`).

Global lock hierarchy (NEVER invert):
    1. config.json.lock (platform_io.config_lock_path)
    2. optimization_state.lock
    3. routing_health.lock
    4. routing_scores.lock
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import secrets
import sys
import time
from datetime import datetime, timezone
from typing import Any, Sequence

import backends
import catalog
import guard_policy
import i18n
import platform_io
import role_pool
import routing_attribution
import routing_health
import routing_scores
import routing_slos

JOURNAL_SCHEMA_VERSION = 1
JOURNAL_FILENAME = "optimization_history.jsonl"
JOURNAL_MAX_ENTRIES = 500
OPT_STATE_FILENAME = "optimization_state.json"
OPT_STATE_LOCK_FILENAME = "optimization_state.lock"
MAX_CONFIG_BACKUPS = 10

VALID_OPT_MODES = ("notify", "auto", "off")
AUTO_ALLOWED_KINDS = frozenset({"pin_fast_scene", "raise_group_timeout", "raise_scene_timeout"})
DEFAULT_MIN_SAMPLES = 5
DEFAULT_TIMEOUT_RATE_THRESHOLD = 0.40
DEFAULT_SUPPRESSION_DAYS = 14
DEFAULT_NOTIFY_COOLDOWN_HOURS = 24


class OptimizePlanStaleError(RuntimeError):
    """Raised when apply_optimize_plan receives a stale plan_hash."""


class OptimizeAuthorityError(PermissionError):
    """Raised when an unprivileged/agent actor attempts a human-only mutation."""


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_tx_id(now_ts: float) -> str:
    stamp = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"opt_{stamp}_{secrets.token_hex(3)}"


def _resolve_config_path(config_path: str | pathlib.Path | None = None) -> pathlib.Path:
    return pathlib.Path(config_path) if config_path is not None else backends.user_config_path()


def _config_path_hash(cfg_p: pathlib.Path) -> str:
    try:
        norm = os.path.normcase(str(cfg_p.resolve()))
    except OSError:
        norm = os.path.normcase(str(cfg_p))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _effective_state_dir(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Resolve state directory safely; isolate tests that override only config_path."""
    if state_dir is not None:
        return routing_scores.resolve_state_dir(state_dir)
    if config_path is not None:
        cfg_p = pathlib.Path(config_path)
        try:
            is_default = cfg_p.resolve() == backends.user_config_path().resolve()
        except OSError:
            is_default = str(cfg_p) == str(backends.user_config_path())
        if not is_default:
            return cfg_p.parent / ".ao_state"
    return routing_scores.resolve_state_dir(None)


def journal_path(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> pathlib.Path:
    return _effective_state_dir(state_dir=state_dir, config_path=config_path) / JOURNAL_FILENAME


def opt_state_path(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> pathlib.Path:
    return _effective_state_dir(state_dir=state_dir, config_path=config_path) / OPT_STATE_FILENAME


def _opt_state_lock(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> pathlib.Path:
    return _effective_state_dir(state_dir=state_dir, config_path=config_path) / OPT_STATE_LOCK_FILENAME


def _atomic_write_text(path: pathlib.Path, content: str, *, private: bool = True) -> None:
    platform_io.ensure_private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(content, encoding="utf-8")
    if private and not platform_io.is_windows():
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, path)


def _load_config_at(config_path: str | pathlib.Path | None = None) -> dict[str, Any]:
    if config_path is None:
        return backends.load_user_config()
    cfg_p = pathlib.Path(config_path)
    if not cfg_p.is_file():
        return {}
    try:
        loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _config_file_sha256(config_path: str | pathlib.Path | None = None) -> str:
    cfg_p = _resolve_config_path(config_path)
    if not cfg_p.is_file():
        return hashlib.sha256(b"{}").hexdigest()
    try:
        return hashlib.sha256(cfg_p.read_bytes()).hexdigest()
    except OSError:
        return hashlib.sha256(b"{}").hexdigest()


def save_config_with_backup(
    cfg: dict[str, Any],
    config_path: str | pathlib.Path | None = None,
    *,
    now: float | None = None,
) -> tuple[pathlib.Path, str | None]:
    """Atomically save ``config.json`` with a private microsecond-timestamped backup.

    Caller MUST hold ``platform_io.file_lock(platform_io.config_lock_path(cfg_p))``.
    """
    cfg_p = _resolve_config_path(config_path)
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    backup_path_str: str | None = None
    now_ts = time.time() if now is None else float(now)
    if cfg_p.is_file():
        try:
            stamp = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            bak = cfg_p.with_name(f"{cfg_p.name}.bak.{stamp}")
            _atomic_write_text(bak, cfg_p.read_text(encoding="utf-8"), private=True)
            backup_path_str = str(bak)
            # Prune old timestamped backups beyond MAX_CONFIG_BACKUPS
            baks = sorted(
                cfg_p.parent.glob(f"{cfg_p.name}.bak.*"),
                key=lambda p: p.name,
            )
            for old in baks[:-MAX_CONFIG_BACKUPS]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except OSError:
            backup_path_str = None
    _atomic_write_text(cfg_p, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", private=True)
    return cfg_p, backup_path_str


def detect_cli_actor(*, is_tty: bool | None = None) -> tuple[str, int]:
    """Unspoofable runtime actor derivation: ``('human_cli' | 'agent_cli', depth)``."""
    try:
        depth = int(os.environ.get("AGENT_OFFLOAD_DEPTH", "0") or 0)
    except (TypeError, ValueError):
        depth = 0
    if is_tty is not None:
        tty_ok = bool(is_tty)
    else:
        tty_ok = bool(getattr(sys.stdin, "isatty", lambda: False)()) and bool(
            getattr(sys.stdout, "isatty", lambda: False)()
        )
    actor = "human_cli" if (tty_ok and depth == 0) else "agent_cli"
    return actor, depth


def assert_mutation_allowed(
    *,
    actor: str,
    depth: int = 0,
    requires_human: bool = False,
    action_label: str = "mutation",
) -> None:
    """Fail-closed guard blocking nested workers and agent-only privilege escalations."""
    if depth >= 1:
        raise OptimizeAuthorityError(
            f"[AUTHORITY_DENIED] Nested offloaded workers (AGENT_OFFLOAD_DEPTH={depth}) "
            f"cannot perform {action_label}."
        )
    if requires_human and actor == "agent_cli":
        raise OptimizeAuthorityError(
            f"[HUMAN_APPROVAL_REQUIRED] {action_label} is forbidden for non-TTY agent callers. "
            "Ask the user to confirm in the Web UI (http://127.0.0.1:8765) or an interactive terminal."
        )


# ---------------------------------------------------------------------------
# Policy schema & explicit billing-tier gate
# ---------------------------------------------------------------------------

def get_optimization_policy(user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return validated optimization policy with fail-closed safe bounds."""
    cfg = user_config if isinstance(user_config, dict) else backends.load_user_config()
    raw = cfg.get("optimization") if isinstance(cfg.get("optimization"), dict) else {}

    mode = str(raw.get("mode") or "notify").strip().lower()
    if mode not in VALID_OPT_MODES:
        mode = "notify"

    try:
        min_samples = int(raw.get("min_samples", DEFAULT_MIN_SAMPLES))
    except (TypeError, ValueError):
        min_samples = DEFAULT_MIN_SAMPLES
    min_samples = max(3, min(50, min_samples))

    try:
        timeout_rate = float(raw.get("timeout_rate_threshold", DEFAULT_TIMEOUT_RATE_THRESHOLD))
    except (TypeError, ValueError):
        timeout_rate = DEFAULT_TIMEOUT_RATE_THRESHOLD
    timeout_rate = round(max(0.20, min(0.90, timeout_rate)), 4)

    try:
        suppression_days = int(raw.get("suppression_days", DEFAULT_SUPPRESSION_DAYS))
    except (TypeError, ValueError):
        suppression_days = DEFAULT_SUPPRESSION_DAYS
    suppression_days = max(1, min(90, suppression_days))

    try:
        cooldown_h = int(raw.get("notify_cooldown_hours", DEFAULT_NOTIFY_COOLDOWN_HOURS))
    except (TypeError, ValueError):
        cooldown_h = DEFAULT_NOTIFY_COOLDOWN_HOURS
    cooldown_h = max(1, min(168, cooldown_h))

    return {
        "mode": mode,
        "min_samples": min_samples,
        "timeout_rate_threshold": timeout_rate,
        "suppression_days": suppression_days,
        "notify_cooldown_hours": cooldown_h,
        "same_billing_tier_only": True,
        "auto_allowed_kinds": sorted(AUTO_ALLOWED_KINDS),
    }


def set_optimization_policy(
    *,
    mode: str | None = None,
    min_samples: int | None = None,
    timeout_rate_threshold: float | None = None,
    suppression_days: int | None = None,
    notify_cooldown_hours: int | None = None,
    config_path: str | pathlib.Path | None = None,
    actor: str = "web_ui",
    depth: int = 0,
) -> dict[str, Any]:
    """Persist validated optimization policy under ``config.json.lock``."""
    if mode is not None:
        m = str(mode).strip().lower()
        if m not in VALID_OPT_MODES:
            raise ValueError(f"mode must be one of {VALID_OPT_MODES}")
        if m == "auto":
            assert_mutation_allowed(
                actor=actor,
                depth=depth,
                requires_human=True,
                action_label="enabling optimization.mode='auto'",
            )
    else:
        m = None
    assert_mutation_allowed(actor=actor, depth=depth, requires_human=False, action_label="updating optimization policy")

    cfg_p = _resolve_config_path(config_path)
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        cfg = _load_config_at(config_path)
        opt = dict(cfg.get("optimization") or {}) if isinstance(cfg.get("optimization"), dict) else {}
        if m is not None:
            opt["mode"] = m
        if min_samples is not None:
            if isinstance(min_samples, bool) or not isinstance(min_samples, int):
                raise ValueError("min_samples must be an integer")
            opt["min_samples"] = max(3, min(50, min_samples))
        if timeout_rate_threshold is not None:
            if isinstance(timeout_rate_threshold, bool) or not isinstance(timeout_rate_threshold, (int, float)):
                raise ValueError("timeout_rate_threshold must be a number")
            opt["timeout_rate_threshold"] = round(max(0.20, min(0.90, float(timeout_rate_threshold))), 4)
        if suppression_days is not None:
            if isinstance(suppression_days, bool) or not isinstance(suppression_days, int):
                raise ValueError("suppression_days must be an integer")
            opt["suppression_days"] = max(1, min(90, suppression_days))
        if notify_cooldown_hours is not None:
            if isinstance(notify_cooldown_hours, bool) or not isinstance(notify_cooldown_hours, int):
                raise ValueError("notify_cooldown_hours must be an integer")
            opt["notify_cooldown_hours"] = max(1, min(168, notify_cooldown_hours))
        cfg["optimization"] = opt
        save_config_with_backup(cfg, cfg_p)
    return {"ok": True, "optimization": get_optimization_policy(cfg)}


def resolve_explicit_worker_billing(cand: dict[str, Any], user_config: dict[str, Any]) -> str:
    """Resolve explicit billing tier (``free | subscription | api | unknown``).

    Unlike ``catalog.get_worker_billing()`` (which defaults unannotated models to
    ``"api"``), this returns ``"unknown"`` whenever billing is not explicitly
    declared so ``auto`` mode fails closed against silent cost escalation.
    """
    valid = {"free", "subscription", "api"}
    cfg = user_config if isinstance(user_config, dict) else {}

    def _norm(val: Any) -> str | None:
        s = str(val or "").strip().lower()
        return s if s in valid else None

    # 1. Explicit candidate field (e.g. role_pool dict entry)
    b = _norm(cand.get("billing"))
    if b:
        return b

    # 2. Route group billing
    gid = str(cand.get("group_id") or "").strip()
    if gid:
        rgs = cfg.get("route_groups") if isinstance(cfg.get("route_groups"), dict) else {}
        rg = rgs.get(gid) if isinstance(rgs.get(gid), dict) else {}
        b = _norm(rg.get("billing"))
        if b:
            return b

    backend = str(cand.get("backend") or "").strip().lower()
    model = str(cand.get("model") or "").strip()
    if backend == "native" or model.startswith("native:"):
        return "subscription"

    # 3. Model override billing
    if model:
        ov = catalog.get_model_override(model, cfg)
        b = _norm(ov.get("billing"))
        if b:
            return b

    # 4. Explicit worker_billing map in config
    wb = cfg.get("worker_billing") if isinstance(cfg.get("worker_billing"), dict) else {}
    lookup_keys = []
    if gid:
        lookup_keys.extend([f"group:{gid}", gid])
    if backend and model:
        lookup_keys.append(f"{backend}:{model}")
    if model:
        lookup_keys.append(model)
    if backend:
        lookup_keys.append(backend)
    for k in lookup_keys:
        b = _norm(wb.get(k))
        if b:
            return b

    # 5. Backend-level explicit billing in config
    b_cfg_map = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}
    b_cfg = b_cfg_map.get(backend) if isinstance(b_cfg_map.get(backend), dict) else {}
    b = _norm(b_cfg.get("billing"))
    if b:
        return b

    # 6. Catalog local/free tier check (explicit free/local only; never assume "api")
    if model:
        entry = catalog.lookup_model(model, user_config=cfg)
        if entry.get("known") and (entry.get("tier") == "local" or entry.get("is_free") is True):
            return "free"

    return "unknown"


def is_auto_billing_safe(primary_billing: str, candidate_billing: str) -> tuple[bool, str]:
    """Fail-closed billing-escalation gate for ``auto`` mode."""
    p = str(primary_billing or "unknown").strip().lower()
    c = str(candidate_billing or "unknown").strip().lower()
    if c == "free":
        return True, "free_candidate"
    if p == "unknown" or c == "unknown":
        return False, "billing_unknown"
    if c == p:
        return True, "same_tier"
    if p == "api" and c == "subscription":
        return True, "cost_downgrade"
    return False, "billing_escalation"


# ---------------------------------------------------------------------------
# Path algebra & optimization state / journal persistence
# ---------------------------------------------------------------------------

def _get_path(cfg: dict[str, Any], path: Sequence[str]) -> tuple[bool, Any]:
    cur: Any = cfg
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, json.loads(json.dumps(cur)) if isinstance(cur, (dict, list)) else cur


def _set_path(cfg: dict[str, Any], path: Sequence[str], exists: bool, value: Any) -> None:
    if not path:
        return
    if exists:
        cur = cfg
        for part in path[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[path[-1]] = json.loads(json.dumps(value)) if isinstance(value, (dict, list)) else value
    else:
        parents: list[tuple[dict[str, Any], str]] = []
        cur = cfg
        for part in path[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                return
            parents.append((cur, part))
            cur = nxt
        cur.pop(path[-1], None)
        # Clean up empty routing_pins / timeouts.scenes container dicts cleanly
        for parent_dict, key in reversed(parents):
            if key in ("routing_pins", "scenes") and isinstance(parent_dict.get(key), dict) and not parent_dict[key]:
                parent_dict.pop(key, None)


def _empty_opt_state() -> dict[str, Any]:
    return {
        "schema_version": JOURNAL_SCHEMA_VERSION,
        "last_seen_auto_ts": 0.0,
        "last_journal_sha_by_cfg": {},
        "pending_notice": None,
        "notify_throttle": {},
        "tx_status": {},
    }


def _load_opt_state_raw(path: pathlib.Path) -> dict[str, Any]:
    if not path.is_file():
        return _empty_opt_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _empty_opt_state()
    except Exception:
        return _empty_opt_state()
    out = _empty_opt_state()
    try:
        out["last_seen_auto_ts"] = float(raw.get("last_seen_auto_ts") or 0.0)
    except (TypeError, ValueError):
        out["last_seen_auto_ts"] = 0.0
    if isinstance(raw.get("last_journal_sha_by_cfg"), dict):
        out["last_journal_sha_by_cfg"] = {str(k): str(v) for k, v in raw["last_journal_sha_by_cfg"].items()}
    if isinstance(raw.get("pending_notice"), dict):
        out["pending_notice"] = dict(raw["pending_notice"])
    if isinstance(raw.get("notify_throttle"), dict):
        out["notify_throttle"] = {
            str(k): dict(v) for k, v in raw["notify_throttle"].items() if isinstance(v, dict)
        }
    if isinstance(raw.get("tx_status"), dict):
        out["tx_status"] = {str(k): dict(v) for k, v in raw["tx_status"].items() if isinstance(v, dict)}
    return out


def _save_opt_state_raw(path: pathlib.Path, state: dict[str, Any]) -> None:
    state["schema_version"] = JOURNAL_SCHEMA_VERSION
    _atomic_write_text(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n", private=True)


def _read_journal_entries(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    cfg_hash: str | None = None,
) -> list[dict[str, Any]]:
    """Read journal records across ``.jsonl.1`` (rotation backfill) + ``.jsonl``."""
    jp = journal_path(state_dir=state_dir, config_path=config_path)
    rotated = jp.with_name(f"{jp.name}.1")
    out: list[dict[str, Any]] = []
    for p in (rotated, jp):
        if not p.is_file():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict) or not rec.get("tx_id"):
                    continue
                if cfg_hash and rec.get("config_path_hash") and rec.get("config_path_hash") != cfg_hash:
                    continue
                out.append(rec)
        except OSError:
            continue
    return out


def _append_journal_entry(
    entry: dict[str, Any],
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> None:
    """Append one JSONL record and rotate at ``JOURNAL_MAX_ENTRIES``.

    Caller MUST hold ``config.json.lock``.
    """
    jp = journal_path(state_dir=state_dir, config_path=config_path)
    platform_io.ensure_private_dir(jp.parent)
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
    if jp.is_file():
        try:
            existing = jp.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            existing = []
        if len(existing) >= JOURNAL_MAX_ENTRIES:
            rotated = jp.with_name(f"{jp.name}.1")
            _atomic_write_text(rotated, "\n".join(existing) + "\n", private=True)
            _atomic_write_text(jp, line, private=True)
            return
    with jp.open("a", encoding="utf-8") as fh:
        fh.write(line)
    if not platform_io.is_windows():
        try:
            os.chmod(jp, 0o600)
        except OSError:
            pass


def _path_tuple(op: dict[str, Any]) -> tuple[str, ...]:
    p = op.get("path")
    if isinstance(p, list):
        return tuple(str(x) for x in p)
    return ()


def _op_tombstone_target(op: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(op.get("action_kind") or "").strip(),
        str(op.get("scene") or "").strip().lower().split("@", 1)[0],
        str(op.get("target") or "").strip(),
    )


def _is_active_auto_pin(
    scene: str,
    *,
    cfg: dict[str, Any],
    entries: list[dict[str, Any]],
    opt_state: dict[str, Any],
) -> bool:
    """True iff the current ``routing_pins.<scene>`` value was written by an active ``auto`` tx."""
    exists, cur_val = _get_path(cfg, ["routing_pins", scene])
    if not exists:
        return False
    tx_status = opt_state.get("tx_status") if isinstance(opt_state.get("tx_status"), dict) else {}
    for rec in reversed(entries):
        if rec.get("kind") == "rollback":
            continue
        for idx, op in enumerate(rec.get("ops") or []):
            if _path_tuple(op) != ("routing_pins", scene):
                continue
            st_row = tx_status.get(str(rec.get("tx_id") or "")) or {}
            op_st = (st_row.get("op_states") or {}).get(str(idx), st_row.get("status", "applied"))
            if op_st == "applied" and op.get("after_exists") and op.get("after") == cur_val:
                return rec.get("actor") == "auto"
            return False
    return False


# ---------------------------------------------------------------------------
# Diagnose & Fix Plan Computation (SSOT for Web UI, CLI, and Auto-Optimizer)
# ---------------------------------------------------------------------------

def _candidate_id_str(cand: dict[str, Any]) -> str:
    if cand.get("group_id"):
        return f"group:{cand['group_id']}"
    return f"{cand.get('backend', '')}:{cand.get('model', '')}"


def compute_optimize_plan(
    *,
    cwd: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    slo_rows: list[dict[str, Any]] | None = None,
    anomalies: list[dict[str, Any]] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Compute a deterministic, previewable Diagnose & Fix plan (100% read-only)."""
    now_ts = time.time() if now is None else float(now)
    cfg_p = _resolve_config_path(config_path)
    cfg = _load_config_at(config_path)
    cfg_sha = _config_file_sha256(config_path)
    cfg_hash = _config_path_hash(cfg_p)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=config_path)
    policy = get_optimization_policy(cfg)
    tombstones = routing_health.get_suppression_tombstones(state_dir=eff_state, now=now_ts)
    opt_state = _load_opt_state_raw(eff_state / OPT_STATE_FILENAME)
    journal_entries = _read_journal_entries(state_dir=eff_state, config_path=config_path, cfg_hash=cfg_hash)

    pools = {r: role_pool.get_role_pool(r, cfg) for r in role_pool.ROLE_NAMES}
    rgs = role_pool.get_route_groups(cfg)
    pins = role_pool.get_routing_pins(cfg)
    rows = (
        list(slo_rows)
        if slo_rows is not None
        else routing_slos.compute_slo_rows(user_config=cfg, pools=pools, state_dir=eff_state, now=now_ts)
    )
    anomaly_list = (
        list(anomalies)
        if anomalies is not None
        else routing_attribution.analyze_anomalies(
            user_config=cfg, pools=pools, state_dir=eff_state, slo_rows=rows, now=now_ts
        )
    )
    anomalies_by_tk: dict[str, list[dict[str, Any]]] = {}
    broken_gateways: set[str] = set()
    for anom in anomaly_list:
        if not isinstance(anom, dict):
            continue
        if anom.get("optimizer_gate") == "suppress_swap" and anom.get("shared_key"):
            broken_gateways.add(str(anom["shared_key"]))
        for atk in anom.get("target_keys") or []:
            anomalies_by_tk.setdefault(str(atk), []).append(anom)
    slo_by_key: dict[tuple[str, str], dict[str, Any]] = {
        (str(r.get("target_key") or ""), str(r.get("scene") or "")): r for r in rows
    }

    def _is_tombstoned(action_kind: str, scene: str, target: str) -> dict[str, Any] | None:
        for k in (
            routing_health.tombstone_key(action_kind, scene, target),
            routing_health.tombstone_key(action_kind, scene, ""),
        ):
            ent = tombstones.get(k)
            if isinstance(ent, dict) and float(ent.get("suppressed_until") or 0.0) > now_ts:
                return ent
        return None

    def _backup_is_eligible(cand: dict[str, Any], scene: str, role_key: str) -> tuple[bool, dict[str, Any] | None]:
        bname = str(cand.get("backend") or "").strip().lower()
        if role_key in ("worker", "review_pool") and bname == "api":
            return False, None
        if cand.get("may_route_to_flagship") is True:
            return False, None
        cand_id = _candidate_id_str(cand)
        safe, skipped = role_pool.filter_safe_pool_entries([cand_id], user_config=cfg)
        if not safe or skipped:
            return False, None
        ov = catalog.get_model_override(cand.get("model"), cfg)
        is_known_or_group = (
            cand.get("kind") == "route_group"
            or bool(ov.get("capability_band"))
            or bool(catalog.lookup_model(str(cand.get("model") or ""), user_config=cfg).get("known"))
        )
        band = str(cand.get("capability_band") or catalog.infer_capability_band(cand.get("model"), user_config=cfg))
        if is_known_or_group and not routing_scores.band_satisfies_scene(band, scene):
            return False, None
        tk = role_pool.candidate_target_key(cand)
        burl = str(cand.get("base_url") or "").strip()
        leak_blk, _ = routing_health.is_flagship_leak_blocked(
            tk, backend=bname, base_url=burl, state_dir=eff_state, now=now_ts
        )
        if leak_blk:
            return False, None
        in_cd, _, _ = routing_health.is_in_cooldown(tk, state_dir=eff_state, now=now_ts)
        if in_cd:
            return False, None
        b_row = slo_by_key.get((tk, scene))
        if b_row and b_row.get("status") in ("blocked", "timeout_starved", "flaky_transport", "defect_prone"):
            return False, b_row
        return True, b_row

    actions: list[dict[str, Any]] = []
    advisories: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_adv: set[tuple[str, str]] = set()

    def _add_action(act: dict[str, Any]) -> None:
        if act["id"] not in seen_ids:
            seen_ids.add(act["id"])
            actions.append(act)

    def _add_advisory(adv: dict[str, Any]) -> None:
        key = (str(adv.get("kind") or ""), str(adv.get("target_key") or ""))
        if key not in seen_adv:
            seen_adv.add(key)
            advisories.append(adv)

    primary_issues = [
        r
        for r in rows
        if r.get("in_active_pool")
        and r.get("is_primary")
        and r.get("status") in ("timeout_starved", "flaky_transport", "defect_prone", "blocked")
    ]

    for r in primary_issues:
        tk = str(r["target_key"])
        sc = str(r["scene"])
        st = str(r["status"])
        role_key = str(r.get("owned_role") or role_pool.role_for_scene(sc, cfg))
        pool_entries = pools.get(role_key) or []
        eff_budget = int(r.get("effective_budget_sec") or 150)

        if st == "blocked":
            _add_advisory(
                {
                    "kind": "safety_blocker",
                    "target_key": tk,
                    "scene": sc,
                    "key": "opt.adv.safetyBlocker",
                    "params": {"target": tk, "scene": sc},
                }
            )
            continue

        # Anti-flapping anomaly attribution gates (#278) — strictly AFTER safety_blocker!
        tk_anoms = anomalies_by_tk.get(tk) or []
        net_anom = next((a for a in tk_anoms if a.get("marker") == "suspected_network_or_gateway"), None)
        if net_anom is not None:
            _add_advisory(
                {
                    "kind": "anomaly_held_back",
                    "marker": "suspected_network_or_gateway",
                    "confidence": net_anom.get("confidence", "medium"),
                    "target_key": tk,
                    "scene": sc,
                    "summary_en": net_anom.get("summary_en", ""),
                    "summary_zh": net_anom.get("summary_zh", ""),
                    "suggested_next_step_en": net_anom.get("suggested_next_step_en", ""),
                    "suggested_next_step_zh": net_anom.get("suggested_next_step_zh", ""),
                }
            )
            continue

        quota_anom = next((a for a in tk_anoms if a.get("marker") == "suspected_account_or_quota"), None)
        sub_anom = next((a for a in tk_anoms if a.get("marker") == "suspected_model_substitution"), None)
        cap_anom = next(
            (a for a in tk_anoms if a.get("marker") == "task_capability_mismatch" and sc in (a.get("scenes") or [])),
            None,
        )
        blocked_quota_pool = (
            routing_attribution.resolve_quota_pool_key(tk, cfg) if quota_anom is not None else ""
        )

        pin_cand = pins.get(sc)
        if isinstance(pin_cand, dict) and role_pool.candidate_target_key(pin_cand) == tk:
            primary_cand = pin_cand
        else:
            primary_cand = next(
                (c for c in pool_entries if role_pool.candidate_target_key(c) == tk),
                pool_entries[0] if pool_entries else {},
            )
        primary_billing = resolve_explicit_worker_billing(primary_cand, cfg) if primary_cand else "unknown"

        best_backup: dict[str, Any] | None = None
        best_backup_row: dict[str, Any] | None = None
        for cand in pool_entries:
            ctk = role_pool.candidate_target_key(cand)
            if ctk == tk:
                continue
            if broken_gateways and routing_attribution.resolve_gateway_key(cand, cfg) in broken_gateways:
                continue
            if blocked_quota_pool and routing_attribution.resolve_quota_pool_key(cand, cfg) == blocked_quota_pool:
                continue
            ok, b_row = _backup_is_eligible(cand, sc, role_key)
            if not ok:
                continue
            if best_backup is None:
                best_backup, best_backup_row = cand, b_row
            else:
                cur_ok = float((b_row or {}).get("ok_rate_pct") or 75.0)
                prev_ok = float((best_backup_row or {}).get("ok_rate_pct") or 75.0)
                if cur_ok > prev_ok:
                    best_backup, best_backup_row = cand, b_row

        if quota_anom is not None and best_backup is None:
            _add_advisory(
                {
                    "kind": "anomaly_held_back",
                    "marker": "suspected_account_or_quota",
                    "confidence": quota_anom.get("confidence", "medium"),
                    "target_key": tk,
                    "scene": sc,
                    "summary_en": quota_anom.get("summary_en", ""),
                    "summary_zh": quota_anom.get("summary_zh", ""),
                    "suggested_next_step_en": quota_anom.get("suggested_next_step_en", ""),
                    "suggested_next_step_zh": quota_anom.get("suggested_next_step_zh", ""),
                }
            )
            continue

        def _classify_pin_auto(cand_obj: dict[str, Any]) -> tuple[bool, str | None, str]:
            cand_billing = resolve_explicit_worker_billing(cand_obj, cfg)
            if sub_anom is not None:
                return False, "suspected_model_substitution_requires_human", cand_billing
            tomb = _is_tombstoned("pin_fast_scene", sc, tk)
            if tomb:
                return False, "suppressed_by_tombstone", cand_billing
            pin_exists, _ = _get_path(cfg, ["routing_pins", sc])
            if pin_exists and not _is_active_auto_pin(sc, cfg=cfg, entries=journal_entries, opt_state=opt_state):
                return False, "existing_non_auto_pin", cand_billing
            b_ok, b_reason = is_auto_billing_safe(primary_billing, cand_billing)
            if not b_ok:
                return False, b_reason, cand_billing
            return True, None, cand_billing

        if st == "timeout_starved":
            if best_backup is not None:
                cid = _candidate_id_str(best_backup)
                a_ok, a_reason, c_bill = _classify_pin_auto(best_backup)
                _add_action(
                    {
                        "id": f"pin:{sc}:{cid}",
                        "kind": "pin_fast_scene",
                        "title_key": "opt.act.pinFastScene",
                        "params": {"scene": sc, "candidate": cid, "target_key": tk},
                        "before": f"{tk} @ {sc} ({r.get('timeout_rate_pct', 0)}% timeout)",
                        "after": f"routing_pins.{sc} = {cid}",
                        "recommended": True,
                        "auto_eligible": a_ok,
                        "auto_block_reason": a_reason,
                        "primary_billing": primary_billing,
                        "candidate_billing": c_bill,
                    }
                )
            if eff_budget < 300:
                # Under task_capability_mismatch, keep timeout increase scene-scoped so healthy light scenes stay <=165s MCP sync!
                if r.get("is_group") and r.get("group_id") in rgs and cap_anom is None:
                    gid = str(r["group_id"])
                    tomb = _is_tombstoned("raise_group_timeout", sc, tk)
                    _add_action(
                        {
                            "id": f"timeout_group:{gid}:300",
                            "kind": "raise_group_timeout",
                            "title_key": "opt.act.raiseGroupTimeout",
                            "params": {"group_id": gid, "min_timeout_sec": 300, "scene": sc, "target_key": tk},
                            "before": f"route_groups.{gid}.min_timeout_sec = {eff_budget}s",
                            "after": f"route_groups.{gid}.min_timeout_sec = 300s (CLI/async)",
                            "recommended": best_backup is None,
                            "auto_eligible": (tomb is None) and (sub_anom is None),
                            "auto_block_reason": (
                                "suspected_model_substitution_requires_human"
                                if sub_anom is not None
                                else ("suppressed_by_tombstone" if tomb else None)
                            ),
                        }
                    )
                else:
                    tomb = _is_tombstoned("raise_scene_timeout", sc, tk)
                    _add_action(
                        {
                            "id": f"timeout_scene:{sc}:300",
                            "kind": "raise_scene_timeout",
                            "title_key": "opt.act.raiseSceneTimeout",
                            "params": {"scene": sc, "timeout_sec": 300, "target_key": tk},
                            "before": f"timeouts.scenes.{sc} = {eff_budget}s",
                            "after": f"timeouts.scenes.{sc} = 300s (CLI/async)",
                            "recommended": best_backup is None,
                            "auto_eligible": (tomb is None) and (sub_anom is None),
                            "auto_block_reason": (
                                "suspected_model_substitution_requires_human"
                                if sub_anom is not None
                                else ("suppressed_by_tombstone" if tomb else None)
                            ),
                        }
                    )
            _add_advisory(
                {
                    "kind": "mcp_sync_ceiling",
                    "target_key": tk,
                    "scene": sc,
                    "key": "opt.adv.timeoutContract",
                    "params": {"target": tk, "scene": sc, "budget": eff_budget},
                }
            )
            _add_action(
                {
                    "id": f"reset_slo:{tk}:{sc}",
                    "kind": "reset_slo_window",
                    "title_key": "opt.act.resetSloWindow",
                    "params": {"target_key": tk, "scene": sc},
                    "before": f"{tk} @ {sc} ({r.get('runs', 0)} runs)",
                    "after": "Fresh SLO window (keeps audit history)",
                    "recommended": False,
                    "auto_eligible": False,
                    "auto_block_reason": "not_in_auto_allowlist",
                }
            )
        elif st in ("defect_prone", "flaky_transport"):
            if best_backup is not None:
                cid = _candidate_id_str(best_backup)
                # Under task_capability_mismatch, rewrite pool-wide promote -> scene-scoped pin_fast_scene!
                if cap_anom is None and best_backup_row and best_backup_row.get("status") == "healthy":
                    _add_action(
                        {
                            "id": f"promote:{role_key}:{cid}",
                            "kind": "promote_healthy_backup",
                            "title_key": "opt.act.promoteBackup",
                            "params": {"role": role_key, "candidate": cid, "from_target": tk},
                            "before": f"{role_key} primary: {tk} ({st})",
                            "after": f"{role_key} primary: {cid}",
                            "recommended": True,
                            "auto_eligible": False,
                            "auto_block_reason": "not_in_auto_allowlist",
                        }
                    )
                else:
                    a_ok, a_reason, c_bill = _classify_pin_auto(best_backup)
                    _add_action(
                        {
                            "id": f"pin:{sc}:{cid}",
                            "kind": "pin_fast_scene",
                            "title_key": "opt.act.pinFastScene",
                            "params": {"scene": sc, "candidate": cid, "target_key": tk},
                            "before": f"{tk} @ {sc} ({st})",
                            "after": f"routing_pins.{sc} = {cid}",
                            "recommended": True,
                            "auto_eligible": a_ok,
                            "auto_block_reason": a_reason,
                            "primary_billing": primary_billing,
                            "candidate_billing": c_bill,
                        }
                    )
            _add_action(
                {
                    "id": f"reset_slo:{tk}:{sc}",
                    "kind": "reset_slo_window",
                    "title_key": "opt.act.resetSloWindow",
                    "params": {"target_key": tk, "scene": sc},
                    "before": f"{tk} @ {sc} ({r.get('runs', 0)} runs)",
                    "after": "Fresh SLO window (keeps audit history)",
                    "recommended": False,
                    "auto_eligible": False,
                    "auto_block_reason": "not_in_auto_allowlist",
                }
            )

    fb_cfg = role_pool.get_fallback_config(cfg)
    has_group_primary = any(
        pools.get(r) and pools[r][0].get("kind") == "route_group" for r in role_pool.ROLE_NAMES
    )
    if fb_cfg.get("quality_demotion") == "auto_same_tier" and has_group_primary:
        _add_action(
            {
                "id": "demotion:off",
                "kind": "disable_legacy_demotion",
                "title_key": "opt.act.disableLegacyDemotion",
                "params": {"quality_demotion": "off"},
                "before": "fallback.quality_demotion = auto_same_tier",
                "after": "fallback.quality_demotion = off (deterministic)",
                "recommended": True,
                "auto_eligible": False,
                "auto_block_reason": "not_in_auto_allowlist",
            }
        )

    hash_payload = {
        "config_sha256": cfg_sha,
        "actions": [{"id": a["id"], "kind": a["kind"], "params": a["params"]} for a in actions],
    }
    plan_hash = hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]

    return {
        "ok": True,
        "plan_hash": plan_hash,
        "config_sha256": cfg_sha,
        "actions": actions,
        "advisories": advisories,
        "anomalies": anomaly_list,
        "recommended_count": sum(1 for a in actions if a.get("recommended")),
        "auto_eligible_count": sum(1 for a in actions if a.get("auto_eligible")),
        "routing_pins": {k: _candidate_id_str(v) for k, v in pins.items()},
        "policy": policy,
        "active_tombstones": sorted(tombstones.values(), key=lambda x: str(x.get("key") or "")),
    }


# ---------------------------------------------------------------------------
# Journal Mutation Helper (Supersession + Tombstones Under Global Lock Order)
# ---------------------------------------------------------------------------

def _record_journal_mutation_locked(
    *,
    kind: str,
    actor: str,
    surface: str,
    trigger_reason: str,
    cfg_p: pathlib.Path,
    cfg_sha_before: str,
    cfg_sha_after: str,
    backup_path: str | None,
    ops: list[dict[str, Any]],
    rollback_of: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    now_ts: float,
    suppression_days: int = DEFAULT_SUPPRESSION_DAYS,
    pending_notice: dict[str, Any] | None = None,
    override_tombstone_reason: str | None = None,
) -> dict[str, Any]:
    """Append journal entry, supersede overlapping active ops, and update tombstones.

    Caller MUST already hold ``config.json.lock``. Acquires ``optimization_state.lock``
    and then ``routing_health.lock`` strictly following global lock hierarchy.
    """
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=cfg_p)
    cfg_hash = _config_path_hash(cfg_p)
    tx_id = _new_tx_id(now_ts)
    entry: dict[str, Any] = {
        "schema_version": JOURNAL_SCHEMA_VERSION,
        "tx_id": tx_id,
        "ts": now_ts,
        "ts_iso": _utc_iso(now_ts),
        "config_path_hash": cfg_hash,
        "kind": kind,
        "actor": actor,
        "surface": surface,
        "trigger_reason": str(trigger_reason or "").strip(),
        "config_sha_before": cfg_sha_before,
        "config_sha_after": cfg_sha_after,
        "backup_path": backup_path,
        "rollback_of": rollback_of,
        "ops": ops,
    }
    _append_journal_entry(entry, state_dir=eff_state, config_path=cfg_p)

    touched_paths = {_path_tuple(op) for op in ops if _path_tuple(op)}
    tombstones_to_install: list[tuple[str, str, str, str, str]] = []

    st_path = eff_state / OPT_STATE_FILENAME
    st_lock = eff_state / OPT_STATE_LOCK_FILENAME
    with platform_io.file_lock(st_lock):
        st = _load_opt_state_raw(st_path)
        st["last_journal_sha_by_cfg"][cfg_hash] = cfg_sha_after
        tx_status = st["tx_status"]

        if kind != "rollback":
            prior_entries = _read_journal_entries(state_dir=eff_state, config_path=cfg_p, cfg_hash=cfg_hash)
            for prev in prior_entries:
                prev_id = str(prev.get("tx_id") or "")
                if not prev_id or prev_id == tx_id or prev.get("kind") == "rollback":
                    continue
                prev_st = tx_status.get(prev_id) or {"status": "applied", "op_states": {}}
                if prev_st.get("status") not in ("applied", "partial_rollback"):
                    continue
                op_states = dict(prev_st.get("op_states") or {})
                changed = False
                for idx, prev_op in enumerate(prev.get("ops") or []):
                    cur_op_st = op_states.get(str(idx), "applied")
                    if cur_op_st != "applied":
                        continue
                    if _path_tuple(prev_op) in touched_paths:
                        op_states[str(idx)] = "superseded_by_tx"
                        changed = True
                        if prev.get("actor") == "auto" and actor in ("web_ui", "human_cli"):
                            ak, sc, tk = _op_tombstone_target(prev_op)
                            if ak:
                                tombstones_to_install.append(
                                    (ak, sc, tk, override_tombstone_reason or "human_override", prev_id)
                                )
                if changed:
                    all_states = [op_states.get(str(i), "applied") for i in range(len(prev.get("ops") or []))]
                    new_overall = prev_st.get("status", "applied")
                    if all(s != "applied" for s in all_states):
                        new_overall = "superseded_by_tx"
                    prev_st["op_states"] = op_states
                    prev_st["status"] = new_overall
                    prev_st["superseded_by"] = tx_id
                    prev_st["updated_at"] = now_ts
                    tx_status[prev_id] = prev_st

            tx_status[tx_id] = {
                "status": "applied",
                "op_states": {str(i): "applied" for i in range(len(ops))},
                "updated_at": now_ts,
            }
        else:
            tx_status[tx_id] = {
                "status": "applied",
                "op_states": {str(i): "applied" for i in range(len(ops))},
                "rollback_of": rollback_of,
                "updated_at": now_ts,
            }

        if pending_notice is not None:
            st["pending_notice"] = dict(pending_notice)
        _save_opt_state_raw(st_path, st)

    # Global lock order step 3: routing_health.lock (after optimization_state.lock released)
    for ak, sc, tk, reason, prev_id in tombstones_to_install:
        routing_health.set_suppression_tombstone(
            ak,
            scene=sc,
            target=tk,
            days=suppression_days,
            reason=reason,
            tx_id=prev_id,
            state_dir=eff_state,
            now=now_ts,
        )
    return entry


def apply_optimize_plan(
    action_ids: list[str],
    *,
    expected_plan_hash: str,
    cwd: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
    actor: str = "web_ui",
    surface: str = "web_dashboard",
    trigger_reason: str = "",
    allow_billing_escalation: bool = True,
    depth: int = 0,
    pending_notice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed apply of Diagnose & Fix actions with optimistic plan_hash & journal."""
    if not expected_plan_hash or not isinstance(expected_plan_hash, str):
        raise ValueError("expected_plan_hash is required")
    if not isinstance(action_ids, list) or not all(isinstance(x, str) for x in action_ids):
        raise ValueError("action_ids must be a list of strings")
    assert_mutation_allowed(actor=actor, depth=depth, requires_human=False, action_label="optimize --apply")

    now_ts = time.time() if now is None else float(now)
    cfg_p = _resolve_config_path(config_path)
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=config_path)

    applied: list[str] = []
    skipped: list[str] = []
    reset_actions: list[dict[str, Any]] = []
    recorded_ops: list[dict[str, Any]] = []
    tx_entry: dict[str, Any] | None = None
    backup_path_str: str | None = None

    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        fresh = compute_optimize_plan(cwd=cwd, state_dir=eff_state, config_path=config_path, now=now_ts)
        if fresh["plan_hash"] != expected_plan_hash.strip():
            raise OptimizePlanStaleError("Optimization plan is stale; please refresh and retry.")

        by_id = {a["id"]: a for a in fresh["actions"]}
        selected = [by_id[aid] for aid in action_ids if aid in by_id]
        for aid in action_ids:
            if aid not in by_id:
                skipped.append(aid)

        cfg_actions = [a for a in selected if a["kind"] != "reset_slo_window"]
        reset_actions = [a for a in selected if a["kind"] == "reset_slo_window"]

        if cfg_actions:
            cfg_sha_before = _config_file_sha256(cfg_p)
            cfg = _load_config_at(cfg_p)
            policy = get_optimization_policy(cfg)
            for act in cfg_actions:
                kind = act["kind"]
                params = act["params"]
                if not allow_billing_escalation and act.get("auto_block_reason") in (
                    "billing_escalation",
                    "billing_unknown",
                ):
                    if actor == "agent_cli":
                        raise OptimizeAuthorityError(
                            f"[HUMAN_APPROVAL_REQUIRED] Action {act['id']} has billing guard "
                            f"({act.get('auto_block_reason')}); requires human confirmation."
                        )
                    skipped.append(act["id"])
                    continue

                op_path: list[str] | None = None
                op_scene = str(params.get("scene") or "").strip().lower()
                op_target = str(params.get("target_key") or params.get("from_target") or "").strip()

                if kind == "pin_fast_scene":
                    sc = str(params.get("scene") or "").strip().lower()
                    cand = str(params.get("candidate") or "").strip()
                    safe, bad = role_pool.filter_safe_pool_entries([cand], user_config=cfg)
                    if not safe or bad or not sc:
                        skipped.append(act["id"])
                        continue
                    op_path = ["routing_pins", sc]
                    b_ex, b_val = _get_path(cfg, op_path)
                    _set_path(cfg, op_path, True, cand)
                    a_ex, a_val = _get_path(cfg, op_path)
                elif kind == "raise_group_timeout":
                    gid = str(params.get("group_id") or "").strip()
                    mt = max(15, min(1800, int(params.get("min_timeout_sec") or 300)))
                    rgs = cfg.get("route_groups") if isinstance(cfg.get("route_groups"), dict) else {}
                    if gid not in rgs or not isinstance(rgs[gid], dict):
                        skipped.append(act["id"])
                        continue
                    op_path = ["route_groups", gid, "min_timeout_sec"]
                    b_ex, b_val = _get_path(cfg, op_path)
                    _set_path(cfg, op_path, True, mt)
                    a_ex, a_val = _get_path(cfg, op_path)
                elif kind == "raise_scene_timeout":
                    sc = str(params.get("scene") or "").strip().lower()
                    to_sec = max(15, min(1800, int(params.get("timeout_sec") or 300)))
                    if not sc:
                        skipped.append(act["id"])
                        continue
                    op_path = ["timeouts", "scenes", sc]
                    b_ex, b_val = _get_path(cfg, op_path)
                    _set_path(cfg, op_path, True, to_sec)
                    a_ex, a_val = _get_path(cfg, op_path)
                elif kind == "promote_healthy_backup":
                    rk = str(params.get("role") or "")
                    cand = str(params.get("candidate") or "").strip()
                    safe, bad = role_pool.filter_safe_pool_entries([cand], user_config=cfg)
                    if rk not in role_pool.ROLE_NAMES or not safe or bad:
                        skipped.append(act["id"])
                        continue
                    op_path = ["role_pool", rk]
                    b_ex, b_val = _get_path(cfg, op_path)
                    cur_list = list((cfg.get("role_pool") or {}).get(rk) or [])
                    new_list = [cand] + [x for x in cur_list if str(x).strip() != cand]
                    _set_path(cfg, op_path, True, new_list)
                    a_ex, a_val = _get_path(cfg, op_path)
                elif kind == "disable_legacy_demotion":
                    op_path = ["fallback", "quality_demotion"]
                    b_ex, b_val = _get_path(cfg, op_path)
                    _set_path(cfg, op_path, True, "off")
                    a_ex, a_val = _get_path(cfg, op_path)
                else:
                    skipped.append(act["id"])
                    continue

                applied.append(act["id"])
                recorded_ops.append(
                    {
                        "action_id": act["id"],
                        "action_kind": kind,
                        "scene": op_scene,
                        "target": op_target,
                        "path": op_path,
                        "before_exists": b_ex,
                        "before": b_val,
                        "after_exists": a_ex,
                        "after": a_val,
                    }
                )

            if recorded_ops:
                _, backup_path_str = save_config_with_backup(cfg, cfg_p, now=now_ts)
                cfg_sha_after = _config_file_sha256(cfg_p)
                tx_entry = _record_journal_mutation_locked(
                    kind="optimize_apply",
                    actor=actor,
                    surface=surface,
                    trigger_reason=trigger_reason or f"apply {len(recorded_ops)} action(s)",
                    cfg_p=cfg_p,
                    cfg_sha_before=cfg_sha_before,
                    cfg_sha_after=cfg_sha_after,
                    backup_path=backup_path_str,
                    ops=recorded_ops,
                    state_dir=eff_state,
                    now_ts=now_ts,
                    suppression_days=int(policy.get("suppression_days") or DEFAULT_SUPPRESSION_DAYS),
                    pending_notice=pending_notice,
                )

    for act in reset_actions:
        params = act["params"]
        tk = str(params.get("target_key") or "").strip()
        sc = str(params.get("scene") or "").strip()
        if not tk:
            skipped.append(act["id"])
            continue
        leak_blk, _ = routing_health.is_flagship_leak_blocked(tk, state_dir=eff_state, now=now_ts)
        if leak_blk:
            skipped.append(act["id"])
            continue
        routing_health.set_reset_watermark(tk, scene=sc or None, state_dir=eff_state, now=now_ts)
        try:
            routing_scores.reset_scores(
                tk,
                bucket=sc or None,
                preserve_leak_breaker=True,
                state_dir=eff_state,
                now=now_ts,
            )
        except Exception:
            pass
        applied.append(act["id"])

    return {
        "ok": True,
        "applied": applied,
        "skipped": skipped,
        "tx_id": tx_entry["tx_id"] if tx_entry else None,
        "ops": recorded_ops,
        "backup_path": backup_path_str,
    }


def record_pin_mutation_locked(
    *,
    scene: str,
    before_exists: bool,
    before_val: Any,
    after_exists: bool,
    after_val: Any,
    cfg_p: pathlib.Path,
    cfg_sha_before: str,
    cfg_sha_after: str,
    backup_path: str | None,
    actor: str = "web_ui",
    surface: str = "web_dashboard",
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
    suppression_days: int = DEFAULT_SUPPRESSION_DAYS,
) -> dict[str, Any]:
    """Journal a manual pin/unpin edit (caller MUST already hold ``config.json.lock``).

    Explicitly installs a suppression tombstone on human unpin so Auto-Optimizer
    cannot immediately re-pin the scene on the next turn.
    """
    now_ts = time.time() if now is None else float(now)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=cfg_p)
    op = {
        "action_id": f"pin:{scene}:{after_val or 'clear'}",
        "action_kind": "pin_fast_scene",
        "scene": scene,
        "target": "",
        "path": ["routing_pins", scene],
        "before_exists": before_exists,
        "before": before_val,
        "after_exists": after_exists,
        "after": after_val,
    }
    tx = _record_journal_mutation_locked(
        kind="routing_pin",
        actor=actor,
        surface=surface,
        trigger_reason=f"manual {'pin' if after_exists else 'unpin'} for {scene}",
        cfg_p=cfg_p,
        cfg_sha_before=cfg_sha_before,
        cfg_sha_after=cfg_sha_after,
        backup_path=backup_path,
        ops=[op],
        state_dir=eff_state,
        now_ts=now_ts,
        suppression_days=suppression_days,
        override_tombstone_reason="human_unpin" if not after_exists else "human_override",
    )
    if not after_exists and actor in ("web_ui", "human_cli"):
        routing_health.set_suppression_tombstone(
            "pin_fast_scene",
            scene=scene,
            target="",
            days=suppression_days,
            reason="human_unpin",
            tx_id=tx["tx_id"],
            state_dir=eff_state,
            now=now_ts,
        )
    return tx


# ---------------------------------------------------------------------------
# Out-of-Band Manual Edit Reconciliation (Read-Only + Locked Write)
# ---------------------------------------------------------------------------

def _find_manual_divergences(
    *,
    cfg: dict[str, Any],
    cfg_sha: str,
    cfg_hash: str,
    entries: list[dict[str, Any]],
    opt_state: dict[str, Any],
) -> dict[str, list[int]]:
    """Detect active ``auto`` ops diverged by an out-of-band external file edit."""
    last_sha = (opt_state.get("last_journal_sha_by_cfg") or {}).get(cfg_hash)
    if last_sha and last_sha == cfg_sha:
        return {}
    tx_status = opt_state.get("tx_status") if isinstance(opt_state.get("tx_status"), dict) else {}
    diverged: dict[str, list[int]] = {}
    for rec in entries[-50:]:
        if rec.get("actor") != "auto" or rec.get("kind") == "rollback":
            continue
        tx_id = str(rec.get("tx_id") or "")
        st_row = tx_status.get(tx_id) or {"status": "applied", "op_states": {}}
        if st_row.get("status") not in ("applied", "partial_rollback"):
            continue
        op_states = st_row.get("op_states") or {}
        for idx, op in enumerate(rec.get("ops") or []):
            if op_states.get(str(idx), "applied") != "applied":
                continue
            cur_ex, cur_val = _get_path(cfg, _path_tuple(op))
            if cur_ex != bool(op.get("after_exists")) or cur_val != op.get("after"):
                diverged.setdefault(tx_id, []).append(idx)
    return diverged


def reconcile_manual_edits_locked(
    *,
    cfg_p: pathlib.Path,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> int:
    """Persist manual-edit supersession + tombstones (caller MUST hold ``config.json.lock``)."""
    now_ts = time.time() if now is None else float(now)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=cfg_p)
    cfg_hash = _config_path_hash(cfg_p)
    cfg = _load_config_at(cfg_p)
    cfg_sha = _config_file_sha256(cfg_p)
    policy = get_optimization_policy(cfg)
    entries = _read_journal_entries(state_dir=eff_state, config_path=cfg_p, cfg_hash=cfg_hash)
    entries_by_id = {str(e.get("tx_id") or ""): e for e in entries}

    tombstones_to_add: list[tuple[str, str, str, str]] = []
    st_path = eff_state / OPT_STATE_FILENAME
    st_lock = eff_state / OPT_STATE_LOCK_FILENAME
    with platform_io.file_lock(st_lock):
        st = _load_opt_state_raw(st_path)
        diverged = _find_manual_divergences(
            cfg=cfg, cfg_sha=cfg_sha, cfg_hash=cfg_hash, entries=entries, opt_state=st
        )
        if not diverged:
            return 0
        tx_status = st["tx_status"]
        for tx_id, idxs in diverged.items():
            rec = entries_by_id.get(tx_id)
            if not rec:
                continue
            row = dict(tx_status.get(tx_id) or {"status": "applied", "op_states": {}})
            op_states = dict(row.get("op_states") or {})
            ops = rec.get("ops") or []
            for idx in idxs:
                op_states[str(idx)] = "superseded_by_manual_edit"
                ak, sc, tk = _op_tombstone_target(ops[idx])
                if ak:
                    tombstones_to_add.append((ak, sc, tk, tx_id))
            all_st = [op_states.get(str(i), "applied") for i in range(len(ops))]
            row["op_states"] = op_states
            row["status"] = (
                "superseded_by_manual_edit"
                if all(s != "applied" for s in all_st)
                else row.get("status", "applied")
            )
            row["updated_at"] = now_ts
            tx_status[tx_id] = row
        st["last_journal_sha_by_cfg"][cfg_hash] = cfg_sha
        _save_opt_state_raw(st_path, st)

    days = int(policy.get("suppression_days") or DEFAULT_SUPPRESSION_DAYS)
    for ak, sc, tk, tx_id in tombstones_to_add:
        routing_health.set_suppression_tombstone(
            ak,
            scene=sc,
            target=tk,
            days=days,
            reason="manual_config_edit",
            tx_id=tx_id,
            state_dir=eff_state,
            now=now_ts,
        )
    return len(tombstones_to_add)


# ---------------------------------------------------------------------------
# 3-Way Key-Level Conflict-Safe Rollback
# ---------------------------------------------------------------------------

def rollback_optimization(
    tx_id: str,
    *,
    strategy: str = "fail_closed",
    actor: str = "web_ui",
    surface: str = "web_dashboard",
    depth: int = 0,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Surgical key-level 3-way conflict-safe rollback of a journal transaction."""
    clean_id = str(tx_id or "").strip()
    if not clean_id:
        return {"ok": False, "error": "missing_tx_id", "status_code": 400}
    strat = str(strategy or "fail_closed").strip().lower()
    if strat not in ("fail_closed", "keep_current", "force"):
        return {"ok": False, "error": "invalid_strategy", "status_code": 400}

    assert_mutation_allowed(
        actor=actor,
        depth=depth,
        requires_human=(strat == "force"),
        action_label=f"rollback --strategy={strat}",
    )

    now_ts = time.time() if now is None else float(now)
    cfg_p = _resolve_config_path(config_path)
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=config_path)
    cfg_hash = _config_path_hash(cfg_p)

    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        entries = _read_journal_entries(state_dir=eff_state, config_path=cfg_p, cfg_hash=cfg_hash)
        target_tx = next((e for e in entries if e.get("tx_id") == clean_id), None)
        if target_tx is None:
            return {"ok": False, "error": "tx_not_found", "status_code": 404, "tx_id": clean_id}
        if target_tx.get("kind") == "rollback":
            return {"ok": False, "error": "cannot_rollback_rollback", "status_code": 409, "tx_id": clean_id}

        st_path = eff_state / OPT_STATE_FILENAME
        st_lock = eff_state / OPT_STATE_LOCK_FILENAME
        with platform_io.file_lock(st_lock):
            st = _load_opt_state_raw(st_path)
            tx_row = dict((st.get("tx_status") or {}).get(clean_id) or {"status": "applied", "op_states": {}})
        if tx_row.get("status") == "rolled_back":
            return {"ok": False, "error": "already_rolled_back", "status_code": 409, "tx_id": clean_id}

        cfg = _load_config_at(cfg_p)
        cfg_sha_before = _config_file_sha256(cfg_p)
        policy = get_optimization_policy(cfg)
        op_states = dict(tx_row.get("op_states") or {})

        clean_ops: list[tuple[int, dict[str, Any]]] = []
        already_ops: list[tuple[int, dict[str, Any]]] = []
        conflicts: list[tuple[int, dict[str, Any], dict[str, Any]]] = []

        for idx, op in enumerate(target_tx.get("ops") or []):
            if op_states.get(str(idx)) == "rolled_back":
                already_ops.append((idx, op))
                continue
            path = _path_tuple(op)
            cur_ex, cur_val = _get_path(cfg, path)
            bef_ex, bef_val = bool(op.get("before_exists")), op.get("before")
            aft_ex, aft_val = bool(op.get("after_exists")), op.get("after")

            if cur_ex == bef_ex and cur_val == bef_val:
                already_ops.append((idx, op))
            elif cur_ex == aft_ex and cur_val == aft_val:
                clean_ops.append((idx, op))
            else:
                conflicts.append(
                    (
                        idx,
                        op,
                        {
                            "index": idx,
                            "action_id": op.get("action_id"),
                            "path": list(path),
                            "path_str": ".".join(path),
                            "original_exists": bef_ex,
                            "original": bef_val,
                            "auto_applied_exists": aft_ex,
                            "auto_applied": aft_val,
                            "current_exists": cur_ex,
                            "current": cur_val,
                        },
                    )
                )

        if conflicts and strat == "fail_closed":
            return {
                "ok": False,
                "conflict": True,
                "error": "rollback_conflict",
                "status_code": 409,
                "tx_id": clean_id,
                "clean_ops": [
                    {"index": i, "action_id": o.get("action_id"), "path": o.get("path")} for i, o in clean_ops
                ],
                "conflicts": [c for _, _, c in conflicts],
            }

        if strat == "keep_current" and not clean_ops:
            if conflicts:
                return {
                    "ok": False,
                    "conflict": True,
                    "error": "no_clean_ops_to_rollback",
                    "status_code": 409,
                    "tx_id": clean_id,
                    "conflicts": [c for _, _, c in conflicts],
                }
            # Everything already matches original -> reconcile state idempotently & still honor human rollback tombstone
            with platform_io.file_lock(st_lock):
                st = _load_opt_state_raw(st_path)
                row = dict(st["tx_status"].get(clean_id) or {"op_states": {}})
                row["status"] = "rolled_back"
                row["op_states"] = {str(i): "rolled_back" for i in range(len(target_tx.get("ops") or []))}
                row["updated_at"] = now_ts
                st["tx_status"][clean_id] = row
                _save_opt_state_raw(st_path, st)
            if target_tx.get("actor") == "auto":
                days = int(policy.get("suppression_days") or DEFAULT_SUPPRESSION_DAYS)
                for _, op in already_ops:
                    ak, sc, tk = _op_tombstone_target(op)
                    if ak:
                        routing_health.set_suppression_tombstone(
                            ak,
                            scene=sc,
                            target=tk,
                            days=days,
                            reason="human_rollback",
                            tx_id=clean_id,
                            state_dir=eff_state,
                            now=now_ts,
                        )
            return {
                "ok": True,
                "tx_id": clean_id,
                "rollback_tx_id": None,
                "reverted_count": 0,
                "skipped_conflicts": [],
                "status": "rolled_back",
            }

        to_revert: list[tuple[int, dict[str, Any]]] = list(clean_ops)
        skipped_conflicts: list[dict[str, Any]] = []
        forced_paths: set[tuple[str, ...]] = set()
        if strat == "force":
            for idx, op, _c in conflicts:
                to_revert.append((idx, op))
                forced_paths.add(_path_tuple(op))
        else:
            skipped_conflicts = [c for _, _, c in conflicts]

        inverse_ops: list[dict[str, Any]] = []
        reverted_indices: set[int] = set()
        for idx, op in to_revert:
            path = _path_tuple(op)
            cur_ex, cur_val = _get_path(cfg, path)
            bef_ex, bef_val = bool(op.get("before_exists")), op.get("before")
            _set_path(cfg, path, bef_ex, bef_val)
            reverted_indices.add(idx)
            inverse_ops.append(
                {
                    "action_id": f"rollback:{op.get('action_id')}",
                    "action_kind": op.get("action_kind"),
                    "scene": op.get("scene"),
                    "target": op.get("target"),
                    "path": list(path),
                    "before_exists": cur_ex,
                    "before": cur_val,
                    "after_exists": bef_ex,
                    "after": bef_val,
                }
            )

        backup_path_str: str | None = None
        rollback_tx_id: str | None = None
        if inverse_ops:
            _, backup_path_str = save_config_with_backup(cfg, cfg_p, now=now_ts)
            cfg_sha_after = _config_file_sha256(cfg_p)
            rb_entry = _record_journal_mutation_locked(
                kind="rollback",
                actor=actor,
                surface=surface,
                trigger_reason=f"rollback {clean_id} ({strat})",
                cfg_p=cfg_p,
                cfg_sha_before=cfg_sha_before,
                cfg_sha_after=cfg_sha_after,
                backup_path=backup_path_str,
                ops=inverse_ops,
                rollback_of=clean_id,
                state_dir=eff_state,
                now_ts=now_ts,
                suppression_days=int(policy.get("suppression_days") or DEFAULT_SUPPRESSION_DAYS),
            )
            rollback_tx_id = rb_entry["tx_id"]

        # Update original tx status + supersede overwritten newer txs on force rollback
        new_status = "rolled_back" if not skipped_conflicts else "partial_rollback"
        with platform_io.file_lock(st_lock):
            st = _load_opt_state_raw(st_path)
            row = dict(st["tx_status"].get(clean_id) or {"op_states": {}})
            new_op_states = dict(row.get("op_states") or {})
            for idx, _ in already_ops:
                new_op_states[str(idx)] = "rolled_back"
            for idx in reverted_indices:
                new_op_states[str(idx)] = "rolled_back"
            row["op_states"] = new_op_states
            row["status"] = new_status
            row["rollback_tx_id"] = rollback_tx_id
            row["updated_at"] = now_ts
            st["tx_status"][clean_id] = row

            if forced_paths and rollback_tx_id:
                for other in entries:
                    oid = str(other.get("tx_id") or "")
                    if not oid or oid in (clean_id, rollback_tx_id) or other.get("kind") == "rollback":
                        continue
                    if float(other.get("ts") or 0.0) < float(target_tx.get("ts") or 0.0):
                        continue
                    ost = dict(st["tx_status"].get(oid) or {"status": "applied", "op_states": {}})
                    if ost.get("status") not in ("applied", "partial_rollback"):
                        continue
                    o_ops = dict(ost.get("op_states") or {})
                    hit = False
                    for oi, oop in enumerate(other.get("ops") or []):
                        if o_ops.get(str(oi), "applied") == "applied" and _path_tuple(oop) in forced_paths:
                            o_ops[str(oi)] = "superseded_by_rollback"
                            hit = True
                    if hit:
                        all_o = [o_ops.get(str(i), "applied") for i in range(len(other.get("ops") or []))]
                        ost["op_states"] = o_ops
                        if all(s != "applied" for s in all_o):
                            ost["status"] = "superseded_by_rollback"
                        ost["superseded_by"] = rollback_tx_id
                        ost["updated_at"] = now_ts
                        st["tx_status"][oid] = ost
            _save_opt_state_raw(st_path, st)

        # Install suppression tombstones for rolled-back/conflicted/already-reverted auto ops (step 3 in lock order)
        if target_tx.get("actor") == "auto":
            days = int(policy.get("suppression_days") or DEFAULT_SUPPRESSION_DAYS)
            tomb_ops = [op for _, op in to_revert] + [op for _, op in already_ops] + [op for _, op, _ in conflicts]
            for op in tomb_ops:
                ak, sc, tk = _op_tombstone_target(op)
                if ak:
                    routing_health.set_suppression_tombstone(
                        ak,
                        scene=sc,
                        target=tk,
                        days=days,
                        reason="human_rollback",
                        tx_id=clean_id,
                        state_dir=eff_state,
                        now=now_ts,
                    )

    return {
        "ok": True,
        "tx_id": clean_id,
        "rollback_tx_id": rollback_tx_id,
        "reverted_count": len(reverted_indices),
        "skipped_conflicts": skipped_conflicts,
        "status": new_status,
        "backup_path": backup_path_str,
    }


# ---------------------------------------------------------------------------
# Read-Only History Query, Ack, Dismiss & Post-Run Auto/Notify Hook
# ---------------------------------------------------------------------------

def get_optimization_history(
    *,
    limit: int = 30,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """100% read-only history & banner summary for Web UI, snapshot, and CLI."""
    now_ts = time.time() if now is None else float(now)
    cfg_p = _resolve_config_path(config_path)
    cfg = _load_config_at(cfg_p)
    cfg_sha = _config_file_sha256(cfg_p)
    cfg_hash = _config_path_hash(cfg_p)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=cfg_p)

    entries = _read_journal_entries(state_dir=eff_state, config_path=cfg_p, cfg_hash=cfg_hash)
    opt_state = _load_opt_state_raw(eff_state / OPT_STATE_FILENAME)
    tombstones = routing_health.get_suppression_tombstones(state_dir=eff_state, now=now_ts)
    diverged = _find_manual_divergences(
        cfg=cfg, cfg_sha=cfg_sha, cfg_hash=cfg_hash, entries=entries, opt_state=opt_state
    )
    tx_status = opt_state.get("tx_status") if isinstance(opt_state.get("tx_status"), dict) else {}
    last_seen = float(opt_state.get("last_seen_auto_ts") or 0.0)

    enriched: list[dict[str, Any]] = []
    unacked_auto: list[dict[str, Any]] = []

    for rec in reversed(entries):
        tid = str(rec.get("tx_id") or "")
        row_st = dict(tx_status.get(tid) or {"status": "applied", "op_states": {}})
        op_states = dict(row_st.get("op_states") or {})
        ops = list(rec.get("ops") or [])
        for idx in diverged.get(tid, []):
            op_states[str(idx)] = "superseded_by_manual_edit"

        overall = str(row_st.get("status") or "applied")
        if tid in diverged and overall == "applied":
            all_st = [op_states.get(str(i), "applied") for i in range(len(ops))]
            if all(s != "applied" for s in all_st):
                overall = "superseded_by_manual_edit"

        can_rollback = False
        if rec.get("kind") != "rollback" and overall != "rolled_back":
            for idx, op in enumerate(ops):
                if op_states.get(str(idx)) == "rolled_back":
                    continue
                cur_ex, cur_val = _get_path(cfg, _path_tuple(op))
                if cur_ex != bool(op.get("before_exists")) or cur_val != op.get("before"):
                    can_rollback = True
                    break

        item = {
            "tx_id": tid,
            "ts": rec.get("ts"),
            "ts_iso": rec.get("ts_iso"),
            "kind": rec.get("kind"),
            "actor": rec.get("actor"),
            "surface": rec.get("surface"),
            "trigger_reason": rec.get("trigger_reason") or "",
            "rollback_of": rec.get("rollback_of"),
            "rollback_tx_id": row_st.get("rollback_tx_id"),
            "superseded_by": row_st.get("superseded_by"),
            "status": overall,
            "can_rollback": can_rollback,
            "ops": [
                {
                    **op,
                    "op_status": op_states.get(str(i), "applied"),
                }
                for i, op in enumerate(ops)
            ],
        }
        enriched.append(item)
        if (
            rec.get("actor") == "auto"
            and rec.get("kind") != "rollback"
            and overall in ("applied", "partial_rollback")
            and float(rec.get("ts") or 0.0) > last_seen
        ):
            unacked_auto.append(item)

    cap = max(1, min(200, int(limit)))
    return {
        "ok": True,
        "items": enriched[:cap],
        "total": len(enriched),
        "unacked_auto_count": len(unacked_auto),
        "latest_unacked_auto": unacked_auto[0] if unacked_auto else None,
        "policy": get_optimization_policy(cfg),
        "active_tombstones": sorted(tombstones.values(), key=lambda x: str(x.get("key") or "")),
    }


def ack_auto_optimizations(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Mark Web UI auto-optimization banner as seen."""
    now_ts = time.time() if now is None else float(now)
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=config_path)
    st_path = eff_state / OPT_STATE_FILENAME
    st_lock = eff_state / OPT_STATE_LOCK_FILENAME
    with platform_io.file_lock(st_lock):
        st = _load_opt_state_raw(st_path)
        st["last_seen_auto_ts"] = max(float(st.get("last_seen_auto_ts") or 0.0), now_ts)
        _save_opt_state_raw(st_path, st)
    return {"ok": True, "last_seen_auto_ts": now_ts}


def dismiss_notify_hint(
    action_key: str,
    *,
    days: int = 7,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Mute ``notify`` receipt nudges for ``action_key`` (``target|scene`` or ``*``)."""
    now_ts = time.time() if now is None else float(now)
    ttl_days = max(1, min(90, int(days)))
    until = now_ts + ttl_days * 86_400.0
    key = str(action_key or "*").strip() or "*"
    eff_state = _effective_state_dir(state_dir=state_dir, config_path=config_path)
    st_path = eff_state / OPT_STATE_FILENAME
    st_lock = eff_state / OPT_STATE_LOCK_FILENAME
    with platform_io.file_lock(st_lock):
        st = _load_opt_state_raw(st_path)
        row = dict(st["notify_throttle"].get(key) or {})
        row["dismissed_until"] = until
        row["dismissed_until_iso"] = _utc_iso(until)
        st["notify_throttle"][key] = row
        _save_opt_state_raw(st_path, st)
    return {"ok": True, "key": key, "dismissed_until": until}


def _format_auto_notice(ops: list[dict[str, Any]], tx_id: str, lang: str) -> str:
    first = ops[0] if ops else {}
    kind = str(first.get("action_kind") or "")
    sc = str(first.get("scene") or "")
    after = first.get("after")
    if lang == "zh":
        if kind == "pin_fast_scene":
            return f"✨ 已自动固定 {sc}→{after}（offload optimize --rollback {tx_id} 可撤销）"
        return f"✨ 已自动优化 {sc or 'routing'}（offload optimize --rollback {tx_id} 可撤销）"
    if kind == "pin_fast_scene":
        return f"✨ auto-pinned {sc}→{after} ('offload optimize --rollback {tx_id}' to undo)"
    return f"✨ auto-optimized {sc or 'routing'} ('offload optimize --rollback {tx_id}' to undo)"


def _format_notify_notice(scene: str, timeout_pct: float, lang: str) -> str:
    pct = int(round(timeout_pct))
    if lang == "zh":
        return f"⚠ {scene} 超时 {pct}%，运行 'offload optimize --plan' 可固定快备选"
    return f"⚠ {scene} timeout {pct}%; run 'offload optimize --plan' to pin fast backup"


def maybe_post_run_optimize_and_notice(
    *,
    scenes: Sequence[str],
    cwd: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    lang: str | None = None,
    gray: bool = False,
    config_error: bool = False,
    consume_notice: bool = True,
    tail_slot_occupied: bool = False,
    now: float | None = None,
) -> str | None:
    """Fail-open post-run optimization trigger and single-line ``⚡ AO:`` tail notice.

    Never writes to stdout/stderr and never raises (wraps entire body in try/except).
    """
    try:
        if gray or config_error:
            return None
        clean_scenes = [str(s or "").strip().lower().split("@", 1)[0] for s in scenes if str(s or "").strip()]
        if not clean_scenes:
            return None

        now_ts = time.time() if now is None else float(now)
        resolved_lang = i18n.resolve_lang(lang)
        cfg_p = _resolve_config_path(config_path)
        cfg = _load_config_at(cfg_p)
        policy = get_optimization_policy(cfg)
        mode = policy["mode"]
        if mode == "off":
            return None

        eff_state = _effective_state_dir(state_dir=state_dir, config_path=cfg_p)
        st_path = eff_state / OPT_STATE_FILENAME
        st_lock = eff_state / OPT_STATE_LOCK_FILENAME

        # 1. Check any unconsumed one-shot auto notice first
        if consume_notice and not tail_slot_occupied:
            with platform_io.file_lock(st_lock):
                st = _load_opt_state_raw(st_path)
                pn = st.get("pending_notice")
                if isinstance(pn, dict) and not pn.get("notified"):
                    pn["notified"] = True
                    pn["notified_at"] = now_ts
                    st["pending_notice"] = pn
                    _save_opt_state_raw(st_path, st)
                    return str(pn.get(f"text_{resolved_lang}") or pn.get("text_en") or "") or None

        # 2. Fast SLO check for the just-finished scene(s)
        pools = {r: role_pool.get_role_pool(r, cfg) for r in role_pool.ROLE_NAMES}
        slo_rows = routing_slos.compute_slo_rows(user_config=cfg, pools=pools, state_dir=eff_state, now=now_ts)
        min_samples = int(policy["min_samples"])
        to_thresh = float(policy["timeout_rate_threshold"])

        triggered_rows = [
            r
            for r in slo_rows
            if r.get("in_active_pool")
            and r.get("is_primary")
            and str(r.get("scene") or "") in clean_scenes
            and int(r.get("runs") or 0) >= min_samples
            and (
                (float(r.get("timeout_rate_pct") or 0.0) / 100.0) >= to_thresh
                or r.get("contract_fit") == "unschedulable_for_mcp_sync"
            )
            and r.get("status") != "blocked"
        ]
        if not triggered_rows:
            return None

        if mode == "auto":
            with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
                reconcile_manual_edits_locked(cfg_p=cfg_p, state_dir=eff_state, now=now_ts)
                plan = compute_optimize_plan(cwd=cwd, state_dir=eff_state, config_path=cfg_p, now=now_ts)
                # Filter to strictly auto-eligible actions for the triggered scene(s)
                trig_scenes = {str(r.get("scene") or "") for r in triggered_rows}
                eligible = [
                    a
                    for a in plan.get("actions") or []
                    if a.get("auto_eligible")
                    and a.get("kind") in AUTO_ALLOWED_KINDS
                    and str((a.get("params") or {}).get("scene") or "") in trig_scenes
                ]
                if not eligible:
                    return None
                # Prefer pin_fast_scene over raise timeout if both exist for the same scene
                chosen: list[dict[str, Any]] = []
                pinned_scenes: set[str] = set()
                for a in eligible:
                    if a["kind"] == "pin_fast_scene":
                        chosen.append(a)
                        pinned_scenes.add(str((a.get("params") or {}).get("scene") or ""))
                for a in eligible:
                    if a["kind"] != "pin_fast_scene":
                        sc = str((a.get("params") or {}).get("scene") or "")
                        if sc not in pinned_scenes:
                            chosen.append(a)
                if not chosen:
                    return None

                first_r = triggered_rows[0]
                reason = (
                    f"{first_r.get('scene')} active_timeout_rate={first_r.get('timeout_rate_pct', 0)}% "
                    f"(N={first_r.get('runs', 0)}, contract={first_r.get('contract_fit')})"
                )
                res = apply_optimize_plan(
                    [a["id"] for a in chosen],
                    expected_plan_hash=plan["plan_hash"],
                    cwd=cwd,
                    state_dir=eff_state,
                    config_path=cfg_p,
                    now=now_ts,
                    actor="auto",
                    surface="auto_hook",
                    trigger_reason=reason,
                    allow_billing_escalation=False,
                )
                tx_id = res.get("tx_id")
                ops = res.get("ops") or []
                if not tx_id or not ops:
                    return None
                text_en = _format_auto_notice(ops, tx_id, "en")
                text_zh = _format_auto_notice(ops, tx_id, "zh")
                consumed_now = bool(consume_notice and not tail_slot_occupied)
                with platform_io.file_lock(st_lock):
                    st = _load_opt_state_raw(st_path)
                    st["pending_notice"] = {
                        "tx_id": tx_id,
                        "text_en": text_en,
                        "text_zh": text_zh,
                        "created_at": now_ts,
                        "notified": consumed_now,
                        "notified_at": now_ts if consumed_now else None,
                    }
                    _save_opt_state_raw(st_path, st)
                return (text_zh if resolved_lang == "zh" else text_en) if consumed_now else None

        # mode == "notify"
        if tail_slot_occupied or not consume_notice:
            return None
        plan = compute_optimize_plan(cwd=cwd, state_dir=eff_state, config_path=cfg_p, slo_rows=slo_rows, now=now_ts)
        trig_scenes = {str(r.get("scene") or "") for r in triggered_rows}
        actionable = [
            a
            for a in plan.get("actions") or []
            if a.get("kind") != "reset_slo_window"
            and a.get("auto_block_reason") != "suppressed_by_tombstone"
            and str((a.get("params") or {}).get("scene") or "") in trig_scenes
        ]
        if not actionable:
            return None

        top_r = triggered_rows[0]
        tk = str(top_r.get("target_key") or "")
        sc = str(top_r.get("scene") or "")
        throttle_key = f"{tk}|{sc}"
        cooldown_sec = float(policy["notify_cooldown_hours"]) * 3600.0

        with platform_io.file_lock(st_lock):
            st = _load_opt_state_raw(st_path)
            wild = st["notify_throttle"].get("*") or {}
            if float(wild.get("dismissed_until") or 0.0) > now_ts:
                return None
            row = dict(st["notify_throttle"].get(throttle_key) or {})
            if float(row.get("dismissed_until") or 0.0) > now_ts:
                return None
            if (now_ts - float(row.get("last_notified_at") or 0.0)) < cooldown_sec:
                return None
            row["last_notified_at"] = now_ts
            st["notify_throttle"][throttle_key] = row
            _save_opt_state_raw(st_path, st)

        return _format_notify_notice(sc, float(top_r.get("timeout_rate_pct") or 0.0), resolved_lang)
    except Exception:
        return None
