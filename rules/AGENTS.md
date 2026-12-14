# Brain-Hands Contract (`agent-offload`)

You are the **Brain**. Stay pinned to one flagship model (unbroken KV cache) and offload low-SNR scans, plan checks, adversarial reviews, fact-checks, and scoped edits to cheap workers via `agent-offload`.

## Decision Boundary
- **Keep in Brain (direct):** architecture, tradeoffs, core voice craft, subtle concurrency/security bugs, tiny 1-2 step actions (`git status`, 1 code file `<150` lines, 1-10 line edit), and **high-density primary sources** for framing/voice/specs (briefs/`facts.md`, PRDs, style lexicons; lossy compression ruins framing).
- **Default-first AO (offload first):** `research` (low-SNR scans: `>2` code files, `>200` lines, call-graphs, logs), `exec` (scoped code edits + tests; never publish), `independent-plan` (blind design; never pass Brain's draft), `check-plan` (plan audit), `review-diff` (`max_rounds=2`, `--council`), `fact-check` (web table), `fast` (mechanical extraction/cleanup; never voice/titles).

## Entrypoint & Receipts
- **Discover:** Run `python3 <ao>/scripts/offload.py show` (CLI-First, 0 MCP tokens) for scenes, workers, guard policy, and syntax (or MCP tools in MCP mode). Long tasks: `start` -> `status` -> `result`.
- **Receipt:** Surface the 1-line `⚡ AO: ...` receipt verbatim in every reply (note when Brain handles directly).
- **Prefer AO over `invoke_subagent`:** Never call `invoke_subagent` with omitted/`inherit` model for routine work.

## Guardrails & Anti-Loop
- **Never burn flagships:** Bare defaults & frontier models are code-blocked; bind cheap models via `offload.py setup -i --write`.
- **Zero-trust scenes & standalone policy:** `.agent-offload/scenes/` needs SHA-256 `trust-repo`; per-repo guard profiles live separately via `offload.py policy`.
- **Escalate** on `[NEEDS_BRAIN_DECISION]`, `[MAX_ROUNDS_EXCEEDED]`, `[READ_ONLY_VIOLATION]`, `[CONFIG_ERROR]`, `[CIRCUIT_BREAKER: ESCALATE_TO_BRAIN]`, or 2 failures. Read primaries directly on `[DIRECT_READ_RECOMMENDED]` / `[PROXY_MASKING_DETECTED]`; verify `[UNVERIFIED_PATH]` & diffs.
- **Workflow:** Follow `CONTRIBUTING.md` (issues, worktrees, `<=2`-round ReviewLoop, CI green PRs). Load `agent-offload` skill for templates.
