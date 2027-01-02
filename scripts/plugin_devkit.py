#!/usr/bin/env python3
"""Plugin Developer Kit for agent-offload (M3-3 / #215, Spec 03 §4–5 & Spec 05).

Leaf module (`LEAF_MODULES`): imports ONLY stdlib + `platform_io`, `plugin_registry`, `plugin_rpc`.
NEVER imported by `pre_tool_guard.py` (AST-enforced in `tests/test_architecture.py`).

Provides:
- `scaffold_plugin(kind, name, ...)`: generate a ready-to-validate `connector` (Tier-2 stdio-rpc),
  `role` (Tier-1 declarative Markdown), or `pack` (Tier-1 bundle) starter directory.
- `run_plugin_conformance(plugin_dir, ...)`: offline conformance suite combining static manifest/tree
  validation with live isolated Tier-2 stdio JSON-RPC 2.0 tests (`handshake`, `discover`, `dispatch`,
  `cancel`, empty-env secret isolation, and command containment).
- `run_plugin_doctor(plugin_id=None, ...)`: runtime version checks, verify-on-exec SHA-256 checks,
  circuit-breaker health, and fast `plugin/handshake` (`<=3s`) mapped to Spec 04 health pills.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import platform_io
import plugin_registry
import plugin_rpc

VALID_SCAFFOLD_KINDS = ("connector", "role", "pack")
VALID_AUTH_STATUSES = frozenset({"authenticated", "needs_login", "expired", "not_applicable"})
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_SEMVER_PREFIX_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")

_STARTER_RPC_SERVER = '''#!/usr/bin/env python3
"""Starter Tier-2 stdio JSON-RPC 2.0 connector plugin for agent-offload (protocol 2.0)."""

from __future__ import annotations

import json
import os
import sys


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\\n")
    sys.stdout.flush()


def main() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        req = json.loads(line)
        rid = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        if method == "plugin/handshake":
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "protocol_version": "2.0",
                    "plugin_version": "0.1.0",
                    "capabilities": ["web_research", "async_jobs", "needs_input_resume"],
                    "auth_status": "not_applicable",
                    "doctor": {"ok": True, "hints": []},
                    "quota_hint": None,
                },
            })
        elif method == "plugin/discover":
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "targets": [
                        {
                            "id": "default",
                            "label": "__TITLE__ Default",
                            "billing_hint": "free-quota",
                            "quota_isolation": "independent_consumer",
                            "resolved_model_observable": False,
                        }
                    ]
                },
            })
        elif method == "plugin/dispatch":
            _send({
                "jsonrpc": "2.0",
                "method": "plugin/progress",
                "params": {
                    "run_id": params.get("run_id") or "conformance",
                    "phase": "running",
                    "percent": 50,
                    "message": "Processing request",
                },
            })
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "status": "completed",
                    "brief_markdown": f"Handled prompt ({len(str(params.get('prompt') or ''))} chars).",
                    "citations": [],
                    "artifacts": [],
                    "remote_session_id": params.get("remote_session_id") or "local-session-1",
                    "usage": {
                        "billing_mode": "free",
                        "tokens_in": None,
                        "tokens_out": None,
                        "estimated_usd": None,
                        "served_model": None,
                        "resolved_model_observable": False,
                    },
                    "quota_hint": None,
                    "data_dir_configured": bool(os.environ.get("AO_PLUGIN_DATA_DIR")),
                },
            })
        elif method == "plugin/resume":
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "status": "completed",
                    "brief_markdown": f"Resumed session with input: {params.get('user_input') or ''}",
                    "citations": [],
                    "artifacts": [],
                    "remote_session_id": params.get("remote_session_id") or "local-session-1",
                    "usage": {"billing_mode": "free", "resolved_model_observable": False},
                    "quota_hint": None,
                },
            })
        elif method == "plugin/cancel":
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {"cancelled": True, "partial_markdown": ""},
            })
        else:
            _send({
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": f"Unknown method: {method}"},
            })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _parse_version_tuple(raw: str) -> tuple[int, int, int] | None:
    m = _SEMVER_PREFIX_RE.search(str(raw or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _title_from_slug(slug: str) -> str:
    return " ".join(part.capitalize() for part in slug.split("-") if part) or slug


def _write_no_symlink(path: pathlib.Path, content: str) -> None:
    if path.is_symlink():
        raise plugin_registry.PluginValidationError(
            f"[UNTRUSTED_PLUGIN_SYMLINK] Refusing to write through symlink: {path}"
        )
    path.write_text(content, encoding="utf-8", newline="\n")


def scaffold_plugin(
    kind: str,
    name: str,
    *,
    output_dir: str | pathlib.Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Generate a ready-to-validate starter plugin directory (`connector`, `role`, or `pack`)."""
    norm_kind = str(kind or "").strip().lower()
    if norm_kind not in VALID_SCAFFOLD_KINDS:
        raise plugin_registry.PluginValidationError(
            f"[CONFIG_ERROR] Unsupported scaffold kind {kind!r}; choose one of {', '.join(VALID_SCAFFOLD_KINDS)}."
        )
    slug = str(name or "").strip().lower()
    if not _SLUG_RE.match(slug):
        raise plugin_registry.PluginValidationError(
            f"[CONFIG_ERROR] Invalid plugin slug {name!r}; must match ^[a-z0-9][a-z0-9-]{{0,39}}$."
        )

    base = pathlib.Path(output_dir).expanduser().resolve() if output_dir else pathlib.Path.cwd().resolve()
    target = base / slug
    if target.is_symlink():
        raise plugin_registry.PluginValidationError(
            f"[UNTRUSTED_PLUGIN_SYMLINK] Refusing to scaffold into symlink path: {target}"
        )
    if target.exists():
        if not target.is_dir():
            raise plugin_registry.PluginValidationError(
                f"[CONFIG_ERROR] Target path exists and is not a directory: {target}"
            )
        if any(target.iterdir()) and not force:
            raise plugin_registry.PluginValidationError(
                f"[CONFIG_ERROR] Target directory is not empty: {target} (pass --force to overwrite)."
            )
    target.mkdir(parents=True, exist_ok=True)

    title = _title_from_slug(slug)
    plugin_id = f"local/{slug}"
    created_files: list[str] = []

    if norm_kind == "connector":
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "api_version": "2.0",
            "id": plugin_id,
            "version": "0.1.0",
            "license": "MIT",
            "kind": "connector",
            "subtype": "personal-agent",
            "name": {"en": title, "zh": title},
            "summary": {
                "en": f"Local Tier-2 stdio-rpc connector plugin ({slug}).",
                "zh": f"本地 Tier-2 stdio-rpc 连接器插件（{slug}）。",
            },
            "provides": ["connector.personal_agent"],
            "capabilities": ["web_research", "async_jobs", "needs_input_resume"],
            "compatibility": {
                "min_ao_version": "2.1.0",
                "os": ["macos", "linux", "windows"],
                "runtimes": [{"name": "python3", "min_version": "3.10.0"}],
            },
            "trust_tier": "external",
            "billing_hint": "free-quota",
            "trust": {
                "integration_mode": "official-cli",
                "quota_isolation": "independent_consumer",
                "writes_workspace": False,
                "permissions": {
                    "network": ["remote_agent"],
                    "env": [],
                    "filesystem": ["plugin_data_dir_only"],
                },
            },
            "transport": {
                "type": "stdio-rpc",
                "protocol_version": "2.0",
                "command": ["python3", "server.py"],
            },
        }
        server_code = _STARTER_RPC_SERVER.replace("__TITLE__", title)
        _write_no_symlink(target / "server.py", server_code)
        created_files.append("server.py")
    elif norm_kind == "role":
        manifest = {
            "schema_version": 1,
            "api_version": "2.0",
            "id": plugin_id,
            "version": "0.1.0",
            "license": "MIT",
            "kind": "role",
            "subtype": "reviewer",
            "name": {"en": title, "zh": title},
            "summary": {
                "en": f"Declarative read-only specialist role ({slug}).",
                "zh": f"声明式只读专家角色（{slug}）。",
            },
            "provides": ["role.declarative"],
            "capabilities": ["code_read"],
            "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
            "trust_tier": "read",
            "billing_hint": "local-free",
            "trust": {
                "integration_mode": "local-dev",
                "quota_isolation": "local",
                "writes_workspace": False,
                "permissions": {"network": [], "env": [], "filesystem": ["workspace_read_only"]},
            },
            "transport": {"type": "declarative-role", "entry": "role.md"},
        }
        role_md = (
            f"---\n"
            f"name: {slug}\n"
            f"id: {plugin_id}\n"
            f"role_family: reviewer\n"
            f"description: {title} specialist reviewer\n"
            f"tier: worker\n"
            f"access: read\n"
            f"trust: read\n"
            f"trust_tier: read\n"
            f"requires_tools: true\n"
            f"max_rounds: 2\n"
            f"review_compatible: true\n"
            f"preferred_role_pool: review_pool\n"
            f"output_contract: severity_findings_v1\n"
            f"---\n\n"
            f"You are a de-empowered, read-only **{title}** specialist reviewer.\n"
            f"Cite exact `file:line` evidence and return `[HIGH]`/`[MEDIUM]`/`[LOW]` findings or `NO_ISSUES_FOUND`.\n"
        )
        _write_no_symlink(target / "role.md", role_md)
        created_files.append("role.md")
    else:  # pack
        manifest = {
            "schema_version": 1,
            "api_version": "2.0",
            "id": plugin_id,
            "version": "0.1.0",
            "license": "MIT",
            "kind": "pack",
            "subtype": "bundle",
            "name": {"en": title, "zh": title},
            "summary": {
                "en": f"Curated declarative role pack ({slug}).",
                "zh": f"精选声明式角色包（{slug}）。",
            },
            "provides": ["pack.bundle"],
            "capabilities": ["code_read"],
            "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
            "trust_tier": "read",
            "billing_hint": "local-free",
            "trust": {
                "integration_mode": "local-dev",
                "quota_isolation": "local",
                "writes_workspace": False,
                "permissions": {"network": [], "env": [], "filesystem": []},
            },
            "transport": {
                "type": "declarative-pack",
                "members": ["builtin/architect", "builtin/code-reviewer"],
            },
        }

    _write_no_symlink(
        target / "ao-plugin.json",
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    )
    created_files.append("ao-plugin.json")

    readme = (
        f"# {title} (`{plugin_id}`)\n\n"
        f"Validate offline:\n\n"
        f"```bash\n"
        f"python3 scripts/offload.py plugin validate {target} --conformance\n"
        f"python3 scripts/offload.py plugin add {target} --dev\n"
        f"python3 scripts/offload.py plugin doctor {plugin_id}\n"
        f"```\n"
    )
    _write_no_symlink(target / "README.md", readme)
    created_files.append("README.md")

    return {
        "ok": True,
        "plugin_id": plugin_id,
        "kind": norm_kind,
        "path": str(target),
        "files": sorted(created_files),
    }


