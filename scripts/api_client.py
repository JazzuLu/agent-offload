#!/usr/bin/env python3
"""Zero-dependency stdlib HTTP API backend for agent-offload (v1.3).

Supports 4 wire formats over `urllib.request` with zero CLI cold-start tax:
- `openai`: OpenAI-compatible `/v1/chat/completions` (OpenAI, OpenRouter, DeepSeek, Groq, vLLM, Ollama `/v1`)
- `anthropic`: Anthropic `/v1/messages` (with prompt-cache usage telemetry)
- `gemini`: Google Generative Language `/v1beta/models/{model}:generateContent` (`x-goog-api-key` header only)
- `ollama`: Local Ollama `/api/chat` (zero API key required; switches to OpenAI shape if `base_url` ends with `/v1`)

Security invariants:
- Never persists or accepts raw `api_key` in config files (use `api_key_env` indirection or `OFFLOAD_API_KEY`).
- Rejects `?key=` query params and URL userinfo (`user:pass@host`) in `base_url`.
- Enforces HTTPS for all non-loopback endpoints (`http://` allowed only for localhost / 127.0.0.1 / ::1).
- Disables HTTP redirects so auth headers can never leak to a third-party host.
- Redacts resolved secrets, Bearer tokens, and common API key prefixes before logging or returning errors.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SUPPORTED_API_PROVIDERS: tuple[str, ...] = ("openai", "anthropic", "gemini", "ollama")
REFUSAL_STOP_REASONS: frozenset[str] = frozenset({"refusal"})
TRUNCATION_STOP_REASONS: frozenset[str] = frozenset({"max_tokens", "length"})


def is_refusal_stop_reason(stop_reason: str | None) -> bool:
    """Return True when a provider stop_reason indicates an explicit model refusal."""
    return str(stop_reason or "").strip().lower() in REFUSAL_STOP_REASONS


def is_truncation_stop_reason(stop_reason: str | None) -> bool:
    """Return True when a provider stop_reason indicates output truncation by token limit."""
    return str(stop_reason or "").strip().lower() in TRUNCATION_STOP_REASONS

DEFAULT_API_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com",
    "ollama": "http://127.0.0.1:11434",
}

DEFAULT_API_KEY_ENVS: dict[str, str] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "ollama": "",
}

API_INLINE_MAX_BYTES = 65536
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SENSITIVE_FILENAME_PATTERNS = (
    re.compile(r"(?:^|/)\.env(?:\.|$)", re.IGNORECASE),
    re.compile(r"\.(?:pem|key|p12|pfx|kdbx)$", re.IGNORECASE),
    re.compile(r"(?:^|/)(?:id_rsa|id_ed25519|id_ecdsa|credentials\.json|secrets?\.(?:json|ya?ml|toml))$", re.IGNORECASE),
    re.compile(r"(?:^|/)\.(?:ssh|aws|gnupg)(?:/|$)", re.IGNORECASE),
    re.compile(r"(?:^|/)(?:\.npmrc|\.netrc|\.pypirc|\.git-credentials|\.kube/config)$", re.IGNORECASE),
)
_SECRET_TOKEN_RES = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"([?&]key=)[^&\s]+", re.IGNORECASE),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
    ),
    re.compile(
        r"""\b((?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|anthropic_api_key|openai_api_key|gemini_api_key|offload_api_key)\s*[=:]\s*["']?)(?!os\.environ|process\.env|getenv)([^\s"'`,;\[\]\(\)\{\}<>]{10,})""",
        re.IGNORECASE,
    ),
)


def is_sensitive_path(path: pathlib.Path | str) -> bool:
    """Return True when a path matches sensitive credential/key/secret patterns."""
    norm = str(path or "").replace("\\", "/")
    return any(pat.search(norm) for pat in _SENSITIVE_FILENAME_PATTERNS)


