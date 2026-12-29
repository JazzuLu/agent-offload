"""Unit tests for Issue #128: Seamless background auto-upgrade & one-time post-upgrade notice."""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import auto_upgrade  # noqa: E402
import doctor  # noqa: E402
import mcp_server  # noqa: E402
import platform_io  # noqa: E402
import ui  # noqa: E402
import update_check  # noqa: E402

OFFLOAD_SCRIPT = ROOT / "scripts" / "offload.py"


def _make_release_tarball(version: str, *, extra_entries: list[tuple[str, bytes]] | None = None) -> bytes:
    """Build a valid in-memory ``agent-offload-v<ver>.tar.gz`` release archive."""
    buf = io.BytesIO()
    prefix = f"agent-offload-v{version}"
    files: list[tuple[str, bytes]] = [
        (f"{prefix}/plugin.json", json.dumps({"name": "agent-offload", "version": version}).encode("utf-8")),
        (f"{prefix}/scripts/offload.py", f'"""offload v{version}"""\nVERSION = "{version}"\n'.encode("utf-8")),
        (f"{prefix}/scripts/update_check.py", f'"""update_check v{version}"""\n'.encode("utf-8")),
        (f"{prefix}/scripts/platform_io.py", f'"""platform_io v{version}"""\n'.encode("utf-8")),
    ]
    if extra_entries:
        files.extend(extra_entries)
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _seed_install_dir(root: pathlib.Path, version: str) -> None:
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "plugin.json").write_text(json.dumps({"name": "agent-offload", "version": version}), encoding="utf-8")
    (root / "scripts" / "offload.py").write_text(f'VERSION = "{version}"\n', encoding="utf-8")
    (root / "scripts" / "update_check.py").write_text("# uc\n", encoding="utf-8")
    (root / "scripts" / "platform_io.py").write_text("# pio\n", encoding="utf-8")


def _run_git(cwd: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "AO Test")
    env.setdefault("GIT_AUTHOR_EMAIL", "test@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "AO Test")
    env.setdefault("GIT_COMMITTER_EMAIL", "test@example.com")
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
        timeout=20,
    )


class AutoUpgradeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.state_dir = self.tmp / "state"
        self.state_dir.mkdir()
        self.cfg_path = self.tmp / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_try_file_lock_nonblocking_same_thread_and_cross_process(self) -> None:
        lock_path = self.state_dir / "test.lock"
        # 1) Same-thread re-entry must fail non-blocking (non-reentrant Lock)
        with platform_io.try_file_lock(lock_path) as acq1:
            self.assertTrue(acq1)
            with platform_io.try_file_lock(lock_path) as acq2:
                self.assertFalse(acq2)

            # 2) Other thread must also get False immediately
            other_result: list[bool] = []

            def _probe() -> None:
                with platform_io.try_file_lock(lock_path) as acq:
                    other_result.append(acq)

            t = threading.Thread(target=_probe)
            t.start()
            t.join(timeout=5)
            self.assertEqual(other_result, [False])

        # 3) Cross-process contention returns False immediately while child holds lock
        ready_flag = self.tmp / "held.flag"
        child_code = (
            "import pathlib, sys, time\n"
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
            "import platform_io\n"
            f"with platform_io.try_file_lock(pathlib.Path({str(lock_path)!r})) as ok:\n"
            "    assert ok\n"
            f"    pathlib.Path({str(ready_flag)!r}).write_text('1', encoding='utf-8')\n"
            "    time.sleep(0.5)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 5.0
            while not ready_flag.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(ready_flag.exists(), "Child failed to acquire try_file_lock")
            t0 = time.monotonic()
            with platform_io.try_file_lock(lock_path) as parent_acq:
                elapsed = time.monotonic() - t0
                self.assertFalse(parent_acq)
                self.assertLess(elapsed, 0.35)
        finally:
            proc.wait(timeout=5)

        # 4) Once child exits, lock is immediately acquirable again
        with platform_io.try_file_lock(lock_path) as acq_after:
            self.assertTrue(acq_after)

    def test_mode_resolution_env_overrides_and_backward_compat(self) -> None:
        self.assertEqual(update_check.resolve_update_mode(config={}, env={}), "notify")
        self.assertEqual(update_check.resolve_update_mode(config={"update_check": {"enabled": False}}, env={}), "off")
        self.assertEqual(update_check.resolve_update_mode(config={"update_check": {"mode": "off"}}, env={}), "off")
        self.assertEqual(update_check.resolve_update_mode(config={"update_check": {"mode": "auto"}}, env={}), "auto")

        # Env overrides
        self.assertEqual(
            update_check.resolve_update_mode(config={}, env={"AGENT_OFFLOAD_AUTO_UPDATE": "1"}),
            "auto",
        )
        self.assertEqual(
            update_check.resolve_update_mode(
                config={"update_check": {"mode": "auto"}},
                env={"AGENT_OFFLOAD_AUTO_UPDATE": "0"},
            ),
            "notify",
        )
        # Explicit disable always wins over AGENT_OFFLOAD_AUTO_UPDATE=1
        self.assertEqual(
            update_check.resolve_update_mode(
                config={"update_check": {"enabled": False}},
                env={"AGENT_OFFLOAD_AUTO_UPDATE": "1"},
            ),
            "off",
        )
        self.assertEqual(
            update_check.resolve_update_mode(
                config={"update_check": {"mode": "auto"}},
                env={"AGENT_OFFLOAD_NO_UPDATE_CHECK": "1", "AGENT_OFFLOAD_AUTO_UPDATE": "1"},
            ),
            "off",
        )
        # CI / DO_NOT_TRACK / PYTEST_CURRENT_TEST block auto-upgrade
        for var in ("CI", "GITHUB_ACTIONS", "DO_NOT_TRACK", "PYTEST_CURRENT_TEST"):
            self.assertFalse(
                update_check.is_auto_upgrade_enabled(
                    config={"update_check": {"mode": "auto"}},
                    env={var: "1"},
                )
            )

        # update_config_prefs syncs mode <-> enabled and rejects conflicts
        update_check.update_config_prefs(mode="auto", config_path=self.cfg_path)
        cfg = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["update_check"]["mode"], "auto")
        self.assertTrue(cfg["update_check"]["enabled"])

        update_check.update_config_prefs(enabled=False, config_path=self.cfg_path)
        cfg = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["update_check"]["mode"], "off")
        self.assertFalse(cfg["update_check"]["enabled"])

        update_check.update_config_prefs(enabled=True, config_path=self.cfg_path)
        cfg = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["update_check"]["mode"], "notify")
        self.assertTrue(cfg["update_check"]["enabled"])

        with self.assertRaises(ValueError):
            update_check.update_config_prefs(mode="invalid", config_path=self.cfg_path)
        with self.assertRaises(ValueError):
            update_check.update_config_prefs(mode="off", enabled=True, config_path=self.cfg_path)

    def test_sha256sums_parser_ssrf_and_tarball_defenses(self) -> None:
        good_hash = "a" * 64
        other_hash = "b" * 64
        sums = (
            f"{good_hash}  agent-offload-v2.3.0.tar.gz\n"
            f"{other_hash}  agent-offload-v2.3.0.mcpb\n"
        )
        self.assertEqual(auto_upgrade.parse_sha256sums(sums, "agent-offload-v2.3.0.tar.gz"), good_hash)
        # Binary '*' prefix and './' prefix supported
        self.assertEqual(
            auto_upgrade.parse_sha256sums(f"{good_hash} *./agent-offload-v2.3.0.tar.gz\n", "agent-offload-v2.3.0.tar.gz"),
            good_hash,
        )
        with self.assertRaises(auto_upgrade.AutoUpgradeError):
            auto_upgrade.parse_sha256sums(sums, "agent-offload-v9.9.9.tar.gz")
        with self.assertRaises(auto_upgrade.AutoUpgradeError):
            auto_upgrade.parse_sha256sums(
                f"{good_hash}  agent-offload-v2.3.0.tar.gz\n{other_hash}  agent-offload-v2.3.0.tar.gz\n",
                "agent-offload-v2.3.0.tar.gz",
            )

        # SSRF / URL validation
        for bad_url in (
            "http://github.com/JazzuLu/agent-offload/releases/download/v2.3.0/SHA256SUMS.txt",
            "https://localhost/SHA256SUMS.txt",
            "https://127.0.0.1/SHA256SUMS.txt",
            "https://198.18.0.1/SHA256SUMS.txt",
            "https://evil.nip.io/SHA256SUMS.txt",
            "https://user:pass@github.com/SHA256SUMS.txt",
            "https://evil.example.com/SHA256SUMS.txt",
        ):
            with self.assertRaises(auto_upgrade.AutoUpgradeError, msg=f"should reject {bad_url}"):
                auto_upgrade._validate_download_url(bad_url)

        # Fake-IP TUN (198.18.0.0/15) allowed ONLY after DNS resolution, not as literal IP
        with mock.patch.object(
            auto_upgrade.socket,
            "getaddrinfo",
            return_value=[(2, 1, 6, "", ("198.18.0.42", 443))],
        ):
            auto_upgrade._validate_download_url(
                "https://github.com/JazzuLu/agent-offload/releases/download/v2.3.0/SHA256SUMS.txt"
            )

        # Tarball SHA-256 mismatch rejected
        tar_bytes = _make_release_tarball("2.3.0")
        with self.assertRaises(auto_upgrade.AutoUpgradeError) as ctx:
            auto_upgrade.extract_verified_release_tarball(
                tar_bytes, self.tmp / "out1", expected_sha256="0" * 64
            )
        self.assertEqual(ctx.exception.reason, "sha256_mismatch")

        # Tarball symlink entry rejected
        sym_buf = io.BytesIO()
        with tarfile.open(fileobj=sym_buf, mode="w:gz") as tf:
            ti = tarfile.TarInfo(name="agent-offload-v2.3.0/evil_link")
            ti.type = tarfile.SYMTYPE
            ti.linkname = "/etc/passwd"
            tf.addfile(ti)
        sym_bytes = sym_buf.getvalue()
        with self.assertRaises(auto_upgrade.AutoUpgradeError) as ctx2:
            auto_upgrade.extract_verified_release_tarball(
                sym_bytes,
                self.tmp / "out2",
                expected_sha256=hashlib.sha256(sym_bytes).hexdigest(),
            )
        self.assertEqual(ctx2.exception.reason, "archive_unsafe_link")

        # Tarball path traversal rejected
        trav_bytes = _make_release_tarball("2.3.0", extra_entries=[("agent-offload-v2.3.0/../escape.txt", b"x")])
        with self.assertRaises(auto_upgrade.AutoUpgradeError) as ctx3:
            auto_upgrade.extract_verified_release_tarball(
                trav_bytes,
                self.tmp / "out3",
                expected_sha256=hashlib.sha256(trav_bytes).hexdigest(),
            )
        self.assertEqual(ctx3.exception.reason, "archive_unsafe_path")

        # Tarball file/directory prefix collision rejected
        coll_bytes = _make_release_tarball(
            "2.3.0",
            extra_entries=[
                ("agent-offload-v2.3.0/dup", b"file"),
                ("agent-offload-v2.3.0/dup/child.txt", b"child"),
            ],
        )
        with self.assertRaises(auto_upgrade.AutoUpgradeError) as ctx4:
            auto_upgrade.extract_verified_release_tarball(
                coll_bytes,
                self.tmp / "out4",
                expected_sha256=hashlib.sha256(coll_bytes).hexdigest(),
            )
        self.assertEqual(ctx4.exception.reason, "archive_path_collision")

    def test_tarball_atomic_directory_swap_and_rollback(self) -> None:
        tar_bytes = _make_release_tarball("2.3.0")
        tar_sha = hashlib.sha256(tar_bytes).hexdigest()
        sums_bytes = (
            f"{tar_sha}  agent-offload-v2.3.0.tar.gz\n"
            f"{'c' * 64}  agent-offload-v2.3.0.mcpb\n"
        ).encode("utf-8")

        assets = {
            "/v2.3.0/SHA256SUMS.txt": sums_bytes,
            "/v2.3.0/agent-offload-v2.3.0.tar.gz": tar_bytes,
        }

        class _AssetHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:
                body = assets.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _AssetHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base_url = f"http://127.0.0.1:{port}"
            now = 1_767_000_000.0

            # 1) Happy path: atomic swap upgrades 2.2.1 -> 2.3.0
            inst_dir = self.tmp / "standalone_install"
            _seed_install_dir(inst_dir, "2.2.1")
            res = auto_upgrade.run_auto_upgrade(
                launch_root=inst_dir,
                state_dir=self.state_dir,
                target_version="2.3.0",
                config={"update_check": {"mode": "auto"}},
                env={},
                now=now,
                download_base_url=base_url,
                allow_insecure_url=True,
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["status"], "upgraded")
            self.assertEqual(res["install_mode"], "tarball")
            self.assertEqual(update_check.read_disk_plugin_version(inst_dir), "2.3.0")
            self.assertIn('VERSION = "2.3.0"', (inst_dir / "scripts" / "offload.py").read_text(encoding="utf-8"))
            st_file = update_check.load_upgrade_state(self.state_dir)
            self.assertIsNotNone(st_file)
            assert st_file is not None
            self.assertEqual(st_file["pending_notice"]["from_version"], "2.2.1")
            self.assertEqual(st_file["pending_notice"]["to_version"], "2.3.0")
            self.assertFalse(st_file["pending_notice"]["notified"])

            # 2) Rollback path: simulated post-swap verification error restores 2.2.1 intact
            inst_rb = self.tmp / "rollback_install"
            _seed_install_dir(inst_rb, "2.2.1")
            state_rb = self.tmp / "state_rb"
            state_rb.mkdir()
            orig_verify = auto_upgrade.verify_staged_installation
            call_count = {"n": 0}

            def _fail_second_verify(path: pathlib.Path, expected: str) -> None:
                call_count["n"] += 1
                if call_count["n"] == 2:
                    raise auto_upgrade.AutoUpgradeError("stage_version_mismatch", "simulated post-swap failure")
                orig_verify(path, expected)

            with mock.patch.object(auto_upgrade, "verify_staged_installation", side_effect=_fail_second_verify):
                res_rb = auto_upgrade.run_auto_upgrade(
                    launch_root=inst_rb,
                    state_dir=state_rb,
                    target_version="2.3.0",
                    config={"update_check": {"mode": "auto"}},
                    env={},
                    now=now,
                    download_base_url=base_url,
                    allow_insecure_url=True,
                )
            self.assertFalse(res_rb["ok"])
            self.assertEqual(res_rb["status"], "failed")
            self.assertEqual(res_rb["reason"], "stage_version_mismatch")
            # Original 2.2.1 install MUST be restored cleanly
            self.assertEqual(update_check.read_disk_plugin_version(inst_rb), "2.2.1")
            self.assertIn('VERSION = "2.2.1"', (inst_rb / "scripts" / "offload.py").read_text(encoding="utf-8"))
            # Backoff cooldown persisted
            rb_state = update_check.load_upgrade_state(state_rb)
            self.assertIsNotNone(rb_state)
            assert rb_state is not None
            self.assertGreater(rb_state["next_retry_after"], now)
            self.assertEqual(rb_state["consecutive_failures"], 1)

            # 3) Symlink install atomic swap + rollback (skipped on platforms without symlink permission)
            rel_221 = self.tmp / "agent-offload-v2.2.1"
            _seed_install_dir(rel_221, "2.2.1")
            live_link = self.tmp / "live_symlink"
            try:
                live_link.symlink_to(rel_221, target_is_directory=True)
            except OSError:
                return
            state_sym = self.tmp / "state_sym"
            state_sym.mkdir()
            res_sym = auto_upgrade.run_auto_upgrade(
                launch_root=live_link,
                state_dir=state_sym,
                target_version="2.3.0",
                config={"update_check": {"mode": "auto"}},
                env={},
                now=now,
                download_base_url=base_url,
                allow_insecure_url=True,
            )
            self.assertTrue(res_sym["ok"], res_sym)
            self.assertEqual(res_sym["install_mode"], "symlink")
            self.assertTrue(live_link.is_symlink())
            self.assertEqual(update_check.read_disk_plugin_version(live_link), "2.3.0")
        finally:
            server.shutdown()
            server.server_close()

    def test_git_checkout_clean_ff_only_and_safety_skips(self) -> None:
        origin_bare = self.tmp / "origin.git"
        origin_bare.mkdir()
        _run_git(origin_bare, "init", "--bare", "-b", "main")

        seed = self.tmp / "seed"
        seed.mkdir()
        _run_git(seed, "init", "-b", "main")
        _seed_install_dir(seed, "2.2.1")
        _run_git(seed, "add", ".")
        _run_git(seed, "commit", "-m", "v2.2.1")
        _run_git(seed, "remote", "add", "origin", str(origin_bare))
        _run_git(seed, "push", "-u", "origin", "main")

        # Clone into user checkout at v2.2.1
        checkout = self.tmp / "user_checkout"
        subprocess.run(
            ["git", "clone", str(origin_bare), str(checkout)],
            capture_output=True, text=True, check=True, timeout=20,
        )

        # Advance origin/main to v2.3.0
        _seed_install_dir(seed, "2.3.0")
        _run_git(seed, "add", ".")
        _run_git(seed, "commit", "-m", "v2.3.0")
        _run_git(seed, "push", "origin", "main")

        now = 1_767_000_000.0
        cfg = {"update_check": {"mode": "auto"}}

        # 1) Dirty tracked file -> skips cleanly
        (checkout / "scripts" / "offload.py").write_text('VERSION = "dirty"\n', encoding="utf-8")
        res_dirty = auto_upgrade.run_auto_upgrade(
            launch_root=checkout, state_dir=self.state_dir, target_version="2.3.0", config=cfg, env={}, force=True, now=now
        )
        self.assertEqual(res_dirty["status"], "skipped")
        self.assertEqual(res_dirty["reason"], "dirty_git_tree")
        _run_git(checkout, "checkout", "--", "scripts/offload.py")

        # 2) Untracked file -> skips cleanly
        untracked = checkout / "scratch.tmp"
        untracked.write_text("hi", encoding="utf-8")
        res_untracked = auto_upgrade.run_auto_upgrade(
            launch_root=checkout, state_dir=self.state_dir, target_version="2.3.0", config=cfg, env={}, force=True, now=now
        )
        self.assertEqual(res_untracked["status"], "skipped")
        self.assertEqual(res_untracked["reason"], "dirty_git_tree")
        untracked.unlink()

        # 3) Feature branch -> skips cleanly
        _run_git(checkout, "checkout", "-b", "feat/local-experiment")
        res_branch = auto_upgrade.run_auto_upgrade(
            launch_root=checkout, state_dir=self.state_dir, target_version="2.3.0", config=cfg, env={}, force=True, now=now
        )
        self.assertEqual(res_branch["status"], "skipped")
        self.assertEqual(res_branch["reason"], "non_default_branch")

        # 4) Detached HEAD -> skips cleanly
        _run_git(checkout, "checkout", "--detach", "HEAD")
        res_detached = auto_upgrade.run_auto_upgrade(
            launch_root=checkout, state_dir=self.state_dir, target_version="2.3.0", config=cfg, env={}, force=True, now=now
        )
        self.assertEqual(res_detached["status"], "skipped")
        self.assertEqual(res_detached["reason"], "detached_head")

        # 5) Linked git worktree -> skips cleanly (.git is a file, not a dir)
        wt_dir = self.tmp / "linked_wt"
        _run_git(checkout, "checkout", "main")
        _run_git(checkout, "worktree", "add", "-b", "wt-branch", str(wt_dir), "main")
        res_wt = auto_upgrade.run_auto_upgrade(
            launch_root=wt_dir, state_dir=self.state_dir, target_version="2.3.0", config=cfg, env={}, force=True, now=now
        )
        self.assertEqual(res_wt["status"], "skipped")
        self.assertEqual(res_wt["reason"], "linked_worktree")
        _run_git(checkout, "worktree", "remove", "--force", str(wt_dir))

        # 6) Clean default branch -> fast-forward upgrades 2.2.1 -> 2.3.0!
        res_ok = auto_upgrade.run_auto_upgrade(
            launch_root=checkout, state_dir=self.state_dir, target_version="2.3.0", config=cfg, env={}, force=True, now=now
        )
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertEqual(res_ok["status"], "upgraded")
        self.assertEqual(res_ok["install_mode"], "git")
        self.assertEqual(res_ok["from_version"], "2.2.1")
        self.assertEqual(res_ok["to_version"], "2.3.0")
        self.assertEqual(update_check.read_disk_plugin_version(checkout), "2.3.0")

    def test_lock_contention_cooldown_and_background_fail_open(self) -> None:
        inst = self.tmp / "inst_lock"
        _seed_install_dir(inst, "2.2.1")
        lock_path = self.state_dir / update_check.UPGRADE_LOCK_FILENAME
        cfg = {"update_check": {"mode": "auto"}}
        now = 1_767_000_000.0

        # Lock contention returns skipped/lock_busy immediately
        with platform_io.try_file_lock(lock_path) as held:
            self.assertTrue(held)
            res = auto_upgrade.run_auto_upgrade(
                launch_root=inst,
                state_dir=self.state_dir,
                target_version="2.3.0",
                config=cfg,
                env={},
                now=now,
            )
            self.assertEqual(res["status"], "skipped")
            self.assertEqual(res["reason"], "lock_busy")

        # Offline/network failure records backoff cooldown and fails open
        res_net = auto_upgrade.run_auto_upgrade(
            launch_root=inst,
            state_dir=self.state_dir,
            target_version="2.3.0",
            config=cfg,
            env={},
            now=now,
            download_base_url="http://127.0.0.1:1",
            timeout=1.0,
            allow_insecure_url=True,
        )
        self.assertEqual(res_net["status"], "failed")
        self.assertEqual(res_net["reason"], "network_error")

        # Subsequent call within cooldown skips without hitting network
        res_cool = auto_upgrade.run_auto_upgrade(
            launch_root=inst,
            state_dir=self.state_dir,
            target_version="2.3.0",
            config=cfg,
            env={},
            now=now + 60,
            download_base_url="http://127.0.0.1:1",
            allow_insecure_url=True,
        )
        self.assertEqual(res_cool["status"], "skipped")
        self.assertEqual(res_cool["reason"], "cooldown_active")

        # Background CLI always exits 0 even when failing
        rc = auto_upgrade._cli_main([
            "--apply",
            "--background",
            "--target-version",
            "not-a-semver",
            "--launch-root",
            str(inst),
            "--state-dir",
            str(self.state_dir),
        ])
        self.assertEqual(rc, 0)

    def test_one_time_notice_lifecycle_bilingual_async_trigger_and_cli(self) -> None:
        inst = self.tmp / "inst_notice"
        _seed_install_dir(inst, "2.3.0")
        now = 1_767_000_000.0
        update_check.save_upgrade_state(
            {
                "schema_version": 1,
                "last_attempt_at": now - 10,
                "last_attempt_version": "2.3.0",
                "last_status": "upgraded",
                "last_reason": "ok",
                "install_mode": "git",
                "consecutive_failures": 0,
                "next_retry_after": 0.0,
                "pending_notice": {
                    "from_version": "2.2.1",
                    "to_version": "2.3.0",
                    "upgraded_at": now - 10,
                    "install_mode": "git",
                    "notified": False,
                    "notified_at": None,
                },
            },
            state_dir=self.state_dir,
        )

        # 1) Active MCP still running 2.2.1 sees combined restart_required + upgrade notice, does NOT consume
        st_mcp_old = update_check.check_update_status(
            running_version="2.2.1",
            launch_root=inst,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=True,
            lang="zh",
            now=now,
        )
        self.assertEqual(st_mcp_old["status"], "restart_required")
        self.assertEqual(st_mcp_old["receipt_segment"], "↻ Upgraded v2.2.1→v2.3.0 on disk (restart MCP)")
        self.assertIn("自动升级", st_mcp_old["action_hint"])
        self.assertIn("releases/tag/v2.3.0", st_mcp_old["changelog_url"])
        # Notice MUST still be unnotified so restarted process shows confirmation
        self.assertFalse(update_check.load_upgrade_state(self.state_dir)["pending_notice"]["notified"])

        # 2) Once running 2.3.0: read-only check (consume_notice=False) does NOT consume
        st_ro_en = update_check.check_update_status(
            running_version="2.3.0",
            launch_root=inst,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=False,
            lang="en",
            now=now,
        )
        self.assertEqual(st_ro_en["status"], "just_upgraded")
        self.assertEqual(st_ro_en["receipt_segment"], "✨ Upgraded v2.2.1→v2.3.0")
        self.assertIn("auto-upgraded v2.2.1 → v2.3.0", st_ro_en["action_hint"])
        self.assertFalse(update_check.load_upgrade_state(self.state_dir)["pending_notice"]["notified"])

        # Doctor & UI & MCP JSON all handle just_upgraded properly
        doc_chk = doctor.check_update_availability(
            state_dir=self.state_dir,
            running_version="2.3.0",
            launch_root=inst,
            config={"update_check": {"mode": "auto"}},
            env={},
        )
        self.assertEqual(doc_chk["status"], "PASS")
        self.assertIn("v2.2.1 → v2.3.0", doc_chk["detail"])

        mcp_json = mcp_server._attach_json_update_notice({"job_id": "j1"}, st_ro_en)
        self.assertEqual(mcp_json["update_notice"]["status"], "just_upgraded")
        self.assertEqual(mcp_json["update_notice"]["upgraded_from"], "2.2.1")
        self.assertIn("releases/tag/v2.3.0", mcp_json["update_notice"]["changelog_url"])

        # 3) User-visible invocation with consume_notice=True emits once (ZH) and marks notified=True
        st_consume = update_check.check_update_status(
            running_version="2.3.0",
            launch_root=inst,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=True,
            lang="zh",
            now=now,
        )
        self.assertEqual(st_consume["status"], "just_upgraded")
        self.assertIn("已自动升级", st_consume["action_hint"])
        self.assertTrue(update_check.load_upgrade_state(self.state_dir)["pending_notice"]["notified"])

        # 4) Next call stays quiet (up_to_date, no repeat)
        st_after = update_check.check_update_status(
            running_version="2.3.0",
            launch_root=inst,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=True,
            now=now + 5,
        )
        self.assertEqual(st_after["status"], "up_to_date")
        self.assertIsNone(st_after["receipt_segment"])

        # 5) Auto mode spawns detached auto_upgrade.py on cached newer release (both thread & subprocess modes)
        update_check.save_cache(
            {"schema_version": 1, "checked_at": now, "ok": True, "latest_version": "2.4.0", "error": None},
            state_dir=self.state_dir,
        )
        with mock.patch.object(update_check.platform_io, "spawn_detached_worker", return_value=7777) as mock_spawn:
            st_trig = update_check.check_update_status(
                running_version="2.3.0",
                launch_root=inst,
                state_dir=self.state_dir,
                config={"update_check": {"mode": "auto"}},
                env={},
                trigger_async="thread",
                now=now,
            )
            self.assertTrue(st_trig["upgrade_triggered"])
            mock_spawn.assert_called_once()
            argv = mock_spawn.call_args[0][0]
            self.assertIn("--apply", argv)
            self.assertIn("--background", argv)
            self.assertIn("2.4.0", argv)

            # Debounce blocks immediate re-spawn within 120s
            st_trig2 = update_check.check_update_status(
                running_version="2.3.0",
                launch_root=inst,
                state_dir=self.state_dir,
                config={"update_check": {"mode": "auto"}},
                env={},
                trigger_async="subprocess",
                now=now + 10,
            )
            self.assertFalse(st_trig2["upgrade_triggered"])
            self.assertEqual(mock_spawn.call_count, 1)

        # 6) CLI `offload.py update --mode auto --json` works and preserves JSON schema
        env = os.environ.copy()
        env["AGENT_OFFLOAD_STATE_DIR"] = str(self.state_dir)
        env["AGENT_OFFLOAD_CONFIG"] = str(self.cfg_path)
        for v in ("AGENT_OFFLOAD_NO_UPDATE_CHECK", "AGENT_OFFLOAD_AUTO_UPDATE", "CI", "GITHUB_ACTIONS", "DO_NOT_TRACK", "PYTEST_CURRENT_TEST"):
            env.pop(v, None)
        proc_mode = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "update", "--mode", "auto", "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=15, check=True,
        )
        pref_out = json.loads(proc_mode.stdout)
        self.assertEqual(pref_out["update_check"]["mode"], "auto")
        self.assertTrue(pref_out["update_check"]["enabled"])

        proc_status = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "update", "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=15, check=True,
        )
        st_json = json.loads(proc_status.stdout)
        self.assertEqual(st_json["mode"], "auto")
        self.assertIn("status", st_json)
        self.assertIn("running_version", st_json)

    def test_review_round1_security_and_concurrency_regressions(self) -> None:
        now = 1_767_000_000.0

        # 1) DNS failure fails closed (no silent pass-through on OSError)
        with mock.patch.object(auto_upgrade.socket, "getaddrinfo", side_effect=OSError("dns down")):
            with self.assertRaises(auto_upgrade.AutoUpgradeError) as ctx_dns:
                auto_upgrade._validate_download_url(
                    "https://github.com/JazzuLu/agent-offload/releases/download/v2.3.0/SHA256SUMS.txt"
                )
        self.assertEqual(ctx_dns.exception.reason, "network_error")

        # 2) save_upgrade_state preserves concurrent mark_upgrade_notified(notified=True)
        update_check.save_upgrade_state(
            {
                "schema_version": 1,
                "pending_notice": {
                    "from_version": "2.2.1",
                    "to_version": "2.3.0",
                    "upgraded_at": now - 10,
                    "install_mode": "git",
                    "notified": False,
                    "notified_at": None,
                },
            },
            state_dir=self.state_dir,
            preserve_notified=False,
        )
        stale_snapshot = update_check.load_upgrade_state(self.state_dir)
        self.assertTrue(update_check.mark_upgrade_notified("2.3.0", state_dir=self.state_dir, now=now))
        # Stale worker persists failed attempt with old unnotified snapshot -> must NOT un-notify!
        auto_upgrade._persist_attempt_state(
            self.state_dir,
            prev_state=stale_snapshot,
            status="failed",
            reason="network_error",
            target_version="2.4.0",
            from_version="2.3.0",
            to_version=None,
            install_mode="tarball",
            now=now + 5,
        )
        merged = update_check.load_upgrade_state(self.state_dir)
        assert merged is not None
        self.assertTrue(merged["pending_notice"]["notified"])

        # 3) Crash recovery restores a unique .ao-backup-* if launch_root went missing mid-swap
        crash_parent = self.tmp / "crash_recovery"
        crash_parent.mkdir()
        missing_root = crash_parent / "agent-offload"
        backup_dir = crash_parent / ".ao-backup-v2.2.1-deadbeef"
        _seed_install_dir(backup_dir, "2.2.1")
        self.assertTrue(auto_upgrade._recover_interrupted_backup(missing_root))
        self.assertTrue(missing_root.is_dir())
        self.assertEqual(update_check.read_disk_plugin_version(missing_root), "2.2.1")
        self.assertFalse(backup_dir.exists())

        # 4) Symlink rollback failure keeps staged final_dir intact (never leaves dangling live symlink)
        sym_parent = self.tmp / "sym_rb_fail"
        sym_parent.mkdir()
        rel_221 = sym_parent / "agent-offload-v2.2.1"
        _seed_install_dir(rel_221, "2.2.1")
        stage_230 = sym_parent / ".ao-stage-v2.3.0-cafe"
        _seed_install_dir(stage_230, "2.3.0")
        live_sym = sym_parent / "live"
        try:
            live_sym.symlink_to(rel_221, target_is_directory=True)
        except OSError:
            live_sym = None
        if live_sym is not None:
            orig_replace = auto_upgrade._replace_symlink
            replace_calls = {"n": 0}

            def _fail_rollback_replace(src, dst):
                replace_calls["n"] += 1
                if replace_calls["n"] == 2:
                    raise PermissionError("simulated Windows rollback lock")
                return orig_replace(src, dst)

            with mock.patch.object(auto_upgrade, "verify_staged_installation", side_effect=auto_upgrade.AutoUpgradeError("stage_version_mismatch", "lock")), \
                 mock.patch.object(auto_upgrade, "_replace_symlink", side_effect=_fail_rollback_replace):
                with self.assertRaises(auto_upgrade.AutoUpgradeError) as ctx_sym:
                    auto_upgrade._swap_symlink_install(live_sym, stage_230, target_version="2.3.0")
            self.assertEqual(ctx_sym.exception.reason, "rollback_incomplete")
            # Symlink target MUST STILL EXIST (not dangling!)
            self.assertTrue(live_sym.exists())
            self.assertEqual(update_check.read_disk_plugin_version(live_sym), "2.3.0")

        # 5) try_file_lock fails closed when neither fcntl nor msvcrt is available
        with mock.patch.object(platform_io, "fcntl", None), mock.patch.object(platform_io, "msvcrt", None):
            with platform_io.try_file_lock(self.state_dir / "nolock.lock") as acq:
                self.assertFalse(acq)

        # 6) Git local unpushed commits ahead of origin -> skipped safely as local_commits_ahead
        origin_bare = self.tmp / "ahead_origin.git"
        origin_bare.mkdir()
        _run_git(origin_bare, "init", "--bare", "-b", "main")
        seed = self.tmp / "ahead_seed"
        seed.mkdir()
        _run_git(seed, "init", "-b", "main")
        _seed_install_dir(seed, "2.2.1")
        _run_git(seed, "add", ".")
        _run_git(seed, "commit", "-m", "v2.2.1")
        _run_git(seed, "remote", "add", "origin", str(origin_bare))
        _run_git(seed, "push", "-u", "origin", "main")
        co = self.tmp / "ahead_co"
        subprocess.run(["git", "clone", str(origin_bare), str(co)], capture_output=True, text=True, check=True, timeout=20)
        (co / "LOCAL_NOTE.txt").write_text("local commit\n", encoding="utf-8")
        _run_git(co, "add", "LOCAL_NOTE.txt")
        _run_git(co, "commit", "-m", "local ahead")
        res_ahead = auto_upgrade.run_auto_upgrade(
            launch_root=co,
            state_dir=self.state_dir,
            target_version="2.3.0",
            config={"update_check": {"mode": "auto"}},
            env={},
            force=True,
            now=now,
        )
        self.assertEqual(res_ahead["status"], "skipped")
        self.assertEqual(res_ahead["reason"], "local_commits_ahead")

        # 7) Offline remote fetch in run_auto_upgrade without target_version fails (not false noop)
        inst_off = self.tmp / "inst_offline_fetch"
        _seed_install_dir(inst_off, "2.2.1")
        st_off = self.tmp / "state_offline_fetch"
        st_off.mkdir()
        with mock.patch.object(update_check, "fetch_latest_release_version", return_value=(None, "network_error:URLError")):
            res_off = auto_upgrade.run_auto_upgrade(
                launch_root=inst_off,
                state_dir=st_off,
                config={"update_check": {"mode": "auto"}},
                env={},
                force=True,
                now=now,
            )
        self.assertFalse(res_off["ok"])
        self.assertEqual(res_off["status"], "failed")
        self.assertEqual(res_off["reason"], "network_error")

    def test_remote_plugin_auto_upgrade_privilege_guard_and_combined_notice(self) -> None:
        import plugin_registry

        now = 1_767_000_000.0
        p_cfg = self.tmp / "p_cfg"
        p_state = self.tmp / "p_state"
        p_cfg.mkdir()
        p_state.mkdir()

        def _write_role_plugin(target_dir: pathlib.Path, pid: str, version: str, *, writes_workspace: bool = False) -> str:
            target_dir.mkdir(parents=True, exist_ok=True)
            short = pid.split("/")[-1]
            manifest = {
                "schema_version": 1,
                "api_version": "2.0",
                "id": pid,
                "version": version,
                "kind": "role",
                "subtype": "reviewer",
                "license": "MIT",
                "name": {"en": short, "zh": short},
                "summary": {"en": f"Test plugin {pid} v{version}", "zh": f"测试插件 {pid} v{version}"},
                "provides": [f"role:{short}"],
                "trust_tier": "scoped-write" if writes_workspace else "read",
                "billing_hint": "local-free",
                "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
                "transport": {"type": "declarative-role", "entry": "role.md"},
                "trust": {
                    "access": "write" if writes_workspace else "read",
                    "trust": "scoped-write" if writes_workspace else "read",
                    "writes_workspace": writes_workspace,
                },
            }
            (target_dir / "ao-plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            (target_dir / "role.md").write_text(
                f"---\nname: {short}\naccess: read\ntrust: read\n---\nRole v{version}\n",
                encoding="utf-8",
            )
            return plugin_registry.compute_tree_sha256(target_dir)

        pid = "official/test-auto-role"
        v1_dir = self.tmp / "plug_v100"
        v1_sha = _write_role_plugin(v1_dir, pid, "1.0.0")
        v2_dir = self.tmp / "plug_v110"
        v2_sha = _write_role_plugin(v2_dir, pid, "1.1.0")
        v3_esc_dir = self.tmp / "plug_v120_esc"
        v3_sha = _write_role_plugin(v3_esc_dir, pid, "1.2.0", writes_workspace=True)

        # Also install a dev plugin that MUST be skipped by background auto-upgrade
        dev_pid = "local/dev-role"
        dev_dir = self.tmp / "plug_dev"
        _write_role_plugin(dev_dir, dev_pid, "0.1.0")
        plugin_registry.install_plugin(str(dev_dir), config_dir=p_cfg, state_root=p_state, dev=True)

        # Seed registry_cache.json with v1.0.0 and install official plugin via registry id
        cache_path = plugin_registry.registry_cache_path(p_state)
        cache_path.parent.mkdir(parents=True, exist_ok=True)

        def _write_cache(ver: str, local_dir: pathlib.Path, tree_sha: str, status: str = "verified") -> None:
            cache_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "fetched_at": "2026-12-29T00:00:00Z",
                        "source_url": "https://agentoffload.dev/registry/index.json",
                        "plugins": [
                            {
                                "id": pid,
                                "name": "test-auto-role",
                                "version": ver,
                                "kind": "role",
                                "subtype": "review-role",
                                "status": status,
                                "local_source": str(local_dir),
                                "tree_sha256": tree_sha,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

        _write_cache("1.0.0", v1_dir, v1_sha)
        plugin_registry.install_plugin(pid, config_dir=p_cfg, state_root=p_state)
        # Simulate remote URL recorded in lockfile (as tarball installs do)
        lk = plugin_registry.load_lockfile(p_cfg)
        lk["plugins"][pid]["source"] = "https://github.com/JazzuLu/agent-offload-plugins/releases/download/v0.3.0/test.tar.gz"
        plugin_registry.lockfile_path(p_cfg).write_text(json.dumps(lk, indent=2), encoding="utf-8")

        # 1) Advance registry cache to v1.1.0 -> run_auto_upgrade(plugins_only=True) upgrades cleanly & skips dev plugin
        _write_cache("1.1.0", v2_dir, v2_sha)
        inst_root = self.tmp / "core_inst"
        _seed_install_dir(inst_root, "2.3.0")
        res_p = auto_upgrade.run_auto_upgrade(
            launch_root=inst_root,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto", "plugins_auto_update": True}},
            env={},
            now=now,
            plugins_only=True,
            plugin_config_dir=p_cfg,
            plugin_state_root=p_state,
            refresh_plugin_registry=False,
        )
        self.assertTrue(res_p["ok"], res_p)
        self.assertEqual(res_p["status"], "upgraded")
        self.assertEqual(len(res_p["plugins"]["upgraded"]), 1)
        self.assertEqual(res_p["plugins"]["upgraded"][0]["to_version"], "1.1.0")
        self.assertTrue(any(s["id"] == dev_pid and s["reason"] == "dev_plugin" for s in res_p["plugins"]["skipped"]))

        # One-time plugins-only notice surfaces once in EN/ZH and consumes cleanly
        st_plug_zh = update_check.check_update_status(
            running_version="2.3.0",
            launch_root=inst_root,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=False,
            lang="zh",
            now=now + 1,
        )
        self.assertEqual(st_plug_zh["status"], "just_upgraded")
        self.assertEqual(st_plug_zh["receipt_segment"], "✨ Upgraded 1 plugin")
        self.assertIn("已自动更新 1 个关联插件", st_plug_zh["action_hint"])
        st_plug_en = update_check.check_update_status(
            running_version="2.3.0",
            launch_root=inst_root,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=True,
            lang="en",
            now=now + 2,
        )
        self.assertEqual(st_plug_en["status"], "just_upgraded")
        self.assertEqual(
            update_check.check_update_status(
                running_version="2.3.0",
                launch_root=inst_root,
                state_dir=self.state_dir,
                config={"update_check": {"mode": "auto"}},
                env={},
                consume_notice=True,
                now=now + 3,
            )["status"],
            "up_to_date",
        )

        # 2) Privilege-escalating v1.2.0 (writes_workspace=True) MUST be blocked, never silently auto-upgraded
        _write_cache("1.2.0", v3_esc_dir, v3_sha)
        res_esc = auto_upgrade.run_auto_upgrade(
            launch_root=inst_root,
            state_dir=self.state_dir,
            config={"update_check": {"mode": "auto", "plugins_auto_update": True}},
            env={},
            now=now + 10,
            plugins_only=True,
            plugin_config_dir=p_cfg,
            plugin_state_root=p_state,
            refresh_plugin_registry=False,
        )
        self.assertEqual(res_esc["plugins"]["upgraded"], [])
        self.assertEqual(len(res_esc["plugins"]["escalations_blocked"]), 1)
        self.assertEqual(res_esc["plugins"]["escalations_blocked"][0]["id"], pid)
        self.assertEqual(plugin_registry.load_lockfile(p_cfg)["plugins"][pid]["version"], "1.1.0")

        # 3) CLI trailing --lang zh and --no-plugins-auto / --plugins-auto work cleanly
        env = os.environ.copy()
        env["AGENT_OFFLOAD_STATE_DIR"] = str(self.state_dir)
        env["AGENT_OFFLOAD_CONFIG"] = str(self.cfg_path)
        for v in ("AGENT_OFFLOAD_NO_UPDATE_CHECK", "AGENT_OFFLOAD_AUTO_UPDATE", "AGENT_OFFLOAD_PLUGINS_AUTO_UPDATE", "CI", "GITHUB_ACTIONS", "DO_NOT_TRACK", "PYTEST_CURRENT_TEST"):
            env.pop(v, None)
        proc_no = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "update", "--no-plugins-auto", "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=15, check=True,
        )
        self.assertFalse(json.loads(proc_no.stdout)["update_check"]["plugins_auto_update"])
        proc_lang = subprocess.run(
            [sys.executable, str(OFFLOAD_SCRIPT), "update", "--lang", "zh"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=15, check=True,
        )
        self.assertIn("agent-offload", proc_lang.stdout)

        # 4) Unnotified core upgrade notice (2.2.1->2.3.0) + subsequent plugins-only update preserves BOTH
        #    AND a core failure's next_retry_after does NOT block plugins_only updates!
        merge_state_dir = self.tmp / "merge_state"
        merge_state_dir.mkdir()
        update_check.save_upgrade_state(
            {
                "schema_version": 1,
                "next_retry_after": now + 36000,  # core in 10h backoff
                "plugins_next_retry_after": 0.0,
                "pending_notice": {
                    "from_version": "2.2.1",
                    "to_version": "2.3.0",
                    "upgraded_at": now - 5,
                    "install_mode": "tarball",
                    "plugins": [],
                    "escalations_blocked": [],
                    "notified": False,
                    "notified_at": None,
                },
            },
            state_dir=merge_state_dir,
            preserve_notified=False,
        )
        # Re-seed plugin back to v1.0.0 so plugins_only upgrades to v1.1.0 despite core backoff
        _write_cache("1.0.0", v1_dir, v1_sha)
        plugin_registry.install_plugin(pid, config_dir=p_cfg, state_root=p_state)
        _write_cache("1.1.0", v2_dir, v2_sha)
        res_m = auto_upgrade.run_auto_upgrade(
            launch_root=inst_root,
            state_dir=merge_state_dir,
            config={"update_check": {"mode": "auto", "plugins_auto_update": True}},
            env={},
            now=now,
            plugins_only=True,
            plugin_config_dir=p_cfg,
            plugin_state_root=p_state,
            refresh_plugin_registry=False,
        )
        self.assertTrue(res_m["ok"], res_m)
        self.assertEqual(res_m["status"], "upgraded")
        st_merged = update_check.check_update_status(
            running_version="2.3.0",
            launch_root=inst_root,
            state_dir=merge_state_dir,
            config={"update_check": {"mode": "auto"}},
            env={},
            consume_notice=True,
            lang="en",
            now=now + 1,
        )
        self.assertEqual(st_merged["status"], "just_upgraded")
        self.assertEqual(st_merged["receipt_segment"], "✨ Upgraded v2.2.1→v2.3.0 + 1 plugin")
        self.assertEqual(st_merged["upgraded_from"], "2.2.1")
        self.assertEqual(len(st_merged["upgraded_plugins"]), 1)


if __name__ == "__main__":
    unittest.main()
