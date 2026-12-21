#!/usr/bin/env python3
"""Zero-dependency bilingual GitHub Pages portal generator for ``agent-offload`` (#17, #18).

100% Python 3.10+ stdlib (strict leaf module, zero third-party or sibling imports).
Compiles a static EN + ZH documentation portal directly from repository Single
Sources of Truth (SSOT) so the portal never drifts from code or releases:

- ``plugin.json`` & ``server.json`` -> version, MCP Registry metadata & downloads
- ``CHANGELOG.md`` -> structured release timeline
- ``ROADMAP.md`` -> shipped milestones, active backlog & Anti-Roadmap non-goals
- ``skills/agent-offload/SKILL.md`` -> canonical 2x2 Routing Matrix & Reason Codes
- ``docs/routing-baseline.md`` -> 4-Band Capability Rubric & Cold-Path Tuning
- ``scenes/*.md`` -> built-in Markdown scene specs (frontmatter)
- ``agents.json``, ``hooks/*.json``, ``.claude-plugin/plugin.json`` -> tiered Compatibility Matrix
- ``docs/assets/*.png`` -> live bilingual dashboard & architecture screenshots

Usage:
    python3 scripts/build_portal.py --output dist/site
    python3 scripts/build_portal.py --check
    python3 scripts/build_portal.py --output dist/site --check
"""

from __future__ import annotations

import argparse
import html
import json
import pathlib
import re
import shutil
import sys
import tempfile
from html.parser import HTMLParser
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/JazzuLu/agent-offload"
PORTAL_URL = "https://jazzulu.github.io/agent-offload/"
SKILLS_SH_URL = "https://skills.sh/jazzulu/agent-offload/agent-offload"
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")

PORTAL_ASSETS = (
    "dashboard.png",
    "dashboard-zh.png",
    "architecture.png",
    "guardrails-demo.png",
    "setup-smoke.png",
)

PAGE_SLUGS = ("index", "docs", "matrix", "changelog", "roadmap")

# ---------------------------------------------------------------------------
# Bilingual UI chrome & concise narrative copy (SSOT tables/lists are parsed live)
# ---------------------------------------------------------------------------

