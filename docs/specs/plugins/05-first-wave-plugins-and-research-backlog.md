# Spec 05: First-Wave Plugins, Magpie Reference Blueprint & Deferred Research Backlog

- **Status**: Rev 2 (Converged After Blind Coverage Audit + 5-Perspective Adversarial Review Loop)
- **Depends On**: `00-overview-and-roadmap.md` through `04-marketplace-ux-and-frontend.md`

---

## 1. Repo Boundary & Packaging Discipline

- **Main `agent-offload` Repo & `.mcpb` (`scripts/build_mcpb.py`)**:
  - Bundles ONLY `builtin/*` declarative manifests & core stdlib modules (`RUNTIME_GLOBS` updated deterministically with `ZIP_STORED` + `FIXED_ZIP_DATE`).
  - Remains **100% vendor-agnostic and Magpie-agnostic** (zero private paths or Magpie runtime assumptions inside public core).
- **Standalone Official & Community Plugins**:
  - `official/magpie-bridge` and all Personal Agent connectors (`official/grok-bot`, `official/muse`, `official/gemini-app`) live in standalone packages referenced cleanly via `registry/plugins/official/`.

---

## 2. First-Wave Built-in Plugins (Toggleable, M1–M2)

Elevated from hardcoded tables into canonical `builtin/*` declarative manifests (preserving 1:1 legacy aliases per Spec `01` §6):
- **Built-in Agent Connectors (`9`)**: `builtin/pi`, `builtin/opencode`, `builtin/kimi`, `builtin/grok-cli` *(owns legacy `grok` alias; fixes `sync_docs_ssot.py` drift)*, `builtin/codex`, `builtin/claude-cli`, `builtin/gemini-cli`, `builtin/acp`, `builtin/api`.
- **Built-in Host Bridges (`4`, core-maintained in M1–M2)**: `builtin/host-claude-code`, `builtin/host-codex`, `builtin/host-cursor`, `builtin/host-antigravity`.
- **Built-in Specialist Roles (`8`, `essentials` preset)**: `builtin/researcher` (`research`), `builtin/builder` (`exec`), `builtin/fast-worker` (`fast`), `builtin/architect` (`independent-plan`), `builtin/code-reviewer` (`review-diff`), `builtin/plan-checker` (`check-plan`), **`builtin/ux-ui-reviewer`** (`ux-ui-review`, *new*), `builtin/fact-checker` (`fact-check`).
- **Built-in Featured Packs (`2`)**: `builtin/pack-spec-review` (4-angle built-in committee) + `builtin/pack-research-writing` (curated series).

---

## 3. Magpie-Inspired Ecosystem Strategy (Dependency-Aligned to M3 & M4)

### 3.1 Product Patterns Adopted from Magpie
1. Uniform built-in toggles + presets (`plugin on|off`, `preset essentials|minimal|all`).
2. Multi-source install (`registry-id | github:owner/repo@sha | ./local-dir`) + layered diagnostics (`plugin dump`).
3. First-class **AI Install Prompt** (hardened static template interpolating canonical `plugin_id` only).
4. Honest UI cards (no fake "Not Signed In" states for auth-less plugins).

### 3.2 `official/magpie-bridge` (Moved to Milestone 3 — Immediately After `plugin_rpc.py`)
*(Architect Review Fix: Dynamic Magpie routing-group discovery and `magpie tool <name>` dispatch require Tier-2 `stdio-rpc`, so `official/magpie-bridge` ships in M3 right on top of `scripts/plugin_rpc.py`, keeping M2 100% pure stdlib with zero dependency inversion!)*
- **Gateway Group Discovery**: Reads local Magpie routing groups & authenticated pools (SuperGrok, WorkBuddy, AutoClaw, Qoder, Trae, Our Free Model) strictly via Magpie's local CLI/API — never reading `~/.config/magpie/plugin-auth.json`.
- **Honest `shared_gateway` Guardrails**: Defaults `resolved_model_observable: false` for opaque groups, obeying `guard_policy.py` (`allow_flagship_route_group`) and triggering `[COUNCIL_FAMILY_UNVERIFIED]` in `scripts/council.py`.
- **Capability Tool Bridge**: Exposes installed Magpie tool plugins (`@guotree/magpie-websearch`, `magpie-workbuddy-tasks`) via `magpie tool <name>` under `trust_tier: external`.

