"""Deterministic unit tests for v1.3-2 choice-first setup wizard & role-pool fallback."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import backends  # noqa: E402
import mcp_server  # noqa: E402
import offload  # noqa: E402
import role_pool  # noqa: E402


def _mock_scans() -> list[dict]:
    return [
        {
            "name": "pi",
            "installed": True,
            "auth_status": "ok",
            "models": ["claude-opus-4-5", "gpt-5-mini", "claude-haiku-4-5"],
            "recommendations": backends.recommend_models(
                ["claude-opus-4-5", "gpt-5-mini", "claude-haiku-4-5"]
            ),
        },
        {
            "name": "gemini",
            "installed": True,
            "auth_status": "ok",
            "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
            "recommendations": backends.recommend_models(
                ["gemini-2.5-pro", "gemini-2.5-flash"]
            ),
        },
    ]


class TestV13SetupWizardAndRolePool(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = pathlib.Path(self._tmp.name)
        self.cfg_path = self.tmp_path / "config.json"
        self.state_dir = self.tmp_path / "state"
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "AGENT_OFFLOAD_CONFIG": str(self.cfg_path),
                "AGENT_OFFLOAD_STATE_DIR": str(self.state_dir),
            },
            clear=False,
        )
        self._env_patch.start()
        self._state_patch = mock.patch.object(offload, "STATE_DIR", self.state_dir)
        self._state_patch.start()

    def tearDown(self) -> None:
        self._state_patch.stop()
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_build_setup_choices_and_mcp_structured_choices(self) -> None:
        scans = _mock_scans()
        choices = role_pool.build_setup_choices(scans, ["pi", "gemini"], user_config={})

        self.assertIn("claude-opus-4-5", choices["detected_flagships"])
        self.assertIn("gemini-2.5-pro", choices["detected_flagships"])
        self.assertTrue(choices["brain_reference"]["options"])

        worker_models = [o["model"] for o in choices["worker"]["options"]]
        self.assertNotIn("claude-opus-4-5", worker_models)
        self.assertNotIn("gemini-2.5-pro", worker_models)
        self.assertIn("gpt-5-mini", worker_models)
        self.assertIn("gemini-2.5-flash", worker_models)
        self.assertTrue(choices["fast"]["options"])
        self.assertTrue(choices["review_pool"]["heterogeneous"])

        fake_report = {
            "ready": True,
            "config_path": str(self.cfg_path),
            "written": False,
            "written_path": None,
            "write_skipped_reason": None,
            "default_backend": "pi",
            "installed_backends": ["pi", "gemini"],
            "ready_backends": ["pi", "gemini"],
            "needs_manual_bind": [],
            "flagship_only_backends": [],
            "warnings": [],
            "scans": scans,
            "proposed_config": {},
            "smoke": None,
            "mcp_snippets": {"antigravity": "{}", "claude_code": "{}", "codex": "{}"},
            "choices": choices,
        }
        with mock.patch.object(mcp_server, "run_setup", return_value=fake_report) as m_setup:
            res = mcp_server._handle_tool_call(
                "offload_setup",
                {
                    "write": False,
                    "brain_model": "claude-opus-4-5",
                    "worker_pool": ["pi:gpt-5-mini", "gemini:gemini-2.5-flash"],
                    "fast_pool": ["gemini:gemini-2.5-flash"],
                    "review_pool": ["pi:gpt-5-mini", "gemini:gemini-2.5-flash"],
                    "include_choices": True,
                },
                progress_token=None,
            )
            m_setup.assert_called_once()
            _, kwargs = m_setup.call_args
            self.assertEqual(kwargs["brain_model"], "claude-opus-4-5")
            self.assertEqual(kwargs["worker_pool"], ["pi:gpt-5-mini", "gemini:gemini-2.5-flash"])

        text = res["content"][0]["text"]
        self.assertIn("### Structured Choices", text)
        after_header = text.split("### Structured Choices", 1)[1]
        json_part = after_header.split("```json\n", 1)[1].split("\n```", 1)[0]
        parsed = json.loads(json_part)
        self.assertIn("brain_reference", parsed)
        self.assertIn("worker", parsed)
        self.assertTrue(parsed["review_pool"]["heterogeneous"])

    def test_interactive_wizard_writes_role_pool_and_backward_compat_backends(self) -> None:
        scans = _mock_scans()
        choices = role_pool.build_setup_choices(scans, ["pi", "gemini"], user_config={})
        report = {"choices": choices, "proposed_config": {}, "written": False}

        # Enter for brain ref, "1,2" for worker pool, Enter for fast pool, "0" to skip review pool
        answers = iter(["", "1,2", "", "0"])
        out_lines: list[str] = []
        updated = role_pool.run_interactive_setup_wizard(
            report,
            write=True,
            input_fn=lambda _p: next(answers),
            output_fn=out_lines.append,
        )
        self.assertTrue(updated["written"])
        self.assertTrue(self.cfg_path.exists())

        saved = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertTrue(saved.get("reference_brain_model"))
        self.assertIn("claude-opus-4-5", saved.get("forbidden_models", []))
        self.assertEqual(len(saved["role_pool"]["worker"]), 2)
        self.assertGreaterEqual(len(saved["role_pool"]["fast"]), 1)
        self.assertNotIn("review_pool", saved["role_pool"])

        primary_worker = saved["role_pool"]["worker"][0]
        self.assertEqual(saved["default_backend"], primary_worker["backend"])
        self.assertEqual(
            saved["backends"][primary_worker["backend"]]["worker_model"],
            primary_worker["model"],
        )

    def test_outage_only_fallback_tags_footer_audit_and_stats(self) -> None:
        cfg = {
            "default_backend": "pi",
            "backends": {
                "pi": {"worker_model": "cheap-a"},
                "gemini": {"worker_model": "cheap-b"},
            },
            "role_pool": {
                "worker": [
                    {"backend": "pi", "model": "cheap-a"},
                    {"backend": "gemini", "model": "cheap-b"},
                ]
            },
        }
        backends.save_user_config(cfg)

        outage_cases = [
            ("http_429", lambda: offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="HTTP 429 rate limit exceeded")),
            ("http_5xx", lambda: offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="503 service unavailable")),
            ("quota_exhausted", lambda: offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="insufficient_quota on provider")),
            ("cli_missing", "raise_missing"),
        ]

        for expected_reason, primary_behavior in outage_cases:
            with self.subTest(reason=expected_reason):
                calls: list[tuple[str | None, str | None]] = []

                def fake_impl(prompt, **kwargs):
                    calls.append((kwargs.get("backend"), kwargs.get("model")))
                    if len(calls) == 1:
                        if primary_behavior == "raise_missing":
                            raise RuntimeError("pi not found on PATH")
                        return primary_behavior()
                    return offload.OffloadResult(
                        ok=True,
                        scene="research",
                        access="read",
                        backend="gemini",
                        model="cheap-b",
                        thinking="medium",
                        text="backup ok",
                        input_tokens=1000,
                        output_tokens=100,
                    )

                with mock.patch.object(offload, "_run_offload_impl", side_effect=fake_impl):
                    res = offload.run_offload("ping", scene="research", cwd=str(self.tmp_path))

                self.assertTrue(res.ok)
                self.assertEqual(len(calls), 2)
                self.assertEqual(res.fallback_from, "pi:cheap-a")
                self.assertEqual(res.fallback_to, "gemini:cheap-b")
                self.assertEqual(res.fallback_reason, expected_reason)
                self.assertIn("[FALLBACK: pi:cheap-a -> gemini:cheap-b]", res.format_for_brain())

        audit_path = audit.resolve_audit_path(self.state_dir)
        raw_lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(raw_lines), len(outage_cases))
        for ev in raw_lines:
            self.assertEqual(ev["fallback_from"], "pi:cheap-a")
            self.assertEqual(ev["fallback_to"], "gemini:cheap-b")
            self.assertEqual(ev["fallback_tag"], "[FALLBACK: pi:cheap-a -> gemini:cheap-b]")

        summary = audit.compute_stats(audit_path, window="all")
        self.assertEqual(summary["fallback_runs"], len(outage_cases))
        report_md = audit.format_stats_report(summary)
        self.assertIn(f"fallback={len(outage_cases)}", report_md)

    def test_strict_non_fallback_on_timeout_task_fail_guardrail_and_flagship(self) -> None:
        cfg = {
            "default_backend": "pi",
            "backends": {
                "pi": {"worker_model": "cheap-a"},
                "gemini": {"worker_model": "cheap-b"},
            },
            "role_pool": {
                "worker": [
                    {"backend": "pi", "model": "cheap-a"},
                    {"backend": "gemini", "model": "cheap-b"},
                    {"backend": "pi", "model": "claude-opus-4-5"},  # flagship must be stripped!
                ]
            },
        }
        backends.save_user_config(cfg)

        # Flagship entry is never allowed in safe pool
        safe_pool = role_pool.get_role_pool("worker", cfg)
        self.assertEqual([e["model"] for e in safe_pool], ["cheap-a", "cheap-b"])

        # apply_role_pool_to_config also strips flagship even when cfg had no forbidden_models yet
        fresh_cfg = role_pool.apply_role_pool_to_config(
            {},
            worker_pool=["pi:cheap-a", "pi:claude-opus-4-5", "gemini:cheap-b"],
        )
        self.assertEqual(
            [e["model"] for e in fresh_cfg["role_pool"]["worker"]],
            ["cheap-a", "cheap-b"],
        )

        non_outage_results = [
            ("timeout", offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="timed out after 150s", timed_out=True)),
            ("task_fail", offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="tests failed with exit code 1")),
            ("ro_violation", offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="read-only violation", read_only_violation=True)),
            ("breaker", offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="circuit breaker", circuit_breaker_tripped=True)),
            ("auth_401", offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="HTTP 401 unauthorized", config_error=True)),
        ]
        for label, failed_res in non_outage_results:
            with self.subTest(case=label):
                calls = []

                def fake_impl(prompt, **kwargs):
                    calls.append((kwargs.get("backend"), kwargs.get("model")))
                    return failed_res

                with mock.patch.object(offload, "_run_offload_impl", side_effect=fake_impl):
                    res = offload.run_offload("ping", scene="research", cwd=str(self.tmp_path))

                self.assertEqual(len(calls), 1, f"{label} must NOT trigger fallback")
                self.assertIsNone(res.fallback_from)
                self.assertIsNone(res.fallback_to)

    def test_backward_compat_old_config_without_role_pool(self) -> None:
        cfg = {
            "default_backend": "pi",
            "backends": {"pi": {"worker_model": "cheap-a", "fast_model": "fast-a"}},
        }
        backends.save_user_config(cfg)
        calls = []

        def fake_impl(prompt, **kwargs):
            calls.append((kwargs.get("backend"), kwargs.get("model")))
            return offload.OffloadResult(
                ok=True,
                scene="research",
                access="read",
                backend="pi",
                model="cheap-a",
                thinking="medium",
                text="ok",
            )

        with mock.patch.object(offload, "_run_offload_impl", side_effect=fake_impl):
            res = offload.run_offload("hello", scene="research", cwd=str(self.tmp_path))

        self.assertTrue(res.ok)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(res.fallback_from)
        self.assertNotIn("[FALLBACK:", res.format_for_brain())


if __name__ == "__main__":
    unittest.main()
