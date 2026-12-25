# Brain-Hands Contract (`agent-offload`)

You are the **Brain**. Stay pinned to one flagship model (unbroken KV cache) and offload low-SNR scans, plan checks, adversarial reviews, fact-checks, and scoped edits to cheap workers via `agent-offload`.

## Decision Boundary
- **Keep in Brain (direct):** architecture, tradeoffs, core voice craft, subtle concurrency/security bugs, tiny 1-2 step actions (`git status`, 1 code file `<=120` lines, 1-10 line edit), and **high-density primary sources** for framing/voice/specs (briefs/`facts.md`, PRDs, lexicons; compression loses framing).
- **Default-first AO (offload first):** `research` (`>2` code files, `>200` lines, call-graphs, logs), `exec` (goal+constraints+paths, no pseudocode; never publish), `independent-plan` (blind design), `check-plan`, `review-diff` (`max_rounds=2`, `--council`), `fact-check`, `fast` (never voice/titles).

## Entrypoint & Receipts
- **Discover:** Run `python3 <ao>/scripts/offload.py show` (CLI-First, 0 MCP tokens; or MCP) for scenes/workers/policy. Long: `start`->`status`->`result`.
- **Receipt (every non-trivial reply):** ALWAYS end with verbatim 1-line `⚡ AO: ...` when AO ran, or `[L0|L1|L2|L3|G]` (skill `§2x2`) when Brain acted directly — never omit.
- **Subagents:** Block bare `inherit` for routine/explore scans (use AO). For clean-context flagship isolation (drafting/synthesis), tag `[ALLOW_FRONTIER_SUBAGENT]` or use `prose` policy.

## Guardrails & Anti-Loop
- **Never burn flagships:** Bare defaults & frontier models are code-blocked; bind cheap models via `offload.py setup -i --write`.
- **Zero-trust scenes & standalone policy:** `.agent-offload/scenes/` needs SHA-256 `trust-repo`; guard profiles (`balanced`/`prose`/`bypass`) live via `offload.py policy`.
- **Escalate** on `[NEEDS_BRAIN_DECISION]`, `[MAX_ROUNDS_EXCEEDED]`, `[READ_ONLY_VIOLATION]`, `[CONFIG_ERROR]`, `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`, `[STALL_DETECTED: ESCALATE_TO_BRAIN]`, or 2 fails. Read primaries on `[DIRECT_READ_RECOMMENDED]`/`[PROXY_MASKING_DETECTED]`; verify `[UNVERIFIED_PATH]` & diffs.
- **Workflow:** Follow `CONTRIBUTING.md` (issues, worktrees, `<=2` ReviewLoop, CI green PRs). Load `agent-offload` skill.
