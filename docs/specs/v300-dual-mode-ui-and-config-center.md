# Spec v2 (Approved): `v3.0.0` — Local/Remote Dual-Mode Web UI & Full Configuration Center

- **Status**: Approved v2 (Hardened via 2-way heterogeneous adversarial Spec ReviewLoop: Kimi K2.7 + Carbon High)
- **Issues**: `#308` (Slice 1: Dual-Mode & Privilege Gating), `#309` (Slice 2: Config Workbench), `#310` (Slice 3: Live Doctor, Clarification Resume, Plugin Ratings & Update Snooze)
- **Target Version**: `v3.0.0` (100% backward-compatible on CLI, 3-tool MCP, and default loopback `127.0.0.1:8765` entry)
- **Zero-Dep Invariant**: 100% Python 3.10+ stdlib (`ssl`, `hmac`, `hashlib`, `secrets`, `ipaddress`, `http.server`); zero external JS/CSS/fonts; zero inline `on*=` handlers; cryptographic per-request CSP nonce; zero emojis.
- **Hard Size, Layer & Lock Gates**:
  - `scripts/runner.py` CRLF size `<= 130,000 B` (0 bytes added in v3.0.0).
  - `scripts/mcp_server.py` `TOOLS` schema `< 3,600 B` (0 bytes added in v3.0.0).
  - `scripts/pre_tool_guard.py` zero new imports (AST-verified exclusion of `ui_auth.py` and `ui_workbench.py`).
  - `scripts/ui_auth.py` and `scripts/ui_workbench.py` registered in `LEAF_MODULES` (`tests/test_architecture.py`).
  - **Global Lock Hierarchy**: `ui_daemon.lock` → `config.json.lock` → `guard_policy.json.lock` → `optimization_state.lock` → `routing_health.lock` → `routing_scores.lock` (`ui_web_key.lock` is leaf-only, never nested).

---

## 1. Slice 1 (`#308`) — Local/Remote Dual-Mode Web UI & Dynamic Privilege Gating

### 1.1 Leaf Module: `scripts/ui_auth.py`
Strict leaf (`platform_io` + stdlib only). Owns web-key persistence & hot-reload, TLS server context & cert SHA-256 pinning, IPv4/IPv6 loopback & Host/Origin validation, unspoofable `local` vs `remote` classification, stateless HMAC remote cookies + derived CSRF + 300s bootstrap tickets, `/64`-bucketed IP rate limiting, declarative `ENDPOINT_POLICY`, and recursive key+value remote path/secret redaction.

### 1.2 Listen & Transport Options (`offload.py ui` & `create_dashboard_server`)
- Default: `host="127.0.0.1"`, `port=8765`, `lan=False`, `tls_cert=None`, `tls_key=None`, `public_url=None`, `trust_proxy=False`, `allow_hosts=()`.
- **`--lan`**:
  - When `lan=False`: non-loopback `--host` raises `ValueError`.
  - When `lan=True`: defaults `host="0.0.0.0"` (and restricts bind host to `"0.0.0.0"` or `"::"` so loopback `127.0.0.1`/`::1` local control & daemon probes ALWAYS remain reachable; use `--allow-host` to restrict accepted `Host` headers). Auto-ensures a valid 256-bit `web_key`.
- **`--tls-cert <pem>` & `--tls-key <pem>`**:
  - Must be provided together; wraps socket with `ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)` (`minimum_version = ssl.TLSVersion.TLSv1_2`, `options |= ssl.OP_NO_COMPRESSION`) and computes DER SHA-256 fingerprint (`tls_cert_sha256`) for local daemon probe pinning.
- **`--public-url <url>` / `AGENT_OFFLOAD_WEB_URL`**:
  - Validated `http(s)://<host>[:port]` (no userinfo, query, fragment, or path beyond `/`). Adds host/origin to allowlist and sets `; Secure` on remote cookies when `https`.
- **`--trust-proxy`**:
  - Opt-in boolean (default `False`). Honors `X-Forwarded-Proto` and rightmost `X-Forwarded-For` ONLY when TCP peer is loopback (`(ip.ipv4_mapped or ip).is_loopback` via `ipaddress.ip_address(addr.split("%", 1)[0])`).
- **`--allow-host <host>`**:
  - Repeatable/comma-separated extra hostnames/IPs allowed in `Host`/`Origin` when `--lan` is active (alongside loopback, detected local interface IPs, and `public_url` host). Always rejects `0.0.0.0` / `[::]` in `Host` ("0.0.0.0 Day" defense) and arbitrary unknown domains (DNS rebinding defense). Allows default portless `:80` (http) and `:443` (https).

