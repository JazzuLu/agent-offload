#!/usr/bin/env python3
"""Zero-dependency SSOT documentation & AEO/SEO sync engine for ``agent-offload``.

100% Python 3.10+ stdlib (strict leaf module, zero third-party or sibling imports).
Synchronizes all repository Single Sources of Truth (SSOT) into the isolated
``website/`` Astro + Starlight portal so documentation, 2x2 matrices, compatibility
tables, scenes, architecture specs, changelogs, and ``llms.txt`` AEO bundles never
drift from code or releases — while keeping the Python runtime & ``.mcpb`` 100%
free of third-party dependencies.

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
SITE_ORIGIN = "https://jazzulu.github.io"
BASE_PATH = "/agent-offload"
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

SPEC_META: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "routing-intelligence",
        "docs/specs/routing-intelligence.md",
        "Routing Intelligence, Beta Scoring & Route Groups",
        "路由智能、Beta 评分与虚拟路由组",
        "Formal 2x2 routing matrix, anti-hoarding PreToolUse burst/drift guards, 14-day decayed Beta posterior scoring, fail-closed virtual route_groups, and cold-path inventory/tune.",
    ),
    (
        "native-subagent-offload",
        "docs/specs/native-subagent-offload.md",
        "Host-Native Cheap Subagent Offload",
        "宿主原生便宜子代理卸载",
        "Compile user-scope read-only cheap subagents (ao-research, ao-review-diff, ao-plan) across Cursor, Claude Code, Codex, and Antigravity with SHA-256 anti-shadowing.",
    ),
    (
        "acp-adapter",
        "docs/specs/acp-adapter.md",
        "Universal ACP Protocol Adapter",
        "通用 ACP 协议适配器",
        "Zero-dependency JSON-RPC stdio Agent Client Protocol adapter with declarative agents.json, Layer-2 permission interception, and fail-closed cheap-model read-back.",
    ),
    (
        "multi-registry-distribution",
        "docs/specs/multi-registry-distribution.md",
        "Multi-Registry Zero-Dependency Distribution",
        "多渠道零依赖分发规范",
        "Packaging and verification architecture for skills.sh, Claude Code Plugin Marketplace, Official MCP Registry (.mcpb), and one-command macOS/Linux/Windows installers.",
    ),
    (
        "auto-update-check",
        "docs/specs/auto-update-check.md",
        "Cold-Path Auto-Update Check",
        "冷路径自动更新检查",
        "Privacy-preserving cold-path version freshness checks with zero hot-path latency impact and zero background daemons.",
    ),
)

FAQ_ITEMS: dict[str, list[dict[str, str]]] = {
    "en": [
        {
            "q": "What is agent-offload?",
            "a": "agent-offload is a zero-dependency (100% Python 3.10+ stdlib) CLI-First, Host-Native Subagent, and optional 3-tool MCP offloading engine for AI coding agents such as Antigravity, Claude Code, Codex, and Cursor. It keeps your flagship Brain model pinned with an unbroken prefix KV cache while delegating noisy scans, diff reviews, and scoped edits to cheap local CLIs under deterministic code guardrails.",
        },
        {
            "q": "How does agent-offload protect prefix KV cache compared to switching models mid-session?",
            "a": "Switching to a cheaper model or even changing reasoning effort tiers inside the same flagship conversation invalidates the entire prefix KV cache and forces full-context recomputation. agent-offload keeps your flagship Brain model and effort tier pinned, spawning isolated cheap worker subprocesses for high-noise subtasks and returning concise structured briefs with transparent ⚡ AO receipts.",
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
            "a": "No. The Astro + Starlight documentation portal lives strictly inside the isolated website/ build directory used only by GitHub Pages CI. The local CLI, MCP server, PreToolUse hooks, local dashboard (offload.py ui), and deterministic .mcpb release archive remain 100% zero-dependency Python 3.10+ stdlib.",
        },
    ],
    "zh": [
        {
            "q": "agent-offload 是什么？解决什么核心痛点？",
            "a": "agent-offload 是一个 100% Python 3.10+ 标准库零依赖的大脑-手脚（Brain-Hands）任务卸载引擎，支持 Antigravity、Claude Code、Codex、Cursor 及任意 MCP 宿主。它把旗舰大脑锁死在单一模型与推理档位上以保住前缀 KV Cache，同时用代码级机械护栏把多文件扫描、Diff 审查、限定编辑等高噪音任务派发给本机便宜 CLI、ACP 或原生便宜子代理。",
        },
        {
            "q": "为什么不直接在会话中途切小模型省钱，而要用 agent-offload？",
            "a": "在同一旗舰会话中途切换便宜模型——甚至只在同一模型上切换 reasoning/effort 档位——都会立刻击穿整个前缀 KV Cache，触发全量上下文冷重算。agent-offload 通过隔离短命子进程执行高噪音任务，让旗舰大脑缓存持续保持高命中（实测 review-diff 达 88% KV 命中），并返回精炼事实摘要与可读 ⚡ AO 回执。",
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
            "q": "重构后的官网和文档站会污染核心 Python 零依赖或 .mcpb 包吗？",
            "a": "完全不会。Astro + Starlight 官网工具链物理隔离在 website/ 目录，仅在 GitHub Pages CI 构建期运行；用户安装的本地脚本、Hook、本地审计面板 offload.py ui 与确定性 .mcpb 发布包始终保持 100% Python stdlib 零第三方依赖。",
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

    # Images in docs/assets -> /agent-offload/assets/
    md = re.sub(
        r"\]\((?:\./|\.\./)*docs/assets/([^)]+)\)",
        lambda m: f"]({BASE_PATH}/assets/{m.group(1)})",
        md,
    )
    # Relative spec links
    md = re.sub(
        r"\]\((?:\./)?specs/([a-z0-9-]+)\.md(#[^)]+)?\)",
        lambda m: f"]({prefix}/specs/{m.group(1)}/{m.group(2) or ''})",
        md,
    )
    md = re.sub(
        r"\]\((?:\./)?docs/specs/([a-z0-9-]+)\.md(#[^)]+)?\)",
        lambda m: f"]({prefix}/specs/{m.group(1)}/{m.group(2) or ''})",
        md,
    )
    # Direct repo markdown links
    replacements = {
        "ROADMAP.md": f"{prefix}/roadmap/",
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


def _build_host_matrix(root: pathlib.Path) -> list[dict[str, str]]:
    hooks_dir = root / "hooks"
    has_agy = (hooks_dir / "antigravity.json").is_file()
    has_cc = (hooks_dir / "claude-code.json").is_file()
    has_cursor = (hooks_dir / "cursor.json").is_file()
    has_cc_plugin = (root / ".claude-plugin" / "plugin.json").is_file()
    return [
        {
            "host": "Antigravity",
            "cli": "Yes (Default)",
            "mcp": "Optional 3-tool",
            "hooks": "Native (hooks/antigravity.json)" if has_agy else "—",
            "native_subagent": "Yes (init-host)",
            "profiles": "full",
            "windows": "Yes (install.ps1)",
        },
        {
            "host": "Claude Code",
            "cli": "Yes (Default)",
            "mcp": "Marketplace / --mode mcp" if has_cc_plugin else "Optional",
            "hooks": "Native (hooks/claude-code.json)" if has_cc else "—",
            "native_subagent": "Yes (init-host)",
            "profiles": "full / subagent-only",
            "windows": "Yes (install.ps1)",
        },
        {
            "host": "Cursor",
            "cli": "Yes (Default)",
            "mcp": "Optional 3-tool",
            "hooks": "Native (hooks/cursor.json)" if has_cursor else "—",
            "native_subagent": "Yes (init-host)",
            "profiles": "full / subagent-only",
            "windows": "Yes (install.ps1)",
        },
        {
            "host": "Codex CLI",
            "cli": "Yes (Default)",
            "mcp": "Optional 3-tool",
            "hooks": "Normalized (apply_patch / Bash)",
            "native_subagent": "Yes (init-host)",
            "profiles": "full / subagent-only",
            "windows": "Yes (install.ps1)",
        },
        {
            "host": "Windsurf / Cline / Roo / OpenCode / CI",
            "cli": "Yes (CLI --json)",
            "mcp": "Optional 3-tool / .mcpb",
            "hooks": "—",
            "native_subagent": "—",
            "profiles": "n/a",
            "windows": "Yes",
        },
    ]


def _build_worker_matrix() -> list[dict[str, str]]:
    return [
        {"backend": "codex", "tier": "Tier 1 · OS Sandbox", "mechanism": "--sandbox read-only + post-run git SHA-256", "best_for": "Strict pre-execution OS read-only isolation"},
        {"backend": "pi", "tier": "Tier 2 · Runtime Hook", "mechanism": "pi_guard_ext.ts path/bash/credential guard + git SHA-256", "best_for": "Lowest cold-start (~6.9k tok) & scoped exec"},
        {"backend": "claude", "tier": "Tier 2 · CLI Plan Mode", "mechanism": "--permission-mode plan + git SHA-256", "best_for": "Haiku cheap worker + native --resume"},
        {"backend": "acp", "tier": "Tier 2 · JSON-RPC Intercept", "mechanism": "Layer-2 permission intercept + fail-closed model read-back", "best_for": "Any Agent Client Protocol compliant CLI"},
        {"backend": "api", "tier": "Tier 2 · Tool-less HTTP", "mechanism": "Zero-dep urllib (no FS/shell tools; blocks tool scenes)", "best_for": "<1s fast pure-text extraction & formatting"},
        {"backend": "opencode / kimi / gemini / custom", "tier": "Tier 3 · Post-Run Audit", "mechanism": "git status --porcelain + dirty-file SHA-256 verification", "best_for": "Multi-provider / local Ollama / custom CLIs"},
    ]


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

    # Clean generated directories to prevent stale orphaned docs
    for generated in (docs_root, raw_dir):
        if generated.exists():
            shutil.rmtree(generated)
        generated.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    assets_out.mkdir(parents=True, exist_ok=True)

    # 1. Read core manifests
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
    roadmap_raw = _read_text(root / "ROADMAP.md")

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
    workers = _build_worker_matrix()
    acp_agents = _parse_acp_agents(root)
    releases = _parse_changelog_releases(changelog_raw, limit=8)

    if len(scenes) < 7:
        raise ValueError(f"Expected >= 7 built-in scenes, found {len(scenes)}")
    if not reason_codes:
        raise ValueError("Failed to parse 2x2 reason codes table from SKILL.md")
    if not capability_bands:
        raise ValueError("Failed to parse 4-band rubric from docs/routing-baseline.md")

    # Helper to emit both Starlight doc page and raw LLM markdown endpoint
    raw_manifest: list[tuple[str, str, str]] = []  # (slug, title, raw_path)

    def emit_doc(rel_path: str, title: str, desc: str, body: str, raw_slug: str | None = None, lang: str = "en") -> None:
        cleaned = _rewrite_links(_strip_leading_h1(body), lang=lang)
        _write_file(docs_root / rel_path, _make_doc_page(title, desc, cleaned))
        if raw_slug is not None:
            raw_rel = f"raw/{raw_slug}.md"
            _write_file(public_dir / raw_rel, f"# {title}\n\n> Canonical source: {PORTAL_URL}{rel_path.removesuffix('.md').removesuffix('/index')}/\n\n{cleaned}")
            raw_manifest.append((raw_slug, title, raw_rel))

    # 4. Split README EN & ZH into focused Starlight pages
    en_secs = _split_h2_sections(readme_en)
    zh_secs = _split_h2_sections(readme_zh)

    # --- Overview (EN + ZH) ---
    en_overview = f"""
