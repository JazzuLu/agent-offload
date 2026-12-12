#!/usr/bin/env python3
"""Zero-dependency workspace snapshots, dirty checks & isolated worktree helpers (#49).

Leaf module (zero `import offload`) providing:
- `git --no-optional-locks` status & SHA-256 snapshots (no `.git/index` lock side-effects)
- `os.walk` snapshot fallback for non-git workspaces
- Target-file-level dirty detection for `exec` (`scoped-write`) scenes
- Optional isolated detached `git worktree` + independent post-run `--verify-cmd` gate
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import signal
import subprocess
import tempfile
import time
from typing import Any

GIT_HASH_MAX_FILES = 200
GIT_HASH_MAX_BYTES = 2 * 1024 * 1024
WALK_MAX_FILES = 5000
WALK_SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
})


def hash_small_file(path: pathlib.Path, *, max_bytes: int = GIT_HASH_MAX_BYTES) -> str | None:
    """Return SHA-256 hex digest of a regular file up to `max_bytes`, or stat fingerprint."""
    try:
        if not path.is_file() or path.is_symlink():
            return None
        st = path.stat()
        if st.st_size > max_bytes:
            return f"stat:{st.st_size}:{st.st_mtime_ns}"
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def git_toplevel(work_dir: str, *, timeout: float = 3.0) -> pathlib.Path | None:
    """Return resolved git repository top-level directory using `--no-optional-locks`."""
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--show-toplevel"],
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return pathlib.Path(proc.stdout.strip()).resolve()
    except Exception:
        pass
    return None


def _is_excluded(path_resolved: pathlib.Path, exclude_roots: list[pathlib.Path]) -> bool:
    for ex in exclude_roots:
        if path_resolved == ex or ex in path_resolved.parents:
            return True
    return False


def snapshot_git_state(
    work_dir: str,
    *,
    max_files: int = GIT_HASH_MAX_FILES,
    max_bytes: int = GIT_HASH_MAX_BYTES,
) -> dict[str, Any]:
    """Capture `git --no-optional-locks status --porcelain=v1 -uall` + dirty-file SHA-256."""
    repo_root = git_toplevel(work_dir)
    if repo_root is None:
        return {"kind": "none", "is_git": False}
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.quotepath=false", "status", "--porcelain=v1", "-uall"],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=4,
        )
        if proc.returncode != 0:
            return {"kind": "none", "is_git": False}
        entries: dict[str, str] = {}
        hashes: dict[str, str | None] = {}
        hash_capped = False
        hashed_count = 0
        for ln in proc.stdout.splitlines():
            if len(ln) < 4:
                continue
            xy = ln[:2]
            rel = ln[3:]
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1]
            rel = rel.strip().strip('"')
            entries[rel] = xy
            if hashed_count < max_files:
                hashes[rel] = hash_small_file(repo_root / rel, max_bytes=max_bytes)
                hashed_count += 1
            else:
                hash_capped = True
        return {
            "kind": "git",
            "is_git": True,
            "repo_root": str(repo_root),
            "entries": entries,
            "hashes": hashes,
            "hash_capped": hash_capped,
        }
    except Exception:
        return {"kind": "none", "is_git": False}


def snapshot_fs_walk(
    work_dir: str,
    *,
    max_files: int = WALK_MAX_FILES,
    max_bytes: int = GIT_HASH_MAX_BYTES,
    exclude_paths: list[pathlib.Path] | None = None,
) -> dict[str, Any]:
    """Fallback `os.walk` snapshot (size + mtime_ns + SHA-256) for non-git workspaces."""
    try:
        root = pathlib.Path(work_dir).expanduser().resolve()
        if not root.is_dir():
            return {"kind": "unverified", "is_git": False}
    except OSError:
        return {"kind": "unverified", "is_git": False}

    exclude_roots: list[pathlib.Path] = []
    for p in exclude_paths or []:
        try:
            exclude_roots.append(pathlib.Path(p).expanduser().resolve())
        except OSError:
            continue

    walk_entries: dict[str, tuple[int, int, str | None]] = {}
    capped = False
    count = 0

    try:
        for dirpath, dirnames, filenames in os.walk(str(root), topdown=True, followlinks=False):
            dp = pathlib.Path(dirpath).resolve()
            if exclude_roots and _is_excluded(dp, exclude_roots):
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in WALK_SKIP_DIRS and not _is_excluded((dp / d).resolve(), exclude_roots)
            ]
            for fn in sorted(filenames):
                fp = dp / fn
                try:
                    fp_res = fp.resolve()
                except OSError:
                    continue
                if exclude_roots and _is_excluded(fp_res, exclude_roots):
                    continue
                if count >= max_files:
                    capped = True
                    break
                try:
                    st = fp.lstat()
                    rel = fp.relative_to(root).as_posix()
                    digest = hash_small_file(fp, max_bytes=max_bytes) if not fp.is_symlink() else f"symlink:{os.readlink(fp)}"
                    walk_entries[rel] = (st.st_size, st.st_mtime_ns, digest)
                    count += 1
                except OSError:
                    continue
            if capped:
                break
    except OSError:
        return {"kind": "unverified", "is_git": False}

    return {
        "kind": "fs_walk",
        "is_git": False,
        "repo_root": str(root),
        "walk_entries": walk_entries,
        "walk_capped": capped,
    }


def snapshot_workspace(
    work_dir: str,
    *,
    max_git_files: int = GIT_HASH_MAX_FILES,
    max_walk_files: int = WALK_MAX_FILES,
    max_bytes: int = GIT_HASH_MAX_BYTES,
    exclude_paths: list[pathlib.Path] | None = None,
) -> dict[str, Any]:
    """Take a git snapshot when in a git repo, else fall back to `os.walk`."""
    git_snap = snapshot_git_state(work_dir, max_files=max_git_files, max_bytes=max_bytes)
    if git_snap.get("is_git"):
        return git_snap
    return snapshot_fs_walk(
        work_dir,
        max_files=max_walk_files,
        max_bytes=max_bytes,
        exclude_paths=exclude_paths,
    )


def diff_workspace_snapshots(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Return sorted relative paths created, modified, or deleted between two snapshots."""
    b_kind = before.get("kind") or ("git" if before.get("is_git") else "none")
    a_kind = after.get("kind") or ("git" if after.get("is_git") else "none")
    if b_kind == "git" and a_kind == "git":
        b_entries = before.get("entries") or {}
        a_entries = after.get("entries") or {}
        b_hashes = before.get("hashes") or {}
        a_hashes = after.get("hashes") or {}
        changed: set[str] = set()
        for p in set(b_entries.keys()) | set(a_entries.keys()):
            if b_entries.get(p) != a_entries.get(p):
                changed.add(p)
            elif p in b_hashes and p in a_hashes and b_hashes[p] != a_hashes[p]:
                changed.add(p)
        return sorted(changed)
    if b_kind == "fs_walk" and a_kind == "fs_walk":
        b_walk = before.get("walk_entries") or {}
        a_walk = after.get("walk_entries") or {}
        changed_walk: set[str] = set()
        for p in set(b_walk.keys()) | set(a_walk.keys()):
            if b_walk.get(p) != a_walk.get(p):
                changed_walk.add(p)
        return sorted(changed_walk)
    return []


