#!/usr/bin/env python3
"""Local empirical routing-score engine (Decayed Beta Posterior, #131).

Strict leaf module (`LEAF_MODULES` allowlist: `platform_io`, `catalog`).
- Never imports `runner`, `offload`, `jobs`, `council`, `mcp_server`, or `ui`.
- Never mutates `config.json`.
- Pure reads (never writes decay to disk on read).
- Zero network I/O.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import time
from datetime import datetime, timezone
from typing import Any

import catalog
import platform_io

SCHEMA_VERSION = 1
MAX_ENTRIES = 500
HALF_LIFE_DAYS = 14.0
PRIOR_N = 4.0
TRUSTED_MIN_SCORE = 80.0
DEGRADED_MAX_SCORE = 50.0
CONFIDENCE_MIN_N_EFF = 5.0
MAX_RUN_DELTA_BETA = 2.5

RECENT_EXEC_MAX = 20
RECENT_EXEC_TTL_SEC = 1800.0
REWORK_WINDOW_SEC = 900.0
REWORK_MIN_LINES = 20
REWORK_MIN_EDITS = 2

DEFAULT_OUTAGE_COOLDOWN_SEC = 60.0
DEFAULT_RATE_LIMIT_COOLDOWN_SEC = 30.0
MAX_OUTAGE_COOLDOWN_SEC = 600.0
DRIFT_SHARE_THRESHOLD = 0.30
REVIEW_EVIDENCED_DELTA_ALPHA = 0.35
_REVIEW_UNTRUSTED_MAX_RATIO = 0.7985
PENDING_REWORK_MAX = 200
EWMA_GAMMA = 0.25
_RETRY_AFTER_RE = re.compile(r"retry[-_\s]?after\s*[:=]\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_HEADLESS_MCP_PERM_RE = re.compile(r"permission\s+required\s*:\s*([A-Za-z0-9_.:/-]+)", re.IGNORECASE)

REVIEW_SCENES: frozenset[str] = frozenset({"review-diff", "check-plan"})
CAPABILITY_BANDS: tuple[str, ...] = ("fast", "read", "exec", "strong_review")
_BAND_RANK: dict[str, int] = {"fast": 1, "read": 2, "exec": 3, "strong_review": 4}
_SCENE_MIN_BAND: dict[str, str] = {
    "fast": "fast",
    "research": "read",
    "fact-check": "read",
    "check-plan": "read",
    "review-diff": "read",
    "exec": "exec",
    "independent-plan": "read",
}

_CONTEXT_OVERFLOW_PATTERNS: tuple[str, ...] = (
    "context_length_exceeded",
    "maximum context length",
    "context window",
    "too many tokens",
    "prompt is too long",
    "input length exceeds",
)
_AUTH_CONFIG_PATTERNS: tuple[str, ...] = (
    "http 401",
    "status 401",
    "error 401",
    "unauthorized",
    "invalid api key",
    "invalid_api_key",
    "authentication failed",
    "http 403",
    "status 403",
    "forbidden",
    "model not found",
    "does not exist",
)
_OUTAGE_NEEDLES: tuple[tuple[str, str], ...] = (
    ("rate_limit", "http_429"),
    ("rate limit", "http_429"),
    ("too many requests", "http_429"),
    ("http 429", "http_429"),
    ("status 429", "http_429"),
    ("error 429", "http_429"),
    ("error code: 429", "http_429"),
    ("429 too many", "http_429"),
    ("429 rate", "http_429"),
    ("service unavailable", "http_5xx"),
    ("bad gateway", "http_5xx"),
    ("upstream unavailable", "http_5xx"),
    ("overloaded", "http_5xx"),
    ("server_error", "http_5xx"),
    ("error code: 504", "http_5xx"),
    ("error code: 503", "http_5xx"),
    ("error code: 502", "http_5xx"),
    ("error code: 500", "http_5xx"),
    ("http 504", "http_5xx"),
    ("http 503", "http_5xx"),
    ("http 502", "http_5xx"),
    ("http 500", "http_5xx"),
    ("status 504", "http_5xx"),
    ("status 503", "http_5xx"),
    ("status 502", "http_5xx"),
    ("status 500", "http_5xx"),
    ("500 internal", "http_5xx"),
    ("insufficient_quota", "quota_exhausted"),
    ("exceeded your current quota", "quota_exhausted"),
    ("quota_exceeded", "quota_exhausted"),
    ("quota exceeded", "quota_exhausted"),
    ("quota_exhausted", "quota_exhausted"),
    ("resource_exhausted", "quota_exhausted"),
    ("resource exhausted", "quota_exhausted"),
    ("credit balance", "quota_exhausted"),
    ("billing error", "quota_exhausted"),
    ("billing_hard_limit", "quota_exhausted"),
    ("capacity exceeded", "quota_exhausted"),
    ("econnrefused", "provider_unavailable"),
    ("connection refused", "provider_unavailable"),
    ("not found on path", "cli_missing"),
    ("command not found", "cli_missing"),
    ("no such file or directory", "cli_missing"),
    ("cli not found", "cli_missing"),
    ("not installed", "cli_missing"),
    ("is not available", "cli_missing"),
)


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            s = raw.strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            return datetime.fromisoformat(s).timestamp()
        except ValueError:
            pass
    return 0.0


def resolve_state_dir(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    fn = getattr(platform_io, "resolve_state_dir", None)
    if callable(fn):
        return fn(state_dir)
    if state_dir is not None:
        return pathlib.Path(state_dir).expanduser()
    env_sd = os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip()
    if env_sd:
        return pathlib.Path(env_sd).expanduser()
    env_root = os.environ.get("AGENT_OFFLOAD_STATE_ROOT", "").strip()
    if env_root:
        return pathlib.Path(env_root).expanduser() / "state"
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = pathlib.Path(xdg).expanduser() if xdg else (pathlib.Path.home() / ".local" / "state")
    return base / "agent-offload" / "state"


def scores_path(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return resolve_state_dir(state_dir) / "routing_scores.json"


def events_path(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return resolve_state_dir(state_dir) / "routing_events.jsonl"


def encode_plugin_target_id(plugin_id: str) -> str:
    """Bijectively encode slash-delimited plugin IDs using ``~`` (Spec 01 §1.1 & §6)."""
    raw = str(plugin_id or "").strip().lower()
    if raw.startswith("plugin:"):
        raw = raw[len("plugin:"):].strip()
    return raw.replace("/", "~")


def decode_plugin_target_key(target_key: str) -> tuple[str, str] | None:
    """Decode ``plugin:<encoded_id>/<target>`` -> ``(plugin_id, target)``, or ``None`` if not a plugin key."""
    raw = str(target_key or "").strip().lower()
    if not raw.startswith("plugin:"):
        return None
    rest = raw[len("plugin:"):]
    if "/" not in rest:
        return None
    enc_id, target = rest.split("/", 1)
    if not enc_id:
        return None
    return enc_id.replace("~", "/"), (target or "default")


def make_target_key(
    backend: str,
    model: str,
    *,
    group_id: str | None = None,
    plugin_id: str | None = None,
    peer_id: str | None = None,
) -> str:
    b = (backend or "unknown").strip().lower() or "unknown"
    if peer_id and str(peer_id).strip():
        pid = re.sub(r"[^a-z0-9_-]", "_", str(peer_id).strip().lower())[:32] or "peer"
        mslug = re.sub(r"[^a-z0-9._-]", "_", (model or "default").strip().lower())[:48] or "default"
        return f"peer:{pid}/{mslug}"
    if b.startswith("peer:"):
        pid = re.sub(r"[^a-z0-9_-]", "_", b[5:].strip().lower())[:32] or "peer"
        mslug = re.sub(r"[^a-z0-9._-]", "_", (model or "default").strip().lower())[:48] or "default"
        return f"peer:{pid}/{mslug}"
    if plugin_id and str(plugin_id).strip():
        enc = encode_plugin_target_id(str(plugin_id))
        tgt = re.sub(r"[^a-zA-Z0-9._-]", "_", (model or "default").strip().lower())[:64] or "default"
        return f"plugin:{enc}/{tgt}"
    if b.startswith("plugin:"):
        enc = encode_plugin_target_id(b)
        tgt = re.sub(r"[^a-zA-Z0-9._-]", "_", (model or "default").strip().lower())[:64] or "default"
        return f"plugin:{enc}/{tgt}"
    if group_id and str(group_id).strip():
        gid = re.sub(r"[^a-zA-Z0-9._-]", "_", str(group_id).strip())[:64]
        return f"group:{b}/{gid}"
    # Lossless empirical target identity (#296): derive exact normalized version/variant slug
    # via `catalog.parse_model_ref()` instead of fuzzy pricing-family prefix matching
    # (`catalog.lookup_model()["canonical"]`), preventing collisions like `kimi-k2.7-code` -> `kimi-k2`.
    ref = catalog.parse_model_ref(model or "")
    slug = (ref.canonical_base or "").strip().lower()
    if not slug:
        slug = (model or "default").strip().lower().split(":", 1)[0].strip()
    slug = re.sub(r"[^a-z0-9._-]", "_", slug)[:64] or "default"
    return f"ext:{b}/{slug}"


def make_bucket(scene: str, *, gray: bool = False) -> str:
    sc = (scene or "research").strip().lower() or "research"
    return f"{sc}@gray" if gray else sc


def entry_key(target_key: str, bucket: str) -> str:
    return f"{target_key}::{bucket}"


def scene_min_band(scene: str) -> str:
    base = (scene or "research").strip().lower().split("@", 1)[0]
    return _SCENE_MIN_BAND.get(base, "read")


def band_satisfies_scene(capability_band: str | None, scene: str) -> bool:
    band = (capability_band or "read").strip().lower()
    req = scene_min_band(scene)
    return _BAND_RANK.get(band, 2) >= _BAND_RANK.get(req, 2)


def prior_for_band(capability_band: str | None, scene: str) -> tuple[float, float]:
    """Return ``(prior_alpha, prior_beta)`` with ``PRIOR_N = 4.0``."""
    p0 = 0.72 if band_satisfies_scene(capability_band, scene) else 0.55
    return round(PRIOR_N * p0, 4), round(PRIOR_N * (1.0 - p0), 4)


def compute_decayed_posterior(
    alpha: float,
    beta: float,
    prior_alpha: float,
    prior_beta: float,
    *,
    last_event_ts: float,
    now: float | None = None,
    half_life_days: float = HALF_LIFE_DAYS,
) -> dict[str, Any]:
    """Pure in-memory Decayed Beta Posterior calculation (clock-skew safe)."""
    now_ts = time.time() if now is None else float(now)
    elapsed_days = max(0.0, (now_ts - float(last_event_ts or 0.0)) / 86400.0) if last_event_ts else 0.0
    decay = 0.5 ** (elapsed_days / max(0.1, float(half_life_days)))
    alpha_d = prior_alpha + (float(alpha) - prior_alpha) * decay
    beta_d = prior_beta + (float(beta) - prior_beta) * decay
    alpha_d = max(0.01, alpha_d)
    beta_d = max(0.01, beta_d)
    total = alpha_d + beta_d
    prior_n = prior_alpha + prior_beta
    n_eff = max(0.0, total - prior_n)
    score = 100.0 * alpha_d / total
    if n_eff >= CONFIDENCE_MIN_N_EFF and score >= TRUSTED_MIN_SCORE:
        band = "trusted"
    elif n_eff >= CONFIDENCE_MIN_N_EFF and score < DEGRADED_MAX_SCORE:
        band = "degraded"
    else:
        band = "standard"
    return {
        "alpha": round(alpha_d, 4),
        "beta": round(beta_d, 4),
        "score": round(score, 2),
        "n_eff": round(n_eff, 3),
        "band": band,
    }


def classify_signal(evt: dict[str, Any]) -> tuple[str, str]:
    """Classify an audit/run event into ``(category, reason)``.

    Categories: ``"availability" | "config" | "capability" | "neutral"``.
    """
    if not isinstance(evt, dict):
        return "neutral", "invalid_event"
    if str(evt.get("execution_mode") or "").strip().lower() == "host_native":
        return "neutral", "host_native_excluded"

    outcome = str(evt.get("outcome") or "").strip().lower()
    err_text = str(evt.get("error") or evt.get("message") or "").lower()
    guard_reason = str(evt.get("guardrail_reason") or "").strip().lower()

    # 0. Runtime flagship leak ALWAYS takes highest priority (must trip persistent leak breaker).
    if evt.get("flagship_leak_detected") or guard_reason == "flagship_leak_detected":
        return "capability", "flagship_leak"

    # 1. Config/auth/headless-MCP/pre-exec breaker -> config (never pollutes capability OR outages_7d).
    turns_chk = int(evt.get("turns") or 0)
    tok_chk = evt.get("worker_tokens")
    out_tok_chk = int(tok_chk.get("output") or 0) if isinstance(tok_chk, dict) else int(evt.get("output_tokens") or 0)
    mcp_m = _HEADLESS_MCP_PERM_RE.search(err_text) if (turns_chk <= 2 and out_tok_chk < 1000) else None
    mcp_tool_ok = bool(mcp_m and any(s in mcp_m.group(1) for s in ("__", "/", ".", "mcp")))
    if (
        evt.get("headless_mcp_blocked")
        or guard_reason == "headless_mcp_permission_blocked"
        or "headless_mcp_permission_blocked" in err_text
        or mcp_tool_ok
    ):
        return "config", "headless_mcp_permission_blocked"
    if evt.get("config_error") or outcome == "config_error" or guard_reason == "config_error":
        return "config", "config_error"
    if evt.get("circuit_breaker_tripped") or outcome == "circuit_breaker_tripped":
        return "config", "circuit_breaker_tripped"
    if any(p in err_text for p in _AUTH_CONFIG_PATTERNS):
        return "config", "auth_or_config"

    # 2. Honest escalation, prompt-sizing overflow, max_rounds, user cancel -> neutral.
    if any(p in err_text for p in _CONTEXT_OVERFLOW_PATTERNS):
        return "neutral", "context_length_overflow"
    if evt.get("needs_brain_decision") or outcome == "escalated":
        return "neutral", "escalated"
    if outcome in ("max_rounds_exceeded", "stopped", "cancelled", "interrupted"):
        return "neutral", outcome

    # 3. Runtime flagship leak or integrity/stall violations -> capability.
    if evt.get("flagship_leak_detected") or guard_reason == "flagship_leak_detected":
        return "capability", "flagship_leak"
    if evt.get("read_only_violation") or outcome == "read_only_violation":
        return "capability", "read_only_violation"
    if evt.get("stall_detected") or outcome == "stall_detected":
        return "capability", "stall_detected"

    # 4. External availability outages.
    for needle, label in _OUTAGE_NEEDLES:
        if needle in err_text:
            return "availability", label

    turns = int(evt.get("turns") or 0)
    tok_raw = evt.get("worker_tokens")
    if isinstance(tok_raw, dict):
        total_tok = int(tok_raw.get("total") or 0)
    else:
        total_tok = int(evt.get("input_tokens") or 0) + int(evt.get("output_tokens") or 0)

    if evt.get("timed_out") or outcome in ("timeout", "partial_timeout"):
        if turns == 0 and total_tok == 0:
            return "availability", "zero_progress_hang"
        if evt.get("partial") or outcome == "partial_timeout":
            return "capability", "partial_timeout"
        return "capability", "unproductive_timeout"

    if not evt.get("ok", outcome == "ok") and outcome not in ("ok", "partial"):
        if turns == 0 and total_tok == 0:
            return "availability", "cli_crash"
        return "capability", "execution_failure"

    if evt.get("unverified_paths") or evt.get("proxy_masking_notes") or evt.get("unparseable_verdict"):
        return "capability", "integrity_defect"
    if evt.get("low_roi"):
        return "capability", "low_roi"
    return "capability", "ok"


def _empty_store(now_ts: float) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _utc_iso(now_ts),
        "entries": {},
        "availability": {},
        "recent_exec_files": [],
        "applied_reworks": [],
        "applied_feedback": [],
        "pending_rework_events": [],
        "model_shares": {},
    }


def _quarantine_corrupt(path: pathlib.Path, now_ts: float) -> None:
    try:
        if not path.is_file():
            return
        stamp = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dst = path.with_name(f"{path.name}.corrupt-{stamp}")
        platform_io.atomic_replace(path, dst)
        if not platform_io.is_windows():
            try:
                os.chmod(dst, 0o600)
            except OSError:
                pass
    except OSError:
        pass


def _load_store_raw(path: pathlib.Path, *, now_ts: float, for_write: bool) -> tuple[dict[str, Any], bool]:
    """Return ``(store_dict, read_only_forward_compat)``."""
    if not path.is_file():
        return _empty_store(now_ts), False
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("root is not dict")
    except Exception:
        if for_write:
            _quarantine_corrupt(path, now_ts)
        return _empty_store(now_ts), False

    ver = int(raw.get("schema_version") or 1)
    if ver > SCHEMA_VERSION:
        # Forward-compat invariant: newer schema -> strict read-only neutral mode.
        return _empty_store(now_ts), True

    store = _empty_store(now_ts)
    for k in ("entries", "availability", "model_shares"):
        if isinstance(raw.get(k), dict):
            store[k] = raw[k]
    for k in ("recent_exec_files", "applied_reworks", "applied_feedback", "pending_rework_events"):
        if isinstance(raw.get(k), list):
            store[k] = raw[k]
    store["updated_at"] = str(raw.get("updated_at") or _utc_iso(now_ts))
    return store, False


def _save_store(path: pathlib.Path, store: dict[str, Any], now_ts: float) -> None:
    # Enforce LRU cap on entries (max MAX_ENTRIES).
    entries = store.get("entries")
    if isinstance(entries, dict) and len(entries) > MAX_ENTRIES:
        ordered = sorted(
            entries.items(),
            key=lambda kv: _parse_ts((kv[1] or {}).get("last_event_at")),
            reverse=True,
        )[:MAX_ENTRIES]
        store["entries"] = dict(ordered)
    store["schema_version"] = SCHEMA_VERSION
    store["updated_at"] = _utc_iso(now_ts)
    platform_io.ensure_private_dir(path.parent)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    if not platform_io.is_windows():
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, path)
    if not platform_io.is_windows():
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _local_learning_enabled(user_config: dict[str, Any] | None) -> bool:
    if not isinstance(user_config, dict):
        return True
    tel = user_config.get("telemetry")
    if isinstance(tel, dict) and "local_learning" in tel:
        return bool(tel["local_learning"])
    return True


def _get_or_init_entry(
    store: dict[str, Any],
    target_key: str,
    bucket: str,
    *,
    capability_band: str | None = None,
    now_ts: float,
) -> dict[str, Any]:
    ek = entry_key(target_key, bucket)
    entries = store.setdefault("entries", {})
    rec = entries.get(ek)
    if isinstance(rec, dict) and "alpha" in rec and "beta" in rec:
        return rec
    pa, pb = prior_for_band(capability_band, bucket)
    rec = {
        "target_key": target_key,
        "bucket": bucket,
        "prior_alpha": pa,
        "prior_beta": pb,
        "alpha": pa,
        "beta": pb,
        "runs_total": 0,
        "reworks": 0,
        "stalls": 0,
        "last_delta": 0.0,
        "last_event_at": _utc_iso(now_ts),
    }
    entries[ek] = rec
    return rec


def _normalize_leak_backend(raw: str) -> str:
    """Normalize backend names (including ``plugin:<id>``) consistently for sibling leak matching."""
    val = str(raw or "").strip().lower()
    if val.startswith("plugin:"):
        return f"plugin:{encode_plugin_target_id(val)}"
    return val


def _target_key_backend(target_key: str) -> str:
    raw = str(target_key or "").strip().lower()
    if raw.startswith("plugin:"):
        rest = raw[len("plugin:"):]
        if "/" in rest:
            return f"plugin:{rest.split('/', 1)[0].strip()}"
        return ""
    if ":" in raw:
        rest = raw.split(":", 1)[1]
        if "/" in rest:
            return rest.split("/", 1)[0].strip()
    return ""


def _parse_retry_after_sec(evt: dict[str, Any]) -> float | None:
    raw_ra = evt.get("retry_after")
    if isinstance(raw_ra, (int, float)) and raw_ra > 0:
        return float(raw_ra)
    if isinstance(raw_ra, str) and raw_ra.strip():
        try:
            v = float(raw_ra.strip())
            if v > 0:
                return v
        except ValueError:
            pass
    err_text = str(evt.get("error") or "")
    m = _RETRY_AFTER_RE.search(err_text)
    if m:
        try:
            v = float(m.group(1))
            if v > 0:
                return v
        except ValueError:
            pass
    return None


def record_run_outcome(
    evt: dict[str, Any],
    *,
    target_key: str,
    scene: str,
    gray: bool = False,
    capability_band: str | None = None,
    resolved_model: str | None = None,
    resolved_model_observable: bool | None = None,
    demoted_primary_key: str | None = None,
    is_canary_run: bool = False,
    base_url: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Fold one completed run outcome into ``routing_scores.json``."""
    if not _local_learning_enabled(user_config):
        return None
    now_ts = time.time() if now is None else float(now)
    cat, reason = classify_signal(evt)
    if cat in ("config", "neutral"):
        return {"category": cat, "reason": reason, "updated": False}

    path = scores_path(state_dir)
    lock_path = path.with_suffix(".lock")
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(lock_path):
        store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=True)
        if ro_forward:
            return {"category": cat, "reason": "forward_compat_readonly", "updated": False}

        bucket = make_bucket(scene, gray=gray)
        base_scene = (scene or "research").strip().lower().split("@", 1)[0]

        def _update_canary_bookkeeping() -> None:
            entries = store.get("entries") or {}
            if demoted_primary_key and demoted_primary_key != target_key:
                dem_rec = entries.get(entry_key(demoted_primary_key, bucket))
                if isinstance(dem_rec, dict):
                    dem_rec["demoted_skips"] = int(dem_rec.get("demoted_skips") or 0) + 1
                    if float(dem_rec.get("demoted_since_ts") or 0.0) <= 0.0:
                        dem_rec["demoted_since_ts"] = now_ts
            if is_canary_run:
                c_rec = entries.get(entry_key(target_key, bucket))
                if isinstance(c_rec, dict):
                    c_rec["demoted_skips"] = 0
                    c_rec["demoted_since_ts"] = now_ts

        # Availability path: update outages & bounded exponential cooldown ONLY (zero capability change).
        if cat == "availability":
            avail = store.setdefault("availability", {})
            arec = avail.get(target_key)
            if not isinstance(arec, dict):
                arec = {"outages": [], "cooldown_until": 0.0, "last_outage_at": ""}
            cutoff_7d = now_ts - 7.0 * 86400.0
            outages = [float(t) for t in arec.get("outages", []) if isinstance(t, (int, float)) and float(t) >= cutoff_7d]
            outages.append(now_ts)
            arec["outages"] = outages[-50:]
            arec["outages_7d"] = len(outages)
            arec["last_outage_at"] = _utc_iso(now_ts)
            arec["last_reason"] = reason
            consec = int(arec.get("consecutive_outages") or 0) + 1
            arec["consecutive_outages"] = consec
            fb_cfg = (user_config or {}).get("fallback") if isinstance(user_config, dict) else {}
            if not isinstance(fb_cfg, dict):
                fb_cfg = {}
            base_cd = (
                float(fb_cfg.get("rate_limit_cooldown_sec", DEFAULT_RATE_LIMIT_COOLDOWN_SEC))
                if reason == "http_429"
                else float(fb_cfg.get("outage_cooldown_sec", DEFAULT_OUTAGE_COOLDOWN_SEC))
            )
            exp_cd = min(MAX_OUTAGE_COOLDOWN_SEC, max(0.0, base_cd) * (2 ** (consec - 1)))
            retry_after = _parse_retry_after_sec(evt)
            cd_sec = min(MAX_OUTAGE_COOLDOWN_SEC, max(exp_cd, retry_after)) if retry_after is not None else exp_cd
            arec["cooldown_until"] = max(float(arec.get("cooldown_until") or 0.0), now_ts + max(0.0, cd_sec))
            avail[target_key] = arec
            # Do NOT reset canary probation counters on an external outage (429/5xx):
            # the canary never ran a capability evaluation, so skipping reset avoids
            # pushing it back into a full 10-skip / 7-day demotion window.
            _save_store(path, store, now_ts)
            return {
                "category": "availability",
                "reason": reason,
                "updated": True,
                "cooldown_until": arec["cooldown_until"],
                "consecutive_outages": consec,
            }

        # Capability path: decayed Beta posterior update.
        rec = _get_or_init_entry(store, target_key, bucket, capability_band=capability_band, now_ts=now_ts)
        pa = float(rec["prior_alpha"])
        pb = float(rec["prior_beta"])
        prev = compute_decayed_posterior(
            float(rec["alpha"]),
            float(rec["beta"]),
            pa,
            pb,
            last_event_ts=_parse_ts(rec.get("last_event_at")),
            now=now_ts,
        )
        old_score = prev["score"]
        d_alpha = 0.0
        d_beta = 0.0

        if base_scene in REVIEW_SCENES:
            # Evidence-graded review scoring (§5.1): bare ok gets Δα=0; evidenced clean review adds +0.35 clamped <= 79.9
            # unless `review_trusted_unlocked` was unlocked via feedback --up or verified Round-2 catch.
            if reason == "flagship_leak":
                d_beta = 2.5
            elif reason in ("stall_detected", "unproductive_timeout"):
                d_beta = 2.0
                rec["stalls"] = int(rec.get("stalls") or 0) + 1
            elif reason in ("read_only_violation", "integrity_defect"):
                d_beta = 1.5
            elif reason == "partial_timeout":
                d_beta = 0.75
            elif reason == "execution_failure":
                d_beta = 1.5
            elif reason == "ok":
                if evt.get("review_round2_catch"):
                    rec["review_trusted_unlocked"] = True
                verified_cites = int(evt.get("verified_citations") or 0)
                structured = bool(evt.get("structured_review", True))
                if base_scene == "check-plan" and not structured and verified_cites >= 1:
                    structured = True
                if (
                    verified_cites >= 1
                    and structured
                    and not evt.get("unverified_paths")
                    and not evt.get("unparseable_verdict")
                    and not evt.get("proxy_masking_notes")
                ):
                    d_alpha = REVIEW_EVIDENCED_DELTA_ALPHA
        else:
            if reason == "ok":
                d_alpha = 1.0
            elif reason == "low_roi":
                d_alpha = 0.25
                d_beta = 0.75
            elif reason == "partial_timeout":
                d_beta = 0.75
            elif reason in ("read_only_violation", "integrity_defect"):
                d_beta = 1.5
            elif reason in ("stall_detected", "unproductive_timeout"):
                d_beta = 2.0
                rec["stalls"] = int(rec.get("stalls") or 0) + 1
            elif reason == "flagship_leak":
                d_beta = 2.5
            else:
                d_beta = 1.5

        d_beta = min(MAX_RUN_DELTA_BETA, d_beta)
        new_alpha = prev["alpha"] + d_alpha
        new_beta = prev["beta"] + d_beta
        if base_scene in REVIEW_SCENES and d_alpha > 0.0 and not rec.get("review_trusted_unlocked"):
            max_alpha = (_REVIEW_UNTRUSTED_MAX_RATIO / (1.0 - _REVIEW_UNTRUSTED_MAX_RATIO)) * new_beta
            if new_alpha > max_alpha:
                new_alpha = max(prev["alpha"], max_alpha)
        after = compute_decayed_posterior(
            new_alpha, new_beta, pa, pb, last_event_ts=now_ts, now=now_ts
        )
        rec["alpha"] = round(new_alpha, 4)
        rec["beta"] = round(new_beta, 4)
        rec["runs_total"] = int(rec.get("runs_total") or 0) + 1
        rec["last_delta"] = round(after["score"] - old_score, 2)
        rec["last_event_at"] = _utc_iso(now_ts)

        # Cold-path EWMA diagnostics (§5.2, γ = 0.25, strictly additive on schema_version=1).
        def _ewma_upd(cur: Any, val: float) -> float:
            if isinstance(cur, (int, float)) and not isinstance(cur, bool):
                return round((1.0 - EWMA_GAMMA) * float(cur) + EWMA_GAMMA * float(val), 4)
            return round(float(val), 4)

        dur_ms = int(evt.get("duration_ms") or 0)
        if dur_ms > 0:
            rec["ewma_duration_ms"] = _ewma_upd(rec.get("ewma_duration_ms"), float(dur_ms))
        cost_status = str(evt.get("cost_status") or "").strip().lower()
        raw_wc = evt.get("worker_cost_usd")
        if cost_status == "unpriced" or (raw_wc is None and "worker_cost_usd" in evt):
            rec["unpriced_runs"] = int(rec.get("unpriced_runs") or 0) + 1
        elif isinstance(raw_wc, (int, float)) and not isinstance(raw_wc, bool):
            rec["ewma_cost_usd"] = round(_ewma_upd(rec.get("ewma_cost_usd"), float(raw_wc)), 6)
        wtok = evt.get("worker_tokens") if isinstance(evt.get("worker_tokens"), dict) else {}
        t_in = int(wtok.get("input") or evt.get("input_tokens") or 0)
        t_cr = int(wtok.get("cache_read") or evt.get("cache_read_tokens") or 0)
        t_cw = int(wtok.get("cache_write") or evt.get("cache_write_tokens") or 0)
        denom_cache = t_in + t_cr + t_cw
        if denom_cache > 0:
            hit_pct = 100.0 * t_cr / denom_cache
            rec["ewma_cache_hit_pct"] = round(_ewma_upd(rec.get("ewma_cache_hit_pct"), hit_pct), 2)
        scene_to_sec = float(evt.get("scene_timeout_sec") or 0.0)
        if scene_to_sec > 0.0 or evt.get("timed_out"):
            near_flag = 1.0 if (evt.get("timed_out") or (scene_to_sec > 0.0 and dur_ms >= 0.8 * scene_to_sec * 1000.0)) else 0.0
            rec["near_timeout_rate"] = round(_ewma_upd(rec.get("near_timeout_rate"), near_flag), 4)

        # Reset consecutive outage streak on first healthy `ok`.
        if reason == "ok":
            arec_ok = (store.get("availability") or {}).get(target_key)
            if isinstance(arec_ok, dict) and arec_ok.get("consecutive_outages"):
                arec_ok["consecutive_outages"] = 0

        # Persistent flagship-leak circuit breaker (§4.3).
        if reason == "flagship_leak":
            avail = store.setdefault("availability", {})
            arec_leak = avail.get(target_key)
            if not isinstance(arec_leak, dict):
                arec_leak = {"outages": [], "cooldown_until": 0.0, "last_outage_at": ""}
            arec_leak["flagship_leak_blocked"] = True
            arec_leak["flagship_leak_model"] = str(resolved_model or evt.get("resolved_model") or "")
            arec_leak["flagship_leak_backend"] = _target_key_backend(target_key)
            norm_url = str(base_url or evt.get("base_url") or "").strip().rstrip("/").lower()
            if norm_url:
                arec_leak["flagship_leak_base_url"] = norm_url
            arec_leak["flagship_leak_at"] = _utc_iso(now_ts)
            avail[target_key] = arec_leak

        _update_canary_bookkeeping()

        drift_detected = False
        obs_flag = resolved_model_observable
        if obs_flag is None and evt.get("resolved_model_observable") is not None:
            obs_flag = bool(evt.get("resolved_model_observable"))
        if obs_flag is not None:
            rec["resolved_model_observable"] = bool(obs_flag)
        if resolved_model and str(resolved_model).strip():
            rm = str(resolved_model).strip().lower()
            rec["last_resolved_model"] = rm
            drift_detected = _update_model_share_drift(store, target_key, rm, now_ts)

        _save_store(path, store, now_ts)
        return {
            "category": "capability",
            "reason": reason,
            "updated": True,
            "score": after["score"],
            "score_delta": rec["last_delta"],
            "n_eff": after["n_eff"],
            "band": after["band"],
            "model_drift_detected": drift_detected,
        }


