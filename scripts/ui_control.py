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
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(cfg_p, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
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
    with platform_io.file_lock(cfg_p.with_suffix(".lock")):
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
    with platform_io.file_lock(cfg_p.with_suffix(".lock")):
        cfg = _load_config_at(config_path)
        fb_sec = dict(cfg.get("fallback") or {}) if isinstance(cfg.get("fallback"), dict) else {}
        fb_sec["quality_demotion"] = quality_demotion
        cfg["fallback"] = fb_sec
        _save_config_at(cfg, config_path)
    return {"ok": True, "routing_prefs": {"quality_demotion": quality_demotion}}


class OptimizePlanStaleError(RuntimeError):
    """Raised when POST /api/optimize/apply receives a stale plan_hash."""


def _candidate_id_str(cand: dict[str, Any]) -> str:
    if cand.get("group_id"):
        return f"group:{cand['group_id']}"
    return f"{cand.get('backend', '')}:{cand.get('model', '')}"


def _config_file_sha256(config_path: str | pathlib.Path | None = None) -> str:
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    if not cfg_p.is_file():
        return hashlib.sha256(b"{}").hexdigest()
    try:
        return hashlib.sha256(cfg_p.read_bytes()).hexdigest()
    except OSError:
        return hashlib.sha256(b"{}").hexdigest()


def _save_config_with_backup(cfg: dict[str, Any], config_path: str | pathlib.Path | None = None) -> pathlib.Path:
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    if cfg_p.is_file():
        try:
            bak = cfg_p.with_suffix(".json.bak")
            _atomic_write_text(bak, cfg_p.read_text(encoding="utf-8"), private=True)
        except OSError:
            pass
    return _save_config_at(cfg, cfg_p)


def update_routing_pin_from_ui(
    scene: str,
    candidate: str | None = None,
    *,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Set or clear a scene-scoped `routing_pins.<scene>` entry safely."""
    clean_sc = str(scene or "").strip().lower().split("@", 1)[0]
    if not clean_sc or len(clean_sc) > 64:
        raise ValueError("invalid scene name")
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(cfg_p.with_suffix(".lock")):
        cfg = _load_config_at(config_path)
        pins = dict(cfg.get("routing_pins") or {}) if isinstance(cfg.get("routing_pins"), dict) else {}
        cand_str = str(candidate or "").strip()
        if not cand_str:
            pins.pop(clean_sc, None)
        else:
            forbidden = _effective_forbidden_models(cfg)
            safe, skipped = role_pool.filter_safe_pool_entries([cand_str], forbidden=forbidden, user_config=cfg)
            if not safe or skipped:
                raise ValueError(f"blocked or invalid pin candidate: {cand_str}")
            pins[clean_sc] = cand_str
        if pins:
            cfg["routing_pins"] = pins
        else:
            cfg.pop("routing_pins", None)
        _save_config_with_backup(cfg, config_path)
    return {"ok": True, "scene": clean_sc, "pin": str(candidate or "").strip(), "routing_pins": pins}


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
    now: float | None = None,
) -> dict[str, Any]:
    """Compute a deterministic, previewable Diagnose & Fix plan (pure read-only, zero side effects)."""
    cfg = _load_config_at(config_path)
    cfg_sha = _config_file_sha256(config_path)
    # Match ui_snapshot.py pool resolution (built-in flagship guardrails) so Primary/Backup never diverge!
    pools = {r: role_pool.get_role_pool(r, cfg) for r in role_pool.ROLE_NAMES}
    rgs = role_pool.get_route_groups(cfg)
    pins = role_pool.get_routing_pins(cfg)
    rows = (
        list(slo_rows)
        if slo_rows is not None
        else routing_slos.compute_slo_rows(user_config=cfg, pools=pools, state_dir=state_dir, now=now)
    )

    slo_by_key: dict[tuple[str, str], dict[str, Any]] = {
        (str(r.get("target_key") or ""), str(r.get("scene") or "")): r for r in rows
    }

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
        leak_blk, _ = routing_health.is_flagship_leak_blocked(tk, backend=bname, base_url=burl, state_dir=state_dir, now=now)
        if leak_blk:
            return False, None
        in_cd, _, _ = routing_health.is_in_cooldown(tk, state_dir=state_dir, now=now)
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

        best_backup: dict[str, Any] | None = None
        best_backup_row: dict[str, Any] | None = None
        for cand in pool_entries:
            ctk = role_pool.candidate_target_key(cand)
            if ctk == tk:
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

        if st == "timeout_starved":
            if best_backup is not None:
                cid = _candidate_id_str(best_backup)
                _add_action(
                    {
                        "id": f"pin:{sc}:{cid}",
                        "kind": "pin_fast_scene",
                        "title_key": "opt.act.pinFastScene",
                        "params": {"scene": sc, "candidate": cid, "target_key": tk},
                        "before": f"{tk} @ {sc} ({r.get('timeout_rate_pct', 0)}% timeout)",
                        "after": f"routing_pins.{sc} = {cid}",
                        "recommended": True,
                    }
                )
            if eff_budget < 300:
                if r.get("is_group") and r.get("group_id") in rgs:
                    gid = str(r["group_id"])
                    _add_action(
                        {
                            "id": f"timeout_group:{gid}:300",
                            "kind": "raise_group_timeout",
                            "title_key": "opt.act.raiseGroupTimeout",
                            "params": {"group_id": gid, "min_timeout_sec": 300, "scene": sc, "target_key": tk},
                            "before": f"route_groups.{gid}.min_timeout_sec = {eff_budget}s",
                            "after": f"route_groups.{gid}.min_timeout_sec = 300s (CLI/async)",
                            "recommended": best_backup is None,
                        }
                    )
                else:
                    _add_action(
                        {
                            "id": f"timeout_scene:{sc}:300",
                            "kind": "raise_scene_timeout",
                            "title_key": "opt.act.raiseSceneTimeout",
                            "params": {"scene": sc, "timeout_sec": 300, "target_key": tk},
                            "before": f"timeouts.scenes.{sc} = {eff_budget}s",
                            "after": f"timeouts.scenes.{sc} = 300s (CLI/async)",
                            "recommended": best_backup is None,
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
                }
            )
        elif st in ("defect_prone", "flaky_transport"):
            if best_backup is not None:
                cid = _candidate_id_str(best_backup)
                if best_backup_row and best_backup_row.get("status") == "healthy":
                    _add_action(
                        {
                            "id": f"promote:{role_key}:{cid}",
                            "kind": "promote_healthy_backup",
                            "title_key": "opt.act.promoteBackup",
                            "params": {"role": role_key, "candidate": cid, "from_target": tk},
                            "before": f"{role_key} primary: {tk} ({st})",
                            "after": f"{role_key} primary: {cid}",
                            "recommended": True,
                        }
                    )
                else:
                    _add_action(
                        {
                            "id": f"pin:{sc}:{cid}",
                            "kind": "pin_fast_scene",
                            "title_key": "opt.act.pinFastScene",
                            "params": {"scene": sc, "candidate": cid, "target_key": tk},
                            "before": f"{tk} @ {sc} ({st})",
                            "after": f"routing_pins.{sc} = {cid}",
                            "recommended": True,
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
        "actions": actions,
        "advisories": advisories,
        "recommended_count": sum(1 for a in actions if a.get("recommended")),
        "routing_pins": {k: _candidate_id_str(v) for k, v in pins.items()},
    }


def apply_optimize_plan(
    action_ids: list[str],
    *,
    expected_plan_hash: str,
    cwd: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Fail-closed apply of user-selected Diagnose & Fix actions with optimistic plan_hash locking."""
    if not expected_plan_hash or not isinstance(expected_plan_hash, str):
        raise ValueError("expected_plan_hash is required")
    if not isinstance(action_ids, list) or not all(isinstance(x, str) for x in action_ids):
        raise ValueError("action_ids must be a list of strings")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    applied: list[str] = []
    skipped: list[str] = []
    reset_actions: list[dict[str, Any]] = []

    # Hold one lock across fresh plan recompute, hash verify, mutation, and save (zero TOCTOU race).
    with platform_io.file_lock(cfg_p.with_suffix(".lock")):
        fresh = compute_optimize_plan(cwd=cwd, state_dir=state_dir, config_path=config_path, now=now)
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
            cfg = _load_config_at(config_path)
            for act in cfg_actions:
                kind = act["kind"]
                params = act["params"]
                if kind == "pin_fast_scene":
                    sc = str(params.get("scene") or "").strip().lower()
                    cand = str(params.get("candidate") or "").strip()
                    safe, bad = role_pool.filter_safe_pool_entries([cand], user_config=cfg)
                    if not safe or bad:
                        skipped.append(act["id"])
                        continue
                    pins = dict(cfg.get("routing_pins") or {}) if isinstance(cfg.get("routing_pins"), dict) else {}
                    pins[sc] = cand
                    cfg["routing_pins"] = pins
                    applied.append(act["id"])
                elif kind == "raise_group_timeout":
                    gid = str(params.get("group_id") or "").strip()
                    mt = max(15, min(1800, int(params.get("min_timeout_sec") or 300)))
                    rgs = dict(cfg.get("route_groups") or {}) if isinstance(cfg.get("route_groups"), dict) else {}
                    if gid in rgs and isinstance(rgs[gid], dict):
                        gcopy = dict(rgs[gid])
                        gcopy["min_timeout_sec"] = mt
                        rgs[gid] = gcopy
                        cfg["route_groups"] = rgs
                        applied.append(act["id"])
                    else:
                        skipped.append(act["id"])
                elif kind == "raise_scene_timeout":
                    sc = str(params.get("scene") or "").strip().lower()
                    to_sec = max(15, min(1800, int(params.get("timeout_sec") or 300)))
                    tcfg = dict(cfg.get("timeouts") or {}) if isinstance(cfg.get("timeouts"), dict) else {}
                    smap = dict(tcfg.get("scenes") or {}) if isinstance(tcfg.get("scenes"), dict) else {}
                    smap[sc] = to_sec
                    tcfg["scenes"] = smap
                    cfg["timeouts"] = tcfg
                    applied.append(act["id"])
                elif kind == "promote_healthy_backup":
                    rk = str(params.get("role") or "")
                    cand = str(params.get("candidate") or "").strip()
                    safe, bad = role_pool.filter_safe_pool_entries([cand], user_config=cfg)
                    if rk not in role_pool.ROLE_NAMES or not safe or bad:
                        skipped.append(act["id"])
                        continue
                    rp = dict(cfg.get("role_pool") or {}) if isinstance(cfg.get("role_pool"), dict) else {}
                    cur_list = list(rp.get(rk) or [])
                    new_list = [cand] + [x for x in cur_list if str(x).strip() != cand]
                    rp[rk] = new_list
                    cfg["role_pool"] = rp
                    applied.append(act["id"])
                elif kind == "disable_legacy_demotion":
                    fb = dict(cfg.get("fallback") or {}) if isinstance(cfg.get("fallback"), dict) else {}
                    fb["quality_demotion"] = "off"
                    cfg["fallback"] = fb
                    applied.append(act["id"])
                else:
                    skipped.append(act["id"])
            _save_config_with_backup(cfg, config_path)

    for act in reset_actions:
        params = act["params"]
        tk = str(params.get("target_key") or "").strip()
        sc = str(params.get("scene") or "").strip()
        if not tk:
            skipped.append(act["id"])
            continue
        leak_blk, _ = routing_health.is_flagship_leak_blocked(tk, state_dir=state_dir, now=now)
        if leak_blk:
            skipped.append(act["id"])
            continue
        reset_slo_window_from_ui(target_key=tk, scene=sc or None, state_dir=state_dir, now=now)
        applied.append(act["id"])

    return {"ok": True, "applied": applied, "skipped": skipped}


