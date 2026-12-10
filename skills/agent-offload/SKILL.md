---
name: agent-offload
description: >-
  Multi-backend Brain-Hands task offloading playbook (v1.3): keep your flagship
  model focused on decisions with an unbroken KV cache while dispatching heavy
  reads, independent plans, adversarial diff reviews, fact-checks, and scoped
  edits to cheap local agent CLIs (pi, opencode, kimi, claude, codex, custom)
  driven by Markdown scenes and code-enforced guardrails. Use offload_start
  when the Brain must stay conversational. Load for brief
  templates, strict lead mode toggle, subagent vs offload decisions, trace
  auditing, breaker/round resets, or troubleshooting.
---

# `agent-offload` v1.3 — Multi-Backend Brain-Hands Playbook

## 1. Core Model & Tool Selection

Keep **one flagship model** pinned as Brain in your main conversation (zero mid-thread model switching → unbroken KV prefix cache), and offload high-token work to isolated cheap child CLIs.

| Need | Use | Why |
| :--- | :--- | :--- |
| Explore >2 files / >200 lines / web intel | `offload_run(scene="research", thinking="medium")` | Keeps raw file/web bloat out of Brain context |
| Scoped multi-file edits + targeted tests | `offload_run(scene="exec", files=[...])` | Isolated edit loop; Brain reviews final git diff |
| Second opinion before coding | `offload_run(scene="independent-plan")` | Independent path without anchoring on Brain's draft |
| Adversarial PR / diff review | `offload_run(scene="review-diff")` | Code-enforced `max_rounds=2` cap |
| Per-claim web verification | `offload_run(scene="fact-check", web=true)` | Fresh verification table (✅/❌/❓ + URL) |
| Summaries, extraction, formatting | `offload_fast` | Ultra-fast, low-cost tier |
| 2–6 independent reads/audits/disjoint writes | `offload_batch` | Parallel execution with write-overlap hard-block |
| Long research/exec that must not block the Brain | `offload_start`, then `offload_status` / `offload_result` | Returns in <50ms; 6 states; `offload_cancel` keeps any partial summary |
| 10+ dynamic fan-out or staged code pipelines | `run_workflow` calling `scripts/offload.py` | Orchestration logic belongs in Python, not chat turns |
| Host-exclusive tools (transcripts, host MCPs) | `invoke_subagent(Model="flash")` | Only when worker CLI cannot access host tools |
| Rare frontier second opinion | `invoke_subagent(Model="pro")` or `[ALLOW_FRONTIER_SUBAGENT]` | Explicit opt-in only |

## 2. Pluggable Backends & Setup

Run `offload_setup` (MCP defaults to dry-run `write: false, smoke: false`) or `python3 scripts/offload.py setup --write --smoke` (for non-listable CLIs like `claude`/`codex`, pass `--bind claude=haiku --write`):

- **Choice-first `--interactive` setup:** `python3 scripts/offload.py setup --interactive` (MCP `offload_setup` with `include_choices`) shows a numbered wizard / structured `choices` — no free-text model typing. `role_pool` binds `worker`, `fast`, and optional `review_pool`. Pool order is outage-only fallback (`429`/5xx/quota/CLI missing), tagged `[FALLBACK: A -> B]` in the footer and `audit.jsonl` — never on timeout, task failure, or flagship escalation.

| Backend | How It Runs | Guardrails | Native Resume |
| :--- | :--- | :--- | :--- |
| `pi` | `pi -p --mode json` + `pi_guard_ext.ts` | Path sandbox, read-only bash, wrap-up gate + git RO check | Yes (1h TTL `resume_id`) |
| `opencode` | `opencode run --format json --archived` | Git porcelain + SHA-256 RO check | Yes (`--session`) |
| `kimi` | `kimi -p --output-format stream-json` | Omits `--auto` on read + git RO check | Yes (`--session`) |
| `claude` | `claude -p --output-format json` (`--permission-mode plan`) | Plan mode + git RO check | Yes (`--resume`) |
| `codex` | `codex exec --json` (`--sandbox read-only/workspace-write`) | OS sandbox + git RO check | No (rejected if `session_id` passed) |
| `custom` | Any CLI/ACP via `OFFLOAD_CUSTOM_CMD` | Git RO check (exempt from bare-default block) | No |

## 3. Markdown Scenes (`scenes/*.md`)