class ApiPolicyError(ValueError):
    """Raised when API backend configuration violates security or scope policy."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, f"HTTP redirect ({code}) blocked for API security", headers, fp)


def redact_secrets(text: str, secret: str | None = None) -> str:
    """Scrub resolved secrets and common credential patterns from error/log strings."""
    out = str(text or "")
    if secret and len(secret) >= 4:
        out = out.replace(secret, "[REDACTED]")
    out = _SECRET_TOKEN_RES[0].sub(r"\1[REDACTED]", out)
    out = _SECRET_TOKEN_RES[1].sub("[REDACTED_KEY]", out)
    out = _SECRET_TOKEN_RES[2].sub("[REDACTED_KEY]", out)
    out = _SECRET_TOKEN_RES[3].sub(r"\1[REDACTED]", out)
    out = _SECRET_TOKEN_RES[4].sub("[REDACTED_TOKEN]", out)
    out = _SECRET_TOKEN_RES[5].sub("[REDACTED_TOKEN]", out)
    out = _SECRET_TOKEN_RES[6].sub("[REDACTED_TOKEN]", out)
    out = _SECRET_TOKEN_RES[7].sub("[REDACTED_KEY]", out)
    out = _SECRET_TOKEN_RES[8].sub("[REDACTED_PRIVATE_KEY]", out)
    out = _SECRET_TOKEN_RES[9].sub(r"\1[REDACTED]", out)
    return out


def _validate_base_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        raise ApiPolicyError(f"Invalid API base_url: must be an http(s) URL with a valid host.")
    if parsed.username or parsed.password:
        raise ApiPolicyError("API base_url must not contain embedded credentials (userinfo@host).")
    query_params = urllib.parse.parse_qs(parsed.query)
    if any(k.lower() in ("key", "api_key", "apikey", "token") for k in query_params):
        raise ApiPolicyError("API base_url must not carry credentials in query parameters (?key=...).")
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ApiPolicyError(
            f"Refusing insecure http:// API endpoint for non-loopback host '{host}'. Use https:// (or localhost/127.0.0.1 for local Ollama)."
        )
    return url


def _infer_provider(model: str | None, api_cfg: dict[str, Any]) -> str:
    env_prov = os.environ.get("OFFLOAD_API_PROVIDER", "").strip().lower()
    if env_prov:
        return env_prov
    cfg_prov = str(api_cfg.get("provider") or "").strip().lower()
    if cfg_prov:
        return cfg_prov
    low_m = (model or "").strip().lower()
    if low_m.startswith(("ollama/", "local/")):
        return "ollama"
    if "claude" in low_m or low_m.startswith("anthropic/"):
        return "anthropic"
    if "gemini" in low_m or low_m.startswith("google/"):
        return "gemini"
    if os.environ.get("OLLAMA_HOST", "").strip() and not any(
        os.environ.get(k, "").strip() for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OFFLOAD_API_KEY")
    ):
        return "ollama"
    if os.environ.get("ANTHROPIC_API_KEY", "").strip() and not os.environ.get("OPENAI_API_KEY", "").strip():
        return "anthropic"
    if os.environ.get("GEMINI_API_KEY", "").strip() and not os.environ.get("OPENAI_API_KEY", "").strip():
        return "gemini"
    return "openai"


def api_backend_configured(user_config: dict[str, Any] | None = None) -> bool:
    """Return True if the zero-dep HTTP API backend has config or provider env vars present."""
    cfg = user_config if isinstance(user_config, dict) else {}
    api_cfg = (cfg.get("backends") or {}).get("api") or {}
    if isinstance(api_cfg, dict) and any(
        api_cfg.get(k) for k in ("provider", "base_url", "api_key_env", "worker_model", "fast_model", "model")
    ):
        return True
    for env_key in (
        "OFFLOAD_API_PROVIDER",
        "OFFLOAD_API_BASE_URL",
        "OFFLOAD_API_KEY",
        "OFFLOAD_API_MODEL",
        "OFFLOAD_API_FAST_MODEL",
        "OFFLOAD_API_WORKER_MODEL",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "OLLAMA_HOST",
    ):
        if os.environ.get(env_key, "").strip():
            return True
    return False


def resolve_api_settings(
    model: str | None,
    user_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve provider, validated base_url, api_key (via env indirection), and wire model ID."""
    cfg = user_config if isinstance(user_config, dict) else {}
    api_cfg = (cfg.get("backends") or {}).get("api") or {}
    if not isinstance(api_cfg, dict):
        api_cfg = {}

    if "api_key" in api_cfg and str(api_cfg.get("api_key") or "").strip():
        raise ApiPolicyError(
            "Refusing raw plaintext `backends.api.api_key` in config.json. "
            "Set `backends.api.api_key_env` (e.g. 'OPENAI_API_KEY') or export `OFFLOAD_API_KEY` instead."
        )

    provider = _infer_provider(model, api_cfg)
    if provider not in SUPPORTED_API_PROVIDERS:
        raise ApiPolicyError(
            f"Unsupported API provider {provider!r}. Choose from: {', '.join(SUPPORTED_API_PROVIDERS)}."
        )

    raw_base = os.environ.get("OFFLOAD_API_BASE_URL", "").strip()
    if not raw_base and provider == "ollama":
        ollama_host = os.environ.get("OLLAMA_HOST", "").strip()
        if ollama_host:
            raw_base = ollama_host if "://" in ollama_host else f"http://{ollama_host}"
    if not raw_base:
        raw_base = str(api_cfg.get("base_url") or "").strip()
    if not raw_base:
        raw_base = DEFAULT_API_BASE_URLS[provider]
    base_url = _validate_base_url(raw_base)

    key_env_name = str(api_cfg.get("api_key_env") or DEFAULT_API_KEY_ENVS[provider]).strip()
    api_key = os.environ.get("OFFLOAD_API_KEY", "").strip()
    if not api_key and key_env_name:
        api_key = os.environ.get(key_env_name, "").strip()

    # Strip local routing prefixes (`openai/`, `anthropic/`, `google/`, `gemini/`, `ollama/`) for native endpoints
    wire_model = (model or "").strip()
    if "/" in wire_model:
        prefix, rest = wire_model.split("/", 1)
        if prefix.lower() in ("openai", "anthropic", "google", "gemini", "ollama", "local"):
            wire_model = rest

    return {
        "provider": provider,
        "base_url": base_url,
        "api_key_env": key_env_name,
        "api_key": api_key,
        "model": wire_model,
    }


