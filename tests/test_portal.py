#!/usr/bin/env python3
"""Unit tests for zero-dependency SSOT portal sync & SEO/AEO generator (#148)."""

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
    def test_sync_is_deterministic_and_covers_all_public_docs_with_zh_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dir_a = pathlib.Path(td) / "web_a"
            dir_b = pathlib.Path(td) / "web_b"

            meta_a = sync_docs_ssot.sync_docs_ssot(dir_a, ROOT)
            meta_b = sync_docs_ssot.sync_docs_ssot(dir_b, ROOT)
            self.assertEqual(meta_a, meta_b)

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

            self.assertGreaterEqual(meta_a["doc_count"], 40)
            self.assertGreaterEqual(meta_a["scene_count"], 7)

            docs_root = dir_a / "src" / "content" / "docs"
            # All core public docs must exist in BOTH EN & ZH with substantial parity (no silent ZH drops)
            for slug, min_lines in (
                ("quickstart.md", 120),
                ("modes.md", 40),
                ("workflows.md", 35),
                ("cli-reference.md", 40),
                ("troubleshooting.md", 20),
                ("comparison.md", 45),
                ("guardrails.md", 15),
                ("architecture.md", 25),
                ("matrix.md", 45),
            ):
                en_p = docs_root / "docs" / slug
                zh_p = docs_root / "zh" / "docs" / slug
                self.assertTrue(en_p.is_file(), f"Missing EN doc: {slug}")
                self.assertTrue(zh_p.is_file(), f"Missing ZH doc: {slug}")
                en_lines = len(en_p.read_text(encoding="utf-8").splitlines())
                zh_lines = len(zh_p.read_text(encoding="utf-8").splitlines())
                self.assertGreaterEqual(en_lines, min_lines, f"EN {slug} unexpectedly thin ({en_lines} lines)")
                self.assertGreaterEqual(zh_lines, min_lines, f"ZH {slug} silently dropped content ({zh_lines} lines)")

            # Regression: ZH quickstart must include '快速上手' and never leave broken '#快速开始' anchor
            zh_qs = (docs_root / "zh" / "docs" / "quickstart.md").read_text(encoding="utf-8")
            self.assertIn("## 快速上手", zh_qs)
            self.assertNotIn("(#快速开始)", zh_qs)

            # Verify all 8 scenes synced in EN + ZH and carry substantive Chinese translations
            def _cjk_count(text: str) -> int:
                return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")

            for scene in ("research", "exec", "fast", "review-diff", "check-plan", "independent-plan", "ux-ui-review", "fact-check"):
                self.assertTrue((docs_root / "docs" / "scenes" / f"{scene}.md").is_file())
                zh_sc_p = docs_root / "zh" / "docs" / "scenes" / f"{scene}.md"
                self.assertTrue(zh_sc_p.is_file())
                self.assertGreaterEqual(
                    _cjk_count(zh_sc_p.read_text(encoding="utf-8")),
                    80,
                    f"ZH scene doc {scene}.md missing substantive Chinese translation",
                )

            for zh_slug in ("playbook.md", "routing-baseline.md", "roadmap.md", "changelog.md"):
                zh_p = docs_root / "zh" / "docs" / zh_slug
                self.assertGreaterEqual(
                    _cjk_count(zh_p.read_text(encoding="utf-8")),
                    200,
                    f"ZH doc {zh_slug} missing substantive Chinese translation",
                )

            # Public docs must NOT dump raw internal RFC specs or internal review notes
            self.assertFalse((docs_root / "docs" / "specs").exists())
            self.assertFalse((docs_root / "zh" / "docs" / "specs").exists())
            for md_file in docs_root.rglob("*.md"):
                txt = md_file.read_text(encoding="utf-8")
                self.assertNotIn("Claude Opus 5.5", txt, f"Internal model name leaked in {md_file}")
                self.assertNotIn("Pre-Implementation", txt, f"Internal RFC status leaked in {md_file}")
                self.assertNotIn("AEO Ready", txt, f"Internal jargon leaked in {md_file}")

            # Verify matrix & AEO corpus
            en_matrix = (docs_root / "docs" / "matrix.md").read_text(encoding="utf-8")
            zh_matrix = (docs_root / "zh" / "docs" / "matrix.md").read_text(encoding="utf-8")
            for marker in ("L0-tiny", "L1-noise", "G-trusted", "strong_review", "Antigravity", "Cursor"):
                self.assertIn(marker, en_matrix)
                self.assertIn(marker, zh_matrix)

            ssot = json.loads((dir_a / "src" / "data" / "ssot.json").read_text(encoding="utf-8"))
            plugin_ver = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
            self.assertEqual(ssot["version"], plugin_ver)
            self.assertGreaterEqual(len(ssot["faq"]["en"]), 4)
            self.assertGreaterEqual(len(ssot["faq"]["zh"]), 4)

            llms_txt = (dir_a / "public" / "llms.txt").read_text(encoding="utf-8")
            self.assertIn(f"v{plugin_ver}", llms_txt)
            self.assertIn("llms-full.txt", llms_txt)
            self.assertIn("https://agentoffload.dev/", llms_txt)
            self.assertNotIn("jazzulu.github.io/agent-offload", llms_txt)

            robots = (dir_a / "public" / "robots.txt").read_text(encoding="utf-8")
            self.assertIn("GPTBot", robots)
            self.assertIn("ClaudeBot", robots)
            self.assertIn("sitemap-index.xml", robots)
            self.assertIn("https://agentoffload.dev/", robots)
            self.assertNotIn("jazzulu.github.io/agent-offload", robots)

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
        self.assertIn("actions/deploy-pages@v5", pages_wf)
        self.assertIn("scripts/sync_docs_ssot.py --check", pages_wf)
        self.assertIn("website/dist", pages_wf)

        self.assertTrue((ROOT / "website" / "package.json").is_file())
        self.assertTrue((ROOT / "website" / "astro.config.mjs").is_file())
        self.assertTrue((ROOT / "website" / "public" / "ao-logo.svg").is_file())
        self.assertTrue((ROOT / "website" / "public" / "favicon.svg").is_file())
        self.assertTrue((ROOT / "website" / "public" / "og-card.png").is_file())
        cname = ROOT / "website" / "public" / "CNAME"
        self.assertTrue(cname.is_file())
        self.assertEqual(cname.read_text(encoding="utf-8").strip(), "agentoffload.dev")

        # Regression: inline JSON-LD / JSON script blocks must escape '<' to prevent </script> breakout
        for tpl in (
            ROOT / "website" / "src" / "components" / "LandingPage.astro",
            ROOT / "website" / "src" / "components" / "MarketplacePage.astro",
            ROOT / "website" / "src" / "components" / "PluginDetailPage.astro",
            ROOT / "website" / "src" / "components" / "starlight" / "CustomHead.astro",
        ):
            src = tpl.read_text(encoding="utf-8")
            self.assertIn("replace(/</g, '\\\\u003c')", src)
            self.assertNotIn("set:html={JSON.stringify(", src)

    def test_plugin_marketplace_ssot_docs_and_safe_ai_prompt(self) -> None:
        """Issue #209: sync_docs_ssot emits plugins into ssot.json, public/registry/index.json,
        5 EN+ZH plugin reference docs, and enforces prompt-injection-safe AI Install Prompt."""
        with tempfile.TemporaryDirectory() as td:
            out_dir = pathlib.Path(td) / "web"
            sync_docs_ssot.sync_docs_ssot(out_dir, ROOT)

            ssot = json.loads((out_dir / "src" / "data" / "ssot.json").read_text(encoding="utf-8"))
            self.assertEqual(len(ssot["plugins"]), 33)
            self.assertEqual(ssot["plugin_counts"]["featured_series"], 3)
            self.assertIn("official/grok-bot", {p["id"] for p in ssot["plugins"]})
            self.assertIn("official/websearch", {p["id"] for p in ssot["plugins"]})
            self.assertTrue(all(p["ratings"]["provider"] == "github-discussions" for p in ssot["plugins"]))

            pub_reg = out_dir / "public" / "registry" / "index.json"
            self.assertTrue(pub_reg.is_file())
            self.assertEqual(
                pub_reg.read_text(encoding="utf-8"),
                (ROOT / "registry" / "dist" / "index.json").read_text(encoding="utf-8"),
            )

            for slug in (
                "plugins/index.md",
                "plugins/personal-agents.md",
                "plugins/roles-and-review-loop.md",
                "plugins/marketplace-rules.md",
                "plugins/authoring.md",
            ):
                en_p = out_dir / "src" / "content" / "docs" / "docs" / slug
                zh_p = out_dir / "src" / "content" / "docs" / "zh" / "docs" / slug
                self.assertTrue(en_p.is_file(), f"missing {en_p}")
                self.assertTrue(zh_p.is_file(), f"missing {zh_p}")
                zh_txt = zh_p.read_text(encoding="utf-8")
                cjk = sum(1 for ch in zh_txt if "\u4e00" <= ch <= "\u9fff")
                self.assertGreaterEqual(cjk, 180, f"Chinese plugin doc {slug} too sparse: {cjk} CJK chars")

        # Security regression: PluginDetailPage validates canonical plugin_id regex and never injects --yes or author summary
        detail_src = (ROOT / "website" / "src" / "components" / "PluginDetailPage.astro").read_text(encoding="utf-8")
        self.assertIn("CANONICAL_ID_RE", detail_src)
        self.assertNotIn("plugin add --yes", detail_src)
        self.assertNotIn("pSum.text}`", detail_src)

        # UX regression: planned cards must not render Copy CLI
        market_src = (ROOT / "website" / "src" / "components" / "MarketplacePage.astro").read_text(encoding="utf-8")
        self.assertIn("isPlanned ?", market_src)
        self.assertIn("data-copy-cli", market_src)


if __name__ == "__main__":
    unittest.main()
