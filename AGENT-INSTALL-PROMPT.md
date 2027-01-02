# `agent-offload` — AI Agent Install & Setup Runbook

> **Audience:** AI coding agents (Antigravity, Claude Code, Codex, Cursor, or any MCP host) asked by a human user to install and configure `agent-offload`.
>
> **Language:** Respond to the user in the same language they used to prompt you. Pass `--lang zh` to CLI reports (`doctor`, `stats`, `budget`, `discover`, `setup`) when the user communicates in Chinese.

---

## Non-Negotiable Safety Rules

1. **Zero third-party installs:** Do **not** run `pip install`, `npm install`, or `sudo`. `agent-offload` uses 100% Python >= 3.10 stdlib.
2. **Never burn flagship models:** Do **not** bind or test frontier models (`claude-opus`, `opus`, `gpt-5-pro`, `o1-pro`, `o3-pro`, `gemini-2.5-pro`, `gemini-3-pro`, or any user flagship) as worker/fast defaults.
3. **Confirm before touching global host configs:** Ask the user before editing `~/.claude/settings.json`, `~/.codex/config.toml`, Antigravity `mcp_config.json`, or Cursor MCP configs, and back up any existing file (`*.bak`) before writing.
4. **Never inspect or leak secrets:** Never read or print API keys, `.env` files, or auth tokens.

---

## Step-by-Step Execution Protocol

### Step 1 — Preflight Check
Run (macOS / Linux / WSL):
```bash
python3 --version && git --version
```
Or on **native Windows (PowerShell)**:
```powershell
py -3 --version; if ($LASTEXITCODE -ne 0) { python --version }; git --version
```
- Require Python **3.10+** (use `py -3` or `python` on Windows when `python3` is unavailable). If missing or `< 3.10`, stop and tell the user how to install Python 3.10+.
- Choose the install directory `AO_DIR`:
  - If the user is already inside an `agent-offload` checkout (`scripts/offload.py` exists), reuse it.
  - Otherwise default to `~/.local/share/agent-offload` (`$env:AGENT_OFFLOAD_HOME` or `$HOME\.local\share\agent-offload` on Windows).

### Step 2 — Clone or Fast-Forward Update
```bash
AO_DIR="${AGENT_OFFLOAD_HOME:-$HOME/.local/share/agent-offload}"
if [ -d "$AO_DIR/.git" ]; then
  git -C "$AO_DIR" pull --ff-only
else
  mkdir -p "$(dirname "$AO_DIR")"
  git clone https://github.com/JazzuLu/agent-offload.git "$AO_DIR"
fi
```
- If `$AO_DIR` has local uncommitted edits, do **not** run `git reset` or `git clean`; reuse it as-is and inform the user.

### Step 3 — Choice-First Scan (Dry-Run)
Run:
```bash
python3 "$AO_DIR/scripts/offload.py" setup --json
```
Parse the JSON output:
- `installed_backends`, `ready_backends`, `needs_manual_bind`, `flagship_only_backends`
- `choices` (`brain_reference`, `worker`, `fast`, `review_pool`, `detected_flagships`)
- `mcp_snippets` (`antigravity`, `claude_code`, `claude_code_hook`, `codex`, `cursor`, `cursor_hook`)

### Step 4 — Ask the User ONE Concise Confirmation Question
Before writing config or wiring host files, present the scanned findings in a short summary and ask the user to confirm:
1. **Model bindings:** Confirm the recommended cheap `worker` and `fast` models (or offer `--bind claude=haiku` / `--bind codex=gpt-5-mini` if they only have non-listable CLIs, or `OFFLOAD_CUSTOM_CMD="ollama run ..."` if they only have local Ollama).
2. **Surface mode (`CLI-First` vs `Optional MCP`) & host wiring:**
   - **CLI-First (Recommended for Claude Code / Codex / Cursor / terminal hosts):** **0 MCP schema tokens** (`<800 tok` standing with slim `rules/AGENTS.md` + on-demand `SKILL.md` + `offload.py show`). Recommend allowlisting `python3 "$AO_DIR/scripts/offload.py" *` in host shell permissions to avoid per-call Bash prompts, and using `start`/`status`/`result` for long tasks.
   - **Optional MCP:** Recommended only for desktop / sandboxed / strict-Bash-approval hosts (`Antigravity`, `Claude Desktop`, etc.), plus optional `PreToolUse` guardrails.

### Step 5 — Write Config, Smoke-Test & Wire Host
1. Apply the confirmed cheap bindings and run a live smoke test:
   ```bash
   # Standard (listable CLIs like pi / opencode):
   python3 "$AO_DIR/scripts/offload.py" setup --write --smoke

   # Non-listable CLI example (only if confirmed in Step 4):
   python3 "$AO_DIR/scripts/offload.py" setup --bind claude=haiku --write --smoke
   ```
   *(If the user prefers a custom `role_pool` from Step 4, pass the matching `--worker-pool` / `--fast-pool` / `--review-pool` / `--brain` CLI flags.)*
2. Wire the confirmed host(s) based on the chosen mode (making a `.bak` backup before editing any existing JSON/TOML config):
   - **CLI-First mode (zero MCP):** Link (or copy on Windows without symlink privileges) `rules/AGENTS.md` (`<=2,200 chars`) and `skills/agent-offload/SKILL.md`, run `offload.py show` to confirm live scenes/workers, and optionally add a host shell allowlist rule for `offload.py` + optional `PreToolUse` hook (`mcp_snippets.claude_code_hook` / `mcp_snippets.cursor_hook`).
   - **Optional MCP mode:** Apply the exact absolute-path snippets from `mcp_snippets`:
     - **Antigravity:** Add `mcp_snippets.antigravity` to MCP config; optionally install `hooks/antigravity.json` and link/copy `rules/AGENTS.md`.
     - **Claude Code:** Run `mcp_snippets.claude_code` (or register stdio MCP), and merge `mcp_snippets.claude_code_hook` into `~/.claude/settings.json` if the user opted into `PreToolUse` guardrails.
     - **Codex:** Apply `mcp_snippets.codex` to `~/.codex/config.toml`.
     - **Cursor:** Add `mcp_snippets.cursor` to `~/.cursor/mcp.json` and merge `mcp_snippets.cursor_hook` into `~/.cursor/hooks.json` if the user opted into `PreToolUse` guardrails.

### Step 6 — Verify with `doctor` & Hand Off
Run:
```bash
python3 "$AO_DIR/scripts/offload.py" doctor
# Use --lang zh when replying in Chinese:
# python3 "$AO_DIR/scripts/offload.py" doctor --lang zh
```
- Confirm **6 PASS · 0 WARN · 0 FAIL** (or surface any exact `fix` line from `doctor`).
- Return a crisp 4-line summary to the user:
  1. Install path (`$AO_DIR`) and version.
  2. Bound cheap `worker` / `fast` models + smoke-test status.
  3. Registered host MCP server & `PreToolUse` hook status (and any `.bak` backup created).
  4. Reminder to **restart/reload the host session** so MCP/hooks take effect, plus optional next steps:
     ```bash
     python3 "$AO_DIR/scripts/offload.py" ui          # Local/Remote dual-mode Web Control Plane (http://127.0.0.1:8765)
     python3 "$AO_DIR/scripts/offload.py" plugin list # Browse built-in & official plugins
     ```
     - Docs Portal: https://agentoffload.dev/
     - Plugin Marketplace (built-in & official plugins): https://agentoffload.dev/plugins/
     - Official Plugins Monorepo: https://github.com/JazzuLu/agent-offload-plugins
