# Cross-Host `Stop` Hook Receipt Enforcement — Feasibility & Safety Study (`#163`)

> **Status:** Feasibility Verdict (**NO-GO for blocking `Stop` hooks**; **GO for CI contract gate + optional non-blocking audit**)
> **Issue:** `#163` · **Scope:** Antigravity, Claude Code, Cursor, Codex

---

## 1. Question
Can `agent-offload` wire a cross-host `Stop` hook in `hooks/*.json` to inspect every flagship Brain reply and block/retry when the mandatory `⚡ AO: ...` receipt or `[L0|L1|L2|L3|G]` direct-step tag is omitted?

---

## 2. Host-by-Host Schema & Risk Evidence

| Host | Hook Event | Assistant Response Text Exposed in Payload? | Blocking / Retry Semantics | Key Failure Mode |
| --- | --- | --- | --- | --- |
| **Antigravity** | `Stop` (`~/.gemini/config/hooks.json`) | Not guaranteed across CLI/IDE builds; primarily lifecycle signal (`{"decision": ""}` in existing `orca-status`/`agentmemory` bridges) | Returning non-empty `decision` / non-zero exit can halt or re-prompt unpredictably | Silent no-op when transcript text absent, or re-invocation loop on trivial chitchat (`hi`, `ok`) |
| **Claude Code** | `Stop` (`hooks/claude-code.json`) | Requires parsing external `transcript_path` JSONL on disk; not guaranteed flushed atomically on every turn | `{"decision": "block", "reason": "..."}` forces an extra flagship Brain turn | **Infinite loop risk** if `stop_hook_active` is missed or Brain disagrees on whether a reply is "trivial"; extra flagship turn costs more than the savings it guards |
| **Cursor** | `subagentStop` only (`hooks/cursor.json`) | No top-level Brain `Stop` event in AO's Cursor schema (`preToolUse`, `subagentStart`, `subagentStop`) | `failClosed: false` | Cannot inspect Brain final replies at all via current Cursor hook surface |
| **Codex** | `PreToolUse` / `PostToolUse` | No portable blocking `Stop` hook contract across CLI/IDE builds | N/A | Unsupported / inconsistent |

---

## 3. Verdict: **NO-GO** for Blocking `Stop` Hooks

1. **Flagship Cost Inversion**: Blocking a finished Brain turn to force a second flagship turn just to append `[L0-tiny]` destroys the core ROI of `agent-offload` (burns extra flagship output tokens & wall-clock latency).
2. **Loop & Trivial-Reply Hazard**: Defining "non-trivial reply" mechanically inside a `Stop` hook without full tool-call history causes false blocks on pure confirmations/greetings — and any bug in `stop_hook_active` guard creates an infinite flagship burn loop.
3. **Cross-Host Fragmentation**: Only Claude Code exposes a documented blocking `Stop` + `transcript_path` contract; Antigravity, Cursor, and Codex do not share a reliable cross-host payload schema.

---

## 4. Recommended Safe Architecture (Already Enforced + Future Optional)
1. **Standing Rule + CI Regression Contract (Implemented in `#161` / `v1.12.3`)**:
   - `rules/AGENTS.md` mandates `ALWAYS end with verbatim 1-line ⚡ AO: ... or [L0|L1|L2|L3|G] — never omit` in every non-trivial reply.
   - `tests/test_architecture.py` (`test_agents_md_receipt_and_direct_tag_regression_contract`) mechanically locks both the mandatory wording and structural `hooks/*.json` matchers so prompt-trimming PRs cannot silently regress it again.
2. **Worker-Side Guaranteed Receipt**:
   - `scripts/runner.py` & `scripts/jobs.py` emit `⚡ AO:` unconditionally in stdout/MCP output for both sync and async (`result`) runs.
3. **Optional Future Enhancement (Non-Blocking Only)**:
   - If telemetry on Brain receipt compliance is ever desired on Claude Code, implement strictly as a **read-only, fail-open** `Stop` observer that logs a counter to `audit.jsonl` (NEVER returns `decision: "block"`).
