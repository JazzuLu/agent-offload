"""Unit tests for Issue #80: Opt-in native `ao-exec` scoped-write enforcement."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import host_compiler  # noqa: E402
import pre_tool_guard  # noqa: E402

OFFLOAD_SCRIPT = ROOT / "scripts" / "offload.py"


def _run_git(cwd: pathlib.Path, *args: str) -> None:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "AO Test")
    env.setdefault("GIT_AUTHOR_EMAIL", "test@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "AO Test")
    env.setdefault("GIT_COMMITTER_EMAIL", "test@example.com")
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
        timeout=20,
    )


class NativeExecScopedWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state_dir = self.tmp / "state"
        self.state_dir.mkdir()
        self.manifest = self.tmp / "config" / "native_agents.json"
        self.policy = self.tmp / "config" / "guard_policy.json"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "scripts" / "b.py").write_text("y = 2\n", encoding="utf-8")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _patch_env(self):
        return mock.patch.multiple(
            pre_tool_guard,
            STATE_DIR=self.state_dir,
        )

    def _env_overrides(self) -> dict[str, str]:
        return {
            "AGENT_OFFLOAD_NATIVE_MANIFEST": str(self.manifest),
            "AGENT_OFFLOAD_GUARD_POLICY": str(self.policy),
            "AGENT_OFFLOAD_STATE_DIR": str(self.state_dir),
            "AGENT_OFFLOAD_STATE_ROOT": str(self.tmp / "state_root"),
        }

    def test_opt_in_include_exec_compilation_across_hosts_and_hard_rejects(self) -> None:
        # 1) Hard rejects: antigravity, subagent-only, wire_hooks=False, and exec without include_exec
        with self.assertRaises(ValueError):
            host_compiler.init_host(
                "antigravity",
                include_exec=True,
                home_dir=self.home,
                manifest_path=self.manifest,
                policy_path=self.policy,
                plugin_root=ROOT,
            )
        with self.assertRaises(ValueError):
            host_compiler.init_host(
                "cursor",
                include_exec=True,
                hook_profile="subagent-only",
                home_dir=self.home,
                manifest_path=self.manifest,
                policy_path=self.policy,
                plugin_root=ROOT,
            )
        with self.assertRaises(ValueError):
            host_compiler.init_host(
                "claude-code",
                include_exec=True,
                wire_hooks=False,
                home_dir=self.home,
                manifest_path=self.manifest,
                policy_path=self.policy,
                plugin_root=ROOT,
            )

        # 2) Compile cursor, claude-code, and codex with --include-exec
        cur = host_compiler.init_host(
            "cursor",
            include_exec=True,
            scene_models=["exec=fast"],
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertTrue(cur["ok"])
        cur_exec = self.home / ".cursor" / "agents" / "ao-exec.md"
        self.assertTrue(cur_exec.is_file())
        cur_txt = cur_exec.read_text(encoding="utf-8")
        self.assertIn("readonly: false", cur_txt)
        self.assertIn("Owned files:", cur_txt)
        self.assertIn("⚡ AO-Native: exec (cursor/fast)", cur_txt)

        cc = host_compiler.init_host(
            "claude-code",
            include_exec=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertTrue(cc["ok"])
        cc_exec = self.home / ".claude" / "agents" / "ao-exec.md"
        cc_txt = cc_exec.read_text(encoding="utf-8")
        self.assertIn("tools: Read, Grep, Glob, Edit, MultiEdit, Write, Bash", cc_txt)
        self.assertIn("disallowedTools: Agent, Task", cc_txt)

        cx = host_compiler.init_host(
            "codex",
            include_exec=True,
            scene_models=["exec=gpt-5.4-mini"],
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertTrue(cx["ok"])
        cx_exec = self.home / ".codex" / "agents" / "ao-exec.toml"
        cx_txt = cx_exec.read_text(encoding="utf-8")
        self.assertIn('sandbox_mode = "workspace-write"', cx_txt)

        # 3) Zero-trust verification passes for ao-exec under hook_profile=full, fails if downgraded or tampered
        for h in ("cursor", "claude-code", "codex"):
            ok, reason, rec = host_compiler.verify_native_agent(
                h, "ao-exec", cwd=self.repo, manifest_path=self.manifest
            )
            self.assertTrue(ok, f"{h}: {reason}")
            assert rec is not None
            self.assertFalse(rec["readonly"])
            self.assertEqual(rec["access"], "write")
            self.assertEqual(rec["trust"], "scoped-write")

        # Downgrading host hook_profile in manifest to subagent-only MUST fail closed
        raw_m = json.loads(self.manifest.read_text(encoding="utf-8"))
        raw_m["hosts"]["cursor"]["hook_profile"] = "subagent-only"
        self.manifest.write_text(json.dumps(raw_m, indent=2), encoding="utf-8")
        ok_down, rsn_down, _ = host_compiler.verify_native_agent(
            "cursor", "ao-exec", cwd=self.repo, manifest_path=self.manifest
        )
        self.assertFalse(ok_down)
        self.assertIn("UNTRUSTED_NATIVE_AGENT", rsn_down)

        # Flipping a read-only agent (ao-research) to readonly=False MUST still fail closed!
        raw_m["hosts"]["cursor"]["hook_profile"] = "full"
        raw_m["agents"]["cursor:ao-research"]["readonly"] = False
        self.manifest.write_text(json.dumps(raw_m, indent=2), encoding="utf-8")
        ok_ro, rsn_ro, _ = host_compiler.verify_native_agent(
            "cursor", "ao-research", cwd=self.repo, manifest_path=self.manifest
        )
        self.assertFalse(ok_ro)
        self.assertIn("UNTRUSTED_NATIVE_AGENT", rsn_ro)

        # Re-init without --include-exec removes stale ao-exec cleanly
        host_compiler.init_host(
            "cursor",
            include_exec=False,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertFalse(cur_exec.exists())

    def test_scope_declaration_validation_and_symlink_escape_blocked(self) -> None:
        host_compiler.init_host(
            "claude-code",
            include_exec=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        with self._patch_env(), mock.patch.dict(os.environ, self._env_overrides(), clear=False):
            # Missing Owned files -> denied [SCOPED_WRITE_REQUIRED]
            resp_missing = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": "Fix scripts/a.py please"},
            })
            self.assertEqual(resp_missing["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_REQUIRED", resp_missing["hookSpecificOutput"]["permissionDecisionReason"])

            # Wildcard scope -> denied
            resp_wild = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": "Goal: edit.\nOwned files: scripts/*.py"},
            })
            self.assertEqual(resp_wild["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_REQUIRED", resp_wild["hookSpecificOutput"]["permissionDecisionReason"])

            # Traversal outside workspace -> denied
            resp_esc = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": "Owned files: ../outside.py"},
            })
            self.assertEqual(resp_esc["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", resp_esc["hookSpecificOutput"]["permissionDecisionReason"])

            # Sensitive path (.env / .git/config) -> denied
            for bad_path in (".env", ".git/config"):
                resp_sens = pre_tool_guard.evaluate_payload({
                    "hook_event_name": "PreToolUse",
                    "session_id": "s1",
                    "cwd": str(self.repo),
                    "tool_name": "Agent",
                    "tool_input": {"subagent_type": "ao-exec", "prompt": f"Owned files: {bad_path}"},
                })
                self.assertEqual(resp_sens["hookSpecificOutput"]["permissionDecision"], "deny", bad_path)
                self.assertIn("SCOPED_WRITE_VIOLATION", resp_sens["hookSpecificOutput"]["permissionDecisionReason"])

            # Symlink directory pointing outside workspace -> new file inside symlink MUST be blocked!
            outside_dir = self.tmp / "outside"
            outside_dir.mkdir()
            sym_dir = self.repo / "escape_link"
            try:
                sym_dir.symlink_to(outside_dir, target_is_directory=True)
            except OSError:
                sym_dir = None
            if sym_dir is not None:
                resp_sym = pre_tool_guard.evaluate_payload({
                    "hook_event_name": "PreToolUse",
                    "session_id": "s1",
                    "cwd": str(self.repo),
                    "tool_name": "Agent",
                    "tool_input": {"subagent_type": "ao-exec", "prompt": "Owned files: escape_link/new_secret.py"},
                })
                self.assertEqual(resp_sym["hookSpecificOutput"]["permissionDecision"], "deny")
                self.assertIn("SCOPED_WRITE_VIOLATION", resp_sym["hookSpecificOutput"]["permissionDecisionReason"])

    def test_pre_tool_scoped_write_multiedit_patch_shell_and_parallel_overlap(self) -> None:
        host_compiler.init_host(
            "claude-code",
            include_exec=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        host_compiler.init_host(
            "codex",
            include_exec=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        with self._patch_env(), mock.patch.dict(os.environ, self._env_overrides(), clear=False):
            # 1) Dispatch ao-exec scoped ONLY to scripts/a.py and tests/test_a.py
            prompt = "Goal: update a.\nOwned files: scripts/a.py, tests/test_a.py\nVerify: python3 -m unittest"
            r_disp = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s2",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": prompt},
            })
            self.assertEqual(r_disp["hookSpecificOutput"]["permissionDecision"], "allow", r_disp)

            # 2) Parallel dispatch overlapping scripts/a.py MUST be denied [PARALLEL_WRITE_OVERLAP]
            r_ov = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s2",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": "Owned files: scripts/a.py"},
            })
            self.assertEqual(r_ov["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("PARALLEL_WRITE_OVERLAP", r_ov["hookSpecificOutput"]["permissionDecisionReason"])

            # 3) Bind via SubagentStart with agent_id="exec-1"
            r_start = pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s2",
                "agent_id": "exec-1",
                "cwd": str(self.repo),
                "subagent_type": "ao-exec",
                "prompt": prompt,
            })
            self.assertEqual(r_start["hookSpecificOutput"]["permissionDecision"], "allow")

            # 4) In-scope Edit -> allowed
            r_in = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s2",
                "agent_id": "exec-1",
                "cwd": str(self.repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(self.repo / "scripts" / "a.py"), "old_string": "x = 1", "new_string": "x = 2"},
            })
            self.assertEqual(r_in["hookSpecificOutput"]["permissionDecision"], "allow")

            # 5) Out-of-scope Edit (scripts/b.py) -> DENIED fail-closed even though subagent context!
            r_out = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s2",
                "agent_id": "exec-1",
                "cwd": str(self.repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(self.repo / "scripts" / "b.py"), "old_string": "y = 2", "new_string": "y = 9"},
            })
            self.assertEqual(r_out["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_out["hookSpecificOutput"]["permissionDecisionReason"])

            # 6) MultiEdit touching in-scope a.py AND out-of-scope b.py -> DENIED!
            r_multi = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s2",
                "agent_id": "exec-1",
                "cwd": str(self.repo),
                "tool_name": "MultiEdit",
                "tool_input": {
                    "edits": [
                        {"file_path": "scripts/a.py", "old_string": "1", "new_string": "2"},
                        {"file_path": "scripts/b.py", "old_string": "2", "new_string": "3"},
                    ]
                },
            })
            self.assertEqual(r_multi["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_multi["hookSpecificOutput"]["permissionDecisionReason"])

            # 7) Safe verification shell commands -> allowed; mutating/redirection/inline-script shell -> denied!
            for ok_cmd in (
                "git status",
                "python3 -m unittest tests/test_a.py -v",
                "python3 -m py_compile scripts/a.py",
                "ruff check scripts/a.py",
                "npx tsc --noEmit",
            ):
                r_sh_ok = pre_tool_guard.evaluate_payload({
                    "hook_event_name": "PreToolUse",
                    "session_id": "s2",
                    "agent_id": "exec-1",
                    "cwd": str(self.repo),
                    "tool_name": "Bash",
                    "tool_input": {"command": ok_cmd},
                })
                self.assertEqual(r_sh_ok["hookSpecificOutput"]["permissionDecision"], "allow", ok_cmd)

            for bad_cmd in (
                "echo pwn > scripts/b.py",
                "rm -f scripts/a.py",
                "python3 -c \"open('scripts/b.py','w').write('x')\"",
                "git push origin main",
                "ruff check --fix scripts/a.py",
                "python3 -m unittest && echo x > scripts/b.py",
            ):
                r_sh_bad = pre_tool_guard.evaluate_payload({
                    "hook_event_name": "PreToolUse",
                    "session_id": "s2",
                    "agent_id": "exec-1",
                    "cwd": str(self.repo),
                    "tool_name": "Bash",
                    "tool_input": {"command": bad_cmd},
                })
                self.assertEqual(r_sh_bad["hookSpecificOutput"]["permissionDecision"], "deny", bad_cmd)
                self.assertIn("SCOPED_WRITE_VIOLATION", r_sh_bad["hookSpecificOutput"]["permissionDecisionReason"])

            # 8) Disjoint parallel ao-exec (scripts/b.py) is allowed on Codex (PreToolUse-only without SubagentStart!)
            r_cx_disp = pre_tool_guard.evaluate_payload({
                "session_id": "s-codex",
                "cwd": str(self.repo),
                "tool_name": "spawn_agent",
                "tool_input": {"agent_type": "ao-exec", "prompt": "Owned files: scripts/b.py"},
            })
            self.assertEqual(r_cx_disp["decision"], "allow", r_cx_disp)

            # First apply_patch from Codex child claims pending scope and blocks out-of-scope file
            bad_patch = "*** Begin Patch\n*** Update File: scripts/b.py\n@@\n-y = 2\n+y = 3\n*** Update File: scripts/a.py\n@@\n-x = 1\n+x = 9\n*** End Patch\n"
            r_cx_patch = pre_tool_guard.evaluate_payload({
                "session_id": "s-codex",
                "agent_id": "codex-child-1",
                "cwd": str(self.repo),
                "tool_name": "apply_patch",
                "tool_input": {"patch": bad_patch},
            })
            self.assertEqual(r_cx_patch["decision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_cx_patch["reason"])

    def test_layer3_subagent_stop_snapshot_audit_and_post_tool_audit(self) -> None:
        _run_git(self.repo, "init", "-b", "main")
        _run_git(self.repo, "add", ".")
        _run_git(self.repo, "commit", "-m", "init")

        host_compiler.init_host(
            "claude-code",
            include_exec=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        with self._patch_env(), mock.patch.dict(os.environ, self._env_overrides(), clear=False):
            # 1) Clean in-scope edit -> SubagentStop approves cleanly
            pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s-snap",
                "agent_id": "exec-clean",
                "cwd": str(self.repo),
                "subagent_type": "ao-exec",
                "prompt": "Owned files: scripts/a.py",
            })
            (self.repo / "scripts" / "a.py").write_text("x = 42\n", encoding="utf-8")
            r_stop_ok = pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStop",
                "session_id": "s-snap",
                "agent_id": "exec-clean",
                "cwd": str(self.repo),
            })
            self.assertEqual(r_stop_ok.get("decision"), "approve", r_stop_ok)

            # 2) Rogue out-of-scope disk modification -> PostToolUse & SubagentStop Layer-3 catch it!
            pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s-snap",
                "agent_id": "exec-rogue",
                "cwd": str(self.repo),
                "subagent_type": "ao-exec",
                "prompt": "Owned files: scripts/a.py",
            })
            r_post = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PostToolUse",
                "session_id": "s-snap",
                "agent_id": "exec-rogue",
                "cwd": str(self.repo),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.repo / "scripts" / "b.py")},
            })
            self.assertEqual(r_post.get("decision"), "block")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_post.get("reason", ""))

            (self.repo / "scripts" / "b.py").write_text("y = 999\n", encoding="utf-8")
            r_stop_bad = pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStop",
                "session_id": "s-snap",
                "agent_id": "exec-rogue",
                "cwd": str(self.repo),
            })
            self.assertEqual(r_stop_bad.get("decision"), "block", r_stop_bad)
            self.assertIn("SCOPED_WRITE_VIOLATION", r_stop_bad.get("reason", ""))
            self.assertIn("scripts/b.py", r_stop_bad.get("reason", ""))

    def test_cli_init_host_include_exec_dry_run_and_subagent_only_reject(self) -> None:
        env = os.environ.copy()
        env.update(self._env_overrides())
        proc_ok = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "init-host", "cursor", "--include-exec", "--dry-run", "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=15, check=True,
        )
        out = json.loads(proc_ok.stdout)
        self.assertTrue(out["ok"])
        names = [a["name"] for a in out["compiled_agents"]]
        self.assertIn("ao-exec", names)

        proc_bad = subprocess.run(
            [
                sys.executable, str(OFFLOAD_SCRIPT),
                "init-host", "cursor", "--include-exec", "--hook-profile", "subagent-only", "--dry-run",
            ],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=15,
        )
        self.assertNotEqual(proc_bad.returncode, 0)
        self.assertIn("hook-profile full", proc_bad.stderr)

    def test_security_hardening_no_scope_stealing_shell_wrappers_or_ambiguous_parallel(self) -> None:
        host_compiler.init_host(
            "claude-code",
            include_exec=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        with self._patch_env(), mock.patch.dict(os.environ, self._env_overrides(), clear=False):
            # 1) Parallel ao-research SubagentStart MUST NOT steal ao-exec's pending scope!
            r_exec = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s-steal",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": "Owned files: scripts/a.py"},
            })
            self.assertEqual(r_exec["hookSpecificOutput"]["permissionDecision"], "allow")

            r_res_start = pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s-steal",
                "agent_id": "res-1",
                "cwd": str(self.repo),
                "subagent_type": "ao-research",
                "prompt": "Explore scripts/",
            })
            self.assertEqual(r_res_start["hookSpecificOutput"]["permissionDecision"], "allow")

            # Bare SubagentStart for ao-exec STILL claims the untouched pending scope
            pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s-steal",
                "agent_id": "exec-real",
                "cwd": str(self.repo),
            })
            r_out = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s-steal",
                "agent_id": "exec-real",
                "cwd": str(self.repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "scripts/b.py"},
            })
            self.assertEqual(r_out["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_out["hookSpecificOutput"]["permissionDecisionReason"])

            # 2) Shell wrapper escape, dangerous env overrides, nested offload & flag tampering MUST be denied!
            for sneaky_cmd in (
                "bash -c 'pytest && python3 evil.py'",
                "sh -c 'git status; echo pwn > scripts/b.py'",
                "pytest --junitxml=scripts/b.py",
                "npx eslint --output-file=scripts/b.py scripts/a.py",
                "NODE_OPTIONS='--require ./evil.js' npx eslint scripts/a.py",
                "env PYTHONPATH=/tmp/evil python3 -m unittest tests/test_a.py",
                f"python3 {OFFLOAD_SCRIPT} run -s exec --files scripts/b.py -p hi",
                f"touch {self.state_dir / 'strict_s-steal.flag'}",
            ):
                r_wrap = pre_tool_guard.evaluate_payload({
                    "hook_event_name": "PreToolUse",
                    "session_id": "s-steal",
                    "agent_id": "exec-real",
                    "cwd": str(self.repo),
                    "tool_name": "Bash",
                    "tool_input": {"command": sneaky_cmd},
                })
                self.assertEqual(r_wrap["hookSpecificOutput"]["permissionDecision"], "deny", sneaky_cmd)
                self.assertIn("SCOPED_WRITE_VIOLATION", r_wrap["hookSpecificOutput"]["permissionDecisionReason"])

            # 2b) Claude Code paired PreToolUse(Agent) -> SubagentStart(agent_type="ao-exec", no prompt) binds pending scope
            r_pair_pre = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s-pair-noprompt",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-exec", "prompt": "Owned files: tests/test_a.py"},
            })
            self.assertEqual(r_pair_pre["hookSpecificOutput"]["permissionDecision"], "allow")
            r_pair_start = pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s-pair-noprompt",
                "agent_id": "exec-pair-1",
                "cwd": str(self.repo),
                "agent_type": "ao-exec",
            })
            self.assertEqual(r_pair_start["hookSpecificOutput"]["permissionDecision"], "allow", r_pair_start)
            r_pair_block = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s-pair-noprompt",
                "agent_id": "exec-pair-1",
                "cwd": str(self.repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "scripts/b.py"},
            })
            self.assertEqual(r_pair_block["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_pair_block["hookSpecificOutput"]["permissionDecisionReason"])

            # 3) Two parallel ao-exec scopes + missing agent_id subagent edit -> fail closed!
            pre_tool_guard.evaluate_payload({
                "hook_event_name": "SubagentStart",
                "session_id": "s-steal",
                "agent_id": "exec-2",
                "cwd": str(self.repo),
                "subagent_type": "ao-exec",
                "prompt": "Owned files: scripts/b.py",
            })
            r_ambig = pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "s-steal",
                "is_subagent": True,
                "cwd": str(self.repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "scripts/a.py"},
            })
            self.assertEqual(r_ambig["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("SCOPED_WRITE_VIOLATION", r_ambig["hookSpecificOutput"]["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
