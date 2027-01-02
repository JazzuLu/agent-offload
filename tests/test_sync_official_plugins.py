"""Offline unit tests for scripts/sync_official_plugins.py."""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import pathlib
import sys
import tarfile
import tempfile
import threading
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_registry as br  # noqa: E402
import plugin_registry as pr  # noqa: E402
import sync_official_plugins as sop  # noqa: E402


def _make_manifest(
    *,
    slug: str = "demo-bot",
    version: str = "0.1.1",
    network: list[str] | None = None,
    breaking: bool | None = None,
    auth_migration: dict[str, str] | None = None,
) -> dict:
    m: dict = {
        "schema_version": 1,
        "api_version": "2.0",
        "id": f"official/{slug}",
        "version": version,
        "license": "MIT",
        "kind": "connector",
        "subtype": "personal-agent",
        "name": {"en": "Demo Bot", "zh": "演示机器人"},
        "summary": {"en": "Demo connector.", "zh": "演示连接器。"},
        "provides": ["connector.personal_agent"],
        "capabilities": ["web_research"],
        "compatibility": {"min_ao_version": "2.1.0", "os": ["macos", "linux", "windows"]},
        "trust_tier": "external",
        "billing_hint": "subscription",
        "trust": {
            "integration_mode": "official-api",
            "quota_isolation": "independent_consumer",
            "writes_workspace": False,
            "permissions": {
                "network": network if network is not None else ["api.example.com"],
                "env": ["DEMO_API_KEY"],
                "filesystem": ["plugin_data_dir_only"],
            },
        },
        "transport": {
            "type": "stdio-rpc",
            "protocol_version": "2.0",
            "command": ["python3", "server.py"],
        },
    }
    if breaking is not None:
        m["breaking"] = breaking
    if auth_migration is not None:
        m["auth_migration"] = auth_migration
    return m


