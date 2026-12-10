"""Deterministic unit tests for v1.3-3 handoff_from capsules & offload.py doctor."""

from __future__ import annotations

import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit  # noqa: E402
import backends  # noqa: E402
import doctor  # noqa: E402
import handoff  # noqa: E402
import jobs  # noqa: E402
import mcp_server  # noqa: E402
import offload  # noqa: E402


class TestV13HandoffAndDoctor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = pathlib.Path(self._tmp.name)
        self.cfg_path = self.tmp_path / "config.json"
        self.state_dir = self.tmp_path / "state"
        self.repo_a = self.tmp_path / "repo_a"
        self.repo_b = self.tmp_path / "repo_b"
        (self.repo_a / ".git").mkdir(parents=True)
        (self.repo_b / ".git").mkdir(parents=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "AGENT_OFFLOAD_CONFIG": str(self.cfg_path),
                "AGENT_OFFLOAD_STATE_DIR": str(self.state_dir),
            },
            clear=False,
        )
        self._env_patch.start()
        self._state_patch = mock.patch.object(offload, "STATE_DIR", self.state_dir)
        self._state_patch.start()

    def tearDown(self) -> None:
        self._state_patch.stop()
        self._env_patch.stop()
        self._tmp.cleanup()

    def _seed_job(
        self,
        job_id: str,
        *,
        status: str = "completed",
        cwd: str | None = None,
        text: str = "Stage-1 findings: edit foo.py:42",
        partial_text: str | None = None,
        pid: int | None = None,
    ) -> pathlib.Path:
        rec = {
            "job_id": job_id,
            "status": status,
            "pid": pid,
            "pgid": pid,
            "created_at": "2026-12-10T00:00:00Z",
            "updated_at": "2026-12-10T00:00:01Z",
            "started_at": "2026-12-10T00:00:00Z",
            "finished_at": None if status == "working" else "2026-12-10T00:00:01Z",
            "exit_code": 0 if status == "completed" else None,
            "error": None,
            "partial": bool(partial_text),
            "result": (
                {
                    "ok": status == "completed",
                    "scene": "research",
                    "backend": "pi",
                    "model": "cheap-a",
                    "text": text,
                }
                if status in ("completed", "needs_input", "failed")
                else None
            ),
            "partial_text": partial_text,
            "log_path": None,
            "trace_path": "/tmp/trace-1.md",
            "request": {
                "prompt": "research foo",
                "scene": "research",
                "cwd": cwd or str(self.repo_a),
            },
        }
        p = jobs._job_path(job_id)
        jobs._write_job(p, rec)
        return p

    def test_handoff_capsule_injects_stage1_brief_and_records_audit(self) -> None:
        self._seed_job("a1b2c3d4e5f6", cwd=str(self.repo_a), text="Root cause at foo.py:42")
        seen_prompts: list[str] = []

        def fake_impl(prompt: str, **kwargs):
            seen_prompts.append(prompt)
            return offload.OffloadResult(
                ok=True,
                scene="exec",
                access="write",
                backend="pi",
                model="cheap-a",
                thinking="high",
                text="Patched foo.py:42",
                input_tokens=500,
                output_tokens=100,
            )

        with mock.patch.object(offload, "_run_offload_impl", side_effect=fake_impl):
            res = offload.run_offload(
                "Apply the fix",
                scene="exec",
                cwd=str(self.repo_a),
                handoff_from="a1b2c3d4e5f6",
            )

        self.assertTrue(res.ok)
        self.assertEqual(res.handoff_from, "a1b2c3d4e5f6")
        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("<handoff_capsule ", seen_prompts[0])
        self.assertIn("Root cause at foo.py:42", seen_prompts[0])
        self.assertIn("Apply the fix", seen_prompts[0])
        self.assertIn("[HANDOFF_FROM: a1b2c3d4e5f6]", res.format_for_brain())

        audit_path = audit.resolve_audit_path(self.state_dir)
        events = [json.loads(ln) for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(events[-1]["handoff_from"], "a1b2c3d4e5f6")

    def test_handoff_guards_invalid_working_empty_truncation_and_cross_repo(self) -> None:
        # Invalid / path traversal job id
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_handoff_capsule("../evil", target_cwd=str(self.repo_a))

        # Still-working job (use current PID so pid_alive returns True)
        self._seed_job("111111111111", status="working", pid=os.getpid())
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_handoff_capsule("111111111111", target_cwd=str(self.repo_a))

        # Empty output
        self._seed_job("222222222222", status="completed", text="   ")
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_handoff_capsule("222222222222", target_cwd=str(self.repo_a))

        # Cross-repo blocked by default, allowed with explicit flag
        self._seed_job("333333333333", status="completed", cwd=str(self.repo_a), text="Repo A brief")
        with self.assertRaises(handoff.HandoffError):
            handoff.resolve_handoff_capsule("333333333333", target_cwd=str(self.repo_b))
        cap_override = handoff.resolve_handoff_capsule(
            "333333333333", target_cwd=str(self.repo_b), allow_cross_repo=True
        )
        self.assertEqual(cap_override["brief_text"], "Repo A brief")

        # Two worktrees of the same git repo share identity -> allowed without override
        wt_dir = self.tmp_path / "repo_a_wt"
        wt_dir.mkdir()
        git_wt_meta = self.repo_a / ".git" / "worktrees" / "repo_a_wt"
        git_wt_meta.mkdir(parents=True)
        (git_wt_meta / "commondir").write_text("../..\n", encoding="utf-8")
        (wt_dir / ".git").write_text(f"gitdir: {git_wt_meta}\n", encoding="utf-8")
        cap_wt = handoff.resolve_handoff_capsule("333333333333", target_cwd=str(wt_dir))
        self.assertEqual(cap_wt["job_id"], "333333333333")

        # Line-boundary truncation protection
        long_text = "\n".join(f"line {i}: payload" for i in range(200))
        self._seed_job("444444444444", status="completed", cwd=str(self.repo_a), text=long_text)
        cap_trunc = handoff.resolve_handoff_capsule(
            "444444444444", target_cwd=str(self.repo_a), max_chars=300
        )
        self.assertTrue(cap_trunc["truncated"])
        self.assertIn("[capsule truncated]", cap_trunc["brief_text"])
        self.assertLessEqual(len(cap_trunc["brief_text"]), 340)

    def test_mcp_and_start_job_validate_and_forward_handoff_from(self) -> None:
        # Invalid handoff_from fails fast in start_job before spawning worker
        with self.assertRaises(offload.OffloadPolicyError):
            jobs.start_job("Stage 2", cwd=str(self.repo_a), handoff_from="deadbeef1234")

        self._seed_job("abcdef012345", cwd=str(self.repo_a), text="Stage 1 ok")
        with mock.patch.object(jobs, "_spawn_worker", return_value=99999):
            info = jobs.start_job(
                "Stage 2",
                scene="exec",
                cwd=str(self.repo_a),
                handoff_from="abcdef012345",
            )
        rec = jobs._read_job(jobs._job_path(info["job_id"]))
        self.assertEqual(rec["handoff_from"], "abcdef012345")
        self.assertEqual(rec["request"]["handoff_from"], "abcdef012345")

        # MCP offload_run forwards handoff_from
        fake_res = offload.OffloadResult(
            ok=True, scene="exec", access="write", backend="pi", model="cheap-a",
            thinking="high", text="done", handoff_from="abcdef012345",
        )
        with mock.patch.object(mcp_server, "run_offload", return_value=fake_res) as m_run:
            out = mcp_server._handle_tool_call(
                "offload_run",
                {"prompt": "Go", "cwd": str(self.repo_a), "handoff_from": "abcdef012345"},
                progress_token=None,
            )
            self.assertFalse(out["isError"])
            self.assertEqual(m_run.call_args.kwargs["handoff_from"], "abcdef012345")
            self.assertIn("[HANDOFF_FROM: abcdef012345]", out["content"][0]["text"])

    def test_doctor_checks_python_nvm_perms_and_mcp_boot(self) -> None:
        # Python version check
        self.assertEqual(doctor.check_python_version((3, 12, 1))["status"], "PASS")
        self.assertEqual(doctor.check_python_version((3, 9, 18))["status"], "FAIL")

        # PATH & nvm pitfall detection
        fake_home = self.tmp_path / "home"
        (fake_home / ".nvm" / "versions" / "node" / "v22.1.0" / "bin").mkdir(parents=True)
        (fake_home / ".local" / "bin").mkdir(parents=True)
        (fake_home / ".local" / "bin" / "pi").write_text("#!/bin/sh\n", encoding="utf-8")

        warn_res = doctor.check_path_and_nvm(env_path="/usr/bin:/bin", home=fake_home)
        self.assertEqual(warn_res["status"], "WARN")
        self.assertIn(".nvm", warn_res["detail"])
        self.assertIn(".local/bin", warn_res["detail"])

        ok_path = f"{fake_home}/.nvm/versions/node/v22.1.0/bin:{fake_home}/.local/bin:/usr/bin:/bin"
        ok_res = doctor.check_path_and_nvm(env_path=ok_path, home=fake_home)
        self.assertEqual(ok_res["status"], "PASS")

        # Broad permissions warning on config file
        self.cfg_path.write_text("{}", encoding="utf-8")
        if os.name == "posix":
            os.chmod(self.cfg_path, 0o644)
            self.state_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.state_dir, 0o700)
            perm_warn = doctor.check_config_and_state_perms(
                state_dir=self.state_dir, config_path=self.cfg_path
            )
            self.assertEqual(perm_warn["status"], "WARN")
            self.assertIn("chmod 600", perm_warn["fix"] or "")

            os.chmod(self.cfg_path, 0o600)
            perm_ok = doctor.check_config_and_state_perms(
                state_dir=self.state_dir, config_path=self.cfg_path
            )
            self.assertEqual(perm_ok["status"], "PASS")

        # Live MCP stdio boot self-test against real scripts/mcp_server.py
        mcp_chk = doctor.check_mcp_boot_self_test(timeout=5.0)
        self.assertEqual(mcp_chk["status"], "PASS", mcp_chk["detail"])
        self.assertIn("stdio JSON-RPC OK", mcp_chk["detail"])

        # Full run_doctor + formatted report
        rep = doctor.run_doctor(cwd=str(self.repo_a), mcp_self_test=True, timeout=5.0)
        self.assertIn("counts", rep)
        self.assertEqual(len(rep["checks"]), 6)
        rendered = doctor.format_doctor_report(rep)
        self.assertIn("# agent-offload Doctor", rendered)
        self.assertIn("MCP boot self-test", rendered)


if __name__ == "__main__":
    unittest.main()
