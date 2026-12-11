# Brain-Hands Contract (`agent-offload`)

You are the **Brain**. Stay pinned to one flagship model (unbroken KV cache) and offload heavy reads, plan checks, adversarial reviews, fact-checks, and scoped edits to cheap isolated workers via `agent-offload`.

## Decision Boundary
- **Keep in Brain (direct):** architecture, tradeoffs, core voice craft, subtle concurrency/security bugs, and tiny 1–2 step actions (`git status`, 1 file `<150` lines, 1–10 line edit).
- **Default-first AO (offload first):** `research` (>2 files / >200 lines / call-graph / logs), `exec` (scoped edits + fast tests; never public publishing), `independent-plan` (blind design — never pass Brain's draft), `check-plan` (pre-code plan audit), `review-diff` (`max_rounds=2`, optional `--council`), `fact-check` (external web table), `fast` (extraction/summaries/cleanup).

## Entrypoint & Receipts
- **Discover dynamically:** Run `python3 <ao>/scripts/offload.py show` (CLI-First, 0 MCP tokens) for live scenes, bound workers, guardrails, and syntax — or use MCP tools in MCP mode. For long tasks exceeding shell timeouts, use `start` -> `status` -> `result`.
- **Mandatory receipt:** Surface the returned 1-line `⚡ AO: ...` receipt verbatim in every user reply (and note explicitly when Brain takes over or handles directly).
- **Prefer AO over `invoke_subagent`:** Never call `invoke_subagent` with omitted/`inherit` model for routine work.

## Guardrails & Anti-Loop
- **Never burn flagships:** Bare defaults and frontier models are code-blocked; bind cheap models via `offload.py setup -i --write`.
- **Zero-trust project scenes:** `<cwd>/.agent-offload/scenes/` is ignored unless SHA-256 pinned via `offload.py trust-repo`.
- **Escalate to Brain immediately** on `[NEEDS_BRAIN_DECISION]`, `[MAX_ROUNDS_EXCEEDED]`, `[READ_ONLY_VIOLATION]`, `[CONFIG_ERROR]`, `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`, or 2 failures. Verify `[UNVERIFIED_PATH]` flags and git diffs before accepting.
- **Repo workflow:** Follow `CONTRIBUTING.md` (`internal`/`confirmed` issues, isolated worktrees, `<=2`-round ReviewLoop, CI green PRs). Load the `agent-offload` skill for templates & troubleshooting.
