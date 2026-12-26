# Spec 02: Specialist Roles, Built-in Role Pack & Multi-Role Review Loop

- **Status**: Rev 2 (Converged After Blind Coverage Audit + 5-Perspective Adversarial Review Loop)
- **Depends On**: `00-overview-and-roadmap.md`, `01-plugin-protocol-and-isolation.md` (Normative Schema SSOT)

---

## 1. Conceptual Unification: Specialist Roles = Enriched `SceneSpec`

To keep concepts lean and avoid forcing users to juggle separate `scene` vs `role` registries, **every `kind: "role"` plugin is a backward-compatible superset of `SceneSpec` (`scenes/*.md`)**:
- CLI & MCP keep `--scene <role>` (with `--role` accepted as a CLI alias).
- Existing user scenes (`~/.config/agent-offload/scenes/*.md`) and SHA-256-pinned project scenes (`.agent-offload/scenes/*.md`) continue loading directly under their existing slugs according to the unified precedence order in Spec `01` §1.2 (no duplicate shadow registry).
- All Role plugins are **100% Tier-1 declarative** (`transport.type = "declarative-role"`). Zero executable code runs inside a Role plugin.

---

## 2. Role Taxonomy (3 Clean Functional Families; Committees Are `kind: "pack"`)

Per Architect YAGNI convergence, Role plugins use **exactly 3 clean `role_family` values** — multi-role review committees are plain `kind: "pack"` bundles referencing Role IDs (zero overlapping `review-committee` / `pipeline` subtypes):

