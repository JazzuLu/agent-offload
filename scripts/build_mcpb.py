#!/usr/bin/env python3
"""Deterministic, zero-dependency MCP Bundle (.mcpb) packager for agent-offload.

Builds a cross-platform, byte-for-byte deterministic ``.mcpb`` ZIP archive
(``manifest_version: "0.3"``, ``server.type: "python"``) containing only the
runtime files needed by ``scripts/mcp_server.py`` (excluding ``server.json``,
``tests/``, ``docs/``, and ``.git/`` so ``server.json`` can safely pin the
bundle's exact ``fileSha256`` with zero chicken-and-egg cycle).

CLI:
    python3 scripts/build_mcpb.py --output dist/agent-offload-v1.8.1.mcpb
    python3 scripts/build_mcpb.py --sha256-only
    python3 scripts/build_mcpb.py --sync-server-json
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import pathlib
import sys
import zipfile
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MCP_SCHEMA_URL = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
MCP_SERVER_NAME = "io.github.JazzuLu/agent-offload"
MCP_SERVER_TITLE = "Agent Offload"
MCP_SERVER_DESCRIPTION = (
    "Brain-Hands task offloading MCP server (3 tools): delegate scans, reviews & edits to cheap workers."
)
REPO_URL = "https://github.com/JazzuLu/agent-offload"
GITHUB_REPO_ID = "1490774159"

# Fixed ZIP metadata for deterministic SHA-256 across Linux, macOS, and Windows.
FIXED_ZIP_DATE = (2025, 1, 1, 0, 0, 0)
FIXED_UNIX_FILE_ATTR = 0o100644 << 16

TEXT_EXTENSIONS = frozenset({".py", ".ts", ".md", ".json", ".txt"})
TEXT_BASENAMES = frozenset({"LICENSE"})

# Explicit runtime-only allowlist (excludes server.json, tests/, docs/, dev packagers).
RUNTIME_ROOT_FILES = (
    "LICENSE",
    "README.md",
    "agents.json",
    "hooks.json",
    "plugin.json",
)
RUNTIME_GLOBS = (
    ("hooks", "*.json"),
    ("registry/plugins/builtin", "*.json"),
    ("rules", "*.md"),
    ("scenes", "*.md"),
    ("scripts", "*.py"),
    ("scripts", "*.ts"),
    ("skills/agent-offload", "SKILL.md"),
)
EXCLUDED_SCRIPT_NAMES = frozenset({"build_mcpb.py", "build_registry.py", "sync_docs_ssot.py", "check_release.py"})


def _read_plugin_meta(root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    data = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    ver = str(data.get("version") or "").strip()
    if not ver:
        raise ValueError("plugin.json is missing a non-empty 'version'")
    return data


def build_mcpb_manifest(version: str, description: str = MCP_SERVER_DESCRIPTION) -> dict[str, Any]:
    """Return the MCPB v0.3 manifest.json object for agent-offload."""
    return {
        "manifest_version": "0.3",
        "name": "agent-offload",
        "display_name": MCP_SERVER_TITLE,
        "version": version,
        "description": description,
        "author": {
            "name": "JazzuLu",
            "url": "https://github.com/JazzuLu",
        },
        "repository": {
            "type": "git",
            "url": REPO_URL,
        },
        "homepage": REPO_URL,
        "license": "MIT",
        "server": {
            "type": "python",
            "entry_point": "scripts/mcp_server.py",
            "mcp_config": {
                "command": "python3",
                "args": [
                    "${__dirname}/scripts/mcp_server.py",
                ],
                "env": {
                    "PYTHONPATH": "${__dirname}/scripts",
                },
                "platform_overrides": {
                    "win32": {
                        "command": "python",
                    },
                },
            },
        },
        "compatibility": {
            "platforms": ["darwin", "linux", "win32"],
            "runtimes": {
                "python": ">=3.10",
            },
        },
    }


def collect_runtime_files(root: pathlib.Path = REPO_ROOT) -> list[tuple[str, pathlib.Path]]:
    """Collect sorted (posix_arcname, path) tuples for the runtime MCPB bundle."""
    entries: dict[str, pathlib.Path] = {}
    for rel in RUNTIME_ROOT_FILES:
        p = root / rel
        if p.is_symlink():
            raise ValueError(f"Refusing to pack symlinked runtime file: {rel}")
        if p.is_file():
            entries[rel] = p

    for subdir, pattern in RUNTIME_GLOBS:
        base = root / subdir
        if base.is_symlink():
            raise ValueError(f"Refusing to pack symlinked runtime directory: {subdir}")
        if not base.is_dir():
            continue
        for p in sorted(base.glob(pattern)):
            if p.is_symlink():
                raise ValueError(f"Refusing to pack symlinked runtime file: {p.relative_to(root).as_posix()}")
            if not p.is_file():
                continue
            if subdir == "scripts" and p.name in EXCLUDED_SCRIPT_NAMES:
                continue
            arcname = p.relative_to(root).as_posix()
            entries[arcname] = p

    return sorted(entries.items(), key=lambda item: item[0])


def _read_normalized_bytes(path: pathlib.Path) -> bytes:
    raw = path.read_bytes()
    if path.suffix.lower() in TEXT_EXTENSIONS or path.name in TEXT_BASENAMES:
        return raw.replace(b"\r\n", b"\n")
    return raw


def build_mcpb_bytes(root: pathlib.Path = REPO_ROOT) -> tuple[bytes, str, int]:
    """Build deterministic ``.mcpb`` bytes in memory.

    Returns ``(zip_bytes, sha256_hex, file_count)``.
    """
    meta = _read_plugin_meta(root)
    version = str(meta["version"]).strip()
    manifest = build_mcpb_manifest(version=version)
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")

    files = collect_runtime_files(root)
    payloads: list[tuple[str, bytes]] = [("manifest.json", manifest_bytes)]
    for arcname, path in files:
        payloads.append((arcname, _read_normalized_bytes(path)))
    payloads.sort(key=lambda item: item[0])

    buf = io.BytesIO()
    # Use ZIP_STORED (uncompressed) rather than ZIP_DEFLATED so the archive is
    # 100% byte-identical across macOS, Linux, and Windows regardless of zlib builds.
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for arcname, data in payloads:
            zi = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_DATE)
            zi.compress_type = zipfile.ZIP_STORED
            zi.create_system = 3  # UNIX
            zi.external_attr = FIXED_UNIX_FILE_ATTR
            zf.writestr(zi, data)

    zip_bytes = buf.getvalue()
    sha256_hex = hashlib.sha256(zip_bytes).hexdigest()
    return zip_bytes, sha256_hex, len(payloads)


def compute_mcpb_sha256(root: pathlib.Path = REPO_ROOT) -> str:
    """Compute the deterministic SHA-256 hex digest of the MCPB bundle."""
    _, sha256_hex, _ = build_mcpb_bytes(root)
    return sha256_hex


def build_server_json(version: str, file_sha256: str) -> dict[str, Any]:
    """Generate the Official MCP Registry ``server.json`` payload."""
    tag = f"v{version}"
    return {
        "$schema": MCP_SCHEMA_URL,
        "name": MCP_SERVER_NAME,
        "title": MCP_SERVER_TITLE,
        "description": MCP_SERVER_DESCRIPTION,
        "version": version,
        "websiteUrl": REPO_URL,
        "repository": {
            "url": REPO_URL,
            "source": "github",
            "id": GITHUB_REPO_ID,
        },
        "packages": [
            {
                "registryType": "mcpb",
                "identifier": f"{REPO_URL}/releases/download/{tag}/agent-offload-{tag}.mcpb",
                "version": version,
                "fileSha256": file_sha256,
                "transport": {
                    "type": "stdio",
                },
            }
        ],
    }


def sync_server_json(root: pathlib.Path = REPO_ROOT) -> tuple[pathlib.Path, str, str]:
    """Write ``server.json`` synced with ``plugin.json`` version and live MCPB SHA-256."""
    meta = _read_plugin_meta(root)
    version = str(meta["version"]).strip()
    sha256_hex = compute_mcpb_sha256(root)
    payload = build_server_json(version=version, file_sha256=sha256_hex)
    out = root / "server.json"
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out, version, sha256_hex


def main(argv: list[str] | None = None) -> int:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import platform_io as _platform_io

    _platform_io.configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Build deterministic .mcpb bundle for agent-offload")
    parser.add_argument("--root", type=pathlib.Path, default=REPO_ROOT, help="Repository root directory")
    parser.add_argument("--output", type=pathlib.Path, default=None, help="Output .mcpb path")
    parser.add_argument("--sha256-only", action="store_true", help="Print only the 64-char SHA-256 hex digest")
    parser.add_argument(
        "--sync-server-json",
        action="store_true",
        help="Write/update server.json with plugin.json version and computed MCPB SHA-256",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()

    if args.sha256_only:
        print(compute_mcpb_sha256(root))
        return 0

    if args.sync_server_json:
        out, version, sha256_hex = sync_server_json(root)
        print(f"SERVER_JSON_SYNCED path={out} version={version} sha256={sha256_hex}")
        if args.output is None:
            return 0

    zip_bytes, sha256_hex, file_count = build_mcpb_bytes(root)
    if args.output is None:
        meta = _read_plugin_meta(root)
        ver = str(meta["version"]).strip()
        out_path = root / "dist" / f"agent-offload-v{ver}.mcpb"
    else:
        out_path = args.output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(zip_bytes)
    print(f"MCPB_BUILT path={out_path} sha256={sha256_hex} bytes={len(zip_bytes)} files={file_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
