#!/usr/bin/env python3
"""Unit & security tests for v3.0.0 Slice 1 (#308): Dual-Mode Local/Remote Web UI & Privilege Gating."""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ui  # noqa: E402
import ui_auth  # noqa: E402


def _http_req(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    tls: bool = False,
) -> tuple[int, dict[str, str], str]:
    conn: http.client.HTTPConnection
    if tls:
        conn = http.client.HTTPSConnection(host, port, timeout=3.0, context=ui_auth.build_local_probe_ssl_context())
    else:
        conn = http.client.HTTPConnection(host, port, timeout=3.0)
    try:
        hdrs = dict(headers or {})
        if body is not None and "Content-Length" not in hdrs:
            hdrs["Content-Length"] = str(len(body))
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return int(resp.status), resp_hdrs, raw
    finally:
        conn.close()


class UiAuthPrimitivesTests(unittest.TestCase):
    def test_loopback_ip_and_ipv6_bucketing(self) -> None:
        for ok_ip in ("127.0.0.1", "127.0.1.9", "::1", "::1%lo0", "::ffff:127.0.0.1"):
            self.assertTrue(ui_auth.is_loopback_ip(ok_ip), ok_ip)
        for bad_ip in ("192.168.1.10", "10.0.0.2", "0.0.0.0", "::", "2001:db8::1", ""):
            self.assertFalse(ui_auth.is_loopback_ip(bad_ip), bad_ip)
        # IPv6 /64 bucketing shares one bucket across host addresses
        b1 = ui_auth.normalize_client_ip_bucket("2001:db8:abcd:1234::1")
        b2 = ui_auth.normalize_client_ip_bucket("2001:db8:abcd:1234::ffff")
        self.assertEqual(b1, b2)
        self.assertEqual(b1, "2001:db8:abcd:1234::/64")

    def test_validate_listen_config_and_weak_web_key(self) -> None:
        # Non-loopback rejected without --lan
        with self.assertRaises(ValueError):
            ui_auth.validate_listen_config(host="0.0.0.0", lan=False)
        # Explicit LAN IP rejected under --lan (must use wildcard 0.0.0.0 or :: so local loopback works)
        with self.assertRaises(ValueError):
            ui_auth.validate_listen_config(host="192.168.1.10", lan=True)
        cfg = ui_auth.validate_listen_config(host="127.0.0.1", lan=True, allow_hosts=("mybox.local",))
        self.assertEqual(cfg["host"], "0.0.0.0")
        self.assertEqual(cfg["allow_hosts"], ("mybox.local",))
        # TLS cert without key fails closed
        with self.assertRaises(ValueError):
            ui_auth.validate_listen_config(tls_cert="/tmp/cert.pem", tls_key=None)
        # Weak web key rejected
        with self.assertRaises(ValueError):
            ui_auth.validate_web_key_strength("short")
        with self.assertRaises(ValueError):
            ui_auth.validate_web_key_strength("a" * 40)  # low distinct chars
        strong = ui_auth.validate_web_key_strength("AbCdEf0123456789_XyZwVuTsRqPoNmLkJiHgFe")
        self.assertTrue(len(strong) >= 32)

    def test_host_header_blocks_zero_day_and_rebinding(self) -> None:
        ok, _ = ui_auth.is_allowed_host_header("0.0.0.0:8765", bound_port=8765, is_tls=False, lan=True, public_info=None)
        self.assertFalse(ok)
        ok2, _ = ui_auth.is_allowed_host_header("[::]:8765", bound_port=8765, is_tls=False, lan=True, public_info=None)
        self.assertFalse(ok2)
        ok3, _ = ui_auth.is_allowed_host_header("evil.attacker.com:8765", bound_port=8765, is_tls=False, lan=True, public_info=None)
        self.assertFalse(ok3)
        ok4, host4 = ui_auth.is_allowed_host_header(
            "mybox.local:8765", bound_port=8765, is_tls=False, lan=True, public_info=None, allow_hosts=("mybox.local",)
        )
        self.assertTrue(ok4)
        self.assertEqual(host4, "mybox.local")

    def test_hmac_session_bounds_and_rate_limiter_non_evictable_lockout(self) -> None:
        key = b"k" * 32 + b"0123456789abcdef"
        now = 1_800_000_000.0
        cookie, csrf = ui_auth.mint_remote_session(key, now=now)
        ok, csrf2 = ui_auth.verify_remote_session(cookie, key, now=now + 10)
        self.assertTrue(ok)
        self.assertEqual(csrf, csrf2)
        # Wrong key immediately invalidates
        self.assertEqual(ui_auth.verify_remote_session(cookie, b"other" * 10, now=now + 10), (False, ""))
        # Expired cookie rejected
        self.assertEqual(ui_auth.verify_remote_session(cookie, key, now=now + ui_auth.REMOTE_SESSION_TTL_SEC + 5), (False, ""))
        # Far-future forged exp rejected
        parts = cookie.split(".")
        far_exp = int(now + ui_auth.REMOTE_SESSION_TTL_SEC + 9999)
        bad_cookie = f"v1.{parts[1]}.{far_exp}.{ui_auth._hmac_hex(key, f'sess:v1:{parts[1]}:{far_exp}')}"
        self.assertEqual(ui_auth.verify_remote_session(bad_cookie, key, now=now), (False, ""))

        # Rate limiter: lock one IPv6 /64, flood with 30 distinct IPv4s exceeding max_buckets, verify locked /64 stays locked
        rl = ui_auth.AuthRateLimiter(max_fails=3, window_sec=300, max_buckets=16, global_max_fails=500)
        for _ in range(3):
            rl.record_failure("2001:db8:cafe:1::1", now=100.0)
        self.assertFalse(rl.check("2001:db8:cafe:1::9999", now=101.0)[0])
        for i in range(30):
            rl.record_failure(f"198.51.100.{i}", now=102.0 + i)
        self.assertFalse(rl.check("2001:db8:cafe:1::2", now=150.0)[0])

    def test_remote_redaction_covers_dict_keys_values_and_secrets(self) -> None:
        home = str(pathlib.Path.home())
        home_posix = pathlib.Path.home().as_posix()
        payload = {
            f"{home}/secret-repo": f"path={home_posix}/docs token=sk-abc123456789012345",
            "nested": [{"url": "https://example.com/?api_key=supersecret123"}],
        }
        red = ui_auth.redact_remote_payload(payload)
        self.assertNotIn(home, json.dumps(red))
        self.assertNotIn(home_posix, json.dumps(red))
        self.assertNotIn("sk-abc123456789012345", json.dumps(red))
        self.assertNotIn("supersecret123", json.dumps(red))
        self.assertTrue(any(k.startswith("~/") for k in red.keys()))


class DualModeServerSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.log_dir = self.root / "logs"
        self.config_dir = self.root / "config"
        self.state_dir.mkdir()
        self.log_dir.mkdir()
        self.config_dir.mkdir()
        (self.log_dir / "sample-trace.md").write_text("# Trace\nsecret trace text", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _start_server(self, **kwargs: Any) -> tuple[Any, str, threading.Thread, int]:
        srv, tok = ui.create_dashboard_server(
            port=0,
            state_dir=self.state_dir,
            log_dir=self.log_dir,
            config_dir=self.config_dir,
            **kwargs,
        )
        port = int(srv.server_address[1])
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), th.join(timeout=2)))
        return srv, tok, th, port

    def test_proxy_anti_takeover_disables_tokenless_loopback_and_locks_remote(self) -> None:
        # Simulate Caddy / Cloudflare Tunnel forwarding https://ao.example.com -> 127.0.0.1:<port>
        srv, local_tok, _th, port = self._start_server(
            host="127.0.0.1",
            public_url="https://ao.example.com",
            trust_proxy=True,
        )
        key_bytes = srv._ao_key_mgr.get_key_bytes()
        self.assertTrue(len(key_bytes) >= 32)

        # 1) Tokenless loopback GET / MUST NOT mint local admin session when public_url/trust_proxy is active!
        st0, hdrs0, body0 = _http_req("127.0.0.1", port, "GET", "/", headers={"Host": f"127.0.0.1:{port}"})
        self.assertEqual(st0, 200)
        self.assertIn("Remote Access Sign In", body0)
        self.assertNotIn("offload_session=", hdrs0.get("set-cookie", ""))

        # 2) Valid local ?token=<local_tok> on clean loopback Host still gets full local access
        st_loc, hdrs_loc, _ = _http_req(
            "127.0.0.1", port, "GET", f"/?token={local_tok}", headers={"Host": f"127.0.0.1:{port}"}
        )
        self.assertEqual(st_loc, 200)
        self.assertIn(f"offload_session={local_tok}", hdrs_loc.get("set-cookie", ""))

        # 3) Localhost request WITH X-Forwarded-For MUST classify as remote even on 127.0.0.1 Host!
        st_xff, _, body_xff = _http_req(
            "127.0.0.1",
            port,
            "GET",
            "/api/overview",
            headers={
                "Host": f"127.0.0.1:{port}",
                "X-Offload-Token": local_tok,
                "X-Forwarded-For": "203.0.113.5",
            },
        )
        # Local token is rejected for remote context (must use remote session or Bearer web_key)
        self.assertEqual(st_xff, 403)
        self.assertEqual(json.loads(body_xff)["error"], "unauthorized")

        # 4) Bot-safe GET /?ticket=... does NOT set cookie on GET (renders Login Gate only)
        ticket = ui_auth.mint_bootstrap_ticket(key_bytes)
        st_bot, hdrs_bot, body_bot = _http_req(
            "127.0.0.1",
            port,
            "GET",
            f"/?ticket={ticket}",
            headers={"Host": "ao.example.com", "X-Forwarded-For": "198.51.100.7", "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(st_bot, 200)
        self.assertNotIn("set-cookie", hdrs_bot)
        self.assertIn("BOOT_TICKET", body_bot)

        # 5) Login via POST /api/auth/login rejects non-JSON Content-Type (anti no-cors lockout DoS)
        st_ct, _, _ = _http_req(
            "127.0.0.1",
            port,
            "POST",
            "/api/auth/login",
            headers={
                "Host": "ao.example.com",
                "Origin": "https://ao.example.com",
                "Content-Type": "text/plain",
                "X-Forwarded-For": "198.51.100.7",
            },
            body=json.dumps({"ticket": ticket}).encode("utf-8"),
        )
        self.assertEqual(st_ct, 400)

        # 6) Valid JSON POST /api/auth/login mints Secure HttpOnly SameSite=Strict remote cookie
        st_login, hdrs_login, body_login = _http_req(
            "127.0.0.1",
            port,
            "POST",
            "/api/auth/login",
            headers={
                "Host": "ao.example.com",
                "Origin": "https://ao.example.com",
                "Content-Type": "application/json",
                "X-Forwarded-For": "198.51.100.7",
                "X-Forwarded-Proto": "https",
            },
            body=json.dumps({"ticket": ticket}).encode("utf-8"),
        )
        self.assertEqual(st_login, 200, body_login)
        sc = hdrs_login.get("set-cookie", "")
        self.assertIn("ao_remote_session=v1.", sc)
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Strict", sc)
        self.assertIn("Secure", sc)
        remote_cookie = sc.split(";", 1)[0]
        cookie_val = remote_cookie.split("=", 1)[1]
        ok_s, derived_csrf = ui_auth.verify_remote_session(cookie_val, key_bytes)
        self.assertTrue(ok_s)

        # 7) Authenticated remote GET / injects derived CSRF (NEVER master web_key!)
        st_pg, _, body_pg = _http_req(
            "127.0.0.1",
            port,
            "GET",
            "/",
            headers={"Host": "ao.example.com", "Cookie": remote_cookie, "X-Forwarded-For": "198.51.100.7"},
        )
        self.assertEqual(st_pg, 200)
        self.assertIn(derived_csrf, body_pg)
        self.assertNotIn(key_bytes.decode("utf-8"), body_pg)

        # 8) Remote GET /api/overview hides snippets & mobile_url and reports remote context
        st_ov, _, body_ov = _http_req(
            "127.0.0.1",
            port,
            "GET",
            "/api/overview",
            headers={"Host": "ao.example.com", "Cookie": remote_cookie, "X-Forwarded-For": "198.51.100.7"},
        )
        self.assertEqual(st_ov, 200)
        ov = json.loads(body_ov)
        self.assertEqual(ov["access_context"], "remote")
        self.assertTrue(ov["privilege_locks"]["local_only_locked"])
        self.assertEqual(ov["snippets"], {})
        self.assertIsNone(ov["remote_access"]["mobile_url"])

        # 9) Remote privilege gating: ALL Tier L1 endpoints return 403 remote_privilege_locked
        remote_post_hdrs = {
            "Host": "ao.example.com",
            "Origin": "https://ao.example.com",
            "Cookie": remote_cookie,
            "X-Offload-Token": derived_csrf,
            "Content-Type": "application/json",
            "X-Forwarded-For": "198.51.100.7",
        }
        st_tr, _, body_tr = _http_req(
            "127.0.0.1",
            port,
            "GET",
            "/api/trace?name=sample-trace.md",
            headers={"Host": "ao.example.com", "Cookie": remote_cookie, "X-Forwarded-For": "198.51.100.7"},
        )
        self.assertEqual(st_tr, 403)
        self.assertEqual(json.loads(body_tr)["error"], "remote_privilege_locked")

        l1_cases = [
            ("/api/ui/stop", {}),
            ("/api/ui/prefs", {"auto_start": False}),
            ("/api/ui/rotate-key", {}),
            ("/api/pools/update", {"role": "worker", "candidates": []}),
            ("/api/pools/smoke", {"target": "api:mini"}),
            ("/api/pools/discover", {}),
            ("/api/reset/budget", {}),
            ("/api/scores/unblock", {"target_key": "pi/x"}),
            ("/api/plugins/toggle", {"id": "builtin/research", "enabled": False}),
            ("/api/plugins/preset", {"preset": "minimal"}),
            ("/api/update/prefs", {"mode": "off"}),
            ("/api/optimize/policy", {"mode": "auto"}),
            ("/api/optimize/tombstone/clear", {"key": "k"}),
            ("/api/optimize/rollback", {"tx_id": "tx1", "strategy": "force"}),
        ]
        for ep, payload in l1_cases:
            st_l1, _, b_l1 = _http_req(
                "127.0.0.1", port, "POST", ep, headers=remote_post_hdrs, body=json.dumps(payload).encode("utf-8")
            )
            self.assertEqual(st_l1, 403, f"{ep} returned {st_l1}: {b_l1}")
            self.assertEqual(json.loads(b_l1)["error"], "remote_privilege_locked", ep)

        # 10) Remote Tier R1 operational write succeeds with valid derived CSRF
        st_r1, _, b_r1 = _http_req(
            "127.0.0.1",
            port,
            "POST",
            "/api/routing/prefs",
            headers=remote_post_hdrs,
            body=json.dumps({"quality_demotion": "warn"}).encode("utf-8"),
        )
        self.assertEqual(st_r1, 200, b_r1)
        self.assertTrue(json.loads(b_r1)["ok"])

        # 11) Out-of-process key rotation immediately invalidates live remote cookies via stat hot-reload!
        out_mgr = ui_auth.WebKeyManager(self.state_dir, ensure_key=False)
        out_mgr.rotate_key()
        st_rev, _, b_rev = _http_req(
            "127.0.0.1",
            port,
            "GET",
            "/api/overview",
            headers={"Host": "ao.example.com", "Cookie": remote_cookie, "X-Forwarded-For": "198.51.100.7"},
        )
        self.assertEqual(st_rev, 403, b_rev)
        self.assertEqual(json.loads(b_rev)["error"], "unauthorized")

    def test_local_rotate_key_and_env_managed_rejection(self) -> None:
        # File-backed rotation works locally and returns mobile_url
        srv, local_tok, _th, port = self._start_server(host="127.0.0.1", lan=True, allow_hosts=("lanbox.local",))
        st_ov, _, b_ov = _http_req(
            "127.0.0.1",
            port,
            "GET",
            "/api/overview",
            headers={"Host": f"127.0.0.1:{port}", "X-Offload-Token": local_tok},
        )
        self.assertEqual(st_ov, 200)
        ov = json.loads(b_ov)
        self.assertEqual(ov["access_context"], "local")
        self.assertIn("?ticket=v1.", ov["remote_access"]["mobile_url"])

        st_rot, _, b_rot = _http_req(
            "127.0.0.1",
            port,
            "POST",
            "/api/ui/rotate-key",
            headers={"Host": f"127.0.0.1:{port}", "X-Offload-Token": local_tok, "Content-Type": "application/json"},
            body=b"{}",
        )
        self.assertEqual(st_rot, 200, b_rot)
        self.assertTrue(json.loads(b_rot)["rotated"])

        # Env-managed key blocks rotation with 403 env_managed_web_key
        env_key = "EnvManagedStrongWebKey_0123456789ABCDEF"
        _srv2, tok2, _th2, port2 = self._start_server(
            host="127.0.0.1",
            lan=True,
            web_key_env={"AGENT_OFFLOAD_WEB_KEY": env_key},
        )
        st_e, _, b_e = _http_req(
            "127.0.0.1",
            port2,
            "POST",
            "/api/ui/rotate-key",
            headers={"Host": f"127.0.0.1:{port2}", "X-Offload-Token": tok2, "Content-Type": "application/json"},
            body=b"{}",
        )
        self.assertEqual(st_e, 403)
        self.assertEqual(json.loads(b_e)["error"], "env_managed_web_key")

    def test_tls_handshake_and_pinned_local_probe(self) -> None:
        if not shutil.which("openssl"):
            self.skipTest("openssl binary not available")
        cert_p = self.root / "cert.pem"
        key_p = self.root / "key.pem"
        res = subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-keyout",
                str(key_p),
                "-out",
                str(cert_p),
                "-days",
                "1",
                "-nodes",
                "-subj",
                "/CN=localhost",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            self.skipTest(f"openssl cert generation failed: {res.stderr}")

        srv, local_tok, _th, port = self._start_server(
            host="127.0.0.1",
            lan=True,
            tls_cert=str(cert_p),
            tls_key=str(key_p),
        )
        sha = srv._ao_tls_cert_sha256
        self.assertEqual(len(sha), 64)
        # Correct pinned SHA succeeds
        health = ui._http_health_check("0.0.0.0", port, local_tok, tls=True, tls_cert_sha256=sha)
        self.assertIsNotNone(health)
        assert health is not None
        self.assertTrue(health["tls"])
        # Wrong pinned SHA fails closed!
        bad_health = ui._http_health_check("0.0.0.0", port, local_tok, tls=True, tls_cert_sha256="0" * 64)
        self.assertIsNone(bad_health)


if __name__ == "__main__":
    unittest.main()
