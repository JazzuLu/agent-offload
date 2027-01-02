#!/usr/bin/env python3
"""Zero-dependency concurrent stdio MCP server for agent-offload (3-tool v1.6 slimdown, #27).

Breaking (MCP only; CLI unchanged):
- Exposes 3 compact tools (`offload`, `offload_batch`, `offload_job`) keeping `tools/list` < 3,600 chars.
- Concurrent `ThreadPoolExecutor` dispatcher + single `_STDOUT_LOCK` so `ping`, `tools/list`,
  and `offload_job` respond in <100ms while slow `offload` / `offload_batch` workers run.
- Supports `notifications/cancelled` to terminate in-flight POSIX worker process groups cleanly.
"""

from __future__ import annotations

import concurrent.futures
import json
import math
import os
import pathlib
import sys
import threading
import time
import traceback
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jobs  # noqa: E402
import platform_io  # noqa: E402
import update_check  # noqa: E402
import backends  # noqa: E402
import plugin_registry  # noqa: E402
from runner import (  # noqa: E402
    OffloadCancelledError,
    OffloadPolicyError,
    format_batch_for_brain,
    run_batch,
    run_offload,
)

SERVER_INFO = {"name": "agent-offload", "version": "3.3.0"}
# Capture UNRESOLVED launch root so plugin symlink flips trigger restart detection.
LAUNCH_ROOT = pathlib.Path(__file__).parent.parent
SUPPORTED_PROTOCOL_VERSION = "2025-03-26"
MCP_MAX_TIMEOUT_SEC = 165
MCP_BATCH_BUDGET_SEC = 160
MCP_MAX_WORKERS = 8

_BACKENDS = ["auto", *backends.KNOWN_BACKENDS]
_THINKING = ["low", "medium", "high"]


def _validate_backend_arg(raw: Any) -> None:
    """Validate a task/offload backend argument: 'auto', a known backend, or 'plugin:<id>'."""
    if raw is None or raw == "":
        return
    if not isinstance(raw, str):
        raise ValueError(f"[CONFIG_ERROR] backend must be a string, got {type(raw).__name__}")
    s = raw.strip().lower()
    if s in _BACKENDS or s == "remote":
        return
    if s.startswith("peer:"):
        import peer_offload as _po

        try:
            _po.validate_peer_id(s[5:])
        except ValueError as exc:
            raise ValueError(f"[CONFIG_ERROR] {exc}") from exc
        return
    if s.startswith("plugin:"):
        if not plugin_registry.validate_plugin_id(s[7:]):
            raise ValueError(f"[CONFIG_ERROR] Invalid plugin backend id: {raw!r}")
        return
    if s.startswith("builtin/"):
        if not plugin_registry.validate_plugin_id(s):
            raise ValueError(f"[CONFIG_ERROR] Invalid plugin backend id: {raw!r}")
        return
    raise ValueError(
        f"[CONFIG_ERROR] Unknown backend {raw!r}; expected one of {_BACKENDS} or plugin:<id>"
    )

TOOLS: list[dict[str, Any]] = [
    {
        "name": "offload",
        "description": (
            "Offload one scoped task to a cheap isolated worker (scenes: research, exec, fast, "
            "independent-plan, check-plan, review-diff, fact-check). Set async=true to dispatch "
            "a detached background job (<50ms) polled via offload_job. Use CLI `offload.py show|setup` for onboarding."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Self-contained brief and deliverables."},
                "cwd": {"type": "string", "description": "Working directory (optional for scene='fast')."},
                "scene": {"type": "string", "description": "Scene name (default 'research')."},
                "backend": {"type": "string", "description": "auto, backend, or plugin:<id>"},
                "files": {"type": "array", "items": {"type": "string"}},
                "model": {"type": "string"},
                "thinking": {"type": "string", "enum": _THINKING},
                "async": {"type": "boolean", "description": "Non-blocking detached job returning {job_id}."},
                "worktree": {"type": "boolean", "description": "Isolated git worktree (write scenes only)."},
                "verify_cmd": {"type": "string", "description": "Post-exec independent verification command."},
                "council": {"type": "boolean", "description": "2-family parallel review (review-diff only)."},
                "council_models": {"type": "array", "items": {"type": "string"}},
                "web": {"type": "boolean"},
                "fff": {"type": "boolean"},
                "allow_read": {"type": "boolean"},
                "context_files": {"type": "boolean"},
                "session_id": {"type": "string"},
                "max_chars": {"type": "integer"},
                "timeout": {"type": "integer"},
                "allow_brain": {"type": "boolean"},
                "allow_default_model": {"type": "boolean"},
                "allow_external": {"type": "boolean"},
                "handoff_from": {"type": "string"},
                "resume_from_job": {"type": "string"},
                "allow_cross_repo": {"type": "boolean"},
                "force": {"type": "boolean"},
            },
            "required": ["prompt"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "offload_batch",
        "description": (
            "Run 1-6 independent tasks concurrently across scenes/backends. "
            "Hard-blocks overlapping write paths; clamps multi-wave timeouts under 165s; batch budget 160s."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 6,
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string"},
                            "scene": {"type": "string"},
                            "backend": {"type": "string", "description": "auto, backend, or plugin:<id>"},
                "prompt": {"type": "string"},
                            "cwd": {"type": "string"},
                            "files": {"type": "array", "items": {"type": "string"}},
                            "model": {"type": "string"},
                            "thinking": {"type": "string", "enum": _THINKING},
                            "worktree": {"type": "boolean"},
                            "verify_cmd": {"type": "string"},
                            "web": {"type": "boolean"},
                            "fff": {"type": "boolean"},
                            "allow_read": {"type": "boolean"},
                            "allow_brain": {"type": "boolean"},
                            "allow_default_model": {"type": "boolean"},
                            "allow_external": {"type": "boolean"},
                            "session_id": {"type": "string"},
                            "timeout": {"type": "integer"},
                            "force": {"type": "boolean"},
                        },
                        "required": ["prompt"],
                    },
                },
                "cwd": {"type": "string"},
                "max_concurrency": {"type": "integer"},
            },
            "required": ["tasks"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "offload_job",
        "description": "Manage async jobs started with offload(async=true): status (omit job_id for board), result, or cancel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "result", "cancel"]},
                "job_id": {"type": "string", "description": "Job id (required for result/cancel; optional for status)."},
            },
            "required": ["action"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
]


_STDOUT_LOCK = threading.Lock()
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_REQUESTS: dict[Any, threading.Event] = {}


def _write_message(msg: dict[str, Any]) -> None:
    with _STDOUT_LOCK:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()


class ProgressEmitter:
    def __init__(
        self,
        token: str | int | None,
        total_sec: int,
        label: str,
        interval_sec: float = 10.0,
        writer: Callable[[dict[str, Any]], None] = _write_message,
    ) -> None:
        self._token = token
        self._total = max(1, int(total_sec))
        self._label = label
        self._interval_sec = interval_sec
        self._writer = writer
        self._state_lock = threading.Lock()
        self._turns = 0
        self._tool_calls = 0
        self._done = 0
        self._total_tasks: int | None = None
        self._last_label: str | None = None
        self._last_progress = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = 0.0

    def update(self, info: dict[str, Any]) -> None:
        with self._state_lock:
            if "turns" in info:
                self._turns = info["turns"]
            if "tool_calls" in info:
                self._tool_calls = info["tool_calls"]
            if "done" in info:
                self._done = info["done"]
            if "total_tasks" in info:
                self._total_tasks = info["total_tasks"]
            if "last_label" in info:
                self._last_label = info["last_label"]

    def _format_message(self, elapsed: float) -> str:
        prefix = "⚡ [agent-offload] "
        with self._state_lock:
            if self._total_tasks is not None:
                msg = f"{self._label} {int(elapsed)}s/{self._total}s · {self._done}/{self._total_tasks} tasks"
                if self._last_label:
                    msg += f" (last: {self._last_label})"
            elif self._turns or self._tool_calls:
                msg = f"{self._label} {int(elapsed)}s/{self._total}s · {self._turns} turns · {self._tool_calls} tools"
            else:
                msg = f"{self._label} {int(elapsed)}s/{self._total}s"
        return msg if msg.startswith(prefix) else f"{prefix}{msg}"

    def _emit_tick(self) -> None:
        elapsed = max(0.01, time.monotonic() - self._t0)
        cap = max(0.01, float(self._total) - 0.01)
        with self._state_lock:
            next_prog = round(min(cap, max(self._last_progress + 0.01, elapsed)), 2)
            if next_prog <= self._last_progress:
                return
            self._last_progress = next_prog
        msg = self._format_message(elapsed)
        try:
            self._writer({
                "jsonrpc": "2.0",
                "method": "notifications/progress",
                "params": {
                    "progressToken": self._token,
                    "progress": next_prog,
                    "total": self._total,
                    "message": msg,
                },
            })
        except OSError:
            self._stop.set()

    def start(self) -> None:
        if self._token is None:
            return
        self._t0 = time.monotonic()

        def _loop() -> None:
            while not self._stop.wait(self._interval_sec):
                self._emit_tick()

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)


