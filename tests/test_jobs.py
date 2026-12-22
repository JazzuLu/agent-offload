#!/usr/bin/env python3
"""Unit tests for Issue #35 async job locking, startup race, PID reuse, Pi NDJSON harvest, and progress."""

from __future__ import annotations

import json
import os
import pathlib
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jobs  # noqa: E402
import offload  # noqa: E402
import job_store  # noqa: E402


def _fake_pi_ndjson(text: str) -> str:
    lines = [
        json.dumps({"type": "session", "id": "sess-1"}),
        json.dumps({"type": "turn_start"}),
        json.dumps({
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_delta", "delta": text},
        }),
        json.dumps({
            "type": "message_end",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        }),
    ]
    return "\n".join(lines) + "\n"


class JobsHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self._old_dirs = (job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR)
        job_store.STATE_DIR = self.tmp / "state"
        job_store.LOG_DIR = self.tmp / "logs"
        job_store.SESSION_DIR = self.tmp / "sessions"

    def tearDown(self) -> None:
        job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = self._old_dirs
        self._tmp.cleanup()

    def _seed_job(self, job_id: str, **overrides: object) -> pathlib.Path:
        rec = {
            "job_id": job_id,
            "status": "working",
            "pid": None,
            "pgid": None,
            "proc_start": None,
            "proc_cmdline": None,
            "created_at": jobs._now(),
            "created_epoch": time.time(),
            "updated_at": jobs._now(),
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "error": None,
            "partial": False,
            "result": None,
            "partial_text": None,
            "progress": None,
            "log_path": None,
            "trace_path": None,
            "handoff_from": None,
            "request": {"prompt": "test", "scene": "research", "cwd": str(self.tmp), "backend": "pi"},
        }
        rec.update(overrides)
        path = jobs._job_path(job_id)
        with jobs._job_lock(path):
            jobs._write_job(path, rec)
        return path

    def test_starting_state_grace_window_prevents_false_interrupted(self) -> None:
        jid = "aaaa1111bbbb"
        path = self._seed_job(jid, status="starting", pid=None, created_epoch=time.time())
        view = jobs.job_status(jid)
        self.assertEqual(view["status"], "starting")
        res = jobs.job_result(jid)
        self.assertFalse(res["ready"])
        self.assertEqual(res["status"], "starting")

        # Once startup grace window expires with pid still None, self-heal marks interrupted
        def _age(cur: dict) -> None:
            cur["created_epoch"] = time.time() - (jobs.STARTUP_GRACE_SEC + 5.0)

        jobs._update_job(path, _age)
        healed = jobs.job_status(jid)
        self.assertEqual(healed["status"], "interrupted")

    def test_locked_self_heal_never_downgrades_completed_job(self) -> None:
        jid = "bbbb2222cccc"
        path = self._seed_job(jid, status="working", pid=2**22 + 99)
        stale_snapshot = jobs._read_job(path)

        # Simulate worker completing before _self_heal acquires the lock
        def _finish(cur: dict) -> None:
            cur["status"] = "completed"
            cur["finished_at"] = jobs._now()
            cur["result"] = {"ok": True, "text": "done"}

        jobs._update_job(path, _finish)
        after = jobs._self_heal(stale_snapshot, path)
        self.assertEqual(after["status"], "completed")
        self.assertEqual(jobs._read_job(path)["status"], "completed")

    def test_pid_reuse_prevents_cancel_from_signaling_unrelated_process(self) -> None:
        jid = "cccc3333dddd"
        self._seed_job(
            jid,
            status="working",
            pid=os.getpid(),
            pgid=os.getpgid(os.getpid()) if hasattr(os, "getpgid") else os.getpid(),
            proc_start="Mon Jan  1 00:00:00 2020",
            proc_cmdline=f"python3 offload.py _job-worker {jid}",
        )
        with mock.patch.object(jobs, "_read_proc_identity", return_value=("Fri Dec 11 16:00:00 2026", "vim /etc/hosts")), \
             mock.patch.object(jobs, "_signal_group") as sig_mock:
            view = jobs.cancel_job(jid, grace_sec=0.2)
        sig_mock.assert_not_called()
        self.assertEqual(view["status"], "stopped")

    def test_pi_ndjson_cancel_harvest_extracts_clean_prose_and_caps_size(self) -> None:
        jid = "dddd4444eeee"
        self._seed_job(jid, status="working", pid=os.getpid())
        ndjson_payload = _fake_pi_ndjson("Clean assistant prose from pi worker.")

        def _capture_and_sigterm(**kwargs):
            kwargs["_capture_stream"].append(ndjson_payload)
            signal.raise_signal(signal.SIGTERM)
            raise AssertionError("SIGTERM did not interrupt execute_job")

        with mock.patch("jobs.run_offload", side_effect=_capture_and_sigterm):
            with self.assertRaises(SystemExit) as ctx:
                jobs.execute_job(jid)
        self.assertEqual(ctx.exception.code, 0)
        view = jobs.job_status(jid)
        self.assertEqual(view["status"], "stopped")
        self.assertEqual(view["partial_text"], "Clean assistant prose from pi worker.")
        self.assertNotIn("message_update", view["partial_text"])

        # Raw NDJSON with no assistant text must never dump raw JSON lines
        raw_only_tools = json.dumps({"type": "tool_execution_start", "toolName": "bash"}) + "\n"
        self.assertEqual(jobs.harvest_stream_text(raw_only_tools, backend="pi"), "")

        # Large harvested text is capped cleanly
        huge = _fake_pi_ndjson("A" * (jobs.MAX_PARTIAL_CHARS + 500))
        harvested = jobs.harvest_stream_text(huge, backend="pi")
        self.assertIn("[partial truncated]", harvested)
        self.assertLessEqual(len(harvested), jobs.MAX_PARTIAL_CHARS + 40)

    def test_on_progress_persists_throttled_metadata_for_active_jobs_only(self) -> None:
        jid = "eeee5555ffff"
        self._seed_job(jid, status="working", pid=os.getpid())

        def _run_with_progress(**kwargs):
            cb = kwargs["on_progress"]
            cb({"turns": 1, "tool_calls": 2, "last_tool": "read"})
            # Immediate second call within throttle window is skipped
            cb({"turns": 2, "tool_calls": 5, "last_tool": "bash"})
            mid = jobs._read_job(jobs._job_path(jid))
            self.assertEqual(mid["progress"]["turns"], 1)
            self.assertEqual(mid["progress"]["tools"], 2)
            self.assertEqual(mid["progress"]["last_tool"], "read")
            return offload.OffloadResult(
                ok=True,
                scene="research",
                access="read",
                backend="pi",
                model="test-model",
                thinking="medium",
                text="finished",
                duration_ms=100,
                turns=2,
                tool_calls=5,
            )

        with mock.patch("jobs.run_offload", side_effect=_run_with_progress):
            jobs.execute_job(jid)
        done = jobs.job_status(jid)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["progress"]["last_tool"], "read")

    def test_cancel_during_starting_prevents_worker_resurrection(self) -> None:
        jid = "ffff6666aaaa"
        self._seed_job(jid, status="starting", pid=None, created_epoch=time.time())
        cancelled = jobs.cancel_job(jid, grace_sec=0.1)
        self.assertEqual(cancelled["status"], "stopped")

        # When the detached worker later enters execute_job, it must NOT invoke run_offload
        with mock.patch("jobs.run_offload") as run_mock:
            out = jobs.execute_job(jid)
        run_mock.assert_not_called()
        self.assertEqual(out["status"], "stopped")

    def test_cancel_late_pid_does_not_signal_already_completed_worker(self) -> None:
        jid = "eeee5555bbbb"
        self._seed_job(jid, status="starting", pid=None, created_epoch=time.time())

        orig_update = jobs._update_job

        def _complete_before_mark(p, fn):
            # Simulate worker finishing & writing completed + pid before _mark_stopped acquires lock
            rec = jobs._read_job(p)
            rec["status"] = "completed"
            rec["pid"] = os.getpid()
            rec["pgid"] = os.getpid()
            rec["finished_at"] = "2026-12-14T00:00:00Z"
            jobs._write_job(p, rec)
            return orig_update(p, fn)

        with (
            mock.patch.object(jobs, "_update_job", side_effect=_complete_before_mark),
            mock.patch.object(jobs, "_process_matches_job", return_value=True),
            mock.patch.object(jobs, "_signal_group") as sig_mock,
        ):
            view = jobs.cancel_job(jid, grace_sec=0.1)

        self.assertEqual(view["status"], "completed")
        sig_mock.assert_not_called()

    def test_async_result_emits_ao_receipt_in_text_and_json(self) -> None:
        jid = "abcd1234ef56"
        self._seed_job(jid, status="starting", pid=None, created_epoch=time.time())
        fake_res = offload.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="magpie/group/worker",
            thinking="medium",
            text="Async brief summary",
            duration_ms=4200,
            turns=3,
            tool_calls=4,
            input_tokens=10000,
            output_tokens=500,
            shielded_tokens=9500,
            cost_usd=0.05,
        )
        with mock.patch("jobs.run_offload", return_value=fake_res):
            jobs.execute_job(jid)
        payload = jobs.job_result(jid)
        self.assertTrue(payload["ready"])
        self.assertIn("receipt", payload)
        self.assertTrue(payload["receipt"].startswith("⚡ AO:"))
        self.assertEqual(payload["result"]["receipt"], payload["receipt"])
        rendered = jobs.format_result(payload)
        self.assertIn("Async brief summary", rendered)
        receipt_lines = [ln for ln in rendered.splitlines() if ln.strip().startswith("⚡ AO:")]
        self.assertEqual(len(receipt_lines), 1, rendered)


if __name__ == "__main__":
    unittest.main()
