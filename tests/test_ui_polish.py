#!/usr/bin/env python3
"""Unit & security tests for v3.2.0 Slice 2 Ecosystem Polish (#318)."""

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
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import council  # noqa: E402
import host_compiler  # noqa: E402
import ui  # noqa: E402
import ui_auth  # noqa: E402
import ui_polish  # noqa: E402
import ui_template  # noqa: E402


class TestCouncilAuditAndVisualDiff(unittest.TestCase):
    def test_append_council_audit_event_and_collect_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            audit_p = pathlib.Path(td) / "audit.jsonl"
            res = council.CouncilResult(
                ok=True,
                scene="review-diff",
                round_num=1,
                max_rounds=2,
                agreement="divergent",
                needs_brain_decision=True,
                total_cost_usd=0.0123,
                total_shielded_tokens=14200,
                diversity_verified=True,
                reviewers=[
                    {
                        "role_id": "security",
                        "scene": "review-diff",
                        "backend": "grok",
                        "model": "grok-4.7-build-fast",
                        "family": "xai",
                        "ok": True,
                        "signals": {"verdict": "NEEDS_FIX", "high": 1, "medium": 1, "low": 0},
                        "duration_ms": 1820,
                        "cost_usd": 0.006,
                        "shielded_tokens": 7100,
                        "trace_path": f"{td}/trace-a.log",
                        "text": "[HIGH] Leaked secret sk-testsecret1234567890abcd in /Users/alice/secret.py\n[MEDIUM] Missing check",
                    },
                    {
                        "role_id": "perf",
                        "scene": "review-diff",
                        "backend": "codex",
                        "model": "gpt-5.4-mini",
                        "family": "openai",
                        "ok": True,
                        "signals": {"verdict": "PASS", "high": 0, "medium": 0, "low": 1},
                        "duration_ms": 1410,
                        "cost_usd": 0.0063,
                        "shielded_tokens": 7100,
                        "trace_path": f"{td}/trace-b.log",
                        "text": "NO_ISSUES_FOUND\n[LOW] Minor loop allocation",
                    },
                ],
            )
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_AUDIT_PATH": str(audit_p)}):
                council._append_council_audit_event(res, work_dir="/tmp/private-project")

            self.assertTrue(res.council_id.startswith("cnc_"))
            raw_events, skipped = audit.read_audit_events(audit_p)
            self.assertEqual(skipped, 0)
            self.assertEqual(len(raw_events), 1)
            self.assertEqual(raw_events[0]["event"], "council")
            # Ensure compute_stats_from_events does NOT double-count council summary as a run
            stats = audit.compute_stats_from_events(raw_events, audit_path=audit_p)
            self.assertEqual(stats["runs_total"], 0)

            local_runs = ui_polish.collect_council_runs(raw_events, access_context="local")
            self.assertEqual(len(local_runs), 1)
            self.assertTrue(local_runs[0]["disagreement"])
            self.assertEqual(local_runs[0]["totals"]["high"], 1)
            self.assertEqual(local_runs[0]["totals"]["medium"], 1)
            self.assertEqual(local_runs[0]["totals"]["low"], 1)
            self.assertNotIn("sk-testsecret", local_runs[0]["members"][0]["excerpt"])
            self.assertEqual(local_runs[0]["members"][0]["trace_name"], "trace-a.log")

            remote_runs = ui_polish.collect_council_runs(raw_events, access_context="remote")
            self.assertTrue(remote_runs[0]["repo"].startswith("repo#"))
            self.assertEqual(remote_runs[0]["members"][0]["trace_name"], "")


