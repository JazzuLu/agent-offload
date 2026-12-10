# agent-offload

> **One flagship Brain with an unbroken KV cache; cheap isolated Hands with mechanical guardrails.**

`agent-offload` is a **zero-dependency** MCP server and CLI for AI coding agents (Antigravity, Claude Code, Codex, Cursor, and any MCP client), with an optional Antigravity `PreToolUse` hook bundle.

- **MCP Server + CLI:** Works across Antigravity, Claude Code, Codex, Cursor, and any stdio MCP client on **macOS & Linux** (Windows via WSL).
- **PreToolUse Guard Hook (`hooks.json`):** Currently targets Antigravity tool names (`read_file`, `edit_file`, `write_file`, `run_command`, `invoke_subagent`).
- **Private State Storage:** Logs, trace cards, circuit breaker, round counters, and session indexes default to `$XDG_STATE_HOME/agent-offload` (`~/.local/state/agent-offload/`, mode `0700`/`0600`) instead of shared `/tmp`.

Instead of switching models mid-conversation (which invalidates prefix KV caches) or spinning up heavy `git worktree` factories for a 30–90 second search or diff review, `agent-offload` dispatches high-token reads, independent plans, adversarial diff reviews, and scoped edit-test loops to **whichever cheap local agent CLIs you already have installed** (`pi`, `opencode`, `kimi`, `claude`, `codex`, or any custom/ACP command) in an isolated child process.

![agent-offload v1.1 architecture](docs/assets/architecture.png)

---

## Why `agent-offload`?

Existing multi-agent tools split into two extremes:
- **Heavy worktree / tmux orchestrators** (`claude-squad`, `Vibe Kanban`, `Conductor`, `Superset`, `Gas Town`): great for hour-long parallel feature builds, but expensive to cold-start and rarely enforce cheap-model routing or loop caps.
- **Single-host plugins & prompt-only MCP bridges** (`pal-mcp-server`, `oh-my-opencode`, `oh-my-claudecode`, `claude-code-router`): either tied to one host/protocol or rely on prompt instructions and relaxed permission flags (`--yolo`) instead of code-enforced guardrails.

`agent-offload` fills the middle lane: **sub-minute, backend-agnostic offloading with deterministic, code-level safety rails.**

| Capability | `agent-offload` v1.2 | Prompt-only MCP Bridges | Heavy Worktree Factories |
| --- | --- | --- | --- |
| Preserves Brain KV cache | **Yes** (main thread never switches models) | Yes | Partial (separate sessions) |
| Pluggable CLIs (`pi` / `opencode` / `kimi` / `claude` / `codex` / `custom`) | **Yes** | Limited / API-only | Mostly Claude/Codex |
| Blocks unbound CLI default flagship models | **Code-enforced** | No | No |
| Read-only violation check across *all* backends | **Runtime guard (`pi`) + git porcelain & SHA-256** | Prompt / `--yolo` | Worktree isolation |
| Hard `max_rounds` loop cap & `config_error` fast-fail | **Code-enforced** (`rounds.json`, skips breaker) | Prompt-only | Rare |
| Third-party runtime dependencies | **Zero** (Python stdlib + optional Node TS guard) | Heavy | Heavy |

---

## Measured Cold-Start & Dogfooding Benchmarks

Real measurements from dogfooding `agent-offload` v1.1 on itself:

| Workload | Backend / Setting | Result |
| --- | --- | --- |
| Minimal file read (`plugin.json`, 6 lines) | `pi` vs `opencode` | **`pi`: 4.4s / 6.9k tok** vs `opencode`: 14.0s / 51.1k tok (**7.4× lower cold-start context tax**) |
| 3-way parallel market research + code audit | `offload.py batch` (`pi`, `medium`) | **1m42s wall clock** (3/3 succeeded, ~2.2× speedup vs serial, **73% KV cache hit** on code audit) |
| Adversarial self-review (`review-diff`) | `offload.py run -s review-diff` (`pi`, `medium`) | **66.6s**, **88% KV cache hit** (237.6k cached read), caught **3 real bugs** in our own v1.1 diff |
| Unconfigured CLI fast-fail | `kimi` without `/login` | **0.7s** `[CONFIG_ERROR]` fast-fail (skips circuit breaker, suggests `--backend pi`) |
| Connectivity smoke test | `setup --write --smoke` (`pi`, `fast`) | **1.1s–2.9s** `OK` |

