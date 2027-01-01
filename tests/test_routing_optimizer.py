#!/usr/bin/env python3
"""Comprehensive tests for #301 (routing optimizer, journal, 3-way rollback, post-run tail) & #302 (needs_input dismiss & ghost badge)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import audit  # noqa: E402
import job_store  # noqa: E402
import jobs  # noqa: E402
import platform_io  # noqa: E402
import routing_health  # noqa: E402
import routing_optimizer  # noqa: E402
import ui  # noqa: E402
import ui_control  # noqa: E402
import ui_snapshot  # noqa: E402


def _seed_timeout_audit(state_dir: pathlib.Path, *, scene: str = "exec", count: int = 6, now_ts: float) -> None:
    audit_p = audit.resolve_audit_path(state_dir)
    audit_p.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i in range(count):
        ev = {
            "event": "run",
            "ts": now_ts - 60 * (count - i),
            "scene": scene,
            "backend": "pi",
            "model": "group/worker",
            "group_id": "worker",
            "outcome": "timeout",
            "timed_out": True,
            "turns": 5,
            "duration_ms": 150000,
            "timeout_sec": 150,
            "ok": False,
        }
        lines.append(json.dumps(ev))
    audit_p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _base_config(
    *,
    mode: str = "notify",
    primary_billing: str | None = "subscription",
    backup_billing: str | None = "subscription",
) -> dict:
    rg: dict = {
        "backend": "pi",
        "model": "group/worker",
        "capability_band": "exec",
        "min_timeout_sec": 150,
    }
    if primary_billing is not None:
        rg["billing"] = primary_billing
    backup_entry: dict | str = (
        {"backend": "grok", "model": "grok-4.7-build-fast", "billing": backup_billing}
        if backup_billing is not None
        else "grok:grok-4.7-build-fast"
    )
    return {
        "route_groups": {"worker": rg},
        "role_pool": {
            "worker": ["group:worker", backup_entry],
            "review_pool": ["group:worker", backup_entry],
            "fast": ["grok:grok-4.7-build-fast"],
        },
        "optimization": {"mode": mode},
    }


class LockAndHealthTests(unittest.TestCase):
    def test_config_lock_path_unified_and_reentrant_file_lock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "config.json"
            lp = platform_io.config_lock_path(cfg)
            self.assertEqual(lp.name, "config.json.lock")
            # Re-entrant same-thread lock must NOT deadlock or timeout
            entered = []
            with platform_io.file_lock(lp):
                entered.append(1)
                with platform_io.file_lock(lp):
                    entered.append(2)
            self.assertEqual(entered, [1, 2])

    def test_routing_health_preserves_tombstones_across_watermark_reset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            now_ts = 1_800_000_000.0
            routing_health.set_suppression_tombstone(
                "pin_fast_scene",
                scene="exec",
                target="group:pi/worker",
                days=14,
                reason="human_rollback",
                tx_id="opt_test_1",
                state_dir=sdir,
                now=now_ts,
            )
            routing_health.set_reset_watermark("group:pi/worker", scene="exec", state_dir=sdir, now=now_ts + 5)
            sup, info = routing_health.is_suppressed(
                "pin_fast_scene", scene="exec", target="group:pi/worker", state_dir=sdir, now=now_ts + 10
            )
            self.assertTrue(sup)
            self.assertIsNotNone(info)
            assert info is not None
            self.assertEqual(info["reason"], "human_rollback")


class BillingAndAuthorityTests(unittest.TestCase):
    def test_explicit_billing_gate_blocks_unknown_and_escalation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            cfg_p = pathlib.Path(td) / "config.json"
            now_ts = 1_800_000_000.0
            _seed_timeout_audit(sdir, scene="exec", count=6, now_ts=now_ts)

            # Case 1: unannotated primary (unknown) + api backup -> MUST be blocked
            cfg_p.write_text(json.dumps(_base_config(primary_billing=None, backup_billing="api")), encoding="utf-8")
            plan = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin_act = next(a for a in plan["actions"] if a["kind"] == "pin_fast_scene")
            self.assertFalse(pin_act["auto_eligible"])
            self.assertEqual(pin_act["auto_block_reason"], "billing_unknown")

            # Case 2: subscription primary + paid api backup -> MUST be blocked
            cfg_p.write_text(json.dumps(_base_config(primary_billing="subscription", backup_billing="api")), encoding="utf-8")
            plan2 = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin_act2 = next(a for a in plan2["actions"] if a["kind"] == "pin_fast_scene")
            self.assertFalse(pin_act2["auto_eligible"])
            self.assertEqual(pin_act2["auto_block_reason"], "billing_escalation")

            # Case 3: subscription primary + subscription backup -> ALLOWED
            cfg_p.write_text(json.dumps(_base_config(primary_billing="subscription", backup_billing="subscription")), encoding="utf-8")
            plan3 = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin_act3 = next(a for a in plan3["actions"] if a["kind"] == "pin_fast_scene")
            self.assertTrue(pin_act3["auto_eligible"])
            self.assertIsNone(pin_act3["auto_block_reason"])

            # Case 4: api primary + subscription backup (cost downgrade) -> ALLOWED
            cfg_p.write_text(json.dumps(_base_config(primary_billing="api", backup_billing="subscription")), encoding="utf-8")
            plan4 = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin_act4 = next(a for a in plan4["actions"] if a["kind"] == "pin_fast_scene")
            self.assertTrue(pin_act4["auto_eligible"])

            # Case 5 (review-diff regression): scene pinned to FREE model times out; pool[0] is paid API -> MUST block escalation!
            cfg5 = {
                "role_pool": {
                    "worker": [
                        {"backend": "codex", "model": "gpt-5-mini", "billing": "api"},
                        {"backend": "grok", "model": "grok-4.7-build-fast", "billing": "free"},
                    ],
                },
                "routing_pins": {"exec": "grok:grok-4.7-build-fast"},
                "worker_billing": {"grok:grok-4.7-build-fast": "free", "codex:gpt-5-mini": "api"},
                "optimization": {"mode": "auto"},
            }
            cfg_p.write_text(json.dumps(cfg5), encoding="utf-8")
            audit_p = audit.resolve_audit_path(sdir)
            evts5 = [
                {
                    "event": "run",
                    "ts": now_ts - 60 * (6 - i),
                    "scene": "exec",
                    "backend": "grok",
                    "model": "grok-4.7-build-fast",
                    "outcome": "timeout",
                    "timed_out": True,
                    "turns": 5,
                    "duration_ms": 150000,
                    "ok": False,
                }
                for i in range(6)
            ]
            audit_p.write_text("\n".join(json.dumps(e) for e in evts5) + "\n", encoding="utf-8")
            plan5 = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin5 = next((a for a in plan5["actions"] if a["kind"] == "pin_fast_scene"), None)
            if pin5 is not None:
                self.assertFalse(pin5["auto_eligible"])
                self.assertIn(pin5["auto_block_reason"], ("billing_escalation", "existing_non_auto_pin"))

    def test_authority_blocks_nested_workers_and_agent_force_or_auto_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_p = pathlib.Path(td) / "config.json"
            cfg_p.write_text(json.dumps(_base_config()), encoding="utf-8")

            # Nested worker blocked
            with self.assertRaises(routing_optimizer.OptimizeAuthorityError):
                routing_optimizer.set_optimization_policy(mode="off", config_path=cfg_p, actor="human_cli", depth=1)

            # Non-TTY agent_cli cannot enable mode='auto'
            with self.assertRaises(routing_optimizer.OptimizeAuthorityError):
                routing_optimizer.set_optimization_policy(mode="auto", config_path=cfg_p, actor="agent_cli", depth=0)

            # Non-TTY agent_cli cannot run strategy='force' rollback
            with self.assertRaises(routing_optimizer.OptimizeAuthorityError):
                routing_optimizer.rollback_optimization("opt_fake", strategy="force", actor="agent_cli", config_path=cfg_p)


class JournalConflictRollbackAndPostRunTests(unittest.TestCase):
    def test_three_way_rollback_conflict_keep_current_force_and_tombstone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            cfg_p = pathlib.Path(td) / "config.json"
            now_ts = 1_800_000_000.0
            _seed_timeout_audit(sdir, scene="exec", count=6, now_ts=now_ts)
            cfg_p.write_text(json.dumps(_base_config(mode="auto")), encoding="utf-8")

            # Apply 2 ops as actor="auto": pin_fast_scene + raise_group_timeout
            plan = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin_id = next(a["id"] for a in plan["actions"] if a["kind"] == "pin_fast_scene")
            to_id = next(a["id"] for a in plan["actions"] if a["kind"] == "raise_group_timeout")
            res = routing_optimizer.apply_optimize_plan(
                [pin_id, to_id],
                expected_plan_hash=plan["plan_hash"],
                state_dir=sdir,
                config_path=cfg_p,
                now=now_ts,
                actor="auto",
                surface="auto_hook",
                trigger_reason="exec timeout 100%",
                allow_billing_escalation=False,
            )
            tx1 = res["tx_id"]
            self.assertIsNotNone(tx1)

            # Human adds an unrelated config key AND edits routing_pins.exec (creating 1 conflict + 1 clean op)
            cfg_cur = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg_cur["custom_user_note"] = "keep-me"
            cfg_cur["routing_pins"]["exec"] = "codex:gpt-5-mini"
            cfg_p.write_text(json.dumps(cfg_cur, indent=2), encoding="utf-8")

            # 1) Default fail_closed -> 409 conflict, writes NOTHING
            rb_fc = routing_optimizer.rollback_optimization(
                tx1, strategy="fail_closed", actor="web_ui", state_dir=sdir, config_path=cfg_p, now=now_ts + 10
            )
            self.assertFalse(rb_fc["ok"])
            self.assertTrue(rb_fc["conflict"])
            self.assertEqual(rb_fc["status_code"], 409)
            self.assertEqual(len(rb_fc["conflicts"]), 1)
            self.assertEqual(rb_fc["conflicts"][0]["path"], ["routing_pins", "exec"])
            self.assertEqual(rb_fc["conflicts"][0]["current"], "codex:gpt-5-mini")

            # 2) keep_current -> reverts raise_group_timeout (150), keeps human's pin + unrelated key!
            rb_kc = routing_optimizer.rollback_optimization(
                tx1, strategy="keep_current", actor="web_ui", state_dir=sdir, config_path=cfg_p, now=now_ts + 20
            )
            self.assertTrue(rb_kc["ok"])
            self.assertEqual(rb_kc["status"], "partial_rollback")
            self.assertEqual(rb_kc["reverted_count"], 1)
            cfg_after_kc = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertEqual(cfg_after_kc["route_groups"]["worker"]["min_timeout_sec"], 150)
            self.assertEqual(cfg_after_kc["routing_pins"]["exec"], "codex:gpt-5-mini")
            self.assertEqual(cfg_after_kc["custom_user_note"], "keep-me")

            # 3) Second keep_current has 0 clean ops -> explicit 409
            rb_kc2 = routing_optimizer.rollback_optimization(
                tx1, strategy="keep_current", actor="web_ui", state_dir=sdir, config_path=cfg_p, now=now_ts + 25
            )
            self.assertFalse(rb_kc2["ok"])
            self.assertEqual(rb_kc2["error"], "no_clean_ops_to_rollback")

            # 4) Force rollback restores original (removes routing_pins.exec) while STILL keeping custom_user_note!
            rb_f = routing_optimizer.rollback_optimization(
                tx1, strategy="force", actor="web_ui", state_dir=sdir, config_path=cfg_p, now=now_ts + 30
            )
            self.assertTrue(rb_f["ok"])
            self.assertEqual(rb_f["status"], "rolled_back")
            cfg_after_f = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertNotIn("routing_pins", cfg_after_f)
            self.assertEqual(cfg_after_f["custom_user_note"], "keep-me")

            # 5) Suppression tombstone blocks auto-reapply!
            sup, _ = routing_health.is_suppressed(
                "pin_fast_scene", scene="exec", target="group:pi/worker", state_dir=sdir, now=now_ts + 60
            )
            self.assertTrue(sup)
            plan_after = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts + 60)
            pin_after = next(a for a in plan_after["actions"] if a["kind"] == "pin_fast_scene")
            self.assertFalse(pin_after["auto_eligible"])
            self.assertEqual(pin_after["auto_block_reason"], "suppressed_by_tombstone")

    def test_post_run_auto_and_notify_tail_and_single_slot_priority(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            cfg_p = pathlib.Path(td) / "config.json"
            now_ts = 1_800_000_000.0
            _seed_timeout_audit(sdir, scene="exec", count=6, now_ts=now_ts)

            # A) notify mode: fires once, throttled on immediate repeat, muted on dismiss
            cfg_p.write_text(json.dumps(_base_config(mode="notify")), encoding="utf-8")
            n1 = routing_optimizer.maybe_post_run_optimize_and_notice(
                scenes=["exec"], state_dir=sdir, config_path=cfg_p, lang="zh", now=now_ts
            )
            self.assertIsNotNone(n1)
            assert n1 is not None
            self.assertIn("offload optimize --plan", n1)
            # Second call within 24h is throttled
            n2 = routing_optimizer.maybe_post_run_optimize_and_notice(
                scenes=["exec"], state_dir=sdir, config_path=cfg_p, lang="zh", now=now_ts + 60
            )
            self.assertIsNone(n2)

            # B) auto mode with tail_slot_occupied=True: applies config, defers notice to next run!
            cfg_p.write_text(json.dumps(_base_config(mode="auto")), encoding="utf-8")
            deferred = routing_optimizer.maybe_post_run_optimize_and_notice(
                scenes=["exec"],
                state_dir=sdir,
                config_path=cfg_p,
                lang="zh",
                tail_slot_occupied=True,
                now=now_ts + 120,
            )
            self.assertIsNone(deferred)
            cfg_after = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertEqual(cfg_after["routing_pins"]["exec"], "grok:grok-4.7-build-fast")

            # Next run with free tail slot consumes the one-shot pending_notice!
            delivered = routing_optimizer.maybe_post_run_optimize_and_notice(
                scenes=["exec"],
                state_dir=sdir,
                config_path=cfg_p,
                lang="zh",
                tail_slot_occupied=False,
                now=now_ts + 180,
            )
            self.assertIsNotNone(delivered)
            assert delivered is not None
            self.assertIn("已自动固定", delivered)
            self.assertIn("--rollback", delivered)

            # Subsequent run does not repeat the consumed notice
            delivered2 = routing_optimizer.maybe_post_run_optimize_and_notice(
                scenes=["exec"],
                state_dir=sdir,
                config_path=cfg_p,
                lang="zh",
                tail_slot_occupied=False,
                now=now_ts + 240,
            )
            self.assertIsNone(delivered2)

            # History shows 1 unacked auto tx; ack clears banner count
            hist = routing_optimizer.get_optimization_history(state_dir=sdir, config_path=cfg_p, now=now_ts + 250)
            self.assertEqual(hist["unacked_auto_count"], 1)
            routing_optimizer.ack_auto_optimizations(state_dir=sdir, config_path=cfg_p, now=now_ts + 260)
            hist2 = routing_optimizer.get_optimization_history(state_dir=sdir, config_path=cfg_p, now=now_ts + 270)
            self.assertEqual(hist2["unacked_auto_count"], 0)

    def test_web_ui_unpin_installs_tombstone_and_manual_edit_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            cfg_p = pathlib.Path(td) / "config.json"
            now_ts = 1_800_000_000.0
            _seed_timeout_audit(sdir, scene="exec", count=6, now_ts=now_ts)
            cfg_p.write_text(json.dumps(_base_config(mode="auto")), encoding="utf-8")

            # Auto-pin exec
            routing_optimizer.maybe_post_run_optimize_and_notice(
                scenes=["exec"], state_dir=sdir, config_path=cfg_p, now=now_ts
            )
            # Human unpins via Web UI
            ui_control.update_routing_pin_from_ui("exec", "", config_path=cfg_p, state_dir=sdir, now=now_ts + 10)
            sup, info = routing_health.is_suppressed("pin_fast_scene", scene="exec", target="", state_dir=sdir, now=now_ts + 20)
            self.assertTrue(sup)
            assert info is not None
            self.assertEqual(info["reason"], "human_unpin")

    def test_already_reverted_auto_tx_rollback_still_installs_tombstone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            cfg_p = pathlib.Path(td) / "config.json"
            now_ts = 1_800_000_000.0
            _seed_timeout_audit(sdir, scene="exec", count=6, now_ts=now_ts)
            cfg_p.write_text(json.dumps(_base_config(mode="auto")), encoding="utf-8")

            plan = routing_optimizer.compute_optimize_plan(state_dir=sdir, config_path=cfg_p, now=now_ts)
            pin_id = next(a["id"] for a in plan["actions"] if a["kind"] == "pin_fast_scene")
            res = routing_optimizer.apply_optimize_plan(
                [pin_id],
                expected_plan_hash=plan["plan_hash"],
                state_dir=sdir,
                config_path=cfg_p,
                now=now_ts,
                actor="auto",
                surface="auto_hook",
                allow_billing_escalation=False,
            )
            tx1 = res["tx_id"]
            # Externally revert routing_pins back to original (before)
            c = json.loads(cfg_p.read_text(encoding="utf-8"))
            c.pop("routing_pins", None)
            cfg_p.write_text(json.dumps(c, indent=2), encoding="utf-8")

            rb = routing_optimizer.rollback_optimization(
                tx1, strategy="keep_current", actor="web_ui", state_dir=sdir, config_path=cfg_p, now=now_ts + 10
            )
            self.assertTrue(rb["ok"])
            self.assertEqual(rb["status"], "rolled_back")
            sup, _ = routing_health.is_suppressed(
                "pin_fast_scene", scene="exec", target="group:pi/worker", state_dir=sdir, now=now_ts + 20
            )
            self.assertTrue(sup)


class NeedsInputLifecycleTests(unittest.TestCase):
    def test_legacy_dec11_job_without_epoch_is_stale_and_dismissable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            jdir = pathlib.Path(td) / "jobs"
            jdir.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(job_store, "jobs_dir", return_value=jdir):
                # 1) Legacy Dec 11 job lacking updated_epoch and created_epoch (only +0800 ISO strings)
                stale_id = "6b0b283b75b4"
                stale_rec = {
                    "job_id": stale_id,
                    "status": "needs_input",
                    "pid": 50922,
                    "created_at": "2026-12-11T12:21:44+0800",
                    "updated_at": "2026-12-11T12:23:34+0800",
                    "finished_at": "2026-12-11T12:23:34+0800",
                    "exit_code": 0,
                    "error": None,
                    "result": {"ok": True, "text": "[NEEDS_BRAIN_DECISION] partial work"},
                    "resumed_by": None,
                }
                (jdir / f"{stale_id}.json").write_text(json.dumps(stale_rec), encoding="utf-8")

                # 2) Fresh needs_input job (<1h old)
                fresh_id = "aaaa1111bbbb"
                fresh_rec = {
                    "job_id": fresh_id,
                    "status": "needs_input",
                    "created_epoch": time.time() - 60,
                    "finished_at": job_store.now_iso(),
                    "checkpoint_token": "secret_tok_123",
                    "resumed_by": None,
                }
                (jdir / f"{fresh_id}.json").write_text(json.dumps(fresh_rec), encoding="utf-8")

                # 3) Already-resumed parent job (must NOT count as attention and dismiss must be no-op)
                resumed_id = "cccc2222dddd"
                resumed_rec = {
                    "job_id": resumed_id,
                    "status": "needs_input",
                    "created_epoch": time.time() - 30,
                    "finished_at": job_store.now_iso(),
                    "resumed_by": "eeee3333ffff",
                    "checkpoint_consumed": True,
                }
                (jdir / f"{resumed_id}.json").write_text(json.dumps(resumed_rec), encoding="utf-8")

                board = {j["job_id"]: j for j in job_store.job_status(None)}
                # Stale legacy Dec 11 job -> stale=True, needs_attention=False (ghost badge GONE!)
                self.assertTrue(board[stale_id]["is_stale_needs_input"])
                self.assertTrue(board[stale_id]["is_actionable_needs_input"])
                self.assertFalse(board[stale_id]["needs_attention"])
                # Fresh job -> needs_attention=True
                self.assertTrue(board[fresh_id]["needs_attention"])
                self.assertFalse(board[fresh_id]["is_stale_needs_input"])
                # Resumed parent -> needs_attention=False, actionable=False
                self.assertFalse(board[resumed_id]["needs_attention"])
                self.assertFalse(board[resumed_id]["is_actionable_needs_input"])

                # Dismiss on resumed parent is idempotent no-op (does NOT flip status to stopped)
                r_no = jobs.dismiss_job(resumed_id)
                self.assertEqual(r_no["status"], "needs_input")

                # dismiss_stale_jobs dismisses ONLY stale_id, preserving result without injecting false error
                st_res = jobs.dismiss_stale_jobs()
                self.assertEqual(st_res["dismissed_ids"], [stale_id])
                stale_after = job_store.job_result(stale_id)
                self.assertEqual(stale_after["status"], "stopped")
                self.assertEqual(stale_after["dismissed_from"], "needs_input")
                self.assertIsNone(stale_after["error"])
                self.assertFalse(stale_after["needs_attention"])

                # cancel_job on unresumed fresh needs_input closes it as stopped & blocks future resume with [JOB_DISMISSED]
                c_res = jobs.cancel_job(fresh_id)
                self.assertEqual(c_res["status"], "stopped")
                self.assertFalse(c_res["needs_attention"])
                with self.assertRaises(jobs.OffloadPolicyError) as ctx:
                    jobs.resume_job(fresh_id, confirmed=True, caller="cli", is_tty=True)
                self.assertIn("JOB_DISMISSED", str(ctx.exception))


class UiHttpEndpointsTests(unittest.TestCase):
    def test_optimize_and_job_dismiss_endpoints_with_csrf(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            sdir = root / "state"
            cdir = root / "config"
            jdir = sdir / "jobs"
            sdir.mkdir(parents=True, exist_ok=True)
            cdir.mkdir(parents=True, exist_ok=True)
            jdir.mkdir(parents=True, exist_ok=True)
            cfg_p = cdir / "config.json"
            now_ts = time.time()
            _seed_timeout_audit(sdir, scene="exec", count=6, now_ts=now_ts)
            cfg_p.write_text(json.dumps(_base_config(mode="notify")), encoding="utf-8")

            stale_id = "112233445566"
            (jdir / f"{stale_id}.json").write_text(
                json.dumps(
                    {
                        "job_id": stale_id,
                        "status": "needs_input",
                        "finished_at": "2026-12-11T12:23:34+0800",
                        "result": {"ok": True, "text": "paused"},
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch.object(job_store, "jobs_dir", return_value=jdir):
                srv, tok = ui.create_dashboard_server(
                    host="127.0.0.1",
                    port=0,
                    state_dir=sdir,
                    log_dir=root / "logs",
                    config_dir=cdir,
                    cwd=str(ROOT),
                )
                url = f"http://127.0.0.1:{srv.server_address[1]}"
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    def _req(method: str, path: str, body: dict | None = None, with_tok: bool = True):
                        data = json.dumps(body).encode("utf-8") if body is not None else None
                        headers = {"Content-Type": "application/json"} if body is not None else {}
                        if with_tok:
                            headers["X-Offload-Token"] = tok
                        req = urllib.request.Request(f"{url}{path}", data=data, headers=headers, method=method)
                        try:
                            with urllib.request.urlopen(req, timeout=5) as r:
                                return r.status, json.loads(r.read().decode("utf-8"))
                        except urllib.error.HTTPError as he:
                            return he.code, json.loads(he.read().decode("utf-8"))

                    # CSRF check: POST without token rejected 403
                    st_403, _ = _req("POST", "/api/optimize/policy", {"mode": "auto"}, with_tok=False)
                    self.assertEqual(st_403, 403)

                    # Set policy -> auto
                    st_pol, d_pol = _req("POST", "/api/optimize/policy", {"mode": "auto"})
                    self.assertEqual(st_pol, 200)
                    self.assertEqual(d_pol["optimization"]["mode"], "auto")

                    # Get plan & apply -> writes history
                    st_p, plan = _req("GET", "/api/optimize/plan")
                    self.assertEqual(st_p, 200)
                    pin_id = next(a["id"] for a in plan["actions"] if a["kind"] == "pin_fast_scene")
                    st_a, app = _req("POST", "/api/optimize/apply", {"action_ids": [pin_id], "expected_plan_hash": plan["plan_hash"]})
                    self.assertEqual(st_a, 200)
                    tx_id = app["tx_id"]
                    self.assertIsNotNone(tx_id)

                    # History endpoint returns entry
                    st_h, hist = _req("GET", "/api/optimize/history")
                    self.assertEqual(st_h, 200)
                    self.assertEqual(hist["items"][0]["tx_id"], tx_id)

                    # Rollback endpoint succeeds cleanly
                    st_rb, rb = _req("POST", "/api/optimize/rollback", {"tx_id": tx_id, "strategy": "fail_closed"})
                    self.assertEqual(st_rb, 200)
                    self.assertTrue(rb["ok"])

                    # Dismiss stale job endpoint works and matches before /{id}/dismiss
                    st_ds, ds = _req("POST", "/api/jobs/dismiss-stale", {})
                    self.assertEqual(st_ds, 200)
                    self.assertEqual(ds["dismissed_ids"], [stale_id])

                    # Regression (#302 TestLoop): Failed & Stopped UI filter MUST NOT include resumed needs_input parents
                    import ui_template

                    html = ui_template.render_dashboard_html("testtok")
                    self.assertIn(
                        "if (f === 'failed' && !(st === 'failed' || st === 'interrupted' || (st === 'stopped' && j.dismissed_from !== 'needs_input'))) return false;",
                        html,
                    )
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
