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
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

import platform_io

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
            encoding="utf-8",
            errors="replace",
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
            encoding="utf-8",
            errors="replace",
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
            src_rel: str | None = None
            if " -> " in rel:
                raw_src, raw_dst = rel.split(" -> ", 1)
                src_rel = raw_src.strip().strip('"')
                rel = raw_dst
            rel = rel.strip().strip('"')
            if src_rel and src_rel != rel:
                entries[src_rel] = "D " if xy[0] != " " else " D"
                if hashed_count < max_files:
                    hashes[src_rel] = hash_small_file(repo_root / src_rel, max_bytes=max_bytes)
                    hashed_count += 1
                else:
                    hash_capped = True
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
            encoding="utf-8",
            errors="replace",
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
        encoding="utf-8",
        errors="replace",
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
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
        except Exception:
            pass
    if base_tmp:
        shutil.rmtree(base_tmp, ignore_errors=True)


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a subprocess and its entire process group/tree cleanly."""
    platform_io.terminate_process_tree(
        proc.pid,
        pgid=proc.pid if not platform_io.is_windows() else None,
        proc=proc,
        grace=0.3,
    )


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
            encoding="utf-8",
            errors="replace",
            env=env,
            **platform_io.subprocess_group_kwargs(),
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


_VERIFIED_TAG_RE = re.compile(r"\[VERIFIED\]", re.IGNORECASE)
_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_CITED_PATH_LINE_RE = re.compile(
    r"(?<![A-Za-z0-9_./\\-])"
    r"((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+|"
    r"[A-Za-z0-9_-]+\.(?:py|ts|tsx|js|jsx|mjs|cjs|md|json|ya?ml|toml|sh|go|rs|java|kt|c|h|cpp|hpp|rb|php|css|html|sql|txt|cfg|ini|xml))"
    r":(\d+)(?:-(\d+))?"
)


def _index_workspace_basenames(root: pathlib.Path, max_files: int = WALK_MAX_FILES) -> dict[str, list[pathlib.Path]]:
    idx: dict[str, list[pathlib.Path]] = {}
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in WALK_SKIP_DIRS]
        base = pathlib.Path(dirpath)
        for fn in filenames:
            idx.setdefault(fn, []).append(base / fn)
            scanned += 1
            if scanned >= max_files:
                return idx
    return idx


def verify_cited_paths(text: str, cwd: str) -> list[str]:
    """Verify local `path:line` pointers cited on `[VERIFIED]` lines against `cwd`.

    Command outputs and URLs without local `path:line` pointers are ignored (zero
    false positives); bare basenames (e.g. `runner.py:42`) are resolved against
    workspace files before flagging missing paths, while line ranges and truly
    missing files remain strictly verified.
    """
    if not text or not cwd:
        return []
    try:
        root = pathlib.Path(cwd).expanduser().resolve()
    except OSError:
        return []
    if not root.is_dir():
        return []

    line_counts: dict[pathlib.Path, int] = {}
    basename_idx: dict[str, list[pathlib.Path]] | None = None
    issues: list[str] = []
    seen: set[str] = set()

    def _get_lines(path_obj: pathlib.Path) -> int | None:
        if path_obj not in line_counts:
            try:
                line_counts[path_obj] = len(path_obj.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                return None
        return line_counts[path_obj]

    def _range_err(label: str, total: int, start_ln: int, end_ln: int | None) -> str | None:
        if start_ln < 1 or start_ln > total:
            return f"{label} (line {start_ln} > {total})"
        if end_ln is not None and (end_ln < start_ln or end_ln > total):
            return f"{label} (invalid line range {start_ln}-{end_ln} for 1..{total})"
        return None

    for raw_line in text.splitlines():
        if not _VERIFIED_TAG_RE.search(raw_line):
            continue
        cleaned = _URL_STRIP_RE.sub("", raw_line)
        for m in _CITED_PATH_LINE_RE.finditer(cleaned):
            rel_str, start_s, end_s = m.group(1), m.group(2), m.group(3)
            start_ln = int(start_s)
            end_ln = int(end_s) if end_s else None
            label = f"{rel_str}:{start_ln}" + (f"-{end_ln}" if end_ln is not None else "")
            if label in seen:
                continue
            seen.add(label)

            try:
                cand = (root / rel_str).resolve()
                cand.relative_to(root)
            except (OSError, ValueError):
                issues.append(f"{label} (outside workspace)")
                continue

            candidates: list[pathlib.Path]
            if cand.is_file():
                candidates = [cand]
            elif "/" not in rel_str and "\\" not in rel_str:
                if basename_idx is None:
                    basename_idx = _index_workspace_basenames(root)
                candidates = []
                for p in basename_idx.get(rel_str, ()):
                    try:
                        rp = p.resolve()
                        rp.relative_to(root)
                        if rp.is_file():
                            candidates.append(rp)
                    except (OSError, ValueError):
                        continue
            else:
                candidates = []

            if not candidates:
                hint = ""
                if "/" in rel_str or "\\" in rel_str:
                    rel_norm = rel_str.replace("\\", "/")
                    while rel_norm.startswith("./"):
                        rel_norm = rel_norm[2:]
                    rel_norm = rel_norm.lstrip("/")
                    bname = rel_norm.rsplit("/", 1)[-1]
                    if bname:
                        if basename_idx is None:
                            basename_idx = _index_workspace_basenames(root)
                        suffix = "/" + rel_norm
                        suffix_matches: list[str] = []
                        for p in basename_idx.get(bname, ()):
                            try:
                                rp = p.resolve()
                                rel_found = rp.relative_to(root).as_posix()
                            except (OSError, ValueError):
                                continue
                            if rp.is_file() and rel_found.endswith(suffix):
                                suffix_matches.append(rel_found)
                        if len(suffix_matches) == 1:
                            hint = f"; did you mean {suffix_matches[0]}?"
                issues.append(f"{label} (file not found{hint})")
                continue

            first_err: str | None = None
            matched_ok = False
            for path_obj in candidates:
                total = _get_lines(path_obj)
                if total is None:
                    first_err = first_err or f"{label} (unreadable)"
                    continue
                err = _range_err(label, total, start_ln, end_ln)
                if err is None:
                    matched_ok = True
                    break
                first_err = first_err or err
            if not matched_ok and first_err:
                issues.append(first_err)
    return issues


_REVIEW_STRUCTURED_RE = re.compile(
    r"(?im)^\s*(?:[-*+]|\d+[.)]|#+)?\s*\*{0,2}(?:\[(?:HIGH|MEDIUM|LOW)\]|VERDICT\s*:|NO_ISSUES_FOUND)\*{0,2}"
)
_CHECK_PLAN_STRUCTURED_RE = re.compile(
    r"(?im)^\s*(?:[-*+]|\d+[.)]|#+)?\s*\*{0,2}(?:Fact\s+Mismatches|Risks|Alternative\s+Approach|Unverifiable|\[VERIFIED\]|\[INFERRED\]|NO_ISSUES_FOUND)\b"
)


def has_structured_review_signal(text: str, *, scene: str | None = None) -> bool:
    """Return True if review output contains structured severity/verdict or check-plan markers."""
    raw = text or ""
    if _REVIEW_STRUCTURED_RE.search(raw):
        return True
    if (scene or "").strip().lower() == "check-plan":
        return bool(_CHECK_PLAN_STRUCTURED_RE.search(raw))
    return False


def count_verified_file_line_citations(text: str, cwd: str) -> int:
    """Count distinct local `path:line` citations in `text` that resolve to real lines inside `cwd`."""
    if not text or not cwd:
        return 0
    try:
        root = pathlib.Path(cwd).expanduser().resolve()
    except OSError:
        return 0
    if not root.is_dir():
        return 0

    line_counts: dict[pathlib.Path, int] = {}
    basename_idx: dict[str, list[pathlib.Path]] | None = None
    seen: set[str] = set()
    verified = 0

    def _get_lines(path_obj: pathlib.Path) -> int | None:
        if path_obj not in line_counts:
            try:
                line_counts[path_obj] = len(path_obj.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                return None
        return line_counts[path_obj]

    for raw_line in text.splitlines():
        cleaned = _URL_STRIP_RE.sub("", raw_line)
        for m in _CITED_PATH_LINE_RE.finditer(cleaned):
            rel_str, start_s, end_s = m.group(1), m.group(2), m.group(3)
            start_ln = int(start_s)
            end_ln = int(end_s) if end_s else None
            label = f"{rel_str}:{start_ln}" + (f"-{end_ln}" if end_ln is not None else "")
            if label in seen:
                continue
            seen.add(label)
            try:
                cand = (root / rel_str).resolve()
                cand.relative_to(root)
            except (OSError, ValueError):
                continue

            candidates: list[pathlib.Path]
            if cand.is_file():
                candidates = [cand]
            elif "/" not in rel_str and "\\" not in rel_str:
                if basename_idx is None:
                    basename_idx = _index_workspace_basenames(root)
                candidates = []
                for p in basename_idx.get(rel_str, ()):
                    try:
                        rp = p.resolve()
                        rp.relative_to(root)
                        if rp.is_file():
                            candidates.append(rp)
                    except (OSError, ValueError):
                        continue
            else:
                candidates = []

            for path_obj in candidates:
                total = _get_lines(path_obj)
                if total is None:
                    continue
                if 1 <= start_ln <= total and (end_ln is None or start_ln <= end_ln <= total):
                    verified += 1
                    break
    return verified


_PROXY_PLACEHOLDER_TOKEN_RE = re.compile(
    r"\{\{(?:PERSON|ADDRESS|SECRET|EMAIL|PHONE|IP|USER|USERNAME|HOST|HOSTNAME|BUCKET|ACCOUNT|PASSWORD|MAC)_[A-Za-z0-9]{4,}\}\}"
)
_PROXY_PLACEHOLDER_CLAIM_RE = re.compile(
    r"(?:为占位符|占位符未还原|未还原[^\n]{0,16}占位符|多为占位符|"
    r"placeholder[s]?\s+(?:not\s+restored|unresolved|unrestored|redacted)|"
    r"replaced\s+with\s+(?:opaque\s+)?placeholders?)",
    re.IGNORECASE,
)
_BACKTICK_PATH_RE = re.compile(r"`([^`\n]{2,200})`")


def _collect_local_source_samples(
    text: str,
    cwd: str,
    files: list[str] | None = None,
    *,
    max_files: int = 12,
    max_bytes: int = 200_000,
) -> list[str]:
    """Read a bounded set of local source files referenced by the run to avoid false-positive proxy alerts."""
    if not cwd:
        return []
    try:
        root = pathlib.Path(cwd).expanduser().resolve()
    except OSError:
        return []
    if not root.is_dir():
        return []

    candidates: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()

    def _add_candidate(raw: str) -> None:
        raw_s = raw.strip().rstrip(".,;:)")
        if not raw_s or "://" in raw_s:
            return
        brace_m = re.match(r"^([^{]+)\{([^}]+)\}$", raw_s)
        if brace_m:
            prefix = brace_m.group(1)
            for part in brace_m.group(2).split(","):
                _add_candidate(prefix + part.strip())
            return
        p = pathlib.Path(raw_s).expanduser()
        cand = p if p.is_absolute() else (root / p)
        try:
            resolved = cand.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            return
        if resolved.is_dir():
            for child in sorted(resolved.iterdir()):
                if len(candidates) >= max_files:
                    break
                if child.is_file() and child.suffix.lower() in (".md", ".markdown", ".txt", ".mdx", ".rst"):
                    if child not in seen:
                        seen.add(child)
                        candidates.append(child)
            return
        if resolved.is_file() and resolved not in seen and len(candidates) < max_files:
            seen.add(resolved)
            candidates.append(resolved)

    for f in files or []:
        _add_candidate(str(f))
    if len(candidates) < max_files:
        for m in _BACKTICK_PATH_RE.finditer(text):
            if len(candidates) >= max_files:
                break
            token = m.group(1).strip()
            if "/" in token or token.endswith((".md", ".txt", ".py", ".ts", ".js", ".json")):
                _add_candidate(token)

    samples: list[str] = []
    for path in candidates[:max_files]:
        try:
            if path.stat().st_size > max_bytes:
                continue
            samples.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return samples


def detect_proxy_masking_artifacts(
    text: str,
    cwd: str,
    files: list[str] | None = None,
) -> list[str]:
    """Detect upstream privacy-proxy masking artifacts in worker output."""
    if not text:
        return []
    notes: list[str] = []
    raw_tokens = sorted(set(_PROXY_PLACEHOLDER_TOKEN_RE.findall(text)))
    has_claim = bool(_PROXY_PLACEHOLDER_CLAIM_RE.search(text))
    if not raw_tokens and not has_claim:
        return []

    samples = _collect_local_source_samples(text, cwd, files=files)

    if raw_tokens:
        foreign_tokens = [tok for tok in raw_tokens if not any(tok in s for s in samples)]
        if foreign_tokens:
            shown = ", ".join(foreign_tokens[:4])
            more = f" (+{len(foreign_tokens) - 4} more)" if len(foreign_tokens) > 4 else ""
            notes.append(f"un-rehydrated proxy placeholder(s) in output: {shown}{more}")

    if has_claim and samples:
        source_has_placeholders = any(
            _PROXY_PLACEHOLDER_TOKEN_RE.search(s) or "占位符" in s or "placeholder" in s.lower()
            for s in samples
        )
        if not source_has_placeholders:
            notes.append(
                "worker reported unresolved placeholders not present in source files (likely upstream privacy-proxy masking)"
            )
    return notes


def paths_overlap(a: pathlib.Path, b: pathlib.Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def check_parallel_write_overlap(
    tasks: list[dict[str, Any]],
    default_cwd: str | None,
    *,
    get_scene_fn: Any,
) -> str | None:
    """Return error message if parallel write tasks overlap on files/dirs, else None."""
    write_entries: list[tuple[str, str, list[pathlib.Path]]] = []
    for idx, spec in enumerate(tasks):
        base_cwd = os.path.realpath(os.path.abspath(spec.get("cwd") or default_cwd or os.getcwd()))
        scene_name = str(spec.get("scene") or spec.get("mode") or "research")
        try:
            sc = get_scene_fn(scene_name, cwd=base_cwd)
        except ValueError:
            continue
        if sc.access != "write":
            continue
        label = str(spec.get("label") or f"task-{idx + 1}")
        norm_paths: list[pathlib.Path] = []
        seen: set[pathlib.Path] = set()
        for f in spec.get("files") or []:
            p = pathlib.Path(str(f))
            if not p.is_absolute():
                p = pathlib.Path(base_cwd) / p
            rp = pathlib.Path(os.path.realpath(str(p)))
            if rp not in seen:
                seen.add(rp)
                norm_paths.append(rp)
        write_entries.append((label, base_cwd, norm_paths))

    if len(write_entries) < 2:
        return None

    by_cwd: dict[str, list[tuple[str, list[pathlib.Path]]]] = {}
    for label, base_cwd, paths in write_entries:
        by_cwd.setdefault(base_cwd, []).append((label, paths))
    for base_cwd, group in by_cwd.items():
        if len(group) > 1:
            missing = [lbl for lbl, paths in group if not paths]
            if missing:
                return (
                    f"Parallel write tasks in the same cwd ({base_cwd}) must declare disjoint `files` "
                    f"(missing `files` on: {', '.join(missing)})."
                )

    conflicts: list[str] = []
    for i in range(len(write_entries)):
        lbl_a, cwd_a, paths_a = write_entries[i]
        eff_a = paths_a or [pathlib.Path(cwd_a)]
        for j in range(i + 1, len(write_entries)):
            lbl_b, cwd_b, paths_b = write_entries[j]
            eff_b = paths_b or [pathlib.Path(cwd_b)]
            for pa in eff_a:
                for pb in eff_b:
                    if paths_overlap(pa, pb):
                        desc = str(pa) if pa == pb else f"{pa} <-> {pb}"
                        conflicts.append(f"{desc} ({lbl_a}, {lbl_b})")

    if conflicts:
        return (
            f"Overlapping files/directories assigned to parallel write tasks: {'; '.join(conflicts)}. "
            "Split disjoint file ownership or run sequentially."
        )
    return None
