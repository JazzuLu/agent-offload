#!/usr/bin/env python3
"""Unit & security tests for v3.0.0 Slice 2 (#309): Full Configuration Workbench & Playground A/B."""

from __future__ import annotations

import http.client
import json
import pathlib
import sys
import tempfile
import threading
import time
import types
import unittest
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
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


class UiWorkbenchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.log_dir = self.root / "logs"
        self.config_dir = self.root / "config"
        self.ws_dir = self.root / "my-workspace"
        for d in (self.state_dir, self.log_dir, self.config_dir, self.ws_dir):
            d.mkdir(parents=True, exist_ok=True)
        cfg = {
            "role_pool": {
                "fast": ["api:gpt-4.1-mini", "opencode:alibaba-cn/kimi-k2.7-code"],
                "worker": ["pi:magpie/group/worker"],
            },
            "backends": {
                "api": {
                    "provider": "openai",
                    "api_key_env": "OPENAI_API_KEY",
                    "fast_model": "gpt-4.1-mini",
                    "billing": "api",
                },
                "opencode": {"worker_model": "alibaba-cn/kimi-k2.7-code", "billing": "subscription"},
            },
        }
        (self.config_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _start(self, **kwargs: Any) -> tuple[Any, str, int]:
        srv, tok = ui.create_dashboard_server(
            port=0,
            state_dir=self.state_dir,
            log_dir=self.log_dir,
            config_dir=self.config_dir,
            policy_path=self.config_dir / "guard_policy.json",
            **kwargs,
        )
        port = int(srv.server_address[1])
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), th.join(timeout=2)))
        return srv, tok, port

    def test_workbench_backends_policy_guardrails_and_ro_tiers(self) -> None:
        _srv, tok, port = self._start()
        loc_hdrs = {"Host": f"127.0.0.1:{port}", "X-Offload-Token": tok}

        # 1) Overview includes 6-tier ro_guard_tier on every backend
        st_ov, ov = _req(port, "GET", "/api/overview", headers=loc_hdrs)
        self.assertEqual(st_ov, 200)
        for b in ov.get("backends") or []:
            self.assertEqual(b.get("ro_guard_tier"), backends.READ_ONLY_GUARD_TIERS.get(b["name"], "post_run_audit"))

        # 2) GET /api/config/workbench returns sanitized state (and never leaks ACP command paths)
        st_wb, wb = _req(port, "GET", "/api/config/workbench", headers=loc_hdrs)
        self.assertEqual(st_wb, 200)
        self.assertTrue(wb["ok"])
        self.assertTrue(wb["backends_config"]["custom"]["cli_only_edit"])
        self.assertEqual(wb["backends_config"]["api"]["provider"], "openai")
        for ag in wb["backends_config"]["acp"]["agents"]:
            self.assertNotIn("command", ag)

        # 3) Backends config: custom is 403 cli_only_mutation even locally!
        st_c, res_c = _req(port, "POST", "/api/backends/config", headers=loc_hdrs, body={"backend": "custom", "cmd": "id"})
        self.assertEqual(st_c, 403)
        self.assertEqual(res_c["error"], "cli_only_mutation")

        # 4) Backends API: rejects raw api_key, flagship model, bad env var name, and ?key= base_url
        for bad_body in (
            {"backend": "api", "provider": "openai", "api_key": "sk-secret123456"},
            {"backend": "api", "provider": "openai", "worker_model": "claude-opus-4-6"},
            {"backend": "api", "provider": "openai", "api_key_env": "sk-not-an-env"},
            {"backend": "api", "provider": "openai", "base_url": "https://api.example.com/v1?key=leak"},
        ):
            st_b, _ = _req(port, "POST", "/api/backends/config", headers=loc_hdrs, body=bad_body)
            self.assertEqual(st_b, 400, bad_body)

        # Valid API config saves cleanly
        st_ok, res_ok = _req(
            port,
            "POST",
            "/api/backends/config",
            headers=loc_hdrs,
            body={
                "backend": "api",
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "api_key_env": "MY_CUSTOM_OPENAI_KEY",
                "worker_model": "gpt-4.1-mini",
                "fast_model": "gpt-4.1-nano",
                "billing": "api",
            },
        )
        self.assertEqual(st_ok, 200, res_ok)
        self.assertEqual(res_ok["config"]["api_key_env"], "MY_CUSTOM_OPENAI_KEY")

        # 5) Guard Policy: update default, add existing workspace, reject missing dir, clear workspace, refuse clearing default
        st_dp, res_dp = _req(
            port,
            "POST",
            "/api/policy/update",
            headers=loc_hdrs,
            body={
                "scope": "default",
                "profile": "prose",
                "dispatch_mode": "hybrid",
                "allow_frontier_subagent": True,
                "exempt_read_globs": ["docs/**/*.md"],
                "exempt_edit_globs": ["content/*.md"],
            },
        )
        self.assertEqual(st_dp, 200, res_dp)
        self.assertEqual(res_dp["rule"]["profile"], "prose")

        st_bad_ws, _ = _req(
            port,
            "POST",
            "/api/policy/update",
            headers=loc_hdrs,
            body={"scope": "workspace", "workspace_path": str(self.root / "nonexistent-dir"), "profile": "balanced"},
        )
        self.assertEqual(st_bad_ws, 400)

        st_ws, res_ws = _req(
            port,
            "POST",
            "/api/policy/update",
            headers=loc_hdrs,
            body={"scope": "workspace", "workspace_path": str(self.ws_dir), "profile": "balanced"},
        )
        self.assertEqual(st_ws, 200, res_ws)

        st_clr_def, _ = _req(port, "POST", "/api/policy/clear", headers=loc_hdrs, body={"workspace_path": "default"})
        self.assertEqual(st_clr_def, 400)

        st_clr_ws, res_clr = _req(
            port, "POST", "/api/policy/clear", headers=loc_hdrs, body={"workspace_path": str(self.ws_dir)}
        )
        self.assertEqual(st_clr_ws, 200, res_clr)
        self.assertTrue(res_clr["removed"])

        # 6) Guardrails config: stall_guard + fallback cooldowns + budget caps
        st_gbad, _ = _req(
            port,
            "POST",
            "/api/guardrails/config",
            headers=loc_hdrs,
            body={"stall_guard": {"repeat_fail_threshold": 99}},
        )
        self.assertEqual(st_gbad, 400)

        st_gok, res_gok = _req(
            port,
            "POST",
            "/api/guardrails/config",
            headers=loc_hdrs,
            body={
                "stall_guard": {"repeat_fail_threshold": 2, "zero_progress_threshold": 5},
                "fallback": {"outage_cooldown_sec": 90, "rate_limit_cooldown_sec": 20},
                "budget": {"daily_usd": 5.5, "session_usd": 1.25, "warn_ratio": 0.75},
            },
        )
        self.assertEqual(st_gok, 200, res_gok)
        self.assertEqual(res_gok["guardrails_config"]["stall_guard"]["repeat_fail_threshold"], 2)
        self.assertEqual(res_gok["guardrails_config"]["budget"]["daily_usd"], 5.5)

    def test_playground_ab_isolation_remote_toolless_gate_and_concurrency_cap(self) -> None:
        captured: list[dict[str, Any]] = []
        hold_ev = threading.Event()
        started_ev = threading.Event()

        def fake_runner(prompt: str, **kw: Any) -> Any:
            captured.append({"prompt": prompt, **kw})
            if prompt == "HOLD":
                started_ev.set()
                hold_ev.wait(timeout=3.0)
            return types.SimpleNamespace(
                ok=True,
                model=kw.get("model"),
                duration_ms=42,
                input_tokens=15,
                output_tokens=20,
                cost_usd=0.0001,
                text=f"echo:{kw.get('backend')}:{prompt}",
                error="",
            )

        srv, tok, port = self._start(
            public_url="https://ao.example.com",
            trust_proxy=True,
            playground_runner_fn=fake_runner,
        )
        key_bytes = srv._ao_key_mgr.get_key_bytes()
        loc_hdrs = {"Host": f"127.0.0.1:{port}", "X-Offload-Token": tok}

        # 1) Local A/B compare runs in isolated empty temp dir with scene="fast", allow_brain=False, web=False
        st_ab, res_ab = _req(
            port,
            "POST",
            "/api/playground/run",
            headers=loc_hdrs,
            body={"targets": ["api:gpt-4.1-mini", "opencode:alibaba-cn/kimi-k2.7-code"], "prompt": "hello"},
        )
        self.assertEqual(st_ab, 200, res_ab)
        self.assertEqual(len(res_ab["results"]), 2)
        for call in captured:
            self.assertEqual(call["scene"], "fast")
            self.assertFalse(call["allow_brain"])
            self.assertFalse(call["web"])
            self.assertFalse(call["allow_external"])
            self.assertNotEqual(str(call["cwd"]), str(ROOT))

        # 2) Unbound target rejected fail-closed
        st_unb, _ = _req(
            port,
            "POST",
            "/api/playground/run",
            headers=loc_hdrs,
            body={"targets": ["api:unbound-model"], "prompt": "hi"},
        )
        self.assertEqual(st_unb, 400)

        # 3) Remote Playground: strictly pure-HTTP `api` allowed; CLI backends (`opencode`, `pi`) blocked with 403!
        cookie_val, csrf = ui_auth.mint_remote_session(key_bytes)
        rem_hdrs = {
            "Host": "ao.example.com",
            "Origin": "https://ao.example.com",
            "Cookie": f"{ui_auth.REMOTE_SESSION_COOKIE_NAME}={cookie_val}",
            "X-Offload-Token": csrf,
            "X-Forwarded-For": "203.0.113.9",
        }
        st_rok, res_rok = _req(
            port,
            "POST",
            "/api/playground/run",
            headers=rem_hdrs,
            body={"targets": ["api:gpt-4.1-mini"], "prompt": "remote ok"},
        )
        self.assertEqual(st_rok, 200, res_rok)

        for cli_target in ("opencode:alibaba-cn/kimi-k2.7-code", "pi:magpie/group/worker"):
            st_rblk, res_rblk = _req(
                port,
                "POST",
                "/api/playground/run",
                headers=rem_hdrs,
                body={"targets": [cli_target], "prompt": "remote blocked"},
            )
            self.assertEqual(st_rblk, 403, f"{cli_target}: {res_rblk}")
            self.assertEqual(res_rblk["error"], "remote_privilege_locked")

        # 4) Remote L1 endpoints for workbench are all locked (403 remote_privilege_locked)
        for ep, payload in (
            ("/api/backends/config", {"backend": "api", "provider": "openai"}),
            ("/api/policy/update", {"scope": "default", "profile": "balanced"}),
            ("/api/policy/clear", {"workspace_path": str(self.ws_dir)}),
            ("/api/guardrails/config", {"stall_guard": {"repeat_fail_threshold": 3}}),
        ):
            st_l, res_l = _req(port, "POST", ep, headers=rem_hdrs, body=payload)
            self.assertEqual(st_l, 403, ep)
            self.assertEqual(res_l["error"], "remote_privilege_locked", ep)

        # 5) Concurrency semaphore returns 429 playground_busy when 2 runs are in flight
        threads = [
            threading.Thread(
                target=lambda: _req(
                    port,
                    "POST",
                    "/api/playground/run",
                    headers=loc_hdrs,
                    body={"targets": ["api:gpt-4.1-mini"], "prompt": "HOLD"},
                ),
                daemon=True,
            )
            for _ in range(2)
        ]
        for t in threads:
            t.start()
        self.assertTrue(started_ev.wait(timeout=2.0))
        time.sleep(0.1)
        st_busy, res_busy = _req(
            port,
            "POST",
            "/api/playground/run",
            headers=loc_hdrs,
            body={"targets": ["api:gpt-4.1-mini"], "prompt": "third"},
        )
        hold_ev.set()
        for t in threads:
            t.join(timeout=3.0)
        self.assertEqual(st_busy, 429, res_busy)
        self.assertEqual(res_busy["error"], "playground_busy")


if __name__ == "__main__":
    unittest.main()
