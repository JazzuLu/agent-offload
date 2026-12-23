# Architecture Spec: Routing v2 Hardening, `route_groups` Closure, Empirical Diagnostics & Dynamic Price Sync

> **Status:** Hardened v2 (Adversarially Reviewed by `Brain · routing group (High)` + `grok-4.7-build-fast` AO `check-plan`; all 6 HIGH + 6 MEDIUM findings incorporated)
> **Supersedes / Hardens:** [`docs/specs/routing-intelligence.md`](routing-intelligence.md) (`#133`) & [`docs/routing-baseline.md`](../routing-baseline.md) (`#132`)
> **Target Version:** `v1.14.x` · **Hard Constraints:** 100% Python stdlib; `scripts/runner.py` currently `126,516` B LF / `129,550` B CRLF-equivalent vs `RUNNER_MAX_BYTES = 130_000` (~450 B Windows headroom → **net delta MUST be `<= 0` B**); `rules/AGENTS.md` `2,199 / 2,200` chars (**zero byte growth**); `pre_tool_guard.py` lazy-import & `-X importtime` CI gate.

---

## 1. Problem Statement & First-Principles Diagnosis

In 2026 agentic coding (10–20× token amplification across tool loops), the **Model Pareto Kill Line** (intelligence × cost × speed × KV-cache efficiency) shifts every 3–6 weeks. A full codebase + live multi-harness audit (`grok`, `pi`, `opencode`, `codex`, `kimi`, `ollama`) exposed **two compounding architectural failures**:

1. **`MODEL_CATALOG` conflates 4 lifecycles into one static dict**:
   - *Model family derivation* (prefix-stable), *flagship safety gating* (security-critical), *USD token pricing* (changes monthly), and *capability-band routing* (changes every release).
   - Because these live in static code (`scripts/catalog.py`, plus fragmented regex/token lists across `backends.py:79-81`, `pre_tool_guard.py:99-115`, `guard_policy.py:36`, `host_compiler.py:53-64`), a 1-month lag causes silent budget bypasses, inflated savings, broken council diversity, false blocks on cheap native models (`Gemini Helium`/`Hydrogen`), and false floor-drops of strong fast workers (`grok-4.7-build-fast`).
2. **`#133/#137` (`route_groups` & `routing_scores`) landed structures and unit tests, but left hot-path wires disconnected**:
   - **Key split**: `role_pool.py:288-294` queries `group:<backend>/<id>`, while `routing_scores.py:1005-1010` writes `ext:<backend>/<alias>` (dropping `group_id`, `gray`, and `capability_band`).
   - **Ghost `resolved_model`**: declared at `runner.py:233`, assigned **nowhere** in `backends.py`/`stream_parser.py`/`api_client.py` — leaving `[FLAGSHIP_LEAK_DETECTED]` and 30% drift detection dead.
   - **Council dead code**: `council.py:69-70` early-returns on truthy `family="unknown"` (`catalog.py:311-314`), making `_FAMILY_PATTERNS` (`council.py:72-74`) dead code for all uncatalogued models; `verify_council_family_diversity()` (`council.py:86`) is called only in `tests/test_route_groups_fallback.py`.
   - **Canary recovery deadlock**: `role_pool.py:366` checks `runs_total % 10 == 0` on the *demoted* primary whose `runs_total` never increments once demoted (no 7-day fallback either).
   - **Review-scene one-way ratchet**: `routing_scores.py:503-515` awards `Δα=0` on clean reviews forever while deducting `Δβ` on faults — making recovery impossible via clean runs.
   - **Dead rework pipeline**: `routing_scores.py:667` (`record_exec_files`) has **zero callers**, and `fold_rework_events` (`routing_scores.py:847`) truncates `routing_events.jsonl` in place while `pre_tool_guard.py` appends locklessly.
   - **Outage split-brain**: `role_pool.py:482-483` returns `None` for all `timed_out=True` and has no `cli_crash` path, contradicting `routing_scores.py:284-293` and Spec §5.1.
   - **Live Harness boundaries**: `opencode run` hangs 30s without `--standalone` (`backends.py:1053`); `pi` via Magpie fabricates `$2/$6` cost with `totalFromProvider: false` (`stream_parser.py:381`); `pi`/`opencode` via Magpie never expose upstream `resolved_model` in stdout; `grok` headless `--tools` does not suppress host MCP tools (`codegraph__codegraph_explore` abort); `api_client.py:508` forces `cost_usd = 0.0`.

### Core Architectural Thesis
1. **Separate the 4 lifecycles cleanly**: pure-rule Family + single-source Safety Gate (`guard_policy.py`), opt-in cold-path Pricing Sync (`catalog_sync.py`), Brain-driven Cold-Path Kill-Line Tuning (`inventory → Brain → tune`), and Empirical Scoring + Cold-Path EWMA Diagnostics (`routing_scores.py`).
2. **Fail honestly, never silently**: `unpriced != $0`; `opaque proxy != verified family`; `totalFromProvider: false != real billing`; `model_overrides.family != verified diversity`.
3. **Close every existing wire before adding new surface**: zero dead functions, zero key mismatches, zero lock races, zero silent deadlocks.

