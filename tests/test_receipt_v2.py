#!/usr/bin/env python3
"""Tests for #129 Part 1: readable/localized ⚡ AO v2 receipts, config switches, batch fix & privacy."""

from __future__ import annotations

import json
import os
import pathlib
import socket
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import audit  # noqa: E402
import i18n  # noqa: E402
import runner  # noqa: E402
import setup_wizard  # noqa: E402


class TestReceiptAndTelemetryConfig(unittest.TestCase):
    def test_defaults_and_config_immutability(self) -> None:
        raw_cfg = {"backends": {"pi": {"model": "deepseek-v3"}}}
        before = json.dumps(raw_cfg, sort_keys=True)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_OFFLOAD_LANG", None)
            rec = i18n.get_receipt_config(raw_cfg)
            tel = i18n.get_telemetry_config(raw_cfg)
        self.assertEqual(json.dumps(raw_cfg, sort_keys=True), before)
        self.assertEqual(rec["style"], "v2")
        self.assertEqual(rec["mode"], "compact")
        self.assertEqual(rec["lang"], "auto")
        self.assertEqual(rec["resolved_lang"], "en")
        self.assertTrue(rec["show_score"])
        self.assertTrue(rec["redact_targets"])
        self.assertTrue(tel["local_learning"])
        self.assertFalse(tel["community_opt_in"])
        # Explicit v1 opt-out stays respected
        self.assertEqual(i18n.get_receipt_config({"receipt": {"style": "v1"}})["style"], "v1")

    def test_lang_precedence_cli_config_env_cjk_auto_en(self) -> None:
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_LANG": "zh"}):
            rec_auto = i18n.get_receipt_config({"receipt": {"lang": "auto"}})
            self.assertEqual(rec_auto["resolved_lang"], "zh")
            rec_en = i18n.get_receipt_config({"receipt": {"lang": "en"}})
            self.assertEqual(rec_en["resolved_lang"], "en")
            # Explicit cli_lang beats config.receipt.lang
            rec_cli = i18n.get_receipt_config({"receipt": {"lang": "en"}}, cli_lang="zh")
            self.assertEqual(rec_cli["resolved_lang"], "zh")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_OFFLOAD_LANG", None)
            rec_default = i18n.get_receipt_config({})
            self.assertEqual(rec_default["resolved_lang"], "en")
            # Content-language auto-detection resolves Chinese when prompt/text contains CJK
            rec_cjk = i18n.get_receipt_config({}, sample_text="请核查这两个 issue 的真实根因")
            self.assertEqual(rec_cjk["resolved_lang"], "zh")
            # Explicit config.receipt.lang="en" overrides CJK content auto-detection
            rec_pin_en = i18n.get_receipt_config({"receipt": {"lang": "en"}}, sample_text="中文内容")
            self.assertEqual(rec_pin_en["resolved_lang"], "en")
            # OffloadResult.format_for_brain auto-localizes receipt on Chinese prompt/text
            zh_res = runner.OffloadResult(
                ok=True,
                scene="research",
                access="read",
                backend="pi",
                model="deepseek-v3",
                thinking="low",
                text="已完成分析",
                duration_ms=4200,
                shielded_tokens=12000,
                cost_usd=0.03,
            )
            with mock.patch.object(runner, "load_user_config", return_value={}):
                out_zh = zh_res.format_for_brain()
            self.assertIn("⚡ AO: 调研 → pi/deepseek-v3:low · 4.2s · 主脑省≈12.0k tok · $0.03", out_zh)
            # English tune_hint from routing_scores is localized in zh v2 receipts
            zh_degraded = runner.format_ao_receipt(
                1,
                ["pi/deepseek-v3:low"],
                style="v2",
                lang="zh",
                scene="review-diff",
                tune_hint="⚠ run 'offload tune'",
            )
            self.assertIn("⚠ 建议运行 'offload tune'", zh_degraded)


