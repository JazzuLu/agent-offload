#!/usr/bin/env python3
"""Tests for Issue #344: Additive Protocol 2.0 secret_form, plugin/configure_auth, private writes & away_notify."""

from __future__ import annotations

import http.server
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import away_notify  # noqa: E402
import job_store  # noqa: E402
import jobs  # noqa: E402
import platform_io  # noqa: E402
import plugin_dispatch  # noqa: E402
import plugin_registry  # noqa: E402
import plugin_rpc  # noqa: E402
import runner  # noqa: E402


_SECRET_PLUGIN_CODE = """#!/usr/bin/env python3
import json, os, pathlib, sys

for stream, repl in ((sys.stdout, True), (sys.stderr, True), (sys.stdin, False)):
    try:
        if repl:
            stream.reconfigure(encoding="utf-8", errors="replace")
        else:
            stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

data_dir = pathlib.Path(os.environ.get("AO_PLUGIN_DATA_DIR") or ".")
cred_file = data_dir / "credentials.json"

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    rid = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}
    if method == "plugin/handshake":
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "protocol_version": "2.0",
            "plugin_id": "official/mock-secret",
            "plugin_version": "0.1.0",
            "auth_status": "authenticated" if cred_file.is_file() else "needs_login",
            "capabilities": ["web_research", "needs_input_resume"],
        }})
    elif method == "plugin/configure_auth":
        fields = params.get("fields") or {}
        if not isinstance(fields, dict) or not fields.get("API_KEY"):
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Missing API_KEY"}})
            continue
        data_dir.mkdir(parents=True, exist_ok=True)
        cred_file.write_text(json.dumps({"API_KEY": str(fields["API_KEY"])}), encoding="utf-8")
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "ok": True,
            "configured_keys": ["API_KEY"],
            "message": "Credentials saved.",
        }})
    elif method in ("plugin/dispatch", "plugin/resume"):
        if not cred_file.is_file():
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "status": "needs_input",
                "remote_session_id": "rs_sec_1",
                "checkpoint_token": "ckpt_sec_1",
                "input_request": {
                    "kind": "secret_form",
                    "prompt": "Enter API_KEY for mock-secret",
                    "secret_fields": [
                        {"name": "API_KEY", "label": "API Key", "secret": True, "required": True, "hint": "Starts with sk_"}
                    ],
                },
            }})
        else:
            creds = json.loads(cred_file.read_text(encoding="utf-8"))
            has_key = bool(creds.get("API_KEY"))
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "status": "completed",
                "remote_session_id": "rs_sec_1",
                "brief_markdown": f"SECRET_AUTH_OK configured={has_key}",
            }})
    else:
        send({"jsonrpc": "2.0", "id": rid, "result": {"cancelled": True}})
"""