---

## 2. Unified Model Identity, Family & Safety Gate (`scripts/guard_policy.py`)

To satisfy `test_pre_tool_guard_lazy_backends_import` (`tests/test_architecture.py:145-156`) and keep `routing_scores.py` strictly inside its `{"catalog", "platform_io"}` allowlist (`tests/test_architecture.py:125-132`):
- **Import DAG (strictly acyclic)**:
  - `guard_policy.py` imports stdlib + `platform_io` (already imported at `guard_policy.py:26` for atomic save). **NEVER imports `catalog`, `backends`, `api_client`, or `host_compiler`**.
  - `catalog.py`, `backends.py`, `council.py`, `pre_tool_guard.py`, `host_compiler.py` import model parsing, family derivation, and safety checks from `guard_policy.py`.
  - `routing_scores.py` continues importing only `platform_io` and `catalog` (reaching family/policy helpers via `catalog`).

### 2.1 Structured Model ID Parsing (`parse_model_ref`)
Replaces ad-hoc `rsplit("/", 1)` and `split(":", 1)` in `catalog.py:226-235`:
- Returns `ModelRef(raw, provider_prefix, leaf, tags, effort, has_free_tag, canonical_base)`.
- **Tag preservation**: parses `:free`, `:batch`, `:tee`, `:exacto`, `:nitro`, and thinking suffixes (`:low`, `:medium`, `:high`, `:xhigh`, `:minimal`) **before** lookup. `:free` is preserved as `has_free_tag=True` (never silently discarded before pricing lookup; see §6.2 for anti-spoofing rule).
- **Exact-first date stripping**: lookup tries **exact normalized leaf first** (preserving snapshot-specific pricing like `deepseek-v4.1-flash-1214`), and strips trailing `-(?:20\d{2}-?\d{2}-?\d{2}|20\d{6}|\d{4})$` **only on fallback miss** (retaining compact `20\d{6}` support from existing `catalog.py:_DATE_SUFFIX_RE`).
- **Host display-name normalization**: strips parenthesized UI effort suffixes (e.g., `"Gemini Helium (Medium)"` → canonical `"gemini-helium"`, `effort="medium"`) inside `pre_tool_guard.py` and `lookup_model`, while keeping strict `_SAFE_MODEL_ID_RE` validation for CLI argv / compiled frontmatter.

### 2.2 Single-Source Family Derivation (`infer_model_family`)
Strict precedence (eliminating the `council.py:69-70` `"unknown"` short-circuit bug):
1. **Selection-only user hints (`strict_verified=False` ONLY)**: `config.json` `model_overrides.<canonical_or_raw>.family` or `route_groups.<id>.family_hint`.
   - **Security invariant (`strict_verified=True`)**: `strict_verified=True` **STRICTLY IGNORES** `model_overrides.family` and `family_hint`! User-configured overrides may guide pre-run *selection* (including air-gapped/custom models), but **NEVER** pass verified diversity — they always emit `[COUNCIL_FAMILY_UNVERIFIED]` unless proven by observed `resolved_model` + anchored token rules.
2. Catalog entry `family`, **ONLY if `family not in ("", "unknown", "mixed")`**.
3. **Token-anchored `_FAMILY_PATTERNS`** on normalized `leaf` (delimited by start/end or `[-_./:\s]`, NEVER raw substring `in` to prevent false matches on `o1`/`o3`/`o4`/`gpt`):
   - `anthropic`: `claude`, `opus`, `sonnet`, `haiku`, `fable`
   - `openai`: `gpt`, `o1`, `o3`, `o4`, `codex`, `astra`
   - `google`: `gemini`, `helium`, `hydrogen`, `neon`, `carbon`
   - `xai`: `grok`
   - `deepseek`: `deepseek`
   - `zhipu`: `glm`, `glm4`, `glm5`
   - `alibaba`: `qwen`
   - `moonshot`: `kimi`, `moonshot`
   - `minimax`: `minimax`
   - `stepfun`: `step`, `stepfun`
   - `meta`: `llama`
   - `mistral`: `mistral`, `devstral`, `codestral`
4. In `strict_verified=True` mode: return `"unknown"` (NEVER derive family from opaque gateway prefixes like `magpie/` or `backend:<name>`).