def _check_runtime_requirement(rt: dict[str, Any]) -> tuple[bool, str]:
    name = str(rt.get("name") or "").strip()
    min_ver_str = str(rt.get("min_version") or "").strip()
    if not name:
        return True, "no runtime name declared"
    low = name.lower()
    if low in ("python", "python3"):
        exe = sys.executable
    else:
        exe = shutil.which(name)
    if not exe:
        return False, f"runtime {name!r} not found on PATH"
    if not min_ver_str:
        return True, f"{name} found ({exe})"
    min_tup = _parse_version_tuple(min_ver_str)
    if min_tup is None:
        return True, f"{name} found ({exe})"
    try:
        proc = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
        )
        out = (proc.stdout or "") + " " + (proc.stderr or "")
        actual_tup = _parse_version_tuple(out)
        if actual_tup is None:
            return True, f"{name} found ({exe}; version unparsed)"
        if actual_tup < min_tup:
            actual_s = ".".join(str(x) for x in actual_tup)
            return False, f"{name} {actual_s} < required {min_ver_str}"
        actual_s = ".".join(str(x) for x in actual_tup)
        return True, f"{name} {actual_s} >= {min_ver_str}"
    except Exception as exc:
        return False, f"failed checking {name} version: {exc}"


def run_plugin_conformance(
    plugin_dir: str | pathlib.Path,
    *,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """Run the offline Plugin Conformance Suite (static + Tier-1/Tier-2 live behavioral checks)."""
    root = pathlib.Path(plugin_dir).expanduser().resolve()
    checks: list[dict[str, Any]] = []
    errors: list[str] = []

    def _add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "status": "PASS" if passed else "FAIL", "detail": detail})
        if not passed:
            errors.append(f"{name}: {detail}")

    static = plugin_registry.validate_plugin_dir(root)
    if not static.get("ok"):
        for err in static.get("errors") or ["static validation failed"]:
            _add("static_manifest_and_tree", False, str(err))
        return {
            "ok": False,
            "plugin_id": None,
            "transport_type": None,
            "tree_sha256": None,
            "checks": checks,
            "errors": errors,
        }

    manifest = static["manifest"]
    plugin_id = str(manifest["id"])
    tree_sha = str(static["tree_sha256"])
    transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
    ttype = str(transport.get("type") or "")
    _add("static_manifest_and_tree", True, f"{plugin_id}@{manifest['version']} (sha256={tree_sha[:12]})")

    # Verify runtime requirements
    runtimes = (manifest.get("compatibility") or {}).get("runtimes") or []
    for rt in runtimes:
        if isinstance(rt, dict):
            ok_rt, msg_rt = _check_runtime_requirement(rt)
            _add(f"runtime:{rt.get('name', 'unknown')}", ok_rt, msg_rt)

    if ttype == "declarative-role":
        entry = str(transport.get("entry") or "").strip()
        entry_path = (root / entry).resolve() if entry else None
        ok_entry = (
            entry_path is not None
            and entry_path.is_file()
            and not (root / entry).is_symlink()
            and (root in entry_path.parents)
        )
        _add("declarative_role_entry", ok_entry, f"entry={entry!r}" if ok_entry else f"missing/unsafe entry {entry!r}")
    elif ttype == "declarative-pack":
        members = transport.get("members") or []
        bad = [m for m in members if not isinstance(m, str) or not plugin_registry.validate_plugin_id(m)]
        _add(
            "declarative_pack_members",
            bool(members) and not bad,
            f"{len(members)} valid member(s)" if not bad and members else f"invalid members: {bad!r}",
        )
    elif ttype == "stdio-rpc":
        cmd = transport.get("command") or []
        try:
            resolved_argv = plugin_rpc.resolve_plugin_command(list(cmd), root)
            _add("command_containment", True, f"resolved={resolved_argv[0]}")
        except plugin_rpc.PluginRpcError as exc:
            _add("command_containment", False, str(exc))
            return {
                "ok": False,
                "plugin_id": plugin_id,
                "transport_type": ttype,
                "tree_sha256": tree_sha,
                "checks": checks,
                "errors": errors,
            }

        with tempfile.TemporaryDirectory(prefix="ao-conformance-") as td:
            tpath = pathlib.Path(td)
            data_dir = tpath / "data"
            state_dir = tpath / "state"
            canary_secrets = {
                "SSH_AUTH_SOCK": "/tmp/ao-canary-ssh.sock",
                "NODE_OPTIONS": "--require /tmp/ao-canary-node.js",
                "LD_PRELOAD": "/tmp/ao-canary-ld.so",
                "OPENAI_API_KEY": "sk-ao-conformance-canary-secret-999",
            }
            canary_env = {
                "PATH": os.environ.get("PATH", ""),
                "SystemRoot": os.environ.get("SystemRoot", ""),
                "PATHEXT": os.environ.get("PATHEXT", ""),
                **canary_secrets,
            }
            observed_child_blobs: list[str] = []

            def _outcome_blob(outcome: Any) -> str:
                return (
                    json.dumps(outcome.result, ensure_ascii=False)
                    + "\n"
                    + json.dumps(outcome.progress_events, ensure_ascii=False)
                    + "\n"
                    + (outcome.stderr_text or "")
                )

            def _valid_dispatch_result(payload: Any) -> bool:
                if not isinstance(payload, dict):
                    return False
                st_val = str(payload.get("status") or "")
                if st_val == "completed":
                    return isinstance(payload.get("brief_markdown"), str) and bool(payload["brief_markdown"].strip())
                if st_val == "needs_input":
                    ir = payload.get("input_request")
                    if not isinstance(ir, dict):
                        return False
                    kind_val = ir.get("kind")
                    if kind_val not in ("clarification", "auth_login", "captcha", "approval", "secret_form"):
                        return False
                    if not (isinstance(ir.get("prompt"), str) and bool(ir["prompt"].strip())):
                        return False
                    if kind_val == "secret_form":
                        sf = ir.get("secret_fields")
                        return isinstance(sf, list) and len(sf) > 0
                    return True
                return False

            proto_ver = str(transport.get("protocol_version") or plugin_rpc.PROTOCOL_VERSION)
            is_diagnostic = manifest.get("kind") == "diagnostic"

            # 1. Handshake
            try:
                hs = plugin_rpc.invoke_plugin_rpc(
                    plugin_id=plugin_id,
                    plugin_root=root,
                    expected_tree_sha256=tree_sha,
                    command=list(cmd),
                    plugin_data_dir=data_dir,
                    method="plugin/handshake",
                    protocol_version=proto_ver,
                    state_dir=state_dir,
                    handshake_timeout_sec=min(3.0, timeout_sec),
                    total_timeout_sec=timeout_sec,
                    source_env=canary_env,
                    record_breaker=False,
                )
                observed_child_blobs.append(_outcome_blob(hs))
                auth_st = str(hs.result.get("auth_status") or "")
                hs_ok = (
                    hs.result.get("protocol_version") in plugin_rpc.SUPPORTED_PROTOCOL_VERSIONS
                    and hs.result.get("protocol_version") == proto_ver
                    and auth_st in VALID_AUTH_STATUSES
                )
                _add("rpc_handshake", hs_ok, f"protocol={hs.result.get('protocol_version')} auth_status={auth_st}")
            except plugin_rpc.PluginRpcError as exc:
                _add("rpc_handshake", False, str(exc))

            if is_diagnostic:
                # 2. Diagnostic probe_plan
                try:
                    pp = plugin_rpc.invoke_plugin_rpc(
                        plugin_id=plugin_id,
                        plugin_root=root,
                        expected_tree_sha256=tree_sha,
                        command=list(cmd),
                        plugin_data_dir=data_dir,
                        method="plugin/probe_plan",
                        params={
                            "target_key": "ext:conformance/test-model",
                            "target_kind": "direct",
                            "declared_model": "test-model",
                            "mode": "iq",
                            "seed": 42,
                            "has_baseline": False,
                            "capabilities": {"temperature": True, "max_tokens": True, "disable_thinking": True},
                        },
                        protocol_version=proto_ver,
                        state_dir=state_dir,
                        handshake_timeout_sec=min(3.0, timeout_sec),
                        total_timeout_sec=timeout_sec,
                        source_env=canary_env,
                        record_breaker=False,
                    )
                    observed_child_blobs.append(_outcome_blob(pp))
                    probes_list = pp.result.get("probes")
                    pp_ok = isinstance(probes_list, list) and len(probes_list) > 0
                    _add("rpc_probe_plan", pp_ok, f"{len(probes_list) if isinstance(probes_list, list) else 0} probe(s)")
                except plugin_rpc.PluginRpcError as exc:
                    _add("rpc_probe_plan", False, str(exc))

                # 3. Diagnostic score_probe
                try:
                    sp = plugin_rpc.invoke_plugin_rpc(
                        plugin_id=plugin_id,
                        plugin_root=root,
                        expected_tree_sha256=tree_sha,
                        command=list(cmd),
                        plugin_data_dir=data_dir,
                        method="plugin/score_probe",
                        params={
                            "plan_id": "fp-42-iq",
                            "seed": 42,
                            "target_key": "ext:conformance/test-model",
                            "target_kind": "direct",
                            "declared_model": "test-model",
                            "baseline": None,
                            "samples": [],
                        },
                        protocol_version=proto_ver,
                        state_dir=state_dir,
                        handshake_timeout_sec=min(3.0, timeout_sec),
                        total_timeout_sec=timeout_sec,
                        source_env=canary_env,
                        record_breaker=False,
                    )
                    observed_child_blobs.append(_outcome_blob(sp))
                    sp_ok = isinstance(sp.result.get("verdict"), str) and bool(sp.result["verdict"].strip())
                    _add("rpc_score_probe", sp_ok, f"verdict={sp.result.get('verdict')}")
                except plugin_rpc.PluginRpcError as exc:
                    _add("rpc_score_probe", False, str(exc))
            else:
                # 2. Discover
                try:
                    disc = plugin_rpc.invoke_plugin_rpc(
                        plugin_id=plugin_id,
                        plugin_root=root,
                        expected_tree_sha256=tree_sha,
                        command=list(cmd),
                        plugin_data_dir=data_dir,
                        method="plugin/discover",
                        protocol_version=proto_ver,
                        state_dir=state_dir,
                        handshake_timeout_sec=min(3.0, timeout_sec),
                        total_timeout_sec=timeout_sec,
                        source_env=canary_env,
                        record_breaker=False,
                    )
                    observed_child_blobs.append(_outcome_blob(disc))
                    targets = disc.result.get("targets")
                    valid_targets = isinstance(targets, list) and all(
                        isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"].strip() for t in targets
                    )
                    _add("rpc_discover", valid_targets, f"{len(targets) if isinstance(targets, list) else 0} target(s)")
                except plugin_rpc.PluginRpcError as exc:
                    _add("rpc_discover", False, str(exc))

                # 3. Dispatch (offline smoke + schema check)
                try:
                    disp = plugin_rpc.invoke_plugin_rpc(
                        plugin_id=plugin_id,
                        plugin_root=root,
                        expected_tree_sha256=tree_sha,
                        command=list(cmd),
                        plugin_data_dir=data_dir,
                        method="plugin/dispatch",
                        params={
                            "run_id": "conformance-1",
                            "target": "default",
                            "role_id": "builtin/researcher",
                            "prompt": "Conformance dry-run ping",
                            "trust_tier": manifest.get("trust_tier") or "external",
                            "cwd": str(root),
                            "attachments": [],
                            "remote_session_id": None,
                            "timeout_s": int(timeout_sec),
                        },
                        protocol_version=proto_ver,
                        state_dir=state_dir,
                        handshake_timeout_sec=min(3.0, timeout_sec),
                        idle_timeout_sec=timeout_sec,
                        total_timeout_sec=timeout_sec,
                        source_env=canary_env,
                        record_breaker=False,
                    )
                    observed_child_blobs.append(_outcome_blob(disp))
                    st_val = str(disp.result.get("status") or "")
                    _add("rpc_dispatch", _valid_dispatch_result(disp.result), f"status={st_val}")
                except plugin_rpc.PluginRpcError as exc:
                    _add("rpc_dispatch", False, str(exc))

            # 4. Resume (when needs_input_resume capability declared)
            caps = manifest.get("capabilities") or []
            if "needs_input_resume" in caps:
                try:
                    res = plugin_rpc.invoke_plugin_rpc(
                        plugin_id=plugin_id,
                        plugin_root=root,
                        expected_tree_sha256=tree_sha,
                        command=list(cmd),
                        plugin_data_dir=data_dir,
                        method="plugin/resume",
                        params={
                            "run_id": "conformance-2",
                            "remote_session_id": "conformance-sess",
                            "checkpoint_token": "conformance-token",
                            "user_input": "Continue",
                            "confirmed": True,
                            "timeout_s": int(timeout_sec),
                        },
                        state_dir=state_dir,
                        handshake_timeout_sec=min(3.0, timeout_sec),
                        idle_timeout_sec=timeout_sec,
                        total_timeout_sec=timeout_sec,
                        source_env=canary_env,
                        record_breaker=False,
                    )
                    observed_child_blobs.append(_outcome_blob(res))
                    rst = str(res.result.get("status") or "")
                    _add("rpc_resume", _valid_dispatch_result(res.result), f"status={rst}")
                except plugin_rpc.PluginRpcError as exc:
                    _add("rpc_resume", False, str(exc))

            # 5. Cancel (must return cancelled === True)
            try:
                canc = plugin_rpc.invoke_plugin_rpc(
                    plugin_id=plugin_id,
                    plugin_root=root,
                    expected_tree_sha256=tree_sha,
                    command=list(cmd),
                    plugin_data_dir=data_dir,
                    method="plugin/cancel",
                    params={"run_id": "conformance-1"},
                    protocol_version=proto_ver,
                    state_dir=state_dir,
                    handshake_timeout_sec=min(3.0, timeout_sec),
                    total_timeout_sec=timeout_sec,
                    source_env=canary_env,
                    record_breaker=False,
                )
                observed_child_blobs.append(_outcome_blob(canc))
                canc_ok = canc.result.get("cancelled") is True
                _add("rpc_cancel", canc_ok, f"cancelled={canc.result.get('cancelled')!r}")
            except plugin_rpc.PluginRpcError as exc:
                _add("rpc_cancel", False, str(exc))

            # 6. Verify empty-env isolation across BOTH builder and real child process outputs
            clean_env, _ = plugin_rpc.build_plugin_env(plugin_data_dir=data_dir, source_env=canary_env)
            env_leaks = [k for k in canary_secrets if k in clean_env]
            joined_child = "\n".join(observed_child_blobs)
            child_leaks = [k for k, v in canary_secrets.items() if v in joined_child]
            all_leaks = sorted(set(env_leaks) | set(child_leaks))
            _add(
                "empty_env_isolation",
                bool(observed_child_blobs) and not all_leaks,
                "canary secrets absent from child env & outputs" if not all_leaks else f"leaked: {all_leaks}",
            )

    return {
        "ok": len(errors) == 0,
        "plugin_id": plugin_id,
        "transport_type": ttype,
        "tree_sha256": tree_sha,
        "checks": checks,
        "errors": errors,
    }


