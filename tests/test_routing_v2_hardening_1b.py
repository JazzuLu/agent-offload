#!/usr/bin/env python3
"""Regression tests for Routing v2 · 1B multi-harness observability & adapter boundaries (#174)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import api_client  # noqa: E402
import audit  # noqa: E402
import backends  # noqa: E402
import routing_scores  # noqa: E402
import runner  # noqa: E402
import stream_parser  # noqa: E402


class HarnessObservabilityTests(unittest.TestCase):
    def test_grok_and_claude_resolved_model_from_model_usage(self) -> None:
        grok_json = json.dumps({
            "result": "OK",
            "num_turns": 2,
            "duration_ms": 1200,
            "total_cost_usd": 0.012,
            "usage": {"input_tokens": 500, "output_tokens": 100},
            "modelUsage": {
                "grok-4.7-mini-helper": {"inputTokens": 50, "outputTokens": 10},
                "grok-4.7-build-fast": {"inputTokens": 450, "outputTokens": 90, "cacheReadInputTokens": 2000},
            },
        })
        p_grok = backends.parse_generic_output("grok", grok_json)
        self.assertEqual(p_grok["resolved_model"], "grok-4.7-build-fast")

        claude_fallback = json.dumps({"result": "Done", "model": "claude-haiku-4-5-20251001"})
        p_claude = backends.parse_generic_output("claude", claude_fallback)
        self.assertEqual(p_claude["resolved_model"], "claude-haiku-4-5-20251001")

    def test_gemini_resolved_model_and_reasoning_tokens(self) -> None:
        gem_json = json.dumps({
            "response": "Summary",
            "stats": {
                "models": {
                    "gemini-2.5-flash-lite": {"tokens": {"prompt": 100, "candidates": 20}},
                    "gemini-2.5-flash": {"tokens": {"prompt": 2000, "cached": 1200, "candidates": 300, "thoughts": 450}},
                }
            },
        })
        p = backends.parse_generic_output("gemini", gem_json)
        self.assertEqual(p["resolved_model"], "gemini-2.5-flash")
        self.assertEqual(p["reasoning_tokens"], 450)
        self.assertEqual(p["cache_read_tokens"], 1200)

    def test_codex_and_kimi_best_effort_resolved_model(self) -> None:
        codex_ndjson = "\n".join([
            json.dumps({"item": {"type": "agent_message", "text": "Hello"}}),
            json.dumps({"type": "turn.completed", "model": "gpt-5.4-mini", "usage": {"input_tokens": 100, "output_tokens": 20}}),
        ])
        self.assertEqual(backends.parse_generic_output("codex", codex_ndjson)["resolved_model"], "gpt-5.4-mini")

        kimi_ndjson = json.dumps({
            "role": "assistant",
            "content": "Done",
            "response": {"model": "kimi-k2-0905"},
        })
        self.assertEqual(backends.parse_generic_output("kimi", kimi_ndjson)["resolved_model"], "kimi-k2-0905")

    def test_opencode_standalone_default_opt_out_and_reasoning_tokens(self) -> None:
        oc_info = backends.BackendInfo("opencode", True, "/usr/bin/opencode", True, True, True, "magpie/group/worker", None)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OFFLOAD_OPENCODE_USE_DAEMON", None)
            cmd, _, _ = backends.build_backend_command(
                oc_info, access="read", tier="worker", sys_prompt="sys", final_prompt="ping",
                model="magpie/group/worker", thinking="low", session_dir=pathlib.Path("/tmp"), session_id=None,
                allow_read=False, web=False, fff=False, context_files=False, at_files=[],
            )
            self.assertIn("--standalone", cmd)
            self.assertIn("--archived", cmd)
            self.assertIn("--format", cmd)

        with mock.patch.dict(os.environ, {"OFFLOAD_OPENCODE_USE_DAEMON": "1"}, clear=False):
            cmd_d, _, _ = backends.build_backend_command(
                oc_info, access="read", tier="worker", sys_prompt="sys", final_prompt="ping",
                model="magpie/group/worker", thinking="low", session_dir=pathlib.Path("/tmp"), session_id=None,
                allow_read=False, web=False, fff=False, context_files=False, at_files=[],
            )
            self.assertNotIn("--standalone", cmd_d)

        oc_ndjson = "\n".join([
            json.dumps({"type": "text", "part": {"text": "Answer"}}),
            json.dumps({
                "type": "step_finish",
                "part": {
                    "modelID": "deepseek-v3",
                    "cost": 0.0021,
                    "tokens": {"input": 400, "output": 80, "reasoning": 220, "cache": {"read": 100, "write": 0}},
                },
            }),
        ])
        p = backends.parse_generic_output("opencode", oc_ndjson)
        self.assertEqual(p["resolved_model"], "deepseek-v3")
        self.assertEqual(p["reasoning_tokens"], 220)
        self.assertAlmostEqual(p["cost_usd"], 0.0021, places=5)

    def test_pi_total_from_provider_false_does_not_record_synthetic_cost(self) -> None:
        pi_fake_cost = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "model": "group/worker",
                "content": [{"type": "text", "text": "OK"}],
                "usage": {
                    "input": 500,
                    "output": 50,
                    "cacheRead": 100,
                    "cost": {"total": 0.042, "totalFromProvider": False},
                },
            },
        })
        p_fake = stream_parser.parse_pi_ndjson(pi_fake_cost)
        self.assertEqual(p_fake["cost_usd"], 0.0)
        self.assertIs(p_fake["cost_from_provider"], False)
        self.assertEqual(p_fake["resolved_model"], "group/worker")

        # Real provider billing is preserved
        pi_real_cost = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "model": "deepseek-v3",
                "content": [{"type": "text", "text": "OK"}],
                "usage": {
                    "input": 500,
                    "output": 50,
                    "cost": {"total": 0.0015, "totalFromProvider": True},
                },
            },
        })
        p_real = stream_parser.parse_pi_ndjson(pi_real_cost)
        self.assertAlmostEqual(p_real["cost_usd"], 0.0015, places=6)
        self.assertIs(p_real["cost_from_provider"], True)
        self.assertEqual(p_real["resolved_model"], "deepseek-v3")

    def test_opaque_alias_detection_and_persistence(self) -> None:
        # Echoed alias on route_group -> (None, False)
        self.assertEqual(
            stream_parser.resolve_observed_model("group/worker", requested_model="magpie/group/worker", is_route_group=True),
            (None, False),
        )
        # Empty model on route_group -> (None, False)
        self.assertEqual(
            stream_parser.resolve_observed_model(None, requested_model="magpie/group/worker", is_route_group=True),
            (None, False),
        )
        # Bare non-migrated opaque alias -> (None, False)
        self.assertEqual(
            stream_parser.resolve_observed_model("openrouter/auto", requested_model="openrouter/auto", is_route_group=False),
            (None, False),
        )
        # Distinct upstream model -> (real, True)
        self.assertEqual(
            stream_parser.resolve_observed_model("deepseek-v3.2", requested_model="magpie/group/worker", is_route_group=True),
            ("deepseek-v3.2", True),
        )

        # Audit event & routing_scores persist resolved_model_observable=False
        evt = audit.build_run_event(
            scene="research", access="read", backend="pi", model="magpie/group/worker", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False, config_error=False,
            read_only_violation=False, circuit_breaker_tripped=False, error=None, duration_ms=1000,
            turns=1, tool_calls=0, input_tokens=500, output_tokens=50, cache_read_tokens=0,
            cache_write_tokens=0, worker_cost_usd=0.05, returned_text="ok",
            group_id="magpie-worker", resolved_model=None, resolved_model_observable=False,
            cost_from_provider=False,
        )
        self.assertEqual(evt["group_id"], "magpie-worker")
        self.assertIs(evt["resolved_model_observable"], False)
        self.assertIs(evt["cost_from_provider"], False)
        self.assertIsNone(evt["worker_cost_usd"])
        self.assertEqual(evt["cost_status"], "unpriced")

        with tempfile.TemporaryDirectory() as td:
            routing_scores.record_run_outcome(
                evt, target_key="group:pi/magpie-worker", scene="research",
                resolved_model=None, resolved_model_observable=False, state_dir=td,
            )
            rows = routing_scores.list_scores(state_dir=td)
            self.assertEqual(len(rows), 1)
            self.assertIs(rows[0]["resolved_model_observable"], False)

    def test_api_client_resolved_model_reasoning_and_provider_cost(self) -> None:
        oa_resp = {
            "model": "deepseek/deepseek-chat-v3-0324",
            "choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "completion_tokens_details": {"reasoning_tokens": 80},
                "cost": 0.00045,
            },
        }
        p_oa = api_client.parse_api_response("openai", oa_resp, base_url="https://openrouter.ai/api/v1")
        self.assertEqual(p_oa["resolved_model"], "deepseek/deepseek-chat-v3-0324")
        self.assertEqual(p_oa["reasoning_tokens"], 80)
        self.assertAlmostEqual(p_oa["cost_usd"], 0.00045, places=6)
        self.assertIs(p_oa["cost_from_provider"], True)

        gem_resp = {
            "modelVersion": "gemini-2.5-flash-001",
            "candidates": [{"content": {"parts": [{"text": "Yo"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 300, "candidatesTokenCount": 40, "thoughtsTokenCount": 120},
        }
        p_gem = api_client.parse_api_response("gemini", gem_resp, base_url="https://generativelanguage.googleapis.com")
        self.assertEqual(p_gem["resolved_model"], "gemini-2.5-flash-001")
        self.assertEqual(p_gem["reasoning_tokens"], 120)

    def test_grok_headless_mcp_rule_and_config_classification(self) -> None:
        grok_info = backends.BackendInfo("grok", True, "/usr/bin/grok", True, True, True, "grok-4.7-build-fast", None)
        cmd, _, _ = backends.build_backend_command(
            grok_info, access="read", tier="worker", sys_prompt="Base rules", final_prompt="Scan",
            model="grok-4.7-build-fast", thinking="low", session_dir=pathlib.Path("/tmp"), session_id=None,
            allow_read=False, web=False, fff=False, context_files=False, at_files=[],
        )
        rules_idx = cmd.index("--rules") + 1
        self.assertIn("NEVER call external MCP tools", cmd[rules_idx])

        # Low-turn/low-output permission required for MCP tool -> config (headless_mcp_permission_blocked)
        self.assertEqual(
            stream_parser.detect_headless_mcp_block(
                "permission required: codegraph__codegraph_explore", "", turns=1, output_tokens=120
            ),
            "codegraph__codegraph_explore",
        )
        # Non-MCP built-in tool name like `edit` must NOT be misclassified as headless MCP block
        self.assertIsNone(
            stream_parser.detect_headless_mcp_block("permission required: edit", "", turns=1, output_tokens=50)
        )
        self.assertEqual(
            routing_scores.classify_signal({
                "ok": False,
                "outcome": "error",
                "error": "permission required: codegraph__codegraph_explore",
                "turns": 1,
                "worker_tokens": {"output": 120},
            }),
            ("config", "headless_mcp_permission_blocked"),
        )
        # Flagship leak ALWAYS takes precedence over headless MCP / config error!
        self.assertEqual(
            routing_scores.classify_signal({
                "ok": False,
                "config_error": True,
                "headless_mcp_blocked": True,
                "flagship_leak_detected": True,
                "error": "permission required: codegraph__codegraph_explore",
                "turns": 1,
            }),
            ("capability", "flagship_leak"),
        )
        # High-turn / high-output run must NOT be misclassified as headless MCP block
        self.assertIsNone(
            stream_parser.detect_headless_mcp_block(
                "permission required: codegraph__codegraph_explore", "", turns=5, output_tokens=1500
            )
        )
        # Route group requesting `deepseek-chat` and observing `deepseek/deepseek-chat` is observable (NOT alias echo)
        self.assertEqual(
            stream_parser.resolve_observed_model("deepseek/deepseek-chat", requested_model="deepseek-chat", is_route_group=True),
            ("deepseek/deepseek-chat", True),
        )
        # Pi mixed turns (Turn 1 totalFromProvider=False, Turn 2 missing totalFromProvider) -> cost stays 0.0
        pi_mixed = "\n".join([
            json.dumps({"type": "turn_end", "message": {"role": "assistant", "model": "group/worker", "content": [], "usage": {"input": 100, "output": 10, "cost": {"total": 0.02, "totalFromProvider": False}}}}),
            json.dumps({"type": "turn_end", "message": {"role": "assistant", "model": "group/worker", "content": [{"type": "text", "text": "OK"}], "usage": {"input": 100, "output": 10, "cost": {"total": 0.03}}}}),
        ])
        pm = stream_parser.parse_pi_ndjson(pi_mixed)
        self.assertEqual(pm["cost_usd"], 0.0)
        self.assertIs(pm["cost_from_provider"], False)
        res_mcp = runner.OffloadResult(
            ok=False, scene="research", access="read", backend="grok", model="grok-4.7-build-fast",
            thinking="low", text="[HEADLESS_MCP_BLOCKED] aborted", config_error=True,
            headless_mcp_blocked=True, error="headless_mcp_permission_blocked: permission required: codegraph__codegraph_explore",
        )
        self.assertIn("[HEADLESS_MCP_BLOCKED]", res_mcp.format_for_brain(include_receipt=False))


if __name__ == "__main__":
    unittest.main()
