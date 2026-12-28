#!/usr/bin/env python3
"""Unit tests for hardened scripts/pi_guard_ext.ts & tiered backend RO guard matrix (#25)."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import backends  # noqa: E402
import offload  # noqa: E402
import job_store  # noqa: E402
import runner  # noqa: E402

PI_GUARD_TS = SCRIPTS / "pi_guard_ext.ts"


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


class PiGuardAndMatrixTests(unittest.TestCase):
    def test_backend_read_only_guard_tiers_and_bilingual_readme_matrix(self) -> None:
        expected = {
            "codex": "os_sandbox",
            "pi": "runtime_hook",
            "claude": "cli_plan",
            "api": "toolless_api",
            "opencode": "post_run_audit",
            "kimi": "post_run_audit",
            "gemini": "post_run_audit",
            "custom": "post_run_audit",
        }
        for name, tier in expected.items():
            info = backends.BackendInfo(name, True, f"/usr/bin/{name}", name == "pi", False, False, "m", "m")
            self.assertEqual(info.read_only_guard_tier, tier)
            self.assertEqual(info.to_dict()["read_only_guard_tier"], tier)

        readme_en = (ROOT / "README.md").read_text(encoding="utf-8")
        readme_zh = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
        self.assertIn("Read-Only Guard Tier", readme_en)
        self.assertIn("**OS Sandbox**", readme_en)
        self.assertIn("**Runtime Hook**", readme_en)
        self.assertIn("**CLI Plan Mode**", readme_en)
        self.assertIn("**Post-Run Audit**", readme_en)
        self.assertIn("**Tiered**", readme_en)

        self.assertIn("只读护栏级别", readme_zh)
        self.assertIn("**OS 沙箱**", readme_zh)
        self.assertIn("**运行时 Hook**", readme_zh)
        self.assertIn("**CLI Plan 模式**", readme_zh)
        self.assertIn("**事后审计**", readme_zh)
        self.assertIn("**分级执行**", readme_zh)

    def test_offload_passes_pi_guard_write_scope_for_exec(self) -> None:
        captured_env: dict[str, str] = {}
        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "deepseek/v3", "deepseek/v3")
        ndjson = json.dumps(
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Done"}],
                    "usage": {"input": 50, "output": 10, "cost": {"total": 0.0001}},
                },
            }
        )

        def fake_subproc(cmd, cwd, env, timeout, **kwargs):
            captured_env.update(env)
            return subprocess.CompletedProcess(cmd, 0, ndjson, "")

        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            saved_env = {k: os.environ.get(k) for k in ("AGENT_OFFLOAD_AUDIT_PATH", "AGENT_OFFLOAD_BUDGET_PATH", "AGENT_OFFLOAD_DEPTH")}
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                os.environ["AGENT_OFFLOAD_AUDIT_PATH"] = str(pathlib.Path(td) / "audit.jsonl")
                os.environ["AGENT_OFFLOAD_BUDGET_PATH"] = str(pathlib.Path(td) / "budget.json")
                os.environ.pop("AGENT_OFFLOAD_DEPTH", None)
                with (
                    mock.patch.object(runner, "resolve_backend", return_value=fake_pi),
                    mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=fake_subproc),
                ):
                    res = offload.run_offload(
                        "edit a.py",
                        scene="exec",
                        cwd=str(repo),
                        files=["src/a.py", "src/new_file.py"],
                    )
                self.assertTrue(res.ok)
                self.assertEqual(captured_env.get("PI_GUARD_MODE"), "exec")
                scope = json.loads(captured_env.get("PI_GUARD_WRITE_SCOPE") or "[]")
                self.assertEqual(len(scope), 2)
                self.assertTrue(any(p.endswith("src/a.py") or p.endswith("src\\a.py") for p in scope))
                self.assertTrue(any(p.endswith("src/new_file.py") or p.endswith("src\\new_file.py") for p in scope))
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess
                for k, v in saved_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_pi_guard_ext_runtime_windows_paths_exec_scope_and_bash_denylist(self) -> None:
        if not _node_supports_ts_strip():
            self.skipTest("Node >= 22.6 not available for live TypeScript guard execution")

        guard_url = PI_GUARD_TS.resolve().as_uri()
        js_harness = f"""
import assert from "node:assert/strict";
import {{
  normalizeSlashPath,
  checkPathAllowed,
  checkWriteScopeAllowed,
  isMutatingBash,
  checkBashScope,
  createGuardHandler,
}} from {json.dumps(guard_url)};

