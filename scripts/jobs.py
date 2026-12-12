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

import contextlib
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import uuid
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows / exotic platforms
    fcntl = None  # type: ignore[assignment]

from offload import (  # noqa: E402
    STATE_DIR,
    OffloadPolicyError,
    _atomic_write_json,
    _ensure_private_dir,
    run_offload,
)

JOB_STATES = ("starting", "working", "needs_input", "completed", "failed", "interrupted", "stopped")
ACTIVE_STATES = ("starting", "working")
TERMINAL_STATES = ("needs_input", "completed", "failed", "interrupted", "stopped")

NEEDS_BRAIN_MARKER = "[NEEDS_BRAIN_DECISION]"

# How long cancel waits for the worker to harvest its partial output and
# write the terminal record before the SIGKILL fallback.
CANCEL_GRACE_SEC = 8.0
CANCEL_POLL_SEC = 0.05
STARTUP_GRACE_SEC = 10.0
PROGRESS_THROTTLE_SEC = 1.0
MAX_PARTIAL_CHARS = 8000

_PI_NDJSON_TYPES = frozenset({
    "session",
    "message_start",
    "message_update",
    "message_end",
    "turn_start",
    "turn_end",
    "tool_execution_start",
    "tool_execution_end",
    "agent_end",
})

# Keys copied verbatim from the caller into the job record so the detached
# worker can reconstruct the exact run_offload(...) call.
_RUN_KEYS = (
    "prompt", "scene", "cwd", "backend", "files", "web", "fff", "allow_read",
    "context_files", "session_id", "model", "thinking", "allow_brain",
    "allow_default_model", "max_chars", "timeout", "force",
    "handoff_from", "allow_cross_repo", "allow_external",
    "worktree", "verify_cmd",
)


class JobError(ValueError):
    """Raised for unknown job ids or malformed job state."""


class _JobCancelled(SystemExit):
    """Raised from the async-signal-safe SIGTERM/SIGINT handler to unwind cleanly.

    Subclasses ``SystemExit`` so ``run_offload``'s cancel-audit/cleanup hook runs
    before ``execute_job`` catches it and writes the locked ``stopped`` record.
    """

    def __init__(self, signum: int) -> None:
        super().__init__(0)
        self.signum = signum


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
        try:
            line = proc.stdout.readline()
            rc = proc.wait(timeout=5)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise JobError("Failed to detach worker: launcher did not exit within 5s") from exc
    finally:
        proc.stdout.close()
    text = line.strip()
    if rc != 0 or not text.isdigit():
        raise JobError(f"Failed to detach worker (rc={rc}, pid_line={line!r})")
    return int(text)


def _new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def _lock_path(path: pathlib.Path) -> pathlib.Path:
    return path.with_suffix(path.suffix + ".lock")


@contextlib.contextmanager
def _job_lock(path: pathlib.Path):
    """Exclusive lock on ``<job>.json.lock``. No-op where ``fcntl`` is absent."""
    if fcntl is None:
        yield
        return
    lock_file = _lock_path(path)
    _ensure_private_dir(lock_file.parent)
    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _write_job(path: pathlib.Path, record: dict[str, Any]) -> None:
    record["updated_at"] = _now()
    _atomic_write_json(path, record)


def _update_job(path: pathlib.Path, mutator) -> dict[str, Any]:
    """Locked read-modify-write. ``mutator`` receives the current record."""
    with _job_lock(path):
        record = _read_job(path)
        mutator(record)
        _write_job(path, record)
        return record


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


