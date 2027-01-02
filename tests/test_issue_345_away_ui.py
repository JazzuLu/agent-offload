#!/usr/bin/env python3
"""Tests for Issue #345: Authenticated remote approval & POST /api/jobs/<id>/secret on scripts/ui.py."""

from __future__ import annotations

import http.client
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import job_store  # noqa: E402
import jobs  # noqa: E402
import plugin_registry  # noqa: E402
import runner  # noqa: E402
import ui  # noqa: E402
import ui_auth  # noqa: E402
import ui_template  # noqa: E402

from tests.test_issue_344_away_protocol import _install_secret_plugin  # noqa: E402


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict | None = None,
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
        hdrs["Content-Length"] = str(len(raw))
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    text = resp.read().decode("utf-8", errors="replace")
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, resp_hdrs, text


def _make_paused_plugin_job(
    state_dir: pathlib.Path,
    *,
    job_id: str,
    kind: str,
    secret_fields: list[dict] | None = None,
) -> str:
    rec = {
        "job_id": job_id,
        "status": "working",
        "created_at": job_store.now_iso(),
        "created_epoch": 1700000000.0,
        "request": {
            "prompt": "Run plugin task",
            "scene": "research",
            "cwd": str(state_dir),
            "backend": "plugin:official/mock-secret",
            "allow_external": True,
        },
    }
    job_store.write_job(job_store.job_path(job_id), rec)
    ir: dict = {"kind": kind, "prompt": "Provide credentials or approve"}
    if secret_fields is not None:
        ir["secret_fields"] = secret_fields
    job_store.record_needs_input(
        job_id,
        input_request=ir,
        remote_session_id="rs_ui_1",
        checkpoint_token=f"ckpt_{job_id}",
    )
    return job_id


