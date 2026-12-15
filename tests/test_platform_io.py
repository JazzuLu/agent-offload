#!/usr/bin/env python3
"""Cross-platform unit tests for scripts/platform_io.py & Windows substrate (#26).

Exercises both real OS primitives (POSIX & native Windows) and deterministic
mocked Windows branches so Win32 logic is verified even on POSIX hosts.
"""

from __future__ import annotations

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

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import job_store  # noqa: E402
import jobs  # noqa: E402
import platform_io  # noqa: E402
import runner  # noqa: E402


class FileLockAndReplaceTests(unittest.TestCase):
    def test_file_lock_serializes_threads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            lock_path = root / "counter.lock"
            data_path = root / "counter.txt"
            data_path.write_text("0", encoding="utf-8")
            errors: list[Exception] = []

            def worker() -> None:
                try:
                    for _ in range(15):
                        with platform_io.file_lock(lock_path):
                            val = int(data_path.read_text(encoding="utf-8"))
                            time.sleep(0.001)
                            data_path.write_text(str(val + 1), encoding="utf-8")
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)
            self.assertEqual(errors, [])
            self.assertEqual(int(data_path.read_text(encoding="utf-8")), 60)

    def test_file_lock_cross_process_mutual_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            lock_path = root / "shared.lock"
            ready_path = root / "ready.flag"
            child_code = (
                "import pathlib, sys, time\n"
                f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
                "import platform_io\n"
                f"lp = pathlib.Path({str(lock_path)!r})\n"
                f"rp = pathlib.Path({str(ready_path)!r})\n"
                "with platform_io.file_lock(lp):\n"
                "    rp.write_text('held', encoding='utf-8')\n"
                "    time.sleep(0.45)\n"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", child_code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                deadline = time.monotonic() + 5.0
                while not ready_path.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready_path.exists(), "Child did not acquire lock in time")
                t0 = time.monotonic()
                with platform_io.file_lock(lock_path, timeout_sec=5.0):
                    waited = time.monotonic() - t0
                self.assertGreaterEqual(waited, 0.2, "Parent acquired lock while child still held it")
            finally:
                proc.wait(timeout=5)
                if proc.stderr is not None:
                    proc.stderr.close()

    def test_file_lock_mocked_windows_msvcrt_branch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_path = pathlib.Path(td) / "win.lock"
            calls: list[tuple[str, int, int]] = []
            attempts = {"n": 0}

            class FakeMsvcrt:
                LK_NBLCK = 2
                LK_UNLCK = 0

                def locking(self, fd: int, mode: int, nbytes: int) -> None:
                    pos = os.lseek(fd, 0, os.SEEK_CUR)
                    calls.append(("lock" if mode == self.LK_NBLCK else "unlock", pos, nbytes))
                    if mode == self.LK_NBLCK and attempts["n"] < 2:
                        attempts["n"] += 1
                        raise OSError("locked")

            with (
                mock.patch.object(platform_io, "is_windows", return_value=True),
                mock.patch.object(platform_io, "msvcrt", FakeMsvcrt()),
                mock.patch.object(platform_io.time, "sleep", return_value=None),
            ):
                with platform_io.file_lock(lock_path, timeout_sec=1.0):
                    self.assertGreaterEqual(lock_path.stat().st_size, 1)

            # Every lock and unlock call must seek to byte 0 and lock 1 byte
            self.assertEqual(calls[0], ("lock", 0, 1))
            self.assertEqual(calls[1], ("lock", 0, 1))
            self.assertEqual(calls[2], ("lock", 0, 1))
            self.assertEqual(calls[3], ("unlock", 0, 1))

    def test_file_lock_mocked_windows_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_path = pathlib.Path(td) / "stuck.lock"

            class AlwaysBusyMsvcrt:
                LK_NBLCK = 2
                LK_UNLCK = 0

                def locking(self, fd: int, mode: int, nbytes: int) -> None:
                    raise OSError("busy")

            with (
                mock.patch.object(platform_io, "is_windows", return_value=True),
                mock.patch.object(platform_io, "msvcrt", AlwaysBusyMsvcrt()),
            ):
                with self.assertRaises(TimeoutError):
                    with platform_io.file_lock(lock_path, timeout_sec=0.1):
                        pass
                # fail_open=True yields unlocked instead of raising on lock failure
                ran = False
                with platform_io.file_lock(lock_path, timeout_sec=0.1, fail_open=True):
                    ran = True
                self.assertTrue(ran)

    def test_atomic_replace_retries_transient_permission_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            src = root / "a.tmp"
            dst = root / "a.json"
            src.write_text('{"ok": true}', encoding="utf-8")
            dst.write_text('{"old": true}', encoding="utf-8")

            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(s: object, d: object) -> None:
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("WinError 32 sharing violation")
                real_replace(s, d)  # type: ignore[arg-type]

            with (
                mock.patch.object(platform_io.os, "replace", side_effect=flaky_replace),
                mock.patch.object(platform_io.time, "sleep", return_value=None),
            ):
                platform_io.atomic_replace(src, dst, retries=5, initial_delay=0.001)

            self.assertEqual(calls["n"], 3)
            self.assertEqual(json.loads(dst.read_text(encoding="utf-8")), {"ok": True})

    def test_atomic_replace_raises_immediately_on_non_transient_error(self) -> None:
        calls = {"n": 0}

        def missing_replace(_s: object, _d: object) -> None:
            calls["n"] += 1
            raise FileNotFoundError("no such src")

        with mock.patch.object(platform_io.os, "replace", side_effect=missing_replace):
            with self.assertRaises(FileNotFoundError):
                platform_io.atomic_replace("missing.tmp", "dst.json", retries=5)
        self.assertEqual(calls["n"], 1)


