#!/usr/bin/env python3
"""Zero-dependency SSOT documentation & AEO/SEO sync engine for ``agent-offload``.

100% Python 3.10+ stdlib (strict leaf module, zero third-party or sibling imports).
Synchronizes public-facing documentation directly from repository Single Sources
of Truth (SSOT) into the isolated ``website/`` Astro + Starlight portal — while
keeping internal engineering RFCs out of the public user sidebar and preserving
100% zero-dependency Python runtime & deterministic ``.mcpb`` packaging.

Usage:
    python3 scripts/sync_docs_ssot.py --website-dir website
    python3 scripts/sync_docs_ssot.py --check
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import sys
import tempfile
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/JazzuLu/agent-offload"
SITE_ORIGIN = "https://agentoffload.dev"
BASE_PATH = ""
PORTAL_URL = f"{SITE_ORIGIN}{BASE_PATH}/"
SKILLS_SH_URL = "https://skills.sh/jazzulu/agent-offload/agent-offload"
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")

PORTAL_ASSETS = (
    "dashboard.png",
    "dashboard-zh.png",
    "architecture.png",
    "guardrails-demo.png",
    "setup-smoke.png",
)

FAQ_ITEMS: dict[str, list[dict[str, str]]] = {
    "en": [
        {
            "q": "What is agent-offload?",
            "a": "agent-offload is a zero-dependency (100% Python 3.10+ stdlib) CLI-First, Host-Native Subagent, and optional 3-tool MCP offloading engine for AI coding agents such as Antigravity, Claude Code, Codex, and Cursor. It keeps your flagship Brain model pinned with an unbroken prefix KV cache while delegating noisy scans, diff reviews, and scoped edits to cheap local CLIs under deterministic code guardrails.",
        },
        {
            "q": "How does agent-offload protect prefix KV cache compared to switching models mid-session?",
            "a": "Switching to a cheaper model or even changing reasoning effort tiers inside the same flagship conversation invalidates the entire prefix KV cache and forces full-context recomputation. agent-offload keeps your flagship Brain model and effort tier pinned, while pairing byte-stable static Worker system prompts, 270s warm session reuse, and native CLI harnesses (measured 93.2% overall / 96.5% warm KV hit on grok-4.7-build-fast, -79.8% uncached input) to return concise structured briefs with transparent ⚡ AO receipts.",
        },
        {
            "q": "How is agent-offload different from heavyweight multi-agent worktree orchestrators?",
            "a": "Heavy worktree orchestrators are built for multi-hour parallel feature branches and carry high cold-start and daemon overhead. agent-offload targets fast 30-90 second in-session offloads with zero resident daemons, zero runtime dependencies, mechanical read-only verification (OS sandbox / runtime hook / git porcelain SHA-256), persisted max_rounds=2 caps, and <800 standing tokens in CLI-First mode.",
        },
        {
            "q": "Should I use CLI-First mode, Host-Native Subagents, or Optional 3-Tool MCP?",
            "a": "CLI-First is the recommended default (0 idle MCP processes, 0 MCP schema tokens, instant updates after git pull). Add Host-Native Subagents via offload.py init-host if you want zero extra API keys inside Cursor, Claude Code, Codex, or Antigravity. Opt into 3-tool MCP (--mode mcp or .mcpb) on desktop or strict-Bash-approval hosts.",
        },
        {
            "q": "Does the website or docs portal add any dependencies to the Python runtime or .mcpb bundle?",
            "a": "No. The Astro + Starlight documentation portal lives strictly inside the isolated website/ build directory used only by GitHub Pages CI. The local CLI, MCP server, PreToolUse hooks, dual-mode Web Control Plane (offload.py ui), and deterministic .mcpb release archive remain 100% zero-dependency Python 3.10+ stdlib.",
        },
        {
            "q": "How do the Plugin System, Official Plugins, and Remote Peer Offload work?",
            "a": "agent-offload acts as an immutable zero-dep micro-kernel with 4 extension axes (connector, role, host, pack) backed by a canonical registry of toggleable builtin/* plugins and official/* plugins maintained in JazzuLu/agent-offload-plugins (browsable at agentoffload.dev/plugins/). Tier-2 stdio-rpc connectors (grok-bot, gemini-app, muse, websearch, magpie-bridge) run as ephemeral empty-env child processes verified by tree_sha256 with TTY-gated needs_input resume, while offload.py serve + backend=remote / peer:<id> lets you share idle CLI quotas across LAN machines without exporting credentials.",
        },
    ],
    "zh": [
        {
            "q": "agent-offload 是什么？解决什么核心痛点？",
            "a": "agent-offload 是一个 100% Python 3.10+ 标准库零依赖的大脑-手脚（Brain-Hands）任务卸载引擎，支持 Antigravity、Claude Code、Codex、Cursor 及任意 MCP 宿主。它把旗舰大脑锁死在单一模型与推理档位上以保住前缀 KV Cache，同时用代码级机械护栏把多文件扫描、Diff 审查、限定编辑等高噪音任务派发给本机便宜 CLI、ACP 或原生便宜子代理。",
        },
        {
            "q": "为什么不直接在会话中途切小模型省钱，而要用 agent-offload？",
            "a": "在同一旗舰会话中途切换便宜模型——甚至只在同一模型上切换 reasoning/effort 档位——都会立刻击穿整个前缀 KV Cache，触发全量上下文冷重算。agent-offload 把旗舰大脑锁死在单一模型与档位，同时在 Worker 侧通过字节级静态 sys_prompt、270s 短 TTL 暖续接与原生 CLI Harness（v1.13 实测原生 grok-4.7-build-fast 达 93.2% 整体 / 96.5% 暖续接 KV 命中、未缓存输入 -79.8%），返回精炼事实摘要与可读 ⚡ AO 回执。",
        },
        {
            "q": "agent-offload 和重型多 Agent / worktree 编排工具有什么区别？",
            "a": "重型 worktree 编排适合数小时并行特性分支开发，但冷启动与运维成本高。agent-offload 专注会话内 30-90 秒高频轻量卸载：零常驻守护进程、CLI-First 默认 0 闲置 MCP 进程与 <800 常驻 token、分层只读隔离（OS 沙箱 / 运行时 Hook / git porcelain SHA-256）以及代码硬限 max_rounds=2。",
        },
        {
            "q": "CLI-First、宿主原生子代理、可选 3 工具 MCP 这三种模式怎么选？",
            "a": "默认推荐 CLI-First（0 MCP schema token 税、0 常驻进程）；如果希望不配额外 API Key 直接复用宿主订阅池，可用 offload.py init-host 编译只读原生便宜子代理（ao-research / ao-review-diff）；仅在桌面端或 Bash 审批严格的宿主再启用 --mode mcp 或 .mcpb。",
        },
        {
            "q": "官网和文档站会污染核心 Python 零依赖或 .mcpb 发布包吗？",
            "a": "完全不会。Astro + Starlight 官网工具链物理隔离在 website/ 目录，仅在 GitHub Pages CI 构建期运行；用户安装的本地脚本、Hook、双模 Web 控制平面 offload.py ui 与确定性 .mcpb 发布包始终保持 100% Python stdlib 零第三方依赖。",
        },
        {
            "q": "插件系统、官方插件仓与双向远程对等卸载（Peer Offload）怎么配合？",
            "a": "agent-offload 核心保持零依赖微内核形态，提供 connector/role/host/pack 四类扩展点，标准注册表统一管理可开关的 builtin/* 插件与独立维护于 JazzuLu/agent-offload-plugins 的 official/* 插件（可在 agentoffload.dev/zh/plugins/ 浏览）。Tier-2 stdio-rpc 连接器（grok-bot、gemini-app、muse、websearch、magpie-bridge）在空环境与 tree_sha256 校验下按单轮子进程运行；需要跨机器复用空闲 CLI 订阅额度时，可通过 offload.py serve + backend=remote / peer:<id> 实现不导出任何凭据的双向卸载。",
        },
    ],
}


def _read_text(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def _strip_leading_h1(md: str) -> str:
    lines = md.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines) and lines[idx].startswith("# "):
        idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
    return "\n".join(lines[idx:]).strip() + "\n"


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text

    fm: dict[str, Any] = {}
    i = 1
    while i < end_idx:
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            i += 1
            continue
        key, rest = line.split(":", 1)
        key = key.strip()
        val = rest.strip()
        if val in (">-", ">", "|-", "|"):
            buf: list[str] = []
            i += 1
            while i < end_idx and (lines[i].startswith("  ") or not lines[i].strip()):
                if lines[i].strip():
                    buf.append(lines[i].strip())
                i += 1
            fm[key] = " ".join(buf)
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            fm[key] = [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()] if inner else []
            i += 1
        elif val.lower() in ("true", "false"):
            fm[key] = val.lower() == "true"
            i += 1
        elif val.isdigit():
            fm[key] = int(val)
            i += 1
        else:
            fm[key] = val.strip('"').strip("'")
            i += 1
    body = "\n".join(lines[end_idx + 1 :]).strip() + "\n"
    return fm, body


def _parse_markdown_table(text: str, heading_pattern: str) -> list[dict[str, str]]:
    lines = text.splitlines()
    start = None
    pat = re.compile(heading_pattern, re.IGNORECASE)
    for idx, line in enumerate(lines):
        if pat.search(line):
            start = idx + 1
            break
    if start is None:
        return []

    table_lines: list[str] = []
    in_table = False
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            in_table = True
            table_lines.append(stripped)
        elif in_table:
            break
        elif stripped.startswith("## "):
            break

    if len(table_lines) < 3:
        return []
    headers = [c.strip() for c in table_lines[0].strip("|").split("|")]
    rows: list[dict[str, str]] = []
    for raw in table_lines[2:]:
        cells = [c.strip() for c in raw.strip("|").split("|")]
        if len(cells) < len(headers):
            cells.extend([""] * (len(headers) - len(cells)))
        rows.append(dict(zip(headers, cells)))
    return rows


def _rewrite_links(md: str, lang: str = "en") -> str:
    """Rewrite relative repository links & images to valid Starlight/GitHub URLs."""
    prefix = f"{BASE_PATH}/zh/docs" if lang == "zh" else f"{BASE_PATH}/docs"

    # Images in docs/assets -> /assets/
    md = re.sub(
        r"\]\((?:\./|\.\./)*docs/assets/([^)]+)\)",
        lambda m: f"]({BASE_PATH}/assets/{m.group(1)})",
        md,
    )
    # Engineering RFC links point directly to GitHub so internal drafts stay off the user sidebar
    md = re.sub(
        r"\]\((?:\./)?(?:docs/)?specs/([a-z0-9-]+)\.md(#[^)]+)?\)",
        lambda m: f"]({REPO_URL}/blob/main/docs/specs/{m.group(1)}.md{m.group(2) or ''})",
        md,
    )
    # Fix README internal anchors that differ when sliced
    md = md.replace("(#快速开始)", "(#快速上手)")
    md = md.replace("(#常见问题)", f"({BASE_PATH}/zh/docs/troubleshooting/)")
    md = md.replace("(#troubleshooting)", f"({BASE_PATH}/docs/troubleshooting/)")

    replacements = {
        "ROADMAP.md": f"{REPO_URL}/blob/main/ROADMAP.md",
        "CHANGELOG.md": f"{prefix}/changelog/",
        "README.zh-CN.md": f"{BASE_PATH}/zh/docs/quickstart/",
        "README.md": f"{BASE_PATH}/docs/quickstart/",
        "docs/routing-baseline.md": f"{prefix}/routing-baseline/",
        "skills/agent-offload/SKILL.md": f"{prefix}/playbook/",
        "AGENT-INSTALL-PROMPT.md": f"{REPO_URL}/blob/main/AGENT-INSTALL-PROMPT.md",
        "CONTRIBUTING.md": f"{REPO_URL}/blob/main/CONTRIBUTING.md",
        "docs/templates/mcp_config.json": f"{REPO_URL}/blob/main/docs/templates/mcp_config.json",
    }
    for src, dst in replacements.items():
        md = md.replace(f"]({src})", f"]({dst})")
        md = md.replace(f"](./{src})", f"]({dst})")
    return md


def _split_h2_sections(md: str) -> dict[str, str]:
    """Split a Markdown document into ordered {heading: section_body} map."""
    sections: dict[str, str] = {}
    current_title = "_intro"
    buf: list[str] = []
    for line in md.splitlines():
        if line.startswith("## "):
            sections[current_title] = "\n".join(buf).strip()
            current_title = line[3:].strip()
            buf = []
        else:
            buf.append(line)
    sections[current_title] = "\n".join(buf).strip()
    return sections


def _pick_sections(sections: dict[str, str], needles: tuple[str, ...]) -> str:
    chunks: list[str] = []
    for title, body in sections.items():
        if title == "_intro":
            continue
        low = title.lower()
        if any(n.lower() in low for n in needles):
            chunks.append(f"## {title}\n\n{body}")
    return "\n\n".join(chunks).strip() + "\n"


def _parse_scenes(root: pathlib.Path) -> list[dict[str, Any]]:
    scenes_dir = root / "scenes"
    items: list[dict[str, Any]] = []
    for path in sorted(scenes_dir.glob("*.md")):
        raw = _read_text(path)
        fm, body = _parse_frontmatter(raw)
        name = str(fm.get("name") or path.stem)
        items.append(
            {
                "name": name,
                "file": f"scenes/{path.name}",
                "access": str(fm.get("access") or "read"),
                "trust": str(fm.get("trust") or "read"),
                "tier": str(fm.get("tier") or "worker"),
                "thinking": str(fm.get("thinking") or "medium"),
                "max_rounds": fm.get("max_rounds"),
                "requires_tools": fm.get("requires_tools", True),
                "description": str(fm.get("description") or ""),
                "body": body,
                "raw": raw,
            }
        )
    return items


def _parse_acp_agents(root: pathlib.Path) -> list[dict[str, Any]]:
    path = root / "agents.json"
    if not path.is_file():
        return []
    data = json.loads(_read_text(path))
    raw_agents = data.get("agents", data) if isinstance(data, dict) else {}
    rows: list[dict[str, Any]] = []
    if isinstance(raw_agents, dict):
        for agent_id, cfg in sorted(raw_agents.items()):
            if not isinstance(cfg, dict):
                continue
            cmd = cfg.get("command") or cfg.get("cmd") or ""
            if isinstance(cmd, list):
                cmd = " ".join(str(x) for x in cmd)
            rows.append(
                {
                    "id": agent_id,
                    "command": str(cmd),
                    "model_control": str(cfg.get("model_control") or cfg.get("model_flag") or "acp/session"),
                    "read_back": bool(cfg.get("supports_model_readback", cfg.get("verify_model_readback", True))),
                    "notes": str(cfg.get("notes") or cfg.get("description") or ""),
                }
            )
    return rows


def _parse_changelog_releases(md: str, limit: int = 8) -> list[dict[str, Any]]:
    releases: list[dict[str, Any]] = []
    pat = re.compile(r"^##\s+\[?v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\]?(?:\s*[-—–]\s*(.+))?$")
    cur: dict[str, Any] | None = None
    for line in md.splitlines():
        m = pat.match(line.strip())
        if m:
            if cur is not None:
                releases.append(cur)
                if len(releases) >= limit:
                    break
            cur = {"version": m.group(1), "date": (m.group(2) or "").strip(), "highlights": []}
        elif cur is not None and line.strip().startswith("- ") and len(cur["highlights"]) < 4:
            cur["highlights"].append(line.strip()[2:].strip())
    if cur is not None and len(releases) < limit:
        releases.append(cur)
    return releases


# Native host rows stay in this display order (not filesystem sort of host-*.json).
_HOST_DISPLAY_ORDER: tuple[str, ...] = ("antigravity", "claude-code", "cursor", "codex")
# Individual worker rows, then a single grouped Tier 3 line (opencode / kimi / gemini / custom).
_WORKER_ROW_ORDER: tuple[str, ...] = ("codex", "pi", "claude", "grok", "acp", "api")
_TIER3_CONNECTOR_ORDER: tuple[str, ...] = ("opencode", "kimi", "gemini")
# Docs enum for OFFLOAD_BACKEND: builtin connector legacy_aliases + custom.
_OFFLOAD_BACKEND_ORDER: tuple[str, ...] = (
    "pi",
    "opencode",
    "kimi",
    "claude",
    "grok",
    "codex",
    "gemini",
    "api",
    "acp",
    "custom",
)
_WORKER_ROW_SPECS: dict[str, dict[str, str]] = {
    "codex": {
        "backend": "codex",
        "tier": "Tier 1 · OS Sandbox",
        "mechanism": "--sandbox read-only + post-run git SHA-256",
        "best_for": "Strict pre-execution OS read-only isolation",
    },
    "pi": {
        "backend": "pi",
        "tier": "Tier 2 · Runtime Hook",
        "mechanism": "pi_guard_ext.ts path/bash/credential guard + git SHA-256",
        "best_for": "Lowest cold-start (~6.9k tok) & scoped exec",
    },
    "claude": {
        "backend": "claude",
        "tier": "Tier 2 · CLI Plan Mode",
        "mechanism": "--permission-mode plan + git SHA-256",
        "best_for": "Haiku cheap worker + native --resume",
    },
    "grok": {
        "backend": "grok",
        "tier": "Tier 2 · CLI Plan Mode",
        "mechanism": "--permission-mode plan + git SHA-256",
        "best_for": "Grok Build CLI cheap worker with plan-mode read guard",
    },
    "acp": {
        "backend": "acp",
        "tier": "Tier 2 · JSON-RPC Intercept",
        "mechanism": "Layer-2 permission intercept + fail-closed model read-back",
        "best_for": "Any Agent Client Protocol compliant CLI",
    },
    "api": {
        "backend": "api",
        "tier": "Tier 2 · Tool-less HTTP",
        "mechanism": "Zero-dep urllib (no FS/shell tools; blocks tool scenes)",
        "best_for": "<1s fast pure-text extraction & formatting",
    },
}


def _load_builtin_manifests(root: pathlib.Path) -> list[dict[str, Any]]:
    """Load builtin plugin manifests with pure stdlib (sorted ``*.json``, no sibling imports)."""
    directory = root / "registry" / "plugins" / "builtin"
    manifests: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(_read_text(path))
        if isinstance(payload, dict):
            manifests.append(payload)
    return manifests


def _host_ids_from_manifests(manifests: list[dict[str, Any]]) -> set[str]:
    host_ids: set[str] = set()
    for manifest in manifests:
        if manifest.get("kind") != "host":
            continue
        transport = manifest.get("transport")
        if not isinstance(transport, dict):
            continue
        host_id = str(transport.get("host_id") or "").strip()
        if host_id:
            host_ids.add(host_id)
    return host_ids


def _connector_aliases_from_manifests(manifests: list[dict[str, Any]]) -> set[str]:
    aliases: set[str] = set()
    for manifest in manifests:
        if manifest.get("kind") != "connector":
            continue
        alias = str(manifest.get("legacy_alias") or "").strip()
        if alias:
            aliases.add(alias)
    return aliases


def _offload_backend_names(root: pathlib.Path) -> list[str]:
    """Canonical OFFLOAD_BACKEND docs enum: connector legacy_aliases + ``custom``."""
    present = _connector_aliases_from_manifests(_load_builtin_manifests(root))
    known = set(_OFFLOAD_BACKEND_ORDER)
    ordered = [name for name in _OFFLOAD_BACKEND_ORDER if name in present or name == "custom"]
    extras = sorted(alias for alias in present if alias not in known)
    if extras:
        custom_at = ordered.index("custom")
        ordered[custom_at:custom_at] = extras
    return ordered


def _build_host_matrix(root: pathlib.Path) -> list[dict[str, str]]:
    hooks_dir = root / "hooks"
    has_agy = (hooks_dir / "antigravity.json").is_file()
    has_cc = (hooks_dir / "claude-code.json").is_file()
    has_cursor = (hooks_dir / "cursor.json").is_file()
    has_cc_plugin = (root / ".claude-plugin" / "plugin.json").is_file()
    present = _host_ids_from_manifests(_load_builtin_manifests(root))
    specs: dict[str, dict[str, str]] = {
        "antigravity": {
            "host": "Antigravity",
            "cli": "Yes (Default)",
            "mcp": "Optional 3-tool",
            "hooks": "Native (hooks/antigravity.json)" if has_agy else "—",
            "native_subagent": "Yes (init-host)",
            "profiles": "full",
            "windows": "Yes (install.ps1)",
        },
        "claude-code": {
            "host": "Claude Code",
            "cli": "Yes (Default)",
            "mcp": "Marketplace / --mode mcp" if has_cc_plugin else "Optional",
            "hooks": "Native (hooks/claude-code.json)" if has_cc else "—",
            "native_subagent": "Yes (init-host)",
            "profiles": "full / subagent-only",
            "windows": "Yes (install.ps1)",
        },
        "cursor": {
            "host": "Cursor",
            "cli": "Yes (Default)",
            "mcp": "Optional 3-tool",
            "hooks": "Native (hooks/cursor.json)" if has_cursor else "—",
            "native_subagent": "Yes (init-host)",
            "profiles": "full / subagent-only",
            "windows": "Yes (install.ps1)",
        },
        "codex": {
            "host": "Codex CLI",
            "cli": "Yes (Default)",
            "mcp": "Optional 3-tool",
            "hooks": "Normalized (apply_patch / Bash)",
            "native_subagent": "Yes (init-host)",
            "profiles": "full / subagent-only",
            "windows": "Yes (install.ps1)",
        },
    }
    rows = [dict(specs[host_id]) for host_id in _HOST_DISPLAY_ORDER if host_id in present]
    rows.append(
        {
            "host": "Windsurf / Cline / Roo / OpenCode / CI",
            "cli": "Yes (CLI --json)",
            "mcp": "Optional 3-tool / .mcpb",
            "hooks": "—",
            "native_subagent": "—",
            "profiles": "n/a",
            "windows": "Yes",
        }
    )
    return rows


def _build_worker_matrix(root: pathlib.Path | None = None) -> list[dict[str, str]]:
    """Worker rows from builtin ``kind=connector`` manifests, plus always-on ``custom``."""
    if root is None:
        root = REPO_ROOT
    present = _connector_aliases_from_manifests(_load_builtin_manifests(root))
    rows: list[dict[str, str]] = []
    for name in _WORKER_ROW_ORDER:
        if name in present and name in _WORKER_ROW_SPECS:
            rows.append(dict(_WORKER_ROW_SPECS[name]))
    tier3 = [name for name in _TIER3_CONNECTOR_ORDER if name in present]
    tier3.append("custom")
    rows.append(
        {
            "backend": " / ".join(tier3),
            "tier": "Tier 3 · Post-Run Audit",
            "mechanism": "git status --porcelain + dirty-file SHA-256 verification",
            "best_for": "Multi-provider / local Ollama / custom CLIs",
        }
    )
    return rows


def _make_doc_page(title: str, description: str, body: str, extra_fm: str = "") -> str:
    fm = [
        "---",
        f"title: {_yaml_quote(title)}",
        f"description: {_yaml_quote(description)}",
    ]
    if extra_fm.strip():
        fm.append(extra_fm.strip())
    fm.append("---")
    return "\n".join(fm) + "\n\n" + body.strip() + "\n"


def _write_file(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _validate_target_dir(website_dir: pathlib.Path, root: pathlib.Path) -> pathlib.Path:
    resolved = website_dir.resolve()
    root_resolved = root.resolve()
    if resolved == root_resolved or resolved in root_resolved.parents:
        raise ValueError(f"Refusing to sync into unsafe directory: {resolved}")
    return resolved


def sync_docs_ssot(website_dir: pathlib.Path, root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    """Synchronize all repo SSOTs into ``website_dir`` and return deterministic manifest."""
    wdir = _validate_target_dir(website_dir, root)
    docs_root = wdir / "src" / "content" / "docs"
    data_dir = wdir / "src" / "data"
    public_dir = wdir / "public"
    raw_dir = public_dir / "raw"
    assets_out = public_dir / "assets"

    for generated in (docs_root, raw_dir):
        if generated.exists():
            shutil.rmtree(generated)
        generated.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    assets_out.mkdir(parents=True, exist_ok=True)

    # 1. Read core manifests & SSOT files
    plugin = json.loads(_read_text(root / "plugin.json"))
    version = str(plugin["version"]).strip()
    if not SEMVER_RE.match(version):
        raise ValueError(f"Invalid version in plugin.json: {version!r}")
    server = json.loads(_read_text(root / "server.json")) if (root / "server.json").is_file() else {}

    readme_en = _read_text(root / "README.md")
    readme_zh = _read_text(root / "README.zh-CN.md")
    install_prompt = _read_text(root / "AGENT-INSTALL-PROMPT.md")
    skill_raw = _read_text(root / "skills" / "agent-offload" / "SKILL.md")
    _, skill_body = _parse_frontmatter(skill_raw)
    baseline_raw = _read_text(root / "docs" / "routing-baseline.md")
    changelog_raw = _read_text(root / "CHANGELOG.md")

    # 2. Copy live PNG assets
    copied_assets: list[str] = []
    for asset_name in PORTAL_ASSETS:
        src_asset = root / "docs" / "assets" / asset_name
        if src_asset.is_file():
            shutil.copyfile(src_asset, assets_out / asset_name)
            copied_assets.append(asset_name)

    # 3. Parse structured SSOT datasets
    scenes = _parse_scenes(root)
    reason_codes = _parse_markdown_table(skill_body, r"2×2 Routing Matrix")
    capability_bands = _parse_markdown_table(baseline_raw, r"The 4 Capability Bands")
    hosts = _build_host_matrix(root)
    workers = _build_worker_matrix(root)
    acp_agents = _parse_acp_agents(root)
    releases = _parse_changelog_releases(changelog_raw, limit=8)

    if len(scenes) < 7:
        raise ValueError(f"Expected >= 7 built-in scenes, found {len(scenes)}")
    if not reason_codes:
        raise ValueError("Failed to parse 2x2 reason codes table from SKILL.md")
    if not capability_bands:
        raise ValueError("Failed to parse 4-band rubric from docs/routing-baseline.md")

    raw_manifest: list[tuple[str, str, str]] = []

    def emit_doc(rel_path: str, title: str, desc: str, body: str, raw_slug: str | None = None, lang: str = "en") -> None:
        cleaned = _rewrite_links(_strip_leading_h1(body), lang=lang)
        _write_file(docs_root / rel_path, _make_doc_page(title, desc, cleaned))
        if raw_slug is not None:
            raw_rel = f"raw/{raw_slug}.md"
            _write_file(
                public_dir / raw_rel,
                f"# {title}\n\n> Canonical source: {PORTAL_URL}{rel_path.removesuffix('.md').removesuffix('/index')}/\n\n{cleaned}",
            )
            raw_manifest.append((raw_slug, title, raw_rel))

    en_secs = _split_h2_sections(readme_en)
    zh_secs = _split_h2_sections(readme_zh)

    # Pre-load canonical plugin registry counts for dynamic Overview/Architecture interpolation
    registry_index_path = root / "registry" / "dist" / "index.json"
    registry_raw_text = ""
    registry_data: dict[str, Any] = {
        "schema_version": 1,
        "api_version": "2.0",
        "counts": {"total": 0, "by_kind": {}, "by_origin": {}, "by_status": {}, "featured_series": 0},
        "featured_series": [],
        "plugins": [],
    }
    if registry_index_path.is_file():
        registry_raw_text = registry_index_path.read_text(encoding="utf-8")
        parsed_reg = json.loads(registry_raw_text)
        if isinstance(parsed_reg, dict) and isinstance(parsed_reg.get("plugins"), list):
            registry_data = parsed_reg
            _write_file(public_dir / "registry" / "index.json", registry_raw_text)

    reg_plugins: list[dict[str, Any]] = list(registry_data.get("plugins") or [])
    reg_counts: dict[str, Any] = dict(registry_data.get("counts") or {})
    reg_series: list[str] = list(registry_data.get("featured_series") or [])
    reg_total = int(reg_counts.get("total") or len(reg_plugins))
    reg_by_origin: dict[str, Any] = dict(reg_counts.get("by_origin") or {})
    reg_builtin_count = int(reg_by_origin.get("builtin") or 0)
    reg_official_count = int(reg_by_origin.get("official") or 0)

    # --- 1. Overview (EN + ZH) ---
    en_overview = f"""