I18N: dict[str, dict[str, str]] = {
    "en": {
        "lang_attr": "en",
        "site_title": "agent-offload",
        "tagline": "Brain-Hands Task Offloading for AI Coding Agents",
        "nav_home": "Home",
        "nav_docs": "Docs",
        "nav_matrix": "2×2 & Matrix",
        "nav_changelog": "Changelog",
        "nav_roadmap": "Roadmap",
        "nav_github": "GitHub",
        "lang_switch_label": "中文",
        "theme_toggle_label": "Toggle theme",
        "hero_badge_prefix": "Latest Release",
        "hero_h1": "Keep Your Flagship Brain Pinned. Offload the Noise.",
        "hero_sub": (
            "Zero-dependency CLI-First, Host-Native Subagent & optional 3-tool MCP offloading engine. "
            "Protect prefix KV cache, avoid context rot, and enforce 2×2 routing guardrails in code across "
            "Antigravity, Claude Code, Codex, Cursor, and any MCP client."
        ),
        "cta_quickstart": "Quickstart",
        "cta_matrix": "2×2 & Compatibility Matrix",
        "cta_github": "Star on GitHub",
        "stat_deps": "Runtime Dependencies",
        "stat_deps_val": "0 (100% stdlib)",
        "stat_tax": "CLI-First MCP Tax",
        "stat_tax_val": "0 idle procs · 0 tok",
        "stat_scenes": "Built-in Scenes",
        "stat_acp": "ACP & CLI Backends",
        "qs_title": "Install in 30 Seconds",
        "qs_sub": "CLI-First by default (0 idle MCP processes, 0 MCP schema tokens). Opt into MCP only when you need it.",
        "tab_posix": "macOS / Linux / WSL",
        "tab_win": "Windows (PowerShell)",
        "tab_ai": "AI Agent Prompt",
        "tab_mcp": "Optional MCP / Marketplace",
        "copy_btn": "Copy",
        "copied_btn": "Copied",
        "pillars_title": "Why Brain-Hands Separation",
        "p1_title": "Unbroken Prefix KV Cache",
        "p1_body": "Keep one flagship Brain model AND effort tier pinned. Delegate multi-file scans, diff reviews, and scoped edits instead of toggling models mid-session.",
        "p2_title": "Pure CLI-First, Opt-in MCP",
        "p2_body": "Default plugin checkout ships zero root mcp_config.json (0 idle processes, <800 standing tokens). Opt into 3-tool concurrent stdio MCP, .mcpb, or Claude Marketplace anytime.",
        "p3_title": "Empirical Routing Intelligence",
        "p3_body": "2×2 anti-hoarding PreToolUse guards, 14-day decayed Beta posterior scoring, first-class virtual route_groups, outage-only fallback, and cold-path inventory/tune.",
        "p4_title": "Zero-Trust & Cross-Platform",
        "p4_body": "100% Python 3.10+ stdlib on macOS, Linux, and native Windows. SHA-256 pinned repo scenes & native subagents, hard flagship protection, and one-click surgical uninstall.",
        "quad_title": "2×2 Brain-Worker Routing Map",
        "quad_sub": "Every task maps cleanly onto Context Noise (X, guard-enforced) and Judgment/Risk Cost (Y, advisory).",
        "q_tl_tag": "Top-Left · Brain Direct",
        "q_tl_title": "L3 — High Judgment, Low Noise",
        "q_tl_body": "Architecture, API contracts, security/concurrency root causes, primary PRDs/voice craft, and escalated deadlocks.",
        "q_tr_tag": "Top-Right · Gray Zone",
        "q_tr_title": "G — Split or Empirical Trusted",
        "q_tr_body": "Decompose into L1/L2 gather → L3 decide → L1/L2 execute, or route directly only when scene@gray Beta score >= 80 (n_eff >= 5).",
        "q_bl_tag": "Bottom-Left · Brain Direct",
        "q_bl_title": "L0 — Tiny & Unambiguous",
        "q_bl_body": "Single bounded read (<= 120 lines), <= 10-line unambiguous edit, or 1-step git status check.",
        "q_br_tag": "Bottom-Right · Default Offload",
        "q_br_title": "L1 / L2 — High Noise, Verifiable",
        "q_br_body": "Multi-file research, log triage, fact-check, pure-text fast extraction, scoped edits with tests, and adversarial review-diff.",
        "shots_title": "Local Audit Dashboard & Guardrails",
        "shots_sub": "On-demand 127.0.0.1 stdlib viewer (offload.py ui) — zero resident daemon, zero cloud telemetry.",
        "shot_dash_cap": "Local Audit Dashboard — Savings, Scene Attribution Funnel & Trace Inspector",
        "shot_guard_cap": "Multi-Host PreToolUse Context-Rot & Flagship Protection Guardrails",
        "docs_title": "Documentation",
        "docs_sub": "Single-source-of-truth reference compiled directly from scenes/*.md, docs/routing-baseline.md, and plugin manifests.",
        "docs_arch_title": "Architecture Overview",
        "docs_modes_title": "Three Dispatch Modes (Pick Any Combination)",
        "docs_mode1_t": "1. CLI-First (Default · Recommended)",
        "docs_mode1_b": "Run python3 scripts/offload.py show / run / start on demand. Zero idle MCP processes, zero MCP schema token tax, instant pickup after git pull.",
        "docs_mode2_t": "2. Host-Native Cheap Subagents (Zero External CLI)",
        "docs_mode2_b": "Compile user-scope read-only cheap subagents (ao-research, ao-review-diff, ao-plan) for Cursor, Claude Code, Codex, and Antigravity via offload.py init-host with SHA-256 anti-shadowing.",
        "docs_mode3_t": "3. Optional 3-Tool Concurrent MCP",
        "docs_mode3_b": "Explicit opt-in via offload.py setup snippets, install.sh --mode mcp, docs/templates/mcp_config.json, Official MCP Registry .mcpb, or Claude Code Marketplace. Exposes only offload, offload_batch, offload_job.",
        "docs_scenes_title": "Built-in Markdown Scenes (Live from scenes/*.md)",
        "docs_scenes_sub": "Drop custom scenes in ~/.config/agent-offload/scenes/ or SHA-256 pin repo scenes via offload.py trust-repo.",
        "docs_tune_title": "Cold-Path Routing Tuning (inventory → Brain → tune)",
        "docs_specs_title": "Canonical Specifications & Templates",
        "matrix_title": "2×2 Routing & Compatibility Matrix",
        "matrix_sub": "Auto-synced from SKILL.md, docs/routing-baseline.md, agents.json, hooks/, and .claude-plugin/.",
        "filter_placeholder": "Filter rows (e.g. L1, Cursor, pi, ACP, read)...",
        "m_2x2_title": "2×2 Routing Reason Codes (SKILL.md §2×2)",
        "m_4band_title": "4-Band Capability Baseline Rubric (docs/routing-baseline.md)",
        "m_hosts_title": "Host Integration Compatibility Matrix",
        "m_backends_title": "Worker Backend & Read-Only Enforcement Tiers",
        "m_acp_title": "Declarative ACP Workers (Live from agents.json)",
        "col_code": "Code",
        "col_quadrant": "Quadrant",
        "col_when": "When to Use",
        "col_band": "Band",
        "col_scenes": "Eligible Scenes",
        "col_criteria": "Admission Criteria",
        "col_signals": "Cold-Start Signals",
        "col_scene": "Scene",
        "col_access": "Access",
        "col_trust": "Trust",
        "col_tier": "Tier",
        "col_thinking": "Thinking",
        "col_limits": "Limits",
        "col_tools": "Tools",
        "col_host": "Host",
        "col_cli": "CLI-First",
        "col_mcp": "Optional MCP",
        "col_hooks": "PreToolUse Guard",
        "col_native": "Native Subagent",
        "col_profile": "Hook Profiles",
        "col_win": "Windows",
        "col_backend": "Backend",
        "col_ro_tier": "Read-Only Tier",
        "col_mechanism": "Enforcement Mechanism",
        "col_best_for": "Best For",
        "col_acp_id": "Agent ID",
        "col_acp_cmd": "Command",
        "col_acp_ctrl": "Model Control",
        "col_acp_rb": "Read-Back",
        "col_acp_notes": "Notes",
        "cl_title": "Changelog",
        "cl_sub": "Auto-synced from CHANGELOG.md on every feature merge and tag release.",
        "cl_search": "Search releases (e.g. v1.11, CLI-First, Windows, Beta)...",
        "cl_latest": "Latest",
        "cl_gh_release": "GitHub Release",
        "cl_mcpb": "Download .mcpb",
        "rm_title": "Roadmap & Anti-Roadmap",
        "rm_sub": "Auto-synced from ROADMAP.md — shipped milestones, active backlog, and explicit non-goals.",
        "rm_shipped": "Shipped Milestones",
        "rm_backlog": "Active Backlog",
        "rm_anti": "Anti-Roadmap (Explicit Non-Goals)",
        "footer_note": "Zero-dependency static portal compiled directly from repository SSOTs · MIT License",
        "footer_meta": "Build manifest",
    },
    "zh": {
        "lang_attr": "zh-CN",
        "site_title": "agent-offload",
        "tagline": "面向 AI 编程助手的大脑-手脚任务卸载引擎",
        "nav_home": "首页",
        "nav_docs": "文档",
        "nav_matrix": "2×2 与兼容矩阵",
        "nav_changelog": "更新日志",
        "nav_roadmap": "路线图",
        "nav_github": "GitHub",
        "lang_switch_label": "EN",
        "theme_toggle_label": "切换深浅主题",
        "hero_badge_prefix": "最新版本",
        "hero_h1": "锁死旗舰大脑缓存，把噪音卸载给便宜手脚",
        "hero_sub": (
            "零第三方依赖的 CLI-First、宿主原生便宜子代理与可选 3 工具 MCP 卸载引擎。"
            "保住前缀 KV Cache、阻断 Context Rot，在 Antigravity、Claude Code、Codex、Cursor 及任意 MCP 宿主上用代码强制落地 2×2 路由护栏。"
        ),
        "cta_quickstart": "30 秒上手",
        "cta_matrix": "2×2 与兼容矩阵",
        "cta_github": "GitHub 仓库",
        "stat_deps": "运行时依赖",
        "stat_deps_val": "0（100% stdlib）",
        "stat_tax": "CLI-First MCP 税",
        "stat_tax_val": "0 空闲进程 · 0 Token",
        "stat_scenes": "内置场景数",
        "stat_acp": "ACP 与 CLI 后端",
        "qs_title": "30 秒快速接入",
        "qs_sub": "默认纯 CLI-First（0 空闲 MCP 进程、0 MCP Schema 税）；仅在需要时显式开启 MCP。",
        "tab_posix": "macOS / Linux / WSL",
        "tab_win": "Windows (PowerShell)",
        "tab_ai": "让 AI 助手代装",
        "tab_mcp": "可选 MCP / 插件市场",
        "copy_btn": "复制",
        "copied_btn": "已复制",
        "pillars_title": "为什么必须大脑-手脚分离",
        "p1_title": "保住前缀 KV Cache",
        "p1_body": "全程固定同一个旗舰大脑与思考档位，把多文件扫库、对抗审查与限定修改交给便宜 Worker，绝不中途切模型毁缓存。",
        "p2_title": "默认纯 CLI-First，MCP 按需开启",
        "p2_body": "仓库根目录无自动加载的 mcp_config.json（0 空闲进程、常驻规则 <800 tok）；随时可按需启用 3 工具并发 MCP、.mcpb 或 Claude Marketplace。",
        "p3_title": "经验路由智能引擎",
        "p3_body": "2×2 防囤积 PreToolUse 护栏、14 天衰减 Beta 后验评分、一等公民 route_groups、仅外部故障回退与冷路径 inventory/tune 调优。",
        "p4_title": "零信任与全平台原生",
        "p4_body": "macOS / Linux / 原生 Windows 100% Python 3.10+ stdlib；仓库场景与原生子代理 SHA-256 钉死、代码硬防旗舰偷跑、支持一键无损卸载。",
        "quad_title": "2×2 大脑-手脚路由坐标系",
        "quad_sub": "所有步骤落在两个正交轴上：X 轴「上下文污染/噪音」（护栏强制）与 Y 轴「验证与判断成本」（引导规则）。",
        "q_tl_tag": "左上 · 大脑直做",
        "q_tl_title": "L3 — 高判断、低噪音",
        "q_tl_body": "架构取舍、API 契约、安全与并发根因、高密度一手 PRD/文风定调，以及两次失败后的升级决策。",
        "q_tr_tag": "右上 · 灰区",
        "q_tr_title": "G — 拆解或经验可信直派",
        "q_tr_body": "默认拆成 L1/L2 采集 → L3 拍板 → L1/L2 执行；仅当 scene@gray 经验 Beta 分 >= 80 且有效样本 >= 5 时直派。",
        "q_bl_tag": "左下 · 大脑直做",
        "q_bl_title": "L0 — 微小且无歧义",
        "q_bl_body": "单次切片读取（<= 120 行）、<= 10 行明确修改，或单步 git status 状态检查。",
        "q_br_tag": "右下 · 默认卸载",
        "q_br_title": "L1 / L2 — 高噪音、可机械验证",
        "q_br_body": "多文件摸底、日志排障、事实核对、纯文本 fast 抽取、带单测验证的限定修改与对抗式 review-diff。",
        "shots_title": "本地审计看板与护栏实拍",
        "shots_sub": "按需启动的 127.0.0.1 纯标准库看板（offload.py ui）——无常驻守护进程，无云端上报。",
        "shot_dash_cap": "本地中文审计看板 — 省钱汇总、Scene 归因漏斗与执行追踪抽屉",
        "shot_guard_cap": "多宿主 PreToolUse 防 Context-Rot 与防旗舰偷跑护栏",
        "docs_title": "使用文档",
        "docs_sub": "直接由 scenes/*.md、docs/routing-baseline.md 与插件清单编译生成的单一真源文档。",
        "docs_arch_title": "系统架构总览",
        "docs_modes_title": "三种派发模式（可自由组合）",
        "docs_mode1_t": "1. CLI-First（默认 · 推荐）",
        "docs_mode1_b": "按需运行 python3 scripts/offload.py show / run / start。0 空闲 MCP 进程、0 MCP Schema Token 税、git pull 后即刻生效。",
        "docs_mode2_t": "2. 宿主原生便宜子代理（零外部 CLI）",
        "docs_mode2_b": "通过 offload.py init-host 为 Cursor / Claude Code / Codex / Antigravity 编译用户级只读便宜子代理（ao-research / ao-review-diff / ao-plan），带 SHA-256 防劫持校验。",
        "docs_mode3_t": "3. 可选 3 工具并发 MCP",
        "docs_mode3_b": "通过 offload.py setup 片段、install.sh --mode mcp、docs/templates/mcp_config.json、Official MCP Registry .mcpb 或 Claude Code Marketplace 显式开启，仅暴露 offload / offload_batch / offload_job。",
        "docs_scenes_title": "内置 Markdown Scene（实时同步自 scenes/*.md）",
        "docs_scenes_sub": "自定义场景可放入 ~/.config/agent-offload/scenes/，或用 offload.py trust-repo 对仓库场景钉死 SHA-256。",
        "docs_tune_title": "冷路径路由调优（inventory → Brain → tune）",
        "docs_specs_title": "权威架构规范与模板",
        "matrix_title": "2×2 路由与兼容矩阵",
        "matrix_sub": "自动同步自 SKILL.md、docs/routing-baseline.md、agents.json、hooks/ 与 .claude-plugin/。",
        "filter_placeholder": "实时过滤（如 L1、Cursor、pi、ACP、read）...",
        "m_2x2_title": "2×2 路由原因码（SKILL.md §2×2）",
        "m_4band_title": "4 档能力基线量表（docs/routing-baseline.md）",
        "m_hosts_title": "宿主集成兼容矩阵",
        "m_backends_title": "Worker 后端与只读防线分级",
        "m_acp_title": "声明式 ACP Worker（实时同步自 agents.json）",
        "col_code": "原因码",
        "col_quadrant": "象限",
        "col_when": "适用场景",
        "col_band": "能力档位",
        "col_scenes": "可用 Scene",
        "col_criteria": "冷启动准入标准",
        "col_signals": "参考基线信号",
        "col_scene": "场景",
        "col_access": "读写权限",
        "col_trust": "信任等级",
        "col_tier": "池档位",
        "col_thinking": "默认思考",
        "col_limits": "硬限制",
        "col_tools": "需工具",
        "col_host": "宿主",
        "col_cli": "CLI-First",
        "col_mcp": "可选 MCP",
        "col_hooks": "PreToolUse 护栏",
        "col_native": "原生子代理",
        "col_profile": "Hook 档位",
        "col_win": "Windows 原生",
        "col_backend": "后端",
        "col_ro_tier": "只读防线分级",
        "col_mechanism": "强制机制",
        "col_best_for": "最佳用途",
        "col_acp_id": "Agent ID",
        "col_acp_cmd": "启动命令",
        "col_acp_ctrl": "模型控制",
        "col_acp_rb": "回读校验",
        "col_acp_notes": "说明",
        "cl_title": "更新日志",
        "cl_sub": "每次特性合并与 tag 发布时自动从 CHANGELOG.md 同步。",
        "cl_search": "搜索版本或关键词（如 v1.11、CLI-First、Windows、Beta）...",
        "cl_latest": "最新版",
        "cl_gh_release": "GitHub Release",
        "cl_mcpb": "下载 .mcpb",
        "rm_title": "路线图与反路线图",
        "rm_sub": "自动从 ROADMAP.md 同步 —— 已交付里程碑、待办规划与明确不做的事。",
        "rm_shipped": "已交付里程碑",
        "rm_backlog": "后续规划（Backlog）",
        "rm_anti": "反路线图（明确非目标）",
        "footer_note": "由仓库单一真源零依赖编译生成的静态文档门户 · MIT 协议",
        "footer_meta": "构建清单",
    },
}


