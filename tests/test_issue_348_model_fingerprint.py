#!/usr/bin/env python3
"""Tests for Spec 06 (#348): diagnostic plugins, default_optional lifecycle, keyless broker & UI."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import diagnostic_runner  # noqa: E402
import fingerprint_store  # noqa: E402
import plugin_devkit  # noqa: E402
import plugin_registry  # noqa: E402
import routing_attribution  # noqa: E402
import routing_scores  # noqa: E402
import routing_slos  # noqa: E402
import ui_auth  # noqa: E402
import ui_snapshot  # noqa: E402


_MINI_DIAG_SERVER = r'''#!/usr/bin/env python3
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    req = json.loads(line)
    rid = req.get("id")
    m = req.get("method")
    p = req.get("params") or {}
    if m == "plugin/handshake":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocol_version": "2.1", "plugin_version": "0.1.0", "capabilities": ["self_baseline_jsd"], "auth_status": "not_applicable", "doctor": {"ok": True, "hints": []}, "quota_hint": None}})
    elif m == "plugin/probe_plan":
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "plan_id": f"fp-{p.get('seed', 1)}-{p.get('mode', 'quick')}",
            "probes": [
                {"probe_id": "jsd:num100:en", "layer": "L1_jsd", "prompt": "Pick 1..100", "system_prompt": "One word.", "repeat": 4, "temperature": 1.0, "max_tokens": 16, "disable_thinking": True},
                {"probe_id": "iq:test", "layer": "L2_iq", "prompt": "2+2?", "system_prompt": "Number only.", "repeat": 1, "temperature": 0.0, "max_tokens": 32, "disable_thinking": False},
            ],
            "skipped_layers": [],
            "estimated_calls": 5,
        }})
    elif m == "plugin/score_probe":
        tkind = p.get("target_kind")
        samples = p.get("samples") or []
        iq_ok = any(s.get("layer") == "L2_iq" and "4" in str(s.get("text") or "") for s in samples)
        swapped = any(s.get("served_model") == "cheap-swap" for s in samples)
        if tkind == "group":
            verdict = "iq_drop" if not iq_ok else "opaque_mixture"
        elif not iq_ok:
            verdict = "iq_drop"
        elif swapped:
            verdict = "suspected_swap"
        else:
            verdict = "verified"
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "verdict": verdict,
            "confidence": 0.9,
            "layers": {"jsd_drift": {"mean_jsd": 0.48 if swapped else 0.05}, "iq_canary": {"pass_rate": 1.0 if iq_ok else 0.0}},
            "new_baseline": {"jsd_cells": {"jsd:num100:en": {"42": 4}}, "iq_pass_rate": 1.0 if iq_ok else 0.0},
            "summary": {"en": f"verdict={verdict}", "zh": f"结论={verdict}"},
        }})
    elif m == "plugin/cancel":
        send({"jsonrpc": "2.0", "id": rid, "result": {"cancelled": True}})
'''


def _write_test_diag_plugin(dest: pathlib.Path, *, writes_workspace: bool = False, trust_tier: str = "read") -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "api_version": "2.1",
        "id": "official/model-fingerprint",
        "version": "0.1.0",
        "license": "MIT",
        "kind": "diagnostic",
        "subtype": "fingerprint",
        "default_install": True,
        "removable": True,
        "name": {"en": "Model Fingerprint", "zh": "模型指纹"},
        "summary": {"en": "Test diagnostic plugin", "zh": "测试诊断插件"},
        "provides": ["diagnostic.fingerprint"],
        "capabilities": ["self_baseline_jsd"],
        "compatibility": {"min_ao_version": "3.5.0", "os": ["macos", "linux", "windows"]},
        "trust_tier": trust_tier,
        "billing_hint": "local-free",
        "trust": {
            "integration_mode": "official-api",
            "quota_isolation": "local",
            "writes_workspace": writes_workspace,
            "permissions": {"network": [], "env": [], "filesystem": ["plugin_data_dir_only"]},
        },
        "transport": {"type": "stdio-rpc", "protocol_version": "2.1", "command": [sys.executable, "server.py"]},
    }
    (dest / "ao-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (dest / "server.py").write_text(_MINI_DIAG_SERVER, encoding="utf-8")
    return dest


class ModelFingerprintSpec06Tests(unittest.TestCase):
    def test_diagnostic_manifest_security_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = _write_test_diag_plugin(pathlib.Path(td) / "ok")
            m = json.loads((pdir / "ao-plugin.json").read_text(encoding="utf-8"))
            self.assertTrue(plugin_registry.validate_manifest(m)["ok"])

            bad_tier = dict(m, trust_tier="external")
            self.assertFalse(plugin_registry.validate_manifest(bad_tier)["ok"])

            bad_write = json.loads(json.dumps(m))
            bad_write["trust"]["writes_workspace"] = True
            self.assertFalse(plugin_registry.validate_manifest(bad_write)["ok"])

    def test_default_optional_reconcile_toggle_remove_tombstone_and_readd(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            src = _write_test_diag_plugin(root / "src-plugin")
            cfg = root / "config"
            st = root / "state"

            # 1. Opt-out skips install
            r_opt = plugin_registry.reconcile_default_optional_plugins(
                config_dir=cfg,
                state_root=st,
                local_sources={"official/model-fingerprint": src},
                no_default_plugins=True,
            )
            self.assertEqual(r_opt["installed"], [])

            # 2. Default reconcile installs and enables automatically
            r_inst = plugin_registry.reconcile_default_optional_plugins(
                config_dir=cfg,
                state_root=st,
                local_sources={"official/model-fingerprint": src},
            )
            self.assertEqual(r_inst["installed"], ["official/model-fingerprint"])
            active = diagnostic_runner.resolve_active_fingerprint_plugin(config_dir=cfg, state_root=st)
            self.assertIsNotNone(active)
            self.assertTrue(active["default_install"])
            self.assertTrue(active["removable"])

            # 3. Hot-toggle OFF hides active diagnostic plugin immediately
            plugin_registry.set_plugin_enabled("official/model-fingerprint", False, config_dir=cfg, state_root=st)
            self.assertIsNone(diagnostic_runner.resolve_active_fingerprint_plugin(config_dir=cfg, state_root=st))

            # 4. Hot-toggle ON restores immediately
            plugin_registry.set_plugin_enabled("official/model-fingerprint", True, config_dir=cfg, state_root=st)
            self.assertIsNotNone(diagnostic_runner.resolve_active_fingerprint_plugin(config_dir=cfg, state_root=st))

            # 5. Remove writes user_removed tombstone; subsequent reconcile MUST NOT silently reinstall
            plugin_registry.remove_plugin("official/model-fingerprint", config_dir=cfg, state_root=st)
            state_data = plugin_registry.load_plugins_state(cfg)
            self.assertIn("official/model-fingerprint", state_data["user_removed"])
            r_again = plugin_registry.reconcile_default_optional_plugins(
                config_dir=cfg,
                state_root=st,
                local_sources={"official/model-fingerprint": src},
            )
            self.assertEqual(r_again["installed"], [])
            self.assertIn("official/model-fingerprint:user_removed", r_again["skipped"])

            # 6. Explicit install clears tombstone
            plugin_registry.install_plugin(str(src), config_dir=cfg, state_root=st)
            self.assertNotIn("official/model-fingerprint", plugin_registry.load_plugins_state(cfg)["user_removed"])

    def test_keyless_broker_probe_isolation_and_group_awareness(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            src = _write_test_diag_plugin(root / "src-plugin")
            cfg_dir = root / "config"
            st_dir = root / "state"
            plugin_registry.install_plugin(str(src), config_dir=cfg_dir, state_root=st_dir)

            user_cfg = {
                "role_pool": {
                    "worker": [{"backend": "grok", "model": "grok-4.7-build-fast"}],
                },
                "route_groups": {
                    "pi-worker": {"backend": "pi", "model": "magpie/group/worker"},
                },
            }

            def exec_good(tdesc: dict, probe: dict) -> dict:
                return {
                    "probe_id": probe["probe_id"],
                    "layer": probe["layer"],
                    "text": "42" if probe["layer"] == "L1_jsd" else "4",
                    "ok": True,
                    "served_model": tdesc["declared_model"],
                    "usage": {"tokens_in": 20, "tokens_out": 2},
                }

            res_ok = diagnostic_runner.run_fingerprint_probe(
                "ext:grok/grok-4.7-build-fast",
                mode="quick",
                user_config=user_cfg,
                config_dir=cfg_dir,
                state_dir=st_dir,
                probe_executor=exec_good,
            )
            self.assertTrue(res_ok["ok"])
            self.assertEqual(res_ok["record"]["latest"]["verdict"], "verified")
            self.assertIsNotNone(res_ok["record"]["baseline"])

            # Verify probe events are ignored by routing_slos & Beta routing_scores untouched
            self.assertEqual(routing_scores.list_scores(state_dir=st_dir, user_config=user_cfg), [])
            slo_rows = routing_slos.compute_slo_rows(user_config=user_cfg, state_dir=st_dir)
            self.assertEqual(slo_rows, [])

            # Simulate stealth swap on direct target
            def exec_swap(_tdesc: dict, probe: dict) -> dict:
                return {
                    "probe_id": probe["probe_id"],
                    "layer": probe["layer"],
                    "text": "7" if probe["layer"] == "L1_jsd" else "4",
                    "ok": True,
                    "served_model": "cheap-swap",
                    "usage": {"tokens_in": 20, "tokens_out": 2},
                }

            res_swap = diagnostic_runner.run_fingerprint_probe(
                "ext:grok/grok-4.7-build-fast",
                mode="quick",
                user_config=user_cfg,
                config_dir=cfg_dir,
                state_dir=st_dir,
                probe_executor=exec_swap,
            )
            self.assertEqual(res_swap["record"]["latest"]["verdict"], "suspected_swap")

            # Group target gets opaque_mixture (never false swap)
            res_grp = diagnostic_runner.run_fingerprint_probe(
                "group:pi/pi-worker",
                mode="quick",
                user_config=user_cfg,
                config_dir=cfg_dir,
                state_dir=st_dir,
                probe_executor=exec_swap,
            )
            self.assertEqual(res_grp["record"]["latest"]["verdict"], "opaque_mixture")

            # Overview verdict raises err issue ONLY when plugin enabled
            fp_snap = {
                "enabled": True,
                "targets": fingerprint_store.summarize_store_for_ui(state_dir=st_dir),
            }
            v_on = ui_snapshot.compute_overview_verdict(
                stats={"runs_total": 1},
                budget_summary={},
                jobs_list=[],
                backends_list=[{"status": "ready"}],
                pools=user_cfg["role_pool"],
                scores_rows=[],
                fallback_warnings=[],
                slo_rows=[],
                user_config=user_cfg,
                fingerprint_snapshot=fp_snap,
            )
            self.assertTrue(any(i.get("kind") == "fingerprint_suspected_swap" for i in v_on["issues"]))

            v_off = ui_snapshot.compute_overview_verdict(
                stats={"runs_total": 1},
                budget_summary={},
                jobs_list=[],
                backends_list=[{"status": "ready"}],
                pools=user_cfg["role_pool"],
                scores_rows=[],
                fallback_warnings=[],
                slo_rows=[],
                user_config=user_cfg,
                fingerprint_snapshot={"enabled": False, "targets": {}},
            )
            self.assertFalse(any(str(i.get("kind", "")).startswith("fingerprint_") for i in v_off["issues"]))

    def test_kernel_hard_caps_and_conformance_and_auth_policy(self) -> None:
        with self.assertRaises(diagnostic_runner.DiagnosticError):
            diagnostic_runner._validate_probe_plan({
                "plan_id": "bad",
                "probes": [{"probe_id": "p1", "layer": "L1_jsd", "prompt": "hi", "repeat": 250}],
            })
        with self.assertRaises(diagnostic_runner.DiagnosticError):
            diagnostic_runner._validate_probe_plan({
                "plan_id": "bad2",
                "probes": [{"probe_id": "p1", "layer": "L1_jsd", "prompt": "x" * 5000, "repeat": 1}],
            })

        self.assertEqual(ui_auth.EXACT_ENDPOINT_POLICY[("POST", "/api/fingerprint/run")], "local_only")
        self.assertEqual(ui_auth.EXACT_ENDPOINT_POLICY[("POST", "/api/fingerprint/baseline")], "local_only")
        self.assertEqual(ui_auth.EXACT_ENDPOINT_POLICY[("POST", "/api/plugins/install")], "cli_only")
        self.assertEqual(ui_auth.EXACT_ENDPOINT_POLICY[("POST", "/api/plugins/remove")], "cli_only")

        with tempfile.TemporaryDirectory() as td:
            pdir = _write_test_diag_plugin(pathlib.Path(td) / "conf-plugin")
            conf = plugin_devkit.run_plugin_conformance(pdir, timeout_sec=10.0)
            self.assertTrue(conf["ok"], f"Conformance failed: {conf}")

    def test_default_probe_executor_real_signatures_and_target_listing(self) -> None:
        from unittest import mock

        user_cfg = {
            "role_pool": {
                "worker": [{"backend": "grok", "model": "grok-4.7-build-fast"}],
                "fast": [{"backend": "api", "model": "openai/gpt-4o-mini"}],
            },
            "route_groups": {
                "pi-worker": {"backend": "pi", "model": "magpie/group/worker"},
            },
        }
        listed = diagnostic_runner.list_probable_targets(user_config=user_cfg)
        keys = {x["target_key"] for x in listed}
        self.assertIn("ext:grok/grok-4.7-build-fast", keys)
        self.assertIn("group:pi/pi-worker", keys)

        probe = {"probe_id": "jsd:num100:en", "layer": "L1_jsd", "prompt": "Pick 1..100", "system_prompt": "One word.", "max_tokens": 16, "disable_thinking": True}

        with mock.patch("api_client.call_api_backend") as mock_api:
            mock_api.return_value = {
                "ok": True,
                "duration_ms": 95,
                "parsed": {"text": "42", "input_tokens": 18, "output_tokens": 1, "reasoning_tokens": 0, "resolved_model": "gpt-4o-mini"},
            }
            s_api = diagnostic_runner._default_probe_executor(
                {"backend": "api", "model": "openai/gpt-4o-mini"}, probe, user_config=user_cfg
            )
            self.assertTrue(s_api["ok"])
            self.assertEqual(s_api["text"], "42")
            self.assertEqual(s_api["served_model"], "gpt-4o-mini")
            mock_api.assert_called_once()

        with mock.patch("runner.run_offload") as mock_run:
            mock_run.return_value = mock.MagicMock(
                ok=True, text="42", input_tokens=20, output_tokens=2, reasoning_tokens=0,
                resolved_model="grok-4.7-build-fast", model="grok-4.7-build-fast", duration_ms=110, error=None,
            )
            s_cli = diagnostic_runner._default_probe_executor(
                {"backend": "grok", "model": "grok-4.7-build-fast"}, probe, user_config=user_cfg
            )
            self.assertTrue(s_cli["ok"])
            self.assertEqual(s_cli["text"], "42")
            kwargs = mock_run.call_args.kwargs
            self.assertEqual(kwargs["scene"], "fast")
            self.assertEqual(kwargs["timeout"], 45)
            self.assertTrue(kwargs["_probe_mode"])


if __name__ == "__main__":
    unittest.main()
