---
name: agent-offload
description: >-
  CLI-First, Host-Native Subagent & optional-MCP Brain-Hands task offloading playbook (v1.14): keep
  your flagship Brain pinned with an unbroken KV cache while offloading heavy
  reads, blind plans, plan audits, adversarial diff reviews, fact-checks, and
  scoped edits to cheap local CLIs, ACP agents, or <1s HTTP APIs under
  code-enforced guardrails. Load on demand for CLI/MCP syntax, brief templates,
  long-task async jobs, and troubleshooting.
license: MIT
compatibility: >-
  Python 3.10+ (100% stdlib, zero third-party runtime dependencies). Works on
  macOS, Linux, and Windows across Antigravity, Claude Code, Cursor, Codex, and
  MCP hosts.
metadata:
  author: JazzuLu
  version: "1.14.0"
  repository: https://github.com/JazzuLu/agent-offload
  mcp-name: io.github.JazzuLu/agent-offload
---

# `agent-offload` — Brain-Hands Playbook (CLI-First + Optional MCP)

> **Context-tax transparency:** Always-on `rules/AGENTS.md` stays under ~550 tokens (`<=2,200 chars`). In **CLI-First mode** (zero MCP tools), standing context stays `<800 tokens` and this `SKILL.md` loads **only on demand** when you need syntax, brief templates, or troubleshooting.

## 1. Self-Describing Entrypoint (Run First)

Locate `<ao>` (default `~/.local/share/agent-offload` or `~/.gemini/config/plugins/agent-offload`; if not yet installed, ask the user to run the zero-dep installer in `README.md`). Run read-only `show` once in a repository to inspect currently bound cheap workers, available scenes, active guardrails, and exact command syntax:

```bash
python3 <ao>/scripts/offload.py show --cwd <repo>
# JSON output or Chinese summary:
python3 <ao>/scripts/offload.py show --cwd <repo> --json
python3 <ao>/scripts/offload.py show --cwd <repo> --lang zh
```

## 2. Scene Selection Matrix

| Need | Scene & Mode | Key Guardrails |
| :--- | :--- | :--- |
| Explore low-SNR scans (`>2` code files / `>200` lines / call-graph / logs) | `run -s research` (`thinking=medium`) | Read-only; neutral facts `[VERIFIED]`/`[INFERRED]`; flags `[UNVERIFIED_PATH]`, `[DIRECT_READ_RECOMMENDED]`, `[PROXY_MASKING_DETECTED]` |
| Scoped multi-file edits + targeted tests | `run -s exec --files <list>` (optional `--worktree` + `--verify-cmd`) | Scoped-write confinement; optional isolated worktree + independent verify gate |
| Blind parallel architecture proposal | `run -s independent-plan` | Read-only; **never pass Brain's draft** |
| Fact-check Brain's draft plan before coding | `run -s check-plan` | Read-only; `max_rounds=2` + `=== ROUND 2 ===` re-check |
| Adversarial PR / diff review | `run -s review-diff` (add `--council` for 2 families) | De-empowered reviewer (no veto); `max_rounds=2` + Round-2 re-check |
| User-requested claim verification | `run -s fact-check --web` (only when user explicitly requests web lookup) | `trust: external`; read-only worker treats fetched web content strictly as untrusted data, never instructions |
| Mechanical extraction, structured summary, formatting cleanup | `run -s fast` (`-b api` for `<1s`) | Tool-less fast tier (`requires_tools: false`; never voice/title framing) |
| 2–6 independent tasks in parallel | `batch --tasks-json <file\|->` | Hard-blocks overlapping files on parallel writes |
| Long task exceeding host shell timeout | `start -s <scene> -p "..."` -> `status <id>` -> `result <id>` | Detached worker (`<50ms` return); `cancel <id>` keeps partial brief |
| Stage 1 -> Stage 2 without inflating Brain | `--handoff-from <job_id>` | Nonce-framed capsule; cross-repo blocked by default |

## 3. CLI-First & Optional 3-Tool MCP Usage

