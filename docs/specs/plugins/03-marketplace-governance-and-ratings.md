# Spec 03: Marketplace Data Model, Governance Rules, Ratings & Third-Party DX

- **Status**: Rev 2 (Converged After Blind Coverage Audit + 5-Perspective Adversarial Review Loop)
- **Depends On**: `00-overview-and-roadmap.md`, `01-plugin-protocol-and-isolation.md` (Normative Schema SSOT), `02-roles-and-review-loop.md`

---

## 1. Data Model Decision: Single Lean Typed Registry (Zero Premature Bloat)

### 1.1 Why NOT Separate Databases/Repos, and Why NOT Flat Tags Alone
- **No separate repos/tables per category**: At Wave-1 scale (~10–50 plugins), splitting Connectors, Roles, Hosts, and Packs across separate repos breaks cross-references, duplicates CI, and complicates deterministic static site builds.
- **No flat unstructured tags alone**: Connectors, Roles, Hosts, and Packs carry distinct runtime contracts normatively defined in Spec `01`.
- **Single Canonical Static Catalog (`registry/`)**:
  - `registry/plugins/{builtin,official,community}/*.json` compiles deterministically into `registry/dist/index.json` (CI `--check` gated).
  - **Marketplace Series & Review Committees**: Plain `kind: "pack"` entries with `featured_series: true` and `members: [plugin_id, ...]` (zero duplicate plugin definitions; zero extra `collections.json` layer until catalog exceeds `>30` community plugins).
  - **Pack Install Contract**: `offload.py plugin add <pack-id>` installs member plugins through the exact same trust/consent flow and **NEVER silently overwrites** existing user `role_bindings` or `aliases`.

### 1.2 Closed Registry Facet Enums (Aligned 1:1 with Spec `01` §1.1)
- `kind`: `connector` | `role` | `host` | `pack`
- `subtype`: `personal-agent` | `coding-cli` | `gateway-bridge` | `worker` | `reviewer` | `planner` | `bundle`
- `trust_tier`: `read` | `scoped-write` | `external`
- `billing_hint`: `free-quota` | `subscription` | `api` | `local-free`
- `verification`: `builtin` | `official` | `community-audited` | `unverified`
- `status`: `stable` | `preview` | `planned` | `deprecated` | `yanked_security`
- `os`: `macos` | `linux` | `windows`

### 1.3 `RegistrySource` Abstraction, Offline Guarantee & Namespace Protection
- Default source: static `https://agentoffload.dev/registry/index.json` cached at `~/.local/state/agent-offload/registry_cache.json`.
- **100% Offline Runtime Guarantee**: Once installed, `offload` execution, `pre_tool_guard`, and `offload.py ui` NEVER require network access.
- **Namespace Hijack Ban**: Custom/enterprise entries in `config.json` `plugin_registries: [{ id, url, priority }]` are **strictly forbidden from declaring or overriding `builtin/*` or `official/*` namespaces** (rejected fail-closed at cache parse time).

---

## 2. Marketplace Governance Rules (Explicit & Enforceable)

### 2.1 Namespaces & Ownership
- `builtin/<slug>` — bundled inside `agent-offload` (included deterministically in `.mcpb` via `scripts/build_mcpb.py`).
- `official/<slug>` — org-maintained standalone packages (keeps public core repo 100% vendor/Magpie-agnostic).
- `community/<github-owner>/<slug>` — third-party plugins; `<github-owner>` must match submitting GitHub repo owner.
- `local/<slug>` — unlisted dev or private enterprise plugins (`--dev` or private Git URL).

### 2.2 Submission & Admission Gate (Automated CI + Maintainer Sign-Off)
Every PR to `registry/plugins/community/` MUST pass:
1. **Schema, License & Bilingual Gate**: Valid `ao-plugin.json` (Spec `01`), valid SPDX `license`, `en` required (`zh` encouraged; missing `zh` falls back cleanly to `en` with `[EN]` tag per Spec `01` §1.1), valid `min_ao_version`.
2. **Immutable Ref & Tree SHA-256 Pinning**: Public entries MUST pin an immutable Git commit SHA or release tarball + `tree_sha256` (floating `main`/`latest` refs and opaque vendored binaries rejected).
3. **Least-Privilege & Zero-Bypass Audit**: Accurate `trust_tier`, `permissions`, `quota_isolation`, and `integration_mode`; zero attempts to weaken `pre_tool_guard`, `forbidden_models`, or `snapshot.py`.
4. **Offline Conformance Receipt (M3+)**: Tier-2 `stdio-rpc` plugins must pass `offload.py plugin validate --conformance` (handshake, response completion, timeout, cancel, `needs_input`, error envelope, malformed frame, empty-env leak test).
5. **Human Maintainer Approval (`CONTRIBUTING.md`)**: External registry PRs never auto-merge.

