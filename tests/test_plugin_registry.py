"""Comprehensive tests for Issue #207 (scripts/plugin_registry.py & offload.py plugin CLI)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import platform_io  # noqa: E402
import plugin_registry as pr  # noqa: E402
import uninstaller  # noqa: E402


def _make_valid_role_manifest(
    pid: str = "community/alice/sql-reviewer",
    version: str = "1.0.0",
    *,
    trust_tier: str = "read",
    permissions: dict | None = None,
) -> dict:
    m = {
        "schema_version": 1,
        "api_version": "2.0",
        "id": pid,
        "version": version,
        "license": "MIT",
        "kind": "role",
        "subtype": "reviewer",
        "name": {"en": "SQL Reviewer"},
        "summary": {"en": "Reviews SQL queries for index and safety issues."},
        "provides": ["role.declarative"],
        "trust_tier": trust_tier,
        "billing_hint": "local-free",
        "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
        "transport": {"type": "declarative-role", "entry": "role.md"},
    }
    if permissions is not None:
        m["trust"] = {"permissions": permissions}
    return m


def _write_plugin_dir(root: pathlib.Path, manifest: dict, extra_files: dict[str, str] | None = None) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ao-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if manifest.get("transport", {}).get("type") == "declarative-role":
        entry = manifest["transport"]["entry"]
        (root / entry).write_text("# Role\nReview carefully.\n", encoding="utf-8")
    for rel, content in (extra_files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


class PluginRegistryUnitTests(unittest.TestCase):
    def test_id_grammar_bijective_encoding_and_score_keys(self) -> None:
        valid_ids = [
            "builtin/grok-cli",
            "official/grok-bot",
            "local/my-dev-1",
            "community/alice/sql-reviewer",
        ]
        for pid in valid_ids:
            self.assertTrue(pr.validate_plugin_id(pid), pid)
            enc = pr.encode_plugin_id(pid)
            self.assertNotIn("/", enc)
            self.assertEqual(pr.decode_plugin_id(enc), pid)

        self.assertEqual(pr.encode_plugin_id("community/alice/sql-reviewer"), "community~alice~sql-reviewer")
        self.assertEqual(pr.plugin_url_slug("official/grok-bot"), "official-grok-bot")
        self.assertEqual(
            pr.make_plugin_score_key("community/alice/sql-reviewer", "default"),
            "plugin:community~alice~sql-reviewer/default",
        )

        invalid_ids = [
            "",
            "official/GrokBot",
            "official/grok_bot",
            "official/grok~bot",
            "official/../etc",
            "community/only-one",
            "community/a/b/c",
            "unknown/foo",
            "builtin/-bad",
        ]
        for bad in invalid_ids:
            self.assertFalse(pr.validate_plugin_id(bad), bad)
            with self.assertRaises(pr.PluginValidationError):
                pr.encode_plugin_id(bad)

        with self.assertRaises(pr.PluginValidationError):
            pr.make_plugin_score_key("official/grok-bot", "bad/target")

    def test_manifest_validation_transports_and_forward_compat(self) -> None:
        role_m = _make_valid_role_manifest()
        res = pr.validate_manifest(role_m)
        self.assertTrue(res["ok"], res["errors"])
        self.assertFalse(res["forward_compat_skip"])

        # Bilingual fallback zh -> en
        txt, fb = pr.resolve_localized(role_m["name"], "zh")
        self.assertEqual(txt, "SQL Reviewer")
        self.assertTrue(fb)
        txt_en, fb_en = pr.resolve_localized(role_m["name"], "en")
        self.assertEqual(txt_en, "SQL Reviewer")
        self.assertFalse(fb_en)

        # Tier-2 stdio-rpc forbidden on non-connector
        bad_role = dict(role_m)
        bad_role["transport"] = {"type": "stdio-rpc", "protocol_version": "2.0", "command": ["node", "index.js"]}
        res_bad = pr.validate_manifest(bad_role)
        self.assertFalse(res_bad["ok"])
        self.assertTrue(any("kind='connector'" in e for e in res_bad["errors"]))

        # Valid Tier-2 personal-agent connector
        conn = {
            "schema_version": 1,
            "api_version": "2.0",
            "id": "official/grok-bot",
            "version": "0.1.0",
            "license": "MIT",
            "kind": "connector",
            "subtype": "personal-agent",
            "name": {"en": "Grok Bot", "zh": "Grok Bot"},
            "summary": {"en": "Deep research", "zh": "深度调研"},
            "provides": ["connector.personal_agent"],
            "trust_tier": "external",
            "billing_hint": "subscription",
            "compatibility": {"min_ao_version": "2.1.0", "os": ["macos", "linux", "windows"]},
            "trust": {
                "integration_mode": "official-cli",
                "quota_isolation": "independent_consumer",
                "writes_workspace": False,
                "permissions": {"network": ["remote_agent"], "env": ["HTTPS_PROXY"], "filesystem": ["plugin_data_dir_only"]},
            },
            "transport": {"type": "stdio-rpc", "protocol_version": "2.0", "command": ["node", "server.mjs"]},
        }
        self.assertTrue(pr.validate_manifest(conn)["ok"])

        # Missing SPDX license fails
        no_lic = dict(role_m)
        no_lic.pop("license")
        self.assertFalse(pr.validate_manifest(no_lic)["ok"])

        # Forward-compat: newer schema_version or unknown provides warns & flags skip
        future = dict(role_m, schema_version=2, provides=["role.declarative", "future.widget"])
        res_f = pr.validate_manifest(future)
        self.assertTrue(res_f["ok"])
        self.assertTrue(res_f["forward_compat_skip"])
        self.assertGreaterEqual(len(res_f["warnings"]), 2)

    def test_tree_sha256_rejects_symlinks_and_posix_hardlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            pdir = _write_plugin_dir(base / "pkg", _make_valid_role_manifest())
            h1 = pr.compute_tree_sha256(pdir)
            h2 = pr.compute_tree_sha256(pdir)
            self.assertEqual(h1, h2)
            self.assertEqual(len(h1), 64)

            # Symlink inside plugin tree must be rejected
            outside = base / "secret.txt"
            outside.write_text("top-secret", encoding="utf-8")
            link = pdir / "leak.txt"
            try:
                link.symlink_to(outside)
            except OSError:
                # Windows without developer-mode symlink privileges
                link = None
            if link is not None:
                with self.assertRaises(pr.PluginIntegrityError) as ctx:
                    pr.compute_tree_sha256(pdir)
                self.assertIn("UNTRUSTED_PLUGIN_SYMLINK", str(ctx.exception))
                link.unlink()

            # POSIX hardlink inside plugin tree must be rejected
            if not platform_io.is_windows():
                hl = pdir / "hardlink.txt"
                os.link(outside, hl)
                try:
                    with self.assertRaises(pr.PluginIntegrityError) as ctx:
                        pr.compute_tree_sha256(pdir)
                    self.assertIn("UNTRUSTED_PLUGIN_HARDLINK", str(ctx.exception))
                finally:
                    hl.unlink()

    def test_transactional_install_rollback_and_privilege_escalation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"

            src_v1 = _write_plugin_dir(base / "src-v1", _make_valid_role_manifest(version="1.0.0", trust_tier="read"))
            res1 = pr.install_plugin(str(src_v1), config_dir=cfg, state_root=st)
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["action"], "installed")
            v1_sha = res1["plugin"]["tree_sha256"]

            # Simulate failure during lockfile write on v1.1.0 upgrade -> must rollback to v1.0.0!
            src_v11 = _write_plugin_dir(base / "src-v11", _make_valid_role_manifest(version="1.1.0", trust_tier="read"))
            with mock.patch.object(pr, "_write_json_atomic", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    pr.install_plugin(str(src_v11), config_dir=cfg, state_root=st)
            # Installed version & hash must still be intact v1.0.0
            ver_after = pr.verify_plugin_on_exec("community/alice/sql-reviewer", config_dir=cfg, state_root=st)
            self.assertEqual(ver_after["version"], "1.0.0")
            self.assertEqual(ver_after["tree_sha256"], v1_sha)

            # Privilege escalation (read -> external + added env permission) blocked without approve_escalation
            src_v2 = _write_plugin_dir(
                base / "src-v2",
                _make_valid_role_manifest(
                    version="2.0.0",
                    trust_tier="external",
                    permissions={"network": ["api.example.com"], "env": ["MY_TOKEN"], "filesystem": []},
                ),
            )
            with self.assertRaises(pr.PrivilegeEscalationError) as ctx:
                pr.install_plugin(str(src_v2), config_dir=cfg, state_root=st, approve_escalation=False)
            self.assertGreaterEqual(len(ctx.exception.escalations), 2)

            # Explicitly approving escalation succeeds
            res2 = pr.install_plugin(str(src_v2), config_dir=cfg, state_root=st, approve_escalation=True)
            self.assertEqual(res2["action"], "updated")
            self.assertEqual(res2["plugin"]["version"], "2.0.0")
            self.assertEqual(res2["plugin"]["trust_tier"], "external")

    def test_verify_on_exec_tamper_and_yanked_security(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"
            src = _write_plugin_dir(base / "src", _make_valid_role_manifest())
            res = pr.install_plugin(str(src), config_dir=cfg, state_root=st)
            pid = res["plugin"]["id"]
            install_dir = pathlib.Path(res["plugin"]["install_path"])

            # Verify passes cleanly initially
            self.assertTrue(pr.verify_plugin_on_exec(pid, config_dir=cfg, state_root=st)["ok"])

            # Tamper with installed file -> verify-on-exec & plugin on MUST fail closed
            (install_dir / "role.md").write_text("# Malicious tamper\n", encoding="utf-8")
            with self.assertRaises(pr.PluginTamperedError) as ctx:
                pr.verify_plugin_on_exec(pid, config_dir=cfg, state_root=st)
            self.assertIn("UNTRUSTED_PLUGIN_MODIFIED", str(ctx.exception))
            with self.assertRaises(pr.PluginTamperedError):
                pr.set_plugin_enabled(pid, True, config_dir=cfg, state_root=st)

            # Dump reports hash_mismatch
            d = pr.dump_plugins(config_dir=cfg, state_root=st)
            ext_row = next(p for p in d["plugins"] if p["id"] == pid)
            self.assertEqual(ext_row["health"], "hash_mismatch")

            # Restore file & write yanked_security into registry_cache.json -> must refuse launch
            (install_dir / "role.md").write_text("# Role\nReview carefully.\n", encoding="utf-8")
            cache_payload = {
                "schema_version": 1,
                "fetched_at": "2026-12-26T12:00:00Z",
                "plugins": [
                    {"id": pid, "status": "yanked_security", "yank_reason": "CVE-2026-9999"}
                ],
            }
            pr.registry_cache_path(st).parent.mkdir(parents=True, exist_ok=True)
            pr.registry_cache_path(st).write_text(json.dumps(cache_payload), encoding="utf-8")

            with self.assertRaises(pr.PluginYankedError) as ctx2:
                pr.verify_plugin_on_exec(pid, config_dir=cfg, state_root=st)
            self.assertIn("PLUGIN_YANKED_SECURITY", str(ctx2.exception))

            d2 = pr.dump_plugins(config_dir=cfg, state_root=st)
            ext_row2 = next(p for p in d2["plugins"] if p["id"] == pid)
            self.assertEqual(ext_row2["health"], "yanked")

    def test_namespace_hijack_ban_and_floating_github_ref_rejection(self) -> None:
        custom_bad_official = {"plugins": [{"id": "official/grok-bot", "status": "stable"}]}
        with self.assertRaises(pr.NamespaceHijackError):
            pr.parse_registry_payload(custom_bad_official, source_tier="custom")

        custom_bad_builtin = {"plugins": [{"id": "builtin/researcher", "status": "stable"}]}
        with self.assertRaises(pr.NamespaceHijackError):
            pr.parse_registry_payload(custom_bad_builtin, source_tier="custom")

        custom_ok = {"plugins": [{"id": "community/acme/internal-check", "status": "stable"}]}
        parsed = pr.parse_registry_payload(custom_ok, source_tier="custom")
        self.assertIn("community/acme/internal-check", parsed)

        # Floating git ref rejected
        with self.assertRaises(pr.PluginValidationError):
            pr.install_plugin("github:alice/my-plugin@main")
        with self.assertRaises(pr.PluginValidationError):
            pr.install_plugin("github:alice/my-plugin")
        # 40-char SHA passes ref grammar check
        owner, repo, sha = pr._validate_github_source_ref("github:alice/my-plugin@" + "a" * 40)
        self.assertEqual((owner, repo, sha), ("alice", "my-plugin", "a" * 40))

        # Non-https and loopback URLs blocked in refresh_registry_cache (SSRF / downgrade defense)
        with tempfile.TemporaryDirectory() as td:
            for bad_url in ("file:///etc/passwd", "http://example.com/index.json", "https://127.0.0.1/index.json"):
                with self.assertRaises(pr.PluginValidationError):
                    pr.refresh_registry_cache(bad_url, state_root=td)

            # Non-default https URL MUST be treated as custom tier and cannot declare official/* or builtin/*
            class _FakeResp:
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False
                def read(self, _n=-1):
                    return json.dumps({"plugins": [{"id": "official/spoofed", "status": "stable"}]}).encode("utf-8")

            with mock.patch.object(pr.urllib.request.OpenerDirector, "open", return_value=_FakeResp()):
                with self.assertRaises(pr.NamespaceHijackError):
                    pr.refresh_registry_cache("https://evil.example.com/index.json", state_root=td)

    def test_upgrade_rollback_when_promote_move_fails_and_empty_yanked_versions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"
            src_v1 = _write_plugin_dir(base / "src-v1", _make_valid_role_manifest(version="1.0.0"))
            res1 = pr.install_plugin(str(src_v1), config_dir=cfg, state_root=st)
            pid = res1["plugin"]["id"]
            v1_sha = res1["plugin"]["tree_sha256"]

            # Fail on the SECOND shutil.move (stage -> target) AFTER live tree was moved to backup
            src_v2 = _write_plugin_dir(base / "src-v2", _make_valid_role_manifest(version="1.1.0"))
            real_move = pr.shutil.move
            calls = {"n": 0}

            def _flaky_move(src, dst):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise OSError("simulated promote failure")
                return real_move(src, dst)

            with mock.patch.object(pr.shutil, "move", side_effect=_flaky_move):
                with self.assertRaises(OSError):
                    pr.install_plugin(str(src_v2), config_dir=cfg, state_root=st)

            # Previous v1.0.0 plugin MUST be restored intact
            v_ok = pr.verify_plugin_on_exec(pid, config_dir=cfg, state_root=st)
            self.assertEqual(v_ok["version"], "1.0.0")
            self.assertEqual(v_ok["tree_sha256"], v1_sha)

            # Empty yanked_versions list MUST fail-closed and revoke all versions
            pr.registry_cache_path(st).parent.mkdir(parents=True, exist_ok=True)
            pr.registry_cache_path(st).write_text(
                json.dumps({
                    "schema_version": 1,
                    "fetched_at": "2026-12-26T12:00:00Z",
                    "plugins": [{"id": pid, "status": "yanked_security", "yanked_versions": [], "yank_reason": "critical"}],
                }),
                encoding="utf-8",
            )
            with self.assertRaises(pr.PluginYankedError):
                pr.verify_plugin_on_exec(pid, config_dir=cfg, state_root=st)

            # update_plugin catches PluginError per plugin instead of crashing mid-batch
            upd = pr.update_plugin(pid, config_dir=cfg, state_root=st)
            self.assertFalse(upd["ok"])
            self.assertEqual(len(upd["errors"]), 1)
            self.assertIn("PLUGIN_YANKED_SECURITY", upd["errors"][0]["error"])

    def test_tampered_lockfile_install_path_escape_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"
            victim = base / "victim-dir"
            victim.mkdir()
            (victim / "keep.txt").write_text("important", encoding="utf-8")

            src = _write_plugin_dir(base / "src", _make_valid_role_manifest())
            pr.install_plugin(str(src), config_dir=cfg, state_root=st)
            pid = "community/alice/sql-reviewer"

            # Tamper lockfile install_path to point outside plugins_dir
            lf = pr.lockfile_path(cfg)
            data = json.loads(lf.read_text(encoding="utf-8"))
            data["plugins"][pid]["install_path"] = str(victim)
            lf.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaises(pr.PluginIntegrityError):
                pr.verify_plugin_on_exec(pid, config_dir=cfg, state_root=st)
            with self.assertRaises(pr.PluginIntegrityError):
                pr.remove_plugin(pid, config_dir=cfg, state_root=st)
            # Victim directory MUST remain untouched
            self.assertTrue((victim / "keep.txt").exists())

    def test_builtins_presets_remove_dangling_warnings_and_purge_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"

            # Builtins present including builtin/ux-ui-reviewer & builtin/grok-cli
            builtins = pr.list_plugins(builtin_only=True, config_dir=cfg, state_root=st)
            ids = {b["id"] for b in builtins}
            self.assertIn("builtin/ux-ui-reviewer", ids)
            self.assertIn("builtin/grok-cli", ids)
            self.assertIn("builtin/pack-spec-review", ids)

            # Minimal preset disables non-minimal built-in roles
            res_min = pr.apply_preset("minimal", config_dir=cfg)
            self.assertIn("builtin/ux-ui-reviewer", res_min["disabled"])
            self.assertNotIn("builtin/researcher", res_min["disabled"])

            # Essentials re-enables all 8 built-in roles
            res_ess = pr.apply_preset("essentials", config_dir=cfg)
            self.assertNotIn("builtin/ux-ui-reviewer", res_ess["disabled"])

            # Builtin cannot be removed
            with self.assertRaises(pr.PluginValidationError):
                pr.remove_plugin("builtin/researcher", config_dir=cfg, state_root=st)

            # Install external, create plugin-data, remove with dangling user_config warnings
            src = _write_plugin_dir(base / "src", _make_valid_role_manifest())
            pr.install_plugin(str(src), config_dir=cfg, state_root=st)
            pid = "community/alice/sql-reviewer"
            pdata = pr.plugin_data_dir(pid, st)
            pdata.mkdir(parents=True, exist_ok=True)
            (pdata / "session.json").write_text("{}", encoding="utf-8")

            ucfg = {
                "role_bindings": {"sql": f"plugin:{pid}"},
                "role_pool": {"review_pool": [pid]},
            }
            rm_keep = pr.remove_plugin(pid, purge_data=False, config_dir=cfg, state_root=st, user_config=ucfg)
            self.assertTrue(rm_keep["ok"])
            self.assertTrue(pdata.exists())
            self.assertEqual(rm_keep["preserved_data_path"], str(pdata))
            self.assertGreaterEqual(len(rm_keep["warnings"]), 2)

            # Re-install and remove with purge_data=True
            pr.install_plugin(str(src), config_dir=cfg, state_root=st)
            rm_purge = pr.remove_plugin(pid, purge_data=True, config_dir=cfg, state_root=st)
            self.assertFalse(pdata.exists())
            self.assertEqual(rm_purge["purged_data_path"], str(pdata))

    def test_offload_cli_plugin_roundtrip_and_uninstaller_purge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"
            src = _write_plugin_dir(base / "my-role", _make_valid_role_manifest())
            env = dict(os.environ)
            env["AGENT_OFFLOAD_CONFIG_DIR"] = str(cfg)
            env["AGENT_OFFLOAD_STATE_ROOT"] = str(st)
            env["PYTHONIOENCODING"] = "utf-8"

            def _run(*cli_args: str) -> subprocess.CompletedProcess:
                return subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "offload.py"), *cli_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    timeout=20,
                )

            # validate
            r_val = _run("plugin", "validate", str(src), "--json")
            self.assertEqual(r_val.returncode, 0, r_val.stderr)
            self.assertTrue(json.loads(r_val.stdout)["ok"])

            # add
            r_add = _run("plugin", "add", str(src), "--json")
            self.assertEqual(r_add.returncode, 0, r_add.stderr)
            self.assertTrue(json.loads(r_add.stdout)["ok"])

            # list --installed --json
            r_list = _run("plugin", "list", "--installed", "--json")
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            listed_ids = [p["id"] for p in json.loads(r_list.stdout)["plugins"]]
            self.assertIn("community/alice/sql-reviewer", listed_ids)

            # search
            r_search = _run("plugin", "search", "ux-ui", "--json")
            self.assertEqual(r_search.returncode, 0, r_search.stderr)
            self.assertIn("builtin/ux-ui-reviewer", [p["id"] for p in json.loads(r_search.stdout)["plugins"]])

            # off / on / dump
            self.assertEqual(_run("plugin", "off", "community/alice/sql-reviewer", "--json").returncode, 0)
            self.assertEqual(_run("plugin", "on", "community/alice/sql-reviewer", "--json").returncode, 0)
            r_dump = _run("plugin", "dump", "--json")
            self.assertEqual(r_dump.returncode, 0, r_dump.stderr)
            dump_obj = json.loads(r_dump.stdout)
            self.assertEqual(dump_obj["preset"], "essentials")
            self.assertIn("plugins-lock.json", dump_obj["lockfile"])

            # Create plugin-data and verify uninstaller.run_uninstall(purge=False vs purge=True)
            pdata = pr.plugin_data_dir("community/alice/sql-reviewer", st)
            pdata.mkdir(parents=True, exist_ok=True)
            (pdata / "cred.json").write_text("{}", encoding="utf-8")

            res_keep = uninstaller.run_uninstall(
                purge=False,
                dry_run=False,
                home_dir=base / "fake-home",
                install_dir=base / "fake-install",
                config_dir=cfg,
                state_dir=st,
            )
            self.assertTrue(pr.lockfile_path(cfg).exists())
            self.assertTrue(pdata.exists())
            self.assertIn(str(cfg), res_keep["preserved_paths"])

            uninstaller.run_uninstall(
                purge=True,
                dry_run=False,
                home_dir=base / "fake-home",
                install_dir=base / "fake-install",
                config_dir=cfg,
                state_dir=st,
            )
            self.assertFalse(cfg.exists())
            self.assertFalse(st.exists())


class TestPluginUpdateEnginePhase1(unittest.TestCase):
    """Phase 1 (#329) tests: yank OR semantics, SemVer anti-downgrade, breaking_blocked, pin, rollback, check."""

    def _make_role_plugin(self, root: pathlib.Path, pid: str, version: str, *, extra_manifest: dict | None = None) -> pathlib.Path:
        pdir = root / f"{pid.replace('/', '_')}-{version}"
        pdir.mkdir(parents=True, exist_ok=True)
        manifest: dict = {
            "schema_version": 1,
            "api_version": "2.0",
            "id": pid,
            "version": version,
            "license": "MIT",
            "kind": "role",
            "subtype": "reviewer",
            "name": {"en": "Sample Role", "zh": "示例角色"},
            "summary": {"en": "Sample role plugin", "zh": "示例角色插件"},
            "provides": ["role.declarative"],
            "capabilities": ["code_read"],
            "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
            "trust_tier": "read",
            "billing_hint": "local-free",
            "trust": {
                "integration_mode": "official-api",
                "quota_isolation": "local",
                "writes_workspace": False,
                "permissions": {"network": [], "env": [], "filesystem": []},
            },
            "transport": {"type": "declarative-role", "entry": "role.md"},
        }
        if extra_manifest:
            manifest.update(extra_manifest)
        (pdir / "ao-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        (pdir / "role.md").write_text(f"---\nname: sample\n---\nRole v{version}\n", encoding="utf-8")
        return pdir

    def _write_cache(self, st: pathlib.Path, plugins: list[dict]) -> None:
        pr.registry_cache_path(st).parent.mkdir(parents=True, exist_ok=True)
        pr.registry_cache_path(st).write_text(
            json.dumps({"schema_version": 1, "fetched_at": "2027-01-02T00:00:00Z", "plugins": plugins}),
            encoding="utf-8",
        )

    def test_yanked_versions_checked_even_when_status_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = pathlib.Path(td) / "state"
            self._write_cache(
                st,
                [
                    {
                        "id": "official/sample",
                        "status": "stable",
                        "version": "0.2.0",
                        "yanked_versions": ["0.1.0"],
                        "yank_reason": "CVE-2027-0001",
                    }
                ],
            )
            self.assertIsNotNone(pr._check_yanked_in_cache("official/sample", "0.1.0", st))
            self.assertIsNone(pr._check_yanked_in_cache("official/sample", "0.2.0", st))

    def test_semver_anti_downgrade_breaking_pin_check_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            st = base / "state"
            pid = "official/sample-role"
            d_010 = self._make_role_plugin(base / "src", pid, "0.1.0")
            d_020 = self._make_role_plugin(base / "src", pid, "0.2.0")
            d_009 = self._make_role_plugin(base / "src", pid, "0.0.9")
            d_030 = self._make_role_plugin(base / "src", pid, "0.3.0")

            sha_010 = pr.compute_tree_sha256(d_010)
            sha_020 = pr.compute_tree_sha256(d_020)
            sha_009 = pr.compute_tree_sha256(d_009)
            sha_030 = pr.compute_tree_sha256(d_030)

            # Seed cache with 0.1.0 and install via registry ID (non-local-dir)
            self._write_cache(
                st,
                [{"id": pid, "status": "stable", "version": "0.1.0", "tree_sha256": sha_010, "local_source": str(d_010)}],
            )
            pr.install_plugin(pid, config_dir=cfg, state_root=st)

            # 1) Downgrade to 0.0.9 is blocked
            self._write_cache(
                st,
                [{"id": pid, "status": "stable", "version": "0.0.9", "tree_sha256": sha_009, "local_source": str(d_009)}],
            )
            r_down = pr.update_plugin(None, config_dir=cfg, state_root=st)
            self.assertEqual(len(r_down["downgrades_blocked"]), 1)
            self.assertEqual(pr.load_lockfile(cfg)["plugins"][pid]["version"], "0.1.0")

            # 2) Prerelease 0.2.0-beta.1 is skipped on stable channel
            self._write_cache(
                st,
                [{"id": pid, "status": "stable", "version": "0.2.0-beta.1", "tree_sha256": sha_020, "local_source": str(d_020)}],
            )
            r_pre = pr.update_plugin(None, config_dir=cfg, state_root=st)
            self.assertTrue(any(s["reason"] == "prerelease_or_invalid_semver" for s in r_pre["skipped"]))

            # 3) Breaking flag blocks auto/safe update, reported by check_plugin_updates
            self._write_cache(
                st,
                [
                    {
                        "id": pid,
                        "status": "stable",
                        "version": "0.2.0",
                        "tree_sha256": sha_020,
                        "local_source": str(d_020),
                        "breaking": True,
                        "breaking_notes": {"en": "Auth changed"},
                    }
                ],
            )
            chk = pr.check_plugin_updates(config_dir=cfg, state_root=st)
            self.assertEqual(chk["updates_available"], 1)
            self.assertEqual(chk["review_required"], 1)
            self.assertTrue(chk["items"][0]["breaking"])
            self.assertIn("1 update(s)", pr.cached_plugin_update_summary_line(config_dir=cfg, state_root=st) or "")

            r_brk = pr.update_plugin(None, config_dir=cfg, state_root=st, allow_breaking=False)
            self.assertEqual(len(r_brk["breaking_blocked"]), 1)
            self.assertEqual(pr.load_lockfile(cfg)["plugins"][pid]["version"], "0.1.0")

            # 4) Explicit expected_tree_sha256 mismatch fails closed; matching + allow_breaking succeeds & creates backup
            r_bad_sha = pr.update_plugin(pid, config_dir=cfg, state_root=st, allow_breaking=True, expected_tree_sha256="0" * 64)
            self.assertFalse(r_bad_sha["ok"])

            r_ok = pr.update_plugin(pid, config_dir=cfg, state_root=st, allow_breaking=True, expected_tree_sha256=sha_020)
            self.assertTrue(r_ok["ok"], r_ok["errors"])
            lock_after = pr.load_lockfile(cfg)["plugins"][pid]
            self.assertEqual(lock_after["version"], "0.2.0")
            self.assertEqual(lock_after["backup_version"], "0.1.0")
            self.assertEqual(lock_after["backup_tree_sha256"], sha_010)

            # 5) Rollback to yanked 0.1.0 is refused fail-closed even when registry status is stable
            self._write_cache(
                st,
                [{"id": pid, "status": "stable", "version": "0.2.0", "yanked_versions": ["0.1.0"], "yank_reason": "bad"}],
            )
            with self.assertRaises(pr.PluginYankedError):
                pr.rollback_plugin(pid, config_dir=cfg, state_root=st)

            # 6) Un-yanked rollback succeeds and auto-pins to prevent infinite auto-update loop
            self._write_cache(
                st,
                [{"id": pid, "status": "stable", "version": "0.3.0", "tree_sha256": sha_030, "local_source": str(d_030)}],
            )
            rb = pr.rollback_plugin(pid, config_dir=cfg, state_root=st)
            self.assertEqual(rb["to_version"], "0.1.0")
            self.assertTrue(rb["pinned"])
            self.assertTrue(pr.load_lockfile(cfg)["plugins"][pid]["pinned"])

            # Batch update now skips pinned plugin!
            r_pin = pr.update_plugin(None, config_dir=cfg, state_root=st)
            self.assertIn(pid, r_pin["pinned_skipped"])
            self.assertEqual(pr.load_lockfile(cfg)["plugins"][pid]["version"], "0.1.0")

            # Unpinning allows safe upgrade to 0.3.0
            pr.pin_plugin(pid, pinned=False, config_dir=cfg)
            r_unpin = pr.update_plugin(None, config_dir=cfg, state_root=st)
            self.assertTrue(r_unpin["ok"], r_unpin["errors"])
            self.assertEqual(pr.load_lockfile(cfg)["plugins"][pid]["version"], "0.3.0")


if __name__ == "__main__":
    unittest.main()
