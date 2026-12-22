# Worker Prefix KV Cache (90%+) & Latency Optimization Specification (`#162`)

> **Status:** Implementation Spec (`v1.13.0`, Issue `#162`)
> **Owner:** `agent-offload` (`scripts/prompt_cache.py` + thin wiring in `runner.py`, `backends.py`, `stream_parser.py`, `api_client.py`, `role_pool.py`)
> **Constraints:** 100% Python 3.10+ stdlib · `scripts/runner.py <= 130KB` (`<= 126KB` target) · Strict isolation invariants · Windows `.cmd`/`.bat` safety

---

## 1. Goal & Measured Baseline

Across 245 dogfooding runs (`audit.jsonl`), real-world Worker KV cache hit rate averaged **73.7%** (late turns reach **95%–98.9%**), with median latency **120s–138s** and **40% timeout rate**. Root causes: (a) Codex/Kimi inclusive-input double-counting in `backends.py`, (b) dynamic per-run clauses (`declared_scope`, `Time budget`, Round-2 prompt swap) mutating `sys_prompt`, (c) cold session UUIDs on 242/245 runs, (d) serial exploration turns in `review-diff`, (e) inverted static/dynamic ordering and missing cache breakpoints in `api_client.py`, and (f) non-sticky random-weight gateways breaking mid-run affinity.

**Target**: Push real-world Worker KV cache hit rate to **>= 90%** (warm follow-ups & native-harness direct **>= 95%**), cut uncached input tokens/run and median wall-clock latency by **>= 40%**, and drop timeout rate to **< 10%** on native-harness / cache-sticky cohorts — verified via reproducible A/B benchmark (`benchmarks/cache_bench.py`) before updating public website metrics.

---

## 2. Architecture & Mandatory Invariants

### §0. Telemetry Prerequisite — Fix Inclusive-Input Double-Counting
- `scripts/audit.py` computes `kv_hit = cache_read / (input + cache_read + cache_write)` assuming `input` is **uncached** tokens.
- Fix `scripts/backends.py` (Codex `turn.completed`, Kimi `usage`/`token_usage`, Gemini fallback) to subtract `cached_input_tokens`/`cached_tokens` from inclusive `input_tokens`/`prompt_tokens` (`max(0, raw_in - cached)`), matching `api_client.py` and `pi`. Update `tests/test_budget.py` assertions accordingly.

### §1. New Leaf Module `scripts/prompt_cache.py`
- Registered in `tests/test_architecture.py:LEAF_MODULES` with a strict sibling import allowlist: `{"platform_io", "snapshot"}` (plus stdlib).
- Owns user-turn envelope assembly, warm-session store/lease/invalidation, and bounded Round-1 diff preloading so `scripts/runner.py` stays well under `RUNNER_MAX_BYTES = 130_000` (net growth `<= 1KB`).

### §2. Byte-Stable System Prompt & Append-Only User Envelope
- `sys_prompt` MUST contain ONLY the static scene contract (`scene_spec.prompt`) — **never** append `declared_scope`, `Time budget: ~Ns`, or replace `sys_prompt` on Round-2.
- All dynamic per-run fields are assembled by `prompt_cache.build_user_envelope(...)` and **appended** (never prepended) to the user turn so prompt ordering is strictly:
  `[static system] -> [static user context: INLINED_FILES / diff preload] -> [user prompt] -> [append-only dynamic envelope: declared_scope, Time budget, Round-2 delta]`.
- **Contract update**: Update `tests/test_scenes_v16.py` to assert Round-1 static `sys_prompt` is preserved on Round-2 while `round2_prompt` is appended to the user turn.
- **Spill safety (`scripts/stream_parser.py`)**: Keep `sys_prompt` inline & byte-stable when `final_prompt` spills **ONLY on non-batch binaries** (`not platform_io.is_batch_wrapper(binary)`). On Windows `.cmd`/`.bat` shims, retain full combined spill so `_BATCH_META_CHARS` / `cmd.exe` safety and `tests/test_platform_io.py` remain intact. Keep `runner._prepare_cli_prompt` exported.

