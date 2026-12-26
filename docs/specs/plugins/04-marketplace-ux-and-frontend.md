# Spec 04: Marketplace UX/UI & Dual Frontend Specification

- **Status**: Rev 2 (Converged After Blind Coverage Audit + 5-Perspective Adversarial Review Loop)
- **Depends On**: `00-overview-and-roadmap.md`, `01-plugin-protocol-and-isolation.md`, `03-marketplace-governance-and-ratings.md`

---

## 1. Design Mandate: High-Craft Product Storefront With Hardened Security

The Marketplace frontend is the **primary product face** of `agent-offload`. Both surfaces share our established **technical blueprint aesthetic** (`agentoffload.dev` + Linear/Geist precision in `scripts/ui.py`) and read from **one deterministic data source** (`registry/dist/index.json`).

### Core UX & Security Principles
1. **Outcome-First Copy**: Lead with concrete user wins (*"Dispatch Grok Bot deep research right from your CLI"*, *"Add an adversarial UX/UI reviewer"*), never transport jargon.
2. **Honest Status & Zero Fake Cards** *(Lesson from Magpie)*:
   - Never display a "Not Signed In" indicator when `auth_status == "not_applicable"`.
   - Never render a `Copy CLI` install button on `status: "planned"` roadmap items (render `Coming in M3/M4` + `Track Issue` instead).
   - Never clutter M1–M3 cards with empty 0-star placeholders while `ratings.provider == "none"`.
3. **Prompt-Injection-Safe AI Install Prompt** *(Lesson from Magpie + Red-Team Hardening)*:
   - Every installable (`stable` / `preview`) plugin detail page provides **1-Click CLI Command** + **1-Click "Let My AI Install It" Prompt**.
   - **Security Invariant**: The AI Install Prompt is generated strictly from a hardcoded static template that interpolates ONLY a canonical `plugin_id` matching Spec `01` §1.1's exact segment grammar (`^(builtin|official|local)/[a-z0-9][a-z0-9-]{0,39}$` or `^community/[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,39}$`) — **NEVER author-controlled `name`, `summary`, or registry copy, and NEVER `--yes`** (human review remains mandatory).
4. **Zero XSS → RCE in Local Dashboard**: Local `offload.py ui` migrates inline event handlers to `addEventListener`, enforces strict nonce CSP + `textContent`-safe DOM rendering, and **NEVER downloads or installs Tier-2 executables via localhost HTTP**.
5. **100% Bilingual EN / 简体中文 Parity**: All chrome, filters, badges, empty states, and error hints maintain EN/ZH parity (`tests/test_portal.py` + `tests/test_i18n.py`). Community entries lacking `zh` fall back cleanly to `en` with a subtle `[EN]` chip (Spec `01` §1.1).

---

## 2. Frontend A — Public Plugin Marketplace (`agentoffload.dev/plugins/` & `/zh/plugins/`)

### 2.1 Technical Fit with Existing `website/` Architecture
`website/` runs **pure static Astro 5 + Starlight 0.32 + GSAP with ZERO React/Vue/Svelte adapters** (`website/astro.config.mjs`, `trailingSlash: 'always'`).
- `scripts/sync_docs_ssot.py` (zero sibling imports, dual-run byte-deterministic) compiles `registry/dist/index.json` into `website/src/data/ssot.json`.
- `/plugins/` and `/zh/plugins/` are build-time static Astro pages enhanced with lightweight **vanilla TypeScript/JS** (`<5 KB` gzipped) for instant search, URL query-string facet filters (`?kind=connector&billing=free-quota`), `/` keyboard focus, and 1-click CLI / AI-Prompt copy.

