#!/usr/bin/env python3
"""Non-blocking async job dispatch for agent-offload (v1.3, stdlib only).

Detached worker processes + a single-writer file state machine under
``STATE_DIR / "jobs" / "<job_id>.json"`` (atomic ``tmp + os.replace``,
directory mode ``0o700``, file mode ``0o600``). No resident daemon: the
worker is a detached ``offload.py _job-worker <job_id>`` process that
reuses ``run_offload(...)`` and writes its own terminal state.

6-state machine: ``working`` / ``needs_input`` / ``completed`` / ``failed``
/ ``interrupted`` / ``stopped``.

- ``start_job(...)`` writes the initial ``working`` record and returns
  ``{job_id, status, job_file, pid}`` immediately (<50ms); the worker
  process group is detached (``start_new_session=True``).
- Terminal classification: worker output containing
  ``[NEEDS_BRAIN_DECISION]`` ends as ``needs_input``.
- ``job_status(...)`` self-heals: a record still marked ``working`` whose
  PID no longer exists is rewritten to ``interrupted`` (partial summary and
  log paths preserved).
- ``cancel_job(...)`` signals ``SIGTERM`` to the worker process group, waits
  for the worker to harvest its streamed partial output and write
  ``stopped``, then falls back to ``SIGKILL`` while still preserving any
  partial summary.
"""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import uuid
from typing import Any

from offload import (  # noqa: E402
    STATE_DIR,
    OffloadPolicyError,
    _atomic_write_json,
    _ensure_private_dir,
    run_offload,
)

JOB_STATES = ("working", "needs_input", "completed", "failed", "interrupted", "stopped")
TERMINAL_STATES = ("needs_input", "completed", "failed", "interrupted", "stopped")

NEEDS_BRAIN_MARKER = "[NEEDS_BRAIN_DECISION]"
STOP_REQUEST_MARKER = "stop.requested"

# How long cancel waits for the worker to harvest its partial output and
# write the terminal record before the SIGKILL fallback.
CANCEL_GRACE_SEC = 8.0
CANCEL_POLL_SEC = 0.05

# Keys copied verbatim from the caller into the job record so the detached
# worker can reconstruct the exact run_offload(...) call.
_RUN_KEYS = (
    "prompt", "scene", "cwd", "backend", "files", "web", "fff", "allow_read",
    "context_files", "session_id", "model", "thinking", "allow_brain",
    "allow_default_model", "max_chars", "timeout", "force",
)


class JobError(ValueError):
    """Raised for unknown job ids or malformed job state."""


def jobs_dir() -> pathlib.Path:
    """Private jobs directory, honoring the live ``offload.STATE_DIR`` (test-overridable)."""
    d = _live_state_dir() / "jobs"
    _ensure_private_dir(d)
    return d


def _live_state_dir() -> pathlib.Path:
    import offload
    return offload.STATE_DIR


def _job_path(job_id: str) -> pathlib.Path:
    safe = _validate_job_id(job_id)
    return jobs_dir() / f"{safe}.json"


def _stop_marker_path(job_id: str) -> pathlib.Path:
    return jobs_dir() / f"{_validate_job_id(job_id)}.{STOP_REQUEST_MARKER}"


def _validate_job_id(job_id: str) -> str:
    if not isinstance(job_id, str) or not job_id or not all(c in "0123456789abcdef" for c in job_id):
        raise JobError(f"Invalid job id: {job_id!r}")
    return job_id


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# Prints the grandchild pid and exits so the caller can reap this intermediate
# process. The grandchild setsid()s and execs the worker, so a long-lived MCP
# server does not keep zombies and a dead worker fails os.kill(pid, 0).
_DETACH_LAUNCHER = """\
import os, sys
cmd = sys.argv[1:]
pid = os.fork()
if pid > 0:
    os.write(1, b"%d\\n" % pid)
    os._exit(0)
try:
    os.setsid()
except OSError:
    pass
dn = os.open(os.devnull, os.O_RDWR)
for fd in (0, 1, 2):
    try:
        os.dup2(dn, fd)
    except OSError:
        pass
os.execv(cmd[0], cmd)
"""


