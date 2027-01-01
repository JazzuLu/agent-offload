#!/usr/bin/env python3
"""Hot-path routing health & diagnostic reset watermarks (#296, v2.13.0).

Strict leaf module (`LEAF_MODULES` compliant: imports ONLY `platform_io` and
`routing_scores` plus stdlib). Stores non-destructive per-target / per-scene
`reset_after_ts` watermarks in `routing_health.json` so clearing a diagnostic
SLO window never deletes `audit.jsonl` savings history or flagship-leak breakers.
"""

from __future__ import annotations

import json
import os
import pathlib
import time
from datetime import datetime, timezone
from typing import Any

import platform_io
import routing_scores

HEALTH_SCHEMA_VERSION = 1


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def health_path(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return routing_scores.resolve_state_dir(state_dir) / "routing_health.json"


def _empty_health(now_ts: float) -> dict[str, Any]:
    return {
        "schema_version": HEALTH_SCHEMA_VERSION,
        "updated_at": _utc_iso(now_ts),
        "reset_watermarks": {},
        "suppression_tombstones": {},
    }


def _load_health_raw(path: pathlib.Path, *, now_ts: float) -> dict[str, Any]:
    if not path.is_file():
        return _empty_health(now_ts)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _empty_health(now_ts)
    except Exception:
        return _empty_health(now_ts)
    out = _empty_health(now_ts)
    if isinstance(raw.get("reset_watermarks"), dict):
        wm: dict[str, float] = {}
        for k, v in raw["reset_watermarks"].items():
            try:
                fv = float(v)
                if fv > 0.0:
                    wm[str(k)] = fv
            except (TypeError, ValueError):
                continue
        out["reset_watermarks"] = wm
    if isinstance(raw.get("suppression_tombstones"), dict):
        tombs: dict[str, dict[str, Any]] = {}
        for k, v in raw["suppression_tombstones"].items():
            if not isinstance(v, dict):
                continue
            try:
                until = float(v.get("suppressed_until") or 0.0)
            except (TypeError, ValueError):
                continue
            if until > now_ts:
                tombs[str(k)] = dict(v)
                tombs[str(k)]["suppressed_until"] = until
        out["suppression_tombstones"] = tombs
    if isinstance(raw.get("updated_at"), str):
        out["updated_at"] = raw["updated_at"]
    return out


def _save_health(path: pathlib.Path, data: dict[str, Any], now_ts: float) -> None:
    data["schema_version"] = HEALTH_SCHEMA_VERSION
    data["updated_at"] = _utc_iso(now_ts)
    platform_io.ensure_private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{int(now_ts * 1_000_000)}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not platform_io.is_windows():
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, path)


def tombstone_key(action_kind: str, scene: str = "", target: str = "") -> str:
    ak = str(action_kind or "").strip()
    sc = str(scene or "").strip().lower().split("@", 1)[0]
    tk = str(target or "").strip()
    return f"{ak}::{sc}::{tk}"