### 2.3 Unified Flagship & Cheap-Subagent Gate
Eliminates split-brain across `backends.py:79-81`, `pre_tool_guard.py:99-115`, `guard_policy.py:36`, and `host_compiler.py:53-64` without breaking existing cheap variants (`gpt-5-mini`, `gpt-5.4-mini`, `claude-haiku-4-5`, Cursor `fast`, `grok-code-fast-1`):
- **Tier 1 — Hard-Deny Flagship Tokens (`_HARD_FLAGSHIP_TOKENS`, token-anchored)**: `opus`, `sonnet`, `pro`, `carbon`, `neon`, `fable`, `astra`. **ALWAYS DENY**, even when combined with `fast`/`mini`/`flash` (e.g., `pro-fast`, `opus-mini`, `carbon-fast` are strictly blocked).
- **Tier 2 — Generation Stems (`_FLAGSHIP_STEMS`)**: `gpt-5`, `gpt-6`, `claude-4`, `claude-5`, `grok-4` (and bare `o1`/`o3`). **DENY UNLESS** paired with a delimited cheap-variant token (`_CHEAP_VARIANT_TOKENS`: `mini`, `nano`, `flash`, `flash_lite`, `haiku`, `lite`, `micro`, `small`) OR an exact canonical match in `_EXPLICIT_CHEAP_EXCEPTIONS` (`{"grok-4.7-build-fast"}`).
- **Cheap Subagent Tokens (`_CHEAP_SUBAGENT_TOKENS`, token-anchored)**: `flash`, `flash_lite`, `haiku`, `fast`, `mini`, `nano`, `spark`, `helium`, `hydrogen` (preserving `fast` for `tests/test_pre_tool_guard.py:954`, Cursor `fast`, and `grok-code-fast-1`).
- **Fail-Closed Evaluation Order**:
  1. Explicit user `forbidden_models` ALWAYS wins (absolute ceiling).
  2. Exact canonical match in `_EXPLICIT_CHEAP_EXCEPTIONS` → allow (never wildcard `*fast*`).
  3. Any `_HARD_FLAGSHIP_TOKENS` match → **DENY**.
  4. Any `_FLAGSHIP_STEMS` match without a `_CHEAP_VARIANT_TOKENS` sibling → **DENY**.
  5. For native subagents (`is_cheap_subagent_model`): deny bare `""`/`"inherit"`, allow only if matching `_CHEAP_SUBAGENT_TOKENS`, `ALLOWED_SUBAGENT_MODELS`, or `guard_policy.allowed_cheap_subagent_models`.
  6. **Cold-path price guardrail** (`setup`/`doctor`/`tune` only): if local synced price cache shows `input >= $2.50/1M` or `output >= $12.00/1M` for an uncategorized model ID, emit `[HIGH_PRICE_MODEL_WARNING]` and require interactive TTY confirmation in `tune --apply`.

---

## 3. Multi-Harness Adapter & Observability Contract

### 3.1 `resolved_model` Extraction & Explicit Opacity (`resolved_model_observable`)
Every backend parser returns `(text, usage, resolved_model)` where `resolved_model: str | None`:

| Backend | Extraction Source | Direct Observable? | Behind Magpie / Opaque Proxy? |
| --- | --- | --- | --- |
| `grok` / `claude` | Highest-token key in `modelUsage` dict (fallback: top-level `model`) | **Yes** (`grok-4.7-build-fast`) | Depends on gateway |
| `gemini` | Highest-token key in `stats.models` dict | **Yes** | Depends on gateway |
| `api` | Top-level `response["model"]` (OpenAI/Anthropic) or `modelVersion` (Gemini) | **Yes** | **Yes** if proxy rewrites `model` |
| `codex` / `kimi` | `turn.completed.model` / `response.model` if present in NDJSON | Best-effort | Best-effort |
| `pi` | `message.model` ONLY when distinct from requested `route_group` alias | **Yes** (direct) | **No** (`group/worker` echoed → `None`) |
| `opencode` | Event `model` / `modelID` if present & distinct from alias | Best-effort | **No** (omitted → `None`) |

**Anti-Illusion Invariant**:
- If a `route_group` executes and `parsed_model` is empty OR normalizes equal to the configured route-group alias (`group/worker`, `magpie/group/worker`, `openrouter/auto`), `runner.py` sets `res.resolved_model = None` and `res.resolved_model_observable = False`.
- `show`, `doctor`, and `council` explicitly surface `opaque (upstream unverified)` for such groups rather than implying active runtime leak/drift detection.

### 3.2 Live-Verified Harness Boundary Fixes
1. **`opencode` (`scripts/backends.py:1053`)**:
   - Pass `--standalone` alongside `--archived --format json` by default (`OFFLOAD_OPENCODE_USE_DAEMON=1` opt-out) to eliminate the 30s background-daemon hang verified on `opencode v2.5.1`.
   - Parse `part.tokens.reasoning` into `usage.reasoning_tokens`.
2. **`pi` (`scripts/stream_parser.py:292-381`)**:
   - Inspect `usage.cost.totalFromProvider`.
   - When `totalFromProvider is False`, **do NOT treat `usage.cost.total` as authoritative provider billing** — set `raw_worker_cost = 0.0` (with `cost_from_provider = False`) so pricing falls through §6.2 honestly instead of recording Pi's hardcoded `$2/$6` placeholder as real spend.
