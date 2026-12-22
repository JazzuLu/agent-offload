from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import council  # noqa: E402
import mcp_server  # noqa: E402
import offload  # noqa: E402


def _make_result(**overrides) -> offload.OffloadResult:
    defaults = dict(
        ok=True,
        scene="research",
        access="read",
        backend="pi",
        model="worker-v1",
        thinking="medium",
        text="Summary output",
        duration_ms=12300,
        turns=4,
        tool_calls=6,
        input_tokens=10000,
        output_tokens=1500,
        cache_read_tokens=8000,
        cache_write_tokens=0,
        cost_usd=0.042,
        shielded_tokens=42000,
        est_saved_usd=0.18,
    )
    defaults.update(overrides)
    return offload.OffloadResult(**defaults)


class VisibilityReceiptTests(unittest.TestCase):
    def test_single_format_for_brain_keeps_footer_and_appends_receipt(self) -> None:
        res = _make_result()
        out = res.format_for_brain()
        self.assertIn("[offload:research | backend=pi | model=worker-v1:medium | 12.3s", out)
        last_line = out.splitlines()[-1]
        self.assertEqual(
            last_line,
            "⚡ AO: research → pi/worker-v1:medium · 12.3s · shielded≈42.0k tok · $0.04",
        )

    def test_sub_cent_and_zero_cost_and_status_notes(self) -> None:
        sub_cent = _make_result(cost_usd=0.0042, shielded_tokens=850, partial=True, ok=False)
        self.assertEqual(
            sub_cent.format_for_brain().splitlines()[-1],
            "⚡ AO: research → pi/worker-v1:medium · 12.3s · shielded≈850 tok · $0.0042 · partial",
        )
        zero_cost = _make_result(cost_usd=0.0, shielded_tokens=0, duration_ms=0, needs_brain_decision=True)
        self.assertEqual(
            zero_cost.format_for_brain().splitlines()[-1],
            "⚡ AO: research → pi/worker-v1:medium · escalated",
        )
        failed = _make_result(ok=False, partial=False, cost_usd=0.0, shielded_tokens=0)
        self.assertTrue(failed.format_for_brain().splitlines()[-1].endswith("· failed"))

    def test_batch_format_for_brain_aggregates_and_dedups(self) -> None:
        r1 = _make_result(backend="pi", model="m1", thinking="medium", duration_ms=10000, shielded_tokens=60000, cost_usd=0.05)
        r2 = _make_result(backend="pi", model="m1", thinking="medium", duration_ms=25000, shielded_tokens=120000, cost_usd=0.07)
        out = offload.format_batch_for_brain([("a", r1), ("b", r2)])
        self.assertIn("=== offload_batch complete: 2/2 succeeded ===", out)
        self.assertEqual(
            out.splitlines()[-1],
            "⚡ AO: 2 workers → pi/m1:medium · 25.0s · shielded≈180.0k tok · $0.12",
        )
        out_wall = offload.format_batch_for_brain([("a", r1), ("b", r2)], wall_ms=48200)
        self.assertIn("· 48.2s ·", out_wall.splitlines()[-1])

    def test_batch_receipt_truncates_many_targets_and_marks_partial_ok(self) -> None:
        items = [
            ("a", _make_result(backend="pi", model="m1", thinking="low")),
            ("b", _make_result(backend="opencode", model="m2", thinking="low")),
            ("c", _make_result(backend="kimi", model="m3", thinking="low", ok=False)),
        ]
        last = offload.format_batch_for_brain(items).splitlines()[-1]
        self.assertIn("⚡ AO: 3 workers → pi/m1:low, opencode/m2:low +1", last)
        self.assertTrue(last.endswith("· 2/3 ok"))

    def test_council_format_for_brain_emits_receipt(self) -> None:
        res = council.CouncilResult(
            ok=True,
            scene="review-diff",
            round_num=1,
            max_rounds=2,
            reviewers=[
                {"backend": "pi", "model": "deepseek-v3", "family": "deepseek", "ok": True, "signals": {"verdict": "PASS"}, "text": "LGTM"},
                {"backend": "opencode", "model": "qwen-coder", "family": "qwen", "ok": True, "signals": {"verdict": "PASS"}, "text": "LGTM"},
            ],
            agreement="UNANIMOUS",
            total_cost_usd=0.08,
            total_shielded_tokens=95000,
        )
        out = res.format_for_brain()
        self.assertIn("[offload:review-diff --council | round=1/2", out)
        self.assertEqual(
            out.splitlines()[-1],
            "⚡ AO: review-diff → pi/deepseek-v3, opencode/qwen-coder · shielded≈95.0k tok · $0.08",
        )

    def test_mcp_progress_emitter_prefixes_without_duplicating(self) -> None:
        emitted: list[dict] = []
        emitter = mcp_server.ProgressEmitter(
            "tok-1",
            150,
            "offload_run(research)",
            writer=emitted.append,
        )
        msg1 = emitter._format_message(12.0)
        self.assertTrue(msg1.startswith("⚡ [agent-offload] "))
        self.assertIn("offload_run(research) 12s/150s", msg1)

        emitter_prefixed = mcp_server.ProgressEmitter(
            "tok-2",
            150,
            "⚡ [agent-offload] offload_batch",
            writer=emitted.append,
        )
        msg2 = emitter_prefixed._format_message(5.0)
        self.assertTrue(msg2.startswith("⚡ [agent-offload] "))
        self.assertEqual(msg2.count("⚡ [agent-offload] "), 1)

        emitter._t0 = mcp_server.time.monotonic() - 1.5
        emitter._emit_tick()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["method"], "notifications/progress")
        self.assertTrue(emitted[0]["params"]["message"].startswith("⚡ [agent-offload] "))

    def test_agents_md_documents_receipt_and_default_first(self) -> None:
        content = (ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("⚡ AO:", content)
        self.assertIn("Default-first AO", content)


if __name__ == "__main__":
    unittest.main()