---

## Mechanical Guardrails (v1.2)

![agent-offload v1.2 guardrails in action](docs/assets/guardrails-demo.png)

1. **First-run `setup` model scanner (handles single-CLI, single-model & Ollama setups)**: Scans listable CLIs in parallel (`pi --list-models`, `opencode models`), separates cheap/fast candidates from flagship models, falls back cleanly when a user only has 1 non-flagship local model (e.g. `ollama/llama3.1:8b`), flags flagship-only setups instead of writing a dead-end config, supports `--bind <backend>=<model>` for non-listable CLIs (`claude`, `codex`, `kimi`), optionally runs an isolated smoke test, and prints ready-to-paste MCP snippets with resolved local absolute paths.
2. **Bare-default flagship block + segment-boundary forbidden matcher**: Refuses to run an unbound CLI default model (`pi`/`opencode`/`kimi`/`claude`/`codex`) unless bound via `setup`/env or explicitly overridden with `--allow-default-model`. Built-in forbidden defaults target universal flagship tiers (`claude-opus`, `opus`, `gpt-5-pro`, `o1-pro`, `o3-pro`, `gemini-2.5-pro`, `gemini-3-pro`), and users can append custom router names in `~/.config/agent-offload/config.json` (`forbidden_models`). Matching uses path/token boundaries so `claude-opus-4` is blocked while `octopus-flash` passes cleanly.
3. **Universal read-only verification**: Combines the Pi runtime guard extension (`scripts/pi_guard_ext.ts` — path sandbox, read-only bash, wrap-up gate) with pre/post `git status --porcelain` + dirty-file SHA-256 hashing across **all backends** (`[READ_ONLY_VIOLATION]`), automatically deferring when a concurrent write task runs in the same repo batch. Non-git directories emit `[READ_ONLY_UNVERIFIED: not a git repo]` when no runtime guard is active.
4. **Session-to-backend binding**: Persists `resume_id → backend` in `session-index.json` (1h TTL) so cross-backend session reuse and unsupported resume attempts (`codex`, `custom`) fail cleanly before spawning.
5. **Code-enforced `max_rounds` counter**: Scenes declaring `max_rounds` (such as `review-diff: 2`) are tracked atomically in `rounds.json` keyed by `session_id` or `(scene, cwd)` — immune to prompt rewording — and escalate to Brain once reached (`force=true` resets).
6. **Non-retryable `config_error` fast-fail**: Auth/login/model errors (`401`/`403`, `No model configured`, `not logged in`) are classified strictly from failure `stderr`/exit codes (never normal assistant text), fail immediately without poisoning the 30-minute circuit breaker, and suggest ready fallback backends.

---

## Quick Start

### 1. Clone anywhere & run `setup`

```bash
git clone https://github.com/JazzuLu/agent-offload.git
cd agent-offload

# Dry-run scan: inspect installed CLIs, cheap vs flagship models, and local-path MCP snippets
python3 scripts/offload.py setup

# Atomically write ~/.config/agent-offload/config.json and run a live smoke test
python3 scripts/offload.py setup --write --smoke

# Only have Claude Code or Codex installed? Bind a cheap alias in one command:
python3 scripts/offload.py setup --bind claude=haiku --write --smoke
# Or for Codex:
python3 scripts/offload.py setup --bind codex=gpt-5-mini --write

# Only have local Ollama / aider (no supported CLI)? Use `custom`:
export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"

# Quick status check of backends and scenes
python3 scripts/offload.py discover
```

![agent-offload setup and smoke test](docs/assets/setup-smoke.png)

### 2. Manual config alternative (`~/.config/agent-offload/config.json`)

Kept strictly outside git (or override path via `AGENT_OFFLOAD_CONFIG`):

```json
{
  "default_backend": "pi",
  "forbidden_models": ["my-proxy/flagship-tier"],
  "backends": {
    "pi": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "google/gemini-2.5-flash"
    },
    "opencode": {
      "worker_model": "deepseek/deepseek-chat",
      "fast_model": "deepseek/deepseek-chat"
    },
    "claude": {
      "worker_model": "haiku",
      "fast_model": "haiku"
    }
  }
}
```