class TestHostStatusAndBuilder(unittest.TestCase):
    def test_build_init_host_command_validation_and_quoting(self) -> None:
        cmd = ui_polish.build_init_host_command(
            "cursor",
            hook_profile="subagent-only",
            include_plan=True,
            include_exec=False,
            model="fast",
            project_rules="my repo/rules",
        )
        self.assertIn("init-host cursor", cmd)
        self.assertIn("--hook-profile subagent-only", cmd)
        self.assertIn("--include-plan", cmd)
        self.assertNotIn("--include-exec", cmd)
        self.assertIn("--model fast", cmd)
        self.assertIn("--project-rules 'my repo/rules'", cmd)

        with self.assertRaises(ValueError):
            ui_polish.build_init_host_command("evil-host")
        with self.assertRaises(ValueError):
            ui_polish.build_init_host_command("codex", model="bad;rm -rf /")
        with self.assertRaises(ValueError):
            ui_polish.build_init_host_command("cursor", project_rules="../escape")

    def test_collect_host_status_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = pathlib.Path(td) / "cfg"
            home_dir = pathlib.Path(td) / "home"
            cfg_dir.mkdir()
            home_dir.mkdir()
            res = ui_polish.collect_host_status(config_dir=cfg_dir, home_dir=home_dir)
            self.assertEqual(len(res["hosts"]), 4)
            self.assertEqual(res["configured_count"], 0)
            for row in res["hosts"]:
                self.assertEqual(row["status"], "not_installed")
                self.assertIn(row["host"], row["recommended_cmd"])


