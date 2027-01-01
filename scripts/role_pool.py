#!/usr/bin/env python3
"""Role pools, outage-only fallback classification, and the choice-first setup wizard (agent-offload v1.3).

100% stdlib. Fallback is restricted to external availability outages — timeouts, task failures,
read-only violations, circuit-breaker trips, and auth/config errors NEVER escalate to another model.
Forbidden/flagship models are stripped from every pool so fallback can never reach a flagship.
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import acp_client  # noqa: E402
import backends  # noqa: E402
import catalog  # noqa: E402
import routing_scores  # noqa: E402
from i18n import t  # noqa: E402

ROLE_NAMES = ("worker", "fast", "review_pool")
_REVIEW_SCENES: frozenset[str] = frozenset({"review-diff", "check-plan", "independent-plan"})
_GROUP_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
_VALID_CAPABILITY_BANDS = ("fast", "read", "exec", "strong_review")
_VALID_DEMOTION_MODES = ("off", "warn", "auto_same_tier")


def role_for_scene(scene: str | None, user_config: dict[str, Any] | None = None) -> str:
    """Canonical SSOT mapping a scene name to its target ``role_pool`` key.

    ``fast`` -> ``"fast"``; review/plan scenes -> ``"review_pool"`` when
    non-empty (otherwise falls back to ``"worker"``); all other scenes -> ``"worker"``.
    """
    key = (scene or "").strip().lower().split("@", 1)[0]
    if key == "fast":
        return "fast"
    if key in _REVIEW_SCENES and get_role_pool("review_pool", user_config):
        return "review_pool"
    return "worker"


def scene_belongs_to_pool(
    scene: str | None,
    role_key: str,
    user_config: dict[str, Any] | None = None,
) -> bool:
    """Return True iff `scene` is owned by `role_key` under `user_config`."""
    return role_for_scene(scene, user_config) == (role_key or "").strip().lower()


def get_routing_pins(
    user_config: dict[str, Any] | None = None,
    forbidden: tuple[str, ...] | None = None,
) -> dict[str, dict[str, Any]]:
    """Parse and safety-filter top-level ``routing_pins`` (`scene -> candidate`) from config."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = cfg.get("routing_pins")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for sc, val in raw.items():
        clean_sc = str(sc or "").strip().lower().split("@", 1)[0]
        if not clean_sc or not val:
            continue
        safe, _skipped = filter_safe_pool_entries([val], forbidden=forbidden, user_config=cfg)
        if safe:
            out[clean_sc] = safe[0]
    return out

# Single shared outage needle table with routing_scores.classify_signal (#173).
_OUTAGE_PATTERNS: tuple[tuple[str, str], ...] = routing_scores._OUTAGE_NEEDLES


def _entry(backend: str, model: str, billing: str | None = None) -> dict[str, str]:
    out = {"backend": backend.strip(), "model": model.strip()}
    if billing:
        norm = catalog.normalize_billing_mode(billing, default="")
        if norm:
            out["billing"] = norm
    return out


def _label(entry: dict[str, str]) -> str:
    return f"{entry['backend']}:{entry['model']}"


def get_route_groups(user_config: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Parse and validate top-level ``route_groups`` map from ``config.json``."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = cfg.get("route_groups")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for gid, spec in raw.items():
        clean_id = str(gid or "").strip()
        if not clean_id or not _GROUP_ID_RE.match(clean_id) or not isinstance(spec, dict):
            continue
        backend = str(spec.get("backend") or "").strip().lower()
        model = str(spec.get("model") or "").strip()
        if not backend or not model:
            continue
        band = str(spec.get("capability_band") or "read").strip().lower()
        if band not in _VALID_CAPABILITY_BANDS:
            band = "read"
        raw_sticky = spec.get("cache_sticky", "unknown")
        if isinstance(raw_sticky, bool):
            cache_sticky: bool | str = raw_sticky
        else:
            cache_sticky = "unknown"
        raw_flagship = spec.get("may_route_to_flagship", "unknown")
        if isinstance(raw_flagship, bool):
            may_flagship: bool | str = raw_flagship
        else:
            may_flagship = "unknown"
        raw_fam = spec.get("family_hint", "unknown")
        if isinstance(raw_fam, list):
            family_hint: list[str] | str = [str(f).strip().lower() for f in raw_fam if str(f).strip()]
        elif str(raw_fam or "").strip().lower() == "mixed":
            family_hint = "mixed"
        else:
            family_hint = "unknown"
        bcfg_map = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}
        bcfg_cur = bcfg_map.get(backend) if isinstance(bcfg_map.get(backend), dict) else {}
        eff_base_url = str(spec.get("base_url") or bcfg_cur.get("base_url") or "").strip()
        entry: dict[str, Any] = {
            "kind": "route_group",
            "group_id": clean_id,
            "backend": backend,
            "model": model,
            "base_url": eff_base_url,
            "capability_band": band,
            "quota_pool": str(spec.get("quota_pool") or "").strip(),
            "handles_failover": bool(spec.get("handles_failover", False)),
            "cache_sticky": cache_sticky,
            "family_hint": family_hint,
            "may_route_to_flagship": may_flagship,
            "allow_flagship_route_group": bool(spec.get("allow_flagship_route_group", False)),
        }
        raw_b = spec.get("billing")
        if isinstance(raw_b, str) and raw_b.strip():
            entry["billing"] = catalog.normalize_billing_mode(raw_b)
        raw_min_to = spec.get("min_timeout_sec")
        if raw_min_to is not None and not isinstance(raw_min_to, bool):
            try:
                mt = int(raw_min_to)
                if 15 <= mt <= 1800:
                    entry["min_timeout_sec"] = mt
            except (TypeError, ValueError):
                pass
        out[clean_id] = entry
    return out