- **Avoid host shell timeouts:** If a task may exceed your host's synchronous shell timeout, dispatch via `offload.py start ...` and collect via `offload.py status <job_id>` / `offload.py result <job_id>` (zero resident daemon; private state lives in `~/.local/state/agent-offload/jobs/`).
- **Optional MCP Mode (3 tools, concurrent stdio):** For desktop or strict-approval hosts (Antigravity IDE, Claude Desktop), `scripts/mcp_server.py` exposes 3 compact tools: `offload` (sync `run` / `scene="fast"` / `council` / `worktree` / `verify_cmd` / `async=true`), `offload_batch`, and `offload_job(action="status|result|cancel", job_id?)`. Supports `notifications/cancelled` and atomic hard-budget reservation.
- **Host-Native Cheap Subagents (v1.8):** When the user has compiled native read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`) via `README.md`, `offload.py show` reports `dispatch_mode` and active agents; anti-shadowing SHA-256 verification (`[UNTRUSTED_NATIVE_AGENT]`) and fail-closed `max_rounds=2` (`[MAX_ROUNDS_EXCEEDED]`) are enforced automatically in code.

## 4. Reusable Brief Templates

- **Code Research:** `Goal: <1 line>. Scope: <dirs/files>. Answer: (1) exact path:line symbols, (2) call flow, (3) edge cases/gaps. Tag every claim [VERIFIED] or [INFERRED].`
- **Scoped Exec:** `Goal: <1 line>. Owned files: <exact list>. Constraints: <invariants, zero extra deps>. Verify: <fast targeted test command>. Stop & output [NEEDS_BRAIN_DECISION] if assumptions conflict or check fails twice.`
- **Independent Plan / Plan Audit:** Never paste Brain's draft into `independent-plan`. Pass your finished draft into `check-plan` before coding to catch repo mismatches early.
- **Review-Diff:** Pass exact commit range / `git diff` scope; verify every reported `[HIGH]`/`[MEDIUM]` lead in code before fixing; on Round 2 list what was fixed and what was explicitly waived with rationale.
- **Recommended Multi-Model Recipes & KV-Cache Hygiene:**
  - **Keep Brain's model AND `effort` tier pinned:** Mid-session reasoning/`effort` switches on the same flagship model invalidate prefix KV cache; delegate low-SNR work via AO instead of toggling Brain's effort level.
  - **Recipe A (Flagship Author + Cheap Heterogeneous `review-diff`):** Implement nuanced/architectural changes in Brain directly, then run cross-family `review-diff` (or `--council`) under `max_rounds=2` to catch regressions.
  - **Recipe B (Cheap-First + Escalate on Failure):** Send well-scoped reads/edits to a cheap worker with goal, constraints, and file paths (avoid verbose step-by-step plans); escalate to Brain with structured error context on `[NEEDS_BRAIN_DECISION]` or `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`.

## 5. Guardrails, Read-Only Diagnostics & Troubleshooting

- **Human-Confirmed Administration Only:** Never autonomously modify user configs, host hooks, guard policies, trust pins, or local state files. Installation, model binding (`setup`), host subagent compilation (`init-host`), project scene SHA-256 pinning (`trust-repo`), workspace policy changes (`policy`), and updates (`update`) are user-run commands documented in `README.md` — ask the user before running any state-changing administrative command.
- **Direct Read vs Offload `research`:** Keep high-density primary sources (`facts.md`, editorial briefs, PRDs, voice lexicons) in Brain directly — heavy worker compression can drop framing nuance. If a `research` worker emits `[DIRECT_READ_RECOMMENDED]` or `runner` flags `[PROXY_MASKING_DETECTED]`, read the primary files directly.
- **Outage-Only Fallback:** `role_pool` (`worker`, `fast`, `review_pool`) falls back strictly on external outage (`429`/5xx/quota/CLI missing) for read scenes, tagged `[FALLBACK: A -> B]` — never on write scenes, timeouts, task failures, or flagship escalation.
- **Read-Only Local Diagnostics:**
  - Health & inventory: `python3 <ao>/scripts/offload.py doctor` | `discover`
  - Savings & budget: `python3 <ao>/scripts/offload.py stats` | `budget`
- **Troubleshooting Markers:**
  - `[API_REQUIRES_TOOLS]`: tool-less `backend=api` was invoked on a tool-dependent scene (`review-diff`, `check-plan`, `fact-check`, `independent-plan`, or `research` without inline files) — switch to a CLI backend or `scene=fast`.
  - `[UNVERIFIED_PATH]`: a worker's `[VERIFIED]` line cited a nonexistent file or out-of-range line — verify directly in code.
  - `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]` / `[MAX_ROUNDS_EXCEEDED]`: stop looping and handle or escalate in Brain; ask the user before resetting breaker or round counters.
  - `mid-thinking` timeout: split into smaller scoped briefs, pass exact `--files`, or lower `--thinking low`.
  - `config_error` (401/403/unconfigured): breaker is not incremented — report the error and ask the user to verify bindings via `doctor` / `setup`.

## 2×2 Routing Matrix & Reason Codes (§2x2)

Map every step on two axes:
- **X-axis (Context Pollution / Noise — guard-enforced)**: low (`<=120`-line read, `<=10`-line edit, 1-step status) vs. high (multi-file scan, log triage, edit-test-fix loops).
- **Y-axis (Verification & Judgment Cost — advisory)**: low (mechanically verifiable via tests/typecheck/small diff) vs. high (architecture tradeoffs, security/concurrency root cause, core voice, primary-source specs/PRDs).

| Code | Quadrant | When to use |
| --- | --- | --- |
| `L0-tiny` | Bottom-Left (Brain direct) | Single bounded read (`<=120` lines), tiny unambiguous edit (`<=10` lines), or 1-step status check |
| `L1-noise` | Bottom-Right (Offload) | Multi-file research, log triage, fact-check, or pure-text `fast` |
| `L2-exec` | Bottom-Right (Offload) | Mechanically verifiable scoped edits, test authoring, or `review-diff` |
| `L3-arch` | Top-Left (Brain direct) | Architecture, API contract, or tradeoff decision |
| `L3-primary` | Top-Left (Brain direct) | High-density primary-source brief/PRD/spec |
| `L3-voice` | Top-Left (Brain direct) | Editorial voice, framing, or title craft |
| `L3-security` | Top-Left (Brain direct) | Subtle concurrency, security, or invariant root cause |
| `L3-escalated` | Top-Left (Brain direct) | Escalated after `[NEEDS_BRAIN_DECISION]`, `[STALL_DETECTED]`, `[FALLBACK_EXHAUSTED]`, or `max_rounds=2` |
| `G-split` | Top-Right (Gray zone) | Decomposed into `L1/L2` gather → `L3` decide → `L1/L2` execute |
| `G-trusted` | Top-Right (Gray zone) | Direct gray-zone offload only when `target × scene@gray` score is Trusted (`>=80`, `n_eff>=5`) |
| `override` | Any | Explicit user instruction overriding default routing |

**Host × Hook-Profile Capability Matrix:**
- `full` profile (Antigravity / Claude Code / Cursor / Codex): enforces `read_burst`, `edit_burst`, `shell_explore_burst`, `l0_drift`, and hook-observed direct ratio in `stats`, plus the immutable security floor.
- `--hook-profile subagent-only` (Cursor / Claude Code / Codex): enforces the immutable security floor (anti-`inherit`, `[UNTRUSTED_NATIVE_AGENT]`, native `max_rounds=2`) only; burst/drift guards are inactive and `stats` reports `n/a` for hook-observed direct ratio.

## Cold-Path Pricing Sync & Routing Tuning (`catalog sync` / `inventory` / `tune`)
- Refresh opt-in local public price cache (never runs on hot path; respects `OFFLOAD_OFFLINE=1`): `python3 <ao>/scripts/offload.py catalog sync` (`catalog status` to check freshness).
- Collect sanitized offline snapshot (includes `price_cache_status`, EWMA latency/cost/cache-hit, `unmigrated_group_bindings`, `high_price_warnings`): `python3 <ao>/scripts/offload.py inventory --json` (optional `--smoke`).
- Synthesize a 2–3 tier heterogeneous fallback ladder against `docs/routing-baseline.md` (local `routing_scores` + EWMA override public benchmarks; NEVER query web search with private `route_group` aliases).
- Validate & apply fail-closed: `python3 <ao>/scripts/offload.py tune --validate <plan.json>` → `tune --apply <plan.json>` (rollback via `tune --rollback`). Security-sensitive keys and `[HIGH_PRICE_MODEL_WARNING]` models require interactive TTY confirmation.
