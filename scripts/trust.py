#!/usr/bin/env python3
"""3-Tier Scene Trust Policy for agent-offload (v1.4).

Enforces scene frontmatter `trust: read | scoped-write | external`:
- `read`: auto-allowed for read-only inspection (no mutations).
- `scoped-write`: writes confined to declared `files` (post-run git diff check rejects out-of-scope edits).
- `external`: network/web/publish actions blocked unless explicitly granted
  (`web=True` or `allow_external=True` for read-external scenes such as `fact-check`;
   `allow_external=True` strictly required for write-external scenes).
"""

from __future__ import annotations

import os
import pathlib
from typing import Any

VALID_TRUST_TIERS: tuple[str, ...] = ("read", "scoped-write", "external")


def normalize_trust(raw: str | None, *, access: str = "read") -> str:
    """Validate and normalize a scene trust tier, with legacy fallback by access."""
    text = (raw or "").strip().lower()
    if not text:
        return "scoped-write" if (access or "").strip().lower() == "write" else "read"
    if text not in VALID_TRUST_TIERS:
        valid = ", ".join(VALID_TRUST_TIERS)
        raise ValueError(f"Invalid scene trust tier {raw!r}. Expected one of: {valid}")
    return text


def _normalize_rel_path(path_str: str, cwd_path: pathlib.Path | None) -> tuple[str | None, bool]:
    """Normalize a path relative to cwd. Returns (posix_rel, is_dir) or (None, False) if outside cwd."""
    raw = (path_str or "").strip()
    if not raw:
        return None, False
    had_trailing_slash = raw.endswith("/") or raw.endswith(os.sep)

    p = pathlib.Path(raw)
    if cwd_path is not None:
        base = cwd_path.resolve()
        if p.is_absolute():
            try:
                rel = p.resolve().relative_to(base)
            except ValueError:
                return None, False
            is_dir = had_trailing_slash or p.is_dir()
        else:
            joined = (base / p).resolve()
            try:
                rel = joined.relative_to(base)
            except ValueError:
                return None, False
            is_dir = had_trailing_slash or joined.is_dir()
        rel_str = rel.as_posix()
    else:
        if p.is_absolute():
            return None, False
        norm = pathlib.PurePosixPath(raw.replace("\\", "/"))
        parts: list[str] = []
        for part in norm.parts:
            if part in ("", "."):
                continue
            if part == "..":
                if not parts:
                    return None, False
                parts.pop()
            else:
                parts.append(part)
        rel_str = "/".join(parts)
        is_dir = had_trailing_slash

    if rel_str in ("", "."):
        return ".", True
    return rel_str, is_dir


def normalize_declared_files(files: list[str] | None, cwd: str = "") -> list[str]:
    """Normalize declared scope paths relative to cwd (directories carry trailing '/')."""
    if not files:
        return []
    cwd_path = pathlib.Path(cwd) if cwd else None
    out: list[str] = []
    seen: set[str] = set()
    for item in files:
        rel, is_dir = _normalize_rel_path(str(item), cwd_path)
        if not rel:
            continue
        entry = "./" if rel == "." else (f"{rel}/" if is_dir else rel)
        if entry not in seen:
            seen.add(entry)
            out.append(entry)
    return out


