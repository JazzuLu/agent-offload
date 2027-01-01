# Spec v2 (Approved): `#278` — Upstream Anomaly Attribution

- **Status**: Approved v2 (Hardened via Carbon High adversarial statistical & architecture review)
- **Issue**: `#278` (`feat(routing): research & implement upstream anomaly attribution`)
- **Zero-Dep & Performance Invariants**: 100% Python 3.10+ stdlib; strict leaf `scripts/routing_attribution.py` (`LEAF_MODULES`, imports only stdlib + `catalog`, `role_pool`, `routing_health`, `routing_scores`, `routing_slos`); **0ms hot-path overhead** (cold-path only); 0 bytes added to `runner.py` or `mcp_server.TOOLS`; AST-banned from `pre_tool_guard.py` (and `audit.py` never imports `routing_attribution`); all markers strictly probabilistic `suspected_*` with confidence & local evidence.

---

## 1. Hardened Local Telemetry Contract (`scripts/audit.py` + Cold-Path Readers)

- **`scripts/audit.py` (`build_run_event`)**: persist secret-redacted `evt["error"]` (max `240` chars, scrubbing bearer/API keys & `?key=` via inline regex) when `error` is non-empty — adds **0 bytes** to `runner.py`.
- **Cold-Path Readers (`routing_attribution.py`)**:
  - Read `worker_tokens.{input, output, reasoning}` (falling back to top-level ints only for synthetic/legacy fixtures) + `outcome` + `guardrail_reason` + `turns` + `duration_ms` + `resolved_model` / `resolved_model_observable` + `fallback_from` / `fallback_reason` (harvesting primary outages rescued by fallback!) + `routing_scores.json` `availability[tk]` & `applied_feedback`.
  - Backfill `base_url` (via `role_pool._resolve_candidate_base_url`) and `quota_pool` (from `route_groups.<id>.quota_pool` or `backends.<name>.quota_pool`, falling back to `(backend, norm_base_url)` or `(backend, provider_prefix or backend)`) from `user_config`.
  - Respect `routing_health.effective_reset_ts(watermarks, tk, scene)` so cleared windows never re-trigger stale anomalies.

---

## 2. Five Correlative Attribution Classes (Strict False-Positive Floors)

