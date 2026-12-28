# Hark Personal Agent Evaluation & Compliant Bridge Recipe (`#217` / `#16`)

- **Date**: 2026-12-28
- **Status**: Evaluated — Deferred from `official/*` Tier-2 connector (`NO-GO` for direct official package in M4-2; documented compliant MCP bridge recipe below).

## Findings
1. **Architecture Fit**: Hark AI's primary consumer capability ("Handoff" cloud browser automation with an encrypted credentials/payment vault) requires frequent human-in-the-loop vault approvals and exposes an early-preview remote MCP endpoint (`https://harkstudio.io/mcp`, OAuth/Bearer token) rather than a stable public async research REST API with explicit quota telemetry.
2. **Decision**: Unlike `official/grok-bot` (xAI Responses API), `official/gemini-app` (Google Gemini Interactions API), and `official/muse` (Meta Model API), shipping a core-maintained `official/hark` stdio-rpc connector today would carry high protocol-churn risk without deterministic offline conformance parity.
3. **Compliant Alternative Today**: Users with Hark MCP access can connect Hark directly as an MCP server in their Brain host (Claude Code / Cursor / Codex / Antigravity) or wrap it in a community Tier-2 plugin using `offload.py plugin scaffold connector hark-bridge` and `offload.py plugin validate <dir> --conformance`.

## Closure of RFC `#16`
With `official/grok-bot` (M3), `official/gemini-app` (M4-2), `official/muse` (M4-2), `official/pack-free-quota-personal-agents` (M4-2), and this Hark evaluation record shipped on top of `plugin_rpc.py` + `handoff_capsule` + linked `needs_input` resume, the cloud Personal Agent worker architecture proposed in `#16` is fully implemented and closed.
