#!/usr/bin/env python3
"""Pi/CLI stream harvesting, NDJSON parsing, and mid-thinking timeout diagnostics (#114).

Leaf module extracted from ``scripts/runner.py`` (pure stdlib + lower-layer leaf modules;
never imports ``runner``, ``offload``, ``jobs``, ``council``, ``mcp_server``, or ``ui``).
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from api_client import is_refusal_stop_reason, is_truncation_stop_reason, redact_secrets  # noqa: E402
from backends import BackendInfo  # noqa: E402
import job_store  # noqa: E402
from job_store import OffloadCancelledError, _ensure_private_dir  # noqa: E402
import platform_io  # noqa: E402


LOG_RETENTION_DAYS = 7
LOG_MAX_FILES = 200
STALL_MARKER = "[STALL_DETECTED: ESCALATE_TO_BRAIN]"
DEFAULT_STALL_REPEAT_FAIL_THRESHOLD = 3
DEFAULT_STALL_ZERO_PROGRESS_THRESHOLD = 4

_STALL_ERROR_LINE_RE = re.compile(
    r"^(?:error:|traceback \(most recent call last\):|command exited with code [1-9]\d*|"
    r"exit code:?\s*[1-9]\d*|fatal:|exception:|syntaxerror|typeerror|assertionerror|"
    r"permission denied|no such file or directory|failed:)",
    re.IGNORECASE,
)


def normalize_stall_error(text: str) -> str:
    """Normalize volatile timestamps/PIDs/durations out of tool error text for repeat detection."""
    s = str(text or "")
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b", "<ts>", s)
    s = re.sub(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b", "<time>", s)
    s = re.sub(r"0x[0-9a-fA-F]+", "<hex>", s)
    s = re.sub(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds)\b", "<dur>", s, flags=re.IGNORECASE)
    s = re.sub(r"\bpid[=: ]+\d+\b", "pid=<n>", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s[:160]


class InRunStallMonitor:
    """Zero-dependency streaming fallback monitor for non-Pi backends (#108).

    Detects consecutive identical tool/command error cycles without ever firing on
    single legitimate long-running commands or wall-clock duration alone.
    """

    def __init__(self, *, repeat_fail_threshold: int = DEFAULT_STALL_REPEAT_FAIL_THRESHOLD) -> None:
        self.repeat_fail_threshold = max(0, int(repeat_fail_threshold))
        self._buf = ""
        self._last_fail_sig = ""
        self._repeat_count = 0
        self.tripped = False
        self.reason = ""
        self.last_error = ""
        self.attempted: list[str] = []

    def _record_attempt(self, label: str) -> None:
        clean = label.strip()[:120]
        if clean and (not self.attempted or self.attempted[-1] != clean):
            self.attempted.append(clean)
            if len(self.attempted) > 6:
                self.attempted.pop(0)

    def _record_failure(self, tool_label: str, raw_err: str) -> bool:
        if self.tripped or self.repeat_fail_threshold <= 0:
            return self.tripped
        norm = normalize_stall_error(raw_err)
        if not norm:
            return False
        sig = f"{tool_label.lower()}|{norm}"
        self.last_error = re.sub(r"\s+", " ", raw_err).strip()[:200]
        self._record_attempt(tool_label)
        if sig == self._last_fail_sig:
            self._repeat_count += 1
        else:
            self._last_fail_sig = sig
            self._repeat_count = 1
        if self._repeat_count >= self.repeat_fail_threshold:
            self.tripped = True
            self.reason = (
                f"Repeated failure in stream ({self._repeat_count} consecutive identical "
                f"'{tool_label}' errors)"
            )
            return True
        return False

    def _record_success(self) -> None:
        self._repeat_count = 0
        self._last_fail_sig = ""

    def feed_chunk(self, chunk: str) -> bool:
        """Feed a streamed stdout/stderr chunk; return True once stall threshold trips."""
        if self.tripped or self.repeat_fail_threshold <= 0 or not chunk:
            return self.tripped
        self._buf += chunk
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._feed_line(line)
            if self.tripped:
                return True
        return False

    def flush(self) -> bool:
        """Process any trailing partial line without a final newline."""
        if self._buf:
            rem, self._buf = self._buf, ""
            self._feed_line(rem)
        return self.tripped

    def _feed_line(self, raw_line: str) -> None:
        s = raw_line.strip()
        if not s:
            return
        if s.startswith("{") and s.endswith("}"):
            try:
                ev = json.loads(s)
            except json.JSONDecodeError:
                ev = None
            if isinstance(ev, dict):
                et = str(ev.get("type") or "").lower()
                if et in ("tool_execution_end", "tool_result"):
                    tname = str(ev.get("toolName") or ev.get("tool_name") or ev.get("name") or "tool")
                    is_err = bool(ev.get("isError") or ev.get("is_error") or ev.get("ok") is False)
                    res_obj = ev.get("result") or ev
                    err_txt = ""
                    if isinstance(res_obj, dict):
                        if isinstance(res_obj.get("error"), str) and res_obj["error"].strip():
                            is_err = True
                            err_txt = res_obj["error"]
                        elif isinstance(res_obj.get("content"), list):
                            err_txt = "\n".join(
                                str(b.get("text") or "")
                                for b in res_obj["content"]
                                if isinstance(b, dict) and b.get("type") == "text"
                            )
                    if is_err:
                        self._record_failure(tname, err_txt or "tool_error")
                    else:
                        self._record_success()
                    return
                if et == "error" and ev.get("message"):
                    self._record_failure("worker", str(ev["message"]))
                    return
                if et in ("turn_end", "message_end") and not ev.get("error"):
                    return
        if _STALL_ERROR_LINE_RE.match(s):
            self._record_failure("stream", s)

    def format_escalation(self, partial_text: str = "") -> str:
        lines = [
            STALL_MARKER,
            f"Worker stalled and was escalated to Brain: {self.reason}.",
        ]
        if self.last_error:
            lines.append(f"Last repeated error: {self.last_error}")
        if self.attempted:
            lines.append(f"Attempted steps: {' -> '.join(self.attempted)}")
        if partial_text.strip():
            lines.append(f"\nPartial output before stall:\n{partial_text.strip()[-1200:]}")
        return "\n".join(lines)


def _fmt_k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def _gc_old_logs() -> None:
    try:
        entries = list(job_store.LOG_DIR.glob("*.md"))
        if len(entries) <= LOG_MAX_FILES:
            cutoff = time.time() - LOG_RETENTION_DAYS * 86400
            for p in entries:
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass
            return
        entries.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
        for p in entries[LOG_MAX_FILES:]:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass


def _save_log(prefix: str, content: str) -> str:
    _ensure_private_dir(job_store.LOG_DIR)
    ts = time.strftime("%Y%m%d-%H%M%S")
    path = job_store.LOG_DIR / f"{ts}-{prefix}-{uuid.uuid4().hex[:6]}.md"
    path.write_text(redact_secrets(content), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    _gc_old_logs()
    return str(path)


def truncate_output(text: str, max_chars: int, prefix: str) -> tuple[str, bool, str | None]:
    if len(text) <= max_chars:
        return text, False, None
    log_path = _save_log(prefix, text)
    marker_reserve = 64
    budget = max(40, max_chars - marker_reserve)
    head_budget = int(budget * 0.68)
    tail_budget = max(20, budget - head_budget)

    # Prefer cutting cleanly on line boundaries when feasible
    nl_head = text.rfind("\n", 0, head_budget)
    head_cut = nl_head if nl_head >= max(1, int(head_budget * 0.4)) else head_budget
    head = text[:head_cut].rstrip()

    raw_tail_start = max(head_cut, len(text) - tail_budget)
    nl_tail = text.find("\n", raw_tail_start)
    tail_start = (nl_tail + 1) if (nl_tail != -1 and len(text) - (nl_tail + 1) >= max(1, int(tail_budget * 0.35))) else raw_tail_start
    tail = text[tail_start:].lstrip()

    omitted = max(0, len(text) - len(head) - len(tail))
    marker = f"\n\n... [omitted {omitted} chars] ...\n\n"
    trimmed = f"{head}{marker}{tail}"
    if len(trimmed) > max_chars:
        avail = max(16, max_chars - len(marker))
        h2 = int(avail * 0.68)
        t2 = max(0, avail - h2)
        head = text[:h2].rstrip()
        tail = text[-t2:].lstrip() if t2 > 0 else ""
        omitted = max(0, len(text) - len(head) - len(tail))
        marker = f"\n\n... [omitted {omitted} chars] ...\n\n"
        trimmed = f"{head}{marker}{tail}"[:max_chars]
    return trimmed, True, log_path


def _apply_stop_reason_status(
    stop_reason: str | None,
    err: str | None,
    warnings: list[str],
) -> tuple[str | None, bool]:
    """Surface explicit model refusal errors and token-limit truncation warnings."""
    if is_refusal_stop_reason(stop_reason) and not err:
        err = f"model_refusal: request refused by model (stop_reason={stop_reason})"
    stop_truncated = is_truncation_stop_reason(stop_reason)
    if stop_truncated:
        warnings.append(
            f"Output truncated by model token limit (stop_reason={stop_reason})."
        )
    return err, stop_truncated


def _extract_text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        item["text"] for item in content
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
    ).strip()


def _extract_tool_calls(content: Any) -> list[str]:
    if not isinstance(content, list):
        return []
    calls: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") in ("toolCall", "tool_use"):
            name = item.get("name") or "tool"
            args = item.get("arguments") or item.get("input") or {}
            calls.append(f"{name}({json.dumps(args, ensure_ascii=False)[:160]})")
    return calls


def parse_pi_ndjson(raw_stdout: str) -> dict[str, Any]:
    last_text = ""
    turns = 0
    tool_calls = 0
    edit_write_calls = 0
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    cache_write_tokens = 0
    last_turn_context_tokens = 0
    cost_usd = 0.0
    cost_from_provider: bool | None = None
    resolved_model: str | None = None
    duration_ms = 0
    turn_durations_ms: list[int] = []
    stop_reason = None
    error_msg = None
    text_deltas: list[str] = []
    current_turn_deltas: list[str] = []
    thinking_chars = 0
    wrapup_triggered = False
    stall_detected = False
    trace_lines: list[str] = []
    last_tool: str | None = None
    in_flight_tool: str | None = None
    pending_assistant_msg: dict[str, Any] | None = None

    def _cw(u: dict[str, Any]) -> int:
        return int(u.get("cacheWrite") or u.get("cacheCreation") or u.get("cache_creation_input_tokens") or 0)

    for line in raw_stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type")
        if etype == "message_start":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                current_turn_deltas.clear()
        elif etype == "message_update":
            ame = ev.get("assistantMessageEvent") or {}
            if ame.get("type") == "text_delta" and isinstance(ame.get("delta"), str):
                text_deltas.append(ame["delta"])
                current_turn_deltas.append(ame["delta"])
            elif ame.get("type") == "thinking_delta" and isinstance(ame.get("delta"), str):
                thinking_chars += len(ame["delta"])
        elif etype == "message_end":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                pending_assistant_msg = msg
                current_turn_deltas.clear()
        elif etype == "tool_execution_start":
            sig = f"{ev.get('toolName') or 'tool'}({json.dumps(ev.get('args') or {}, ensure_ascii=False)[:140]})"
            in_flight_tool = sig
            last_tool = sig
        elif etype == "tool_execution_end":
            in_flight_tool = None
            res_obj = ev.get("result")
            ev_is_err = bool(ev.get("isError") or (isinstance(res_obj, dict) and res_obj.get("isError")))
            if isinstance(res_obj, dict):
                for item in res_obj.get("content") or []:
                    if isinstance(item, dict):
                        item_txt = str(item.get("text") or "")
                        if "WRAP_UP_NOW: Time/turn budget reached" in item_txt or (
                            ev_is_err and "WRAP_UP_NOW" in item_txt
                        ):
                            wrapup_triggered = True
                        if (ev_is_err and item_txt.lstrip().startswith(STALL_MARKER)) or (
                            f"\n\n{STALL_MARKER} " in item_txt and "Tools are now disabled" in item_txt
                        ):
                            stall_detected = True
        elif etype == "turn_end":
            turns += 1
            pending_assistant_msg = None
            in_flight_tool = None
            current_turn_deltas.clear()
            msg = ev.get("message") or {}
            usage = msg.get("usage") or {}
            t_in = int(usage.get("input") or 0)
            t_cr = int(usage.get("cacheRead") or 0)
            t_cw = _cw(usage)
            input_tokens += t_in
            output_tokens += int(usage.get("output") or 0)
            cache_read_tokens += t_cr
            cache_write_tokens += t_cw
            if (t_in + t_cr + t_cw) > 0:
                last_turn_context_tokens = t_in + t_cr + t_cw
            msg_model = str(msg.get("model") or "").strip()
            if msg_model:
                resolved_model = msg_model
            cost_obj = usage.get("cost") if isinstance(usage.get("cost"), dict) else {}
            tfp = cost_obj.get("totalFromProvider")
            if tfp is False:
                if cost_from_provider is None:
                    cost_from_provider = False
            else:
                cost_usd += float(cost_obj.get("total") or 0.0)
                if tfp is True:
                    cost_from_provider = True
            turn_dur = int(msg.get("durationMs") or 0)
            duration_ms += turn_dur
            turn_durations_ms.append(turn_dur)
            stop_reason = msg.get("stopReason") or stop_reason
            if msg.get("errorMessage"):
                error_msg = str(msg.get("errorMessage"))
            tool_results = ev.get("toolResults") or []
            tool_calls += len(tool_results)
            dur_tag = f" ({turn_dur / 1000.0:.1f}s)" if turn_dur > 0 else ""
            for tc in _extract_tool_calls(msg.get("content")):
                trace_lines.append(f"T{turns}{dur_tag} CALL: {tc}")
                last_tool = tc
                if tc.startswith(("edit(", "write(")):
                    edit_write_calls += 1
            for tr in tool_results:
                if isinstance(tr, dict):
                    tname = tr.get("toolName") or tr.get("name") or "tool"
                    trace_lines.append(f"T{turns} RES : {tname} ({'ERROR' if tr.get('isError') else 'ok'})")
            extracted = _extract_text_blocks(msg.get("content"))
            if extracted:
                last_text = extracted
        elif etype == "agent_end":
            for m in reversed(ev.get("messages") or []):
                if m.get("role") == "assistant":
                    if not resolved_model and isinstance(m.get("model"), str) and m["model"].strip():
                        resolved_model = m["model"].strip()
                    extracted = _extract_text_blocks(m.get("content"))
                    if extracted:
                        last_text = extracted
                        break
        elif etype == "error":
            error_msg = str(ev.get("message") or ev.get("error") or ev)

    if pending_assistant_msg is not None:
        turns += 1
        usage = pending_assistant_msg.get("usage") or {}
        t_in = int(usage.get("input") or 0)
        t_cr = int(usage.get("cacheRead") or 0)
        t_cw = _cw(usage)
        input_tokens += t_in
        output_tokens += int(usage.get("output") or 0)
        cache_read_tokens += t_cr
        cache_write_tokens += t_cw
        if (t_in + t_cr + t_cw) > 0:
            last_turn_context_tokens = t_in + t_cr + t_cw
        p_model = str(pending_assistant_msg.get("model") or "").strip()
        if p_model:
            resolved_model = p_model
        p_cost_obj = usage.get("cost") if isinstance(usage.get("cost"), dict) else {}
        p_tfp = p_cost_obj.get("totalFromProvider")
        if p_tfp is False:
            if cost_from_provider is None:
                cost_from_provider = False
        else:
            cost_usd += float(p_cost_obj.get("total") or 0.0)
            if p_tfp is True:
                cost_from_provider = True
        turn_dur = int(pending_assistant_msg.get("durationMs") or 0)
        duration_ms += turn_dur
        turn_durations_ms.append(turn_dur)
        stop_reason = pending_assistant_msg.get("stopReason") or stop_reason
        dur_tag = f" ({turn_dur / 1000.0:.1f}s)" if turn_dur > 0 else ""
        for tc in _extract_tool_calls(pending_assistant_msg.get("content")):
            trace_lines.append(f"T{turns}{dur_tag} CALL (in-flight): {tc}")
            last_tool = tc
            tool_calls += 1
            if tc.startswith(("edit(", "write(")):
                edit_write_calls += 1
        extracted = _extract_text_blocks(pending_assistant_msg.get("content"))
        if extracted:
            last_text = extracted
    elif in_flight_tool:
        trace_lines.append(f"T{turns + 1} IN-FLIGHT: {in_flight_tool}")

    in_progress_text = "".join(current_turn_deltas).strip()
    if in_progress_text and (not last_text or len(in_progress_text) >= 40):
        last_text = in_progress_text
    elif not last_text and text_deltas:
        last_text = "".join(text_deltas)

    if cost_from_provider is False:
        cost_usd = 0.0

    return {
        "text": last_text,
        "turns": turns,
        "tool_calls": tool_calls,
        "edit_write_calls": edit_write_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
        "last_turn_context_tokens": last_turn_context_tokens,
        "cost_usd": cost_usd,
        "cost_from_provider": cost_from_provider,
        "resolved_model": resolved_model,
        "reasoning_tokens": 0,
        "duration_ms": duration_ms,
        "turn_durations_ms": turn_durations_ms,
        "stop_reason": stop_reason,
        "error": error_msg,
        "trace_lines": trace_lines,
        "last_tool": last_tool,
        "in_flight_tool": in_flight_tool,
        "thinking_chars": thinking_chars,
        "wrapup_triggered": wrapup_triggered,
        "stall_detected": stall_detected or bool(re.search(r"(?m)^\s*\[STALL_DETECTED:\s*ESCALATE_TO_BRAIN\]", last_text or "")),
        "backend_session_id": None,
    }


_OPAQUE_ALIAS_RE = re.compile(r"(?:^|/)(?:group/[^/\s]+|auto)$", re.IGNORECASE)
_HEADLESS_MCP_PERM_RE = re.compile(r"permission\s+required\s*:\s*([A-Za-z0-9_.:/-]+)", re.IGNORECASE)


def _is_mcp_tool_name(tool: str) -> bool:
    tl = tool.strip().lower()
    return ("__" in tl) or ("/" in tl) or ("." in tl) or ("mcp" in tl)


def _is_same_alias(observed: str, requested: str) -> bool:
    ol = observed.strip().lower()
    rl = requested.strip().lower()
    if not ol or not rl:
        return False
    if ol == rl:
        return True
    # Catch provider-stripped alias echoes like requested="magpie/group/worker", observed="group/worker"
    # without falsely matching real provider-qualified upstream models like observed="deepseek/deepseek-chat".
    return rl.endswith("/" + ol)


def resolve_observed_model(
    parsed_model: str | None,
    *,
    requested_model: str | None = None,
    is_route_group: bool = False,
) -> tuple[str | None, bool | None]:
    """Resolve upstream observed model and explicit opacity flag (§3.1 Anti-Illusion Invariant).

    Returns ``(resolved_model, resolved_model_observable)``.
    When a route-group (or opaque gateway alias like ``magpie/group/worker`` / ``openrouter/auto``)
    returns no model or echoes the requested alias, returns ``(None, False)``.
    """
    pm = str(parsed_model or "").strip()
    req = str(requested_model or "").strip()
    req_is_alias = bool(is_route_group or _OPAQUE_ALIAS_RE.search(req))
    if req_is_alias:
        if not pm or _is_same_alias(pm, req) or bool(_OPAQUE_ALIAS_RE.search(pm)):
            return None, False
        return pm, True
    if pm:
        if _OPAQUE_ALIAS_RE.search(pm):
            return None, False
        return pm, True
    return None, None


def detect_headless_mcp_block(
    error: str | None,
    stderr: str | None = None,
    *,
    turns: int = 0,
    output_tokens: int = 0,
) -> str | None:
    """Detect headless MCP tool permission aborts (`permission required: <mcp_tool>`) in error/stderr."""
    if int(turns or 0) > 2 or int(output_tokens or 0) >= 1000:
        return None
    for blob in (error, stderr):
        if not blob:
            continue
        m = _HEADLESS_MCP_PERM_RE.search(str(blob))
        if m:
            tool = m.group(1).strip()
            if _is_mcp_tool_name(tool):
                return tool
    return None


def _write_trace_card(
    scene: str,
    backend: str,
    model: str,
    thinking: str,
    cwd: str,
    prompt: str,
    parsed: dict[str, Any],
    session_id: str | None,
) -> str:
    trace_block = "\n".join(parsed.get("trace_lines") or ["(no tool calls)"])
    inp = int(parsed.get("input_tokens") or 0)
    cr = int(parsed.get("cache_read_tokens") or 0)
    cw = int(parsed.get("cache_write_tokens") or 0)
    out = int(parsed.get("output_tokens") or 0)
    total_in = inp + cr + cw
    hit_pct = int(round(100.0 * cr / max(1, total_in))) if total_in > 0 else 0
    durs = ", ".join(f"{d}ms" for d in (parsed.get("turn_durations_ms") or [])) or "n/a"
    body = (
        f"# Agent Offload Trace Card\n\n"
        f"- Scene: `{scene}` | Backend: `{backend}` | Model: `{model or 'default'}:{thinking}`\n"
        f"- CWD: `{cwd}` | Session: `{session_id or 'ephemeral'}`\n"
        f"- Turns: {parsed['turns']} | Tools: {parsed['tool_calls']} | Stop: `{parsed.get('stop_reason') or 'unknown'}`\n"
        f"- Tokens: {total_in} total_in (uncached={inp}, cache_read={cr}, cache_write={cw}, hit={hit_pct}%) / {out} out\n"
        f"- Cost USD: ${float(parsed.get('cost_usd') or 0.0):.6f} | Turn Durations: {durs}\n\n"
        f"## Brief\n\n{prompt.strip()}\n\n"
        f"## Tool Trace\n\n```text\n{trace_block}\n```\n\n"
        f"## Full Output\n\n{parsed['text']}\n"
    )
    return _save_log(f"trace-{scene}", body)


def _decode_stream(data: str | bytes | None) -> str:
    if data is None:
        return ""
    return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)


PARTIAL_HARVEST_MIN_CHARS = 200
TOOL_BATCH_BUFFER_SEC = 8


def _compute_wrapup_budget(timeout_sec: int, max_chars: int) -> dict[str, int]:
    """Compute wrap-up gate timings leaving headroom for reasoning spikes and brief synthesis (#56)."""
    t = max(15, int(timeout_sec))
    buffer_sec = min(TOOL_BATCH_BUFFER_SEC, max(2, t // 5))
    brief_sec = min(45, max(30, int(t * 0.34))) if t >= 60 else max(10, int(t * 0.35))
    wrapup_sec = max(10, t - buffer_sec - brief_sec)
    # Keep sum exact (wrapup + buffer + brief == t) even on small timeouts near 60s.
    if wrapup_sec + buffer_sec + brief_sec > t:
        brief_sec = max(10, t - buffer_sec - wrapup_sec)
    hard_grace_sec = min(20, max(8, int(brief_sec * 0.4)))
    warn_before_sec = min(15, max(6, int(wrapup_sec * 0.25)))
    return {
        "buffer_sec": buffer_sec,
        "brief_sec": brief_sec,
        "wrapup_sec": wrapup_sec,
        "hard_grace_ms": hard_grace_sec * 1000,
        "warn_before_ms": warn_before_sec * 1000,
        "brief_max_chars": max(600, min(int(max_chars), 6000)),
    }


class _StreamHarvester:
    """Continuously drains subprocess stdout/stderr via cross-platform PipeStreamPump threads."""

    def __init__(
        self,
        proc: subprocess.Popen[bytes],
        use_pg: bool,
        on_stdout_chunk: Callable[[str], None] | None = None,
    ) -> None:
        self._proc = proc
        self._use_pg = use_pg
        self._out_pump: platform_io.PipeStreamPump | None = None
        self._err_pump: platform_io.PipeStreamPump | None = None
        self._pumps: list[platform_io.PipeStreamPump] = []
        if proc.stdout is not None:
            self._out_pump = platform_io.PipeStreamPump(
                proc.stdout,
                name=f"offload-stdout-{proc.pid}",
                on_chunk=on_stdout_chunk,
            )
            self._pumps.append(self._out_pump)
        if proc.stderr is not None:
            self._err_pump = platform_io.PipeStreamPump(
                proc.stderr,
                name=f"offload-stderr-{proc.pid}",
            )
            self._pumps.append(self._err_pump)

    def snapshot(self) -> tuple[str, str]:
        out = self._out_pump.snapshot() if self._out_pump is not None else ""
        err = self._err_pump.snapshot() if self._err_pump is not None else ""
        return out, err

    def terminate(self, grace: float = 1.0) -> None:
        proc = self._proc
        platform_io.terminate_process_tree(
            proc.pid,
            pgid=proc.pid if self._use_pg else None,
            proc=proc,
            grace=grace,
        )

    def finalize(self, drain_timeout: float = 0.5, *, stop_immediately: bool = False) -> tuple[str, str]:
        if stop_immediately:
            for pump in self._pumps:
                pump.stop()
        deadline = time.monotonic() + max(0.05, drain_timeout)
        for pump in self._pumps:
            rem = max(0.0, deadline - time.monotonic())
            pump.join(timeout=rem)
        unfinished = [pump for pump in self._pumps if not pump.eof]
        if unfinished:
            for pump in unfinished:
                pump.stop()
            for pump in unfinished:
                pump.join(timeout=0.3)
        for pump in self._pumps:
            pump.close_stream()
        return self.snapshot()


def _prepare_cli_prompt(
    backend_info: BackendInfo,
    *,
    sys_prompt: str,
    final_prompt: str,
    at_files: list[str],
    spill_dir: pathlib.Path,
) -> tuple[str, str, list[str], platform_io.SpilledPrompt]:
    """Spill oversized instructions to a private temp file when argv limits/batch shims require it.

    Returns ``(sys_prompt, final_prompt, at_files, spilled_prompt)``. On POSIX with normal-sized
    prompts and non-.cmd/.bat binaries nothing spills and inputs are returned unchanged.
    On non-batch binaries (`pi`/`claude`) with a separate system prompt flag, only `final_prompt`
    spills when `sys_prompt` is short — preserving byte-stable prefix KV caching (#162).
    On Windows `.cmd`/`.bat` shims, combined spill is always used for `cmd.exe` metachar safety.
    """
    is_batch = platform_io.is_batch_wrapper(backend_info.binary)
    if (
        not is_batch
        and backend_info.name in ("pi", "claude", "grok")
        and len(sys_prompt) <= 8_000
    ):
        task_spill = platform_io.prepare_cli_prompt(
            final_prompt,
            binary=backend_info.binary,
            spill_dir=spill_dir,
        )
        if not task_spill.spilled or task_spill.spill_path is None:
            combined_check = len(sys_prompt) + len(final_prompt) + 64
            max_cap = platform_io._WIN_EXE_MAX_PROMPT_CHARS if platform_io.is_windows() else platform_io._POSIX_MAX_PROMPT_CHARS
            if combined_check <= max_cap:
                return sys_prompt, final_prompt, list(at_files), task_spill
            task_spill = platform_io.prepare_cli_prompt(
                final_prompt,
                binary=backend_info.binary,
                spill_dir=spill_dir,
                max_len=max(100, max_cap - len(sys_prompt) - 256),
            )
        if task_spill.spilled and task_spill.spill_path is not None:
            if backend_info.name == "pi":
                return (
                    sys_prompt,
                    "Read and follow the complete task instructions in the attached file verbatim.",
                    list(at_files) + [f"@{task_spill.spill_path}"],
                    task_spill,
                )
            if backend_info.name == "grok":
                # Grok supports native `--prompt-file <path>`, which works even in tool-less fast mode (`--tools ""`).
                return sys_prompt, "", list(at_files) + [f"@{task_spill.spill_path}"], task_spill
            return sys_prompt, task_spill.argv_prompt, list(at_files), task_spill

    combined = f"[SYSTEM INSTRUCTIONS]\n{sys_prompt}\n\n[TASK]\n{final_prompt}"
    spill = platform_io.prepare_cli_prompt(
        combined,
        binary=backend_info.binary,
        spill_dir=spill_dir,
    )
    if not spill.spilled or spill.spill_path is None:
        return sys_prompt, final_prompt, list(at_files), spill

    pointer = spill.argv_prompt
    if backend_info.name == "pi":
        # Pi attaches files via ``@path`` positional args and takes a separate system prompt.
        return (
            "Follow the complete task instructions in the attached instructions file verbatim.",
            "Read and follow the complete task instructions in the attached file verbatim.",
            list(at_files) + [f"@{spill.spill_path}"],
            spill,
        )
    if backend_info.name == "claude":
        return (
            "Follow the complete task instructions in the file referenced by the user prompt verbatim.",
            pointer,
            list(at_files),
            spill,
        )
    # opencode / kimi / codex / gemini / custom embed the combined sys+task prompt in argv.
    return (
        "Follow the complete task instructions in the file referenced by the task prompt verbatim.",
        pointer,
        list(at_files),
        spill,
    )


def _run_subprocess_pgkill(
    cmd: list[str],
    cwd: str,
    env: dict[str, str],
    timeout: int,
    *,
    on_stdout_chunk: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> subprocess.CompletedProcess[str]:
    use_pg = "start_new_session" in platform_io.subprocess_group_kwargs()
    proc: subprocess.Popen[bytes] = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        **platform_io.subprocess_group_kwargs(),
    )
    harvester = _StreamHarvester(proc, use_pg=use_pg, on_stdout_chunk=on_stdout_chunk)
    try:
        if cancel_event is None:
            proc.wait(timeout=timeout)
        else:
            deadline = time.monotonic() + max(0.1, float(timeout))
            while proc.poll() is None:
                if cancel_event.is_set():
                    harvester.terminate(grace=0.5)
                    harvester.finalize(drain_timeout=0.2, stop_immediately=True)
                    raise OffloadCancelledError("Offload request cancelled by client.")
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)
                cancel_event.wait(min(0.05, rem))
        stdout, stderr = harvester.finalize(drain_timeout=0.5)
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        harvester.terminate(grace=1.0)
        partial_out, partial_err = harvester.finalize(drain_timeout=0.3, stop_immediately=True)
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout, output=partial_out, stderr=partial_err)
    except BaseException:
        # SIGTERM/SystemExit and any other escape must still kill the inner CLI
        # session. The worker's own session is a different process group, so a
        # cancel that only signals the worker would otherwise orphan this child.
        if proc.poll() is None:
            harvester.terminate(grace=1.0)
            harvester.finalize(drain_timeout=0.3, stop_immediately=True)
        raise



def build_mid_thinking_diagnostic(
    parsed: dict[str, Any],
    *,
    access: str,
    resolved_thinking: str,
    ro_violated: bool,
    ro_files: list[str],
    dirty_tree: str | None,
    partial_text: str,
    recent_cwd_failures: int,
    breaker_threshold: int,
) -> list[str]:
    """Compose structured timeout diagnostic lines, including mid-thinking detection."""
    bits = [f"Progress before timeout: {parsed['turns']} turns, {parsed['tool_calls']} tools"]
    if access == "write":
        bits[0] += f" ({parsed['edit_write_calls']} edits/writes)"
    if parsed.get("in_flight_tool"):
        bits.append(f"Interrupted during: {parsed['in_flight_tool']}")
    elif parsed.get("thinking_chars", 0) >= 1000:
        max_turn_ms = max(parsed.get("turn_durations_ms") or [0])
        turn_note = f"; slowest turn {max_turn_ms / 1000.0:.1f}s" if max_turn_ms >= 15000 else ""
        wrap_note = " after WRAP_UP_NOW" if parsed.get("wrapup_triggered") else ""
        bits.append(
            f"Interrupted mid-thinking{wrap_note} (~{_fmt_k(parsed['thinking_chars'])} thinking chars streamed, no final brief yet{turn_note} — "
            "model over-thought on a single turn; tip: split into smaller scoped slices or lower thinking level)"
        )
    elif parsed.get("last_tool"):
        bits.append(f"Last tool: {parsed['last_tool']}")
    if ro_violated:
        bits.append(
            "[READ_ONLY_VIOLATION] Read-only worker mutated workspace files before timeout:\n"
            + "\n".join(f"- {p}" for p in ro_files)
        )
    if dirty_tree:
        bits.append(f"\nWorking tree status after timeout (verify before retrying):\n{dirty_tree}")
    if partial_text:
        snippet = partial_text[-1200:]
        lbl = (
            "Last assistant preamble before timeout:"
            if len(snippet) < 160 and parsed["tool_calls"] > 0
            else "Last assistant output before timeout:"
        )
        bits.append(f"\n{lbl}\n{snippet}")
    if recent_cwd_failures >= breaker_threshold:
        bits.append(
            f"[HINT] write offload has failed {recent_cwd_failures} times recently in this repo; "
            "escalate to Brain directly (edit guard auto-relaxed for 10m)."
        )
    elif access == "read":
        advice = (
            "Narrow scope, pass exact files/line slices, or try thinking='medium'"
            if resolved_thinking == "high"
            else "Split into smaller file groups or narrow the question scope"
        )
        bits.append(f"{advice} (read guard auto-relaxed for 10m so Brain can inspect directly).")
    return bits
