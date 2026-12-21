#!/usr/bin/env python3
"""Schema, determinism, and fresh-directory smoke tests for #13 multi-registry manifests."""

from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_mcpb  # noqa: E402
import check_release  # noqa: E402

SKILL_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
MCP_NAME_RE = re.compile(r"^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


def _parse_simple_frontmatter(text: str) -> dict[str, object]:
    """Minimal stdlib YAML frontmatter parser for SKILL.md validation."""
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", "SKILL.md must start with YAML frontmatter '---'"
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    assert end_idx is not None, "SKILL.md frontmatter missing closing '---'"
    fm_lines = lines[1:end_idx]

    result: dict[str, object] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, rest = line.split(":", 1)
        key = key.strip()
        val = rest.strip()
        if val in (">-", ">", "|-", "|"):
            buf: list[str] = []
            i += 1
            while i < len(fm_lines) and (fm_lines[i].startswith("  ") or not fm_lines[i].strip()):
                if fm_lines[i].strip():
                    buf.append(fm_lines[i].strip())
                i += 1
            result[key] = " ".join(buf)
        elif not val:
            nested: dict[str, str] = {}
            i += 1
            while i < len(fm_lines) and fm_lines[i].startswith("  "):
                sub = fm_lines[i].strip()
                if ":" in sub:
                    sk, sv = sub.split(":", 1)
                    nested[sk.strip()] = sv.strip().strip('"').strip("'")
                i += 1
            result[key] = nested
        else:
            result[key] = val.strip('"').strip("'")
            i += 1
    return result


class MultiRegistryManifestTests(unittest.TestCase):
    def test_skill_md_agentskills_frontmatter_compliance(self) -> None:
        skill_dir = ROOT / "skills" / "agent-offload"
        skill_md = skill_dir / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        fm = _parse_simple_frontmatter(skill_md.read_text(encoding="utf-8"))

        name = str(fm.get("name") or "")
        self.assertEqual(name, skill_dir.name)
        self.assertRegex(name, SKILL_NAME_RE)
        self.assertLessEqual(len(name), 64)

        desc = str(fm.get("description") or "")
        self.assertTrue(1 <= len(desc) <= 1024, f"SKILL.md description len={len(desc)}")

        compat = str(fm.get("compatibility") or "")
        self.assertTrue(1 <= len(compat) <= 500, f"SKILL.md compatibility len={len(compat)}")
        self.assertEqual(fm.get("license"), "MIT")

        meta = fm.get("metadata")
        self.assertIsInstance(meta, dict)
        assert isinstance(meta, dict)
        self.assertEqual(meta.get("author"), "JazzuLu")
        self.assertEqual(meta.get("version"), check_release.read_plugin_version(ROOT))
        self.assertEqual(meta.get("mcp-name"), "io.github.JazzuLu/agent-offload")

    def test_skill_md_has_no_guardrail_bypass_instructions(self) -> None:
        body = (ROOT / "skills" / "agent-offload" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("--profile bypass", body)
        self.assertNotIn("rm -f ", body)
        self.assertIn("~/.local/share/agent-offload", body)

    def test_claude_code_marketplace_and_plugin_manifests(self) -> None:
        plugin_ver = check_release.read_plugin_version(ROOT)
        market_path = ROOT / ".claude-plugin" / "marketplace.json"
        cc_plugin_path = ROOT / ".claude-plugin" / "plugin.json"
        self.assertTrue(market_path.is_file())
        self.assertTrue(cc_plugin_path.is_file())

        market = json.loads(market_path.read_text(encoding="utf-8"))
        self.assertEqual(market["name"], "jazzulu-agent-offload")
        self.assertEqual(market["owner"]["name"], "JazzuLu")
        self.assertEqual(market["metadata"]["version"], plugin_ver)
        self.assertEqual(len(market["plugins"]), 1)
        entry = market["plugins"][0]
        self.assertEqual(entry["name"], "agent-offload")
        self.assertEqual(entry["source"], "./")
        self.assertEqual(entry["version"], plugin_ver)

        cc = json.loads(cc_plugin_path.read_text(encoding="utf-8"))
        self.assertEqual(cc["name"], "agent-offload")
        self.assertEqual(cc["version"], plugin_ver)
        self.assertEqual(cc["author"]["name"], "JazzuLu")
        # Hooks must use ${CLAUDE_PLUGIN_ROOT} and target existing scripts
        for event in ("PreToolUse", "SubagentStart", "SubagentStop"):
            self.assertIn(event, cc["hooks"])
            cmd = cc["hooks"][event][0]["hooks"][0]["command"]
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/pre_tool_guard.py", cmd)
        self.assertTrue((ROOT / "scripts" / "pre_tool_guard.py").is_file())
        # MCP server must use ${CLAUDE_PLUGIN_ROOT} and target existing mcp_server.py
        mcp_srv = cc["mcpServers"]["agent-offload"]
        self.assertEqual(mcp_srv["command"], "python3")
        self.assertEqual(mcp_srv["args"], ["${CLAUDE_PLUGIN_ROOT}/scripts/mcp_server.py"])
        self.assertTrue((ROOT / "scripts" / "mcp_server.py").is_file())

    def test_official_mcp_registry_server_json_schema_and_sha256(self) -> None:
        plugin_ver = check_release.read_plugin_version(ROOT)
        server_path = ROOT / "server.json"
        self.assertTrue(server_path.is_file())
        data = json.loads(server_path.read_text(encoding="utf-8"))

        self.assertEqual(data["$schema"], build_mcpb.MCP_SCHEMA_URL)
        self.assertEqual(data["name"], "io.github.JazzuLu/agent-offload")
        self.assertRegex(data["name"], MCP_NAME_RE)
        self.assertEqual(data["version"], plugin_ver)
        self.assertTrue(1 <= len(data["description"]) <= 100, f"desc len={len(data['description'])}")
        self.assertEqual(data["repository"]["source"], "github")
        self.assertEqual(data["repository"]["url"], "https://github.com/JazzuLu/agent-offload")
        self.assertEqual(data["repository"]["id"], "1490774159")

        pkgs = data["packages"]
        self.assertEqual(len(pkgs), 1)
        pkg = pkgs[0]
        self.assertEqual(pkg["registryType"], "mcpb")
        self.assertNotIn("registryBaseUrl", pkg)
        self.assertEqual(pkg["version"], plugin_ver)
        self.assertEqual(
            pkg["identifier"],
            f"https://github.com/JazzuLu/agent-offload/releases/download/v{plugin_ver}/agent-offload-v{plugin_ver}.mcpb",
        )
        self.assertIn("mcp", pkg["identifier"])
        self.assertRegex(pkg["fileSha256"], SHA256_RE)
        self.assertEqual(pkg["transport"], {"type": "stdio"})

        # Structural & version sync check (exact live SHA-256 enforced on release --tag)
        info = check_release.verify_release(root=ROOT)
        self.assertEqual(info["version"], plugin_ver)

    def test_mcpb_build_is_deterministic_and_boots_in_fresh_directory(self) -> None:
        zip_a, sha_a, count_a = build_mcpb.build_mcpb_bytes(ROOT)
        zip_b, sha_b, count_b = build_mcpb.build_mcpb_bytes(ROOT)
        self.assertEqual(zip_a, zip_b)
        self.assertEqual(sha_a, sha_b)
        self.assertEqual(count_a, count_b)
        self.assertEqual(hashlib.sha256(zip_a).hexdigest(), sha_a)

        with zipfile.ZipFile(io.BytesIO(zip_a), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("scripts/mcp_server.py", names)
            self.assertIn("plugin.json", names)
            self.assertIn("agents.json", names)
            self.assertIn("scenes/research.md", names)
            self.assertIn("scripts/pi_guard_ext.ts", names)
            # Must use ZIP_STORED on every entry (immune to cross-OS zlib variance)
            for info in zf.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED, f"{info.filename} must use ZIP_STORED")
            # Must NOT include server.json, installers, tests, docs, or build/release dev scripts
            self.assertNotIn("server.json", names)
            self.assertNotIn("scripts/install.sh", names)
            self.assertNotIn("scripts/install.ps1", names)
            self.assertNotIn("scripts/build_mcpb.py", names)
            self.assertNotIn("scripts/sync_docs_ssot.py", names)
            self.assertNotIn("scripts/check_release.py", names)
            self.assertFalse(
                any(n.startswith("tests/") or n.startswith("docs/") or n.startswith("website/") for n in names)
            )

            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["manifest_version"], "0.3")
            self.assertEqual(manifest["name"], "agent-offload")
            self.assertEqual(manifest["version"], check_release.read_plugin_version(ROOT))
            self.assertEqual(manifest["server"]["type"], "python")
            self.assertEqual(manifest["server"]["entry_point"], "scripts/mcp_server.py")
            self.assertEqual(
                manifest["server"]["mcp_config"]["platform_overrides"]["win32"]["command"],
                "python",
            )

        # Fresh-directory smoke test: unpack .mcpb into an isolated directory and boot MCP stdio
        with tempfile.TemporaryDirectory() as tmp:
            unpack_dir = pathlib.Path(tmp) / "unpacked"
            state_dir = pathlib.Path(tmp) / "state"
            unpack_dir.mkdir()
            state_dir.mkdir()
            with zipfile.ZipFile(io.BytesIO(zip_a), "r") as zf:
                zf.extractall(unpack_dir)

            entry = unpack_dir / "scripts" / "mcp_server.py"
            self.assertTrue(entry.is_file())
            reqs = (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "mcpb-smoke", "version": "1.0"},
                        },
                    }
                )
                + "\n"
                + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                + "\n"
            )
            env = dict(os.environ)
            env["AGENT_OFFLOAD_STATE_DIR"] = str(state_dir)
            env["AGENT_OFFLOAD_UPDATE_CHECK"] = "0"
            proc = subprocess.run(
                [sys.executable, str(entry)],
                input=reqs,
                text=True,
                capture_output=True,
                cwd=str(unpack_dir),
                env=env,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"mcp_server stderr: {proc.stderr}")
            lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), 2, f"unexpected responses: {proc.stdout}")
            self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "agent-offload")
            self.assertEqual(lines[0]["result"]["serverInfo"]["version"], check_release.read_plugin_version(ROOT))
            tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
            self.assertEqual(tool_names, ["offload", "offload_batch", "offload_job"])

    def test_release_gate_catches_stale_server_json_sha256_on_tag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "scripts").mkdir()
            (root / "plugin.json").write_text(json.dumps({"version": "1.9.0"}), encoding="utf-8")
            (root / "scripts" / "mcp_server.py").write_text(
                'SERVER_INFO = {"name": "agent-offload", "version": "1.9.0"}\n',
                encoding="utf-8",
            )
            (root / "CHANGELOG.md").write_text("## [1.9.0]\n### Added\n- dist\n", encoding="utf-8")
            bad_server = build_mcpb.build_server_json("1.9.0", "0" * 64)
            (root / "server.json").write_text(json.dumps(bad_server), encoding="utf-8")

            # Without --tag (and with GitHub tag env cleared), structural check passes
            with mock.patch.dict(os.environ, {"GITHUB_REF_TYPE": "", "GITHUB_REF_NAME": ""}):
                info = check_release.verify_release(root=root)
                self.assertEqual(info["version"], "1.9.0")

            # With GITHUB_REF_TYPE=tag (as in release.yml), stale fileSha256 is caught fail-closed
            with mock.patch.dict(os.environ, {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "v1.9.0"}):
                with self.assertRaisesRegex(ValueError, "fileSha256"):
                    check_release.verify_release(root=root)

            # With explicit --tag, exact MCPB SHA-256 mismatch is caught fail-closed
            with self.assertRaisesRegex(ValueError, "fileSha256"):
                check_release.verify_release(tag="v1.9.0", root=root)

            # Syncing fixes it
            build_mcpb.sync_server_json(root)
            info2 = check_release.verify_release(tag="v1.9.0", root=root)
            self.assertEqual(info2["tag"], "v1.9.0")

    def test_root_plugin_is_cli_first_with_mcp_template_and_doctor_ok(self) -> None:
        """Issue #142: root checkout must stay CLI-First (no root mcp_config.json),
        while docs/templates/mcp_config.json and doctor MCP boot self-test remain working."""
        import doctor

        # Regression gate: root mcp_config.json must NOT exist (prevents per-session idle MCP spawns)
        self.assertFalse(
            (ROOT / "mcp_config.json").exists(),
            "Root mcp_config.json must stay moved to docs/templates/mcp_config.json so default plugin install is CLI-First",
        )

        # Reference template must exist, parse cleanly, and boot scripts/mcp_server.py
        tmpl_path = ROOT / "docs" / "templates" / "mcp_config.json"
        self.assertTrue(tmpl_path.is_file(), "docs/templates/mcp_config.json reference template must exist")
        tmpl = json.loads(tmpl_path.read_text(encoding="utf-8"))
        srv = tmpl["mcpServers"]["agent-offload"]
        self.assertEqual(srv["command"], "python3")
        self.assertGreaterEqual(len(srv["args"]), 2)
        self.assertEqual(srv["args"][0], "-c")
        self.assertIn("~/.local/share/agent-offload/scripts/mcp_server.py", srv["args"][1])

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = pathlib.Path(tmp) / "state"
            state_dir.mkdir()
            reqs = (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "template-smoke", "version": "1.0"},
                        },
                    }
                )
                + "\n"
                + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                + "\n"
            )
            env = dict(os.environ)
            env["AGENT_OFFLOAD_STATE_DIR"] = str(state_dir)
            env["AGENT_OFFLOAD_UPDATE_CHECK"] = "0"
            env["AGENT_OFFLOAD_MCP_SCRIPT"] = str(ROOT / "scripts" / "mcp_server.py")
            # Boot from an unrelated working directory to test real host launch via template locator
            proc = subprocess.run(
                [sys.executable, *srv["args"]],
                input=reqs,
                text=True,
                capture_output=True,
                cwd=str(tmp),
                env=env,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"template launcher stderr: {proc.stderr}")
            lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), 2, f"unexpected responses: {proc.stdout}")
            self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "agent-offload")
            self.assertEqual([t["name"] for t in lines[1]["result"]["tools"]], ["offload", "offload_batch", "offload_job"])

            # doctor MCP boot self-test still passes directly without root mcp_config.json
            with mock.patch.dict(
                os.environ,
                {"AGENT_OFFLOAD_STATE_DIR": str(state_dir), "AGENT_OFFLOAD_UPDATE_CHECK": "0"},
            ):
                doc_res = doctor.check_mcp_boot_self_test()
            self.assertEqual(doc_res["status"], "PASS", f"doctor MCP boot self-test failed: {doc_res}")


if __name__ == "__main__":
    unittest.main()