### 1.3 High-Entropy Web Key, Hot-Reload & Rotation
- Resolution:
  1. `AGENT_OFFLOAD_WEB_KEY` env var (if set): MUST match `^[A-Za-z0-9._~-]{32,256}$` with `>= 10` distinct chars; else fail-closed `ValueError("weak_web_key")`. `key_source = "env"`.
  2. `<state_root>/ui_web_key` (`0o600`, `64` hex chars = 256 bits), written atomically under `ui_web_key.lock`. `key_source = "file"`.
- Hot-reload & Rotation:
  - Server caches `(mtime_ns, st_ino, st_size, key_bytes)` via atomic reference swap so CLI `offload.py ui rotate-key` in a separate process immediately invalidates all live HMAC cookies even without restarting the daemon.
  - `POST /api/ui/rotate-key` (**Tier L1 `local_only`**) refuses with `403 env_managed_web_key` when `key_source == "env"`.

### 1.4 Unspoofable `access_context` & Tokenless Loopback Boundary
A request is `"local"` **IF AND ONLY IF ALL 4 hold**:
1. TCP peer IP passes `(ip.ipv4_mapped or ip).is_loopback`.
2. `Host` hostname is in `{"127.0.0.1", "localhost", "::1"}` and matches `bound_port` (or default port).
3. ZERO proxy forwarding headers are present (`X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Forwarded-Port`, `Forwarded`, `Via`, `CF-Connecting-IP`, `X-Real-IP`, `True-Client-IP`).
4. Request does NOT authenticate exclusively via `ao_remote_session` cookie / `Bearer` web key.

Otherwise `access_context = "remote"` (fail-closed).
- **Critical Anti-Proxy-Takeover Rule**: Tokenless loopback `GET /` (v2.12.2 convenience) is enabled **ONLY** in default pure-loopback mode (`not lan and not trust_proxy and not public_url`). Whenever `--lan`, `--trust-proxy`, or `--public-url` is active, even loopback `GET /` requires valid `?token=<ui_token>`, `offload_session`, `X-Offload-Token`, or remote auth (defeating default `nginx proxy_pass http://127.0.0.1:8765` / `ssh -L` takeover!).

### 1.5 Remote Auth, Stateless HMAC Cookies, Bootstrap Tickets & Rate Limiting
- **Stateless HMAC Session Cookie (`ao_remote_session`)**: `v1.<nonce_hex_24>.<exp_epoch>.<hmac_sha256_hex>`, strict regex + `now < exp <= now + 604860` (7-day TTL + 60s skew bound). Flags: `HttpOnly; SameSite=Strict; Path=/; Max-Age=604800` (+ `; Secure` when TLS or HTTPS proxy/`public_url`). Raw `web_key` is NEVER placed in cookies, URLs, HTML, or JS.
- **Derived Remote CSRF Token**: `HMAC-SHA256(web_key, f"csrf:v1:{nonce}:{exp}")[:32]`. Remote POST requires valid `Origin` + valid `ao_remote_session` cookie + matching `X-Offload-Token` (or headless `Authorization: Bearer <web_key>` sharing the same rate limiter).
- **Bot-Safe Mobile Bootstrap Link (`?ticket=...`)**:
  - `mobile_url` (exposed ONLY in `access_context == "local"`) carries a short-lived (`300s`) HMAC-signed bootstrap ticket (`?ticket=v1.<nonce>.<exp>.<sig>`), NEVER the permanent master `web_key`!
  - `GET /?ticket=...` NEVER redeems on `GET`/`HEAD` (chat link-preview bots cannot consume or authenticate it); it renders the nonce-CSP Login Gate which strips `?ticket=` via `history.replaceState` and redeems it via `POST /api/auth/login` (`Content-Type: application/json`, valid `Origin`).
- **Rate Limiter**: shared across ticket/login/`Bearer`; exact rightmost XFF IP when `trust_proxy=True` and peer is loopback; IPv6 bucketed by `/64`; non-evictable active lockouts + global fail cap (max `10` fails / `300s` per IP bucket → `429 rate_limited`); `POST /api/auth/{login,logout}` enforce valid `Origin` + `Content-Type: application/json`.

