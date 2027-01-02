#!/usr/bin/env python3
"""Leaf runtime bridge for Tier-2 ``stdio-rpc`` connector plugins (Issue #343).

Layering contract:
- Strict leaf module (NEVER imports ``runner``, ``jobs``, ``council``, ``mcp_server``, or ``ui``).
- Invoked thinly from ``runner._run_offload_impl_body`` so ``runner.py`` stays under
  ``RUNNER_MAX_BYTES``.
"""

from __future__ import annotations

import pathlib
import secrets
import threading
import time
from typing import Any, Callable

import backends
import job_store
import platform_io
import plugin_registry
import plugin_rpc


def _plugin_data_dir(plugin_id: str, *, state_dir: pathlib.Path | None = None) -> pathlib.Path:
    base = state_dir or job_store.STATE_DIR
    slug = plugin_id.replace("/", "~")
    data_dir = base / "plugin-data" / slug
    platform_io.ensure_private_dir(data_dir)
    return data_dir


def resolve_stdio_rpc_target(
    backend_name: str | None,
    *,
    config_dir: str | pathlib.Path | None = None,
) -> dict[str, Any] | None:
    """Resolve ``backend_name`` if it targets an installed Tier-2 ``stdio-rpc`` connector.

    Returns ``None`` for built-in/legacy/remote/non-``stdio-rpc`` backends.
    Raises ``ValueError`` (``[CONFIG_ERROR]`` / ``[UNTRUSTED_PLUGIN_MODIFIED]``) when
    an explicit ``plugin:<id>`` fails integrity or validation.
    """
    raw = str(backend_name or "").strip()
    if not raw or raw.lower() in ("auto", "custom", "remote") or raw.lower().startswith("peer:"):
        return None
    resolved = backends.resolve_transport_dispatch(raw, config_dir=config_dir)
    if resolved.get("transport_type") != "stdio-rpc":
        return None

    plugin_id = str(resolved.get("plugin_id") or "").strip()
    manifest = resolved.get("manifest")
    if not plugin_id or not isinstance(manifest, dict):
        raise ValueError(f"[CONFIG_ERROR] Invalid stdio-rpc connector resolution for {raw!r}.")

    cfg_dir = plugin_registry.default_config_dir(config_dir)
    lock = plugin_registry.load_lockfile(cfg_dir)
    plugins = lock.get("plugins") if isinstance(lock.get("plugins"), dict) else {}
    entry = plugins.get(plugin_id) if isinstance(plugins, dict) else None
    if not isinstance(entry, dict):
        raise ValueError(f"[CONFIG_ERROR] Connector plugin {plugin_id!r} missing from lockfile.")

    install_path = str(entry.get("install_path") or "").strip()
    tree_sha = str(entry.get("tree_sha256") or "").strip()
    lock_t = str(entry.get("transport_type") or "").strip()
    m_transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
    manifest_t = str(m_transport.get("type") or "").strip()
    if lock_t and (lock_t != "stdio-rpc" or (manifest_t and lock_t != manifest_t)):
        raise ValueError(
            f"[CONFIG_ERROR] Connector plugin {plugin_id!r} transport mismatch "
            f"(lock={lock_t!r} vs manifest={manifest_t!r})."
        )
    if not install_path:
        raise ValueError(f"[CONFIG_ERROR] Connector plugin {plugin_id!r} missing install_path.")
    if not tree_sha:
        raise ValueError(
            f"[UNTRUSTED_PLUGIN_MODIFIED] Connector plugin {plugin_id!r} missing pinned tree_sha256 in lockfile."
        )
    root_path = pathlib.Path(install_path).expanduser().resolve()

    return {
        "plugin_id": plugin_id,
        "backend": f"plugin:{plugin_id}",
        "manifest": manifest,
        "install_path": root_path,
        "tree_sha256": tree_sha,
        "config_dir": cfg_dir,
    }


def _extract_network_allowlist(manifest: dict[str, Any]) -> list[str]:
    trust = manifest.get("trust") if isinstance(manifest.get("trust"), dict) else {}
    perms = trust.get("permissions") if isinstance(trust.get("permissions"), dict) else {}
    net = perms.get("network")
    if not isinstance(net, list):
        return []
    return [str(h).strip() for h in net if isinstance(h, str) and h.strip()]


