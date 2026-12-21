#!/usr/bin/env python3
"""Unit tests for zero-dependency bilingual GitHub Pages portal generator (#17, #18)."""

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

import build_portal  # noqa: E402


class PortalBuilderTests(unittest.TestCase):
    def test_build_and_verify_portal_end_to_end_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_a = pathlib.Path(td) / "site_a"
            out_b = pathlib.Path(td) / "site_b"

            meta_a = build_portal.build_portal(out_a, ROOT)
            verified = build_portal.verify_portal(out_a, ROOT)
            self.assertEqual(meta_a, verified)

            meta_b = build_portal.build_portal(out_b, ROOT)
            self.assertEqual(meta_a, meta_b)

            # Deterministic HTML & JSON bytes across repeated builds
            for rel in meta_a["pages"]:
                self.assertEqual(
                    (out_a / rel).read_bytes(),
                    (out_b / rel).read_bytes(),
                    f"Non-deterministic HTML output for {rel}",
                )
            self.assertEqual(
                (out_a / "data" / "portal-meta.json").read_bytes(),
                (out_b / "data" / "portal-meta.json").read_bytes(),
            )

            # Live SSOT content assertions
            en_matrix = (out_a / "matrix" / "index.html").read_text(encoding="utf-8")
            zh_matrix = (out_a / "zh" / "matrix" / "index.html").read_text(encoding="utf-8")
            for marker in ("L0-tiny", "L1-noise", "G-trusted", "strong_review", "opencode", "Antigravity", "Cursor"):
                self.assertIn(marker, en_matrix)
                self.assertIn(marker, zh_matrix)

            en_docs = (out_a / "docs" / "index.html").read_text(encoding="utf-8")
            for scene in ("research", "exec", "fast", "review-diff", "check-plan", "independent-plan", "fact-check"):
                self.assertIn(f"<code>{scene}</code>", en_docs)

            en_cl = (out_a / "changelog" / "index.html").read_text(encoding="utf-8")
            plugin_ver = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
            self.assertIn(f"v{plugin_ver}", en_cl)

            en_rm = (out_a / "roadmap" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Anti-Roadmap", en_rm)

            # EN uses dashboard.png; ZH uses dashboard-zh.png
            self.assertIn("assets/dashboard.png", (out_a / "index.html").read_text(encoding="utf-8"))
            self.assertIn("assets/dashboard-zh.png", (out_a / "zh" / "index.html").read_text(encoding="utf-8"))

    def test_inline_markdown_renderer_blocks_xss_and_unsafe_urls(self) -> None:
        raw = '<script>alert(1)</script> [bad](javascript:alert(1)) [proto](//evil.example/x) [ok](https://example.com) `<b>code</b>` **bold**'
        rendered = build_portal.render_inline_md(raw)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("javascript:", rendered)
        self.assertNotIn("evil.example", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn('href="https://example.com"', rendered)
        self.assertIn("<code>&lt;b&gt;code&lt;/b&gt;</code>", rendered)
        self.assertIn("<strong>bold</strong>", rendered)

    def test_build_portal_refuses_unsafe_output_directories(self) -> None:
        with self.assertRaisesRegex(ValueError, "Refusing"):
            build_portal.build_portal(ROOT, ROOT)
        with self.assertRaisesRegex(ValueError, "Refusing"):
            build_portal.build_portal(ROOT.parent, ROOT)

    def test_verify_portal_fails_closed_on_broken_link_or_missing_nojekyll(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "site"
            build_portal.build_portal(out, ROOT)

            # Break a local link in docs/index.html
            docs_html = out / "docs" / "index.html"
            orig = docs_html.read_text(encoding="utf-8")
            docs_html.write_text(orig.replace("</body>", '<a href="../does-not-exist/">broken</a></body>'), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "broken local href"):
                build_portal.verify_portal(out, ROOT)

            # Restore and remove .nojekyll
            docs_html.write_text(orig, encoding="utf-8")
            (out / ".nojekyll").unlink()
            with self.assertRaisesRegex(ValueError, r"\.nojekyll"):
                build_portal.verify_portal(out, ROOT)

    def test_build_portal_is_pure_stdlib_with_zero_sibling_imports(self) -> None:
        sibling_names = {py.stem for py in SCRIPTS_DIR.glob("*.py") if py.name != "build_portal.py"}
        tree = ast.parse((SCRIPTS_DIR / "build_portal.py").read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.append(alias.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module.split(".", 1)[0])
        bad = [m for m in imported if m in sibling_names]
        self.assertEqual(bad, [], f"build_portal.py must stay a pure stdlib leaf (imported siblings: {bad})")

    def test_cli_check_entrypoint_exits_zero(self) -> None:
        self.assertEqual(build_portal.main(["--check"]), 0)

    def test_pages_workflow_exists_and_uses_official_deploy_pages(self) -> None:
        wf = ROOT / ".github" / "workflows" / "pages.yml"
        self.assertTrue(wf.is_file(), ".github/workflows/pages.yml must exist")
        txt = wf.read_text(encoding="utf-8")
        self.assertIn("scripts/build_portal.py --output dist/site --check", txt)
        self.assertIn("actions/deploy-pages@v4", txt)
        self.assertIn("pages: write", txt)
        push_keys = [line for line in txt.splitlines() if line == "  push:"]
        self.assertEqual(len(push_keys), 1, f"Expected exactly 1 push: trigger block, found {len(push_keys)}")


if __name__ == "__main__":
    unittest.main()