`agent-offload` (**v{version}**) is a **zero-dependency** (100% Python 3.10+ stdlib) Brain-Hands micro-kernel, CLI, and optional 3-tool MCP server for AI coding agents — Antigravity, Claude Code, Codex, Cursor, and any MCP host.

Keep your flagship Brain model **and** reasoning tier pinned with an unbroken prefix KV cache, while delegating high-noise scans, blind plans, adversarial diff reviews, scoped edit-test loops, and official Personal Agent research to cheap local CLIs, Tier-2 plugins, host-native subagents, or LAN peers under deterministic code guardrails.

## Recommended Reading Path

1. **[Quickstart & Host Setup]({BASE_PATH}/docs/quickstart/)** — 60-second install, model binding (`setup`), host integration, and `doctor` verification.
2. **[Plugin System & Marketplace]({BASE_PATH}/docs/plugins/)** ([Browse {reg_total} Plugins]({BASE_PATH}/plugins/)) — Micro-kernel extension axes (`connector`/`role`/`host`/`pack`), official Personal Agents, multi-role committees, and authoring guide.
3. **[Three Dispatch Modes & Remote Peers]({BASE_PATH}/docs/modes/)** — CLI-First (default), Host-Native Subagents (`ao-exec`), optional 3-tool MCP, dual-mode Web Control Plane (`offload.py ui`), and Remote Peer Offload (`offload.py serve`).
4. **[Best Practices & Daily Workflows]({BASE_PATH}/docs/workflows/)** — KV-cache hygiene, flagship-author + cheap-review loops, and common anti-patterns.
5. **[CLI Command Reference]({BASE_PATH}/docs/cli-reference/)** — Every `offload.py` command, flag, and environment variable in one place.
6. **[2×2 & Compatibility Matrix]({BASE_PATH}/docs/matrix/)** — Live reason codes, 4-band capability rubric, host hooks, 6-tier worker guards, and ACP agents.
7. **[Troubleshooting & Error Codes]({BASE_PATH}/docs/troubleshooting/)** — Quick fixes for `[UNVERIFIED_PATH]`, `[MAX_ROUNDS_EXCEEDED]`, `config_error`, and platform quirks.

![agent-offload v3.2 architecture]({BASE_PATH}/assets/architecture.png)
"""
    zh_overview = f"""
`agent-offload`（**v{version}**）是一个 **100% Python 3.10+ 标准库零依赖**的大脑-手脚（Brain-Hands）微内核、CLI 与可选 3 工具 MCP Server，适配 Antigravity、Claude Code、Codex、Cursor 及任意 MCP 客户端。

把旗舰大脑锁死在单一模型与推理档位上以保住前缀 KV Cache，同时用代码级机械护栏把多文件扫描、盲方案、对抗式 Diff 审查、限定范围编辑与官方 Personal Agent 调研派发给本机便宜 CLI、Tier-2 插件、宿主原生便宜子代理或远程对等节点。

## 推荐阅读路径

