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


if __name__ == "__main__":
    unittest.main()
