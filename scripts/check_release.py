#!/usr/bin/env python3
"""Release & version consistency gate for ``agent-offload`` (100% stdlib).

Mechanically enforces that:
1. ``plugin.json`` version is valid SemVer (``X.Y.Z`` or ``X.Y.Z-pre``).
2. ``scripts/mcp_server.py`` ``SERVER_INFO["version"]`` matches ``plugin.json``.
3. ``CHANGELOG.md`` contains a matching ``## [X.Y.Z]`` section.
4. When ``--tag`` (or ``GITHUB_REF_TYPE=tag``) is provided, tag equals ``v<version>``.

Also supports ``--extract-notes <tag>`` to print the matching CHANGELOG section
for GitHub Release notes.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def read_plugin_version(root: pathlib.Path = REPO_ROOT) -> str:
    data = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    ver = str(data.get("version") or "").strip()
    if not SEMVER_RE.match(ver):
        raise ValueError(f"plugin.json version {ver!r} is not valid SemVer (X.Y.Z)")
    return ver


def read_mcp_version(root: pathlib.Path = REPO_ROOT) -> str:
    text = (root / "scripts" / "mcp_server.py").read_text(encoding="utf-8")
    m = re.search(r'SERVER_INFO\s*=\s*\{[^}]*"version"\s*:\s*"([^"]+)"', text)
    if not m:
        raise ValueError("Could not find SERVER_INFO['version'] in scripts/mcp_server.py")
    return m.group(1).strip()


def extract_changelog_section(version: str, root: pathlib.Path = REPO_ROOT) -> str | None:
    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        return None
    lines = changelog.read_text(encoding="utf-8").splitlines()
    header_re = re.compile(rf"^##\s+\[?v?{re.escape(version)}(?:\]|(?![0-9A-Za-z.-]))(?:\s|$|—|-)")
    start: int | None = None
    for idx, line in enumerate(lines):
        if header_re.match(line.strip()):
            start = idx + 1
            break
    if start is None:
        return None
    end = len(lines)
    for idx in range(start, len(lines)):
        if lines[idx].startswith("## "):
            end = idx
            break
    body = "\n".join(lines[start:end]).strip()
    return body or None


def verify_release(*, tag: str | None = None, root: pathlib.Path = REPO_ROOT) -> dict[str, str]:
    plugin_ver = read_plugin_version(root)
    mcp_ver = read_mcp_version(root)
    if plugin_ver != mcp_ver:
        raise ValueError(
            f"Version mismatch: plugin.json={plugin_ver!r} vs scripts/mcp_server.py={mcp_ver!r}"
        )

    notes = extract_changelog_section(plugin_ver, root)
    if notes is None:
        raise ValueError(
            f"CHANGELOG.md is missing a '## [{plugin_ver}]' section for version {plugin_ver}"
        )

    effective_tag = tag
    if effective_tag is None and os.environ.get("GITHUB_REF_TYPE") == "tag":
        effective_tag = os.environ.get("GITHUB_REF_NAME")

    if effective_tag:
        expected = f"v{plugin_ver}"
        if effective_tag != expected:
            raise ValueError(
                f"Tag mismatch: git tag is {effective_tag!r}, expected {expected!r} (from plugin.json)"
            )

    return {"version": plugin_ver, "tag": effective_tag or f"v{plugin_ver}"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify agent-offload release version & changelog")
    parser.add_argument("--tag", default=None, help="Git tag to verify against (e.g. v1.3.0)")
    parser.add_argument(
        "--extract-notes",
        default=None,
        help="Print the CHANGELOG.md body for the given version or v-tag",
    )
    args = parser.parse_args()

    try:
        if args.extract_notes:
            ver = args.extract_notes.lstrip("v")
            notes = extract_changelog_section(ver)
            if not notes:
                raise ValueError(f"No CHANGELOG.md section found for {args.extract_notes!r}")
            print(notes)
            return 0
        info = verify_release(tag=args.tag)
        print(f"RELEASE_CHECK_OK version={info['version']} tag={info['tag']}")
        return 0
    except Exception as exc:
        print(f"RELEASE_CHECK_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