1. **[快速上手与宿主配置]({BASE_PATH}/zh/docs/quickstart/)** — 60 秒安装、首次便宜模型绑定（`setup`）、分宿主接入与 `doctor` 体检。
2. **[插件系统与双语插件市场]({BASE_PATH}/zh/docs/plugins/)**（[浏览全部 {reg_total} 个插件]({BASE_PATH}/zh/plugins/)）— 微内核 4 类扩展点、官方 Personal Agent 额度复用、多角色审查委员会与开发指南。
3. **[三种派发模式与远程对等卸载]({BASE_PATH}/zh/docs/modes/)** — CLI-First（默认 0 MCP 税）、宿主原生便宜子代理（含 `ao-exec`）、可选 3 工具 MCP、双模 Web 控制平面（`offload.py ui`）与 `offload.py serve`。
4. **[最佳实践与日常工作流]({BASE_PATH}/zh/docs/workflows/)** — KV Cache 保护铁律、实测分工配方与避坑清单。
5. **[CLI 命令速查手册]({BASE_PATH}/zh/docs/cli-reference/)** — `offload.py` 全部子命令、高频参数与环境变量速查。
6. **[2×2 理由码与兼容矩阵]({BASE_PATH}/zh/docs/matrix/)** — 实时同步的理由码、4 档能力基线、宿主 Hook 与 6 级 Worker 只读隔离分层。
7. **[排障与护栏码手册]({BASE_PATH}/zh/docs/troubleshooting/)** — Linux/`nvm`/Windows 环境问题及全部护栏拦截码速查解法。

![agent-offload v3.2 微内核与多平面架构]({BASE_PATH}/assets/architecture.png)
"""
    emit_doc("docs/index.md", "Documentation Overview", "Zero-dependency Brain-Hands task offloading documentation portal synced from repository SSOTs.", en_overview, raw_slug="docs-overview", lang="en")
    emit_doc("zh/docs/index.md", "文档总览", "agent-offload 双语文档门户总览，自动同步自仓库唯一真源（SSOT）。", zh_overview, lang="zh")

    # --- 2. Quickstart & Host Setup (EN + ZH — fixed ZH heading match!) ---
    host_setup_en = """
## Host-by-Host Setup Notes

| Host | Recommended Mode | Hook / Subagent Wiring | Verify Command |
| --- | --- | --- | --- |
| **Antigravity** | CLI-First (default) | Native `hooks/antigravity.json` + optional `init-host antigravity --mode native` | `python3 ~/.local/share/agent-offload/scripts/offload.py doctor` |
| **Claude Code** | CLI-First or Marketplace Plugin | `hooks/claude-code.json` + optional `/plugin install agent-offload@jazzulu-agent-offload` | `python3 ~/.local/share/agent-offload/scripts/offload.py show` |
| **Cursor** | CLI-First + Host-Native Subagents | `hooks/cursor.json` + `offload.py init-host cursor --mode native` | `python3 ~/.local/share/agent-offload/scripts/offload.py doctor` |
| **Codex CLI** | CLI-First | Normalized `apply_patch` / `Bash` / `spawn_agent` guard + `init-host codex --mode native` | `python3 ~/.local/share/agent-offload/scripts/offload.py show` |

> **Tip (Allowlist once):** Allowlist `python3 ~/.local/share/agent-offload/scripts/offload.py *` in your host shell rules so routine read-only `show` / `run -s research` calls run smoothly without repetitive approval popups.
"""
    host_setup_zh = """
## 分宿主接入要点

| 宿主 | 推荐模式 | Hook / 原生子代理接线 | 验收命令 |
| --- | --- | --- | --- |
| **Antigravity** | CLI-First（默认） | 原生 `hooks/antigravity.json` + 可选 `init-host antigravity --mode native` | `python3 ~/.local/share/agent-offload/scripts/offload.py doctor` |
| **Claude Code** | CLI-First 或插件市场 | `hooks/claude-code.json` + 可选 `/plugin install agent-offload@jazzulu-agent-offload` | `python3 ~/.local/share/agent-offload/scripts/offload.py show` |
| **Cursor** | CLI-First + 宿主原生子代理 | `hooks/cursor.json` + `offload.py init-host cursor --mode native` | `python3 ~/.local/share/agent-offload/scripts/offload.py doctor` |
| **Codex CLI** | CLI-First | 自动归一化 `apply_patch` / `Bash` / `spawn_agent` 护栏 + `init-host codex --mode native` | `python3 ~/.local/share/agent-offload/scripts/offload.py show` |

> **提示（一次加白名单）：** 建议在宿主命令白名单里放行 `python3 ~/.local/share/agent-offload/scripts/offload.py *`，避免每次只读 `show` / `run -s research` 都弹确认框。
"""
    en_qs = _pick_sections(en_secs, ("Install in 60 Seconds", "Quick Start")) + "\n" + host_setup_en
    zh_qs = _pick_sections(zh_secs, ("60 秒快速安装", "快速上手")) + "\n" + host_setup_zh
    emit_doc("docs/quickstart.md", "Quickstart & Host Setup", "Install and configure agent-offload in 60 seconds across Antigravity, Claude Code, Cursor, and Codex.", en_qs, raw_slug="quickstart", lang="en")
    emit_doc("zh/docs/quickstart.md", "快速上手与宿主配置", "60 秒完成零依赖安装、便宜模型绑定、分宿主接入与 doctor 环境体检。", zh_qs, lang="zh")

    # --- 3. Three Dispatch Modes (EN + ZH — fixed ZH Story match!) ---
    en_modes = f"""
`agent-offload` supports three composable dispatch modes — pick any combination without changing your coding harness:

## 1. CLI-First (Default · Recommended)

- **Zero idle MCP processes**, **0 MCP schema tokens**, **<800 standing tokens** (`rules/AGENTS.md <= 2,200 chars`).
- `skills/agent-offload/SKILL.md` loads strictly on demand.
- Instant pickup after `git pull` with no server restart.

```bash
python3 ~/.local/share/agent-offload/scripts/offload.py show --cwd <repo>
python3 ~/.local/share/agent-offload/scripts/offload.py run -s research --cwd <repo> -p "Map auth flow"
```

## 2. Host-Native Cheap Subagents (`offload.py init-host`)

- Compile user-scope read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`) directly for **Cursor, Claude Code, Codex, and Antigravity** — plus opt-in scoped-write `ao-exec` (`--include-exec`, requiring `--hook-profile full` with Layer-2 `PreToolUse` path/shell gate + Layer-3 `SubagentStop` snapshot audit) on **Cursor, Claude Code, and Codex** (read-only only on Antigravity).
- Zero extra external API keys — reuses your host's own subscription/cheap model tier.
- Protected by SHA-256 anti-shadowing (`[UNTRUSTED_NATIVE_AGENT]`) and fail-closed `max_rounds=2`.

## 3. Optional 3-Tool Concurrent MCP (`--mode mcp` / `.mcpb`)

- Explicit opt-in for desktop or strict-Bash-approval hosts (`install.sh --mode mcp`, `docs/templates/mcp_config.json`, Official MCP Registry `io.github.JazzuLu/agent-offload`).
- Slim **3-tool** concurrent stdio surface (`offload`, `offload_batch`, `offload_job`; **71.5% smaller** than v1.5).

{_pick_sections(en_secs, ("Local Audit & Savings Dashboard", "Bidirectional Remote Peer Offload", "The Story Behind"))}
"""
    zh_modes = f"""
`agent-offload` 提供三种可自由组合的派发模式，无需更换你当前使用的 AI 编程宿主：

## 1. CLI-First（默认 · 推荐）

- **0 常驻 MCP 进程**、**0 MCP schema token 税**、常驻上下文严格 `< 800 tokens`（`rules/AGENTS.md <= 2,200 chars`）。
- `SKILL.md` 仅按需加载，`git pull` 后立即生效无需重启服务。

```bash
python3 ~/.local/share/agent-offload/scripts/offload.py show --cwd <repo>
python3 ~/.local/share/agent-offload/scripts/offload.py run -s research --cwd <repo> -p "追踪鉴权调用链"
```

## 2. 宿主原生便宜子代理（`offload.py init-host`）

- 为 **Cursor、Claude Code、Codex、Antigravity** 一键编译用户级只读便宜子代理（`ao-research`、`ao-review-diff`、可选 `ao-plan`）；并在 **Cursor、Claude Code、Codex** 上支持按需开启限域写 `ao-exec`（`--include-exec`，需 `--hook-profile full`，附带 Layer-2 `PreToolUse` 路径/命令门禁 + Layer-3 `SubagentStop` 快照审计；Antigravity 仅保留只读子代理）。
- 无需额外外部 API Key，直接复用宿主订阅/便宜档位，并由代码强制执行 SHA-256 防劫持与 `max_rounds=2` 上限。

## 3. 可选 3 工具并发 MCP（`--mode mcp` / `.mcpb`）

- 面向桌面端或 Bash 审批严格宿主按需开启，仅暴露 `offload`、`offload_batch`、`offload_job` 三个精简工具（schema 体积较 v1.5 缩减 71.5%）。

{_pick_sections(zh_secs, ("本地审计", "双向远程 CLI 对等卸载", "从哪来"))}
"""
    emit_doc("docs/modes.md", "Three Dispatch Modes", "Compare CLI-First, Host-Native Cheap Subagents, and Optional 3-Tool Concurrent MCP modes.", en_modes, raw_slug="modes", lang="en")
    emit_doc("zh/docs/modes.md", "三种派发模式", "对比 CLI-First、宿主原生便宜子代理与可选 3 工具并发 MCP 模式。", zh_modes, lang="zh")

    # --- 4. NEW: Best Practices & Daily Workflows (EN + ZH) ---
    en_workflows = """
Practical patterns refined from daily dogfooding across large codebases.

## 1. The Golden Rule: Pin Both Model AND Effort Tier

- **Never toggle to a cheaper model mid-conversation** for wrap-up chores or small edits — doing so invalidates the entire prefix KV cache and forces expensive full-context recomputation.
- **Never toggle `reasoning` / `effort` tiers mid-session** on the same flagship model either — most providers key prefix caches on model + reasoning config.
- Instead, keep Brain pinned and delegate low-SNR scans, diff reviews, and scoped edits to cheap workers via `agent-offload`.

## 2. Three Proven Daily Workflows

### Workflow A — Flagship Author + Heterogeneous Cheap Review (Complex Features)
1. Design and implement subtle architecture, concurrency, or security logic directly in your flagship Brain (`L3`).
2. Before opening a PR, run cross-family adversarial review under the hard `max_rounds=2` cap:
   ```bash
   python3 ~/.local/share/agent-offload/scripts/offload.py run -s review-diff --council --cwd . -p "Review git diff main...HEAD"
   ```
3. Adjudicate consensus vs. divergence in Brain, fix verified defects, and run at most one Round-2 confirmation.

### Workflow B — Cheap-First + Structured Escalation (Refactors & Grunt Work)
1. Let a cheap worker gather facts first (`research`) across multi-file call graphs or CI logs.
2. Hand off the distilled brief to a scoped write task (`exec`) with explicit file boundaries and a fast verification command — pass **goal, constraints, and file paths**, never a 200-line pseudocode essay:
   ```bash
   python3 ~/.local/share/agent-offload/scripts/offload.py run -s exec --files src/a.py src/b.py --verify-cmd "pytest -q tests/test_a.py" -p "Refactor token parser to reject empty expiry"
   ```
3. If the worker emits `[NEEDS_BRAIN_DECISION]` or `[STALL_DETECTED]`, Brain steps in with structured failure context.

### Workflow C — Long Tasks & Stage-1 → Stage-2 Handoff Capsules
- For jobs that might exceed host shell timeouts, launch detached (`<50ms` return) and pass Stage 1's output directly to Stage 2 without bloating Brain's context window:
  ```bash
  python3 ~/.local/share/agent-offload/scripts/offload.py start -s research --cwd . -p "Audit all config readers"
  python3 ~/.local/share/agent-offload/scripts/offload.py status <job_id>
  python3 ~/.local/share/agent-offload/scripts/offload.py run -s exec --handoff-from <job_id> --files scripts/cfg.py -p "Normalize env precedence"
  ```

## 3. Common Anti-Patterns to Avoid

| Anti-Pattern | Why It Hurts | Better Pattern |
| --- | --- | --- |
| Offloading high-density PRDs / editorial briefs | Lossy worker compression drops crucial framing nuance | Read primary prose directly in Brain (`L3-primary`) |
| Offloading a 1-line `git status` or 5-line typo fix | Process spawn overhead exceeds direct execution cost | Handle directly in Brain (`L0-tiny`) |
| Passing huge unscoped diffs at `--thinking high` | Workers over-think and hit 150s timeouts | Split large diffs by module or pass `--thinking low` |
| Using `--backend api` on `review-diff` or `research` | Tool-less HTTP API cannot read files or run `git diff` | Use `pi`/`codex`/`claude` for tool scenes; reserve `api` for `fast` |
| Pasting Brain's draft into `independent-plan` | Anchors the worker and destroys blind diversity | Keep `independent-plan` blind; pass drafts to `check-plan` instead |
"""
    zh_workflows = """
以下实战习惯提炼自 `agent-offload` 自身及多仓日常高频 Dogfooding。

## 1. 第一铁律：锁死旗舰模型 + 推理档位

- **绝不在同一会话中途切小模型做收尾**：哪怕只剩几行收尾小改，切换模型也会立刻击穿整条对话的前缀 KV Cache，引发全量上下文冷重算。
- **也不要在同一旗舰模型上中途切 `effort` / 思考档位**：多数推理后端的缓存键包含推理档位，中途切档同样失效。
- **正确做法**：大脑全程锁死不动，把多文件扫描、Diff 审查、机械补单测等高噪音子任务通过 `agent-offload` 甩给便宜子进程。

## 2. 三套高频日常工作流

### 工作流 A — 旗舰主笔 + 便宜异构对抗审查（复杂特性首选）
1. 架构设计、并发安全与核心业务逻辑留在旗舰大脑直写（`L3`）。
2. 提交 PR 前，派两个不同家族便宜模型并行做对抗审查（受 `max_rounds=2` 硬上限保护）：
   ```bash
   python3 ~/.local/share/agent-offload/scripts/offload.py run -s review-diff --council --cwd . -p "审查 git diff main...HEAD"
   ```
3. 大脑根据双模型共识与分歧裁决真 Bug、修复并补单测，最多复核第 2 轮即可合入。

### 工作流 B — 便宜手脚先行 + 结构化升级大脑（重构/批改/补单测）
1. 先派 `research` 只读扫描跨文件调用链或长 CI 日志，避免原始噪音刷爆大脑上下文。
2. 再派 `exec` 限定文件边界并附带快速校验命令——只传**目标、硬约束与精确文件清单**，不要写几百行伪代码：
   ```bash
   python3 ~/.local/share/agent-offload/scripts/offload.py run -s exec --files src/a.py src/b.py --verify-cmd "pytest -q tests/test_a.py" -p "重构 token 解析并拒绝空过期时间"
   ```
3. 一旦手脚撞墙输出 `[NEEDS_BRAIN_DECISION]` 或 `[STALL_DETECTED]`，大脑带着结构化失败上下文接管最难的那一步。

### 工作流 C — 长任务异步化 + 阶段间交接胶囊
- 可能超出宿主 Shell 超时上限的任务用 `start` 异步派发（`<50ms` 返回），再用 `--handoff-from` 把阶段 1 结果直接交给阶段 2，不经大脑中转膨胀上下文：
  ```bash
  python3 ~/.local/share/agent-offload/scripts/offload.py start -s research --cwd . -p "梳理全部配置读取入口"
  python3 ~/.local/share/agent-offload/scripts/offload.py status <job_id>
  python3 ~/.local/share/agent-offload/scripts/offload.py run -s exec --handoff-from <job_id> --files scripts/cfg.py -p "统一环境变量优先级"
  ```

## 3. 避坑反模式清单

| 常见反模式 | 为什么吃亏 | 推荐替代做法 |
| --- | --- | --- |
| 把高密度 PRD / 写作 Brief 丢给 `research` 压缩 | 便宜模型有损压缩会丢掉关键 framing 细节 | 一手高密度文档留在旗舰大脑直读（`L3-primary`） |
| 连 `git status` 或 5 行明确小改都卸载 | 子进程冷启动开销大于直接执行 | 极小操作大脑直办（`L0-tiny`） |
| 超大 diff 直接开 `--thinking high` 一次性审 | 便宜模型容易单轮过度思考触发 150s 超时 | 按目录拆分切片，或加 `--thinking low` |
| 用 `--backend api` 跑 `review-diff` / `research` | 纯 HTTP API 无文件与 Shell 工具会报 `[API_REQUIRES_TOOLS]` | 需读文件用 `pi`/`codex`/`claude`；`api` 专用于 `<1s` 的 `fast` |
| 把大脑方案贴给 `independent-plan` | 锚定偏见会毁掉盲审的多样性 | 盲拟走 `independent-plan`，查验已有方案走 `check-plan` |
"""
    emit_doc("docs/workflows.md", "Best Practices & Daily Workflows", "Proven Brain-Hands workflows, KV-cache pinning discipline, async handoff capsules, and anti-patterns.", en_workflows, raw_slug="workflows", lang="en")
    emit_doc("zh/docs/workflows.md", "最佳实践与日常工作流", "KV Cache 保护铁律、三套高频分工工作流与常见反模式避坑清单。", zh_workflows, lang="zh")

    # --- 5. NEW: CLI Command Reference (EN + ZH) ---
    offload_backends = _offload_backend_names(root)
    en_offload_backend_enum = ", ".join(f"`{name}`" for name in offload_backends)
    zh_offload_backend_enum = "/".join(f"`{name}`" for name in offload_backends)
    en_cli = r"""
Complete reference for `python3 ~/.local/share/agent-offload/scripts/offload.py` (100% Python 3.10+ stdlib).

## Core Execution Commands

| Command | Purpose | Common Flags |
| --- | --- | --- |
| `offload.py show` | Inspect active cheap workers, scenes, guard policy & syntax | `--cwd <dir>`, `--json`, `--lang en\|zh` |
| `offload.py run` | Execute a synchronous offloaded scene or specialist role/pack | `-s <scene>`, `--role <id>`, `--roles <a,b>`, `--pack <id>`, `-p "<brief>"`, `--cwd <dir>`, `-b <backend>`, `--thinking low\|medium\|high`, `--files <paths...>`, `--verify-cmd "<cmd>"`, `--worktree`, `--council`, `--council-models <m1,m2>`, `--gray`, `--allow-external`, `--handoff-from <job_id>`, `--force` |
| `offload.py batch` | Run 1–6 independent tasks in parallel (blocks overlapping writes) | `--tasks-json <file\|->`, `--cwd <dir>`, `--max-concurrency <n>`, `--json` |
| `offload.py start` | Launch a detached async worker (`<50ms` return, zero daemon) | `-s <scene>`, `--role <id>`, `-p "<brief>"`, `--cwd <dir>`, `-b <backend>`, `--thinking low\|medium\|high`, `--files <paths...>`, `--worktree`, `--verify-cmd "<cmd>"`, `--allow-external`, `--handoff-from <job_id>`, `--force`, `--json` |
| `offload.py status [job_id]` | Check running/completed/paused async job states | `--json` |
| `offload.py result <job_id>` | Collect finished output & receipt from an async job | `--json` |
| `offload.py cancel <job_id>` | Terminate an async worker and preserve partial brief | `--json` |
| `offload.py resume <job_id>` | Resume a `needs_input` paused job (clarification or TTY-only human approval) | `--input "<text>"`, `--confirmed`, `--json` |

## Setup, Diagnostics & Governance

| Command | Purpose | Common Flags |
| --- | --- | --- |
| `offload.py setup` | Scan installed CLIs, bind cheap worker/fast models, emit snippets | `-i` / `--interactive`, `--bind <backend>=<model>`, `--write`, `--smoke`, `--json` |
| `offload.py doctor` | Run full environment, PATH/nvm, permissions, hook & MCP self-check | `--cwd <dir>`, `--no-mcp`, `--lang en\|zh`, `--json` |
| `offload.py discover` | List detected local backends and available built-in/custom scenes | `--cwd <dir>`, `--lang en\|zh`, `--json` |
| `offload.py ui` | Open zero-dependency audit & savings dashboard (loopback `http://127.0.0.1:8765` by default; opt-in `--lan`/`--tls-cert`/`--public-url` dual-mode) | `[start\|stop\|status\|on\|off\|rotate-key]`, `--host`, `--port 8765`, `--lan`, `--tls-cert`, `--tls-key`, `--public-url`, `--trust-proxy`, `--allow-host`, `--cwd <dir>`, `--no-open` |
| `offload.py serve` | Run opt-in remote CLI peer offload server (L1 stateless read / opt-in L2 scoped patch, zero exported credentials) | `--host`, `--port 8766`, `--lan`, `--tls-cert`, `--tls-key`, `--allow-scene`, `--allow-l2-patch`, `--backend`, `--max-daily-runs`, `--max-rpm`, `--peers-file` |
| `offload.py stats` | Show token savings, KV-cache hit rate & scene attribution funnel | `--today` / `--7d` / `--all`, `--breakdown`, `--lang en\|zh`, `--json` |
| `offload.py budget` | View or reset cross-CLI daily/session spend ledger (`budget.json`) | `--cwd <dir>`, `--session-id <id>`, `--reset today\|daily\|session\|all`, `--json` |
| `offload.py sessions` | Inspect, back up, restore, pin, or prune AO-created external worker sessions (`sessions.db` + 7-day backup) | `list [--state ...] [--unmanaged]`, `show <key>`, `prune [--apply] [--unmanaged] [--dead-worktrees]`, `restore <key>`, `pin\|unpin <key>`, `policy [--auto-cleanup on\|off] [--timing after_idle\|immediate] [--grace-minutes <n>] [--retention-days <d>]`, `--json` |
| `offload.py policy` | Manage standalone `PreToolUse` guard profile (`balanced` / `prose` / `bypass` / `permissive-read`) | `show`, `set [workspace] --profile <p> [--default] [--dispatch-mode external\|native\|hybrid]`, `clear [workspace\|--default]` |
| `offload.py trust-repo` | SHA-256 pin or inspect project-local `.agent-offload/scenes/` | `[<dir>]`, `--status`, `--revoke`, `--json` |
| `offload.py init-host` | Compile host-native cheap subagents (`ao-research`, `ao-review-diff`, optional `ao-plan`/`ao-exec`) | `<cursor\|claude-code\|codex\|antigravity>`, `--mode native\|hybrid\|external`, `--cheap-model <m>`, `--include-plan`, `--include-exec`, `--hook-profile full\|subagent-only`, `--dry-run`, `--uninstall` |
| `offload.py inventory` | Collect sanitized offline snapshot for cold-path routing tuning | `--cwd <dir>`, `--smoke`, `--json` |
| `offload.py tune` | Validate, apply (CAS + TTY gated), or roll back a routing plan | `--validate <plan.json>`, `--apply <plan.json>`, `--rollback`, `--json` |
| `offload.py optimize` | Preview, apply, inspect history, or conflict-safely roll back SLO optimizations & policy | `--plan`, `--apply --hash <h>`, `--history`, `--rollback <tx>`, `--keep-current`, `--force`, `--mode notify\|auto\|off`, `--dismiss <key>`, `--reenable <key>`, `--json` |
| `offload.py feedback` | Record explicit quality feedback (`--up` / `--down`) for Beta scoring | `--up\|--down <run_id>`, `--json` |
| `offload.py scores` | Inspect, reset, or unblock local 14-day decayed Beta posterior scores | `[list\|reset\|unblock] [<target_key>]`, `--all`, `--json` |
| `offload.py fingerprint` | Run or inspect keyless model fingerprint & degradation checks via hot-plug diagnostic plugin | `run [<target>] [--mode quick\|baseline\|iq\|identity] [--pin-baseline]`, `baseline [<target>]`, `status [<target>]`, `--json` |
| `offload.py update` | Cold-path version check, auto-upgrade mode, snooze, or manual apply (core + plugins) | `--check`, `--mode auto\|notify\|off`, `--plugins-auto` / `--no-plugins-auto`, `--apply`, `--no-plugins`, `--snooze <X.Y.Z>`, `--clear-snooze`, `--disable`, `--enable`, `--json` |
| `offload.py uninstall` | Surgical one-click removal of hooks, native agents & optional MCP entries | `--host <h>`, `--dry-run`, `--purge`, `--yes`, `--json` |