`agent-offload` (**v{version}**) is a **zero-dependency** (100% Python 3.10+ stdlib) Brain-Hands task offloading engine for AI coding agents — Antigravity, Claude Code, Codex, Cursor, and any MCP host.

Keep your flagship Brain model **and** reasoning tier pinned with an unbroken prefix KV cache, while delegating high-noise scans, blind plans, adversarial diff reviews, and scoped edit-test loops to cheap local CLIs, ACP agents, or host-native subagents under deterministic code guardrails.

## Start Reading

- **[Quickstart (60s)]({BASE_PATH}/docs/quickstart/)** — Install via AI Agent Prompt, `skills.sh`, Claude Marketplace, `.mcpb`, or 1-command macOS/Linux/Windows scripts.
- **[Three Dispatch Modes]({BASE_PATH}/docs/modes/)** — CLI-First (default, 0 MCP tax), Host-Native Cheap Subagents, and optional 3-tool MCP.
- **[Brain-Hands Playbook (`SKILL.md`)]({BASE_PATH}/docs/playbook/)** — Reusable brief templates, §2×2 reason codes, and KV-cache hygiene.
- **[2×2 & Compatibility Matrix]({BASE_PATH}/docs/matrix/)** — Live reason codes, 4-band capability rubric, host hooks, worker sandbox tiers, and ACP agents.
- **[Architecture Specifications]({BASE_PATH}/docs/specs/routing-intelligence/)** — Deep-dive engineering specs synced directly from `docs/specs/*.md`.

