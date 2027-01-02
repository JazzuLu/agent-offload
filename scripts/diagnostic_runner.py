#!/usr/bin/env python3
"""Keyless Kernel-brokered diagnostic probe runner for Spec 06 (#348).

Orchestration-layer module (sibling to `jobs.py` and `council.py`, NOT in `LEAF_MODULES`).
NEVER imported by `pre_tool_guard.py` (AST-enforced in `tests/test_architecture.py`).

Flow:
1. Resolve active installed+enabled `diagnostic.fingerprint` plugin (hot-plug aware).
2. Ephemeral Tier-2 RPC `plugin/probe_plan` -> validate hard Kernel safety caps.
3. Execute probes via AO's real configured transport (`api_client` or CLI `runner` /
   injectable `probe_executor`) with `probe=True` audit isolation (NEVER updates Beta
   scores or 4-channel SLO counters).
4. Ephemeral Tier-2 RPC `plugin/score_probe` -> persist to `fingerprint_store.py`.
"""

from __future__ import annotations

import os
import pathlib
import random
import re
import time
from typing import Any, Callable

import api_client
import audit
import backends
import fingerprint_store
import plugin_registry
import plugin_rpc
import role_pool
import routing_scores
import runner

MAX_EXPANDED_CALLS = 200
MAX_PROMPT_CHARS = 4000
MAX_PROBE_TOKENS = 2048
ALLOWED_PROBE_MODES = frozenset({"quick", "baseline", "iq", "identity"})

_THINK_TAG_RE = re.compile(r"<think\b|<thinking\b", re.I)


class DiagnosticError(RuntimeError):
    """Raised when diagnostic plugin resolution, plan validation, or execution fails."""


def resolve_active_fingerprint_plugin(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any] | None:
    """Return the first installed AND enabled `diagnostic.fingerprint` plugin, or None."""
    rows = plugin_registry.list_plugins(
        config_dir=config_dir,
        state_root=state_root,
        repo_root=repo_root,
    )
    for row in rows:
        if not row.get("installed") or not row.get("enabled"):
            continue
        if row.get("kind") != "diagnostic":
            continue
        provides = row.get("provides") or []
        if "diagnostic.fingerprint" in provides or row.get("subtype") == "fingerprint":
            return row
    return None