Priority order (highest wins):
1. `<cwd>/.agent-offload/scenes/*.md` (project-specific scenes, e.g. `writing-intel`, `writing-ops`)
2. `~/.config/agent-offload/scenes/*.md` (user-wide scenes)
3. `<plugin>/scenes/*.md` (built-in: `research`, `exec`, `fast`, `independent-plan`, `review-diff`, `fact-check`)

Frontmatter fields: `name`, `access` (`read|write`), `tier` (`worker|fast`), `default_thinking` (`low|medium|high`), `max_turns`, `max_chars`, `max_rounds`, `prefer`, `after`.

## 4. Reusable Brief Templates

- **Code Research:** `Goal: <1 line>. Scope: <dirs/files>. Answer: (1) exact path:line symbols, (2) call flow, (3) edge cases/gaps. Stay concise.`
- **Scoped Exec:** `Goal: <1 line>. Owned files: <exact list>. Constraints: <invariants, zero extra deps>. Verify: <fast targeted test command>. Stop & output [NEEDS_BRAIN_DECISION] if assumptions conflict or check fails twice.`
- **Independent Plan / Review:** Never paste Brain's draft into `independent-plan`. For `review-diff`, pass exact commit range or `git diff` scope and require `HIGH/MEDIUM/LOW` findings with trigger paths.
- **Fact-Check:** List numbered claims to verify against primary sources; require `✅/❌/❓ + URL + date`.

## 5. Guardrails, Strict Lead Mode & Troubleshooting

- **Balanced PreToolUse guard thresholds (default):**
  - Blocks `invoke_subagent` with omitted/`inherit` model.
  - 1-time soft nudge on unsliced `read_file`: single file `>=40KB` (`>=60KB` for `.md`/`.txt`), or `>=4` files / `>=25KB` within `90s`.
  - 1-time soft nudge on editing `>=3` distinct files within `120s`.
  - Auto-relaxes for **10 minutes** after recent read/write offload failures so Brain can take over cleanly.
- **Strict Lead Mode (opt-in — hard-blocks direct edits & mutating shell commands; Antigravity PreToolUse hook):**
  - Default private state root: `${XDG_STATE_HOME:-~/.local/state}/agent-offload` (override via `AGENT_OFFLOAD_STATE_ROOT` or `AGENT_OFFLOAD_STATE_DIR`).
  - Per-session enable: `touch ~/.local/state/agent-offload/state/strict_<conversationId>.flag`
  - Global enable: `export AGENT_OFFLOAD_STRICT=1` or `touch ~/.local/state/agent-offload/state/strict_global.flag`
  - Disable: `rm -f ~/.local/state/agent-offload/state/strict_*.flag`
- **State & Reset Commands:**
  - Circuit breaker (2 failures / 30m TTL): reset via `rm -f ~/.local/state/agent-offload/state/breaker.json` (or pass `force=true` after redesigning).
  - Scene `max_rounds` counter (2h TTL): pass `force=true` to explicitly start a fresh round cycle, or `rm -f ~/.local/state/agent-offload/state/rounds.json`.
  - Session↔backend index (1h TTL): `~/.local/state/agent-offload/state/session-index.json`.
- **Trace Auditing & Timeout Cap:**
  - Read the `trace=~/.local/state/agent-offload/logs/...` card ONLY when a worker brief looks thin, suspicious, or timed out.
  - Synchronous MCP calls clamp timeout to `<=165s`. `offload_start` is not clamped (detached worker, file state under `jobs/<job_id>.json`). Keep `exec` workers on edits + fast targeted tests; run slow full-repo suites via `run_command` or an async job.
  - Async states: `working` / `needs_input` (`[NEEDS_BRAIN_DECISION]` in the brief) / `completed` / `failed` / `interrupted` (PID gone while still `working`) / `stopped` (cancel). `offload_result` is non-blocking and reports `ready=false` until a terminal state.
  - **Handoff Capsules & Doctor:** Pass `handoff_from=<job_id>` to `offload_run` or `offload_start` (`--handoff-from` in CLI) to inject Stage 1's distilled brief directly into Stage 2 without inflating Brain's context (blocks cross-repo by default unless `allow_cross_repo=true`). Run `python3 scripts/offload.py doctor` for a 1-command check of Python, PATH/nvm pitfalls, backends, permissions, and live MCP stdio boot.
  - If a worker hits `mid-thinking` timeout, split the brief into smaller incremental edits, list exact `files`, or lower `thinking="medium"`.
  - On `config_error` (401/403/unconfigured), breaker is NOT incremented — run `offload_setup` or switch to a ready `--backend`.
