# Capability Baseline Rubric & Cold-Path Tuning Guide (`#132`)

> **Version:** `2027-01` · **Companion Specs:** [`docs/specs/routing-intelligence.md`](specs/routing-intelligence.md) §7 · [`docs/specs/upstream-anomaly-attribution.md`](specs/upstream-anomaly-attribution.md)
>
> Instead of hardcoding brittle ratings for 200+ fast-churning models, `agent-offload` defines a **4-Band Capability Rubric** used by your own flagship Brain during low-frequency `setup` / `tune` sessions, complemented by conflict-safe SLO auto-optimization (`offload.py optimize`) and cold-path 5-class upstream anomaly attribution (`scripts/routing_attribution.py`). Hot-path execution remains 100% deterministic, offline, and free of extra LLM calls.

---

## 1. The 4 Capability Bands

| Band | Eligible AO Scenes | Admission Criteria (Cold-Start Priors) | Typical Cold-Start Signals |
| --- | --- | --- | --- |
| **`fast`** | `fast` (tool-less pure text) | TTFT `< 1.5s` (prefer `backend="api"`), throughput `>= 60 tok/s`, strict JSON/format adherence, ultra-low API cost or free/local | Speed/TTFT benchmarks (e.g., Artificial Analysis Speed/Price) |
| **`read`** | `research`, `fact-check`, `check-plan` | Reliable multi-step read-only tool calling (`read`/`grep`/`find`), low `[UNVERIFIED_PATH]` hallucination rate, clean long-context synthesis without stall loops | Agentic tool-use & long-context benchmarks |
| **`exec`** | `exec`, single-model `review-diff`, `independent-plan` | Strong agentic coding & patch accuracy, clean test-fix iteration without repeating failed commands, low rework rate | Artificial Analysis Coding/Agentic, SWE-bench Verified, Terminal-Bench |
| **`strong_review`** | `review-diff --council`, `independent-plan`, gray-zone `G-trusted` | High defect-recall adversarial reasoning, **verified distinct model family** from primary worker/Brain, typical review latency `< 90s` | Coding/Reasoning benchmarks + cross-family diversity |

---

## 2. Strict Decision Precedence (Highest → Lowest)

1. **Explicit User Pin (`source: "user"`)** — Hard override in `config.json`; automated `offload.py tune` plans NEVER overwrite `user`-authored pins (automated tuning tags pins `source: "tune"`).
2. **Local Empirical Scores (`routing_scores.json`, `n_eff >= 5`)** — Real observed performance on *your* repositories and harness ALWAYS overrides static priors and public benchmarks.
3. **Static `capability_band` Prior** — Declared `route_groups.<id>.capability_band` or `scripts/catalog.py:infer_capability_band()`.
4. **External Public Benchmark Lookup (Cold Path Only)** — For newly released **public** model IDs not yet in `catalog.py`, your Brain may look up public pricing/coding/speed benchmarks during `setup` / `tune`.
   - **Privacy Rule**: Brain MUST NEVER send private `route_group` aliases, gateway URLs, or local repo paths in web search queries.

---

## 3. Cold-Path Workflow (`catalog sync` → `inventory` → Brain → `tune --apply`)

0. **Optional Local Price Cache Refresh (Opt-In Cold Path Only)**:
   ```bash
   python3 scripts/offload.py catalog sync [--source openrouter|models.dev|all]
   python3 scripts/offload.py catalog status
   ```
   - Zero-dep stdlib JSON fetch into `~/.local/state/agent-offload/model_prices.json` (mode `0600`); respects `OFFLOAD_OFFLINE=1` and NEVER runs on hot-path `run` or `pre_tool_guard`.
   - Unpriced models without provider billing report honestly as `unpriced` (never `$0.00` or fabricated 100% savings) and fail closed under active USD budget caps.
1. **Collect Deterministic Local Inventory (Offline by Default)**:
   ```bash
   python3 scripts/offload.py inventory --json
   # Optional bounded 2s smoke latency probes:
   python3 scripts/offload.py inventory --smoke --json
   ```
   - All untrusted external names (local model IDs, unpinned repo scenes, group aliases) are sanitized (`^[\w.:/@+-]{1,128}$`) and isolated inside `"untrusted_data"`.
   - URL credentials and API keys are redacted automatically.
   - Includes `base_config_sha256`, `price_cache_status`, local empirical `routing_scores` (with EWMA latency/cost/cache-hit/near-timeout diagnostics), `unmigrated_group_bindings`, `high_price_warnings`, and `fallback_readiness_warnings` (SPOFs, empty pools, shared `quota_pool`, correlated gateways, non-sticky/opaque route groups, active flagship-leak breakers).
2. **Brain Synthesis**:
   - Your flagship Brain reviews the inventory + this Baseline Rubric, asks 1–2 concise multiple-choice questions for opaque `route_group`s or subscription quotas, and proposes a **2–3 tier heterogeneous fallback ladder** (`Primary cheap → Cross-provider/cross-backend backup → Optional local/free last resort`) as a structured `tune_plan.json` patch plan carrying `base_config_sha256`.
3. **Fail-Closed Validation, Apply & Rollback**:
   ```bash
   python3 scripts/offload.py tune --validate tune_plan.json
   python3 scripts/offload.py tune --apply tune_plan.json
   # Instant rollback to previous timestamped backup (last 5 kept, mode 0600):
   python3 scripts/offload.py tune --rollback
   ```
   - Fails closed on corrupt `config.json`, `base_config_sha256` drift, flagship leaks, or `source: "user"` pin overwrites.
   - Changes to security-sensitive keys (`forbidden_models`, `allow_flagship_route_group`, `allow_frontier_subagent`, `guard_policy`, `telemetry.community_opt_in`, `family_hint`) and models triggering `[HIGH_PRICE_MODEL_WARNING]` (`>= $2.50/1M in` or `>= $12.00/1M out` in local price cache) require **interactive TTY confirmation** and are hard-rejected whenever `AGENT_OFFLOAD_DEPTH >= 1`.
