#!/usr/bin/env python3
"""Dashboard snapshot aggregation, performance breakdowns, overview verdict & state resets."""

from __future__ import annotations

import json
import os
import pathlib
import re
import time
from typing import Any

import audit
import backends
import budget
import jobs
import role_pool
import routing_slos
import scenes
import ui_control
import ui_template
import update_check


def ui_template_version() -> str:
    return ui_template._UI_VERSION

LAUNCH_ROOT = pathlib.Path(__file__).resolve().parent.parent
_TURN_LINE_RE = re.compile(r"T(\d+)[^\d]*?([\d.]+)\s*(ms|s)", re.IGNORECASE)

def _safe_read_json(path: pathlib.Path) -> dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _read_audit_events(audit_path: pathlib.Path) -> list[dict[str, Any]]:
    if not audit_path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                if isinstance(ev, dict):
                    out.append(ev)
            except ValueError:
                continue
    except OSError:
        return []
    return out


def _list_trace_files(log_dir: pathlib.Path, limit: int = 80) -> list[dict[str, Any]]:
    if not log_dir.exists() or not log_dir.is_dir():
        return []
    files = sorted(
        (p for p in log_dir.glob("*-trace-*.md") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    out: list[dict[str, Any]] = []
    for p in files:
        try:
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            continue
    return out


def _read_trace_safe(log_dir: pathlib.Path, name: str) -> dict[str, Any] | None:
    """Safely read a trace/log file strictly inside log_dir (blocks path traversal)."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = log_dir.resolve()
    target = (base / name).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if not target.is_file():
        return None
    content = target.read_text(encoding="utf-8", errors="replace")
    # Collapse repeated tool lines for the same turn; keep max duration, sort by index.
    best_ms: dict[int, int] = {}
    for m in _TURN_LINE_RE.finditer(content):
        t_idx = int(m.group(1))
        val = float(m.group(2))
        unit = m.group(3).lower()
        ms = int(val if unit == "ms" else val * 1000)
        prev = best_ms.get(t_idx)
        if prev is None or ms > prev:
            best_ms[t_idx] = ms
    turns = [{"turn": f"T{idx}", "ms": best_ms[idx]} for idx in sorted(best_ms)]
    return {
        "name": target.name,
        "size": target.stat().st_size,
        "content": content[:60_000],
        "truncated": len(content) > 60_000,
        "turn_bars": turns[:40],
    }




def _cache_hit_pct(event: dict[str, Any]) -> float:
    """KV cache hit %: cache_read / (input + cache_read + cache_write), clamped to [0, 100]."""
    wt = event.get("worker_tokens")
    if not isinstance(wt, dict):
        wt = {}

    def _num(key: str) -> float:
        try:
            return float(wt.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    denom = _num("input") + _num("cache_read") + _num("cache_write")
    pct = round(_num("cache_read") / denom * 100.0, 1) if denom > 0 else 0.0
    if pct < 0.0:
        return 0.0
    if pct > 100.0:
        return 100.0
    return pct


def _collect_plugins_snapshot(
    *,
    config_dir: pathlib.Path | None = None,
    state_root: pathlib.Path | None = None,
    scores_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect local-only plugin inventory, SHA-256 health & empirical scores (zero network calls)."""
    import plugin_registry as _pr

    dump = _pr.dump_plugins(config_dir=config_dir, state_root=state_root)
    listed = {
        row["id"]: row
        for row in _pr.list_plugins(config_dir=config_dir, state_root=state_root)
    }
    score_by_prefix: dict[str, dict[str, Any]] = {}
    for row in scores_rows or []:
        tk = str(row.get("target_key") or "")
        if tk.startswith("plugin:"):
            prefix = tk.split("/", 1)[0]
            if prefix not in score_by_prefix:
                score_by_prefix[prefix] = {
                    "target_key": tk,
                    "score": row.get("score"),
                    "n_eff": row.get("n_eff"),
                    "bucket": row.get("bucket"),
                }

    # Load Layer-2 community ratings from local bundled or cached registry index (zero network calls)
    ratings_by_id: dict[str, dict[str, Any]] = {}
    reg_cache = dump.get("registry_cache") or {"exists": False, "entry_count": 0}
    idx_candidates: list[pathlib.Path] = []
    if state_root is not None:
        idx_candidates.append(pathlib.Path(state_root) / "registry_cache.json")
    idx_candidates.append(pathlib.Path(__file__).resolve().parent.parent / "registry" / "dist" / "index.json")
    for idx_p in idx_candidates:
        try:
            if not idx_p.is_file():
                continue
            raw_idx = json.loads(idx_p.read_text(encoding="utf-8"))
            if isinstance(raw_idx, dict) and isinstance(raw_idx.get("plugins"), list):
                if not reg_cache.get("exists") and idx_p.name == "index.json":
                    reg_cache = {
                        "exists": True,
                        "source": "bundled",
                        "fetched_at": str(raw_idx.get("generated_at") or "bundled"),
                        "entry_count": len(raw_idx["plugins"]),
                    }
                for entry in raw_idx["plugins"]:
                    if not isinstance(entry, dict):
                        continue
                    eid = str(entry.get("id") or "")
                    if not eid or eid in ratings_by_id:
                        continue
                    rat = entry.get("ratings")
                    if isinstance(rat, dict):
                        avg = rat.get("average")
                        cnt = rat.get("count")
                        ref = str(rat.get("ratings_ref") or "").strip()
                        if ref:
                            try:
                                import urllib.parse as _up

                                pr = _up.urlparse(ref)
                                if not (
                                    pr.scheme == "https"
                                    and (pr.hostname or "").lower() == "github.com"
                                    and not pr.username
                                    and not pr.password
                                    and not pr.query
                                    and not pr.fragment
                                    and re.match(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/discussions(?:/[0-9]+)?$", pr.path or "")
                                ):
                                    ref = ""
                            except ValueError:
                                ref = ""
                        ratings_by_id[eid] = {
                            "average": round(float(avg), 2) if isinstance(avg, (int, float)) else None,
                            "count": int(cnt) if isinstance(cnt, int) and cnt >= 0 else 0,
                            "ratings_ref": ref or None,
                        }
        except (OSError, ValueError, TypeError):
            continue

    upd_report = _pr.check_plugin_updates(
        config_dir=config_dir,
        state_root=state_root,
        refresh_remote=False,
    )
    upd_by_id = {
        str(row.get("id") or ""): row
        for row in (upd_report.get("items") or [])
        if isinstance(row, dict)
    }

    plugins: list[dict[str, Any]] = []
    for item in dump.get("plugins") or []:
        pid = str(item.get("id") or "")
        meta = listed.get(pid, {})
        enc = _pr.encode_plugin_id(pid) if _pr.validate_plugin_id(pid) else ""
        origin = str(item.get("origin") or "external")
        version = item.get("version") or meta.get("version") or "-"
        u = upd_by_id.get(pid) or {}
        exp_sha = u.get("expected_tree_sha256")
        cli_manage = f"offload.py plugin {'on' if origin == 'builtin' else 'add'} {pid}"
        cli_remove = "" if origin == "builtin" else f"offload.py plugin rm {pid}"
        cli_update = (
            f"offload.py plugin update {pid} --expected-sha256 {exp_sha} --yes"
            if exp_sha
            else f"offload.py plugin update {pid} --yes"
        )
        plugins.append({
            "id": pid,
            "origin": origin,
            "kind": item.get("kind") or meta.get("kind") or "-",
            "subtype": meta.get("subtype") or "-",
            "version": version,
            "latest_version": u.get("latest_version") or version,
            "update_available": bool(u.get("update_available", False)),
            "safe_to_auto_update": bool(u.get("safe_to_auto_update", False)),
            "escalation_reasons": list(u.get("escalation_reasons") or []),
            "breaking": bool(u.get("breaking", False)),
            "breaking_notes": u.get("breaking_notes"),
            "auth_migration": u.get("auth_migration"),
            "release_notes_url": u.get("release_notes_url"),
            "pinned": bool(u.get("pinned", False)),
            "pinned_version": u.get("pinned_version"),
            "is_dev": bool(u.get("is_dev", False)),
            "is_local_dir": bool(u.get("is_local_dir", False)),
            "rollback_available": bool(u.get("rollback_available", False)),
            "backup_version": u.get("backup_version"),
            "expected_tree_sha256": exp_sha,
            "yanked_reason": u.get("yanked_reason"),
            "enabled": bool(item.get("enabled", True)),
            "default_install": bool(meta.get("default_install", item.get("default_install", False))),
            "removable": bool(meta.get("removable", item.get("removable", origin != "builtin"))),
            "health": str(item.get("health") or "ready"),
            "health_detail": item.get("health_detail"),
            "trust_tier": item.get("trust_tier") or meta.get("trust_tier") or "read",
            "billing_hint": meta.get("billing_hint") or "local-free",
            "transport_type": item.get("transport_type") or (meta.get("transport") or {}).get("type") or "declarative",
            "tree_sha256": item.get("tree_sha256"),
            "install_path": item.get("install_path"),
            "permissions": item.get("permissions") or {},
            "name": meta.get("name") or {"en": pid},
            "summary": meta.get("summary") or {"en": ""},
            "ratings": ratings_by_id.get(pid) or {"average": None, "count": 0, "ratings_ref": None},
            "local_score": score_by_prefix.get(f"plugin:{enc}") if enc else None,
            "cli_manage_cmd": cli_manage,
            "cli_remove_cmd": cli_remove,
            "cli_update_cmd": cli_update,
        })

    return {
        "preset": dump.get("preset", "essentials"),
        "user_removed": list(_pr.load_plugins_state(config_dir).get("user_removed") or []),
        "config_dir": dump.get("config_dir"),
        "lockfile": dump.get("lockfile"),
        "precedence": dump.get("precedence") or [],
        "registry_cache": reg_cache,
        "marketplace_url": "https://agentoffload.dev/plugins/",
        "updates_available": int(upd_report.get("updates_available") or 0),
        "safe_updates": int(upd_report.get("safe_updates") or 0),
        "review_required": int(upd_report.get("review_required") or 0),
        "plugins": plugins,
    }


def _derive_state_root(state_dir: pathlib.Path | None) -> pathlib.Path | None:
    if state_dir is None:
        return None
    return state_dir.parent if state_dir.name == "state" else state_dir




def _read_feedback_applied(state_dir: pathlib.Path) -> dict[str, list[str]]:
    """Read already-recorded `<run_id>:<up|down>` feedback tags from routing_scores.json."""
    import routing_scores as _rs

    raw = _safe_read_json(_rs.scores_path(state_dir))
    applied = raw.get("applied_feedback")
    out: dict[str, list[str]] = {}
    if not isinstance(applied, list):
        return out
    for entry in applied:
        text = str(entry or "")
        if ":" not in text:
            continue
        rid, _, direction = text.rpartition(":")
        if rid and direction in ("up", "down"):
            bucket = out.setdefault(rid, [])
            if direction not in bucket:
                bucket.append(direction)
    for dirs in out.values():
        dirs.sort()
    return out


def _compute_breakdowns(windowed_events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Aggregate per-model and per-repo performance/savings rows over windowed run events."""
    import routing_scores as _rs

    by_model: dict[str, dict[str, Any]] = {}
    by_repo: dict[str, dict[str, Any]] = {}
    for ev in windowed_events:
        if not isinstance(ev, dict):
            continue
        if str(ev.get("event") or "run") != "run":
            continue
        backend = str(ev.get("backend") or "unknown")
        model = str(ev.get("model") or "unknown")
        mkey = f"{backend}/{model}"
        tk = _rs.make_target_key(backend, model, group_id=ev.get("group_id"))
        outcome = str(ev.get("outcome") or "")
        ok_inc = 1 if outcome == "ok" else 0
        fail_inc = 1 if outcome in ("failed", "timeout", "guardrail_blocked", "read_only_violation", "stall_detected") else 0
        shielded = int(ev.get("shielded_tokens") or 0)
        cost = float(ev.get("worker_cost_usd") or 0.0)
        wasted = float(ev.get("wasted_usd") or 0.0)
        dur = float(ev.get("duration_ms") or 0.0)
        wt = ev.get("worker_tokens") or {}
        t_in = int(wt.get("input") or 0) if isinstance(wt, dict) else 0
        t_cr = int(wt.get("cache_read") or 0) if isinstance(wt, dict) else 0
        t_cw = int(wt.get("cache_write") or 0) if isinstance(wt, dict) else 0

        m = by_model.setdefault(
            mkey,
            {
                "key": mkey,
                "backend": backend,
                "model": model,
                "target_key": tk,
                "runs": 0,
                "ok": 0,
                "failed": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "wasted_usd": 0.0,
                "_dur_sum": 0.0,
                "_cr_sum": 0,
                "_denom_sum": 0,
            },
        )
        m["runs"] += 1
        m["ok"] += ok_inc
        m["failed"] += fail_inc
        m["shielded_tokens"] += shielded
        m["worker_cost_usd"] += cost
        m["wasted_usd"] += wasted
        m["_dur_sum"] += dur
        m["_cr_sum"] += t_cr
        m["_denom_sum"] += t_in + t_cr + t_cw

        repo = str(ev.get("cwd_name") or "unknown")
        r = by_repo.setdefault(
            repo,
            {
                "repo": repo,
                "runs": 0,
                "ok": 0,
                "failed": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "wasted_usd": 0.0,
                "_dur_sum": 0.0,
            },
        )
        r["runs"] += 1
        r["ok"] += ok_inc
        r["failed"] += fail_inc
        r["shielded_tokens"] += shielded
        r["worker_cost_usd"] += cost
        r["wasted_usd"] += wasted
        r["_dur_sum"] += dur

    model_rows: list[dict[str, Any]] = []
    for row in by_model.values():
        runs = max(1, int(row["runs"]))
        denom = int(row.pop("_denom_sum"))
        cr = int(row.pop("_cr_sum"))
        dur_sum = float(row.pop("_dur_sum"))
        row["worker_cost_usd"] = round(float(row["worker_cost_usd"]), 6)
        row["wasted_usd"] = round(float(row["wasted_usd"]), 6)
        row["avg_duration_ms"] = round(dur_sum / runs, 1)
        row["cache_hit_pct"] = round((cr / denom) * 100.0, 1) if denom > 0 else None
        model_rows.append(row)
    model_rows.sort(key=lambda x: (-x["runs"], -x["shielded_tokens"], x["key"]))

    repo_rows: list[dict[str, Any]] = []
    for row in by_repo.values():
        runs = max(1, int(row["runs"]))
        dur_sum = float(row.pop("_dur_sum"))
        row["worker_cost_usd"] = round(float(row["worker_cost_usd"]), 6)
        row["wasted_usd"] = round(float(row["wasted_usd"]), 6)
        row["avg_duration_ms"] = round(dur_sum / runs, 1)
        repo_rows.append(row)
    repo_rows.sort(key=lambda x: (-x["runs"], -x["shielded_tokens"], x["repo"]))

    return {"by_model": model_rows[:30], "by_repo": repo_rows[:30]}


def _collect_available_candidates(
    cfg: dict[str, Any],
    discovered: list[dict[str, Any]],
    pools: dict[str, list[dict[str, Any]]],
) -> list[str]:
    """Build instant, deduplicated, flagship-filtered candidate identifiers for UI pool pickers."""
    forbidden = ui_control._effective_forbidden_models(cfg)
    raw: list[str] = []
    for gid in sorted(role_pool.get_route_groups(cfg).keys()):
        raw.append(f"group:{gid}")
    for role_items in pools.values():
        for entry in role_items:
            if entry.get("kind") == "route_group" and entry.get("group_id"):
                raw.append(f"group:{entry['group_id']}")
            elif entry.get("backend") and entry.get("model"):
                raw.append(f"{entry['backend']}:{entry['model']}")
    for b in discovered:
        bname = str(b.get("name") or "").strip()
        if not bname:
            continue
        for k in ("default_worker_model", "default_fast_model"):
            m = str(b.get(k) or "").strip()
            if m:
                raw.append(f"{bname}:{m}")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if item in seen:
            continue
        safe, skipped = role_pool.filter_safe_pool_entries([item], forbidden=forbidden, user_config=cfg)
        if safe and not skipped:
            seen.add(item)
            out.append(item)
    return out




_POOL_SCENES: dict[str, tuple[str, ...]] = {
    "worker": ("research", "exec", "fact-check", "ux-ui-review"),
    "review_pool": ("review-diff", "check-plan", "independent-plan"),
    "fast": ("fast",),
}


def _collect_fingerprint_snapshot(
    *,
    plugins_center: dict[str, Any],
    state_dir: pathlib.Path,
) -> dict[str, Any]:
    import fingerprint_store as _fs

    fp_plugin = None
    for p in plugins_center.get("plugins") or []:
        if not isinstance(p, dict):
            continue
        if p.get("id") == "official/model-fingerprint" or (
            p.get("kind") == "diagnostic" and p.get("subtype") == "fingerprint"
        ):
            fp_plugin = p
            break
    installed = bool(fp_plugin is not None)
    enabled = bool(fp_plugin and fp_plugin.get("enabled"))
    targets = _fs.summarize_store_for_ui(state_dir=state_dir) if enabled else {}
    return {
        "plugin_id": (fp_plugin or {}).get("id") or "official/model-fingerprint",
        "version": (fp_plugin or {}).get("version"),
        "installed": installed,
        "enabled": enabled,
        "default_install": bool((fp_plugin or {}).get("default_install", True)),
        "removable": bool((fp_plugin or {}).get("removable", True)),
        "targets": targets,
    }


def compute_overview_verdict(
    *,
    stats: dict[str, Any],
    budget_summary: dict[str, Any],
    jobs_list: list[dict[str, Any]],
    backends_list: list[dict[str, Any]],
    pools: dict[str, list[dict[str, Any]]],
    scores_rows: list[dict[str, Any]],
    fallback_warnings: list[Any],
    slo_rows: list[dict[str, Any]] | None = None,
    user_config: dict[str, Any] | None = None,
    optimize_plan: dict[str, Any] | None = None,
    fingerprint_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a calm, severity-calibrated Overview verdict + truthful 4-channel SLO pool health."""
    ready_cnt = sum(1 for b in backends_list if b.get("status") == "ready")
    runs_total = int(stats.get("runs_total") or 0)
    active_jobs = [
        j
        for j in jobs_list
        if j.get("needs_attention") is True
        or (j.get("needs_attention") is None and j.get("status") in ("starting", "working", "needs_input"))
    ]
    needs_input_jobs = [
        j
        for j in jobs_list
        if j.get("is_actionable_needs_input") and not j.get("is_stale_needs_input")
    ]
    stale_needs_input_count = sum(1 for j in jobs_list if j.get("is_stale_needs_input"))
    g_map = stats.get("guardrail_catches") or {}
    g_count = sum(int(v or 0) for v in g_map.values()) if isinstance(g_map, dict) else 0

    daily = budget_summary.get("daily") or {}
    limits = budget_summary.get("limits") or {}
    daily_cap = limits.get("daily_usd")
    daily_pct = 0.0
    if daily_cap:
        try:
            daily_pct = min(100.0, max(0.0, (float(daily.get("usd") or 0.0) / float(daily_cap)) * 100.0))
        except (TypeError, ValueError, ZeroDivisionError):
            daily_pct = 0.0

    cfg = user_config if isinstance(user_config, dict) else {}
    pins = role_pool.get_routing_pins(cfg)
    active_target_keys: set[str] = set()
    primary_keys_by_role: dict[str, str] = {}
    for _rk in ("worker", "review_pool", "fast"):
        ents = [e for e in (pools.get(_rk) or []) if isinstance(e, dict)]
        if ents:
            primary_keys_by_role[_rk] = role_pool.candidate_target_key(ents[0])
        for _ent in ents:
            active_target_keys.add(role_pool.candidate_target_key(_ent))

    issues: list[dict[str, Any]] = []
    advisory_chips: list[dict[str, Any]] = []
    model_alert_count = 0
    has_hard_model_blocker = False
    has_primary_slo_issue = False

    if isinstance(fingerprint_snapshot, dict) and fingerprint_snapshot.get("enabled"):
        fp_targets = fingerprint_snapshot.get("targets") if isinstance(fingerprint_snapshot.get("targets"), dict) else {}
        for tk, fp_info in fp_targets.items():
            if not isinstance(fp_info, dict):
                continue
            vd = str(fp_info.get("verdict") or "")
            if vd in ("suspected_swap", "iq_drop") and fp_info.get("fresh", True):
                model_alert_count += 1
                has_hard_model_blocker = True
                issues.append(
                    {
                        "kind": f"fingerprint_{vd}",
                        "severity": "err",
                        "target": tk,
                        "scene": "fingerprint",
                        "runs": 1,
                        "verdict": vd,
                        "summary": fp_info.get("summary") or {},
                    }
                )

    if slo_rows is not None:
        slo_alerts: list[dict[str, Any]] = []
        for r in slo_rows:
            if not r.get("in_active_pool"):
                continue
            st = str(r.get("status") or "healthy")
            if r.get("flagship_leak_blocked") or st == "blocked":
                slo_alerts.append(r)
            elif r.get("is_primary") and st in ("timeout_starved", "flaky_transport", "defect_prone"):
                slo_alerts.append(r)

        model_alert_count = len(slo_alerts)
        for r in slo_alerts[:4]:
            st = str(r.get("status") or "")
            tk = str(r.get("target_key") or "-")
            sc = str(r.get("scene") or "-")
            if r.get("flagship_leak_blocked") or st == "blocked":
                has_hard_model_blocker = True
                issues.append(
                    {
                        "kind": "leak_blocked" if r.get("flagship_leak_blocked") else "safety_blocked",
                        "severity": "err",
                        "target": tk,
                        "scene": sc,
                        "runs": int(r.get("runs") or 0),
                    }
                )
            else:
                has_primary_slo_issue = True
                issues.append(
                    {
                        "kind": st,
                        "severity": "warn",
                        "target": tk,
                        "scene": sc,
                        "runs": int(r.get("runs") or 0),
                        "timeout_rate_pct": float(r.get("timeout_rate_pct") or 0.0),
                        "outage_rate_pct": float(r.get("outage_rate_pct") or 0.0),
                        "defect_rate_pct": float(r.get("defect_rate_pct") or 0.0),
                        "p90_ms": r.get("p90_ms"),
                        "contract_fit": str(r.get("contract_fit") or "fit"),
                    }
                )
    else:
        degraded_rows = []
        for s in scores_rows:
            tk = str(s.get("target_key") or "")
            if active_target_keys and tk not in active_target_keys:
                continue
            bkt = str(s.get("bucket") or "")
            if "@gray" in bkt:
                continue
            base_sc = bkt.split("@", 1)[0]
            if s.get("flagship_leak_blocked"):
                degraded_rows.append((s, True))
                continue
            if s.get("band") == "degraded":
                owned_rk = role_pool.role_for_scene(base_sc, cfg)
                if not primary_keys_by_role or primary_keys_by_role.get(owned_rk) == tk:
                    degraded_rows.append((s, False))
        model_alert_count = len(degraded_rows)
        for s, is_leak in degraded_rows[:4]:
            if is_leak:
                has_hard_model_blocker = True
                issues.append(
                    {
                        "kind": "leak_blocked",
                        "severity": "err",
                        "target": str(s.get("target_key") or "-"),
                        "scene": str(s.get("bucket") or "-"),
                        "score": float(s.get("score") or 0.0),
                    }
                )
            else:
                has_primary_slo_issue = True
                bkt = str(s.get("bucket") or "").split("@", 1)[0]
                owned_rk = role_pool.role_for_scene(bkt, cfg)
                has_backup = len(pools.get(owned_rk) or []) >= 2
                if not has_backup:
                    has_hard_model_blocker = True
                issues.append(
                    {
                        "kind": "degraded",
                        "severity": "warn" if has_backup else "err",
                        "target": str(s.get("target_key") or "-"),
                        "scene": str(s.get("bucket") or "-"),
                        "score": float(s.get("score") or 0.0),
                    }
                )

    for w in (fallback_warnings or [])[:3]:
        code = str(w.get("code") or "") if isinstance(w, dict) else ""
        msg = w if isinstance(w, str) else str(w.get("message") or code or "")
        if not msg:
            continue
        if code == "flagship_leak_breaker_active":
            has_hard_model_blocker = True
            issues.append({"kind": "fallback_warning", "severity": "err", "msg": msg[:140]})
        else:
            advisory_chips.append({"kind": "fallback_warning", "severity": "info", "msg": msg[:140]})

    if daily_cap and daily_pct >= 80.0:
        issues.append(
            {
                "kind": "budget_warn",
                "severity": "err" if daily_pct >= 100.0 else "warn",
                "pct": round(daily_pct),
            }
        )
    if g_count > 0:
        advisory_chips.append({"kind": "guardrails", "severity": "info", "count": g_count})

    pool_health: dict[str, dict[str, Any]] = {}
    for role_key in ("worker", "review_pool", "fast"):
        entries = list(pools.get(role_key) or [])
        if not entries:
            pool_health[role_key] = {
                "status": "empty",
                "diagnosis": "empty",
                "primary_id": "",
                "primary_label": "",
                "backup_count": 0,
                "scene_lines": [],
                "pinned_scenes": [],
            }
            continue
        primary = entries[0]
        pid = (
            f"group:{primary['group_id']}"
            if primary.get("group_id")
            else f"{primary.get('backend', '-')}:{primary.get('model', '-')}"
        )
        plabel = (
            f"group:{primary['group_id']} → {primary.get('backend', '-')}/{primary.get('model', '-')}"
            if primary.get("group_id")
            else f"{primary.get('backend', '-')}/{primary.get('model', '-')}"
        )
        ptk = role_pool.candidate_target_key(primary)
        scene_lines: list[dict[str, Any]] = []
        role_pins: list[dict[str, str]] = []
        for p_sc, p_cand in pins.items():
            if role_pool.role_for_scene(p_sc, cfg) == role_key:
                p_cid = f"group:{p_cand['group_id']}" if p_cand.get("group_id") else f"{p_cand.get('backend','')}:{p_cand.get('model','')}"
                role_pins.append({"scene": p_sc, "candidate": p_cid})

        if slo_rows is not None:
            matched_slos = [
                r
                for r in slo_rows
                if r.get("owned_role") == role_key and r.get("is_primary")
            ]
            for r in matched_slos:
                st = str(r.get("status") or "healthy")
                scene_lines.append(
                    {
                        "scene": str(r.get("scene") or "-"),
                        "status": st,
                        "band": "blocked" if st == "blocked" else ("degraded" if st in ("timeout_starved", "flaky_transport", "defect_prone") else ("trusted" if st == "healthy" else "standard")),
                        "ok_rate_pct": float(r.get("ok_rate_pct") or 0.0),
                        "timeout_rate_pct": float(r.get("timeout_rate_pct") or 0.0),
                        "p50_ms": r.get("p50_ms"),
                        "runs": int(r.get("runs") or 0),
                        "is_pinned": bool(r.get("is_pinned")),
                        "target_key": str(r.get("target_key") or ptk),
                    }
                )
            _slo_ord = {"blocked": 0, "defect_prone": 1, "flaky_transport": 2, "timeout_starved": 3, "warming_up": 4, "healthy": 5}
            scene_lines.sort(key=lambda x: (_slo_ord.get(x["status"], 9), x["scene"]))
            has_blocked = any(x["status"] == "blocked" for x in scene_lines)
            has_slo_warn = any(x["status"] in ("timeout_starved", "flaky_transport", "defect_prone") for x in scene_lines)
            if has_blocked:
                pstatus = "degraded"
                pdiag = "blocked"
            elif has_slo_warn:
                pstatus = "degraded"
                pdiag = next(x["status"] for x in scene_lines if x["status"] in ("defect_prone", "flaky_transport", "timeout_starved"))
            elif len(entries) < 2:
                pstatus = "warn"
                pdiag = "warn"
            else:
                pstatus = "healthy"
                pdiag = "healthy"
        else:
            matched = [s for s in scores_rows if str(s.get("target_key") or "") == ptk]
            allowed_scenes = _POOL_SCENES.get(role_key, ())
            for s in matched:
                bkt = str(s.get("bucket") or "")
                base_sc = bkt.split("@", 1)[0]
                if allowed_scenes and base_sc not in allowed_scenes:
                    continue
                scene_lines.append(
                    {
                        "scene": bkt,
                        "score": round(float(s.get("score") or 0.0), 1),
                        "band": "blocked" if s.get("flagship_leak_blocked") else str(s.get("band") or "standard"),
                        "n_eff": round(float(s.get("n_eff") or 0.0), 1),
                    }
                )
            scene_lines.sort(
                key=lambda x: (
                    0 if x["band"] == "blocked" else (1 if x["band"] == "degraded" else (2 if x["band"] == "standard" else 3)),
                    x["score"],
                )
            )
            has_blocked = any(x["band"] == "blocked" for x in scene_lines)
            has_degraded = any(x["band"] == "degraded" for x in scene_lines)
            if has_blocked or has_degraded:
                pstatus = "degraded"
                pdiag = "blocked" if has_blocked else "degraded"
            elif len(entries) < 2:
                pstatus = "warn"
                pdiag = "warn"
            else:
                pstatus = "healthy"
                pdiag = "healthy"

        pool_health[role_key] = {
            "status": pstatus,
            "diagnosis": pdiag,
            "primary_id": pid,
            "primary_label": plabel,
            "billing": str(primary.get("billing") or ""),
            "backup_count": max(0, len(entries) - 1),
            "scene_lines": scene_lines[:4],
            "pinned_scenes": role_pins,
        }

    opt_count = int((optimize_plan or {}).get("recommended_count") or 0)
    if ready_cnt == 0 or (runs_total == 0 and not issues and not active_jobs):
        status = "empty"
        primary_action = "scan"
    elif has_hard_model_blocker or any(i.get("severity") == "err" for i in issues):
        status = "action_needed"
        primary_action = "optimize" if opt_count > 0 else "none"
    elif has_primary_slo_issue or any(i.get("severity") == "warn" for i in issues) or needs_input_jobs:
        status = "attention"
        primary_action = "optimize" if (opt_count > 0 or has_primary_slo_issue) else "jobs"
    elif active_jobs:
        status = "attention"
        primary_action = "jobs"
    else:
        status = "healthy"
        primary_action = "none"

    return {
        "status": status,
        "primary_action": primary_action,
        "ready_workers": ready_cnt,
        "total_backends": len(backends_list),
        "active_jobs_count": len(active_jobs),
        "stale_needs_input_count": stale_needs_input_count,
        "guardrail_catches_total": g_count,
        "model_alert_count": model_alert_count,
        "optimize_count": opt_count,
        "issues": issues,
        "advisories": advisory_chips,
        "pool_health": pool_health,
    }


def collect_dashboard_snapshot(
    *,
    window: str = "all",
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    limit_events: int = 500,
) -> dict[str, Any]:
    """Build complete JSON snapshot for all dashboard views (including local Plugins Center)."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    ldir = log_dir or job_store.LOG_DIR
    st_root = _derive_state_root(state_dir)
    win = window if window in ("today", "7d", "all") else "all"

    audit_path = audit.resolve_audit_path(sdir)
    raw_events, skipped_lines = audit.read_audit_events(audit_path)
    cfg_path = (config_dir / "config.json") if config_dir is not None else None
    cfg = ui_control._load_config_at(cfg_path)
    stats = audit.compute_stats_from_events(
        raw_events,
        audit_path=audit_path,
        window=win,
        skipped_lines=skipped_lines,
        user_config=cfg,
    )
    cutoff = audit._window_cutoff(win, time.time())
    if cutoff is None:
        windowed_events = raw_events
    else:
        windowed_events = []
        for ev in raw_events:
            try:
                ev_ts = float(ev.get("ts") or 0)
            except (TypeError, ValueError):
                ev_ts = 0.0
            if ev_ts >= cutoff:
                windowed_events.append(ev)
    import routing_scores as _rs

    recent_events = [ev for ev in reversed(windowed_events[-limit_events:]) if ev.get("event") != "council"]
    for ev in recent_events:
        ev["cache_hit_pct"] = _cache_hit_pct(ev)
        ev["target_key"] = _rs.make_target_key(
            str(ev.get("backend") or ""),
            str(ev.get("model") or ""),
            group_id=ev.get("group_id"),
        )

    b_summary = budget.get_budget_summary(
        cfg,
        cwd=cwd or os.getcwd(),
        budget_path=budget.resolve_budget_path(sdir),
    )

    try:
        all_jobs = jobs.job_status(None)
        if not isinstance(all_jobs, list):
            all_jobs = []
    except Exception:
        all_jobs = []

    breaker = _safe_read_json(sdir / "breaker.json")
    rounds = _safe_read_json(sdir / "rounds.json")

    import catalog as _catalog

    discovered = [b.to_dict() for b in backends.discover_backends()]
    worker_billing_map: dict[str, str] = {}
    for b in discovered:
        b["cold_start_note"] = backends.COLD_START_NOTES.get(b["name"], "")
        b["ro_guard_tier"] = backends.READ_ONLY_GUARD_TIERS.get(b["name"], "post_run_audit")
        b["billing"] = _catalog.get_worker_billing(
            b["name"],
            b.get("default_worker_model") or b.get("default_fast_model"),
            cfg,
        )
        worker_billing_map[b["name"]] = b["billing"]
        b["status"] = (
            "ready"
            if b["available"] and b.get("default_worker_model")
            else ("unbound" if b["available"] else "missing")
        )

    pools = {
        "worker": role_pool.get_role_pool("worker", cfg),
        "fast": role_pool.get_role_pool("fast", cfg),
        "review_pool": role_pool.get_role_pool("review_pool", cfg),
    }

    attribution = audit.compute_attribution_from_events(raw_events, window=win)
    active_target_keys: set[str] = set()
    for _rk in ("worker", "review_pool", "fast"):
        for _ent in pools.get(_rk) or []:
            if isinstance(_ent, dict):
                active_target_keys.add(role_pool.candidate_target_key(_ent))
    scores_rows = _rs.list_scores(state_dir=sdir, user_config=cfg)
    for _sr in scores_rows:
        _sr["in_active_pool"] = str(_sr.get("target_key") or "") in active_target_keys
    feedback_applied = _read_feedback_applied(sdir)
    breakdowns = _compute_breakdowns(windowed_events)
    avail_candidates = _collect_available_candidates(cfg, discovered, pools)
    raw_demotion = str((cfg.get("fallback") or {}).get("quality_demotion") or "off").strip().lower()
    routing_prefs = {
        "quality_demotion": raw_demotion if raw_demotion in ("off", "warn", "auto_same_tier") else "off",
        "local_learning": bool((cfg.get("telemetry") or {}).get("local_learning", True)),
        "reference_brain_model": str(cfg.get("reference_brain_model") or ""),
    }
    obs_by_tk = {
        str(r.get("target_key") or ""): r.get("resolved_model_observable")
        for r in scores_rows
        if r.get("resolved_model_observable") is not None
    }
    rg_rows = []
    for gid, gdef in sorted(role_pool.get_route_groups(cfg).items()):
        gtk = role_pool.candidate_target_key(gdef)
        row = dict(gdef)
        row["target_key"] = gtk
        row["billing"] = _catalog.get_worker_billing(gdef["backend"], gdef["model"], cfg, group_id=gid)
        row["resolved_model_observable"] = obs_by_tk.get(gtk)
        rg_rows.append(row)
    fb_warnings = role_pool.audit_fallback_readiness(cfg, state_dir=sdir)
    import routing_attribution as _ra

    slo_rows = routing_slos.compute_slo_rows(
        user_config=cfg,
        pools=pools,
        state_dir=sdir,
        events=raw_events,
        feedback_map=feedback_applied,
    )
    anomalies = _ra.analyze_anomalies(
        user_config=cfg,
        pools=pools,
        state_dir=sdir,
        events=raw_events,
        feedback_map=feedback_applied,
        slo_rows=slo_rows,
    )
    # Attach highest-priority matching anomaly summary onto each SLO row
    for _row in slo_rows:
        _rtk = str(_row.get("target_key") or "")
        _rsc = str(_row.get("scene") or "")
        matched_a = next(
            (
                a
                for a in anomalies
                if _rtk in (a.get("target_keys") or [])
                and (not a.get("scenes") or _rsc in (a.get("scenes") or []))
            ),
            None,
        )
        if matched_a is not None:
            _row["anomaly"] = {
                "marker": matched_a.get("marker"),
                "confidence": matched_a.get("confidence"),
                "summary_en": matched_a.get("summary_en"),
                "summary_zh": matched_a.get("summary_zh"),
                "suggested_next_step_en": matched_a.get("suggested_next_step_en"),
                "suggested_next_step_zh": matched_a.get("suggested_next_step_zh"),
                "optimizer_gate": matched_a.get("optimizer_gate"),
            }
    opt_plan = ui_control.compute_optimize_plan(
        cwd=cwd,
        state_dir=sdir,
        config_path=cfg_path,
        slo_rows=slo_rows,
        anomalies=anomalies,
    )
    opt_history = ui_control.get_optimization_history_from_ui(
        limit=30,
        state_dir=sdir,
        config_path=cfg_path,
    )
    plugins_center = _collect_plugins_snapshot(
        config_dir=config_dir,
        state_root=st_root,
        scores_rows=scores_rows,
    )
    fingerprint_snap = _collect_fingerprint_snapshot(
        plugins_center=plugins_center,
        state_dir=sdir,
    )
    verdict = compute_overview_verdict(
        stats=stats,
        budget_summary=b_summary,
        jobs_list=all_jobs,
        backends_list=discovered,
        pools=pools,
        scores_rows=scores_rows,
        fallback_warnings=fb_warnings,
        slo_rows=slo_rows,
        user_config=cfg,
        optimize_plan=opt_plan,
        fingerprint_snapshot=fingerprint_snap,
    )
    return {
        "window": win,
        "stats": stats,
        "attribution": attribution,
        "billing": {
            "brain": _catalog.get_brain_billing(cfg),
            "workers": worker_billing_map,
        },
        "budget": b_summary,
        "jobs": all_jobs,
        "events": recent_events,
        "total_events": len(windowed_events),
        "traces": _list_trace_files(ldir),
        "backends": discovered,
        "role_pool": pools,
        "route_groups": rg_rows,
        "peers": __import__("peer_offload").collect_peers_ui_summary(user_config=cfg),
        "council_runs": __import__("ui_polish").collect_council_runs(windowed_events, limit=20),
        "host_status": __import__("ui_polish").collect_host_status(cwd=cwd, config_dir=config_dir),
        "storage_stats": __import__("ui_polish").collect_storage_stats(state_dir=sdir, log_dir=ldir, config_path=cfg_path),
        "session_hygiene": __import__("session_hygiene").build_ui_snapshot(user_config=cfg, state_root=sdir),
        "fingerprint": fingerprint_snap,
        "scores": scores_rows,
        "slo_rows": slo_rows,
        "anomalies": anomalies,
        "routing_pins": opt_plan.get("routing_pins") or {},
        "optimization_history": opt_history,
        "feedback_applied": feedback_applied,
        "breakdowns": breakdowns,
        "routing_prefs": routing_prefs,
        "available_candidates": avail_candidates,
        "fallback_warnings": fb_warnings,
        "verdict": verdict,
        "scenes": scenes.list_scenes_summary(cwd),
        "guardrails": {
            "breaker": breaker,
            "rounds": rounds,
            "state_dir": str(sdir),
            "audit_path": str(audit_path),
            "budget_path": str(budget.resolve_budget_path(sdir)),
        },
        "snippets": backends.generate_mcp_snippets(LAUNCH_ROOT),
        "plugins_center": plugins_center,
        "update": update_check.check_update_status(
            running_version=update_check.read_disk_plugin_version(LAUNCH_ROOT) or ui_template_version(),
            launch_root=LAUNCH_ROOT,
            state_dir=sdir,
            config=cfg,
            trigger_async="thread",
        ),
        "ui_service": {
            **ui_control.get_ui_prefs(cfg),
            "pid": os.getpid(),
            "running": True,
        },
    }


def reset_guardrail_state(
    target: str,
    *,
    state_dir: pathlib.Path | None = None,
    scope: str = "today",
) -> dict[str, Any]:
    """Reset breaker.json, rounds.json, or budget.json safely."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    if target == "breaker":
        bf = sdir / "breaker.json"
        if bf.exists():
            bf.unlink()
        return {"ok": True, "target": "breaker", "cleared": True}
    if target == "rounds":
        rf = sdir / "rounds.json"
        if rf.exists():
            rf.unlink()
        return {"ok": True, "target": "rounds", "cleared": True}
    if target == "budget":
        return budget.reset_budget(scope=scope, budget_path=budget.resolve_budget_path(sdir))
    raise ValueError(f"Unknown reset target: {target!r}")