def inline_files_for_api(
    files: list[str] | None,
    cwd: str,
    max_bytes: int = API_INLINE_MAX_BYTES,
) -> tuple[str, list[str]]:
    """Safely inline declared read-only text files inside cwd up to max_bytes for pure-text API calls."""
    if not files:
        return "", []
    root = pathlib.Path(os.path.realpath(os.path.abspath(cwd)))
    warnings: list[str] = []
    blocks: list[str] = []
    used = 0

    for raw_f in files:
        rel_or_abs = str(raw_f or "").strip()
        if not rel_or_abs:
            continue
        p = pathlib.Path(rel_or_abs)
        if not p.is_absolute():
            p = root / p
        resolved = pathlib.Path(os.path.realpath(str(p)))
        try:
            rel_label = str(resolved.relative_to(root))
        except ValueError:
            warnings.append(f"Skipped out-of-workspace file for api backend: {rel_or_abs}")
            continue
        if any(pat.search(rel_label) for pat in _SENSITIVE_FILENAME_PATTERNS):
            warnings.append(f"Skipped potentially sensitive file for api backend: {rel_label}")
            continue
        if not resolved.is_file():
            warnings.append(f"Skipped non-file path for api backend: {rel_label}")
            continue
        if used >= max_bytes:
            warnings.append(f"Inline file cap ({max_bytes // 1024} KiB) reached; skipped remaining file(s) starting at {rel_label}.")
            break
        remaining = max_bytes - used
        try:
            raw_bytes = resolved.read_bytes()
        except OSError as exc:
            warnings.append(f"Failed reading {rel_label}: {exc}")
            continue
        if b"\x00" in raw_bytes[:4096]:
            warnings.append(f"Skipped binary file for api backend: {rel_label}")
            continue
        truncated_note = ""
        if len(raw_bytes) > remaining:
            raw_bytes = raw_bytes[:remaining]
            truncated_note = f"\n... [truncated at {max_bytes // 1024} KiB inline cap]"
            warnings.append(f"Truncated inlined file {rel_label} to fit {max_bytes // 1024} KiB cap.")
        text = raw_bytes.decode("utf-8", errors="replace")
        used += len(raw_bytes)
        blocks.append(f"### File: `{rel_label}`\n```text\n{text}{truncated_note}\n```")

    if not blocks:
        return "", warnings
    return "\n\n[INLINED_FILES]\n" + "\n\n".join(blocks), warnings


