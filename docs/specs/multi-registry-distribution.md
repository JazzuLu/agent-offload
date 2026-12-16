# Spec: Multi-Registry Distribution & Global Namespace Standardization (`#13`)

## Goal

Standardize `agent-offload`'s global registry namespaces and zero-dependency distribution manifests across the three highest-ROI Tier-1 channels (`skills.sh`, Official MCP Registry, and Claude Code Plugin Marketplace) while cleanly eliminating any collision with `igorxmel/agent-offload`.

## Global Registry Namespace Decision

Live probes against `registry.modelcontextprotocol.io`, `skills.sh`, and PyPI confirmed zero existing claims for `agent-offload`. To guarantee permanent collision isolation from `igorxmel/agent-offload` without breaking existing installs or the `agent-offload` product identity, every channel uses its native owner-scoped namespace:

| Channel | Manifest / Layout | Canonical Identifier | Install Surface |
| :--- | :--- | :--- | :--- |
| **skills.sh** (Vercel Agent Skills) | `skills/agent-offload/SKILL.md` | `JazzuLu/agent-offload` → skill `agent-offload` | `npx skills add JazzuLu/agent-offload` (CLI-First, zero MCP) |
| **Official MCP Registry** | `server.json` (`2025-12-11` schema) | `io.github.JazzuLu/agent-offload` (exact GitHub owner casing) | GitHub Release `.mcpb` bundle (`registryType: "mcpb"`, `fileSha256`) |
| **Claude Code Marketplace** | `.claude-plugin/marketplace.json` + `.claude-plugin/plugin.json` | Marketplace `jazzulu-agent-offload` → plugin `agent-offload` | `/plugin marketplace add JazzuLu/agent-offload` → `/plugin install agent-offload@jazzulu-agent-offload` |
| **Future PyPI / unscoped** *(reserved, non-blocking)* | — | `ao-offload` (if ever needed) | Not required for v1.9.0 |

## Distribution Contracts

1. **Agent Skills (`skills/agent-offload/SKILL.md`)**:
   - Strict `agentskills.io` frontmatter: `name` (`agent-offload`, matching parent dir, `<=64` chars `[a-z0-9-]`), `description` (`<=1024` chars), `license: MIT`, `compatibility` (`<=500` chars), and `metadata` (`author`, `version`, `repository`, `mcp-name`).
   - Targets CLI-First + Host-Native Subagent usage (zero MCP schema tax); passes `npx skills add . --list --no-telemetry`.
2. **Claude Code Plugin Marketplace (`.claude-plugin/marketplace.json` & `.claude-plugin/plugin.json`)**:
   - Marketplace `name: "jazzulu-agent-offload"`, plugin `source: "./"`, `version` synced with root `plugin.json`.
   - `.claude-plugin/plugin.json` wires `PreToolUse`, `SubagentStart`, and `SubagentStop` hooks plus the 3-tool `mcpServers.agent-offload` entry via `${CLAUDE_PLUGIN_ROOT}` (`python3` on macOS/Linux; Windows users should run `scripts/install.ps1` which auto-binds native `python`/`py -3`).
3. **Official MCP Registry (`server.json`) & Deterministic MCPB (`scripts/build_mcpb.py`)**:
   - `server.json` conforms to `https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json`: `name: "io.github.JazzuLu/agent-offload"`, `description` `<= 100` chars, GitHub repo ID `1490774159`, `packages[0].registryType: "mcpb"`, `identifier` pointing to `https://github.com/JazzuLu/agent-offload/releases/download/v<ver>/agent-offload-v<ver>.mcpb`, and `fileSha256`.
   - `scripts/build_mcpb.py` (100% Python stdlib `zipfile`, leaf module) packages `manifest.json` (`manifest_version: "0.3"`, `server.type: "python"`, `entry_point: "scripts/mcp_server.py"`, with `platform_overrides.win32.command: "python"`) + runtime files (excluding `server.json`, `tests/`, `docs/`, `.git/`) using `ZIP_STORED` (zero zlib variance), fixed DOS timestamp, UNIX `0o644` attrs, sorted POSIX paths, and LF-normalized text bytes — producing mathematically byte-identical SHA-256 across Linux, macOS, and Windows.
   - `scripts/check_release.py` validates manifest schema & version parity on every PR, and enforces exact `fileSha256` match against `build_mcpb.py` when `--tag` is supplied (release prep & `release.yml`).
   - `.github/workflows/release.yml` builds and attaches `agent-offload-<tag>.mcpb` alongside the `.tar.gz` archive and `SHA256SUMS.txt`.

## Non-Goals

- Publishing to PyPI or npm (MCPB on GitHub Releases satisfies Official MCP Registry with zero external package-manager accounts).
- Shotgun listing on secondary aggregators (Smithery, Glama, PulseMCP, ClawHub) prior to Tier-1 validation.
- Bumping version numbers inside `feat/` PRs (`v1.9.0` bump happens only in the release PR after `#13` lands).

## Acceptance Criteria

- Global namespace decision documented and reflected identically across `SKILL.md`, `.claude-plugin/*.json`, and `server.json`.
- `scripts/build_mcpb.py` produces deterministic `.mcpb` bundles across platforms with zero third-party deps.
- Fresh-directory smoke test unpacks the generated `.mcpb` into an empty temp directory and verifies live stdio JSON-RPC `initialize` + `tools/list` returning all 3 tools (`offload`, `offload_batch`, `offload_job`).
- `npx skills add . --list --no-telemetry`, `scripts/check_release.py`, and 4-platform CI pass.
