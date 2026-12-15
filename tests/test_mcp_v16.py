#!/usr/bin/env python3
"""Unit tests for #27: concurrent threaded MCP server, 9->3 slimdown, notifications/cancelled & pre-flight budget reservation."""

from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import backends  # noqa: E402
import budget  # noqa: E402
import job_store  # noqa: E402
import mcp_server  # noqa: E402
import runner  # noqa: E402


class TestMcpV16ConcurrencyAndSlimdown(unittest.TestCase):
    def test_three_tool_schema_snapshot_and_size_budget(self) -> None:
        names = [t["name"] for t in mcp_server.TOOLS]
        self.assertEqual(names, ["offload", "offload_batch", "offload_job"])
        raw = json.dumps({"tools": mcp_server.TOOLS}, ensure_ascii=False, separators=(",", ":"))
        self.assertLess(len(raw), 3600, f"MCP tools/list schema exceeded 3600 chars: {len(raw)}")

        # Every MCP tool must declare all 4 MCP 2025-03-26 boolean annotations
        required_hints = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        for name, tool in by_name.items():
            ann = tool.get("annotations")
            self.assertIsInstance(ann, dict, f"{name} missing annotations")
            for hint in required_hints:
                self.assertIn(hint, ann, f"{name} missing annotation {hint}")
                self.assertIsInstance(ann[hint], bool, f"{name}.annotations.{hint} must be bool")
        self.assertEqual(
            by_name["offload_job"]["annotations"],
            {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        )

        # Legacy 9-tool names cleanly rejected (no dual-schema dead code)
        for old_name in ("offload_discover", "offload_setup", "offload_run", "offload_fast", "offload_start", "offload_status", "offload_result", "offload_cancel"):
            res = mcp_server._handle_tool_call(old_name, {})
            self.assertTrue(res["isError"])
            self.assertIn("Unknown tool", res["content"][0]["text"])

    def test_concurrent_ping_tools_list_and_job_status_fast_while_slow_offload_runs(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def slow_offload(**kwargs):
            started.set()
            release.wait(timeout=5.0)
            return runner.OffloadResult(
                ok=True, scene="research", access="read", backend="pi", model="cheap", thinking="medium", text="done"
            )

        r_in, w_in = os.pipe()
        out_frames: list[dict] = []
        frame_events: dict[int, threading.Event] = {i: threading.Event() for i in (1, 2, 3, 4)}

        def fake_write(msg: dict) -> None:
            out_frames.append(msg)
            rid = msg.get("id")
            if rid in frame_events:
                frame_events[rid].set()

        in_file = os.fdopen(r_in, "r", encoding="utf-8", buffering=1)
        out_writer = os.fdopen(w_in, "w", encoding="utf-8", buffering=1)

        with tempfile.TemporaryDirectory() as td:
            old_s = job_store.STATE_DIR
            job_store.STATE_DIR = pathlib.Path(td) / "state"
            try:
                with (
                    mock.patch.object(mcp_server, "run_offload", side_effect=slow_offload),
                    mock.patch.object(mcp_server, "_write_message", side_effect=fake_write),
                    mock.patch.object(sys, "stdin", in_file),
                ):
                    srv_thread = threading.Thread(target=mcp_server.main, daemon=True)
                    srv_thread.start()

                    # Send slow offload request id=1
                    out_writer.write(json.dumps({
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "offload", "arguments": {"prompt": "slow work", "cwd": td}},
                    }) + "\n")
                    out_writer.flush()
                    self.assertTrue(started.wait(timeout=2.0), "slow offload worker did not start")

                    # While id=1 is blocked, ping (2), tools/list (3), and offload_job status (4) must reply in <100ms!
                    t0 = time.monotonic()
                    for req in (
                        {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}},
                        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
                        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "offload_job", "arguments": {"action": "status"}}},
                    ):
                        out_writer.write(json.dumps(req) + "\n")
                    out_writer.flush()

                    for fast_id in (2, 3, 4):
                        self.assertTrue(frame_events[fast_id].wait(timeout=1.0), f"request {fast_id} blocked behind slow offload")
                    fast_elapsed_ms = (time.monotonic() - t0) * 1000.0
                    self.assertLess(fast_elapsed_ms, 500.0, f"fast control requests took {fast_elapsed_ms:.1f}ms")
                    self.assertFalse(frame_events[1].is_set(), "id=1 should still be running")

                    # Release slow worker and close stdin cleanly
                    release.set()
                    out_writer.close()
                    srv_thread.join(timeout=3.0)
                    self.assertTrue(frame_events[1].is_set())
            finally:
                job_store.STATE_DIR = old_s
                try:
                    out_writer.close()
                except Exception:
                    pass
                try:
                    in_file.close()
                except Exception:
                    pass

    def test_notifications_cancelled_kills_inflight_subprocess_group(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = pathlib.Path(td) / "worker.pid"
            sleep_script = (
                "import pathlib, os, time\n"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
                "time.sleep(30)\n"
            )
            cancel_ev = threading.Event()
            err_box: list[BaseException] = []

            def run_child():
                try:
                    runner._run_subprocess_pgkill(
                        [sys.executable, "-u", "-c", sleep_script],
                        cwd=td,
                        env=os.environ.copy(),
                        timeout=30,
                        cancel_event=cancel_ev,
                    )
                except BaseException as exc:
                    err_box.append(exc)

            t = threading.Thread(target=run_child, daemon=True)
            t.start()
            deadline = time.monotonic() + 3.0
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(pid_file.exists(), "child process never started")
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())

            t0 = time.monotonic()
            cancel_ev.set()
            t.join(timeout=3.0)
            elapsed = time.monotonic() - t0
            self.assertFalse(t.is_alive())
            self.assertLess(elapsed, 2.0)
            self.assertEqual(len(err_box), 1)
            self.assertIsInstance(err_box[0], runner.OffloadCancelledError)
            self.assertFalse(job_store.pid_alive(child_pid), f"cancelled child pid {child_pid} still alive")

    def test_concurrent_hard_budget_reservation_prevents_double_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bpath = pathlib.Path(td) / "budget.json"
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            old_benv = os.environ.get("AGENT_OFFLOAD_BUDGET_PATH")
            old_denv = os.environ.get("AGENT_OFFLOAD_DAILY_BUDGET_USD")
            job_store.STATE_DIR = pathlib.Path(td) / "state"
            job_store.LOG_DIR = pathlib.Path(td) / "logs"
            job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
            os.environ["AGENT_OFFLOAD_BUDGET_PATH"] = str(bpath)
            os.environ["AGENT_OFFLOAD_DAILY_BUDGET_USD"] = "0.10"
            try:
                fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
                pi_ok = json.dumps({
                    "type": "turn_end",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "Done."}],
                        "usage": {"input": 100, "output": 20, "cost": {"total": 0.02}},
                        "durationMs": 150,
                        "stopReason": "stop",
                    },
                    "toolResults": [],
                })
                in_worker = threading.Event()
                allow_finish = threading.Event()

                def slow_proc(*args, **kwargs):
                    in_worker.set()
                    allow_finish.wait(timeout=5.0)
                    return subprocess.CompletedProcess(["pi"], 0, pi_ok, "")

                with (
                    mock.patch.object(runner, "resolve_backend", return_value=fake_pi),
                    mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=slow_proc),
                ):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        f1 = pool.submit(runner.run_offload, "task 1", scene="research", cwd=td)
                        self.assertTrue(in_worker.wait(timeout=3.0), "worker 1 did not enter execution")
                        # Worker 1 holds $0.10 reservation on $0.10 cap -> Worker 2 MUST be blocked immediately!
                        with self.assertRaises(runner.OffloadPolicyError) as ctx:
                            runner.run_offload("task 2", scene="research", cwd=td)
                        self.assertIn("[BUDGET_EXCEEDED]", str(ctx.exception))
                        # Release Worker 1 -> reconciles actual $0.02 spend & frees reservation
                        allow_finish.set()
                        r1 = f1.result(timeout=5.0)
                        self.assertTrue(r1.ok)

                    # Now actual spend is $0.02 < $0.10 cap and reservation is cleared -> next call succeeds!
                    r3 = runner.run_offload("task 3", scene="research", cwd=td)
                    self.assertTrue(r3.ok)

                    # Policy error after reservation (e.g. non-resumable backend with session_id) must NOT leak reservation!
                    fake_codex = backends.BackendInfo("codex", True, "/usr/bin/codex", False, False, False, "cheap/codex", "cheap/codex")
                    with mock.patch.object(runner, "resolve_backend", return_value=fake_codex):
                        with self.assertRaises(runner.OffloadPolicyError):
                            runner.run_offload("bad session", scene="research", cwd=td, session_id="s1")

                ledger = budget.load_ledger(bpath)
                self.assertEqual(ledger.get("reservations"), {})
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess
                if old_benv is None:
                    os.environ.pop("AGENT_OFFLOAD_BUDGET_PATH", None)
                else:
                    os.environ["AGENT_OFFLOAD_BUDGET_PATH"] = old_benv
                if old_denv is None:
                    os.environ.pop("AGENT_OFFLOAD_DAILY_BUDGET_USD", None)
                else:
                    os.environ["AGENT_OFFLOAD_DAILY_BUDGET_USD"] = old_denv


if __name__ == "__main__":
    unittest.main()
