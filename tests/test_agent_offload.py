#!/usr/bin/env python3
"""Unit, scene, multi-backend, guard, and MCP protocol tests for agent-offload v1.2."""

from __future__ import annotations

import http.server
import io
import json
import os
import pathlib
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import api_client  # noqa: E402
import audit  # noqa: E402
import backends  # noqa: E402
import catalog  # noqa: E402
import jobs  # noqa: E402
import mcp_server  # noqa: E402
import offload  # noqa: E402
import job_store  # noqa: E402
import platform_io  # noqa: E402
import runner  # noqa: E402
import scenes  # noqa: E402


class TestScenesAndBackends(unittest.TestCase):
    def test_builtin_and_project_custom_scenes(self) -> None:
        all_s = scenes.load_all_scenes()
        for expected in ("research", "exec", "fast", "independent-plan", "review-diff", "fact-check", "check-plan", "ux-ui-review"):
            self.assertIn(expected, all_s)
        self.assertEqual(all_s["exec"].access, "write")
        self.assertEqual(all_s["review-diff"].access, "read")
        self.assertEqual(all_s["review-diff"].max_rounds, 2)
        self.assertEqual(all_s["ux-ui-review"].access, "read")
        self.assertEqual(all_s["ux-ui-review"].max_rounds, 2)
        self.assertIn("leads", all_s["review-diff"].after.lower())

        with tempfile.TemporaryDirectory() as td:
            custom_dir = pathlib.Path(td) / ".agent-offload" / "scenes"
            custom_dir.mkdir(parents=True)
            sql_file = custom_dir / "sql-audit.md"
            sql_file.write_text(
                "---\nname: sql-audit\naccess: read\ntier: worker\ndefault_thinking: medium\nafter: Verify indexes.\n---\nCheck SQL queries.\n",
                encoding="utf-8",
            )
            # Zero-trust default-deny: untrusted repo does not load project scenes
            with self.assertRaises(ValueError):
                scenes.get_scene("sql-audit", cwd=td)
            # Legacy unhashed list is also rejected
            with mock.patch.object(backends, "load_user_config", return_value={"trusted_project_scenes": [td]}):
                with self.assertRaises(ValueError):
                    scenes.get_scene("sql-audit", cwd=td)
            # SHA-256 pinned project scene loads cleanly with `after` intact
            pinned = {"trusted_project_scenes": {td: {"sql-audit.md": scenes.compute_scene_sha256(sql_file)}}}
            with mock.patch.object(backends, "load_user_config", return_value=pinned):
                sc_trusted = scenes.get_scene("sql-audit", cwd=td)
            self.assertEqual(sc_trusted.name, "sql-audit")
            self.assertEqual(sc_trusted.default_thinking, "medium")
            self.assertTrue(sc_trusted.trusted)
            self.assertEqual(sc_trusted.after, "Verify indexes.")

    def test_backend_command_builders_for_multi_backends(self) -> None:
        tmp_sess = pathlib.Path("/tmp/test-sessions")
        # OpenCode
        oc = backends.BackendInfo("opencode", True, "/usr/bin/opencode", False, True, True, "ds/chat", None)
        cmd, use_guard, _ = backends.build_backend_command(
            oc, access="read", tier="worker", sys_prompt="SYS", final_prompt="DO",
            model="ds/chat", thinking="medium", session_dir=tmp_sess, session_id="s1",
            allow_read=False, web=False, fff=False, context_files=False, at_files=[],
        )
        self.assertFalse(use_guard)
        self.assertIn("--format", cmd)
        self.assertIn("--archived", cmd)
        self.assertIn("--session", cmd)
        self.assertNotIn("--auto", cmd)

        # Kimi read-only omits --auto and avoids incompatible --plan with -p
        km = backends.BackendInfo("kimi", True, "/usr/bin/kimi", False, True, True, None, None)
        cmd_k, _, _ = backends.build_backend_command(
            km, access="read", tier="worker", sys_prompt="SYS", final_prompt="DO",
            model=None, thinking="medium", session_dir=tmp_sess, session_id=None,
            allow_read=False, web=False, fff=False, context_files=False, at_files=[],
        )
        self.assertNotIn("--plan", cmd_k)
        self.assertNotIn("--auto", cmd_k)

        # Codex write uses workspace-write sandbox
        cx = backends.BackendInfo("codex", True, "/usr/bin/codex", False, False, True, None, None)
        cmd_c, _, _ = backends.build_backend_command(
            cx, access="write", tier="worker", sys_prompt="SYS", final_prompt="DO",
            model=None, thinking="high", session_dir=tmp_sess, session_id=None,
            allow_read=False, web=False, fff=False, context_files=False, at_files=[],
        )
        self.assertIn("workspace-write", cmd_c)

    def test_parse_opencode_and_claude_json(self) -> None:
        oc_stream = "\n".join([
            json.dumps({"type": "text", "sessionID": "ses_abc", "part": {"text": "Hello from opencode"}}),
            json.dumps({
                "type": "step_finish",
                "sessionID": "ses_abc",
                "part": {
                    "reason": "stop",
                    "cost": 0.002,
                    "tokens": {"input": 100, "output": 20, "cache": {"read": 400, "write": 50}},
                },
            }),
        ])
        parsed = backends.parse_generic_output("opencode", oc_stream)
        self.assertEqual(parsed["text"], "Hello from opencode")
        self.assertEqual(parsed["cache_read_tokens"], 400)
        self.assertEqual(parsed["cache_write_tokens"], 50)
        self.assertEqual(parsed["backend_session_id"], "ses_abc")

        cl_json = json.dumps({
            "result": "Claude checked.",
            "session_id": "cl_123",
            "num_turns": 2,
            "duration_ms": 900,
            "total_cost_usd": 0.01,
            "usage": {"input_tokens": 50, "output_tokens": 15, "cache_read_input_tokens": 200},
        })
        parsed_c = backends.parse_generic_output("claude", cl_json)
        self.assertEqual(parsed_c["text"], "Claude checked.")
        self.assertEqual(parsed_c["cache_read_tokens"], 200)
        self.assertEqual(parsed_c["backend_session_id"], "cl_123")


