#!/usr/bin/env python3
"""Regression tests for Routing v2 · 2 route_groups UX & cold-path EWMA diagnostics (#175)."""

from __future__ import annotations

import json
import pathlib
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
import catalog  # noqa: E402
import doctor  # noqa: E402
import job_store  # noqa: E402
import offload  # noqa: E402
import role_pool  # noqa: E402
import routing_scores  # noqa: E402
import routing_tune  # noqa: E402
import runner  # noqa: E402
import setup_wizard  # noqa: E402
import ui  # noqa: E402


class RouteGroupsUXAndEWMATests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_billing_precedence_route_groups_and_model_overrides(self) -> None:
        cfg = {
            "worker_billing": "api",
            "backends": {"pi": {"billing": "api"}, "opencode": {"billing": "subscription"}},
            "route_groups": {
                "magpie-w": {
                    "backend": "pi",
                    "model": "magpie/group/worker",
                    "billing": "subscription",
                }
            },
            "role_pool": {
                "worker": [{"backend": "pi", "model": "deepseek-v3", "billing": "free"}]
            },
            "model_overrides": {
                "internal/corp-70b": {"family": "qwen", "capability_band": "exec", "billing": "free"},
                "deepseek-v3": {"billing": "subscription"},
            },
        }
        # 1. route_groups.<group_id>.billing wins over everything
        self.assertEqual(catalog.get_worker_billing("pi", "magpie/group/worker", cfg, group_id="magpie-w"), "subscription")
        # 2. role_pool exact (bk, model) wins over model_overrides
        self.assertEqual(catalog.get_worker_billing("pi", "deepseek-v3", cfg), "free")
        # 3. model_overrides wins over backends.<bk>.billing
        self.assertEqual(catalog.get_worker_billing("opencode", "internal/corp-70b", cfg), "free")
        # 4. audit.build_run_event passes group_id into get_worker_billing
        evt = audit.build_run_event(
            scene="research", access="read", backend="pi", model="magpie/group/worker", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False, config_error=False,
            read_only_violation=False, circuit_breaker_tripped=False, error=None, duration_ms=1000,
            turns=1, tool_calls=0, input_tokens=100, output_tokens=20, cache_read_tokens=0,
            cache_write_tokens=0, worker_cost_usd=0.0, returned_text="ok",
            user_config=cfg, group_id="magpie-w",
        )
        self.assertEqual(evt["worker_billing"], "subscription")

    def test_same_gateway_base_url_inheritance_and_audit_readiness_extensions(self) -> None:
        cfg = {
            "backends": {"pi": {"base_url": "http://127.0.0.1:4000"}},
            "route_groups": {
                "gw-a": {
                    "backend": "pi",
                    "model": "magpie/group/a",
                    "handles_failover": True,
                    "quota_pool": "magpie-shared",
                    "cache_sticky": True,
                    "may_route_to_flagship": False,
                },
                "gw-b": {
                    "backend": "pi",
                    "model": "magpie/group/b",
                    "quota_pool": "magpie-shared",
                    "cache_sticky": True,
                    "may_route_to_flagship": False,
                },
            },
            "role_pool": {
                "worker": ["group:gw-a", "group:gw-b"],
                "fast": [],
            },
        }
        rgs = role_pool.get_route_groups(cfg)
        self.assertEqual(rgs["gw-a"]["base_url"], "http://127.0.0.1:4000")
        self.assertEqual(rgs["gw-a"]["quota_pool"], "magpie-shared")

        bare_sibling = {"backend": "pi", "model": "deepseek-v3"}
        self.assertTrue(role_pool.should_skip_same_gateway(rgs["gw-a"], bare_sibling, user_config=cfg))

        # Record flagship leak & opaque run in state_dir
        routing_scores.record_run_outcome(
            {"ok": False, "flagship_leak_detected": True, "resolved_model": "claude-opus-4-6", "turns": 1},
            target_key="group:pi/gw-a",
            scene="research",
            resolved_model="claude-opus-4-6",
            base_url="http://127.0.0.1:4000",
            state_dir=self.state_dir,
        )
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1},
            target_key="group:pi/gw-b",
            scene="research",
            resolved_model=None,
            resolved_model_observable=False,
            state_dir=self.state_dir,
        )

        warns = role_pool.audit_fallback_readiness(cfg, state_dir=self.state_dir)
        codes = {w["code"] for w in warns}
        self.assertIn("fallback_empty_pool", codes)
        self.assertIn("fallback_correlated_gateway", codes)
        self.assertIn("fallback_shared_quota_pool", codes)
        self.assertIn("flagship_leak_breaker_active", codes)
        self.assertIn("route_group_opaque", codes)

        # doctor.check_fallback_readiness surfaces WARN + unblock fix
        chk = doctor.check_fallback_readiness(config=cfg, state_dir=self.state_dir)
        self.assertEqual(chk["status"], "WARN")
        self.assertIn("scores unblock", chk["fix"])

    def test_unmigrated_group_alias_detection_show_and_inventory(self) -> None:
        cfg = {
            "backends": {"pi": {"worker_model": "magpie/group/worker"}},
            "route_groups": {
                "oc-fast": {
                    "backend": "opencode",
                    "model": "magpie/group/fast",
                    "capability_band": "fast",
                    "billing": "subscription",
                    "cache_sticky": False,
                    "may_route_to_flagship": False,
                }
            },
            "role_pool": {"fast": ["group:oc-fast"]},
        }
        unmig = role_pool.detect_unmigrated_group_aliases(cfg)
        self.assertEqual(len(unmig), 1)
        self.assertEqual(unmig[0]["model"], "magpie/group/worker")

        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1},
            target_key="group:opencode/oc-fast",
            scene="fast",
            resolved_model=None,
            resolved_model_observable=False,
            state_dir=self.state_dir,
        )
        with (
            mock.patch.object(setup_wizard, "load_user_config", return_value=cfg),
            mock.patch.object(setup_wizard, "discover_backends", return_value=[]),
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
        ):
            payload = setup_wizard.build_show_payload(str(self.state_dir))
            self.assertEqual(len(payload["route_groups"]), 1)
            self.assertEqual(payload["route_groups"][0]["billing"], "subscription")
            self.assertIs(payload["route_groups"][0]["resolved_model_observable"], False)
            rendered = setup_wizard.format_show_report(str(self.state_dir))
            self.assertIn("group:oc-fast", rendered)
            self.assertIn("opaque (upstream unverified)", rendered)

        # inventory includes unmigrated_group_bindings
        cfg_file = self.state_dir / "config.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        with (
            mock.patch.object(backends, "USER_CONFIG_PATH", cfg_file),
            mock.patch.object(backends, "discover_backends", return_value=[]),
        ):
            inv = routing_tune.build_inventory(cwd=str(self.state_dir), state_dir=self.state_dir)
            self.assertEqual(len(inv["unmigrated_group_bindings"]), 1)

    def test_feedback_resolves_group_id_from_audit_jsonl(self) -> None:
        audit_p = audit.resolve_audit_path(self.state_dir)
        evt = audit.build_run_event(
            scene="research", access="read", backend="pi", model="magpie/group/worker", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False, config_error=False,
            read_only_violation=False, circuit_breaker_tripped=False, error=None, duration_ms=1000,
            turns=1, tool_calls=0, input_tokens=100, output_tokens=20, cache_read_tokens=0,
            cache_write_tokens=0, worker_cost_usd=0.0, returned_text="ok",
            group_id="magpie-w",
        )
        audit.append_audit_event(evt, audit_path=audit_p)
        run_id = evt["run_id"]
        with (
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(backends, "load_user_config", return_value={}),
            mock.patch.object(sys, "argv", ["offload.py", "feedback", "--up", run_id, "--source", "user", "--json"]),
        ):
            rc = offload._cli()
        self.assertEqual(rc, 0)
        sc = routing_scores.get_score("group:pi/magpie-w", "research", state_dir=self.state_dir)
        self.assertGreater(sc["score"], 72.0)

    def test_gray_propagation_persistent_drift_alert_ewma_and_ui_snapshot(self) -> None:
        t0 = 1_765_000_000.0
        tk = "group:pi/worker"

        # 1. Persistent drift_alert survives subsequent non-drift runs until reset_scores
        for i in range(4):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 1, "duration_ms": 10000, "worker_cost_usd": 0.02,
                 "worker_tokens": {"input": 100, "cache_read": 900, "cache_write": 0, "output": 50},
                 "scene_timeout_sec": 100},
                target_key=tk, scene="research", resolved_model="deepseek-v3",
                state_dir=self.state_dir, now=t0 + i * 10,
            )
        for i in range(2):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 1, "duration_ms": 90000, "cost_status": "unpriced",
                 "worker_cost_usd": None, "scene_timeout_sec": 100},
                target_key=tk, scene="research", resolved_model="qwen3-coder",
                state_dir=self.state_dir, now=t0 + 50 + i * 10,
            )
        # Follow-up non-drift run must NOT clear drift_alert
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1, "duration_ms": 10000, "worker_cost_usd": 0.02, "scene_timeout_sec": 100},
            target_key=tk, scene="research", resolved_model="deepseek-v3",
            state_dir=self.state_dir, now=t0 + 80,
        )
        sc = routing_scores.get_score(tk, "research", state_dir=self.state_dir, now=t0 + 90)
        self.assertIsInstance(sc["drift_alert"], dict)
        self.assertEqual(sc["drift_alert"]["model"], "qwen3-coder")
        # EWMA diagnostics present & unpriced runs tracked separately
        self.assertIsNotNone(sc["ewma_duration_ms"])
        self.assertAlmostEqual(sc["ewma_cost_usd"], 0.02, places=4)
        self.assertAlmostEqual(sc["ewma_cache_hit_pct"], 90.0, places=1)
        self.assertGreater(sc["near_timeout_rate"], 0.0)
        self.assertEqual(sc["unpriced_runs"], 2)

        # Schema version strictly stays 1
        raw_store = json.loads(routing_scores.scores_path(self.state_dir).read_text(encoding="utf-8"))
        self.assertEqual(raw_store["schema_version"], 1)

        # 2. --gray / gray=True isolates into research@gray
        res_fake = runner.OffloadResult(
            ok=True, scene="research", access="read", backend="grok", model="grok-4.7-build-fast",
            thinking="low", text="ok", turns=1, duration_ms=1200,
        )
        with (
            mock.patch.object(runner, "_run_offload_impl", return_value=res_fake),
            mock.patch.object(runner, "load_user_config", return_value={}),
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(runner, "_record_audit_safe"),
            mock.patch.object(runner, "_record_budget_safe"),
        ):
            r_gray = runner.run_offload("ping", scene="research", cwd=str(self.state_dir), backend="grok", model="grok-4.7-build-fast", gray=True)
        self.assertTrue(r_gray.is_gray)
        sc_gray = routing_scores.get_score("ext:grok/grok-4.7-build-fast", "research", gray=True, state_dir=self.state_dir)
        self.assertEqual(sc_gray["runs_total"], 1)
        sc_main = routing_scores.get_score("ext:grok/grok-4.7-build-fast", "research", gray=False, state_dir=self.state_dir)
        self.assertEqual(sc_main["runs_total"], 0)

        # 3. ui.collect_dashboard_snapshot surfaces route_groups, scores (with EWMA), and fallback_warnings
        cfg_ui = {
            "route_groups": {
                "worker": {"backend": "pi", "model": "magpie/group/worker", "capability_band": "exec", "billing": "subscription"}
            },
            "role_pool": {"worker": ["group:worker"]},
        }
        with (
            mock.patch.object(backends, "load_user_config", return_value=cfg_ui),
            mock.patch.object(backends, "discover_backends", return_value=[]),
        ):
            snap = ui.collect_dashboard_snapshot(state_dir=self.state_dir, log_dir=self.state_dir, cwd=str(self.state_dir))
        self.assertIn("route_groups", snap)
        self.assertIn("scores", snap)
        self.assertIn("fallback_warnings", snap)
        self.assertEqual(len(snap["route_groups"]), 1)
        self.assertTrue(any(r.get("ewma_duration_ms") is not None for r in snap["scores"]))

        # Reset clears drift_alert
        routing_scores.reset_scores(tk, state_dir=self.state_dir, now=t0 + 100)
        self.assertIsNone(routing_scores.get_score(tk, "research", state_dir=self.state_dir, now=t0 + 101).get("drift_alert"))

    def test_round1_review_regressions_empty_base_url_gray_feedback_and_unpriced_ewma(self) -> None:
        # 1. Empty base_url on handles_failover group must NOT skip unrelated same-backend candidate
        g_empty = {"kind": "route_group", "group_id": "g0", "backend": "pi", "model": "gw/a", "handles_failover": True}
        bak_empty = {"kind": "model", "backend": "pi", "model": "deepseek-v3"}
        self.assertFalse(role_pool.should_skip_same_gateway(g_empty, bak_empty, user_config={}))

        # 2. Unpriced audit event emits cost_status='unpriced' -> EWMA skips cost & increments unpriced_runs
        evt_unp = audit.build_run_event(
            scene="research", access="read", backend="pi", model="custom-unknown-xyz", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False, config_error=False,
            read_only_violation=False, circuit_breaker_tripped=False, error=None, duration_ms=1500,
            turns=1, tool_calls=0, input_tokens=500, output_tokens=50, cache_read_tokens=0,
            cache_write_tokens=0, worker_cost_usd=0.0, returned_text="ok",
        )
        self.assertEqual(evt_unp["cost_status"], "unpriced")
        routing_scores.record_run_outcome(
            evt_unp, target_key="ext:pi/custom-unknown-xyz", scene="research", state_dir=self.state_dir
        )
        sc_u = routing_scores.get_score("ext:pi/custom-unknown-xyz", "research", state_dir=self.state_dir)
        self.assertIsNone(sc_u["ewma_cost_usd"])
        self.assertEqual(sc_u["unpriced_runs"], 1)

        # 3. Gray feedback resolves is_gray=True from audit.jsonl into research@gray
        audit_p = audit.resolve_audit_path(self.state_dir)
        evt_g = audit.build_run_event(
            scene="research", access="read", backend="pi", model="magpie/group/worker", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False, config_error=False,
            read_only_violation=False, circuit_breaker_tripped=False, error=None, duration_ms=1000,
            turns=1, tool_calls=0, input_tokens=100, output_tokens=20, cache_read_tokens=0,
            cache_write_tokens=0, worker_cost_usd=0.0, returned_text="ok",
            group_id="magpie-g", is_gray=True,
        )
        self.assertTrue(evt_g.get("is_gray"))
        audit.append_audit_event(evt_g, audit_path=audit_p)
        with (
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(backends, "load_user_config", return_value={}),
            mock.patch.object(sys, "argv", ["offload.py", "feedback", "--up", evt_g["run_id"], "--source", "user", "--json"]),
        ):
            self.assertEqual(offload._cli(), 0)
        sc_gb = routing_scores.get_score("group:pi/magpie-g", "research", gray=True, state_dir=self.state_dir)
        self.assertGreater(sc_gb["score"], 72.0)
        sc_live = routing_scores.get_score("group:pi/magpie-g", "research", gray=False, state_dir=self.state_dir)
        self.assertEqual(sc_live["runs_total"], 0)


if __name__ == "__main__":
    unittest.main()
