#!/usr/bin/env python3
"""Strict leaf cold-path state store for diagnostic model fingerprints (Spec 06 / #348).

Strict leaf module (`LEAF_MODULES`): imports ONLY Python stdlib + `platform_io`.
NEVER imported by `pre_tool_guard.py` (AST-enforced in `tests/test_architecture.py`).
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import tempfile
import time
from datetime import datetime, timezone
from typing import Any

import platform_io

SCHEMA_VERSION = 1
MAX_HISTORY_PER_TARGET = 20
DEFAULT_FRESH_TTL_SEC = 7 * 24 * 3600  # 7 days

VALID_VERDICTS = frozenset({
    "verified",
    "drift",
    "suspected_swap",
    "iq_drop",
    "opaque_mixture",
    "inconclusive",
})


def resolve_state_dir(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    """Resolve agent-offload state directory matching `routing_scores.resolve_state_dir`."""
    if state_dir is not None:
        return pathlib.Path(state_dir).expanduser()
    env_dir = os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip()
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    env_root = os.environ.get("AGENT_OFFLOAD_STATE_ROOT", "").strip()
    if env_root:
        return pathlib.Path(env_root).expanduser() / "state"
    return platform_io.default_state_root() / "state"


def fingerprint_state_path(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return resolve_state_dir(state_dir) / "fingerprint_state.json"


def _empty_store() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "targets": {}}


def _utc_now_iso(now_ts: float | None = None) -> str:
    ts = time.time() if now_ts is None else float(now_ts)
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_ts(value: str | None) -> float:
    if not isinstance(value, str) or not value.strip():
        return 0.0
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def load_fingerprint_store(state_dir: str | pathlib.Path | None = None) -> dict[str, Any]:
    path = fingerprint_state_path(state_dir)
    if not path.is_file():
        return _empty_store()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_store()
    if not isinstance(raw, dict):
        return _empty_store()
    if int(raw.get("schema_version") or 0) > SCHEMA_VERSION:
        return _empty_store()
    targets = raw.get("targets")
    if not isinstance(targets, dict):
        targets = {}
    return {"schema_version": SCHEMA_VERSION, "targets": targets}


def save_fingerprint_store(
    store: dict[str, Any],
    *,
    state_dir: str | pathlib.Path | None = None,
) -> pathlib.Path:
    path = fingerprint_state_path(state_dir)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "targets": store.get("targets") if isinstance(store.get("targets"), dict) else {},
    }
    platform_io.ensure_private_dir(path.parent)
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".fp-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(encoded)
            fh.flush()
        os.replace(tmp_name, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def get_target_record(
    target_key: str,
    *,
    state_dir: str | pathlib.Path | None = None,
) -> dict[str, Any] | None:
    store = load_fingerprint_store(state_dir)
    rec = store["targets"].get(target_key)
    return copy.deepcopy(rec) if isinstance(rec, dict) else None


def is_record_fresh(
    record: dict[str, Any] | None,
    *,
    ttl_sec: float = DEFAULT_FRESH_TTL_SEC,
    now_ts: float | None = None,
) -> bool:
    if not isinstance(record, dict):
        return False
    latest = record.get("latest")
    if not isinstance(latest, dict):
        return False
    probed_ts = parse_iso_ts(latest.get("probed_at"))
    if probed_ts <= 0:
        return False
    now = time.time() if now_ts is None else float(now_ts)
    return (now - probed_ts) <= max(0.0, float(ttl_sec))


def record_probe_result(
    *,
    target_key: str,
    target_kind: str,
    declared_model: str | None,
    mode: str,
    plugin_id: str,
    plugin_version: str,
    score_result: dict[str, Any],
    pin_baseline: bool = False,
    state_dir: str | pathlib.Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Persist a scored probe result (and optional/initial Day-1 baseline) atomically."""
    store = load_fingerprint_store(state_dir)
    targets = store["targets"]
    existing = targets.get(target_key)
    if not isinstance(existing, dict):
        existing = {"target_kind": target_kind, "declared_model": declared_model, "baseline": None, "latest": None, "history": []}

    verdict = str(score_result.get("verdict") or "inconclusive").strip().lower()
    if verdict not in VALID_VERDICTS:
        verdict = "inconclusive"
    try:
        confidence = max(0.0, min(1.0, float(score_result.get("confidence") or 0.0)))
    except (TypeError, ValueError):
        confidence = 0.0

    probed_at = _utc_now_iso(now_ts)
    layers = score_result.get("layers") if isinstance(score_result.get("layers"), dict) else {}
    summary = score_result.get("summary") if isinstance(score_result.get("summary"), dict) else {}

    latest_entry: dict[str, Any] = {
        "probed_at": probed_at,
        "mode": str(mode or "quick"),
        "plugin_id": str(plugin_id or "official/model-fingerprint"),
        "plugin_version": str(plugin_version or "0.1.0"),
        "verdict": verdict,
        "confidence": round(confidence, 4),
        "layers": copy.deepcopy(layers),
        "summary": {
            "en": str(summary.get("en") or ""),
            "zh": str(summary.get("zh") or summary.get("en") or ""),
        },
    }

    new_baseline = score_result.get("new_baseline")
    has_existing_baseline = isinstance(existing.get("baseline"), dict) and bool(existing["baseline"])
    if isinstance(new_baseline, dict) and new_baseline and (pin_baseline or not has_existing_baseline):
        baseline_entry = copy.deepcopy(new_baseline)
        baseline_entry["pinned_at"] = probed_at
        baseline_entry["plugin_id"] = latest_entry["plugin_id"]
        baseline_entry["plugin_version"] = latest_entry["plugin_version"]
        existing["baseline"] = baseline_entry

    existing["target_kind"] = str(target_kind or existing.get("target_kind") or "direct")
    if declared_model is not None:
        existing["declared_model"] = declared_model
    existing["latest"] = latest_entry

    history = existing.get("history") if isinstance(existing.get("history"), list) else []
    history.append({
        "probed_at": probed_at,
        "mode": latest_entry["mode"],
        "verdict": verdict,
        "confidence": latest_entry["confidence"],
        "mean_jsd": (layers.get("jsd_drift") or {}).get("mean_jsd") if isinstance(layers.get("jsd_drift"), dict) else None,
        "iq_pass_rate": (layers.get("iq_canary") or {}).get("pass_rate") if isinstance(layers.get("iq_canary"), dict) else None,
    })
    if len(history) > MAX_HISTORY_PER_TARGET:
        history = history[-MAX_HISTORY_PER_TARGET:]
    existing["history"] = history

    targets[target_key] = existing
    save_fingerprint_store(store, state_dir=state_dir)
    return copy.deepcopy(existing)