## For AI Agents & LLMs (AEO)

- Machine-readable index: [`/llms.txt`]({BASE_PATH}/llms.txt)
- Full single-file corpus: [`/llms-full.txt`]({BASE_PATH}/llms-full.txt)
- Every page supports **Copy for LLM (.md)** at the top of the article.

![agent-offload architecture]({BASE_PATH}/assets/architecture.png)
"""
    zh_overview = f"""
`agent-offload`（**v{version}**）是一个 **100% Python 3.10+ 标准库零依赖**的大脑-手脚（Brain-Hands）任务卸载引擎，适配 Antigravity、Claude Code、Codex、Cursor 及任意 MCP 客户端。

把旗舰大脑锁死在单一模型与推理档位上以保住前缀 KV Cache，同时用代码级机械护栏把多文件扫描、盲方案、对抗式 Diff 审查与限定范围编辑派发给本机便宜 CLI、ACP 或宿主原生便宜子代理。

## 核心阅读入口

- **[60 秒快速安装]({BASE_PATH}/zh/docs/quickstart/)** — 支持 AI 自动安装指令、`skills.sh`、Claude Marketplace、`.mcpb` 及 macOS/Linux/Windows 一键安装。
- **[三种派发模式]({BASE_PATH}/zh/docs/modes/)** — CLI-First（默认 0 MCP 税）、宿主原生便宜子代理、可选 3 工具 MCP。
- **[Brain-Hands Playbook (`SKILL.md`)]({BASE_PATH}/zh/docs/playbook/)** — 可复用 Brief 模板、§2×2 理由码与 KV Cache 保护铁律。
- **[2×2 理由码与兼容矩阵]({BASE_PATH}/zh/docs/matrix/)** — 实时同步的理由码、4 档能力基线、宿主 Hook 与 Worker 只读隔离分层。
- **[核心架构规范]({BASE_PATH}/zh/docs/specs/routing-intelligence/)** — 全量同步自仓库 `docs/specs/*.md`。

