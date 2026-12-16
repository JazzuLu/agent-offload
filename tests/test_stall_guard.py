#!/usr/bin/env python3
"""Unit tests for Issue #108 — In-run worker stall & repeat-failure detection."""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import backends  # noqa: E402
import runner  # noqa: E402
import stream_parser  # noqa: E402


class InRunStallGuardTests(unittest.TestCase):
    def test_stream_stall_monitor_triggers_on_3_identical_errors_and_resets_on_progress(self) -> None:
        mon = stream_parser.InRunStallMonitor(repeat_fail_threshold=3)
        self.assertFalse(mon.feed_chunk('{"type":"tool_result","name":"bash","isError":true,"content":[{"type":"text","text":"Error: module foo not found at 12:00:01 (42ms)"}]}\n'))
        self.assertFalse(mon.feed_chunk('{"type":"tool_result","name":"bash","isError":true,"content":[{"type":"text","text":"Error: module foo not found at 12:00:09 (99ms)"}]}\n'))
        # Successful progress resets consecutive counter!
        self.assertFalse(mon.feed_chunk('{"type":"tool_result","name":"bash","isError":false,"content":[{"type":"text","text":"ok"}]}\n'))
        self.assertFalse(mon.tripped)

        # Now 3 consecutive identical normalized failures trip the monitor
        self.assertFalse(mon.feed_chunk('{"type":"tool_result","name":"bash","isError":true,"content":[{"type":"text","text":"AssertionError: expected 1 got 2 pid=101"}]}\n'))
        self.assertFalse(mon.feed_chunk('{"type":"tool_result","name":"bash","isError":true,"content":[{"type":"text","text":"AssertionError: expected 1 got 2 pid=202"}]}\n'))
        self.assertTrue(mon.feed_chunk('{"type":"tool_result","name":"bash","isError":true,"content":[{"type":"text","text":"AssertionError: expected 1 got 2 pid=303"}]}\n'))
        self.assertTrue(mon.tripped)
        esc = mon.format_escalation("partial log")
        self.assertIn("[STALL_DETECTED: ESCALATE_TO_BRAIN]", esc)
        self.assertIn("AssertionError", esc)

    def test_stream_stall_monitor_never_false_positives_on_single_slow_or_varied_output(self) -> None:
        mon = stream_parser.InRunStallMonitor(repeat_fail_threshold=3)
        # Normal long test/build stdout with 200 progress lines never triggers stall
        for i in range(200):
            self.assertFalse(mon.feed_chunk(f"Running test_{i} ... ok (120ms)\n"))
        # Distinct non-repeating errors never trip consecutive threshold
        self.assertFalse(mon.feed_chunk("Error: first distinct problem\n"))
        self.assertFalse(mon.feed_chunk("Error: second distinct problem\n"))
        self.assertFalse(mon.feed_chunk("Error: third distinct problem\n"))
        self.assertFalse(mon.tripped)

    def test_runner_surfaces_stall_marker_receipt_and_audit_outcome(self) -> None:
        res = runner.OffloadResult(
            ok=False,
            scene="exec",
            access="write",
            backend="pi",
            model="cheap-fast",
            thinking="medium",
            text="[STALL_DETECTED: ESCALATE_TO_BRAIN]\nRepeated bash error.",
            duration_ms=4200,
            turns=4,
            tool_calls=5,
            input_tokens=5000,
            output_tokens=400,
            cost_usd=0.01,
            stall_detected=True,
            error="stall_detected",
        )
        brain_txt = res.format_for_brain()
        self.assertIn("[STALL_DETECTED: ESCALATE_TO_BRAIN]", brain_txt)
        self.assertIn("stall_escalated", brain_txt)
        self.assertTrue(res.to_dict()["stall_detected"])

        evt = audit.build_run_event(
            scene="exec",
            access="write",
            backend="pi",
            model="cheap-fast",
            thinking="medium",
            ok=False,
            partial=False,
            timed_out=False,
            needs_brain_decision=False,
            config_error=False,
            read_only_violation=False,
            circuit_breaker_tripped=False,
            stall_detected=True,
            error="stall_detected",
            duration_ms=4200,
            turns=4,
            tool_calls=5,
            input_tokens=5000,
            output_tokens=400,
            cache_read_tokens=0,
            cache_write_tokens=0,
            worker_cost_usd=0.01,
            returned_text=res.text,
        )
        self.assertEqual(evt["outcome"], "stall_detected")
        self.assertEqual(evt["guardrail_reason"], "stall_detected")
        self.assertEqual(evt["wasted_usd"], 0.01)

    def test_runner_non_pi_streaming_stall_terminates_and_escalates(self) -> None:
        fake_oc = backends.BackendInfo(
            name="opencode",
            binary="/usr/bin/opencode",
            available=True,
            supports_runtime_guard=False,
            supports_resume=False,
            supports_json_telemetry=False,
            default_worker_model="cheap-fast",
            default_fast_model="cheap-fast",
        )

        def _fake_stream(cmd, *, cwd, env, timeout, on_stdout_chunk=None, cancel_event=None):
            for idx in range(3):
                if on_stdout_chunk:
                    on_stdout_chunk(f"Error: missing fixture at 10:00:0{idx}\n")
                if cancel_event is not None and cancel_event.is_set():
                    raise runner.OffloadCancelledError("cancelled by stall monitor")
            return subprocess.CompletedProcess(cmd, 0, "done", "")

        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(runner, "resolve_backend", return_value=fake_oc),
                mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=_fake_stream),
            ):
                res = runner.run_offload("inspect", scene="research", backend="opencode", cwd=td, timeout=30)
        self.assertFalse(res.ok)
        self.assertTrue(res.stall_detected)
        self.assertEqual(res.error, "stall_detected")
        self.assertIn("[STALL_DETECTED: ESCALATE_TO_BRAIN]", res.text)

    @unittest.skipUnless(shutil.which("node"), "node required for live pi_guard_ext.ts tests")
    def test_pi_guard_ts_stall_repeat_fail_and_zero_progress_and_no_false_positive(self) -> None:
        ext_uri = (SCRIPTS_DIR / "pi_guard_ext.ts").resolve().as_uri()
        js = f"""
import {{ createGuardHandler }} from {json.dumps(ext_uri)};

// 1) 3 consecutive identical tool errors trigger hard wrap + [STALL_DETECTED: ESCALATE_TO_BRAIN]
let stripped = false;
const h1 = createGuardHandler({{
  mode: "exec",
  cwd: process.cwd(),
  allowedPaths: [],
  writeScope: [],
  wrapupAtMs: 0,
  maxTurns: 0,
  hardWrapMs: 12000,
  briefMaxChars: 0,
  stallRepeatFailThreshold: 3,
  stallZeroProgressThreshold: 4,
}}, {{
  setActiveTools: (tools) => {{ if (tools.length === 0) stripped = true; }},
}});

for (let i = 0; i < 3; i++) {{
  const blk = h1.onToolCall({{ toolName: "bash", input: {{ command: `pytest -k test_${{i}}` }} }}, 1000 + i * 1000);
  if (blk) throw new Error("unexpected early block on call " + i);
  const res = h1.onToolResult({{
    toolName: "bash",
    isError: true,
    content: [{{ type: "text", text: `AssertionError: boom at 10:00:0${{i}} (12${{i}}ms)` }}],
  }}, 1500 + i * 1000);
  if (i === 2) {{
    const txt = JSON.stringify(res);
    if (!txt.includes("[STALL_DETECTED: ESCALATE_TO_BRAIN]")) {{
      throw new Error("expected stall marker on 3rd identical failure, got: " + txt);
    }}
  }}
}}
if (!stripped || !h1.getState().stallDetected) {{
  throw new Error("expected tools stripped and stallDetected=true");
}}
const blockedAfter = h1.onToolCall({{ toolName: "read", input: {{ path: "README.md" }} }}, 9000);
if (!blockedAfter || !blockedAfter.reason.includes("[STALL_DETECTED: ESCALATE_TO_BRAIN]")) {{
  throw new Error("expected subsequent call blocked with stall marker");
}}

// 2) Zero-progress loop: 4 identical read calls trip stall
const h2 = createGuardHandler({{
  mode: "research",
  cwd: process.cwd(),
  allowedPaths: [],
  writeScope: [],
  wrapupAtMs: 0,
  maxTurns: 0,
  hardWrapMs: 12000,
  briefMaxChars: 0,
  stallRepeatFailThreshold: 3,
  stallZeroProgressThreshold: 4,
}});
let loopBlock = null;
for (let i = 0; i < 4; i++) {{
  loopBlock = h2.onToolCall({{ toolName: "read", input: {{ path: "README.md" }} }}, 1000 + i * 500);
}}
if (!loopBlock || !loopBlock.reason.includes("[STALL_DETECTED: ESCALATE_TO_BRAIN]")) {{
  throw new Error("expected zero-progress loop block on 4th identical call");
}}

// 3) Negative test: single slow bash command (10 minutes elapsed) NEVER triggers stall
const h3 = createGuardHandler({{
  mode: "exec",
  cwd: process.cwd(),
  allowedPaths: [],
  writeScope: [],
  wrapupAtMs: 0,
  maxTurns: 0,
  hardWrapMs: 12000,
  briefMaxChars: 0,
  stallRepeatFailThreshold: 3,
  stallZeroProgressThreshold: 4,
}});
const slowCall = h3.onToolCall({{ toolName: "bash", input: {{ command: "pytest" }} }}, 1000);
if (slowCall) throw new Error("slow call should not be blocked");
h3.onToolResult({{ toolName: "bash", isError: false, content: [{{ type: "text", text: "250 passed in 600s" }}] }}, 601000);
if (h3.getState().stallDetected) throw new Error("single slow command must NEVER trigger stallDetected");

// 4) Negative test: reading 5 different slices of the same file or grepping 5 patterns on the same dir NEVER trips loop
for (let i = 0; i < 5; i++) {{
  const r = h3.onToolCall({{ toolName: "read", input: {{ path: "scripts/runner.py", offset: i * 100, limit: 100 }} }}, 602000 + i * 100);
  if (r) throw new Error("distinct read slices must not be blocked");
  h3.onToolResult({{ toolName: "read", content: [{{ type: "text", text: "Error: example text inside file" }}] }}, 602050 + i * 100);
}}
for (let i = 0; i < 5; i++) {{
  const g = h3.onToolCall({{ toolName: "ffgrep", input: {{ path: "scripts", pattern: "pat_" + i }} }}, 604000 + i * 100);
  if (g) throw new Error("distinct ffgrep patterns must not be blocked");
  h3.onToolResult({{ toolName: "ffgrep", content: [{{ type: "text", text: "scripts/foo.py:1: Error: literal" }}] }}, 604050 + i * 100);
}}
if (h3.getState().stallDetected) throw new Error("legitimate multi-slice reads/greps must NEVER trigger stallDetected");
console.log("PI_GUARD_STALL_OK");
"""
        proc = subprocess.run(
            ["node", "--experimental-strip-types", "--input-type=module", "-e", js],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
        )
        if proc.returncode != 0 and "--experimental-strip-types" in (proc.stderr or ""):
            self.skipTest("Node version does not support --experimental-strip-types")
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("PI_GUARD_STALL_OK", proc.stdout)

    def test_parse_pi_ndjson_ignores_literal_stall_marker_inside_file_reads(self) -> None:
        """Reading source files mentioning STALL_MARKER must not falsely set stall_detected."""
        ndjson = "\n".join(
            [
                json.dumps(
                    {
                        "type": "tool_execution_end",
                        "isError": False,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": 'const STALL_MARKER = "[STALL_DETECTED: ESCALATE_TO_BRAIN]";',
                                }
                            ]
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "turn_end",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "Reviewed `[STALL_DETECTED: ESCALATE_TO_BRAIN]` handling: looks good.",
                                }
                            ],
                            "usage": {"input": 100, "output": 20},
                        },
                        "toolResults": [],
                    }
                ),
            ]
        )
        parsed = stream_parser.parse_pi_ndjson(ndjson)
        self.assertFalse(parsed["stall_detected"])

        # True guard-injected stall MUST still set stall_detected=True
        ndjson_real = json.dumps(
            {
                "type": "tool_execution_end",
                "isError": True,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": "[STALL_DETECTED: ESCALATE_TO_BRAIN] Repeated tool failure. Tools are now disabled.",
                        }
                    ]
                },
            }
        )
        parsed_real = stream_parser.parse_pi_ndjson(ndjson_real)
        self.assertTrue(parsed_real["stall_detected"])


if __name__ == "__main__":
    unittest.main()
