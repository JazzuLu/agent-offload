#!/usr/bin/env python3
"""Comprehensive tests for Issue #162: Worker KV Cache (90%+) & Latency Optimization."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import api_client  # noqa: E402
import audit  # noqa: E402
import backends  # noqa: E402
import platform_io  # noqa: E402
import prompt_cache  # noqa: E402
import role_pool  # noqa: E402
import runner  # noqa: E402
import stream_parser  # noqa: E402


def _init_git_repo(root: pathlib.Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)
    (root / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)


class TestTelemetryNormalization(unittest.TestCase):
    def test_codex_and_kimi_95pct_kv_hit_not_capped_at_50pct(self) -> None:
        codex_out = "\n".join([
            json.dumps({"item": {"type": "agent_message", "text": "done"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10000, "cached_input_tokens": 9500, "output_tokens": 200}}),
        ])
        pc = backends.parse_generic_output("codex", codex_out)
        self.assertEqual(pc["input_tokens"], 500)
        self.assertEqual(pc["cache_read_tokens"], 9500)
        tot = pc["input_tokens"] + pc["cache_read_tokens"] + pc["cache_write_tokens"]
        self.assertAlmostEqual(100.0 * pc["cache_read_tokens"] / tot, 95.0, places=1)

        kimi_out = json.dumps({
            "role": "assistant",
            "content": "done",
            "usage": {"prompt_tokens": 20000, "cached_tokens": 19000, "completion_tokens": 100},
        })
        pk = backends.parse_generic_output("kimi", kimi_out)
        self.assertEqual(pk["input_tokens"], 1000)
        self.assertEqual(pk["cache_read_tokens"], 19000)
        tot_k = pk["input_tokens"] + pk["cache_read_tokens"] + pk["cache_write_tokens"]
        self.assertAlmostEqual(100.0 * pk["cache_read_tokens"] / tot_k, 95.0, places=1)

        # Anthropic-style exclusive input_tokens + cache_read_input_tokens must NOT double-subtract
        anth_out = json.dumps({
            "role": "assistant",
            "content": "done",
            "usage": {"input_tokens": 500, "cache_read_input_tokens": 9500, "output_tokens": 100},
        })
        pa = backends.parse_generic_output("custom", anth_out)
        self.assertEqual(pa["input_tokens"], 500)
        self.assertEqual(pa["cache_read_tokens"], 9500)


class TestUserEnvelopeAndSpill(unittest.TestCase):
    def test_append_only_envelope_preserves_static_prefix_order(self) -> None:
        env = prompt_cache.build_user_envelope(
            base_prompt="Review the auth module",
            static_context="[GIT DIFF PRELOAD]\n+def f(): pass",
            trust_constraint="TRUST POLICY: read-only",
            timeout_sec=150,
            round_num=2,
            round2_prompt="Round-2 re-check only fixed items.",
            changed_files_delta=["src/auth.py"],
        )
        i_static = env.index("[GIT DIFF PRELOAD]")
        i_base = env.index("Review the auth module")
        i_r2 = env.index("[ROUND 2 INSTRUCTIONS]")
        i_delta = env.index("[CHANGED FILES SINCE PREVIOUS ROUND]")
        i_trust = env.index("TRUST POLICY: read-only")
        i_time = env.index("Time budget: ~150s")
        self.assertTrue(i_static < i_base < i_r2 < i_delta < i_trust < i_time)

    def test_posix_spill_keeps_sys_prompt_inline_while_batch_spills_both(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spill_dir = pathlib.Path(td)
            huge_task = "x" * 120_000
            pi_posix = backends.BackendInfo(
                name="pi", available=True, binary="/usr/local/bin/pi",
                supports_runtime_guard=True, supports_resume=True, supports_json_telemetry=True,
                default_worker_model="m", default_fast_model="m",
            )
            with mock.patch.object(platform_io, "is_windows", return_value=False):
                sys_p, final_p, at_files, sp = stream_parser._prepare_cli_prompt(
                    pi_posix,
                    sys_prompt="Static Scene Contract\nLine 2",
                    final_prompt=huge_task,
                    at_files=[],
                    spill_dir=spill_dir,
                )
                try:
                    self.assertTrue(sp.spilled)
                    self.assertEqual(sys_p, "Static Scene Contract\nLine 2")
                    self.assertIn(f"@{sp.spill_path}", at_files)
                    self.assertNotEqual(final_p, huge_task)
                finally:
                    sp.cleanup()

            pi_batch = backends.BackendInfo(
                name="pi", available=True, binary=r"C:\npm\pi.cmd",
                supports_runtime_guard=True, supports_resume=True, supports_json_telemetry=True,
                default_worker_model="m", default_fast_model="m",
            )
            sys_b, final_b, _, sp_b = stream_parser._prepare_cli_prompt(
                pi_batch,
                sys_prompt="Rule 1\nRule 2 & 3",
                final_prompt="Inspect foo | bar",
                at_files=[],
                spill_dir=spill_dir,
            )
            try:
                self.assertTrue(sp_b.spilled)
                self.assertNotIn("\n", sys_b)
                self.assertNotIn("\n", final_b)
            finally:
                sp_b.cleanup()


class TestWarmSessionInvariants(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._td.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state = self.root / "state"
        self.state.mkdir()
        _init_git_repo(self.repo)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_hard_exclusions_and_sticky_veto(self) -> None:
        for scene in ("independent-plan", "fact-check", "exec", "fast"):
            res = prompt_cache.acquire_warm_session(
                state_dir=self.state, scene=scene, cwd=str(self.repo),
                backend="pi", model="m", thinking="low",
            )
            self.assertFalse(res["eligible"], f"scene {scene} must be excluded")

        # worktree, batch, fallback idx>0, non-sticky route_group all excluded
        for kw, expected_reason in [
            ({"worktree": True}, "worktree_isolated"),
            ({"in_batch": True}, "batch_concurrent"),
            ({"fallback_idx": 1}, "fallback_model_switch"),
            ({"route_group_def": {"cache_sticky": False}}, "route_group_not_sticky"),
            ({"route_group_def": {"cache_sticky": "unknown"}}, "route_group_not_sticky"),
        ]:
            res = prompt_cache.acquire_warm_session(
                state_dir=self.state, scene="research", cwd=str(self.repo),
                backend="pi", model="m", thinking="low", **kw,
            )
            self.assertFalse(res["eligible"])
            self.assertEqual(res["reason"], expected_reason)

    def test_warm_reuse_ttl_dirty_tree_poisoning_and_concurrency_lease(self) -> None:
        t0 = 1_700_000_000.0
        a1 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", now=t0,
        )
        self.assertFalse(a1["reused"])
        self.assertIsNotNone(a1["lease_id"])

        # Concurrent call while leased must NOT reuse
        contended = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", now=t0 + 1,
        )
        self.assertFalse(contended["reused"])
        self.assertEqual(contended["reason"], "lease_contended")

        # Release clean session
        prompt_cache.release_warm_session(
            state_dir=self.state, key=a1["key"], lease_id=a1["lease_id"],
            session_id="r-warm1", backend_emitted=True, clean_ok=True,
            context_tokens=18_000, head_sha=a1["head_sha"], dirty_fp=a1["dirty_fp"],
            dirty_paths=a1["dirty_paths"], now=t0 + 10,
        )

        # Follow-up within 270s TTL hits warm session
        a2 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", now=t0 + 100,
        )
        self.assertTrue(a2["reused"])
        self.assertEqual(a2["session_id"], "r-warm1")

        # Release clean again, then mutate working tree WITHOUT changing git HEAD -> research MUST invalidate
        prompt_cache.release_warm_session(
            state_dir=self.state, key=a2["key"], lease_id=a2["lease_id"],
            session_id="r-warm1", backend_emitted=True, clean_ok=True,
            context_tokens=22_000, head_sha=a2["head_sha"], dirty_fp=a2["dirty_fp"],
            dirty_paths=a2["dirty_paths"], now=t0 + 110,
        )
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
        a3 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", now=t0 + 120,
        )
        self.assertFalse(a3["reused"])
        self.assertEqual(a3["reason"], "dirty_tree_changed")

        # Poisoned release purges entry completely
        prompt_cache.release_warm_session(
            state_dir=self.state, key=a3["key"], lease_id=a3["lease_id"],
            session_id="r-poison", backend_emitted=True, poisoned=True,
            context_tokens=25_000, head_sha=a3["head_sha"], dirty_fp=a3["dirty_fp"],
            now=t0 + 130,
        )
        a4 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", now=t0 + 140,
        )
        self.assertFalse(a4["reused"])
        self.assertEqual(a4["reason"], "cold_miss")

    def test_ttl_expiry_and_non_pi_backend_id_enforcement(self) -> None:
        t0 = 1_700_000_000.0
        a1 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="claude", model="haiku", thinking="low", now=t0,
        )
        # Non-pi backend with backend_emitted=False MUST NOT reuse synthetic ID
        prompt_cache.release_warm_session(
            state_dir=self.state, key=a1["key"], lease_id=a1["lease_id"],
            session_id="synthetic-1", backend_emitted=False, clean_ok=True,
            context_tokens=10_000, head_sha=a1["head_sha"], dirty_fp=a1["dirty_fp"], now=t0 + 5,
        )
        a2 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="claude", model="haiku", thinking="low", now=t0 + 10,
        )
        self.assertFalse(a2["reused"])
        self.assertEqual(a2["reason"], "non_pi_unverified_id")

        # With backend_emitted=True, hits within 270s and expires after 270s
        prompt_cache.release_warm_session(
            state_dir=self.state, key=a2["key"], lease_id=a2["lease_id"],
            session_id="real-claude-sid", backend_emitted=True, clean_ok=True,
            context_tokens=10_000, head_sha=a2["head_sha"], dirty_fp=a2["dirty_fp"], now=t0 + 15,
        )
        a3 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="research", cwd=str(self.repo),
            backend="claude", model="haiku", thinking="low", now=t0 + 300,
        )
        self.assertFalse(a3["reused"])
        self.assertEqual(a3["reason"], "ttl_expired")

    def test_review_diff_round2_allows_dirty_delta_and_preload_filters_secrets(self) -> None:
        (self.repo / "app.py").write_text(
            'API_KEY="sk-1234567890abcdef1234567890"\n'
            '{"api_key": "super-secret-json-val"}\n'
            'aws_secret_access_key = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"\n'
            'Authorization: Basic dXNlcjpwYXNz\n'
            '{"Authorization": "Bearer opaque-bearer-xyz987"}\n'
            'def add(a, b):\n    return a + b + 2\n',
            encoding="utf-8",
        )
        (self.repo / ".env").write_text("SECRET=supersecretvalue123\n", encoding="utf-8")
        (self.repo / "config" / "secrets").mkdir(parents=True)
        (self.repo / "config" / "secrets" / "prod.txt").write_text("db_pass=secret999\n", encoding="utf-8")
        (self.repo / "new_feature.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
        preload = prompt_cache.build_review_diff_preload(str(self.repo), binary="/usr/local/bin/pi")
        self.assertIn("[GIT DIFF PRELOAD", preload)
        self.assertIn("app.py", preload)
        self.assertIn("Untracked new files:", preload)
        self.assertIn("new_feature.py", preload)
        self.assertNotIn(".env", preload)
        self.assertNotIn("config/secrets/prod.txt", preload)
        self.assertNotIn("sk-1234567890abcdef1234567890", preload)
        self.assertNotIn("super-secret-json-val", preload)
        self.assertNotIn("wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", preload)
        self.assertNotIn("dXNlcjpwYXNz", preload)
        self.assertNotIn("opaque-bearer-xyz987", preload)
        self.assertIn("[REDACTED", preload)

        t0 = 1_700_000_000.0
        r1 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="review-diff", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", round_num=1, now=t0,
        )
        prompt_cache.release_warm_session(
            state_dir=self.state, key=r1["key"], lease_id=r1["lease_id"],
            session_id="rd-1", backend_emitted=True, clean_ok=True,
            context_tokens=20_000, head_sha=r1["head_sha"], dirty_fp=r1["dirty_fp"],
            dirty_paths=r1["dirty_paths"], now=t0 + 10,
        )
        # Simulate Brain fix between Round 1 and Round 2
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 3\n", encoding="utf-8")
        r2 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="review-diff", cwd=str(self.repo),
            backend="pi", model="m", thinking="low", round_num=2, now=t0 + 30,
        )
        self.assertTrue(r2["reused"])
        self.assertEqual(r2["session_id"], "rd-1")
        self.assertIn("app.py", r2["changed_files_delta"])

    def test_unborn_head_to_first_commit_invalidates_warm_session(self) -> None:
        unborn = self.root / "unborn"
        unborn.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=str(unborn), check=True)
        subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(unborn), check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=str(unborn), check=True)
        (unborn / "a.py").write_text("x = 1\n", encoding="utf-8")
        t0 = 1_700_000_000.0
        a1 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="review-diff", cwd=str(unborn),
            backend="pi", model="m", thinking="low", round_num=1, now=t0,
        )
        self.assertEqual(a1["head_sha"], "")
        prompt_cache.release_warm_session(
            state_dir=self.state, key=a1["key"], lease_id=a1["lease_id"],
            session_id="rd-unborn", backend_emitted=True, clean_ok=True,
            context_tokens=5_000, head_sha="", dirty_fp=a1["dirty_fp"], now=t0 + 5,
        )
        subprocess.run(["git", "add", "a.py"], cwd=str(unborn), check=True)
        subprocess.run(["git", "commit", "-q", "-m", "first"], cwd=str(unborn), check=True)
        a2 = prompt_cache.acquire_warm_session(
            state_dir=self.state, scene="review-diff", cwd=str(unborn),
            backend="pi", model="m", thinking="low", round_num=2, now=t0 + 15,
        )
        self.assertFalse(a2["reused"])
        self.assertEqual(a2["reason"], "git_head_changed")


class TestApiCacheAndStickyOrdering(unittest.TestCase):
    def test_anthropic_cache_control_threshold_and_openai_prompt_cache_key(self) -> None:
        # Below 4096 chars -> plain system string (avoid 0-hit no-op)
        _, _, short_body = api_client.build_api_request(
            provider="anthropic", base_url="https://api.anthropic.com", api_key="k",
            model="claude-haiku-4-5", sys_prompt="Short system", user_prompt="Hi", max_tokens=512,
        )
        self.assertIsInstance(short_body["system"], str)

        # Static inlined files >= 4096 chars -> structured block with ephemeral cache_control BEFORE user_prompt
        inlined = "[INLINED_FILES]\n" + ("a = 1\n" * 800)
        full_user = f"{inlined}\n\nExplain a"
        _, _, long_body = api_client.build_api_request(
            provider="anthropic", base_url="https://api.anthropic.com", api_key="k",
            model="claude-haiku-4-5", sys_prompt="System prompt", user_prompt=full_user,
            max_tokens=512, inlined_prefix=inlined,
        )
        self.assertIsInstance(long_body["system"], list)
        user_blocks = long_body["messages"][0]["content"]
        self.assertEqual(user_blocks[0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(user_blocks[1]["text"], "Explain a")

        # Empty sys_prompt in Anthropic structured branch must omit `system` (avoid invalid empty text block)
        _, _, empty_sys_body = api_client.build_api_request(
            provider="anthropic", base_url="https://api.anthropic.com", api_key="k",
            model="claude-haiku-4-5", sys_prompt="", user_prompt=full_user,
            max_tokens=512, inlined_prefix=inlined,
        )
        self.assertNotIn("system", empty_sys_body)

        # OpenAI gets deterministic prompt_cache_key; Ollama /v1 does not
        _, _, oai_body = api_client.build_api_request(
            provider="openai", base_url="https://api.openai.com/v1", api_key="k",
            model="gpt-4o-mini", sys_prompt="s", user_prompt="u", max_tokens=512,
            prompt_cache_key="ao-fast-1234567890abcdef",
        )
        self.assertEqual(oai_body["prompt_cache_key"], "ao-fast-1234567890abcdef")

    def test_role_pool_soft_deprioritizes_explicit_non_sticky_on_tool_scenes(self) -> None:
        pool = [
            {"kind": "route_group", "backend": "pi", "model": "gw/pool", "group_id": "pool", "cache_sticky": False, "capability_band": "mid"},
            {"kind": "direct", "backend": "pi", "model": "deepseek-v3", "capability_band": "mid"},
        ]
        ordered, _, _ = role_pool.select_fallback_candidates(pool, scene="research", requires_tools=True, respect_cooldown=False)
        self.assertEqual(ordered[0]["model"], "deepseek-v3")
        self.assertEqual(ordered[1]["model"], "gw/pool")

        # Single non-sticky candidate is NEVER dropped
        sole, _, _ = role_pool.select_fallback_candidates(pool[:1], scene="research", requires_tools=True, respect_cooldown=False)
        self.assertEqual(len(sole), 1)


if __name__ == "__main__":
    unittest.main()
