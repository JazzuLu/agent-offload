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
import job_store  # noqa: E402
import runner  # noqa: E402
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
        self._state_patch = mock.patch.object(job_store, "STATE_DIR", self.state_dir)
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
        # v1.6.0 (#27): offload_setup is CLI-only (`offload.py setup`), cleanly removed from 3-tool MCP
        res_removed = mcp_server._handle_tool_call("offload_setup", {"write": False}, progress_token=None)
        self.assertTrue(res_removed["isError"])
        self.assertIn("Unknown tool", res_removed["content"][0]["text"])
        # Choices payload & report still generated cleanly via runner.format_setup_report
        report_txt = offload.format_setup_report(fake_report)
        self.assertIn("pi", report_txt)
        parsed = fake_report["choices"]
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
            # Isolate outage fallback assertions across sequential subTests from default cooldown skipping.
            "fallback": {"outage_cooldown_sec": 0},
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

                with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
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

    def test_three_candidate_fallback_accumulates_exact_cost_and_tokens_without_double_count(self) -> None:
        cfg = {
            "default_backend": "pi",
            "backends": {
                "pi": {"worker_model": "cheap-a"},
                "gemini": {"worker_model": "cheap-b"},
                "opencode": {"worker_model": "cheap-c"},
            },
            "role_pool": {
                "worker": [
                    {"backend": "pi", "model": "cheap-a"},
                    {"backend": "gemini", "model": "cheap-b"},
                    {"backend": "opencode", "model": "cheap-c"},
                ]
            },
        }
        backends.save_user_config(cfg)

        attempt = {"n": 0}

        def fake_impl(prompt, **kwargs):
            attempt["n"] += 1
            n = attempt["n"]
            if n < 3:
                return offload.OffloadResult(
                    ok=False,
                    scene="research",
                    access="read",
                    backend=kwargs.get("backend") or "pi",
                    model=kwargs.get("model") or "m",
                    thinking="medium",
                    text="",
                    error="HTTP 503 service unavailable",
                    cost_usd=0.10,
                    input_tokens=1000,
                    output_tokens=100,
                    cache_read_tokens=500,
                    cache_write_tokens=50,
                )
            return offload.OffloadResult(
                ok=True,
                scene="research",
                access="read",
                backend="opencode",
                model="cheap-c",
                thinking="medium",
                text="third ok",
                cost_usd=0.10,
                input_tokens=1000,
                output_tokens=100,
                cache_read_tokens=500,
                cache_write_tokens=50,
            )

        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
            res = offload.run_offload("ping", scene="research", cwd=str(self.tmp_path))

        self.assertTrue(res.ok)
        self.assertEqual(attempt["n"], 3)
        # Exact linear sum across 3 attempts (NOT 0.40 / 4000 quadratic double-count!)
        self.assertAlmostEqual(res.cost_usd, 0.30, places=6)
        self.assertEqual(res.input_tokens, 3000)
        self.assertEqual(res.output_tokens, 300)
        self.assertEqual(res.cache_read_tokens, 1500)
        self.assertEqual(res.cache_write_tokens, 150)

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
            ("timeout", offload.OffloadResult(ok=False, scene="research", access="read", backend="pi", model="cheap-a", thinking="medium", text="", error="timed out after 150s", timed_out=True, turns=2, input_tokens=500)),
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

                with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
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

        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
            res = offload.run_offload("hello", scene="research", cwd=str(self.tmp_path))

        self.assertTrue(res.ok)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(res.fallback_from)
        self.assertNotIn("[FALLBACK:", res.format_for_brain())

    def test_write_scene_never_falls_back_and_text_429_ignored(self) -> None:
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
            # Isolate multi-step fallback assertions from default outage cooldown skipping.
            "fallback": {"outage_cooldown_sec": 0},
        }
        backends.save_user_config(cfg)

        # 1. Write scene (`exec`) with "429" in test output or even outage error must NEVER re-run backup writer
        write_calls = []

        def fake_write_impl(prompt, **kwargs):
            write_calls.append((kwargs.get("backend"), kwargs.get("model")))
            return offload.OffloadResult(
                ok=False,
                scene="exec",
                access="write",
                backend="pi",
                model="cheap-a",
                thinking="high",
                text="FAILED test_rate_limit: expected 429 got 200",
                error="HTTP 429 rate limit exceeded",
            )

        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_write_impl):
            res_w = offload.run_offload("fix bug", scene="exec", cwd=str(self.tmp_path))
        self.assertFalse(res_w.ok)
        self.assertEqual(len(write_calls), 1)
        self.assertIsNone(res_w.fallback_from)

        # 2. Read scene with bare "429" / "quota" in worker text (not res.error) must NOT trigger fallback
        read_calls = []

        def fake_read_text_429(prompt, **kwargs):
            read_calls.append((kwargs.get("backend"), kwargs.get("model")))
            return offload.OffloadResult(
                ok=False,
                scene="research",
                access="read",
                backend="pi",
                model="cheap-a",
                thinking="medium",
                text="Found 429 lines referencing quota and billing in tests",
                error="task_failed",
            )

        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_read_text_429):
            res_r = offload.run_offload("inspect", scene="research", cwd=str(self.tmp_path))
        self.assertEqual(len(read_calls), 1)
        self.assertIsNone(res_r.fallback_from)

        # 3. Read scene outage fallback preserves cumulative cost and skips duplicate round check
        skip_round_flags: list[bool] = []

        def fake_outage_then_ok(prompt, **kwargs):
            skip_round_flags.append(bool(kwargs.get("_skip_round_check")))
            if len(skip_round_flags) == 1:
                return offload.OffloadResult(
                    ok=False,
                    scene="review-diff",
                    access="read",
                    backend="pi",
                    model="cheap-a",
                    thinking="medium",
                    text="",
                    error="503 service unavailable",
                    cost_usd=0.002,
                    input_tokens=500,
                    output_tokens=50,
                )
            return offload.OffloadResult(
                ok=True,
                scene="review-diff",
                access="read",
                backend="gemini",
                model="cheap-b",
                thinking="medium",
                text="PASS",
                cost_usd=0.005,
                input_tokens=1000,
                output_tokens=100,
            )

        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_outage_then_ok):
            res_fb = offload.run_offload("review", scene="review-diff", cwd=str(self.tmp_path))
        self.assertTrue(res_fb.ok)
        self.assertEqual(skip_round_flags, [False, True])
        self.assertAlmostEqual(res_fb.cost_usd, 0.007, places=6)
        self.assertEqual(res_fb.input_tokens, 1500)

    def test_catalog_brain_models_synchronized_with_forbidden_matcher(self) -> None:
        self.assertTrue(backends.is_forbidden_model("claude-sonnet-4-5")[0])
        self.assertTrue(backends.is_forbidden_model("anthropic/claude-sonnet-4-5")[0])
        self.assertTrue(backends.is_forbidden_model("gpt-5")[0])
        self.assertTrue(backends.is_forbidden_model("openai/gpt-5")[0])
        self.assertTrue(backends.is_forbidden_model("gpt-5-2026-01-01")[0])
        # Cheap variants must remain allowed!
        self.assertFalse(backends.is_forbidden_model("gpt-5-mini")[0])
        self.assertFalse(backends.is_forbidden_model("openai/gpt-5-nano")[0])
        self.assertFalse(backends.is_forbidden_model("gemini-2.5-flash")[0])

    def test_role_for_scene_ssot_and_review_pool_routing(self) -> None:
        cfg_with_review = {
            "role_pool": {
                "worker": ["gemini:gemini-2.5-flash"],
                "fast": ["gemini:gemini-2.5-flash-lite"],
                "review_pool": ["grok:grok-4.7-build-fast"],
            }
        }
        self.assertEqual(role_pool.role_for_scene("fast", cfg_with_review), "fast")
        self.assertEqual(role_pool.role_for_scene("  FAST ", cfg_with_review), "fast")
        for rscene in ("review-diff", "check-plan", "independent-plan"):
            self.assertEqual(role_pool.role_for_scene(rscene, cfg_with_review), "review_pool")
            self.assertEqual(role_pool.role_for_scene(rscene, {"role_pool": {"worker": ["gemini:gemini-2.5-flash"]}}), "worker")
            self.assertEqual(role_pool.role_for_scene(rscene, {"role_pool": {"review_pool": []}}), "worker")
        self.assertEqual(role_pool.role_for_scene("research", cfg_with_review), "worker")
        self.assertEqual(role_pool.role_for_scene(None, cfg_with_review), "worker")

        # End-to-end runner.run_offload picks review_pool for review-diff when configured.
        runner.save_user_config(cfg_with_review)
        seen_models: list[tuple[str | None, str | None]] = []

        def fake_impl(prompt: str, *, backend: str | None = None, model: str | None = None, **kwargs: object) -> offload.OffloadResult:
            seen_models.append((backend, model))
            return offload.OffloadResult(ok=True, scene="review-diff", access="read", backend=str(backend), model=str(model), thinking="medium", text="PASS")

        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
            res = offload.run_offload("review", scene="review-diff", cwd=str(self.tmp_path))
        self.assertTrue(res.ok)
        self.assertEqual(seen_models, [("grok", "grok-4.7-build-fast")])

        # Explicit --backend absent from review_pool falls back to worker pool.
        cfg_split = {
            "role_pool": {
                "worker": ["pi:m1", "pi:m2"],
                "review_pool": ["grok:grok-4.7-build-fast"],
            }
        }
        runner.save_user_config(cfg_split)
        seen_models.clear()
        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
            res_pi = offload.run_offload("review", scene="review-diff", backend="pi", cwd=str(self.tmp_path))
        self.assertTrue(res_pi.ok)
        self.assertEqual(seen_models, [("pi", "m1")])

        # Explicit _route_group_def copies group_id/capability_band/base_url onto OffloadResult.
        rg_def = {
            "kind": "route_group",
            "group_id": "g1",
            "backend": "pi",
            "model": "magpie/group/worker",
            "capability_band": "exec",
            "base_url": "https://proxy.example/v1",
        }
        with mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl):
            res_rg = offload.run_offload(
                "review",
                scene="review-diff",
                backend="pi",
                model="magpie/group/worker",
                cwd=str(self.tmp_path),
                _route_group_def=rg_def,
            )
        self.assertEqual(res_rg.group_id, "g1")
        self.assertEqual(res_rg.capability_band, "exec")
        self.assertEqual(res_rg.base_url, "https://proxy.example/v1")

    def test_audit_fallback_readiness_audits_present_review_pool(self) -> None:
        base = {
            "role_pool": {
                "worker": ["gemini:gemini-2.5-flash", "grok:grok-4.7-build-fast"],
                "fast": ["gemini:gemini-2.5-flash-lite", "grok:grok-4.7-build-fast"],
            }
        }
        warns_absent = role_pool.audit_fallback_readiness(base)
        self.assertFalse(any(w["target"] == "role_pool.review_pool" for w in warns_absent))

        with_spof_review = {
            "role_pool": {
                **base["role_pool"],
                "review_pool": ["grok:grok-4.7-build-fast"],
            }
        }
        warns_spof = role_pool.audit_fallback_readiness(with_spof_review)
        self.assertTrue(any(w["target"] == "role_pool.review_pool" and w["code"] == "fallback_spof" for w in warns_spof))


if __name__ == "__main__":
    unittest.main()
