# `agent-offload` Roadmap & Milestone Checklist

> **Product North Star:** Turn **any coding harness** into a disciplined, low-cost, Brain-Hands Personal Agent — zero third-party dependencies, unbroken Brain KV cache, code-enforced guardrails.
>
> This file is also the **live cross-session TODO tracker**. Start any new dev session by reading the next unchecked `[ ]` item below and building it in an isolated git worktree (see [Self-Iteration (RSI) Dev Protocol](#self-iteration-rsi-dev-protocol)).

---

## Shipped · v1.2 (Foundation — Public OSS Release) ✅

- [x] Any Brain (MCP/CLI) × Any Worker (`pi`, `opencode`, `kimi`, `claude`, `codex`, `custom`)
- [x] 6 built-in Markdown scenes (`research`, `exec`, `fast`, `independent-plan`, `review-diff`, `fact-check`) + project/user override registry
- [x] First-run `setup` model scanner (`--write`, `--smoke`, `--bind` for non-listable CLIs, single-model/Ollama/flagship-only/zero-CLI handling)
- [x] 6 mechanical guardrails: bare-default block + segment forbidden matcher, Pi runtime guard + universal git porcelain/SHA-256 read-only check, `session↔backend` binding, `max_rounds` hard counter (`rounds.json`), `config_error` fast-fail, parallel write overlap hard-block
- [x] XDG private state directories (`~/.local/state/agent-offload/`), line-boundary truncation, `$cost` footer, 17/17 unit tests, Ubuntu + macOS CI

---

## Shipped · v1.3 — "Muse-Style Async Offload & Own-Provider Cheap Models" ✅

*Goal: Deliver the signature Personal Agent UX ("dispatch immediately, keep talking") without a resident daemon, fix timeout edge cases, and allow calling your own provider's cheap models with zero CLI cold-start tax.*

- [x] **Non-blocking async job dispatch** (`offload_start`, `offload_status`, `offload_result`, `offload_cancel`):
  - Detached worker process + single-writer file state machine in `~/.local/state/agent-offload/jobs/<job_id>.json`
  - 6-state job board (`working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`) — returns `job_id` in `<50ms` so Brain stays conversational
  - Graceful cancel that preserves any partial summary produced before interruption
- [x] **Timeout harvest & wrap-up hardening** (from real dogfooding post-mortem):
  - Harvest streamed partial output on timeout cleanly instead of discarding 95%-finished synthesis
  - Tighten `pi_guard_ext.ts` wrap-up budget so slow final tool batches leave enough headroom to emit the final brief
  - Emit standard MCP `notifications/progress` heartbeats during long synchronous calls
- [x] **Per-run Audit Ledger, Shared `MODEL_CATALOG` & Token/Cost Savings (`audit.jsonl` + `offload.py stats`)**:
  - Zero-dependency built-in `MODEL_CATALOG` (model families, `tier`: `brain`/`worker_strong`/`worker_fast`/`local`, strengths, and versioned estimated `cost_per_1m` pricing — shared across savings calculation, `setup` wizard recommendations, and v1.4 heterogeneous review)
  - Append a structured JSONL audit event on every run (`~/.local/state/agent-offload/audit.jsonl`): scene, backend, model, duration, tokens, **Brain context tokens shielded** (`worker_total_tokens - returned_brief_tokens`), worker `$cost` vs estimated flagship `$cost` avoided (clearly labeled `est.`, configurable reference pricing), and guardrail trigger counts
  - Display crisp 1-line savings signal right in the Brain footer (`shielded≈124k tok`)
  - `offload.py stats [--today|--7d|--all|--json]` CLI summary of cumulative tokens shielded, KV cache hit rate, estimated savings, and guardrail catches
- [x] **Own-harness & zero-cold-start cheap model backends**:
  - `backend="gemini"` adapter (`gemini -p --model gemini-2.5-flash` etc.)
  - `backend="api"` zero-dependency HTTP adapter (`urllib.request` for OpenAI-compatible / Anthropic / Gemini / Ollama endpoints) so `fast` & pure-text offloads run in `<1s` with zero CLI context tax — letting any Brain call its own provider's cheap tier (`haiku`, `flash`, `mini`, local Ollama) directly
- [x] **Interactive Choice-First `setup` Wizard & Multi-Worker Role Pool**:
  - Single Brain reference (auto-protect detected flagship models + anchor savings baseline) × multi-model Worker role pool (`worker` / `fast` / optional heterogeneous `review_pool`)
  - Choice-first UX with zero free-text model typing: numbered stdlib interactive CLI wizard + structured `choices` payload from MCP `offload_setup` so host Brains render native multiple-choice prompts, backed by `MODEL_CATALOG` recommendations + 2s smoke latency check
  - Outage-only fallback: worker pool order doubles as `primary -> backup` **strictly on external unavailability (`429`/5xx/quota/CLI missing)** — never on timeout or task failure, never escalating to flagship, and always transparently tagged (`[FALLBACK: A -> B]`) in footer and `audit.jsonl`
- [x] **Context-Rot defense & Handoff Capsules**:
  - `handoff_from=<job_id>` parameter to pass Stage 1's distilled artifact directly to Stage 2 worker without inflating Brain's context window (anti-context-rot alternative to dumping raw noise into 1M long context)
  - `offload.py doctor` — one-command environment check (Python version, `nvm`/PATH pitfalls, MCP boot self-test, permissions)

---

## Shipped · v1.4 — "Cross-Host Guardrails, Cost Governance & Local Audit Web UI" ✅

*Goal: Bring native PreToolUse protection beyond Antigravity, add cross-CLI budget limits no single harness has, enable heterogeneous multi-family diff reviews, and ship a zero-dependency local web viewer for audits, savings, and live jobs.*

- [x] **Unified multi-host `pre_tool_guard.py`**:
  - Normalize Antigravity (`toolCall` camelCase), Claude Code (`tool_name`/`tool_input` snake_case: `Read`/`Edit`/`Write`/`Bash`/`Agent`), and Codex (`Bash`/`apply_patch`) in one zero-dep script
  - Ship ready-to-drop hook manifests per host (`hooks/antigravity.json`, `hooks/claude-code.json`)
- [x] **Cross-CLI Budget Ledger (`budget.json`)**:
  - Track cumulative USD & token spend per session / per day across all backends (`pi`, `opencode`, `claude`, `codex`, `api`)
  - Configurable soft warning + hard cap before spawning new workers
- [x] **Heterogeneous Diff Review (`review-diff --council`)**:
  - Dispatch 2 different cheap model families in parallel on the same diff; Brain adjudicates findings under the existing `max_rounds=2` cap
- [x] **3-Tier Scene Trust Policy**:
  - Scene frontmatter `trust: read | scoped-write | external` — read auto-allowed, scoped-write confined to declared files, external/network/publish blocked unless explicit grant
- [x] **Lightweight Local Web Dashboard (`offload.py ui`)**:
  - **Zero-dependency, on-demand `127.0.0.1` viewer** (Python stdlib `http.server` + single self-contained HTML/CSS/JS over local `~/.local/state/agent-offload/` JSON/JSONL files — no build step, no resident daemon, no cloud upload)
  - **4 core views**:
    1. **Savings & ROI Strip**: Cumulative Brain tokens shielded (Context-Rot avoided), estimated `$` saved, avg KV cache hit rate, and guardrail catches (bare-default blocks, RO violations, `max_rounds` stops, `config_error` fast-fails)
    2. **Live Async Job Board**: Real-time 6-state board of `offload_start` jobs (`working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`) with 1-click cancel & brief preview
    3. **Audit Timeline & Trace Inspector**: Filterable run history by repo/scene/backend/status, expandable turn-by-turn tool timeline (`T1..Tn` duration bars, cache %, brief vs raw trace card)
    4. **Backends & Guardrails Panel**: Installed CLIs, bound models, cold-start comparison, active circuit breaker / `rounds.json` states with 1-click reset, and copy-paste MCP registration snippets

---

## Shipped · v1.5 — "Dashboard Craft, Chinese i18n & AO Visibility" ✅

*Goal: Elevate the zero-dependency local dashboard to Linear/Geist craft, bring native Chinese localization to both Web UI and CLI reports/wizard, and make every offloaded run visibly transparent to the end user.*

- [x] **Web Dashboard Craft (`#6`)**: right-side slide-over Detail Drawer (audit rows, async jobs, compact Trace Picker), Dark/Light theme toggle, `tabular-nums`, inline & drawer guardrail `message` display, URL deep-linked filters, `/` & `Esc` keyboard ergonomics, static integrity tests
- [x] **Web Dashboard `中文 / EN` i18n (`#7`)**: embedded 110-key bilingual dictionary (`navigator.language` + `localStorage`) with 100% key/placeholder parity unit tests
- [x] **CLI Chinese Localization (`#8`)**: zero-dep `scripts/i18n.py` + `AGENT_OFFLOAD_LANG`/`--lang zh|en` across `doctor`, `stats`, `budget`, `discover`, and `setup --interactive` (strict English JSON & guardrail markers)
- [x] **AO User Visibility (`#12`)**: copy-ready 1-line `⚡ AO:` user-facing receipt in single/batch/council outputs, `⚡ [agent-offload]` MCP progress prefix, and mandatory receipt rule in `rules/AGENTS.md`
- [x] **v1.5.1 — Fast Onboarding & Thinking Propagation (`#23`, `#24`)**: two-track AI/Human quick-install (`AGENT-INSTALL-PROMPT.md`, zero-dep `scripts/install.sh`) and explicit `thinking` override fix
- [x] **v1.5.2 — Security & Reliability Hardening (`#32`–`#36`)**: scene trust/access invariants, loopback Web UI DNS Rebinding & GET API auth, nonce-framed `handoff_capsule` & log redaction, locked async job state machine & Pi NDJSON cancel harvest, write-safe role-pool fallback, honest savings accounting, and locked `audit.jsonl` rotation

---

## Shipped · v1.6.0 — "Slimdown, Trust & Concurrent MCP" ✅

*Goal: Deliver a focused, shippable release that cuts standing Brain context tax (`CLI-First <800 tok`; `Slim 3-tool MCP ~1,350 tok`), hardens scene protocols & SHA-256 zero-trust boundaries, closes POSIX snapshot/parallel-write gaps, hardens Pi wrap-up against reasoning timeouts, eliminates circular `offload` imports, and ships concurrent 3-tool MCP (`BREAKING` on MCP only; CLI 100% backward-compatible).*

- **Scene Protocols, Zero-Trust & Observability**
  - [x] **Scene Protocol Upgrade & SHA-256 Zero-Trust Project Scenes (`#45`, PR #51)**: de-empowered `review-diff` + `=== ROUND 2 ===` follow-up prompt; `[VERIFIED]`/`[INFERRED]` + mechanical `[UNVERIFIED_PATH]` cited-path post-check; new `check-plan` scene; default-deny `.agent-offload/scenes/*.md` with canonical SHA-256 pinning (`offload.py trust-repo`)
  - [x] **Tool-Dependent API Guard & Council Parser Hardening (`#37`, PR #51)**: rejected tool-less `backend="api"` on tool-dependent read scenes (`[API_REQUIRES_TOOLS]`) and hardened `council.py` severity synthesis
  - [x] **Observability Honesty (`#46`, PR #53)**: explicit `wasted_usd` on failed/timed-out/violated runs and `unmetered` tracking across `budget.py`, CLI reports & Web UI
  - [x] **Pi Guard Hardening & Tiered RO Matrix (`#25`, PR #54)**: Windows path/drive normalization, runtime `exec` write-scope & expanded bash/credential denylist in `pi_guard_ext.ts` (live Node TS tests), and tiered README RO matrix
- **CLI-First Entry, Hard Wrap-up Gate & Core Decoupling**
  - [x] **Self-Describing `offload.py show`, Slim Rules & CLI-First Mode (`#47`, PR #52)**: `offload.py show`, `rules/AGENTS.md <= 2,200 chars` (CI-tested), zero-MCP `--mode cli` installer
  - [x] **POSIX Workspace Snapshots, `--worktree` & `--verify-cmd` (`#49`, PR #55)**: `scripts/snapshot.py` (`git --no-optional-locks`, non-git `os.walk` fallback, target-file dirty warnings, parallel-write diff via `_other_write_scopes`, opt-in detached `--worktree` + process-group-killed `--verify-cmd`)
  - [x] **Hard Wrap-up Gate (`#56`, PR #57)**: physical tool stripping (`setActiveTools([])`), dynamic thinking drop (`setThinkingLevel("off"|"minimal")`), 2-phase `exec` soft wrap-up, and `[WRAP_UP_SOON]`/`[FINAL_REPORT_REQUIRED]` cues
  - [x] **Eliminate Circular `offload` Imports & Extract `runner.py` (`#38`, PR #58)**: zero reverse `import offload` sites enforced by `tests/test_architecture.py` AST CI gate, leaf `job_store.py` + `runner.py`, slim 444-line `offload.py`, deduplicated MCP snippets, migrated test patches
- **Concurrent & Ultra-Slim Optional MCP**
  - [x] **Concurrent Threaded MCP + Clean-Break 9→3 Tool Slimdown (`#27`, PR #59, `BREAKING` on MCP; CLI unchanged)**: `ThreadPoolExecutor` stdio JSON-RPC + `notifications/cancelled` + atomic pre-flight hard-budget reservation; 3 compact tools (`offload`, `offload_batch`, `offload_job`; `3,215 chars` schema)
- **v1.6.1 — High-Density Prose Fidelity, Standalone Guard Policy & 3-Host Clean Frontier Subagents**
  - [x] **2D Decision Boundary, Standalone `guard_policy.py` & Anti-Bias Research (`#61`, PR #62)**: low-SNR vs high-density primary-source `AGENTS.md` (`<=2,200` chars), zero-trust `~/.config/agent-offload/guard_policy.json` + `offload.py policy`, CJK-friendly prose vs code/log buckets with bucketed `read_burst_acked_at`/`edit_burst_acked_at`, neutral `research.md` (`[DIRECT_READ_RECOMMENDED]` + placeholder pass-through), `runner.py` `[PROXY_MASKING_DETECTED]` & `6000`-char wrap-up ceiling
  - [x] **3-Host Clean Frontier Subagents, Prose Sidecars & Proxy Masking Doctor Check (`#63`, PR #64)**: Antigravity/Claude Code/Codex unified 2-tier subagent gate (`[ALLOW_FRONTIER_SUBAGENT]` + `allow_frontier_subagent`), `prose` sidecar metadata (excluding lockfiles) + `bypass` profile, and read-only `doctor` `check_upstream_proxy_masking()`
- **v1.6.2 — Runtime, Cancel Race, Diagnostics, Glob & Budget Bug Fixes**
  - [x] **5 Verified v1.6.1 Bug Fixes (`#66`, PR #67)**: linear 3+ fallback cost/token accounting (`runner.py`), `cancel_job` late-PID terminal-state guard (`jobs.py`), short-preamble `mid-thinking` timeout diagnostics (`runner.py`), POSIX `[^...]` & `re.error`-safe glob compiler (`guard_policy.py`), and atomic `O_EXCL` `0o600` `.corrupt` ledger backup (`budget.py`)

---

## Shipped · v1.7 — "Native Windows & ACP Runtime" ✅

*Goal: Land both OS/protocol substrate upgrades cleanly on top of v1.6.0's decoupled `runner.py` with dedicated platform & live-agent validation.*

- [x] **Native Windows Substrate & CI (`#26`, PR #69)**: `scripts/platform_io.py` (`fcntl`/`msvcrt` locks, retry `atomic_replace`, thread+queue `PipeStreamPump` replacing `selectors`, Windows-safe `jobs.py` liveness/detach/cooperative-cancel/`taskkill /T /F` eliminating `os.kill(pid,0)` / `SIGKILL` / `start_new_session=True`, `.cmd`/`.bat` prompt spill, UTF-8 stdio/git, `pi_guard_ext.ts` win32 parity) + AST leak gate + `windows-latest` CI
- [x] **Stdlib ACP Worker Adapter (`#9`, PR #70)**: `docs/specs/acp-adapter.md` + `scripts/acp_client.py` + declarative `agents.json` (`model_control: "acp_set_model" | "cli_flag" | "none"`) with **fail-closed read-back model verification** (`session/set_config_option` + `session/set_model`), hard-cap unmetered gate, Layer-2 `session/request_permission` interception + Layer-3 snapshots, cross-platform mock stdio tests, and live `opencode acp` smoke verification
- [x] **v1.7.1 — MCP 2025-03-26 Tool Annotations (PR #72)**: explicit boolean tool annotations on all 3 slim MCP tools
- [x] **v1.7.2 — Sliced `read_file` Context-Rot Hardening (`#74`, PR #75)**: bounded `<=120`-line slices remain exempt while wide/unbounded/malformed slices track estimated bytes under 1-time soft-nudge contracts; aligned `offset`/`limit` semantics across hosts

---

## Shipped · v1.8.0 — "Windows UX, Cursor Hook & Native Cheap Subagent Core" ✅

*Goal: Close remaining native Windows onboarding/guard UX gaps, ship first-class Cursor hook support, and launch `agent-offload`'s second core pillar — **Zero-External-CLI Host-Native Cheap Subagent Offload** (`docs/specs/native-subagent-offload.md`).*

- [x] **Cursor Hook Adapter & Subagent Recursion Foundation (`#28`, PR #84)**: Cursor `PreToolUse` / `SubagentStart` payload & response normalization (`permission`, `agent_message`, `user_message`), `hooks/cursor.json`, `backends.py` Cursor snippets, `doctor` validation, and Tier-1/Tier-2 subagent recursion isolation scoped by `(host, conv_id, agent_id)`
- [x] **Native Windows Installer & Host UX Closure (`#77`, PR #85)**: zero-dep PowerShell `scripts/install.ps1` (auto `python`/`py -3`, copy-install fallback + live `windows-latest` CI test), Windows strict shell allowlist & `python`/`py` offload exemptions in `pre_tool_guard.py`, `%APPDATA%\npm` & `nvm-windows` discovery/hints in `backends.py`/`doctor.py`, and removal of stale WSL-only troubleshooting docs
- [x] **Host-Native Cheap Subagent MVP (`#78`, PR #86)**: `docs/specs/native-subagent-offload.md` + leaf `scripts/host_compiler.py` (`offload.py init-host <cursor|claude-code|antigravity>`) compiling user-scope read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`; `fast` banned), zero-trust SHA-256 `native_agents.json` anti-shadowing verification (`[UNTRUSTED_NATIVE_AGENT]`), `guard_policy.json` capability routing (`external`/`native`/`hybrid`), `--uninstall` + `doctor` drift checks, and unmetered hook-driven native telemetry in `audit.jsonl`/`stats`/`ui`
- [x] **Codex Native Subagents & Native `max_rounds=2` Guard (`#79`, PR #87)**: extend `host_compiler.py` to compile `~/.codex/agents/ao-*.toml` (`sandbox_mode = "read-only"`, TOML 1.0 escaping, idempotent `~/.codex/hooks.json` merge), add Codex `[features] multi_agent = true` doctor check, and enforce fail-closed lock-protected `max_rounds=2` (`[MAX_ROUNDS_EXCEEDED]`) on native `ao-review-diff` with `pending_starts` deduplication

---

## Shipped · v1.9.0 — "Focused Distribution & Multi-Registry Launch" ✅

*Goal: Publish the dual-core (External CLI/ACP + Host-Native Cheap Subagent) release to the top 3 high-ROI channels after resolving global registry naming.*

- [x] **Multi-Registry Manifests & Namespace Decision (`#13`, PR #95)**: resolved global registry slug (`io.github.JazzuLu/agent-offload`, `JazzuLu/agent-offload`, `jazzulu-agent-offload`), added zero-dep deterministic `ZIP_STORED` MCPB packager (`scripts/build_mcpb.py`), standardized `SKILL.md`, `.claude-plugin/marketplace.json` + `.claude-plugin/plugin.json`, and Official MCP Registry `server.json`
- [x] **CLI-First Skill Launch on `skills.sh` (`#14`, PR #96)**: verified live `npx skills add JazzuLu/agent-offload` listing (`https://skills.sh/jazzulu/agent-offload/agent-offload`), remediated live Snyk `E004`/`W011`/`W013` findings in `SKILL.md`, and updated bilingual READMEs
- [x] **Official MCP Registry & Claude Code Marketplace Live Launch (`#15`, `p2`)**: automated GitHub Actions OIDC (`id-token: write`) `mcp-publisher` publishing (`publish-mcp.yml` + `release.yml`) for `io.github.JazzuLu/agent-offload` (`v1.9.1` `.mcpb`) and verified Claude Code Marketplace / multi-host install snippets
- [x] **Auto Update Check & Per-Invocation Update/Restart Reminder (`#82`, PR #89, shipped in `v1.8.1`)**: `docs/specs/auto-update-check.md` + leaf `scripts/update_check.py` (cache-only `<2ms` hot path, redirect-only strict 3-part SemVer anti-prompt-injection probe, zero-daemon daemon-thread / `spawn_detached_worker` async refresh, unresolved symlink-flip restart detection, compact `⚡ AO:` receipt segment + structured MCP JSON `update_notice` + `doctor`/`show`/`update`/`ui` integration, AST-enforced `pre_tool_guard.py` exclusion)

---

## Shipped · v1.10.0 — "Subscription Quota UX, Stall Guard, Attribution Funnel & Community Hardening" ✅

*Goal: Incorporate real-world multi-model community feedback and external user issues — protecting flagship subscription quotas, halting cheap-worker stall loops, visualizing per-scene/task-chain attribution, upgrading host-native `init-host` ergonomics, decomposing `runner.py`, and shipping safe one-click uninstall.*

- [x] **In-Run Stall & Repeat-Failure Detection (`#108`, PR #123)**: `pi_guard_ext.ts` + `stream_parser.py` `InRunStallMonitor` escalating repeat identical failures (`N=3`) and zero-progress loops (`M=4`) via `[STALL_DETECTED: ESCALATE_TO_BRAIN]` without false-firing on slow commands or multi-slice code reads
- [x] **Subscription/Free Billing Modes & Low-ROI Signals (`#109`, PR #124)**: optional `billing: subscription|free|api` on both Brain reference and per-worker/pool bindings, quota-first receipts/stats/UI, anti-double-planning `exec` brief guidance, and non-blocking `low_roi` tagging
- [x] **Per-Scene & Task-Chain Attribution Funnel (`#110`, PR #125)**: `offload.py stats --breakdown [--json]` + zero-dep pure HTML/CSS/SVG Scene Attribution Funnel and `session_key`/`handoff_from` Task Chains drawer in `scripts/ui.py` (shareable SVG/PNG export explicitly deferred)
- [x] **One-Click Uninstall (`#115`, PR #120)**: leaf `scripts/uninstaller.py` + `offload.py uninstall` / `install.sh --uninstall` / `install.ps1 -Uninstall` with `--dry-run`, `--purge`, `--host`, `.bak` backups, and dev checkout protection
- [x] **Host-Native Ergonomics & `runner.py` Decomposition (`#111`–`#114`, PRs #116, #119, #121, #122)**: Cursor User Rules flow (`v1.9.3`), repeatable `--scene-model` cross-family native review, low-latency `--hook-profile subagent-only` + `--dry-run`, and 3 new leaf modules (`stream_parser.py`, `setup_wizard.py`, `worktree.py`) with a `130 KB` `runner.py` architecture gate
- [x] **Docs & Official Recipes (`#107`, PR #118)**: mid-session `effort`-switch KV-cache invalidation warning, Recipes A & B, and explicit web-chat reverse-proxy non-goal

---

## Shipped · v1.11.0 — "Routing Intelligence, Empirical Beta Scoring, Virtual Route Groups & Transparent Receipts" ✅

*Goal: Turn routing calibration into a durable moat — formalizing the 2×2 Brain-Worker boundary, eliminating naive score inflation with a decayed Beta posterior, supporting model gateways as first-class `route_groups`, systematizing two-class fallback, surfacing readable localized receipts, and enabling safe Brain-assisted cold-path tuning.*

- [x] **Canonical Routing Spec & 2×2 Anti-Hoarding Guards (`#130`, PRs #133, #134, #136)**: `docs/specs/routing-intelligence.md`, cross-platform `classify_shell()`, `shell_explore_burst`, edit-only `l0_drift` + `edit_burst` dedupe, lockless `last_offload_<sha>.ts` MCP/CLI reset, Tier-0 `AGENT_OFFLOAD_DEPTH` exemption, lazy `backends`/`host_compiler` hook startup, and compact `AGENTS.md` (`<= 2,200` chars) + `SKILL.md` §2×2 matrix
- [x] **Readable Localized `⚡ AO:` v2 Receipts & Privacy Switches (`#129`, PR #135)**: `receipt` (`style: v1|v2`, `mode: compact|verbose`, `lang`, `redact_targets`) & `telemetry` (`local_learning`, `community_opt_in=false`) switches, single-receipt batch fix, `run=<id>` footer, and hook-observed direct tool ratio in `stats` (`n/a` under `subagent-only`)
- [x] **Empirical Beta Scoring, Top-Level `route_groups` & Two-Class Fallback (`#131`, PR #137)**: leaf `scripts/routing_scores.py` (14-day decayed Beta posterior, `scene@gray`, anti-rubber-stamp review scoring, lockless rework folding), fail-closed `route_groups` (`"group:<id>"`, `[FLAGSHIP_LEAK_DETECTED]`, 30% drift share, `[COUNCIL_FAMILY_UNVERIFIED]`), Class A availability cooldowns + same-gateway skip + opt-in Class B `auto_same_tier` demotion with canary recovery, plus `scores`/`feedback` CLI
- [x] **4-Band Baseline Rubric & Cold-Path `inventory`/`tune` (`#132`, PR #138)**: `docs/routing-baseline.md`, leaf `scripts/routing_tune.py`, sanitized offline `inventory --json` + SPOF diagnostics, and CAS/TTY-gated `tune --validate|--apply|--rollback`

---

## Shipped · v1.12.0 — "Zero-Dependency Bilingual Docs Portal & Automated SSOT Sync" ✅

*Goal: Launch a live bilingual project portal (`https://jazzulu.github.io/agent-offload/`) with zero external build dependencies and automated CI SSOT synchronization on every feature merge and tag release.*

- [x] **Zero-Dependency Bilingual Docs Portal (`#17`, PR #146)**: pure Python 3.10+ stdlib leaf `scripts/build_portal.py` compiling 10 deterministic EN/ZH pages (Landing, Docs, 2×2 Routing & Compatibility Matrix, Changelog, Roadmap) directly from repo SSOTs (`plugin.json`, `CHANGELOG.md`, `ROADMAP.md`, `SKILL.md`, `docs/routing-baseline.md`, `scenes/*.md`, `agents.json`, `hooks/`, `docs/assets/*.png`) with fail-closed `--check` link/HTML/XSS auditing and `.mcpb` runtime exclusion
- [x] **Automated GitHub Pages & PR CI Sync (`#18`, PR #146)**: OIDC `.github/workflows/pages.yml` (`actions/deploy-pages@v4`) triggered on `main` pushes and `v*` tag releases (zero `gh-pages` branch clutter) + 4-platform `build_portal.py --check` PR gate in `test.yml`

---

## Shipped · v2.0.0 — "Plugin Micro-Kernel, Bilingual Marketplace, Built-in Role Pack & Multi-Role Review Committee" ✅

*Goal: Ship a 100% stdlib, 100% v1.x-compatible plugin micro-kernel (M1 + M2) — typed registry & lockfile, bilingual marketplace, local Plugins Center, thin transport dispatcher, and an 8-role multi-role review committee — without breaking CLI or MCP callers.*

- **M1 — Plugin Micro-Kernel & Marketplace**
  - [x] **Plugin Registry, Lockfile & CLI Lifecycle (`#207`)**: strict-leaf `scripts/plugin_registry.py` (`platform_io` only) with `ao-plugin.json` validation, full-tree SHA-256 `plugins-lock.json` verify-on-exec (symlink/hardlink rejection), AST hot-path ban (`pre_tool_guard.py` `<20ms`), and `offload.py plugin` lifecycle (`list`/`search`/`info`/`on`/`off`/`preset`/`add`/`rm`/`dump`/`validate`) plus uninstaller `--purge`
  - [x] **Canonical Typed Registry (`#208`)**: 23 canonical `builtin/*` + `official/*` typed manifests, deterministic `scripts/build_registry.py` compiler & CI schema gate, and `.mcpb` inclusion
  - [x] **Bilingual Public Plugin Marketplace (`#209`)**: `/plugins/` & `/zh/plugins/` portal pages plus 10 SSOT plugin reference docs via `scripts/sync_docs_ssot.py`
  - [x] **CSP-Hardened Local Plugins Center (`#210`)**: per-request cryptographic nonce CSP in `scripts/ui.py`, zero inline `onclick=` handlers, `textContent`-safe DOM, local built-in role/plugin toggles, and a CLI-gated install modal
- **M2 — Thin Dispatcher & Built-in Role Pack**
  - [x] **Manifest-Derived Connectors/Hosts & Thin Transport Dispatcher (`#211`)**: `KNOWN_BACKENDS`/`SUPPORTED_HOSTS` derived from `registry/plugins/builtin/*.json`, integrity-verified `resolve_transport_dispatch()` for `plugin:<id>` (fail-closed on lockfile path escape, SHA mismatch, and Tier-2 `stdio-rpc` until M3), MCP `backend` schema held under `<3,600` chars, `runner.py <= 130KB` on LF & CRLF, and both `grok` SSOT drift sites fixed
  - [x] **8-Role Built-in Role Pack & Shared-Round Multi-Role Committee (`#212`)**: `builtin/ux-ui-reviewer`, `builtin/pack-spec-review`, `--role` alias with `plugin off` enforcement, and shared-round `council.py` (`--roles` / `--pack`, hard cap `max_rounds=2`, heterogeneous `review_pool`, strict `access=read && trust=read`)
- [x] **Composable Scene Packs (`#10`, superseded)**: the original one-command Markdown scene-pack install is superseded by the v2.0.0 plugin micro-kernel (`#207`–`#212`) and extended Marketplace role packs (`#218`)

---

## Shipped · v2.1.0 (M3) — "Tier-2 RPC, Linked Human-Approval Resume, Plugin Dev Kit & Official Connectors" ✅

*Goal: Open Tier-2 `stdio-rpc` plugin execution and linked `needs_input` resume under strict empty-env & SHA-256 guardrails, ship the Plugin Dev Kit, and publish the first standalone official connectors outside core.*

- [x] **Linked `needs_input` Resume & TTY Human-Approval Gate (`#213`, PR #227)**: linked parent→child job resume (`offload.py resume` + MCP `clarification`-only `resume_from_job`), fail-closed TTY-only `[HUMAN_APPROVAL_REQUIRED]` gate, SSRF-hardened `validate_action_url`, and kind-aware amber pause card in `scripts/ui.py`
- [x] **Leaf Tier-2 stdio JSON-RPC, Outbound Exfil Guard & Slash-Safe Scores (`#214`, PR #228)**: leaf `scripts/plugin_rpc.py` (`env={}` allowlist, verify-on-exec `tree_sha256`, interpreter/script containment, 5-method `PipeStreamPump`, sidecar `.lock` circuit breaker), `handoff.py` outbound exfil guard & inbound nonce `handoff_capsule`, and `~`-encoded plugin keys in `routing_scores.py`
- [x] **Plugin Dev Kit, Verified Tarball Install & Official Plugins Monorepo (`#215`, PR #229–#230)**: `scripts/plugin_devkit.py` (`plugin scaffold`, `validate --conformance`, read-only `doctor`), standalone [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins) (`v0.1.0`: `official/magpie-bridge` & `official/grok-bot`), monorepo `//subdir@sha` & dual SHA-256 HTTPS tarball install, and Marketplace `preview` promotion

---

## Shipped · v2.2.0 (M4) — Wave-2 Personal Agents, Extended Role Packs & Layer-2 Ratings ✅

*Goal: Ship Wave-2 cloud Personal Agents (closing `#16`), Magpie-inspired standalone plugins, extended Marketplace role packs, and zero-ops Layer-2 ratings. Native scoped-write and MCP Tasks stay deferred until their host boundaries are mechanically verified.*

- [x] **Pre-M4 feasibility spike (`#216`, PR #234)**: Magpie standalone plugin candidates, Muse / Gemini App / Hark feasibility, and Option A GitHub Discussions Layer-2 ratings architecture
- [x] **Wave-2 Personal Agents (`#217`, closes `#16`, PR #235)**: shipped `official/muse`, `official/gemini-app`, `official/pack-free-quota-personal-agents`, and the Hark evaluation (`agent-offload-plugins@v0.2.0`)
- [x] **Extended Marketplace Role Packs & Layer-2 Ratings (`#218`, PR #237)**: shipped `official/websearch` + 4 extended declarative role packs (`agent-offload-plugins@v0.3.0`), 33-plugin registry, and `scripts/sync_ratings.py` (`provider: "github-discussions"`)

---

## Shipped · v2.3.0 — "Seamless Background Auto-Upgrade, Plugin Auto-Updates & Web UI Policy Controls" ✅

*Goal: Deliver near-invisible, fail-open background upgrades for both core and installed external plugins with zero resident daemon, strict zero-trust security boundaries, bilingual one-time post-upgrade notices, and local Web UI policy controls.*

- [x] **Seamless Background Auto-Upgrade & One-Time Post-Upgrade Notice (`#128`, PR #241)**: strict-leaf `scripts/auto_upgrade.py`, non-blocking `platform_io.try_file_lock`, clean default-branch `git pull --ff-only` guard, `SHA256SUMS.txt` + peer-IP SSRF-hardened atomic tarball/symlink swap with rollback & crash recovery, `update_check.mode` (`auto|notify|off`), and combined `restart_required` → one-time `just_upgraded` notice lifecycle
- [x] **Safe Remote Plugin Auto-Upgrade & Web Dashboard Policy Switches (PR #242)**: remote registry-backed `plugin_registry.update_plugin()` with dual SHA-256 verification & fail-closed privilege-escalation/yank blocking, `update_check.plugins_auto_update` with independent backoff & merged core+plugin notices, and CSP-hardened `POST /api/update/prefs` controls in `scripts/ui.py`

---

## Shipped · v2.4.0 — "Opt-In Native `ao-exec` Scoped-Write Enforcement" ✅

*Goal: Deliver opt-in host-native scoped-write execution (`--include-exec`) backed by mechanical Layer-2 `PreToolUse` path/shell enforcement and Layer-3 `SubagentStop` snapshot auditing without weakening read-only native guarantees.*

- [x] **Opt-In Native `ao-exec` Scoped-Write Enforcement (`#80`, PR #244)**: opt-in `--include-exec` compilation for Cursor, Claude Code, and Codex (requiring `--hook-profile full`), mandatory `Owned files:` allowlists + parallel-write overlap blocking, per-`agent_id` `PreToolUse` path/verification-shell enforcement (blocking symlink escapes, shell wrappers, dangerous env overrides, nested offloads), and lazy `snapshot.py` Layer-3 `SubagentStop`/`PostToolUse` diff audit

---

## Shipped · v2.5.0 — "Local Dashboard 13-PorscheChalk Visual Alignment, Portal Sync & SSOT CLI Drift Guard" ✅

*Goal: Align the local dashboard and docs portal with the official 13-PorscheChalk system, fix drawer overflow, sync marketplace/theme/CLI SSOT, and lock docs against mechanical drift.*

- [x] **13-PorscheChalk Local Web Dashboard, Drawer Overflow Fix & Bundled Catalog Fallback (`#251`, PR #253)**: aligned dark/light palette, architectural grid, carmine checkbox accent, and `ao•` brand mark; eliminated `#detail-drawer` horizontal overflow; added read-only bundled `registry/dist/index.json` fallback; refreshed sanitized EN/ZH dashboard screenshots
- [x] **Portal Marketplace KPI/Copy Alignment, Landing v2.4+ Highlights & Cross-Page Nav/Theme Sync (`#250`, PR #254)**: live official plugin count (10) & dynamic SSOT role count (12), cleared stale `M3+` / `provider: "none"` copy, landing card `07`, desktop+mobile Plugins nav, and unified `starlight-theme` ↔ `ao-theme`
- [x] **CLI Reference Parity, `offload.py ui` Port `8765` Docs, 8-Scene Sidebar & Mechanical Drift Guard (`#249`, PR #252)**: documented `http://127.0.0.1:8765` and `--host`/`--port`/`--cwd`/`--no-open`, removed hallucinated flags, synced Starlight sidebar & bilingual READMEs to all 8 scenes, and added AST/loader drift-guard tests

---

## Shipped · v2.6.0 — "Local Web Dashboard v2 Redesign" ✅

- [x] **4-Tab IA, Real Pagination, Diff-Only Polling & A11y (`#256`, PR #257)**: split the local `127.0.0.1:8765` dashboard into `Overview / Activity / Plugins / System` with zero dev-spec numbers, 15/page pagination over 500-event snapshots, `.pill-group` vertical spacing, structured Role Pool cards, semantic Toggle Switches, inline 2-click confirm resets + Toast, Drawer focus trap, full EN/ZH i18n parity, and refreshed v2.6 screenshots

---

## Shipped · v2.7.0 — "Local Dashboard Component Craft & Plain-Language Tooltips" ✅

- [x] **Pure CSS Progress Bars, Custom Popover Menus, Plugin Chips & Global Tooltips (`#259`, PR #260)**: eliminated stretched SVGs and raw native `<select>` dropdowns in `scripts/ui.py`, added live-count Plugin category chips + 3-way preset segmented control, unified `32px` control heights, single-line Audit rows, safe inline `<code>` rendering, Drawer copy buttons, plain-language copy, and viewport-clamped `?` Tooltips

---

## Shipped · v2.8.0 — "Living Gravity Portal v5 & Single-Instance Auto-Start Local UI" ✅

- [x] **Living Gravity Portal v5 & Local UI Daemon (`#269`, `#270`, PRs #269, #271)**: unified `agentoffload.dev` v5 Living Gravity Theater + Marketplace/Docs, upgraded local dashboard visual system, and added zero-dep single-instance detached `ui_service` (`ui_daemon.json`, idle watchdog, `/api/health`, `/api/ui/prefs`, `/api/ui/stop`)

---

## Shipped · v2.9.0 — "Local Web UI Interactive Control Plane & Mobile Redesign" ✅

*Goal: Upgrade the local `127.0.0.1:8765` dashboard from a passive ledger into a human-first Control Plane across desktop and `<640px` mobile / IDE narrow side-panels (`docs/specs/local-ui-control-plane.md`).*

- [x] **5-Tab Control Plane, Model Switching, 👍/👎 Scoring Loop & Mobile Redesign (`#273`, PR #276)**: `Overview / Models & Routing / Activity / Plugins / System` 5-tab IA, Overview Action Center + `hook_observed_direct_ratio` + per-model/per-repo breakdown + 3-step empty-state onboarding, Role Pool primary/reorder/bind/2s smoke probe + `quality_demotion` switch, Empirical Scorecard + Reset/Unblock, Route Groups + Scenes Catalog, inline/drawer 👍/👎 user feedback loop, and `<640px` mobile bottom-bar / card-list / bottom-sheet / `40px+` touch redesign

---

## Shipped · v2.10.0 — "Simplicity Without Losing Depth: Modular UI, 4-Tab + Gear Sheet, Simple/Expert Dual Mode & SVG Iconfont" ✅

*Goal: Compress cognitive load to 3-second comprehension and 1-action workflows while splitting the 6.5k-line `ui.py` monolith into clean flat stdlib modules (`docs/specs/ui-simple-yet-deep.md`).*

- [x] **Modular 4-File Split, 4-Tab + Gear Settings Sheet, Simple/Expert Models, Zero-Emoji SVG Iconfont & `<=720px` Narrow-Pane UX (`#279`, PR #280)**: split `scripts/ui.py` into `ui.py` / `ui_snapshot.py` / `ui_control.py` / `ui_template.py`, replace every emoji with an offline SVG `<symbol>` iconfont sprite, compress Overview to Verdict Hero + 4 clean KPIs + Recent Activity, default Models to 3 plain-language intent cards with 2-line per-scene truth behind an Expert Mode toggle, move System to Header Gear sheet, and unify `<=720px` mobile & IDE side-panel layout

---

## Shipped · v2.11.0 — "Scalable Left-Sidebar App Shell & Strict 8px Spacing System" ✅

- [x] **Left-Sidebar App Shell, 8px Spacing Rhythm & Mobile Slide-In Drawer (`#282`, PR #283)**: replaced horizontal top tabs with a `236px` grouped left sidebar (collapsible `64px` rail / auto tablet rail / `<=720px` slide-in drawer + 4-tab bottom bar), enforced uniform `20px` flex gaps and aligned `1180px` page canvas, and fixed Expert Mode toggle track/knob

---

## Shipped · v2.12.0 — "UI Functional Reliability, Topbar/Rail Polish & Unified Table Filter/Sort" ✅

- [x] **3s-Poll Reset & Active-Pool Verdict Fix, Topbar Lang/Theme + 64px Rail Micro-Badges & All-Table Search/Filter/Sort (`#285`, `#286`, `#287`, PR #288)**: JS-state 2-click arming + poll pause + `refreshSeq` guard, active-pool filtering for Overview Verdict & sidebar badges, topbar `#theme-toggle`/`#lang-toggle`, centered 64px rail micro-badges, and zero-emoji SVG clickable column sorting + search/filter across all 9 dashboard tables
- [x] **v2.12.1 & v2.12.2 — Responsive Polish & Tokenless Loopback Entry (`#290` PR #291, `#293` PR #294)**: mobile drawer & 390px/420px zero-overflow fixes, full ZH backend/scene localization, tokenless loopback `GET /` entry (`127.0.0.1`/`::1`, `Sec-Fetch-Site != cross-site`), and persistent `HttpOnly; SameSite=Strict` session cookie

---

## Shipped · v2.13.0 — "Deterministic Hot Path, 4-Channel SLO Diagnostics & Real Diagnose & Fix Control Plane" ✅

*Goal: Replace heuristic hot-path demotion with declarative scene pins & timeouts, introduce a 4-channel cold-path SLO engine with lossless target identity, and turn Web UI `Smart Optimize` into a real TOCTOU-locked preview-then-apply Diagnose & Fix control plane (`docs/specs/routing-slo-and-control-plane.md`).*

- [x] **Deterministic Hot Path, 4-Channel SLO Engine & Diagnose & Fix Control Plane (`#296`, PR #297)**: `routing_pins.<scene>` prepend with pool backup preservation, declarative `timeouts` + `route_groups.<id>.min_timeout_sec`, leaf `routing_health.py` & `routing_slos.py` 4-channel (`safety`/`availability`/`contract`/`integrity`) diagnostics with non-destructive `reset_after_ts` watermarks, lossless `make_target_key()` via `catalog.parse_model_ref()`, and `GET /api/optimize/plan` + `POST /api/optimize/apply` (`plan_hash` CAS, HTTP 409)
- [x] **v2.13.1 — Snapshot `quality_demotion=off` & Role Pool SLO Ranking (`#299`, PR #299)**: preserved `quality_demotion="off"` on snapshot refresh and scoped Role Pool SLO badges with proven `healthy` ranked ahead of `warming_up`

---

## Shipped · v2.14.0 — "Conflict-Safe Auto-Optimization Control Plane, In-Agent CLI Parity & `needs_input` Lifecycle" ✅

*Goal: Unify CLI and Web UI optimization under a single lock hierarchy with billing-tier safety gates, append-only audit journaling, surgical 3-way conflict-safe rollback, and a complete `needs_input` dismiss/stale lifecycle (`docs/specs/v214-auto-optimize-and-job-lifecycle.md`).*

- [x] **Conflict-Safe Auto-Optimization Control Plane & In-Agent CLI Parity (`#301`, PR #303)**: strict-leaf `scripts/routing_optimizer.py` + `offload.py optimize` (`--plan`/`--apply --hash`/`--history`/`--rollback`/`--mode`), three-mode `optimization.mode` (`notify`/`auto`/`off`) with explicit billing-tier safety gates, unspoofable TTY vs agent authority (`AGENT_OFFLOAD_DEPTH>=1` blocked), unified `config.json.lock` + re-entrant `file_lock()`, append-only `optimization_history.jsonl` + surgical 3-way conflict-safe rollback (`409` / `keep_current` / `force`) with 14-day suppression tombstones, and Web UI history/conflict drawer
- [x] **Async Job `needs_input` Lifecycle & Ghost Badge Fix (`#302`, PR #303) + v2.14.1 (`PR #305`)**: `updated_epoch` + `parse_job_ts()`, 24h stale decay (`is_stale_needs_input`), `dismiss_job()` / `dismiss_stale_jobs()` (`[JOB_DISMISSED]`), `cancel --stale`, CSRF-protected dismiss endpoints & UI controls, and explicit `Failed & Stopped` filter excluding already-resumed `needs_input` parents

---

## Shipped · v3.0.0 — "Local/Remote Dual-Mode Web UI & Full Configuration Center" ✅

*Goal: Unlock safe remote/mobile access to the local dashboard with context-aware privilege gating (inspired by Magpie) and complete visual configuration coverage (`docs/specs/v300-dual-mode-ui-and-config-center.md`).*

- [x] **Local vs Remote Dual-Mode Web UI & Dynamic Privilege Gating (`#308`, PR #311)**: loopback-only by default; opt-in `--lan` / `--tls-cert` + `--tls-key` (TLS >= 1.2 + SHA-256 cert pinning) / high-entropy `AGENT_OFFLOAD_WEB_KEY` & `ui_web_key` / reverse-proxy `AGENT_OFFLOAD_WEB_URL` + `--trust-proxy` + bot-safe 5-min `?ticket=` mobile bootstrap link & `rotate-key` instant revocation; unspoofable `local`/`remote` classification + declarative `ENDPOINT_POLICY` automatic privilege lock & recursive remote redaction
- [x] **Full Backend, Policy, Budget & Diagnostics Workbench (`#309`, `#310`, PRs #312, #313)**: strict-leaf `ui_workbench.py` for API (env-only secrets) & ACP setup (`custom` CLI-only), 6-tier RO matrix badges, isolated read-only Playground / A-B compare (atomic budget reservation, remote pure-HTTP `api` only), multi-workspace `guard_policy` & globs + `stall_guard`/cooldown/budget editors, live coalesced `doctor` panel, `clarification` in-UI resume (`approval`/`auth_login`/`captcha` permanently CLI-only), plugin billing/trust filters & Layer-2 ratings, and Update Snooze

---

## Shipped · v3.1.0 — "Upstream Anomaly Attribution & Anti-Flapping Optimizer Gates" ✅

*Goal: Distinguish transient network/gateway glitches, account/quota limits, suspected silent model substitution, upstream quality degradation, and scene-isolated task-capability mismatches from local telemetry without false-positive thrashing (`docs/specs/upstream-anomaly-attribution.md`).*

- [x] **Upstream Anomaly Attribution Engine & Control-Plane Integration (`#278`, PR #315)**: strict-leaf `scripts/routing_attribution.py` (5 probabilistic classes, disjoint baseline/recent splits, `>=3` defect floor, now-anchored burst windows, completed-run per-turn token normalization, secret-redacted `audit.py` error/fallback persistence), optimizer anti-flapping gates (`suppress_swap`, broken-gateway backup filter, `suppress_same_pool`, `require_human`, `scene_scoped_only`), `doctor.check_upstream_anomalies()`, sanitized `inventory --json`, remote IPv6/internal-gateway URL hashing, localized Web UI anomaly badges, and real-browser `ego-browser` TestLoop UI fixes

---

## Shipped · v3.2.0 — "Bidirectional Remote CLI Peer Offload & Ecosystem Polish" ✅

*Goal: Enable symmetric peer-to-peer CLI worker offloading across user-owned machines without exporting accounts, cookies, or provider credentials (`docs/specs/v320-peer-offload-and-polish.md`).*

- [x] **Bidirectional Peer-to-Peer Remote CLI Offload (`#317`, PR #319)**: strict-leaf `scripts/peer_offload.py`, opt-in `offload.py serve` (SHA-256 peer auth, anti-loop, capability allowlist, L2 sandboxed patch diff boundary, flagship block, atomic `peer_quota.json`) + symmetric `backend="remote"` / `peer:<id>` consumer integrated into `role_pool`, `routing_scores`, outage fallback, and Web UI Peer cards (`POST /api/peers/probe`)
- [x] **Council Visual Diff, 4-Host Setup Builder, Storage Hygiene, Cmd+K & SVG ROI Card (`#318`, PR #320)**: strict-leaf `scripts/ui_polish.py`, `council.py` summary audit events + side-by-side Council Visual Diff drawer, read-only 4-host status + interactive `init-host` command builder, active-job/cache-safe `POST /api/storage/cleanup`, allowlisted remote-redacted `GET /api/config/export`, fail-closed `POST /api/config/restore-backup` (`custom.cmd` & raw-secret blocked, journaled under `config.json.lock`), `Cmd+K` palette, and zero-leak inline SVG ROI card

---

## Shipped · v3.2.1 — "Audit State-Root Parity & Bilingual README/Portal Refresh" ✅

- [x] **Audit State-Root Parity & Missing-Home Fallback (PR #325)**: aligned `audit.resolve_audit_path()` to `platform_io.default_state_root() / "audit.jsonl"` (honoring `AGENT_OFFLOAD_STATE_ROOT`) and added the missing-home tempdir fallback matching `backends.default_state_root()`
- [x] **Comprehensive Bilingual README, Portal SSOT & Visual Refresh (PR #324)**: added dedicated Plugin System & Marketplace documentation, refreshed v2.3–v3.2 coverage across EN/ZH READMEs and `sync_docs_ssot.py`, and updated 4 sanitized v3.2 visual assets (`architecture.png`, `guardrails-demo.png`, `dashboard.png`, `dashboard-zh.png`)
- [x] **Lint & Re-Export Hygiene (PR #323)**: removed unused imports and marked intentional `jobs.py` re-exports

## Next · Deferred Backlog
- [ ] **Mira Plugin Package (`#127`, `p2`)**: package `agent-offload` for Mira workspace distribution
- [ ] **Native MCP Tasks bridge (`#11`, `p2`)**: bridge file-backed async jobs to `io.modelcontextprotocol/tasks` once major hosts reach GA parity

---

## Anti-Roadmap (Explicit Non-Goals)

To keep `agent-offload` fast, auditable, and instant to adopt on any harness, we deliberately **will NOT build**:
- Third-party Python/Node runtime dependencies (keep core 100% stdlib)
- Always-on 24/7 chat/worker orchestration daemons, systemd supervisors, or cron/heartbeat schedulers (note: `offload.py ui` defaults to a lightweight loopback `127.0.0.1:8765` single-instance viewer with opt-in remote auth, while all CLI/MCP/Tier-2 plugin workers remain strictly ephemeral per-turn subprocesses)
- IM/chat bridges (WhatsApp / Telegram / Slack / WeChat gateways)
- Docker-per-session / Secure VM sandboxes
- Vector databases or cloud-synced memory silos

---

## Self-Iteration (RSI) Dev Protocol

Because `agent-offload` is actively used to develop itself, editing the live plugin checkout in-place risks circular breakage (a half-edited `pre_tool_guard.py` or `offload.py` breaks the very tool you're using, and a running stdio MCP server holds old bytecode until host restart).

**Always use Blue-Green Worktree Development:**
1. **Keep `main` permanently green:** Point your live plugin symlink (`~/.gemini/config/plugins/agent-offload`) at the clean `main` checkout. Never edit it mid-flight.
2. **Develop in an isolated worktree:** Create a dev worktree via `git worktree add ../agent-offload-dev -b feat/<milestone>` (or an `orca` child worktree). Use your live stable `agent-offload` to edit, test, and `review-diff` inside `../agent-offload-dev`.
3. **Promote atomically:** Only after `python3 -m unittest discover -s tests -v`, `review-diff`, and a live smoke test pass in the dev worktree:
   - Check off `[x]` in `ROADMAP.md`
   - Merge to `main` & push
   - Remove the dev worktree (`git worktree remove ../agent-offload-dev`)
   - Restart your host MCP server so it loads the new release cleanly