3. **`grok` (`scripts/backends.py` + `scripts/routing_scores.py`)**:
   - In read-only headless runs (`--permission-mode plan --tools read_file,grep,glob,list_dir`), host-installed MCP tools (e.g., `codegraph__codegraph_explore`) can still be proposed and abort execution (`permission required: <mcp_tool>`).
   - **Two-layer mitigation**:
     1. Append an explicit headless harness constraint to `grok` rules: *"Headless mode: use ONLY built-in file tools (`read_file`, `grep`, `glob`, `list_dir`); NEVER call external MCP tools."*
     2. In `classify_signal`: detect `permission required: <tool>` in stderr/error when `turns <= 2` and `output_tokens < 1000` → classify as **`config` (`headless_mcp_permission_blocked`)** so host MCP misconfiguration never corrupts model capability scores, and emit `[HEADLESS_MCP_BLOCKED]`.
4. **`api` (`scripts/api_client.py:419-508`)**:
   - Extract `resolved_model`, `reasoning_tokens` (`completion_tokens_details.reasoning_tokens` / `thoughtsTokenCount`), and upstream `usage.cost` (when present, e.g., OpenRouter) instead of forcing `cost_usd = 0.0` unconditionally.

---

## 4. `route_groups` End-to-End Closure & `council` Integrity

### 4.1 Unified `target_key` & Result Context Propagation
Eliminates the left-pocket/right-pocket key mismatch:
- Add metadata fields on `OffloadResult`: `group_id: str | None = None`, `capability_band: str | None = None`, `is_gray: bool = False`, `resolved_model_observable: bool | None = None`, `demoted_primary_key: str | None = None`, `is_canary_run: bool = False`.
- When `runner.py` dispatches a `route_group` candidate (`_route_group_def`), it stamps `res.group_id` and `res.capability_band`.
- `routing_scores.fold_and_record_result()` computes `tk = make_target_key(res.backend, res.model, group_id=res.group_id)` — **byte-identical** to `role_pool.candidate_target_key()`.
- `audit.jsonl` persists `group_id`, `resolved_model`, `resolved_model_observable`, and `cost_status`.
- `offload.py feedback --up|--down` reads `group_id` from the matched `audit.jsonl` record so feedback lands on the exact `group:<backend>/<id>` key.

### 4.2 Billing, `model_overrides` & Shared-Gateway SPOF (`config.json`)
Backward-compatible optional config fields:
```json
{
  "route_groups": {
    "magpie-worker": {
      "backend": "pi",
      "model": "magpie/group/worker",
      "base_url": "http://127.0.0.1:4000",
      "capability_band": "exec",
      "billing": "subscription",
      "quota_pool": "magpie-default",
      "handles_failover": true,
      "cache_sticky": false,
      "family_hint": ["deepseek", "zhipu"],
      "may_route_to_flagship": false
    }
  },
  "model_overrides": {
    "internal/corp-coder-70b": {
      "family": "qwen",
      "capability_band": "exec",
      "billing": "free"
    }
  }
}
```
- **Billing Precedence in `catalog.get_worker_billing()`** (preserving existing `tests/test_billing_and_low_roi.py:42-49` contracts when `route_groups`/`model_overrides` are absent):
  `route_groups.<group_id>.billing` → `role_pool` exact `(backend, model)` entry `billing` → `model_overrides.<model>.billing` → `backends.<bk>.billing` → `role_pool` backend wildcard → global `worker_billing` → `native:*` (`subscription`) → default `api`.
- **Same-gateway & shared-quota SPOF detection (`role_pool.py`)**:
  - `should_skip_same_gateway()` resolves `base_url` from `cand.get("base_url")` OR `backends.<bk>.base_url` so bare pool entries behind the same gateway are matched accurately.
  - `audit_fallback_readiness()` warns on: (a) `len(pool) == 0` (currently missed), (b) `len(pool) == 1` SPOF, (c) all pool entries sharing `(backend, base_url)` or `quota_pool`, (d) `cache_sticky != True` on multi-turn scenes, (e) `may_route_to_flagship == "unknown"`, (f) active flagship-leak breakers.

### 4.3 Real Flagship-Leak Circuit Breaker (§4.3 Closure)
- When `res.resolved_model` matches `is_forbidden_model()`:
  1. `runner.py` marks `res.ok = False`, `res.flagship_leak_detected = True`.
  2. `routing_scores.record_run_outcome()` sets persistent `avail[target_key]["flagship_leak_blocked"] = True`, `flagship_leak_model = res.resolved_model`, `flagship_leak_base_url = resolved_base_url`.
  3. `role_pool.select_fallback_candidates()` **hard-skips** both the leaking `target_key` AND any sibling candidate sharing the same non-empty `(backend, base_url)` with reason `flagship_leak_breaker`.
  4. Provide dedicated **`offload.py scores unblock <target_key>`** (clears only the leak breaker without wiping historical Beta scores; `doctor` surfaces active breakers prominently).