// 1. Windows backslash & drive casing normalization blocks forbidden segments
assert.equal(normalizeSlashPath("C:\\\\Repo\\\\node_modules\\\\pkg\\\\index.js"), "c:/Repo/node_modules/pkg/index.js");
const winCwd = "C:\\\\Users\\\\dev\\\\repo";
assert.ok(checkPathAllowed("C:\\\\Users\\\\dev\\\\repo\\\\node_modules\\\\a\\\\b.js", winCwd)?.includes("SCOPE_BLOCKED"));
assert.ok(checkPathAllowed("C:\\\\Users\\\\dev\\\\repo\\\\.git\\\\config", winCwd)?.includes("SCOPE_BLOCKED"));
assert.ok(checkPathAllowed("D:\\\\other\\\\secret.txt", winCwd)?.includes("SCOPE_BLOCKED"));
assert.equal(checkPathAllowed("c:\\\\users\\\\dev\\\\repo\\\\src\\\\app.py", winCwd), null);

// 2. Sensitive credential paths blocked on both Windows & POSIX paths
assert.ok(checkPathAllowed("C:\\\\Users\\\\dev\\\\.ssh\\\\id_rsa", winCwd)?.includes("SENSITIVE_BLOCKED"));
assert.ok(checkPathAllowed("C:\\\\Users\\\\dev\\\\.aws\\\\credentials", winCwd)?.includes("SENSITIVE_BLOCKED"));
assert.ok(checkPathAllowed(".env.production", "/repo")?.includes("SENSITIVE_BLOCKED"));

// 3. Expanded read-only bash denylist
for (const badCmd of [
  "python3 -c 'open(\\\"a\\\",\\\"w\\\").write(\\\"x\\\")'",
  "python -c 'import os'",
  "node -e 'require(\\\"fs\\\").writeFileSync(\\\"a\\\",\\\"x\\\")'",
  "node --eval 'console.log(1)'",
  "perl -e 'unlink \\\"a\\\"'",
  "ruby -e 'File.delete(\\\"a\\\")'",
  "patch -p1 < fix.diff",
  "cat fix.diff | patch -p1",
  "git apply fix.diff",
  "/bin/rm -rf src/app.py",
  "/usr/bin/bash -c 'touch evil'",
  "DEL /F src\\\\app.py",
  "C:\\\\Windows\\\\System32\\\\cmd.exe /c del foo",
]) {{
  assert.ok(isMutatingBash(badCmd), `expected mutating bash to be blocked: ${{badCmd}}`);
}}
// Benign read-only commands still pass
assert.equal(isMutatingBash("git status --short 2>/dev/null"), null);
assert.equal(isMutatingBash("git diff --stat"), null);

// 4. Bash scope blocks ~/.ssh, ~/.aws, .env, Windows node_modules
for (const badScope of [
  "cat ~/.ssh/id_rsa",
  "cat ~/.aws/credentials",
  "cat .env",
  "type C:\\\\repo\\\\node_modules\\\\foo\\\\index.js",
]) {{
  assert.ok(checkBashScope(badScope), `expected bash scope block: ${{badScope}}`);
}}

// 5. Runtime write-scope enforcement in exec mode
const execHandler = createGuardHandler({{
  mode: "exec",
  cwd: "/repo",
  allowedPaths: [],
  writeScope: ["/repo/src/a.py", "/repo/tests"],
  wrapupAtMs: 0,
  maxTurns: 16,
  hardWrapMs: 12000,
  briefMaxChars: 0,
}});
assert.equal(execHandler.onToolCall({{ toolName: "edit", input: {{ path: "/repo/src/a.py" }} }}), undefined);
assert.equal(execHandler.onToolCall({{ toolName: "write", input: {{ file_path: "/repo/tests/test_new.py" }} }}), undefined);
assert.ok(execHandler.onToolCall({{ toolName: "edit", input: {{ path: "/repo/README.md" }} }})?.reason.includes("WRITE_SCOPE_BLOCKED"));
assert.ok(execHandler.onToolCall({{ toolName: "write", input: {{ path: "/etc/passwd" }} }})?.reason.includes("WRITE_SCOPE_BLOCKED"));
assert.ok(execHandler.onToolCall({{ toolName: "read", input: {{ path: "/repo/.env" }} }})?.reason.includes("SENSITIVE_BLOCKED"));
assert.ok(execHandler.onToolCall({{ toolName: "bash", input: {{ command: "cat ~/.ssh/id_rsa" }} }})?.reason.includes("SENSITIVE_BLOCKED"));
assert.equal(execHandler.onToolCall({{ toolName: "bash", input: {{ command: "python3 -m unittest -q" }} }}), undefined);