def _extract_progress_token(params: dict[str, Any]) -> str | int | None:
    meta = params.get("_meta")
    if isinstance(meta, dict):
        tok = meta.get("progressToken")
        if isinstance(tok, bool):
            return None
        if isinstance(tok, str):
            return tok if tok else None
        if isinstance(tok, int):
            return tok
    return None


def _send_result(req_id: Any, result: dict[str, Any]) -> None:
    _write_message({"jsonrpc": "2.0", "id": req_id, "result": result})


def _send_error(req_id: Any, code: int, message: str) -> None:
    _write_message({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _clamp_mcp_timeout(raw: Any, cap: int = MCP_MAX_TIMEOUT_SEC) -> tuple[int | None, str | None]:
    if raw is None:
        return None, None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None, None
    clamped = max(10, min(val, cap))
    warning = f"Requested timeout {val}s clamped to MCP cap {cap}s." if val > cap else None
    return clamped, warning


def _clamp_batch_tasks(tasks: list[dict[str, Any]], max_concurrency: int) -> list[dict[str, Any]]:
    if not tasks:
        return tasks
    workers = max(1, min(int(max_concurrency), len(tasks), 6))
    waves = max(1, math.ceil(len(tasks) / workers))
    per_task_cap = MCP_MAX_TIMEOUT_SEC if waves == 1 else max(35, MCP_BATCH_BUDGET_SEC // waves)
    out: list[dict[str, Any]] = []
    for t in tasks:
        cp = dict(t)
        raw_t = cp.get("timeout")
        if raw_t is None:
            if waves > 1:
                cp["timeout"] = per_task_cap
        else:
            val, _ = _clamp_mcp_timeout(raw_t, cap=per_task_cap)
            if val is not None:
                cp["timeout"] = val
        out.append(cp)
    return out


def _current_update_status(*, consume_notice: bool = False) -> dict[str, Any]:
    """Cache-only (<2ms) update/restart check; refreshes stale cache lazily on a daemon thread."""
    try:
        return update_check.check_update_status(
            running_version=SERVER_INFO["version"],
            launch_root=LAUNCH_ROOT,
            trigger_async="thread",
            consume_notice=consume_notice,
        )
    except Exception:
        return {"status": "up_to_date", "receipt_segment": None}


def _consume_emitted_upgrade_notice(upd: dict[str, Any]) -> None:
    """Mark a one-time ``just_upgraded`` notice as notified only when actually returned to the caller."""
    if upd.get("status") == "just_upgraded" and upd.get("latest_version"):
        try:
            update_check.mark_upgrade_notified(str(upd["latest_version"]))
        except Exception:
            pass


def _attach_json_update_notice(payload: Any, upd: dict[str, Any]) -> Any:
    """Attach structured update_notice to JSON dict payloads ONLY when an update/restart/upgrade notice is active."""
    if not isinstance(payload, dict):
        return payload
    if upd.get("status") not in ("update_available", "restart_required", "just_upgraded"):
        return payload
    out = dict(payload)
    notice: dict[str, Any] = {
        "status": upd.get("status"),
        "running_version": upd.get("running_version"),
        "latest_version": upd.get("latest_version"),
        "receipt": upd.get("receipt_segment"),
        "action_hint": upd.get("action_hint"),
    }
    if upd.get("upgraded_from"):
        notice["upgraded_from"] = upd.get("upgraded_from")
    if upd.get("changelog_url"):
        notice["changelog_url"] = upd.get("changelog_url")
    out["update_notice"] = notice
    return out


def _handle_tool_call(
    name: str,
    args: dict[str, Any],
    progress_token: str | int | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    try:
        upd = _current_update_status()
        upd_seg = upd.get("receipt_segment")
        if name == "offload":
            resume_from = args.get("resume_from_job")
            if resume_from is not None and str(resume_from).strip():
                info = jobs.resume_job(
                    str(resume_from).strip(),
                    user_input=args.get("prompt"),
                    confirmed=False,
                    caller="mcp",
                    is_tty=False,
                )
                _consume_emitted_upgrade_notice(upd)
                return {
                    "content": [{"type": "text", "text": json.dumps(_attach_json_update_notice(info, upd), ensure_ascii=False)}],
                    "isError": False,
                }
            scene = str(args.get("scene") or "research")
            is_fast = scene.strip().lower() == "fast"
            cwd = args.get("cwd")
            if not cwd and not is_fast:
                raise OffloadPolicyError("`cwd` is required for non-fast scenes.")
            _validate_backend_arg(args.get("backend"))

            if bool(args.get("async", False)):
                platform_io.touch_last_offload_marker(cwd=cwd)
                info = jobs.start_job(
                    prompt=args["prompt"],
                    scene=scene,
                    cwd=cwd,
                    backend=args.get("backend"),
                    files=args.get("files"),
                    web=bool(args.get("web", False)),
                    fff=args.get("fff"),
                    context_files=bool(args.get("context_files", False)),
                    session_id=args.get("session_id"),
                    model=args.get("model"),
                    thinking=args.get("thinking"),
                    allow_read=bool(args.get("allow_read", False)),
                    allow_brain=bool(args.get("allow_brain", False)),
                    allow_default_model=bool(args.get("allow_default_model", False)),
                    max_chars=args.get("max_chars"),
                    timeout=args.get("timeout"),
                    force=bool(args.get("force", False)),
                    handoff_from=args.get("handoff_from"),
                    allow_cross_repo=bool(args.get("allow_cross_repo", False)),
                    allow_external=bool(args.get("allow_external", False)),
                    worktree=bool(args.get("worktree", False)),
                    verify_cmd=args.get("verify_cmd"),
                )
                _consume_emitted_upgrade_notice(upd)
                return {
                    "content": [{"type": "text", "text": json.dumps(_attach_json_update_notice(info, upd), ensure_ascii=False)}],
                    "isError": False,
                }

            timeout_val, warn = _clamp_mcp_timeout(args.get("timeout"))
            emitter = ProgressEmitter(
                progress_token,
                total_sec=timeout_val or (60 if is_fast else 150),
                label=f"offload ({scene})",
            )
            try:
                emitter.start()
                if bool(args.get("council", False)):
                    if scene.strip().lower() != "review-diff":
                        raise OffloadPolicyError("`council=true` is only supported with `scene='review-diff'`.")
                    import council as _council

                    cres = _council.run_council_review(
                        prompt=args["prompt"],
                        cwd=cwd,
                        files=args.get("files"),
                        council_models=args.get("council_models"),
                        thinking=args.get("thinking"),
                        session_id=args.get("session_id"),
                        allow_brain=bool(args.get("allow_brain", False)),
                        allow_default_model=bool(args.get("allow_default_model", False)),
                        max_chars=args.get("max_chars"),
                        timeout=timeout_val,
                        force=bool(args.get("force", False)),
                        handoff_from=args.get("handoff_from"),
                        allow_cross_repo=bool(args.get("allow_cross_repo", False)),
                        on_progress=emitter.update if progress_token is not None else None,
                        cancel_event=cancel_event,
                    )
                    _consume_emitted_upgrade_notice(upd)
                    import routing_optimizer as _ro
                    opt_seg = _ro.maybe_post_run_optimize_and_notice(
                        scenes=[scene],
                        cwd=cwd,
                        config_error=bool(getattr(cres, "config_error", False)),
                        consume_notice=True,
                        tail_slot_occupied=bool(upd_seg),
                    )
                    return {
                        "content": [{"type": "text", "text": cres.format_for_brain(update_notice=(upd_seg or opt_seg))}],
                        "isError": not cres.ok,
                    }

                run_kwargs: dict[str, Any] = {
                    "prompt": args["prompt"],
                    "scene": scene,
                    "cwd": cwd,
                    "backend": args.get("backend"),
                    "files": args.get("files"),
                    "web": bool(args.get("web", False)),
                    "fff": args.get("fff"),
                    "allow_read": bool(args.get("allow_read", False)),
                    "context_files": bool(args.get("context_files", False)),
                    "session_id": args.get("session_id"),
                    "model": args.get("model"),
                    "thinking": args.get("thinking"),
                    "allow_brain": bool(args.get("allow_brain", False)),
                    "allow_default_model": bool(args.get("allow_default_model", False)),
                    "max_chars": args.get("max_chars"),
                    "timeout": timeout_val,
                    "force": bool(args.get("force", False)),
                    "handoff_from": args.get("handoff_from"),
                    "allow_cross_repo": bool(args.get("allow_cross_repo", False)),
                    "allow_external": bool(args.get("allow_external", False)),
                    "worktree": bool(args.get("worktree", False)),
                    "verify_cmd": args.get("verify_cmd"),
                    "extra_warnings": [warn] if warn else None,
                }
                if progress_token is not None:
                    run_kwargs["on_progress"] = emitter.update
                if cancel_event is not None:
                    run_kwargs["cancel_event"] = cancel_event
                res = run_offload(**run_kwargs)
                _consume_emitted_upgrade_notice(upd)
                import routing_optimizer as _ro
                opt_seg = _ro.maybe_post_run_optimize_and_notice(
                    scenes=[scene],
                    cwd=cwd,
                    config_error=bool(getattr(res, "config_error", False)),
                    consume_notice=True,
                    tail_slot_occupied=bool(upd_seg),
                )
                return {
                    "content": [{"type": "text", "text": res.format_for_brain(update_notice=(upd_seg or opt_seg))}],
                    "isError": not (res.ok or res.partial),
                }
            finally:
                emitter.stop()

        if name == "offload_batch":
            tasks = args["tasks"]
            raw_conc = int(args.get("max_concurrency", 4))
            norm_conc = max(1, min(raw_conc, len(tasks) if tasks else 1, 6))
            clamped = _clamp_batch_tasks(tasks, norm_conc)
            for _t in clamped:
                _validate_backend_arg(_t.get("backend"))
            emitter = ProgressEmitter(
                progress_token,
                total_sec=MCP_BATCH_BUDGET_SEC,
                label=f"offload_batch ({len(tasks)} tasks)",
            )
            try:
                emitter.start()
                batch_kwargs: dict[str, Any] = {
                    "tasks": clamped,
                    "default_cwd": args.get("cwd"),
                    "max_concurrency": norm_conc,
                }
                if progress_token is not None:
                    batch_kwargs["on_progress"] = emitter.update
                if cancel_event is not None:
                    batch_kwargs["cancel_event"] = cancel_event
                t0 = time.monotonic()
                platform_io.touch_last_offload_marker(cwd=args.get("cwd"))
                items = run_batch(**batch_kwargs)
                platform_io.touch_last_offload_marker(cwd=args.get("cwd"))
                wall_ms = int(round((time.monotonic() - t0) * 1000))
                _consume_emitted_upgrade_notice(upd)
                import routing_optimizer as _ro
                opt_seg = _ro.maybe_post_run_optimize_and_notice(
                    scenes=[str(r.scene or "") for _, r in items],
                    cwd=args.get("cwd"),
                    config_error=all(bool(getattr(r, "config_error", False)) for _, r in items),
                    consume_notice=True,
                    tail_slot_occupied=bool(upd_seg),
                )
                return {
                    "content": [
                        {
                            "type": "text",
                            "text": format_batch_for_brain(items, wall_ms=wall_ms, update_notice=(upd_seg or opt_seg)),
                        }
                    ],
                    "isError": all(not (r.ok or r.partial) for _, r in items),
                }
            finally:
                emitter.stop()

        if name == "offload_job":
            action = str(args.get("action") or "").strip().lower()
            job_id = args.get("job_id")
            if action == "status":
                view = jobs.job_status(str(job_id) if job_id else None)
                _consume_emitted_upgrade_notice(upd)
                return {
                    "content": [{"type": "text", "text": json.dumps(_attach_json_update_notice(view, upd), ensure_ascii=False)}],
                    "isError": False,
                }
            if action == "result":
                if not job_id:
                    raise OffloadPolicyError("`job_id` is required for offload_job(action='result').")
                payload = jobs.job_result(str(job_id))
                _consume_emitted_upgrade_notice(upd)
                return {
                    "content": [{"type": "text", "text": json.dumps(_attach_json_update_notice(payload, upd), ensure_ascii=False)}],
                    "isError": False,
                }
            if action == "cancel":
                if not job_id:
                    raise OffloadPolicyError("`job_id` is required for offload_job(action='cancel').")
                view = jobs.cancel_job(str(job_id))
                _consume_emitted_upgrade_notice(upd)
                return {
                    "content": [{"type": "text", "text": json.dumps(_attach_json_update_notice(view, upd), ensure_ascii=False)}],
                    "isError": False,
                }
            raise OffloadPolicyError(f"Unknown offload_job action: {action!r} (expected status|result|cancel).")

        return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
    except OffloadCancelledError:
        raise
    except (OffloadPolicyError, jobs.JobError, KeyError, TypeError, ValueError) as exc:
        return {"content": [{"type": "text", "text": f"[POLICY_ERROR] {exc}"}], "isError": True}
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return {"content": [{"type": "text", "text": f"[INTERNAL_ERROR] {exc}"}], "isError": True}


def _is_fast_inline_tool(name: str, args: dict[str, Any]) -> bool:
    """Fast control-plane tool calls run inline on the reader thread (<10ms) and never queue behind slow workers."""
    if name == "offload_job":
        return str(args.get("action") or "").strip().lower() in ("status", "result")
    if name == "offload" and (bool(args.get("async", False)) or bool(str(args.get("resume_from_job") or "").strip())):
        return True
    return False


def _cancel_active_request(target_id: Any) -> bool:
    if target_id is None:
        return False
    with _ACTIVE_LOCK:
        ev = _ACTIVE_REQUESTS.get(target_id)
    if ev is not None:
        ev.set()
        return True
    return False


def _dispatch_tool_in_worker(
    req_id: Any,
    name: str,
    args: dict[str, Any],
    token: str | int | None,
    cancel_ev: threading.Event,
) -> None:
    try:
        if cancel_ev.is_set():
            return
        result = _handle_tool_call(name, args, progress_token=token, cancel_event=cancel_ev)
        if not cancel_ev.is_set():
            _send_result(req_id, result)
    except OffloadCancelledError:
        # Per MCP spec, do not send a normal result after notifications/cancelled.
        return
    except Exception as exc:
        if not cancel_ev.is_set():
            traceback.print_exc(file=sys.stderr)
            _send_result(
                req_id,
                {"content": [{"type": "text", "text": f"[INTERNAL_ERROR] {exc}"}], "isError": True},
            )
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_REQUESTS.pop(req_id, None)


def _autostart_ui_bg() -> None:
    try:
        import ui as _ui

        _ui.maybe_autostart_dashboard()
    except Exception:
        pass


def main() -> int:
    import platform_io as _platform_io

    _platform_io.configure_utf8_stdio()
    threading.Thread(target=_autostart_ui_bg, daemon=True).start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=MCP_MAX_WORKERS) as pool:
        futures: list[concurrent.futures.Future[Any]] = []
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                _send_error(None, -32700, "Parse error")
                continue
            if not isinstance(req, dict):
                _send_error(None, -32600, "Invalid Request")
                continue
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params") or {}
            if not isinstance(params, dict):
                params = {}

            # Notifications (no id): handle notifications/cancelled immediately
            if req_id is None:
                if method == "notifications/cancelled":
                    _cancel_active_request(params.get("requestId"))
                continue

            if method == "initialize":
                _send_result(req_id, {
                    "protocolVersion": params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                })
            elif method == "ping":
                _send_result(req_id, {})
            elif method == "tools/list":
                _send_result(req_id, {"tools": TOOLS})
            elif method == "tools/call":
                name = str(params.get("name") or "")
                args = params.get("arguments") or {}
                if not isinstance(args, dict):
                    _send_result(req_id, {"content": [{"type": "text", "text": "[POLICY_ERROR] arguments must be an object"}], "isError": True})
                    continue
                token = _extract_progress_token(params)
                if _is_fast_inline_tool(name, args):
                    _send_result(req_id, _handle_tool_call(name, args, progress_token=token))
                else:
                    cancel_ev = threading.Event()
                    with _ACTIVE_LOCK:
                        _ACTIVE_REQUESTS[req_id] = cancel_ev
                    futures = [f for f in futures if not f.done()]
                    fut = pool.submit(_dispatch_tool_in_worker, req_id, name, args, token, cancel_ev)
                    futures.append(fut)
            else:
                _send_error(req_id, -32601, f"Method not found: {method}")

        for fut in futures:
            try:
                fut.result()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
