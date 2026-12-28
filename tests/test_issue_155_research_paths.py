#!/usr/bin/env python3
"""Unit tests for Issue #155: cwd-relative citation contract & unique suffix hint in verify_cited_paths."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import snapshot  # noqa: E402


class TestIssue155ResearchCitationPaths(unittest.TestCase):
    def test_research_scene_requires_cwd_relative_paths(self) -> None:
        text = (ROOT / "scenes" / "research.md").read_text(encoding="utf-8")
        self.assertIn("cwd-relative", text)

    def test_unique_suffix_hint_stays_fail_closed_and_ignores_ambiguous_or_escaped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            unique_file = root / "website" / "src" / "content" / "docs" / "zh" / "docs" / "quickstart.md"
            unique_file.parent.mkdir(parents=True)
            unique_file.write_text("\n".join(f"line {i}" for i in range(1, 80)) + "\n", encoding="utf-8")

            # Ambiguous suffix: two files end with /shared/guide.md
            for sub in ("a/shared/guide.md", "b/shared/guide.md"):
                p = root / sub
                p.parent.mkdir(parents=True)
                p.write_text("hello\nworld\n", encoding="utf-8")

            # 1. Exact cwd-relative path passes with 0 issues
            ok_text = "- [VERIFIED] Exact path (`website/src/content/docs/zh/docs/quickstart.md:65`)"
            self.assertEqual(snapshot.verify_cited_paths(ok_text, str(root)), [])

            # 2. Shortened nested path stays fail-closed AND emits unique did-you-mean hint
            short_text = "- [VERIFIED] Shortened path (`zh/docs/quickstart.md:65`)"
            issues = snapshot.verify_cited_paths(short_text, str(root))
            self.assertEqual(len(issues), 1)
            self.assertIn("zh/docs/quickstart.md:65", issues[0])
            self.assertIn("file not found", issues[0])
            self.assertIn("did you mean website/src/content/docs/zh/docs/quickstart.md?", issues[0])

            # 3. Ambiguous suffix emits file not found with NO guess
            amb_text = "- [VERIFIED] Ambiguous (`shared/guide.md:1`)"
            amb_issues = snapshot.verify_cited_paths(amb_text, str(root))
            self.assertEqual(amb_issues, ["shared/guide.md:1 (file not found)"])

            # 4. Truly missing file emits file not found with NO guess
            miss_text = "- [VERIFIED] Missing (`does/not/exist.md:1`)"
            miss_issues = snapshot.verify_cited_paths(miss_text, str(root))
            self.assertEqual(miss_issues, ["does/not/exist.md:1 (file not found)"])

            # 5. Dotfile directory prefix is preserved (not mangled by lstrip("./"))
            dot_file = root / "pkg" / ".config" / "rules.json"
            dot_file.parent.mkdir(parents=True)
            dot_file.write_text("{}\n", encoding="utf-8")
            dot_issues = snapshot.verify_cited_paths("- [VERIFIED] Dot (`.config/rules.json:1`)", str(root))
            self.assertEqual(
                dot_issues,
                [".config/rules.json:1 (file not found; did you mean pkg/.config/rules.json?)"],
            )


if __name__ == "__main__":
    unittest.main()