class TestReceiptV2Formatting(unittest.TestCase):
    def test_v1_backward_compat_unchanged(self) -> None:
        line = runner.format_ao_receipt(
            1,
            ["pi/deepseek-v3:medium"],
            duration_ms=4400,
            shielded_tokens=24500,
            cost_usd=0.02,
        )
        self.assertEqual(
            line,
            "⚡ AO: 1 worker (pi/deepseek-v3:medium) · 4.4s · shielded≈24.5k tok · $0.02",
        )

    def test_v2_en_and_zh_compact_with_redaction_and_neutral_zh_quota(self) -> None:
        en_line = runner.format_ao_receipt(
            1,
            ["pi/gateway/group/private-alias:medium"],
            style="v2",
            lang="en",
            scene="exec",
            duration_ms=18200,
            shielded_tokens=31400,
            brain_billing="subscription",
            score=86.0,
            score_delta=1.2,
            redact_targets=True,
            capability_band="exec",
            update_notice="⬆ v1.11.0 available",
        )
        self.assertTrue(en_line.startswith("⚡ AO: exec → pi/group:exec"))
        self.assertNotIn("private-alias", en_line)
        self.assertIn("quota protected (subscription)", en_line)
        self.assertIn("score 86 (+1.2)", en_line)
        self.assertTrue(en_line.endswith("⬆ v1.11.0 available"))

        zh_line = runner.format_ao_receipt(
            1,
            ["pi/gateway/group/private-alias:medium"],
            style="v2",
            lang="zh",
            scene="exec",
            duration_ms=18200,
            shielded_tokens=31400,
            brain_billing="subscription",
            score=86.0,
            score_delta=1.2,
            redact_targets=True,
            capability_band="exec",
            tune_hint="⚠ 建议运行 'offload tune'",
        )
        self.assertTrue(zh_line.startswith("⚡ AO: 执行 → pi/group:exec"))
        self.assertIn("订阅额度模式", zh_line)
        self.assertNotIn("已保护主模型额度", zh_line)
        self.assertIn("评分 86 (+1.2)", zh_line)
        self.assertIn("⚠ 建议运行 'offload tune'", zh_line)

    def test_v2_redact_targets_false_preserves_alias(self) -> None:
        line = runner.format_ao_receipt(
            1,
            ["pi/group:worker"],
            style="v2",
            scene="research",
            redact_targets=False,
        )
        self.assertIn("pi/group:worker", line)

    def test_v1_redact_targets_and_batch_respects_receipt_config(self) -> None:
        v1_redacted = runner.format_ao_receipt(
            1,
            ["pi/gateway/group/secret-alias:medium"],
            style="v1",
            redact_targets=True,
            capability_band="exec",
        )
        self.assertIn("pi/group:exec", v1_redacted)
        self.assertNotIn("secret-alias", v1_redacted)

        r1 = runner.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="gateway/group/secret-alias",
            thinking="medium",
            text="ok",
            duration_ms=1000,
            shielded_tokens=2000,
        )
        cfg = {"receipt": {"style": "v2", "lang": "zh", "redact_targets": True}}
        with mock.patch.object(runner, "load_user_config", return_value=cfg):
            batch_out = runner.format_batch_for_brain([("a", r1)])
        self.assertEqual(batch_out.count("⚡ AO:"), 1)
        receipt_line = [ln for ln in batch_out.splitlines() if ln.startswith("⚡ AO:")][0]
        self.assertNotIn("secret-alias", receipt_line)
        self.assertIn("pi/group:worker", receipt_line)
        self.assertIn("主脑省≈", receipt_line)

    def test_v2_fallback_demoted_exhausted_and_dirty_markers_stay_english_in_zh(self) -> None:
        fb = runner.format_ao_receipt(
            1,
            ["opencode/qwen3-coder"],
            style="v2",
            lang="zh",
            scene="research",
            fallback_tag="[FALLBACK: pi/group:read -> opencode/qwen3-coder (http_429)]",
            duration_ms=14100,
        )
        self.assertIn("[FALLBACK: pi/group:read -> opencode/qwen3-coder (http_429)]", fb)
        self.assertTrue(fb.startswith("⚡ AO: 调研 → opencode/qwen3-coder"))

        dem = runner.format_ao_receipt(
            1,
            ["opencode/qwen3-coder"],
            style="v2",
            lang="zh",
            scene="exec",
            demoted_tag="[DEMOTED: pi/group:exec(44) -> opencode/qwen3-coder(82)]",
        )
        self.assertIn("[DEMOTED: pi/group:exec(44) -> opencode/qwen3-coder(82)]", dem)

        exh = runner.format_ao_receipt(
            1,
            ["pi/group:exec"],
            style="v2",
            lang="zh",
            scene="exec",
            escalated_tag="[FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]",
        )
        self.assertIn("主脑接管 [FALLBACK_EXHAUSTED: ESCALATE_TO_BRAIN]", exh)

        dirty = runner.format_ao_receipt(
            1,
            ["pi/group:exec"],
            style="v2",
            lang="en",
            scene="exec",
            escalated_tag="[FALLBACK_ABORTED_DIRTY_WORKTREE]",
        )
        self.assertIn("Brain takeover [FALLBACK_ABORTED_DIRTY_WORKTREE]", dirty)

    def test_v2_verbose_two_line_echo(self) -> None:
        out = runner.format_ao_receipt(
            1,
            ["pi/deepseek-v3"],
            style="v2",
            mode="verbose",
            lang="en",
            scene="exec",
            run_id="r-8a1c",
            why_note="L2-exec verifiable edit",
            update_notice="↻ v1.11.0 on disk (restart MCP)",
        )
        lines = out.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("⚡ AO: exec → pi/deepseek-v3"))
        self.assertTrue(lines[0].endswith("↻ v1.11.0 on disk (restart MCP)"))
        self.assertTrue(lines[1].startswith("  ↳ "))
        self.assertIn("run=r-8a1c", lines[1])
        self.assertIn("why: L2-exec verifiable edit", lines[1])
        self.assertIn("offload feedback --down r-8a1c", lines[1])

    def test_batch_emits_single_summary_receipt_and_run_id_footer(self) -> None:
        r1 = runner.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="deepseek-v3",
            thinking="medium",
            text="finding 1",
            duration_ms=2000,
            shielded_tokens=5000,
            run_id="abc123def456",
        )
        r2 = runner.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="qwen3-coder",
            thinking="medium",
            text="finding 2",
            duration_ms=3000,
            shielded_tokens=7000,
            run_id="789012fedcba",
        )
        single = r1.format_for_brain()
        self.assertIn("run=abc123def456", single)
        self.assertEqual(single.count("⚡ AO:"), 1)

        batch_out = runner.format_batch_for_brain([("a", r1), ("b", r2)])
        self.assertEqual(batch_out.count("⚡ AO:"), 1)
        self.assertIn("run=abc123def456", batch_out)
        self.assertIn("run=789012fedcba", batch_out)


