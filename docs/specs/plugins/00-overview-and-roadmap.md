# Spec 00: Plugin System Overview, Meta-Architecture & Evolution Roadmap

- **Status**: Rev 2 (Converged After Blind Coverage Audit + 5-Perspective Adversarial Review Loop)
- **Target Release Train**: `v2.0.0` (M1–M2) → `v2.1.0+` (M3–M4)
- **Normative Schema SSOT**: All manifest, transport, lockfile, RPC, `needs_input`, and security schemas are defined normatively in `01-plugin-protocol-and-isolation.md`. Other specs reference `01` rather than duplicating schemas.

---

## 1. Product North Star & Flagship User Story

### 1.1 The Moat: Unlock Personal Agent Quotas + Eliminate Cross-Window Copy-Paste
Most agent tools compete solely on API cost. Real power users already hold high-value **free or subscribed Personal Agent quotas** (Muse monthly free tier, SuperGrok / Grok Bot, Gemini App, Hark, WorkBuddy, AutoClaw, etc.) with specialized capabilities (live X/web deep research, consumer ecosystems, multimodal attachments).

**Flagship User Story (Day-1 North Star)**:
> A user is drafting an article inside their Brain CLI (Antigravity / Claude Code / Codex). Instead of switching windows to prompt Grok Bot to research a topic, waiting, manually copying the output back, and prompting the Brain again, the Brain dispatches a single async offload to `official/grok-bot`. If login/CAPTCHA/confirmation is needed, the turn ends cleanly in `needs_input` with exact instructions; after human confirmation via `offload.py resume <job_id>`, a linked resume job continues the same remote thread. On completion, the Kernel wraps the external research in an injection-safe `handoff_capsule` and hands it straight to the Brain to draft — **zero manual relaying, zero Brain context rot, maximum reuse of free/subscribed quotas**.

### 1.2 Why a Plugin System Is Mandatory (Codebase Evidence)
In `v1.14.3`, adding a single CLI worker touches **9+ hardcoded sites** (`scripts/backends.py`, `scripts/runner.py`, `scripts/mcp_server.py`, `scripts/offload.py`, `scripts/sync_docs_ssot.py` — where `grok` is already drifted/omitted in both the worker matrix and `OFFLOAD_BACKEND` docs), and `scripts/runner.py` is **126,723 bytes** against its hard `130,000`-byte CI ceiling (`tests/test_architecture.py`). Meanwhile, Personal Agents require heterogeneous auth, attachments, and async threads that would violate `agent-offload`'s **100% Python 3.10+ stdlib zero-dependency core** if embedded directly.

---

## 2. First-Principles Meta-Architecture

### 2.1 Micro-Kernel + Capability Extension Points (Extensible Without v1 Bloat)
```text
+-------------------------------------------------------------------------+
|                   CORE KERNEL (Immutable, 100% stdlib)                  |
|  Flagship & Quota-Isolation Guard · 3-Tier Trust · Outbound Exfil Check |
|  Layer-3 Snapshot Diff · Verify-on-Exec SHA-256 Lock · 7-State Jobs     |
|  Nonce Handoff Capsules · Budget/Audit · Empirical Beta Scoring         |
|  Thin Plugin Registry & Transport Dispatcher (`api_version` negotiation)|
+-------------------------------------------------------------------------+
       | Extension Points (`provides[]` in ao-plugin.json, Spec 01)
       +-- [connector]  Agent Connectors (Coding CLIs, Personal Agents, Bridges)
       +-- [role]       Specialist Roles (Enriched `SceneSpec`: worker/reviewer/planner)
       +-- [host]       Host Bridges (Core-maintained / Tier-1 declarative templates)
       +-- [pack]       Curated Bundles & Marketplace Series (member ID lists)
       +-- [future...]  Reserved extension points (older AO warns & skips safely)
```

### 2.2 Three Orthogonal Axes + Pack (No Cartesian Explosion, Unified Role/Scene Concept)
| Axis | Answers | Transport Allowed in v2.x | Built-in vs External |
|---|---|---|---|
| **Axis A · Agent Connector** (`kind: connector`) | *Who executes the task?* | Tier 1 declarative (`declarative-acp`, `declarative-http`, `declarative-cli`) **OR** Tier 2 out-of-process `stdio-rpc` (strictly scoped to connectors / Personal Agents) | Toggleable `builtin/*` + External Marketplace |
| **Axis B · Specialist Role** (`kind: role`) | *In what professional role?* (Unified superset of `SceneSpec` — CLI keeps `--scene <role>` with `--role` alias) | **100% Tier 1 declarative** (Markdown + YAML frontmatter) | Official Built-in Role Pack + Marketplace |
| **Axis C · Host Bridge** (`kind: host`) | *Which Brain harness mounts AO?* | Core-maintained / Tier 1 declarative only in M1–M2 (no untrusted executable hooks) | Toggleable `builtin/host-*` |
| **Curated Bundle / Series** (`kind: pack`) | *One-click workflow recipe or Multi-Role Review Committee* | **100% Tier 1 declarative** (`members[]` referencing canonical plugin IDs) | Official & Community Packs / Series |