class PipeStreamingTests(unittest.TestCase):
    def test_pipe_stream_pump_incremental_multibyte_utf8(self) -> None:
        # Emit a 3-byte UTF-8 character ("中" = e4 b8 ad) split across flushes
        script = (
            "import sys, time; "
            "out = sys.stdout.buffer; "
            "out.write(b'hello-\\xe4'); out.flush(); time.sleep(0.05); "
            "out.write(b'\\xb8\\xad-world'); out.flush(); "
            "sys.stderr.buffer.write(b'err-\\xe6\\xb5\\x8b'); sys.stderr.buffer.flush()"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        seen: list[str] = []
        harvester = runner._StreamHarvester(proc, use_pg=False, on_stdout_chunk=seen.append)
        proc.wait(timeout=10)
        stdout, stderr = harvester.finalize(drain_timeout=1.0)
        self.assertEqual(stdout, "hello-中-world")
        self.assertEqual(stderr, "err-测")
        self.assertEqual("".join(seen), "hello-中-world")

    def test_stream_harvester_finalize_does_not_hang_on_orphan_pipe(self) -> None:
        # Parent prints a line and spawns a short-lived sleeping child inheriting stdout,
        # then exits immediately; finalize(stop_immediately=True) must return promptly.
        child_script = (
            "import subprocess, sys; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(1.5)']); "
            "sys.stdout.write('parent-done\\n'); sys.stdout.flush()"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", child_script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            **platform_io.subprocess_group_kwargs(),
        )
        harvester = runner._StreamHarvester(
            proc,
            use_pg=not platform_io.is_windows(),
        )
        try:
            proc.wait(timeout=5)
            t0 = time.monotonic()
            out, _ = harvester.finalize(drain_timeout=0.25, stop_immediately=True)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.2, "finalize() hung waiting on orphan pipe")
            self.assertIn("parent-done", out)
        finally:
            harvester.terminate(grace=0.2)


