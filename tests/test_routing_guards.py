#!/usr/bin/env python3
"""Tests for #130 Phase 1: cross-platform classify_shell, shell_explore_burst, l0_drift, Tier-0 depth & MCP reset."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import platform_io  # noqa: E402
import pre_tool_guard  # noqa: E402


class TestClassifyShell(unittest.TestCase):
    def test_posix_powershell_cmd_codex_and_wrappers(self) -> None:
        cases = [
            ("git status", "status"),
            ("git diff --stat", "status"),
            ("ls -la", "status"),
            ("rg foo scripts/", "explore"),
            ("rg foo scripts/ | head -n 20", "explore"),
            (["bash", "-lc", "rg foo scripts/"], "explore"),
            ("bash -lc 'rg foo scripts/ | head -n 10'", "explore"),
            ("sh -c 'git log -n 5'", "explore"),
            ("env FOO=1 time grep bar a.py", "explore"),
            ("pwsh -NoProfile -Command 'Select-String foo a.py'", "explore"),
            ("powershell -NoProfile -Command 'Get-Content app.log'", "explore"),
            ("cmd /c findstr foo a.py", "explore"),
            ("cmd /c type README.md", "explore"),
            ("pytest tests/", "test"),
            ("python3 -m unittest discover -s tests -q", "test"),
            ("uv run pytest -q", "test"),
            ("npx vitest run", "test"),
            ("go test ./...", "test"),
            ("cargo test", "test"),
            ("make test", "test"),
            ("python3 scripts/offload.py run -s research -p hi", "offload"),
            ("cd /tmp/repo && python3 scripts/offload.py run -s research -p hi", "offload"),
            # Chaining exploration onto offload MUST NOT be exempted as offload
            ("python3 scripts/offload.py run -s research -p hi && rg secret .", "explore"),
            ("rm -rf build/", "mutating"),
            ("sed -i 's/a/b/' foo.py", "mutating"),
            # Unknown commands are never misclassified as explore/test
            ("custom_internal_tool --flag", "unknown"),
            # Issue #161: exploratory python3 -c / heredoc inspection must classify as explore (not unknown)
            ("python3 -c \"import pathlib; print(pathlib.Path('a.py').read_text())\"", "explore"),
            ("python3 -c'print(open(\"a.py\").read())'", "explore"),
            ("python3 -u -c \"print(open('audit.jsonl').read())\"", "explore"),
            ("python3 -uc \"print(open('audit.jsonl').read())\"", "explore"),
            ("python3 -c \"print(open('audit.jsonl', encoding='latin1').read())\"", "explore"),
            ("python3 -c \"print(open('a.py').read().replace('x', 'y'))\"", "explore"),
            ("python3 -c \"import pathlib; print(pathlib.Path('audit.jsonl').open('r').read())\"", "explore"),
            ("python3 - <<'EOF'\nimport json, pathlib\nfor p in pathlib.Path('.').rglob('*.py'):\n    print(p.read_text()[:50])\nEOF", "explore"),
            ("python3 - <<'EOF'\r\nimport pathlib\r\nprint(pathlib.Path('a.py').read_text())\r\nEOF\r\n", "explore"),
            ("cd /tmp/repo && python3 - <<'EOF'\nimport pathlib\nprint(pathlib.Path('a.py').read_text())\nEOF", "explore"),
            # Chained mutating before/after/same-line heredoc or inside env/time-prefixed shell wrappers MUST preserve mutating precedence
            ("rm -rf build && python3 - <<'EOF'\nprint(open('a.py').read())\nEOF", "mutating"),
            ("python3 - <<'EOF' && rm -rf build\nprint(open('a.py').read())\nEOF", "mutating"),
            ("python3 - <<'EOF' | tee out.txt\nprint(open('a.py').read())\nEOF", "mutating"),
            ("python3 - <<'EOF'\nprint(open('a.py').read())\nEOF\nrm -rf build", "mutating"),
            ("bash -ec \"python3 -c 'print(open(\\\"a.py\\\").read())' && rm -rf build\"", "mutating"),
            (["bash", "-ec", "python3 -c 'print(open(\"a.py\").read())' && rm -rf build"], "mutating"),
            ("env bash -c \"cat a.py && rm -rf build\"", "mutating"),
            (["env", "bash", "-c", "cat a.py && rm -rf build"], "mutating"),
            ("time bash -lc \"rg foo . && rm -rf build\"", "mutating"),
            # Script arguments named -c must NOT be misclassified as inline python -c
            ("python3 scripts/tool.py -c \"open('a.py').read()\"", "unknown"),
            ("python3 scripts/check_release.py -c \"open('x.txt', 'w')\"", "unknown"),
            # Mutating inline python stays mutating; pure math/print stays unknown
            ("python3 -c \"import pathlib; pathlib.Path('x.txt').write_text('hi')\"", "mutating"),
            ("python3 -c \"open('x.txt', 'w').write('hi')\"", "mutating"),
            ("python3 -c \"m='w'; open('x.txt', m).write('hi')\"", "mutating"),
            ("python3 -c \"import os; print(open('a.py').read()); os.remove('a.py')\"", "mutating"),
            ("python3 -c \"open('x.txt', encoding='utf-8', mode='a').write('hi')\"", "mutating"),
            ("python3 -c \"import pathlib; pathlib.Path('x.txt').open('wb').write(b'hi')\"", "mutating"),
            ("python3 -c \"print(1 + 2)\"", "unknown"),
            ("python3 scripts/check_release.py --tag v1.12.2", "unknown"),
        ]
        for cmd, expected in cases:
            with self.subTest(cmd=cmd):
                self.assertEqual(pre_tool_guard.classify_shell(cmd), expected)

        # Simulate Windows (posix=False shlex) to prevent cross-platform quoting regressions
        win_cases = [
            ("bash -ec \"python3 -c 'print(open(\\\"a.py\\\").read())' && rm -rf build\"", "mutating"),
            ("env bash -c \"cat a.py && rm -rf build\"", "mutating"),
            ("python3 - <<'EOF'\r\nimport pathlib\r\nprint(pathlib.Path('a.py').read_text())\r\nEOF\r\n", "explore"),
            ("python3 - <<'EOF' && rm -rf build\r\nprint(open('a.py').read())\r\nEOF", "mutating"),
        ]
        with mock.patch.object(platform_io, "is_windows", return_value=True):
            for cmd, expected in win_cases:
                with self.subTest(win_cmd=cmd):
                    self.assertEqual(pre_tool_guard.classify_shell(cmd), expected)


class TestRoutingGuardsBehavior(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._td.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True)
        self.repo_dir = self.root / "repo"
        self.repo_dir.mkdir(parents=True)
        (self.repo_dir / ".git").mkdir()
        self._orig_state_dir = pre_tool_guard.STATE_DIR
        pre_tool_guard.STATE_DIR = self.state_dir

    def tearDown(self) -> None:
        pre_tool_guard.STATE_DIR = self._orig_state_dir
        self._td.cleanup()

    def _run_bash(self, cmd: str | list[str], *, conv: str = "conv-1", host: str = "claude-code") -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": conv,
            "cwd": str(self.repo_dir),
            "tool_name": "Bash" if host == "claude-code" else "shell",
            "tool_input": {"command": cmd},
        }
        return pre_tool_guard.evaluate_payload(payload)

    def _decision(self, res: dict) -> str:
        if "hookSpecificOutput" in res:
            return str(res["hookSpecificOutput"].get("permissionDecision", ""))
        if "permission" in res:
            return str(res["permission"])
        return str(res.get("decision", ""))

    def test_shell_explore_burst_nudge_and_mcp_marker_reset(self) -> None:
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0", "AGENT_OFFLOAD_STRICT": "0"}):
            for _ in range(3):
                self.assertEqual(self._decision(self._run_bash("rg foo scripts/")), "allow")
            # 4th triggers 1-time soft nudge
            res4 = self._run_bash("rg foo scripts/")
            self.assertEqual(self._decision(res4), "deny")
            self.assertIn("shell exploration guard", res4["hookSpecificOutput"]["permissionDecisionReason"])
            # 5th is allowed (1-time nudge already acked)
            self.assertEqual(self._decision(self._run_bash("rg foo scripts/")), "allow")

            # Touching MCP/CLI offload marker resets the burst window cleanly
            platform_io.touch_last_offload_marker(cwd=self.repo_dir, state_dir=self.state_dir)
            for _ in range(3):
                self.assertEqual(self._decision(self._run_bash("rg bar scripts/")), "allow")
            res_after = self._run_bash("rg bar scripts/")
            self.assertEqual(self._decision(res_after), "deny")

    def test_shell_test_burst_strict_blocks_while_status_allowed(self) -> None:
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0", "AGENT_OFFLOAD_STRICT": "1"}):
            # Single status stays allowed even in strict mode
            self.assertEqual(self._decision(self._run_bash("git status", conv="conv-s")), "allow")
            # 3rd repeated explore command in strict mode (explore threshold=4)
            for _ in range(3):
                self.assertEqual(self._decision(self._run_bash("rg foo scripts/", conv="conv-s")), "allow")
            res4 = self._run_bash("rg foo scripts/", conv="conv-s")
            self.assertEqual(self._decision(res4), "deny")
            self.assertIn("STRICT LEAD MODE", res4["hookSpecificOutput"]["permissionDecisionReason"])

    def test_l0_cumulative_edit_drift_and_edit_burst_dedupe(self) -> None:
        f1 = self.repo_dir / "a.py"
        f1.write_text("x = 1\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0", "AGENT_OFFLOAD_STRICT": "0"}):
            # Cumulative lines >= 40 on a single file triggers l0_drift (without hitting 3-file edit_burst)
            big_new = "\n".join(f"line_{i} = {i}" for i in range(45))
            payload = {
                "hook_event_name": "PreToolUse",
                "session_id": "conv-l0",
                "cwd": str(self.repo_dir),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(f1), "old_string": "x = 1", "new_string": big_new},
            }
            res = pre_tool_guard.evaluate_payload(payload)
            self.assertEqual(self._decision(res), "deny")
            self.assertIn("cumulative L0 edit drift guard", res["hookSpecificOutput"]["permissionDecisionReason"])
            # Retry once is allowed (1-time soft nudge)
            res2 = pre_tool_guard.evaluate_payload(payload)
            self.assertEqual(self._decision(res2), "allow")

            # Verify edit_burst firing suppresses l0_drift double-nudge on the 4th distinct file
            for idx in range(4):
                fp = self.repo_dir / f"m{idx}.py"
                fp.write_text("x = 1\n", encoding="utf-8")
                ep = {
                    "hook_event_name": "PreToolUse",
                    "session_id": "conv-dedupe",
                    "cwd": str(self.repo_dir),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": str(fp), "old_string": "x = 1", "new_string": "x = 2"},
                }
                r = pre_tool_guard.evaluate_payload(ep)
                if idx == 2:
                    self.assertEqual(self._decision(r), "deny")
                    self.assertIn("multi-file edit guard", r["hookSpecificOutput"]["permissionDecisionReason"])
                    # Retry once to ack edit_burst
                    self.assertEqual(self._decision(pre_tool_guard.evaluate_payload(ep)), "allow")
                elif idx == 3:
                    # 4th distinct file: suppressed (not double-nudged by l0_drift)
                    self.assertEqual(self._decision(r), "allow")

    def test_tier0_agent_offload_depth_exempts_balanced_but_keeps_security_floor(self) -> None:
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "1", "AGENT_OFFLOAD_STRICT": "0"}):
            # Worker running 6 rg commands is NEVER nudged to offload its own work
            for _ in range(6):
                self.assertEqual(self._decision(self._run_bash("rg foo scripts/", conv="conv-d")), "allow")
            # Immutable security floor: bare inherit explore subagent MUST STILL BE BLOCKED
            sub_payload = {
                "hook_event_name": "PreToolUse",
                "session_id": "conv-d",
                "cwd": str(self.repo_dir),
                "tool_name": "Agent",
                "tool_input": {"subagent_type": "Explore", "prompt": "scan repo"},
            }
            res_sub = pre_tool_guard.evaluate_payload(sub_payload)
            self.assertEqual(self._decision(res_sub), "deny")

    def test_shell_edit_and_l0_nudges_emit_guardrail_audit_events(self) -> None:
        import audit as _audit

        recorded: list[dict] = []
        f1 = self.repo_dir / "audit_a.py"
        f1.write_text("x = 1\n", encoding="utf-8")
        with (
            mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0", "AGENT_OFFLOAD_STRICT": "0"}),
            mock.patch.object(pre_tool_guard, "_record_guard_telemetry", side_effect=recorded.append),
        ):
            # Trigger shell_explore_burst
            for _ in range(4):
                self._run_bash("rg needle scripts/", conv="conv-audit-shell")
            # Trigger l0_drift
            big_new = "\n".join(f"v{i} = {i}" for i in range(45))
            pre_tool_guard.evaluate_payload({
                "hook_event_name": "PreToolUse",
                "session_id": "conv-audit-l0",
                "cwd": str(self.repo_dir),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(f1), "old_string": "x = 1", "new_string": big_new},
            })
            # Trigger edit_burst (3 distinct files)
            for idx in range(3):
                fp = self.repo_dir / f"audit_eb_{idx}.py"
                fp.write_text("x = 1\n", encoding="utf-8")
                pre_tool_guard.evaluate_payload({
                    "hook_event_name": "PreToolUse",
                    "session_id": "conv-audit-eb",
                    "cwd": str(self.repo_dir),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": str(fp), "old_string": "x = 1", "new_string": "x = 2"},
                })
        reasons = [e.get("guardrail_reason") for e in recorded if isinstance(e, dict)]
        self.assertIn("shell_explore_burst", reasons)
        self.assertIn("l0_drift", reasons)
        self.assertIn("edit_burst", reasons)
        self.assertTrue(all(e.get("event") == "guardrail" and e.get("outcome") == "blocked" for e in recorded))
        _ = _audit

    def test_antigravity_subagent_payload_and_direct_tool_stats(self) -> None:
        ag_sub = {
            "conversationId": "ag-conv-1",
            "toolCall": {
                "name": "invoke_subagent",
                "arguments": {"TypeName": "research", "Model": "inherit", "Prompt": "scan codebase"},
            },
        }
        res = pre_tool_guard.evaluate_payload(ag_sub)
        self.assertEqual(res.get("decision"), "deny")

        # Direct tool calls record stats in direct_tool_stats.json
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0", "AGENT_OFFLOAD_STRICT": "0"}):
            self._run_bash("git status", conv="conv-stats")
            stats_path = self.state_dir / "direct_tool_stats.json"
            self.assertTrue(stats_path.is_file())
            data = json.loads(stats_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(sum(r.get("direct_tool_calls", 0) for r in data.get("repos", {}).values()), 1)

    def test_python_heredoc_and_inline_explore_trigger_shell_burst(self) -> None:
        """Issue #161 negative bypass regression: repeated exploratory python3 -c/heredoc triggers shell_explore_burst."""
        heredoc_cmd = "python3 - <<'EOF'\nimport pathlib\nprint(len(pathlib.Path('a.py').read_text()))\nEOF"
        inline_cmd = "python3 -c \"import os; print(os.listdir('.'))\""
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0", "AGENT_OFFLOAD_STRICT": "0"}):
            self.assertEqual(self._decision(self._run_bash(heredoc_cmd, conv="conv-py")), "allow")
            self.assertEqual(self._decision(self._run_bash(inline_cmd, conv="conv-py")), "allow")
            self.assertEqual(self._decision(self._run_bash(heredoc_cmd, conv="conv-py")), "allow")
            res4 = self._run_bash(inline_cmd, conv="conv-py")
            self.assertEqual(self._decision(res4), "deny")
            self.assertIn("shell exploration guard", res4["hookSpecificOutput"]["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