def git_dirty_summary(work_dir: str, max_lines: int = 12) -> str | None:
    """Compact `git --no-optional-locks status --short` summary."""
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.quotepath=false", "status", "--short"],
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode != 0:
            return None
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        if not lines:
            return None
        if len(lines) > max_lines:
            lines = lines[:max_lines] + [f"... (+{len(lines) - max_lines} more)"]
        return "\n".join(lines)
    except Exception:
        return None


def check_target_files_dirty(work_dir: str, declared_files: list[str]) -> list[str]:
    """Return declared target files that already have uncommitted git edits in `work_dir`.

    Unrelated dirty files outside `declared_files` are ignored so mid-session
    tactical `exec` edits are never blocked by unrelated work in progress.
    """
    if not declared_files:
        return []
    snap = snapshot_git_state(work_dir)
    if not snap.get("is_git"):
        return []
    repo_root = pathlib.Path(snap["repo_root"]).resolve()
    cwd_root = pathlib.Path(work_dir).expanduser().resolve()
    dirty_abs: dict[pathlib.Path, str] = {}
    for rel in (snap.get("entries") or {}).keys():
        try:
            dirty_abs[(repo_root / rel).resolve()] = rel
        except OSError:
            continue

    matched: set[str] = set()
    for raw in declared_files:
        p = pathlib.Path(raw)
        target = p.resolve() if p.is_absolute() else (cwd_root / p).resolve()
        for d_abs, rel in dirty_abs.items():
            if d_abs == target or target in d_abs.parents:
                matched.add(rel)
    return sorted(matched)


