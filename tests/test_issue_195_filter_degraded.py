#!/usr/bin/env python3
"""Regression tests for Issue #195: filter degraded warnings in show/doctor to active role_pool/route_groups."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import time
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import doctor  # noqa: E402
import role_pool  # noqa: E402
import routing_scores  # noqa: E402
import setup_wizard  # noqa: E402


class TestIssue195FilterActiveDegradedWarnings(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = pathlib.Path(self._tmp.name) / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _degrade_bucket(self, target_key: str, scene: str = "research") -> None:
        t0 = time.time() - 100.0
        for i in range(6):
            routing_scores.record_run_outcome(
                {"ok": False, "outcome": "stall_detected", "stall_detected": True, "turns": 3},
                target_key=target_key,
                scene=scene,
                state_dir=self.state_dir,
                now=t0 + i * 10,
            )

    def test_retired_degraded_bucket_does_not_warn_in_doctor_or_show(self) -> None:
        retired_tk = "ext:pi/worker"
        self._degrade_bucket(retired_tk, scene="research")

        active_cfg = {
            "route_groups": {
                "pi-worker": {
                    "backend": "pi",
                    "model": "magpie/group/worker",
                    "capability_band": "exec",
                }
            },
            "role_pool": {
                "worker": ["group:pi-worker", "grok:grok-4.7-build-fast"],
            },
        }
        active_keys = role_pool.get_active_target_keys(active_cfg)
        self.assertIn("group:pi/pi-worker", active_keys)
        self.assertNotIn(retired_tk, active_keys)

        chk = doctor.check_degraded_routing_scores(config=active_cfg, state_dir=self.state_dir)
        self.assertEqual(chk["status"], "PASS")
        self.assertIn("1 retired historical bucket(s) ignored", chk["detail"])

        payload = setup_wizard.build_show_payload(
            ".",
            load_user_config_fn=lambda: active_cfg,
            discover_backends_fn=lambda: [],
            state_dir=self.state_dir,
        )
        self.assertEqual(payload["degraded_scores"], [])
        self.assertEqual(payload["retired_degraded_scores_count"], 1)

    def test_active_degraded_bucket_still_warns_while_retired_omitted(self) -> None:
        retired_tk = "ext:opencode/legacy-old"
        active_tk = "group:pi/pi-worker"
        self._degrade_bucket(retired_tk, scene="research")
        self._degrade_bucket(active_tk, scene="exec")

        active_cfg = {
            "route_groups": {
                "pi-worker": {
                    "backend": "pi",
                    "model": "magpie/group/worker",
                    "capability_band": "exec",
                }
            },
            "role_pool": {
                "worker": ["group:pi-worker"],
            },
        }

        chk = doctor.check_degraded_routing_scores(config=active_cfg, state_dir=self.state_dir)
        self.assertEqual(chk["status"], "WARN")
        self.assertIn(active_tk, chk["detail"])
        self.assertNotIn(retired_tk, chk["detail"])
        self.assertIn("1 retired bucket(s) omitted", chk["detail"])

        payload = setup_wizard.build_show_payload(
            ".",
            load_user_config_fn=lambda: active_cfg,
            discover_backends_fn=lambda: [],
            state_dir=self.state_dir,
        )
        self.assertEqual(len(payload["degraded_scores"]), 1)
        self.assertEqual(payload["degraded_scores"][0]["target_key"], active_tk)
        self.assertEqual(payload["retired_degraded_scores_count"], 1)


if __name__ == "__main__":
    unittest.main()
