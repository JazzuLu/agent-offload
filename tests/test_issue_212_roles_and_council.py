#!/usr/bin/env python3
"""Unit tests for Issue #212 (M2-2): 8-role Built-in Role Pack & shared-round multi-role council."""

from __future__ import annotations

import io
import json
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import backends  # noqa: E402
import council  # noqa: E402
import job_store  # noqa: E402
import offload  # noqa: E402
import plugin_registry  # noqa: E402
import runner  # noqa: E402
import scenes  # noqa: E402


class TestBuiltinRolePackAndAliases(unittest.TestCase):
    def test_eight_builtin_roles_and_ux_ui_review_frontmatter(self) -> None:
        roles = plugin_registry.list_builtin_roles()
        role_ids = [r["id"] for r in roles]
        self.assertEqual(
            role_ids,
            [
                "builtin/researcher",
                "builtin/builder",
                "builtin/fast-worker",
                "builtin/architect",
                "builtin/code-reviewer",
                "builtin/plan-checker",
                "builtin/ux-ui-reviewer",
                "builtin/fact-checker",
            ],
        )

        all_scenes = scenes.load_all_scenes()
        for slug in (
            "research",
            "exec",
            "fast",
            "independent-plan",
            "review-diff",
            "check-plan",
            "ux-ui-review",
            "fact-check",
        ):
            self.assertIn(slug, all_scenes)

        for query in ("ux-ui-review", "ux-ui-reviewer", "builtin/ux-ui-reviewer"):
            spec = scenes.get_scene(query)
            self.assertEqual(spec.name, "ux-ui-review", query)
            self.assertEqual(spec.access, "read")
            self.assertEqual(spec.trust, "read")
            self.assertEqual(spec.max_rounds, 2)
            self.assertEqual(spec.role_id, "builtin/ux-ui-reviewer")
            self.assertEqual(spec.role_family, "reviewer")
            self.assertTrue(spec.review_compatible)
            self.assertEqual(spec.preferred_role_pool, "review_pool")
            self.assertEqual(spec.output_contract, "severity_findings_v1")

        code_rev = scenes.get_scene("builtin/code-reviewer")
        self.assertEqual(code_rev.name, "review-diff")
        self.assertEqual(code_rev.role_id, "builtin/code-reviewer")

    def test_builtin_role_toggle_disables_and_reenables(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = pathlib.Path(td)
            plugin_registry.set_plugin_enabled("builtin/ux-ui-reviewer", False, config_dir=cfg_dir)
            with self.assertRaises(ValueError) as ctx:
                scenes.get_scene("ux-ui-review", config_dir=cfg_dir)
            self.assertIn("[CONFIG_ERROR]", str(ctx.exception))
            self.assertIn("builtin/ux-ui-reviewer", str(ctx.exception))

            plugin_registry.set_plugin_enabled("builtin/ux-ui-reviewer", True, config_dir=cfg_dir)
            spec = scenes.get_scene("ux-ui-review", config_dir=cfg_dir)
            self.assertEqual(spec.name, "ux-ui-review")

    def test_pack_spec_review_resolution_and_fail_closed(self) -> None:
        for raw in ("builtin/pack-spec-review", "pack-spec-review"):
            info = plugin_registry.resolve_pack_roles(raw)
            self.assertEqual(info["pack_id"], "builtin/pack-spec-review")
            self.assertEqual(
                info["members"],
                [
                    "builtin/architect",
                    "builtin/plan-checker",
                    "builtin/code-reviewer",
                    "builtin/ux-ui-reviewer",
                ],
            )
            self.assertEqual(
                info["slugs"],
                ["independent-plan", "check-plan", "review-diff", "ux-ui-review"],
            )

        for bad in ("", "nonexistent/pack", "builtin/ux-ui-reviewer", "plugin:../bad"):
            with self.assertRaises(ValueError) as ctx:
                plugin_registry.resolve_pack_roles(bad)
            self.assertIn("[CONFIG_ERROR]", str(ctx.exception), bad)


class TestSharedRoundMultiRoleCouncil(unittest.TestCase):
    def _fake_result(self, *, scene: str, backend: str, model: str, ok: bool = True, text: str = "NO_ISSUES_FOUND") -> runner.OffloadResult:
        return runner.OffloadResult(
            ok=ok,
            scene=scene,
            access="read",
            backend=backend,
            model=model,
            thinking="medium",
            text=text,
            duration_ms=120,
            turns=2,
            tool_calls=1,
            cost_usd=0.01,
            shielded_tokens=2000,
        )

    def test_pack_spec_review_shares_single_round_increment_and_enforces_max_rounds_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work_dir = pathlib.Path(td) / "repo"
            state_dir = pathlib.Path(td) / "state"
            work_dir.mkdir()
            state_dir.mkdir()

            user_cfg = {
                "role_pool": {
                    "review_pool": ["pi:deepseek-v3", "opencode:qwen3-coder"],
                }
            }
            calls: list[dict[str, object]] = []

            def fake_run_offload(**kwargs):
                calls.append(dict(kwargs))
                return self._fake_result(
                    scene=str(kwargs["scene"]),
                    backend=str(kwargs["backend"]),
                    model=str(kwargs["model"]),
                )

            old_state = job_store.STATE_DIR
            job_store.STATE_DIR = state_dir
            try:
                with mock.patch.object(backends, "load_user_config", return_value=user_cfg), \
                     mock.patch.object(runner, "run_offload", side_effect=fake_run_offload):
                    # Round 1: 4 parallel roles -> ONLY 1 round increment in rounds.json!
                    res1 = council.run_council_review(
                        "Audit the v2.0 plugin spec",
                        cwd=str(work_dir),
                        pack="builtin/pack-spec-review",
                    )
                    self.assertTrue(res1.ok)
                    self.assertEqual(res1.round_num, 1)
                    self.assertEqual(res1.max_rounds, 2)
                    self.assertEqual(len(calls), 4)
                    self.assertEqual(
                        {c["scene"] for c in calls},
                        {"independent-plan", "check-plan", "review-diff", "ux-ui-review"},
                    )
                    for c in calls:
                        self.assertTrue(c["_skip_round_check"])
                        self.assertEqual(c["_round_num"], 1)
                        self.assertIn("YAGNI", str(c["prompt"]))

                    # Verify heterogeneous cycling across the 2 distinct families (2 deepseek + 2 qwen)
                    models_used = [c["model"] for c in calls]
                    self.assertEqual(models_used.count("deepseek-v3"), 2)
                    self.assertEqual(models_used.count("qwen3-coder"), 2)

                    # Verify rounds.json incremented by exactly 1 (not 4)
                    rkey = runner._round_key("committee:builtin/pack-spec-review", str(work_dir), None)
                    self.assertEqual(runner.peek_round_count(rkey), 1)

                    rendered = res1.format_for_brain()
                    self.assertIn("Multi-Role Review Committee (Round 1/2 · 4 roles)", rendered)
                    self.assertIn("### Role: builtin/ux-ui-reviewer (ux-ui-review)", rendered)

                    # Round 2: runs 4 roles cleanly, counter becomes 2
                    calls.clear()
                    res2 = council.run_council_review(
                        "Verify Round 2 fixes",
                        cwd=str(work_dir),
                        pack="builtin/pack-spec-review",
                    )
                    self.assertTrue(res2.ok)
                    self.assertEqual(res2.round_num, 2)
                    self.assertEqual(len(calls), 4)
                    self.assertTrue(all(c["_round_num"] == 2 for c in calls))
                    self.assertEqual(runner.peek_round_count(rkey), 2)

                    # Round 3: blocked by max_rounds=2, 0 workers spawned
                    calls.clear()
                    res3 = council.run_council_review(
                        "Attempt Round 3",
                        cwd=str(work_dir),
                        pack="builtin/pack-spec-review",
                    )
                    self.assertFalse(res3.ok)
                    self.assertEqual(res3.error, "max_rounds_exceeded")
                    self.assertEqual(len(calls), 0)
                    self.assertIn("[MAX_ROUNDS_EXCEEDED]", res3.format_for_brain())
            finally:
                job_store.STATE_DIR = old_state

    def test_all_failed_committee_refunds_shared_round(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work_dir = pathlib.Path(td) / "repo"
            state_dir = pathlib.Path(td) / "state"
            work_dir.mkdir()
            state_dir.mkdir()

            user_cfg = {"role_pool": {"review_pool": ["pi:deepseek-v3", "opencode:qwen3-coder"]}}

            def fake_fail(**kwargs):
                return self._fake_result(
                    scene=str(kwargs["scene"]),
                    backend=str(kwargs["backend"]),
                    model=str(kwargs["model"]),
                    ok=False,
                    text="boom",
                )

            old_state = job_store.STATE_DIR
            job_store.STATE_DIR = state_dir
            try:
                with mock.patch.object(backends, "load_user_config", return_value=user_cfg), \
                     mock.patch.object(runner, "run_offload", side_effect=fake_fail):
                    res = council.run_council_review(
                        "Audit",
                        cwd=str(work_dir),
                        roles=["code-reviewer", "ux-ui-reviewer"],
                    )
                    self.assertFalse(res.ok)
                    self.assertEqual(res.error, "council_all_failed")
                    rkey = runner._round_key("committee:review-diff,ux-ui-review", str(work_dir), None)
                    self.assertEqual(runner.peek_round_count(rkey), 0)
            finally:
                job_store.STATE_DIR = old_state

    def test_write_roles_rejected_fail_closed_in_committee(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for bad_role in ("builder", "exec", "builtin/builder", "fact-check", "builtin/fact-checker"):
                with mock.patch.object(runner, "run_offload") as m_run:
                    with self.assertRaises(runner.OffloadPolicyError) as ctx:
                        council.run_council_review("Audit", cwd=td, roles=[bad_role])
                    self.assertIn("[CONFIG_ERROR]", str(ctx.exception), bad_role)
                    m_run.assert_not_called()


class TestCliRoleAndPackRouting(unittest.TestCase):
    def test_cli_pack_routes_to_council_and_conflicting_scene_role_fails(self) -> None:
        fake_cres = council.CouncilResult(
            ok=True,
            scene="committee:builtin/pack-spec-review",
            round_num=1,
            max_rounds=2,
            agreement="unanimous_pass",
            reviewers=[],
        )
        with mock.patch.object(council, "run_council_review", return_value=fake_cres) as m_council, \
             mock.patch.object(sys, "argv", ["offload.py", "run", "--pack", "builtin/pack-spec-review", "-p", "audit", "--json"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = offload._cli()
            self.assertEqual(rc, 0)
            m_council.assert_called_once()
            _, kwargs = m_council.call_args
            self.assertEqual(kwargs.get("pack"), "builtin/pack-spec-review")
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["scene"], "committee:builtin/pack-spec-review")

        # Conflicting --scene and --role fails closed
        err_buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["offload.py", "run", "--scene", "research", "--role", "ux-ui-review", "-p", "hi"]), \
             redirect_stderr(err_buf):
            rc_err = offload._cli()
        self.assertNotEqual(rc_err, 0)
        self.assertIn("[CONFIG_ERROR]", err_buf.getvalue())

    def test_cli_roles_flag_splits_comma_list(self) -> None:
        fake_cres = council.CouncilResult(
            ok=True,
            scene="committee:check-plan,ux-ui-review",
            round_num=1,
            max_rounds=2,
            agreement="unanimous_pass",
            reviewers=[],
        )
        with mock.patch.object(council, "run_council_review", return_value=fake_cres) as m_council, \
             mock.patch.object(sys, "argv", ["offload.py", "run", "--roles", "plan-checker,ux-ui-reviewer", "-p", "audit", "--json"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = offload._cli()
            self.assertEqual(rc, 0)
            _, kwargs = m_council.call_args
            self.assertEqual(kwargs.get("roles"), ["plan-checker", "ux-ui-reviewer"])
            self.assertIsNone(kwargs.get("pack"))


if __name__ == "__main__":
    unittest.main()
