#!/usr/bin/env python3
"""Cold-path 4-channel Contract & SLO Diagnostics Engine (#296, v2.13.0).

Strict leaf module (`LEAF_MODULES` compliant: never imports `runner`, `jobs`,
`council`, `mcp_server`, `ui`, or `offload`).

Evaluates BOTH direct models (`ext:*`) and delegated route groups (`group:*`)
uniformly across 4 orthogonal, never-summed channels derived from the bounded
tail of `audit.jsonl` (+ `audit.jsonl.1` rotation backfill) and `routing_health`
`reset_after_ts` watermarks:
  1. safety       -> `blocked` (flagship_leak_blocked or >=3 consecutive auth/config failures)
  2. availability -> `flaky_transport` (outage_rate >= 25% or active cooldown)
  3. contract     -> `timeout_starved` / `unschedulable_for_mcp_sync` (active timeouts / p90 vs budget)
  4. integrity    -> `defect_prone` (stalls, violations, unverified paths, verify failures, user thumbs-down)
"""

from __future__ import annotations

import json
import pathlib
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

import audit
import platform_io
import role_pool
import routing_health
import routing_scores

TAIL_EVENT_LIMIT = 2000
WINDOW_MAX_EVENTS_PER_KEY = 30
SLO_WINDOW_DAYS = 14.0
MIN_SLO_SAMPLES = 5
CONSECUTIVE_HARD_THRESHOLD = 3
MCP_SYNC_MAX_SEC = 165

OUTAGE_RATE_WARN = 0.25
TIMEOUT_RATE_WARN = 0.25
DEFECT_RATE_WARN = 0.20

DEFAULT_TIMEOUTS: dict[str, int] = {"read": 150, "write": 150, "fast": 60}


def _parse_event_ts(evt: dict[str, Any]) -> float:
    raw_ts = evt.get("ts")
    if isinstance(raw_ts, (int, float)) and raw_ts > 0:
        return float(raw_ts)
    raw_iso = evt.get("ts_iso")
    if isinstance(raw_iso, str) and raw_iso.strip():
        try:
            s = raw_iso.strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            return datetime.fromisoformat(s).timestamp()
        except ValueError:
            pass
    return 0.0


def _read_tail_jsonl(path: pathlib.Path, limit: int) -> list[dict[str, Any]]:
    if limit <= 0 or not path.is_file():
        return []
    buf: deque[str] = deque(maxlen=limit)
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    buf.append(line)
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for raw in buf:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                out.append(obj)
        except ValueError:
            continue
    return out


def load_recent_audit_events(
    *,
    state_dir: str | pathlib.Path | None = None,
    limit: int = TAIL_EVENT_LIMIT,
) -> list[dict[str, Any]]:
    """Read up to `limit` newest events from `audit.jsonl`, backfilling from `audit.jsonl.1` after rotation."""
    sd = pathlib.Path(state_dir) if state_dir is not None else None
    apath = audit.resolve_audit_path(sd)
    cur = _read_tail_jsonl(apath, limit)
    if len(cur) < limit:
        rotated = apath.with_name(f"{apath.name}.1")
        if rotated.is_file():
            need = limit - len(cur)
            prev = _read_tail_jsonl(rotated, need)
            if prev:
                return prev + cur
    return cur


