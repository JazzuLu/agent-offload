#!/usr/bin/env python3
"""Unit & integration tests for v2.13.0 deterministic hot path, 4-channel SLOs & Diagnose & Fix (#296)."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit  # noqa: E402
import catalog  # noqa: E402
import role_pool  # noqa: E402
import routing_health  # noqa: E402
import routing_scores  # noqa: E402
import routing_slos  # noqa: E402
import ui  # noqa: E402
import ui_control  # noqa: E402
import ui_snapshot  # noqa: E402


class TestRoutingV3SloArchitecture(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._td.name)
        self.state_dir = self.tmp / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir = self.tmp / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.config_dir = self.tmp / "cfg"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.config_dir / "config.json"

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_lossless_target_key_prevents_kimi_version_collision(self) -> None:
        tk_new = routing_scores.make_target_key("opencode", "alibaba-cn/kimi-k2.7-code")
        tk_old = routing_scores.make_target_key("opencode", "kimi-k2")
        self.assertEqual(tk_new, "ext:opencode/kimi-k2.7-code")
        self.assertEqual(tk_old, "ext:opencode/kimi-k2")
        self.assertNotEqual(tk_new, tk_old)
        # Pricing/tier lookup still resolves moonshot worker_strong
        info = catalog.lookup_model("alibaba-cn/kimi-k2.7-code")
        self.assertTrue(info["known"])
        self.assertEqual(info["family"], "moonshot")
        self.assertEqual(info["tier"], "worker_strong")

    def test_reset_scores_per_bucket_and_preserves_flagship_leak_breaker(self) -> None:
        tk = routing_scores.make_target_key("pi", "deepseek-v3")
        routing_scores.record_run_outcome(
            {"outcome": "ok", "ok": True, "turns": 2},
            target_key=tk,
            scene="research",
            state_dir=self.state_dir,
        )
        routing_scores.record_run_outcome(
            {"outcome": "ok", "ok": True, "turns": 2},
            target_key=tk,
            scene="exec",
            state_dir=self.state_dir,
        )
        routing_scores.record_run_outcome(
            {"outcome": "blocked", "flagship_leak_detected": True, "backend": "pi"},
            target_key=tk,
            scene="exec",
            base_url="http://127.0.0.1:4321",
            state_dir=self.state_dir,
        )
        # Bucket-scoped reset removes only exec, keeps research & leak breaker
        res = routing_scores.reset_scores(tk, bucket="exec", preserve_leak_breaker=True, state_dir=self.state_dir)
        self.assertTrue(res["ok"])
        self.assertEqual(res["removed"], 1)
        rows = routing_scores.list_scores(state_dir=self.state_dir)
        self.assertEqual([r["bucket"] for r in rows], ["research"])
        blocked, _ = routing_scores.is_flagship_leak_blocked(
            tk, backend="pi", base_url="http://127.0.0.1:4321", state_dir=self.state_dir
        )
        self.assertTrue(blocked)

        # Full target reset with preserve_leak_breaker=True MUST still keep leak breaker active
        routing_scores.reset_scores(tk, preserve_leak_breaker=True, state_dir=self.state_dir)
        blocked_after, _ = routing_scores.is_flagship_leak_blocked(
            tk, backend="pi", base_url="http://127.0.0.1:4321", state_dir=self.state_dir
        )
        self.assertTrue(blocked_after)

    def test_routing_pins_prepend_and_route_group_never_auto_demoted(self) -> None:
        cfg = {
            "route_groups": {
                "pi-worker": {
                    "backend": "pi",
                    "model": "magpie/group/worker",
                    "capability_band": "exec",
                    "handles_failover": True,
                    "min_timeout_sec": 300,
                }
            },
            "role_pool": {
                "worker": ["group:pi-worker", "grok:grok-4.7-build-fast"],
            },
            "fallback": {"quality_demotion": "auto_same_tier"},
        }
        pool = role_pool.get_role_pool("worker", cfg)
        self.assertEqual(pool[0]["min_timeout_sec"], 300)

        # Even if group:pi/pi-worker has degraded legacy score, AO MUST NEVER auto-demote a route_group
        tk_grp = role_pool.candidate_target_key(pool[0])
        for _ in range(6):
            routing_scores.record_run_outcome(
                {"outcome": "timeout", "timed_out": True, "turns": 5, "ok": False},
                target_key=tk_grp,
                scene="exec",
                state_dir=self.state_dir,
            )
        cands, _, dem_tag = role_pool.select_fallback_candidates(
            pool, scene="exec", state_dir=self.state_dir, user_config=cfg
        )
        self.assertEqual(cands[0]["target_key"], tk_grp)
        self.assertEqual(dem_tag, "")

        # Explicit routing_pins.exec prepends grok ahead of group:pi-worker while retaining group as backup (no SPOF!)
        cfg["routing_pins"] = {"exec": "grok:grok-4.7-build-fast"}
        cands_pinned, _, _ = role_pool.select_fallback_candidates(
            pool, scene="exec", state_dir=self.state_dir, user_config=cfg
        )
        self.assertEqual(cands_pinned[0]["backend"], "grok")
        self.assertEqual(len(cands_pinned), 2)
        self.assertEqual(cands_pinned[1]["target_key"], tk_grp)

    def test_four_channel_slo_rotation_backfill_and_watermark_reset(self) -> None:
        now_ts = time.time()
        cfg = {
            "route_groups": {
                "pi-worker": {
                    "backend": "pi",
                    "model": "magpie/group/worker",
                    "capability_band": "exec",
                    "handles_failover": True,
                }
            },
            "role_pool": {
                "worker": ["group:pi-worker", "grok:grok-4.7-build-fast"],
                "review_pool": ["grok:grok-4.7-build-fast", "group:pi-worker"],
                "fast": ["grok:grok-4.7-build-fast"],
            },
        }
        apath = audit.resolve_audit_path(self.state_dir)
        rotated = apath.with_name(f"{apath.name}.1")
        # Write 3 older timeouts into rotated audit.jsonl.1 and 3 newer runs into audit.jsonl
        old_evts = [
            {
                "event": "run",
                "ts": now_ts - 600 + i * 10,
                "scene": "exec",
                "backend": "pi",
                "model": "magpie/group/worker",
                "group_id": "pi-worker",
                "resolved_model": "grok/grok-4.7@500k:high",
                "outcome": "timeout",
                "timed_out": True,
                "turns": 6,
                "duration_ms": 150000,
                "ok": False,
            }
            for i in range(3)
        ]
        new_evts = [
            {
                "event": "run",
                "ts": now_ts - 120 + i * 10,
                "scene": "exec",
                "backend": "pi",
                "model": "magpie/group/worker",
                "group_id": "pi-worker",
                "resolved_model": "deepseek-v4.1-flash",
                "outcome": "ok",
                "turns": 4,
                "duration_ms": 42000,
                "ok": True,
            }
            for i in range(2)
        ] + [
            # Backup timeout in review-diff must NOT escalate Overview verdict
            {
                "event": "run",
                "ts": now_ts - 50,
                "scene": "review-diff",
                "backend": "pi",
                "model": "magpie/group/worker",
                "group_id": "pi-worker",
                "outcome": "timeout",
                "timed_out": True,
                "turns": 5,
                "duration_ms": 150000,
                "ok": False,
            }
            for _ in range(5)
        ]
        rotated.write_text("\n".join(json.dumps(e) for e in old_evts) + "\n", encoding="utf-8")
        apath.write_text("\n".join(json.dumps(e) for e in new_evts) + "\n", encoding="utf-8")

        rows = routing_slos.compute_slo_rows(user_config=cfg, state_dir=self.state_dir, now=now_ts)
        exec_row = next(r for r in rows if r["target_key"] == "group:pi/pi-worker" and r["scene"] == "exec")
        self.assertEqual(exec_row["runs"], 5)  # 3 from .1 backfill + 2 from audit.jsonl
        self.assertEqual(exec_row["status"], "timeout_starved")
        self.assertEqual(exec_row["contract_fit"], "unschedulable_for_mcp_sync")
        self.assertEqual(exec_row["defects"], 0)  # active timeouts are NOT integrity defects!
        self.assertGreaterEqual(len(exec_row["resolved_models"]), 2)

        # Overview verdict must ONLY alert on exec (primary), NOT review-diff (backup!)
        pools = {r: role_pool.get_role_pool(r, cfg) for r in role_pool.ROLE_NAMES}
        verdict = ui_snapshot.compute_overview_verdict(
            stats={"runs_total": 10, "guardrail_catches": {"x": 5}},
            budget_summary={"daily": {"usd": 0.1}, "limits": {}},
            jobs_list=[],
            backends_list=[{"name": "pi", "status": "ready"}, {"name": "grok", "status": "ready"}],
            pools=pools,
            scores_rows=[],
            fallback_warnings=[{"code": "route_group_cache_sticky", "message": "cache_sticky=unknown"}],
            slo_rows=rows,
            user_config=cfg,
            optimize_plan={"recommended_count": 1},
        )
        self.assertEqual(verdict["status"], "attention")  # Amber, NOT panic red!
        self.assertEqual(verdict["model_alert_count"], 1)
        self.assertEqual(verdict["issues"][0]["kind"], "timeout_starved")
        self.assertEqual(verdict["issues"][0]["scene"], "exec")

        # Non-destructive watermark reset clears the diagnostic window while leaving audit.jsonl intact
        routing_health.set_reset_watermark("group:pi/pi-worker", scene="exec", state_dir=self.state_dir, now=now_ts + 1)
        rows_after = routing_slos.compute_slo_rows(user_config=cfg, state_dir=self.state_dir, now=now_ts + 2)
        self.assertFalse(any(r["target_key"] == "group:pi/pi-worker" and r["scene"] == "exec" for r in rows_after))
        self.assertTrue(apath.is_file())  # audit.jsonl untouched!

    def test_optimize_plan_apply_stale_409_and_persistence(self) -> None:
        now_ts = time.time()
        cfg = {
            "route_groups": {
                "pi-worker": {
                    "backend": "pi",
                    "model": "magpie/group/worker",
                    "capability_band": "exec",
                    "handles_failover": True,
                }
            },
            "role_pool": {
                "worker": ["group:pi-worker", "grok:grok-4.7-build-fast"],
                "review_pool": ["grok:grok-4.7-build-fast", "group:pi-worker"],
                "fast": ["grok:grok-4.7-build-fast"],
            },
            "fallback": {"quality_demotion": "auto_same_tier"},
        }
        self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        apath = audit.resolve_audit_path(self.state_dir)
        evts = [
            {
                "event": "run",
                "ts": now_ts - 200 + i * 10,
                "scene": "exec",
                "backend": "pi",
                "model": "magpie/group/worker",
                "group_id": "pi-worker",
                "outcome": "timeout",
                "timed_out": True,
                "turns": 5,
                "duration_ms": 150000,
                "ok": False,
            }
            for i in range(5)
        ]
        apath.write_text("\n".join(json.dumps(e) for e in evts) + "\n", encoding="utf-8")

        server, token = ui.create_dashboard_server(
            host="127.0.0.1",
            port=0,
            state_dir=self.state_dir,
            log_dir=self.log_dir,
            config_dir=self.config_dir,
            cwd=str(self.tmp),
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # 1. GET /api/optimize/plan returns actionable pin + demotion:off proposals
            req = urllib.request.Request(f"{base}/api/optimize/plan", headers={"X-Offload-Token": token})
            with urllib.request.urlopen(req) as resp:
                plan = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(plan["ok"])
            self.assertTrue(plan["plan_hash"])
            kinds = {a["kind"] for a in plan["actions"]}
            self.assertIn("pin_fast_scene", kinds)
            self.assertIn("disable_legacy_demotion", kinds)

            # 2. Stale plan_hash rejected with HTTP 409
            stale_req = urllib.request.Request(
                f"{base}/api/optimize/apply",
                method="POST",
                headers={"Content-Type": "application/json", "X-Offload-Token": token},
                data=json.dumps({"action_ids": [plan["actions"][0]["id"]], "expected_plan_hash": "deadbeef"}).encode("utf-8"),
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_stale:
                urllib.request.urlopen(stale_req)
            self.assertEqual(ctx_stale.exception.code, 409)
            ctx_stale.exception.close()

            # 3. Apply recommended actions -> persists to config.json and clears Overview alert!
            rec_ids = [a["id"] for a in plan["actions"] if a.get("recommended")]
            apply_req = urllib.request.Request(
                f"{base}/api/optimize/apply",
                method="POST",
                headers={"Content-Type": "application/json", "X-Offload-Token": token},
                data=json.dumps({"action_ids": rec_ids, "expected_plan_hash": plan["plan_hash"]}).encode("utf-8"),
            )
            with urllib.request.urlopen(apply_req) as resp_app:
                app_res = json.loads(resp_app.read().decode("utf-8"))
            self.assertTrue(app_res["ok"])
            self.assertEqual(set(app_res["applied"]), set(rec_ids))

            # Verify persisted disk config survives restart
            disk_cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
            self.assertEqual(disk_cfg["routing_pins"]["exec"], "grok:grok-4.7-build-fast")
            self.assertEqual(disk_cfg["fallback"]["quality_demotion"], "off")

            # Verify Overview verdict cleared all model alerts AND routing_prefs.quality_demotion preserves "off"
            ov_req = urllib.request.Request(f"{base}/api/overview?window=all", headers={"X-Offload-Token": token})
            with urllib.request.urlopen(ov_req) as resp_ov:
                ov = json.loads(resp_ov.read().decode("utf-8"))
            self.assertEqual(ov["routing_prefs"]["quality_demotion"], "off")
            self.assertEqual(ov["verdict"]["model_alert_count"], 0)
            self.assertEqual([i for i in ov["verdict"]["issues"] if i.get("kind") == "timeout_starved"], [])
            if ov["verdict"]["active_jobs_count"] == 0 and ov["verdict"]["ready_workers"] > 0:
                self.assertEqual(ov["verdict"]["status"], "healthy")

            # 4. POST /api/routing/pin clears pin cleanly
            unpin_req = urllib.request.Request(
                f"{base}/api/routing/pin",
                method="POST",
                headers={"Content-Type": "application/json", "X-Offload-Token": token},
                data=json.dumps({"scene": "exec", "candidate": ""}).encode("utf-8"),
            )
            with urllib.request.urlopen(unpin_req) as resp_up:
                up_res = json.loads(resp_up.read().decode("utf-8"))
            self.assertTrue(up_res["ok"])
            self.assertEqual(up_res["routing_pins"], {})
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