### 2.3 Core Kernel Non-Negotiable Red Lines & Honest Security Model
1. **Kernel owns policy verdicts**: Flagship protection, `quota_isolation` rules, 3-tier `trust`, outbound secret-exfiltration scan, Layer-3 `snapshot.py` diff, verify-on-exec SHA-256 tree pinning, budget/audit, and routing scores live exclusively in Core Kernel.
2. **Honest Tier-2 Security Boundary**: Tier-2 `stdio-rpc` plugins run out-of-process with **empty-env allowlist spawning** and **verify-on-exec SHA-256 checks**, NOT an OS seccomp/VM sandbox (consistent with `ROADMAP.md` Anti-Roadmap: no Docker/VM sandboxes). Security for Tier-2 relies on **code review + explicit user consent + verify-on-exec hash pinning + process/env isolation**, never fake sandbox claims.
3. **Core stays 100% vendor/Magpie-agnostic**: Main `agent-offload` repo & `.mcpb` bundle ONLY `builtin/*` plugins; `official/magpie-bridge` and all Personal Agents (`official/grok-bot`, `official/muse`, `official/gemini-app`) live as standalone packages referenced via `registry/`.
4. **Anti-Roadmap Compliance (`ROADMAP.md` Anti-Roadmap & `#107`)**:
   - **Zero 24/7 resident daemons**: Tier-2 plugins run strictly as **ephemeral per-turn child subprocesses** spawned per job turn, exiting cleanly after returning `completed` or `needs_input`.
   - **No web-chat reverse-proxy hacks in Official/Audited tiers**: Official and Community-Audited tiers admit only official APIs, official CLIs, bot tokens, or user-authorized local official MCP/browser bridges. Cookie-scraping reverse proxies are prohibited.
5. **Deterministic Precedence & No Silent Shadowing**:
   - Resolution order (highest to lowest): `explicit CLI/MCP flag` > `explicit config.json alias / role_bindings` > `SHA-256 trusted project scene (.agent-offload/scenes/)` > `user scene (~/.config/agent-offload/scenes/)` > `builtin/*`.
   - External plugins always register under scoped IDs (`official/<slug>`, `community/<owner>/<slug>`) and **never silently shadow** built-in aliases (`grok` resolves to `builtin/grok-cli`; `official/grok-bot` is invoked via `plugin:official/grok-bot` or an explicit user alias).

---

## 3. Eight Software Engineering Quality Attributes (Mechanical CI Gates)

| # | Quality Attribute | Concrete Mechanical Standard |
|---|---|---|
| 1 | **Simplicity & Conceptual Integrity** | Roles unify with `SceneSpec`; committees use `kind: pack` (no extra `pipeline` family); Tier-2 IPC restricted strictly to `connector`s; `needs_input` stays terminal with linked resume jobs. |
| 2 | **Extensibility** | `provides[]` capability vocabulary + `api_version` negotiation + `RegistrySource` abstraction + language-agnostic stdio RPC. |
| 3 | **Backward Compatibility** | Existing v1.x `config.json`, `scenes/*.md`, `agents.json`, `role_pool`, `route_groups`, `native_agents.json` keep working unmodified (explicit mapping in Spec `01` §6). |
| 4 | **Fault Isolation & Resilience** | Ephemeral child subprocesses; per-plugin circuit breaker; one broken plugin never bricks `show`, `discover`, `doctor`, or sibling plugins. |
| 5 | **Security & Zero-Trust** | Empty-env allowlist Tier-2 spawn; verify-on-exec tree SHA-256; TTY-only human approval for `needs_input(approval/auth/captcha)`; outbound exfil + inbound capsule framing; safe static AI-install prompt; CSP + no remote HTTP install in `ui.py`. |
| 6 | **Determinism & Testability** | Leaf-module DAG (`tests/test_architecture.py`), `sync_docs_ssot.py --check` dual-run determinism, `.mcpb` deterministic `ZIP_STORED`, offline Plugin Conformance Suite. |
| 7 | **Performance & Hot-Path Budget** | `pre_tool_guard.py` stays `<20ms` — **true AST static ban** (no top-level OR function-level imports of `plugin_registry`/`plugin_rpc`). |
| 8 | **Observability & Maintainability** | `runner.py <= 130,000` bytes; MCP `tools/list < 3,600` chars; `rules/AGENTS.md <= 2,200` chars; `routing_scores` slash-safe `plugin:` keys; `plugin dump` & `uninstaller.py` cleanup. |

