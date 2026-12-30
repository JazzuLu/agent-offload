#!/usr/bin/env python3
"""Tests for #110: Per-scene & task-chain time/token attribution funnel in CLI stats and Web UI."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import audit  # noqa: E402
import ui  # noqa: E402


def _make_ev(
    *,
    run_id: str,
    ts: float,
    scene: str,
    duration_ms: int,
    in_tok: int,
    out_tok: int,
    cost: float,
    outcome: str = "ok",
    session_key: str = "",
    handoff_from: str = "",
    low_roi: bool | None = None,
    legacy: bool = False,
) -> dict:
    ev: dict = {
        "v": 1,
        "ts": ts,
        "ts_iso": f"2026-12-16T00:00:{int(ts) % 60:02d}Z",
        "run_id": run_id,
        "event": "run",
        "outcome": outcome,
        "scene": scene,
        "access": "write" if scene == "exec" else "read",
        "backend": "pi",
        "model": "gemini-2.5-flash",
        "thinking": "medium",
        "duration_ms": duration_ms,
        "turns": 3,
        "tool_calls": 4,
        "worker_tokens": {
            "input": in_tok,
            "output": out_tok,
            "cache_read": 0,
            "cache_write": 0,
            "total": in_tok + out_tok,
        },
        "brief_tokens_est": 200,
        "shielded_tokens": max(0, in_tok + out_tok - 200) if outcome == "ok" else 0,
        "worker_cost_usd": cost,
        "est_brain_cost_usd": cost * 5.0 if outcome == "ok" else 0.0,
        "est_saved_usd": cost * 4.0 if outcome == "ok" else 0.0,
        "wasted_usd": cost if outcome not in ("ok", "escalated") else 0.0,
        "cwd_name": "demo-repo",
    }
    if not legacy:
        ev["brain_billing"] = "subscription"
        ev["worker_billing"] = "api"
        if low_roi is not None:
            ev["low_roi"] = low_roi
    if session_key:
        ev["session_key"] = session_key
    if handoff_from:
        ev["handoff_from"] = handoff_from
    return ev


class AttributionFunnelTests(unittest.TestCase):
    def test_scene_funnel_and_task_chains_grouping(self) -> None:
        events = [
            # Session chain: research -> exec -> review-diff
            _make_ev(run_id="r1", ts=1000.0, scene="research", duration_ms=10000, in_tok=30000, out_tok=1000, cost=0.03, session_key="sess-a"),
            _make_ev(run_id="r2", ts=1020.0, scene="exec", duration_ms=30000, in_tok=40000, out_tok=2000, cost=0.05, session_key="sess-a"),
            _make_ev(run_id="r3", ts=1060.0, scene="review-diff", duration_ms=20000, in_tok=20000, out_tok=1000, cost=0.02, session_key="sess-a"),
            # Handoff chain (no session_key): research -> exec (stalled)
            _make_ev(run_id="h1", ts=2000.0, scene="research", duration_ms=15000, in_tok=10000, out_tok=500, cost=0.01),
            _make_ev(run_id="h2", ts=2025.0, scene="exec", duration_ms=25000, in_tok=5000, out_tok=500, cost=0.04, outcome="stall_detected", handoff_from="h1"),
            # Legacy single event (no billing/low_roi/session_key)
            _make_ev(run_id="old1", ts=3000.0, scene="research", duration_ms=5000, in_tok=100, out_tok=100, cost=0.001, legacy=True),
        ]

        summary = audit.compute_stats_from_events(events, breakdown=True)
        self.assertIn("attribution", summary)
        funnel = summary["attribution"]["scene_funnel"]
        by_sc = {f["scene"]: f for f in funnel}

        # exec took 55s out of 105s (~52.4%), had 1 stall
        self.assertEqual(by_sc["exec"]["runs"], 2)
        self.assertEqual(by_sc["exec"]["stall_runs"], 1)
        self.assertEqual(by_sc["exec"]["failed"], 1)
        self.assertEqual(by_sc["exec"]["median_duration_ms"], 27500)
        self.assertAlmostEqual(sum(f["duration_share_pct"] for f in funnel), 100.0, delta=0.3)
        self.assertAlmostEqual(sum(f["token_share_pct"] for f in funnel), 100.0, delta=0.3)

        # Two multi-step task chains (single legacy event excluded)
        chains = summary["attribution"]["task_chains"]
        self.assertEqual(len(chains), 2)
        # Newest chain first (handoff chain latest_ts=2025 > sess-a latest_ts=1060)
        self.assertEqual(chains[0]["stages"], ["research", "exec"])
        self.assertEqual(chains[0]["stall_steps"], 1)
        self.assertEqual(chains[1]["chain_id"], "sess-a")
        self.assertEqual(chains[1]["stages"], ["research", "exec", "review-diff"])
        self.assertEqual(chains[1]["total_duration_ms"], 60000)

        # Bilingual CLI breakdown formatting
        en_txt = audit.format_stats_report(summary, lang="en", breakdown=True)
        zh_txt = audit.format_stats_report(summary, lang="zh", breakdown=True)
        self.assertIn("## Scene Attribution Funnel", en_txt)
        self.assertIn("research -> exec -> review-diff", en_txt)
        self.assertIn("## 场景耗时与 Token 归因漏斗", zh_txt)
        self.assertIn("## 多阶段任务链", zh_txt)

    def test_cli_stats_breakdown_json_and_ui_snapshot_and_markup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = pathlib.Path(td) / "state"
            ldir = pathlib.Path(td) / "logs"
            sdir.mkdir()
            ldir.mkdir()
            ev1 = _make_ev(run_id="c1", ts=100.0, scene="research", duration_ms=4000, in_tok=8000, out_tok=400, cost=0.01, session_key="s1")
            ev2 = _make_ev(run_id="c2", ts=110.0, scene="exec", duration_ms=6000, in_tok=12000, out_tok=600, cost=0.02, session_key="s1")
            (sdir / "audit.jsonl").write_text(json.dumps(ev1) + "\n" + json.dumps(ev2) + "\n", encoding="utf-8")

            env = {
                **dict(__import__("os").environ),
                "AGENT_OFFLOAD_STATE_ROOT": str(sdir),
                "AGENT_OFFLOAD_CONFIG": str(pathlib.Path(td) / "config.json"),
            }
            proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "offload.py"), "stats", "--breakdown", "--json"],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(len(payload["attribution"]["scene_funnel"]), 2)
            self.assertEqual(len(payload["attribution"]["task_chains"]), 1)

            (sdir / "state").mkdir()
            snap = ui.collect_dashboard_snapshot(state_dir=sdir / "state", log_dir=ldir)
            self.assertIn("attribution", snap)
            self.assertEqual(len(snap["attribution"]["scene_funnel"]), 2)
            self.assertEqual(len(snap["attribution"]["task_chains"]), 1)

            html = ui.render_dashboard_html("tok123")
            self.assertIn('id="funnelCard"', html)
            self.assertIn('id="view-chains"', html)
            self.assertIn("progressBarHtml(", html)
            self.assertIn("bar-track", html)


if __name__ == "__main__":
    unittest.main()
