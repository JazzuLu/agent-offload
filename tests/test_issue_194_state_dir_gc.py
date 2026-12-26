#!/usr/bin/env python3
"""Regression tests for Issue #194: state_dir isolation on touch_last_offload_marker & stale state file GC."""

from __future__ import annotations

import os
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
import platform_io  # noqa: E402
import runner  # noqa: E402


class TestIssue194StateDirAndGC(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self.state_dir = self.root / "isolated_state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.repo_dir = self.root / "repo"
        self.repo_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_runner_passes_job_store_state_dir_to_touch_last_offload_marker(self) -> None:
        default_state_dir = self.root / "real_user_state"
        default_state_dir.mkdir(parents=True, exist_ok=True)

        def fake_impl(prompt, **kwargs):
            return runner.OffloadResult(
                ok=True,
                scene="research",
                access="read",
                backend="pi",
                model="cheap-a",
                thinking="high",
                text="ok",
                duration_ms=500,
                turns=1,
            )

        with (
            mock.patch.dict(os.environ, {"AGENT_OFFLOAD_STATE_DIR": str(default_state_dir)}),
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl),
            mock.patch.object(runner, "load_user_config", return_value={}),
            mock.patch.object(runner, "_record_audit_safe"),
            mock.patch.object(runner, "_record_budget_safe"),
            mock.patch("routing_scores.fold_and_record_result"),
        ):
            runner.run_offload("inspect", scene="research", cwd=str(self.repo_dir))

        isolated_markers = list(self.state_dir.glob("last_offload_*.ts"))
        leaked_markers = list(default_state_dir.glob("last_offload_*.ts"))
        self.assertEqual(len(isolated_markers), 1)
        self.assertEqual(len(leaked_markers), 0)

    def test_prune_stale_state_files_removes_only_expired_markers_and_guards(self) -> None:
        now = time.time()
        old_ts = now - (15 * 86400)
        fresh_ts = now - (2 * 86400)

        stale_marker = self.state_dir / "last_offload_deadbeef00000001.ts"
        fresh_marker = self.state_dir / "last_offload_deadbeef00000002.ts"
        stale_guard = self.state_dir / "guard_old_session.json"
        fresh_guard = self.state_dir / "guard_active_session.json"
        unrelated_old = self.state_dir / "routing_scores.json"

        for p in (stale_marker, fresh_marker, stale_guard, fresh_guard, unrelated_old):
            p.write_text("{}", encoding="utf-8")

        os.utime(stale_marker, (old_ts, old_ts))
        os.utime(stale_guard, (old_ts, old_ts))
        os.utime(unrelated_old, (old_ts, old_ts))
        os.utime(fresh_marker, (fresh_ts, fresh_ts))
        os.utime(fresh_guard, (fresh_ts, fresh_ts))

        removed = platform_io.prune_stale_state_files(
            self.state_dir,
            max_age_sec=14 * 86400,
            now=now,
            min_interval_sec=0,
        )
        self.assertEqual(removed, 2)
        self.assertFalse(stale_marker.exists())
        self.assertFalse(stale_guard.exists())
        self.assertTrue(fresh_marker.exists())
        self.assertTrue(fresh_guard.exists())
        self.assertTrue(unrelated_old.exists())

    def test_prune_stale_state_files_keeps_the_user_guard_policy(self) -> None:
        now = time.time()
        old_ts = now - (30 * 86400)
        policy = self.state_dir / "guard_policy.json"
        stale_guard = self.state_dir / "guard_policy_session.json"
        for p in (policy, stale_guard):
            p.write_text("{}", encoding="utf-8")
            os.utime(p, (old_ts, old_ts))

        removed = platform_io.prune_stale_state_files(self.state_dir, now=now, min_interval_sec=0)
        self.assertEqual(removed, 1)
        self.assertTrue(policy.exists())
        self.assertFalse(stale_guard.exists())

    def test_touch_last_offload_marker_triggers_lazy_gc(self) -> None:
        now = time.time()
        old_ts = now - (20 * 86400)
        stale_guard = self.state_dir / "guard_stale_123.json"
        stale_guard.write_text("{}", encoding="utf-8")
        os.utime(stale_guard, (old_ts, old_ts))

        # Ensure throttle cache doesn't skip our fresh temp dir
        marker = platform_io.touch_last_offload_marker(cwd=self.repo_dir, state_dir=self.state_dir)
        self.assertIsNotNone(marker)
        assert marker is not None
        self.assertTrue(marker.exists())
        self.assertFalse(stale_guard.exists())


if __name__ == "__main__":
    unittest.main()
