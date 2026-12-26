# Spec 01: Plugin Protocol, Runtime Isolation & Personal Agent Contract (Normative Schema SSOT)

- **Status**: Rev 2 (Converged After Blind Coverage Audit + 5-Perspective Adversarial Review Loop)
- **Depends On**: `00-overview-and-roadmap.md`
- **Authority**: **Sole normative SSOT** for `ao-plugin.json`, `plugins-lock.json`, Tier-1/Tier-2 transports, JSON-RPC 2.0 wire frames, `needs_input` linked resume, and security boundaries.

---

## 1. Unified Plugin Manifest (`ao-plugin.json`)

Every plugin — built-in or external — provides `ao-plugin.json` at its package root:

```json
{
  "schema_version": 1,
  "api_version": "2.0",
  "id": "official/grok-bot",
  "version": "0.1.0",
  "license": "MIT",
  "kind": "connector",
  "subtype": "personal-agent",
  "name": { "en": "Grok Bot Deep Research", "zh": "Grok Bot 深度调研" },
  "summary": {
    "en": "Dispatch async deep research to your Grok Bot quota and return a structured handoff capsule.",
    "zh": "调用你的 Grok Bot 额度执行异步深度调研，并将结构化研究胶囊直接回流给 Brain。"
  },
  "provides": ["connector.personal_agent"],
  "capabilities": [
    "async_jobs",
    "needs_input_resume",
    "multi_turn_session",
    "attachments",
    "quota_hint",
    "web_research"
  ],
  "compatibility": {
    "min_ao_version": "2.1.0",
    "max_ao_version": null,
    "os": ["macos", "linux", "windows"],
    "runtimes": [{ "name": "node", "min_version": "20.0.0" }]
  },
  "recommends": ["builtin/researcher"],
  "conflicts": [],
  "trust_tier": "external",
  "billing_hint": "subscription",
  "trust": {
    "integration_mode": "official-cli",
    "quota_isolation": "independent_consumer",
    "writes_workspace": false,
    "permissions": {
      "network": ["remote_agent"],
      "env": ["HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"],
      "filesystem": ["plugin_data_dir_only"]
    }
  },
  "transport": {
    "type": "stdio-rpc",
    "protocol_version": "2.0",
    "command": ["node", "dist/server.mjs"]
  },
  "links": {
    "homepage": "https://github.com/JazzuLu/ao-plugin-grok-bot",
    "docs": "https://agentoffload.dev/plugins/official-grok-bot/"
  }
}
```

### 1.1 Closed Field Vocabularies & Unified Field Names (No Drift Across Specs)
- **`id` Grammar**: Strict segment regex `^[a-z0-9][a-z0-9-]{0,39}$` (no `~`, `..`, spaces, or uppercase):
  - `builtin/<slug>` | `official/<slug>` | `community/<owner>/<slug>` | `local/<slug>`.
- **Canonical URL Slug**: Replace `/` with `-` (e.g., `official/grok-bot` → `/plugins/official-grok-bot/`).
- **Canonical Sanitized Storage / Score ID**: Replace `/` with `~` (e.g., `official~grok-bot`, `community~alice~grok-bot`). Because `~` is banned from segments, this mapping is **bijective (zero collisions, zero path traversal)**.
- **`kind`** (closed in v2.0): `"connector"` | `"role"` | `"host"` | `"pack"`.
- **`trust_tier`** (single unified key across Manifest, Role frontmatter, and Registry): `"read"` | `"scoped-write"` | `"external"`.
- **`billing_hint`** (single unified key): `"free-quota"` | `"subscription"` | `"api"` | `"local-free"`.
- **`provides[]` vs `capabilities[]` Join Rule**:
  - `provides[]` names the **extension point handler** required in Core Kernel (closed v2.0 set: `connector.cli`, `connector.acp`, `connector.http`, `connector.personal_agent`, `connector.gateway_bridge`, `role.declarative`, `host.declarative`, `pack.bundle`). If an older Kernel sees an unknown `provides[]` entry, it warns in `doctor`/`show` and skips that plugin safely without crashing.
  - `capabilities[]` is the **matching vocabulary** joined against Role frontmatter `connector_affinity.capabilities` (e.g., `code_read`, `code_write`, `web_research`, `async_jobs`, `needs_input_resume`, `multi_turn_session`, `attachments`, `quota_hint`).
