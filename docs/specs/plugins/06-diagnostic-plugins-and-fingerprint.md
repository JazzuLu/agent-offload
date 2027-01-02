# Spec 06: Diagnostic Plugins & Model Fingerprint / Degradation Detection

- **Status**: Draft v1 (Issue `#348` — Ready for Review)
- **Depends On**: `00-overview-and-roadmap.md`, `01-plugin-protocol-and-isolation.md`
- **Target Train**: Phase 1 (Core Protocol v2.1 + `default_optional` + Zero-Dep L1/L2 Plugin + CLI/UI) → Phase 2 (L3 Cold-Path Reference Bank Attribution)

---

## 1. Goal & Non-Goals

### 1.1 Goal
Introduce an **Active Oracle** for model identity and degradation ("降智") verification as a **toggleable, hot-pluggable, default-installed optional plugin** (`official/model-fingerprint`). It pairs with passive telemetry (`routing_slos.py`, `routing_attribution.py`) to turn heuristic `suspected_model_substitution` / `suspected_upstream_degradation` alerts into deterministic, locally scored evidence across direct models, API relays, and `group:*` route groups.

### 1.2 Non-Goals (Hard Red Lines)
- **Never fold into Beta scalar**: Do NOT alter `routing_scores.py`'s Beta posterior (`score = 100 * α / (α + β)`) or trigger automatic `auto_same_tier` demotion from fingerprint verdicts (`optimizer_gate = require_human`).
- **Zero hot-path impact**: `pre_tool_guard.py` (`<20ms`, AST static ban on plugin imports) stays untouched; probes never run automatically on normal offloads.
- **Zero core bloat / zero third-party core deps**: Core `agent-offload` stays 100% Python 3.10+ stdlib; multi-MB reference banks (e.g. Dubias 7–23 MB) and optional third-party libraries never enter the main repo or `.mcpb`.
- **Zero secret exposure & zero resident daemons**: Diagnostic plugins never receive user API keys/tokens and never run as background daemons.

---

## 2. Core Plugin Protocol v2.1 (Additive, Backward-Compatible)

### 2.1 Manifest & Extension Point (`ao-plugin.json`)
- **`kind`**: Extend closed set to `"connector" | "role" | "host" | "pack" | "diagnostic"`.
- **`subtype`**: Add `"fingerprint"` (valid for `kind: "diagnostic"`).
- **`provides[]`**: Add `"diagnostic.fingerprint"`. Older AO Kernels safely warn and skip via existing `forward_compat_skip`.
- **`transport`**: Permit Tier-2 `stdio-rpc` (`protocol_version: "2.1"`) for `kind == "diagnostic"`, retaining empty-env allowlist, verify-on-exec tree SHA-256, `trust_tier: "read"`, `writes_workspace: false`, and ephemeral per-call child processes. `scripts/plugin_rpc.py` negotiates `SUPPORTED_PROTOCOL_VERSIONS = {"2.0", "2.1"}` so all existing `2.0` connector plugins remain 100% backward-compatible.

### 2.2 Keyless Kernel-Brokered Probing (2-Stage Ephemeral RPC)
Inspired by `dsh-llm-detector` (reusing host channels) while enforcing Spec 01's empty-env security boundary, **AO Kernel executes all model probes** through existing `backends` / `api_client` / `runner` — testing the exact bound CLI/API channel with zero credential exposure to the plugin:

```text
User / Anomaly Trigger
  │
  ├─(1) Ephemeral RPC: plugin/probe_plan(target_meta, mode, seed)
  │       └─ returns probe prompts + sampling hints (strict Kernel bounds)
  │
  ├─(2) AO Kernel executes probes via bound worker transport (probe=true)
  │       └─ obeys budget & audit.jsonl; EXCLUDED from Beta scores & SLO counters
  │
  └─(3) Ephemeral RPC: plugin/score_probe(samples, usage_meta, baseline)
          └─ deterministic local scoring → verdict + metrics + optional new_baseline
               └─ Kernel persists cold-path state to fingerprint_state.json
```

#### Wire Methods (JSON-RPC 2.0 over newline-delimited stdio, reusing `plugin/handshake`)
1. **`plugin/probe_plan`**
   - **Params**: `{"target_key": str, "target_kind": "direct|group|plugin", "declared_model": str|null, "mode": "quick|baseline|iq|identity", "seed": int, "has_baseline": bool, "capabilities": {"temperature": bool, "max_tokens": bool, "disable_thinking": bool}}`
   - **Result**: `{"plan_id": str, "probes": [{"probe_id": str, "layer": "L1_jsd|L1_sidechannel|L2_iq|L3_identity", "prompt": str, "system_prompt": str|null, "repeat": int, "temperature": float|null, "max_tokens": int|null, "disable_thinking": bool}], "skipped_layers": [{"layer": str, "reason": str}], "estimated_calls": int}`
   - **Kernel Hard Caps (fail-closed)**: total expanded calls `<= 200`, `len(prompt) <= 4000`, `max_tokens <= 2048`, `trust_tier == "read"`.