class TestAwayUiControlPlane(unittest.TestCase):
    def test_endpoint_tier_and_template_controls(self) -> None:
        self.assertEqual(ui_auth.resolve_endpoint_tier("POST", "/api/jobs/abc123/secret"), "remote_safe_write")
        self.assertEqual(ui_auth.resolve_endpoint_tier("POST", "/api/jobs/abc123/resume"), "remote_safe_write")
        html = ui_template.render_dashboard_html("tok", csp_nonce="nonce123")
        self.assertIn("submit-job-secret", html)
        self.assertIn("approve-job", html)
        self.assertIn("/secret", html)
        self.assertIn("pause-secret-input", html)

    def test_away_secret_and_approval_endpoints_security_invariants(self) -> None:
        canary_secret = "sk_away_mobile_secret_777888999"
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            cfg_dir = root / "cfg"
            state_dir = root / "state"
            cfg_dir.mkdir()
            state_dir.mkdir()
            _install_secret_plugin(cfg_dir)

            with (
                mock.patch.object(plugin_registry, "default_config_dir", return_value=cfg_dir),
                mock.patch.object(job_store, "STATE_DIR", state_dir),
                mock.patch.object(job_store, "SESSION_DIR", state_dir / "sessions"),
                mock.patch.object(jobs, "_spawn_worker", return_value=(33333, 33333)),
            ):
                sec_id = _make_paused_plugin_job(
                    state_dir,
                    job_id="a10000000001",
                    kind="secret_form",
                    secret_fields=[{"name": "API_KEY", "label": "API Key", "secret": True, "required": True}],
                )
                appr_id = _make_paused_plugin_job(
                    state_dir,
                    job_id="a10000000002",
                    kind="approval",
                )

                # 1. MCP resume STILL hard-blocked on both approval & secret_form
                for jid in (sec_id, appr_id):
                    with self.assertRaises(runner.OffloadPolicyError) as ctx:
                        jobs.resume_job(jid, confirmed=True, caller="mcp")
                    self.assertIn("[HUMAN_APPROVAL_REQUIRED]", str(ctx.exception))

                web_key = "ao_wk_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
                # 2. Server with away_mode=False rejects remote /secret & approval /resume
                srv_off, _ = ui.create_dashboard_server(
                    host="127.0.0.1",
                    port=0,
                    state_dir=state_dir,
                    config_dir=cfg_dir,
                    public_url="https://away.example.test",
                    trust_proxy=True,
                    web_key_env={"AGENT_OFFLOAD_WEB_KEY": web_key},
                    away_mode=False,
                )
                t_off = threading.Thread(target=srv_off.serve_forever, daemon=True)
                t_off.start()
                try:
                    p_off = srv_off.server_address[1]
                    rem_hdrs = {
                        "Host": "away.example.test",
                        "Origin": "https://away.example.test",
                        "X-Forwarded-For": "203.0.113.10",
                        "X-Forwarded-Proto": "https",
                        "Authorization": f"Bearer {web_key}",
                    }
                    st1, _, b1 = _http_req(p_off, "POST", f"/api/jobs/{sec_id}/secret", headers=rem_hdrs, body={"fields": {"API_KEY": canary_secret}})
                    self.assertEqual(st1, 403, b1)
                    self.assertEqual(json.loads(b1)["error"], "away_mode_disabled")
                    st2, _, b2 = _http_req(p_off, "POST", f"/api/jobs/{appr_id}/resume", headers=rem_hdrs, body={"confirmed": True})
                    self.assertEqual(st2, 403, b2)
                    self.assertEqual(json.loads(b2)["error"], "human_approval_cli_only")
                finally:
                    srv_off.shutdown()
                    srv_off.server_close()

                # 3. Server with away_mode=True unlocks authenticated remote /secret & approval /resume
                srv_on, _ = ui.create_dashboard_server(
                    host="127.0.0.1",
                    port=0,
                    state_dir=state_dir,
                    config_dir=cfg_dir,
                    public_url="https://away.example.test",
                    trust_proxy=True,
                    web_key_env={"AGENT_OFFLOAD_WEB_KEY": web_key},
                    away_mode=True,
                )
                t_on = threading.Thread(target=srv_on.serve_forever, daemon=True)
                t_on.start()
                try:
                    p_on = srv_on.server_address[1]
                    rem_hdrs = {
                        "Host": "away.example.test",
                        "Origin": "https://away.example.test",
                        "X-Forwarded-For": "203.0.113.10",
                        "X-Forwarded-Proto": "https",
                        "Authorization": f"Bearer {web_key}",
                    }

                    # GET/HEAD never mutates or burns checkpoint
                    st_get, _, _ = _http_req(p_on, "GET", f"/api/jobs/{sec_id}/secret", headers=rem_hdrs)
                    self.assertIn(st_get, (404, 405))
                    self.assertFalse(job_store.read_job(job_store.job_path(sec_id)).get("checkpoint_consumed"))

                    # Disallowed field rejected
                    st_bad, _, b_bad = _http_req(
                        p_on, "POST", f"/api/jobs/{sec_id}/secret", headers=rem_hdrs, body={"fields": {"EVIL": "1"}}
                    )
                    self.assertEqual(st_bad, 400, b_bad)
                    self.assertEqual(json.loads(b_bad)["error"], "disallowed_field")

                    # secret_form CANNOT be bypassed via 1-tap /resume without /secret
                    st_bypass, _, b_bypass = _http_req(
                        p_on, "POST", f"/api/jobs/{sec_id}/resume", headers=rem_hdrs, body={"confirmed": True}
                    )
                    self.assertEqual(st_bypass, 403, b_bypass)
                    self.assertEqual(json.loads(b_bypass)["error"], "human_approval_cli_only")

                    # clarification with secret_fields CANNOT use /secret to bypass remote privilege lock
                    clar_id = _make_paused_plugin_job(
                        state_dir,
                        job_id="a10000000003",
                        kind="clarification",
                        secret_fields=[{"name": "API_KEY", "label": "API Key", "secret": True, "required": True}],
                    )
                    st_clar_sec, _, b_clar_sec = _http_req(
                        p_on, "POST", f"/api/jobs/{clar_id}/secret", headers=rem_hdrs, body={"fields": {"API_KEY": canary_secret}}
                    )
                    self.assertEqual(st_clar_sec, 400, b_clar_sec)
                    self.assertEqual(json.loads(b_clar_sec)["error"], "secret_form_kind_required")

                    # Valid secret submit (client plugin_id ignored; secret never echoed; auto-resumes!)
                    st_sec, hdrs_sec, b_sec = _http_req(
                        p_on,
                        "POST",
                        f"/api/jobs/{sec_id}/secret",
                        headers=rem_hdrs,
                        body={"plugin_id": "evil/hijack", "fields": {"API_KEY": canary_secret}, "auto_resume": True},
                    )
                    self.assertEqual(st_sec, 200, b_sec)
                    self.assertNotIn(canary_secret, b_sec)
                    self.assertEqual(hdrs_sec.get("cache-control"), "no-store")
                    self.assertEqual(hdrs_sec.get("referrer-policy"), "no-referrer")
                    self.assertEqual(hdrs_sec.get("x-frame-options"), "DENY")
                    parsed_sec = json.loads(b_sec)
                    self.assertTrue(parsed_sec["ok"])
                    self.assertTrue(parsed_sec["resumed"])

                    # Child job executes and completes using credentials.json without leaking canary_secret
                    child_rec = jobs.execute_job(parsed_sec["job_id"])
                    self.assertEqual(child_rec["status"], "completed")
                    self.assertIn("SECRET_AUTH_OK configured=True", child_rec["result"]["text"])

                    # Replay on consumed checkpoint returns 409
                    st_replay, _, _ = _http_req(
                        p_on, "POST", f"/api/jobs/{sec_id}/secret", headers=rem_hdrs, body={"fields": {"API_KEY": canary_secret}}
                    )
                    self.assertEqual(st_replay, 409)

                    # Remote 1-tap approval resume succeeds with confirmed=True
                    st_appr, hdrs_appr, b_appr = _http_req(
                        p_on, "POST", f"/api/jobs/{appr_id}/resume", headers=rem_hdrs, body={"confirmed": True}
                    )
                    self.assertEqual(st_appr, 200, b_appr)
                    self.assertEqual(hdrs_appr.get("x-frame-options"), "DENY")
                    self.assertTrue(json.loads(b_appr)["ok"])
                finally:
                    srv_on.shutdown()
                    srv_on.server_close()


if __name__ == "__main__":
    unittest.main()