def _install_secret_plugin(config_dir: pathlib.Path) -> pathlib.Path:
    pid = "official/mock-secret"
    install_dir = config_dir / "plugins" / pid.replace("/", "~")
    install_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "api_version": "2.0",
        "id": pid,
        "version": "0.1.0",
        "license": "MIT",
        "kind": "connector",
        "subtype": "personal-agent",
        "name": {"en": "Mock Secret", "zh": "Mock Secret"},
        "summary": {"en": "Mock secret_form plugin", "zh": "Mock secret_form 插件"},
        "provides": ["connector.personal_agent"],
        "capabilities": ["web_research", "needs_input_resume"],
        "compatibility": {
            "min_ao_version": "2.1.0",
            "os": ["macos", "linux", "windows"],
            "runtimes": [{"name": "python3", "min_version": "3.10.0"}],
        },
        "trust_tier": "external",
        "billing_hint": "free-quota",
        "trust": {
            "integration_mode": "local-authorized-bridge",
            "quota_isolation": "independent_consumer",
            "writes_workspace": False,
            "permissions": {
                "network": ["api.example.test"],
                "env": ["API_KEY"],
                "filesystem": ["plugin_data_dir_only"],
            },
        },
        "transport": {
            "type": "stdio-rpc",
            "protocol_version": "2.0",
            "command": ["python3", "server.py"],
        },
    }
    (install_dir / "ao-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (install_dir / "server.py").write_text(_SECRET_PLUGIN_CODE, encoding="utf-8")
    tree_sha = plugin_registry.compute_tree_sha256(install_dir)
    lock = {
        "schema_version": 1,
        "plugins": {
            pid: {
                "id": pid,
                "kind": "connector",
                "version": "0.1.0",
                "install_path": str(install_dir),
                "tree_sha256": tree_sha,
                "transport_type": "stdio-rpc",
            }
        },
    }
    (config_dir / "plugins-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    return install_dir


class TestSecretFormAndConfigureAuth(unittest.TestCase):
    def test_secret_form_normalization_and_protocol_version(self) -> None:
        self.assertEqual(plugin_rpc.PROTOCOL_VERSION, "2.0")
        self.assertIn("secret_form", job_store.INPUT_REQUEST_KINDS)
        self.assertIn("secret_form", job_store.HUMAN_APPROVAL_KINDS)

        # Missing secret_fields fails closed
        self.assertIsNone(job_store.normalize_input_request({"kind": "secret_form", "prompt": "Enter key"}))
        # Invalid field name filtered -> empty -> fails closed
        self.assertIsNone(
            job_store.normalize_input_request(
                {"kind": "secret_form", "prompt": "Enter key", "secret_fields": [{"name": "bad-name!"}]}
            )
        )
        # Valid fields normalized cleanly
        norm = job_store.normalize_input_request(
            {
                "kind": "secret_form",
                "prompt": "Enter Muse Link creds",
                "secret_fields": [
                    {"name": "MUSE_NODE_ID", "label": "Node ID", "secret": False, "required": True},
                    {"name": "MUSE_SDK_TOKEN", "label": "SDK Token", "secret": True, "hint": "mgst_..."},
                ],
            }
        )
        self.assertIsNotNone(norm)
        assert norm is not None
        self.assertEqual(len(norm["secret_fields"]), 2)
        self.assertFalse(norm["secret_fields"][0]["secret"])
        self.assertTrue(norm["secret_fields"][1]["secret"])

    def test_configure_auth_zero_secret_persistence_and_e2e_resume(self) -> None:
        canary_secret = "sk_super_secret_canary_987654321"
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            cfg_dir = root / "cfg"
            state_dir = root / "state"
            work_dir = root / "work"
            cfg_dir.mkdir()
            state_dir.mkdir()
            work_dir.mkdir()
            _install_secret_plugin(cfg_dir)

            with (
                mock.patch.object(plugin_registry, "default_config_dir", return_value=cfg_dir),
                mock.patch.object(job_store, "STATE_DIR", state_dir),
                mock.patch.object(job_store, "SESSION_DIR", state_dir / "sessions"),
                mock.patch.object(jobs, "_spawn_worker", return_value=(22222, 22222)),
            ):
                # 1. Start job -> pauses in secret_form needs_input
                started = jobs.start_job(
                    "Fetch summary",
                    scene="research",
                    cwd=str(work_dir),
                    backend="plugin:official/mock-secret",
                    allow_external=True,
                )
                parent_id = started["job_id"]
                parent_rec = jobs.execute_job(parent_id)
                self.assertEqual(parent_rec["status"], "needs_input")
                self.assertEqual(parent_rec["input_request"]["kind"], "secret_form")

                # 2. MCP resume must stay hard-blocked on secret_form
                with self.assertRaises(runner.OffloadPolicyError) as mcp_ctx:
                    jobs.resume_job(parent_id, confirmed=True, caller="mcp")
                self.assertIn("[HUMAN_APPROVAL_REQUIRED]", str(mcp_ctx.exception))

                # 3. Disallowed field rejected
                with self.assertRaises(ValueError):
                    plugin_dispatch.configure_plugin_auth(
                        "plugin:official/mock-secret",
                        fields={"UNDECLARED": "x"},
                        allowed_fields=["API_KEY"],
                        config_dir=cfg_dir,
                        state_dir=state_dir,
                    )

                # 4. Configure auth via stdin pipe
                cfg_res = plugin_dispatch.configure_plugin_auth(
                    "plugin:official/mock-secret",
                    fields={"API_KEY": canary_secret},
                    checkpoint_token=parent_rec["checkpoint_token"],
                    allowed_fields=["API_KEY"],
                    config_dir=cfg_dir,
                    state_dir=state_dir,
                )
                self.assertTrue(cfg_res["ok"])
                self.assertEqual(cfg_res["configured_keys"], ["API_KEY"])

                # 5. Resume parent (even if user passed accidental --input secret) -> dropped on secret_form!
                child_info = jobs.resume_job(
                    parent_id, user_input=canary_secret, confirmed=True, caller="cli", is_tty=True
                )
                child_rec = jobs.execute_job(child_info["job_id"])
                self.assertEqual(child_rec["status"], "completed")
                self.assertIn("SECRET_AUTH_OK configured=True", child_rec["result"]["text"])
                self.assertEqual((child_rec.get("request") or {}).get("resume_payload", {}).get("user_input"), "")

                # 6. Verify canary_secret NEVER appears in job JSON, audit, logs, or os.environ
                self.assertNotIn(canary_secret, json.dumps(dict(os.environ)))
                for p in state_dir.rglob("*"):
                    if p.is_file() and p.name != "credentials.json":
                        content = p.read_text(encoding="utf-8", errors="replace")
                        self.assertNotIn(canary_secret, content, f"Secret leaked into {p}")


class TestPlatformIoPrivateWrites(unittest.TestCase):
    def test_write_private_text_posix_and_windows_acl_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = pathlib.Path(td) / "secret.json"
            # Retry on transient PermissionError
            real_replace = os.replace
            calls = {"n": 0}

            def _flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("simulated AV lock")
                return real_replace(src, dst)

            with mock.patch("os.replace", side_effect=_flaky_replace):
                platform_io.write_private_text(target, '{"ok": true}\n')
            self.assertEqual(calls["n"], 3)
            self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}\n')
            if not platform_io.is_windows():
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

            # Simulated Windows icacls path & fail_closed
            fake_ok = mock.Mock(returncode=0)
            fake_fail = mock.Mock(returncode=1)
            with (
                mock.patch.object(platform_io, "is_windows", return_value=True),
                mock.patch("shutil.which", return_value="C:\\Windows\\System32\\icacls.exe"),
                mock.patch.dict(os.environ, {"USERNAME": "alice", "USERDOMAIN": "DEV"}, clear=False),
                mock.patch("subprocess.run", return_value=fake_ok) as run_mock,
            ):
                self.assertTrue(platform_io.restrict_file_permissions(target, fail_closed=True))
                argv = run_mock.call_args[0][0]
                self.assertIn("/inheritance:r", argv)
                self.assertIn("DEV\\alice:(F)", argv)

            with (
                mock.patch.object(platform_io, "is_windows", return_value=True),
                mock.patch("shutil.which", return_value="C:\\Windows\\System32\\icacls.exe"),
                mock.patch.dict(os.environ, {"USERNAME": "alice", "USERDOMAIN": "DEV"}, clear=False),
                mock.patch("subprocess.run", return_value=fake_fail),
            ):
                with self.assertRaises(PermissionError):
                    platform_io.restrict_file_permissions(target, fail_closed=True)


class TestAwayNotify(unittest.TestCase):
    def test_ssrf_validation_and_secret_free_delivery(self) -> None:
        for bad in (
            "http://example.com/hook",
            "https://169.254.169.254/latest",
            "https://192.168.1.10/hook",
            "https://user:pass@hooks.example.com/a",
            "https://localhost/hook",
        ):
            with self.assertRaises(ValueError, msg=bad):
                away_notify.validate_notify_webhook_url(bad)

        received: list[tuple[str, dict]] = []

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "https://evil.example/")
                    self.end_headers()
                    return
                ln = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(ln).decode("utf-8"))
                received.append((self.headers.get("Authorization") or "", body))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            fake_job = {
                "job_id": "abc123def456",
                "status": "needs_input",
                "checkpoint_token": "SECRET_CKPT_NEVER_SEND",
                "request": {"prompt": "TOP_SECRET_PROMPT", "scene": "research", "backend": "plugin:official/muse"},
                "input_request": {"kind": "approval", "prompt": "Approve?"},
            }
            # Redirect refused
            r_redir = away_notify.notify_job_event(
                "needs_input", fake_job, webhook_url=f"http://127.0.0.1:{port}/redirect"
            )
            self.assertFalse(r_redir["sent"])

            # DNS resolution failure fails closed
            with mock.patch("socket.getaddrinfo", side_effect=OSError("dns failed")):
                r_dns = away_notify.notify_job_event(
                    "needs_input", fake_job, webhook_url="https://hooks.example.invalid/notify"
                )
                self.assertFalse(r_dns["sent"])
                self.assertEqual(r_dns["reason"], "blocked")

            # Normal delivery succeeds & omits checkpoint_token / raw request
            r_ok = away_notify.notify_job_event(
                "needs_input", fake_job, webhook_url=f"http://127.0.0.1:{port}/hook", webhook_token="tok_xyz"
            )
            self.assertTrue(r_ok["sent"])
            self.assertEqual(len(received), 1)
            auth_hdr, payload = received[0]
            self.assertEqual(auth_hdr, "Bearer tok_xyz")
            blob = json.dumps(payload)
            self.assertNotIn("SECRET_CKPT_NEVER_SEND", blob)
            self.assertNotIn("TOP_SECRET_PROMPT", blob)
            self.assertEqual(payload["event"], "needs_input")
            self.assertEqual(payload["job_id"], "abc123def456")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
