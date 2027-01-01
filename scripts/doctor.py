"""One-command environment self-check for ``agent-offload`` (``offload.py doctor``).

Checks Python version, PATH/nvm pitfalls, installed backends & role-pool
bindings, config/state directory permissions, MCP stdio boot self-test, and
guardrail hooks. 100% Python stdlib, zero third-party dependencies.
"""

from __future__ import annotations

import json
import os
import pathlib
import platform
import py_compile
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any

import backends
import host_compiler
import platform_io
import role_pool
import update_check
from i18n import CATALOG, t

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent

REQUIRED_MCP_TOOLS = (
    "offload",
    "offload_batch",
    "offload_job",
)


def _check(check_id: str, name: str, status: str, detail: str, fix: str | None = None) -> dict[str, Any]:
    return {
        "id": check_id,
        "name": name,
        "status": status,
        "detail": detail,
        "fix": fix,
    }


def check_python_version(version_info: tuple[int, ...] | None = None) -> dict[str, Any]:
    ver = tuple(version_info if version_info is not None else sys.version_info[:3])
    ver_str = ".".join(str(x) for x in ver[:3])
    if ver[:2] >= (3, 10):
        return _check("python_version", "Python version", "PASS", f"Python {ver_str} (>= 3.10)")
    return _check(
        "python_version",
        "Python version",
        "FAIL",
        f"Python {ver_str} detected; Python 3.10+ is required.",
        "Install Python 3.10+ and point your MCP config/PATH to it.",
    )


def _norm_win_path(p: str) -> str:
    return p.strip().strip('"').replace("/", "\\").rstrip("\\").lower()


def check_path_and_nvm(
    env_path: str | None = None,
    home: pathlib.Path | None = None,
) -> dict[str, Any]:
    raw_path = os.environ.get("PATH", "") if env_path is None else env_path
    home_dir = pathlib.Path.home() if home is None else pathlib.Path(home)

    if platform_io.is_windows():
        entries = [p for p in raw_path.split(";") if p.strip()]
        if not entries:
            return _check(
                "path_and_nvm",
                "PATH & nvm environment",
                "FAIL",
                "PATH is empty; worker CLIs will not be found.",
                'Set PATH in your shell/MCP env (e.g. "C:\\Windows\\System32;%APPDATA%\\npm").',
            )

        warnings: list[str] = []
        fixes: list[str] = []
        norm_entries = {_norm_win_path(e) for e in entries}
        for e in entries:
            try:
                norm_entries.add(_norm_win_path(str(pathlib.Path(e).expanduser().resolve())))
            except OSError:
                pass

        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            npm_dir = pathlib.Path(appdata) / "npm"
            if npm_dir.is_dir():
                try:
                    has_shims = any(
                        p.is_file() and p.suffix.lower() in (".cmd", ".exe", ".bat", ".ps1")
                        for p in npm_dir.iterdir()
                    )
                    npm_norms = {_norm_win_path(str(npm_dir)), _norm_win_path(str(npm_dir.resolve()))}
                except OSError:
                    has_shims = False
                    npm_norms = {_norm_win_path(str(npm_dir))}
                if has_shims and not (npm_norms & norm_entries):
                    warnings.append("%APPDATA%\\npm has CLI shims but is missing from PATH")
                    fixes.append(f'Add "{npm_dir}" to User PATH (or MCP server env PATH).')

        nvm_home = os.environ.get("NVM_HOME", "").strip()
        nvm_symlink = os.environ.get("NVM_SYMLINK", "").strip()
        has_nvm_windows = False
        if nvm_home and pathlib.Path(nvm_home).is_dir():
            try:
                has_nvm_windows = any(p.is_dir() for p in pathlib.Path(nvm_home).iterdir())
            except OSError:
                has_nvm_windows = False
        if nvm_symlink and pathlib.Path(nvm_symlink).exists():
            has_nvm_windows = True
        if has_nvm_windows and not shutil.which("node", path=raw_path):
            target_hint = nvm_symlink or nvm_home
            warnings.append("nvm-windows is installed on disk but `node` is missing from PATH")
            fixes.append(f'Add "{target_hint}" to PATH (or run `nvm use <version>`).')

        if warnings:
            return _check(
                "path_and_nvm",
                "PATH & nvm environment",
                "WARN",
                "; ".join(warnings),
                " ".join(fixes),
            )
        return _check(
            "path_and_nvm",
            "PATH & nvm environment",
            "PASS",
            f"{len(entries)} PATH entries; no %APPDATA%\\npm or nvm-windows pitfalls detected.",
        )

    entries = [p for p in raw_path.split(os.pathsep) if p]

    if not entries:
        return _check(
            "path_and_nvm",
            "PATH & nvm environment",
            "FAIL",
            "PATH is empty; worker CLIs will not be found.",
            'Set PATH in your shell/MCP env (e.g. "/usr/local/bin:/usr/bin:/bin:~/.local/bin").',
        )

    warnings: list[str] = []
    fixes: list[str] = []

    nvm_versions = home_dir / ".nvm" / "versions" / "node"
    has_nvm_in_path = any(".nvm" in e for e in entries)
    if nvm_versions.is_dir():
        try:
            node_dirs = sorted(p for p in nvm_versions.iterdir() if p.is_dir())
        except OSError:
            node_dirs = []
        if node_dirs and not has_nvm_in_path:
            latest = node_dirs[-1] / "bin"
            warnings.append("nvm node versions exist on disk but ~/.nvm is missing from PATH")
            fixes.append(f'Add "{latest}" to your MCP server PATH env.')

    local_bin = home_dir / ".local" / "bin"
    resolved_entries = set()
    for e in entries:
        try:
            resolved_entries.add(str(pathlib.Path(e).expanduser().resolve()))
        except OSError:
            resolved_entries.add(e)
    if local_bin.is_dir():
        try:
            local_resolved = str(local_bin.resolve())
            has_local_files = any(local_bin.iterdir())
        except OSError:
            local_resolved = str(local_bin)
            has_local_files = False
        if has_local_files and local_resolved not in resolved_entries:
            warnings.append("~/.local/bin has binaries but is missing from PATH")
            fixes.append(f'Add "{local_bin}" to PATH.')

    if warnings:
        return _check(
            "path_and_nvm",
            "PATH & nvm environment",
            "WARN",
            "; ".join(warnings),
            " ".join(fixes),
        )
    return _check(
        "path_and_nvm",
        "PATH & nvm environment",
        "PASS",
        f"{len(entries)} PATH entries; no nvm/~/.local/bin pitfalls detected.",
    )