### 3.3 Magpie-Inspired Standalone Plugin Wave (Dedicated Milestone 4)
For users who do **not** run Magpie, Milestone 4 allocates a dedicated research spike + implementation track to evaluate standalone Tier-1/Tier-2 AO plugins inspired by high-value Magpie capabilities.

---

## 4. Flagship Personal Agent Roadmap (Capped Wave-1 to Prevent Explosion)

Listed transparently in `registry/` (`status: "planned"` in M1–M2 without fake Copy-CLI buttons), implemented one proven flagship at a time:

| Priority | Plugin ID | Target User Story & Quota Model | Milestone |
|---|---|---|---|
| **#0 (Wave-1 Flagship)** | `official/grok-bot` | **Research → Article Writing**: Brain dispatches async deep web/X research on user's Grok Bot quota (`quota_isolation: "independent_consumer"`), pauses cleanly in `needs_input` if auth/confirm needed, resumes via linked child job, and returns injection-safe `handoff_capsule` directly to Brain | **M3** |
| **#1 (Wave-2)** | `official/muse` | Unlock monthly free Muse Personal Agent quota for web/consumer workflows | **M4** |
| **#2 (Wave-2)** | `official/gemini-app` | Unlock Gemini App Deep Research / personal subscription quota | **M4** |
| **#3 (Wave-2)** | `official/hark` | Personal assistant / handoff bridge evaluation (together with `#1` & `#2`, closes RFC `#16`) | **M4** |

---

## 5. Explicit Deferred Research Backlog (Gated Before M3 & M4)

No speculative coding before these verified spikes complete:

### Pre-M3 Research Spike (Before Coding `official/magpie-bridge` & `official/grok-bot`)
1. **Grok Bot Compliant Invocation Channels**: Audit viable local invocation mechanisms (official CLI / official API / bot token / user-authorized local browser bridge) against `ROADMAP.md` Anti-Roadmap compliance, measuring latency, `remote_session_id` persistence, attachments, and rate-limit behavior.
2. **Magpie Bridge Exact CLI/API Surface**: Verify exact non-secret `magpie models --json` / `magpie tool <name> --json` contracts and timeout behavior for `official/magpie-bridge`.
3. **Linked `needs_input` Resume & Prompt-Injection Red-Team**: Validate linked child job resume across CLI, MCP (`clarification`-only), and Local Dashboard amber card; red-team `handoff_capsule` framing + outbound secret denylist on hostile inputs.

### Pre-M4 Research Spike (Completed — see `pre-m4-spike-report.md`, `#216`)
4. **Magpie Community Plugin Audit**: Completed (`pre-m4-spike-report.md` §1) — GO on standalone `official/websearch` + 4 declarative role packs; keep provider pools/tools bridged via `official/magpie-bridge`; Hard No-Go on cookie-scraping proxies.
5. **Muse / Gemini App / Hark Feasibility Matrix**: Completed (`pre-m4-spike-report.md` §2) — GO on `official/gemini-app` (Google Interactions API Deep Research) & `official/muse` (Meta Model API `/v1/responses`); defer `official/hark` to MCP bridge recipe.
6. **Zero-Ops Layer-2 Ratings Architecture**: Completed (`pre-m4-spike-report.md` §3) — Selected **GitHub Discussions + Scheduled Actions Static Aggregation** (`provider: "github-discussions"`, `account_age >= 30d`, 1-user-1-vote, zero external cloud ops).

---

## 6. Post-Spec GitHub Milestones & Issue Blueprint (`CONTRIBUTING.md` Compliant)

*(Filed ONLY after these 6 specs merge to `main` via PR. Every issue is executed in its own Blue-Green worktree with local ReviewLoop ≤2 rounds and 4-platform CI.)*

