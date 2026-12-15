# Design Spec: Stdlib ACP Worker Adapter (`backend='acp'`)

- **Issue**: [#9](https://github.com/JazzuLu/agent-offload/issues/9)
- **Milestone**: `v1.7.0 — Native Windows & ACP Runtime`
- **Status**: Approved for implementation

## 1. Goal

Standardize tool-capable CLI worker execution over the **Agent Client Protocol (ACP)** (JSON-RPC 2.0 over newline-delimited stdio) using 100% Python stdlib (`scripts/acp_client.py` + `agents.json`), eliminating bespoke flag/parser sprawl while preserving every `agent-offload` safety invariant: fail-closed cheap-model enforcement, budget governance, Layer-2 permission interception, and Layer-3 workspace snapshot verification.

## 2. Contract

### 2.1 Declarative Registry (`agents.json`)
- Lives at repo root (`agents.json`); user overrides/custom entries live under `config.json` `backends.acp.agents` and `backends.acp.agent` (or env `OFFLOAD_ACP_AGENT`).
- Each agent entry declares:
  - `id` (`str`): unique slug (e.g. `opencode`, `kimi`, `gemini`, or custom).
  - `command` (`list[str]`): executable + fixed ACP subcommand args (e.g. `["opencode", "acp"]`).
  - `model_control` (`"acp_set_model" | "cli_flag" | "none"`):
    - `"acp_set_model"`: runtime model switch via ACP protocol (`session/set_config_option` for `category=="model"`/`id=="model"`, falling back to `session/set_model` on `-32601` Method not found).
    - `"cli_flag"`: passes model via `model_flag` template (e.g. `["--model", "{model}"]`) at spawn time.
    - `"none"`: no programmatic model selection; **never** auto-selected or admitted into cheap `role_pool` entries.
  - `model_flag` (`list[str]`, optional): used only when `model_control == "cli_flag"`.
  - `read_back_support` (`"config_option" | "session_model" | "usage" | "none"`, optional): advisory metadata; runtime always inspects all standard read-back fields.
- `acp` is strictly opt-in (absent from `AUTO_PICK_BACKENDS` and auto-fallback loops); explicit `--backend acp`, `OFFLOAD_BACKEND=acp`, or `default_backend: "acp"` selects it.

### 2.2 Handshake, Read-Back Model Verification & Fail-Closed Gate
1. **Transport**: Spawns agent with `platform_io.subprocess_group_kwargs()`, drains stdout/stderr via `platform_io.PipeStreamPump` (zero `selectors`, Windows/macOS/Linux safe), and terminates process trees via `platform_io.terminate_process_tree()`.
2. **Pre-Turn-1 Target Check**: Rejects forbidden/flagship target models (`forbidden_models` + `MODEL_CATALOG` `tier == "brain"`) before spawning unless `allow_brain=True`.
3. **Hard Budget Gate**: When any hard budget cap (`daily_usd`, `session_usd`, `daily_tokens`, or `session_tokens`) is active, any run combining `model_control == "none"` with an unmetered model (missing/zero non-local catalog pricing) is rejected fail-closed with `OffloadPolicyError` before Turn 1.
4. **Handshake**: Sends `initialize` (`protocolVersion: 1`) -> `session/new` (`cwd`, `mcpServers: []`). Extracts initial read-back model from `result.models.currentModelId`, `result.configOptions[category=="model"|id=="model"].currentValue`, or `result.modelId`/`result.model`.
5. **Model Switch & Read-Back Gate**:
   - When `model_control == "acp_set_model"`, sends `session/set_config_option` (`configId`, `value=target_model`) if `session/new` advertised a model config option, otherwise `session/set_model` (`sessionId`, `modelId=target_model`), falling back between the two on `-32601`.
   - Before sending `session/prompt`, verifies the read-back model:
     - Missing read-back when a target model was requested -> abort `[ACP_MODEL_UNVERIFIED]`.
     - Read-back matches forbidden/flagship (and `not allow_brain`) -> abort `[ACP_FLAGSHIP_MODEL_BLOCKED]`.
     - Read-back mismatches requested `target_model` -> abort `[ACP_MODEL_MISMATCH]`.
   - Post-Turn-1 / streaming `session/update` (`usage_update`, `current_model_update`, `config_option_update`) and `session/prompt` `usage`/`_meta` model IDs are re-checked against the same gate.

### 2.3 Layer-2 Permission Interception (`session/request_permission`)
- Intercepts server-initiated `session/request_permission` JSON-RPC requests according to `SceneSpec.trust`:
  - `read`: allows `read`/`search`/`think`; denies `edit`/`write`/`delete`/`move`, mutating `execute` commands, and sensitive credential paths (`~/.ssh`, `~/.aws`, `.env`, private keys).
  - `scoped-write`: allows reads inside `cwd` (excluding sensitive paths); allows writes/edits only when exposed target paths resolve inside `cwd` AND `declared_scope` (denying `.git/`, sensitive paths, and out-of-scope edits).
  - `external`: denies network/fetch tools unless `allow_external=True`; still enforces local write/sensitive-path blocks.
- Replies with the server's matching `allow_once`/`allow_always` or `reject_once`/`reject_always` option (or `cancelled` fallback).
- Explicitly framed as **Layer-2 Defense-in-Depth**: mandatory **Layer-3 post-run workspace snapshot verification** in `runner.py` (`snapshot_workspace` / `diff_workspace_snapshots`) always runs afterwards regardless of whether the agent asked permission.

### 2.4 Streaming, Cancellation & Telemetry
- Streams `session/update` (`agent_message_chunk`, `tool_call`, `tool_call_update`, `usage_update`) into `on_stdout_chunk`, `_capture_stream`, and `on_progress`.
- On `cancel_event` or wall-clock `timeout`, sends ACP `session/cancel` notification, waits brief grace (~0.5s) to harvest partial output, then force-terminates the process tree via `platform_io.terminate_process_tree()`.

## 3. Non-Goals

- Does not remove existing `pi` (`pi_guard_ext.ts`), native `<1s` `api`, `claude`, `codex`, or legacy `opencode`/`kimi`/`gemini` CLI adapters in `v1.7.0`.
- Does not add third-party Python dependencies (100% stdlib).
- Does not treat Layer-2 `session/request_permission` as a replacement for Layer-3 workspace snapshot auditing.

## 4. Acceptance Criteria

- `docs/specs/acp-adapter.md` aligned with implementation.
- `scripts/acp_client.py` added to `LEAF_MODULES` in `tests/test_architecture.py` (zero reverse/higher-layer imports, zero direct `selectors`/`fcntl`/`msvcrt`).
- Mock stdio ACP server tests (`tests/test_acp_client.py`) pass on `ubuntu-latest`, `macos-latest`, and `windows-latest`.
- Live smoke test verified against an installed ACP agent (`opencode acp`) with real read-back model verification.
