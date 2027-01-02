#!/usr/bin/env python3
"""Leaf runtime paths, atomic private file helpers & file-backed job store (#38, #26).

Zero `import offload`, `import runner`, or `import jobs` — shared cleanly by
`runner.py`, `jobs.py`, `handoff.py`, and `ui.py` without import cycles.

Cross-platform (native Windows + POSIX) via the leaf `platform_io` module:
exclusive locking, atomic replace, PID liveness/identity.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import pathlib
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import platform_io  # noqa: E402
from backends import default_state_root  # noqa: E402

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
_DEFAULT_STATE_ROOT = default_state_root()
STATE_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_STATE_DIR", str(_DEFAULT_STATE_ROOT / "state")))
LOG_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_LOG_DIR", str(_DEFAULT_STATE_ROOT / "logs")))
SESSION_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_SESSION_DIR", str(_DEFAULT_STATE_ROOT / "sessions")))

JOB_STATES = ("starting", "working", "needs_input", "completed", "failed", "interrupted", "stopped")
ACTIVE_STATES = ("starting", "working")
TERMINAL_STATES = ("needs_input", "completed", "failed", "interrupted", "stopped")

NEEDS_BRAIN_MARKER = "[NEEDS_BRAIN_DECISION]"
STARTUP_GRACE_SEC = 10.0
MAX_PARTIAL_CHARS = 8000

# Linked-resume flow (#213): kinds a needs_input checkpoint may carry, and the
# subset that MUST be confirmed by a human in an interactive TTY (never MCP).
INPUT_REQUEST_KINDS = ("clarification", "auth_login", "captcha", "approval", "secret_form")
HUMAN_APPROVAL_KINDS = frozenset({"approval", "auth_login", "captcha", "secret_form"})
_SECRET_FIELD_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _extract_allowlist_host(pattern: str) -> str:
    p = pattern.strip().lower()
    if "://" in p:
        try:
            p = (urlparse(p).hostname or "").lower()
        except ValueError:
            return ""
    else:
        p = p.split("/", 1)[0]
        if ":" in p and not p.startswith("["):
            p = p.split(":", 1)[0]
    return p.rstrip(".")


def _host_matches_network_allowlist(host_lower: str, allowed_hosts: list[str] | tuple[str, ...] | set[str] | frozenset[str]) -> bool:
    for raw_pat in allowed_hosts:
        if not isinstance(raw_pat, str) or not raw_pat.strip():
            continue
        pat = _extract_allowlist_host(raw_pat)
        if not pat or pat == "*":
            continue
        if pat.startswith("*."):
            suffix = pat[2:]
            if suffix and "." in suffix and host_lower.endswith("." + suffix) and len(host_lower) > len(suffix) + 1:
                return True
        elif host_lower == pat:
            return True
    return False


def validate_action_url(
    raw_url: Any,
    *,
    allowed_hosts: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
) -> str | None:
    """Return a safe public ``https://`` URL string, or ``None`` when invalid/unsafe.

    Blocks credentials-in-URL, localhost/*.local/*.internal hosts, any
    loopback/private/link-local/unspecified/reserved/multicast IP literal,
    and (when ``allowed_hosts`` is supplied) hosts outside ``trust.permissions.network``.
    """
    if not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    if not url or any(ch in url for ch in ("\r", "\n", "\t", " ")):
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if (parsed.scheme or "").lower() != "https":
        return None
    hostname = parsed.hostname or ""
    if not hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    host_lower = hostname.lower().rstrip(".")
    if host_lower == "localhost" or host_lower.endswith(".localhost"):
        return None
    if host_lower.endswith(".local") or host_lower.endswith(".internal"):
        return None
    ip_candidate = host_lower[1:-1] if host_lower.startswith("[") and host_lower.endswith("]") else host_lower
    try:
        ip = ipaddress.ip_address(ip_candidate)
    except ValueError:
        # Block single-label hosts and obfuscated decimal/hex/octal IPv4 literals (e.g. 2130706433, 0x7f000001, 127.1)
        labels = host_lower.split(".")
        if len(labels) < 2:
            return None
        if all(
            lbl.isdigit() or (lbl.startswith("0x") and len(lbl) > 2 and all(c in "0123456789abcdef" for c in lbl[2:]))
            for lbl in labels
        ):
            return None
        if allowed_hosts is not None and not _host_matches_network_allowlist(host_lower, allowed_hosts):
            return None
        return url
    mapped = getattr(ip, "ipv4_mapped", None)
    check_ips = (ip, mapped) if mapped is not None else (ip,)
    for cand in check_ips:
        if (
            not cand.is_global
            or cand.is_loopback
            or cand.is_private
            or cand.is_link_local
            or cand.is_unspecified
            or cand.is_reserved
            or cand.is_multicast
        ):
            return None
    if allowed_hosts is not None and not _host_matches_network_allowlist(host_lower, allowed_hosts):
        return None
    return url


def normalize_input_request(
    raw: Any,
    *,
    allowed_hosts: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
) -> dict[str, Any] | None:
    """Validate + normalize a needs_input ``input_request`` payload; ``None`` when invalid."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind")
    prompt = raw.get("prompt")
    if kind not in INPUT_REQUEST_KINDS:
        return None
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    norm: dict[str, Any] = {"kind": kind, "prompt": prompt.strip()}
    choices = raw.get("choices")
    if isinstance(choices, list):
        cleaned = [c.strip() for c in choices if isinstance(c, str) and c.strip()]
        if len(cleaned) > 12:
            cleaned = cleaned[:12]
        if cleaned:
            norm["choices"] = cleaned
    expires_at = raw.get("expires_at")
    if isinstance(expires_at, str) and expires_at.strip():
        norm["expires_at"] = expires_at.strip()
    raw_action_url = raw.get("action_url")
    action_url = validate_action_url(raw_action_url, allowed_hosts=allowed_hosts)
    if raw_action_url and isinstance(raw_action_url, str) and raw_action_url.strip():
        norm["action_url"] = action_url
        norm["action_url_blocked"] = action_url is None
    else:
        norm["action_url"] = action_url
        norm["action_url_blocked"] = bool(raw.get("action_url_blocked"))

    raw_fields = raw.get("secret_fields")
    if isinstance(raw_fields, list):
        norm_fields: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for item in raw_fields[:16]:
            if not isinstance(item, dict):
                continue
            fname = str(item.get("name") or "").strip()
            if not fname or not _SECRET_FIELD_NAME_RE.match(fname) or fname in seen_names:
                continue
            seen_names.add(fname)
            label = str(item.get("label") or fname).strip()[:120]
            hint = str(item.get("hint") or "").strip()[:240]
            f_entry: dict[str, Any] = {
                "name": fname,
                "label": label,
                "secret": bool(item.get("secret", True)),
                "required": bool(item.get("required", True)),
            }
            if hint:
                f_entry["hint"] = hint
            norm_fields.append(f_entry)
        if norm_fields:
            norm["secret_fields"] = norm_fields
    if kind == "secret_form" and not norm.get("secret_fields"):
        return None
    return norm


def is_input_request_expired(input_request: dict[str, Any] | None, *, now: float | None = None) -> bool:
    """True when ``input_request.expires_at`` is present, parseable, and past.

    Missing or unparseable ``expires_at`` never counts as expired.
    """
    if not isinstance(input_request, dict):
        return False
    raw = input_request.get("expires_at")
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        expiry = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    expiry_ts: float | None
    try:
        expiry_ts = expiry.timestamp()
    except (OSError, OverflowError, ValueError):
        return False
    return (time.time() if now is None else float(now)) >= expiry_ts


class JobError(ValueError):
    """Raised for unknown job ids or malformed job state."""


def ensure_private_dir(path: pathlib.Path) -> None:
    """Create ``path`` (parents included); 0o700 mode applied best-effort on POSIX only."""
    platform_io.ensure_private_dir(path)


def atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    """Atomic JSON write with owner-only POSIX 0600 & Windows AV retry-backoff (zero subprocess)."""
    platform_io.write_private_text(
        path,
        json.dumps(data, ensure_ascii=False, indent=2),
        fail_closed=False,
        restrict_acl=False,
    )


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def jobs_dir() -> pathlib.Path:
    """Private jobs directory under the live ``job_store.STATE_DIR`` (test-overridable)."""
    d = STATE_DIR / "jobs"
    ensure_private_dir(d)
    return d


def validate_job_id(job_id: str) -> str:
    if not isinstance(job_id, str) or not job_id or not all(c in "0123456789abcdef" for c in job_id):
        raise JobError(f"Invalid job id: {job_id!r}")
    return job_id


def job_path(job_id: str) -> pathlib.Path:
    safe = validate_job_id(job_id)
    return jobs_dir() / f"{safe}.json"


def cancel_flag_path(job_id: str) -> pathlib.Path:
    """Cooperative cancel sentinel watched by the detached worker (``<job_id>.cancel``)."""
    safe = validate_job_id(job_id)
    return jobs_dir() / f"{safe}.cancel"


def _lock_path(path: pathlib.Path) -> pathlib.Path:
    return path.with_suffix(path.suffix + ".lock")


@contextlib.contextmanager
def job_lock(path: pathlib.Path):
    """Exclusive lock on ``<job>.json.lock`` (``flock`` on POSIX, ``msvcrt`` on Windows)."""
    with platform_io.file_lock(_lock_path(path)):
        yield


def read_job(path: pathlib.Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise JobError(f"Unknown job: {path.stem}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise JobError(f"Unreadable job state {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise JobError(f"Malformed job state: {path.name}")
    return data


def write_job(path: pathlib.Path, record: dict[str, Any]) -> None:
    record["updated_at"] = now_iso()
    record["updated_epoch"] = time.time()
    atomic_write_json(path, record)


def update_job(path: pathlib.Path, mutator) -> dict[str, Any]:
    """Locked read-modify-write. ``mutator`` receives the current record."""
    with job_lock(path):
        record = read_job(path)
        mutator(record)
        write_job(path, record)
        return record


def pid_alive(pid: int | None) -> bool:
    """True when ``pid`` refers to a live process (never kills or signals it)."""
    return platform_io.pid_alive(pid)


def read_proc_identity(pid: int) -> tuple[str | None, str | None]:
    """Return ``(proc_start, proc_cmdline)`` for a live pid, or ``(None, None)``."""
    return platform_io.read_proc_identity(pid)


def process_matches_job(pid: int | None, job_id: str, record: dict[str, Any] | None = None) -> bool:
    """Verify ``pid`` is alive AND still belongs to this worker (guards against PID reuse)."""
    if not pid_alive(pid):
        return False
    assert isinstance(pid, int)
    rec = record or {}

    expected_pgid = rec.get("pgid")
    if isinstance(expected_pgid, int) and expected_pgid > 0 and hasattr(os, "getpgid"):
        try:
            actual_pgid = os.getpgid(pid)
            if actual_pgid != expected_pgid and pid != os.getpid():
                return False
        except OSError:
            pass

    cur_start, cur_cmdline = read_proc_identity(pid)
    expected_start = rec.get("proc_start")
    expected_cmdline = rec.get("proc_cmdline")

    if expected_start and cur_start and cur_start != expected_start:
        return False
    if job_id and cur_cmdline and job_id in cur_cmdline:
        return True
    if expected_cmdline and cur_cmdline:
        return cur_cmdline == expected_cmdline
    return True


NEEDS_INPUT_STALE_SEC = 86_400.0


def parse_job_ts(val: Any) -> float | None:
    """Parse float/int epoch or ISO timestamp (``Z``, ``+08:00``, ``+0800``) into unix seconds."""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        fv = float(val)
        return fv if fv > 0 else None
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            continue
    return None


def _needs_input_reference_epoch(
    record: dict[str, Any],
    *,
    file_mtime: float | None = None,
) -> float | None:
    """Resolve age anchor for ``needs_input`` jobs (prefers ``finished_at`` so metadata touches don't reset staleness)."""
    for key in ("finished_at", "updated_epoch", "updated_at", "created_epoch", "created_at"):
        ts = parse_job_ts(record.get(key))
        if ts is not None:
            return ts
    if isinstance(file_mtime, (int, float)) and file_mtime > 0:
        return float(file_mtime)
    return None


def public_view(
    record: dict[str, Any],
    *,
    now: float | None = None,
    file_mtime: float | None = None,
) -> dict[str, Any]:
    """Caller-facing view: full record minus the internal request payload AND
    the single-use ``checkpoint_token`` (never leak the bearer token to
    status/board/UI), plus lifecycle attention & dismissal flags (#302)."""
    now_ts = time.time() if now is None else float(now)
    view = {k: v for k, v in record.items() if k not in ("request", "checkpoint_token")}
    view["job_file"] = str(job_path(record["job_id"]))
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    view["scene"] = (request or {}).get("scene") or view.get("scene") or ""
    status = str(record.get("status") or "")
    is_live_active = status in ACTIVE_STATES
    is_resumed = bool(record.get("resumed_by")) or bool(record.get("checkpoint_consumed"))
    is_dismissed = bool(record.get("dismissed_at"))
    is_actionable_needs_input = (status == "needs_input" and not is_resumed and not is_dismissed)
    needs_input_age_sec = 0.0
    if is_actionable_needs_input:
        ref_ts = _needs_input_reference_epoch(record, file_mtime=file_mtime)
        if ref_ts is not None:
            needs_input_age_sec = max(0.0, now_ts - ref_ts)
    is_stale_needs_input = bool(is_actionable_needs_input and needs_input_age_sec >= NEEDS_INPUT_STALE_SEC)
    needs_attention = bool(is_live_active or (is_actionable_needs_input and not is_stale_needs_input))

    view["needs_attention"] = needs_attention
    view["is_actionable_needs_input"] = is_actionable_needs_input
    view["is_stale_needs_input"] = is_stale_needs_input
    if is_actionable_needs_input:
        view["needs_input_age_sec"] = round(needs_input_age_sec, 1)
    if record.get("status") == "needs_input" or "checkpoint_consumed" in record:
        view["has_checkpoint_token"] = bool(record.get("checkpoint_token"))
        view["checkpoint_consumed"] = bool(record.get("checkpoint_consumed"))
    return view


def _within_startup_grace(record: dict[str, Any]) -> bool:
    if record.get("status") != "starting" or record.get("pid") is not None:
        return False
    created_epoch = record.get("created_epoch")
    if isinstance(created_epoch, (int, float)):
        return (time.time() - float(created_epoch)) < STARTUP_GRACE_SEC
    return False


def self_heal(record: dict[str, Any], path: pathlib.Path) -> dict[str, Any]:
    """Rewrite active records whose worker PID is gone/reused as ``interrupted`` under lock."""
    status = record.get("status")
    if status not in ACTIVE_STATES:
        return record
    if _within_startup_grace(record):
        return record
    if process_matches_job(record.get("pid"), str(record.get("job_id") or ""), record):
        return record

    def _heal(current: dict[str, Any]) -> None:
        cur_status = current.get("status")
        if cur_status not in ACTIVE_STATES:
            return
        if _within_startup_grace(current):
            return
        if process_matches_job(current.get("pid"), str(current.get("job_id") or ""), current):
            return
        current["status"] = "interrupted"
        current["finished_at"] = current.get("finished_at") or now_iso()
        current["error"] = current.get("error") or "worker process disappeared before writing a terminal state"

    return update_job(path, _heal)


def job_status(job_id: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
    """One job (self-healed) or a board of every job when ``job_id`` is omitted."""
    if job_id is None:
        records = []
        for path in sorted(jobs_dir().glob("*.json")):
            try:
                rec = read_job(path)
            except JobError:
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = None
            records.append(public_view(self_heal(rec, path), file_mtime=mtime))
        return records
    path = job_path(job_id)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    return public_view(self_heal(read_job(path), path), file_mtime=mtime)


def job_result(job_id: str) -> dict[str, Any]:
    """Terminal payload for a job (non-blocking while active)."""
    view = job_status(job_id)
    assert isinstance(view, dict)
    if view["status"] in ACTIVE_STATES:
        return {"ready": False, "job_id": job_id, "status": view["status"], "job_file": view["job_file"]}
    result = view.get("result")
    if not isinstance(result, dict):
        result = {
            "ok": False,
            "partial": bool(view.get("partial")),
            "text": view.get("partial_text") or "",
            "error": view.get("error"),
            "log_path": view.get("log_path"),
            "trace_path": view.get("trace_path"),
        }
    out: dict[str, Any] = {
        "ready": True,
        "job_id": job_id,
        "status": view["status"],
        "partial": bool(view.get("partial")),
        "result": result,
        "log_path": view.get("log_path"),
        "trace_path": view.get("trace_path"),
        "error": view.get("error"),
        "job_file": view["job_file"],
    }
    receipt = str(result.get("receipt") or "").strip() if isinstance(result, dict) else ""
    if receipt:
        out["receipt"] = receipt
    for _link_key in (
        "input_request",
        "remote_session_id",
        "parent_job_id",
        "resumed_by",
        "checkpoint_consumed",
        "needs_attention",
        "is_actionable_needs_input",
        "is_stale_needs_input",
        "needs_input_age_sec",
        "dismissed_at",
        "dismissed_reason",
        "dismissed_from",
    ):
        if _link_key in view:
            out[_link_key] = view[_link_key]
    return out


def format_status(view: dict[str, Any] | list[dict[str, Any]]) -> str:
    rows = view if isinstance(view, list) else [view]
    if not rows:
        return "(no jobs)"
    lines = []
    for r in rows:
        bits = [f"{r['job_id']}", f"status={r['status']}"]
        if r.get("pid"):
            bits.append(f"pid={r['pid']}")
        req_scene = str(r.get("scene") or "")
        lines.append(" | ".join(bits) + (f" | scene={req_scene}" if req_scene else ""))
        if r.get("error"):
            lines.append(f"    error: {r['error']}")
        if r.get("partial_text"):
            preview = str(r["partial_text"]).strip().splitlines()
            lines.append(f"    partial: {preview[0][:160] if preview else ''}")
        if r.get("status") == "needs_input":
            iq = r.get("input_request") if isinstance(r.get("input_request"), dict) else {}
            lines.append(
                f"    needs_input: kind={iq.get('kind') or '?'} | prompt: {str(iq.get('prompt') or '')[:120]}"
                + (f" | expires_at={iq.get('expires_at')}" if iq.get("expires_at") else "")
            )
            if r.get("resumed_by"):
                lines.append(f"    resumed_by={r['resumed_by']}")
            lines.append(f"    resume: offload.py resume {r['job_id']} --confirmed  (or --input '...')")
    return "\n".join(lines)


def format_result(payload: dict[str, Any]) -> str:
    if not payload.get("ready"):
        return f"[job {payload['job_id']}] still working — poll `offload.py status {payload['job_id']}`"
    res = payload.get("result") or {}
    if payload.get("status") == "needs_input":
        iq = payload.get("input_request") if isinstance(payload.get("input_request"), dict) else {}
        lines = [f"[job {payload['job_id']}] status=needs_input kind={iq.get('kind') or '?'}"]
        prompt = str(iq.get("prompt") or "").strip()
        if prompt:
            lines.append(f"prompt: {prompt[:160]}")
        if payload.get("resumed_by"):
            lines.append(f"resumed_by={payload['resumed_by']}")
        if iq.get("expires_at"):
            lines.append(f"expires_at={iq['expires_at']}")
        lines.append(f"resume: offload.py resume {payload['job_id']} --confirmed  (or --input '...')")
        return "\n".join(lines)
    text = str(res.get("brain_text") or res.get("text") or payload.get("error") or "").strip()
    header = f"[job {payload['job_id']}] status={payload['status']}"
    if not text:
        return header
    receipt = str(res.get("receipt") or payload.get("receipt") or "").strip()
    if receipt and "⚡ AO:" not in text:
        text = f"{text}\n{receipt}"
    return f"{header}\n{text}"


# Private aliases for internal compatibility
_ensure_private_dir = ensure_private_dir
_atomic_write_json = atomic_write_json
_now = now_iso
_validate_job_id = validate_job_id
_job_path = job_path
_cancel_flag_path = cancel_flag_path
_job_lock = job_lock
_read_job = read_job
_write_job = write_job
_update_job = update_job
_read_proc_identity = read_proc_identity
_pid_alive = pid_alive
_process_matches_job = process_matches_job
_public_view = public_view
_self_heal = self_heal


def record_needs_input(
    job_id: str,
    *,
    input_request: dict[str, Any],
    remote_session_id: str | None = None,
    checkpoint_token: str | None = None,
    partial_text: str | None = None,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    allowed_action_hosts: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Atomically move ``job_id`` into ``needs_input`` with a fresh checkpoint token.

    Validates + normalizes ``input_request``, generates a single-use
    ``secrets.token_urlsafe(24)`` checkpoint token, and links the awaited
    remote session id so a later ``jobs.resume_job`` can reattach.
    """
    safe_id = validate_job_id(job_id)
    norm = normalize_input_request(input_request, allowed_hosts=allowed_action_hosts)
    if norm is None:
        raise JobError(f"Invalid input_request for job {safe_id}: {input_request!r}")
    token = checkpoint_token if isinstance(checkpoint_token, str) and checkpoint_token.strip() else secrets.token_urlsafe(24)
    now_str = now_iso()

    def _mutator(current: dict[str, Any]) -> None:
        if current.get("status") == "stopped":
            return
        current["status"] = "needs_input"
        current["finished_at"] = current.get("finished_at") or now_str
        current["input_request"] = norm
        current["remote_session_id"] = remote_session_id
        current["checkpoint_token"] = token
        current["checkpoint_consumed"] = False
        current["resumed_by"] = None
        if partial_text is not None:
            current["partial_text"] = partial_text
        if result is not None:
            current["result"] = result
        if error is not None:
            current["error"] = error

    return update_job(job_path(safe_id), _mutator)


class OffloadPolicyError(ValueError):
    """Raised when an offload request violates routing, overlap, or safety policy."""


class OffloadCancelledError(RuntimeError):
    """Raised when an in-flight offload request is cancelled by the MCP client."""


def gc_old_sessions(
    session_dir: pathlib.Path | None = None,
    *,
    retention_seconds: int = 7 * 86400,
    max_files: int = 100,
) -> None:
    """Prune expired or excess session jsonl logs best-effort."""
    try:
        sdir = session_dir if session_dir is not None else SESSION_DIR
        if not sdir.exists():
            return
        entries = list(sdir.rglob("*.jsonl"))
        cutoff = time.time() - retention_seconds
        survivors: list[tuple[float, pathlib.Path]] = []
        for p in entries:
            try:
                mt = p.stat().st_mtime
                if mt < cutoff:
                    p.unlink(missing_ok=True)
                else:
                    survivors.append((mt, p))
            except OSError:
                pass
        if len(survivors) > max_files:
            survivors.sort(key=lambda item: item[0], reverse=True)
            for _, p in survivors[max_files:]:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
    except Exception:
        pass
