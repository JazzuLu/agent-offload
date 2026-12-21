#!/usr/bin/env python3
"""Unit tests for safe one-click uninstaller (#115)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import host_compiler  # noqa: E402
import uninstaller  # noqa: E402


class OneClickUninstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.cfg_dir = self.home / ".config" / "agent-offload"
        self.state_dir = self.home / ".local" / "state" / "agent-offload"
        self.cfg_dir.mkdir(parents=True)
        self.state_dir.mkdir(parents=True)
        (self.cfg_dir / "config.json").write_text('{"default_backend": "pi"}\n', encoding="utf-8")
        (self.state_dir / "audit.jsonl").write_text('{"scene": "research"}\n', encoding="utf-8")
        self.manifest = self.cfg_dir / "native_agents.json"
        self.policy = self.cfg_dir / "guard_policy.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed_multi_host_install(self) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        # Cursor: user hook + AO hook + MCP server (user + AO) + compiled native agents
        cursor_hooks = self.home / ".cursor" / "hooks.json"
        cursor_hooks.parent.mkdir(parents=True, exist_ok=True)
        cursor_hooks.write_text(
            json.dumps(
                {
                    "version": 1,
                    "hooks": {
                        "preToolUse": [
                            {"matcher": "MCP", "command": "echo keep-user-hook"},
                        ]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        host_compiler.init_host(
            "cursor",
            mode="native",
            home_dir=self.home,
            manifest_path=self.manifest,
            policy_path=self.policy,
            plugin_root=ROOT,
        )
        cursor_mcp = self.home / ".cursor" / "mcp.json"
        cursor_mcp.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "keep-other": {"command": "npx", "args": ["other-mcp"]},
                        "agent-offload": {"command": "python3", "args": ["/tmp/mcp_server.py"]},
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # Claude Code: nested hooks structure with both user and AO hook
        claude_settings = self.home / ".claude" / "settings.json"
        claude_settings.parent.mkdir(parents=True, exist_ok=True)
        claude_settings.write_text(
            json.dumps(
                {
                    "theme": "dark",
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Read|Edit",
                                "hooks": [
                                    {"type": "command", "command": "echo user-claude-hook"},
                                    {"type": "command", "command": "python3 /opt/agent-offload/scripts/pre_tool_guard.py"},
                                ],
                            }
                        ]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # Antigravity plugin symlink & user-level opt-in mcp_config.json (both paths)
        ag_plugin = self.home / ".gemini" / "config" / "plugins" / "agent-offload"
        ag_plugin.parent.mkdir(parents=True, exist_ok=True)
        for ag_mcp_path in (
            self.home / ".gemini" / "antigravity" / "mcp_config.json",
            self.home / ".gemini" / "config" / "mcp_config.json",
        ):
            ag_mcp_path.parent.mkdir(parents=True, exist_ok=True)
            ag_mcp_path.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "keep-ag": {"command": "npx", "args": ["keep-ag"]},
                            "agent-offload": {"command": "python3", "args": ["/tmp/mcp_server.py"]},
                        }
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        dummy_target = self.base / "dummy-src"
        dummy_target.mkdir()
        (dummy_target / "marker.txt").write_text("keep", encoding="utf-8")
        try:
            ag_plugin.symlink_to(dummy_target, target_is_directory=True)
        except OSError:
            ag_plugin.mkdir()

        # Managed install dir (plain copy, non-git)
        managed_dir = self.home / ".local" / "share" / "agent-offload"
        managed_dir.mkdir(parents=True)
        (managed_dir / "plugin.json").write_text('{"version": "1.9.3"}\n', encoding="utf-8")

        return cursor_hooks, claude_settings, managed_dir

    def test_dry_run_makes_zero_disk_changes_and_uninstall_is_surgical(self) -> None:
        cursor_hooks, claude_settings, managed_dir = self._seed_multi_host_install()
        before_cursor = cursor_hooks.read_text(encoding="utf-8")
        before_claude = claude_settings.read_text(encoding="utf-8")

        # 1) Dry run must NOT touch disk
        dry = uninstaller.run_uninstall(
            dry_run=True,
            home_dir=self.home,
            install_dir=managed_dir,
            config_dir=self.cfg_dir,
            state_dir=self.state_dir,
            manifest_path=self.manifest,
            policy_path=self.policy,
        )
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])
        self.assertGreater(len(dry["actions"]), 0)
        self.assertEqual(cursor_hooks.read_text(encoding="utf-8"), before_cursor)
        self.assertEqual(claude_settings.read_text(encoding="utf-8"), before_claude)
        self.assertTrue((self.home / ".cursor" / "agents" / "ao-research.md").is_file())
        self.assertTrue(managed_dir.is_dir())
        self.assertEqual(len(dry["preserved_paths"]), 2)
        self.assertTrue(any("User Rules" in m for m in dry["manual_steps"]))

        # Bilingual dry-run report renders cleanly
        en_rep = uninstaller.format_uninstall_report(dry, lang="en")
        zh_rep = uninstaller.format_uninstall_report(dry, lang="zh")
        self.assertIn("dry-run preview", en_rep)
        self.assertIn("干跑预览", zh_rep)

        # 2) Real uninstall (default: preserve config/state)
        res = uninstaller.run_uninstall(
            dry_run=False,
            purge=False,
            home_dir=self.home,
            install_dir=managed_dir,
            config_dir=self.cfg_dir,
            state_dir=self.state_dir,
            manifest_path=self.manifest,
            policy_path=self.policy,
        )
        self.assertTrue(res["ok"])
        self.assertFalse((self.home / ".cursor" / "agents" / "ao-research.md").exists())
        self.assertFalse(managed_dir.exists())
        # Target of symlink must still exist
        self.assertTrue((self.base / "dummy-src" / "marker.txt").is_file())
        self.assertFalse((self.home / ".gemini" / "config" / "plugins" / "agent-offload").exists())

        # Surgical JSON preservation: user hooks & unrelated MCP servers kept verbatim
        c_hooks_after = json.loads(cursor_hooks.read_text(encoding="utf-8"))
        self.assertEqual(c_hooks_after["hooks"]["preToolUse"], [{"matcher": "MCP", "command": "echo keep-user-hook"}])
        self.assertNotIn("subagentStart", c_hooks_after["hooks"])
        c_mcp_after = json.loads((self.home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
        self.assertIn("keep-other", c_mcp_after["mcpServers"])
        self.assertNotIn("agent-offload", c_mcp_after["mcpServers"])
        for ag_mcp_path in (
            self.home / ".gemini" / "antigravity" / "mcp_config.json",
            self.home / ".gemini" / "config" / "mcp_config.json",
        ):
            ag_mcp_after = json.loads(ag_mcp_path.read_text(encoding="utf-8"))
            self.assertIn("keep-ag", ag_mcp_after["mcpServers"])
            self.assertNotIn("agent-offload", ag_mcp_after["mcpServers"])

        cl_after = json.loads(claude_settings.read_text(encoding="utf-8"))
        self.assertEqual(cl_after["theme"], "dark")
        self.assertEqual(
            cl_after["hooks"]["PreToolUse"][0]["hooks"],
            [{"type": "command", "command": "echo user-claude-hook"}],
        )
        self.assertTrue(claude_settings.with_name("settings.json.bak").is_file())

        # Default mode preserved config & state dirs
        self.assertTrue((self.cfg_dir / "config.json").is_file())
        self.assertTrue((self.state_dir / "audit.jsonl").is_file())
        self.assertIn(str(self.cfg_dir), res["preserved_paths"])
        self.assertIn(str(self.state_dir), res["preserved_paths"])

        # 3) --purge deletes config & state cleanly
        res_purge = uninstaller.run_uninstall(
            purge=True,
            home_dir=self.home,
            install_dir=managed_dir,
            config_dir=self.cfg_dir,
            state_dir=self.state_dir,
            manifest_path=self.manifest,
            policy_path=self.policy,
        )
        self.assertTrue(res_purge["ok"])
        self.assertFalse(self.cfg_dir.exists())
        self.assertFalse(self.state_dir.exists())

    def test_dev_checkout_protection_refuses_dirty_and_external_git_repos(self) -> None:
        # External git repo outside ~/.local/share/agent-offload MUST be protected
        dev_repo = self.base / "my-dev-agent-offload"
        dev_repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=dev_repo, check=True)
        (dev_repo / "README.md").write_text("hi\n", encoding="utf-8")

        res = uninstaller.run_uninstall(
            home_dir=self.home,
            install_dir=dev_repo,
            config_dir=self.cfg_dir,
            state_dir=self.state_dir,
            manifest_path=self.manifest,
            policy_path=self.policy,
        )
        self.assertTrue(dev_repo.is_dir())
        self.assertEqual(len(res["skipped_dev_checkouts"]), 1)
        self.assertIn("protected", res["skipped_dev_checkouts"][0]["reason"])

        # Even inside managed dir, a dirty git checkout MUST NOT be deleted
        managed = self.home / ".local" / "share" / "agent-offload"
        managed.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=managed, check=True)
        (managed / "uncommitted.txt").write_text("wip\n", encoding="utf-8")
        res2 = uninstaller.run_uninstall(
            home_dir=self.home,
            install_dir=managed,
            config_dir=self.cfg_dir,
            state_dir=self.state_dir,
            manifest_path=self.manifest,
            policy_path=self.policy,
        )
        self.assertTrue(managed.is_dir())
        self.assertEqual(len(res2["skipped_dev_checkouts"]), 1)
        self.assertIn("uncommitted", res2["skipped_dev_checkouts"][0]["reason"])

    def test_cli_uninstall_dry_run_json(self) -> None:
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        env["AGENT_OFFLOAD_HOME"] = str(self.home / ".local" / "share" / "agent-offload")
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "offload.py"), "uninstall", "--dry-run", "--json"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])

        # Non-TTY uninstall without --yes MUST fail closed (exit 2) without deleting anything
        # Use `input=""` (PIPE) rather than DEVNULL since NUL reports isatty()==True on Windows.
        refused = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "offload.py"), "uninstall"],
            input="",
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--yes", refused.stderr)

    def test_partial_host_uninstall_preserves_install_dir_and_other_hosts(self) -> None:
        cursor_hooks, claude_settings, managed_dir = self._seed_multi_host_install()
        res = uninstaller.run_uninstall(
            hosts=["cursor"],
            home_dir=self.home,
            install_dir=managed_dir,
            config_dir=self.cfg_dir,
            state_dir=self.state_dir,
            manifest_path=self.manifest,
            policy_path=self.policy,
        )
        self.assertTrue(res["ok"])
        # Cursor cleaned, but shared install dir and Claude Code hooks remain untouched!
        self.assertFalse((self.home / ".cursor" / "agents" / "ao-research.md").exists())
        self.assertTrue(managed_dir.is_dir())
        self.assertIn("pre_tool_guard.py", claude_settings.read_text(encoding="utf-8"))
        self.assertTrue((self.cfg_dir / "config.json").is_file())


if __name__ == "__main__":
    unittest.main()
