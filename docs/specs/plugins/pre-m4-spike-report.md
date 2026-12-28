# Pre-M4 Research Spike Report (`#216` · M4-1)

- **Date**: 2026-12-28
- **Spec Reference**: `docs/specs/plugins/05-first-wave-plugins-and-research-backlog.md` (§3.3, §4, §5)
- **Boundary**: Public core `agent-offload` stays 100% pure Python stdlib & vendor-agnostic; all Tier-2 official plugins live in [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins).

---

## 1. Magpie Community Plugin Audit (`magpie-community/plugins`)

Surveyed the live `magpie-community/plugins` monorepo (`160+` packages) and local `magpie tools` / `magpie plugin list --json` surface to classify high-value candidates for users **with** vs **without** Magpie:

| Capability / Plugin Family | Verdict | Rationale |
|---|---|---|
| **Multi-engine Web Search (`@guotree/magpie-websearch`: Jina, Tavily, Kagi, Serper, Perplexity, etc.)** | **Dual: Bridge via `official/magpie-bridge` (already live) + Standalone Tier-2 `official/websearch` (M4-3 GO)** | Magpie users already get `tool:web_search` / `tool:web_fetch` via `official/magpie-bridge` (zero extra keys). Non-Magpie users benefit from a pure-stdlib Tier-2 `official/websearch` connector supporting explicit user API keys (`TAVILY_API_KEY` / `JINA_API_KEY` / `SERPER_API_KEY`) under `trust_tier: external`. |
| **Provider auth & free-quota pool adapters (`opencode-*-auth`, `workbuddy`, `qoder`, `trae`, `kiro`, `autoclaw`, `our-free-model`)** | **Bridge via `official/magpie-bridge` ONLY (No-Go standalone)** | Pool rotation, OAuth token refresh, and gateway routing are Magpie's core domain; duplicating 30+ vendor auth flows violates `agent-offload`'s zero-daemon / thin-dispatcher boundary. |
| **Task/utility MCP tools (`magpie-workbuddy-tasks`, `generate_image`, `analyze_image`)** | **Bridge via `official/magpie-bridge` ONLY** | Already auto-discovered dynamically via `magpie tools` (`46` live targets verified in M3) with zero per-tool boilerplate. |
| **Cookie/desktop-session reverse proxies (`gemini-web`, `doubao-work`, `kimi-work`, `mclaw`)** | **Out of Scope (Hard No-Go)** | Explicitly prohibited by `ROADMAP.md` Anti-Roadmap for `official/*` tier (fragile CAPTCHA/session scraping, vendor ToS risk). |
| **Extended Specialist Role Packs (`role-python-core`, `role-security-yagni`, `role-dx-advocate`, `role-deep-research-desk`)** | **Standalone Declarative Tier-1 in `agent-offload-plugins` (M4-3 GO)** | Zero runtime dependency, works with any existing backend + `council.py --roles` / `--pack`, immediate value for all users regardless of Magpie. |

---

## 2. Wave-2 Personal Agents Feasibility Matrix (M4-2 / `#217`, closes `#16`)

Evaluated compliant invocation channels against `ROADMAP.md` Anti-Roadmap (zero cookie-scraping reverse proxies):

