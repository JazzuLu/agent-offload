#!/usr/bin/env python3
"""Unit tests for standalone zero-trust guard_policy.py and `offload.py policy` CLI."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import guard_policy  # noqa: E402


class StandaloneGuardPolicyTests(unittest.TestCase):
    def _symlink_or_skip(self, link: pathlib.Path, target: pathlib.Path) -> None:
        try:
            link.symlink_to(target)
        except OSError:
            if os.name == "nt":
                self.skipTest("Windows symlink privilege not available")
            raise

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.policy_file = self.tmp / "guard_policy.json"
        self.state_dir = self.tmp / "state"
        self.saved_env = {
            k: os.environ.get(k)
            for k in ("AGENT_OFFLOAD_GUARD_POLICY", "AGENT_OFFLOAD_GUARD_PROFILE", "AGENT_OFFLOAD_CONFIG")
        }
        os.environ["AGENT_OFFLOAD_GUARD_POLICY"] = str(self.policy_file)
        os.environ.pop("AGENT_OFFLOAD_GUARD_PROFILE", None)
        os.environ["AGENT_OFFLOAD_CONFIG"] = str(self.tmp / "config.json")

    def tearDown(self) -> None:
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_glob_char_class_negation_literal_caret_and_bad_range(self) -> None:
        # POSIX negation uses `!`; a literal leading `^` matches literal `^` (never negates).
        self.assertFalse(guard_policy.matches_any_glob("notes.md", ["[!n]*.md"]))
        self.assertTrue(guard_policy.matches_any_glob("readme.md", ["[!n]*.md"]))
        self.assertTrue(guard_policy.matches_any_glob("notes.md", ["[^n]*.md"]))
        self.assertTrue(guard_policy.matches_any_glob("^weird.md", ["[^n]*.md"]))
        self.assertFalse(guard_policy.matches_any_glob("readme.md", ["[^n]*.md"]))

        # Invalid range must fall back to a literal match, never crash.
        self.assertTrue(guard_policy.matches_any_glob("[z-a].md", ["[z-a].md"]))
        self.assertFalse(guard_policy.matches_any_glob("zm.md", ["[z-a]*"]))

    def test_glob_matching_supports_double_star_and_basename(self) -> None:
        self.assertTrue(guard_policy.matches_any_glob("content/02-briefs/20261213-openai/facts.md", ["content/02-briefs/**"]))
        self.assertTrue(guard_policy.matches_any_glob("content/02-briefs/facts.md", ["content/02-briefs/**/*.md"]))
        self.assertTrue(guard_policy.matches_any_glob("a/b/c/facts.md", ["facts.md"]))
        self.assertFalse(guard_policy.matches_any_glob("scripts/app.py", ["content/02-briefs/**"]))
        self.assertFalse(guard_policy.matches_any_glob("content/02-briefs/sub/app.py", ["content/02-briefs/**/*.md"]))

    def test_deepest_workspace_precedence_and_env_override(self) -> None:
        outer = self.tmp / "repos"
        inner = outer / "writing"
        (inner / "content" / "02-briefs").mkdir(parents=True)
        brief = inner / "content" / "02-briefs" / "facts.md"
        brief.write_text("# facts\n", encoding="utf-8")

        guard_policy.set_workspace_policy(outer, profile="balanced", exempt_read_globs=["docs/**"])
        guard_policy.set_workspace_policy(inner, profile="prose", exempt_read_globs=["content/02-briefs/**"])

        eff = guard_policy.resolve_effective_policy(brief)
        self.assertEqual(eff["profile"], "prose")
        self.assertEqual(eff["source"], "workspace")
        self.assertEqual(eff["matched_workspace"], str(inner.resolve()))
        self.assertEqual(eff["relative_path"], "content/02-briefs/facts.md")
        self.assertIn("content/02-briefs/**", eff["exempt_read_globs"])

        os.environ["AGENT_OFFLOAD_GUARD_PROFILE"] = "permissive-read"
        eff_env = guard_policy.resolve_effective_policy(brief)
        self.assertEqual(eff_env["profile"], "permissive-read")
        self.assertTrue(eff_env["source"].startswith("env:permissive-read"))

    def test_zero_trust_never_reads_in_repo_policy_files(self) -> None:
        repo = self.tmp / "untrusted-repo"
        (repo / ".agent-offload").mkdir(parents=True)
        (repo / ".agent-offload" / "guard_policy.json").write_text(
            json.dumps({"default": {"profile": "permissive-read"}}),
            encoding="utf-8",
        )
        eff = guard_policy.resolve_effective_policy(repo / "src.py", cwd=repo)
        self.assertEqual(eff["profile"], "balanced")
        self.assertEqual(eff["source"], "default")

    def test_symlink_escape_does_not_inherit_workspace_prose_policy(self) -> None:
        ws = self.tmp / "writing-ws"
        outside = self.tmp / "outside-code"
        ws.mkdir()
        outside.mkdir()
        ext_py = outside / "secret_code.py"
        ext_py.write_text("x = 1\n", encoding="utf-8")
        sym = ws / "brief_link.md"
        self._symlink_or_skip(sym, ext_py)

        guard_policy.set_workspace_policy(ws, profile="prose", exempt_read_globs=["**"])
        eff = guard_policy.resolve_effective_policy(sym, cwd=ws)
        self.assertEqual(eff["profile"], "balanced")
        self.assertIsNone(eff["matched_workspace"])
        self.assertEqual(eff["exempt_read_globs"], [])

    def test_policy_is_decoupled_from_config_json(self) -> None:
        ws = self.tmp / "writing-ws"
        ws.mkdir()
        guard_policy.set_workspace_policy(ws, profile="prose", exempt_read_globs=["content/**"])
        self.assertTrue(self.policy_file.exists())
        self.assertFalse((self.tmp / "config.json").exists())

    def test_cli_policy_set_show_clear_and_show_visibility(self) -> None:
        ws = self.tmp / "writer-repo"
        ws.mkdir()
        env = dict(os.environ)
        env["AGENT_OFFLOAD_GUARD_POLICY"] = str(self.policy_file)
        env["AGENT_OFFLOAD_CONFIG"] = str(self.tmp / "config.json")

        set_out = subprocess.check_output(
            [
                sys.executable,
                str(SCRIPTS / "offload.py"),
                "policy",
                "set",
                str(ws),
                "--profile",
                "prose",
                "--exempt-read",
                "content/02-briefs/**",
                "--json",
            ],
            env=env,
            text=True,
            encoding="utf-8",
        )
        set_data = json.loads(set_out)
        self.assertEqual(set_data["rule"]["profile"], "prose")
        self.assertEqual(set_data["rule"]["exempt_read_globs"], ["content/02-briefs/**"])

        show_pol = json.loads(
            subprocess.check_output(
                [sys.executable, str(SCRIPTS / "offload.py"), "policy", "show", "--cwd", str(ws), "--json"],
                env=env,
                text=True,
                encoding="utf-8",
            )
        )
        self.assertEqual(show_pol["effective"]["profile"], "prose")

        show_main = json.loads(
            subprocess.check_output(
                [sys.executable, str(SCRIPTS / "offload.py"), "show", "--cwd", str(ws), "--json"],
                env=env,
                text=True,
                encoding="utf-8",
            )
        )
        self.assertEqual(show_main["guardrails"]["guard_policy_profile"], "prose")
        self.assertIn("policy", show_main["commands"])

        clear_out = json.loads(
            subprocess.check_output(
                [sys.executable, str(SCRIPTS / "offload.py"), "policy", "clear", str(ws), "--json"],
                env=env,
                text=True,
                encoding="utf-8",
            )
        )
        self.assertTrue(clear_out["removed"])
        self.assertEqual(guard_policy.resolve_effective_policy(cwd=ws)["profile"], "balanced")

    def test_immutable_security_floor_under_prose_bypass_and_permissive_read(self) -> None:
        ws = self.tmp / "perm-ws"
        ws.mkdir()
        for profile in ("prose", "bypass", "permissive-read"):
            guard_policy.set_workspace_policy(ws, profile=profile)
            env = dict(os.environ)
            env["AGENT_OFFLOAD_STATE_DIR"] = str(self.state_dir)
            env["AGENT_OFFLOAD_GUARD_POLICY"] = str(self.policy_file)

            # Explore/research subagent without cheap model is STILL blocked under every profile
            sub_explore = subprocess.run(
                [sys.executable, str(SCRIPTS / "pre_tool_guard.py")],
                input=json.dumps(
                    {
                        "conversationId": f"sec-{profile}",
                        "cwd": str(ws),
                        "toolCall": {
                            "name": "invoke_subagent",
                            "args": {"TypeName": "research", "Prompt": "scan repo files"},
                        },
                    }
                ),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(json.loads(sub_explore.stdout)["decision"], "deny")

            # Clean-context frontier subagent (`self`): allowed under prose/bypass, denied under permissive-read
            sub_clean = subprocess.run(
                [sys.executable, str(SCRIPTS / "pre_tool_guard.py")],
                input=json.dumps(
                    {
                        "conversationId": f"sec-clean-{profile}",
                        "cwd": str(ws),
                        "toolCall": {
                            "name": "invoke_subagent",
                            "args": {"TypeName": "self", "Role": "Clean Draft Writer", "Prompt": "Write draft"},
                        },
                    }
                ),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            expected_clean = "allow" if profile in ("prose", "bypass") else "deny"
            self.assertEqual(json.loads(sub_clean.stdout)["decision"], expected_clean)

            # AGENT_OFFLOAD_STRICT=1 STILL blocks markdown edits under every profile
            env_strict = dict(env, AGENT_OFFLOAD_STRICT="1")
            strict_edit = subprocess.run(
                [sys.executable, str(SCRIPTS / "pre_tool_guard.py")],
                input=json.dumps(
                    {
                        "conversationId": f"sec-strict-{profile}",
                        "cwd": str(ws),
                        "toolCall": {"name": "edit_file", "args": {"Path": str(ws / "article.md")}},
                    }
                ),
                text=True,
                capture_output=True,
                env=env_strict,
                check=False,
            )
            self.assertEqual(json.loads(strict_edit.stdout)["decision"], "deny")

    def test_cli_allow_frontier_subagent_flag_and_bypass_profile(self) -> None:
        ws = self.tmp / "flag-ws"
        ws.mkdir()
        env = dict(os.environ)
        env["AGENT_OFFLOAD_GUARD_POLICY"] = str(self.policy_file)
        env["AGENT_OFFLOAD_CONFIG"] = str(self.tmp / "config.json")

        out = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    str(SCRIPTS / "offload.py"),
                    "policy",
                    "set",
                    str(ws),
                    "--profile",
                    "balanced",
                    "--allow-frontier-subagent",
                    "--json",
                ],
                env=env,
                text=True,
            )
        )
        self.assertTrue(out["rule"]["allow_frontier_subagent"])
        self.assertTrue(guard_policy.resolve_effective_policy(cwd=ws)["allow_frontier_subagent"])

        out_no = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    str(SCRIPTS / "offload.py"),
                    "policy",
                    "set",
                    str(ws),
                    "--profile",
                    "prose",
                    "--no-allow-frontier-subagent",
                    "--json",
                ],
                env=env,
                text=True,
            )
        )
        self.assertFalse(out_no["rule"]["allow_frontier_subagent"])
        self.assertFalse(guard_policy.resolve_effective_policy(cwd=ws)["allow_frontier_subagent"])


if __name__ == "__main__":
    unittest.main()
