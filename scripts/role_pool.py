#!/usr/bin/env python3
"""Role pools, outage-only fallback classification, and the choice-first setup wizard (agent-offload v1.3).

100% stdlib. Fallback is restricted to external availability outages — timeouts, task failures,
read-only violations, circuit-breaker trips, and auth/config errors NEVER escalate to another model.
Forbidden/flagship models are stripped from every pool so fallback can never reach a flagship.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import acp_client  # noqa: E402
import backends  # noqa: E402
import catalog  # noqa: E402
from i18n import t  # noqa: E402

ROLE_NAMES = ("worker", "fast", "review_pool")

# External availability outages only. Order matters for the first match.
_OUTAGE_PATTERNS: tuple[tuple[str, str], ...] = (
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
    ("not found on path", "cli_missing"),
    ("command not found", "cli_missing"),
    ("no such file or directory", "cli_missing"),
    ("cli not found", "cli_missing"),
    ("not installed", "cli_missing"),
    ("is not available", "cli_missing"),
    ("econnrefused", "provider_unavailable"),
    ("connection refused", "provider_unavailable"),
)


def _entry(backend: str, model: str, billing: str | None = None) -> dict[str, str]:
    out = {"backend": backend.strip(), "model": model.strip()}
    if billing:
        norm = catalog.normalize_billing_mode(billing, default="")
        if norm:
            out["billing"] = norm
    return out


def _label(entry: dict[str, str]) -> str:
    return f"{entry['backend']}:{entry['model']}"


def parse_pool_spec(raw: str | dict | list) -> list[dict[str, str]]:
    """Normalize pool specs to ordered, de-duplicated ``[{backend, model}, ...]``.

    Accepts ``"backend:model"`` / ``"backend=model"`` strings, ``{"backend", "model"}``
    dicts, or a list mixing both.
    """
    items: list[Any]
    if raw is None:
        return []
    if isinstance(raw, (str, dict)):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []

    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        backend = ""
        model = ""
        billing: str | None = None
        if isinstance(item, dict):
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
        out.append(_entry(backend, model, billing))
    return out


def filter_safe_pool_entries(
    entries, *, forbidden=None
) -> tuple[list[dict[str, str]], list[str]]:
    """Strip forbidden/flagship entries and uncontrolled (`model_control='none'`) ACP agents."""
    safe: list[dict[str, str]] = []
    skipped: list[str] = []
    cfg_cache: dict[str, Any] | None = None
    for entry in parse_pool_spec(entries) if not _looks_parsed(entries) else entries:
        backend_name = str(entry["backend"])
        model = str(entry.get("model") or "")
        forbidden_hit, _rule = backends.is_forbidden_model(model, forbidden)
        if forbidden_hit:
            skipped.append(_label(entry))
            continue
        if backend_name == "acp":
            if cfg_cache is None:
                cfg_cache = backends.load_user_config()
            spec, _exe = acp_client.resolve_acp_agent(user_config=cfg_cache, allow_none_control=False)
            if spec is None or spec.model_control == "none":
                skipped.append(_label(entry))
                continue
        entry_out: dict[str, str] = {"backend": backend_name, "model": model}
        if isinstance(entry, dict) and entry.get("billing"):
            entry_out["billing"] = catalog.normalize_billing_mode(entry.get("billing"))
        safe.append(entry_out)
    return safe, skipped


def _looks_parsed(entries) -> bool:
    return isinstance(entries, list) and all(isinstance(e, dict) and "backend" in e and "model" in e for e in entries)


def get_role_pool(
    role: str, user_config: dict | None = None, *, forbidden=None
) -> list[dict[str, str]]:
    """Read ``role_pool.<role>`` preserving primary -> backup order, minus forbidden entries."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw = (cfg.get("role_pool") or {}).get(role, []) if isinstance(cfg.get("role_pool"), dict) else []
    safe, _skipped = filter_safe_pool_entries(raw or [], forbidden=forbidden)
    return safe


def classify_outage_error(
    error_text: str | None,
    *,
    timed_out: bool = False,
    config_error: bool = False,
    read_only_violation: bool = False,
    circuit_breaker_tripped: bool = False,
    cli_missing: bool = False,
) -> str | None:
    """Classify ONLY external availability outages as fallback-eligible.

    Timeouts, read-only violations, and circuit-breaker trips ALWAYS return ``None``
    (never fall back). Generic task/model failures and auth/config errors (401/403,
    invalid model) also return ``None``.
    """
    if timed_out or read_only_violation or circuit_breaker_tripped:
        return None
    if cli_missing:
        return "cli_missing"
    if config_error:
        return None
    haystack = (error_text or "").lower()
    if haystack.strip():
        for needle, label in _OUTAGE_PATTERNS:
            if needle in haystack:
                return label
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