### 1.6 Declarative Fail-Closed `ENDPOINT_POLICY` & Remote Redaction
| Tier | Remote Behavior | Routes |
| :--- | :--- | :--- |
| `public` | Allowed (Host + Origin/JSON on auth POST) | `GET /favicon.svg`, `GET /favicon.ico`, `POST /api/auth/login`, `POST /api/auth/logout` |
| `read_safe` (R0) | Allowed (Auth + recursive remote redaction) | `GET /api/health`, `/api/overview`, `/api/optimize/plan`, `/api/optimize/history`, `/api/plugins`, `/api/jobs`, `/api/jobs/{id}`, `/api/doctor`, `/api/config/workbench` |
| `remote_safe_write` (R1) | Allowed (Auth + CSRF + payload guards) | `POST /api/feedback`, `/api/jobs/{id}/cancel`, `/api/jobs/{id}/dismiss`, `/api/jobs/dismiss-stale`, `/api/jobs/{id}/resume` (`clarification` + read-only/non-external/non-brain parent ONLY), `/api/optimize/ack`, `/api/optimize/apply` (`allow_billing_escalation=False` remotely), `/api/optimize/rollback` (`strategy` in `{"fail_closed", "keep_current"}` ONLY), `/api/routing/pin` (validated known scenes only), `/api/routing/prefs`, `/api/scores/reset`, `/api/slo/reset`, `/api/playground/run` (mechanically toolless backends only remotely), `/api/update/snooze` (when `mode != "auto"` remotely) |
| `local_only` (L1) | **HTTP 403 `remote_privilege_locked`** | `GET /api/trace`, `POST /api/ui/stop`, `/api/ui/prefs`, `/api/ui/rotate-key`, `/api/pools/update`, `/api/pools/smoke`, `/api/pools/discover`, `/api/backends/config`, `/api/policy/update`, `/api/policy/clear`, `/api/guardrails/config`, `/api/reset/{breaker\|rounds\|budget}`, `/api/scores/unblock`, `/api/plugins/toggle`, `/api/plugins/preset`, `/api/update/prefs`, `/api/optimize/policy`, `/api/optimize/tombstone/clear`, `/api/optimize/rollback` (`strategy="force"`), `/api/update/snooze` (when `mode == "auto"`) |
| `cli_only` (C0) | **HTTP 403 `cli_only_mutation` ALWAYS** | `POST /api/plugins/{install,add,rm,remove,update}`, `POST /api/backends/config` (`backend="custom"`), `POST /api/jobs/{id}/resume` (`approval`/`auth_login`/`captcha` → `human_approval_cli_only`) |

- **Recursive Remote Redaction (`redact_remote_payload`)**: redacts BOTH dict keys AND string values across native + POSIX-slash `{home, home.resolve()}` (case-insensitive on Windows) + `api_client.redact_secrets()`, hides `snippets` and `remote_access.mobile_url = None` when remote.
- **Daemon Lifecycle**: `ui_daemon.json` (`0o600`) persists `scheme`, `lan`, `tls`, `tls_cert_sha256`, `public_url`, `trust_proxy`, `allow_hosts`, `proc_start`. Local probe/stop ALWAYS connects to `127.0.0.1` (or `::1`) using `HTTPSConnection` pinned to `tls_cert_sha256` when TLS is enabled, restarts daemon cleanly on listen-flag mismatch, forwards all flags to `--daemon-child`, and verifies `platform_io.read_proc_identity(pid)` before `os.kill`. `update_ui_prefs` passes `private=True` (`0o600`).

---

## 2. Slice 2 (`#309`) — Full Configuration Workbench (`scripts/ui_workbench.py`)

Strict leaf module `scripts/ui_workbench.py` (`LEAF_MODULES`).

1. **`GET /api/config/workbench` (R0)**: sanitized `backends_config` (`api` with `api_key_env_set: bool`; `acp` via `acp_client.load_acp_registry()` reading `backends.acp.{agent,worker_model,fast_model}`; `custom` read-only with `cli_only_edit: true`; `ro_guard_tiers`), `guard_policy` (`default` + `workspaces`), and `guardrails_config` (`stall_guard`, `fallback` cooldowns, `budget` caps + env overrides).
2. **`POST /api/backends/config` (L1)**:
   - `custom` → `403 cli_only_mutation`.
   - `api`: rejects raw `api_key` (`400 raw_api_key_forbidden`); validates `provider`, `base_url` (`api_client._validate_base_url`), `api_key_env` (`^[A-Z_][A-Z0-9_]{0,63}$` or empty for `ollama`), `worker_model`/`fast_model` (`not backends.is_forbidden_model(m, forbidden)[0]`), `billing`.
   - `acp`: updates `backends.acp.{agent, worker_model, fast_model}` (matching `acp_client.py:216` & `backends.py:791`), validating `agent` in `acp_client.load_acp_registry()` and models against `is_forbidden_model`.
   - Persists atomically under `config.json.lock` with microsecond `.bak` backup (`0o600`).
