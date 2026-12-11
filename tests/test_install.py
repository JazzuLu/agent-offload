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
    def test_install_sh_syntax_permissions_and_strict_mode(self) -> None:
        self.assertTrue(INSTALL_SH.is_file(), "scripts/install.sh must exist")
        mode = INSTALL_SH.stat().st_mode
        self.assertTrue(bool(mode & stat.S_IXUSR), "scripts/install.sh must be executable")
        text = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)

        res = subprocess.run(["bash", "-n", str(INSTALL_SH)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"bash -n failed: {res.stderr}")

    def test_install_sh_dry_run_interactive_and_non_interactive(self) -> None:
        target = "/tmp/ao-install-dry-run-nonexistent"
        env = dict(os.environ)
        env.pop("AGENT_OFFLOAD_LANG", None)

        res_zh = subprocess.run(
            ["bash", str(INSTALL_SH), "--dry-run", "--dir", target, "--lang", "zh"],
            capture_output=True,
            text=True,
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


if __name__ == "__main__":
    unittest.main()
