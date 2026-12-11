#!/usr/bin/env python3
"""Zero-dependency stdio MCP server exposing offloading tools (agent-offload v1.3)."""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
import traceback
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jobs  # noqa: E402
from offload import (  # noqa: E402
    OffloadPolicyError,
    format_batch_for_brain,
    format_discovery,
    format_setup_report,
    run_batch,
    run_offload,
    run_setup,
)

SERVER_INFO = {"name": "agent-offload", "version": "1.4.3"}
SUPPORTED_PROTOCOL_VERSION = "2025-03-26"
MCP_MAX_TIMEOUT_SEC = 165
MCP_BATCH_BUDGET_SEC = 160

TOOLS: list[dict[str, Any]] = [
    {
        "name": "offload_discover",
        "description": (
            "Scan installed local agent backends (pi, opencode, kimi, claude, codex, gemini, api, custom) "
            "and available Markdown scenes (built-in + project `.agent-offload/scenes/`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {"type": "string", "description": "Optional project working directory to include project scenes."},
            },
        },
    },
    {
        "name": "offload_setup",
        "description": (
            "Scan installed backends & local CLI models in parallel (~2-8s), classify cheap vs flagship models, "
            "propose `~/.config/agent-offload/config.json`, optionally write it (`write: true`), optionally run a "
            "short connectivity smoke test (`smoke: true`, +5-25s), and print local MCP registration snippets for "
            "Antigravity, Claude Code, and Codex. Defaults to dry-run (`write: false, smoke: false`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "write": {"type": "boolean", "description": "Atomically write recommended bindings to ~/.config/agent-offload/config.json (default false)."},
                "smoke": {"type": "boolean", "description": "Run a tiny connectivity smoke test on the chosen default backend (default false)."},
                "default_backend": {
                    "type": "string",
                    "enum": ["pi", "opencode", "kimi", "claude", "codex", "gemini", "api", "custom"],
                    "description": "Preferred default backend override.",
                },
                "bind": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Manual cheap model bindings for non-listable CLIs, e.g. ['claude=haiku', 'codex=gpt-5-mini'].",
                },
                "timeout": {"type": "integer", "description": "Per-CLI model scan timeout in seconds (default 8)."},
                "brain_model": {"type": "string", "description": "Reference flagship Brain model to auto-protect and anchor savings baseline."},
                "worker_pool": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered primary->backup worker bindings as 'backend:model'.",
                },
                "fast_pool": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered primary->backup fast bindings as 'backend:model'.",
                },
                "review_pool": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional heterogeneous review_pool bindings as 'backend:model'.",
                },
                "probe": {"type": "boolean", "description": "Run fast 2s latency probe on top candidates (default false)."},
                "include_choices": {"type": "boolean", "description": "Include structured JSON choices payload for native multiple-choice UI (default true)."},
            },
        },
    },
    {
        "name": "offload_run",
        "description": (
            "Offload a scoped task to a cheap/isolated worker process using a Markdown scene "
            "(research, exec, independent-plan, review-diff, fact-check, or custom) and any installed backend "
            "(auto/pi/opencode/kimi/claude/codex/gemini/api/custom). Preserves Brain's KV cache and enforces runtime guardrails."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "scene": {
                    "type": "string",
                    "description": "Scene name from scenes/*.md (default: 'research'). Built-ins: research, exec, fast, independent-plan, review-diff, fact-check.",
                },
                "prompt": {"type": "string", "description": "Self-contained task brief, scope, and exact deliverables."},
                "cwd": {"type": "string", "description": "Absolute working directory."},
                "backend": {
                    "type": "string",
                    "enum": ["auto", "pi", "opencode", "kimi", "claude", "codex", "gemini", "api", "custom"],
                    "description": "Backend CLI or zero-cold-start HTTP API to dispatch (default: auto).",
                },
                "files": {"type": "array", "items": {"type": "string"}, "description": "Priority/owned file pointers."},
                "model": {"type": "string", "description": "Optional cheap model override (frontier models blocked)."},
                "thinking": {
                    "type": "string",
                    "enum": ["low", "medium", "high"],
                    "description": "Worker thinking level ('low' for fast, 'medium' for faster structured reads, 'high' for deep coding/review).",
                },
                "web": {"type": "boolean", "description": "Enable web tools if supported by backend (default false)."},
                "fff": {"type": "boolean", "description": "Enable fast fuzzy file search if supported (default true for read scenes)."},
                "context_files": {"type": "boolean", "description": "Let worker auto-load repo AGENTS.md/CLAUDE.md (default false)."},
                "session_id": {"type": "string", "description": "Optional resume_id from a prior run for warm-cache follow-up."},
                "max_chars": {"type": "integer", "description": "Max returned chars before saving full log."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 150, clamped <=165)."},
                "allow_brain": {"type": "boolean", "description": "Explicitly allow a forbidden frontier model (default false)."},
                "allow_default_model": {"type": "boolean", "description": "Explicitly allow running an unbound backend CLI default model (default false)."},
                "force": {"type": "boolean", "description": "Bypass circuit breaker or reset max_rounds counter ONLY after redesigning."},
                "handoff_from": {"type": "string", "description": "Optional completed Stage-1 job_id whose distilled artifact is injected directly into this Stage-2 worker (anti-context-rot)."},
                "allow_cross_repo": {"type": "boolean", "description": "Allow handoff_from across different git repositories (default false)."},
                "allow_external": {"type": "boolean", "description": "Explicitly grant external/network/publish access for trust=external scenes (default false)."},
                "council": {"type": "boolean", "description": "For review-diff: dispatch 2 different cheap model families in parallel under max_rounds=2 (default false)."},
                "council_models": {"type": "array", "items": {"type": "string"}, "description": "Optional explicit heterogeneous reviewer bindings as 'backend:model' for council mode."},
            },
            "required": ["prompt", "cwd"],
        },
    },
    {
        "name": "offload_fast",
        "description": (
            "Ultra-fast utility offload (summaries, log filtering, extraction, formatting, short translations). "
            "For nuanced coding or core editorial voice, use offload_run with an appropriate scene."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Exact extraction, summary, or transformation instruction."},
                "cwd": {"type": "string", "description": "Optional working directory."},
                "backend": {"type": "string", "enum": ["auto", "pi", "opencode", "kimi", "claude", "codex", "gemini", "api", "custom"]},
                "model": {"type": "string", "description": "Optional cheap/fast model override."},
                "allow_read": {"type": "boolean", "description": "Allow read-only file inspection (default false)."},
                "allow_default_model": {"type": "boolean", "description": "Explicitly allow running an unbound backend CLI default model (default false)."},
                "files": {"type": "array", "items": {"type": "string"}},
                "max_chars": {"type": "integer", "description": "Max returned chars (default 3000)."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "offload_batch",
        "description": (
            "Run 2-6 independent offloaded tasks concurrently across any scenes and backends. "
            "Hard-blocks overlapping files/directories across parallel write tasks and clamps multi-wave timeouts under 165s; batch budget 160s."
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
                            "backend": {"type": "string", "enum": ["auto", "pi", "opencode", "kimi", "claude", "codex", "gemini", "api", "custom"]},
                            "prompt": {"type": "string"},
                            "cwd": {"type": "string"},
                            "files": {"type": "array", "items": {"type": "string"}},
                            "model": {"type": "string"},
                            "thinking": {"type": "string", "enum": ["low", "medium", "high"]},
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
                "cwd": {"type": "string", "description": "Default working directory."},
                "max_concurrency": {"type": "integer", "description": "Max parallel workers (1-6, default 4)."},
            },
            "required": ["tasks"],
        },
    },
    {
        "name": "offload_start",
        "description": (
            "Non-blocking async offload: same parameters as offload_run, but dispatches a detached "
            "worker and returns {job_id, status: 'working', job_file, pid} in under 50ms so the Brain "
            "keeps its KV cache and stays conversational. Poll with offload_status, fetch the brief "
            "with offload_result, stop early with offload_cancel."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "scene": {"type": "string", "description": "Scene name from scenes/*.md (default: 'research')."},
                "prompt": {"type": "string", "description": "Self-contained task brief, scope, and exact deliverables."},
                "cwd": {"type": "string", "description": "Absolute working directory."},
                "backend": {"type": "string", "enum": ["auto", "pi", "opencode", "kimi", "claude", "codex", "gemini", "api", "custom"]},
                "files": {"type": "array", "items": {"type": "string"}, "description": "Priority/owned file pointers."},
                "model": {"type": "string", "description": "Optional cheap model override (frontier models blocked)."},
                "thinking": {"type": "string", "enum": ["low", "medium", "high"]},
                "web": {"type": "boolean"},
                "fff": {"type": "boolean"},
                "context_files": {"type": "boolean"},
                "session_id": {"type": "string"},
                "max_chars": {"type": "integer"},
                "timeout": {"type": "integer", "description": "Worker timeout in seconds (default 150; async jobs are not clamped to the 165s MCP budget)."},
                "allow_read": {"type": "boolean"},
                "allow_brain": {"type": "boolean"},
                "allow_default_model": {"type": "boolean"},
                "force": {"type": "boolean"},
                "handoff_from": {"type": "string", "description": "Optional completed Stage-1 job_id whose distilled artifact is injected directly into this Stage-2 worker."},
                "allow_cross_repo": {"type": "boolean", "description": "Allow handoff_from across different git repositories (default false)."},
                "allow_external": {"type": "boolean", "description": "Explicitly grant external/network/publish access for trust=external scenes (default false)."},
            },
            "required": ["prompt", "cwd"],
        },
    },
    {
        "name": "offload_status",
        "description": (
            "Read the async job board. With job_id returns one job; without it returns every job. "
            "A job still marked 'working' whose worker PID is gone is self-healed to 'interrupted' "
            "(partial summary and log paths preserved). States: working / needs_input / completed / "
            "failed / interrupted / stopped."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job id from offload_start. Omit to list every job."},
            },
        },
    },
    {
        "name": "offload_result",
        "description": (
            "Fetch a finished async job's brief without blocking. Returns ready=false while the job "
            "is still 'working'. needs_input marks briefs containing [NEEDS_BRAIN_DECISION]; stopped "
            "and interrupted jobs return whatever partial summary was harvested."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job id from offload_start."},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "offload_cancel",
        "description": (
            "Stop a running async job: SIGTERM to the worker process group so it can harvest its "
            "streamed partial summary and record 'stopped', with SIGKILL as fallback. Already-finished "
            "jobs are returned unchanged."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job id from offload_start."},
            },
            "required": ["job_id"],
        },
    },
]


