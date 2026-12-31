# Local Web UI Control Plane Spec (`v2.9`–`v3.1`)

> Issue: [#273](https://github.com/JazzuLu/agent-offload/issues/273) · Scope: `scripts/ui.py` (and optional leaf helpers if split) · Zero third-party runtime dependencies.

## 1. Goal

Evolve the local `127.0.0.1:8765` Web UI from a passive observability viewer into a human-first **Interactive Control Plane** that works seamlessly on both desktop browsers and mobile / IDE narrow side-panels (`<640px`), while preserving every zero-trust, flagship-protection, and stdlib-only invariant of `agent-offload`.

## 2. v2.9 Contract (Phase 1 — Control Plane, Scoring Loop & Mobile Redesign)

### Information Architecture (5-Tab 1:1 Desktop Top Nav ↔ Mobile Bottom Bar)
1. **Overview**: Action Center strip (degraded models, SPOF fallback warnings, pending `needs_input`, budget ≥80%, available updates with direct CTAs) + KPI strip (including north-star `hook_observed_direct_ratio`) + Scene Funnel + Per-Model & Per-Repo Breakdown + Recent Activity + First-Run 3-Step Onboarding when empty.
2. **Models & Routing** *(new)*:
   - Interactive `worker` / `fast` / `review_pool` workbench: 1-click Set as Primary, ▲/▼ reorder, bind/remove discovered cheap models (code-enforced flagship blocklist), 1-click 2s Smoke Probe, and `fallback.quality_demotion` (`warn` ↔ `auto_same_tier`) toggle.
   - Empirical Model Scorecard (`routing_scores`): `target × scene` Beta score (0–100), band (`Trusted` / `Standard` / `Degraded`), `n_eff`, cooldown & flagship-leak indicators, plus per-target `Reset Score` and `Unblock Leak`.
   - Route Groups (`route_groups`): gateway target, capability band, billing mode, cache stickiness, and observability status.
3. **Activity**: Existing `Events / Task Chains / Async Jobs` + inline & drawer **👍 / 👎 Feedback** buttons (live score update) + complete per-run drawer telemetry (`thinking`, `cache_read`/`cache_write`, `is_gray`, `group_id`, `resolved_model_observable`).
4. **Plugins**: Existing Plugins Center + read-only **Scenes Catalog** sub-view surfacing `snap.scenes` (access, trust tier, `max_rounds`, routed pool).
5. **System**: Existing `ui_service`, updates, safety resets, and host snippets (upgraded in `v3.0` with Remote mode, Doctor, Budget/Policy editor).

### Tier-A Local HTTP Mutation Endpoints (Loopback + Token + CSRF Header)
| Route | Payload | Behavior & Guardrails |
| :--- | :--- | :--- |
| `POST /api/feedback` | `{run_id, vote: "up"\|"down", target?, scene?}` | Calls `routing_scores.record_explicit_feedback(source="user")`; returns updated score row. |
| `POST /api/scores/reset` | `{target?: string, all?: bool}` | Calls `routing_scores.reset_scores(...)`; requires 2-click UI confirmation. |
| `POST /api/scores/unblock` | `{target: string}` | Calls `routing_scores.unblock_flagship_leak(...)`; clears persistent leak breaker only. |
| `POST /api/pools/update` | `{role: "worker"\|"fast"\|"review_pool", candidates: string[]}` | Validates against `backends.is_forbidden_model()` & uncontrolled ACP rules; atomic `0600` config write; rejects flagship/empty-invalid entries fail-closed (HTTP 400). |
| `POST /api/pools/smoke` | `{target: string}` | Runs bounded 2–6s read-only smoke probe on a single bound cheap worker candidate; rejects flagship targets; returns `{ok, latency_ms, error?}`. |
| `POST /api/routing/prefs` | `{quality_demotion: "warn"\|"auto_same_tier"}` | Atomic `0600` config update for `fallback.quality_demotion`. |

### Mobile & Narrow-Pane Layout (`<640px` & `640–1023px`)
- `<640px`: single-row compact top bar (`48px`), fixed bottom 5-Tab bar (`56px + env(safe-area-inset-bottom)`), stacked card view for wide tables, bottom-sheet Detail Drawer (`max-height: 85dvh`), `>=44px` tap targets, `touch-action: manipulation`, and `>=16px` inputs to prevent iOS Safari zoom.

## 3. Non-Goals (Deferred to v3.0 / v3.1)
- **v3.0**: Local vs Remote Web UI (`--lan`/`--tls`/persistent `AGENT_OFFLOAD_WEB_KEY` + dynamic remote privilege lock), API/ACP/Custom backend editor, read-only Playground, multi-workspace policy/budget/glob editor, live Doctor panel, `clarification` in-UI resume.
- **v3.1**: Bidirectional Peer-to-Peer Remote CLI Offload (`offload.py serve` + `backend="remote"`), Council diff comparison, host setup builder, storage cleanup & shareable ROI card.
- **Never over HTTP without TTY**: arbitrary remote plugin install/rm/update (`HTTP 403`), writing host dirs (`~/.claude`/`~/.codex`/`~/.cursor`), weakening `forbidden_models`, `trust-repo` pinning, or `approval`/`auth_login`/`captcha` resume.

## 4. Acceptance Criteria
- All 6 new Tier-A routes reject missing CSRF/token, bad JSON, and forbidden/flagship models fail-closed.
- Zero inline `onclick=` handlers, valid cryptographic CSP nonce, 100% EN/ZH i18n key & placeholder parity.
- `python3 -m unittest discover -s tests -q` (including `test_architecture.py` and `test_ui.py`) passes on Ubuntu & Windows CI.
- Live visual inspection passes on desktop (`1440px`) and mobile (`390px`) across Dark/Light and EN/ZH.
