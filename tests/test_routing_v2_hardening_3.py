#!/usr/bin/env python3
"""Regression tests for Routing v2 · 3 catalog_sync, honest unpriced accounting & USD cap (#176)."""

from __future__ import annotations

import json
import os
import pathlib
import socket
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import backends  # noqa: E402
import budget  # noqa: E402
import catalog  # noqa: E402
import catalog_sync  # noqa: E402
import doctor  # noqa: E402
import i18n  # noqa: E402
import job_store  # noqa: E402
import offload  # noqa: E402
import routing_tune  # noqa: E402


class CatalogSyncAndUnpricedTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_distill_guards_poisoning_and_zero_dollar_anti_bypass(self) -> None:
        payload = {
            "data": [
                # Valid paid model (OpenRouter per-token rates -> per-1M USD)
                {
                    "id": "x-ai/grok-4.7-build-fast",
                    "context_length": 131072,
                    "pricing": {"prompt": "0.0000003", "completion": "0.0000012", "input_cache_read": "0.00000005"},
                },
                # Explicit free suffix -> kept with explicit_free=True, does NOT overwrite paid base
                {
                    "id": "x-ai/grok-4.7-build-fast:free",
                    "context_length": 131072,
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                # Unsignaled $0 -> MUST be dropped (anti-bypass: unpriced, NEVER free)
                {
                    "id": "vendor/silent-zero-model",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                # Poisoned negative / NaN / >$500 per 1M -> dropped
                {"id": "bad/neg", "pricing": {"prompt": "-0.000001", "completion": "0.000001"}},
                {"id": "bad/nan", "pricing": {"prompt": "nan", "completion": "0.000001"}},
                {"id": "bad/huge", "pricing": {"prompt": "0.001", "completion": "0.001"}},  # $1000/1M
                # Expensive model for cold-path HIGH_PRICE_MODEL_WARNING
                {
                    "id": "vendor/expensive-coder",
                    "pricing": {"prompt": "0.000004", "completion": "0.000020"},
                },
            ]
        }
        t0 = 1_765_000_000.0
        res = catalog_sync.sync_price_catalog(
            source="openrouter",
            state_dir=self.state_dir,
            fetch_fn=lambda url, to: payload,
            now=t0,
        )
        self.assertTrue(res["ok"])
        models = catalog_sync.load_synced_prices(self.state_dir)
        self.assertIn("grok-4.7-build-fast", models)
        self.assertAlmostEqual(models["grok-4.7-build-fast"]["input"], 0.3, places=4)
        self.assertFalse(models["grok-4.7-build-fast"]["explicit_free"])
        self.assertIn("grok-4.7-build-fast:free", models)
        self.assertTrue(models["grok-4.7-build-fast:free"]["explicit_free"])
        self.assertNotIn("silent-zero-model", models)
        self.assertNotIn("vendor/silent-zero-model", models)
        self.assertNotIn("neg", models)
        self.assertNotIn("nan", models)
        self.assertNotIn("huge", models)

        # HTTPS-only guard
        with self.assertRaises(ValueError):
            catalog_sync._validate_https_url("http://openrouter.ai/api/v1/models")

        # Failed re-sync preserves prior valid cache atomically
        fail_res = catalog_sync.sync_price_catalog(
            source="openrouter",
            state_dir=self.state_dir,
            fetch_fn=lambda url, to: (_ for _ in ()).throw(OSError("network down")),
            now=t0 + 60,
        )
        self.assertFalse(fail_res["ok"])
        self.assertIn("grok-4.7-build-fast", catalog_sync.load_synced_prices(self.state_dir))

        # OFFLOAD_OFFLINE=1 degrades cleanly without calling fetch_fn
        called = []
        with mock.patch.dict(os.environ, {"OFFLOAD_OFFLINE": "1"}):
            off_res = catalog_sync.sync_price_catalog(
                source="openrouter",
                state_dir=self.state_dir,
                fetch_fn=lambda url, to: called.append(url),
                now=t0 + 120,
            )
        self.assertFalse(off_res["ok"])
        self.assertEqual(off_res["reason"], "offline")
        self.assertEqual(called, [])

    def test_models_dev_distill_and_air_gapped_hot_path(self) -> None:
        md_payload = {
            "deepseek": {
                "models": {
                    "deepseek-v4-flash": {
                        "id": "deepseek-v4-flash",
                        "cost": {"input": 0.15, "output": 0.60, "cache_read": 0.03},
                        "limit": {"context": 128000},
                    }
                }
            }
        }
        res = catalog_sync.sync_price_catalog(
            source="models.dev",
            state_dir=self.state_dir,
            fetch_fn=lambda url, to: md_payload,
        )
        self.assertTrue(res["ok"])

        # Air-gapped: block all sockets -> sync degrades cleanly, hot-path pricing & audit make zero network calls
        with mock.patch.object(socket, "create_connection", side_effect=OSError("air-gapped")):
            sync_fail = catalog_sync.sync_price_catalog(source="openrouter", state_dir=self.state_dir)
            self.assertFalse(sync_fail["ok"])
            st, pricing = catalog.resolve_model_pricing("deepseek-v4-flash", state_dir=self.state_dir)
            self.assertEqual(st, "synced_cache")
            self.assertAlmostEqual(pricing["input"], 0.15, places=4)

            # Dynamic reference brain resolves via synced cache
            ref = catalog.get_reference_brain({"reference_brain_model": "deepseek-v4-flash"}, state_dir=self.state_dir)
            self.assertEqual(ref.get("pricing_source"), "synced_cache")
            self.assertAlmostEqual(ref["cost_per_1m"]["input"], 0.15, places=4)

    def test_unpriced_honest_accounting_receipt_and_fail_closed_usd_cap(self) -> None:
        # 1. `:free` tag alone NEVER zeros a known paid catalog model without verified explicit_free cache
        st_spoof, p_spoof = catalog.resolve_model_pricing("deepseek-v3:free", state_dir=self.state_dir)
        self.assertEqual(st_spoof, "builtin_catalog")
        self.assertGreater(p_spoof["input"], 0.0)

        # 2. Uncatalogued model with no provider cost -> honest unpriced (None cost, None savings, metered=False)
        evt = audit.build_run_event(
            scene="research", access="read", backend="pi", model="brand-new-unknown-2027", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False, config_error=False,
            read_only_violation=False, circuit_breaker_tripped=False, error=None, duration_ms=1500,
            turns=1, tool_calls=0, input_tokens=5000, output_tokens=500, cache_read_tokens=0,
            cache_write_tokens=0, worker_cost_usd=0.0, returned_text="Short brief.",
            state_dir=self.state_dir,
        )
        self.assertEqual(evt["cost_status"], "unpriced")
        self.assertIsNone(evt["worker_cost_usd"])
        self.assertIsNone(evt["est_saved_usd"])
        self.assertIs(evt["metered"], False)

        # 3. Receipt renders `unpriced` cleanly without TypeError (v1 and v2)
        r_v2 = i18n.format_ao_receipt(
            1, ["pi/brand-new-unknown-2027"], shielded_tokens=4500, cost_usd=None, cost_status="unpriced", style="v2"
        )
        self.assertIn("unpriced", r_v2)
        self.assertIn("shielded≈4.5k tok", r_v2)
        r_v1 = i18n.format_ao_receipt(
            1, ["pi/brand-new-unknown-2027"], shielded_tokens=4500, cost_usd=None, cost_status="unpriced", style="v1"
        )
        self.assertIn("unpriced", r_v1)

        # 4. budget.record_spend(cost_usd=None) NEVER raises TypeError & fails closed under active USD hard cap
        bpath = self.state_dir / "budget.json"
        cap_cfg = {"budget": {"daily_usd": 0.25, "unpriced_reserve_usd": 0.15, "max_unmetered_runs": 2}}
        rec1 = budget.record_spend(
            backend="pi", cost_usd=None, tokens=5000, metered=False, cwd=str(self.state_dir),
            budget_path=bpath, config=cap_cfg,
        )
        self.assertFalse(rec1["metered"])
        rec2 = budget.record_spend(
            backend="pi", cost_usd=None, tokens=5000, metered=False, cwd=str(self.state_dir),
            budget_path=bpath, config=cap_cfg,
        )
        self.assertFalse(rec2["metered"])
        # 2 * 0.15 = 0.30 >= 0.25 daily_usd cap -> reserve_budget MUST fail closed!
        check_res = budget.reserve_budget(cap_cfg, cwd=str(self.state_dir), budget_path=bpath)
        self.assertFalse(check_res["allowed"])
        self.assertTrue(bool(check_res.get("hard_block_reason")))

        # Test max_unmetered_runs fail-closed even when daily_usd headroom remains
        bpath2 = self.state_dir / "budget2.json"
        unm_cfg = {"budget": {"daily_usd": 50.0, "unpriced_reserve_usd": 0.01, "max_unmetered_runs": 1}}
        budget.record_spend(
            backend="pi", cost_usd=None, tokens=1000, metered=False, cwd=str(self.state_dir),
            budget_path=bpath2, config=unm_cfg,
        )
        check_unm = budget.reserve_budget(unm_cfg, cwd=str(self.state_dir), budget_path=bpath2)
        self.assertFalse(check_unm["allowed"])
        self.assertIn("max_unmetered_runs", str(check_unm.get("hard_block_reason") or ""))

    def test_doctor_staleness_inventory_high_price_guard_and_cli_catalog(self) -> None:
        # Missing cache -> doctor WARN
        c_miss = doctor.check_price_cache_status(state_dir=self.state_dir)
        self.assertEqual(c_miss["status"], "WARN")

        # Sync fresh cache with an expensive uncategorized model
        t0 = 1_765_000_000.0
        catalog_sync.sync_price_catalog(
            source="openrouter",
            state_dir=self.state_dir,
            fetch_fn=lambda url, to: {
                "data": [
                    {"id": "vendor/pricey-worker", "pricing": {"prompt": "0.000005", "completion": "0.000020"}}
                ]
            },
            now=t0,
        )
        st_fresh = catalog_sync.get_price_cache_status(state_dir=self.state_dir, now=t0 + 86400)
        self.assertEqual(st_fresh["status"], "fresh")
        st_stale = catalog_sync.get_price_cache_status(state_dir=self.state_dir, now=t0 + 35 * 86400)
        self.assertEqual(st_stale["status"], "stale")

        # inventory & validate_tune_plan surface [HIGH_PRICE_MODEL_WARNING]
        cfg = {"backends": {"pi": {"worker_model": "vendor/pricey-worker"}}}
        cfg_file = self.state_dir / "config.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        with (
            mock.patch.object(backends, "USER_CONFIG_PATH", cfg_file),
            mock.patch.object(backends, "discover_backends", return_value=[]),
        ):
            inv = routing_tune.build_inventory(cwd=str(self.state_dir), state_dir=self.state_dir)
            self.assertEqual(inv["price_cache_status"]["status"], "stale" if inv["price_cache_status"]["age_days"] > 30 else "fresh")
            self.assertTrue(any("[HIGH_PRICE_MODEL_WARNING]" in w for w in inv["high_price_warnings"]))

            plan = {
                "schema_version": 1,
                "base_config_sha256": inv["base_config_sha256"],
                "ops": [{"op": "set", "path": "role_pool.worker", "value": ["pi:vendor/pricey-worker"]}],
            }
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_STATE_DIR": str(self.state_dir)}):
                v_nontty = routing_tune.validate_tune_plan(plan, config_path=cfg_file, is_tty=False)
                self.assertFalse(v_nontty["ok"])
                self.assertTrue(any("[HIGH_PRICE_MODEL_WARNING]" in e for e in v_nontty["errors"]))
                v_tty = routing_tune.validate_tune_plan(plan, config_path=cfg_file, is_tty=True)
                self.assertTrue(v_tty["ok"])
                self.assertTrue(any("[HIGH_PRICE_MODEL_WARNING]" in w for w in v_tty["high_price_warnings"]))

        # CLI `offload.py catalog status --json`
        with (
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(sys, "argv", ["offload.py", "catalog", "status", "--json"]),
        ):
            self.assertEqual(offload._cli(), 0)

    def test_round1_review_regressions_free_key_partial_sync_tty_confirm_and_inflight_reserve(self) -> None:
        # 1. Upstream `is_free: true` without `:free` suffix must NEVER squat on paid base key
        payload = {
            "data": [
                {"id": "openai/gpt-4o", "is_free": True, "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "openai/gpt-4o", "pricing": {"prompt": "0.0000025", "completion": "0.00001"}},
            ]
        }
        dist = catalog_sync.distill_openrouter_payload(payload, synced_at="2026-12-23T00:00:00Z")
        self.assertAlmostEqual(dist["gpt-4o"]["input"], 2.5, places=4)
        self.assertFalse(dist["gpt-4o"]["explicit_free"])
        self.assertTrue(dist["gpt-4o:free"]["explicit_free"])

        # 2. `--source all` partial failure preserves existing valid cache
        catalog_sync.sync_price_catalog(
            source="openrouter",
            state_dir=self.state_dir,
            fetch_fn=lambda url, to: {"data": [{"id": "a/orig-model", "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]},
        )

        def partial_fetch(url: str, to: float):
            if "openrouter" in url:
                return {"data": [{"id": "b/new-model", "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]}
            raise OSError("models.dev down")

        pres = catalog_sync.sync_price_catalog(source="all", state_dir=self.state_dir, fetch_fn=partial_fetch)
        self.assertFalse(pres["ok"])
        self.assertEqual(pres["reason"], "partial_sync_preserved_cache")
        self.assertIn("orig-model", catalog_sync.load_synced_prices(self.state_dir))
        self.assertNotIn("new-model", catalog_sync.load_synced_prices(self.state_dir))

        # 3. apply_tune_plan requires confirm_fn on [HIGH_PRICE_MODEL_WARNING] and hard-rejects under AGENT_OFFLOAD_DEPTH=1
        catalog_sync.sync_price_catalog(
            source="openrouter",
            state_dir=self.state_dir,
            fetch_fn=lambda url, to: {"data": [{"id": "v/pricey-w", "pricing": {"prompt": "0.000005", "completion": "0.00002"}}]},
        )
        cfg_file = self.state_dir / "cfg_hp.json"
        cfg_file.write_text(json.dumps({"role_pool": {"worker": []}}), encoding="utf-8")
        with (
            mock.patch.object(backends, "USER_CONFIG_PATH", cfg_file),
            mock.patch.object(backends, "discover_backends", return_value=[]),
            mock.patch.dict(os.environ, {"AGENT_OFFLOAD_STATE_DIR": str(self.state_dir)}, clear=False),
        ):
            inv = routing_tune.build_inventory(cwd=str(self.state_dir), state_dir=self.state_dir)
            plan = {
                "schema_version": 1,
                "base_config_sha256": inv["base_config_sha256"],
                "ops": [{"op": "set", "path": "role_pool.worker", "value": ["pi:v/pricey-w"]}],
            }
            # Declining confirmation blocks apply
            declined = routing_tune.apply_tune_plan(plan, config_path=cfg_file, is_tty=True, confirm_fn=lambda msg: False)
            self.assertFalse(declined["ok"])
            # AGENT_OFFLOAD_DEPTH=1 hard-rejects even on TTY
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "1"}):
                v_depth = routing_tune.validate_tune_plan(plan, config_path=cfg_file, is_tty=True)
                self.assertFalse(v_depth["ok"])

        # 4. reserve_budget holds configured unpriced_reserve_usd and counts ONLY unmetered in-flight against max_unmetered_runs
        bpath3 = self.state_dir / "budget3.json"
        conc_cfg = {"budget": {"daily_usd": 5.0, "unpriced_reserve_usd": 0.40, "max_unmetered_runs": 1}}
        # Two concurrent priced runs (unmetered=False) must NOT falsely trip max_unmetered_runs
        rp1 = budget.reserve_budget(conc_cfg, cwd=str(self.state_dir), budget_path=bpath3, estimated_usd=0.05, unmetered=False)
        rp2 = budget.reserve_budget(conc_cfg, cwd=str(self.state_dir), budget_path=bpath3, estimated_usd=0.05, unmetered=False)
        self.assertTrue(rp1["allowed"])
        self.assertTrue(rp2["allowed"])
        # Two concurrent unpriced runs (unmetered=True) DO trip max_unmetered_runs=1!
        ru1 = budget.reserve_budget(conc_cfg, cwd=str(self.state_dir), budget_path=bpath3, unmetered=True)
        self.assertTrue(ru1["allowed"])
        ru2 = budget.reserve_budget(conc_cfg, cwd=str(self.state_dir), budget_path=bpath3, unmetered=True)
        self.assertFalse(ru2["allowed"])
        self.assertIn("max_unmetered_runs", str(ru2.get("hard_block_reason") or ""))


if __name__ == "__main__":
    unittest.main()