_STDOUT_LOCK = threading.Lock()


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


def _handle_tool_call(name: str, args: dict[str, Any], progress_token: str | int | None = None) -> dict[str, Any]:
    try:
        if name == "offload_discover":
            return {"content": [{"type": "text", "text": format_discovery(args.get("cwd"))}], "isError": False}

        if name == "offload_setup":
            rep = run_setup(
                write=bool(args.get("write", False)),
                smoke=bool(args.get("smoke", False)),
                default_backend=args.get("default_backend"),
                bind=args.get("bind"),
                timeout=max(2, min(int(args.get("timeout") or 8), 30)),
                brain_model=args.get("brain_model"),
                worker_pool=args.get("worker_pool"),
                fast_pool=args.get("fast_pool"),
                review_pool=args.get("review_pool"),
                probe=bool(args.get("probe", False)),
            )
            smoke_failed = bool(args.get("smoke")) and rep.get("smoke") is not None and not rep["smoke"].get("ok")
            write_blocked = bool(args.get("write")) and not rep.get("ready")
            text = format_setup_report(rep)
            if args.get("include_choices", True) and rep.get("choices"):
                text += "\n\n### Structured Choices\n```json\n" + json.dumps(
                    rep["choices"], indent=2, ensure_ascii=False
                ) + "\n```"
            return {"content": [{"type": "text", "text": text}], "isError": smoke_failed or write_blocked}

        if name == "offload_run":
            timeout_val, warn = _clamp_mcp_timeout(args.get("timeout"))
            emitter = ProgressEmitter(
                progress_token,
                total_sec=timeout_val or 150,
                label=f"offload_run ({args.get('scene') or 'research'})",
            )
            try:
                emitter.start()
                if bool(args.get("council", False)):
                    if str(args.get("scene") or "research").strip().lower() != "review-diff":
                        raise OffloadPolicyError("`council=true` is only supported with `scene='review-diff'`.")
                    import council as _council
                    cres = _council.run_council_review(
                        prompt=args["prompt"],
                        cwd=args.get("cwd"),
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
                    )
                    return {"content": [{"type": "text", "text": cres.format_for_brain()}], "isError": not cres.ok}
                run_kwargs: dict[str, Any] = {
                    "prompt": args["prompt"],
                    "scene": str(args.get("scene") or "research"),
                    "cwd": args.get("cwd"),
                    "backend": args.get("backend"),
                    "files": args.get("files"),
                    "web": bool(args.get("web", False)),
                    "fff": args.get("fff"),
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
                    "extra_warnings": [warn] if warn else None,
                }
                if progress_token is not None:
                    run_kwargs["on_progress"] = emitter.update
                res = run_offload(**run_kwargs)
                return {"content": [{"type": "text", "text": res.format_for_brain()}], "isError": not (res.ok or res.partial)}
            finally:
                emitter.stop()

        if name == "offload_fast":
            emitter = ProgressEmitter(progress_token, total_sec=60, label="offload_fast")
            try:
                emitter.start()
                fast_kwargs: dict[str, Any] = {
                    "prompt": args["prompt"],
                    "scene": "fast",
                    "cwd": args.get("cwd"),
                    "backend": args.get("backend"),
                    "model": args.get("model"),
                    "allow_read": bool(args.get("allow_read", False)),
                    "allow_default_model": bool(args.get("allow_default_model", False)),
                    "files": args.get("files"),
                    "max_chars": args.get("max_chars"),
                }
                if progress_token is not None:
                    fast_kwargs["on_progress"] = emitter.update
                res = run_offload(**fast_kwargs)
                return {"content": [{"type": "text", "text": res.format_for_brain()}], "isError": not (res.ok or res.partial)}
            finally:
                emitter.stop()

        if name == "offload_batch":
            tasks = args["tasks"]
            raw_conc = int(args.get("max_concurrency", 4))
            norm_conc = max(1, min(raw_conc, len(tasks) if tasks else 1, 6))
            clamped = _clamp_batch_tasks(tasks, norm_conc)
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
                t0 = time.monotonic()
                items = run_batch(**batch_kwargs)
                wall_ms = int(round((time.monotonic() - t0) * 1000))
                return {
                    "content": [{"type": "text", "text": format_batch_for_brain(items, wall_ms=wall_ms)}],
                    "isError": all(not (r.ok or r.partial) for _, r in items),
                }
            finally:
                emitter.stop()

        if name == "offload_start":
            info = jobs.start_job(
                prompt=args["prompt"],
                scene=str(args.get("scene") or "research"),
                cwd=args.get("cwd"),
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
            )
            return {"content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}], "isError": False}

        if name == "offload_status":
            view = jobs.job_status(args.get("job_id") or None)
            return {"content": [{"type": "text", "text": json.dumps(view, ensure_ascii=False)}], "isError": False}

        if name == "offload_result":
            payload = jobs.job_result(str(args["job_id"]))
            return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False}

        if name == "offload_cancel":
            view = jobs.cancel_job(str(args["job_id"]))
            return {"content": [{"type": "text", "text": json.dumps(view, ensure_ascii=False)}], "isError": False}

        return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
    except (OffloadPolicyError, jobs.JobError, KeyError, TypeError, ValueError) as exc:
        return {"content": [{"type": "text", "text": f"[POLICY_ERROR] {exc}"}], "isError": True}
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return {"content": [{"type": "text", "text": f"[INTERNAL_ERROR] {exc}"}], "isError": True}


def main() -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            _send_error(None, -32700, "Parse error")
            continue
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}
        if req_id is None:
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
            token = _extract_progress_token(params)
            _send_result(req_id, _handle_tool_call(params.get("name", ""), params.get("arguments") or {}, progress_token=token))
        else:
            _send_error(req_id, -32601, f"Method not found: {method}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
