# Seamless Background Auto-Upgrade & Low-Noise Post-Upgrade Notice (`#128`)

> **Status:** Implementation Spec (Issue `#128`, builds on `#82` `docs/specs/auto-update-check.md`)
> **Owner:** `agent-offload` (`scripts/auto_upgrade.py`, `scripts/update_check.py`, `scripts/platform_io.py`)
> **Constraints:** 100% Python stdlib · Zero resident daemon · Zero `PreToolUse` hook overhead · Fail-open · Cross-platform (macOS / Linux / Windows)

---

## 1. Goal

Eliminate manual upgrade friction while preserving `agent-offload`'s zero-trust and `<2ms` hot-path guarantees:
1. Run safe, lock-serialized background upgrades (`git pull --ff-only` on clean default-branch checkouts; SHA-256-verified release tarball atomic swap + rollback on standalone/symlink installs) via detached one-shot workers when `update_check.mode == "auto"`.
2. Surface a crisp, bilingual, one-time post-upgrade notice (`✨ Upgraded vX.Y.Z→vA.B.C`) once the new version is active — or a combined upgraded+restart notice (`↻ Upgraded vX.Y.Z→vA.B.C on disk (restart MCP)`) while a long-lived MCP process still runs the previous version.
3. Preserve 100% backward compatibility with existing `update_check.enabled`, `snooze_version`, CLI `--json`, and MCP JSON schemas.

---

## 2. Contract & Architecture Boundaries

### Leaf-Module Invariants (`tests/test_architecture.py`)
- `scripts/platform_io.py` (zero sibling imports): adds non-blocking cross-thread & cross-process `try_file_lock(lock_path)` yielding `bool`.
- `scripts/update_check.py` (strict leaf, sibling allowlist stays `{"backends", "platform_io"}` — zero new sibling imports):
  - Hot-path `<2ms`: reads `update_check.json`, `auto_upgrade.json`, and on-disk `plugin.json` only.
  - Resolves `mode` (`"auto"` | `"notify"` | `"off"`, default `"notify"` for safe opt-in & backward compatibility) from `config.update_check` + `AGENT_OFFLOAD_NO_UPDATE_CHECK` / `AGENT_OFFLOAD_AUTO_UPDATE` / CI auto-disable vars.
  - Triggers detached `python3 scripts/auto_upgrade.py --apply ...` via `platform_io.spawn_detached_worker` (debounce + cooldown protected) without importing `auto_upgrade`.
- `scripts/auto_upgrade.py` (new strict leaf in `LEAF_MODULES`, sibling allowlist `{"platform_io", "update_check"}`, AST-banned from `scripts/pre_tool_guard.py`):
  - Exclusive non-blocking lock (`auto_upgrade.lock` via `platform_io.try_file_lock`); busy lock returns `status="skipped", reason="lock_busy"` immediately.
  - **Git checkout guard**: only runs `git pull --ff-only` (`GIT_TERMINAL_PROMPT=0`, 30s timeout) when `.git` is a directory (skips linked worktrees), HEAD is attached to default branch (`origin/HEAD` or `main`/`master`) tracking `origin`, and `git status --porcelain --untracked-files=normal` is empty. Otherwise skips silently and falls back to notify-only.
  - **Standalone / symlink release install**: downloads `SHA256SUMS.txt` + `agent-offload-v<ver>.tar.gz` over HTTPS-only SSRF/DNS-hardened opener (blocking loopback/private/link-local/reflection hosts while permitting RFC 2544 `198.18.0.0/15` Fake-IP TUN after DNS), verifies `hmac.compare_digest` SHA-256, extracts with size/count/link/traversal/case-collision caps into sibling `.ao-stage-*`, verifies `plugin.json == target_version` + AST-parses core scripts, and swaps atomically (temp symlink `atomic_replace` for symlink installs; rename-to-`.ao-backup-*` + swap + rollback on any error for directory installs).
  - Persists `auto_upgrade.json` (`0o600`, atomic write) with backoff cooldown (`next_retry_after`: 6h skip, 1h→12h exponential on errors) and `pending_notice`.
- `scripts/runner.py`: **0 bytes added** (pure `update_notice` formatter contract unchanged).

### Notice Lifecycle & Precedence
1. `disabled` (`mode == "off"` or explicit opt-out)
2. `restart_required` (`disk_ver > running_version`): if `pending_notice.to_version == disk_ver` and unnotified, shows combined `↻ Upgraded vX→vY on disk (restart MCP)` without consuming `notified`.
3. `just_upgraded` (`pending_notice` unnotified and `running_version == to_version`): emits `✨ Upgraded vX→vY` + static GitHub tag changelog URL; marks `notified=True` atomically only when caller passes `consume_notice=True` (CLI `run`/`batch`/`show`/text `update` and MCP tool replies; `doctor`, `--json`, and `ui` polling pass `consume_notice=False`).
4. `update_available` (`cached_ver > running_version`, not snoozed): triggers background auto-upgrade if `mode == "auto"` and cooldown elapsed.
5. `snoozed` / `up_to_date`.

### CLI & Config Surface
- `config.json`: `update_check.mode: "auto" | "notify" | "off"` synced with `update_check.enabled` (`off` <-> `enabled=false`).
- Env overrides: `AGENT_OFFLOAD_NO_UPDATE_CHECK` (force `off`), `AGENT_OFFLOAD_AUTO_UPDATE` (`1`/`0` toggle between `auto`/`notify`), plus existing `CI` / `GITHUB_ACTIONS` / `DO_NOT_TRACK` / `PYTEST_CURRENT_TEST` remote/upgrade guards.
- CLI: `offload.py update --mode <auto|notify|off>` and `offload.py update --apply` (synchronous lock-protected upgrade), preserving all existing flags and `--json` fields.

---

## 3. Non-Goals

- No resident daemon, cron, or LaunchAgent/systemd background service.
- No automatic modification of dirty git working trees, feature branches, detached HEADs, or linked worktrees.
- No remote release-notes body scraping or untrusted remote string interpolation into Brain-visible receipts.
- No third-party runtime dependencies.

---

## 4. Acceptance Criteria

- [ ] Configurable `update_check.mode` (`auto|notify|off`), env overrides, and `offload.py update --mode / --apply` preserving full backward compatibility.
- [ ] Non-blocking file-locked background auto-upgrade safely handles git checkouts (clean default-branch ff-only) and standalone/symlink installs (SHA-256 verified atomic swap + rollback) and fails open silently on all errors.
- [ ] One-time post-upgrade notice (`✨ Upgraded vX→vY`) surfaces once on activation (combined with `restart_required` when MCP lags), bilingual EN/ZH, zero repetition after consumption.
- [ ] `tests/test_architecture.py` enforces leaf allowlists and `pre_tool_guard.py` exclusion for both `update_check.py` and `auto_upgrade.py`.
- [ ] Unit tests cover lock contention, atomic swap + rollback, SHA-256/tarball security, dirty/feature/detached/worktree git skips, backoff/offline fail-open, one-time notice lifecycle, and backward compatibility across Linux, macOS, and Windows.
