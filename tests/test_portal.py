#!/usr/bin/env python3
"""Unit tests for zero-dependency SSOT portal sync & AEO/SEO generator (#148)."""

from __future__ import annotations

import ast
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import sync_docs_ssot  # noqa: E402


class PortalSSOTSyncTests(unittest.TestCase):
    def test_sync_is_deterministic_and_covers_all_ssots_and_aeo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dir_a = pathlib.Path(td) / "web_a"
            dir_b = pathlib.Path(td) / "web_b"

            meta_a = sync_docs_ssot.sync_docs_ssot(dir_a, ROOT)
            meta_b = sync_docs_ssot.sync_docs_ssot(dir_b, ROOT)
            self.assertEqual(meta_a, meta_b)

            # Verify deterministic bytes across repeated runs
            for rel in (
                *meta_a["docs"],
                *meta_a["raw"],
                "src/data/ssot.json",
                "public/llms.txt",
                "public/llms-full.txt",
                "public/robots.txt",
                "public/.nojekyll",
            ):
                self.assertEqual(
                    (dir_a / rel).read_bytes(),
                    (dir_b / rel).read_bytes(),
                    f"Non-deterministic synced output for {rel}",
                )

            # EN & ZH Starlight docs parity
            self.assertGreaterEqual(meta_a["doc_count"], 40)
            self.assertGreaterEqual(meta_a["scene_count"], 7)
            self.assertEqual(meta_a["spec_count"], 5)

            en_matrix = (dir_a / "src" / "content" / "docs" / "docs" / "matrix.md").read_text(encoding="utf-8")
            zh_matrix = (dir_a / "src" / "content" / "docs" / "zh" / "docs" / "matrix.md").read_text(encoding="utf-8")
            for marker in ("L0-tiny", "L1-noise", "G-trusted", "strong_review", "Antigravity", "Cursor"):
                self.assertIn(marker, en_matrix)
                self.assertIn(marker, zh_matrix)

            # Verify all 7 scenes & 5 specs synced
            for scene in ("research", "exec", "fast", "review-diff", "check-plan", "independent-plan", "fact-check"):
                self.assertTrue((dir_a / "src" / "content" / "docs" / "docs" / "scenes" / f"{scene}.md").is_file())
                self.assertTrue((dir_a / "src" / "content" / "docs" / "zh" / "docs" / "scenes" / f"{scene}.md").is_file())

            for spec in (
                "routing-intelligence",
                "native-subagent-offload",
                "acp-adapter",
                "multi-registry-distribution",
                "auto-update-check",
            ):
                self.assertTrue((dir_a / "src" / "content" / "docs" / "docs" / "specs" / f"{spec}.md").is_file())
                self.assertTrue((dir_a / "src" / "content" / "docs" / "zh" / "docs" / "specs" / f"{spec}.md").is_file())

            # AEO outputs: llms.txt, llms-full.txt, robots.txt, ssot.json
            ssot = json.loads((dir_a / "src" / "data" / "ssot.json").read_text(encoding="utf-8"))
            plugin_ver = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
            self.assertEqual(ssot["version"], plugin_ver)
            self.assertGreaterEqual(len(ssot["faq"]["en"]), 4)
            self.assertGreaterEqual(len(ssot["faq"]["zh"]), 4)

            llms_txt = (dir_a / "public" / "llms.txt").read_text(encoding="utf-8")
            self.assertIn(f"v{plugin_ver}", llms_txt)
            self.assertIn("llms-full.txt", llms_txt)

            robots = (dir_a / "public" / "robots.txt").read_text(encoding="utf-8")
            self.assertIn("GPTBot", robots)
            self.assertIn("ClaudeBot", robots)
            self.assertIn("sitemap-index.xml", robots)

    def test_sync_refuses_unsafe_target_directories(self) -> None:
        with self.assertRaisesRegex(ValueError, "Refusing"):
            sync_docs_ssot.sync_docs_ssot(ROOT, ROOT)
        with self.assertRaisesRegex(ValueError, "Refusing"):
            sync_docs_ssot.sync_docs_ssot(ROOT.parent, ROOT)

    def test_sync_docs_ssot_is_pure_stdlib_with_zero_sibling_imports(self) -> None:
        sibling_names = {py.stem for py in SCRIPTS_DIR.glob("*.py") if py.name != "sync_docs_ssot.py"}
        tree = ast.parse((SCRIPTS_DIR / "sync_docs_ssot.py").read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.append(alias.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module.split(".", 1)[0])
        bad = [m for m in imported if m in sibling_names]
        self.assertEqual(bad, [], f"sync_docs_ssot.py must stay a pure stdlib leaf (imported siblings: {bad})")

    def test_cli_check_entrypoint_exits_zero(self) -> None:
        self.assertEqual(sync_docs_ssot.main(["--check"]), 0)

    def test_workflows_and_isolated_website_exist(self) -> None:
        pages_wf = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        self.assertIn("actions/deploy-pages@v4", pages_wf)
        self.assertIn("scripts/sync_docs_ssot.py --check", pages_wf)
        self.assertIn("website/dist", pages_wf)

        self.assertTrue((ROOT / "website" / "package.json").is_file())
        self.assertTrue((ROOT / "website" / "astro.config.mjs").is_file())
        self.assertTrue((ROOT / "website" / "public" / "ao-logo.svg").is_file())
        self.assertTrue((ROOT / "website" / "public" / "favicon.svg").is_file())
        self.assertTrue((ROOT / "website" / "public" / "og-card.png").is_file())

        # Regression: inline JSON-LD / JSON script blocks must escape '<' to prevent </script> breakout
        for tpl in (
            ROOT / "website" / "src" / "components" / "LandingPage.astro",
            ROOT / "website" / "src" / "components" / "starlight" / "CustomHead.astro",
        ):
            src = tpl.read_text(encoding="utf-8")
            self.assertIn("replace(/</g, '\\\\u003c')", src)
            self.assertNotIn("set:html={JSON.stringify(", src)


if __name__ == "__main__":
    unittest.main()