def _read_proc_identity(pid: int) -> tuple[str | None, str | None]:
    """Return ``(proc_start, proc_cmdline)`` for a live POSIX pid, or ``(None, None)``."""
    if not isinstance(pid, int) or pid <= 0:
        return None, None
    proc_start: str | None = None
    proc_cmdline: str | None = None

    # Fast path on Linux: read /proc directly without spawning a subprocess.
    proc_dir = pathlib.Path(f"/proc/{pid}")
    if proc_dir.is_dir():
        try:
            raw_cmd = (proc_dir / "cmdline").read_bytes()
            if raw_cmd:
                proc_cmdline = " ".join(
                    part.decode("utf-8", errors="replace") for part in raw_cmd.split(b"\x00") if part
                ).strip() or None
        except OSError:
            pass
        try:
            stat_text = (proc_dir / "stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            if rparen != -1:
                fields = stat_text[rparen + 2 :].split()
                if len(fields) > 19:
                    proc_start = fields[19]  # starttime in clock ticks since boot
        except OSError:
            pass
        return proc_start, proc_cmdline

    # macOS / BSD fallback via a single `ps` invocation (`lstart` is 5 whitespace tokens)
    if os.name == "posix":
        try:
            res = subprocess.run(
                ["ps", "-o", "lstart=,args=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=2,
            )
            out = (res.stdout or "").strip()
            if res.returncode == 0 and out:
                parts = out.split(None, 5)
                if len(parts) >= 5:
                    proc_start = " ".join(parts[:5])
                if len(parts) == 6:
                    proc_cmdline = parts[5].strip() or None
        except Exception:
            pass
    return proc_start, proc_cmdline


def _process_matches_job(pid: int | None, job_id: str, record: dict[str, Any] | None = None) -> bool:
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

    cur_start, cur_cmdline = _read_proc_identity(pid)
    expected_start = rec.get("proc_start")
    expected_cmdline = rec.get("proc_cmdline")

    if expected_start and cur_start and cur_start != expected_start:
        return False
    if job_id and cur_cmdline and job_id in cur_cmdline:
        return True
    if expected_cmdline and cur_cmdline:
        return cur_cmdline == expected_cmdline
    return True


def _public_view(record: dict[str, Any]) -> dict[str, Any]:
    """Caller-facing view: full record minus the bulky internal request payload."""
    view = {k: v for k, v in record.items() if k != "request"}
    view["job_file"] = str(_job_path(record["job_id"]))
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    view["scene"] = (request or {}).get("scene") or view.get("scene") or ""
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
    handoff_from: str | None = None,
    allow_cross_repo: bool = False,
    allow_external: bool = False,
    worktree: bool = False,
    verify_cmd: str | None = None,
) -> dict[str, Any]:
    """Persist a ``working`` job record and spawn the detached worker.

    Returns ``{job_id, status: "working", job_file, pid}`` without waiting
    for the worker (well under 50ms).
    """
    if not prompt or not str(prompt).strip():
        raise OffloadPolicyError("Prompt must be non-empty.")

    normalized_handoff: str | None = None
    if handoff_from and str(handoff_from).strip():
        import handoff as _handoff
        try:
            cap = _handoff.resolve_handoff_capsule(
                str(handoff_from).strip(),
                target_cwd=cwd,
                allow_cross_repo=bool(allow_cross_repo),
            )
            normalized_handoff = cap["job_id"]
        except _handoff.HandoffError as exc:
            raise OffloadPolicyError(f"Invalid handoff_from: {exc}") from exc

    job_id = _new_job_id()
    now_str = _now()
    record: dict[str, Any] = {
        "job_id": job_id,
        "status": "starting",
        "pid": None,
        "pgid": None,
        "proc_start": None,
        "proc_cmdline": None,
        "created_at": now_str,
        "created_epoch": time.time(),
        "updated_at": None,
        "started_at": None,
        "finished_at": None,
        "exit_code": None,
        "error": None,
        "partial": False,
        "result": None,
        "partial_text": None,
        "progress": None,
        "log_path": None,
        "trace_path": None,
        "handoff_from": normalized_handoff,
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
            "handoff_from": normalized_handoff,
            "allow_cross_repo": bool(allow_cross_repo),
            "allow_external": bool(allow_external),
            "worktree": bool(worktree),
            "verify_cmd": verify_cmd,
        },
    }
    path = _job_path(job_id)
    with _job_lock(path):
        _write_job(path, record)

    try:
        worker_pid = _spawn_worker(job_id)
    except JobError as exc:
        def _mark_failed(current: dict[str, Any]) -> None:
            if current.get("status") not in ACTIVE_STATES:
                return
            current["status"] = "failed"
            current["finished_at"] = current.get("finished_at") or _now()
            current["error"] = current.get("error") or str(exc)
        _update_job(path, _mark_failed)
        raise

    proc_start, proc_cmdline = _read_proc_identity(worker_pid) if pid_alive(worker_pid) else (None, None)

    def _fill_pid(current: dict[str, Any]) -> None:
        # Never clobber a terminal record the worker already wrote.
        if current.get("status") not in ACTIVE_STATES:
            return
        current["status"] = "working"
        current["pid"] = worker_pid
        current["pgid"] = worker_pid  # grandchild called setsid(); it leads its own group
        if proc_start and not current.get("proc_start"):
            current["proc_start"] = proc_start
        if proc_cmdline and not current.get("proc_cmdline"):
            current["proc_cmdline"] = proc_cmdline
    _update_job(path, _fill_pid)
    view = _read_job(path)
    return {
        "job_id": job_id,
        "status": view.get("status") or "working",
        "job_file": str(path),
        "pid": view.get("pid") or worker_pid,
    }