2. **`plugin/score_probe`**
   - **Params**: `{"plan_id": str, "target_key": str, "target_kind": str, "declared_model": str|null, "baseline": dict|null, "samples": [{"probe_id": str, "layer": str, "text": str, "ok": bool, "error_kind": str|null, "usage": {"tokens_in": int|null, "tokens_out": int|null, "reasoning_tokens": int|null}, "served_model": str|null, "has_thinking_tag": bool, "duration_ms": int}]}`
   - **Result**: `{"verdict": "verified|drift|suspected_swap|iq_drop|opaque_mixture|inconclusive", "confidence": float, "layers": {"jsd_drift": dict|null, "sidechannel": dict|null, "iq_canary": dict|null, "identity_bank": dict|null}, "new_baseline": dict|null, "summary": {"en": str, "zh": str}}`

### 2.3 Module Boundaries & Probe Isolation (`tests/test_architecture.py`)
- **`scripts/fingerprint_store.py`** (new **strict `LEAF_MODULE`**: stdlib + `platform_io` only, matching `session_hygiene.py`'s AST allowlist): Owns `fingerprint_state.json` schema, atomic read/write, TTL freshness checks, and redaction.
- **`scripts/diagnostic_runner.py`** (orchestration layer, sibling to `jobs.py` / `council.py` — NOT in `LEAF_MODULES`): Brokers `probe_plan → execute(probe=true) → score_probe` so `scripts/runner.py` stays well under its `130,000`-byte CI ceiling and `routing_scores.py` remains a pure leaf module with zero plugin imports.
- **Zero telemetry pollution**: `diagnostic_runner.py` emits `audit.jsonl` entries tagged `"probe": true` (tracked by `budget` & `audit`) and NEVER invokes `routing_scores.fold_and_record_result()`. `routing_slos.py:compute_slo_rows()` explicitly filters out `evt.get("probe") is True` so probe bursts never contaminate 4-channel SLO counters.
- **Hot-path AST ban**: Extend `tests/test_architecture.py`'s `pre_tool_guard.py` import ban to also forbid `fingerprint_store` and `diagnostic_runner`.

---

## 3. Lifecycle: Switch, Hot-Plug & `default_optional` Tier

Today `builtin/*` cannot be uninstalled while `official/*` is not installed by default. Spec 06 introduces a **`default_optional`** distribution flag without breaking existing tiers:

- **Registry Metadata** (`registry/plugins/official/model-fingerprint.json`):
  - `"default_install": true`, `"removable": true`.
- **Bootstrap / Default Install**:
  - `install.sh`, `install.ps1`, `offload.py setup`, and first-run plugin reconcile automatically install and enable `default_install: true` plugins **unless** `--no-default-plugins` is passed OR the plugin ID appears in `user_removed[]`.
- **Toggle Switch (Hot-Plug)**:
  - CLI: `offload.py plugin off official/model-fingerprint` / `plugin on official/model-fingerprint`.
  - Web UI: Toggle switch mirrored in both **`Plugins`** and **`Models`** tabs (`/api/plugins/toggle`).
  - Because AO resolves plugin state dynamically per invocation/request (zero resident daemon), `add / rm / on / off` takes effect immediately on the next CLI command or UI refresh. When OFF or uninstalled, Core omits the fingerprint dimension cleanly with zero errors.
- **Uninstall & Tombstone (`user_removed[]`)**:
  - Unlike `builtin/*`, `offload.py plugin rm official/model-fingerprint` removes the installed tree and lock entry, and appends `"official/model-fingerprint"` to an additive `"user_removed": []` list in `plugin_registry.load_plugins_state()` (`schema_version: 1` preserved for backward compatibility; `fingerprint_state.json` is retained unless `--purge-data`).
  - Subsequent `offload.py update` / `setup` runs honor `user_removed[]` and never silently reinstall it. Explicit `offload.py plugin add official/model-fingerprint` clears the tombstone and restores the plugin.

---

## 4. Hybrid 3-Layer Probe Engine (`official/model-fingerprint`)

| Layer | Method & Provenance (MIT) | Deps | What It Catches | `group:*` Behavior |
|---|---|---|---|---|
| **L1 · Self-Baseline JSD + Side-Channel** *(Phase 1, Default)* | Single-token output distribution + base-2 Jensen-Shannon Divergence (*arXiv:2607.10252* / `ToseaAI` / `mallochio`, `≤0.25` match · `0.25–0.35` drift · `>0.35` mismatch) + `served_model` / `tokens_in` / `<think>` delta (`ccfingerprint`) | 100% Python stdlib | Day-1 vs today drift, silent quantization, hidden prompt injection, disabled reasoning, **new/private models not in any bank** | Runs mixture-baseline JSD & labels `opaque_mixture` (never cries false swap) |
| **L2 · Randomized-Seed IQ Canary** *(Phase 1, On-Demand / Anomaly)* | 5–8 parameterized micro-probes generated from `seed` (code edge cases, state tracking, strict constraints) scored locally & deterministically (`ccfp iq` pattern; zero LLM-as-judge) | 100% Python stdlib | Actual reasoning degradation ("降智"), truncated context, suppressed thinking | Measures route-group IQ floor against Day-1 baseline |
| **L3 · Reference Bank Attribution** *(Phase 2, Opt-In Cold Sync)* | Random-integer sequence features (`Ikaleio/dubias`, 84+ models) + explicit out-of-bank rejection gate (`xqy2006/ModelTrace`: top-1 ≥0.46, ≥1.65× runner-up, ≥1.40× unknown → else `unknown`) + optional tokenizer probe | Cold-path bank in `plugin_data_dir` (respects `OFFLOAD_OFFLINE=1`) | Stealth reseller substitution against known models without a prior Day-1 baseline | Skipped automatically on `group:*` with explicit reason |

### State Schema (`~/.local/state/agent-offload/state/fingerprint_state.json`, `schema_version: 1`)
Keyed by canonical `target_key` (same keyspace as `routing_scores.py:make_target_key`):
```json
{
  "schema_version": 1,
  "targets": {
    "ext:grok/grok-4.7-build-fast": {
      "target_kind": "direct",
      "baseline": { "pinned_at": "ISO8601", "plugin_version": "0.1.0", "jsd_cells": {}, "sidechannel": {}, "iq_pass_rate": 0.88 },
      "latest": { "probed_at": "ISO8601", "mode": "quick", "verdict": "verified", "confidence": 0.91, "layers": {}, "summary": { "en": "...", "zh": "..." } },
      "history": []
    }
  }
}
```
(`history` is a bounded ring buffer of the last 20 probes per target.)

---

## 5. Attribution, CLI & Web UI Integration

- **`routing_attribution.py`**: When the plugin is enabled and `fingerprint_state.json` has a fresh entry (`<= 7d`), attaches `fingerprint_evidence` to `suspected_model_substitution` / `suspected_upstream_degradation` (or emits an actionable hint `Run 'offload.py fingerprint run <target>'` when unprobed).
- **CLI (`scripts/offload.py`)**:
  - `offload.py fingerprint run [target] [--mode quick|baseline|iq|identity] [--async]`
  - `offload.py fingerprint baseline [target]` (pin/refresh Day-1 anchor)
  - `offload.py fingerprint status [target] [--json]`
  - `offload.py scores` / `show`: conditionally render compact `fp=<verdict>` column only when the plugin is installed and enabled.
- **Web UI (`scripts/ui_template.py`, `scripts/ui_snapshot.py`, `scripts/ui.py`)** — zero new top-level tabs:
  - **`Models` tab**: Header switch synced to `plugin on/off`; per-target Fingerprint badge (`Verified` / `Drift` / `Swap` / `IQ Drop` / `Mixture` / `Unprobed`) + **Probe / Pin Baseline** actions + expandable layer/history drawer.
  - **`Overview` tab**: Surface warning card only on verified `suspected_swap` or `iq_drop`.
  - **`Plugins` tab**: Display `default_optional` badge + Toggle / Uninstall / Reinstall / Sync Bank controls (strict CSP, zero inline `onclick=`).

---

## 6. Phased Delivery & Acceptance Criteria

- **Phase 1 (MVP — End-to-End Hot-Pluggable L1/L2)**
  - Core Protocol v2.1 (`diagnostic.fingerprint`, `plugin/probe_plan`, `plugin/score_probe`, Kernel caps, `probe=true` audit isolation).
  - `scripts/fingerprint_store.py` (leaf) + `scripts/diagnostic_runner.py` (thin broker) + `default_optional` / `user_removed[]` lifecycle in `plugin_registry.py` + `install.sh` / `setup` wiring.
  - `official/model-fingerprint` in `agent-offload-plugins` (100% stdlib L1 JSD + side-channel + L2 randomized IQ canary + `group:*` handling).
  - CLI (`fingerprint run|baseline|status`) + Web UI (`Models` / `Overview` / `Plugins`) + unit & real E2E tests green across CI (`test.yml`).
- **Phase 2 (Reference Bank Attribution)**
  - `offload.py fingerprint sync-bank` cold-path sync of MIT Dubias-compatible feature bank + ModelTrace unknown-rejection gate + optional tokenizer probe.
