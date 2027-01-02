#!/usr/bin/env python3
"""Safe, idempotent one-click uninstaller for ``agent-offload`` (#115).

Pure stdlib leaf module (imports only lower-layer leaf modules: ``backends``,
``guard_policy``, ``host_compiler``, ``i18n``, ``platform_io``; never imports
``runner``, ``offload``, ``jobs``, ``council``, ``mcp_server``, or ``ui``).

Guarantees:
- Surgical JSON editing: strips ONLY ``agent-offload``-owned hook and MCP entries
  from shared host config files (preserving unrelated user hooks/settings verbatim,
  with one-time ``.bak`` backups and atomic replacement).
- Safe-by-default data preservation: keeps ``~/.config/agent-offload`` and
  ``~/.local/state/agent-offload`` unless ``purge=True`` (``--purge``).
- Dev-checkout protection: never deletes a git working tree outside the managed
  install directory or any git repository with uncommitted changes / unpushed work.
- True ``--dry-run``: previews every planned modification/deletion with zero writes.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import backends  # noqa: E402
import guard_policy  # noqa: E402
import host_compiler  # noqa: E402
import i18n  # noqa: E402  # eager import so self-removal of managed install dir never fails lazily
import platform_io  # noqa: E402

ALL_HOSTS: tuple[str, ...] = ("cursor", "claude-code", "codex", "antigravity")


def _is_ao_hook_command(cmd: Any) -> bool:
    if not isinstance(cmd, str):
        return False
    low = cmd.lower().replace("\\", "/")
    return "pre_tool_guard.py" in low


def _is_ao_hook_entry(entry: Any) -> bool:
    """Return True if a host hook entry belongs solely to agent-offload."""
    if not isinstance(entry, dict):
        return False
    if _is_ao_hook_command(entry.get("command")):
        return True
    nested = entry.get("hooks")
    if isinstance(nested, list) and nested:
        return all(isinstance(h, dict) and _is_ao_hook_command(h.get("command")) for h in nested)
    return False


def _filter_hook_entry(entry: Any) -> tuple[Any | None, bool]:
    """Strip AO sub-hooks from a hook entry; return (remaining_entry_or_None, changed)."""
    if not isinstance(entry, dict):
        return entry, False
    if _is_ao_hook_command(entry.get("command")):
        return None, True
    nested = entry.get("hooks")
    if isinstance(nested, list):
        kept = [h for h in nested if not (isinstance(h, dict) and _is_ao_hook_command(h.get("command")))]
        if len(kept) != len(nested):
            if not kept:
                return None, True
            updated = dict(entry)
            updated["hooks"] = kept
            return updated, True
    return entry, False


def _strip_ao_from_hooks_json(
    path: pathlib.Path,
    *,
    dry_run: bool,
    errors: list[str] | None = None,
) -> tuple[bool, list[str], str | None]:
    """Surgically strip AO-owned entries from a host hooks/settings JSON file.

    Returns ``(changed, removed_descriptions, backup_path)``. Read/parse failures are
    recorded into ``errors`` (when provided) instead of being silently swallowed.
    """
    if not path.is_file():
        return False, [], None
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        if errors is not None:
            errors.append(f"failed to read/parse {path}: {type(exc).__name__}: {exc}")
        return False, [], None
    if not isinstance(data, dict):
        if errors is not None:
            errors.append(f"failed to read/parse {path}: expected a JSON object at top level")
        return False, [], None

    changed = False
    removed_desc: list[str] = []

    # 1) Strip AO entries inside top-level `hooks` dict (Cursor / Claude Code / Codex / Antigravity)
    hooks_obj = data.get("hooks")
    if isinstance(hooks_obj, dict):
        new_hooks: dict[str, Any] = {}
        for event_name, entries in hooks_obj.items():
            if not isinstance(entries, list):
                new_hooks[event_name] = entries
                continue
            kept_entries: list[Any] = []
            removed_here = 0
            for item in entries:
                filtered, item_changed = _filter_hook_entry(item)
                if item_changed:
                    changed = True
                    if filtered is None:
                        removed_here += 1
                    else:
                        removed_here += 1
                        kept_entries.append(filtered)
                else:
                    kept_entries.append(item)
            if removed_here:
                removed_desc.append(f"hooks.{event_name} (-{removed_here})")
            if kept_entries or not removed_here:
                new_hooks[event_name] = kept_entries
        if changed:
            data["hooks"] = new_hooks

    # 2) Strip top-level `mcpServers["agent-offload"]` if present in the same JSON
    mcp_servers = data.get("mcpServers")
    if isinstance(mcp_servers, dict) and "agent-offload" in mcp_servers:
        changed = True
        removed_desc.append("mcpServers.agent-offload")
        new_mcp = dict(mcp_servers)
        new_mcp.pop("agent-offload", None)
        data["mcpServers"] = new_mcp

    # 3) Strip project-scoped `projects.<path>.mcpServers["agent-offload"]` (Claude Code ~/.claude.json)
    projects_obj = data.get("projects")
    if isinstance(projects_obj, dict):
        new_projects = dict(projects_obj)
        proj_changed = False
        for proj_key, proj_val in projects_obj.items():
            if not isinstance(proj_val, dict):
                continue
            pmcp = proj_val.get("mcpServers")
            if isinstance(pmcp, dict) and "agent-offload" in pmcp:
                proj_changed = True
                changed = True
                removed_desc.append(f"projects[{proj_key}].mcpServers.agent-offload")
                upd_proj = dict(proj_val)
                upd_pmcp = dict(pmcp)
                upd_pmcp.pop("agent-offload", None)
                upd_proj["mcpServers"] = upd_pmcp
                new_projects[proj_key] = upd_proj
        if proj_changed:
            data["projects"] = new_projects

    if not changed:
        return False, [], None

    bak_path: str | None = None
    if not dry_run:
        bak = path.with_name(path.name + ".bak")
        if not bak.exists():
            shutil.copy2(path, bak)
            bak_path = str(bak)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            platform_io.atomic_replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    return True, removed_desc, bak_path


def _is_git_repo_dirty_or_unpushed(repo_dir: pathlib.Path) -> tuple[bool, str]:
    """Return ``(protected, reason)`` if repo_dir has uncommitted edits, local-only work, or is a git worktree."""
    git_entry = repo_dir / ".git"
    if not git_entry.exists():
        return False, ""
    if git_entry.is_file():
        return True, "git worktree/submodule checkout (protected)"
    try:
        st = subprocess.run(
            ["git", "-C", str(repo_dir), "--no-optional-locks", "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if st.returncode != 0:
            return True, "unable to verify git status (fail-closed)"
        if st.stdout.strip():
            return True, "git checkout has uncommitted changes"
    except Exception:
        return True, "unable to verify git cleanliness (fail-closed)"
    try:
        ahead = subprocess.run(
            ["git", "-C", str(repo_dir), "--no-optional-locks", "rev-list", "--count", "@{u}..HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if ahead.returncode == 0:
            if int((ahead.stdout or "0").strip() or "0") > 0:
                return True, "git checkout has unpushed commits"
            return False, ""
        # No upstream tracking branch: allow cleanup only if HEAD matches an origin ref; otherwise fail-closed
        head_sha = subprocess.run(
            ["git", "-C", str(repo_dir), "--no-optional-locks", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        origin_refs = subprocess.run(
            ["git", "-C", str(repo_dir), "--no-optional-locks", "for-each-ref", "--format=%(objectname)", "refs/remotes/origin/"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if head_sha.returncode == 0 and origin_refs.returncode == 0:
            cur = head_sha.stdout.strip()
            if cur and cur in set(origin_refs.stdout.splitlines()):
                return False, ""
        return True, "git checkout has no matching upstream ref (fail-closed)"
    except Exception:
        return True, "unable to verify git upstream state (fail-closed)"


def _default_managed_install_dir(home: pathlib.Path) -> pathlib.Path:
    env_home = os.environ.get("AGENT_OFFLOAD_HOME", "").strip()
    if env_home:
        return pathlib.Path(env_home).expanduser()
    return home / ".local" / "share" / "agent-offload"


def _default_config_dir(home: pathlib.Path) -> pathlib.Path:
    return backends.user_config_path().parent if home == pathlib.Path.home() else (home / ".config" / "agent-offload")


def _default_state_dir(home: pathlib.Path) -> pathlib.Path:
    if home == pathlib.Path.home():
        return backends.default_state_root()
    return home / ".local" / "state" / "agent-offload"


def _host_json_targets(host: str, home: pathlib.Path) -> list[pathlib.Path]:
    if host == "cursor":
        return [
            home / ".cursor" / "hooks.json",
            home / ".cursor" / "mcp.json",
        ]
    if host == "claude-code":
        return [
            home / ".claude" / "settings.json",
            home / ".claude.json",
        ]
    if host == "codex":
        return [
            home / ".codex" / "hooks.json",
        ]
    if host == "antigravity":
        return [
            home / ".gemini" / "antigravity" / "hooks.json",
            home / ".gemini" / "hooks.json",
            home / ".gemini" / "antigravity" / "mcp_config.json",
            home / ".gemini" / "config" / "mcp_config.json",
        ]
    return []


def _host_plugin_targets(host: str, home: pathlib.Path) -> list[pathlib.Path]:
    if host == "antigravity":
        return [
            home / ".gemini" / "config" / "plugins" / "agent-offload",
        ]
    if host == "claude-code":
        return [
            home / ".claude" / "skills" / "agent-offload",
        ]
    return []


def _remove_path_or_symlink(path: pathlib.Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def _preview_native_host_files(
    host: str,
    manifest: dict[str, Any],
) -> list[pathlib.Path]:
    """List AO-managed compiled agent & rule files that uninstall_host would remove."""
    files: list[pathlib.Path] = []
    for _, rec in sorted((manifest.get("agents") or {}).items()):
        if not isinstance(rec, dict) or rec.get("host") != host:
            continue
        p = pathlib.Path(str(rec.get("path") or ""))
        if p.is_file():
            try:
                if host_compiler._is_ao_managed_text(p.read_text(encoding="utf-8", errors="ignore")):
                    files.append(p)
            except OSError:
                pass
    host_meta = (manifest.get("hosts") or {}).get(host)
    if isinstance(host_meta, dict):
        rule_raw = str(host_meta.get("rule_path") or "").strip()
        if rule_raw:
            rp = pathlib.Path(rule_raw)
            if rp.is_file():
                try:
                    if host_compiler._is_ao_managed_text(rp.read_text(encoding="utf-8", errors="ignore")):
                        files.append(rp)
                except OSError:
                    pass
    return files


def run_uninstall(
    *,
    hosts: list[str] | None = None,
    purge: bool = False,
    dry_run: bool = False,
    home_dir: str | pathlib.Path | None = None,
    install_dir: str | pathlib.Path | None = None,
    config_dir: str | pathlib.Path | None = None,
    state_dir: str | pathlib.Path | None = None,
    manifest_path: str | pathlib.Path | None = None,
    policy_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Uninstall agent-offload hooks, native subagents, plugin links, and (optionally) config/state."""
    home = pathlib.Path(home_dir).expanduser() if home_dir is not None else pathlib.Path.home()
    selected_hosts: list[str] = []
    if hosts:
        for h in hosts:
            hn = str(h or "").strip().lower()
            if hn not in ALL_HOSTS:
                raise ValueError(f"Unsupported host {h!r}; expected one of {', '.join(ALL_HOSTS)}.")
            if hn not in selected_hosts:
                selected_hosts.append(hn)
    else:
        selected_hosts = list(ALL_HOSTS)

    cfg_dir = pathlib.Path(config_dir).expanduser() if config_dir is not None else _default_config_dir(home)
    st_dir = pathlib.Path(state_dir).expanduser() if state_dir is not None else _default_state_dir(home)
    mf_path = pathlib.Path(manifest_path).expanduser() if manifest_path is not None else (cfg_dir / "native_agents.json")
    pol_path = pathlib.Path(policy_path).expanduser() if policy_path is not None else (cfg_dir / "guard_policy.json")
    managed_install = _default_managed_install_dir(home)
    target_install = pathlib.Path(install_dir).expanduser() if install_dir is not None else managed_install

    actions: list[dict[str, str]] = []
    backups: list[str] = []
    preserved_paths: list[str] = []
    skipped_dev_checkouts: list[dict[str, str]] = []
    manual_steps: list[str] = []
    errors: list[str] = []

    manifest = host_compiler.load_native_manifest(mf_path) if mf_path.is_file() else {"hosts": {}, "agents": {}}
    cursor_meta = (manifest.get("hosts") or {}).get("cursor")
    if "cursor" in selected_hosts and isinstance(cursor_meta, dict) and cursor_meta.get("rule_mode") == "user_rules":
        manual_steps.append(
            "Cursor: remove the pasted `agent-offload` block from Cursor Settings -> Rules -> User Rules."
        )

    # 1) Native compiled subagents + managed rules per host
    for h in selected_hosts:
        has_host = h in (manifest.get("hosts") or {}) or any(
            isinstance(r, dict) and r.get("host") == h for r in (manifest.get("agents") or {}).values()
        )
        if not has_host:
            continue
        if dry_run:
            for p in _preview_native_host_files(h, manifest):
                actions.append({"kind": "remove_native_file", "host": h, "path": str(p), "detail": "compiled native agent/rule"})
            actions.append({"kind": "update_manifest", "host": h, "path": str(mf_path), "detail": f"remove host '{h}' entries"})
        else:
            res = host_compiler.uninstall_host(h, manifest_path=mf_path, policy_path=pol_path)
            for rf in res.get("removed_files") or []:
                actions.append({"kind": "remove_native_file", "host": h, "path": str(rf), "detail": "compiled native agent/rule"})
            if res.get("removed_agents") or has_host:
                actions.append({"kind": "update_manifest", "host": h, "path": str(mf_path), "detail": f"removed host '{h}' entries"})

    # 2) Surgical removal of AO hook & MCP entries from host JSON files
    for h in selected_hosts:
        for jp in _host_json_targets(h, home):
            changed, removed_desc, bak = _strip_ao_from_hooks_json(jp, dry_run=dry_run, errors=errors)
            if changed:
                actions.append({
                    "kind": "strip_host_json",
                    "host": h,
                    "path": str(jp),
                    "detail": ", ".join(removed_desc),
                })
                if bak:
                    backups.append(bak)

    # 3) Host plugin symlinks / installed copies
    for h in selected_hosts:
        for pp in _host_plugin_targets(h, home):
            if not (pp.exists() or pp.is_symlink()):
                continue
            if pp.is_symlink():
                actions.append({"kind": "unlink_plugin", "host": h, "path": str(pp), "detail": "remove plugin symlink"})
                if not dry_run:
                    pp.unlink(missing_ok=True)
            elif pp.is_dir():
                protected, reason = _is_git_repo_dirty_or_unpushed(pp)
                if protected:
                    skipped_dev_checkouts.append({"path": str(pp), "reason": reason})
                else:
                    actions.append({"kind": "remove_plugin_dir", "host": h, "path": str(pp), "detail": "remove plugin copy"})
                    if not dry_run:
                        shutil.rmtree(pp)

    # 4) Config & state directories: preserve by default, delete on --purge (only on full uninstall)
    if not hosts:
        if purge:
            try:
                import session_hygiene as _sh_un

                unmanaged_rem = _sh_un.scan_unmanaged_sessions(state_root=st_dir)
                if unmanaged_rem:
                    manual_steps.append(
                        f"External CLI stores still hold {len(unmanaged_rem)} unmanaged headless session(s) "
                        "(AO never auto-deletes external stores on uninstall; run `offload.py sessions prune --unmanaged` before purging if desired)."
                    )
            except Exception:
                pass
        for label, dpath in (("config_dir", cfg_dir), ("state_dir", st_dir)):
            if not (dpath.exists() or dpath.is_symlink()):
                continue
            if purge:
                actions.append({"kind": f"purge_{label}", "host": "all", "path": str(dpath), "detail": f"purge {label}"})
                if not dry_run:
                    _remove_path_or_symlink(dpath)
            else:
                preserved_paths.append(str(dpath))

    # 5) Managed install directory cleanup LAST (ONLY on full uninstall — never break remaining hosts on --host!)
    if not hosts and (target_install.exists() or target_install.is_symlink()):
        if target_install.is_symlink():
            actions.append({"kind": "unlink_install_dir", "host": "all", "path": str(target_install), "detail": "remove install symlink"})
            if not dry_run:
                target_install.unlink(missing_ok=True)
        elif target_install.is_dir():
            try:
                is_managed_loc = target_install.resolve() == managed_install.resolve()
            except OSError:
                is_managed_loc = str(target_install) == str(managed_install)
            is_git = (target_install / ".git").exists()
            if is_git and not is_managed_loc:
                skipped_dev_checkouts.append({
                    "path": str(target_install),
                    "reason": "git checkout outside managed install directory (protected)",
                })
            else:
                protected, reason = _is_git_repo_dirty_or_unpushed(target_install)
                if protected:
                    skipped_dev_checkouts.append({"path": str(target_install), "reason": reason})
                else:
                    actions.append({"kind": "remove_install_dir", "host": "all", "path": str(target_install), "detail": "remove managed install directory"})
                    if not dry_run:
                        try:
                            shutil.rmtree(target_install)
                        except OSError as exc:
                            manual_steps.append(
                                f"Remove install directory manually (file in use: {exc}): `{target_install}`"
                            )

    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "purge": purge,
        "hosts": selected_hosts,
        "actions": actions,
        "backups": backups,
        "preserved_paths": preserved_paths,
        "skipped_dev_checkouts": skipped_dev_checkouts,
        "manual_steps": manual_steps,
        "errors": errors,
    }