def _spawn_worker(job_id: str) -> int:
    """Detach ``offload.py _job-worker`` and return the worker pid.

    ``Popen(..., start_new_session=True)`` only covers the short-lived
    launcher. That launcher forks the real worker and exits so ``wait()``
    reaps it inside ``start_job`` (<50ms, no resident daemon).
    """
    offload_py = str(pathlib.Path(__file__).resolve().parent / "offload.py")
    worker_argv = [sys.executable, offload_py, "_job-worker", job_id]
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", _DETACH_LAUNCHER, *worker_argv],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        cwd=str(pathlib.Path(__file__).resolve().parent.parent),
        env=os.environ.copy(),
    )
    assert proc.stdout is not None
    try:
        line = proc.stdout.readline()
        rc = proc.wait(timeout=5)
    finally:
        proc.stdout.close()
    text = line.strip()
    if rc != 0 or not text.isdigit():
        raise JobError(f"Failed to detach worker (rc={rc}, pid_line={line!r})")
    return int(text)


def _new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def _write_job(path: pathlib.Path, record: dict[str, Any]) -> None:
    record["updated_at"] = _now()
    _atomic_write_json(path, record)


def _read_job(path: pathlib.Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise JobError(f"Unknown job: {path.stem}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise JobError(f"Unreadable job state {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise JobError(f"Malformed job state: {path.name}")
    return data


def pid_alive(pid: int | None) -> bool:
    """True when ``pid`` refers to a live process (never signals it)."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, but owned by another user
    except OSError:
        return False
    return True


def _public_view(record: dict[str, Any]) -> dict[str, Any]:
    """Caller-facing view: full record minus the bulky internal request payload."""
    view = {k: v for k, v in record.items() if k != "request"}
    view["job_file"] = str(_job_path(record["job_id"]))
    return view


# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------

def start_job(
    prompt: str,
    *,
    scene: str = "research",
    cwd: str | None = None,
    backend: str | None = None,
    files: list[str] | None = None,
    web: bool = False,
    fff: bool | None = None,
    allow_read: bool = False,
    context_files: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
    max_chars: int | None = None,
    timeout: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Persist a ``working`` job record and spawn the detached worker.

    Returns ``{job_id, status: "working", job_file, pid}`` without waiting
    for the worker (well under 50ms).
    """
    if not prompt or not str(prompt).strip():
        raise OffloadPolicyError("Prompt must be non-empty.")

    job_id = _new_job_id()
    record: dict[str, Any] = {
        "job_id": job_id,
        "status": "working",
        "pid": None,
        "pgid": None,
        "created_at": _now(),
        "updated_at": None,
        "started_at": None,
        "finished_at": None,
        "exit_code": None,
        "error": None,
        "partial": False,
        "result": None,
        "partial_text": None,
        "log_path": None,
        "trace_path": None,
        "request": {
            "prompt": prompt,
            "scene": scene,
            "cwd": cwd,
            "backend": backend,
            "files": files,
            "web": bool(web),
            "fff": fff,
            "allow_read": bool(allow_read),
            "context_files": bool(context_files),
            "session_id": session_id,
            "model": model,
            "thinking": thinking,
            "allow_brain": bool(allow_brain),
            "allow_default_model": bool(allow_default_model),
            "max_chars": max_chars,
            "timeout": timeout,
            "force": bool(force),
        },
    }
    path = _job_path(job_id)
    _write_job(path, record)

    try:
        worker_pid = _spawn_worker(job_id)
    except JobError as exc:
        record["status"] = "failed"
        record["finished_at"] = _now()
        record["error"] = str(exc)
        _write_job(path, record)
        raise
    record["pid"] = worker_pid
    record["pgid"] = worker_pid  # grandchild called setsid(); it leads its own group
    _write_job(path, record)
    return {"job_id": job_id, "status": "working", "job_file": str(path), "pid": worker_pid}


# ---------------------------------------------------------------------------
# Status / result (with stale-PID self-heal)
# ---------------------------------------------------------------------------

def _self_heal(record: dict[str, Any], path: pathlib.Path) -> dict[str, Any]:
    """Rewrite ``working`` records whose worker PID is gone as ``interrupted``."""
    if record.get("status") != "working":
        return record
    if pid_alive(record.get("pid")):
        return record
    record["status"] = "interrupted"
    record["finished_at"] = record.get("finished_at") or _now()
    record["error"] = record.get("error") or "worker process disappeared before writing a terminal state"
    _write_job(path, record)
    return record


def job_status(job_id: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
    """One job (self-healed) or a board of every job when ``job_id`` is omitted."""
    if job_id is None:
        records = []
        for path in sorted(jobs_dir().glob("*.json")):
            try:
                rec = _read_job(path)
            except JobError:
                continue
            records.append(_public_view(_self_heal(rec, path)))
        return records
    path = _job_path(job_id)
    return _public_view(_self_heal(_read_job(path), path))


def job_result(job_id: str) -> dict[str, Any]:
    """Terminal payload for a job.

    ``ready`` is False while the job is still ``working`` (returns the live
    status instead of blocking). For finished jobs returns the stored
    ``OffloadResult`` dict, falling back to the preserved partial summary for
    ``stopped`` / ``interrupted`` jobs that never reached a normal result.
    """
    view = job_status(job_id)
    assert isinstance(view, dict)
    if view["status"] == "working":
        return {"ready": False, "job_id": job_id, "status": "working", "job_file": view["job_file"]}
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
    return {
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


def format_status(view: dict[str, Any] | list[dict[str, Any]]) -> str:
    rows = view if isinstance(view, list) else [view]
    if not rows:
        return "(no jobs)"
    lines = []
    for r in rows:
        bits = [f"{r['job_id']}", f"status={r['status']}"]
        if r.get("pid"):
            bits.append(f"pid={r['pid']}")
        req_scene = ""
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
    text = str(res.get("text") or payload.get("error") or "").strip()
    header = f"[job {payload['job_id']}] status={payload['status']}"
    return f"{header}\n{text}" if text else header


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------

def _signal_group(pid: int, sig: int) -> None:
    """Signal the worker's process group; fall back to the pid alone."""
    try:
        os.killpg(pid, sig)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def cancel_job(job_id: str, *, grace_sec: float = CANCEL_GRACE_SEC) -> dict[str, Any]:
    """Stop a running job, preserving any partial summary already produced.

    1. Drop a stop marker and send ``SIGTERM`` to the worker process group so
       the worker can harvest its streamed partial output and write a
       ``stopped`` record itself.
    2. Poll until the record leaves ``working`` or ``grace_sec`` elapses.
    3. On timeout, ``SIGKILL`` the group and (only if the worker died before
       writing) record ``stopped`` ourselves, keeping whatever partial summary
       and log paths the record already holds.
    """
    path = _job_path(job_id)
    record = _read_job(path)
    if record.get("status") != "working":
        return _public_view(record)

    try:
        _stop_marker_path(job_id).write_text(_now(), encoding="utf-8")
    except OSError:
        pass

    pid = record.get("pid")
    if isinstance(pid, int) and pid > 0:
        _signal_group(pid, signal.SIGTERM)

    deadline = time.monotonic() + max(0.0, grace_sec)
    while time.monotonic() < deadline:
        record = _read_job(path)
        if record.get("status") != "working":
            return _public_view(record)
        if isinstance(pid, int) and pid > 0 and not pid_alive(pid):
            break
        time.sleep(CANCEL_POLL_SEC)

    if isinstance(pid, int) and pid > 0 and pid_alive(pid):
        _signal_group(pid, signal.SIGKILL)
        kill_deadline = time.monotonic() + 2.0
        while pid_alive(pid) and time.monotonic() < kill_deadline:
            time.sleep(CANCEL_POLL_SEC)

    record = _read_job(path)
    if record.get("status") == "working":
        # Worker died before it could write; preserve everything it streamed.
        record["status"] = "stopped"
        record["finished_at"] = record.get("finished_at") or _now()
        record["error"] = record.get("error") or "cancelled by user"
        record["partial"] = bool(record.get("partial_text"))
        _write_job(path, record)
    return _public_view(record)


# ---------------------------------------------------------------------------
# Worker side (runs inside the detached `_job-worker` process)
# ---------------------------------------------------------------------------

def _classify_status(result: Any) -> str:
    """Map an OffloadResult onto the job state machine."""
    if getattr(result, "needs_brain_decision", False) or NEEDS_BRAIN_MARKER in (result.text or ""):
        return "needs_input"
    if result.ok:
        return "completed"
    return "failed"


def _result_payload(result: Any) -> dict[str, Any]:
    payload = result.to_dict()
    payload["brain_text"] = result.format_for_brain()
    return payload


def execute_job(job_id: str) -> dict[str, Any]:
    """Worker entrypoint: run the stored request and write the terminal state.

    Installs ``SIGTERM``/``SIGINT`` handlers that convert the in-flight
    streamed output into a ``stopped`` record carrying the partial summary, so
    ``cancel_job`` preserves work instead of discarding it.
    """
    path = _job_path(job_id)
    record = _read_job(path)
    record["pid"] = os.getpid()
    record["started_at"] = _now()
    _write_job(path, record)

    stream_chunks: list[str] = []

    def _on_progress(progress: dict[str, Any]) -> None:
        # Turn/tool heartbeats stay available for future live-tail UX; the
        # cancel harvest reads the raw stream buffer below.
        del progress

    def _harvested_text() -> str:
        raw = "".join(stream_chunks)
        if not raw.strip():
            return ""
        try:
            from backends import parse_generic_output
            parsed = parse_generic_output("custom", raw)
            text = (parsed.get("text") or "").strip()
            if text:
                return text
        except Exception:
            pass
        return raw.strip()

    def _write_stopped(signum: int, _frame: Any) -> None:
        try:
            current = _read_job(path)
        except JobError:
            current = record
        text = _harvested_text()
        current["status"] = "stopped"
        current["finished_at"] = _now()
        current["error"] = f"cancelled by user (signal {signum})"
        current["partial"] = bool(text)
        if text:
            current["partial_text"] = text
        _write_job(path, current)
        raise SystemExit(0)

    prev_term = signal.getsignal(signal.SIGTERM)
    prev_int = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGTERM, _write_stopped)
    signal.signal(signal.SIGINT, _write_stopped)
    try:
        request = record.get("request") or {}
        kwargs = {k: request.get(k) for k in _RUN_KEYS}
        kwargs["on_progress"] = _on_progress
        kwargs["_capture_stream"] = stream_chunks
        try:
            result = run_offload(**kwargs)
        except OffloadPolicyError as exc:
            rec = _read_job(path)
            if rec.get("status") == "stopped":
                return rec
            rec["status"] = "failed"
            rec["finished_at"] = _now()
            rec["error"] = f"[POLICY_ERROR] {exc}"
            rec["partial_text"] = _harvested_text() or None
            rec["partial"] = bool(rec["partial_text"])
            _write_job(path, rec)
            return rec
        except SystemExit:
            raise
        except Exception as exc:  # worker must always leave a terminal record
            rec = _read_job(path)
            if rec.get("status") == "stopped":
                return rec
            rec["status"] = "failed"
            rec["finished_at"] = _now()
            rec["error"] = f"{type(exc).__name__}: {exc}"
            rec["partial_text"] = _harvested_text() or None
            rec["partial"] = bool(rec["partial_text"])
            _write_job(path, rec)
            return rec

        rec = _read_job(path)
        if rec.get("status") == "stopped":
            # Cancelled while finishing: keep the stop but attach what we produced.
            if result.text and not rec.get("partial_text"):
                rec["partial_text"] = result.text
                rec["partial"] = True
            rec["log_path"] = rec.get("log_path") or result.log_path
            rec["trace_path"] = rec.get("trace_path") or result.trace_path
            _write_job(path, rec)
            return rec

        rec["status"] = _classify_status(result)
        rec["finished_at"] = _now()
        rec["exit_code"] = 0 if result.ok else 1
        rec["partial"] = bool(result.partial)
        rec["error"] = result.error
        rec["result"] = _result_payload(result)
        rec["log_path"] = result.log_path
        rec["trace_path"] = result.trace_path
        rec["partial_text"] = result.text if result.partial else None
        _write_job(path, rec)
        return rec
    finally:
        signal.signal(signal.SIGTERM, prev_term)
        signal.signal(signal.SIGINT, prev_int)