def _update_model_share_drift(
    store: dict[str, Any], target_key: str, resolved_model: str, now_ts: float
) -> bool:
    """Track decayed upstream model shares for route groups; flag drift only when a new model > 30%."""
    if not target_key.startswith("group:"):
        return False
    shares_root = store.setdefault("model_shares", {})
    grec = shares_root.get(target_key)
    if not isinstance(grec, dict):
        grec = {"known_models": [], "weights": {}, "last_ts": now_ts}
    elapsed_days = max(0.0, (now_ts - float(grec.get("last_ts") or now_ts)) / 86400.0)
    decay = 0.5 ** (elapsed_days / HALF_LIFE_DAYS)
    weights: dict[str, float] = {}
    for m, w in (grec.get("weights") or {}).items():
        dw = float(w) * decay
        if dw >= 0.01:
            weights[str(m)] = dw
    known = list(grec.get("known_models") or [])
    is_new = bool(known) and resolved_model not in known
    weights[resolved_model] = weights.get(resolved_model, 0.0) + 1.0
    total = sum(weights.values()) or 1.0
    share = weights[resolved_model] / total
    drift = False
    if not known:
        known.append(resolved_model)
    elif is_new and share >= DRIFT_SHARE_THRESHOLD:
        drift = True
        known.append(resolved_model)
        grec["drift_alert"] = {
            "model": resolved_model,
            "share": round(share, 2),
            "detected_at": _utc_iso(now_ts),
        }
    grec["known_models"] = known[-20:]
    grec["weights"] = {k: round(v, 4) for k, v in weights.items()}
    grec["last_ts"] = now_ts
    grec["drift_detected"] = drift
    shares_root[target_key] = grec
    return drift


