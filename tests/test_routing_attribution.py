#!/usr/bin/env python3
"""Unit & statistical tests for Issue #278: Upstream Anomaly Attribution."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time
import unittest
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import doctor  # noqa: E402
import routing_attribution  # noqa: E402
import routing_health  # noqa: E402
import routing_optimizer  # noqa: E402
import routing_tune  # noqa: E402
import ui_snapshot  # noqa: E402


def _evt(
    *,
    ts: float,
    backend: str = "pi",
    model: str = "gpt-4.1-mini",
    group_id: str = "",
    scene: str = "research",
    outcome: str = "ok",
    error: str = "",
    turns: int = 2,
    out_tok: int = 400,
    in_tok: int = 1000,
    duration_ms: int = 4000,
    resolved_model: str = "",
    resolved_model_observable: bool | None = None,
    base_url: str = "",
    fallback_from: str = "",
    fallback_to: str = "",
    fallback_reason: str = "",
) -> dict[str, Any]:
    e: dict[str, Any] = {
        "v": 1,
        "ts": ts,
        "run_id": f"r{int(ts * 1000) % 100000000}",
        "event": "run",
        "outcome": outcome,
        "ok": outcome == "ok",
        "scene": scene,
        "backend": backend,
        "model": model,
        "turns": turns,
        "duration_ms": duration_ms,
        "worker_tokens": {"input": in_tok, "output": out_tok, "total": in_tok + out_tok},
    }
    if error:
        e["error"] = error
    if group_id:
        e["group_id"] = group_id
    if resolved_model:
        e["resolved_model"] = resolved_model
    if resolved_model_observable is not None:
        e["resolved_model_observable"] = resolved_model_observable
    if base_url:
        e["base_url"] = base_url
    if fallback_from:
        e["fallback_from"] = fallback_from
        e["fallback_to"] = fallback_to or "grok:grok-4.7-build-fast"
        e["fallback_reason"] = fallback_reason
    return e


class RoutingAttributionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.config_dir = self.root / "config"
        self.state_dir.mkdir()
        self.config_dir.mkdir()
        self.now = 1_800_000_000.0

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_audit_build_run_event_persists_redacted_error(self) -> None:
        ev = audit.build_run_event(
            scene="research",
            access="read",
            backend="api",
            model="gpt-4.1-mini",
            thinking="low",
            ok=False,
            partial=False,
            timed_out=False,
            needs_brain_decision=False,
            config_error=False,
            read_only_violation=False,
            circuit_breaker_tripped=False,
            error="HTTP 429 rate_limit Authorization: Bearer sk-secret123456789012345",
            duration_ms=500,
            turns=0,
            tool_calls=0,
            input_tokens=0,
            output_tokens=0,
            cache_read_tokens=0,
            cache_write_tokens=0,
            worker_cost_usd=0.0,
            returned_text="",
        )
        self.assertIn("error", ev)
        self.assertIn("429", ev["error"])
        self.assertNotIn("sk-secret123456789012345", ev["error"])

    def test_network_gateway_correlation_and_optimizer_holdback(self) -> None:
        cfg = {
            "route_groups": {
                "gw-w": {"backend": "pi", "model": "worker-a", "base_url": "https://litellm.corp.internal:8443", "capability_band": "exec", "billing": "subscription"},
                "gw-f": {"backend": "pi", "model": "fast-a", "base_url": "https://litellm.corp.internal:8443", "capability_band": "fast", "billing": "subscription"},
            },
            "role_pool": {
                "worker": ["group:gw-w", "grok:grok-4.7-build-fast"],
                "fast": ["group:gw-f", "grok:grok-4.7-build-fast"],
            },
        }
        cfg_p = self.config_dir / "config.json"
        cfg_p.write_text(json.dumps(cfg), encoding="utf-8")

        events = [
            _evt(ts=self.now - 360, backend="pi", model="worker-a", group_id="gw-w", outcome="error", error="502 Bad Gateway", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 300, backend="pi", model="worker-a", group_id="gw-w", outcome="error", error="502 Bad Gateway", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 240, backend="pi", model="worker-a", group_id="gw-w", outcome="error", error="connection refused", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 180, backend="pi", model="fast-a", group_id="gw-f", outcome="error", error="503 Service Unavailable", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 120, backend="pi", model="worker-a", group_id="gw-w", outcome="error", error="504 gateway timeout", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 60, backend="pi", model="worker-a", group_id="gw-w", outcome="error", error="502 Bad Gateway", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 50, backend="grok", model="grok-4.7-build-fast", outcome="ok", turns=2, out_tok=300),
        ]
        # Write events to audit.jsonl so compute_optimize_plan sees them
        audit.resolve_audit_path(self.state_dir).write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

        anoms = routing_attribution.analyze_anomalies(user_config=cfg, state_dir=self.state_dir, events=events, now=self.now)
        net = [a for a in anoms if a["marker"] == "suspected_network_or_gateway"]
        self.assertEqual(len(net), 1)
        self.assertEqual(net[0]["confidence"], "high")
        self.assertEqual(net[0]["optimizer_gate"], "suppress_swap")

        # Remote sanitization MUST hash custom internal gateway URLs (incl. bare IPv6 URLs)!
        safe = routing_attribution.sanitize_anomaly_for_remote(net[0])
        self.assertNotIn("litellm.corp.internal", json.dumps(safe))
        self.assertIn("gw#", safe["shared_key"])
        ipv6_red = routing_attribution._redact_shared_key("http://[fe80::1]:8080")
        self.assertNotIn("fe80", ipv6_red)
        self.assertTrue(ipv6_red.startswith("gw#"))

        # Optimizer MUST hold back swaps/pins on the gateway outage and emit advisory!
        plan = routing_optimizer.compute_optimize_plan(state_dir=self.state_dir, config_path=cfg_p, now=self.now)
        swap_actions = [a for a in plan["actions"] if a["kind"] in ("promote_healthy_backup", "pin_fast_scene")]
        self.assertEqual(swap_actions, [])
        self.assertTrue(any(adv.get("kind") == "anomaly_held_back" for adv in plan["advisories"]))

        # Window anchor check: 2 hours later, the 30m network burst MUST NOT wedge permanently!
        anoms_later = routing_attribution.analyze_anomalies(
            user_config=cfg, state_dir=self.state_dir, events=events, now=self.now + 7200.0
        )
        self.assertEqual([a for a in anoms_later if a["marker"] == "suspected_network_or_gateway"], [])

    def test_account_quota_burst_blocks_same_pool_swap(self) -> None:
        cfg = {
            "backends": {"api": {"quota_pool": "acct-alpha", "base_url": "https://api.openai.com/v1"}},
            "role_pool": {"fast": ["api:gpt-4.1-mini", "api:gpt-4.1-nano"]},
        }
        cfg_p = self.config_dir / "config.json"
        cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
        events = [
            _evt(ts=self.now - 300, backend="api", model="gpt-4.1-mini", scene="fast", outcome="error", error="HTTP 429 insufficient_quota", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 240, backend="api", model="gpt-4.1-mini", scene="fast", outcome="error", error="HTTP 429 rate_limit exceeded", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 180, backend="api", model="gpt-4.1-mini", scene="fast", outcome="error", error="HTTP 429 too many requests", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 120, backend="api", model="gpt-4.1-mini", scene="fast", outcome="error", error="HTTP 429 quota exceeded", turns=0, out_tok=0, in_tok=0),
            _evt(ts=self.now - 60, backend="api", model="gpt-4.1-mini", scene="fast", outcome="error", error="HTTP 429 rate_limit", turns=0, out_tok=0, in_tok=0),
        ]
        audit.resolve_audit_path(self.state_dir).write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        anoms = routing_attribution.analyze_anomalies(user_config=cfg, state_dir=self.state_dir, events=events, now=self.now)
        qa = [a for a in anoms if a["marker"] == "suspected_account_or_quota"]
        self.assertEqual(len(qa), 1)
        self.assertEqual(qa[0]["confidence"], "high")
        plan = routing_optimizer.compute_optimize_plan(state_dir=self.state_dir, config_path=cfg_p, now=self.now)
        # Cannot swap to api:gpt-4.1-nano because it shares the exact same quota_pool!
        self.assertEqual([a for a in plan["actions"] if a["kind"] == "pin_fast_scene"], [])
        self.assertTrue(any(adv.get("marker") == "suspected_account_or_quota" for adv in plan["advisories"]))

    def test_observable_model_substitution_and_upstream_degradation_and_false_positive_floor(self) -> None:
        # 1) Observable direct-model substitution (3 runs reporting wrong model family)
        sub_events = [
            _evt(ts=self.now - 300, backend="api", model="gpt-4.1-mini", resolved_model="qwen-2.5-7b", resolved_model_observable=True),
            _evt(ts=self.now - 200, backend="api", model="gpt-4.1-mini", resolved_model="qwen-2.5-7b", resolved_model_observable=True),
            _evt(ts=self.now - 100, backend="api", model="gpt-4.1-mini", resolved_model="qwen-2.5-7b", resolved_model_observable=True),
        ]
        anoms_sub = routing_attribution.analyze_anomalies(state_dir=self.state_dir, events=sub_events, now=self.now)
        self.assertEqual(len([a for a in anoms_sub if a["marker"] == "suspected_model_substitution"]), 1)

        # 2) Benign version/date suffix MUST NOT trigger substitution!
        benign_events = [
            _evt(ts=self.now - 300, backend="api", model="claude-haiku-4.5", resolved_model="anthropic/claude-haiku-4-5-20261001", resolved_model_observable=True),
            _evt(ts=self.now - 200, backend="api", model="claude-haiku-4.5", resolved_model="anthropic/claude-haiku-4-5-20261001", resolved_model_observable=True),
            _evt(ts=self.now - 100, backend="api", model="claude-haiku-4.5", resolved_model="anthropic/claude-haiku-4-5-20261001", resolved_model_observable=True),
        ]
        self.assertEqual(routing_attribution.analyze_anomalies(state_dir=self.state_dir, events=benign_events, now=self.now), [])

        # 3) Upstream degradation: 6 healthy baseline + 4 recent with >= 3 defects fires; only 2 defects MUST NOT fire!
        base = [_evt(ts=self.now - 5000 + i * 100, backend="grok", model="grok-4.7-build-fast", outcome="ok") for i in range(6)]
        two_defects = base + [
            _evt(ts=self.now - 400, backend="grok", model="grok-4.7-build-fast", outcome="stall_detected"),
            _evt(ts=self.now - 300, backend="grok", model="grok-4.7-build-fast", outcome="stall_detected"),
            _evt(ts=self.now - 200, backend="grok", model="grok-4.7-build-fast", outcome="ok"),
            _evt(ts=self.now - 100, backend="grok", model="grok-4.7-build-fast", outcome="ok"),
        ]
        self.assertEqual(routing_attribution.analyze_anomalies(state_dir=self.state_dir, events=two_defects, now=self.now), [])

        three_defects = base + [
            _evt(ts=self.now - 400, backend="grok", model="grok-4.7-build-fast", outcome="stall_detected"),
            _evt(ts=self.now - 300, backend="grok", model="grok-4.7-build-fast", outcome="stall_detected"),
            _evt(ts=self.now - 200, backend="grok", model="grok-4.7-build-fast", outcome="stall_detected"),
            _evt(ts=self.now - 100, backend="grok", model="grok-4.7-build-fast", outcome="ok"),
        ]
        anoms_deg = routing_attribution.analyze_anomalies(state_dir=self.state_dir, events=three_defects, now=self.now)
        deg = [a for a in anoms_deg if a["marker"] == "suspected_upstream_degradation"]
        self.assertEqual(len(deg), 1)

        # Reset watermark clears anomaly cleanly!
        routing_health.set_reset_watermark("ext:grok/grok-4.7-build-fast", state_dir=self.state_dir, now=self.now)
        self.assertEqual(routing_attribution.analyze_anomalies(state_dir=self.state_dir, events=three_defects, now=self.now + 1), [])

    def test_task_capability_mismatch_keeps_optimizer_scene_scoped_and_wires_doctor_inventory_ui(self) -> None:
        cfg = {
            "route_groups": {
                "pi-w": {"backend": "pi", "model": "worker-x", "capability_band": "exec", "billing": "subscription"},
            },
            "role_pool": {
                "worker": ["group:pi-w", "grok:grok-4.7-build-fast"],
            },
        }
        cfg_p = self.config_dir / "config.json"
        cfg_p.write_text(json.dumps(cfg), encoding="utf-8")

        events: list[dict[str, Any]] = []
        # 5 healthy light `research` runs
        for i in range(5):
            events.append(_evt(ts=self.now - 2000 + i * 50, backend="pi", model="worker-x", group_id="pi-w", scene="research", outcome="ok"))
        # 5 timeout-starved heavy `exec` runs
        for i in range(5):
            events.append(_evt(ts=self.now - 1000 + i * 50, backend="pi", model="worker-x", group_id="pi-w", scene="exec", outcome="partial_timeout", turns=3, out_tok=200, duration_ms=150000))
        audit.resolve_audit_path(self.state_dir).write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

        anoms = routing_attribution.analyze_anomalies(user_config=cfg, state_dir=self.state_dir, events=events, now=self.now)
        cap = [a for a in anoms if a["marker"] == "task_capability_mismatch"]
        self.assertEqual(len(cap), 1)
        self.assertEqual(cap[0]["scenes"], ["exec"])

        # Optimizer MUST emit scene-scoped `raise_scene_timeout` / `pin_fast_scene`, NOT group-wide `raise_group_timeout` or `promote_healthy_backup`!
        plan = routing_optimizer.compute_optimize_plan(state_dir=self.state_dir, config_path=cfg_p, now=self.now)
        kinds = {a["kind"] for a in plan["actions"]}
        self.assertNotIn("raise_group_timeout", kinds)
        self.assertNotIn("promote_healthy_backup", kinds)
        self.assertIn("raise_scene_timeout", kinds)

        # Doctor check emits WARN with probabilistic marker
        doc_ck = doctor.check_upstream_anomalies(config=cfg, state_dir=self.state_dir, events=events, now=self.now)
        self.assertEqual(doc_ck["status"], "WARN")
        self.assertIn("task_capability_mismatch", doc_ck["detail"])

        # Inventory includes sanitized anomalies
        inv = routing_tune.build_inventory(state_dir=self.state_dir, config_path=cfg_p)
        self.assertIn("anomalies", inv)

        # UI snapshot includes `anomalies` without colliding with `#110` `attribution` funnel!
        snap = ui_snapshot.collect_dashboard_snapshot(
            state_dir=self.state_dir, log_dir=self.root, config_dir=self.config_dir
        )
        self.assertIn("attribution", snap)
        self.assertIn("anomalies", snap)


if __name__ == "__main__":
    unittest.main()
