#!/usr/bin/env python3
"""Unit tests for unified multi-host pre_tool_guard.py and host hook manifests (v1.4)."""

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

import pre_tool_guard  # noqa: E402
import backends  # noqa: E402
import doctor  # noqa: E402
import platform_io  # noqa: E402


def _run_guard(payload: dict | str, state_dir: pathlib.Path, extra_env: dict[str, str] | None = None) -> dict:
    env = dict(os.environ)
    env["AGENT_OFFLOAD_STATE_DIR"] = str(state_dir)
    env.pop("AGENT_OFFLOAD_STRICT", None)
    if extra_env:
        env.update(extra_env)
    stdin_text = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "pre_tool_guard.py")],
        input=stdin_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"non-zero exit: {proc.returncode} stderr={proc.stderr}"
    return json.loads(proc.stdout.strip())


class MultiHostPreToolGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.state = self.tmp / "state"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_claude_code_hook_snippet_uses_absolute_path(self) -> None:
        snippet = backends.generate_mcp_snippets(ROOT)["claude_code_hook"]
        parsed = json.loads(snippet)
        command = parsed["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertNotIn("./scripts/", command)
        parts = platform_io.split_cli_command(command)
        self.assertEqual(parts[0], platform_io.python_command())
        guard_path = parts[1]
        self.assertTrue(os.path.isabs(guard_path), guard_path)
        self.assertTrue(guard_path.replace("\\", "/").endswith("scripts/pre_tool_guard.py"), guard_path)
        self.assertEqual(doctor.check_guardrails_and_hooks(ROOT)["status"], "PASS")

    def test_hook_manifests_valid_json(self) -> None:
        ag = json.loads((ROOT / "hooks" / "antigravity.json").read_text(encoding="utf-8"))
        self.assertIn("agent-offload-guards", ag)
        self.assertIn("PreToolUse", ag["agent-offload-guards"])

        cc = json.loads((ROOT / "hooks" / "claude-code.json").read_text(encoding="utf-8"))
        self.assertIn("hooks", cc)
        self.assertIn("PreToolUse", cc["hooks"])
        matcher = cc["hooks"]["PreToolUse"][0]["matcher"]
        for tool in ("Read", "Edit", "Write", "Bash", "Agent"):
            self.assertIn(tool, matcher)

        cur = json.loads((ROOT / "hooks" / "cursor.json").read_text(encoding="utf-8"))
        self.assertEqual(cur.get("version"), 1)
        self.assertIn("hooks", cur)
        self.assertIn("preToolUse", cur["hooks"])
        self.assertIn("subagentStart", cur["hooks"])
        self.assertIn("subagentStop", cur["hooks"])
        cur_matcher = cur["hooks"]["preToolUse"][0]["matcher"]
        for tool in ("Shell", "Read", "Write", "StrReplace", "Edit", "Task"):
            self.assertIn(tool, cur_matcher)
        self.assertIs(cur["hooks"]["preToolUse"][0].get("failClosed"), False)

    def test_cursor_hook_and_mcp_snippets_use_absolute_paths(self) -> None:
        snippets = backends.generate_mcp_snippets(ROOT)
        mcp_parsed = json.loads(snippets["cursor"])
        mcp_entry = mcp_parsed["mcpServers"]["agent-offload"]
        self.assertEqual(mcp_entry["command"], platform_io.python_command())
        self.assertTrue(os.path.isabs(mcp_entry["args"][0]), mcp_entry["args"][0])
        self.assertTrue(mcp_entry["args"][0].replace("\\", "/").endswith("scripts/mcp_server.py"))

        hook_parsed = json.loads(snippets["cursor_hook"])
        self.assertEqual(hook_parsed.get("version"), 1)
        for event_name in ("preToolUse", "subagentStart", "subagentStop"):
            self.assertIn(event_name, hook_parsed["hooks"])
            cmd = hook_parsed["hooks"][event_name][0]["command"]
            self.assertNotIn("./scripts/", cmd)
            parts = platform_io.split_cli_command(cmd)
            self.assertEqual(parts[0], platform_io.python_command())
            self.assertTrue(os.path.isabs(parts[1]), parts[1])
            self.assertTrue(parts[1].replace("\\", "/").endswith("scripts/pre_tool_guard.py"))
        self.assertEqual(doctor.check_guardrails_and_hooks(ROOT)["status"], "PASS")

    def test_claude_code_read_large_nudge_and_slice_allow(self) -> None:
        big = self.tmp / "big.py"
        big.write_text("x = 1\n" * 9000, encoding="utf-8")

        # Unsliced Read -> deny in Claude Code hookSpecificOutput format
        out1 = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-1",
                "tool_name": "Read",
                "tool_input": {"file_path": str(big)},
            },
            self.state,
        )
        hso = out1["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("context-rot guard", hso["permissionDecisionReason"])

        # Sliced Read (offset + limit) -> allow immediately
        out_slice = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-2",
                "tool_name": "Read",
                "tool_input": {"file_path": str(big), "offset": 1, "limit": 100},
            },
            self.state,
        )
        self.assertEqual(out_slice["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_claude_code_agent_subagent_gate(self) -> None:
        # Unspecified model -> deny
        deny = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-ag",
                "tool_name": "Agent",
                "tool_input": {"prompt": "Search the repo"},
            },
            self.state,
        )
        self.assertEqual(deny["hookSpecificOutput"]["permissionDecision"], "deny")

        # Cheap haiku model -> allow
        allow = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-ag",
                "tool_name": "Agent",
                "tool_input": {"model": "claude-haiku-4-5", "prompt": "Summarize"},
            },
            self.state,
        )
        self.assertEqual(allow["hookSpecificOutput"]["permissionDecision"], "allow")

        # Bare "pro" subagent must be denied unless [ALLOW_FRONTIER_SUBAGENT] is explicit
        deny_pro = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-ag",
                "tool_name": "Agent",
                "tool_input": {"model": "pro", "prompt": "Search the repo"},
            },
            self.state,
        )
        self.assertEqual(deny_pro["hookSpecificOutput"]["permissionDecision"], "deny")

        allow_pro_explicit = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-ag",
                "tool_name": "Agent",
                "tool_input": {"model": "pro", "prompt": "[ALLOW_FRONTIER_SUBAGENT] second opinion"},
            },
            self.state,
        )
        self.assertEqual(allow_pro_explicit["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_strict_flag_and_relative_offload_path_hardening(self) -> None:
        from unittest import mock

        # Strict mode must reject deleting strict_*.flag outside STATE_DIR
        bad_rm = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-strict",
                "tool_name": "Bash",
                "tool_input": {"command": f"rm -f {self.tmp}/strict_other.flag"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(bad_rm["hookSpecificOutput"]["permissionDecision"], "deny")

        # Deleting a valid strict flag inside STATE_DIR is allowed
        good_rm = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-strict",
                "tool_name": "Bash",
                "tool_input": {"command": f"rm -f {self.state}/strict_s1.flag"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(good_rm["hookSpecificOutput"]["permissionDecision"], "allow")

        # Relative scripts/offload.py from another directory must not bypass real offload path check
        with mock.patch("os.getcwd", return_value=str(self.tmp)):
            self.assertFalse(pre_tool_guard._is_safe_offload_invocation("python3 scripts/offload.py run -p hi"))

    def test_claude_code_bash_and_edit_strict_mode(self) -> None:
        safe = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-strict",
                "tool_name": "Bash",
                "tool_input": {"command": "git status"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(safe["hookSpecificOutput"]["permissionDecision"], "allow")

        unsafe = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-strict",
                "tool_name": "Bash",
                "tool_input": {"command": "rm -rf /tmp/foo"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(unsafe["hookSpecificOutput"]["permissionDecision"], "deny")

        edit_deny = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-strict",
                "tool_name": "Edit",
                "tool_input": {"file_path": str(self.tmp / "a.py")},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(edit_deny["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_codex_apply_patch_multifile_burst_and_strict(self) -> None:
        patch_3_files = (
            "*** Begin Patch\n"
            "*** Update File: a.py\n"
            "@@\n-x=1\n+x=2\n"
            "*** Add File: b.py\n"
            "+y=1\n"
            "*** Update File: c.py\n"
            "@@\n-z=1\n+z=2\n"
            "*** End Patch\n"
        )
        out = _run_guard(
            {
                "thread_id": "codex-1",
                "tool_name": "apply_patch",
                "tool_input": {"patch": patch_3_files},
            },
            self.state,
        )
        self.assertEqual(out["decision"], "deny")
        self.assertIn("3 distinct files", out["reason"])

        # Retry once -> allowed (soft nudge)
        out2 = _run_guard(
            {
                "thread_id": "codex-1",
                "tool_name": "apply_patch",
                "tool_input": {"patch": patch_3_files},
            },
            self.state,
        )
        self.assertEqual(out2["decision"], "allow")

        # Strict mode blocks apply_patch & mutating shell
        strict_patch = _run_guard(
            {
                "thread_id": "codex-2",
                "tool_name": "apply_patch",
                "tool_input": {"patch": "*** Begin Patch\n*** Update File: a.py\n*** End Patch\n"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(strict_patch["decision"], "deny")

        strict_shell = _run_guard(
            {
                "thread_id": "codex-2",
                "tool_name": "shell",
                "tool_input": {"command": ["python3", "-c", "print(1)"]},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(strict_shell["decision"], "deny")

    def test_antigravity_regression_and_fail_open(self) -> None:
        ag_deny = _run_guard(
            {"conversationId": "ag-1", "toolCall": {"name": "invoke_subagent", "args": {"Prompt": "hi"}}},
            self.state,
        )
        self.assertEqual(ag_deny["decision"], "deny")

        bad = _run_guard("{not valid json", self.state)
        self.assertEqual(bad, {"decision": "allow"})

    def test_normalize_payload_unit(self) -> None:
        host, tool, args, sid = pre_tool_guard.normalize_payload(
            {"thread_id": "t1", "tool_name": "Bash", "tool_input": {"command": "git diff"}}
        )
        self.assertEqual((host, tool, args["CommandLine"], sid), ("codex", "run_command", "git diff", "t1"))

    def test_strict_mode_blocks_arg_bypasses_and_rogue_offload_script(self) -> None:
        bypasses = [
            "rg --pre /tmp/evil.sh .",
            "find . -fprint /tmp/pwn",
            "find . -fls /tmp/pwn",
            "git diff --output=/tmp/pwn .",
            "python3 /tmp/fake/offload.py run --prompt hi",
        ]
        for cmd in bypasses:
            out = _run_guard(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "cc-bypass",
                    "tool_name": "Bash",
                    "tool_input": {"command": cmd},
                },
                self.state,
                {"AGENT_OFFLOAD_STRICT": "1"},
            )
            self.assertEqual(
                out["hookSpecificOutput"]["permissionDecision"],
                "deny",
                f"expected strict deny for {cmd!r}",
            )

    def test_prose_vs_code_buckets_txt_log_guard_and_cjk_multi_brief(self) -> None:
        policy_file = self.tmp / "empty_policy.json"
        env = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file)}

        # 1. Three Chinese editorial briefs (~74KB UTF-8 across 6 >=4KB .md files) pass in default balanced mode
        brief_dir = self.tmp / "briefs"
        brief_dir.mkdir()
        cjk_files = []
        for idx, kb in enumerate((19, 15, 12, 5, 5, 5), 1):
            fp = brief_dir / f"facts_{idx}.md"
            fp.write_text("公开事实与引用" * ((kb * 1024) // len("公开事实与引用".encode("utf-8"))), encoding="utf-8")
            cjk_files.append(fp)
        for fp in cjk_files:
            out = _run_guard(
                {"conversationId": "cjk-brief", "toolCall": {"name": "read_file", "args": {"Path": str(fp)}}},
                self.state,
                env,
            )
            self.assertEqual(out["decision"], "allow", f"unexpected nudge on {fp.name}: {out}")

        # 2. Reading a 20KB .md does NOT poison the code bucket for a subsequent 10KB .py
        code1 = self.tmp / "mod1.py"
        code1.write_text("x = 1\n" * 1700, encoding="utf-8")  # ~10KB
        out_code1 = _run_guard(
            {"conversationId": "cjk-brief", "toolCall": {"name": "read_file", "args": {"Path": str(code1)}}},
            self.state,
            env,
        )
        self.assertEqual(out_code1["decision"], "allow")

        # 3. .txt logs stay in code/log bucket in balanced mode (2 x 15KB .txt -> soft nudge)
        log1 = self.tmp / "build1.txt"
        log2 = self.tmp / "build2.txt"
        log1.write_text("WARN line\n" * 1600, encoding="utf-8")  # ~16KB
        log2.write_text("ERR  line\n" * 1600, encoding="utf-8")  # ~16KB
        r1 = _run_guard({"conversationId": "txt-log", "toolCall": {"name": "read_file", "args": {"Path": str(log1)}}}, self.state, env)
        r2 = _run_guard({"conversationId": "txt-log", "toolCall": {"name": "read_file", "args": {"Path": str(log2)}}}, self.state, env)
        self.assertEqual(r1["decision"], "allow")
        self.assertEqual(r2["decision"], "deny")

        # 4. Single huge generated .md (>=80KB) still soft-nudges in balanced mode
        giant_md = self.tmp / "CHANGELOG.md"
        giant_md.write_text("# Entry\n" * 12000, encoding="utf-8")  # ~96KB
        rg = _run_guard({"conversationId": "giant-md", "toolCall": {"name": "read_file", "args": {"Path": str(giant_md)}}}, self.state, env)
        self.assertEqual(rg["decision"], "deny")

    def test_read_burst_ack_stops_whack_a_mole_while_preserving_single_huge_nudge(self) -> None:
        policy_file = self.tmp / "empty_policy.json"
        env = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file)}
        files = []
        for idx in range(5):
            fp = self.tmp / f"code_{idx}.py"
            fp.write_text("a = 123456\n" * 1400, encoding="utf-8")  # ~15KB each
            files.append(fp)

        # File 0 -> allow; File 1 -> crosses 25KB code burst -> deny
        self.assertEqual(
            _run_guard({"conversationId": "ack-test", "toolCall": {"name": "read_file", "args": {"Path": str(files[0])}}}, self.state, env)["decision"],
            "allow",
        )
        self.assertEqual(
            _run_guard({"conversationId": "ack-test", "toolCall": {"name": "read_file", "args": {"Path": str(files[1])}}}, self.state, env)["decision"],
            "deny",
        )
        # Retry File 1 -> allow + sets code read_burst_acked_at
        self.assertEqual(
            _run_guard({"conversationId": "ack-test", "toolCall": {"name": "read_file", "args": {"Path": str(files[1])}}}, self.state, env)["decision"],
            "allow",
        )
        # Files 2, 3, 4 proceed without whack-a-mole denials
        for fp in files[2:]:
            self.assertEqual(
                _run_guard({"conversationId": "ack-test", "toolCall": {"name": "read_file", "args": {"Path": str(fp)}}}, self.state, env)["decision"],
                "allow",
            )
        # Yet a genuinely huge single file (>=40KB) STILL gets its own 1-time soft nudge
        huge = self.tmp / "huge.py"
        huge.write_text("y = 999999\n" * 5000, encoding="utf-8")  # ~55KB
        self.assertEqual(
            _run_guard({"conversationId": "ack-test", "toolCall": {"name": "read_file", "args": {"Path": str(huge)}}}, self.state, env)["decision"],
            "deny",
        )

    def test_prose_edit_burst_relaxation_and_zero_legacy_offload_run_text(self) -> None:
        policy_file = self.tmp / "empty_policy.json"
        env = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file)}

        # Editing 5 distinct .md files in balanced mode is allowed (threshold=6); 6th nudges
        for idx in range(5):
            out = _run_guard(
                {"conversationId": "prose-edit", "toolCall": {"name": "edit_file", "args": {"Path": str(self.tmp / f"doc_{idx}.md")}}},
                self.state,
                env,
            )
            self.assertEqual(out["decision"], "allow")
        sixth = _run_guard(
            {"conversationId": "prose-edit", "toolCall": {"name": "edit_file", "args": {"Path": str(self.tmp / "doc_5.md")}}},
            self.state,
            env,
        )
        self.assertEqual(sixth["decision"], "deny")

        # Under `prose` profile, prose edits + .txt reads are exempt while 3 .py edits STILL nudge
        env_prose = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file), "AGENT_OFFLOAD_GUARD_PROFILE": "prose"}
        for idx in range(7):
            out = _run_guard(
                {"conversationId": "prose-prof", "toolCall": {"name": "edit_file", "args": {"Path": str(self.tmp / f"draft_{idx}.md")}}},
                self.state,
                env_prose,
            )
            self.assertEqual(out["decision"], "allow")
        for idx in range(2):
            self.assertEqual(
                _run_guard(
                    {"conversationId": "prose-prof", "toolCall": {"name": "edit_file", "args": {"Path": str(self.tmp / f"s_{idx}.py")}}},
                    self.state,
                    env_prose,
                )["decision"],
                "allow",
            )
        third_py = _run_guard(
            {"conversationId": "prose-prof", "toolCall": {"name": "edit_file", "args": {"Path": str(self.tmp / "s_2.py")}}},
            self.state,
            env_prose,
        )
        self.assertEqual(third_py["decision"], "deny")

    def test_parallel_edit_and_read_burst_nudges_once_per_window(self) -> None:
        # Issue #150: parallel batch of 4 distinct edits/reads must not deny all calls in the batch.
        policy_file = self.tmp / "empty_policy.json"
        env = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file)}

        # Edit burst: 3rd file nudges once, 4th & 5th distinct files in same batch are allowed immediately
        edit_decisions = [
            _run_guard(
                {"conversationId": "par-edit", "toolCall": {"name": "write_file", "args": {"Path": str(self.tmp / f"p_{i}.py")}}},
                self.state,
                env,
            )["decision"]
            for i in range(5)
        ]
        self.assertEqual(edit_decisions, ["allow", "allow", "deny", "allow", "allow"])

        # Read burst: 2nd large-ish code file crosses 25KB -> nudges once; 3rd & 4th distinct files in same batch allowed
        rfiles = []
        for idx in range(4):
            fp = self.tmp / f"par_r_{idx}.py"
            fp.write_text("x = 123456\n" * 1400, encoding="utf-8")  # ~15KB each
            rfiles.append(fp)
        read_decisions = [
            _run_guard(
                {"conversationId": "par-read", "toolCall": {"name": "read_file", "args": {"Path": str(fp)}}},
                self.state,
                env,
            )["decision"]
            for fp in rfiles
        ]
        self.assertEqual(read_decisions, ["allow", "deny", "allow", "allow"])

        # Verify no legacy `offload_run` tool reference remains in pre_tool_guard.py
        src = (SCRIPTS / "pre_tool_guard.py").read_text(encoding="utf-8")
        self.assertNotIn("offload_run", src)

    def test_three_host_clean_frontier_subagent_vs_explore_gate(self) -> None:
        policy_file = self.tmp / "sub_policy.json"
        ws_prose = self.tmp / "writing-repo"
        ws_code = self.tmp / "code-repo"
        ws_prose.mkdir()
        ws_code.mkdir()

        import guard_policy as _gp
        _gp.set_workspace_policy(ws_prose, profile="prose", policy_path=policy_file)
        env = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file)}

        # 1. Balanced code repo: bare clean subagent denied across all 3 hosts unless tagged
        for label, payload in (
            ("antigravity", {"conversationId": "ag-s", "cwd": str(ws_code), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Prompt": "Draft spec"}}}),
            ("claude-code", {"hook_event_name": "PreToolUse", "session_id": "cc-s", "cwd": str(ws_code), "tool_name": "Agent", "tool_input": {"subagent_type": "general-purpose", "prompt": "Draft spec"}}),
            ("codex", {"thread_id": "cx-s", "cwd": str(ws_code), "tool_name": "spawn_agent", "tool_input": {"agent_type": "worker", "prompt": "Draft spec"}}),
        ):
            res = _run_guard(payload, self.state, env)
            dec = res["hookSpecificOutput"]["permissionDecision"] if label == "claude-code" else res["decision"]
            self.assertEqual(dec, "deny", f"{label} should deny untagged frontier subagent in balanced repo")

        # 2. Explicit [ALLOW_FRONTIER_SUBAGENT] (in prompt or role/description) allowed on all 3 hosts
        for label, payload in (
            ("antigravity", {"conversationId": "ag-s", "cwd": str(ws_code), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "[ALLOW_FRONTIER_SUBAGENT] Writer", "Prompt": "Draft"}}}),
            ("claude-code", {"hook_event_name": "PreToolUse", "session_id": "cc-s", "cwd": str(ws_code), "tool_name": "Agent", "tool_input": {"subagent_type": "general-purpose", "description": "[ALLOW_FRONTIER_SUBAGENT] Draft", "prompt": "Draft"}}),
            ("codex", {"thread_id": "cx-s", "cwd": str(ws_code), "tool_name": "spawn_agent", "tool_input": {"prompt": "[ALLOW_FRONTIER_SUBAGENT] Draft long-form doc"}}),
        ):
            res = _run_guard(payload, self.state, env)
            dec = res["hookSpecificOutput"]["permissionDecision"] if label == "claude-code" else res["decision"]
            self.assertEqual(dec, "allow", f"{label} should allow explicit [ALLOW_FRONTIER_SUBAGENT]")

        # 3. Prose workspace: non-explore clean frontier subagents allowed across all 3 hosts,
        #    while explore/research subagents remain DENIED without cheap model or explicit tag
        for label, payload in (
            ("antigravity", {"conversationId": "ag-p", "cwd": str(ws_prose), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Prompt": "Clean long-form draft"}}}),
            ("claude-code", {"hook_event_name": "PreToolUse", "session_id": "cc-p", "cwd": str(ws_prose), "tool_name": "Agent", "tool_input": {"subagent_type": "general-purpose", "prompt": "Clean long-form draft"}}),
            ("codex", {"thread_id": "cx-p", "cwd": str(ws_prose), "tool_name": "spawn_agent", "tool_input": {"prompt": "Clean long-form draft"}}),
        ):
            res = _run_guard(payload, self.state, env)
            dec = res["hookSpecificOutput"]["permissionDecision"] if label == "claude-code" else res["decision"]
            self.assertEqual(dec, "allow", f"{label} should allow non-explore clean frontier subagent in prose repo")

        for label, payload in (
            ("antigravity", {"conversationId": "ag-e", "cwd": str(ws_prose), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Prompt": "Scan repo"}}}),
            ("claude-code", {"hook_event_name": "PreToolUse", "session_id": "cc-e", "cwd": str(ws_prose), "tool_name": "Agent", "tool_input": {"subagent_type": "Explore (read-only)", "prompt": "Scan repo"}}),
            ("codex", {"thread_id": "cx-e", "cwd": str(ws_prose), "tool_name": "spawn_agent", "tool_input": {"agent_type": "Research Agent", "prompt": "Scan repo"}}),
        ):
            res = _run_guard(payload, self.state, env)
            dec = res["hookSpecificOutput"]["permissionDecision"] if label == "claude-code" else res["decision"]
            self.assertEqual(dec, "deny", f"{label} must still deny explore frontier subagent even in prose repo")

    def test_prose_profile_exempts_content_sidecars_while_guarding_scripts_and_bypass(self) -> None:
        policy_file = self.tmp / "sidecar_policy.json"
        ws = self.tmp / "content-repo"
        ws.mkdir()
        import guard_policy as _gp
        _gp.set_workspace_policy(ws, profile="prose", policy_path=policy_file)
        env = {"AGENT_OFFLOAD_GUARD_POLICY": str(policy_file)}

        # Editing prose + sidecar metadata/cover files without any manual globs -> all allowed
        for fname in ("meta.json", "outline.md", "brief.md", "article.md", "summary.txt", "cover.html", "posts.jsonl"):
            out = _run_guard(
                {"conversationId": "sidecar-edit", "cwd": str(ws), "toolCall": {"name": "edit_file", "args": {"Path": str(ws / fname)}}},
                self.state,
                env,
            )
            self.assertEqual(out["decision"], "allow", f"expected prose sidecar {fname} allowed: {out}")

        # Real code scripts (.mjs / .py) in the SAME prose workspace STILL trigger 3-file code edit guard
        for idx in range(2):
            self.assertEqual(
                _run_guard(
                    {"conversationId": "sidecar-edit", "cwd": str(ws), "toolCall": {"name": "edit_file", "args": {"Path": str(ws / f"helper_{idx}.mjs")}}},
                    self.state,
                    env,
                )["decision"],
                "allow",
            )
        third_script = _run_guard(
            {"conversationId": "sidecar-edit", "cwd": str(ws), "toolCall": {"name": "edit_file", "args": {"Path": str(ws / "helper_2.mjs")}}},
            self.state,
            env,
        )
        self.assertEqual(third_script["decision"], "deny")

        # Machine-generated lockfiles (package-lock.json) stay in code bucket even under prose profile
        lock_fp = ws / "package-lock.json"
        lock_fp.write_text('{"a": 1}\n' * 6000, encoding="utf-8")  # ~54KB >= 40KB code cap
        self.assertEqual(
            _run_guard({"conversationId": "lock-r", "cwd": str(ws), "toolCall": {"name": "read_file", "args": {"Path": str(lock_fp)}}}, self.state, env)["decision"],
            "deny",
        )

        # Bypass profile disables soft read & edit nudges even for code files
        ws_by = self.tmp / "bypass-repo"
        ws_by.mkdir()
        _gp.set_workspace_policy(ws_by, profile="bypass", policy_path=policy_file)
        for idx in range(4):
            fp = ws_by / f"big_{idx}.py"
            fp.write_text("x = 12345\n" * 5000, encoding="utf-8")
            self.assertEqual(
                _run_guard({"conversationId": "by-r", "cwd": str(ws_by), "toolCall": {"name": "read_file", "args": {"Path": str(fp)}}}, self.state, env)["decision"],
                "allow",
            )
            self.assertEqual(
                _run_guard({"conversationId": "by-e", "cwd": str(ws_by), "toolCall": {"name": "edit_file", "args": {"Path": str(fp)}}}, self.state, env)["decision"],
                "allow",
            )

    def test_sliced_read_small_exempt_not_tracked(self) -> None:
        # Targeted slices <= 120 lines across multiple large code files stay completely exempt and unrecorded.
        for idx in range(6):
            fp = self.tmp / f"mod_{idx}.py"
            fp.write_text(("value = 'abcdefghij0123456789abcdefghij0123456789'\n") * 1200, encoding="utf-8")
            args_variants = (
                {"Path": str(fp), "StartLine": 1, "EndLine": 80},
                {"Path": str(fp), "StartLine": 100, "EndLine": 219},  # exact 120-line boundary
                {"Path": str(fp), "EndLine": 120},  # implicit StartLine=1
            )
            args = args_variants[idx % len(args_variants)]
            out = _run_guard(
                {"conversationId": "small-slice", "toolCall": {"name": "read_file", "args": args}},
                self.state,
            )
            self.assertEqual(out["decision"], "allow", f"small slice #{idx} should be exempt: {out}")

        state_files = list(self.state.glob("*small-slice*.json"))
        self.assertEqual(state_files, [], "small exempt slices must not pollute recent_reads state")

    def test_sliced_read_wide_burst_single_large_and_ack(self) -> None:
        # Issue #74 repro: wide slices (350 lines, ~14KB each) across code files accumulate and trigger 1-time soft nudge.
        line = "result = compute_value(alpha, beta, gamma)\n"  # 43 bytes/line
        files = []
        for idx in range(4):
            fp = self.tmp / f"wide_{idx}.py"
            fp.write_text(line * 500, encoding="utf-8")  # ~21.5KB total, lines 1..350 ~= 15KB
            files.append(fp)

        r0 = _run_guard(
            {"conversationId": "wide-burst", "toolCall": {"name": "read_file", "args": {"Path": str(files[0]), "StartLine": 1, "EndLine": 350}}},
            self.state,
        )
        self.assertEqual(r0["decision"], "allow")

        # 2nd wide slice pushes cumulative tracked slice bytes to ~30KB >= 25KB -> 1-time soft nudge
        r1 = _run_guard(
            {"conversationId": "wide-burst", "toolCall": {"name": "read_file", "args": {"Path": str(files[1]), "StartLine": 1, "EndLine": 350}}},
            self.state,
        )
        self.assertEqual(r1["decision"], "deny")
        self.assertIn("context-rot guard", r1["reason"])
        self.assertIn("<= 120 lines", r1["reason"])

        # Retry allows and acks the code burst bucket for the window
        r1_retry = _run_guard(
            {"conversationId": "wide-burst", "toolCall": {"name": "read_file", "args": {"Path": str(files[1]), "StartLine": 1, "EndLine": 350}}},
            self.state,
        )
        self.assertEqual(r1_retry["decision"], "allow")
        for idx in (2, 3):
            out = _run_guard(
                {"conversationId": "wide-burst", "toolCall": {"name": "read_file", "args": {"Path": str(files[idx]), "StartLine": 1, "EndLine": 350}}},
                self.state,
            )
            self.assertEqual(out["decision"], "allow", f"acked burst should allow wide slice #{idx}")

        # Single wide slice on a 100KB file: 150 lines (~6.4KB) must use slice bytes (allow), not full file bytes
        dense = self.tmp / "dense_100k.py"
        dense.write_text(("payload = '" + "x" * 50 + "'\n") * 1600, encoding="utf-8")  # ~100KB (~63B/line)
        ok_medium = _run_guard(
            {"conversationId": "wide-single-ok", "toolCall": {"name": "read_file", "args": {"Path": str(dense), "StartLine": 1, "EndLine": 150}}},
            self.state,
        )
        self.assertEqual(ok_medium["decision"], "allow")

        # Single wide slice >= 40KB (lines 1..700 ~= 44KB) triggers single-slice large nudge
        too_large = _run_guard(
            {"conversationId": "wide-single-large", "toolCall": {"name": "read_file", "args": {"Path": str(dense), "StartLine": 1, "EndLine": 700}}},
            self.state,
        )
        self.assertEqual(too_large["decision"], "deny")
        self.assertIn("single code slice", too_large["reason"])

    def test_sliced_read_unbounded_eof_and_malformed_bounds(self) -> None:
        fp = self.tmp / "unbounded.py"
        fp.write_text(("val = '" + "y" * 40 + "'\n") * 1200, encoding="utf-8")  # ~60KB (~50B/line)

        # StartLine without EndLine near top -> unbounded >= 40KB -> deny
        top_unbounded = _run_guard(
            {"conversationId": "unb-1", "toolCall": {"name": "read_file", "args": {"Path": str(fp), "StartLine": 1}}},
            self.state,
        )
        self.assertEqual(top_unbounded["decision"], "deny")

        # StartLine near EOF (only ~20 lines / ~1KB left) -> allow without false positive
        tail_unbounded = _run_guard(
            {"conversationId": "unb-2", "toolCall": {"name": "read_file", "args": {"Path": str(fp), "StartLine": 1181}}},
            self.state,
        )
        self.assertEqual(tail_unbounded["decision"], "allow")

        # Inverted or malformed bounds (including Unicode superscript digits) must fail closed (never exempt)
        for idx, bad_args in enumerate((
            {"Path": str(fp), "StartLine": 300, "EndLine": 100},
            {"Path": str(fp), "StartLine": "abc", "EndLine": 50},
            {"Path": str(fp), "StartLine": "1", "EndLine": "²"},
            {"Path": str(fp), "StartLine": 1, "EndLine": True},
        )):
            res = _run_guard(
                {"conversationId": f"bad-slice-{idx}", "toolCall": {"name": "read_file", "args": bad_args}},
                self.state,
            )
            self.assertEqual(res["decision"], "deny", f"malformed slice {bad_args} must fail closed")

        # Count-based burst: 5 wide slices each ~4.4KB (total ~22KB < 25KB) still trips BURST_THRESHOLD=4 on 5th read
        short_line = "x = compute(123456)\n"  # 20 bytes/line -> 220 lines = 4.4KB >= SMALL_TRACKED_BYTES
        for idx in range(5):
            sf = self.tmp / f"cnt_wide_{idx}.py"
            sf.write_text(short_line * 260, encoding="utf-8")
            res = _run_guard(
                {"conversationId": "cnt-burst", "toolCall": {"name": "read_file", "args": {"Path": str(sf), "StartLine": 1, "EndLine": 220}}},
                self.state,
            )
            expected = "deny" if idx == 4 else "allow"
            self.assertEqual(res["decision"], expected, f"count burst wide slice #{idx}: {res}")

    def test_cross_host_offset_limit_semantics_and_huge_file_sampling(self) -> None:
        # 1) Claude Code Read: offset + limit means start + count (NOT start + end_line!)
        fp = self.tmp / "cc_target.py"
        fp.write_text(("item = '" + "z" * 50 + "'\n") * 1200, encoding="utf-8")  # ~72KB (~60B/line)

        # offset=500, limit=50 -> 50 lines (500..549) <= 120 -> allow (previously mapped to EndLine=50!)
        cc_small = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-slice-small",
                "tool_name": "Read",
                "tool_input": {"file_path": str(fp), "offset": 500, "limit": 50},
            },
            self.state,
        )
        self.assertEqual(cc_small["hookSpecificOutput"]["permissionDecision"], "allow")

        # offset=0, limit=80 and limit-only=100 -> small slices -> allow
        for sid, ti in (
            ("cc-zero", {"file_path": str(fp), "offset": 0, "limit": 80}),
            ("cc-lim-only", {"file_path": str(fp), "limit": 100}),
        ):
            res = _run_guard(
                {"hook_event_name": "PreToolUse", "session_id": sid, "tool_name": "Read", "tool_input": ti},
                self.state,
            )
            self.assertEqual(res["hookSpecificOutput"]["permissionDecision"], "allow")

        # offset=100, limit=750 -> ~45KB >= 40KB -> deny
        cc_wide = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-slice-wide",
                "tool_name": "Read",
                "tool_input": {"file_path": str(fp), "offset": 100, "limit": 750},
            },
            self.state,
        )
        self.assertEqual(cc_wide["hookSpecificOutput"]["permissionDecision"], "deny")

        # offset without limit (unbounded) and invalid limit=0 / negative offset -> fail closed (deny)
        for sid, ti in (
            ("cc-unb", {"file_path": str(fp), "offset": 1}),
            ("cc-bad-lim", {"file_path": str(fp), "offset": 1, "limit": 0}),
            ("cc-bad-off", {"file_path": str(fp), "offset": -5, "limit": 50}),
        ):
            res = _run_guard(
                {"hook_event_name": "PreToolUse", "session_id": sid, "tool_name": "Read", "tool_input": ti},
                self.state,
            )
            self.assertEqual(res["hookSpecificOutput"]["permissionDecision"], "deny", f"{sid} should deny: {res}")

        # Codex / generic snake_case read_file with offset/limit
        cx_small = _run_guard(
            {"thread_id": "cx-sl", "tool_name": "read_file", "tool_input": {"file_path": str(fp), "offset": 500, "limit": 50}},
            self.state,
        )
        self.assertEqual(cx_small["decision"], "allow")
        cx_wide = _run_guard(
            {"thread_id": "cx-wide", "tool_name": "read_file", "tool_input": {"file_path": str(fp), "offset": 1, "limit": 750}},
            self.state,
        )
        self.assertEqual(cx_wide["decision"], "deny")

        # 2) Huge file (> 256 KiB) uses O(1) sampled byte estimation
        huge_a = self.tmp / "huge_a.py"
        huge_b = self.tmp / "huge_b.py"
        line50 = "data = '" + "k" * 40 + "'\n"  # 50 bytes/line
        huge_a.write_text(line50 * 6000, encoding="utf-8")  # 300KB > 256KiB
        huge_b.write_text(line50 * 6000, encoding="utf-8")

        # Small slice on huge file -> allow without scanning
        self.assertEqual(
            _run_guard({"conversationId": "huge-s", "toolCall": {"name": "read_file", "args": {"Path": str(huge_a), "StartLine": 1, "EndLine": 120}}}, self.state)["decision"],
            "allow",
        )
        # Wide 300-line slice (~15KB sampled) -> 1st allow, 2nd triggers 25KB burst deny
        self.assertEqual(
            _run_guard({"conversationId": "huge-b", "toolCall": {"name": "read_file", "args": {"Path": str(huge_a), "StartLine": 1, "EndLine": 300}}}, self.state)["decision"],
            "allow",
        )
        self.assertEqual(
            _run_guard({"conversationId": "huge-b", "toolCall": {"name": "read_file", "args": {"Path": str(huge_b), "StartLine": 1, "EndLine": 300}}}, self.state)["decision"],
            "deny",
        )
        # Unbounded slice on huge file -> deny
        self.assertEqual(
            _run_guard({"conversationId": "huge-u", "toolCall": {"name": "read_file", "args": {"Path": str(huge_a), "StartLine": 100}}}, self.state)["decision"],
            "deny",
        )

        # 3) Profiles & prose bucket remain intact for wide slices
        prose_doc = self.tmp / "spec.md"
        prose_doc.write_text(("This is high-density specification prose line.\n") * 1200, encoding="utf-8")  # ~56KB < 80KB prose cap
        self.assertEqual(
            _run_guard({"conversationId": "prose-wide", "toolCall": {"name": "read_file", "args": {"Path": str(prose_doc), "StartLine": 1, "EndLine": 900}}}, self.state)["decision"],
            "allow",
        )
        self.assertEqual(
            _run_guard(
                {"conversationId": "perm-wide", "toolCall": {"name": "read_file", "args": {"Path": str(huge_a), "StartLine": 1, "EndLine": 900}}},
                self.state,
                {"AGENT_OFFLOAD_GUARD_PROFILE": "permissive-read"},
            )["decision"],
            "allow",
        )

    def test_cursor_host_detection_and_response_format(self) -> None:
        big = self.tmp / "cursor_big.py"
        big.write_text("x = 1\n" * 9000, encoding="utf-8")

        # Cursor preToolUse (camelCase + cursor_version) -> Cursor permission/agent_message/user_message shape
        deny_out = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-1",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(deny_out["permission"], "deny")
        self.assertIn("agent_message", deny_out)
        self.assertIn("user_message", deny_out)
        self.assertNotIn("hookSpecificOutput", deny_out)

        # Small slice on same Cursor Read -> permission: allow
        allow_out = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-1",
                "tool_name": "Read",
                "tool_input": {"target_file": str(big), "offset": 1, "limit": 50},
            },
            self.state,
        )
        self.assertEqual(allow_out, {"permission": "allow"})

        # beforeReadFile lifecycle event (without tool_name)
        before_read = _run_guard(
            {
                "hook_event_name": "beforeReadFile",
                "conversation_id": "cur-before-read",
                "file_path": str(big),
            },
            self.state,
        )
        self.assertEqual(before_read["permission"], "deny")
        self.assertIn("agent_message", before_read)

        # StrReplace edit burst across 3 distinct files -> 3rd triggers 1-time soft nudge in Cursor shape
        for idx in range(3):
            target = self.tmp / f"mod_{idx}.py"
            target.write_text("a = 1\n", encoding="utf-8")
            out = _run_guard(
                {
                    "hook_event_name": "preToolUse",
                    "conversation_id": "cur-edit",
                    "tool_name": "StrReplace",
                    "tool_input": {"path": str(target), "old_string": "a = 1", "new_string": "a = 2"},
                },
                self.state,
            )
            if idx < 2:
                self.assertEqual(out, {"permission": "allow"})
            else:
                self.assertEqual(out["permission"], "deny")
                self.assertIn("agent_message", out)

        # Shell & beforeShellExecution under STRICT mode
        strict_shell = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "conversation_id": "cur-shell",
                "tool_name": "Shell",
                "tool_input": {"command": "pytest -q"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(strict_shell["permission"], "deny")
        self.assertIn("STRICT LEAD MODE", strict_shell["agent_message"])

        strict_before_shell = _run_guard(
            {
                "hook_event_name": "beforeShellExecution",
                "conversation_id": "cur-shell-2",
                "command": "rm -rf build",
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(strict_before_shell["permission"], "deny")

        # Zero collision: Claude Code PreToolUse still emits hookSpecificOutput
        cc_out = _run_guard(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "cc-no-collision",
                "tool_name": "Read",
                "tool_input": {"file_path": str(big)},
            },
            self.state,
        )
        self.assertIn("hookSpecificOutput", cc_out)
        self.assertEqual(cc_out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_cursor_task_and_cheap_model_allowlist_boundaries(self) -> None:
        # Allowed cheap models (Cursor 'fast', 'gpt-5.4-mini', 'grok-code-fast-1', 'flash', 'haiku')
        for cheap_model in ("fast", "gpt-5.4-mini", "grok-code-fast-1", "gemini-2.5-flash", "claude-haiku-4-5", "nano"):
            out = _run_guard(
                {
                    "hook_event_name": "preToolUse",
                    "cursor_version": "0.50.0",
                    "conversation_id": "cur-cheap",
                    "tool_name": "Task",
                    "tool_input": {"subagent_type": "research", "model": cheap_model, "prompt": "Scan repo"},
                },
                self.state,
            )
            self.assertEqual(out, {"permission": "allow"}, f"Expected allow for cheap model {cheap_model}")

        # Denied models: empty, inherit, flagship tokens, and hybrid flagship+cheap tokens ('pro-fast')
        for bad_model in ("", "inherit", "claude-opus-4", "claude-sonnet-4", "gemini-2.5-pro", "pro-fast", "opus-mini"):
            out = _run_guard(
                {
                    "hook_event_name": "preToolUse",
                    "cursor_version": "0.50.0",
                    "conversation_id": "cur-bad",
                    "tool_name": "Task",
                    "tool_input": {"subagent_type": "research", "model": bad_model, "prompt": "Scan repo"},
                },
                self.state,
            )
            self.assertEqual(out["permission"], "deny", f"Expected deny for model {bad_model!r}")

    def test_subagent_recursion_isolation_tier1_and_tier2(self) -> None:
        big = self.tmp / "sub_big.py"
        big.write_text("x = 1\n" * 9000, encoding="utf-8")

        # Tier-1 markers exempt subagent read_file calls from Brain context-rot guard
        for marker_fields in (
            {"is_subagent": True},
            {"parent_session_id": "parent-1"},
            {"agent_id": "sub-t1", "agent_type": "research"},
        ):
            out = _run_guard(
                {
                    "hook_event_name": "preToolUse",
                    "cursor_version": "0.50.0",
                    "conversation_id": "cur-t1",
                    "tool_name": "Read",
                    "tool_input": {"path": str(big)},
                    **marker_fields,
                },
                self.state,
            )
            self.assertEqual(out, {"permission": "allow"}, f"Expected Tier-1 exempt for {marker_fields}")

        # Tier-2 lifecycle: subagentStart (cheap model) writes per-agent_id lease
        start_ok = _run_guard(
            {
                "hook_event_name": "subagentStart",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-t2",
                "agent_id": "agent-42",
                "model": "fast",
                "subagent_type": "research",
            },
            self.state,
        )
        self.assertEqual(start_ok, {"permission": "allow"})

        # Delegated subagent with matching agent_id is exempt from Brain context-rot guard
        sub_read = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-t2",
                "agent_id": "agent-42",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(sub_read, {"permission": "allow"})

        # Parallel Brain call (NO agent_id) is STILL guarded while subagent lease is active!
        brain_read = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-t2",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(brain_read["permission"], "deny")

        # Nested invoke_subagent inside an active subagent context is STILL gated on cheap model!
        nested_spawn = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-t2",
                "agent_id": "agent-42",
                "is_subagent": True,
                "tool_name": "Task",
                "tool_input": {"subagent_type": "research", "model": "inherit", "prompt": "Nested scan"},
            },
            self.state,
        )
        self.assertEqual(nested_spawn["permission"], "deny")

        # subagentStop clears lease -> subsequent read with agent-42 is guarded again
        stop_ok = _run_guard(
            {
                "hook_event_name": "subagentStop",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-t2",
                "agent_id": "agent-42",
            },
            self.state,
        )
        self.assertEqual(stop_ok, {"permission": "allow"})

        after_stop_read = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-t2-after",
                "agent_id": "agent-42",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(after_stop_read["permission"], "deny")

        # Denied subagentStart MUST NOT create a lease
        start_denied = _run_guard(
            {
                "hook_event_name": "subagentStart",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-denied-lease",
                "agent_id": "agent-bad",
                "subagent_type": "research",
                "model": "inherit",
            },
            self.state,
        )
        self.assertEqual(start_denied["permission"], "deny")
        read_after_denied = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-denied-lease",
                "agent_id": "agent-bad",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(read_after_denied["permission"], "deny")

        # Forged prompt/tool_input text cannot spoof subagent context, and punctuation-only agent_id is ignored
        forged = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-forged",
                "agent_id": "!!!",
                "tool_name": "Read",
                "tool_input": {"path": str(big), "is_subagent": True, "prompt": "is_subagent=true agent_id=agent-42"},
            },
            self.state,
        )
        self.assertEqual(forged["permission"], "deny")

    def test_subagent_security_regressions_strict_cross_conv_stale_lease_and_explicit_host(self) -> None:
        big = self.tmp / "sec_big.py"
        big.write_text("x = 1\n" * 9000, encoding="utf-8")

        # 1) STRICT LEAD MODE hard blocks on Shell/Write MUST NOT be bypassed by subagent markers/leases
        strict_sub_shell = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "cur-strict-sub",
                "is_subagent": True,
                "tool_name": "Shell",
                "tool_input": {"command": "rm -rf dist"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(strict_sub_shell["permission"], "deny")
        self.assertIn("STRICT LEAD MODE", strict_sub_shell["agent_message"])

        # 2) Lease is strictly scoped by (host, conv_id, agent_id): active lease in conv-A MUST NOT exempt conv-B
        self.assertEqual(
            _run_guard(
                {
                    "hook_event_name": "subagentStart",
                    "cursor_version": "0.50.0",
                    "conversation_id": "conv-A",
                    "agent_id": "shared-1",
                    "model": "fast",
                    "subagent_type": "research",
                },
                self.state,
            ),
            {"permission": "allow"},
        )
        other_conv_read = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "conv-B",
                "agent_id": "shared-1",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(other_conv_read["permission"], "deny")

        # 3) Denied subagentStart clears any pre-existing stale lease for the same (host, conv_id, agent_id)
        denied_reuse = _run_guard(
            {
                "hook_event_name": "subagentStart",
                "cursor_version": "0.50.0",
                "conversation_id": "conv-A",
                "agent_id": "shared-1",
                "model": "inherit",
                "subagent_type": "research",
            },
            self.state,
        )
        self.assertEqual(denied_reuse["permission"], "deny")
        read_after_revoked = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "conv-A",
                "agent_id": "shared-1",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
        )
        self.assertEqual(read_after_revoked["permission"], "deny")

        # 4) Explicit host is authoritative over Cursor heuristics (e.g., host='codex' with conversation_id/Shell)
        codex_explicit = _run_guard(
            {
                "host": "codex",
                "conversation_id": "codex-c1",
                "tool_name": "Shell",
                "tool_input": {"command": "rm -rf dist"},
            },
            self.state,
            {"AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(codex_explicit.get("decision"), "deny")
        self.assertNotIn("permission", codex_explicit)

        cc_explicit = _run_guard(
            {
                "host": "claude-code",
                "conversation_id": "cc-c1",
                "tool_name": "Read",
                "tool_input": {"file_path": str(big)},
            },
            self.state,
        )
        self.assertIn("hookSpecificOutput", cc_explicit)
        self.assertEqual(cc_explicit["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_windows_strict_mode_commands_and_offload_invocations(self) -> None:
        real_offload = str((ROOT / "scripts" / "offload.py").resolve())
        rogue_offload = str((self.tmp / "offload.py").resolve())
        pathlib.Path(rogue_offload).write_text("print('rogue')\n", encoding="utf-8")
        flag_file = str((self.state / "strict_global.flag").resolve())
        other_file = str((self.tmp / "important.py").resolve())

        allowed_cmds = [
            f'python "{real_offload}" show',
            f'py -3 "{real_offload}" run -s research -p hi',
            f'C:\\Python312\\python.exe "{real_offload}" doctor',
            "dir",
            "DIR src",
            "where python",
            "findstr /n TODO README.md",
            "type README.md",
            "Get-ChildItem scripts",
            "Get-Location",
            "Select-String -Path README.md -Pattern Windows",
            f'del "{flag_file}"',
            f'del /f /q "{flag_file}"',
            f'Remove-Item "{flag_file}"',
            f'Remove-Item -Force "{flag_file}"',
        ]
        for cmd in allowed_cmds:
            out = _run_guard(
                {"conversationId": "win-strict-ok", "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
                self.state,
                {"AGENT_OFFLOAD_STRICT": "1"},
            )
            self.assertEqual(out["decision"], "allow", f"Expected allow under strict mode for: {cmd}")

        denied_cmds = [
            f'python "{rogue_offload}" show',
            f'py -3 -c "import os; print(\'{real_offload}\')"',
            "dir & del foo.txt",
            "Get-ChildItem; Remove-Item important.py",
            "type README.md > out.txt",
            f'Remove-Item "{other_file}"',
            f'del "{other_file}"',
            f'Remove-Item "{self.state}/strict_*.flag"',
        ]
        for cmd in denied_cmds:
            out = _run_guard(
                {"conversationId": "win-strict-deny", "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
                self.state,
                {"AGENT_OFFLOAD_STRICT": "1"},
            )
            self.assertEqual(out["decision"], "deny", f"Expected deny under strict mode for: {cmd}")

    def test_antigravity_subagent_detection_stats_and_security_invariants(self) -> None:
        """Issue #191: Antigravity subagents detected via camelCase payload or scoped env without weakening guardrails."""
        big = self.tmp / "ag_sub_big.py"
        big.write_text("x = 1\n" * 9000, encoding="utf-8")
        edit_files = []
        for idx in range(4):
            fp = self.tmp / f"ag_sub_edit_{idx}.py"
            fp.write_text(f"val = {idx}\n", encoding="utf-8")
            edit_files.append(fp)

        # 1) Tier-1 camelCase markers exempt subagent from context_rot_nudge, shell_explore_burst, edit_burst,
        #    AND must not pollute direct_tool_stats.json.
        stats_path = self.state / "direct_tool_stats.json"
        if stats_path.exists():
            stats_path.unlink()

        for conv_suffix, markers in (
            ("parent", {"parentConversationId": "ag-root-1", "rootConversationId": "ag-root-1"}),
            ("root-diff", {"rootConversationId": "ag-root-1"}),
            ("is-sub", {"isSubagent": True}),
            ("parent-sess", {"parentSessionId": "ag-root-1"}),
        ):
            conv = f"ag-sub-{conv_suffix}"
            # Large read_file (would otherwise trigger context_rot_nudge)
            out_read = _run_guard(
                {
                    "conversationId": conv,
                    "cwd": str(self.tmp),
                    "toolCall": {"name": "read_file", "args": {"Path": str(big)}},
                    **markers,
                },
                self.state,
            )
            self.assertEqual(out_read, {"decision": "allow"}, f"Expected read_file allow for {markers}")

            # 4 explore shell commands (would otherwise trigger shell_explore_burst on #4)
            for i in range(4):
                out_sh = _run_guard(
                    {
                        "conversationId": conv,
                        "cwd": str(self.tmp),
                        "toolCall": {"name": "run_command", "args": {"CommandLine": f"grep -rn val_{i} ."}},
                        **markers,
                    },
                    self.state,
                )
                self.assertEqual(out_sh, {"decision": "allow"}, f"Expected shell #{i+1} allow for {markers}")

            # 4 distinct edit_file calls (would otherwise trigger edit_burst)
            for fp in edit_files:
                out_ed = _run_guard(
                    {
                        "conversationId": conv,
                        "cwd": str(self.tmp),
                        "toolCall": {"name": "edit_file", "args": {"Path": str(fp)}},
                        **markers,
                    },
                    self.state,
                )
                self.assertEqual(out_ed, {"decision": "allow"}, f"Expected edit_file allow for {markers}")

        # 2) Tier-0b scoped Antigravity env (`ANTIGRAVITY_CONVERSATION_ID != ANTIGRAVITY_ROOT_CONVERSATION_ID`)
        env_sub = {
            "ANTIGRAVITY_CONVERSATION_ID": "ag-sub-env-1",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID": "ag-root-env-1",
        }
        out_env_read = _run_guard(
            {
                "conversationId": "ag-sub-env-1",
                "cwd": str(self.tmp),
                "toolCall": {"name": "read_file", "args": {"Path": str(big)}},
            },
            self.state,
            env_sub,
        )
        self.assertEqual(out_env_read, {"decision": "allow"})

        # None of the subagent calls above should have written direct_tool_stats.json
        self.assertFalse(stats_path.exists(), "Subagent tool calls must not pollute direct_tool_stats.json")

        # 3) Negative checks: root conversation, mismatched env, cross-host env, and forged args are STILL guarded
        root_same_id = _run_guard(
            {
                "conversationId": "ag-root-same",
                "rootConversationId": "ag-root-same",
                "parentConversationId": "",
                "cwd": str(self.tmp),
                "toolCall": {"name": "read_file", "args": {"Path": str(big)}},
            },
            self.state,
        )
        self.assertEqual(root_same_id["decision"], "deny")

        root_env_equal = _run_guard(
            {
                "conversationId": "ag-root-eq",
                "cwd": str(self.tmp),
                "toolCall": {"name": "read_file", "args": {"Path": str(big)}},
            },
            self.state,
            {
                "ANTIGRAVITY_CONVERSATION_ID": "ag-root-eq",
                "ANTIGRAVITY_ROOT_CONVERSATION_ID": "ag-root-eq",
            },
        )
        self.assertEqual(root_env_equal["decision"], "deny")

        env_mismatch_conv = _run_guard(
            {
                "conversationId": "ag-other-conv",
                "cwd": str(self.tmp),
                "toolCall": {"name": "read_file", "args": {"Path": str(big)}},
            },
            self.state,
            env_sub,
        )
        self.assertEqual(env_mismatch_conv["decision"], "deny")

        cursor_with_ag_env = _run_guard(
            {
                "hook_event_name": "preToolUse",
                "cursor_version": "0.50.0",
                "conversation_id": "ag-sub-env-1",
                "tool_name": "Read",
                "tool_input": {"path": str(big)},
            },
            self.state,
            env_sub,
        )
        self.assertEqual(cursor_with_ag_env["permission"], "deny")

        forged_args = _run_guard(
            {
                "conversationId": "ag-forged-1",
                "cwd": str(self.tmp),
                "toolCall": {
                    "name": "read_file",
                    "args": {
                        "Path": str(big),
                        "parentConversationId": "ag-root-1",
                        "rootConversationId": "ag-root-1",
                        "isSubagent": True,
                    },
                },
            },
            self.state,
        )
        self.assertEqual(forged_args["decision"], "deny")

        # 4) Immutable security invariants STILL enforced inside Antigravity subagents:
        #    - Nested invoke_subagent with inherit/flagship model is blocked
        nested_inherit = _run_guard(
            {
                "conversationId": "ag-sub-env-1",
                "parentConversationId": "ag-root-env-1",
                "rootConversationId": "ag-root-env-1",
                "cwd": str(self.tmp),
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "research", "Model": "inherit", "Prompt": "Scan repo"},
                },
            },
            self.state,
            env_sub,
        )
        self.assertEqual(nested_inherit["decision"], "deny")

        #    - Untrusted ao-* compiled native agent is blocked
        untrusted_ao = _run_guard(
            {
                "conversationId": "ag-sub-env-1",
                "parentConversationId": "ag-root-env-1",
                "rootConversationId": "ag-root-env-1",
                "cwd": str(self.tmp),
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "ao-research", "Model": "flash", "Prompt": "Scan repo"},
                },
            },
            self.state,
            env_sub,
        )
        self.assertEqual(untrusted_ao["decision"], "deny")

        #    - STRICT LEAD MODE hard blocks on mutating commands/writes are NOT bypassed
        strict_mutating = _run_guard(
            {
                "conversationId": "ag-sub-env-1",
                "parentConversationId": "ag-root-env-1",
                "rootConversationId": "ag-root-env-1",
                "cwd": str(self.tmp),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf dist"}},
            },
            self.state,
            {**env_sub, "AGENT_OFFLOAD_STRICT": "1"},
        )
        self.assertEqual(strict_mutating["decision"], "deny")
        self.assertIn("STRICT LEAD MODE", strict_mutating["reason"])


if __name__ == "__main__":
    unittest.main()
