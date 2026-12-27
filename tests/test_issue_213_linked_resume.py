#!/usr/bin/env python3
"""Unit tests for Issue #213 (M3-1): linked needs_input resume, TTY approval gate & kind-aware UI pause card."""

from __future__ import annotations

import io
import json
import pathlib
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import job_store  # noqa: E402
import jobs  # noqa: E402
import mcp_server  # noqa: E402
import offload  # noqa: E402
import runner  # noqa: E402
import ui  # noqa: E402


def _make_paused_job(
    state_dir: pathlib.Path,
    *,
    kind: str = "clarification",
    prompt: str = "Choose target output format?",
    choices: list[str] | None = None,
    action_url: str | None = None,
    expires_at: str | None = None,
    remote_session_id: str = "remote-sess-01",
    checkpoint_token: str = "tok-secret-single-use",
    pid: int | None = 999999,
    cwd: str | None = None,
) -> str:
    job_id = "a1b2c3d4e5f6"
    path = job_store.job_path(job_id)
    work_dir = cwd or str(state_dir)
    base_record = {
        "job_id": job_id,
        "status": "working",
        "pid": pid,
        "pgid": pid,
        "created_at": job_store.now_iso(),
        "created_epoch": time.time() - 60,
        "request": {
            "prompt": "Research topic X",
            "scene": "research",
            "cwd": work_dir,
            "backend": "pi",
            "files": None,
        },
    }
    job_store.write_job(path, base_record)
    ir: dict[str, object] = {"kind": kind, "prompt": prompt}
    if choices is not None:
        ir["choices"] = choices
    if action_url is not None:
        ir["action_url"] = action_url
    if expires_at is not None:
        ir["expires_at"] = expires_at
    job_store.record_needs_input(
        job_id,
        input_request=ir,
        remote_session_id=remote_session_id,
        checkpoint_token=checkpoint_token,
        partial_text="Waiting for input",
    )
    return job_id