---

## 4. Phased Evolution Roadmap (Dependency-Verified, Anti-Explosion Phasing)

- **Milestone 1 (`v2.0.0-alpha`) — Contract, Static Marketplace & Dual Frontend First**
  - Leaf `scripts/plugin_registry.py` + `ao-plugin.json` validator + `plugins-lock.json` verify-on-exec tree SHA-256 + AST hot-path ban on `pre_tool_guard.py` + CLI-first `offload.py plugin` lifecycle (`list/search/info/on/off/add/rm/dump/validate`).
  - Canonical `registry/` typed static catalog (`builtin/*` + `pack` featured series + honest `planned` roadmap previews without fake Copy-CLI buttons) + JSON Schema CI gate + reserved `ratings` slot.
  - **Public Marketplace** (`agentoffload.dev/plugins/` & `/zh/plugins/`, pure static Astro + vanilla TS/JS filtering + safe template AI-install prompt) & **Local Dashboard Plugins Tab** (`scripts/ui.py` refactored to zero inline `onclick=` + strict nonce CSP + `textContent`-safe rendering + local built-in toggles + CLI-gated install modal).
  - Full `docs/` integration via `sync_docs_ssot.py`.
- **Milestone 2 (`v2.0.0`) — Internal Decoupling & Built-in Role Pack (Pure Stdlib, Zero External Runtime Dependencies)**
  - Extract hardcoded connectors/hosts out of `backends.py`/`host_compiler.py`/`sync_docs_ssot.py` into `builtin/*` manifests via thin transport dispatcher (keeping `runner.py <= 130KB`, relaxing `mcp_server.py` backend enum within `<3,600` chars, fixing `grok` SSOT drift in both worker matrix and `OFFLOAD_BACKEND`).
  - Ship Built-in Role Pack (including `builtin/ux-ui-reviewer`) + extend `council.py` for multi-role parallel review (`--roles`, sharing 1 round counter per committee pass, hard cap `max_rounds=2`).
- **Milestone 3 (`v2.1.0`) — Tier-2 Out-of-Process RPC, Linked `resume`, `magpie-bridge` & Flagship `grok-bot`**
  - Implement linked resume flow (`offload.py resume <job_id>` spawning child job with `parent_job_id` + `remote_session_id` + TTY human-approval gate; `needs_input` stays cleanly terminal in `job_store.py`).
  - Ship leaf `scripts/plugin_rpc.py` (`platform_io` + stdlib only; empty-env allowlist; verify-on-exec SHA-256; child `Popen` inside job worker; `routing_scores.py` slash-safe `plugin:` keys) + caller-side outbound exfil check & `handoff_capsule` framing.
  - Execute Pre-M3 research spike and ship first two Tier-2 official plugins: **`official/magpie-bridge`** (local Magpie pools + tool bridge) and **#0 Flagship Personal Agent `official/grok-bot`** (end-to-end Research → Brain Article Writing benchmark) + Plugin Dev Kit (`scaffold`, `--dev`, offline Conformance Suite, `plugin doctor`).
- **Milestone 4 (`v2.2.0`) — Magpie-Inspired Standalone Wave, Personal Agent Expansion & Ratings**
  - Execute Pre-M4 research spike (Magpie standalone candidates, Muse / Gemini App / Hark feasibility, Layer-2 ratings backend).
  - Ship Wave-2 Personal Agents (`official/muse`, `official/gemini-app`, Hark evaluation — closing RFC `#16`), curated Magpie-inspired standalone plugin wave, optional multi-stage chaining, and Layer-2 Marketplace Ratings.

---

## 5. Spec Map & Engineering Workflow (`CONTRIBUTING.md`)
All 6 specs (`00`–`05`) complete the **5-Perspective Adversarial Review Loop** (≤2 rounds) before landing via PR. Only after spec sign-off do we create Milestones (`M1`–`M4`) and granular GitHub Issues (`internal`, `feature`, `p1`/`p2`), implementing every issue in an isolated Blue-Green worktree with local ReviewLoop and 4-platform CI.
