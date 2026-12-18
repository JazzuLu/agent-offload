"""Unit tests for release version & changelog consistency gate."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_release  # noqa: E402


class TestReleaseGate(unittest.TestCase):
    def test_repo_passes_release_check_and_extracts_notes(self) -> None:
        info = check_release.verify_release()
        self.assertEqual(info["version"], check_release.read_plugin_version())
        notes = check_release.extract_changelog_section(info["version"])
        self.assertIsNotNone(notes)
        assert notes is not None
        self.assertTrue(
            any(sec in notes for sec in ("### Added", "### Changed", "### Fixed", "### Security", "### Removed")),
            f"Expected Keep-a-Changelog section heading in release notes, got: {notes[:200]!r}",
        )

    def test_mismatched_version_or_tag_or_missing_changelog_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "scripts").mkdir()
            (root / "plugin.json").write_text(json.dumps({"version": "2.0.0"}), encoding="utf-8")
            (root / "scripts" / "mcp_server.py").write_text(
                'SERVER_INFO = {"name": "agent-offload", "version": "1.9.0"}\n',
                encoding="utf-8",
            )
            (root / "CHANGELOG.md").write_text("## [2.0.0]\n- ok\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Version mismatch"):
                check_release.verify_release(root=root)

            (root / "scripts" / "mcp_server.py").write_text(
                'SERVER_INFO = {"name": "agent-offload", "version": "2.0.0"}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Tag mismatch"):
                check_release.verify_release(tag="v1.9.9", root=root)

            info = check_release.verify_release(tag="v2.0.0", root=root)
            self.assertEqual(info["tag"], "v2.0.0")

            (root / "CHANGELOG.md").write_text("## [1.0.0]\n- old\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing"):
                check_release.verify_release(root=root)

    def test_prerelease_changelog_header_does_not_satisfy_stable_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "scripts").mkdir()
            (root / "plugin.json").write_text(json.dumps({"version": "1.4.2"}), encoding="utf-8")
            (root / "scripts" / "mcp_server.py").write_text(
                'SERVER_INFO = {"name": "agent-offload", "version": "1.4.2"}\n',
                encoding="utf-8",
            )
            (root / "CHANGELOG.md").write_text("## [1.4.2-rc.1]\n- rc only\n", encoding="utf-8")
            self.assertIsNone(check_release.extract_changelog_section("1.4.2", root=root))
            with self.assertRaisesRegex(ValueError, "missing"):
                check_release.verify_release(root=root)
            self.assertIn("rc only", check_release.extract_changelog_section("1.4.2-rc.1", root=root) or "")

    def test_docs_sync_gate_catches_stale_readme_badge_and_removed_mcp_tools(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "scripts").mkdir()
            (root / "skills" / "agent-offload").mkdir(parents=True)
            (root / "plugin.json").write_text(json.dumps({"version": "1.6.0"}), encoding="utf-8")
            (root / "scripts" / "mcp_server.py").write_text(
                'SERVER_INFO = {"name": "agent-offload", "version": "1.6.0"}\n'
                'TOOLS = [\n  {"name": "offload"},\n  {"name": "offload_batch"},\n  {"name": "offload_job"},\n]\n'
                '_STDOUT_LOCK = None\n',
                encoding="utf-8",
            )
            (root / "CHANGELOG.md").write_text("## [1.6.0]\n### Added\n- slim MCP\n", encoding="utf-8")
            (root / "README.md").write_text("badge release-v1.5.2\n`offload` `offload_batch` `offload_job`\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "out of date"):
                check_release.verify_release(root=root)

            # Stale removed MCP tool in README fails unless on a migration note line
            (root / "README.md").write_text("badge release-v1.6.0\n`offload` `offload_batch` `offload_job` `offload_run`\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "removed MCP tool"):
                check_release.verify_release(root=root)

            # Valid README + stale SKILL.md fails
            (root / "README.md").write_text("badge release-v1.6.0\n`offload` `offload_batch` `offload_job`\n", encoding="utf-8")
            (root / "skills" / "agent-offload" / "SKILL.md").write_text("playbook v1.5\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SKILL.md is out of date"):
                check_release.verify_release(root=root)

            (root / "skills" / "agent-offload" / "SKILL.md").write_text("playbook v1.6\n", encoding="utf-8")
            info = check_release.verify_release(tag="v1.6.0", root=root)
            self.assertEqual(info["version"], "1.6.0")

    def test_docs_sync_gate_catches_inline_version_roadmap_range_dashboard_and_ui_badge_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "scripts").mkdir()
            (root / "docs" / "assets").mkdir(parents=True)
            (root / "docs" / "assets" / "dashboard.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (root / "plugin.json").write_text(json.dumps({"version": "1.11.0"}), encoding="utf-8")
            (root / "scripts" / "mcp_server.py").write_text(
                'SERVER_INFO = {"name": "agent-offload", "version": "1.11.0"}\n',
                encoding="utf-8",
            )
            (root / "CHANGELOG.md").write_text("## [1.11.0]\n### Added\n- ok\n", encoding="utf-8")

            # 1. Stale inline current version in README.zh-CN.md fails
            (root / "README.zh-CN.md").write_text("badge release-v1.11.0\n当前版本 **v1.9.2**。\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "stale inline current version"):
                check_release.verify_release(root=root)

            # 2. Stale shipped roadmap upper bound fails
            (root / "README.zh-CN.md").write_text(
                "badge release-v1.11.0\n当前版本 **v1.11.0**。\n已交付 `v1.3`–`v1.9.0`\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "stale shipped roadmap upper bound"):
                check_release.verify_release(root=root)

            # 3. Stale versioned dashboard screenshot path fails
            (root / "README.zh-CN.md").write_text(
                "badge release-v1.11.0\n当前版本 **v1.11.0**。\n![ui](docs/assets/dashboard-v14.png)\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "stale versioned dashboard screenshot"):
                check_release.verify_release(root=root)

            # 4. Missing referenced asset fails
            (root / "README.zh-CN.md").write_text(
                "badge release-v1.11.0\n当前版本 **v1.11.0**。\n![ui](docs/assets/missing.png)\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "missing image asset"):
                check_release.verify_release(root=root)

            # 5. Hardcoded UI badge fails
            (root / "README.zh-CN.md").write_text(
                "badge release-v1.11.0\n当前版本 **v1.11.0**。\n![ui](docs/assets/dashboard.png)\n",
                encoding="utf-8",
            )
            (root / "scripts" / "ui.py").write_text('I18N = {"en": {"app.badge": "v1.4 · local-only"}}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hardcodes a static version"):
                check_release.verify_release(root=root)

            # 6. Dynamic UI badge + synced README passes
            (root / "scripts" / "ui.py").write_text('I18N = {"en": {"app.badge": f"v{VER} · local-only"}}\n', encoding="utf-8")
            info = check_release.verify_release(tag="v1.11.0", root=root)
            self.assertEqual(info["version"], "1.11.0")


if __name__ == "__main__":
    unittest.main()