## Plugin Ecosystem & Pricing Catalog

| Command | Purpose | Common Flags |
| --- | --- | --- |
| `offload.py plugin` | Manage built-in & external connectors, specialist roles, diagnostic plugins, and packs | `list`, `search`, `info`, `on`, `off`, `add`, `rm`, `update`, `preset <essentials\|minimal\|all>`, `dump`, `refresh`, `validate [--conformance]`, `doctor`, `scaffold`, `reconcile-defaults` |
| `offload.py catalog` | Sync or inspect local model-pricing catalog (`openrouter` / `models.dev`) | `[sync\|status]`, `--source openrouter\|models.dev\|all`, `--timeout <sec>`, `--json` |

## Key Environment Variables

| Variable | Description |
| --- | --- |
| `AGENT_OFFLOAD_CONFIG` | Custom path to `config.json` (default: `~/.config/agent-offload/config.json`) |
| `AGENT_OFFLOAD_STATE_ROOT` | Custom private state directory (default: `$XDG_STATE_HOME/agent-offload`) |
| `AGENT_OFFLOAD_LANG` | Force CLI & receipt language (`en` or `zh`) |
| `AGENT_OFFLOAD_STRICT` | Set `1` to enforce hard blocking on repeated explore/test loops |
| `OFFLOAD_BACKEND` | Override default worker backend (__OFFLOAD_BACKEND_ENUM__) |
| `OFFLOAD_WORKER_MODEL` / `OFFLOAD_FAST_MODEL` | Override bound worker/fast cheap model IDs |
| `OFFLOAD_CUSTOM_CMD` | Shell command template for `custom` backend (e.g. `ollama run qwen2.5-coder:14b {prompt}`) |
| `OFFLOAD_FORBIDDEN_MODELS` | Comma-separated extra flagship model patterns blocked from worker dispatch |
""".replace("__OFFLOAD_BACKEND_ENUM__", en_offload_backend_enum)
    zh_cli = r"""
`python3 ~/.local/share/agent-offload/scripts/offload.py` 完整命令参考（100% Python 3.10+ 标准库）。

## 核心执行命令

| 命令 | 用途 | 常用参数 |
| --- | --- | --- |
| `offload.py show` | 查看当前已绑定的便宜 Worker、可用场景、护栏策略与语法 | `--cwd <dir>`、`--json`、`--lang en\|zh` |
| `offload.py run` | 同步执行单个卸载场景或专家角色/组合包 | `-s <scene>`、`--role <id>`、`--roles <a,b>`、`--pack <id>`、`-p "<brief>"`、`--cwd <dir>`、`-b <backend>`、`--thinking low\|medium\|high`、`--files <paths...>`、`--verify-cmd "<cmd>"`、`--worktree`、`--council`、`--council-models <m1,m2>`、`--gray`、`--allow-external`、`--handoff-from <job_id>`、`--force` |
| `offload.py batch` | 并行运行 1–6 个独立任务（自动阻断重叠文件写冲突） | `--tasks-json <file\|->`、`--cwd <dir>`、`--max-concurrency <n>`、`--json` |
| `offload.py start` | 异步拉起独立子进程（`<50ms` 立即返回，零常驻守护进程） | `-s <scene>`、`--role <id>`、`-p "<brief>"`、`--cwd <dir>`、`-b <backend>`、`--thinking low\|medium\|high`、`--files <paths...>`、`--worktree`、`--verify-cmd "<cmd>"`、`--allow-external`、`--handoff-from <job_id>`、`--force`、`--json` |
| `offload.py status [job_id]` | 查看异步任务运行、完成或暂停状态 | `--json` |
| `offload.py result <job_id>` | 拉取异步任务最终输出与回执 | `--json` |
| `offload.py cancel <job_id>` | 中止异步任务并保留已产出部分摘要 | `--json` |
| `offload.py resume <job_id>` | 恢复 `needs_input` 暂停任务（补充澄清或 TTY 人工确认） | `--input "<text>"`、`--confirmed`、`--json` |

## 安装配置、体检与治理命令

| 命令 | 用途 | 常用参数 |
| --- | --- | --- |
| `offload.py setup` | 并行扫描本机 CLI、区分便宜/旗舰模型并写入配置与接入片段 | `-i` / `--interactive`、`--bind <backend>=<model>`、`--write`、`--smoke`、`--json` |
| `offload.py doctor` | 一键体检 Python、PATH/nvm、权限、Hook 与 MCP 启动状态 | `--cwd <dir>`、`--no-mcp`、`--lang en\|zh`、`--json` |
| `offload.py discover` | 列出本机可用后端与内置/自定义场景 | `--cwd <dir>`、`--lang en\|zh`、`--json` |
| `offload.py ui` | 打开零依赖审计与配置看板（默认本机 `http://127.0.0.1:8765`；支持显式开启 `--lan`/`--tls-cert`/`--public-url` 双模权限门禁） | `[start\|stop\|status\|on\|off\|rotate-key]`、`--host`、`--port 8765`、`--lan`、`--tls-cert`、`--tls-key`、`--public-url`、`--trust-proxy`、`--allow-host`、`--cwd <dir>`、`--no-open` |
| `offload.py serve` | 启动可选的远程对等 CLI 卸载服务端（L1 无状态只读 / 可选 L2 限域补丁，绝不导出账号与凭据） | `--host`、`--port 8766`、`--lan`、`--tls-cert`、`--tls-key`、`--allow-scene`、`--allow-l2-patch`、`--backend`、`--max-daily-runs`、`--max-rpm`、`--peers-file` |
| `offload.py stats` | 统计省流 Token、KV 命中率与场景归因漏斗 | `--today` / `--7d` / `--all`、`--breakdown`、`--lang en\|zh`、`--json` |
| `offload.py budget` | 查看或重置跨 CLI 每日/单会话消费账本（`budget.json`） | `--cwd <dir>`、`--session-id <id>`、`--reset today\|daily\|session\|all`、`--json` |
| `offload.py sessions` | 查看、本地备份、还原、固定或清理 AO 自建的外部子代理会话（SQLite 台账 + 7 天备份） | `list [--state ...] [--unmanaged]`、`show <key>`、`prune [--apply] [--unmanaged] [--dead-worktrees]`、`restore <key>`、`pin\|unpin <key>`、`policy [--auto-cleanup on\|off] [--timing after_idle\|immediate] [--grace-minutes <n>] [--retention-days <d>]`、`--json` |
| `offload.py policy` | 管理独立 `PreToolUse` 护栏策略（`balanced` / `prose` / `bypass` / `permissive-read`） | `show`、`set [workspace] --profile <p> [--default] [--dispatch-mode external\|native\|hybrid]`、`clear [workspace\|--default]` |
| `offload.py trust-repo` | 对项目级 `.agent-offload/scenes/` 做 SHA-256 信任锁定或查询 | `[<dir>]`、`--status`、`--revoke`、`--json` |
| `offload.py init-host` | 为宿主编译原生便宜子代理（`ao-research`、`ao-review-diff`，可选 `ao-plan`/`ao-exec`） | `<cursor\|claude-code\|codex\|antigravity>`、`--mode native\|hybrid\|external`、`--cheap-model <m>`、`--include-plan`、`--include-exec`、`--hook-profile full\|subagent-only`、`--dry-run`、`--uninstall` |
| `offload.py inventory` | 采集脱敏离线本地快照供冷路径路由调优 | `--cwd <dir>`、`--smoke`、`--json` |
| `offload.py tune` | 校验、原子应用（CAS + TTY 保护）或回滚路由方案 | `--validate <plan.json>`、`--apply <plan.json>`、`--rollback`、`--json` |
| `offload.py optimize` | 预览、应用、查看变更历史或三方冲突安全回滚 SLO 优化及自动优化策略 | `--plan`、`--apply --hash <h>`、`--history`、`--rollback <tx>`、`--keep-current`、`--force`、`--mode notify\|auto\|off`、`--dismiss <key>`、`--reenable <key>`、`--json` |
| `offload.py feedback` | 为某次运行记录人工质量反馈（`--up` / `--down`）更新 Beta 分数 | `--up\|--down <run_id>`、`--json` |
| `offload.py scores` | 查看、重置或解封本地 14 天衰减 Beta 能力评分 | `[list\|reset\|unblock] [<target_key>]`、`--all`、`--json` |
| `offload.py fingerprint` | 通过可热插拔诊断插件执行或查看零密钥模型指纹与降智检测 | `run [<target>] [--mode quick\|baseline\|iq\|identity] [--pin-baseline]`、`baseline [<target>]`、`status [<target>]`、`--json` |
| `offload.py update` | 冷路径检查新版本、配置自动升级模式、延迟提醒或立即升级（核心 + 插件） | `--check`、`--mode auto\|notify\|off`、`--plugins-auto` / `--no-plugins-auto`、`--apply`、`--no-plugins`、`--snooze <X.Y.Z>`、`--clear-snooze`、`--disable`、`--enable`、`--json` |
| `offload.py uninstall` | 一键精准卸载 Hook、原生子代理与可选 MCP 配置（不误删无关项） | `--host <h>`、`--dry-run`、`--purge`、`--yes`、`--json` |