All burst windows are anchored strictly to `now_ts - ts <= window_sec` (preventing yesterday's transient outage from wedging when idle). All baseline-vs-recent splits are strictly disjoint (`runs[:-k]` vs `runs[-k:]`). Error matching reuses `routing_scores._OUTAGE_NEEDLES` and `_AUTH_CONFIG_PATTERNS` (never bare single-word substrings like `"network"` or `"account"`).

1. **`suspected_network_or_gateway`** (Priority 1, `optimizer_gate = "suppress_swap"`):
   - Within `now_ts - ts <= 1800s` (30m):
     - **Correlated multi-target**: `>= 2` distinct targets sharing `(backend, norm_base_url)` (or shared gateway group) accumulate `>= 3` transport/connect/5xx/zero-progress-hang failures (including `fallback_from` outages & `routing_scores` availability cooldowns) with burst error rate `>= 40%` → `confidence = "high"`.
     - **Single-target burst**: `>= 3` consecutive transport/connect/5xx/zero-progress-hang failures (`turns == 0, total_tok == 0`) within 30m → `confidence = "medium"` (elevated to `"high"` if an unrelated local backend succeeded in the same 60m window; never requires a peer success to fire when Wi-Fi/gateway is down).
2. **`suspected_account_or_quota`** (Priority 2, `optimizer_gate = "suppress_same_pool"`):
   - Within `now_ts - ts <= 3600s` (60m): `>= 3` auth/quota/rate-limit errors (`401`/`403`/`429`/`_AUTH_CONFIG_PATTERNS` + `rate_limit`/`quota`/`insufficient_quota`) with recent failure rate `>= 30%` on one target or across `>= 2` targets sharing the same `quota_pool`.
   - `confidence = "high"` if `>= 2` correlated targets OR `>= 4` errors; else `"medium"`.
3. **`suspected_model_substitution`** (Priority 3, `optimizer_gate = "require_human"`):
   - **Path A (Observable identity drift)**: `resolved_model_observable is True` and `resolved_model` non-empty; canonicalizes via `(catalog.lookup_model(m)["canonical"], parse_model_ref(m).canonical_base.replace(".", "-"))` after stripping `-preview|-latest|-instruct|-fp8|-\d{3}`; exempts declared multi-family `route_group.family_hint` members. Fires (`confidence = "high"`) on `>= 3` recent direct-model mismatches OR baseline (`>= 5` runs, `>= 80%` dominant `M_old`) shifting to `M_new != M_old` across `>= 3` recent runs with `>= +20pp` defect/timeout increase.
   - **Path B (Completed-run distribution cliff)**: Strictly disjoint `baseline >= 6` vs `recent >= 4` with **`>= 3` defect runs** in `recent` (`defect_rate >= 40%`, delta `>= +35pp`, transport outage `< 15%`), AND comparing token medians **strictly over completed non-zero-output runs (`turns >= 1, output_tokens > 0`)** normalized per turn (`output_tokens / turns`) showing a `>= 2.5x` drop (`< 0.4x`) or spike (`> 2.5x`) → `confidence = "medium"`.
4. **`suspected_upstream_degradation`** (Priority 4, `optimizer_gate = "allow"`):
   - Disjoint `baseline >= 6` (`ok_rate >= 75%`, `defect_rate < 15%`) vs `recent >= 4` with **`>= 3` defect runs** (`defect_rate >= 40%`, delta `>= +30pp`), transport outage `< 15%`, and quota/auth errors `< 15%`.
   - `confidence = "high"` if `baseline >= 8`, `recent >= 5`, delta `>= 40pp`; else `"medium"`.
5. **`task_capability_mismatch`** (Priority 5, `optimizer_gate = "scene_scoped_only"`):
   - Same `target_key`: at least one light scene (`fast`, `research`, `fact-check`) has `runs >= 5`, `ok_rate >= 80%`, `defect_rate < 15%`, `outage_rate < 15%`, while at least one heavy scene (`exec`, `review-diff`, `independent-plan`, `check-plan`, `ux-ui-review`) has `runs >= 5` and (`timeout_rate >= 30%` OR `defect_rate >= 30%`) with `outage_rate < 15%` → `confidence = "high"` (`"medium"` if one side has `4` and total `>= 9`).

---

## 3. Control-Plane Gating, Redaction & Surface Integration

1. **`scripts/routing_optimizer.py` (`compute_optimize_plan`)**:
   - Accepts optional precomputed `anomalies` (or computes once via `routing_attribution.analyze_anomalies(...)`); NEVER includes `anomalies` or `detected_at_ts` in `plan_hash`!
   - Runs anomaly gates **strictly AFTER** `st == "blocked"` (`safety_blocker` is NEVER suppressed!).
   - **Gate 1 (`suspected_network_or_gateway`)**: suppresses `promote_healthy_backup`, `pin_fast_scene`, `raise_group_timeout`, `raise_scene_timeout` for affected targets; emits held-back advisory.
   - **Gate 2 (`suspected_account_or_quota`)**: suppresses swaps/pins whose candidate shares the same `quota_pool` (or suppresses with advisory when no independent backup exists).
   - **Gate 3 (`suspected_model_substitution`)**: forces `auto_eligible = False` on actions targeting the drifted model (human preview required).
   - **Gate 4 (`task_capability_mismatch`)**: rewrites pool-wide `promote_healthy_backup` → scene-scoped `pin_fast_scene(heavy_scene)` and `raise_group_timeout` → `raise_scene_timeout(heavy_scene)` so healthy light scenes are NEVER demoted or pushed over `MCP_SYNC_MAX_SEC` (`165s`).
2. **Remote & Inventory Privacy Redaction**:
   - `routing_attribution.sanitize_anomaly_for_remote(anom)` hashes custom/internal gateway hosts (`pi::gw#<8hex>`) and sanitizes `resolved_model` strings via control-char/length scrubbing (also applied in `routing_tune.build_inventory()` and remote `/api/overview`, `/api/optimize/plan`, `/api/doctor`).
3. **`scripts/doctor.py`**: adds injectable `check_upstream_anomalies(*, config=None, state_dir=None)` to `run_doctor()` (`PASS` if 0 anomalies; `WARN` with probabilistic marker, confidence, and suggested next step if any).
4. **`scripts/routing_tune.py`**: adds sanitized `anomalies` list to `build_inventory()` (`offload.py inventory --json`).
5. **`scripts/ui_snapshot.py` & `scripts/ui_template.py`**:
   - Stores `"anomalies"` in snapshot (never colliding with existing `#110` `"attribution"` funnel key!), passes precomputed `anomalies` to `compute_optimize_plan()`, attaches `anomaly` summary to matching `slo_rows`, and renders plain-language probabilistic badges + tooltips in Overview Verdict Hero and Models SLO Health table (EN/ZH parity, zero emojis, CSP-safe).
