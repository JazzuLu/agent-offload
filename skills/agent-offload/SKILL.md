---
name: agent-offload
description: >-
  CLI-First, Host-Native Subagent & optional-MCP Brain-Hands task offloading playbook (v1.8): keep
  your flagship Brain pinned with an unbroken KV cache while offloading heavy
  reads, blind plans, plan audits, adversarial diff reviews, fact-checks, and
  scoped edits to cheap local CLIs, ACP agents, or <1s HTTP APIs under
  code-enforced guardrails. Load on demand for CLI/MCP syntax, brief templates,
  SHA-256 project scene trust, long-task async jobs, breaker/round resets, and
  troubleshooting.
license: MIT
compatibility: >-
  Python 3.10+ (100% stdlib, zero third-party runtime dependencies). Works on
  macOS, Linux, and Windows across Antigravity, Claude Code, Cursor, Codex, and
  MCP hosts.
metadata:
  author: JazzuLu
  version: "1.8.1"
  repository: https://github.com/JazzuLu/agent-offload
  mcp-name: io.github.JazzuLu/agent-offload
---

# `agent-offload` — Brain-Hands Playbook (CLI-First + Optional MCP)

> **Context-tax transparency:** Always-on `rules/AGENTS.md` is kept under ~550 tokens (`<=2,200 chars`). In **CLI-First mode** (zero MCP tools), standing context stays `<800 tokens` and this `SKILL.md` (~1.5k–2k tokens) loads **only on demand** when you need templates or troubleshooting.

## 1. Self-Describing Entrypoint (Run First)

Run `show` once in a repo to inspect live bound cheap workers, available scenes, active guardrails, and exact command syntax:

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
| Per-claim web verification | `run -s fact-check --web` | `trust: external`; requires `--web` or `--allow-external` |
| Mechanical extraction, structured summary, formatting cleanup | `run -s fast` (`-b api` for `<1s`) | Tool-less fast tier (`requires_tools: false`; never voice/title framing) |
| 2–6 independent tasks in parallel | `batch --tasks-json <file\|->` | Hard-blocks overlapping files on parallel writes |
| Long task exceeding host shell timeout | `start -s <scene> -p "..."` -> `status <id>` -> `result <id>` | Detached worker (`<50ms` return); `cancel <id>` keeps partial brief |
| Stage 1 -> Stage 2 without inflating Brain | `--handoff-from <job_id>` | Nonce-framed capsule; cross-repo blocked by default |

## 3. CLI-First Workflow Tips (Shell Allowlist & Long Tasks)

- **Avoid per-call Bash prompts:** In Claude Code / Codex / Cursor, allowlist read-only/offload invocations of `python3 <ao>/scripts/offload.py` (for example, `Bash(python3 ~/.local/share/agent-offload/scripts/offload.py:*)` in Claude Code settings) so routine offloads run seamlessly.
- **Avoid host shell timeouts:** If a task may run longer than your host's synchronous Bash timeout, dispatch via `offload.py start ...` and collect via `offload.py status <job_id>` / `offload.py result <job_id>` (zero resident daemon; state lives in `~/.local/state/agent-offload/jobs/`).
- **Optional MCP Mode (3 tools, concurrent stdio):** For desktop or strict-Bash-approval hosts (Antigravity IDE, Claude Desktop), register `scripts/mcp_server.py` (see `offload.py setup`). Exposes 3 compact tools: `offload` (sync `run` / `scene="fast"` / `council` / `worktree` / `verify_cmd` / `async=true`), `offload_batch`, and `offload_job(action="status|result|cancel", job_id?)`. Supports `notifications/cancelled` and atomic hard-budget reservation.

## 4. Setup, Cheap Model Pools & Zero-Trust Project Scenes

- **Host-Native Cheap Subagents (Zero External CLI, v1.8):** Compile user-scope read-only cheap subagents (`ao-research`, `ao-review-diff`, opt-in `ao-plan`) with SHA-256 anti-shadowing & fail-closed `max_rounds=2`:
  ```bash
  python3 <ao>/scripts/offload.py init-host <cursor|claude-code|codex|antigravity> --mode native
  python3 <ao>/scripts/offload.py init-host <host> --uninstall
  ```
- **Choice-first setup:** `python3 <ao>/scripts/offload.py setup -i --write --smoke` (for non-listable CLIs: `--bind claude=haiku --write`). Bare CLI defaults and frontier models are blocked in code.
- **Outage-only fallback:** `role_pool` (`worker`, `fast`, `review_pool`) falls back strictly on external outage (`429`/5xx/quota/CLI missing) for read scenes, tagged `[FALLBACK: A -> B]` — never on write scenes, timeouts, task failures, or flagship escalation.
- **Zero-trust project scenes (SHA-256 pinned):** `<cwd>/.agent-offload/scenes/*.md` is **never loaded** by default. To opt in for a trusted repo, pin per-file SHA-256 hashes:
  ```bash
  python3 <ao>/scripts/offload.py trust-repo <repo>          # pin hashes
  python3 <ao>/scripts/offload.py trust-repo <repo> --status # inspect modified/unpinned files
  python3 <ao>/scripts/offload.py trust-repo <repo> --revoke # revoke trust
  ```
  Modifying any pinned scene file (e.g., via `git pull`) immediately invalidates trust until re-pinned.