- **Bilingual Fallback Rule**: `name.en` and `summary.en` are required. `zh` is required for `builtin/*` and `official/*`, encouraged for `community/*`. When rendering `zh` and `zh` is absent, UI falls back cleanly to `en` with a subtle `[EN]` tag.

### 1.2 Deterministic Precedence (Fixed)
Resolution from highest to lowest:
1. Explicit CLI/MCP override (`--backend`, `--scene` / `--role`).
2. Explicit user `config.json` `aliases` / `role_bindings`.
3. SHA-256 trusted project scene (`.agent-offload/scenes/`).
4. User scene (`~/.config/agent-offload/scenes/`).
5. `builtin/*` defaults (e.g. bare `grok` → `builtin/grok-cli`, never silently shadowed by `official/grok-bot`).

---

## 2. Transport Variants (Tier 1 Declarative vs Tier 2 Out-of-Process RPC)

### 2.1 Tier 1 — Declarative Transports (Zero Code Execution)
All `role`, `pack`, `host` (M1–M2), and standard ACP/HTTP/CLI `connector`s use pure declarative `transport` objects:
- `{"type": "declarative-role", "entry": "role.md"}` — Markdown + YAML frontmatter (`SceneSpec` superset).
- `{"type": "declarative-pack", "members": ["builtin/architect", "builtin/ux-ui-reviewer"], "featured_series": true}` — Bundle / Marketplace Series / Review Committee.
- `{"type": "declarative-cli", "adapter": "builtin:pi|opencode|kimi|grok-cli|codex|claude-cli|gemini-cli"}` — Dispatches via core stdlib CLI adapters (fixes `connector.cli` transport parity for built-in CLIs).
- `{"type": "declarative-acp", "command": ["opencode", "acp"], "model_control": "acp_set_model", "read_back_support": "config_option"}` — Compiles directly into existing `acp_client.AcpAgentSpec` (`agents.json` schema).
- `{"type": "declarative-http", "provider": "openai|anthropic|gemini|ollama", "base_url_env": "...", "api_key_env": "..."}` — Dispatches via existing `api_client.py`.
- `{"type": "declarative-host", "host_id": "cursor", "hooks_template": "hooks.json"}` — Core-maintained host templates.

### 2.2 Tier 2 — Out-of-Process Subprocess (`stdio-rpc`, Connectors Only)
- **Scope**: Strictly restricted to `kind: "connector"` (Personal Agents & dynamic gateway bridges like `official/magpie-bridge`). In-process Python `importlib` loading of external plugins is **permanently banned**.
- **Module Boundaries (`tests/test_architecture.py`)**:
  - `scripts/plugin_registry.py` (added to `LEAF_MODULES`: stdlib + `platform_io` only).
  - `scripts/plugin_rpc.py` (added to `LEAF_MODULES`: stdlib + `platform_io` only; **zero `handoff.py` import** — caller in `runner.py` / `jobs.py` owns outbound exfil scanning and `handoff_capsule` wrapping!).
  - `scripts/runner.py` (`<= 130,000` bytes) adds only a thin transport dispatcher; zero inline plugin logic.
  - `pre_tool_guard.py` gets a **true AST static CI ban** forbidding both top-level and function-level imports of `plugin_registry` or `plugin_rpc` (guaranteeing `<20ms` hot path).
