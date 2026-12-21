"""Tests for two-track AI/Human onboarding (AGENT-INSTALL-PROMPT.md, install.sh, READMEs)."""

from __future__ import annotations

import os
import pathlib
import stat
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
INSTALL_SH = ROOT / "scripts" / "install.sh"
AI_RUNBOOK = ROOT / "AGENT-INSTALL-PROMPT.md"
README_EN = ROOT / "README.md"
README_ZH = ROOT / "README.zh-CN.md"


class TestOnboardingArtifacts(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX shell installer test")
    def test_install_sh_syntax_permissions_and_strict_mode(self) -> None:
        self.assertTrue(INSTALL_SH.is_file(), "scripts/install.sh must exist")
        mode = INSTALL_SH.stat().st_mode
        self.assertTrue(bool(mode & stat.S_IXUSR), "scripts/install.sh must be executable")
        text = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)

        res = subprocess.run(["bash", "-n", str(INSTALL_SH)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"bash -n failed: {res.stderr}")

    @unittest.skipIf(os.name == "nt", "POSIX shell installer test")
    def test_install_sh_dry_run_interactive_and_non_interactive(self) -> None:
        target = "/tmp/ao-install-dry-run-nonexistent"
        env = dict(os.environ)
        env.pop("AGENT_OFFLOAD_LANG", None)

        res_zh = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--dir", target, "--lang", "zh"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(res_zh.returncode, 0, res_zh.stderr)
        self.assertIn("git clone", res_zh.stdout)
        self.assertIn("--interactive", res_zh.stdout)
        self.assertIn("--lang zh", res_zh.stdout)
        self.assertIn("doctor --lang zh", res_zh.stdout)

        res_ni = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--non-interactive", "--skip-doctor", "--dir", target, "--lang", "en"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(res_ni.returncode, 0, res_ni.stderr)
        self.assertNotIn("--interactive", res_ni.stdout)
        self.assertIn("setup --write --smoke --lang en", res_ni.stdout)
        self.assertNotIn("doctor --lang", res_ni.stdout)

    def test_ai_runbook_and_readme_two_track_links(self) -> None:
        self.assertTrue(AI_RUNBOOK.is_file(), "AGENT-INSTALL-PROMPT.md must exist")
        rb = AI_RUNBOOK.read_text(encoding="utf-8")
        for required in ("setup --json", "setup --write --smoke", "doctor", "flagship", "--brain"):
            self.assertIn(required, rb, f"AGENT-INSTALL-PROMPT.md missing {required!r}")
        self.assertNotIn("--brain-model", rb, "CLI flag is --brain, not --brain-model")

        for readme in (README_EN, README_ZH):
            txt = readme.read_text(encoding="utf-8")
            self.assertIn("AGENT-INSTALL-PROMPT.md", txt, f"{readme.name} must link AGENT-INSTALL-PROMPT.md")
            self.assertIn("scripts/install.sh", txt, f"{readme.name} must reference scripts/install.sh")
            self.assertIn("CLI-First", txt, f"{readme.name} must document CLI-First mode")

    @unittest.skipIf(os.name == "nt", "POSIX shell installer test")
    def test_install_sh_mode_cli_mcp_and_invalid_rejected(self) -> None:
        target = "/tmp/ao-install-mode-test"
        env = dict(os.environ)
        env.pop("AGENT_OFFLOAD_LANG", None)

        res_cli = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--mode", "cli", "--dir", target, "--lang", "en"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(res_cli.returncode, 0, res_cli.stderr)
        self.assertIn("CLI-First", res_cli.stdout)
        self.assertIn("offload.py\" show", res_cli.stdout)
        self.assertIn("start -s research", res_cli.stdout)

        res_mcp = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--mode", "mcp", "--dir", target, "--lang", "zh"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(res_mcp.returncode, 0, res_mcp.stderr)
        self.assertIn("Optional MCP", res_mcp.stdout)
        self.assertIn("MCP Server", res_mcp.stdout)
        self.assertIn("docs/templates/mcp_config.json", res_mcp.stdout)

        res_mcp_en = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--mode", "mcp", "--dir", target, "--lang", "en"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(res_mcp_en.returncode, 0, res_mcp_en.stderr)
        self.assertIn("docs/templates/mcp_config.json", res_mcp_en.stdout)
        self.assertIn("0 auto-spawned idle MCP processes", res_mcp_en.stdout)

        res_bad = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--mode", "bogus", "--dir", target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(res_bad.returncode, 2)

    def test_install_ps1_documents_cli_first_and_mcp_template(self) -> None:
        ps1_text = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn(r"docs\templates\mcp_config.json", ps1_text)
        self.assertIn("0 idle MCP processes", ps1_text)

    def test_agents_md_standing_context_budget_and_show_cli(self) -> None:
        import json
        import sys
        import tempfile

        agents_md = (ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(
            len(agents_md),
            2200,
            f"rules/AGENTS.md exceeded 2200-char standing budget ({len(agents_md)} chars)",
        )
        self.assertIn("offload.py show", agents_md)
        self.assertIn("⚡ AO:", agents_md)
        self.assertIn("Default-first AO", agents_md)

        offload_py = ROOT / "scripts" / "offload.py"
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ)
            env["AGENT_OFFLOAD_CONFIG"] = str(pathlib.Path(td) / "cfg.json")
            out_json = subprocess.check_output(
                [sys.executable, str(offload_py), "show", "--cwd", td, "--json"],
                env=env,
                text=True,
                encoding="utf-8",
            )
            payload = json.loads(out_json)
            scene_names = {s["name"] for s in payload["scenes"]}
            for expected in ("research", "exec", "fast", "independent-plan", "check-plan", "review-diff", "fact-check"):
                self.assertIn(expected, scene_names)
            self.assertTrue(payload["guardrails"]["flagship_blocked"])
            self.assertTrue(payload["guardrails"]["project_scene_zero_trust"])
            self.assertIn("start", payload["commands"])

            out_en = subprocess.check_output(
                [sys.executable, str(offload_py), "show", "--cwd", td, "--lang", "en"],
                env=env,
                text=True,
                encoding="utf-8",
            )
            self.assertIn("Runtime Summary", out_en)
            self.assertIn("check-plan", out_en)

            out_zh = subprocess.check_output(
                [sys.executable, str(offload_py), "show", "--cwd", td, "--lang", "zh"],
                env=env,
                text=True,
                encoding="utf-8",
            )
            self.assertIn("运行时概览", out_zh)
            self.assertIn("可用场景", out_zh)


if __name__ == "__main__":
    unittest.main()
