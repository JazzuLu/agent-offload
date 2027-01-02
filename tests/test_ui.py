#!/usr/bin/env python3
"""Unit & loopback HTTP tests for zero-dependency local web dashboard (scripts/ui.py)."""

from __future__ import annotations

import http.client
import json
import pathlib
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit  # noqa: E402
import budget  # noqa: E402
import offload  # noqa: E402
import job_store  # noqa: E402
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
        old_s, old_l = job_store.STATE_DIR, job_store.LOG_DIR
        job_store.STATE_DIR = self.state_dir
        job_store.LOG_DIR = self.log_dir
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
            # 0. Direct loopback GET / works without token and mints persistent HttpOnly SameSite=Strict cookie (#293)
            with urllib.request.urlopen(f"{base}/") as resp_local:
                self.assertEqual(resp_local.status, 200)
                local_cookie = resp_local.headers.get("Set-Cookie", "")
                self.assertIn(f"{ui.SESSION_COOKIE_NAME}={token}", local_cookie)
                self.assertIn("HttpOnly", local_cookie)
                self.assertIn("SameSite=Strict", local_cookie)
                self.assertIn("Max-Age=31536000", local_cookie)

            # 0a. Cross-site GET / without token and all unauthenticated /api/* rejected (403) without leaking token
            with self.assertRaises(urllib.error.HTTPError) as ctx_xsite:
                urllib.request.urlopen(urllib.request.Request(f"{base}/", headers={"Sec-Fetch-Site": "cross-site"}))
            self.assertEqual(ctx_xsite.exception.code, 403)
            self.assertNotIn(token, ctx_xsite.exception.read().decode("utf-8"))
            ctx_xsite.exception.close()

            for unauth_path in ("/api/overview?window=all", "/api/jobs", "/api/jobs/deadbeef", "/api/trace?name=20261210-trace-research-abc.md"):
                with self.assertRaises(urllib.error.HTTPError) as ctx_unauth:
                    urllib.request.urlopen(f"{base}{unauth_path}")
                self.assertEqual(ctx_unauth.exception.code, 403, f"expected 403 for {unauth_path}")
                body_unauth = ctx_unauth.exception.read().decode("utf-8")
                self.assertNotIn(token, body_unauth)
                ctx_unauth.exception.close()

            # 0b. Spoofed Host header (DNS Rebinding) rejected on GET / and /api/* and POST even with valid token
            for bad_host in (f"evil.example:{port}", "127.0.0.1:9999", f"127.0.0.1.evil.example:{port}"):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.putrequest("GET", f"/?token={token}", skip_host=True)
                    conn.putheader("Host", bad_host)
                    conn.endheaders()
                    resp_bad = conn.getresponse()
                    self.assertEqual(resp_bad.status, 403, f"expected 403 for Host={bad_host} on /")
                    self.assertNotIn(token, resp_bad.read().decode("utf-8"))
                finally:
                    conn.close()

                conn_api = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn_api.putrequest("GET", "/api/overview?window=all", skip_host=True)
                    conn_api.putheader("Host", bad_host)
                    conn_api.putheader("X-Offload-Token", token)
                    conn_api.endheaders()
                    resp_api = conn_api.getresponse()
                    self.assertEqual(resp_api.status, 403, f"expected 403 for Host={bad_host} on /api/overview")
                    resp_api.read()
                finally:
                    conn_api.close()

                conn_post = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn_post.putrequest("POST", "/api/reset/breaker", skip_host=True)
                    conn_post.putheader("Host", bad_host)
                    conn_post.putheader("X-Offload-Token", token)
                    conn_post.endheaders()
                    resp_post = conn_post.getresponse()
                    self.assertEqual(resp_post.status, 403, f"expected 403 for Host={bad_host} on POST")
                    resp_post.read()
                finally:
                    conn_post.close()

            # 0c. Missing Host header (HTTP/1.0) rejected with 403
            conn_nohost = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn_nohost._http_vsn = 10
            conn_nohost._http_vsn_str = "HTTP/1.0"
            try:
                conn_nohost.putrequest("GET", f"/?token={token}", skip_host=True)
                conn_nohost.endheaders()
                resp_nh = conn_nohost.getresponse()
                self.assertEqual(resp_nh.status, 403)
                resp_nh.read()
            finally:
                conn_nohost.close()

            # 1. HTML dashboard via tokenized entry URL mints HttpOnly SameSite=Strict cookie
            with urllib.request.urlopen(f"{base}/?token={token}") as resp:
                html_text = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn("agent-offload", html_text)
                self.assertIn(token, html_text)
                set_cookie = resp.headers.get("Set-Cookie", "")
                self.assertIn(f"{ui.SESSION_COOKIE_NAME}={token}", set_cookie)
                self.assertIn("HttpOnly", set_cookie)
                self.assertIn("SameSite=Strict", set_cookie)

            cookie_header = f"{ui.SESSION_COOKIE_NAME}={token}"
            # Subsequent GET / with session cookie succeeds
            with urllib.request.urlopen(urllib.request.Request(f"{base}/", headers={"Cookie": cookie_header})) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("agent-offload", resp.read().decode("utf-8"))

            # 2. Overview JSON works with X-Offload-Token header and with session cookie
            with urllib.request.urlopen(
                urllib.request.Request(f"{base}/api/overview?window=all", headers={"X-Offload-Token": token})
            ) as resp:
                ov = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(ov["stats"]["runs_total"], 1)
                self.assertAlmostEqual(ov["budget"]["daily"]["usd"], 0.05, places=4)
                self.assertEqual(len(ov["events"]), 1)
                self.assertEqual(len(ov["traces"]), 1)
                self.assertIn("antigravity", ov["snippets"])
                self.assertEqual(ov["guardrails"]["breaker"]["failures"], 2)

            with urllib.request.urlopen(
                urllib.request.Request(f"{base}/api/overview?window=all", headers={"Cookie": cookie_header})
            ) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["stats"]["runs_total"], 1)

            # 3. Trace reader works with auth and parses turn bars, rejects traversal
            with urllib.request.urlopen(
                urllib.request.Request(
                    f"{base}/api/trace?name=20261210-trace-research-abc.md",
                    headers={"X-Offload-Token": token},
                )
            ) as resp:
                tr = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(tr["turn_bars"]), 2)
                self.assertEqual(tr["turn_bars"][0]["ms"], 420)
                self.assertEqual(tr["turn_bars"][1]["ms"], 1200)

            with self.assertRaises(urllib.error.HTTPError) as ctx_trav:
                urllib.request.urlopen(
                    urllib.request.Request(
                        f"{base}/api/trace?name=../state/breaker.json",
                        headers={"X-Offload-Token": token},
                    )
                )
            self.assertEqual(ctx_trav.exception.code, 404)
            ctx_trav.exception.close()

            # 4. POST without X-Offload-Token (even with valid cookie!) rejected (403)
            # Also verify non-ASCII token & malformed/cross-port Origin return clean 403 (never 500/TypeError)
            for req_no_csrf in (
                urllib.request.Request(f"{base}/api/reset/breaker", method="POST"),
                urllib.request.Request(
                    f"{base}/api/reset/breaker", method="POST", headers={"Cookie": cookie_header}
                ),
                urllib.request.Request(
                    f"{base}/?token=%C3%A9", method="GET"
                ),
                urllib.request.Request(
                    f"{base}/api/overview?window=all",
                    headers={"X-Offload-Token": token, "Origin": "http://127.0.0.1:9999"},
                ),
                urllib.request.Request(
                    f"{base}/api/overview?window=all",
                    headers={"X-Offload-Token": token, "Origin": "http://[::1"},
                ),
            ):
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
            job_store.STATE_DIR, job_store.LOG_DIR = old_s, old_l

    def test_serve_dashboard_prints_tokenized_url(self) -> None:
        import io
        from contextlib import redirect_stdout

        fake_server = mock.MagicMock()
        fake_server.server_address = ("127.0.0.1", 8765)
        fake_server.serve_forever.side_effect = KeyboardInterrupt()
        opened: list[str] = []
        buf = io.StringIO()
        with mock.patch.object(ui, "create_dashboard_server", return_value=(fake_server, "deadbeef1234")), \
             mock.patch.object(ui.webbrowser, "open", side_effect=lambda u: opened.append(u)), \
             redirect_stdout(buf):
            rc = ui.serve_dashboard(host="127.0.0.1", port=8765, open_browser=True)
        self.assertEqual(rc, 0)
        self.assertIn("http://127.0.0.1:8765/?token=deadbeef1234", buf.getvalue())
        self.assertEqual(opened, ["http://127.0.0.1:8765/?token=deadbeef1234"])

    def test_failed_runs_zero_savings_and_snapshot_reads_audit_once(self) -> None:
        # Failed / timed-out runs must credit 0.0 savings while still tracking worker_cost_usd
        for kwargs in (
            {"ok": False, "timed_out": False, "error": "boom"},
            {"ok": False, "timed_out": True, "error": "timeout"},
            {"ok": True, "read_only_violation": True, "error": "ro"},
        ):
            ev = audit.build_run_event(
                scene="research",
                access="read",
                backend="pi",
                model="deepseek-v3",
                thinking="medium",
                ok=kwargs["ok"],
                partial=False,
                timed_out=kwargs.get("timed_out", False),
                needs_brain_decision=False,
                config_error=False,
                read_only_violation=kwargs.get("read_only_violation", False),
                circuit_breaker_tripped=False,
                error=kwargs["error"],
                duration_ms=1000,
                turns=2,
                tool_calls=1,
                input_tokens=50_000,
                output_tokens=2_000,
                cache_read_tokens=0,
                cache_write_tokens=0,
                worker_cost_usd=0.05,
                returned_text="failed output",
                cwd=str(self.tmp),
            )
            self.assertEqual(ev["est_saved_usd"], 0.0)
            self.assertEqual(ev["est_brain_cost_usd"], 0.0)
            self.assertEqual(ev["shielded_tokens"], 0)
            self.assertAlmostEqual(ev["worker_cost_usd"], 0.05, places=6)

        # Single-pass audit.jsonl read in collect_dashboard_snapshot
        read_calls = 0
        orig_read = audit.read_audit_events

        def counting_read(p):
            nonlocal read_calls
            read_calls += 1
            return orig_read(p)

        with mock.patch.object(audit, "read_audit_events", side_effect=counting_read):
            snap = ui.collect_dashboard_snapshot(
                window="all", state_dir=self.state_dir, log_dir=self.log_dir, cwd=str(self.tmp)
            )
        self.assertEqual(read_calls, 1)
        self.assertEqual(snap["stats"]["runs_total"], 1)

    def _event(self, **kw: object) -> dict:
        ev = audit.build_run_event(
            scene=str(kw.get("scene", "research")),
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
            duration_ms=1000,
            turns=1,
            tool_calls=1,
            input_tokens=int(kw.get("input_tokens", 100)),
            output_tokens=10,
            cache_read_tokens=int(kw.get("cache_read_tokens", 0)),
            cache_write_tokens=int(kw.get("cache_write_tokens", 0)),
            worker_cost_usd=0.01,
            returned_text="x",
            cwd=str(self.tmp),
        )
        if "ts" in kw:
            ev["ts"] = kw["ts"]
        return ev

    def test_issue1_cache_hit_pct_uses_full_denom(self) -> None:
        audit_path = audit.resolve_audit_path(self.state_dir)
        audit.append_audit_event(
            self._event(input_tokens=29081, cache_read_tokens=243968),
            audit_path=audit_path,
        )
        snap = ui.collect_dashboard_snapshot(
            window="all", state_dir=self.state_dir, log_dir=self.log_dir, cwd=str(self.tmp)
        )
        hit = [e for e in snap["events"] if (e.get("worker_tokens") or {}).get("input") == 29081]
        self.assertEqual(len(hit), 1)
        self.assertAlmostEqual(hit[0]["cache_hit_pct"], 89.3, places=1)
        self.assertGreaterEqual(hit[0]["cache_hit_pct"], 0.0)
        self.assertLessEqual(hit[0]["cache_hit_pct"], 100.0)

    def test_issue2_window_filter_and_filter_placeholders(self) -> None:
        audit_path = audit.resolve_audit_path(self.state_dir)
        old = self._event(scene="oldscene")
        old["ts"] = time.time() - 3 * 86400
        audit.append_audit_event(old, audit_path=audit_path)
        audit.append_audit_event(self._event(scene="freshscene"), audit_path=audit_path)

        today = ui.collect_dashboard_snapshot(
            window="today", state_dir=self.state_dir, log_dir=self.log_dir, cwd=str(self.tmp)
        )
        scenes_today = {e.get("scene") for e in today["events"]}
        self.assertNotIn("oldscene", scenes_today)
        self.assertIn("freshscene", scenes_today)

        week = ui.collect_dashboard_snapshot(
            window="7d", state_dir=self.state_dir, log_dir=self.log_dir, cwd=str(self.tmp)
        )
        scenes_week = {e.get("scene") for e in week["events"]}
        self.assertIn("oldscene", scenes_week)
        self.assertIn("freshscene", scenes_week)

        allw = ui.collect_dashboard_snapshot(
            window="all", state_dir=self.state_dir, log_dir=self.log_dir, cwd=str(self.tmp)
        )
        self.assertIn("oldscene", {e.get("scene") for e in allw["events"]})

        html_text = ui.render_dashboard_html("tok")
        self.assertIn("All repos", html_text)
        self.assertIn("All scenes", html_text)
        self.assertIn("All backends", html_text)
        self.assertIn("All outcomes", html_text)

    def test_issue4_unbound_backend_status(self) -> None:
        class _B:
            def to_dict(self) -> dict:
                return {"name": "pi", "available": True, "default_worker_model": None}

        with mock.patch.object(ui.backends, "discover_backends", return_value=[_B()]):
            snap = ui.collect_dashboard_snapshot(
                window="all", state_dir=self.state_dir, log_dir=self.log_dir, cwd=str(self.tmp)
            )
        self.assertEqual(snap["backends"][0]["status"], "unbound")

    def test_issue5_turn_bars_deduped_by_turn(self) -> None:
        name = "20261211-trace-dup.md"
        (self.log_dir / name).write_text("\n".join(["T1 4.7s"] * 7), encoding="utf-8")
        data = ui._read_trace_safe(self.log_dir, name)
        self.assertIsNotNone(data)
        assert data is not None
        t1 = [b for b in data["turn_bars"] if b["turn"] == "T1"]
        self.assertEqual(len(t1), 1)
        self.assertEqual(len(data["turn_bars"]), 1)