### 2.3 Deprecation vs Security Yank (`deprecated` vs `yanked_security`)
- **`deprecated`**: Advisory warning in `plugin list`/`info`/`doctor` with `replaced_by` migration pointer; existing runs still work.
- **`yanked_security`**: Hard revocation (`yank_reason` required).
  - **Honest Cache-Backed Enforcement**: Checked by `scripts/plugin_registry.py` (NOT `update_check.py`, preserving `update_check.py`'s strict import allowlist in `tests/test_architecture.py`!) against `registry_cache.json` at plugin launch and refreshed on `plugin update` / `plugin refresh`.
  - When a cached yank matches an installed version, launch is immediately refused with `[PLUGIN_YANKED_SECURITY]`. Offline runs explicitly display cache age in `plugin dump` and do not claim real-time remote revocation.

### 2.4 Personal Agent Compliance & Anti-Roadmap Bright Line (`ROADMAP.md` Anti-Roadmap & `#107`)
- **Official / Community-Audited Tiers**: Permit ONLY `integration_mode` in `["official-api", "official-cli", "bot-token", "local-authorized-bridge"]` (running strictly on the user's machine).
- **Hard Ban**: Reverse-engineered web-chat proxy servers, shared cookie farms, or credential-harvesting wrappers are prohibited from `official` and `community-audited` tiers.
- **Privacy Invariant**: Every Personal Agent listing clearly states: *"Runs 100% locally with your own account/quota; `agent-offload` never hosts proxies or collects credentials."*

---

## 3. Dual-Layer Rating & Scoring Interface Reservation

### Layer 1 — Local Empirical Telemetry Score (Active M2–M3, Zero Server Cost)
- Extends `scripts/routing_scores.py` (`SCHEMA_VERSION = 1` preserved) with slash-safe `plugin:<encoded_id>/<target>` keys (`~`-encoded per Spec `01` §6).
- Tracks objective signals locally per `(plugin, role)`: success rate, crash/timeout rate, guardrail compliance, Brain tokens shielded, cold-start latency. `AUTH_EXPIRED`/`QUOTA_EXHAUSTED` trigger Class-A cooldown without penalizing reliability.
- Surfaced via `offload.py scores list --plugins` and inside the local UI Slide-Over Drawer.

### Layer 2 — Community Marketplace Ratings (Schema Slot Reserved in M1, Backend Deferred to M4+)
Every `registry/dist/index.json` entry reserves an optional `ratings` block:

```json
"ratings": {
  "schema_version": 1,
  "provider": "none",
  "average": null,
  "count": 0,
  "breakdown": { "reliability": null, "quota_value": null, "setup_ease": null },
  "compat_votes": { "works": 0, "broken": 0, "for_ao_version": null },
  "ratings_ref": null
}
```

- In M1–M3 (`provider: "none"`), ZERO rating server/moderation code is built and ZERO fake/empty star widgets clutter the UI.
- In M4+, activating a lightweight zero-ops ratings provider lights up stars, sub-scores, and compatibility votes with zero manifest/frontend schema migration.

---

## 4. Third-Party Developer Funnel & DX (6 Contribution Paths)

| Tier | Contributor Persona | Effort | What They Contribute | Tooling Provided |
|---|---|---|---|---|
| **1** | Domain Expert / Prompt Crafter | ~10 min | Declarative Specialist Role (`kind: role`, Markdown + frontmatter) | Template + `plugin validate` (M1) |
| **2** | Workflow Curator | ~15 min | Curated Series / Pack (`kind: pack`) | JSON Schema CI check (M1) |
| **3** | Emerging CLI/API Maintainer | ~30 min | Declarative ACP or HTTP Connector (`kind: connector`, Tier 1) | Declarative schema + `plugin validate` (M1–M2) |
| **4** | Personal Agent / Bridge Dev | ~2–4 hrs | Ephemeral Tier-2 `stdio-rpc` Connector in Node/TS/Python/Go | `plugin scaffold`, `--dev`, Offline Conformance Suite (M3) |
| **5** | IDE / Harness Contributor | Core PR | Host Bridge (`kind: host`, Tier-1 template / core PR) | Hook payload fixtures + `doctor` tests |
| **6** | Enterprise / Internal Team | Private | Internal gateway/compliance plugins via private Git or `plugin_registries` | `git+ssh://` install + lockfile pinning |

---

## 5. CLI-First Lifecycle Commands (Zero MCP Schema Bloat)

```bash
# Discovery & Diagnostics (M1)
offload.py plugin list [--installed | --builtin | --kind <k> | --json]
offload.py plugin search <query> [--billing free-quota] [--trust read|external]
offload.py plugin info <id>
offload.py plugin dump [--json]               # Layered origins, tree SHA-256, cache age, effective permissions
offload.py plugin refresh                     # Refresh local registry_cache.json (including yank status)

# Transactional Lifecycle (M1; TTY-Gated Consent & Atomic Rollback)
offload.py plugin add <registry-id | github:owner/repo@<sha> | ./local-dir> [--dev] [--yes]
offload.py plugin rm <id> [--purge-data]      # Prunes lockfile + warns on dangling role_pool/role_bindings
offload.py plugin on|off <id>                 # Uniform toggle for builtin/* and verified external plugins
offload.py plugin preset <essentials|minimal|all>
offload.py plugin update [<id>]               # Blocks & re-prompts if permissions/tier escalated
offload.py plugin validate <dir>              # Offline manifest + schema + trust lint (M1)

# Tier-2 Health & Developer Kit (M3, once plugin_rpc.py ships)
offload.py plugin doctor [<id>]               # Runtime version check + handshake/auth_status
offload.py plugin validate <dir> --conformance
offload.py plugin scaffold <connector|role|pack> <name>
```
