#!/usr/bin/env python3
"""Fail-closed Configuration Workbench helpers for v3.0.0 Web UI (#309).

Strict leaf module (`LEAF_MODULES` compliant: never imports `runner`, `jobs`,
`council`, `mcp_server`, `ui`, or `offload`).
"""

from __future__ import annotations

import os
import pathlib
import re
from typing import Any

import acp_client
import api_client
import backends
import budget
import guard_policy
import platform_io
import role_pool
import routing_optimizer
import ui_control

VALID_API_PROVIDERS = frozenset({"openai", "anthropic", "gemini", "ollama"})
VALID_BILLING_MODES = frozenset({"api", "subscription", "free"})
# Strictly pure-HTTP tool-less backend allowed in remote Playground (zero local CLI spawning)
REMOTE_TOOLLESS_PLAYGROUND_BACKENDS = frozenset({"api"})

_ENV_VAR_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

DEFAULT_REPEAT_FAIL_THRESHOLD = 3
DEFAULT_ZERO_PROGRESS_THRESHOLD = 4
DEFAULT_OUTAGE_COOLDOWN_SEC = 120.0
DEFAULT_RATE_LIMIT_COOLDOWN_SEC = 30.0
DEFAULT_BUDGET_WARN_RATIO = 0.8


def _safe_float(val: Any, default: float | None = None) -> float | None:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        raise ValueError("boolean not allowed for numeric field")
    return float(val)


def _safe_int(val: Any, default: int | None = None) -> int | None:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        raise ValueError("boolean not allowed for integer field")
    if isinstance(val, float) and not val.is_integer():
        raise ValueError("integer required")
    return int(val)


def _validate_glob_list(raw: Any, *, field_name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{field_name} must be a list of glob strings")
    if len(raw) > 64:
        raise ValueError(f"{field_name} cannot exceed 64 entries")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"{field_name} entries must be strings")
        s = item.strip()
        if not s:
            continue
        if len(s) > 200 or _CTRL_CHARS_RE.search(s):
            raise ValueError(f"invalid glob entry in {field_name}: {s!r}")
        if hasattr(guard_policy, "_compile_glob"):
            guard_policy._compile_glob(s)
        if s not in seen:
            seen.add(s)
            cleaned.append(s)
    return cleaned


