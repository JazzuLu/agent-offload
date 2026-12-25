#!/usr/bin/env python3
"""Release, version & bilingual docs consistency gate for ``agent-offload`` (100% stdlib).

Mechanically enforces that:
1. ``plugin.json`` version is valid SemVer (``X.Y.Z`` or ``X.Y.Z-pre``).
2. ``scripts/mcp_server.py`` ``SERVER_INFO["version"]`` matches ``plugin.json``.
3. ``CHANGELOG.md`` contains a matching ``## [X.Y.Z]`` section.
4. Bilingual docs (``README.md``, ``README.zh-CN.md``) carry the matching
   ``release-vX.Y.Z`` badge, list every live MCP tool name, and contain zero
   removed legacy MCP tool references (same for ``SKILL.md`` / ``AGENT-INSTALL-PROMPT.md``).
5. When ``--tag`` (or ``GITHUB_REF_TYPE=tag``) is provided, tag equals ``v<version>``.

Also supports:
- ``--extract-notes <tag>`` to print the matching CHANGELOG section for GitHub Release notes.
- ``--install-hook`` to install a local ``.git/hooks/pre-push`` release-gate hook.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import stat
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
MCP_TOOL_NAME_RE = re.compile(r'"name"\s*:\s*"(offload(?:_[a-z]+)?)"')
SHA256_HEX_RE = re.compile(r"^[a-f0-9]{64}$")
SKILL_META_VERSION_RE = re.compile(r'^\s*version:\s*["\']?([^"\'\s]+)["\']?\s*$', re.MULTILINE)
README_INLINE_CURRENT_VER_RE = re.compile(
    r"(?:current\s+version\s*[:：]?\s*|当前版本\s*[:：]?\s*)\*{0,2}v(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\*{0,2}",
    re.IGNORECASE,
)
README_SHIPPED_RANGE_RE = re.compile(
    r"(?:shipped\s*[:：]?\s*|已交付\s*)`?v\d+\.\d+(?:\.\d+)?`?\s*[–—-]\s*`?v(\d+\.\d+(?:\.\d+)?)`?",
    re.IGNORECASE,
)
README_ASSET_IMG_RE = re.compile(r"!\[[^\]]*\]\((docs/assets/[^)\s]+)\)")
STALE_DASHBOARD_ASSET_RE = re.compile(r"dashboard-v\d+\.", re.IGNORECASE)
UI_HARDCODED_BADGE_RE = re.compile(r'"app\.badge"\s*:\s*"v\d+\.\d+')
EXPECTED_MCP_SERVER_NAME = "io.github.JazzuLu/agent-offload"
EXPECTED_MARKETPLACE_NAME = "jazzulu-agent-offload"
EXPECTED_MCP_SCHEMA = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
LEGACY_MCP_TOOLS = (
    "offload_discover",
    "offload_setup",
    "offload_run",
    "offload_fast",
    "offload_start",
    "offload_status",
    "offload_result",
    "offload_cancel",
)

PRE_PUSH_HOOK_SCRIPT = """#!/usr/bin/env bash
# Auto-installed by scripts/check_release.py --install-hook
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
while read -r local_ref local_sha remote_ref remote_sha; do
  case "${remote_ref:-}" in
    refs/tags/v*)
      tag="${remote_ref#refs/tags/}"
      python3 "$ROOT/scripts/check_release.py" --tag "$tag"
      ;;
    refs/heads/chore/release-*)
      python3 "$ROOT/scripts/check_release.py"
      ;;
  esac
