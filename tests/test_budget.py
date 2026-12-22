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

import job_store  # noqa: E402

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

    def test_corrupt_ledger_backed_up_before_reset(self) -> None:
        corrupt_bytes = b'{"v": 1, "days": {"2026-01-01": {"runs": 3}}'
        self.ledger_path.write_bytes(corrupt_bytes)
        ledger = budget.load_ledger(self.ledger_path)
        self.assertEqual(ledger["days"], {})
        backup = self.ledger_path.with_name(self.ledger_path.name + ".corrupt")
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_bytes(), corrupt_bytes)
        if os.name != "nt":
            mode = backup.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

        # record_spend() after corruption must not destroy the trace.
        budget.record_spend(
            backend="api", cost_usd=0.01, tokens=10, session_key="s1", budget_path=self.ledger_path, now=self.t0
        )
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_bytes(), corrupt_bytes)

        # Invalid schema (non-dict body) also gets backed up exactly once.
        self.ledger_path.write_text("not-a-dict", encoding="utf-8")
        backup.unlink()
        budget.load_ledger(self.ledger_path)
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_bytes(), b"not-a-dict")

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

        old_s = job_store.STATE_DIR
        try:
            job_store.STATE_DIR = self.tmp / "state"
            bpath = budget.resolve_budget_path(job_store.STATE_DIR)
            budget.record_spend(backend="pi", cost_usd=2.50, tokens=100_000, cwd=str(self.tmp), budget_path=bpath)
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DAILY_BUDGET_USD": "1.00"}, clear=False):
                with self.assertRaises(offload.OffloadPolicyError) as ctx:
                    offload.run_offload("inspect", scene="research", cwd=str(self.tmp))
            self.assertIn("[BUDGET_EXCEEDED]", str(ctx.exception))
        finally:
            job_store.STATE_DIR = old_s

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

        # Codex turn.completed usage parsing (inclusive input_tokens normalized to uncached #162)
        codex_stream = "\n".join([
            json.dumps({"item": {"type": "agent_message", "text": "codex ok"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 400, "output_tokens": 150}}),
        ])
        parsed_codex = backends.parse_generic_output("codex", codex_stream)
        self.assertEqual(parsed_codex["text"], "codex ok")
        self.assertEqual(parsed_codex["input_tokens"], 800)
        self.assertEqual(parsed_codex["cache_read_tokens"], 400)
        self.assertEqual(parsed_codex["output_tokens"], 150)

        # Kimi usage parsing (inclusive prompt_tokens normalized to uncached #162)
        kimi_stream = json.dumps({
            "role": "assistant",
            "content": "kimi ok",
            "usage": {"prompt_tokens": 800, "completion_tokens": 90, "cached_tokens": 200},
            "cost_usd": 0.0012,
        })
        parsed_kimi = backends.parse_generic_output("kimi", kimi_stream)
        self.assertEqual(parsed_kimi["text"], "kimi ok")
        self.assertEqual(parsed_kimi["input_tokens"], 600)
        self.assertEqual(parsed_kimi["output_tokens"], 90)
        self.assertEqual(parsed_kimi["cache_read_tokens"], 200)
        self.assertAlmostEqual(parsed_kimi["cost_usd"], 0.0012, places=6)

    def test_wasted_usd_and_unmetered_tracking_across_audit_budget_and_ui(self) -> None:
        import audit
        import offload
        import ui

        def _ev(**overrides):
            base = dict(
                scene="research",
                access="read",
                backend="pi",
                model="deepseek-v3",
                thinking="medium",
                ok=True,
                partial=False,
                timed_out=False,
                needs_brain_decision=False,
                config_error=False,
                read_only_violation=False,
                circuit_breaker_tripped=False,
                error=None,
                duration_ms=1000,
                turns=2,
                tool_calls=1,
                input_tokens=10_000,
                output_tokens=1_000,
                cache_read_tokens=0,
                cache_write_tokens=0,
                worker_cost_usd=0.01,
                returned_text="short brief",
            )
            base.update(overrides)
            return audit.build_run_event(**base)

        # 1. Clean ok run -> est_saved > 0, wasted_usd == 0, metered == True
        ev_ok = _ev()
        self.assertEqual(ev_ok["wasted_usd"], 0.0)
        self.assertGreater(ev_ok["est_saved_usd"], 0.0)
        self.assertTrue(ev_ok["metered"])

        # 2. Failed / timed-out / partial runs -> est_saved == 0.0, wasted_usd == worker_cost_usd
        ev_fail = _ev(
            scene="exec",
            access="write",
            thinking="high",
            ok=False,
            timed_out=True,
            partial=True,
            input_tokens=8_000,
            output_tokens=500,
            worker_cost_usd=0.045,
            returned_text="partial text",
        )
        self.assertEqual(ev_fail["est_saved_usd"], 0.0)
        self.assertAlmostEqual(ev_fail["wasted_usd"], 0.045, places=6)
        self.assertTrue(ev_fail["metered"])

        # 3. Unmetered run (custom backend returning 0 tokens and $0 cost) -> metered == False
        ev_unm = _ev(
            backend="custom",
            model="local-wrapper",
            input_tokens=0,
            output_tokens=0,
            worker_cost_usd=0.0,
            returned_text="ok",
        )
        self.assertFalse(ev_unm["metered"])
        self.assertEqual(ev_unm["wasted_usd"], 0.0)
        self.assertEqual(ev_unm["est_saved_usd"], 0.0)

        # 3b. Pre-execution block (config_error with 0 tokens) must NOT inflate unmetered_runs
        ev_cfg = _ev(
            ok=False,
            config_error=True,
            error="config_error",
            input_tokens=0,
            output_tokens=0,
            worker_cost_usd=0.0,
            returned_text="",
        )
        self.assertIsNone(ev_cfg["metered"])

        # 4. Aggregate stats + bilingual reports
        stats = audit.compute_stats_from_events([ev_ok, ev_fail, ev_unm, ev_cfg])
        self.assertAlmostEqual(stats["total_wasted_usd"], 0.045, places=6)
        self.assertEqual(stats["unmetered_runs"], 1)
        self.assertAlmostEqual(stats["by_backend"]["pi"]["wasted_usd"], 0.045, places=6)
        self.assertEqual(stats["by_backend"]["custom"]["unmetered_runs"], 1)

        rep_en = audit.format_stats_report(stats, lang="en")
        self.assertIn("Wasted spend", rep_en)
        self.assertIn("$0.0450", rep_en)
        self.assertIn("Unmetered runs", rep_en)
        rep_zh = audit.format_stats_report(stats, lang="zh")
        self.assertIn("失败/超时/违规损耗", rep_zh)
        self.assertIn("无遥测运行", rep_zh)

        # 5. Budget ledger tracks unmetered_runs via _record_budget_safe & formats warning
        import runner
        old_s = job_store.STATE_DIR
        try:
            job_store.STATE_DIR = self.tmp / "state46"
            bpath = budget.resolve_budget_path(job_store.STATE_DIR)
            runner._record_budget_safe(ev_ok, session_key="s46", cwd=str(self.tmp))
            runner._record_budget_safe(ev_unm, session_key="s46", cwd=str(self.tmp))
            # Pre-run guardrail & pre-exec config_error events must NOT increment budget runs
            runner._record_budget_safe(
                {"event": "guardrail", "backend": "pi", "worker_tokens": {"total": 0}, "worker_cost_usd": 0.0},
                session_key="s46",
                cwd=str(self.tmp),
            )
            runner._record_budget_safe(ev_cfg, session_key="s46", cwd=str(self.tmp))
            bsum = budget.get_budget_summary(session_key="s46", cwd=str(self.tmp), budget_path=bpath)
            self.assertEqual(bsum["daily"]["runs"], 2)
            self.assertEqual(bsum["daily"]["unmetered_runs"], 1)
            self.assertEqual(bsum["session"]["unmetered_runs"], 1)
            self.assertEqual(bsum["daily"]["by_backend"]["custom"]["unmetered_runs"], 1)
            self.assertEqual(bsum["daily"]["by_backend"]["pi"]["unmetered_runs"], 0)

            brep_en = budget.format_budget_report(bsum, lang="en")
            self.assertIn("[unmetered=1]", brep_en)
            self.assertIn("not bounded by USD/token caps", brep_en)
            brep_zh = budget.format_budget_report(bsum, lang="zh")
            self.assertIn("无遥测运行", brep_zh)
        finally:
            job_store.STATE_DIR = old_s

        # 6. UI HTML surfaces wasted_usd and unmetered indicators
        html = ui.render_dashboard_html("test-csrf-token")
        self.assertIn("total_wasted_usd", html)
        self.assertIn("unmetered_runs", html)
        self.assertIn("kpi.unmetered", html)
        self.assertIn("drawer.wasted", html)


if __name__ == "__main__":
    unittest.main()
