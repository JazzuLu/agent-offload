# Spec v2 (Approved): `v3.2.0` — Bidirectional Remote CLI Peer Offload (`#317`) & Ecosystem Polish (`#318`)

- **Status**: Approved v2 (Hardened via Carbon High adversarial security & architecture review)
- **Issues**: `#317` (Slice 1: Peer Offload), `#318` (Slice 2: Ecosystem Polish)
- **Zero-Dep & Hard Gate Invariants**:
  - 100% Python 3.10+ stdlib; 0 bytes added to `mcp_server.TOOLS` (`< 3,600 B`); `scripts/runner.py` CRLF `<= 130,000 B` (extract shared `api`/`remote` result assembly or compact delegation so CRLF shrinks); `scripts/pre_tool_guard.py` zero new imports (AST-banned from `peer_offload.py` and `ui_polish.py`).
  - Strict leaf modules (`LEAF_MODULES` in `tests/test_architecture.py`): `scripts/peer_offload.py` (imports only stdlib + `api_client`, `backends`, `catalog`, `platform_io`, `ui_auth`; server receives injected `run_offload_fn` from `offload.py`, never imports `runner`/`jobs`/`ui`/`offload`) and `scripts/ui_polish.py` (stdlib + `audit`, `backends`, `budget`, `guard_policy`, `host_compiler`, `job_store`, `platform_io`, `routing_attribution`, `routing_optimizer`, `ui_auth`, `ui_control`).
  - `KNOWN_BACKENDS` and `registry/plugins/builtin/*.json` (`23` builtin plugins) remain 100% intact; `"remote"` and `"peer:<id>"` are handled as first-class non-plugin peer transport sentinels (like `"group:<id>"`).

---

## 1. Slice 1 (`#317`) — Bidirectional Remote CLI Peer Offload (`scripts/peer_offload.py`)

### 1.1 Hardened Peer Server (`offload.py serve`)
- **CLI**: `offload.py serve [--host 127.0.0.1] [--port 8766] [--lan] [--tls-cert <pem> --tls-key <pem>] [--allow-insecure-lan] [--allow-scene fast,research,review-diff] [--allow-l2-patch] [--max-daily-runs 100] [--max-rpm 12] [--peers-file <path>]`
  - Refuses non-loopback `--lan` unless `--tls-cert` + `--tls-key` are passed OR explicit `--allow-insecure-lan`.
- **Constant-Time Auth & Rate Limiting**:
  - Peers stored in `~/.config/agent-offload/peers.json` (`0o600`, or `config.json` `peers.clients`), each with `peer_id` (`^[a-z0-9][a-z0-9_-]{0,31}$`) and `token_sha256` (64-hex SHA-256 of `>=32`-char token) or `token_env`.
  - Incoming `Authorization: Bearer <token>` is ALWAYS SHA-256 hashed and compared via `secrets.compare_digest` against the peer's digest (or a dummy 64-hex digest on unknown `X-AO-Peer-Id` to eliminate timing/enumeration leaks). Protected by shared `ui_auth.AuthRateLimiter`.
- **Anti-Loop, Capability Allowlist, Flagship Block & Atomic Quota**:
  - **Anti-Loop**: rejects any request carrying `X-AO-Peer-Hop` (`400 peer_hop_loop_blocked`); client always sets `X-AO-Peer-Hop: 1`; server forces local non-remote backend (`!= "remote"`).
  - **Capability Allowlist**: default `allowed_scenes = ("fast", "research", "review-diff", "check-plan", "independent-plan")`; rejects `fact-check` (`trust=external`) and rejects `exec` unless BOTH server `--allow-l2-patch` AND peer `allow_l2_patch: true`.
  - **Env Scrubbing & Backend Sandbox**: scrubs child env to allowlist (strips `AO_PEER_*`, `AGENT_OFFLOAD_WEB_KEY`); L2 `exec` permits ONLY sandboxed/hooked local backends (`codex`, `pi`; forbids `opencode`, `kimi`, `custom`).
  - **Flagship Hard-Block**: rejects forbidden models (`403 flagship_forbidden`), forces `allow_brain=False`, `allow_default_model=False`, `web=False`, `allow_external=False`, strips flagship route groups, and returns `resolved_model` (`resolved_model_observable=False` if unverified) so client-side `[FLAGSHIP_LEAK_DETECTED]` fires fail-closed.
  - **Atomic Pre-Flight Quota**: reserves `(daily_runs, rpm)` in `<state_dir>/peer_quota.json` (`0o600`) under `platform_io.file_lock(peer_quota.json.lock)` *before* invoking `run_offload_fn` → `429 peer_quota_exceeded`.