done
"""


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


def read_mcp_tool_names(root: pathlib.Path = REPO_ROOT) -> list[str]:
    mcp_path = root / "scripts" / "mcp_server.py"
    if not mcp_path.is_file():
        return []
    text = mcp_path.read_text(encoding="utf-8")
    idx = text.find("TOOLS:")
    if idx == -1:
        idx = text.find("TOOLS =")
    if idx == -1:
        return []
    block = text[idx:]
    end = block.find("\n_STDOUT_LOCK")
    if end != -1:
        block = block[:end]
    return MCP_TOOL_NAME_RE.findall(block)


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


def verify_docs_sync(version: str, root: pathlib.Path = REPO_ROOT) -> list[str]:
    """Verify bilingual READMEs, SKILL.md, and install runbook stay in sync with code & version."""
    checked: list[str] = []
    live_tools = read_mcp_tool_names(root)
    removed_tools = [t for t in LEGACY_MCP_TOOLS if live_tools and t not in live_tools]
    major_minor = ".".join(version.split(".")[:2])

    for readme_name in ("README.md", "README.zh-CN.md"):
        p = root / readme_name
        if not p.is_file():
            continue
        checked.append(readme_name)
        txt = p.read_text(encoding="utf-8")
        expected_badge = f"release-v{version}"
        if expected_badge not in txt:
            raise ValueError(
                f"{readme_name} is out of date: missing release badge {expected_badge!r} for plugin.json={version!r}"
            )
        for m in README_INLINE_CURRENT_VER_RE.finditer(txt):
            found_ver = m.group(1).strip()
            if found_ver != version:
                raise ValueError(
                    f"{readme_name} has stale inline current version v{found_ver} (expected v{version})"
                )
        for m in README_SHIPPED_RANGE_RE.finditer(txt):
            upper = m.group(1).strip()
            if upper not in (version, major_minor):
                raise ValueError(
                    f"{readme_name} has stale shipped roadmap upper bound v{upper} (expected v{version} or v{major_minor})"
                )
        for m in README_ASSET_IMG_RE.finditer(txt):
            rel_asset = m.group(1).strip()
            if STALE_DASHBOARD_ASSET_RE.search(rel_asset):
                raise ValueError(
                    f"{readme_name} references stale versioned dashboard screenshot {rel_asset!r}; use docs/assets/dashboard.png or dashboard-zh.png"
                )
            if not (root / rel_asset).is_file():
                raise ValueError(f"{readme_name} references missing image asset {rel_asset!r}")
        for tool in live_tools:
            if f"`{tool}`" not in txt:
                raise ValueError(f"{readme_name} is missing live MCP tool `{tool}`")
        for old_tool in removed_tools:
            # Allow explicit migration notes mentioning removed tools only on lines with BREAKING/迁移/replaced
            for lineno, line in enumerate(txt.splitlines(), 1):
                if re.search(rf"\b{re.escape(old_tool)}\b", line):
                    low = line.lower()
                    if not any(k in low for k in ("breaking", "removed", "replaced", "migrat", "移除", "替换", "断代", "迁移")):
                        raise ValueError(
                            f"{readme_name}:{lineno} references removed MCP tool {old_tool!r} outside a migration note"
                        )

    skill_path = root / "skills" / "agent-offload" / "SKILL.md"
    if skill_path.is_file():
        checked.append("skills/agent-offload/SKILL.md")
        stxt = skill_path.read_text(encoding="utf-8")
        if f"v{major_minor}" not in stxt:
            raise ValueError(
                f"skills/agent-offload/SKILL.md is out of date: expected 'v{major_minor}' for version {version!r}"
            )
        if stxt.startswith("---\n") or stxt.startswith("---\r\n"):
            fm_parts = stxt.split("---", 2)
            if len(fm_parts) >= 3:
                fm_ver_match = SKILL_META_VERSION_RE.search(fm_parts[1])
                if fm_ver_match and fm_ver_match.group(1).strip() != version:
                    raise ValueError(
                        f"skills/agent-offload/SKILL.md metadata.version={fm_ver_match.group(1)!r} != plugin.json={version!r}"
                    )
        for old_tool in removed_tools:
            if re.search(rf"\b{re.escape(old_tool)}\b", stxt):
                raise ValueError(
                    f"skills/agent-offload/SKILL.md still references removed MCP tool {old_tool!r}"
                )

    install_doc = root / "AGENT-INSTALL-PROMPT.md"
    if install_doc.is_file():
        checked.append("AGENT-INSTALL-PROMPT.md")
        itxt = install_doc.read_text(encoding="utf-8")
        for old_tool in removed_tools:
            if re.search(rf"\b{re.escape(old_tool)}\b", itxt):
                raise ValueError(
                    f"AGENT-INSTALL-PROMPT.md still references removed MCP tool {old_tool!r}"
                )

    ui_py = root / "scripts" / "ui.py"
    if ui_py.is_file():
        checked.append("scripts/ui.py")
        utxt = ui_py.read_text(encoding="utf-8")
        if UI_HARDCODED_BADGE_RE.search(utxt):
            raise ValueError(
                "scripts/ui.py hardcodes a static version in 'app.badge'; load version dynamically from plugin.json"
            )

    return checked


def verify_manifests_sync(
    version: str,
    root: pathlib.Path = REPO_ROOT,
    *,
    check_mcpb_sha256: bool = False,
) -> list[str]:
    """Verify multi-registry manifests (.claude-plugin/* and server.json) when present."""
    checked: list[str] = []

    cc_plugin = root / ".claude-plugin" / "plugin.json"
    if cc_plugin.is_file():
        checked.append(".claude-plugin/plugin.json")
        pdata = json.loads(cc_plugin.read_text(encoding="utf-8"))
        if str(pdata.get("version") or "").strip() != version:
            raise ValueError(
                f".claude-plugin/plugin.json version={pdata.get('version')!r} != plugin.json={version!r}"
            )
        if str(pdata.get("name") or "").strip() != "agent-offload":
            raise ValueError(f".claude-plugin/plugin.json unexpected name={pdata.get('name')!r}")

    cc_market = root / ".claude-plugin" / "marketplace.json"
    if cc_market.is_file():
        checked.append(".claude-plugin/marketplace.json")
        mdata = json.loads(cc_market.read_text(encoding="utf-8"))
        if str(mdata.get("name") or "").strip() != EXPECTED_MARKETPLACE_NAME:
            raise ValueError(
                f".claude-plugin/marketplace.json name={mdata.get('name')!r} != {EXPECTED_MARKETPLACE_NAME!r}"
            )
        meta_ver = str((mdata.get("metadata") or {}).get("version") or "").strip()
        if meta_ver != version:
            raise ValueError(
                f".claude-plugin/marketplace.json metadata.version={meta_ver!r} != plugin.json={version!r}"
            )
        plugins = mdata.get("plugins") or []
        if not plugins or str(plugins[0].get("version") or "").strip() != version:
            raise ValueError(
                f".claude-plugin/marketplace.json plugins[0].version mismatch against plugin.json={version!r}"
            )

    server_path = root / "server.json"
    if server_path.is_file():
        checked.append("server.json")
        sdata = json.loads(server_path.read_text(encoding="utf-8"))
        if sdata.get("$schema") != EXPECTED_MCP_SCHEMA:
            raise ValueError(f"server.json $schema={sdata.get('$schema')!r} != {EXPECTED_MCP_SCHEMA!r}")
        if sdata.get("name") != EXPECTED_MCP_SERVER_NAME:
            raise ValueError(f"server.json name={sdata.get('name')!r} != {EXPECTED_MCP_SERVER_NAME!r}")
        if str(sdata.get("version") or "").strip() != version:
            raise ValueError(f"server.json version={sdata.get('version')!r} != plugin.json={version!r}")
        desc = str(sdata.get("description") or "")
        if not (1 <= len(desc) <= 100):
            raise ValueError(f"server.json description length={len(desc)} exceeds MCP schema 1..100 limit")
        packages = sdata.get("packages") or []
        if not packages:
            raise ValueError("server.json must declare at least one package entry")
        pkg = packages[0]
        if pkg.get("registryType") != "mcpb":
            raise ValueError(f"server.json packages[0].registryType={pkg.get('registryType')!r} != 'mcpb'")
        if "registryBaseUrl" in pkg:
            raise ValueError("server.json MCPB packages must not set 'registryBaseUrl' (rejected by MCP Registry)")
        if str(pkg.get("version") or "").strip() != version:
            raise ValueError(f"server.json packages[0].version={pkg.get('version')!r} != plugin.json={version!r}")
        expected_suffix = f"/releases/download/v{version}/agent-offload-v{version}.mcpb"
        ident = str(pkg.get("identifier") or "")
        if not ident.endswith(expected_suffix):
            raise ValueError(f"server.json packages[0].identifier={ident!r} must end with {expected_suffix!r}")
        declared_sha = str(pkg.get("fileSha256") or "")
        if not SHA256_HEX_RE.match(declared_sha):
            raise ValueError(f"server.json packages[0].fileSha256={declared_sha!r} is not a 64-char lowercase hex SHA-256")
        if check_mcpb_sha256:
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
            import build_mcpb as _build_mcpb

            actual_sha = _build_mcpb.compute_mcpb_sha256(root)
            if declared_sha != actual_sha:
                raise ValueError(
                    f"server.json fileSha256={declared_sha} != live deterministic MCPB sha256={actual_sha} "
                    "(run `python3 scripts/build_mcpb.py --sync-server-json`)"
                )

    return checked


def install_pre_push_hook(root: pathlib.Path = REPO_ROOT, *, force: bool = False) -> pathlib.Path:
    """Install a local `.git/hooks/pre-push` hook that runs `check_release.py` on release pushes/tags.

    Refuses to overwrite an existing pre-push hook that was not installed by this
    script unless ``force=True`` (or the ``--force`` CLI flag) is given.
    """
    git_dir_marker = root / ".git"
    if git_dir_marker.is_file():
        raw = git_dir_marker.read_text(encoding="utf-8").strip()
        if raw.startswith("gitdir:"):
            gd = pathlib.Path(raw.split(":", 1)[1].strip())
            if not gd.is_absolute():
                gd = (root / gd).resolve()
            commondir_file = gd / "commondir"
            if commondir_file.is_file():
                cd = pathlib.Path(commondir_file.read_text(encoding="utf-8").strip())
                git_dir = (gd / cd).resolve() if not cd.is_absolute() else cd
            else:
                git_dir = gd
        else:
            raise ValueError(f"Unexpected .git file format: {raw!r}")
    elif git_dir_marker.is_dir():
        git_dir = git_dir_marker
    else:
        raise ValueError(f"Not a git repository: {root}")
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-push"
    if hook_path.exists():
        try:
            existing = hook_path.read_text(encoding="utf-8")
        except OSError:
            existing = ""
        if "check_release.py" not in existing and not force:
            raise FileExistsError(
                f"{hook_path} already exists and is not an agent-offload release-gate hook; "
                "re-run with --force to overwrite it"
            )
    hook_path.write_text(PRE_PUSH_HOOK_SCRIPT, encoding="utf-8")
    hook_path.chmod(hook_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook_path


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

    verify_docs_sync(plugin_ver, root)

    effective_tag = tag
    if effective_tag is None and os.environ.get("GITHUB_REF_TYPE") == "tag":
        effective_tag = os.environ.get("GITHUB_REF_NAME")

    verify_manifests_sync(plugin_ver, root, check_mcpb_sha256=bool(effective_tag))

    if effective_tag:
        expected = f"v{plugin_ver}"
        if effective_tag != expected:
            raise ValueError(
                f"Tag mismatch: git tag is {effective_tag!r}, expected {expected!r} (from plugin.json)"
            )

    return {"version": plugin_ver, "tag": effective_tag or f"v{plugin_ver}"}


def main() -> int:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import platform_io as _platform_io

    _platform_io.configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Verify agent-offload release version, changelog & docs sync")
    parser.add_argument("--tag", default=None, help="Git tag to verify against (e.g. v1.6.0)")
    parser.add_argument(
        "--extract-notes",
        default=None,
        help="Print the CHANGELOG.md body for the given version or v-tag",
    )
    parser.add_argument(
        "--install-hook",
        action="store_true",
        help="Install local .git/hooks/pre-push release-gate hook",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="With --install-hook: overwrite an existing non-agent-offload pre-push hook",
    )
    args = parser.parse_args()

    try:
        if args.install_hook:
            hp = install_pre_push_hook(force=args.force)
            print(f"RELEASE_HOOK_INSTALLED path={hp}")
            return 0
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