| Agent | Compliant Transport | Auth & `quota_hint` | Async / Session & Attachments | Cross-Platform Reliability | M4-2 Verdict |
|---|---|---|---|---|---|
| **`official/gemini-app`** | **Google Gemini Interactions API** (`https://generativelanguage.googleapis.com/v1beta/interactions`, official async Deep Research agent) | `GEMINI_API_KEY` (explicit `permissions.env`; `needs_input(auth_login)` → AI Studio when missing); structured token usage + interaction status | Native async interaction IDs (`remote_session_id`), multi-turn follow-up, citations, file/URL context | **High** (pure Python stdlib HTTPS, macOS/Linux/Windows) | **GO (Primary Wave-2 Flagship)** — ship pure-stdlib Tier-2 `stdio-rpc` connector in `agent-offload-plugins/plugins/gemini-app/` |
| **`official/muse`** | **Official Meta Model API** (`https://api.meta.ai/v1/responses`, `muse-spark` / `muse-wonder-1.0`) or local **Muse Code CLI** (`muse`). *Explicitly reject cookie-scraping `muse-mcp` wrappers.* | `MODEL_API_KEY` (or local `muse` CLI auth); honest `needs_input(auth_login)` when unconfigured | Standard `/v1/responses` `previous_response_id` multi-turn session, large context window, zero daemon | **High** (pure Python stdlib HTTPS; CLI fallback optional) | **GO (Wave-2 Secondary)** — ship pure-stdlib Tier-2 `stdio-rpc` connector in `agent-offload-plugins/plugins/muse/` |
| **`official/hark`** | Remote MCP endpoint (`https://harkstudio.io/mcp`, OAuth/Bearer token) or `harkctl` CLI; consumer "Handoff" cloud browser actions require interactive credentials/payment vault | OAuth / Bearer PAT (`HARK_API_TOKEN`); no stable public REST/quota schema yet | Cloud CUA actions frequently require human vault/approval pauses | **Medium-Low** (early preview endpoint; high interactive friction) | **DEFER / EVAL MEMO ONLY (No-Go for `official/*` Tier-2 in M4-2)** — document compliant MCP bridge recipe & close `#16` with `grok-bot` + `gemini-app` + `muse` + Hark evaluation record |

---

## 3. Zero-Ops Layer-2 Marketplace Ratings Architecture (M4-3 / `#218`)

Compared the two candidate architectures for activating the reserved `ratings` slot in `registry/dist/index.json` (`schema_version: 1`):

| Criterion | Option A: GitHub Discussions + Scheduled Actions Static Aggregation | Option B: Cloudflare Worker + GitHub OAuth + KV |
|---|---|---|
| **Ops & Secret Surface** | **Zero external infrastructure** (`GITHUB_TOKEN` inside GitHub Actions only; zero OAuth `CLIENT_SECRET`, zero third-party hosting account) | Requires Cloudflare account, Workers deployment, GitHub OAuth App (`CLIENT_SECRET`), KV namespace, and ongoing CORS/cookie maintenance |
| **Anti-Sybil Safety** | **Strong & auditable**: GitHub Discussions require a real GitHub account; aggregator script enforces minimum account age (`>= 30 days`), 1 vote per `(github_login, plugin_id)` (latest comment/reaction wins), and deterministic JSON output committed/published to Pages | Stronger real-time rate limiting, but adds custom OAuth session attack surface |
| **Read Latency & Cost** | `$0`, static `ratings.json` served from GitHub Pages CDN alongside `registry/index.json` | Free tier, extra moving part |
| **UX Tradeoff** | Clicking "Rate / Report Compat" opens the plugin's pre-filled GitHub Discussion thread (no embedded inline star widget, 100% transparent & public) | Embedded inline rating widget on `agentoffload.dev` |

**Decision (M4-3 GO — Option A)**: Adopt **GitHub Discussions + Scheduled GitHub Actions Static Aggregation** (`provider: "github-discussions"`):
- Zero external cloud accounts or secrets (`100%` aligned with `agent-offload`'s zero-ops philosophy).
- One GitHub Discussion per plugin under category `Plugin Ratings` (`ratings_ref` = Discussion URL), aggregated daily (and on `workflow_dispatch`) by a pure-stdlib Python script into static JSON merged during `build_registry.py` / `sync_docs_ssot.py`, enforcing `account_age >= 30d` and 1-user-1-vote deduplication.
- Upgradeable to Option B later without changing `registry-entry.schema.json` (already reserves `ratings.provider` and `ratings.ratings_ref`).

---

## 4. Go / No-Go Summary for M4-2 (`#217`) & M4-3 (`#218`)

1. **`#217` (M4-2, closes `#16`)**: **GO** on `official/gemini-app` (Interactions API Deep Research) + `official/muse` (Meta Model API `/v1/responses`) in `JazzuLu/agent-offload-plugins`; **DEFER** `official/hark` to compliant MCP bridge recipe.
2. **`#218` (M4-3)**: **GO** on `official/websearch` (pure-stdlib multi-provider search for non-Magpie users) + 4 extended declarative role packs (`official/role-python-core`, `official/role-security-yagni`, `official/role-dx-advocate`, `official/role-deep-research-desk`) + Option A **GitHub Discussions Static Ratings Aggregator** (`provider: "github-discussions"`).