def _pack_plugin_tar(slug: str, manifest: dict, extra_files: dict[str, bytes] | None = None) -> tuple[bytes, str, str]:
    with tempfile.TemporaryDirectory() as td:
        pdir = pathlib.Path(td) / slug
        pdir.mkdir(parents=True)
        (pdir / "ao-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        (pdir / "server.py").write_text("print('ok')\n", encoding="utf-8")
        for rel, content in (extra_files or {}).items():
            fp = pdir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(content)
        tree_sha = pr.compute_tree_sha256(pdir)

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for item in sorted(pdir.rglob("*")):
                if item.is_file():
                    arcname = f"{slug}/{item.relative_to(pdir).as_posix()}"
                    tf.add(item, arcname=arcname)
        tar_bytes = buf.getvalue()
        archive_sha = hashlib.sha256(tar_bytes).hexdigest()
        return tar_bytes, archive_sha, tree_sha


class _StaticHandler(http.server.BaseHTTPRequestHandler):
    files: dict[str, bytes] = {}

    def do_GET(self) -> None:
        payload = self.files.get(self.path)
        if payload is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


class TestSyncOfficialPlugins(unittest.TestCase):
    def _serve(self, files: dict[str, bytes]):
        handler = type("BoundHandler", (_StaticHandler,), {"files": dict(files)})
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        return base

    def _write_existing_entry(self, root: pathlib.Path, slug: str, manifest: dict, **overrides) -> pathlib.Path:
        official_dir = root / "registry" / "plugins" / "official"
        official_dir.mkdir(parents=True, exist_ok=True)
        entry = dict(manifest)
        entry.update(
            {
                "origin": "official",
                "verification": "official",
                "status": "preview",
                "source_repo": sop.DEFAULT_SOURCE_REPO,
                "source_subdir": f"plugins/{slug}",
                "commit_sha": "a" * 40,
                "tree_sha256": "b" * 64,
                "archive_sha256": "c" * 64,
                "download_url": f"https://github.com/{sop.DEFAULT_SOURCE_REPO}/releases/download/v0.1.0/ao-plugin-{slug}-0.1.0.tar.gz",
                "ratings": json.loads(json.dumps(br.DEFAULT_RATINGS_SLOT)),
                "tags": [slug, "custom-tag"],
            }
        )
        entry.update(overrides)
        p = official_dir / f"{slug}.json"
        p.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return p

    def test_safe_patch_sets_safe_auto_merge_true_and_preserves_curated_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            old_m = _make_manifest(version="0.1.0")
            entry_path = self._write_existing_entry(root, "demo-bot", old_m)

            new_m = _make_manifest(version="0.1.1")
            tar_bytes, arch_sha, tree_sha = _pack_plugin_tar("demo-bot", new_m)
            pins = {
                "schema_version": 1,
                "commit_sha": "1" * 40,
                "plugins": [
                    {
                        "id": "official/demo-bot",
                        "slug": "demo-bot",
                        "version": "0.1.1",
                        "subdir": "plugins/demo-bot",
                        "archive": "ao-plugin-demo-bot-0.1.1.tar.gz",
                        "archive_sha256": arch_sha,
                        "tree_sha256": tree_sha,
                    }
                ],
            }
            base = self._serve(
                {
                    "/pins.json": json.dumps(pins).encode("utf-8"),
                    "/ao-plugin-demo-bot-0.1.1.tar.gz": tar_bytes,
                }
            )
            report = sop.sync_official_plugins(
                tag="v0.4.1",
                root=root,
                pins_url=f"{base}/pins.json",
                tarball_base_url=base,
            )
            self.assertTrue(report["has_changes"])
            self.assertTrue(report["safe_auto_merge"])
            self.assertEqual(report["review_reasons"], [])
            saved = json.loads(entry_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["version"], "0.1.1")
            self.assertEqual(saved["tree_sha256"], tree_sha)
            self.assertEqual(saved["archive_sha256"], arch_sha)
            self.assertEqual(saved["tags"], ["demo-bot", "custom-tag"])
            self.assertEqual(
                saved["download_url"],
                f"https://github.com/{sop.DEFAULT_SOURCE_REPO}/releases/download/v0.4.1/ao-plugin-demo-bot-0.1.1.tar.gz",
            )

    def test_privilege_escalation_and_breaking_force_manual_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            old_m = _make_manifest(version="0.1.0", network=["api.example.com"])
            self._write_existing_entry(root, "demo-bot", old_m)

            new_m = _make_manifest(
                version="0.2.0",
                network=["api.example.com", "extra.example.com"],
                breaking=True,
                auth_migration={"from": "api_key", "to": "pkce"},
            )
            tar_bytes, arch_sha, tree_sha = _pack_plugin_tar("demo-bot", new_m)
            pins = {
                "schema_version": 1,
                "commit_sha": "2" * 40,
                "plugins": [
                    {
                        "id": "official/demo-bot",
                        "slug": "demo-bot",
                        "version": "0.2.0",
                        "subdir": "plugins/demo-bot",
                        "archive": "ao-plugin-demo-bot-0.2.0.tar.gz",
                        "archive_sha256": arch_sha,
                        "tree_sha256": tree_sha,
                    }
                ],
            }
            base = self._serve(
                {
                    "/pins.json": json.dumps(pins).encode("utf-8"),
                    "/ao-plugin-demo-bot-0.2.0.tar.gz": tar_bytes,
                }
            )
            report = sop.sync_official_plugins(
                tag="v0.5.0",
                root=root,
                pins_url=f"{base}/pins.json",
                tarball_base_url=base,
            )
            self.assertTrue(report["has_changes"])
            self.assertFalse(report["safe_auto_merge"])
            joined = "\n".join(report["review_reasons"])
            self.assertIn("privilege_escalation", joined)
            self.assertIn("breaking_flag", joined)
            self.assertIn("auth_migration", joined)

    def test_yanked_security_status_is_preserved_and_blocks_auto_merge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            old_m = _make_manifest(version="0.1.0")
            entry_path = self._write_existing_entry(
                root,
                "demo-bot",
                old_m,
                status="yanked_security",
                yank_reason="CVE-test",
            )
            new_m = _make_manifest(version="0.1.1")
            tar_bytes, arch_sha, tree_sha = _pack_plugin_tar("demo-bot", new_m)
            pins = {
                "schema_version": 1,
                "commit_sha": "3" * 40,
                "plugins": [
                    {
                        "id": "official/demo-bot",
                        "slug": "demo-bot",
                        "version": "0.1.1",
                        "subdir": "plugins/demo-bot",
                        "archive": "ao-plugin-demo-bot-0.1.1.tar.gz",
                        "archive_sha256": arch_sha,
                        "tree_sha256": tree_sha,
                    }
                ],
            }
            base = self._serve(
                {
                    "/pins.json": json.dumps(pins).encode("utf-8"),
                    "/ao-plugin-demo-bot-0.1.1.tar.gz": tar_bytes,
                }
            )
            report = sop.sync_official_plugins(
                tag="v0.5.1",
                root=root,
                pins_url=f"{base}/pins.json",
                tarball_base_url=base,
            )
            self.assertFalse(report["safe_auto_merge"])
            self.assertIn("yanked_security:official/demo-bot", report["review_reasons"])
            saved = json.loads(entry_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "yanked_security")
            self.assertEqual(saved["yank_reason"], "CVE-test")

    def test_tampered_tree_sha256_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            new_m = _make_manifest(version="0.1.1")
            tar_bytes, arch_sha, _tree_sha = _pack_plugin_tar("demo-bot", new_m)
            pins = {
                "schema_version": 1,
                "commit_sha": "4" * 40,
                "plugins": [
                    {
                        "id": "official/demo-bot",
                        "slug": "demo-bot",
                        "version": "0.1.1",
                        "subdir": "plugins/demo-bot",
                        "archive": "ao-plugin-demo-bot-0.1.1.tar.gz",
                        "archive_sha256": arch_sha,
                        "tree_sha256": "0" * 64,
                    }
                ],
            }
            base = self._serve(
                {
                    "/pins.json": json.dumps(pins).encode("utf-8"),
                    "/ao-plugin-demo-bot-0.1.1.tar.gz": tar_bytes,
                }
            )
            with self.assertRaisesRegex(sop.SyncError, "tree_sha256 mismatch"):
                sop.sync_official_plugins(
                    tag="v0.5.2",
                    root=root,
                    pins_url=f"{base}/pins.json",
                    tarball_base_url=base,
                )

    def test_production_url_pinning_rejects_untrusted_host(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(sop.SyncError, "Production pins_url must exactly match"):
                sop.sync_official_plugins(
                    tag="v0.5.3",
                    root=pathlib.Path(td),
                    pins_url="https://evil.example.com/pins.json",
                )


if __name__ == "__main__":
    unittest.main()
