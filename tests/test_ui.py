#!/usr/bin/env python3
"""Unit & loopback HTTP tests for zero-dependency local web dashboard (scripts/ui.py)."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit  # noqa: E402
import budget  # noqa: E402
import offload  # noqa: E402
import ui  # noqa: E402


class LocalWebDashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.state_dir = self.tmp / "state"
        self.log_dir = self.tmp / "logs"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

        # Seed audit, budget, breaker, rounds, and a trace card
        audit_path = audit.resolve_audit_path(self.state_dir)
        ev = audit.build_run_event(
            scene="research",
            access="read",
            backend="pi",
            model="deepseek-v3",
            thinking="medium",
            ok=True,
            partial=False,
            timed_out=False,
            needs_brain_decision=False,
            config_error=False,
            read_only_violation=False,
            circuit_breaker_tripped=False,
            error=None,
            duration_ms=2500,
            turns=2,
            tool_calls=3,
            input_tokens=10_000,
            output_tokens=500,
            cache_read_tokens=6_000,
            cache_write_tokens=0,
            worker_cost_usd=0.01,
            returned_text="compact brief",
            cwd=str(self.tmp),
        )
        audit.append_audit_event(ev, audit_path=audit_path)
        budget.record_spend(
            backend="pi",
            cost_usd=0.05,
            tokens=10_500,
            cwd=str(self.tmp),
            budget_path=budget.resolve_budget_path(self.state_dir),
        )
        (self.state_dir / "breaker.json").write_text('{"failures": 2}', encoding="utf-8")
        (self.state_dir / "rounds.json").write_text('{"review-diff": 2}', encoding="utf-8")
        (self.log_dir / "20261210-trace-research-abc.md").write_text(
            "# Trace\nT1 420ms\nT2 1.2s\nSummary ok\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rejects_non_loopback_host(self) -> None:
        with self.assertRaises(ValueError):
            ui.create_dashboard_server(host="0.0.0.0", port=0)

    def test_loopback_endpoints_csrf_and_trace_safety(self) -> None:
        old_s, old_l = offload.STATE_DIR, offload.LOG_DIR
        offload.STATE_DIR = self.state_dir
        offload.LOG_DIR = self.log_dir
        server, token = ui.create_dashboard_server(
            host="127.0.0.1",
            port=0,
            state_dir=self.state_dir,
            log_dir=self.log_dir,
            cwd=str(self.tmp),
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. HTML dashboard
            with urllib.request.urlopen(f"{base}/") as resp:
                html_text = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn("agent-offload", html_text)
                self.assertIn(token, html_text)

            # 2. Overview JSON contains all 4 views' payloads
            with urllib.request.urlopen(f"{base}/api/overview?window=all") as resp:
                ov = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(ov["stats"]["runs_total"], 1)
                self.assertAlmostEqual(ov["budget"]["daily"]["usd"], 0.05, places=4)
                self.assertEqual(len(ov["events"]), 1)
                self.assertEqual(len(ov["traces"]), 1)
                self.assertIn("antigravity", ov["snippets"])
                self.assertEqual(ov["guardrails"]["breaker"]["failures"], 2)

            # 3. Trace reader works and parses turn bars, rejects traversal
            with urllib.request.urlopen(f"{base}/api/trace?name=20261210-trace-research-abc.md") as resp:
                tr = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(tr["turn_bars"]), 2)
                self.assertEqual(tr["turn_bars"][0]["ms"], 420)
                self.assertEqual(tr["turn_bars"][1]["ms"], 1200)

            with self.assertRaises(urllib.error.HTTPError) as ctx_trav:
                urllib.request.urlopen(f"{base}/api/trace?name=../state/breaker.json")
            self.assertEqual(ctx_trav.exception.code, 404)
            ctx_trav.exception.close()

            # 4. POST without CSRF token rejected (403)
            req_no_csrf = urllib.request.Request(f"{base}/api/reset/breaker", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx_csrf:
                urllib.request.urlopen(req_no_csrf)
            self.assertEqual(ctx_csrf.exception.code, 403)
            ctx_csrf.exception.close()

            # 5. POST with valid CSRF token resets breaker, rounds, and budget
            for target in ("breaker", "rounds", "budget"):
                req = urllib.request.Request(
                    f"{base}/api/reset/{target}",
                    method="POST",
                    headers={"X-Offload-Token": token},
                )
                with urllib.request.urlopen(req) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(res["ok"])
            self.assertFalse((self.state_dir / "breaker.json").exists())
            self.assertFalse((self.state_dir / "rounds.json").exists())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            offload.STATE_DIR, offload.LOG_DIR = old_s, old_l


if __name__ == "__main__":
    unittest.main()
