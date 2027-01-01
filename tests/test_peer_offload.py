#!/usr/bin/env python3
"""Unit & security tests for v3.2.0 Slice 1 (#317): Bidirectional Remote CLI Peer Offload."""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import peer_offload  # noqa: E402
import role_pool  # noqa: E402
import routing_scores  # noqa: E402
import ui  # noqa: E402
import ui_auth  # noqa: E402


class PeerOffloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.ws_dir = self.root / "workspace"
        self.state_dir.mkdir()
        self.ws_dir.mkdir()
        (self.ws_dir / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        (self.ws_dir / ".env").write_text("SECRET=do_not_send\n", encoding="utf-8")
        self.secret_tok = "PeerStrongToken_0123456789abcdef_XYZ"
        self.peers_file = self.root / "peers.json"
        self.peers_file.write_text(
            json.dumps(
                {
                    "clients": {
                        "laptop": {
                            "token_sha256": peer_offload.sha256_hex(self.secret_tok),
                            "allowed_scenes": ["fast", "research", "review-diff"],
                            "allow_l2_patch": True,
                            "max_daily_runs": 3,
                            "max_rpm": 10,
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_url_ssrf_and_l2_patch_validation_guards(self) -> None:
        # Non-loopback cleartext HTTP blocked unless allow_insecure_http=True
        with self.assertRaises(ValueError):
            peer_offload.validate_peer_url("http://192.168.1.50:8766")
        ok_insec = peer_offload.validate_peer_url("http://192.168.1.50:8766", allow_insecure_http=True)
        self.assertEqual(ok_insec["host"], "192.168.1.50")
        # Metadata / link-local / userinfo / query blocked fail-closed
        for bad in (
            "https://169.254.169.254:8766",
            "https://metadata.google.internal:8766",
            "https://user:pass@peer.example.com:8766",
            "https://peer.example.com:8766/?token=leak",
        ):
            with self.assertRaises(ValueError, msg=bad):
                peer_offload.validate_peer_url(bad)

        # Raw plaintext `token` in config.peers.remotes is rejected fail-closed!
        bad_cfg = {"peers": {"remotes": {"box": {"url": "http://127.0.0.1:8766", "token": "plaintext_secret"}}}}
        self.assertEqual(peer_offload.get_remote_peers(bad_cfg), {})

        # Context file packer skips sensitive .env and symlinks
        (self.ws_dir / "link.py").symlink_to(self.ws_dir / "app.py")
        packed, warns = peer_offload.pack_context_files(str(self.ws_dir), ["app.py", ".env", "link.py", "../escape.py"])
        self.assertEqual(list(packed.keys()), ["app.py"])
        self.assertTrue(len(warns) >= 3)

        # L2 patch validator blocks symlink mode 120000, rename, binary, and out-of-scope paths
        for bad_diff in (
            "diff --git a/app.py b/app.py\nnew file mode 120000\n",
            "diff --git a/app.py b/app.py\nrename from app.py\nrename to evil.py\n",
            "diff --git a/app.py b/app.py\nGIT binary patch\n",
            "diff --git a/other.py b/other.py\n--- a/other.py\n+++ b/other.py\n",
        ):
            ok, err = peer_offload.validate_l2_patch_diff(bad_diff, ["app.py"])
            self.assertFalse(ok, f"Should reject: {bad_diff}")
            self.assertTrue(bool(err))

    def test_peer_server_l1_l2_auth_quota_flagship_and_role_pool_integration(self) -> None:
        calls: list[dict[str, Any]] = []

        def fake_run(prompt: str, **kw: Any) -> Any:
            calls.append({"prompt": prompt, **kw})
            if kw.get("scene") == "exec":
                p = pathlib.Path(kw["cwd"]) / "app.py"
                p.write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
            return types.SimpleNamespace(
                ok=True,
                text="peer_ok:" + prompt,
                backend="pi",
                model=kw.get("model") or "cheap-worker",
                resolved_model="cheap-worker",
                resolved_model_observable=True,
                duration_ms=55,
                turns=1,
                input_tokens=100,
                output_tokens=40,
                cache_read_tokens=0,
                cache_write_tokens=0,
                reasoning_tokens=0,
                cost_usd=0.0002,
                cost_from_provider=True,
                error="",
            )

        srv = peer_offload.create_peer_server(
            run_offload_fn=fake_run,
            host="127.0.0.1",
            port=0,
            allow_l2_patch=True,
            local_backend="pi",
            peers_file=self.peers_file,
            state_dir=self.state_dir,
        )
        port = int(srv.server_address[1])
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), th.join(timeout=2)))

        cfg = {
            "peers": {
                "remotes": {
                    "mac-mini": {
                        "url": f"http://127.0.0.1:{port}",
                        "peer_id": "laptop",
                        "token_env": "AO_TEST_PEER_TOK",
                        "default_model": "cheap-worker",
                        "capability_band": "exec",
                        "billing": "subscription",
                        "allowed_scenes": ["fast", "research", "review-diff"],
                        "allow_l2_patch": True,
                    }
                }
            },
            "role_pool": {
                "worker": ["peer:mac-mini", "grok:grok-4.7-build-fast"],
            },
        }
        env = {"AO_TEST_PEER_TOK": self.secret_tok}

        # 1) Health probe succeeds
        pr = peer_offload.probe_remote_peer("mac-mini", user_config=cfg, env=env)
        self.assertTrue(pr["ok"], pr)
        self.assertTrue(pr["health"]["capabilities"]["l2_patch"])

        # 2) L1 stateless read offload succeeds and materializes app.py in ephemeral tmp_dir
        res_l1 = peer_offload.call_remote_peer(
            peer_id="mac-mini",
            scene="research",
            access="read",
            prompt="explain app.py",
            cwd=str(self.ws_dir),
            files=["app.py"],
            user_config=cfg,
            env=env,
        )
        self.assertTrue(res_l1["ok"], res_l1)
        self.assertIn("peer_ok:explain app.py", res_l1["parsed"]["text"])
        self.assertFalse(calls[-1]["allow_brain"])
        self.assertFalse(calls[-1]["web"])

        # 3) L2 opt-in patch offload returns verified scoped unified diff
        res_l2 = peer_offload.call_remote_peer(
            peer_id="mac-mini",
            scene="exec",
            access="write",
            prompt="change hi to hello",
            cwd=str(self.ws_dir),
            files=["app.py"],
            user_config=cfg,
            env=env,
        )
        self.assertTrue(res_l2["ok"], res_l2)
        self.assertIn("-    return 'hi'", res_l2["parsed"]["text"])
        self.assertIn("+    return 'hello'", res_l2["parsed"]["text"])

        # 4) Flagship model rejected fail-closed!
        with self.assertRaises(peer_offload.PeerOffloadError):
            peer_offload.call_remote_peer(
                peer_id="mac-mini",
                scene="research",
                access="read",
                prompt="hi",
                model="claude-opus-4-6",
                cwd=str(self.ws_dir),
                user_config=cfg,
                env=env,
            )

        # 5) Third run succeeds, fourth run hits daily quota limit (max_daily_runs=3 -> HTTP 429)
        res_3 = peer_offload.call_remote_peer(
            peer_id="mac-mini", scene="fast", access="read", prompt="run3", cwd=str(self.ws_dir), user_config=cfg, env=env
        )
        self.assertTrue(res_3["ok"])
        res_4 = peer_offload.call_remote_peer(
            peer_id="mac-mini", scene="fast", access="read", prompt="run4", cwd=str(self.ws_dir), user_config=cfg, env=env
        )
        self.assertFalse(res_4["ok"])
        self.assertIn("429", res_4["error"])

        # 6) role_pool & routing_scores parse `peer:mac-mini` into `peer:mac-mini/cheap-worker`
        pool = role_pool.get_role_pool("worker", cfg)
        self.assertEqual(pool[0]["kind"], "peer")
        self.assertEqual(pool[0]["backend"], "remote")
        self.assertEqual(role_pool.candidate_target_key(pool[0]), "peer:mac-mini/cheap-worker")
        self.assertEqual(backends.resolve_transport_dispatch("peer:mac-mini")["backend"], "remote")

        # 7) Web UI /api/peers/probe is Tier L1 local_only (locked remotely!)
        self.assertEqual(ui_auth.resolve_endpoint_tier("POST", "/api/peers/probe"), "local_only")
        rem_sum = peer_offload.collect_peers_ui_summary(user_config=cfg, env=env, access_context="remote")
        self.assertTrue(rem_sum[0]["url"].startswith("peer#"))

        # 8) L2 patch MUST reject when server local_backend is None (must explicitly specify sandboxed codex/pi)
        srv_nosb = peer_offload.create_peer_server(
            run_offload_fn=fake_run,
            host="127.0.0.1",
            port=0,
            allow_l2_patch=True,
            local_backend=None,
            peers_file=self.peers_file,
            state_dir=self.root / "state2",
        )
        port2 = int(srv_nosb.server_address[1])
        th2 = threading.Thread(target=srv_nosb.serve_forever, daemon=True)
        th2.start()
        self.addCleanup(lambda: (srv_nosb.shutdown(), srv_nosb.server_close(), th2.join(timeout=2)))
        cfg2 = json.loads(json.dumps(cfg))
        cfg2["peers"]["remotes"]["mac-mini"]["url"] = f"http://127.0.0.1:{port2}"
        res_nosb = peer_offload.call_remote_peer(
            peer_id="mac-mini", scene="exec", access="write", prompt="edit", cwd=str(self.ws_dir), files=["app.py"], user_config=cfg2, env=env
        )
        self.assertFalse(res_nosb["ok"])
        self.assertIn("l2_requires_sandboxed_backend", str(res_nosb.get("config_error") or ""))

        # 9) Anti-loop guard blocks outbound peer calls from inside peer server thread
        peer_offload._PEER_EXEC_CTX.in_peer_server = True
        try:
            with self.assertRaises(peer_offload.PeerOffloadError):
                peer_offload.call_remote_peer(
                    peer_id="mac-mini", scene="fast", access="read", prompt="loop", cwd=str(self.ws_dir), user_config=cfg, env=env
                )
        finally:
            peer_offload._PEER_EXEC_CTX.in_peer_server = False


if __name__ == "__main__":
    unittest.main()