def get_score(
    target_key: str,
    scene: str,
    *,
    gray: bool = False,
    capability_band: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Pure read of current decayed posterior (NEVER writes to disk)."""
    now_ts = time.time() if now is None else float(now)
    bucket = make_bucket(scene, gray=gray)
    pa, pb = prior_for_band(capability_band, bucket)
    neutral = compute_decayed_posterior(pa, pb, pa, pb, last_event_ts=now_ts, now=now_ts)
    neutral.update(
        {
            "target_key": target_key,
            "bucket": bucket,
            "runs_total": 0,
            "last_delta": 0.0,
            "demoted_skips": 0,
            "demoted_since_ts": 0.0,
            "cold_start": True,
        }
    )
    if not _local_learning_enabled(user_config):
        return neutral
    path = scores_path(state_dir)
    store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=False)
    if ro_forward:
        return neutral
    rec = (store.get("entries") or {}).get(entry_key(target_key, bucket))
    if not isinstance(rec, dict) or "alpha" not in rec or "beta" not in rec:
        return neutral
    post = compute_decayed_posterior(
        float(rec["alpha"]),
        float(rec["beta"]),
        float(rec.get("prior_alpha", pa)),
        float(rec.get("prior_beta", pb)),
        last_event_ts=_parse_ts(rec.get("last_event_at")),
        now=now_ts,
    )
    post.update(
        {
            "target_key": target_key,
            "bucket": bucket,
            "runs_total": int(rec.get("runs_total") or 0),
            "reworks": int(rec.get("reworks") or 0),
            "stalls": int(rec.get("stalls") or 0),
            "last_delta": float(rec.get("last_delta") or 0.0),
            "demoted_skips": int(rec.get("demoted_skips") or 0),
            "demoted_since_ts": float(rec.get("demoted_since_ts") or 0.0),
            "review_trusted_unlocked": bool(rec.get("review_trusted_unlocked", False)),
            "ewma_duration_ms": rec.get("ewma_duration_ms"),
            "ewma_cost_usd": rec.get("ewma_cost_usd"),
            "ewma_cache_hit_pct": rec.get("ewma_cache_hit_pct"),
            "near_timeout_rate": rec.get("near_timeout_rate"),
            "unpriced_runs": int(rec.get("unpriced_runs") or 0),
            "drift_alert": ((store.get("model_shares") or {}).get(target_key) or {}).get("drift_alert"),
            "cold_start": False,
        }
    )
    return post


def list_flagship_leak_breakers(
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Pure read returning all active persistent flagship-leak breakers."""
    now_ts = time.time() if now is None else float(now)
    store, ro_forward = _load_store_raw(scores_path(state_dir), now_ts=now_ts, for_write=False)
    if ro_forward:
        return []
    out: list[dict[str, Any]] = []
    for tk, arec in sorted((store.get("availability") or {}).items()):
        if isinstance(arec, dict) and arec.get("flagship_leak_blocked"):
            out.append(
                {
                    "target_key": str(tk),
                    "model": str(arec.get("flagship_leak_model") or ""),
                    "base_url": str(arec.get("flagship_leak_base_url") or ""),
                    "detected_at": str(arec.get("flagship_leak_at") or ""),
                }
            )
    return out


def is_flagship_leak_blocked(
    target_key: str,
    *,
    backend: str = "",
    base_url: str = "",
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> tuple[bool, str]:
    """Pure read returning ``(blocked, reason)`` for persistent flagship-leak circuit breaker (§4.3).

    Blocks both the leaking `target_key` itself and any sibling sharing the same
    non-empty `(backend, base_url)`.
    """
    now_ts = time.time() if now is None else float(now)
    store, ro_forward = _load_store_raw(scores_path(state_dir), now_ts=now_ts, for_write=False)
    if ro_forward:
        return False, ""
    avail = store.get("availability") or {}
    arec = avail.get(target_key)
    if isinstance(arec, dict) and arec.get("flagship_leak_blocked"):
        return True, str(arec.get("flagship_leak_model") or "flagship_leak")

    norm_bk = _normalize_leak_backend(backend or _target_key_backend(target_key))
    norm_url = str(base_url or "").strip().rstrip("/").lower()
    if norm_bk and norm_url:
        for k, rec in avail.items():
            if not isinstance(rec, dict) or not rec.get("flagship_leak_blocked"):
                continue
            rec_bk = _normalize_leak_backend(rec.get("flagship_leak_backend") or _target_key_backend(str(k)))
            rec_url = str(rec.get("flagship_leak_base_url") or "").strip().rstrip("/").lower()
            if rec_bk == norm_bk and rec_url == norm_url:
                return True, f"same_gateway:{k}"
    return False, ""


def unblock_flagship_leak(
    target_key: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Clear only the flagship-leak breaker for `target_key` without wiping historical Beta scores."""
    tk = str(target_key or "").strip()
    if not tk:
        return {"ok": False, "reason": "target_key_required", "unblocked": False}
    now_ts = time.time() if now is None else float(now)
    path = scores_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(path.with_suffix(".lock")):
        store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=True)
        if ro_forward:
            return {"ok": False, "reason": "forward_compat_readonly", "unblocked": False}
        avail = store.get("availability") or {}
        arec = avail.get(tk)
        if not isinstance(arec, dict) or not arec.get("flagship_leak_blocked"):
            return {"ok": True, "target_key": tk, "unblocked": False}
        for key in (
            "flagship_leak_blocked",
            "flagship_leak_model",
            "flagship_leak_base_url",
            "flagship_leak_backend",
            "flagship_leak_at",
        ):
            arec.pop(key, None)
        _save_store(path, store, now_ts)
        return {"ok": True, "target_key": tk, "unblocked": True}


def is_in_cooldown(
    target_key: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> tuple[bool, float, str]:
    """Pure read returning ``(in_cooldown, remaining_sec, last_reason)``."""
    now_ts = time.time() if now is None else float(now)
    store, ro_forward = _load_store_raw(scores_path(state_dir), now_ts=now_ts, for_write=False)
    if ro_forward:
        return False, 0.0, ""
    arec = (store.get("availability") or {}).get(target_key)
    if not isinstance(arec, dict):
        return False, 0.0, ""
    until = float(arec.get("cooldown_until") or 0.0)
    rem = until - now_ts
    if rem > 0:
        return True, round(rem, 1), str(arec.get("last_reason") or "outage")
    return False, 0.0, ""


def record_exec_files(
    run_id: str,
    target_key: str,
    repo_root: str,
    touched_files: list[str],
    *,
    scene: str = "exec",
    capability_band: str | None = None,
    is_worktree: bool = False,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> None:
    """Record recently mutated files from a succeeded write run for lazy rework folding."""
    if not _local_learning_enabled(user_config) or not run_id or not touched_files:
        return
    now_ts = time.time() if now is None else float(now)
    path = scores_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(path.with_suffix(".lock")):
        store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=True)
        if ro_forward:
            return
        cutoff = now_ts - RECENT_EXEC_TTL_SEC
        recent = [
            r
            for r in store.get("recent_exec_files", [])
            if isinstance(r, dict) and float(r.get("completed_ts") or 0.0) >= cutoff
        ]
        norm_files = sorted({f.replace("\\", "/").lstrip("./") for f in touched_files if f})
        norm_scene = (scene or "exec").strip().lower()
        recent.append(
            {
                "run_id": str(run_id),
                "target_key": target_key,
                "scene": norm_scene,
                "capability_band": capability_band or ("exec" if norm_scene == "exec" else None),
                "repo_root": str(repo_root),
                "touched_files": norm_files,
                "is_worktree": bool(is_worktree),
                "completed_ts": now_ts,
            }
        )
        store["recent_exec_files"] = recent[-RECENT_EXEC_MAX:]
        _save_store(path, store, now_ts)


def append_rework_candidate(
    repo_root: str,
    rel_file: str,
    changed_lines: int,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> None:
    """Lockless O_APPEND rework candidate write (called from pre_tool_guard without scores lock)."""
    now_ts = time.time() if now is None else float(now)
    ev_path = events_path(state_dir)
    try:
        platform_io.ensure_private_dir(ev_path.parent)
        payload = (
            json.dumps(
                {
                    "ts": now_ts,
                    "repo_root": str(repo_root),
                    "file": str(rel_file).replace("\\", "/").lstrip("./"),
                    "changed_lines": max(1, int(changed_lines)),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        fd = os.open(str(ev_path), flags, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
    except OSError:
        pass


def fold_rework_events(
    *,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> int:
    """Lazily fold ``routing_events.jsonl`` rework candidates into ``routing_scores.json``.

    Uses atomic ``os.replace`` rotation (NEVER truncates ``routing_events.jsonl`` in place)
    so concurrent lockless ``O_APPEND`` writers in ``pre_tool_guard.py`` lose zero events.
    Conservative anti-false-positive rules (§3.5):
    - Exactly ONE recent non-worktree write run touched the file in the same repo_root within 15 min.
    - Both thresholds must be met: >= 20 cumulative changed lines AND >= 2 edits on that file.
    - Applied at most once per ``run_id`` (``Δβ = +2.5``), attributed to the matched run's actual ``scene``.
    """
    if not _local_learning_enabled(user_config):
        return 0
    ev_path = events_path(state_dir)
    path = scores_path(state_dir)
    leftover_rotated = sorted(ev_path.parent.glob("routing_events.processing.*.jsonl")) if ev_path.parent.is_dir() else []
    has_ev_file = ev_path.is_file() and ev_path.stat().st_size > 0
    if not has_ev_file and not leftover_rotated and not path.is_file():
        return 0

    now_ts = time.time() if now is None else float(now)
    platform_io.ensure_private_dir(path.parent)
    applied_count = 0
    with platform_io.file_lock(path.with_suffix(".lock")):
        store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=True)
        if ro_forward:
            return 0

        rotated_files: list[pathlib.Path] = (
            sorted(ev_path.parent.glob("routing_events.processing.*.jsonl")) if ev_path.parent.is_dir() else []
        )
        if ev_path.is_file() and ev_path.stat().st_size > 0:
            candidate_rot = ev_path.with_name(f"routing_events.processing.{os.getpid()}.{time.time_ns()}.jsonl")
            try:
                os.replace(str(ev_path), str(candidate_rot))
                rotated_files.append(candidate_rot)
            except OSError:
                pass

        raw_lines: list[str] = []
        readable_rotated: list[pathlib.Path] = []
        for rpath in rotated_files:
            try:
                raw_lines.extend(rpath.read_text(encoding="utf-8", errors="replace").splitlines())
                readable_rotated.append(rpath)
            except OSError:
                # Preserve unreadable rotated file on disk for later recovery (never unlink on read failure).
                continue

        existing_pending = [
            e for e in (store.get("pending_rework_events") or []) if isinstance(e, dict)
        ]
        if not raw_lines and not existing_pending:
            for rpath in readable_rotated:
                try:
                    rpath.unlink()
                except OSError:
                    pass
            return 0

        new_events: list[dict[str, Any]] = []
        for line in raw_lines:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and str(ev.get("repo_root") or "") and str(ev.get("file") or ""):
                new_events.append(ev)

        cutoff_ts = now_ts - REWORK_WINDOW_SEC
        merged_events: list[dict[str, Any]] = [
            e
            for e in (existing_pending + new_events)
            if float(e.get("ts") or 0.0) >= cutoff_ts
        ][-PENDING_REWORK_MAX:]

        grouped: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
        for idx, ev in enumerate(merged_events):
            key = (str(ev.get("repo_root") or ""), str(ev.get("file") or ""))
            if key[0] and key[1]:
                grouped.setdefault(key, []).append((idx, ev))

        applied_set = set(str(x) for x in store.get("applied_reworks", []))
        recent_execs = [r for r in store.get("recent_exec_files", []) if isinstance(r, dict)]
        consumed_indices: set[int] = set()

        for (repo_root, rel_file), indexed_evs in grouped.items():
            matching = [
                r
                for r in recent_execs
                if r.get("repo_root") == repo_root and rel_file in (r.get("touched_files") or [])
            ]
            if len(matching) != 1:
                continue
            run_rec = matching[0]
            if run_rec.get("is_worktree"):
                continue
            rid = str(run_rec.get("run_id") or "")
            if not rid or rid in applied_set:
                continue
            completed_ts = float(run_rec.get("completed_ts") or 0.0)
            in_win = [
                (idx, e)
                for idx, e in indexed_evs
                if completed_ts <= float(e.get("ts") or 0.0) <= completed_ts + REWORK_WINDOW_SEC
            ]
            total_lines = sum(int(e.get("changed_lines") or 0) for _, e in in_win)
            if len(in_win) >= REWORK_MIN_EDITS and total_lines >= REWORK_MIN_LINES:
                tk = str(run_rec.get("target_key") or "")
                run_scene = str(run_rec.get("scene") or "exec").strip().lower() or "exec"
                cap_band = run_rec.get("capability_band") or ("exec" if run_scene == "exec" else None)
                rec = _get_or_init_entry(store, tk, run_scene, capability_band=cap_band, now_ts=now_ts)
                pa, pb = float(rec["prior_alpha"]), float(rec["prior_beta"])
                prev = compute_decayed_posterior(
                    float(rec["alpha"]),
                    float(rec["beta"]),
                    pa,
                    pb,
                    last_event_ts=_parse_ts(rec.get("last_event_at")),
                    now=now_ts,
                )
                new_beta = prev["beta"] + MAX_RUN_DELTA_BETA
                after = compute_decayed_posterior(prev["alpha"], new_beta, pa, pb, last_event_ts=now_ts, now=now_ts)
                rec["alpha"] = round(prev["alpha"], 4)
                rec["beta"] = round(new_beta, 4)
                rec["reworks"] = int(rec.get("reworks") or 0) + 1
                rec["last_delta"] = round(after["score"] - prev["score"], 2)
                rec["last_event_at"] = _utc_iso(now_ts)
                applied_set.add(rid)
                applied_count += 1
                for idx, _ in in_win:
                    consumed_indices.add(idx)

        store["pending_rework_events"] = [
            ev for idx, ev in enumerate(merged_events) if idx not in consumed_indices
        ][-PENDING_REWORK_MAX:]
        store["applied_reworks"] = list(applied_set)[-200:]
        # Only unlink rotated files AFTER _save_store persists pending/folded state safely.
        _save_store(path, store, now_ts)
        for rpath in readable_rotated:
            try:
                rpath.unlink()
            except OSError:
                pass
    return applied_count


def record_feedback(
    run_id: str,
    target_key: str,
    scene: str,
    direction: str,
    *,
    source: str = "user",
    gray: bool = False,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Apply explicit user or Brain feedback (``up`` or ``down``; Brain weighted 0.5x)."""
    if not _local_learning_enabled(user_config):
        return {"ok": False, "reason": "local_learning_disabled"}
    norm_dir = str(direction or "").strip().lower()
    if norm_dir not in ("up", "down"):
        raise ValueError(f"Unsupported feedback direction {direction!r}; expected 'up' or 'down'.")
    weight = 0.5 if str(source or "user").strip().lower() == "brain" else 1.0
    now_ts = time.time() if now is None else float(now)
    path = scores_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(path.with_suffix(".lock")):
        store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=True)
        if ro_forward:
            return {"ok": False, "reason": "forward_compat_readonly"}
        fb_key = f"{run_id}:{norm_dir}"
        applied = list(store.get("applied_feedback") or [])
        if fb_key in applied:
            return {"ok": False, "reason": "already_recorded"}
        bucket = make_bucket(scene, gray=gray)
        base_scene = (scene or "research").strip().lower().split("@", 1)[0]
        rec = _get_or_init_entry(store, target_key, bucket, now_ts=now_ts)
        pa, pb = float(rec["prior_alpha"]), float(rec["prior_beta"])
        prev = compute_decayed_posterior(
            float(rec["alpha"]),
            float(rec["beta"]),
            pa,
            pb,
            last_event_ts=_parse_ts(rec.get("last_event_at")),
            now=now_ts,
        )
        new_alpha = prev["alpha"] + (1.5 * weight if norm_dir == "up" else 0.0)
        new_beta = prev["beta"] + (MAX_RUN_DELTA_BETA * weight if norm_dir == "down" else 0.0)
        after = compute_decayed_posterior(new_alpha, new_beta, pa, pb, last_event_ts=now_ts, now=now_ts)
        rec["alpha"] = round(new_alpha, 4)
        rec["beta"] = round(new_beta, 4)
        if norm_dir == "up" and base_scene in REVIEW_SCENES:
            rec["review_trusted_unlocked"] = True
        rec["last_delta"] = round(after["score"] - prev["score"], 2)
        rec["last_event_at"] = _utc_iso(now_ts)
        applied.append(fb_key)
        store["applied_feedback"] = applied[-300:]
        _save_store(path, store, now_ts)
        return {
            "ok": True,
            "run_id": run_id,
            "target_key": target_key,
            "bucket": bucket,
            "direction": norm_dir,
            "source": "brain" if weight < 1.0 else "user",
            "score": after["score"],
            "score_delta": rec["last_delta"],
            "band": after["band"],
        }


def list_scores(
    *,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Pure read returning all tracked ``(target_key, bucket)`` scores with live decay applied."""
    if not _local_learning_enabled(user_config):
        return []
    now_ts = time.time() if now is None else float(now)
    store, ro_forward = _load_store_raw(scores_path(state_dir), now_ts=now_ts, for_write=False)
    if ro_forward:
        return []
    out: list[dict[str, Any]] = []
    avail = store.get("availability") or {}
    for rec in (store.get("entries") or {}).values():
        if not isinstance(rec, dict) or "alpha" not in rec or "beta" not in rec:
            continue
        pa = float(rec.get("prior_alpha", 2.88))
        pb = float(rec.get("prior_beta", 1.12))
        post = compute_decayed_posterior(
            float(rec["alpha"]),
            float(rec["beta"]),
            pa,
            pb,
            last_event_ts=_parse_ts(rec.get("last_event_at")),
            now=now_ts,
        )
        tk = str(rec.get("target_key") or "")
        arec = avail.get(tk) if isinstance(avail.get(tk), dict) else {}
        gshare = (store.get("model_shares") or {}).get(tk)
        drift_alert = gshare.get("drift_alert") if isinstance(gshare, dict) else None
        out.append(
            {
                "target_key": tk,
                "bucket": str(rec.get("bucket") or ""),
                "score": post["score"],
                "n_eff": post["n_eff"],
                "band": post["band"],
                "runs_total": int(rec.get("runs_total") or 0),
                "stalls": int(rec.get("stalls") or 0),
                "reworks": int(rec.get("reworks") or 0),
                "last_delta": float(rec.get("last_delta") or 0.0),
                "outages_7d": int(arec.get("outages_7d") or 0),
                "flagship_leak_blocked": bool(arec.get("flagship_leak_blocked", False)),
                "last_resolved_model": rec.get("last_resolved_model"),
                "resolved_model_observable": rec.get("resolved_model_observable"),
                "drift_alert": drift_alert,
                "ewma_duration_ms": rec.get("ewma_duration_ms"),
                "ewma_cost_usd": rec.get("ewma_cost_usd"),
                "ewma_cache_hit_pct": rec.get("ewma_cache_hit_pct"),
                "near_timeout_rate": rec.get("near_timeout_rate"),
                "unpriced_runs": int(rec.get("unpriced_runs") or 0),
                "last_event_at": rec.get("last_event_at"),
            }
        )
    out.sort(key=lambda r: (r["target_key"], r["bucket"]))
    return out


def reset_scores(
    target_key: str | None = None,
    *,
    bucket: str | None = None,
    preserve_leak_breaker: bool = False,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Reset one target/bucket or all scores, optionally preserving flagship-leak breakers."""
    now_ts = time.time() if now is None else float(now)
    path = scores_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(path.with_suffix(".lock")):
        store, ro_forward = _load_store_raw(path, now_ts=now_ts, for_write=True)
        if ro_forward:
            return {"ok": False, "reason": "forward_compat_readonly", "removed": 0}
        avail = store.get("availability") or {}
        if not target_key:
            removed = len(store.get("entries") or {})
            preserved_avail = (
                {k: v for k, v in avail.items() if isinstance(v, dict) and v.get("flagship_leak_blocked")}
                if preserve_leak_breaker
                else {}
            )
            store = _empty_store(now_ts)
            if preserved_avail:
                store["availability"] = preserved_avail
            _save_store(path, store, now_ts)
            return {"ok": True, "scope": "all", "removed": removed}
        entries = store.get("entries") or {}
        if bucket:
            ek = entry_key(target_key, bucket)
            removed = 1 if ek in entries else 0
            entries.pop(ek, None)
            store["entries"] = entries
            _save_store(path, store, now_ts)
            return {"ok": True, "scope": ek, "removed": removed}
        kept = {k: v for k, v in entries.items() if not (isinstance(v, dict) and v.get("target_key") == target_key)}
        removed = len(entries) - len(kept)
        store["entries"] = kept
        arec = avail.get(target_key)
        if not (preserve_leak_breaker and isinstance(arec, dict) and arec.get("flagship_leak_blocked")):
            avail.pop(target_key, None)
        (store.get("model_shares") or {}).pop(target_key, None)
        _save_store(path, store, now_ts)
        return {"ok": True, "scope": target_key, "removed": removed}


def fold_and_record_result(
    res: Any,
    evt: dict[str, Any],
    *,
    state_dir: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
) -> None:
    """Thin post-run hook called by runner.py (folds pending reworks & records outcome into res)."""
    try:
        fold_rework_events(state_dir=state_dir, user_config=user_config)
        gid = str(getattr(res, "group_id", "") or "").strip() or None
        tk = make_target_key(
            str(getattr(res, "backend", "") or ""),
            str(getattr(res, "model", "") or ""),
            group_id=gid,
        )
        cap_band = str(getattr(res, "capability_band", "") or "").strip() or None
        is_gray = bool(getattr(res, "is_gray", False))
        dem_prim = str(getattr(res, "demoted_primary_key", "") or "").strip() or None
        is_canary = bool(getattr(res, "is_canary_run", False))
        b_url = str(getattr(res, "base_url", "") or "").strip() or None
        sc = record_run_outcome(
            evt,
            target_key=tk,
            scene=str(getattr(res, "scene", "research") or "research"),
            gray=is_gray,
            capability_band=cap_band,
            resolved_model=getattr(res, "resolved_model", None),
            resolved_model_observable=getattr(res, "resolved_model_observable", None),
            demoted_primary_key=dem_prim,
            is_canary_run=is_canary,
            base_url=b_url,
            state_dir=state_dir,
            user_config=user_config,
        )
        if isinstance(sc, dict) and sc.get("category") == "capability" and sc.get("updated"):
            res.score = sc.get("score")
            res.score_delta = sc.get("score_delta")
            if sc.get("band") == "degraded":
                res.tune_hint = "⚠ run 'offload tune'"
        if (
            getattr(res, "ok", False)
            and str(getattr(res, "access", "") or "") == "write"
            and getattr(res, "run_id", "")
        ):
            touched = list(getattr(res, "touched_files", None) or [])
            repo_root = str(getattr(res, "repo_root", "") or "")
            if touched and repo_root:
                record_exec_files(
                    str(res.run_id),
                    tk,
                    repo_root,
                    touched,
                    scene=str(getattr(res, "scene", "exec") or "exec"),
                    capability_band=cap_band,
                    is_worktree=bool(getattr(res, "worktree_path", None)),
                    state_dir=state_dir,
                    user_config=user_config,
                )
    except Exception:
        pass