def get_fingerprint_plugin_status(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Return install/enable status for the fingerprint diagnostic plugin."""
    rows = plugin_registry.list_plugins(
        config_dir=config_dir,
        state_root=state_root,
        repo_root=repo_root,
    )
    for row in rows:
        provides = row.get("provides") or []
        if row.get("id") == "official/model-fingerprint" or (
            row.get("kind") == "diagnostic"
            and ("diagnostic.fingerprint" in provides or row.get("subtype") == "fingerprint")
        ):
            return {
                "plugin_id": row.get("id"),
                "version": row.get("version"),
                "installed": bool(row.get("installed")),
                "enabled": bool(row.get("enabled")),
                "default_install": bool(row.get("default_install")),
                "removable": bool(row.get("removable")),
                "status": row.get("status") or "stable",
            }
    return {
        "plugin_id": "official/model-fingerprint",
        "version": None,
        "installed": False,
        "enabled": False,
        "default_install": True,
        "removable": True,
        "status": "unavailable",
    }


def _load_plugin_runtime_spec(
    plugin_id: str,
    *,
    config_dir: str | pathlib.Path | None = None,
) -> tuple[pathlib.Path, dict[str, Any], str]:
    """Resolve installed plugin directory, manifest dict, and pinned tree_sha256."""
    lock = plugin_registry.load_lockfile(config_dir)
    entry = (lock.get("plugins") or {}).get(plugin_id)
    if not isinstance(entry, dict):
        raise DiagnosticError(f"Diagnostic plugin '{plugin_id}' is not installed in plugins-lock.json.")
    install_dir = pathlib.Path(str(entry.get("install_path") or entry.get("install_dir") or "")).expanduser()
    if not install_dir.is_dir():
        raise DiagnosticError(f"Diagnostic plugin directory missing: {install_dir}")
    manifest_path = install_dir / "ao-plugin.json"
    if not manifest_path.is_file():
        raise DiagnosticError(f"Manifest missing in diagnostic plugin directory: {manifest_path}")
    import json

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    val = plugin_registry.validate_manifest(manifest)
    if not val.get("ok"):
        raise DiagnosticError(f"Invalid diagnostic plugin manifest: {val.get('errors')}")
    pinned_sha = str(entry.get("tree_sha256") or "")
    return install_dir, manifest, pinned_sha


def _validate_probe_plan(plan: Any) -> dict[str, Any]:
    """Enforce Spec 06 §2.2 hard Kernel safety caps (fail-closed)."""
    if not isinstance(plan, dict):
        raise DiagnosticError("plugin/probe_plan result must be a JSON object")
    probes = plan.get("probes")
    if not isinstance(probes, list):
        raise DiagnosticError("plugin/probe_plan result must include a 'probes' list")
    total_calls = 0
    cleaned: list[dict[str, Any]] = []
    for idx, p in enumerate(probes):
        if not isinstance(p, dict):
            raise DiagnosticError(f"Probe #{idx} must be an object")
        pid = str(p.get("probe_id") or "").strip()
        layer = str(p.get("layer") or "").strip()
        prompt = str(p.get("prompt") or "")
        sys_prompt = p.get("system_prompt")
        if not pid or not layer or not prompt.strip():
            raise DiagnosticError(f"Probe #{idx} missing required probe_id/layer/prompt")
        if len(prompt) > MAX_PROMPT_CHARS:
            raise DiagnosticError(f"Probe '{pid}' prompt exceeds {MAX_PROMPT_CHARS} chars")
        if sys_prompt is not None and len(str(sys_prompt)) > MAX_PROMPT_CHARS:
            raise DiagnosticError(f"Probe '{pid}' system_prompt exceeds {MAX_PROMPT_CHARS} chars")
        repeat = int(p.get("repeat") or 1)
        if repeat < 1 or repeat > MAX_EXPANDED_CALLS:
            raise DiagnosticError(f"Probe '{pid}' repeat={repeat} out of bounds")
        max_tok = p.get("max_tokens")
        if max_tok is not None:
            max_tok = int(max_tok)
            if max_tok < 1 or max_tok > MAX_PROBE_TOKENS:
                raise DiagnosticError(f"Probe '{pid}' max_tokens={max_tok} exceeds {MAX_PROBE_TOKENS}")
        total_calls += repeat
        if total_calls > MAX_EXPANDED_CALLS:
            raise DiagnosticError(
                f"Total expanded probe calls ({total_calls}) exceeds Kernel hard cap ({MAX_EXPANDED_CALLS})"
            )
        cleaned.append({
            "probe_id": pid,
            "layer": layer,
            "prompt": prompt,
            "system_prompt": str(sys_prompt) if sys_prompt is not None else None,
            "repeat": repeat,
            "temperature": p.get("temperature"),
            "max_tokens": max_tok,
            "disable_thinking": bool(p.get("disable_thinking", False)),
        })
    return {
        "plan_id": str(plan.get("plan_id") or "fp-plan"),
        "probes": cleaned,
        "skipped_layers": plan.get("skipped_layers") if isinstance(plan.get("skipped_layers"), list) else [],
        "estimated_calls": total_calls,
    }


def list_probable_targets(
    *,
    user_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Enumerate configured workers & route groups as probeable targets."""
    cfg = user_config if isinstance(user_config, dict) else backends.load_user_config()
    seen: set[str] = set()
    targets: list[dict[str, Any]] = []

    pools = {
        rk: role_pool.get_role_pool(rk, cfg)
        for rk in ("worker", "review_pool", "fast")
    }
    route_groups = cfg.get("route_groups") if isinstance(cfg.get("route_groups"), dict) else {}

    for group_name, gdef in route_groups.items():
        if not isinstance(gdef, dict):
            continue
        backend = str(gdef.get("backend") or "pi").strip()
        model = str(gdef.get("model") or "").strip()
        tk = routing_scores.make_target_key(
            backend, model or group_name, group_id=group_name
        )
        if tk in seen:
            continue
        seen.add(tk)
        targets.append({
            "target_key": tk,
            "target_kind": "group",
            "backend": backend,
            "model": model,
            "route_group": group_name,
            "declared_model": model or group_name,
            "label": f"group:{group_name}",
        })

    for _role, entries in pools.items():
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            backend = str(entry.get("backend") or "").strip()
            model = str(entry.get("model") or "").strip()
            if not backend or not model:
                continue
            group_match = None
            for gname, gdef in route_groups.items():
                if isinstance(gdef, dict) and gdef.get("backend") == backend and gdef.get("model") == model:
                    group_match = gname
                    break
            if group_match:
                continue
            tk = routing_scores.make_target_key(backend, model)
            if tk in seen:
                continue
            seen.add(tk)
            tkind = "plugin" if backend.startswith("plugin:") else "direct"
            targets.append({
                "target_key": tk,
                "target_kind": tkind,
                "backend": backend,
                "model": model,
                "route_group": None,
                "declared_model": model,
                "label": f"{backend}:{model}",
            })
    return targets


def resolve_target_descriptor(
    target: str,
    *,
    user_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve a user-supplied target (`ext:...`, `group:...`, `backend:model`, or group name)."""
    raw = (target or "").strip()
    if not raw:
        raise DiagnosticError("Target must be non-empty.")
    known = list_probable_targets(user_config=user_config)
    for item in known:
        if raw in (item["target_key"], item["label"], item.get("route_group"), item.get("model")):
            return item
    if raw.startswith("group:"):
        parts = raw.split("/", 1)
        gname = parts[-1] if len(parts) == 2 else raw[len("group:"):]
        for item in known:
            if item.get("route_group") == gname:
                return item
    if ":" in raw and not raw.startswith(("ext:", "group:", "plugin:")):
        backend, model = raw.split(":", 1)
        tk = routing_scores.make_target_key(backend.strip(), model.strip())
        return {
            "target_key": tk,
            "target_kind": "direct",
            "backend": backend.strip(),
            "model": model.strip(),
            "route_group": None,
            "declared_model": model.strip(),
            "label": raw,
        }
    if raw.startswith("ext:") and "/" in raw:
        rest = raw[len("ext:"):]
        backend, model = rest.split("/", 1)
        return {
            "target_key": raw,
            "target_kind": "direct",
            "backend": backend,
            "model": model,
            "route_group": None,
            "declared_model": model,
            "label": f"{backend}:{model}",
        }
    raise DiagnosticError(f"Unknown probe target: {raw!r}. Use a target_key from 'offload.py scores' or 'backend:model'.")


def _default_probe_executor(
    target_desc: dict[str, Any],
    probe: dict[str, Any],
    *,
    user_config: dict[str, Any],
) -> dict[str, Any]:
    """Execute a single brokered probe through AO's real configured backend (probe=True)."""
    backend = str(target_desc.get("backend") or "")
    model = str(target_desc.get("model") or "")
    prompt = str(probe.get("prompt") or "")
    sys_prompt = probe.get("system_prompt")
    t0 = time.monotonic()

    if backend == "api":
        try:
            res = api_client.call_api_backend(
                sys_prompt=sys_prompt or "",
                user_prompt=prompt,
                model=model,
                cwd=os.getcwd(),
                files=None,
                max_chars=max(16, int(probe.get("max_tokens") or 64)),
                timeout=30,
                user_config=user_config,
            )
            parsed = res.get("parsed") if isinstance(res.get("parsed"), dict) else {}
            text = str(parsed.get("text") or "")
            dur_ms = int(res.get("duration_ms") or ((time.monotonic() - t0) * 1000))
            return {
                "probe_id": probe["probe_id"],
                "layer": probe["layer"],
                "text": text,
                "ok": bool(res.get("ok")),
                "error_kind": res.get("error") or res.get("config_error") if not res.get("ok") else None,
                "usage": {
                    "tokens_in": parsed.get("input_tokens"),
                    "tokens_out": parsed.get("output_tokens"),
                    "reasoning_tokens": parsed.get("reasoning_tokens"),
                },
                "served_model": parsed.get("resolved_model") or model,
                "has_thinking_tag": bool(_THINK_TAG_RE.search(text)) or bool(parsed.get("thinking_chars")),
                "duration_ms": dur_ms,
            }
        except Exception as exc:
            return {
                "probe_id": probe["probe_id"],
                "layer": probe["layer"],
                "text": "",
                "ok": False,
                "error_kind": f"api_error:{type(exc).__name__}",
                "usage": {"tokens_in": None, "tokens_out": None, "reasoning_tokens": None},
                "served_model": None,
                "has_thinking_tag": False,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

    # CLI / ACP / Plugin backend via runner.run_offload in isolated probe mode (no Beta score mutation)
    full_prompt = f"{sys_prompt}\n\n{prompt}" if sys_prompt else prompt
    try:
        res = runner.run_offload(
            full_prompt,
            scene="fast",
            backend=backend,
            model=model,
            thinking="off" if probe.get("disable_thinking") else "low",
            timeout=45,
            _probe_mode=True,
        )
        text = str(getattr(res, "text", "") or "")
        ok = bool(getattr(res, "ok", False))
        return {
            "probe_id": probe["probe_id"],
            "layer": probe["layer"],
            "text": text,
            "ok": ok,
            "error_kind": getattr(res, "error", None) if not ok else None,
            "usage": {
                "tokens_in": getattr(res, "input_tokens", None),
                "tokens_out": getattr(res, "output_tokens", None),
                "reasoning_tokens": getattr(res, "reasoning_tokens", None),
            },
            "served_model": getattr(res, "resolved_model", None) or getattr(res, "model", None) or model,
            "has_thinking_tag": bool(_THINK_TAG_RE.search(text)),
            "duration_ms": int(getattr(res, "duration_ms", 0) or ((time.monotonic() - t0) * 1000)),
        }
    except Exception as exc:
        return {
            "probe_id": probe["probe_id"],
            "layer": probe["layer"],
            "text": "",
            "ok": False,
            "error_kind": f"exec_error:{type(exc).__name__}",
            "usage": {"tokens_in": None, "tokens_out": None, "reasoning_tokens": None},
            "served_model": None,
            "has_thinking_tag": False,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }


def run_fingerprint_probe(
    target: str,
    *,
    mode: str = "quick",
    pin_baseline: bool = False,
    seed: int | None = None,
    user_config: dict[str, Any] | None = None,
    config_dir: str | pathlib.Path | None = None,
    state_dir: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
    probe_executor: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a complete 2-stage keyless fingerprint probe for one target and persist results."""
    mode_norm = (mode or "quick").strip().lower()
    if mode_norm not in ALLOWED_PROBE_MODES:
        raise DiagnosticError(f"Invalid mode {mode!r}; expected one of {sorted(ALLOWED_PROBE_MODES)}")

    active = resolve_active_fingerprint_plugin(
        config_dir=config_dir, state_root=state_dir, repo_root=repo_root
    )
    if not active:
        raise DiagnosticError(
            "Model fingerprint plugin is disabled or not installed. "
            "Enable with `offload.py plugin on official/model-fingerprint` or install with "
            "`offload.py plugin add official/model-fingerprint`."
        )

    plugin_id = str(active["id"])
    plugin_version = str(active.get("version") or "0.1.0")
    install_dir, manifest, pinned_sha = _load_plugin_runtime_spec(plugin_id, config_dir=config_dir)
    transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
    proto_ver = str(transport.get("protocol_version") or "2.1")
    command = list(transport.get("command") or [])
    data_dir = plugin_registry.plugin_data_dir(plugin_id, state_dir)

    cfg = user_config if isinstance(user_config, dict) else backends.load_user_config()
    target_desc = resolve_target_descriptor(target, user_config=cfg)
    target_key = target_desc["target_key"]
    target_kind = target_desc["target_kind"]
    declared_model = target_desc.get("declared_model")

    existing = fingerprint_store.get_target_record(target_key, state_dir=state_dir)
    baseline = existing.get("baseline") if isinstance(existing, dict) else None
    run_seed = int(seed) if seed is not None else random.SystemRandom().randint(100_000, 999_999_999)

    is_api = target_desc.get("backend") == "api"
    plan_params = {
        "target_key": target_key,
        "target_kind": target_kind,
        "declared_model": declared_model,
        "mode": mode_norm,
        "seed": run_seed,
        "has_baseline": bool(baseline),
        "capabilities": {
            "temperature": is_api,
            "max_tokens": is_api,
            "disable_thinking": True,
        },
    }

    plan_outcome = plugin_rpc.invoke_plugin_rpc(
        plugin_id=plugin_id,
        plugin_root=install_dir,
        expected_tree_sha256=pinned_sha,
        command=command,
        plugin_data_dir=data_dir,
        method="plugin/probe_plan",
        params=plan_params,
        state_dir=state_dir,
        protocol_version=proto_ver,
    )
    plan = _validate_probe_plan(plan_outcome.result)

    t_start = time.monotonic()
    samples: list[dict[str, Any]] = []
    for probe in plan["probes"]:
        for _rep in range(probe["repeat"]):
            if probe_executor is not None:
                sample = probe_executor(target_desc, probe)
            else:
                sample = _default_probe_executor(target_desc, probe, user_config=cfg)
            samples.append(sample)

    score_params = {
        "plan_id": plan["plan_id"],
        "seed": run_seed,
        "target_key": target_key,
        "target_kind": target_kind,
        "declared_model": declared_model,
        "baseline": baseline,
        "samples": samples,
    }
    score_outcome = plugin_rpc.invoke_plugin_rpc(
        plugin_id=plugin_id,
        plugin_root=install_dir,
        expected_tree_sha256=pinned_sha,
        command=command,
        plugin_data_dir=data_dir,
        method="plugin/score_probe",
        params=score_params,
        state_dir=state_dir,
        protocol_version=proto_ver,
    )
    score_res = score_outcome.result if isinstance(score_outcome.result, dict) else {}

    stored = fingerprint_store.record_probe_result(
        target_key=target_key,
        target_kind=target_kind,
        declared_model=declared_model,
        mode=mode_norm,
        plugin_id=plugin_id,
        plugin_version=plugin_version,
        score_result=score_res,
        pin_baseline=pin_baseline,
        state_dir=state_dir,
    )

    # Record isolated probe audit entry (`probe: True` -> skipped by routing_slos.py)
    try:
        audit.append_audit_event(
            {
                "ts": time.time(),
                "scene": "diagnostic_probe",
                "probe": True,
                "target_key": target_key,
                "backend": target_desc.get("backend"),
                "model": target_desc.get("model"),
                "plugin_id": plugin_id,
                "mode": mode_norm,
                "calls": len(samples),
                "verdict": (stored.get("latest") or {}).get("verdict"),
                "duration_ms": int((time.monotonic() - t_start) * 1000),
                "ok": True,
            },
            state_dir=state_dir,
        )
    except Exception:
        pass

    return {
        "ok": True,
        "target_key": target_key,
        "target_kind": target_kind,
        "declared_model": declared_model,
        "plugin_id": plugin_id,
        "mode": mode_norm,
        "calls": len(samples),
        "skipped_layers": plan["skipped_layers"],
        "record": stored,
    }
