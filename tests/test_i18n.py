from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import audit  # noqa: E402
import budget  # noqa: E402
import doctor  # noqa: E402
import i18n  # noqa: E402
import offload  # noqa: E402
import role_pool  # noqa: E402
import trust  # noqa: E402


class I18nCatalogAndResolutionTests(unittest.TestCase):
    def test_catalog_key_parity_and_non_empty(self) -> None:
        self.assertEqual(set(i18n.CATALOG["en"].keys()), set(i18n.CATALOG["zh"].keys()))
        self.assertGreater(len(i18n.CATALOG["en"]), 40)
        for loc in ("en", "zh"):
            for k, v in i18n.CATALOG[loc].items():
                self.assertIsInstance(v, str, f"{loc}.{k} must be str")
                self.assertTrue(v.strip(), f"{loc}.{k} must be non-empty")

    def test_resolve_lang_precedence_and_normalization(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_OFFLOAD_LANG", None)
            self.assertEqual(i18n.resolve_lang(None), "en")
            self.assertEqual(i18n.resolve_lang("zh"), "zh")
            self.assertEqual(i18n.resolve_lang("zh-CN"), "zh")
            self.assertEqual(i18n.resolve_lang("ZH_TW"), "zh")
            self.assertEqual(i18n.resolve_lang("en-US"), "en")
            self.assertEqual(i18n.resolve_lang("fr"), "en")

        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_LANG": "zh-CN"}):
            self.assertEqual(i18n.resolve_lang(None), "zh")
            self.assertEqual(i18n.resolve_lang("en"), "en")

    def test_translate_supports_key_kwarg_and_fallback(self) -> None:
        self.assertEqual(i18n.t("missing.key", "zh"), "missing.key")
        rendered = i18n.t("budget.day", lang="zh", key="2026-12-11", usd=1.25, tokens="10.0k", runs=3)
        self.assertIn("2026-12-11", rendered)
        self.assertIn("$1.25", rendered)


class I18nFormatterTests(unittest.TestCase):
    def test_doctor_report_en_and_zh(self) -> None:
        rep = {
            "ok": False,
            "verdict": "ISSUES_FOUND",
            "python": "3.14.0",
            "platform": "macOS",
            "counts": {"pass": 1, "warn": 0, "fail": 1},
            "checks": [
                {"id": "python_version", "name": "Python version", "status": "PASS", "detail": "Python 3.14.0 (>= 3.10)", "fix": ""},
                {"id": "mcp_boot_self_test", "name": "MCP boot self-test", "status": "FAIL", "detail": "boom", "fix": "python3 scripts/offload.py doctor"},
            ],
        }
        en = doctor.format_doctor_report(rep, lang="en")
        zh = doctor.format_doctor_report(rep, lang="zh")
        self.assertIn("# agent-offload Doctor", en)
        self.assertIn("MCP boot self-test", en)
        self.assertIn("诊断", zh)
        self.assertIn("通过", zh)
        self.assertIn("失败", zh)
        self.assertIn("修复建议", zh)
        self.assertIn("MCP 启动自检", zh)
        # Underlying JSON dict must remain untouched in English
        self.assertEqual(rep["checks"][0]["status"], "PASS")
        self.assertEqual(rep["checks"][1]["name"], "MCP boot self-test")

    def test_stats_report_en_and_zh(self) -> None:
        summary = {
            "window": "7d",
            "audit_path": "/tmp/audit.jsonl",
            "events_read": 3,
            "skipped_lines": 0,
            "runs_total": 3,
            "runs_ok": 2,
            "runs_partial": 1,
            "runs_escalated": 0,
            "runs_failed": 0,
            "runs_stopped": 0,
            "runs_measured_tokens": 3,
            "runs_unmeasured_tokens": 0,
            "fallback_runs": 1,
            "total_duration_ms": 15000,
            "total_shielded_tokens": 120000,
            "total_brief_tokens_est": 2000,
            "total_worker_input": 80000,
            "total_worker_cache_read": 60000,
            "total_worker_cache_write": 0,
            "total_worker_output": 4000,
            "kv_cache_hit_rate_pct": 75.0,
            "total_worker_cost_usd": 0.12,
            "total_est_brain_cost_usd": 1.2,
            "total_est_saved_usd": 1.08,
            "ref_brain_models": ["claude-opus-4"],
            "guardrail_catches": {"budget": 1},
            "by_scene": {"research": {"runs": 3, "ok": 2, "shielded_tokens": 120000, "worker_cost_usd": 0.12, "est_saved_usd": 1.08}},
            "by_backend": {"pi": {"runs": 3, "ok": 2, "shielded_tokens": 120000, "worker_cost_usd": 0.12, "est_saved_usd": 1.08}},
        }
        en = audit.format_stats_report(summary, lang="en")
        zh = audit.format_stats_report(summary, lang="zh")
        self.assertIn("7d", en)
        self.assertIn("agent-offload", en)
        self.assertNotEqual(en, zh)
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh))
        self.assertIn("research", zh)
        self.assertIn("pi", zh)

    def test_budget_report_en_zh_and_json_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = pathlib.Path(tmp) / "budget.json"
            budget.record_spend(
                backend="opencode",
                cost_usd=0.25,
                tokens=20000,
                cwd=tmp,
                budget_path=bpath,
            )
            summary = budget.get_budget_summary({}, cwd=tmp, budget_path=bpath)
            en = budget.format_budget_report(summary, as_json=False, lang="en")
            zh = budget.format_budget_report(summary, as_json=False, lang="zh")
            self.assertIn("Budget ledger (cross-CLI)", en)
            self.assertIn("opencode:", en)
            self.assertIn("opencode:", zh)
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh))
            self.assertEqual(
                budget.format_budget_report(summary, as_json=True, lang="en"),
                budget.format_budget_report(summary, as_json=True, lang="zh"),
            )

    def test_discovery_and_setup_report_en_and_zh(self) -> None:
        en_disc = offload.format_discovery(str(ROOT), lang="en")
        zh_disc = offload.format_discovery(str(ROOT), lang="zh")
        self.assertIn("## Installed Backends", en_disc)
        self.assertIn("## Available Scenes", en_disc)
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh_disc))
        self.assertIn("research", zh_disc)

        sample_report = {
            "ready": True,
            "config_path": "/tmp/config.json",
            "written": False,
            "written_path": None,
            "write_skipped_reason": "dry_run",
            "default_backend": "pi",
            "installed_backends": ["pi"],
            "ready_backends": ["pi"],
            "needs_manual_bind": [],
            "flagship_only_backends": [],
            "warnings": [],
            "scans": [],
            "choices": {},
            "proposed_config": {"default_backend": "pi"},
            "smoke": None,
            "mcp_snippets": {
                "antigravity": "{}",
                "claude_code": "claude mcp add ...",
                "claude_code_hook": "{}",
                "codex": "codex mcp add ...",
            },
        }
        en_setup = offload.format_setup_report(sample_report, lang="en")
        zh_setup = offload.format_setup_report(sample_report, lang="zh")
        self.assertNotEqual(en_setup, zh_setup)
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh_setup))

    def test_interactive_setup_wizard_zh(self) -> None:
        report = {
            "choices": {
                "detected_flagships": ["claude-opus-4"],
                "brain_reference": {
                    "recommended": "claude-opus-4",
                    "options": [{"index": 1, "id": "claude-opus-4", "label": "claude-opus-4", "recommended": True}],
                },
                "worker": {
                    "recommended": ["pi:worker-1"],
                    "options": [{"index": 1, "id": "pi:worker-1", "label": "pi:worker-1", "recommended": True}],
                },
                "fast": {
                    "recommended": ["pi:fast-1"],
                    "options": [{"index": 1, "id": "pi:fast-1", "label": "pi:fast-1", "recommended": True}],
                },
                "review_pool": {
                    "recommended": [],
                    "options": [{"index": 1, "id": "opencode:rev-1", "label": "opencode:rev-1", "recommended": False}],
                },
            },
            "proposed_config": {},
        }
        answers = iter(["", "", "", "0"])
        lines: list[str] = []
        role_pool.run_interactive_setup_wizard(
            report,
            write=False,
            input_fn=lambda prompt: (lines.append(prompt), next(answers))[1],
            output_fn=lines.append,
            lang="zh",
        )
        joined = "\n".join(lines)
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in joined))
        self.assertIn("pi:worker-1", joined)
        self.assertIn("role_pool_applied", report)


