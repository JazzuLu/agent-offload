# Changelog

All notable changes to `agent-offload` are documented in this file.
This project follows [Semantic Versioning](https://semver.org/).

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
