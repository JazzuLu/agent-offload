#!/usr/bin/env python3
"""Zero-dependency Worker KV-cache & latency optimization leaf module (#162).

Strict leaf module (imports only `platform_io`, `snapshot`, and Python stdlib):
- Byte-stable prompt envelope builder (append-only dynamic fields after static context)
- Short-TTL warm session store with exclusive lease, git dirty-tree/HEAD invalidation,
  poisoning rejection, and strict isolation boundaries (`independent-plan`, `fact-check`,
  `exec`, `worktree=True`, `run_batch`, fallback `idx > 0`, non-sticky `route_group`)
- Bounded `review-diff` Round-1 diff preloader with sensitive-path filtering & redaction
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import subprocess
import time
import uuid
from typing import Any

import platform_io
import snapshot

DEFAULT_WARM_SESSION_TTL_SEC = 270  # Safe margin under Anthropic's 300s ephemeral TTL
DEFAULT_WARM_MAX_CONTEXT_TOKENS = 60_000
DIFF_PRELOAD_MAX_BYTES_POSIX = 8_000
DIFF_PRELOAD_MAX_BYTES_BATCH = 2_400

WARM_ELIGIBLE_SCENES: frozenset[str] = frozenset({"research", "review-diff", "check-plan"})
WARM_EXCLUDED_SCENES: frozenset[str] = frozenset({"independent-plan", "fact-check", "exec", "fast"})

_SENSITIVE_DIR_PARTS: frozenset[str] = frozenset({".ssh", ".aws", ".gnupg", ".kube", "secrets", "credentials"})
_SENSITIVE_NAME_RE = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\.[^/]+)?|id_rsa(?:\.[^/]+)?|id_ed25519(?:\.[^/]+)?|id_ecdsa|id_dsa|"
    r".*credentials?.*|.*secrets?.*|.*private[_-]?key.*|"
    r".*\.pem|.*\.key|.*\.p12|.*\.pfx|.*\.jks|\.netrc|\.npmrc|\.pypirc)$"
)
_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(['\"]?\bAuthorization\b['\"]?\s*[:=]\s*['\"]?(?:Bearer|Basic|Token)\s+)([^\s'\",;}{]+)"
)
_SECRET_VALUE_RE = re.compile(
    r"(?i)(['\"]?[A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|password|passwd|private[_-]?key|access[_-]?key)[A-Za-z0-9_.-]*['\"]?\s*[:=]\s*['\"]?)([^\s'\",;}{]{6,})"
)
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b"
)


def get_cache_config(user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read cache optimization settings from user config with safe bounded defaults."""
    raw = user_config.get("cache") if isinstance(user_config, dict) and isinstance(user_config.get("cache"), dict) else {}
    enabled = bool(raw.get("warm_sessions", True))
    try:
        ttl = int(raw.get("warm_session_ttl_sec", DEFAULT_WARM_SESSION_TTL_SEC))
    except (TypeError, ValueError):
        ttl = DEFAULT_WARM_SESSION_TTL_SEC
    ttl = max(30, min(600, ttl))
    try:
        max_ctx = int(raw.get("max_context_tokens", DEFAULT_WARM_MAX_CONTEXT_TOKENS))
    except (TypeError, ValueError):
        max_ctx = DEFAULT_WARM_MAX_CONTEXT_TOKENS
    max_ctx = max(10_000, min(200_000, max_ctx))
    diff_preload = bool(raw.get("diff_preload", True))
    return {
        "warm_sessions": enabled,
        "warm_session_ttl_sec": ttl,
        "max_context_tokens": max_ctx,
        "diff_preload": diff_preload,
    }


def is_cache_sticky_allowed(route_group_def: dict[str, Any] | None) -> bool:
    """Return True iff target is direct (None) or a route_group explicitly marked cache_sticky=True."""
    if route_group_def is None:
        return True
    return route_group_def.get("cache_sticky") is True


