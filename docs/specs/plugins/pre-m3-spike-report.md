# Pre-M3 Research Spike Report (`#215` · M3-3)

- **Date**: 2026-12-28
- **Target**: Verify compliant invocation channels for `official/magpie-bridge` & `official/grok-bot`, plus red-team verification of M3-1 (`#213`) & M3-2 (`#214`) before building standalone Tier-2 plugin packages.
- **Boundary**: Public core `agent-offload` remains 100% vendor- and Magpie-agnostic (Spec `05` §1).

---

## 1. `official/magpie-bridge` Verified Local CLI Surface (Zero Private Auth Reads)

Live probe of `magpie --help` confirms first-class, non-secret JSON CLI contracts that eliminate any need to read `~/.config/magpie/plugin-auth.json`:

| Capability | Verified Local Command | Contract & Guardrails |
|---|---|---|
| **Tool Discovery** | `magpie tools [<name>]` | Enumerates MCP/plugin tools and parameter schemas exposed by the local Magpie instance |
| **Tool Execution** | `magpie tool <name> [--<param> <value>…] [<words>] [--json]` | Executes tool calls through the running local Magpie gateway (`trust_tier: external`); refuses unknown/missing params fail-closed |
| **Quota Visibility** | `magpie quota [<provider>] [--json]` | Non-secret JSON balance/window readout mapped cleanly to `plugin/handshake` `quota_hint` |
| **Installed Plugins** | `magpie plugin list --json` / `magpie plugin dump --json` | Discovers installed community plugins and active layers without exposing tokens |
| **Gateway Pools** | `magpie ls` / `magpie settings list --json` | Discovers active routing groups; MUST default `resolved_model_observable: false` under `quota_isolation: "shared_gateway"` (obeying `guard_policy.py` and `[COUNCIL_FAMILY_UNVERIFIED]`) |

**Decision**: `official/magpie-bridge` ships as a standalone Tier-2 `stdio-rpc` package invoking `magpie` subcommands strictly via `subprocess` under `plugin_rpc.py` empty-env isolation (`allowed_env: ["MAGPIE_ADDR", "MAGPIE_GATEWAY"]`), never reading Magpie auth files directly.

---

## 2. `official/grok-bot` Compliant Invocation Channels (Anti-Roadmap Aligned)

Audit of local `grok` CLI vs Grok Bot personal-agent channels against `ROADMAP.md` Anti-Roadmap (explicitly prohibiting cookie-scraping web-chat reverse proxies):

| Channel | Compliance | Capabilities | Verdict |
|---|---|---|---|
| **Official xAI Responses / Agent API** (`XAI_API_KEY`, server-side `web_search` + `x_search`) | ✅ Fully compliant | Live web + X deep research, citations, structured JSON, `previous_response_id` (`remote_session_id`), zero daemon | **Primary Tier-2 transport** for `official/grok-bot` (works out of the box on macOS/Linux/Windows; clean `needs_input(auth_login)` when API key/auth absent) |
| **Local `grok` CLI** (`grok agent` / `grok sessions` / `grok usage`) | ✅ Fully compliant | Already integrated as `builtin/grok-cli` (`grok` alias) for local coding tasks | Keep separate: `grok` stays `builtin/grok-cli` (no silent shadowing per Spec `00` §2.3) |
| **Cookie-scraping web-chat reverse proxies** | ❌ Prohibited | Fragile CAPTCHA/session scraping, violates Anti-Roadmap | **Explicitly rejected** for `official/*` tier |

**Decision**: `official/grok-bot` will run as a standalone Tier-2 `stdio-rpc` connector implementing all 5 JSON-RPC 2.0 methods (`handshake`, `discover`, `dispatch`, `resume`, `cancel`) against compliant official xAI/Grok Bot endpoints with `quota_isolation: "independent_consumer"`, `needs_input` linked resume, and `handoff_capsule` output.

---

## 3. Red-Team Verification of M3-1 (`#213`) & M3-2 (`#214`)

Verified via 465/465 cross-platform unit tests (Ubuntu 3.11/3.12, macOS 3.12, Windows 3.12) + 2-round adversarial `review-diff`:
- **Anti-Self-Approval Gate**: Confirmed MCP `offload(resume_from_job=...)` and non-TTY CLI callers are hard-blocked (`[HUMAN_APPROVAL_REQUIRED]`) on `approval`/`auth_login`/`captcha` without consuming the single-use `checkpoint_token`; `clarification` resumes cleanly.
- **Clipboard & SSRF Defense**: Confirmed POSIX single-quote + newline stripping blocks `$(...)` paste injection in UI pause cards; `validate_action_url` blocks `http://`, userinfo, `localhost`/`*.local`/`*.internal`, IPv4/IPv6 loopback/private/CGNAT/IPv4-mapped-IPv6, and decimal/hex IP literals.
- **Tier-2 RPC Isolation**: Confirmed `env={}` strips `SSH_AUTH_SOCK`, `NODE_OPTIONS`, `LD_PRELOAD`, `OPENAI_API_KEY`; `resolve_plugin_command` blocks attached `-cimport`/`-mhttp.server`, versioned `sys.executable` bypasses, and `..` script escapes; sidecar `.lock` passes Win32 `os.replace`; `scan_outbound_payload` blocks `--allow-external` omission, POSIX hardlinks, `>2 MiB` files, and secret regexes without echoing secret values.
