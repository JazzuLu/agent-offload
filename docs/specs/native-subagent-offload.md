# Design Spec: Host-Native Cheap Subagent Offload (Zero External CLI Core)

- **Issues**: [#28](https://github.com/JazzuLu/agent-offload/issues/28) (Cursor hook + recursion foundation), [#78](https://github.com/JazzuLu/agent-offload/issues/78) (MVP), [#79](https://github.com/JazzuLu/agent-offload/issues/79) (Codex + Native `max_rounds=2`), [#80](https://github.com/JazzuLu/agent-offload/issues/80) (`v2.0.0` opt-in `ao-exec`)
- **Milestones**: `v1.8.0 — Windows UX, Cursor Hook & Native Cheap Subagent Core` (`#28`, `#78`, `#79`); `v2.0.0` (`#80`)
- **Status**: Approved for implementation (Red-team reviewed)

## 1. Goal

Deliver a **second core pillar** of `agent-offload` alongside external CLI/ACP workers: **Host-Native Cheap Subagent Offload (Zero External CLI Mode)**. Users can protect their flagship Brain KV cache and subscription quota in 10 seconds using their existing **Cursor, Claude Code, Codex, or Antigravity** cheap subagent models — enforced by active `PreToolUse` guardrails, single-source `scenes/*.md` compilation, zero-trust SHA-256 anti-shadowing verification, and honest hook-driven ROI telemetry.

## 2. Contract

### 2.1 Capability Routing & Policy (`scripts/guard_policy.py`)
- Keep `guard_policy.json` decoupled from `config.json` (zero-trust, user-owned `~/.config/agent-offload/guard_policy.json`).
- Extend `_sanitize_rule_block`, `load_guard_policy`, and `save_guard_policy` in `scripts/guard_policy.py` (`default` and per-workspace rule blocks) to preserve:
  - `dispatch_mode`: `"external"` (default, 100% backward-compatible) | `"native"` | `"hybrid"` — explicit UX presets mapping to capability targets:
    - `external`: `read_target="external"`, `write_target="external"`, `council_target="external"`
    - `native`: `read_target="native"`, `write_target="brain"` (no native `ao-exec` until `#80`), `council_target="none"` (or explicit multi-provider Cursor opt-in)
    - `hybrid`: `read_target="native"`, `write_target="external"`, `council_target="external"`
  - `allowed_cheap_subagent_models`: optional allowlist merged with built-in cheap tiers (`flash`, `flash_lite`, `haiku`, Cursor `fast`, `mini`, `nano`, `spark`) — **never** allowing bare/empty `inherit` or flagship families (`opus`, `pro`, `sonnet`, non-mini frontier models) for routine/explore subagents.
- Preserve the **immutable security floor**: `prose`/`bypass`/`permissive-read` profiles cannot weaken the anti-`inherit` explore/research subagent block.
- When `read_target == "native"`, `pre_tool_guard.py` context-rot nudges guide the Brain to invoke the verified native cheap subagent (e.g., `@ao-research` / `Agent(subagent_type="ao-research")` / `invoke_subagent(Model="flash")`) rather than requiring external `offload.py run`.

### 2.2 Single-Source Scene Compiler (`scripts/host_compiler.py` + `offload.py init-host`)
- Pure Python stdlib **leaf module** (`LEAF_MODULES` compliant: imports only `scenes`, `guard_policy`, `backends`, `platform_io`; zero imports of `offload`, `runner`, `jobs`, `ui`, `mcp_server`).
- Compiles from built-in `scenes/*.md` (and SHA-256-trusted `.agent-offload/scenes/` only; never compiles unpinned project scenes) via:
  ```text
  offload.py init-host <cursor|claude-code|codex|antigravity> [--mode native|hybrid|external] [--cheap-model <id>] [--scene-model <scene>=<id>] [--hook-profile full|subagent-only] [--dry-run] [--include-plan] [--uninstall]
  ```
- **Low-Latency Windows / Corporate AV Profile (`--hook-profile subagent-only`)**:
  - Defaults to `full` (backward-compatible). Passing `--hook-profile subagent-only` narrows `PreToolUse` to subagent dispatch (`Task` on Cursor, `Agent|Task` on Claude Code, `spawn_agent|subagent` on Codex) while preserving `SubagentStart`/`SubagentStop`, `[UNTRUSTED_NATIVE_AGENT]`, anti-`inherit` blocking, native `max_rounds=2`, and native telemetry — eliminating per-`Read`/`Edit`/`Shell` Python process spawns on Windows / endpoint-AV machines. Pass `--dry-run` to preview exact files and hook JSON diffs before writing.
- **Default User-Scope Footprint (Capped to Protect Standing System Prompt)**:
  - Default compiled agents: **`ao-research`** and **`ao-review-diff`** (with compact embedded Round-1/Round-2 rules + `disallowedTools` blocking nested subagent spawning). Optional `--include-plan` adds **`ao-plan`**.
  - **Cursor**: `~/.cursor/agents/ao-*.md` (`model: fast` or chosen cheap model, `readonly: true`) + ready-to-paste **User Rules** block (`--print-user-rules`, since Cursor does not auto-load `~/.cursor/rules/*.mdc`; optional `--project-rules <repo>` writes workspace `<repo>/.cursor/rules/agent-offload.mdc`) + `~/.cursor/hooks.json` (cross-platform `platform_io.python_command()`).
  - **Claude Code**: `~/.claude/agents/ao-*.md` (`model: haiku` or chosen cheap model, `disallowedTools: Edit, Write, Bash, Agent, Task`) + hook registration.
  - **Codex (`#79`)**: `~/.codex/agents/ao-*.toml` (`sandbox_mode = "read-only"`, explicit cheap `model` + `model_reasoning_effort = "low"`) + `doctor` check for `[features] multi_agent = true`.
  - **Antigravity**: Guardrail + rules host (no synthetic on-disk `.agents/` compiler target; enforces `Model="flash"|"flash_lite"` and built-in read-only `research`).
  - **Hard Bans**: The `scenes/fast.md` scene is **never** compiled into an `ao-fast` native subagent (2–5s spin-up defeats `<1s` `backend="api"`; note Cursor's cheap model slug `model: fast` remains an allowed model tier). `scenes/exec.md` (`ao-exec`) is deferred to `#80` until scoped-write verification exists.
- Each compiled prompt requires a 1-line receipt (`⚡ AO-Native: <scene> (<host>/<model>)`). Supports idempotent re-runs, `--uninstall`, and `doctor` drift checks.

### 2.3 Security & Boundary Invariants (Fail-Closed)
1. **Zero-Trust Anti-Shadowing (`~/.config/agent-offload/native_agents.json`)**:
   - `init-host` records `(host, name, path, model, readonly, sha256, ao_version)` in user-owned `native_agents.json` (`0o600` on POSIX).
   - **Mandatory Evaluation Order in `_handle_invoke_subagent()`**: Any invocation whose `subagent_type` / agent name starts with `ao-` MUST be evaluated **at the very top of `_handle_invoke_subagent()`** — *before* `_EXPLORE_SUBAGENT_RE`, `[ALLOW_FRONTIER_SUBAGENT]`, and `allow_frontier_subagent` (`prose`/`bypass`) early returns — so that:
     1. Verified cheap `ao-research` (where `tool_input.model` is omitted because it lives in frontmatter) is not falsely blocked by `_EXPLORE_SUBAGENT_RE`.
     2. Unverified or shadowed `ao-review-diff` / `ao-plan` in `prose`/`bypass` workspaces cannot slip past via `allow_frontier_subagent=True`.
   - Verification checks:
     1. The agent exists in `native_agents.json` with a non-flagship cheap model.
     2. No project-level shadowing file of the same name exists under `<cwd>/.{cursor,claude,codex}/agents/`.
     3. The on-disk user-level compiled file's SHA-256 matches `native_agents.json`.
   - Any violation fails closed with **`[UNTRUSTED_NATIVE_AGENT]`**. Non-`ao-*` subagents proceed through the existing immutable security floor unchanged.
2. **Subagent Recursion Isolation (3-Tier Protocol — `#28` markers/leases, `#78` full integration)**:
   - Prevents Brain's context-rot guard from throttling delegated Hands subagents (live-reproduced bug).
   - Exempts active subagent `Read`/`Edit` calls via: (a) host-injected payload markers (`agent_id` / `agent_type` / subagent context — never forgeable prompt text alone), (b) short-TTL per-`agent_id` lease files written by `SubagentStart` and cleared by `SubagentStop` (never disabling Brain globally during parallel runs), and (c) explicit host capability diagnostics in `doctor`.
3. **Native `max_rounds=2` (`#79`)**: Tracked under a fail-closed rounds lock (aligned with `rounds.json` semantics, not fail-open `_guard_lock`) keyed by `scene|session` (and `agent_id` when present) for `ao-review-diff`, blocking Round 3+ with `[MAX_ROUNDS_EXCEEDED]`.

### 2.4 Hook-Driven Native Telemetry (`scripts/audit.py`, `scripts/ui.py`)
- On verified native cheap subagent dispatch (`PreToolUse`) and completion (`SubagentStop` where available), append an honest JSONL record to `audit.jsonl` with `execution_mode: "host_native"`, `backend: "native:<host>"`, `meter_status: "unmetered"`, `duration_ms`, and guardrail catch counters (blocked `inherit` leaks, context-rot nudges, `[UNTRUSTED_NATIVE_AGENT]` blocks).
- Never fabricate USD cost estimates for unmetered native runs. Surface a `Native` badge and Guardrail Protection KPI strip in `offload.py stats` and `offload.py ui`.

## 3. Non-Goals & Guarantee Matrix

- **No MCP Sampling (`sampling/createMessage`)**: Unsupported across Claude Code, Cursor, and Codex; `modelPreferences` are non-binding hints.
- **No Fake Parity**: Publish an honest Guarantee Matrix:

| Capability | External CLI / ACP (`runner.py`) | Host-Native Cheap Subagent (`init-host`) |
|---|---|---|
| Zero external CLI / uses host subscription | No | **Yes** |
| Read-only mechanical enforcement | Layer 1–3 (`pi_guard` / sandbox / SHA-256 snapshot) | **Yes** (host `readonly` / `disallowedTools` / `read-only` sandbox) |
| Scoped-write file allowlist + `--worktree` | **Yes** (file allowlist + `--worktree` + `--verify-cmd`) | Opt-in `--include-exec` (`#80`): mandatory `Owned files:` allowlist + `PreToolUse` path/shell gate + `SubagentStop` snapshot diff audit (no automatic `--worktree`; use external CLI `--worktree` for isolated branches) |
| Cross-family `--council` | **Yes** | Multi-provider hosts only (Cursor opt-in) |
| Exact `$cost` & hard budget caps | **Yes** (`budget.json`) | Unmetered (subscription quota + guardrail ROI telemetry) |

## 4. Acceptance Criteria

- Add `scripts/host_compiler.py` to `LEAF_MODULES` in `tests/test_architecture.py` (enforcing zero `import offload` / `runner` / `jobs` / `ui` / `mcp_server`), and keep `rules/AGENTS.md <= 2,200` chars (`tests/test_install.py`).
- Automated tests prove: recursion exemption without weakening Brain guards, `[UNTRUSTED_NATIVE_AGENT]` fail-closed blocking on project shadowing or file tampering, `fast` ban, idempotent `init-host`/`--uninstall`, `doctor` drift checks, and native telemetry in `stats`/`ui`.
- 4-platform CI (`ubuntu-latest` 3.11/3.12, `macos-latest` 3.12, `windows-latest` 3.12) passes green.