// 6. Research mode hard-blocks write tools directly
const roHandler = createGuardHandler({{
  mode: "research",
  cwd: "/repo",
  allowedPaths: [],
  writeScope: [],
  wrapupAtMs: 0,
  maxTurns: 10,
  hardWrapMs: 12000,
  briefMaxChars: 0,
}});
assert.ok(roHandler.onToolCall({{ toolName: "edit", input: {{ path: "/repo/src/a.py" }} }})?.reason.includes("READ_ONLY_BLOCKED"));

// 7. Hard wrap-up phase transition (#56): pre-wrap warning -> physical tool strip + thinking drop + idempotency
const toolCallsLog = [];
const thinkCallsLog = [];
const wrapHandler = createGuardHandler(
  {{
    mode: "research",
    cwd: "/repo",
    allowedPaths: [],
    writeScope: [],
    wrapupAtMs: 100000,
    maxTurns: 4,
    hardWrapMs: 10000,
    briefMaxChars: 1200,
    warnBeforeMs: 10000,
  }},
  {{
    setActiveTools: (names) => toolCallsLog.push(names),
    setThinkingLevel: (lvl) => thinkCallsLog.push(lvl),
  }},
);
// Turn 1 well before deadline: no warning, no strip
wrapHandler.onTurnStart(50000);
assert.equal(wrapHandler.onToolResult({{ content: [{{ type: "text", text: "ok" }}] }}, 51000), undefined);
assert.equal(toolCallsLog.length, 0);
// Turn 2 within warnBeforeMs (92000 >= 90000): emits [WRAP_UP_SOON] once, lowers thinking to "low", does NOT strip tools yet
wrapHandler.onTurnStart(91000);
const preRes1 = wrapHandler.onToolResult({{ content: [{{ type: "text", text: "slice" }}] }}, 92000);
assert.ok(preRes1?.content.some((c) => c.text.includes("[WRAP_UP_SOON")));
assert.equal(wrapHandler.onToolResult({{ content: [{{ type: "text", text: "slice2" }}] }}, 93000), undefined);
assert.equal(toolCallsLog.length, 0);
assert.deepEqual(thinkCallsLog, ["low"]);
// Structured tool results are never mutated
assert.equal(
  wrapHandler.onToolResult({{ content: [{{ type: "text", text: "x" }}], structuredContent: {{ a: 1 }} }}, 105000),
  undefined,
);
// Crossing wrapupAtMs on tool_result / turn_end strips tools ONCE and drops thinking to "off" ONCE
assert.equal(toolCallsLog.length, 1);
assert.deepEqual(toolCallsLog[0], []);
assert.deepEqual(thinkCallsLog, ["low", "off"]);
// onContext injects wrap-up cue once when no prior notice was delivered
const ctxRes = wrapHandler.onContext({{ messages: [{{ role: "assistant", content: "thinking..." }}] }}, 106000);
assert.ok(ctxRes?.messages.length === 2 && String(ctxRes.messages[1].content).includes("WRAP_UP_NOW"));
// Idempotent: second onContext and onTurnEnd do not re-inject or re-strip
assert.equal(wrapHandler.onContext({{ messages: ctxRes.messages }}, 107000), undefined);
wrapHandler.onTurnEnd(108000);
assert.equal(toolCallsLog.length, 1);
assert.equal(thinkCallsLog.length, 2);
// Subsequent tool_call still blocked
assert.ok(wrapHandler.onToolCall({{ toolName: "read", input: {{ path: "/repo/a.py" }} }}, 109000)?.reason.includes("WRAP_UP_NOW"));

// 8. Fallback from "off" to "minimal" when provider rejects "off"
const fallbackThink = [];
const fbHandler = createGuardHandler(
  {{
    mode: "research",
    cwd: "/repo",
    allowedPaths: [],
    writeScope: [],
    wrapupAtMs: 5000,
    maxTurns: 5,
    hardWrapMs: 5000,
    briefMaxChars: 0,
  }},
  {{
    setThinkingLevel: (lvl) => {{
      fallbackThink.push(lvl);
      if (lvl === "off") throw new Error("off not supported");
    }},
  }},
);
fbHandler.onTurnEnd(6000);
assert.deepEqual(fallbackThink, ["off", "minimal"]);

