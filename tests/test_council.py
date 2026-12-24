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
import job_store  # noqa: E402
import runner  # noqa: E402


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
        old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
        try:
            job_store.STATE_DIR = self.tmp / "state"
            job_store.LOG_DIR = self.tmp / "logs"
            job_store.SESSION_DIR = self.tmp / "sessions"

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

            with mock.patch.object(runner, "run_offload", side_effect=fake_run_offload):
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

                # Round 2 -> still allowed and forwards _round_num=2
                r2 = council.run_council_review(
                    "Review git diff round 2",
                    cwd=str(self.tmp),
                    council_models=["pi:deepseek-v3", "opencode:qwen3-coder"],
                )
                self.assertTrue(r2.ok)
                self.assertEqual(r2.round_num, 2)
                self.assertTrue(all(c.get("_round_num") == 2 for c in calls[2:4]))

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
            job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_parse_review_signals_deempowered_legacy_and_prose_safe(self) -> None:
        # 1. De-empowered review without VERDICT: line-anchored findings drive signal
        findings_only = (
            "Summary: inspected diff; note we ignore minor [HIGH] mentions inside prose.\n"
            "- [HIGH] scripts/offload.py:42 — SQL/path bypass when cwd is relative\n"
            "2. **[MEDIUM]** scripts/scenes.py:88 — missing symlink containment check\n"
            "- [LOW] tests/test_trust.py:10 — weak edge coverage\n"
        )
        sig = council.parse_review_signals(findings_only)
        self.assertEqual(sig["verdict"], "NEEDS_FIX")
        self.assertEqual(sig["high"], 1)
        self.assertEqual(sig["medium"], 1)
        self.assertEqual(sig["low"], 1)

        # 2. De-empowered clean output with NO_ISSUES_FOUND and inline prose mention of [HIGH]
        clean_out = (
            "Checked all callers; there are no [HIGH] or [MEDIUM] regressions here.\n"
            "NO_ISSUES_FOUND\n"
        )
        sig_clean = council.parse_review_signals(clean_out)
        self.assertEqual(sig_clean["verdict"], "PASS")
        self.assertEqual(sig_clean["high"], 0)
        self.assertEqual(sig_clean["medium"], 0)

        # 3. Low-only findings -> PASS (informational)
        low_only = "- [LOW] scripts/foo.py:5 — consider adding docstring\n"
        sig_low = council.parse_review_signals(low_only)
        self.assertEqual(sig_low["verdict"], "PASS")
        self.assertEqual(sig_low["low"], 1)

        # 4. Tolerant legacy Markdown VERDICT variants
        self.assertEqual(council.parse_review_signals("**VERDICT**: **PASS**")["verdict"], "PASS")
        self.assertEqual(council.parse_review_signals("VERDICT: REQUEST_CHANGES")["verdict"], "NEEDS_FIX")
        self.assertEqual(council.parse_review_signals("random unformatted prose")["verdict"], "UNKNOWN")

    def test_council_format_for_brain_caps_payload_with_trace_pointer(self) -> None:
        huge_body = "\n".join(f"- [LOW] file.py:{i} — repetitive detail line {i} " + ("x" * 60) for i in range(1, 90))
        cres = council.CouncilResult(
            ok=True,
            scene="review-diff",
            round_num=1,
            max_rounds=2,
            agreement="unanimous_pass",
            reviewers=[
                {
                    "backend": "pi",
                    "model": "deepseek-v3",
                    "family": "deepseek",
                    "ok": True,
                    "signals": {"verdict": "PASS", "high": 0, "medium": 0, "low": 2},
                    "text": huge_body,
                    "brain_text": huge_body,
                    "trace_path": "/tmp/trace-a.md",
                },
                {
                    "backend": "opencode",
                    "model": "qwen3-coder",
                    "family": "qwen",
                    "ok": True,
                    "signals": {"verdict": "PASS", "high": 0, "medium": 0, "low": 0},
                    "text": "NO_ISSUES_FOUND",
                    "brain_text": "NO_ISSUES_FOUND",
                    "trace_path": "/tmp/trace-b.md",
                },
            ],
        )
        out = cres.format_for_brain(max_per_reviewer_chars=400)
        self.assertLess(len(out), 2000)
        self.assertIn("truncated; full brief: /tmp/trace-a.md", out)
        self.assertIn("trace=/tmp/trace-a.md", out)
        self.assertIn("NO_ISSUES_FOUND", out)

    def test_council_preserves_route_group_metadata(self) -> None:
        cfg = {
            "route_groups": {
                "g1": {
                    "backend": "pi",
                    "model": "deepseek-v3",
                    "capability_band": "exec",
                    "family_hint": ["deepseek"],
                    "cache_sticky": False,
                    "handles_failover": True,
                    "quota_pool": "magpie",
                }
            }
        }
        cands = council._gather_candidates(cfg, council_models=["group:g1", "opencode:qwen3-coder"])
        g1 = next(c for c in cands if c.get("group_id") == "g1")
        self.assertEqual(g1.get("kind"), "route_group")
        self.assertEqual(g1.get("capability_band"), "exec")
        self.assertIs(g1.get("cache_sticky"), False)
        self.assertTrue(g1.get("handles_failover"))
        self.assertEqual(g1.get("quota_pool"), "magpie")

        seen_rg: list[object] = []

        def fake_run_offload(**kwargs: object) -> object:
            seen_rg.append(kwargs.get("_route_group_def"))
            return mock.MagicMock(
                ok=True,
                text="PASS",
                error=None,
                trace_path="",
                cost_usd=0.0,
                input_tokens=10,
                output_tokens=5,
                cache_read_tokens=0,
                cache_write_tokens=0,
                session_id=None,
            )

        with (
            mock.patch.object(council.backends, "load_user_config", return_value=cfg),
            mock.patch.object(runner, "run_offload", side_effect=fake_run_offload),
        ):
            cres = council.run_council_review(
                "review",
                cwd=".",
                council_models=["group:g1", "opencode:qwen3-coder"],
            )
        self.assertTrue(cres.ok)
        self.assertTrue(any(isinstance(x, dict) and x.get("group_id") == "g1" for x in seen_rg))
        self.assertTrue(any(x is None for x in seen_rg))


if __name__ == "__main__":
    unittest.main()