# ---------------------------------------------------------------------------
# Safe inline Markdown rendering (XSS-safe allowlisted HTML only)
# ---------------------------------------------------------------------------

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")


def _safe_href(raw: str) -> str | None:
    href = raw.strip()
    if not href:
        return None
    low = href.lower()
    if low.startswith(("javascript:", "data:", "vbscript:", "//")):
        return None
    if low.startswith(("http://", "https://", "#")):
        return href
    # Relative repo links (e.g. docs/specs/..., ROADMAP.md) -> GitHub blob on main
    clean = href.lstrip("./")
    return f"{REPO_URL}/blob/main/{clean}"


def render_inline_md(text: str) -> str:
    """Safely render inline Markdown (`code`, **bold**, *italic*, [text](url))."""
    placeholders: list[str] = []
    text = text.replace("\x00", "")

    def _stash(fragment: str) -> str:
        idx = len(placeholders)
        placeholders.append(fragment)
        return f"\x00PH{idx}\x00"

    # 1. Extract code spans first so inner chars aren't parsed as bold/links
    def _code_sub(m: re.Match[str]) -> str:
        return _stash(f"<code>{html.escape(m.group(1))}</code>")

    s = _MD_CODE_RE.sub(_code_sub, text)

    # 2. Extract Markdown links with strict href sanitization
    def _link_sub(m: re.Match[str]) -> str:
        label = html.escape(m.group(1))
        url = _safe_href(m.group(2))
        if not url:
            return label
        ext = ' target="_blank" rel="noopener noreferrer"' if url.startswith("http") else ""
        return _stash(f'<a href="{html.escape(url, quote=True)}"{ext}>{label}</a>')

    s = _MD_LINK_RE.sub(_link_sub, s)

    # 3. Escape all remaining raw HTML
    s = html.escape(s)

    # 4. Apply bold & italic on already-escaped text
    s = _MD_BOLD_RE.sub(r"<strong>\1</strong>", s)
    s = _MD_ITALIC_RE.sub(r"<em>\1</em>", s)

    # 5. Restore stashed safe HTML tokens
    for idx, frag in enumerate(placeholders):
        s = s.replace(f"\x00PH{idx}\x00", frag)
    return s


# ---------------------------------------------------------------------------
# SSOT Parsers
# ---------------------------------------------------------------------------


def parse_markdown_table_after(text: str, heading_pattern: str) -> list[list[str]]:
    """Extract the first Markdown pipe table appearing after a heading regex."""
    m = re.search(heading_pattern, text, re.MULTILINE)
    if not m:
        return []
    tail = text[m.end() :]
    rows: list[list[str]] = []
    in_table = False
    for line in tail.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            in_table = True
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            # Skip separator row like | --- | --- |
            if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
                continue
            rows.append(cells)
        elif in_table:
            break
    # Drop header row if present
    return rows[1:] if len(rows) > 1 else []


