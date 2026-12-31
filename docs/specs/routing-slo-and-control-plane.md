# Deterministic Hot Path, 4-Channel Contract & SLO Control Plane (`#296`, `v2.13.0`)

> **Status:** Implementation Spec (synthesized from 3-model blind architecture council: Grok 4.7 `xhigh`, Carbon `High`, Hydrogen `High`)
> **Owner:** `agent-offload` (`scripts/routing_health.py`, `scripts/routing_slos.py`, `scripts/catalog.py`, `scripts/routing_scores.py`, `scripts/role_pool.py`, `scripts/runner.py`, `scripts/routing_tune.py`, `scripts/ui_snapshot.py`, `scripts/ui_control.py`, `scripts/ui.py`, `scripts/ui_template.py`)
> **Constraints:** 100% Python 3.10+ stdlib · Preserve `tests/test_architecture.py` `LEAF_MODULES` boundaries · Zero external writes to `~/.config/magpie/*` · Zero weakening of flagship-leak breaker or CSRF/Host/Origin security boundaries

## 1. Goal & Architectural Shift

Replace single-scalar 14-day Beta quality demotion and placebo `Smart Optimize` navigation with:
1. **Lossless Target Identity**: `make_target_key()` derives direct-model identity from `catalog.parse_model_ref(model).canonical_base` rather than fuzzy pricing-family prefix matches (preventing `kimi-k2.7-code` → `kimi-k2` collisions).
2. **Deterministic Hot Path**: `routing_pins.<scene>` prepends ahead of `role_pool.<role>` (retaining pool backups to prevent SPOF), enforcing only hard `safety` (`flagship_leak_blocked` + same-gateway sibling breaker, forbidden models, capability floor) and short-TTL `availability` outage cooldowns (`429`/`5xx`/quota/CLI crash/0-token hang). Default `quality_demotion` becomes `"off"`, and delegated `route_groups` (`group:*`) are never auto-demoted by quality heuristics.
3. **Unified 4-Channel Cold-Path SLO Engine (`scripts/routing_slos.py`)**: Evaluates BOTH `model:*`/`ext:*` and `group:*` from the bounded tail (`<= 2,000` events) of `audit.jsonl` (+ `audit.jsonl.1` rotation backfill) + `routing_health.json` `reset_after_ts` watermarks, across 4 never-summed channels:
   - `safety` (`blocked` — red, hard block)
   - `availability` (`flaky_transport` — amber)
   - `contract` (`timeout_starved` / `unschedulable_for_mcp_sync` — amber, transport-aware against 165s MCP sync clamp vs declarative CLI/async `timeouts` / `min_timeout_sec`, with `resolved_models` sub-breakdown for `group:*`)
   - `integrity` (`defect_prone` — amber, true execution defects only; excludes active timeouts)
4. **First-Class Web UI & Real `Diagnose & Fix` Control Plane**: Calm severity-calibrated Overview Hero, factual 4-channel SLO Diagnostics table replacing opaque `0–100` Beta scores, active scene-pin controls, and preview-then-apply `GET /api/optimize/plan` + `POST /api/optimize/apply` (time-invariant `plan_hash`, 409 on stale, `.bak` rollback via `routing_tune.apply_tune_plan`, non-destructive `reset_after_ts` watermarks via `POST /api/slo/reset`).
