#!/usr/bin/env python3
"""Unit tests for #131: top-level route_groups, flagship precedence, council diversity & §5 fallback."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import council  # noqa: E402
import role_pool  # noqa: E402
import routing_scores  # noqa: E402


class TestRouteGroupsAndFallback(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._td.name) / "state"
        self.state_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_top_level_route_groups_fail_closed_and_forbidden_precedence(self) -> None:
        cfg = {
            "route_groups": {
                "worker_safe": {
                    "backend": "pi",
                    "model": "gateway/group/worker",
                    "base_url": "http://127.0.0.1:4000",
                    "capability_band": "exec",
                    "billing": "subscription",
                    "handles_failover": True,
                    "cache_sticky": True,
                    "family_hint": ["deepseek"],
                    "may_route_to_flagship": False,
                },
                "flagship_unapproved": {
                    "backend": "pi",
                    "model": "gateway/group/maybe-opus",
                    "capability_band": "exec",
                    "may_route_to_flagship": True,
                    "allow_flagship_route_group": False,
                },
                "forbidden_overrides_allow": {
                    "backend": "pi",
                    "model": "claude-opus-4-6",
                    "capability_band": "exec",
                    "may_route_to_flagship": True,
                    "allow_flagship_route_group": True,
                },
                "bad:colon": {
                    "backend": "pi",
                    "model": "gateway/group/bad",
                },
            },
            "role_pool": {
                "worker": [
                    "group:worker_safe",
                    "group:flagship_unapproved",
                    "group:forbidden_overrides_allow",
                    "group:nonexistent",
                    "group:bad:colon",
                    "opencode:qwen3-coder",
                ]
            },
        }
        pool = role_pool.get_role_pool("worker", cfg)
        self.assertEqual(len(pool), 2)
        self.assertEqual(pool[0]["kind"], "route_group")
        self.assertEqual(pool[0]["group_id"], "worker_safe")
        self.assertEqual(pool[1]["backend"], "opencode")

        # Legacy parser without user_config fails closed on `group:<id>`
        self.assertEqual(role_pool.parse_pool_spec(["group:worker_safe"]), [])

    def test_same_gateway_skip_scene_floor_cooldown_and_auto_demotion(self) -> None:
        g1 = {
            "kind": "route_group",
            "group_id": "gw_primary",
            "backend": "pi",
            "model": "gateway/group/a",
            "base_url": "http://127.0.0.1:4000",
            "capability_band": "exec",
            "handles_failover": True,
        }
        g2_same_gw = {
            "kind": "route_group",
            "group_id": "gw_backup_same",
            "backend": "pi",
            "model": "gateway/group/b",
            "base_url": "http://127.0.0.1:4000/",
            "capability_band": "exec",
        }
        g3_other_backend = {
            "kind": "model",
            "backend": "opencode",
            "model": "qwen3-coder",
            "capability_band": "exec",
        }
        fast_backup = {
            "kind": "model",
            "backend": "opencode",
            "model": "gemini-2.5-flash-lite",
            "capability_band": "fast",
        }
        api_backup = {
            "kind": "model",
            "backend": "api",
            "model": "deepseek-chat",
            "capability_band": "exec",
        }

        self.assertTrue(role_pool.should_skip_same_gateway(g1, g2_same_gw))
        self.assertFalse(role_pool.should_skip_same_gateway(g1, g3_other_backend))

        # exec scene filters out fast-band backup and tool-less api backup
        selected, skipped, _ = role_pool.select_fallback_candidates(
            [g1, fast_backup, api_backup, g3_other_backend],
            scene="exec",
            requires_tools=True,
            state_dir=self.state_dir,
        )
        self.assertEqual([c["backend"] for c in selected], ["pi", "opencode"])
        self.assertTrue(any("band_below_floor" in s for s in skipped))
        self.assertTrue(any("api_requires_tools" in s for s in skipped))

        # #296: Delegated route_groups (`group:*`) are NEVER silently auto-demoted by Beta quality heuristic
        t0 = 1_765_000_000.0
        tk1 = role_pool.candidate_target_key(g1)
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
                target_key=tk1,
                scene="exec",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        cfg_demote = {"fallback": {"quality_demotion": "auto_same_tier"}}
        sel_g, _, dem_g = role_pool.select_fallback_candidates(
            [g1, g3_other_backend],
            scene="exec",
            requires_tools=True,
            state_dir=self.state_dir,
            user_config=cfg_demote,
            now=t0 + 100,
        )
        self.assertEqual(sel_g[0]["backend"], "pi")
        self.assertEqual(dem_g, "")

        # Direct leaf model (`kind="model"`) under explicit `auto_same_tier` still demotes to healthy backup
        leaf_primary = {"kind": "model", "backend": "pi", "model": "deepseek-v3", "capability_band": "exec"}
        tk_leaf = role_pool.candidate_target_key(leaf_primary)
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
                target_key=tk_leaf,
                scene="exec",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        sel_d, _, dem_tag = role_pool.select_fallback_candidates(
            [leaf_primary, g3_other_backend],
            scene="exec",
            requires_tools=True,
            state_dir=self.state_dir,
            user_config=cfg_demote,
            now=t0 + 100,
        )
        self.assertEqual(sel_d[0]["backend"], "opencode")
        self.assertIn("[DEMOTED:", dem_tag)

        # Outage cooldown skips cooled-down target in 0ms
        routing_scores.record_run_outcome(
            {"ok": False, "outcome": "failed", "error": "quota_exhausted", "turns": 0},
            target_key=tk1,
            scene="exec",
            state_dir=self.state_dir,
            now=t0 + 200,
        )
        sel_cd, skipped_cd, _ = role_pool.select_fallback_candidates(
            [g1, g3_other_backend],
            scene="exec",
            requires_tools=True,
            state_dir=self.state_dir,
            now=t0 + 210,
        )
        self.assertEqual([c["backend"] for c in sel_cd], ["opencode"])
        self.assertTrue(any("cooldown" in s for s in skipped_cd))

    def test_council_family_diversity_verification_and_load_balanced_drift(self) -> None:
        # Unknown/provider-prefix/declared-only hints emit [COUNCIL_FAMILY_UNVERIFIED]
        ok_verified, warn_v = council.verify_council_family_diversity(
            [{"model": "deepseek-v3"}, {"model": "qwen3-coder"}]
        )
        self.assertTrue(ok_verified)
        self.assertEqual(warn_v, "")

        ok_decl, warn_d = council.verify_council_family_diversity(
            [
                {"kind": "route_group", "model": "gw/a", "family_hint": ["deepseek"]},
                {"kind": "route_group", "model": "gw/b", "family_hint": ["qwen"]},
            ]
        )
        self.assertFalse(ok_decl)
        self.assertEqual(warn_d, "[COUNCIL_FAMILY_UNVERIFIED]")

        ok_res, warn_r = council.verify_council_family_diversity(
            [
                {"kind": "route_group", "model": "gw/a", "resolved_model": "deepseek-v3"},
                {"kind": "route_group", "model": "gw/b", "resolved_model": "qwen3-coder"},
            ]
        )
        self.assertTrue(ok_res)
        self.assertEqual(warn_r, "")

        # Load-balanced drift flags only when new model passes 30% decayed share
        t0 = 1_765_000_000.0
        tk = "group:pi/worker"
        for i in range(4):
            r = routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 1},
                target_key=tk,
                scene="research",
                resolved_model="deepseek-v3",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
            self.assertFalse(r["model_drift_detected"])
        # Single run of new model = 1/5 = 20% < 30% -> no drift yet
        r1 = routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1},
            target_key=tk,
            scene="research",
            resolved_model="qwen3-coder",
            state_dir=self.state_dir,
            now=t0 + 50,
        )
        self.assertFalse(r1["model_drift_detected"])
        # Second run = 2/6 = 33.3% >= 30% -> drift flagged!
        r2 = routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 1},
            target_key=tk,
            scene="research",
            resolved_model="qwen3-coder",
            state_dir=self.state_dir,
            now=t0 + 60,
        )
        self.assertTrue(r2["model_drift_detected"])

    def test_audit_fallback_readiness_spof_and_sticky_warnings(self) -> None:
        cfg = {
            "route_groups": {
                "g1": {"backend": "pi", "model": "gw/g1", "capability_band": "exec"}
            },
            "role_pool": {"worker": ["group:g1"]},
        }
        warns = role_pool.audit_fallback_readiness(cfg)
        codes = {w["code"] for w in warns}
        self.assertIn("route_group_cache_sticky", codes)
        self.assertIn("route_group_flagship_unknown", codes)
        self.assertIn("fallback_spof", codes)

    def test_warn_mode_surfaces_degraded_primary_without_swapping(self) -> None:
        import time

        cfg = {
            "role_pool": {"worker": ["pi:m1", "grok:grok-4.7-build-fast"]},
            "fallback": {"quality_demotion": "warn"},
        }
        pool = role_pool.get_role_pool("worker", cfg)
        tk = role_pool.candidate_target_key(pool[0])
        t0 = time.time() - 1000.0
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
                target_key=tk,
                scene="review-diff",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        selected, notes, tag = role_pool.select_fallback_candidates(
            pool,
            scene="review-diff",
            state_dir=self.state_dir,
            user_config=cfg,
            respect_cooldown=False,
            now=t0 + 500,
        )
        self.assertEqual(selected[0]["backend"], "pi")
        self.assertIn("QUALITY_WARN", tag)
        self.assertTrue(any("QUALITY_WARN" in n for n in notes))

        # Standard / low-confidence primary should NOT warn.
        selected_ok, notes_ok, tag_ok = role_pool.select_fallback_candidates(
            pool, scene="research", state_dir=self.state_dir, user_config=cfg, respect_cooldown=False, now=t0 + 500
        )
        self.assertEqual(tag_ok, "")
        self.assertFalse(any("QUALITY_WARN" in n for n in notes_ok))

    def test_doctor_and_show_surface_degraded_buckets(self) -> None:
        import time
        import doctor
        import setup_wizard

        tk = "ext:pi/worker"
        t0 = time.time() - 100.0
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
                target_key=tk,
                scene="review-diff",
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )
        chk = doctor.check_degraded_routing_scores(config={}, state_dir=self.state_dir)
        self.assertEqual(chk["status"], "WARN")
        self.assertIn("ext:pi/worker", chk["detail"])

        payload = setup_wizard.build_show_payload(
            ".",
            load_user_config_fn=lambda: {},
            discover_backends_fn=lambda: [],
            state_dir=self.state_dir,
        )
        self.assertTrue(any(d["target_key"] == tk and d["bucket"] == "review-diff" for d in payload["degraded_scores"]))

    def test_build_route_group_migration_idempotent_and_collision_safe(self) -> None:
        cfg = {
            "backends": {"pi": {"worker_model": "magpie/group/worker"}},
            "role_pool": {"worker": ["pi:magpie/group/worker", "grok:grok-4.7-build-fast"]},
            "route_groups": {"pi-worker": {"backend": "pi", "model": "other/group", "capability_band": "read"}},
        }
        mig = role_pool.build_route_group_migration(cfg)
        self.assertEqual(len(mig["added"]), 1)
        gid = mig["added"][0]["group_id"]
        self.assertEqual(gid, "pi-worker-2")
        self.assertIn(f"group:{gid}", mig["config"]["role_pool"]["worker"])
        self.assertEqual(role_pool.detect_unmigrated_group_aliases(mig["config"]), [])
        # Second run is a no-op
        mig2 = role_pool.build_route_group_migration(mig["config"])
        self.assertEqual(mig2["added"], [])


if __name__ == "__main__":
    unittest.main()