- **Ephemeral Child Process Lifecycle (Zero-Daemon & POSIX Detach Safe)**:
  - Tier-2 plugins NEVER run as 24/7 resident daemons (`ROADMAP.md` Anti-Roadmap).
  - Because `platform_io.spawn_detached_worker()` redirects stdio fds `0/1/2` to `/dev/null`, the detached `_job-worker` process spawns the Tier-2 plugin as a **dedicated child `Popen(..., stdin=PIPE, stdout=PIPE, stderr=PIPE, **platform_io.subprocess_group_kwargs())`** and pumps stdout/stderr via `platform_io.PipeStreamPump` (Windows/macOS/Linux parity).
  - On turn completion or `needs_input`, the child exits cleanly.

---

## 3. Normative Tier-2 Stdio JSON-RPC 2.0 Wire Protocol

### 3.1 Framing, Completion Rule & Limits
- **Wire format**: UTF-8 newline-delimited JSON-RPC 2.0 on `stdout` ONLY (`stderr` routed strictly to job trace log). Any non-JSON stdout byte before handshake aborts fail-closed (`[PLUGIN_PROTOCOL_ERROR]`).
- **Frame & Time Limits**: Max line `4 MiB`; handshake timeout `<= 3s`; idle timeout (reset on valid `plugin/progress` heartbeats) + total wall-clock timeout enforced by Kernel; cancellation grants `1.5s` grace before `platform_io.terminate_process_tree()`.
- **Explicit Turn Completion Rule**: A `plugin/dispatch` (or `plugin/resume`) call completes **strictly when the matching JSON-RPC response frame (`id` equals request `id`) arrives with either `result` or `error`**. No `plugin/progress` notifications may follow the response. After receiving the response, Kernel closes stdin and expects process exit `0` within `1s`.
- **Per-Plugin Circuit Breaker**: 3 consecutive handshake/protocol crashes place that plugin in local cooldown so it never stalls `show`, `discover`, or sibling plugins.

### 3.2 Request / Response Schemas (5 Methods)
1. **`plugin/handshake`**
   - Request params: `{"ao_version": "2.1.0", "protocol_version": "2.0"}`
   - Result: `{"protocol_version": "2.0", "plugin_version": "0.1.0", "capabilities": [...], "auth_status": "authenticated|needs_login|expired|not_applicable", "doctor": {"ok": true, "hints": []}, "quota_hint": {"plan": "free-monthly", "remaining": 14, "reset_at": "..."} | null}`
2. **`plugin/discover`**
   - Request params: `{}`
   - Result: `{"targets": [{"id": "deep-research", "label": "...", "billing_hint": "subscription", "quota_isolation": "independent_consumer", "resolved_model_observable": false}]}`
3. **`plugin/dispatch`**
   - Request params: `{"run_id": "...", "target": "deep-research", "role_id": "builtin/researcher", "prompt": "...", "trust_tier": "external", "cwd": "...", "attachments": [{"path": "/abs/validated/file", "mime": "text/markdown", "bytes": 1234}], "remote_session_id": null, "timeout_s": 180}`
   - Result (completed): `{"status": "completed", "brief_markdown": "...", "citations": [{"title": "...", "url": "https://..."}], "artifacts": [{"rel_path": "report.md", "mime": "text/markdown", "summary": "..."}], "remote_session_id": "opaque-id", "usage": {"billing_mode": "subscription", "tokens_in": null, "tokens_out": null, "estimated_usd": null, "served_model": null, "resolved_model_observable": false}, "quota_hint": {...} | null}` *(Note: `billing_hint` is the manifest/discovery classification; `usage.billing_mode` is the runtime `audit.jsonl` accounting enum `"free" | "subscription" | "api"`.)*
   - Result (paused for input): `{"status": "needs_input", "input_request": {"kind": "clarification|auth_login|captcha|approval", "prompt": "...", "choices": ["..."], "action_url": "https://...", "expires_at": "ISO8601"}, "remote_session_id": "opaque-id", "checkpoint_token": "single-use-opaque-token"}`
4. **`plugin/resume`**
   - Request params: `{"run_id": "...", "remote_session_id": "...", "checkpoint_token": "...", "user_input": "...", "confirmed": true, "timeout_s": 180}`
   - Result: Identical to `plugin/dispatch` (`completed` or another `needs_input`).
