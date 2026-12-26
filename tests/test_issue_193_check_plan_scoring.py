#!/usr/bin/env python3
"""Regression tests for Issue #193: check-plan scoring with verified citations."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import routing_scores  # noqa: E402
import snapshot  # noqa: E402


class TestIssue193CheckPlanScoring(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._tmp.name) / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_has_structured_review_signal_recognizes_check_plan_headings(self) -> None:
        check_plan_text = (
            "**Fact Mismatches**\n"
            "- [VERIFIED] plan claims foo() returns str -> actually returns int (scripts/runner.py:10)\n\n"
            "**Risks**\n"
            "None\n"
        )
        # Strict review-diff mode still requires severity/verdict markers
        self.assertFalse(snapshot.has_structured_review_signal(check_plan_text))
        self.assertFalse(snapshot.has_structured_review_signal(check_plan_text, scene="review-diff"))
        # check-plan mode recognizes check-plan headings / [VERIFIED] tags
        self.assertTrue(snapshot.has_structured_review_signal(check_plan_text, scene="check-plan"))

    def test_check_plan_with_verified_citations_earns_positive_score_and_n_eff(self) -> None:
        tk = routing_scores.make_target_key("pi", "cheap-a")
        res = routing_scores.record_run_outcome(
            {
                "ok": True,
                "outcome": "ok",
                "turns": 2,
                "verified_citations": 5,
                "structured_review": False,
                "unverified_paths": [],
            },
            target_key=tk,
            scene="check-plan",
            state_dir=self.state_dir,
            now=1000.0,
        )
        self.assertIsNotNone(res)
        assert res is not None
        self.assertTrue(res["updated"])
        self.assertGreater(res["score"], 72.0)

        entry = routing_scores.get_score(tk, "check-plan", state_dir=self.state_dir, now=1000.0)
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertGreater(entry["n_eff"], 0.0)
        self.assertGreater(entry["score"], 72.0)

    def test_check_plan_without_citations_stays_at_baseline_and_review_diff_unchanged(self) -> None:
        tk1 = routing_scores.make_target_key("pi", "cheap-empty")
        routing_scores.record_run_outcome(
            {
                "ok": True,
                "outcome": "ok",
                "turns": 1,
                "verified_citations": 0,
                "structured_review": True,
                "unverified_paths": [],
            },
            target_key=tk1,
            scene="check-plan",
            state_dir=self.state_dir,
            now=1000.0,
        )
        e1 = routing_scores.get_score(tk1, "check-plan", state_dir=self.state_dir, now=1000.0)
        self.assertIsNotNone(e1)
        assert e1 is not None
        self.assertEqual(e1["n_eff"], 0.0)
        self.assertAlmostEqual(e1["score"], 72.0, places=2)

        # review-diff with structured_review=False still gets 0 delta_alpha
        tk2 = routing_scores.make_target_key("pi", "cheap-rd")
        routing_scores.record_run_outcome(
            {
                "ok": True,
                "outcome": "ok",
                "turns": 2,
                "verified_citations": 3,
                "structured_review": False,
                "unverified_paths": [],
            },
            target_key=tk2,
            scene="review-diff",
            state_dir=self.state_dir,
            now=1000.0,
        )
        e2 = routing_scores.get_score(tk2, "review-diff", state_dir=self.state_dir, now=1000.0)
        self.assertIsNotNone(e2)
        assert e2 is not None
        self.assertEqual(e2["n_eff"], 0.0)
        self.assertAlmostEqual(e2["score"], 72.0, places=2)


if __name__ == "__main__":
    unittest.main()