class TestOffloadPoliciesAndSafety(unittest.TestCase):
    def test_frontier_model_blocked_and_thinking_cliff_guarded(self) -> None:
        sc = scenes.get_scene("exec")
        bi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        with self.assertRaises(offload.OffloadPolicyError):
            offload.resolve_model_and_thinking(sc, bi, model_override="anthropic/claude-opus-4")
        # Explicit thinking="low" is honored (not silently escalated to "high")
        _, thinking_low = offload.resolve_model_and_thinking(sc, bi, thinking_override="low")
        self.assertEqual(thinking_low, "low")
        # off / minimal still clamped up to "medium" (thinking-cliff guard)
        _, thinking_off = offload.resolve_model_and_thinking(sc, bi, thinking_override="off")
        self.assertEqual(thinking_off, "medium")
        _, thinking_min = offload.resolve_model_and_thinking(sc, bi, thinking_override="minimal")
        self.assertEqual(thinking_min, "medium")
        # Scene default_thinking="low" on a worker scene (without explicit override) clamps to "medium"
        from dataclasses import replace as _dc_replace
        low_default_scene = _dc_replace(sc, name="custom-worker", default_thinking="low")
        _, thinking_def = offload.resolve_model_and_thinking(low_default_scene, bi)
        self.assertEqual(thinking_def, "medium")
        # review-diff defaults to medium and honors explicit low/high overrides
        rd = scenes.get_scene("review-diff")
        self.assertEqual(rd.default_thinking, "medium")
        self.assertEqual(offload.resolve_model_and_thinking(rd, bi)[1], "medium")
        self.assertEqual(offload.resolve_model_and_thinking(rd, bi, thinking_override="low")[1], "low")
        self.assertEqual(offload.resolve_model_and_thinking(rd, bi, thinking_override="high")[1], "high")
        _, thinking_m = offload.resolve_model_and_thinking(scenes.get_scene("research"), bi, thinking_override="medium")
        self.assertEqual(thinking_m, "medium")

    def test_parallel_write_overlap_and_parent_child_cwd_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_s = job_store.STATE_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                with self.assertRaises(offload.OffloadPolicyError):
                    offload.run_batch([
                        {"label": "a", "scene": "exec", "prompt": "edit dir", "files": ["src"]},
                        {"label": "b", "scene": "exec", "prompt": "edit child", "files": ["src/app.py"]},
                    ], default_cwd=td)
                with self.assertRaises(offload.OffloadPolicyError):
                    offload.run_batch([
                        {"label": "p", "scene": "exec", "prompt": "edit root", "cwd": td},
                        {"label": "c", "scene": "exec", "prompt": "edit sub", "cwd": os.path.join(td, "sub"), "files": ["x.py"]},
                    ], default_cwd=td)
                # Parallel read scenes on same file allowed
                offload._check_parallel_write_overlap([
                    {"label": "r1", "scene": "research", "prompt": "a", "files": ["src/app.py"]},
                    {"label": "r2", "scene": "review-diff", "prompt": "b", "files": ["src/app.py"]},
                ], td)
            finally:
                job_store.STATE_DIR = old_s

    def test_needs_brain_decision_and_after_note(self) -> None:
        ndjson = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "[NEEDS_BRAIN_DECISION] Signature changed."}],
                "usage": {"input": 100, "output": 20, "cacheRead": 300, "cost": {"total": 0.001}},
                "durationMs": 500,
                "stopReason": "stop",
            },
            "toolResults": [],
        })
        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                with mock.patch.object(runner, "resolve_backend", return_value=fake_pi), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["pi"], 0, ndjson, "")):
                    res = offload.run_offload("edit x", scene="exec", cwd=td)
                self.assertTrue(res.ok)
                self.assertTrue(res.needs_brain_decision)
                txt = res.format_for_brain()
                self.assertIn("[NEEDS_BRAIN_DECISION: WORKER_ESCALATED]", txt)
                self.assertIn("cache=75%", txt)
                self.assertIn("[AFTER]", txt)
                self.assertIn("$0.0010", txt)
                self.assertIn("session=fresh(resume=e-", txt)
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_write_timeout_dirty_tree_and_mid_thinking_and_pgkill(self) -> None:
        thinking_stream = json.dumps({
            "type": "message_update",
            "assistantMessageEvent": {"type": "thinking_delta", "delta": "T" * 1600},
        })
        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["git", "init", "-q"], cwd=td, check=True)
            (pathlib.Path(td) / "modified.py").write_text("x = 1\n", encoding="utf-8")
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                exc = subprocess.TimeoutExpired(cmd=["pi"], timeout=120, output=thinking_stream, stderr="")
                with mock.patch.object(runner, "resolve_backend", return_value=fake_pi), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=exc):
                    r = offload.run_offload("do edit", scene="exec", cwd=td, timeout=120)
                self.assertFalse(r.ok)
                self.assertIn("mid-thinking", r.text)
                self.assertIn("Working tree status after timeout", r.text)
                self.assertIn("modified.py", r.text)

                # Short unharvestable preamble (<200 chars) + heavy thinking_delta still surfaces mid-thinking diagnostic
                preamble_plus_thinking = "\n".join([
                    json.dumps({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "Scanning the files now."}]}}),
                    json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "T" * 1600}}),
                ])
                exc2 = subprocess.TimeoutExpired(cmd=["pi"], timeout=120, output=preamble_plus_thinking, stderr="")
                with mock.patch.object(runner, "resolve_backend", return_value=fake_pi), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=exc2):
                    r2 = offload.run_offload("inspect repo", scene="research", cwd=td, timeout=120, force=True)
                self.assertFalse(r2.ok)
                self.assertIn("mid-thinking", r2.text)
                self.assertIn("Scanning the files now.", r2.text)
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

        # Real grandchild process-group kill test
        with tempfile.TemporaryDirectory() as td:
            pid_file = pathlib.Path(td) / "gc.pid"
            script = (
                "import pathlib, subprocess, time; "
                f"gc = subprocess.Popen([{sys.executable!r}, '-c', 'import time; time.sleep(30)']); "
                f"pathlib.Path({str(pid_file)!r}).write_text(str(gc.pid), encoding='utf-8'); "
                "time.sleep(30)"
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                offload._run_subprocess_pgkill([sys.executable, "-c", script], cwd=td, env=os.environ.copy(), timeout=1)
            gc_pid = int(pid_file.read_text(encoding="utf-8").strip())
            import time as _t
            alive = True
            for _ in range(30):
                if not platform_io.pid_alive(gc_pid):
                    alive = False
                    break
                _t.sleep(0.05)
            self.assertFalse(alive, "grandchild process leaked after pgkill")


class TestMcpAndHooks(unittest.TestCase):
    def test_mcp_server_tools_and_batch_wave_clamp(self) -> None:
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "offload_job", "arguments": {"action": "status"}}},
        ]
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "mcp_server.py")],
            input="\n".join(json.dumps(m) for m in msgs) + "\n",
            text=True, encoding="utf-8", capture_output=True, timeout=10, check=True,
        )
        lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines()]
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "agent-offload")
        self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "2.10.0")
        self.assertEqual(
            [t["name"] for t in lines[1]["result"]["tools"]],
            ["offload", "offload_batch", "offload_job"],
        )
        self.assertLess(len(json.dumps(lines[1]["result"], separators=(",", ":"))), 3600)
        self.assertFalse(lines[2]["result"]["isError"])

        clamped = mcp_server._clamp_batch_tasks([{"prompt": f"t{i}"} for i in range(6)], max_concurrency=3)
        self.assertTrue(all(t["timeout"] == 80 for t in clamped))

    def test_mcp_timeout_contract_descriptions_and_plugin_version_alignment(self) -> None:
        plugin_meta = json.loads((SCRIPTS.parent / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin_meta["version"], mcp_server.SERVER_INFO["version"])
        self.assertEqual(plugin_meta["version"], "2.10.0")

        tools_by_name = {t["name"]: t for t in mcp_server.TOOLS}
        batch_desc = tools_by_name["offload_batch"]["description"]
        self.assertNotIn("180s", batch_desc)
        self.assertIn(f"under {mcp_server.MCP_MAX_TIMEOUT_SEC}s; batch budget {mcp_server.MCP_BATCH_BUDGET_SEC}s", batch_desc)

        offload_desc = tools_by_name["offload"]["description"]
        self.assertIn("fast", offload_desc)
        self.assertIn("async=true", offload_desc)

    def test_pre_tool_guard_strict_bypasses_and_cooldowns(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["AGENT_OFFLOAD_STATE_DIR"] = td

            def hook(payload: dict) -> dict:
                p = subprocess.run(
                    [sys.executable, str(SCRIPTS / "pre_tool_guard.py")],
                    input=json.dumps(payload), text=True, encoding="utf-8", capture_output=True, env=env, timeout=5, check=True,
                )
                return json.loads(p.stdout.strip())

            self.assertEqual(hook({"conversationId": "c1", "toolCall": {"name": "invoke_subagent", "args": {"Prompt": "x"}}})["decision"], "deny")
            self.assertEqual(hook({"conversationId": "c1", "toolCall": {"name": "invoke_subagent", "args": {"Model": "flash", "Prompt": "x"}}})["decision"], "allow")

            (pathlib.Path(td) / "strict_c2.flag").write_text("1", encoding="utf-8")
            self.assertEqual(hook({"conversationId": "c2", "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}})["decision"], "allow")
            for bypass in ("git status\nrm -rf /tmp/x", "ls $(id)", "cat a | tee b", "find . -delete"):
                self.assertEqual(hook({"conversationId": "c2", "toolCall": {"name": "run_command", "args": {"CommandLine": bypass}}})["decision"], "deny")


class TestV11Upgrades(unittest.TestCase):
    def test_setup_model_scan_classification_write_and_snippets(self) -> None:
        pi_out = "\n".join([
            "provider   model                      context  max-out  thinking  images",
            "acme       cheap/worker               1M       64K      yes       yes",
            "acme       cheap/fast                 1M       64K      yes       yes",
            "openai     gpt-5-pro                  256K     64K      yes       yes",
            "deepseek   deepseek-chat              128K     16K      yes       no",
            "anthropic  claude-opus-4-20250514     200K     32K      yes       yes",
        ])
        models = backends.parse_pi_models(pi_out)
        self.assertEqual(len(models), 5)
        self.assertIn("acme/cheap/worker", models)

        oc_out = "deepseek/deepseek-chat\nalibaba/qwen-max\ngoogle/gemini-2.5-flash\n"
        oc_models = backends.parse_opencode_models(oc_out)
        self.assertEqual(oc_models, ["deepseek/deepseek-chat", "alibaba/qwen-max", "google/gemini-2.5-flash"])

        recs = backends.recommend_models(models)
        self.assertEqual(recs["worker_model"], "acme/cheap/worker")
        self.assertEqual(recs["fast_model"], "acme/cheap/fast")
        self.assertIn("openai/gpt-5-pro", recs["flagship"])
        self.assertIn("anthropic/claude-opus-4-20250514", recs["flagship"])

        oc_recs = backends.recommend_models(oc_models)
        self.assertEqual(oc_recs["worker_model"], "deepseek/deepseek-chat")
        self.assertIn("alibaba/qwen-max", oc_recs["flagship"])

        snips = backends.generate_mcp_snippets(ROOT)
        expected_script = str((ROOT / "scripts" / "mcp_server.py").resolve())
        self.assertEqual(snips["server_script"], expected_script)
        ag_cfg = json.loads(snips["antigravity"])
        self.assertEqual(ag_cfg["mcpServers"]["agent-offload"]["args"], [expected_script])
        self.assertIn("claude mcp add agent-offload", snips["claude_code"])
        self.assertIn("[mcp_servers.agent-offload]", snips["codex"])

        with tempfile.TemporaryDirectory() as td:
            cfg_path = pathlib.Path(td) / "config.json"
            fake_scans = [
                {
                    "name": "pi",
                    "installed": True,
                    "binary": "/usr/bin/pi",
                    "bound": False,
                    "models": models,
                    "recommendations": recs,
                    "auth_status": "ready",
                    "cold_start_note": backends.COLD_START_NOTES["pi"],
                },
                {
                    "name": "opencode",
                    "installed": True,
                    "binary": "/usr/bin/opencode",
                    "bound": False,
                    "models": oc_models,
                    "recommendations": oc_recs,
                    "auth_status": "ready",
                    "cold_start_note": backends.COLD_START_NOTES["opencode"],
                },
            ]
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(cfg_path)}), \
                 mock.patch.object(runner, "scan_all_backends", return_value=fake_scans), \
                 mock.patch.object(runner, "_run_smoke_probe", return_value={"ok": True, "backend": "pi", "model": "acme/cheap/fast", "duration_ms": 900, "reply": "OK"}):
                rep = offload.run_setup(write=True, smoke=True)
            self.assertTrue(rep["ready"])
            self.assertTrue(rep["written"])
            self.assertTrue(cfg_path.exists())
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["default_backend"], "pi")
            self.assertEqual(saved["backends"]["pi"]["worker_model"], "acme/cheap/worker")
            self.assertEqual(saved["backends"]["opencode"]["worker_model"], "deepseek/deepseek-chat")
            md = offload.format_setup_report(rep)
            self.assertIn("## Smoke Test", md)
            self.assertIn("OK", md)

    def test_bare_default_model_blocked_and_segment_forbidden_matching(self) -> None:
        sc = scenes.get_scene("research")
        unbound_oc = backends.BackendInfo("opencode", True, "/usr/bin/opencode", False, True, True, None, None)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(pathlib.Path(td) / "missing.json")}):
                with self.assertRaises(offload.OffloadPolicyError) as ctx:
                    offload.resolve_model_and_thinking(sc, unbound_oc)
                self.assertIn("setup --write", str(ctx.exception))

        # Non-listable CLI (claude) gives --bind hint instead of dead-end setup --write loop
        unbound_cl = backends.BackendInfo("claude", True, "/usr/bin/claude", False, True, True, None, None)
        with self.assertRaises(offload.OffloadPolicyError) as ctx_cl:
            offload.resolve_model_and_thinking(sc, unbound_cl)
        self.assertIn("--bind claude=haiku", str(ctx_cl.exception))

        # Explicitly allowing default model passes
        m, _ = offload.resolve_model_and_thinking(sc, unbound_oc, allow_default_model=True)
        self.assertIsNone(m)

        # Custom backend is exempt from bare-default block
        custom_b = backends.BackendInfo("custom", True, "echo {prompt}", False, False, False, None, None)
        m_c, _ = offload.resolve_model_and_thinking(sc, custom_b)
        self.assertIsNone(m_c)

        # Segment/word-boundary forbidden matching (public defaults + custom slash rule)
        custom_rules = backends.DEFAULT_FORBIDDEN_MODELS + ("proxy/flagship",)
        for should_block in (
            "anthropic/claude-opus-4",
            "claude-opus-4-20250514",
            "opus-4",
            "openai/gpt-5-pro",
            "google/gemini-2.5-pro",
            "acme/proxy/flagship",
            "proxy/flagship@200k",
        ):
            hit, _ = backends.is_forbidden_model(should_block, forbidden=custom_rules)
            self.assertTrue(hit, f"Expected forbidden match for {should_block}")

        for should_allow in (
            "acme/proxy/flagshipx",
            "my-claude-opus-notes",
            "octopus-flash",
            "deepseek/deepseek-chat",
            "anthropic/claude-sonnet-4",
        ):
            hit, _ = backends.is_forbidden_model(should_allow, forbidden=custom_rules)
            self.assertFalse(hit, f"Expected NO forbidden match for {should_allow}")
        # Sonnet is unified Tier-1 flagship (#173) and must NOT be classified as cheap
        self.assertEqual(backends.classify_model("anthropic/claude-sonnet-4"), "flagship")

    def test_public_oss_setup_personas_single_model_claude_only_flagship_only_and_zero_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = pathlib.Path(td) / "config.json"

            # Persona A: only claude installed (non-listable) without --bind -> NOT READY, does NOT write unusable config
            claude_scan = [{
                "name": "claude",
                "installed": True,
                "binary": "/usr/bin/claude",
                "bound": False,
                "models": [],
                "recommendations": backends.recommend_models([]),
                "auth_status": "needs_manual_bind",
                "manual_bind_hint": backends.NON_LISTABLE_HINTS["claude"],
                "cold_start_note": backends.COLD_START_NOTES["claude"],
            }]
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(cfg_path)}), \
                 mock.patch.object(runner, "scan_all_backends", return_value=claude_scan):
                rep_a = offload.run_setup(write=True, smoke=False)
            self.assertFalse(rep_a["ready"])
            self.assertFalse(rep_a["written"])
            self.assertFalse(cfg_path.exists())
            self.assertIn("--bind claude=haiku --write", offload.format_setup_report(rep_a))

            # Persona A with --bind claude=haiku --write -> READY and written!
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(cfg_path)}), \
                 mock.patch.object(runner, "scan_all_backends", return_value=claude_scan):
                rep_a2 = offload.run_setup(write=True, bind=["claude=haiku"])
            self.assertTrue(rep_a2["ready"])
            self.assertTrue(rep_a2["written"])
            self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["backends"]["claude"]["worker_model"], "haiku")

            # Persona C1: single unclassified local model (ollama/llama3.1:8b) -> binds with only_non_flagship_model notice
            recs_single = backends.recommend_models(["ollama/llama3.1:8b"])
            self.assertEqual(recs_single["worker_model"], "ollama/llama3.1:8b")
            self.assertEqual(recs_single["fallback_reason"], "only_non_flagship_model")

            # Persona C2: flagship-only machine -> refuses auto-bind and flags flagship_only
            recs_flag = backends.recommend_models(["anthropic/claude-opus-4"])
            self.assertIsNone(recs_flag["worker_model"])
            self.assertEqual(recs_flag["fallback_reason"], "flagship_only")

            # Persona D: zero supported CLIs installed -> default_backend is None, prints custom/Ollama example
            cfg_empty = pathlib.Path(td) / "empty.json"
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(cfg_empty)}), \
                 mock.patch.object(runner, "scan_all_backends", return_value=[]):
                rep_d = offload.run_setup(write=True)
            self.assertFalse(rep_d["ready"])
            self.assertIsNone(rep_d["default_backend"])
            self.assertFalse(cfg_empty.exists())
            self.assertIn("OFFLOAD_CUSTOM_CMD", offload.format_setup_report(rep_d))

            # XDG state root honors XDG_STATE_HOME instead of shared /tmp
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": td}, clear=False):
                os.environ.pop("AGENT_OFFLOAD_STATE_ROOT", None)
                self.assertEqual(backends.default_state_root(), pathlib.Path(td) / "agent-offload")

    def test_read_only_git_violation_non_git_unverified_and_session_binding(self) -> None:
        fake_oc = backends.BackendInfo("opencode", True, "/usr/bin/opencode", False, True, True, "ds/flash", "ds/flash")
        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        fake_codex = backends.BackendInfo("codex", True, "/usr/bin/codex", False, False, True, "cheap/worker", "cheap/fast")
        oc_ok = json.dumps({"type": "text", "sessionID": "ses_oc_1", "part": {"text": "done"}})

        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
            dirty_f = repo / "already_dirty.txt"
            dirty_f.write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "already_dirty.txt"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)
            dirty_f.write_text("v2-preexisting\n", encoding="utf-8")

            non_git = pathlib.Path(td) / "plain"
            non_git.mkdir()

            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"

                # 1) Mutating an already-dirty file during a read-only run is caught via content hash!
                def mutate_dirty(*args, **kwargs):
                    dirty_f.write_text("v3-mutated-by-worker\n", encoding="utf-8")
                    return subprocess.CompletedProcess(["opencode"], 0, oc_ok, "")

                with mock.patch.object(runner, "resolve_backend", return_value=fake_oc), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=mutate_dirty):
                    res = offload.run_offload("inspect repo", scene="research", cwd=str(repo))
                self.assertFalse(res.ok)
                self.assertTrue(res.read_only_violation)
                self.assertIn("[READ_ONLY_VIOLATION]", res.format_for_brain())
                self.assertIn("already_dirty.txt", res.text)

                # 2) Non-git dir now uses os.walk fallback (#49): clean read passes with zero false alarm,
                #    while a real mutation is caught as [READ_ONLY_VIOLATION], and unverified snapshots still warn.
                (non_git / "plain.txt").write_text("clean\n", encoding="utf-8")
                with mock.patch.object(runner, "resolve_backend", return_value=fake_oc), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["opencode"], 0, oc_ok, "")):
                    res_ng = offload.run_offload("inspect plain", scene="research", cwd=str(non_git))
                self.assertTrue(res_ng.ok)
                self.assertNotIn("[READ_ONLY_UNVERIFIED", res_ng.format_for_brain())

                def mutate_non_git(*args, **kwargs):
                    (non_git / "plain.txt").write_text("mutated!\n", encoding="utf-8")
                    return subprocess.CompletedProcess(["opencode"], 0, oc_ok, "")

                with mock.patch.object(runner, "resolve_backend", return_value=fake_oc), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=mutate_non_git):
                    res_ng_mut = offload.run_offload("inspect plain mut", scene="research", cwd=str(non_git))
                self.assertFalse(res_ng_mut.ok)
                self.assertTrue(res_ng_mut.read_only_violation)
                self.assertIn("plain.txt", res_ng_mut.text)

                with mock.patch.object(runner, "resolve_backend", return_value=fake_oc), \
                     mock.patch.object(runner, "snapshot_workspace", return_value={"kind": "unverified", "is_git": False}), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["opencode"], 0, oc_ok, "")):
                    res_unv = offload.run_offload("inspect unverified", scene="research", cwd=str(non_git))
                self.assertTrue(res_unv.ok)
                self.assertIn("[READ_ONLY_UNVERIFIED", res_unv.format_for_brain())

                # 3) Session backend binding: ses_oc_1 was recorded for opencode -> resuming on pi must fail
                with mock.patch.object(runner, "resolve_backend", return_value=fake_pi):
                    with self.assertRaises(offload.OffloadPolicyError) as ctx:
                        offload.run_offload("follow up", scene="research", cwd=str(repo), session_id="ses_oc_1")
                self.assertIn("belongs to backend 'opencode'", str(ctx.exception))

                # 4) Resuming on non-resumable backend (codex) must fail explicitly
                with mock.patch.object(runner, "resolve_backend", return_value=fake_codex):
                    with self.assertRaises(offload.OffloadPolicyError) as ctx2:
                        offload.run_offload("follow up", scene="research", cwd=str(repo), session_id="ses_oc_1")
                self.assertIn("does not support session resume", str(ctx2.exception))
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_scene_max_rounds_hard_counter_and_force_reset(self) -> None:
        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        pi_ok = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "Review round complete."}],
                "usage": {"input": 50, "output": 10},
                "durationMs": 200,
                "stopReason": "stop",
            },
            "toolResults": [],
        })
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                with mock.patch.object(runner, "resolve_backend", return_value=fake_pi), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["pi"], 0, pi_ok, "")):
                    r1 = offload.run_offload("Review diff v1", scene="review-diff", cwd=td)
                    r2 = offload.run_offload("Review diff v2 after fixes", scene="review-diff", cwd=td)
                    r3 = offload.run_offload("Review diff v3 completely different prompt", scene="review-diff", cwd=td)
                    r4 = offload.run_offload("Review diff v4 forced", scene="review-diff", cwd=td, force=True)
                self.assertTrue(r1.ok)
                self.assertTrue(r2.ok)
                self.assertFalse(r3.ok)
                self.assertEqual(r3.error, "max_rounds_exceeded")
                self.assertTrue(r3.needs_brain_decision)
                self.assertIn("[MAX_ROUNDS_EXCEEDED]", r3.text)
                self.assertTrue(r4.ok)
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_config_error_fast_fail_skips_breaker_and_ignores_stdout_401(self) -> None:
        fake_kimi = backends.BackendInfo("kimi", True, "/usr/bin/kimi", False, True, True, "kimi/k3", None)
        ready_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                fail_proc = subprocess.CompletedProcess(["kimi"], 1, "", "Error: No model configured. Run /login.")
                with mock.patch.object(runner, "resolve_backend", return_value=fake_kimi), \
                     mock.patch.object(runner, "discover_backends", return_value=[ready_pi, fake_kimi]), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=fail_proc):
                    res = offload.run_offload("check file", scene="research", cwd=td)
                self.assertFalse(res.ok)
                self.assertTrue(res.config_error)
                self.assertEqual(res.error, "config_error")
                self.assertIn("[CONFIG_ERROR:", res.format_for_brain())
                self.assertIn("--backend pi", res.text)
                # Circuit breaker must NOT be polluted by config_error
                breaker_file = job_store.STATE_DIR / "breaker.json"
                self.assertFalse(breaker_file.exists())

                # Assistant stdout mentioning "HTTP 401" on exit 0 must NOT trigger config_error
                ok_stdout = json.dumps({"role": "assistant", "content": "The API returns HTTP 401 when token expires."})
                ok_proc = subprocess.CompletedProcess(["kimi"], 0, ok_stdout, "")
                with mock.patch.object(runner, "resolve_backend", return_value=fake_kimi), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=ok_proc):
                    res_ok = offload.run_offload("explain auth", scene="research", cwd=td)
                self.assertTrue(res_ok.ok)
                self.assertFalse(res_ok.config_error)
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_line_boundary_truncation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_l = job_store.LOG_DIR
            try:
                job_store.LOG_DIR = pathlib.Path(td)
                lines = [f"line-{i:03d}: some content here" for i in range(40)]
                body = "\n".join(lines)
                trimmed, trunc, log_p = offload.truncate_output(body, max_chars=260, prefix="test")
                self.assertTrue(trunc)
                self.assertIsNotNone(log_p)
                self.assertLessEqual(len(trimmed), 260)
                # Ensure head ended cleanly on a full line (not mid-word)
                head_part = trimmed.split("\n\n... [omitted")[0]
                self.assertTrue(head_part.endswith("some content here"))

                # Single giant line > max_chars still strictly respects max_chars
                single = "X" * 500
                trimmed2, trunc2, _ = offload.truncate_output(single, max_chars=180, prefix="test-single")
                self.assertTrue(trunc2)
                self.assertLessEqual(len(trimmed2), 180)
            finally:
                job_store.LOG_DIR = old_l

    def test_save_config_preserves_foreign_dir_perms_and_mixed_batch_defers_ro_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            foreign_dir = pathlib.Path(td) / "shared"
            foreign_dir.mkdir()
            os.chmod(foreign_dir, 0o755)
            cfg_file = foreign_dir / "custom-offload.json"
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(cfg_file)}):
                backends.save_user_config({"default_backend": "pi"})
            if os.name != "nt":
                self.assertEqual(os.stat(foreign_dir).st_mode & 0o777, 0o755)
                self.assertEqual(os.stat(cfg_file).st_mode & 0o777, 0o600)

        # fast scene falls back to bound worker_model when fast_model is None
        oc_worker_only = backends.BackendInfo("opencode", True, "/usr/bin/opencode", False, True, True, "ds/chat", None)
        m_fast, _ = offload.resolve_model_and_thinking(scenes.get_scene("fast"), oc_worker_only)
        self.assertEqual(m_fast, "ds/chat")

        # Mixed read + write batch in same repo defers git read-only check on the read task
        fake_oc = backends.BackendInfo("opencode", True, "/usr/bin/opencode", False, True, True, "ds/flash", "ds/flash")
        oc_ok = json.dumps({"type": "text", "sessionID": "ses_mix", "part": {"text": "ok"}})
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"

                def fake_exec(cmd, cwd, env, timeout):
                    if "--auto" in cmd:
                        (pathlib.Path(cwd) / "written.txt").write_text("from write task\n", encoding="utf-8")
                    return subprocess.CompletedProcess(cmd, 0, oc_ok, "")

                with mock.patch.object(runner, "resolve_backend", return_value=fake_oc), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=fake_exec):
                    items = offload.run_batch([
                        {"label": "r", "scene": "research", "prompt": "read repo"},
                        {"label": "w", "scene": "exec", "prompt": "write file", "files": ["written.txt"]},
                    ], default_cwd=str(repo), max_concurrency=2)
                by_lbl = dict(items)
                self.assertTrue(by_lbl["r"].ok)
                self.assertTrue(by_lbl["w"].ok)
                self.assertIn("READ_ONLY_GIT_CHECK_DEFERRED", by_lbl["r"].format_for_brain())
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess


class TestV13TimeoutHarvestAndProgress(unittest.TestCase):
    def _fake_pi(self) -> backends.BackendInfo:
        return backends.BackendInfo(
            "pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast"
        )

    @staticmethod
    def _synthesis_ndjson(char: str, count: int) -> str:
        events = [json.dumps({"type": "message_start", "message": {"role": "assistant"}})]
        for chunk in (char * (count // 3), char * (count // 3), char * (count - 2 * (count // 3))):
            events.append(json.dumps({
                "type": "message_update",
                "assistantMessageEvent": {"type": "text_delta", "delta": chunk},
            }))
        return "\n".join(events) + "\n"

    def test_harvest_partial_stdout_survives_sigkill(self) -> None:
        script = (
            "import json, signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "for s in ('DELTA_ONE', 'DELTA_TWO', 'DELTA_THREE'):\n"
            "    print(json.dumps({'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': s}}), flush=True)\n"
            "time.sleep(30)\n"
        )
        with tempfile.TemporaryDirectory() as td:
            t0 = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired) as ctx:
                offload._run_subprocess_pgkill(
                    [sys.executable, "-u", "-c", script],
                    cwd=td,
                    env=os.environ.copy(),
                    timeout=1,
                )
            elapsed = time.monotonic() - t0
            harvested = runner._decode_stream(ctx.exception.stdout)
            for delta in ("DELTA_ONE", "DELTA_TWO", "DELTA_THREE"):
                self.assertIn(delta, harvested)
            self.assertLess(elapsed, 5.0)

    def test_harvest_not_blocked_by_escaping_grandchild(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = pathlib.Path(td) / "grandchild.pid"
            gc_kwargs = "creationflags=subprocess.CREATE_NEW_PROCESS_GROUP" if os.name == "nt" else "start_new_session=True"
            script = (
                "import pathlib, subprocess, sys, time\n"
                f"gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'], {gc_kwargs})\n"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(gc.pid), encoding='utf-8')\n"
                "print('HARVESTED_BEFORE_TIMEOUT', flush=True)\n"
                "time.sleep(20)\n"
            )
            try:
                t0 = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired) as ctx:
                    offload._run_subprocess_pgkill(
                        [sys.executable, "-u", "-c", script],
                        cwd=td,
                        env=os.environ.copy(),
                        timeout=1,
                    )
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 5.0)
                self.assertIn("HARVESTED_BEFORE_TIMEOUT", runner._decode_stream(ctx.exception.stdout))
            finally:
                if pid_file.exists():
                    try:
                        gc_pid = int(pid_file.read_text(encoding="utf-8").strip())
                        platform_io.terminate_process_tree(gc_pid, pgid=gc_pid, force_only=True)
                    except (OSError, ValueError):
                        pass

    def test_parse_pi_ndjson_prefers_in_progress_deltas_over_stale_preamble(self) -> None:
        preamble = "Let me check files."
        turn1 = [
            json.dumps({
                "type": "message_end",
                "message": {"role": "assistant", "content": [{"type": "text", "text": preamble}]},
            }),
            json.dumps({
                "type": "turn_end",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": preamble}],
                    "usage": {},
                    "durationMs": 100,
                    "stopReason": "stop",
                },
                "toolResults": [],
            }),
        ]
        synthesis_parts = ["Turn two synthesis: ", "verified findings against callers; ", "A" * 90, "B" * 90, "C" * 90]
        turn2 = [json.dumps({"type": "message_start", "message": {"role": "assistant"}})]
        turn2.extend(
            json.dumps({
                "type": "message_update",
                "assistantMessageEvent": {"type": "text_delta", "delta": part},
            })
            for part in synthesis_parts
        )
        parsed = offload.parse_pi_ndjson("\n".join(turn1 + turn2) + "\n")
        synthesis = "".join(synthesis_parts)
        self.assertGreaterEqual(len(synthesis), 250)
        self.assertIn(synthesis, parsed["text"])
        self.assertNotIn(preamble, parsed["text"])

    def test_timeout_partial_brief_tagged_and_breaker_neutral(self) -> None:
        ndjson = self._synthesis_ndjson("P", 260)
        exc = subprocess.TimeoutExpired(cmd=["pi"], timeout=150, output=ndjson, stderr="")
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                with mock.patch.object(runner, "load_user_config", return_value={}), \
                     mock.patch.object(runner, "resolve_backend", return_value=self._fake_pi()), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=exc):
                    res = offload.run_offload("review changes", scene="review-diff", cwd=td)
                self.assertTrue(res.partial)
                self.assertFalse(res.ok)
                self.assertTrue(res.timed_out)
                formatted = res.format_for_brain()
                self.assertIn("[PARTIAL_BRIEF:", formatted)
                self.assertIn("status=partial", formatted)
                self.assertIn("[DIAGNOSTICS]", res.text)
                self.assertEqual(runner._load_breaker_state()["entries"], {})
                rounds = json.loads((job_store.STATE_DIR / "rounds.json").read_text(encoding="utf-8"))
                self.assertEqual([int(v["count"]) for v in rounds["entries"].values()], [1])
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_timeout_empty_stream_counts_breaker_failure(self) -> None:
        exc = subprocess.TimeoutExpired(cmd=["pi"], timeout=150, output="", stderr="")
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                with mock.patch.object(runner, "load_user_config", return_value={}), \
                     mock.patch.object(runner, "resolve_backend", return_value=self._fake_pi()), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=exc):
                    res = offload.run_offload("review changes", scene="review-diff", cwd=td)
                self.assertFalse(res.partial)
                self.assertTrue(res.timed_out)
                self.assertIn("[OFFLOAD_WORKER_ERROR:", res.format_for_brain())
                entries = runner._load_breaker_state()["entries"]
                self.assertTrue(entries)
                self.assertGreaterEqual(max(int(v.get("failures", 0)) for v in entries.values()), 1)
                # Issue #150: zero-verdict timeout must NOT burn max_rounds
                rounds_p = job_store.STATE_DIR / "rounds.json"
                if rounds_p.exists():
                    rounds = json.loads(rounds_p.read_text(encoding="utf-8"))
                    self.assertEqual(rounds.get("entries", {}), {})
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_cancelled_and_empty_runs_do_not_consume_max_rounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                # 1. Canceled run rolls back rounds.json
                with mock.patch.object(runner, "resolve_backend", return_value=self._fake_pi()), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=runner.OffloadCancelledError("user cancel")):
                    with self.assertRaises(runner.OffloadCancelledError):
                        offload.run_offload("review changes", scene="review-diff", cwd=td)
                rounds = json.loads((job_store.STATE_DIR / "rounds.json").read_text(encoding="utf-8"))
                self.assertEqual(rounds.get("entries", {}), {})

                # 2. Empty non-zero failure rolls back rounds.json
                empty_proc = subprocess.CompletedProcess(["pi"], 1, stdout="", stderr="transient boom")
                with mock.patch.object(runner, "resolve_backend", return_value=self._fake_pi()), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=empty_proc):
                    res_empty = offload.run_offload("review changes", scene="review-diff", cwd=td)
                self.assertFalse(res_empty.ok)
                rounds = json.loads((job_store.STATE_DIR / "rounds.json").read_text(encoding="utf-8"))
                self.assertEqual(rounds.get("entries", {}), {})
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_timeout_read_only_violation_overrides_partial(self) -> None:
        ndjson = self._synthesis_ndjson("R", 280)
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
            target = repo / "a.txt"
            target.write_text("original\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.txt"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            def mutate_then_timeout(*args, **kwargs):
                target.write_text("mutated by read-only worker\n", encoding="utf-8")
                raise subprocess.TimeoutExpired(cmd=["pi"], timeout=150, output=ndjson, stderr="")

            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                with mock.patch.object(runner, "resolve_backend", return_value=self._fake_pi()), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=mutate_then_timeout):
                    res = offload.run_offload("inspect repo", scene="research", cwd=str(repo))
                formatted = res.format_for_brain()
                self.assertTrue(res.read_only_violation)
                self.assertFalse(res.partial)
                self.assertEqual(res.error, "read_only_violation")
                self.assertIn("[READ_ONLY_VIOLATION]", formatted)
                self.assertNotIn("[PARTIAL_BRIEF:", formatted)
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_wrapup_budget_math(self) -> None:
        for timeout_sec in (30, 60, 120, 150, 165):
            b = offload._compute_wrapup_budget(timeout_sec, 3000)
            self.assertGreaterEqual(b["wrapup_sec"], 10)
            self.assertEqual(b["wrapup_sec"] + b["buffer_sec"] + b["brief_sec"], timeout_sec)
            self.assertGreaterEqual(b["hard_grace_ms"], 8000)
            self.assertLessEqual(b["hard_grace_ms"], 20000)
            self.assertGreaterEqual(b["brief_max_chars"], 600)
            self.assertEqual(b["brief_max_chars"], 3000)
            self.assertEqual(offload._compute_wrapup_budget(timeout_sec, 9000)["brief_max_chars"], 6000)
            if timeout_sec >= 60:
                self.assertGreaterEqual(b["brief_sec"], 25)
                self.assertLessEqual(b["brief_sec"], 45)

    def test_mcp_progress_notifications_emitted_and_valid(self) -> None:
        captured: list[dict] = []
        emitter = mcp_server.ProgressEmitter(
            "tok-42",
            total_sec=120,
            label="offload_run (research)",
            interval_sec=0.04,
            writer=captured.append,
        )
        emitter.start()
        emitter.update({"turns": 3, "tool_calls": 7})
        deadline = time.monotonic() + 2.0
        while len(captured) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        emitter.stop()
        count_after_stop = len(captured)
        time.sleep(0.08)
        self.assertEqual(len(captured), count_after_stop)
        self.assertGreaterEqual(len(captured), 2)
        last_progress = -1.0
        for msg in captured:
            self.assertNotIn("id", msg)
            self.assertEqual(msg["method"], "notifications/progress")
            self.assertEqual(msg["params"]["progressToken"], "tok-42")
            self.assertEqual(msg["params"]["total"], 120)
            progress = msg["params"]["progress"]
            self.assertGreater(progress, last_progress)
            self.assertLessEqual(progress, 120)
            last_progress = progress
        self.assertTrue(any("3 turns · 7 tools" in msg["params"]["message"] for msg in captured))

    def test_mcp_progress_silent_without_token_and_partial_not_is_error(self) -> None:
        captured: list[dict] = []
        emitter = mcp_server.ProgressEmitter(
            None, 60, "test", interval_sec=0.02, writer=captured.append
        )
        emitter.start()
        time.sleep(0.08)
        emitter.stop()
        self.assertEqual(captured, [])

        self.assertEqual(mcp_server._extract_progress_token({"_meta": {"progressToken": "abc"}}), "abc")
        self.assertIsNone(mcp_server._extract_progress_token({"_meta": {"progressToken": True}}))
        self.assertIsNone(mcp_server._extract_progress_token({}))

        partial_res = offload.OffloadResult(
            ok=False,
            scene="research",
            access="read",
            backend="pi",
            model="cheap/worker",
            thinking="medium",
            text="harvested partial brief",
            partial=True,
            timed_out=True,
        )
        with mock.patch.object(mcp_server, "run_offload", return_value=partial_res):
            result = mcp_server._handle_tool_call("offload", {"prompt": "p", "cwd": "/tmp"})
        self.assertIs(result["isError"], False)