### Milestone M1: `v2.0.0-alpha — Plugin Contract, Static Marketplace & Dual Frontend`
- **M1-1 (`p1`, `feature`, `internal`)**: Leaf `scripts/plugin_registry.py` (`LEAF_MODULES`) + `ao-plugin.json` validator + `plugins-lock.json` tree SHA-256 pinning (with symlink/hardlink rejection) + cache-backed `yanked_security` check + true AST ban on `pre_tool_guard.py` + `offload.py plugin` CLI (`list/search/info/on/off/add/rm/dump/refresh/validate`)
- **M1-2 (`p1`, `feature`, `internal`)**: Canonical `registry/` catalog (`builtin/*` + `pack` featured series + `planned` roadmap previews + reserved `ratings` slot), JSON Schema CI gate, namespace hijack prevention, and `build_mcpb.py` deterministic inclusion
- **M1-3 (`p1`, `feature`, `ui`, `i18n`, `internal`)**: Bilingual Public Marketplace (`agentoffload.dev/plugins/` & `/zh/plugins/`, canonical detail pages, submit hub, vanilla TS/JS facet search, static safe AI-install prompt, zero Copy-CLI on `planned` cards) + `sync_docs_ssot.py` docs & matrix auto-generation
- **M1-4 (`p1`, `feature`, `ui`, `i18n`, `internal`)**: Harden `scripts/ui.py` (migrate legacy `onclick=` to `addEventListener`, add strict nonce CSP + `textContent`-safe DOM) and ship Local Dashboard `Plugins` Tab (preset & verified `on/off` toggles, full health pills, Audit Drawer, CLI-gated install modal)

### Milestone M2: `v2.0.0 — Internal Decoupling & Built-in Role Pack`
- **M2-1 (`p1`, `feature`, `internal`)**: Decouple hardcoded connectors/hosts in `backends.py`/`host_compiler.py`/`sync_docs_ssot.py` via thin transport dispatcher (keeping `runner.py <= 130KB`, relaxing `mcp_server.py` backend enum within `<3,600` chars, fixing both `grok` SSOT drifts)
- **M2-2 (`p1`, `feature`, `internal`)**: Ship 8-role Built-in Role Pack (including `builtin/ux-ui-reviewer`), `builtin/pack-spec-review`, and `council.py` multi-role parallel review (`--roles`, shared single round increment per committee pass, `max_rounds=2`)

### Milestone M3: `v2.1.0 — Tier-2 RPC, Linked Resume, Magpie Bridge & Flagship Grok Bot`
- **M3-1 (`p1`, `feature`, `internal`)**: Linked `needs_input` resume flow (`offload.py resume <job_id>` spawning linked child job, TTY-only human approval gate for `approval`/`auth_login`/`captcha`, MCP `clarification`-only `resume_from_job`, kind-aware `ui.py` amber pause card with `expires_at`)
- **M3-2 (`p1`, `feature`, `internal`)**: Leaf `scripts/plugin_rpc.py` (`platform_io` + stdlib only, empty-env allowlist, verify-on-exec tree SHA-256, child `Popen` inside job worker, circuit breaker) + caller-side outbound exfil check & `handoff_capsule` framing + slash-safe `plugin:<encoded_id>/<target>` keys in `routing_scores.py`
- **M3-3 (`p1`, `feature`, `internal`)**: Pre-M3 Research Spike + ship standalone **`official/magpie-bridge`** + flagship Personal Agent **`official/grok-bot`** (end-to-end Research → Brain Article Writing benchmark) + Plugin Dev Kit (`plugin doctor`, `scaffold`, `--dev`, offline Conformance Suite)

### Milestone M4: `v2.2.0 — Magpie Standalone Wave, Wave-2 Personal Agents, Extended Roles & Ratings`
- **M4-1 (`p2`, `feature`, `internal`)**: Pre-M4 Research Spike (Magpie standalone candidates + Muse/Gemini App/Hark feasibility + Layer-2 ratings backend selection)
- **M4-2 (`p2`, `feature`, `internal`)**: Ship `official/muse` & `official/gemini-app` + Hark evaluation (closes RFC `#16`)
- **M4-3 (`p2`, `feature`, `internal`)**: Ship Magpie-inspired standalone plugin wave, extended Marketplace Role packs (`official/role-python-core`, `official/role-security-yagni`, `official/role-dx-advocate`, `official/role-deep-research-desk`), and activate Layer-2 Marketplace Ratings