def parse_scene_frontmatter(path: pathlib.Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {"name": path.stem}
    meta: dict[str, str] = {"name": path.stem}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta


def parse_scenes(root: pathlib.Path) -> list[dict[str, str]]:
    scenes_dir = root / "scenes"
    if not scenes_dir.is_dir():
        return []
    order = ["research", "exec", "fast", "independent-plan", "check-plan", "review-diff", "fact-check"]
    found = {p.stem: parse_scene_frontmatter(p) for p in sorted(scenes_dir.glob("*.md"))}
    ordered: list[dict[str, str]] = []
    for name in order:
        if name in found:
            ordered.append(found.pop(name))
    for name in sorted(found):
        ordered.append(found[name])
    return ordered


def parse_changelog(root: pathlib.Path) -> list[dict[str, Any]]:
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return []
    releases: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    cur_sec: dict[str, Any] | None = None

    rel_re = re.compile(r"^##\s+\[?v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\]?\s*(?:[—-]\s*(.+))?$")
    sec_re = re.compile(r"^###\s+(.+)$")

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        m_rel = rel_re.match(line.strip())
        if m_rel:
            cur = {
                "version": m_rel.group(1).strip(),
                "date": (m_rel.group(2) or "").strip(),
                "headline": "",
                "sections": [],
            }
            releases.append(cur)
            cur_sec = None
            continue
        if cur is None:
            continue
        stripped = line.strip()
        if not stripped or stripped == "---":
            continue
        m_sec = sec_re.match(stripped)
        if m_sec:
            cur_sec = {"kind": m_sec.group(1).strip(), "items": []}
            cur["sections"].append(cur_sec)
            continue
        if cur_sec is None and stripped.startswith("**") and stripped.endswith("**") and not cur["headline"]:
            cur["headline"] = stripped.strip("*").strip()
            continue
        if line.startswith("  ") and stripped.startswith("- "):
            # Nested migration note / sub-bullet
            if cur_sec and cur_sec["items"]:
                cur_sec["items"][-1] += " " + stripped[2:].strip()
            else:
                if cur_sec is None:
                    cur_sec = {"kind": "Highlights", "items": []}
                    cur["sections"].append(cur_sec)
                cur_sec["items"].append(stripped[2:].strip())
        elif stripped.startswith("- "):
            item_text = stripped[2:].strip()
            if cur_sec is None:
                cur_sec = {"kind": "Highlights", "items": []}
                cur["sections"].append(cur_sec)
            cur_sec["items"].append(item_text)
    return releases


def parse_roadmap(root: pathlib.Path) -> dict[str, Any]:
    path = root / "ROADMAP.md"
    if not path.is_file():
        return {"shipped": [], "backlog": [], "anti_roadmap": []}
    shipped: list[dict[str, Any]] = []
    backlog: list[dict[str, Any]] = []
    anti_roadmap: list[str] = []

    mode = ""
    cur: dict[str, Any] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("## "):
            title = stripped[3:].strip()
            if title.startswith("Shipped"):
                mode = "shipped"
                cur = {"title": title.replace("✅", "").strip(), "goal": "", "items": []}
                shipped.append(cur)
            elif title.startswith("Backlog"):
                mode = "backlog"
                cur = {"title": title, "goal": "", "items": []}
                backlog.append(cur)
            elif title.startswith("Anti-Roadmap"):
                mode = "anti"
                cur = None
            else:
                mode = "other"
                cur = None
            continue
        if mode in ("shipped", "backlog") and cur is not None:
            if stripped.startswith("*Goal:") and stripped.endswith("*"):
                cur["goal"] = stripped.strip("*").replace("Goal:", "", 1).strip()
            elif stripped.startswith("- [x] ") or stripped.startswith("- [ ] "):
                done = stripped.startswith("- [x] ")
                cur["items"].append({"done": done, "text": stripped[6:].strip()})
        elif mode == "anti":
            if stripped.startswith("- "):
                anti_roadmap.append(stripped[2:].strip())

    # Show newest shipped milestones first
    shipped.reverse()
    return {"shipped": shipped, "backlog": backlog, "anti_roadmap": anti_roadmap}


def collect_ssot_data(root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    plugin = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    version = str(plugin.get("version") or "").strip()
    if not SEMVER_RE.match(version):
        raise ValueError(f"Invalid SemVer in plugin.json: {version!r}")

    server_path = root / "server.json"
    server = json.loads(server_path.read_text(encoding="utf-8")) if server_path.is_file() else {}
    mcp_pkg = (server.get("packages") or [{}])[0]

    agents_path = root / "agents.json"
    agents_data = json.loads(agents_path.read_text(encoding="utf-8")) if agents_path.is_file() else {}
    acp_agents = list(agents_data.get("agents") or [])

    skill_text = (root / "skills" / "agent-offload" / "SKILL.md").read_text(encoding="utf-8")
    routing_codes = parse_markdown_table_after(skill_text, r"^##\s+2×2 Routing Matrix")

    baseline_text = (root / "docs" / "routing-baseline.md").read_text(encoding="utf-8")
    capability_bands = parse_markdown_table_after(baseline_text, r"^##\s+1\.\s+The 4 Capability Bands")

    scenes = parse_scenes(root)
    changelog = parse_changelog(root)
    roadmap = parse_roadmap(root)

    # Verify host integration artifacts exist in-repo
    has_ag_hook = (root / "hooks" / "antigravity.json").is_file() and (root / "hooks.json").is_file()
    has_cc_plugin = (root / ".claude-plugin" / "plugin.json").is_file() and (root / "hooks" / "claude-code.json").is_file()
    has_cursor_hook = (root / "hooks" / "cursor.json").is_file()
    has_mcp_tmpl = (root / "docs" / "templates" / "mcp_config.json").is_file()
    has_ps1 = (root / "scripts" / "install.ps1").is_file()

    hosts = [
        {
            "host": "Antigravity",
            "cli": "Yes (default, 0 idle MCP)",
            "mcp": "Opt-in (`setup` / `docs/templates/mcp_config.json`)" if has_mcp_tmpl else "Opt-in",
            "hooks": "Native (`hooks.json` / `hooks/antigravity.json`)" if has_ag_hook else "Partial",
            "native": "`init-host antigravity`",
            "profiles": "`full`",
            "windows": "Yes (copy-install)" if has_ps1 else "WSL",
        },
        {
            "host": "Claude Code",
            "cli": "Yes (default)",
            "mcp": "Marketplace (`.claude-plugin/`) & `claude mcp add`" if has_cc_plugin else "Opt-in",
            "hooks": "Native (`PreToolUse` / `SubagentStart|Stop`)" if has_cc_plugin else "Partial",
            "native": "`init-host claude-code`",
            "profiles": "`full` · `subagent-only`",
            "windows": "Yes" if has_ps1 else "WSL",
        },
        {
            "host": "Codex",
            "cli": "Yes (default)",
            "mcp": "Opt-in (`~/.codex/config.toml`)",
            "hooks": "Normalized `Bash`/`shell`/`apply_patch`",
            "native": "`init-host codex` (`~/.codex/agents/ao-*.toml`)",
            "profiles": "`full` · `subagent-only`",
            "windows": "Yes" if has_ps1 else "WSL",
        },
        {
            "host": "Cursor",
            "cli": "Yes (default)",
            "mcp": "Opt-in (`~/.cursor/mcp.json`)",
            "hooks": "Native (`hooks/cursor.json`)" if has_cursor_hook else "Partial",
            "native": "`init-host cursor` + User Rules",
            "profiles": "`full` · `subagent-only`",
            "windows": "Yes" if has_ps1 else "WSL",
        },
        {
            "host": "Generic MCP Client",
            "cli": "Yes (`offload.py`)",
            "mcp": "Official MCP Registry `.mcpb` (`io.github.JazzuLu/agent-offload`)",
            "hooks": "n/a (host-dependent)",
            "native": "n/a",
            "profiles": "n/a",
            "windows": "Yes (`.mcpb` win32 override)",
        },
    ]

    backends_matrix = [
        {
            "backend": "`pi`",
            "tier": "Tier 1 · Runtime-Blocked",
            "mechanism": "`scripts/pi_guard_ext.ts` pre-execution write/bash/credential block + hard wrap-up gate + stall guard",
            "best_for": "Primary read/exec/review worker (strictest read-only guarantee)",
        },
        {
            "backend": "`opencode` / `kimi` / `gemini` (ACP)",
            "tier": "Tier 1.5 · ACP Permission Gate + Snapshot",
            "mechanism": "`scripts/acp_client.py` Layer-2 `session/request_permission` deny + read-back model verification + Layer-3 snapshot",
            "best_for": "Fast multi-provider ACP agents with deterministic model pinning",
        },
        {
            "backend": "`claude` / `codex` / `opencode` / `kimi` / `gemini` (CLI)",
            "tier": "Tier 2 · Post-Run Snapshot Verified",
            "mechanism": "Git porcelain + non-git `os.walk` SHA-256 snapshot (`scripts/snapshot.py`) + isolated `--worktree`",
            "best_for": "Cross-family `--council` reviews and existing CLI subscriptions",
        },
        {
            "backend": "`api` (OpenAI / Anthropic / Gemini / Ollama)",
            "tier": "Tool-less Fast Tier",
            "mechanism": "Pure stdlib `urllib.request` (`<1s` TTFT); blocked on tool-dependent scenes (`[API_REQUIRES_TOOLS]`)",
            "best_for": "`fast` extraction, summarization, formatting, local Ollama",
        },
    ]

    return {
        "version": version,
        "plugin": plugin,
        "server": server,
        "mcp_pkg": mcp_pkg,
        "scenes": scenes,
        "acp_agents": acp_agents,
        "routing_codes": routing_codes,
        "capability_bands": capability_bands,
        "hosts": hosts,
        "backends": backends_matrix,
        "changelog": changelog,
        "roadmap": roadmap,
    }


# ---------------------------------------------------------------------------
# Static CSS & JS Assets (Linear/Geist aesthetic matching scripts/ui.py)
# ---------------------------------------------------------------------------

PORTAL_CSS = """\
:root {
  --bg: #09090b;
  --surface: #111114;
  --surface-2: #18181b;
  --border: #27272a;
  --border-strong: #3f3f46;
  --text: #fafafa;
  --text-muted: #a1a1aa;
  --accent: #10b981;
  --accent-soft: rgba(16, 185, 129, 0.12);
  --amber: #f59e0b;
  --amber-soft: rgba(245, 158, 11, 0.12);
  --blue: #38bdf8;
  --blue-soft: rgba(56, 189, 248, 0.12);
  --rose: #f43f5e;
  --rose-soft: rgba(244, 63, 94, 0.12);
  --code-bg: #0c0c0f;
  --shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
  --radius: 12px;
  --font-sans: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  --font-mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, "Liberation Mono", monospace;
}

[data-theme="light"] {
  --bg: #fafafa;
  --surface: #ffffff;
  --surface-2: #f4f4f5;
  --border: #e4e4e7;
  --border-strong: #d4d4d8;
  --text: #09090b;
  --text-muted: #52525b;
  --accent: #059669;
  --accent-soft: rgba(5, 150, 105, 0.10);
  --amber: #d97706;
  --amber-soft: rgba(217, 119, 6, 0.10);
  --blue: #0284c7;
  --blue-soft: rgba(2, 132, 199, 0.10);
  --rose: #e11d48;
  --rose-soft: rgba(225, 29, 72, 0.10);
  --code-bg: #f4f4f5;
  --shadow: 0 8px 24px rgba(9, 9, 11, 0.06);
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: var(--font-sans);
  font-size: 15px;
  line-height: 1.65;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code {
  font-family: var(--font-mono);
  font-size: 0.87em;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 0.1em 0.38em;
}
pre {
  margin: 0;
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px 18px;
  overflow-x: auto;
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.6;
  position: relative;
}
pre code { background: none; border: none; padding: 0; font-size: inherit; }

.container { max-width: 1120px; margin: 0 auto; padding: 0 22px; }

/* Sticky Navbar */
.topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  backdrop-filter: blur(12px);
  background: color-mix(in srgb, var(--bg) 86%, transparent);
  border-bottom: 1px solid var(--border);
}
.topbar-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 60px;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-weight: 700;
  font-size: 15px;
  color: var(--text);
  letter-spacing: -0.02em;
}
.brand:hover { text-decoration: none; }
.brand-dot {
  width: 24px;
  height: 24px;
  border-radius: 7px;
  background: linear-gradient(135deg, var(--accent), var(--blue));
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #09090b;
  font-weight: 800;
  font-size: 13px;
}
.ver-pill {
  font-family: var(--font-mono);
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
}
.nav-links { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.nav-links a {
  color: var(--text-muted);
  font-size: 14px;
  font-weight: 500;
  padding: 6px 10px;
  border-radius: 7px;
}
.nav-links a:hover, .nav-links a.active {
  color: var(--text);
  background: var(--surface-2);
  text-decoration: none;
}
.nav-actions { display: flex; align-items: center; gap: 8px; }
.btn-ghost {
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 5px 10px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.btn-ghost:hover { border-color: var(--border-strong); text-decoration: none; }

/* Hero */
.hero { padding: 64px 0 40px; }
.hero-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  padding: 4px 12px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-muted);
  margin-bottom: 18px;
}
.hero h1 {
  font-size: clamp(32px, 5vw, 52px);
  line-height: 1.12;
  letter-spacing: -0.035em;
  margin: 0 0 16px;
  max-width: 820px;
}
.hero p.lead {
  font-size: 17px;
  color: var(--text-muted);
  max-width: 740px;
  margin: 0 0 28px;
}
.hero-cta { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 34px; }
.btn-primary {
  background: var(--accent);
  color: #052e16;
  font-weight: 600;
  padding: 10px 18px;
  border-radius: 8px;
  font-size: 14px;
}
.btn-primary:hover { filter: brightness(1.08); text-decoration: none; }
.btn-secondary {
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  font-weight: 600;
  padding: 10px 18px;
  border-radius: 8px;
  font-size: 14px;
}
.btn-secondary:hover { border-color: var(--border-strong); text-decoration: none; }

.stats-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 12px;
}
.stat-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 14px 16px;
}
.stat-card .k { font-size: 12px; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
.stat-card .v { font-size: 18px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }

/* Sections & Cards */
section.block { padding: 36px 0; border-top: 1px solid var(--border); }
.section-head { margin-bottom: 22px; }
.section-head h2 { margin: 0 0 6px; font-size: 24px; letter-spacing: -0.02em; }
.section-head p { margin: 0; color: var(--text-muted); }

.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; }
.grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 20px;
}
.card h3 { margin: 0 0 8px; font-size: 16px; letter-spacing: -0.01em; }
.card p { margin: 0; color: var(--text-muted); font-size: 14px; }

/* Quadrant Cards */
.quad-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }
.quad-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
}
.quad-card.accent { border-color: color-mix(in srgb, var(--accent) 45%, var(--border)); }
.quad-card.amber { border-color: color-mix(in srgb, var(--amber) 45%, var(--border)); }
.quad-card.blue { border-color: color-mix(in srgb, var(--blue) 45%, var(--border)); }
.tag {
  display: inline-block;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  margin-bottom: 8px;
  background: var(--surface-2);
  color: var(--text-muted);
}
.tag.green { background: var(--accent-soft); color: var(--accent); }
.tag.amber { background: var(--amber-soft); color: var(--amber); }
.tag.blue { background: var(--blue-soft); color: var(--blue); }
.tag.rose { background: var(--rose-soft); color: var(--rose); }

/* Tabs & Code Copy */
.tabs-bar { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
.tab-btn {
  background: var(--surface);
  color: var(--text-muted);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 7px 13px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.tab-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: color-mix(in srgb, var(--accent) 45%, var(--border));
}
.tab-panel { display: none; }
.tab-panel.active { display: block; }
.code-wrap { position: relative; }
.copy-btn {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 2;
  background: var(--surface-2);
  color: var(--text-muted);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 4px 10px;
  font-size: 12px;
  cursor: pointer;
}
.copy-btn:hover { color: var(--text); border-color: var(--border-strong); }

/* Screenshots */
.shot-fig {
  margin: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow);
}
.shot-fig img { width: 100%; height: auto; display: block; }
.shot-fig figcaption { padding: 12px 16px; font-size: 13px; color: var(--text-muted); border-top: 1px solid var(--border); }

/* Tables & Filter */
.search-input {
  width: 100%;
  max-width: 440px;
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 13px;
  font-size: 14px;
  margin-bottom: 18px;
}
.search-input:focus { outline: none; border-color: var(--accent); }
.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
}
table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
th, td { text-align: left; padding: 11px 14px; border-bottom: 1px solid var(--border); vertical-align: top; }
th {
  background: var(--surface-2);
  color: var(--text-muted);
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  white-space: nowrap;
}
tr:last-child td { border-bottom: none; }
tr:hover td { background: color-mix(in srgb, var(--surface-2) 55%, transparent); }

/* Changelog & Roadmap */
.release-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 20px 22px;
  margin-bottom: 16px;
}
.release-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.release-head h3 { margin: 0; font-size: 19px; font-family: var(--font-mono); }
.release-headline { color: var(--text-muted); font-size: 14px; margin: 0 0 12px; }
.release-card ul { margin: 6px 0 12px 18px; padding: 0; }
.release-card li { margin-bottom: 6px; font-size: 14px; }
.jump-pills { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 20px; }
.jump-pills a {
  font-family: var(--font-mono);
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-muted);
}
.jump-pills a:hover { color: var(--text); border-color: var(--accent); text-decoration: none; }

.page-header { padding: 40px 0 20px; }
.page-header h1 { margin: 0 0 8px; font-size: 32px; letter-spacing: -0.03em; }
.page-header p { margin: 0; color: var(--text-muted); max-width: 760px; }

.checklist { list-style: none; padding: 0; margin: 10px 0 0; }
.checklist li { padding: 5px 0; font-size: 14px; display: flex; gap: 8px; align-items: flex-start; }
.chk { font-family: var(--font-mono); font-weight: 700; flex-shrink: 0; }
.chk.done { color: var(--accent); }
.chk.todo { color: var(--amber); }

footer.site-footer {
  border-top: 1px solid var(--border);
  padding: 28px 0 40px;
  margin-top: 32px;
  color: var(--text-muted);
  font-size: 13px;
}
.footer-inner { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }

@media (max-width: 680px) {
  .topbar-inner { flex-wrap: wrap; padding: 10px 0; }
  .hero { padding: 38px 0 28px; }
}
"""

PORTAL_JS = """\
(function () {
  var root = document.documentElement;
  var saved = null;
  try { saved = localStorage.getItem('ao-portal-theme'); } catch (e) {}
  if (saved === 'light' || saved === 'dark') {
    root.setAttribute('data-theme', saved);
  } else if (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) {
    root.setAttribute('data-theme', 'light');
  }

  var toggle = document.getElementById('theme-toggle');
  if (toggle) {
    toggle.addEventListener('click', function () {
      var cur = root.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
      var next = cur === 'light' ? 'dark' : 'light';
      root.setAttribute('data-theme', next);
      try { localStorage.setItem('ao-portal-theme', next); } catch (e) {}
    });
  }

  // Quickstart tabs
  document.querySelectorAll('[data-tab-group]').forEach(function (group) {
    var btns = group.querySelectorAll('[data-tab-target]');
    var panels = group.querySelectorAll('[data-tab-panel]');
    btns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var target = btn.getAttribute('data-tab-target');
        btns.forEach(function (b) { b.classList.toggle('active', b === btn); });
        panels.forEach(function (p) {
          p.classList.toggle('active', p.getAttribute('data-tab-panel') === target);
        });
      });
    });
  });

  // Copy buttons
  document.querySelectorAll('[data-copy-code]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var wrap = btn.closest('.code-wrap');
      var code = wrap ? wrap.querySelector('code') : null;
      if (!code || !navigator.clipboard) return;
      var orig = btn.textContent;
      var done = btn.getAttribute('data-copied') || 'Copied';
      navigator.clipboard.writeText(code.textContent || '').then(function () {
        btn.textContent = done;
        setTimeout(function () { btn.textContent = orig; }, 1400);
      }).catch(function () {});
    });
  });

  // Live table / release card search filters
  document.querySelectorAll('[data-filter-target]').forEach(function (input) {
    var selector = input.getAttribute('data-filter-target');
    input.addEventListener('input', function () {
      var q = (input.value || '').trim().toLowerCase();
      document.querySelectorAll(selector).forEach(function (el) {
        var hay = (el.textContent || '').toLowerCase();
        el.style.display = !q || hay.indexOf(q) !== -1 ? '' : 'none';
      });
    });
  });
})();
"""


# ---------------------------------------------------------------------------
# HTML Layout & Page Builders
# ---------------------------------------------------------------------------


def _rel_prefix(lang: str, slug: str) -> str:
    """Return relative path prefix back to site root from a page's directory."""
    depth = 0
    if lang == "zh":
        depth += 1
    if slug != "index":
        depth += 1
    return "../" * depth if depth else "./"


def _page_href(from_lang: str, from_slug: str, to_lang: str, to_slug: str) -> str:
    prefix = _rel_prefix(from_lang, from_slug)
    parts: list[str] = []
    if to_lang == "zh":
        parts.append("zh")
    if to_slug != "index":
        parts.append(to_slug)
    if not parts:
        return prefix if prefix != "./" else "./"
    return prefix + "/".join(parts) + "/"


def _render_code_block(code: str, copy_label: str, copied_label: str) -> str:
    return (
        '<div class="code-wrap">'
        f'<button type="button" class="copy-btn" data-copy-code data-copied="{html.escape(copied_label, quote=True)}">'
        f"{html.escape(copy_label)}</button>"
        f"<pre><code>{html.escape(code)}</code></pre>"
        "</div>"
    )


def _render_shell(
    *,
    lang: str,
    slug: str,
    page_title: str,
    description: str,
    body_html: str,
    data: dict[str, Any],
) -> str:
    t = I18N[lang]
    other_lang = "zh" if lang == "en" else "en"
    root_prefix = _rel_prefix(lang, slug)
    ver = data["version"]

    nav_items = [
        ("index", t["nav_home"]),
        ("docs", t["nav_docs"]),
        ("matrix", t["nav_matrix"]),
        ("changelog", t["nav_changelog"]),
        ("roadmap", t["nav_roadmap"]),
    ]
    nav_parts: list[str] = []
    for s, label in nav_items:
        cls_attr = ' class="active"' if s == slug else ""
        href = html.escape(_page_href(lang, slug, lang, s), quote=True)
        nav_parts.append(f'<a href="{href}"{cls_attr}>{html.escape(label)}</a>')
    nav_html = "".join(nav_parts)
    lang_href = _page_href(lang, slug, other_lang, slug)
    home_href = _page_href(lang, slug, lang, "index")

    return f"""<!DOCTYPE html>
<html lang="{t['lang_attr']}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(page_title)} — {html.escape(t['site_title'])}</title>
  <meta name="description" content="{html.escape(description, quote=True)}" />
  <link rel="stylesheet" href="{root_prefix}assets/style.css" />
</head>
<body>
  <header class="topbar">
    <div class="container topbar-inner">
      <a class="brand" href="{html.escape(home_href, quote=True)}">
        <span class="brand-dot">⚡</span>
        <span>{html.escape(t['site_title'])}</span>
        <span class="ver-pill">v{html.escape(ver)}</span>
      </a>
      <nav class="nav-links" aria-label="Main navigation">
        {nav_html}
        <a href="{REPO_URL}" target="_blank" rel="noopener noreferrer">{html.escape(t['nav_github'])} ↗</a>
      </nav>
      <div class="nav-actions">
        <a class="btn-ghost" href="{html.escape(lang_href, quote=True)}">{html.escape(t['lang_switch_label'])}</a>
        <button type="button" id="theme-toggle" class="btn-ghost" aria-label="{html.escape(t['theme_toggle_label'], quote=True)}">◐</button>
      </div>
    </div>
  </header>
  <main>
{body_html}
  </main>
  <footer class="site-footer">
    <div class="container footer-inner">
      <span>{html.escape(t['footer_note'])} · v{html.escape(ver)}</span>
      <span>
        <a href="{root_prefix}data/portal-meta.json">{html.escape(t['footer_meta'])} (JSON)</a> ·
        <a href="{SKILLS_SH_URL}" target="_blank" rel="noopener noreferrer">skills.sh</a> ·
        <a href="{REPO_URL}/releases/tag/v{html.escape(ver, quote=True)}" target="_blank" rel="noopener noreferrer">v{html.escape(ver)}</a>
      </span>
    </div>
  </footer>
  <script src="{root_prefix}assets/app.js"></script>
</body>
</html>
"""


def _build_home_page(lang: str, data: dict[str, Any]) -> str:
    t = I18N[lang]
    ver = data["version"]
    root_prefix = _rel_prefix(lang, "index")
    dash_img = "dashboard-zh.png" if lang == "zh" else "dashboard.png"

    posix_cmd = (
        "curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash"
        + (" -s -- --lang zh" if lang == "zh" else "")
        + "\npython3 ~/.local/share/agent-offload/scripts/offload.py show"
    )
    win_cmd = (
        "irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1 | iex\n"
        'py -3 "$HOME\\.local\\share\\agent-offload\\scripts\\offload.py" show'
    )
    ai_cmd = (
        "Read https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md "
        "and install agent-offload for me (CLI-First mode, protect my flagship model)."
        if lang == "en"
        else "请阅读 https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md "
        "并按 CLI-First 模式帮我安装配置 agent-offload（保护我的旗舰模型）。"
    )
    mcp_cmd = (
        "# Optional MCP mode (explicit opt-in; root plugin stays CLI-First)\n"
        "curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --mode mcp\n"
        "# Or Claude Code Marketplace:\n"
        "/plugin marketplace add JazzuLu/agent-offload\n"
        "/plugin install agent-offload@jazzulu-agent-offload"
    )

    body = f"""\
    <section class="hero">
      <div class="container">
        <div class="hero-badge">
          <span class="ver-pill">v{html.escape(ver)}</span>
          <span>{html.escape(t['hero_badge_prefix'])} · {html.escape(t['tagline'])}</span>
        </div>
        <h1>{html.escape(t['hero_h1'])}</h1>
        <p class="lead">{html.escape(t['hero_sub'])}</p>
        <div class="hero-cta">
          <a class="btn-primary" href="#quickstart">{html.escape(t['cta_quickstart'])}</a>
          <a class="btn-secondary" href="{html.escape(_page_href(lang, 'index', lang, 'matrix'), quote=True)}">{html.escape(t['cta_matrix'])}</a>
          <a class="btn-secondary" href="{REPO_URL}" target="_blank" rel="noopener noreferrer">{html.escape(t['cta_github'])} ↗</a>
        </div>
        <div class="stats-strip">
          <div class="stat-card"><div class="k">{html.escape(t['stat_deps'])}</div><div class="v">{html.escape(t['stat_deps_val'])}</div></div>
          <div class="stat-card"><div class="k">{html.escape(t['stat_tax'])}</div><div class="v">{html.escape(t['stat_tax_val'])}</div></div>
          <div class="stat-card"><div class="k">{html.escape(t['stat_scenes'])}</div><div class="v">{len(data['scenes'])} Markdown Scenes</div></div>
          <div class="stat-card"><div class="k">{html.escape(t['stat_acp'])}</div><div class="v">{len(data['acp_agents'])} ACP + 7 CLIs + API</div></div>
        </div>
      </div>
    </section>

    <section id="quickstart" class="block">
      <div class="container">
        <div class="section-head">
          <h2>{html.escape(t['qs_title'])}</h2>
          <p>{html.escape(t['qs_sub'])}</p>
        </div>
        <div data-tab-group>
          <div class="tabs-bar">
            <button type="button" class="tab-btn active" data-tab-target="posix">{html.escape(t['tab_posix'])}</button>
            <button type="button" class="tab-btn" data-tab-target="win">{html.escape(t['tab_win'])}</button>
            <button type="button" class="tab-btn" data-tab-target="ai">{html.escape(t['tab_ai'])}</button>
            <button type="button" class="tab-btn" data-tab-target="mcp">{html.escape(t['tab_mcp'])}</button>
          </div>
          <div class="tab-panel active" data-tab-panel="posix">{_render_code_block(posix_cmd, t['copy_btn'], t['copied_btn'])}</div>
          <div class="tab-panel" data-tab-panel="win">{_render_code_block(win_cmd, t['copy_btn'], t['copied_btn'])}</div>
          <div class="tab-panel" data-tab-panel="ai">{_render_code_block(ai_cmd, t['copy_btn'], t['copied_btn'])}</div>
          <div class="tab-panel" data-tab-panel="mcp">{_render_code_block(mcp_cmd, t['copy_btn'], t['copied_btn'])}</div>
        </div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['pillars_title'])}</h2></div>
        <div class="grid-2">
          <div class="card"><h3>{html.escape(t['p1_title'])}</h3><p>{html.escape(t['p1_body'])}</p></div>
          <div class="card"><h3>{html.escape(t['p2_title'])}</h3><p>{html.escape(t['p2_body'])}</p></div>
          <div class="card"><h3>{html.escape(t['p3_title'])}</h3><p>{html.escape(t['p3_body'])}</p></div>
          <div class="card"><h3>{html.escape(t['p4_title'])}</h3><p>{html.escape(t['p4_body'])}</p></div>
        </div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head">
          <h2>{html.escape(t['quad_title'])}</h2>
          <p>{html.escape(t['quad_sub'])}</p>
        </div>
        <div class="quad-grid">
          <div class="quad-card blue"><span class="tag blue">{html.escape(t['q_tl_tag'])}</span><h3>{html.escape(t['q_tl_title'])}</h3><p>{html.escape(t['q_tl_body'])}</p></div>
          <div class="quad-card amber"><span class="tag amber">{html.escape(t['q_tr_tag'])}</span><h3>{html.escape(t['q_tr_title'])}</h3><p>{html.escape(t['q_tr_body'])}</p></div>
          <div class="quad-card"><span class="tag">{html.escape(t['q_bl_tag'])}</span><h3>{html.escape(t['q_bl_title'])}</h3><p>{html.escape(t['q_bl_body'])}</p></div>
          <div class="quad-card accent"><span class="tag green">{html.escape(t['q_br_tag'])}</span><h3>{html.escape(t['q_br_title'])}</h3><p>{html.escape(t['q_br_body'])}</p></div>
        </div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head">
          <h2>{html.escape(t['shots_title'])}</h2>
          <p>{html.escape(t['shots_sub'])}</p>
        </div>
        <div class="grid-2">
          <figure class="shot-fig">
            <img src="{root_prefix}assets/{dash_img}" alt="{html.escape(t['shot_dash_cap'], quote=True)}" loading="lazy" />
            <figcaption>{html.escape(t['shot_dash_cap'])}</figcaption>
          </figure>
          <figure class="shot-fig">
            <img src="{root_prefix}assets/guardrails-demo.png" alt="{html.escape(t['shot_guard_cap'], quote=True)}" loading="lazy" />
            <figcaption>{html.escape(t['shot_guard_cap'])}</figcaption>
          </figure>
        </div>
      </div>
    </section>
"""
    return _render_shell(
        lang=lang,
        slug="index",
        page_title=t["tagline"],
        description=t["hero_sub"],
        body_html=body,
        data=data,
    )


def _build_docs_page(lang: str, data: dict[str, Any]) -> str:
    t = I18N[lang]
    root_prefix = _rel_prefix(lang, "docs")

    scene_rows = []
    for sc in data["scenes"]:
        limits = [f"max_turns={sc.get('max_turns', '10')}"]
        if sc.get("max_rounds"):
            limits.append(f"max_rounds={sc['max_rounds']}")
        if sc.get("max_chars"):
            limits.append(f"max_chars={sc['max_chars']}")
        tools_flag = "yes" if sc.get("requires_tools", "true").lower() != "false" else "no"
        scene_rows.append(
            "<tr>"
            f"<td><code>{html.escape(sc.get('name', ''))}</code></td>"
            f"<td><code>{html.escape(sc.get('access', ''))}</code></td>"
            f"<td><code>{html.escape(sc.get('trust', ''))}</code></td>"
            f"<td><code>{html.escape(sc.get('tier', ''))}</code></td>"
            f"<td><code>{html.escape(sc.get('default_thinking', ''))}</code></td>"
            f"<td><code>{html.escape(tools_flag)}</code></td>"
            f"<td><code>{html.escape(', '.join(limits))}</code></td>"
            "</tr>"
        )

    tune_cmd = (
        "# 1. Collect sanitized offline local inventory (optional --smoke 2s probe)\n"
        "python3 scripts/offload.py inventory --json\n"
        "# 2. Validate Brain-synthesized tune plan fail-closed\n"
        "python3 scripts/offload.py tune --validate tune_plan.json\n"
        "# 3. Apply atomically with CAS guard & rollback anytime\n"
        "python3 scripts/offload.py tune --apply tune_plan.json\n"
        "python3 scripts/offload.py tune --rollback"
    )

    specs = [
        ("docs/specs/routing-intelligence.md", "Canonical Routing Intelligence Spec (v1.11)"),
        ("docs/routing-baseline.md", "4-Band Capability Baseline Rubric & Cold-Path Tuning"),
        ("docs/specs/native-subagent-offload.md", "Host-Native Cheap Subagent Spec (v1.8)"),
        ("docs/specs/acp-adapter.md", "Stdlib ACP Worker Adapter Spec (v1.7)"),
        ("docs/specs/auto-update-check.md", "Zero-Daemon Auto Update Check Spec (v1.8.1)"),
        ("docs/specs/multi-registry-distribution.md", "Multi-Registry Distribution Spec (v1.9)"),
        ("docs/templates/mcp_config.json", "Portable Opt-in MCP Config Template (v1.11.2)"),
    ]
    spec_items = "".join(
        f'<li><a href="{REPO_URL}/blob/main/{html.escape(p, quote=True)}" target="_blank" rel="noopener noreferrer">'
        f"<code>{html.escape(p)}</code></a> — {html.escape(label)}</li>"
        for p, label in specs
    )

    body = f"""\
    <div class="page-header">
      <div class="container">
        <h1>{html.escape(t['docs_title'])}</h1>
        <p>{html.escape(t['docs_sub'])}</p>
      </div>
    </div>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['docs_modes_title'])}</h2></div>
        <div class="grid-3">
          <div class="card"><h3>{html.escape(t['docs_mode1_t'])}</h3><p>{html.escape(t['docs_mode1_b'])}</p></div>
          <div class="card"><h3>{html.escape(t['docs_mode2_t'])}</h3><p>{html.escape(t['docs_mode2_b'])}</p></div>
          <div class="card"><h3>{html.escape(t['docs_mode3_t'])}</h3><p>{html.escape(t['docs_mode3_b'])}</p></div>
        </div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['docs_arch_title'])}</h2></div>
        <div class="grid-2">
          <figure class="shot-fig">
            <img src="{root_prefix}assets/architecture.png" alt="agent-offload architecture" loading="lazy" />
            <figcaption>Brain-Hands Architecture — CLI-First, Host-Native Subagent &amp; Optional MCP</figcaption>
          </figure>
          <figure class="shot-fig">
            <img src="{root_prefix}assets/setup-smoke.png" alt="offload.py setup smoke test" loading="lazy" />
            <figcaption>Zero-Dep Setup Scanner &amp; 2s Cheap-Worker Smoke Verification</figcaption>
          </figure>
        </div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head">
          <h2>{html.escape(t['docs_scenes_title'])}</h2>
          <p>{html.escape(t['docs_scenes_sub'])}</p>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{html.escape(t['col_scene'])}</th>
                <th>{html.escape(t['col_access'])}</th>
                <th>{html.escape(t['col_trust'])}</th>
                <th>{html.escape(t['col_tier'])}</th>
                <th>{html.escape(t['col_thinking'])}</th>
                <th>{html.escape(t['col_tools'])}</th>
                <th>{html.escape(t['col_limits'])}</th>
              </tr>
            </thead>
            <tbody>{''.join(scene_rows)}</tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['docs_tune_title'])}</h2></div>
        {_render_code_block(tune_cmd, t['copy_btn'], t['copied_btn'])}
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['docs_specs_title'])}</h2></div>
        <div class="card"><ul>{spec_items}</ul></div>
      </div>
    </section>
"""
    return _render_shell(
        lang=lang,
        slug="docs",
        page_title=t["docs_title"],
        description=t["docs_sub"],
        body_html=body,
        data=data,
    )


def _build_matrix_page(lang: str, data: dict[str, Any]) -> str:
    t = I18N[lang]

    code_rows = "".join(
        "<tr class=\"filterable-row\">"
        + "".join(f"<td>{render_inline_md(cell)}</td>" for cell in row[:3])
        + "</tr>"
        for row in data["routing_codes"]
    )
    band_rows = "".join(
        "<tr class=\"filterable-row\">"
        + "".join(f"<td>{render_inline_md(cell)}</td>" for cell in row[:4])
        + "</tr>"
        for row in data["capability_bands"]
    )
    host_rows = "".join(
        "<tr class=\"filterable-row\">"
        f"<td><strong>{html.escape(h['host'])}</strong></td>"
        f"<td>{render_inline_md(h['cli'])}</td>"
        f"<td>{render_inline_md(h['mcp'])}</td>"
        f"<td>{render_inline_md(h['hooks'])}</td>"
        f"<td>{render_inline_md(h['native'])}</td>"
        f"<td>{render_inline_md(h['profiles'])}</td>"
        f"<td>{render_inline_md(h['windows'])}</td>"
        "</tr>"
        for h in data["hosts"]
    )
    backend_rows = "".join(
        "<tr class=\"filterable-row\">"
        f"<td>{render_inline_md(b['backend'])}</td>"
        f"<td><span class=\"tag green\">{html.escape(b['tier'])}</span></td>"
        f"<td>{render_inline_md(b['mechanism'])}</td>"
        f"<td>{render_inline_md(b['best_for'])}</td>"
        "</tr>"
        for b in data["backends"]
    )
    acp_rows = "".join(
        "<tr class=\"filterable-row\">"
        f"<td><code>{html.escape(str(a.get('id', '')))}</code></td>"
        f"<td><code>{html.escape(' '.join(a.get('command') or []))}</code></td>"
        f"<td><code>{html.escape(str(a.get('model_control', '')))}</code></td>"
        f"<td><code>{html.escape(str(a.get('read_back_support', '')))}</code></td>"
        f"<td>{html.escape(str(a.get('notes', '')))}</td>"
        "</tr>"
        for a in data["acp_agents"]
    )

    body = f"""\
    <div class="page-header">
      <div class="container">
        <h1>{html.escape(t['matrix_title'])}</h1>
        <p>{html.escape(t['matrix_sub'])}</p>
      </div>
    </div>

    <section class="block">
      <div class="container">
        <input type="search" class="search-input" data-filter-target=".filterable-row" placeholder="{html.escape(t['filter_placeholder'], quote=True)}" aria-label="Filter matrix tables" />

        <div class="section-head"><h2>{html.escape(t['m_2x2_title'])}</h2></div>
        <div class="table-wrap" style="margin-bottom: 32px;">
          <table>
            <thead><tr><th>{html.escape(t['col_code'])}</th><th>{html.escape(t['col_quadrant'])}</th><th>{html.escape(t['col_when'])}</th></tr></thead>
            <tbody>{code_rows}</tbody>
          </table>
        </div>

        <div class="section-head"><h2>{html.escape(t['m_4band_title'])}</h2></div>
        <div class="table-wrap" style="margin-bottom: 32px;">
          <table>
            <thead><tr><th>{html.escape(t['col_band'])}</th><th>{html.escape(t['col_scenes'])}</th><th>{html.escape(t['col_criteria'])}</th><th>{html.escape(t['col_signals'])}</th></tr></thead>
            <tbody>{band_rows}</tbody>
          </table>
        </div>

        <div class="section-head"><h2>{html.escape(t['m_hosts_title'])}</h2></div>
        <div class="table-wrap" style="margin-bottom: 32px;">
          <table>
            <thead><tr>
              <th>{html.escape(t['col_host'])}</th>
              <th>{html.escape(t['col_cli'])}</th>
              <th>{html.escape(t['col_mcp'])}</th>
              <th>{html.escape(t['col_hooks'])}</th>
              <th>{html.escape(t['col_native'])}</th>
              <th>{html.escape(t['col_profile'])}</th>
              <th>{html.escape(t['col_win'])}</th>
            </tr></thead>
            <tbody>{host_rows}</tbody>
          </table>
        </div>

        <div class="section-head"><h2>{html.escape(t['m_backends_title'])}</h2></div>
        <div class="table-wrap" style="margin-bottom: 32px;">
          <table>
            <thead><tr><th>{html.escape(t['col_backend'])}</th><th>{html.escape(t['col_ro_tier'])}</th><th>{html.escape(t['col_mechanism'])}</th><th>{html.escape(t['col_best_for'])}</th></tr></thead>
            <tbody>{backend_rows}</tbody>
          </table>
        </div>

        <div class="section-head"><h2>{html.escape(t['m_acp_title'])}</h2></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>{html.escape(t['col_acp_id'])}</th><th>{html.escape(t['col_acp_cmd'])}</th><th>{html.escape(t['col_acp_ctrl'])}</th><th>{html.escape(t['col_acp_rb'])}</th><th>{html.escape(t['col_acp_notes'])}</th></tr></thead>
            <tbody>{acp_rows}</tbody>
          </table>
        </div>
      </div>
    </section>
"""
    return _render_shell(
        lang=lang,
        slug="matrix",
        page_title=t["matrix_title"],
        description=t["matrix_sub"],
        body_html=body,
        data=data,
    )


def _badge_class(kind: str) -> str:
    low = kind.lower()
    if "add" in low:
        return "green"
    if "fix" in low:
        return "blue"
    if "sec" in low or "break" in low:
        return "rose"
    return "amber"


def _build_changelog_page(lang: str, data: dict[str, Any]) -> str:
    t = I18N[lang]
    releases = data["changelog"]
    jumps = "".join(
        f'<a href="#v{html.escape(r["version"], quote=True)}">v{html.escape(r["version"])}</a>'
        for r in releases
    )
    cards: list[str] = []
    for idx, rel in enumerate(releases):
        ver = rel["version"]
        latest_badge = f' <span class="ver-pill">{html.escape(t["cl_latest"])}</span>' if idx == 0 else ""
        date_html = f'<span style="color:var(--text-muted);font-size:13px;">{html.escape(rel["date"])}</span>' if rel["date"] else ""
        dl_links = (
            f'<a class="btn-ghost" href="{REPO_URL}/releases/tag/v{html.escape(ver, quote=True)}" target="_blank" rel="noopener noreferrer">'
            f"{html.escape(t['cl_gh_release'])} ↗</a>"
        )
        if idx == 0 and data["mcp_pkg"].get("identifier"):
            dl_links += (
                f' <a class="btn-ghost" href="{html.escape(str(data["mcp_pkg"]["identifier"]), quote=True)}" target="_blank" rel="noopener noreferrer">'
                f"{html.escape(t['cl_mcpb'])}</a>"
            )
        sec_html = []
        for sec in rel["sections"]:
            items = "".join(f"<li>{render_inline_md(it)}</li>" for it in sec["items"])
            sec_html.append(
                f'<div><span class="tag {_badge_class(sec["kind"])}">{html.escape(sec["kind"])}</span><ul>{items}</ul></div>'
            )
        headline_html = f'<p class="release-headline">{render_inline_md(rel["headline"])}</p>' if rel["headline"] else ""
        cards.append(
            f'<article id="v{html.escape(ver, quote=True)}" class="release-card">'
            f'<div class="release-head"><div><h3>v{html.escape(ver)}{latest_badge}</h3>{date_html}</div><div>{dl_links}</div></div>'
            f"{headline_html}{''.join(sec_html)}"
            "</article>"
        )

    body = f"""\
    <div class="page-header">
      <div class="container">
        <h1>{html.escape(t['cl_title'])}</h1>
        <p>{html.escape(t['cl_sub'])}</p>
      </div>
    </div>

    <section class="block">
      <div class="container">
        <input type="search" class="search-input" data-filter-target=".release-card" placeholder="{html.escape(t['cl_search'], quote=True)}" aria-label="Search changelog" />
        <div class="jump-pills">{jumps}</div>
        {''.join(cards)}
      </div>
    </section>
"""
    return _render_shell(
        lang=lang,
        slug="changelog",
        page_title=t["cl_title"],
        description=t["cl_sub"],
        body_html=body,
        data=data,
    )


def _build_roadmap_page(lang: str, data: dict[str, Any]) -> str:
    t = I18N[lang]
    rm = data["roadmap"]

    def _render_milestones(items: list[dict[str, Any]]) -> str:
        out: list[str] = []
        for ms in items:
            goal = f'<p class="release-headline">{render_inline_md(ms["goal"])}</p>' if ms["goal"] else ""
            checks = "".join(
                f'<li><span class="chk {"done" if it["done"] else "todo"}">{"✓" if it["done"] else "○"}</span>'
                f'<span>{render_inline_md(it["text"])}</span></li>'
                for it in ms["items"]
            )
            out.append(
                '<article class="release-card">'
                f"<h3>{html.escape(ms['title'])}</h3>{goal}"
                f'<ul class="checklist">{checks}</ul>'
                "</article>"
            )
        return "".join(out)

    anti_items = "".join(f"<li>{render_inline_md(x)}</li>" for x in rm["anti_roadmap"])

    body = f"""\
    <div class="page-header">
      <div class="container">
        <h1>{html.escape(t['rm_title'])}</h1>
        <p>{html.escape(t['rm_sub'])}</p>
      </div>
    </div>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['rm_backlog'])}</h2></div>
        {_render_milestones(rm['backlog'])}
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['rm_anti'])}</h2></div>
        <div class="card"><ul>{anti_items}</ul></div>
      </div>
    </section>

    <section class="block">
      <div class="container">
        <div class="section-head"><h2>{html.escape(t['rm_shipped'])}</h2></div>
        {_render_milestones(rm['shipped'])}
      </div>
    </section>
"""
    return _render_shell(
        lang=lang,
        slug="roadmap",
        page_title=t["rm_title"],
        description=t["rm_sub"],
        body_html=body,
        data=data,
    )


# ---------------------------------------------------------------------------
# Build & Fail-Closed Structural/Link Verification (--check)
# ---------------------------------------------------------------------------


def _assert_safe_output_dir(out: pathlib.Path, root: pathlib.Path) -> None:
    """Refuse to wipe repo root, filesystem root, home dir, or any directory containing .git."""
    resolved_out = out.resolve()
    resolved_root = root.resolve()
    home_dir = pathlib.Path.home().resolve()
    if resolved_out == resolved_out.parent or resolved_out == home_dir:
        raise ValueError(f"Refusing unsafe portal output directory: {resolved_out}")
    if resolved_out == resolved_root or resolved_out in resolved_root.parents:
        raise ValueError(f"Refusing to overwrite repository root or ancestor: {resolved_out}")
    if (resolved_out / ".git").exists():
        raise ValueError(f"Refusing to overwrite git repository directory: {resolved_out}")


def build_portal(output_dir: pathlib.Path, root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    """Compile the complete EN/ZH static portal into ``output_dir``."""
    data = collect_ssot_data(root)
    out = pathlib.Path(output_dir).resolve()
    _assert_safe_output_dir(out, root)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    # Disable Jekyll on GitHub Pages
    (out / ".nojekyll").write_text("", encoding="utf-8", newline="\n")

    # Shared CSS / JS & live assets
    assets_dir = out / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "style.css").write_text(PORTAL_CSS, encoding="utf-8", newline="\n")
    (assets_dir / "app.js").write_text(PORTAL_JS, encoding="utf-8", newline="\n")

    copied_assets: list[str] = []
    for asset_name in PORTAL_ASSETS:
        src = root / "docs" / "assets" / asset_name
        if src.is_file():
            shutil.copy2(src, assets_dir / asset_name)
            copied_assets.append(asset_name)

    builders = {
        "index": _build_home_page,
        "docs": _build_docs_page,
        "matrix": _build_matrix_page,
        "changelog": _build_changelog_page,
        "roadmap": _build_roadmap_page,
    }

    written_pages: list[str] = []
    for lang in ("en", "zh"):
        for slug in PAGE_SLUGS:
            page_dir = out if (lang == "en" and slug == "index") else out / (
                slug if lang == "en" else ("zh" if slug == "index" else f"zh/{slug}")
            )
            page_dir.mkdir(parents=True, exist_ok=True)
            html_doc = builders[slug](lang, data)
            target = page_dir / "index.html"
            target.write_text(html_doc, encoding="utf-8", newline="\n")
            written_pages.append(target.relative_to(out).as_posix())

    # Structured build manifest (deterministic, zero secrets)
    meta = {
        "name": data["plugin"].get("name", "agent-offload"),
        "version": data["version"],
        "portal_url": PORTAL_URL,
        "repository": REPO_URL,
        "mcp_name": data["server"].get("name", ""),
        "mcpb_url": data["mcp_pkg"].get("identifier", ""),
        "mcpb_sha256": data["mcp_pkg"].get("fileSha256", ""),
        "counts": {
            "pages": len(written_pages),
            "scenes": len(data["scenes"]),
            "acp_agents": len(data["acp_agents"]),
            "routing_codes": len(data["routing_codes"]),
            "capability_bands": len(data["capability_bands"]),
            "releases": len(data["changelog"]),
            "shipped_milestones": len(data["roadmap"]["shipped"]),
            "assets": len(copied_assets),
        },
        "pages": sorted(written_pages),
        "assets": sorted(copied_assets),
    }
    data_dir = out / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "portal-meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return meta


class _HTMLAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang_attr: str = ""
        self.has_title = False
        self.has_h1 = False
        self.in_title = False
        self.title_text = ""
        self.refs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "html":
            self.lang_attr = str(attr_map.get("lang") or "")
        elif tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.has_h1 = True
        for key in ("href", "src"):
            val = attr_map.get(key)
            if val is not None:
                self.refs.append((key, val))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
            if self.title_text.strip():
                self.has_title = True

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_text += data


def verify_portal(output_dir: pathlib.Path, root: pathlib.Path = REPO_ROOT) -> dict[str, Any]:
    """Fail-closed audit of generated portal HTML, internal links, assets, and EN/ZH parity."""
    out = pathlib.Path(output_dir).resolve()
    errors: list[str] = []

    # 1. I18N key parity
    en_keys = set(I18N["en"].keys())
    zh_keys = set(I18N["zh"].keys())
    if en_keys != zh_keys:
        errors.append(f"I18N key mismatch: en-zh={sorted(en_keys - zh_keys)}, zh-en={sorted(zh_keys - en_keys)}")

    # 2. Required root markers & manifest
    if not (out / ".nojekyll").is_file():
        errors.append("Missing .nojekyll in portal output")
    meta_path = out / "data" / "portal-meta.json"
    if not meta_path.is_file():
        errors.append("Missing data/portal-meta.json")
        raise ValueError("; ".join(errors))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    plugin_ver = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["version"]
    if meta.get("version") != plugin_ver:
        errors.append(f"portal-meta.json version {meta.get('version')!r} != plugin.json {plugin_ver!r}")

    counts = meta.get("counts") or {}
    mins = {
        "pages": 10,
        "scenes": 7,
        "acp_agents": 3,
        "routing_codes": 10,
        "capability_bands": 4,
        "releases": 5,
        "shipped_milestones": 5,
        "assets": len(PORTAL_ASSETS),
    }
    for k, minimum in mins.items():
        if int(counts.get(k, 0)) < minimum:
            errors.append(f"SSOT extraction count too low for {k}: {counts.get(k, 0)} < {minimum}")

    # 3. Parse every HTML file and verify every local href/src resolves cleanly
    html_files = sorted(out.rglob("*.html"))
    if len(html_files) != 10:
        errors.append(f"Expected 10 HTML pages (5 EN + 5 ZH), found {len(html_files)}")

    for html_path in html_files:
        rel_html = html_path.relative_to(out).as_posix()
        parser = _HTMLAuditParser()
        parser.feed(html_path.read_text(encoding="utf-8"))
        if not parser.has_title:
            errors.append(f"{rel_html}: missing non-empty <title>")
        if not parser.has_h1:
            errors.append(f"{rel_html}: missing <h1>")
        expected_lang = "zh-CN" if rel_html.startswith("zh/") else "en"
        if parser.lang_attr != expected_lang:
            errors.append(f"{rel_html}: expected lang={expected_lang!r}, got {parser.lang_attr!r}")

        for attr, ref in parser.refs:
            low = ref.strip().lower()
            if low.startswith(("javascript:", "data:", "vbscript:")):
                errors.append(f"{rel_html}: unsafe {attr}={ref!r}")
                continue
            if low.startswith(("http://", "https://", "mailto:")) or ref.startswith("#"):
                continue
            clean = ref.split("#", 1)[0].split("?", 1)[0]
            if not clean:
                continue
            target = (html_path.parent / clean).resolve()
            try:
                target.relative_to(out)
            except ValueError:
                errors.append(f"{rel_html}: {attr}={ref!r} escapes portal root")
                continue
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                errors.append(f"{rel_html}: broken local {attr}={ref!r} (missing {target.relative_to(out).as_posix()})")

    if errors:
        raise ValueError("Portal verification failed:\n- " + "\n- ".join(errors))
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build & verify the zero-dependency agent-offload bilingual docs portal.")
    parser.add_argument("--output", "-o", default="", help="Output directory for generated static site (e.g. dist/site)")
    parser.add_argument("--check", action="store_true", help="Verify SSOT extraction, EN/ZH parity, and zero broken links/assets")
    args = parser.parse_args(argv)

    if not args.output and not args.check:
        args.output = str(REPO_ROOT / "dist" / "site")

    try:
        if args.output:
            out_dir = pathlib.Path(args.output)
            meta = build_portal(out_dir, REPO_ROOT)
            if args.check:
                meta = verify_portal(out_dir, REPO_ROOT)
            print(
                f"PORTAL_BUILD_OK version={meta['version']} pages={meta['counts']['pages']} "
                f"scenes={meta['counts']['scenes']} releases={meta['counts']['releases']} out={out_dir}"
            )
        else:
            with tempfile.TemporaryDirectory() as td:
                tmp_out = pathlib.Path(td) / "site"
                build_portal(tmp_out, REPO_ROOT)
                meta = verify_portal(tmp_out, REPO_ROOT)
            print(
                f"PORTAL_CHECK_OK version={meta['version']} pages={meta['counts']['pages']} "
                f"scenes={meta['counts']['scenes']} releases={meta['counts']['releases']}"
            )
        return 0
    except Exception as exc:
        print(f"PORTAL_BUILD_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
