#!/usr/bin/env python3
"""Setup wizard, discovery, connectivity smoke probes, and ``offload.py show`` helpers (#114).

Leaf module extracted from ``scripts/runner.py`` (pure stdlib + lower-layer leaf modules;
never imports ``runner``, ``offload``, ``jobs``, ``council``, ``mcp_server``, or ``ui``).
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from acp_client import AcpPolicyError, call_acp_backend  # noqa: E402
from api_client import ApiPolicyError, call_api_backend  # noqa: E402
from backends import (  # noqa: E402
    NON_LISTABLE_HINTS,
    build_backend_command,
    classify_config_error,
    discover_backends,
    generate_mcp_snippets,
    is_forbidden_model,
    load_user_config,
    parse_generic_output,
    resolve_backend,
    save_user_config,
    scan_all_backends,
    user_config_path,
)
import job_store  # noqa: E402
from job_store import OffloadPolicyError, PLUGIN_ROOT  # noqa: E402
from role_pool import (  # noqa: E402
    apply_role_pool_to_config,
    build_setup_choices,
    get_role_pool,
    run_interactive_setup_wizard,
)
from scenes import list_project_scene_trust_status, list_scenes_summary  # noqa: E402
from stream_parser import (  # noqa: E402
    _prepare_cli_prompt,
    _run_subprocess_pgkill,
    parse_pi_ndjson,
)

OFFLOAD_CLI_SCRIPT = PLUGIN_ROOT / "scripts" / "offload.py"


def format_discovery(
    cwd: str | None = None,
    *,
    lang: str = "en",
    discover_backends_fn: Any = None,
) -> str:
    from i18n import t

    backends = (discover_backends_fn or discover_backends)()
    scenes = list_scenes_summary(cwd)
    lines = [t("discovery.backends", lang)]
    unbound_installed: list[str] = []
    for b in backends:
        mark = "✅" if b.available else "—"
        guard = "guard=yes" if b.supports_runtime_guard else "guard=no"
        resume = "resume=yes" if b.supports_resume else "resume=no"
        if b.available and b.name != "custom" and not (b.default_worker_model or b.default_fast_model):
            unbound_installed.append(b.name)
            models = t("discovery.unbound", lang)
        else:
            models = t(
                "discovery.models",
                lang,
                worker=b.default_worker_model or "unbound",
                fast=b.default_fast_model or "unbound",
            )
        lines.append(
            f"- {mark} `{b.name}` ({guard}, {resume}, {models}) — "
            f"{b.binary or t('discovery.not_found', lang)}"
        )
    if unbound_installed:
        offload_script = OFFLOAD_CLI_SCRIPT
        lines.append(
            t(
                "discovery.unbound_note",
                lang,
                names=", ".join(unbound_installed),
                script=offload_script,
            )
        )
    lines.append(t("discovery.scenes", lang))
    for s in scenes:
        rounds_part = f", max_rounds={s['max_rounds']}" if s.get("max_rounds") else ""
        lines.append(
            f"- `{s['name']}` (access={s['access']}, tier={s['tier']}, default_thinking={s['default_thinking']}, "
            f"max_turns={s['max_turns']}{rounds_part})"
        )
    return "\n".join(lines)


def _run_smoke_probe(
    backend_name: str,
    model: str | None,
    timeout: int = 25,
    *,
    resolve_backend_fn: Any = None,
    run_subprocess_fn: Any = None,
    call_api_fn: Any = None,
) -> dict[str, Any]:
    """Run a tiny isolated connectivity check without polluting circuit breaker or round counters."""
    try:
        binfo = (resolve_backend_fn or resolve_backend)(backend_name)
    except Exception as exc:
        return {"ok": False, "backend": backend_name, "model": model, "error": str(exc)}
    if not model and binfo.name != "custom":
        return {"ok": False, "backend": backend_name, "model": None, "error": "no cheap model bound for smoke test"}

    if binfo.name == "api":
        try:
            api_res = (call_api_fn or call_api_backend)(
                sys_prompt="Connectivity check. Reply with exactly: OK",
                user_prompt="Reply with exactly: OK",
                model=model or "",
                cwd=os.getcwd(),
                files=None,
                max_chars=200,
                timeout=timeout,
                user_config=load_user_config(),
            )
        except ApiPolicyError as exc:
            return {"ok": False, "backend": "api", "model": model, "error": str(exc)}
        return {
            "ok": bool(api_res.get("ok")),
            "backend": "api",
            "model": model,
            "duration_ms": int(api_res.get("duration_ms") or 0),
            "reply": (api_res["parsed"].get("text") or "")[:120],
            "error": api_res.get("config_error") or api_res.get("error"),
        }

    if binfo.name == "acp":
        try:
            acp_res = call_acp_backend(
                sys_prompt="Connectivity check. Reply with exactly: OK",
                user_prompt="Reply with exactly: OK",
                model=model,
                cwd=os.getcwd(),
                trust="read",
                access="read",
                timeout=timeout,
                user_config=load_user_config(),
                is_forbidden_fn=is_forbidden_model,
            )
        except AcpPolicyError as exc:
            return {"ok": False, "backend": "acp", "model": model, "error": str(exc)}
        return {
            "ok": bool(acp_res.get("ok")),
            "backend": "acp",
            "model": acp_res.get("verified_model") or model,
            "duration_ms": int(acp_res.get("duration_ms") or 0),
            "reply": (acp_res["parsed"].get("text") or "")[:120],
            "error": acp_res.get("config_error") or acp_res.get("error"),
        }

    smoke_sys_prompt, smoke_final_prompt, smoke_at_files, prompt_spill = _prepare_cli_prompt(
        binfo,
        sys_prompt="Connectivity check. Reply with exactly: OK",
        final_prompt="Reply with exactly: OK",
        at_files=[],
        spill_dir=job_store.STATE_DIR / "prompts",
    )
    cmd, _, _ = build_backend_command(
        binfo,
        access="read",
        tier="fast",
        sys_prompt=smoke_sys_prompt,
        final_prompt=smoke_final_prompt,
        model=model,
        thinking="low",
        session_dir=job_store.SESSION_DIR,
        session_id=None,
        allow_read=False,
        web=False,
        fff=False,
        context_files=False,
        at_files=smoke_at_files,
    )
    env = os.environ.copy()
    env["AGENT_OFFLOAD_DEPTH"] = "1"
    env.setdefault("NO_COLOR", "1")
    t0 = time.monotonic()
    try:
        proc = (run_subprocess_fn or _run_subprocess_pgkill)(cmd, cwd=os.getcwd(), env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "backend": binfo.name,
            "model": model,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "error": f"smoke test timed out after {timeout}s",
        }
    except OSError as exc:
        return {"ok": False, "backend": binfo.name, "model": model, "error": str(exc)}
    finally:
        prompt_spill.cleanup()

    dur_ms = int((time.monotonic() - t0) * 1000)
    parsed = parse_pi_ndjson(proc.stdout) if binfo.name == "pi" else parse_generic_output(binfo.name, proc.stdout)
    err = parsed.get("error")
    cfg_err = classify_config_error(proc.stderr or "", proc.returncode, err or "")
    text = (parsed.get("text") or "").strip()
    ok = proc.returncode == 0 and not err and not cfg_err and bool(text)
    return {
        "ok": ok,
        "backend": binfo.name,
        "model": model,
        "duration_ms": parsed.get("duration_ms") or dur_ms,
        "reply": text[:120],
        "error": cfg_err or err or (f"exit_code={proc.returncode}" if proc.returncode != 0 else (None if ok else "empty_response")),
    }


def _parse_bind_specs(bind: list[str] | None) -> dict[str, tuple[str, str]]:
    """Parse `--bind backend=worker[:fast]` items (e.g. `claude=haiku` or `pi=m1:m2`)."""
    parsed: dict[str, tuple[str, str]] = {}
    for raw in bind or []:
        s = str(raw).strip()
        if not s:
            continue
        if "=" not in s:
            raise OffloadPolicyError(f"Invalid --bind format {s!r}: expected `backend=model` (e.g. `claude=haiku`).")
        bname, mspec = s.split("=", 1)
        bname = bname.strip().lower()
        mspec = mspec.strip()
        if not bname or not mspec:
            raise OffloadPolicyError(f"Invalid --bind format {s!r}: backend and model must both be non-empty.")
        if ":" in mspec and mspec.count(":") == 1 and "/" not in mspec.split(":", 1)[1]:
            # Avoid splitting Ollama tags like `ollama/llama3.1:8b` unless both halves look like model ids?
            # Use comma `worker,fast` if user wants distinct worker & fast models without breaking Ollama tags!
            w_mod, f_mod = mspec, mspec
        elif "," in mspec:
            w_part, f_part = mspec.split(",", 1)
            w_mod = w_part.strip()
            f_mod = f_part.strip() or w_mod
        else:
            w_mod, f_mod = mspec, mspec
        for candidate in (w_mod, f_mod):
            hit, bad = is_forbidden_model(candidate)
            if hit:
                raise OffloadPolicyError(
                    f"Refused --bind {s!r}: model {candidate!r} matches forbidden frontier tier {bad!r}."
                )
        parsed[bname] = (w_mod, f_mod)
    return parsed


def run_setup(
    *,
    write: bool = False,
    smoke: bool = False,
    default_backend: str | None = None,
    bind: list[str] | None = None,
    timeout: int = 8,
    smoke_timeout: int = 25,
    brain_model: str | None = None,
    worker_pool: list[str] | None = None,
    fast_pool: list[str] | None = None,
    review_pool: list[str] | None = None,
    brain_billing: str | None = None,
    worker_billing: str | None = None,
    probe: bool = False,
    probe_timeout: float = 2.0,
    migrate_groups: bool = False,
    scan_all_backends_fn: Any = None,
    smoke_probe_fn: Any = None,
    load_user_config_fn: Any = None,
) -> dict[str, Any]:
    explicit_binds = _parse_bind_specs(bind)
    scans = (scan_all_backends_fn or scan_all_backends)(timeout=timeout)
    existing = (load_user_config_fn or load_user_config)()
    proposed: dict[str, Any] = dict(existing)
    backends_cfg: dict[str, Any] = dict(existing.get("backends") or {})

    installed_names: list[str] = []
    installed_ready: list[str] = []
    needs_manual_bind: list[str] = []
    flagship_only_backends: list[str] = []
    setup_warnings: list[str] = []

    for bname, (w_mod, f_mod) in explicit_binds.items():
        cur = dict(backends_cfg.get(bname) or {}) if isinstance(backends_cfg.get(bname), dict) else {}
        cur["worker_model"] = w_mod
        cur["fast_model"] = f_mod
        backends_cfg[bname] = cur

    for item in scans:
        if not item.get("installed"):
            continue
        name = item["name"]
        installed_names.append(name)
        recs = item.get("recommendations") or {}
        cur = dict(backends_cfg.get(name) or {}) if isinstance(backends_cfg.get(name), dict) else {}
        rec_worker = recs.get("worker_model")
        rec_fast = recs.get("fast_model")
        if rec_worker and not cur.get("worker_model"):
            cur["worker_model"] = rec_worker
        if rec_fast and not cur.get("fast_model"):
            cur["fast_model"] = rec_fast
        if cur:
            backends_cfg[name] = cur
        if recs.get("fallback_reason") == "only_non_flagship_model" and name not in explicit_binds:
            setup_warnings.append(
                f"Backend '{name}' only exposed unclassified model(s); bound `{rec_worker}` (`only_non_flagship_model`). "
                "Verify it is a cheap/local model before heavy runs."
            )
        if cur.get("worker_model") or cur.get("fast_model") or name == "custom":
            installed_ready.append(name)
        elif recs.get("fallback_reason") == "flagship_only" or item.get("auth_status") == "flagship_only":
            flagship_only_backends.append(name)
        else:
            needs_manual_bind.append(name)

    chosen_default: str | None = (default_backend or "").strip().lower() or None
    if chosen_default and chosen_default not in installed_ready:
        setup_warnings.append(
            f"Requested default backend '{chosen_default}' is not bound/ready yet."
        )
    if not chosen_default:
        prev_def = str(existing.get("default_backend") or "").strip().lower()
        if prev_def and prev_def in installed_ready:
            chosen_default = prev_def
        elif "pi" in installed_ready:
            chosen_default = "pi"
        elif installed_ready:
            chosen_default = installed_ready[0]
        else:
            chosen_default = None

    ready = bool(chosen_default and chosen_default in installed_ready)
    if chosen_default:
        proposed["default_backend"] = chosen_default
    else:
        proposed.pop("default_backend", None)
    proposed["backends"] = backends_cfg

    choices = build_setup_choices(
        scans,
        installed_names,
        user_config=existing,
        probe=probe,
        probe_timeout=probe_timeout,
        probe_fn=_run_smoke_probe,
    )
    if brain_model or worker_pool or fast_pool or review_pool or brain_billing or worker_billing or choices.get("detected_flagships"):
        proposed = apply_role_pool_to_config(
            proposed,
            brain_model=brain_model,
            worker_pool=worker_pool,
            fast_pool=fast_pool,
            review_pool=review_pool,
            detected_flagships=choices.get("detected_flagships") or None,
            brain_billing=brain_billing,
            worker_billing=worker_billing,
        )
    if worker_billing:
        import catalog as _catalog
        norm_wb = _catalog.normalize_billing_mode(worker_billing)
        bmap = dict(proposed.get("backends") or {})
        for bname in installed_ready:
            cur = dict(bmap.get(bname) or {}) if isinstance(bmap.get(bname), dict) else {}
            cur["billing"] = norm_wb
            bmap[bname] = cur
        proposed["backends"] = bmap

    import role_pool as _rp
    migration_summary: dict[str, Any] | None = None
    if migrate_groups:
        mig = _rp.build_route_group_migration(proposed)
        proposed = mig["config"]
        migration_summary = {
            "added": mig["added"],
            "rewrites": mig["rewrites"],
        }
    unmigrated_groups = _rp.detect_unmigrated_group_aliases(proposed)
    for ug in unmigrated_groups:
        setup_warnings.append(
            f"Detected gateway group alias `{ug['model']}` on `{ug['source']}`; register `route_groups.{ug['suggested_group_id']}` "
            f"and reference `group:{ug['suggested_group_id']}` in `role_pool` for accurate scoring, billing & failover."
        )

    written_path: str | None = None
    write_skipped_reason: str | None = None
    has_migration_changes = bool(
        migration_summary and (migration_summary.get("added") or migration_summary.get("rewrites"))
    )
    if write:
        if ready or (migrate_groups and has_migration_changes):
            written_path = str(save_user_config(proposed))
        else:
            write_skipped_reason = (
                "No runnable backend with a bound cheap model yet — skipped writing an unusable config. "
                "Pass `--bind <backend>=<cheap-model> --write` or configure `custom`."
            )

    smoke_result: dict[str, Any] | None = None
    if smoke:
        if not ready or not chosen_default:
            smoke_result = {
                "ok": False,
                "backend": chosen_default or "none",
                "model": None,
                "error": "no ready backend with a bound model for smoke test (run with `--bind <backend>=<model> --write` first)",
            }
        else:
            t_cfg = backends_cfg.get(chosen_default) or {}
            smoke_model = t_cfg.get("fast_model") or t_cfg.get("worker_model")
            smoke_result = (smoke_probe_fn or _run_smoke_probe)(chosen_default, smoke_model, timeout=smoke_timeout)

    snippets = generate_mcp_snippets(PLUGIN_ROOT)
    return {
        "ready": ready,
        "config_path": str(user_config_path()),
        "written": bool(written_path),
        "written_path": written_path,
        "write_skipped_reason": write_skipped_reason,
        "default_backend": chosen_default,
        "installed_backends": installed_names,
        "ready_backends": installed_ready,
        "needs_manual_bind": needs_manual_bind,
        "flagship_only_backends": flagship_only_backends,
        "warnings": setup_warnings,
        "scans": scans,
        "choices": choices,
        "proposed_config": proposed,
        "smoke": smoke_result,
        "mcp_snippets": snippets,
        **({"migration": migration_summary} if migration_summary is not None else {}),
    }


def format_setup_report(report: dict[str, Any], *, lang: str = "en") -> str:
    from i18n import t

    offload_script = OFFLOAD_CLI_SCRIPT
    lines: list[str] = [t("setup.title", lang), ""]
    status_badge = t("setup.badge_ready", lang) if report.get("ready") else t("setup.badge_not_ready", lang)
    lines.append(t("setup.status", lang, badge=status_badge))
    if report["written"]:
        cfg_state = t("setup.cfg_written", lang)
    elif report.get("write_skipped_reason"):
        cfg_state = t("setup.cfg_not_written", lang, reason=report["write_skipped_reason"])
    else:
        cfg_state = t("setup.cfg_dry_run", lang)
    lines.append(t("setup.config_path", lang, path=report["config_path"], state=cfg_state))
    lines.append(
        t("setup.default_backend", lang, backend=report["default_backend"] or t("setup.none", lang))
    )
    for w in report.get("warnings") or []:
        lines.append(t("setup.warning", lang, warning=w))
    mig = report.get("migration")
    if isinstance(mig, dict):
        added = mig.get("added") or []
        rewrites = mig.get("rewrites") or []
        lines.append(
            f"- route_groups migration: added {len(added)} group(s), rewrote {len(rewrites)} pool entry(s)."
        )
    lines.append("")
    lines.append(t("setup.backends_header", lang))

    choices = report.get("choices") or {}
    if choices:
        lines.append("")
        lines.append(t("setup.choices_header", lang))
        brain_ref = choices.get("brain_reference")
        brain_rec = brain_ref.get("recommended") if isinstance(brain_ref, dict) else brain_ref
        lines.append(t("setup.brain_ref", lang, model=brain_rec or t("setup.none", lang)))
        flagships = choices.get("detected_flagships") or []
        lines.append(
            t(
                "setup.flagships",
                lang,
                models=(
                    ", ".join(f"`{m}`" for m in flagships[:8])
                    if flagships
                    else t("setup.none", lang)
                )
                + (
                    t("setup.flagships_more", lang, count=len(flagships) - 8)
                    if len(flagships) > 8
                    else ""
                ),
            )
        )
        for key, label in (
            ("worker", "worker"),
            ("fast", "fast"),
            ("review_pool", "review"),
        ):
            raw_pool = choices.get(key)
            if isinstance(raw_pool, dict):
                pool = list(raw_pool.get("recommended") or [])
            elif isinstance(raw_pool, list):
                pool = raw_pool
            else:
                pool = []
            if not pool:
                lines.append(t("setup.recommended_pool_none", lang, label=label))
                continue
            rendered = []
            for entry in pool[:6]:
                if isinstance(entry, dict):
                    b = entry.get("backend") or "?"
                    m = entry.get("model") or "?"
                    rendered.append(f"`{b}:{m}`")
                else:
                    rendered.append(f"`{entry}`")
            extra = t("setup.flagships_more", lang, count=len(pool) - 6) if len(pool) > 6 else ""
            lines.append(
                t("setup.recommended_pool", lang, label=label, models=", ".join(rendered) + extra)
            )
    lines.append("")

    ready_set = set(report.get("ready_backends") or [])
    for s in report["scans"]:
        name = s["name"]
        if not s.get("installed"):
            lines.append(t("setup.not_installed", lang, name=name))
            continue
        recs = s.get("recommendations") or {}
        cheap_n = len(recs.get("cheap") or []) + len(recs.get("fast") or [])
        flag_n = len(recs.get("flagship") or [])
        uncl_list = recs.get("unclassified") or []
        status = s.get("auth_status") or "unknown"
        icon = "✅" if name in ready_set else "⚠️"
        lines.append(
            t(
                "setup.scan_line",
                lang,
                icon=icon,
                name=name,
                binary=s.get("binary"),
                status=status,
                models=len(s.get("models") or []),
                cheap=cheap_n,
                unclassified=len(uncl_list),
                flagship=flag_n,
            )
        )
        if s.get("cold_start_note"):
            lines.append(t("setup.cold_start", lang, note=s["cold_start_note"]))
        if s.get("scan_error"):
            lines.append(t("setup.scan_issue", lang, error=s["scan_error"]))
        if s.get("scan_note"):
            lines.append(t("setup.scan_note", lang, note=s["scan_note"]))
        if recs.get("worker_model") or recs.get("fast_model"):
            fb_tag = f" ({recs['fallback_reason']})" if recs.get("fallback_reason") else ""
            lines.append(
                t(
                    "setup.recommended_models",
                    lang,
                    fb_tag=fb_tag,
                    worker=recs.get("worker_model") or t("setup.none", lang),
                    fast=recs.get("fast_model") or t("setup.none", lang),
                )
            )
        if uncl_list:
            u_prev = ", ".join(f"`{m}`" for m in uncl_list[:6])
            u_extra = t("setup.flagships_more", lang, count=len(uncl_list) - 6) if len(uncl_list) > 6 else ""
            lines.append(t("setup.unclassified", lang, models=u_prev + u_extra))
        if recs.get("flagship"):
            preview = ", ".join(f"`{m}`" for m in recs["flagship"][:6])
            extra = (
                t("setup.flagships_more", lang, count=len(recs["flagship"]) - 6)
                if len(recs["flagship"]) > 6
                else ""
            )
            lines.append(t("setup.flagship_blocked", lang, models=preview + extra))
        if recs.get("fallback_reason") == "flagship_only":
            lines.append(t("setup.flagship_only_action", lang))
        hint = s.get("manual_bind_hint")
        if hint and name not in ready_set:
            lines.append(
                t(
                    "setup.quick_bind",
                    lang,
                    script=offload_script,
                    example=hint["bind_example"],
                )
            )

    if not report.get("installed_backends"):
        lines.append(t("setup.no_cli_header", lang))
        lines.append(t("setup.no_cli_body", lang))
        lines.append("```bash")
        lines.append('export OFFLOAD_CUSTOM_CMD="ollama run qwen2.5-coder:14b {prompt}"')
        lines.append("```")

    lines.append(t("setup.proposed_config_header", lang))
    lines.append("```json")
    lines.append(json.dumps(report["proposed_config"], ensure_ascii=False, indent=2))
    lines.append("```")

    if report.get("smoke") is not None:
        sm = report["smoke"]
        lines.append(t("setup.smoke_header", lang))
        if sm.get("ok"):
            lines.append(
                t(
                    "setup.smoke_ok",
                    lang,
                    backend=sm["backend"],
                    model=sm.get("model") or t("setup.default_model", lang),
                    reply=sm.get("reply"),
                    seconds=float(sm.get("duration_ms") or 0) / 1000.0,
                )
            )
        else:
            lines.append(
                t(
                    "setup.smoke_fail",
                    lang,
                    backend=sm["backend"],
                    model=sm.get("model") or t("setup.default_model", lang),
                    error=sm.get("error"),
                )
            )

    snips = report["mcp_snippets"]
    lines.append(t("setup.mcp_header", lang))
    lines.append(t("setup.mcp_antigravity", lang))
    lines.append("```json")
    lines.append(snips["antigravity"])
    lines.append("```")
    lines.append(t("setup.mcp_claude_code", lang))
    lines.append("```bash")
    lines.append(snips["claude_code"])
    lines.append("```")
    if snips.get("claude_code_hook"):
        lines.append(t("setup.mcp_hook", lang))
        lines.append("```json")
        lines.append(snips["claude_code_hook"])
        lines.append("```")
    lines.append(t("setup.mcp_codex", lang))
    lines.append("```toml")
    lines.append(snips["codex"].rstrip())
    lines.append("```")
    return "\n".join(lines)


_SCENE_WHEN_HINTS: dict[str, dict[str, str]] = {
    "research": {
        "en": "Read-only exploration (>2 files / >200 lines / call-graph / logs); tags [VERIFIED]/[INFERRED]",
        "zh": "只读调研（>2 文件 / >200 行 / 调用链 / 日志）；强制 [VERIFIED]/[INFERRED]",
    },
    "exec": {
        "en": "Scoped multi-file edits + fast targeted tests (declare exact files)",
        "zh": "限定范围的多文件修改 + 快速定向单测（需声明精确 files）",
    },
    "fast": {
        "en": "Pure extraction, summaries, formatting cleanup (tool-less, <1s via api)",
        "zh": "纯文本提取、摘要、格式整理（无需工具，api 后端 <1s）",
    },
    "independent-plan": {
        "en": "Blind parallel architecture proposal (NEVER pass Brain's draft)",
        "zh": "盲出独立架构方案（绝不喂 Brain 草稿）",
    },
    "check-plan": {
        "en": "Fact-check Brain's finished plan against repo files before coding (max 2 rounds)",
        "zh": "编码前对照真实仓库核验方案事实与风险（上限 2 轮）",
    },
    "review-diff": {
        "en": "De-empowered adversarial diff audit (HIGH/MEDIUM/LOW + Round-2 re-check, --council)",
        "zh": "去权对抗式 diff 审查（HIGH/MEDIUM/LOW + 二轮轻量复核，支持 --council）",
    },
    "fact-check": {
        "en": "External web verification table (requires --web or --allow-external)",
        "zh": "外部网页逐条事实核查表（需 --web 或 --allow-external）",
    },
}


def build_show_payload(
    cwd: str | None = None,
    *,
    load_user_config_fn: Any = None,
    discover_backends_fn: Any = None,
    state_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Build structured self-describing runtime summary for `offload.py show --json`."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    cfg = (load_user_config_fn or load_user_config)()
    script_path = str(OFFLOAD_CLI_SCRIPT)
    discovered = (discover_backends_fn or discover_backends)()
    ready = [
        {
            "name": b.name,
            "worker_model": b.default_worker_model,
            "fast_model": b.default_fast_model,
            "supports_resume": b.supports_resume,
        }
        for b in discovered
        if b.available and (b.default_worker_model or b.default_fast_model or b.name == "custom")
    ]
    pools = {
        role: [f"{e['backend']}:{e['model']}" for e in get_role_pool(role, cfg)]
        for role in ("worker", "fast", "review_pool")
    }
    scenes_list = list_scenes_summary(work_dir)
    for sc in scenes_list:
        hints = _SCENE_WHEN_HINTS.get(sc["name"], {})
        sc["when"] = hints.get("en", "")
    trust_status = list_project_scene_trust_status(work_dir, config=cfg)
    import catalog as _catalog
    import guard_policy as _guard_policy
    import host_compiler as _host_compiler
    import i18n as _i18n
    import role_pool as _rp
    import routing_scores as _rs
    receipt_cfg = _i18n.get_receipt_config(cfg)
    telemetry_cfg = _i18n.get_telemetry_config(cfg)
    eff_policy = _guard_policy.resolve_effective_policy(cwd=work_dir)
    native_manifest = _host_compiler.load_native_manifest()
    native_agent_models = {
        k: str(rec.get("model") or "")
        for k, rec in sorted((native_manifest.get("agents") or {}).items())
        if isinstance(rec, dict) and rec.get("model")
    }
    bud_cfg = cfg.get("budget") if isinstance(cfg.get("budget"), dict) else {}
    brain_bill = _catalog.get_brain_billing(cfg)
    worker_bill_map: dict[str, str] = {}
    for b in ready:
        bname = b["name"]
        w_bill = _catalog.get_worker_billing(bname, b.get("worker_model") or b.get("fast_model"), cfg)
        b["billing"] = w_bill
        worker_bill_map[bname] = w_bill
    score_rows = _rs.list_scores(state_dir=state_dir if state_dir is not None else job_store.STATE_DIR, user_config=cfg)
    active_target_keys = _rp.get_active_target_keys(cfg)
    all_degraded_rows = [r for r in score_rows if str(r.get("band") or "").lower() == "degraded"]
    if active_target_keys:
        active_degraded_rows = [r for r in all_degraded_rows if str(r.get("target_key") or "") in active_target_keys]
        retired_degraded_count = len(all_degraded_rows) - len(active_degraded_rows)
    else:
        active_degraded_rows = all_degraded_rows
        retired_degraded_count = 0
    degraded_scores = [
        {
            "target_key": str(r.get("target_key") or ""),
            "bucket": str(r.get("bucket") or ""),
            "score": r.get("score"),
            "n_eff": r.get("n_eff"),
            "remediation": "Run `offload.py scores list`, reorder `role_pool`, or set `fallback.quality_demotion='auto_same_tier'`.",
        }
        for r in active_degraded_rows
    ]
    obs_by_tk: dict[str, bool | None] = {}
    for srow in score_rows:
        tk_s = str(srow.get("target_key") or "")
        if tk_s and srow.get("resolved_model_observable") is not None:
            obs_by_tk[tk_s] = bool(srow.get("resolved_model_observable"))
    route_groups_out: list[dict[str, Any]] = []
    for gid, gdef in sorted(_rp.get_route_groups(cfg).items()):
        gtk = _rp.candidate_target_key(gdef)
        obs = obs_by_tk.get(gtk)
        route_groups_out.append(
            {
                "group_id": gid,
                "backend": gdef["backend"],
                "model": gdef["model"],
                "capability_band": gdef["capability_band"],
                "billing": _catalog.get_worker_billing(gdef["backend"], gdef["model"], cfg, group_id=gid),
                "cache_sticky": gdef["cache_sticky"],
                "quota_pool": gdef.get("quota_pool") or "",
                "resolved_model_observable": obs,
            }
        )
    fp_status: dict[str, Any] = {"installed": False, "enabled": False, "alerts": []}
    try:
        import fingerprint_store as _fs
        import plugin_registry as _pr

        for prow in _pr.list_plugins():
            if prow.get("id") == "official/model-fingerprint" or (
                prow.get("kind") == "diagnostic" and prow.get("subtype") == "fingerprint"
            ):
                fp_status["installed"] = bool(prow.get("installed"))
                fp_status["enabled"] = bool(prow.get("enabled"))
                break
        if fp_status["enabled"]:
            for tk, info in _fs.summarize_store_for_ui().items():
                if info.get("verdict") in ("suspected_swap", "iq_drop") and info.get("fresh", True):
                    fp_status["alerts"].append({
                        "target_key": tk,
                        "verdict": info.get("verdict"),
                        "confidence": info.get("confidence"),
                    })
    except Exception:
        pass
    return {
        "script": script_path,
        "cwd": work_dir,
        "ready_backends": ready,
        "pools": pools,
        "route_groups": route_groups_out,
        "degraded_scores": degraded_scores,
        "retired_degraded_scores_count": retired_degraded_count,
        "fingerprint": fp_status,
        "billing": {
            "brain": brain_bill,
            "workers": worker_bill_map,
        },
        "receipt": {
            "style": receipt_cfg["style"],
            "mode": receipt_cfg["mode"],
            "lang": receipt_cfg["lang"],
            "resolved_lang": receipt_cfg["resolved_lang"],
            "show_score": receipt_cfg["show_score"],
            "redact_targets": receipt_cfg["redact_targets"],
        },
        "telemetry": dict(telemetry_cfg),
        "scenes": scenes_list,
        "native_subagents": {
            "dispatch_mode": eff_policy.get("dispatch_mode", "external"),
            "read_target": eff_policy.get("read_target", "external"),
            "write_target": eff_policy.get("write_target", "external"),
            "council_target": eff_policy.get("council_target", "external"),
            "hosts": sorted(native_manifest.get("hosts", {}).keys()),
            "agents": sorted(native_manifest.get("agents", {}).keys()),
            "agent_models": native_agent_models,
        },
        "guardrails": {
            "flagship_blocked": True,
            "project_scene_zero_trust": True,
            "trusted_project_scenes_in_cwd": trust_status["trusted_files"],
            "untrusted_project_scenes_in_cwd": trust_status["untrusted_or_modified"],
            "guard_policy_profile": eff_policy["profile"],
            "guard_policy_dispatch_mode": eff_policy.get("dispatch_mode", "external"),
            "guard_policy_allow_frontier_subagent": eff_policy["allow_frontier_subagent"],
            "guard_policy_source": eff_policy["source"],
            "guard_policy_workspace": eff_policy["matched_workspace"],
            "guard_policy_path": eff_policy["policy_path"],
            "budget_daily_hard_usd": bud_cfg.get("daily_hard_usd"),
            "budget_session_hard_usd": bud_cfg.get("session_hard_usd"),
        },
        "commands": {
            "run": f'python3 "{script_path}" run -s <scene> -p "<brief>" --cwd "{work_dir}"',
            "start": f'python3 "{script_path}" start -s <scene> -p "<brief>" --cwd "{work_dir}"',
            "status": f'python3 "{script_path}" status <job_id>',
            "result": f'python3 "{script_path}" result <job_id>',
            "trust_repo": f'python3 "{script_path}" trust-repo "{work_dir}"',
            "policy": f'python3 "{script_path}" policy show --cwd "{work_dir}"',
            "init_host": f'python3 "{script_path}" init-host <cursor|claude-code|codex|antigravity> --mode native',
            "update": f'python3 "{script_path}" update --check',
            "setup": f'python3 "{script_path}" setup -i --write --smoke',
            "ui": f'python3 "{script_path}" ui',
        },
    }


def format_show_report(
    cwd: str | None = None,
    *,
    lang: str = "en",
    update_notice_line: str | None = None,
) -> str:
    """Render compact self-describing `offload.py show` summary (en|zh)."""
    from i18n import resolve_lang, t

    loc = resolve_lang(lang)
    data = build_show_payload(cwd)
    script = data["script"]
    none_lbl = t("show.none", loc)
    lines: list[str] = [t("show.title", loc), ""]

    lines.append(t("show.workers_header", loc))
    for role in ("worker", "fast", "review_pool"):
        entries = data["pools"].get(role) or []
        val = ", ".join(f"`{e}`" for e in entries) if entries else none_lbl
        lines.append(t("show.pool_line", loc, role=role, entries=val))
    ready_str = (
        ", ".join(
            f"`{b['name']}` ({b['worker_model'] or b['fast_model'] or 'custom'})"
            for b in data["ready_backends"]
        )
        if data["ready_backends"]
        else none_lbl
    )
    lines.append(t("show.ready_backends", loc, backends=ready_str))
    for rg in data.get("route_groups") or []:
        obs_val = rg.get("resolved_model_observable")
        obs_lbl = (
            "observable"
            if obs_val is True
            else ("opaque (upstream unverified)" if obs_val is False else "unobserved")
        )
        sticky_lbl = f"sticky={rg.get('cache_sticky')}"
        lines.append(
            f"- `group:{rg['group_id']}` → `{rg['backend']}/{rg['model']}` "
            f"[{rg['capability_band']}, {rg['billing']}, {sticky_lbl}, {obs_lbl}]"
        )
    bill_info = data.get("billing") or {}
    bill_brain = str(bill_info.get("brain") or "api")
    bill_workers = bill_info.get("workers") or {}
    non_api_workers = {k: v for k, v in sorted(bill_workers.items()) if v and v != "api"}
    if bill_brain != "api" or non_api_workers:
        w_str = (
            ", workers=" + ", ".join(f"`{k}`:{v}" for k, v in non_api_workers.items())
            if non_api_workers
            else ""
        )
        lines.append(t("show.billing_line", loc, brain=bill_brain, workers=w_str))
    if not data["ready_backends"]:
        lines.append(t("show.unbound_hint", loc, script=script))
    degraded_list = data.get("degraded_scores") or []
    for ds in degraded_list[:4]:
        lines.append(
            f"- ⚠ degraded `{ds['target_key']}` @ `{ds['bucket']}` "
            f"(score={ds['score']}, n_eff={ds['n_eff']}) — {ds['remediation']}"
        )
    if len(degraded_list) > 4:
        lines.append(f"  (+{len(degraded_list) - 4} more degraded bucket(s); run `offload.py scores list`)")
    fp_info = data.get("fingerprint") or {}
    if fp_info.get("enabled"):
        for fa in (fp_info.get("alerts") or [])[:4]:
            lines.append(
                f"- ⚠ fingerprint `{fa['target_key']}`: {fa['verdict']} (conf={fa.get('confidence')}) "
                f"— Run `offload.py fingerprint run {fa['target_key']}` to re-verify."
            )

    lines.append("")
    lines.append(t("show.scenes_header", loc))
    for sc in data["scenes"]:
        rounds = f", max_rounds={sc['max_rounds']}" if sc.get("max_rounds") else ""
        meta = t(
            "show.scene_meta",
            loc,
            access=sc["access"],
            trust=sc["trust"],
            tools="yes" if sc.get("requires_tools") else "no",
            rounds=rounds,
        )
        hint = (_SCENE_WHEN_HINTS.get(sc["name"]) or {}).get(loc) or ""
        suffix = f" — {hint}" if hint else ""
        lines.append(f"- `{sc['name']}` ({meta}){suffix}")

    lines.append("")
    lines.append(t("show.guardrails_header", loc))
    lines.append(t("show.guardrail_flagship", loc))
    g = data["guardrails"]
    lines.append(t("show.guardrail_trust", loc, trusted_count=len(g["trusted_project_scenes_in_cwd"])))
    lines.append(
        t(
            "show.guardrail_policy",
            loc,
            profile=g.get("guard_policy_profile") or "balanced",
            source=g.get("guard_policy_source") or "default",
        )
    )
    ns = data.get("native_subagents") or {}
    ns_hosts = ", ".join(ns.get("hosts") or []) or none_lbl
    ns_agent_models = ns.get("agent_models") or {}
    dispatch_line = t(
        "show.guardrail_dispatch",
        loc,
        mode=ns.get("dispatch_mode") or "external",
        hosts=ns_hosts,
        agent_count=len(ns.get("agents") or []),
    )
    if ns_agent_models:
        models_str = ", ".join(f"`{k}`=`{v}`" for k, v in sorted(ns_agent_models.items()))
        dispatch_line += f" · {models_str}"
    lines.append(dispatch_line)
    daily = f"${g['budget_daily_hard_usd']}" if g.get("budget_daily_hard_usd") else none_lbl
    sess = f"${g['budget_session_hard_usd']}" if g.get("budget_session_hard_usd") else none_lbl
    lines.append(t("show.guardrail_budget", loc, daily=daily, session=sess))
    rec_d = data.get("receipt") or {}
    tel_d = data.get("telemetry") or {}
    lines.append(
        t(
            "show.guardrail_receipt_telemetry",
            loc,
            style=rec_d.get("style", "v2"),
            mode=rec_d.get("mode", "compact"),
            redact="on" if rec_d.get("redact_targets", True) else "off",
            local="on" if tel_d.get("local_learning", True) else "off",
            community="on" if tel_d.get("community_opt_in", False) else "off",
        )
    )

    lines.append("")
    lines.append(t("show.commands_header", loc))
    lines.append(t("show.cmd_run", loc, script=script))
    lines.append(t("show.cmd_long", loc, script=script))
    lines.append(t("show.cmd_trust", loc, script=script))
    lines.append(t("show.cmd_policy", loc, script=script))
    lines.append(t("show.cmd_init_host", loc, script=script))
    lines.append(t("show.cmd_update", loc, script=script))
    if update_notice_line:
        lines.append("")
        lines.append(update_notice_line)
    return "\n".join(lines)