5. **`plugin/cancel`**
   - Request params: `{"run_id": "..."}`
   - Result: `{"cancelled": true, "partial_markdown": "..."}`

### 3.3 Canonical Error Envelope & Typed Error Taxonomy
All protocol failures return standard JSON-RPC `error: {"code": -32001..-32099, "message": "...", "data": {"ao_code": "<TYPED_CODE>", "retry_after_sec": null, "reset_at": null, "action_url": null}}`:
- `AUTH_EXPIRED` / `CAPTCHA_REQUIRED` (`-32010` / `-32011`): Mapped cleanly to `status: "needs_input"` (neutral on Beta reliability score).
- `QUOTA_EXHAUSTED` / `RATE_LIMITED` (`-32020` / `-32021`): Triggers Class-A availability cooldown only (no Beta reliability penalty).
- `NETWORK_PROXY_ERROR` (`-32030`): Class-A availability error with proxy hint.
- `SESSION_EXPIRED` (`-32040`): Clean failure advising fresh dispatch without `--resume`.
- `PROTOCOL_ERROR` / `CRASH` (`-32099`): Penalizes reliability score and increments circuit breaker.

**Notifications (Plugin → Kernel)**:
- `plugin/progress`: `{"run_id": "...", "phase": "...", "percent": 0..100, "message": "...", "partial_text": "..."}` (treated strictly as untrusted display/log data, never concatenated raw into Brain instructions).

---

## 4. Linked Resume Flow (Zero Breakage to `job_store.py` & MCP Annotations)

- **`needs_input` STAYS in `TERMINAL_STATES`** (`scripts/job_store.py`):
  - Existing `self_heal` (dead active PID → `interrupted`), `job_result`, `cancel_job`, `execute_job`, and MCP `offload_job` (`idempotentHint: True`) remain **100% invariant and unbroken**!
  - When a turn finishes with `status: "needs_input"`, `<job_id>.json` records `input_request`, `remote_session_id`, and single-use `checkpoint_token` (bound to `job_id`).
- **Linked Child Resume (`offload.py resume <job_id> [--input "<text>" | --confirmed]`)**:
  - Creates a **new linked job** (`parent_job_id = <job_id>`, copying `remote_session_id` + consuming `checkpoint_token` once, writing `resumed_by = <new_job_id>` onto parent).
  - **Anti-Self-Approval Gate**: When `input_request.kind in ("approval", "auth_login", "captcha")`, resume **MUST be executed by a human in a TTY CLI** — MCP callers are hard-rejected (`[HUMAN_APPROVAL_REQUIRED]`) so a prompt-injected Brain can NEVER self-approve external auth/actions! Only `kind == "clarification"` may be resumed programmatically via `offload` (`resume_from_job` param, keeping `offload_job` `idempotentHint: True` and `tools/list < 3,600` chars).

---

## 5. Security, Verify-on-Exec & Honest Boundaries

1. **Full-Tree SHA-256 Lockfile + Verify-on-Exec (`~/.config/agent-offload/plugins-lock.json`)**:
   - Transactional install: stage in temp dir → validate manifest + symlink/hardlink containment (reject symlinks escaping plugin root and hardlinks `st_nlink > 1` on POSIX) → compute canonical `tree_sha256` → atomic swap (`platform_io.atomic_replace`).
   - **Verify-on-Exec**: Before EVERY Tier-2 spawn, Kernel re-verifies `tree_sha256` against `plugins-lock.json` and resolves `transport.command[0]` against either the verified plugin root or an explicit approved runtime executable path. Any post-install modification aborts fail-closed (`[UNTRUSTED_PLUGIN_MODIFIED]`).
   - **Privilege Escalation Re-Consent**: Updates expanding `trust_tier`, `permissions`, or `Tier 1 → Tier 2` block until explicit TTY confirmation.
   - **OS Permissions Note**: `0o600`/`0o700` are enforced on POSIX; on Windows (`nt`), `ensure_private_dir` is best-effort and relies on OS user-profile ACLs.
