# Design Spec: Opt-In Native `ao-exec` Scoped-Write Enforcement (`#80`)

> **Status:** Implementation Spec (Issue `#80`, extends `docs/specs/native-subagent-offload.md`)
> **Owner:** `agent-offload` (`scripts/host_compiler.py`, `scripts/pre_tool_guard.py`, `scripts/offload.py`, `scripts/doctor.py`)
> **Constraints:** 100% Python stdlib · Opt-in only (`--include-exec`) · Fail-closed · Zero regression on read-only native subagents or Brain startup latency

---

## 1. Goal

Enable an **opt-in** host-native write subagent (`ao-exec`) for Cursor, Claude Code, and Codex with mechanical multi-layer scoped-write enforcement:
1. **Opt-in Compilation (`offload.py init-host <host> --include-exec`)**: never compiled by default; rejected on `antigravity`, `--hook-profile subagent-only`, and `--no-hooks` (since `PreToolUse` edit/shell hooks are mandatory for enforcement).
2. **Fail-Closed Scope Declaration & Parallel-Write Guard**: every `ao-exec` dispatch MUST declare an explicit `Owned files:` allowlist within the workspace (`cwd`), free of wildcards, `..` escapes, `.git/`, or credential paths; missing/invalid scope denies with `[SCOPED_WRITE_REQUIRED]`, and overlapping active/pending `ao-exec` scopes deny with `[PARALLEL_WRITE_OVERLAP]`.
3. **Layer-2 `PreToolUse` Scoped-Write Enforcement (per-`agent_id`)**: active `ao-exec` subagents are NEVER blindly exempted from write/shell guards — `edit_file`/`write_file`/`apply_patch` are restricted strictly to declared `allowed_paths` (using symlink-safe `_safe_realpath`), and `run_command` is restricted to read-only inspection + explicit safe test/lint verification commands free of redirections/heredocs/destructive ops. Violations deny fail-closed with `[SCOPED_WRITE_VIOLATION]`.
4. **Layer-3 Post-Run Snapshot Audit (`SubagentStop` & `PostToolUse`)**: captures a lazy-loaded `snapshot.snapshot_workspace(cwd)` at dispatch/start and diffs at `SubagentStop`; any out-of-scope disk modification logs a `scoped_write_violation` audit event and flags `[SCOPED_WRITE_VIOLATION]` back to Brain.

---

## 2. Contract & Security Invariants

### 2.1 Compiler & Manifest (`scripts/host_compiler.py`)
- `OPTIONAL_EXEC_SPEC = ("exec", "ao-exec")`; `"fast"` remains hard-banned (`BANNED_NATIVE_SCENES = frozenset({"fast"})`).
- Compiled `ao-exec` definitions (still using cheap non-flagship models and blocking nested subagent spawning):
  - **Cursor** (`~/.cursor/agents/ao-exec.md`): `readonly: false`, `is_background: false`, embedded `scenes/exec.md` + scope contract.
  - **Claude Code** (`~/.claude/agents/ao-exec.md`): `tools: Read, Grep, Glob, Edit, MultiEdit, Write, Bash`, `disallowedTools: Agent, Task`.
  - **Codex** (`~/.codex/agents/ao-exec.toml`): `sandbox_mode = "workspace-write"`, explicit cheap `model` + `model_reasoning_effort = "low"`.
- Manifest entry (`native_agents.json`): `readonly: False`, `access: "write"`, `trust: "scoped-write"`, `scene: "exec"`, `sha256: <hex>`.
- **`verify_native_agent()`**:
  - Read-only agents (`name != "ao-exec"`): unchanged — MUST have `readonly is True`.
  - `ao-exec`: ONLY passes when `scene == "exec"`, `access == "write"`, `trust == "scoped-write"`, `manifest["hosts"][host]["hook_profile"] == "full"`, valid cheap model, zero project shadowing, and exact SHA-256 match.
- Re-running `init-host` without `--include-exec` removes stale AO-managed `ao-exec` files & manifest entries cleanly.

