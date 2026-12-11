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

## Next · v1.6.0 — "Slimdown, Trust & Concurrent MCP"

*Goal: Deliver a focused, shippable release that cuts standing Brain context tax (`CLI-First <800 tok`; `Slim 3-tool MCP ~1,450 tok`), hardens scene protocols & SHA-256 zero-trust boundaries, closes POSIX snapshot/parallel-write gaps, eliminates circular `offload` imports, and ships concurrent 3-tool MCP (`BREAKING` on MCP only; CLI 100% backward-compatible).*

- **Scene Protocols, Zero-Trust & Observability**
  - [ ] **Scene Protocol Upgrade & SHA-256 Zero-Trust Project Scenes (`#45`, `p0`, co-ships with `#37`)**: de-empower `review-diff` (remove `VERDICT` veto) + dedicated `=== ROUND 2 ===` follow-up prompt; `[VERIFIED]`/`[INFERRED]` claim tags + mechanical cited-path post-check (`[UNVERIFIED_PATH]` downgrade for nonexistent `path:line`); new `check-plan` scene; default-deny all `.agent-offload/scenes/*.md` unless explicitly pinned by canonical path + per-file SHA-256 hash (`offload.py trust-repo`)
  - [ ] **Tool-Dependent API Guard & Council Parser Hardening (`#37`, `p1`, co-ships with `#45`)**: reject tool-less `backend="api"` on tool-dependent read scenes (`requires_tools`) and harden `council.py` severity synthesis for de-empowered review outputs
  - [ ] **Observability Honesty (`#46`, `p1`)**: track explicit `wasted_usd` on failed/timed-out/violated runs and mark backends without token telemetry as `unmetered` in `budget.py` & Web UI
  - [ ] **Pi Guard Hardening & Tiered RO Matrix (`#25`, `p1`)**: normalize Windows path separators, enforce `exec` write-scope & expanded bash/credential denylist in `pi_guard_ext.ts`, and replace blanket `Mechanical Read-Only Guard: Yes` README claims with accurate tiered enforcement (**OS sandbox** / **Runtime hook** / **CLI plan** / **Post-run audit**)
- **CLI-First Entry & Standing Context-Tax Slimdown**
  - [ ] **Self-Describing `offload.py show`, Slim Rules & CLI-First Mode (`#47`, `p0`)**: dynamic `offload.py show` entrypoint, compress always-on `rules/AGENTS.md` to `<=2,200 chars` (~550 tok, CI-tested), transparently disclose on-demand `SKILL.md` cost, and ship zero-MCP `CLI-First` install mode with shell allowlist & long-task `start/status` guidance
- **Workspace Snapshots, Isolated Write Gate & Core Decoupling**
  - [ ] **POSIX Workspace Snapshots & Optional `--worktree` Gate (`#49`, `p1`)**: `git --no-optional-locks`, non-git `os.walk` snapshot fallback, target-file-level dirty check, per-task diff verification on parallel writes, and opt-in `--worktree` + `--verify-cmd` clean-copy verification (keeping fast in-place `exec` as default)
  - [ ] **Eliminate Circular `offload` Imports & Extract `runner.py` (`#38`, `p1`)**: break all 10 reverse `import offload` sites enforced by an AST CI test, extract leaf `job_store.py` & `runner.py`, migrate all 60 `patch.object(offload, ...)` tests cleanly (zero silent false-greens), and deduplicate MCP/CLI snippet generation
- **Concurrent & Ultra-Slim Optional MCP**
  - [ ] **Concurrent Threaded MCP + Clean-Break 9→3 Tool Slimdown (`#27`, `p1`, `breaking` on MCP; CLI unchanged)**: bounded `ThreadPoolExecutor` stdio JSON-RPC dispatch + `notifications/cancelled` + pre-flight hard-budget reservation; collapse 9 tools to `offload` (`run` + `fast` + `async: true`), `offload_batch`, and `offload_job(action, job_id)` (`<3,600 chars` schema snapshot test; no legacy shim)

---

## Planned · v1.7.0 — "Native Windows & ACP Runtime"

*Goal: Land both OS/protocol substrate upgrades cleanly on top of v1.6.0's decoupled `runner.py` with dedicated platform & live-agent validation.*

- [ ] **Native Windows Substrate & CI (`#26`, `p1`)**: `scripts/platform_io.py` (`fcntl`/`msvcrt` locks, retry `atomic_replace`, thread+queue pipe pump replacing `selectors`, Windows-safe `jobs.py` liveness/detach/tree-kill eliminating `os.kill(pid,0)` / `SIGKILL` / `start_new_session=True`, `.cmd`/`.bat` long-prompt temp-file spill) + `windows-latest` CI
- [ ] **Stdlib ACP Worker Adapter (`#9`, `p1`)**: `docs/specs/acp-adapter.md` + `scripts/acp_client.py` + declarative `agents.json` (`model_control: "acp_set_model" | "cli_flag" | "none"`) with **read-back model ID verification**, hard-cap fail-closed enforcement, Layer-2 `session/request_permission` interception, and live smoke tests against 1–2 real ACP agents

---

## Planned · v1.8.0 — "Focused Distribution & Cursor Hook"

*Goal: Publish the stabilized v1.6/v1.7 interface to the top 3 high-ROI channels after resolving global registry naming.*

- [ ] **Multi-Registry Manifests & Namespace Decision (`#13`, `p1`)**: resolve global registry slug (avoiding `igorxmel/agent-offload` collision) and standardize `SKILL.md`, `.claude-plugin/marketplace.json`, and Official MCP Registry `server.json`
- [ ] **Focused Skill & MCP Launches (`#14`, `p1`; `#15`, `p2`)**: launch on `skills.sh`, Official MCP Registry, and Claude Code Marketplace first
- [ ] **Cursor Hook Adapter (`#28`, `p2`)**: add Cursor `PreToolUse` payload normalization and `hooks/cursor.json` (keeping Balanced fail-open default)

---

## Backlog · v2.0.0 — "Scene Ecosystem, MCP Tasks & Signal-Gated Portal"

*Goal: Expand user-level composable scene workflows, adopt native MCP Tasks at GA parity, and gate external portal work on real community demand.*

- [ ] **Composable Scene Packs (`#10`, `p1`)**: one-command install of curated Markdown scene packs into user-level `~/.config/agent-offload/scenes/` (or SHA-256-trusted repos)
- [ ] **Native MCP Tasks bridge (`#11`, `p2`)**: bridge file-backed async jobs to `io.modelcontextprotocol/tasks` once major hosts reach GA parity
- [ ] **External Bilingual Portal & CI Sync (`#17`, `#18`, `p2`, Signal-Gated)**: build & automate external portal **only after `>= 100 GitHub stars` OR `>= 10 external issues/PRs`** (bilingual READMEs remain SSOT until then)

---

## Anti-Roadmap (Explicit Non-Goals)

To keep `agent-offload` fast, auditable, and instant to adopt on any harness, we deliberately **will NOT build**:
- Third-party Python/Node runtime dependencies (keep core 100% stdlib)
- Always-on 24/7 resident daemons, systemd supervisors, or cron/heartbeat schedulers (the optional `v1.4` `offload.py ui` dashboard is an on-demand `127.0.0.1` stdlib server, never a background daemon)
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
