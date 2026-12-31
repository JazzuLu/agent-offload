#!/usr/bin/env python3
"""Zero-dependency public model catalog, tiering, and token/cost estimators (agent-offload v1.3).

Shared across:
- Per-run audit ledger & estimated flagship savings (`scripts/audit.py`)
- Interactive choice-first `setup` wizard recommendations
- Heterogeneous multi-family diff review
"""

from __future__ import annotations

import math
import re
from typing import Any

import guard_policy

CATALOG_VERSION = "2026-12"
DEFAULT_REFERENCE_BRAIN = "claude-opus-4-5"

# Estimated public USD pricing per 1M tokens (input / output / cache_read / cache_write).
# Clearly labeled `est.` in all user-facing reports and overridable via ~/.config/agent-offload/config.json.
MODEL_CATALOG: dict[str, dict[str, Any]] = {
    # --- Brain (frontier / flagship models; protected from accidental worker dispatch) ---
    "claude-opus-4-6": {
        "tier": "brain",
        "family": "anthropic",
        "strengths": ["architecture", "coding", "review"],
        "cost_per_1m": {"input": 5.0, "output": 25.0, "cache_read": 0.5, "cache_write": 6.25},
    },
    "claude-opus-4-5": {
        "tier": "brain",
        "family": "anthropic",
        "strengths": ["architecture", "coding", "review"],
        "cost_per_1m": {"input": 5.0, "output": 25.0, "cache_read": 0.5, "cache_write": 6.25},
    },
    "claude-opus-4": {
        "tier": "brain",
        "family": "anthropic",
        "strengths": ["architecture", "coding", "review"],
        "cost_per_1m": {"input": 15.0, "output": 75.0, "cache_read": 1.5, "cache_write": 18.75},
    },
    "claude-sonnet-4-5": {
        "tier": "brain",
        "family": "anthropic",
        "strengths": ["architecture", "coding", "review"],
        "cost_per_1m": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    },
    "gpt-5-pro": {
        "tier": "brain",
        "family": "openai",
        "strengths": ["architecture", "coding", "review"],
        "cost_per_1m": {"input": 15.0, "output": 120.0, "cache_read": 1.5, "cache_write": 15.0},
    },
    "gpt-5": {
        "tier": "brain",
        "family": "openai",
        "strengths": ["architecture", "coding", "review"],
        "cost_per_1m": {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 1.25},
    },
    "o3-pro": {
        "tier": "brain",
        "family": "openai",
        "strengths": ["architecture", "review"],
        "cost_per_1m": {"input": 20.0, "output": 80.0, "cache_read": 2.0, "cache_write": 20.0},
    },
    "o1-pro": {
        "tier": "brain",
        "family": "openai",
        "strengths": ["architecture", "review"],
        "cost_per_1m": {"input": 15.0, "output": 60.0, "cache_read": 1.5, "cache_write": 15.0},
    },
    "gemini-3-pro": {
        "tier": "brain",
        "family": "google",
        "strengths": ["architecture", "coding", "research"],
        "cost_per_1m": {"input": 2.0, "output": 12.0, "cache_read": 0.2, "cache_write": 2.0},
    },
    "gemini-2.5-pro": {
        "tier": "brain",
        "family": "google",
        "strengths": ["architecture", "coding", "research"],
        "cost_per_1m": {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 1.25},
    },
    # --- Worker Strong (high-value coding / research / diff review workers) ---
    "deepseek-v3": {
        "tier": "worker_strong",
        "family": "deepseek",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.27, "output": 1.1, "cache_read": 0.07, "cache_write": 0.27},
    },
    "deepseek-chat": {
        "tier": "worker_strong",
        "family": "deepseek",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.27, "output": 1.1, "cache_read": 0.07, "cache_write": 0.27},
    },
    "deepseek-r1": {
        "tier": "worker_strong",
        "family": "deepseek",
        "strengths": ["research", "review"],
        "cost_per_1m": {"input": 0.55, "output": 2.19, "cache_read": 0.14, "cache_write": 0.55},
    },
    "qwen3-coder": {
        "tier": "worker_strong",
        "family": "qwen",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.3, "output": 1.2, "cache_read": 0.06, "cache_write": 0.3},
    },
    "qwen2.5-coder": {
        "tier": "worker_strong",
        "family": "qwen",
        "strengths": ["coding", "research"],
        "cost_per_1m": {"input": 0.2, "output": 0.8, "cache_read": 0.04, "cache_write": 0.2},
    },
    "glm-4.7": {
        "tier": "worker_strong",
        "family": "zhipu",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.4, "output": 1.6, "cache_read": 0.08, "cache_write": 0.4},
    },
    "glm-4.5": {
        "tier": "worker_strong",
        "family": "zhipu",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.35, "output": 1.4, "cache_read": 0.07, "cache_write": 0.35},
    },
    "kimi-k2": {
        "tier": "worker_strong",
        "family": "moonshot",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.6, "output": 2.5, "cache_read": 0.15, "cache_write": 0.6},
    },
    "kimi-k2.5": {
        "tier": "worker_strong",
        "family": "moonshot",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.6, "output": 2.5, "cache_read": 0.15, "cache_write": 0.6},
    },
    "kimi-k2.7-code": {
        "tier": "worker_strong",
        "family": "moonshot",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.6, "output": 2.5, "cache_read": 0.15, "cache_write": 0.6},
    },
    "gpt-5-mini": {
        "tier": "worker_strong",
        "family": "openai",
        "strengths": ["coding", "research", "review"],
        "cost_per_1m": {"input": 0.25, "output": 2.0, "cache_read": 0.025, "cache_write": 0.25},
    },
    "claude-sonnet-4": {
        "tier": "worker_strong",
        "family": "anthropic",
        "strengths": ["coding", "review"],
        "cost_per_1m": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    },
    "gemini-2.5-flash": {
        "tier": "worker_strong",
        "family": "google",
        "strengths": ["research", "coding", "fast"],
        "cost_per_1m": {"input": 0.15, "output": 0.6, "cache_read": 0.0375, "cache_write": 0.15},
    },
    # --- Worker Fast (ultra-cheap summaries, extraction, formatting) ---
    "claude-haiku-4-5": {
        "tier": "worker_fast",
        "family": "anthropic",
        "strengths": ["fast", "research"],
        "cost_per_1m": {"input": 1.0, "output": 5.0, "cache_read": 0.1, "cache_write": 1.25},
    },
    "claude-3-5-haiku": {
        "tier": "worker_fast",
        "family": "anthropic",
        "strengths": ["fast", "research"],
        "cost_per_1m": {"input": 0.8, "output": 4.0, "cache_read": 0.08, "cache_write": 1.0},
    },
    "gemini-2.5-flash-lite": {
        "tier": "worker_fast",
        "family": "google",
        "strengths": ["fast"],
        "cost_per_1m": {"input": 0.1, "output": 0.4, "cache_read": 0.025, "cache_write": 0.1},
    },
    "gemini-2.0-flash": {
        "tier": "worker_fast",
        "family": "google",
        "strengths": ["fast", "research"],
        "cost_per_1m": {"input": 0.1, "output": 0.4, "cache_read": 0.025, "cache_write": 0.1},
    },
    "gpt-5-nano": {
        "tier": "worker_fast",
        "family": "openai",
        "strengths": ["fast"],
        "cost_per_1m": {"input": 0.05, "output": 0.4, "cache_read": 0.005, "cache_write": 0.05},
    },
    "gpt-4o-mini": {
        "tier": "worker_fast",
        "family": "openai",
        "strengths": ["fast", "research"],
        "cost_per_1m": {"input": 0.15, "output": 0.6, "cache_read": 0.075, "cache_write": 0.15},
    },
    "glm-4.5-air": {
        "tier": "worker_fast",
        "family": "zhipu",
        "strengths": ["fast", "research"],
        "cost_per_1m": {"input": 0.1, "output": 0.4, "cache_read": 0.02, "cache_write": 0.1},
    },
    # --- Local (zero marginal API cost) ---
    "ollama": {
        "tier": "local",
        "family": "local",
        "strengths": ["local", "fast"],
        "cost_per_1m": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
    },
    "llama3": {
        "tier": "local",
        "family": "local",
        "strengths": ["local", "fast"],
        "cost_per_1m": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
    },
    "mistral": {
        "tier": "local",
        "family": "local",
        "strengths": ["local", "fast"],
        "cost_per_1m": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
    },
    "gemma": {
        "tier": "local",
        "family": "local",
        "strengths": ["local", "fast"],
        "cost_per_1m": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
    },
    "codellama": {
        "tier": "local",
        "family": "local",
        "strengths": ["local", "coding"],
        "cost_per_1m": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
    },
}

_DATE_SUFFIX_RE = guard_policy._DATE_SUFFIX_RE
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_SORTED_CATALOG_KEYS = sorted(MODEL_CATALOG.keys(), key=len, reverse=True)
_ULTRALIGHT_BAND_RE = re.compile(
    r"(?:^|[-_./:\s])(?:flash-lite|flash_lite|nano|haiku|micro)(?:$|[-_./:\s0-9])",
    re.IGNORECASE,
)


def parse_model_ref(model: str | None) -> guard_policy.ModelRef:
    return guard_policy.parse_model_ref(model)


def get_model_override(model: str | None, user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    return guard_policy.get_model_override(model, user_config)


def infer_model_family(
    model: str | None,
    backend: str = "",
    *,
    strict_verified: bool = False,
    user_config: dict[str, Any] | None = None,
    family_hint: str | list[str] | None = None,
) -> str:
    entry = lookup_model(model or "", user_config=user_config)
    return guard_policy.infer_model_family(
        model,
        backend,
        strict_verified=strict_verified,
        catalog_family=entry.get("family"),
        user_config=user_config,
        family_hint=family_hint,
    )


def _normalize_leaf(model: str) -> tuple[str, str, str]:
    ref = guard_policy.parse_model_ref(model)
    raw = ref.raw.lower()
    return raw, ref.leaf, ref.canonical_base


def _sanitize_pricing_dict(raw: Any) -> dict[str, float] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, float] = {}
    for key in ("input", "output", "cache_read", "cache_write"):
        if key in raw:
            try:
                val = float(raw[key])
            except (TypeError, ValueError):
                continue
            if math.isfinite(val) and val >= 0.0:
                out[key] = val
    return out if ("input" in out or "output" in out) else None


def _match_catalog_key(raw: str, leaf_clean: str) -> str | None:
    if raw.startswith(("ollama/", "local/")):
        return "ollama"
    if leaf_clean in MODEL_CATALOG:
        return leaf_clean
    # Segment-bounded prefix match (longest key wins so `gemini-2.5-flash-lite` beats `gemini-2.5-flash`
    # and `gpt-5-mini` does NOT falsely match `gpt-5`).
    for key in _SORTED_CATALOG_KEYS:
        if leaf_clean == key:
            return key
        if leaf_clean.startswith(key + "-") or leaf_clean.startswith(key + ".") or leaf_clean.startswith(key + "_"):
            # Guard against `gpt-5` matching `gpt-5-mini` / `gpt-5-nano` / `gpt-5-pro`
            if key == "gpt-5" and any(t in leaf_clean for t in ("mini", "nano", "pro")):
                continue
            if key == "claude-opus-4" and any(leaf_clean.startswith(p) for p in ("claude-opus-4-5", "claude-opus-4-6", "claude-opus-4.5", "claude-opus-4.6")):
                continue
            return key
        # Dot-to-dash equivalence (e.g. claude-opus-4.5 -> claude-opus-4-5)
        leaf_dashed = leaf_clean.replace(".", "-")
        if leaf_dashed == key or leaf_dashed.startswith(key + "-"):
            if key == "gpt-5" and any(t in leaf_dashed for t in ("mini", "nano", "pro")):
                continue
            if key == "claude-opus-4" and any(leaf_dashed.startswith(p) for p in ("claude-opus-4-5", "claude-opus-4-6")):
                continue
            return key
    return None


def lookup_model(model: str | None, user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Look up tier, family, strengths, and estimated pricing for a model ID."""
    if not model or not str(model).strip():
        return {
            "canonical": "unknown",
            "tier": "unknown",
            "family": "unknown",
            "strengths": [],
            "cost_per_1m": None,
            "known": False,
            "catalog_version": CATALOG_VERSION,
        }

    raw, leaf_exact, leaf_clean = _normalize_leaf(str(model))
    # Exact-first lookup before date-suffix stripping (preserves snapshot-specific entries)
    matched_key = _match_catalog_key(raw, leaf_exact)
    if matched_key is None and leaf_clean != leaf_exact:
        matched_key = _match_catalog_key(raw, leaf_clean)

    if matched_key is not None:
        base = MODEL_CATALOG[matched_key]
        entry: dict[str, Any] = {
            "canonical": matched_key,
            "tier": base["tier"],
            "family": base["family"],
            "strengths": list(base["strengths"]),
            "cost_per_1m": dict(base["cost_per_1m"]),
            "known": True,
            "catalog_version": CATALOG_VERSION,
        }
    else:
        entry = {
            "canonical": leaf_clean or raw,
            "tier": "unknown",
            "family": "unknown",
            "strengths": [],
            "cost_per_1m": None,
            "known": False,
            "catalog_version": CATALOG_VERSION,
        }

    # Merge user pricing overrides if present
    if isinstance(user_config, dict) and isinstance(user_config.get("pricing"), dict):
        pricing_map = {str(k).strip().lower(): v for k, v in user_config["pricing"].items()}
        for cand in (raw, leaf_exact, leaf_clean, entry["canonical"]):
            if cand in pricing_map:
                override = _sanitize_pricing_dict(pricing_map[cand])
                if override:
                    merged = dict(entry["cost_per_1m"] or {})
                    merged.update(override)
                    entry["cost_per_1m"] = merged
                    entry["pricing_overridden"] = True
                break

    return entry


VALID_BILLING_MODES: tuple[str, ...] = ("api", "subscription", "free")


def normalize_billing_mode(raw: Any, *, default: str = "api") -> str:
    """Normalize a billing mode string to 'api' | 'subscription' | 'free'."""
    if not isinstance(raw, str):
        return default
    val = raw.strip().lower()
    if val in VALID_BILLING_MODES:
        return val
    if val in ("sub", "plan", "quota", "pro", "max", "ultra", "plus"):
        return "subscription"
    if val in ("local", "zero", "free_tier"):
        return "free"
    return default


def get_brain_billing(user_config: dict[str, Any] | None = None) -> str:
    """Resolve optional Brain billing mode (`api | subscription | free`, default `api`)."""
    if not isinstance(user_config, dict):
        return "api"
    raw = user_config.get("brain_billing")
    if isinstance(raw, str) and raw.strip():
        return normalize_billing_mode(raw)
    brain_obj = user_config.get("brain")
    if isinstance(brain_obj, dict) and brain_obj.get("billing"):
        return normalize_billing_mode(brain_obj.get("billing"))
    return "api"


def get_worker_billing(
    backend: str | None,
    model: str | None = None,
    user_config: dict[str, Any] | None = None,
    *,
    group_id: str | None = None,
) -> str:
    """Resolve optional Worker billing mode (`api | subscription | free`, default `api`).

    Precedence (Spec §4.2):
      1. `route_groups.<group_id>.billing` (or matching `(backend, model)` route_group).
      2. Exact `(backend, model)` match in `role_pool` with explicit `billing`.
      3. `model_overrides.<model>.billing`.
      4. `backends.<backend>.billing` in user config.
      5. Backend-level wildcard fallback in `role_pool`.
      6. `worker_billing` global fallback in user config.
      7. Host-native dispatches (`native:*`) default to `subscription`.
      8. Default `api` for 100% backward compatibility.
    """
    bk = str(backend or "").strip().lower()
    mod = str(model or "").strip().lower()
    gid = str(group_id or "").strip()
    if isinstance(user_config, dict):
        # 1. route_groups.<group_id>.billing (top precedence)
        rgs = user_config.get("route_groups")
        if isinstance(rgs, dict):
            if gid and isinstance(rgs.get(gid), dict) and rgs[gid].get("billing"):
                return normalize_billing_mode(rgs[gid].get("billing"))
            if bk and mod:
                for gdef in rgs.values():
                    if not isinstance(gdef, dict) or not gdef.get("billing"):
                        continue
                    gbk = str(gdef.get("backend") or "").strip().lower()
                    gmod = str(gdef.get("model") or "").strip().lower()
                    if gbk == bk and gmod == mod:
                        return normalize_billing_mode(gdef.get("billing"))
        rp = user_config.get("role_pool")
        if isinstance(rp, dict) and bk and mod:
            # 2. Exact (backend, model) match in role_pool.
            for role in ("worker", "fast", "review_pool"):
                entries = rp.get(role)
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if not isinstance(entry, dict) or not entry.get("billing"):
                        continue
                    ebk = str(entry.get("backend") or "").strip().lower()
                    emod = str(entry.get("model") or "").strip().lower()
                    if ebk == bk and emod and emod == mod:
                        return normalize_billing_mode(entry.get("billing"))
        # 3. model_overrides.<model>.billing
        if mod:
            ov = get_model_override(model, user_config)
            if ov.get("billing"):
                return normalize_billing_mode(ov.get("billing"))
        # 4. backends.<bk>.billing
        bmap = user_config.get("backends")
        if isinstance(bmap, dict) and bk:
            bcfg = bmap.get(bk) or bmap.get(str(backend or "").strip())
            if isinstance(bcfg, dict) and bcfg.get("billing"):
                return normalize_billing_mode(bcfg.get("billing"))
        if isinstance(rp, dict) and bk:
            # Pass 2: backend-level wildcard fallback in role_pool (if backends.<bk>.billing absent).
            for role in ("worker", "fast", "review_pool"):
                entries = rp.get(role)
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if not isinstance(entry, dict) or not entry.get("billing"):
                        continue
                    ebk = str(entry.get("backend") or "").strip().lower()
                    emod = str(entry.get("model") or "").strip().lower()
                    if ebk == bk and (not mod or not emod):
                        return normalize_billing_mode(entry.get("billing"))
        if user_config.get("worker_billing"):
            return normalize_billing_mode(user_config.get("worker_billing"))
    if bk.startswith("native:"):
        return "subscription"
    return "api"


def _lookup_synced_price(
    raw: str,
    leaf_exact: str,
    leaf_clean: str,
    *,
    has_free_tag: bool,
    state_dir: Any = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Look up local synced price cache without network I/O; returns `(record, is_explicit_free)`."""
    import catalog_sync

    synced = catalog_sync.load_synced_prices(state_dir=state_dir)
    if not synced:
        return None, False
    # Exact `:free` verification first (only counts as free if cache explicitly marks explicit_free=True).
    if has_free_tag:
        for fcand in (raw, f"{leaf_exact}:free", f"{leaf_clean}:free"):
            rec = synced.get(fcand)
            if isinstance(rec, dict) and rec.get("explicit_free") is True:
                return rec, True
    # Positive-rate lookup (exact-first leaf, then date-stripped canonical_base).
    for cand in (raw, leaf_exact, leaf_clean):
        rec = synced.get(cand)
        if not isinstance(rec, dict):
            continue
        p_in = rec.get("input")
        p_out = rec.get("output")
        if isinstance(p_in, (int, float)) and isinstance(p_out, (int, float)):
            if float(p_in) > 0.0 or float(p_out) > 0.0:
                return rec, False
            if rec.get("explicit_free") is True and has_free_tag:
                return rec, True
    return None, False


def resolve_model_pricing(
    model: str | None,
    *,
    user_config: dict[str, Any] | None = None,
    worker_billing: str = "api",
    state_dir: Any = None,
) -> tuple[str, dict[str, float] | None]:
    """Resolve authoritative local pricing source and per-1M rates (Spec §6.2).

    Returns ``(cost_status, cost_per_1m)`` where ``cost_status`` is one of:
    ``"free" | "user_override" | "synced_cache" | "builtin_catalog" | "unpriced"``.
    A `:free` tag alone NEVER zeros a known paid model unless verified `explicit_free: true`
    in the synced cache or explicitly configured as `billing="free"`.
    """
    ref = guard_policy.parse_model_ref(model)
    raw = ref.raw.lower()
    leaf_exact = ref.leaf
    leaf_clean = ref.canonical_base

    # 1. Explicit free billing (config / model_overrides)
    ov = get_model_override(model, user_config)
    if normalize_billing_mode(worker_billing) == "free" or normalize_billing_mode(ov.get("billing"), default="api") == "free":
        return "free", {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0}

    # 2. Exact `:free` verified `explicit_free: true` in local synced cache
    synced_rec, synced_is_free = _lookup_synced_price(
        raw, leaf_exact, leaf_clean, has_free_tag=ref.has_free_tag, state_dir=state_dir
    )
    if synced_is_free and synced_rec is not None:
        return "free", {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0}

    # 3. User `config.json` `pricing.<model>` override
    info = lookup_model(model, user_config=user_config)
    if info.get("pricing_overridden") and info.get("cost_per_1m") is not None:
        return "user_override", dict(info["cost_per_1m"])

    # 4. Local synced cache (positive rates)
    if synced_rec is not None:
        p = _sanitize_pricing_dict(synced_rec)
        if p and (float(p.get("input", 0.0)) > 0.0 or float(p.get("output", 0.0)) > 0.0):
            return "synced_cache", p

    # 5. Built-in minimal MODEL_CATALOG fallback
    if info.get("known") and info.get("cost_per_1m") is not None:
        if info.get("tier") == "local":
            return "free", {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0}
        return "builtin_catalog", dict(info["cost_per_1m"])

    # 6. Honestly unpriced
    return "unpriced", None


def get_reference_brain(
    user_config: dict[str, Any] | None = None,
    *,
    state_dir: Any = None,
) -> dict[str, Any]:
    """Resolve the reference Brain flagship model and pricing (user override -> synced cache -> built-in)."""
    ref_name = DEFAULT_REFERENCE_BRAIN
    if isinstance(user_config, dict):
        custom_ref = user_config.get("reference_brain_model")
        if isinstance(custom_ref, str) and custom_ref.strip():
            ref_name = custom_ref.strip()
    info = lookup_model(ref_name, user_config=user_config)
    status, resolved_p = resolve_model_pricing(ref_name, user_config=user_config, state_dir=state_dir)
    if resolved_p is not None and status in ("user_override", "synced_cache", "builtin_catalog"):
        info["cost_per_1m"] = resolved_p
        info["pricing_source"] = status
        return info
    if info.get("cost_per_1m") is None:
        fallback = MODEL_CATALOG[DEFAULT_REFERENCE_BRAIN]
        info["cost_per_1m"] = dict(fallback["cost_per_1m"])
        info["pricing_fallback"] = DEFAULT_REFERENCE_BRAIN
    info["billing"] = get_brain_billing(user_config)
    return info


def estimate_tokens(text: str | None) -> int:
    """Zero-dependency heuristic token estimator for mixed ASCII/code + CJK text."""
    if not text:
        return 0
    if not text.strip():
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    non_cjk_count = max(0, len(text) - cjk_count)
    est = int(round(cjk_count * 1.1 + non_cjk_count / 3.8))
    return max(1, est)


def estimate_cost_usd(
    pricing: dict[str, float] | None,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    """Estimate USD cost for a token breakdown using KV-cache-aware per-1M pricing."""
    if not pricing:
        return 0.0
    p_in = float(pricing.get("input", 0.0))
    p_out = float(pricing.get("output", 0.0))
    p_cr = float(pricing.get("cache_read", p_in * 0.1))
    p_cw = float(pricing.get("cache_write", p_in * 1.25))
    total = (
        max(0, int(input_tokens)) * p_in
        + max(0, int(output_tokens)) * p_out
        + max(0, int(cache_read_tokens)) * p_cr
        + max(0, int(cache_write_tokens)) * p_cw
    )
    return total / 1_000_000.0


def infer_capability_band(
    model: str | None,
    *,
    user_config: dict[str, Any] | None = None,
) -> str:
    """Infer default 4-band capability tier (``fast|read|exec|strong_review``) for a raw model."""
    ov = get_model_override(model, user_config)
    ov_band = str(ov.get("capability_band") or "").strip().lower()
    if ov_band in ("fast", "read", "exec", "strong_review"):
        return ov_band
    info = lookup_model(model or "", user_config=user_config)
    tier = str(info.get("tier") or "")
    strengths = set(info.get("strengths") or [])
    canon = str(info.get("canonical") or "").lower()
    if tier == "worker_fast":
        return "fast"
    if tier == "worker_strong":
        if "r1" in canon or ("review" in strengths and "coding" not in strengths):
            return "strong_review"
        if "coding" in strengths:
            return "exec"
        return "read"
    if tier == "local":
        return "read"
    if tier == "brain":
        return "strong_review"
    ref = guard_policy.parse_model_ref(model)
    probe = ref.leaf or (model or "").strip().lower()
    if _ULTRALIGHT_BAND_RE.search(probe):
        return "fast"
    if any(tok in probe for tok in ("coder", "deepseek-v3", "deepseek-chat", "glm-4")):
        return "exec"
    return "read"