class I18nCliAndGuardrailTests(unittest.TestCase):
    def _run_cli(self, argv: list[str], env_extra: dict[str, str] | None = None) -> tuple[int, str]:
        buf = io.StringIO()
        env = dict(os.environ)
        env.pop("AGENT_OFFLOAD_LANG", None)
        if env_extra:
            env.update(env_extra)
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(sys, "argv", ["offload.py", *argv]):
                with contextlib.redirect_stdout(buf):
                    rc = offload._cli()
        return rc, buf.getvalue()

    def test_cli_lang_flag_both_positions_and_json_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = pathlib.Path(tmp) / "budget.json"
            with (
                mock.patch.object(budget, "resolve_budget_path", return_value=bpath),
                mock.patch.object(budget.time, "time", return_value=1700000000.0),
            ):
                rc1, zh_after = self._run_cli(["budget", "--lang", "zh"])
                rc2, zh_before = self._run_cli(["--lang", "zh", "budget"])
                self.assertEqual(rc1, 0)
                self.assertEqual(rc2, 0)
                self.assertEqual(zh_after, zh_before)
                self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in zh_after))

                _, json_en = self._run_cli(["budget", "--json", "--lang", "en"])
                _, json_zh = self._run_cli(["budget", "--json", "--lang", "zh"])
                _, json_env = self._run_cli(["budget", "--json"], env_extra={"AGENT_OFFLOAD_LANG": "zh"})
                self.assertEqual(json.loads(json_en), json.loads(json_zh))
                self.assertEqual(json_en, json_zh)
                self.assertEqual(json_en, json_env)

                _, reset_json_en = self._run_cli(["budget", "--reset", "today", "--json", "--lang", "en"])
                _, reset_json_zh = self._run_cli(["budget", "--reset", "today", "--json", "--lang", "zh"])
                self.assertEqual(reset_json_en, reset_json_zh)
                _, reset_zh = self._run_cli(["budget", "--reset", "today", "--lang", "zh"])
                self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in reset_zh))

        rc_d1, disc_zh = self._run_cli(["discover", "--lang", "zh"])
        rc_d2, disc_zh2 = self._run_cli(["--lang", "zh", "discover"])
        self.assertEqual(rc_d1, 0)
        self.assertEqual(rc_d2, 0)
        self.assertEqual(disc_zh, disc_zh2)
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in disc_zh))

        _, djson_en = self._run_cli(["discover", "--json", "--lang", "en"])
        _, djson_zh = self._run_cli(["discover", "--json", "--lang", "zh"])
        self.assertEqual(djson_en, djson_zh)

    def test_programmatic_markers_stay_english_under_zh_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = pathlib.Path(tmp) / "budget.json"
            budget.record_spend(backend="pi", cost_usd=5.0, tokens=1000, cwd=tmp, budget_path=bpath)
            with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_LANG": "zh"}):
                chk = budget.check_budget({"budget": {"daily_usd": 1.0}}, cwd=tmp, budget_path=bpath)
                self.assertFalse(chk["allowed"])
                self.assertIn("[BUDGET_EXCEEDED]", chk["hard_block_reason"] or "")

                chk_warn = budget.check_budget(
                    {"budget": {"daily_usd": 6.0, "warn_ratio": 0.8}}, cwd=tmp, budget_path=bpath
                )
                self.assertTrue(chk_warn["allowed"])
                self.assertTrue(any("[BUDGET_WARNING]" in w for w in chk_warn["warnings"]))

                tr = trust.format_trust_violation("exec", "scoped-write", ["outside.py"], ["inside.py"])
                self.assertIn("[TRUST_VIOLATION]", tr)


if __name__ == "__main__":
    unittest.main()