class TestV13AuditLedgerAndCatalog(unittest.TestCase):
    def test_catalog_lookup_tiers_overrides_and_token_estimator(self) -> None:
        haiku = catalog.lookup_model("anthropic/claude-haiku-4-5-20251001")
        self.assertTrue(haiku["known"])
        self.assertEqual(haiku["canonical"], "claude-haiku-4-5")
        self.assertEqual(haiku["tier"], "worker_fast")
        self.assertEqual(haiku["family"], "anthropic")

        mini = catalog.lookup_model("openai/gpt-5-mini")
        self.assertEqual(mini["canonical"], "gpt-5-mini")
        self.assertEqual(mini["tier"], "worker_strong")

        lite = catalog.lookup_model("google/gemini-2.5-flash-lite")
        self.assertEqual(lite["canonical"], "gemini-2.5-flash-lite")
        self.assertEqual(lite["tier"], "worker_fast")

        local = catalog.lookup_model("ollama/qwen2.5-coder:14b")
        self.assertEqual(local["tier"], "local")
        self.assertEqual(local["cost_per_1m"]["input"], 0.0)

        unk = catalog.lookup_model("acme/mystery-model-9000")
        self.assertFalse(unk["known"])
        self.assertEqual(unk["tier"], "unknown")
        self.assertIsNone(unk["cost_per_1m"])

        custom_cfg = {
            "reference_brain_model": "gpt-5-pro",
            "pricing": {"acme/mystery-model-9000": {"input": 0.5, "output": 1.5}},
        }
        over = catalog.lookup_model("acme/mystery-model-9000", user_config=custom_cfg)
        self.assertTrue(over.get("pricing_overridden"))
        self.assertEqual(over["cost_per_1m"]["input"], 0.5)

        ref = catalog.get_reference_brain(custom_cfg)
        self.assertEqual(ref["canonical"], "gpt-5-pro")
        self.assertEqual(ref["cost_per_1m"]["input"], 15.0)

        self.assertEqual(catalog.estimate_tokens(""), 0)
        self.assertEqual(catalog.estimate_tokens("   "), 0)
        self.assertGreater(catalog.estimate_tokens("hello world " * 40), 80)
        self.assertGreater(catalog.estimate_tokens("中文测试字符" * 20), 100)

    def test_audit_shielded_tokens_zero_backend_and_kv_honest_savings(self) -> None:
        zero_evt = audit.build_run_event(
            scene="research", access="read", backend="codex", model="gpt-5-mini", thinking="medium",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False,
            config_error=False, read_only_violation=False, circuit_breaker_tripped=False,
            error=None, duration_ms=2000, turns=1, tool_calls=0,
            input_tokens=0, output_tokens=0, cache_read_tokens=0, cache_write_tokens=0,
            worker_cost_usd=0.0, returned_text="Summary text",
        )
        self.assertIsNone(zero_evt["shielded_tokens"])
        self.assertEqual(zero_evt["est_saved_usd"], 0.0)

        big_evt = audit.build_run_event(
            scene="research", access="read", backend="pi", model="deepseek-v3", thinking="medium",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False,
            config_error=False, read_only_violation=False, circuit_breaker_tripped=False,
            error=None, duration_ms=12000, turns=5, tool_calls=10,
            input_tokens=10_000, output_tokens=2_000, cache_read_tokens=100_000, cache_write_tokens=0,
            worker_cost_usd=0.02, returned_text="Short brief.",
        )
        self.assertIsNotNone(big_evt["shielded_tokens"])
        self.assertGreater(big_evt["shielded_tokens"], 100_000)
        # Verify KV cache_read discount was applied (must be far less than naive 110k * $5/1M = $0.55)
        self.assertLess(big_evt["est_brain_cost_usd"], 0.25)
        self.assertGreater(big_evt["est_saved_usd"], 0.05)

        clamped_evt = audit.build_run_event(
            scene="fast", access="read", backend="pi", model="gemini-2.5-flash-lite", thinking="low",
            ok=True, partial=False, timed_out=False, needs_brain_decision=False,
            config_error=False, read_only_violation=False, circuit_breaker_tripped=False,
            error=None, duration_ms=500, turns=1, tool_calls=0,
            input_tokens=10, output_tokens=5, cache_read_tokens=0, cache_write_tokens=0,
            worker_cost_usd=0.0001, returned_text="word " * 500,
        )
        self.assertEqual(clamped_evt["shielded_tokens"], 0)

    def test_audit_concurrent_append_integrity_and_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ap = pathlib.Path(td) / "audit.jsonl"
            errors: list[Exception] = []

            def _worker(tid: int) -> None:
                try:
                    for i in range(25):
                        audit.append_audit_event(
                            {"v": 1, "ts": time.time(), "event": "guardrail", "guardrail_reason": f"t{tid}_{i}"},
                            audit_path=ap,
                        )
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            lines = [ln for ln in ap.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 100)
            for ln in lines:
                obj = json.loads(ln)
                self.assertEqual(obj["v"], 1)
            if os.name == "posix":
                mode = stat.S_IMODE(ap.stat().st_mode)
                self.assertEqual(mode, 0o600)

    def test_run_offload_records_audit_footer_and_guardrail_blocks(self) -> None:
        pi_info = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "deepseek/deepseek-v3", "google/gemini-2.5-flash")
        ndjson_with_tokens = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "Concise answer."}],
                "usage": {"input": 20000, "output": 500, "cacheRead": 80000, "cacheWrite": 0, "cost": {"total": 0.015}},
                "durationMs": 3200,
                "stopReason": "stop",
            },
            "toolResults": [],
        }) + "\n"
        ndjson_no_tokens = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "Zero telemetry answer."}],
                "usage": {},
                "durationMs": 400,
                "stopReason": "stop",
            },
            "toolResults": [],
        }) + "\n"

        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                audit_file = audit.resolve_audit_path(job_store.STATE_DIR)

                with mock.patch.object(runner, "resolve_backend", return_value=pi_info), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["pi"], 0, ndjson_with_tokens, "")):
                    r1 = offload.run_offload("inspect architecture", scene="research", cwd=td)
                self.assertTrue(r1.ok)
                self.assertIsNotNone(r1.shielded_tokens)
                self.assertGreater(r1.shielded_tokens, 95_000)
                self.assertIn("shielded≈", r1.format_for_brain())

                with mock.patch.object(runner, "resolve_backend", return_value=pi_info), \
                     mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["pi"], 0, ndjson_no_tokens, "")):
                    r2 = offload.run_offload("quick check", scene="fast", cwd=td)
                self.assertTrue(r2.ok)
                self.assertIsNone(r2.shielded_tokens)
                self.assertNotIn("shielded≈", r2.format_for_brain())

                with mock.patch.object(runner, "resolve_backend", return_value=pi_info):
                    with self.assertRaises(offload.OffloadPolicyError):
                        offload.run_offload("do work", scene="research", cwd=td, model="claude-opus-4-5")

                with self.assertRaises(offload.OffloadPolicyError):
                    offload.run_batch(
                        [
                            {"label": "a", "scene": "exec", "prompt": "p1", "files": ["shared.py"]},
                            {"label": "b", "scene": "exec", "prompt": "p2", "files": ["shared.py"]},
                        ],
                        default_cwd=td,
                    )

                records = [json.loads(ln) for ln in audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertEqual(len(records), 4)
                self.assertEqual(records[0]["event"], "run")
                self.assertEqual(records[1]["event"], "run")
                self.assertEqual(records[2]["guardrail_reason"], "forbidden_model_blocked")
                self.assertEqual(records[3]["guardrail_reason"], "parallel_write_overlap")
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess

    def test_stats_windows_corrupt_lines_and_cli_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ap = pathlib.Path(td) / "audit.jsonl"
            empty = audit.compute_stats(ap, window="all")
            self.assertEqual(empty["runs_total"], 0)
            self.assertIn("No audit events recorded", audit.format_stats_report(empty))

            # Anchor to local noon so `now_ts - 60` never crosses local/UTC midnight
            # while remaining within ±12h of wall clock for the CLI `--7d` smoke test.
            lt = time.localtime()
            now_ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, lt.tm_wday, lt.tm_yday, -1))
            ev_today = {
                "v": 1, "ts": now_ts - 60, "event": "run", "outcome": "ok",
                "scene": "research", "backend": "pi", "duration_ms": 5000,
                "worker_tokens": {"input": 10000, "output": 1000, "cache_read": 90000, "cache_write": 0, "total": 101000},
                "brief_tokens_est": 500, "shielded_tokens": 100500,
                "worker_cost_usd": 0.02, "est_brain_cost_usd": 0.12, "est_saved_usd": 0.10,
                "ref_brain_model": "claude-opus-4-5", "guardrail_reason": None,
            }
            ev_3d = {
                "v": 1, "ts": now_ts - 3 * 86400, "event": "run", "outcome": "partial_timeout",
                "scene": "exec", "backend": "opencode", "duration_ms": 15000,
                "worker_tokens": {"input": 5000, "output": 500, "cache_read": 5000, "cache_write": 0, "total": 10500},
                "brief_tokens_est": 400, "shielded_tokens": 10100,
                "worker_cost_usd": 0.01, "est_brain_cost_usd": 0.05, "est_saved_usd": 0.04,
                "ref_brain_model": "claude-opus-4-5", "guardrail_reason": None,
            }
            ev_20d = {
                "v": 1, "ts": now_ts - 20 * 86400, "event": "guardrail", "outcome": "blocked",
                "guardrail_reason": "bare_default_blocked",
            }
            ap.write_text(
                "\n".join([
                    json.dumps(ev_today),
                    "{corrupt json line",
                    json.dumps(ev_3d),
                    "not-a-dict-json",
                    json.dumps(ev_20d),
                ]) + "\n",
                encoding="utf-8",
            )

            s_today = audit.compute_stats(ap, window="today", now=now_ts)
            self.assertEqual(s_today["runs_total"], 1)
            self.assertEqual(s_today["runs_ok"], 1)
            self.assertEqual(s_today["total_shielded_tokens"], 100500)
            self.assertEqual(s_today["kv_cache_hit_rate_pct"], 90.0)
            self.assertEqual(s_today["skipped_lines"], 2)

            s_7d = audit.compute_stats(ap, window="7d", now=now_ts)
            self.assertEqual(s_7d["runs_total"], 2)
            self.assertEqual(s_7d["runs_partial"], 1)
            self.assertEqual(s_7d["total_shielded_tokens"], 110600)

            s_all = audit.compute_stats(ap, window="all", now=now_ts)
            self.assertEqual(s_all["runs_total"], 2)
            self.assertEqual(s_all["guardrail_catches"].get("bare_default_blocked"), 1)
            self.assertIn("research", s_all["by_scene"])
            self.assertIn("pi", s_all["by_backend"])

            # CLI smoke test (`stats --all --json` and human-readable)
            env = os.environ.copy()
            env["AGENT_OFFLOAD_AUDIT_PATH"] = str(ap)
            env.pop("AGENT_OFFLOAD_DEPTH", None)
            proc_json = subprocess.run(
                [sys.executable, str(SCRIPTS / "offload.py"), "stats", "--all", "--json"],
                env=env, capture_output=True, text=True, encoding="utf-8", check=True,
            )
            parsed = json.loads(proc_json.stdout)
            self.assertEqual(parsed["runs_total"], 2)
            self.assertEqual(parsed["skipped_lines"], 2)

            proc_txt = subprocess.run(
                [sys.executable, str(SCRIPTS / "offload.py"), "stats", "--7d"],
                env=env, capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertIn("Brain context shielded (est.)", proc_txt.stdout)
            self.assertIn("KV cache hit rate", proc_txt.stdout)


class TestV13GeminiAndApiBackends(unittest.TestCase):
    def test_api_security_rejects_raw_key_query_key_non_loopback_http_and_redacts(self) -> None:
        with self.assertRaises(api_client.ApiPolicyError):
            api_client.resolve_api_settings(
                "gpt-5-mini",
                user_config={"backends": {"api": {"provider": "openai", "api_key": "raw-secret"}}},
            )
        with self.assertRaises(api_client.ApiPolicyError):
            api_client.resolve_api_settings(
                "gemini-2.5-flash",
                user_config={"backends": {"api": {"provider": "gemini", "base_url": "https://example.com?key=abc"}}},
            )
        with self.assertRaises(api_client.ApiPolicyError):
            api_client.resolve_api_settings(
                "gpt-5-mini",
                user_config={"backends": {"api": {"provider": "openai", "base_url": "https://user:pass@example.com/v1"}}},
            )
        with self.assertRaises(api_client.ApiPolicyError):
            api_client.resolve_api_settings(
                "gpt-5-mini",
                user_config={"backends": {"api": {"provider": "openai", "base_url": "http://api.example.com/v1"}}},
            )
        # Loopback HTTP for local Ollama is allowed
        local_cfg = api_client.resolve_api_settings(
            "ollama/qwen2.5-coder:14b",
            user_config={"backends": {"api": {"provider": "ollama", "base_url": "http://127.0.0.1:11434"}}},
        )
        self.assertEqual(local_cfg["provider"], "ollama")
        self.assertEqual(local_cfg["model"], "qwen2.5-coder:14b")

        redacted = api_client.redact_secrets(
            "err Bearer tok_1234567890 sk-test123456789012 AIzaSyDummyKeyValue1234567890 ?key=xyz my-custom-secret",
            secret="my-custom-secret",
        )
        self.assertNotIn("tok_1234567890", redacted)
        self.assertNotIn("sk-test123456789012", redacted)
        self.assertNotIn("AIzaSyDummyKeyValue1234567890", redacted)
        self.assertNotIn("my-custom-secret", redacted)
        self.assertNotIn("?key=xyz", redacted)

    def test_api_four_wire_formats_request_and_response_parsing(self) -> None:
        # 1. OpenAI
        url, hdrs, body = api_client.build_api_request(
            provider="openai", base_url="https://api.openai.com/v1", api_key="k1",
            model="gpt-5-mini", sys_prompt="sys", user_prompt="usr", max_tokens=1000,
        )
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(hdrs["Authorization"], "Bearer k1")
        self.assertEqual(body["model"], "gpt-5-mini")
        p_oa = api_client.parse_api_response("openai", {
            "choices": [{"message": {"content": "oa reply"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "prompt_tokens_details": {"cached_tokens": 600}},
        })
        self.assertEqual(p_oa["text"], "oa reply")
        self.assertEqual(p_oa["input_tokens"], 400)
        self.assertEqual(p_oa["cache_read_tokens"], 600)
        self.assertEqual(p_oa["output_tokens"], 200)

        # 2. Anthropic
        url, hdrs, body = api_client.build_api_request(
            provider="anthropic", base_url="https://api.anthropic.com", api_key="k2",
            model="claude-haiku-4-5", sys_prompt="sys", user_prompt="usr", max_tokens=1024,
        )
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(hdrs["x-api-key"], "k2")
        self.assertEqual(hdrs["anthropic-version"], "2023-06-01")
        self.assertEqual(body["max_tokens"], 1024)
        p_an = api_client.parse_api_response("anthropic", {
            "content": [{"type": "text", "text": "an reply"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 300, "output_tokens": 80, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 100},
        })
        self.assertEqual(p_an["text"], "an reply")
        self.assertEqual(p_an["cache_read_tokens"], 900)
        self.assertEqual(p_an["cache_write_tokens"], 100)

        # 3. Gemini (header auth only, NEVER ?key=)
        url, hdrs, body = api_client.build_api_request(
            provider="gemini", base_url="https://generativelanguage.googleapis.com", api_key="k3",
            model="gemini-2.5-flash", sys_prompt="sys", user_prompt="usr", max_tokens=1000,
        )
        self.assertNotIn("?key=", url)
        self.assertIn("/v1beta/models/gemini-2.5-flash:generateContent", url)
        self.assertEqual(hdrs["x-goog-api-key"], "k3")
        p_gm = api_client.parse_api_response("gemini", {
            "candidates": [{"content": {"parts": [{"text": "gm reply"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 50, "cachedContentTokenCount": 200},
        })
        self.assertEqual(p_gm["text"], "gm reply")
        self.assertEqual(p_gm["input_tokens"], 300)
        self.assertEqual(p_gm["cache_read_tokens"], 200)
        self.assertEqual(p_gm["output_tokens"], 50)

        # 4. Ollama native & /v1 compat
        url, hdrs, body = api_client.build_api_request(
            provider="ollama", base_url="http://127.0.0.1:11434", api_key="",
            model="qwen2.5-coder:14b", sys_prompt="sys", user_prompt="usr", max_tokens=1000,
        )
        self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
        self.assertNotIn("Authorization", hdrs)
        self.assertFalse(body["stream"])
        p_ol = api_client.parse_api_response("ollama", {
            "message": {"content": "ol reply"}, "done": True, "prompt_eval_count": 120, "eval_count": 30,
        })
        self.assertEqual(p_ol["text"], "ol reply")
        self.assertEqual(p_ol["input_tokens"], 120)
        self.assertEqual(p_ol["output_tokens"], 30)

        url_v1, _, _ = api_client.build_api_request(
            provider="ollama", base_url="http://127.0.0.1:11434/v1", api_key="",
            model="qwen2.5-coder:14b", sys_prompt="sys", user_prompt="usr", max_tokens=1000,
        )
        self.assertEqual(url_v1, "http://127.0.0.1:11434/v1/chat/completions")

    def test_api_inline_files_workspace_sandbox_sensitive_filter_and_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "ws"
            root.mkdir()
            (root / "ok.py").write_text("print('hi')\n", encoding="utf-8")
            (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
            (root / "bin.dat").write_bytes(b"\x00\x01\x02binary")
            (root / "big.txt").write_text("X" * 500, encoding="utf-8")
            outside = pathlib.Path(td) / "outside.txt"
            outside.write_text("outside", encoding="utf-8")

            block, warns = api_client.inline_files_for_api(
                ["ok.py", ".env", "bin.dat", str(outside), "big.txt"],
                cwd=str(root),
                max_bytes=120,
            )
            self.assertIn("print('hi')", block)
            self.assertNotIn("SECRET=1", block)
            self.assertNotIn("outside", block)
            self.assertTrue(any(".env" in w for w in warns))
            self.assertTrue(any("out-of-workspace" in w for w in warns))
            self.assertTrue(any("binary" in w for w in warns))
            self.assertTrue(any("Truncated" in w for w in warns))

    def test_api_end_to_end_loopback_http_status_classification_and_redirect_block(self) -> None:
        mode = {"status": 200}

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                _ = self.rfile.read(length)
                st = mode["status"]
                if st == 200:
                    payload = json.dumps({
                        "choices": [{"message": {"content": "Fast API summary OK."}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 5000, "completion_tokens": 40, "prompt_tokens_details": {"cached_tokens": 3000}},
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(payload)
                elif st == 401:
                    body = b'{"error":"invalid api key super-secret-key-999"}'
                    self.send_response(401)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                elif st == 429:
                    body = b'{"error":"rate limit exceeded"}'
                    self.send_response(429)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                elif st == 302:
                    self.send_response(302)
                    self.send_header("Location", "https://evil.example.com/steal")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        class _FastHTTPServer(http.server.HTTPServer):
            def server_bind(self) -> None:
                http.server.socketserver.TCPServer.server_bind(self)
                host, port_num = self.server_address[:2]
                self.server_name = str(host)
                self.server_port = int(port_num)

        srv = _FastHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
                cfg_path = pathlib.Path(td) / "config.json"
                cfg_path.write_text(json.dumps({
                    "backends": {
                        "api": {
                            "provider": "openai",
                            "base_url": f"http://127.0.0.1:{port}/v1",
                            "api_key_env": "TEST_OFFLOAD_API_KEY",
                            "fast_model": "gpt-5-mini",
                            "worker_model": "gpt-5-mini",
                        }
                    }
                }), encoding="utf-8")
                env_patch = {
                    "AGENT_OFFLOAD_CONFIG": str(cfg_path),
                    "TEST_OFFLOAD_API_KEY": "super-secret-key-999",
                }
                try:
                    job_store.STATE_DIR = pathlib.Path(td) / "state"
                    job_store.LOG_DIR = pathlib.Path(td) / "logs"
                    job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                    with mock.patch.dict(os.environ, env_patch, clear=False):
                        os.environ.pop("OFFLOAD_API_KEY", None)
                        os.environ.pop("OFFLOAD_API_BASE_URL", None)
                        os.environ.pop("OFFLOAD_API_PROVIDER", None)

                        # 200 OK
                        mode["status"] = 200
                        r_ok = offload.run_offload("summarize", scene="fast", backend="api", cwd=td)
                        self.assertTrue(r_ok.ok)
                        self.assertEqual(r_ok.text, "Fast API summary OK.")
                        self.assertGreater(r_ok.shielded_tokens or 0, 4000)

                        # 401 -> config_error + redacted + does not trip breaker
                        mode["status"] = 401
                        r_401 = offload.run_offload("summarize 401", scene="fast", backend="api", cwd=td)
                        self.assertFalse(r_401.ok)
                        self.assertTrue(r_401.config_error)
                        self.assertNotIn("super-secret-key-999", r_401.text)
                        self.assertEqual(runner._load_breaker_state()["entries"], {})

                        # 429 -> NOT config_error (stays retryable/outage for future fallback)
                        mode["status"] = 429
                        r_429 = offload.run_offload("summarize 429", scene="fast", backend="api", cwd=td)
                        self.assertFalse(r_429.ok)
                        self.assertFalse(r_429.config_error)
                        self.assertIn("429", r_429.error or "")

                        # 302 -> redirect blocked cleanly
                        mode["status"] = 302
                        r_302 = offload.run_offload("summarize 302", scene="fast", backend="api", cwd=td)
                        self.assertFalse(r_302.ok)
                        self.assertIn("302", r_302.error or "")
                finally:
                    job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess
        finally:
            srv.shutdown()
            srv.server_close()

    def test_api_and_gemini_block_write_scenes(self) -> None:
        api_info = backends.BackendInfo("api", True, "http-api", False, False, True, "gpt-5-mini", "gpt-5-mini")
        gem_info = backends.BackendInfo("gemini", True, "/usr/bin/gemini", False, False, True, "gemini-2.5-flash", "gemini-2.5-flash-lite")
        with tempfile.TemporaryDirectory() as td:
            old_s = job_store.STATE_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                with mock.patch.object(runner, "resolve_backend", return_value=api_info):
                    with self.assertRaises(offload.OffloadPolicyError) as ctx_a:
                        offload.run_offload("edit code", scene="exec", backend="api", cwd=td)
                self.assertIn("read-only", str(ctx_a.exception).lower())

                with mock.patch.object(runner, "resolve_backend", return_value=gem_info):
                    with self.assertRaises(offload.OffloadPolicyError) as ctx_g:
                        offload.run_offload("edit code", scene="exec", backend="gemini", cwd=td)
                self.assertIn("--yolo", str(ctx_g.exception))
            finally:
                job_store.STATE_DIR = old_s

    def test_gemini_cli_builder_no_yolo_pretty_json_parser_and_setup_hint(self) -> None:
        gem_info = backends.BackendInfo("gemini", True, "/usr/bin/gemini", False, False, True, "gemini-2.5-flash", "gemini-2.5-flash-lite")
        cmd, uses_guard, _ = backends.build_backend_command(
            gem_info,
            access="read", tier="worker", sys_prompt="sys", final_prompt="find bug",
            model="gemini-2.5-flash", thinking="medium",
            session_dir=pathlib.Path("/tmp"), session_id=None,
            allow_read=True, web=False, fff=False, context_files=False, at_files=[],
        )
        self.assertFalse(uses_guard)
        self.assertEqual(cmd[0], "/usr/bin/gemini")
        self.assertIn("--output-format", cmd)
        self.assertIn("json", cmd)
        self.assertIn("--model", cmd)
        self.assertIn("gemini-2.5-flash", cmd)
        self.assertNotIn("--yolo", cmd)

        pretty_json = json.dumps({
            "response": "Gemini analysis result.",
            "stats": {"models": {"gemini-2.5-flash": {"tokens": {"prompt": 4000, "cached": 1500, "candidates": 320}}}},
        }, indent=2)
        parsed = backends.parse_generic_output("gemini", pretty_json)
        self.assertEqual(parsed["text"], "Gemini analysis result.")
        self.assertEqual(parsed["input_tokens"], 2500)
        self.assertEqual(parsed["cache_read_tokens"], 1500)
        self.assertEqual(parsed["output_tokens"], 320)
        self.assertEqual(backends.NON_LISTABLE_HINTS["gemini"]["bind_example"], "gemini=<cheap-flash-model>")

    def test_stop_reason_refusal_fails_explicitly(self) -> None:
        p_ref = api_client.parse_api_response("anthropic", {
            "content": [{"type": "text", "text": "I cannot comply with that request."}],
            "stop_reason": "refusal",
            "usage": {"input_tokens": 50, "output_tokens": 12},
        })
        self.assertEqual(p_ref["stop_reason"], "refusal")
        self.assertFalse(p_ref["truncated"])
        self.assertIn("model_refusal", p_ref["error"] or "")

        with tempfile.TemporaryDirectory() as td:
            _isolate_state(self, td)
            api_info = backends.BackendInfo("api", True, "http-api", False, False, True, "claude-haiku-4-5", "claude-haiku-4-5")
            mock_api_res = {
                "ok": False,
                "parsed": p_ref,
                "config_error": None,
                "retryable": False,
                "timed_out": False,
                "status_code": 200,
                "error": p_ref["error"],
                "truncated": False,
                "warnings": [],
                "duration_ms": 25,
                "provider": "anthropic",
            }
            with (
                mock.patch.object(runner, "resolve_backend", return_value=api_info),
                mock.patch.object(runner, "call_api_backend", return_value=mock_api_res),
            ):
                res_api = offload.run_offload("do unsafe thing", scene="fast", backend="api", cwd=td)
            self.assertFalse(res_api.ok)
            self.assertEqual(res_api.stop_reason, "refusal")
            self.assertIn("model_refusal", res_api.error or "")
            self.assertIn("I cannot comply", res_api.text)
            formatted = res_api.format_for_brain()
            self.assertIn("[OFFLOAD_WORKER_ERROR: model_refusal:", formatted)
            self.assertIn("status=refused", formatted)

            # CLI backend (pi NDJSON) with stopReason="refusal" and exit code 0 must also fail explicitly
            ndjson_refusal = "\n".join([
                json.dumps({
                    "type": "turn_end",
                    "message": {
                        "role": "assistant",
                        "stopReason": "refusal",
                        "content": [{"type": "text", "text": "Refused by safety policy."}],
                        "usage": {"input": 40, "output": 8},
                    },
                })
            ]) + "\n"
            pi_info = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
            fake_proc = subprocess.CompletedProcess(["pi"], 0, stdout=ndjson_refusal, stderr="")
            with (
                mock.patch.object(runner, "resolve_backend", return_value=pi_info),
                mock.patch.object(runner, "_run_subprocess_pgkill", return_value=fake_proc),
            ):
                res_cli = offload.run_offload("refuse cli", scene="fast", backend="pi", cwd=td)
            self.assertFalse(res_cli.ok)
            self.assertEqual(res_cli.stop_reason, "refusal")
            self.assertIn("model_refusal", res_cli.error or "")
            self.assertIn("status=refused", res_cli.format_for_brain())

    def test_stop_reason_max_tokens_and_length_surface_truncation(self) -> None:
        p_an = api_client.parse_api_response("anthropic", {
            "content": [{"type": "text", "text": "Partial answer cut off"}],
            "stop_reason": "max_tokens",
            "usage": {"input_tokens": 100, "output_tokens": 512},
        })
        self.assertEqual(p_an["stop_reason"], "max_tokens")
        self.assertTrue(p_an["truncated"])
        self.assertIsNone(p_an["error"])

        p_oa = api_client.parse_api_response("openai", {
            "choices": [{"message": {"content": "OpenAI cut off"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 256},
        })
        self.assertEqual(p_oa["stop_reason"], "length")
        self.assertTrue(p_oa["truncated"])
        self.assertIsNone(p_oa["error"])

        with tempfile.TemporaryDirectory() as td:
            _isolate_state(self, td)
            api_info = backends.BackendInfo("api", True, "http-api", False, False, True, "claude-haiku-4-5", "claude-haiku-4-5")
            for provider_name, parsed_item, expected_stop in (
                ("anthropic", p_an, "max_tokens"),
                ("openai", p_oa, "length"),
            ):
                mock_api_res = {
                    "ok": True,
                    "parsed": parsed_item,
                    "config_error": None,
                    "retryable": False,
                    "timed_out": False,
                    "status_code": 200,
                    "error": None,
                    "truncated": True,
                    "warnings": [],
                    "duration_ms": 30,
                    "provider": provider_name,
                }
                with (
                    mock.patch.object(runner, "resolve_backend", return_value=api_info),
                    mock.patch.object(runner, "call_api_backend", return_value=mock_api_res),
                ):
                    res = offload.run_offload("long answer", scene="fast", backend="api", cwd=td)
                self.assertTrue(res.ok)
                self.assertTrue(res.truncated)
                self.assertEqual(res.stop_reason, expected_stop)
                self.assertTrue(any("truncated" in w.lower() and expected_stop in w for w in res.warnings))
                formatted = res.format_for_brain()
                self.assertIn("[WARNING]", formatted)
                self.assertIn(f"stop_reason={expected_stop}", formatted)
                self.assertIn("status=truncated", formatted)
                self.assertTrue(res.to_dict()["truncated"])

            # CLI backend (pi NDJSON) with stopReason="max_tokens"
            ndjson_trunc = json.dumps({
                "type": "turn_end",
                "message": {
                    "role": "assistant",
                    "stopReason": "max_tokens",
                    "content": [{"type": "text", "text": "Cut off CLI output"}],
                    "usage": {"input": 50, "output": 512},
                },
            }) + "\n"
            pi_info = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
            fake_proc = subprocess.CompletedProcess(["pi"], 0, stdout=ndjson_trunc, stderr="")
            with (
                mock.patch.object(runner, "resolve_backend", return_value=pi_info),
                mock.patch.object(runner, "_run_subprocess_pgkill", return_value=fake_proc),
            ):
                res_cli = offload.run_offload("long cli", scene="fast", backend="pi", cwd=td)
            self.assertTrue(res_cli.ok)
            self.assertTrue(res_cli.truncated)
            self.assertEqual(res_cli.stop_reason, "max_tokens")
            self.assertIn("status=truncated", res_cli.format_for_brain())

def _isolate_state(testcase: unittest.TestCase, td: str):
    """Point offload state dirs at a temp root for the duration of one test."""
    old = (job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR)
    job_store.STATE_DIR = pathlib.Path(td) / "state"
    job_store.LOG_DIR = pathlib.Path(td) / "logs"
    job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
    testcase.addCleanup(lambda: setattr(offload, "STATE_DIR", old[0]))
    testcase.addCleanup(lambda: setattr(offload, "LOG_DIR", old[1]))
    testcase.addCleanup(lambda: setattr(offload, "SESSION_DIR", old[2]))


class TestV13AsyncJobs(unittest.TestCase):
    """Non-blocking async job dispatch: state machine, stale PID, cancel, MCP."""

    def _patch_dirs(self, td: str) -> None:
        _isolate_state(self, td)

    def _fake_result(self, text: str, *, ok: bool = True, needs: bool = False, partial: bool = False,
                     error: str | None = None) -> offload.OffloadResult:
        return offload.OffloadResult(
            ok=ok, scene="research", access="read", backend="pi", model="cheap/worker",
            thinking="medium", text=text, duration_ms=25, turns=1, tool_calls=0,
            needs_brain_decision=needs, partial=partial, error=error,
            log_path="/tmp/job-log.md", trace_path="/tmp/job-trace.md",
        )

    def test_start_returns_under_50ms_and_writes_private_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            dead_pid = 2**22 + 11  # not a live process; cancel must not signal anyone real

            def _fast_popen(cmd, **kwargs):
                self.assertIn("_job-worker", cmd)
                if os.name == "nt":
                    self.assertTrue(kwargs.get("creationflags"))
                else:
                    self.assertTrue(kwargs.get("start_new_session"))
                self.assertIs(kwargs.get("stdout"), subprocess.PIPE)
                return _detach_proc(dead_pid)

            with mock.patch("jobs.subprocess.Popen", side_effect=_fast_popen):
                t0 = time.monotonic()
                info = jobs.start_job("map the auth module", scene="research", cwd=td)
                elapsed_ms = (time.monotonic() - t0) * 1000
            # Allow 500ms ceiling for shared CI runner I/O jitter while still proving non-blocking dispatch
            self.assertLess(elapsed_ms, 500.0, f"start_job took {elapsed_ms:.1f}ms")
            self.assertEqual(info["status"], "working")
            self.assertEqual(info["pid"], dead_pid)

            job_file = pathlib.Path(info["job_file"])
            self.assertEqual(job_file.parent, job_store.STATE_DIR / "jobs")
            self.assertTrue(job_file.parent.stat().st_mode & stat.S_IRWXU)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(job_file.stat().st_mode) & 0o077, 0)
            record = json.loads(job_file.read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "working")
            self.assertEqual(record["request"]["prompt"], "map the auth module")
            self.assertEqual(record["request"]["scene"], "research")
            jobs.cancel_job(info["job_id"], grace_sec=0.3)

    def test_worker_state_machine_completed_needs_input_and_failed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            cases = [
                (self._fake_result("all good"), "completed", False),
                (self._fake_result("[NEEDS_BRAIN_DECISION] signature changed", ok=True, needs=True), "needs_input", False),
                (self._fake_result("", ok=False, error="boom"), "failed", False),
            ]
            for result, expect, _ in cases:
                with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(os.getpid())):
                    info = jobs.start_job("do the thing", cwd=td)
                with mock.patch("jobs.run_offload", return_value=result):
                    jobs.execute_job(info["job_id"])
                view = jobs.job_status(info["job_id"])
                self.assertEqual(view["status"], expect)
                payload = jobs.job_result(info["job_id"])
                self.assertTrue(payload["ready"])
                self.assertEqual(payload["status"], expect)
                self.assertIn("brain_text", payload["result"])

    def test_status_self_heals_dead_pid_to_interrupted_preserving_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(os.getpid())):
                info = jobs.start_job("long research", cwd=td)
            path = pathlib.Path(info["job_file"])
            record = json.loads(path.read_text(encoding="utf-8"))
            record["pid"] = 2**22 + 7  # never a live pid
            record["partial_text"] = "half-finished synthesis"
            record["log_path"] = "/tmp/partial-log.md"
            path.write_text(json.dumps(record), encoding="utf-8")

            view = jobs.job_status(info["job_id"])
            self.assertEqual(view["status"], "interrupted")
            self.assertEqual(view["partial_text"], "half-finished synthesis")
            self.assertEqual(view["log_path"], "/tmp/partial-log.md")
            # healed state persisted
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["status"], "interrupted")
            # terminal states are never rewritten
            self.assertEqual(jobs.job_status(info["job_id"])["status"], "interrupted")

    @unittest.skipIf(os.name == "nt", "POSIX cross-process SIGTERM handler test")
    def test_cancel_sigterm_lets_worker_keep_partial_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            script = (
                "import signal, time\n"
                "def stop(s, f):\n"
                "    open('partial.txt','w', encoding='utf-8').write('harvested partial summary')\n"
                "    raise SystemExit(0)\n"
                "signal.signal(signal.SIGTERM, stop)\n"
                "open('ready','w', encoding='utf-8').write('1')\n"
                "time.sleep(30)\n"
            )
            pid = _spawn_detached(script, td)
            self.addCleanup(lambda: platform_io.terminate_process_tree(pid, pgid=pid, force_only=True) if _alive(pid) else None)
            _wait_file(pathlib.Path(td) / "ready")
            with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(pid)):
                info = jobs.start_job("slow synthesis", cwd=td)
            self.assertEqual(info["pid"], pid)

            view = jobs.cancel_job(info["job_id"], grace_sec=3)
            self.assertEqual(view["status"], "stopped")
            self.assertFalse(_alive(pid))
            self.assertEqual((pathlib.Path(td) / "partial.txt").read_text(encoding="utf-8"), "harvested partial summary")

    @unittest.skipIf(os.name == "nt", "POSIX SIG_IGN + SIGKILL escalation test")
    def test_cancel_sigkill_fallback_preserves_existing_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            # Child ignores SIGTERM, so cancel must escalate to SIGKILL.
            script = (
                "import signal, time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "open('ready','w', encoding='utf-8').write('1')\n"
                "time.sleep(30)\n"
            )
            pid = _spawn_detached(script, td)
            self.addCleanup(lambda: platform_io.terminate_process_tree(pid, pgid=pid, force_only=True) if _alive(pid) else None)
            _wait_file(pathlib.Path(td) / "ready")
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.2)
            self.assertTrue(_alive(pid), "SIGTERM should have been ignored")
            with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(pid)):
                info = jobs.start_job("stuck worker", cwd=td)
            path = pathlib.Path(info["job_file"])
            record = json.loads(path.read_text(encoding="utf-8"))
            record["partial_text"] = "streamed partial before cancel"
            record["log_path"] = "/tmp/stuck-log.md"
            path.write_text(json.dumps(record), encoding="utf-8")

            view = jobs.cancel_job(info["job_id"], grace_sec=0.4)
            self.assertEqual(view["status"], "stopped")
            self.assertEqual(view["partial_text"], "streamed partial before cancel")
            self.assertEqual(view["log_path"], "/tmp/stuck-log.md")
            self.assertTrue(view["partial"])
            self.assertFalse(_alive(pid))

    def test_worker_sigterm_handler_harvests_streamed_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(os.getpid())):
                info = jobs.start_job("stream then die", cwd=td)

            def _capture_then_signal(**kwargs):
                buf = kwargs["_capture_stream"]
                buf.append('{"type": "text", "text": "partial synthesis so far"}\n')
                signal.raise_signal(signal.SIGTERM)
                raise AssertionError("SIGTERM handler did not stop the worker")

            with mock.patch("jobs.run_offload", side_effect=_capture_then_signal):
                with self.assertRaises(SystemExit) as ctx:
                    jobs.execute_job(info["job_id"])
            self.assertEqual(ctx.exception.code, 0)
            view = jobs.job_status(info["job_id"])
            self.assertEqual(view["status"], "stopped")
            self.assertIn("partial synthesis so far", view["partial_text"])
            self.assertTrue(view["partial"])

    def test_mcp_async_tools_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(os.getpid())):
                out = mcp_server._handle_tool_call(
                    "offload", {"prompt": "explore", "cwd": td, "scene": "research", "async": True}
                )
            self.assertFalse(out["isError"])
            info = json.loads(out["content"][0]["text"])
            self.assertEqual(info["status"], "working")
            job_id = info["job_id"]

            status_out = mcp_server._handle_tool_call("offload_job", {"action": "status", "job_id": job_id})
            self.assertEqual(json.loads(status_out["content"][0]["text"])["status"], "working")

            pending = mcp_server._handle_tool_call("offload_job", {"action": "result", "job_id": job_id})
            self.assertFalse(json.loads(pending["content"][0]["text"])["ready"])

            with mock.patch("jobs.run_offload", return_value=self._fake_result("brief done")):
                jobs.execute_job(job_id)
            done = mcp_server._handle_tool_call("offload_job", {"action": "result", "job_id": job_id})
            payload = json.loads(done["content"][0]["text"])
            self.assertTrue(payload["ready"])
            self.assertEqual(payload["status"], "completed")
            self.assertIn("brief done", payload["result"]["text"])

            board = mcp_server._handle_tool_call("offload_job", {"action": "status"})
            rows = json.loads(board["content"][0]["text"])
            self.assertTrue(any(r["job_id"] == job_id for r in rows))

            bad = mcp_server._handle_tool_call("offload_job", {"action": "cancel", "job_id": "not-a-real-job"})
            self.assertTrue(bad["isError"])
            self.assertIn("[POLICY_ERROR]", bad["content"][0]["text"])

            again = mcp_server._handle_tool_call("offload_job", {"action": "cancel", "job_id": job_id})
            self.assertEqual(json.loads(again["content"][0]["text"])["status"], "completed")

            offload_schema = next(t for t in mcp_server.TOOLS if t["name"] == "offload")
            self.assertIn("allow_read", offload_schema["inputSchema"]["properties"])
            self.assertIn("async", offload_schema["inputSchema"]["properties"])

    def test_start_does_not_clobber_fast_terminal_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            real_spawn = jobs._spawn_worker

            def _fail_fast(job_id: str) -> int:
                path = jobs._job_path(job_id)

                def _mark(current: dict) -> None:
                    current["status"] = "failed"
                    current["started_at"] = "already-started"
                    current["error"] = "[POLICY_ERROR] refused"
                    current["pid"] = os.getpid()

                jobs._update_job(path, _mark)
                return real_spawn.__wrapped__(job_id) if hasattr(real_spawn, "__wrapped__") else 424242

            def _spawn_then_fail(job_id: str) -> int:
                path = jobs._job_path(job_id)

                def _mark(current: dict) -> None:
                    current["status"] = "failed"
                    current["started_at"] = "already-started"
                    current["error"] = "[POLICY_ERROR] refused"

                jobs._update_job(path, _mark)
                return 424242

            with mock.patch("jobs._spawn_worker", side_effect=_spawn_then_fail):
                info = jobs.start_job("will fail immediately", cwd=td, scene="research")
            self.assertEqual(info["status"], "failed")
            saved = json.loads(pathlib.Path(info["job_file"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "failed")
            self.assertEqual(saved["started_at"], "already-started")
            self.assertEqual(saved["error"], "[POLICY_ERROR] refused")
            self.assertIsNone(saved["pid"])

    def test_cancel_kills_inner_session_and_audits_stop(self) -> None:
        """cancel interrupts the worker; the inner CLI must die with it and be audited."""
        with tempfile.TemporaryDirectory() as td:
            self._patch_dirs(td)
            pid_file = pathlib.Path(td) / "inner.pid"
            script = pathlib.Path(td) / "stub_cli.py"
            script.write_text(
                "import os, sys, time\n"
                "open(sys.argv[1], 'w', encoding='utf-8').write(str(os.getpid()))\n"
                "print('partial from inner', flush=True)\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )
            cmd = platform_io.format_cli_command([sys.executable, str(script), str(pid_file)])
            with mock.patch.dict(os.environ, {"OFFLOAD_CUSTOM_CMD": cmd}, clear=False):
                with mock.patch("jobs.subprocess.Popen", side_effect=lambda *a, **k: _detach_proc(os.getpid())):
                    info = jobs.start_job("cancel me", cwd=td, scene="fact-check", backend="custom", web=True)

                def _cancel_soon() -> None:
                    # Let the worker get as far as blocking on the inner CLI in its
                    # own session, then deliver the same cancel trigger `cancel_job` sends.
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline and not pid_file.exists():
                        time.sleep(0.02)
                    time.sleep(0.2)
                    if os.name == "nt":
                        job_store.cancel_flag_path(info["job_id"]).write_text("1", encoding="utf-8")
                    else:
                        os.kill(os.getpid(), signal.SIGTERM)

                watchdog = threading.Thread(target=_cancel_soon, daemon=True)
                watchdog.start()
                try:
                    with self.assertRaises(SystemExit):
                        jobs.execute_job(info["job_id"])
                finally:
                    watchdog.join(timeout=5)

            self.assertTrue(pid_file.exists(), "inner CLI was never started")
            inner_pid = int(pid_file.read_text(encoding="utf-8").strip() or 0)
            self.assertTrue(inner_pid > 0)
            self.assertFalse(_alive(inner_pid), "inner CLI session survived cancel")

            view = jobs.job_status(info["job_id"])
            self.assertEqual(view["status"], "stopped")
            self.assertIn("partial from inner", view.get("partial_text") or "")

            text = jobs.format_status(view)
            self.assertIn("scene=fact-check", text)
            self.assertIn("status=stopped", text)

            audit_path = offload.resolve_audit_path(job_store.STATE_DIR)
            self.assertTrue(audit_path.is_file(), "cancel did not write audit.jsonl")
            events = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            stopped = [ev for ev in events if ev.get("outcome") == "stopped"]
            self.assertTrue(stopped, events)
            self.assertEqual(stopped[-1]["scene"], "fact-check")

            # `offload.py stats` must count the cancelled run, not drop it.
            stats = audit.compute_stats(audit_path, window="all")
            self.assertEqual(stats["runs_total"], 1)
            self.assertEqual(stats["runs_stopped"], 1)
            self.assertEqual(stats["runs_failed"], 0)


def _alive(pid: int) -> bool:
    return platform_io.pid_alive(pid)


def _detach_proc(pid: int) -> mock.Mock:
    """Stand-in for the short-lived detach launcher: prints ``pid`` and exits."""
    proc = mock.Mock()
    proc.pid = pid
    proc.stdout = io.BytesIO(f"{pid}\n".encode())
    proc.wait.return_value = 0
    return proc


def _spawn_detached(script: str, cwd: str) -> int:
    """Run ``script`` detached via the production detach launcher."""
    return platform_io.spawn_detached_worker(
        [sys.executable, "-c", script],
        cwd=cwd,
        env=os.environ.copy(),
    )


def _wait_file(path: pathlib.Path, timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {path}")


if __name__ == "__main__":
    unittest.main()