def resolve_scene_budget_sec(
    scene: str,
    *,
    user_config: dict[str, Any] | None = None,
    group_def: dict[str, Any] | None = None,
) -> int:
    """Resolve effective CLI/async timeout budget (seconds) for a `(scene, candidate)` pair."""
    sc = (scene or "research").strip().lower().split("@", 1)[0]
    cfg = user_config if isinstance(user_config, dict) else {}
    tcfg = cfg.get("timeouts") if isinstance(cfg.get("timeouts"), dict) else {}
    scenes_map = tcfg.get("scenes") if isinstance(tcfg.get("scenes"), dict) else {}

    base_sec: int | None = None
    if sc in scenes_map:
        try:
            v = int(scenes_map[sc])
            if 15 <= v <= 1800:
                base_sec = v
        except (TypeError, ValueError):
            pass
    if base_sec is None:
        if sc == "fast":
            key = "fast"
        elif sc == "exec":
            key = "write"
        else:
            key = "read"
        try:
            v = int(tcfg.get(key) or DEFAULT_TIMEOUTS[key])
            base_sec = max(15, min(1800, v))
        except (TypeError, ValueError):
            base_sec = DEFAULT_TIMEOUTS[key]

    grp_min = 0
    if isinstance(group_def, dict):
        try:
            mv = int(group_def.get("min_timeout_sec") or 0)
            if 15 <= mv <= 1800:
                grp_min = mv
        except (TypeError, ValueError):
            pass
    return max(base_sec, grp_min)


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = (len(sorted_vals) - 1) * pct
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def _event_target_key(evt: dict[str, Any], route_groups: dict[str, dict[str, Any]]) -> str:
    tk = str(evt.get("target_key") or "").strip()
    gid = str(evt.get("group_id") or "").strip()
    backend = str(evt.get("backend") or "").strip().lower()
    model = str(evt.get("model") or "").strip()

    if gid:
        return routing_scores.make_target_key(backend or "unknown", model, group_id=gid)
    # Match legacy events whose backend+model maps to an explicit configured route_group
    if backend and model:
        for g_id, gdef in route_groups.items():
            if gdef.get("backend") == backend and gdef.get("model") == model:
                return routing_scores.make_target_key(backend, model, group_id=g_id)
    if tk and (tk.startswith("group:") or tk.startswith("plugin:")):
        return tk
    if backend and model:
        return routing_scores.make_target_key(backend, model)
    return tk or routing_scores.make_target_key(backend or "unknown", model or "default")


def _classify_slo_event(evt: dict[str, Any]) -> tuple[str, str]:
    """Classify one audit run into `(channel, detail)`.

    Channels: `"safety" | "availability" | "contract" | "integrity" | "ok" | "ignore"`.
    """
    if evt.get("event") not in (None, "run"):
        return "ignore", "non_run"
    if str(evt.get("execution_mode") or "").strip().lower() == "host_native":
        return "ignore", "host_native"
    if evt.get("is_gray"):
        return "ignore", "gray_shadow"

    outcome = str(evt.get("outcome") or "").strip().lower()
    err_text = str(evt.get("error") or evt.get("message") or "").lower()
    guard_reason = str(evt.get("guardrail_reason") or "").strip().lower()

    if evt.get("flagship_leak_detected") or guard_reason == "flagship_leak_detected":
        return "safety", "flagship_leak"
    if outcome in ("config_error",) or evt.get("config_error") or guard_reason == "config_error":
        return "safety", "config_error"
    if any(p in err_text for p in routing_scores._AUTH_CONFIG_PATTERNS):
        return "safety", "auth_error"

    if outcome in ("escalated", "max_rounds_exceeded", "stopped", "cancelled", "interrupted", "blocked", "guardrail", "circuit_breaker_tripped"):
        return "ignore", outcome
    if evt.get("needs_brain_decision"):
        return "ignore", "escalated"

    # Integrity defects (true execution failures, NEVER active timeouts)
    if outcome in ("read_only_violation", "trust_violation", "stall_detected", "stall_escalated"):
        return "integrity", outcome
    if evt.get("read_only_violation") or evt.get("stall_detected"):
        return "integrity", "stall_or_ro"

    # External availability outages
    for needle, label in routing_scores._OUTAGE_NEEDLES:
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
        return "contract", "partial_timeout" if (evt.get("partial") or outcome == "partial_timeout") else "active_timeout"

    if outcome not in ("ok", "completed", "partial") and not evt.get("ok"):
        if turns == 0 and total_tok == 0:
            return "availability", "cli_crash"
        return "integrity", "execution_failure"

    if evt.get("unverified_paths") or evt.get("proxy_masking_notes") or evt.get("unparseable_verdict") or evt.get("verify_cmd_failed"):
        return "integrity", "integrity_defect"

    return "ok", "ok"


def _load_feedback_map(state_dir: str | pathlib.Path | None = None) -> dict[str, list[str]]:
    spath = routing_scores.scores_path(state_dir)
    if not spath.is_file():
        return {}
    try:
        raw = json.loads(spath.read_text(encoding="utf-8"))
        af = raw.get("applied_feedback") if isinstance(raw, dict) else None
        if not isinstance(af, list):
            return {}
        out: dict[str, list[str]] = {}
        for item in af:
            if isinstance(item, str) and ":" in item:
                rid, direction = item.rsplit(":", 1)
                if rid and direction in ("up", "down"):
                    out.setdefault(rid, []).append(direction)
        return out
    except Exception:
        return {}