class ProcessLifecycleTests(unittest.TestCase):
    def test_pid_alive_invalid_inputs(self) -> None:
        self.assertFalse(platform_io.pid_alive(None))
        self.assertFalse(platform_io.pid_alive(0))
        self.assertFalse(platform_io.pid_alive(-42))
        self.assertFalse(platform_io.pid_alive(True))  # type: ignore[arg-type]
        self.assertFalse(platform_io.pid_alive(False))  # type: ignore[arg-type]

    def test_real_process_liveness_identity_and_termination(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **platform_io.subprocess_group_kwargs(),
        )
        try:
            self.assertTrue(platform_io.pid_alive(proc.pid))
            proc_start, _ = platform_io.read_proc_identity(proc.pid)
            self.assertIsNotNone(proc_start)
            platform_io.terminate_process_tree(
                proc.pid,
                pgid=proc.pid if not platform_io.is_windows() else None,
                proc=proc,
                grace=0.3,
            )
            proc.wait(timeout=5)
            self.assertFalse(platform_io.pid_alive(proc.pid))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_windows_pid_alive_uses_win32_api_never_os_kill(self) -> None:
        class FakeKernel32:
            def __init__(self, handle: int, exit_code: int) -> None:
                self._handle = handle
                self._exit_code = exit_code
                self.closed: list[int] = []

            def OpenProcess(self, access: int, inherit: int, pid: int) -> int:
                return self._handle

            def GetExitCodeProcess(self, handle: int, out_ptr: object) -> int:
                # Write into ctypes.byref(c_uint32)
                out_ptr._obj.value = self._exit_code  # type: ignore[attr-defined]
                return 1

            def CloseHandle(self, handle: int) -> int:
                self.closed.append(handle)
                return 1

        with (
            mock.patch.object(platform_io, "is_windows", return_value=True),
            mock.patch.object(platform_io.os, "kill", side_effect=AssertionError("os.kill must NEVER be called on Windows")),
        ):
            k_alive = FakeKernel32(handle=1234, exit_code=259)
            with mock.patch.object(platform_io, "_win_kernel32", return_value=k_alive):
                self.assertTrue(platform_io.pid_alive(99999))
            self.assertEqual(k_alive.closed, [1234])

            k_dead = FakeKernel32(handle=5678, exit_code=0)
            with mock.patch.object(platform_io, "_win_kernel32", return_value=k_dead):
                self.assertFalse(platform_io.pid_alive(99999))
            self.assertEqual(k_dead.closed, [5678])

            k_denied = FakeKernel32(handle=0, exit_code=0)
            with (
                mock.patch.object(platform_io, "_win_kernel32", return_value=k_denied),
                mock.patch.object(platform_io.ctypes, "get_last_error", return_value=5, create=True),
            ):
                self.assertTrue(platform_io.pid_alive(99999))

    def test_windows_terminate_process_tree_uses_taskkill_never_sigkill(self) -> None:
        recorded: list[tuple[int, bool]] = []

        def fake_taskkill(pid: int, *, force: bool) -> bool:
            recorded.append((pid, force))
            return True

        with (
            mock.patch.object(platform_io, "is_windows", return_value=True),
            mock.patch.object(platform_io, "_taskkill_windows", side_effect=fake_taskkill),
            mock.patch.object(platform_io, "pid_alive", return_value=False),
            mock.patch.object(platform_io.os, "kill", side_effect=AssertionError("os.kill must not run")),
        ):
            platform_io.terminate_process_tree(4242, pgid=4242, force_only=True)
            # Even with proc provided and force_only=False, taskkill /T /F must run
            # before proc.terminate/kill so grandchildren are never orphaned.
            fake_proc = mock.Mock()
            fake_proc.poll.side_effect = [None, 1]
            fake_proc.wait.return_value = 1
            platform_io.terminate_process_tree(5353, pgid=5353, proc=fake_proc, grace=0.5)

        self.assertEqual(recorded, [(4242, True), (5353, True)])
        fake_proc.terminate.assert_not_called()

    def test_detached_worker_and_job_self_heal_cross_platform(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = pathlib.Path(td)
            jid = "a1b2c3d4e5f6"
            pid = platform_io.spawn_detached_worker(
                [sys.executable, "-c", "import time; time.sleep(20)", jid],
                cwd=td,
                env=os.environ.copy(),
            )
            try:
                self.assertGreater(pid, 0)
                self.assertTrue(platform_io.pid_alive(pid))

                with mock.patch.object(job_store, "STATE_DIR", st):
                    jpath = job_store.job_path(jid)
                    pstart, pcmd = job_store.read_proc_identity(pid)
                    job_store.write_job(
                        jpath,
                        {
                            "job_id": jid,
                            "status": "working",
                            "pid": pid,
                            "pgid": pid,
                            "proc_start": pstart,
                            "proc_cmdline": pcmd,
                            "created_at": job_store.now_iso(),
                            "created_epoch": time.time(),
                            "request": {"scene": "research"},
                        },
                    )
                    # Cancel must terminate the detached worker and mark stopped
                    view = jobs.cancel_job(jid, grace_sec=0.3)
                    self.assertEqual(view["status"], "stopped")
                    deadline = time.monotonic() + 5.0
                    while platform_io.pid_alive(pid) and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertFalse(platform_io.pid_alive(pid))

                    # Dead PID self-heal check
                    jid2 = "f6e5d4c3b2a1"
                    jpath2 = job_store.job_path(jid2)
                    job_store.write_job(
                        jpath2,
                        {
                            "job_id": jid2,
                            "status": "working",
                            "pid": pid,
                            "pgid": pid,
                            "proc_start": pstart,
                            "created_at": job_store.now_iso(),
                            "created_epoch": time.time() - 60,
                            "request": {"scene": "research"},
                        },
                    )
                    healed = job_store.self_heal(job_store.read_job(jpath2), jpath2)
                    self.assertEqual(healed["status"], "interrupted")
            finally:
                if platform_io.pid_alive(pid):
                    platform_io.terminate_process_tree(pid, pgid=pid, force_only=True)


class PromptSpillAndQuotingTests(unittest.TestCase):
    def test_prepare_cli_prompt_batch_metachar_and_length_spill(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spill_dir = pathlib.Path(td)
            # .cmd wrapper with batch metacharacters must spill
            sp = platform_io.prepare_cli_prompt(
                "line1\nfoo & bar | baz %PATH%",
                binary=r"C:\Users\dev\AppData\Roaming\npm\pi.cmd",
                spill_dir=spill_dir,
            )
            try:
                self.assertTrue(sp.spilled)
                self.assertEqual(sp.reason, "batch_metachar")
                self.assertIsNotNone(sp.spill_path)
                assert sp.spill_path is not None
                self.assertTrue(sp.spill_path.is_file())
                self.assertEqual(sp.spill_path.read_text(encoding="utf-8"), "line1\nfoo & bar | baz %PATH%")
                self.assertNotIn("\n", sp.argv_prompt)
                self.assertNotIn("&", sp.argv_prompt)
            finally:
                sp.cleanup()
                if sp.spill_path is not None:
                    self.assertFalse(sp.spill_path.exists())

            # .bat wrapper > 6000 chars without metachars must spill
            sp_len = platform_io.prepare_cli_prompt(
                "x" * 6005,
                binary="codex.bat",
                spill_dir=spill_dir,
            )
            try:
                self.assertTrue(sp_len.spilled)
                self.assertTrue((sp_len.reason or "").startswith("batch_length>"))
            finally:
                sp_len.cleanup()

    def test_prepare_cli_prompt_windows_exe_and_posix_thresholds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spill_dir = pathlib.Path(td)
            with mock.patch.object(platform_io, "is_windows", return_value=True):
                small = platform_io.prepare_cli_prompt("short prompt", binary="pi.exe", spill_dir=spill_dir)
                self.assertFalse(small.spilled)
                big = platform_io.prepare_cli_prompt("y" * 24005, binary="pi.exe", spill_dir=spill_dir)
                try:
                    self.assertTrue(big.spilled)
                    self.assertTrue((big.reason or "").startswith("windows_length>"))
                finally:
                    big.cleanup()

            with mock.patch.object(platform_io, "is_windows", return_value=False):
                normal = platform_io.prepare_cli_prompt("line1\n& | % ^", binary="/usr/local/bin/pi", spill_dir=spill_dir)
                self.assertFalse(normal.spilled)
                self.assertEqual(normal.argv_prompt, "line1\n& | % ^")
                huge = platform_io.prepare_cli_prompt("z" * 120, binary="/usr/local/bin/pi", spill_dir=spill_dir, max_len=100)
                try:
                    self.assertTrue(huge.spilled)
                finally:
                    huge.cleanup()

    def test_runner_prepare_cli_prompt_pi_cmd_attaches_at_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            spill_dir = pathlib.Path(td)
            binfo = backends.BackendInfo(
                name="pi",
                available=True,
                binary=r"C:\npm\pi.cmd",
                supports_runtime_guard=True,
                supports_resume=True,
                supports_json_telemetry=True,
                default_worker_model="m",
                default_fast_model="m",
            )
            sys_p, final_p, at_files, sp = runner._prepare_cli_prompt(
                binfo,
                sys_prompt="Rule 1\nRule 2 & 3",
                final_prompt="Inspect foo | bar",
                at_files=["@README.md"],
                spill_dir=spill_dir,
            )
            try:
                self.assertTrue(sp.spilled)
                self.assertIsNotNone(sp.spill_path)
                self.assertNotIn("\n", sys_p)
                self.assertNotIn("\n", final_p)
                self.assertIn(f"@{sp.spill_path}", at_files)
                self.assertIn("@README.md", at_files)
            finally:
                sp.cleanup()

    def test_windows_snippets_and_custom_split_preserve_backslashes(self) -> None:
        plugin_dir = pathlib.Path(ROOT)
        with mock.patch.object(platform_io, "is_windows", return_value=True):
            snips = backends.generate_mcp_snippets(plugin_dir)
            ag = json.loads(snips["antigravity"])
            self.assertEqual(ag["mcpServers"]["agent-offload"]["command"], sys.executable)
            self.assertIn(json.dumps(sys.executable), snips["codex"])
            self.assertIn("mcp_server.py", snips["claude_code"])
            hook = json.loads(snips["claude_code_hook"])
            cmd = hook["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
            self.assertIn("pre_tool_guard.py", cmd)

            # Quote path with spaces using Windows list2cmdline and round-trip via split_cli_command
            orig_argv = [r"C:\Program Files\Python312\python.exe", r"C:\My Plugins\script.py", "--flag"]
            quoted = platform_io.format_cli_command(orig_argv)
            self.assertIn('"C:\\Program Files\\Python312\\python.exe"', quoted)
            self.assertIn('"C:\\My Plugins\\script.py"', quoted)
            self.assertEqual(platform_io.split_cli_command(quoted), orig_argv)

            # Custom backend preserves backslashes on Windows
            parts = platform_io.split_cli_command(r'C:\Tools\my-cli.exe --model {model}')
            self.assertEqual(parts[0], r"C:\Tools\my-cli.exe")

        with mock.patch.object(platform_io, "is_windows", return_value=False):
            snips_posix = backends.generate_mcp_snippets(plugin_dir)
            ag_posix = json.loads(snips_posix["antigravity"])
            self.assertEqual(ag_posix["mcpServers"]["agent-offload"]["command"], "python3")

    def test_windows_appdata_npm_discovery_and_doctor_hints(self) -> None:
        import doctor

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            appdata = root / "AppData" / "Roaming"
            npm_dir = appdata / "npm"
            npm_dir.mkdir(parents=True)
            pi_cmd = npm_dir / "pi.cmd"
            pi_cmd.write_text("@echo off\r\n", encoding="utf-8")
            os.chmod(pi_cmd, 0o755)

            nvm_home = root / "nvm"
            (nvm_home / "v22.0.0").mkdir(parents=True)
            win_sys = root / "System32"
            win_sys.mkdir()

            with (
                mock.patch.object(platform_io, "is_windows", return_value=True),
                mock.patch.dict(
                    os.environ,
                    {
                        "APPDATA": str(appdata),
                        "NVM_HOME": str(nvm_home),
                        "NVM_SYMLINK": str(root / "nodejs"),
                    },
                    clear=False,
                ),
            ):
                # backends._windows_npm_fallback + _which_with_fallbacks finds pi.cmd even when PATH is empty
                with mock.patch.object(backends.shutil, "which", return_value=None):
                    found = backends._which_with_fallbacks("pi", backends._windows_npm_fallback("pi"))
                self.assertIsNotNone(found)
                self.assertEqual(pathlib.Path(found).resolve(), pi_cmd.resolve())

                # doctor: empty PATH -> FAIL with Windows `;` hint
                empty_chk = doctor.check_path_and_nvm(env_path="")
                self.assertEqual(empty_chk["status"], "FAIL")
                self.assertIn("%APPDATA%\\npm", empty_chk["fix"])

                # doctor: missing %APPDATA%\npm and missing node for nvm-windows -> WARN
                with mock.patch.object(doctor.shutil, "which", return_value=None):
                    warn_chk = doctor.check_path_and_nvm(env_path=str(win_sys))
                self.assertEqual(warn_chk["status"], "WARN")
                self.assertIn("%APPDATA%\\npm", warn_chk["detail"])
                self.assertIn("nvm-windows", warn_chk["detail"])

                # doctor: healthy Windows PATH with npm_dir + node found -> PASS
                with mock.patch.object(doctor.shutil, "which", return_value=str(root / "nodejs" / "node.exe")):
                    ok_chk = doctor.check_path_and_nvm(env_path=f"{win_sys};{npm_dir}")
                self.assertEqual(ok_chk["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