def build_api_request(
    *,
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    sys_prompt: str,
    user_prompt: str,
    max_tokens: int,
    inlined_prefix: str = "",
    prompt_cache_key: str | None = None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build (url, headers, json_body) for the selected wire protocol."""
    base = base_url.rstrip("/")
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "agent-offload/1.3",
    }

    if provider == "ollama" and not base.endswith("/v1"):
        url = f"{base}/api/chat"
        body: dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        return url, headers, body

    if provider == "openai" or (provider == "ollama" and base.endswith("/v1")):
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
        }
        if provider == "openai" and prompt_cache_key:
            body["prompt_cache_key"] = str(prompt_cache_key)
        return url, headers, body

    if provider == "anthropic":
        url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        # Attach ephemeral cache_control only when static prefix meets Anthropic's >=1024-token floor (~4096 chars).
        inlined_clean = (inlined_prefix or "").strip()
        static_chars = len(sys_prompt or "") + len(inlined_clean)
        if static_chars >= 4096:
            if inlined_clean:
                dyn_part = user_prompt
                if dyn_part.startswith(inlined_clean):
                    dyn_part = dyn_part[len(inlined_clean) :].lstrip()
                user_blocks: list[dict[str, Any]] = [
                    {"type": "text", "text": inlined_clean, "cache_control": {"type": "ephemeral"}},
                ]
                if dyn_part:
                    user_blocks.append({"type": "text", "text": dyn_part})
                body = {
                    "model": model,
                    "max_tokens": max(256, int(max_tokens)),
                    "messages": [{"role": "user", "content": user_blocks}],
                }
                if (sys_prompt or "").strip():
                    body["system"] = [{"type": "text", "text": sys_prompt}]
            else:
                body = {
                    "model": model,
                    "max_tokens": max(256, int(max_tokens)),
                    "system": [{"type": "text", "text": sys_prompt, "cache_control": {"type": "ephemeral"}}],
                    "messages": [{"role": "user", "content": user_prompt}],
                }
        else:
            body = {
                "model": model,
                "max_tokens": max(256, int(max_tokens)),
                "system": sys_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
        return url, headers, body

    if provider == "gemini":
        quoted_model = urllib.parse.quote(model, safe="._-")
        if base.endswith("/v1beta"):
            url = f"{base}/models/{quoted_model}:generateContent"
        else:
            url = f"{base}/v1beta/models/{quoted_model}:generateContent"
        if api_key:
            headers["x-goog-api-key"] = api_key
        body = {
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        }
        return url, headers, body

    raise ApiPolicyError(f"Unsupported API provider: {provider!r}")


def parse_api_response(provider: str, data: dict[str, Any], *, base_url: str = "") -> dict[str, Any]:
    """Parse provider JSON payload into agent-offload's unified telemetry dict."""
    text = ""
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    cache_write_tokens = 0
    stop_reason: str | None = None
    error_msg: str | None = None
    resolved_model: str | None = None
    reasoning_tokens = 0
    cost_usd = 0.0
    cost_from_provider: bool | None = None

    def _safe_nonneg_float(raw_v: Any) -> float | None:
        if isinstance(raw_v, bool) or raw_v is None:
            return None
        try:
            v = float(raw_v)
        except (TypeError, ValueError):
            return None
        if v == v and v >= 0.0 and v != float("inf"):
            return v
        return None

    effective_wire = "openai" if (provider == "ollama" and base_url.rstrip("/").endswith("/v1")) else provider

    if effective_wire == "openai":
        if isinstance(data.get("model"), str) and data["model"].strip():
            resolved_model = data["model"].strip()
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if isinstance(content, str):
                text = content.strip()
            elif isinstance(content, list):
                text = "\n".join(
                    str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"
                ).strip()
            stop_reason = choices[0].get("finish_reason")
            refusal_msg = msg.get("refusal")
            if isinstance(refusal_msg, str) and refusal_msg.strip():
                if not text:
                    text = refusal_msg.strip()
                if not error_msg:
                    error_msg = f"model_refusal: {refusal_msg.strip()[:200]}"
        usage = data.get("usage") or {}
        if isinstance(usage, dict):
            input_tokens = int(usage.get("prompt_tokens") or 0)
            output_tokens = int(usage.get("completion_tokens") or 0)
            ptd = usage.get("prompt_tokens_details") or {}
            if isinstance(ptd, dict):
                cache_read_tokens = int(ptd.get("cached_tokens") or 0)
            ctd = usage.get("completion_tokens_details") or {}
            if isinstance(ctd, dict):
                reasoning_tokens = int(ctd.get("reasoning_tokens") or 0)
            # Some OpenAI-compatible gateways report prompt_cache_hit_tokens directly
            if cache_read_tokens == 0 and usage.get("prompt_cache_hit_tokens"):
                cache_read_tokens = int(usage.get("prompt_cache_hit_tokens") or 0)
            # Subtract cached tokens from uncached input if provider reports prompt_tokens as inclusive
            if cache_read_tokens > 0 and input_tokens >= cache_read_tokens:
                input_tokens -= cache_read_tokens
            c_val = _safe_nonneg_float(usage.get("cost"))
            if c_val is not None:
                cost_usd = c_val
                cost_from_provider = True

    elif effective_wire == "anthropic":
        if isinstance(data.get("model"), str) and data["model"].strip():
            resolved_model = data["model"].strip()
        blocks = data.get("content") or []
        if isinstance(blocks, list):
            text = "\n".join(
                str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
            ).strip()
        stop_reason = data.get("stop_reason")
        usage = data.get("usage") or {}
        if isinstance(usage, dict):
            input_tokens = int(usage.get("input_tokens") or 0)
            output_tokens = int(usage.get("output_tokens") or 0)
            cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
            cache_write_tokens = int(usage.get("cache_creation_input_tokens") or 0)
            c_val = _safe_nonneg_float(usage.get("cost"))
            if c_val is not None:
                cost_usd = c_val
                cost_from_provider = True

    elif effective_wire == "gemini":
        mv = data.get("modelVersion") or data.get("model")
        if isinstance(mv, str) and mv.strip():
            resolved_model = mv.strip()
        cands = data.get("candidates") or []
        if cands and isinstance(cands[0], dict):
            parts = ((cands[0].get("content") or {}).get("parts")) or []
            if isinstance(parts, list):
                text = "\n".join(
                    str(p.get("text") or "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)
                ).strip()
            stop_reason = cands[0].get("finishReason")
        um = data.get("usageMetadata") or {}
        if isinstance(um, dict):
            prompt_toks = int(um.get("promptTokenCount") or 0)
            output_tokens = int(um.get("candidatesTokenCount") or 0)
            cache_read_tokens = int(um.get("cachedContentTokenCount") or 0)
            reasoning_tokens = int(um.get("thoughtsTokenCount") or 0)
            input_tokens = max(0, prompt_toks - cache_read_tokens)

    elif effective_wire == "ollama":
        if isinstance(data.get("model"), str) and data["model"].strip():
            resolved_model = data["model"].strip()
        msg = data.get("message") or {}
        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
            text = msg["content"].strip()
        elif isinstance(data.get("response"), str):
            text = data["response"].strip()
        stop_reason = data.get("done_reason") or ("stop" if data.get("done") else None)
        input_tokens = int(data.get("prompt_eval_count") or 0)
        output_tokens = int(data.get("eval_count") or 0)

    if isinstance(data.get("error"), dict):
        error_msg = str(data["error"].get("message") or data["error"])
    elif isinstance(data.get("error"), str) and data["error"]:
        error_msg = data["error"]

    if not error_msg and is_refusal_stop_reason(stop_reason):
        error_msg = f"model_refusal: request refused by model (stop_reason={stop_reason})"

    return {
        "text": text,
        "turns": 1 if text else 0,
        "tool_calls": 0,
        "edit_write_calls": 0,
        "input_tokens": max(0, input_tokens),
        "output_tokens": max(0, output_tokens),
        "cache_read_tokens": max(0, cache_read_tokens),
        "cache_write_tokens": max(0, cache_write_tokens),
        "reasoning_tokens": max(0, reasoning_tokens),
        "cost_usd": cost_usd,
        "cost_from_provider": cost_from_provider,
        "resolved_model": resolved_model,
        "duration_ms": 0,
        "turn_durations_ms": [],
        "stop_reason": stop_reason,
        "truncated": is_truncation_stop_reason(stop_reason),
        "error": error_msg,
        "trace_lines": [],
        "last_tool": None,
        "in_flight_tool": None,
        "thinking_chars": 0,
        "backend_session_id": None,
    }


def validate_api_tool_requirement(
    scene_name: str,
    requires_tools: bool,
    files: list[str] | None,
    work_dir: str,
    *,
    never_inline_scenes: frozenset[str],
    is_sensitive_fn: Any,
) -> str | None:
    """Return policy error message if tool-less `backend='api'` cannot serve `scene_name`, else None."""
    if not requires_tools:
        return None
    if scene_name in never_inline_scenes:
        return (
            f"[API_REQUIRES_TOOLS] Scene '{scene_name}' requires agent tools (git/search/web/repo inspection) "
            "that tool-less backend='api' cannot execute. Use a CLI worker backend (pi, claude, codex, opencode, gemini) "
            "or scene='fast'."
        )
    if not files:
        return (
            f"[API_REQUIRES_TOOLS] Scene '{scene_name}' requires tools and no explicit files were supplied "
            "for complete inline context. Pass a tool-capable CLI backend, use scene='fast', or supply explicit small files."
        )
    root = pathlib.Path(work_dir).resolve()
    total_bytes = 0
    for f in files:
        raw_p = pathlib.Path(f)
        cand = raw_p if raw_p.is_absolute() else (root / raw_p)
        try:
            resolved = cand.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            return f"[API_REQUIRES_TOOLS] Target file {f!r} escapes workspace {work_dir!r}."
        if resolved.is_dir():
            return (
                f"[API_REQUIRES_TOOLS] Scene '{scene_name}' cannot inline directory {f!r} on tool-less backend='api'. "
                "Use a tool-capable CLI backend."
            )
        if not resolved.is_file():
            return f"[API_REQUIRES_TOOLS] Target file {f!r} does not exist for inline context on backend='api'."
        if is_sensitive_fn(resolved):
            return f"[API_REQUIRES_TOOLS] Target file {f!r} is blocked as a sensitive path on backend='api'."
        try:
            size = resolved.stat().st_size
        except OSError:
            return f"[API_REQUIRES_TOOLS] Cannot stat target file {f!r} for backend='api'."
        total_bytes += size
        if total_bytes > API_INLINE_MAX_BYTES:
            return (
                f"[API_REQUIRES_TOOLS] Declared files exceed backend='api' {API_INLINE_MAX_BYTES // 1024} KiB inline cap "
                f"for tool-dependent scene '{scene_name}'. Use a tool-capable CLI backend."
            )
    return None


def _empty_parsed(error: str | None = None) -> dict[str, Any]:
    return {
        "text": "",
        "turns": 0,
        "tool_calls": 0,
        "edit_write_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "cost_usd": 0.0,
        "cost_from_provider": None,
        "resolved_model": None,
        "duration_ms": 0,
        "turn_durations_ms": [],
        "stop_reason": None,
        "truncated": False,
        "error": error,
        "trace_lines": [],
        "last_tool": None,
        "in_flight_tool": None,
        "thinking_chars": 0,
        "backend_session_id": None,
    }


def call_api_backend(
    *,
    sys_prompt: str,
    user_prompt: str,
    model: str,
    cwd: str,
    files: list[str] | None,
    max_chars: int,
    timeout: int,
    user_config: dict[str, Any] | None = None,
    prompt_cache_key: str | None = None,
) -> dict[str, Any]:
    """Execute one zero-cold-start HTTP completion call against the configured API provider."""
    settings = resolve_api_settings(model, user_config=user_config)
    provider = settings["provider"]
    base_url = settings["base_url"]
    api_key = settings["api_key"]
    key_env = settings["api_key_env"]
    wire_model = settings["model"]

    if provider != "ollama" and not api_key:
        hint = f"export {key_env}=..." if key_env else "export OFFLOAD_API_KEY=..."
        return {
            "ok": False,
            "parsed": _empty_parsed("missing API key"),
            "config_error": f"missing API key for provider '{provider}' ({hint})",
            "retryable": False,
            "timed_out": False,
            "status_code": None,
            "error": "missing_api_key",
            "warnings": [],
            "duration_ms": 0,
            "provider": provider,
        }

    inlined, warnings = inline_files_for_api(files, cwd=cwd)
    inlined_clean = inlined.strip() if inlined else ""
    # Static [INLINED_FILES] MUST precede dynamic user_prompt so repeated queries share KV prefix (#162).
    full_user_prompt = f"{inlined_clean}\n\n{user_prompt}" if inlined_clean else user_prompt
    # Derive sensible max_tokens budget from scene max_chars (Anthropic requires explicit max_tokens)
    max_tokens = max(512, min(8192, int(max_chars)))

    url, headers, body = build_api_request(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        model=wire_model,
        sys_prompt=sys_prompt,
        user_prompt=full_user_prompt,
        max_tokens=max_tokens,
        inlined_prefix=inlined_clean,
        prompt_cache_key=prompt_cache_key,
    )

    req = urllib.request.Request(
        url=url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    parsed_url = urllib.parse.urlparse(url)
    handlers: list[Any] = [_NoRedirectHandler()]
    if (parsed_url.hostname or "").lower() in _LOOPBACK_HOSTS:
        # Bypass system/env HTTP proxies for loopback endpoints (e.g. local Ollama / vLLM)
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=max(1, int(timeout))) as resp:
            status_code = getattr(resp, "status", 200)
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        code = int(getattr(exc, "code", 0) or 0)
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(exc)
        finally:
            try:
                exc.close()
            except Exception:
                pass
        safe_body = redact_secrets(err_body, api_key).strip()[:300]
        err_str = f"HTTP {code}: {safe_body}" if safe_body else f"HTTP {code}"
        if code in (400, 401, 403, 404):
            return {
                "ok": False,
                "parsed": _empty_parsed(err_str),
                "config_error": err_str,
                "retryable": False,
                "timed_out": False,
                "status_code": code,
                "error": err_str,
                "warnings": warnings,
                "duration_ms": elapsed_ms,
                "provider": provider,
            }
        is_retryable = code == 429 or code >= 500
        return {
            "ok": False,
            "parsed": _empty_parsed(err_str),
            "config_error": None,
            "retryable": is_retryable,
            "timed_out": False,
            "status_code": code,
            "error": err_str,
            "warnings": warnings,
            "duration_ms": elapsed_ms,
            "provider": provider,
        }
    except (TimeoutError, socket.timeout):
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": False,
            "parsed": _empty_parsed(f"API request timed out after {timeout}s"),
            "config_error": None,
            "retryable": False,
            "timed_out": True,
            "status_code": None,
            "error": f"API request timed out after {timeout}s",
            "warnings": warnings,
            "duration_ms": elapsed_ms,
            "provider": provider,
        }
    except urllib.error.URLError as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return {
                "ok": False,
                "parsed": _empty_parsed(f"API request timed out after {timeout}s"),
                "config_error": None,
                "retryable": False,
                "timed_out": True,
                "status_code": None,
                "error": f"API request timed out after {timeout}s",
                "warnings": warnings,
                "duration_ms": elapsed_ms,
                "provider": provider,
            }
        safe_reason = redact_secrets(str(reason), api_key)[:300]
        return {
            "ok": False,
            "parsed": _empty_parsed(f"network error: {safe_reason}"),
            "config_error": None,
            "retryable": True,
            "timed_out": False,
            "status_code": None,
            "error": f"network error: {safe_reason}",
            "warnings": warnings,
            "duration_ms": elapsed_ms,
            "provider": provider,
        }

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    raw_text = raw_bytes.decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        safe_snip = redact_secrets(raw_text, api_key)[:240]
        err_str = f"invalid JSON from API ({exc}): {safe_snip}"
        return {
            "ok": False,
            "parsed": _empty_parsed(err_str),
            "config_error": None,
            "retryable": False,
            "timed_out": False,
            "status_code": status_code,
            "error": err_str,
            "warnings": warnings,
            "duration_ms": elapsed_ms,
            "provider": provider,
        }

    if not isinstance(payload, dict):
        err_str = "unexpected non-object JSON payload from API"
        return {
            "ok": False,
            "parsed": _empty_parsed(err_str),
            "config_error": None,
            "retryable": False,
            "timed_out": False,
            "status_code": status_code,
            "error": err_str,
            "warnings": warnings,
            "duration_ms": elapsed_ms,
            "provider": provider,
        }

    parsed = parse_api_response(provider, payload, base_url=base_url)
    parsed["duration_ms"] = elapsed_ms
    refused = is_refusal_stop_reason(parsed.get("stop_reason"))
    ok = bool(parsed["text"]) and not parsed["error"] and not refused
    err = parsed["error"] or (
        f"model_refusal: request refused by model (stop_reason={parsed.get('stop_reason')})"
        if refused
        else (None if ok else "empty_response")
    )
    return {
        "ok": ok,
        "parsed": parsed,
        "config_error": None,
        "retryable": False,
        "timed_out": False,
        "status_code": status_code,
        "error": err,
        "truncated": bool(parsed.get("truncated")),
        "warnings": warnings,
        "duration_ms": elapsed_ms,
        "provider": provider,
    }
