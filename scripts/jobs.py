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
  ``{job_id, status, job_file, pid}`` immediately (<50ms); the worker is
  spawned fully detached via ``platform_io.spawn_detached_worker``
  (``double-fork/setsid`` on POSIX, ``CREATE_NEW_PROCESS_GROUP |
  DETACHED_PROCESS`` on native Windows).
- Terminal classification: worker output containing
  ``[NEEDS_BRAIN_DECISION]`` ends as ``needs_input``.
- ``job_status(...)`` self-heals: a record still marked ``working`` whose
  PID no longer exists is rewritten to ``interrupted`` (partial summary and
  log paths preserved).
- ``cancel_job(...)`` writes a cooperative cancel sentinel
  (``<job_id>.cancel``) watched by the worker, signals ``SIGTERM`` to the
  worker process group on POSIX, waits for the worker to harvest its
  streamed partial output and write ``stopped``, then force-terminates the
  process tree via ``platform_io.terminate_process_tree`` (``taskkill /T /F``
  on Windows, ``SIGKILL`` fallback on POSIX) while still preserving any
  partial summary.
"""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess  # noqa: F401  # patched as jobs.subprocess.Popen in tests
import sys
import threading
import time
import uuid
from typing import Any

import platform_io  # noqa: E402
import job_store  # noqa: E402
# Intentional re-exports consumed by ui.py, offload.py, mcp_server.py, and tests.
from job_store import (  # noqa: E402, F401
    ACTIVE_STATES as ACTIVE_STATES,
    HUMAN_APPROVAL_KINDS as HUMAN_APPROVAL_KINDS,
    INPUT_REQUEST_KINDS as INPUT_REQUEST_KINDS,
    JOB_STATES as JOB_STATES,
    MAX_PARTIAL_CHARS as MAX_PARTIAL_CHARS,
    NEEDS_BRAIN_MARKER as NEEDS_BRAIN_MARKER,
    STARTUP_GRACE_SEC as STARTUP_GRACE_SEC,
    TERMINAL_STATES as TERMINAL_STATES,
    JobError as JobError,
    _atomic_write_json as _atomic_write_json,
    _cancel_flag_path as _cancel_flag_path,
    _ensure_private_dir as _ensure_private_dir,
    _job_lock as _job_lock,
    _job_path as _job_path,
    _now as _now,
    _process_matches_job as _process_matches_job,
    _public_view as _public_view,
    _read_job as _read_job,
    _read_proc_identity as _read_proc_identity,
    _self_heal as _self_heal,
    _update_job as _update_job,
    _validate_job_id as _validate_job_id,
    _within_startup_grace as _within_startup_grace,
    _write_job as _write_job,
    format_result as format_result,
    format_status as format_status,
    job_result as job_result,
    job_status as job_status,
    jobs_dir as jobs_dir,
    pid_alive as pid_alive,
)
from runner import (  # noqa: E402
    OffloadCancelledError,
    OffloadPolicyError,
    parse_pi_ndjson,
    run_offload,
)

# How long cancel waits for the worker to harvest its partial output and
# write the terminal record before the force-terminate fallback.
CANCEL_GRACE_SEC = 8.0
CANCEL_POLL_SEC = 0.05
CANCEL_WATCH_SEC = 0.05
PROGRESS_THROTTLE_SEC = 1.0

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


class _JobCancelled(SystemExit):
    """Raised from the async-signal-safe SIGTERM/SIGINT handler to unwind cleanly.

    Subclasses ``SystemExit`` so ``run_offload``'s cancel-audit/cleanup hook runs
    before ``execute_job`` catches it and writes the locked ``stopped`` record.
    """

    def __init__(self, signum: int) -> None:
        super().__init__(0)
        self.signum = signum


def _live_state_dir() -> pathlib.Path:
    return job_store.STATE_DIR


def _new_job_id() -> str:
    return uuid.uuid4().hex[:12]


# Prints the grandchild pid and exits so the caller can reap this intermediate
# process. Retained for backward compatibility; ``_spawn_worker`` now delegates
# to ``platform_io.spawn_detached_worker`` (which owns both platform launchers).
_DETACH_LAUNCHER = platform_io._POSIX_DETACH_LAUNCHER


def _spawn_worker(job_id: str) -> int:
    """Detach ``offload.py _job-worker`` and return the worker pid.

    Delegates to ``platform_io.spawn_detached_worker`` (POSIX double-fork/
    ``setsid``; Windows ``CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS``). Only
    the short-lived launcher is reaped here, so ``start_job`` stays <50ms and
    a long-lived MCP server keeps no zombies on either platform.
    """
    offload_py = str(pathlib.Path(__file__).resolve().parent / "offload.py")
    worker_argv = [sys.executable, offload_py, "_job-worker", job_id]
    try:
        return platform_io.spawn_detached_worker(
            worker_argv,
            cwd=str(pathlib.Path(__file__).resolve().parent.parent),
            env=os.environ.copy(),
        )
    except RuntimeError as exc:
        raise JobError(str(exc)) from exc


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
    parent_job_id: str | None = None,
    remote_session_id: str | None = None,
    resume_payload: dict[str, Any] | None = None,
    _job_id: str | None = None,
) -> dict[str, Any]:
    """Persist a ``working`` job record and spawn the detached worker.

    Returns ``{job_id, status: "working", job_file, pid}`` without waiting
    for the worker (well under 50ms). Linked-resume kwargs (#213):
    ``parent_job_id``/``remote_session_id`` are stored top-level and
    ``resume_payload`` rides inside ``request`` for the worker.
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

    job_id = _new_job_id() if not _job_id else _validate_job_id(_job_id)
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
        "parent_job_id": parent_job_id,
        "remote_session_id": remote_session_id,
        "resumed_by": None,
        "request": {
            "prompt": prompt,
            "resume_payload": resume_payload,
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
# Linked resume (needs_input checkpoint -> child job), #213
# ---------------------------------------------------------------------------

def resume_job(
    parent_job_id: str,
    *,
    user_input: str | None = None,
    confirmed: bool = False,
    caller: str = "cli",
    is_tty: bool | None = None,
) -> dict[str, Any]:
    """Resume a ``needs_input`` parent job by dispatching a linked child job.

    Consumes the parent's single-use checkpoint token atomically under the
    parent's file lock; a human TTY confirmation gate hard-blocks MCP and
    non-interactive resumes of ``approval``/``auth_login``/``captcha`` kinds.
    Returns the child job's public info dict.
    """
    parent_job_id = job_store.validate_job_id(parent_job_id)
    path = job_store.job_path(parent_job_id)
    with job_store.job_lock(path):
        parent = job_store.read_job(path)
        if parent.get("dismissed_at"):
            raise OffloadPolicyError(
                f"[JOB_DISMISSED] Job {parent_job_id} was dismissed at {parent.get('dismissed_at')} "
                f"({parent.get('dismissed_reason') or 'dismissed by user'})."
            )
        status = parent.get("status")
        if status != "needs_input":
            raise OffloadPolicyError(
                f"[CONFIG_ERROR] Job {parent_job_id} is status={status!r}, not 'needs_input'."
            )
        if parent.get("checkpoint_consumed") or parent.get("resumed_by") or not parent.get("checkpoint_token"):
            raise OffloadPolicyError(
                f"[CHECKPOINT_CONSUMED] Job {parent_job_id} checkpoint has already been consumed "
                f"(resumed_by={parent.get('resumed_by')})."
            )
        input_request = job_store.normalize_input_request(parent.get("input_request"))
        if input_request is None:
            raise OffloadPolicyError("[CONFIG_ERROR] Parent job is missing valid input_request.")
        if job_store.is_input_request_expired(input_request):
            raise OffloadPolicyError(
                f"[SESSION_EXPIRED] Input request for job {parent_job_id} expired at "
                f"{input_request.get('expires_at')}.")
        kind = input_request["kind"]
        if kind in job_store.HUMAN_APPROVAL_KINDS:
            if caller == "ui_away":
                if not confirmed:
                    raise OffloadPolicyError(
                        f"[HUMAN_APPROVAL_REQUIRED] Away Mode resume requires explicit confirmation "
                        f"for job {parent_job_id} (kind={kind!r})."
                    )
            elif caller != "cli":
                raise OffloadPolicyError(
                    f"[HUMAN_APPROVAL_REQUIRED] Job {parent_job_id} requires human TTY confirmation "
                    f"for kind={kind!r}; MCP/programmatic resume is forbidden."
                )
            else:
                if is_tty is not None:
                    tty_ok = bool(is_tty)
                else:
                    tty_ok = bool(getattr(sys.stdin, "isatty", lambda: False)()) and bool(
                        getattr(sys.stdout, "isatty", lambda: False)()
                    )
                if not tty_ok:
                    raise OffloadPolicyError(
                        f"[HUMAN_APPROVAL_REQUIRED] Job {parent_job_id} (kind={kind!r}) must be resumed "
                        "by a human in an interactive TTY."
                    )
                if not confirmed:
                    raise OffloadPolicyError(
                        f"[HUMAN_APPROVAL_REQUIRED] Pass --confirmed to confirm job {parent_job_id} "
                        f"(kind={kind!r})."
                    )
        else:
            if not (user_input or "").strip() and not confirmed:
                raise OffloadPolicyError(
                    f"[CONFIG_ERROR] Clarification resume for job {parent_job_id} requires "
                    "non-empty --input text."
                )
        child_id = _new_job_id()
        orig_token = parent.get("checkpoint_token")
        parent_req = dict(parent.get("request") or {})
        remote_sid = parent.get("remote_session_id")

        parent["checkpoint_consumed"] = True
        parent["checkpoint_token"] = None
        parent["resumed_by"] = child_id
        parent["resumed_at"] = job_store.now_iso()
        job_store.write_job(path, parent)

    prompt = str(parent_req.get("prompt") or "").strip()
    if kind == "clarification":
        note = (user_input or "").strip()
        prompt = f"{prompt}\n\n[RESUME] The user clarified: {note}" if note else f"{prompt}\n\n[RESUME] Confirmed by the user; continue."
    elif caller == "ui_away":
        prompt = f"{prompt}\n\n[RESUME] The user approved continuing this task via authenticated Away Mode."
    else:
        prompt = f"{prompt}\n\n[RESUME] The user approved continuing this task in an interactive TTY."

    try:
        info = start_job(
            prompt,
            scene=str(parent_req.get("scene") or "research"),
            cwd=parent_req.get("cwd"),
            backend=parent_req.get("backend"),
            files=parent_req.get("files"),
            web=bool(parent_req.get("web", False)),
            fff=parent_req.get("fff"),
            allow_read=bool(parent_req.get("allow_read", False)),
            context_files=bool(parent_req.get("context_files", False)),
            session_id=parent_req.get("session_id"),
            model=parent_req.get("model"),
            thinking=parent_req.get("thinking"),
            allow_brain=bool(parent_req.get("allow_brain", False)),
            allow_default_model=bool(parent_req.get("allow_default_model", False)),
            max_chars=parent_req.get("max_chars"),
            timeout=parent_req.get("timeout"),
            force=bool(parent_req.get("force", False)),
            handoff_from=parent_req.get("handoff_from"),
            allow_cross_repo=bool(parent_req.get("allow_cross_repo", False)),
            allow_external=bool(parent_req.get("allow_external", False)),
            worktree=bool(parent_req.get("worktree", False)),
            verify_cmd=parent_req.get("verify_cmd"),
            parent_job_id=parent_job_id,
            remote_session_id=remote_sid,
            resume_payload={
                "parent_job_id": parent_job_id,
                "remote_session_id": remote_sid,
                "checkpoint_token": orig_token,
                "input_request": input_request,
                "user_input": (user_input or "").strip() if kind == "clarification" else "",
                "confirmed": bool(confirmed),
                "caller": caller,
                "kind": kind,
            },
            _job_id=child_id,
        )
    except BaseException:
        # Roll the parent's checkpoint back so the single-use token stays usable.
        try:
            with job_store.job_lock(path):
                cur = job_store.read_job(path)
                if cur.get("resumed_by") == child_id:
                    cur["checkpoint_consumed"] = False
                    cur["checkpoint_token"] = orig_token
                    cur["resumed_by"] = None
                    cur.pop("resumed_at", None)
                    job_store.write_job(path, cur)
        except Exception:
            pass
        raise
    info.setdefault("parent_job_id", parent_job_id)
    info.setdefault("remote_session_id", remote_sid)
    return info


# ---------------------------------------------------------------------------
# Cancel (status / result / self-heal live in leaf `job_store.py`)
# ---------------------------------------------------------------------------

def _signal_group(pgid: int, sig: int, *, pid: int | None = None) -> None:
    """Signal ``pgid`` (the worker session) on POSIX; force-terminate the tree on Windows.

    Never references ``signal.SIGKILL`` or ``os.killpg`` unconditionally, so this
    is safe on native Windows where neither exists.
    """
    if platform_io.is_windows() or not hasattr(os, "killpg"):
        target = pid if isinstance(pid, int) and pid > 0 else pgid
        platform_io.terminate_process_tree(target, pgid=pgid if pgid > 0 else None, grace=1.0)
        return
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


def _write_cancel_flag(job_id: str) -> None:
    """Best-effort cooperative cancel sentinel polled by the detached worker."""
    try:
        flag = job_store.cancel_flag_path(job_id)
        flag.write_text(_now(), encoding="utf-8")
    except OSError:
        pass


def _cleanup_cancel_flag(job_id: str) -> None:
    try:
        job_store.cancel_flag_path(job_id).unlink(missing_ok=True)
    except OSError:
        pass


def _force_terminate(pid: int, pgid: int) -> None:
    """Force-terminate a worker process tree (``taskkill /T /F`` on Windows, ``SIGKILL`` on POSIX)."""
    platform_io.terminate_process_tree(pid, pgid=pgid, grace=1.0, force_only=True)
    kill_deadline = time.monotonic() + 2.0
    while pid_alive(pid) and time.monotonic() < kill_deadline:
        time.sleep(CANCEL_POLL_SEC)


def dismiss_job(
    job_id: str,
    *,
    reason: str = "dismissed by user",
) -> dict[str, Any]:
    """Close an unresumed ``needs_input`` async job cleanly (#302).

    - Rejects active (``starting`` / ``working``) jobs so dismiss never
      accidentally SIGKILLs a live worker (use ``cancel_job`` for running jobs).
    - Idempotent no-op for already-resumed parents (``resumed_by`` /
      ``checkpoint_consumed``) and terminal non-``needs_input`` jobs.
    - Clears ``checkpoint_token``, sets ``dismissed_at`` / ``dismissed_reason`` /
      ``dismissed_from="needs_input"``, and transitions ``status`` to ``stopped``
      without clobbering existing ``result`` output or injecting a false error
      when ``result`` is already present.
    """
    safe_id = job_store.validate_job_id(job_id)
    path = _job_path(safe_id)
    reason_clean = str(reason or "dismissed by user").strip() or "dismissed by user"
    with job_store.job_lock(path):
        record = _read_job(path)
        status = str(record.get("status") or "")
        if status in ACTIVE_STATES:
            raise JobError(f"Job {safe_id} is still active ({status}); cancel it instead of dismissing.")
        is_resumed = bool(record.get("resumed_by")) or bool(record.get("checkpoint_consumed"))
        if status != "needs_input" or is_resumed or record.get("dismissed_at"):
            return _public_view(record)
        now_s = _now()
        record["status"] = "stopped"
        record["dismissed_at"] = now_s
        record["dismissed_reason"] = reason_clean
        record["dismissed_from"] = "needs_input"
        record["checkpoint_token"] = None
        record["finished_at"] = record.get("finished_at") or now_s
        if not record.get("result") and not record.get("error"):
            record["error"] = reason_clean
        job_store.write_job(path, record)
        return _public_view(record)


def dismiss_stale_jobs(
    *,
    stale_sec: float = job_store.NEEDS_INPUT_STALE_SEC,
    now: float | None = None,
) -> dict[str, Any]:
    """Dismiss all unresumed ``needs_input`` jobs older than ``stale_sec``."""
    now_ts = time.time() if now is None else float(now)
    threshold = max(0.0, float(stale_sec))
    dismissed_ids: list[str] = []
    for path in sorted(job_store.jobs_dir().glob("*.json")):
        try:
            rec = _read_job(path)
        except JobError:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        view = job_store.public_view(rec, now=now_ts, file_mtime=mtime)
        if not view.get("is_actionable_needs_input"):
            continue
        age = float(view.get("needs_input_age_sec") or 0.0)
        if age >= threshold:
            try:
                dismiss_job(str(rec.get("job_id") or path.stem), reason="dismissed stale needs_input")
                dismissed_ids.append(str(rec.get("job_id") or path.stem))
            except JobError:
                continue
    return {"ok": True, "dismissed_ids": dismissed_ids, "count": len(dismissed_ids)}


def cancel_job(job_id: str, *, grace_sec: float = CANCEL_GRACE_SEC) -> dict[str, Any]:
    """Stop a running job or close an unresumed ``needs_input`` job, preserving partial output.

    1. If the job is an unresumed ``needs_input`` pause, closes it cleanly via
       ``dismiss_job(..., reason="cancelled by user")`` with zero PID signaling.
    2. Write the cooperative cancel sentinel ``<job_id>.cancel`` (best-effort) so
       a Windows-fallback worker can stop on its own.
    3. On POSIX, send ``SIGTERM`` to the recorded process group (only if the
       worker pid is still alive, so a recycled pid is never signaled) so the
       worker can harvest its streamed partial output and write ``stopped``.
    4. Poll until the record leaves ``working`` or ``grace_sec`` elapses.
    5. On timeout, force-terminate the process tree
       (``platform_io.terminate_process_tree(..., force_only=True)``) and (only if
       the worker died before writing) record ``stopped`` ourselves, keeping
       whatever partial summary and log paths the record already holds.
    """
    path = _job_path(job_id)
    record = _read_job(path)
    if record.get("status") == "needs_input":
        is_resumed = bool(record.get("resumed_by")) or bool(record.get("checkpoint_consumed"))
        if not is_resumed and not record.get("dismissed_at"):
            return dismiss_job(job_id, reason="cancelled by user")
        return _public_view(record)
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
        _write_cancel_flag(job_id)
        if not platform_io.is_windows():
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
            _force_terminate(pid, pgid)
    else:
        _write_cancel_flag(job_id)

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
        record.get("status") == "stopped"
        and (not isinstance(pid, int) or pid <= 0)
        and isinstance(late_pid, int)
        and late_pid > 0
        and _process_matches_job(late_pid, job_id, record)
    ):
        late_pgid = record.get("pgid") if isinstance(record.get("pgid"), int) and record.get("pgid") > 0 else late_pid
        _write_cancel_flag(job_id)
        if not platform_io.is_windows():
            _signal_group(late_pgid, signal.SIGTERM, pid=late_pid)
        late_deadline = time.monotonic() + min(max(0.0, grace_sec), 2.0)
        while pid_alive(late_pid) and time.monotonic() < late_deadline:
            time.sleep(CANCEL_POLL_SEC)
        if _process_matches_job(late_pid, job_id, record):
            _force_terminate(late_pid, late_pgid)
    final_pid = record.get("pid")
    if not (isinstance(final_pid, int) and final_pid > 0 and pid_alive(final_pid)):
        _cleanup_cancel_flag(job_id)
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


def _extract_receipt_block(brain_text: str) -> str:
    """Extract the trailing `⚡ AO:` receipt line (plus optional verbose `↳` line)."""
    lines = (brain_text or "").splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].lstrip().startswith("⚡ AO:"):
            return "\n".join(lines[i:]).strip()
    return ""