def create_isolated_worktree(work_dir: str) -> dict[str, Any]:
    """Create a clean detached git worktree at HEAD for isolated `exec` execution."""
    repo_root = git_toplevel(work_dir)
    if repo_root is None:
        raise ValueError(f"--worktree requires a git repository (not a git repo: {work_dir})")
    base_tmp = tempfile.mkdtemp(prefix="ao-worktree-")
    wt_path = pathlib.Path(base_tmp) / repo_root.name
    proc = subprocess.run(
        ["git", "worktree", "add", "--detach", str(wt_path), "HEAD"],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        shutil.rmtree(base_tmp, ignore_errors=True)
        err = (proc.stderr or proc.stdout or "git worktree add failed").strip()
        raise RuntimeError(f"Failed to create isolated git worktree: {err}")

    # Preserve subdirectory offset when work_dir is nested inside repo_root
    cwd_resolved = pathlib.Path(work_dir).expanduser().resolve()
    try:
        rel_sub = cwd_resolved.relative_to(repo_root)
        wt_cwd = (wt_path / rel_sub).resolve()
    except ValueError:
        wt_cwd = wt_path.resolve()
    if not wt_cwd.is_dir():
        wt_cwd = wt_path.resolve()

    return {
        "repo_root": str(repo_root),
        "base_tmp": base_tmp,
        "worktree_root": str(wt_path.resolve()),
        "worktree_cwd": str(wt_cwd),
    }


def remove_isolated_worktree(wt_info: dict[str, Any]) -> None:
    """Cleanly remove a temporary isolated git worktree and its parent temp dir."""
    repo_root = wt_info.get("repo_root")
    wt_root = wt_info.get("worktree_root")
    base_tmp = wt_info.get("base_tmp")
    if repo_root and wt_root:
        try:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(wt_root)],
                cwd=str(repo_root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except Exception:
            pass
    if base_tmp:
        shutil.rmtree(base_tmp, ignore_errors=True)


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a subprocess and its entire process group/tree cleanly."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
            )
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + 0.3
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


def run_verify_cmd(
    verify_cmd: str,
    cwd: str,
    *,
    timeout: int = 120,
    max_output_chars: int = 1500,
) -> dict[str, Any]:
    """Run an independent post-exec verification command in `cwd` with process-group timeout kill."""
    eff_timeout = max(1, min(int(timeout), 300))
    env = os.environ.copy()
    env["AGENT_OFFLOAD_DEPTH"] = "1"
    env.setdefault("NO_COLOR", "1")
    try:
        proc = subprocess.Popen(
            verify_cmd,
            cwd=cwd,
            shell=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=(os.name != "nt"),
        )
    except OSError as exc:
        return {
            "ok": False,
            "returncode": -1,
            "output": str(exc),
            "timed_out": False,
        }

    try:
        stdout, stderr = proc.communicate(timeout=eff_timeout)
        combined = ((stdout or "") + ("\n" + stderr if stderr else "")).strip()
        if len(combined) > max_output_chars:
            combined = "...\n" + combined[-max_output_chars:]
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "output": combined,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        stdout = ""
        stderr = ""
        try:
            stdout, stderr = proc.communicate(timeout=2)
        except Exception:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            try:
                proc.wait(timeout=1)
            except Exception:
                pass
        out = ((stdout or "") + ("\n" + stderr if stderr else "")).strip()[-max_output_chars:]
        return {
            "ok": False,
            "returncode": -1,
            "output": out or f"verify_cmd timed out after {eff_timeout}s",
            "timed_out": True,
        }
