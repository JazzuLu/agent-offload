#!/usr/bin/env python3
"""Reproducible stdlib A/B benchmark for Issue #162 Worker KV cache & latency.

Measures:
- Uncached input tokens / run (prevents Goodhart distortion from fewer turns)
- KV cache hit rate (%) stratified by cohort (cold vs warm; baseline vs optimized)
- Wall-clock p50 / p90 latency (s) and timeout rate (%)

Usage:
  python3 benchmarks/cache_bench.py --model magpie/auto/deepseek-v4.1-flash --thinking low --rounds 2
  python3 benchmarks/cache_bench.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import tempfile
import time
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import offload  # noqa: E402
import runner  # noqa: E402


def _summarize(label: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"label": label, "runs": 0}
    tot_in = sum(r["input_tokens"] for r in rows)
    tot_cr = sum(r["cache_read_tokens"] for r in rows)
    tot_cw = sum(r["cache_write_tokens"] for r in rows)
    denom = tot_in + tot_cr + tot_cw
    kv_pct = round(100.0 * tot_cr / denom, 1) if denom > 0 else 0.0
    durs = sorted(r["duration_s"] for r in rows)
    p50 = round(statistics.median(durs), 2)
    p90 = round(durs[min(len(durs) - 1, int(len(durs) * 0.9))], 2)
    timeouts = sum(1 for r in rows if r["timed_out"])
    return {
        "label": label,
        "runs": len(rows),
        "ok": sum(1 for r in rows if r["ok"]),
        "timeout_rate_pct": round(100.0 * timeouts / len(rows), 1),
        "kv_cache_hit_pct": kv_pct,
        "uncached_in_per_run": int(round(tot_in / len(rows))),
        "cache_read_per_run": int(round(tot_cr / len(rows))),
        "p50_s": p50,
        "p90_s": p90,
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 5),
    }


def _run_cohort(
    *,
    label: str,
    cwd: str,
    backend: str,
    model: str,
    thinking: str,
    warm_enabled: bool,
    diff_preload: bool,
    prompts: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix=f"ao-bench-{label}-") as td:
        cfg_path = pathlib.Path(td) / "config.json"
        state_dir = pathlib.Path(td) / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        cfg_data = {
            "default_backend": backend,
            "backends": {backend: {"worker_model": model, "fast_model": model}},
            "cache": {
                "warm_sessions": warm_enabled,
                "warm_session_ttl_sec": 270,
                "diff_preload": diff_preload,
            },
        }
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        orig_cfg_env = runner.os.environ.get("AGENT_OFFLOAD_CONFIG")
        orig_state_dir = runner.job_store.STATE_DIR
        runner.os.environ["AGENT_OFFLOAD_CONFIG"] = str(cfg_path)
        runner.job_store.STATE_DIR = state_dir
        try:
            for idx, (scene, prompt) in enumerate(prompts, 1):
                t0 = time.monotonic()
                res = offload.run_offload(
                    prompt,
                    scene=scene,
                    cwd=cwd,
                    backend=backend,
                    model=model,
                    thinking=thinking,
                    timeout=90,
                )
                dt = round(time.monotonic() - t0, 2)
                rows.append({
                    "idx": idx,
                    "scene": scene,
                    "ok": bool(res.ok),
                    "timed_out": bool(res.timed_out),
                    "duration_s": dt,
                    "turns": int(res.turns or 0),
                    "input_tokens": int(res.input_tokens or 0),
                    "cache_read_tokens": int(res.cache_read_tokens or 0),
                    "cache_write_tokens": int(res.cache_write_tokens or 0),
                    "cost_usd": float(res.cost_usd or 0.0),
                    "session_id": res.resume_id or res.session_id,
                })
        finally:
            runner.job_store.STATE_DIR = orig_state_dir
            if orig_cfg_env is None:
                runner.os.environ.pop("AGENT_OFFLOAD_CONFIG", None)
            else:
                runner.os.environ["AGENT_OFFLOAD_CONFIG"] = orig_cfg_env
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="Issue #162 A/B KV cache & latency benchmark")
    ap.add_argument("--cwd", default=str(REPO_ROOT), help="Target git repo")
    ap.add_argument("--backend", default="pi")
    ap.add_argument("--model", default="magpie/auto/deepseek-v4.1-flash")
    ap.add_argument("--thinking", default="low")
    ap.add_argument("--dry-run", action="store_true", help="Print plan without calling models")
    args = ap.parse_args()

    prompts = [
        ("research", "List the public functions in scripts/prompt_cache.py with exact file:line citations. Under 12 lines."),
        ("research", "Now check scripts/stream_parser.py _prepare_cli_prompt for how non-batch spill keeps sys_prompt inline. Exact path:line, under 12 lines."),
        ("research", "Now verify scripts/backends.py Codex and Kimi uncached input normalization lines. Exact path:line, under 10 lines."),
    ]
    if args.dry_run:
        print(json.dumps({"dry_run": True, "backend": args.backend, "model": args.model, "prompts": prompts}, indent=2))
        return 0

    cold_rows = _run_cohort(
        label="A-cold",
        cwd=args.cwd,
        backend=args.backend,
        model=args.model,
        thinking=args.thinking,
        warm_enabled=False,
        diff_preload=False,
        prompts=prompts,
    )
    warm_rows = _run_cohort(
        label="B-warm-162",
        cwd=args.cwd,
        backend=args.backend,
        model=args.model,
        thinking=args.thinking,
        warm_enabled=True,
        diff_preload=True,
        prompts=prompts,
    )
    report = {
        "model": f"{args.backend}/{args.model}:{args.thinking}",
        "A_cold_baseline": _summarize("A-cold", cold_rows),
        "B_warm_162": _summarize("B-warm-162", warm_rows),
        "B_warm_followups_only": _summarize("B-warm-followups", warm_rows[1:]),
        "details": {"A": cold_rows, "B": warm_rows},
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
