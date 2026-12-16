#!/usr/bin/env python3
"""Ephemeral ``--worktree`` lifecycle, git snapshot wrappers, and target-file dirty checks (#114).

Leaf module extracted from ``scripts/runner.py`` (pure stdlib + lower-layer leaf modules;
never imports ``runner``, ``offload``, ``jobs``, ``council``, ``mcp_server``, or ``ui``).
"""

from __future__ import annotations

import os
import pathlib
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from api_client import is_sensitive_path  # noqa: E402
from audit import resolve_audit_path  # noqa: E402
import job_store  # noqa: E402
from job_store import OffloadPolicyError  # noqa: E402
from snapshot import (  # noqa: E402
    check_target_files_dirty,
    create_isolated_worktree,
    diff_workspace_snapshots,
    git_dirty_summary,
    hash_small_file,
    snapshot_git_state,
)

GIT_HASH_MAX_FILES = 200
GIT_HASH_MAX_BYTES = 2 * 1024 * 1024


def _hash_small_file(path: pathlib.Path) -> str | None:
    return hash_small_file(path, max_bytes=GIT_HASH_MAX_BYTES)


def _snapshot_git_state(work_dir: str) -> dict[str, Any]:
    """Capture `git --no-optional-locks status --porcelain` + SHA-256 hashes of dirty files."""
    return snapshot_git_state(
        work_dir,
        max_files=GIT_HASH_MAX_FILES,
        max_bytes=GIT_HASH_MAX_BYTES,
    )


def _diff_git_state(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return diff_workspace_snapshots(before, after)


def _git_dirty_summary(work_dir: str, max_lines: int = 12) -> str | None:
    return git_dirty_summary(work_dir, max_lines=max_lines)


def _internal_offload_paths() -> list[pathlib.Path]:
    """Return resolved internal state/log/session/audit/budget paths to exclude from workspace snapshots."""
    import budget as _budget

    internal: list[pathlib.Path] = []
    for p in (
        job_store.STATE_DIR,
        job_store.LOG_DIR,
        job_store.SESSION_DIR,
        resolve_audit_path(job_store.STATE_DIR),
        resolve_audit_path(job_store.STATE_DIR).with_name("audit.jsonl.lock"),
        _budget.resolve_budget_path(job_store.STATE_DIR),
        _budget.resolve_budget_path(job_store.STATE_DIR).with_name("budget.json.lock"),
    ):
        try:
            internal.append(pathlib.Path(p).resolve())
        except OSError:
            pass
    return internal



def validate_write_only_flags(
    *,
    scene_name: str,
    access: str,
    worktree: bool,
    verify_cmd: str | None,
) -> str | None:
    """Validate that ``--worktree`` and ``--verify-cmd`` are only used on write scenes."""
    clean_verify_cmd = (verify_cmd or "").strip() or None
    if worktree and access != "write":
        raise OffloadPolicyError(
            f"`--worktree` is only supported for write scenes (got read-only scene '{scene_name}')."
        )
    if clean_verify_cmd and access != "write":
        raise OffloadPolicyError(
            f"`--verify-cmd` is only supported for write scenes (got read-only scene '{scene_name}')."
        )
    return clean_verify_cmd


def dirty_target_files_warning(
    *,
    work_dir: str,
    worktree: bool,
    trust: str,
    declared_scope: list[str],
) -> str | None:
    """Return a ``[DIRTY_TARGET_FILES]`` warning if declared scoped-write targets already have edits."""
    if worktree or trust != "scoped-write" or not declared_scope:
        return None
    dirty_targets = check_target_files_dirty(work_dir, declared_scope)
    if not dirty_targets:
        return None
    shown_dt = ", ".join(dirty_targets[:8])
    more_dt = f" (+{len(dirty_targets) - 8} more)" if len(dirty_targets) > 8 else ""
    return (
        f"[DIRTY_TARGET_FILES] Declared target file(s) already have uncommitted edits: {shown_dt}{more_dt}. "
        "Use `--worktree` for isolated editing or verify `git diff` carefully."
    )


def setup_ephemeral_worktree(
    work_dir: str,
    *,
    wt_holder: dict[str, Any] | None = None,
    on_error: Any = None,
) -> dict[str, Any]:
    """Create an isolated ephemeral git worktree and register it in ``wt_holder``."""
    try:
        wt_info = create_isolated_worktree(work_dir)
    except (ValueError, RuntimeError) as exc:
        if callable(on_error):
            on_error()
        raise OffloadPolicyError(str(exc)) from exc
    if wt_holder is not None:
        wt_holder["info"] = wt_info
    return wt_info


def resolve_safe_workspace_file(
    raw_file: str,
    *,
    orig_work_root: pathlib.Path,
    work_root: pathlib.Path,
    in_worktree: bool,
) -> tuple[pathlib.Path | None, str | None]:
    """Resolve a user-supplied file inside the active workspace (or worktree) and reject escapes/secrets."""
    raw_p = pathlib.Path(raw_file)
    if raw_p.is_absolute():
        try:
            resolved_orig = raw_p.resolve()
        except OSError:
            return None, "unresolvable path"
        if in_worktree:
            try:
                rel_to_orig = resolved_orig.relative_to(orig_work_root)
                candidate = work_root / rel_to_orig
            except ValueError:
                candidate = resolved_orig
        else:
            candidate = resolved_orig
    else:
        candidate = work_root / raw_p
    try:
        resolved = candidate.resolve()
    except OSError:
        return None, "unresolvable path"
    try:
        resolved.relative_to(work_root)
    except ValueError:
        return None, "outside workspace"
    if is_sensitive_path(raw_file) or is_sensitive_path(resolved):
        return None, "sensitive file blocked"
    return resolved, None


def finalize_ephemeral_worktree_on_success(
    wt_info: dict[str, Any] | None,
    exec_cwd: str,
    *,
    wt_holder: dict[str, Any] | None = None,
) -> tuple[str | None, str | None]:
    """Decide whether to keep a dirty ephemeral worktree or let finally-cleanup remove a clean one."""
    if wt_info is None:
        return None, None
    if _git_dirty_summary(exec_cwd):
        if wt_holder is not None:
            wt_holder["keep"] = True
        return wt_info["worktree_root"], None
    return None, "[WORKTREE_CLEAN] Worker produced no changes; temporary worktree removed."