# ---------------------------------------------------------------------------
# Status / result (with stale-PID self-heal)
# ---------------------------------------------------------------------------

def _within_startup_grace(record: dict[str, Any]) -> bool:
    if record.get("status") != "starting" or record.get("pid") is not None:
        return False
    created_epoch = record.get("created_epoch")
    if isinstance(created_epoch, (int, float)):
        return (time.time() - float(created_epoch)) < STARTUP_GRACE_SEC
    return False


def _self_heal(record: dict[str, Any], path: pathlib.Path) -> dict[str, Any]:
    """Rewrite active records whose worker PID is gone/reused as ``interrupted`` under lock."""
    status = record.get("status")
    if status not in ACTIVE_STATES:
        return record
    if _within_startup_grace(record):
        return record
    if _process_matches_job(record.get("pid"), str(record.get("job_id") or ""), record):
        return record

    def _heal(current: dict[str, Any]) -> None:
        cur_status = current.get("status")
        if cur_status not in ACTIVE_STATES:
            return
        if _within_startup_grace(current):
            return
        if _process_matches_job(current.get("pid"), str(current.get("job_id") or ""), current):
            return
        current["status"] = "interrupted"
        current["finished_at"] = current.get("finished_at") or _now()
        current["error"] = current.get("error") or "worker process disappeared before writing a terminal state"

    return _update_job(path, _heal)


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
    text = str(res.get("text") or payload.get("error") or "").strip()
    header = f"[job {payload['job_id']}] status={payload['status']}"
    return f"{header}\n{text}" if text else header


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------

def _signal_group(pgid: int, sig: int, *, pid: int | None = None) -> None:
    """Signal ``pgid`` (the worker session). Fall back to ``pid`` only if it is still alive."""
    try:
        os.killpg(pgid, sig)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    if isinstance(pid, int) and pid > 0 and pid_alive(pid):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def cancel_job(job_id: str, *, grace_sec: float = CANCEL_GRACE_SEC) -> dict[str, Any]:
    """Stop a running job, preserving any partial summary already produced.

    1. Send ``SIGTERM`` to the recorded process group (only if the worker pid
       is still alive, so a recycled pid is never signaled) so the worker can
       harvest its streamed partial output and write a ``stopped`` record.
    2. Poll until the record leaves ``working`` or ``grace_sec`` elapses.
    3. On timeout, ``SIGKILL`` the group and (only if the worker died before
       writing) record ``stopped`` ourselves, keeping whatever partial summary
       and log paths the record already holds.
    """
    path = _job_path(job_id)
    record = _read_job(path)
    if record.get("status") not in ACTIVE_STATES:
        return _public_view(record)

    pid = record.get("pid")
    pgid = record.get("pgid") if isinstance(record.get("pgid"), int) and record.get("pgid") > 0 else pid
    if (
        isinstance(pid, int)
        and pid > 0
        and isinstance(pgid, int)
        and pgid > 0
        and _process_matches_job(pid, job_id, record)
    ):
        _signal_group(pgid, signal.SIGTERM, pid=pid)

        deadline = time.monotonic() + max(0.0, grace_sec)
        while time.monotonic() < deadline:
            record = _read_job(path)
            if record.get("status") not in ACTIVE_STATES:
                return _public_view(record)
            if not pid_alive(pid):
                break
            time.sleep(CANCEL_POLL_SEC)

        if _process_matches_job(pid, job_id, record):
            _signal_group(pgid, signal.SIGKILL, pid=pid)
            kill_deadline = time.monotonic() + 2.0
            while pid_alive(pid) and time.monotonic() < kill_deadline:
                time.sleep(CANCEL_POLL_SEC)

    def _mark_stopped(current: dict[str, Any]) -> None:
        if current.get("status") not in ACTIVE_STATES:
            return
        # Worker died, hasn't recorded pid yet, or PID was no longer ours.
        current["status"] = "stopped"
        current["finished_at"] = current.get("finished_at") or _now()
        current["error"] = current.get("error") or "cancelled by user"
        current["partial"] = bool(current.get("partial_text"))

    record = _update_job(path, _mark_stopped)
    # Handle tiny race where worker populated pid while cancel_job saw starting/pid=None
    late_pid = record.get("pid")
    if (
        (not isinstance(pid, int) or pid <= 0)
        and isinstance(late_pid, int)
        and late_pid > 0
        and _process_matches_job(late_pid, job_id, record)
    ):
        late_pgid = record.get("pgid") if isinstance(record.get("pgid"), int) and record.get("pgid") > 0 else late_pid
        _signal_group(late_pgid, signal.SIGTERM, pid=late_pid)
        late_deadline = time.monotonic() + min(max(0.0, grace_sec), 2.0)
        while pid_alive(late_pid) and time.monotonic() < late_deadline:
            time.sleep(CANCEL_POLL_SEC)
        if _process_matches_job(late_pid, job_id, record):
            _signal_group(late_pgid, signal.SIGKILL, pid=late_pid)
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


