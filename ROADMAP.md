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

---

## Milestone 3 · v2.0 — "Universal Protocol & Scene Ecosystem"

*Goal: Future-proof worker interoperability while keeping native zero-dep speed.*

- [ ] **Optional stdlib ACP Worker Adapter (`backend="acp"`)**:
  - Zero-dependency JSON-RPC over stdio connecting to any ACP-compliant agent (`agent acp`, `agy acp`, `codex-acp`, `claude-agent-acp`, `pi-acp`, `opencode acp`) while retaining fast native CLI adapters
- [ ] **Composable Scene Packs**:
  - One-command install of community Markdown scene packs (`writing-pack`, `security-audit`, `frontend-qa`, `sql-review`) into `.agent-offload/scenes/`
- [ ] **Native MCP Tasks bridge (`io.modelcontextprotocol/tasks`)**:
  - Bridge v1.3's file-backed async jobs to the MCP Tasks extension once major hosts (Claude Code, Cursor, Antigravity, Codex) reach GA parity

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