### 2.2 Information Architecture & Routes
1. **`/plugins/` & `/zh/plugins/` — Marketplace Directory**
   - **Value Hero**: Headline (*"Plug your Personal Agents & Specialist Roles into any Brain CLI"*), live verified counts, primary CTAs (**Explore Built-in & Official** · **Submit a Plugin**).
   - **Featured Series Strip** (rendered from `kind: "pack"` entries with `featured_series: true`):
     - *Free-Quota Personal Agents* · *Engineering Review Committee* · *Deep Research → Writing Desk*
   - **Search & Facet Bar** (URL deep-linked):
     - Category tabs (5): `All` · `Personal Agents` · `Coding Connectors` · `Specialist Roles` · `Packs & Hosts`
     - Facet pills (4 clean, non-redundant): `Free / Sub Quota` · `Verified (Built-in/Official)` · `Read-Only` · `External`
   - **Card Grid** (3-col desktop / 2-col tablet / 1-col mobile; **strict 5-element anatomy — zero duplication**):
     1. **Header**: Icon + Title + single combined Trust/Status pill (`Built-in` / `Official` / `Community` · `Preview` / `Planned`)
     2. **Summary**: Crisp 2-line outcome copy (with `[EN]` fallback chip if untranslated in `zh`)
     3. **Category & Billing**: Max 2 clean pills (`subtype` + `billing_hint`, e.g., `Personal Agent · Subscription`)
     4. **Compatibility**: `v2.x · macOS/Linux/Win` (auto-upgrades to `★ 4.8 (120)` only when `ratings.provider != "none"`)
     5. **Primary Action**: For `stable`/`preview` → 1-click `Copy CLI`; for `planned` → `Coming in M3/M4 · Track Issue →` (**never Copy CLI!**)
   - **Empty / Filtered State**: Clear `Reset Filters` button + *"Request or build this plugin →"* link to `/plugins/submit/`.

2. **`/plugins/<slug>/` & `/zh/plugins/<slug>/` — Dedicated Plugin Detail Page (SEO/AEO)**
   - **Canonical URL Slug**: `official/grok-bot` → `/plugins/official-grok-bot/` (per Spec `01` §1.1).
   - **Split Header**: Identity, version, SPDX license, `min_ao_version`, OS pills, and **Tabbed Install Card** (`CLI Command` | `AI Install Prompt` — hidden/replaced with Roadmap Milestone & Issue tracker link when `status == "planned"`).
   - **User Story & Dispatch Example**: Concrete 1-command example + expected `⚡ AO:` receipt / `handoff_capsule` flow.
   - **Security & Trust Disclosure Table**: `trust_tier`, `integration_mode`, `quota_isolation`, explicit `permissions` (`network` / `env` / `filesystem`), `writes_workspace`, and local-only credential privacy notice.
   - **Requirements & Companions**: Required runtimes (`node >= 20`, `magpie`, etc.), recommended Roles/Connectors, conflicts.
   - **Ratings & Compatibility Section**: Shown cleanly only when `ratings.provider != "none"` (in M1–M3, a single subtle line notes `Local telemetry available via offload.py scores list` — zero dead star UI).

3. **`/plugins/submit/` & `/zh/plugins/submit/` — Third-Party Contributor Hub**
   - 6-tier contributor funnel table, starter `ao-plugin.json`, `plugin validate` / conformance commands, governance checklist, and Registry PR link.

---

## 3. Frontend B — Local Dashboard Plugins Tab (`scripts/ui.py`)

Preserves `scripts/ui.py`'s core invariants: **100% stdlib loopback-only (`127.0.0.1`), ZERO external network calls, CSRF/Origin/Host validation**.

### 3.1 Mandatory Security Hardening (M1-4 Prerequisite)
1. **Inline Event Migration + Strict Nonce CSP**: Refactor existing inline `onclick=` handlers in `scripts/ui.py` to delegated `addEventListener`, then ship strict header:
   `Content-Security-Policy: default-src 'self'; script-src 'nonce-<per-request-nonce>'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:`.
2. **Safe DOM Rendering**: Render ALL plugin-sourced and untrusted strings (`name`, `summary`, `permissions`, `yank_reason`, `input_request.prompt`) exclusively via `textContent` / `createElement` — never raw `innerHTML`.
3. **Strict Local Mutation Boundary (Neutralizing XSS → RCE)**:
   - **Allowed via CSRF-protected `POST`**: Built-in preset switch (`essentials`/`minimal`/`all`) and `on/off` toggle of **already-installed, SHA-256-verified, non-yanked** plugins.
   - **Forbidden via Local HTTP**: Remote plugin download, git clone, Tier-2 installation, permission escalation approval, or credential purge. Clicking `Install` / `Update` / `Remove` opens a **CLI Consent Preview Modal** with 1-click copy for TTY execution (plus outbound link to `agentoffload.dev/plugins/`).

### 3.2 Core Local UI Views (Lean & Complete Error Coverage)
1. **Installed Plugins Inventory**:
   - Built-in Preset selector + grouped list (`Built-in` vs `Installed External`) + top-right CTA `"Browse Marketplace (agentoffload.dev/plugins) ↗"`.
   - Columns (clean 4-column table): **Name & Kind** · **On/Off Toggle** · **Honest Health Pill** · **Inspect**.
   - **Complete Health Pill Vocabulary** (mapped 1:1 to Spec `01` & `03`):
     - `Ready` · `Needs Login` *(only if `auth_status != not_applicable`)* · `Runtime Missing` · `Hash Mismatch` · `Quarantined` *(circuit breaker tripped)* · `Quota Cooldown` · `Deprecated` · `Yanked` *(refused at launch)*.
   - **Empty / Offline / Timeout States**:
     - No cached catalog yet → clear prompt: *"No local catalog cache. Run `offload.py plugin refresh` or browse `agentoffload.dev/plugins/`."*
     - Cached catalog present → subtle `"Offline cache · updated <timestamp>"` badge.
     - Slow/hung `doctor` (`>3s`) → `"Doctor timed out (3s) — inspect logs in drawer"`.
2. **Slide-Over Security & Diagnostic Drawer** (reuses existing `v1.5` drawer):
   - Manifest summary, pinned `tree_sha256`, approved permissions table, **Local Empirical Score (`routing_scores`)** (kept inside the drawer to keep the main table uncluttered), `doctor` + `quota_hint`, and `plugin dump` layered origins.
3. **Live Async Job Board `needs_input` Pause Card (Kind-Aware)**:
   - Branches strictly on `input_request.kind`:
     - **`clarification`**: Renders `input_request.prompt`, clickable `choices` chips (if present) that pre-fill the copyable command `offload.py resume <job_id> --input "<choice>"`, plus a note that Brain can resume clarification programmatically via `offload(resume_from_job=...)`.
     - **`auth_login` | `captcha` | `approval`**: Renders `input_request.prompt`, displays `action_url` ONLY as a **non-local (`https://`, rejecting `localhost`/`127.0.0.1`/private IPs) copyable external URL with warning**, and copies the TTY-only command `offload.py resume <job_id> --confirmed`.
   - Always renders `expires_at` countdown (or red `"Expired — start a fresh job"` state once elapsed) so stale pauses never look resumable after `SESSION_EXPIRED`.

---

## 4. Complete Docs & SSOT Synchronization (`docs/` + `website/`)

1. **`scripts/sync_docs_ssot.py`** (zero sibling imports, dual-run deterministic):
   - Compiles `registry/dist/index.json` → `website/src/data/ssot.json` and generates bilingual reference pages:
     - `docs/plugins` (Plugin Architecture & 8 Quality Gates)
     - `docs/plugins/personal-agents` (Personal Agent Quotas, `needs_input` Resume & Research→Writing Guide)
     - `docs/plugins/roles-and-review-loop` (Built-in Roles & Multi-Angle Review Loop)
     - `docs/plugins/marketplace-rules` (Governance, Compliance, Trust Tiers & Ratings)
     - `docs/plugins/authoring` (Third-Party Authoring Guide & Tier-2 Stdio RPC Reference)
   - **Eliminates Existing SSOT Drift**: Auto-generates Host & Worker compatibility matrices AND `OFFLOAD_BACKEND` docs directly from `registry/plugins/builtin/` (automatically fixing both `grok` omissions in `sync_docs_ssot.py`).
2. **`website/astro.config.mjs`**: Adds top-level **Plugins Marketplace** nav link + bilingual **Plugin Ecosystem** sidebar group.
3. **CI Gates (`test.yml` & `pages.yml`)**: `sync_docs_ssot.py --check`, `tests/test_portal.py` (determinism, EN/ZH parity, zero private leaks), and `tests/test_ui.py` (CSP header, zero `onclick=`, `textContent`-safe DOM tests).