## 插件生态与价格目录命令

| 命令 | 用途 | 常用参数 |
| --- | --- | --- |
| `offload.py plugin` | 管理内置与外部连接器、专家角色、诊断插件与组合包 | `list`、`search`、`info`、`on`、`off`、`add`、`rm`、`update`、`preset <essentials\|minimal\|all>`、`dump`、`refresh`、`validate [--conformance]`、`doctor`、`scaffold`、`reconcile-defaults` |
| `offload.py catalog` | 同步或查看本机模型价格目录（`openrouter` / `models.dev`） | `[sync\|status]`、`--source openrouter\|models.dev\|all`、`--timeout <sec>`、`--json` |

## 常用环境变量

| 环境变量 | 说明 |
| --- | --- |
| `AGENT_OFFLOAD_CONFIG` | 自定义 `config.json` 路径（默认 `~/.config/agent-offload/config.json`） |
| `AGENT_OFFLOAD_STATE_ROOT` | 自定义私有状态目录（默认 `$XDG_STATE_HOME/agent-offload`） |
| `AGENT_OFFLOAD_LANG` | 指定 CLI 与回执语言（`en` 或 `zh`） |
| `AGENT_OFFLOAD_STRICT` | 设为 `1` 时对重复探索/测试循环执行硬拦截 |
| `OFFLOAD_BACKEND` | 临时覆盖默认后端（__OFFLOAD_BACKEND_ENUM__） |
| `OFFLOAD_WORKER_MODEL` / `OFFLOAD_FAST_MODEL` | 临时覆盖绑定的便宜 Worker / Fast 模型 ID |
| `OFFLOAD_CUSTOM_CMD` | `custom` 后端自定义命令模板（如 `ollama run qwen2.5-coder:14b {prompt}`） |
| `OFFLOAD_FORBIDDEN_MODELS` | 逗号分隔的额外禁止派发旗舰模型名 |
""".replace("__OFFLOAD_BACKEND_ENUM__", zh_offload_backend_enum)
    emit_doc("docs/cli-reference.md", "CLI Command Reference", "Complete CLI subcommands, flags, and environment variables for offload.py.", en_cli, raw_slug="cli-reference", lang="en")
    emit_doc("zh/docs/cli-reference.md", "CLI 命令速查手册", "offload.py 全部核心执行命令、治理工具与环境变量速查表。", zh_cli, lang="zh")

    # --- 6. NEW: Troubleshooting & Guardrail Codes (EN + ZH) ---
    guard_codes_en = """
## Guardrail & Diagnostic Markers

| Marker / Error | Meaning | How to Resolve |
| --- | --- | --- |
| `[FLAGSHIP_LEAK_DETECTED]` | Worker resolved to a forbidden flagship tier or unbound bare CLI default | Bind a cheap model via `offload.py setup -i --write` or check `route_groups` |
| `[READ_ONLY_VIOLATION]` | Read-only worker modified files in the repository | Inspect `git status` / `git diff`, discard unwanted edits, and prefer `codex` or `pi` for pre-execution read-only sandboxing |
| `[TRUST_VIOLATION]` | Scoped `exec` worker edited files outside declared `--files` | Review out-of-scope diffs and pass exact owned paths via `--files` |
| `[UNVERIFIED_PATH]` | Worker cited a `[VERIFIED]` file:line that does not match disk | Verify the symbol directly in code before acting on it |
| `[API_REQUIRES_TOOLS]` | Tool-less `backend=api` was called on a tool-dependent scene (`research`, `review-diff`, etc.) | Switch to a CLI/ACP backend (`pi`, `codex`, `claude`) or use `scene=fast` |
| `[MAX_ROUNDS_EXCEEDED]` | Scene reached its persisted `max_rounds=2` cap in `rounds.json` | Escalate and decide in Brain instead of looping (pass `--force` only to start a deliberate new cycle) |
| `[STALL_DETECTED]` / `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]` | Worker stalled, looped on identical errors, or tripped the failure breaker | Escalate to Brain with the structured error context; reset breaker only after fixing root cause |
| `[DIRECT_READ_RECOMMENDED]` / `[PROXY_MASKING_DETECTED]` | Primary source is too dense or masked for lossy summary | Read the source file directly in Brain |
| `config_error` (401/403/missing login) | Auth or CLI login failure (fast-fails in `<1s` without poisoning breaker) | Run `offload.py doctor` and re-authenticate the target CLI |
| Mid-thinking 150s timeout | Worker over-thought a large diff on a single turn | Split into smaller file slices or lower `--thinking low` |
"""
    guard_codes_zh = """
## 护栏标记与常见错误码对照

| 标记 / 报错 | 含义 | 处理方法 |
| --- | --- | --- |
| `[FLAGSHIP_LEAK_DETECTED]` | Worker 命中禁止派发的旗舰模型或未绑定的裸 CLI 默认值 | 运行 `offload.py setup -i --write` 绑定便宜模型，或检查 `route_groups` 配置 |
| `[READ_ONLY_VIOLATION]` | 只读场景下 Worker 改动了仓库文件 | 用 `git status` / `git diff` 核查并清理越权改动，优先用 `codex` 或 `pi` 获得执行前只读隔离 |
| `[TRUST_VIOLATION]` | `exec` 写入越出了 `--files` 声明的文件边界 | 检查越界改动并精确传入 `--files` 列表 |
| `[UNVERIFIED_PATH]` | Worker 标 `[VERIFIED]` 的文件或行号在磁盘上校验不通过 | 动手前先由大脑直接核验真实代码行 |
| `[API_REQUIRES_TOOLS]` | 无工具 HTTP `backend=api` 被用于需要读文件/命令的场景 | 改用 `pi` / `codex` / `claude` 等 CLI 后端，或仅在纯文本 `fast` 场景使用 `api` |
| `[MAX_ROUNDS_EXCEEDED]` | 审查/校验场景触达 `rounds.json` 持久化的 `max_rounds=2` 硬上限 | 停止死循环并交回大脑拍板（仅明确开启新一轮周期时才传 `--force`） |
| `[STALL_DETECTED]` / `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]` | Worker 陷入重复报错卡死或触发熔断 | 带着结构化错误上下文交由旗舰大脑处理；排查根因后再重置熔断器 |
| `[DIRECT_READ_RECOMMENDED]` / `[PROXY_MASKING_DETECTED]` | 原文信息密度过高或存在代理遮蔽，不宜二次压缩 | 由旗舰大脑直接读取一手文件 |
| `config_error`（401/403/未登录） | 鉴权或模型配置缺失（`<1s` 快速失败，不污染 30 分钟熔断器） | 运行 `offload.py doctor` 检查对应 CLI 登录与模型绑定 |
| 思考超时（150s timeout） | 单次任务/diff 过大导致便宜模型单轮思考过久 | 按目录切片拆小，或显式降为 `--thinking low` |
"""
    en_ts = _pick_sections(en_secs, ("Troubleshooting",)) + "\n" + guard_codes_en
    zh_ts = _pick_sections(zh_secs, ("常见问题",)) + "\n" + guard_codes_zh
    emit_doc("docs/troubleshooting.md", "Troubleshooting & Error Codes", "Environment fixes (Linux, nvm, Windows, non-git) and resolution guide for all agent-offload guardrail markers.", en_ts, raw_slug="troubleshooting", lang="en")
    emit_doc("zh/docs/troubleshooting.md", "排障与护栏码手册", "Linux/nvm/Windows 环境排障及全部护栏拦截码速查解决方案。", zh_ts, lang="zh")

    # --- 7. Comparison & Benchmarks (EN + ZH — fixed ZH heading match!) ---
    en_cmp = _pick_sections(en_secs, ("How `agent-offload` Compares", "Battle-Tested Multi-Model Recipes", "Measured Cold-Start"))
    zh_cmp = _pick_sections(zh_secs, ("和谁比", "实战验证的多模型分工配方", "实测冷启动"))
    emit_doc("docs/comparison.md", "Comparison & Benchmarks", "Candid comparison with multi-agent tools, KV-cache multi-model recipes, and measured dogfooding benchmarks.", en_cmp, raw_slug="comparison", lang="en")
    emit_doc("zh/docs/comparison.md", "生态对比与实测基准", "与主流多 Agent 编排工具的坦诚对比、多模型分工配方与实测冷启动/命中率数据。", zh_cmp, lang="zh")

    # --- 8. Mechanical Guardrails (EN + ZH) ---
    en_guard = _pick_sections(en_secs, ("Mechanical Guardrails",))
    zh_guard = _pick_sections(zh_secs, ("机械护栏",))
    emit_doc("docs/guardrails.md", "Mechanical Guardrails & Cost Governance", "Code-enforced flagship protection, tiered read-only verification, max_rounds=2 caps, budget ledger, and 3-tier scene trust policy.", en_guard, raw_slug="guardrails", lang="en")
    emit_doc("zh/docs/guardrails.md", "机械护栏与成本治理", "代码级旗舰防误烧、分层只读验证、max_rounds=2 硬上限、跨 CLI 预算账本与三层场景信任策略。", zh_guard, lang="zh")

    # --- 9. NEW: Clean Public Architecture Overview (replaces raw internal RFC dumps in sidebar) ---
    en_arch = f"""
`agent-offload` is built around strict **Cold-Path / Hot-Path separation** and **100% Python 3.10+ stdlib zero-dependency execution**.

## 1. Cold-Path vs. Hot-Path Invariant

- **Hot Path (`<= 5ms` in-process · offline · read-only config):**
  - `pre_tool_guard.py` observes X-axis noise signals (`read_burst`, `edit_burst`, `shell_explore_burst`, `l0_drift`) and appends lockless candidate events to `routing_events.jsonl`.
  - `runner.py` resolves `role_pool` / virtual `route_groups`, enforces read-only isolation + `rounds.json` caps, writes `audit.jsonl`, updates decayed Beta posteriors, and prints a concise `⚡ AO:` receipt.
  - The hot path **never** calls an extra LLM to route, **never** hits the network for scoring, and **never** mutates `config.json`.
- **Cold Path (low-frequency · user-triggered):**
  - `offload.py inventory --json` gathers a sanitized local snapshot (`base_config_sha256`, local `routing_scores`, gateway warnings).
  - Your own flagship Brain proposes a 2–3 tier heterogeneous fallback ladder against the [4-Band Capability Baseline]({BASE_PATH}/docs/routing-baseline/).
  - `offload.py tune --validate` & `tune --apply` enforce fail-closed CAS checksum verification and interactive TTY confirmation for security-sensitive keys.

## 2. Empirical Decayed Beta Scoring & Virtual `route_groups`

- **14-Day Half-Life Beta Posterior (`scripts/routing_scores.py`):** Scores stay strictly bounded in `(0, 100)` (`100 * α_d / (α_d + β_d)`), eliminating fixed-delta inflation. Gray-zone runs use an isolated `<scene>@gray` bucket, and `review-diff` / `check-plan` never auto-earn positive score merely for returning `NO_ISSUES_FOUND`.
- **Fail-Closed `route_groups`:** Logical gateway aliases (LiteLLM, OpenRouter, custom routers) declare capability band, billing mode, and failover ownership in a top-level map rejected safely by older builds, backed by runtime `[FLAGSHIP_LEAK_DETECTED]` checks.
- **Two-Class Outage-Only Fallback:** `role_pool` switches to backup strictly on external availability outages (`429` / `5xx` / missing CLI) on read scenes — never on write scenes, timeouts, or silent flagship upgrades.

## 3. Multi-Plane Execution: Local CLIs / ACP + Host-Native + Plugins + Remote Peers