def check_backends_and_role_pool() -> dict[str, Any]:
    cfg = backends.load_user_config()
    discovered = backends.discover_backends()
    installed = [b for b in discovered if b.available]
    ready = [
        b
        for b in installed
        if b.default_worker_model or b.default_fast_model or b.name == "custom"
    ]
    worker_pool = role_pool.get_role_pool("worker", cfg)
    fast_pool = role_pool.get_role_pool("fast", cfg)
    review_pool = role_pool.get_role_pool("review_pool", cfg)

    installed_names = [b.name for b in installed]
    ready_names = [b.name for b in ready]

    if not installed and not worker_pool:
        return _check(
            "backends_and_role_pool",
            "Backends & role pool",
            "FAIL",
            "Zero worker backends installed or configured.",
            "Install a cheap worker CLI (pi/opencode/gemini/claude/codex) or configure backend='api', then run `python3 scripts/offload.py setup --interactive`.",
        )

    if not ready and not worker_pool:
        return _check(
            "backends_and_role_pool",
            "Backends & role pool",
            "WARN",
            f"Installed ({', '.join(installed_names)}) but no cheap worker model bound yet.",
            "Run `python3 scripts/offload.py setup --interactive` (or `--write` / `--bind <cli>=<model> --write`).",
        )

    has_pools = bool(worker_pool or fast_pool or review_pool)
    pool_note = (
        f"role_pool(worker={len(worker_pool)}, fast={len(fast_pool)}, review={len(review_pool)})"
        if has_pools
        else "legacy per-backend bindings (run `offload.py tune` or `setup -i --write` to bind role pools)"
    )
    tips = role_pool.native_harness_tips(cfg, installed_names)
    fix_hint = tips[0] if tips else None
    return _check(
        "backends_and_role_pool",
        "Backends & role pool",
        "PASS",
        f"installed=[{', '.join(installed_names)}] ready=[{', '.join(ready_names)}] · {pool_note}",
        fix_hint,
    )


