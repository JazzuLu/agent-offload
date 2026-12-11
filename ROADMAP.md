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

## Next · v1.6.0 — "Architecture Slimdown, 3-Platform Core & ACP Guarded Runtime"

*Goal: Cut standing Brain context tax by ~75% (`~4,800 tok -> <800 tok` CLI-First), harden scene protocols & zero-trust boundaries, establish a true 3-platform zero-dep OS core with an acyclic 5-layer DAG, pull stdlib ACP forward with fail-closed cheap-model enforcement, and slim optional MCP from 9 tools to 3 concurrent tools before wide registry distribution.*

- **Stage 1 (`P3`) — Scene Protocol, Zero-Trust & Observability Honesty**
  - [ ] **Scene Protocol Upgrade & Zero-Trust Project Scenes (`#45`, `p0`)**: de-empower `review-diff` (remove `VERDICT` veto) + dedicated `=== ROUND 2 ===` follow-up prompt; mandatory `[VERIFIED]`/`[INFERRED]` claim tags in `research` & `independent-plan`; new `check-plan` scene; default-deny all `.agent-offload/scenes/*.md` unless explicitly allowlisted via `trusted_project_scenes` (`offload.py trust-repo`)
  - [ ] **Observability Honesty (`#46`, `p1`)**: track explicit `wasted_usd` on failed/timed-out/violated runs and mark backends without token telemetry as `unmetered` in `budget.py` & Web UI
  - [ ] **Tool-Dependent API Guard & Council Parser Hardening (`#37`, `p1`)**: reject tool-less `backend="api"` on tool-dependent read scenes (`requires_tools`) and harden `council.py` severity synthesis for de-empowered review outputs
- **Stage 2 (`P0a`) — CLI-First Entry & Standing Context-Tax Slimdown**
  - [ ] **Self-Describing `offload.py show`, Slim Rules & CLI-First Mode (`#47`, `p0`)**: dynamic `offload.py show` entrypoint, compress always-on `rules/AGENTS.md` to `<=2,200 chars` (~500 tok, CI-tested), move deep docs into on-demand `SKILL.md`, and ship zero-MCP `CLI-First` install mode in `install.sh` & `AGENT-INSTALL-PROMPT.md`
- **Stage 3 (`P2`) — 3-Platform OS Core & Acyclic Architecture**
  - [ ] **Pi Guard Windows Paths & RO Matrix (`#25`, `p1`)**: normalize Windows path separators in `pi_guard_ext.ts` and clarify per-backend read-only enforcement matrix
  - [ ] **Native 3-Platform OS Substrate (`#26`, `p1`)**: extract `scripts/platform_io.py` (`fcntl`/`msvcrt` locks + retry `atomic_replace`, thread+queue pipe pump replacing `selectors`, `killpg`/`taskkill` tree cleanup, long-prompt temp-file spill) + `scripts/snapshot.py` (`git --no-optional-locks`, non-git `os.walk` fallback, target-file-level dirty check & optional `--worktree`) + `windows-latest` CI
  - [ ] **Acyclic 5-Layer Core Split (`#38`, `p1`)**: decompose `scripts/offload.py` (`3,455 -> <800` lines) into strict `L0 -> L4` DAG, eliminate all circular `import offload` sites enforced by an AST import-direction CI test, and deduplicate MCP/CLI snippet generation
- **Stage 4 (`P1`) — ACP Guarded Runtime**
  - [ ] **Stdlib ACP Worker Adapter (`#9`, `p1`, pulled forward from v2.0)**: `scripts/acp_client.py` + declarative `agents.json` (`model_control: "acp_set_model" | "cli_flag" | "none"`) with **fail-closed cheap-model binding gate** and `session/request_permission` interception framed honestly as Defense-in-Depth Layer 2 alongside mandatory post-run snapshot checks
- **Stage 5 (`P0b`) — Concurrent & Ultra-Slim Optional MCP**
  - [ ] **Concurrent Threaded MCP + Clean-Break 9→3 Tool Slimdown (`#27`, `p1`, `breaking` on MCP; CLI backward-compatible)**: bounded `ThreadPoolExecutor` stdio JSON-RPC dispatch + `notifications/cancelled`; collapse 9 tools to `offload` (`run` + `fast` + `async: true`), `offload_batch`, and `offload_job(action, job_id)` (`<3,600 chars` schema, >68% reduction; `discover`/`setup` move to CLI)

---

## Planned · v1.7.0 — "Ecosystem Distribution & Registry Publishing"

*Goal: Publish the clean v1.6 CLI-First Skill + 3-tool MCP interface across major registries and add Cursor hook support.*

- [ ] **Multi-Registry Manifests (`#13`, `p1`)**: standardize skill, MCP, and plugin manifests for v1.6 surface
- [ ] **Skill Registries (`#14`, `p1`)**: register on `skills.sh`, DSH, WorkBuddy, ClawHub, and SkillsMP
- [ ] **MCP & Host Catalogs (`#15`, `p2`)**: list on Official MCP Registry, Smithery, Glama/PulseMCP, and Claude Code Marketplace
- [ ] **Cursor Hook Adapter (`#28`, `p2`)**: add Cursor `PreToolUse` payload normalization and `hooks/cursor.json` (keeping Balanced fail-open default)

---

## Planned · v1.8.0 — "Project Portal, Docs & Release Automation"

- [ ] **External Project Portal (`#17`, `p1`)**: bilingual Landing Page, Docs, Changelog, and Compatibility Matrix
- [ ] **CI Portal Sync (`#18`, `p1`)**: automate docs, changelog, and release-data sync on feature & tag releases

---

## Planned · v2.0.0 — "Composable Scene Ecosystem & Native MCP Tasks"

*Goal: Expand community scene workflows (zero-trust compliant) and adopt native MCP Tasks once major hosts reach GA parity.*

- [ ] **Composable Scene Packs (`#10`, `p1`)**: one-command install of community Markdown scene packs (`writing-pack`, `security-audit`, `frontend-qa`, `sql-review`) into user-level `~/.config/agent-offload/scenes/` (or explicitly allowlisted repos)
- [ ] **Native MCP Tasks bridge (`#11`, `p2`)**: bridge file-backed async jobs to `io.modelcontextprotocol/tasks` once major hosts (Claude Code, Cursor, Antigravity, Codex) reach GA parity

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