def compute_slo_rows(
    *,
    user_config: dict[str, Any] | None = None,
    pools: dict[str, list[dict[str, Any]]] | None = None,
    state_dir: str | pathlib.Path | None = None,
    events: list[dict[str, Any]] | None = None,
    feedback_map: dict[str, list[str]] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Compute unified 4-channel SLO diagnostic rows for every active & recently-seen `(target_key, scene)`."""
    now_ts = time.time() if now is None else float(now)
    cutoff_ts = now_ts - SLO_WINDOW_DAYS * 86400.0
    cfg = user_config if isinstance(user_config, dict) else {}
    rgs = role_pool.get_route_groups(cfg)
    watermarks = routing_health.get_reset_watermarks(state_dir)

    if pools is None:
        pools = {r: role_pool.get_role_pool(r, cfg) for r in role_pool.ROLE_NAMES}

    active_keys: set[str] = set()
    primary_roles_by_tk: dict[str, set[str]] = {}
    all_roles_by_tk: dict[str, set[str]] = {}
    cand_meta_by_tk: dict[str, dict[str, Any]] = {}
    pins = role_pool.get_routing_pins(cfg)

    for rk in role_pool.ROLE_NAMES:
        for idx, cand in enumerate(pools.get(rk) or []):
            if not isinstance(cand, dict):
                continue
            tk = role_pool.candidate_target_key(cand)
            if not tk:
                continue
            active_keys.add(tk)
            all_roles_by_tk.setdefault(tk, set()).add(rk)
            if idx == 0:
                primary_roles_by_tk.setdefault(tk, set()).add(rk)
            cand_meta_by_tk.setdefault(tk, cand)
    # Include pinned targets in active_keys
    for pin_scene, pin_cand in pins.items():
        tk = role_pool.candidate_target_key(pin_cand)
        if tk:
            active_keys.add(tk)
            cand_meta_by_tk.setdefault(tk, pin_cand)

    raw_events = events if events is not None else load_recent_audit_events(state_dir=state_dir)
    fb_map = feedback_map if feedback_map is not None else _load_feedback_map(state_dir=state_dir)

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for evt in raw_events:
        if not isinstance(evt, dict):
            continue
        if evt.get("probe") is True or evt.get("scene") == "diagnostic_probe":
            continue
        ts = _parse_event_ts(evt)
        if ts > 0 and ts < cutoff_ts:
            continue
        ch, detail = _classify_slo_event(evt)
        if ch == "ignore":
            continue
        sc = str(evt.get("scene") or "research").strip().lower().split("@", 1)[0]
        if not sc:
            continue
        tk = _event_target_key(evt, rgs)
        wm_ts = routing_health.effective_reset_ts(watermarks, tk, sc)
        if ts > 0 and ts <= wm_ts:
            continue
        grouped.setdefault((tk, sc), []).append(
            {
                "ts": ts,
                "channel": ch,
                "detail": detail,
                "duration_ms": float(evt.get("duration_ms") or 0.0),
                "cost_usd": float(evt.get("worker_cost_usd") or 0.0),
                "run_id": str(evt.get("run_id") or ""),
                "resolved_model": str(evt.get("resolved_model") or "").strip(),
                "scene_timeout_sec": int(evt.get("scene_timeout_sec") or 0),
                "backend": str(evt.get("backend") or "").strip().lower(),
                "base_url": str(evt.get("base_url") or "").strip(),
            }
        )

    # Also ensure any active candidate with an active leak breaker or cooldown appears even if 0 recent events
    for tk, cand in cand_meta_by_tk.items():
        bname = str(cand.get("backend") or "").strip().lower()
        burl = str(cand.get("base_url") or "").strip()
        leak_blk, _ = routing_health.is_flagship_leak_blocked(tk, backend=bname, base_url=burl, state_dir=state_dir, now=now_ts)
        in_cd, _, _ = routing_health.is_in_cooldown(tk, state_dir=state_dir, now=now_ts)
        if leak_blk or in_cd:
            has_any = any(k[0] == tk for k in grouped)
            if not has_any:
                rk_first = next(iter(all_roles_by_tk.get(tk) or ("worker",)))
                default_sc = "fast" if rk_first == "fast" else ("review-diff" if rk_first == "review_pool" else "research")
                grouped.setdefault((tk, default_sc), [])

    rows: list[dict[str, Any]] = []
    for (tk, sc), items in grouped.items():
        items_sorted = sorted(items, key=lambda x: x["ts"])
        window = items_sorted[-WINDOW_MAX_EVENTS_PER_KEY:]
        n = len(window)
        ok_cnt = sum(1 for x in window if x["channel"] == "ok")
        outage_cnt = sum(1 for x in window if x["channel"] == "availability")
        timeout_cnt = sum(1 for x in window if x["channel"] == "contract")
        defect_cnt = sum(1 for x in window if x["channel"] == "integrity")
        safety_err_cnt = sum(1 for x in window if x["channel"] == "safety")

        # Explicit user feedback votes on runs inside this window
        thumbs_up = 0
        thumbs_down = 0
        for x in window:
            rid = x["run_id"]
            if rid and rid in fb_map:
                votes = fb_map[rid]
                thumbs_up += sum(1 for v in votes if v == "up")
                thumbs_down += sum(1 for v in votes if v == "down")
        total_defects = defect_cnt + thumbs_down

        # Consecutive tails (newest first)
        consec_safety = 0
        consec_timeouts = 0
        consec_defects = 0
        for x in reversed(window):
            if x["channel"] == "safety":
                consec_safety += 1
            else:
                break
        for x in reversed(window):
            if x["channel"] == "contract":
                consec_timeouts += 1
            else:
                break
        for x in reversed(window):
            if x["channel"] == "integrity":
                consec_defects += 1
            else:
                break

        durs = sorted(x["duration_ms"] for x in window if x["duration_ms"] > 0)
        p50_ms = _percentile(durs, 0.50)
        p90_ms = _percentile(durs, 0.90)
        costs = [x["cost_usd"] for x in window if x["cost_usd"] > 0]
        avg_cost = (sum(costs) / len(costs)) if costs else None

        cand = cand_meta_by_tk.get(tk) or {}
        is_group = tk.startswith("group:")
        gid = str(cand.get("group_id") or (tk.split("/", 1)[1] if is_group and "/" in tk else ""))
        gdef = rgs.get(gid) if gid else None

        bname = str(cand.get("backend") or (window[-1]["backend"] if window else "")).strip().lower()
        burl = str(cand.get("base_url") or (window[-1]["base_url"] if window else "")).strip()
        leak_blocked, leak_reason = routing_health.is_flagship_leak_blocked(
            tk, backend=bname, base_url=burl, state_dir=state_dir, now=now_ts
        )
        in_cd, cd_rem, cd_reason = routing_health.is_in_cooldown(tk, state_dir=state_dir, now=now_ts)

        eff_budget_sec = resolve_scene_budget_sec(sc, user_config=cfg, group_def=gdef)
        eff_budget_ms = eff_budget_sec * 1000.0
        mcp_budget_ms = min(eff_budget_sec, MCP_SYNC_MAX_SEC) * 1000.0

        ok_rate = (ok_cnt / n) if n else 0.0
        outage_rate = (outage_cnt / n) if n else 0.0
        timeout_rate = (timeout_cnt / n) if n else 0.0
        defect_rate = (total_defects / n) if n else 0.0

        # Contract fit evaluation (transport-aware: MCP 165s hard clamp vs CLI/async budget)
        near_cli_ceiling = bool(p90_ms is not None and p90_ms >= 0.90 * eff_budget_ms and timeout_cnt >= 2)
        near_mcp_ceiling = bool(p90_ms is not None and p90_ms >= 0.85 * mcp_budget_ms and (timeout_cnt >= 2 or eff_budget_sec > MCP_SYNC_MAX_SEC))
        timeout_starved = bool(
            (n >= MIN_SLO_SAMPLES and timeout_rate >= TIMEOUT_RATE_WARN)
            or consec_timeouts >= CONSECUTIVE_HARD_THRESHOLD
            or near_cli_ceiling
        )
        if timeout_starved or eff_budget_sec > MCP_SYNC_MAX_SEC or near_mcp_ceiling:
            contract_fit = "unschedulable_for_mcp_sync" if (eff_budget_sec > MCP_SYNC_MAX_SEC or near_mcp_ceiling or timeout_starved) else "tight"
        elif p90_ms is not None and p90_ms >= 0.75 * mcp_budget_ms:
            contract_fit = "tight"
        else:
            contract_fit = "fit"

        # 4-channel strict priority classification (never summed!)
        if leak_blocked or consec_safety >= CONSECUTIVE_HARD_THRESHOLD or (n >= MIN_SLO_SAMPLES and safety_err_cnt == n):
            status = "blocked"
            channel_issue = "safety"
        elif in_cd or (n >= MIN_SLO_SAMPLES and outage_rate >= OUTAGE_RATE_WARN):
            status = "flaky_transport"
            channel_issue = "availability"
        elif (n >= MIN_SLO_SAMPLES and defect_rate >= DEFECT_RATE_WARN) or consec_defects >= CONSECUTIVE_HARD_THRESHOLD:
            status = "defect_prone"
            channel_issue = "integrity"
        elif timeout_starved:
            status = "timeout_starved"
            channel_issue = "contract"
        elif n < MIN_SLO_SAMPLES:
            status = "warming_up"
            channel_issue = "none"
        else:
            status = "healthy"
            channel_issue = "none"

        # Resolved-model sub-breakdown for delegated route groups
        resolved_models: list[dict[str, Any]] = []
        if is_group:
            rm_agg: dict[str, dict[str, Any]] = {}
            for x in window:
                rm = x["resolved_model"] or "(opaque)"
                rec = rm_agg.setdefault(rm, {"model": rm, "runs": 0, "ok": 0, "timeouts": 0, "durs": []})
                rec["runs"] += 1
                if x["channel"] == "ok":
                    rec["ok"] += 1
                elif x["channel"] == "contract":
                    rec["timeouts"] += 1
                if x["duration_ms"] > 0:
                    rec["durs"].append(x["duration_ms"])
            for rec in sorted(rm_agg.values(), key=lambda r: (-r["runs"], r["model"]))[:4]:
                sdurs = sorted(rec["durs"])
                resolved_models.append(
                    {
                        "model": rec["model"],
                        "runs": rec["runs"],
                        "ok": rec["ok"],
                        "timeouts": rec["timeouts"],
                        "p50_ms": round(_percentile(sdurs, 0.50), 1) if sdurs else None,
                    }
                )

        owned_role = role_pool.role_for_scene(sc, cfg)
        pinned_cand = pins.get(sc)
        pinned_tk = role_pool.candidate_target_key(pinned_cand) if pinned_cand else ""
        if pinned_tk:
            is_primary_for_scene = (tk == pinned_tk)
        else:
            is_primary_for_scene = owned_role in primary_roles_by_tk.get(tk, set())
        belongs_to_scene_pool = (owned_role in all_roles_by_tk.get(tk, set())) or (tk == pinned_tk)

        rows.append(
            {
                "target_key": tk,
                "scene": sc,
                "is_group": is_group,
                "group_id": gid if is_group else "",
                "in_active_pool": tk in active_keys,
                "owned_role": owned_role,
                "belongs_to_scene_pool": belongs_to_scene_pool,
                "is_primary": is_primary_for_scene,
                "is_pinned": bool(pinned_tk and tk == pinned_tk),
                "status": status,
                "channel_issue": channel_issue,
                "contract_fit": contract_fit,
                "effective_budget_sec": eff_budget_sec,
                "runs": n,
                "ok_runs": ok_cnt,
                "ok_rate_pct": round(ok_rate * 100.0, 1),
                "active_timeouts": timeout_cnt,
                "timeout_rate_pct": round(timeout_rate * 100.0, 1),
                "outages": outage_cnt,
                "outage_rate_pct": round(outage_rate * 100.0, 1),
                "defects": total_defects,
                "defect_rate_pct": round(defect_rate * 100.0, 1),
                "p50_ms": round(p50_ms, 1) if p50_ms is not None else None,
                "p90_ms": round(p90_ms, 1) if p90_ms is not None else None,
                "avg_cost_usd": round(avg_cost, 4) if avg_cost is not None else None,
                "thumbs_up": thumbs_up,
                "thumbs_down": thumbs_down,
                "flagship_leak_blocked": leak_blocked,
                "leak_reason": leak_reason if leak_blocked else "",
                "in_cooldown": in_cd,
                "cooldown_remaining_sec": round(cd_rem, 1) if in_cd else 0.0,
                "cooldown_reason": cd_reason if in_cd else "",
                "resolved_models": resolved_models,
                "last_event_ts": window[-1]["ts"] if window else 0.0,
            }
        )

    _sev_order = {
        "blocked": 0,
        "defect_prone": 1,
        "flaky_transport": 2,
        "timeout_starved": 3,
        "warming_up": 4,
        "healthy": 5,
    }
    rows.sort(
        key=lambda r: (
            0 if r["in_active_pool"] else 1,
            0 if r["is_primary"] else 1,
            _sev_order.get(r["status"], 9),
            r["target_key"],
            r["scene"],
        )
    )
    return rows