- **L1 Stateless & L2 Patch Execution**:
  - Materializes validated relative UTF-8 `context_files` (`<= 24` files, `<= 256 KiB` total, rejecting `..`, absolute paths, symlinks, `.git/`, and `api_client.is_sensitive_path`) into ephemeral `tmp_dir`, executes under `threading.Semaphore(4)`, wipes `tmp_dir` in `finally`.
  - L2 `patch_diff` computes `git diff --no-ext-diff` (`<= 128 KiB`) and **strictly rejects** `new file mode 120000`, `rename from/to`, `copy from/to`, `GIT binary patch`, or any path outside `owned_files`.

### 1.2 Symmetric Consumer (`backend="remote"` / `peer:<id>`)
- **Config (`config.json` `peers.remotes.<id>`)**: `url`, `peer_id`, `token_env` (env-only; raw `token` hard-rejected!), optional `tls_cert_sha256` (64-hex pin), `allow_insecure_http` (default `False`; required for non-loopback `http://`), `default_model`, `capability_band`, `billing`, `allowed_scenes`, `allow_l2_patch`.
- **SSRF & TLS Safety**: blocks userinfo/query/fragment, redirects, link-local (`169.254.0.0/16`, `fe80::/10`), unspecified (`0.0.0.0`, `::`), and multicast IPs. Uses `ssl.create_default_context()` when unpinned; when `tls_cert_sha256` is set, verifies `getpeercert(binary_form=True)` SHA-256 *before* sending any headers.
- **Integration**:
  - `backends.py`: `resolve_transport_dispatch()` recognizes `"remote"` and `"peer:<id>"` as non-plugin peer sentinels without modifying `KNOWN_BACKENDS` (`23` builtin plugins unchanged).
  - `role_pool.py` & `routing_scores.py`: parse `peer:<id>[/<model>]` (like `group:<id>`) with `kind="peer"`, `backend="remote"`, `peer_id=<id>`, and `make_target_key(..., peer_id=...)` → `"peer:<id>/<model>"`, fully integrated into outage fallback and empirical scores.
  - `runner.py`: delegates `"remote"` cleanly to `peer_offload.call_remote_peer(...)` while keeping `runner.py` CRLF `<= 130,000 B`.
  - **Web UI Peer Cards**: `ui_snapshot.py` surfaces sanitized `peers` summary; `POST /api/peers/probe` (Tier L1 `local_only`, registered in `ui_auth.EXACT_ENDPOINT_POLICY`) probes peer `/peer/v1/health` locally.

---

## 2. Slice 2 (`#318`) — Ecosystem Polish (`scripts/ui_polish.py`)

1. **Multi-Role Council Visual Diff**: `council.py` mints `council_id` and appends one `event="council"` summary record via `audit.append_audit_event()` (0 B added to `runner.py`); `ui_snapshot.py` surfaces `council_runs`; `ui_template.py` renders side-by-side Council Visual Diff in `#detail-drawer`.
2. **4-Host Live Status & Interactive `init-host` Builder**: `ui_polish.collect_host_status()` inspects Antigravity/Claude Code/Codex/Cursor hook & compiled native agent status read-only; System tab renders live status pills + interactive CLI command generator (never mutates host dirs over HTTP).
3. **Storage Hygiene + Sanitized Config Export & Safe Backup Restore**:
   - `POST /api/storage/cleanup` (Tier L1 `local_only`): cleans old trace logs & stale sessions while excluding active/resumable job files (`starting`/`working`/`needs_input`) and `prompt_cache.json` leases, rejecting symlinks via `os.lstat`.
   - `GET /api/config/export` (Tier R0): strict schema allowlist (omits `backends.custom.cmd` & `peers.clients`), redacting non-public URL hosts & workspace paths remotely.
   - `POST /api/config/restore-backup` (Tier L1 `local_only`): anchors regex to `re.escape(cfg_p.name)`, rejects symlinks, strips/rejects raw `api_key`/`token`, blocks `backends.custom.cmd` changes vs current config over HTTP, creates a pre-restore backup, and appends an optimizer journal entry under `config.json.lock`.
4. **Keyboard `Cmd+K` / `Ctrl+K` Command Palette & Shareable Sanitized SVG ROI Card**: zero-dep nonce-CSP command palette + inline `<svg>` ROI card (`1200×630`, strictly XML-escaped, zero `<script>`/`<foreignObject>`, zero repo/path/URL/user identifiers) with `[Copy SVG]` & `[Download SVG]`.
