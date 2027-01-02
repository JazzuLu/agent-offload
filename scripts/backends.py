#!/usr/bin/env python3
"""Pluggable backend adapters and auto-discovery for agent-offload.

Supports offloading work to whichever cheap/fast coding agent CLIs are installed
on the user's machine (pi, opencode, kimi, claude, codex, or custom/ACP shell
command), without hardcoding private model routes or user-specific paths.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import acp_client  # noqa: E402
from api_client import api_backend_configured  # noqa: E402
import guard_policy  # noqa: E402
import platform_io  # noqa: E402
import plugin_registry  # noqa: E402

USER_CONFIG_PATH = pathlib.Path(
    os.environ.get("AGENT_OFFLOAD_CONFIG", str(pathlib.Path.home() / ".config/agent-offload/config.json"))
)

EXT_GUARD = pathlib.Path(__file__).resolve().parent / "pi_guard_ext.ts"
_DEFAULT_EXT_FFF = pathlib.Path.home() / ".pi/agent/npm/node_modules/@ff-labs/pi-fff/src/index.ts"
_DEFAULT_EXT_WEB = pathlib.Path.home() / ".pi/agent/npm/node_modules/pi-web-access/dist"


def get_pi_fff_ext() -> pathlib.Path | None:
    env_p = os.environ.get("OFFLOAD_PI_FFF_EXT", "").strip()
    p = pathlib.Path(env_p).expanduser() if env_p else _DEFAULT_EXT_FFF
    return p if p.exists() else None


def get_pi_web_ext() -> pathlib.Path | None:
    env_p = os.environ.get("OFFLOAD_PI_WEB_EXT", "").strip()
    p = pathlib.Path(env_p).expanduser() if env_p else _DEFAULT_EXT_WEB
    return p if p.exists() else None


def default_state_root() -> pathlib.Path:
    """Private per-user state root (XDG state dir first; avoids shared /tmp leaks)."""
    override = os.environ.get("AGENT_OFFLOAD_STATE_ROOT", "").strip()
    if override:
        return pathlib.Path(override).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg:
        return pathlib.Path(xdg).expanduser() / "agent-offload"
    try:
        home = pathlib.Path.home()
        if str(home) and home.exists():
            return home / ".local" / "state" / "agent-offload"
    except Exception:
        pass
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return pathlib.Path(tempfile.gettempdir()) / f"agent-offload-{uid}"


DEFAULT_FORBIDDEN_MODELS = (
    "claude-opus",
    "opus",
    "claude-sonnet-4-5",
    "gpt-5-pro",
    "gpt-5",
    "o1-pro",
    "o3-pro",
    "gemini-2.5-pro",
    "gemini-3-pro",
    "grok-4.7",
)
_CHEAP_VARIANT_TOKENS = guard_policy._CHEAP_VARIANT_TOKENS
_EXPLICIT_CHEAP_EXCEPTIONS = guard_policy._EXPLICIT_CHEAP_EXCEPTIONS

NON_LISTABLE_HINTS: dict[str, dict[str, str]] = {
    "claude": {
        "suggested_worker": "haiku",
        "suggested_fast": "haiku",
        "bind_example": "claude=haiku",
        "note": "Claude Code CLI has no non-interactive model list; bind a cheap Haiku tier via `setup --bind claude=haiku --write`.",
    },
    "codex": {
        "suggested_worker": "<cheap-codex-model>",
        "suggested_fast": "<cheap-codex-model>",
        "bind_example": "codex=<cheap-codex-model>",
        "note": "Codex CLI has no non-interactive model list; bind your current cheap mini/fast model via `setup --bind codex=<cheap-model> --write` (run `catalog sync` + `inventory --json` for live pricing).",
    },
    "kimi": {
        "suggested_worker": "<your-kimi-model>",
        "suggested_fast": "<your-kimi-model>",
        "bind_example": "kimi=<model>",
        "note": "Kimi CLI has no non-interactive model list; run `/login` first, then bind via `setup --bind kimi=<model> --write`.",
    },
    "gemini": {
        "suggested_worker": "<cheap-flash-model>",
        "suggested_fast": "<cheap-flash-lite-model>",
        "bind_example": "gemini=<cheap-flash-model>",
        "note": "Gemini CLI has no non-interactive model list; bind a current cheap Flash tier via `setup --bind gemini=<cheap-flash-model> --write` (run `catalog sync` for live pricing).",
    },
    "api": {
        "suggested_worker": "<cheap-api-model>",
        "suggested_fast": "<cheap-fast-model>",
        "bind_example": "api=<cheap-api-model>",
        "note": "Zero-cold-start HTTP API backend (OpenAI-compat / Anthropic / Gemini / Ollama); bind via `setup --bind api=<cheap-model> --write` and set `api_key_env` (or `OFFLOAD_API_KEY` / `OLLAMA_HOST`).",
    },
}

COLD_START_NOTES: dict[str, str] = {
    "pi": "Lowest cold-start context (~7k tok) + full runtime guard extension (path sandbox, exec write-scope, read-only bash, credential block, wrap-up gate).",
    "opencode": "Higher cold-start context (~50k tok, ~7x pi); no native read-only CLI flag or runtime hook (post-run git porcelain/SHA-256 audit only).",
    "kimi": "Requires local `/login` and configured model; omits `--auto` on read, no runtime hook (post-run git audit only).",
    "claude": "Uses CLI `--permission-mode plan` for read-only scenes + post-run git audit.",
    "grok": "Native Grok Build CLI (`grok -p --output-format json`) with `--permission-mode plan` + read-only tool allowlist + native session resume & high KV cache affinity.",
    "codex": "Uses OS sandbox (`--sandbox read-only` / `workspace-write`) + post-run git audit; session resume not supported.",
    "gemini": "Headless `gemini -p --output-format json` for read-only scenes (never passes `--yolo`; write scenes blocked; post-run git audit).",
    "api": "Zero-cold-start stdlib HTTP adapter (<1s for `fast`/pure-text across OpenAI-compat, Anthropic, Gemini, Ollama); tool-less read-only.",
    "acp": "Generic ACP protocol worker (JSON-RPC over stdio) with ACP permission callbacks + post-run git audit.",
    "custom": "User-defined CLI/ACP command via OFFLOAD_CUSTOM_CMD (e.g. Ollama / aider); post-run git audit only.",
}

READ_ONLY_GUARD_TIERS: dict[str, str] = {
    "codex": "os_sandbox",
    "pi": "runtime_hook",
    "acp": "acp_permission",
    "claude": "cli_plan",
    "grok": "cli_plan",
    "api": "toolless_api",
    "opencode": "post_run_audit",
    "kimi": "post_run_audit",
    "gemini": "post_run_audit",
    "custom": "post_run_audit",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_TOKEN_SPLIT_RE = re.compile(r"[-._:@]+")
_VENDOR_PREFIX_TOKENS = frozenset({
    "claude", "gemini", "gpt", "openai", "anthropic", "google",
    "zai", "sn", "grok", "o1", "o3", "2", "3", "4", "5", "v1", "v2", "v3", "v4", "v5",
})
_FAST_TOKENS = frozenset({"fast", "lite", "nano", "haiku", "free"})
_CHEAP_TOKENS = frozenset({"worker", "flash", "mini", "deepseek", "glm", "qwen", "balanced"})
_EXPENSIVE_EXTRA_TOKENS = frozenset({"max", "ultra", "flagship"})

_CONFIG_ERROR_PATTERNS: tuple[tuple[str, str], ...] = (
    ("no model configured", "no model configured"),
    ("not logged in", "not logged in"),
    ("not authenticated", "not authenticated"),
    ("please login", "login required"),
    ("run /login", "login required (/login)"),
    ("login required", "login required"),
    ("invalid api key", "invalid API key"),
    ("invalid_api_key", "invalid API key"),
    ("missing api key", "missing API key"),
    ("no api key", "missing API key"),
    ("api key not found", "missing API key"),
    ("authentication failed", "authentication failed"),
    ("auth failed", "authentication failed"),
    ("401 unauthorized", "HTTP 401 unauthorized"),
    ("403 forbidden", "HTTP 403 forbidden"),
    ("http 401", "HTTP 401 unauthorized"),
    ("http 403", "HTTP 403 forbidden"),
    ("status 401", "HTTP 401 unauthorized"),
    ("status 403", "HTTP 403 forbidden"),
    ("error 401", "HTTP 401 unauthorized"),
    ("error 403", "HTTP 403 forbidden"),
    ("unauthorized", "unauthorized (auth error)"),
    ("model not found", "model not found"),
    ("unknown model", "unknown model"),
    ("invalid model", "invalid model"),
    ("provider not configured", "provider not configured"),
    ("no provider configured", "no provider configured"),
)


def user_config_path() -> pathlib.Path:
    return pathlib.Path(os.environ.get("AGENT_OFFLOAD_CONFIG", str(USER_CONFIG_PATH))).expanduser()


def load_user_config() -> dict[str, Any]:
    path = user_config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_user_config(cfg: dict[str, Any]) -> pathlib.Path:
    path = user_config_path()
    parent_existed = path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not parent_existed or path.parent.resolve() == USER_CONFIG_PATH.parent.resolve():
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    payload = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        platform_io.atomic_replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def get_forbidden_models() -> tuple[str, ...]:
    cfg = load_user_config()
    extra_env = os.environ.get("OFFLOAD_FORBIDDEN_MODELS", "").strip()
    items: list[str] = list(DEFAULT_FORBIDDEN_MODELS)
    try:
        import catalog

        for model_key, meta in catalog.MODEL_CATALOG.items():
            if isinstance(meta, dict) and meta.get("tier") == "brain":
                items.append(str(model_key).strip().lower())
    except Exception:
        pass
    if isinstance(cfg.get("forbidden_models"), list):
        items.extend(str(x).strip().lower() for x in cfg["forbidden_models"] if str(x).strip())
    if extra_env:
        items.extend(x.strip().lower() for x in extra_env.split(",") if x.strip())
    return tuple(dict.fromkeys(items))


def _tokenize_segment(seg: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT_RE.split(seg.strip().lower()) if t]


def _matches_rule_tokens(cand_toks: list[str], r_toks: list[str], *, check_prefix: bool) -> bool:
    m = len(r_toks)
    if m == 0 or len(cand_toks) < m:
        return False
    rule_has_cheap = bool(set(r_toks) & _CHEAP_VARIANT_TOKENS)
    if not check_prefix:
        if cand_toks[:m] != r_toks:
            return False
        suffix = cand_toks[m:]
        if not rule_has_cheap and (set(suffix) & _CHEAP_VARIANT_TOKENS):
            return False
        return True
    for i in range(len(cand_toks) - m + 1):
        if cand_toks[i : i + m] == r_toks:
            prefix = cand_toks[:i]
            suffix = cand_toks[i + m :]
            if not rule_has_cheap and (set(suffix) & _CHEAP_VARIANT_TOKENS):
                continue
            if i == 0 or all(tok in _VENDOR_PREFIX_TOKENS or tok.isdigit() for tok in prefix):
                return True
    return False


def _match_forbidden_rules(
    raw: str,
    parts: list[str],
    leaf_tokens: list[str],
    rules: tuple[str, ...],
) -> tuple[bool, str]:
    for rule in rules:
        r = rule.strip().lower()
        if not r:
            continue
        if "/" in r:
            r_parts = [p for p in r.split("/") if p]
            n = len(r_parts)
            if n == 0 or len(parts) < n:
                continue
            r_last_toks = _tokenize_segment(r_parts[-1])
            for i in range(len(parts) - n + 1):
                if parts[i : i + n - 1] == r_parts[:-1]:
                    cand_last_toks = _tokenize_segment(parts[i + n - 1])
                    if _matches_rule_tokens(cand_last_toks, r_last_toks, check_prefix=False):
                        return True, rule
        else:
            r_toks = _tokenize_segment(r)
            if _matches_rule_tokens(leaf_tokens, r_toks, check_prefix=True):
                return True, rule
    return False, ""


def is_forbidden_model(model: str, forbidden: tuple[str, ...] | list[str] | None = None) -> tuple[bool, str]:
    """Unified segment/word-boundary & 2-tier flagship model gate (spec §2.3)."""
    raw = (model or "").strip().lower()
    if not raw:
        return False, ""
    parts = [p for p in raw.split("/") if p]
    if not parts:
        return False, ""
    leaf_tokens = _tokenize_segment(parts[-1])

    # Explicit custom rule list passed by caller (e.g., unit tests / policy probes)
    if forbidden is not None:
        return _match_forbidden_rules(raw, parts, leaf_tokens, tuple(forbidden))

    # 1. Collect explicit user-configured forbidden_models (absolute ceiling for exact/custom bans)
    cfg = load_user_config()
    user_rules: list[str] = [str(x).strip().lower() for x in (cfg.get("forbidden_models") or []) if str(x).strip()]
    extra_env = os.environ.get("OFFLOAD_FORBIDDEN_MODELS", "").strip()
    if extra_env:
        user_rules.extend(x.strip().lower() for x in extra_env.split(",") if x.strip())
    user_rules_set = set(user_rules)

    # 2. Exact canonical match in _EXPLICIT_CHEAP_EXCEPTIONS -> allow unless explicitly banned by user
    ref = guard_policy.parse_model_ref(raw)
    if ref.leaf in _EXPLICIT_CHEAP_EXCEPTIONS or ref.canonical_base in _EXPLICIT_CHEAP_EXCEPTIONS:
        for exact_cand in (raw, ref.leaf, ref.canonical_base):
            if exact_cand and exact_cand in user_rules_set:
                return True, exact_cand
        return False, ""

    # 3. Evaluate user-configured forbidden_models
    if user_rules:
        hit_u, rule_u = _match_forbidden_rules(raw, parts, leaf_tokens, tuple(dict.fromkeys(user_rules)))
        if hit_u:
            return True, rule_u

    # 4. Built-in DEFAULT_FORBIDDEN_MODELS rules (preserves specific rule labels like `grok-4.7`)
    hit_d, rule_d = _match_forbidden_rules(raw, parts, leaf_tokens, DEFAULT_FORBIDDEN_MODELS)
    if hit_d:
        return True, rule_d

    # 5. Unified 2-tier flagship gate (hard flagship tokens + generation stems without cheap variant)
    reason = guard_policy.flagship_match_reason(model)
    if reason:
        return True, reason
    return False, ""


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def classify_model(model: str) -> str:
    """Heuristically classify a model ID as flagship, fast, cheap, or unclassified."""
    if not model or not model.strip():
        return "unclassified"
    if is_forbidden_model(model)[0]:
        return "flagship"
    low = model.strip().lower()
    parts = [p for p in low.split("/") if p]
    leaf_tokens = set(_tokenize_segment(parts[-1])) if parts else set()
    if leaf_tokens & _EXPENSIVE_EXTRA_TOKENS:
        return "flagship"
    if low.endswith(("/fast", "group/fast", "quick/fast")) or (leaf_tokens & _FAST_TOKENS):
        return "fast"
    if low.endswith(("/worker", "group/worker", "quick/balanced")) or (leaf_tokens & _CHEAP_TOKENS):
        return "cheap"
    return "unclassified"


def _score_worker_candidate(model: str) -> tuple[int, str]:
    low = model.lower()
    parts = [p for p in low.split("/") if p]
    leaf_tokens = set(_tokenize_segment(parts[-1])) if parts else set()
    if low.endswith("/group/worker") or low.endswith("group/worker"):
        return (0, low)
    if "worker" in leaf_tokens:
        return (1, low)
    if "deepseek" in leaf_tokens or "glm" in leaf_tokens:
        return (2, low)
    if "flash" in leaf_tokens or "mini" in leaf_tokens or "haiku" in leaf_tokens:
        return (3, low)
    if "free" in leaf_tokens or "qwen" in leaf_tokens:
        return (4, low)
    return (5, low)


def _score_fast_candidate(model: str) -> tuple[int, str]:
    low = model.lower()
    parts = [p for p in low.split("/") if p]
    leaf_tokens = set(_tokenize_segment(parts[-1])) if parts else set()
    if low.endswith("/group/fast") or low.endswith("group/fast"):
        return (0, low)
    if "fast" in leaf_tokens:
        return (1, low)
    if "free" in leaf_tokens or "lite" in leaf_tokens or "nano" in leaf_tokens:
        return (2, low)
    if "haiku" in leaf_tokens or "flash" in leaf_tokens or "mini" in leaf_tokens:
        return (3, low)
    return (4, low)


def recommend_models(models: list[str]) -> dict[str, Any]:
    buckets: dict[str, list[str]] = {"cheap": [], "fast": [], "flagship": [], "unclassified": []}
    for m in models:
        buckets[classify_model(m)].append(m)

    fallback_reason: str | None = None
    worker_pool = buckets["cheap"] + buckets["fast"]
    fast_pool = buckets["fast"] + buckets["cheap"]

    if worker_pool:
        worker_model = min(worker_pool, key=_score_worker_candidate)
        fast_model = min(fast_pool, key=_score_fast_candidate) if fast_pool else worker_model
    elif buckets["unclassified"]:
        # Single-model or local-model machine (e.g. ollama/llama3.1:8b): safe to bind non-flagship model with notice
        worker_model = buckets["unclassified"][0]
        fast_model = buckets["unclassified"][0]
        fallback_reason = "only_non_flagship_model"
    else:
        worker_model = None
        fast_model = None
        if buckets["flagship"]:
            fallback_reason = "flagship_only"

    return {
        "worker_model": worker_model,
        "fast_model": fast_model,
        "cheap": buckets["cheap"],
        "fast": buckets["fast"],
        "flagship": buckets["flagship"],
        "unclassified": buckets["unclassified"],
        "fallback_reason": fallback_reason,
    }


def parse_pi_models(output: str) -> list[str]:
    clean = strip_ansi(output)
    models: list[str] = []
    seen: set[str] = set()
    for ln in clean.splitlines():
        s = ln.strip()
        if not s:
            continue
        cols = s.split()
        if not cols:
            continue
        if cols[0].lower() == "provider" and len(cols) >= 2 and cols[1].lower() == "model":
            continue
        if set(s) <= {"-", "=", " "}:
            continue
        if len(cols) >= 2:
            prov, mod = cols[0], cols[1]
            cand = mod if mod.startswith(f"{prov}/") else f"{prov}/{mod}"
        else:
            cand = cols[0]
        if cand not in seen:
            seen.add(cand)
            models.append(cand)
    return models


def parse_opencode_models(output: str) -> list[str]:
    clean = strip_ansi(output)
    models: list[str] = []
    seen: set[str] = set()
    for ln in clean.splitlines():
        s = ln.strip()
        if not s or " " in s or "/" not in s:
            continue
        if s.startswith(("#", "-", "http://", "https://")):
            continue
        if s not in seen:
            seen.add(s)
            models.append(s)
    return models


def parse_grok_models(output: str) -> list[str]:
    """Parse `grok models` output (bullet lines like `* grok-4.7 (default)` / `- grok-4.7-build-fast`)."""
    models: list[str] = []
    in_section = False
    for raw in strip_ansi(output).splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.lower().startswith("available models"):
            in_section = True
            continue
        if line.startswith(("* ", "- ")) and (in_section or "grok" in line.lower()):
            tok = line[2:].strip().split()[0]
            if tok and not tok.startswith("-"):
                models.append(tok)
    return list(dict.fromkeys(models))


def classify_config_error(stderr: str, returncode: int, extra_error: str = "") -> str | None:
    """Detect non-retryable auth/config/model errors from failure metadata only (never assistant text)."""
    if returncode == 0 and not extra_error:
        return None
    haystack = strip_ansi(f"{stderr or ''}\n{extra_error or ''}").lower()
    if not haystack.strip():
        return None
    for needle, label in _CONFIG_ERROR_PATTERNS:
        if needle in haystack:
            return label
    return None


def scan_backend_models(name: str, timeout: int = 8) -> dict[str, Any]:
    info = detect_backend(name)
    base: dict[str, Any] = {
        "name": info.name,
        "installed": info.available,
        "binary": info.binary,
        "supports_runtime_guard": info.supports_runtime_guard,
        "supports_resume": info.supports_resume,
        "configured_worker": info.default_worker_model,
        "configured_fast": info.default_fast_model,
        "bound": bool(info.default_worker_model or info.default_fast_model or info.name == "custom"),
        "cold_start_note": COLD_START_NOTES.get(info.name, info.notes),
        "models": [],
        "recommendations": recommend_models([]),
        "auth_status": "not_installed" if not info.available else "unknown",
        "scan_error": None,
        "scan_note": "",
    }
    if not info.available or not info.binary:
        return base

    probe_cmd: list[str] | None = None
    parser = None
    if info.name == "pi":
        probe_cmd = [info.binary, "--list-models"]
        parser = parse_pi_models
    elif info.name == "opencode":
        probe_cmd = [info.binary, "models"]
        parser = parse_opencode_models
    elif info.name == "grok":
        probe_cmd = [info.binary, "models"]
        parser = parse_grok_models
    else:
        hint = NON_LISTABLE_HINTS.get(info.name)
        if hint:
            base["scan_note"] = hint["note"]
            base["manual_bind_hint"] = hint
        else:
            base["scan_note"] = (
                f"CLI '{info.name}' uses user-configured command template; ready once OFFLOAD_CUSTOM_CMD or backends.custom.cmd is set."
            )
        base["auth_status"] = "bound_ready" if base["bound"] else "needs_manual_bind"
        return base

    try:
        proc = subprocess.run(
            probe_cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except subprocess.TimeoutExpired:
        base["scan_error"] = f"model scan timed out after {timeout}s"
        base["auth_status"] = "scan_timeout"
        return base
    except OSError as exc:
        base["scan_error"] = str(exc)
        base["auth_status"] = "error"
        return base

    cfg_err = classify_config_error(proc.stderr or "", proc.returncode, proc.stdout if proc.returncode != 0 else "")
    if cfg_err:
        base["scan_error"] = cfg_err
        base["auth_status"] = "config_error"
        return base

    if proc.returncode != 0:
        snip = strip_ansi((proc.stderr or proc.stdout or "").strip())[:240]
        base["scan_error"] = f"exit_code={proc.returncode}" + (f": {snip}" if snip else "")
        base["auth_status"] = "error"
        return base

    models = parser(proc.stdout or "")
    recs = recommend_models(models)
    base["models"] = models
    base["recommendations"] = recs
    if not models:
        base["auth_status"] = "empty_models"
    elif recs.get("fallback_reason") == "flagship_only":
        base["auth_status"] = "flagship_only"
    else:
        base["auth_status"] = "ready"
    return base


def scan_all_backends(timeout: int = 8) -> list[dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(KNOWN_BACKENDS)) as pool:
        futs = {pool.submit(scan_backend_models, name, timeout): name for name in KNOWN_BACKENDS}
        for fut in concurrent.futures.as_completed(futs):
            name = futs[fut]
            try:
                results[name] = fut.result()
            except Exception as exc:
                results[name] = {
                    "name": name,
                    "installed": False,
                    "binary": None,
                    "bound": False,
                    "models": [],
                    "recommendations": recommend_models([]),
                    "auth_status": "error",
                    "scan_error": str(exc),
                    "cold_start_note": COLD_START_NOTES.get(name, ""),
                }
    return [results[name] for name in KNOWN_BACKENDS]


def generate_mcp_snippets(plugin_dir: str | pathlib.Path) -> dict[str, str]:
    root = pathlib.Path(plugin_dir).resolve()
    server_script = str(root / "scripts" / "mcp_server.py")
    guard_path = str(root / "scripts" / "pre_tool_guard.py")
    py_cmd = platform_io.python_command()
    ag_json = json.dumps(
        {
            "mcpServers": {
                "agent-offload": {
                    "command": py_cmd,
                    "args": [server_script],
                }
            }
        },
        ensure_ascii=False,
        indent=2,
    )
    cc_cmd = platform_io.format_cli_command(
        ["claude", "mcp", "add", "agent-offload", "--", py_cmd, server_script]
    )
    cc_hook_json = json.dumps(
        {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Read|Edit|MultiEdit|Write|Bash|Agent|Task",
                        "hooks": [
                            {
                                "type": "command",
                                "command": platform_io.format_cli_command([py_cmd, guard_path]),
                                "timeout": 5,
                            }
                        ],
                    }
                ]
            }
        },
        ensure_ascii=False,
        indent=2,
    )
    codex_toml = (
        "[mcp_servers.agent-offload]\n"
        f"command = {json.dumps(py_cmd)}\n"
        f"args = [{json.dumps(server_script)}]\n"
    )
    cursor_json = json.dumps(
        {
            "mcpServers": {
                "agent-offload": {
                    "command": py_cmd,
                    "args": [server_script],
                }
            }
        },
        ensure_ascii=False,
        indent=2,
    )
    cursor_guard_cmd = platform_io.format_cli_command([py_cmd, guard_path])
    cursor_hook_json = json.dumps(
        {
            "version": 1,
            "hooks": {
                "preToolUse": [
                    {
                        "matcher": "Shell|Read|Write|StrReplace|Edit|Task",
                        "command": cursor_guard_cmd,
                        "timeout": 5,
                        "failClosed": False,
                    }
                ],
                "subagentStart": [
                    {
                        "command": cursor_guard_cmd,
                        "timeout": 5,
                        "failClosed": False,
                    }
                ],
                "subagentStop": [
                    {
                        "command": cursor_guard_cmd,
                        "timeout": 5,
                        "failClosed": False,
                    }
                ],
            },
        },
        ensure_ascii=False,
        indent=2,
    )
    return {
        "server_script": server_script,
        "antigravity": ag_json,
        "claude_code": cc_cmd,
        "claude_code_hook": cc_hook_json,
        "codex": codex_toml,
        "cursor": cursor_json,
        "cursor_hook": cursor_hook_json,
    }


def _which_with_fallbacks(name: str, extra_paths: tuple[str, ...] = ()) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for p in extra_paths:
        expanded = os.path.expanduser(p)
        candidates = [expanded]
        if platform_io.is_windows() and not os.path.splitext(expanded)[1]:
            pathext = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
            candidates.extend(
                expanded + ext.lower()
                for ext in pathext.split(";")
                if ext.strip() and ext.lower() in (".exe", ".cmd", ".bat", ".com")
            )
        for candidate in candidates:
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


@dataclass(frozen=True)
class BackendInfo:
    name: str
    available: bool
    binary: str | None
    supports_runtime_guard: bool
    supports_resume: bool
    supports_json_telemetry: bool
    default_worker_model: str | None
    default_fast_model: str | None
    notes: str = ""

    @property
    def read_only_guard_tier(self) -> str:
        """Exact read-only enforcement tier: os_sandbox | runtime_hook | cli_plan | toolless_api | post_run_audit."""
        return READ_ONLY_GUARD_TIERS.get(self.name, "post_run_audit")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "available": self.available,
            "binary": self.binary,
            "supports_runtime_guard": self.supports_runtime_guard,
            "read_only_guard_tier": self.read_only_guard_tier,
            "supports_resume": self.supports_resume,
            "supports_json_telemetry": self.supports_json_telemetry,
            "default_worker_model": self.default_worker_model,
            "default_fast_model": self.default_fast_model,
            "notes": self.notes,
        }


def _cfg_model(backend: str, tier: str) -> str | None:
    # 1. Backend+tier specific env, e.g. OFFLOAD_PI_WORKER_MODEL / OFFLOAD_PI_FAST_MODEL
    b_up = backend.upper()
    t_up = tier.upper()
    for key in (
        f"OFFLOAD_{b_up}_{t_up}_MODEL",
        f"OFFLOAD_{b_up}_MODEL",
        f"OFFLOAD_{t_up}_MODEL",
    ):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    # 2. User local config (~/.config/agent-offload/config.json)
    cfg = load_user_config()
    b_cfg = (cfg.get("backends") or {}).get(backend) or {}
    if isinstance(b_cfg, dict):
        val = str(b_cfg.get(f"{tier}_model") or b_cfg.get("model") or "").strip()
        if val:
            return val
    return None


def _windows_npm_fallback(binary: str) -> tuple[str, ...]:
    """Return Windows global npm shim path (`%APPDATA%\\npm\\<binary>`) when available."""
    if not platform_io.is_windows():
        return ()
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return ()
    return (os.path.join(appdata, "npm", binary),)


def detect_backend(name: str) -> BackendInfo:
    key = name.strip().lower()
    if key == "pi":
        bin_p = os.environ.get("OFFLOAD_PI_BIN") or _which_with_fallbacks(
            "pi", ("~/.local/bin/pi", *_windows_npm_fallback("pi"))
        )
        return BackendInfo(
            name="pi",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=EXT_GUARD.exists(),
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("pi", "worker"),
            default_fast_model=_cfg_model("pi", "fast"),
            notes="Full runtime guard ext (path sandbox, read-only bash, wrap-up gate) + exact cache/thinking telemetry.",
        )
    if key == "opencode":
        bin_p = os.environ.get("OFFLOAD_OPENCODE_BIN") or _which_with_fallbacks(
            "opencode", ("~/.opencode/bin/opencode", "~/.local/bin/opencode", *_windows_npm_fallback("opencode"))
        )
        return BackendInfo(
            name="opencode",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=False,
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("opencode", "worker"),
            default_fast_model=_cfg_model("opencode", "fast"),
            notes="Headless `opencode run --format json --archived` with multi-provider models & native session resume.",
        )
    if key == "kimi":
        bin_p = os.environ.get("OFFLOAD_KIMI_BIN") or _which_with_fallbacks(
            "kimi", ("~/.kimi-code/bin/kimi", "~/.local/bin/kimi", *_windows_npm_fallback("kimi"))
        )
        return BackendInfo(
            name="kimi",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=False,
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("kimi", "worker"),
            default_fast_model=_cfg_model("kimi", "fast"),
            notes="Headless `kimi -p --output-format stream-json` (omits `--auto` on read-only scenes).",
        )
    if key == "claude":
        bin_p = os.environ.get("OFFLOAD_CLAUDE_BIN") or _which_with_fallbacks(
            "claude", ("~/.local/bin/claude", *_windows_npm_fallback("claude"))
        )
        return BackendInfo(
            name="claude",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=False,
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("claude", "worker"),
            default_fast_model=_cfg_model("claude", "fast"),
            notes="Headless `claude -p --output-format json` with `--permission-mode plan` for read-only scenes.",
        )
    if key == "grok":
        bin_p = os.environ.get("OFFLOAD_GROK_BIN") or _which_with_fallbacks(
            "grok", ("~/.local/bin/grok", "/opt/homebrew/bin/grok", *_windows_npm_fallback("grok"))
        )
        return BackendInfo(
            name="grok",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=False,
            supports_resume=True,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("grok", "worker"),
            default_fast_model=_cfg_model("grok", "fast"),
            notes="Native Grok Build CLI (`grok -p --output-format json`) with `--permission-mode plan`, read-only tool allowlist & native session resume.",
        )
    if key == "codex":
        bin_p = os.environ.get("OFFLOAD_CODEX_BIN") or _which_with_fallbacks(
            "codex", ("~/.local/bin/codex", *_windows_npm_fallback("codex"))
        )
        return BackendInfo(
            name="codex",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=False,
            supports_resume=False,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("codex", "worker"),
            default_fast_model=_cfg_model("codex", "fast"),
            notes="Headless `codex exec --json` with OS sandbox (`read-only` vs `workspace-write`).",
        )
    if key == "gemini":
        bin_p = os.environ.get("OFFLOAD_GEMINI_BIN") or _which_with_fallbacks(
            "gemini", ("~/.local/bin/gemini", "/opt/homebrew/bin/gemini", *_windows_npm_fallback("gemini"))
        )
        return BackendInfo(
            name="gemini",
            available=bool(bin_p),
            binary=bin_p,
            supports_runtime_guard=False,
            supports_resume=False,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("gemini", "worker"),
            default_fast_model=_cfg_model("gemini", "fast"),
            notes="Headless `gemini -p --output-format json` for read-only scenes (never passes `--yolo`).",
        )
    if key == "api":
        avail = api_backend_configured(load_user_config())
        return BackendInfo(
            name="api",
            available=avail,
            binary="http-api" if avail else None,
            supports_runtime_guard=False,
            supports_resume=False,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("api", "worker"),
            default_fast_model=_cfg_model("api", "fast"),
            notes="Zero-cold-start stdlib HTTP adapter (OpenAI-compat / Anthropic / Gemini / Ollama); read-only pure-text.",
        )
    if key == "acp":
        cfg = load_user_config()
        avail, spec, exe = acp_client.acp_backend_available(user_config=cfg)
        note = (
            f"Stdlib ACP stdio adapter (agent={spec.id}, model_control={spec.model_control}); "
            "fail-closed read-back model gate + Layer-2 permission interception + Layer-3 snapshots."
            if spec is not None
            else "Stdlib ACP stdio adapter (configure agents.json or OFFLOAD_ACP_AGENT)."
        )
        return BackendInfo(
            name="acp",
            available=avail,
            binary=exe,
            supports_runtime_guard=True,
            supports_resume=False,
            supports_json_telemetry=True,
            default_worker_model=_cfg_model("acp", "worker"),
            default_fast_model=_cfg_model("acp", "fast"),
            notes=note,
        )
    if key == "remote" or key.startswith("peer:"):
        import peer_offload as _po

        peers = _po.get_remote_peers(load_user_config())
        if key.startswith("peer:"):
            pid = key[5:].strip().lower()
            pcfg = peers.get(pid)
            avail = pcfg is not None
            def_m = (pcfg.get("default_model") or pid) if pcfg else None
        else:
            avail = bool(peers)
            first_p = next(iter(peers.values()), None)
            def_m = (first_p.get("default_model") or first_p.get("id")) if first_p else None
        return BackendInfo(
            name="remote",
            available=avail,
            binary="remote-peer" if avail else None,
            supports_runtime_guard=True,
            supports_resume=False,
            supports_json_telemetry=True,
            default_worker_model=def_m,
            default_fast_model=def_m,
            notes="Bidirectional remote CLI peer offload (`offload.py serve` + `peer:<id>`); zero exported credentials.",
        )
    if key == "custom":
        tmpl = os.environ.get("OFFLOAD_CUSTOM_CMD", "").strip()
        if not tmpl:
            cfg = load_user_config()
            tmpl = str(((cfg.get("backends") or {}).get("custom") or {}).get("cmd") or "").strip()
        return BackendInfo(
            name="custom",
            available=bool(tmpl),
            binary=tmpl or None,
            supports_runtime_guard=False,
            supports_resume=False,
            supports_json_telemetry=False,
            default_worker_model=_cfg_model("custom", "worker"),
            default_fast_model=_cfg_model("custom", "fast"),
            notes="Generic CLI / ACP bridge configured via OFFLOAD_CUSTOM_CMD.",
        )
    raise ValueError(
        f"Unsupported backend: {name!r}. Choose from pi, opencode, kimi, claude, grok, codex, gemini, api, acp, custom."
    )


def _connector_backend_name(manifest: dict[str, Any]) -> str:
    alias = manifest.get("legacy_alias")
    if isinstance(alias, str) and alias.strip():
        return alias.strip()
    pid = str(manifest.get("id") or "")
    return pid.split("/", 1)[1] if "/" in pid else pid


def _derive_known_backends() -> tuple[str, ...]:
    """Legacy connector aliases/slugs from the builtin catalog, then ``custom``."""
    names: list[str] = []
    for manifest in plugin_registry.list_builtin_connectors():
        name = _connector_backend_name(manifest)
        if name and name not in names:
            names.append(name)
    if "custom" not in names:
        names.append("custom")
    return tuple(names)


KNOWN_BACKENDS = _derive_known_backends()
_AUTO_PICK_EXCLUDED = frozenset({"gemini", "api", "acp"})
AUTO_PICK_BACKENDS = tuple(name for name in KNOWN_BACKENDS if name not in _AUTO_PICK_EXCLUDED)


def get_connector_manifest(name: str) -> dict[str, Any] | None:
    """Return the connector manifest for a legacy alias, builtin id, or ``plugin:<id>``."""
    resolved = plugin_registry.resolve_connector_target(name)
    if resolved.get("kind") not in ("builtin", "external"):
        return None
    manifest = resolved.get("manifest")
    return manifest if isinstance(manifest, dict) else None


def resolve_transport_dispatch(backend_name: str, *, config_dir: str | pathlib.Path | None = None) -> dict[str, Any]:
    """Resolve a backend name to its connector transport, or raise ``[CONFIG_ERROR]``.

    Tier-2 ``stdio-rpc`` connectors are recognized but refused until the M3
    ``plugin_rpc`` runtime (v2.1.0).
    """
    raw_bn = str(backend_name or "").strip().lower()
    if raw_bn == "remote" or raw_bn.startswith("peer:"):
        return {
            "kind": "remote_peer",
            "backend": "remote",
            "peer_id": raw_bn[5:].strip() if raw_bn.startswith("peer:") else "",
            "plugin_id": None,
            "transport_type": "remote-peer",
            "manifest": None,
        }
    resolved = plugin_registry.resolve_connector_target(backend_name, config_dir=config_dir)
    kind = str(resolved.get("kind") or "")
    plugin_id = resolved.get("plugin_id")
    backend = resolved.get("backend")
    if kind == "invalid":
        raise ValueError(
            f"[CONFIG_ERROR] Invalid plugin id {plugin_id!r}. "
            "Expected a legacy connector alias (pi, opencode, kimi, claude, grok, codex, gemini, api, acp), "
            "'custom', 'auto', 'builtin/<slug>', or 'plugin:<id>'."
        )
    if kind == "missing":
        raise ValueError(
            f"[CONFIG_ERROR] Connector plugin {plugin_id!r} is not installed. "
            "Install it with `offload.py plugin add` or choose a built-in backend."
        )
    if kind == "not_connector":
        manifest = resolved.get("manifest") if isinstance(resolved.get("manifest"), dict) else {}
        actual = manifest.get("kind") or "unknown"
        raise ValueError(
            f"[CONFIG_ERROR] Plugin {plugin_id!r} is kind={actual!r}, not a connector. "
            "Select a connector plugin or a legacy backend alias."
        )
    if kind == "untrusted":
        raise ValueError(
            resolved.get("error")
            or f"[UNTRUSTED_PLUGIN_MODIFIED] Connector plugin {plugin_id!r} failed integrity verification."
        )
    if kind == "unknown":
        known = ", ".join(KNOWN_BACKENDS)
        raise ValueError(
            f"[CONFIG_ERROR] Unknown backend {backend!r}. "
            f"Choose from {known}, auto, or plugin:<id>."
        )
    transport_type = resolved.get("transport_type")
    manifest = resolved.get("manifest") if isinstance(resolved.get("manifest"), dict) else None
    if kind == "external" and manifest is not None:
        m_transport = manifest.get("transport") if isinstance(manifest.get("transport"), dict) else {}
        m_type = str(m_transport.get("type") or "").strip()
        if m_type and transport_type and m_type != transport_type:
            raise ValueError(
                f"[CONFIG_ERROR] Connector plugin '{plugin_id}' transport mismatch "
                f"(lock={transport_type!r} vs manifest={m_type!r})."
            )
        cfg_dir = plugin_registry.default_config_dir(config_dir)
        lock_plugins = plugin_registry.load_lockfile(cfg_dir).get("plugins")
        lock_entry = lock_plugins.get(plugin_id) if isinstance(lock_plugins, dict) else None
        lock_t = str(lock_entry.get("transport_type") or "").strip() if isinstance(lock_entry, dict) else ""
        if lock_t and m_type and lock_t != m_type:
            raise ValueError(
                f"[CONFIG_ERROR] Connector plugin '{plugin_id}' transport mismatch "
                f"(lock={lock_t!r} vs manifest={m_type!r})."
            )
    if kind == "external" and transport_type not in ("declarative-http", "declarative-acp", "stdio-rpc"):
        raise ValueError(
            f"[CONFIG_ERROR] Unsupported external connector transport {transport_type!r} for plugin '{plugin_id}'."
        )
    return resolved


def discover_backends() -> list[BackendInfo]:
    return [detect_backend(name) for name in KNOWN_BACKENDS]


def resolve_backend(requested: str | None = None) -> BackendInfo:
    if requested and requested.strip().lower() != "auto":
        resolved = resolve_transport_dispatch(requested)
        info = detect_backend(str(resolved["backend"]))
        if not info.available:
            raise RuntimeError(f"Requested backend {info.name!r} is not installed or configured on this host.")
        return info

    env_default = os.environ.get("OFFLOAD_BACKEND", "").strip().lower()
    if env_default and env_default != "auto":
        resolved = resolve_transport_dispatch(env_default)
        info = detect_backend(str(resolved["backend"]))
        if info.available:
            return info

    cfg_default = str(load_user_config().get("default_backend") or "").strip().lower()
    if cfg_default and cfg_default != "auto":
        resolved = resolve_transport_dispatch(cfg_default)
        info = detect_backend(str(resolved["backend"]))
        if info.available:
            return info

    # Auto-pick first installed tool-capable CLI backend (pi preferred for runtime guard;
    # `gemini` and `api` are opt-in via explicit --backend or default_backend).
    for name in AUTO_PICK_BACKENDS:
        info = detect_backend(name)
        if info.available:
            return info
    for name in ("gemini", "api"):
        info = detect_backend(name)
        if info.available:
            return info
    raise RuntimeError(
        "No supported worker backend found (checked: pi, opencode, kimi, claude, codex, gemini, api, custom). "
        "Install one, configure `backends.api`, or set OFFLOAD_CUSTOM_CMD."
    )


def build_backend_command(
    backend: BackendInfo,
    *,
    access: str,
    tier: str,
    sys_prompt: str,
    final_prompt: str,
    model: str | None,
    thinking: str,
    session_dir: pathlib.Path,
    session_id: str | None,
    allow_read: bool,
    web: bool,
    fff: bool,
    context_files: bool,
    at_files: list[str],
    preallocate_session_id: str | None = None,
) -> tuple[list[str], bool, list[str]]:
    """Build CLI command for the selected backend.

    Returns (cmd, uses_pi_guard_ext, warnings).
    """
    warnings: list[str] = []
    bname = backend.name
    assert backend.binary is not None

    if bname == "pi":
        cmd: list[str] = [
            backend.binary,
            "-p",
            "--mode",
            "json",
            "--thinking",
            thinking,
            "--no-extensions",
            "--no-skills",
            "--no-mcp",
            "--no-prompt-templates",
            "--no-themes",
        ]
        if model:
            cmd.extend(["--model", model])
        if not context_files:
            cmd.append("--no-context-files")
        if session_id:
            cmd.extend(["--session-dir", str(session_dir), "--session-id", session_id])
        else:
            cmd.append("--no-session")

        use_guard = (tier != "fast" or allow_read) and EXT_GUARD.exists()
        if use_guard:
            cmd.extend(["-e", str(EXT_GUARD)])

        ext_fff = get_pi_fff_ext()
        ext_web = get_pi_web_ext()
        if tier == "fast":
            if allow_read:
                cmd.extend(["--exclude-tools", "edit,write"])
            else:
                cmd.append("--no-tools")
        elif access == "read":
            cmd.extend(["--exclude-tools", "edit,write"])
            if fff and ext_fff:
                cmd.extend(["-e", str(ext_fff)])
            if web:
                if ext_web:
                    cmd.extend(["-e", str(ext_web)])
                else:
                    warnings.append("pi-web-access extension not found (set OFFLOAD_PI_WEB_EXT if installed); web tools unavailable.")
        else:
            if fff and ext_fff:
                cmd.extend(["-e", str(ext_fff)])
            if web and ext_web:
                cmd.extend(["-e", str(ext_web)])

        cmd.extend(["--append-system-prompt", sys_prompt, "--"])
        cmd.extend(at_files)
        cmd.append(final_prompt)
        return cmd, use_guard, warnings

    combined_prompt = f"[SYSTEM INSTRUCTIONS]\n{sys_prompt}\n\n[TASK]\n{final_prompt}"

    if bname == "opencode":
        cmd = [backend.binary, "run", "--format", "json", "--archived"]
        if os.environ.get("OFFLOAD_OPENCODE_USE_DAEMON", "").strip().lower() not in ("1", "true", "yes", "on"):
            cmd.append("--standalone")
        if model:
            cmd.extend(["--model", model])
        if session_id:
            cmd.extend(["--session", session_id])
        if access == "write":
            cmd.append("--auto")
        cmd.append(combined_prompt)
        return cmd, False, warnings

    if bname == "kimi":
        cmd = [backend.binary, "-p", combined_prompt, "--output-format", "stream-json"]
        if model:
            cmd.extend(["--model", model])
        if session_id:
            cmd.extend(["--session", session_id])
        if access == "write":
            cmd.append("--auto")
        return cmd, False, warnings

    if bname == "claude":
        cmd = [backend.binary, "-p", final_prompt, "--output-format", "json", "--append-system-prompt", sys_prompt]
        if model:
            cmd.extend(["--model", model])
        if session_id:
            cmd.extend(["--resume", session_id])
        elif preallocate_session_id:
            cmd.extend(["-s", preallocate_session_id])
        if access == "read":
            cmd.extend(["--permission-mode", "plan"])
        return cmd, False, warnings

    if bname == "grok":
        # Native Grok Build CLI (#163, #174): isolate from cross-session memory, subagents, and external MCP tools.
        grok_rules = sys_prompt
        if access == "read":
            grok_rules = (
                f"{sys_prompt}\n\n"
                "Headless mode: use ONLY built-in file tools (`read_file`, `grep`, `glob`, `list_dir`); "
                "NEVER call external MCP tools."
            )
        cmd = [
            backend.binary,
            "-p",
            "--output-format",
            "json",
            "--no-memory",
            "--no-subagents",
            "--rules",
            grok_rules,
        ]
        if model:
            cmd.extend(["--model", model])
        if thinking in ("low", "medium", "high"):
            cmd.extend(["--reasoning-effort", thinking])
        if session_id:
            cmd.extend(["--resume", session_id])
        elif preallocate_session_id:
            cmd.extend(["-s", preallocate_session_id])
        if not web:
            cmd.append("--disable-web-search")
        if access == "read":
            cmd.extend(["--permission-mode", "plan"])
            if tier == "fast" and not allow_read:
                cmd.extend(["--tools", ""])
            else:
                cmd.extend(["--tools", "read_file,grep,glob,list_dir"])
        else:
            cmd.extend(["--permission-mode", "acceptEdits", "--sandbox", "enabled"])
        spill_file = next((a[1:] for a in at_files if a.startswith("@") and len(a) > 1), None)
        if spill_file and not final_prompt:
            cmd.extend(["--prompt-file", spill_file])
        else:
            cmd.extend(["--", final_prompt])
        return cmd, False, warnings

    if bname == "codex":
        cmd = [backend.binary, "exec", "--json"]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(["--sandbox", "read-only" if access == "read" else "workspace-write"])
        cmd.append(combined_prompt)
        return cmd, False, warnings

    if bname == "gemini":
        # Never pass `--yolo` — headless write scenes are rejected upstream by offload.py.
        cmd = [backend.binary, "-p", combined_prompt, "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        return cmd, False, warnings

    if bname == "api":
        raise ValueError("Backend 'api' runs via stdlib HTTP (`api_client.call_api_backend`), not subprocess CLI.")

    if bname == "acp":
        raise ValueError("Backend 'acp' runs via stdlib JSON-RPC stdio (`acp_client.call_acp_backend`), not one-shot argv CLI.")

    if bname == "custom":
        parts = platform_io.split_cli_command(backend.binary)
        expanded = [
            p.replace("{prompt}", combined_prompt)
            .replace("{access}", access)
            .replace("{model}", model or "")
            for p in parts
        ]
        if "{prompt}" not in backend.binary:
            expanded.append(combined_prompt)
        return expanded, False, warnings

    raise ValueError(f"No command builder for backend {bname!r}")


def parse_generic_output(backend_name: str, raw_stdout: str) -> dict[str, Any]:
    """Parse JSON/NDJSON/text stdout from non-Pi backends into the unified telemetry shape."""
    text_chunks: list[str] = []
    last_text = ""
    turns = 0
    tool_calls = 0
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    cache_write_tokens = 0
    cost_usd = 0.0
    duration_ms = 0
    stop_reason = None
    error_msg = None
    trace_lines: list[str] = []
    extracted_session_id: str | None = None

    raw_stripped = raw_stdout.strip()
    events: list[dict[str, Any]] = []
    if raw_stripped.startswith("{") and raw_stripped.endswith("}"):
        try:
            whole = json.loads(raw_stripped)
            if isinstance(whole, dict):
                events = [whole]
        except json.JSONDecodeError:
            events = []

    if not events:
        lines = [ln.strip() for ln in raw_stdout.splitlines() if ln.strip()]
        for ln in lines:
            if not ln.startswith("{"):
                continue
            try:
                ev = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict):
                events.append(ev)

    _known_ev_keys = frozenset({
        "result", "text", "usage", "token_usage", "type", "role", "item",
        "response", "stats", "error", "num_turns", "total_cost_usd",
    })
    has_payload_ev = any(
        (isinstance(e.get("result"), str) and bool(e["result"].strip()))
        or (isinstance(e.get("text"), str) and bool(e["text"].strip()))
        or "response" in e
        or "item" in e
        or e.get("role") == "assistant"
        for e in events
    )
    # Fallback for pretty-printed multi-line JSON surrounded by non-JSON status lines (e.g. `grok` CLI).
    if (not events or not has_payload_ev) and "{" in raw_stdout:
        decoder = json.JSONDecoder()
        pos = 0
        decoded_objs: list[dict[str, Any]] = []
        while pos < len(raw_stdout):
            brace = raw_stdout.find("{", pos)
            if brace < 0:
                break
            try:
                obj, end = decoder.raw_decode(raw_stdout, brace)
                if isinstance(obj, dict) and (_known_ev_keys & set(obj.keys())):
                    decoded_objs.append(obj)
                pos = max(end, brace + 1)
            except json.JSONDecodeError:
                pos = brace + 1
        if decoded_objs:
            events = decoded_objs if not events else events + [o for o in decoded_objs if o not in events]

    json_events = len(events)
    resolved_model: str | None = None
    reasoning_tokens = 0

    def _pick_top_model_from_usage(usage_map: dict[str, Any]) -> str | None:
        best_model: str | None = None
        best_total = -1
        for mkey, mval in usage_map.items():
            name = str(mkey or "").strip()
            if not name or not isinstance(mval, dict):
                continue
            toks = mval.get("tokens") if isinstance(mval.get("tokens"), dict) else mval
            total = (
                int(toks.get("prompt") or toks.get("input") or toks.get("inputTokens") or toks.get("input_tokens") or 0)
                + int(toks.get("candidates") or toks.get("output") or toks.get("outputTokens") or toks.get("output_tokens") or 0)
                + int(toks.get("cached") or toks.get("cacheReadInputTokens") or toks.get("cache_read_input_tokens") or 0)
                + int(toks.get("cacheCreationInputTokens") or toks.get("cache_creation_input_tokens") or 0)
                + int(toks.get("thoughts") or toks.get("reasoning") or 0)
            )
            if total > best_total:
                best_total = total
                best_model = name
        return best_model

    for ev in events:
        # Capture session id if backend emits one (opencode / kimi / claude / gemini)
        for sid_key in ("sessionID", "session_id", "sessionId"):
            if isinstance(ev.get(sid_key), str) and ev[sid_key]:
                extracted_session_id = ev[sid_key]

        # Gemini CLI single-object JSON output (`gemini -p ... --output-format json`)
        if backend_name == "gemini" and any(k in ev for k in ("response", "stats", "error", "text", "result")):
            for txt_key in ("response", "text", "result"):
                if isinstance(ev.get(txt_key), str) and ev[txt_key].strip():
                    last_text = ev[txt_key].strip()
                    turns = max(turns, 1)
                    break
            if isinstance(ev.get("error"), dict):
                error_msg = str(ev["error"].get("message") or ev["error"])
            elif isinstance(ev.get("error"), str) and ev["error"]:
                error_msg = ev["error"]
            stats = ev.get("stats") if isinstance(ev.get("stats"), dict) else {}
            models_stats = stats.get("models") if isinstance(stats.get("models"), dict) else {}
            if models_stats:
                top_gem = _pick_top_model_from_usage(models_stats)
                if top_gem:
                    resolved_model = top_gem
            elif not resolved_model:
                mv = str(ev.get("modelVersion") or ev.get("model") or "").strip()
                if mv:
                    resolved_model = mv
            for m_obj in models_stats.values():
                if not isinstance(m_obj, dict):
                    continue
                toks = m_obj.get("tokens") if isinstance(m_obj.get("tokens"), dict) else {}
                prompt_t = int(toks.get("prompt") or toks.get("input") or 0)
                cached_t = int(toks.get("cached") or 0)
                cand_t = int(toks.get("candidates") or toks.get("output") or 0)
                reasoning_tokens += int(toks.get("thoughts") or toks.get("reasoning") or 0)
                cache_read_tokens += cached_t
                input_tokens += max(0, prompt_t - cached_t)
                output_tokens += cand_t
            if input_tokens == 0 and output_tokens == 0 and isinstance(ev.get("usage"), dict):
                u = ev["usage"]
                raw_in = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
                cached_incl = int(u.get("cached_tokens") or u.get("cached_input_tokens") or 0)
                cached_excl = int(u.get("cache_read_input_tokens") or 0)
                cache_read_tokens += cached_incl if cached_incl > 0 else cached_excl
                input_tokens += max(0, raw_in - cached_incl) if cached_incl > 0 else raw_in
                output_tokens += int(u.get("completion_tokens") or u.get("output_tokens") or 0)
            continue

        # Claude & Grok Build CLI single-object JSON output (preserve prior usage/cost if secondary obj lacks them)
        if backend_name in ("claude", "grok") and (isinstance(ev.get("result"), str) or isinstance(ev.get("text"), str)):
            res_str = ev.get("result") if isinstance(ev.get("result"), str) else ev.get("text")
            if isinstance(res_str, str) and (res_str or not last_text):
                last_text = res_str
            if ev.get("num_turns") is not None:
                turns = int(ev.get("num_turns") or 1)
            elif turns == 0:
                turns = 1
            if ev.get("duration_ms") is not None:
                duration_ms = int(ev.get("duration_ms") or 0)
            if ev.get("total_cost_usd") is not None:
                cost_usd = float(ev.get("total_cost_usd") or 0.0)
            if ev.get("is_error"):
                error_msg = str(res_str or f"{backend_name}_error")
            sr = ev.get("stop_reason") or ev.get("stopReason")
            if sr:
                stop_reason = str(sr)
            model_usage = ev.get("modelUsage")
            if isinstance(model_usage, dict) and model_usage:
                top_m = _pick_top_model_from_usage(model_usage)
                if top_m:
                    resolved_model = top_m
            if not resolved_model and isinstance(ev.get("model"), str) and ev["model"].strip():
                resolved_model = ev["model"].strip()
            usage = ev.get("usage")
            if isinstance(usage, dict) and usage:
                input_tokens = int(usage.get("input_tokens") or usage.get("inputTokens") or 0)
                output_tokens = int(usage.get("output_tokens") or usage.get("outputTokens") or 0)
                cache_read_tokens = int(usage.get("cache_read_input_tokens") or usage.get("cacheReadTokens") or 0)
                cache_write_tokens = int(usage.get("cache_creation_input_tokens") or usage.get("cacheWriteTokens") or 0)
            continue

        # OpenCode JSON events: {"type":"text","part":{"text":"..."}} / step_finish / tool_use
        etype = str(ev.get("type") or "")
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        for oc_m in (part.get("model"), part.get("modelID"), ev.get("model"), ev.get("modelID")):
            if isinstance(oc_m, str) and oc_m.strip():
                resolved_model = oc_m.strip()
                break
        if isinstance(ev.get("response"), dict):
            resp_m = ev["response"].get("model")
            if isinstance(resp_m, str) and resp_m.strip():
                resolved_model = resp_m.strip()
        if etype == "text" and isinstance(part.get("text"), str):
            text_chunks.append(part["text"])
        elif etype == "step_finish":
            turns += 1
            tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
            input_tokens += int(tokens.get("input") or 0)
            output_tokens += int(tokens.get("output") or 0)
            reasoning_tokens += int(tokens.get("reasoning") or 0)
            cache_obj = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            cache_read_tokens += int(cache_obj.get("read") or 0)
            cache_write_tokens += int(cache_obj.get("write") or 0)
            cost_usd += float(part.get("cost") or 0.0)
            if part.get("reason"):
                stop_reason = str(part["reason"])
        elif etype in ("tool_use", "tool_call"):
            tool_calls += 1
            tname = str(part.get("tool") or ev.get("name") or "tool")
            trace_lines.append(f"CALL: {tname}")
        elif etype == "error":
            error_msg = str(ev.get("error") or ev.get("message") or ev)

        # Kimi stream-json & Codex generic assistant content blocks + token/cost metadata
        if ev.get("role") == "assistant" and ev.get("content") is not None:
            turns += 1
            content = ev["content"]
            if isinstance(content, str) and content.strip():
                last_text = content.strip()
            elif isinstance(content, list):
                pieces = []
                for blk in content:
                    if isinstance(blk, dict) and blk.get("type") == "text" and isinstance(blk.get("text"), str):
                        pieces.append(blk["text"])
                if pieces:
                    last_text = "\n".join(pieces).strip()
        elif isinstance(ev.get("item"), dict):
            item = ev["item"]
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                last_text = item["text"]
                turns = max(turns, 1)

        # Codex (`turn.completed`), Kimi (`usage` / `token_usage`), and custom JSON usage blocks
        usage_obj = ev.get("usage") or ev.get("token_usage")
        if isinstance(usage_obj, dict) and etype not in ("result", "step_finish"):
            def _to_int(v: Any) -> int:
                try:
                    return max(0, int(v or 0))
                except (TypeError, ValueError):
                    return 0

            def _to_float(v: Any) -> float:
                try:
                    return max(0.0, float(v or 0.0))
                except (TypeError, ValueError):
                    return 0.0

            if etype == "turn.completed":
                turns = max(turns, 1)
            raw_in = _to_int(usage_obj.get("input_tokens") or usage_obj.get("prompt_tokens"))
            cached_inclusive = _to_int(usage_obj.get("cached_input_tokens") or usage_obj.get("cached_tokens"))
            cached_anthropic = _to_int(usage_obj.get("cache_read_input_tokens"))
            if cached_inclusive > 0:
                input_tokens += max(0, raw_in - cached_inclusive)
                cache_read_tokens += cached_inclusive
            else:
                input_tokens += raw_in
                cache_read_tokens += cached_anthropic
            output_tokens += _to_int(usage_obj.get("output_tokens") or usage_obj.get("completion_tokens"))
            cache_write_tokens += _to_int(
                usage_obj.get("cache_creation_input_tokens") or usage_obj.get("cache_write_tokens")
            )
            ev_cost = ev.get("cost_usd") or ev.get("total_cost_usd") or usage_obj.get("cost_usd")
            if ev_cost is not None:
                cost_usd += _to_float(ev_cost)

    if not last_text and text_chunks:
        last_text = "".join(text_chunks).strip()
    if not last_text and json_events == 0 and raw_stdout.strip():
        last_text = raw_stdout.strip()
        turns = 1

    return {
        "text": last_text,
        "turns": max(turns, 1 if last_text else 0),
        "tool_calls": tool_calls,
        "edit_write_calls": 0,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
        "reasoning_tokens": reasoning_tokens,
        "cost_usd": cost_usd,
        "cost_from_provider": None,
        "resolved_model": resolved_model,
        "duration_ms": duration_ms,
        "turn_durations_ms": [],
        "stop_reason": stop_reason,
        "error": error_msg,
        "trace_lines": trace_lines,
        "last_tool": None,
        "in_flight_tool": None,
        "thinking_chars": 0,
        "backend_session_id": extracted_session_id,
    }


def resolve_model_and_thinking(
    scene_tier: str,
    scene_default_thinking: str | None,
    backend: BackendInfo,
    *,
    model_override: str | None = None,
    thinking_override: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
    offload_cli_script: str = "offload.py",
    is_forbidden_fn: Any = None,
    user_config_path_fn: Any = None,
) -> tuple[str | None, str]:
    """Resolve effective model and thinking level; raises ValueError on policy violations."""
    default_model = (
        (backend.default_fast_model or backend.default_worker_model)
        if scene_tier == "fast"
        else backend.default_worker_model
    )
    model = (model_override or default_model or "").strip() or None
    explicit_thinking = (thinking_override or "").strip()
    thinking = (explicit_thinking or scene_default_thinking or ("low" if scene_tier == "fast" else "high")).strip().lower()

    if not model and backend.name != "custom" and not allow_default_model:
        tier_key = "fast_model" if scene_tier == "fast" else "worker_model"
        hint = NON_LISTABLE_HINTS.get(backend.name)
        cfg_path = user_config_path_fn() if user_config_path_fn is not None else user_config_path()
        cfg_exists = cfg_path.exists()
        if hint or cfg_exists:
            bind_ex = hint["bind_example"] if hint else f"{backend.name}=<cheap-model>"
            fix_line = (
                f"Fix: bind a cheap model via `python3 {offload_cli_script} setup --bind {bind_ex} --write`, "
                f"set `backends.{backend.name}.{tier_key}` in `{cfg_path}`, "
                "or pass `--model <cheap-model>` / `--allow-default-model` explicitly."
            )
        else:
            fix_line = (
                f"Fix: run `python3 {offload_cli_script} setup --write`, "
                f"bind `backends.{backend.name}.{tier_key}` in `{cfg_path}`, "
                "or pass `--model <cheap-model>` / `--allow-default-model` explicitly."
            )
        raise ValueError(
            f"Blocked unbound default model on backend '{backend.name}' (tier={scene_tier}): "
            "omitting `--model` risks silently burning the CLI's flagship default model.\n"
            + fix_line
        )

    if model and not allow_brain:
        checker = is_forbidden_fn if is_forbidden_fn is not None else is_forbidden_model
        hit, bad = checker(model)
        if hit:
            raise ValueError(
                f"Blocked model {model!r}: offloading from Brain to frontier tier {bad!r} burns quota twice. "
                "Use a cheap worker/fast model (or pass allow_brain=True explicitly)."
            )

    if thinking not in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
        raise ValueError(f"Unsupported thinking level: {thinking!r}")

    if scene_tier == "worker":
        if thinking in ("off", "minimal"):
            thinking = "medium"
        elif thinking == "low" and not explicit_thinking:
            thinking = "medium"

    return model, thinking