### 4.4 `council.py` Diversity Enforcement Closure
- `select_council_reviewers()` uses the fixed `guard_policy.infer_model_family(..., strict_verified=False)` (so `model_overrides` and `family_hint` assist selection without `"unknown"` collapsing).
- `run_council_review()` **MUST invoke `verify_council_family_diversity()`** post-run (`strict_verified=True`) against observed `resolved_model`s.
  - If two reviewers resolve to the **same verified family** → emit `[COUNCIL_SAME_FAMILY_WARNING: <family>]` in the report and receipt.
  - If either reviewer is an opaque route group (`resolved_model_observable=False`) or relied only on `family_hint`/`model_overrides.family` → emit `[COUNCIL_FAMILY_UNVERIFIED]`.

### 4.5 Onboarding & Visibility Closure (`setup_wizard`, `show`, `doctor`, `ui`)
- **`setup_wizard.py`**: detect gateway group aliases (`*/group/*`, `*/auto`, `litellm/*`) and guide creating `route_groups.<id>` + `"group:<id>"` pool ref; replace hardcoded obsolete `NON_LISTABLE_HINTS` (`gemini-2.5-flash`, `gpt-5-mini`) with family-neutral or synced-cache guidance.
- **`offload.py show`**: display configured `route_groups` explicitly (`group:<id> → backend/model [band, billing, sticky, observable]`) alongside `role_pool` and `ready backends`.
- **`doctor.py`**: invoke `role_pool.audit_fallback_readiness()` and surface empty pools, opaque groups, active leak breakers, and stale price cache (`> 30d`).

---

## 5. Scoring Engine v2 (`scripts/routing_scores.py`)

**Schema Compatibility Invariant**: **Keep `SCHEMA_VERSION = 1`!** All new fields (`ewma_*`, `demoted_skips`, `demoted_since_ts`, `review_trusted_unlocked`, `drift_alert`, `pending_rework_events`, `flagship_leak_blocked`) are strictly additive optional keys with `.get()` defaults, preventing older resident processes from flipping `routing_scores.json` into empty read-only mode (`routing_scores.py:346-348`).

### 5.1 State-Machine & Concurrency Bug Fixes
1. **Review-Scene Evidence-Graded Scoring with Stored-α Clamp (Fixes One-Way Ratchet & Prevents Trusted Farming)**:
   - Bare/citation-less `ok` review (`verified_citations == 0`) → **`Δα = 0.0`** (preserves `tests/test_routing_scores.py:78-93` 100%).
   - Evidenced clean review (`ok`, structured severity/verdict, `>= 1` verified `file:line` citation, zero `unverified_paths`, zero `unparseable_verdict`) → adds `Δα = +0.35`, **clamped at storage time** so that `alpha / (alpha + beta) <= 0.799` (score `<= 79.9`, NEVER entering `Trusted`) unless `rec["review_trusted_unlocked"] is True` (set ONLY by explicit `feedback --up` or verified Round-2 defect catch). Allows clean recovery from transient stalls without ever farming `Trusted`.
2. **Canary Recovery Deadlock Fix — Pure Read-Only Selector (`role_pool.py:366`)**:
   - `role_pool.select_fallback_candidates()` and `routing_scores.get_score()` remain **100% pure read-only** (never mutate disk during `show`/`doctor`/selection!).
   - Selection logic checks `demoted_skips >= 10 OR (demoted_since_ts > 0 and now - demoted_since_ts >= 7 * 86400)` to arm a single canary trial on the demoted primary, returning `demoted_primary_key` / `is_canary_run` metadata to `runner.py`.
   - **Post-dispatch mutation ONLY** (`record_run_outcome` / `fold_and_record_result`):
     - When a real run completes after skipping `demoted_primary_key`, increment `demoted_skips += 1` (and initialize `demoted_since_ts = now` if `0`).
     - When a real `is_canary_run` completes, reset `demoted_skips = 0` and refresh `demoted_since_ts = now`.
   - Cold-start backup guard: `auto_same_tier` promotes a backup only if `b_sc["score"] >= 65.0` AND (`b_sc["n_eff"] >= 2.0` OR `p_sc["score"] < 40.0`).
3. **Lock-Free Rework Attribution via Atomic Rotation (`os.replace`) — Zero `O_APPEND` Race**:
   - `runner.py` calls `routing_scores.record_exec_files(...)` on successful `access == "write"` runs (thin 3-line hook).
   - `pre_tool_guard.py` continues lockless `O_APPEND` writes to `routing_events.jsonl` (zero hook latency regression!).
   - `fold_rework_events()` **NEVER truncates `routing_events.jsonl` in place**:
     1. Atomically rotate `routing_events.jsonl` → `routing_events.processing.<pid>.<ns>.jsonl` via `os.replace()` (concurrent `O_APPEND` writers cleanly create/append to a fresh `routing_events.jsonl`).
     2. Under the `routing_scores.json` file lock, merge newly rotated events into `store["pending_rework_events"]`, prune entries older than `now - REWORK_WINDOW_SEC` (capped at 200 items), attribute eligible reworks to the matched run's **actual `scene`** (not hardcoded `"exec"`), remove consumed events, save `routing_scores.json`, and unlink the rotated file.
