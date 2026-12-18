#!/usr/bin/env python3
"""Unit tests for #131: Decayed Beta Posterior scoring engine, rework folding, feedback & robustness."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import routing_scores  # noqa: E402


class TestBetaPosteriorAndInvariants(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._td.name) / "state"
        self.state_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_25pct_stall_worker_never_reaches_trusted(self) -> None:
        """C4 proof: a worker that stalls 1 run in 4 MUST converge near 60 (Standard), NEVER Trusted (>=80)."""
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        t0 = 1_765_000_000.0
        for i in range(40):
            if i % 4 == 3:
                evt = {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 5}
            else:
                evt = {"ok": True, "outcome": "ok", "turns": 3}
            routing_scores.record_run_outcome(
                evt, target_key=tk, scene="exec", capability_band="exec", state_dir=self.state_dir, now=t0 + i * 60
            )
        sc = routing_scores.get_score(tk, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 40 * 60)
        self.assertLess(sc["score"], 70.0)
        self.assertEqual(sc["band"], "standard")
        self.assertGreaterEqual(sc["n_eff"], 5.0)

    def test_clean_worker_reaches_trusted_only_after_confidence_gate(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        t0 = 1_765_000_000.0
        # 4 ok runs -> n_eff=4 < 5 -> stays standard
        for i in range(4):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk,
                scene="exec",
                gray=True,
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        sc4 = routing_scores.get_score(tk, "exec", gray=True, capability_band="exec", state_dir=self.state_dir, now=t0 + 50)
        self.assertEqual(sc4["band"], "standard")
        # 2 more ok runs (6 total) comfortably clear n_eff>=5 and score>=80 -> trusted
        for i in (5, 6):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk,
                scene="exec",
                gray=True,
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        sc5 = routing_scores.get_score(tk, "exec", gray=True, capability_band="exec", state_dir=self.state_dir, now=t0 + 70)
        self.assertGreaterEqual(sc5["score"], 80.0)
        self.assertEqual(sc5["band"], "trusted")
        # Standard bucket remains completely isolated from exec@gray
        sc_std = routing_scores.get_score(tk, "exec", gray=False, capability_band="exec", state_dir=self.state_dir, now=t0 + 70)
        self.assertTrue(sc_std["cold_start"])

    def test_review_scenes_anti_rubber_stamp_and_host_native_excluded(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        t0 = 1_765_000_000.0
        for i in range(10):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk,
                scene="review-diff",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        sc = routing_scores.get_score(tk, "review-diff", capability_band="exec", state_dir=self.state_dir, now=t0 + 120)
        # Never earns automatic +alpha on ok -> n_eff stays 0 and score stays at prior
        self.assertEqual(sc["n_eff"], 0.0)
        self.assertEqual(sc["band"], "standard")

        # Host-native dispatch events are completely ignored
        res_nat = routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "execution_mode": "host_native"},
            target_key="native:cursor/fast",
            scene="research",
            state_dir=self.state_dir,
            now=t0,
        )
        self.assertEqual(res_nat["category"], "neutral")
        self.assertFalse(res_nat["updated"])

    def test_outage_config_and_escalation_do_not_penalize_capability(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        t0 = 1_765_000_000.0
        # 429 outage -> availability + cooldown, zero capability penalty
        r429 = routing_scores.record_run_outcome(
            {"ok": False, "outcome": "failed", "error": "HTTP 429 rate_limit", "turns": 0},
            target_key=tk,
            scene="exec",
            state_dir=self.state_dir,
            now=t0,
        )
        self.assertEqual(r429["category"], "availability")
        in_cd, rem, reason = routing_scores.is_in_cooldown(tk, state_dir=self.state_dir, now=t0 + 10)
        self.assertTrue(in_cd)
        self.assertEqual(reason, "http_429")
        self.assertGreater(rem, 0)
        # Honest escalation & context overflow -> neutral
        self.assertEqual(routing_scores.classify_signal({"needs_brain_decision": True, "outcome": "escalated"})[0], "neutral")
        self.assertEqual(routing_scores.classify_signal({"ok": False, "error": "context_length_exceeded"})[0], "neutral")
        # Config/auth error -> config (neither capability nor outages)
        self.assertEqual(routing_scores.classify_signal({"config_error": True, "error": "HTTP 401 unauthorized"})[0], "config")
        sc = routing_scores.get_score(tk, "exec", state_dir=self.state_dir, now=t0 + 10)
        self.assertTrue(sc["cold_start"])

    def test_14_day_decay_clock_skew_corrupt_quarantine_and_forward_compat(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        t0 = 1_765_000_000.0
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
                target_key=tk,
                scene="exec",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        sc_now = routing_scores.get_score(tk, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 100)
        self.assertEqual(sc_now["band"], "degraded")

        # Pure read with backward clock skew clamps elapsed_days=0 without crashing or writing
        p = routing_scores.scores_path(self.state_dir)
        mtime_before = p.stat().st_mtime_ns
        sc_skew = routing_scores.get_score(tk, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 - 5000)
        self.assertAlmostEqual(sc_skew["score"], sc_now["score"], places=2)
        self.assertEqual(p.stat().st_mtime_ns, mtime_before)

        # After 28 days (2 half-lives), score decays strongly back toward prior 72
        sc_later = routing_scores.get_score(
            tk, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 28 * 86400
        )
        self.assertGreater(sc_later["score"], sc_now["score"] + 15.0)

        # Corrupt quarantine on write
        p.write_text("{corrupt-json", encoding="utf-8")
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1}, target_key=tk, scene="exec", state_dir=self.state_dir, now=t0 + 200
        )
        corrupt_files = list(self.state_dir.glob("routing_scores.json.corrupt-*"))
        self.assertEqual(len(corrupt_files), 1)

        # Forward-compat: schema_version > 1 forces read-only neutral mode (never overwrites!)
        future_raw = json.dumps({"schema_version": 99, "entries": {"x": {}}})
        p.write_text(future_raw, encoding="utf-8")
        res_fw = routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1}, target_key=tk, scene="exec", state_dir=self.state_dir, now=t0 + 300
        )
        self.assertEqual(res_fw["reason"], "forward_compat_readonly")
        self.assertEqual(p.read_text(encoding="utf-8"), future_raw)

    def test_lockless_rework_folding_worktree_and_multi_run_exclusions(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        t0 = 1_765_000_000.0
        # Worktree run must be excluded from auto-rework
        routing_scores.record_exec_files("r-wt", tk, "/repo", ["a.py"], is_worktree=True, state_dir=self.state_dir, now=t0)
        routing_scores.append_rework_candidate("/repo", "a.py", 15, state_dir=self.state_dir, now=t0 + 30)
        routing_scores.append_rework_candidate("/repo", "a.py", 15, state_dir=self.state_dir, now=t0 + 60)
        self.assertEqual(routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 90), 0)

        # Single non-worktree run with >=2 edits AND >=20 lines -> applies rework once
        routing_scores.record_exec_files("r-ok", tk, "/repo", ["b.py"], is_worktree=False, state_dir=self.state_dir, now=t0)
        routing_scores.append_rework_candidate("/repo", "b.py", 12, state_dir=self.state_dir, now=t0 + 30)
        routing_scores.append_rework_candidate("/repo", "b.py", 12, state_dir=self.state_dir, now=t0 + 60)
        self.assertEqual(routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 90), 1)
        sc = routing_scores.get_score(tk, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 90)
        self.assertEqual(sc["reworks"], 1)

        # Ambiguous multi-run file -> skipped
        routing_scores.record_exec_files("r-1", tk, "/repo", ["c.py"], state_dir=self.state_dir, now=t0)
        routing_scores.record_exec_files("r-2", tk, "/repo", ["c.py"], state_dir=self.state_dir, now=t0 + 5)
        routing_scores.append_rework_candidate("/repo", "c.py", 25, state_dir=self.state_dir, now=t0 + 30)
        routing_scores.append_rework_candidate("/repo", "c.py", 25, state_dir=self.state_dir, now=t0 + 60)
        self.assertEqual(routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 90), 0)

    def test_local_learning_false_opt_out_and_feedback_weighting(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        cfg_off = {"telemetry": {"local_learning": False}}
        self.assertIsNone(
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 1},
                target_key=tk,
                scene="exec",
                state_dir=self.state_dir,
                user_config=cfg_off,
            )
        )
        self.assertFalse(routing_scores.scores_path(self.state_dir).exists())

        # Brain feedback weighted 0.5x vs user feedback 1.0x
        r_brain = routing_scores.record_feedback("run-1", tk, "exec", "down", source="brain", state_dir=self.state_dir)
        r_user = routing_scores.record_feedback("run-2", "ext:pi/qwen3-coder", "exec", "down", source="user", state_dir=self.state_dir)
        self.assertGreater(r_brain["score"], r_user["score"])


if __name__ == "__main__":
    unittest.main()
