#!/usr/bin/env python3
"""Leaf runtime paths, atomic private file helpers & file-backed job store (#38, #26).

Zero `import offload`, `import runner`, or `import jobs` — shared cleanly by
`runner.py`, `jobs.py`, `handoff.py`, and `ui.py` without import cycles.

Cross-platform (native Windows + POSIX) via the leaf `platform_io` module:
exclusive locking, atomic replace, PID liveness/identity.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import threading
import time
from typing import Any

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


class JobError(ValueError):
    """Raised for unknown job ids or malformed job state."""


def ensure_private_dir(path: pathlib.Path) -> None:
    """Create ``path`` (parents included); 0o700 mode applied best-effort on POSIX only."""
    platform_io.ensure_private_dir(path)


def atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    """Atomic JSON write via retry-backoff ``platform_io.atomic_replace`` (Windows AV safe)."""
    ensure_private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    platform_io.atomic_replace(tmp, path)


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


def public_view(record: dict[str, Any]) -> dict[str, Any]:
    """Caller-facing view: full record minus the bulky internal request payload."""
    view = {k: v for k, v in record.items() if k != "request"}
    view["job_file"] = str(job_path(record["job_id"]))
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    view["scene"] = (request or {}).get("scene") or view.get("scene") or ""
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
            records.append(public_view(self_heal(rec, path)))
        return records
    path = job_path(job_id)
    return public_view(self_heal(read_job(path), path))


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
    return "\n".join(lines)


def format_result(payload: dict[str, Any]) -> str:
    if not payload.get("ready"):
        return f"[job {payload['job_id']}] still working — poll `offload.py status {payload['job_id']}`"
    res = payload.get("result") or {}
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
