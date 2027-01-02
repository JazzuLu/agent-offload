#!/usr/bin/env python3
"""Deterministic compiler & CI schema gate for ``registry/dist/index.json``.

Implements Issue #208 (M1-2) per docs/specs/plugins/01-plugin-protocol-and-isolation.md
and 03-marketplace-governance-and-ratings.md.

Architectural invariants:
- 100% Python 3.10+ stdlib + ``platform_io`` + ``plugin_registry`` ONLY (leaf module).
- Dual-run byte-for-byte deterministic (no timestamps in generated ``index.json``).
- Enforces namespace-directory alignment, immutable pinning on installable community/official
  entries, SPDX license, reserved Layer-2 ``ratings`` slot, and valid pack member references.

CLI:
    python3 scripts/build_registry.py          # compile registry/dist/index.json
    python3 scripts/build_registry.py --check  # fail-closed CI determinism & schema check
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from typing import Any

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import platform_io  # noqa: E402
import plugin_registry as pr  # noqa: E402

REPO_ROOT = SCRIPTS_DIR.parent
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SPDX_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9.+-]*(?:\s+(?:OR|AND|WITH)\s+[A-Za-z0-9][A-Za-z0-9.+-]*)*$"
)
_BANNED_NON_SPDX = frozenset({"none", "n/a", "na", "unknown", "tbd", "proprietary"})

DEFAULT_RATINGS_SLOT: dict[str, Any] = {
    "schema_version": 1,
    "provider": "none",
    "average": None,
    "count": 0,
    "breakdown": {
        "reliability": None,
        "quota_value": None,
        "setup_ease": None,
    },
    "compat_votes": {
        "works": 0,
        "broken": 0,
        "for_ao_version": None,
    },
    "ratings_ref": None,
}

DIR_TO_ORIGIN = {
    "builtin": ("builtin", frozenset({"builtin"})),
    "official": ("official", frozenset({"official"})),
    "community": ("community", frozenset({"community-audited", "unverified"})),
}


class RegistryBuildError(Exception):
    """Raised when registry compilation or validation fails."""


def _validate_ratings_slot(entry: dict[str, Any], rel: str) -> list[str]:
    errs: list[str] = []
    ratings = entry.get("ratings")
    if not isinstance(ratings, dict):
        return [f"{rel}: missing required reserved 'ratings' object"]
    if ratings.get("schema_version") != 1:
        errs.append(f"{rel}: ratings.schema_version must be 1")
    provider = ratings.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        errs.append(f"{rel}: ratings.provider must be a non-empty string (e.g. 'none')")
    if not isinstance(ratings.get("count"), int) or isinstance(ratings.get("count"), bool) or ratings["count"] < 0:
        errs.append(f"{rel}: ratings.count must be a non-negative integer")
    bd = ratings.get("breakdown")
    if not isinstance(bd, dict) or not {"reliability", "quota_value", "setup_ease"}.issubset(bd.keys()):
        errs.append(f"{rel}: ratings.breakdown must include reliability, quota_value, setup_ease")
    cv = ratings.get("compat_votes")
    if not isinstance(cv, dict) or not {"works", "broken", "for_ao_version"}.issubset(cv.keys()):
        errs.append(f"{rel}: ratings.compat_votes must include works, broken, for_ao_version")
    return errs


def validate_registry_entry(
    entry: Any,
    *,
    expected_dir_origin: str,
    rel_label: str,
) -> list[str]:
    """Validate a single registry plugin JSON entry against Spec 01 & Spec 03 governance."""
    errors: list[str] = []
    if not isinstance(entry, dict):
        return [f"{rel_label}: entry must be a JSON object"]

    res = pr.validate_manifest(entry)
    for err in res["errors"]:
        errors.append(f"{rel_label}: {err}")

    pid = entry.get("id")
    if isinstance(pid, str) and pr.validate_plugin_id(pid):
        expected_prefix = f"{expected_dir_origin}/"
        if not pid.startswith(expected_prefix):
            errors.append(
                f"{rel_label}: [NAMESPACE_HIJACK_BLOCKED] entry under registry/plugins/{expected_dir_origin}/ "
                f"must declare id starting with {expected_prefix!r}, got {pid!r}"
            )
        if entry.get("origin") != expected_dir_origin:
            errors.append(f"{rel_label}: origin must match directory ({expected_dir_origin!r})")

    allowed_verifs = DIR_TO_ORIGIN[expected_dir_origin][1]
    verif = entry.get("verification")
    if verif not in allowed_verifs:
        errors.append(
            f"{rel_label}: verification must be one of {sorted(allowed_verifs)} for {expected_dir_origin}/, got {verif!r}"
        )

    lic = entry.get("license")
    if isinstance(lic, str) and lic.strip():
        if lic.strip().lower() in _BANNED_NON_SPDX or not _SPDX_RE.match(lic.strip()):
            errors.append(f"{rel_label}: license must be a valid SPDX identifier, got {lic!r}")

    if entry.get("kind") == "pack":
        t = entry.get("transport") if isinstance(entry.get("transport"), dict) else {}
        if t.get("type") != "declarative-pack":
            errors.append(f"{rel_label}: kind='pack' must use transport.type='declarative-pack'")

    status = entry.get("status")
    if status not in pr.VALID_STATUSES:
        errors.append(f"{rel_label}: status must be one of {sorted(pr.VALID_STATUSES)}")

    # Immutable pinning gate for installable external entries (Spec 03 §2.2)
    if expected_dir_origin in ("official", "community") and status in ("stable", "preview"):
        csha = entry.get("commit_sha")
        tsha = entry.get("tree_sha256")
        if not isinstance(csha, str) or not _SHA40_RE.match(csha):
            errors.append(
                f"{rel_label}: installable {expected_dir_origin} plugin (status={status}) "
                "must pin a 40-char immutable commit_sha (floating refs forbidden)"
            )
        if not isinstance(tsha, str) or not _SHA256_RE.match(tsha):
            errors.append(
                f"{rel_label}: installable {expected_dir_origin} plugin (status={status}) "
                "must pin a 64-char tree_sha256 digest"
            )

    if status == "yanked_security":
        if not isinstance(entry.get("yank_reason"), str) or not entry["yank_reason"].strip():
            errors.append(f"{rel_label}: status='yanked_security' requires non-empty yank_reason")

    if "breaking" in entry and not isinstance(entry["breaking"], bool):
        errors.append(f"{rel_label}: breaking must be a boolean")
    if "breaking_notes" in entry and entry["breaking_notes"] is not None:
        bn = entry["breaking_notes"]
        if not (isinstance(bn, str) and bn.strip()) and not (
            isinstance(bn, dict) and any(isinstance(v, str) and v.strip() for v in bn.values())
        ):
            errors.append(f"{rel_label}: breaking_notes must be a non-empty string or localized object")
    if "auth_migration" in entry and entry["auth_migration"] is not None:
        am = entry["auth_migration"]
        if not isinstance(am, dict) or not isinstance(am.get("from"), str) or not isinstance(am.get("to"), str):
            errors.append(f"{rel_label}: auth_migration must be an object with string 'from' and 'to'")
    if "release_notes_url" in entry and entry["release_notes_url"] is not None:
        rnu = entry["release_notes_url"]
        if not isinstance(rnu, str) or not rnu.startswith("https://"):
            errors.append(f"{rel_label}: release_notes_url must start with https://")
    if "yanked_versions" in entry:
        yv = entry["yanked_versions"]
        if not isinstance(yv, list) or not all(isinstance(v, str) and v.strip() for v in yv):
            errors.append(f"{rel_label}: yanked_versions must be a list of non-empty version strings")

    if expected_dir_origin in ("builtin", "official"):
        for field in ("name", "summary"):
            val = entry.get(field)
            if isinstance(val, dict) and (not isinstance(val.get("zh"), str) or not val["zh"].strip()):
                errors.append(f"{rel_label}: {expected_dir_origin} entries require bilingual {field}.zh")

    errors.extend(_validate_ratings_slot(entry, rel_label))
    return errors


def compile_registry(root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    """Read, validate, and compile ``registry/plugins/{builtin,official,community}/*.json``."""
    plugins_root = root / "registry" / "plugins"
    if not plugins_root.is_dir():
        raise RegistryBuildError(f"Missing registry plugins directory: {plugins_root}")

    errors: list[str] = []
    seen: dict[str, dict[str, Any]] = {}

    for sub_name, (expected_origin, _default_verif) in DIR_TO_ORIGIN.items():
        sub_dir = plugins_root / sub_name
        if not sub_dir.is_dir():
            if sub_name in ("builtin", "official"):
                errors.append(f"Missing required directory: registry/plugins/{sub_name}/")
            continue
        for jf in sorted(sub_dir.glob("*.json")):
            rel = f"registry/plugins/{sub_name}/{jf.name}"
            if jf.is_symlink():
                errors.append(f"{rel}: symlinks are forbidden in registry/")
                continue
            try:
                raw = json.loads(jf.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"{rel}: invalid JSON ({exc})")
                continue

            entry_errs = validate_registry_entry(raw, expected_dir_origin=expected_origin, rel_label=rel)
            if entry_errs:
                errors.extend(entry_errs)
                continue

            pid = raw["id"]
            if pid in seen:
                errors.append(f"{rel}: duplicate plugin id {pid!r}")
                continue

            normalized = dict(raw)
            normalized["url_slug"] = pr.plugin_url_slug(pid)
            normalized["encoded_id"] = pr.encode_plugin_id(pid)
            seen[pid] = normalized

    # Cross-entry pack member reference & cycle detection (DFS)
    pack_graph: dict[str, list[str]] = {}
    for pid, entry in sorted(seen.items()):
        transport = entry.get("transport") if isinstance(entry.get("transport"), dict) else {}
        if entry.get("kind") == "pack" and transport.get("type") == "declarative-pack":
            members = list(transport.get("members", []))
            pack_graph[pid] = members
            for member_id in members:
                if member_id == pid:
                    errors.append(f"pack {pid!r} cannot reference itself")
                elif member_id not in seen:
                    errors.append(f"pack {pid!r} references unknown member {member_id!r}")

    visited: set[str] = set()
    in_stack: set[str] = set()

    def _dfs(node: str, trail: list[str]) -> None:
        visited.add(node)
        in_stack.add(node)
        for nxt in pack_graph.get(node, []):
            if nxt == node or nxt not in pack_graph:
                continue
            if nxt in in_stack:
                cycle = " -> ".join(trail + [nxt])
                errors.append(f"pack cycle detected: {cycle}")
            elif nxt not in visited:
                _dfs(nxt, trail + [nxt])
        in_stack.remove(node)

    for pnode in sorted(pack_graph):
        if pnode not in visited:
            _dfs(pnode, [pnode])

    if errors:
        raise RegistryBuildError("Registry validation failed:\n- " + "\n- ".join(errors))

    sorted_plugins = [seen[k] for k in sorted(seen.keys())]

    # Verify via plugin_registry.parse_registry_payload as a second-layer check
    pr.parse_registry_payload({"schema_version": 1, "plugins": sorted_plugins}, source_tier="official")

    by_kind: dict[str, int] = {}
    by_origin: dict[str, int] = {}
    by_status: dict[str, int] = {}
    featured_series: list[str] = []
    for p in sorted_plugins:
        k = str(p["kind"])
        o = str(p["origin"])
        s = str(p["status"])
        by_kind[k] = by_kind.get(k, 0) + 1
        by_origin[o] = by_origin.get(o, 0) + 1
        by_status[s] = by_status.get(s, 0) + 1
        t = p.get("transport") if isinstance(p.get("transport"), dict) else {}
        if p.get("kind") == "pack" and t.get("featured_series") is True:
            featured_series.append(p["id"])

    return {
        "schema_version": 1,
        "api_version": pr.CURRENT_API_VERSION,
        "counts": {
            "total": len(sorted_plugins),
            "by_kind": dict(sorted(by_kind.items())),
            "by_origin": dict(sorted(by_origin.items())),
            "by_status": dict(sorted(by_status.items())),
            "featured_series": len(featured_series),
        },
        "featured_series": sorted(featured_series),
        "plugins": sorted_plugins,
    }


def render_registry_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def sync_registry(root: pathlib.Path = REPO_ROOT, *, check: bool = False) -> dict[str, Any]:
    """Compile and either write or verify ``registry/dist/index.json``."""
    payload = compile_registry(root)
    rendered = render_registry_json(payload)
    out_path = root / "registry" / "dist" / "index.json"

    if check:
        if not out_path.is_file():
            raise RegistryBuildError(f"Missing compiled registry index: {out_path}")
        actual = out_path.read_text(encoding="utf-8")
        if actual != rendered:
            raise RegistryBuildError(
                "registry/dist/index.json is out of sync with registry/plugins/. "
                "Run `python3 scripts/build_registry.py`."
            )
        return {"ok": True, "mode": "check", "path": str(out_path), "counts": payload["counts"]}

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".json.tmp")
    try:
        tmp_path.write_text(rendered, encoding="utf-8", newline="\n")
        platform_io.atomic_replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return {"ok": True, "mode": "write", "path": str(out_path), "counts": payload["counts"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile or verify agent-offload canonical plugin registry.")
    parser.add_argument("--check", action="store_true", help="Fail-closed CI check without modifying disk")
    parser.add_argument("--root", default=None, help="Override repository root directory")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root).resolve() if args.root else REPO_ROOT
    try:
        res = sync_registry(root, check=bool(args.check))
        c = res["counts"]
        print(
            f"[build_registry] OK ({res['mode']}): {c['total']} plugins "
            f"(builtin={c['by_origin'].get('builtin', 0)}, "
            f"official={c['by_origin'].get('official', 0)}, "
            f"community={c['by_origin'].get('community', 0)}, "
            f"featured_series={c['featured_series']})"
        )
        return 0
    except (RegistryBuildError, pr.PluginError) as exc:
        print(f"[build_registry] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