def summarize_store_for_ui(
    *,
    state_dir: str | pathlib.Path | None = None,
    ttl_sec: float = DEFAULT_FRESH_TTL_SEC,
    now_ts: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Return compact per-target fingerprint summaries suitable for CLI/UI snapshots."""
    store = load_fingerprint_store(state_dir)
    out: dict[str, dict[str, Any]] = {}
    for tk, rec in store["targets"].items():
        if not isinstance(rec, dict):
            continue
        latest = rec.get("latest") if isinstance(rec.get("latest"), dict) else {}
        baseline = rec.get("baseline") if isinstance(rec.get("baseline"), dict) else None
        history = rec.get("history") if isinstance(rec.get("history"), list) else []
        out[tk] = {
            "target_key": tk,
            "target_kind": rec.get("target_kind") or "direct",
            "declared_model": rec.get("declared_model"),
            "has_baseline": bool(baseline),
            "baseline_pinned_at": baseline.get("pinned_at") if baseline else None,
            "verdict": latest.get("verdict") or "unprobed",
            "confidence": latest.get("confidence", 0.0),
            "probed_at": latest.get("probed_at"),
            "mode": latest.get("mode"),
            "fresh": is_record_fresh(rec, ttl_sec=ttl_sec, now_ts=now_ts),
            "layers": latest.get("layers") if isinstance(latest.get("layers"), dict) else {},
            "summary": latest.get("summary") if isinstance(latest.get("summary"), dict) else {},
            "history": history[-8:],
        }
    return out
