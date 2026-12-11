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
        guard_path = command.split("python3 ", 1)[1]
        self.assertTrue(os.path.isabs(guard_path), guard_path)
        self.assertTrue(guard_path.endswith("scripts/pre_tool_guard.py"), guard_path)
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


if __name__ == "__main__":
    unittest.main()
