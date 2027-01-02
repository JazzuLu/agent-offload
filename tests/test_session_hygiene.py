#!/usr/bin/env python3
"""Unit & integration tests for Worker Session Hygiene, SQLite Backup & Web UI (#334)."""

from __future__ import annotations

import gzip
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import backends  # noqa: E402
import i18n  # noqa: E402
import runner  # noqa: E402
import session_hygiene as sh  # noqa: E402
import ui  # noqa: E402
import ui_template  # noqa: E402


class SessionHygieneCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_defaults_opt_in_off_and_validation(self) -> None:
        cfg = sh.get_hygiene_config({})
        self.assertFalse(cfg["auto_cleanup"])
        self.assertEqual(cfg["cleanup_timing"], "after_idle")
        self.assertEqual(cfg["idle_grace_minutes"], 10)
        self.assertTrue(cfg["backup_before_delete"])
        self.assertEqual(cfg["backup_retention_days"], 7)
        self.assertTrue(cfg["keep_on_error"])
        self.assertTrue(cfg["keep_on_needs_input"])
        self.assertTrue(cfg["keep_on_user_takeover"])

        cleaned, errs = sh.validate_hygiene_patch(
            {"auto_cleanup": True, "cleanup_timing": "immediate", "backup_retention_days": 14}
        )
        self.assertEqual(errs, [])
        self.assertTrue(cleaned["auto_cleanup"])
        self.assertEqual(cleaned["backup_retention_days"], 14)

        _, bad_errs = sh.validate_hygiene_patch({"cleanup_timing": "bogus", "backup_retention_days": 999, "extra": 1})
        self.assertEqual(len(bad_errs), 3)

    def test_preallocate_grok_only_on_fresh_ao_session(self) -> None:
        sid = sh.should_preallocate_session_id("grok", clean_session=None, warm_reused=False)
        self.assertIsNotNone(sid)
        self.assertIsNone(sh.should_preallocate_session_id("grok", clean_session="user-1", warm_reused=False))
        self.assertIsNone(sh.should_preallocate_session_id("grok", clean_session=None, warm_reused=True))
        self.assertIsNone(sh.should_preallocate_session_id("pi", clean_session=None, warm_reused=False))

    def test_grok_command_passes_s_when_preallocated_and_resume_when_session_id(self) -> None:
        bi = backends.BackendInfo(
            name="grok", available=True, binary="/usr/local/bin/grok",
            supports_runtime_guard=False, supports_resume=True, supports_json_telemetry=True,
            default_worker_model="grok-4.7-build-fast", default_fast_model="grok-4.7-build-fast",
        )
        cmd_pre, _, _ = backends.build_backend_command(
            bi, access="read", tier="worker", sys_prompt="sys", final_prompt="hello",
            model="grok-4.7-build-fast", thinking="low", session_dir=self.root, session_id=None,
            allow_read=True, web=False, fff=False, context_files=False, at_files=[],
            preallocate_session_id="11111111-2222-3333-4444-555555555555",
        )
        self.assertIn("-s", cmd_pre)
        self.assertIn("11111111-2222-3333-4444-555555555555", cmd_pre)
        self.assertNotIn("--resume", cmd_pre)

        cmd_res, _, _ = backends.build_backend_command(
            bi, access="read", tier="worker", sys_prompt="sys", final_prompt="hello",
            model="grok-4.7-build-fast", thinking="low", session_dir=self.root, session_id="existing-id",
            allow_read=True, web=False, fff=False, context_files=False, at_files=[],
            preallocate_session_id="11111111-2222-3333-4444-555555555555",
        )
        self.assertIn("--resume", cmd_res)
        self.assertNotIn("-s", cmd_res)

    def test_veto_gates_protect_user_error_needs_input_and_takeover(self) -> None:
        cfg_imm = {"session_hygiene": {"auto_cleanup": True, "cleanup_timing": "immediate"}}

        with mock.patch.object(sh, "_delete_vendor_session", return_value=(True, "deleted")) as del_mock:
            # 1. User-owned session -> NEVER deleted
            d_user = sh.finalize_session_run(
                backend="grok", session_id="user-sess-1", origin="user", scene="research",
                status="completed", user_config=cfg_imm, state_root=self.root,
            )
            self.assertEqual(d_user["action"], "kept")
            self.assertEqual(d_user["reason"], "user_owned")
            del_mock.assert_not_called()

            # 2. Failed / dirty_tree -> kept for debugging
            d_err = sh.finalize_session_run(
                backend="grok", session_id="err-sess-1", origin="ao", scene="exec",
                status="failed", dirty_tree=True, user_config=cfg_imm, state_root=self.root,
            )
            self.assertEqual(d_err["action"], "kept")
            self.assertEqual(d_err["reason"], "keep_on_error")
            del_mock.assert_not_called()

            # 3. needs_input -> kept for resume
            d_ni = sh.finalize_session_run(
                backend="grok", session_id="ni-sess-1", origin="ao", scene="research",
                status="needs_input", user_config=cfg_imm, state_root=self.root,
            )
            self.assertEqual(d_ni["action"], "kept")
            self.assertEqual(d_ni["reason"], "needs_input")
            del_mock.assert_not_called()

            # 4. Unsupported CLI (codex/claude/kimi) -> never deleted
            d_codex = sh.finalize_session_run(
                backend="codex", session_id="cdx-1", origin="ao", scene="research",
                status="completed", user_config=cfg_imm, state_root=self.root,
            )
            self.assertEqual(d_codex["action"], "unsupported")
            del_mock.assert_not_called()

            # 5. User takeover detection cancels cooling cleanup
            art = self.root / "summary.json"
            art.write_text('{"n":1}', encoding="utf-8")
            with mock.patch.object(sh, "locate_vendor_artifact", return_value=art):
                d_cool = sh.finalize_session_run(
                    backend="grok", session_id="takeover-1", origin="ao", scene="research",
                    status="completed",
                    user_config={"session_hygiene": {"auto_cleanup": True, "cleanup_timing": "after_idle", "idle_grace_minutes": 1}},
                    state_root=self.root,
                )
            self.assertEqual(d_cool["action"], "cooling")
            # Simulate user replying in sidebar (+10s mtime & larger file)
            art.write_text('{"n":1,"user_reply":"more details please"}', encoding="utf-8")
            future_t = time.time() + 10.0
            os.utime(art, (future_t, future_t))
            res = sh.backup_and_cleanup_session("grok:takeover-1", user_config=cfg_imm, force=False, state_root=self.root)
            self.assertTrue(res.get("skipped"))
            self.assertEqual(res.get("reason"), "user_takeover")
            del_mock.assert_not_called()

    def test_cooling_reap_backup_restore_and_7day_expiry(self) -> None:
        # Simulate Pi session in AO's private sessions dir -> lossless backup & restore + expiry
        sdir = self.root / "sessions"
        sdir.mkdir(parents=True, exist_ok=True)
        pi_file = sdir / "2027-01-02_p-abc12345.jsonl"
        pi_file.write_text('{"type":"session","id":"p-abc12345"}\n', encoding="utf-8")

        cfg_cool = {
            "session_hygiene": {
                "auto_cleanup": True,
                "cleanup_timing": "after_idle",
                "idle_grace_minutes": 10,
                "backup_before_delete": True,
                "backup_retention_days": 7,
            }
        }
        d = sh.finalize_session_run(
            backend="pi", session_id="p-abc12345", origin="ao", scene="research",
            cwd=str(self.root), status="completed", prompt_text="inspect architecture",
            output_text="found 3 modules", user_config=cfg_cool, state_root=self.root,
        )
        self.assertEqual(d["action"], "cooling")
        self.assertTrue(d["backed_up"])
        self.assertTrue(pi_file.exists())

        # Fast-forward eligible_cleanup_at to the past and reap
        with sh._connect(self.root) as conn:
            conn.execute("UPDATE worker_sessions SET eligible_cleanup_at=? WHERE session_key='pi:p-abc12345'", (time.time() - 5,))
        reaped = sh.reap_due_sessions(user_config=cfg_cool, state_root=self.root)
        self.assertEqual(len(reaped), 1)
        self.assertTrue(reaped[0]["ok"])
        self.assertFalse(pi_file.exists())

        # Verify compressed backup readable & restorable
        det = sh.get_session_detail("pi:p-abc12345", include_backup=True, state_root=self.root)
        self.assertIsNotNone(det)
        self.assertEqual(det["hygiene_state"], "backed_up")
        self.assertTrue(det["backup_restorable"])
        self.assertIn("found 3 modules", det["backup"]["output"])
        bpath = pathlib.Path(det["backup_path"])
        self.assertTrue(bpath.exists())

        # Restore back into private sessions dir
        rest = sh.restore_session_backup("pi:p-abc12345", state_root=self.root)
        self.assertTrue(rest["ok"])
        self.assertEqual(rest["mode"], "native_restore")
        self.assertTrue(pathlib.Path(rest["restored_path"]).exists())

        # Unpin & fast-forward backup_expires_at -> 7-day auto-expiry deletes backup file
        sh.set_session_pinned("pi:p-abc12345", False, state_root=self.root)
        with sh._connect(self.root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='backed_up', backup_expires_at=? WHERE session_key='pi:p-abc12345'",
                (time.time() - 5,),
            )
        exp = sh.expire_old_backups(state_root=self.root)
        self.assertEqual(exp, 1)
        self.assertFalse(bpath.exists())

    def test_grok_context_carryover_and_unmanaged_scan(self) -> None:
        # Fake GROK_HOME with 1 headless session (dead worktree) and 1 interactive TUI session
        fake_grok = self.root / "fake_grok"
        dead_cwd = str(self.root / ".worktrees" / "ao-dead-999")
        enc_dead = urllib.parse.quote(dead_cwd, safe="")
        sid_headless = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        sid_tui = "11111111-2222-3333-4444-666666666666"
        (fake_grok / "sessions" / enc_dead / sid_headless).mkdir(parents=True)
        (fake_grok / "sessions" / enc_dead / sid_headless / "summary.json").write_text(
            json.dumps({"session_kind": "headless", "generated_title": "Audit old PR", "info": {"cwd": dead_cwd}}),
            encoding="utf-8",
        )
        (fake_grok / "sessions" / enc_dead / sid_tui).mkdir(parents=True)
        (fake_grok / "sessions" / enc_dead / sid_tui / "summary.json").write_text(
            json.dumps({"session_kind": "interactive", "generated_title": "My human chat", "info": {"cwd": dead_cwd}}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"GROK_HOME": str(fake_grok)}):
            unmanaged = sh.scan_unmanaged_sessions(backend="grok", state_root=self.root)
        self.assertEqual(len(unmanaged), 1)
        self.assertEqual(unmanaged[0]["session_id"], sid_headless)
        self.assertTrue(unmanaged[0]["is_dead_worktree"])

        # Dry-run prune never deletes
        with mock.patch.dict(os.environ, {"GROK_HOME": str(fake_grok)}):
            dry = sh.prune_sessions(apply=False, include_unmanaged=True, state_root=self.root)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["count"], 1)

    def test_non_black_box_receipt_and_batch_notice(self) -> None:
        disp_clean = {
            "tracked": True, "action": "cleaned", "backend": "grok", "session_id": "abcdef1234567890",
            "backed_up": True, "backup_retention_days": 7, "idle_grace_minutes": 10,
        }
        seg_zh = sh.format_hygiene_receipt_segment(disp_clean, lang="zh")
        self.assertIn("已清理", seg_zh)
        self.assertIn("7天", seg_zh)
        note_zh = sh.format_hygiene_notice(disp_clean, lang="zh")
        self.assertIn("Web UI → System", note_zh)
        self.assertIn("关闭自动清理", note_zh)

        res = runner.OffloadResult(
            ok=True, scene="research", access="read", backend="grok", model="grok-4.7-build-fast",
            thinking="low", text="Done.", duration_ms=1200, hygiene_disposition=disp_clean,
        )
        out = res.format_for_brain(lang="zh")
        self.assertIn("⚡ AO:", out)
        self.assertIn("会话已清理(备份7天)", out)
        self.assertIn("Web UI → System", out)

        batch_note = sh.format_batch_hygiene_notice([disp_clean, {**disp_clean, "action": "cooling"}], lang="zh")
        self.assertIn("2 个子代理会话", batch_note)


class SessionHygieneWebUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._td.name)
        self.cfg_path = self.root / "config.json"
        self.cfg_path.write_text("{}\n", encoding="utf-8")
        self.server, self.csrf_token = ui.create_dashboard_server(
            host="127.0.0.1", port=0, state_dir=self.root, log_dir=self.root / "logs",
            config_dir=self.root, cwd=str(self.root),
        )
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        import threading
        self.thr = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thr.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._td.cleanup()

    def _req(self, path: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Origin": self.base, "X-Offload-Token": self.csrf_token}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_ui_template_has_bilingual_tooltips_and_controls(self) -> None:
        html = ui_template.render_dashboard_html("test-csrf")
        for key in (
            "tip.sh.master", "tip.sh.timing", "tip.sh.backup",
            "tip.sh.keepError", "tip.sh.keepNeedsInput", "tip.sh.keepTakeover",
            "tip.sh.sessionsView", "tip.sh.unmanaged",
            "sessionHygieneBody", "view-sessions", "sessionsBody",
            "sh.statSummary", "sh.autoOn", "sh.confirmDelBak",
        ):
            self.assertIn(key, html)
        # Regression: must call showDrawer(), never non-existent openDrawer()
        self.assertNotIn("openDrawer(", html)
        self.assertIn("kind: 'session_backup'", html)

    def test_api_policy_and_session_actions_roundtrip(self) -> None:
        code, ov = self._req("/api/overview?window=all")
        self.assertEqual(code, 200)
        self.assertIn("session_hygiene", ov)
        self.assertFalse(ov["session_hygiene"]["config"]["auto_cleanup"])

        code, upd = self._req(
            "/api/sessions/policy",
            method="POST",
            body={"auto_cleanup": True, "cleanup_timing": "after_idle", "idle_grace_minutes": 15, "backup_retention_days": 14},
        )
        self.assertEqual(code, 200)
        self.assertTrue(upd["config"]["auto_cleanup"])
        self.assertEqual(upd["config"]["idle_grace_minutes"], 15)
        self.assertEqual(upd["config"]["backup_retention_days"], 14)

        # Register a session and test pin + detail API
        sh.finalize_session_run(
            backend="grok", session_id="ui-sess-1", origin="ao", scene="research",
            status="completed", prompt_text="check ui", output_text="all good",
            user_config={"session_hygiene": upd["config"]}, state_root=self.root,
        )
        code, pin_res = self._req("/api/sessions/pin", method="POST", body={"session_key": "grok:ui-sess-1", "pinned": True})
        self.assertEqual(code, 200)
        self.assertTrue(pin_res["pinned"])

        code, det = self._req("/api/sessions/detail?key=grok:ui-sess-1")
        self.assertEqual(code, 200)
        self.assertEqual(det["session"]["session_id"], "ui-sess-1")
        self.assertIn("all good", det["session"]["backup"]["output"])

    def test_security_and_veto_regressions_round1(self) -> None:
        import ui_auth

        # 1. All /api/sessions/* routes must be local_only (blocked on remote LAN access)
        for m, p in (
            ("GET", "/api/sessions/detail"),
            ("POST", "/api/sessions/policy"),
            ("POST", "/api/sessions/pin"),
            ("POST", "/api/sessions/clean"),
            ("POST", "/api/sessions/restore"),
            ("POST", "/api/sessions/delete-backup"),
            ("POST", "/api/sessions/prune"),
        ):
            self.assertEqual(ui_auth.resolve_endpoint_tier(m, p), "local_only", f"{m} {p}")

        # 2. Running session is NEVER deleted even with force=True
        sh.register_session_start(backend="grok", session_id="live-run-1", origin="ao", scene="exec", state_root=self.root)
        res_run = sh.backup_and_cleanup_session("grok:live-run-1", force=True, state_root=self.root)
        self.assertTrue(res_run.get("skipped"))
        self.assertEqual(res_run.get("reason"), "still_running")

        # 3. Corrupt warm_sessions.json fails closed (treats session as active)
        (self.root / "warm_sessions.json").write_text("{broken json", encoding="utf-8")
        self.assertTrue(sh._is_warm_session_active(self.root, "grok", "any-id"))

        # 4. only_unmanaged prune never touches managed ao_ledger sessions
        sh.finalize_session_run(
            backend="grok", session_id="managed-keep-1", origin="ao", scene="research",
            status="completed", user_config={}, state_root=self.root,
        )
        dry = sh.prune_sessions(apply=False, only_unmanaged=True, state_root=self.root)
        self.assertEqual([c["session_key"] for c in dry["candidates"] if c["source"] == "ao_ledger"], [])

        # 5. user_owned receipt segment never says pinned
        seg = sh.format_hygiene_receipt_segment({"tracked": True, "action": "kept", "reason": "user_owned", "backend": "grok"}, lang="en")
        self.assertEqual(seg, "session kept(user)")

        # 6. Round-2 regression: warm_sessions.json without 'backend' key MUST still veto cleanup
        (self.root / "warm_sessions.json").write_text(
            json.dumps({
                "entries": {
                    "k1": {
                        "session_id": "warm-sess-99",
                        "lease_id": "lease-1",
                        "lease_expires_at": time.time() + 120.0,
                        "updated_at": time.time(),
                    }
                }
            }),
            encoding="utf-8",
        )
        self.assertTrue(sh._is_warm_session_active(self.root, "grok", "warm-sess-99"))

        # 7. E2E regression: `offload.py sessions policy --auto-cleanup on` persists cleanly without NameError
        import subprocess
        env = os.environ.copy()
        env["AGENT_OFFLOAD_CONFIG"] = str(self.cfg_path)
        env["AGENT_OFFLOAD_STATE_ROOT"] = str(self.root)
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "offload.py"), "sessions", "policy",
             "--auto-cleanup", "on", "--timing", "after_idle", "--grace-minutes", "12", "--retention-days", "9", "--json"],
            env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        saved = json.loads(proc.stdout)
        self.assertTrue(saved["auto_cleanup"])
        self.assertEqual(saved["idle_grace_minutes"], 12)
        self.assertEqual(saved["backup_retention_days"], 9)

        # 8. E2E regression: finalize_session_run with auto_cleanup=False still captures output_text in backup
        # and manual backup_and_cleanup_session falls back to grok export Markdown when output_text is empty
        sh.finalize_session_run(
            backend="grok", session_id="kept-with-output-1", origin="ao", scene="fast",
            status="completed", prompt_text="say ok", output_text="E2E_KEPT_OUT",
            user_config={"session_hygiene": {"auto_cleanup": False, "backup_before_delete": True}},
            state_root=self.root,
        )
        det_kept = sh.get_session_detail("grok:kept-with-output-1", include_backup=True, state_root=self.root)
        self.assertIn("E2E_KEPT_OUT", det_kept["backup"]["output"])

        sh.register_session_start(backend="grok", session_id="export-fb-1", origin="ao", scene="fast", state_root=self.root)
        with sh._connect(self.root) as conn:
            conn.execute("UPDATE worker_sessions SET status='completed' WHERE session_key='grok:export-fb-1'")
        with mock.patch.object(sh, "_export_vendor_before_delete", return_value=(None, None, "# Exported Grok MD\nAnswer42")), \
             mock.patch.object(sh, "_delete_vendor_session", return_value=(True, "deleted")):
            r_fb = sh.backup_and_cleanup_session("grok:export-fb-1", user_config={}, state_root=self.root)
        self.assertTrue(r_fb["ok"])
        det_fb = sh.get_session_detail("grok:export-fb-1", include_backup=True, state_root=self.root)
        self.assertIn("Answer42", det_fb["backup"]["output"])


if __name__ == "__main__":
    unittest.main()
