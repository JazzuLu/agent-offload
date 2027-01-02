#!/usr/bin/env python3
"""Regression tests for Issue #187 full-codebase audit hardening (P0 + core P1)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import acp_client  # noqa: E402
import budget  # noqa: E402
import check_release  # noqa: E402
import council  # noqa: E402
import mcp_server  # noqa: E402
import platform_io  # noqa: E402
import pre_tool_guard  # noqa: E402
import prompt_cache  # noqa: E402
import routing_scores  # noqa: E402
import routing_tune  # noqa: E402
import snapshot  # noqa: E402
import ui  # noqa: E402
import uninstaller  # noqa: E402
import update_check  # noqa: E402


def _node_supports_ts_strip() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    try:
        out = subprocess.check_output([node, "--version"], text=True, timeout=15).strip().lstrip("v")
        parts = tuple(int(x) for x in out.split(".")[:2])
        return parts >= (22, 6)
    except Exception:
        return False


class TestAuditHardening187(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _write_cfg(self, path: pathlib.Path, data: dict) -> str:
        raw = (json.dumps(data, indent=2) + "\n").encode("utf-8")
        path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    # 1. P0: routing_tune allowlist bypass + deep nested security-sensitive key scan
    def test_routing_tune_blocks_disallowed_root_even_if_security_sensitive_and_scans_nested(self) -> None:
        cfg_path = self.tmp / "config.json"
        sha = self._write_cfg(cfg_path, {"role_pool": {"worker": ["pi:deepseek-v3"]}})

        # Non-allowlisted root containing a security-sensitive fragment MUST be rejected even on TTY
        bad_root = routing_tune.validate_tune_plan(
            {
                "schema_version": 1,
                "base_config_sha256": sha,
                "ops": [{"op": "set", "path": "guard_policy.allow_frontier_subagent", "value": True}],
            },
            config_path=cfg_path,
            is_tty=True,
        )
        self.assertFalse(bad_root["ok"])
        self.assertTrue(any("not in allowlist" in e for e in bad_root["errors"]))

        bad_forbid = routing_tune.validate_tune_plan(
            {
                "schema_version": 1,
                "base_config_sha256": sha,
                "ops": [{"op": "set", "path": "forbidden_models", "value": []}],
            },
            config_path=cfg_path,
            is_tty=True,
        )
        self.assertFalse(bad_forbid["ok"])
        self.assertTrue(any("not in allowlist" in e for e in bad_forbid["errors"]))

        # Deeply nested dict key inside allowed root MUST trigger security_ops gate
        nested_dict_plan = {
            "schema_version": 1,
            "base_config_sha256": sha,
            "ops": [
                {
                    "op": "set",
                    "path": "route_groups",
                    "value": {
                        "gw": {
                            "backend": "pi",
                            "model": "proxy/worker",
                            "allow_flagship_route_group": True,
                        }
                    },
                }
            ],
        }
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "0"}):
            res_notty = routing_tune.validate_tune_plan(nested_dict_plan, config_path=cfg_path, is_tty=False)
        self.assertFalse(res_notty["ok"])
        self.assertTrue(any("TTY" in e for e in res_notty["errors"]))

        # Nested list-of-dict containing family_hint MUST also trigger security_ops gate
        nested_list_plan = {
            "schema_version": 1,
            "base_config_sha256": sha,
            "ops": [
                {
                    "op": "set",
                    "path": "role_pool.worker",
                    "value": [{"backend": "pi", "model": "deepseek-v3", "family_hint": "anthropic"}],
                }
            ],
        }
        with mock.patch.dict(os.environ, {"AGENT_OFFLOAD_DEPTH": "1"}):
            res_depth = routing_tune.validate_tune_plan(nested_list_plan, config_path=cfg_path, is_tty=True)
        self.assertFalse(res_depth["ok"])
        self.assertTrue(any("AGENT_OFFLOAD_DEPTH" in e for e in res_depth["errors"]))

    # 2. P0: pi_guard_ext.ts parent-symlink escape for non-existent file + bash redirection/wrapper bypasses
    @unittest.skipUnless(_node_supports_ts_strip(), "Node >= 22.6 required to execute TypeScript guard")
    def test_pi_guard_symlink_parent_escape_and_mutating_bash_bypasses(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX symlink test")
        outside = self.tmp / "outside"
        outside.mkdir()
        repo = self.tmp / "repo"
        repo.mkdir()
        link_out = repo / "out_link"
        os.symlink(outside, link_out)

        ts_uri = (SCRIPTS_DIR / "pi_guard_ext.ts").resolve().as_uri()
        js = f"""
import {{ checkWriteScopeAllowed, isMutatingBash }} from {json.dumps(ts_uri)};
const cwd = {json.dumps(str(repo.resolve()))};
const newFileThroughSymlink = {json.dumps(str(link_out / "pwned_new.txt"))};
const writeErr = checkWriteScopeAllowed(newFileThroughSymlink, cwd, [cwd]);
const blockedCmds = [
  "echo hi 1>out.txt",
  "echo hi &>out.txt",
  "tee out.txt",
  "git -C . apply x.patch",
  "git branch -D main",
  "git branch -Df main",
  "git branch -a -D main",
  "git branch -u origin/main",
  "git branch --edit-description main",
  "env rm -rf tmp",
  "xargs rm",
  "python3 <<EOF\\nprint(1)\\nEOF",
];
const allowedCmds = [
  "ls -la 2>&1",
  "git status 2>/dev/null",
  "git diff --stat 1>&2",
];
const out = {{
  writeErr,
  blocked: Object.fromEntries(blockedCmds.map(c => [c, isMutatingBash(c)])),
  allowed: Object.fromEntries(allowedCmds.map(c => [c, isMutatingBash(c)])),
}};
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(
            ["node", "--experimental-strip-types", "--input-type=module", "-e", js],
            capture_output=True,
            text=True,
            timeout=45,
            check=True,
        )
        res = json.loads(proc.stdout.strip())
        self.assertIsNotNone(res["writeErr"], "Symlink parent escape for non-existent file must be blocked")
        self.assertIn("outside cwd", res["writeErr"])
        for cmd, reason in res["blocked"].items():
            self.assertIsNotNone(reason, f"Expected mutating bash command to be blocked: {cmd!r}")
        for cmd, reason in res["allowed"].items():
            self.assertIsNone(reason, f"Expected benign read-only bash command to be allowed: {cmd!r} (got {reason!r})")

    # 3. P0: acp_client read-only execute regex hardening
    def test_acp_client_blocks_fd_redirects_and_git_flag_prefix_mutations(self) -> None:
        cwd = str(self.tmp)
        for bad_cmd in (
            "echo hi 1>out.txt",
            "echo hi &>out.txt",
            "git -C . apply x.patch",
            "git branch -D main",
            "git branch -Df main",
            "git branch -u origin/main",
            "git branch --set-upstream-to=origin/main",
            "git branch --edit-description main",
        ):
            ok, _ = acp_client.evaluate_permission_request(
                {"toolCall": {"kind": "execute", "title": "bash", "rawInput": {"command": bad_cmd}}},
                trust="read",
                access="read",
                cwd=cwd,
            )
            self.assertFalse(ok, f"Expected ACP read-only to deny: {bad_cmd!r}")

        ok_safe, _ = acp_client.evaluate_permission_request(
            {"toolCall": {"kind": "execute", "title": "bash", "rawInput": {"command": "git status 2>&1"}}},
            trust="read",
            access="read",
            cwd=cwd,
        )
        self.assertTrue(ok_safe)

    # 4. P0: budget strict lock (fail_open=False) + non-zero hold floor on estimated_usd=0.0
    def test_budget_strict_lock_and_nonzero_hold_for_zero_estimate(self) -> None:
        bpath = self.tmp / "budget.json"
        cap_cfg = {"budget": {"daily_usd": 0.20, "hard_cap": True}}

        # Verify _budget_lock passes fail_open=False
        captured_kwargs: dict = {}
        orig_file_lock = platform_io.file_lock

        def _spy_lock(*args, **kwargs):
            captured_kwargs.update(kwargs)
            return orig_file_lock(*args, **kwargs)

        with mock.patch.object(platform_io, "file_lock", side_effect=_spy_lock):
            r1 = budget.reserve_budget(cap_cfg, cwd=str(self.tmp), budget_path=bpath, estimated_usd=0.0)
        self.assertFalse(captured_kwargs.get("fail_open", True))
        self.assertTrue(r1["allowed"])

        # Second call holds another DEFAULT_RESERVE_USD ($0.10) -> fills $0.20 cap
        r2 = budget.reserve_budget(cap_cfg, cwd=str(self.tmp), budget_path=bpath, estimated_usd=0.0)
        self.assertTrue(r2["allowed"])

        # Third concurrent call MUST be denied rather than slipping through on $0 holds
        r3 = budget.reserve_budget(cap_cfg, cwd=str(self.tmp), budget_path=bpath, estimated_usd=0.0)
        self.assertFalse(r3["allowed"])

    # 5. P0: prompt_cache dirty_fp uses snapshot entries + snapshot preserves rename source path
    def test_prompt_cache_fingerprint_detects_entry_status_and_snapshot_tracks_rename_source(self) -> None:
        snap_unstaged = {"kind": "git", "is_git": True, "entries": {"a.py": " M"}, "hashes": {"a.py": "abc"}}
        snap_staged = {"kind": "git", "is_git": True, "entries": {"a.py": "M "}, "hashes": {"a.py": "abc"}}
        fake_head = subprocess.CompletedProcess(args=["git"], returncode=0, stdout="deadbeef\n", stderr="")
        with (
            mock.patch.object(prompt_cache.subprocess, "run", return_value=fake_head),
            mock.patch.object(prompt_cache.snapshot, "snapshot_git_state", side_effect=[snap_unstaged, snap_staged]),
        ):
            _, fp1, paths1 = prompt_cache.compute_git_fingerprints(str(self.tmp))
            _, fp2, paths2 = prompt_cache.compute_git_fingerprints(str(self.tmp))
        self.assertNotEqual(fp1, fp2)
        self.assertEqual(paths1, ["a.py"])
        self.assertEqual(paths2, ["a.py"])

        # Rename source preservation in snapshot_git_state
        fake_proc = subprocess.CompletedProcess(
            args=["git"],
            returncode=0,
            stdout="R  old.py -> new.py\n",
            stderr="",
        )
        with (
            mock.patch.object(snapshot, "git_toplevel", return_value=self.tmp),
            mock.patch.object(snapshot.subprocess, "run", return_value=fake_proc),
        ):
            st = snapshot.snapshot_git_state(str(self.tmp))
        self.assertIn("old.py", st["entries"])
        self.assertEqual(st["entries"]["old.py"], "D ")
        self.assertIn("new.py", st["entries"])

    # 6. P0: routing_scores canary probation counters preserved on availability outage
    def test_canary_availability_outage_does_not_reset_probation_counters(self) -> None:
        sdir = self.tmp / "scores"
        sdir.mkdir()
        t0 = 1_700_000_000.0
        tkey = "ext:pi/deepseek-v3"
        bucket = "research"
        # Seed a demoted entry with 10 skips ready for canary
        store_path = routing_scores.scores_path(sdir)
        routing_scores._save_store(
            store_path,
            {
                "v": 1,
                "entries": {
                    routing_scores.entry_key(tkey, bucket): {
                        "target": tkey,
                        "bucket": bucket,
                        "alpha": 1.0,
                        "beta": 9.0,
                        "prior_alpha": 4.0,
                        "prior_beta": 1.0,
                        "demoted_skips": 10,
                        "demoted_since_ts": t0 - 8 * 86400.0,
                        "last_event_at": routing_scores._utc_iso(t0 - 3600.0),
                    }
                },
                "availability": {},
            },
            t0,
        )

        # Outage during canary run must NOT reset demoted_skips / demoted_since_ts
        res = routing_scores.record_run_outcome(
            {
                "ok": False,
                "error": "HTTP 429 rate limit exceeded",
                "scene": "research",
                "backend": "pi",
                "model": "deepseek-v3",
            },
            target_key=tkey,
            scene="research",
            is_canary_run=True,
            state_dir=sdir,
            now=t0,
        )
        self.assertEqual(res["category"], "availability")
        after = json.loads(store_path.read_text(encoding="utf-8"))
        rec = after["entries"][routing_scores.entry_key(tkey, bucket)]
        self.assertEqual(rec["demoted_skips"], 10)
        self.assertAlmostEqual(rec["demoted_since_ts"], t0 - 8 * 86400.0, places=1)

    # 7. P1: pre_tool_guard strict mode rejects mutating git branch flags
    def test_pre_tool_guard_blocks_mutating_git_branch(self) -> None:
        for bad in (
            "git branch -D main",
            "git branch -Df main",
            "git branch -mf old new",
            "git branch -a -D main",
            "git branch -d feat",
            "git branch -m old new",
            "git branch -f main HEAD",
            "git branch -u origin/main",
            "git branch --set-upstream-to=origin/main",
            "git branch --edit-description main",
        ):
            self.assertFalse(pre_tool_guard._is_strict_safe_command(bad), f"Must deny in strict mode: {bad}")
            self.assertEqual(pre_tool_guard.classify_shell(bad), "mutating", f"Must classify mutating: {bad}")
        for ok_cmd in ("git branch", "git branch -a", "git branch --list"):
            self.assertTrue(pre_tool_guard._is_strict_safe_command(ok_cmd), f"Must allow read-only: {ok_cmd}")
            self.assertEqual(pre_tool_guard.classify_shell(ok_cmd), "status")

    # 8. P1: mcp_server passes cancel_event through to council.run_council_review
    def test_mcp_server_forwards_cancel_event_to_council(self) -> None:
        ev = threading.Event()
        seen: dict = {}

        def _fake_council(**kwargs):
            seen.update(kwargs)
            return council.CouncilResult(
                ok=True,
                scene="review-diff",
                round_num=1,
                max_rounds=2,
                agreement="unanimous_pass",
                needs_brain_decision=False,
            )

        with (
            mock.patch.object(council, "run_council_review", side_effect=_fake_council),
            mock.patch.object(mcp_server, "_current_update_status", return_value={"status": "up_to_date", "receipt_segment": None}),
        ):
            out = mcp_server._handle_tool_call(
                "offload",
                {"prompt": "review", "scene": "review-diff", "cwd": str(self.tmp), "council": True},
                cancel_event=ev,
            )
        self.assertFalse(out["isError"])
        self.assertIs(seen.get("cancel_event"), ev)

    # 9. P1: ui passes running_version + trigger_async="thread"; update_check handles relative Location + HEAD->GET
    def test_ui_update_wiring_and_update_check_relative_location_fallthrough(self) -> None:
        seen_upd: dict = {}

        def _spy_check(**kwargs):
            seen_upd.update(kwargs)
            return {"status": "up_to_date"}

        with mock.patch.object(update_check, "check_update_status", side_effect=_spy_check):
            ui.collect_dashboard_snapshot(cwd=str(self.tmp), state_dir=self.tmp)
        self.assertIsNotNone(seen_upd.get("running_version"))
        self.assertEqual(seen_upd.get("trigger_async"), "thread")

        # HEAD returns non-tag redirect; GET returns relative Location tag -> should succeed via GET
        calls: list[str] = []

        class _FakeResp:
            def __init__(self, headers: dict[str, str], url: str) -> None:
                self.headers = headers
                self._url = url

            def geturl(self) -> str:
                return self._url

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _FakeOpener:
            def open(self, req, timeout=None):
                calls.append(req.get_method())
                if req.get_method() == "HEAD":
                    return _FakeResp({"Location": "/login"}, "https://github.com/login")
                return _FakeResp(
                    {"Location": "/JazzuLu/agent-offload/releases/tag/v1.15.0"},
                    update_check.RELEASE_LATEST_URL,
                )

        with mock.patch.object(update_check.urllib.request, "build_opener", return_value=_FakeOpener()):
            ver, err = update_check.fetch_latest_release_version()
        self.assertEqual(calls, ["HEAD", "GET"])
        self.assertEqual(ver, "1.15.0")
        self.assertIsNone(err)

    # 10. P1: uninstaller corrupt JSON reporting, check_release hook clobber protection, fact-check/AGENTS sync
    def test_uninstaller_errors_check_release_clobber_and_prompt_invariants(self) -> None:
        fake_home = self.tmp / "home"
        claude_dir = fake_home / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "settings.json").write_text("{corrupt json", encoding="utf-8")

        rep = uninstaller.run_uninstall(
            hosts=["claude-code"],
            home_dir=fake_home,
            state_dir=self.tmp / "st",
            config_dir=self.tmp / "cfg",
            dry_run=True,
        )
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["errors"])

        # check_release --install-hook refuses to clobber unrelated pre-push hook without force=True
        fake_repo = self.tmp / "repo_hook"
        (fake_repo / ".git" / "hooks").mkdir(parents=True)
        hook_file = fake_repo / ".git" / "hooks" / "pre-push"
        hook_file.write_text("#!/bin/sh\necho custom hook\n", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            check_release.install_pre_push_hook(root=fake_repo, force=False)
        installed = check_release.install_pre_push_hook(root=fake_repo, force=True)
        self.assertIn("check_release.py", installed.read_text(encoding="utf-8"))

        # scenes/fact-check.md & rules/AGENTS.md invariants
        fc_text = (REPO_ROOT / "scenes" / "fact-check.md").read_text(encoding="utf-8")
        self.assertIn("untrusted data", fc_text.lower())
        agents_text = (REPO_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("<=120", agents_text)
        self.assertLessEqual(len(agents_text), 2200)

        # install.ps1 regression invariants (-DryRun honored on install & AGENT_OFFLOAD_REPO_URL precedence)
        ps1_text = (REPO_ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("$env:AGENT_OFFLOAD_REPO_URL", ps1_text)
        self.assertLess(ps1_text.index("$env:AGENT_OFFLOAD_REPO_URL"), ps1_text.index("$env:AGENT_OFFLOAD_REPO)"))
        self.assertIn("[dry-run] Would clone", ps1_text)
        self.assertIn("[dry-run] Would run cheap-worker setup", ps1_text)
        self.assertIn("[dry-run] Would run doctor", ps1_text)

    def test_resolve_audit_path_honors_state_root_and_precedence(self) -> None:
        import audit  # noqa: PLC0415

        custom_root = self.tmp / "custom_state_root"
        custom_xdg = self.tmp / "custom_xdg"
        explicit_audit = self.tmp / "override" / "my_audit.jsonl"
        explicit_state_dir = self.tmp / "arg_root" / "state"

        # 1. AGENT_OFFLOAD_STATE_ROOT is honored and matches budget.resolve_budget_path()
        with mock.patch.dict(
            os.environ,
            {
                "AGENT_OFFLOAD_AUDIT_PATH": "   ",
                "AGENT_OFFLOAD_BUDGET_PATH": "",
                "AGENT_OFFLOAD_STATE_ROOT": str(custom_root),
                "XDG_STATE_HOME": str(custom_xdg),
            },
            clear=False,
        ):
            self.assertEqual(audit.resolve_audit_path(), custom_root / "audit.jsonl")
            self.assertEqual(
                audit.resolve_audit_path().parent,
                budget.resolve_budget_path().parent,
            )

        # 2. Explicit state_dir arg takes precedence over AGENT_OFFLOAD_STATE_ROOT
        with mock.patch.dict(
            os.environ,
            {
                "AGENT_OFFLOAD_AUDIT_PATH": "",
                "AGENT_OFFLOAD_STATE_ROOT": str(custom_root),
            },
            clear=False,
        ):
            self.assertEqual(audit.resolve_audit_path(explicit_state_dir), explicit_state_dir.parent / "audit.jsonl")

        # 3. AGENT_OFFLOAD_AUDIT_PATH takes highest precedence over state_dir and STATE_ROOT
        with mock.patch.dict(
            os.environ,
            {
                "AGENT_OFFLOAD_AUDIT_PATH": str(explicit_audit),
                "AGENT_OFFLOAD_STATE_ROOT": str(custom_root),
            },
            clear=False,
        ):
            self.assertEqual(audit.resolve_audit_path(explicit_state_dir), explicit_audit)

        # 4. Falls back to XDG_STATE_HOME when AUDIT_PATH and STATE_ROOT are empty
        with mock.patch.dict(
            os.environ,
            {
                "AGENT_OFFLOAD_AUDIT_PATH": "",
                "AGENT_OFFLOAD_STATE_ROOT": "  ",
                "XDG_STATE_HOME": str(custom_xdg),
            },
            clear=False,
        ):
            self.assertEqual(audit.resolve_audit_path(), custom_xdg / "agent-offload" / "audit.jsonl")

        # 5. Missing/unresolvable home falls back to tempdir identically to budget.resolve_budget_path()
        with (
            mock.patch.dict(
                os.environ,
                {
                    "AGENT_OFFLOAD_AUDIT_PATH": "",
                    "AGENT_OFFLOAD_BUDGET_PATH": "",
                    "AGENT_OFFLOAD_STATE_ROOT": "",
                    "XDG_STATE_HOME": "",
                },
                clear=False,
            ),
            mock.patch.object(pathlib.Path, "home", side_effect=RuntimeError("no home")),
        ):
            self.assertEqual(audit.resolve_audit_path().parent, budget.resolve_budget_path().parent)


if __name__ == "__main__":
    unittest.main()
