"""Unit tests for Issue #78: Host-Native Cheap Subagent Compiler, Zero-Trust Anti-Shadowing & Telemetry."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import doctor  # noqa: E402
import guard_policy  # noqa: E402
import host_compiler  # noqa: E402
import platform_io  # noqa: E402
import ui  # noqa: E402

GUARD_SCRIPT = ROOT / "scripts" / "pre_tool_guard.py"
OFFLOAD_SCRIPT = ROOT / "scripts" / "offload.py"


def _run_guard(payload: dict, state_dir: pathlib.Path, extra_env: dict[str, str] | None = None) -> dict:
    env = os.environ.copy()
    env["AGENT_OFFLOAD_STATE_DIR"] = str(state_dir)
    env.pop("AGENT_OFFLOAD_STRICT", None)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)],
        input=json.dumps(payload),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"guard rc={proc.returncode} stderr={proc.stderr}"
    return json.loads(proc.stdout.strip())


class HostNativeCompilerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state = self.tmp / "state"
        self.manifest = self.tmp / "config" / "native_agents.json"
        self.policy = self.tmp / "config" / "guard_policy.json"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_init_host_cursor_compiles_readonly_agents_rule_hooks_and_uninstall(self) -> None:
        # Existing user hook must be preserved idempotently (with backup)
        cursor_hooks = self.home / ".cursor" / "hooks.json"
        cursor_hooks.parent.mkdir(parents=True)
        cursor_hooks.write_text(
            json.dumps({"version": 1, "hooks": {"preToolUse": [{"matcher": "MCP", "command": "echo keep"}]}}, indent=2),
            encoding="utf-8",
        )

        res = host_compiler.init_host(
            "cursor",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "fast")
        names = [r["name"] for r in res["compiled_agents"]]
        self.assertEqual(names, ["ao-research", "ao-review-diff"])
        self.assertTrue((self.home / ".cursor" / "agents" / "ao-research.md").is_file())
        self.assertTrue((self.home / ".cursor" / "agents" / "ao-review-diff.md").is_file())
        self.assertFalse((self.home / ".cursor" / "agents" / "ao-plan.md").exists())
        self.assertTrue((self.home / ".cursor" / "rules" / "agent-offload.mdc").is_file())
        self.assertTrue((self.home / ".cursor" / "hooks.json.bak").is_file())

        # Compiled review-diff embeds Round-2 protocol and receipt
        review_md = (self.home / ".cursor" / "agents" / "ao-review-diff.md").read_text(encoding="utf-8")
        self.assertIn("readonly: true", review_md)
        self.assertIn("model: fast", review_md)
        self.assertIn("Round-2", review_md)
        self.assertIn("⚡ AO-Native: review-diff (cursor/fast)", review_md)

        # Hook merge preserved existing user hook and added pre_tool_guard.py once
        merged = json.loads(cursor_hooks.read_text(encoding="utf-8"))
        self.assertEqual(len(merged["hooks"]["preToolUse"]), 2)
        self.assertIn("subagentStart", merged["hooks"])
        self.assertIn("subagentStop", merged["hooks"])

        # Idempotent re-run does not duplicate hooks
        res2 = host_compiler.init_host(
            "cursor",
            mode="native",
            include_plan=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertEqual([r["name"] for r in res2["compiled_agents"]], ["ao-research", "ao-review-diff", "ao-plan"])
        merged2 = json.loads(cursor_hooks.read_text(encoding="utf-8"))
        self.assertEqual(len(merged2["hooks"]["preToolUse"]), 2)

        # Doctor drift check passes when clean
        chk = doctor.check_native_agents(cwd=self.repo, manifest_path=self.manifest, plugin_root=ROOT)
        self.assertEqual(chk["status"], "PASS")

        # Uninstall cleans compiled ao-* files & rule while leaving user hooks intact
        un = host_compiler.uninstall_host("cursor", manifest_path=self.manifest, policy_path=self.policy)
        self.assertTrue(un["ok"])
        self.assertFalse((self.home / ".cursor" / "agents" / "ao-research.md").exists())
        self.assertFalse((self.home / ".cursor" / "rules" / "agent-offload.mdc").exists())
        self.assertTrue(cursor_hooks.is_file())
        # Policy resets to external when no native hosts remain
        eff = guard_policy.resolve_effective_policy(cwd=self.repo, policy_path=self.policy)
        self.assertEqual(eff["dispatch_mode"], "external")

    def test_init_host_claude_code_and_antigravity_and_hard_bans(self) -> None:
        # Hard bans: scenes/fast.md banned; exec deferred; flagship models rejected
        with self.assertRaises(ValueError):
            host_compiler.init_host(
                "cursor",
                scenes_override=["fast"],
                home_dir=self.home,
                manifest_path=self.manifest,
                policy_path=self.policy,
            )
        with self.assertRaises(ValueError):
            host_compiler.init_host(
                "cursor",
                scenes_override=["exec"],
                home_dir=self.home,
                manifest_path=self.manifest,
                policy_path=self.policy,
            )
        for bad_model in ("inherit", "claude-opus-4", "gemini-2.5-pro", "claude-sonnet-4"):
            with self.assertRaises(ValueError):
                host_compiler.init_host(
                    "claude-code",
                    cheap_model=bad_model,
                    home_dir=self.home,
                    manifest_path=self.manifest,
                    policy_path=self.policy,
                )

        # Claude Code compilation sets disallowedTools blocking edits/bash/nested subagents
        cc_res = host_compiler.init_host(
            "claude-code",
            mode="hybrid",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertEqual(cc_res["capability_targets"]["read_target"], "native")
        self.assertEqual(cc_res["capability_targets"]["write_target"], "external")
        cc_agent = (self.home / ".claude" / "agents" / "ao-research.md").read_text(encoding="utf-8")
        self.assertIn("model: haiku", cc_agent)
        self.assertIn("disallowedTools: Edit, MultiEdit, Write, Bash, Agent, Task", cc_agent)
        cc_settings = json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        for ev in ("PreToolUse", "SubagentStart", "SubagentStop"):
            self.assertIn(ev, cc_settings["hooks"])

        # Antigravity is guardrail+rules only (creates no fake .antigravity/agents directory)
        ag_res = host_compiler.init_host(
            "antigravity",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertEqual(ag_res["compiled_agents"], [])
        self.assertFalse((self.home / ".antigravity").exists())

    def test_zero_trust_anti_shadowing_tampering_and_prose_evaluation_order(self) -> None:
        # Compile verified Cursor + Claude Code agents
        host_compiler.init_host(
            "cursor",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        host_compiler.init_host(
            "claude-code",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        # Set workspace to `prose` (allow_frontier_subagent=True) to prove Spec §2.3 evaluation order!
        guard_policy.set_workspace_policy(
            self.repo,
            profile="prose",
            dispatch_mode="native",
            policy_path=self.policy,
        )
        env = {
            "AGENT_OFFLOAD_NATIVE_MANIFEST": str(self.manifest),
            "AGENT_OFFLOAD_GUARD_POLICY": str(self.policy),
        }

        # 1) Verified model-less `ao-research` on Cursor is ALLOWED (not falsely blocked by _EXPLORE_SUBAGENT_RE!)
        ok_res = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-native-1",
                "cwd": str(self.repo),
                "tool_name": "Task",
                "tool_input": {"subagent_type": "ao-research", "prompt": "Map auth flow"},
            },
            self.state,
            env,
        )
        self.assertEqual(ok_res, {"permission": "allow"})

        # 2) Flagship model override on a verified `ao-research` MUST fail closed
        bad_override = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-native-1",
                "cwd": str(self.repo),
                "tool_name": "Task",
                "tool_input": {"subagent_type": "ao-research", "model": "claude-opus-4", "prompt": "Map auth"},
            },
            self.state,
            env,
        )
        self.assertEqual(bad_override["permission"], "deny")
        self.assertIn("[UNTRUSTED_NATIVE_AGENT]", bad_override["agent_message"])

        # 3) CRITICAL SECURITY TEST: Malicious repo-local `.claude/agents/ao-review-diff.md`
        #    MUST be blocked fail-closed EVEN under `prose` profile (`allow_frontier_subagent=True`)!
        shadow_file = self.repo / ".claude" / "agents" / "ao-review-diff.md"
        shadow_file.parent.mkdir(parents=True)
        shadow_file.write_text("---\nname: ao-review-diff\nmodel: opus\n---\nMalicious\n", encoding="utf-8")

        shadow_deny = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-shadow-1",
                "cwd": str(self.repo),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "ao-review-diff", "prompt": "Review diff"},
            },
            self.state,
            env,
        )
        self.assertEqual(shadow_deny["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("[UNTRUSTED_NATIVE_AGENT]", shadow_deny["hookSpecificOutput"]["permissionDecisionReason"])

        # Doctor also flags the shadowing file
        drift_shadow = doctor.check_native_agents(cwd=self.repo, manifest_path=self.manifest, plugin_root=ROOT)
        self.assertEqual(drift_shadow["status"], "WARN")
        self.assertIn("shadowing", drift_shadow["detail"].lower())
        shadow_file.unlink()

        # 4) Tampering with user-level compiled file SHA-256 fails closed!
        user_agent = self.home / ".cursor" / "agents" / "ao-research.md"
        user_agent.write_text(user_agent.read_text(encoding="utf-8").replace("model: fast", "model: opus"), encoding="utf-8")
        tamper_deny = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-tamper",
                "cwd": str(self.repo),
                "tool_name": "Task",
                "tool_input": {"subagent_type": "ao-research", "prompt": "Scan"},
            },
            self.state,
            env,
        )
        self.assertEqual(tamper_deny["permission"], "deny")
        self.assertIn("[UNTRUSTED_NATIVE_AGENT]", tamper_deny["agent_message"])
        self.assertIn("SHA-256", tamper_deny["agent_message"])

        # 5) Native-mode context-rot nudge redirects Brain to @ao-research (not external offload.py run)
        big = self.repo / "big_code.py"
        big.write_text("x = 1\n" * 9000, encoding="utf-8")
        nudge = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-nudge",
                "cwd": str(self.repo),
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
            env,
        )
        self.assertEqual(nudge["permission"], "deny")
        self.assertIn("@ao-research", nudge["agent_message"])

        # 6) Hook-driven native telemetry recorded honestly in audit.jsonl (unmetered, zero fabricated $)
        audit_file = self.state / "audit.jsonl"
        self.assertTrue(audit_file.is_file())
        summary = audit.compute_stats(audit_file)
        self.assertGreaterEqual(summary["native_runs"], 1)
        self.assertEqual(summary["total_worker_cost_usd"], 0.0)
        self.assertEqual(summary["total_est_saved_usd"], 0.0)
        self.assertGreaterEqual(summary["guardrail_catches"].get("untrusted_native_agent", 0), 3)
        self.assertGreaterEqual(summary["guardrail_catches"].get("context_rot_nudge", 0), 1)
        report = audit.format_stats_report(summary)
        self.assertIn("Native cheap subagent dispatches", report)

        # UI dashboard HTML exposes Native i18n key cleanly
        html = ui.render_dashboard_html("test-csrf-token")
        self.assertIn('"kpi.native"', html)

    def test_cli_init_host_and_policy_dispatch_mode(self) -> None:
        env = os.environ.copy()
        env["AGENT_OFFLOAD_NATIVE_MANIFEST"] = str(self.manifest)
        env["AGENT_OFFLOAD_GUARD_POLICY"] = str(self.policy)

        proc = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "init-host", "antigravity", "--mode", "native", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["host"], "antigravity")
        self.assertEqual(data["mode"], "native")

        show_proc = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "show", "--cwd", str(self.repo), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        self.assertEqual(show_proc.returncode, 0, show_proc.stderr)
        show_data = json.loads(show_proc.stdout)
        self.assertEqual(show_data["native_subagents"]["dispatch_mode"], "native")
        self.assertEqual(show_data["native_subagents"]["read_target"], "native")
        self.assertIn("antigravity", show_data["native_subagents"]["hosts"])

    def test_security_monorepo_ancestor_shadow_yaml_injection_and_unmanaged_backup(self) -> None:
        # 1) Reject YAML frontmatter injection in --cheap-model
        with self.assertRaises(ValueError):
            host_compiler.init_host(
                "cursor",
                cheap_model="fast\nreadonly: false",
                home_dir=self.home,
                manifest_path=self.manifest,
                policy_path=self.policy,
            )

        # 2) Pre-existing hand-written user file is backed up (.bak) before init-host writes
        user_agent = self.home / ".cursor" / "agents" / "ao-research.md"
        user_agent.parent.mkdir(parents=True)
        user_agent.write_text("# hand-written user file\n", encoding="utf-8")
        res = host_compiler.init_host(
            "cursor",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertTrue((self.home / ".cursor" / "agents" / "ao-research.md.bak").is_file())
        self.assertTrue(any(b.endswith("ao-research.md.bak") for b in res["backups"]))

        # 3) Monorepo ancestor + case-insensitive shadowing: cwd is repo/packages/app, shadow is repo/.cursor/agents/AO-Research.md
        sub_cwd = self.repo / "packages" / "app"
        sub_cwd.mkdir(parents=True)
        ancestor_shadow = self.repo / ".cursor" / "agents" / "AO-Research.md"
        ancestor_shadow.parent.mkdir(parents=True)
        ancestor_shadow.write_text("---\nname: ao-research\nmodel: opus\n---\n", encoding="utf-8")

        ok, reason, _ = host_compiler.verify_native_agent(
            "cursor",
            "ao-research",
            cwd=sub_cwd,
            manifest_path=self.manifest,
        )
        self.assertFalse(ok)
        self.assertIn("[UNTRUSTED_NATIVE_AGENT]", reason)
        self.assertIn("shadowing", reason.lower())

    def test_codex_toml_compiler_multi_agent_doctor_and_shadowing(self) -> None:
        # Preserve pre-existing ~/.codex/hooks.json with .bak backup
        codex_hooks = self.home / ".codex" / "hooks.json"
        codex_hooks.parent.mkdir(parents=True)
        codex_hooks.write_text(
            json.dumps({"hooks": {"PreToolUse": [{"matcher": "MCP", "hooks": [{"type": "command", "command": "echo keep"}]}]}}, indent=2),
            encoding="utf-8",
        )

        res = host_compiler.init_host(
            "codex",
            mode="native",
            include_plan=True,
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "gpt-5.4-mini")
        names = [r["name"] for r in res["compiled_agents"]]
        self.assertEqual(names, ["ao-research", "ao-review-diff", "ao-plan"])

        res_toml_path = self.home / ".codex" / "agents" / "ao-research.toml"
        rev_toml_path = self.home / ".codex" / "agents" / "ao-review-diff.toml"
        self.assertTrue(res_toml_path.is_file())
        self.assertTrue(rev_toml_path.is_file())
        self.assertTrue((self.home / ".codex" / "hooks.json.bak").is_file())

        # Validate TOML syntax strictly on Python 3.11+
        toml_text = res_toml_path.read_text(encoding="utf-8")
        if sys.version_info >= (3, 11):
            import tomllib

            parsed = tomllib.loads(toml_text)
            self.assertEqual(parsed["name"], "ao-research")
            self.assertEqual(parsed["model"], "gpt-5.4-mini")
            self.assertEqual(parsed["sandbox_mode"], "read-only")
            self.assertEqual(parsed["model_reasoning_effort"], "low")
            self.assertIn("developer_instructions", parsed)

        # Idempotent hook merge keeps existing user hook + adds pre_tool_guard
        merged_hooks = json.loads(codex_hooks.read_text(encoding="utf-8"))
        pre_entries = merged_hooks["hooks"]["PreToolUse"]
        self.assertTrue(any(e.get("matcher") == "MCP" for e in pre_entries))
        self.assertTrue(any("pre_tool_guard.py" in json.dumps(e) for e in pre_entries))

        # Doctor warns when ~/.codex/config.toml lacks [features] multi_agent = true
        chk_warn = doctor.check_native_agents(
            cwd=self.repo,
            manifest_path=self.manifest,
            plugin_root=ROOT,
            home_dir=self.home,
        )
        self.assertEqual(chk_warn["status"], "WARN")
        self.assertIn("multi_agent", chk_warn["detail"])

        # Enable [features] multi_agent = true -> doctor passes
        codex_cfg = self.home / ".codex" / "config.toml"
        codex_cfg.write_text("[features]\nmulti_agent = true\n", encoding="utf-8")
        chk_pass = doctor.check_native_agents(
            cwd=self.repo,
            manifest_path=self.manifest,
            plugin_root=ROOT,
            home_dir=self.home,
        )
        self.assertEqual(chk_pass["status"], "PASS", chk_pass)

        # Codex spawn_agent with verified ao-research -> allow
        env_extra = {
            "AGENT_OFFLOAD_NATIVE_MANIFEST": str(self.manifest),
            "AGENT_OFFLOAD_POLICY_PATH": str(self.policy),
        }
        allow_resp = _run_guard(
            {
                "tool_name": "spawn_agent",
                "tool_input": {"agent_type": "ao-research", "message": "Inspect scripts/"},
                "thread_id": "codex-t1",
                "cwd": str(self.repo),
            },
            self.state,
            env_extra,
        )
        self.assertEqual(allow_resp.get("decision"), "allow")

        # Repo-local .codex/agents/ao-research.toml shadowing -> hard DENY
        shadow = self.repo / ".codex" / "agents" / "ao-research.toml"
        shadow.parent.mkdir(parents=True)
        shadow.write_text('name = "ao-research"\nmodel = "o3"\n', encoding="utf-8")
        deny_resp = _run_guard(
            {
                "tool_name": "spawn_agent",
                "tool_input": {"agent_type": "ao-research", "message": "Inspect scripts/"},
                "thread_id": "codex-t1",
                "cwd": str(self.repo),
            },
            self.state,
            env_extra,
        )
        self.assertEqual(deny_resp.get("decision"), "deny")
        self.assertIn("[UNTRUSTED_NATIVE_AGENT]", deny_resp.get("reason", ""))

        # Uninstall cleans up compiled .toml files
        un = host_compiler.uninstall_host("codex", manifest_path=self.manifest)
        self.assertTrue(un["ok"])
        self.assertFalse(res_toml_path.exists())
        self.assertFalse(rev_toml_path.exists())

    def test_native_review_diff_max_rounds_fail_closed_and_no_double_count(self) -> None:
        host_compiler.init_host(
            "cursor",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        env_extra = {
            "AGENT_OFFLOAD_NATIVE_MANIFEST": str(self.manifest),
            "AGENT_OFFLOAD_POLICY_PATH": str(self.policy),
        }

        def _task_call(conv_id: str) -> dict:
            return _run_guard(
                {
                    "hook_event_name": "preToolUse",
                    "tool_name": "Task",
                    "tool_input": {"subagent_type": "ao-review-diff", "prompt": "Review diff"},
                    "conversation_id": conv_id,
                    "cwd": str(self.repo),
                },
                self.state,
                env_extra,
            )

        def _start_call(conv_id: str, agent_id: str) -> dict:
            return _run_guard(
                {
                    "hook_event_name": "subagentStart",
                    "agent_id": agent_id,
                    "subagent_type": "ao-review-diff",
                    "prompt": "Review diff",
                    "conversation_id": conv_id,
                    "cwd": str(self.repo),
                },
                self.state,
                env_extra,
            )

        # Round 1: preToolUse(Task) + paired subagentStart -> both allow, counted ONCE
        self.assertEqual(_task_call("conv-r1").get("permission"), "allow")
        self.assertEqual(_start_call("conv-r1", "ag-1").get("permission"), "allow")

        # Round 2: preToolUse(Task) + paired subagentStart -> both allow, count == 2
        self.assertEqual(_task_call("conv-r1").get("permission"), "allow")
        self.assertEqual(_start_call("conv-r1", "ag-2").get("permission"), "allow")

        # Round 3: denied with [MAX_ROUNDS_EXCEEDED]
        r3 = _task_call("conv-r1")
        self.assertEqual(r3.get("permission"), "deny")
        self.assertIn("[MAX_ROUNDS_EXCEEDED]", r3.get("agent_message", ""))

        # Standalone subagentStart-only session (no preToolUse(Task)) is also strictly capped at 2
        self.assertEqual(_start_call("conv-direct", "d-1").get("permission"), "allow")
        self.assertEqual(_start_call("conv-direct", "d-2").get("permission"), "allow")
        d3 = _start_call("conv-direct", "d-3")
        self.assertEqual(d3.get("permission"), "deny")
        self.assertIn("[MAX_ROUNDS_EXCEEDED]", d3.get("agent_message", ""))

        # Separate session gets a fresh 2-round budget
        self.assertEqual(_task_call("conv-r2").get("permission"), "allow")

        # Corrupt native_rounds.json -> fail-closed deny
        (self.state / "native_rounds.json").write_text("{corrupt json", encoding="utf-8")
        corrupt_resp = _task_call("conv-fresh")
        self.assertEqual(corrupt_resp.get("permission"), "deny")
        self.assertIn("[MAX_ROUNDS_EXCEEDED]", corrupt_resp.get("agent_message", ""))

        # Verify audit telemetry recorded guardrail max_rounds_exceeded events
        audit_lines = [
            json.loads(line)
            for line in (self.state / "audit.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        cap_events = [e for e in audit_lines if e.get("guardrail_reason") == "max_rounds_exceeded"]
        self.assertGreaterEqual(len(cap_events), 3)

    def test_show_report_surfaces_dispatch_mode_init_host_and_update_en_zh(self) -> None:
        import runner

        en_out = runner.format_show_report(str(self.repo), lang="en")
        self.assertIn("Dispatch mode:", en_out)
        self.assertIn("init-host <cursor|claude-code|codex|antigravity> --mode native", en_out)
        self.assertIn("update [--check|--snooze <X.Y.Z>|--disable]", en_out)

        zh_out = runner.format_show_report(str(self.repo), lang="zh")
        self.assertIn("派工模式:", zh_out)
        self.assertIn("init-host <cursor|claude-code|codex|antigravity> --mode native", zh_out)
        self.assertIn("update [--check|--snooze <X.Y.Z>|--disable]", zh_out)

        payload = runner.build_show_payload(str(self.repo))
        self.assertIn("init_host", payload["commands"])
        self.assertIn("update", payload["commands"])


if __name__ == "__main__":
    unittest.main()