3. **6-Tier RO Guard Matrix Badges**: `ui_snapshot.py` attaches `ro_guard_tier` from `backends.READ_ONLY_GUARD_TIERS` to every backend row; UI renders localized pills with `?` tooltips.
4. **Read-Only Playground / A-B Smoke Compare (`POST /api/playground/run`, R1)**:
   - `1..2` bound cheap targets, prompt `1..1000` chars; `backends.is_forbidden_model` checked; `custom` always blocked.
   - **Remote Toolless Invariant**: in `"remote"` context, ONLY mechanically toolless backends (`api`, `pi` with `--no-tools`, `grok` with `--tools ""`) are permitted (`403 remote_privilege_locked` for tool-capable CLIs like `opencode`/`codex`/`claude`/`kimi`/`gemini`/`acp`).
   - Orchestrated in `scripts/ui.py` with `threading.Semaphore(2)` (`429 playground_busy`), pre-flight `budget.check_budget()`, and `ThreadPoolExecutor(max_workers=2)` invoking `runner.run_offload(prompt=prompt, scene="fast", cwd=empty_temp_dir, backend=bname, model=model, thinking="off", allow_brain=False, allow_default_model=False, max_chars=2000, timeout=20, web=False, allow_external=False, _route_group_def=gdef)`.
5. **Multi-Workspace `guard_policy` Editor (`POST /api/policy/update`, `/api/policy/clear` — L1)**:
   - Hardens `guard_policy.py` with `guard_policy.json.lock` around `set_workspace_policy` / `clear_workspace_policy` and `secrets.token_hex(4)` in `save_guard_policy` `.tmp` filename.
   - Validates `profile` (`VALID_PROFILES`), `dispatch_mode` (`VALID_DISPATCH_MODES`), `allow_frontier_subagent`, `exempt_read_globs` / `exempt_edit_globs`, and existing directory path for workspaces.
6. **Runtime Guardrails Editor (`POST /api/guardrails/config` — L1)**:
   - Atomic `config.json.lock` + `.bak` backup for `stall_guard`, `fallback` cooldowns, and `budget` caps.

---

## 3. Slice 3 (`#310`) — Live Doctor, Clarification Resume, Plugin Ratings & Update Snooze

1. **Live Doctor Panel (`GET /api/doctor`, R0)**: `doctor.run_doctor(cwd=cwd, mcp_self_test=False, timeout=4.0)` (10s cache; `?force=1` rate-limited 1/2s; remote path/secret redaction via `redact_remote_payload`; rendered with SVG icons, zero emojis).
2. **`clarification` In-UI Resume (`POST /api/jobs/{id}/resume`, R1)**:
   - Inspects `job_result(job_id)`: checks `status == "needs_input"`, not dismissed, not resumed, and `input_request.kind == "clarification"`.
   - `approval` / `auth_login` / `captcha` → `403 human_approval_cli_only` ALWAYS.
   - In `"remote"` context, additionally requires parent job scene `access == "read"`, `trust != "external"`, `not allow_external`, and `not allow_brain` (else `403 remote_privilege_locked`).
   - Calls `jobs.resume_job(job_id, user_input=user_input, caller="ui", is_tty=False)`.
3. **Plugin Billing/Trust Filters & Layer-2 Ratings**: merges local `registry/dist/index.json` `ratings` (`average`, `count`, verified `https://github.com/...` `ratings_ref`), adds Billing + Trust filter chips and SVG `#ico-star` rating badge/link.
4. **Update Snooze (`POST /api/update/snooze`, R1 when `mode != "auto"`, L1 when `mode == "auto"`)**: calls `update_check.update_config_prefs(snooze_version=..., clear_snooze=...)` only; adds `[Snooze]` / `[Unsnooze]` controls.

---

## 4. Verification & Acceptance Gates
- Dedicated unit & security tests: `tests/test_ui_dual_mode.py`, `tests/test_ui_workbench.py`, `tests/test_ui_diagnostics_workflows.py`.
- Architecture & static gates: `test_architecture.py` (`runner.py <= 130KB` CRLF, leaf boundaries, `pre_tool_guard.py` zero UI imports), `test_mcp_v16.py` (`TOOLS < 3,600B`), `test_ui.py` (CSP nonce, zero inline `on*=`, zero emoji, 100% EN/ZH i18n parity).
- 4-platform CI green + real browser E2E verification (`1440px` desktop & `390px` mobile, Dark/Light, EN/ZH, Local vs Remote Guarded).