- **External CLIs & Universal ACP (`scripts/acp_client.py`):** Spawn any local CLI (`pi`, `codex`, `claude`, `opencode`, `kimi`, `gemini`, `grok`, `custom`), zero-dep `<1s` HTTP `api`, or declarative JSON-RPC stdio ACP agents (`agents.json`).
- **Host-Native Cheap Subagents (`scripts/host_compiler.py`):** Compile user-scope read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`) for Cursor, Claude Code, Codex, and Antigravity, plus opt-in Layer-2/3 guarded scoped-write `ao-exec` (`--include-exec` with `--hook-profile full`) on Cursor, Claude Code, and Codex with SHA-256 anti-shadowing verification.
- **Plugin Micro-Kernel (`scripts/plugin_registry.py`, `scripts/plugin_rpc.py`):** {reg_total} registered plugins ({reg_builtin_count} `builtin/*` + {reg_official_count} `official/*` in [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins)) across `connector`/`role`/`host`/`pack`, Tier-2 ephemeral `stdio-rpc` (`env={{}}`, verify-on-exec `tree_sha256`), outbound exfil scanning, nonce `handoff_capsule`, and TTY-gated `needs_input` linked `resume`.
- **Bidirectional Remote Peer Offload (`scripts/peer_offload.py`):** Share idle CLI quotas across machines via `offload.py serve` ↔ `backend=remote` / `peer:<id>` (L1 stateless read-only or opt-in L2 sandboxed diff patches, TLS leaf pinning, DNS-rebinding SSRF guard, per-peer quotas).
- **4-Channel SLO, Upstream Anomaly Attribution & Conflict-Safe `optimize` (`scripts/routing_attribution.py`, `scripts/routing_optimizer.py`):** Cold-path 5-class anomaly classification with anti-flapping gates, `config.json.lock` transactional optimization, 3-way conflict rollback, and dual-mode Web Control Plane (`scripts/ui_auth.py`, `scripts/ui_workbench.py`, `scripts/ui_polish.py`).

## 4. Private State & Zero-Dependency Isolation

- Runtime logs, traces, round counters, budget ledger, and routing scores default to `$XDG_STATE_HOME/agent-offload` (`0700`/`0600`), never shared `/tmp`.
- This documentation site lives strictly in `website/` for GitHub Pages CI; the local CLI, MCP server, local dashboard (`offload.py ui`), and `.mcpb` bundle remain 100% Python stdlib with zero third-party packages.

> **Contributor Engineering RFCs:** Deep implementation specs and acceptance criteria live in [`docs/specs/` on GitHub]({REPO_URL}/tree/main/docs/specs).
"""
    zh_arch = f"""
`agent-offload` 围绕**冷热路径严格分离**与 **100% Python 3.10+ 标准库零依赖**构建。

## 1. 冷热路径分离铁律

- **热路径（进程内 `<= 5ms` · 纯离线 · 绝不改写 `config.json`）：**
  - `pre_tool_guard.py` 观测 X 轴高噪音信号（`read_burst`、`edit_burst`、`shell_explore_burst`、`l0_drift`），并以无锁 `O_APPEND` 记录返工候选事件。
  - `runner.py` 解析 `role_pool` 与虚拟 `route_groups`，执行分层只读隔离与 `rounds.json` 轮次上限，落盘 `audit.jsonl` 并输出可读 `⚡ AO:` 回执。
  - 热路径**绝不**额外调 LLM 做路由、**绝不**为评分发网络请求、**绝不**静默改动用户配置文件。
- **冷路径（低频 · 人工触发）：**
  - `offload.py inventory --json` 离线采集脱敏快照（含 `base_config_sha256`、本地实证 `routing_scores` 与单点故障预警）。
  - 由你的旗舰大脑结合 [4 档能力基线]({BASE_PATH}/zh/docs/routing-baseline/) 生成 2–3 级异构回退阶梯。
  - `offload.py tune --validate` 与 `tune --apply` 通过 CAS 哈希校验与安全键交互式 TTY 确认，fail-closed 原子落盘并支持一键 `--rollback`。

## 2. 14 天衰减 Beta 评分与虚拟路由组

- **反通胀 Beta 后验（`scripts/routing_scores.py`）：** 分数严格有界在 `(0, 100)`，自然衰减半衰期 14 天；灰区使用独立 `<scene>@gray` 分桶防止评分震荡；审查类场景（`review-diff`、`check-plan`）严禁因直接返回 `NO_ISSUES_FOUND` 而自动加分。
- **Fail-Closed 虚拟 `route_groups`：** 原生适配 LiteLLM、OpenRouter 与私有网关别名，声明能力档位、计费池与容灾归属，叠加运行时 `[FLAGSHIP_LEAK_DETECTED]` 校验。
- **仅宕机回退（Outage-Only Fallback）：** `role_pool` 仅在只读场景遭遇 `429`/`5xx`/CLI 缺失等外部故障时切备选，绝不在写场景、超时或质量失败时静默升级旗舰。

## 3. 多平面执行：本地 CLI / ACP + 宿主原生子代理 + 插件生态 + 远程对等节点

- **外部 CLI 与通用 ACP（`scripts/acp_client.py`）：** 统一调度本机 `pi`、`codex`、`claude`、`opencode`、`kimi`、`gemini`、`grok`、`custom`、`<1s` 纯标准库 HTTP `api` 以及声明式 JSON-RPC stdio ACP Agent（`agents.json`）。
- **宿主原生便宜子代理（`scripts/host_compiler.py`）：** 为 Cursor、Claude Code、Codex、Antigravity 一键编译只读便宜子代理，并在 Cursor、Claude Code、Codex 上支持可选 Layer-2/3 限域写 `ao-exec`（`--include-exec`，需 `--hook-profile full`），均强制 SHA-256 防同名劫持校验。
- **插件微内核（`scripts/plugin_registry.py`、`scripts/plugin_rpc.py`）：** 收录 {reg_total} 个标准插件（{reg_builtin_count} `builtin/*` + {reg_official_count} `official/*`，独立维护于 [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins)），覆盖 `connector`/`role`/`host`/`pack` 4 轴，支持 Tier-2 短生命周期 `stdio-rpc`（`env={{}}` + 执前 `tree_sha256`）、出站防泄密、防注入 `handoff_capsule` 与 TTY 审批门禁 `needs_input` 续跑。
- **双向远程 CLI 对等卸载（`scripts/peer_offload.py`）：** 通过 `offload.py serve` ↔ `backend=remote` / `peer:<id>` 跨机共享空闲 CLI 额度（默认 L1 只读，可选 L2 沙箱补丁，内置 TLS 钉扎、SSRF 防重绑定与每节点配额）。
- **4 通道 SLO、上游异常归因与冲突安全自优化（`scripts/routing_attribution.py`、`scripts/routing_optimizer.py`）：** 冷路径 5 类上游异常归因防抖动门禁、`config.json.lock` 事务优化与三路冲突回滚，配套本地/远程双模 Web 控制平面（`ui_auth.py` / `ui_workbench.py` / `ui_polish.py`）。

## 4. 私有状态隔离与零依赖红线

- 日志、审计轨迹、轮次计数、预算账本与评分数据默认存入 `$XDG_STATE_HOME/agent-offload`（权限 `0700`/`0600`），不再放进共享 `/tmp`。
- 本官网与文档站源码物理隔离在 `website/` 供 GitHub Pages 构建；用户本地运行的 CLI、MCP、本地仪表盘（`offload.py ui`）与 `.mcpb` 发布包始终保持 100% Python stdlib 零第三方依赖。

> **贡献者深度工程 RFC：** 如需查阅完整实现规格与验收契约，可直接访问 GitHub 仓库的 [`docs/specs/` 目录]({REPO_URL}/tree/main/docs/specs)。
"""
    emit_doc("docs/architecture.md", "Architecture Overview", "Cold-path / hot-path separation, 14-day decayed Beta scoring, virtual route_groups, ACP adapter, and zero-dep isolation.", en_arch, raw_slug="architecture", lang="en")
    emit_doc("zh/docs/architecture.md", "系统架构与冷热路径", "冷热路径分离铁律、14 天衰减 Beta 评分、虚拟路由组、双核卸载与零依赖物理隔离。", zh_arch, lang="zh")

    # --- 10. Playbook (SKILL.md) & 4-Band Baseline ---
    zh_i18n_dir = root / "website" / "src" / "i18n" / "zh"
    zh_playbook_raw = _read_text(zh_i18n_dir / "playbook.md") if (zh_i18n_dir / "playbook.md").is_file() else skill_body
    zh_baseline_raw = _read_text(zh_i18n_dir / "routing-baseline.md") if (zh_i18n_dir / "routing-baseline.md").is_file() else baseline_raw
    zh_changelog_hi = _read_text(zh_i18n_dir / "changelog-highlights.md") if (zh_i18n_dir / "changelog-highlights.md").is_file() else ""
    zh_scenes_map: dict[str, Any] = (
        json.loads(_read_text(zh_i18n_dir / "scenes.json")) if (zh_i18n_dir / "scenes.json").is_file() else {}
    )

    emit_doc("docs/playbook.md", "Agent Skill Playbook (SKILL.md)", "Canonical on-demand Agent Skill playbook: scene selection matrix, reusable brief templates, §2x2 reason codes, and troubleshooting.", skill_body, raw_slug="playbook", lang="en")
    zh_playbook_note = f"> 本页为 `skills/agent-offload/SKILL.md` 的中文导读版；Agent 运行时实际加载的英文指令原文见 [GitHub SKILL.md]({REPO_URL}/blob/main/skills/agent-offload/SKILL.md)。\n\n"
    emit_doc("zh/docs/playbook.md", "Agent 作战手册 (SKILL.md)", "skills/agent-offload/SKILL.md 中文完整译本：场景矩阵、可复用 Brief 模板与 §2×2 路由理由码。", zh_playbook_note + _strip_leading_h1(zh_playbook_raw), lang="zh")

    emit_doc("docs/routing-baseline.md", "4-Band Capability Baseline & Cold-Path Tuning", "4-band capability admission rubric, strict decision precedence, and offline inventory -> Brain -> tune workflow.", baseline_raw, raw_slug="routing-baseline", lang="en")
    emit_doc("zh/docs/routing-baseline.md", "4 档能力基线与冷路径调优", "fast/read/exec/strong_review 四档模型能力准入标准与离线 inventory → tune 调优工作流。", zh_baseline_raw, lang="zh")

    # --- 11. 2x2 & Compatibility Matrix (EN + ZH) ---
    def render_matrix_md(lang: str) -> str:
        is_zh = lang == "zh"
        lines: list[str] = []
        lines.append("## 2×2 路由理由码（同步自 `SKILL.md`）" if is_zh else "## 2×2 Routing Reason Codes (Synced from `SKILL.md`)")
        lines.append("")
        lines.append("| Code | Quadrant | When to use |")
        lines.append("| --- | --- | --- |")
        for r in reason_codes:
            vals = list(r.values())
            lines.append(f"| {vals[0]} | {vals[1]} | {vals[2]} |")
        lines.append("")
        lines.append("## 4 档能力基线（同步自 `docs/routing-baseline.md`）" if is_zh else "## 4-Band Capability Baseline (Synced from `docs/routing-baseline.md`)")
        lines.append("")
        lines.append("| Band | Eligible Scenes | Admission Criteria | Cold-Start Signals |")
        lines.append("| --- | --- | --- | --- |")
        for r in capability_bands:
            vals = list(r.values())
            lines.append(f"| {vals[0]} | {vals[1]} | {vals[2]} | {vals[3]} |")
        lines.append("")
        lines.append("## 宿主集成兼容矩阵（同步自 `hooks/` 与 `.claude-plugin/`）" if is_zh else "## Host Integration Compatibility Matrix")
        lines.append("")
        lines.append("| Host | CLI-First | Optional MCP | PreToolUse Guard | Native Subagent | Hook Profiles | Windows |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for h in hosts:
            lines.append(f"| **{h['host']}** | {h['cli']} | {h['mcp']} | {h['hooks']} | {h['native_subagent']} | `{h['profiles']}` | {h['windows']} |")
        lines.append("")
        lines.append("## Worker 后端与只读隔离分层" if is_zh else "## Worker Backends & Read-Only Enforcement Tiers")
        lines.append("")
        lines.append("| Backend | Read-Only Tier | Enforcement Mechanism | Best For |")
        lines.append("| --- | --- | --- | --- |")
        for w in workers:
            lines.append(f"| `{w['backend']}` | **{w['tier']}** | {w['mechanism']} | {w['best_for']} |")
        if acp_agents:
            lines.append("")
            lines.append("## 声明式 ACP Workers（同步自 `agents.json`）" if is_zh else "## Declarative ACP Workers (Live from `agents.json`)")
            lines.append("")
            lines.append("| Agent ID | Command | Model Control | Read-Back Gate | Notes |")
            lines.append("| --- | --- | --- | --- | --- |")
            for a in acp_agents:
                rb = "Yes" if a["read_back"] else "No"
                lines.append(f"| `{a['id']}` | `{a['command']}` | `{a['model_control']}` | {rb} | {a['notes']} |")
        return "\n".join(lines) + "\n"

    emit_doc("docs/matrix.md", "2×2 Routing & Compatibility Matrix", "Live 2x2 routing reason codes, 4-band capability rubric, host integration hooks, worker sandbox tiers, and ACP agents.", render_matrix_md("en"), raw_slug="matrix", lang="en")
    emit_doc("zh/docs/matrix.md", "2×2 理由码与兼容矩阵", "实时同步的 2×2 路由理由码、4 档能力基线、宿主 Hook 兼容表、Worker 沙箱分层与 ACP 声明清单。", render_matrix_md("zh"), lang="zh")

    # --- 12. Built-in Scenes (index + N pages, EN + ZH) ---
    scene_count = len(scenes)

    def render_scenes_index(lang: str) -> str:
        is_zh = lang == "zh"
        p = f"{BASE_PATH}/zh/docs/scenes" if is_zh else f"{BASE_PATH}/docs/scenes"
        lines = [
            f"仓库内置 {scene_count} 个声明式 Markdown 场景（位于 `scenes/*.md`），支持在 `~/.config/agent-offload/scenes/` 自定义扩展，或用 `offload.py trust-repo` 对项目级场景做 SHA-256 信任锁定。"
            if is_zh
            else f"{scene_count} built-in declarative Markdown scenes compiled live from `scenes/*.md`. Drop personal scenes in `~/.config/agent-offload/scenes/` or SHA-256 pin repo scenes via `offload.py trust-repo`.",
            "",
            "| Scene | Access | Trust | Tier | Thinking | Limits | Tools |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for sc in scenes:
            limits = f"`max_rounds={sc['max_rounds']}`" if sc["max_rounds"] else "—"
            tools = "Required" if sc["requires_tools"] else "Tool-less (`api` OK)"
            lines.append(
                f"| [`{sc['name']}`]({p}/{sc['name']}/) | `{sc['access']}` | `{sc['trust']}` | `{sc['tier']}` | `{sc['thinking']}` | {limits} | {tools} |"
            )
        return "\n".join(lines) + "\n"

    emit_doc("docs/scenes/index.md", "Built-in Markdown Scenes", f"All {scene_count} built-in declarative scenes compiled from scenes/*.md.", render_scenes_index("en"), raw_slug="scenes-index", lang="en")
    emit_doc("zh/docs/scenes/index.md", f"内置场景规范 ({scene_count})", f"自动同步自 scenes/*.md 的 {scene_count} 个内置声明式场景总览。", render_scenes_index("zh"), lang="zh")

    for sc in scenes:
        limits = f"`max_rounds={sc['max_rounds']}`" if sc["max_rounds"] else "None"
        tools = "Required (CLI / ACP)" if sc["requires_tools"] else "Not required (`backend=api` supported)"
        meta_table_en = (
            f"| Property | Value |\n| --- | --- |\n"
            f"| **Source** | `{sc['file']}` |\n"
            f"| **Access** | `{sc['access']}` |\n"
            f"| **Trust Policy** | `{sc['trust']}` |\n"
            f"| **Default Tier** | `{sc['tier']}` |\n"
            f"| **Thinking** | `{sc['thinking']}` |\n"
            f"| **Round Limit** | {limits} |\n"
            f"| **Tools** | {tools} |\n\n"
            f"## Scene Contract & Prompt\n\n{sc['body']}"
        )
        zh_sc = zh_scenes_map.get(sc["name"], {}) if isinstance(zh_scenes_map, dict) else {}
        zh_title_suffix = f"（{zh_sc['title_zh']}）" if zh_sc.get("title_zh") else ""
        zh_rules_md = "\n".join(f"- {rule}" for rule in zh_sc.get("rules_zh", []))
        zh_section = ""
        if zh_sc:
            zh_section = (
                f"## 中文说明\n\n"
                f"**定位**：{zh_sc.get('summary_zh', '')}\n\n"
                f"**适用时机**：{zh_sc.get('when_to_use_zh', '')}\n\n"
                f"### 核心契约与护栏\n\n{zh_rules_md}\n\n"
            )
        meta_table_zh = (
            f"| 属性 | 配置值 |\n| --- | --- |\n"
            f"| **源文件** | `{sc['file']}` |\n"
            f"| **读写权限** | `{sc['access']}` |\n"
            f"| **信任级别** | `{sc['trust']}` |\n"
            f"| **默认路由档位** | `{sc['tier']}` |\n"
            f"| **推理深度** | `{sc['thinking']}` |\n"
            f"| **轮次硬上限** | {limits} |\n"
            f"| **工具依赖** | {tools} |\n\n"
            f"{zh_section}"
            f"<details>\n<summary>查看内置英文 Prompt 原文（实际派发给 Worker 的契约）</summary>\n\n{sc['body']}\n</details>\n"
        )
        desc = sc["description"] or f"Built-in agent-offload scene `{sc['name']}` ({sc['access']} / trust:{sc['trust']})."
        zh_desc = str(zh_sc.get("summary_zh") or desc)
        emit_doc(f"docs/scenes/{sc['name']}.md", f"Scene: {sc['name']}", desc, meta_table_en, raw_slug=f"scene-{sc['name']}", lang="en")
        emit_doc(f"zh/docs/scenes/{sc['name']}.md", f"场景：{sc['name']}{zh_title_suffix}", zh_desc, meta_table_zh, lang="zh")

    # --- 13. Plugin Ecosystem Reference Docs (EN + ZH, synced from pre-loaded registry/dist/index.json) ---

    en_plugins_overview = (
        "## Micro-Kernel + Open Plugin Marketplace\n\n"
        "`agent-offload` separates a **100% Python 3.10+ stdlib immutable Core Kernel** from extensible plugins across three orthogonal axes plus curated bundles:\n\n"
        "| Axis | Kind | Transport | Examples |\n"
        "|---|---|---|---|\n"
        "| **Agent Connectors** | `connector` | Tier-1 declarative (`cli`/`acp`/`http`) or Tier-2 `stdio-rpc` | `builtin/pi`, `builtin/grok-cli`, `official/grok-bot`, `official/magpie-bridge` |\n"
        "| **Specialist Roles** | `role` | 100% Tier-1 declarative (`SceneSpec` superset) | `builtin/researcher`, `builtin/architect`, `builtin/code-reviewer`, `builtin/ux-ui-reviewer` |\n"
        "| **Host Bridges** | `host` | Core-maintained declarative templates | `builtin/host-claude-code`, `builtin/host-codex`, `builtin/host-cursor`, `builtin/host-antigravity` |\n"
        "| **Curated Series / Packs** | `pack` | 100% Tier-1 declarative member lists | `builtin/pack-spec-review`, `official/pack-free-quota-personal-agents` |\n\n"
        "### Eight Mechanical Quality Gates\n"
        "- **Simplicity & Conceptual Integrity**: Roles unify with `scenes/*.md`; committees reuse `kind: pack`; Tier-2 IPC is scoped strictly to `connector`s.\n"
        "- **Extensibility**: Universal `ao-plugin.json` envelope with `provides[]` capability negotiation and `RegistrySource` abstraction.\n"
        "- **Backward Compatibility**: All `v1.x` `config.json`, `role_pool`, `route_groups`, `agents.json`, and `scenes/*.md` keep working unmodified.\n"
        "- **Fault Isolation**: Ephemeral per-turn Tier-2 child subprocesses (zero 24/7 resident daemons) + per-plugin circuit breaker.\n"
        "- **Zero-Trust Security**: Empty-env allowlist (`env={}`), verify-on-exec full-tree SHA-256 pinning, symlink/hardlink rejection, and TTY human approval.\n"
        "- **Determinism & Testability**: Leaf-module DAG, `build_registry.py --check`, `sync_docs_ssot.py --check`, and offline conformance testing.\n"
        "- **Hot-Path Performance**: `pre_tool_guard.py` stays `<20ms` via an AST-enforced CI ban on importing plugin loaders.\n"
        "- **Observability & Maintainability**: `runner.py <= 130 KB`, MCP `tools/list < 3,600` chars, slash-safe `routing_scores` keys, and `offload.py plugin dump`.\n\n"
        "Browse the live catalog in the [Plugin Marketplace](/plugins/).\n"
    )
    zh_plugins_overview = (
        "## 微内核 + 开放插件市场\n\n"
        "`agent-offload` 将**100% Python 3.10+ 标准库不可变内核（Core Kernel）**与可扩展插件彻底解耦，通过三条正交轴加组合包形态防止概念膨胀与笛卡尔积爆炸：\n\n"
        "| 正交轴 | 类型 (`kind`) | 传输形态 | 代表插件 |\n"
        "|---|---|---|---|\n"
        "| **执行载体（Agent Connectors）** | `connector` | Tier-1 声明式（`cli`/`acp`/`http`）或 Tier-2 `stdio-rpc` 子进程 | `builtin/pi`、`builtin/grok-cli`、`official/grok-bot`、`official/magpie-bridge` |\n"
        "| **专家角色（Specialist Roles）** | `role` | 100% Tier-1 声明式（与 `SceneSpec` 概念统一） | `builtin/researcher`、`builtin/architect`、`builtin/code-reviewer`、`builtin/ux-ui-reviewer` |\n"
        "| **宿主桥接（Host Bridges）** | `host` | 内核维护的声明式宿主模板 | `builtin/host-claude-code`、`builtin/host-codex`、`builtin/host-cursor`、`builtin/host-antigravity` |\n"
        "| **市场系列 / 组合包（Packs）** | `pack` | 100% Tier-1 声明式成员引用列表 | `builtin/pack-spec-review`、`official/pack-free-quota-personal-agents` |\n\n"
        "### 八大机械工程质量门禁\n"
        "- **简单性与概念统一**：专家角色与现有 `scenes/*.md` 统一，审查委员会复用 `kind: pack`，Tier-2 子进程通信仅开放给 `connector`。\n"
        "- **高扩展性**：统一 `ao-plugin.json` 封包、`provides[]` 能力协商与 `RegistrySource` 抽象，未来新增扩展点无需推翻外围生态。\n"
        "- **向后兼容**：现有 `v1.x` 的 `config.json`、`role_pool`、`route_groups`、`agents.json` 与自定义场景无缝延续。\n"
        "- **故障隔离与零常驻守护**：Tier-2 插件按轮次瞬时拉起并在返回结果或 `needs_input` 后优雅退出，单个插件异常不拖垮主进程。\n"
        "- **零信任安全**：空环境白板（`env={}`）白名单透传、执行前全树 SHA-256 复核、拒绝符号链接与 POSIX 硬链接、人工审批强制 TTY。\n"
        "- **确定性与可测试性**：叶模块架构门禁、`build_registry.py --check` 与 `sync_docs_ssot.py --check` 双次字节一致性校验。\n"
        "- **热路径低延迟**：通过真全树 AST 静态测试禁止 `pre_tool_guard.py` 导入任何插件加载模块，确保 Hook 热路径 `<20ms`。\n"
        "- **可观测与防熵增**：死守 `runner.py <= 130 KB` 与 MCP Schema `<3,600` 字符上限，提供 `offload.py plugin dump` 分层诊断。\n\n"
        "立即浏览交互式 [插件市场](/zh/plugins/)。\n"
    )

    en_personal_agents = (
        "## Unlocking Personal Agent Quotas Without Cross-Window Copy-Paste\n\n"
        "Many developers hold valuable **free or subscribed Personal Agent quotas** (Grok Bot, Muse monthly free tier, Gemini App, Magpie-managed pools). "
        "Instead of switching windows to prompt a Personal Agent for deep research and manually pasting the output back into your Brain CLI, "
        "`agent-offload` treats Personal Agents as first-class asynchronous `connector` plugins.\n\n"
        "### End-to-End Research -> Writing Flow\n"
        "1. **Dispatch asynchronously**: Your Brain CLI dispatches a research brief to `plugin:official/grok-bot` (explicitly bound under `quota_isolation: independent_consumer`).\n"
        "2. **Clean human-in-the-loop pause (`needs_input`)**: If login, 2FA, CAPTCHA, or approval is required, the turn ends cleanly in `needs_input` with `remote_session_id` and a single-use `checkpoint_token`.\n"
        "3. **Linked resume**: After human TTY confirmation (`offload.py resume <job_id> --confirmed`), a linked child job continues the exact remote thread while keeping `job_store.py` invariants intact.\n"
        "4. **Injection-safe handoff**: Returned web research is wrapped in a nonce-framed `handoff_capsule` tagged as untrusted external data, while large binary artifacts stay on disk referenced by path only.\n\n"
        "### Bidirectional Security & Compliance\n"
        "- **Outbound exfiltration defense**: Local context requires explicit `trust_tier: external` consent plus sensitive-path/secret denylist checks (`.env*`, `*.pem`, `~/.ssh`, `~/.aws`) before bytes leave your machine.\n"
        "- **Anti-Roadmap compliance**: Official and Community-Audited tiers allow only official APIs, official CLIs, bot tokens, or user-authorized local bridges running strictly on your computer — never shared cookie farms or web-chat reverse proxies.\n"
    )
    zh_personal_agents = (
        "## 盘活个人 Agent 免费/订阅额度，彻底告别跨窗口人肉传话\n\n"
        "许多高阶用户手里都有高价值的**免费或已订阅 Personal Agent 额度**（如 Grok Bot、Muse 每月免费额度、Gemini App、以及本机 Magpie 管理的免费与订阅号池）。"
        "过去写文章或做调研时，必须在终端和网页/App 之间来回切窗、等调研跑完再人肉复制粘贴回主脑；现在 `agent-offload` 将 Personal Agent 设为原生一等公民异步连接器插件。\n\n"
        "### 端到端「调研 -> 写稿」闭环流程\n"
        "1. **异步派发任务**：主脑 CLI 一条命令将调研任务派发给已绑定的 `plugin:official/grok-bot`（采用 `quota_isolation: independent_consumer` 独立消费额度隔离，不消耗编程 API 预算）。\n"
        "2. **优雅暂停等待人工介入（`needs_input`）**：遇到需要登录、验证码或确认时，当前轮次安全结束并持久化 `remote_session_id` 与一次性 `checkpoint_token`，不会丢失远端对话线程。\n"
        "3. **链式子任务续接**：用户在终端完成确认后执行 `offload.py resume <job_id> --confirmed` 拉起关联子任务无缝续跑；其中 `approval`/`auth_login`/`captcha` 强制人类 TTY 确认，禁止模型自我批准。\n"
        "4. **防注入胶囊回流**：外部调研报告通过带随机 nonce 的 `handoff_capsule` 标记为不可信外部数据后回流给主脑直接开写，大体积附件仅以本地路径引用，零上下文污染。\n\n"
        "### 双向安全与合规边界\n"
        "- **出站防源码外泄**：向 `external` 级 Personal Agent 发送本地上下文前，强制检查显式外部授权与敏感路径拒绝名单（`.env*`、`*.pem`、`~/.ssh`、`~/.aws` 等）。\n"
        "- **严格对齐 Anti-Roadmap**：官方与社区审计层仅接纳官方 API、官方 CLI、Bot Token 或完全运行于用户本机的授权桥接，严禁共享号池逆向代理或 Cookie 灰产包装。\n"
    )

    en_roles_loop = (
        "## Specialist Roles & Multi-Angle Review Loop\n\n"
        "Every `kind: role` plugin is a 100% Tier-1 declarative superset of `scenes/*.md` (CLI keeps `-s <role>` with `--role` alias). "
        "Roles divide cleanly into three functional families: `worker`, `reviewer`, and `planner`. Multi-role committees compose them as `kind: pack` bundles.\n\n"
        "### Official Built-in Role Pack (8 Toggleable Roles)\n"
        "- `builtin/researcher` (`research`) — codebase exploration & external deep research\n"
        "- `builtin/builder` (`exec`) — scoped multi-file edits & targeted tests\n"
        "- `builtin/fast-worker` (`fast`) — tool-less sub-second extraction & formatting\n"
        "- `builtin/architect` (`independent-plan`) — blind architecture design & systems review\n"
        "- `builtin/code-reviewer` (`review-diff`) — de-empowered adversarial diff audit\n"
        "- `builtin/plan-checker` (`check-plan`) — fact-checking plans against real repo files\n"
        "- `builtin/ux-ui-reviewer` (`ux-ui-review`) — user journeys, visual density, EN/ZH parity & error states\n"
        "- `builtin/fact-checker` (`fact-check`) — external web source verification table\n\n"
        "### Presets & Bounded Multi-Role Review Loop\n"
        "- Toggle any built-in role cleanly via `offload.py plugin on|off <id>` or switch presets (`offload.py plugin preset essentials|minimal|all`).\n"
        "- Multi-role committees run blind parallel Round-1 critiques (including mandatory YAGNI anti-overengineering checks), share **1 round increment per committee pass**, and enforce the hard `max_rounds = 2` cap before escalating unresolved tradeoffs to the user.\n"
    )
    zh_roles_loop = (
        "## 专家角色体系与多视角对抗 Review Loop\n\n"
        "所有 `kind: role` 专家角色插件都是 `scenes/*.md` 的 100% Tier-1 声明式超集（CLI 延续 `-s <role>` 并提供 `--role` 别名，零学习分裂）。"
        "角色严格划分为三大职能族：`worker`（执行/调研）、`reviewer`（审查）、`planner`（独立盲方案）；多角色评审委员会直接复用 `kind: pack` 组合包。\n\n"
        "### 官方内置角色包（8 个可独立开关）\n"
        "- `builtin/researcher`（`research`）——只读代码库探索与外部深度调研\n"
        "- `builtin/builder`（`exec`）——严格文件范围受控的多文件修改与定向单测\n"
        "- `builtin/fast-worker`（`fast`）——无工具亚秒级提取、摘要与格式整理\n"
        "- `builtin/architect`（`independent-plan`）——独立盲方案设计与系统级架构审查\n"
        "- `builtin/code-reviewer`（`review-diff`）——去权化对抗式 Diff 审查\n"
        "- `builtin/plan-checker`（`check-plan`）——编码前对照仓库源码核验计划\n"
        "- `builtin/ux-ui-reviewer`（`ux-ui-review`）——用户旅程、视觉密度、双语一致性与空/错态审查\n"
        "- `builtin/fact-checker`（`fact-check`）——外部网络来源事实核查表\n\n"
        "### 预设切换与有界对抗审查闭环\n"
        "- 支持类似 Magpie 的统一开关与预设：`offload.py plugin on|off <id>` 以及 `offload.py plugin preset essentials|minimal|all`。\n"
        "- 多角色委员会在 Round 1 盲审并行输出发现（且强制附带 YAGNI 反过度设计挑刺），同一轮委员会共享 **1 次轮次计数**，严守 `max_rounds = 2` 硬上限，由主脑裁决收敛。\n"
    )

    en_market_rules = (
        "## Marketplace Governance, Trust Tiers & Ratings\n\n"
        "The public catalog (`registry/dist/index.json`, served at `/registry/index.json`) is compiled deterministically from `registry/plugins/{builtin,official,community}/` and gated in CI by `python3 scripts/build_registry.py --check`.\n\n"
        "### Admission & Security Rules\n"
        "1. **Strict Namespaces**: `builtin/*` (core release), `official/*` (org-maintained), `community/<github-owner>/<slug>` (owner-matched PRs), `local/*` (unlisted dev/enterprise). Custom `plugin_registries` are hard-blocked from declaring or overriding `builtin/*` or `official/*`.\n"
        "2. **Immutable Pinning**: Installable `official` and `community` plugins MUST pin a 40-char Git `commit_sha` and 64-char `tree_sha256` (floating `main`/`latest` refs and symlinks/hardlinks are rejected fail-closed).\n"
        "3. **SPDX License & Least Privilege**: Every entry must declare a valid SPDX license, accurate `trust_tier`, and explicit permissions. Privilege escalation on upgrade blocks until explicit user approval.\n"
        "4. **Cache-Backed `yanked_security`**: Revoked versions are refused at launch with `[PLUGIN_YANKED_SECURITY]` when present in local `registry_cache.json` (`offload.py plugin refresh`).\n"
        "5. **Live Dual-Layer Ratings**: Layer-1 local Beta posterior tracks reliability per `(plugin, role)` via `routing_scores.py`; Layer-2 live GitHub Discussions ratings are published on every registry entry (`provider: \"github-discussions\"`).\n"
    )
    zh_market_rules = (
        "## 插件市场治理规则、信任分层与评分接口\n\n"
        "公网目录索引（`registry/dist/index.json`，同步发布在 `/registry/index.json`）由 `registry/plugins/{builtin,official,community}/` 确定性编译生成，并由 CI 中的 `python3 scripts/build_registry.py --check` 强制把关。\n\n"
        "### 核心准入与安全铁律\n"
        "1. **严格命名空间隔离**：`builtin/*`（随主仓发布）、`official/*`（官方独立维护）、`community/<github-owner>/<slug>`（社区 PR 严格校验作者前缀）、`local/*`（本地开发或企业私有）。自定义 `plugin_registries` 严禁声明或覆盖 `builtin/*` 与 `official/*`。\n"
        "2. **不可变哈希锁定**：可安装的外部插件必须锁定 40 位 Git `commit_sha` 与 64 位全树 `tree_sha256`，拒绝 `main`/`latest` 浮动引用、符号链接与 POSIX 硬链接。\n"
        "3. **SPDX 许可证与最小权限**：所有条目必须填写合法 SPDX 许可证并如实声明 `trust_tier` 与权限清单；版本升级若扩大权限或跨升至 Tier-2，默认拦截直至人工明确批准。\n"
        "4. **安全撤回（`yanked_security`）**：本地通过 `offload.py plugin refresh` 刷新缓存，一旦命中已撤回版本，执行前复核即刻以 `[PLUGIN_YANKED_SECURITY]` 阻断启动。\n"
        "5. **双层实时评分**：第一层为本机实测 Beta 后验（`routing_scores.py` 按插件与角色统计可靠性）；第二层通过 GitHub Discussions 实时社区评分接入每个索引条目（`provider: \"github-discussions\"`）。\n"
    )

    en_authoring = (
        "## Third-Party Plugin Authoring Guide\n\n"
        "Contributors can extend `agent-offload` across six entry tiers — from a 10-minute Markdown Role to a language-agnostic Tier-2 Personal Agent bridge:\n\n"
        "1. **Declarative Specialist Role (Tier 1, ~10 min)**: Ship `ao-plugin.json` (`transport.type = \"declarative-role\"`) + `role.md`.\n"
        "2. **Curated Series / Pack (Tier 1, ~15 min)**: Ship `kind: \"pack\"` referencing existing canonical plugin IDs.\n"
        "3. **Declarative ACP or HTTP Connector (Tier 1, ~30 min)**: Ship `declarative-acp` or `declarative-http` transport metadata.\n"
        "4. **Personal Agent / Gateway Bridge (Tier 2 `stdio-rpc`)**: Write an ephemeral subprocess in Node/TS, Go, Rust, or Python implementing 5 newline-delimited JSON-RPC 2.0 methods on stdout: `plugin/handshake`, `plugin/discover`, `plugin/dispatch`, `plugin/resume`, `plugin/cancel`.\n"
        "5. **Host Bridge**: Contribute declarative hook/install templates via core PR.\n"
        "6. **Private Enterprise Plugins**: Host internally via private Git + `config.json` `plugin_registries`.\n\n"
        "### Local Validation & Submission\n"
        "```bash\n"
        "python3 scripts/offload.py plugin validate ./my-plugin\n"
        "python3 scripts/offload.py plugin add ./my-plugin --dev\n"
        "python3 scripts/build_registry.py --check\n"
        "```\n\n"
        "See the interactive [Submit a Plugin](/plugins/submit/) checklist for full PR steps.\n"
    )
    zh_authoring = (
        "## 第三方插件开发与贡献指南\n\n"
        "外部开发者可按六档门槛由浅入深贡献插件——从 10 分钟写一个 Markdown 专家角色，到用任意语言编写 Tier-2 Personal Agent 桥接：\n\n"
        "1. **声明式专家角色（Tier 1，约 10 分钟）**：提供 `ao-plugin.json`（`transport.type = \"declarative-role\"`）与 `role.md` 即可。\n"
        "2. **组合工作流 / 系列策展（Tier 1，约 15 分钟）**：提交 `kind: \"pack\"` 引用已有规范插件 ID。\n"
        "3. **声明式 ACP / HTTP 连接器（Tier 1，约 30 分钟）**：填写 `declarative-acp` 或 `declarative-http` 传输配置。\n"
        "4. **Personal Agent / 异构桥接（Tier 2 `stdio-rpc`）**：用 Node/TS、Go、Rust 或 Python 编写瞬时子进程，在 stdout 实现 5 个换行分隔 JSON-RPC 2.0 方法：`plugin/handshake`、`plugin/discover`、`plugin/dispatch`、`plugin/resume`、`plugin/cancel`。\n"
        "5. **宿主桥接（Host Bridge）**：通过主仓 PR 贡献新 IDE/Agent 宿主的声明式 Hook 与安装模板。\n"
        "6. **企业私有插件**：托管在内部 Git 仓并通过 `config.json` 的 `plugin_registries` 接入。\n\n"
        "### 本地校验与提交流程\n"
        "```bash\n"
        "python3 scripts/offload.py plugin validate ./my-plugin\n"
        "python3 scripts/offload.py plugin add ./my-plugin --dev\n"
        "python3 scripts/build_registry.py --check\n"
        "```\n\n"
        "完整提交流程与清单见 [提交插件](/zh/plugins/submit/)。\n"
    )

    emit_doc("docs/plugins/index.md", "Plugin Architecture & Quality Gates", "Micro-kernel + open plugin & role marketplace overview and 8 mechanical quality gates.", en_plugins_overview, raw_slug="plugins-overview", lang="en")
    emit_doc("zh/docs/plugins/index.md", "插件系统架构与质量门禁", "微内核架构、三条正交插件轴与八大机械工程质量门禁说明。", zh_plugins_overview, lang="zh")
    emit_doc("docs/plugins/personal-agents.md", "Personal Agent Quotas & Async Flows", "Unlock Grok Bot, Muse, and Gemini App quotas with linked needs_input resume and injection-safe capsules.", en_personal_agents, raw_slug="plugins-personal-agents", lang="en")
    emit_doc("zh/docs/plugins/personal-agents.md", "Personal Agent 额度与异步闭环", "盘活 Grok Bot、Muse、Gemini App 免费/订阅额度，消除跨窗复制并保障双向安全。", zh_personal_agents, lang="zh")
    emit_doc("docs/plugins/roles-and-review-loop.md", "Specialist Roles & Review Loop", "Eight built-in toggleable specialist roles (including ux-ui-reviewer) and bounded multi-role review committees.", en_roles_loop, raw_slug="plugins-roles-review-loop", lang="en")
    emit_doc("zh/docs/plugins/roles-and-review-loop.md", "专家角色与多视角 Review Loop", "8 个内置可开关专家角色（含 ux-ui-reviewer）、预设切换与有界多视角对抗审查机制。", zh_roles_loop, lang="zh")
    emit_doc("docs/plugins/marketplace-rules.md", "Marketplace Governance & Ratings", "Namespace rules, immutable SHA-256 pinning, yanked_security enforcement, and dual-layer ratings.", en_market_rules, raw_slug="plugins-marketplace-rules", lang="en")
    emit_doc("zh/docs/plugins/marketplace-rules.md", "插件市场治理规则与评分", "命名空间隔离、不可变哈希锁定、安全撤回机制与双层评分接口规范。", zh_market_rules, lang="zh")
    emit_doc("docs/plugins/authoring.md", "Third-Party Plugin Authoring", "Six contributor paths from Markdown roles to language-agnostic Tier-2 stdio-rpc connectors.", en_authoring, raw_slug="plugins-authoring", lang="en")
    emit_doc("zh/docs/plugins/authoring.md", "第三方插件开发指南", "六档第三方开发者贡献路径、Tier-2 stdio JSON-RPC 契约与本地校验提交清单。", zh_authoring, lang="zh")

    # --- 14. Changelog (EN + ZH; ROADMAP.md remains a GitHub-only maintainer tracker) ---
    emit_doc("docs/changelog.md", "Changelog", f"Full release timeline for agent-offload through v{version}.", changelog_raw, raw_slug="changelog", lang="en")
    zh_cl_body = (
        f"## 近期核心版本中文摘要\n\n{_strip_leading_h1(zh_changelog_hi)}\n\n"
        f"---\n\n"
        f"## 完整技术变更日志（自动同步自 `CHANGELOG.md`）\n\n"
        f"> 为避免每次补丁发版出现双语漂移，下方完整技术细目直接自动同步自仓库 `CHANGELOG.md`。\n\n"
        f"{_strip_leading_h1(changelog_raw)}"
    )
    emit_doc("zh/docs/changelog.md", "更新日志 (Changelog)", f"agent-offload 至 v{version} 的近期中文发版摘要与完整技术变更记录。", zh_cl_body, lang="zh")

    _write_file(raw_dir / "agent-install-prompt.md", install_prompt)

    # 5. Structured ssot.json for Landing Page
    ssot_payload: dict[str, Any] = {
        "version": version,
        "tag": f"v{version}",
        "repo_url": REPO_URL,
        "portal_url": PORTAL_URL,
        "skills_sh_url": SKILLS_SH_URL,
        "mcp_name": str(server.get("name") or "io.github.JazzuLu/agent-offload"),
        "mcpb_url": f"{REPO_URL}/releases/download/v{version}/agent-offload-v{version}.mcpb",
        "release_url": f"{REPO_URL}/releases/tag/v{version}",
        "scene_count": len(scenes),
        "acp_count": len(acp_agents),
        "assets": copied_assets,
        "scenes": [{k: v for k, v in sc.items() if k not in ("body", "raw")} for sc in scenes],
        "reason_codes": reason_codes,
        "capability_bands": capability_bands,
        "hosts": hosts,
        "workers": workers,
        "acp_agents": acp_agents,
        "releases": releases,
        "faq": FAQ_ITEMS,
        "plugins": reg_plugins,
        "plugin_counts": reg_counts,
        "featured_series": reg_series,
    }
    _write_file(data_dir / "ssot.json", json.dumps(ssot_payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")

    # 6. Silent machine-readable SEO/AEO endpoints (llms.txt, llms-full.txt, robots.txt, .nojekyll)
    llms_lines = [
        f"# agent-offload (v{version})",
        "",
        "> Any Brain × Any Worker: zero-dependency (100% Python 3.10+ stdlib) CLI-First, Host-Native Subagent & optional 3-tool MCP task offloading engine for AI coding agents (Antigravity, Claude Code, Codex, Cursor). Keeps your flagship Brain model and reasoning tier pinned with an unbroken prefix KV cache while delegating high-noise reads, blind plans, adversarial diff reviews, and scoped edits to cheap local CLIs under deterministic code guardrails.",
        "",
        "## Key Facts",
        "- Runtime dependencies: 0 (100% Python 3.10+ stdlib on macOS, Linux, Windows)",
        "- Default mode: CLI-First (0 idle MCP processes, 0 MCP schema tokens, <800 standing tokens)",
        "- Routing intelligence: 2x2 Brain-Worker coordinate system, PreToolUse anti-hoarding guards, 14-day decayed Beta posterior scoring, virtual route_groups, outage-only fallback",
        f"- Latest release: v{version} ({REPO_URL}/releases/tag/v{version})",
        f"- One-prompt AI installation runbook: {SITE_ORIGIN}{BASE_PATH}/raw/agent-install-prompt.md",
        f"- Complete single-file documentation corpus: {SITE_ORIGIN}{BASE_PATH}/llms-full.txt",
        "",
        "## Documentation (Markdown)",
    ]
    for slug, title, raw_rel in raw_manifest:
        llms_lines.append(f"- [{title}]({SITE_ORIGIN}{BASE_PATH}/{raw_rel})")
    llms_lines.append("")
    llms_lines.append("## Optional")
    llms_lines.append(f"- [Plugin Marketplace]({SITE_ORIGIN}{BASE_PATH}/plugins/)")
    llms_lines.append(f"- [Machine-Readable Plugin Registry JSON]({SITE_ORIGIN}{BASE_PATH}/registry/index.json)")
    llms_lines.append(f"- [GitHub Repository]({REPO_URL})")
    llms_lines.append(f"- [Chinese Portal]({SITE_ORIGIN}{BASE_PATH}/zh/)")
    llms_lines.append(f"- [Agent Skills Registry]({SKILLS_SH_URL})")
    _write_file(public_dir / "llms.txt", "\n".join(llms_lines) + "\n")

    # Single-file llms-full.txt (clean public corpus only — no internal RFC drafts)
    full_chunks = [
        f"# agent-offload v{version} — Full Public Documentation Corpus\n",
        f"Canonical Portal: {PORTAL_URL}\nRepository: {REPO_URL}\n",
        "---\n\n## README\n\n" + readme_en.strip(),
        "---\n\n## Best Practices & Daily Workflows\n\n" + en_workflows.strip(),
        "---\n\n## CLI Command Reference\n\n" + en_cli.strip(),
        "---\n\n## Architecture Overview\n\n" + en_arch.strip(),
        "---\n\n## Troubleshooting & Guardrail Codes\n\n" + en_ts.strip(),
        "---\n\n## Playbook (SKILL.md)\n\n" + skill_body.strip(),
        "---\n\n## 4-Band Capability Baseline\n\n" + baseline_raw.strip(),
        "---\n\n## Built-in Scenes (scenes/*.md)\n\n" + "\n\n".join(f"### Scene: {s['name']}\n\n{s['raw'].strip()}" for s in scenes),
    ]
    _write_file(public_dir / "llms-full.txt", "\n\n".join(full_chunks) + "\n")

    robots_txt = (
        "# agent-offload bilingual portal — search & AI answer engine friendly\n"
        "User-agent: *\n"
        "Allow: /\n\n"
        "User-agent: GPTBot\nAllow: /\n\n"
        "User-agent: OAI-SearchBot\nAllow: /\n\n"
        "User-agent: ClaudeBot\nAllow: /\n\n"
        "User-agent: PerplexityBot\nAllow: /\n\n"
        "User-agent: Google-Extended\nAllow: /\n\n"
        f"Sitemap: {SITE_ORIGIN}{BASE_PATH}/sitemap-index.xml\n"
        f"# LLM index: {SITE_ORIGIN}{BASE_PATH}/llms.txt\n"
    )
    _write_file(public_dir / "robots.txt", robots_txt)
    _write_file(public_dir / ".nojekyll", "")

    doc_files = sorted(p.relative_to(wdir).as_posix() for p in docs_root.rglob("*.md"))
    raw_files = sorted(p.relative_to(wdir).as_posix() for p in raw_dir.rglob("*.md"))
    return {
        "version": version,
        "doc_count": len(doc_files),
        "raw_count": len(raw_files),
        "scene_count": len(scenes),
        "assets": copied_assets,
        "docs": doc_files,
        "raw": raw_files,
    }


def verify_sync(root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    """Run deterministic dual-directory SSOT sync verification in a temp directory."""
    with tempfile.TemporaryDirectory() as td:
        dir_a = pathlib.Path(td) / "web_a"
        dir_b = pathlib.Path(td) / "web_b"
        meta_a = sync_docs_ssot(dir_a, root)
        meta_b = sync_docs_ssot(dir_b, root)
        if meta_a != meta_b:
            raise ValueError("Non-deterministic SSOT sync manifest between repeated runs")

        for rel in (
            *meta_a["docs"],
            *meta_a["raw"],
            "src/data/ssot.json",
            "public/llms.txt",
            "public/llms-full.txt",
            "public/robots.txt",
            "public/.nojekyll",
        ):
            pa = dir_a / rel
            pb = dir_b / rel
            if not pa.is_file():
                raise ValueError(f"Expected synced output missing: {rel}")
            if pa.read_bytes() != pb.read_bytes():
                raise ValueError(f"Non-deterministic bytes for synced output: {rel}")

        llms = _read_text(dir_a / "public" / "llms.txt")
        if f"v{meta_a['version']}" not in llms or "llms-full.txt" not in llms:
            raise ValueError("public/llms.txt missing version or llms-full.txt pointer")
        llms_full = _read_text(dir_a / "public" / "llms-full.txt")
        for required in ("L0-tiny", "L1-noise", "G-trusted", "strong_review", "review-diff", "offload.py doctor"):
            if required not in llms_full:
                raise ValueError(f"public/llms-full.txt missing expected SSOT marker: {required}")
        return meta_a


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync agent-offload SSOT docs & SEO/AEO files into website/.")
    parser.add_argument("--website-dir", default=None, help="Target website directory (default: <repo>/website)")
    parser.add_argument("--check", action="store_true", help="Verify deterministic SSOT sync in a temp directory")
    args = parser.parse_args(argv)

    if args.check:
        meta = verify_sync(REPO_ROOT)
        print(
            f"[sync_docs_ssot] OK v{meta['version']}: "
            f"{meta['doc_count']} docs (EN+ZH), {meta['raw_count']} raw LLM md, "
            f"{meta['scene_count']} scenes"
        )
        return 0

    target = pathlib.Path(args.website_dir).resolve() if args.website_dir else (REPO_ROOT / "website").resolve()
    meta = sync_docs_ssot(target, REPO_ROOT)
    print(
        f"[sync_docs_ssot] Synced v{meta['version']} -> {target}: "
        f"{meta['doc_count']} docs, {meta['raw_count']} raw LLM md, {len(meta['assets'])} assets"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