class TestDirectRatioAndShowAndPrivacy(unittest.TestCase):
    def test_hook_observed_direct_ratio_full_vs_subagent_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            state_dir = root / "state"
            state_dir.mkdir(parents=True)
            (state_dir / "direct_tool_stats.json").write_text(
                json.dumps({"repos": {"repo-a": {"direct_tool_calls": 6}}}),
                encoding="utf-8",
            )
            audit_path = root / "audit.jsonl"
            evt = audit.build_run_event(
                scene="research",
                access="read",
                backend="pi",
                model="deepseek-v3",
                thinking="medium",
                ok=True,
                partial=False,
                timed_out=False,
                needs_brain_decision=False,
                config_error=False,
                read_only_violation=False,
                circuit_breaker_tripped=False,
                error=None,
                duration_ms=2000,
                turns=2,
                tool_calls=3,
                input_tokens=4000,
                output_tokens=500,
                cache_read_tokens=1000,
                cache_write_tokens=0,
                worker_cost_usd=0.002,
                returned_text="ok",
            )
            audit.append_audit_event(evt, audit_path=audit_path)
            audit.append_audit_event(evt, audit_path=audit_path)

            summary_full = audit.compute_stats(audit_path, hook_profile="full")
            hdr = summary_full["hook_observed_direct_ratio"]
            self.assertEqual(hdr["status"], "ok")
            self.assertEqual(hdr["label"], "hook-observed")
            self.assertEqual(hdr["denominator"], "tool_calls")
            self.assertEqual(hdr["ratio_pct"], 75.0)
            rep_full = audit.format_stats_report(summary_full, lang="en")
            self.assertIn("Hook-observed direct tool ratio: **75.0%**", rep_full)

            summary_sub = audit.compute_stats(audit_path, hook_profile="subagent-only")
            self.assertEqual(summary_sub["hook_observed_direct_ratio"]["status"], "n/a")
            self.assertIsNone(summary_sub["hook_observed_direct_ratio"]["ratio_pct"])
            rep_sub = audit.format_stats_report(summary_sub, lang="zh")
            self.assertIn("**n/a**", rep_sub)

    def test_show_payload_exposes_receipt_and_telemetry_and_no_outbound_network(self) -> None:
        cfg = {
            "receipt": {"style": "v2", "mode": "verbose", "lang": "zh", "redact_targets": True},
            "telemetry": {"local_learning": True, "community_opt_in": False},
        }
        with mock.patch.object(socket, "create_connection", side_effect=AssertionError("network blocked")):
            payload = setup_wizard.build_show_payload(
                cwd=str(REPO_ROOT),
                load_user_config_fn=lambda: cfg,
                discover_backends_fn=lambda: [],
            )
            self.assertEqual(payload["receipt"]["style"], "v2")
            self.assertEqual(payload["receipt"]["mode"], "verbose")
            self.assertEqual(payload["telemetry"]["local_learning"], True)
            self.assertEqual(payload["telemetry"]["community_opt_in"], False)

            # JSON-output purity: json.dumps succeeds with no trailing receipt text
            raw_json = json.dumps(payload)
            self.assertNotIn("⚡ AO:", raw_json)

            # Also verify receipt & audit paths do zero outbound network when community_opt_in=False
            _ = runner.format_ao_receipt(1, ["pi/deepseek-v3"], style="v2", lang="zh", scene="exec")


if __name__ == "__main__":
    unittest.main()
