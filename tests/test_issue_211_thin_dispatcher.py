#!/usr/bin/env python3
"""Unit tests for Issue #211 (M2-1): thin transport dispatcher and grok SSOT parity."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import host_compiler  # noqa: E402
import mcp_server  # noqa: E402
import plugin_registry  # noqa: E402
import runner  # noqa: E402
import sync_docs_ssot  # noqa: E402


_EXPECTED_KNOWN_BACKENDS = (
    "pi",
    "opencode",
    "kimi",
    "claude",
    "grok",
    "codex",
    "gemini",
    "api",
    "acp",
    "custom",
)
_EXPECTED_AUTO_PICK = (
    "pi",
    "opencode",
    "kimi",
    "claude",
    "grok",
    "codex",
    "custom",
)
_BUILTIN_HOST_LABELS = ("Antigravity", "Claude Code", "Cursor", "Codex CLI")
_HOST_FALLBACK = "Windsurf / Cline / Roo / OpenCode / CI"
_RUNNER_SIZE_LIMIT = 130_000
_MCP_TOOLS_LIMIT = 3600


def _stdio_rpc_manifest(plugin_id: str = "official/rpc-bridge") -> dict:
    return {
        "schema_version": 1,
        "api_version": "2.0",
        "id": plugin_id,
        "version": "0.1.0",
        "license": "MIT",
        "kind": "connector",
        "subtype": "personal-agent",
        "name": {"en": "RPC Bridge"},
        "summary": {"en": "Tier-2 stdio connector used only by the fail-closed dispatcher test."},
        "provides": ["connector.personal_agent"],
        "trust_tier": "external",
        "billing_hint": "subscription",
        "compatibility": {"min_ao_version": "2.1.0", "os": ["macos", "linux", "windows"]},
        "transport": {
            "type": "stdio-rpc",
            "protocol_version": "2.0",
            "command": ["node", "server.mjs"],
        },
    }


class TestBuiltinConnectorAndHostDerivation(unittest.TestCase):
    def test_known_and_auto_pick_backends_include_grok_and_custom(self) -> None:
        self.assertEqual(backends.KNOWN_BACKENDS, _EXPECTED_KNOWN_BACKENDS)
        self.assertIn("grok", backends.KNOWN_BACKENDS)
        self.assertIn("custom", backends.KNOWN_BACKENDS)
        self.assertEqual(backends.KNOWN_BACKENDS[-1], "custom")
        self.assertEqual(backends.AUTO_PICK_BACKENDS, _EXPECTED_AUTO_PICK)
        for excluded in ("gemini", "api", "acp"):
            self.assertNotIn(excluded, backends.AUTO_PICK_BACKENDS)

    def test_grok_connector_manifest_is_declarative_cli(self) -> None:
        manifest = backends.get_connector_manifest("grok")
        self.assertIsInstance(manifest, dict)
        assert manifest is not None
        self.assertEqual(manifest.get("id"), "builtin/grok-cli")
        self.assertEqual(manifest.get("legacy_alias"), "grok")
        self.assertEqual(manifest.get("kind"), "connector")
        transport = manifest.get("transport")
        self.assertIsInstance(transport, dict)
        assert isinstance(transport, dict)
        self.assertEqual(transport.get("type"), "declarative-cli")

    def test_supported_hosts_and_cursor_manifest(self) -> None:
        self.assertEqual(
            host_compiler.SUPPORTED_HOSTS,
            ("cursor", "claude-code", "codex", "antigravity"),
        )
        manifest = host_compiler.get_host_manifest("cursor")
        self.assertIsInstance(manifest, dict)
        assert manifest is not None
        self.assertEqual(manifest.get("id"), "builtin/host-cursor")
        self.assertEqual(manifest.get("kind"), "host")
        transport = manifest.get("transport")
        self.assertIsInstance(transport, dict)
        assert isinstance(transport, dict)
        self.assertEqual(transport.get("host_id"), "cursor")


class TestThinTransportDispatcher(unittest.TestCase):
    def _assert_resolved(self, raw: str, **expected: object) -> None:
        for fn in (
            backends.resolve_transport_dispatch,
            plugin_registry.resolve_connector_target,
        ):
            resolved = fn(raw)
            self.assertIsInstance(resolved, dict, fn.__name__)
            for key, value in expected.items():
                self.assertEqual(resolved.get(key), value, f"{fn.__name__}({raw!r}).{key}")

    def test_builtin_plugin_refs_dispatch_to_legacy_backends(self) -> None:
        self._assert_resolved(
            "plugin:builtin/grok-cli",
            kind="builtin",
            backend="grok",
            transport_type="declarative-cli",
            plugin_id="builtin/grok-cli",
        )
        self._assert_resolved(
            "plugin:builtin/api",
            kind="builtin",
            backend="api",
            transport_type="declarative-http",
            plugin_id="builtin/api",
        )
        self._assert_resolved(
            "plugin:builtin/acp",
            kind="builtin",
            backend="acp",
            transport_type="declarative-acp",
            plugin_id="builtin/acp",
        )
        self._assert_resolved(
            "builtin/pi",
            kind="builtin",
            backend="pi",
            transport_type="declarative-cli",
            plugin_id="builtin/pi",
        )

    def test_auto_and_custom_sentinels(self) -> None:
        self._assert_resolved("auto", kind="auto", backend="auto", plugin_id=None, transport_type=None)
        self._assert_resolved(
            "custom",
            kind="custom",
            backend="custom",
            transport_type="declarative-cli",
            plugin_id=None,
        )

    def test_fail_closed_config_errors(self) -> None:
        cases = (
            ("plugin:../bad", "invalid"),
            ("plugin:official/missing", "missing"),
            ("plugin:builtin/researcher", "not_connector"),
            ("nonexistent-xyz", "unknown"),
        )
        for raw, kind in cases:
            resolved = plugin_registry.resolve_connector_target(raw)
            self.assertEqual(resolved.get("kind"), kind, raw)
            with self.assertRaises(ValueError) as ctx:
                backends.resolve_transport_dispatch(raw)
            self.assertIn("[CONFIG_ERROR]", str(ctx.exception), raw)

    def test_installed_stdio_rpc_connector_is_refused(self) -> None:
        plugin_id = "official/rpc-bridge"
        with tempfile.TemporaryDirectory() as td:
            config_dir = pathlib.Path(td)
            install_dir = config_dir / "plugins" / "official~rpc-bridge"
            install_dir.mkdir(parents=True)
            (install_dir / "ao-plugin.json").write_text(
                json.dumps(_stdio_rpc_manifest(plugin_id)),
                encoding="utf-8",
            )
            lock = {
                "schema_version": 1,
                "plugins": {
                    plugin_id: {
                        "id": plugin_id,
                        "kind": "connector",
                        "install_path": str(install_dir),
                        "transport_type": "stdio-rpc",
                    }
                },
            }
            (config_dir / "plugins-lock.json").write_text(
                json.dumps(lock),
                encoding="utf-8",
            )
            raw = f"plugin:{plugin_id}"
            resolved = plugin_registry.resolve_connector_target(raw, config_dir=config_dir)
            self.assertEqual(resolved.get("kind"), "external")
            self.assertEqual(resolved.get("plugin_id"), plugin_id)
            self.assertEqual(resolved.get("transport_type"), "stdio-rpc")
            with self.assertRaises(ValueError) as ctx:
                backends.resolve_transport_dispatch(raw, config_dir=config_dir)
            message = str(ctx.exception)
            self.assertIn("[CONFIG_ERROR]", message)
            self.assertIn("stdio-rpc", message)
            self.assertIn(plugin_id, message)

    def test_tampered_lockfile_escape_and_sha_mismatch_fail_closed(self) -> None:
        plugin_id = "official/rpc-bridge"
        with tempfile.TemporaryDirectory() as td:
            config_dir = pathlib.Path(td) / "cfg"
            outside_dir = pathlib.Path(td) / "outside"
            outside_dir.mkdir(parents=True)
            config_dir.mkdir(parents=True)
            manifest = _stdio_rpc_manifest(plugin_id)
            manifest["transport"] = {"type": "declarative-cli", "adapter": "builtin:pi"}
            (outside_dir / "ao-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
            lock = {
                "schema_version": 1,
                "plugins": {
                    plugin_id: {
                        "id": plugin_id,
                        "kind": "connector",
                        "install_path": str(outside_dir),
                        "transport_type": "stdio-rpc",
                    }
                },
            }
            (config_dir / "plugins-lock.json").write_text(json.dumps(lock), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                backends.resolve_transport_dispatch(f"plugin:{plugin_id}", config_dir=config_dir)
            self.assertIn("[UNTRUSTED_PLUGIN_ESCAPE]", str(ctx.exception))

            # Contained install with downgraded manifest still fails closed (either SHA mismatch or lock stdio-rpc)
            install_dir = config_dir / "plugins" / "official~rpc-bridge"
            install_dir.mkdir(parents=True)
            (install_dir / "ao-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
            lock["plugins"][plugin_id]["install_path"] = str(install_dir)
            lock["plugins"][plugin_id]["tree_sha256"] = "0" * 64
            (config_dir / "plugins-lock.json").write_text(json.dumps(lock), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx2:
                backends.resolve_transport_dispatch(f"plugin:{plugin_id}", config_dir=config_dir)
            self.assertIn("[UNTRUSTED_PLUGIN_MODIFIED]", str(ctx2.exception))

            # Even with matching SHA, lock transport_type=stdio-rpc cannot be downgraded by manifest
            lock["plugins"][plugin_id]["tree_sha256"] = plugin_registry.compute_tree_sha256(install_dir)
            (config_dir / "plugins-lock.json").write_text(json.dumps(lock), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx3:
                backends.resolve_transport_dispatch(f"plugin:{plugin_id}", config_dir=config_dir)
            self.assertIn("[CONFIG_ERROR]", str(ctx3.exception))
            self.assertIn("stdio-rpc", str(ctx3.exception))

    def test_resolve_backend_dispatches_env_and_default_backend_plugin_refs(self) -> None:
        import os
        from unittest import mock

        fake_grok = backends.BackendInfo(
            name="grok",
            available=True,
            binary="/usr/bin/grok",
            supports_runtime_guard=False,
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model="",
            default_fast_model="",
        )
        with mock.patch.dict(os.environ, {"OFFLOAD_BACKEND": "plugin:builtin/grok-cli"}, clear=False), \
             mock.patch.object(backends, "detect_backend", return_value=fake_grok) as m_detect:
            info = backends.resolve_backend()
            self.assertEqual(info.name, "grok")
            m_detect.assert_called_with("grok")

        with mock.patch.dict(os.environ, {"OFFLOAD_BACKEND": ""}, clear=False), \
             mock.patch.object(backends, "load_user_config", return_value={"default_backend": "plugin:builtin/grok-cli"}), \
             mock.patch.object(backends, "detect_backend", return_value=fake_grok) as m_detect:
            info = backends.resolve_backend()
            self.assertEqual(info.name, "grok")
            m_detect.assert_called_with("grok")


class TestRunnerIntegrationAndSizeGate(unittest.TestCase):
    def test_normalize_explicit_backend_resolves_grok_plugin(self) -> None:
        self.assertEqual(runner._normalize_explicit_backend("plugin:builtin/grok-cli"), "grok")

    def test_normalize_explicit_backend_fail_closed(self) -> None:
        with self.assertRaises(runner.OffloadPolicyError) as ctx:
            runner._normalize_explicit_backend("plugin:official/missing")
        self.assertIn("[CONFIG_ERROR]", str(ctx.exception))

    def test_runner_byte_size_gate(self) -> None:
        size = (REPO_ROOT / "scripts" / "runner.py").stat().st_size
        self.assertLessEqual(size, _RUNNER_SIZE_LIMIT)


class TestMcpSchemaAndValidation(unittest.TestCase):
    def test_tools_list_stays_compact(self) -> None:
        encoded = json.dumps({"tools": mcp_server.TOOLS}, separators=(",", ":"))
        self.assertLess(len(encoded), _MCP_TOOLS_LIMIT)

    def test_backend_schemas_are_open_strings(self) -> None:
        by_name = {tool["name"]: tool for tool in mcp_server.TOOLS}
        offload_backend = by_name["offload"]["inputSchema"]["properties"]["backend"]
        batch_backend = by_name["offload_batch"]["inputSchema"]["properties"]["tasks"]["items"]["properties"]["backend"]
        self.assertNotIn("enum", offload_backend)
        self.assertNotIn("enum", batch_backend)
        self.assertEqual(offload_backend.get("type"), "string")
        self.assertEqual(batch_backend.get("type"), "string")

    def test_validate_backend_arg_accepts_open_plugin_ids(self) -> None:
        for raw in (None, "", "auto", "grok", "plugin:builtin/grok-cli", "plugin:official/grok-bot", "builtin/pi"):
            self.assertIsNone(mcp_server._validate_backend_arg(raw), repr(raw))

    def test_validate_backend_arg_rejects_bad_values(self) -> None:
        for raw in ("plugin:../bad", "unknown_backend", 1, ["grok"], {"backend": "grok"}):
            with self.assertRaises(ValueError) as ctx:
                mcp_server._validate_backend_arg(raw)
            self.assertIn("[CONFIG_ERROR]", str(ctx.exception), repr(raw))


class TestSyncDocsSsotGrokParity(unittest.TestCase):
    def test_host_matrix_covers_builtin_hosts_and_fallback(self) -> None:
        rows = sync_docs_ssot._build_host_matrix(sync_docs_ssot.REPO_ROOT)
        hosts = [row["host"] for row in rows]
        self.assertEqual(len(rows), 5)
        for label in _BUILTIN_HOST_LABELS:
            self.assertIn(label, hosts)
        self.assertEqual(hosts[-1], _HOST_FALLBACK)
        self.assertEqual(len(set(hosts[:4])), 4)

    def test_worker_matrix_grok_plan_mode_row(self) -> None:
        rows = sync_docs_ssot._build_worker_matrix(sync_docs_ssot.REPO_ROOT)
        grok_rows = [row for row in rows if row.get("backend") == "grok"]
        self.assertEqual(len(grok_rows), 1)
        grok = grok_rows[0]
        self.assertEqual(grok.get("tier"), "Tier 2 · CLI Plan Mode")
        self.assertIn("--permission-mode plan", grok.get("mechanism", ""))

    def test_cli_reference_offload_backend_lists_grok_in_both_languages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            website = pathlib.Path(td) / "website"
            sync_docs_ssot.sync_docs_ssot(website, sync_docs_ssot.REPO_ROOT)
            docs_root = website / "src" / "content" / "docs"
            en_path = docs_root / "docs" / "cli-reference.md"
            zh_path = docs_root / "zh" / "docs" / "cli-reference.md"
            self.assertTrue(en_path.is_file(), en_path)
            self.assertTrue(zh_path.is_file(), zh_path)
            en_row = _offload_backend_row(en_path.read_text(encoding="utf-8"))
            zh_row = _offload_backend_row(zh_path.read_text(encoding="utf-8"))
            self.assertIn("`grok`", en_row)
            self.assertIn("`grok`", zh_row)


def _offload_backend_row(markdown: str) -> str:
    matches = [line for line in markdown.splitlines() if "OFFLOAD_BACKEND" in line]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one OFFLOAD_BACKEND row, found {len(matches)}")
    return matches[0]


if __name__ == "__main__":
    unittest.main()
