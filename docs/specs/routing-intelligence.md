# Architecture Spec: Routing Intelligence, Empirical Scoring, Virtual Route Groups & Transparent Receipts

- **Issues**:
  - [#130](https://github.com/JazzuLu/agent-offload/issues/130) — Phase 1: 2×2 Routing Matrix, Anti-Hoarding Burst Guards & Canonical Spec
  - [#129](https://github.com/JazzuLu/agent-offload/issues/129) — Phase 1/2: Readable & Localized `⚡ AO:` Receipt, Reason Codes & Telemetry Switches
  - [#131](https://github.com/JazzuLu/agent-offload/issues/131) — Phase 2: Local Empirical Scoring Engine, First-Class `route_group` Abstraction & Systematic Fallback Architecture
  - [#132](https://github.com/JazzuLu/agent-offload/issues/132) — Phase 3: Capability Baseline Rubric & Brain-Assisted Cold-Path `setup`/`tune`
- **Related**: [#17](https://github.com/JazzuLu/agent-offload/issues/17), [#18](https://github.com/JazzuLu/agent-offload/issues/18) (Bilingual Portal & Docs Sync); [#80](https://github.com/JazzuLu/agent-offload/issues/80) (Native `ao-exec` Scoped Writes)
- **Status**: Reviewed Architecture Spec (Pre-Implementation · Hardened via Independent Claude Opus 5.5 Edge-Case Audit)
- **Hard Constraints**: 100% Python stdlib · Zero resident daemon · `<=5ms` added in-process hot-path overhead (`<=150ms` POSIX / `<=1s` Windows total hook p95) · Hot path never mutates `config.json` · `rules/AGENTS.md <= 2,200` chars (Phase 1 diff `<= +50` chars) · `scripts/runner.py <= 130,000` bytes

---

## 1. Problem Statement & Core Architectural Thesis

External CLI wrappers and `PreToolUse` hooks are easy to replicate. The durable moat of `agent-offload` is **calibrated routing intelligence**: knowing *precisely* what the flagship Brain should keep, what it should delegate to cheaper workers, how to prevent Brain from silently hoarding delegable work, and how to adapt automatically to real-world model/gateway quality on the user's machine.

Today, four structural gaps limit this moat:
1. **Ambiguous Gray Zone & Brain Hoarding**: Coarse heuristics (`1–10 lines`, `>2 files`) leave mid-sized edits, test-fix loops, and multi-command shell explorations unguarded. Brain naturally takes the path of least resistance and burns flagship context/quota.
2. **No Empirical Capability Feedback**: `audit.jsonl` already captures outcomes (`ok`, `low_roi`, `stall_detected`, `read_only_violation`, `[UNVERIFIED_PATH]`), yet none of it feeds back into routing decisions. Brain lacks an objective trust anchor for when to delegate gray-zone tasks or when to stop dispatching a chronically stalling worker.
3. **Opaque Virtual Route Groups / Gateways**: Users increasingly route workers through logical gateway aliases (e.g., LiteLLM, OpenRouter, enterprise/personal routing proxies exposing group names like `worker`, `fast`, `code-cheap`). Bare-model assumptions in `scripts/catalog.py` cannot infer capability band, billing mode, failover ownership, KV-cache stickiness, or model-family diversity for opaque aliases.
4. **Black-Box Decisions & Stale Static Catalogs**: Hardcoding static capability ratings for hundreds of fast-churning models goes stale within weeks, while terse English-only receipts hide *why* Brain handled a step directly or whether a bound worker is degrading.

### Cold-Path / Hot-Path Separation (Foundational Invariant)

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ HOT PATH (per tool call / run · <=5ms added · offline · never edits config)│
│                                                                            │
│  Brain Action ─▶ pre_tool_guard.py (X-axis burst/drift + O_APPEND events)  │
│                       │                                                    │
│                       ├─▶ Brain Direct ──▶ self-reported [L0/L3] receipt   │
│                       └─▶ Offload ──▶ role_pool (model | group:<id>)       │
│                                         + routing_scores.json (read-only)  │
│                                         ─▶ runner.py ─▶ audit.jsonl        │
│                                                      ─▶ routing_scores     │
│                                                      ─▶ ⚡ AO receipt       │
└────────────────────────────────────────────────────────────────────────────┘
                                     ▲
                      verified patch │ (config.json, CAS + TTY for security)
                                     │
┌────────────────────────────────────────────────────────────────────────────┐
│ COLD PATH (low-frequency `setup` / `tune` · user-triggered)                │
│                                                                            │
│  1. offload.py inventory --json (deterministic offline local snapshot)     │
│  2. User's own Brain reads sanitized inventory + docs/routing-baseline.md  │
│     + empirical routing_scores (+ optional web check on public models only)│
│  3. User approves plan ─▶ offload.py tune --apply (Python fail-closed gate)│
└────────────────────────────────────────────────────────────────────────────┘
```

- **Hot path NEVER calls an LLM to route, NEVER hits the network for routing/scoring, and NEVER mutates `config.json`** (state/audit/event logs live exclusively under the shared XDG state root).
- **Cold path leverages the user's own flagship Brain** as a routing architect, bounded by deterministic sanitized Python input gathering and fail-closed Python patch validation.

---

## 2. The 2×2 Brain-Worker Routing Coordinate System (`#130`)

Every coding or research action maps onto two orthogonal axes:

- **X-Axis (Left → Right): Context Pollution & Execution Noise** *(mechanically observable by `pre_tool_guard.py`)*
  - *Low*: single quick read (`<=120` lines), status check, tiny unambiguous edit (`<=10` lines).
  - *High*: multi-file codebase scans, log/CI triage, iterative edit-test-fix loops, full diff audits.
- **Y-Axis (Bottom → Top): Verification & Judgment Cost** *(advisory; applied by Brain with receipt transparency)*
  - *Low (Mechanically Verifiable)*: correctness can be verified rapidly via unit tests, typecheck, linter, or a small bounded diff.
  - *High (Judgment / Primary-Source Bound)*: verifying the answer costs as much cognitive effort as producing it (architecture tradeoffs, subtle concurrency/security root causes, core prose voice, high-density primary-source specs/PRDs).

```text
   Y-Axis: Verification & Judgment Cost (HIGH — advisory, Brain-classified)
    ▲
    │  [TOP-LEFT · L3: Brain Mandatory]      │  [TOP-RIGHT · Dynamic Gray Zone]
    │  Architecture tradeoffs, security/     │  Large refactors, blind design,
    │  concurrency root cause, core voice,   │  ambiguous multi-file features
    │  high-density primary specs/PRDs,      │  -> Default: SPLIT into
    │  2-round failed worker escalations     │     (L1/L2 gather -> L3 decide
    │  (Lossy compression ruins framing)     │      -> L1/L2 execute)
    │                                        │  -> Direct offload ONLY if
    │                                        │     target×scene@gray >= 80
────┼────────────────────────────────────────┼─────────────────────────────────▶ X-Axis:
    │  [BOTTOM-LEFT · L0: Brain Direct]      │  [BOTTOM-RIGHT · L1/L2: Offload]  Context
    │  git status, <=120-line bounded read,  │  Multi-file research, log triage, Pollution /
    │  <=10-line unambiguous edit            │  writing/fixing tests, spec-clear Noise (HIGH —
    │  (Handoff overhead > work cost;        │  scoped edits, review-diff,       guard-enforced)
    │   cumulative edit drift -> L1/L2)      │  fact-check, pure-text `fast`
```

> **Enforcement Honesty**: `pre_tool_guard.py` mechanically observes and enforces **X-axis signals** (burst reads, burst edits, shell exploration/test loops, cumulative edit drift). **Y-axis classification and the `G-trusted` gate are advisory** (applied by Brain using `offload.py show` / `routing_scores.json` and made transparent via self-reported reason codes).

### 2.1 Standardized Routing Reason Codes

Full definitions live in `SKILL.md` (not `rules/AGENTS.md`, which currently sits at `2,147 / 2,200` chars). `rules/AGENTS.md` adds at most `<= 50` chars referencing the compact prefix tags (`[L0|L1|L2|L3|G]`).

| Code | Quadrant | Meaning |
| --- | --- | --- |
| `L0-tiny` | Bottom-Left | Single bounded read (`<=120` lines), tiny unambiguous edit (`<=10` lines), or 1-step status command |
| `L1-noise` | Bottom-Right | High-noise read/log/fact-check delegated to protect Brain context |
| `L2-exec` | Bottom-Right | Mechanically verifiable scoped implementation, test authoring, or diff review |
| `L3-arch` | Top-Left | Architecture, API contract, or tradeoff decision |
| `L3-primary` | Top-Left | High-density primary-source prose/PRD/brief where lossy compression harms quality |
| `L3-voice` | Top-Left | Core editorial voice, framing, or title craft |
| `L3-security` | Top-Left | Subtle security, concurrency, or invariant-critical root cause |
| `L3-escalated` | Top-Left | Escalated back to Brain after `[NEEDS_BRAIN_DECISION]`, `[STALL_DETECTED]`, or `max_rounds=2` |
| `G-split` | Top-Right | Gray-zone task decomposed into `L1/L2` + `L3` stages |
| `G-trusted` | Top-Right | Gray-zone task delegated directly because `target × scene@gray` is in Trusted band (`>=80`, `n_eff>=5`) |
| `override` | Any | Explicit user instruction overriding default routing |

### 2.2 Anti-Hoarding Burst & Drift Guards (`scripts/pre_tool_guard.py`)

Phase 1 adds two X-axis detectors alongside existing `read_burst` and `edit_burst`:

1. **Cross-Platform Shell Classifier & Exploration Burst (`shell_explore_burst`)**:
   - Implement a single table-driven `classify_shell(cmd) -> Literal["status", "explore", "test", "offload", "mutating", "unknown"]`:
     - Normalizes both string commands and argv lists (e.g., Codex `["bash", "-lc", "rg foo"]`).
     - Unwraps common shell/env wrappers up to depth 2 (`bash -lc`, `sh -c`, `zsh -c`, `pwsh -Command`, `powershell -NoProfile -Command`, `cmd /c`, `env VAR=val`, `time`, `uv run`).
     - Splits chained segments on `&&`, `||`, `;`, and `|`, counting a pipeline such as `rg foo | head -n 20` as **one** exploration event.
     - Recognizes POSIX (`rg`, `grep`, `find`, `fd`, `git log`, `git show`, `cat`/`sed`/`head`/`tail`), PowerShell (`Get-Content`/`gc`, `Select-String`/`sls`, `Get-ChildItem`/`gci -Recurse`), Windows `cmd` (`type`, `findstr`, `more`), and test runners (`pytest`, `python -m pytest`, `python -m unittest`, `npx vitest`, `npm test`, `go test`, `cargo test`, `make test`).
     - `unknown` commands are **never** counted (false negatives are acceptable; false positives are not).
   - Default rolling window: **10 minutes** (`>= 4` `explore` commands OR `>= 3` repeated `test` runs without an intervening offload).
   - **Offload Reset Signal (CLI + MCP parity)**:
     - Both `runner.py` and `mcp_server.py` touch a lockless timestamp marker `<state_dir>/last_offload_<sha256(repo_root)[:16]>.ts` on offload start/completion.
     - `pre_tool_guard.py` checks this marker's `mtime` (no lock required) keyed by `git` repo root of `cwd` so MCP offloads reset burst counters just as CLI offloads do.
     - A shell command is classified `"offload"` (exempt) ONLY when `offload.py` is the single non-trivial executable segment (allowing a leading `cd <dir> && python3 .../offload.py ...` wrapper, but never exempting arbitrary chained exploration after `offload.py`).
2. **Cumulative Edit Drift (`l0_drift`)**:
   - **Edits only** (small `<=120`-line read slices keep their fast lockless early-return path and are NOT tracked here).
   - Rolling window: **15 minutes**. Triggers when Brain accumulates `>= 4` distinct code files edited OR `>= 40` cumulative changed lines across tiny edits without an intervening offload.
   - **Deduplication with `edit_burst`**: suppressed if `edit_burst` (currently 3 distinct files in 120s) already fired in the same window so Brain is never double-nudged.
   - Respects existing `prose` / `bypass` / `permissive-read` profile rules (prose files remain in separate buckets).

### 2.3 Recursion Isolation (Tier-0 Addition) & Host/Profile Capability Matrix

- **Tier-0 Subagent Exemption (`AGENT_OFFLOAD_DEPTH`)**:
  - `runner.py` already exports `AGENT_OFFLOAD_DEPTH=1` to spawned worker processes. `_is_subagent_context()` MUST check `int(os.environ.get("AGENT_OFFLOAD_DEPTH", "0")) >= 1` as Tier-0 (ahead of host payload markers and `SubagentStart` leases).
  - Exempts `balanced` burst/drift nudges so delegated Claude Code / Codex / Gemini workers are never nudged to offload their own work, while **preserving the immutable security floor** (credential blocks, `[UNTRUSTED_NATIVE_AGENT]`, anti-`inherit` explore blocks).
  - Antigravity subagent payloads (which lack `SubagentStart` hooks) must be explicitly covered by unit tests and documented in the matrix below.

**Host × Hook-Profile Capability Matrix (Honest Parity)**:

| Host & Hook Profile | `read_burst` / `edit_burst` | `shell_explore_burst` / `l0_drift` | Rework Event Capture | Hook-Observed Direct Ratio (`stats`) | Immutable Security Floor |
| --- | --- | --- | --- | --- | --- |
| Antigravity (`full`) | Yes | Yes | Yes | Yes | Yes |
| Claude Code (`full`) | Yes | Yes | Yes | Yes | Yes |
| Cursor (`full`) | Yes | Yes | Yes | Yes | Yes |
| Codex (`full`) | Yes | Yes | Yes | Yes | Yes |
| Cursor / Claude Code / Codex (`--hook-profile subagent-only`) | **No** | **No** | **No** | **n/a** (`doctor` warns) | **Yes** (subagent gates + native `max_rounds=2`) |

### 2.4 Default Enforcement Posture & Host Permission Safety

- **Default (`balanced` profile) — "Transparent Friendly Guard"**:
  - Emits a concise, 1-time actionable nudge per bucket with a ready-to-run `offload.py run` (or native `@ao-research`) hint, then stays quiet until reset.
  - **Host Permission Non-Interference**: On routine `allow` paths where AO has no objection, `pre_tool_guard.py` MUST emit a neutral pass-through (`{}` / exit 0 where supported by the host schema) rather than an explicit auto-approve decision that bypasses the host's own permission prompts (audit Cursor & Claude Code hook schemas in Phase 1).
- **Strict Mode (Opt-In — NOT a `guard_policy.py` profile name)**:
  - Keep strict enforcement as an explicit mode (`AGENT_OFFLOAD_STRICT=1` or dedicated user-owned flag file) rather than adding `"strict"` to `VALID_PROFILES` (which older builds silently coerce to `"balanced"`).
  - Document explicitly that strict mode expands blocking beyond mutating edits to also hard-block repeated `explore`/`test` shell loops (while `status` commands remain allowed).
- **Hook Latency Budget**:
  - Target: **`<= 5ms` added in-process**; total hook p95 **`<= 150ms` POSIX / `<= 1s` Windows**.
  - Move `backends` (and transitive `api_client`/`concurrent.futures`) to lazy imports inside `pre_tool_guard.py`, enforced via a `python3 -X importtime` CI regression test.

---

## 3. Local Empirical Scoring Engine (`#131`)

### 3.1 Module, Shared State Path & Corruption Safety
- **Leaf module**: `scripts/routing_scores.py`, added to `tests/test_architecture.py:LEAF_MODULES` with sibling allowlist `{"platform_io", "catalog"}` (zero imports of `offload`, `runner`, `jobs`, `council`, `mcp_server`, `ui`).
- **Single Shared State Resolver**: Introduce one shared state-root helper in `platform_io.py` (reconciling `AGENT_OFFLOAD_STATE_ROOT`, `AGENT_OFFLOAD_STATE_DIR`, and `XDG_STATE_HOME`) so `pre_tool_guard.py`, `runner.py`, `audit.py`, and `routing_scores.py` always address the exact same `routing_scores.json` and `routing_events.jsonl`.
- **State files** (mode `0o600` on POSIX, `platform_io.file_lock()` + `atomic_replace()`):
  - `<state_dir>/routing_scores.json` (Beta posterior state; **max 500 entries with LRU eviction**)
  - `<state_dir>/routing_events.jsonl` (lockless `O_APPEND` stream for guard-observed rework candidates; folded lazily by `routing_scores.py` on CLI/MCP read/write so `pre_tool_guard.py` NEVER takes the `routing_scores.json` write lock).
- **Robustness Invariants**:
  - **Pure reads**: Reading scores applies decay in-memory only and NEVER writes to disk.
  - **Clock skew safety**: Clamp `elapsed_days = max(0.0, (now - last_ts) / 86400.0)`.
  - **Corrupt file quarantine**: On parse failure during write, rename to `routing_scores.json.corrupt-<ts>` (`0o600`) instead of silently overwriting; return neutral priors on read.
  - **Forward compatibility**: If `schema_version > SUPPORTED_SCHEMA_VERSION`, enter read-only mode returning neutral priors so an older AO binary never clobbers a newer state file.
  - **Opt-out**: When `telemetry.local_learning = false`, all writes are strict no-ops and reads return neutral priors.

### 3.2 Score Keying & Bucket Separation
Scores are tracked per `(target_key, bucket)` where:
- `target_key`:
  - Raw external model: `ext:<backend>/<canonical_model>`
  - Virtual route group: `group:<backend>/<group_id>`
- `bucket`:
  - Standard scenes: `<scene>` (e.g., `research`, `exec`, `fast`, `fact-check`, `check-plan`, `review-diff`, `independent-plan`)
  - Gray-zone runs: `<scene>@gray` (e.g., `exec@gray`, `independent-plan@gray`) — **separated from standard L1/L2 buckets to prevent score oscillation** where a degraded worker recovers on easy tasks only to repeatedly fail gray-zone tasks.
- **Host-Native Exclusion**: Events with `execution_mode == "host_native"` are **excluded from capability scoring** until host hooks emit verified completion/outcome telemetry (currently `build_native_dispatch_event` records `outcome: "ok"` at dispatch time, which would self-inflate scores without execution evidence).

### 3.3 Unified Signal Classification (`classify_signal`)
Build a single `classify_signal(evt) -> Literal["availability", "config", "capability", "neutral"]` in `routing_scores.py` wrapping `role_pool.classify_outage_error()`:

| Outcome / Condition | Bucket | Effect |
| --- | --- | --- |
| `429`, `5xx`, network/connection error, CLI launch crash (`exit != 0` and `tokens == 0`) | `availability` | Increments `availability.outages_7d` & `last_outage_at`; **0 capability change** |
| `config_error`, auth `401`/`403`, missing binary, `circuit_breaker_tripped` | `config` | Neither capability nor `outages_7d` (prevents tune-hint spam on local misconfig) |
| Context-length overflow (`400`), `escalated` (`[NEEDS_BRAIN_DECISION]`), `max_rounds_exceeded`, `stopped` (user cancel) | `neutral` | **0 capability penalty** (honest escalation and prompt-sizing faults must not punish worker capability) |
| Timeout (`timed_out=True`) with `turns == 0` and `worker_tokens == 0` | `availability` | Treated as upstream hang / gateway retry exhaustion, not model capability defect |
| Timeout (`timed_out=True`) with `turns >= 1` or `worker_tokens > 0` | `capability` | Penalized (`partial_timeout` weighted lighter than empty/stalled timeout) |
| Normal execution (`ok`, `low_roi`, `stall_detected`, `read_only_violation`, `[UNVERIFIED_PATH]`, `[PROXY_MASKING_DETECTED]`, `[FLAGSHIP_LEAK_DETECTED]`, unparseable review verdict) | `capability` | Updates Beta posterior (`α`, `β`) |

- **Fallback Chain Audit Parity**: `runner.py` MUST emit one audit event per attempted candidate in a fallback chain (including when the final candidate raises), keyed by normalized `target_key`, so outages and failures are never undercounted.

### 3.4 Decayed Beta Posterior Math (Eliminating Fixed-Delta Inflation)

Replace naive fixed linear deltas (where `+3 / -8` drifts positive even at a 25% stall rate) with a **Decayed Beta Posterior**:
- Each `(target_key, bucket)` stores `(alpha, beta, prior_alpha, prior_beta, last_event_at)` with prior pseudo-count `prior_n = 4.0`:
  - Matched capability band prior `p0 = 0.72` → `(prior_alpha = 2.88, prior_beta = 1.12)` (initial score `72.0`).
  - Under-qualified band prior (e.g., `fast` band on `exec`) `p0 = 0.55` → `(prior_alpha = 2.20, prior_beta = 1.80)` (initial score `55.0`).
- **Exponential decay before every update and read** (half-life `H = 14 days`, `decay = 0.5 ** (elapsed_days / 14.0)`):
  - `alpha_d = prior_alpha + (alpha - prior_alpha) * decay`
  - `beta_d  = prior_beta  + (beta  - prior_beta)  * decay`
  - `score   = 100.0 * alpha_d / (alpha_d + beta_d)` (strictly bounded in `(0, 100)`, directly interpretable as expected quality rate)
  - `n_eff   = max(0.0, (alpha_d + beta_d) - prior_n)` (true decayed effective sample count)
- **Evidence Weights** (capped per single run at max `Δβ <= 2.5` so stacked tags on one failed run do not double-penalize):
  - **Execution/Read/Fast scenes**:
    - Verified clean `ok`: `Δα = +1.0`
    - `low_roi=True`: `Δα = +0.25, Δβ = +0.75`
    - Partial timeout with usable output: `Δβ = +0.75`
    - `[UNVERIFIED_PATH]` / `[PROXY_MASKING_DETECTED]` / `read_only_violation`: `Δβ = +1.5`
    - `[STALL_DETECTED]` / unproductive timeout (`turns >= 1`): `Δβ = +2.0`
    - Verified Brain rework or user `feedback --down`: `Δβ = +2.5` (Brain-originated `feedback` weighted at `0.5 ×`, i.e., `+1.25`)
  - **Review scenes (`review-diff`, `check-plan`) — Anti-Rubber-Stamp Rule**:
    - Review scenes **NEVER earn automatic `+α`** merely for returning `ok` / `NO_ISSUES_FOUND` (which would reward rubber-stamping). They record **negative capability signals only** (stall, integrity/path defect, unparseable verdict, user `feedback --down`) plus explicit positive user confirmation (`offload.py feedback --up <run_id>`).

*Sanity check*: A worker that stalls 25% of the time (`p = 0.75`) with `Δα = 1.0, Δβ = 2.0` converges to `0.75 / (0.75 + 0.25 * 2) = 60.0` (Standard — NEVER Trusted). Reaching Trusted (`>= 80`) requires sustained `> 89%` clean execution with `n_eff >= 5`.

### 3.5 Conservative Rework Attribution & Operational Bands
- **Rework Attribution (Lockless & False-Positive Safe)**:
  - On `exec` completion (`ok=True`), `runner.py` snapshots repo-relative `touched_files[]` via `git status --porcelain` before/after (mapping `--worktree` paths back to repo-relative paths) and appends a compact record to `recent_exec_files` (max 20 entries, 30-min TTL, keyed by `repo_root` realpath — no unobservable `conv_id`).
  - `pre_tool_guard.py` retains edit line-count metadata (`len(old_string)`, `len(new_string)`, patch hunk lines) and, when Brain edits a file in `repo_root`, appends a 1-line candidate event to `routing_events.jsonl` via `O_APPEND` (zero write lock on `routing_scores.json`).
  - On the next CLI/MCP read/write, `routing_scores.py` lazily folds `routing_events.jsonl` and applies rework (`Δβ = +2.5`, at most once per `run_id`) ONLY when **all** hold:
    1. Exactly **one** recent `exec` run touched that file (skip if ambiguous across parallel/batch runs).
    2. The run was NOT a `--worktree` run being ported into the main tree (exclude worktree runs from auto-rework).
    3. Both thresholds are met within 15 minutes on the same `repo_root`: `>= 20` changed lines AND `>= 2` edits on the worker-edited file.
- **Explicit Feedback (`offload.py feedback --down|--up <run_id>`)**:
  - Surface compact `run=<short_id>` in the `[offload:...]` machine footer so `run_id` is copy-ready.
  - Record `source: "user" | "brain"` (default `"brain"` when `AGENT_OFFLOAD_DEPTH >= 1` or non-TTY; `"user"` on interactive TTY) with Brain-originated feedback weighted `0.5×`.
- **Operational Bands**:
  - **Trusted**: `score >= 80` AND `n_eff >= 5` (advisory eligibility for `G-trusted` in `<scene>@gray`)
  - **Standard**: `50 <= score < 80` OR `n_eff < 5`
  - **Degraded**: `score < 50` AND `n_eff >= 5` (blocked from gray zone; emits `⚠ run 'offload tune'` hint; **never** silently escalates to flagship)
- **Manual Reset**: `offload.py scores reset [<target_key>|--all]`.

---

## 4. First-Class Virtual Route Group (`route_group`) Abstraction (`#131`)

### 4.1 Fail-Closed Top-Level Schema (`config.json`)
To ensure **older AO builds or stale resident MCP processes fail closed** (rather than silently stripping new safety fields from `role_pool` entries), route groups live in a dedicated top-level `route_groups` map and are referenced from `role_pool` using `"group:<id>"` (which older parsers reject as an unknown backend `"group"`):

```json
{
  "route_groups": {
    "worker": {
      "backend": "pi",
      "model": "gateway/group/worker",
      "base_url": "http://127.0.0.1:4000",
      "capability_band": "exec",
      "billing": "subscription",
      "handles_failover": true,
      "cache_sticky": "unknown",
      "family_hint": ["deepseek", "qwen"],
      "may_route_to_flagship": "unknown",
      "allow_flagship_route_group": false
    }
  },
  "role_pool": {
    "worker": ["group:worker", "opencode/qwen3-coder"]
  }
}
```

*(Existing bare-model entries in `role_pool` remain 100% backward-compatible.)*

### 4.2 Field Contracts & Security Invariants

| Field | Allowed Values | Default | Runtime / Guardrail Semantics |
| --- | --- | --- | --- |
| `<group_id>` (map key) | `^[a-zA-Z0-9._-]{1,64}$` (**no `:`**) | required, unique | Stable score key `group:<backend>/<group_id>` and pool dedupe key (eliminates `::` and last-segment collisions) |
| `capability_band` | `"fast"` \| `"read"` \| `"exec"` \| `"strong_review"` | `"read"` | Sets scene eligibility & Beta prior; Phase 2 also adds default `capability_band` mappings for raw models in `scripts/catalog.py` |
| `billing` | `"api"` \| `"subscription"` \| `"free"` | via `get_worker_billing()` | Drives quota-first vs. USD-first accounting |
| `handles_failover` | `bool` | `false` | When `true`, suppresses AO fallback **only to other candidates behind the same gateway** (same `backend + base_url`). Cross-backend independent backups and `cli_crash` (exit != 0, 0 tokens) ALWAYS remain eligible for fallback |
| `cache_sticky` | `true` \| `false` \| `"unknown"` | `"unknown"` | Gateways round-robin by default; `"unknown"` and `false` emit a `doctor`/`show` warning against multi-turn tool scenes (`research`/`exec`) and guide `tune` away from binding non-sticky groups to multi-turn scenes |
| `family_hint` | `list[str]` \| `"mixed"` \| `"unknown"` | `"unknown"` | In `review-diff --council`: `"unknown"`, `"mixed"`, prefix-derived provider names, and `backend:<name>` fallbacks **NEVER** count as distinct families. Prefer observed `resolved_model` families when available; declared-only hints always emit `[COUNCIL_FAMILY_UNVERIFIED]` |
| `may_route_to_flagship` | `true` \| `false` \| `"unknown"` | `"unknown"` | **Fail-closed**: `"unknown"` emits a warning in `doctor`/`show` and blocks unattended `tune` promotion; `true` is rejected from `worker`/`fast`/`review_pool` unless `allow_flagship_route_group: true` is set **via interactive TTY confirmation** (NEVER accepted from `tune --apply`) |

**Absolute Precedence Rule**: `forbidden_models` ALWAYS wins over `allow_flagship_route_group`. If a group's `model` alias OR runtime `resolved_model` matches `is_forbidden_model()` / `forbidden_models`, the allow flag NEVER overrides it.

### 4.3 Runtime Flagship Leak Enforcement & Load-Balanced Drift Detection
- **Runtime Enforcement (`[FLAGSHIP_LEAK_DETECTED]`)**: Whenever a backend stream reports `resolved_model` and it matches `is_forbidden_model()` / `forbidden_models`, `runner.py` immediately marks the run `ok=False`, emits `[FLAGSHIP_LEAK_DETECTED]`, and trips the circuit breaker for that `route_group` until the user fixes the gateway routing or resets it.
- **Load-Balanced Drift Detection**: Because gateways legitimately load-balance across multiple upstream models, do NOT trigger drift on every single `resolved_model` change. Instead, track a decayed distribution of observed `resolved_model` shares per `group_id` and flag `model_drift_detected` only when a newly observed model exceeds **30% decayed share** (prompting `offload.py scores reset group:<backend>/<group_id>`).

---

## 5. Systematic Fallback & Degradation Architecture (`#131`)

Fallback is treated as a **first-class routing subsystem**, not an ad-hoc retry loop. The design strictly separates *infrastructure availability failover* from *empirical quality demotion* while enforcing hard ceilings against flagship leaks, write corruption, and retry storms.

### 5.1 Two Orthogonal Fallback Classes

| Dimension | Class A: Availability Fallback (Automatic) | Class B: Quality Demotion (Score-Driven) |
| --- | --- | --- |
| **Trigger** | External availability outages ONLY: `http_429`, `http_5xx`, `quota_exhausted`, `provider_unavailable`, `cli_missing`, `cli_crash` (`exit != 0`, `0` tokens), or `0-turn / 0-token` hang timeout | Primary `(target_key, scene)` enters **Degraded** (`score < 50`, `n_eff >= 5`) while a same-or-stronger cheap pool backup is **Standard/Trusted** (`score >= 65`) |
| **Non-Triggers (NEVER fall back)** | `config_error` (401/403/invalid model), `read_only_violation`, `[FLAGSHIP_LEAK_DETECTED]`, `circuit_breaker_tripped`, `max_rounds_exceeded`, `context_length_400`, `[STALL_DETECTED]`, or productive timeouts (`turns >= 1` or `tokens > 0`) | Cold-start candidates (`n_eff < 5`) or transient single-run errors |
| **Default Behavior** | Enabled automatically in `role_pool` order (bounded by `max_attempts` and wall-clock budget) | `fallback.quality_demotion: "warn"` (default: keeps user order, appends `⚠ run 'offload tune'`). Opt-in `"auto_same_tier"` dynamically promotes the healthier cheap backup |
| **Canary Recovery** | Automatic via short-lived outage cooldown expiry (`cooldown_until`) | Every `10` runs or `7` days of Beta decay, runs 1 canary trial on the demoted primary (or immediate reset via `offload.py scores reset`) so upgraded models are never exiled permanently |
| **Receipt Marker** | `[FALLBACK: <A> -> <B> (<reason>)]` (redacted when `receipt.redact_targets=true`) | `[DEMOTED: <A>(<score>) -> <B>(<score>)]` |

### 5.2 Hard Safety & Scene-Floor Invariants

1. **Zero Upward Escalation to Flagship (Absolute Ceiling)**:
   - Every candidate in the fallback chain MUST pass `filter_safe_pool_entries()` (no forbidden/flagship models, no `model_control="none"` ACP agents, no unacknowledged `may_route_to_flagship=true` groups).
   - When all safe cheap candidates are exhausted or in cooldown, `runner.py` fails closed with **`[FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]`** listing per-candidate failure reasons so Brain handles transparently as `[L3-escalated]`. It NEVER silently promotes a worker call to a flagship model.
2. **Write-Safety Pre-Mutation Gate (`access="write"` / `exec`)**:
   - Automatic availability fallback on write scenes is permitted **ONLY if the target workspace has zero file mutations** since run start (verified via `snapshot.py` / `git status --porcelain`).
   - If Primary A already wrote partial edits before crashing or hitting `429`, fallback is **hard-aborted** (`[FALLBACK_ABORTED_DIRTY_WORKTREE]`) and escalated to Brain rather than letting Backup B corrupt a half-edited tree.
3. **Scene Minimum `capability_band` & Tool Floor**:
   - Fallback moves **sideways** (cross-provider / cross-backend at equal or stronger cheap band) and NEVER violates a scene's hard floor:
     - `exec`: requires `capability_band in {"exec", "strong_review"}` + `tools=yes` (never falls back to a `fast`-band model that thrashes and inflates cost).
     - `research` / `check-plan` / `fact-check`: requires `capability_band in {"read", "exec", "strong_review"}` + `tools=yes` (never falls back to tool-less `backend="api"`, preserving `[API_REQUIRES_TOOLS]`).
     - `fast`: allows `fast` -> `read` -> `exec` -> local Ollama (`api` preferred; skips slow CLI backups if remaining wall-clock budget `< 10s`).
     - `review-diff --council`: each council slot walks its own fallback list while preserving **disjoint model families**; if fallback forces overlapping or unverified families, emit `[COUNCIL_FAMILY_UNVERIFIED]`.
4. **Gateway Correlation & `handles_failover=true` Deduplication**:
   - When a failed primary is a `route_group` with `handles_failover=true`, skip any subsequent pool candidate sharing the **same `(backend, base_url)` gateway** and jump directly to an independent backend/provider backup (e.g., `group:pi/worker` -> `opencode/qwen3-coder` -> `api/deepseek-chat` or local Ollama).
5. **Cross-Substrate Honesty (`hybrid` mode)**:
   - When `dispatch_mode == "hybrid"` and the entire external CLI pool is exhausted on a read-only scene, emit a structured `[SUGGEST_NATIVE_FALLBACK: @ao-research]` hint to Brain rather than silently switching execution substrates mid-call.

### 5.3 Budgets, Cooldowns & Accounting (`config.json` + `routing_scores.json`)

Declarative switches in `config.json`:

```json
{
  "fallback": {
    "max_attempts": 3,
    "max_total_wall_ms": 180000,
    "outage_cooldown_sec": 120,
    "rate_limit_cooldown_sec": 30,
    "quality_demotion": "warn"
  }
}
```

- **Hard Attempt & Wall-Clock Caps**: At most `max_attempts` (default `3`: 1 primary + 2 backups) per dispatch. Each subsequent attempt receives `remaining_wall_ms`; skip further fallback if `remaining_wall_ms < 15_000` (tool scenes) or `< 3_000` (`fast`).
- **Short-Lived Outage Cooldown (`availability.cooldown_until`)**: Stored per `target_key` in `routing_scores.json` (`120s` for `quota_exhausted`/`provider_unavailable`/`cli_crash`, `30s` for `http_429`). Subsequent runs skip cooled-down targets in `0ms` instead of repeatedly hammering a dead upstream. Explicit user `--backend`/`--model` CLI overrides bypass cooldown.
- **Per-Attempt Audit & Linear Cost Accounting**: Every attempted candidate (including failed outages and a raising final candidate) appends its own `audit.jsonl` event and adds linearly to `budget.json` (preserving v1.6.2 linear multi-fallback accounting).
- **Fallback Readiness Audits (`doctor`, `inventory`, `tune`)**: `offload.py doctor` and `offload.py inventory --json` flag **Fallback Single Points of Failure** (pool length `< 2`, all candidates behind the same gateway/provider, or backup below the scene's `capability_band` floor). Cold-path `offload.py tune` explicitly recommends a **2–3 tier heterogeneous fallback ladder** (`Primary cheap -> Cross-provider/cross-backend backup -> Optional local/free last resort`).

---

## 6. Readable & Localized `⚡ AO:` Receipt & Telemetry Switches (`#129`)

### 6.1 Declarative Config Switches (`config.json`)
All preferences live cleanly in `config.json`; dynamic metrics NEVER enter `config.json`:

```json
{
  "receipt": {
    "style": "v1",
    "mode": "compact",
    "lang": "auto",
    "show_score": true,
    "redact_targets": true
  },
  "telemetry": {
    "local_learning": true,
    "community_opt_in": false
  }
}
```

- `receipt.style`: `"v1"` (default for 1 minor release for 100% backward compatibility with `tests/test_visibility.py` & downstream parsers) | `"v2"` (opt-in readable scene-first layout; promoted to default in the following minor release).
- `receipt.mode`: `"compact"` (1 line) | `"verbose"` (1-line receipt + optional rationale line in CLI/UI).
- `receipt.lang`: precedence is **`config.receipt.lang` -> `AGENT_OFFLOAD_LANG` env -> `"en"`** (no host OS locale guessing; inside MCP, `"auto"` reads the MCP server's environment).
- `receipt.redact_targets`: default `true` for `route_group` entries — renders `pi/group:exec` (backend + capability band) instead of private gateway aliases in copy-ready receipts so users never accidentally leak private proxy/group names into public screenshots or posts (set `false` to show `group_id`).
- `telemetry.local_learning`: `true` (default, strictly local).
- `telemetry.community_opt_in`: `false` (strict default).

### 6.2 User-Facing Echo Relay, Full Event Templates & Batch Fix

**Non-Black-Box Echo Relay Contract (Mandatory):**
- Every completed turn MUST surface a human-readable `⚡ AO:` echo line to the user — never bury offload, fallback, demotion, guard-nudge, or Brain-direct routing decisions inside hidden tool logs.
- For worker runs (including fallbacks, demotions, and exhaustions), AO emits the exact copy-ready `⚡ AO:` line and Brain relays it verbatim. For Brain-direct turns, Brain appends the self-reported 1-line echo so the user always knows *what ran where and why*.

**Complete Echo Templates (`style="v2"`, `compact` 1-line mode):**
- **Worker normal**:
  - `en`: `⚡ AO: exec → pi/group:exec · 18.2s · shielded≈31.4k tok · quota protected (subscription) · score 86 (+1.2)`
  - `zh`: `⚡ AO: 执行 → pi/group:exec · 18.2s · 主脑省≈31.4k tok · 订阅额度模式 · 评分 86 (+1.2)`
- **Worker degraded** (`score < 50`, `n_eff >= 5`): append `· ⚠ run 'offload tune'` (`zh`: `· ⚠ 建议运行 'offload tune'`)
- **Availability Fallback (Class A)**:
  - `en`: `⚡ AO: research → opencode/qwen3-coder [FALLBACK: pi/group:read -> opencode/qwen3-coder (http_429)] · 14.1s · shielded≈48.2k tok`
  - `zh`: `⚡ AO: 调研 → opencode/qwen3-coder [FALLBACK: pi/group:read -> opencode/qwen3-coder (http_429)] · 14.1s · 主脑省≈48.2k tok`
- **Quality Demotion (Class B, `auto_same_tier`)**:
  - `en`: `⚡ AO: exec → opencode/qwen3-coder [DEMOTED: pi/group:exec(44) -> opencode/qwen3-coder(82)] · 22.0s · score 83 (+1.0)`
  - `zh`: `⚡ AO: 执行 → opencode/qwen3-coder [DEMOTED: pi/group:exec(44) -> opencode/qwen3-coder(82)] · 22.0s · 评分 83 (+1.0)`
- **Fallback Exhausted / Dirty-Worktree Abort (Fail-Closed to Brain)**:
  - `en`: `⚡ AO: exec → Brain takeover [FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN] (pi/group:exec: http_429; opencode/qwen3: quota_exhausted)`
  - `zh`: `⚡ AO: 执行 → 主脑接管 [FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]（备选全不可用，未升级旗舰）`
  - Dirty write abort: `⚡ AO: exec → Brain takeover [FALLBACK_ABORTED_DIRTY_WORKTREE] (primary mutated files before outage)`
- **Brain-direct (Honest — No Fabricated Percentages)**:
  - Because no AO code executes on Brain-direct turns, **Brain-direct receipts NEVER include a `session direct %` figure** (which the model would fabricate or hallucinate).
  - Brain-direct receipts carry ONLY the self-reported reason code + optional short human reason, explicitly marked as self-reported:
    - `en`: `⚡ AO: Brain direct [L3-arch] (self-reported) · routing spec tradeoff`
    - `zh`: `⚡ AO: 主脑直办 [L3-arch]（模型自报）· 架构权衡决策`
  - **Hook-Observed Direct Ratio lives ONLY in `offload.py stats`**: computed per repo as `hook_observed_direct_tool_calls / (hook_observed_direct_tool_calls + audit_offload_runs)` (tool-call denominator explicitly documented and labeled `"hook-observed"`). Prints `"n/a"` whenever the active hook profile is not `full`.
- **`verbose` Mode (Optional 2-Line Echo)**:
  - Line 1: identical `compact` `⚡ AO:` receipt.
  - Line 2 (indented `  ↳`): plain-language routing rationale + copy-ready run/action pointer (e.g., `  ↳ run=r-8a1c · why: L2-exec verifiable edit; primary skipped (cooldown 94s) · feedback: offload feedback --down r-8a1c`).

**Hard Formatting Invariants:**
1. Machine-parseable guardrail, fallback, and reason markers (`[STALL_DETECTED: ESCALATE_TO_BRAIN]`, `[FLAGSHIP_LEAK_DETECTED]`, `[FALLBACK: ...]`, `[DEMOTED: ...]`, `[FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]`, `[FALLBACK_ABORTED_DIRTY_WORKTREE]`, `[UNVERIFIED_PATH]`, `[L0-tiny]`..`[L3-escalated]`) **always remain English**.
2. Machine-readable `--json` CLI outputs and JSON-returning MCP tools (`offload(async=true)`, `offload_job`) **NEVER** append trailing prose outside JSON.
3. **Batch Single-Receipt Fix**: Add `OffloadResult.format_for_brain(..., include_receipt: bool = True)` and pass `include_receipt=False` inside `format_batch_for_brain()` so batch runs emit strictly **one** summary `⚡ AO:` receipt (fixing the existing `N+1` receipt duplication).
4. `⚡ AO:` prefix and trailing `update_notice` segment remain pinned for parser stability, verified by a receipt-parser test.

### 6.3 Scoped Telemetry Privacy Contract
- When `telemetry.community_opt_in` is `false` (default), **zero outbound network calls** occur inside `routing_scores`, `audit`, `receipt`, or `inventory` (without `--smoke`) code paths — verified by socket-blocking unit tests scoped to those modules (excluding legitimate network paths like `update_check.py` and worker backends).
- Any future community opt-in submission (deferred until Portal `#17` is live) requires interactive TTY consent (`offload.py telemetry enable --confirm`) and may transmit ONLY anonymized aggregates (`schema_version`, `canonical_model_or_band`, `scene`, `outcome_code`, `duration_bucket`, `ao_version`) — zero prompts, diffs, paths, repo names, usernames, or private gateway aliases.

---

## 7. Capability Baseline Rubric & Brain-Assisted Cold-Path `setup` / `tune` (`#132`)

### 7.1 Capability Baseline Rubric (`docs/routing-baseline.md`)
Instead of a brittle 200-model encyclopedia, `agent-offload` maintains a concise, versioned **4-Band Capability Rubric** (`docs/routing-baseline.md` + default raw-model `capability_band` mappings in `scripts/catalog.py`):

| Band | Target Scenes | Admission Criteria (Cold-Start Priors) |
| --- | --- | --- |
| `fast` | `fast` (tool-less pure text) | TTFT `< 1.5s` (ideally via `backend="api"`), high throughput (`>= 60 tok/s`), reliable JSON/format adherence, ultra-low cost or free/local |
| `read` | `research`, `fact-check`, `check-plan` | Reliable multi-step read-only tool calling (`read`/`grep`/`find`), low path hallucination, strong long-context synthesis without stall loops |
| `exec` | `exec`, single-model `review-diff` | Strong agentic coding & patch accuracy (cold-start signals: Artificial Analysis Coding/Agentic, SWE-bench Verified, Terminal-Bench), clean test-fix iteration without repeating failed commands |
| `strong_review` | `review-diff --council`, `independent-plan`, gray-zone `G-trusted` | High defect-recall adversarial reasoning, verified distinct model family from primary worker/Brain, acceptable latency (`< 90s` typical diff review) |

**Strict Decision Precedence (Highest to Lowest):**
1. Explicit **user-authored** pin in `config.json` (`source: "user"` — NEVER overwritten by `tune`; pins written by `tune` are tagged `source: "tune"` so automated tuning never freezes future learning)
2. Local empirical `routing_scores.json` (`n_eff >= 5` on the user's actual repos & harness)
3. Static `capability_band` Baseline prior (`docs/routing-baseline.md` / `scripts/catalog.py`)
4. Optional external public benchmark lookup (e.g., Artificial Analysis, provider docs) used by Brain during cold-path `setup`/`tune` for **public model IDs only** — Brain MUST NEVER send private `route_group` aliases or gateway URLs in web search queries.

### 7.2 Prompt-Injection-Hardened Cold-Path Workflow (`inventory` -> Brain -> `tune --apply`)
1. **Deterministic Sanitized Inventory (`offload.py inventory --json [--smoke]`)**:
   - Strictly offline and deterministic **modulo `generated_at`** (excluding `--smoke` probe timings from determinism assertions).
   - **Prompt-Injection & Secret Defense**:
     - Wraps all untrusted strings (discovered local/Ollama/OpenRouter model IDs, unpinned repo scene names, group names, error tails) inside an explicit `"untrusted_data"` envelope, strictly sanitized to `^[\w.:/@+-]{1,128}$` (stripping newlines, control chars, and prose instructions).
     - Redacts URL credentials (`user:pass@`), query strings, and key-like tokens from any `base_url` or backend metadata.
2. **Brain Synthesis (User's Own Flagship Model)**:
   - Brain reads `inventory --json` + `docs/routing-baseline.md` (asking 1–2 concise multiple-choice questions for opaque `route_group`s or quota preferences) and emits a structured `tune_plan.json` consisting of **declarative patch ops on an allowlisted set of JSON paths**, carrying `base_config_sha256` (compare-and-swap guard against lost updates).
3. **Fail-Closed Python Writeback (`offload.py tune --validate|--apply <plan.json>` & `--rollback`)**:
   - **Strict config parse**: Loads `config.json` strictly (refuses to apply on corrupt JSON rather than falling back to `{}`).
   - **CAS & Locking**: Acquires `config.json.lock`, verifies `base_config_sha256` matches current on-disk `config.json` (fails closed on drift), validates patch ops against the allowlist (preserving unknown keys from newer/older AO versions outside allowlisted paths).
   - **Human-in-the-Loop Security Choke Point**: Any op touching security-sensitive keys — removing a `forbidden_models` entry, setting `allow_flagship_route_group`, modifying `allow_frontier_subagent`, changing guard profiles, enabling `community_opt_in`, or modifying `family_hint` — **REQUIRES interactive TTY confirmation** and is **hard-rejected whenever `AGENT_OFFLOAD_DEPTH >= 1`** (preventing autonomous Brain or worker self-approval).
   - **Timestamped Backups & Rollback**: Saves timestamped `config.json.bak.<utc_ts>` (retaining last 5 backups, mode `0o600`), atomically replaces `config.json`, and supports `offload.py tune --rollback`.

---

## 8. Architecture Gates, Phased Roadmap & Non-Goals

### 8.1 Module Boundaries & CI Gates (`tests/test_architecture.py`)
- New leaf module `scripts/routing_scores.py` added to `LEAF_MODULES` with explicit import allowlist `{"platform_io", "catalog"}`.
- `scripts/pre_tool_guard.py` MUST NEVER import `update_check`, `runner`, `jobs`, `ui`, or eagerly import `backends`/`api_client`; enforced via AST gate + `-X importtime` CI latency test.
- `scripts/runner.py` MUST stay `<= 130,000` bytes (`RUNNER_MAX_BYTES`); score math, signal classification, and receipt i18n live in leaf modules (`routing_scores.py`, `i18n.py`) with thin wiring in `runner.py`.
- `rules/AGENTS.md` MUST stay `<= 2,200` chars (`tests/test_install.py`) with Phase 1 adding `<= +50` chars (full 2×2 & reason codes live in `SKILL.md`).

### 8.2 Phased Implementation Plan
- **Phase 0 (This Spec PR)**: Merge hardened `docs/specs/routing-intelligence.md` (zero runtime code changes).
- **Phase 1 (`#130` + `#129` Part 1)**: Compact reason-code pointer in `rules/AGENTS.md` (`<= +50` chars) + full 2×2 in `SKILL.md`; `classify_shell()`, `shell_explore_burst`, `l0_drift`, `AGENT_OFFLOAD_DEPTH` Tier-0 exemption, `last_offload_<sha>.ts` MCP/CLI reset marker, lazy `backends` import & neutral `allow` response audit in `pre_tool_guard.py`; `receipt.style="v2"` opt-in + `format_for_brain(include_receipt=False)` batch fix + `receipt`/`telemetry` config switches + hook-observed direct ratio in `stats`.
- **Phase 2 (`#131` + `#129` Part 2)**: Shared state-root helper in `platform_io.py`; leaf `scripts/routing_scores.py` (Decayed Beta Posterior, `scene@gray` split, `classify_signal`, per-attempt fallback audit, lockless `routing_events.jsonl` rework folding, `offload.py scores` & `feedback --up|--down`); top-level `route_groups` map with `"group:<id>"` fail-closed refs, `[FLAGSHIP_LEAK_DETECTED]` runtime enforcement, `30%` share drift detector, honest `--council` family verification, `catalog.py` raw-model `capability_band` defaults, and Section 5 systematic fallback architecture (Class A outage cooldowns + write-safety pre-mutation gate + scene `capability_band` floor + same-gateway skip + optional Class B `auto_same_tier` demotion with canary recovery + `[FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]`).
- **Phase 3 (`#132`)**: `docs/routing-baseline.md`, sanitized `offload.py inventory --json` (including Fallback Readiness SPOF diagnostics), CAS + TTY-gated `offload.py tune --validate|--apply|--rollback` (proposing 2–3 tier heterogeneous fallback ladders), and `SKILL.md` cold-path tuning playbook.
- **Phase 4 (`#17` / `#18`)**: Surface the 2×2 matrix, Baseline Rubric, and host capability matrix on the external bilingual portal once community signal threshold is reached (or explicitly promoted).

### 8.3 Explicit Non-Goals (Anti-Roadmap Protection)
- **No runtime LLM router**: Hot-path tool routing never invokes an extra LLM to classify prompts.
- **No live benchmark scraping**: `agent-offload` Python code never scrapes external leaderboards or websites.
- **No mandatory telemetry**: `community_opt_in` is strictly `false` by default; core functionality works 100% air-gapped.
- **No silent flagship escalation**: A degraded worker (`score < 50`) warns the user and tightens gray-zone delegation; it NEVER silently routes worker tasks to a flagship model.
- **No fabricated metrics**: Brain-direct receipts never invent session percentages; `subagent-only` hook profiles report `"n/a"` honestly.
- **No resident daemon**: All scoring, decay, and lazy event folding run inline on CLI/MCP invocations.

---

## 9. Acceptance Criteria (Across Phases)
1. **Architecture & budget gates green**: `tests/test_architecture.py` (`LEAF_MODULES`, `RUNNER_MAX_BYTES`, `pre_tool_guard` import/latency `-X importtime` test) and `tests/test_install.py` (`rules/AGENTS.md <= 2,200` chars, Phase 1 diff `<= +50` chars) pass on all 4 CI platforms (`ubuntu-latest` 3.11/3.12, `macos-latest` 3.12, `windows-latest` 3.12).
2. **Boundary & guard proofs**: Unit tests verify `classify_shell()` across POSIX/PowerShell/cmd/Codex argv fixtures, `shell_explore_burst` + `l0_drift` triggers and `edit_burst` dedupe, `last_offload_<sha>.ts` MCP reset, `AGENT_OFFLOAD_DEPTH >= 1` Tier-0 exemption, Antigravity subagent payloads, and neutral `allow` pass-through without breaking immutable security floors.
3. **Scoring, `route_group` & fallback proofs**: Unit tests prove Beta posterior convergence (a 25%-stall worker NEVER enters Trusted; `n_eff >= 5` gate; `scene@gray` isolation; review scenes earn negative signals only; `host_native` excluded until completion telemetry exists), outage/config/escalation isolation, lockless rework folding with worktree & multi-run exclusions, 14-day decay + clock-skew clamp + corrupt quarantine + forward-compat read-only mode, `route_groups` fail-closed parsing on legacy pools, `forbidden_models` precedence + `[FLAGSHIP_LEAK_DETECTED]` breaker trip, same-gateway-only `handles_failover`, `30%` drift threshold, `[COUNCIL_FAMILY_UNVERIFIED]` enforcement, write-safety pre-mutation abort (`[FALLBACK_ABORTED_DIRTY_WORKTREE]`), scene `capability_band` floor enforcement, outage cooldown (`cooldown_until`), `max_attempts`/`max_total_wall_ms` caps, opt-in `auto_same_tier` demotion + canary recovery, and `[FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]` with zero upward flagship escalation.
4. **Receipt & privacy proofs**: Unit tests verify `receipt.style="v1"` zero-breakage with existing `tests/test_visibility.py`, `v2` `en`/`zh` + `redact_targets` receipts (including `[FALLBACK: ...]` / `[DEMOTED: ...]` redaction), batch single-receipt (`include_receipt=False`), `run=<id>` footer, English-only guardrail/reason markers, JSON-output purity, and scoped socket-blocking privacy tests when `community_opt_in=false`.
5. **Cold-path tune proofs**: Unit tests verify `inventory --json` sanitization/redaction, Fallback Readiness SPOF diagnostics, and determinism (modulo `generated_at`), `tune --apply` CAS hash check, strict corrupt-config refusal, TTY + `AGENT_OFFLOAD_DEPTH` security-key gate, `source: user|tune` pin preservation, and timestamped backup + `--rollback`.
