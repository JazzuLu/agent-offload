#!/usr/bin/env python3
"""Unit tests for Issue #163: first-class native Grok Build CLI (`grok`) backend adapter."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import backends  # noqa: E402
import platform_io  # noqa: E402
import stream_parser  # noqa: E402


class TestGrokBackend(unittest.TestCase):
    def test_known_backend_and_flagship_vs_fast_classification(self) -> None:
        self.assertIn("grok", backends.KNOWN_BACKENDS)
        self.assertIn("grok", backends.AUTO_PICK_BACKENDS)
        self.assertEqual(backends.READ_ONLY_GUARD_TIERS.get("grok"), "cli_plan")

        # Bare flagship `grok-4.7` is blocked by default; `grok-4.7-build-fast` is allowed as cheap/fast
        blocked, rule = backends.is_forbidden_model("grok-4.7")
        self.assertTrue(blocked)
        self.assertEqual(rule, "grok-4.7")

        allowed_fast, _ = backends.is_forbidden_model("grok-4.7-build-fast")
        self.assertFalse(allowed_fast)
        self.assertEqual(backends.classify_model("grok-4.7-build-fast"), "fast")

        # Regression (#163 review): adding grok-4.7-build-fast MUST NOT allow flagship*-fast bypasses
        for flagship_fast in ("gpt-5-fast", "claude-opus-fast", "gemini-2.5-pro-fast", "grok-4.7-fast"):
            is_blk, _ = backends.is_forbidden_model(flagship_fast)
            self.assertTrue(is_blk, f"{flagship_fast} must remain forbidden")

    def test_parse_grok_models_extracts_all_bullets(self) -> None:
        sample = (
            "You are logged in with grok.com.\n\n"
            "Default model: grok-4.7\n\n"
            "Available models:\n"
            "  * grok-4.7 (default)\n"
            "  - grok-4.7-build-fast\n"
            "  - grok-4.6\n"
            "  - grok-4.5\n"
        )
        models = backends.parse_grok_models(sample)
        self.assertEqual(models, ["grok-4.7", "grok-4.7-build-fast", "grok-4.6", "grok-4.5"])
        recs = backends.recommend_models(models)
        self.assertEqual(recs["fast"], ["grok-4.7-build-fast"])

    def test_build_backend_command_read_write_fast_resume_web(self) -> None:
        info = backends.BackendInfo(
            name="grok",
            available=True,
            binary="/usr/local/bin/grok",
            supports_runtime_guard=False,
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model="grok-4.7-build-fast",
            default_fast_model="grok-4.7-build-fast",
        )
        # Read-only scene: plan mode + read-only tool allowlist + no-memory + no-subagents + no web
        cmd_r, use_guard, warns = backends.build_backend_command(
            info,
            access="read",
            tier="worker",
            sys_prompt="Static sys",
            final_prompt="Review diff",
            model="grok-4.7-build-fast",
            thinking="low",
            session_dir=pathlib.Path("/tmp/sess"),
            session_id="01a29e58-672f-7751-b8d5-cb4c27c5a25c",
            allow_read=False,
            web=False,
            fff=False,
            context_files=False,
            at_files=[],
        )
        self.assertFalse(use_guard)
        self.assertEqual(warns, [])
        self.assertIn("--permission-mode", cmd_r)
        self.assertEqual(cmd_r[cmd_r.index("--permission-mode") + 1], "plan")
        self.assertIn("--tools", cmd_r)
        self.assertEqual(cmd_r[cmd_r.index("--tools") + 1], "read_file,grep,glob,list_dir")
        self.assertIn("--no-memory", cmd_r)
        self.assertIn("--no-subagents", cmd_r)
        self.assertIn("--disable-web-search", cmd_r)
        self.assertEqual(cmd_r[cmd_r.index("--reasoning-effort") + 1], "low")
        self.assertEqual(cmd_r[cmd_r.index("--resume") + 1], "01a29e58-672f-7751-b8d5-cb4c27c5a25c")
        self.assertEqual(cmd_r[-2:], ["--", "Review diff"])

        # Write scene with web=True: acceptEdits + sandbox enabled + no disable-web-search
        cmd_w, _, _ = backends.build_backend_command(
            info,
            access="write",
            tier="worker",
            sys_prompt="Static sys",
            final_prompt="Fix bug",
            model="grok-4.7-build-fast",
            thinking="medium",
            session_dir=pathlib.Path("/tmp/sess"),
            session_id=None,
            allow_read=False,
            web=True,
            fff=False,
            context_files=False,
            at_files=[],
        )
        self.assertEqual(cmd_w[cmd_w.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(cmd_w[cmd_w.index("--sandbox") + 1], "enabled")
        self.assertNotIn("--disable-web-search", cmd_w)
        self.assertNotIn("--resume", cmd_w)

        # Tool-less fast scene: uses empty `--tools ""` allowlist (blocks built-ins + MCP tools)
        cmd_f, _, _ = backends.build_backend_command(
            info,
            access="read",
            tier="fast",
            sys_prompt="Static fast",
            final_prompt="Extract JSON",
            model="grok-4.7-build-fast",
            thinking="low",
            session_dir=pathlib.Path("/tmp/sess"),
            session_id=None,
            allow_read=False,
            web=False,
            fff=False,
            context_files=False,
            at_files=[],
        )
        self.assertIn("--tools", cmd_f)
        self.assertEqual(cmd_f[cmd_f.index("--tools") + 1], "")
        self.assertNotIn("--disallowed-tools", cmd_f)

    def test_parse_grok_pretty_json_with_trailing_status_and_95pct_kv_hit(self) -> None:
        raw = (
            json.dumps(
                {
                    "text": "- WARM_ELIGIBLE_SCENES",
                    "result": "- WARM_ELIGIBLE_SCENES",
                    "stopReason": "end_turn",
                    "session_id": "01a29e58-672f-7751-b8d5-cb4c27c5a25c",
                    "num_turns": 1,
                    "duration_ms": 6332,
                    "total_cost_usd": 0.01309,
                    "is_error": False,
                    "usage": {
                        "input_tokens": 1370,
                        "cache_read_input_tokens": 27392,
                        "cache_creation_input_tokens": 0,
                        "output_tokens": 469,
                    },
                },
                indent=2,
            )
            + "\nFinishing session…\n"
        )
        parsed = backends.parse_generic_output("grok", raw)
        self.assertEqual(parsed["text"], "- WARM_ELIGIBLE_SCENES")
        self.assertEqual(parsed["turns"], 1)
        self.assertEqual(parsed["duration_ms"], 6332)
        self.assertEqual(parsed["stop_reason"], "end_turn")
        self.assertEqual(parsed["backend_session_id"], "01a29e58-672f-7751-b8d5-cb4c27c5a25c")
        self.assertEqual(parsed["input_tokens"], 1370)
        self.assertEqual(parsed["cache_read_tokens"], 27392)
        self.assertEqual(parsed["output_tokens"], 469)
        self.assertAlmostEqual(parsed["cost_usd"], 0.01309, places=5)
        self.assertIsNone(parsed["error"])
        tot = parsed["input_tokens"] + parsed["cache_read_tokens"] + parsed["cache_write_tokens"]
        self.assertGreaterEqual(100.0 * parsed["cache_read_tokens"] / tot, 95.0)

        # Plain text containing incidental JSON object must NOT lose raw text fallback
        plain_with_json = backends.parse_generic_output("custom", 'Here is config: {"a": 1} done')
        self.assertEqual(plain_with_json["text"], 'Here is config: {"a": 1} done')

        # Secondary trailing JSON object without usage must NOT wipe earlier telemetry
        raw_two = raw + '\n{"text": ""}\n'
        parsed_two = backends.parse_generic_output("grok", raw_two)
        self.assertEqual(parsed_two["text"], "- WARM_ELIGIBLE_SCENES")
        self.assertEqual(parsed_two["cache_read_tokens"], 27392)
        self.assertAlmostEqual(parsed_two["cost_usd"], 0.01309, places=5)

    def test_grok_non_batch_spill_preserves_static_sys_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            info = backends.BackendInfo(
                name="grok", available=True, binary="/usr/local/bin/grok",
                supports_runtime_guard=False, supports_resume=True, supports_json_telemetry=True,
                default_worker_model="grok-4.7-build-fast", default_fast_model="grok-4.7-build-fast",
            )
            with mock.patch.object(platform_io, "is_windows", return_value=False):
                sys_p, final_p, _, sp = stream_parser._prepare_cli_prompt(
                    info,
                    sys_prompt="Static Grok System",
                    final_prompt="y" * 120_000,
                    at_files=[],
                    spill_dir=pathlib.Path(td),
                )
                try:
                    self.assertTrue(sp.spilled)
                    self.assertEqual(sys_p, "Static Grok System")
                    self.assertEqual(final_p, "")
                    self.assertIn(f"@{sp.spill_path}", _)
                    cmd_sp, _, _ = backends.build_backend_command(
                        info, access="read", tier="fast", sys_prompt=sys_p, final_prompt=final_p,
                        model="grok-4.7-build-fast", thinking="low", session_dir=pathlib.Path(td),
                        session_id=None, allow_read=False, web=False, fff=False, context_files=False,
                        at_files=_,
                    )
                    self.assertEqual(cmd_sp[cmd_sp.index("--prompt-file") + 1], str(sp.spill_path))
                    self.assertEqual(cmd_sp[cmd_sp.index("--tools") + 1], "")
                finally:
                    sp.cleanup()


if __name__ == "__main__":
    unittest.main()
