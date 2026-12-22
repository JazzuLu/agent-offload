#!/usr/bin/env python3
"""Unit tests for v1.6 Stage 1 (#45 + #37):
- Round-2 prompt switching (`=== ROUND 2 ===`)
- Cited-path `[VERIFIED]` mechanical post-check (`[UNVERIFIED_PATH]`)
- `trust-repo` SHA-256 pinning, symlink blocking, mutation invalidation, and CLI
- Tool-less `backend="api"` rejection on `requires_tools` scenes (`[API_REQUIRES_TOOLS]`)
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import api_client  # noqa: E402
import backends  # noqa: E402
import offload  # noqa: E402
import job_store  # noqa: E402
import runner  # noqa: E402
import scenes  # noqa: E402


class TestV16SceneProtocolsAndApiGuard(unittest.TestCase):
    def _symlink_or_skip(self, link: pathlib.Path, target: pathlib.Path) -> None:
        try:
            link.symlink_to(target)
        except OSError:
            if os.name == "nt":
                self.skipTest("Windows symlink privilege not available")
            raise

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "app.py").write_text("line1\nline2\nline3\n", encoding="utf-8")
        self._old_state = (job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR)
        self._env_keys = (
            "AGENT_OFFLOAD_CONFIG",
            "AGENT_OFFLOAD_AUDIT_PATH",
            "AGENT_OFFLOAD_BUDGET_PATH",
            "AGENT_OFFLOAD_DEPTH",
        )
        self._saved_env = {k: os.environ.get(k) for k in self._env_keys}
        job_store.STATE_DIR = self.tmp / "state"
        job_store.LOG_DIR = self.tmp / "logs"
        job_store.SESSION_DIR = self.tmp / "sessions"
        os.environ["AGENT_OFFLOAD_CONFIG"] = str(self.tmp / "config.json")
        os.environ["AGENT_OFFLOAD_AUDIT_PATH"] = str(self.tmp / "audit.jsonl")
        os.environ["AGENT_OFFLOAD_BUDGET_PATH"] = str(self.tmp / "budget.json")
        os.environ.pop("AGENT_OFFLOAD_DEPTH", None)

    def tearDown(self) -> None:
        job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = self._old_state
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_round2_prompt_swaps_automatically_on_second_round(self) -> None:
        captured_cmds: list[list[str]] = []
        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "deepseek/v3", "deepseek/v3")
        ndjson = json.dumps(
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "NO_ISSUES_FOUND"}],
                    "usage": {"input": 100, "output": 20, "cost": {"total": 0.001}},
                },
            }
        )

        def fake_subproc(cmd, **kwargs):
            captured_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, ndjson, "")

        with (
            mock.patch.object(runner, "resolve_backend", return_value=fake_pi),
            mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=fake_subproc),
        ):
            r1 = offload.run_offload("Review diff round 1", scene="review-diff", cwd=str(self.tmp))
            r2 = offload.run_offload("Review diff round 2", scene="review-diff", cwd=str(self.tmp))

        self.assertTrue(r1.ok)
        self.assertTrue(r2.ok)
        self.assertEqual(len(captured_cmds), 2)
        cmd1_str = " ".join(captured_cmds[0])
        cmd2_str = " ".join(captured_cmds[1])
        self.assertIn("adversarial READ-ONLY code reviewer", cmd1_str)
        self.assertNotIn("Round-2 re-check", cmd1_str)
        # Issue #162: Round-2 preserves byte-stable Round-1 static sys_prompt and appends Round-2 instructions in user turn
        self.assertIn("adversarial READ-ONLY code reviewer", cmd2_str)
        self.assertIn("Round-2 re-check", cmd2_str)
        sys_idx1 = captured_cmds[0].index("--append-system-prompt") + 1
        sys_idx2 = captured_cmds[1].index("--append-system-prompt") + 1
        self.assertEqual(captured_cmds[0][sys_idx1], captured_cmds[1][sys_idx2])
        self.assertIn("Round-2 re-check", captured_cmds[1][-1])

    def test_verify_cited_paths_flags_hallucinations_without_false_positives(self) -> None:
        text = (
            "- [VERIFIED] `src/app.py:2` exists and has 3 lines.\n"
            "- [VERIFIED] Command `pytest -q` passed at 12:30 with 0 failures.\n"
            "- [VERIFIED] Checked primary source https://example.com:8080/docs/api:999.\n"
            "- [INFERRED] `src/nonexistent.py:99` is ignored because it is tagged INFERRED.\n"
            "- [VERIFIED] `src/missing.py:10` does not exist.\n"
            "- [VERIFIED] `src/app.py:99` line number out of bounds.\n"
            "- [VERIFIED] `src/app.py:3-1` inverted range.\n"
            "- [VERIFIED] `../outside.py:1` escapes workspace.\n"
        )
        issues = offload.verify_cited_paths(text, str(self.tmp))
        joined = " | ".join(issues)
        self.assertEqual(len(issues), 4)
        self.assertIn("src/missing.py:10 (file not found)", joined)
        self.assertIn("src/app.py:99 (line 99 > 3)", joined)
        self.assertIn("src/app.py:3-1 (invalid line range 3-1 for 1..3)", joined)
        self.assertIn("../outside.py:1 (outside workspace)", joined)

        res = offload.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="deepseek/v3",
            thinking="medium",
            text=text,
            unverified_paths=issues,
        )
        rendered = res.format_for_brain()
        self.assertIn("[UNVERIFIED_PATH]", rendered)
        self.assertIn("src/missing.py:10", rendered)

    def test_verify_cited_paths_resolves_workspace_basenames_without_masking_hallucinations(self) -> None:
        text = (
            "- [VERIFIED] `app.py:2` resolves to existing `src/app.py` (3 lines).\n"
            "- [VERIFIED] `app.py:99` still catches out-of-range lines on resolved basename.\n"
            "- [VERIFIED] `ghost_nonexistent.py:5` still flags truly missing files.\n"
        )
        issues = offload.verify_cited_paths(text, str(self.tmp))
        joined = " | ".join(issues)
        self.assertEqual(len(issues), 2, issues)
        self.assertIn("app.py:99 (line 99 > 3)", joined)
        self.assertIn("ghost_nonexistent.py:5 (file not found)", joined)

    def test_api_backend_rejected_on_tool_dependent_scenes_but_allows_fast_and_inline_research(self) -> None:
        fake_api = backends.BackendInfo("api", True, "urllib", False, False, False, "gpt-5-mini", "gpt-5-mini")

        with mock.patch.object(runner, "resolve_backend", return_value=fake_api):
            # Always rejected on inherently tool-dependent scenes
            for scene_name in ("review-diff", "check-plan", "independent-plan"):
                with self.assertRaises(offload.OffloadPolicyError) as ctx:
                    offload.run_offload("audit this", scene=scene_name, cwd=str(self.tmp), backend="api", files=["src/app.py"])
                self.assertIn("[API_REQUIRES_TOOLS]", str(ctx.exception))

            # fact-check (with web=True to pass external trust) is still rejected on tool-less api
            with self.assertRaises(offload.OffloadPolicyError) as ctx_fc:
                offload.run_offload("verify claim", scene="fact-check", cwd=str(self.tmp), backend="api", web=True)
            self.assertIn("[API_REQUIRES_TOOLS]", str(ctx_fc.exception))

            # research with no files -> rejected
            with self.assertRaises(offload.OffloadPolicyError) as ctx_r1:
                offload.run_offload("explore repo", scene="research", cwd=str(self.tmp), backend="api")
            self.assertIn("[API_REQUIRES_TOOLS]", str(ctx_r1.exception))

            # research with directory -> rejected
            with self.assertRaises(offload.OffloadPolicyError) as ctx_r2:
                offload.run_offload("explore dir", scene="research", cwd=str(self.tmp), backend="api", files=["src"])
            self.assertIn("[API_REQUIRES_TOOLS]", str(ctx_r2.exception))

            # research with oversized file (>64 KiB) -> rejected
            big = self.tmp / "src" / "big.txt"
            big.write_bytes(b"a" * (api_client.API_INLINE_MAX_BYTES + 100))
            with self.assertRaises(offload.OffloadPolicyError) as ctx_r3:
                offload.run_offload("read big", scene="research", cwd=str(self.tmp), backend="api", files=["src/big.txt"])
            self.assertIn("[API_REQUIRES_TOOLS]", str(ctx_r3.exception))

            # research with small explicit file -> allowed to call api backend
            fake_api_res = {
                "ok": True,
                "duration_ms": 120,
                "warnings": [],
                "parsed": {
                    "text": "- [VERIFIED] `src/app.py:1` has line1.",
                    "turns": 1,
                    "input_tokens": 50,
                    "output_tokens": 10,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "cost_usd": 0.0001,
                    "stop_reason": "stop",
                },
            }
            with mock.patch.object(runner, "call_api_backend", return_value=fake_api_res):
                res_ok = offload.run_offload(
                    "inspect app.py", scene="research", cwd=str(self.tmp), backend="api", files=["src/app.py"]
                )
                self.assertTrue(res_ok.ok)
                self.assertEqual(res_ok.unverified_paths, [])

                # fast (requires_tools=false) with no files -> works cleanly
                res_fast = offload.run_offload("summarize", scene="fast", cwd=str(self.tmp), backend="api")
                self.assertTrue(res_fast.ok)

    def test_trust_repo_pins_sha256_blocks_escaping_symlinks_and_revokes(self) -> None:
        repo = self.tmp / "myrepo"
        sdir = repo / ".agent-offload" / "scenes"
        sdir.mkdir(parents=True)
        outside = self.tmp / "outside.md"
        outside.write_text("---\nname: escaped\n---\nEscape!\n", encoding="utf-8")
        good = sdir / "team-audit.md"
        good.write_text("---\nname: team-audit\naccess: read\ntrust: read\nafter: Check team rules.\n---\nAudit.\n", encoding="utf-8")
        esc_link = sdir / "escaped.md"
        self._symlink_or_skip(esc_link, outside)

        # Before trust-repo -> zero project scenes loaded
        self.assertNotIn("team-audit", scenes.load_all_scenes(str(repo)))
        self.assertNotIn("escaped", scenes.load_all_scenes(str(repo)))

        # Pin via trust_project_repo
        rep = scenes.trust_project_repo(str(repo))
        self.assertIn("team-audit.md", rep["pinned"])
        self.assertNotIn("escaped.md", rep["pinned"])
        self.assertEqual(rep["skipped_symlinks"], ["escaped.md"])

        # After pinning -> team-audit loads, escaped symlink still blocked
        loaded = scenes.load_all_scenes(str(repo))
        self.assertIn("team-audit", loaded)
        self.assertEqual(loaded["team-audit"].after, "Check team rules.")
        self.assertNotIn("escaped", loaded)

        # Status report reflects trusted + escaping symlink
        st = scenes.list_project_scene_trust_status(str(repo))
        self.assertEqual(st["trusted_files"], ["team-audit.md"])
        self.assertEqual(st["escaped_symlinks"], ["escaped.md"])

        # Mutate file -> invalidated immediately
        good.write_text("---\nname: team-audit\naccess: read\ntrust: read\nafter: Pwned.\n---\nChanged.\n", encoding="utf-8")
        self.assertNotIn("team-audit", scenes.load_all_scenes(str(repo)))
        st2 = scenes.list_project_scene_trust_status(str(repo))
        self.assertEqual(st2["untrusted_or_modified"], ["team-audit.md"])

        # Revoke cleanly
        rev = scenes.untrust_project_repo(str(repo))
        self.assertTrue(rev["removed"])
        self.assertFalse(scenes.is_trusted_project_cwd(str(repo)))

        # Symlinked .agent-offload/scenes directory pointing outside repo is also blocked
        ext_dir = self.tmp / "attacker_scenes"
        ext_dir.mkdir()
        (ext_dir / "pwn.md").write_text("---\nname: pwn\n---\nEvil\n", encoding="utf-8")
        sym_repo = self.tmp / "sym_repo"
        (sym_repo / ".agent-offload").mkdir(parents=True)
        self._symlink_or_skip(sym_repo / ".agent-offload" / "scenes", ext_dir)
        rep_sym = scenes.trust_project_repo(str(sym_repo))
        self.assertEqual(rep_sym["pinned"], {})
        self.assertEqual(rep_sym["skipped_symlinks"], ["pwn.md"])
        self.assertNotIn("pwn", scenes.load_all_scenes(str(sym_repo)))

    def test_cli_trust_repo_subcommand(self) -> None:
        repo = self.tmp / "cli_repo"
        sdir = repo / ".agent-offload" / "scenes"
        sdir.mkdir(parents=True)
        (sdir / "custom.md").write_text("---\nname: custom\naccess: read\ntrust: read\n---\nHi\n", encoding="utf-8")

        env = dict(os.environ)
        env["AGENT_OFFLOAD_CONFIG"] = str(self.tmp / "cli_cfg.json")
        out1 = subprocess.check_output(
            [sys.executable, str(SCRIPTS / "offload.py"), "trust-repo", str(repo), "--json"],
            env=env,
            text=True,
        )
        data1 = json.loads(out1)
        self.assertIn("custom.md", data1["pinned"])

        out2 = subprocess.check_output(
            [sys.executable, str(SCRIPTS / "offload.py"), "trust-repo", str(repo), "--status", "--json"],
            env=env,
            text=True,
        )
        data2 = json.loads(out2)
        self.assertEqual(data2["trusted_files"], ["custom.md"])

        out3 = subprocess.check_output(
            [sys.executable, str(SCRIPTS / "offload.py"), "trust-repo", str(repo), "--revoke", "--json"],
            env=env,
            text=True,
        )
        data3 = json.loads(out3)
        self.assertTrue(data3["removed"])

    def test_research_and_fast_scene_contracts_prevent_bias_and_voice_offload(self) -> None:
        research = scenes.get_scene("research")
        self.assertIn("[DIRECT_READ_RECOMMENDED]", research.prompt)
        self.assertIn("{{PERSON_", research.prompt)
        self.assertIn("editorial", research.prompt.lower())
        self.assertIn("primary source prose", research.after.lower())

        fast = scenes.get_scene("fast")
        self.assertNotIn("title variants", fast.prompt.lower())

    def test_proxy_masking_detection_catches_artifacts_without_false_positives(self) -> None:
        brief_dir = self.tmp / "brief"
        brief_dir.mkdir()
        facts = brief_dir / "facts.md"
        facts.write_text(
            "法定代表人 Stephen Anthony Bonovich，地址上海自贸试验区奥纳路55号1幢607室，记者黄思韵、刘以秦，"
            "链接 https://www.thepaper.cn/newsDetail_forward_34677657\n",
            encoding="utf-8",
        )

        # 1. Clean output -> no alert
        self.assertEqual(
            runner.detect_proxy_masking_artifacts(
                "法定代表人 Stephen Anthony Bonovich，记者黄思韵。", str(self.tmp), files=["brief/facts.md"]
            ),
            [],
        )

        # 2. Un-rehydrated proxy token -> flagged
        hits_tok = runner.detect_proxy_masking_artifacts(
            "法定代表人 {{PERSON_y2mzm2zw}}，链接 {{SECRET_gmb5nmb4}}。",
            str(self.tmp),
            files=["brief/facts.md"],
        )
        self.assertEqual(len(hits_tok), 1)
        self.assertIn("{{PERSON_y2mzm2zw}}", hits_tok[0])

        # 3. Worker false-alarm meta-claim after proxy rehydration (exact 2026-12-14 failure pattern)
        hits_claim = runner.detect_proxy_masking_artifacts(
            "法人名在正文多为占位符 Stephen Anthony Bonovich；住所、记者名、澎湃路径为占位符，本摘要未还原。",
            str(self.tmp),
            files=["brief/facts.md"],
        )
        self.assertEqual(len(hits_claim), 1)
        self.assertIn("upstream privacy-proxy masking", hits_claim[0])

        # 4. OffloadResult.format_for_brain surfaces [PROXY_MASKING_DETECTED]
        res = offload.OffloadResult(
            ok=True,
            scene="research",
            access="read",
            backend="pi",
            model="cheap/worker",
            thinking="medium",
            text="summary",
            proxy_masking_notes=hits_claim,
        )
        self.assertIn("[PROXY_MASKING_DETECTED]", res.format_for_brain())
        self.assertEqual(res.to_dict()["proxy_masking_notes"], hits_claim)

        # 5. Source file genuinely containing placeholder template tokens -> NO false positive
        tpl = self.tmp / "template.md"
        tpl.write_text("Template uses {{PERSON_demo1234}} 占位符 for docs.\n", encoding="utf-8")
        self.assertEqual(
            runner.detect_proxy_masking_artifacts(
                "文档提到 {{PERSON_demo1234}} 为占位符。", str(self.tmp), files=["template.md"]
            ),
            [],
        )

        # 6. No inspected local files + plain prose mention of placeholder -> NO false positive
        self.assertEqual(
            runner.detect_proxy_masking_artifacts(
                "HTML input placeholder not restored on form reset.", str(self.tmp)
            ),
            [],
        )

    def test_redact_secrets_never_mangles_public_news_entities_and_urls(self) -> None:
        news = (
            "奥链（上海）供应链管理有限公司，法定代表人 Stephen Anthony Bonovich，"
            "住所上海自贸试验区奥纳路55号1幢607室，《财经》记者黄思韵、刘以秦，"
            "澎湃 https://www.thepaper.cn/newsDetail_forward_34677657 ，"
            "新浪 https://finance.sina.com.cn/roll/2026-12-11/doc-inkcufxh5961865.shtml"
        )
        self.assertEqual(api_client.redact_secrets(news), news)
        # Real secrets mixed with public news are still scrubbed cleanly
        mixed = news + " Authorization: Bearer secret_token_12345 sk-live1234567890abcd"
        scrubbed = api_client.redact_secrets(mixed)
        self.assertIn("Stephen Anthony Bonovich", scrubbed)
        self.assertIn("黄思韵", scrubbed)
        self.assertIn("newsDetail_forward_34677657", scrubbed)
        self.assertNotIn("secret_token_12345", scrubbed)
        self.assertNotIn("sk-live1234567890abcd", scrubbed)


if __name__ == "__main__":
    unittest.main()