### 2.2 Scope Extraction, Binding & Enforcement (`scripts/pre_tool_guard.py`)
- **Zero startup penalty**: `snapshot` is imported lazily ONLY inside `ao-exec` dispatch/stop paths (preserving `test_pre_tool_guard_lazy_backends_import`).
- **Scope parsing**: reads structured `files`/`allowed_files` list or prompt `Owned files:` / `Allowed files:` / `Scope files:` lines (comma-separated or `- ` bullets), resolves each via ancestor-walking `_safe_realpath(p, cwd)`, and rejects empty, wildcard (`*`/`?`), outside-`cwd`, `.git/`, or credential paths (`.ssh`, `.aws`, `.netrc`, `.env`, `~/.config/agent-offload`).
- **Lease binding**:
  - `PreToolUse(Task/Agent/spawn_agent)` validates `ao-exec` + scope + non-overlap, captures `before_snapshot`, and enqueues a short-TTL (`60s`) pending scope record in `STATE_DIR/exec_pending_<conv>.json` (lock-protected).
  - `SubagentStart` pops the matching pending record (or parses directly on standalone `@ao-exec`) and persists `{scoped_write: True, cwd, allowed_paths, before_snapshot}` inside `subagent_lease_<digest>.json` (`0o600`).
  - For hosts without `SubagentStart` (e.g. Codex `PreToolUse`-only), the first tool call from a new `agent_id` claims a fresh pending record atomically.
- **Enforcement on `edit_file` / `write_file` / `run_command`**:
  - Active `ao-exec` lease runs `_enforce_native_exec_mutating()` BEFORE any subagent exemption.
  - File edits (`TargetFile`, `file_path`, `path`, `_paths` for `apply_patch`/`MultiEdit`): every resolved target MUST be in `allowed_paths` (case-normalized on Windows) and non-sensitive; missing path fails closed.
  - Shell (`run_command`): allows `_is_strict_safe_command` OR safe verification commands (`unittest`/`pytest`/`py_compile`/`compileall`/`tsc`/`vitest`/`jest`/`cargo test`/`go test`/`ruff`/`mypy`/`flake8`) ONLY when free of redirections (`>`, `>>`, `1>`, `&>`), heredocs (`<<`), command substitution (`$(`, `` ` ``), and destructive/external commands (`rm`, `mv`, `cp`, `sed -i`, `tee`, `git push/commit/reset/checkout/clean`, `python -c`, `node -e`).
- **`SubagentStop` & `PostToolUse` Layer-3 Audit**:
  - `SubagentStop` runs `snapshot.diff_workspace_snapshots(before, after)`, audits every changed path against `allowed_paths`, logs audit event, flags `[SCOPED_WRITE_VIOLATION]` if any out-of-scope file changed, and clears the lease.
  - `PostToolUse` (when normalized) checks edited path(s) against any active `ao-exec` lease and logs/flags `[SCOPED_WRITE_VIOLATION]` on out-of-scope edits.

### 2.3 Honest Guarantee Matrix
- Native `ao-exec` provides: user-scope SHA-256 anti-shadowing, mandatory `Owned files:` allowlist, Layer-2 `PreToolUse` path + shell verification gate, parallel-write overlap guard, and Layer-3 `SubagentStop` snapshot audit.
- Native `ao-exec` does **NOT** provide automatic detached `--worktree` isolation or OS container sandboxing (use external CLI `offload.py run -s exec --worktree --verify-cmd ...` when full worktree isolation is required).

---

## 3. Acceptance Criteria

- [ ] `offload.py init-host <cursor|claude-code|codex> --include-exec` compiles opt-in `ao-exec` and rejects `--hook-profile subagent-only`, `--no-hooks`, and `antigravity`.
- [ ] `ao-exec` dispatch without valid `Owned files:` fails closed (`[SCOPED_WRITE_REQUIRED]`), overlapping parallel `ao-exec` scopes fail closed (`[PARALLEL_WRITE_OVERLAP]`), and read-only native agents (`ao-research`/`ao-review-diff`/`ao-plan`) retain strict `readonly=True` enforcement.
- [ ] Out-of-scope `Edit`/`Write`/`apply_patch` and mutating/redirection shell commands inside active `ao-exec` are mechanically denied (`[SCOPED_WRITE_VIOLATION]`), while in-scope edits and targeted verification commands succeed.
- [ ] `SubagentStop` Layer-3 snapshot diff detects and flags any out-of-scope file mutation (`[SCOPED_WRITE_VIOLATION]`) and records honest telemetry in `audit.jsonl`.
- [ ] Zero regression on read-only native subagents, Brain guards, lazy startup (`test_pre_tool_guard_lazy_backends_import`), `LEAF_MODULES`, and 4-platform CI.