def evaluate_pre_run_trust(
    *,
    scene_name: str,
    trust: str,
    access: str,
    files: list[str] | None = None,
    cwd: str = "",
    web: bool = False,
    allow_external: bool = False,
    require_declared_files: bool = False,
) -> dict[str, Any]:
    """Evaluate trust policy before dispatching a worker."""
    tier = normalize_trust(trust, access=access)
    acc = (access or "read").strip().lower()
    declared = normalize_declared_files(files, cwd=cwd)
    warnings: list[str] = []

    if tier == "read":
        if acc != "read":
            return {
                "allowed": False,
                "trust": tier,
                "effective_web": False,
                "declared_files": declared,
                "warnings": warnings,
                "error": (
                    f"[TRUST_VIOLATION] Scene '{scene_name}' declares trust=read with access={acc!r}. "
                    "Scenes with trust=read must strictly use access=read."
                ),
            }
        return {
            "allowed": True,
            "trust": tier,
            "effective_web": bool(web or allow_external),
            "declared_files": declared,
            "warnings": warnings,
            "error": None,
        }

    if tier == "scoped-write":
        if files and not declared:
            return {
                "allowed": False,
                "trust": tier,
                "effective_web": bool(web or allow_external),
                "declared_files": [],
                "warnings": warnings,
                "error": (
                    f"[TRUST_VIOLATION] Scene '{scene_name}' (trust=scoped-write) rejected declared files "
                    "because none resolve inside the working directory."
                ),
            }
        if not declared:
            if require_declared_files:
                return {
                    "allowed": False,
                    "trust": tier,
                    "effective_web": bool(web or allow_external),
                    "declared_files": [],
                    "warnings": warnings,
                    "error": (
                        f"[TRUST_VIOLATION] Scene '{scene_name}' has trust=scoped-write and requires "
                        "explicit `files=[...]` scope."
                    ),
                }
            warnings.append(
                f"[TRUST_NOTICE] Scene '{scene_name}' (trust=scoped-write) running without declared `files`; "
                "pass `files=[...]` to enforce write confinement."
            )
        return {
            "allowed": True,
            "trust": tier,
            "effective_web": bool(web or allow_external),
            "declared_files": declared,
            "warnings": warnings,
            "error": None,
        }

    # tier == "external"
    if acc == "write":
        if not allow_external:
            return {
                "allowed": False,
                "trust": tier,
                "effective_web": False,
                "declared_files": declared,
                "warnings": warnings,
                "error": (
                    f"[TRUST_VIOLATION] Scene '{scene_name}' has trust=external (write/publish) and is blocked "
                    "unless explicitly granted via `allow_external=True` (`--allow-external`)."
                ),
            }
        return {
            "allowed": True,
            "trust": tier,
            "effective_web": True,
            "declared_files": declared,
            "warnings": warnings,
            "error": None,
        }

    # read-only external scene (e.g., fact-check)
    if not (web or allow_external):
        return {
            "allowed": False,
            "trust": tier,
            "effective_web": False,
            "declared_files": declared,
            "warnings": warnings,
            "error": (
                f"[TRUST_VIOLATION] Scene '{scene_name}' has trust=external and is blocked unless explicitly "
                "granted via `web=True` (`--web`) or `allow_external=True` (`--allow-external`)."
            ),
        }
    return {
        "allowed": True,
        "trust": tier,
        "effective_web": True,
        "declared_files": declared,
        "warnings": warnings,
        "error": None,
    }


def check_scoped_write_violations(
    changed_files: list[str],
    declared_files: list[str],
    cwd: str = "",
) -> list[str]:
    """Return sorted out-of-scope changed files when declared_files is non-empty."""
    if not declared_files or not changed_files:
        return []
    cwd_path = pathlib.Path(cwd) if cwd else None
    normalized_declared = normalize_declared_files(declared_files, cwd=cwd)
    if "./" in normalized_declared:
        return []

    allowed_exact: set[str] = set()
    allowed_dirs: list[str] = []
    for entry in normalized_declared:
        if entry.endswith("/"):
            allowed_dirs.append(entry)
        else:
            allowed_exact.add(entry)
            # Also treat a non-existent directory name passed without trailing '/' as a directory prefix.
            if cwd_path is None or not (cwd_path / entry).is_file():
                allowed_dirs.append(f"{entry}/")

    violations: set[str] = set()
    for ch in changed_files:
        rel, _ = _normalize_rel_path(str(ch), cwd_path)
        if not rel:
            violations.add(str(ch))
            continue
        if rel in allowed_exact:
            continue
        if any(rel.startswith(d) for d in allowed_dirs):
            continue
        violations.add(rel)
    return sorted(violations)


def format_trust_violation(
    scene_name: str,
    trust: str,
    out_of_scope: list[str],
    declared_files: list[str],
) -> str:
    shown = ", ".join(out_of_scope[:8])
    extra = f" (+{len(out_of_scope) - 8} more)" if len(out_of_scope) > 8 else ""
    allowed = ", ".join(declared_files[:8]) if declared_files else "(none)"
    return (
        f"[TRUST_VIOLATION] Scene '{scene_name}' (trust={trust}) modified files outside declared scope: "
        f"{shown}{extra}. Allowed scope: {allowed}. Inspect `git status`/`git diff` and revert unintended edits."
    )


def format_trust_prompt_constraint(trust: str, declared_files: list[str]) -> str:
    tier = (trust or "read").strip().lower()
    if tier == "scoped-write":
        if declared_files:
            scope_str = ", ".join(declared_files)
            return (
                f"[TRUST POLICY: scoped-write] You may ONLY create or edit files within: {scope_str}. "
                "Any modification outside these paths will be flagged as a [TRUST_VIOLATION]."
            )
        return "[TRUST POLICY: scoped-write] Keep all edits strictly minimal and within the stated task scope."
    if tier == "external":
        return "[TRUST POLICY: external] External/network access has been explicitly granted for this run only."
    return "[TRUST POLICY: read] Read-only inspection only; do not modify any files."
