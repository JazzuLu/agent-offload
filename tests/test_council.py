#!/usr/bin/env python3
"""Unit tests for heterogeneous review-diff --council (scripts/council.py)."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import council  # noqa: E402
import offload  # noqa: E402


class HeterogeneousCouncilTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_select_council_reviewers_enforces_heterogeneous_families(self) -> None:
        cfg = {
            "role_pool": {
                "review_pool": [
                    "pi:deepseek-v3",
                    "opencode:deepseek-chat",  # same family (deepseek) -> skipped
                    "opencode:qwen3-coder",  # second distinct family (qwen) -> picked
                ]
            }
        }
        picked = council.select_council_reviewers(cfg)
        self.assertEqual(len(picked), 2)
        self.assertEqual(picked[0]["family"], "deepseek")
        self.assertEqual(picked[1]["family"], "qwen")

        # Single family -> raises actionable ValueError
        same_family_cfg = {
            "role_pool": {
                "review_pool": ["pi:deepseek-v3", "opencode:deepseek-chat"],
            }
        }
        with mock.patch("backends.discover_backends", return_value=[]):
            with self.assertRaises(ValueError) as ctx:
                council.select_council_reviewers(same_family_cfg)
        self.assertIn("COUNCIL_CONFIG_ERROR", str(ctx.exception))

        # Flagship models stripped unless allow_brain=True
        flagship_cfg = {
            "role_pool": {
                "review_pool": ["pi:claude-opus-4-6", "opencode:qwen3-coder"],
            }
        }
        with mock.patch("backends.discover_backends", return_value=[]):
            with self.assertRaises(ValueError):
                council.select_council_reviewers(flagship_cfg)

    def test_council_parallel_execution_and_shared_max_rounds_cap(self) -> None:
        old_s, old_l, old_sess = offload.STATE_DIR, offload.LOG_DIR, offload.SESSION_DIR
        try:
            offload.STATE_DIR = self.tmp / "state"
            offload.LOG_DIR = self.tmp / "logs"
            offload.SESSION_DIR = self.tmp / "sessions"

            calls: list[dict] = []

            def fake_run_offload(**kwargs):
                calls.append(kwargs)
                model = kwargs["model"]
                if "deepseek" in model:
                    text = "[HIGH] src/a.py:10 null deref\nVERDICT: NEEDS_FIX"
                else:
                    text = "[LOW] minor doc typo\nVERDICT: PASS"
                return offload.OffloadResult(
                    ok=True,
                    scene="review-diff",
                    access="read",
                    backend=kwargs["backend"],
                    model=model,
                    thinking="high",
                    text=text,
                    cost_usd=0.015,
                    shielded_tokens=12_000,
                )

            with mock.patch.object(offload, "run_offload", side_effect=fake_run_offload):
                # Round 1
                r1 = council.run_council_review(
                    "Review git diff",
                    cwd=str(self.tmp),
                    council_models=["pi:deepseek-v3", "opencode:qwen3-coder"],
                )
                self.assertTrue(r1.ok)
                self.assertEqual(r1.round_num, 1)
                self.assertEqual(r1.max_rounds, 2)
                self.assertEqual(r1.agreement, "divergent")
                self.assertTrue(r1.needs_brain_decision)
                self.assertEqual(len(calls), 2)
                self.assertTrue(all(c.get("_skip_round_check") is True for c in calls))

                formatted = r1.format_for_brain()
                self.assertIn("Review Council (Heterogeneous · Round 1/2)", formatted)
                self.assertIn("Reviewer A [deepseek]", formatted)
                self.assertIn("Reviewer B [qwen]", formatted)
                self.assertIn("divergent", formatted)

                # Round 2 -> still allowed
                r2 = council.run_council_review(
                    "Review git diff round 2",
                    cwd=str(self.tmp),
                    council_models=["pi:deepseek-v3", "opencode:qwen3-coder"],
                )
                self.assertTrue(r2.ok)
                self.assertEqual(r2.round_num, 2)

                # Round 3 -> hard blocked by max_rounds=2
                r3 = council.run_council_review(
                    "Review git diff round 3",
                    cwd=str(self.tmp),
                    council_models=["pi:deepseek-v3", "opencode:qwen3-coder"],
                )
                self.assertFalse(r3.ok)
                self.assertEqual(r3.error, "max_rounds_exceeded")
                self.assertIn("[MAX_ROUNDS_EXCEEDED]", r3.format_for_brain())
                self.assertEqual(len(calls), 4)  # round 3 spawned 0 workers
        finally:
            offload.STATE_DIR, offload.LOG_DIR, offload.SESSION_DIR = old_s, old_l, old_sess


if __name__ == "__main__":
    unittest.main()