## AI 爬虫与大模型直读入口（AEO）

- 结构化索引：[`/llms.txt`]({BASE_PATH}/llms.txt)
- 全量单文件语料：[`/llms-full.txt`]({BASE_PATH}/llms-full.txt)
- 每篇文档标题下方均提供 **Copy for LLM (.md)** 一键复制原始 Markdown。

![agent-offload 本地审计仪表盘]({BASE_PATH}/assets/dashboard-zh.png)
"""
    emit_doc("docs/index.md", "Documentation Overview", "Zero-dependency Brain-Hands task offloading documentation portal synced from repository SSOTs.", en_overview, raw_slug="docs-overview", lang="en")
    emit_doc("zh/docs/index.md", "文档总览", "agent-offload 双语文档门户总览，自动同步自仓库唯一真源（SSOT）。", zh_overview, lang="zh")

    # --- Quickstart (EN + ZH) ---
    en_qs = _pick_sections(en_secs, ("Install in 60 Seconds", "Quick Start"))
    zh_qs = _pick_sections(zh_secs, ("60 秒", "快速安装", "快速开始", "安装"))
    if not zh_qs.strip():
        zh_qs = _strip_leading_h1(readme_zh)
    emit_doc("docs/quickstart.md", "Quickstart (60 Seconds)", "Install and configure agent-offload in 60 seconds via AI prompt, skills.sh, Marketplace, .mcpb, or zero-dep shell scripts.", en_qs, raw_slug="quickstart", lang="en")
    emit_doc("zh/docs/quickstart.md", "60 秒快速安装", "通过 AI 自动安装指令、skills.sh、Claude Marketplace、.mcpb 或一键零依赖脚本完成安装与体检。", zh_qs, lang="zh")

    # --- Three Dispatch Modes (EN + ZH) ---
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

- Compile user-scope read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`) directly for **Cursor, Claude Code, Codex, and Antigravity**.
- Zero extra external API keys — reuses your host's own subscription/cheap model tier.
- Protected by SHA-256 anti-shadowing (`[UNTRUSTED_NATIVE_AGENT]`) and fail-closed `max_rounds=2`.

## 3. Optional 3-Tool Concurrent MCP (`--mode mcp` / `.mcpb`)

- Explicit opt-in for desktop or strict-Bash-approval hosts (`install.sh --mode mcp`, `docs/templates/mcp_config.json`, Official MCP Registry `io.github.JazzuLu/agent-offload`).
- Slim **3-tool** concurrent stdio surface (`offload`, `offload_batch`, `offload_job`; **71.5% smaller** than v1.5).

{_pick_sections(en_secs, ("Local Audit & Savings Dashboard", "The Story Behind"))}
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

- 为 **Cursor、Claude Code、Codex、Antigravity** 一键编译用户级只读便宜子代理（`ao-research`、`ao-review-diff`、可选 `ao-plan`）。
- 无需额外外部 API Key，直接复用宿主订阅/便宜档位，并由代码强制执行 SHA-256 防劫持与 `max_rounds=2` 上限。

## 3. 可选 3 工具并发 MCP（`--mode mcp` / `.mcpb`）

- 面向桌面端或 Bash 审批严格宿主按需开启，仅暴露 `offload`、`offload_batch`、`offload_job` 三个精简工具（schema 体积较 v1.5 缩减 71.5%）。

{_pick_sections(zh_secs, ("本地审计", "仪表盘", "背后的故事", "设计理念"))}
"""
    emit_doc("docs/modes.md", "Three Dispatch Modes", "Compare CLI-First, Host-Native Cheap Subagents, and Optional 3-Tool Concurrent MCP modes.", en_modes, raw_slug="modes", lang="en")
    emit_doc("zh/docs/modes.md", "三种派发模式", "对比 CLI-First、宿主原生便宜子代理与可选 3 工具并发 MCP 模式。", zh_modes, lang="zh")

    # --- Comparison, Recipes & Benchmarks (EN + ZH) ---
    en_cmp = _pick_sections(en_secs, ("How `agent-offload` Compares", "Battle-Tested Multi-Model Recipes", "Measured Cold-Start"))
    zh_cmp = _pick_sections(zh_secs, ("横向对比", "对比", "实战", "多模型", "实测", "基准"))
    if not zh_cmp.strip():
        zh_cmp = en_cmp
    emit_doc("docs/comparison.md", "Comparison, Recipes & Benchmarks", "Candid comparison with multi-agent tools, KV-cache multi-model recipes, and measured dogfooding benchmarks.", en_cmp, raw_slug="comparison", lang="en")
    emit_doc("zh/docs/comparison.md", "生态对比、多模型配方与实测基准", "与主流多 Agent 编排工具的坦诚对比、KV-Cache 保护实战配方及实测冷启动/命中率数据。", zh_cmp, lang="zh")

    # --- Mechanical Guardrails (EN + ZH) ---
    en_guard = _pick_sections(en_secs, ("Mechanical Guardrails",))
    zh_guard = _pick_sections(zh_secs, ("护栏", "安全", "成本治理"))
    if not zh_guard.strip():
        zh_guard = en_guard
    emit_doc("docs/guardrails.md", "Mechanical Guardrails & Cost Governance", "Code-enforced flagship protection, tiered read-only verification, max_rounds=2 caps, budget ledger, and 3-tier scene trust policy.", en_guard, raw_slug="guardrails", lang="en")
    emit_doc("zh/docs/guardrails.md", "机械护栏与成本治理", "代码级旗舰防误烧、分层只读验证、max_rounds=2 硬上限、跨 CLI 预算账本与三层场景信任策略。", zh_guard, lang="zh")

    # --- Playbook (SKILL.md) ---
    emit_doc("docs/playbook.md", "Brain-Hands Playbook (SKILL.md)", "Canonical on-demand Agent Skill playbook: scene selection matrix, reusable brief templates, §2x2 reason codes, and troubleshooting.", skill_body, raw_slug="playbook", lang="en")
    zh_playbook_intro = "> 本页自动同步自仓库 `skills/agent-offload/SKILL.md`（Agent 实际加载的英文权威指令集，保持原文零漂移）。\n\n"
    emit_doc("zh/docs/playbook.md", "Brain-Hands Playbook (SKILL.md)", "同步自仓库 skills/agent-offload/SKILL.md 的权威作战手册与 §2×2 路由理由码。", zh_playbook_intro + skill_body, lang="zh")

    # --- 4-Band Baseline (docs/routing-baseline.md) ---
    emit_doc("docs/routing-baseline.md", "4-Band Capability Baseline & Cold-Path Tuning", "4-band capability admission rubric, strict decision precedence, and offline inventory -> Brain -> tune workflow.", baseline_raw, raw_slug="routing-baseline", lang="en")
    zh_base_intro = "> 本页自动同步自仓库 `docs/routing-baseline.md`（4 档模型能力准入基线与冷路径 `inventory → tune` 规范）。\n\n"
    emit_doc("zh/docs/routing-baseline.md", "4 档能力基线与冷路径调优", "同步自 docs/routing-baseline.md：fast/read/exec/strong_review 四档准入标准与离线调优工作流。", zh_base_intro + baseline_raw, lang="zh")

    # --- 2x2 & Compatibility Matrix (EN + ZH) ---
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

    # --- Built-in Scenes (index + 7 pages, EN + ZH) ---
    def render_scenes_index(lang: str) -> str:
        is_zh = lang == "zh"
        p = f"{BASE_PATH}/zh/docs/scenes" if is_zh else f"{BASE_PATH}/docs/scenes"
        lines = [
            "仓库内置 7 个声明式 Markdown 场景（位于 `scenes/*.md`），支持在 `~/.config/agent-offload/scenes/` 自定义扩展，或用 `offload.py trust-repo` 对项目级场景做 SHA-256 信任锁定。"
            if is_zh
            else "Seven built-in declarative Markdown scenes compiled live from `scenes/*.md`. Drop personal scenes in `~/.config/agent-offload/scenes/` or SHA-256 pin repo scenes via `offload.py trust-repo`.",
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

    emit_doc("docs/scenes/index.md", "Built-in Markdown Scenes", "All 7 built-in declarative scenes compiled from scenes/*.md.", render_scenes_index("en"), raw_slug="scenes-index", lang="en")
    emit_doc("zh/docs/scenes/index.md", "内置场景规范 (7)", "自动同步自 scenes/*.md 的 7 个内置声明式场景总览。", render_scenes_index("zh"), lang="zh")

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
        meta_table_zh = (
            f"| 属性 | 配置值 |\n| --- | --- |\n"
            f"| **源文件** | `{sc['file']}` |\n"
            f"| **读写权限** | `{sc['access']}` |\n"
            f"| **信任级别** | `{sc['trust']}` |\n"
            f"| **默认路由档位** | `{sc['tier']}` |\n"
            f"| **推理深度** | `{sc['thinking']}` |\n"
            f"| **轮次硬上限** | {limits} |\n"
            f"| **工具依赖** | {tools} |\n\n"
            f"## 场景契约与提示词规范（原文）\n\n{sc['body']}"
        )
        desc = sc["description"] or f"Built-in agent-offload scene `{sc['name']}` ({sc['access']} / trust:{sc['trust']})."
        emit_doc(f"docs/scenes/{sc['name']}.md", f"Scene: {sc['name']}", desc, meta_table_en, raw_slug=f"scene-{sc['name']}", lang="en")
        emit_doc(f"zh/docs/scenes/{sc['name']}.md", f"场景：{sc['name']}", desc, meta_table_zh, lang="zh")

    # --- 5 Architecture Specs (EN + ZH) ---
    for slug, rel_src, title_en, title_zh, desc in SPEC_META:
        spec_path = root / rel_src
        if not spec_path.is_file():
            raise FileNotFoundError(f"Missing required architecture spec: {rel_src}")
        spec_raw = _read_text(spec_path)
        emit_doc(f"docs/specs/{slug}.md", title_en, desc, spec_raw, raw_slug=f"spec-{slug}", lang="en")
        zh_note = f"> **英文架构规范原文同步（SSOT：`{rel_src}`）**：为确保架构契约与代码 100% 零漂移，正文直接同步自仓库规范文件；可使用右上角或正文顶部的 **Copy for LLM (.md)** 让 AI 助手即时解读。\n\n"
        emit_doc(f"zh/docs/specs/{slug}.md", title_zh, desc, zh_note + spec_raw, lang="zh")

    # --- Changelog & Roadmap (EN + ZH) ---
    emit_doc("docs/changelog.md", "Changelog", f"Full release timeline for agent-offload through v{version}.", changelog_raw, raw_slug="changelog", lang="en")
    emit_doc("zh/docs/changelog.md", "更新日志 (Changelog)", f"agent-offload 至 v{version} 的完整版本演进记录（同步自 CHANGELOG.md）。", changelog_raw, lang="zh")
    emit_doc("docs/roadmap.md", "Roadmap & Anti-Roadmap", "Shipped milestones, active backlog, and explicit non-goals synced from ROADMAP.md.", roadmap_raw, raw_slug="roadmap", lang="en")
    emit_doc("zh/docs/roadmap.md", "路线图与非目标清单", "已交付里程碑、待办规划与明确 Anti-Roadmap（同步自 ROADMAP.md）。", roadmap_raw, lang="zh")

    # Also expose AGENT-INSTALL-PROMPT.md as raw endpoint
    _write_file(raw_dir / "agent-install-prompt.md", install_prompt)

    # 5. Generate structured ssot.json for Landing Page & interactive islands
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
        "spec_count": len(SPEC_META),
        "acp_count": len(acp_agents),
        "assets": copied_assets,
        "scenes": [
            {k: v for k, v in sc.items() if k not in ("body", "raw")}
            for sc in scenes
        ],
        "reason_codes": reason_codes,
        "capability_bands": capability_bands,
        "hosts": hosts,
        "workers": workers,
        "acp_agents": acp_agents,
        "releases": releases,
        "faq": FAQ_ITEMS,
    }
    _write_file(data_dir / "ssot.json", json.dumps(ssot_payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")

    # 6. Generate AEO / SEO artifacts: llms.txt, llms-full.txt, robots.txt, .nojekyll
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
        "## Documentation & Specs (Markdown for LLMs)",
    ]
    for slug, title, raw_rel in raw_manifest:
        llms_lines.append(f"- [{title}]({SITE_ORIGIN}{BASE_PATH}/{raw_rel})")
    llms_lines.append("")
    llms_lines.append("## Optional")
    llms_lines.append(f"- [GitHub Repository]({REPO_URL})")
    llms_lines.append(f"- [Chinese Portal]({SITE_ORIGIN}{BASE_PATH}/zh/)")
    llms_lines.append(f"- [Agent Skills Registry]({SKILLS_SH_URL})")
    _write_file(public_dir / "llms.txt", "\n".join(llms_lines) + "\n")

    # Single-file llms-full.txt
    full_chunks = [
        f"# agent-offload v{version} — Full Documentation Corpus for LLMs\n",
        f"Canonical Portal: {PORTAL_URL}\nRepository: {REPO_URL}\n",
        "---\n\n## README\n\n" + readme_en.strip(),
        "---\n\n## Playbook (SKILL.md)\n\n" + skill_body.strip(),
        "---\n\n## 4-Band Capability Baseline (docs/routing-baseline.md)\n\n" + baseline_raw.strip(),
        "---\n\n## Built-in Scenes (scenes/*.md)\n\n" + "\n\n".join(f"### Scene: {s['name']}\n\n{s['raw'].strip()}" for s in scenes),
    ]
    for slug, rel_src, title_en, _, _ in SPEC_META:
        full_chunks.append(f"---\n\n## Spec: {title_en} ({rel_src})\n\n{_read_text(root / rel_src).strip()}")
    _write_file(public_dir / "llms-full.txt", "\n\n".join(full_chunks) + "\n")

    # robots.txt welcoming search & AI answer engines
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
        "spec_count": len(SPEC_META),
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

        # Verify AEO & SSOT completeness markers
        llms = _read_text(dir_a / "public" / "llms.txt")
        if f"v{meta_a['version']}" not in llms or "llms-full.txt" not in llms:
            raise ValueError("public/llms.txt missing version or llms-full.txt pointer")
        llms_full = _read_text(dir_a / "public" / "llms-full.txt")
        for required in ("L0-tiny", "L1-noise", "G-trusted", "strong_review", "review-diff"):
            if required not in llms_full:
                raise ValueError(f"public/llms-full.txt missing expected SSOT marker: {required}")
        return meta_a


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync agent-offload SSOT docs & AEO/SEO files into website/.")
    parser.add_argument("--website-dir", default=None, help="Target website directory (default: <repo>/website)")
    parser.add_argument("--check", action="store_true", help="Verify deterministic SSOT sync in a temp directory")
    args = parser.parse_args(argv)

    if args.check:
        meta = verify_sync(REPO_ROOT)
        print(
            f"[sync_docs_ssot] OK v{meta['version']}: "
            f"{meta['doc_count']} docs (EN+ZH), {meta['raw_count']} raw LLM md, "
            f"{meta['scene_count']} scenes, {meta['spec_count']} specs"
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