| `role_family` | Primary Responsibility | Default `trust_tier` | Hard Guardrails |
|---|---|---|---|
| **`worker`** | Codebase exploration, external deep research, scoped edits, fast pure-text extraction | `read`, `scoped-write`, or `external` | `snapshot.py` RO/scope verification; outbound exfil check on `external` |
| **`reviewer`** | Specialized adversarial audit (Architecture, Code, Plan, UX/UI, Security, Docs) | `read` (hard-enforced) | `max_rounds=2` hard counter; de-empowered `HIGH`/`MEDIUM`/`LOW` verdict |
| **`planner`** | Independent blind architecture/plan design (never fed Brain's draft when blind) | `read` | Blind isolation; option matrix + risks |

---

## 3. Official Built-in Role Pack (Toggleable, 1:1 Legacy Scene Continuity)

Bundled inside `agent-offload` under `builtin/*`, enabled via the `essentials` preset, and individually toggleable via `offload.py plugin on|off builtin/<role>`:

| Plugin ID | `role_family` | Legacy Scene Slug | Distinct Failure Mode / Job Owned |
|---|---|---|---|
| `builtin/researcher` | `worker` | `research` | Read-only codebase/log exploration (`>2` files / `>200` lines) + external deep research when bound to a Personal Agent connector |
| `builtin/builder` | `worker` | `exec` | Scoped multi-file edits + targeted tests (`declared_scope` enforced) |
| `builtin/fast-worker` | `worker` | `fast` | Tool-less `<1s` pure extraction, summaries, formatting cleanup (never voice/titles) |
| `builtin/architect` | `planner` | `independent-plan` | Blind architecture design & systems-level spec review (`review_compatible: true`) |
| `builtin/code-reviewer` | `reviewer` | `review-diff` | De-empowered adversarial diff audit (`HIGH`/`MEDIUM`/`LOW`, Round-2 verification) |
| `builtin/plan-checker` | `reviewer` | `check-plan` | Fact-checking Brain's finished plan against real repo files before coding |
| **`builtin/ux-ui-reviewer`** *(New)* | `reviewer` | `ux-ui-review` | Dedicated **UX & UI Product Critic**: user journeys, discoverability, card density, EN/ZH parity, empty/error states, accessibility |
| `builtin/fact-checker` | `worker` | `fact-check` | External web/source verification table (`trust_tier: external`, requires `--web` / `--allow-external`) |

*(Note: Keeping `builtin/code-reviewer` (`review-diff`) and `builtin/plan-checker` (`check-plan`) distinct preserves strict 1:1 continuity with all 7 existing scenes plus adds `builtin/ux-ui-reviewer` = 8 built-in roles.)*

### Built-in Presets (Magpie-Inspired)
- `essentials` (default): All 8 built-in roles above.
- `minimal`: `builtin/researcher`, `builtin/builder`, `builtin/code-reviewer`.
- `all`: `essentials` + all installed official role packs.

---

## 4. Orthogonal Routing: `Role × Agent Connector`

Role frontmatter uses the exact unified vocabulary from Spec `01` §1.1 (`trust_tier` and `capabilities[]`):

```yaml
---
id: builtin/ux-ui-reviewer
role_family: reviewer
trust_tier: read
max_rounds: 2
requires_tools: true
review_compatible: true
preferred_role_pool: review_pool
connector_affinity:
  required_capabilities: [code_read]
  optional_capabilities: [long_context]
output_contract: severity_findings_v1
---
```

### Two-Step Resolution (Name Resolution + Connector Dispatch)
1. **Role/Alias Name Resolution** (strictly follows Spec `01` §1.2): `CLI/MCP flag` > `config.json aliases / role_bindings` > `trusted project scene (.agent-offload/scenes/)` > `user scene (~/.config/agent-offload/scenes/)` > `builtin/*`.
2. **Connector Dispatch Selection** (once the Role is resolved):
   1. Explicit CLI/MCP connector override (`--backend plugin:official/grok-bot` or `--backend pi`).
   2. User `config.json` `role_bindings[<role_id>]`.
   3. Existing `role_pool` (`worker` / `fast` / `review_pool`) ranked by `routing_scores.py` posterior per **`(target_key, role_id)`**.
   4. Outage-only Class-A fallback (never escalating to flagship API models; never auto-picking `quota_isolation: "independent_consumer"` Personal Agents unless explicitly bound).

---

## 5. Multi-Role Adversarial Review Loop (M2 Extension of `council.py`)

### 5.1 Live Dogfooding Lesson & Shared Committee Round Counter
During the blind review of these very specs, running 5 parallel `check-plan` workers on the same repo hit `rounds.json`'s single-slot `max_rounds=2` limit immediately.
**Normative Fix in M2 (`scripts/council.py`)**:
- Extend `council.py` with `--roles <role1,role2,...>` (or `--pack <committee-pack-id>`).
- **One Round Counter Per Committee Pass**: All parallel roles dispatched inside a single Round-1 committee pass share **1 round increment** in `rounds.json` (not `N` increments), keeping `max_rounds=2` strictly enforced at the loop level while supporting 2–5 parallel blind angles!
- **Heterogeneous Execution**: Prefers cross-family connectors from `review_pool` so blind reviewers do not share identical model biases.

### 5.2 Adversarial & YAGNI Discipline
1. **Non-Overlapping Failure Modes**: Every role in a committee owns a distinct failure domain; redundant roles are rejected.
2. **Blind Parallel Round 1**: Reviewers evaluate the target blind to each other AND must include an explicit **YAGNI / Anti-Overengineering check** (challenging premature complexity, not blindly piling on features).
3. **Brain Adjudication**: Brain verifies citations, accepts real `HIGH`/`MEDIUM` findings, and explicitly rejects scope creep with written rationale.
4. **Targeted Round 2 (Hard Cap `max_rounds = 2`)**: Re-verifies only changed sections / open `HIGH` items; remaining deadlocks emit `[MAX_ROUNDS_EXCEEDED]` for human decision.

### 5.3 Curated Role Series & Future Deferred Chaining
- **M2 Built-in Committee Pack** (`builtin/pack-spec-review`): Composes `builtin/architect`, `builtin/plan-checker`, `builtin/code-reviewer`, and `builtin/ux-ui-reviewer`.
- **M4 Community/Official Extended Roles**: Specialized marketplace roles (`official/role-python-core`, `official/role-security-yagni`, `official/role-dx-advocate`, `official/role-deep-research-desk`) ship as installable Tier-1 Markdown packs in M4 (see Spec `05`).
- **Autonomous multi-stage pipeline chaining** (auto-handoff across stages without Brain adjudication) is explicitly **deferred to M4+** so Brain remains the sole orchestrator in `v2.0`–`v2.1`.