// 9. Exec mode 2-phase wrap-up: soft wrap strips only exploration tools & lowers thinking; hard wrap strips ALL
const execToolsLog = [];
const execThinkLog = [];
const execWrap = createGuardHandler(
  {{
    mode: "exec",
    cwd: "/repo",
    allowedPaths: [],
    writeScope: ["/repo/src/a.py"],
    wrapupAtMs: 10000,
    maxTurns: 10,
    hardWrapMs: 5000,
    briefMaxChars: 0,
  }},
  {{
    getActiveTools: () => ["read", "ffgrep", "edit", "write", "bash"],
    setActiveTools: (names) => execToolsLog.push(names),
    setThinkingLevel: (lvl) => execThinkLog.push(lvl),
  }},
);
// Soft wrap at 11000 (10000 <= t < 15000): blocks read, allows edit/bash, strips only exploration tools
assert.ok(execWrap.onToolCall({{ toolName: "read", input: {{ path: "/repo/src/a.py" }} }}, 11000)?.reason.includes("WRAP_UP_NOW"));
assert.equal(execWrap.onToolCall({{ toolName: "edit", input: {{ path: "/repo/src/a.py" }} }}, 11500), undefined);
assert.deepEqual(execToolsLog, [["edit", "write", "bash"]]);
assert.deepEqual(execThinkLog, ["low"]);
// Hard wrap at 15000: strips ALL tools, drops thinking to "off", blocks edit too
assert.ok(execWrap.onToolCall({{ toolName: "edit", input: {{ path: "/repo/src/a.py" }} }}, 15000)?.reason.includes("WRAP_UP_NOW"));
assert.deepEqual(execToolsLog, [["edit", "write", "bash"], []]);
assert.deepEqual(execThinkLog, ["low", "off"]);

console.log("PI_GUARD_TS_TESTS_OK");
"""
        res = subprocess.run(
            ["node", "--input-type=module", "-e", js_harness],
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(res.returncode, 0, f"Node TS guard tests failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}")
        self.assertIn("PI_GUARD_TS_TESTS_OK", res.stdout)

    def test_wrapup_budget_warn_before_and_timeout_wrapup_diagnostics(self) -> None:
        b90 = offload._compute_wrapup_budget(90, 3000)
        self.assertEqual(b90["wrapup_sec"] + b90["buffer_sec"] + b90["brief_sec"], 90)
        self.assertGreaterEqual(b90["brief_sec"], 30)
        self.assertGreaterEqual(b90["warn_before_ms"], 6000)

        # parse_pi_ndjson detects WRAP_UP_NOW in tool_execution_end & surfaces in timeout diagnostics
        raw_ndjson = "\n".join([
            json.dumps({
                "type": "tool_execution_end",
                "toolName": "ffgrep",
                "isError": True,
                "result": {"content": [{"type": "text", "text": "WRAP_UP_NOW: Time/turn budget reached."}]},
            }),
            json.dumps({
                "type": "turn_end",
                "message": {
                    "role": "assistant",
                    "content": [],
                    "usage": {"input": 100, "output": 20},
                    "durationMs": 33500,
                    "stopReason": "toolUse",
                },
                "toolResults": [],
            }),
            json.dumps({
                "type": "message_update",
                "assistantMessageEvent": {"type": "thinking_delta", "delta": "x" * 2400},
            }),
        ])
        parsed = offload.parse_pi_ndjson(raw_ndjson)
        self.assertTrue(parsed["wrapup_triggered"])
        self.assertEqual(parsed["thinking_chars"], 2400)

        fake_pi = backends.BackendInfo("pi", True, "/usr/bin/pi", True, True, True, "cheap/worker", "cheap/fast")
        with tempfile.TemporaryDirectory() as td:
            old_s, old_l, old_sess = job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR
            try:
                job_store.STATE_DIR = pathlib.Path(td) / "state"
                job_store.LOG_DIR = pathlib.Path(td) / "logs"
                job_store.SESSION_DIR = pathlib.Path(td) / "sessions"
                exc = subprocess.TimeoutExpired(["pi"], 90, output=raw_ndjson, stderr="")
                with (
                    mock.patch.object(runner, "resolve_backend", return_value=fake_pi),
                    mock.patch.object(runner, "_run_subprocess_pgkill", side_effect=exc),
                ):
                    res = offload.run_offload("inspect", scene="research", cwd=td, timeout=90)
                self.assertFalse(res.ok)
                self.assertTrue(res.timed_out)
                self.assertIn("after WRAP_UP_NOW", res.text)
                self.assertIn("slowest turn 33.5s", res.text)
            finally:
                job_store.STATE_DIR, job_store.LOG_DIR, job_store.SESSION_DIR = old_s, old_l, old_sess


if __name__ == "__main__":
    unittest.main()