Supported environment overrides: `OFFLOAD_BACKEND`, `OFFLOAD_WORKER_MODEL`, `OFFLOAD_FAST_MODEL`, `OFFLOAD_PI_WORKER_MODEL`, `OFFLOAD_OPENCODE_MODEL`, `OFFLOAD_KIMI_MODEL`, `OFFLOAD_CUSTOM_CMD`, `OFFLOAD_FORBIDDEN_MODELS`, `OFFLOAD_PI_FFF_EXT`, `OFFLOAD_PI_WEB_EXT`, `AGENT_OFFLOAD_STATE_ROOT`.

### 3. Run scenes from CLI

```bash
# Fast read-only codebase research
python3 scripts/offload.py run --scene research --thinking medium --cwd /path/to/repo -p "Map where auth tokens are validated"

# Adversarial diff review (enforces max_rounds=2 automatically)
python3 scripts/offload.py run --scene review-diff --cwd /path/to/repo -p "Review git diff HEAD~1"

# Parallel read/research batch from stdin
python3 scripts/offload.py batch --cwd /path/to/repo --tasks-json - <<'EOF'
[
  {"label": "auth", "scene": "research", "thinking": "medium", "prompt": "Trace token verification"},
  {"label": "tests", "scene": "research", "thinking": "medium", "prompt": "Find missing edge-case tests"}
]
EOF
```

> **Tip for zsh/bash users:** Wrap prompts containing backticks or `$` in a single-quoted heredoc (`PROMPT=$(cat <<'EOF' ... EOF)`) before passing `-p "$PROMPT"` so your shell doesn't expand them.

### 4. Register as an MCP Server or Plugin

`python3 scripts/offload.py setup` prints copy-paste snippets with your exact local absolute path (works from any clone location) for:
- **Antigravity**: paste the printed `mcpServers` block into `~/.gemini/config/mcp_config.json`, or symlink this directory into `~/.gemini/config/plugins/agent-offload` to also enable the `PreToolUse` guard hook and rules.
- **Claude Code**: `claude mcp add agent-offload -- python3 /abs/path/to/agent-offload/scripts/mcp_server.py`
- **Codex**: add the printed `[mcp_servers.agent-offload]` block to `~/.codex/config.toml`.
- **Cursor / Other MCP Clients**: paste the printed stdio `command`/`args` JSON block.

Exposed MCP tools (5): `offload_discover`, `offload_setup` (defaults to `write: false, smoke: false`), `offload_run`, `offload_fast`, `offload_batch`.

---

## Built-in Markdown Scenes

Drop a `.md` file into `~/.config/agent-offload/scenes/` (user-wide) or `<repo>/.agent-offload/scenes/` (project-specific) to add or override scenes:

| Scene | Access | Tier | Default Thinking | Hard Limits | Best For |
| --- | --- | --- | --- | --- | --- |
| `research` | `read` | `worker` | `medium` | `max_turns=10` | Multi-file exploration, codebase mapping, web research |
| `exec` | `write` | `worker` | `high` | `max_turns=16` | Scoped edits, refactors, targeted test-fix loops |
| `fast` | `read` | `fast` | `low` | `max_turns=6` | Summaries, extraction, log filtering, formatting |
| `independent-plan` | `read` | `worker` | `high` | `max_turns=10` | Architecture / PM second opinions before coding |
| `review-diff` | `read` | `worker` | `high` | `max_turns=10`, **`max_rounds=2`** | Adversarial diff & PR review |
| `fact-check` | `read` | `worker` | `medium` | `max_turns=10` | Per-claim verification with source citations |

---

## Troubleshooting (Linux / `nvm` / Windows / Non-Git)

- **Node-based CLIs (`pi`, `claude`, `codex`) fail with `env: 'node': No such file or directory` over non-interactive SSH / MCP**: On Linux hosts using `nvm`, non-interactive shells don't source `~/.bashrc`. Ensure your nvm bin directory (e.g. `$HOME/.nvm/versions/node/<ver>/bin`) is in `PATH` or symlink `node` and your CLIs into `/usr/local/bin` / `~/.local/bin`.
- **Worker times out `mid-thinking` on a huge edit brief**: Split the work into smaller single-file or incremental briefs, list exact `--files`, or lower `--thinking medium`.
- **Non-git workspaces**: Read-only scenes on non-Pi backends cannot diff `git status`, so they emit `[READ_ONLY_UNVERIFIED: not a git repo]`. Use `pi` (which enforces the runtime guard extension) or run inside a git repo for full read-only verification.
- **Windows**: Supported via **WSL** (macOS and Linux are natively supported for POSIX `flock` and process-group kill).

---

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT
