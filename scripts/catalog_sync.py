#!/usr/bin/env python3
"""Zero-dependency opt-in cold-path model pricing sync for agent-offload (#176).

Strict leaf module (`LEAF_MODULES` allowlist: `platform_io` ONLY).
- 100% Python stdlib (`urllib.request`, `ssl`, `json` imported lazily on sync).
- Strictly cold-path / opt-in (`offload.py catalog sync|status`): NEVER performs
  network I/O during hot-path `run`, `start`, `pre_tool_guard`, or `mcp_server`.
- Explicitly excluded from `scripts/pre_tool_guard.py` (enforced by AST gate).
- Respects `OFFLOAD_OFFLINE=1`.
- Enforces HTTPS-only, 16 MB response cap, finite/bounds price checks (`<= $500/1M`),
  and anti-bypass synced `$0` guards (synced `0.0` is `explicit_free: true` ONLY when
  upstream explicitly signals free tier; otherwise dropped and treated as `unpriced`).
"""

from __future__ import annotations

import json
import math
import os
import pathlib
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Callable

import platform_io

CACHE_SCHEMA_VERSION = 1
CACHE_FILENAME = "model_prices.json"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
MODELS_DEV_URL = "https://models.dev/api.json"

MAX_RESPONSE_BYTES = 16 * 1024 * 1024  # 16 MiB hard cap
MAX_PRICE_PER_1M_USD = 500.0
DEFAULT_SYNC_TIMEOUT_SEC = 15.0
STALE_CACHE_DAYS = 30.0
HIGH_PRICE_INPUT_PER_1M = 2.50
HIGH_PRICE_OUTPUT_PER_1M = 12.00


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_offline() -> bool:
    return os.environ.get("OFFLOAD_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on")


def resolve_price_cache_path(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    """Return local distilled price cache path (`~/.local/state/agent-offload/model_prices.json`)."""
    if state_dir is not None:
        return pathlib.Path(state_dir).expanduser() / CACHE_FILENAME
    env_state = os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip()
    if env_state:
        return pathlib.Path(env_state).expanduser() / CACHE_FILENAME
    return platform_io.default_state_root() / CACHE_FILENAME


def _validate_https_url(url: str) -> str:
    u = str(url or "").strip()
    if not u.lower().startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS catalog URL: {u!r}")
    return u


def _safe_price_per_1m(raw: Any, *, scale: float = 1.0) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw) * scale
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0 or val > MAX_PRICE_PER_1M_USD:
        return None
    return round(val, 6)


def _safe_context_length(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if 0 < val <= 100_000_000 else None


def is_high_price_model(pricing: dict[str, Any] | None) -> bool:
    """Return True if a pricing dict exceeds cold-path cheap-worker guardrails ($2.50 in / $12.00 out)."""
    if not isinstance(pricing, dict):
        return False
    p_in = pricing.get("input")
    p_out = pricing.get("output")
    try:
        if p_in is not None and float(p_in) >= HIGH_PRICE_INPUT_PER_1M:
            return True
        if p_out is not None and float(p_out) >= HIGH_PRICE_OUTPUT_PER_1M:
            return True
    except (TypeError, ValueError):
        return False
    return False


def _default_fetch_json(url: str, timeout: float = DEFAULT_SYNC_TIMEOUT_SEC) -> Any:
    _validate_https_url(url)
    import ssl
    import urllib.request

    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "agent-offload/catalog-sync (stdlib)",
        },
        method="GET",
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=max(1.0, float(timeout)), context=ctx) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Catalog payload from {url} exceeded {MAX_RESPONSE_BYTES} byte cap.")
    return json.loads(raw.decode("utf-8"))


def _store_distilled_entry(
    models_out: dict[str, dict[str, Any]],
    *,
    full_id: str,
    entry: dict[str, Any],
    explicit_free: bool,
    overwrite: bool = False,
) -> None:
    fid = full_id.strip().lower()
    if not fid:
        return
    leaf = fid.rsplit("/", 1)[-1] if "/" in fid else fid
    # Explicit `:free` entries are stored ONLY under `:free`-suffixed keys so an upstream
    # `is_free: true` record NEVER squats on or overwrites a paid base model key (§6.2).
    if explicit_free:
        free_fid = fid if fid.endswith(":free") else f"{fid}:free"
        free_leaf = (leaf if leaf.endswith(":free") else f"{leaf}:free") if leaf else ""
        keys = [free_fid]
        if free_leaf and free_leaf != free_fid:
            keys.append(free_leaf)
    else:
        keys = [leaf, fid] if leaf and leaf != fid else [fid]
    for k in keys:
        if overwrite or k not in models_out:
            models_out[k] = dict(entry)


def distill_openrouter_payload(payload: Any, *, synced_at: str) -> dict[str, dict[str, Any]]:
    """Distill OpenRouter `/api/v1/models` JSON into sanitized per-1M USD price records."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        pricing = item.get("pricing")
        if not isinstance(pricing, dict):
            continue
        p_in = _safe_price_per_1m(pricing.get("prompt"), scale=1_000_000.0)
        p_out = _safe_price_per_1m(pricing.get("completion"), scale=1_000_000.0)
        if p_in is None or p_out is None:
            continue
        is_zero = p_in == 0.0 and p_out == 0.0
        has_free_signal = bool(
            mid.lower().endswith(":free")
            or item.get("is_free") is True
            or pricing.get("free") is True
        )
        if is_zero and not has_free_signal:
            # Anti-bypass rule (§6.1): unsignaled synced $0 is treated as unpriced, NEVER free.
            continue
        p_cr = _safe_price_per_1m(pricing.get("input_cache_read"), scale=1_000_000.0)
        p_cw = _safe_price_per_1m(pricing.get("input_cache_write"), scale=1_000_000.0)
        rec: dict[str, Any] = {
            "input": p_in,
            "output": p_out,
            "cache_read": p_cr if p_cr is not None else round(p_in * 0.1, 6),
            "cache_write": p_cw if p_cw is not None else round(p_in * 1.25, 6),
            "context_length": _safe_context_length(item.get("context_length")),
            "explicit_free": bool(is_zero and has_free_signal),
            "source": "openrouter",
            "synced_at": synced_at,
        }
        _store_distilled_entry(out, full_id=mid, entry=rec, explicit_free=rec["explicit_free"])
    return out


def distill_models_dev_payload(payload: Any, *, synced_at: str) -> dict[str, dict[str, Any]]:
    """Distill `models.dev/api.json` payload into sanitized per-1M USD price records."""
    if not isinstance(payload, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for prov_id, prov_obj in payload.items():
        if not isinstance(prov_obj, dict):
            continue
        models_map = prov_obj.get("models")
        if not isinstance(models_map, dict):
            continue
        for mkey, mobj in models_map.items():
            if not isinstance(mobj, dict):
                continue
            mid = str(mobj.get("id") or mkey or "").strip()
            if not mid:
                continue
            cost = mobj.get("cost")
            if not isinstance(cost, dict):
                continue
            p_in = _safe_price_per_1m(cost.get("input"), scale=1.0)
            p_out = _safe_price_per_1m(cost.get("output"), scale=1.0)
            if p_in is None or p_out is None:
                continue
            is_zero = p_in == 0.0 and p_out == 0.0
            has_free_signal = bool(
                mid.lower().endswith(":free")
                or mobj.get("is_free") is True
                or cost.get("free") is True
            )
            if is_zero and not has_free_signal:
                continue
            p_cr = _safe_price_per_1m(cost.get("cache_read"), scale=1.0)
            p_cw = _safe_price_per_1m(cost.get("cache_write"), scale=1.0)
            limit_obj = mobj.get("limit") if isinstance(mobj.get("limit"), dict) else {}
            full_id = f"{prov_id}/{mid}" if "/" not in mid else mid
            rec: dict[str, Any] = {
                "input": p_in,
                "output": p_out,
                "cache_read": p_cr if p_cr is not None else round(p_in * 0.1, 6),
                "cache_write": p_cw if p_cw is not None else round(p_in * 1.25, 6),
                "context_length": _safe_context_length(limit_obj.get("context")),
                "explicit_free": bool(is_zero and has_free_signal),
                "source": "models.dev",
                "synced_at": synced_at,
            }
            _store_distilled_entry(out, full_id=full_id, entry=rec, explicit_free=rec["explicit_free"])
    return out


def _atomic_write_cache(path: pathlib.Path, data: dict[str, Any]) -> None:
    platform_io.ensure_private_dir(path.parent)
    encoded = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        if not platform_io.is_windows():
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "wb") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        platform_io.atomic_replace(tmp_name, path)
        if not platform_io.is_windows():
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def load_price_cache(state_dir: str | pathlib.Path | None = None) -> dict[str, Any] | None:
    """Pure local read of `model_prices.json` (NEVER performs network I/O)."""
    path = resolve_price_cache_path(state_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
            return None
        return data
    except Exception:
        return None


def load_synced_prices(state_dir: str | pathlib.Path | None = None) -> dict[str, dict[str, Any]]:
    """Return local cached models dict (or empty dict if missing/corrupt; zero network I/O)."""
    cache = load_price_cache(state_dir)
    if not cache:
        return {}
    raw_models = cache.get("models")
    if not isinstance(raw_models, dict):
        return {}
    return {str(k).strip().lower(): v for k, v in raw_models.items() if isinstance(v, dict)}


def get_price_cache_status(
    state_dir: str | pathlib.Path | None = None,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Return local price cache freshness (`fresh|stale|missing`) without network I/O."""
    path = resolve_price_cache_path(state_dir)
    cache = load_price_cache(state_dir)
    if not cache:
        return {
            "status": "missing",
            "age_days": None,
            "model_count": 0,
            "synced_at": None,
            "sources": [],
            "path": str(path),
        }
    now_ts = time.time() if now is None else float(now)
    synced_ts = cache.get("synced_ts")
    if not isinstance(synced_ts, (int, float)):
        try:
            synced_ts = path.stat().st_mtime
        except OSError:
            synced_ts = now_ts
    age_days = round(max(0.0, (now_ts - float(synced_ts)) / 86400.0), 2)
    status = "stale" if age_days > STALE_CACHE_DAYS else "fresh"
    return {
        "status": status,
        "age_days": age_days,
        "model_count": len(cache.get("models") or {}),
        "synced_at": cache.get("synced_at"),
        "sources": list(cache.get("sources") or []),
        "path": str(path),
    }