def parse_pool_spec(
    raw: str | dict | list,
    *,
    user_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Normalize pool specs to ordered, de-duplicated entries (supports ``group:<id>`` refs)."""
    items: list[Any]
    if raw is None:
        return []
    if isinstance(raw, (str, dict)):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []

    route_groups = get_route_groups(user_config)
    import peer_offload as _po

    remote_peers = _po.get_remote_peers(user_config)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        if isinstance(item, str) and item.strip().startswith("peer:"):
            rest = item.strip()[len("peer:") :].strip()
            pid_raw, _, mod_override = rest.partition("/")
            pid = pid_raw.strip().lower()
            pcfg = remote_peers.get(pid)
            if not pcfg:
                continue
            mod = mod_override.strip() or str(pcfg.get("default_model") or pid)
            pkey = ("peer", f"{pid}/{mod}")
            if pkey in seen:
                continue
            seen.add(pkey)
            out.append(
                {
                    "kind": "peer",
                    "peer_id": pid,
                    "backend": "remote",
                    "model": f"{pid}/{mod}" if mod != pid else pid,
                    "peer_model": mod_override.strip() or str(pcfg.get("default_model") or ""),
                    "base_url": str(pcfg.get("url") or ""),
                    "capability_band": str(pcfg.get("capability_band") or "read"),
                    "billing": str(pcfg.get("billing") or "subscription"),
                }
            )
            continue
        if isinstance(item, str) and item.strip().startswith("group:"):
            gid = item.strip()[len("group:") :].strip()
            gdef = route_groups.get(gid)
            if not gdef:
                continue
            gkey = ("group", gid)
            if gkey in seen:
                continue
            seen.add(gkey)
            out.append(dict(gdef))
            continue

        backend = ""
        model = ""
        billing: str | None = None
        if isinstance(item, dict):
            if str(item.get("kind") or "").strip().lower() == "route_group":
                gid = str(item.get("group_id") or "").strip()
                if gid in route_groups:
                    gkey = ("group", gid)
                    if gkey not in seen:
                        seen.add(gkey)
                        out.append(dict(route_groups[gid]))
                    continue
            backend = str(item.get("backend") or "").strip()
            model = str(item.get("model") or "").strip()
            raw_b = item.get("billing")
            if isinstance(raw_b, str) and raw_b.strip():
                billing = catalog.normalize_billing_mode(raw_b)
        elif isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            sep = ":" if ":" in text else ("=" if "=" in text else "")
            if not sep:
                continue
            backend, _, model = text.partition(sep)
            backend, model = backend.strip(), model.strip()
        else:
            continue
        if not backend or not model:
            continue
        key = (backend, model)
        if key in seen:
            continue
        seen.add(key)
        ent = _entry(backend, model, billing)
        ent["kind"] = "model"
        ent["capability_band"] = catalog.infer_capability_band(model, user_config=user_config)
        out.append(ent)
    return out


def filter_safe_pool_entries(
    entries, *, forbidden=None, user_config: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Strip forbidden/flagship entries, unapproved flagship route groups, and uncontrolled ACP agents."""
    safe: list[dict[str, Any]] = []
    skipped: list[str] = []
    cfg_cache: dict[str, Any] | None = user_config if isinstance(user_config, dict) else None
    parsed = entries if _looks_parsed(entries) else parse_pool_spec(entries, user_config=user_config)
    for entry in parsed:
        backend_name = str(entry["backend"])
        model = str(entry.get("model") or "")
        forbidden_hit, _rule = backends.is_forbidden_model(model, forbidden)
        if forbidden_hit:
            skipped.append(_label(entry))
            continue
        if entry.get("kind") == "route_group":
            if entry.get("may_route_to_flagship") is True and not entry.get("allow_flagship_route_group"):
                skipped.append(f"group:{entry.get('group_id')}")
                continue
        if backend_name == "acp":
            if cfg_cache is None:
                cfg_cache = backends.load_user_config()
            spec, _exe = acp_client.resolve_acp_agent(user_config=cfg_cache, allow_none_control=False)
            if spec is None or spec.model_control == "none":
                skipped.append(_label(entry))
                continue
        entry_out: dict[str, Any] = dict(entry)
        entry_out["backend"] = backend_name
        entry_out["model"] = model
        if entry.get("billing"):
            entry_out["billing"] = catalog.normalize_billing_mode(entry.get("billing"))
        safe.append(entry_out)
    return safe, skipped


def _looks_parsed(entries) -> bool:
    return isinstance(entries, list) and all(isinstance(e, dict) and "backend" in e and "model" in e for e in entries)


def get_role_pool(
    role: str, user_config: dict | None = None, *, forbidden=None
) -> list[dict[str, Any]]:
    """Read ``role_pool.<role>`` preserving primary -> backup order, minus forbidden entries."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = (cfg.get("role_pool") or {}).get(role, []) if isinstance(cfg.get("role_pool"), dict) else []
    safe, _skipped = filter_safe_pool_entries(raw or [], forbidden=forbidden, user_config=cfg)
    return safe


def get_fallback_config(user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize declarative ``fallback`` settings from ``config.json``."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = cfg.get("fallback")
    fb = raw if isinstance(raw, dict) else {}
    demotion = str(fb.get("quality_demotion") or "warn").strip().lower()
    if demotion not in _VALID_DEMOTION_MODES:
        demotion = "warn"
    return {
        "max_attempts": max(1, min(6, int(fb.get("max_attempts", 3) or 3))),
        "max_total_wall_ms": max(10_000, int(fb.get("max_total_wall_ms", 180_000) or 180_000)),
        "outage_cooldown_sec": max(0.0, float(fb.get("outage_cooldown_sec", 120.0))),
        "rate_limit_cooldown_sec": max(0.0, float(fb.get("rate_limit_cooldown_sec", 30.0))),
        "quality_demotion": demotion,
    }


def should_respect_cooldown(user_config: dict[str, Any] | None = None) -> bool:
    """Return True unless outage cooldown is explicitly disabled in fallback config."""
    fb = user_config.get("fallback") if isinstance(user_config, dict) else None
    if not isinstance(fb, dict):
        return True
    if fb.get("respect_cooldown") is False:
        return False
    if "outage_cooldown_sec" in fb:
        try:
            if float(fb["outage_cooldown_sec"]) <= 0.0:
                return False
        except (TypeError, ValueError):
            pass
    return True


def candidate_target_key(cand: dict[str, Any]) -> str:
    if cand.get("kind") == "peer" or cand.get("peer_id"):
        return routing_scores.make_target_key(
            "remote",
            str(cand.get("peer_model") or cand.get("model") or "default"),
            peer_id=str(cand.get("peer_id") or "") or None,
        )
    return routing_scores.make_target_key(
        str(cand.get("backend") or ""),
        str(cand.get("model") or ""),
        group_id=str(cand.get("group_id") or "") or None,
    )


def get_active_target_keys(user_config: dict[str, Any] | None = None) -> set[str]:
    """Return the set of routing_scores target_keys that routing can still use.

    These are the route_groups, the role_pool entries and, for each role without
    a pool, the ``backends.<name>`` models that role falls back to.
    """
    cfg = user_config if isinstance(user_config, dict) else {}
    active: set[str] = set()
    for gdef in get_route_groups(cfg).values():
        tk = candidate_target_key(gdef)
        if tk:
            active.add(tk)
    fallback_keys: set[str] = set()
    for role in ROLE_NAMES:
        entries = get_role_pool(role, cfg)
        if not entries:
            # Reviews without a review_pool run on the worker models.
            fallback_keys.add("fast_model" if role == "fast" else "worker_model")
        for cand in entries:
            tk = candidate_target_key(cand)
            if tk:
                active.add(tk)
    if fallback_keys:
        bmap = cfg.get("backends")
        if isinstance(bmap, dict):
            for bname, bcfg in bmap.items():
                if not isinstance(bcfg, dict):
                    continue
                for mk in sorted(fallback_keys):
                    mval = str(bcfg.get(mk) or "").strip()
                    if mval:
                        tk = routing_scores.make_target_key(str(bname), mval)
                        if tk:
                            active.add(tk)
    return active


def should_skip_same_gateway(
    failed_cand: dict[str, Any],
    next_cand: dict[str, Any],
    user_config: dict[str, Any] | None = None,
) -> bool:
    """When a failed route_group has ``handles_failover=True``, skip same-(backend, base_url) candidates."""
    if not failed_cand.get("handles_failover"):
        return False
    b1 = str(failed_cand.get("backend") or "").strip().lower()
    b2 = str(next_cand.get("backend") or "").strip().lower()
    if not b1 or b1 != b2:
        return False
    u1 = _resolve_candidate_base_url(failed_cand, user_config)
    u2 = _resolve_candidate_base_url(next_cand, user_config)
    return bool(u1) and u1 == u2


def _resolve_candidate_base_url(cand: dict[str, Any], user_config: dict[str, Any] | None = None) -> str:
    direct = str(cand.get("base_url") or "").strip().rstrip("/").lower()
    if direct:
        return direct
    if isinstance(user_config, dict):
        bname = str(cand.get("backend") or "").strip().lower()
        bcfg = (user_config.get("backends") or {}).get(bname)
        if isinstance(bcfg, dict):
            return str(bcfg.get("base_url") or "").strip().rstrip("/").lower()
    return ""


def select_fallback_candidates(
    pool: list[dict[str, Any]],
    *,
    scene: str,
    requires_tools: bool = True,
    state_dir: Any = None,
    user_config: dict[str, Any] | None = None,
    respect_cooldown: bool = True,
    now: float | None = None,
) -> tuple[list[dict[str, Any]], list[str], str]:
    """Filter & order pool candidates per §5 (scene floor, tool floor, breakers, cooldowns, optional demotion).

    Pure read-only selector: NEVER writes to disk. Canary/demotion counters are returned
    via candidate metadata (`_demoted_primary_key` / `_is_canary_run`) for post-dispatch update.
    """
    fb_cfg = get_fallback_config(user_config)
    eligible: list[dict[str, Any]] = []
    skipped_notes: list[str] = []
    now_ts = time.time() if now is None else float(now)

    # #296: Prepend explicit `routing_pins.<scene>` ahead of pool (retaining remaining pool backups to avoid SPOF).
    effective_pool = list(pool)
    pins = get_routing_pins(user_config)
    clean_scene = (scene or "").strip().lower().split("@", 1)[0]
    pinned = pins.get(clean_scene)
    pin_tk = ""
    if pinned:
        pin_tk = candidate_target_key(pinned)
        effective_pool = [pinned] + [c for c in effective_pool if candidate_target_key(c) != pin_tk]

    for idx, cand in enumerate(effective_pool):
        bname = str(cand.get("backend") or "").strip().lower()
        explicit_band = cand.get("capability_band") if cand.get("kind") == "route_group" else None
        inferred_band = catalog.infer_capability_band(cand.get("model"), user_config=user_config)
        band = str(explicit_band or cand.get("capability_band") or inferred_band)
        if requires_tools and bname == "api":
            skipped_notes.append(f"{_label(cand)}: api_requires_tools")
            continue
        # Enforce scene floor against known/declared bands; never falsely drop unknown custom models.
        ov = catalog.get_model_override(cand.get("model"), user_config)
        is_known_or_group = (
            cand.get("kind") == "route_group"
            or bool(cand.get("capability_band"))
            or bool(ov.get("capability_band"))
            or bool(catalog.lookup_model(str(cand.get("model") or ""), user_config=user_config).get("known"))
        )
        if idx > 0 and is_known_or_group and not routing_scores.band_satisfies_scene(band, scene):
            skipped_notes.append(f"{_label(cand)}: band_below_floor({band}<{routing_scores.scene_min_band(scene)})")
            continue
        tk = candidate_target_key(cand)
        cand_url = _resolve_candidate_base_url(cand, user_config)
        # Persistent flagship-leak circuit breaker is ALWAYS enforced (regardless of respect_cooldown).
        leak_blocked, leak_reason = routing_scores.is_flagship_leak_blocked(
            tk, backend=bname, base_url=cand_url, state_dir=state_dir, now=now_ts
        )
        if leak_blocked:
            skipped_notes.append(f"{tk}: flagship_leak_breaker({leak_reason})")
            continue
        if respect_cooldown:
            in_cd, rem, cd_reason = routing_scores.is_in_cooldown(tk, state_dir=state_dir, now=now_ts)
            if in_cd:
                skipped_notes.append(f"{tk}: cooldown({cd_reason}, {rem:.0f}s)")
                continue
        c_copy = dict(cand)
        c_copy["capability_band"] = band
        c_copy["target_key"] = tk
        if cand_url and not c_copy.get("base_url"):
            c_copy["base_url"] = cand_url
        eligible.append(c_copy)

    pin_active = bool(pin_tk and eligible and eligible[0].get("target_key") == pin_tk)

    # Issue #162: On multi-turn tool scenes, soft-deprioritize explicit `cache_sticky is False`
    # route_groups behind direct models or cache-sticky targets (never override an explicit scene pin).
    if not pin_active and requires_tools and len(eligible) >= 2:
        sticky_or_unknown = [c for c in eligible if c.get("cache_sticky") is not False]
        non_sticky = [c for c in eligible if c.get("cache_sticky") is False]
        if sticky_or_unknown and non_sticky:
            eligible = sticky_or_unknown + non_sticky

    demoted_tag = ""
    # #296: Explicit scene pins and delegated route_groups (`group:*`) are NEVER silently
    # auto-demoted or swapped by AO's legacy Beta quality heuristic.
    if not pin_active and fb_cfg["quality_demotion"] == "auto_same_tier" and len(eligible) >= 2 and eligible[0].get("kind") != "route_group":
        prim = eligible[0]
        p_sc = routing_scores.get_score(
            prim["target_key"], scene, capability_band=prim["capability_band"], state_dir=state_dir, user_config=user_config, now=now_ts
        )
        if p_sc["band"] == "degraded":
            dem_skips = int(p_sc.get("demoted_skips") or 0)
            dem_since = float(p_sc.get("demoted_since_ts") or 0.0)
            is_canary = (dem_skips >= 10) or (dem_since > 0.0 and (now_ts - dem_since) >= 7.0 * 86400.0)
            if is_canary:
                eligible[0]["_is_canary_run"] = True
            else:
                for b_idx in range(1, len(eligible)):
                    bak = eligible[b_idx]
                    if bak.get("kind") == "route_group":
                        continue
                    if not routing_scores.band_satisfies_scene(bak["capability_band"], scene):
                        continue
                    b_sc = routing_scores.get_score(
                        bak["target_key"], scene, capability_band=bak["capability_band"], state_dir=state_dir, user_config=user_config, now=now_ts
                    )
                    if b_sc["score"] >= 65.0 and (b_sc["n_eff"] >= 2.0 or p_sc["score"] < 40.0):
                        eligible[0], eligible[b_idx] = eligible[b_idx], eligible[0]
                        eligible[0]["_demoted_primary_key"] = prim["target_key"]
                        demoted_tag = (
                            f"[DEMOTED: {prim['target_key']}({int(round(p_sc['score']))}) -> "
                            f"{bak['target_key']}({int(round(b_sc['score']))})]"
                        )
                        break
    elif fb_cfg["quality_demotion"] == "warn" and eligible:
        prim = eligible[0]
        p_sc = routing_scores.get_score(
            prim["target_key"],
            scene,
            capability_band=prim["capability_band"],
            state_dir=state_dir,
            user_config=user_config,
            now=now_ts,
        )
        if p_sc["band"] == "degraded":
            warn_msg = (
                f"[QUALITY_WARN: {prim['target_key']} scene={scene} "
                f"score={int(round(p_sc['score']))} n_eff={float(p_sc.get('n_eff') or 0.0):.1f}; "
                "offload.py tune | fallback.quality_demotion=auto_same_tier]"
            )
            demoted_tag = warn_msg
            skipped_notes.append(warn_msg)

    return eligible[: fb_cfg["max_attempts"]], skipped_notes, demoted_tag


_GATEWAY_GROUP_ALIAS_RE = re.compile(r"(?:^|/)(?:group/[^/\s]+|auto)$|^litellm/", re.IGNORECASE)


def is_gateway_group_alias(model: str | None) -> bool:
    """Return True if `model` looks like a proxy/gateway route-group alias (*/group/*, */auto, litellm/*)."""
    return bool(_GATEWAY_GROUP_ALIAS_RE.search(str(model or "").strip()))


def detect_unmigrated_group_aliases(user_config: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Find bare proxy route-group aliases in `backends` / `role_pool` not yet registered in `route_groups`."""
    cfg = user_config if isinstance(user_config, dict) else {}
    registered = {
        (str(g.get("backend") or "").strip().lower(), str(g.get("model") or "").strip().lower())
        for g in get_route_groups(cfg).values()
    }
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    bmap = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}
    for bname, bcfg in bmap.items():
        if not isinstance(bcfg, dict):
            continue
        bk = str(bname).strip().lower()
        for mkey in ("worker_model", "fast_model", "model"):
            mval = str(bcfg.get(mkey) or "").strip()
            if not mval or not is_gateway_group_alias(mval):
                continue
            pair = (bk, mval.lower())
            if pair not in registered and pair not in seen:
                seen.add(pair)
                slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", f"{bk}-{mval.rsplit('/', 1)[-1]}").strip("-")[:48]
                found.append({"backend": bk, "model": mval, "source": f"backends.{bk}.{mkey}", "suggested_group_id": slug})
    for role in ROLE_NAMES:
        for entry in get_role_pool(role, cfg):
            if entry.get("kind") == "route_group":
                continue
            bk = str(entry.get("backend") or "").strip().lower()
            mval = str(entry.get("model") or "").strip()
            if not mval or not is_gateway_group_alias(mval):
                continue
            pair = (bk, mval.lower())
            if pair not in registered and pair not in seen:
                seen.add(pair)
                slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", f"{bk}-{mval.rsplit('/', 1)[-1]}").strip("-")[:48]
                found.append({"backend": bk, "model": mval, "source": f"role_pool.{role}", "suggested_group_id": slug})
    return found


def build_route_group_migration(user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a non-destructive migration adding `route_groups` for unmigrated gateway aliases."""
    import copy

    cfg = copy.deepcopy(user_config) if isinstance(user_config, dict) else {}
    unmigrated = detect_unmigrated_group_aliases(cfg)
    if not unmigrated:
        return {"config": cfg, "added": [], "rewrites": []}

    rg_map = dict(cfg.get("route_groups")) if isinstance(cfg.get("route_groups"), dict) else {}
    pair_to_gid: dict[tuple[str, str], str] = {}
    for gid, gdef in get_route_groups(cfg).items():
        pair_to_gid[(gdef["backend"], gdef["model"].lower())] = gid

    added: list[dict[str, Any]] = []
    for item in unmigrated:
        bk = str(item.get("backend") or "").strip().lower()
        model = str(item.get("model") or "").strip()
        pair = (bk, model.lower())
        if pair in pair_to_gid:
            continue
        base_gid = str(item.get("suggested_group_id") or f"{bk}-group").strip()
        if not _GROUP_ID_RE.match(base_gid):
            base_gid = re.sub(r"[^a-zA-Z0-9._-]+", "-", base_gid).strip("-")[:64] or "group-1"
        gid = base_gid
        suffix = 2
        while gid in rg_map:
            gid = f"{base_gid[:58]}-{suffix}"
            suffix += 1
        band = catalog.infer_capability_band(model, user_config=cfg)
        if band not in _VALID_CAPABILITY_BANDS:
            band = "read"
        rg_map[gid] = {
            "backend": bk,
            "model": model,
            "capability_band": band,
        }
        pair_to_gid[pair] = gid
        added.append({"group_id": gid, "backend": bk, "model": model, "capability_band": band})

    cfg["route_groups"] = rg_map

    rewrites: list[dict[str, str]] = []
    raw_pools = cfg.get("role_pool")
    if isinstance(raw_pools, dict):
        new_pools = dict(raw_pools)
        for role in ROLE_NAMES:
            entries = raw_pools.get(role)
            if not isinstance(entries, list):
                continue
            updated: list[Any] = []
            for ent in entries:
                b_ent, m_ent = "", ""
                if isinstance(ent, str) and not ent.strip().startswith("group:"):
                    sep = ":" if ":" in ent else ("=" if "=" in ent else "")
                    if sep:
                        b_ent, _, m_ent = ent.strip().partition(sep)
                elif isinstance(ent, dict) and str(ent.get("kind") or "").lower() != "route_group":
                    b_ent = str(ent.get("backend") or "")
                    m_ent = str(ent.get("model") or "")
                gid = pair_to_gid.get((b_ent.strip().lower(), m_ent.strip().lower()))
                if gid:
                    ref = f"group:{gid}"
                    updated.append(ref)
                    rewrites.append({"role": role, "from": f"{b_ent.strip().lower()}:{m_ent.strip()}", "to": ref})
                else:
                    updated.append(ent)
            new_pools[role] = updated
        cfg["role_pool"] = new_pools

    return {"config": cfg, "added": added, "rewrites": rewrites}


def audit_fallback_readiness(
    user_config: dict[str, Any] | None = None,
    *,
    state_dir: Any = None,
) -> list[dict[str, str]]:
    """Return SPOF, empty-pool, shared-quota, breaker, and route_group safety warnings for ``doctor`` / ``inventory`` (§4.2/§5.3)."""
    cfg = user_config if isinstance(user_config, dict) else {}
    warnings: list[dict[str, str]] = []
    groups = get_route_groups(cfg)
    for gid, gdef in groups.items():
        if gdef.get("cache_sticky") != True:  # noqa: E712
            warnings.append(
                {
                    "code": "route_group_cache_sticky",
                    "target": f"group:{gid}",
                    "message": f"route_group `{gid}` has cache_sticky={gdef.get('cache_sticky')!r}; multi-turn tool scenes may thrash KV cache.",
                }
            )
        if gdef.get("may_route_to_flagship") == "unknown":
            warnings.append(
                {
                    "code": "route_group_flagship_unknown",
                    "target": f"group:{gid}",
                    "message": f"route_group `{gid}` has may_route_to_flagship='unknown'; declare true/false explicitly.",
                }
            )
        if gdef.get("may_route_to_flagship") is True and gdef.get("allow_flagship_route_group"):
            warnings.append(
                {
                    "code": "route_group_flagship_allowed",
                    "target": f"group:{gid}",
                    "message": f"route_group `{gid}` has allow_flagship_route_group=true; monitor quota carefully.",
                }
            )
    raw_pools = cfg.get("role_pool") if isinstance(cfg.get("role_pool"), dict) else {}
    for role in ROLE_NAMES:
        if role == "review_pool" and "review_pool" not in raw_pools:
            continue
        pool = get_role_pool(role, cfg)
        if len(pool) == 0:
            warnings.append(
                {
                    "code": "fallback_empty_pool",
                    "target": f"role_pool.{role}",
                    "message": f"role_pool.{role} is empty (no automatic outage fallback configured).",
                }
            )
        elif len(pool) == 1:
            warnings.append(
                {
                    "code": "fallback_spof",
                    "target": f"role_pool.{role}",
                    "message": f"role_pool.{role} has only 1 candidate (single point of failure; add a cross-provider backup).",
                }
            )
        elif len(pool) >= 2:
            gws = {(e.get("backend"), _resolve_candidate_base_url(e, cfg)) for e in pool}
            if len(gws) == 1:
                warnings.append(
                    {
                        "code": "fallback_correlated_gateway",
                        "target": f"role_pool.{role}",
                        "message": f"All candidates in role_pool.{role} share the same backend/gateway; add an independent backup.",
                    }
                )
            qpools = [str(e.get("quota_pool") or "").strip().lower() for e in pool]
            if all(qpools) and len(set(qpools)) == 1:
                warnings.append(
                    {
                        "code": "fallback_shared_quota_pool",
                        "target": f"role_pool.{role}",
                        "message": f"All candidates in role_pool.{role} share quota_pool `{qpools[0]}` (correlated quota SPOF).",
                    }
                )
    if state_dir is not None:
        for brk in routing_scores.list_flagship_leak_breakers(state_dir=state_dir):
            warnings.append(
                {
                    "code": "flagship_leak_breaker_active",
                    "target": brk["target_key"],
                    "message": (
                        f"Active flagship-leak breaker on `{brk['target_key']}` "
                        f"(leaked `{brk.get('model') or 'forbidden'}`); fix upstream routing then run "
                        f"`offload.py scores unblock {brk['target_key']}`."
                    ),
                }
            )
        opaque_seen: set[str] = set()
        for row in routing_scores.list_scores(state_dir=state_dir, user_config=cfg):
            tk = str(row.get("target_key") or "")
            if tk.startswith("group:") and row.get("resolved_model_observable") is False and tk not in opaque_seen:
                opaque_seen.add(tk)
                warnings.append(
                    {
                        "code": "route_group_opaque",
                        "target": tk,
                        "message": f"`{tk}` is opaque (upstream resolved_model unverified); runtime flagship-leak/drift checks cannot observe upstream identity.",
                    }
                )
    return warnings


def native_harness_tips(
    user_config: dict[str, Any] | None = None,
    installed_backends: list[str] | None = None,
) -> list[str]:
    """Return informational native-harness affinity tips for KV cache >=90% (#162)."""
    cfg = user_config if isinstance(user_config, dict) else {}
    installed = set(installed_backends or [])
    tips: list[str] = []
    groups = get_route_groups(cfg)
    non_sticky = [gid for gid, gdef in groups.items() if gdef.get("cache_sticky") is not True]
    if non_sticky:
        tips.append(
            "Native-harness tip: match models to their native CLI harness (e.g. codex/kimi/claude) or pin a single cache_sticky=true target "
            f"for multi-turn scenes instead of non-sticky route_group(s): {', '.join(sorted(non_sticky))}."
        )
    unbound_native = [b for b in ("grok", "kimi", "codex", "claude") if b in installed]
    backends_cfg = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}
    unbound_native = [
        b for b in unbound_native
        if not (isinstance(backends_cfg.get(b), dict) and (backends_cfg[b].get("worker_model") or backends_cfg[b].get("fast_model")))
    ]
    if unbound_native:
        tips.append(
            f"Installed native CLI harness(es) available for direct KV-cache affinity: {', '.join(unbound_native)} "
            "(bind cheap models via `offload.py setup -i --write`)."
        )
    return tips


def classify_outage_error(
    error_text: str | None,
    *,
    timed_out: bool = False,
    config_error: bool = False,
    read_only_violation: bool = False,
    circuit_breaker_tripped: bool = False,
    flagship_leak_detected: bool = False,
    stall_detected: bool = False,
    cli_missing: bool = False,
    turns: int | None = None,
    total_tokens: int | None = None,
    exit_code: int | None = None,
) -> str | None:
    """Classify ONLY external availability outages as fallback-eligible (aligned 1:1 with routing_scores).

    Productive timeouts (`turns >= 1` or `total_tokens > 0`), read-only violations,
    circuit-breaker trips, flagship leaks, stalls, and auth/config errors ALWAYS return ``None``.
    Zero-progress hangs (`timed_out` + 0 turns + 0 tokens) and zero-progress CLI crashes
    (`exit_code != 0` + 0 turns + 0 tokens) are fallback-eligible outages.
    """
    if (
        read_only_violation
        or circuit_breaker_tripped
        or flagship_leak_detected
        or stall_detected
        or config_error
    ):
        return None
    if cli_missing:
        return "cli_missing"
    haystack = (error_text or "").lower()
    if haystack.strip():
        for needle in routing_scores._AUTH_CONFIG_PATTERNS:
            if needle in haystack:
                return None
        for needle in routing_scores._CONTEXT_OVERFLOW_PATTERNS:
            if needle in haystack:
                return None
        for needle, label in _OUTAGE_PATTERNS:
            if needle in haystack:
                return label
    if timed_out:
        if turns == 0 and total_tokens == 0:
            return "zero_progress_hang"
        return None
    if exit_code is not None and exit_code != 0 and turns == 0 and total_tokens == 0:
        return "cli_crash"
    return None


def probe_candidate_latency(
    backend_name: str,
    model: str,
    *,
    timeout: float = 2.0,
    probe_fn: Any = None,
) -> dict:
    """Lightweight latency ping. Never raises; times out cleanly within ``timeout`` seconds."""
    started = time.monotonic()
    sec = max(1, int(round(timeout)) or 1)
    try:
        if probe_fn is not None:
            result = probe_fn(backend_name, model, timeout=sec)
        else:
            binfo = backends.resolve_backend(backend_name)
            if binfo.name == "api":
                import api_client

                api_res = api_client.call_api_backend(
                    sys_prompt="Connectivity check. Reply with exactly: OK",
                    user_prompt="Reply with exactly: OK",
                    model=model or "",
                    cwd=os.getcwd(),
                    files=None,
                    max_chars=200,
                    timeout=sec,
                    user_config=backends.load_user_config(),
                )
                result = {
                    "ok": bool(api_res.get("ok")),
                    "duration_ms": int(api_res.get("duration_ms") or 0),
                    "error": api_res.get("config_error") or api_res.get("error"),
                }
            elif binfo.name == "acp":
                acp_res = acp_client.call_acp_backend(
                    sys_prompt="Connectivity check. Reply with exactly: OK",
                    user_prompt="Reply with exactly: OK",
                    model=model,
                    cwd=os.getcwd(),
                    trust="read",
                    access="read",
                    timeout=sec,
                    user_config=backends.load_user_config(),
                    is_forbidden_fn=backends.is_forbidden_model,
                )
                result = {
                    "ok": bool(acp_res.get("ok")),
                    "duration_ms": int(acp_res.get("duration_ms") or 0),
                    "error": acp_res.get("config_error") or acp_res.get("error"),
                }
            else:
                import subprocess

                cmd, _, _ = backends.build_backend_command(
                    binfo,
                    access="read",
                    tier="fast",
                    sys_prompt="Connectivity check. Reply with exactly: OK",
                    final_prompt="Reply with exactly: OK",
                    model=model,
                    thinking="low",
                    session_dir=backends.default_state_root() / "sessions",
                    session_id=None,
                    allow_read=False,
                    web=False,
                    fff=False,
                    context_files=False,
                    at_files=[],
                )
                env = os.environ.copy()
                env["AGENT_OFFLOAD_DEPTH"] = "1"
                env.setdefault("NO_COLOR", "1")
                proc = subprocess.run(
                    cmd,
                    cwd=os.getcwd(),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=sec,
                )
                result = {
                    "ok": proc.returncode == 0,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "error": None if proc.returncode == 0 else (proc.stderr or f"exit_code={proc.returncode}")[:200],
                }
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if result.get("ok"):
            return {"ok": True, "latency_ms": int(result.get("duration_ms") or elapsed_ms), "error": None}
        return {"ok": False, "latency_ms": None, "error": str(result.get("error") or "probe failed")}
    except Exception as exc:  # noqa: BLE001 — probe must never throw
        err = str(exc) or exc.__class__.__name__
        low = err.lower()
        if "timed out" in low or "timeout" in low:
            return {"ok": False, "latency_ms": None, "error": f"timeout after {timeout:.1f}s"}
        return {"ok": False, "latency_ms": None, "error": err}


def _est_cost(model: str) -> float | None:
    info = catalog.lookup_model(model)
    pricing = info.get("cost_per_1m") or {}
    if not pricing:
        return None
    try:
        return round(float(pricing.get("input", 0.0)) + float(pricing.get("output", 0.0)), 4)
    except (TypeError, ValueError):
        return None


def _option_from_model(index: int, backend: str, model: str, *, recommended: bool, latency_ms) -> dict[str, Any]:
    info = catalog.lookup_model(model)
    return {
        "index": index,
        "id": f"{backend}:{model}",
        "backend": backend,
        "model": model,
        "tier": info.get("tier") or "unknown",
        "family": info.get("family") or "unknown",
        "est_cost_per_1m": _est_cost(model),
        "recommended": recommended,
        "latency_ms": latency_ms,
    }


def _collect_scan_models(scans: list[dict]) -> list[tuple[str, str, str]]:
    """Return ``(backend, model, classification)`` for every model reported by scans."""
    rows: list[tuple[str, str, str]] = []
    for scan in scans or []:
        backend = str(scan.get("name") or "")
        if not backend or not scan.get("installed", True):
            continue
        recs = scan.get("recommendations") or {}
        seen: set[str] = set()
        for bucket in ("cheap", "fast", "flagship", "unclassified"):
            for model in recs.get(bucket) or []:
                if model in seen:
                    continue
                seen.add(model)
                rows.append((backend, str(model), bucket))
        for model in scan.get("models") or []:
            if model in seen:
                continue
            seen.add(model)
            rows.append((backend, str(model), backends.classify_model(str(model))))
    return rows


def build_setup_choices(
    scans: list[dict],
    installed_backends: list[str],
    user_config: dict | None = None,
    *,
    probe: bool = False,
    probe_timeout: float = 2.0,
    probe_fn: Any = None,
) -> dict:
    """Choice-first payload: flagship auto-protection plus numbered options per role."""
    cfg = user_config if isinstance(user_config, dict) else {}
    installed = [b for b in (installed_backends or []) if b]
    rows = _collect_scan_models(scans)

    detected_flagships: list[str] = []
    seen_flag: set[str] = set()
    for _backend, model, bucket in rows:
        if bucket != "flagship":
            continue
        if model not in seen_flag:
            seen_flag.add(model)
            detected_flagships.append(model)

    forbidden_rules = list(backends.get_forbidden_models())
    for flag in detected_flagships:
        low = flag.strip().lower()
        if low and low not in forbidden_rules:
            forbidden_rules.append(low)

    # --- Brain reference options (catalog flagships, deduped) ---
    current_ref = str(cfg.get("reference_brain_model") or catalog.DEFAULT_REFERENCE_BRAIN)
    ref_info = catalog.lookup_model(current_ref)
    recommended_brain = ref_info.get("canonical") or catalog.DEFAULT_REFERENCE_BRAIN
    brain_options: list[dict[str, Any]] = []
    for idx, (model_id, meta) in enumerate(
        ((m, d) for m, d in catalog.MODEL_CATALOG.items() if d.get("tier") == "brain"), start=1
    ):
        pricing = meta.get("cost_per_1m") or {}
        brain_options.append({
            "index": idx,
            "id": model_id,
            "label": model_id,
            "tier": meta.get("tier"),
            "family": meta.get("family"),
            "est_input_per_1m": pricing.get("input"),
            "est_output_per_1m": pricing.get("output"),
            "recommended": model_id == recommended_brain,
            "auto_protected": True,
        })

    # --- Worker / fast candidates from scans (non-flagship only) ---
    candidates: list[tuple[str, str]] = []
    seen_cand: set[tuple[str, str]] = set()
    for backend, model, bucket in rows:
        if bucket == "flagship" or backends.is_forbidden_model(model, tuple(forbidden_rules))[0]:
            continue
        key = (backend, model)
        if key in seen_cand:
            continue
        seen_cand.add(key)
        candidates.append(key)

    def _recommend_ids(pairs: list[tuple[str, str]], limit: int) -> list[str]:
        ids: list[str] = []
        for backend, model in pairs:
            ident = f"{backend}:{model}"
            if ident not in ids:
                ids.append(ident)
            if len(ids) >= limit:
                break
        return ids

    def _tier_of(model: str) -> str:
        return str(catalog.lookup_model(model).get("tier") or "unknown")

    def _family_of(model: str) -> str:
        return str(catalog.lookup_model(model).get("family") or "unknown")

    worker_pairs = sorted(
        candidates,
        key=lambda bm: (0 if _tier_of(bm[1]) == "worker_strong" else 1, bm[0], bm[1]),
    )
    fast_pairs = sorted(
        candidates,
        key=lambda bm: (
            0 if _tier_of(bm[1]) == "worker_fast" else (1 if _tier_of(bm[1]) in ("local",) else 2),
            0 if bm[0] in ("api",) else 1,
            bm[0],
            bm[1],
        ),
    )

    # Review pool: prefer 2 distinct families.
    review_pairs: list[tuple[str, str]] = []
    families_used: set[str] = set()
    for pair in worker_pairs:
        fam = _family_of(pair[1])
        if fam in families_used:
            continue
        families_used.add(fam)
        review_pairs.append(pair)
        if len(review_pairs) >= 2:
            break
    if len(review_pairs) < 2:
        for pair in worker_pairs:
            if pair not in review_pairs:
                review_pairs.append(pair)
            if len(review_pairs) >= 2:
                break

    def _maybe_probe(backend: str, model: str):
        if not probe:
            return None
        return probe_candidate_latency(backend, model, timeout=probe_timeout, probe_fn=probe_fn).get("latency_ms")

    def _build_role(pairs: list[tuple[str, str]], recommended_ids: list[str], *, max_options: int = 12) -> list[dict[str, Any]]:
        options = []
        for idx, (backend, model) in enumerate(pairs[:max_options], start=1):
            ident = f"{backend}:{model}"
            options.append(
                _option_from_model(
                    idx, backend, model,
                    recommended=ident in recommended_ids,
                    latency_ms=_maybe_probe(backend, model) if ident in recommended_ids else None,
                )
            )
        return options

    worker_rec = _recommend_ids(worker_pairs, 2)
    fast_rec = _recommend_ids(fast_pairs, 2)
    review_rec = _recommend_ids(review_pairs, 2)
    review_families = {_family_of(p[1]) for p in review_pairs[:2]}

    return {
        "detected_flagships": detected_flagships,
        "brain_reference": {"recommended": recommended_brain, "options": brain_options},
        "worker": {
            "recommended": worker_rec,
            "total_candidates": len(worker_pairs),
            "options": _build_role(worker_pairs, worker_rec),
        },
        "fast": {
            "recommended": fast_rec,
            "total_candidates": len(fast_pairs),
            "options": _build_role(fast_pairs, fast_rec),
        },
        "review_pool": {
            "recommended": review_rec,
            "heterogeneous": len(review_families) >= 2,
            "options": _build_role(review_pairs if review_pairs else worker_pairs, review_rec),
        },
        "installed_backends": installed,
    }


def _merge_forbidden(cfg: dict, extra: list[str]) -> None:
    current = [str(x).strip() for x in (cfg.get("forbidden_models") or []) if str(x).strip()]
    seen = {c.lower() for c in current}
    for item in extra:
        text = str(item).strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            current.append(text)
    cfg["forbidden_models"] = current


def apply_role_pool_to_config(
    cfg: dict,
    *,
    brain_model=None,
    worker_pool=None,
    fast_pool=None,
    review_pool=None,
    detected_flagships=None,
    brain_billing: str | None = None,
    worker_billing: str | None = None,
) -> dict:
    """Merge selections into ``cfg`` while keeping legacy ``backends`` keys in sync."""
    if brain_model:
        cfg["reference_brain_model"] = str(brain_model).strip()
    if brain_billing:
        cfg["brain_billing"] = catalog.normalize_billing_mode(brain_billing)
    norm_worker_billing = catalog.normalize_billing_mode(worker_billing) if worker_billing else None

    extra_forbidden: list[str] = []
    for flag in detected_flagships or []:
        extra_forbidden.append(str(flag))
    if brain_model:
        extra_forbidden.append(str(brain_model).strip())
    if extra_forbidden:
        _merge_forbidden(cfg, extra_forbidden)

    forbidden_now = list(backends.get_forbidden_models()) + [
        str(x).strip().lower() for x in (cfg.get("forbidden_models") or []) if str(x).strip()
    ]
    role_pool_cfg = dict(cfg.get("role_pool") or {}) if isinstance(cfg.get("role_pool"), dict) else {}
    backends_cfg = dict(cfg.get("backends") or {}) if isinstance(cfg.get("backends"), dict) else {}

    def _apply(role: str, spec, tier_key: str | None) -> None:
        if spec is None:
            return
        parsed = parse_pool_spec(spec)
        safe, _skipped = filter_safe_pool_entries(parsed, forbidden=tuple(forbidden_now))
        if norm_worker_billing:
            for item in safe:
                item.setdefault("billing", norm_worker_billing)
        role_pool_cfg[role] = safe
        if tier_key and safe:
            primary = safe[0]
            bname = primary["backend"]
            cur = dict(backends_cfg.get(bname) or {}) if isinstance(backends_cfg.get(bname), dict) else {}
            cur[tier_key] = primary["model"]
            if norm_worker_billing:
                cur["billing"] = norm_worker_billing
            backends_cfg[bname] = cur
            if role == "worker" and not str(cfg.get("default_backend") or "").strip():
                cfg["default_backend"] = bname

    _apply("worker", worker_pool, "worker_model")
    _apply("fast", fast_pool, "fast_model")
    _apply("review_pool", review_pool, None)

    if role_pool_cfg:
        cfg["role_pool"] = role_pool_cfg
    cfg["backends"] = backends_cfg
    return cfg


def _print_options(
    output_fn: Callable[[str], None],
    title: str,
    options: list[dict],
    recommended: list[str],
    *,
    lang: str = "en",
) -> None:
    output_fn(f"\n{title}")
    if recommended:
        output_fn(t("wizard.recommended", lang, names=", ".join(recommended)))
    for opt in options:
        mark = "*" if opt.get("recommended") else " "
        extra = ""
        if "est_input_per_1m" in opt:
            extra = f"  est ${opt.get('est_input_per_1m')}/{opt.get('est_output_per_1m')} per 1M in/out"
        elif opt.get("est_cost_per_1m") is not None:
            extra = f"  est ${opt['est_cost_per_1m']} per 1M"
        latency = f"  latency={opt['latency_ms']}ms" if opt.get("latency_ms") is not None else ""
        output_fn(
            f"  {mark}{opt['index']}) {opt.get('label') or opt.get('id')} "
            f"[{opt.get('tier')}/{opt.get('family')}]{extra}{latency}"
        )


def _prompt_indices(
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    prompt: str,
    options: list[dict],
    recommended_ids: list[str],
    *,
    allow_skip: bool = False,
    lang: str = "en",
) -> list[str] | None:
    """Return chosen ids (``None`` means the user skipped the optional pool)."""
    by_index = {int(o["index"]): o for o in options}
    recommended_idx = [str(o["index"]) for o in options if o.get("id") in recommended_ids]
    for _attempt in range(3):
        try:
            raw = input_fn(prompt)
        except EOFError:
            raw = ""
        text = (raw or "").strip()
        if text == "" :
            return list(recommended_ids)
        if allow_skip and text == "0":
            return None
        picks: list[str] = []
        bad = False
        for part in text.split(","):
            part = part.strip()
            if not part.isdigit() or int(part) not in by_index:
                bad = True
                break
            ident = by_index[int(part)]["id"]
            if ident not in picks:
                picks.append(ident)
        if bad or not picks:
            output_fn(
                t(
                    "wizard.invalid",
                    lang,
                    text=text,
                    example=",".join(recommended_idx) or "1",
                    skip_hint=t("wizard.hint_skip", lang) if allow_skip else "",
                )
            )
            continue
        return picks
    output_fn(t("wizard.too_many", lang))
    return list(recommended_ids)


def run_interactive_setup_wizard(
    report: dict,
    *,
    write: bool = True,
    input_fn=input,
    output_fn=print,
    lang: str = "en",
) -> dict:
    """Numbered, zero-free-text wizard over ``report['choices']``. Mutates and returns ``report``."""
    choices = report.get("choices") or {}
    cfg = dict(report.get("proposed_config") or {})

    brain = choices.get("brain_reference") or {}
    output_fn(t("wizard.title", lang))
    flags = choices.get("detected_flagships") or []
    if flags:
        output_fn(t("wizard.flagships", lang, models=", ".join(flags)))

    _print_options(
        output_fn,
        t("wizard.section_brain", lang),
        brain.get("options") or [],
        [brain.get("recommended")] if brain.get("recommended") else [],
        lang=lang,
    )
    brain_pick = _prompt_indices(
        input_fn, output_fn, t("wizard.prompt_brain", lang),
        brain.get("options") or [], [brain["recommended"]] if brain.get("recommended") else [],
        lang=lang,
    )
    brain_model = brain_pick[0] if brain_pick else None

    def _role_section(role: str, heading: str, allow_skip: bool) -> list[str] | None:
        block = choices.get(role) or {}
        _print_options(
            output_fn,
            heading,
            block.get("options") or [],
            block.get("recommended") or [],
            lang=lang,
        )
        hint = t("wizard.hint_pool", lang) + (t("wizard.hint_skip", lang) if allow_skip else "")
        return _prompt_indices(
            input_fn, output_fn, t("wizard.prompt_pool", lang, role=role, hint=hint),
            block.get("options") or [], block.get("recommended") or [],
            allow_skip=allow_skip, lang=lang,
        )

    worker_ids = _role_section("worker", t("wizard.section_worker", lang), False) or []
    fast_ids = _role_section("fast", t("wizard.section_fast", lang), False) or []
    review_ids = _role_section("review_pool", t("wizard.section_review", lang), True)

    def _prompt_optional_billing(prompt_key: str, default_mode: str) -> str | None:
        try:
            raw = input_fn(t(prompt_key, lang, default=default_mode))
        except (EOFError, StopIteration):
            return None
        val = (raw or "").strip().lower()
        if not val:
            return None
        by_num = {"1": "api", "2": "subscription", "3": "free"}
        return catalog.normalize_billing_mode(by_num.get(val, val))

    cur_brain_bill = catalog.get_brain_billing(cfg)
    chosen_brain_bill = _prompt_optional_billing("wizard.prompt_brain_billing", cur_brain_bill)
    chosen_worker_bill = _prompt_optional_billing("wizard.prompt_worker_billing", "api")

    apply_role_pool_to_config(
        cfg,
        brain_model=brain_model,
        worker_pool=worker_ids,
        fast_pool=fast_ids,
        review_pool=review_ids,
        detected_flagships=flags,
        brain_billing=chosen_brain_bill,
        worker_billing=chosen_worker_bill,
    )
    report["proposed_config"] = cfg
    report["role_pool_applied"] = True
    if write:
        report["written_path"] = str(backends.save_user_config(cfg))
        report["written"] = True
    output_fn(t("wizard.saved", lang) if write else t("wizard.dry_run", lang))
    return report