2. **Empty-Env Allowlist Spawning (`env={}`)**:
   - Kernel starts with an **empty environment dict `{}`** (NEVER `os.environ.copy()` minus a blacklist, eliminating `SSH_AUTH_SOCK`/`NODE_OPTIONS`/`LD_PRELOAD` leaks!).
   - Copies ONLY minimal OS runtime vars (`SystemRoot`/`PATHEXT` on Windows, safe `PATH`, `LANG`), `AO_PLUGIN_DATA_DIR`, and keys explicitly listed in `trust.permissions.env` AND approved by the user (warning if proxy URLs embed credentials).
3. **Bidirectional Personal Agent Defense**:
   - **Inbound**: Caller wraps `brief_markdown`, `needs_input.prompt`, and `partial_text` via `scripts/handoff.py` nonce-framed untrusted-data tags. Returned `artifacts[].rel_path` are validated strictly inside `STATE_DIR/jobs/<job_id>/artifacts/` (no `..` or absolute paths) and surfaced to Brain by file path only.
   - **Outbound**: Before dispatching local context/attachments to any `trust_tier == "external"` plugin, caller enforces `--allow-external` consent + path containment + expanded secret denylist (`.env`, `.env.*`, `.envrc`, `*.pem`, `*.key`, `*.p12`, `~/.ssh`, `~/.aws`, `id_rsa*`, keychain exports, plus regex secret patterns).
4. **Honest Quota Isolation & Flagship Policy**:
   - `independent_consumer` (e.g., Muse free tier, Grok Bot personal sub): Allowed ONLY via explicit user binding (`--backend plugin:...` or `role_bindings`), never auto-picked into shared coding pools.
   - `shared_gateway` (e.g., `official/magpie-bridge`): Because `served_model` is self-reported by plugins, `shared_gateway` plugins default to `resolved_model_observable: false` unless verified, obeying `guard_policy.py` (`allow_flagship_route_group`) and triggering `[COUNCIL_FAMILY_UNVERIFIED]` in `scripts/council.py`.
5. **Credential Hygiene & Uninstall**:
   - Credentials live strictly in `AO_PLUGIN_DATA_DIR` (`STATE_DIR/plugin-data/<encoded_id>/`, e.g. `official~grok-bot` or `community~alice~grok-bot` per §1.1) or OS Keychain — never in `config.json`, `audit.jsonl`, `handoff_capsule`, or git.
   - `offload.py plugin rm <id>` removes code + lockfile + warns/prunes dangling `role_pool`/`role_bindings`; preserves `plugin-data` unless `--purge-data` is passed; integrated with `scripts/uninstaller.py --purge`.

---

## 6. Routing Scores & Legacy v1.x Migration Mapping

- **Slash-Safe Routing Score Keys**: `scripts/routing_scores.py:make_target_key()` adds `plugin:<encoded_id>/<target>` (using `~`-encoded IDs, e.g. `plugin:official~grok-bot/deep-research` or `plugin:community~alice~foo/default`) so `_target_key_backend()` parses the exact plugin without collapsing `official/*` or `community/*` namespaces.
- **Exact Legacy v1.x Compatibility Map**:
  - `config.json` `backends.<name>` / `role_pool` / `route_groups`: Automatically resolve to `builtin/<name>` connectors (`grok` → `builtin/grok-cli`, `claude` → `builtin/claude-cli`, `gemini` → `builtin/gemini-cli`).
  - `agents.json` + `config.backends.acp.agents`: Loaded unchanged by `builtin/acp`.
  - `native_agents.json` + `hooks/*.json`: Unchanged host-compiler SHA-256 pins managed by `builtin/host-*`.
  - `scenes/*.md` + `~/.config/agent-offload/scenes/*.md` + trusted `.agent-offload/scenes/*.md`: Loaded seamlessly under existing scene slugs with zero forced renaming.
