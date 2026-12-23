#!/usr/bin/env python3
"""Tests for #109: Brain & worker billing modes (subscription|free|api), quota-first UX, and low_roi signals."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import audit  # noqa: E402
import catalog  # noqa: E402
import role_pool  # noqa: E402
import runner  # noqa: E402
import setup_wizard  # noqa: E402
import ui  # noqa: E402


class BillingModesAndLowRoiTests(unittest.TestCase):
    def test_billing_resolution_defaults_and_precedence(self) -> None:
        self.assertEqual(catalog.get_brain_billing(None), "api")
        self.assertEqual(catalog.get_brain_billing({"brain_billing": "subscription"}), "subscription")
        self.assertEqual(catalog.get_brain_billing({"brain": {"billing": "free"}}), "free")

        cfg = {
            "brain_billing": "subscription",
            "backends": {
                "pi": {"worker_model": "gemini-2.5-flash", "billing": "api"},
                "codex": {"worker_model": "gpt-5-mini", "billing": "subscription"},
            },
            "role_pool": {
                "worker": [
                    {"backend": "pi", "model": "ollama/qwen2.5", "billing": "free"},
                ]
            },
        }
        # Pool entry overrides backend-level billing
        self.assertEqual(catalog.get_worker_billing("pi", "ollama/qwen2.5", cfg), "free")
        # Backend-level billing applies to other models on that backend
        self.assertEqual(catalog.get_worker_billing("pi", "gemini-2.5-flash", cfg), "api")
        self.assertEqual(catalog.get_worker_billing("codex", "gpt-5-mini", cfg), "subscription")
        # Native dispatches default to subscription when not overridden
        self.assertEqual(catalog.get_worker_billing("native:cursor", "haiku", {}), "subscription")
        # Unknown/omitted defaults safely to api
        self.assertEqual(catalog.get_worker_billing("opencode", "qwen", {}), "api")

    def test_role_pool_preserves_billing_and_applies_cli_flags(self) -> None:
        parsed = role_pool.parse_pool_spec(
            [{"backend": "codex", "model": "gpt-5-mini", "billing": "subscription"}]
        )
        self.assertEqual(parsed[0]["billing"], "subscription")
        safe, skipped = role_pool.filter_safe_pool_entries(parsed)
        self.assertEqual(skipped, [])
        self.assertEqual(safe[0]["billing"], "subscription")

        cfg = role_pool.apply_role_pool_to_config(
            {},
            brain_model="claude-opus-4-6",
            worker_pool=["codex:gpt-5-mini"],
            brain_billing="subscription",
            worker_billing="free",
        )
        self.assertEqual(cfg["brain_billing"], "subscription")
        self.assertEqual(cfg["backends"]["codex"]["billing"], "free")
        self.assertEqual(cfg["role_pool"]["worker"][0]["billing"], "free")

    def test_receipt_quota_first_and_low_roi_tag(self) -> None:
        # Classic API/API receipt remains unchanged
        api_rec = runner.format_ao_receipt(
            1,
            ["pi/gemini-2.5-flash:medium"],
            duration_ms=4200,
            shielded_tokens=20000,
            cost_usd=0.02,
            brain_billing="api",
            worker_billing="api",
        )
        self.assertIn("$0.02", api_rec)
        self.assertNotIn("quota protected", api_rec)

        # Subscription Brain + API Worker leads with shielded + quota protected and demotes USD to ref
        sub_api_rec = runner.format_ao_receipt(
            1,
            ["pi/gemini-2.5-flash:medium"],
            duration_ms=4200,
            shielded_tokens=20000,
            cost_usd=0.02,
            brain_billing="subscription",
            worker_billing="api",
        )
        self.assertIn("shielded≈20.0k tok", sub_api_rec)
        self.assertIn("quota protected (subscription)", sub_api_rec)
        self.assertIn("ref $0.02", sub_api_rec)

        # Both Brain & Worker subscription hides raw USD
        sub_sub_rec = runner.format_ao_receipt(
            1,
            ["codex/gpt-5-mini:medium"],
            duration_ms=3100,
            shielded_tokens=15000,
            cost_usd=0.05,
            brain_billing="subscription",
            worker_billing="subscription",
            status_note="low_roi",
        )
        self.assertIn("quota protected (subscription)", sub_sub_rec)
        self.assertIn("worker:subscription", sub_sub_rec)
        self.assertNotIn("$0.05", sub_sub_rec)
        self.assertIn("low_roi", sub_sub_rec)

    def test_low_roi_classification_and_quota_first_stats_en_zh(self) -> None:
        cfg = {
            "brain_billing": "subscription",
            "backends": {"pi": {"billing": "api"}, "codex": {"billing": "subscription"}},
        }
        # High-value research run (25k worker tokens, tiny brief -> NOT low_roi)
        good_ev = audit.build_run_event(
            scene="research",
            access="read",
            backend="pi",
            model="gemini-2.5-flash",
            thinking="medium",
            ok=True,
            partial=False,
            timed_out=False,
            needs_brain_decision=False,
            config_error=False,
            read_only_violation=False,
            circuit_breaker_tripped=False,
            error=None,
            duration_ms=5000,
            turns=4,
            tool_calls=6,
            input_tokens=24000,
            output_tokens=1000,
            cache_read_tokens=0,
            cache_write_tokens=0,
            worker_cost_usd=0.02,
            returned_text="Concise summary of findings.",
            user_config=cfg,
        )
        self.assertFalse(good_ev["low_roi"])
        self.assertEqual(good_ev["brain_billing"], "subscription")
        self.assertEqual(good_ev["worker_billing"], "api")

        # Low-ROI exec run (only 220 total worker tokens, brief is ~150 tokens -> shielded < brief -> low_roi=True)
        low_ev = audit.build_run_event(
            scene="exec",
            access="write",
            backend="codex",
            model="gpt-5-mini",
            thinking="medium",
            ok=True,
            partial=False,
            timed_out=False,
            needs_brain_decision=False,
            config_error=False,
            read_only_violation=False,
            circuit_breaker_tripped=False,
            error=None,
            duration_ms=2000,
            turns=1,
            tool_calls=1,
            input_tokens=120,
            output_tokens=100,
            cache_read_tokens=0,
            cache_write_tokens=0,
            worker_cost_usd=0.0,
            returned_text=" ".join(["changed"] * 200),
            user_config=cfg,
        )
        self.assertTrue(low_ev["low_roi"])
        self.assertEqual(low_ev["worker_billing"], "subscription")

        # fast scene is excluded from low_roi false positives
        fast_ev = audit.build_run_event(
            scene="fast",
            access="read",
            backend="pi",
            model="gemini-2.5-flash-lite",
            thinking="minimal",
            ok=True,
            partial=False,
            timed_out=False,
            needs_brain_decision=False,
            config_error=False,
            read_only_violation=False,
            circuit_breaker_tripped=False,
            error=None,
            duration_ms=500,
            turns=1,
            tool_calls=0,
            input_tokens=100,
            output_tokens=100,
            cache_read_tokens=0,
            cache_write_tokens=0,
            worker_cost_usd=0.001,
            returned_text=" ".join(["word"] * 200),
            user_config=cfg,
        )
        self.assertFalse(fast_ev["low_roi"])

        summary = audit.compute_stats_from_events([good_ev, low_ev, fast_ev], user_config=cfg)
        self.assertEqual(summary["brain_billing"], "subscription")
        self.assertEqual(summary["flagship_calls_offloaded"], 3)
        self.assertEqual(summary["low_roi_runs"], 1)
        self.assertEqual(summary["worker_billing_counts"]["api"], 2)
        self.assertEqual(summary["worker_billing_counts"]["subscription"], 1)

        rep_en = audit.format_stats_report(summary, lang="en")
        self.assertIn("Quota protection (`brain=subscription`)", rep_en)
        self.assertIn("Low-ROI small offloads: **1**", rep_en)
        self.assertIn("API cost reference", rep_en)

        rep_zh = audit.format_stats_report(summary, lang="zh")
        self.assertIn("额度保护 (`brain=subscription`)", rep_zh)
        self.assertIn("低性价比小任务卸载: **1**", rep_zh)

    def test_ui_snapshot_exposes_billing_and_exec_scene_guidance(self) -> None:
        exec_md = (ROOT / "scenes" / "exec.md").read_text(encoding="utf-8")
        self.assertIn("pseudocode", exec_md.lower())

        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            ldir = pathlib.Path(td) / "logs"
            sdir.mkdir()
            ldir.mkdir()
            with mock.patch(
                "backends.load_user_config",
                return_value={"brain_billing": "subscription", "backends": {"pi": {"billing": "free"}}},
            ):
                snap = ui.collect_dashboard_snapshot(state_dir=sdir, log_dir=ldir)
            self.assertEqual(snap["billing"]["brain"], "subscription")
            self.assertEqual(snap["stats"]["brain_billing"], "subscription")
            show_payload = setup_wizard.build_show_payload(
                cwd=td,
                load_user_config_fn=lambda: {"brain_billing": "free", "backends": {}},
                discover_backends_fn=lambda: [],
            )
            self.assertEqual(show_payload["billing"]["brain"], "free")

    def test_runner_run_setup_forwards_billing_kwargs(self) -> None:
        """Issue #169 regression: runner.run_setup wrapper must forward brain_billing & worker_billing."""
        with mock.patch.object(setup_wizard, "run_setup", return_value={"ready": True}) as m_setup:
            out = runner.run_setup(
                write=False,
                bind=["grok=grok-4.7-build-fast"],
                brain_billing="subscription",
                worker_billing="free",
            )
        self.assertEqual(out, {"ready": True})
        self.assertEqual(m_setup.call_args.kwargs["brain_billing"], "subscription")
        self.assertEqual(m_setup.call_args.kwargs["worker_billing"], "free")


if __name__ == "__main__":
    unittest.main()