def _extract_env_allowlist(manifest: dict[str, Any]) -> list[str]:
    trust = manifest.get("trust") if isinstance(manifest.get("trust"), dict) else {}
    perms = trust.get("permissions") if isinstance(trust.get("permissions"), dict) else {}
    env = perms.get("env")
    if not isinstance(env, list):
        return []
    return [str(k).strip() for k in env if isinstance(k, str) and k.strip()]


def dispatch_stdio_rpc(
    target: dict[str, Any],
    *,
    prompt: str,
    scene_name: str,
    scene_access: str,
    cwd: str,
    allow_external: bool = False,
    target_alias: str = "default",
    timeout_sec: float = 180.0,
    remote_session_id: str | None = None,
    resume_payload: dict[str, Any] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    state_dir: pathlib.Path | None = None,
    ao_version: str = "3.4.2",
) -> dict[str, Any]:
    """Execute a Tier-2 ``stdio-rpc`` connector call (``plugin/dispatch`` or ``plugin/resume``).

    Returns a normalized result dict consumed by ``runner._run_offload_impl_body``.
    """
    plugin_id = str(target["plugin_id"])
    manifest = target["manifest"]
    trust = manifest.get("trust") if isinstance(manifest.get("trust"), dict) else {}
    transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
    command = transport.get("command")
    if not isinstance(command, list) or not command:
        raise ValueError(f"[CONFIG_ERROR] Plugin {plugin_id!r} manifest missing transport.command.")

    if scene_access == "write" and not bool(trust.get("writes_workspace", False)):
        raise ValueError(
            f"[CONFIG_ERROR] Connector plugin {plugin_id!r} is read-only (writes_workspace=false) "
            f"and cannot execute write scene {scene_name!r}."
        )

    trust_tier = str(manifest.get("trust_tier") or "external").strip().lower()
    if trust_tier == "external" and not allow_external:
        raise ValueError(
            f"[TRUST_BLOCKED] Connector plugin {plugin_id!r} has trust_tier='external'; "
            "pass --allow-external to explicitly authorize external dispatch."
        )

    allowed_network = _extract_network_allowlist(manifest)
    allowed_env = _extract_env_allowlist(manifest)
    data_dir = _plugin_data_dir(plugin_id, state_dir=state_dir)
    run_id = f"rpc_{secrets.token_hex(8)}"
    eff_timeout = max(5.0, min(float(timeout_sec or 180.0), 600.0))

    if isinstance(resume_payload, dict) and (
        resume_payload.get("checkpoint_token") or resume_payload.get("parent_job_id")
    ):
        method = "plugin/resume"
        rpc_params: dict[str, Any] = {
            "run_id": run_id,
            "checkpoint_token": str(resume_payload.get("checkpoint_token") or ""),
            "remote_session_id": str(resume_payload.get("remote_session_id") or remote_session_id or ""),
            "prompt": prompt,
            "user_input": str(resume_payload.get("user_input") or ""),
            "confirmed": bool(resume_payload.get("confirmed", False)),
            "target": target_alias or "default",
            "timeout_s": min(eff_timeout, 180.0),
        }
    else:
        method = "plugin/dispatch"
        rpc_params = {
            "run_id": run_id,
            "scene": scene_name,
            "prompt": prompt,
            "target": target_alias or "default",
            "timeout_s": min(eff_timeout, 180.0),
        }
        if remote_session_id:
            rpc_params["remote_session_id"] = remote_session_id

    t0 = time.monotonic()
    try:
        outcome = plugin_rpc.invoke_plugin_rpc(
            plugin_id=plugin_id,
            plugin_root=target["install_path"],
            expected_tree_sha256=str(target["tree_sha256"]),
            command=[str(c) for c in command],
            plugin_data_dir=data_dir,
            method=method,
            params=rpc_params,
            ao_version=ao_version,
            allowed_env_keys=allowed_env,
            state_dir=state_dir or job_store.STATE_DIR,
            cwd=cwd,
            total_timeout_sec=eff_timeout,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    except plugin_rpc.PluginRpcError as exc:
        dur_ms = int((time.monotonic() - t0) * 1000)
        if exc.ao_code in ("CONFIG_ERROR", "AUTH_ERROR"):
            return {
                "ok": False,
                "config_error": str(exc),
                "error": exc.ao_code.lower(),
                "text": str(exc),
                "duration_ms": dur_ms,
                "plugin_id": plugin_id,
            }
        return {
            "ok": False,
            "error": str(exc),
            "text": str(exc),
            "timed_out": exc.ao_code == "TIMEOUT",
            "duration_ms": dur_ms,
            "plugin_id": plugin_id,
        }

    dur_ms = int(outcome.duration_ms or int((time.monotonic() - t0) * 1000))
    res = outcome.result if isinstance(outcome.result, dict) else {}
    status = str(res.get("status") or "").strip().lower()
    out_remote_sid = str(res.get("remote_session_id") or remote_session_id or "").strip() or None
    warnings = list(getattr(outcome, "env_warnings", None) or getattr(outcome, "warnings", None) or [])

    if status == "needs_input":
        raw_ir = res.get("input_request")
        norm_ir = job_store.normalize_input_request(raw_ir, allowed_hosts=allowed_network)
        if norm_ir is None:
            return {
                "ok": False,
                "error": f"Plugin {plugin_id!r} returned invalid input_request: {raw_ir!r}",
                "text": f"[PLUGIN_PROTOCOL_ERROR] Plugin {plugin_id!r} returned invalid input_request.",
                "duration_ms": dur_ms,
                "plugin_id": plugin_id,
                "warnings": warnings,
            }
        if norm_ir.get("action_url_blocked"):
            warnings.append(
                f"[ACTION_URL_BLOCKED] Plugin {plugin_id!r} action_url was blocked (host not in trust.permissions.network)."
            )
        ckpt = res.get("checkpoint_token")
        if not (isinstance(ckpt, str) and ckpt.strip()) and isinstance(raw_ir, dict):
            ckpt = raw_ir.get("checkpoint_token")
        ckpt_str = ckpt.strip() if isinstance(ckpt, str) and ckpt.strip() else None
        prompt_text = str(norm_ir.get("prompt") or "")
        action_line = f"\nAction URL: {norm_ir['action_url']}" if norm_ir.get("action_url") else ""
        return {
            "ok": False,
            "needs_input": True,
            "input_request": norm_ir,
            "checkpoint_token": ckpt_str,
            "remote_session_id": out_remote_sid,
            "text": f"[NEEDS_INPUT:{norm_ir['kind']}] {prompt_text}{action_line}",
            "duration_ms": dur_ms,
            "plugin_id": plugin_id,
            "warnings": warnings,
        }

    if status == "completed":
        text = str(res.get("brief_markdown") or res.get("output") or res.get("text") or "").strip()
        return {
            "ok": True,
            "needs_input": False,
            "text": text,
            "remote_session_id": out_remote_sid,
            "duration_ms": dur_ms,
            "plugin_id": plugin_id,
            "warnings": warnings,
        }

    err_msg = str(res.get("error") or res.get("message") or f"Plugin {plugin_id!r} returned status={status!r}")
    return {
        "ok": False,
        "needs_input": False,
        "error": err_msg,
        "text": err_msg,
        "remote_session_id": out_remote_sid,
        "duration_ms": dur_ms,
        "plugin_id": plugin_id,
        "warnings": warnings,
    }


def try_run_stdio_rpc(
    backend: str | None,
    *,
    prompt: str,
    scene_name: str,
    scene_access: str,
    cwd: str,
    allow_external: bool,
    model: str | None,
    thinking: str | None,
    timeout: int | None,
    remote_session_id: str | None,
    resume_payload: dict[str, Any] | None,
    on_progress: Callable[[dict[str, Any]], None] | None,
    cancel_event: threading.Event | None,
    base_warnings: list[str],
) -> dict[str, Any] | None:
    """Resolve + dispatch a Tier-2 ``stdio-rpc`` plugin; returns ``OffloadResult`` kwargs or ``None``."""
    rpc_target = resolve_stdio_rpc_target(backend)
    if rpc_target is None:
        return None
    out = dispatch_stdio_rpc(
        rpc_target,
        prompt=prompt.strip(),
        scene_name=scene_name,
        scene_access=scene_access,
        cwd=cwd,
        allow_external=allow_external,
        target_alias=(model or "default"),
        timeout_sec=float(timeout or 180),
        remote_session_id=remote_session_id,
        resume_payload=resume_payload,
        on_progress=on_progress,
        cancel_event=cancel_event,
    )
    return {
        "ok": bool(out.get("ok")),
        "scene": scene_name,
        "access": scene_access,
        "backend": rpc_target["backend"],
        "model": model or "default",
        "thinking": thinking or "medium",
        "text": str(out.get("text") or ""),
        "duration_ms": int(out.get("duration_ms") or 0),
        "needs_brain_decision": bool(out.get("needs_input")),
        "config_error": bool(out.get("config_error")),
        "timed_out": bool(out.get("timed_out")),
        "error": out.get("error"),
        "warnings": list(base_warnings) + list(out.get("warnings") or []),
        "input_request": out.get("input_request"),
        "checkpoint_token": out.get("checkpoint_token"),
        "remote_session_id": out.get("remote_session_id"),
    }


def _scrub_secret_values(text: str, fields: dict[str, str], extra: list[str] | None = None) -> str:
    out = text
    secrets_to_scrub = list(fields.values()) + list(extra or [])
    for val in secrets_to_scrub:
        if isinstance(val, str) and val:
            out = out.replace(val, "[REDACTED]")
    return out


def configure_plugin_auth(
    backend_name: str,
    *,
    fields: dict[str, str],
    checkpoint_token: str | None = None,
    allowed_fields: list[str] | tuple[str, ...] | set[str] | None = None,
    config_dir: str | pathlib.Path | None = None,
    state_dir: pathlib.Path | None = None,
    timeout_sec: float = 15.0,
    ao_version: str = "3.4.2",
) -> dict[str, Any]:
    """Pipe user-submitted credentials directly to ``plugin/configure_auth`` over child stdin.

    Secrets are never injected into ``os.environ``, job JSON, or audit logs; any accidental
    echo in error messages is scrubbed before returning.
    """
    target = resolve_stdio_rpc_target(backend_name, config_dir=config_dir)
    if target is None:
        raise ValueError(f"[CONFIG_ERROR] Backend {backend_name!r} is not an installed stdio-rpc plugin.")
    if not isinstance(fields, dict) or not fields:
        raise ValueError("[CONFIG_ERROR] configure_plugin_auth requires non-empty fields.")

    clean_fields: dict[str, str] = {}
    allow_set = {str(k).strip() for k in allowed_fields} if allowed_fields is not None else None
    for k, v in fields.items():
        key = str(k or "").strip()
        if not key:
            continue
        if allow_set is not None and key not in allow_set:
            raise ValueError(f"[CONFIG_ERROR] Field {key!r} is not allowed for plugin {target['plugin_id']!r}.")
        clean_fields[key] = str(v if v is not None else "")
    if not clean_fields:
        raise ValueError("[CONFIG_ERROR] No valid fields supplied to configure_plugin_auth.")

    manifest = target["manifest"]
    transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
    command = transport.get("command")
    if not isinstance(command, list) or not command:
        raise ValueError(f"[CONFIG_ERROR] Plugin {target['plugin_id']!r} missing transport.command.")

    data_dir = _plugin_data_dir(target["plugin_id"], state_dir=state_dir)
    params: dict[str, Any] = {"fields": clean_fields}
    if checkpoint_token:
        params["checkpoint_token"] = str(checkpoint_token)

    try:
        outcome = plugin_rpc.invoke_plugin_rpc(
            plugin_id=str(target["plugin_id"]),
            plugin_root=target["install_path"],
            expected_tree_sha256=str(target["tree_sha256"]),
            command=[str(c) for c in command],
            plugin_data_dir=data_dir,
            method="plugin/configure_auth",
            params=params,
            ao_version=ao_version,
            allowed_env_keys=[],
            state_dir=state_dir or job_store.STATE_DIR,
            total_timeout_sec=max(3.0, min(float(timeout_sec), 30.0)),
            record_breaker=False,
        )
    except plugin_rpc.PluginRpcError as exc:
        scrubbed = _scrub_secret_values(
            str(exc), clean_fields, extra=[str(checkpoint_token)] if checkpoint_token else None
        )
        raise ValueError(scrubbed) from None

    res = outcome.result if isinstance(outcome.result, dict) else {}
    ok = bool(res.get("ok", True))
    msg = _scrub_secret_values(
        str(res.get("message") or ""), clean_fields, extra=[str(checkpoint_token)] if checkpoint_token else None
    )
    configured = [str(k) for k in (res.get("configured_keys") or list(clean_fields.keys()))]
    return {
        "ok": ok,
        "plugin_id": target["plugin_id"],
        "configured_keys": configured,
        "message": msg,
    }
