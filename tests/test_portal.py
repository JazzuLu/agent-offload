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

            for zh_slug in ("playbook.md", "routing-baseline.md", "changelog.md"):
                zh_p = docs_root / "zh" / "docs" / zh_slug
                self.assertGreaterEqual(
                    _cjk_count(zh_p.read_text(encoding="utf-8")),
                    200,
                    f"ZH doc {zh_slug} missing substantive Chinese translation",
                )

            # Public docs must NOT dump raw internal RFC specs, internal review notes, or maintainer ROADMAP
            self.assertFalse((docs_root / "docs" / "specs").exists())
            self.assertFalse((docs_root / "zh" / "docs" / "specs").exists())
            self.assertFalse((docs_root / "docs" / "roadmap.md").exists())
            self.assertFalse((docs_root / "zh" / "docs" / "roadmap.md").exists())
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

    def test_issue_250_portal_align_live_catalog_and_theme_sync(self) -> None:
        """Issue #250: docs nav reaches the marketplace, catalog copy is live,
        portal themes share starlight-theme/ao-theme, and ratings docs match GitHub Discussions."""
        header_path = ROOT / "website" / "src" / "components" / "starlight" / "CustomHeader.astro"
        self.assertTrue(header_path.is_file())
        header = header_path.read_text(encoding="utf-8")
        self.assertIn("/plugins/", header)
        self.assertIn("/zh/plugins/", header)
        self.assertIn('class="ao-portal-link ao-portal-link-accent md:sl-hidden"', header)

        astro_cfg = (ROOT / "website" / "astro.config.mjs").read_text(encoding="utf-8")
        self.assertIn("Header:", astro_cfg)
        self.assertIn("CustomHeader.astro", astro_cfg)

        market = (ROOT / "website" / "src" / "components" / "MarketplacePage.astro").read_text(encoding="utf-8")
        self.assertNotIn("即将上线", market)
        self.assertNotIn("Official Planned", market)
        self.assertNotIn("by_status?.planned", market)
        self.assertIn("by_origin?.official", market)
        self.assertIn("isPlanned ?", market)
        self.assertIn("data-copy-cli", market)
        self.assertIn("starlight-theme", market)
        self.assertIn("ao-theme", market)

        submit = (ROOT / "website" / "src" / "components" / "PluginSubmitPage.astro").read_text(encoding="utf-8")
        self.assertNotIn("M3+", submit)
        self.assertIn("starlight-theme", submit)
        self.assertIn("ao-theme", submit)

        detail = (ROOT / "website" / "src" / "components" / "PluginDetailPage.astro").read_text(encoding="utf-8")
        head = (ROOT / "website" / "src" / "components" / "starlight" / "CustomHead.astro").read_text(encoding="utf-8")
        motion = (ROOT / "website" / "src" / "scripts" / "landing-motion.ts").read_text(encoding="utf-8")
        for src in (detail, head, motion):
            self.assertIn("starlight-theme", src)
            self.assertIn("ao-theme", src)
        self.assertIn("star === null", head)
        self.assertIn("querySelectorAll('starlight-theme-select select')", head)
        self.assertNotIn("16.6", motion)

        landing = (ROOT / "website" / "src" / "components" / "LandingPage.astro").read_text(encoding="utf-8")
        self.assertIn("HeroTheater", landing)
        self.assertIn("ScenesTheater", landing)
        self.assertIn("ArchitectureStage", landing)
        self.assertIn("EcosystemOrbit", landing)
        self.assertIn("ClosingCta", landing)
        scenes_tpl = (ROOT / "website" / "src" / "components" / "landing" / "ScenesTheater.astro").read_text(encoding="utf-8")
        self.assertIn("127.0.0.1:8765", scenes_tpl)
        self.assertTrue((ROOT / "website" / "public" / "ao-duo-mascot.svg").is_file())

        with tempfile.TemporaryDirectory() as td:
            out_dir = pathlib.Path(td) / "web"
            sync_docs_ssot.sync_docs_ssot(out_dir, ROOT)
            for rel in (
                "src/content/docs/docs/plugins/marketplace-rules.md",
                "src/content/docs/zh/docs/plugins/marketplace-rules.md",
            ):
                text = (out_dir / rel).read_text(encoding="utf-8")
                self.assertIn("github-discussions", text)
                self.assertNotIn('provider: "none"', text)

    def test_cli_reference_and_scene_sidebar_match_runtime_ssot(self) -> None:
        """Issue #249: prevent drift between scripts/offload.py CLI, scenes/*.md,
        website/astro.config.mjs sidebar, READMEs, and generated EN/ZH CLI reference."""
        # 1. Extract all top-level public subcommands declared on `sub.add_parser(...)` in scripts/offload.py
        offload_tree = ast.parse((SCRIPTS_DIR / "offload.py").read_text(encoding="utf-8"))
        top_subcommands: set[str] = set()
        for node in ast.walk(offload_tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_parser"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "sub"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                cmd = node.args[0].value
                if not cmd.startswith("_"):
                    top_subcommands.add(cmd)

        self.assertGreaterEqual(len(top_subcommands), 20)

        with tempfile.TemporaryDirectory() as td:
            out_dir = pathlib.Path(td) / "web"
            sync_docs_ssot.sync_docs_ssot(out_dir, ROOT)
            en_cli = (out_dir / "src" / "content" / "docs" / "docs" / "cli-reference.md").read_text(encoding="utf-8")
            zh_cli = (out_dir / "src" / "content" / "docs" / "zh" / "docs" / "cli-reference.md").read_text(encoding="utf-8")

        for cmd in sorted(top_subcommands):
            self.assertIn(f"`offload.py {cmd}", en_cli, f"Missing EN CLI reference row for subcommand '{cmd}'")
            self.assertIn(f"`offload.py {cmd}", zh_cli, f"Missing ZH CLI reference row for subcommand '{cmd}'")

        # 2. Dashboard default port 8765 & host flags must be documented in EN/ZH CLI docs and READMEs
        for label, text in (
            ("EN cli-reference", en_cli),
            ("ZH cli-reference", zh_cli),
            ("README.md", (ROOT / "README.md").read_text(encoding="utf-8")),
            ("README.zh-CN.md", (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")),
        ):
            self.assertIn("127.0.0.1:8765", text, f"{label} missing default dashboard URL 127.0.0.1:8765")
            self.assertIn("--port", text, f"{label} missing --port flag")
            self.assertIn("--host", text, f"{label} missing --host flag")

        # 3. Hallucinated / removed flags must never creep back into CLI reference,
        #    and every `--flag` documented in a subcommand row must exist in offload.py
        import re as _re

        offload_src = (SCRIPTS_DIR / "offload.py").read_text(encoding="utf-8")
        known_cli_flags = set(_re.findall(r'"(--[a-z0-9][a-z0-9-]*)"', offload_src))
        for bad_flag in ("--30d", "--daily-usd", "--session-usd"):
            self.assertNotIn(bad_flag, en_cli, f"Hallucinated flag {bad_flag} found in EN cli-reference")
            self.assertNotIn(bad_flag, zh_cli, f"Hallucinated flag {bad_flag} found in ZH cli-reference")
        for label, cli_md in (("EN", en_cli), ("ZH", zh_cli)):
            for line in cli_md.splitlines():
                if not line.startswith("| `offload.py "):
                    continue
                for flag in _re.findall(r"--[a-z0-9][a-z0-9-]*", line):
                    self.assertIn(
                        flag,
                        known_cli_flags,
                        f"{label} cli-reference documents unknown flag {flag} on row: {line}",
                    )

        # 4. Every built-in scene in scenes/*.md must exist in Starlight sidebar & bilingual README tables
        #    with accurate default_thinking matching scenes.py loader
        import scenes as _scenes

        loaded_scenes = _scenes.load_all_scenes(str(ROOT))
        scene_stems = sorted(p.stem for p in (ROOT / "scenes").glob("*.md"))
        self.assertGreaterEqual(len(scene_stems), 8)
        astro_cfg = (ROOT / "website" / "astro.config.mjs").read_text(encoding="utf-8")
        self.assertIn(f"内置场景规范 ({len(scene_stems)})", astro_cfg)
        self.assertIn(f"Built-in Scenes ({len(scene_stems)})", astro_cfg)
        en_readme = (ROOT / "README.md").read_text(encoding="utf-8")
        zh_readme = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
        for stem in scene_stems:
            self.assertIn(f"slug: 'docs/scenes/{stem}'", astro_cfg, f"Scene '{stem}' missing from astro.config.mjs sidebar")
            self.assertIn(f"| `{stem}` |", en_readme, f"Scene '{stem}' missing from README.md table")
            self.assertIn(f"| `{stem}` |", zh_readme, f"Scene '{stem}' missing from README.zh-CN.md table")
            spec = loaded_scenes[stem]
            for rlabel, rtxt in (("README.md", en_readme), ("README.zh-CN.md", zh_readme)):
                row = next((ln for ln in rtxt.splitlines() if ln.startswith(f"| `{stem}` |")), "")
                self.assertIn(
                    f"| `{spec.default_thinking}` |",
                    row,
                    f"{rlabel} scene '{stem}' default_thinking row mismatch (expected {spec.default_thinking}): {row}",
                )


if __name__ == "__main__":
    unittest.main()