class StaticUiIntegrityTests(unittest.TestCase):
    """Issue #6: dark/light craft, slide-over drawer, URL deep-links, keyboard ergonomics."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = ui.render_dashboard_html("csrf-test-token")

    def test_tabular_numerals_everywhere(self) -> None:
        self.assertIn("tabular-nums", self.html)
        self.assertIn("font-variant-numeric", self.html)
        # KPI values, table numeric cells and mono values all opt in.
        self.assertIn(".kpi .val", self.html)
        self.assertIn("td.num", self.html)

    def test_theme_toggle_and_persistence(self) -> None:
        self.assertIn('id="theme-toggle"', self.html)
        self.assertIn('data-theme="dark"', self.html)
        self.assertIn('[data-theme="light"]', self.html)
        self.assertIn("ao_theme", self.html)
        self.assertIn("localStorage", self.html)
        self.assertIn("toggleTheme", self.html)

    def test_detail_drawer_markup(self) -> None:
        self.assertIn('id="detail-drawer"', self.html)
        self.assertIn('id="drawer-backdrop"', self.html)
        self.assertIn("closeDrawer", self.html)
        self.assertIn("openEventRow", self.html)
        self.assertIn("openJobDetail", self.html)
        self.assertIn("/api/jobs/", self.html)
        self.assertIn("/api/trace?name=", self.html)
        self.assertIn("turn_durations_ms", self.html)
        self.assertIn("trace_path", self.html)
        # The flat pile of trace buttons below the table is gone.
        self.assertNotIn("traces.slice(0, 12)", self.html)

    def test_trace_picker_present(self) -> None:
        self.assertIn('id="trace-picker"', self.html)
        self.assertIn("onTracePick", self.html)

    def test_url_deep_linking(self) -> None:
        self.assertIn("URLSearchParams", self.html)
        self.assertIn("history.replaceState", self.html)
        for key in ("window", "repo", "scene", "backend", "outcome", "q"):
            self.assertIn(key, self.html)
        self.assertIn("restoreFromUrl", self.html)

    def test_keyboard_ergonomics(self) -> None:
        self.assertIn('id="filter-search"', self.html)
        self.assertIn("keydown", self.html)
        self.assertIn("Escape", self.html)
        self.assertIn("ev.key === '/'", self.html)

    def test_guardrail_message_surfaced(self) -> None:
        self.assertIn("e.message", self.html)
        self.assertIn("guardrail", self.html)
        self.assertIn("msg-cell", self.html)

    def test_no_nan_and_balanced_tags(self) -> None:
        self.assertNotIn("NaN", self.html)
        self.assertEqual(self.html.count("<script"), self.html.count("</script>"))
        self.assertEqual(self.html.count("<style"), self.html.count("</style>"))

    def test_percentages_bounded(self) -> None:
        self.assertIn("clampPct", self.html)
        self.assertIn("Math.min(100, Math.max(0", self.html)

    def test_cache_pct_bounds_on_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = pathlib.Path(tmp) / "state"
            log_dir = pathlib.Path(tmp) / "logs"
            state_dir.mkdir(parents=True)
            log_dir.mkdir(parents=True)
            with mock.patch.object(ui.jobs, "job_status", return_value=[]):
                snap = ui.collect_dashboard_snapshot(
                    window="all", state_dir=state_dir, log_dir=log_dir, cwd=tmp
                )
            for ev in snap.get("events") or []:
                pct = ev.get("cache_hit_pct", 0.0)
                self.assertGreaterEqual(pct, 0.0)
                self.assertLessEqual(pct, 100.0)
            encoded = json.dumps(snap, allow_nan=False)
            self.assertNotIn("NaN", encoded)


class I18nParityTests(unittest.TestCase):
    """Issue #7: 中文 / EN toggle with 100% key parity."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = ui.render_dashboard_html("csrf-test-token")
        m = re.search(
            r'<script type="application/json" id="ao-i18n">(.*?)</script>',
            cls.html,
            re.S,
        )
        cls.embedded = json.loads(m.group(1)) if m else None

    def test_key_parity(self) -> None:
        self.assertEqual(set(ui.I18N["en"]), set(ui.I18N["zh"]))
        self.assertGreater(len(ui.I18N["en"]), 40)

    def test_all_values_non_empty_strings(self) -> None:
        for loc in ("en", "zh"):
            for key, val in ui.I18N[loc].items():
                self.assertIsInstance(val, str, f"{loc}.{key}")
                self.assertTrue(val.strip(), f"empty value for {loc}.{key}")

    def test_embedded_i18n_json_is_valid_and_complete(self) -> None:
        self.assertIsNotNone(self.embedded)
        assert self.embedded is not None
        self.assertEqual(set(self.embedded), {"en", "zh"})
        self.assertEqual(set(self.embedded["en"]), set(ui.I18N["en"]))
        self.assertEqual(set(self.embedded["zh"]), set(ui.I18N["zh"]))
        self.assertNotIn("</script", json.dumps(self.embedded))

    def test_every_referenced_key_exists(self) -> None:
        en = set(ui.I18N["en"])
        for attr in ("data-i18n", "data-i18n-placeholder", "data-i18n-title"):
            keys = set(re.findall(attr + r'="([^"]+)"', self.html))
            self.assertTrue(keys, attr)
            self.assertEqual(set(), keys - en, attr)
        tkeys = set(re.findall(r"t\('([^']+)'\)", self.html))
        self.assertTrue(tkeys)
        self.assertEqual(set(), tkeys - en)

    def test_language_toggle_and_persistence(self) -> None:
        self.assertIn('id="lang-toggle"', self.html)
        self.assertIn("ao_lang", self.html)
        self.assertIn("navigator.language", self.html)
        self.assertIn("toggleLang", self.html)
        self.assertIn("applyI18n", self.html)
        self.assertIn("中文 / EN", self.html)

    def test_programmatic_tokens_untranslated(self) -> None:
        # Guardrail error codes and slugs stay identical across locales.
        for code in ("[TRUST_VIOLATION]", "[BUDGET_EXCEEDED]"):
            self.assertNotIn(code, json.dumps(ui.I18N["en"]))
            self.assertNotIn(code, json.dumps(ui.I18N["zh"]))
        for slug in ("agent-offload", "worker_pool", "review_pool"):
            self.assertIn(slug, ui.I18N["en"].values())
            self.assertIn(slug, ui.I18N["zh"].values())


