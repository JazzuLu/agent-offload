# Auto Update Check & Per-Invocation Update/Restart Reminder Specification (`#82`)

> **Status:** Implementation Spec (`v1.9.0`, Issue `#82`)
> **Owner:** `agent-offload` (`scripts/update_check.py`)
> **Constraints:** 100% Python stdlib · Zero resident daemon · Zero `PreToolUse` hook overhead · Anti-prompt-injection

---

## 1. Problem & Goal

Users run `agent-offload` in two long-lived / recurring surfaces:
1. **MCP Server mode** (`scripts/mcp_server.py` over stdio inside Antigravity / Claude Desktop / Cursor / Codex)
2. **CLI / Plugin mode** (`scripts/offload.py`, `scripts/runner.py`, `scripts/doctor.py`, `scripts/ui.py`)

When a new release ships on GitHub — or when the user updates on disk (`git pull` / installer re-run / plugin symlink flip) while an older stdio MCP process is still resident in memory — users should see a crisp, copy-ready 1-line reminder at the end of every invocation until resolved, without adding network latency, rate-limit failures, prompt-injection vectors, or KV-cache churn.

---

## 2. Six Mandatory Architecture & Security Invariants

1. **Strict Exclusion of `scripts/pre_tool_guard.py`**:
   - `pre_tool_guard.py` MUST NEVER import `update_check`, perform update checks, or emit update notices.
   - Rationale: 5s hook timeout budget, `allow` schemas lack user-visible footers, and injecting extra context on routine `allow` responses invalidates Brain's prefix KV cache.
   - Enforced mechanically via AST gate in `tests/test_architecture.py`.
2. **Cache-Only Hot Path (`<2ms`) & Zero-Daemon Async Refresh**:
   - Hot paths (`mcp_server.py`, `offload.py`, `doctor.py`, `ui.py`) ONLY read local `update_check.json` + on-disk `plugin.json`.
   - When cache is absent or expired (`12h` TTL on success, `60m` backoff on network/timeout error):
     - **MCP mode (`trigger_async="thread"`)**: spawns a single lazy daemon thread (in-process debounced).
     - **CLI mode (`trigger_async="subprocess"`)**: spawns a single lock-debounced (`60s`) detached one-shot child (`python3 update_check.py --refresh --state-dir <dir>`) via `platform_io.spawn_detached_worker(...)`, which exits immediately after the `<=3s` HTTP probe. No resident daemon or cron is ever created.
3. **Hardened Redirect-Only Transport & Anti-Prompt-Injection**:
   - Probes `https://github.com/JazzuLu/agent-offload/releases/latest` using a custom `urllib.request.HTTPRedirectHandler` (`HEAD` with `GET` fallback on 405; `timeout=3.0s`), reading ONLY the `Location` header.
   - Avoids GitHub's 60 req/hr unauthenticated REST API quota AND avoids parsing untrusted remote JSON/HTML bodies.
   - Requires the `Location` target to start with `https://github.com/JazzuLu/agent-offload/releases/tag/` and strictly parses the tag against `^v?(\d+)\.(\d+)\.(\d+)$`.
   - All user-visible text is rendered from static hardcoded templates — remote release titles, bodies, or URLs are NEVER interpolated into Brain-visible output.
4. **Pure Formatters, JSON Safety & Brain Relay**:
   - `OffloadResult.format_for_brain(..., update_notice: str | None = None)`, `format_batch_for_brain(..., update_notice: str | None = None)`, `CouncilResult.format_for_brain(..., update_notice: str | None = None)`, and `format_ao_receipt(..., update_notice: str | None = None)` remain pure functions with default `update_notice=None`, keeping `tests/test_visibility.py` 100% deterministic.
   - Machine-readable `--json` CLI outputs NEVER receive appended text.
   - JSON-returning MCP tools (`offload(async=true)`, `offload_job`) NEVER append trailing text outside JSON; when an update/restart is active, they may include an optional structured `"update_notice"` object (omitted when up-to-date/disabled).
   - Text-returning MCP/CLI results embed an ultra-compact static segment inside the existing 1-line `⚡ AO:` receipt (which `rules/AGENTS.md` requires Brain to relay verbatim):
     - Restart required (highest priority): `↻ vX.Y.Z on disk (restart MCP)`
     - Remote update available: `⬆ vX.Y.Z available`
   - Full upgrade instructions (tailored by install provenance) surface in `offload.py doctor`, `offload.py show`, `offload.py update`, and `offload.py ui`.
5. **Install Provenance, Symlink-Flip Restart Detection & CI/Opt-Out Safety**:
   - Captures the **unresolved** launch path (`pathlib.Path(__file__).parent.parent`) at process start so flipping a plugin symlink (e.g. `~/.gemini/config/plugins/agent-offload -> v1.9.0`) is detected immediately by reading `<launch_root>/plugin.json` and comparing against `SERVER_INFO["version"]`.
   - Tailors upgrade instructions based on `(launch_root / ".git").exists()` (`git -C <root> pull --ff-only` vs. installer command).
   - Auto-disables remote checks when ANY of `AGENT_OFFLOAD_NO_UPDATE_CHECK`, `DO_NOT_TRACK`, `CI`, `GITHUB_ACTIONS`, `PYTEST_CURRENT_TEST` is set, or when `config.json` sets `update_check.enabled = false`.
6. **UX Ergonomics & Leaf Architecture Gate**:
   - Batch and council runs emit the notice ONCE on the single summary `⚡ AO:` receipt (never N times per task).
   - Version-scoped snooze (`update_check.snooze_version`) and global disable (`update_check.enabled`) live in `config.json` and are manageable via `offload.py update --snooze <ver> | --clear-snooze | --disable | --enable | --check`.
   - `scripts/update_check.py` is registered in `tests/test_architecture.py:LEAF_MODULES` with strict sibling import allowlist `{"backends", "platform_io"}`.

---

## 3. State Schema (`~/.local/state/agent-offload/state/update_check.json`, mode `0600`)

```json
{
  "schema_version": 1,
  "checked_at": 1765812000.0,
  "ok": true,
  "latest_version": "1.9.0",
  "error": null
}
```

- Atomic writes via `platform_io.atomic_replace()` + `0o600` permissions on POSIX.
- Debounce lock file: `update_check.lock` (`platform_io.file_lock(..., fail_open=True)`).
- State precedence: `restart_required` > `update_available` (unless snoozed) > `up_to_date` / `disabled`.