### §3. Safe Short-TTL Warm Session Reuse
- Stored in `STATE_DIR / "warm_sessions.json"` (atomic replace, `0o600`, exclusive lease lock).
- Default `warm_session_ttl_sec = 270` (safe margin under Anthropic's 300s ephemeral TTL; configurable via `config.json` `cache.warm_session_ttl_sec`), `max_context_tokens = 60_000`.
- **Eligible scenes**: `research`, `review-diff` (including Round-2), `check-plan` (including Round-2), plus clean timeout/429/5xx retries (`turns >= 1`).
- **Key**: `(scene, realpath(cwd), backend, model, thinking, scene_sha256)`.
- **Invalidation & Hard Exclusions**:
  - `research` & `check-plan`: invalidate on `(git HEAD + snapshot_git_state dirty fingerprint)` change.
  - `review-diff` Round-2: invalidate on `git HEAD` change; allow dirty-tree edits since Round-1 and inject a compact changed-files delta into the Round-2 user envelope.
  - **NEVER reuse** for: `independent-plan` (blind isolation), `fact-check` (untrusted web), `exec` (write isolation), `worktree=True`, `run_batch()` concurrency, fallback attempts (`idx > 0`), any `route_group` where `cache_sticky != True`, or after `stall_detected` / `wrapup_triggered` / `read_only_violation` / `config_error` / HTTP `400`.
  - **Backend ID contract**: `pi` accepts synthetic session IDs; non-`pi` resumable CLIs (`claude`, `kimi`, `opencode`) ONLY reuse a backend-emitted `backend_session_id` captured from a prior clean run.
  - **Accounting isolation**: Warm-session reuse MUST NOT alter `_round_key` (`max_rounds`) or circuit-breaker keys.

### §4. Bounded `review-diff` Round-1 Diff Preload
- On `review-diff` **Round-1 only** when `--files` is omitted and repo is a git worktree: run `git --no-optional-locks diff HEAD` (fallback `git diff --cached` + `git diff` on unborn HEAD), exclude sensitive paths (`is_sensitive_path`), redact secrets, and inject bounded `git diff --stat` + unified diff **before** the user prompt.
- Size caps: `<= 8KB` on POSIX / Windows `.exe`; `<= 2.5KB` (or stat-only) on Windows `.cmd`/`.bat` shims so batch safety is preserved. Never preload full diff on Round-2.

### §5. API Cache Breakpoints, `cache_sticky` & Native-Harness Guidance
- **`scripts/api_client.py`**: Reorder user payload to place static `[INLINED_FILES]` **before** dynamic `user_prompt`; for Anthropic, attach `cache_control: {"type": "ephemeral"}` at the static prefix boundary when estimated static prefix (`system + inlined`) `>= 1,024` tokens; for OpenAI-compatible wire calls (`provider == "openai"`), send deterministic `prompt_cache_key = sha256(repo + scene)[:16]`.
- **`scripts/role_pool.py`**: In `select_fallback_candidates()`, soft-deprioritize explicit `cache_sticky is False` behind direct models / `cache_sticky is True` on `requires_tools=True` scenes (never drop sole candidate; leave `"unknown"` warning-only so `tests/test_route_groups_fallback.py` stays green). Warm-session reuse is hard-disabled whenever `cache_sticky != True`.
- **`scripts/doctor.py` / `scripts/routing_tune.py`**: Surface non-breaking native-harness-first guidance (match models with their native CLI harness — e.g. `grok`, `kimi`, `codex`, `claude` — instead of cross-gateway random-weight pools) without altering existing warning-code contracts.

---

## 3. Non-Goals & Acceptance Criteria

- **Non-Goals (Issue `#163`)**: First-class `grok` CLI backend adapter and cross-host `Stop` hook feasibility evaluation.
- **Acceptance Criteria**:
  1. All unit tests pass (`python3 -m unittest discover -s tests -q`), including new `tests/test_prompt_cache.py`, updated `tests/test_budget.py` / `tests/test_scenes_v16.py`, and `tests/test_architecture.py` (`prompt_cache` strict allowlist, `runner.py <= 130KB`).
  2. `benchmarks/cache_bench.py` reports **uncached input tokens/run**, **p50/p90 latency**, **timeout rate**, and **KV cache hit rate** stratified by cohort (cold single-run vs warm follow-up; native/direct vs sticky route_group), demonstrating `>= 90%` hit rate on the target cohort.
  3. 2-round `--council` ReviewLoop + 4-platform CI green.
