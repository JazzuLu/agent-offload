#!/usr/bin/env python3
"""Unit tests for Layer-2 Marketplace Ratings static aggregator (scripts/sync_ratings.py)."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_ratings  # noqa: E402


class TestRatingsSync(unittest.TestCase):
    def test_anti_sybil_age_and_one_user_one_vote_dedup(self) -> None:
        now = dt.datetime(2026, 12, 28, 12, 0, 0, tzinfo=dt.timezone.utc)
        discussions = [
            {
                "title": "[plugin:official/websearch] Community Rating",
                "url": "https://github.com/JazzuLu/agent-offload/discussions/999",
                "comments": {
                    "nodes": [
                        {
                            "body": "rating: 2\nreliability: 2\ncompat: broken\nao_version: 2.1.0",
                            "createdAt": "2026-12-20T10:00:00Z",
                            "author": {"login": "alice", "createdAt": "2024-01-01T00:00:00Z"},
                        },
                        {
                            # Alice updates her vote later -> latest wins
                            "body": "rating: 5\nreliability: 5\nquota_value: 4\nsetup_ease: 5\ncompat: works\nao_version: 2.2.0",
                            "createdAt": "2026-12-25T10:00:00Z",
                            "author": {"login": "Alice", "createdAt": "2024-01-01T00:00:00Z"},
                        },
                        {
                            # Sybil account (< 30 days old) -> ignored
                            "body": "rating: 1\ncompat: broken",
                            "createdAt": "2026-12-27T10:00:00Z",
                            "author": {"login": "sybil_new", "createdAt": "2026-12-15T00:00:00Z"},
                        },
                        {
                            # Bob (valid > 30d account)
                            "body": "rating: 4\nreliability: 4\ncompat: works\nao_version: 2.2.0",
                            "createdAt": "2026-12-26T10:00:00Z",
                            "author": {"login": "bob", "createdAt": "2025-05-01T00:00:00Z"},
                        },
                    ]
                },
            }
        ]
        res = sync_ratings.aggregate_discussions(discussions, now=now)
        self.assertIn("official/websearch", res)
        r = res["official/websearch"]
        self.assertEqual(r["provider"], "github-discussions")
        self.assertEqual(r["count"], 2)
        self.assertEqual(r["average"], 4.5)
        self.assertEqual(r["breakdown"], {"reliability": 4.5, "quota_value": 4.0, "setup_ease": 5.0})
        self.assertEqual(r["compat_votes"], {"works": 2, "broken": 0, "for_ao_version": "2.2.0"})
        self.assertEqual(r["ratings_ref"], "https://github.com/JazzuLu/agent-offload/discussions/999")

    def test_apply_ratings_to_registry_sets_provider_and_ref(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            off = root / "registry" / "plugins" / "official"
            off.mkdir(parents=True)
            entry = {
                "id": "official/websearch",
                "ratings": {
                    "schema_version": 1,
                    "provider": "none",
                    "average": None,
                    "count": 0,
                    "breakdown": {"reliability": None, "quota_value": None, "setup_ease": None},
                    "compat_votes": {"works": 0, "broken": 0, "for_ao_version": None},
                    "ratings_ref": None,
                },
            }
            (off / "websearch.json").write_text(json.dumps(entry), encoding="utf-8")
            updated = sync_ratings.apply_ratings_to_registry({}, root=root)
            self.assertEqual(updated, 1)
            after = json.loads((off / "websearch.json").read_text(encoding="utf-8"))
            self.assertEqual(after["ratings"]["provider"], "github-discussions")
            self.assertIn("discussions/new", after["ratings"]["ratings_ref"])

    def test_chronological_latest_ao_version_and_spoofed_url_rejected(self) -> None:
        now = dt.datetime(2026, 12, 29, 0, 0, 0, tzinfo=dt.timezone.utc)
        discussions = [
            {
                "title": "[plugin:official/websearch] Rating",
                "url": "https://evil.example.com/phish",
                "comments": {
                    "nodes": [
                        {
                            "body": "rating: 3\ncompat: works\nao_version: 2.1.0",
                            "createdAt": "2026-12-20T10:00:00Z",
                            "author": {"login": "alice", "createdAt": "2024-01-01T00:00:00Z"},
                        },
                        {
                            "body": "rating: 4\ncompat: works\nao_version: 2.2.0",
                            "createdAt": "2026-12-22T10:00:00Z",
                            "author": {"login": "bob", "createdAt": "2024-01-01T00:00:00Z"},
                        },
                        {
                            # Alice updates AFTER Bob -> her 2.2.1 MUST win chronologically!
                            "body": "rating: 5\ncompat: works\nao_version: 2.2.1",
                            "createdAt": "2026-12-28T10:00:00Z",
                            "author": {"login": "alice", "createdAt": "2024-01-01T00:00:00Z"},
                        },
                    ]
                },
            }
        ]
        res = sync_ratings.aggregate_discussions(discussions, now=now)
        r = res["official/websearch"]
        self.assertEqual(r["compat_votes"]["for_ao_version"], "2.2.1")
        self.assertIsNone(r["ratings_ref"])


if __name__ == "__main__":
    unittest.main()
