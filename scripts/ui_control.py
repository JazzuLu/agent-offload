#!/usr/bin/env python3
"""Fail-closed local Web UI control-plane mutations (pools, smoke probe, feedback, prefs).

Strict leaf module (`LEAF_MODULES` compliant: never imports `jobs`, `runner`, `ui`, or `offload`).
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import secrets
from typing import Any

import audit
import backends
import catalog
import platform_io
import role_pool
import routing_health
import routing_optimizer
import routing_scores
import routing_slos

DEFAULT_UI_PORT = 8765
DEFAULT_UI_AUTO_START = True
DEFAULT_UI_IDLE_SHUTDOWN_MIN = 0  # 0 = always-on until user stops or turns off

def _atomic_write_text(path: pathlib.Path, content: str, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    tmp.write_text(content, encoding="utf-8")
    if private and os.name == "posix":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, path)




def get_ui_prefs(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read local dashboard preferences from user config (default: auto_start=True, always-on)."""
    cfg = config if isinstance(config, dict) else backends.load_user_config()
    raw = cfg.get("ui") if isinstance(cfg, dict) else None
    ui_cfg = raw if isinstance(raw, dict) else {}
    auto_start = ui_cfg.get("auto_start")
    if not isinstance(auto_start, bool):
        auto_start = DEFAULT_UI_AUTO_START
    idle_min = ui_cfg.get("idle_shutdown_min")
    try:
        idle_val = int(idle_min) if idle_min is not None and not isinstance(idle_min, bool) else DEFAULT_UI_IDLE_SHUTDOWN_MIN
    except (TypeError, ValueError):
        idle_val = DEFAULT_UI_IDLE_SHUTDOWN_MIN
    idle_val = max(0, min(1440, idle_val))
    port_raw = ui_cfg.get("port")
    try:
        port_val = int(port_raw) if port_raw is not None and not isinstance(port_raw, bool) else DEFAULT_UI_PORT
    except (TypeError, ValueError):
        port_val = DEFAULT_UI_PORT
    if not (1024 <= port_val <= 65535):
        port_val = DEFAULT_UI_PORT
    return {
        "auto_start": auto_start,
        "idle_shutdown_min": idle_val,
        "port": port_val,
        "host": "127.0.0.1",
    }


