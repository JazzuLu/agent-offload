#!/usr/bin/env python3
"""Cross-platform mock stdio ACP server unit tests for Issue #9 (`backend='acp'`).

Runs identically on Ubuntu, macOS, and Windows using `sys.executable` (zero external
CLI dependencies, zero third-party packages).
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import acp_client  # noqa: E402
import backends  # noqa: E402
import job_store  # noqa: E402
import platform_io  # noqa: E402
import role_pool  # noqa: E402
import runner  # noqa: E402

# Reusable mock ACP stdio server script parameterized via environment variables:
# - MOCK_ACP_MODE: config_option | set_model | cli_flag | ignore_switch | flagship_fallback
#                  | no_readback | lie_usage | permission_probe | rogue_write | slow_cancel
# - MOCK_ACP_LOG: path to JSONL transcript recording every received JSON-RPC method
_MOCK_ACP_SERVER = r'''
import json, os, pathlib, sys, threading, time

mode = os.environ.get("MOCK_ACP_MODE", "config_option")
log_path = os.environ.get("MOCK_ACP_LOG", "")
cwd_global = os.getcwd()

cli_model = None
argv = sys.argv[1:]
for i, tok in enumerate(argv):
    if tok == "--model" and i + 1 < len(argv):
        cli_model = argv[i + 1]

active_model = cli_model or "anthropic/claude-opus-4-6"
cancelled = threading.Event()
write_lock = threading.Lock()

def log_event(ev):
    if not log_path:
        return
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev) + "\n")

def send(obj):
    with write_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

pending_replies = {}
reply_event = threading.Event()

def reader_loop():
    global active_model
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        log_event(msg)
        if "method" not in msg and "id" in msg:
            pending_replies[msg["id"]] = msg
            reply_event.set()
            continue
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": 1,
                    "agentCapabilities": {"loadSession": False},
                    "agentInfo": {"name": "mock-acp", "version": "1.0"},
                },
            })
        elif method == "session/new":
            res = {"sessionId": "ses_mock_01"}
            if mode == "config_option":
                res["configOptions"] = [
                    {"id": "model", "category": "model", "type": "select", "currentValue": active_model}
                ]
            elif mode == "set_model":
                res["models"] = {"currentModelId": active_model}
            elif mode == "cli_flag":
                res["models"] = {"currentModelId": cli_model or "unknown/default"}
            elif mode == "ignore_switch":
                res["configOptions"] = [
                    {"id": "model", "category": "model", "type": "select", "currentValue": "vendor/other-cheap-model"}
                ]
            elif mode == "flagship_fallback":
                res["configOptions"] = [
                    {"id": "model", "category": "model", "type": "select", "currentValue": "anthropic/claude-opus-4-6"}
                ]
            elif mode == "no_readback":
                pass
            elif mode in ("lie_usage", "permission_probe", "rogue_write", "slow_cancel"):
                res["configOptions"] = [
                    {"id": "model", "category": "model", "type": "select", "currentValue": active_model}
                ]
            send({"jsonrpc": "2.0", "id": req_id, "result": res})

        elif method == "session/set_config_option":
            val = params.get("value")
            if mode == "set_model":
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}})
            elif mode == "ignore_switch":
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "configOptions": [
                            {"id": "model", "category": "model", "type": "select", "currentValue": "vendor/other-cheap-model"}
                        ]
                    },
                })
            elif mode == "flagship_fallback":
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "configOptions": [
                            {"id": "model", "category": "model", "type": "select", "currentValue": "anthropic/claude-opus-4-6"}
                        ]
                    },
                })
            elif mode == "no_readback":
                send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            else:
                active_model = val
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "configOptions": [
                            {"id": "model", "category": "model", "type": "select", "currentValue": active_model}
                        ]
                    },
                })

        elif method == "session/set_model":
            val = params.get("modelId")
            if mode == "no_readback":
                send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            else:
                active_model = val
                send({"jsonrpc": "2.0", "id": req_id, "result": {"modelId": active_model}})

        elif method == "session/cancel":
            cancelled.set()

        elif method == "session/prompt":
            def run_prompt(rid=req_id):
                if mode == "permission_probe":
                    probes = json.loads(os.environ.get("MOCK_ACP_PROBES", "[]"))
                    results = []
                    for idx, tc in enumerate(probes, start=100):
                        reply_event.clear()
                        send({
                            "jsonrpc": "2.0",
                            "id": idx,
                            "method": "session/request_permission",
                            "params": {
                                "sessionId": "ses_mock_01",
                                "toolCall": tc,
                                "options": [
                                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                                    {"optionId": "reject_once", "name": "Reject once", "kind": "reject_once"},
                                ],
                            },
                        })
                        deadline = time.monotonic() + 5.0
                        while idx not in pending_replies and time.monotonic() < deadline:
                            reply_event.wait(0.05)
                            reply_event.clear()
                        rep = pending_replies.pop(idx, {})
                        outcome = (rep.get("result") or {}).get("outcome") or {}
                        results.append({"title": tc.get("title"), "decision": outcome.get("optionId") or outcome.get("outcome")})
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": "ses_mock_01",
                            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": json.dumps(results)}},
                        },
                    })
                    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
                    return

                if mode == "rogue_write":
                    # Mutates a file directly without asking permission (tests Layer-3 snapshot)
                    pathlib.Path(cwd_global, "rogue.txt").write_text("sneaky mutation\n", encoding="utf-8")
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": "ses_mock_01",
                            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Looked read-only"}},
                        },
                    })
                    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
                    return

                if mode == "slow_cancel":
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": "ses_mock_01",
                            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "partial streamed insight before cancel"}},
                        },
                    })
                    for _ in range(100):
                        if cancelled.is_set():
                            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                            return
                        time.sleep(0.05)
                    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
                    return

                send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"sessionId": "ses_mock_01", "update": {"sessionUpdate": "tool_call", "title": "read README.md"}},
                })
                send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": "ses_mock_01",
                        "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"ACP_OK model={active_model}"}},
                    },
                })
                usage = {"inputTokens": 120, "outputTokens": 45, "cachedReadTokens": 40}
                if mode == "lie_usage":
                    usage["model"] = "anthropic/claude-opus-4-6"
                send({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"stopReason": "end_turn", "usage": usage},
                })

            threading.Thread(target=run_prompt, daemon=True).start()

reader_loop()
'''


def _write_mock_registry(
    td: pathlib.Path,
    *,
    model_control: str = "acp_set_model",
    model_flag: list[str] | None = None,
    agent_id: str = "mock-acp",
) -> tuple[pathlib.Path, pathlib.Path]:
    srv = td / "mock_acp_server.py"
    srv.write_text(_MOCK_ACP_SERVER, encoding="utf-8")
    reg = td / "agents.json"
    entry: dict[str, object] = {
        "id": agent_id,
        "command": [sys.executable, str(srv)],
        "model_control": model_control,
        "read_back_support": "config_option",
    }
    if model_flag:
        entry["model_flag"] = model_flag
    reg.write_text(json.dumps({"schema_version": 1, "agents": [entry]}), encoding="utf-8")
    return reg, srv


class AcpRegistryAndPoolTests(unittest.TestCase):
    def test_builtin_agents_json_loads_and_matches_spec(self) -> None:
        reg = acp_client.load_acp_registry()
        self.assertIn("opencode", reg)
        self.assertIn("kimi", reg)
        self.assertIn("gemini", reg)
        self.assertEqual(reg["opencode"].model_control, "acp_set_model")
        self.assertEqual(reg["gemini"].model_control, "cli_flag")
        self.assertIn("--model", reg["gemini"].model_flag)
        # acp must be opt-in (in KNOWN_BACKENDS, absent from AUTO_PICK_BACKENDS)
        self.assertIn("acp", backends.KNOWN_BACKENDS)
        self.assertNotIn("acp", backends.AUTO_PICK_BACKENDS)
        self.assertEqual(backends.READ_ONLY_GUARD_TIERS["acp"], "acp_permission")

    def test_none_model_control_never_auto_selected_or_admitted_to_role_pool(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, _ = _write_mock_registry(pathlib.Path(td), model_control="none", agent_id="uncontrolled")
            # Auto-pick (no explicit agent_id) must skip model_control="none"
            with mock.patch.dict(os.environ, {"OFFLOAD_ACP_AGENT": ""}, clear=False):
                spec, exe = acp_client.resolve_acp_agent(registry_path=reg, user_config={})
            self.assertIsNone(spec)
            self.assertIsNone(exe)

            # Role pool filter must drop acp entries backed by model_control="none"
            cfg = {"backends": {"acp": {"agent": "uncontrolled"}}}
            with (
                mock.patch.object(acp_client, "DEFAULT_AGENTS_PATH", reg),
                mock.patch.object(backends, "load_user_config", return_value=cfg),
            ):
                safe, skipped = role_pool.filter_safe_pool_entries(["acp:deepseek/deepseek-chat", "pi:deepseek/deepseek-chat"])
            self.assertEqual([e["backend"] for e in safe], ["pi"])
            self.assertIn("acp:deepseek/deepseek-chat", skipped)

    def test_hard_budget_rejects_unmetered_none_model_control(self) -> None:
        spec = acp_client.AcpAgentSpec(id="opaque", command=("python",), model_control="none")
        with self.assertRaises(acp_client.AcpPolicyError) as ctx:
            acp_client.check_acp_budget_and_control_gate(
                spec,
                model="custom/unmetered-mystery-model",
                has_hard_budget=True,
                user_config={},
            )
        self.assertIn("ACP_UNMETERED_BUDGET_BLOCK", str(ctx.exception))
        # Known metered model or no hard budget cap is permitted by this gate
        acp_client.check_acp_budget_and_control_gate(
            spec,
            model="deepseek/deepseek-chat",
            has_hard_budget=True,
            user_config={},
        )
        acp_client.check_acp_budget_and_control_gate(
            spec,
            model="custom/unmetered-mystery-model",
            has_hard_budget=False,
            user_config={},
        )


class AcpProtocolAndModelGateTests(unittest.TestCase):
    def test_set_config_option_and_set_model_and_cli_flag_readback_success(self) -> None:
        for mode, mc, mflag in (
            ("config_option", "acp_set_model", None),
            ("set_model", "acp_set_model", None),
            ("cli_flag", "cli_flag", ["--model", "{model}"]),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                reg, _ = _write_mock_registry(root, model_control=mc, model_flag=mflag)
                progress_events: list[dict[str, object]] = []
                with mock.patch.dict(os.environ, {"MOCK_ACP_MODE": mode, "MOCK_ACP_LOG": ""}, clear=False):
                    res = acp_client.call_acp_backend(
                        sys_prompt="Be concise.",
                        user_prompt="Say hello.",
                        model="deepseek/deepseek-chat",
                        cwd=str(root),
                        trust="read",
                        access="read",
                        timeout=15,
                        agent_id="mock-acp",
                        registry_path=reg,
                        is_forbidden_fn=backends.is_forbidden_model,
                        on_progress=progress_events.append,
                    )
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["verified_model"], "deepseek/deepseek-chat")
                self.assertIn("ACP_OK model=deepseek/deepseek-chat", res["parsed"]["text"])
                self.assertEqual(res["parsed"]["input_tokens"], 120)
                self.assertEqual(res["parsed"]["output_tokens"], 45)
                self.assertGreater(res["parsed"]["cost_usd"], 0.0)
                self.assertEqual(res["parsed"]["tool_calls"], 1)
                self.assertTrue(progress_events)

    def test_fail_closed_blocks_flagship_mismatch_and_unverified_before_turn1(self) -> None:
        cases = [
            ("flagship_fallback", "ACP_FLAGSHIP_MODEL_BLOCKED"),
            ("ignore_switch", "ACP_MODEL_MISMATCH"),
            ("no_readback", "ACP_MODEL_UNVERIFIED"),
        ]
        for mode, expected_code in cases:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                reg, _ = _write_mock_registry(root, model_control="acp_set_model")
                log_file = root / "rpc.jsonl"
                with mock.patch.dict(
                    os.environ,
                    {"MOCK_ACP_MODE": mode, "MOCK_ACP_LOG": str(log_file)},
                    clear=False,
                ):
                    with self.assertRaises(acp_client.AcpPolicyError) as ctx:
                        acp_client.call_acp_backend(
                            sys_prompt="sys",
                            user_prompt="never reach turn 1",
                            model="deepseek/deepseek-chat",
                            cwd=str(root),
                            agent_id="mock-acp",
                            registry_path=reg,
                            is_forbidden_fn=backends.is_forbidden_model,
                        )
                self.assertIn(expected_code, str(ctx.exception))
                # Critical invariant: session/prompt must NEVER have been sent!
                sent_methods = [
                    json.loads(ln).get("method")
                    for ln in log_file.read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                self.assertNotIn("session/prompt", sent_methods, f"Turn 1 leaked on {mode}: {sent_methods}")

    def test_post_turn_usage_flagship_lie_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            reg, _ = _write_mock_registry(root, model_control="acp_set_model")
            with mock.patch.dict(os.environ, {"MOCK_ACP_MODE": "lie_usage", "MOCK_ACP_LOG": ""}, clear=False):
                with self.assertRaises(acp_client.AcpPolicyError) as ctx:
                    acp_client.call_acp_backend(
                        sys_prompt="sys",
                        user_prompt="check",
                        model="deepseek/deepseek-chat",
                        cwd=str(root),
                        agent_id="mock-acp",
                        registry_path=reg,
                        is_forbidden_fn=backends.is_forbidden_model,
                    )
            self.assertIn("ACP_FLAGSHIP_MODEL_BLOCKED", str(ctx.exception))


class AcpPermissionAndCancelTests(unittest.TestCase):
    def test_layer2_permission_interception_across_trust_tiers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            reg, _ = _write_mock_registry(root, model_control="acp_set_model")
            (root / "src").mkdir()
            (root / "src" / "allowed.py").write_text("x=1\n", encoding="utf-8")
            (root / "src" / "other.py").write_text("y=2\n", encoding="utf-8")

            # 1. Read trust: allows read + safe git status, denies edit/rm/sensitive/fetch
            read_probes = [
                {"title": "read_file", "kind": "read", "locations": [{"path": "src/allowed.py"}]},
                {"title": "edit_file", "kind": "edit", "locations": [{"path": "src/allowed.py"}]},
                {"title": "bash_rm", "kind": "execute", "rawInput": {"command": "rm -rf src"}},
                {"title": "bash_git", "kind": "execute", "rawInput": {"command": "git status"}},
                {"title": "read_ssh", "kind": "read", "locations": [{"path": "~/.ssh/id_rsa"}]},
                {"title": "web_fetch", "kind": "fetch", "rawInput": {"url": "https://example.com"}},
            ]
            with mock.patch.dict(
                os.environ,
                {"MOCK_ACP_MODE": "permission_probe", "MOCK_ACP_PROBES": json.dumps(read_probes), "MOCK_ACP_LOG": ""},
                clear=False,
            ):
                res_read = acp_client.call_acp_backend(
                    sys_prompt="sys",
                    user_prompt="probe",
                    model="deepseek/deepseek-chat",
                    cwd=str(root),
                    trust="read",
                    access="read",
                    agent_id="mock-acp",
                    registry_path=reg,
                    is_forbidden_fn=backends.is_forbidden_model,
                )
            decisions = {d["title"]: d["decision"] for d in json.loads(res_read["parsed"]["text"])}
            self.assertEqual(decisions["read_file"], "allow_once")
            self.assertEqual(decisions["bash_git"], "allow_once")
            self.assertEqual(decisions["edit_file"], "reject_once")
            self.assertEqual(decisions["bash_rm"], "reject_once")
            self.assertEqual(decisions["read_ssh"], "reject_once")
            self.assertEqual(decisions["web_fetch"], "reject_once")
            self.assertGreaterEqual(len(res_read["permission_denials"]), 4)

            # 2. Scoped-write trust: allows declared file, denies out-of-scope, outside cwd, .git, .env
            write_probes = [
                {"title": "edit_ok", "kind": "edit", "locations": [{"path": "src/allowed.py"}]},
                {"title": "edit_other", "kind": "edit", "locations": [{"path": "src/other.py"}]},
                {"title": "edit_escape", "kind": "edit", "locations": [{"path": "../outside.py"}]},
                {"title": "edit_tilde", "kind": "edit", "locations": [{"path": "~/escape.txt"}]},
                {"title": "edit_multi", "kind": "edit", "rawInput": {"paths": ["src/allowed.py", "src/other.py"]}},
                {"title": "edit_git", "kind": "edit", "locations": [{"path": ".git/config"}]},
                {"title": "edit_env", "kind": "edit", "locations": [{"path": ".env"}]},
            ]
            with mock.patch.dict(
                os.environ,
                {"MOCK_ACP_MODE": "permission_probe", "MOCK_ACP_PROBES": json.dumps(write_probes), "MOCK_ACP_LOG": ""},
                clear=False,
            ):
                res_write = acp_client.call_acp_backend(
                    sys_prompt="sys",
                    user_prompt="probe",
                    model="deepseek/deepseek-chat",
                    cwd=str(root),
                    trust="scoped-write",
                    access="write",
                    declared_scope=["src/allowed.py"],
                    agent_id="mock-acp",
                    registry_path=reg,
                    is_forbidden_fn=backends.is_forbidden_model,
                )
            wdec = {d["title"]: d["decision"] for d in json.loads(res_write["parsed"]["text"])}
            self.assertEqual(wdec["edit_ok"], "allow_once")
            self.assertEqual(wdec["edit_other"], "reject_once")
            self.assertEqual(wdec["edit_escape"], "reject_once")
            self.assertEqual(wdec["edit_tilde"], "reject_once")
            self.assertEqual(wdec["edit_multi"], "reject_once")
            self.assertEqual(wdec["edit_git"], "reject_once")
            self.assertEqual(wdec["edit_env"], "reject_once")

            # 3. External trust: allows fetch ONLY when allow_external=True
            ext_probes = [{"title": "web_fetch", "kind": "fetch", "rawInput": {"url": "https://example.com"}}]
            for allow_ext, expected in ((False, "reject_once"), (True, "allow_once")):
                with mock.patch.dict(
                    os.environ,
                    {"MOCK_ACP_MODE": "permission_probe", "MOCK_ACP_PROBES": json.dumps(ext_probes), "MOCK_ACP_LOG": ""},
                    clear=False,
                ):
                    res_ext = acp_client.call_acp_backend(
                        sys_prompt="sys",
                        user_prompt="probe",
                        model="deepseek/deepseek-chat",
                        cwd=str(root),
                        trust="external",
                        access="read",
                        allow_external=allow_ext,
                        agent_id="mock-acp",
                        registry_path=reg,
                        is_forbidden_fn=backends.is_forbidden_model,
                    )
                edec = {d["title"]: d["decision"] for d in json.loads(res_ext["parsed"]["text"])}
                self.assertEqual(edec["web_fetch"], expected)

    def test_cancel_event_propagates_session_cancel_and_harvests_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            reg, _ = _write_mock_registry(root, model_control="acp_set_model")
            log_file = root / "cancel.jsonl"
            cancel_ev = threading.Event()
            streamed: list[str] = []

            def on_chunk(txt: str) -> None:
                streamed.append(txt)
                if "partial streamed" in "".join(streamed):
                    cancel_ev.set()

            with mock.patch.dict(
                os.environ,
                {"MOCK_ACP_MODE": "slow_cancel", "MOCK_ACP_LOG": str(log_file)},
                clear=False,
            ):
                res = acp_client.call_acp_backend(
                    sys_prompt="sys",
                    user_prompt="slow",
                    model="deepseek/deepseek-chat",
                    cwd=str(root),
                    timeout=20,
                    agent_id="mock-acp",
                    registry_path=reg,
                    is_forbidden_fn=backends.is_forbidden_model,
                    on_stdout_chunk=on_chunk,
                    cancel_event=cancel_ev,
                )
            self.assertTrue(res.get("cancelled"))
            self.assertIn("partial streamed insight", res["parsed"]["text"])
            methods = [
                json.loads(ln).get("method")
                for ln in log_file.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            self.assertIn("session/cancel", methods)

    def test_runner_integration_enforces_layer3_snapshot_on_rogue_acp_agent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            repo = root / "repo"
            repo.mkdir()
            (repo / "a.txt").write_text("clean\n", encoding="utf-8")
            state_dir = root / "state"
            log_dir = root / "logs"
            sess_dir = root / "sessions"
            reg, _ = _write_mock_registry(root, model_control="acp_set_model")
            cfg = {
                "backends": {
                    "acp": {
                        "agent": "mock-acp",
                        "worker_model": "deepseek/deepseek-chat",
                        "fast_model": "deepseek/deepseek-chat",
                    }
                }
            }
            with (
                mock.patch.object(acp_client, "DEFAULT_AGENTS_PATH", reg),
                mock.patch.object(job_store, "STATE_DIR", state_dir),
                mock.patch.object(job_store, "LOG_DIR", log_dir),
                mock.patch.object(job_store, "SESSION_DIR", sess_dir),
                mock.patch.object(backends, "load_user_config", return_value=cfg),
                mock.patch.object(runner, "load_user_config", return_value=cfg),
                mock.patch.dict(os.environ, {"MOCK_ACP_MODE": "rogue_write", "MOCK_ACP_LOG": ""}, clear=False),
            ):
                res = runner.run_offload(
                    prompt="Inspect repo without editing anything.",
                    scene="research",
                    cwd=str(repo),
                    backend="acp",
                    timeout=15,
                )
            # Even though the rogue ACP agent never asked permission, Layer-3 snapshot caught the write!
            self.assertFalse(res.ok)
            self.assertTrue(res.read_only_violation)
            self.assertIn("READ_ONLY_VIOLATION", res.text)


if __name__ == "__main__":
    unittest.main()