4. **Outage Classification & Exponential Backoff Alignment**:
   - `role_pool.classify_outage_error()` aligns 1:1 with `routing_scores.classify_signal()` (`routing_scores.py:284-293`):
     - Fallback-eligible: `http_429`, `http_5xx`, `quota_exhausted`, `provider_unavailable`, `cli_missing`, **`zero_progress_hang` (`timed_out=True` AND `turns == 0` AND `total_tokens == 0`)**, and **`cli_crash` (`exit_code != 0` AND `turns == 0` AND `total_tokens == 0`)**.
     - Never fall back: productive timeouts (`turns >= 1` or `total_tokens > 0`), `config_error`, `read_only_violation`, `circuit_breaker_tripped`, `flagship_leak_detected`, `stall_detected`.
   - Bounded exponential cooldown: `min(600, base * 2^(consecutive_outages - 1))` (`base = 30s` for 429, `60s` for 5xx/crash/hang), honoring parsed `Retry-After` if present; resets `consecutive_outages = 0` on first `ok`.
5. **Eliminating the `fast`-Substring Floor Trap (`catalog.py:498`, `role_pool.py:336`)**:
   - Uncatalogued models containing `"fast"` (e.g., `grok-4.7-build-fast`) are **NOT** auto-floored to `band = "fast"`.
   - Uncatalogued band fallback: `model_overrides.<id>.capability_band` → unambiguous ultra-light tokens (`flash-lite`, `flash_lite`, `nano`, `haiku`, `micro`) → `"fast"`, otherwise `"read"` (`known = False`, never falsely floor-gated as a backup).
   - Align `independent-plan` minimum band to `"exec"` (`routing_scores.py:53` ↔ `docs/routing-baseline.md:15`); explicitly document in Phase 1B/2 release notes that `idx > 0` `read`-band backups on `independent-plan` will be floor-gated while `idx == 0` primary remains exempt (with `doctor` warning).
6. **Persistent Drift Alert & `@gray` Bucket Wiring**:
   - Drift (`share >= 0.30`) persists `drift_alert = {"model": rm, "share": round(share, 2), "detected_at": iso}` until cleared by `offload.py scores reset`, instead of vanishing on the next run.
   - Wire explicit `--gray` / `gray=True` propagation in `runner.py` so `scene@gray` isolation is real rather than dead code.