def update_ui_prefs(
    *,
    auto_start: bool | None = None,
    idle_shutdown_min: int | None = None,
    port: int | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Atomically persist `ui` preferences in user config.json."""
    if auto_start is not None and not isinstance(auto_start, bool):
        raise ValueError("auto_start must be a boolean")
    if idle_shutdown_min is not None:
        if isinstance(idle_shutdown_min, bool) or not isinstance(idle_shutdown_min, int):
            raise ValueError("idle_shutdown_min must be an integer (0..1440)")
        if not (0 <= idle_shutdown_min <= 1440):
            raise ValueError("idle_shutdown_min must be between 0 and 1440")
    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            raise ValueError("port must be an integer between 1024 and 65535")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        data: dict[str, Any] = {}
        if cfg_p.is_file():
            try:
                loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        ui_sec = data.get("ui")
        if not isinstance(ui_sec, dict):
            ui_sec = {}
            data["ui"] = ui_sec
        if auto_start is not None:
            ui_sec["auto_start"] = auto_start
        if idle_shutdown_min is not None:
            ui_sec["idle_shutdown_min"] = idle_shutdown_min
        if port is not None:
            ui_sec["port"] = port
        _atomic_write_text(cfg_p, json.dumps(data, ensure_ascii=False, indent=2) + "\n", private=True)
    return {"ok": True, "ui": get_ui_prefs(data), "config_path": str(cfg_p)}




def _load_config_at(config_path: str | pathlib.Path | None = None) -> dict[str, Any]:
    """Read user config.json from an explicit path (test isolation) or default XDG path."""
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


def _save_config_at(cfg: dict[str, Any], config_path: str | pathlib.Path | None = None) -> pathlib.Path:
    """Atomically persist config.json (0600) to explicit path or default user config."""
    if config_path is None:
        return backends.save_user_config(cfg)
    cfg_p = pathlib.Path(config_path)
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(cfg_p, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", private=True)
    return cfg_p


def _effective_forbidden_models(
    cfg: dict[str, Any],
    *,
    config_path: str | pathlib.Path | None = None,
) -> tuple[str, ...]:
    """Combine built-in/env forbidden rules with cfg.forbidden_models (isolated when config_path is explicit)."""
    base = list(backends.DEFAULT_FORBIDDEN_MODELS) if config_path is not None else list(backends.get_forbidden_models())
    extra = [
        str(x).strip().lower()
        for x in (cfg.get("forbidden_models") or [])
        if isinstance(x, str) and x.strip()
    ]
    seen: set[str] = set()
    merged: list[str] = []
    for item in base + extra:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return tuple(merged)




def submit_ui_feedback(
    run_id: str,
    direction: str,
    *,
    target_key: str | None = None,
    scene: str | None = None,
    gray: bool | None = None,
    state_dir: pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Record explicit 👍/👎 user feedback from the local Web UI."""
    import job_store
    import routing_scores as _rs

    rid = str(run_id or "").strip()
    if not rid:
        raise ValueError("run_id is required")
    norm_dir = str(direction or "").strip().lower()
    if norm_dir not in ("up", "down"):
        raise ValueError("direction must be 'up' or 'down'")

    sdir = state_dir or job_store.STATE_DIR
    tk = str(target_key or "").strip()
    sc = str(scene or "").strip()
    is_gray = bool(gray) if gray is not None else False
    if not tk or not sc:
        audit_path = audit.resolve_audit_path(sdir)
        raw_events, _skipped = audit.read_audit_events(audit_path)
        for ev in reversed(raw_events):
            if str(ev.get("run_id") or "").strip() == rid:
                if not tk:
                    tk = _rs.make_target_key(
                        str(ev.get("backend") or ""),
                        str(ev.get("model") or ""),
                        group_id=ev.get("group_id"),
                    )
                if not sc:
                    sc = str(ev.get("scene") or "research").strip()
                if gray is None:
                    is_gray = bool(ev.get("is_gray", False))
                break
    if not tk or not sc:
        raise ValueError("run_id_not_found")
    cfg = _load_config_at(config_path)
    return _rs.record_feedback(
        rid,
        tk,
        sc,
        norm_dir,
        source="user",
        gray=is_gray,
        state_dir=sdir,
        user_config=cfg,
    )


def update_role_pool_from_ui(
    role: str,
    candidates: list[str],
    *,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Fail-closed update/reorder of a single role pool from the local Web UI."""
    norm_role = str(role or "").strip()
    if norm_role not in ("worker", "fast", "review_pool"):
        raise ValueError("role must be 'worker', 'fast', or 'review_pool'")
    if not isinstance(candidates, list):
        raise ValueError("candidates must be a list of strings")
    if len(candidates) > 12:
        raise ValueError("candidates cannot exceed 12 entries")

    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        if not isinstance(raw, str):
            raise ValueError("Every candidate must be a string")
        item = raw.strip()
        if not item or len(item) > 160:
            raise ValueError("Candidate must be a non-empty string (<= 160 chars)")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)

    if norm_role in ("worker", "fast") and not cleaned:
        raise ValueError(f"{norm_role} pool cannot be empty")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        cfg = _load_config_at(config_path)
        forbidden = _effective_forbidden_models(cfg)
        rgs = role_pool.get_route_groups(cfg)
        known_backends = set(backends.KNOWN_BACKENDS)

        # Preserve existing billing tags when reordering existing entries.
        existing_billing: dict[tuple[str, str], str] = {}
        for prev in role_pool.get_role_pool(norm_role, cfg, forbidden=forbidden):
            if prev.get("kind") != "route_group" and prev.get("billing"):
                existing_billing[(str(prev["backend"]), str(prev["model"]))] = str(prev["billing"])

        stored: list[Any] = []
        resolved_entries: list[dict[str, Any]] = []
        for item in cleaned:
            if item.startswith("group:"):
                gid = item[len("group:") :].strip()
                if not gid or gid not in rgs:
                    raise ValueError(f"Unknown route group: {item}")
                parsed = role_pool.parse_pool_spec([item], user_config=cfg)
                safe, skipped = role_pool.filter_safe_pool_entries(parsed, forbidden=forbidden, user_config=cfg)
                if not safe or skipped:
                    raise ValueError(f"Forbidden or blocked route group: {item}")
                stored.append(f"group:{gid}")
                resolved_entries.append(safe[0])
            else:
                if ":" not in item:
                    raise ValueError(f"Invalid candidate format (expected backend:model or group:<id>): {item}")
                bname, _, model = item.partition(":")
                bname = bname.strip()
                model = model.strip()
                if not bname or not model:
                    raise ValueError(f"Invalid candidate: {item}")
                if bname not in known_backends and not bname.startswith("plugin:"):
                    raise ValueError(f"Unknown backend: {bname}")
                hit, _rule = backends.is_forbidden_model(model, forbidden)
                if hit:
                    raise ValueError(f"Forbidden flagship model: {model}")
                ent_dict: dict[str, Any] = {"backend": bname, "model": model}
                prev_bill = existing_billing.get((bname, model))
                if prev_bill:
                    ent_dict["billing"] = prev_bill
                safe, skipped = role_pool.filter_safe_pool_entries([ent_dict], forbidden=forbidden, user_config=cfg)
                if not safe or skipped:
                    raise ValueError(f"Forbidden or invalid candidate: {item}")
                stored.append(ent_dict)
                resolved_entries.append(safe[0])

        rp_sec = dict(cfg.get("role_pool") or {}) if isinstance(cfg.get("role_pool"), dict) else {}
        rp_sec[norm_role] = stored
        cfg["role_pool"] = rp_sec

        if norm_role in ("worker", "fast") and resolved_entries:
            primary = resolved_entries[0]
            pb = str(primary["backend"])
            pm = str(primary["model"])
            tier_key = "worker_model" if norm_role == "worker" else "fast_model"
            b_sec = dict(cfg.get("backends") or {}) if isinstance(cfg.get("backends"), dict) else {}
            cur = dict(b_sec.get(pb) or {}) if isinstance(b_sec.get(pb), dict) else {}
            cur[tier_key] = pm
            b_sec[pb] = cur
            cfg["backends"] = b_sec
            if norm_role == "worker" and not str(cfg.get("default_backend") or "").strip():
                cfg["default_backend"] = pb

        _save_config_at(cfg, config_path)
        return {"ok": True, "role": norm_role, "pool": role_pool.get_role_pool(norm_role, cfg, forbidden=forbidden)}


def run_ui_smoke_probe(
    target: str,
    *,
    timeout: int = 12,
    config_path: str | pathlib.Path | None = None,
    smoke_probe_fn: Any = None,
) -> dict[str, Any]:
    """Run a bounded read-only smoke probe on a cheap model candidate or route group."""
    import setup_wizard as _sw

    raw = str(target or "").strip()
    if not raw or len(raw) > 160:
        raise ValueError("target is required")
    cfg = _load_config_at(config_path)
    forbidden = _effective_forbidden_models(cfg)

    if raw.startswith("group:"):
        gid = raw[len("group:") :].strip()
        rgs = role_pool.get_route_groups(cfg)
        gdef = rgs.get(gid)
        if not gdef:
            raise ValueError(f"Unknown route group: {raw}")
        if gdef.get("may_route_to_flagship") is True and not gdef.get("allow_flagship_route_group"):
            raise ValueError(f"Blocked flagship route group: {raw}")
        bname = str(gdef["backend"])
        model = str(gdef["model"])
    else:
        if ":" not in raw:
            raise ValueError("target must be 'backend:model' or 'group:<id>'")
        bname, _, model = raw.partition(":")
        bname = bname.strip()
        model = model.strip()
        if not bname or not model:
            raise ValueError("target must include both backend and model")

    if bname not in set(backends.KNOWN_BACKENDS):
        raise ValueError(f"Unsupported backend for smoke probe: {bname}")
    hit, _rule = backends.is_forbidden_model(model, forbidden)
    if hit:
        raise ValueError(f"Forbidden flagship model: {model}")

    try:
        t_sec = 12 if isinstance(timeout, bool) else min(max(int(timeout), 2), 20)
    except (TypeError, ValueError):
        t_sec = 12
    probe_fn = smoke_probe_fn or _sw._run_smoke_probe
    res = probe_fn(bname, model, timeout=t_sec)
    return {
        "ok": bool(res.get("ok")),
        "target": raw,
        "backend": bname,
        "model": str(res.get("model") or model),
        "duration_ms": res.get("duration_ms"),
        "reply": str(res.get("reply") or ""),
        "error": str(res.get("error") or ""),
    }


def discover_safe_pool_candidates(
    *,
    timeout: int = 8,
    config_path: str | pathlib.Path | None = None,
    scan_all_backends_fn: Any = None,
) -> dict[str, Any]:
    """Scan installed backends and return flagship-filtered safe candidates for pool binding."""
    cfg = _load_config_at(config_path)
    forbidden = _effective_forbidden_models(cfg)
    try:
        t_sec = 8 if isinstance(timeout, bool) else min(max(int(timeout), 2), 15)
    except (TypeError, ValueError):
        t_sec = 8
    scan_fn = scan_all_backends_fn or backends.scan_all_backends
    scans = scan_fn(timeout=t_sec)
    candidates: list[str] = []
    seen: set[str] = set()
    summary: list[dict[str, Any]] = []
    for item in scans if isinstance(scans, list) else []:
        if not isinstance(item, dict):
            continue
        bname = str(item.get("name") or "").strip()
        safe_models: list[str] = []
        for m in item.get("models") or []:
            ms = str(m or "").strip()
            if not ms:
                continue
            hit, _rule = backends.is_forbidden_model(ms, forbidden)
            if hit:
                continue
            cand = f"{bname}:{ms}"
            safe, skipped = role_pool.filter_safe_pool_entries([cand], forbidden=forbidden, user_config=cfg)
            if safe and not skipped:
                safe_models.append(ms)
                if cand not in seen:
                    seen.add(cand)
                    candidates.append(cand)
        summary.append(
            {
                "name": bname,
                "installed": bool(item.get("installed")),
                "auth_status": str(item.get("auth_status") or ""),
                "safe_models": safe_models,
                "scan_error": str(item.get("scan_error") or ""),
            }
        )
    return {"ok": True, "candidates": candidates, "backends": summary}


def update_routing_prefs(
    *,
    quality_demotion: str | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Atomically persist safe routing fallback preferences."""
    if quality_demotion not in ("off", "warn", "auto_same_tier"):
        raise ValueError("quality_demotion must be 'off', 'warn', or 'auto_same_tier'")
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        cfg = _load_config_at(config_path)
        fb_sec = dict(cfg.get("fallback") or {}) if isinstance(cfg.get("fallback"), dict) else {}
        fb_sec["quality_demotion"] = quality_demotion
        cfg["fallback"] = fb_sec
        _save_config_at(cfg, config_path)
    return {"ok": True, "routing_prefs": {"quality_demotion": quality_demotion}}


OptimizePlanStaleError = routing_optimizer.OptimizePlanStaleError
OptimizeAuthorityError = routing_optimizer.OptimizeAuthorityError


def _candidate_id_str(cand: dict[str, Any]) -> str:
    return routing_optimizer._candidate_id_str(cand)


def _config_file_sha256(config_path: str | pathlib.Path | None = None) -> str:
    return routing_optimizer._config_file_sha256(config_path)


def _save_config_with_backup(cfg: dict[str, Any], config_path: str | pathlib.Path | None = None) -> pathlib.Path:
    cfg_p, _ = routing_optimizer.save_config_with_backup(cfg, config_path)
    return cfg_p


def update_routing_pin_from_ui(
    scene: str,
    candidate: str | None = None,
    *,
    config_path: str | pathlib.Path | None = None,
    state_dir: str | pathlib.Path | None = None,
    cwd: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Set or clear a scene-scoped `routing_pins.<scene>` entry safely with journal & tombstone."""
    import scenes as _scenes

    clean_sc = str(scene or "").strip().lower().split("@", 1)[0]
    if not clean_sc or len(clean_sc) > 64:
        raise ValueError("invalid scene name")
    known_scenes = {str(k).strip().lower() for k in _scenes.load_all_scenes(cwd).keys()}
    cand_str = str(candidate or "").strip()
    if cand_str and clean_sc not in known_scenes:
        raise ValueError(f"unknown scene name: {clean_sc}")
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    tx_id: str | None = None
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        cfg_sha_before = routing_optimizer._config_file_sha256(cfg_p)
        cfg = _load_config_at(config_path)
        policy = routing_optimizer.get_optimization_policy(cfg)
        pins = dict(cfg.get("routing_pins") or {}) if isinstance(cfg.get("routing_pins"), dict) else {}
        before_exists = clean_sc in pins
        before_val = pins.get(clean_sc)
        if not cand_str and not before_exists and clean_sc not in known_scenes:
            raise ValueError(f"unknown scene name: {clean_sc}")
        if not cand_str:
            pins.pop(clean_sc, None)
            after_exists = False
            after_val = None
        else:
            forbidden = _effective_forbidden_models(cfg)
            safe, skipped = role_pool.filter_safe_pool_entries([cand_str], forbidden=forbidden, user_config=cfg)
            if not safe or skipped:
                raise ValueError(f"blocked or invalid pin candidate: {cand_str}")
            pins[clean_sc] = cand_str
            after_exists = True
            after_val = cand_str
        if pins:
            cfg["routing_pins"] = pins
        else:
            cfg.pop("routing_pins", None)
        _, bak = routing_optimizer.save_config_with_backup(cfg, cfg_p, now=now)
        cfg_sha_after = routing_optimizer._config_file_sha256(cfg_p)
        if before_exists != after_exists or before_val != after_val:
            tx = routing_optimizer.record_pin_mutation_locked(
                scene=clean_sc,
                before_exists=before_exists,
                before_val=before_val,
                after_exists=after_exists,
                after_val=after_val,
                cfg_p=cfg_p,
                cfg_sha_before=cfg_sha_before,
                cfg_sha_after=cfg_sha_after,
                backup_path=bak,
                actor="web_ui",
                surface="web_dashboard",
                state_dir=state_dir,
                now=now,
                suppression_days=int(policy.get("suppression_days") or routing_optimizer.DEFAULT_SUPPRESSION_DAYS),
            )
            tx_id = tx.get("tx_id")
    return {
        "ok": True,
        "scene": clean_sc,
        "pin": str(candidate or "").strip(),
        "routing_pins": pins,
        "tx_id": tx_id,
    }


def reset_slo_window_from_ui(
    *,
    target_key: str | None = None,
    scene: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Advance non-destructive SLO diagnostic reset watermark (preserves audit.jsonl & leak breakers)."""
    res = routing_health.set_reset_watermark(target_key, scene=scene, state_dir=state_dir, now=now)
    if target_key:
        try:
            routing_scores.reset_scores(
                target_key,
                bucket=scene or None,
                preserve_leak_breaker=True,
                state_dir=state_dir,
                now=now,
            )
        except Exception:
            pass
    else:
        try:
            routing_scores.reset_scores(None, preserve_leak_breaker=True, state_dir=state_dir, now=now)
        except Exception:
            pass
    return res


def compute_optimize_plan(
    *,
    cwd: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    slo_rows: list[dict[str, Any]] | None = None,
    anomalies: list[dict[str, Any]] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Delegate Diagnose & Fix plan computation to leaf SSOT ``routing_optimizer``."""
    return routing_optimizer.compute_optimize_plan(
        cwd=cwd,
        state_dir=state_dir,
        config_path=config_path,
        slo_rows=slo_rows,
        anomalies=anomalies,
        now=now,
    )


def apply_optimize_plan(
    action_ids: list[str],
    *,
    expected_plan_hash: str,
    cwd: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    allow_billing_escalation: bool = True,
    now: float | None = None,
) -> dict[str, Any]:
    """Delegate Web UI Diagnose & Fix apply to leaf SSOT ``routing_optimizer``."""
    return routing_optimizer.apply_optimize_plan(
        action_ids,
        expected_plan_hash=expected_plan_hash,
        cwd=cwd,
        state_dir=state_dir,
        config_path=config_path,
        now=now,
        actor="web_ui",
        surface="web_dashboard",
        allow_billing_escalation=bool(allow_billing_escalation),
    )


def get_optimization_history_from_ui(
    *,
    limit: int = 30,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    return routing_optimizer.get_optimization_history(
        limit=limit, state_dir=state_dir, config_path=config_path, now=now
    )


def rollback_optimization_from_ui(
    tx_id: str,
    *,
    strategy: str = "fail_closed",
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    return routing_optimizer.rollback_optimization(
        tx_id,
        strategy=strategy,
        actor="web_ui",
        surface="web_dashboard",
        state_dir=state_dir,
        config_path=config_path,
        now=now,
    )


def ack_auto_optimizations_from_ui(
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    return routing_optimizer.ack_auto_optimizations(state_dir=state_dir, config_path=config_path, now=now)


def update_optimization_policy_from_ui(
    *,
    mode: str | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    return routing_optimizer.set_optimization_policy(
        mode=mode, config_path=config_path, actor="web_ui", depth=0
    )


def clear_suppression_tombstone_from_ui(
    key: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    eff_state = routing_optimizer._effective_state_dir(state_dir=state_dir, config_path=config_path)
    return routing_health.clear_suppression_tombstone(key, state_dir=eff_state, now=now)