def _result_payload(result: Any) -> dict[str, Any]:
    payload = result.to_dict()
    brain_text = result.format_for_brain()
    payload["brain_text"] = brain_text
    receipt = _extract_receipt_block(brain_text)
    if receipt:
        payload["receipt"] = receipt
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
            parsed = parse_pi_ndjson(raw)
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

    Installs async-signal-safe ``SIGTERM``/``SIGINT`` handlers (POSIX only; guards
    ``hasattr(signal, 'SIGTERM')`` for native Windows) that unwind via
    ``_JobCancelled`` so partial output is harvested and written under the job
    lock outside the signal handler. A tiny daemon watcher thread polls the
    cooperative cancel sentinel ``<job_id>.cancel`` and sets ``cancel_event`` so
    the worker can be stopped cross-platform without signals.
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

    # Cooperative, cross-platform cancel: a daemon thread watches the sentinel file.
    cancel_event = threading.Event()
    cancel_flag = job_store.cancel_flag_path(job_id)

    def _watch_cancel_flag() -> None:
        while not cancel_event.is_set():
            try:
                if cancel_flag.exists():
                    cancel_event.set()
                    return
            except OSError:
                pass
            time.sleep(CANCEL_WATCH_SEC)

    watcher = threading.Thread(
        target=_watch_cancel_flag,
        daemon=True,
        name=f"job-cancel-watch-{job_id}",
    )
    watcher.start()

    install_signals = hasattr(signal, "SIGTERM") and hasattr(signal, "SIGINT")
    prev_term = signal.getsignal(signal.SIGTERM) if install_signals else None
    prev_int = signal.getsignal(signal.SIGINT) if install_signals else None
    if install_signals:
        signal.signal(signal.SIGTERM, _handle_cancel_signal)
        signal.signal(signal.SIGINT, _handle_cancel_signal)
    try:
        kwargs = {k: request.get(k) for k in _RUN_KEYS}
        kwargs["on_progress"] = _on_progress
        kwargs["_capture_stream"] = stream_chunks
        kwargs["cancel_event"] = cancel_event
        if record.get("remote_session_id"):
            kwargs["remote_session_id"] = record.get("remote_session_id")
        req_resume = request.get("resume_payload") or record.get("resume_payload")
        if req_resume:
            kwargs["resume_payload"] = req_resume
        try:
            result = run_offload(**kwargs)
        except (_JobCancelled, OffloadCancelledError) as exc:
            text = _harvested_text()
            signum = getattr(exc, "signum", None)
            reason = f"cancelled by user (signal {signum})" if signum is not None else "cancelled by user"

            def _mark_stopped(current: dict[str, Any]) -> None:
                if current.get("status") not in ACTIVE_STATES:
                    return
                current["status"] = "stopped"
                current["finished_at"] = current.get("finished_at") or _now()
                current["error"] = reason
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
        res_input_req = getattr(result, "input_request", None)
        if isinstance(res_input_req, dict) and _classify_status(result) == "needs_input":
            rec = job_store.record_needs_input(
                job_id,
                input_request=res_input_req,
                remote_session_id=getattr(result, "remote_session_id", None),
                checkpoint_token=getattr(result, "checkpoint_token", None),
                partial_text=result.text or None,
                result=payload,
                error=result.error,
            )
            if rec.get("status") == "needs_input":
                try:
                    import away_notify as _away_notify
                    _away_notify.notify_job_event("needs_input", rec)
                except Exception:
                    pass
            return rec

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

        done_rec = _update_job(path, _mark_done)
        done_status = str(done_rec.get("status") or "")
        if done_status in ("completed", "failed", "needs_input"):
            try:
                import away_notify as _away_notify
                _away_notify.notify_job_event(done_status, done_rec)
            except Exception:
                pass
        return done_rec
    finally:
        cancel_event.set()
        try:
            cancel_flag.unlink(missing_ok=True)
        except OSError:
            pass
        if install_signals:
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)