def sync_price_catalog(
    *,
    source: str = "openrouter",
    timeout: float = DEFAULT_SYNC_TIMEOUT_SEC,
    state_dir: str | pathlib.Path | None = None,
    fetch_fn: Callable[[str, float], Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Opt-in cold-path sync of public model pricing into `model_prices.json`.

    Atomically preserves previous valid cache on any error or offline mode.
    """
    norm_src = str(source or "openrouter").strip().lower()
    if norm_src not in ("openrouter", "models.dev", "all"):
        raise ValueError(f"Unsupported catalog sync source {source!r}; expected openrouter|models.dev|all.")

    path = resolve_price_cache_path(state_dir)
    if _is_offline():
        return {
            "ok": False,
            "reason": "offline",
            "message": "OFFLOAD_OFFLINE=1 is set; skipped remote price catalog sync.",
            "path": str(path),
            "cache_status": get_price_cache_status(state_dir=state_dir, now=now),
        }

    now_ts = time.time() if now is None else float(now)
    synced_at = _utc_iso(now_ts)
    fetcher = fetch_fn if fetch_fn is not None else _default_fetch_json

    merged_models: dict[str, dict[str, Any]] = {}
    used_sources: list[str] = []
    errors: list[str] = []

    targets: list[tuple[str, str, Callable[..., dict[str, dict[str, Any]]]]] = []
    if norm_src in ("openrouter", "all"):
        targets.append(("openrouter", OPENROUTER_MODELS_URL, distill_openrouter_payload))
    if norm_src in ("models.dev", "all"):
        targets.append(("models.dev", MODELS_DEV_URL, distill_models_dev_payload))

    for src_name, url, distiller in targets:
        try:
            _validate_https_url(url)
            raw_payload = fetcher(url, float(timeout))
            distilled = distiller(raw_payload, synced_at=synced_at)
            if distilled:
                for k, v in distilled.items():
                    if k not in merged_models:
                        merged_models[k] = v
                used_sources.append(src_name)
            else:
                errors.append(f"{src_name}: empty_or_invalid_payload")
        except Exception as exc:
            errors.append(f"{src_name}: {exc}")

    if not merged_models:
        return {
            "ok": False,
            "reason": "sync_failed",
            "errors": errors,
            "path": str(path),
            "cache_status": get_price_cache_status(state_dir=state_dir, now=now_ts),
        }

    if errors and load_price_cache(state_dir) is not None:
        # Preserve existing valid cache on partial multi-source failure (e.g. --source all).
        return {
            "ok": False,
            "reason": "partial_sync_preserved_cache",
            "errors": errors,
            "sources": used_sources,
            "path": str(path),
            "cache_status": get_price_cache_status(state_dir=state_dir, now=now_ts),
        }

    cache_doc = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "synced_at": synced_at,
        "synced_ts": round(now_ts, 3),
        "sources": used_sources,
        "models": merged_models,
    }
    _atomic_write_cache(path, cache_doc)
    return {
        "ok": True,
        "sources": used_sources,
        "model_count": len(merged_models),
        "synced_at": synced_at,
        "errors": errors,
        "path": str(path),
        "cache_status": get_price_cache_status(state_dir=state_dir, now=now_ts),
    }