def format_uninstall_report(report: dict[str, Any], *, lang: str = "en") -> str:
    """Format uninstall result or dry-run preview in English or Chinese."""
    t = i18n.t

    dry = bool(report.get("dry_run"))
    header = t("uninstall.header_dry" if dry else "uninstall.header_done", lang)
    lines = [header]
    actions = report.get("actions") or []
    if actions:
        lines.append(t("uninstall.actions_title", lang, count=len(actions)))
        for act in actions:
            detail = f" ({act['detail']})" if act.get("detail") else ""
            lines.append(f"  - [{act['kind']}] `{act['path']}`{detail}")
    else:
        lines.append(t("uninstall.nothing_to_do", lang))

    if report.get("backups"):
        lines.append(t("uninstall.backups", lang, paths=", ".join(report["backups"])))
    if report.get("preserved_paths"):
        lines.append(t("uninstall.preserved", lang, paths=", ".join(report["preserved_paths"])))
    if report.get("skipped_dev_checkouts"):
        lines.append(t("uninstall.skipped_dev", lang))
        for item in report["skipped_dev_checkouts"]:
            lines.append(f"  - `{item['path']}`: {item['reason']}")
    if report.get("manual_steps"):
        lines.append(t("uninstall.manual_steps", lang))
        for step in report["manual_steps"]:
            lines.append(f"  - {step}")
    return "\n".join(lines)
