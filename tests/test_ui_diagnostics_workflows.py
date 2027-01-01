#!/usr/bin/env python3
"""Unit & security tests for v3.0.0 Slice 3 (#310): Live Doctor, Clarification Resume, Plugin Ratings & Update Snooze."""

from __future__ import annotations

import http.client
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from typing import Any
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import job_store  # noqa: E402
import ui  # noqa: E402
import ui_auth  # noqa: E402


def _req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4.0)
    try:
        hdrs = dict(headers or {})
        raw_b: bytes | None = None
        if body is not None:
            raw_b = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
            hdrs["Content-Length"] = str(len(raw_b))
        conn.request(method, path, body=raw_b, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        return int(resp.status), json.loads(raw) if raw else {}
    finally:
        conn.close()


class UiDiagnosticsWorkflowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.jobs_dir = self.state_dir / "jobs"
        self.log_dir = self.root / "logs"
        self.config_dir = self.root / "config"
        for d in (self.state_dir, self.jobs_dir, self.log_dir, self.config_dir):
            d.mkdir(parents=True, exist_ok=True)
        (self.config_dir / "config.json").write_text(
            json.dumps({"update_check": {"mode": "notify"}}, indent=2), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _start(self, **kwargs: Any) -> tuple[Any, str, int]:
        srv, tok = ui.create_dashboard_server(
            port=0,
            state_dir=self.state_dir,
            log_dir=self.log_dir,
            config_dir=self.config_dir,
            public_url="https://ao.example.com",
            trust_proxy=True,
            **kwargs,
        )
        port = int(srv.server_address[1])
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), th.join(timeout=2)))
        return srv, tok, port

    def _remote_hdrs(self, srv: Any) -> dict[str, str]:
        cookie_val, csrf = ui_auth.mint_remote_session(srv._ao_key_mgr.get_key_bytes())
        return {
            "Host": "ao.example.com",
            "Origin": "https://ao.example.com",
            "Cookie": f"{ui_auth.REMOTE_SESSION_COOKIE_NAME}={cookie_val}",
            "X-Offload-Token": csrf,
            "X-Forwarded-For": "203.0.113.11",
        }

    def test_doctor_endpoint_caches_and_redacts_remote_home_paths(self) -> None:
        home = str(pathlib.Path.home())
        calls: list[dict[str, Any]] = []

        def fake_doctor(*, cwd: str | None = None, mcp_self_test: bool = False, timeout: float = 4.0) -> dict[str, Any]:
            calls.append({"cwd": cwd, "mcp": mcp_self_test})
            return {
                "ok": True,
                "config_path": f"{home}/.config/agent-offload/config.json",
                "counts": {"pass": 2, "warn": 0, "fail": 0},
                "checks": [
                    {"id": "python", "name": "Python", "status": "pass", "detail": f"Using {home}/venv/bin/python3", "fix": ""}
                ],
            }

        srv, tok, port = self._start(doctor_fn=fake_doctor)
        loc_hdrs = {"Host": f"127.0.0.1:{port}", "X-Offload-Token": tok}
        rem_hdrs = self._remote_hdrs(srv)

        st1, d1 = _req(port, "GET", "/api/doctor", headers=loc_hdrs)
        self.assertEqual(st1, 200)
        self.assertIn(home, d1["config_path"])
        # Second call within 10s hits cache
        st2, _ = _req(port, "GET", "/api/doctor", headers=loc_hdrs)
        self.assertEqual(st2, 200)
        self.assertEqual(len(calls), 1)

        # Remote call redacts home directory paths AND forces mcp_self_test=False
        st3, d3 = _req(port, "GET", "/api/doctor?mcp=1", headers=rem_hdrs)
        self.assertEqual(st3, 200)
        self.assertNotIn(home, json.dumps(d3))
        self.assertTrue(d3["config_path"].startswith("~/"))

    def test_clarification_resume_blocks_human_approval_and_remote_write_jobs(self) -> None:
        resumed_calls: list[dict[str, Any]] = []

        def fake_resume(job_id: str, **kw: Any) -> dict[str, Any]:
            resumed_calls.append({"job_id": job_id, **kw})
            return {"job_id": "job_child_1", "status": "working", "parent_job_id": job_id}

        def write_mock_job(jid: str, *, kind: str, scene: str, allow_external: bool = False) -> None:
            payload = {
                "job_id": jid,
                "status": "needs_input",
                "checkpoint_token": "tok123",
                "checkpoint_consumed": False,
                "input_request": {"kind": kind, "prompt": "Need input"},
                "request": {
                    "prompt": "do task",
                    "scene": scene,
                    "allow_external": allow_external,
                    "allow_brain": False,
                    "web": False,
                },
            }
            (self.jobs_dir / f"{jid}.json").write_text(json.dumps(payload), encoding="utf-8")

        write_mock_job("a00000000001", kind="clarification", scene="research")
        write_mock_job("a00000000002", kind="clarification", scene="exec")
        write_mock_job("a00000000003", kind="approval", scene="research")
        write_mock_job("a00000000004", kind="captcha", scene="research")

        with mock.patch.object(job_store, "STATE_DIR", self.state_dir):
            srv, tok, port = self._start(resume_job_fn=fake_resume)
            loc_hdrs = {"Host": f"127.0.0.1:{port}", "X-Offload-Token": tok}
            rem_hdrs = self._remote_hdrs(srv)

            # 1) approval & captcha are ALWAYS 403 human_approval_cli_only (even locally!)
            for bad_id in ("a00000000003", "a00000000004"):
                st_a, res_a = _req(
                    port, "POST", f"/api/jobs/{bad_id}/resume", headers=loc_hdrs, body={"user_input": "yes"}
                )
                self.assertEqual(st_a, 403, f"{bad_id}: {res_a}")
                self.assertEqual(res_a["error"], "human_approval_cli_only")

            # 2) Remote clarification resume on write scene (`exec`) is BLOCKED (403 remote_privilege_locked)!
            st_rw, res_rw = _req(
                port, "POST", "/api/jobs/a00000000002/resume", headers=rem_hdrs, body={"user_input": "go ahead"}
            )
            self.assertEqual(st_rw, 403, res_rw)
            self.assertEqual(res_rw["error"], "remote_privilege_locked")

            # 3) Local clarification resume on `exec` succeeds with caller="ui", is_tty=False
            st_lw, res_lw = _req(
                port, "POST", "/api/jobs/a00000000002/resume", headers=loc_hdrs, body={"user_input": "use utf-8"}
            )
            self.assertEqual(st_lw, 200, res_lw)
            self.assertEqual(res_lw["job_id"], "job_child_1")
            self.assertEqual(resumed_calls[-1]["caller"], "ui")
            self.assertFalse(resumed_calls[-1]["is_tty"])

            # 4) Remote clarification resume on read-only `research` job succeeds!
            st_rr, res_rr = _req(
                port, "POST", "/api/jobs/a00000000001/resume", headers=rem_hdrs, body={"user_input": "focus on auth"}
            )
            self.assertEqual(st_rr, 200, res_rr)
            self.assertEqual(res_rr["parent_job_id"], "a00000000001")

    def test_plugins_ratings_and_update_snooze_mode_gate(self) -> None:
        srv, tok, port = self._start()
        loc_hdrs = {"Host": f"127.0.0.1:{port}", "X-Offload-Token": tok}
        rem_hdrs = self._remote_hdrs(srv)

        # 1) /api/plugins includes billing_hint, trust_tier, and validated ratings block
        st_p, pl = _req(port, "GET", "/api/plugins", headers=loc_hdrs)
        self.assertEqual(st_p, 200)
        self.assertTrue(len(pl.get("plugins") or []) > 0)
        for item in pl["plugins"]:
            self.assertIn("ratings", item)
            ref = item["ratings"].get("ratings_ref")
            if ref is not None:
                self.assertTrue(str(ref).startswith("https://github.com/"))

        # 2) Update snooze succeeds remotely in `notify` mode
        st_snz, res_snz = _req(port, "POST", "/api/update/snooze", headers=rem_hdrs, body={"version": "9.9.9"})
        self.assertEqual(st_snz, 200, res_snz)
        self.assertEqual(res_snz["update_check"]["snooze_version"], "9.9.9")

        st_uns, res_uns = _req(port, "POST", "/api/update/snooze", headers=rem_hdrs, body={"clear": True})
        self.assertEqual(st_uns, 200, res_uns)
        self.assertNotIn("snooze_version", res_uns["update_check"])

        # 3) When update_check.mode == "auto", remote snooze is LOCKED (403 remote_privilege_locked)!
        (self.config_dir / "config.json").write_text(
            json.dumps({"update_check": {"mode": "auto"}}, indent=2), encoding="utf-8"
        )
        st_auto_rem, res_auto_rem = _req(
            port, "POST", "/api/update/snooze", headers=rem_hdrs, body={"version": "9.9.9"}
        )
        self.assertEqual(st_auto_rem, 403, res_auto_rem)
        self.assertEqual(res_auto_rem["error"], "remote_privilege_locked")

        # Local snooze still works in auto mode
        st_auto_loc, _ = _req(port, "POST", "/api/update/snooze", headers=loc_hdrs, body={"version": "9.9.9"})
        self.assertEqual(st_auto_loc, 200)


if __name__ == "__main__":
    unittest.main()
