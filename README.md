# agent-offload

[![Test](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml/badge.svg)](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(Python%20stdlib)-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)
[![Release](https://img.shields.io/badge/release-v3.2.0-blue)](https://github.com/JazzuLu/agent-offload/releases)
[![Docs Portal](https://img.shields.io/badge/docs-EN%20%7C%20%E4%B8%AD%E6%96%87-10b981)](https://agentoffload.dev/)
[![Plugin Marketplace](https://img.shields.io/badge/plugins-33%20registered-6366f1)](https://agentoffload.dev/plugins/)

**English** | [简体中文](README.zh-CN.md) | [Docs Portal](https://agentoffload.dev/) | [Plugin Marketplace](https://agentoffload.dev/plugins/)

> **Any Brain × Any Worker: keep one flagship Brain with an unbroken KV cache; offload heavy reads, reviews, scoped edits & Personal Agent research to cheap local CLIs, plugins, or remote peers under deterministic code guardrails.**

`agent-offload` is a **100% Python 3.10+ stdlib zero-dependency** Brain-Hands micro-kernel, CLI, and optional 3-tool MCP server for AI coding agents (**Antigravity**, **Claude Code**, **Codex CLI**, **Cursor**, and any MCP/CLI host). Current version: **v3.2.0**.

- **Micro-Kernel Plugin System & Bilingual Marketplace:** 4 orthogonal extension axes (`connector`, `role`, `host`, `pack`) with **33 registered plugins** (23 toggleable `builtin/*` + 10 official `official/*` in [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins)), Tier-1 declarative roles & multi-role review committees (`--roles`), Tier-2 out-of-process `stdio-rpc` (`env={}` + verify-on-exec `tree_sha256`), official Personal Agent connectors (`grok-bot`, `gemini-app`, `muse`, `websearch`, `magpie-bridge`), linked `needs_input` TTY human-approval `resume`, and a full Plugin Dev Kit (`scaffold` / `validate --conformance` / `doctor`).
- **3-Plane Execution — Local CLIs/ACP + Host-Native Subagents + Remote Peers:** Dispatch to local CLIs (`pi`, `codex`, `claude`, `opencode`, `kimi`, `gemini`, `grok`, `<1s` HTTP `api`, stdlib `acp`, `custom`), compile user-scope host-native cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan` and Layer-2/3 guarded `ao-exec` via `init-host --include-exec`), or share idle CLI quotas across machines via **Bidirectional Remote Peer Offload** (`offload.py serve` + `backend=remote` / `peer:<id>`).
- **4-Channel SLO Engine, Upstream Anomaly Attribution & Conflict-Safe `optimize`:** 14-day decayed Beta posterior scoring, fail-closed virtual `route_groups` with runtime `[FLAGSHIP_LEAK_DETECTED]` enforcement, cold-path 5-class upstream anomaly attribution (`routing_attribution.py`) with anti-flapping gates, and `offload.py optimize` (`notify` / `auto` / `off`) with 3-way conflict-safe rollback & 14-day suppression tombstones.
- **Local / Remote Dual-Mode Web Control Plane (`offload.py ui`):** Zero-dependency dashboard on `http://127.0.0.1:8765` (with single-instance auto-start daemon) plus opt-in `--lan` / `--tls-cert` / `--public-url` remote access with dynamic L1/R0 privilege gating (`403 remote_privilege_locked`), Simple/Expert model routing, Playground A/B, Council Visual Diff, 4-Host Live Status & `init-host` builder, Live Doctor, `Cmd+K` palette, and shareable sanitized SVG ROI cards.
- **Unified 4-Host `PreToolUse` Guardrails & Seamless Auto-Upgrade:** Native hooks for Antigravity, Claude Code, Cursor, and Codex (`scripts/pre_tool_guard.py`, `<20ms` hot path, standalone `offload.py policy`, Windows PowerShell `scripts/install.ps1`, `--hook-profile subagent-only`), plus optional background core + plugin auto-upgrade (`offload.py update --mode auto|notify|off`) and private XDG state storage (`~/.local/state/agent-offload/`, `0700`/`0600`).

Instead of switching models mid-conversation — including switching to a cheaper model at the end of a task for routine wrap-up, or toggling reasoning `effort` mid-thread, both of which invalidate the prefix KV cache — or spinning up heavy `git worktree` factories for a 30–90 second search or diff review, `agent-offload` delegates low-SNR scans, blind plans, adversarial reviews, scoped edit-test loops, and Personal Agent research to isolated workers while keeping your Brain sharp and warm.

---

## Install in 60 Seconds (For AI Agents · For Humans)

### Option A — 🤖 Let Your AI Install It (Recommended)

Copy and paste this single prompt into **Antigravity, Claude Code, Codex, or Cursor**:

```text
Install and configure agent-offload by following https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md — ask me once to confirm cheap worker/fast model bindings and host MCP/hook setup, verify with `offload.py doctor`, and summarize the result.
```

> Full machine-readable runbook (safety rules, flagship protection, backup-before-edit): **[AGENT-INSTALL-PROMPT.md](AGENT-INSTALL-PROMPT.md)**.

### Option B — 👤 Install Manually (Skill Registry, 1 Command, or 3 Steps)

**CLI-First Skill via [skills.sh](https://skills.sh/jazzulu/agent-offload/agent-offload)** (zero MCP schema tax; installs `skills/agent-offload/SKILL.md` for Claude Code, Cursor, Codex, Antigravity, and other Agent Skills hosts — pair with the zero-dep runtime installer below so `<ao>/scripts/offload.py` is available locally):

```bash
npx skills add JazzuLu/agent-offload
```

**Claude Code Plugin Marketplace** (full bundle: Skill + balanced `PreToolUse`/`SubagentStart`/`SubagentStop` hooks + 3-tool MCP server):

```text
/plugin marketplace add JazzuLu/agent-offload
/plugin install agent-offload@jazzulu-agent-offload
```

**Official MCP Registry** (3-tool stdio MCPB bundle verified by SHA-256 on GitHub Releases): search `io.github.JazzuLu/agent-offload` on [`registry.modelcontextprotocol.io`](https://registry.modelcontextprotocol.io/v0/servers?search=agent-offload) (or download `agent-offload-vX.Y.Z.mcpb` from [GitHub Releases](https://github.com/JazzuLu/agent-offload/releases)).

**One-command zero-dep installer** (full local runtime + hooks; defaults to **CLI-First**, pass `--mode mcp` / `-Mode mcp` for optional 3-tool MCP hosts):

```bash
# macOS / Linux / WSL — CLI-First (default · 0 MCP schema tokens):
curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash

# macOS / Linux / WSL — Optional MCP mode (desktop / strict-Bash hosts):
curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --mode mcp
```

```powershell
# Native Windows (PowerShell 5.1+ / 7+) — CLI-First:
irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1 | iex

# Native Windows — Optional MCP mode (or pass -Lang zh):
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1))) -Mode mcp
```

Or run the **3 steps directly**:

```bash
git clone https://github.com/JazzuLu/agent-offload.git ~/.local/share/agent-offload
python3 ~/.local/share/agent-offload/scripts/offload.py setup -i --write --smoke
python3 ~/.local/share/agent-offload/scripts/offload.py show
```

> **Transparent Context-Tax Accounting:**
> - **CLI-First (`Skill + offload.py show`, default):** **< 800 tokens standing** (`rules/AGENTS.md <= 2,200 chars` / ~550 tok, 0 MCP schema tokens). `skills/agent-offload/SKILL.md` (~1.5k–2k tok) loads **only on demand**. Allowlist `python3 ~/.local/share/agent-offload/scripts/offload.py *` in your host shell to avoid per-call prompts, and use `start`/`status`/`result` for long tasks.
> - **Optional MCP mode (`--mode mcp`):** Slim **3-tool** concurrent stdio MCP (`offload`, `offload_batch`, `offload_job`; `<= 3,600 chars` schema, **71.5% smaller** than v1.5) for zero Bash-approval prompts on desktop/sandboxed hosts (~1,350 tokens standing).

Then run `python3 ~/.local/share/agent-offload/scripts/offload.py doctor` to verify health, and open the control plane with `python3 ~/.local/share/agent-offload/scripts/offload.py ui`. See **[Quick Start](#quick-start)** below for `--bind`, Ollama/`custom`, plugins, peers, and manual config.

---

![agent-offload v3.2 micro-kernel architecture](docs/assets/architecture.png)

## Plugin System & Marketplace

`agent-offload` core stays **100% Python 3.10+ stdlib and vendor-agnostic** by acting as an immutable **Micro-Kernel** with 4 orthogonal extension axes (`ao-plugin.json`) and a canonical typed registry (**33 plugins**: 23 `builtin/*` + 10 `official/*`):

| Extension Axis | Kind | Transport | What It Adds |
| --- | --- | --- | --- |
| **Agent Connector** | `connector` | Tier-1 declarative **or** Tier-2 out-of-process `stdio-rpc` | Coding CLIs, official Personal Agents (`grok-bot`, `gemini-app`, `muse`), web search, gateway bridges |
| **Specialist Role** | `role` | **100% Tier-1 declarative** (Markdown + YAML) | Enriched `SceneSpec` reviewers & planners usable via `--role` or multi-role committees (`--roles`) |
| **Host Bridge** | `host` | Core-maintained / Tier-1 declarative | Brain harness integrations (`builtin/host-antigravity`, `claude-code`, `codex`, `cursor`) |
| **Curated Bundle** | `pack` | **100% Tier-1 declarative** | One-click workflow packs & review committees referencing canonical plugin IDs |

### Official Plugins ([`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins))

Browse all 33 plugins with live ratings (zero-ops GitHub Discussions) on the **[Public Plugin Marketplace](https://agentoffload.dev/plugins/)** or manage installed plugins locally in `offload.py ui` → **Plugins**:

| Plugin ID | Kind | Summary |
| --- | --- | --- |
| `official/grok-bot` | `connector` (`personal-agent`) | Async web & X deep research via official xAI Responses API (`web_search` + `x_search`) with `needs_input` resume & citations |
| `official/gemini-app` | `connector` (`personal-agent`) | Async Google Gemini Deep Research via official Interactions API with background polling & `previous_interaction_id` resume |
| `official/muse` | `connector` (`personal-agent`) | Async research & agentic tasks via official Meta Model API (`muse-spark` / `muse-wonder-1.0`) with `needs_input` resume |
| `official/websearch` | `connector` (`gateway-bridge`) | Pure-stdlib multi-provider web search (Tavily, Jina, Serper) with explicit env-key isolation |
| `official/magpie-bridge` | `connector` (`gateway-bridge`) | Bridge local Magpie CLI tools, routing groups & non-secret quota summaries without reading private auth files |
| `official/pack-free-quota-personal-agents` | `pack` (`bundle`) | Curated bundle combining all four official Personal Agent & bridge connectors |
| `official/role-python-core`, `role-security-yagni`, `role-dx-advocate`, `role-deep-research-desk` | `role` (4 specialist roles) | Declarative reviewers & deep-research synthesis roles composable in parallel `--roles` committees |

### Honest Isolation, Linked `needs_input` Resume & Plugin Dev Kit

- **Security Model (No Fake Sandbox Claims):** Core Kernel owns every policy verdict — flagship protection, 3-tier `trust`, outbound secret-exfiltration scanning (`--allow-external`), nonce-framed inbound `handoff_capsule` injection boundaries, and verify-on-exec full-tree `tree_sha256` pinning in `plugins-lock.json`. Tier-2 `stdio-rpc` connectors run as **ephemeral per-turn child subprocesses** with an empty-environment allowlist (`env={}`) and per-plugin circuit breakers — never 24/7 resident daemons, never browser cookie scrapers, and explicitly **not** an OS VM/seccomp sandbox (trust comes from code review + explicit consent + SHA-256 pinning + env isolation).
- **Linked `needs_input` Resume (Zero Copy-Paste):** When a Personal Agent hits an auth, approval, or clarification checkpoint, the job exits cleanly in `needs_input` with a single-use `checkpoint_token`. Run `offload.py resume <job_id> --confirmed` (TTY-only human approval gate `[HUMAN_APPROVAL_REQUIRED]` for `approval`/`auth_login`/`captcha`; MCP restricted to `clarification`) to spawn a linked child job continuing the remote thread.
- **Build & Register Your Own Plugin:** Community plugins live in **your own GitHub repo** (no need to PR into `agent-offload-plugins`). Scaffold, test against the offline + live canary-secret Conformance Suite, and optionally register in `registry/plugins/community/`:

```bash
# Discover, toggle, install & diagnose plugins
python3 scripts/offload.py plugin list
python3 scripts/offload.py plugin search grok
python3 scripts/offload.py plugin add official/grok-bot
python3 scripts/offload.py plugin doctor

# Run a multi-role review committee (shared max_rounds=2 cap)
python3 scripts/offload.py run -s review-diff --roles builtin/code-reviewer,official/role-python-core -p "Review git diff main...HEAD"

# Author & validate a community plugin offline + live RPC conformance
python3 scripts/offload.py plugin scaffold connector my-research-bot
python3 scripts/offload.py plugin validate ./my-research-bot --conformance
```

---

## Local Audit & Savings Dashboard — Dual-Mode Control Plane (`offload.py ui`)

![agent-offload v3.2 local and remote web control plane](docs/assets/dashboard.png)

- **Zero-Dep Loopback Default + Opt-In Remote Dual-Mode:** Launches on `http://127.0.0.1:8765` (with single-instance auto-start daemon `offload.py ui [start|stop|status|on|off|rotate-key]`, `--host`, `--port`, `--no-open`, Dark/Light themes, `中文 / EN` toggle, and grouped left-sidebar app shell). Opt into `--lan`, `--tls-cert`/`--tls-key`, or `--public-url` + `--trust-proxy` for mobile/remote access with high-entropy auth, stateless HMAC cookies, CSRF, `/64` rate limiting, and fail-closed **Tier L1/R0 privilege gating** (`403 remote_privilege_locked` on local mutations + recursive remote path/secret redaction).
- **Models, 4-Channel SLO Diagnostics & Conflict-Safe Optimization:** Defaults to 3 plain-language intent cards in **Simple Mode** and opens full `role_pool`, `route_groups`, Scene Pins, 4-Channel SLO table, 5-class **Upstream Anomaly Attribution** pills, inline 👍/👎 empirical scoring, and **Optimize History + 3-Way Conflict Resolution** in **Expert Mode**.
- **Built-In Workbench & Ecosystem Tools:** Read-only isolated **Playground A/B**, **Council Visual Diff** side-by-side comparison, **4-Host Live Status & `init-host` CLI Builder**, **Live Doctor**, **Plugins Center** with Billing/Trust chips & ratings, **Storage Hygiene** + sanitized config export/restore, **`Cmd+K` / `Ctrl+K`** command palette, and one-click **Shareable Sanitized `1200×630` SVG ROI Cards**.

---

## Bidirectional Remote Peer Offload (`offload.py serve` & `peer:<id>`)

Share idle CLI subscriptions or fast local machines across your own LAN / tailnet **without ever exporting API keys or login sessions**:

- **Provider (`offload.py serve`):** Opt-in HTTP/TLS peer server (`--host`, `--port 8766`, `--lan`, `--tls-cert`/`--tls-key`, `--allow-scene`, `--max-daily-runs`, `--max-rpm`) with SHA-256 constant-time peer auth, rate limiting, `X-AO-Peer-Hop` anti-loop enforcement, flagship hard-block, env scrubbing, and atomic pre-flight `peer_quota.json` caps. Defaults to **L1 stateless read-only** scenes; opt-in `--allow-l2-patch` enables scoped unified-diff patches strictly on sandboxed backends.
- **Consumer (`backend=remote` / `peer:<id>`):** Env-only `token_env`, TLS leaf SHA-256 pinning, post-connect `getpeername()` DNS-rebinding SSRF guard, response secret redaction, first-class `role_pool` / `routing_scores` outage fallback, and live Peer probe cards in `offload.py ui`.

---

## The Story Behind `agent-offload`

`agent-offload` started from two observations:

1. **Token & KV-cache economics:** Using a flagship model directly for 100k-token file searches, web sweeps, or repetitive edit-test loops burns quota fast — and switching models (or reasoning `effort`) mid-thread breaks prefix KV caches.
2. **The Personal Agent pattern (without installing another monolithic "X-Bot" app):** Personal Agents feel effortless because your main thread stays a pure **Brain** while background hands absorb raw noise. Instead of forcing you into yet another standalone app with lock-in, `agent-offload` drops a zero-dependency Brain-Hands micro-kernel onto **any coding harness you already use** — and through its v2+ Plugin System, pulls your existing official Personal Agent quotas (Grok, Gemini Deep Research, Muse, Web Search) straight into that same Brain session with zero cross-window copy-paste.

*(Honest boundary: `agent-offload` owns active-session Brain-Hands delegation, context isolation, plugin RPC turns, and deterministic safety rails. Always-on 24/7 chat daemons, cron heartbeats, and IM bridges remain outside scope — see `ROADMAP.md` Anti-Roadmap.)*

---

## Any Brain × Any Worker (Supported Matrix)

The micro-kernel, CLI, and MCP server are completely decoupled on both ends — mix vendors, harnesses, billing pools, official plugins, and LAN peers freely while keeping your Brain pinned to one model and its KV cache warm.

### Supported Brains (Hosts)

| Brain / Host | MCP + CLI | PreToolUse Guard Hook & Native Subagents | Status |
| --- | :---: | :---: | --- |
| **Antigravity** | ✅ | ✅ Native (`hooks/antigravity.json`, `init-host antigravity`) | Live |
| **Claude Code** | ✅ | ✅ Native (`hooks/claude-code.json`, `init-host claude-code` + opt-in `--include-exec`) | Live |
| **Codex CLI** | ✅ | ✅ Normalized `apply_patch`/`Bash`/`spawn_agent` (`init-host codex` + opt-in `--include-exec`) | Live |
| **Cursor** | ✅ | ✅ Native (`hooks/cursor.json`, `init-host cursor`; `--hook-profile subagent-only` for read-only, or `--hook-profile full --include-exec` for `ao-exec`) | Live |
| **Windsurf / Cline / Roo Code / OpenCode / CI** | ✅ | — (CLI `--json` + optional 3-tool MCP) | Live |

### Supported Workers (Backends & Plugins)

| Worker / Execution Plane | Status | Read-Only Guard Tier | Model Discovery | Notes |
| --- | :---: | --- | --- | --- |
| **`codex`** | ✅ Live | **OS Sandbox** (`--sandbox read-only`) + post-run git audit | Manual (`--bind codex=<model>`) | Strongest pre-execution OS isolation; no session resume |
| **`pi`** | ✅ Live | **Runtime Hook** (`pi_guard_ext.ts`) + post-run git audit | ✅ `pi --list-models` | Recommended: lowest cold-start (~7k tok) + path/bash/`exec` write-scope & credential guard |
| **`claude`** | ✅ Live | **CLI Plan Mode** (`--permission-mode plan`) + post-run git audit | Manual (`--bind claude=haiku`) | Native `--resume` |
| **`api`** (Direct HTTP cheap models) | ✅ Live | **Tool-less API** (no shell/FS tools) | Provider models | Zero-dep `urllib` (`<1s` for `fast`/pure-text); blocked on tool scenes (`[API_REQUIRES_TOOLS]`) |
| **`acp`** (Universal Agent Client Protocol) | ✅ Live | **Layer-2 Permission Intercept** + post-run audit | Declarative `agents.json` | Stdlib JSON-RPC stdio adapter (`scripts/acp_client.py`) with fail-closed cheap-model gate |
| **`opencode`** | ✅ Live | **Post-Run Audit** (`git porcelain` + SHA-256) | ✅ `opencode models` | Multi-provider JSON (~50k tok cold-start); detects mutations after exit |
| **`kimi` / `gemini` / `grok` CLIs** | ✅ Live | **Post-Run Audit** (non-yolo read flags + git/SHA-256) | Manual / CLI flags | Headless cheap CLI wrappers (`config_error` fast-fail, `grok` warm cache) |
| **`custom`** (Ollama / aider / any CLI) | ✅ Live | **Post-Run Audit** (depends on wrapped CLI) | User template | Via `OFFLOAD_CUSTOM_CMD` (exempt from bare-default block; CLI-only config) |
| **`remote` (`peer:<id>`)** | ✅ Live (v3.2) | **Remote L1 / Sandboxed L2** + TLS pin & SSRF guard | Configured peers | Dispatches to `offload.py serve` on another machine without exporting credentials |
| **`plugin:<id>`** (Official & Community) | ✅ Live (v2.1+) | **Kernel Exfil + `env={}` + `tree_sha256`** | `plugin list/search` | Tier-2 `stdio-rpc` Personal Agents (`official/grok-bot`, `gemini-app`, `muse`, `websearch`, `magpie-bridge`) |

See **[ROADMAP.md](ROADMAP.md)** for the full milestone plan (shipped: `v1.3`–`v3.2.0`) and explicit Anti-Roadmap non-goals.

---

## How `agent-offload` Compares

A candid comparison against real-world multi-agent tools (verified against repo docs & issues):

| Project | Brain / Host | Worker / Backend | Mechanical Read-Only Guard | Blocks Unbound Flagship Defaults & Caps Rounds | Runtime Deps |
| --- | --- | --- | --- | --- | --- |
| **`agent-offload`** | **Any MCP / CLI host** (Antigravity, Claude Code, Codex, Cursor, etc.) | **Local CLIs, ACP, HTTP API, Tier-2 Plugins & Remote Peers** | **Tiered** — OS sandbox (`codex`), runtime hook (`pi`), CLI plan (`claude`), Layer-2 ACP/native `ao-exec`, tool-less (`api`), plus post-run `git porcelain` & SHA-256 audit | **Yes** — refuses unbound CLI defaults + persisted `rounds.json` (`max_rounds=2`) + `config_error` fast-fail + upstream anomaly anti-flapping | **Zero** (Python 3.10+ stdlib + optional Node TS guard) |
| [`pal-mcp-server`](https://github.com/BeehiveInnovations/pal-mcp-server) *(ex `zen-mcp-server`)* | Multi-host MCP | Provider APIs (50+ models) + `clink` CLI bridge | **No** — `clink` runs external CLIs with permissive write flags ([issue #389](https://github.com/BeehiveInnovations/pal-mcp-server/issues/389)) | **No** — step counts are Brain-self-reported, no hard round cap or unbound-default gate | Python 3.10+, `uvx`, pydantic |
| [`oh-my-openagent`](https://github.com/code-yeongyu/oh-my-openagent) *(pkg `oh-my-opencode`)* | Multi-harness (OpenCode, Codex, standalone) | Host-managed agent roles & cheap-model routing | Host-scoped lifecycle hooks (not across arbitrary external CLIs) | No cross-CLI bare-default block or persisted round counter | Node/Bun + bundled MCPs |
| [`oh-my-claudecode`](https://github.com/Yeachan-Heo/oh-my-claudecode) | Claude Code plugin | Claude models & tmux worker pipelines | Partial — opt-in PreToolUse hooks (session / 5h limit guards) | No persisted `max_rounds` counter across prompts | Node/npm plugin |
| [`claude-code-router`](https://github.com/musistudio/claude-code-router) | Multi-client API proxy | Local Anthropic-spec gateway → external APIs | No (pure HTTP request routing, not an isolated runner) | Routes by rule; no sandbox or loop cap | Node, PM2/Docker |
| [`vibe-kanban`](https://github.com/BloopAI/vibe-kanban) \* / [`claude-squad`](https://github.com/smtg-ai/claude-squad) / [`agent-deck`](https://github.com/asheshgoplani/agent-deck) | Standalone UI / tmux TUI | Parallel CLIs in `git worktree` / tmux panes (multi-hour tasks) | Worktree isolation (heavy cold-start) | No unbound-flagship block or review round cap | Rust/TS (`npx`) or Go + tmux |
| **Built-in Subagents** *(Claude Code `Agent`, OpenCode subagents)* | Native to host | Same host / billing pool | OpenCode: yes (`permissions: deny`); Claude Code: permission rules | No cross-CLI heterogeneity, plugins, peers, or persisted `max_rounds` | Ships with host |

<sub>\* Vibe Kanban's company announced shutdown on 2026-04-10 and the repository continues as community-maintained OSS.</sub>

### Where `agent-offload` wins vs. when to pick another tool

- **Pick `agent-offload`** when you want **30–90 second, zero-dependency, cross-CLI / Plugin / Peer offloads** with **code-enforced guardrails** — blocking unbound flagship defaults, catching read-only & scoped-write mutations, capping review loops in `rounds.json`, attributing upstream gateway outages without flapping, and reusing official Personal Agent quotas cleanly.
- **Pick `pal-mcp-server`** when you want **N-model blinded consensus debates** over direct LLM APIs without spawning local coding CLIs.
- **Pick `vibe-kanban` / `claude-squad` / `agent-deck`** when you want **multi-hour parallel feature branches** in isolated `git worktree`s with a dedicated human review UI.
- **Stick to built-in subagents** when you stay inside **one vendor & one billing pool** and need zero extra setup.
- **Explicit Non-Goal (No Consumer Web-Chat Proxies):** `agent-offload` deliberately does **not** drive consumer web-chat UIs or scrape browser cookies — those carry account-suspension risk and break zero-dependency ergonomics. Official connectors strictly use official APIs, CLIs, ACP, or user-authorized local bridges.

---

## Battle-Tested Multi-Model Recipes & KV-Cache Caveats

> **Empirical Prefix KV-Cache Caveat (wrap-up model switching & `effort` switching):** Switching to a cheaper model inside the same conversation for simple wrap-up chores — or switching reasoning/`effort` tiers mid-session on the **same** flagship model — invalidates the prefix KV cache and forces full-context recomputation. Keep Brain pinned to one flagship model **and** reasoning tier, and offload chores, scans, reviews, and Personal Agent research via `agent-offload`.

1. **Recipe A — Flagship Author + Heterogeneous Multi-Role Review (Complex Features):**
   - Keep Brain for architecture, subtle concurrency/security logic, and core implementation.
   - Before merging, run `offload.py run -s review-diff --council` or `--roles official/role-security-yagni,official/role-python-core` under the shared `max_rounds=2` cap, inspect consensus vs. divergence in **Council Visual Diff**, and adjudicate in Brain.
2. **Recipe B — Cheap-First + Structured Escalation (Refactors & Grunt Work):**
   - Delegate multi-file reads (`research`) or mechanical edits + verification (`exec --files ... --verify-cmd ...` or opt-in native `ao-exec`) with **goal, constraints, and target file paths** (never a 200-line pseudocode essay).
   - If the worker stalls or hits ambiguity, `agent-offload` escalates cleanly (`[NEEDS_BRAIN_DECISION]`, `[STALL_DETECTED: ESCALATE_TO_BRAIN]`, `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`).
3. **Recipe C — Async Personal Agent Research → Brain Synthesis (Writing & Deep Research):**
   - Dispatch `offload.py start -b plugin:official/grok-bot -s research --allow-external -p "..."` (or `gemini-app` / `muse`). If `needs_input` triggers, confirm via `offload.py resume <job_id> --confirmed`, then consume the nonce-framed `handoff_capsule` directly in Brain.

---

## Measured Cold-Start & Dogfooding Benchmarks

Real measurements from dogfooding `agent-offload` (reproducible via `benchmarks/cache_bench.py`):

| Workload | Backend / Setting | Result |
| --- | --- | --- |
| **Native-harness warm A/B** | `grok` (`grok-4.7-build-fast:low`, 3-run `research`) | **67.0% → 93.2% overall / 96.5% warm KV hit**, **-79.8%** uncached input/run, **-64.5%** p90 latency (`15.0s`), **-40.1%** cost, **0%** timeout |
| **Multi-provider warm A/B** | `pi` (fast pool, `research` & Round-2 `review-diff`) | **55.0% → 83.8%** (`87.6%` warm follow-ups, **91%** on Round-2 `review-diff`), p50 **9.76s**, **0%** timeout |
| Minimal file read (`plugin.json`, 6 lines) | `pi` vs `opencode` | **`pi`: 4.4s / 6.9k tok** vs `opencode`: 14.0s / 51.1k tok (**7.4× lower cold-start context tax**) |
| 3-way parallel research + code audit | `offload.py batch` (`pi`, `medium`) | **1m42s wall clock** (3/3 succeeded, ~2.2× speedup vs serial, **73% KV cache hit**) |
| Adversarial self-review (`review-diff`) | `offload.py run -s review-diff` (`pi`, `medium`) | **66.6s**, **88% KV cache hit** (237.6k cached read), caught **3 real bugs** |
| Unconfigured CLI fast-fail | `kimi` without `/login` | **0.7s** `[CONFIG_ERROR]` fast-fail (skips circuit breaker, suggests `--backend pi`) |
| Connectivity smoke test | `setup --write --smoke` (`pi`, `fast`) | **1.1s–2.9s** `OK` |

---

## Mechanical Guardrails & Cost Governance

![agent-offload v3.2 guardrails in action](docs/assets/guardrails-demo.png)

1. **First-Run `setup` Scanner & Bare-Default Flagship Block:** Parallel CLI/model scan separates cheap candidates from flagships, handles single-CLI/Ollama setups, refuses unbound CLI defaults unless bound via `setup`/env or `--allow-default-model`, and enforces segment-boundary `forbidden_models` + runtime `[FLAGSHIP_LEAK_DETECTED]` on virtual `route_groups`.
2. **6-Tier Read-Only & Opt-In Native `ao-exec` Scoped Write:** Combines OS sandbox (`codex`), runtime hook (`pi_guard_ext.ts`), CLI plan mode (`claude`), Layer-2 ACP & `PreToolUse` path/shell gates (`ao-exec` `Owned files:` allowlist blocking `.git/`, symlinks, wildcards, parallel overlaps), tool-less `api`, and universal pre/post `git status --porcelain` + SHA-256 snapshot diff (`[READ_ONLY_VIOLATION]` / `[SCOPED_WRITE_VIOLATION]`).
3. **Plugin Zero-Trust & `needs_input` Human Approval Gate:** Full-tree `tree_sha256` verify-on-exec (`plugins-lock.json`), empty-env (`env={}`) Tier-2 `stdio-rpc` spawn, outbound secret-exfiltration scanning (`--allow-external`), nonce `handoff_capsule` wrapping, and fail-closed TTY-only human approval (`[HUMAN_APPROVAL_REQUIRED]`) for `approval`/`auth_login`/`captcha` resume.
4. **Code-Enforced `max_rounds=2` & In-Run Stall Guard:** Persisted `rounds.json` caps review loops regardless of prompt rewording (`[MAX_ROUNDS_EXCEEDED]`), while stall/repeat-failure detection escalates stuck loops (`[STALL_DETECTED: ESCALATE_TO_BRAIN]`).
5. **Non-Retryable `config_error` Fast-Fail & Upstream Anomaly Anti-Flapping:** Auth/login/model errors fail in `<1s` without poisoning the 30-minute circuit breaker; cold-path 5-class anomaly attribution holds back swaps on transient gateway outages or shared `quota_pool` throttling instead of flapping across healthy models.
6. **Conflict-Safe Auto-Optimization & Remote Privilege Gating:** `offload.py optimize` locks `config.json.lock`, writes append-only `optimization_history.jsonl`, blocks silent `free/subscription → api` billing escalation, supports surgical 3-way conflict rollback, and locks all Tier L1 local mutations remotely (`403 remote_privilege_locked`) when `ui --lan` / `--public-url` is enabled.
7. **Cross-CLI Budget Ledger, 3-Tier Scene Trust & Unified 4-Host Hooks:** Atomic `budget.json` daily/session caps (`[BUDGET_EXCEEDED]`), `trust: read | scoped-write | external` (`[TRUST_VIOLATION]`), SHA-256 zero-trust `trust-repo`, and `<20ms` AST-guarded `pre_tool_guard.py` across Antigravity, Claude Code, Cursor, and Codex.

---

## Quick Start

### 1. Clone anywhere & run `setup`

```bash
git clone https://github.com/JazzuLu/agent-offload.git
cd agent-offload

# Choice-first numbered wizard (scans installed CLIs, binds cheap role pools, smoke-tests)
python3 scripts/offload.py setup -i --write --smoke

# Non-listable CLIs (Claude Code / Codex): bind a cheap alias directly
python3 scripts/offload.py setup --bind claude=haiku --write --smoke
python3 scripts/offload.py setup --bind codex=gpt-5-mini --write

# Compile host-native cheap subagents (add --include-exec for scoped-write ao-exec)
python3 scripts/offload.py init-host cursor --mode native
python3 scripts/offload.py init-host claude-code --mode hybrid --include-exec

# Full environment self-check (Python, PATH/nvm, backends, hooks, anomalies, MCP boot)
python3 scripts/offload.py doctor
```

`setup --interactive` binds a `role_pool` (`worker`, `fast`, optional `review_pool`) using outage-only `primary -> backup` fallback strictly on `429` / `5xx` / quota / missing CLI for read scenes — never on write scenes, timeouts, or flagship upgrades. For local Ollama/aider setups without a supported CLI, set `export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"`.

![agent-offload setup and smoke test](docs/assets/setup-smoke.png)

### 2. Manual config alternative (`~/.config/agent-offload/config.json`)

Kept strictly outside git (override path via `AGENT_OFFLOAD_CONFIG`):

```json
{
  "default_backend": "pi",
  "forbidden_models": ["my-proxy/flagship-tier"],
  "backends": {
    "pi": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "google/gemini-2.5-flash"
    },
    "codex": {
      "worker_model": "gpt-5-mini",
      "fast_model": "gpt-5-mini"
    },
    "claude": {
      "worker_model": "haiku",
      "fast_model": "haiku"
    }
  }
}
```

Key environment overrides: `OFFLOAD_BACKEND`, `OFFLOAD_WORKER_MODEL`, `OFFLOAD_FAST_MODEL`, `OFFLOAD_CUSTOM_CMD`, `OFFLOAD_FORBIDDEN_MODELS`, `AGENT_OFFLOAD_CONFIG`, `AGENT_OFFLOAD_STATE_ROOT`, `AGENT_OFFLOAD_LANG`, `AGENT_OFFLOAD_AUTO_UPDATE`.

### 3. Everyday CLI commands (Scenes, Plugins, Optimize, Control Plane & Peers)

```bash
# Fast read-only codebase research & heterogeneous council review (max_rounds=2)
python3 scripts/offload.py run -s research --thinking medium --cwd /path/to/repo -p "Map auth token validation"
python3 scripts/offload.py run -s review-diff --council -p "Review git diff HEAD~1"

# Multi-role plugin review committee & Personal Agent async research + resume
python3 scripts/offload.py plugin add official/grok-bot
python3 scripts/offload.py start -b plugin:official/grok-bot -s research --allow-external -p "Compare MCP 2026 spec updates" --json
python3 scripts/offload.py status <job_id> --json
python3 scripts/offload.py resume <job_id> --confirmed
python3 scripts/offload.py result <job_id> --json

# Scoped write in isolated git worktree + independent verification + stage handoff
python3 scripts/offload.py run -s exec --worktree --verify-cmd "python3 -m unittest -q" --files scripts/app.py -p "Fix edge case"
python3 scripts/offload.py run -s exec --handoff-from <job_id> --files scripts/app.py -p "Apply researched fix"

# Web Control Plane (loopback http://127.0.0.1:8765 default; opt-in --lan / --port / --host / --tls-cert)
python3 scripts/offload.py ui
python3 scripts/offload.py ui --lan --tls-cert cert.pem --tls-key key.pem --port 8765

# Cold-path SLO diagnostics, conflict-safe optimization, budget, stats & auto-upgrade policy
python3 scripts/offload.py optimize --plan
python3 scripts/offload.py stats --7d --breakdown
python3 scripts/offload.py budget
python3 scripts/offload.py update --mode auto --plugins-auto

# Bidirectional remote peer offload (server on Machine A, client on Machine B)
python3 scripts/offload.py serve --lan --tls-cert peer.pem --tls-key peer.key --port 8766 --allow-scene research,review-diff,fast
python3 scripts/offload.py run -b peer:peer-lab -s research -p "Summarize repo architecture"
```

> **Tip for zsh/bash users:** Wrap prompts containing backticks or `$` in a single-quoted heredoc (`PROMPT=$(cat <<'EOF' ... EOF)`) before passing `-p "$PROMPT"`.

### 4. Register as an MCP Server or Host Plugin

> **CLI-First default (0 idle MCP processes, 0 MCP schema tax):** Linking or copying the repository root into `~/.gemini/config/plugins/agent-offload` activates `rules/AGENTS.md`, `skills/agent-offload/SKILL.md`, and `hooks.json` (`pre_tool_guard.py`) **without** auto-spawning `scripts/mcp_server.py`. Opt into MCP via `setup` snippets, `install.sh --mode mcp` / `install.ps1 -Mode mcp`, [`docs/templates/mcp_config.json`](docs/templates/mcp_config.json), Official MCP Registry `.mcpb`, or Claude Code Marketplace (`.claude-plugin/plugin.json`).

`python3 scripts/offload.py setup` prints ready-to-paste snippets with your exact local absolute path for **Antigravity** (`~/.gemini/config/mcp_config.json`), **Claude Code** (`claude mcp add` + `~/.claude/settings.json`), **Codex** (`~/.codex/config.toml`), and **Cursor** (`~/.cursor/mcp.json` + `~/.cursor/hooks.json`).

Exposed MCP tools (3 · **concurrent threaded stdio**, `< 3,600` chars):
- **`offload`**: single-task dispatch covering `run`, `scene="fast"`, `council`, `worktree`, `verify_cmd`, `resume_from_job`, and non-blocking `async=true` (`<50ms`, exempt from the 165s sync cap).
- **`offload_batch`**: 1–6 parallel tasks with overlap hard-blocks, per-task scoped-write diff checks, and wave timeout clamping.
- **`offload_job`**: compact async job controller (`action: "status" | "result" | "cancel"`, `job_id?`) tracking 6 states (`working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`).

> **BREAKING (v1.6.0, MCP only; CLI unchanged):** Legacy 9 MCP tool names (`offload_discover`, `offload_setup`, `offload_run`, `offload_fast`, `offload_start`, `offload_status`, `offload_result`, `offload_cancel`) were removed and replaced by `offload`, `offload_batch`, and `offload_job`.

---

## Built-in Markdown Scenes

Drop a `.md` file into `~/.config/agent-offload/scenes/` (user-wide), pin trusted repo scenes in `<repo>/.agent-offload/scenes/` via `offload.py trust-repo <repo>` (SHA-256 zero-trust), or install specialist `role` plugins via `offload.py plugin add`:

| Scene | Access | Trust | Tier | Default Thinking | Hard Limits | Best For |
| --- | --- | --- | --- | --- | --- | --- |
| `research` | `read` | `read` | `worker` | `medium` | `max_turns=10` | Multi-file exploration, codebase mapping, web research (`[VERIFIED]`/`[INFERRED]`) |
| `exec` | `write` | `scoped-write` | `worker` | `high` | `max_turns=16` | Scoped edits, refactors, targeted test-fix loops (optional `--worktree` + `--verify-cmd`) |
| `fast` | `read` | `read` | `fast` | `low` | `max_turns=6` | Summaries, extraction, log filtering, formatting (`<1s` via HTTP `api`) |
| `independent-plan` | `read` | `read` | `worker` | `high` | `max_turns=10` | Blind architecture / PM second opinions + `Implicit Decisions` before coding |
| `check-plan` | `read` | `read` | `worker` | `medium` | `max_turns=10`, **`max_rounds=2`** | Pre-code plan fact-check against actual repo code (`=== ROUND 2 ===`) |
| `review-diff` | `read` | `read` | `worker` | `medium` | `max_turns=10`, **`max_rounds=2`** | De-empowered adversarial diff & PR review (`--council` / `--roles`) |
| `ux-ui-review` | `read` | `read` | `worker` | `high` | `max_turns=10`, **`max_rounds=2`** | Dedicated UX & UI product critic (journeys, hierarchy, EN/ZH parity, a11y) |
| `fact-check` | `read` | `external` | `worker` | `medium` | `max_turns=10` | Per-claim verification with source citations |

---

## Troubleshooting (Linux / `nvm` / Windows / Non-Git)

- **Node-based CLIs (`pi`, `claude`, `codex`) fail with `env: 'node': No such file or directory` over SSH / MCP:** Non-interactive shells on Linux don't source `~/.bashrc`. Add your `nvm` bin dir to `PATH` or symlink `node` and your CLIs into `/usr/local/bin` or `~/.local/bin`.
- **Worker times out `mid-thinking` on a huge edit brief:** Split into smaller single-file briefs, list exact `--files`, or lower `--thinking medium`.
- **Non-git workspaces:** `agent-offload` falls back to `os.walk` + SHA-256 snapshotting to catch read-only and scoped-write mutations even outside git repos (only emitting `[READ_ONLY_UNVERIFIED]` if snapshot collection fails).
- **Windows:** Natively supported (`scripts/install.ps1`, `msvcrt` locking, `PipeStreamPump`, Win32 process lifecycle, `.cmd`/`.bat` prompt spill, `%APPDATA%\npm` & `nvm-windows` discovery) as well as **WSL**. Config/state live under `%USERPROFILE%\.config\agent-offload\` and `%USERPROFILE%\.local\state\agent-offload\`.
- **Low-latency Windows / corporate AV hooks (`--hook-profile subagent-only`):** Run `offload.py init-host cursor --hook-profile subagent-only` (preview with `--dry-run`) to eliminate per-`Read`/`Edit`/`Shell` Python spawns while keeping full subagent governance.
- **Remote plugin installs behind Clash/Surge/Mihomo Fake-IP TUN:** Supported natively (RFC 2544 `198.18.0.0/15` DNS resolution allowed while literal private/loopback/metadata IPs and wildcard reflection domains remain blocked).

---

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Community

Discussions, feedback, plugin ideas, and ratings are welcome on [GitHub Discussions](https://github.com/JazzuLu/agent-offload/discussions), [LINUX DO](https://linux.do/), and [GitHub Issues](https://github.com/JazzuLu/agent-offload/issues).

## License

MIT