def get_suppression_tombstones(
    state_dir: str | pathlib.Path | None = None,
    *,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Return active (non-expired) suppression tombstones keyed by ``action_kind::scene::target``."""
    now_ts = time.time() if now is None else float(now)
    path = health_path(state_dir)
    data = _load_health_raw(path, now_ts=now_ts)
    return dict(data.get("suppression_tombstones") or {})


def is_suppressed(
    action_kind: str,
    scene: str = "",
    target: str = "",
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> tuple[bool, dict[str, Any] | None]:
    """Return ``(True, tombstone_dict)`` if an active human-intent suppression tombstone matches."""
    now_ts = time.time() if now is None else float(now)
    tombs = get_suppression_tombstones(state_dir=state_dir, now=now_ts)
    if not tombs:
        return False, None
    # Check exact (kind, scene, target) as well as wildcard target (kind, scene, "")
    for cand_key in (
        tombstone_key(action_kind, scene, target),
        tombstone_key(action_kind, scene, ""),
    ):
        entry = tombs.get(cand_key)
        if isinstance(entry, dict) and float(entry.get("suppressed_until") or 0.0) > now_ts:
            return True, dict(entry)
    return False, None


def set_suppression_tombstone(
    action_kind: str,
    scene: str = "",
    target: str = "",
    *,
    days: int = 14,
    reason: str = "human_rollback",
    tx_id: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Record a human-priority suppression tombstone preventing auto-optimizer ping-pong."""
    now_ts = time.time() if now is None else float(now)
    ttl_days = max(1, min(90, int(days)))
    until = now_ts + ttl_days * 86_400.0
    key = tombstone_key(action_kind, scene, target)
    entry: dict[str, Any] = {
        "key": key,
        "action_kind": str(action_kind or "").strip(),
        "scene": str(scene or "").strip().lower().split("@", 1)[0],
        "target": str(target or "").strip(),
        "reason": str(reason or "human_rollback").strip(),
        "tx_id": str(tx_id) if tx_id else None,
        "created_at": _utc_iso(now_ts),
        "suppressed_until": until,
        "suppressed_until_iso": _utc_iso(until),
    }
    path = health_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(path.with_suffix(".lock")):
        data = _load_health_raw(path, now_ts=now_ts)
        tombs = data.get("suppression_tombstones")
        if not isinstance(tombs, dict):
            tombs = {}
            data["suppression_tombstones"] = tombs
        tombs[key] = entry
        _save_health(path, data, now_ts)
    return {"ok": True, "key": key, "tombstone": entry}


def clear_suppression_tombstone(
    key: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Remove an active suppression tombstone so auto-optimization may resume for this scope."""
    now_ts = time.time() if now is None else float(now)
    norm_key = str(key or "").strip()
    path = health_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    removed = False
    with platform_io.file_lock(path.with_suffix(".lock")):
        data = _load_health_raw(path, now_ts=now_ts)
        tombs = data.get("suppression_tombstones")
        if isinstance(tombs, dict):
            if norm_key == "*":
                removed = bool(tombs)
                tombs.clear()
            elif norm_key in tombs:
                tombs.pop(norm_key, None)
                removed = True
        if removed:
            _save_health(path, data, now_ts)
    return {"ok": True, "key": norm_key, "removed": removed}


def watermark_key(target_key: str, scene: str | None = None) -> str:
    tk = str(target_key or "").strip()
    if scene and str(scene).strip():
        sc = str(scene).strip().lower().split("@", 1)[0]
        return f"{tk}::{sc}"
    return tk


def get_reset_watermarks(state_dir: str | pathlib.Path | None = None) -> dict[str, float]:
    """Return mapping of `target_key` or `target_key::scene` -> unix reset timestamp."""
    now_ts = time.time()
    path = health_path(state_dir)
    data = _load_health_raw(path, now_ts=now_ts)
    return dict(data.get("reset_watermarks") or {})


def effective_reset_ts(
    watermarks: dict[str, float],
    target_key: str,
    scene: str | None = None,
) -> float:
    """Return the latest reset watermark applicable to `(target_key, scene)`."""
    if not watermarks:
        return 0.0
    ts = float(watermarks.get("*") or 0.0)
    ts = max(ts, float(watermarks.get(watermark_key(target_key)) or 0.0))
    if scene:
        ts = max(ts, float(watermarks.get(watermark_key(target_key, scene)) or 0.0))
    return ts


def set_reset_watermark(
    target_key: str | None = None,
    *,
    scene: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Advance non-destructive diagnostic reset watermark (never touches audit.jsonl or leak breakers)."""
    now_ts = time.time() if now is None else float(now)
    path = health_path(state_dir)
    platform_io.ensure_private_dir(path.parent)
    with platform_io.file_lock(path.with_suffix(".lock")):
        data = _load_health_raw(path, now_ts=now_ts)
        wm = data.get("reset_watermarks")
        if not isinstance(wm, dict):
            wm = {}
            data["reset_watermarks"] = wm
        key = "*" if not target_key else watermark_key(target_key, scene)
        wm[key] = now_ts
        _save_health(path, data, now_ts)
    return {"ok": True, "scope": key, "reset_after_ts": now_ts}


def is_flagship_leak_blocked(
    target_key: str,
    *,
    backend: str | None = None,
    base_url: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> tuple[bool, str]:
    """Delegate hard flagship-leak breaker check (includes same-gateway sibling protection)."""
    return routing_scores.is_flagship_leak_blocked(
        target_key,
        backend=backend,
        base_url=base_url,
        state_dir=state_dir,
        now=now,
    )


def is_in_cooldown(
    target_key: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> tuple[bool, float, str]:
    """Delegate ephemeral transport outage cooldown check."""
    return routing_scores.is_in_cooldown(target_key, state_dir=state_dir, now=now)