def collect_workbench_config(
    *,
    config_path: str | pathlib.Path | None = None,
    policy_path: str | pathlib.Path | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Collect sanitized configuration state for the v3.0.0 Web UI Workbench."""
    env_map = env if env is not None else os.environ
    cfg = ui_control._load_config_at(config_path)
    b_sec = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}

    # 1) API backend config (env-only secret indicator; never returns secret value)
    api_raw = b_sec.get("api") if isinstance(b_sec.get("api"), dict) else {}
    provider = str(api_raw.get("provider") or "openai").strip().lower()
    if provider not in VALID_API_PROVIDERS:
        provider = "openai"
    default_env = api_client.DEFAULT_API_KEY_ENVS.get(provider, "OPENAI_API_KEY")
    api_key_env = str(api_raw.get("api_key_env") or ("" if provider == "ollama" else default_env)).strip()
    api_key_env_set = bool(
        (api_key_env and str(env_map.get(api_key_env) or "").strip())
        or str(env_map.get("OFFLOAD_API_KEY") or "").strip()
    )

    # 2) ACP backend config (aligned with acp_client.py:216 & backends.py:791 -> agent, worker_model, fast_model)
    acp_raw = b_sec.get("acp") if isinstance(b_sec.get("acp"), dict) else {}
    acp_reg = acp_client.load_acp_registry(user_config=cfg)
    acp_agents: list[dict[str, Any]] = []
    for aid, adef in sorted(acp_reg.items()):
        if not isinstance(adef, dict):
            continue
        acp_agents.append(
            {
                "id": str(aid),
                "name": str(adef.get("name") or aid),
                "model_control": str(adef.get("model_control") or "none"),
            }
        )

    # 3) Custom backend status (strictly read-only in Web UI — CLI-only RCE boundary)
    custom_raw = b_sec.get("custom") if isinstance(b_sec.get("custom"), dict) else {}
    has_env_custom = bool(str(env_map.get("OFFLOAD_CUSTOM_CMD") or "").strip())
    has_cfg_custom = bool(str(custom_raw.get("cmd") or "").strip())
    custom_source = "env" if has_env_custom else ("config" if has_cfg_custom else "none")

    # 4) Multi-workspace guard_policy.json
    gp_loaded = guard_policy.load_guard_policy(policy_path)
    gp_path = str(guard_policy.resolve_policy_path(policy_path))
    ws_rows: list[dict[str, Any]] = []
    for wsp, rule in sorted((gp_loaded.get("workspaces") or {}).items()):
        if not isinstance(rule, dict):
            continue
        ws_rows.append(
            {
                "path": str(wsp),
                "profile": str(rule.get("profile") or "balanced"),
                "dispatch_mode": str(rule.get("dispatch_mode") or "external"),
                "allow_frontier_subagent": bool(rule.get("allow_frontier_subagent", False)),
                "exempt_read_globs": list(rule.get("exempt_read_globs") or []),
                "exempt_edit_globs": list(rule.get("exempt_edit_globs") or []),
            }
        )
    def_rule = gp_loaded.get("default") if isinstance(gp_loaded.get("default"), dict) else {}

    # 5) Runtime guardrails (stall_guard, fallback cooldowns, budget caps)
    stall_raw = cfg.get("stall_guard") if isinstance(cfg.get("stall_guard"), dict) else {}
    fb_raw = cfg.get("fallback") if isinstance(cfg.get("fallback"), dict) else {}
    bud_raw = cfg.get("budget") if isinstance(cfg.get("budget"), dict) else {}
    bud_env_overrides = {
        k: bool(str(env_map.get(env_name) or "").strip())
        for k, env_name in (
            ("daily_usd", "AGENT_OFFLOAD_DAILY_BUDGET_USD"),
            ("session_usd", "AGENT_OFFLOAD_SESSION_BUDGET_USD"),
            ("daily_tokens", "AGENT_OFFLOAD_DAILY_TOKEN_CAP"),
            ("session_tokens", "AGENT_OFFLOAD_SESSION_TOKEN_CAP"),
            ("warn_ratio", "AGENT_OFFLOAD_BUDGET_WARN_RATIO"),
        )
    }

    return {
        "ok": True,
        "backends_config": {
            "api": {
                "provider": provider,
                "base_url": str(api_raw.get("base_url") or ""),
                "api_key_env": api_key_env,
                "api_key_env_set": api_key_env_set,
                "worker_model": str(api_raw.get("worker_model") or ""),
                "fast_model": str(api_raw.get("fast_model") or ""),
                "billing": str(api_raw.get("billing") or "api"),
            },
            "acp": {
                "agent": str(acp_raw.get("agent") or ""),
                "worker_model": str(acp_raw.get("worker_model") or ""),
                "fast_model": str(acp_raw.get("fast_model") or ""),
                "agents": acp_agents,
            },
            "custom": {
                "configured": has_env_custom or has_cfg_custom,
                "source": custom_source,
                "cli_only_edit": True,
            },
            "ro_guard_tiers": dict(backends.READ_ONLY_GUARD_TIERS),
        },
        "guard_policy": {
            "path": gp_path,
            "valid_profiles": list(guard_policy.VALID_PROFILES),
            "valid_dispatch_modes": list(guard_policy.VALID_DISPATCH_MODES),
            "default": {
                "profile": str(def_rule.get("profile") or "balanced"),
                "dispatch_mode": str(def_rule.get("dispatch_mode") or "external"),
                "allow_frontier_subagent": bool(def_rule.get("allow_frontier_subagent", False)),
                "exempt_read_globs": list(def_rule.get("exempt_read_globs") or []),
                "exempt_edit_globs": list(def_rule.get("exempt_edit_globs") or []),
            },
            "workspaces": ws_rows,
        },
        "guardrails_config": {
            "stall_guard": {
                "repeat_fail_threshold": int(
                    stall_raw.get("repeat_fail_threshold")
                    if stall_raw.get("repeat_fail_threshold") is not None
                    else DEFAULT_REPEAT_FAIL_THRESHOLD
                ),
                "zero_progress_threshold": int(
                    stall_raw.get("zero_progress_threshold")
                    if stall_raw.get("zero_progress_threshold") is not None
                    else DEFAULT_ZERO_PROGRESS_THRESHOLD
                ),
            },
            "fallback": {
                "outage_cooldown_sec": float(
                    fb_raw.get("outage_cooldown_sec")
                    if fb_raw.get("outage_cooldown_sec") is not None
                    else DEFAULT_OUTAGE_COOLDOWN_SEC
                ),
                "rate_limit_cooldown_sec": float(
                    fb_raw.get("rate_limit_cooldown_sec")
                    if fb_raw.get("rate_limit_cooldown_sec") is not None
                    else DEFAULT_RATE_LIMIT_COOLDOWN_SEC
                ),
                "quality_demotion": str(fb_raw.get("quality_demotion") or "warn"),
            },
            "budget": {
                "daily_usd": bud_raw.get("daily_usd"),
                "session_usd": bud_raw.get("session_usd"),
                "daily_tokens": bud_raw.get("daily_tokens"),
                "session_tokens": bud_raw.get("session_tokens"),
                "warn_ratio": float(
                    bud_raw.get("warn_ratio") if bud_raw.get("warn_ratio") is not None else DEFAULT_BUDGET_WARN_RATIO
                ),
                "env_overrides": bud_env_overrides,
            },
        },
    }


def update_backend_config_from_ui(
    backend: str,
    payload: dict[str, Any],
    *,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Validate and atomically update `backends.api` or `backends.acp` in config.json (Tier L1)."""
    bname = str(backend or "").strip().lower()
    if bname == "custom":
        raise PermissionError("cli_only_mutation")
    if bname not in ("api", "acp"):
        raise ValueError("backend must be 'api' or 'acp'")
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        cfg = ui_control._load_config_at(cfg_p)
        forbidden = ui_control._effective_forbidden_models(cfg)
        b_sec = dict(cfg.get("backends") or {}) if isinstance(cfg.get("backends"), dict) else {}

        if bname == "api":
            if "api_key" in payload and payload.get("api_key"):
                raise ValueError("raw_api_key_forbidden: use api_key_env (env var name) instead of raw secrets")
            provider = str(payload.get("provider") or "openai").strip().lower()
            if provider not in VALID_API_PROVIDERS:
                raise ValueError(f"Unsupported API provider: {provider!r}")
            raw_base = str(payload.get("base_url") or "").strip()
            base_url = api_client._validate_base_url(raw_base) if raw_base else ""
            raw_env = str(payload.get("api_key_env") or "").strip()
            if raw_env:
                if not _ENV_VAR_NAME_RE.match(raw_env):
                    raise ValueError(
                        "api_key_env must be a valid uppercase env var name (e.g. OPENAI_API_KEY), never a raw key"
                    )
            elif provider != "ollama":
                raw_env = api_client.DEFAULT_API_KEY_ENVS.get(provider, "OPENAI_API_KEY")

            worker_m = str(payload.get("worker_model") or "").strip()
            fast_m = str(payload.get("fast_model") or "").strip()
            for label, mval in (("worker_model", worker_m), ("fast_model", fast_m)):
                if mval:
                    if len(mval) > 128 or _CTRL_CHARS_RE.search(mval):
                        raise ValueError(f"Invalid {label}")
                    hit, _rule = backends.is_forbidden_model(mval, forbidden)
                    if hit:
                        raise ValueError(f"Forbidden flagship model in {label}: {mval}")
            billing = str(payload.get("billing") or "api").strip().lower()
            if billing not in VALID_BILLING_MODES:
                raise ValueError(f"Invalid billing mode: {billing!r}")

            cur = dict(b_sec.get("api") or {}) if isinstance(b_sec.get("api"), dict) else {}
            cur.pop("api_key", None)  # ensure plaintext key never persists
            cur["provider"] = provider
            if base_url:
                cur["base_url"] = base_url
            else:
                cur.pop("base_url", None)
            if raw_env:
                cur["api_key_env"] = raw_env
            else:
                cur.pop("api_key_env", None)
            if worker_m:
                cur["worker_model"] = worker_m
            else:
                cur.pop("worker_model", None)
            if fast_m:
                cur["fast_model"] = fast_m
            else:
                cur.pop("fast_model", None)
            cur["billing"] = billing
            b_sec["api"] = cur
            cfg["backends"] = b_sec
            routing_optimizer.save_config_with_backup(cfg, cfg_p)
            return {"ok": True, "backend": "api", "config": cur}

        # bname == "acp"
        reg = acp_client.load_acp_registry(user_config=cfg)
        agent_id = str(payload.get("agent") or "").strip()
        if agent_id and agent_id not in reg:
            raise ValueError(f"Unknown ACP agent: {agent_id!r}")
        worker_m = str(payload.get("worker_model") or "").strip()
        fast_m = str(payload.get("fast_model") or "").strip()
        for label, mval in (("worker_model", worker_m), ("fast_model", fast_m)):
            if mval:
                if len(mval) > 128 or _CTRL_CHARS_RE.search(mval):
                    raise ValueError(f"Invalid {label}")
                hit, _rule = backends.is_forbidden_model(mval, forbidden)
                if hit:
                    raise ValueError(f"Forbidden flagship model in {label}: {mval}")
        cur = dict(b_sec.get("acp") or {}) if isinstance(b_sec.get("acp"), dict) else {}
        if agent_id:
            cur["agent"] = agent_id
        else:
            cur.pop("agent", None)
        if worker_m:
            cur["worker_model"] = worker_m
        else:
            cur.pop("worker_model", None)
        if fast_m:
            cur["fast_model"] = fast_m
        else:
            cur.pop("fast_model", None)
        b_sec["acp"] = cur
        cfg["backends"] = b_sec
        routing_optimizer.save_config_with_backup(cfg, cfg_p)
        return {"ok": True, "backend": "acp", "config": cur}


def update_guard_policy_from_ui(
    payload: dict[str, Any],
    *,
    policy_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Validate and atomically update default or per-workspace guard_policy.json (Tier L1)."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    scope = str(payload.get("scope") or "default").strip().lower()
    if scope not in ("default", "workspace"):
        raise ValueError("scope must be 'default' or 'workspace'")
    ws_path: str | None = None
    if scope == "workspace":
        raw_ws = str(payload.get("workspace_path") or "").strip()
        if not raw_ws or _CTRL_CHARS_RE.search(raw_ws):
            raise ValueError("workspace_path is required")
        p = pathlib.Path(raw_ws).expanduser()
        if not p.exists() or not p.is_dir():
            raise ValueError(f"workspace_path must be an existing directory: {raw_ws}")
        ws_path = str(p.resolve())

    profile = payload.get("profile")
    if profile is not None:
        p_str = str(profile).strip().lower()
        if p_str not in guard_policy.VALID_PROFILES:
            raise ValueError(f"Invalid profile: {profile!r}")
        profile = p_str

    dispatch_mode = payload.get("dispatch_mode")
    if dispatch_mode is not None:
        d_str = str(dispatch_mode).strip().lower()
        if d_str not in guard_policy.VALID_DISPATCH_MODES:
            raise ValueError(f"Invalid dispatch_mode: {dispatch_mode!r}")
        dispatch_mode = d_str

    allow_frontier = payload.get("allow_frontier_subagent")
    if allow_frontier is not None and not isinstance(allow_frontier, bool):
        raise ValueError("allow_frontier_subagent must be a boolean")

    read_globs = (
        _validate_glob_list(payload.get("exempt_read_globs"), field_name="exempt_read_globs")
        if "exempt_read_globs" in payload
        else None
    )
    edit_globs = (
        _validate_glob_list(payload.get("exempt_edit_globs"), field_name="exempt_edit_globs")
        if "exempt_edit_globs" in payload
        else None
    )

    res = guard_policy.set_workspace_policy(
        workspace=ws_path,
        profile=profile,
        exempt_read_globs=read_globs,
        exempt_edit_globs=edit_globs,
        allow_frontier_subagent=allow_frontier,
        dispatch_mode=dispatch_mode,
        is_default=(scope == "default"),
        policy_path=policy_path,
    )
    return {"ok": True, **res}


def clear_guard_policy_from_ui(
    workspace_path: str,
    *,
    policy_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Remove a per-workspace entry from guard_policy.json (refuses deleting default)."""
    raw_ws = str(workspace_path or "").strip()
    if not raw_ws or raw_ws.lower() == "default":
        raise ValueError("workspace_path is required and cannot be 'default'")
    res = guard_policy.clear_workspace_policy(workspace=raw_ws, is_default=False, policy_path=policy_path)
    return {"ok": True, **res}


def update_guardrails_config_from_ui(
    payload: dict[str, Any],
    *,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Validate and atomically persist stall_guard, fallback cooldowns, and budget caps (Tier L1)."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    stall_in = payload.get("stall_guard")
    fb_in = payload.get("fallback")
    bud_in = payload.get("budget")
    if stall_in is None and fb_in is None and bud_in is None:
        raise ValueError("Provide stall_guard, fallback, or budget section")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        cfg = ui_control._load_config_at(cfg_p)

        if stall_in is not None:
            if not isinstance(stall_in, dict):
                raise ValueError("stall_guard must be an object")
            cur_s = dict(cfg.get("stall_guard") or {}) if isinstance(cfg.get("stall_guard"), dict) else {}
            if "repeat_fail_threshold" in stall_in:
                v = _safe_int(stall_in.get("repeat_fail_threshold"))
                if v is None or not (0 <= v <= 10):
                    raise ValueError("repeat_fail_threshold must be an integer 0..10")
                cur_s["repeat_fail_threshold"] = v
            if "zero_progress_threshold" in stall_in:
                v = _safe_int(stall_in.get("zero_progress_threshold"))
                if v is None or not (0 <= v <= 20):
                    raise ValueError("zero_progress_threshold must be an integer 0..20")
                cur_s["zero_progress_threshold"] = v
            cfg["stall_guard"] = cur_s

        if fb_in is not None:
            if not isinstance(fb_in, dict):
                raise ValueError("fallback must be an object")
            cur_f = dict(cfg.get("fallback") or {}) if isinstance(cfg.get("fallback"), dict) else {}
            if "outage_cooldown_sec" in fb_in:
                v = _safe_float(fb_in.get("outage_cooldown_sec"))
                if v is None or not (5.0 <= v <= 3600.0):
                    raise ValueError("outage_cooldown_sec must be between 5 and 3600")
                cur_f["outage_cooldown_sec"] = round(v, 2)
            if "rate_limit_cooldown_sec" in fb_in:
                v = _safe_float(fb_in.get("rate_limit_cooldown_sec"))
                if v is None or not (5.0 <= v <= 3600.0):
                    raise ValueError("rate_limit_cooldown_sec must be between 5 and 3600")
                cur_f["rate_limit_cooldown_sec"] = round(v, 2)
            cfg["fallback"] = cur_f

        if bud_in is not None:
            if not isinstance(bud_in, dict):
                raise ValueError("budget must be an object")
            cur_b = dict(cfg.get("budget") or {}) if isinstance(cfg.get("budget"), dict) else {}
            for key in ("daily_usd", "session_usd"):
                if key in bud_in:
                    val = _safe_float(bud_in.get(key))
                    if val is None:
                        cur_b.pop(key, None)
                    else:
                        if not (0.01 <= val <= 10000.0):
                            raise ValueError(f"{key} must be null or between 0.01 and 10000")
                        cur_b[key] = round(val, 4)
            for key in ("daily_tokens", "session_tokens"):
                if key in bud_in:
                    val_i = _safe_int(bud_in.get(key))
                    if val_i is None:
                        cur_b.pop(key, None)
                    else:
                        if not (1000 <= val_i <= 1_000_000_000):
                            raise ValueError(f"{key} must be null or between 1000 and 1000000000")
                        cur_b[key] = val_i
            if "warn_ratio" in bud_in:
                wr = _safe_float(bud_in.get("warn_ratio"))
                if wr is None or not (0.1 <= wr <= 0.99):
                    raise ValueError("warn_ratio must be between 0.1 and 0.99")
                cur_b["warn_ratio"] = round(wr, 3)
            cfg["budget"] = cur_b

        routing_optimizer.save_config_with_backup(cfg, cfg_p)
    return {
        "ok": True,
        "guardrails_config": collect_workbench_config(config_path=cfg_p)["guardrails_config"],
    }


def _collect_bound_cheap_targets(cfg: dict[str, Any], forbidden: list[str]) -> set[str]:
    """Collect the exact set of user-configured safe cheap targets eligible for Playground A/B."""
    allowed: set[str] = set()
    for role_name in ("worker", "fast", "review_pool"):
        for entry in role_pool.get_role_pool(role_name, cfg, forbidden=forbidden):
            if entry.get("group_id"):
                allowed.add(f"group:{entry['group_id']}")
            elif entry.get("backend") and entry.get("model"):
                allowed.add(f"{entry['backend']}:{entry['model']}")
    b_sec = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}
    for bname, bcfg in b_sec.items():
        if not isinstance(bcfg, dict) or bname == "custom":
            continue
        for k in ("worker_model", "fast_model", "model"):
            m = str(bcfg.get(k) or "").strip()
            if m:
                hit, _ = backends.is_forbidden_model(m, forbidden)
                if not hit:
                    allowed.add(f"{bname}:{m}")
    for gid, gdef in role_pool.get_route_groups(cfg).items():
        if gdef.get("may_route_to_flagship") is True:
            continue
        allowed.add(f"group:{gid}")
    return allowed


def validate_playground_request(
    targets: Any,
    prompt: Any,
    *,
    access_context: str = "local",
    config_path: str | pathlib.Path | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Validate Playground A/B request fail-closed (bound cheap targets; remote toolless only)."""
    if not isinstance(targets, list) or not (1 <= len(targets) <= 2):
        raise ValueError("targets must be a list of 1 or 2 bound cheap worker targets")
    clean_prompt = str(prompt or "").strip()
    if not (1 <= len(clean_prompt) <= 1000):
        raise ValueError("prompt must be 1..1000 characters")

    cfg = ui_control._load_config_at(config_path)
    forbidden = ui_control._effective_forbidden_models(cfg)
    bound_allowed = _collect_bound_cheap_targets(cfg, forbidden)
    rgs = role_pool.get_route_groups(cfg)

    resolved: list[dict[str, Any]] = []
    for raw_t in targets:
        t_str = str(raw_t or "").strip()
        if not t_str or len(t_str) > 160:
            raise ValueError(f"Invalid target: {t_str!r}")
        if t_str not in bound_allowed:
            raise ValueError(f"Target is not bound in your configured cheap pools/backends: {t_str}")
        gdef: dict[str, Any] | None = None
        if t_str.startswith("group:"):
            gid = t_str[len("group:") :].strip()
            gdef = rgs.get(gid)
            if not gdef:
                raise ValueError(f"Unknown route group: {t_str}")
            if gdef.get("may_route_to_flagship") is True:
                raise ValueError(f"Blocked flagship route group: {t_str}")
            bname = str(gdef["backend"]).strip()
            model = str(gdef["model"]).strip()
            billing = str(gdef.get("billing") or "api")
        else:
            if ":" not in t_str:
                raise ValueError(f"Target must be 'backend:model' or 'group:<id>': {t_str}")
            bname, _, model = t_str.partition(":")
            bname, model = bname.strip(), model.strip()
            bcfg = (cfg.get("backends") or {}).get(bname) if isinstance(cfg.get("backends"), dict) else {}
            billing = str((bcfg or {}).get("billing") or "api")

        if bname == "custom":
            raise ValueError("custom backend is forbidden in Playground")
        if bname not in set(backends.KNOWN_BACKENDS):
            raise ValueError(f"Unsupported backend for Playground: {bname}")
        hit, _rule = backends.is_forbidden_model(model, forbidden)
        if hit:
            raise ValueError(f"Forbidden flagship model: {model}")
        if access_context == "remote" and bname not in REMOTE_TOOLLESS_PLAYGROUND_BACKENDS:
            raise PermissionError(
                f"remote_privilege_locked: backend '{bname}' is not allowed in remote Playground (remote requires pure tool-less 'api' backend)"
            )
        resolved.append(
            {
                "target": t_str,
                "backend": bname,
                "model": model,
                "billing": billing,
                "route_group_def": gdef,
            }
        )
    return resolved, clean_prompt
