#!/usr/bin/env python3
"""Cold-path Upstream Anomaly Attribution Engine (#278).

Strict leaf module (`LEAF_MODULES` compliant: imports ONLY stdlib + `catalog`,
`role_pool`, `routing_health`, `routing_scores`, `routing_slos`).
Never imports `runner`, `jobs`, `council`, `mcp_server`, `ui`, `offload`,
`routing_optimizer`, `routing_tune`, or `audit`, and is AST-banned from
`pre_tool_guard.py`.

All diagnostic labels are strictly probabilistic local telemetry (`suspected_*`)
with explicit false-positive floors and anti-flapping gates for auto-optimization.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import statistics
import time
import urllib.parse
from typing import Any

import catalog
import fingerprint_store
import plugin_registry
import role_pool
import routing_health
import routing_scores
import routing_slos

NETWORK_BURST_WINDOW_SEC = 1800.0  # 30 minutes
QUOTA_BURST_WINDOW_SEC = 3600.0  # 60 minutes
PEER_HEALTH_WINDOW_SEC = 3600.0  # 60 minutes

MIN_BURST_FAILS = 3
MIN_DEFECT_RECENT_COUNT = 3
MIN_BASELINE_RUNS = 6
MIN_RECENT_RUNS = 4
MIN_DRIFT_BASELINE_RUNS = 5
MIN_DRIFT_RECENT_RUNS = 3
MIN_CAPABILITY_RUNS = 5

LIGHT_SCENES = frozenset({"fast", "research", "fact-check"})
HEAVY_SCENES = frozenset({"exec", "review-diff", "independent-plan", "check-plan", "ux-ui-review"})

_QUOTA_AUTH_PATTERNS: tuple[str, ...] = (
    "401",
    "403",
    "429",
    "rate limit",
    "rate_limit",
    "too many requests",
    "quota",
    "insufficient_quota",
    "billing",
    "unauthorized",
    "invalid api key",
    "invalid_api_key",
    "suspended",
    "account disabled",
    "account_deactivated",
) + tuple(p for p in routing_scores._AUTH_CONFIG_PATTERNS if p)

_TRANSPORT_PATTERNS: tuple[str, ...] = (
    "502",
    "503",
    "504",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "connection refused",
    "connection reset",
    "connection error",
    "upstream connect",
    "timed out connecting",
    "connect timeout",
    "dns",
    "gaierror",
    "name or service not known",
    "ssl",
    "tls",
    "eof occurred",
    "broken pipe",
    "cli_crash",
    "zero_progress_hang",
)

_MODEL_SUFFIX_STRIP_RE = re.compile(
    r"(?:-(?:20\d{2}-?\d{2}-?\d{2}|20\d{6}|\d{4}|\d{3}|preview|latest|instruct|fp8|fp16|turbo|chat|exp))+$",
    re.IGNORECASE,
)
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")

_PUBLIC_HOST_SUFFIXES = (
    "openai.com",
    "anthropic.com",
    "googleapis.com",
    "generativelanguage.googleapis.com",
    "openrouter.ai",
    "x.ai",
    "deepseek.com",
    "dashscope.aliyuncs.com",
    "moonshot.cn",
    "bigmodel.cn",
)


def _sanitize_untrusted(text: Any, max_len: int = 96) -> str:
    s = _CTRL_RE.sub(" ", str(text or "")).strip()
    if len(s) > max_len:
        s = s[: max_len - 1] + "…"
    return s


def normalize_base_url_host(raw_url: str | None) -> str:
    """Normalize a URL to `scheme://host[:port]` (strips userinfo, path, query, fragment)."""
    text = str(raw_url or "").strip()
    if not text:
        return ""
    try:
        p = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").strip().lower()
    if scheme not in ("http", "https") or not host:
        return ""
    port = p.port
    default_p = 443 if scheme == "https" else 80
    host_disp = f"[{host}]" if ":" in host else host
    if port is None or port == default_p:
        return f"{scheme}://{host_disp}"
    return f"{scheme}://{host_disp}:{port}"


def _is_public_provider_host(norm_url: str) -> bool:
    if not norm_url:
        return False
    try:
        host = (urllib.parse.urlsplit(norm_url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == suf or host.endswith("." + suf) for suf in _PUBLIC_HOST_SUFFIXES)


def _redact_shared_key(shared_key: str) -> str:
    """Hash custom/internal gateway hosts so private hostnames/RFC1918/IPv6 never leak remotely."""
    raw = str(shared_key or "").strip()
    if not raw or "://" not in raw:
        return _sanitize_untrusted(raw, 80)
    # Check bare URL FIRST so IPv6 `::` inside `http://[fe80::1]:8080` is never split as a prefix!
    if raw.lower().startswith(("http://", "https://")):
        prefix, url_part = "", raw
    else:
        idx = raw.find("::http")
        if idx > 0:
            prefix, url_part = raw[:idx], raw[idx + 2 :]
        else:
            prefix, url_part = "", raw
    if _is_public_provider_host(url_part):
        return raw
    norm = normalize_base_url_host(url_part) or url_part
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}::gw#{digest}" if prefix else f"gw#{digest}"


def sanitize_anomaly_for_remote(anom: dict[str, Any]) -> dict[str, Any]:
    """Return a remote/inventory-safe copy with private gateway hosts hashed and strings scrubbed."""
    out = dict(anom)
    if out.get("shared_key"):
        out["shared_key"] = _redact_shared_key(str(out["shared_key"]))
    ev = dict(out.get("evidence") or {}) if isinstance(out.get("evidence"), dict) else {}
    for k in ("resolved_model", "baseline_model", "expected_model"):
        if k in ev and ev[k] is not None:
            ev[k] = _sanitize_untrusted(ev[k], 80)
    if "shared_gateway" in ev and ev["shared_gateway"]:
        ev["shared_gateway"] = _redact_shared_key(str(ev["shared_gateway"]))
    if "quota_pool" in ev and ev["quota_pool"]:
        ev["quota_pool"] = _redact_shared_key(str(ev["quota_pool"]))
    out["evidence"] = ev
    # Also ensure summary text never echoes raw custom URLs
    for sk in ("summary_en", "summary_zh", "suggested_next_step_en", "suggested_next_step_zh"):
        if isinstance(out.get(sk), str):
            val = out[sk]
            if "://" in val:
                val = re.sub(
                    r"https?://[^\s,;)）]+",
                    lambda m: m.group(0) if _is_public_provider_host(m.group(0)) else _redact_shared_key(m.group(0)),
                    val,
                )
            out[sk] = _sanitize_untrusted(val, 240)
    return out


def _provider_prefix(model: str) -> str:
    m = str(model or "").strip().lower()
    if "/" in m:
        return m.split("/", 1)[0].strip()
    return ""


def _resolve_target_topology(
    tk: str,
    *,
    backend: str,
    model: str,
    group_id: str,
    event_base_url: str,
    user_config: dict[str, Any],
    route_groups: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    """Resolve `(gateway_key, quota_pool_key)` for a target using config backfill."""
    bname = str(backend or "").strip().lower()
    gdef = route_groups.get(group_id) if group_id else None
    b_sec = user_config.get("backends") if isinstance(user_config.get("backends"), dict) else {}
    bcfg = b_sec.get(bname) if isinstance(b_sec.get(bname), dict) else {}

    raw_url = str(event_base_url or "").strip()
    if not raw_url and isinstance(gdef, dict):
        raw_url = str(gdef.get("base_url") or "").strip()
    if not raw_url:
        raw_url = str(bcfg.get("base_url") or "").strip()
    if not raw_url and hasattr(role_pool, "_resolve_candidate_base_url"):
        try:
            raw_url = str(role_pool._resolve_candidate_base_url(bname, user_config) or "").strip()
        except Exception:
            raw_url = ""
    norm_url = normalize_base_url_host(raw_url)
    gateway_key = f"{bname}::{norm_url}" if norm_url else (f"{bname}::group:{group_id}" if group_id else bname)

    explicit_qp = ""
    if isinstance(gdef, dict):
        explicit_qp = str(gdef.get("quota_pool") or "").strip()
    if not explicit_qp:
        explicit_qp = str(bcfg.get("quota_pool") or "").strip()
    if explicit_qp:
        quota_key = f"pool:{explicit_qp}"
    elif norm_url:
        quota_key = f"{bname}::{norm_url}"
    else:
        pp = _provider_prefix(model)
        quota_key = f"{bname}::{pp or bname}"
    return gateway_key, quota_key


def resolve_gateway_key(
    cand: dict[str, Any] | str,
    user_config: dict[str, Any] | None = None,
) -> str:
    """Resolve canonical gateway identifier for a candidate dict or target_key string."""
    cfg = user_config if isinstance(user_config, dict) else {}
    rgs = role_pool.get_route_groups(cfg)
    if isinstance(cand, dict):
        bname = str(cand.get("backend") or "").strip().lower()
        model = str(cand.get("model") or "").strip()
        gid = str(cand.get("group_id") or "").strip()
        burl = str(cand.get("base_url") or "").strip()
        tk = role_pool.candidate_target_key(cand)
        gw, _ = _resolve_target_topology(
            tk, backend=bname, model=model, group_id=gid, event_base_url=burl, user_config=cfg, route_groups=rgs
        )
        return gw
    tk_s = str(cand or "").strip()
    if tk_s.startswith("group:") and "/" in tk_s:
        rest = tk_s[len("group:") :]
        bname, _, gid = rest.partition("/")
        gdef = rgs.get(gid) or {}
        gw, _ = _resolve_target_topology(
            tk_s,
            backend=bname,
            model=str(gdef.get("model") or ""),
            group_id=gid,
            event_base_url=str(gdef.get("base_url") or ""),
            user_config=cfg,
            route_groups=rgs,
        )
        return gw
    if ":" in tk_s:
        bname, _, model = tk_s.partition(":")
        if bname == "ext" and "/" in model:
            bname, _, model = model.partition("/")
        gw, _ = _resolve_target_topology(
            tk_s, backend=bname, model=model, group_id="", event_base_url="", user_config=cfg, route_groups=rgs
        )
        return gw
    return tk_s


def resolve_quota_pool_key(
    cand: dict[str, Any] | str,
    user_config: dict[str, Any] | None = None,
) -> str:
    """Resolve canonical quota-pool identifier for a candidate dict or target_key string."""
    cfg = user_config if isinstance(user_config, dict) else {}
    rgs = role_pool.get_route_groups(cfg)
    if isinstance(cand, dict):
        bname = str(cand.get("backend") or "").strip().lower()
        model = str(cand.get("model") or "").strip()
        gid = str(cand.get("group_id") or "").strip()
        burl = str(cand.get("base_url") or "").strip()
        tk = role_pool.candidate_target_key(cand)
        _, qp = _resolve_target_topology(
            tk, backend=bname, model=model, group_id=gid, event_base_url=burl, user_config=cfg, route_groups=rgs
        )
        return qp
    tk_s = str(cand or "").strip()
    if tk_s.startswith("group:") and "/" in tk_s:
        rest = tk_s[len("group:") :]
        bname, _, gid = rest.partition("/")
        gdef = rgs.get(gid) or {}
        _, qp = _resolve_target_topology(
            tk_s,
            backend=bname,
            model=str(gdef.get("model") or ""),
            group_id=gid,
            event_base_url=str(gdef.get("base_url") or ""),
            user_config=cfg,
            route_groups=rgs,
        )
        return qp
    if ":" in tk_s:
        bname, _, model = tk_s.partition(":")
        if bname == "ext" and "/" in model:
            bname, _, model = model.partition("/")
        _, qp = _resolve_target_topology(
            tk_s, backend=bname, model=model, group_id="", event_base_url="", user_config=cfg, route_groups=rgs
        )
        return qp
    return tk_s


def _canonical_model_stem(model: str) -> str:
    """Normalize model ID into a comparable stem (strips provider prefix, dots/dashes, date/preview suffixes)."""
    raw = str(model or "").strip().lower()
    if not raw:
        return ""
    entry = catalog.lookup_model(raw)
    if isinstance(entry, dict) and entry.get("canonical"):
        base = str(entry["canonical"]).strip().lower()
    else:
        parsed = catalog.parse_model_ref(raw)
        base = str(parsed.get("canonical_base") or raw).strip().lower()
    if "/" in base:
        base = base.rsplit("/", 1)[-1]
    base = base.replace(".", "-")
    base = _MODEL_SUFFIX_STRIP_RE.sub("", base)
    return base.strip("-")


def _extract_tokens(evt: dict[str, Any]) -> tuple[int, int, int]:
    """Read `(input_tokens, output_tokens, reasoning_tokens)` from nested `worker_tokens` or flat fallback."""
    wt = evt.get("worker_tokens")
    if isinstance(wt, dict):
        in_t = max(0, int(wt.get("input") or 0))
        out_t = max(0, int(wt.get("output") or 0))
        reas_t = max(0, int(wt.get("reasoning") or 0))
        return in_t, out_t, reas_t
    return (
        max(0, int(evt.get("input_tokens") or 0)),
        max(0, int(evt.get("output_tokens") or 0)),
        max(0, int(evt.get("reasoning_tokens") or 0)),
    )


def _is_quota_auth_text(text: str) -> bool:
    low = str(text or "").lower()
    if not low:
        return False
    return any(p in low for p in _QUOTA_AUTH_PATTERNS)


def _is_transport_text(text: str) -> bool:
    low = str(text or "").lower()
    if not low:
        return False
    if any(p in low for p in _TRANSPORT_PATTERNS):
        return True
    for needle, label in routing_scores._OUTAGE_NEEDLES:
        if needle in low and label not in ("rate_limit", "429"):
            return True
    return False


def _load_availability_map(state_dir: str | pathlib.Path | None) -> dict[str, dict[str, Any]]:
    spath = routing_scores.scores_path(state_dir)
    if not spath.is_file():
        return {}
    try:
        raw = json.loads(spath.read_text(encoding="utf-8"))
        avail = raw.get("availability") if isinstance(raw, dict) else None
        return dict(avail) if isinstance(avail, dict) else {}
    except Exception:
        return {}


def _anom_id(marker: str, scope_key: str) -> str:
    h = hashlib.sha256(f"{marker}::{scope_key}".encode("utf-8")).hexdigest()[:12]
    return f"anom_{h}"


def analyze_anomalies(
    *,
    user_config: dict[str, Any] | None = None,
    pools: dict[str, list[dict[str, Any]]] | None = None,
    state_dir: str | pathlib.Path | None = None,
    events: list[dict[str, Any]] | None = None,
    feedback_map: dict[str, list[str]] | None = None,
    slo_rows: list[dict[str, Any]] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Run cold-path correlative upstream anomaly attribution over local telemetry."""
    now_ts = time.time() if now is None else float(now)
    cutoff_ts = now_ts - routing_slos.SLO_WINDOW_DAYS * 86400.0
    cfg = user_config if isinstance(user_config, dict) else {}
    rgs = role_pool.get_route_groups(cfg)
    watermarks = routing_health.get_reset_watermarks(state_dir)
    raw_events = events if events is not None else routing_slos.load_recent_audit_events(state_dir=state_dir)
    fb_map = feedback_map if feedback_map is not None else routing_slos._load_feedback_map(state_dir=state_dir)
    avail_map = _load_availability_map(state_dir)

    # Normalize events into structured records (also harvesting fallback_from primary outages!)
    records: list[dict[str, Any]] = []
    healthy_backends_recent: set[str] = set()

    for evt in raw_events:
        if not isinstance(evt, dict):
            continue
        ts = routing_slos._parse_event_ts(evt)
        if ts > 0 and ts < cutoff_ts:
            continue
        ch, detail = routing_slos._classify_slo_event(evt)
        if ch == "ignore":
            continue
        sc = str(evt.get("scene") or "research").strip().lower().split("@", 1)[0]
        if not sc:
            continue
        tk = routing_slos._event_target_key(evt, rgs)
        wm_ts = routing_health.effective_reset_ts(watermarks, tk, sc)
        if ts > 0 and ts <= wm_ts:
            continue

        bname = str(evt.get("backend") or "").strip().lower()
        model = str(evt.get("model") or "").strip()
        gid = str(evt.get("group_id") or "").strip()
        if not gid and tk.startswith("group:") and "/" in tk:
            gid = tk.split("/", 1)[1]
        in_tok, out_tok, reas_tok = _extract_tokens(evt)
        turns = max(0, int(evt.get("turns") or 0))
        err_text = str(evt.get("error") or evt.get("message") or "")
        outcome = str(evt.get("outcome") or "").strip().lower()
        rid = str(evt.get("run_id") or "")
        thumbs_down = sum(1 for v in fb_map.get(rid, ()) if v == "down") if rid else 0

        # Never reclassify a succeeded (`ch == "ok"`) run as quota/transport failure from text substrings!
        is_quota = (ch != "ok") and (
            (ch == "safety" and detail in ("auth_error", "config_error") and _is_quota_auth_text(err_text))
            or (ch == "availability" and detail in ("rate_limit", "429"))
            or _is_quota_auth_text(err_text)
        )
        is_transport = (ch != "ok") and (not is_quota) and (
            (ch == "availability" and detail in ("zero_progress_hang", "cli_crash", "timeout", "5xx", "connection", "outage"))
            or _is_transport_text(err_text)
            or (outcome in ("timeout", "error") and turns == 0 and (in_tok + out_tok) == 0)
        )
        is_defect = (ch == "integrity") or (thumbs_down > 0)
        is_timeout = ch == "contract"

        gw_key, qp_key = _resolve_target_topology(
            tk,
            backend=bname,
            model=model,
            group_id=gid,
            event_base_url=str(evt.get("base_url") or ""),
            user_config=cfg,
            route_groups=rgs,
        )
        if ch == "ok" and ts > 0 and (now_ts - ts) <= PEER_HEALTH_WINDOW_SEC:
            healthy_backends_recent.add(bname or tk)

        records.append(
            {
                "ts": ts,
                "target_key": tk,
                "scene": sc,
                "backend": bname,
                "model": model,
                "group_id": gid,
                "gateway_key": gw_key,
                "quota_pool": qp_key,
                "channel": ch,
                "detail": detail,
                "outcome": outcome,
                "is_transport": is_transport,
                "is_quota": is_quota,
                "is_defect": is_defect,
                "is_timeout": is_timeout,
                "is_ok": (ch == "ok" and thumbs_down == 0),
                "turns": turns,
                "output_tokens": out_tok,
                "reasoning_tokens": reas_tok,
                "resolved_model": str(evt.get("resolved_model") or "").strip(),
                "resolved_model_observable": bool(evt.get("resolved_model_observable")),
            }
        )

        # Harvest primary outage rescued by fallback (`fallback_from` + `fallback_reason`)
        fb_from = str(evt.get("fallback_from") or "").strip()
        fb_reason = str(evt.get("fallback_reason") or "").strip()
        if fb_from and fb_reason and ts > 0:
            fb_b, _, fb_m = fb_from.partition(":")
            fb_tk = routing_scores.make_target_key(fb_b or bname, fb_m or fb_from)
            fb_wm = routing_health.effective_reset_ts(watermarks, fb_tk, sc)
            if ts > fb_wm:
                fb_gw, fb_qp = _resolve_target_topology(
                    fb_tk,
                    backend=fb_b or bname,
                    model=fb_m,
                    group_id="",
                    event_base_url="",
                    user_config=cfg,
                    route_groups=rgs,
                )
                fb_is_q = _is_quota_auth_text(fb_reason)
                fb_is_t = (not fb_is_q) and _is_transport_text(fb_reason)
                if fb_is_q or fb_is_t:
                    records.append(
                        {
                            "ts": ts,
                            "target_key": fb_tk,
                            "scene": sc,
                            "backend": (fb_b or bname).lower(),
                            "model": fb_m,
                            "group_id": "",
                            "gateway_key": fb_gw,
                            "quota_pool": fb_qp,
                            "channel": "availability",
                            "detail": "fallback_rescued",
                            "outcome": "fallback",
                            "is_transport": fb_is_t,
                            "is_quota": fb_is_q,
                            "is_defect": False,
                            "is_timeout": False,
                            "is_ok": False,
                            "turns": 0,
                            "output_tokens": 0,
                            "reasoning_tokens": 0,
                            "resolved_model": "",
                            "resolved_model_observable": False,
                        }
                    )

    records.sort(key=lambda r: r["ts"])

    anomalies: list[dict[str, Any]] = []
    attributed_targets_hard: set[str] = set()  # targets already explained by network/quota burst

    # -----------------------------------------------------------------------
    # Priority 1: suspected_network_or_gateway (anchored strictly to now_ts - ts <= 30m)
    # -----------------------------------------------------------------------
    net_recent = [r for r in records if r["ts"] > 0 and (now_ts - r["ts"]) <= NETWORK_BURST_WINDOW_SEC]
    by_gw: dict[str, list[dict[str, Any]]] = {}
    for r in net_recent:
        by_gw.setdefault(r["gateway_key"], []).append(r)

    for gw_key, gw_recs in sorted(by_gw.items()):
        t_fails = [r for r in gw_recs if r["is_transport"]]
        if len(t_fails) < MIN_BURST_FAILS:
            continue
        fail_targets = sorted({r["target_key"] for r in t_fails})
        rate = len(t_fails) / max(1, len(gw_recs))
        if len(fail_targets) >= 2 and rate >= 0.40:
            conf = "high"
            anomalies.append(
                {
                    "id": _anom_id("suspected_network_or_gateway", gw_key),
                    "marker": "suspected_network_or_gateway",
                    "confidence": conf,
                    "scope": "gateway",
                    "target_keys": fail_targets,
                    "scenes": sorted({r["scene"] for r in t_fails}),
                    "shared_key": gw_key,
                    "evidence": {
                        "shared_gateway": gw_key,
                        "correlated_targets": len(fail_targets),
                        "transport_failures": len(t_fails),
                        "window_runs": len(gw_recs),
                        "failure_rate_pct": round(rate * 100.0, 1),
                        "window_min": int(NETWORK_BURST_WINDOW_SEC // 60),
                    },
                    "summary_en": (
                        f"Suspected network/gateway fault: {len(t_fails)}/{len(gw_recs)} transport errors across "
                        f"{len(fail_targets)} targets on shared gateway ({gw_key}) in the last 30m."
                    ),
                    "summary_zh": (
                        f"疑似网络或跨机网关故障：近 30 分钟内同一网关（{gw_key}）下 {len(fail_targets)} 个目标共发生 "
                        f"{len(t_fails)}/{len(gw_recs)} 次传输/连接异常。"
                    ),
                    "suggested_next_step_en": "Check your local proxy/tunnel/gateway connectivity before modifying model pools.",
                    "suggested_next_step_zh": "请先检查本机网络、代理隧道或网关连通性，暂不建议盲目切换模型池。",
                    "optimizer_gate": "suppress_swap",
                    "detected_at_ts": round(now_ts, 3),
                }
            )
            attributed_targets_hard.update(fail_targets)
            continue

        # Single-target >= 3 consecutive transport / zero-progress hangs in 30m
        for tk in fail_targets:
            tk_recs = [r for r in gw_recs if r["target_key"] == tk]
            consec = 0
            for r in reversed(tk_recs):
                if r["is_transport"]:
                    consec += 1
                else:
                    break
            if consec >= MIN_BURST_FAILS:
                tk_backend = tk_recs[-1]["backend"]
                unrelated_healthy = any(b != tk_backend for b in healthy_backends_recent)
                conf = "high" if unrelated_healthy else "medium"
                anomalies.append(
                    {
                        "id": _anom_id("suspected_network_or_gateway", tk),
                        "marker": "suspected_network_or_gateway",
                        "confidence": conf,
                        "scope": "target",
                        "target_keys": [tk],
                        "scenes": sorted({r["scene"] for r in tk_recs if r["is_transport"]}),
                        "shared_key": gw_key,
                        "evidence": {
                            "shared_gateway": gw_key,
                            "consecutive_transport_failures": consec,
                            "window_runs": len(tk_recs),
                            "unrelated_peer_healthy": unrelated_healthy,
                            "window_min": int(NETWORK_BURST_WINDOW_SEC // 60),
                        },
                        "summary_en": (
                            f"Suspected network/gateway fault on {tk}: {consec} consecutive connect/5xx/zero-progress "
                            f"failures in the last 30m."
                        ),
                        "summary_zh": (
                            f"{tk} 疑似网络或网关故障：近 30 分钟连续发生 {consec} 次连接/5xx/零进展中断。"
                        ),
                        "suggested_next_step_en": "Verify upstream endpoint reachability or wait out the transient outage.",
                        "suggested_next_step_zh": "请核查上游接口或隧道可达性，等待瞬态传输故障恢复。",
                        "optimizer_gate": "suppress_swap",
                        "detected_at_ts": round(now_ts, 3),
                    }
                )
                attributed_targets_hard.add(tk)

    # -----------------------------------------------------------------------
    # Priority 2: suspected_account_or_quota (anchored strictly to now_ts - ts <= 60m)
    # -----------------------------------------------------------------------
    quota_recent = [r for r in records if r["ts"] > 0 and (now_ts - r["ts"]) <= QUOTA_BURST_WINDOW_SEC]
    by_qp: dict[str, list[dict[str, Any]]] = {}
    for r in quota_recent:
        by_qp.setdefault(r["quota_pool"], []).append(r)

    for qp_key, qp_recs in sorted(by_qp.items()):
        q_fails = [r for r in qp_recs if r["is_quota"]]
        # Also include active 429/rate_limit cooldowns from routing_scores availability
        cd_targets: list[str] = []
        for tk_a, ainfo in avail_map.items():
            if not isinstance(ainfo, dict):
                continue
            cd_until = float(ainfo.get("cooldown_until") or 0.0)
            cd_reason = str(ainfo.get("reason") or "")
            if cd_until > now_ts and _is_quota_auth_text(cd_reason) and resolve_quota_pool_key(tk_a, cfg) == qp_key:
                cd_targets.append(tk_a)

        eff_fail_count = len(q_fails) + len(cd_targets)
        eff_total = max(1, len(qp_recs) + len(cd_targets))
        if eff_fail_count < MIN_BURST_FAILS:
            continue
        rate = eff_fail_count / eff_total
        if rate < 0.30:
            continue
        fail_targets = sorted({r["target_key"] for r in q_fails} | set(cd_targets))
        conf = "high" if (len(fail_targets) >= 2 or len(q_fails) >= 4) else "medium"
        anomalies.append(
            {
                "id": _anom_id("suspected_account_or_quota", qp_key),
                "marker": "suspected_account_or_quota",
                "confidence": conf,
                "scope": "quota_pool" if len(fail_targets) >= 2 else "target",
                "target_keys": fail_targets,
                "scenes": sorted({r["scene"] for r in q_fails}),
                "shared_key": qp_key,
                "evidence": {
                    "quota_pool": qp_key,
                    "quota_auth_errors": len(q_fails),
                    "window_runs": len(qp_recs),
                    "error_rate_pct": round(rate * 100.0, 1),
                    "correlated_targets": len(fail_targets),
                    "window_min": int(QUOTA_BURST_WINDOW_SEC // 60),
                },
                "summary_en": (
                    f"Suspected account/quota limit on {qp_key}: {len(q_fails)}/{len(qp_recs)} auth/429/quota errors "
                    f"across {len(fail_targets)} target(s) in the last 60m."
                ),
                "summary_zh": (
                    f"疑似账号限流或额度异常（{qp_key}）：近 60 分钟共发生 {len(q_fails)}/{len(qp_recs)} 次鉴权/429/额度报错。"
                ),
                "suggested_next_step_en": "Check provider billing/quota or credentials; route only to an independent quota pool.",
                "suggested_next_step_zh": "请检查账号额度、限流状态或 API 凭据；切勿切换到同一额度池下的其他模型。",
                "optimizer_gate": "suppress_same_pool",
                "detected_at_ts": round(now_ts, 3),
            }
        )
        attributed_targets_hard.update(fail_targets)

    # Group full window records per target and per (target, scene) for Priority 3-5
    by_target: dict[str, list[dict[str, Any]]] = {}
    by_target_scene: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in records:
        by_target.setdefault(r["target_key"], []).append(r)
        by_target_scene.setdefault((r["target_key"], r["scene"]), []).append(r)

    substituted_targets: set[str] = set()

    # -----------------------------------------------------------------------
    # Priority 3: suspected_model_substitution (Path A observable drift + Path B completed token cliff)
    # -----------------------------------------------------------------------
    for tk, t_recs in sorted(by_target.items()):
        if tk in attributed_targets_hard:
            continue
        is_group = tk.startswith("group:")
        gid = t_recs[-1]["group_id"] if t_recs else ""
        gdef = rgs.get(gid) if gid else None
        declared_families: set[str] = set()
        if isinstance(gdef, dict):
            fh = gdef.get("family_hint")
            if isinstance(fh, str) and fh.strip():
                declared_families.add(_canonical_model_stem(fh))
            elif isinstance(fh, list):
                for item in fh:
                    if str(item or "").strip():
                        declared_families.add(_canonical_model_stem(str(item)))

        # Path A: Observable resolved_model identity drift
        obs_recs = [r for r in t_recs if r["resolved_model_observable"] and r["resolved_model"]]
        found_sub = False
        if len(obs_recs) >= MIN_DRIFT_RECENT_RUNS:
            # A1: Direct non-group model diverges from configured target model across >= 3 recent runs
            if not is_group:
                expected_stem = _canonical_model_stem(obs_recs[-1]["model"])
                recent_obs = obs_recs[-MIN_DRIFT_RECENT_RUNS:]
                mismatches = [
                    r for r in recent_obs if expected_stem and _canonical_model_stem(r["resolved_model"]) != expected_stem
                ]
                if len(mismatches) >= MIN_DRIFT_RECENT_RUNS:
                    new_m = mismatches[-1]["resolved_model"]
                    anomalies.append(
                        {
                            "id": _anom_id("suspected_model_substitution", tk),
                            "marker": "suspected_model_substitution",
                            "confidence": "high",
                            "scope": "target",
                            "target_keys": [tk],
                            "scenes": sorted({r["scene"] for r in mismatches}),
                            "shared_key": tk,
                            "evidence": {
                                "path": "observable_mismatch",
                                "expected_model": obs_recs[-1]["model"],
                                "resolved_model": new_m,
                                "mismatch_runs": len(mismatches),
                            },
                            "summary_en": (
                                f"Suspected model substitution on {tk}: expected '{obs_recs[-1]['model']}', "
                                f"but upstream reported '{new_m}' across {len(mismatches)} consecutive runs."
                            ),
                            "summary_zh": (
                                f"{tk} 疑似上游模型替换：配置模型为 '{obs_recs[-1]['model']}'，但连续 {len(mismatches)} 次实报为 '{new_m}'。"
                            ),
                            "suggested_next_step_en": "Verify your upstream gateway/provider mapping before auto-routing.",
                            "suggested_next_step_zh": "请核实上游网关或供应商映射，确认后再决定是否切离该目标。",
                            "optimizer_gate": "require_human",
                            "detected_at_ts": round(now_ts, 3),
                        }
                    )
                    substituted_targets.add(tk)
                    found_sub = True

            # A2: Baseline dominant resolved_model shifts to a new undeclared model + >= +20pp defect/timeout rise
            if not found_sub and len(obs_recs) >= (MIN_DRIFT_BASELINE_RUNS + MIN_DRIFT_RECENT_RUNS):
                recent_obs = obs_recs[-MIN_DRIFT_RECENT_RUNS:]
                base_obs = obs_recs[:-MIN_DRIFT_RECENT_RUNS]
                base_counts: dict[str, int] = {}
                for r in base_obs:
                    st = _canonical_model_stem(r["resolved_model"])
                    if st:
                        base_counts[st] = base_counts.get(st, 0) + 1
                if base_counts:
                    dom_stem, dom_cnt = max(base_counts.items(), key=lambda kv: kv[1])
                    rec_stems = [_canonical_model_stem(r["resolved_model"]) for r in recent_obs]
                    if (
                        (dom_cnt / len(base_obs)) >= 0.80
                        and all(s and s != dom_stem and s not in declared_families for s in rec_stems)
                    ):
                        base_bad = sum(1 for r in base_obs if (r["is_defect"] or r["is_timeout"])) / len(base_obs)
                        rec_bad = sum(1 for r in recent_obs if (r["is_defect"] or r["is_timeout"])) / len(recent_obs)
                        if (rec_bad - base_bad) >= 0.20:
                            new_m = recent_obs[-1]["resolved_model"]
                            anomalies.append(
                                {
                                    "id": _anom_id("suspected_model_substitution", tk),
                                    "marker": "suspected_model_substitution",
                                    "confidence": "high",
                                    "scope": "target",
                                    "target_keys": [tk],
                                    "scenes": sorted({r["scene"] for r in recent_obs}),
                                    "shared_key": tk,
                                    "evidence": {
                                        "path": "observable_shift",
                                        "baseline_model": dom_stem,
                                        "resolved_model": new_m,
                                        "baseline_runs": len(base_obs),
                                        "recent_runs": len(recent_obs),
                                        "bad_rate_delta_pp": round((rec_bad - base_bad) * 100.0, 1),
                                    },
                                    "summary_en": (
                                        f"Suspected model drift on {tk}: resolved model shifted from '{dom_stem}' to "
                                        f"'{new_m}' alongside a +{round((rec_bad - base_bad) * 100.0, 1)}pp error/timeout jump."
                                    ),
                                    "summary_zh": (
                                        f"{tk} 疑似上游模型漂移：实报模型由 '{dom_stem}' 变为 '{new_m}'，且缺陷/超时率上升 +{round((rec_bad - base_bad) * 100.0, 1)}%。"
                                    ),
                                    "suggested_next_step_en": "Review upstream route changes in Models before pinning away.",
                                    "suggested_next_step_zh": "请在模型页核查上游路由变化，由人工确认后再决定是否切换主模型。",
                                    "optimizer_gate": "require_human",
                                    "detected_at_ts": round(now_ts, 3),
                                }
                            )
                            substituted_targets.add(tk)
                            found_sub = True

        # Path B: Completed non-zero-output per-turn token shift + >= 3 defects cliff (disjoint split!)
        if not found_sub:
            for (_tk_s, sc), s_recs in sorted(by_target_scene.items()):
                if _tk_s != tk or len(s_recs) < (MIN_BASELINE_RUNS + MIN_RECENT_RUNS):
                    continue
                recent_s = s_recs[-MIN_RECENT_RUNS:]
                base_s = s_recs[:-MIN_RECENT_RUNS]
                rec_outage = sum(1 for r in recent_s if r["is_transport"] or r["is_quota"]) / len(recent_s)
                rec_def_cnt = sum(1 for r in recent_s if r["is_defect"])
                rec_def_rate = rec_def_cnt / len(recent_s)
                base_def_rate = sum(1 for r in base_s if r["is_defect"]) / len(base_s)
                if rec_outage >= 0.15 or rec_def_cnt < MIN_DEFECT_RECENT_COUNT or rec_def_rate < 0.40 or (rec_def_rate - base_def_rate) < 0.35:
                    continue
                # Strictly completed non-zero-output runs normalized by turns (avoids 0-token failure tautology!)
                base_tpt = [r["output_tokens"] / max(1, r["turns"]) for r in base_s if r["turns"] >= 1 and r["output_tokens"] > 0]
                rec_tpt = [r["output_tokens"] / max(1, r["turns"]) for r in recent_s if r["turns"] >= 1 and r["output_tokens"] > 0]
                if len(base_tpt) >= 4 and len(rec_tpt) >= 2:
                    b_med = statistics.median(base_tpt)
                    r_med = statistics.median(rec_tpt)
                    if b_med > 0 and (r_med / b_med < 0.40 or r_med / b_med > 2.50):
                        ratio = round(r_med / b_med, 2)
                        anomalies.append(
                            {
                                "id": _anom_id("suspected_model_substitution", f"{tk}::{sc}"),
                                "marker": "suspected_model_substitution",
                                "confidence": "medium",
                                "scope": "target_scene",
                                "target_keys": [tk],
                                "scenes": [sc],
                                "shared_key": tk,
                                "evidence": {
                                    "path": "completed_token_distribution_cliff",
                                    "baseline_runs": len(base_s),
                                    "recent_runs": len(recent_s),
                                    "recent_defects": rec_def_cnt,
                                    "defect_delta_pp": round((rec_def_rate - base_def_rate) * 100.0, 1),
                                    "output_per_turn_ratio": ratio,
                                },
                                "summary_en": (
                                    f"Suspected silent model behavior shift on {tk} @ {sc}: defects jumped "
                                    f"+{round((rec_def_rate - base_def_rate) * 100.0, 1)}pp while completed output/turn shifted {ratio}x."
                                ),
                                "summary_zh": (
                                    f"{tk} @ {sc} 疑似上游行为突变/换模：缺陷率骤升 +{round((rec_def_rate - base_def_rate) * 100.0, 1)}%，且完成轮次输出密度变化 {ratio} 倍。"
                                ),
                                "suggested_next_step_en": "Run a read-only Playground A/B test to compare output quality before switching.",
                                "suggested_next_step_zh": "建议先用演练场 A/B 对比实测输出质量，再由人工确认是否切换。",
                                "optimizer_gate": "require_human",
                                "detected_at_ts": round(now_ts, 3),
                            }
                        )
                        substituted_targets.add(tk)
                        break

    # -----------------------------------------------------------------------
    # Priority 4: suspected_upstream_degradation (disjoint baseline vs recent, >= 3 defects)
    # -----------------------------------------------------------------------
    for tk, t_recs in sorted(by_target.items()):
        if tk in attributed_targets_hard or tk in substituted_targets:
            continue
        if len(t_recs) < (MIN_BASELINE_RUNS + MIN_RECENT_RUNS):
            continue
        # Evaluate disjoint tail k=5 when enough data for high confidence, else k=4
        k = 5 if len(t_recs) >= (8 + 5) else MIN_RECENT_RUNS
        recent_t = t_recs[-k:]
        base_t = t_recs[:-k]
        base_ok = sum(1 for r in base_t if r["is_ok"]) / len(base_t)
        base_def = sum(1 for r in base_t if r["is_defect"]) / len(base_t)
        rec_def_cnt = sum(1 for r in recent_t if r["is_defect"])
        rec_def = rec_def_cnt / len(recent_t)
        rec_outage = sum(1 for r in recent_t if r["is_transport"]) / len(recent_t)
        rec_quota = sum(1 for r in recent_t if r["is_quota"]) / len(recent_t)

        if (
            base_ok >= 0.75
            and base_def < 0.15
            and rec_def_cnt >= MIN_DEFECT_RECENT_COUNT
            and rec_def >= 0.40
            and (rec_def - base_def) >= 0.30
            and rec_outage < 0.15
            and rec_quota < 0.15
        ):
            delta_pp = round((rec_def - base_def) * 100.0, 1)
            conf = "high" if (len(base_t) >= 8 and len(recent_t) >= 5 and delta_pp >= 40.0) else "medium"
            anomalies.append(
                {
                    "id": _anom_id("suspected_upstream_degradation", tk),
                    "marker": "suspected_upstream_degradation",
                    "confidence": conf,
                    "scope": "target",
                    "target_keys": [tk],
                    "scenes": sorted({r["scene"] for r in recent_t if r["is_defect"]}),
                    "shared_key": tk,
                    "evidence": {
                        "baseline_runs": len(base_t),
                        "baseline_ok_pct": round(base_ok * 100.0, 1),
                        "recent_runs": len(recent_t),
                        "recent_defects": rec_def_cnt,
                        "recent_defect_pct": round(rec_def * 100.0, 1),
                        "defect_delta_pp": delta_pp,
                    },
                    "summary_en": (
                        f"Suspected upstream quality degradation on {tk}: defect rate jumped +{delta_pp}pp "
                        f"({rec_def_cnt}/{len(recent_t)} recent runs) after {len(base_t)} healthy baseline runs."
                    ),
                    "summary_zh": (
                        f"{tk} 疑似上游质量下降：连续 {len(base_t)} 次稳定基线后，近期缺陷率骤升 +{delta_pp}%（{rec_def_cnt}/{len(recent_t)} 次异常）。"
                    ),
                    "suggested_next_step_en": "Review Diagnose & Fix to pin or promote a healthy alternate model family.",
                    "suggested_next_step_zh": "建议在「诊断与修复」中预览并切换到同档健康备选模型家族。",
                    "optimizer_gate": "allow",
                    "detected_at_ts": round(now_ts, 3),
                }
            )

    # -----------------------------------------------------------------------
    # Priority 5: task_capability_mismatch (light scenes healthy, heavy scene struggling)
    # -----------------------------------------------------------------------
    rows = slo_rows if slo_rows is not None else routing_slos.compute_slo_rows(
        user_config=cfg, pools=pools, state_dir=state_dir, events=raw_events, feedback_map=fb_map, now=now_ts
    )
    rows_by_tk: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_tk.setdefault(str(row.get("target_key") or ""), []).append(row)

    for tk, t_rows in sorted(rows_by_tk.items()):
        if tk in attributed_targets_hard:
            continue
        healthy_light = [
            r
            for r in t_rows
            if r.get("scene") in LIGHT_SCENES
            and int(r.get("runs") or 0) >= 4
            and float(r.get("ok_rate_pct") or 0.0) >= 80.0
            and float(r.get("defect_rate_pct") or 0.0) < 15.0
            and float(r.get("outage_rate_pct") or 0.0) < 15.0
        ]
        struggling_heavy = [
            r
            for r in t_rows
            if r.get("scene") in HEAVY_SCENES
            and int(r.get("runs") or 0) >= 4
            and (float(r.get("timeout_rate_pct") or 0.0) >= 30.0 or float(r.get("defect_rate_pct") or 0.0) >= 30.0)
            and float(r.get("outage_rate_pct") or 0.0) < 15.0
        ]
        if not healthy_light or not struggling_heavy:
            continue
        max_light_n = max(int(r.get("runs") or 0) for r in healthy_light)
        max_heavy_n = max(int(r.get("runs") or 0) for r in struggling_heavy)
        if max_light_n < MIN_CAPABILITY_RUNS and max_heavy_n < MIN_CAPABILITY_RUNS:
            continue
        if (max_light_n + max_heavy_n) < 9:
            continue
        conf = "high" if (max_light_n >= MIN_CAPABILITY_RUNS and max_heavy_n >= MIN_CAPABILITY_RUNS) else "medium"
        heavy_scenes = sorted({str(r["scene"]) for r in struggling_heavy})
        light_scenes = sorted({str(r["scene"]) for r in healthy_light})
        anomalies.append(
            {
                "id": _anom_id("task_capability_mismatch", f"{tk}::{','.join(heavy_scenes)}"),
                "marker": "task_capability_mismatch",
                "confidence": conf,
                "scope": "target_scene",
                "target_keys": [tk],
                "scenes": heavy_scenes,
                "shared_key": tk,
                "evidence": {
                    "healthy_light_scenes": light_scenes,
                    "struggling_heavy_scenes": heavy_scenes,
                    "max_light_runs": max_light_n,
                    "max_heavy_runs": max_heavy_n,
                },
                "summary_en": (
                    f"Task-capability mismatch on {tk}: light scene(s) {', '.join(light_scenes)} stay healthy, "
                    f"while heavy scene(s) {', '.join(heavy_scenes)} struggle."
                ),
                "summary_zh": (
                    f"{tk} 疑似任务超纲：轻量场景（{', '.join(light_scenes)}）保持健康，仅重型场景（{', '.join(heavy_scenes)}）超时/缺陷偏高。"
                ),
                "suggested_next_step_en": f"Pin a stronger worker strictly for {', '.join(heavy_scenes)} while keeping {tk} on light scenes.",
                "suggested_next_step_zh": f"建议仅为 {', '.join(heavy_scenes)} 单独固定更强模型，保留 {tk} 承接轻量场景。",
                "optimizer_gate": "scene_scoped_only",
                "detected_at_ts": round(now_ts, 3),
            }
        )

    # Spec 06 (#348): Attach additive cold-path fingerprint evidence when diagnostic plugin is active.
    try:
        fp_active = any(
            row.get("installed")
            and row.get("enabled")
            and row.get("kind") == "diagnostic"
            and ("diagnostic.fingerprint" in (row.get("provides") or []) or row.get("subtype") == "fingerprint")
            for row in plugin_registry.list_plugins(state_root=state_dir)
        )
    except Exception:
        fp_active = False

    if fp_active and anomalies:
        fp_store = fingerprint_store.load_fingerprint_store(state_dir)
        fp_targets = fp_store.get("targets") if isinstance(fp_store.get("targets"), dict) else {}
        for anom in anomalies:
            if anom.get("marker") not in ("suspected_model_substitution", "suspected_upstream_degradation"):
                continue
            tkeys = anom.get("target_keys") if isinstance(anom.get("target_keys"), list) else []
            matched_ev: list[dict[str, Any]] = []
            for tk in tkeys:
                rec = fp_targets.get(tk)
                if fingerprint_store.is_record_fresh(rec, now_ts=now_ts):
                    lat = rec.get("latest") if isinstance(rec, dict) else {}
                    matched_ev.append({
                        "target_key": tk,
                        "verdict": lat.get("verdict"),
                        "confidence": lat.get("confidence"),
                        "probed_at": lat.get("probed_at"),
                        "summary": lat.get("summary") or {},
                    })
            if matched_ev:
                anom["fingerprint_evidence"] = matched_ev[0] if len(matched_ev) == 1 else matched_ev
            elif tkeys:
                first_tk = str(tkeys[0])
                hint_en = f" Run `offload.py fingerprint run {first_tk}` for active verification."
                hint_zh = f" 可运行 `offload.py fingerprint run {first_tk}` 主动探测验证。"
                if "fingerprint run" not in str(anom.get("suggested_next_step_en") or ""):
                    anom["suggested_next_step_en"] = str(anom.get("suggested_next_step_en") or "") + hint_en
                if "fingerprint run" not in str(anom.get("suggested_next_step_zh") or ""):
                    anom["suggested_next_step_zh"] = str(anom.get("suggested_next_step_zh") or "") + hint_zh

    return anomalies
