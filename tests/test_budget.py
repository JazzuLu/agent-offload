#!/usr/bin/env python3
"""Unit tests for cross-CLI budget ledger (scripts/budget.py)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import budget  # noqa: E402


class BudgetLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.ledger_path = self.tmp / "budget.json"
        self.t0 = 1_750_000_000.0  # fixed UTC timestamp

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_multi_backend_accumulation_and_summary(self) -> None:
        budget.record_spend(
            backend="pi", cost_usd=0.12, tokens=10_000, session_key="s1", budget_path=self.ledger_path, now=self.t0
        )
        budget.record_spend(
            backend="opencode", cost_usd=0.08, tokens=5_000, session_key="s1", budget_path=self.ledger_path, now=self.t0 + 10
        )
        budget.record_spend(
            backend="api", cost_usd=0.05, tokens=2_000, session_key="s2", budget_path=self.ledger_path, now=self.t0 + 20
        )

        summary = budget.get_budget_summary(session_key="s1", budget_path=self.ledger_path, now=self.t0 + 30)
        self.assertAlmostEqual(summary["daily"]["usd"], 0.25, places=6)
        self.assertEqual(summary["daily"]["tokens"], 17_000)
        self.assertEqual(summary["daily"]["runs"], 3)
        self.assertEqual(set(summary["daily"]["by_backend"].keys()), {"pi", "opencode", "api"})

        self.assertAlmostEqual(summary["session"]["usd"], 0.20, places=6)
        self.assertEqual(summary["session"]["tokens"], 15_000)
        self.assertEqual(summary["session"]["runs"], 2)

        text_report = budget.format_budget_report(summary)
        self.assertIn("Budget ledger (cross-CLI)", text_report)
        self.assertIn("opencode:", text_report)
        json_report = json.loads(budget.format_budget_report(summary, as_json=True))
        self.assertEqual(json_report["daily"]["runs"], 3)

    def test_soft_warning_and_hard_caps(self) -> None:
        cfg = {"budget": {"daily_usd": 1.0, "session_usd": 0.5, "warn_ratio": 0.8}}
        budget.record_spend(
            backend="claude", cost_usd=0.42, tokens=20_000, session_key="s1", budget_path=self.ledger_path, now=self.t0
        )
        # 0.42 / 0.50 = 84% -> allowed with warning
        res_warn = budget.check_budget(cfg, session_key="s1", budget_path=self.ledger_path, now=self.t0)
        self.assertTrue(res_warn["allowed"])
        self.assertEqual(len(res_warn["warnings"]), 1)
        self.assertIn("[BUDGET_WARNING]", res_warn["warnings"][0])

        # Push over session_usd cap (0.52 >= 0.50) -> hard block
        budget.record_spend(
            backend="codex", cost_usd=0.10, tokens=5_000, session_key="s1", budget_path=self.ledger_path, now=self.t0 + 5
        )
        res_block = budget.check_budget(cfg, session_key="s1", budget_path=self.ledger_path, now=self.t0 + 5)
        self.assertFalse(res_block["allowed"])
        self.assertIn("[BUDGET_EXCEEDED]", res_block["hard_block_reason"])
        self.assertIn("session spend", res_block["hard_block_reason"])

        # Token cap check
        cfg_tok = {"budget": {"daily_tokens": 25_000}}
        res_tok = budget.check_budget(cfg_tok, session_key="s2", budget_path=self.ledger_path, now=self.t0 + 5)
        self.assertFalse(res_tok["allowed"])
        self.assertIn("daily tokens", res_tok["hard_block_reason"])

    def test_env_overrides_and_reset_scopes(self) -> None:
        budget.record_spend(
            backend="pi", cost_usd=0.60, tokens=10_000, session_key="s1", budget_path=self.ledger_path, now=self.t0
        )
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DAILY_BUDGET_USD": "0.50"}, clear=False):
            res = budget.check_budget({}, session_key="s1", budget_path=self.ledger_path, now=self.t0)
            self.assertFalse(res["allowed"])

        # Reset session only -> daily still present
        budget.reset_budget(scope="session", session_key="s1", budget_path=self.ledger_path, now=self.t0)
        s_after_sess = budget.get_budget_summary(session_key="s1", budget_path=self.ledger_path, now=self.t0)
        self.assertEqual(s_after_sess["session"]["runs"], 0)
        self.assertEqual(s_after_sess["daily"]["runs"], 1)

        # Reset daily alias -> today cleared
        budget.reset_budget(scope="daily", session_key="s1", budget_path=self.ledger_path, now=self.t0)
        s_after_day = budget.get_budget_summary(session_key="s1", budget_path=self.ledger_path, now=self.t0)
        self.assertEqual(s_after_day["daily"]["runs"], 0)

    def test_corrupt_file_recovery_and_pruning(self) -> None:
        self.ledger_path.write_text("{corrupt json", encoding="utf-8")
        ledger = budget.load_ledger(self.ledger_path)
        self.assertEqual(ledger["v"], budget.BUDGET_SCHEMA_VERSION)
        self.assertEqual(ledger["days"], {})

        # Prune > 90 days cleanly
        day_sec = 86_400
        for i in range(95):
            budget.record_spend(
                backend="api",
                cost_usd=0.01,
                tokens=100,
                session_key=f"s-{i}",
                budget_path=self.ledger_path,
                now=self.t0 + i * day_sec,
            )
        reloaded = budget.load_ledger(self.ledger_path)
        self.assertLessEqual(len(reloaded["days"]), budget.BUDGET_KEEP_DAYS)

    def test_end_to_end_run_offload_blocks_on_budget_cap(self) -> None:
        import offload

        old_s = offload.STATE_DIR
        try:
            offload.STATE_DIR = self.tmp / "state"
            bpath = budget.resolve_budget_path(offload.STATE_DIR)
            budget.record_spend(backend="pi", cost_usd=2.50, tokens=100_000, cwd=str(self.tmp), budget_path=bpath)
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DAILY_BUDGET_USD": "1.00"}, clear=False):
                with self.assertRaises(offload.OffloadPolicyError) as ctx:
                    offload.run_offload("inspect", scene="research", cwd=str(self.tmp))
            self.assertIn("[BUDGET_EXCEEDED]", str(ctx.exception))
        finally:
            offload.STATE_DIR = old_s

    def test_session_key_uses_full_path_hash_and_codex_kimi_tokens_parsed(self) -> None:
        import backends

        repo1 = self.tmp / "org_a" / "app"
        repo2 = self.tmp / "org_b" / "app"
        repo1.mkdir(parents=True)
        repo2.mkdir(parents=True)
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in ("AGENT_OFFLOAD_SESSION_ID", "CLAUDE_SESSION_ID", "CONVERSATION_ID"):
                os.environ.pop(k, None)
            k1 = budget.derive_session_key(cwd=str(repo1), now=self.t0)
            k2 = budget.derive_session_key(cwd=str(repo2), now=self.t0)
        self.assertNotEqual(k1, k2)
        self.assertNotIn(":app", k1)

        # Codex turn.completed usage parsing
        codex_stream = "\n".join([
            json.dumps({"item": {"type": "agent_message", "text": "codex ok"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 400, "output_tokens": 150}}),
        ])
        parsed_codex = backends.parse_generic_output("codex", codex_stream)
        self.assertEqual(parsed_codex["text"], "codex ok")
        self.assertEqual(parsed_codex["input_tokens"], 1200)
        self.assertEqual(parsed_codex["cache_read_tokens"], 400)
        self.assertEqual(parsed_codex["output_tokens"], 150)

        # Kimi usage parsing
        kimi_stream = json.dumps({
            "role": "assistant",
            "content": "kimi ok",
            "usage": {"prompt_tokens": 800, "completion_tokens": 90, "cached_tokens": 200},
            "cost_usd": 0.0012,
        })
        parsed_kimi = backends.parse_generic_output("kimi", kimi_stream)
        self.assertEqual(parsed_kimi["text"], "kimi ok")
        self.assertEqual(parsed_kimi["input_tokens"], 800)
        self.assertEqual(parsed_kimi["output_tokens"], 90)
        self.assertEqual(parsed_kimi["cache_read_tokens"], 200)
        self.assertAlmostEqual(parsed_kimi["cost_usd"], 0.0012, places=6)


if __name__ == "__main__":
    unittest.main()