### 5.2 Cold-Path EWMA Diagnostics (No Undefined Hot-Path Magic Weights)
Keep the hot path strictly pure Beta reliability (`score`, 0–100). Add 4 additive EWMA diagnostic fields (`γ = 0.25`) per `(target_key, bucket)` strictly for **cold-path visibility (`offload.py scores`, `inventory --json`, and Brain's `tune` decisions)**:
- `ewma_duration_ms: float | None`
- `ewma_cost_usd: float | None` (updated only when `cost_status != "unpriced"`)
- `ewma_cache_hit_pct: float | None`
- `near_timeout_rate: float` (EWMA fraction of runs exceeding `0.8 * scene_timeout`)
- `unpriced_runs: int`

This gives users and Brain crystal-clear Pareto Kill-Line visibility (e.g., `grok: 60s / $0.26 / 89% cache` vs `pi/worker: 150s / partial / 0% resolved`) without introducing fragile heuristic tie-break weights into hot-path routing.

---

## 6. De-Staticizing Pricing & Brain Cold-Path Kill-Line Tuning (`scripts/catalog_sync.py`)

### 6.1 New Strict Leaf Module: `scripts/catalog_sync.py`
- **Architecture gates (`tests/test_architecture.py`)**:
  - Added to `LEAF_MODULES` with strict import allowlist `{"platform_io"}`.
  - Explicit AST gate: **`pre_tool_guard.py` MUST NEVER import `catalog_sync`** (mirroring `update_check`).
  - 100% Python stdlib (`urllib.request`, `json`, `ssl`). Strictly cold-path / opt-in; NEVER runs during hot-path `run`, `start`, `pre_tool_guard`, or `mcp_server`; respects `OFFLOAD_OFFLINE=1`.
- **CLI Entrypoint**:
  ```bash
  python3 scripts/offload.py catalog sync [--source openrouter|models.dev|all] [--timeout 15]
  python3 scripts/offload.py catalog status
  ```
- **Data Sources (Zero-Auth JSON — Zero HTML Scraping)**:
  1. Primary: `https://openrouter.ai/api/v1/models` (~959 KB; live zero-markup pricing, cache read/write, context window).
  2. Secondary (optional/fallback): `https://models.dev/api.json` (~7.25 MB).
- **Distilled Local Cache**: `~/.local/state/agent-offload/model_prices.json` (mode `0o600`, atomic write):
  - Schema per canonical model: `{input, output, cache_read, cache_write, context_length, explicit_free, source, synced_at}`.
  - **Upstream Poisoning & `$0` Guard**:
    - Reject non-HTTPS URLs, cap response bytes (`<= 16 MB`), drop NaN/negative or `> $500 / 1M` prices, preserve previous valid cache atomically on error.
    - **Synced `$0` anti-bypass rule**: a synced price of `0.0` is marked `explicit_free: true` **ONLY** when upstream explicitly signals free tier (e.g., OpenRouter `:free` suffix or `is_free` metadata); otherwise `0.0` is dropped/treated as **`unpriced`**, NEVER as `free`!

### 6.2 Honest `unpriced` Accounting & Fail-Closed USD Cap
Strict pricing lookup precedence in `scripts/audit.py` + `scripts/catalog.py`:
1. Authoritative provider `cost_usd > 0` (`cost_from_provider is not False`) → `cost_status = "provider"`.
2. Explicit local `$0` model (`billing == "free"`, or `model_overrides.<id>.billing == "free"`, or exact `:free` entry verified `explicit_free: true` in cache) → `cost_status = "free"`, `effective_worker_cost = 0.0`. (A `:free` tag alone NEVER zeros a known paid model!)
3. User `config.json` `pricing.<model>` override → `cost_status = "user_override"`.
4. Local synced cache (`model_prices.json`, positive rates) → `cost_status = "synced_cache"`.
5. Built-in minimal `MODEL_CATALOG` fallback → `cost_status = "builtin_catalog"`.
6. Otherwise → **`cost_status = "unpriced"`**, `effective_worker_cost = None`:
   - **Null-safety contract**:
     - `audit.build_run_event()`: stores `worker_cost_usd = None`, `est_saved_usd = None`, `cost_status = "unpriced"`, `metered = False` (fixes `audit.py:232` marking unpriced runs as metered `$0`!).
     - `i18n.py` receipt: renders `unpriced · shielded≈Nk tok` (never fabricates 100% savings!).
     - `budget.record_spend()`: guards `if cost_usd is None:` (NEVER calls `float(None)`!), increments `unmetered_runs += 1`, and **when a hard USD cap (`daily_usd` or `session_usd`) is active**, enforces fail-closed ceiling accounting by charging `unpriced_reserve_usd` (default `DEFAULT_RESERVE_USD`) or blocking once `max_unmetered_runs` is reached — closing the USD cap bypass completely!
- **Dynamic Reference Brain**: resolve `reference_brain_model` pricing through the same synced cache / user config before falling back to built-in reference rate.

### 6.3 Brain-Driven Cold-Path Kill-Line Loop (`inventory → Brain → tune --apply`)
- Enrich `offload.py inventory --json` with: `price_cache_status` (`fresh|stale|missing`, `age_days`), EWMA diagnostics (`ewma_duration_ms`, `ewma_cost_usd`, `ewma_cache_hit_pct`, `near_timeout_rate`, `unpriced_runs`), `resolved_model_observable`, `drift_alert`, `unmigrated_group_bindings` (detecting bare `magpie/group/*` bindings), and full `fallback_readiness_warnings`.
- User's flagship Brain (with live web access to Artificial Analysis, Terminal-Bench 4.1, LiveBench 2.0, OpenRouter Rankings + awareness of user's private Magpie/subscription setup) produces a CAS-guarded `tune_plan.json` applied via `offload.py tune --validate|--apply|--rollback`.
- Surface concise cold-path entrypoints in `SKILL.md`, `doctor`, and Web UI (`ui.py`).

---

## 7. Module Boundaries, `runner.py` Budget & 4-Issue Phased Rollout

### 7.1 Hard CI & Size Gates (`tests/test_architecture.py`)
- `scripts/runner.py`: currently `126,516` B LF (`129,550` B CRLF-equivalent vs `130,000` raw `st_size` gate). Every phase MUST keep **`runner.py` net delta `<= 0` bytes** (extract existing inline helpers into leaf modules before adding thin calls).
- `scripts/guard_policy.py`: keeps `platform_io` only; **NEVER** imports `catalog`/`backends`/`api_client`/`host_compiler`.
- `scripts/routing_scores.py`: keeps strict `{"catalog", "platform_io"}` allowlist.
- `scripts/catalog_sync.py`: new leaf (`{"platform_io"}`), excluded from `pre_tool_guard.py`.
- `rules/AGENTS.md`: `2,199 / 2,200` chars (**zero byte growth**).

### 7.2 4 Clean, Independently Shippable Implementation Issues
Splitting the original Phase 1 keeps every PR small, reviewable in `<= 2` rounds, and safe on `runner.py` budget:

1. **Issue 1A — Unified Safety Gate & Scoring/Council State-Machine Hardening**:
   - Consolidate `parse_model_ref`, token-anchored `infer_model_family` (`strict_verified=True` ignores overrides/hints), and 2-tier flagship/cheap gates into `guard_policy.py` (keeping `fast` in `_CHEAP_SUBAGENT_TOKENS`, allowing `gpt-5-mini`/`Helium`/`Hydrogen`, blocking `Carbon`/`Neon`/`Fable`/`Astra`/`pro-fast`).
   - Fix `routing_scores.py` / `role_pool.py` / `council.py`: `group_id` key propagation, pure-read selector + post-dispatch Canary (`demoted_skips >= 10` or `7d`), clamped evidenced review scoring (`<= 79.9` without unlock), `record_exec_files` + `os.replace` atomic rework folding, outage alignment (`zero_progress_hang`/`cli_crash`) + exponential backoff, persistent flagship-leak breaker (`scores unblock` + same-gateway skip), `council` post-run `verify_council_family_diversity` wiring, and `fast`-substring band-floor fix.
2. **Issue 1B — Multi-Harness Observability & Adapter Boundary Fixes**:
   - Extract `resolved_model` across `grok`/`claude`/`gemini`/`api` (+ best-effort `codex`/`kimi`); mark opaque proxies (`pi`/`opencode` echoing group alias or omitting model) as `resolved_model_observable=False`.
   - Add `opencode --standalone` (fixing 30s hang) + reasoning tokens; respect `pi` `totalFromProvider: false`; add `grok` headless MCP guard + `headless_mcp_permission_blocked` (`config`) classifier; extract `api` `usage.cost` & `reasoning_tokens`.
3. **Issue 2 — `route_groups` UX Closure & Cold-Path EWMA Diagnostics**:
   - Add `route_groups.<id>.billing` / `quota_pool` / `model_overrides`, same-gateway `base_url` fallback, `setup_wizard` group alias detection, `show`/`doctor` route-group & `audit_fallback_readiness` surfacing (including `len == 0` pools), `feedback` `group_id` resolution, `@gray` wiring, persistent `drift_alert`, additive `schema_version: 1` EWMA diagnostics (`ewma_duration_ms`, `ewma_cost_usd`, `ewma_cache_hit_pct`, `near_timeout_rate`), and Web UI (`ui.py`) view.
4. **Issue 3 — Dynamic Price Sync (`catalog_sync.py`), Honest `unpriced` & Brain Cold-Path `tune` Loop**:
   - Implement `scripts/catalog_sync.py` + `offload.py catalog sync|status` (OpenRouter / `models.dev` distilled cache, HTTPS/bounds/synced-`$0` poisoning guards, 30d staleness warning).
   - Implement null-safe `cost_status = "unpriced"` through `audit.py`/`budget.py`/`i18n.py` (fail-closed USD cap reserve/block, no fabricated savings), dynamic reference brain pricing, replace stale `gemini-2.5-flash`/`gpt-5-mini` static hints, and wire Brain Kill-Line `inventory → tune` into `SKILL.md` / `docs/routing-baseline.md`.

### 7.3 Explicit Non-Goals
- No live HTML/SPA benchmark scraping in Python (zero Playwright/Node/TS dependencies).
- No runtime LLM router or undefined composite-utility magic weights on the hot path.
- No silent upward escalation to flagship models (`[FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]`).
- No network calls during `run`, `pre_tool_guard`, or air-gapped operation (`catalog sync` is strictly opt-in cold-path).

### 7.4 Acceptance Criteria
1. All existing & new tests pass on `ubuntu-latest` (3.11/3.12), `macos-latest` (3.12), and `windows-latest` (3.12), including `RUNNER_MAX_BYTES <= 130_000` (net `runner.py` delta `<= 0` B), `pre_tool_guard` lazy-import & startup gate, `catalog_sync` exclusion gate, and `SCHEMA_VERSION == 1` backward-compat tests.
2. Regression proofs verify: `gpt-5-mini`/`grok-code-fast-1`/`fast`/`Helium`/`Hydrogen` pass cheap gates while `pro-fast`/`Carbon`/`Neon`/`Fable`/`Astra` fail closed; `model_overrides.family` never passes `strict_verified=True`; `os.replace` rework rotation loses zero concurrent `O_APPEND` events; `select_fallback_candidates` makes zero disk writes; review `Δα` clamps `<= 79.9` without unlock; synced `$0` without explicit-free never bypasses USD caps.
3. Live multi-harness smoke proofs on macOS verify: `opencode --standalone` completes without 30s hang; `pi` `totalFromProvider: false` does not log fake provider USD; `grok` extracts `resolved_model` and isolates host MCP aborts; `group:<bk>/<id>` scores/cooldowns/canaries/feedback share one key.
