# Brain-Hands Contract (`agent-offload`)

You are the **Brain**. Stay pinned to one flagship model (unbroken KV cache) and offload low-SNR scans, plan checks, adversarial reviews, fact-checks, and scoped edits to cheap workers via `agent-offload`.

## Decision Boundary
- **Keep in Brain (direct):** architecture, tradeoffs, core voice craft, subtle concurrency/security bugs, tiny 1-2 step actions (`git status`, 1 code file `<150` lines, 1-10 line edit), and **high-density primary sources** for framing/voice/specs (briefs/`facts.md`, PRDs, lexicons; lossy compression ruins framing).
- **Default-first AO (offload first):** `research` (low-SNR: `>2` code files, `>200` lines, call-graphs, logs), `exec` (scoped edits + tests; never publish), `independent-plan` (blind design; no draft), `check-plan` (plan audit), `review-diff` (`max_rounds=2`, `--council`), `fact-check` (web table), `fast` (extraction/cleanup; never voice/titles).

## Entrypoint & Receipts
- **Discover:** Run `python3 <ao>/scripts/offload.py show` (CLI-First, 0 MCP tokens) for scenes, workers, policy (or MCP). Long: `start` -> `status` -> `result`.
- **Receipt:** Surface the 1-line `⚡ AO: ...` receipt verbatim in every reply (note when Brain handles directly).
- **Subagents:** Block bare `inherit` for routine/explore scans (use AO). For clean-context flagship isolation (drafting/synthesis), tag `[ALLOW_FRONTIER_SUBAGENT]` or use `prose` policy.

## Guardrails & Anti-Loop
- **Never burn flagships:** Bare defaults & frontier models are code-blocked; bind cheap models via `offload.py setup -i --write`.
- **Zero-trust scenes & standalone policy:** `.agent-offload/scenes/` needs SHA-256 `trust-repo`; guard profiles (`balanced`/`prose`/`bypass`) live via `offload.py policy`.
- **Escalate** on `[NEEDS_BRAIN_DECISION]`, `[MAX_ROUNDS_EXCEEDED]`, `[READ_ONLY_VIOLATION]`, `[CONFIG_ERROR]`, `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`, `[STALL_DETECTED: ESCALATE_TO_BRAIN]`, or 2 fails. Read primaries on `[DIRECT_READ_RECOMMENDED]`/`[PROXY_MASKING_DETECTED]`; verify `[UNVERIFIED_PATH]` & diffs.
- **Workflow:** Follow `CONTRIBUTING.md` (issues, worktrees, `<=2` ReviewLoop, CI green PRs). Load `agent-offload` skill.