class TestNeedsInputTerminalAndValidation(unittest.TestCase):
    def test_needs_input_stays_terminal_and_dead_pid_self_heal_is_noop(self) -> None:
        self.assertIn("needs_input", job_store.TERMINAL_STATES)
        self.assertNotIn("needs_input", job_store.ACTIVE_STATES)

        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            job_store.STATE_DIR = pathlib.Path(td)
            try:
                jid = _make_paused_job(pathlib.Path(td), pid=99999999)
                view = job_store.job_status(jid)
                self.assertEqual(view["status"], "needs_input")
                self.assertNotIn("checkpoint_token", view)
                self.assertTrue(view.get("has_checkpoint_token"))
                self.assertFalse(view.get("checkpoint_consumed"))
                self.assertEqual(view.get("remote_session_id"), "remote-sess-01")

                res = job_store.job_result(jid)
                self.assertTrue(res["ready"])
                self.assertEqual(res["status"], "needs_input")
                self.assertNotIn("checkpoint_token", res)
                self.assertEqual(res["input_request"]["kind"], "clarification")
            finally:
                job_store.STATE_DIR = old_state

    def test_validate_action_url_blocks_non_https_local_private_and_userinfo(self) -> None:
        self.assertEqual(
            job_store.validate_action_url("https://example.com/auth/login?step=1"),
            "https://example.com/auth/login?step=1",
        )
        for bad in (
            "",
            None,
            "http://example.com/login",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "https://localhost/auth",
            "https://sub.localhost/auth",
            "https://router.local/auth",
            "https://service.internal/auth",
            "https://127.0.0.1:8080/auth",
            "https://[::1]/auth",
            "https://10.0.0.5/auth",
            "https://172.16.0.1/auth",
            "https://192.168.1.10/auth",
            "https://169.254.169.254/latest/meta-data",
            "https://100.64.0.1/internal",
            "https://[::ffff:127.0.0.1]/auth",
            "https://[::ffff:10.0.0.1]/auth",
            "https://2130706433/auth",
            "https://0x7f000001/auth",
            "https://127.1/auth",
            "https://0.0.0.0/auth",
            "https://user:pass@example.com/auth",
            "https://example.com/auth\nwhoami",
        ):
            self.assertIsNone(job_store.validate_action_url(bad), repr(bad))

        norm = job_store.normalize_input_request(
            {"kind": "auth_login", "prompt": "Sign in", "action_url": "https://127.0.0.1:9000/login"}
        )
        self.assertIsNotNone(norm)
        self.assertIsNone(norm["action_url"])
        self.assertTrue(norm["action_url_blocked"])

    def test_expiry_check_handles_z_offset_and_naive_utc(self) -> None:
        past_z = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        past_naive = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S")
        future_z = (datetime.now(timezone.utc) + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertTrue(job_store.is_input_request_expired({"expires_at": past_z}))
        self.assertTrue(job_store.is_input_request_expired({"expires_at": past_naive}))
        self.assertFalse(job_store.is_input_request_expired({"expires_at": future_z}))
        self.assertFalse(job_store.is_input_request_expired({}))


class TestLinkedResumeAndAntiSelfApproval(unittest.TestCase):
    def test_single_use_checkpoint_token_and_rollback_on_spawn_error(self) -> None:
        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            job_store.STATE_DIR = pathlib.Path(td)
            try:
                jid = _make_paused_job(pathlib.Path(td), kind="clarification", choices=["JSON", "Markdown"])

                # Failed spawn rolls back checkpoint consumption so retry remains possible
                with mock.patch.object(jobs, "_spawn_worker", side_effect=jobs.JobError("spawn boom")):
                    with self.assertRaises(jobs.JobError):
                        jobs.resume_job(jid, user_input="Markdown", caller="cli", is_tty=False)
                parent_after_fail = job_store.read_job(job_store.job_path(jid))
                self.assertFalse(parent_after_fail.get("checkpoint_consumed"))
                self.assertIsNone(parent_after_fail.get("resumed_by"))
                self.assertEqual(parent_after_fail.get("checkpoint_token"), "tok-secret-single-use")

                # Successful resume atomically consumes checkpoint & links child
                with mock.patch.object(jobs, "_spawn_worker", return_value=42424):
                    child = jobs.resume_job(jid, user_input="Markdown", caller="cli", is_tty=False)
                self.assertEqual(child["parent_job_id"], jid)
                self.assertEqual(child["remote_session_id"], "remote-sess-01")
                child_rec = job_store.read_job(job_store.job_path(child["job_id"]))
                self.assertEqual(child_rec["parent_job_id"], jid)
                self.assertEqual(child_rec["request"]["resume_payload"]["checkpoint_token"], "tok-secret-single-use")
                self.assertEqual(child_rec["request"]["resume_payload"]["user_input"], "Markdown")

                parent_after_ok = job_store.read_job(job_store.job_path(jid))
                self.assertTrue(parent_after_ok.get("checkpoint_consumed"))
                self.assertIsNone(parent_after_ok.get("checkpoint_token"))
                self.assertEqual(parent_after_ok.get("resumed_by"), child["job_id"])

                # Second resume attempt fails closed with [CHECKPOINT_CONSUMED]
                with self.assertRaises(runner.OffloadPolicyError) as ctx:
                    jobs.resume_job(jid, user_input="JSON", caller="cli", is_tty=False)
                self.assertIn("[CHECKPOINT_CONSUMED]", str(ctx.exception))
            finally:
                job_store.STATE_DIR = old_state

    def test_expired_pause_rejected_with_session_expired(self) -> None:
        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            job_store.STATE_DIR = pathlib.Path(td)
            try:
                past = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
                jid = _make_paused_job(pathlib.Path(td), kind="clarification", expires_at=past)
                with self.assertRaises(runner.OffloadPolicyError) as ctx:
                    jobs.resume_job(jid, user_input="go", caller="cli", is_tty=True)
                self.assertIn("[SESSION_EXPIRED]", str(ctx.exception))
            finally:
                job_store.STATE_DIR = old_state

    def test_anti_self_approval_gate_for_mcp_and_non_tty(self) -> None:
        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            job_store.STATE_DIR = pathlib.Path(td)
            try:
                for kind in ("approval", "auth_login", "captcha"):
                    jid = _make_paused_job(
                        pathlib.Path(td),
                        kind=kind,
                        prompt=f"Complete {kind}",
                        action_url="https://example.com/verify",
                    )
                    # 1. MCP programmatic caller is hard-blocked
                    mcp_res = mcp_server._handle_tool_call(
                        "offload",
                        {"prompt": "I approve", "resume_from_job": jid},
                    )
                    self.assertTrue(mcp_res["isError"], kind)
                    self.assertIn("[HUMAN_APPROVAL_REQUIRED]", mcp_res["content"][0]["text"], kind)

                    # 2. Non-TTY CLI caller is hard-blocked even with confirmed=True
                    with self.assertRaises(runner.OffloadPolicyError) as ctx_notty:
                        jobs.resume_job(jid, confirmed=True, caller="cli", is_tty=False)
                    self.assertIn("[HUMAN_APPROVAL_REQUIRED]", str(ctx_notty.exception), kind)

                    # 3. TTY CLI without --confirmed is hard-blocked
                    with self.assertRaises(runner.OffloadPolicyError) as ctx_noconf:
                        jobs.resume_job(jid, confirmed=False, caller="cli", is_tty=True)
                    self.assertIn("[HUMAN_APPROVAL_REQUIRED]", str(ctx_noconf.exception), kind)

                    # Parent checkpoint must STILL be intact after all rejected attempts
                    parent = job_store.read_job(job_store.job_path(jid))
                    self.assertFalse(parent.get("checkpoint_consumed"), kind)

                    # 4. Human TTY + --confirmed succeeds
                    with mock.patch.object(jobs, "_spawn_worker", return_value=51515):
                        child = jobs.resume_job(jid, confirmed=True, caller="cli", is_tty=True)
                    self.assertEqual(child["parent_job_id"], jid)
            finally:
                job_store.STATE_DIR = old_state

    def test_mcp_clarification_resume_allowed_and_schema_budget_preserved(self) -> None:
        encoded = json.dumps({"tools": mcp_server.TOOLS}, separators=(",", ":"))
        self.assertLess(len(encoded), 3600)
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        self.assertTrue(by_name["offload_job"]["annotations"]["idempotentHint"])
        self.assertIn("resume_from_job", by_name["offload"]["inputSchema"]["properties"])

        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            job_store.STATE_DIR = pathlib.Path(td)
            try:
                jid = _make_paused_job(pathlib.Path(td), kind="clarification", choices=["Option A", "Option B"])
                with mock.patch.object(jobs, "_spawn_worker", return_value=61616):
                    mcp_res = mcp_server._handle_tool_call(
                        "offload",
                        {"prompt": "Option B", "resume_from_job": jid},
                    )
                self.assertFalse(mcp_res["isError"], mcp_res)
                payload = json.loads(mcp_res["content"][0]["text"])
                self.assertEqual(payload["parent_job_id"], jid)
            finally:
                job_store.STATE_DIR = old_state

    def test_cli_resume_command_json_and_errors(self) -> None:
        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            job_store.STATE_DIR = pathlib.Path(td)
            try:
                jid = _make_paused_job(pathlib.Path(td), kind="clarification")
                with mock.patch.object(jobs, "_spawn_worker", return_value=71717), \
                     mock.patch.object(sys, "argv", ["offload.py", "resume", jid, "--input", "Use CSV", "--json"]):
                    out = io.StringIO()
                    with redirect_stdout(out):
                        rc = offload._cli()
                    self.assertEqual(rc, 0)
                    data = json.loads(out.getvalue())
                    self.assertEqual(data["parent_job_id"], jid)

                # Non-existent job returns exit code 2 cleanly
                with mock.patch.object(sys, "argv", ["offload.py", "resume", "ffffffffffff", "--input", "x"]):
                    err = io.StringIO()
                    with redirect_stderr(err):
                        rc2 = offload._cli()
                    self.assertEqual(rc2, 2)
            finally:
                job_store.STATE_DIR = old_state


class TestUiKindAwarePauseCard(unittest.TestCase):
    def test_ui_jobs_api_and_pause_card_html_security(self) -> None:
        old_state = job_store.STATE_DIR
        with tempfile.TemporaryDirectory() as td:
            tpath = pathlib.Path(td)
            job_store.STATE_DIR = tpath
            try:
                future_z = (datetime.now(timezone.utc) + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
                jid = _make_paused_job(
                    tpath,
                    kind="auth_login",
                    prompt="<img src=x onerror=alert(1)> Please login",
                    action_url="https://127.0.0.1:9999/steal",
                    expires_at=future_z,
                )
                srv, token = ui.create_dashboard_server(
                    host="127.0.0.1",
                    port=0,
                    state_dir=tpath,
                    log_dir=tpath,
                    config_dir=tpath,
                )
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                try:
                    # 1. HTML has strict nonce CSP, zero inline on*=, and pause card renderer
                    req = urllib.request.Request(f"http://127.0.0.1:{port}/?token={token}")
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        csp = resp.headers.get("Content-Security-Policy", "")
                        html = resp.read().decode("utf-8")
                    self.assertIn("script-src 'nonce-", csp)
                    self.assertNotRegex(html, r"\son(?:click|change|input|error|load)\s*=")
                    self.assertIn("_buildNeedsInputPauseCard", html)
                    self.assertIn("_isSafeExternalHttpsUrl", html)
                    self.assertIn("pick-pause-choice", html)

                    # Pause card helper must NOT use innerHTML
                    m = re.search(
                        r"function _buildNeedsInputPauseCard[\s\S]*?(?=\nfunction |\n// Delegated)",
                        html,
                    )
                    self.assertIsNotNone(m)
                    self.assertNotIn("innerHTML", m.group(0))

                    # 2. /api/jobs & /api/jobs/<id> sanitize action_url & never leak checkpoint_token
                    for api_path in ("/api/jobs", f"/api/jobs/{jid}"):
                        api_req = urllib.request.Request(
                            f"http://127.0.0.1:{port}{api_path}",
                            headers={"X-Offload-Token": token},
                        )
                        with urllib.request.urlopen(api_req, timeout=5) as resp:
                            body = json.loads(resp.read().decode("utf-8"))
                        item = body[0] if isinstance(body, list) else body
                        self.assertEqual(item["status"], "needs_input")
                        self.assertNotIn("checkpoint_token", item)
                        self.assertIsNone(item["input_request"]["action_url"])
                        self.assertTrue(item["input_request"]["action_url_blocked"])
                finally:
                    srv.shutdown()
                    srv.server_close()
            finally:
                job_store.STATE_DIR = old_state


if __name__ == "__main__":
    unittest.main()
