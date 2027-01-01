#!/usr/bin/env python3
"""Heterogeneous multi-family diff review council for agent-offload (v1.4).

Dispatches 2 cheap workers from DIFFERENT model families in parallel on the
same `review-diff` task, counting as a single round under `max_rounds=2`, and
returns a structured side-by-side brief for Brain adjudication.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import backends  # noqa: E402
import catalog  # noqa: E402
import guard_policy  # noqa: E402
import role_pool  # noqa: E402

_FAMILY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("glm", "zhipu"),
    ("zhipu", "zhipu"),
    ("kimi", "moonshot"),
    ("moonshot", "moonshot"),
    ("claude", "anthropic"),
    ("anthropic", "anthropic"),
    ("haiku", "anthropic"),
    ("sonnet", "anthropic"),
    ("gemini", "google"),
    ("gemma", "google"),
    ("gpt", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("codex", "openai"),
    ("llama", "meta"),
    ("minimax", "minimax"),
    ("mistral", "mistral"),
    ("devstral", "mistral"),
    ("codestral", "mistral"),
    ("grok", "xai"),
)

_VERDICT_RE = re.compile(
    r"(?im)^\s*(?:[-*+]|#+)?\s*\*{0,2}VERDICT\*{0,2}\s*:\s*\*{0,2}(PASS|NEEDS_FIX|REQUEST_CHANGES)\*{0,2}(?=$|\s|[.,;:!?—–\-])"
)
_NO_ISSUES_RE = re.compile(
    r"(?im)^\s*(?:[-*+]|#+)?\s*\*{0,2}NO_ISSUES_FOUND\*{0,2}(?=$|\s|[.,;:!?—–\-])"
)
_SEV_LINE_RE = re.compile(
    r"(?im)^\s*(?:[-*+]|\d+[.)]|#+)?\s*\*{0,2}\[(HIGH|MEDIUM|LOW)\]\*{0,2}(?=$|\s|[:—–\-.,;)])"
)
DEFAULT_MAX_PER_REVIEWER_CHARS = 2500


def infer_model_family(
    model: str,
    backend: str = "",
    *,
    strict_verified: bool = False,
    user_config: dict[str, Any] | None = None,
    family_hint: str | list[str] | None = None,
) -> str:
    """Resolve a model's provider/architecture family via unified `guard_policy` + catalog.

    Skips `"unknown"` catalog entries so token-anchored `_FAMILY_PATTERNS` always run.
    When ``strict_verified=True`` (§2.2/§4.4), ``model_overrides.family``, ``family_hint``,
    opaque provider prefixes, and ``backend:*`` fallbacks are strictly ignored.
    """
    entry = catalog.lookup_model(model or "", user_config=user_config)
    return guard_policy.infer_model_family(
        model,
        backend,
        strict_verified=strict_verified,
        catalog_family=entry.get("family"),
        user_config=user_config,
        family_hint=family_hint,
    )


def verify_council_family_diversity(reviewers: list[dict[str, Any]]) -> tuple[bool, str]:
    """Verify post-run whether reviewers have verified disjoint model families (§4.4).

    Returns:
      - ``(True, "")`` when all reviewers have verified disjoint families.
      - ``(False, "[COUNCIL_SAME_FAMILY_WARNING: <family>]")`` when >=2 reviewers
        resolve to the same verified family.
      - ``(False, "[COUNCIL_FAMILY_UNVERIFIED]")`` when any reviewer is unverified,
        opaque (``resolved_model_observable=False``), or relies only on hints/overrides.
    """
    verified_fams: list[str] = []
    has_unverified = False
    for r in reviewers:
        if r.get("resolved_model_observable") is False:
            has_unverified = True
            continue
        resolved = str(r.get("resolved_model") or "").strip()
        if resolved:
            fam = infer_model_family(resolved, strict_verified=True)
            if fam in ("unknown", "mixed", "") or fam.startswith("backend:"):
                has_unverified = True
            else:
                verified_fams.append(fam)
            continue
        if r.get("kind") == "route_group":
            has_unverified = True
            continue
        fam = infer_model_family(str(r.get("model") or ""), strict_verified=True)
        if fam in ("unknown", "mixed", "") or fam.startswith("backend:"):
            has_unverified = True
        else:
            verified_fams.append(fam)

    seen: set[str] = set()
    for fam in verified_fams:
        if fam in seen:
            return False, f"[COUNCIL_SAME_FAMILY_WARNING: {fam}]"
        seen.add(fam)

    if has_unverified:
        return False, "[COUNCIL_FAMILY_UNVERIFIED]"
    return True, ""


def _gather_candidates(
    user_config: dict[str, Any] | None,
    council_models: list[str] | None = None,
    *,
    allow_brain: bool = False,
) -> list[dict[str, str]]:
    """Collect ordered candidate {backend, model} entries from explicit args, pools, and backend bindings."""
    cfg = user_config if isinstance(user_config, dict) else {}
    raw_entries: list[dict[str, str]] = []

    if council_models:
        raw_entries.extend(role_pool.parse_pool_spec(council_models, user_config=cfg))
    else:
        for role in ("review_pool", "worker"):
            raw_entries.extend(role_pool.parse_pool_spec((cfg.get("role_pool") or {}).get(role, []), user_config=cfg))
        cfg_backends = cfg.get("backends") if isinstance(cfg.get("backends"), dict) else {}
        for bname, bcfg in cfg_backends.items():
            if not isinstance(bcfg, dict):
                continue
            for mkey in ("worker_model", "model", "fast_model"):
                mval = str(bcfg.get(mkey) or "").strip()
                if mval:
                    raw_entries.append({"backend": str(bname).strip().lower(), "model": mval})
                    break
        # Also consult discovered ready backends (in case env vars bind models)
        for info in backends.discover_backends():
            if info.available and info.default_worker_model:
                raw_entries.append({"backend": info.name, "model": info.default_worker_model})

    dedup: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_entries:
        b = str(item.get("backend") or "").strip().lower()
        m = str(item.get("model") or "").strip()
        if not b or not m:
            continue
        if not allow_brain and backends.is_forbidden_model(m)[0]:
            continue
        key = (b, m)
        if key in seen:
            continue
        seen.add(key)
        if item.get("kind") == "route_group":
            entry_rec = dict(item)
            entry_rec["backend"] = b
            entry_rec["model"] = m
            entry_rec["family"] = infer_model_family(m, b, user_config=cfg, family_hint=item.get("family_hint"))
        else:
            entry_rec = {
                "backend": b,
                "model": m,
                "family": infer_model_family(m, b, user_config=cfg, family_hint=item.get("family_hint")),
            }
        dedup.append(entry_rec)
    return dedup


def select_council_reviewers(
    user_config: dict[str, Any] | None = None,
    *,
    council_models: list[str] | None = None,
    allow_brain: bool = False,
    count: int = 2,
) -> list[dict[str, str]]:
    """Pick `count` (default 2) cheap reviewers from strictly different model families.

    Raises ``ValueError`` with an actionable setup hint if fewer than `count`
    distinct families are available.
    """
    candidates = _gather_candidates(user_config, council_models, allow_brain=allow_brain)
    picked: list[dict[str, str]] = []
    used_families: set[str] = set()
    for cand in candidates:
        fam = cand["family"]
        if fam in used_families:
            continue
        used_families.add(fam)
        picked.append(cand)
        if len(picked) >= count:
            return picked

    found_desc = (
        ", ".join(f"{c['backend']}:{c['model']} ({c['family']})" for c in candidates)
        if candidates
        else "none"
    )
    raise ValueError(
        f"[COUNCIL_CONFIG_ERROR] review-diff --council requires {count} cheap models from different families "
        f"(found {len(picked)} distinct family: {found_desc}). "
        "Configure `role_pool.review_pool` via `offload.py setup --review-pool <backendA:modelA>,<backendB:modelB> --write` "
        "or pass `--council-models backendA:modelA,backendB:modelB`."
    )


def _select_committee_candidates(
    count: int,
    *,
    council_models: list[str] | None = None,
    user_config: dict[str, Any] | None = None,
    allow_brain: bool = False,
) -> tuple[list[dict[str, str]], bool, str]:
    count = max(1, int(count))
    candidates = _gather_candidates(user_config, council_models, allow_brain=allow_brain)
    distinct: list[dict[str, str]] = []
    used_families: set[str] = set()
    for cand in candidates:
        fam = cand["family"]
        if fam in used_families:
            continue
        used_families.add(fam)
        distinct.append(cand)

    if not distinct:
        raise ValueError(
            "[COUNCIL_CONFIG_ERROR] Multi-role committee requires at least one cheap model target. "
            "Configure `role_pool.review_pool` via `offload.py setup --review-pool <backendA:modelA,...>` "
            "or pass `--council-models backendA:modelA,backendB:modelB`."
        )

    picked: list[dict[str, str]] = [dict(distinct[i % len(distinct)]) for i in range(count)]
    family_unverified = False
    warning_parts: list[str] = []
    for cand in picked:
        family = cand["family"]
        if family in ("unknown", "mixed", "") or str(family).startswith("backend:"):
            family_unverified = True
    if family_unverified:
        warning_parts.append("[COUNCIL_FAMILY_UNVERIFIED]")
    distinct_selected = len({c["family"] for c in picked})
    if count >= 2 and distinct_selected < 2:
        family_unverified = True
        warning_parts.append(
            f"[COUNCIL_COMMITTEE_LOW_FAMILY_DIVERSITY: {distinct_selected} distinct family across {count} reviewers]"
        )
    return picked, family_unverified, " ".join(warning_parts)


def select_committee_reviewers(
    count: int,
    *,
    council_models: list[str] | None = None,
    user_config: dict[str, Any] | None = None,
    allow_brain: bool = False,
) -> tuple[list[tuple[str, str, str]], bool, str]:
    """Select ``count`` reviewer slots cycling across distinct model families (Issue #212)."""
    picked, family_unverified, warning = _select_committee_candidates(
        count,
        council_models=council_models,
        user_config=user_config,
        allow_brain=allow_brain,
    )
    slots = [(c["backend"], c["model"], c["family"]) for c in picked]
    return slots, family_unverified, warning


def parse_review_signals(text: str) -> dict[str, Any]:
    """Extract line-anchored severity counts and finding/verdict signal from a brief.

    Supports both de-empowered `review-diff` outputs (no `VERDICT:` header,
    using line-anchored `[HIGH]/[MEDIUM]/[LOW]` findings and `NO_ISSUES_FOUND`)
    and optional legacy Markdown `VERDICT: PASS|NEEDS_FIX|REQUEST_CHANGES` headers.
    Inline prose mentions of `[HIGH]`/`[MEDIUM]`/`[LOW]` are ignored.
    """
    body = text or ""
    high = 0
    medium = 0
    low = 0
    for sev in _SEV_LINE_RE.findall(body):
        tag = sev.upper()
        if tag == "HIGH":
            high += 1
        elif tag == "MEDIUM":
            medium += 1
        elif tag == "LOW":
            low += 1

    explicit_verdicts = _VERDICT_RE.findall(body)
    if explicit_verdicts:
        raw_v = explicit_verdicts[-1].upper()
        verdict = "NEEDS_FIX" if raw_v == "REQUEST_CHANGES" else raw_v
    elif high > 0 or medium > 0:
        verdict = "NEEDS_FIX"
    elif _NO_ISSUES_RE.search(body) or low > 0:
        verdict = "PASS"
    else:
        verdict = "UNKNOWN"

    return {
        "verdict": verdict,
        "high": high,
        "medium": medium,
        "low": low,
    }


def _truncate_reviewer_brief(text: str, max_chars: int, trace_path: str | None = None) -> str:
    """Truncate a reviewer brief cleanly on a line boundary with a trace pointer."""
    raw = (text or "").strip()
    if max_chars <= 0 or len(raw) <= max_chars:
        return raw
    cut = raw[:max_chars]
    nl = cut.rfind("\n")
    if nl > max_chars // 2:
        cut = cut[:nl]
    cut = cut.rstrip()
    if trace_path:
        return f"{cut}\n... [truncated; full brief: {trace_path}]"
    return f"{cut}\n... [truncated]"


def compute_council_agreement(reviewer_summaries: list[dict[str, Any]]) -> str:
    """Summarize consensus across council reviewers."""
    ok_items = [r for r in reviewer_summaries if r.get("ok")]
    if not ok_items:
        return "failed"
    if len(ok_items) < len(reviewer_summaries):
        return "partial"
    verdicts = {r["signals"]["verdict"] for r in ok_items}
    if verdicts == {"PASS"}:
        return "unanimous_pass"
    if verdicts == {"NEEDS_FIX"}:
        return "unanimous_needs_fix"
    return "divergent"


@dataclass
class CouncilReviewerResult:
    """Role metadata attached to committee reviewer results (Issue #212, M2-2).

    Reviewer payloads are plain dicts carrying the same keys (``role_id`` and
    ``scene``), defaulting to empty strings for legacy 2-family council runs.
    """

    role_id: str = ""
    scene: str = ""


@dataclass
class CouncilResult:
    ok: bool
    council_id: str = ""
    scene: str = "review-diff"
    round_num: int = 0
    max_rounds: int = 2
    agreement: str = "unknown"
    reviewers: list[dict[str, Any]] = field(default_factory=list)
    needs_brain_decision: bool = False
    error: str | None = None
    total_cost_usd: float = 0.0
    total_shielded_tokens: int = 0
    diversity_verified: bool = True
    diversity_warning: str = ""
    lang_hint: str = ""
    after_note: str = (
        "Reviewer findings are leads, not orders — Brain adjudicates agreements and "
        "divergences directly against code before fixing; cap review loops at 2 rounds."
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "council_id": self.council_id,
            "scene": self.scene,
            "council": True,
            "round": self.round_num,
            "max_rounds": self.max_rounds,
            "agreement": self.agreement,
            "needs_brain_decision": self.needs_brain_decision,
            "error": self.error,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "total_shielded_tokens": self.total_shielded_tokens,
            "diversity_verified": self.diversity_verified,
            "diversity_warning": self.diversity_warning,
            "reviewers": self.reviewers,
        }

    def format_for_brain(
        self,
        *,
        max_per_reviewer_chars: int = DEFAULT_MAX_PER_REVIEWER_CHARS,
        update_notice: str | None = None,
        lang: str | None = None,
    ) -> str:
        if self.error == "max_rounds_exceeded":
            return (
                f"[MAX_ROUNDS_EXCEEDED] Scene '{self.scene}' (--council) reached its hard round limit "
                f"({self.round_num}/{self.max_rounds}) for this session/repo.\n"
                "Action required: Brain must decide/merge/stop rather than looping further "
                "(pass force=true only to explicitly start a fresh round cycle)."
            )

        lines: list[str]
        is_committee = any(
            str(r.get("role_id") or "").strip() or str(r.get("scene") or "").strip()
            for r in self.reviewers
        )
        labels = ["Reviewer A", "Reviewer B", "Reviewer C"]
        if is_committee:
            lines = [
                f"=== Multi-Role Review Committee (Round {self.round_num}/{self.max_rounds} · {len(self.reviewers)} roles) ===",
            ]
        else:
            lines = [
                f"=== Review Council (Heterogeneous · Round {self.round_num}/{self.max_rounds}) ===",
            ]
        for idx, rev in enumerate(self.reviewers):
            sig = rev.get("signals") or {}
            status = sig.get("verdict", "UNKNOWN") if rev.get("ok") else f"ERROR({rev.get('error') or 'failed'})"
            counts = f"HIGH={sig.get('high', 0)}, MEDIUM={sig.get('medium', 0)}, LOW={sig.get('low', 0)}"
            trace_note = f" | trace={rev['trace_path']}" if rev.get("trace_path") else ""
            if is_committee:
                role_id = str(rev.get("role_id") or rev.get("scene") or "").strip()
                scene_name = str(rev.get("scene") or "").strip()
                lines.append(
                    f"- {role_id} ({scene_name}) · {rev['backend']}/{rev['model']} — "
                    f"SIGNAL: {status} ({counts}){trace_note}"
                )
            else:
                tag = labels[idx] if idx < len(labels) else f"Reviewer {idx + 1}"
                lines.append(
                    f"- {tag} [{rev['family']}] (`{rev['backend']}:{rev['model']}`) — "
                    f"SIGNAL: {status} ({counts}){trace_note}"
                )
        lines.append(f"- Consensus: **{self.agreement}**")
        if self.diversity_warning:
            lines.append(f"- Diversity: {self.diversity_warning}")

        for idx, rev in enumerate(self.reviewers):
            lines.append("")
            if is_committee:
                role_id = str(rev.get("role_id") or rev.get("scene") or "").strip()
                scene_name = str(rev.get("scene") or "").strip()
                lines.append(f"### Role: {role_id} ({scene_name}) · {rev['backend']}/{rev['model']}")
            else:
                tag = labels[idx] if idx < len(labels) else f"Reviewer {idx + 1}"
                lines.append(f"## {tag} — {rev['family']} (`{rev['backend']}:{rev['model']}`)")
            raw_brief = rev.get("text") or rev.get("brain_text") or "(no output)"
            lines.append(
                _truncate_reviewer_brief(
                    raw_brief,
                    max_per_reviewer_chars,
                    trace_path=rev.get("trace_path"),
                )
            )
            unverified = rev.get("unverified_paths") or []
            if unverified:
                shown = "; ".join(unverified[:5])
                more = f" (+{len(unverified) - 5} more)" if len(unverified) > 5 else ""
                lines.append(f"[UNVERIFIED_PATH] Cited [VERIFIED] path(s) failed local check: {shown}{more}")

        if self.after_note:
            lines.append("")
            lines.append(f"[AFTER] {self.after_note}")
        rev_spec = ",".join(f"{r['backend']}:{r['model']}({r['family']})" for r in self.reviewers)
        shield_k = f"{self.total_shielded_tokens / 1000:.1f}k" if self.total_shielded_tokens >= 1000 else str(self.total_shielded_tokens)
        lines.append(
            f"[offload:{self.scene} --council | round={self.round_num}/{self.max_rounds} | "
            f"reviewers={rev_spec} | shielded≈{shield_k} tok | ${self.total_cost_usd:.4f}]"
        )
        if self.reviewers:
            from i18n import get_receipt_config
            from runner import format_ao_receipt

            targets = [f"{r['backend']}/{r['model']}" for r in self.reviewers]
            ok_revs = sum(1 for r in self.reviewers if r.get("ok"))
            status_bits: list[str] = []
            if ok_revs < len(self.reviewers):
                status_bits.append(f"{ok_revs}/{len(self.reviewers)} ok")
            if self.diversity_warning:
                status_bits.append(self.diversity_warning)
            status_note = " · ".join(status_bits)
            sample = "\n".join(
                [self.lang_hint] + [str(r.get("text") or "")[:300] for r in self.reviewers]
            )
            rec_cfg = get_receipt_config(
                backends.load_user_config(),
                cli_lang=lang,
                sample_text=sample,
            )
            lines.append(
                format_ao_receipt(
                    len(self.reviewers),
                    targets,
                    shielded_tokens=self.total_shielded_tokens,
                    cost_usd=self.total_cost_usd,
                    label="council",
                    status_note=status_note,
                    update_notice=update_notice,
                    style=str(rec_cfg["style"]),
                    mode=str(rec_cfg["mode"]),
                    lang=str(rec_cfg["resolved_lang"]),
                    scene=self.scene,
                    redact_targets=bool(rec_cfg["redact_targets"]),
                    capability_band="read",
                )
            )
        return "\n".join(lines)


def _extract_council_excerpt(text: str, max_chars: int = 480) -> str:
    """Extract concise findings excerpt (preferring severity lines) for council audit summary."""
    raw = (text or "").strip()
    if not raw:
        return ""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    sev_lines = [ln for ln in lines if _SEV_LINE_RE.match(ln) or _VERDICT_RE.match(ln) or _NO_ISSUES_RE.match(ln)]
    chosen = "\n".join(sev_lines[:8]) if sev_lines else "\n".join(lines[:6])
    if len(chosen) > max_chars:
        chosen = chosen[: max_chars - 3].rstrip() + "..."
    try:
        import ui_auth as _ua

        for _pat, _repl in _ua._SECRET_REDACT_PATTERNS:
            chosen = _pat.sub(_repl, chosen)
    except Exception:
        pass
    return chosen


def _append_council_audit_event(result: CouncilResult, *, work_dir: str) -> None:
    """Mint `council_id` and append one compact `event='council'` summary record to audit.jsonl."""
    if not result.council_id:
        result.council_id = f"cnc_{uuid.uuid4().hex[:12]}"
    try:
        import audit as _audit

        now_ts = time.time()
        members_payload: list[dict[str, Any]] = []
        for rev in result.reviewers:
            sig = rev.get("signals") if isinstance(rev.get("signals"), dict) else {}
            tp = str(rev.get("trace_path") or "").strip()
            members_payload.append({
                "role_id": str(rev.get("role_id") or ""),
                "scene": str(rev.get("scene") or result.scene),
                "backend": str(rev.get("backend") or ""),
                "model": str(rev.get("model") or ""),
                "family": str(rev.get("family") or ""),
                "ok": bool(rev.get("ok")),
                "error": _audit._redact_error_snippet(rev.get("error"), max_len=160) if rev.get("error") else "",
                "verdict": str(sig.get("verdict") or "UNKNOWN"),
                "high": int(sig.get("high") or 0),
                "medium": int(sig.get("medium") or 0),
                "low": int(sig.get("low") or 0),
                "duration_ms": int(rev.get("duration_ms") or 0),
                "cost_usd": round(float(rev.get("cost_usd") or 0.0), 6),
                "shielded_tokens": int(rev.get("shielded_tokens") or 0),
                "trace_name": os.path.basename(tp) if tp else "",
                "excerpt": _extract_council_excerpt(str(rev.get("text") or ""), max_chars=480),
            })
        record = {
            "schema_version": _audit.AUDIT_SCHEMA_VERSION,
            "event": "council",
            "council_id": result.council_id,
            "ts": now_ts,
            "ts_iso": datetime.datetime.fromtimestamp(now_ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "scene": result.scene,
            "repo": os.path.basename(os.path.abspath(work_dir)) or work_dir,
            "round": result.round_num,
            "max_rounds": result.max_rounds,
            "agreement": result.agreement,
            "ok": result.ok,
            "needs_brain_decision": result.needs_brain_decision,
            "diversity_verified": result.diversity_verified,
            "diversity_warning": str(result.diversity_warning or ""),
            "total_cost_usd": round(result.total_cost_usd, 6),
            "total_shielded_tokens": int(result.total_shielded_tokens),
            "members": members_payload,
        }
        _audit.append_audit_event(record, audit_path=_audit.resolve_audit_path())
    except Exception:
        pass


def _run_multi_role_committee(
    prompt: str,
    *,
    work_dir: str,
    roles: list[str] | None,
    pack: str | None,
    files: list[str] | None,
    council_models: list[str] | None,
    thinking: str | None,
    session_id: str | None,
    allow_brain: bool,
    allow_default_model: bool,
    max_chars: int | None,
    timeout: int | None,
    force: bool,
    handoff_from: str | None,
    allow_cross_repo: bool,
    on_progress: Callable[[dict[str, Any]], None] | None,
    cancel_event: Any,
) -> CouncilResult:
    """Execute a blind multi-role review committee under ONE shared round increment (max_rounds=2)."""
    import plugin_registry
    import runner
    import scenes

    resolved_pack_id: str | None = None
    ordered_inputs: list[str] = []
    if pack:
        try:
            pack_info = plugin_registry.resolve_pack_roles(pack)
        except ValueError as exc:
            raise runner.OffloadPolicyError(str(exc)) from exc
        resolved_pack_id = str(pack_info["pack_id"])
        ordered_inputs.extend(pack_info["members"])
    if roles:
        for raw_role in roles:
            for item in str(raw_role).split(","):
                cleaned = item.strip()
                if cleaned:
                    ordered_inputs.append(cleaned)

    if not ordered_inputs:
        raise runner.OffloadPolicyError("[CONFIG_ERROR] Multi-role review committee requires at least one role.")

    role_entries: list[tuple[str, Any]] = []
    seen_slugs: set[str] = set()
    for raw_item in ordered_inputs:
        try:
            spec = scenes.get_scene(raw_item, cwd=work_dir)
        except ValueError as exc:
            raise runner.OffloadPolicyError(str(exc)) from exc
        if spec.name in seen_slugs:
            continue
        if spec.access != "read" or spec.trust != "read":
            raise runner.OffloadPolicyError(
                f"[CONFIG_ERROR] Multi-role review committee only permits local read-only roles (access=read, trust=read); "
                f"rejected {spec.name!r} (access={spec.access}, trust={spec.trust})."
            )
        seen_slugs.add(spec.name)
        role_id = spec.role_id or plugin_registry.role_id_for_slug(spec.name) or spec.name
        role_entries.append((role_id, spec))

    user_cfg = backends.load_user_config()
    try:
        picked, slot_unverified, slot_warning = _select_committee_candidates(
            len(role_entries),
            council_models=council_models,
            user_config=user_cfg,
            allow_brain=allow_brain,
        )
    except ValueError as exc:
        raise runner.OffloadPolicyError(str(exc)) from exc

    role_slugs = [spec.name for _, spec in role_entries]
    if resolved_pack_id and not roles:
        committee_id = f"committee:{resolved_pack_id}"
    else:
        committee_id = f"committee:{','.join(sorted(role_slugs))}"

    clean_session = runner._sanitize_session_id(session_id)
    max_rounds = 2
    round_key = runner._round_key(committee_id, work_dir, clean_session)
    allowed_round, cur_round = runner.check_and_increment_round(round_key, max_rounds, force=force)
    if not allowed_round:
        return CouncilResult(
            ok=False,
            scene=committee_id,
            round_num=cur_round,
            max_rounds=max_rounds,
            agreement="blocked",
            needs_brain_decision=True,
            error="max_rounds_exceeded",
        )

    def _run_role(role_id: str, spec: Any, cand: dict[str, str]) -> dict[str, Any]:
        role_prompt = (
            f"[BLIND COMMITTEE REVIEW · Role: {role_id} ({spec.name}) · Round {cur_round}/{max_rounds}]\n"
            "Evaluate independently and blind to sibling reviewers. "
            "Include an explicit YAGNI / Anti-Overengineering check.\n\n"
            f"{prompt}"
        )
        try:
            res = runner.run_offload(
                prompt=role_prompt,
                scene=spec.name,
                cwd=work_dir,
                backend=cand["backend"],
                model=cand["model"],
                files=files,
                thinking=thinking,
                allow_brain=allow_brain,
                allow_default_model=allow_default_model,
                max_chars=max_chars,
                timeout=timeout,
                force=force,
                handoff_from=handoff_from,
                allow_cross_repo=allow_cross_repo,
                on_progress=on_progress,
                cancel_event=cancel_event,
                _skip_round_check=True,
                _round_num=cur_round,
                _route_group_def=dict(cand) if cand.get("kind") == "route_group" else None,
            )
            signals = parse_review_signals(res.text)
            return {
                "role_id": role_id,
                "scene": spec.name,
                "backend": cand["backend"],
                "model": cand["model"],
                "family": cand["family"],
                "kind": cand.get("kind"),
                "group_id": cand.get("group_id"),
                "family_hint": cand.get("family_hint"),
                "resolved_model": getattr(res, "resolved_model", None),
                "resolved_model_observable": getattr(res, "resolved_model_observable", None),
                "ok": res.ok,
                "partial": bool(res.partial),
                "error": res.error,
                "config_error": res.config_error,
                "cost_usd": float(res.cost_usd or 0.0),
                "shielded_tokens": int(res.shielded_tokens or 0),
                "duration_ms": int(res.duration_ms or 0),
                "signals": signals,
                "text": res.text,
                "brain_text": res.format_for_brain(),
                "trace_path": res.trace_path,
                "unverified_paths": list(res.unverified_paths or []),
            }
        except Exception as exc:
            return {
                "role_id": role_id,
                "scene": spec.name,
                "backend": cand["backend"],
                "model": cand["model"],
                "family": cand["family"],
                "kind": cand.get("kind"),
                "group_id": cand.get("group_id"),
                "family_hint": cand.get("family_hint"),
                "resolved_model": None,
                "resolved_model_observable": None,
                "ok": False,
                "error": str(exc),
                "config_error": False,
                "cost_usd": 0.0,
                "shielded_tokens": 0,
                "duration_ms": 0,
                "signals": {"verdict": "UNKNOWN", "high": 0, "medium": 0, "low": 0},
                "text": f"[COUNCIL_REVIEWER_ERROR] {exc}",
                "brain_text": f"[COUNCIL_REVIEWER_ERROR] {exc}",
                "trace_path": None,
            }

    results: list[dict[str, Any] | None] = [None] * len(role_entries)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(role_entries)) as pool:
        futs = {
            pool.submit(_run_role, role_id, spec, picked[i]): i
            for i, (role_id, spec) in enumerate(role_entries)
        }
        for fut in concurrent.futures.as_completed(futs):
            idx = futs[fut]
            results[idx] = fut.result()

    final_reviewers = [r for r in results if r is not None]
    any_ok_or_partial = any(r.get("ok") or r.get("partial") for r in final_reviewers)
    if final_reviewers and not any_ok_or_partial:
        runner.decrement_round(round_key)

    agreement = compute_council_agreement(final_reviewers)
    any_ok = any(r.get("ok") for r in final_reviewers)
    total_cost = sum(float(r.get("cost_usd") or 0.0) for r in final_reviewers)
    total_shield = sum(int(r.get("shielded_tokens") or 0) for r in final_reviewers)
    div_ok, div_warning = verify_council_family_diversity(final_reviewers)
    combined_warning = " ".join(part for part in (slot_warning, div_warning) if part and part not in (slot_warning if part == div_warning else "")).strip() or None

    res_obj = CouncilResult(
        ok=any_ok,
        scene=committee_id,
        round_num=cur_round,
        max_rounds=max_rounds,
        agreement=agreement,
        reviewers=final_reviewers,
        needs_brain_decision=(agreement in ("divergent", "unanimous_needs_fix")),
        error=None if any_ok else "council_all_failed",
        total_cost_usd=total_cost,
        total_shielded_tokens=total_shield,
        diversity_verified=(div_ok and not slot_unverified),
        diversity_warning=combined_warning,
        lang_hint=prompt[:400],
    )
    _append_council_audit_event(res_obj, work_dir=work_dir)
    return res_obj


def run_council_review(
    prompt: str,
    *,
    cwd: str | None = None,
    files: list[str] | None = None,
    council_models: list[str] | None = None,
    roles: list[str] | None = None,
    pack: str | None = None,
    thinking: str | None = None,
    session_id: str | None = None,
    allow_brain: bool = False,
    allow_default_model: bool = False,
    max_chars: int | None = None,
    timeout: int | None = None,
    force: bool = False,
    handoff_from: str | None = None,
    allow_cross_repo: bool = False,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: Any = None,
) -> CouncilResult:
    """Run heterogeneous 2-family `review-diff` or multi-role committee under one shared round cap."""
    import runner
    import scenes

    work_dir = os.path.abspath(cwd or os.getcwd())
    if not os.path.isdir(work_dir):
        raise runner.OffloadPolicyError(f"Working directory does not exist: {work_dir}")
    if not prompt or not prompt.strip():
        raise runner.OffloadPolicyError("Prompt must be non-empty.")

    if roles is not None or pack is not None:
        return _run_multi_role_committee(
            prompt,
            work_dir=work_dir,
            roles=roles,
            pack=pack,
            files=files,
            council_models=council_models,
            thinking=thinking,
            session_id=session_id,
            allow_brain=allow_brain,
            allow_default_model=allow_default_model,
            max_chars=max_chars,
            timeout=timeout,
            force=force,
            handoff_from=handoff_from,
            allow_cross_repo=allow_cross_repo,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    try:
        scene_spec = scenes.get_scene("review-diff", cwd=work_dir)
    except ValueError as exc:
        raise runner.OffloadPolicyError(str(exc)) from exc

    user_cfg = backends.load_user_config()
    try:
        picked = select_council_reviewers(
            user_cfg,
            council_models=council_models,
            allow_brain=allow_brain,
            count=2,
        )
    except ValueError as exc:
        raise runner.OffloadPolicyError(str(exc)) from exc

    clean_session = runner._sanitize_session_id(session_id)
    max_rounds = scene_spec.max_rounds or 2
    round_key = runner._round_key(scene_spec.name, work_dir, clean_session)
    allowed_round, cur_round = runner.check_and_increment_round(round_key, max_rounds, force=force)
    if not allowed_round:
        return CouncilResult(
            ok=False,
            scene=scene_spec.name,
            round_num=cur_round,
            max_rounds=max_rounds,
            agreement="blocked",
            needs_brain_decision=True,
            error="max_rounds_exceeded",
        )

    def _run_one(cand: dict[str, str]) -> dict[str, Any]:
        try:
            res = runner.run_offload(
                prompt=prompt,
                scene=scene_spec.name,
                cwd=work_dir,
                backend=cand["backend"],
                model=cand["model"],
                files=files,
                thinking=thinking,
                allow_brain=allow_brain,
                allow_default_model=allow_default_model,
                max_chars=max_chars,
                timeout=timeout,
                force=force,
                handoff_from=handoff_from,
                allow_cross_repo=allow_cross_repo,
                on_progress=on_progress,
                cancel_event=cancel_event,
                _skip_round_check=True,
                _round_num=cur_round,
                _route_group_def=dict(cand) if cand.get("kind") == "route_group" else None,
            )
            signals = parse_review_signals(res.text)
            return {
                "backend": cand["backend"],
                "model": cand["model"],
                "family": cand["family"],
                "kind": cand.get("kind"),
                "group_id": cand.get("group_id"),
                "family_hint": cand.get("family_hint"),
                "resolved_model": getattr(res, "resolved_model", None),
                "resolved_model_observable": getattr(res, "resolved_model_observable", None),
                "ok": res.ok,
                "partial": bool(res.partial),
                "error": res.error,
                "config_error": res.config_error,
                "cost_usd": float(res.cost_usd or 0.0),
                "shielded_tokens": int(res.shielded_tokens or 0),
                "duration_ms": int(res.duration_ms or 0),
                "signals": signals,
                "text": res.text,
                "brain_text": res.format_for_brain(),
                "trace_path": res.trace_path,
                "unverified_paths": list(res.unverified_paths or []),
            }
        except Exception as exc:
            return {
                "backend": cand["backend"],
                "model": cand["model"],
                "family": cand["family"],
                "kind": cand.get("kind"),
                "group_id": cand.get("group_id"),
                "family_hint": cand.get("family_hint"),
                "resolved_model": None,
                "resolved_model_observable": None,
                "ok": False,
                "error": str(exc),
                "config_error": False,
                "cost_usd": 0.0,
                "shielded_tokens": 0,
                "duration_ms": 0,
                "signals": {"verdict": "UNKNOWN", "high": 0, "medium": 0, "low": 0},
                "text": f"[COUNCIL_REVIEWER_ERROR] {exc}",
                "brain_text": f"[COUNCIL_REVIEWER_ERROR] {exc}",
                "trace_path": None,
            }

    results: list[dict[str, Any] | None] = [None] * len(picked)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(picked)) as pool:
        futs = {pool.submit(_run_one, cand): i for i, cand in enumerate(picked)}
        for fut in concurrent.futures.as_completed(futs):
            idx = futs[fut]
            results[idx] = fut.result()

    final_reviewers = [r for r in results if r is not None]
    any_ok_or_partial = any(r.get("ok") or r.get("partial") for r in final_reviewers)
    if final_reviewers and not any_ok_or_partial:
        runner.decrement_round(round_key)

    agreement = compute_council_agreement(final_reviewers)
    any_ok = any(r.get("ok") for r in final_reviewers)
    total_cost = sum(float(r.get("cost_usd") or 0.0) for r in final_reviewers)
    total_shield = sum(int(r.get("shielded_tokens") or 0) for r in final_reviewers)
    div_ok, div_warning = verify_council_family_diversity(final_reviewers)

    res_obj = CouncilResult(
        ok=any_ok,
        scene=scene_spec.name,
        round_num=cur_round,
        max_rounds=max_rounds,
        agreement=agreement,
        reviewers=final_reviewers,
        needs_brain_decision=(agreement in ("divergent", "unanimous_needs_fix")),
        error=None if any_ok else "council_all_failed",
        total_cost_usd=total_cost,
        total_shielded_tokens=total_shield,
        diversity_verified=div_ok,
        diversity_warning=div_warning,
        lang_hint=prompt[:400],
    )
    _append_council_audit_event(res_obj, work_dir=work_dir)
    return res_obj