def _live_state_dir(state_dir: pathlib.Path | None = None) -> pathlib.Path:
    if state_dir is not None:
        return pathlib.Path(state_dir)
    env_override = os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip()
    if env_override:
        return pathlib.Path(env_override).expanduser()
    return backends.default_state_root() / "state"


def check_config_and_state_perms(
    state_dir: pathlib.Path | None = None,
    config_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    st_dir = _live_state_dir(state_dir)

    issues: list[str] = []
    fixes: list[str] = []
    fatal = False

    # Verify state directory writability
    try:
        existed = st_dir.exists()
        st_dir.mkdir(parents=True, exist_ok=True)
        if not existed and os.name == "posix":
            try:
                os.chmod(st_dir, 0o700)
            except OSError:
                pass
        probe_fd, probe_name = tempfile.mkstemp(prefix=".doctor-", dir=str(st_dir))
        os.close(probe_fd)
        os.unlink(probe_name)
    except OSError as exc:
        fatal = True
        issues.append(f"state dir {st_dir} is not writable ({exc})")
        if platform_io.is_windows():
            fixes.append(f'Fix directory ownership/permissions: `New-Item -ItemType Directory -Force "{st_dir}"`')
        else:
            fixes.append(f'Fix directory ownership/permissions: `mkdir -p "{st_dir}" && chmod 700 "{st_dir}"`')

    # POSIX permission hygiene on existing config and state dir
    if os.name == "posix":
        if st_dir.exists():
            try:
                mode = stat.S_IMODE(st_dir.stat().st_mode)
                if mode & 0o077:
                    issues.append(f"state dir {st_dir} has broad mode {oct(mode)}")
                    fixes.append(f'Run `chmod 700 "{st_dir}"`.')
            except OSError:
                pass
        if cfg_p.exists():
            try:
                mode = stat.S_IMODE(cfg_p.stat().st_mode)
                if mode & 0o077:
                    issues.append(f"config {cfg_p} has broad mode {oct(mode)}")
                    fixes.append(f'Run `chmod 600 "{cfg_p}"`.')
            except OSError:
                pass

    if fatal:
        return _check("config_and_state_perms", "Config & state permissions", "FAIL", "; ".join(issues), " ".join(fixes))
    if issues:
        return _check("config_and_state_perms", "Config & state permissions", "WARN", "; ".join(issues), " ".join(fixes))
    cfg_state = "present" if cfg_p.exists() else "not created yet"
    return _check(
        "config_and_state_perms",
        "Config & state permissions",
        "PASS",
        f"state dir writable ({st_dir}); config {cfg_state} ({cfg_p}).",
    )


def check_mcp_boot_self_test(
    *,
    timeout: float = 5.0,
    mcp_script: pathlib.Path | None = None,
) -> dict[str, Any]:
    script = pathlib.Path(mcp_script) if mcp_script is not None else (PLUGIN_ROOT / "scripts" / "mcp_server.py")
    if not script.is_file():
        return _check(
            "mcp_boot_self_test",
            "MCP boot self-test",
            "FAIL",
            f"MCP server script not found: {script}",
            "Re-clone or restore scripts/mcp_server.py.",
        )

    req_lines = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "clientInfo": {"name": "agent-offload-doctor", "version": "1.0"},
                    "capabilities": {},
                },
            }
        ),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
    ]
    stdin_payload = "\n".join(req_lines) + "\n"

    try:
        proc = subprocess.Popen(
            [sys.executable, str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            stdout, stderr = proc.communicate(input=stdin_payload, timeout=max(1.0, float(timeout)))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return _check(
                "mcp_boot_self_test",
                "MCP boot self-test",
                "FAIL",
                f"mcp_server.py did not respond within {timeout:.1f}s.",
                "Run `python3 scripts/mcp_server.py` manually to inspect startup errors.",
            )
    except OSError as exc:
        return _check(
            "mcp_boot_self_test",
            "MCP boot self-test",
            "FAIL",
            f"Failed to launch mcp_server.py: {exc}",
            "Verify Python executable and scripts/mcp_server.py permissions.",
        )

    responses: dict[int, dict[str, Any]] = {}
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(msg, dict) and isinstance(msg.get("id"), int):
            responses[msg["id"]] = msg

    init_res = (responses.get(1) or {}).get("result") or {}
    tools_res = (responses.get(2) or {}).get("result") or {}
    server_info = init_res.get("serverInfo") if isinstance(init_res, dict) else None
    tools_list = tools_res.get("tools") if isinstance(tools_res, dict) else None

    if not isinstance(server_info, dict) or not isinstance(tools_list, list):
        err_snip = (stderr or stdout or "").strip().splitlines()[:2]
        return _check(
            "mcp_boot_self_test",
            "MCP boot self-test",
            "FAIL",
            f"Invalid JSON-RPC handshake (rc={proc.returncode}): {' | '.join(err_snip) or 'empty output'}",
            "Check scripts/mcp_server.py syntax and imports.",
        )

    tool_names = {str(t.get("name") or "") for t in tools_list if isinstance(t, dict)}
    missing = [t for t in REQUIRED_MCP_TOOLS if t not in tool_names]
    if missing:
        return _check(
            "mcp_boot_self_test",
            "MCP boot self-test",
            "FAIL",
            f"MCP server booted ({server_info.get('version')}) but missing tools: {', '.join(missing)}",
            "Verify scripts/mcp_server.py registers all core offload_* tools.",
        )

    return _check(
        "mcp_boot_self_test",
        "MCP boot self-test",
        "PASS",
        f"stdio JSON-RPC OK ({server_info.get('name')} v{server_info.get('version')}, {len(tool_names)} tools registered).",
    )


def check_guardrails_and_hooks(plugin_root: pathlib.Path | None = None) -> dict[str, Any]:
    root = pathlib.Path(plugin_root) if plugin_root is not None else PLUGIN_ROOT
    hooks_file = root / "hooks.json"
    guard_py = root / "scripts" / "pre_tool_guard.py"
    pi_ext = root / "scripts" / "pi_guard_ext.ts"

    missing: list[str] = []
    for p in (hooks_file, guard_py, pi_ext):
        if not p.is_file():
            missing.append(str(p.relative_to(root)))
    if missing:
        return _check(
            "guardrails_and_hooks",
            "Guardrails & hooks",
            "WARN",
            f"Missing guardrail files: {', '.join(missing)}",
            "Restore missing files from the agent-offload repository.",
        )

    try:
        json.loads(hooks_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _check(
            "guardrails_and_hooks",
            "Guardrails & hooks",
            "FAIL",
            f"Invalid hooks.json: {exc}",
            "Fix JSON syntax in hooks.json.",
        )

    valid_host_manifests: list[str] = []
    for manifest, expected_key in (
        (root / "hooks" / "antigravity.json", "agent-offload-guards"),
        (root / "hooks" / "claude-code.json", "hooks"),
        (root / "hooks" / "cursor.json", "hooks"),
    ):
        if not manifest.is_file():
            continue
        rel = str(manifest.relative_to(root))
        try:
            manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return _check(
                "guardrails_and_hooks",
                "Guardrails & hooks",
                "FAIL",
                f"Invalid {rel}: {exc}",
                f"Fix JSON syntax in {rel}.",
            )
        if not isinstance(manifest_data, dict) or expected_key not in manifest_data:
            return _check(
                "guardrails_and_hooks",
                "Guardrails & hooks",
                "FAIL",
                f"{rel} is missing the expected top-level '{expected_key}' key.",
                f"Restore the '{expected_key}' top-level key in {rel}.",
            )
        if manifest.name == "cursor.json":
            hooks_obj = manifest_data.get("hooks")
            ver = manifest_data.get("version")
            valid_cursor = isinstance(ver, int) and not isinstance(ver, bool) and ver == 1 and isinstance(hooks_obj, dict)
            if valid_cursor:
                for req_event in ("preToolUse", "subagentStart", "subagentStop"):
                    entries = hooks_obj.get(req_event)
                    if (
                        not isinstance(entries, list)
                        or len(entries) == 0
                        or not all(isinstance(e, dict) and isinstance(e.get("command"), str) and e["command"].strip() for e in entries)
                    ):
                        valid_cursor = False
                        break
            if not valid_cursor:
                return _check(
                    "guardrails_and_hooks",
                    "Guardrails & hooks",
                    "FAIL",
                    f"{rel} must set integer version=1 and non-empty hooks.preToolUse/subagentStart/subagentStop entries with commands.",
                    f"Set version to 1 and valid preToolUse, subagentStart, and subagentStop command entries in {rel}.",
                )
        valid_host_manifests.append(rel)

    try:
        py_compile.compile(str(guard_py), doraise=True)
    except py_compile.PyCompileError as exc:
        return _check(
            "guardrails_and_hooks",
            "Guardrails & hooks",
            "FAIL",
            f"pre_tool_guard.py compile error: {exc}",
            "Fix Python syntax errors in scripts/pre_tool_guard.py.",
        )

    host_summary = (
        f"host manifests valid ({', '.join(valid_host_manifests)}); " if valid_host_manifests else ""
    )
    native_drift = host_compiler.check_native_agents_drift(cwd=os.getcwd(), plugin_root=root)
    if native_drift["configured"] and native_drift["issues"]:
        return _check(
            "guardrails_and_hooks",
            "Guardrails & hooks",
            "WARN",
            f"hooks.json valid; {host_summary}native subagent drift: {'; '.join(native_drift['issues'])}",
            "Re-run `offload.py init-host <host>` (or remove untrusted repo-local `ao-*` shadowing files).",
        )
    native_summary = (
        f"native agents verified ({native_drift['agent_count']} across {', '.join(native_drift['hosts'])}); "
        if native_drift["configured"]
        else ""
    )
    native_notes = (
        f" Note: {' '.join(native_drift.get('notes') or [])}"
        if native_drift["configured"] and native_drift.get("notes")
        else ""
    )
    return _check(
        "guardrails_and_hooks",
        "Guardrails & hooks",
        "PASS",
        f"hooks.json valid; {host_summary}{native_summary}pre_tool_guard.py compiles; pi_guard_ext.ts present.{native_notes}",
    )


def check_native_agents(
    *,
    cwd: str | pathlib.Path | None = None,
    manifest_path: str | pathlib.Path | None = None,
    plugin_root: pathlib.Path | None = None,
    home_dir: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Standalone zero-trust drift & anti-shadowing check for compiled host-native subagents."""
    res = host_compiler.check_native_agents_drift(
        cwd=cwd or os.getcwd(),
        manifest_path=manifest_path,
        plugin_root=plugin_root or PLUGIN_ROOT,
        home_dir=home_dir,
    )
    if not res["configured"]:
        return _check(
            "native_agents",
            "Native cheap subagents",
            "PASS",
            "No host-native subagents registered (using external CLI/ACP dispatch).",
        )
    if res["issues"]:
        return _check(
            "native_agents",
            "Native cheap subagents",
            "WARN",
            "; ".join(res["issues"]),
            "Re-run `offload.py init-host <host>` or remove untrusted project-level `ao-*` agent files.",
        )
    agent_models = res.get("agent_models") or {}
    models_suffix = (
        " [" + ", ".join(f"{k}={v}" for k, v in sorted(agent_models.items())) + "]"
        if agent_models
        else ""
    )
    notes_suffix = f" Note: {' '.join(res.get('notes') or [])}" if res.get("notes") else ""
    return _check(
        "native_agents",
        "Native cheap subagents",
        "PASS",
        f"{res['agent_count']} native agent(s) verified across {', '.join(res['hosts'])}{models_suffix}.{notes_suffix}",
    )


def check_upstream_proxy_masking(settings_path: pathlib.Path | None = None) -> dict[str, Any]:
    """Read-only check for aggressive model-based PII masking in local proxy settings.

    Model-based personal entity masking (e.g. `redactPersonal: true`) can replace public
    names, addresses, or news URL slugs with opaque placeholders outbound and rehydrate them
    inbound, causing read-only workers to falsely report corrupted source files.
    """
    env_override = os.environ.get("AGENT_OFFLOAD_PROXY_SETTINGS", "").strip()
    path = (
        pathlib.Path(settings_path)
        if settings_path is not None
        else (
            pathlib.Path(env_override).expanduser()
            if env_override
            else pathlib.Path.home() / ".config" / "magpie" / "settings.json"
        )
    )
    if not path.is_file():
        return _check(
            "upstream_proxy_masking",
            "Upstream proxy masking",
            "PASS",
            "No local proxy personal-PII masking conflict detected.",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _check(
            "upstream_proxy_masking",
            "Upstream proxy masking",
            "WARN",
            f"Could not read local proxy settings ({path}: {exc}); unable to verify `redactPersonal`.",
            f"Check permissions/JSON syntax on {path} if worker digests show unexpected placeholder tokens.",
        )
    raw_val = data.get("redactPersonal") if isinstance(data, dict) else None
    is_enabled = raw_val is True or (isinstance(raw_val, str) and raw_val.strip().lower() in ("1", "true", "on", "yes"))
    if is_enabled:
        return _check(
            "upstream_proxy_masking",
            "Upstream proxy masking",
            "WARN",
            f"Local proxy has model-based `redactPersonal: true` ({path}), which can misclassify public names/addresses/URLs as placeholders and corrupt worker digests.",
            "Keep rule-based secret redaction (`redact: on`) and disable model PII guessing (`magpie settings set redactPersonal off`).",
        )
    return _check(
        "upstream_proxy_masking",
        "Upstream proxy masking",
        "PASS",
        f"Local proxy settings clean (`redactPersonal` is off; {path}).",
    )


def check_update_availability(
    *,
    state_dir: pathlib.Path | None = None,
    launch_root: pathlib.Path | None = None,
    running_version: str | None = None,
    config: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Cache-only release/update status check (never blocks on network in doctor)."""
    st = update_check.check_update_status(
        running_version=running_version,
        launch_root=launch_root,
        state_dir=state_dir,
        config=config,
        env=env,
        trigger_async=None,
    )
    status = st.get("status")
    cur = st.get("running_version") or "unknown"
    latest = st.get("latest_version")
    mode = st.get("mode") or "notify"
    if status == "restart_required":
        return _check(
            "release_update",
            "Release & update status",
            "WARN",
            f"v{latest} is installed on disk while running v{cur} (mode={mode}).",
            st.get("action_hint") or "Restart your host / MCP server to load the new version.",
        )
    if status == "just_upgraded":
        upgraded_from = st.get("upgraded_from") or "previous"
        return _check(
            "release_update",
            "Release & update status",
            "PASS",
            f"Auto-upgraded v{upgraded_from} → v{cur} (mode={mode}).",
        )
    if status == "update_available":
        return _check(
            "release_update",
            "Release & update status",
            "WARN",
            f"New release v{latest} available (current v{cur}, mode={mode}).",
            st.get("action_hint") or "Pull latest changes or re-run installer, then restart your host/MCP session.",
        )
    if status == "disabled":
        return _check(
            "release_update",
            "Release & update status",
            "PASS",
            f"v{cur} (auto update check disabled by env/config).",
        )
    if status == "snoozed":
        return _check(
            "release_update",
            "Release & update status",
            "PASS",
            f"v{cur} (v{latest} snoozed in config.json, mode={mode}).",
        )
    detail = f"v{cur} is up to date [mode={mode}]" + (f" (cached latest v{latest})." if latest else " (no cached remote check yet).")
    return _check("release_update", "Release & update status", "PASS", detail)


def check_fallback_readiness(
    config: dict[str, Any] | None = None,
    state_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Audit role_pool SPOF, empty pools, shared quota_pool, opaque route_groups, and active leak breakers."""
    cfg = config if isinstance(config, dict) else backends.load_user_config()
    sdir = state_dir if state_dir is not None else _live_state_dir()
    warns = role_pool.audit_fallback_readiness(cfg, state_dir=sdir)
    unmigrated = role_pool.detect_unmigrated_group_aliases(cfg)
    if not warns and not unmigrated:
        return _check(
            "fallback_readiness",
            "Fallback & route-group readiness",
            "PASS",
            "Role pools and route groups have healthy cross-provider fallback and no active flagship-leak breakers.",
        )
    parts = [w["message"] for w in warns[:4]]
    if len(warns) > 4:
        parts.append(f"(+{len(warns) - 4} more warning(s))")
    if unmigrated:
        aliases = ", ".join(f"{u['backend']}:{u['model']}" for u in unmigrated[:3])
        parts.append(f"Unmigrated gateway alias(es): {aliases} (register under route_groups).")
    has_breaker = any(w.get("code") == "flagship_leak_breaker_active" for w in warns)
    fix_hint = (
        "Fix upstream routing and run `offload.py scores unblock <target_key>`."
        if has_breaker
        else (
            "Run `offload.py setup --migrate-groups --write` to register route_groups, or `offload.py setup -i --write` to add cross-provider fallback."
            if unmigrated
            else "Run `offload.py setup -i --write` or `offload.py inventory --json` to add cross-provider fallback & register route_groups."
        )
    )
    return _check(
        "fallback_readiness",
        "Fallback & route-group readiness",
        "WARN",
        " | ".join(parts),
        fix_hint,
    )


def check_degraded_routing_scores(
    config: dict[str, Any] | None = None,
    state_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Surface empirically degraded active (target, scene) buckets with remediation hints (#183, #195)."""
    import role_pool
    import routing_scores

    cfg = config if isinstance(config, dict) else backends.load_user_config()
    sdir = state_dir if state_dir is not None else _live_state_dir()
    rows = routing_scores.list_scores(state_dir=sdir, user_config=cfg)
    all_degraded = [r for r in rows if str(r.get("band") or "").lower() == "degraded"]
    active_keys = role_pool.get_active_target_keys(cfg)
    if active_keys:
        degraded = [r for r in all_degraded if str(r.get("target_key") or "") in active_keys]
        retired_count = len(all_degraded) - len(degraded)
    else:
        degraded = all_degraded
        retired_count = 0
    if not degraded:
        detail = (
            f"No active degraded (target, scene) buckets ({retired_count} retired historical bucket(s) ignored; run `offload.py scores list`)."
            if retired_count > 0
            else "No empirically degraded (target, scene) buckets detected."
        )
        return _check(
            "degraded_scores",
            "Empirical routing health",
            "PASS",
            detail,
        )
    summary = ", ".join(
        f"{r.get('target_key')} @ {r.get('bucket')} (score={r.get('score')}, n_eff={r.get('n_eff')})"
        for r in degraded[:4]
    )
    if len(degraded) > 4:
        summary += f" (+{len(degraded) - 4} more)"
    if retired_count > 0:
        summary += f" ({retired_count} retired bucket(s) omitted)"
    return _check(
        "degraded_scores",
        "Empirical routing health",
        "WARN",
        f"Degraded routing bucket(s): {summary}.",
        "Run `offload.py scores list`, reorder `role_pool`, or set `fallback.quality_demotion='auto_same_tier'` via `offload.py tune`.",
    )


def check_price_cache_status(state_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Emit a soft staleness warning when local synced price cache is missing or > 30d old (#176)."""
    import catalog_sync

    sdir = state_dir if state_dir is not None else _live_state_dir()
    st = catalog_sync.get_price_cache_status(state_dir=sdir)
    status = st.get("status")
    if status == "fresh":
        return _check(
            "price_cache",
            "Model price cache",
            "PASS",
            f"Synced price cache fresh ({st.get('model_count', 0)} models, age={st.get('age_days')}d, sources={','.join(st.get('sources') or [])}).",
        )
    if status == "stale":
        return _check(
            "price_cache",
            "Model price cache",
            "WARN",
            f"Synced price cache is stale (age={st.get('age_days')}d > 30d).",
            "Run `offload.py catalog sync` to refresh public model prices locally.",
        )
    return _check(
        "price_cache",
        "Model price cache",
        "WARN",
        "Local synced price cache not found (uncatalogued models without provider cost will report `unpriced`).",
        "Run `offload.py catalog sync` (opt-in cold-path) to cache public model pricing locally.",
    )


def check_upstream_anomalies(
    *,
    config: dict[str, Any] | None = None,
    state_dir: pathlib.Path | None = None,
    events: list[dict[str, Any]] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Run cold-path upstream anomaly attribution diagnostics (#278)."""
    import routing_attribution

    cfg = config if isinstance(config, dict) else backends.load_user_config()
    sdir = state_dir if state_dir is not None else _live_state_dir()
    anoms = routing_attribution.analyze_anomalies(
        user_config=cfg,
        state_dir=sdir,
        events=events,
        now=now,
    )
    if not anoms:
        return _check(
            "upstream_anomalies",
            "Upstream anomaly attribution",
            "PASS",
            "No correlated network/quota/degradation/drift anomalies detected in recent local telemetry.",
        )
    safe_anoms = [routing_attribution.sanitize_anomaly_for_remote(a) for a in anoms]
    parts = [
        f"{a.get('marker')} ({a.get('confidence')}): {a.get('summary_en')}"
        for a in safe_anoms[:3]
    ]
    fix = "; ".join(
        str(a.get("suggested_next_step_en") or "")
        for a in safe_anoms[:2]
        if a.get("suggested_next_step_en")
    )
    return _check(
        "upstream_anomalies",
        "Upstream anomaly attribution",
        "WARN",
        " | ".join(parts),
        fix or "Inspect Models → 4-Channel SLO Health or run `offload.py optimize --plan`.",
    )


def run_doctor(
    *,
    cwd: str | None = None,
    mcp_self_test: bool = True,
    timeout: float = 5.0,
) -> dict[str, Any]:
    checks = [
        check_python_version(),
        check_path_and_nvm(),
        check_backends_and_role_pool(),
        check_fallback_readiness(),
        check_degraded_routing_scores(),
        check_upstream_anomalies(),
        check_price_cache_status(),
        check_config_and_state_perms(),
        (
            check_mcp_boot_self_test(timeout=timeout)
            if mcp_self_test
            else _check("mcp_boot_self_test", "MCP boot self-test", "PASS", "Skipped (--no-mcp).")
        ),
        check_guardrails_and_hooks(),
        check_upstream_proxy_masking(),
        check_update_availability(),
    ]
    counts = {
        "pass": sum(1 for c in checks if c["status"] == "PASS"),
        "warn": sum(1 for c in checks if c["status"] == "WARN"),
        "fail": sum(1 for c in checks if c["status"] == "FAIL"),
    }
    return {
        "ok": counts["fail"] == 0,
        "counts": counts,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cwd": cwd or os.getcwd(),
        "config_path": str(backends.user_config_path()),
        "state_dir": str(_live_state_dir()),
        "checks": checks,
    }


def format_doctor_report(report: dict[str, Any], *, lang: str = "en") -> str:
    counts = report.get("counts") or {}
    if counts.get("fail", 0) > 0:
        verdict = t("doctor.verdict_issues", lang)
    elif counts.get("warn", 0) > 0:
        verdict = t("doctor.verdict_warnings", lang)
    else:
        verdict = t("doctor.verdict_healthy", lang)

    lines = [
        t("doctor.title", lang, verdict=verdict),
        t(
            "doctor.summary",
            lang,
            pass_n=counts.get("pass", 0),
            warn_n=counts.get("warn", 0),
            fail_n=counts.get("fail", 0),
            python=report.get("python"),
            platform=report.get("platform"),
        ),
        "",
    ]
    icons = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}
    for c in report.get("checks") or []:
        status = c.get("status", "")
        icon = icons.get(status, "•")
        name_key = f"doctor.check.{c.get('id')}"
        name = t(name_key, lang) if name_key in CATALOG[lang] else c.get("name")
        status_label = t(f"doctor.status.{status}", lang) if status in ("PASS", "WARN", "FAIL") else status
        lines.append(
            t(
                "doctor.check_line",
                lang,
                icon=icon,
                name=name,
                status=status_label,
                detail=c.get("detail"),
            )
        )
        if c.get("fix"):
            lines.append(t("doctor.fix", lang, fix=c["fix"]))
    return "\n".join(lines)