def compute_prompt_cache_key(cwd: str, scene: str) -> str:
    """Deterministic OpenAI-compatible prompt_cache_key for provider routing stickiness."""
    real_cwd = os.path.realpath(cwd) if cwd else ""
    digest = hashlib.sha256(f"{real_cwd}|{scene}".encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"ao-{scene}-{digest}"


def build_user_envelope(
    *,
    base_prompt: str,
    static_context: str = "",
    trust_constraint: str = "",
    timeout_sec: int | None = None,
    round_num: int = 1,
    round2_prompt: str = "",
    changed_files_delta: list[str] | None = None,
) -> str:
    """Assemble user turn in strict prefix-preserving order:

    `[static_context] -> [base_prompt] -> [append-only dynamic envelope]`
    Never prepends dynamic per-run fields before static content.
    """
    parts: list[str] = []
    static_clean = (static_context or "").strip()
    if static_clean:
        parts.append(static_clean)

    base_clean = (base_prompt or "").strip()
    if base_clean:
        parts.append(base_clean)

    dyn: list[str] = []
    if round_num >= 2 and (round2_prompt or "").strip():
        dyn.append(f"[ROUND {round_num} INSTRUCTIONS]\n{round2_prompt.strip()}")
    if changed_files_delta:
        delta_lines = "\n".join(f"- {p}" for p in changed_files_delta[:30])
        if len(changed_files_delta) > 30:
            delta_lines += f"\n- ... (+{len(changed_files_delta) - 30} more)"
        dyn.append(f"[CHANGED FILES SINCE PREVIOUS ROUND]\n{delta_lines}")
    if (trust_constraint or "").strip():
        dyn.append(trust_constraint.strip())
    if timeout_sec is not None and int(timeout_sec) > 0:
        dyn.append(
            f"Time budget: ~{int(timeout_sec)}s wall clock total. "
            "Keep exploration lean and finish with a concise final report before timeout."
        )
    if dyn:
        parts.append("\n\n".join(dyn))

    return "\n\n".join(parts)


def compute_git_fingerprints(work_dir: str) -> tuple[str, str, list[str]]:
    """Return `(head_sha, dirty_fingerprint, dirty_paths)` via `--no-optional-locks`."""
    head_sha = ""
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "HEAD"],
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
        )
        if proc.returncode == 0:
            head_sha = proc.stdout.strip()
    except Exception:
        head_sha = ""

    snap = snapshot.snapshot_git_state(work_dir)
    if not snap.get("is_git"):
        return head_sha, "", []
    hashes = snap.get("hashes") if isinstance(snap.get("hashes"), dict) else {}
    entries = snap.get("entries") if isinstance(snap.get("entries"), dict) else {}
    porcelain = str(snap.get("porcelain") or "")
    dirty_paths = sorted(set(str(k) for k in hashes.keys()) | set(str(k) for k in entries.keys()))
    payload = json.dumps(
        {
            "porcelain": porcelain,
            "entries": sorted((str(k), str(v)) for k, v in entries.items()),
            "hashes": sorted(hashes.items()),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    dirty_fp = hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()[:24]
    return head_sha, dirty_fp, dirty_paths


def _is_sensitive_relpath(rel_path: str) -> bool:
    norm = str(rel_path or "").replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return False
    parts = [p.lower() for p in norm.split("/") if p]
    if any(p in _SENSITIVE_DIR_PARTS for p in parts[:-1]):
        return True
    return bool(_SENSITIVE_NAME_RE.search(norm))


def _redact_diff_text(text: str) -> str:
    masked = _PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    masked = _KNOWN_TOKEN_RE.sub("[REDACTED_TOKEN]", masked)
    masked = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", masked)
    return _SECRET_VALUE_RE.sub(r"\1[REDACTED]", masked)


def _run_git_diff(work_dir: str, args: list[str], *, timeout: float = 4.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", "--no-optional-locks", *args],
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or ""
    except Exception:
        return 1, ""


def build_review_diff_preload(
    work_dir: str,
    *,
    binary: str | None = None,
    max_bytes: int | None = None,
) -> str:
    """Build bounded, redacted Round-1 `[GIT DIFF PRELOAD]` for `review-diff`."""
    if snapshot.git_toplevel(work_dir) is None:
        return ""
    is_batch = platform_io.is_batch_wrapper(binary)
    cap = int(max_bytes) if max_bytes is not None else (
        DIFF_PRELOAD_MAX_BYTES_BATCH if is_batch else DIFF_PRELOAD_MAX_BYTES_POSIX
    )
    if cap <= 0:
        return ""

    # Determine changed non-sensitive files across staged + unstaged (NUL-delimited for non-ASCII safety)
    rc_names, out_names = _run_git_diff(work_dir, ["diff", "--name-only", "-z", "HEAD"])
    use_head = rc_names == 0
    if not use_head:
        _, out_staged = _run_git_diff(work_dir, ["diff", "--cached", "--name-only", "-z"])
        _, out_work = _run_git_diff(work_dir, ["diff", "--name-only", "-z"])
        raw_files = list(dict.fromkeys([*(out_staged.split("\x00")), *(out_work.split("\x00"))]))
    else:
        raw_files = [f for f in out_names.split("\x00") if f]

    _, out_untracked = _run_git_diff(work_dir, ["ls-files", "--others", "--exclude-standard", "-z"])
    untracked_safe = [f for f in out_untracked.split("\x00") if f and not _is_sensitive_relpath(f)]

    safe_files = [f for f in raw_files if f and not _is_sensitive_relpath(f)]
    if not safe_files and not untracked_safe:
        return ""

    stat_out = ""
    if safe_files:
        if use_head:
            _, stat_out = _run_git_diff(work_dir, ["diff", "--stat", "HEAD", "--", *safe_files])
        else:
            _, s1 = _run_git_diff(work_dir, ["diff", "--cached", "--stat", "--", *safe_files])
            _, s2 = _run_git_diff(work_dir, ["diff", "--stat", "--", *safe_files])
            stat_out = "\n".join(x for x in (s1.strip(), s2.strip()) if x)

    stat_clean = _redact_diff_text(stat_out.strip())
    header = "[GIT DIFF PRELOAD — Round 1 snapshot (non-sensitive files only)]\n"
    if stat_clean:
        header += f"Diff stat:\n{stat_clean}\n"
    if untracked_safe:
        ut_list = ", ".join(untracked_safe[:20])
        if len(untracked_safe) > 20:
            ut_list += f" (+{len(untracked_safe) - 20} more)"
        header += f"Untracked new files: {ut_list}\n"

    if not safe_files:
        return header.strip()

    # On Windows .cmd/.bat shims, keep preload ultra-compact (stat + short diff within batch cap)
    remaining = cap - len(header.encode("utf-8", errors="replace"))
    if remaining < 400:
        return header.strip()

    if use_head:
        _, diff_out = _run_git_diff(work_dir, ["diff", "--unified=3", "HEAD", "--", *safe_files])
    else:
        _, d1 = _run_git_diff(work_dir, ["diff", "--cached", "--unified=3", "--", *safe_files])
        _, d2 = _run_git_diff(work_dir, ["diff", "--unified=3", "--", *safe_files])
        diff_out = "\n".join(x for x in (d1.strip(), d2.strip()) if x)

    diff_clean = _redact_diff_text(diff_out.strip())
    if not diff_clean:
        return header.strip()

    raw_bytes = diff_clean.encode("utf-8", errors="replace")
    if len(raw_bytes) > remaining:
        clipped = raw_bytes[: max(0, remaining - 80)].decode("utf-8", errors="ignore").rstrip()
        diff_clean = f"{clipped}\n... [diff truncated at {cap}B cap; run git diff on specific files if needed]"

    return f"{header}\n```diff\n{diff_clean}\n```".strip()


def warm_session_key(
    *,
    scene: str,
    cwd: str,
    backend: str,
    model: str,
    thinking: str,
    scene_sha256: str = "",
) -> str:
    real_cwd = os.path.realpath(cwd) if cwd else ""
    raw = f"{scene}|{real_cwd}|{backend}|{model}|{thinking}|{scene_sha256}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24]


def _store_paths(state_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    return state_dir / "warm_sessions.json", state_dir / "warm_sessions.lock"


def _load_store(store_path: pathlib.Path) -> dict[str, Any]:
    if not store_path.is_file():
        return {"v": 1, "entries": {}}
    try:
        data = json.loads(store_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return data
    except Exception:
        pass
    return {"v": 1, "entries": {}}


def _save_store(store_path: pathlib.Path, data: dict[str, Any]) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = store_path.with_suffix(".tmp")
    tmp.write_text(payload, encoding="utf-8")
    if not platform_io.is_windows():
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, store_path)


def _prune_expired(entries: dict[str, Any], *, now: float, ttl_sec: int) -> None:
    stale_keys = [
        k
        for k, rec in entries.items()
        if not isinstance(rec, dict)
        or (now - float(rec.get("updated_at") or 0.0) > max(ttl_sec * 2, 600))
    ]
    for k in stale_keys:
        entries.pop(k, None)


def acquire_warm_session(
    *,
    state_dir: pathlib.Path,
    scene: str,
    cwd: str,
    backend: str,
    model: str,
    thinking: str,
    scene_sha256: str = "",
    round_num: int = 1,
    is_retry: bool = False,
    worktree: bool = False,
    in_batch: bool = False,
    fallback_idx: int = 0,
    route_group_def: dict[str, Any] | None = None,
    user_config: dict[str, Any] | None = None,
    lease_ttl_sec: int | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Attempt to acquire an exclusive warm session lease under all #162 invariants."""
    cfg = get_cache_config(user_config)
    ts = time.time() if now is None else float(now)
    key = warm_session_key(
        scene=scene,
        cwd=cwd,
        backend=backend,
        model=model,
        thinking=thinking,
        scene_sha256=scene_sha256,
    )

    def _skip(reason: str, head_sha: str = "", dirty_fp: str = "", dirty_paths: list[str] | None = None) -> dict[str, Any]:
        return {
            "key": key,
            "reused": False,
            "eligible": False,
            "session_id": None,
            "lease_id": None,
            "reason": reason,
            "changed_files_delta": [],
            "head_sha": head_sha,
            "dirty_fp": dirty_fp,
            "dirty_paths": list(dirty_paths or []),
        }

    if not cfg["warm_sessions"]:
        return _skip("disabled")
    if scene in WARM_EXCLUDED_SCENES or scene not in WARM_ELIGIBLE_SCENES:
        return _skip("scene_excluded")
    if worktree:
        return _skip("worktree_isolated")
    if in_batch:
        return _skip("batch_concurrent")
    if fallback_idx > 0:
        return _skip("fallback_model_switch")
    if not is_cache_sticky_allowed(route_group_def):
        return _skip("route_group_not_sticky")

    head_sha, dirty_fp, dirty_paths = compute_git_fingerprints(cwd)
    lease_id = uuid.uuid4().hex[:12]
    ttl_sec = int(cfg["warm_session_ttl_sec"])
    max_ctx = int(cfg["max_context_tokens"])
    eff_lease_ttl = max(ttl_sec, int(lease_ttl_sec) if lease_ttl_sec else 300)

    store_path, lock_path = _store_paths(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        lock_ctx = platform_io.file_lock(lock_path, fail_open=False)
    except OSError:
        return _skip("lock_busy", head_sha, dirty_fp, dirty_paths)
    try:
        with lock_ctx:
            data = _load_store(store_path)
            entries = data["entries"]
            _prune_expired(entries, now=ts, ttl_sec=ttl_sec)
            rec = entries.get(key)
            if not isinstance(rec, dict):
                entries[key] = {
                    "session_id": None,
                    "backend_emitted": False,
                    "updated_at": ts,
                    "est_context_tokens": 0,
                    "head_sha": head_sha,
                    "dirty_fp": dirty_fp,
                    "dirty_paths": dirty_paths,
                    "lease_id": lease_id,
                    "lease_expires_at": ts + eff_lease_ttl,
                }
                _save_store(store_path, data)
                return {
                    "key": key,
                    "reused": False,
                    "eligible": True,
                    "session_id": None,
                    "lease_id": lease_id,
                    "reason": "cold_miss",
                    "changed_files_delta": [],
                    "head_sha": head_sha,
                    "dirty_fp": dirty_fp,
                    "dirty_paths": dirty_paths,
                }

            # Check exclusive lease contention
            if rec.get("lease_id") and float(rec.get("lease_expires_at") or 0.0) > ts:
                return _skip("lease_contended", head_sha, dirty_fp, dirty_paths)

            sid = rec.get("session_id")
            age = ts - float(rec.get("updated_at") or 0.0)
            est_ctx = int(rec.get("est_context_tokens") or 0)
            can_reuse = True
            miss_reason = "warm_hit"
            changed_delta: list[str] = []

            if not sid:
                can_reuse, miss_reason = False, "no_session_id"
            elif backend != "pi" and not rec.get("backend_emitted"):
                can_reuse, miss_reason = False, "non_pi_unverified_id"
            elif age > ttl_sec:
                can_reuse, miss_reason = False, "ttl_expired"
            elif est_ctx > max_ctx:
                can_reuse, miss_reason = False, "context_ceiling"
            elif str(rec.get("head_sha") or "") != str(head_sha or ""):
                can_reuse, miss_reason = False, "git_head_changed"
            else:
                prev_dirty_fp = str(rec.get("dirty_fp") or "")
                if scene == "review-diff" and round_num >= 2:
                    # Review-diff Round-2 expects working-tree fixes since Round-1; inject changed-file delta
                    prev_paths = set(rec.get("dirty_paths") or [])
                    cur_paths = set(dirty_paths)
                    if prev_dirty_fp != dirty_fp:
                        changed_delta = sorted(cur_paths | (prev_paths - cur_paths))
                elif prev_dirty_fp != dirty_fp and not is_retry:
                    can_reuse, miss_reason = False, "dirty_tree_changed"

            rec["lease_id"] = lease_id
            rec["lease_expires_at"] = ts + eff_lease_ttl
            if not can_reuse:
                rec["session_id"] = None
                rec["backend_emitted"] = False
                rec["est_context_tokens"] = 0
                rec["head_sha"] = head_sha
                rec["dirty_fp"] = dirty_fp
                rec["dirty_paths"] = dirty_paths
                rec["updated_at"] = ts
            _save_store(store_path, data)
            return {
                "key": key,
                "reused": can_reuse,
                "eligible": True,
                "session_id": str(sid) if can_reuse else None,
                "lease_id": lease_id,
                "reason": miss_reason,
                "changed_files_delta": changed_delta,
                "head_sha": head_sha,
                "dirty_fp": dirty_fp,
                "dirty_paths": dirty_paths,
            }
    except OSError:
        return _skip("lock_busy", head_sha, dirty_fp, dirty_paths)


def release_warm_session(
    *,
    state_dir: pathlib.Path,
    key: str,
    lease_id: str | None,
    session_id: str | None = None,
    backend_emitted: bool = False,
    clean_ok: bool = False,
    clean_timeout_retryable: bool = False,
    poisoned: bool = False,
    context_tokens: int = 0,
    head_sha: str = "",
    dirty_fp: str = "",
    dirty_paths: list[str] | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> None:
    """Release an exclusive warm-session lease and promote, clear, or purge the entry."""
    if not lease_id:
        return
    cfg = get_cache_config(user_config)
    ts = time.time() if now is None else float(now)
    max_ctx = int(cfg["max_context_tokens"])
    store_path, lock_path = _store_paths(state_dir)
    if not store_path.parent.exists():
        return
    try:
        with platform_io.file_lock(lock_path, fail_open=False):
            data = _load_store(store_path)
            entries = data["entries"]
            rec = entries.get(key)
            if not isinstance(rec, dict) or rec.get("lease_id") != lease_id:
                return
            if poisoned:
                entries.pop(key, None)
                _save_store(store_path, data)
                return
            if (clean_ok or clean_timeout_retryable) and session_id and int(context_tokens or 0) <= max_ctx:
                rec["session_id"] = str(session_id)
                rec["backend_emitted"] = bool(backend_emitted)
                rec["updated_at"] = ts
                rec["est_context_tokens"] = max(0, int(context_tokens or 0))
                rec["head_sha"] = head_sha
                rec["dirty_fp"] = dirty_fp
                rec["dirty_paths"] = list(dirty_paths or [])
                rec["lease_id"] = None
                rec["lease_expires_at"] = 0.0
            else:
                # Do not retain an unpromoted/oversized/broken session
                entries.pop(key, None)
            _save_store(store_path, data)
    except OSError:
        return


def estimate_session_context_tokens(parsed: dict[str, Any]) -> int:
    """Return accurate single-turn context size (last turn for pi, per-turn average fallback)."""
    last_turn = int(parsed.get("last_turn_context_tokens") or 0)
    if last_turn > 0:
        return last_turn
    total = (
        int(parsed.get("input_tokens") or 0)
        + int(parsed.get("cache_read_tokens") or 0)
        + int(parsed.get("cache_write_tokens") or 0)
    )
    turns = max(1, int(parsed.get("turns") or 1))
    return total // turns


def mark_warm_holder(
    warm_holder: dict[str, Any] | None,
    *,
    parsed: dict[str, Any],
    session_id: str | None,
    backend_name: str,
    ok: bool = False,
    timed_out: bool = False,
    poisoned: bool = False,
) -> None:
    """Record run outcome onto a warm_holder dict for release in finally."""
    if not warm_holder or not warm_holder.get("lease_id"):
        return
    wrapup_hit = bool(parsed.get("wrapup_triggered"))
    is_poison = bool(poisoned or wrapup_hit or parsed.get("stall_detected"))
    warm_holder.update({
        "session_id": session_id,
        "backend_emitted": bool(parsed.get("backend_session_id")) or backend_name == "pi",
        "clean_ok": bool(ok and not is_poison),
        "clean_timeout_retryable": bool(timed_out and not is_poison and int(parsed.get("turns") or 0) >= 1),
        "poisoned": is_poison,
        "context_tokens": estimate_session_context_tokens(parsed),
    })


def prepare_warm_prompt(
    *,
    state_dir: pathlib.Path,
    scene_name: str,
    scene_tier: str,
    scene_prompt: str,
    round2_prompt: str,
    base_prompt: str,
    trust_txt: str,
    work_dir: str,
    backend_name: str,
    backend_binary: str | None,
    supports_resume: bool,
    model: str,
    thinking: str,
    clean_session: str | None,
    active_round: int,
    effective_timeout: int,
    files: list[str] | None,
    worktree: bool,
    in_batch: bool,
    fallback_idx: int,
    route_group_def: dict[str, Any] | None,
    user_config: dict[str, Any] | None,
    warm_holder: dict[str, Any] | None,
) -> tuple[str, str, dict[str, Any]]:
    """Acquire optional warm session, preload Round-1 diff, and return `(sys_prompt, final_prompt, warm_info)`."""
    cache_cfg = get_cache_config(user_config)
    warm_info: dict[str, Any] = {"reused": False, "session_id": None, "changed_files_delta": []}
    if clean_session is None and supports_resume and backend_name != "api":
        sc_sha = hashlib.sha256((scene_prompt or "").encode("utf-8", errors="replace")).hexdigest()[:16]
        warm_info = acquire_warm_session(
            state_dir=state_dir,
            scene=scene_name,
            cwd=work_dir,
            backend=backend_name,
            model=model,
            thinking=thinking,
            scene_sha256=sc_sha,
            round_num=active_round,
            worktree=worktree,
            in_batch=in_batch,
            fallback_idx=fallback_idx,
            route_group_def=route_group_def,
            user_config=user_config,
            lease_ttl_sec=effective_timeout + 60,
        )
        if warm_holder is not None and warm_info.get("lease_id"):
            warm_holder.update(warm_info)
            warm_holder["user_config"] = user_config

    diff_preload = (
        build_review_diff_preload(work_dir, binary=backend_binary)
        if (
            scene_name == "review-diff"
            and active_round == 1
            and not files
            and not warm_info.get("reused")
            and cache_cfg["diff_preload"]
            and backend_name != "api"
            and not worktree
        )
        else ""
    )
    final_prompt = build_user_envelope(
        base_prompt=base_prompt,
        static_context=diff_preload,
        trust_constraint=trust_txt,
        timeout_sec=effective_timeout if scene_tier != "fast" else None,
        round_num=active_round,
        round2_prompt=round2_prompt,
        changed_files_delta=warm_info.get("changed_files_delta") or None,
    )
    return scene_prompt, final_prompt, warm_info


def finalize_warm_holder(warm_holder: dict[str, Any] | None, *, state_dir: pathlib.Path) -> None:
    """Release warm_holder lease safely (fail-open for runner finally blocks)."""
    if not warm_holder or not warm_holder.get("lease_id"):
        return
    try:
        release_warm_session(
            state_dir=state_dir,
            key=str(warm_holder["key"]),
            lease_id=warm_holder.get("lease_id"),
            session_id=warm_holder.get("session_id"),
            backend_emitted=bool(warm_holder.get("backend_emitted")),
            clean_ok=bool(warm_holder.get("clean_ok")),
            clean_timeout_retryable=bool(warm_holder.get("clean_timeout_retryable")),
            poisoned=bool(warm_holder.get("poisoned")),
            context_tokens=int(warm_holder.get("context_tokens") or 0),
            head_sha=str(warm_holder.get("head_sha") or ""),
            dirty_fp=str(warm_holder.get("dirty_fp") or ""),
            dirty_paths=warm_holder.get("dirty_paths"),
            user_config=warm_holder.get("user_config"),
        )
    except Exception:
        pass
