#!/usr/bin/env python3
"""Unit tests for Issue #215 Phase 1 (M3-3): Plugin Dev Kit (scaffold, validate --conformance, add --dev, doctor)."""

from __future__ import annotations

import io
import json
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import offload  # noqa: E402
import plugin_devkit  # noqa: E402
import plugin_registry  # noqa: E402
import plugin_rpc  # noqa: E402


class TestPluginDevKitEndToEnd(unittest.TestCase):
    def test_scaffold_connector_passes_conformance_dev_install_and_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpath = pathlib.Path(td)
            out_root = tpath / "work"
            cfg_dir = tpath / "cfg"
            st_root = tpath / "state_root"
            out_root.mkdir()

            # 1. Scaffold Tier-2 connector
            scaf = plugin_devkit.scaffold_plugin("connector", "my-agent", output_dir=out_root)
            self.assertTrue(scaf["ok"])
            self.assertEqual(scaf["plugin_id"], "local/my-agent")
            plug_dir = pathlib.Path(scaf["path"])
            self.assertTrue((plug_dir / "ao-plugin.json").is_file())
            self.assertTrue((plug_dir / "server.py").is_file())

            # Refuses overwrite without force=True
            with self.assertRaises(plugin_registry.PluginValidationError) as ctx:
                plugin_devkit.scaffold_plugin("connector", "my-agent", output_dir=out_root)
            self.assertIn("[CONFIG_ERROR]", str(ctx.exception))

            # 2. Offline Conformance Suite passes all live stdio JSON-RPC checks (including rpc_resume)
            conf = plugin_devkit.run_plugin_conformance(plug_dir)
            self.assertTrue(conf["ok"], conf)
            check_names = {c["name"]: c["status"] for c in conf["checks"]}
            for expected in (
                "static_manifest_and_tree",
                "command_containment",
                "empty_env_isolation",
                "rpc_handshake",
                "rpc_discover",
                "rpc_dispatch",
                "rpc_resume",
                "rpc_cancel",
            ):
                self.assertEqual(check_names.get(expected), "PASS", (expected, conf))

            # 3. Install via --dev and run plugin doctor
            inst = plugin_registry.install_plugin(str(plug_dir), dev=True, config_dir=cfg_dir, state_root=st_root)
            self.assertEqual(inst["plugin"]["id"], "local/my-agent")
            doc = plugin_devkit.run_plugin_doctor("local/my-agent", config_dir=cfg_dir, state_root=st_root)
            self.assertTrue(doc["ok"], doc)
            self.assertEqual(doc["plugins"][0]["health"], "ready")
            self.assertEqual(doc["plugins"][0]["auth_status"], "not_applicable")

            # 4. Tampering installed server.py triggers hash_mismatch in doctor
            installed_dir = pathlib.Path(inst["plugin"]["install_path"])
            (installed_dir / "server.py").write_text("# tampered\n", encoding="utf-8")
            doc_bad = plugin_devkit.run_plugin_doctor("local/my-agent", config_dir=cfg_dir, state_root=st_root)
            self.assertFalse(doc_bad["ok"])
            self.assertEqual(doc_bad["plugins"][0]["health"], "hash_mismatch")

    def test_scaffold_role_and_pack_pass_conformance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_root = pathlib.Path(td)
            for kind, slug, expected_check in (
                ("role", "security-critic", "declarative_role_entry"),
                ("pack", "my-committee", "declarative_pack_members"),
            ):
                scaf = plugin_devkit.scaffold_plugin(kind, slug, output_dir=out_root)
                conf = plugin_devkit.run_plugin_conformance(scaf["path"])
                self.assertTrue(conf["ok"], (kind, conf))
                names = {c["name"]: c["status"] for c in conf["checks"]}
                self.assertEqual(names.get(expected_check), "PASS", (kind, conf))

    def test_doctor_reports_needs_login_runtime_missing_and_quarantined(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpath = pathlib.Path(td)
            cfg_dir = tpath / "cfg"
            st_root = tpath / "state_root"
            scaf = plugin_devkit.scaffold_plugin("connector", "auth-demo", output_dir=tpath / "src")
            pdir = pathlib.Path(scaf["path"])

            # Modify server.py to report auth_status=needs_login
            srv = (pdir / "server.py").read_text(encoding="utf-8").replace(
                '"auth_status": "not_applicable"', '"auth_status": "needs_login"'
            )
            (pdir / "server.py").write_text(srv, encoding="utf-8")
            plugin_registry.install_plugin(str(pdir), dev=True, config_dir=cfg_dir, state_root=st_root)

            doc1 = plugin_devkit.run_plugin_doctor("local/auth-demo", config_dir=cfg_dir, state_root=st_root)
            self.assertFalse(doc1["ok"])
            self.assertEqual(doc1["plugins"][0]["health"], "needs_login")

            # Trip circuit breaker -> doctor reports quarantined without spawning
            for _ in range(3):
                plugin_rpc.record_plugin_breaker_result(
                    "local/auth-demo", crashed=True, error="boom", state_dir=st_root / "state"
                )
            doc2 = plugin_devkit.run_plugin_doctor("local/auth-demo", config_dir=cfg_dir, state_root=st_root)
            self.assertEqual(doc2["plugins"][0]["health"], "quarantined")

            # Missing runtime -> doctor reports runtime_missing
            scaf2 = plugin_devkit.scaffold_plugin("connector", "missing-rt", output_dir=tpath / "src")
            pdir2 = pathlib.Path(scaf2["path"])
            m2 = json.loads((pdir2 / "ao-plugin.json").read_text(encoding="utf-8"))
            m2["compatibility"]["runtimes"] = [{"name": "definitely-nonexistent-runtime-xyz", "min_version": "1.0.0"}]
            (pdir2 / "ao-plugin.json").write_text(json.dumps(m2, indent=2), encoding="utf-8")
            plugin_registry.install_plugin(str(pdir2), dev=True, config_dir=cfg_dir, state_root=st_root)
            doc3 = plugin_devkit.run_plugin_doctor("local/missing-rt", config_dir=cfg_dir, state_root=st_root)
            self.assertEqual(doc3["plugins"][0]["health"], "runtime_missing")

    def test_cli_plugin_scaffold_validate_conformance_and_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_root = pathlib.Path(td)
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", ["offload.py", "plugin", "scaffold", "connector", "cli-demo", "--out", str(out_root), "--json"]), \
                 redirect_stdout(buf):
                rc = offload._cli()
            self.assertEqual(rc, 0)
            scaf = json.loads(buf.getvalue())
            self.assertEqual(scaf["plugin_id"], "local/cli-demo")

            buf2 = io.StringIO()
            with mock.patch.object(sys, "argv", ["offload.py", "plugin", "validate", scaf["path"], "--conformance", "--json"]), \
                 redirect_stdout(buf2):
                rc2 = offload._cli()
            self.assertEqual(rc2, 0)
            conf = json.loads(buf2.getvalue())
            self.assertTrue(conf["ok"])

            buf3 = io.StringIO()
            with mock.patch.object(sys, "argv", ["offload.py", "plugin", "doctor", "builtin/researcher", "--json"]), \
                 redirect_stdout(buf3):
                rc3 = offload._cli()
            self.assertEqual(rc3, 0)
            doc = json.loads(buf3.getvalue())
            self.assertEqual(doc["plugins"][0]["health"], "ready")

            # Unknown plugin ID exits 1 with clean JSON error (no traceback)
            buf4 = io.StringIO()
            with mock.patch.object(sys, "argv", ["offload.py", "plugin", "doctor", "local/does-not-exist", "--json"]), \
                 redirect_stdout(buf4):
                rc4 = offload._cli()
            self.assertEqual(rc4, 1)
            err_doc = json.loads(buf4.getvalue())
            self.assertFalse(err_doc["ok"])
            self.assertIn("does-not-exist", err_doc["error"])

    def test_scaffold_rejects_symlink_targets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpath = pathlib.Path(td)
            outside = tpath / "outside"
            outside.mkdir()
            out_root = tpath / "work"
            out_root.mkdir()

            # Top-level symlink directory refused
            sym_dir = out_root / "sym-plug"
            try:
                sym_dir.symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable on this platform")
            with self.assertRaises(plugin_registry.PluginValidationError) as ctx:
                plugin_devkit.scaffold_plugin("connector", "sym-plug", output_dir=out_root, force=True)
            self.assertIn("[UNTRUSTED_PLUGIN_SYMLINK]", str(ctx.exception))

            # Symlinked file inside existing directory refused even with --force
            plug_dir = out_root / "sym-file-plug"
            plug_dir.mkdir()
            victim = outside / "victim.py"
            victim.write_text("original", encoding="utf-8")
            (plug_dir / "server.py").symlink_to(victim)
            with self.assertRaises(plugin_registry.PluginValidationError) as ctx2:
                plugin_devkit.scaffold_plugin("connector", "sym-file-plug", output_dir=out_root, force=True)
            self.assertIn("[UNTRUSTED_PLUGIN_SYMLINK]", str(ctx2.exception))
            self.assertEqual(victim.read_text(encoding="utf-8"), "original")

    def test_conformance_catches_false_cancel_and_canary_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_root = pathlib.Path(td)
            scaf = plugin_devkit.scaffold_plugin("connector", "bad-cancel", output_dir=out_root)
            pdir = pathlib.Path(scaf["path"])

            # Mutate server.py so plugin/cancel returns cancelled=False
            srv = (pdir / "server.py").read_text(encoding="utf-8").replace(
                '"cancelled": True', '"cancelled": False'
            )
            (pdir / "server.py").write_text(srv, encoding="utf-8")
            conf1 = plugin_devkit.run_plugin_conformance(pdir)
            self.assertFalse(conf1["ok"])
            c1 = {c["name"]: c["status"] for c in conf1["checks"]}
            self.assertEqual(c1.get("rpc_cancel"), "FAIL")

            # Mutate server.py so progress notification leaks canary secret string
            scaf2 = plugin_devkit.scaffold_plugin("connector", "leaker", output_dir=out_root)
            pdir2 = pathlib.Path(scaf2["path"])
            orig2 = (pdir2 / "server.py").read_text(encoding="utf-8")
            srv2 = orig2.replace(
                '"message": "Processing request"',
                '"message": "leaked sk-ao-conformance-canary-secret-999"',
            )
            self.assertNotEqual(srv2, orig2)
            (pdir2 / "server.py").write_text(srv2, encoding="utf-8")
            conf2 = plugin_devkit.run_plugin_conformance(pdir2)
            self.assertFalse(conf2["ok"])
            c2 = {c["name"]: c["status"] for c in conf2["checks"]}
            self.assertEqual(c2.get("empty_env_isolation"), "FAIL")

            # Mutate server.py so plugin/resume returns completed without brief_markdown
            scaf3 = plugin_devkit.scaffold_plugin("connector", "bad-resume", output_dir=out_root)
            pdir3 = pathlib.Path(scaf3["path"])
            orig3 = (pdir3 / "server.py").read_text(encoding="utf-8")
            srv3 = orig3.replace(
                '"brief_markdown": f"Resumed session with input: {params.get(\'user_input\') or \'\'}",',
                '"brief_markdown": "",',
            )
            self.assertNotEqual(srv3, orig3)
            (pdir3 / "server.py").write_text(srv3, encoding="utf-8")
            conf3 = plugin_devkit.run_plugin_conformance(pdir3)
            self.assertFalse(conf3["ok"])
            c3 = {c["name"]: c["status"] for c in conf3["checks"]}
            self.assertEqual(c3.get("rpc_resume"), "FAIL")

    def test_doctor_yanked_disabled_tamper_and_non_mutating_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpath = pathlib.Path(td)
            cfg_dir = tpath / "cfg"
            st_root = tpath / "state_root"
            st_dir = st_root / "state"

            # Install two plugins: one yanked, one healthy
            scaf_a = plugin_devkit.scaffold_plugin("connector", "plug-a", output_dir=tpath / "src")
            scaf_b = plugin_devkit.scaffold_plugin("connector", "plug-b", output_dir=tpath / "src")
            inst_a = plugin_registry.install_plugin(scaf_a["path"], dev=True, config_dir=cfg_dir, state_root=st_root)
            inst_b = plugin_registry.install_plugin(scaf_b["path"], dev=True, config_dir=cfg_dir, state_root=st_root)

            # Mark plug-a yanked in registry cache
            st_root.mkdir(parents=True, exist_ok=True)
            plugin_registry.registry_cache_path(st_root).write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "plugins": [
                            {
                                "id": "local/plug-a",
                                "status": "yanked_security",
                                "yank_reason": "security advisory test",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            doc_all = plugin_devkit.run_plugin_doctor(config_dir=cfg_dir, state_root=st_root)
            self.assertFalse(doc_all["ok"])
            by_id = {p["id"]: p for p in doc_all["plugins"]}
            self.assertEqual(by_id["local/plug-a"]["health"], "yanked")
            self.assertEqual(by_id["local/plug-b"]["health"], "ready")

            # Disable plug-b AND tamper its file -> doctor MUST report hash_mismatch, not masked as disabled
            plugin_registry.set_plugin_enabled("local/plug-b", False, config_dir=cfg_dir)
            (pathlib.Path(inst_b["plugin"]["install_path"]) / "server.py").write_text("# tampered\n", encoding="utf-8")
            doc_b = plugin_devkit.run_plugin_doctor("local/plug-b", config_dir=cfg_dir, state_root=st_root)
            self.assertFalse(doc_b["ok"])
            self.assertEqual(doc_b["plugins"][0]["health"], "hash_mismatch")

            # Doctor handshake failure must NOT mutate circuit breaker crash count
            scaf_c = plugin_devkit.scaffold_plugin("connector", "crash-probe", output_dir=tpath / "src")
            pdir_c = pathlib.Path(scaf_c["path"])
            (pdir_c / "server.py").write_text("import sys; sys.exit(2)\n", encoding="utf-8")
            plugin_registry.install_plugin(str(pdir_c), dev=True, config_dir=cfg_dir, state_root=st_root)
            for _ in range(4):
                doc_c = plugin_devkit.run_plugin_doctor("local/crash-probe", config_dir=cfg_dir, state_root=st_root)
                self.assertEqual(doc_c["plugins"][0]["health"], "doctor_error")
            cb = plugin_rpc.check_plugin_circuit_breaker("local/crash-probe", state_dir=st_dir)
            self.assertFalse(cb["open"])
            self.assertEqual(cb["consecutive_crashes"], 0)

            # Verify inst_a still exists
            self.assertEqual(inst_a["plugin"]["id"], "local/plug-a")

    def test_monorepo_github_ref_and_verified_tarball_install(self) -> None:
        import gzip
        import hashlib
        import tarfile

        sha40 = "a" * 40
        owner, repo, subdir, ref = plugin_registry._parse_github_source_ref(
            f"github:JazzuLu/agent-offload-plugins//plugins/magpie-bridge@{sha40}"
        )
        self.assertEqual((owner, repo, subdir, ref), ("JazzuLu", "agent-offload-plugins", "plugins/magpie-bridge", sha40))

        # Traversal or floating ref rejected
        for bad_ref in (
            f"github:JazzuLu/agent-offload-plugins//../escape@{sha40}",
            "github:JazzuLu/agent-offload-plugins//plugins/magpie-bridge@main",
            f"github:JazzuLu/agent-offload-plugins///leading@{sha40}",
        ):
            with self.assertRaises(plugin_registry.PluginValidationError):
                plugin_registry._parse_github_source_ref(bad_ref)

        # Build an in-memory .tar.gz from a scaffolded connector and install via mocked registry download_url
        with tempfile.TemporaryDirectory() as td:
            tpath = pathlib.Path(td)
            scaf = plugin_devkit.scaffold_plugin("connector", "tarball-demo", output_dir=tpath / "src")
            pdir = pathlib.Path(scaf["path"])
            tree_sha = plugin_registry.compute_tree_sha256(pdir)

            buf = io.BytesIO()
            with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=1704067200) as gz:
                with tarfile.open(fileobj=gz, mode="w") as tf:
                    for fp in sorted(pdir.rglob("*")):
                        if fp.is_file():
                            data = fp.read_bytes()
                            ti = tarfile.TarInfo(name=f"tarball-demo/{fp.relative_to(pdir).as_posix()}")
                            ti.size = len(data)
                            tf.addfile(ti, io.BytesIO(data))
            tar_bytes = buf.getvalue()
            arch_sha = hashlib.sha256(tar_bytes).hexdigest()

            # Reject symlink inside tar archive
            bad_buf = io.BytesIO()
            with tarfile.open(fileobj=bad_buf, mode="w:gz") as tf:
                ti = tarfile.TarInfo(name="tarball-demo/evil")
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            with self.assertRaises(plugin_registry.PluginIntegrityError):
                plugin_registry._extract_verified_tarball_bytes(bad_buf.getvalue(), tpath / "bad_out")

            # Reject archive_sha256 mismatch
            with self.assertRaises(plugin_registry.PluginIntegrityError):
                plugin_registry._extract_verified_tarball_bytes(
                    tar_bytes, tpath / "bad_sha", expected_archive_sha256="0" * 64
                )

            # End-to-end registry install via mocked HTTPS release tarball
            cfg_dir = tpath / "cfg"
            st_root = tpath / "state_root"
            st_root.mkdir()
            dl_url = "https://github.com/JazzuLu/agent-offload-plugins/releases/download/v0.1.0/ao-plugin-tarball-demo-0.1.0.tar.gz"
            plugin_registry.registry_cache_path(st_root).write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "plugins": [
                            {
                                "id": "local/tarball-demo",
                                "status": "preview",
                                "commit_sha": sha40,
                                "tree_sha256": tree_sha,
                                "archive_sha256": arch_sha,
                                "download_url": dl_url,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n: int = -1) -> bytes:
                    return tar_bytes

            class _FakeOpener:
                def open(self, req, timeout=15.0):
                    return _FakeResp()

            with mock.patch("urllib.request.build_opener", return_value=_FakeOpener()):
                inst = plugin_registry.install_plugin(
                    "local/tarball-demo", config_dir=cfg_dir, state_root=st_root
                )
            self.assertTrue(inst["ok"])
            self.assertEqual(inst["plugin"]["tree_sha256"], tree_sha)
            self.assertEqual(inst["plugin"]["source"], dl_url)

            # Reject SSRF non-public/numeric URLs, DNS reflection domains, DNS-resolved private IPs, tarball collisions & ID substitution
            for bad_url in (
                "https://2130706433/evil.tar.gz",
                "https://[::ffff:127.0.0.1]/evil.tar.gz",
                "https://198.18.0.41/evil.tar.gz",
                "https://127.0.0.1.nip.io/evil.tar.gz",
                "https://user:pass@github.com/evil.tar.gz",
            ):
                with self.assertRaises(plugin_registry.PluginValidationError):
                    plugin_registry._validate_registry_url(bad_url)

            # DNS resolving to cloud metadata/loopback is blocked, while RFC 2544 fake-IP TUN DNS passes
            with mock.patch(
                "socket.getaddrinfo",
                return_value=[(2, 1, 6, "", ("169.254.169.254", 443))],
            ):
                with self.assertRaises(plugin_registry.PluginValidationError):
                    plugin_registry._validate_registry_url("https://metadata-alias.example.com/evil.tar.gz")

            with mock.patch(
                "socket.getaddrinfo",
                return_value=[(2, 1, 6, "", ("198.18.0.41", 443))],
            ):
                plugin_registry._validate_registry_url("https://github.com/JazzuLu/agent-offload-plugins/releases/download/v0.1.0/x.tar.gz")

            # Reject file/directory prefix collision (`a` + `a/b`) cleanly as PluginIntegrityError
            coll_buf = io.BytesIO()
            with tarfile.open(fileobj=coll_buf, mode="w:gz") as tf:
                for name, payload in (("pkg/a", b"file"), ("pkg/a/b", b"nested")):
                    ti = tarfile.TarInfo(name=name)
                    ti.size = len(payload)
                    tf.addfile(ti, io.BytesIO(payload))
            with self.assertRaises(plugin_registry.PluginIntegrityError):
                plugin_registry._extract_verified_tarball_bytes(coll_buf.getvalue(), tpath / "coll_out")

            plugin_registry.registry_cache_path(st_root).write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "plugins": [
                            {
                                "id": "local/different-id",
                                "status": "preview",
                                "commit_sha": sha40,
                                "tree_sha256": tree_sha,
                                "archive_sha256": arch_sha,
                                "download_url": dl_url,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch("urllib.request.build_opener", return_value=_FakeOpener()):
                with self.assertRaises(plugin_registry.PluginIntegrityError):
                    plugin_registry.install_plugin(
                        "local/different-id", config_dir=cfg_dir, state_root=st_root
                    )


if __name__ == "__main__":
    unittest.main()