class TestStorageCleanupExportRestore(unittest.TestCase):
    def test_cleanup_protects_active_jobs_prompt_cache_and_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            sdir = root / "state"
            ldir = root / "logs"
            jdir = sdir / "jobs"
            sdir.mkdir()
            ldir.mkdir()
            jdir.mkdir()

            old_ts = time.time() - 15 * 86400

            # Stale completed job -> should be cleaned
            stale_job = jdir / "job_stale.json"
            stale_job.write_text(json.dumps({"job_id": "job_stale", "status": "done"}), encoding="utf-8")
            os.utime(stale_job, (old_ts, old_ts))

            # Active/resumable needs_input job -> MUST be protected even when old
            active_job = jdir / "job_active.json"
            active_job.write_text(
                json.dumps({"job_id": "job_active", "status": "needs_input", "trace_path": str(ldir / "active_trace.log")}),
                encoding="utf-8",
            )
            os.utime(active_job, (old_ts, old_ts))

            # Prompt cache lease -> MUST protect leased trace
            (sdir / "prompt_cache.json").write_text(
                json.dumps({"entries": {"k1": {"trace_path": str(ldir / "leased_trace.log")}}}),
                encoding="utf-8",
            )

            # Traces: one stale, one active-referenced, one leased, one symlink
            stale_trace = ldir / "old_trace.log"
            stale_trace.write_text("stale log content", encoding="utf-8")
            os.utime(stale_trace, (old_ts, old_ts))

            active_trace = ldir / "active_trace.log"
            active_trace.write_text("active log content", encoding="utf-8")
            os.utime(active_trace, (old_ts, old_ts))

            leased_trace = ldir / "leased_trace.log"
            leased_trace.write_text("leased log content", encoding="utf-8")
            os.utime(leased_trace, (old_ts, old_ts))

            outside = root / "outside.txt"
            outside.write_text("do not delete", encoding="utf-8")
            sym_trace = ldir / "sym.log"
            os.symlink(outside, sym_trace)

            # Dry run first
            dry = ui_polish.cleanup_storage(state_dir=sdir, log_dir=ldir, older_than_days=7, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["deleted_traces"], 1)
            self.assertEqual(dry["deleted_sessions"], 1)
            self.assertEqual(dry["skipped_symlinks"], 1)
            self.assertTrue(stale_trace.exists())
            self.assertTrue(stale_job.exists())

            # Real run
            real = ui_polish.cleanup_storage(state_dir=sdir, log_dir=ldir, older_than_days=7, dry_run=False)
            self.assertTrue(real["ok"])
            self.assertEqual(real["deleted_traces"], 1)
            self.assertEqual(real["deleted_sessions"], 1)
            self.assertEqual(real["protected_active_jobs"], 1)
            self.assertFalse(stale_trace.exists())
            self.assertFalse(stale_job.exists())
            self.assertTrue(active_job.exists())
            self.assertTrue(active_trace.exists())
            self.assertTrue(leased_trace.exists())
            self.assertTrue(outside.exists())

            # Symlinked log_dir itself must be hard-rejected
            sym_ldir = root / "sym_logs"
            os.symlink(ldir, sym_ldir)
            with self.assertRaises(ValueError):
                ui_polish.cleanup_storage(state_dir=sdir, log_dir=sym_ldir, older_than_days=7)

    def test_export_sanitized_config_allowlist_and_remote_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            cfg_p = root / "config.json"
            pol_p = root / "guard_policy.json"
            cfg_p.write_text(
                json.dumps({
                    "default_backend": "api",
                    "role_pool": {"worker": ["api:deepseek-chat"]},
                    "backends": {
                        "api": {
                            "provider": "openai",
                            "base_url": "http://192.168.1.50:8080/v1",
                            "api_key_env": "MY_API_KEY",
                            "api_key": "sk-raw-secret-1234567890123456",
                            "model": "deepseek-chat",
                        },
                        "custom": {
                            "cmd": ["/usr/local/bin/my-secret-tool", "--flag"],
                            "model": "custom-1",
                        },
                    },
                    "peers": {
                        "clients": [{"peer_id": "laptop", "token_sha256": "a" * 64}],
                        "remotes": {
                            "mac-mini": {
                                "url": "http://10.0.0.5:8766",
                                "peer_id": "mac-mini",
                                "token_env": "AO_PEER_TOKEN",
                                "token": "raw-peer-token-must-never-leak",
                                "default_model": "gpt-5.4-mini",
                            }
                        },
                    },
                    "unknown_secret_blob": "sk-unknown1234567890abcdef",
                }),
                encoding="utf-8",
            )
            pol_p.write_text(
                json.dumps({
                    "default": {"profile": "balanced"},
                    "workspaces": {"/Users/alice/secret-repo": {"profile": "prose"}},
                }),
                encoding="utf-8",
            )

            loc = ui_polish.export_sanitized_config(config_path=cfg_p, policy_path=pol_p, access_context="local")
            self.assertTrue(loc["ok"])
            self.assertNotIn("custom", loc["config"].get("backends", {}))
            self.assertNotIn("clients", loc["config"].get("peers", {}))
            self.assertNotIn("unknown_secret_blob", loc["config"])
            self.assertNotIn("api_key", loc["config"]["backends"]["api"])
            self.assertEqual(loc["config"]["backends"]["api"]["api_key_env"], "MY_API_KEY")
            self.assertNotIn("token", loc["config"]["peers"]["remotes"]["mac-mini"])
            self.assertEqual(loc["config"]["peers"]["remotes"]["mac-mini"]["token_env"], "AO_PEER_TOKEN")

            rem = ui_polish.export_sanitized_config(config_path=cfg_p, policy_path=pol_p, access_context="remote")
            self.assertTrue(rem["redacted_for_remote"])
            self.assertIn("gw#", rem["config"]["backends"]["api"]["base_url"])
            self.assertNotIn("192.168.1.50", json.dumps(rem))
            self.assertNotIn("10.0.0.5", json.dumps(rem))
            self.assertNotIn("/Users/alice/secret-repo", json.dumps(rem))
            ws_keys = list((rem["guard_policy"].get("workspaces") or {}).keys())
            self.assertTrue(ws_keys and ws_keys[0].startswith("ws#"))

    def test_restore_config_backup_guards_and_journal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            sdir = root / "state"
            sdir.mkdir()
            cfg_p = root / "custom_cfg.json"
            cfg_p.write_text(
                json.dumps({
                    "default_backend": "api",
                    "backends": {"custom": {"cmd": ["echo", "safe"]}},
                }),
                encoding="utf-8",
            )

            # 1) Reject mismatched filename (anchored to custom_cfg.json)
            wrong_bak = root / "config.json.bak.20270101T010101Z"
            wrong_bak.write_text(json.dumps({"default_backend": "codex"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                ui_polish.restore_config_backup(wrong_bak.name, config_path=cfg_p, state_dir=sdir)

            # 2) Reject symlinked backup
            real_bak = root / "outside.json"
            real_bak.write_text(json.dumps({"default_backend": "codex"}), encoding="utf-8")
            sym_bak = root / "custom_cfg.json.bak.20270101T010102Z"
            os.symlink(real_bak, sym_bak)
            with self.assertRaises(ValueError):
                ui_polish.restore_config_backup(sym_bak.name, config_path=cfg_p, state_dir=sdir)

            # 3) Reject raw secret inside backup
            sec_bak = root / "custom_cfg.json.bak.20270101T010103Z"
            sec_bak.write_text(
                json.dumps({"backends": {"api": {"api_key": "sk-live-secret-1234567890"}}}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                ui_polish.restore_config_backup(sec_bak.name, config_path=cfg_p, state_dir=sdir)

            # 4) Reject backends.custom diff over HTTP (PermissionError -> 403)
            rce_bak = root / "custom_cfg.json.bak.20270101T010104Z"
            rce_bak.write_text(
                json.dumps({"backends": {"custom": {"cmd": ["sh", "-c", "evil"]}}}),
                encoding="utf-8",
            )
            with self.assertRaises(PermissionError):
                ui_polish.restore_config_backup(rce_bak.name, config_path=cfg_p, state_dir=sdir)

            # 5) Valid restore preserving backends.custom creates pre-restore backup & journal entry
            ok_bak = root / "custom_cfg.json.bak.20270101T010105Z"
            ok_bak.write_text(
                json.dumps({
                    "default_backend": "codex",
                    "backends": {"custom": {"cmd": ["echo", "safe"]}},
                }),
                encoding="utf-8",
            )
            res = ui_polish.restore_config_backup(ok_bak.name, config_path=cfg_p, state_dir=sdir)
            self.assertTrue(res["ok"])
            self.assertEqual(res["restored_from"], ok_bak.name)
            self.assertTrue(res["pre_restore_backup"].startswith("custom_cfg.json.bak."))
            self.assertTrue(res["tx_id"])
            restored = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertEqual(restored["default_backend"], "codex")
            self.assertTrue((root / res["pre_restore_backup"]).is_file())


class TestSlice2HttpEndpointsAndRemoteLock(unittest.TestCase):
    def test_http_endpoints_local_and_remote_locks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            sdir = root / "state"
            ldir = root / "logs"
            cdir = root / "cfg"
            sdir.mkdir()
            ldir.mkdir()
            cdir.mkdir()
            cfg_p = cdir / "config.json"
            cfg_p.write_text(
                json.dumps({
                    "default_backend": "api",
                    "backends": {"api": {"provider": "openai", "base_url": "http://10.1.2.3:8080/v1", "api_key_env": "KEY_ENV"}},
                }),
                encoding="utf-8",
            )
            bak_p = cdir / "config.json.bak.20270101T020202Z"
            bak_p.write_text(json.dumps({"default_backend": "codex"}), encoding="utf-8")

            web_key = "TestWebKey0123456789abcdefghijklmnopqrstuvwxyz"
            server, token = ui.create_dashboard_server(
                host="127.0.0.1",
                port=0,
                state_dir=sdir,
                log_dir=ldir,
                config_dir=cdir,
                lan=True,
                public_url="https://dashboard.example.test",
                trust_proxy=True,
                allow_hosts=("dashboard.example.test",),
                web_key_env={"AGENT_OFFLOAD_WEB_KEY": web_key},
            )
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # Local GET /api/config/export
                req = urllib.request.Request(
                    f"{base}/api/config/export",
                    headers={"X-Offload-Token": token},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertFalse(data["redacted_for_remote"])

                # Local POST /api/storage/cleanup (dry_run)
                req2 = urllib.request.Request(
                    f"{base}/api/storage/cleanup",
                    data=json.dumps({"older_than_days": 7, "dry_run": True}).encode("utf-8"),
                    headers={
                        "X-Offload-Token": token,
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=5) as resp:
                    c_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(c_res["ok"])
                self.assertTrue(c_res["dry_run"])

                # Remote context via trusted proxy headers: verify L1 routes return 403 remote_privilege_locked
                login_req = urllib.request.Request(
                    f"{base}/api/auth/login",
                    data=json.dumps({"key": web_key}).encode("utf-8"),
                    headers={
                        "Host": "dashboard.example.test",
                        "Origin": "https://dashboard.example.test",
                        "X-Forwarded-For": "203.0.113.42",
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-Host": "dashboard.example.test",
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(login_req, timeout=5) as resp:
                    cookie_hdr = resp.headers.get("Set-Cookie", "")
                    login_body = json.loads(resp.read().decode("utf-8"))
                sess_cookie = cookie_hdr.split(";", 1)[0]
                _ok, csrf = ui_auth.verify_remote_session(sess_cookie.split("=", 1)[1], web_key.encode("utf-8"))
                self.assertTrue(_ok)

                # Remote GET /api/config/export -> 200 redacted
                rem_exp_req = urllib.request.Request(
                    f"{base}/api/config/export",
                    headers={
                        "Host": "dashboard.example.test",
                        "X-Forwarded-For": "203.0.113.42",
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-Host": "dashboard.example.test",
                        "Cookie": sess_cookie,
                    },
                )
                with urllib.request.urlopen(rem_exp_req, timeout=5) as resp:
                    rem_exp = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(rem_exp["redacted_for_remote"])
                self.assertNotIn("10.1.2.3", json.dumps(rem_exp))

                # Remote POST /api/storage/cleanup -> 403 remote_privilege_locked
                for ep, payload in (
                    ("/api/storage/cleanup", {"older_than_days": 7, "dry_run": True}),
                    ("/api/config/restore-backup", {"backup_name": bak_p.name}),
                ):
                    r_mut = urllib.request.Request(
                        f"{base}{ep}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={
                            "Host": "dashboard.example.test",
                            "Origin": "https://dashboard.example.test",
                            "X-Forwarded-For": "203.0.113.42",
                            "X-Forwarded-Proto": "https",
                            "X-Forwarded-Host": "dashboard.example.test",
                            "Content-Type": "application/json",
                            "Cookie": sess_cookie,
                            "X-Offload-Token": csrf,
                        },
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(r_mut, timeout=5)
                    self.assertEqual(ctx.exception.code, 403, f"Expected 403 on remote {ep}")
                    err_body = json.loads(ctx.exception.read().decode("utf-8"))
                    self.assertEqual(err_body.get("error"), "remote_privilege_locked")
            finally:
                server.shutdown()
                server.server_close()

    def test_ui_auth_policy_and_template_contracts(self) -> None:
        self.assertEqual(ui_auth.resolve_endpoint_tier("GET", "/api/config/export"), "read_safe")
        self.assertEqual(ui_auth.resolve_endpoint_tier("POST", "/api/storage/cleanup"), "local_only")
        self.assertEqual(ui_auth.resolve_endpoint_tier("POST", "/api/config/restore-backup"), "local_only")
        self.assertIn("storage_cleanup", ui_auth.LOCKED_REMOTE_ACTION_GROUPS)
        self.assertIn("config_restore_backup", ui_auth.LOCKED_REMOTE_ACTION_GROUPS)

        html = ui_template.render_dashboard_html("tok123", csp_nonce="nonce123")
        self.assertIn('id="cmdPaletteOverlay"', html)
        self.assertIn('id="view-councils"', html)
        self.assertIn('id="hostStatusBody"', html)
        self.assertIn('id="storageHygieneBody"', html)
        self.assertIn('id="shareRoiBtn"', html)
        self.assertNotIn("<foreignObject", html)


if __name__ == "__main__":
    unittest.main()
