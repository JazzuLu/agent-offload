"""Schema, governance, determinism & .mcpb inclusion tests for Issue #208 (registry/)."""

from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_mcpb  # noqa: E402
import build_registry as br  # noqa: E402
import plugin_registry as pr  # noqa: E402


def _make_community_entry(pid: str = "community/alice/sql-reviewer", **overrides) -> dict:
    entry = {
        "schema_version": 1,
        "api_version": "2.0",
        "id": pid,
        "version": "1.0.0",
        "license": "MIT",
        "kind": "role",
        "subtype": "reviewer",
        "origin": "community",
        "verification": "community-audited",
        "status": "stable",
        "commit_sha": "a" * 40,
        "tree_sha256": "b" * 64,
        "name": {"en": "SQL Reviewer"},
        "summary": {"en": "Audits SQL migrations and indexes."},
        "provides": ["role.declarative"],
        "trust_tier": "read",
        "billing_hint": "local-free",
        "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
        "transport": {"type": "declarative-role", "entry": "role.md"},
        "ratings": copy.deepcopy(br.DEFAULT_RATINGS_SLOT),
    }
    entry.update(overrides)
    return entry


class RegistryCatalogTests(unittest.TestCase):
    def test_live_registry_check_and_dual_run_determinism(self) -> None:
        res = br.sync_registry(REPO_ROOT, check=True)
        self.assertTrue(res["ok"])
        counts = res["counts"]
        self.assertEqual(counts["by_origin"]["builtin"], 23)
        self.assertEqual(counts["by_origin"]["official"], 10)
        self.assertEqual(counts["featured_series"], 3)

        # Dual-run byte-for-byte determinism
        r1 = br.render_registry_json(br.compile_registry(REPO_ROOT))
        r2 = br.render_registry_json(br.compile_registry(REPO_ROOT))
        self.assertEqual(r1, r2)

        # JSON schema file parses cleanly
        schema = json.loads((REPO_ROOT / "registry" / "schema" / "registry-entry.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["type"], "object")
        self.assertIn("ratings", schema["required"])

    def test_builtin_manifests_and_official_previews_match_runtime_loader(self) -> None:
        builtins = pr.load_builtin_plugins(REPO_ROOT)
        self.assertEqual(len(builtins), 23)
        self.assertIn("builtin/grok-cli", builtins)
        self.assertIn("builtin/ux-ui-reviewer", builtins)
        self.assertIn("builtin/pack-spec-review", builtins)

        compiled = br.compile_registry(REPO_ROOT)
        by_id = {p["id"]: p for p in compiled["plugins"]}
        for preview_official in (
            "official/grok-bot",
            "official/magpie-bridge",
            "official/muse",
            "official/gemini-app",
            "official/pack-free-quota-personal-agents",
            "official/websearch",
            "official/role-python-core",
            "official/role-security-yagni",
            "official/role-dx-advocate",
            "official/role-deep-research-desk",
        ):
            self.assertIn(preview_official, by_id)
            self.assertEqual(by_id[preview_official]["status"], "preview")
            self.assertEqual(by_id[preview_official]["source_repo"], "JazzuLu/agent-offload-plugins")
            self.assertRegex(by_id[preview_official]["commit_sha"], r"^[0-9a-f]{40}$")
            self.assertRegex(by_id[preview_official]["tree_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(by_id[preview_official]["ratings"]["provider"], "github-discussions")

    def test_governance_rejects_floating_refs_namespace_hijack_broken_packs_and_missing_fields(self) -> None:
        def _setup_mini_registry(base: pathlib.Path) -> pathlib.Path:
            for sub in ("builtin", "official", "community"):
                (base / "registry" / "plugins" / sub).mkdir(parents=True, exist_ok=True)
            # Copy one valid builtin so builtin dir is valid
            sample = (REPO_ROOT / "registry" / "plugins" / "builtin" / "researcher.json").read_text(encoding="utf-8")
            (base / "registry" / "plugins" / "builtin" / "researcher.json").write_text(sample, encoding="utf-8")
            return base

        # 1) Valid community entry compiles cleanly
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            (root / "registry" / "plugins" / "community" / "alice-sql.json").write_text(
                json.dumps(_make_community_entry()), encoding="utf-8"
            )
            compiled = br.compile_registry(root)
            self.assertEqual(compiled["counts"]["total"], 2)

        # 2) Floating ref rejected on stable community plugin
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            bad = _make_community_entry(commit_sha="main")
            (root / "registry" / "plugins" / "community" / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("40-char immutable commit_sha", str(ctx.exception))

        # 3) Namespace hijack (community/ dir declaring official/*) rejected
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            bad = _make_community_entry(pid="official/spoofed")
            (root / "registry" / "plugins" / "community" / "spoof.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("NAMESPACE_HIJACK_BLOCKED", str(ctx.exception))

        # 4) Missing SPDX license & missing ratings slot rejected
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            bad = _make_community_entry()
            bad.pop("license")
            bad.pop("ratings")
            (root / "registry" / "plugins" / "community" / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("license", str(ctx.exception))
            self.assertIn("ratings", str(ctx.exception))

        # 5) Broken pack member reference rejected
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            bad_pack = _make_community_entry(
                pid="community/alice/bad-pack",
                kind="pack",
                subtype="bundle",
                provides=["pack.bundle"],
                transport={"type": "declarative-pack", "members": ["builtin/nonexistent"]},
            )
            (root / "registry" / "plugins" / "community" / "bad-pack.json").write_text(json.dumps(bad_pack), encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("unknown member", str(ctx.exception))

        # 6) Duplicate plugin ID rejected
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            e = json.dumps(_make_community_entry())
            (root / "registry" / "plugins" / "community" / "a.json").write_text(e, encoding="utf-8")
            (root / "registry" / "plugins" / "community" / "b.json").write_text(e, encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("duplicate plugin id", str(ctx.exception))

        # 7) Spoofed verification tier or non-SPDX license rejected
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            bad = _make_community_entry(verification="official", license="n/a")
            (root / "registry" / "plugins" / "community" / "spoof-v.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("verification", str(ctx.exception))
            self.assertIn("SPDX", str(ctx.exception))

        # 8) Pack self-reference and mutual A <-> B cycle rejected
        with tempfile.TemporaryDirectory() as td:
            root = _setup_mini_registry(pathlib.Path(td))
            pa = _make_community_entry(
                pid="community/alice/pack-a",
                kind="pack",
                subtype="bundle",
                provides=["pack.bundle"],
                transport={"type": "declarative-pack", "members": ["community/alice/pack-b"]},
            )
            pb = _make_community_entry(
                pid="community/alice/pack-b",
                kind="pack",
                subtype="bundle",
                provides=["pack.bundle"],
                transport={"type": "declarative-pack", "members": ["community/alice/pack-a"]},
            )
            (root / "registry" / "plugins" / "community" / "pack-a.json").write_text(json.dumps(pa), encoding="utf-8")
            (root / "registry" / "plugins" / "community" / "pack-b.json").write_text(json.dumps(pb), encoding="utf-8")
            with self.assertRaises(br.RegistryBuildError) as ctx:
                br.compile_registry(root)
            self.assertIn("pack cycle detected", str(ctx.exception))

        # 9) registry/dist/index.json MUST NOT be ignored by .gitignore
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn("\ndist/\n", "\n" + gitignore + "\n")
        self.assertIn("/dist/", gitignore)

    def test_mcpb_includes_builtin_manifests_deterministically_and_excludes_dev_artifacts(self) -> None:
        files = dict(build_mcpb.collect_runtime_files(REPO_ROOT))
        builtin_arcnames = sorted(k for k in files if k.startswith("registry/plugins/builtin/"))
        self.assertEqual(len(builtin_arcnames), 23)
        self.assertIn("registry/plugins/builtin/ux-ui-reviewer.json", builtin_arcnames)
        self.assertIn("registry/plugins/builtin/grok-cli.json", builtin_arcnames)

        # Must NOT include official/ previews, dist/index.json, or build_registry.py
        self.assertFalse(any(k.startswith("registry/plugins/official/") for k in files))
        self.assertNotIn("registry/dist/index.json", files)
        self.assertNotIn("scripts/build_registry.py", files)

        # Byte-for-byte deterministic ZIP_STORED .mcpb build
        b1, sha1, _f1 = build_mcpb.build_mcpb_bytes(REPO_ROOT)
        b2, sha2, _f2 = build_mcpb.build_mcpb_bytes(REPO_ROOT)
        self.assertEqual(sha1, sha2)
        self.assertEqual(hashlib.sha256(b1).hexdigest(), sha1)


if __name__ == "__main__":
    unittest.main()