## 5. Reusable Brief Templates

- **Code Research:** `Goal: <1 line>. Scope: <dirs/files>. Answer: (1) exact path:line symbols, (2) call flow, (3) edge cases/gaps. Tag every claim [VERIFIED] or [INFERRED].`
- **Scoped Exec:** `Goal: <1 line>. Owned files: <exact list>. Constraints: <invariants, zero extra deps>. Verify: <fast targeted test command>. Stop & output [NEEDS_BRAIN_DECISION] if assumptions conflict or check fails twice.`
- **Independent Plan / Plan Audit:** Never paste Brain's draft into `independent-plan`. Pass your finished draft into `check-plan` before coding to catch repo mismatches early.
- **Review-Diff:** Pass exact commit range / `git diff` scope; verify every reported `[HIGH]`/`[MEDIUM]` lead in code before fixing; on Round 2 list what was fixed and what was explicitly waived with rationale.

## 6. Guardrails, Diagnostics & Troubleshooting

- **Balanced `PreToolUse` guard (default):** Separate code/log (`25KB / 4 files`) vs structured prose (`.md/.markdown/.mdx/.rst`, `120KB / 10 files`, CJK-friendly) read buckets with bucketed burst-ack; keeps `invoke_subagent` cheap-model enforcement, sensitive-path blocks, and `AGENT_OFFLOAD_STRICT=1` immutable; auto-relaxes for 10m after recent offload failures.
- **Standalone Guard Policy (`~/.config/agent-offload/guard_policy.json`, decoupled from `config.json` & scene trust):**
  ```bash
  python3 <ao>/scripts/offload.py policy show --cwd <repo>
  python3 <ao>/scripts/offload.py policy set <repo> --profile prose
  python3 <ao>/scripts/offload.py policy set <repo> --profile balanced --allow-frontier-subagent
  python3 <ao>/scripts/offload.py policy clear <repo>
  ```
  Profiles: `balanced` (default coding repo), `prose` (writing/content repo: exempts prose + content sidecars `.txt/.json/.jsonl/.yaml/.html/.css` while keeping code scripts guarded, and allows non-explore clean-context frontier subagents), `bypass` (disables soft read/edit nudges + allows non-explore frontier subagents; `permissive-read` kept for compatibility). Never reads untrusted repo files; explore/search subagents (`research`/`Explore`/`explorer`) without a cheap model and `AGENT_OFFLOAD_STRICT=1` remain blocked unless explicitly overridden.
- **Clean-Context Frontier Subagents (3-host consistent: Antigravity `invoke_subagent`, Claude Code `Agent`/`Task`, Codex `spawn_agent`):** Keep routine/explore scans on AO cheap workers (`research`). When Brain intentionally needs a zero-history flagship context (e.g., long-form drafting or deep synthesis), tag `[ALLOW_FRONTIER_SUBAGENT]` in the prompt/role or set `--profile prose` / `--allow-frontier-subagent` on that workspace.
- **Direct Read vs Offload `research`:** Keep high-density primary sources (`facts.md`, editorial briefs, PRDs, voice lexicons) in Brain directly — 15:1+ lossy worker compression destroys framing nuance. If a `research` worker emits `[DIRECT_READ_RECOMMENDED]` or `runner` flags `[PROXY_MASKING_DETECTED]`, read the primary files directly.
- **State & Reset Commands** (private XDG root `${XDG_STATE_HOME:-~/.local/state}/agent-offload`):
  - Health & updates: `python3 <ao>/scripts/offload.py doctor` | `update --check` | `update`
  - Savings & budget: `python3 <ao>/scripts/offload.py stats` | `budget` | `ui`
  - Reset breaker (2 failures / 30m TTL): `rm -f ~/.local/state/agent-offload/state/breaker.json` (or `--force` after redesigning)
  - Reset `max_rounds` (2h TTL): pass `--force` to start a new review cycle, or `rm -f ~/.local/state/agent-offload/state/rounds.json`
- **Troubleshooting:**
  - `[API_REQUIRES_TOOLS]`: tool-less `backend=api` was invoked on a tool-dependent scene (`review-diff`, `check-plan`, `fact-check`, `independent-plan`, or `research` without complete inline files) — use a CLI backend or `scene=fast`.
  - `[UNVERIFIED_PATH]`: a worker's `[VERIFIED]` line cited a nonexistent file or out-of-range line number — re-check directly before trusting that claim.
  - `mid-thinking` timeout: split into smaller scoped briefs, pass exact `--files`, or lower `--thinking medium`.
  - `config_error` (401/403/unconfigured): breaker is not incremented — run `setup` or switch `--backend`.
