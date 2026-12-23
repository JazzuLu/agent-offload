#!/usr/bin/env python3
"""Regression tests for Routing v2 · 1A hardening (#173)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import catalog  # noqa: E402
import council  # noqa: E402
import guard_policy  # noqa: E402
import host_compiler  # noqa: E402
import pre_tool_guard  # noqa: E402
import role_pool  # noqa: E402
import routing_scores  # noqa: E402
import runner  # noqa: E402


class UnifiedModelPolicyTests(unittest.TestCase):
    def test_parse_model_ref_tags_dates_and_gui_labels(self) -> None:
        ref_gui = guard_policy.parse_model_ref("Gemini Helium (Medium)")
        self.assertEqual(ref_gui.leaf, "gemini-helium")
        self.assertEqual(ref_gui.canonical_base, "gemini-helium")
        self.assertEqual(ref_gui.effort, "medium")
        self.assertFalse(ref_gui.has_free_tag)

        ref_free = guard_policy.parse_model_ref("openrouter/deepseek/deepseek-v4.1-flash-1214:free")
        self.assertEqual(ref_free.provider_prefix, "openrouter/deepseek")
        self.assertEqual(ref_free.leaf, "deepseek-v4.1-flash-1214")
        self.assertEqual(ref_free.canonical_base, "deepseek-v4.1-flash")
        self.assertTrue(ref_free.has_free_tag)
        self.assertIn("free", ref_free.tags)

        ref_compact = guard_policy.parse_model_ref("anthropic/claude-haiku-4-5-20251001:high")
        self.assertEqual(ref_compact.leaf, "claude-haiku-4-5-20251001")
        self.assertEqual(ref_compact.canonical_base, "claude-haiku-4-5")
        self.assertEqual(ref_compact.effort, "high")

        # Exact-first lookup before date strip
        cfg = {"pricing": {"deepseek-v4.1-flash-1214": {"input": 0.11, "output": 0.44}}}
        info = catalog.lookup_model("openrouter/deepseek/deepseek-v4.1-flash-1214:free", user_config=cfg)
        self.assertEqual(info["cost_per_1m"]["input"], 0.11)

    def test_two_tier_flagship_and_cheap_subagent_gate(self) -> None:
        # Tier 1 hard flagship tokens ALWAYS blocked, even with fast/mini/flash
        for bad in (
            "pro-fast",
            "opus-mini",
            "sonnet-flash",
            "carbon-fast",
            "neon-mini",
            "fable-flash",
            "astra-mini",
            "Gemini Carbon (Medium)",
            "Gemini Neon (High)",
            "anthropic/claude-sonnet-4",
            "gpt-5-pro-mini",
            "o3-pro",
        ):
            self.assertTrue(guard_policy.is_flagship_model_token(bad), f"Expected flagship block: {bad}")
            self.assertFalse(pre_tool_guard._is_cheap_subagent_model(bad), f"Expected subagent block: {bad}")
            self.assertTrue(backends.is_forbidden_model(bad)[0], f"Expected backends block: {bad}")

        # Tier 2 generation stems blocked without cheap variant, allowed with cheap variant or explicit exception
        for bad_stem in ("gpt-5", "gpt-5.4", "gpt-5-fast", "gpt-6", "claude-4", "claude-5", "grok-4", "grok-4.7", "grok-4.7-fast", "o1", "o3"):
            self.assertTrue(guard_policy.is_flagship_model_token(bad_stem), f"Expected stem block: {bad_stem}")
            self.assertTrue(backends.is_forbidden_model(bad_stem)[0], f"Expected backends stem block: {bad_stem}")

        for good_cheap in (
            "gpt-5-mini",
            "gpt-5.4-mini",
            "gpt-5-nano",
            "claude-haiku-4-5",
            "claude-4-haiku",
            "o1-mini",
            "o3-mini",
            "grok-4.7-build-fast",
            "grok-code-fast-1",
            "fast",
            "gemini-helium",
            "gemini-hydrogen",
            "Gemini Helium (Medium)",
            "Gemini Hydrogen (Low)",
        ):
            self.assertFalse(guard_policy.is_flagship_model_token(good_cheap), f"Expected non-flagship: {good_cheap}")
            self.assertTrue(pre_tool_guard._is_cheap_subagent_model(good_cheap), f"Expected cheap subagent allow: {good_cheap}")
            self.assertFalse(backends.is_forbidden_model(good_cheap)[0], f"Expected backends allow: {good_cheap}")

        # host_compiler keeps strict _SAFE_MODEL_ID_RE (allows IDs, blocks spaces/injection & flagships)
        self.assertTrue(host_compiler.is_valid_cheap_native_model("gemini-helium"))
        self.assertTrue(host_compiler.is_valid_cheap_native_model("gemini-hydrogen"))
        self.assertTrue(host_compiler.is_valid_cheap_native_model("fast"))
        self.assertTrue(host_compiler.is_valid_cheap_native_model("gpt-5.4-mini"))
        self.assertFalse(host_compiler.is_valid_cheap_native_model("Gemini Helium (Medium)"))
        self.assertFalse(host_compiler.is_valid_cheap_native_model("gemini-neon"))
        self.assertFalse(host_compiler.is_valid_cheap_native_model("pro-fast"))
        self.assertFalse(host_compiler.is_valid_cheap_native_model("o3"))

        # Explicit user forbidden_models overrides _EXPLICIT_CHEAP_EXCEPTIONS
        with mock.patch.object(backends, "load_user_config", return_value={"forbidden_models": ["grok-4.7-build-fast"]}):
            hit, rule = backends.is_forbidden_model("grok-4.7-build-fast")
            self.assertTrue(hit)
            self.assertEqual(rule, "grok-4.7-build-fast")

    def test_infer_model_family_and_strict_verified_invariants(self) -> None:
        # Uncatalogued models must NOT short-circuit on catalog "unknown"
        self.assertEqual(council.infer_model_family("grok-4.7-build-fast", strict_verified=True), "xai")
        self.assertEqual(council.infer_model_family("glm-5-flash", strict_verified=True), "zhipu")
        self.assertEqual(council.infer_model_family("kimi-k2-turbo", strict_verified=True), "moonshot")
        self.assertEqual(council.infer_model_family("step-2-mini", strict_verified=True), "stepfun")
        self.assertEqual(council.infer_model_family("gemini-helium", strict_verified=True), "google")
        self.assertEqual(council.infer_model_family("o3-mini", strict_verified=True), "openai")

        # Token-anchored anti-false-positive checks
        self.assertEqual(council.infer_model_family("repo1-custom", strict_verified=True), "unknown")
        self.assertEqual(council.infer_model_family("demo3-chat", strict_verified=True), "unknown")
        self.assertEqual(council.infer_model_family("bootstrap-llm", strict_verified=True), "unknown")

        # strict_verified=True MUST ignore model_overrides.family and family_hint
        cfg = {"model_overrides": {"internal/corp-a": {"family": "qwen"}}}
        self.assertEqual(
            council.infer_model_family("internal/corp-a", user_config=cfg, strict_verified=False),
            "qwen",
        )
        self.assertEqual(
            council.infer_model_family("internal/corp-a", user_config=cfg, family_hint="qwen", strict_verified=True),
            "unknown",
        )


class CouncilDiversityClosureTests(unittest.TestCase):
    def test_verify_council_family_diversity_same_family_and_unverified(self) -> None:
        ok_same, warn_same = council.verify_council_family_diversity(
            [
                {"model": "gw/a", "resolved_model": "deepseek-v3"},
                {"model": "gw/b", "resolved_model": "deepseek-r1"},
            ]
        )
        self.assertFalse(ok_same)
        self.assertEqual(warn_same, "[COUNCIL_SAME_FAMILY_WARNING: deepseek]")

        ok_opaque, warn_opaque = council.verify_council_family_diversity(
            [
                {"kind": "route_group", "model": "magpie/group/worker", "resolved_model_observable": False},
                {"model": "qwen3-coder"},
            ]
        )
        self.assertFalse(ok_opaque)
        self.assertEqual(warn_opaque, "[COUNCIL_FAMILY_UNVERIFIED]")

    def test_run_council_review_invokes_post_run_diversity_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res_a = runner.OffloadResult(
                ok=True,
                scene="review-diff",
                access="read",
                backend="pi",
                model="deepseek-v3",
                thinking="medium",
                text="NO_ISSUES_FOUND",
                resolved_model="deepseek-v3",
            )
            res_b = runner.OffloadResult(
                ok=True,
                scene="review-diff",
                access="read",
                backend="opencode",
                model="qwen3-coder",
                thinking="medium",
                text="NO_ISSUES_FOUND",
                resolved_model="deepseek-chat",  # upstream silently resolved to same family!
            )
            seq = [res_a, res_b]

            def fake_run_offload(**kwargs):
                return seq.pop(0)

            with (
                mock.patch.object(runner, "run_offload", side_effect=fake_run_offload),
                mock.patch.object(runner, "check_and_increment_round", return_value=(True, 1)),
                mock.patch.object(backends, "load_user_config", return_value={}),
            ):
                cres = council.run_council_review(
                    "Review diff",
                    cwd=td,
                    council_models=["pi:deepseek-v3", "opencode:qwen3-coder"],
                )
            self.assertFalse(cres.diversity_verified)
            self.assertEqual(cres.diversity_warning, "[COUNCIL_SAME_FAMILY_WARNING: deepseek]")
            rendered = cres.format_for_brain()
            self.assertIn("[COUNCIL_SAME_FAMILY_WARNING: deepseek]", rendered)


class ScoringCanaryReworkOutageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_group_id_key_closure_and_schema_v1(self) -> None:
        res = runner.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="magpie/group/worker",
            thinking="medium",
            text="ok",
            group_id="magpie-worker",
            capability_band="exec",
            run_id="r1",
        )
        routing_scores.fold_and_record_result(
            res,
            {"ok": True, "outcome": "ok", "turns": 2},
            state_dir=self.state_dir,
        )
        cand = {"kind": "route_group", "group_id": "magpie-worker", "backend": "pi", "model": "magpie/group/worker"}
        expected_tk = role_pool.candidate_target_key(cand)
        self.assertEqual(expected_tk, "group:pi/magpie-worker")
        sc = routing_scores.get_score(expected_tk, "research", capability_band="exec", state_dir=self.state_dir)
        self.assertEqual(sc["runs_total"], 1)
        raw = json.loads(routing_scores.scores_path(self.state_dir).read_text(encoding="utf-8"))
        self.assertEqual(raw["schema_version"], 1)

    def test_review_evidence_graded_clamp_and_unlock(self) -> None:
        t0 = 1_765_000_000.0
        tk = "ext:grok/grok-4.7-build-fast"
        # 1. Bare ok -> Δα=0
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 2},
            target_key=tk,
            scene="review-diff",
            capability_band="exec",
            state_dir=self.state_dir,
            now=t0,
        )
        sc0 = routing_scores.get_score(tk, "review-diff", capability_band="exec", state_dir=self.state_dir, now=t0 + 1)
        self.assertEqual(sc0["n_eff"], 0.0)

        # 2. Stall penalizes score, then evidenced clean reviews recover but clamp <= 79.9 (never Trusted)
        routing_scores.record_run_outcome(
            {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
            target_key=tk,
            scene="review-diff",
            capability_band="exec",
            state_dir=self.state_dir,
            now=t0 + 10,
        )
        sc_stall = routing_scores.get_score(tk, "review-diff", capability_band="exec", state_dir=self.state_dir, now=t0 + 11)
        for i in range(40):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2, "verified_citations": 2, "structured_review": True},
                target_key=tk,
                scene="review-diff",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + 20 + i,
            )
        sc_clamped = routing_scores.get_score(tk, "review-diff", capability_band="exec", state_dir=self.state_dir, now=t0 + 100)
        self.assertGreater(sc_clamped["score"], sc_stall["score"])
        self.assertLessEqual(sc_clamped["score"], 79.9)
        self.assertNotEqual(sc_clamped["band"], "trusted")

        # 3. feedback --up unlocks Trusted
        routing_scores.record_feedback(
            "run-rev-1", tk, "review-diff", "up", source="user", state_dir=self.state_dir, now=t0 + 110
        )
        sc_unlocked = routing_scores.get_score(tk, "review-diff", capability_band="exec", state_dir=self.state_dir, now=t0 + 111)
        self.assertTrue(sc_unlocked["review_trusted_unlocked"])
        self.assertGreaterEqual(sc_unlocked["score"], 80.0)

    def test_pure_read_canary_recovery_and_cold_start_backup_guard(self) -> None:
        t0 = 1_765_000_000.0
        prim = {"kind": "model", "backend": "pi", "model": "deepseek-v3", "capability_band": "exec"}
        bak = {"kind": "model", "backend": "opencode", "model": "qwen3-coder", "capability_band": "exec"}
        tk_p = role_pool.candidate_target_key(prim)
        tk_b = role_pool.candidate_target_key(bak)
        cfg = {"fallback": {"quality_demotion": "auto_same_tier"}}

        # Degrade primary to ~44.0 (degraded < 50, but >= 40) with n_eff >= 5
        for i in range(4):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "read_only_violation", "read_only_violation": True, "turns": 1},
                target_key=tk_p,
                scene="exec",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + i,
            )
        for i in range(2):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk_p,
                scene="exec",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + 10 + i,
            )
        p_sc = routing_scores.get_score(tk_p, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 20)
        self.assertEqual(p_sc["band"], "degraded")
        self.assertGreaterEqual(p_sc["score"], 40.0)

        # Cold-start backup (n_eff=0 < 2.0) must NOT be promoted while primary >= 40.0
        sel0, _, dem0 = role_pool.select_fallback_candidates(
            [prim, bak], scene="exec", state_dir=self.state_dir, user_config=cfg, now=t0 + 25
        )
        self.assertEqual(sel0[0]["backend"], "pi")
        self.assertEqual(dem0, "")

        # Give backup 2 ok runs (n_eff >= 2.0) -> now demotion activates
        for i in range(2):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk_b,
                scene="exec",
                capability_band="exec",
                state_dir=self.state_dir,
                now=t0 + 30 + i,
            )

        # Verify select_fallback_candidates makes ZERO disk writes
        sc_path = routing_scores.scores_path(self.state_dir)
        before_bytes = sc_path.read_bytes()
        sel1, _, dem1 = role_pool.select_fallback_candidates(
            [prim, bak], scene="exec", state_dir=self.state_dir, user_config=cfg, now=t0 + 40
        )
        self.assertEqual(sc_path.read_bytes(), before_bytes)
        self.assertEqual(sel1[0]["backend"], "opencode")
        self.assertEqual(sel1[0].get("_demoted_primary_key"), tk_p)
        self.assertIn("[DEMOTED:", dem1)

        # Simulate 10 completed backup runs -> demoted_skips reaches 10 -> 11th arms canary on primary
        for i in range(10):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk_b,
                scene="exec",
                capability_band="exec",
                demoted_primary_key=tk_p,
                state_dir=self.state_dir,
                now=t0 + 50 + i,
            )
        sel_canary, _, dem_c = role_pool.select_fallback_candidates(
            [prim, bak], scene="exec", state_dir=self.state_dir, user_config=cfg, now=t0 + 100
        )
        self.assertEqual(sel_canary[0]["backend"], "pi")
        self.assertTrue(sel_canary[0].get("_is_canary_run"))
        self.assertEqual(dem_c, "")

        # Post-dispatch canary run resets demoted_skips to 0
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 2},
            target_key=tk_p,
            scene="exec",
            capability_band="exec",
            is_canary_run=True,
            state_dir=self.state_dir,
            now=t0 + 110,
        )
        p_after = routing_scores.get_score(tk_p, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 111)
        self.assertEqual(p_after["demoted_skips"], 0)

        # 7-day fallback triggers canary even when demoted_skips == 0
        sel_7d, _, _ = role_pool.select_fallback_candidates(
            [prim, bak], scene="exec", state_dir=self.state_dir, user_config=cfg, now=t0 + 110 + 7 * 86400 + 5
        )
        # Note: after 7d decay, check primary band; if still degraded, canary must fire
        if routing_scores.get_score(tk_p, "exec", capability_band="exec", state_dir=self.state_dir, now=t0 + 110 + 7 * 86400 + 5)["band"] == "degraded":
            self.assertEqual(sel_7d[0]["backend"], "pi")
            self.assertTrue(sel_7d[0].get("_is_canary_run"))

    def test_atomic_rework_rotation_preserves_events_and_attributes_actual_scene(self) -> None:
        t0 = 1_765_000_000.0
        tk = "ext:pi/deepseek-v3"
        routing_scores.record_exec_files(
            "run-custom-1",
            tk,
            "/tmp/repo",
            ["src/app.py"],
            scene="refactor",
            state_dir=self.state_dir,
            now=t0,
        )
        # First edit (not enough yet -> preserved in pending_rework_events across fold!)
        routing_scores.append_rework_candidate("/tmp/repo", "src/app.py", 12, state_dir=self.state_dir, now=t0 + 30)
        self.assertEqual(routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 40), 0)
        # Second edit arrives later -> combines with pending event and attributes to "refactor" scene
        routing_scores.append_rework_candidate("/tmp/repo", "src/app.py", 15, state_dir=self.state_dir, now=t0 + 60)
        self.assertEqual(routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 70), 1)
        sc_ref = routing_scores.get_score(tk, "refactor", state_dir=self.state_dir, now=t0 + 75)
        self.assertEqual(sc_ref["reworks"], 1)
        sc_exec = routing_scores.get_score(tk, "exec", state_dir=self.state_dir, now=t0 + 75)
        self.assertEqual(sc_exec.get("reworks", 0), 0)

    def test_outage_alignment_and_exponential_backoff_with_retry_after(self) -> None:
        # Alignment
        self.assertEqual(
            role_pool.classify_outage_error("timed out", timed_out=True, turns=0, total_tokens=0),
            "zero_progress_hang",
        )
        self.assertIsNone(
            role_pool.classify_outage_error("timed out", timed_out=True, turns=2, total_tokens=500)
        )
        self.assertEqual(
            role_pool.classify_outage_error("process died", exit_code=1, turns=0, total_tokens=0),
            "cli_crash",
        )
        self.assertIsNone(
            role_pool.classify_outage_error("leak", flagship_leak_detected=True, turns=0, total_tokens=0)
        )
        self.assertIsNone(
            role_pool.classify_outage_error("stall", stall_detected=True, turns=0, total_tokens=0)
        )

        # Exponential backoff: 429 -> 30, 60, 120, 240, 480, 600 (cap)
        t0 = 1_765_000_000.0
        tk = "ext:grok/grok-4.7-build-fast"
        expected = [30.0, 60.0, 120.0, 240.0, 480.0, 600.0, 600.0]
        for idx, exp_cd in enumerate(expected):
            ts = t0 + idx * 1000
            r = routing_scores.record_run_outcome(
                {"ok": False, "outcome": "failed", "error": "HTTP 429 rate limit", "turns": 0},
                target_key=tk,
                scene="research",
                state_dir=self.state_dir,
                now=ts,
            )
            self.assertAlmostEqual(r["cooldown_until"] - ts, exp_cd, places=1)

        # First ok resets consecutive_outages -> next 429 starts at 30s again, honoring Retry-After: 95
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 2},
            target_key=tk,
            scene="research",
            state_dir=self.state_dir,
            now=t0 + 9000,
        )
        r_ra = routing_scores.record_run_outcome(
            {"ok": False, "outcome": "failed", "error": "HTTP 429 Retry-After: 95", "turns": 0},
            target_key=tk,
            scene="research",
            state_dir=self.state_dir,
            now=t0 + 9100,
        )
        self.assertAlmostEqual(r_ra["cooldown_until"] - (t0 + 9100), 95.0, places=1)

    def test_persistent_flagship_leak_breaker_sibling_skip_and_unblock(self) -> None:
        t0 = 1_765_000_000.0
        g1 = {
            "kind": "route_group",
            "group_id": "gw-a",
            "backend": "pi",
            "model": "magpie/group/a",
            "base_url": "http://127.0.0.1:4000",
            "capability_band": "exec",
        }
        g2_sibling = {
            "kind": "route_group",
            "group_id": "gw-b",
            "backend": "pi",
            "model": "magpie/group/b",
            "base_url": "http://127.0.0.1:4000/",
            "capability_band": "exec",
        }
        g3_indep = {
            "kind": "model",
            "backend": "grok",
            "model": "grok-4.7-build-fast",
            "capability_band": "exec",
        }
        tk1 = role_pool.candidate_target_key(g1)
        # Seed a healthy score first so we verify unblock preserves historical Beta scores
        routing_scores.record_run_outcome(
            {"ok": True, "outcome": "ok", "turns": 2},
            target_key=tk1,
            scene="research",
            state_dir=self.state_dir,
            now=t0,
        )
        routing_scores.record_run_outcome(
            {"ok": False, "flagship_leak_detected": True, "resolved_model": "claude-opus-4-6", "turns": 1},
            target_key=tk1,
            scene="research",
            resolved_model="claude-opus-4-6",
            base_url="http://127.0.0.1:4000",
            state_dir=self.state_dir,
            now=t0 + 10,
        )
        # Both leaking target AND same-(backend, base_url) sibling are skipped even when respect_cooldown=False
        sel, skipped, _ = role_pool.select_fallback_candidates(
            [g1, g2_sibling, g3_indep],
            scene="research",
            state_dir=self.state_dir,
            respect_cooldown=False,
            now=t0 + 20,
        )
        self.assertEqual([c["backend"] for c in sel], ["grok"])
        self.assertEqual(sum("flagship_leak_breaker" in s for s in skipped), 2)

        # Unblock clears breaker while keeping Beta score history intact
        ub = routing_scores.unblock_flagship_leak(tk1, state_dir=self.state_dir, now=t0 + 30)
        self.assertTrue(ub["unblocked"])
        sc_after = routing_scores.get_score(tk1, "research", state_dir=self.state_dir, now=t0 + 31)
        self.assertEqual(sc_after["runs_total"], 2)
        sel2, _, _ = role_pool.select_fallback_candidates(
            [g1, g2_sibling, g3_indep],
            scene="research",
            state_dir=self.state_dir,
            respect_cooldown=False,
            now=t0 + 35,
        )
        self.assertEqual([c["backend"] for c in sel2], ["pi", "pi", "grok"])

    def test_uncatalogued_fast_substring_not_auto_floored(self) -> None:
        self.assertEqual(catalog.infer_capability_band("grok-4.7-build-fast"), "read")
        prim = {"kind": "model", "backend": "pi", "model": "deepseek-v3"}
        grok_bak = {"kind": "model", "backend": "grok", "model": "grok-4.7-build-fast"}
        sel, skipped, _ = role_pool.select_fallback_candidates(
            [prim, grok_bak], scene="exec", state_dir=self.state_dir
        )
        self.assertEqual([c["backend"] for c in sel], ["pi", "grok"])
        self.assertEqual(skipped, [])

    def test_round1_review_regressions_local_family_shared_needles_and_rework_crash_safety(self) -> None:
        # 1. Catalog `family: "local"` must not bypass vendor family diversity under strict_verified=True
        ok_gemma, warn_gemma = council.verify_council_family_diversity(
            [{"model": "gemma"}, {"model": "gemini-2.5-flash"}]
        )
        self.assertFalse(ok_gemma)
        self.assertEqual(warn_gemma, "[COUNCIL_SAME_FAMILY_WARNING: google]")

        ok_mistral, warn_mistral = council.verify_council_family_diversity(
            [{"model": "mistral"}, {"model": "codestral-latest"}]
        )
        self.assertFalse(ok_mistral)
        self.assertEqual(warn_mistral, "[COUNCIL_SAME_FAMILY_WARNING: mistral]")

        # 2. Shared outage needles: `error code: 429` matches http_429 in BOTH role_pool and routing_scores
        self.assertEqual(role_pool.classify_outage_error("error code: 429"), "http_429")
        self.assertEqual(
            routing_scores.classify_signal({"ok": False, "outcome": "failed", "error": "error code: 429", "turns": 0}),
            ("availability", "http_429"),
        )

        # 3. Crash safety: if _save_store fails during fold_rework_events, rotated file is NOT unlinked
        # and is recovered on the next fold call.
        t0 = 1_765_000_000.0
        tk = "ext:pi/deepseek-v3"
        routing_scores.record_exec_files(
            "run-crash-1", tk, "/tmp/repo2", ["a.py"], scene="exec", state_dir=self.state_dir, now=t0
        )
        routing_scores.append_rework_candidate("/tmp/repo2", "a.py", 12, state_dir=self.state_dir, now=t0 + 10)
        routing_scores.append_rework_candidate("/tmp/repo2", "a.py", 12, state_dir=self.state_dir, now=t0 + 20)
        with mock.patch.object(routing_scores, "_save_store", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 30)
        # Leftover rotated file must still exist and fold cleanly on retry!
        leftovers = list(self.state_dir.glob("routing_events.processing.*.jsonl"))
        self.assertEqual(len(leftovers), 1)
        self.assertEqual(routing_scores.fold_rework_events(state_dir=self.state_dir, now=t0 + 40), 1)
        self.assertEqual(list(self.state_dir.glob("routing_events.processing.*.jsonl")), [])
        self.assertEqual(routing_scores.get_score(tk, "exec", state_dir=self.state_dir, now=t0 + 45)["reworks"], 1)

        # 4. Canary outage path: backup outages with 429 and third backup succeeds -> demoted_skips increments!
        import job_store
        cfg_3 = {
            "role_pool": {
                "worker": [
                    {"backend": "pi", "model": "deepseek-v3"},
                    {"backend": "opencode", "model": "qwen3-coder"},
                    {"backend": "grok", "model": "grok-4.7-build-fast"},
                ]
            },
            "fallback": {"quality_demotion": "auto_same_tier", "max_attempts": 3},
        }
        tk_prim = "ext:pi/deepseek-v3"
        tk_bak1 = "ext:opencode/qwen3-coder"
        # Degrade primary (<40) and warm up bak1
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 2},
                target_key=tk_prim,
                scene="research",
                state_dir=self.state_dir,
            )
        for i in range(3):
            routing_scores.record_run_outcome(
                {"ok": True, "outcome": "ok", "turns": 2},
                target_key=tk_bak1,
                scene="research",
                state_dir=self.state_dir,
            )

        def fake_impl(prompt, **kwargs):
            bk = kwargs.get("backend")
            m = kwargs.get("model")
            if bk == "opencode":
                return runner.OffloadResult(
                    ok=False, scene="research", access="read", backend=bk, model=m, thinking="medium",
                    text="", error="HTTP 429 rate limit", turns=0,
                )
            return runner.OffloadResult(
                ok=True, scene="research", access="read", backend=bk, model=m, thinking="medium",
                text="ok", turns=2,
            )

        with (
            mock.patch.object(runner, "load_user_config", return_value=cfg_3),
            mock.patch.object(runner, "_run_offload_impl", side_effect=fake_impl),
            mock.patch.object(job_store, "STATE_DIR", self.state_dir),
            mock.patch.object(runner, "_record_audit_safe"),
            mock.patch.object(runner, "_record_budget_safe"),
        ):
            # Force order: opencode (outage) -> grok (ok) -> pi (demoted primary)
            with mock.patch.object(
                role_pool,
                "select_fallback_candidates",
                return_value=(
                    [
                        {"backend": "opencode", "model": "qwen3-coder", "_demoted_primary_key": tk_prim},
                        {"backend": "grok", "model": "grok-4.7-build-fast"},
                        {"backend": "pi", "model": "deepseek-v3"},
                    ],
                    [],
                    "[DEMOTED]",
                ),
            ):
                res = runner.run_offload("scan", scene="research", cwd=str(self.state_dir))
        self.assertTrue(res.ok)
        self.assertEqual(res.backend, "grok")
        self.assertEqual(res.demoted_primary_key, tk_prim)
        self.assertEqual(routing_scores.get_score(tk_prim, "research", state_dir=self.state_dir)["demoted_skips"], 1)


if __name__ == "__main__":
    unittest.main()