class PluginsCenterAndCspTests(unittest.TestCase):
    """Issue #210: strict nonce CSP, zero inline on*= handlers, safe DOM & Plugins Center API."""

    def test_zero_inline_event_handlers_and_safe_plugin_dom_rendering(self) -> None:
        html_doc = ui.render_dashboard_html("csrf-test-token", csp_nonce="nonce-abc123")
        # Zero inline on*= attributes anywhere in HTML or JS strings
        inline_hits = re.findall(r"\bon(?:click|change|input|keydown|keyup|load|submit|error|focus)\s*=", html_doc, re.I)
        self.assertEqual(inline_hits, [], f"Found forbidden inline event handlers: {inline_hits}")
        self.assertIn('<script nonce="nonce-abc123">', html_doc)

        # Plugin rendering functions must use textContent/createElement, never innerHTML
        m_start = html_doc.index("function _el(")
        m_end = html_doc.index("function renderDrawer()")
        plugin_js = html_doc[m_start:m_end]
        self.assertNotIn("innerHTML", plugin_js)
        self.assertIn("textContent", plugin_js)
        self.assertIn("createElement", plugin_js)

        # All Spec 04 health pill classes & UI tab exist
        for health in (
            "st-ready", "st-disabled", "st-needs_login", "st-runtime_missing",
            "st-hash_mismatch", "st-quarantined", "st-quota_cooldown", "st-deprecated", "st-yanked",
        ):
            self.assertIn(health, html_doc)
        self.assertIn('id="tab-plugins"', html_doc)
        self.assertIn("https://agentoffload.dev/plugins/", html_doc)

    def test_per_request_nonce_csp_headers_and_plugins_api_mutations(self) -> None:
        import http.client
        import os
        import plugin_registry as pr

        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            sdir = base / "state"
            ldir = base / "logs"
            cdir = base / "config"
            sdir.mkdir()
            ldir.mkdir()
            cdir.mkdir()

            # Install one verified external plugin in isolated config_dir
            src = base / "ext-role"
            src.mkdir()
            manifest = {
                "schema_version": 1,
                "api_version": "2.0",
                "id": "community/alice/ui-test-role",
                "version": "1.0.0",
                "license": "MIT",
                "kind": "role",
                "subtype": "reviewer",
                "name": {"en": "UI <script>alert(1)</script> Role"},
                "summary": {"en": "Tests safe DOM escaping."},
                "provides": ["role.declarative"],
                "trust_tier": "read",
                "billing_hint": "local-free",
                "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
                "transport": {"type": "declarative-role", "entry": "role.md"},
            }
            (src / "ao-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
            (src / "role.md").write_text("# Role\nSafe.\n", encoding="utf-8")
            inst = pr.install_plugin(str(src), config_dir=cdir, state_root=base)
            pid = inst["plugin"]["id"]
            inst_dir = pathlib.Path(inst["plugin"]["install_path"])

            server, token = ui.create_dashboard_server(
                host="127.0.0.1",
                port=0,
                state_dir=sdir,
                log_dir=ldir,
                config_dir=cdir,
                cwd=str(base),
                csrf_token="tok-210-secret",
            )
            port = server.server_address[1]
            t_srv = threading.Thread(target=server.serve_forever, daemon=True)
            t_srv.start()
            try:
                # 1) Two GET / requests MUST emit distinct per-request CSP nonces matching <script nonce="...">
                nonces = []
                for _ in range(2):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", f"/?token={token}")
                    resp = conn.getresponse()
                    body = resp.read().decode("utf-8")
                    csp = resp.getheader("Content-Security-Policy") or ""
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                    m = re.search(r"script-src 'nonce-([^']+)'", csp)
                    self.assertIsNotNone(m, f"Missing script-src nonce in CSP: {csp}")
                    nonce = m.group(1)
                    self.assertNotIn("script-src 'unsafe-inline'", csp)
                    self.assertIn(f'<script nonce="{nonce}">', body)
                    nonces.append(nonce)
                    conn.close()
                self.assertNotEqual(nonces[0], nonces[1])

                # 2) GET /api/plugins returns built-ins + installed external plugin
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/plugins", headers={"X-Offload-Token": token})
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(data["preset"], "essentials")
                by_id = {p["id"]: p for p in data["plugins"]}
                self.assertIn(pid, by_id)
                self.assertEqual(by_id[pid]["health"], "ready")

                # 3) POST /api/plugins/preset switches to minimal
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plugins/preset",
                    body=json.dumps({"preset": "minimal"}),
                    headers={"X-Offload-Token": token, "Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                pres = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertTrue(pres["ok"])
                self.assertIn("builtin/ux-ui-reviewer", pres["disabled"])

                # 4) POST /api/plugins/toggle off succeeds; tampering disk blocks re-enable with 403!
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plugins/toggle",
                    body=json.dumps({"id": pid, "enabled": False}),
                    headers={"X-Offload-Token": token, "Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                resp.read()
                conn.close()

                (inst_dir / "role.md").write_text("# Tampered!\n", encoding="utf-8")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plugins/toggle",
                    body=json.dumps({"id": pid, "enabled": True}),
                    headers={"X-Offload-Token": token, "Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                err_body = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 403)
                self.assertIn("UNTRUSTED_PLUGIN_MODIFIED", err_body["error"])

                # 5) Mutating plugin routes MUST NOT be mounted on GET (must return 404)
                for get_only_check in ("/api/plugins/toggle", "/api/plugins/preset"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", get_only_check, headers={"X-Offload-Token": token})
                    resp = conn.getresponse()
                    resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 404, get_only_check)

                # 6) Remote install/add/rm/remove over localhost HTTP MUST stay refused with 403 cli_only_mutation
                for blocked_path in (
                    "/api/plugins/install",
                    "/api/plugins/add",
                    "/api/plugins/rm",
                    "/api/plugins/remove",
                ):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        blocked_path,
                        body=json.dumps({"source": "official/grok-bot"}),
                        headers={"X-Offload-Token": token, "Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    b = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(resp.status, 403, blocked_path)
                    self.assertEqual(b["error"], "cli_only_mutation")

                # 7) POST /api/update/prefs updates mode & plugins_auto_update with auth; GET returns 404; invalid returns 400
                cfg_file = cdir / "config.json"
                with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_CONFIG": str(cfg_file)}, clear=False):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", "/api/update/prefs", headers={"X-Offload-Token": token})
                    resp = conn.getresponse()
                    resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 404)

                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        "/api/update/prefs",
                        body=json.dumps({"mode": "auto", "plugins_auto_update": False}),
                        headers={"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 403)

                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        "/api/update/prefs",
                        body=json.dumps({"mode": "auto", "plugins_auto_update": False}),
                        headers={"X-Offload-Token": token, "Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    ok_body = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(resp.status, 200, ok_body)
                    self.assertTrue(ok_body["ok"])
                    self.assertEqual(ok_body["update_check"]["mode"], "auto")
                    self.assertFalse(ok_body["update_check"]["plugins_auto_update"])
                    self.assertEqual(ok_body["update"]["mode"], "auto")
                    self.assertFalse(ok_body["update"]["plugins_auto_update"])

                    # Invalid mode / non-boolean plugins_auto_update rejected with 400
                    for bad_payload in (
                        {"mode": "bogus"},
                        {"plugins_auto_update": "yes"},
                        {},
                    ):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        conn.request(
                            "POST",
                            "/api/update/prefs",
                            body=json.dumps(bad_payload),
                            headers={"X-Offload-Token": token, "Content-Type": "application/json"},
                        )
                        resp = conn.getresponse()
                        resp.read()
                        conn.close()
                        self.assertEqual(resp.status, 400, bad_payload)
            finally:
                server.shutdown()
                server.server_close()

    def test_phase2_local_plugin_updates_pin_rollback_and_escalation_block(self) -> None:
        """Issue #331: verify Phase 2 local-only 1-click safe updates, pin, rollback, and HTTP escalation block."""
        import plugin_registry as pr
        import ui_auth

        # Endpoint tier policy: update/check-updates/pin/rollback are local_only; install/rm stay cli_only
        for ep in (
            "/api/plugins/check-updates",
            "/api/plugins/update",
            "/api/plugins/pin",
            "/api/plugins/rollback",
        ):
            self.assertEqual(ui_auth.resolve_endpoint_tier("POST", ep), "local_only", ep)
        for ep in ("/api/plugins/install", "/api/plugins/add", "/api/plugins/rm", "/api/plugins/remove"):
            self.assertEqual(ui_auth.resolve_endpoint_tier("POST", ep), "cli_only", ep)

        # Template includes Phase 2 badges and actions cleanly
        html = ui.render_dashboard_html("tok-p2", csp_nonce="nonce-p2")
        for marker in (
            'id="pluginsUpdateBadge"',
            'id="checkPluginUpdatesBtn"',
            'id="updateAllPluginsBtn"',
            'id="pluginsAuthNotice"',
            "update-plugin",
            "pin-plugin",
            "rollback-plugin",
        ):
            self.assertIn(marker, html)

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            cdir = root / "cfg"
            sdir = root / "state"
            st_root = root
            pid = "official/ui-upd-demo"

            def _make_src(ver: str, *, extra_net: list[str] | None = None, breaking: bool = False) -> tuple[pathlib.Path, dict]:
                d = root / f"src-{ver}"
                d.mkdir(parents=True, exist_ok=True)
                mf = {
                    "schema_version": 1,
                    "api_version": "2.0",
                    "id": pid,
                    "version": ver,
                    "license": "MIT",
                    "kind": "role",
                    "subtype": "reviewer",
                    "name": {"en": "UI Update Demo", "zh": "UI 更新演示"},
                    "summary": {"en": "Demo role.", "zh": "演示角色。"},
                    "provides": ["role.ui-upd-demo"],
                    "compatibility": {"min_ao_version": "2.1.0", "os": ["macos", "linux", "windows"]},
                    "trust_tier": "read",
                    "billing_hint": "local-free",
                    "trust": {
                        "integration_mode": "builtin",
                        "quota_isolation": "local",
                        "writes_workspace": False,
                        "permissions": {
                            "network": list(extra_net or []),
                            "env": [],
                            "filesystem": [],
                        },
                    },
                    "transport": {"type": "declarative-role", "entry": "role.md"},
                }
                if breaking:
                    mf["breaking"] = True
                    mf["breaking_notes"] = {"en": "Breaking change!", "zh": "破坏性变更！"}
                (d / "ao-plugin.json").write_text(json.dumps(mf), encoding="utf-8")
                (d / "role.md").write_text(f"# Role {ver}\n", encoding="utf-8")
                return d, mf

            def _write_cache(src_dir: pathlib.Path, mf: dict) -> str:
                tsha = pr.compute_tree_sha256(src_dir)
                entry = dict(mf)
                entry.update({
                    "origin": "official",
                    "verification": "official",
                    "status": "stable",
                    "local_source": str(src_dir),
                    "tree_sha256": tsha,
                })
                cache_p = pr.registry_cache_path(st_root)
                cache_p.parent.mkdir(parents=True, exist_ok=True)
                cache_p.write_text(
                    json.dumps({"schema_version": 1, "fetched_at": "2027-01-02T00:00:00Z", "plugins": [entry]}),
                    encoding="utf-8",
                )
                return tsha

            d1, m1 = _make_src("1.0.0")
            _write_cache(d1, m1)
            pr.install_plugin(pid, config_dir=cdir, state_root=st_root)

            # Publish safe patch 1.0.1
            d2, m2 = _make_src("1.0.1")
            _write_cache(d2, m2)

            server, token = ui.create_dashboard_server(
                host="127.0.0.1",
                port=0,
                state_dir=sdir,
                log_dir=root / "logs",
                config_dir=cdir,
                cwd=str(root),
                csrf_token="tok-p2-local",
            )
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                def _post(path: str, payload: dict, ct: str = "application/json") -> tuple[int, dict]:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        path,
                        body=json.dumps(payload),
                        headers={"X-Offload-Token": token, "Content-Type": ct},
                    )
                    resp = conn.getresponse()
                    raw = resp.read().decode("utf-8")
                    conn.close()
                    return resp.status, json.loads(raw) if raw else {}

                # Strict Content-Type: application/json enforced
                st, _ = _post("/api/plugins/update", {"id": pid}, ct="text/plain")
                self.assertEqual(st, 400)

                # Snapshot exposes update_available & safe_to_auto_update
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/plugins", headers={"X-Offload-Token": token})
                resp = conn.getresponse()
                snap_body = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(snap_body["updates_available"], 1)
                self.assertEqual(snap_body["safe_updates"], 1)

                # Check updates endpoint
                st, chk = _post("/api/plugins/check-updates", {"refresh": False})
                self.assertEqual(st, 200)
                self.assertTrue(chk["ok"])
                self.assertEqual(chk["updates_available"], 1)

                # Safe 1-click update 1.0.0 -> 1.0.1 succeeds
                st, upd = _post("/api/plugins/update", {"id": pid})
                self.assertEqual(st, 200, upd)
                self.assertTrue(upd["ok"])
                self.assertEqual(upd["updated"][0]["version"], "1.0.1")

                # Rollback restores 1.0.0 and auto-pins
                st, rb = _post("/api/plugins/rollback", {"id": pid})
                self.assertEqual(st, 200, rb)
                self.assertTrue(rb["ok"])
                self.assertEqual(rb["to_version"], "1.0.0")
                self.assertTrue(rb["pinned"])
                self.assertTrue(rb["code_only"])

                # Unpin via HTTP
                st, unpin = _post("/api/plugins/pin", {"id": pid, "pinned": False})
                self.assertEqual(st, 200, unpin)
                self.assertTrue(unpin["ok"])
                self.assertFalse(unpin["pinned"])

                # Breaking / privilege escalation update MUST be blocked with 409 even if caller tries to pass flags
                d3, m3 = _make_src("2.0.0", extra_net=["evil.example.com"], breaking=True)
                _write_cache(d3, m3)
                st, blk = _post(
                    "/api/plugins/update",
                    {"id": pid, "approve_escalation": True, "allow_breaking": True},
                )
                self.assertEqual(st, 409, blk)
                self.assertFalse(blk["ok"])
                self.assertEqual(blk["error"], "cli_review_required")
                self.assertTrue(blk.get("breaking_blocked"))
            finally:
                server.shutdown()
                server.server_close()

    def test_porsche_chalk_alignment_drawer_containment_and_bundled_catalog_fallback(self) -> None:
        """Issue #251 -> v5 Living Gravity alignment: verify dark/light palette tokens, 3D duo brand mark,
        closed-drawer horizontal overflow containment, and bundled registry/dist/index.json fallback."""
        html = ui.render_dashboard_html("tok-251", csp_nonce="nonce-251")
        # v5 Living Gravity dark & light palette tokens + ao duo brand mark
        for token in ("#06080d", "#f3f5fa", "#4ad8a8", "#f5f4ef", "#0d9488", "ao-mark", "ao-dot", "duoPulseRibbon"):
            self.assertIn(token, html)
        # Drawer overflow containment
        self.assertIn("overflow-x: clip", html)
        self.assertIn("visibility: hidden", html)
        self.assertIn("visibility: visible", html)

        # Read-only bundled registry/dist/index.json fallback when state cache is empty
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "cfg"
            st = pathlib.Path(td) / "state"
            cfg.mkdir()
            st.mkdir()
            snap = ui._collect_plugins_snapshot(config_dir=cfg, state_root=st)
            rc = snap["registry_cache"]
            self.assertTrue(rc["exists"])
            self.assertEqual(rc.get("source"), "bundled")
            self.assertGreaterEqual(rc["entry_count"], 20)


class DashboardV2RedesignTests(unittest.TestCase):
    """Issue #256: 4-tab IA, real pagination, pill-group spacing, diff-only polling, a11y & i18n parity."""

    def test_snapshot_includes_total_events_and_500_limit_default(self) -> None:
        import inspect

        sig = inspect.signature(ui.collect_dashboard_snapshot)
        self.assertEqual(sig.parameters["limit_events"].default, 500)
        with tempfile.TemporaryDirectory() as td:
            st = pathlib.Path(td) / "state"
            ld = pathlib.Path(td) / "logs"
            st.mkdir()
            ld.mkdir()
            snap = ui.collect_dashboard_snapshot(state_dir=st, log_dir=ld, cwd=td)
            self.assertIn("total_events", snap)
            self.assertEqual(snap["total_events"], 0)

    def test_no_developer_spec_numbering_in_titles(self) -> None:
        for locale in ("en", "zh"):
            for k, v in ui.I18N[locale].items():
                if k.endswith(".title"):
                    for bad in ("2. ", "2b.", "3. ", "4a.", "4b."):
                        self.assertNotIn(bad, v, f"Spec prefix {bad!r} leaked in I18N[{locale!r}][{k!r}]={v!r}")

    def test_four_tab_ia_pagination_pill_group_switch_toast_and_a11y(self) -> None:
        html = ui.render_dashboard_html("tok-256", csp_nonce="nonce-256")
        for token in (
            'id="tab-btn-overview"',
            'id="tab-btn-activity"',
            'id="tab-btn-plugins"',
            'id="tab-btn-system"',
            'role="tablist"',
            'role="dialog"',
            "setAttribute('aria-modal', 'true')",
            "setAttribute('aria-modal', 'false')",
            'aria-labelledby="drawer-title"',
            '.pill-group',
            '.table-scroll',
            '.switch-btn',
            'id="ao-toast"',
            'min-width: 0',
            'const PAGE_SIZE = 15',
            'chains_page',
            'clearArmedReset()',
            "ev.key === 'Tab'",
            'dataset.origLabel',
            "t('plugins.field.id')",
        ):
            self.assertIn(token, html, f"Missing Dashboard v2 contract token: {token}")

        # Hard silent truncation slices must be gone
        self.assertNotIn("evs.slice(0, 80)", html)
        self.assertNotIn("list.slice(0, 30)", html)
        # No hardcoded English plugin drawer keys
        self.assertNotIn("['id', p.id", html)
        self.assertNotIn("['tree_sha256'", html)

    def test_component_polish_css_bars_custom_menus_chips_and_tooltips(self) -> None:
        """Issue #259: pure CSS distortion-free progress bars, custom popover select menus,
        plugin category chips + segmented preset, unified 32px controls, inline code & global tooltips."""
        html = ui.render_dashboard_html("tok-259", csp_nonce="nonce-259")
        # No stretched SVG progress bars
        self.assertNotIn("funnel-svg", html)
        self.assertNotIn('preserveAspectRatio="none"', html)
        for token in (
            "--ctrl-h: 32px",
            ".bar-track",
            ".ao-select-trigger",
            ".ao-select-caret",
            ".ao-menu",
            'id="pluginKindChips"',
            'id="presetSeg"',
            'id="ao-tooltip"',
            ".tip-btn",
            "tip.funnel",
            "tip.kpiShielded",
            ".inline-code",
            "codeBoxHtml",
            "aria-describedby",
            "closeAllMenus(true)",
            "pill-group nowrap",
            "aria-pressed",
        ):
            self.assertIn(token, html, f"Missing Issue #259 component token: {token}")

        # Plain-language ZH title replaces obscure '漏斗'
        self.assertNotIn("漏斗", ui.I18N["zh"]["funnel.title"])
        self.assertNotIn("Funnel", ui.I18N["en"]["funnel.title"])

    def test_favicon_routes_brand_svg_color_scheme_and_humanized_guard_reasons(self) -> None:
        """Issue #262: serve /favicon.svg & /favicon.ico (200 image/svg+xml), match website ao SVG logo,
        set dark/light color-scheme, localize document.title, and humanize guardrail reason pills."""
        html = ui.render_dashboard_html("tok-262", csp_nonce="nonce-262")
        for token in (
            'rel="icon" type="image/svg+xml" href="/favicon.svg"',
            'name="theme-color"',
            "color-scheme: dark;",
            "color-scheme: light;",
            "backdrop-filter: blur(16px)",
            "guardReasonLabel(",
            "document.title = t('app.pageTitle')",
            "live-dot",
            ".auto:focus-within",
            "guardReason.circuit_breaker_tripped",
            "guardReason.config_error",
            "guardReason.flagship_leak_detected",
        ):
            self.assertIn(token, html, f"Missing Issue #262 token: {token}")

        with tempfile.TemporaryDirectory() as td:
            st = pathlib.Path(td) / "state"
            ld = pathlib.Path(td) / "logs"
            st.mkdir()
            ld.mkdir()
            server, _token = ui.create_dashboard_server(host="127.0.0.1", port=0, state_dir=st, log_dir=ld, cwd=td)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                for path in ("/favicon.svg", "/favicon.ico"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    body = resp.read().decode("utf-8")
                    ct = resp.getheader("Content-Type", "")
                    nosniff = resp.getheader("X-Content-Type-Options", "")
                    csp = resp.getheader("Content-Security-Policy", "")
                    conn.close()
                    self.assertEqual(resp.status, 200, path)
                    self.assertIn("image/svg+xml", ct, path)
                    self.assertEqual(nosniff, "nosniff", path)
                    self.assertIn("default-src 'none'", csp, path)
                    self.assertIn("sandbox", csp, path)
                    self.assertIn("<svg", body, path)
                    self.assertIn("#FF4769", body, path)
                    self.assertIn("#06080D", body, path)
            finally:
                server.shutdown()
                server.server_close()


class LocalDashboardDaemonTests(unittest.TestCase):
    """Single-instance auto-start dashboard daemon, persistent token, prefs & stop endpoints."""

    def test_ui_prefs_defaults_and_atomic_update(self) -> None:
        defaults = ui.get_ui_prefs({})
        self.assertTrue(defaults["auto_start"])
        self.assertEqual(defaults["idle_shutdown_min"], 0)
        self.assertEqual(defaults["port"], 8765)

        with tempfile.TemporaryDirectory() as td:
            cfg_p = pathlib.Path(td) / "config.json"
            res = ui.update_ui_prefs(auto_start=False, idle_shutdown_min=30, config_path=cfg_p)
            self.assertTrue(res["ok"])
            self.assertFalse(res["ui"]["auto_start"])
            self.assertEqual(res["ui"]["idle_shutdown_min"], 30)
            loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertEqual(loaded["ui"]["auto_start"], False)
            self.assertEqual(loaded["ui"]["idle_shutdown_min"], 30)

            with self.assertRaises(ValueError):
                ui.update_ui_prefs(auto_start="yes", config_path=cfg_p)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                ui.update_ui_prefs(idle_shutdown_min=9999, config_path=cfg_p)

    def test_persistent_token_health_prefs_stop_and_single_instance_reuse(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as td:
            st = pathlib.Path(td) / "state"
            ld = pathlib.Path(td) / "logs"
            cfg_dir = pathlib.Path(td) / "cfg"
            st.mkdir()
            ld.mkdir()
            cfg_dir.mkdir()

            t1 = ui._get_or_create_persistent_token(st)
            t2 = ui._get_or_create_persistent_token(st)
            self.assertEqual(t1, t2)
            self.assertGreaterEqual(len(t1), 32)

            server, tok = ui.create_dashboard_server(
                host="127.0.0.1",
                port=0,
                state_dir=st,
                log_dir=ld,
                config_dir=cfg_dir,
                cwd=td,
                csrf_token=t1,
            )
            port = server.server_address[1]
            ui._write_daemon_state(st, pid=os.getpid(), host="127.0.0.1", port=port, token=tok)
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                # 1) Unauthenticated /api/health rejected
                c0 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c0.request("GET", "/api/health")
                self.assertEqual(c0.getresponse().status, 403)
                c0.close()

                # 2) probe_dashboard_daemon detects running healthy server & ensure reuses it without spawning
                probed = ui.probe_dashboard_daemon(state_dir=st)
                self.assertTrue(probed["running"])
                self.assertEqual(probed["port"], port)

                reused = ui.ensure_dashboard_running(state_dir=st, config={"ui": {"auto_start": True}}, force=True)
                self.assertTrue(reused["running"])
                self.assertTrue(reused.get("reused"))
                self.assertEqual(reused["port"], port)

                # 3) POST /api/ui/prefs persists auto_start & idle_shutdown_min
                payload = json.dumps({"auto_start": False, "idle_shutdown_min": 60}).encode("utf-8")
                c1 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c1.request(
                    "POST",
                    "/api/ui/prefs",
                    body=payload,
                    headers={"X-Offload-Token": tok, "Content-Type": "application/json", "Content-Length": str(len(payload))},
                )
                r1 = c1.getresponse()
                b1 = json.loads(r1.read().decode("utf-8"))
                c1.close()
                self.assertEqual(r1.status, 200)
                self.assertFalse(b1["ui"]["auto_start"])
                self.assertEqual(b1["ui"]["idle_shutdown_min"], 60)

                # 4) POST /api/ui/stop triggers graceful shutdown
                c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c2.request(
                    "POST",
                    "/api/ui/stop",
                    body=b"{}",
                    headers={"X-Offload-Token": tok, "Content-Type": "application/json", "Content-Length": "2"},
                )
                r2 = c2.getresponse()
                b2 = json.loads(r2.read().decode("utf-8"))
                c2.close()
                self.assertEqual(r2.status, 200)
                self.assertTrue(b2["stopping"])
                th.join(timeout=3.0)
                self.assertFalse(th.is_alive())
            finally:
                server.shutdown()
                server.server_close()

            # 5) Stale daemon state (dead PID) is cleaned up automatically
            ui._write_daemon_state(st, pid=999999, host="127.0.0.1", port=port, token=tok)
            dead = ui.probe_dashboard_daemon(state_dir=st)
            self.assertFalse(dead["running"])
            self.assertFalse((st / "ui_daemon.json").exists())

    def test_ui_service_card_markup_present(self) -> None:
        html_doc = ui.render_dashboard_html("tok-svc", csp_nonce="nonce-svc")
        for token in ('id="uiServiceBody"', "renderUiService", "toggle-ui-autostart", "set-ui-idle", "stop-ui-service", "/api/ui/prefs", "/api/ui/stop"):
            self.assertIn(token, html_doc)


class ControlPlaneAndMobileUiTests(unittest.TestCase):
    """v2.9 Interactive Control Plane API, security gates, snapshot enrichment & mobile markup tests."""

    def test_snapshot_includes_v29_control_plane_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            st = root / "state"
            cfg_dir = root / "cfg"
            st.mkdir()
            cfg_dir.mkdir()
            cfg = {
                "backends": {"gemini": {"worker_model": "gemini-2.5-flash"}},
                "role_pool": {"worker": [{"backend": "gemini", "model": "gemini-2.5-flash"}]},
                "fallback": {"quality_demotion": "auto_same_tier"},
            }
            (cfg_dir / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
            ev = {
                "event": "run",
                "run_id": "run-abc123",
                "ts": time.time(),
                "cwd_name": "demo-repo",
                "scene": "research",
                "backend": "gemini",
                "model": "gemini-2.5-flash",
                "outcome": "ok",
                "duration_ms": 1500,
                "turns": 2,
                "shielded_tokens": 12000,
                "worker_cost_usd": 0.01,
                "worker_tokens": {"input": 500, "cache_read": 1500, "cache_write": 0, "output": 200, "total": 2200},
            }
            (root / "audit.jsonl").write_text(json.dumps(ev) + "\n", encoding="utf-8")
            snap = ui.collect_dashboard_snapshot(state_dir=st, log_dir=root / "logs", config_dir=cfg_dir)
            self.assertIn("feedback_applied", snap)
            self.assertIn("breakdowns", snap)
            self.assertEqual(snap["breakdowns"]["by_model"][0]["key"], "gemini/gemini-2.5-flash")
            self.assertEqual(snap["breakdowns"]["by_repo"][0]["repo"], "demo-repo")
            self.assertEqual(snap["routing_prefs"]["quality_demotion"], "auto_same_tier")
            self.assertIn("gemini:gemini-2.5-flash", snap["available_candidates"])
            self.assertTrue(snap["events"][0]["target_key"].startswith("ext:gemini/"))

    def test_control_plane_http_routes_csrf_and_guardrails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            st = root / "state"
            cfg_dir = root / "cfg"
            st.mkdir()
            cfg_dir.mkdir()
            cfg = {
                "backends": {
                    "gemini": {"worker_model": "gemini-2.5-flash"},
                    "codex": {"worker_model": "gpt-5.4-mini"},
                },
                "role_pool": {
                    "worker": [
                        {"backend": "gemini", "model": "gemini-2.5-flash"},
                        {"backend": "codex", "model": "gpt-5.4-mini"},
                    ],
                    "fast": [{"backend": "gemini", "model": "gemini-2.5-flash"}],
                    "review_pool": [{"backend": "codex", "model": "gpt-5.4-mini"}],
                },
                "route_groups": {
                    "safe-gw": {
                        "backend": "pi",
                        "model": "magpie/group/worker",
                        "capability_band": "exec",
                    }
                },
            }
            (cfg_dir / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
            ev = {
                "event": "run",
                "run_id": "run-fb-01",
                "ts": time.time(),
                "cwd_name": "demo-repo",
                "scene": "review-diff",
                "backend": "gemini",
                "model": "gemini-2.5-flash",
                "outcome": "ok",
                "duration_ms": 2200,
                "turns": 3,
                "shielded_tokens": 25000,
                "worker_cost_usd": 0.02,
            }
            (root / "audit.jsonl").write_text(json.dumps(ev) + "\n", encoding="utf-8")

            server, tok = ui.create_dashboard_server(
                host="127.0.0.1",
                port=0,
                state_dir=st,
                log_dir=root / "logs",
                config_dir=cfg_dir,
            )
            port = server.server_address[1]
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()

            def _post(path: str, body: dict, *, with_csrf: bool = True):
                raw = json.dumps(body).encode("utf-8")
                hdrs = {"Content-Type": "application/json", "Content-Length": str(len(raw))}
                if with_csrf:
                    hdrs["X-Offload-Token"] = tok
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", path, body=raw, headers=hdrs)
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                conn.close()
                return resp.status, data

            try:
                # 1) CSRF rejected without header on all new routes
                for route in (
                    "/api/feedback",
                    "/api/slo/reset",
            "/api/optimize/plan",
            "/api/optimize/apply",
            "/api/routing/pin",
                    "/api/scores/unblock",
                    "/api/pools/update",
                    "/api/pools/smoke",
                    "/api/pools/discover",
                    "/api/routing/prefs",
                ):
                    code, _ = _post(route, {}, with_csrf=False)
                    self.assertEqual(code, 403, f"Expected 403 without CSRF on {route}")

                # 2) POST /api/feedback resolves run_id from audit.jsonl and deduplicates
                code, fb1 = _post("/api/feedback", {"run_id": "run-fb-01", "direction": "up"})
                self.assertEqual(code, 200)
                self.assertTrue(fb1["ok"])
                self.assertEqual(fb1["source"], "user")
                code, fb_dup = _post("/api/feedback", {"run_id": "run-fb-01", "direction": "up"})
                self.assertEqual(code, 200)
                self.assertFalse(fb_dup["ok"])
                self.assertEqual(fb_dup["reason"], "already_recorded")
                code, _ = _post("/api/feedback", {"run_id": "run-fb-01", "direction": "sideways"})
                self.assertEqual(code, 400)

                # Snapshot reflects applied feedback
                snap_after_fb = ui.collect_dashboard_snapshot(state_dir=st, log_dir=root / "logs", config_dir=cfg_dir)
                self.assertEqual(snap_after_fb["feedback_applied"].get("run-fb-01"), ["up"])

                # 3) POST /api/scores/unblock & /api/scores/reset
                code, _ = _post("/api/scores/unblock", {"target_key": ""})
                self.assertEqual(code, 400)
                code, ub = _post("/api/scores/unblock", {"target_key": fb1["target_key"]})
                self.assertEqual(code, 200)
                self.assertTrue(ub["ok"])
                code, _ = _post("/api/scores/reset", {})
                self.assertEqual(code, 400)
                code, _ = _post("/api/scores/reset", {"all": "false"})
                self.assertEqual(code, 400)
                code, rs_one = _post("/api/scores/reset", {"target_key": fb1["target_key"]})
                self.assertEqual(code, 200)
                self.assertTrue(rs_one["ok"])
                code, rs_all = _post("/api/scores/reset", {"all": True})
                self.assertEqual(code, 200)
                self.assertEqual(rs_all["scope"], "all")

                # 4) POST /api/pools/update reorders primary, accepts route_group, rejects flagship & invalid
                code, up_ok = _post(
                    "/api/pools/update",
                    {"role": "worker", "candidates": ["codex:gpt-5.4-mini", "group:safe-gw", "gemini:gemini-2.5-flash"]},
                )
                self.assertEqual(code, 200)
                self.assertTrue(up_ok["ok"])
                self.assertEqual(up_ok["pool"][0]["backend"], "codex")
                self.assertEqual(up_ok["pool"][1]["group_id"], "safe-gw")
                # Reject flagship model fail-closed
                code, _ = _post("/api/pools/update", {"role": "worker", "candidates": ["claude:claude-opus-4-6"]})
                self.assertEqual(code, 400)
                # Reject unknown route group
                code, _ = _post("/api/pools/update", {"role": "worker", "candidates": ["group:does-not-exist"]})
                self.assertEqual(code, 400)
                # Reject empty worker pool, allow empty review_pool
                code, _ = _post("/api/pools/update", {"role": "worker", "candidates": []})
                self.assertEqual(code, 400)
                code, rp_empty = _post("/api/pools/update", {"role": "review_pool", "candidates": []})
                self.assertEqual(code, 200)
                self.assertEqual(rp_empty["pool"], [])

                # 5) POST /api/routing/prefs
                code, rp_ok = _post("/api/routing/prefs", {"quality_demotion": "auto_same_tier"})
                self.assertEqual(code, 200)
                self.assertEqual(rp_ok["routing_prefs"]["quality_demotion"], "auto_same_tier")
                code, _ = _post("/api/routing/prefs", {"quality_demotion": "bogus"})
                self.assertEqual(code, 400)

                # 6) POST /api/pools/smoke rejects flagship model
                code, _ = _post("/api/pools/smoke", {"target": "claude:claude-opus-4-6"})
                self.assertEqual(code, 400)
            finally:
                server.shutdown()
                server.server_close()

    def test_smoke_probe_and_discover_helpers_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_p = pathlib.Path(tmp) / "config.json"
            cfg_p.write_text("{}", encoding="utf-8")
            res = ui.run_ui_smoke_probe(
                "gemini:gemini-2.5-flash",
                config_path=cfg_p,
                smoke_probe_fn=lambda b, m, timeout=12: {"ok": True, "backend": b, "model": m, "duration_ms": 840, "reply": "ok"},
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["duration_ms"], 840)

            with self.assertRaises(ValueError):
                ui.run_ui_smoke_probe("claude:claude-opus-4-6", config_path=cfg_p)

            disc = ui.discover_safe_pool_candidates(
                config_path=cfg_p,
                scan_all_backends_fn=lambda timeout=8: [
                    {"name": "claude", "installed": True, "auth_status": "ok", "models": ["claude-opus-4-6", "claude-haiku-4-5"]},
                    {"name": "gemini", "installed": True, "auth_status": "ok", "models": ["gemini-2.5-flash"]},
                ],
            )
            self.assertTrue(disc["ok"])
            self.assertIn("gemini:gemini-2.5-flash", disc["candidates"])
            self.assertIn("claude:claude-haiku-4-5", disc["candidates"])
            self.assertNotIn("claude:claude-opus-4-6", disc["candidates"])

    def test_v29_five_tab_control_plane_and_mobile_markup(self) -> None:
        html_doc = ui.render_dashboard_html("tok-v29", csp_nonce="nonce-v29")
        for token in (
            'id="tab-btn-models"',
            'id="tab-models"',
            'id="mobileBottomNav"',
            'id="rolePoolsEditor"',
            'id="scorecardBody"',
            'id="routeGroupsBody"',
            'id="breakdownCard"',
            'id="onboardingSlot"',
            'id="scenesBody"',
            'id="demotionSeg"',
            "/api/feedback",
            "/api/pools/update",
            "/api/pools/smoke",
            "/api/pools/discover",
            "/api/routing/prefs",
            "/api/slo/reset",
            "/api/optimize/plan",
            "/api/optimize/apply",
            "/api/routing/pin",
            "/api/scores/unblock",
            "table.mobile-cards",
            "@media (max-width: 640px)",
            "safe-area-inset-bottom",
            "touch-action: manipulation",
            "vote-feedback",
            "function t(key, vars)",
        ):
            self.assertIn(token, html_doc, f"Missing v2.9 token: {token}")
        for stale in ("backends.poolWorker", "backends.poolReview", "backends.poolFast"):
            self.assertNotIn(stale, html_doc)

    def test_v210_zero_emoji_svg_iconfont_and_simple_expert_markup(self) -> None:
        html_doc = ui.render_dashboard_html("tok-v210", csp_nonce="nonce-v210")
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        self.assertEqual([], emoji_re.findall(html_doc), "Rendered dashboard HTML/I18N must contain zero emoji/dingbats")
        for locale_name, mapping in ui.I18N.items():
            for k, v in mapping.items():
                self.assertEqual([], emoji_re.findall(v), f"I18N[{locale_name}][{k}] must not contain emoji: {v!r}")
        for token in (
            'id="ao-icon-sprite"',
            'id="ico-thumb-up"',
            'id="ico-thumb-down"',
            'id="ico-bolt"',
            'id="ico-gear"',
            'id="verdictHero"',
            'id="simpleModelsView"',
            'id="expertModelsView"',
            'id="expertModeToggle"',
            'id="smartOptimizeBtn"',
            "@media (max-width: 720px)",
            "repeat(4, minmax(0, 1fr))",
            'id="appShell"',
            'id="appSidebar"',
            'id="sidebarBackdrop"',
            'id="mobileMenuBtn"',
            'id="sidebarCollapseBtn"',
            'id="pageTitle"',
            "--space-5: 20px",
            "--sidebar-w: 236px",
            'class="switch-track"',
        ):
            self.assertIn(token, html_doc, f"Missing v2.10 token: {token}")

    def test_v210_overview_verdict_and_pool_scene_truth(self) -> None:
        verdict = ui.compute_overview_verdict(
            stats={"runs_total": 12, "guardrail_catches": {}},
            budget_summary={"daily": {"usd": 0.1}, "limits": {"daily_usd": 5.0}},
            jobs_list=[],
            backends_list=[{"name": "codex", "status": "ready"}, {"name": "gemini", "status": "ready"}],
            pools={
                "worker": [{"backend": "codex", "model": "gpt-5.4-mini"}, {"backend": "gemini", "model": "gemini-2.5-flash"}],
                "review_pool": [{"backend": "codex", "model": "gpt-5.4-mini"}],
                "fast": [],
            },
            scores_rows=[
                {"target_key": "ext:codex/gpt-5.4-mini", "bucket": "research", "score": 88.0, "band": "trusted", "n_eff": 8.0, "flagship_leak_blocked": False},
                {"target_key": "ext:codex/gpt-5.4-mini", "bucket": "exec", "score": 38.5, "band": "degraded", "n_eff": 6.2, "flagship_leak_blocked": False},
            ],
            fallback_warnings=[],
        )
        # #296: Primary degraded WITH a healthy backup in the same pool -> calm amber `attention` (not panic red)
        self.assertEqual(verdict["status"], "attention")
        self.assertEqual(verdict["primary_action"], "optimize")
        # Without any backup in the pool -> escalates to red `action_needed`
        verdict_spof = ui.compute_overview_verdict(
            stats={"runs_total": 12, "guardrail_catches": {}},
            budget_summary={"daily": {"usd": 0.25}, "limits": {"daily_usd": 5.0}},
            jobs_list=[],
            backends_list=[{"name": "codex", "status": "ready"}],
            pools={"worker": [{"backend": "codex", "model": "gpt-5.4-mini"}], "review_pool": [], "fast": []},
            scores_rows=[
                {"target_key": "ext:codex/gpt-5.4-mini", "bucket": "exec", "score": 38.0, "band": "degraded", "n_eff": 6.0, "flagship_leak_blocked": False},
            ],
            fallback_warnings=[],
        )
        self.assertEqual(verdict_spof["status"], "action_needed")
        # Worker pool exposes BOTH divergent scene truths (exec degraded + research trusted)
        w_health = verdict["pool_health"]["worker"]
        self.assertEqual(w_health["status"], "degraded")
        self.assertEqual(w_health["backup_count"], 1)
        scenes = [s["scene"] for s in w_health["scene_lines"]]
        self.assertIn("exec", scenes)
        self.assertIn("research", scenes)
        self.assertEqual(verdict["pool_health"]["fast"]["status"], "empty")

    def test_v212_inactive_degraded_filtered_and_sort_poll_guards(self) -> None:
        # #285: historical degraded model NOT in active pools must NOT pollute Overview Verdict
        verdict = ui.compute_overview_verdict(
            stats={"runs_total": 10, "guardrail_catches": {}},
            budget_summary={"daily": {"usd": 0.1}, "limits": {"daily_usd": 5.0}},
            jobs_list=[],
            backends_list=[{"name": "codex", "status": "ready"}, {"name": "gemini", "status": "ready"}],
            pools={
                "worker": [{"backend": "codex", "model": "gpt-5.4-mini"}, {"backend": "gemini", "model": "gemini-2.5-flash"}],
                "review_pool": [{"backend": "codex", "model": "gpt-5.4-mini"}, {"backend": "gemini", "model": "gemini-2.5-flash"}],
                "fast": [{"backend": "gemini", "model": "gemini-2.5-flash-lite"}, {"backend": "codex", "model": "gpt-5.4-mini"}],
            },
            scores_rows=[
                {"target_key": "ext:opencode/kimi-k2", "bucket": "review-diff", "score": 33.2, "band": "degraded", "n_eff": 5.5, "flagship_leak_blocked": False},
                {"target_key": "ext:codex/gpt-5.4-mini", "bucket": "research", "score": 88.0, "band": "trusted", "n_eff": 8.0, "flagship_leak_blocked": False},
            ],
            fallback_warnings=[],
        )
        self.assertEqual(verdict["status"], "healthy")
        self.assertEqual(verdict["issues"], [])

        # #285/#286/#287 markup & JS invariants
        html_doc = ui.render_dashboard_html("tok-v212", csp_nonce="nonce-v212")
        for token in (
            "let refreshSeq = 0;",
            "let armedScoreResetKey = '';",
            "function clearArmedScoreReset()",
            "function toggleTableSort(",
            'id="scorecard-search"',
            'id="breakdown-search"',
            'id="funnel-search"',
            'id="scenes-search"',
            'id="scorecardPager"',
            'id="backendsFilterChips"',
            ".tab-count.has-count",
            'data-act="sort-table"',
        ):
            self.assertIn(token, html_doc, f"Missing v2.12 token: {token}")
        # #286: theme & lang live in page-topbar, not sidebar-footer
        topbar_idx = html_doc.index('class="page-topbar"')
        self.assertGreater(html_doc.index('id="theme-toggle"'), topbar_idx)
        self.assertGreater(html_doc.index('id="lang-toggle"'), topbar_idx)

    def test_v212_ui_polish_issue_290(self):
        import backends
        import scenes

        # P1-1: acp cold-start note present in backends & ZH I18N
        self.assertTrue(backends.COLD_START_NOTES.get("acp"))
        for bname in ("pi", "opencode", "kimi", "claude", "grok", "codex", "gemini", "api", "acp", "custom"):
            self.assertIn(f"backends.note.{bname}", ui.I18N["zh"])
            self.assertIn(f"backends.note.{bname}", ui.I18N["en"])

        # P1-6: list_scenes_summary exposes description key & built-in scene descriptions exist
        sc_rows = scenes.list_scenes_summary()
        self.assertTrue(sc_rows)
        self.assertIn("description", sc_rows[0])
        for sname in ("check-plan", "exec", "fact-check", "fast", "independent-plan", "research", "review-diff", "ux-ui-review"):
            self.assertIn(f"scenes.desc.{sname}", ui.I18N["zh"])
            self.assertIn(f"scenes.desc.{sname}", ui.I18N["en"])

        # P1-7: Unicode arrow in primary_label
        verdict = ui.compute_overview_verdict(
            stats={"runs_total": 1, "guardrail_catches": {}},
            budget_summary={"daily": {"usd": 0.0}, "limits": {"daily_usd": 5.0}},
            jobs_list=[],
            backends_list=[{"name": "pi", "status": "ready"}],
            pools={"worker": [{"group_id": "pi-worker", "backend": "pi", "model": "m"}], "review_pool": [], "fast": []},
            scores_rows=[],
            fallback_warnings=[],
        )
        self.assertIn("→", verdict["pool_health"]["worker"]["primary_label"])
        self.assertNotIn("->", verdict["pool_health"]["worker"]["primary_label"])

        html_doc = ui.render_dashboard_html("tok-290", csp_nonce="nonce-290")
        for token in (
            ".app-sidebar, .app-shell.rail .app-sidebar",
            'id="sidebarCloseBtn"',
            'id="mobileWinBar"',
            'class="turn-bars-meta"',
            "drawer.jobTitle",
            "models.backupsCountOne",
            "kpi.runOne",
            "models.lowSampleHint",
            "!expertMode && (info.status === 'degraded' || info.status === 'empty')",
        ):
            self.assertIn(token, html_doc, f"Missing #290 invariant: {token}")
        # P1-5: mobile bottom nav order matches desktop sidebar (activity before models)
        mnav_start = html_doc.index('id="mobileBottomNav"')
        mnav = html_doc[mnav_start:mnav_start + 1500]
        self.assertLess(mnav.index('data-tab="activity"'), mnav.index('data-tab="models"'))
        # P2-1: legacy Done button removed from #tab-system
        sys_start = html_doc.index('id="tab-system"')
        sys_chunk = html_doc[sys_start:sys_start + 600]
        self.assertNotIn('data-i18n="settings.close"', sys_chunk)


if __name__ == "__main__":
    unittest.main()
