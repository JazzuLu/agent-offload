# agent-offload

[![Test](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml/badge.svg)](https://github.com/JazzuLu/agent-offload/actions/workflows/test.yml)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(Python%20stdlib)-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)
[![Release](https://img.shields.io/badge/release-v2.12.2-blue)](https://github.com/JazzuLu/agent-offload/releases)
[![Docs Portal](https://img.shields.io/badge/docs-EN%20%7C%20%E4%B8%AD%E6%96%87-10b981)](https://agentoffload.dev/)

**English** | [简体中文](README.zh-CN.md) | [Docs Portal](https://agentoffload.dev/)

> **Any Brain × Any Worker: keep one flagship Brain with an unbroken KV cache; offload heavy reads, reviews & scoped edits to any cheap local agent CLI with mechanical guardrails.**

`agent-offload` is a **zero-dependency** MCP server and CLI for AI coding agents (Antigravity, Claude Code, Codex, Cursor, and any MCP client), with unified multi-host `PreToolUse` hooks, empirical routing intelligence, and a local audit dashboard. Current version: **v2.12.2**.

- **Routing Intelligence, Empirical Beta Scoring & Virtual `route_groups` (v1.11):** Formal 2×2 Brain-Worker routing matrix + cross-platform shell-exploration & edit-drift guards, 14-day decayed Beta posterior scoring (`scripts/routing_scores.py`, immune to fixed-delta inflation), fail-closed top-level `route_groups` with runtime `[FLAGSHIP_LEAK_DETECTED]` enforcement, two-class Fallback (availability cooldowns + optional same-tier quality demotion), readable EN/ZH `⚡ AO:` v2 receipts, and cold-path `inventory` / CAS+TTY-gated `tune`.
- **Subscription Quota UX, Stall Guard & Attribution Funnel (v1.10):** In-run stall & repeat-failure loop escalation (`[STALL_DETECTED: ESCALATE_TO_BRAIN]`), `subscription` / `free` / `api` billing modes for Brain & workers, per-scene & task-chain attribution funnel (`stats --breakdown` + Web UI SVG), `--scene-model` & `--hook-profile subagent-only`, and safe one-click `offload.py uninstall`.
- **Dual-Core Offload — External CLIs/ACP + Host-Native Cheap Subagents:** Dispatch to local CLIs (`pi`, `opencode`, `kimi`, `claude`, `codex`, `gemini`, HTTP **`api`**, stdlib **`acp`**) OR run `offload.py init-host <cursor|claude-code|codex|antigravity> --mode native` to compile user-scope read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`) with zero extra API keys, SHA-256 anti-shadowing (`[UNTRUSTED_NATIVE_AGENT]`), fail-closed `max_rounds=2` (`[MAX_ROUNDS_EXCEEDED]`), and honest unmetered native telemetry.
- **Unified 4-Host `PreToolUse` hooks & standalone guard policy:** `hooks/antigravity.json`, `hooks/claude-code.json`, `hooks/cursor.json`, and Codex `apply_patch` / `Bash` / `spawn_agent` normalization in `scripts/pre_tool_guard.py` (with Tier-0/1/2 subagent recursion isolation, native Windows PowerShell installer `scripts/install.ps1`, standalone `offload.py policy`, and `[ALLOW_FRONTIER_SUBAGENT]`).
- **Local web dashboard (`offload.py ui`):** zero-dependency loopback viewer with Subscription Quota KPIs, Scene Attribution Funnel SVG, Task Chains, right-side Detail Drawer, Dark/Light themes, `中文 / EN` toggle, URL-synced filters, async job board, audit traces, and guardrails.
- **Private State Storage:** Logs, trace cards, circuit breaker, round counters, routing scores, budget ledger, and session indexes default to `$XDG_STATE_HOME/agent-offload` (`~/.local/state/agent-offload/`, mode `0700`/`0600`) instead of shared `/tmp`.

Instead of switching models mid-conversation — including switching to a cheaper model at the end of a task just to handle routine wrap-up or minor edits, which still invalidates the entire prefix KV cache — or spinning up heavy `git worktree` factories for a 30–90 second search or diff review, `agent-offload` dispatches high-token reads, independent plans, adversarial diff reviews, routine wrap-up tasks, and scoped edit-test loops to **whichever cheap local agent CLIs you already have installed** (`pi`, `opencode`, `kimi`, `claude`, `codex`, `gemini`, a zero-cold-start HTTP `api` backend, or any custom/ACP command) in an isolated child process.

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

**Claude Code Plugin Marketplace** (full plugin bundle: Skill + balanced `PreToolUse`/`SubagentStart`/`SubagentStop` hooks + 3-tool MCP server):

```text
/plugin marketplace add JazzuLu/agent-offload
/plugin install agent-offload@jazzulu-agent-offload
```

**Official MCP Registry** (3-tool stdio MCPB bundle verified by SHA-256 on GitHub Releases): search `io.github.JazzuLu/agent-offload` on [`registry.modelcontextprotocol.io`](https://registry.modelcontextprotocol.io/v0/servers?search=agent-offload) (or download `agent-offload-vX.Y.Z.mcpb` directly from [GitHub Releases](https://github.com/JazzuLu/agent-offload/releases)).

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
> - **CLI-First (`Skill + offload.py show`, default):** **< 800 tokens standing** (`rules/AGENTS.md <= 2,200 chars` / ~550 tok, 0 MCP schema tokens). `skills/agent-offload/SKILL.md` (~1.5k–2k tok) loads **only on demand** when needed. Allowlist `python3 ~/.local/share/agent-offload/scripts/offload.py *` in your host shell to avoid per-call prompts, and use `start`/`status`/`result` for tasks exceeding host shell timeouts.
> - **Optional MCP mode (`--mode mcp`):** Slim **3-tool** concurrent stdio MCP (`offload`, `offload_batch`, `offload_job`; `3,215 chars` / ~800 tok schema, **71.5% smaller** than v1.5) in exchange for zero Bash-approval prompts on desktop/sandboxed hosts (~1,350 tokens total standing).

Then run `python3 ~/.local/share/agent-offload/scripts/offload.py doctor` to verify health, and optionally open the dashboard with `python3 ~/.local/share/agent-offload/scripts/offload.py ui`. See **[Quick Start](#quick-start)** below for `--bind`, Ollama/`custom`, and manual JSON config.

---

![agent-offload v1.4 architecture](docs/assets/architecture.png)

## Local Audit & Savings Dashboard (`offload.py ui`)

![agent-offload local web dashboard](docs/assets/dashboard.png)

- **Zero-dep `http://127.0.0.1:8765` viewer:** on-demand stdlib HTTP server (`--host 127.0.0.1` / `localhost` / `::1`, `--port 8765`, `--no-open`), loopback-only, Dark/Light theme toggle, `中文 / EN` live switcher, and `tabular-nums` alignment.
- **Savings/Budget + 6-State Async Job Board:** ROI and budget strip next to a live board (`working`, `needs_input`, `completed`, `failed`, `interrupted`, `stopped`) with cancel and slide-over brief/turn-bar preview.
- **Audit Timeline, Slide-Over Detail Drawer & Guardrails:** URL-synced filterable timeline (`?window=&repo=&scene=&backend=&outcome=`), `/` search focus & `Esc` close, guardrail `message` display, compact Trace Picker, and breaker/rounds/budget reset + MCP/hook snippets.

---

## The Story Behind `agent-offload`

`agent-offload` started from two observations:

1. **Token & KV-cache economics:** Using a flagship model directly for 100k-token file searches, web sweeps, or repetitive edit-test loops burns quota fast — and switching models mid-thread breaks prefix KV caches.
2. **The Personal Agent pattern (without installing another "X-Bot" app):** Notice why Personal Agents like Meta's Muse feel so effortless: the main thread acts purely as a **Brain** — you give it a goal, it dispatches execution to background workers, and your main conversation stays sharp and uncluttered. Whenever a new model or coding harness takes off, a wave of heavyweight standalone "X-Bot" wrappers immediately springs up to deliver that experience — each with its own app, daemon, config format, and lock-in.

**The core thesis of `agent-offload`:** you don't need yet another monolithic Personal Agent app. Drop a zero-dependency Brain-Hands offload layer onto **any coding harness you already use** (Claude Code, Codex, Antigravity, Cursor, OpenCode), and *that harness itself* becomes a disciplined Brain-Hands Personal Agent — keeping your existing editor, repos, MCPs, and model freedom, while adding deterministic code-level guardrails.

*(Honest boundary: `agent-offload` brings Brain-Hands delegation, context isolation, and safety rails to active sessions via MCP/CLI. Full always-on Personal Agent platforms still own 24/7 background daemons, cron heartbeats, and mobile/IM chat bridges.)*

---

## Any Brain × Any Worker (Supported Matrix)

The MCP server and CLI are completely decoupled on both ends — mix across vendors, harnesses, and billing pools freely while keeping your Brain pinned to one model and its KV cache warm.

### Supported Brains (Hosts)

| Brain / Host | MCP + CLI | PreToolUse Guard Hook | Status |
| --- | :---: | :---: | --- |
| **Antigravity** | ✅ | ✅ Native (`hooks/antigravity.json` / `hooks.json`) | Live (v1.4) |
| **Claude Code** | ✅ | ✅ Native (`hooks/claude-code.json`) | Live (v1.4) |
| **Codex CLI** | ✅ | ✅ Normalized (`scripts/pre_tool_guard.py`) | Live (v1.4) |
| **Cursor / Windsurf / Cline / Roo Code / OpenCode** | ✅ | — (MCP + CLI) | Live (v1.2) |
| **Any custom script / CI / workflow** | ✅ CLI (`--json`) | — | Live (v1.2) |

### Supported Workers (Backends)

| Worker Backend | Status | Read-Only Guard Tier | Model Auto-Scan | Notes |
| --- | :---: | --- | :---: | --- |
| **`codex`** | ✅ Live | **OS Sandbox** (`--sandbox read-only`) + post-run git audit | Manual (`--bind codex=<model>`) | Strongest pre-execution OS isolation; no session resume |
| **`pi`** | ✅ Live | **Runtime Hook** (`pi_guard_ext.ts`) + post-run git audit | ✅ `pi --list-models` | Recommended: lowest cold-start (~7k tok) + path/bash/`exec` write-scope & credential guard |
| **`claude`** | ✅ Live | **CLI Plan Mode** (`--permission-mode plan`) + post-run git audit | Manual (`--bind claude=haiku`) | Native `--resume` |
| **`api`** (Direct HTTP cheap models) | ✅ Live (v1.3) | **Tool-less API** (no shell/FS tools) | Provider models | Zero-dep `urllib` (`<1s` for `fast`/pure-text); blocked on tool-dependent scenes (`[API_REQUIRES_TOOLS]`) |
| **`opencode`** | ✅ Live | **Post-Run Audit** (`git porcelain` + SHA-256 only) | ✅ `opencode models` | Multi-provider JSON (~50k tok cold-start); detects mutations after exit, does not pre-block |
| **`kimi`** | ✅ Live | **Post-Run Audit** (`git porcelain` + SHA-256 only) | Manual (`--bind kimi=<model>`) | Omits `--auto` on read + `config_error` fast-fail; post-run mutation detection |
| **`gemini` CLI** | ✅ Live (v1.3) | **Post-Run Audit** (omits `--yolo`, write scenes blocked) | Manual | Call Gemini CLI cheap models (`gemini-2.5-flash`) directly |
| **`custom`** (Ollama / aider / any CLI) | ✅ Live | **Post-Run Audit** (depends on wrapped CLI) | User template | Via `OFFLOAD_CUSTOM_CMD` (exempt from bare-default block) |
| **`acp`** (Universal Agent Client Protocol) | ✅ Live (v1.7) | **Layer-2 Permission Intercept** + post-run audit | Declarative `agents.json` | Stdlib JSON-RPC stdio adapter (`scripts/acp_client.py`) with fail-closed read-back cheap-model gate (`#9`) |

See **[ROADMAP.md](ROADMAP.md)** for the full milestone plan (shipped: `v1.3`–`v2.12.2`) and explicit non-goals.

---

## How `agent-offload` Compares

A candid comparison against real-world multi-agent tools (verified against repo docs & issues):

| Project | Brain / Host | Worker / Backend | Mechanical Read-Only Guard | Blocks Unbound Flagship Defaults & Caps Rounds | Runtime Deps |
| --- | --- | --- | --- | --- | --- |
| **`agent-offload`** | **Any MCP / CLI host** (Antigravity, Claude Code, Codex, Cursor, etc.) | **Any local CLI** (`pi`, `opencode`, `kimi`, `claude`, `codex`, `gemini`, `api`, `custom`/Ollama) | **Tiered** — OS sandbox (`codex`), runtime hook (`pi`), CLI plan (`claude`), tool-less (`api`), plus post-run `git porcelain` & SHA-256 audit (`opencode`/`kimi`/`gemini`/`custom`) | **Yes** — refuses unbound CLI defaults + persisted `rounds.json` (`max_rounds`) + `config_error` fast-fail | **Zero** (Python stdlib + optional Node TS guard) |
| [`pal-mcp-server`](https://github.com/BeehiveInnovations/pal-mcp-server) *(ex `zen-mcp-server`)* | Multi-host MCP (Claude Code, Gemini CLI, Codex, Cursor, etc.) | Provider APIs (50+ models) + `clink` CLI bridge (`gemini`/`codex`/`claude`) | **No** — `clink` runs external CLIs with permissive write flags ([issue #389](https://github.com/BeehiveInnovations/pal-mcp-server/issues/389)) | **No** — step counts are Brain-self-reported, no hard round cap or unbound-default gate | Python 3.10+, `uvx`, pydantic |
| [`oh-my-openagent`](https://github.com/code-yeongyu/oh-my-openagent) *(pkg `oh-my-opencode`)* | Multi-harness (OpenCode, Codex, standalone `omo`) | Host-managed agent roles & cheap-model routing | Host-scoped lifecycle hooks (not across arbitrary external CLIs) | No cross-CLI bare-default block or persisted round counter | Node/Bun + bundled MCPs |
| [`oh-my-claudecode`](https://github.com/Yeachan-Heo/oh-my-claudecode) | Claude Code plugin | Claude models & tmux worker pipelines | Partial — opt-in PreToolUse hooks (session / 5h limit guards) | No persisted `max_rounds` counter across prompts | Node/npm plugin |
| [`claude-code-router`](https://github.com/musistudio/claude-code-router) | Multi-client API proxy (Claude Code, Codex, OpenCode, Pi, Kimi, Grok CLI) | Local Anthropic-spec gateway → external API providers | No (pure HTTP request routing, not an isolated runner) | Routes by rule; no sandbox or loop cap | Node, PM2/Docker |
| [`vibe-kanban`](https://github.com/BloopAI/vibe-kanban) \* / [`claude-squad`](https://github.com/smtg-ai/claude-squad) / [`agent-deck`](https://github.com/asheshgoplani/agent-deck) | Standalone UI / tmux TUI managing multiple sessions | Parallel CLIs in `git worktree` / tmux panes (minutes-to-hours tasks) | Worktree isolation (heavy cold-start; `vibe-kanban` cannot disable worktrees) | No unbound-flagship block or review round cap | Rust/TS (`npx`) or Go + tmux |
| **Built-in Subagents** *(Claude Code `Agent`, OpenCode subagents)* | Native to host | Same host / billing pool (model alias only) | OpenCode: yes (`permissions: deny`); Claude Code: permission rules | No cross-CLI heterogeneity or persisted `max_rounds` | Ships with host |

<sub>\* Note: Vibe Kanban's company announced shutdown on 2026-04-10 and the repository continues as community-maintained OSS.</sub>

### Where `agent-offload` wins vs. when to pick another tool

- **Pick `agent-offload`** when you want **30–90 second, zero-dependency, cross-CLI offloads** (mix Claude/Codex/Pi/OpenCode/Ollama across different billing pools) with **code-enforced guardrails** — blocking unbound flagship defaults, catching read-only mutations on *every* backend, capping review loops in `rounds.json`, and fast-failing auth/config errors in <1s.
- **Pick `pal-mcp-server`** when you want **N-model blinded consensus debates** over direct LLM APIs without spawning local coding CLIs.
- **Pick `vibe-kanban` / `claude-squad` / `agent-deck`** when you want **multi-hour parallel feature branches** with isolated `git worktree`s and a dedicated human review UI (where cold-start overhead doesn't matter).
- **Stick to built-in subagents** when you stay inside **one vendor & one billing pool** and need zero extra setup.
- **Explicit Non-Goal (No Consumer Web-Chat Proxies):** `agent-offload` deliberately does **not** drive consumer web-chat UIs (e.g., browser-automation or reverse-proxy wrappers around web Gemini/ChatGPT/Claude) — those carry high account-suspension risk and break our zero-dependency CLI/MCP/ACP ergonomics. Keep integration on official CLI, HTTP API, ACP, or host-native subagent interfaces.

---

## Battle-Tested Multi-Model Recipes & KV-Cache Caveats

> **Empirical Prefix KV-Cache Caveat (wrap-up model switching & `effort` switching):** Switching to a cheaper model inside the same conversation to handle simple wrap-up or follow-up chores — or even switching reasoning/`effort` tiers mid-session on the **same** flagship model — invalidates the prefix KV cache and forces full-context recomputation. Keep Brain pinned to a single flagship model **and** reasoning tier, and offload wrap-up chores, low-SNR reads, or adversarial reviews to cheap workers via `agent-offload`.

1. **Recipe A — Flagship Author + Cheap Heterogeneous `review-diff` (Best for Complex Features):**
   - Keep your flagship Brain for architecture, subtle concurrency/security logic, and core implementation (no double-planning overhead or cold-start re-reads on tricky changes).
   - Before merging, run `offload.py run -s review-diff --council` (or a single cheap cross-family worker) to catch blind spots, regressions, and edge cases under the hard `max_rounds=2` cap — then adjudicate findings in Brain.
2. **Recipe B — Cheap-First + Structured Escalation to Brain (Best for Scoped Refactors & Grunt Work):**
   - Delegate well-scoped multi-file reads (`research`) or mechanical edits + targeted tests (`exec --files ... --verify-cmd ...`) to a cheap worker first, passing **goal, constraints, and target file paths** (not a verbose line-by-line pseudocode essay).
   - If the worker hits a wall, `agent-offload` escalates back to Brain with structured failure context (`[NEEDS_BRAIN_DECISION]`, `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`, and planned in-run stall escalation in `#108`) so Brain only spends flagship quota on the genuinely hard part.

---

## Measured Cold-Start & Dogfooding Benchmarks

Real measurements from dogfooding `agent-offload` (`v1.1` → `v1.13`, reproducible via `benchmarks/cache_bench.py`):

| Workload | Backend / Setting | Result |
| --- | --- | --- |
| **Native-harness warm A/B (`v1.13`)** | `grok` (`grok-4.7-build-fast:low`, 3-run `research`) | **67.0% → 93.2% overall / 96.5% warm KV hit**, **-79.8%** uncached input/run, **-64.5%** p90 latency (`15.0s`), **-40.1%** cost, **0%** timeout |
| **Multi-provider warm A/B (`v1.13`)** | `pi` (fast pool, `research` & Round-2 `review-diff`) | **55.0% → 83.8%** (`87.6%` warm follow-ups, **91%** on Round-2 `review-diff`), p50 **9.76s**, **0%** timeout |
| Minimal file read (`plugin.json`, 6 lines) | `pi` vs `opencode` | **`pi`: 4.4s / 6.9k tok** vs `opencode`: 14.0s / 51.1k tok (**7.4× lower cold-start context tax**) |
| 3-way parallel market research + code audit | `offload.py batch` (`pi`, `medium`) | **1m42s wall clock** (3/3 succeeded, ~2.2× speedup vs serial, **73% KV cache hit** on code audit) |
| Adversarial self-review (`review-diff`, v1.1) | `offload.py run -s review-diff` (`pi`, `medium`) | **66.6s**, **88% KV cache hit** (237.6k cached read), caught **3 real bugs** in our own v1.1 diff |
| Unconfigured CLI fast-fail | `kimi` without `/login` | **0.7s** `[CONFIG_ERROR]` fast-fail (skips circuit breaker, suggests `--backend pi`) |
| Connectivity smoke test | `setup --write --smoke` (`pi`, `fast`) | **1.1s–2.9s** `OK` |

---

## Mechanical Guardrails & Cost Governance (v1.4)

![agent-offload v1.4 guardrails in action](docs/assets/guardrails-demo.png)

1. **First-run `setup` model scanner (handles single-CLI, single-model & Ollama setups)**: Scans listable CLIs in parallel (`pi --list-models`, `opencode models`), separates cheap/fast candidates from flagship models, falls back cleanly when a user only has 1 non-flagship local model (e.g. `ollama/llama3.1:8b`), flags flagship-only setups instead of writing a dead-end config, supports `--bind <backend>=<model>` for non-listable CLIs (`claude`, `codex`, `kimi`), optionally runs an isolated smoke test, and prints ready-to-paste MCP snippets with resolved local absolute paths.
2. **Bare-default flagship block + segment-boundary forbidden matcher**: Refuses to run an unbound CLI default model (`pi`/`opencode`/`kimi`/`claude`/`codex`) unless bound via `setup`/env or explicitly overridden with `--allow-default-model`. Built-in forbidden defaults target universal flagship tiers (`claude-opus`, `opus`, `gpt-5-pro`, `o1-pro`, `o3-pro`, `gemini-2.5-pro`, `gemini-3-pro`), and users can append custom router names in `~/.config/agent-offload/config.json` (`forbidden_models`). Matching uses path/token boundaries so `claude-opus-4` is blocked while `octopus-flash` passes cleanly.
3. **Universal read-only verification**: Combines the Pi runtime guard extension (`scripts/pi_guard_ext.ts` — path sandbox, read-only bash, wrap-up gate) with pre/post `git status --porcelain` + dirty-file SHA-256 hashing across **all backends** (`[READ_ONLY_VIOLATION]`), automatically deferring when a concurrent write task runs in the same repo batch. Non-git directories emit `[READ_ONLY_UNVERIFIED: not a git repo]` when no runtime guard is active.
4. **Session-to-backend binding**: Persists `resume_id → backend` in `session-index.json` (1h TTL) so cross-backend session reuse and unsupported resume attempts (`codex`, `custom`) fail cleanly before spawning.
5. **Code-enforced `max_rounds` counter**: Scenes declaring `max_rounds` (such as `review-diff: 2`) are tracked atomically in `rounds.json` keyed by `session_id` or `(scene, cwd)` — immune to prompt rewording — and escalate to Brain once reached (`force=true` resets).
6. **Non-retryable `config_error` fast-fail**: Auth/login/model errors (`401`/`403`, `No model configured`, `not logged in`) are classified strictly from failure `stderr`/exit codes (never normal assistant text), fail immediately without poisoning the 30-minute circuit breaker, and suggest ready fallback backends.
7. **Unified multi-host `pre_tool_guard.py`**: One zero-dependency normalizer plus `hooks/antigravity.json` and `hooks/claude-code.json` (Codex `apply_patch` / `Bash` included); root `hooks.json` stays backwards-compatible.
8. **Cross-CLI Budget Ledger**: Cumulative USD and token spend per day and per session in locked `budget.json` (`0600`), with a soft warning and a hard cap (`[BUDGET_EXCEEDED]`) via `offload.py budget`.
9. **3-Tier Scene Trust Policy**: Frontmatter `trust: read | scoped-write | external` — `read` is auto-allowed, `scoped-write` confines edits to declared files (`[TRUST_VIOLATION]` on escape), and `external` blocks network/publish unless explicitly granted.
10. **Heterogeneous Diff Review**: `review-diff --council` runs 2 cheap models from different families in parallel on the same diff under one shared `max_rounds=2` cap, returning consensus and divergence for Brain adjudication.

---

## Quick Start

### 1. Clone anywhere & run `setup`

```bash
git clone https://github.com/JazzuLu/agent-offload.git
cd agent-offload

# Dry-run scan: inspect installed CLIs, cheap vs flagship models, and local-path MCP snippets
python3 scripts/offload.py setup

# Atomically write ~/.config/agent-offload/config.json and run a live smoke test
python3 scripts/offload.py setup --write --smoke

# Only have Claude Code or Codex installed? Bind a cheap alias in one command:
python3 scripts/offload.py setup --bind claude=haiku --write --smoke
# Or for Codex:
python3 scripts/offload.py setup --bind codex=gpt-5-mini --write

# Choice-first numbered wizard (no free-text model typing)
python3 scripts/offload.py setup --interactive

# One-command environment self-check (Python, PATH/nvm, backends, perms, MCP boot)
python3 scripts/offload.py doctor

# Stage 1 -> Stage 2 handoff capsule (pass distilled job output without inflating Brain context)
python3 scripts/offload.py run --scene exec --handoff-from <job_id> --cwd /path/to/repo --prompt "Implement the fix"

# Only have local Ollama / aider (no supported CLI)? Use `custom`:
export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"

# Quick status check of backends and scenes
python3 scripts/offload.py discover
```

`setup --interactive` is a choice-first numbered wizard (and `setup --json` emits the same structured `choices` payload for AI installers). It binds a `role_pool` of cheap models for `worker`, `fast`, and optional `review_pool`. Pool order is an outage-only `primary -> backup` fallback **strictly** on `429` / 5xx / quota / CLI missing for read scenes — never on write scenes, timeouts, task failure, or flagship escalation — and is tagged `[FALLBACK: A -> B]` in the footer and `audit.jsonl`.

![agent-offload setup and smoke test](docs/assets/setup-smoke.png)

### 2. Manual config alternative (`~/.config/agent-offload/config.json`)

Kept strictly outside git (or override path via `AGENT_OFFLOAD_CONFIG`):

```json
{
  "default_backend": "pi",
  "forbidden_models": ["my-proxy/flagship-tier"],
  "backends": {
    "pi": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "google/gemini-2.5-flash"
    },
    "opencode": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "deepseek/deepseek-chat"
    },
    "claude": {
      "worker_model": "haiku",
      "fast_model": "haiku"
    }
  }
}
```

Supported environment overrides: `OFFLOAD_BACKEND`, `OFFLOAD_WORKER_MODEL`, `OFFLOAD_FAST_MODEL`, `OFFLOAD_PI_WORKER_MODEL`, `OFFLOAD_OPENCODE_MODEL`, `OFFLOAD_KIMI_MODEL`, `OFFLOAD_CUSTOM_CMD`, `OFFLOAD_FORBIDDEN_MODELS`, `OFFLOAD_PI_FFF_EXT`, `OFFLOAD_PI_WEB_EXT`, `AGENT_OFFLOAD_STATE_ROOT`.

### 3. Run scenes from CLI

```bash
# Fast read-only codebase research
python3 scripts/offload.py run --scene research --thinking medium --cwd /path/to/repo -p "Map where auth tokens are validated"

# Adversarial diff review (enforces max_rounds=2 automatically)
python3 scripts/offload.py run --scene review-diff --cwd /path/to/repo -p "Review git diff HEAD~1"

# Heterogeneous diff review (2 different cheap model families, shared max_rounds=2)
python3 scripts/offload.py run --scene review-diff --council -p "Review git diff"

# Local audit & savings dashboard (zero-dep, on-demand http://127.0.0.1:8765; supports --port / --host / --no-open)
python3 scripts/offload.py ui

# Token-savings audit & Chinese CLI output (--lang zh|en or AGENT_OFFLOAD_LANG=zh)
python3 scripts/offload.py stats --7d
python3 scripts/offload.py doctor --lang zh

# Cross-CLI budget ledger (soft warning + hard cap)
python3 scripts/offload.py budget

# Parallel read/research batch from stdin
python3 scripts/offload.py batch --cwd /path/to/repo --tasks-json - <<'EOF'
[
  {"label": "auth", "scene": "research", "thinking": "medium", "prompt": "Trace token verification"},
  {"label": "tests", "scene": "research", "thinking": "medium", "prompt": "Find missing edge-case tests"}
]
EOF

# Scoped write in an isolated git worktree with independent post-run verification (v1.6)
python3 scripts/offload.py run --scene exec --worktree --verify-cmd "python3 -m unittest -q" --files scripts/app.py --cwd /path/to/repo -p "Fix edge case in app.py"

# Non-blocking dispatch (returns a job_id in <50ms; no resident daemon)
python3 scripts/offload.py start --scene research --cwd /path/to/repo -p "Map where auth tokens are validated" --json
python3 scripts/offload.py status <job_id> --json
python3 scripts/offload.py result <job_id> --json
python3 scripts/offload.py cancel <job_id> --json
```

> **Tip for zsh/bash users:** Wrap prompts containing backticks or `$` in a single-quoted heredoc (`PROMPT=$(cat <<'EOF' ... EOF)`) before passing `-p "$PROMPT"` so your shell doesn't expand them.

### 4. Register as an MCP Server or Plugin

> **CLI-First default (0 idle MCP processes, 0 MCP schema tax):** Linking or copying the repository root into `~/.gemini/config/plugins/agent-offload` activates `rules/AGENTS.md`, `skills/agent-offload/SKILL.md`, and `hooks.json` (`pre_tool_guard.py`) **without** auto-spawning `scripts/mcp_server.py`. MCP is explicit opt-in via `setup` snippets, `install.sh --mode mcp` / `install.ps1 -Mode mcp`, the reference template [`docs/templates/mcp_config.json`](docs/templates/mcp_config.json), Official MCP Registry `.mcpb`, or Claude Code Marketplace (`.claude-plugin/plugin.json`).

`python3 scripts/offload.py setup` prints copy-paste snippets with your exact local absolute path (works from any clone location) for:
- **Antigravity**: symlink (on Windows without Developer Mode/Admin, copy) this directory into `~/.gemini/config/plugins/agent-offload` to enable rules, skills, and the `PreToolUse` guard hook in pure CLI-First mode. To explicitly opt into MCP tools (including existing plugin-symlink users upgrading from `<= v1.11.1` who rely on MCP), paste the printed `mcpServers` block from `offload.py setup` (or [`docs/templates/mcp_config.json`](docs/templates/mcp_config.json)) into `~/.gemini/config/mcp_config.json` (or `~/.gemini/antigravity/mcp_config.json`).
- **Claude Code**: `claude mcp add agent-offload -- python3 /abs/path/to/agent-offload/scripts/mcp_server.py`. For the native `PreToolUse` guard, paste the resolved absolute-path `Claude Code PreToolUse Hook` JSON printed by `python3 scripts/offload.py setup` into `~/.claude/settings.json` (the bundled `hooks/claude-code.json` is only a reference template — its `./scripts/pre_tool_guard.py` command must be an absolute path for global settings).
- **Codex**: add the printed `[mcp_servers.agent-offload]` block to `~/.codex/config.toml`.
- **Cursor**: paste the printed `Cursor MCP` block into `~/.cursor/mcp.json`, and paste the resolved absolute-path `Cursor PreToolUse Hook` (`hooks/cursor.json` reference template) into `~/.cursor/hooks.json`.

Exposed MCP tools (3 · **concurrent threaded stdio**, `tools/list` = 3,215 chars):
- **`offload`**: single-task dispatch covering `run`, `scene="fast"`, `council`, `worktree`, `verify_cmd`, and non-blocking `async=true` (returns `{job_id}` in `<50ms`, exempt from the 165s sync cap).
- **`offload_batch`**: 1–6 parallel tasks with overlap hard-blocks, per-task scoped-write diff checks, and wave timeout clamping.
- **`offload_job`**: tiny 2-field async job controller (`action: "status" | "result" | "cancel"`, `job_id?`); state lives in `jobs/<job_id>.json` (`working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`).

> **BREAKING (v1.6.0, MCP only; CLI unchanged):** Legacy 9 MCP tool names (`offload_discover`, `offload_setup`, `offload_run`, `offload_fast`, `offload_start`, `offload_status`, `offload_result`, `offload_cancel`) were removed and replaced by `offload`, `offload_batch`, and `offload_job` (onboarding stays in CLI `offload.py show` / `offload.py setup`). Supports `notifications/cancelled` process-group teardown and atomic pre-flight hard-budget reservation.

---

## Built-in Markdown Scenes

Drop a `.md` file into `~/.config/agent-offload/scenes/` (user-wide) or pin trusted repo scenes in `<repo>/.agent-offload/scenes/` via `offload.py trust-repo <repo>` (SHA-256 zero-trust by default):

| Scene | Access | Trust | Tier | Default Thinking | Hard Limits | Best For |
| --- | --- | --- | --- | --- | --- | --- |
| `research` | `read` | `read` | `worker` | `medium` | `max_turns=10` | Multi-file exploration, codebase mapping, web research (`[VERIFIED]`/`[INFERRED]`) |
| `exec` | `write` | `scoped-write` | `worker` | `high` | `max_turns=16` | Scoped edits, refactors, targeted test-fix loops (optional `--worktree` + `--verify-cmd`) |
| `fast` | `read` | `read` | `fast` | `low` | `max_turns=6` | Summaries, extraction, log filtering, formatting |
| `independent-plan` | `read` | `read` | `worker` | `high` | `max_turns=10` | Blind architecture / PM second opinions before coding |
| `check-plan` | `read` | `read` | `worker` | `medium` | `max_turns=10`, **`max_rounds=2`** | Pre-code plan fact-check against actual repo code (`=== ROUND 2 ===`) |
| `review-diff` | `read` | `read` | `worker` | `medium` | `max_turns=10`, **`max_rounds=2`** | De-empowered adversarial diff & PR review (`=== ROUND 2 ===`) |
| `ux-ui-review` | `read` | `read` | `worker` | `high` | `max_turns=10`, **`max_rounds=2`** | Dedicated UX & UI product critic (journeys, hierarchy, EN/ZH parity, a11y) |
| `fact-check` | `read` | `external` | `worker` | `medium` | `max_turns=10` | Per-claim verification with source citations |

---

## Troubleshooting (Linux / `nvm` / Windows / Non-Git)

- **Node-based CLIs (`pi`, `claude`, `codex`) fail with `env: 'node': No such file or directory` over non-interactive SSH / MCP**: On Linux hosts using `nvm`, non-interactive shells don't source `~/.bashrc`. Ensure your nvm bin directory (e.g. `$HOME/.nvm/versions/node/<ver>/bin`) is in `PATH` or symlink `node` and your CLIs into `/usr/local/bin` / `~/.local/bin`.
- **Worker times out `mid-thinking` on a huge edit brief**: Split the work into smaller single-file or incremental briefs, list exact `--files`, or lower `--thinking medium`.
- **Non-git workspaces**: `agent-offload` automatically falls back to an `os.walk` + SHA-256 snapshot (v1.6) to catch read-only and scoped-write mutations even outside git repos (only emitting `[READ_ONLY_UNVERIFIED]` if snapshot collection fails). Use `pi` for runtime pre-execution blocking.
- **Windows**: **Natively supported** (PowerShell `scripts/install.ps1`, `msvcrt` locking, `PipeStreamPump` streaming, Win32 process lifecycle, `.cmd`/`.bat` prompt spill, `%APPDATA%\npm` & `nvm-windows` discovery) as well as **WSL**. Config/state remain under `%USERPROFILE%\.config\agent-offload\` and `%USERPROFILE%\.local\state\agent-offload\`. If `python3` is not on PATH, use `py -3` or `python`; for plugin folders without Admin/Developer Mode symlinks, copy the directory instead of symlinking.
- **Low-latency Windows / corporate AV hooks (`--hook-profile subagent-only`)**: On Windows corporate machines where endpoint AV scans every child process, pass `offload.py init-host cursor --hook-profile subagent-only` (preview first with `--dry-run`) to eliminate per-`Read`/`Edit`/`Shell` Python spawns while keeping full subagent governance (`[UNTRUSTED_NATIVE_AGENT]`, anti-`inherit`, native `max_rounds=2`, and native telemetry).

---

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Community

Discussions, feedback, and usage tips are welcome on [LINUX DO](https://linux.do/) and [GitHub Issues](https://github.com/JazzuLu/agent-offload/issues).

## License

MIT