def run_plugin_doctor(
    plugin_id: str | None = None,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    timeout_sec: float = 3.0,
) -> dict[str, Any]:
    """Inspect installed/built-in plugin health (runtimes, SHA-256 lock, breaker, Tier-2 handshake)."""
    cfg_dir = plugin_registry.default_config_dir(config_dir)
    st_root = plugin_registry.default_state_root(state_root)
    st_dir = st_root / "state"
    lock = plugin_registry.load_lockfile(cfg_dir)
    state = plugin_registry.load_plugins_state(cfg_dir)
    disabled = set(state.get("disabled") or [])
    builtins = plugin_registry.load_builtin_plugins()
    installed = lock.get("plugins") if isinstance(lock.get("plugins"), dict) else {}

    target_ids: list[str]
    if plugin_id:
        norm_pid = plugin_id.strip().lower()
        if norm_pid not in installed and norm_pid not in builtins:
            raise plugin_registry.PluginValidationError(f"[CONFIG_ERROR] Plugin not found: {plugin_id!r}")
        target_ids = [norm_pid]
    else:
        target_ids = sorted(installed.keys())

    reports: list[dict[str, Any]] = []
    for pid in target_ids:
        if pid in builtins and pid not in installed:
            reports.append({
                "id": pid,
                "origin": "builtin",
                "health": "disabled" if pid in disabled else "ready",
                "auth_status": "not_applicable",
                "hints": [],
            })
            continue

        entry = installed[pid]
        hints: list[str] = []

        # 1. Verify-on-exec integrity + yank check (ALWAYS runs, even if disabled!)
        try:
            ver = plugin_registry.verify_plugin_on_exec(pid, config_dir=cfg_dir, state_root=st_root)
        except plugin_registry.PluginYankedError as exc:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "yanked",
                "auth_status": "not_applicable",
                "hints": [str(exc)],
            })
            continue
        except plugin_registry.PluginIntegrityError as exc:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "hash_mismatch",
                "auth_status": "not_applicable",
                "hints": [str(exc)],
            })
            continue
        except plugin_registry.PluginError as exc:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "invalid_manifest",
                "auth_status": "not_applicable",
                "hints": [str(exc)],
            })
            continue

        if pid in disabled:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "disabled",
                "auth_status": "not_applicable",
                "hints": [f"Disabled via plugins state; enable with `offload.py plugin on {pid}`."],
            })
            continue

        inst_dir = pathlib.Path(str(ver.get("install_path") or ver.get("path") or entry.get("install_path") or ""))
        manifest = plugin_registry._read_json_file(inst_dir / "ao-plugin.json", {})
        # 2. Runtime requirements
        missing_rt = False
        for rt in (manifest.get("compatibility") or {}).get("runtimes") or []:
            if isinstance(rt, dict):
                ok_rt, msg_rt = _check_runtime_requirement(rt)
                if not ok_rt:
                    missing_rt = True
                    hints.append(msg_rt)
        if missing_rt:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "runtime_missing",
                "auth_status": "not_applicable",
                "hints": hints,
            })
            continue

        # 3. Circuit breaker check (ONLY open breaker reports `quarantined`)
        cb = plugin_rpc.check_plugin_circuit_breaker(pid, state_dir=st_dir)
        if cb["open"]:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "quarantined",
                "auth_status": "not_applicable",
                "hints": [f"Circuit breaker open ({cb['cooldown_remaining_sec']}s remaining): {cb.get('last_error') or ''}"],
            })
            continue

        # 4. Tier-2 handshake probe (read-only: record_breaker=False so doctor never trips/resets live breaker!)
        transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
        if transport.get("type") == "stdio-rpc":
            cmd = transport.get("command") or []
            allowed_env = ((manifest.get("trust") or {}).get("permissions") or {}).get("env") or []
            try:
                hs = plugin_rpc.invoke_plugin_rpc(
                    plugin_id=pid,
                    plugin_root=inst_dir,
                    expected_tree_sha256=str(entry.get("tree_sha256") or ""),
                    command=list(cmd),
                    plugin_data_dir=plugin_registry.plugin_data_dir(pid, state_root=st_root),
                    method="plugin/handshake",
                    allowed_env_keys=list(allowed_env),
                    state_dir=st_dir,
                    handshake_timeout_sec=timeout_sec,
                    total_timeout_sec=timeout_sec,
                    record_breaker=False,
                )
                auth_st = str(hs.result.get("auth_status") or "not_applicable")
                doc_info = hs.result.get("doctor") if isinstance(hs.result.get("doctor"), dict) else {}
                doc_hints = [str(h) for h in (doc_info.get("hints") or []) if str(h).strip()]
                hints.extend(doc_hints)
                if auth_st in ("needs_login", "expired"):
                    health = "needs_login"
                elif doc_info.get("ok") is False:
                    health = "doctor_unhealthy"
                else:
                    health = "ready"
                reports.append({
                    "id": pid,
                    "origin": "external",
                    "health": health,
                    "auth_status": auth_st,
                    "quota_hint": hs.result.get("quota_hint"),
                    "hints": hints,
                })
            except plugin_rpc.PluginRpcError as exc:
                msg = str(exc)
                if "[PLUGIN_TIMEOUT]" in msg:
                    health = "doctor_timeout"
                elif exc.category == "availability":
                    health = "quota_cooldown"
                elif exc.ao_code == "UNTRUSTED_PLUGIN_MODIFIED":
                    health = "hash_mismatch"
                elif exc.ao_code == "RUNTIME_MISSING":
                    health = "runtime_missing"
                else:
                    health = "doctor_error"
                reports.append({
                    "id": pid,
                    "origin": "external",
                    "health": health,
                    "auth_status": "not_applicable",
                    "hints": [msg],
                })
        else:
            reports.append({
                "id": pid,
                "origin": "external",
                "health": "ready",
                "auth_status": "not_applicable",
                "hints": hints,
            })

    all_ok = all(r["health"] in ("ready", "disabled") for r in reports)
    return {
        "ok": all_ok,
        "count": len(reports),
        "builtin_count": len(builtins),
        "plugins": reports,
    }
