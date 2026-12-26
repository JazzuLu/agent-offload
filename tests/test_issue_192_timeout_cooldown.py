#!/usr/bin/env python3
"""Regression tests for Issue #192: SceneSpec.default_timeout & default outage cooldown."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import job_store  # noqa: E402
import routing_scores  # noqa: E402
import runner  # noqa: E402
import scenes  # noqa: E402


class TestIssue192TimeoutAndCooldown(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._tmp.name) / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scene_spec_default_timeout_field_and_frontmatter(self) -> None:
        spec = scenes.get_scene("research")
        self.assertIsNone(spec.default_timeout)
        self.assertEqual(runner._resolve_scene_default_timeout(spec), runner.DEFAULT_TIMEOUTS["read"])

        fast_spec = scenes.get_scene("fast")
        self.assertIsNone(fast_spec.default_timeout)
        self.assertEqual(runner._resolve_scene_default_timeout(fast_spec), runner.DEFAULT_TIMEOUTS["fast"])

        custom_md = pathlib.Path(self._tmp.name) / "custom_to.md"
        custom_md.write_text(
            "---\nname: custom-to\naccess: read\ntier: worker\ndefault_timeout: 210\n---\nPrompt body\n",
            encoding="utf-8",
        )
        loaded = scenes._load_scene_file(custom_md)
        self.assertEqual(loaded.default_timeout, 210)
        self.assertEqual(runner._resolve_scene_default_timeout(loaded), 210)

    def test_should_respect_cooldown_defaults_true_and_honors_opt_out(self) -> None:
        self.assertTrue(runner._should_respect_cooldown({}))
        self.assertTrue(runner._should_respect_cooldown({"default_backend": "pi"}))
        self.assertTrue(runner._should_respect_cooldown({"fallback": {}}))
        self.assertTrue(runner._should_respect_cooldown({"fallback": {"outage_cooldown_sec": 120}}))
        self.assertFalse(runner._should_respect_cooldown({"fallback": {"outage_cooldown_sec": 0}}))
        self.assertFalse(runner._should_respect_cooldown({"fallback": {"respect_cooldown": False}}))

    def test_run_offload_logs_actual_scene_timeout_sec_not_180(self) -> None:
        recorded_evts: list[dict] = []

        def fake_impl(prompt, **kwargs):
            return runner.OffloadResult(
                ok=True,
                scene=kwargs.get("scene", "research"),
                access="read",
                backend="pi",
                model="cheap-a",
                thinking="high",
                text="ok",
                duration_ms=1200,
                turns=1,
            )

        with (
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl),
            mock.patch.object(runner, "load_user_config", return_value={}),
            mock.patch.object(runner, "_record_audit_safe", side_effect=lambda e: recorded_evts.append(dict(e))),
            mock.patch.object(runner, "_record_budget_safe"),
            mock.patch("platform_io.touch_last_offload_marker"),
            mock.patch("routing_scores.fold_and_record_result"),
        ):
            runner.run_offload("inspect repo", scene="research", cwd=self._tmp.name)
            runner.run_offload("summarize", scene="fast", cwd=self._tmp.name)
            runner.run_offload("override", scene="research", cwd=self._tmp.name, timeout=95)

        self.assertEqual(len(recorded_evts), 3)
        self.assertEqual(recorded_evts[0]["scene_timeout_sec"], runner.DEFAULT_TIMEOUTS["read"])
        self.assertNotEqual(recorded_evts[0]["scene_timeout_sec"], 180)
        self.assertEqual(recorded_evts[1]["scene_timeout_sec"], runner.DEFAULT_TIMEOUTS["fast"])
        self.assertEqual(recorded_evts[2]["scene_timeout_sec"], 95)

    def test_run_offload_respects_cooldown_without_fallback_config_block(self) -> None:
        now = time.time()
        primary_tk = routing_scores.make_target_key("pi", "cheap-a")
        # Record an outage so primary_tk enters cooldown
        routing_scores.record_run_outcome(
            {"ok": False, "outcome": "http_5xx", "error": "503 upstream"},
            target_key=primary_tk,
            scene="research",
            state_dir=self.state_dir,
            now=now,
        )
        in_cd, _, _ = routing_scores.is_in_cooldown(primary_tk, state_dir=self.state_dir, now=now + 5)
        self.assertTrue(in_cd)

        dispatched: list[tuple[str, str]] = []

        def fake_impl(prompt, **kwargs):
            dispatched.append((str(kwargs.get("backend")), str(kwargs.get("model"))))
            return runner.OffloadResult(
                ok=True,
                scene="research",
                access="read",
                backend=str(kwargs.get("backend")),
                model=str(kwargs.get("model")),
                thinking="high",
                text="ok",
                duration_ms=500,
                turns=1,
            )

        cfg_no_fallback = {
            "default_backend": "pi",
            "role_pool": {
                "worker": ["pi:cheap-a", "opencode:cheap-b"],
            },
        }
        cfg_disabled_cooldown = {
            "default_backend": "pi",
            "role_pool": {
                "worker": ["pi:cheap-a", "opencode:cheap-b"],
            },
            "fallback": {"outage_cooldown_sec": 0},
        }

        with (
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl),
            mock.patch.object(runner, "_record_audit_safe"),
            mock.patch.object(runner, "_record_budget_safe"),
            mock.patch("platform_io.touch_last_offload_marker"),
            mock.patch("routing_scores.fold_and_record_result"),
        ):
            with mock.patch.object(runner, "load_user_config", return_value=cfg_no_fallback):
                runner.run_offload("inspect", scene="research", cwd=self._tmp.name)
            with mock.patch.object(runner, "load_user_config", return_value=cfg_disabled_cooldown):
                runner.run_offload("inspect", scene="research", cwd=self._tmp.name)

        self.assertEqual(dispatched[0], ("opencode", "cheap-b"))
        self.assertEqual(dispatched[1], ("pi", "cheap-a"))


if __name__ == "__main__":
    unittest.main()