def _looks_like_pi_ndjson(raw: str) -> bool:
    checked = 0
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        checked += 1
        if s.startswith("{"):
            try:
                obj = json.loads(s)
            except ValueError:
                pass
            else:
                if isinstance(obj, dict) and (
                    obj.get("type") in _PI_NDJSON_TYPES or "assistantMessageEvent" in obj
                ):
                    return True
        if checked >= 20:
            break
    return False


def _looks_like_json_lines(raw: str) -> bool:
    non_empty = [ln.strip() for ln in raw.splitlines() if ln.strip()][:20]
    if not non_empty:
        return False
    json_objs = 0
    for s in non_empty:
        if not s.startswith("{"):
            continue
        try:
            if isinstance(json.loads(s), dict):
                json_objs += 1
        except ValueError:
            pass
    return json_objs >= max(1, (len(non_empty) + 1) // 2)


def _cap_partial_text(text: str, max_chars: int = MAX_PARTIAL_CHARS) -> str:
    clean = (text or "").strip()
    if len(clean) <= max_chars:
        return clean
    return clean[:max_chars].rstrip() + "\n...[partial truncated]"


def _extract_json_lines_text(raw: str) -> str:
    """Fallback prose extractor for simple JSONL event streams (e.g. `{type:'text', text:...}`)."""
    parts: list[str] = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        ev_type = str(obj.get("type") or "").lower()
        if ev_type in ("text", "message", "assistant", "result"):
            val = obj.get("text") or obj.get("result")
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
                continue
            part = obj.get("part")
            if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip():
                parts.append(part["text"].strip())
    return "\n".join(parts).strip()


def harvest_stream_text(raw: str, *, backend: str | None = None, max_chars: int = MAX_PARTIAL_CHARS) -> str:
    """Extract clean assistant prose from raw worker stream output (never raw NDJSON)."""
    if not raw or not raw.strip():
        return ""
    backend_name = (backend or "").strip().lower()
    if backend_name == "pi" or _looks_like_pi_ndjson(raw):
        try:
            import offload

            parsed = offload.parse_pi_ndjson(raw)
            text = (parsed.get("text") or "").strip()
            return _cap_partial_text(text, max_chars=max_chars) if text else ""
        except Exception:
            return ""
    try:
        from backends import parse_generic_output

        parsed = parse_generic_output(backend_name or "custom", raw)
        text = (parsed.get("text") or "").strip()
        if text:
            if _looks_like_json_lines(raw) and text == raw.strip():
                extracted = _extract_json_lines_text(raw)
                return _cap_partial_text(extracted, max_chars=max_chars) if extracted else ""
            return _cap_partial_text(text, max_chars=max_chars)
    except Exception:
        pass
    if _looks_like_json_lines(raw):
        extracted = _extract_json_lines_text(raw)
        return _cap_partial_text(extracted, max_chars=max_chars) if extracted else ""
    return _cap_partial_text(raw, max_chars=max_chars)


def execute_job(job_id: str) -> dict[str, Any]:
    """Worker entrypoint: run the stored request and write the terminal state.

    Installs async-signal-safe ``SIGTERM``/``SIGINT`` handlers that unwind via
    ``_JobCancelled`` so partial output is harvested and written under the job
    lock outside the signal handler.
    """
    path = _job_path(job_id)
    my_pid = os.getpid()
    my_start, my_cmdline = _read_proc_identity(my_pid)

    def _mark_started(current: dict[str, Any]) -> None:
        # Locked read-modify-write: `start_job` may already have filled pid/pgid.
        if current.get("status") not in ACTIVE_STATES:
            return
        current["status"] = "working"
        current["pid"] = my_pid
        if my_start:
            current["proc_start"] = my_start
        if my_cmdline:
            current["proc_cmdline"] = my_cmdline
        current["started_at"] = current.get("started_at") or _now()

    record = _update_job(path, _mark_started)
    # If cancelled/terminal before worker started (e.g. cancelled during `starting`), exit without running!
    if record.get("status") not in ACTIVE_STATES:
        return record
    request = record.get("request") or {}
    req_backend = str(request.get("backend") or "").strip().lower() or None

    stream_chunks: list[str] = []
    last_progress_ts = [0.0]

    def _on_progress(progress: dict[str, Any]) -> None:
        if not isinstance(progress, dict):
            return
        now_m = time.monotonic()
        if last_progress_ts[0] > 0.0 and (now_m - last_progress_ts[0]) < PROGRESS_THROTTLE_SEC:
            return
        last_progress_ts[0] = now_m
        snapshot = {
            "turns": int(progress.get("turns") or 0),
            "tools": int(progress.get("tools") if progress.get("tools") is not None else (progress.get("tool_calls") or 0)),
            "last_tool": str(progress.get("last_tool") or "")[:120],
            "updated_at": _now(),
        }

        def _write_prog(current: dict[str, Any]) -> None:
            if current.get("status") not in ACTIVE_STATES:
                return
            current["progress"] = snapshot

        try:
            _update_job(path, _write_prog)
        except Exception:
            pass

    def _harvested_text() -> str:
        return harvest_stream_text("".join(stream_chunks), backend=req_backend)

    def _handle_cancel_signal(signum: int, _frame: Any) -> None:
        # Strictly async-signal-safe: no file I/O, JSON, or flock here.
        raise _JobCancelled(signum)

    prev_term = signal.getsignal(signal.SIGTERM)
    prev_int = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGTERM, _handle_cancel_signal)
    signal.signal(signal.SIGINT, _handle_cancel_signal)
    try:
        kwargs = {k: request.get(k) for k in _RUN_KEYS}
        kwargs["on_progress"] = _on_progress
        kwargs["_capture_stream"] = stream_chunks
        try:
            result = run_offload(**kwargs)
        except _JobCancelled as exc:
            text = _harvested_text()

            def _mark_stopped(current: dict[str, Any]) -> None:
                if current.get("status") not in ACTIVE_STATES:
                    return
                current["status"] = "stopped"
                current["finished_at"] = current.get("finished_at") or _now()
                current["error"] = f"cancelled by user (signal {exc.signum})"
                current["partial"] = bool(text)
                if text:
                    current["partial_text"] = text

            _update_job(path, _mark_stopped)
            raise SystemExit(0)
        except OffloadPolicyError as exc:
            text = _harvested_text() or None

            def _mark_policy_err(current: dict[str, Any]) -> None:
                if current.get("status") == "stopped":
                    return
                current["status"] = "failed"
                current["finished_at"] = _now()
                current["error"] = f"[POLICY_ERROR] {exc}"
                current["partial_text"] = text
                current["partial"] = bool(text)

            return _update_job(path, _mark_policy_err)
        except SystemExit:
            raise
        except Exception as exc:  # worker must always leave a terminal record
            text = _harvested_text() or None

            def _mark_exc(current: dict[str, Any]) -> None:
                if current.get("status") == "stopped":
                    return
                current["status"] = "failed"
                current["finished_at"] = _now()
                current["error"] = f"{type(exc).__name__}: {exc}"
                current["partial_text"] = text
                current["partial"] = bool(text)

            return _update_job(path, _mark_exc)

        payload = _result_payload(result)

        def _mark_done(current: dict[str, Any]) -> None:
            if current.get("status") == "stopped":
                # Cancelled while finishing: keep the stop but attach what we produced.
                if result.text and not current.get("partial_text"):
                    current["partial_text"] = _cap_partial_text(result.text)
                    current["partial"] = True
                current["log_path"] = current.get("log_path") or result.log_path
                current["trace_path"] = current.get("trace_path") or result.trace_path
                return
            current["status"] = _classify_status(result)
            current["finished_at"] = _now()
            current["exit_code"] = 0 if result.ok else 1
            current["partial"] = bool(result.partial)
            current["error"] = result.error
            current["result"] = payload
            current["log_path"] = result.log_path
            current["trace_path"] = result.trace_path
            current["partial_text"] = result.text if result.partial else None

        return _update_job(path, _mark_done)
    finally:
        signal.signal(signal.SIGTERM, prev_term)
        signal.signal(signal.SIGINT, prev_int)
