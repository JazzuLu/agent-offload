#!/usr/bin/env python3
"""Unit tests for #49 workspace snapshot hardening, dirty target checks, parallel-write diff, --worktree & --verify-cmd."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import offload  # noqa: E402
import job_store  # noqa: E402
import runner  # noqa: E402
import snapshot  # noqa: E402


def _init_git_repo(path: pathlib.Path, files: dict[str, str]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(path), check=True)
    for rel, content in files.items():
        fp = path / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(path), check=True)


def _fake_pi_ok(text: str = "Done.") -> str:
    return json.dumps({
        "type": "turn_end",
        "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
            "usage": {"input": 40, "output": 12},
            "durationMs": 120,
            "stopReason": "stop",
        },
        "toolResults": [],
    })


class TestSnapshotHelpers(unittest.TestCase):
    def test_git_invocations_use_no_optional_locks(self) -> None:
        recorded_cmds: list[list[str]] = []
        real_run = subprocess.run

        def spy_run(cmd, *args, **kwargs):
            if isinstance(cmd, list) and cmd and cmd[0] == "git":
                recorded_cmds.append(list(cmd))
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            _init_git_repo(repo, {"a.txt": "hello\n"})
            (repo / "a.txt").write_text("modified\n", encoding="utf-8")
            with mock.patch.object(snapshot.subprocess, "run", side_effect=spy_run):
                snap = snapshot.snapshot_git_state(str(repo))
                summary = snapshot.git_dirty_summary(str(repo))
            self.assertTrue(snap["is_git"])
            self.assertEqual(snap["kind"], "git")
            self.assertIn("a.txt", snap["entries"])
            self.assertIsNotNone(summary)
            self.assertGreaterEqual(len(recorded_cmds), 3)
            for cmd in recorded_cmds:
                self.assertEqual(cmd[1], "--no-optional-locks", f"Missing --no-optional-locks in {cmd}")

    def test_non_git_fs_walk_detects_create_modify_delete_and_skips_excludes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "plain"
            root.mkdir()
            (root / "keep.txt").write_text("v1\n", encoding="utf-8")
            (root / "remove_me.txt").write_text("bye\n", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "ignored.js").write_text("x\n", encoding="utf-8")
            excluded = root / "internal_state"
            excluded.mkdir()
            (excluded / "audit.jsonl").write_text("{}\n", encoding="utf-8")

            before = snapshot.snapshot_workspace(str(root), exclude_paths=[excluded])
            self.assertEqual(before["kind"], "fs_walk")
            self.assertFalse(before["is_git"])

            (root / "keep.txt").write_text("v2\n", encoding="utf-8")
            (root / "remove_me.txt").unlink()
            (root / "added.txt").write_text("new\n", encoding="utf-8")
            (root / "node_modules" / "ignored.js").write_text("mutated_ignored\n", encoding="utf-8")
            (excluded / "audit.jsonl").write_text('{"a":1}\n', encoding="utf-8")

            after = snapshot.snapshot_workspace(str(root), exclude_paths=[excluded])
            diff = snapshot.diff_workspace_snapshots(before, after)
            self.assertEqual(diff, ["added.txt", "keep.txt", "remove_me.txt"])

    def test_check_target_files_dirty_ignores_unrelated_dirty_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            _init_git_repo(repo, {"src/a.py": "1\n", "src/b.py": "2\n", "docs/readme.md": "hi\n"})
            # Dirty only unrelated file docs/readme.md
            (repo / "docs/readme.md").write_text("dirty unrelated\n", encoding="utf-8")
            self.assertEqual(snapshot.check_target_files_dirty(str(repo), ["src/a.py"]), [])

            # Now dirty declared target src/a.py
            (repo / "src/a.py").write_text("dirty target\n", encoding="utf-8")
            self.assertEqual(snapshot.check_target_files_dirty(str(repo), ["src/a.py", "src/b.py"]), ["src/a.py"])
            # Directory target matches nested dirty file
            self.assertEqual(snapshot.check_target_files_dirty(str(repo), ["src/"]), ["src/a.py"])

    def test_snapshot_git_handles_unicode_filename_and_verify_timeout_kills_tree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            _init_git_repo(repo, {"文档.md": "v1\n"})
            (repo / "文档.md").write_text("v2\n", encoding="utf-8")
            snap1 = snapshot.snapshot_git_state(str(repo))
            self.assertIn("文档.md", snap1["entries"])
            self.assertIsNotNone(snap1["hashes"].get("文档.md"))
            (repo / "文档.md").write_text("v3\n", encoding="utf-8")
            snap2 = snapshot.snapshot_git_state(str(repo))
            self.assertEqual(snapshot.diff_workspace_snapshots(snap1, snap2), ["文档.md"])

            # Grandchild sleeping process holding stdout open must be killed on verify timeout without hanging
            cmd = f'{sys.executable} -c "import subprocess, sys, time; subprocess.Popen([sys.executable, \'-c\', \'import time; time.sleep(30)\']); time.sleep(30)"'
            import time as _t
            t0 = _t.monotonic()
            vres = snapshot.run_verify_cmd(cmd, str(repo), timeout=1)
            elapsed = _t.monotonic() - t0
            self.assertFalse(vres["ok"])
            self.assertTrue(vres["timed_out"])
            self.assertLess(elapsed, 6.0, f"verify_cmd hung on grandchild pipe ({elapsed:.1f}s)")


class TestSnapshotOffloadIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.td = pathlib.Path(self._td.name)
        self.old_dirs = (job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR)
        job_store.STATE_DIR = self.td / "state"
        job_store.LOG_DIR = self.td / "logs"
        job_store.SESSION_DIR = self.td / "sessions"
        self.fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")

    def tearDown(self) -> None:
        job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = self.old_dirs
        self._td.cleanup()

    def test_target_file_dirty_warns_only_when_declared_target_is_dirty(self) -> None:
        repo = self.td / "repo"
        _init_git_repo(repo, {"a.py": "1\n", "unrelated.py": "2\n"})
        (repo / "unrelated.py").write_text("wip unrelated\n", encoding="utf-8")

        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["pi"], 0, _fake_pi_ok(), "")):
            r_clean = offload.run_offload("edit a.py", scene="exec", cwd=str(repo), files=["a.py"])
        self.assertTrue(r_clean.ok)
        self.assertFalse(any("[DIRTY_TARGET_FILES]" in w for w in r_clean.warnings))

        (repo / "a.py").write_text("wip a\n", encoding="utf-8")
        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", return_value=subprocess.CompletedProcess(["pi"], 0, _fake_pi_ok(), "")):
            r_dirty = offload.run_offload("edit a.py again", scene="exec", cwd=str(repo), files=["a.py"])
        self.assertTrue(r_dirty.ok)
        self.assertTrue(any("[DIRTY_TARGET_FILES]" in w and "a.py" in w for w in r_dirty.warnings))

    def test_parallel_batch_writes_keep_scoped_diff_guard_active(self) -> None:
        repo = self.td / "repo"
        _init_git_repo(repo, {"a.txt": "a0\n", "b.txt": "b0\n", "rogue.txt": "r0\n"})

        # Case 1: Disjoint writes by A (a.txt) and B (b.txt) both pass without blaming each other
        def good_parallel(cmd, *, cwd, env, timeout, on_stdout_chunk=None):
            joined = " ".join(cmd)
            if "TASK_A" in joined:
                (pathlib.Path(cwd) / "a.txt").write_text("a1\n", encoding="utf-8")
            elif "TASK_B" in joined:
                (pathlib.Path(cwd) / "b.txt").write_text("b1\n", encoding="utf-8")
            return subprocess.CompletedProcess(["pi"], 0, _fake_pi_ok("ok"), "")

        tasks_ok = [
            {"label": "writer-a", "scene": "exec", "prompt": "TASK_A edit a", "files": ["a.txt"]},
            {"label": "writer-b", "scene": "exec", "prompt": "TASK_B edit b", "files": ["b.txt"]},
        ]
        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=good_parallel):
            out_ok = dict(offload.run_batch(tasks_ok, default_cwd=str(repo), max_concurrency=2))
        self.assertTrue(out_ok["writer-a"].ok, out_ok["writer-a"].text)
        self.assertTrue(out_ok["writer-b"].ok, out_ok["writer-b"].text)

        # Case 2: Writer A touches undeclared rogue.txt while Writer B touches b.txt -> CAUGHT!
        def rogue_parallel(cmd, *, cwd, env, timeout, on_stdout_chunk=None):
            joined = " ".join(cmd)
            if "TASK_A_ROGUE" in joined:
                (pathlib.Path(cwd) / "a.txt").write_text("a2\n", encoding="utf-8")
                (pathlib.Path(cwd) / "rogue.txt").write_text("escaped!\n", encoding="utf-8")
            elif "TASK_B_GOOD" in joined:
                (pathlib.Path(cwd) / "b.txt").write_text("b2\n", encoding="utf-8")
            return subprocess.CompletedProcess(["pi"], 0, _fake_pi_ok("ok"), "")

        tasks_rogue = [
            {"label": "writer-a", "scene": "exec", "prompt": "TASK_A_ROGUE", "files": ["a.txt"]},
            {"label": "writer-b", "scene": "exec", "prompt": "TASK_B_GOOD", "files": ["b.txt"]},
        ]
        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=rogue_parallel):
            out_rogue = dict(offload.run_batch(tasks_rogue, default_cwd=str(repo), max_concurrency=2))
        self.assertFalse(out_rogue["writer-a"].ok)
        self.assertEqual(out_rogue["writer-a"].error, "trust_violation")
        self.assertIn("rogue.txt", out_rogue["writer-a"].text)

    def test_worktree_and_verify_cmd_lifecycle(self) -> None:
        repo = self.td / "repo"
        _init_git_repo(repo, {"app.py": "VALUE = 1\n"})

        # Policy gate: --worktree / --verify-cmd rejected on read-only scenes
        with self.assertRaises(offload.OffloadPolicyError):
            offload.run_offload("read", scene="research", cwd=str(repo), worktree=True)
        with self.assertRaises(offload.OffloadPolicyError):
            offload.run_offload("read", scene="research", cwd=str(repo), verify_cmd="true")

        # 1) Worker edits inside isolated worktree and verify_cmd passes -> main tree untouched, worktree kept
        seen_cwds: list[str] = []

        def edit_in_wt(cmd, *, cwd, env, timeout, on_stdout_chunk=None):
            seen_cwds.append(cwd)
            (pathlib.Path(cwd) / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
            return subprocess.CompletedProcess(["pi"], 0, _fake_pi_ok("Updated VALUE=42"), "")

        verify_ok_cmd = f'{sys.executable} -c "import app; assert app.VALUE == 42"'
        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=edit_in_wt):
            res_ok = offload.run_offload(
                "set VALUE=42",
                scene="exec",
                cwd=str(repo),
                files=["app.py"],
                worktree=True,
                verify_cmd=verify_ok_cmd,
            )
        self.assertTrue(res_ok.ok, res_ok.text)
        self.assertIsNotNone(res_ok.worktree_path)
        self.assertNotEqual(pathlib.Path(seen_cwds[0]).resolve(), repo.resolve())
        self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertIn("[VERIFY_OK]", res_ok.text)
        self.assertIn("[WORKTREE:", res_ok.format_for_brain())
        # Clean up preserved worktree after inspection
        snapshot.remove_isolated_worktree({
            "repo_root": str(repo),
            "worktree_root": res_ok.worktree_path,
            "base_tmp": str(pathlib.Path(res_ok.worktree_path).parent),
        })

        # 2) Worker edits inside worktree but verify_cmd fails -> ok=False, error=verify_cmd_failed, main tree untouched
        verify_fail_cmd = f'{sys.executable} -c "import app; assert app.VALUE == 999, \'wrong value\'"'
        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=edit_in_wt):
            res_fail = offload.run_offload(
                "set VALUE=999",
                scene="exec",
                cwd=str(repo),
                files=["app.py"],
                worktree=True,
                verify_cmd=verify_fail_cmd,
            )
        self.assertFalse(res_fail.ok)
        self.assertEqual(res_fail.error, "verify_cmd_failed")
        self.assertIn("[VERIFY_FAILED:", res_fail.text)
        self.assertIn("wrong value", res_fail.text)
        self.assertIsNotNone(res_fail.worktree_path)
        self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        snapshot.remove_isolated_worktree({
            "repo_root": str(repo),
            "worktree_root": res_fail.worktree_path,
            "base_tmp": str(pathlib.Path(res_fail.worktree_path).parent),
        })

        # 3) Worker makes 0 changes in worktree -> temporary worktree is auto-removed
        noop_cwds: list[str] = []

        def noop_worker(cmd, *, cwd, env, timeout, on_stdout_chunk=None):
            noop_cwds.append(cwd)
            return subprocess.CompletedProcess(["pi"], 0, _fake_pi_ok("No edits needed"), "")

        with mock.patch.object(runner, "resolve_backend", return_value=self.fake_pi), \
             mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=noop_worker):
            res_noop = offload.run_offload(
                "check app.py",
                scene="exec",
                cwd=str(repo),
                files=["app.py"],
                worktree=True,
            )
        self.assertTrue(res_noop.ok)
        self.assertIsNone(res_noop.worktree_path)
        self.assertFalse(pathlib.Path(noop_cwds[0]).exists(), "Clean worktree should be auto-removed")
        self.assertTrue(any("[WORKTREE_CLEAN]" in w for w in res_noop.warnings))


if __name__ == "__main__":
    unittest.main()
