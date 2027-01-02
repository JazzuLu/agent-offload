# Changelog

All notable changes to `agent-offload` are documented in this file.
This project follows [Semantic Versioning](https://semver.org/).

## [3.4.2] — 2027-01-02

**Patch Release — CLI `sessions policy` Fix & Complete Grok Backup Transcript Capture (PRs #339, #340)**

### Fixed
- **CLI `offload.py sessions policy` `NameError` (`scripts/offload.py`, `tests/test_session_hygiene.py`, PR #340)**: imported `save_user_config` from `backends` inside the `sessions policy` handler (caught via real live CLI E2E loop) and added a real subprocess CLI E2E regression test.
- **Complete Worker Output Capture in Local Backups (`scripts/session_hygiene.py`, PR #340)**: `finalize_session_run()` now captures a lightweight readable backup snapshot even when `auto_cleanup=False` (if `backup_before_delete=True`), and `_export_vendor_before_delete()` runs official `grok export <session_id>` Markdown fallback whenever `output_text` is empty (e.g., pruning unmanaged historical Grok sessions).

### Changed
- **Official Plugin Registry Sync (`v0.5.0`, PR #339)**: synced official plugin catalog updates.

## [3.4.1] — 2027-01-02

**Patch Release — Worker Session Backup Drawer Fix & Bilingual Tooltip/UI Polish (PR #337)**

### Fixed
- **Worker Session Backup Drawer (`scripts/ui_template.py`, `tests/test_session_hygiene.py`, PR #337)**: fixed `openSessionBackupDrawer()` calling non-existent `openDrawer(...)` instead of `drawerState = { kind: 'session_backup', data: res.session }; showDrawer();` (caught via live `ego-browser` E2E QA loop), and added a static regression test preventing `openDrawer(` regressions.
- **Session Hygiene Tooltips & Localization Polish (`scripts/ui_template.py`, PR #337)**: localized remaining status/count labels (`sh.autoOn`/`sh.autoOff`, `sh.statSummary`), formatted `sh.tipsBody` into 3 scannable bullet lines, styled native `<select>`/`<input>` controls to match dark theme tokens, added EN/ZH hover tooltips to every session action button, and added a confirmation dialog (`sh.confirmDelBak`) before permanently deleting local backups.

## [3.4.0] — 2027-01-02

**Minor Release — Worker Session Hygiene, SQLite 7-Day Backup, Non-Black-Box Receipts & Web UI Controls (Issue #334; PR #335)**

### Added
- **Worker Session Hygiene & SQLite 7-Day Backup Engine (`scripts/session_hygiene.py`, `tests/test_session_hygiene.py`, PR #335)**: added a strict stdlib leaf module managing AO-created external CLI worker sessions with `STATE_DIR/sessions.db` (SQLite WAL, `0600`) and size-capped gzipped backups (`STATE_DIR/session-backups/*.json.gz`, 7-day default retention, configurable 1–90d, pin/unpin).
- **Opt-In Auto-Cleanup with 5 Mechanical Veto Gates (`scripts/session_hygiene.py`, `scripts/backends.py`, `scripts/runner.py`, PR #335)**: default OFF (`session_hygiene.auto_cleanup=False`), supporting `after_idle` (10m recommended cooling window preserving follow-ups & 270s Warm-Session KV cache) or `immediate` timing; strictly refuses to delete user-owned (`--session-id`), running, `needs_input`, error/dirty-tree, warm-leased (fail-closed), or user-takeover sessions (mtime/size drift + OpenCode SQLite `time_updated` check). Pre-allocates UUIDs for `grok -s <uuid>` and uses official vendor CLI delete/export/import commands only (`grok sessions delete`, `opencode session export/delete/import`, `gemini --delete-session`, AO-private `pi` `.jsonl`).
- **Non-Black-Box Receipts & `offload.py sessions` CLI (`scripts/i18n.py`, `scripts/offload.py`, `scripts/uninstaller.py`, PR #335)**: surfaces explicit worker session disposition tags (`kept` / `clean in 10m` / `cleaned(bak 7d)`) and localized EN/ZH 1-line notices below `⚡ AO:` receipts (collapsed for multi-worker batches); added `offload.py sessions list|show|prune|restore|pin|unpin|policy` (`prune` defaults to `--dry-run`).
- **Web UI Controls, Transparency View & Bilingual Tooltips (`scripts/ui.py`, `scripts/ui_auth.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, PR #335)**: added `System` tab Worker Session Hygiene settings card with accessible EN/ZH `?` tooltips on every toggle/timing/backup control and an explicit Tips & trade-offs card; added `Activity` tab `Worker Sessions` view with backup drawer, lossless restore (OpenCode/Pi) or 1-click context carry-over (Grok/Claude/Codex/Gemini), pin/unpin, and unmanaged historical headless session prune preview. All `/api/sessions/*` endpoints are locked `local_only` with remote redaction in `/api/overview`.

## [3.3.0] — 2027-01-02

**Minor Release — Automated Official Plugin Registry Sync, Hardened SemVer/Rollback Update Engine & Local Web UI 1-Click Safe Updates (Issues #329, #331; PRs #327, #328, #330, #332)**

### Added
- **Automated Official Plugin Registry Sync (`scripts/sync_official_plugins.py`, `.github/workflows/sync-official-plugins.yml`, `tests/test_sync_official_plugins.py`, PR #330)**: syncs `JazzuLu/agent-offload-plugins` GitHub Releases (`repository_dispatch` + 6h fallback cron + manual dispatch), independently recomputes `archive_sha256` and canonical `tree_sha256`, enforces case-collision-free archive extraction and SemVer anti-downgrade/prerelease guards, preserves curated fields & `yanked_security` status, and applies a hybrid auto-merge gate (`safe_auto_merge: true` only for non-breaking, zero-escalation patches on existing plugins). Synced `v0.4.0` including `official/grok-bot@0.2.0` (`breaking: true`, `breaking_notes`, `auth_migration`).
- **Hardened Plugin Update Engine & CLI (`scripts/plugin_registry.py`, `scripts/auto_upgrade.py`, `scripts/offload.py`, PR #330)**: added `offload.py plugin check|pin|rollback`, `--expected-sha256` / `--dry-run` on `plugin update`, zero-network 1-line cached plugin update summary in `offload.py show`, stable SemVer anti-downgrade, prerelease skipping, `breaking_blocked` (covering `breaking: true`, major SemVer jumps, `auth_migration`, and `integration_mode` changes), and 1-generation hash-verified code-only rollback with automatic version pinning and crash-safe directory restoration.
- **Local Web UI 1-Click Safe Plugin Updates & Diff Drawer (`scripts/ui_auth.py`, `scripts/ui_snapshot.py`, `scripts/ui.py`, `scripts/ui_template.py`, `tests/test_ui.py`, PR #332)**: promoted `POST /api/plugins/update|check-updates|pin|rollback` to `local_only` (hardcoding zero-escalation/non-breaking/non-dev/non-local-dir invariants, strict `application/json`, custom `plugin_registries` parity, and post-update `plugin/handshake` auth probing while keeping `install|add|rm|remove` strictly `cli_only`); added sidebar Plugins update badge, `Check updates` / `Update all`, updatable-first sorting, 1-click safe `Update`, Pre-Update Permission & Breaking/Auth Diff drawer with copyable `--expected-sha256` CLI command, `Pin / Unpin`, `Rollback (code-only)`, and post-update `needs_login` notice.

### Fixed
- **Security Yank OR-Semantics (`scripts/plugin_registry.py`, PR #330)**: `_check_yanked_in_cache` now enforces both `status == "yanked_security"` (fail-closed even with empty `yanked_versions`) and `version in yanked_versions` unconditionally on `stable`/`preview` entries.

### Changed
- **Portal & Bilingual Docs Sync (PRs #327, #328)**: removed internal `ROADMAP` from the public docs site in favor of GitHub links and refreshed bilingual cross-repo links and landing copy.

## [3.2.1] — 2027-01-02

**Patch Release — Audit State-Root Parity, Bilingual README & Visual Refresh, and Lint Hygiene (PRs #323, #324, #325)**

### Fixed
- **Audit State-Root Isolation & Missing-Home Fallback Parity (`scripts/audit.py`, `scripts/platform_io.py`, `tests/test_audit_hardening_187.py`, PR #325)**: updated `audit.resolve_audit_path()` to delegate default resolution to `platform_io.default_state_root() / "audit.jsonl"` (honoring `AGENT_OFFLOAD_STATE_ROOT` consistently with `budget.resolve_budget_path()`, stripping whitespace-only overrides, and accepting `str` `state_dir`), and added the same missing/unresolvable-`Path.home()` tempdir fallback to `platform_io.default_state_root()` so audit and budget ledgers never split.

### Changed
- **Comprehensive Bilingual README, Portal SSOT & v3.2 Visual Assets Refresh (`README.md`, `README.zh-CN.md`, `scripts/sync_docs_ssot.py`, `docs/assets/`, PR #324)**: added a dedicated Plugin System & Marketplace section (33 registered plugins, 4 extension axes, Tier-1/Tier-2 `stdio-rpc` isolation model, `needs_input` TTY `resume --confirmed`, multi-role `--roles` committees, Dev Kit), documented v2.3–v3.2 capabilities (Dual-Mode Web Control Plane, Bidirectional Remote Peer Offload, 4-Channel SLO & Upstream Anomaly Attribution, conflict-safe `optimize`, opt-in native `ao-exec`, background auto-upgrade), updated `sync_docs_ssot.py` to interpolate live registry plugin counts dynamically, and refreshed 4 sanitized v3.2 visual assets (`architecture.png`, `guardrails-demo.png`, `dashboard.png`, `dashboard-zh.png`).
- **Lint & Re-Export Hygiene (`scripts/jobs.py`, PR #323)**: removed unused imports and marked intentional re-exports cleanly.

## [3.2.0] — 2027-01-01

**Minor Release — Bidirectional Remote CLI Peer Offload & Web UI Ecosystem Polish (#317, #318; PRs #319, #320)**

### Added & Changed
- **Bidirectional Remote CLI Peer Offload (`scripts/peer_offload.py`, `scripts/offload.py`, `scripts/backends.py`, `scripts/role_pool.py`, `scripts/routing_scores.py`, `scripts/runner.py`, `scripts/ui.py`, `scripts/ui_template.py`, #317, PR #319)**: added strict-leaf `peer_offload.py` (`LEAF_MODULES`, 100% stdlib, AST-banned from `pre_tool_guard.py`) delivering opt-in `offload.py serve` (SHA-256 constant-time peer auth + `AuthRateLimiter`, `X-AO-Peer-Hop` + thread-local anti-loop guard, capability scene allowlist, env scrubbing, L2 sandboxed backend allowlist & strict `git diff` boundary enforcement, flagship hard-block, atomic pre-flight `peer_quota.json` daily/RPM limits) and symmetric `backend="remote"` / `peer:<id>` consumer (env-only `token_env`, TLS leaf SHA-256 pinning, post-connect `getpeername()` DNS-rebinding SSRF guard, response secret redaction, first-class `role_pool`/`routing_scores`/outage fallback integration without modifying `KNOWN_BACKENDS` or the 23 builtin plugins, and Web UI Peer cards with Tier L1 `POST /api/peers/probe`). Shrunk `runner.py` CRLF size to `127,855 B` with 0 bytes added to `mcp_server.TOOLS`.
- **Web UI Ecosystem Polish (`scripts/ui_polish.py`, `scripts/council.py`, `scripts/ui.py`, `scripts/ui_auth.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, #318, PR #320)**:
  - **Multi-Role Council Visual Diff**: `council.py` mints `council_id` and appends one compact `event="council"` summary record to `audit.jsonl` (zero double-counting in `compute_stats_from_events`, 0 B added to `runner.py`); Activity adds a `Councils` sub-tab and side-by-side `#detail-drawer` comparison with consensus/disagreement & diversity badges.
  - **4-Host Live Status & Interactive `init-host` Command Builder**: read-only inspection of Antigravity, Claude Code, Codex, and Cursor native agents & hooks with a shell-quoted interactive CLI generator (zero host mutation over HTTP).
  - **Storage Hygiene + Sanitized Config Export & Safe Backup Restore**: Tier L1 `POST /api/storage/cleanup` (protects active/resumable jobs & `prompt_cache.json` leases, rejects symlinks via `os.lstat`), Tier R0 `GET /api/config/export` (strict allowlist omitting `backends.custom`, `peers.clients`, and raw secrets; redacts non-public URL hosts `gw#` and workspace paths `ws#` remotely), and Tier L1 `POST /api/config/restore-backup` (anchored `re.escape(cfg_p.name)` regex, symlink & raw-secret rejection, 403 `backends.custom` diff block, pre-restore backup, and `routing_optimizer` journal entry under `config.json.lock`).
  - **Keyboard `Cmd+K` / `Ctrl+K` Command Palette & Shareable Sanitized SVG ROI Card**: zero-dep nonce-CSP command palette + XML-escaped inline `1200×630` `<svg>` ROI card (zero `<script>`/`<foreignObject>`, zero repo/path/URL/user leaks) with `[Copy SVG]` and `[Download SVG]`.

### Fixed
- **Real-Browser `ego-browser` TestLoop Fixes (`scripts/ui_template.py`, PR #320)**: caught and fixed 2 runtime JS references (`openDrawer` → `showDrawer()`, `fmtRel` → `fmtLocalTs()`) and verified 0 console errors & 0px horizontal overflow across Desktop `1440×900` and Mobile `390×844` (EN/ZH).

## [3.1.0] — 2027-01-01

**Minor Release — Upstream Anomaly Attribution Engine, Optimizer Anti-Flapping Gates & Real-Browser TestLoop UI Fixes (#278, PR #315)**

### Added & Changed
- **Cold-Path Upstream Anomaly Attribution (`scripts/routing_attribution.py`, `scripts/audit.py`, #278, PR #315)**: added strict-leaf `routing_attribution.py` (`LEAF_MODULES`, 0ms hot-path overhead, AST-banned from `pre_tool_guard.py` & `audit.py`) correlating `audit.jsonl` (+ `.1`), `worker_tokens`, `fallback_from`/`fallback_reason`, `routing_scores` availability/feedback, config `base_url`/`quota_pool` backfill, and reset watermarks into 5 strictly probabilistic classes (`suspected_network_or_gateway`, `suspected_account_or_quota`, `suspected_model_substitution`, `suspected_upstream_degradation`, `task_capability_mismatch`) with disjoint baseline/recent windows, `>=3` defect floor, now-anchored burst windows, and completed-run per-turn token normalization; persisted secret-redacted `error` and `fallback_reason` snippets (`<=240` chars) in `audit.build_run_event()` (0 bytes added to `runner.py`).
- **Optimizer Anti-Flapping Gates, Doctor, Inventory & Web UI (`scripts/routing_optimizer.py`, `scripts/doctor.py`, `scripts/routing_tune.py`, `scripts/ui_snapshot.py`, `scripts/ui.py`, `scripts/ui_template.py`, #278, PR #315)**: held back swaps/pins on transient gateway outages (filtering backups on broken gateways) and same-`quota_pool` limits, required human preview on suspected model drift, kept `task_capability_mismatch` recommendations strictly scene-scoped (preserving healthy light scenes under `MCP_SYNC_MAX_SEC`), added `doctor.check_upstream_anomalies()`, sanitized `inventory --json` `anomalies`, hashed internal/IPv6 gateway URLs (`gw#<8hex>`) across remote responses, and rendered localized anomaly pills on Overview Verdict Hero and Models SLO Health.

### Fixed
- **Real-Browser `ego-browser` TestLoop UI Fixes (`scripts/ui_template.py`, PR #315)**: fixed Playground A/B reading `snap.role_pool` (was `snap.pools`), normalized uppercase Doctor `PASS`/`WARN`/`FAIL` check status for SVG check/alert icons, and synced sidebar badge text in `Remote · Guarded` mode.

## [3.0.0] — 2027-01-01

**Major Release — Local/Remote Dual-Mode Web UI, Dynamic Privilege Gating & Full Visual Configuration Center (#308, #309, #310; PRs #311, #312, #313)**

*100% backward-compatible on CLI, 3-tool MCP (`<3,600` chars), `runner.py` (`<=130KB`), and default loopback `127.0.0.1:8765` entry; zero third-party dependencies.*

### Added & Changed
- **Local/Remote Dual-Mode Web UI, TLS/Proxy Auth & Dynamic Privilege Gating (`scripts/ui_auth.py`, `scripts/ui.py`, `scripts/offload.py`, `scripts/ui_template.py`, #308, PR #311)**: added strict-leaf `ui_auth.py` with opt-in `--lan`, `--tls-cert`/`--tls-key` (TLS >= 1.2 + leaf SHA-256 pinning), `--public-url`/`AGENT_OFFLOAD_WEB_URL`, `--trust-proxy`, `--allow-host`, high-entropy `AGENT_OFFLOAD_WEB_KEY` / persisted `0o600` `ui_web_key` with lock-free hot-reload & `offload.py ui rotate-key`; unspoofable `local` vs `remote` classification (disabling tokenless loopback when remote modes are active), stateless HMAC remote session cookies + derived CSRF + bot-safe 5-minute `?ticket=` bootstrap links, `/64`-bucketed IP rate limiting, declarative fail-closed `ENDPOINT_POLICY` locking Tier L1 mutations remotely (`403 remote_privilege_locked`), recursive key+value remote path/secret redaction, and Remote & Mobile Access UI controls.
- **Full Configuration Workbench, 6-Tier RO Matrix & Isolated Playground A/B (`scripts/ui_workbench.py`, `scripts/guard_policy.py`, `scripts/ui_snapshot.py`, `scripts/ui.py`, `scripts/ui_template.py`, #309, PR #312)**: added strict-leaf `ui_workbench.py` (`GET /api/config/workbench`, Tier L1 `POST /api/backends/config` for env-only `api` & `acp` while keeping `custom` CLI-only, multi-workspace `guard_policy.json` CRUD with `guard_policy.json.lock` hardening, and runtime `stall_guard`/cooldown/`budget` caps editor), surfaced 6-tier `READ_ONLY_GUARD_TIERS` badges on Backends, and shipped Read-Only Playground / A-B Compare (`POST /api/playground/run`, isolated empty temp dir, `scene='fast'`, atomic `budget.reserve_budget`, concurrency semaphore, remote pure-HTTP `api` only).
- **Live Doctor Panel, In-UI Clarification Resume, Plugin Billing/Trust/Ratings & Update Snooze (`scripts/ui.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, #310, PR #313)**: added coalesced 10s-cached `GET /api/doctor` with remote path redaction & SVG check rows, `POST /api/jobs/{id}/resume` strictly for `clarification` (hard-blocking `approval`/`auth_login`/`captcha` with `403 human_approval_cli_only` always and restricting remote resume to read-only non-external jobs), local registry Layer-2 ratings (strict GitHub Discussions URL validation) + Billing/Trust filter chips, and `POST /api/update/snooze` with auto-upgrade safety gating.

## [2.14.1] — 2027-01-01

**Patch Release — Exclude Already-Resumed `needs_input` Parents from Jobs `Failed & Stopped` Filter (PR #305)**

### Fixed
- **Async Jobs `Failed & Stopped` Filter (`scripts/ui_template.py`, PR #305)**: switched `f === 'failed'` in `renderJobs()` from exclusion-based matching to explicit inclusion (`failed` / `interrupted` / non-dismissed `stopped`), preventing already-resumed `needs_input` parent jobs from leaking into the Failed & Stopped tab.

## [2.14.0] — 2027-01-01

**Minor Release — Conflict-Safe Auto-Optimization Control Plane, In-Agent CLI Parity & Async Job `needs_input` Lifecycle Fix (#301, #302, PR #303)**

### Added & Changed
- **In-Agent Optimization CLI & Three-Mode Policy (`scripts/routing_optimizer.py`, `scripts/offload.py`, `scripts/mcp_server.py`, #301, PR #303)**: added strict leaf module `routing_optimizer.py` and `offload.py optimize` (`--plan`, `--apply --hash`, `--history`, `--rollback`, `--keep-current`, `--force`, `--mode notify|auto|off`, `--dismiss`, `--reenable`); introduced three-mode `optimization.mode` (`notify` default / `auto` opt-in / `off`) with explicit billing-tier safety gates (blocks `"unknown"` and `free/subscription → api` escalation), unspoofable TTY vs agent authority gates (`AGENT_OFFLOAD_DEPTH >= 1` hard-blocked; non-TTY agents cannot `--force` rollback or enable `auto`), and fail-open single-tail `⚡ AO:` receipt notices.
- **Unified `config.json.lock`, Append-Only Audit Journal & 3-Way Key-Level Conflict-Safe Rollback (`scripts/platform_io.py`, `scripts/routing_health.py`, `scripts/ui_control.py`, `scripts/routing_tune.py`, `scripts/update_check.py`, #301, PR #303)**: fixed split-brain `config.lock` vs `config.json.lock` across Web UI and CLI with same-thread re-entrant `file_lock()`, locked all `config.json` writers, recorded key-level mutations in `optimization_history.jsonl` (+ `.1` backfill), added surgical 3-way conflict-safe rollback (`fail_closed` 409 / `keep_current` / `force`) preserving unrelated edits, and installed 14-day human-intent suppression tombstones on rollback, unpin, or manual config edits.
- **Web UI Auto-Optimization Traceability & Conflict Resolution (`scripts/ui.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, #301, PR #303)**: added calm dismissible Overview auto-optimization banner, Models Optimization History & Rollback card with actor badges and inline field diffs, 3-Way Conflict Resolution Drawer (`Original` / `Auto Applied` / `Current Value`), Suppression Tombstones strip (`Re-enable`), and Settings Auto-Optimization Policy card.

### Fixed
- **Permanent Ghost Activity `1` Badge & `needs_input` Dismiss Lifecycle (`scripts/job_store.py`, `scripts/jobs.py`, `scripts/ui.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, `scripts/offload.py`, #302, PR #303)**: added `updated_epoch` + legacy `+0800`/`Z` ISO timestamp parsing (`finished_at` anchor first), 24h stale decay (`is_stale_needs_input`), `dismiss_job()` / `dismiss_stale_jobs()` (preserving existing results & resumed parents, blocking future resume with `[JOB_DISMISSED]`), `cancel_job()` closing unresumed `needs_input`, `offload.py cancel --stale`, CSRF-protected `POST /api/jobs/{id}/dismiss` & `/api/jobs/dismiss-stale`, and 1-click Web UI `[Dismiss]` / `[Dismiss Stale]` buttons across Jobs, Pause Cards, and Job Detail Drawer.

## [2.13.1] — 2026-12-31

**Patch Release — Snapshot `quality_demotion=off` Preservation & Pool Card SLO Ranking (#299)**

### Fixed
- **Snapshot `routing_prefs` & Role Pool SLO Badge (`scripts/ui_snapshot.py`, `scripts/ui_template.py`, PR #299)**: preserved `"off"` (`Deterministic`) in `routing_prefs.quality_demotion` instead of coercing it back to `"warn"` on snapshot refresh, and scoped `_sloSummaryForEntry()` by role while ranking proven `healthy` scenes ahead of `warming_up`.

## [2.13.0] — 2026-12-31

**Minor Release — Deterministic Hot Path, 4-Channel Contract & SLO Diagnostics & Real Diagnose & Fix Control Plane (#296, PR #297)**

### Added & Changed
- **Deterministic Hot Path & Scene Pins (`scripts/role_pool.py`, `scripts/runner.py`, `scripts/routing_tune.py`, #296, PR #297)**: wired `routing_pins.<scene>` prepend ahead of `role_pool.<role>` (retaining pool backups to avoid SPOF and protecting pinned scenes from sticky-reorder/auto-demotion), prevented legacy Beta `auto_same_tier` from silently demoting delegated upstream `route_groups` (`group:*`), and added declarative `timeouts.{read,write,fast,scenes.<name>}` + `route_groups.<id>.min_timeout_sec`.
- **4-Channel Cold-Path SLO Engine & Non-Destructive Watermarks (`scripts/routing_health.py`, `scripts/routing_slos.py`, #296, PR #297)**: evaluates both direct models and delegated `route_groups` uniformly across 4 orthogonal channels (`safety`, `availability`, transport-aware `contract` vs MCP 165s sync clamp, `integrity`) from the bounded tail of `audit.jsonl` (+ `audit.jsonl.1` rotation backfill), with `resolved_models` sub-breakdown for `group:*` and non-destructive `reset_after_ts` watermarks preserving savings history and flagship-leak breakers.
- **Lossless Target Identity (`scripts/routing_scores.py`, `scripts/catalog.py`, #296, PR #297)**: decoupled `make_target_key()` from fuzzy catalog pricing-family prefix matching via `catalog.parse_model_ref()` (fixing `kimi-k2.7-code` → `kimi-k2` collision), added `kimi-k2.5` & `kimi-k2.7-code` catalog entries, and added per-`bucket` + `preserve_leak_breaker` support to `reset_scores()`.
- **First-Class Web UI Overhaul & Real Diagnose & Fix (`scripts/ui_control.py`, `scripts/ui.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, #296, PR #297)**: replaced placebo `Smart Optimize` tab-jumping with preview-then-apply `GET /api/optimize/plan` + `POST /api/optimize/apply` (TOCTOU-locked `plan_hash`, HTTP 409 on stale, `.bak` backup) plus `POST /api/slo/reset` and `POST /api/routing/pin`; upgraded Overview Hero to calm Primary+owned-scene severity, Simple Mode 3 Intent Cards to factual SLO metrics & `Pinned` badges, and Expert Mode to a 4-Channel SLO Health Diagnostics table with `group:*` sub-model chips and Scene Pins management.

## [2.12.2] — 2026-12-31

**Patch Release — Tokenless Loopback Dashboard Entry & Persistent Session Cookie (#293, PR #294)**

### Fixed
- **Loopback Dashboard Auth & Persistent Cookie (`scripts/ui.py`, #293, PR #294)**: allowed direct loopback `GET /` and `GET /index.html` (`127.0.0.1` / `::1` with valid loopback `Host`, no invalid explicit `?token=`, and `Sec-Fetch-Site != cross-site`) without returning `403 Forbidden`, and added `Max-Age=31536000` to the `HttpOnly; SameSite=Strict` session cookie so bookmarks and tabs survive browser restarts. Non-loopback clients, `Sec-Fetch-Site: cross-site`, DNS Rebinding (`Host`), and all `/api/*` GET/POST CSRF & Origin protections remain strictly enforced.

## [2.12.1] — 2026-12-31

**Patch Release — Web UI Responsive, i18n & Layout Polish (#290, PR #291)**

### Fixed
- **Mobile Drawer & Narrow-Viewport Overflow (`scripts/ui_template.py`, #290, PR #291)**: overrode desktop 64px collapsed rail state inside `@media (max-width: 720px)` so the slide-in drawer always opens full-width (`272px`) with visible labels and a mobile close button (`#sidebarCloseBtn`), converted the Expert Backends table to `.mobile-cards` to eliminate 77–107px horizontal overflow at 390px/420px, and hid `"Manage in Expert"` when Expert Mode is already active (with smooth scroll when triggered from Simple Mode).
- **ZH Localization, Scene Descriptions & Desktop/Mobile Table Layout (`scripts/backends.py`, `scripts/scenes.py`, `scripts/ui_snapshot.py`, `scripts/ui_template.py`, #290, PR #291)**: added missing `acp` cold-start note and full ZH translations for all 10 CLI backend notes; populated built-in scene descriptions in Scene Catalog with localized ZH access/trust/source badges; fixed 1440px Activity Events rightmost `Note` column clipping and `.mobile-cards` truncation/alignment; removed orphan leading `·` on wrapped KPI cards; aligned mobile bottom nav order (`Overview → Activity → Models → Plugins`) and added `#mobileWinBar` (`Today / 7d / All`) directly on mobile Overview & Activity views.
- **Models Expert, Settings & Detail Drawer Polish (`scripts/ui_template.py`, #290, PR #291)**: removed stray floating slider icon and duplicate read-only fallback pool cards, normalized role-pool card layout and Unicode `→` arrows, added low-sample (`n_eff < 5`) tooltip on Scorecard `Standard` badges, removed legacy Settings `Done` button with unified ZH title and State Directory copy button, added dynamic `#drawer-title` context and per-turn summary (`count · avg · max`), separated `Trace Logs` picker from filters, cleaned blocked-row `T0`/`$0.0000` noise, fixed EN singular/plural copy, and replaced `#ico-gear` with a distinct cog icon.

## [2.12.0] — 2026-12-31

**Minor Release — Reliable 3s-Poll Scorecard Reset & Active-Pool Verdict, Topbar Theme/Lang + Crisp 64px Rail Micro-Badges & Unified Table Search/Filter/Sorting (#285, #286, #287)**

### Fixed & Added
- **Functional Reliability & Active-Pool Verdict (`scripts/ui_snapshot.py`, `scripts/ui_template.py`, #285, PR #288)**: fixed 2-click Scorecard `Reset` being wiped by 3s live-decay polling (`armedScoreResetKey` in JS state + `_userInteracting()` poll pause + rounded diff signatures), added monotonic `refreshSeq` generation guard against out-of-order polls, filtered Overview Verdict & sidebar Models alert badge to active `role_pool` targets (`in_active_pool`), and fixed `?view=scenes` restore, full breakdown/scenes change signatures, and `/` visible-search focus.
- **Topbar Language/Theme & Crisp 64px Rail Micro-Badges (`scripts/ui_template.py`, #286, PR #288)**: moved `#theme-toggle` and `#lang-toggle` (`中文 / EN`) into `.page-topbar` (always reachable in expanded, 64px rail, and tablet views) and replaced inline badge display with CSS `.tab-count.has-count` top-right micro-badges (`14×14px`) keeping rail icons dead-centered.
- **Unified Table Search, Filtering & Clickable Column Sorting (`scripts/ui_template.py`, #287, PR #288)**: added reusable zero-emoji SVG-chevron column sorting (`sortState`, surviving 3s polling) across all 9 data tables (Events, Task Chains, Async Jobs, By Scene, Scorecard, Performance Breakdown, Plugins External/Built-in, Scenes Catalog, Backends), added search/filter bars & Scorecard pagination, and cleaned up Task Chains filter bar & column labels.

## [2.11.0] — 2026-12-31

**Minor Release — Scalable Left-Sidebar App Shell, Strict 8px Spacing Rhythm & Mobile Slide-In Navigation Drawer (#282)**

### Added & Changed
- **Scalable Grouped Left-Sidebar App Shell (`scripts/ui_template.py`, #282, PR #283)**: replaced the horizontal top-bar tab strip with a `236px` fixed grouped sidebar (`Workspace / Models & Routing / Extensions / System`) collapsible to a `64px` desktop icon rail, automatic `64px` rail on tablet (`721–1023px`), and a `52px` single-row mobile topbar with slide-in grouped drawer + 4-tab bottom bar (`<=720px`).
- **Strict 8px Spacing & Alignment System (`scripts/ui_template.py`, #282, PR #283)**: added `--space-1..7` tokens (`4px`–`28px`), unified `.view-panel` and `#expertModelsView` to uniform `20px` vertical gaps with zero conflicting card `margin-bottom`, pixel-aligned `.page-topbar-inner` and `main` (`max-width: 1180px`), balanced tablet 2×2 KPI grid, and fixed `#expertModeToggle` switch track/knob rendering.

## [2.10.0] — 2026-12-31

**Minor Release — "Simplicity Without Losing Depth": Modular 4-File UI Split, 4-Tab + Header Gear Sheet, Simple/Expert Dual-Mode Models, Offline SVG Iconfont (Zero Emoji) & `<=720px` Narrow-Pane UX (#279)**

### Added & Changed
- **Flat 4-Module UI Split (`scripts/ui.py`, `scripts/ui_snapshot.py`, `scripts/ui_control.py`, `scripts/ui_template.py`, #279, PR #280)**: decomposed the 6,557-line `scripts/ui.py` monolith into 4 flat `build_mcpb.py`-packaged stdlib modules (`ui_control.py` and `ui_template.py` verified as strict `LEAF_MODULES`) with 100% backward-compatible re-exports and `compute_overview_verdict()`.
- **Offline Inline SVG Iconfont Sprite (Zero Emoji, #279, PR #280)**: eliminated every emoji/dingbat across UI HTML, JS renderers, and EN/ZH `I18N` in favor of a unified CSP-safe inline `<svg id="ao-icon-sprite">` vector icon system (`stroke="currentColor"`), enforced by unit test.
- **4 Primary Tabs + Header Gear Sheet & 3-Second Overview (#279, PR #280)**: streamlined navigation to `Overview / Models / Activity / Plugins` with low-frequency system/host controls inside the Header Gear (`?tab=system`) panel; compressed Overview to a single **Verdict Hero Card** + 4 clean KPIs + Recent Activity (`By Scene` moved into Activity).
- **Simple / Expert Dual-Mode Models & `<=720px` Mobile/IDE Narrow-Pane UX (#279, PR #280)**: Models tab defaults to 3 plain-language intent cards with 2-line truthful per-scene health and 1-click `Test` + `Smart Optimize`, keeping full manual pool/scorecard/route-group/breakdown controls behind an `Expert Mode` switch; unified narrow breakpoint to `<=720px` (covers `390px` mobile and `420px` IDE side-panels with 0 horizontal overflow).

## [2.9.0] — 2026-12-31

**Minor Release — Local Web UI Interactive Control Plane, 👍/👎 Empirical Scoring Loop & Mobile/Narrow-Pane Redesign (#273)**

### Added
- **5-Tab Interactive Control Plane (`scripts/ui.py`, #273, PR #276)**: upgraded `offload.py ui` from a passive viewer into a 5-tab Control Plane (`Overview / Models / Activity / Plugins / System`) with Overview Action Center (degraded models, SPOF fallback warnings, budget ≥80%, pending jobs), north-star `hook_observed_direct_ratio` KPI, `By Model | By Repo` performance breakdown, 3-step empty-state onboarding, and a Plugins `Scenes` catalog sub-view.
- **Models & Routing Workbench + 7 Tier-A Local Control APIs (`scripts/ui.py`, #273, PR #276)**: added interactive `worker` / `review_pool` / `fast` pool management (1-click Set as Primary, ▲/▼ reorder, add/remove safe cheap models, 1-click 2s Smoke Probe, scan installed models), `fallback.quality_demotion` (`warn` ↔ `auto_same_tier`) switch, Empirical Model Scorecard (`All/Degraded/Trusted/Blocked` filters, `Unblock` leak breaker, 2-click `Reset`), Route Groups cards, and inline/drawer 👍/👎 user feedback (`POST /api/feedback`, `/api/scores/reset`, `/api/scores/unblock`, `/api/pools/update`, `/api/pools/smoke`, `/api/pools/discover`, `/api/routing/prefs`) protected by loopback Host/Origin checks, CSRF header token, `platform_io.file_lock`, and code-enforced flagship blocking.
- **Mobile & IDE Narrow-Pane Redesign (`<640px`, #273, PR #276)**: added compact single-row mobile header, fixed 5-Tab bottom navigation bar with safe-area insets, `table.mobile-cards` stacked-card layout (zero horizontal overflow at `390×844`), bottom-sheet Detail Drawer (`max-height: 86dvh`), `>=40px` touch targets, `touch-action: manipulation`, and `>=16px` mobile inputs.

## [2.8.0] — 2026-12-31

**Minor Release — `agentoffload.dev` v5 Living Gravity Theater Overhaul + Unified Local Dashboard & Single-Instance Auto-Start Daemon (#268, #270)**

### Added
- **Portal v5 Living Gravity Theater (`website/`, #268, PR #269)**: rebuilt `agentoffload.dev` (EN/ZH, Dark/Light) around the interactive **小A (Brain) + 小O (Offload Hands)** duo — 100svh open-air gravity-mesh Hero with 4-beat opening sequence, 60fps Hooke spring physics, 3-tier responsive layout (wide desktop / 820–1079px 2-column / `<820px` mobile Scheme A), dual-theme semantic CSS tokens, Scheme A1 1:1 parabolic leap handoff, 4-Act GSAP/Canvas `ScenesTheater`, live interactive 01/02 `ArchitectureStage`, 3D perspective `EcosystemOrbit`, and unified Plugin Marketplace (`PortalTopbar` + mobile drawer) & Starlight Docs with persistent `ao-theme` <-> `starlight-theme` sync.
- **Local Monitoring Dashboard v5 & Single-Instance Auto-Start Daemon (`scripts/ui.py`, `scripts/offload.py`, `scripts/mcp_server.py`, #270, PR #271)**: aligned `offload.py ui` to the v5 obsidian/alabaster system with 3D duo brand mark & `/favicon.svg`, strict 4-color semantics (Mint / Ice / Amber / Coral), Living Duo Pulse Ribbon, clickable Scene-to-Activity drill-down, color-coded plugin glyphs, and ready-first backend sorting; added single-instance auto-start daemon (`ui.auto_start = true`, `ui.idle_shutdown_min = 0` always-on default) with persistent `0600` token + `ui_daemon.json` lock/health probe (zero duplicate ports), CLI controls (`offload.py ui [start|stop|status|on|off]`, `--idle-minutes`, `--foreground`), and Web UI System-tab Local Dashboard Service controls (`/api/health`, `/api/ui/prefs`, `/api/ui/stop`).

## [2.7.2] — 2026-12-30

**Patch Release — Portal Homepage Contrast, Mobile Nav/Overflow, 7-Card Guardrail Copy & Layout Polish (#263)**

### Fixed
- **Portal Homepage Light/Dark Readability & Layout (`website/src/components/LandingPage.astro`, `website/src/styles/landing-blueprint.css`, `website/src/scripts/landing-motion.ts`, #263, PR #266)**: added fixed dark-surface terminal tokens (`--term-fg`, `--term-muted`, `--term-ok`, `--term-warn`, `--term-bad`) and removed the inline `color:var(--fg)` override on `#insReceipt` so guardrail `.h-card-code`, 2×2 matrix receipts, and terminal text achieve >= 4.5:1 contrast in both themes; split `--accent-text` from solid-button `--accent`, raised `--fg-dim` contrast, aligned `.beta-pill.split` / `.beta-pill.trusted` and green `G-trusted` SVG node, and added a blocking `<head>` theme-init script to prevent light-mode FOUC.
- **Mobile Navigation, Flexible Cards & 7-Card Sync (`#263`, PR #266)**: replaced fixed `.h-card` heights with stretchable `min-height` (zero card overflow on 390px), added an accessible mobile nav drawer (`<=880px`) with a single-line 390px header, updated ZH/EN guardrails headings from Six/六个 to Seven/七个 with a `1/7` initial progress bar and edge-aware desktop mask fade, fixed Fig. 4 benchmark row wrapping/gradients, tuned Fig. 1 ScrollTrigger end to complete the purple return bridge when centered, and polished hero typewriter cursor tracking, 721–960px carousel gutters, ruler breakpoint (`<=1320px`), and Safari FAQ markers.

## [2.7.1] — 2026-12-30

**Patch Release — Local Dashboard Favicon Routes, Geometric `ao` SVG Brand Mark, Dark/Light `color-scheme` Scrollbars & Visual Alignment (#262)**

### Fixed
- **Favicon & Brand Alignment (`scripts/ui.py`, `tests/test_ui.py`, #262, PR #264)**: added sandboxed `/favicon.svg` and `/favicon.ico` routes (`200 image/svg+xml`, `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox`, `X-Content-Type-Options: nosniff`) plus `<link rel="icon">` and dynamic `<meta name="theme-color">`; replaced the monospace text pill with the exact geometric `ao` SVG logo from `agentoffload.dev`; enabled `color-scheme: dark|light` with themed thin scrollbars, frosted glass sticky header (`backdrop-filter: blur(16px)`), crimson-tinted `.ver-badge`, localized browser tab `<title>`, humanized EN/ZH safety catch reason labels, accessible `.live-dot` polling pill (`:focus-within`), and tighter 1360px Events table widths (zero desktop horizontal scrollbar).

## [2.7.0] — 2026-12-30

**Minor Release — Local Dashboard Component Craft & Plain-Language UX Polish (Pure CSS Bars, Custom Popover Select Menus, Plugin Category Chips, Unified 32px Controls & Global Tooltips, #259, 100% Stdlib Core)**

### Added
- **Component Craft Overhaul (`scripts/ui.py`, `tests/test_ui.py`, `tests/test_attribution_funnel.py`, `docs/assets/dashboard*.png`, #259, PR #260)**: replaced stretched `preserveAspectRatio="none"` SVG bars with distortion-free pure CSS `.bar-track`/`.bar-fill` capsules; built zero-dependency custom Popover Select Menus (`.ao-select`/`.ao-menu`) with dedicated right chevron dividers, checkmarks, keyboard `↑/↓/Enter/Esc` focus return, and repeatable Trace opening; replaced Plugin category and preset dropdowns with live-count Filter Chips and a 3-way Segmented Control; unified all header/toolbar controls to `--ctrl-h: 32px` with inline SVG search icons; tightened Audit rows with `.pill-group.nowrap`; fixed empty Overview alert shells, raw Markdown backticks (safe pure-DOM `<code>` rendering), System snippet pill tabs + embedded Code Box copy, Drawer copy buttons + collapsible Raw JSON, KPI Cache Hit color semantics, and static mobile header below `820px`.
- **Plain-Language Copy & Global Accessible Tooltip System (`scripts/ui.py`, #259, PR #260)**: replaced obscure internal jargon (`Scene Attribution Funnel` / `场景归因漏斗` -> `Usage by Scene` / `按场景统计`, `shielded` -> `saved` / `主脑免读`, `unmetered` -> `unreported` / `未上报用量`, `stall` -> `stalled` / `卡顿`) and added viewport-clamped `?` Tooltips (`#ao-tooltip`, dynamic `aria-describedby`, polling-safe) across KPIs, section headers, and controls.

## [2.6.0] — 2026-12-30

**Minor Release — Local Web Dashboard v2 Redesign (4-Tab IA, Real 15/Page Pagination, Diff-Only 3s Polling, Pill/JSON Layout Fixes & Full EN/ZH Parity, #256, 100% Stdlib Core)**

### Added
- **4-Tab Local Dashboard Information Architecture (`scripts/ui.py`, `tests/test_ui.py`, `docs/assets/dashboard*.png`, #256, PR #257)**: replaced the 8.5-screen single-page dump and developer spec prefixes (`2.`, `2b.`, `3.`, `4a.`, `4b.`) with four focused views — **Overview** (conditional active/needs-input alert strip, 5 balanced `min-height` KPI cards with billing-aware savings/quota toggle and Top-2 guardrail link to filtered Activity, Scene Attribution Funnel, and Recent 5 Activity), **Activity** (`Events` | `Task Chains` | `Async Jobs` with 6-state status buckets, `#jobsPauseList`, and preserved Trace Picker), **Plugins** (`/` search, kind filter, inline-confirmed presets, semantic emerald/gray Toggle Switches, paginated built-ins below externals, fully localized Plugin Audit Drawer), and **System** (Backends health table with localized billing, structured `worker_pool`/`review_pool`/`fast_pool` cards with collapsible raw JSON, neutral Auto-Upgrade Policy controls, inline 2-click confirmed guardrail resets, and poll-preserved Host MCP/Hook snippets).
- **Real Pagination, Diff-Only Polling, Pill Spacing & A11y (`scripts/ui.py`, `tests/test_ui.py`, #256, PR #257)**: bumped `collect_dashboard_snapshot` default `limit_events` to `500` with pre-slice `total_events` and removed silent `slice(0, 80)`/`slice(0, 30)` cuts in favor of 15/page client pagination with global row indexing and URL state sync (`events_page`/`chains_page`/`jobs_page`/`plugins_page`); added `.pill-group` / `.chain-flow` vertical spacing (eliminating all 0.5px chip collisions) and `.grid-2 > * { min-width: 0 }` (eliminating horizontal JSON overflow); implemented fine-grained diff-only 3s polling, `#ao-toast` feedback, `copy-text` original-label restoration, and `role="dialog"` / dynamic `aria-modal` / Tab focus-trap drawer accessibility.

## [2.5.0] — 2026-12-30

**Minor Release — Local Dashboard 13-PorscheChalk Visual Alignment, Drawer Overflow Fix, Portal Marketplace/Theme Sync & SSOT CLI Drift Guard (#249, #250, #251, 100% Stdlib Core)**

### Changed
- **13-PorscheChalk Local Web Dashboard, Drawer Overflow Fix & Bundled Catalog Fallback (`scripts/ui.py`, `tests/test_ui.py`, `docs/assets/dashboard*.png`, #251, PR #253)**: aligned dark/light palette (`#131314`/`#eae8e1`/`#c8102e` + WCAG AA `--accent-fg: #ff6b7a`), architectural grid, carmine checkbox accent, and `ao•` brand mark to the official portal (100% stdlib, zero external assets, strict nonce CSP); eliminated `#detail-drawer` horizontal overflow (`overflow-x: clip` + `visibility: hidden`); added read-only bundled `registry/dist/index.json` fallback in Plugins Center; refreshed sanitized EN/ZH dashboard screenshots.
- **Portal Marketplace KPI/Copy Alignment, Landing v2.4+ Highlights & Cross-Page Nav/Theme Sync (`website/`, `scripts/sync_docs_ssot.py`, #250, PR #254)**: replaced stale `0` planned KPI with live official plugin count (10) & dynamic SSOT role count (12), cleared stale `M3+` and `provider: "none"` copy for live `github-discussions` ratings, added card `07` (Plugin Micro-Kernel & Roles) to `LandingPage.astro`, added desktop+mobile Starlight `CustomHeader.astro` Plugins nav, and unified `starlight-theme` (preserving Auto `""`) ↔ `ao-theme` across all portal pages.
- **CLI Reference Parity, `offload.py ui` Port `8765` Docs, 8-Scene Sidebar & Mechanical Drift Guard (`scripts/sync_docs_ssot.py`, `website/astro.config.mjs`, `README*.md`, `tests/test_portal.py`, #249, PR #252)**: documented `http://127.0.0.1:8765` and `--host`/`--port`/`--cwd`/`--no-open`, removed hallucinated flags (`--30d`/`--daily-usd`/`--session-usd`), added v2.x subcommands (`plugin`, `resume`, `catalog`, `update` auto-upgrade flags, explicit `start` flags), synced Starlight sidebar & bilingual READMEs to all 8 scenes (`ux-ui-review`), and added AST/loader drift-guard tests.

## [2.4.1] — 2026-12-30

**Patch Release — `Implicit Decisions` Output Requirement for `independent-plan`**

### Changed
- **`Implicit Decisions` Contract in `independent-plan` (`scenes/independent-plan.md`, `website/src/i18n/zh/scenes.json`, `tests/test_trust.py`, #247, PR #246)**: require independent planners to surface unspecified taste, design, and default choices (along with considered alternatives, or `None` if every choice was specified) under an `Implicit Decisions` section within the existing 4,000-character budget, synced into the Chinese docs portal summary and locked by regression assertions in `tests/test_trust.py`.

## [2.4.0] — 2026-12-29

**Minor Release — Opt-In Native `ao-exec` Scoped-Write Enforcement (`--include-exec`, Layer-2 `PreToolUse` Path/Shell Gate & Layer-3 `SubagentStop` Snapshot Audit, #80, 100% Stdlib Core)**

### Added
- **Opt-In Native `ao-exec` Compilation & Zero-Trust Verification (`scripts/host_compiler.py`, `scripts/offload.py`, `docs/specs/native-exec-scoped-write.md`, #80, PR #244)**: added `--include-exec` to `offload.py init-host <cursor|claude-code|codex>` (hard-rejected on `antigravity`, `--hook-profile subagent-only`, and `--no-hooks`) compiling cheap-model scoped-write `ao-exec` definitions (`readonly: false` on Cursor, `Edit/MultiEdit/Write/Bash` with `disallowedTools: Agent, Task` on Claude Code, `sandbox_mode = "workspace-write"` on Codex) while preserving strict `readonly=True` enforcement on all read-only native subagents (`ao-research`, `ao-review-diff`, `ao-plan`). `verify_native_agent()` validates `ao-exec` strictly under `scene=="exec"`, `access=="write"`, `trust=="scoped-write"`, host `hook_profile=="full"`, cheap model, zero project shadowing, and exact SHA-256 match.
- **Layer-2 `PreToolUse` Scoped-Write & Verification-Shell Guard (`scripts/pre_tool_guard.py`, #80, PR #244)**: enforces mandatory `Owned files:` allowlists on `ao-exec` dispatch (`[SCOPED_WRITE_REQUIRED]`), blocks wildcards, ancestor-walking symlink escapes, `.git/`/credential paths (`[SCOPED_WRITE_VIOLATION]`), and overlapping parallel `ao-exec` scopes (`[PARALLEL_WRITE_OVERLAP]`); runs per-`agent_id` enforcement before the Balanced subagent exemption across `Edit`/`MultiEdit`/`Write`/`StrReplace`/`apply_patch`, handles paired Claude Code `SubagentStart` payloads without repeated prompts, prevents parallel read-only subagents from stealing pending write scopes, and locks `ao-exec` shell commands to read-only inspection and explicit test/lint verification (blocking redirections, shell wrappers `bash -c`/`sh -c`/`pwsh -c`, dangerous env overrides `LD_PRELOAD`/`PYTHONPATH`/`NODE_OPTIONS`, write/output flags, nested `offload.py`, and `strict_*.flag` tampering).
- **Layer-3 `SubagentStop` & `PostToolUse` Snapshot Audit (`scripts/pre_tool_guard.py`, `tests/test_native_exec_80.py`, #80, PR #244)**: lazily imports `snapshot.py` (preserving zero startup overhead) to capture pre-run workspace snapshots and diff at `SubagentStop`, flagging any out-of-scope disk mutation (`[SCOPED_WRITE_VIOLATION]`) with host-appropriate response schemas and audit telemetry.

## [2.3.0] — 2026-12-29

**Minor Release — Seamless Background Auto-Upgrade, Safe Remote Plugin Auto-Updates, One-Time Post-Upgrade Notices & Local Web UI Policy Controls (#128, 100% Stdlib Core)**

### Added
- **Seamless Background Auto-Upgrade Engine (`scripts/auto_upgrade.py`, `scripts/platform_io.py`, `docs/specs/seamless-auto-upgrade.md`, #128, PR #241)**: strict-leaf `auto_upgrade.py` (AST-banned from `pre_tool_guard.py`, 0 bytes added to `runner.py`) serialized by cross-platform non-blocking `platform_io.try_file_lock` with fail-open cooldown/exponential backoff. Safely upgrades clean default-branch git checkouts (`git -c pull.rebase=false -c core.hooksPath=<empty> pull --ff-only`, skipping dirty/feature/detached/ahead/worktree trees) and standalone/symlink installs (HTTPS-only `_PinnedPeerHTTPSConnection` peer-IP SSRF/DNS-rebinding check compatible with Fake-IP TUN `198.18.0.0/15`, `SHA256SUMS.txt` verification, safe tarball extraction, atomic swap + Windows directory-symlink backup swap + rollback + interrupted-backup self-heal).
- **One-Time Post-Upgrade User Notice & Update Modes (`scripts/update_check.py`, `scripts/offload.py`, `scripts/mcp_server.py`, `scripts/doctor.py`, #128, PR #241)**: added `update_check.mode: "auto" | "notify" | "off"` (default `"notify"` for 100% backward compatibility), `AGENT_OFFLOAD_AUTO_UPDATE` env override, and `offload.py update --mode / --apply / --lang`. Combines with `restart_required` (`↻ Upgraded vX→vY on disk (restart MCP)`) without consuming while long-lived MCP lags, then surfaces a one-time bilingual `just_upgraded` notice (`✨ Upgraded vX→vY`) consumed atomically on display (`doctor`, `--json`, and `ui` polling remain read-only).
- **Safe Remote Plugin Auto-Upgrade & Web Dashboard Policy Switches (`scripts/plugin_registry.py`, `scripts/auto_upgrade.py`, `scripts/ui.py`, PR #242)**: extended `plugin_registry.update_plugin()` to update remote registry-backed plugins via `registry_cache.json` + dual SHA-256 verification while skipping `dev` plugins, refusing `yanked_security`, and NEVER silently approving `PrivilegeEscalationError`; integrated `update_check.plugins_auto_update` with independent backoff and merged core+plugin notices (`✨ Upgraded vX→vY + N plugins`); added pure-DOM, strict-nonce-CSP Auto-Upgrade Policy controls (`Auto / Notify / Off` + plugin auto-upgrade toggle + CLI `--apply` copy) backed by CSRF/Bearer-protected `POST /api/update/prefs` (keeping `/api/plugins/install|update` strictly `403 cli_only_mutation`).

## [2.2.1] — 2026-12-29

**Patch Release — DNS SSRF & Fake-IP TUN Hardening, Tarball Path-Collision Defense & Layer-2 Ratings Sync Determinism**

### Security & Fixed
- **DNS SSRF Hardening with Local Fake-IP TUN Compatibility (`scripts/plugin_registry.py`, PR #239)**: strip trailing DNS dots, block wildcard DNS reflection suffixes (`*.nip.io`, `*.sslip.io`, `*.xip.io`, `*.localtest.me`), and inspect resolved A/AAAA addresses via `socket.getaddrinfo` against loopback/private/link-local/metadata IPs (re-checked on every redirect), while allowing RFC 2544 fake-IP TUN DNS resolution (`198.18.0.0/15`, still rejected as literal IP URLs) so Clash/Surge/Mihomo users can install remote plugins seamlessly.
- **Tarball File/Directory Prefix-Collision Defense (`scripts/plugin_registry.py`, PR #239)**: pre-validate archive members against case-insensitive file/directory collisions (`a` + `a/b`) before writing and map extraction `OSError` cleanly to `PluginIntegrityError`.
- **Deterministic Layer-2 Ratings Sync & Leaf AST Gate (`scripts/sync_ratings.py`, `tests/test_architecture.py`, PR #239)**: sort votes chronologically by `(comment_created, login)` for `for_ao_version`, validate `ratings_ref` strictly under `https://github.com/<repo>/discussions/`, add `_NoRedirectHandler` + 10 MiB response cap to GraphQL fetches, and register `sync_ratings.py` in `LEAF_MODULES` + `pre_tool_guard.py` AST ban.

## [2.2.0] — 2026-12-28

**Minor Release — Wave-2 Personal Agents, Standalone Web Search, Extended Marketplace Role Packs & Layer-2 Marketplace Ratings (M4, 100% Stdlib Core)**

### Added
- **Pre-M4 Feasibility Spike (`docs/specs/plugins/pre-m4-spike-report.md`, #216, PR #234)**: audited `magpie-community/plugins`, evaluated Wave-2 Personal Agents (`official/gemini-app`, `official/muse`, `official/hark`), and selected zero-ops GitHub Discussions static aggregation (Option A) for Layer-2 Marketplace Ratings.
- **Wave-2 Personal Agents & Hark Evaluation (`JazzuLu/agent-offload-plugins@v0.2.0`, `docs/specs/plugins/hark-evaluation.md`, #217, closes #16, PR #235)**: shipped `official/gemini-app` (Interactions API Deep Research), `official/muse` (Meta Model API `/v1/responses`), and `official/pack-free-quota-personal-agents` with dual SHA-256 registry pins.
- **Magpie-Inspired Standalone Wave, Extended Role Packs & Layer-2 Ratings (`JazzuLu/agent-offload-plugins@v0.3.0`, `scripts/sync_ratings.py`, `website/src/components/PluginDetailPage.astro`, #218, PR #237)**: shipped `official/websearch` (pure-stdlib Tavily/Jina/Serper connector) and 4 declarative specialist roles (`official/role-python-core`, `official/role-security-yagni`, `official/role-dx-advocate`, `official/role-deep-research-desk`), rebuilt `registry/dist/index.json` (33 plugins), and activated zero-ops Layer-2 Marketplace Ratings (`provider: "github-discussions"`, `account_age >= 30d`, 1-user-1-vote dedup).

## [2.1.0] — 2026-12-28

**Minor Release — Tier-2 Plugin stdio JSON-RPC Runtime, Linked `needs_input` Human-Approval Resume, Plugin Dev Kit & Official Plugins Monorepo (`official/magpie-bridge` & `official/grok-bot`, M3, 100% Stdlib Core)**

### Added
- **Linked `needs_input` Resume & TTY Human-Approval Gate (`scripts/job_store.py`, `scripts/offload.py`, `scripts/mcp_server.py`, `scripts/ui.py`, #213, PR #227)**: linked parent→child job resume flow (`offload.py resume <job_id>` and MCP `offload(resume_from_job=...)` kept within `<3,600` chars at `3,496`), fail-closed TTY-only `[HUMAN_APPROVAL_REQUIRED]` gate for `approval`/`auth_login`/`captcha` (single-use `checkpoint_token` preserved on rejection; MCP restricted to `clarification`), SSRF-hardened `validate_action_url`, and pure-DOM/nonce-CSP kind-aware amber pause card in `scripts/ui.py` with POSIX single-quote command copy.
- **Leaf Tier-2 stdio JSON-RPC Runtime, Outbound Exfil Guard & Slash-Safe Routing Scores (`scripts/plugin_rpc.py`, `scripts/handoff.py`, `scripts/routing_scores.py`, #214, PR #228)**: strict-leaf `plugin_rpc.py` (`platform_io` + stdlib only, AST-banned from `pre_tool_guard.py`) featuring `env={}` allowlist isolation, verify-on-exec `tree_sha256`, interpreter & script containment, 5-method `PipeStreamPump` JSON-RPC 2.0 (`handshake`/`discover`/`dispatch`/`resume`/`cancel` + `progress`), and Win32-safe sidecar `.lock` circuit breaker; caller-side outbound exfil guard (`--allow-external`, hardlink/`>2 MiB`/secret regex) + inbound nonce `handoff_capsule`; slash-safe `~`-encoded `plugin:<encoded_id>/<target>` keys in `routing_scores.py`.
- **Plugin Dev Kit & Pre-M3 Research Spike (`scripts/plugin_devkit.py`, `scripts/offload.py`, `docs/specs/plugins/pre-m3-spike-report.md`, #215, PR #229)**: strict-leaf `plugin_devkit.py` shipping `offload.py plugin scaffold <connector|role|pack> <name>` (symlink-safe), `plugin validate <dir> --conformance` (offline static + live isolated stdio JSON-RPC & canary-secret leak suite across `result`, `progress_events`, and `stderr`), and read-only `plugin doctor [<id>]` (`record_breaker=False`, checks yank/tamper even on disabled plugins).
- **Official Plugins Monorepo & Verified Tarball Install (`scripts/plugin_registry.py`, `registry/`, #215, PR #230)**: launched standalone [`JazzuLu/agent-offload-plugins`](https://github.com/JazzuLu/agent-offload-plugins) (`v0.1.0`) shipping `official/magpie-bridge` & `official/grok-bot` (keeping core 100% vendor-agnostic), added monorepo `github:owner/repo//subdir@<40-hex-sha>` ref parsing + dual SHA-256 (`archive_sha256` + `tree_sha256`) HTTPS release tarball extraction with SSRF/zip-bomb/Manifest-ID-substitution defenses, and promoted both official connectors to `preview` in the Marketplace.

## [2.0.0] — 2026-12-27

**Major Release — Plugin Micro-Kernel, Bilingual Plugin Marketplace, Local Plugins Center, Thin Dispatcher & 8-Role Multi-Role Review Committee (M1 + M2, 100% Stdlib, 100% v1.x Compatible)**

### Added
- **Plugin Registry, Lockfile & CLI Lifecycle (`scripts/plugin_registry.py`, `scripts/offload.py`, #207)**: strict-leaf `plugin_registry.py` (`platform_io` only) with `ao-plugin.json` schema validation, full-tree SHA-256 `plugins-lock.json` verify-on-exec & symlink/hardlink rejection, AST hot-path ban keeping `pre_tool_guard.py` `<20ms`, `offload.py plugin` lifecycle (`list`/`search`/`info`/`on`/`off`/`preset`/`add`/`rm`/`dump`/`validate`), and uninstaller `--purge` integration.
- **Canonical Typed Registry & Bilingual Marketplace (`registry/`, `scripts/build_registry.py`, `scripts/sync_docs_ssot.py`, `website/`, #208, #209)**: 23 canonical `builtin/*` + `official/*` typed manifests, deterministic compiler & CI gate, `.mcpb` inclusion, bilingual Public Plugin Marketplace (`/plugins/` & `/zh/plugins/`), and 10 SSOT plugin reference docs.
- **CSP-Hardened Local Plugins Center (`scripts/ui.py`, #210)**: per-request cryptographic nonce CSP, zero inline `onclick=` handlers, `textContent`-safe DOM rendering, local built-in role/plugin toggles, and CLI-gated install modal.
- **Manifest-Derived Connectors/Hosts & Thin Transport Dispatcher (`scripts/backends.py`, `scripts/host_compiler.py`, `scripts/runner.py`, `scripts/mcp_server.py`, `scripts/sync_docs_ssot.py`, #211)**: derived `KNOWN_BACKENDS`/`SUPPORTED_HOSTS` and pure-stdlib portal matrices from `registry/plugins/builtin/*.json`, added integrity-verified `resolve_transport_dispatch()` supporting `plugin:<id>` (fail-closed on lockfile path escape, SHA mismatch, and Tier-2 `stdio-rpc` until M3), relaxed MCP `backend` schema within `<3,600` chars (`3,460`), kept `runner.py <= 130KB` on both LF & Windows CRLF (extracting budget/session-gc helpers into `budget.py`/`job_store.py`), and fixed both `grok` SSOT drift sites (`--permission-mode plan` & `OFFLOAD_BACKEND` EN/ZH docs).
- **8-Role Built-in Role Pack & Shared-Round Multi-Role Committee (`scenes/ux-ui-review.md`, `scripts/scenes.py`, `scripts/council.py`, `scripts/offload.py`, #212)**: added `builtin/ux-ui-reviewer` (`ux-ui-review`) with full EN/ZH portal parity, `--role` CLI alias & `plugin off` enforcement, `builtin/pack-spec-review` (`architect`, `plan-checker`, `code-reviewer`, `ux-ui-reviewer`), and shared-round multi-role `council.py` (`--roles` / `--pack`, 1 round increment per committee pass under hard cap `max_rounds=2`, heterogeneous `review_pool` cycling, and strict `access=read && trust=read` guard).

### Fixed
- **Preserve `guard_policy.json` During State-Dir TTL Pruning (`scripts/platform_io.py`, #202, #204)**: exempt exact `guard_policy.json` from `guard_*.json` lazy GC while keeping stale session guard pruning intact.
- **Per-Role Active Backend Filtering (`scripts/role_pool.py`, #203, #205)**: retain active `backends.<name>` fallback targets for any role without a configured `role_pool` so degraded warnings are not silently suppressed.
- **Deterministic Stats Window Test (`tests/test_agent_offload.py`, #223)**: anchor `test_stats_windows_corrupt_lines_and_cli_json` to local noon to eliminate midnight boundary flakes.

## [1.14.3] — 2026-12-26

**Patch Release — Antigravity Subagent Guard Detection, Timeout/Cooldown Defaults, `check-plan` Positive Scoring, State-Dir Lazy GC & Active-Target Degraded Filtering**

### Fixed
- **Antigravity Subagent Context Detection (`scripts/pre_tool_guard.py`, #191, #200)**: detect Antigravity subagent payloads using camelCase keys (`subagentId`/`parentConversationId`/`agentName`) and scoped subagent environment markers so host-native subagent calls are recognized consistently without false-blocking.
- **`SceneSpec.default_timeout` AttributeError & Default Outage Cooldown (`scripts/scenes.py`, `scripts/runner.py`, `scripts/role_pool.py`, `scripts/routing_scores.py`, #192, #196)**: resolve `SceneSpec.default_timeout` cleanly without raising `AttributeError` and enable availability outage cooldown by default so repeated transient failures cool down automatically.
- **`check-plan` Structure Recognition & Verified-Citation Positive Scoring (`scripts/routing_scores.py`, `scripts/runner.py`, `scripts/snapshot.py`, #193, #197)**: recognize valid `check-plan` output structure and verified repository citations so passing `check-plan` runs earn positive routing score updates instead of stagnating.
- **State-Dir Forwarding & Lazy GC for Stale State Files (`scripts/platform_io.py`, `scripts/runner.py`, #194, #198)**: forward `state_dir` into `touch_last_offload_marker()` and perform bounded lazy garbage collection of stale marker/guard state files so state directories do not grow unboundedly.
- **Active-Target Filtering for Degraded Routing Warnings (`scripts/doctor.py`, `scripts/role_pool.py`, `scripts/setup_wizard.py`, #195, #199)**: filter degraded routing score warnings in `offload.py doctor` and `offload.py show` to targets currently configured in active `role_pool` / `route_groups`, eliminating noisy warnings from retired buckets.

## [1.14.2] — 2026-12-25

**Patch Release — Full-Codebase Security, Budget, KV-Cache, Canary, MCP & Cross-Platform Hardening**

### Fixed
- **Tune Allowlist & Recursive Nested Security Key Enforcement (`scripts/routing_tune.py`, #187, #188)**: enforce `ALLOWED_TUNE_ROOTS` unconditionally (closing allowlist bypass via security-sensitive fragments) and recursively scan nested dicts/lists (fail-closed above depth 12) for `_SECURITY_SENSITIVE_FRAGMENTS`.
- **Symlink Escape & Read-Only Shell Guard Hardening (`scripts/pi_guard_ext.ts`, `scripts/acp_client.py`, `scripts/pre_tool_guard.py`, #187, #188, #189)**: walk up existing ancestors in `safeRealpath` so non-existent files inside symlinked directories cannot escape `cwd` / `writeScope` / sensitive-path guards; harden read-only bash/ACP/Strict-Lead checks against fd redirections (`1>`, `&>`), bare `tee`, `git -C ... <mutating>`, wrapper prefixes (`env`/`xargs`), heredocs, and `git branch` write flags (`-d/-D/-m/-M/-c/-C/-f/-u`, bundled short flags like `-Df`/`-mf`, `--set-upstream-to`, `--unset-upstream`, `--edit-description`) consistently across all three guards while keeping benign `2>&1` / `2>/dev/null` / `1>&2` and read-only `git branch` listing intact.
- **Strict Budget Locking & Zero-Estimate Floor (`scripts/budget.py`, #187, #188)**: switch `_budget_lock` to strict exclusive locking (`fail_open=False`) and enforce the reservation floor (`>= DEFAULT_RESERVE_USD`) under hard USD caps even when callers pass `estimated_usd=0.0`.
- **KV-Cache Dirty-Tree Fingerprinting, Rename Source Tracking & Canary Probation (`scripts/prompt_cache.py`, `scripts/snapshot.py`, `scripts/routing_scores.py`, #187, #188, #189)**: include `snapshot["entries"]` status codes in `dirty_fp`, preserve rename source paths with standard porcelain `"D "`/`" D"` codes, and stop resetting canary probation counters (`demoted_skips` / `demoted_since_ts`) on external availability outages (`429`/5xx).
- **MCP Cancellation, Dashboard Update Wiring, Install/Uninstall & Prompt Alignment (`scripts/mcp_server.py`, `scripts/council.py`, `scripts/ui.py`, `scripts/update_check.py`, `scripts/install.ps1`, `scripts/uninstaller.py`, `scripts/check_release.py`, `scenes/fact-check.md`, `rules/AGENTS.md`, #187, #188)**: forward `cancel_event` into `council.run_council_review` and prune completed stdio `futures`; pass startup `RUNNING_VERSION`/`LAUNCH_ROOT` + `trigger_async="thread"` in Dashboard; resolve relative `Location` redirects and fall through `HEAD` -> `GET` on `invalid_redirect_tag`; honor `-DryRun` and `AGENT_OFFLOAD_REPO_URL` in `install.ps1`; surface corrupt host JSON errors (`ok: False`) in `uninstaller.py`; guard `check_release.py --install-hook` against clobbering unrelated `pre-push` hooks without `--force`; add untrusted-web-data boundary to `scenes/fact-check.md`; align `rules/AGENTS.md` to `<=120` lines.

## [1.14.1] — 2026-12-24

**Patch Release — Scene-to-`role_pool` SSOT (`review_pool` Wiring), Warn-Mode Degraded Surfacing & One-Step `route_groups` Migration**

### Fixed
- **Canonical Scene-to-`role_pool` SSOT & `review_pool` Wiring (`scripts/role_pool.py`, `scripts/runner.py`, `scripts/council.py`, #182, #184)**: added leaf `role_for_scene()` (`fast` -> `fast`, `review-diff`/`check-plan`/`independent-plan` -> `review_pool` with automatic `worker` fallback when empty, others -> `worker`), wired `runner.py` (with explicit `--backend` `review_pool->worker` fallback and `_route_group_def` metadata propagation onto `OffloadResult`), audited `review_pool` in `audit_fallback_readiness()`, and preserved full `route_group` metadata in `council.py`.
- **Actionable `quality_demotion="warn"` & Degraded-Bucket Observability (`scripts/role_pool.py`, `scripts/doctor.py`, `scripts/setup_wizard.py`, #183, #185)**: `select_fallback_candidates()` now surfaces `[QUALITY_WARN: ...]` on `demoted_tag` and `skipped_notes` when the primary is `degraded` (without swapping), and `doctor` (`check_degraded_routing_scores`) + `offload.py show` surface degraded `(target, scene)` buckets with remediation hints.
- **One-Step `route_groups` Migration (`scripts/offload.py`, `scripts/setup_wizard.py`, `scripts/role_pool.py`, #183, #185)**: added `offload.py setup --migrate-groups [--write]` via pure `build_route_group_migration()` to register unmigrated gateway group aliases and rewrite matching `role_pool` entries to `group:<id>` idempotently and collision-safely.

## [1.14.0] — 2026-12-23

**Minor Release — Routing v2 Hardening: Unified Safety Gate, Multi-Harness Observability, `route_groups` UX & Cold-Path Dynamic Price Sync**

### Added
- **Unified Model Policy & 2-Tier Safety Gate (`scripts/guard_policy.py`, #173)**: consolidated `parse_model_ref()` (tag preservation, exact-first lookup before date stripping, GUI display-label normalization), token-anchored `infer_model_family()` (`strict_verified=True` ignores `model_overrides.family`/`family_hint`/`local`), and unified 2-tier flagship/cheap gates (`_HARD_FLAGSHIP_TOKENS` + `_FLAGSHIP_STEMS` + `_EXPLICIT_CHEAP_EXCEPTIONS` + `_CHEAP_SUBAGENT_TOKENS`) across `backends.py`, `pre_tool_guard.py`, `host_compiler.py`, `catalog.py`, and `council.py`.
- **Zero-Dep Opt-In Price Sync (`scripts/catalog_sync.py`, #176)**: new strict leaf (`platform_io` only, excluded from `pre_tool_guard.py`) with `offload.py catalog sync [--source openrouter|models.dev|all]` & `catalog status`, HTTPS/16MB/bounds guards, explicit-`:free` anti-bypass, atomic preservation on partial failure, and `OFFLOAD_OFFLINE=1` zero-network degradation.
- **Honest `unpriced` Accounting & Fail-Closed USD Cap (`scripts/audit.py`, `scripts/budget.py`, `scripts/i18n.py`, #176)**: unpriced runs emit `cost_status="unpriced"`, `worker_cost_usd=None`, `est_saved_usd=None`, `metered=False`, render `unpriced · shielded≈Nk tok` in receipts, and charge fail-closed `unpriced_reserve_usd` / enforce `max_unmetered_runs` (with unmetered in-flight accounting) under active USD hard caps.
- **`route_groups` UX Closure, `model_overrides` & Cold-Path EWMA Diagnostics (#175)**: `route_groups.<id>.billing` top precedence, `quota_pool` SPOF + inherited `base_url`, `setup_wizard`/`show`/`doctor`/`inventory`/`ui` surfacing, `--gray` bucket isolation (`scene@gray`), persistent `drift_alert`, and additive `SCHEMA_VERSION = 1` EWMA diagnostics (`ewma_duration_ms`, `ewma_cost_usd`, `ewma_cache_hit_pct`, `near_timeout_rate`, `unpriced_runs`).
- **Persistent Flagship-Leak Circuit Breaker & `scores unblock` (`scripts/routing_scores.py`, `scripts/role_pool.py`, `scripts/offload.py`, #173)**: blocks leaking targets and same-`(backend, base_url)` siblings persistently without wiping historical Beta scores.

### Fixed
- **Multi-Harness Observability & Adapter Boundaries (#174)**: unified `resolved_model` & `reasoning_tokens` extraction across `grok`/`claude`/`gemini`/`api`/`codex`/`kimi` (all success/error/timeout/stall paths); explicit opacity (`resolved_model_observable=False`) for echoed/opaque gateway aliases; `opencode --standalone` default fixing 30s daemon hangs; `pi` `totalFromProvider: false` synthetic-cost rejection; `grok` headless MCP guard + `headless_mcp_permission_blocked` (`config`) classifier.
- **Scoring, Canary, Rework, Outage & Council State Machines (#173, #175)**: unified `group:<bk>/<id>` keys; pure read-only `select_fallback_candidates()` + post-dispatch Canary (`demoted_skips >= 10` or `7d`); evidence-graded review scoring (`Δα=+0.35` clamped `<= 79.9` without unlock); crash-safe `os.replace()` rework rotation; shared outage needle table (`zero_progress_hang`/`cli_crash` + exponential backoff with `Retry-After`); post-run `verify_council_family_diversity()` enforcement; fixed `offload.py feedback` missing `read_audit_events` import + `group_id`/`is_gray` routing; stopped auto-flooring uncatalogued `*fast*` workers to `band="fast"`.
- **Cold-Path High-Price Guardrail & `runner.py` Size Budget (#173–#176)**: `[HIGH_PRICE_MODEL_WARNING]` TTY/depth gate in `routing_tune.py`; dynamic `reference_brain_model` pricing; cumulative `scripts/runner.py` reduction (`126,516 B` → `124,661 B`, `-1,855 B`), `rules/AGENTS.md` zero growth (`2,199 chars`), 372/372 unit tests green.

---

## [1.13.1] — 2026-12-23

**Patch Release — `setup --bind` Fix, Measured v1.13.0 Benchmarks & CI Queue Reliability**

### Fixed
- **`runner.run_setup()` billing kwargs forwarding (`scripts/runner.py`, #169/#170)**: forwarded `brain_billing` and `worker_billing` kwargs so `offload.py setup --bind` works cleanly.
- **Release verify matrix (`release.yml`, #171)**: switched tag publish verification to `ubuntu` + `windows` to avoid GitHub macOS arm64 queue starvation blocking tag publishes (PR `test.yml` retains macOS).

### Changed
- **Bilingual portal & docs benchmarks (`website/`, README, SSOT FAQ, #171)**: updated the bilingual portal (https://agentoffload.dev), OG card, README and SSOT FAQ to measured v1.13.0 A/B benchmarks (93.2% overall / 96.5% warm native-harness KV hit on `grok-4.7-build-fast`, -79.8% uncached, -40.1% cost).

---

## [1.13.0] — 2026-12-22

**Minor Release — Worker KV Cache & Latency Optimization Engine, Native Grok Build CLI Backend & Token Accounting Fix**

### Added
- **Worker KV cache (90%+) & latency optimization engine (`scripts/prompt_cache.py` leaf module, `benchmarks/cache_bench.py`, #162/#166)**: byte-stable static `sys_prompt` with an append-only user envelope, 270s short-TTL warm session reuse with exclusive lease and dirty-tree/HEAD invalidation, bounded redacted Round-1 review-diff preload, Anthropic `cache_control` + OpenAI `prompt_cache_key`, and `cache_sticky` soft-ordering.
- **First-class native Grok Build CLI (`grok`) worker backend adapter (#163/#167)**: allows `grok-4.7-build-fast` while blocking flagship `grok-4.7`, `--permission-mode plan` + tool allowlist + `--prompt-file` spill + native `--resume`; live A/B benchmark 93.2% overall / 96.5% warm KV cache hit, -79.8% uncached input, -40.1% cost. Also added cross-host Stop hook feasibility verdict (`docs/specs/stop-hook-feasibility.md`).

### Fixed
- **Codex/Kimi/Gemini inclusive-input token double-counting normalization (#162/#166)**: normalized inclusive input token reporting so cached input is not double-counted across these backends.

---

## [1.12.3] — 2026-12-22

**Patch Release — Restored Mandatory Brain Receipt Rule, Closed `python3` `shell_explore_burst` Bypasses & Custom Domain Portal**

### Fixed
- **Mandatory Brain receipt / direct-tag rule restored (`rules/AGENTS.md`, `#161`/`#164`)**: re-instated the Brain receipt & direct-tag guardrail with an architecture regression contract and structural hook manifest checks so receipt handling cannot silently regress.
- **Exploratory `python3 -c` / heredoc `shell_explore_burst` bypasses closed (`scripts/pre_tool_guard.py`, `scripts/pi_guard_ext.ts`, `#161`/`#164`)**: exploratory `python3 -c` and heredoc invocations are now classified as exploration, plus a Windows `posix=False` bash wrapper quoting fix.

### Changed
- **Bilingual portal custom domain & docs polish (`website/`, `scripts/sync_docs_ssot.py`, `#159`/`#160`)**: migrated the bilingual docs portal to `https://agentoffload.dev`, shipped widescreen layout polish, pinned copy button, full-width FAQ, and complete Chinese docs.

---

## [1.12.2] — 2026-12-22

**Patch Release — Clearer Chinese `主脑省≈` Receipt Copy & PorscheChalk Portal Polish**

### Fixed
- **Chinese `⚡ AO:` v2 receipt & `stats` copy (`scripts/i18n.py`, `docs/specs/routing-intelligence.md`, `tests/test_receipt_v2.py`, PR #157)**: refined Chinese `屏蔽≈` to `主脑省≈` to match `主脑直办`/`主脑接管` terminology clearly while keeping English `shielded≈` unchanged for parser stability.

### Changed
- **Portal v2 polish (`scripts/sync_docs_ssot.py`, `website/`, PR #156)**: applied PorscheChalk palette, centered 4-quadrant 2×2 crosshair, hybrid desktop/mobile horizontal scroll UX, and expanded bilingual user docs.

---

## [1.12.1] — 2026-12-22

**Patch Release — Async `⚡ AO` Receipts, Default Localized v2 Receipts, Parallel Burst Coalescing, Zero-Verdict `max_rounds` Rollback & Style A Portal v2**

### Fixed
- **Async `offload.py result` `⚡ AO:` receipt, guardrail telemetry & basename path checks (`scripts/jobs.py`, `scripts/job_store.py`, `scripts/pre_tool_guard.py`, `scripts/snapshot.py`, `#151` PR #152)**:
  - Persist and emit the trailing `⚡ AO:` receipt block in both CLI `offload.py result <job_id>` and `--json` (`receipt` field), matching sync `offload.py run`.
  - Record `audit.jsonl` guardrail telemetry on `shell_explore_burst`, `edit_burst`, and `l0_drift` denies (matching `context_rot_nudge`).
  - Delegate `verify_cited_paths()` to leaf `scripts/snapshot.py` with bounded workspace basename lookup so bare citations like `runner.py:42` resolve cleanly without false `[UNVERIFIED_PATH]` alarms while preserving symlink containment and line-range checks.
- **Routing dogfooding fixes — zero-verdict `max_rounds` rollback, parallel burst coalescing, default v2 auto-localized receipts & pre-wrap thinking downgrade (`scripts/runner.py`, `scripts/council.py`, `scripts/pre_tool_guard.py`, `scripts/i18n.py`, `scripts/pi_guard_ext.ts`, `scripts/doctor.py`, `scripts/offload.py`, `#150` PR #153)**:
  - Roll back `rounds.json` via `decrement_round()` on canceled, zero-verdict timed-out, empty-error, and all-failed council runs so aborted runs no longer exhaust the `max_rounds=2` budget.
  - Set bucket-level `edit_burst_acked_at` / `read_burst_acked_at` immediately on the first 1-time soft nudge so parallel tool batches in the same turn are not all denied together.
  - Promote default `receipt.style` from `v1` to `v2` (explicit `v1` opt-out preserved) with `--lang` propagation, CJK content-language auto-detection (`prompt` + output), and localized `⚠ 建议运行 'offload tune'` hints.
  - Proactively dial down thinking (`low`/`minimal`) at `isPreWrap` (`[WRAP_UP_SOON]`) in `pi_guard_ext.ts` and surface `review_pool` / `offload.py tune` hints in `doctor`.

### Changed
- **Bilingual Portal v2 redesign (`scripts/sync_docs_ssot.py`, `website/`, `#148` PR #149)**: replaced `scripts/build_portal.py` with Astro + Starlight + Pagefind bilingual docs portal, GSAP scroll/SVG motion, interactive 2×2 routing matrix, and zero-dep `sync_docs_ssot.py` SSOT + SEO/AEO pipeline.
- **Standardized bug report template (`.github/ISSUE_TEMPLATE/bug_report.yml`, `CONTRIBUTING.md`, `#150` PR #153)**: require both Runtime Environment (OS, host/orchestrator) and Brain/Worker model fields on all bug reports.

---

## [1.12.0] — 2026-12-21

**Minor Release — Zero-Dependency Bilingual GitHub Pages Portal & Automated CI SSOT Sync**

### Added
- **Zero-dependency bilingual GitHub Pages portal (`scripts/build_portal.py`, `tests/test_portal.py`, `#17` PR #146)**: pure Python 3.10+ stdlib leaf generator compiling 10 deterministic EN/ZH pages (Home, Docs, 2×2 & Compatibility Matrix, Changelog, Roadmap) directly from repo SSOTs (`plugin.json`, `server.json`, `CHANGELOG.md`, `ROADMAP.md`, `SKILL.md` §2×2, `docs/routing-baseline.md`, `scenes/*.md`, `agents.json`, `hooks/`, `docs/assets/*.png`) with Linear/Geist Dark/Light theme, interactive quickstart tabs, live matrix/changelog filters, XSS-safe Markdown rendering, and fail-closed `--check` verification (`https://jazzulu.github.io/agent-offload/`).
- **Automated GitHub Pages & PR CI sync (`.github/workflows/pages.yml`, `.github/workflows/test.yml`, `#18` PR #146)**: official OIDC `actions/deploy-pages@v4` deployment on every `main` merge and `v*` tag release (zero `gh-pages` branch noise, zero Node/pip lockfiles), plus 4-platform PR `build_portal.py --check` gating and `.mcpb` runtime bundle exclusion (`scripts/build_mcpb.py`).

---

## [1.11.2] — 2026-12-21

**Patch Release — Pure CLI-First Root Plugin (Zero Idle MCP Spawns), Opt-In MCP Template & Antigravity Uninstaller Alignment**

### Changed
- **CLI-First default root plugin (`docs/templates/mcp_config.json`, `scripts/install.sh`, `scripts/install.ps1`, `README.md`, `README.zh-CN.md`, `#142` PR #144)**: moved repository-root `mcp_config.json` to a non-auto-loaded reference template at `docs/templates/mcp_config.json` (with `~/.local/share/agent-offload/scripts/mcp_server.py` added to its portable locator). Default plugin checkouts/symlinks now activate `rules/AGENTS.md`, `skills/agent-offload/SKILL.md`, and `hooks.json` (`pre_tool_guard.py`) with **0 idle `mcp_server.py` processes** and **0 MCP schema token tax** while keeping `--mode mcp`, `offload.py setup` snippets, Official MCP Registry `.mcpb` (`build_mcpb.py`), and Claude Code Marketplace (`.claude-plugin/plugin.json`) fully supported.
  - **Migration note (Antigravity plugin-symlink MCP users upgrading from `<= v1.11.1`)**: if you explicitly rely on MCP tools rather than CLI-First, paste the `mcpServers` snippet from `python3 scripts/offload.py setup` (or `docs/templates/mcp_config.json`) into `~/.gemini/config/mcp_config.json` (or `~/.gemini/antigravity/mcp_config.json`) and restart your host session.

### Fixed
- **Antigravity MCP uninstaller alignment (`scripts/uninstaller.py`, `tests/test_uninstaller.py`, `#142` PR #144)**: `offload.py uninstall --host antigravity` now surgically removes `agent-offload` from both `~/.gemini/antigravity/mcp_config.json` and `~/.gemini/config/mcp_config.json` while preserving unrelated MCP servers.

### Documentation
- **Wrap-up KV-cache guidance & LINUX DO community link (`README.md`, `README.zh-CN.md`, PR #143)**: documented why switching Brain models mid-session for wrap-up tasks breaks prefix KV cache and added the LINUX DO community link.

---

## [1.11.1] — 2026-12-18

**Patch Release — Bilingual README Alignment, Fresh Desensitized Dashboard Screenshots, Dynamic Web UI Badge & Mechanical Release-Gate Hardening**

### Fixed
- **Bilingual README & Web UI screenshot alignment (`README.md`, `README.zh-CN.md`, `scripts/ui.py`, `docs/assets/dashboard.png`, `docs/assets/dashboard-zh.png`, PR #140)**: replaced stale `v1.9.2` inline prose & `v1.4` dashboard screenshots with current v1.11 highlights and fresh 100% synthetic EN/ZH dashboard screenshots; `scripts/ui.py` now reads its header badge version dynamically from `plugin.json`.
- **Hardened mechanical release gate (`scripts/check_release.py`, `tests/test_release.py`, PR #140)**: `verify_docs_sync()` now mechanically blocks stale inline `Current version` / `当前版本` prose, stale roadmap `shipped:` / `已交付` upper bounds, missing or stale versioned (`dashboard-v\d+`) screenshot paths in both READMEs, and hardcoded version literals in `scripts/ui.py`.
- **Windows 15.6ms timer granularity race (`scripts/platform_io.py`, `scripts/pre_tool_guard.py`, PR #140)**: `touch_last_offload_marker()` now writes a unique monotonic token so MCP/CLI burst resets work deterministically even within the same Windows coarse timer tick.

---

## [1.11.0] — 2026-12-18

**Minor Release — Routing Intelligence, Empirical Beta Scoring, First-Class `route_groups`, Systematic Fallback, Transparent v2 Receipts & Cold-Path `inventory`/`tune`**

### Added
- **Canonical Routing Intelligence Spec & 4-Band Capability Baseline Rubric (`docs/specs/routing-intelligence.md`, `docs/routing-baseline.md`, `#130` PRs #133, #134)**: audited end-to-end architecture specification (hardened via independent cross-family adversarial review) formalizing the 2×2 X/Y routing coordinate system, cold/hot separation, empirical Beta posterior scoring, virtual route groups, systematic two-class fallback, transparent echo relay, and cold-path tuning.
- **2×2 Anti-Hoarding Guards & Fast Lazy Hook Startup (`scripts/pre_tool_guard.py`, `scripts/platform_io.py`, `scripts/mcp_server.py`, `scripts/runner.py`, `rules/AGENTS.md`, `skills/agent-offload/SKILL.md`, `tests/test_routing_guards.py`, `#130` PR #136)**: cross-platform `classify_shell()` (POSIX/PowerShell/cmd/Codex argv + depth-2 wrapper unwrapping), `shell_explore_burst`, edit-only `l0_drift` with `edit_burst` deduplication, lockless `last_offload_<sha>.ts` MCP/CLI reset markers, Tier-0 `AGENT_OFFLOAD_DEPTH` recursion exemption preserving immutable security floors, and lazy `backends`/`host_compiler` imports enforced by CI (`rules/AGENTS.md` kept at `2,152 <= 2,200` chars).
- **Readable & Localized `⚡ AO:` v2 Receipts, Telemetry Switches & Batch Single-Receipt Fix (`scripts/i18n.py`, `scripts/runner.py`, `scripts/audit.py`, `scripts/setup_wizard.py`, `scripts/offload.py`, `tests/test_receipt_v2.py`, `#129` PR #135)**: declarative `receipt` (`style: v1|v2` default `v1`, `mode: compact|verbose`, `lang: auto|en|zh`, `show_score`, `redact_targets` default `true`) and `telemetry` (`local_learning: true`, `community_opt_in: false`) config switches; `include_receipt=False` fixing `N+1` batch receipts; `run=<id>` footer; hook-observed direct tool-call ratio in `stats` (honest `n/a` under `subagent-only`); and `show` visibility.
- **Empirical Beta Posterior Scoring Engine, Top-Level `route_groups` & Systematic Fallback (`scripts/routing_scores.py`, `scripts/role_pool.py`, `scripts/catalog.py`, `scripts/council.py`, `scripts/offload.py`, `tests/test_routing_scores.py`, `tests/test_route_groups_fallback.py`, `#131` PR #137)**: strict leaf `routing_scores.py` (14-day decayed Beta posterior, `n_eff >= 5` confidence gate, `scene@gray` split, anti-rubber-stamp review scoring, `host_native` exclusion, lockless `routing_events.jsonl` rework folding, corrupt quarantine & forward-compat read-only mode); fail-closed top-level `route_groups` with `"group:<id>"` references, `forbidden_models` absolute precedence, `[FLAGSHIP_LEAK_DETECTED]` runtime enforcement, 30% decayed-share drift detection, honest `--council` `[COUNCIL_FAMILY_UNVERIFIED]` checks; two-class Fallback (Class A availability cooldowns + same-gateway skip + scene/tool floors vs. Class B opt-in `auto_same_tier` demotion with 10-run canary recovery); plus `offload.py scores` and `offload.py feedback`.
- **Cold-Path Sanitized Inventory & CAS/TTY-Gated Config Tuning (`scripts/routing_tune.py`, `scripts/offload.py`, `tests/test_inventory_tune.py`, `#132` PR #138)**: offline deterministic `offload.py inventory --json` (prompt-injection sanitization into `"untrusted_data"`, URL secret redaction, Fallback Readiness SPOF diagnostics) and fail-closed `offload.py tune --validate|--apply|--rollback` (strict corrupt-config refusal, `base_config_sha256` CAS guard, `source: user` pin protection, TTY + `AGENT_OFFLOAD_DEPTH=0` security-key gate, and timestamped `0o600` backups).

---

## [1.10.0] — 2026-12-16

**Minor Release — Subscription Quota UX, In-Run Stall Guard, Attribution Funnel, Host-Native Upgrades & One-Click Uninstall**

### Added
- **In-run worker stall & repeat-failure loop guard (`scripts/pi_guard_ext.ts`, `scripts/stream_parser.py`, `scripts/runner.py`, `scripts/audit.py`, `rules/AGENTS.md`, `tests/test_stall_guard.py`, `#108` PR #123)**: detects consecutive identical tool+normalized-error failures (default `N=3`) and zero-progress repeated non-write calls (default `M=4`) without false-firing on slow commands, sliced reads, distinct grep patterns, or literal marker quotes; escalates cleanly via `[STALL_DETECTED: ESCALATE_TO_BRAIN]` while preserving read-only checks and dirty worktrees.
- **Subscription/free billing modes for Brain & workers + low-ROI signals (`scripts/catalog.py`, `scripts/role_pool.py`, `scripts/setup_wizard.py`, `scripts/offload.py`, `scripts/audit.py`, `scripts/runner.py`, `scripts/ui.py`, `scripts/i18n.py`, `scenes/exec.md`, `rules/AGENTS.md`, `tests/test_billing_and_low_roi.py`, `#109` PR #124)**: optional `billing: "subscription" | "free" | "api"` on both Brain reference and individual worker/role-pool bindings (`--brain-billing`, `--worker-billing`, interactive wizard, `show`), quota-first receipts/stats/Web UI leading with `shielded_tokens` & flagship calls offloaded, anti-double-planning `exec` guidance, and non-blocking `low_roi` signals.
- **Per-scene & task-chain attribution funnel (`scripts/audit.py`, `scripts/offload.py`, `scripts/runner.py`, `scripts/ui.py`, `scripts/i18n.py`, `tests/test_attribution_funnel.py`, `#110` PR #125)**: `offload.py stats --breakdown [--json]` and zero-dependency pure HTML/CSS/SVG **Scene Attribution Funnel** + **Task Chains** view/drawer (`session_key` / `handoff_from` union-find grouping) with Dark/Light mode and full EN/ZH parity.
- **Safe one-click uninstall (`scripts/uninstaller.py`, `scripts/offload.py`, `scripts/install.sh`, `scripts/install.ps1`, `scripts/i18n.py`, `tests/test_uninstaller.py`, `#115` PR #120)**: `offload.py uninstall [--dry-run] [--purge] [--host ...] [--yes]` plus `install.sh --uninstall` and `install.ps1 -Uninstall` with surgical hook/agent cleanup, `.bak` backups, dev git checkout protection, and fail-closed non-TTY safety.
- **Per-scene cheap model overrides in `init-host` (`scripts/host_compiler.py`, `scripts/offload.py`, `scripts/setup_wizard.py`, `scripts/doctor.py`, `tests/test_host_compiler.py`, `#112` PR #121)**: repeatable `--scene-model <scene>=<model>` for cross-family native review (`ao-research` vs `ao-review-diff`), strict cheap-model & duplicate validation, and multi-host policy unioning.
- **Low-latency `--hook-profile subagent-only` & `--dry-run` in `init-host` (`scripts/host_compiler.py`, `scripts/offload.py`, `tests/test_host_compiler.py`, `#113` PR #122)**: skip `PreToolUse` hook registration on Cursor/Claude Code/Codex for high-frequency Windows/AV workflows while keeping `SubagentStart` guardrails active, plus zero-write `--dry-run` preview with cross-OS LF SHA-256 parity.
- **Documentation & official multi-model recipes (`README.md`, `README.zh-CN.md`, `skills/agent-offload/SKILL.md`, `#107` PR #118)**: documented mid-session `effort`-switch Prefix KV-Cache invalidation, official Recipes A & B, and explicit non-goal against consumer web-chat reverse proxies.

### Changed
- **`scripts/runner.py` architectural decomposition (`scripts/stream_parser.py`, `scripts/setup_wizard.py`, `scripts/worktree.py`, `scripts/job_store.py`, `tests/test_architecture.py`, `#114` PR #119)**: extracted 3 focused leaf modules, reduced `scripts/runner.py` from `168 KB` to `~124 KB`, and added an enforced `RUNNER_MAX_BYTES = 130_000` architecture gate.

---

## [1.9.3] — 2026-12-16

**Patch Release — Cursor User Rules Flow & Opt-In `--project-rules`**

### Fixed
- **Cursor rule loading (`scripts/host_compiler.py`, `scripts/offload.py`, `scripts/doctor.py`, `docs/specs/native-subagent-offload.md`, `tests/test_host_compiler.py`, `#111` PR #116)**: stopped writing `~/.cursor/rules/agent-offload.mdc` by default (which Cursor does not auto-load); `init-host cursor` now outputs a ready-to-paste **Cursor Settings -> Rules -> User Rules** block (also available standalone via `offload.py init-host cursor --print-user-rules`), adds opt-in `--project-rules <repo>` for workspace `<repo>/.cursor/rules/agent-offload.mdc` with `rule_sha256` `.bak` protection on mode switch, cleans up stale AO-managed home `.mdc` files without touching unmanaged user files, and surfaces Cursor legacy warnings & User Rules reminders in `offload.py doctor`.

---

## [1.9.2] — 2026-12-16

**Patch Release — Automated Official MCP Registry OIDC Publishing & CI Stability**

### Added
- **Automated Official MCP Registry OIDC publishing (`.github/workflows/publish-mcp.yml`, `.github/workflows/release.yml`, `README.md`, `README.zh-CN.md`, `ROADMAP.md`, `#15` PR #101)**: least-privilege `id-token: write` workflow with SHA-256-pinned `mcp-publisher v1.8.33`, live `.mcpb` SHA-256 verification, and idempotent registry pre-check to publish `io.github.JazzuLu/agent-offload` on every stable release.

### Fixed
- **Official MCP Registry MCPB payload compliance (`scripts/build_mcpb.py`, `scripts/check_release.py`, `server.json`, `tests/test_distribution.py`, `#104` PR #105)**: omitted `registryBaseUrl` from `registryType: "mcpb"` entries (rejected server-side by `registry.modelcontextprotocol.io`) and enforced fail-closed in `check_release.py` and tests.
- **CI runner stability (`tests/test_agent_offload.py`, `.github/workflows/test.yml`, `#102` PR #103)**: relaxed flaky `start_job` CI ceiling from `50ms` to `500ms` and coalesced superseded `push: main` runs with `timeout-minutes: 15` to eliminate macOS queue cancellations.

---

## [1.9.1] — 2026-12-16

**Patch Release — Multi-Registry Distribution & Release-Tag Test Isolation**

### Fixed
- **Release-tag environment isolation (`tests/test_distribution.py`, `#98` PR #99)**: clear `GITHUB_REF_TYPE`/`GITHUB_REF_NAME` when testing the non-tag release-gate path and add explicit `GITHUB_REF_TYPE=tag` SHA-256 verification coverage so `release.yml` publishes `agent-offload-v1.9.1.mcpb` + `.tar.gz` + `SHA256SUMS.txt` cleanly.

*(Includes all `v1.9.0` multi-registry distribution manifests, deterministic `ZIP_STORED` MCPB packager, `skills.sh` launch, and `SKILL.md` security hygiene updates.)*

---

## [1.9.0] — 2026-12-16

**Minor Release — Multi-Registry Distribution Manifests, Deterministic MCPB Bundles & `skills.sh` Launch**

### Added
- **Multi-registry distribution manifests & deterministic MCPB packager (`docs/specs/multi-registry-distribution.md`, `scripts/build_mcpb.py`, `server.json`, `.claude-plugin/marketplace.json`, `.claude-plugin/plugin.json`, `scripts/check_release.py`, `.github/workflows/release.yml`, `tests/test_distribution.py`, `#13` PR #95)**:
  - Resolved global namespace collision with `igorxmel/agent-offload` via owner-scoped namespaces across all Tier-1 channels: `io.github.JazzuLu/agent-offload` (Official MCP Registry), `JazzuLu/agent-offload` / `agent-offload` (`skills.sh`), and `jazzulu-agent-offload` / `agent-offload` (Claude Code Plugin Marketplace).
  - Added zero-dependency stdlib leaf `scripts/build_mcpb.py` producing mathematically cross-OS byte-identical `ZIP_STORED` `.mcpb` bundles (`manifest_version: "0.3"`, `server.type: "python"`, `platform_overrides.win32.command: "python"`) and syncing `server.json` (`2025-12-11` official schema) with exact `fileSha256`.
  - Added `.claude-plugin/marketplace.json` & `.claude-plugin/plugin.json` (`PreToolUse`/`SubagentStart`/`SubagentStop` hooks + 3-tool `mcpServers` via `${CLAUDE_PLUGIN_ROOT}`), release-gate manifest parity + `--tag` live SHA-256 verification, and `release.yml` `.mcpb` release asset publishing.
  - Added `tests/test_distribution.py` covering manifest schemas, `ZIP_STORED` determinism, release-gate SHA mismatch, and a live fresh-directory `.mcpb` unpack + stdio JSON-RPC `initialize`/`tools/list` boot test.
- **`skills.sh` CLI-First skill launch & `SKILL.md` security hygiene (`skills/agent-offload/SKILL.md`, `README.md`, `README.zh-CN.md`, `tests/test_distribution.py`, `#14` PR #96)**:
  - Verified live `npx skills add JazzuLu/agent-offload` listing at `https://skills.sh/jazzulu/agent-offload/agent-offload` and documented it in bilingual READMEs alongside the Claude Code Plugin Marketplace install flow.
  - Hardened agent-facing `SKILL.md` against live Snyk `E004`/`W011`/`W013` security findings by removing guardrail-bypass, auto-relaxation, raw `rm -f`, and autonomous config-write instructions while keeping human-confirmed admin docs in `README.md`.

### Fixed
- **Deterministic `budget --json` i18n test (`tests/test_i18n.py`, `#93` PR #94)**: froze `budget.time.time` in `test_cli_lang_flag_both_positions_and_json_identity` to eliminate wall-clock second-boundary and midnight-rollover flakes.

---

## [1.8.1] — 2026-12-15

**Patch Release — Cache-First Auto Update Check & Restart Reminders + `show` UX Alignment**

### Added
- **Cache-first auto update check & per-invocation update/restart reminders (`docs/specs/auto-update-check.md`, `scripts/update_check.py`, `scripts/runner.py`, `scripts/council.py`, `scripts/mcp_server.py`, `scripts/offload.py`, `scripts/doctor.py`, `scripts/ui.py`, `tests/test_update_check.py`, `#82` PR #89)**:
  - Zero-dependency leaf `scripts/update_check.py` (AST-enforced exclusion of `scripts/pre_tool_guard.py`) with `<2ms` cache-only hot path (`12h` success TTL / `60m` error backoff, atomic `0o600` cache) and zero-daemon async refresh (daemon thread in MCP, lock-debounced `platform_io.spawn_detached_worker(...)` in CLI).
  - Hardened redirect-only probe on `https://github.com/JazzuLu/agent-offload/releases/latest` `Location` header with strict ASCII 3-part SemVer validation (zero GitHub REST API quota, zero untrusted body parsing / prompt injection).
  - Symlink-flip safe restart detection via unresolved `LAUNCH_ROOT` (`↻ vX.Y.Z on disk (restart MCP)` takes precedence over `⬆ vX.Y.Z available`), embedded cleanly inside the 1-line `⚡ AO:` receipt (deduplicated once on batch/council), structured `update_notice` in JSON MCP tools, pure `--json` CLI preservation, `offload.py update [--check|--snooze|--clear-snooze|--disable|--enable]`, `doctor` check #8, and Web UI badge.

### Fixed
- **`offload.py show` bilingual UX parity (`scripts/i18n.py`, `scripts/runner.py`, `tests/test_host_compiler.py`, `#90` PR #91)**: surface `dispatch_mode`, compiled native host/agent count, `init-host`, and `update` quick commands in human-readable EN/ZH `show` output (matching `show --json`).

---

## [1.8.0] — 2026-12-15

**Minor Release — Windows UX Closure, Cursor Hook & Host-Native Cheap Subagent Offload (Zero External CLI Mode)**

### Added
- **Host-Native Cheap Subagent Offload — Zero External CLI Mode (`docs/specs/native-subagent-offload.md`, `scripts/host_compiler.py`, `scripts/guard_policy.py`, `scripts/pre_tool_guard.py`, `scripts/audit.py`, `scripts/ui.py`, `tests/test_host_compiler.py`, `#78` PR #86, `#79` PR #87)**:
  - New stdlib leaf `scripts/host_compiler.py` (`offload.py init-host <cursor|claude-code|codex|antigravity> --mode native|hybrid|external [--cheap-model <tier>] [--include-plan] [--uninstall]`) compiling read-only scenes (`ao-research`, `ao-review-diff`, opt-in `ao-plan`; `fast` banned & `exec` deferred to `#80`) into user-scope host-native definitions (`~/.cursor/agents/ao-*.md` + `.cursor/rules/agent-offload.mdc`, `~/.claude/agents/ao-*.md`, `~/.codex/agents/ao-*.toml` with `sandbox_mode = "read-only"` & TOML 1.0 escaping, and Antigravity runtime guardrails).
  - Automatic `.bak` backups before modifying unmanaged user agent files or host hook configs (`~/.cursor/hooks.json`, `~/.claude/settings.json`, `~/.codex/hooks.json`).
  - Zero-trust SHA-256 verification (`native_agents.json`) with monorepo ancestor, case-insensitive, and symlink anti-shadowing enforcement (`[UNTRUSTED_NATIVE_AGENT]` fail-closed even under `prose` profile) plus `offload.py doctor` drift & Codex `[features] multi_agent = true` checks.
  - Fail-closed `NATIVE_REVIEW_MAX_ROUNDS = 2` guard (`native_rounds.json` under `platform_io.file_lock(fail_open=False)`) emitting `[MAX_ROUNDS_EXCEEDED]` + audit telemetry, with `pending_starts` deduplication across paired `preToolUse(Task)` + `subagentStart` and standalone `subagentStart` events.
  - Honest unmetered hook-driven native telemetry (`native_runs` / `kpi.native` in `audit.jsonl`, `stats`, and bilingual Web UI — zero fabricated USD savings).
- **Cursor Hook Adapter & Subagent Recursion Isolation (`hooks/cursor.json`, `scripts/pre_tool_guard.py`, `scripts/backends.py`, `scripts/doctor.py`, `scripts/ui.py`, `#28` PR #84)**:
  - Unified Cursor hook normalization (`Read`/`Write`/`StrReplace`/`Edit`/`Shell`/`Task`, `beforeReadFile`, `beforeShellExecution`, `subagentStart`, `subagentStop`) and Cursor response rendering (`permission`/`agent_message`/`user_message`).
  - Tier-1/Tier-2 subagent recursion isolation scoped by `(host, conv_id, agent_id)` (never bypassing `STRICT LEAD MODE` or nested `invoke_subagent` cheap-model checks), plus ready-to-drop `hooks/cursor.json` and `doctor` validation.
- **Native Windows Installer & Host UX Closure (`scripts/install.ps1`, `scripts/pre_tool_guard.py`, `scripts/backends.py`, `scripts/doctor.py`, `.github/workflows/test.yml`, `#77` PR #85)**:
  - Zero-dependency PowerShell installer `scripts/install.ps1` with `python`/`py -3` auto-detection, copy-install fallback, and live `windows-latest` AST + `-NoSetup` CI validation.
  - Windows strict-mode shell support in `pre_tool_guard.py` (backslash tokenization, `python`/`py -3`/`python.exe` offload invocations, safe Windows read-only inspection commands, `del`/`Remove-Item` flag cleanup), `%APPDATA%\npm` `.cmd` discovery in `backends.py`, `nvm-windows` & PowerShell hints in `doctor.py`, and removal of stale WSL-only claims from docs.

### Docs
- **Roadmap & Engineering Specs (`ROADMAP.md`, `CONTRIBUTING.md`, `docs/specs/native-subagent-offload.md`, PR #81, PR #83)**: documented Host-Native Cheap Subagent architecture & deferred `v1.9.0` (`#82` auto update check & reminder, `#13`–`#15` registry launch) and `v2.0.0` (`#80` opt-in native `ao-exec` scoped-write) milestones.

---

## [1.7.2] — 2026-12-15

**Patch Release — Wide/Unbounded Sliced `read_file` Context-Rot Guard & Release-on-Fix Workflow**

### Fixed
- **Sliced `read_file` context-rot guard bypass (`scripts/pre_tool_guard.py`, `tests/test_pre_tool_guard.py`, PR #75 / Fixes #74)**: tightened sliced read exemption to explicit bounded slices `<= 120` lines (untracked); wider slices, unbounded `StartLine`/`offset` reads, and malformed/inverted bounds now count toward `recent_reads` and existing 1-time soft nudge / burst-ack / profile contracts using exact binary slice byte counts (`<= 256 KiB`) or O(1) sampled line-length estimation (`> 256 KiB`).
- **Cross-host `offset`/`limit` normalization (`scripts/pre_tool_guard.py`, PR #75)**: fixed Claude Code `Read` and generic `read_file` normalization to convert `(offset, limit)` into inclusive 1-based `(StartLine, EndLine = start + limit - 1)` with fail-closed validation (rejecting bools, negatives, zero limits, and non-ASCII digits).

### Docs
- **Release-on-Fix policy (`CONTRIBUTING.md`)**: clarified that standalone `fix:` / small issue PRs merged to `main` should cut a PATCH release tag immediately without batching or waiting for a milestone.

---

## [1.7.1] — 2026-12-15

**Patch Release — MCP 2025-03-26 Tool Annotations**

### Added
- **Explicit MCP 2025-03-26 boolean tool annotations (`scripts/mcp_server.py`, `tests/test_mcp_v16.py`, PR #72)**: declared all four boolean hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) on `offload`, `offload_batch`, and `offload_job` while keeping the `tools/list` schema under the hard budget (**3,540 chars < 3,600 chars**) and enforcing full boolean annotation coverage via unit tests.

---

## [1.7.0] — 2026-12-15

**Minor Release — Native Windows Substrate & Stdlib ACP Worker Runtime**

### Added
- **Native Windows substrate & 4-platform CI (`scripts/platform_io.py`, `tests/test_platform_io.py`, `.github/workflows/test.yml`, `#26`, PR #69)**:
  - Extracted 100% stdlib leaf `scripts/platform_io.py` (enforced by AST architecture gate in `tests/test_architecture.py` to have 0 sibling imports and forbid `selectors`/`fcntl`/`msvcrt` leaks in other modules).
  - Replaced `selectors.DefaultSelector()` on subprocess pipes with cross-platform threaded `PipeStreamPump` (`os.read` + `queue.Queue`, incremental UTF-8 decoding, orphan-pipe non-hang).
  - Added cross-platform `file_lock()` (`fcntl.flock` on POSIX, `msvcrt.locking` byte-0 non-blocking retry loop with offset-0 seeks on Windows, optional `fail_open=True`) and retry-backoff `atomic_replace()` for transient Windows sharing/AV locks.
  - Replaced Windows-lethal `os.kill(pid, 0)`, `signal.SIGKILL`, and `start_new_session=True` in `jobs.py`/`job_store.py`/`runner.py`/`snapshot.py` with explicit 64-bit Win32 `OpenProcess`/`GetExitCodeProcess`/`GetProcessTimes`, `CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS` detached workers, cooperative `<job_id>.cancel` sentinels, and `taskkill /T /F` process-tree cleanup.
  - Added automatic private temp-file prompt spill (`prepare_cli_prompt()`) for Windows `.cmd`/`.bat` metacharacters and argv length limits, UTF-8 stdio reconfiguration (`configure_utf8_stdio()`) preventing `cp1252` CLI/git crashes, Windows `list2cmdline` snippet quoting + backslash-preserving `split_cli_command()`, and `pi_guard_ext.ts` win32 path parity.
  - Enabled native `windows-latest` (Python 3.12) in GitHub Actions CI alongside `ubuntu-latest` (3.11/3.12) and `macos-latest` (3.12).
- **Stdlib ACP (Agent Client Protocol) worker adapter (`docs/specs/acp-adapter.md`, `agents.json`, `scripts/acp_client.py`, `tests/test_acp_client.py`, `#9`, PR #70)**:
  - Added 1-page design spec `docs/specs/acp-adapter.md`, declarative `agents.json` registry (`opencode`, `kimi`, `gemini` with explicit `model_control: "acp_set_model" | "cli_flag" | "none"`), and 100% stdlib leaf `scripts/acp_client.py` built on `platform_io`.
  - Implemented strict fail-closed cheap-model read-back verification supporting both ACP v1 `session/set_config_option` and `session/set_model` fallback + `cli_flag`, aborting BEFORE Turn 1 on `[ACP_MODEL_UNVERIFIED]`, `[ACP_MODEL_MISMATCH]`, or `[ACP_FLAGSHIP_MODEL_BLOCKED]`, and re-checking post-Turn-1 `usage`/`_meta`.
  - Excluded `model_control="none"` agents from auto-selection and `role_pool`, and blocked unmetered + `model_control="none"` runs under active hard budget caps (`[ACP_UNMETERED_BUDGET_BLOCK]`).
  - Added Layer-2 Defense-in-Depth `session/request_permission` interception (`read`, `scoped-write`, `external`) wired into `runner.py`'s unified pipeline so ACP automatically inherits `--worktree`, mandatory Layer-3 post-run workspace snapshots, `--verify-cmd`, audit/budget/breaker, and `session/cancel` propagation.
  - Verified with cross-platform mock stdio ACP tests across Ubuntu/macOS/Windows and live `opencode acp` smoke test (`session/set_config_option` read-back verified).

---

## [1.6.2] — 2026-12-14

**Patch Release — Fallback Accounting, Job Cancel Race, Timeout Diagnostics, Glob & Budget Safety**

### Fixed
- **Exponential fallback cost & token double-counting (`scripts/runner.py`, `#66`, PR #67)**: snapshot per-attempt raw `cost_usd` and token counters before mutating `res.*` with cumulative `prior_*`, preventing `2^(n-1)` inflation across 3+ outage fallback candidates.
- **`cancel_job()` late-PID SIGKILL race on completed workers (`scripts/jobs.py`, `#66`, PR #67)**: require `record.get("status") == "stopped"` before signaling a late-populated PID so workers that already reached a terminal state (`completed`/`failed`/`needs_input`) are never signaled.
- **Suppressed `Interrupted mid-thinking` timeout diagnostic (`scripts/runner.py`, `#66`, PR #67)**: remove `and not partial_text` guard so workers that emitted a short unharvestable preamble (`<200` chars) before burning thousands of thinking chars still report the true mid-thinking root cause.
- **POSIX glob `[^...]` & invalid-range crash safety (`scripts/guard_policy.py`, `#66`, PR #67)**: escape backslashes and literal leading `^` inside `[...]` character classes (only leading `!` negates in POSIX globs) and catch `re.error` (e.g., `[z-a]`) with literal-match fallback so malformed globs never crash `pre_tool_guard.py`.
- **Corrupt `budget.json` backup before reset (`scripts/budget.py`, `#66`, PR #67)**: preserve an atomic `O_EXCL` `0o600` sibling `budget.json.corrupt` copy before resetting malformed or wrong-schema ledgers so spend history is never silently wiped without trace.

---

## [1.6.1] — 2026-12-14

**Patch Release — High-Density Prose Fidelity, Standalone Guard Policy & 3-Host Clean Frontier Subagents**

### Added
- **Standalone zero-trust guard policy layer (`scripts/guard_policy.py`, `scripts/offload.py`, `scripts/i18n.py`, `#61`, `#63`, PR #62 & #64)**: added zero-dependency leaf `scripts/guard_policy.py` (enforced by `tests/test_architecture.py`) managing user-owned `~/.config/agent-offload/guard_policy.json` independently from `config.json` and `trusted_project_scenes` (never reads untrusted in-repo files; symlinks escaping a workspace never inherit its policy). Added `offload.py policy show|set|clear` CLI with 3 orthogonal profiles (`balanced`, `prose`, `bypass`, keeping `permissive-read` compatible) plus `--[no-]allow-frontier-subagent`, surfaced in `offload.py show` (EN/ZH + JSON).
- **3-host clean-context frontier subagent gate (`scripts/pre_tool_guard.py`, `rules/AGENTS.md`, `skills/agent-offload/SKILL.md`, `#63`, PR #64)**: unified subagent payload normalization across Antigravity (`invoke_subagent`), Claude Code (`Agent`/`Task`), and Codex (`spawn_agent`/`subagent`), separating routine explore/search subagents (exact set + regex variants like `Explore (read-only)` / `Research Agent`, always blocked without cheap model or explicit tag) from clean-context frontier isolation (`self` / `general-purpose` / generic `spawn_agent`, allowed via explicit `[ALLOW_FRONTIER_SUBAGENT]` or workspace `allow_frontier_subagent: true`, defaulting on for `prose`/`bypass`).
- **Upstream proxy masking detection & doctor check (`scripts/runner.py`, `scripts/doctor.py`, `#61`, `#63`, PR #62 & #64)**: added `detect_proxy_masking_artifacts()` emitting `[PROXY_MASKING_DETECTED]` when un-rehydrated proxy tokens or false-alarm placeholder claims appear against clean local source files, plus read-only `check_upstream_proxy_masking()` in `offload.py doctor` warning when local proxy model-based `redactPersonal` is enabled (or settings JSON is malformed).

### Fixed
- **2D decision boundary & anti-bias research (`rules/AGENTS.md`, `scenes/research.md`, `scenes/fast.md`, `scripts/runner.py`, `#61`, PR #62)**: upgraded `rules/AGENTS.md` (2,189 chars / 2,191 bytes `<= 2,200` budget) to distinguish low-SNR pointer scans from high-density primary sources (briefs/`facts.md`/PRDs/lexicons); removed `title variants` from `scenes/fast.md`; added neutrality, vivid-detail preservation, `[DIRECT_READ_RECOMMENDED]` bailout, and opaque proxy placeholder pass-through to `scenes/research.md`; raised `runner.py:_compute_wrapup_budget` `brief_max_chars` ceiling from `2400` to `6000`.
- **Prose vs code/log `PreToolUse` buckets & burst-ack (`scripts/pre_tool_guard.py`, `#61`, `#63`, PR #62 & #64)**: separated structured prose (`.md/.markdown/.mdx/.rst`, CJK-friendly `80KB` single / `120KB` & `10`-file burst / `6`-file edit) from code/log (including `.txt` in `balanced` mode); exempted content sidecars (`.txt/.json/.jsonl/.yaml/.yml/.toml/.html/.css`, excluding lockfiles like `package-lock.json`) under `prose` profile while keeping scripts code-guarded; added bucketed `read_burst_acked_at` & `edit_burst_acked_at` eliminating N-time nudge loops; normalized slashes/cwd and replaced legacy `offload_run` wording.

---

## [1.6.0] — 2026-12-12

**Minor Release — Slimdown, Zero-Trust Scenes, Hard Wrap-up Gate & Concurrent 3-Tool MCP**

### Breaking Changes (MCP only; CLI 100% backward-compatible)
- **Clean-break MCP 9→3 tool slimdown (`scripts/mcp_server.py`, `scripts/doctor.py`, `#27`, PR #59)**: replaced the 9 legacy MCP tools (`offload_discover`, `offload_setup`, `offload_run`, `offload_fast`, `offload_start`, `offload_status`, `offload_result`, `offload_cancel`) with 3 compact tools — `offload` (covering sync `run`, `scene="fast"`, `council`, `worktree`, `verify_cmd`, and non-blocking `async=true`), `offload_batch`, and `offload_job(action="status|result|cancel", job_id?)` — cutting standing MCP `tools/list` schema by **71.5%** (`~11.3k chars` → **3,215 chars**). Onboarding (`show` / `setup`) now lives exclusively in the CLI (`offload.py show` / `offload.py setup`). All `offload.py` CLI subcommands remain 100% backward-compatible.

### Added
- **CLI-First entrypoint & slim rules (`scripts/runner.py`, `scripts/install.sh`, `rules/AGENTS.md`, `skills/agent-offload/SKILL.md`, `#47`, PR #52)**: added self-describing `offload.py show [--cwd] [--lang en|zh] [--json]`, compressed always-on `rules/AGENTS.md` to `<=2,200 chars` (~550 tok, CI-tested), and made `scripts/install.sh` default to zero-MCP `--mode cli` (`<800 tok` standing; optional `--mode mcp`).
- **Scene protocol upgrades & `check-plan` (`scenes/review-diff.md`, `scenes/research.md`, `scenes/check-plan.md`, `scripts/scenes.py`, `#45`, PR #51)**: de-empowered `review-diff` (removed reviewer veto) with dedicated `=== ROUND 2 ===` follow-up prompt, added `[VERIFIED]`/`[INFERRED]` claim tags + mechanical `[UNVERIFIED_PATH]` cited-path post-check, and shipped the new `check-plan` plan-audit scene (`max_rounds=2`).
- **Workspace snapshot hardening, `--worktree` & `--verify-cmd` (`scripts/snapshot.py`, `scripts/runner.py`, `scripts/jobs.py`, `#49`, PR #55)**: extracted zero-dep leaf `scripts/snapshot.py` using `git --no-optional-locks -c core.quotepath=false`, added non-git `os.walk` + SHA-256 fallback, target-file-level `[DIRTY_TARGET_FILES]` warnings (ignoring unrelated dirty files), per-task diff verification on parallel batch writes (`_other_write_scopes`), opt-in isolated detached `--worktree` execution, and independent post-exec `--verify-cmd` with process-group tree kill on timeout.
- **Concurrent threaded MCP server & pre-flight budget reservation (`scripts/mcp_server.py`, `scripts/budget.py`, `scripts/runner.py`, `#27`, PR #59)**: bounded `ThreadPoolExecutor(max_workers=8)` + `_STDOUT_LOCK` so `ping`, `tools/list`, and `offload_job(status|result)` respond in `<100ms` while slow workers run; added `notifications/cancelled` POSIX process-group teardown (`OffloadCancelledError`) and atomic `reserve_budget()` / `release_budget_reservation()` preventing concurrent double-bypass of hard budget caps.
- **Observability honesty (`scripts/audit.py`, `scripts/budget.py`, `scripts/ui.py`, `scripts/i18n.py`, `#46`, PR #53)**: explicitly tracked `wasted_usd` on failed/timed-out/violated runs and marked backends without token telemetry as `unmetered` across budget summaries, CLI reports, and the local Web UI.
- **Mechanical docs-sync release gate (`scripts/check_release.py`, `tests/test_release.py`)**: verifies `README.md`, `README.zh-CN.md`, `SKILL.md`, and `AGENT-INSTALL-PROMPT.md` stay aligned with `plugin.json` version and live MCP tools, plus `--install-hook` for local `.git/hooks/pre-push` enforcement.

### Security
- **SHA-256 zero-trust project scenes (`scripts/scenes.py`, `scripts/offload.py`, `#45`, PR #51)**: `<cwd>/.agent-offload/scenes/*.md` is now default-denied unless pinned by canonical repo path + per-file SHA-256 hash via `offload.py trust-repo <repo>` (`--status`, `--revoke`); any post-trust edit or symlink escape invalidates trust automatically.
- **Pi guard hardening & honest tiered RO matrix (`scripts/pi_guard_ext.ts`, `scripts/backends.py`, `#25`, PR #54)**: normalized Windows path separators & drive casing, enforced `PI_GUARD_WRITE_SCOPE` runtime write confinement in `exec`, expanded read-only bash & universal credential denylists (with live Node TS tests), and documented accurate per-backend read-only guard tiers (**OS sandbox** / **Runtime hook** / **CLI plan** / **Tool-less API** / **Post-run audit**).

### Changed & Fixed
- **Hard Wrap-up Gate against reasoning-model timeouts (`scripts/pi_guard_ext.ts`, `scripts/runner.py`, `#56`, PR #57)**: upgraded Pi wrap-up from a soft `tool_call` text hint into a deterministic phase transition that physically strips active tools (`setActiveTools([])`), lowers/disables thinking (`setThinkingLevel("off")` with `"minimal"` fallback), adds 2-phase `exec` soft wrap-up, emits pre-wrap `[WRAP_UP_SOON]` + `context` `[FINAL_REPORT_REQUIRED]` cues, and enriches timeout diagnostics.
- **Tool-dependent API guard & hardened council parser (`scripts/runner.py`, `scripts/council.py`, `#37`, PR #51)**: rejected tool-less `backend="api"` on `requires_tools` scenes (`[API_REQUIRES_TOOLS]`) and hardened `council.py` severity parsing for de-empowered review outputs.
- **Zero circular `import offload` & core engine extraction (`scripts/runner.py`, `scripts/job_store.py`, `scripts/offload.py`, `tests/test_architecture.py`, `#38`, PR #58)**: eliminated all 10 reverse `import offload` sites enforced by an AST CI gate, extracted leaf `job_store.py` and core `runner.py`, slimmed `offload.py` from 4,114 → 444 lines, deduplicated MCP/hook snippet generation, and migrated all test patches to their real owning modules.

---

## [1.5.2] — 2026-12-11

**Patch Release — Security & Reliability Hardening**

### Security
- **Scene isolation & trust/access invariants (`scripts/scenes.py`, `scripts/trust.py`, `scripts/offload.py`, `#32`, PR #39)**: enforced `trust == "read"` => `access == "read"` in `evaluate_pre_run_trust()` (rejecting mismatched `access: write` + `trust: read` with `[TRUST_VIOLATION]`), blocked untrusted project `.agent-offload/scenes/*.md` from shadowing built-in or user scenes (opt-in via `trusted_project_scenes` allowlist in user config), stripped Brain-facing `after` directives from untrusted project scenes, and gated `after_note` on `scene_spec.trusted`.
- **Local Web Dashboard DNS Rebinding & GET API auth (`scripts/ui.py`, `#33`, PR #40)**: enforced strict loopback `Host:port` validation on both `do_GET` and `do_POST`, required session authentication (`?token=` entry URL minting `HttpOnly; SameSite=Strict` cookie, `X-Offload-Token` header, or cookie) on `/` and all `GET /api/*` routes while keeping `X-Offload-Token` mandatory on `POST`, hardened byte-based constant-time token matching and `Origin` parsing, and printed/opened the tokenized URL on startup.
- **Handoff boundaries, log isolation/redaction & `@file` containment (`scripts/handoff.py`, `scripts/api_client.py`, `scripts/offload.py`, `#34`, PR #41)**: added random-nonce `<handoff_capsule_<nonce>>` framing with HTML attribute and closing-tag escaping, removed global `LOG_DIR` from `PI_GUARD_ALLOWED_PATHS`, centralized secret redaction inside `_save_log()`, and enforced workspace containment + sensitive-file blocking (`.env`, keys, `.ssh`, `.aws`, etc.) for `pi` fast `@files`, file pointers, and `PI_GUARD_ALLOWED_PATHS`.

### Fixed
- **Async job locking, startup/PID-reuse races & Pi NDJSON cancel harvest (`scripts/jobs.py`, `#35`, PR #42)**: routed `_self_heal` and all terminal writes through locked atomic `_update_job` with async-signal-safe `_JobCancelled(SystemExit)` cancel unwinding, added `starting` state + `STARTUP_GRACE_SEC` grace window with early-exit/late-PID cancel protection, added POSIX process identity checks (`/proc` + single `ps`) to prevent PID-reuse kills, parsed backend-specific NDJSON in `harvest_stream_text()` with size cap, and persisted throttled progress heartbeats (`tests/test_jobs.py`).
- **Role-pool write safety, honest savings, budget & guard alignment (`scripts/role_pool.py`, `scripts/offload.py`, `scripts/audit.py`, `scripts/ui.py`, `scripts/budget.py`, `scripts/backends.py`, `scripts/pre_tool_guard.py`, `#36`, PR #43)**: kept primary configured pool model for write scenes (`candidates[:1]`) while disabling backup writer fallback, restricted outage classification to `res.error` with structured HTTP/quota phrases, preserved cumulative fallback cost and skipped duplicate `rounds.json` increments, zeroed `est_saved_usd`/`shielded_tokens` on failed/timed-out/violated runs with locked `audit.jsonl` rotation and single-pass `ui.py` reads, switched fallback session keys to `sha256(resolved_cwd)[:10]`, serialized hard-capped batches, recorded cancelled runs in budget, parsed Codex/Kimi token usage defensively, synced `catalog.py` `tier: brain` models (`claude-sonnet-4-5`, `gpt-5`) into forbidden checks while preserving cheap variants (`gpt-5-mini`/`nano`), removed bare `"pro"` from `ALLOWED_SUBAGENT_MODELS`, and hardened strict flag & `offload.py` path checks.

---

## [1.5.1] — 2026-12-11

**Patch Release — Two-Track AI/Human Onboarding & Explicit Thinking Override Fix**

### Added
- **Two-track 60-second onboarding (`AGENT-INSTALL-PROMPT.md`, `scripts/install.sh`, `README.md`, `README.zh-CN.md`, `#23`)**: added a machine-executable AI install runbook (copy-paste 1-line prompt for Antigravity / Claude Code / Codex / Cursor with zero third-party deps, flagship protection, single choice-first confirmation, and backup-before-edit host wiring), a zero-dependency `scripts/install.sh` one-command installer (`--dir`, `--lang en|zh`, `--non-interactive`, `--dry-run`), and prominent side-by-side AI/Human quick-install sections near the top of both READMEs (`tests/test_install.py`).

### Fixed
- **Explicit `thinking` override & `review-diff` responsiveness (`scripts/offload.py`, `scenes/review-diff.md`, `#24`)**: fixed `resolve_model_and_thinking()` so explicit `thinking="low"` overrides are honored instead of silently escalated back to `"high"` (while keeping thinking-cliff protection by clamping `off`/`minimal` and un-overridden worker `low` defaults to `"medium"`), and lowered `review-diff` `default_thinking` to `"medium"` so adversarial review loops finish cleanly within budget.

---

## [1.5.0] — 2026-12-11

**Minor Release — Dashboard Craft, Chinese i18n & AO User Visibility**

### Added
- **Local Web Dashboard Craft (`scripts/ui.py`, `#6`)**: upgraded the zero-dependency loopback dashboard with a right-side slide-over Detail Drawer (click any audit row, async job, or compact Trace Picker; replaces the flat trace button pile), Dark/Light theme toggle (`localStorage`), `font-variant-numeric: tabular-nums` across all numeric surfaces, inline + full-drawer guardrail `message` display, URL deep-linked filters (`?window=&repo=&scene=&backend=&outcome=&q=`), and keyboard shortcuts (`/` search focus, `Esc` drawer close), backed by static UI integrity tests (`tests/test_ui.py`).
- **Web Dashboard Bilingual Toggle (`scripts/ui.py`, `#7`)**: added an embedded `I18N` catalog (110 keys with 100% `en`/`zh` key & placeholder parity tested) and top-header `中文 / EN` toggle (`navigator.language` auto-detection + `localStorage`) that re-renders all visible UI elements instantaneously while keeping programmatic tokens and guardrail error codes intact.
- **Chinese CLI Reports & Interactive Setup Wizard (`scripts/i18n.py`, `#8`)**: added zero-dependency stdlib message catalog (102 keys, 100% parity tested) supporting `AGENT_OFFLOAD_LANG=zh|en` and `--lang zh|en` across `doctor`, `stats`, `budget` (including `--reset`), `discover`, and `setup` / `setup --interactive`, while keeping `--json` schemas and guardrail markers (`[BUDGET_WARNING]`, `[BUDGET_EXCEEDED]`, `[TRUST_VIOLATION]`) strictly English (`tests/test_i18n.py`).
- **AO User Visibility (`scripts/offload.py`, `scripts/council.py`, `scripts/mcp_server.py`, `rules/AGENTS.md`, `#12`)**: added copy-ready 1-line `⚡ AO:` user-facing receipts to `OffloadResult.format_for_brain()`, `format_batch_for_brain()` (with optional `wall_ms`), and `CouncilResult.format_for_brain()`; prefixed MCP `notifications/progress` messages with `⚡ [agent-offload] `; and codified default-first AO usage + mandatory receipt surfacing in `rules/AGENTS.md` (`tests/test_visibility.py`).

### Changed
- **PR-First Engineering Workflow (`CONTRIBUTING.md`, `rules/AGENTS.md`)**: standardized one PR per issue/feature with local `reviewloop` (`<=2` rounds) + 3-platform CI gate before merge and automatic release prep for internal milestones (external PRs remain strictly gated on maintainer approval).

---

## [1.4.3] — 2026-12-11

**Patch Release — Claude Code Hook Absolute Path, Host Manifest Check & Bilingual README**

### Fixed
- **Claude Code global hook path (`scripts/backends.py`, `scripts/offload.py`)**: `offload.py setup` now emits a ready-to-paste `Claude Code PreToolUse Hook (~/.claude/settings.json)` JSON snippet with a `shlex.quote`-safe resolved absolute path to `scripts/pre_tool_guard.py`, preventing `./scripts/` path failures when used across repositories.
- **Host hook manifest check (`scripts/doctor.py`)**: `offload.py doctor` now validates `hooks/antigravity.json` and `hooks/claude-code.json` in addition to root `hooks.json`.

### Changed
- **Bilingual README & Dashboard preview (`README.md`, `README.zh-CN.md`, `docs/assets/dashboard-v14.png`)**: refreshed `README.md` to v1.4.3 (removing stale `Planned` markers for Claude Code / Codex hooks, `gemini` CLI, and HTTP `api`), added Simplified Chinese `README.zh-CN.md`, and embedded the local Web Dashboard preview screenshot.

## [1.4.2] — 2026-12-11

**Patch Release — Pure-Patch Changelog Gate Fix (carries all v1.4.1 fixes)**

### Fixed
- **Release test gate**: updated `tests/test_release.py` to accept any standard Keep-a-Changelog section (`### Added` / `### Changed` / `### Fixed` / `### Security` / `### Removed`) so pure bugfix PATCH releases pass CI without requiring a dummy `### Added` section.
- Carries all `v1.4.1` bugfixes (`#1` cache hit rate denominator, `#2` Today/7d event filter & dropdown placeholders, `#3` `test_trust.py` state isolation, `#4` `unbound` backend badge, `#5` trace `turn_bars` dedup & local timezone alignment).

---

## [1.4.1] — 2026-12-11

**Patch Release — Local Dashboard Telemetry, Filter & Test Isolation Fixes**

### Fixed
- **Audit Timeline cache hit rate (`#1`)**: fixed denominator in `scripts/ui.py` to `input + cache_read + cache_write` (clamped `[0%, 100%]`), eliminating >100% display anomalies.
- **Dashboard time-window & filter labels (`#2`)**: `GET /api/overview?window=today|7d|all` now filters `events` consistently with KPI stats, and filter dropdowns preserve distinct `All repos / All scenes / All backends / All outcomes` placeholders across refreshes.
- **Test state isolation (`#3`)**: isolated `STATE_DIR`, `LOG_DIR`, `SESSION_DIR`, and ledger env vars across the full `tests/test_trust.py` end-to-end test so unit tests never leak `tmp*` rows into live `~/.local/state/agent-offload/audit.jsonl`.
- **Backend 3-state status (`#4`)**: `scripts/ui.py` now distinguishes `ready`, `unbound` (installed without bound cheap model, e.g. `kimi`), and `missing`, matching `doctor.py`.
- **Trace turn-bar dedup & local timezone alignment (`#5`)**: deduplicated `turn_bars` per unique turn (`T1..Tn`), rendered UI timestamps in browser local time with UTC tooltip, and aligned `budget.py` `_day_key` rollover to local timezone.
- **CI & Release gate hardening**: scoped `test.yml` & `release.yml` to least-privilege permissions, isolated `main` CI concurrency by SHA, and fixed `check_release.py` pre-release header matching (`1.4.2-rc.1` vs `1.4.2`).

---

## [1.4.0] — 2026-12-10

**Milestone 2 · "Cross-Host Guardrails, Cost Governance & Local Audit Web UI"**

### Added
- **Unified multi-host `pre_tool_guard.py` + host hook manifests (`hooks/antigravity.json`, `hooks/claude-code.json`)**: normalizes Antigravity (`toolCall` camelCase), Claude Code (`tool_name`/`tool_input` snake_case + `hookSpecificOutput`), and Codex (`Bash`/`shell`/`apply_patch` multi-file patch parsing) in one zero-dependency script while keeping root `hooks.json` backwards-compatible.
- **Cross-CLI Budget Ledger (`scripts/budget.py`, `offload.py budget`)**: tracks cumulative USD & token spend per day and per session across all backends in locked atomic `~/.local/state/agent-offload/budget.json` (`0600`), with configurable soft warnings (`warn_ratio`), hard caps (`[BUDGET_EXCEEDED]`), env overrides, and `budget --reset today|session|all`.
- **Heterogeneous Diff Review (`scripts/council.py`, `review-diff --council`)**: dispatches 2 cheap models from strictly different model families in parallel on the same diff under one shared `max_rounds=2` cap, returning consensus/divergence signals and side-by-side findings for Brain adjudication (CLI `--council`/`--council-models` + MCP `council`/`council_models`).
- **3-Tier Scene Trust Policy (`scripts/trust.py`, `scenes/*.md`)**: enforces frontmatter `trust: read | scoped-write | external` — `read` auto-allowed, `scoped-write` confines worker edits to declared `files` with post-run git scope enforcement (`[TRUST_VIOLATION]`), and `external` blocks network/publish runs unless explicitly granted (`web=true` for read-external or `allow_external=true` for write-external).
- **Zero-dependency Local Web Dashboard (`scripts/ui.py`, `offload.py ui`)**: on-demand loopback-only (`127.0.0.1`) stdlib HTTP viewer with CSRF-protected actions and safe trace inspection across 4 views — Savings & ROI + Budget Strip, Live 6-State Async Job Board (with 1-click cancel & brief preview), Filterable Audit Timeline & Turn-Bar Trace Inspector, and Backends/Guardrails Panel (with 1-click breaker/rounds/budget reset & copy-paste MCP/Hook snippets).

---

## [1.3.0] — 2026-12-10

**Milestone 1 · "Muse-Style Async Offload & Own-Provider Cheap Models"**

### Added
- **Non-blocking async job dispatch (`scripts/jobs.py`)**: `offload_start`, `offload_status`, `offload_result`, `offload_cancel` (CLI + MCP) backed by detached double-fork workers and locked single-writer atomic JSON state files in `~/.local/state/agent-offload/jobs/<job_id>.json` (`<50ms` return, 6-state board: `working` / `needs_input` / `completed` / `failed` / `interrupted` / `stopped`, inner-CLI reaping & partial summary harvest on cancel).
- **Streaming timeout harvest & MCP progress heartbeats**: cleanly harvests streamed partial output on timeout instead of discarding near-finished work, tightens `pi_guard_ext.ts` wrap-up budget, and emits standard MCP `notifications/progress` heartbeats.
- **Shared `MODEL_CATALOG`, `audit.jsonl` ledger & `offload.py stats` (`scripts/catalog.py`, `scripts/audit.py`)**: per-run JSONL audit events, `shielded≈... tok` Brain footer, KV cache hit rate, estimated savings vs reference flagship model, and `stats --today|--7d|--all|--json`.
- **Own-harness & zero-cold-start cheap backends (`scripts/api_client.py`, `scripts/backends.py`)**: `backend="gemini"` CLI adapter and stdlib HTTP `backend="api"` adapter (OpenAI-compatible / Anthropic / Gemini / Ollama) with zero CLI cold-start tax.
- **Interactive Choice-First `setup` Wizard & Multi-Worker Role Pool (`scripts/role_pool.py`)**: numbered zero-free-text CLI wizard (`setup --interactive`), structured MCP `choices` payload (capped at top-12 per role), auto-protected flagship models, and strict outage-only fallback (`429`/5xx/quota/CLI missing) transparently tagged `[FALLBACK: A -> B]` in footer and `audit.jsonl`.
- **Context-Rot Defense (`handoff_from`) & `offload.py doctor` (`scripts/handoff.py`, `scripts/doctor.py`)**: `handoff_from=<job_id>` injects Stage-1 distilled capsules directly into Stage-2 workers with cross-repo & line-boundary truncation guards; `offload.py doctor` runs a 6-point environment, PATH/nvm, permissions, and live MCP stdio handshake check.
- **Automated CI/CD & Release gate (`scripts/check_release.py`, `.github/workflows/release.yml`)**: full `compileall`, version/tag/changelog consistency verification, MCP boot check on Ubuntu + macOS, and automatic GitHub Release publishing with tarball + `SHA256SUMS.txt`.

### Fixed
- Explicit `stop_reason` refusal/truncation handling and aligned MCP timeout & `1.3.0` version contracts.
- Reaping independent-session inner CLI processes on job cancel, file-locked job state updates, and audit accounting for stopped runs.

---

## [1.2.0] — 2026-12-10

**Foundation — Public Open-Source Release**

### Added
- Multi-backend Brain-Hands task offloading (`pi`, `opencode`, `kimi`, `claude`, `codex`, `custom`) via MCP and CLI.
- 6 built-in Markdown scenes (`research`, `exec`, `fast`, `independent-plan`, `review-diff`, `fact-check`) with project/user override registry.
- First-run `setup` model scanner (`--write`, `--smoke`, `--bind`), 6 mechanical guardrails, XDG private state directories, line-boundary truncation, `$cost` footer, and Ubuntu + macOS CI.
