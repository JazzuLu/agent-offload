#!/usr/bin/env python3
"""AST-enforced architecture gates for agent-offload (#38).

Prevents circular `import offload` regressions, enforces leaf-module boundaries,
blocks false-green `patch.object(offload, ...)` test patches, and verifies
single-source-of-truth MCP snippet generation.
"""

from __future__ import annotations

import ast
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
TESTS_DIR = ROOT / "tests"
sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import job_store  # noqa: E402
import ui  # noqa: E402

LEAF_MODULES = frozenset({
    "acp_client.py",
    "api_client.py",
    "audit.py",
    "auto_upgrade.py",
    "away_notify.py",
    "backends.py",
    "budget.py",
    "build_mcpb.py",
    "build_registry.py",
    "sync_docs_ssot.py",
    "catalog.py",
    "catalog_sync.py",
    "fingerprint_store.py",
    "guard_policy.py",
    "handoff.py",
    "host_compiler.py",
    "i18n.py",
    "job_store.py",
    "peer_offload.py",
    "platform_io.py",
    "plugin_devkit.py",
    "plugin_dispatch.py",
    "sync_ratings.py",
    "plugin_registry.py",
    "plugin_rpc.py",
    "prompt_cache.py",
    "role_pool.py",
    "routing_attribution.py",
    "routing_health.py",
    "routing_optimizer.py",
    "routing_scores.py",
    "routing_slos.py",
    "routing_tune.py",
    "scenes.py",
    "session_hygiene.py",
    "setup_wizard.py",
    "snapshot.py",
    "stream_parser.py",
    "trust.py",
    "ui_auth.py",
    "ui_control.py",
    "ui_polish.py",
    "ui_template.py",
    "ui_workbench.py",
    "uninstaller.py",
    "update_check.py",
    "worktree.py",
})

RUNNER_MAX_BYTES = 130_000


def _collect_imported_modules(path: pathlib.Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((node.lineno, alias.name.split(".", 1)[0]))
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append((node.lineno, node.module.split(".", 1)[0]))
    return imports


class ArchitectureGateTests(unittest.TestCase):
    def test_zero_reverse_offload_imports_in_sibling_scripts(self) -> None:
        violations: list[str] = []
        for py in sorted(SCRIPTS_DIR.glob("*.py")):
            if py.name == "offload.py":
                continue
            for lineno, mod in _collect_imported_modules(py):
                if mod == "offload":
                    violations.append(f"scripts/{py.name}:{lineno} imports 'offload'")
        self.assertEqual(
            violations,
            [],
            "Reverse `import offload` detected in sibling modules:\n" + "\n".join(violations),
        )

    def test_leaf_modules_never_import_runner_or_jobs(self) -> None:
        violations: list[str] = []
        for fname in sorted(LEAF_MODULES):
            py = SCRIPTS_DIR / fname
            if not py.exists():
                continue
            for lineno, mod in _collect_imported_modules(py):
                if mod in ("runner", "jobs", "council", "mcp_server", "ui"):
                    violations.append(f"scripts/{fname}:{lineno} imports higher-layer '{mod}'")
        # runner.py itself must also stay free of `jobs` / `offload`
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "runner.py"):
            if mod in ("jobs", "offload", "mcp_server", "ui"):
                violations.append(f"scripts/runner.py:{lineno} imports '{mod}'")
        self.assertEqual(
            violations,
            [],
            "Layer boundary violation detected:\n" + "\n".join(violations),
        )

    def test_session_hygiene_strict_leaf_import_allowlist(self) -> None:
        """Issue #334: session_hygiene.py is a strict leaf allowed to import only platform_io."""
        sibling_stems = {p.stem for p in SCRIPTS_DIR.glob("*.py") if p.name != "session_hygiene.py"}
        allowed_local = {"platform_io"}
        bad = [
            f"scripts/session_hygiene.py:{ln} imports '{mod}'"
            for ln, mod in _collect_imported_modules(SCRIPTS_DIR / "session_hygiene.py")
            if mod in sibling_stems and mod not in allowed_local
        ]
        self.assertEqual(bad, [], "session_hygiene.py strict-leaf violation:\n" + "\n".join(bad))

    def test_host_compiler_strict_leaf_import_allowlist(self) -> None:
        allowed_local = {"backends", "guard_policy", "platform_io", "plugin_registry", "scenes"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "host_compiler.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/host_compiler.py:{lineno} imports disallowed sibling '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_update_check_leaf_allowlist_and_pre_tool_guard_exclusion(self) -> None:
        """Issue #82/#128 invariants: update_check & auto_upgrade are strict leaves and NEVER imported by pre_tool_guard."""
        allowed_local = {"backends", "platform_io"}
        allowed_upgrade = {"platform_io", "plugin_registry", "update_check"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "update_check.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/update_check.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "auto_upgrade.py"):
            if mod in sibling_mods and mod not in allowed_upgrade:
                violations.append(f"scripts/auto_upgrade.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "pre_tool_guard.py"):
            if mod in ("update_check", "auto_upgrade"):
                violations.append(f"scripts/pre_tool_guard.py:{lineno} MUST NOT import '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_catalog_sync_leaf_allowlist_and_pre_tool_guard_exclusion(self) -> None:
        """Issue #176: catalog_sync.py is a strict leaf (`platform_io` only) and NEVER imported by pre_tool_guard."""
        allowed_local = {"platform_io"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "catalog_sync.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/catalog_sync.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "pre_tool_guard.py"):
            if mod == "catalog_sync":
                violations.append(f"scripts/pre_tool_guard.py:{lineno} MUST NOT import 'catalog_sync'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_fingerprint_store_strict_leaf_and_pre_tool_guard_exclusion(self) -> None:
        """Issue #348: fingerprint_store.py is a strict leaf (platform_io only) and pre_tool_guard never imports diagnostic modules."""
        allowed_local = {"platform_io"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "fingerprint_store.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/fingerprint_store.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "pre_tool_guard.py"):
            if mod in ("fingerprint_store", "diagnostic_runner"):
                violations.append(f"scripts/pre_tool_guard.py:{lineno} MUST NOT import '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_guard_policy_strict_leaf_import_allowlist(self) -> None:
        """Issue #173: guard_policy.py is a strict leaf allowed to import only platform_io."""
        allowed_local = {"platform_io"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "guard_policy.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/guard_policy.py:{lineno} imports disallowed sibling '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_routing_scores_strict_leaf_import_allowlist(self) -> None:
        """Issue #131/#296: routing_scores & routing_health keep strict leaf allowlists."""
        allowed_local = {"catalog", "platform_io"}
        allowed_health = {"platform_io", "routing_scores"}
        allowed_optimizer = {
            "backends",
            "catalog",
            "guard_policy",
            "i18n",
            "platform_io",
            "role_pool",
            "routing_attribution",
            "routing_health",
            "routing_scores",
            "routing_slos",
        }
        allowed_attribution = {
            "catalog",
            "fingerprint_store",
            "plugin_registry",
            "role_pool",
            "routing_health",
            "routing_scores",
            "routing_slos",
        }
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "routing_scores.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/routing_scores.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "routing_health.py"):
            if mod in sibling_mods and mod not in allowed_health:
                violations.append(f"scripts/routing_health.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "routing_optimizer.py"):
            if mod in sibling_mods and mod not in allowed_optimizer:
                violations.append(f"scripts/routing_optimizer.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "routing_attribution.py"):
            if mod in sibling_mods and mod not in allowed_attribution:
                violations.append(f"scripts/routing_attribution.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "audit.py"):
            if mod == "routing_attribution":
                violations.append(f"scripts/audit.py:{lineno} MUST NOT import 'routing_attribution'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "pre_tool_guard.py"):
            if mod in ("routing_optimizer", "routing_attribution"):
                violations.append(f"scripts/pre_tool_guard.py:{lineno} MUST NOT import '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_prompt_cache_strict_leaf_import_allowlist(self) -> None:
        """Issue #162: prompt_cache.py is a strict leaf allowed to import only platform_io & snapshot."""
        allowed_local = {"platform_io", "snapshot"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "prompt_cache.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/prompt_cache.py:{lineno} imports disallowed sibling '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_ui_auth_strict_leaf_and_pre_tool_guard_exclusion(self) -> None:
        """Issue #308: ui_auth.py is a strict leaf (platform_io only) and NEVER imported by pre_tool_guard."""
        allowed_local = {"platform_io"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "ui_auth.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/ui_auth.py:{lineno} imports disallowed sibling '{mod}'")
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "pre_tool_guard.py"):
            if mod in ("ui", "ui_auth", "ui_control", "ui_snapshot", "ui_template", "ui_workbench", "peer_offload", "ui_polish"):
                violations.append(f"scripts/pre_tool_guard.py:{lineno} MUST NOT import '{mod}'")
        allowed_peer = {"api_client", "backends", "catalog", "platform_io", "ui_auth"}
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "peer_offload.py"):
            if mod in sibling_mods and mod not in allowed_peer:
                violations.append(f"scripts/peer_offload.py:{lineno} imports disallowed sibling '{mod}'")
        allowed_polish = {
            "audit",
            "backends",
            "budget",
            "guard_policy",
            "host_compiler",
            "job_store",
            "platform_io",
            "routing_attribution",
            "routing_optimizer",
            "ui_auth",
            "ui_control",
        }
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "ui_polish.py"):
            if mod in sibling_mods and mod not in allowed_polish:
                violations.append(f"scripts/ui_polish.py:{lineno} imports disallowed sibling '{mod}'")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_plugin_registry_strict_leaf_and_pre_tool_guard_ast_ban(self) -> None:
        """Issue #207: plugin_registry.py imports ONLY platform_io; pre_tool_guard.py MUST NEVER import plugin_registry or plugin_rpc (top-level or function-level AST)."""
        allowed_local = {"platform_io"}
        sibling_mods = {py.stem for py in SCRIPTS_DIR.glob("*.py")}
        violations: list[str] = []
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "plugin_registry.py"):
            if mod in sibling_mods and mod not in allowed_local:
                violations.append(f"scripts/plugin_registry.py:{lineno} imports disallowed sibling '{mod}'")
        # True full-AST walk over pre_tool_guard.py (catches both top-level and function-local imports)
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "pre_tool_guard.py"):
            if mod in ("plugin_registry", "plugin_rpc", "plugin_devkit", "build_registry", "sync_ratings"):
                violations.append(
                    f"scripts/pre_tool_guard.py:{lineno} MUST NOT import '{mod}' on hook hot path"
                )
        for lineno, mod in _collect_imported_modules(SCRIPTS_DIR / "build_registry.py"):
            if mod in sibling_mods and mod not in {"platform_io", "plugin_registry"}:
                violations.append(f"scripts/build_registry.py:{lineno} imports disallowed sibling '{mod}'")
        # Issue #214: plugin_rpc.py is a strict leaf (`platform_io` only, ZERO handoff/plugin_registry imports)
        rpc_path = SCRIPTS_DIR / "plugin_rpc.py"
        if rpc_path.exists():
            for lineno, mod in _collect_imported_modules(rpc_path):
                if mod in sibling_mods and mod not in {"platform_io"}:
                    violations.append(f"scripts/plugin_rpc.py:{lineno} imports disallowed sibling '{mod}'")
        dk_path = SCRIPTS_DIR / "plugin_devkit.py"
        if dk_path.exists():
            for lineno, mod in _collect_imported_modules(dk_path):
                if mod in sibling_mods and mod not in {"platform_io", "plugin_registry", "plugin_rpc"}:
                    violations.append(f"scripts/plugin_devkit.py:{lineno} imports disallowed sibling '{mod}'")
        sr_path = SCRIPTS_DIR / "sync_ratings.py"
        if sr_path.exists():
            for lineno, mod in _collect_imported_modules(sr_path):
                if mod in sibling_mods:
                    violations.append(f"scripts/sync_ratings.py:{lineno} MUST stay pure stdlib (found '{mod}')")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_pre_tool_guard_lazy_backends_import(self) -> None:
        """Issue #130: pre_tool_guard must not eagerly import heavy `backends`/`api_client` on startup."""
        import subprocess

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    f"import sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
                    "import pre_tool_guard; "
                    "bad = [m for m in ('backends', 'api_client', 'host_compiler', 'plugin_registry') if m in sys.modules]; "
                    "assert not bad, f'Eagerly imported heavy modules: {bad}'"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

    def test_zero_stale_patch_object_offload_in_tests(self) -> None:
        violations: list[str] = []
        for py in sorted(TESTS_DIR.glob("*.py")):
            if py.name == "test_architecture.py":
                continue
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "object"
                    and node.args
                    and isinstance(node.args[0], ast.Name)
                    and node.args[0].id == "offload"
                ):
                    attr = node.args[1].value if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) else "?"
                    violations.append(f"tests/{py.name}:{node.lineno}: patch.object(offload, {attr!r})")
        self.assertEqual(
            violations,
            [],
            "Stale patch.object(offload, ...) found (patch the owning module instead):\n" + "\n".join(violations),
        )

    def test_shared_mcp_snippet_generator_single_source_of_truth(self) -> None:
        canonical = backends.generate_mcp_snippets(job_store.PLUGIN_ROOT)
        ui_sn = ui._mcp_snippets()
        for key in ("antigravity", "claude_code", "codex", "claude_code_hook", "cursor", "cursor_hook"):
            self.assertEqual(ui_sn[key], canonical[key], f"Snippet mismatch for {key}")
        ui_src = (SCRIPTS_DIR / "ui.py").read_text(encoding="utf-8")
        self.assertNotIn('"mcpServers"', ui_src, "ui.py should delegate MCP snippets to backends.generate_mcp_snippets")

    def test_platform_io_is_pure_stdlib_and_centralizes_posix_primitives(self) -> None:
        sibling_names = {py.stem for py in SCRIPTS_DIR.glob("*.py") if py.name != "platform_io.py"}
        pio_imports = _collect_imported_modules(SCRIPTS_DIR / "platform_io.py")
        bad_pio = [f"scripts/platform_io.py:{ln} imports sibling '{mod}'" for ln, mod in pio_imports if mod in sibling_names]
        self.assertEqual(bad_pio, [], "platform_io.py must have zero sibling imports:\n" + "\n".join(bad_pio))

        leaked: list[str] = []
        for py in sorted(SCRIPTS_DIR.glob("*.py")):
            if py.name == "platform_io.py":
                continue
            for ln, mod in _collect_imported_modules(py):
                if mod in ("selectors", "fcntl", "msvcrt"):
                    leaked.append(f"scripts/{py.name}:{ln} imports '{mod}' directly (use platform_io)")
        self.assertEqual(leaked, [], "Platform-specific I/O imports leaked outside platform_io.py:\n" + "\n".join(leaked))


    def test_runner_module_size_budget(self) -> None:
        """Issue #114 guard: keep scripts/runner.py decomposed below RUNNER_MAX_BYTES."""
        runner_path = SCRIPTS_DIR / "runner.py"
        runner_size = runner_path.stat().st_size
        self.assertLessEqual(
            runner_size,
            RUNNER_MAX_BYTES,
            f"scripts/runner.py grew to {runner_size} bytes (budget <= {RUNNER_MAX_BYTES}); "
            "extract cohesive helpers into leaf modules (stream_parser.py, setup_wizard.py, worktree.py).",
        )
        imported = {mod for _, mod in _collect_imported_modules(runner_path)}
        for expected_leaf in ("stream_parser", "setup_wizard", "worktree"):
            self.assertIn(expected_leaf, imported, f"runner.py must delegate to extracted leaf '{expected_leaf}'")

    def test_agents_md_receipt_and_direct_tag_regression_contract(self) -> None:
        """Issue #161 regression gate: standing rules MUST mandate receipt/direct-tag in every non-trivial reply."""
        import json

        agents_md = (ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(
            len(agents_md),
            2200,
            f"rules/AGENTS.md exceeded 2200-char standing budget ({len(agents_md)} chars)",
        )
        low = agents_md.lower()
        self.assertIn("⚡ ao:", low, "rules/AGENTS.md must require surfacing the verbatim `⚡ AO:` receipt")
        self.assertIn("[l0|l1|l2|l3|g]", low, "rules/AGENTS.md must mandate direct-step `[L0|L1|L2|L3|G]` tags")
        self.assertTrue(
            "every non-trivial reply" in low or "every reply" in low,
            "rules/AGENTS.md must explicitly mandate the receipt/tag tail in every (non-trivial) reply",
        )
        self.assertTrue(
            "always" in low or "never omit" in low,
            "rules/AGENTS.md receipt rule must use mandatory wording (ALWAYS / never omit)",
        )

        # Validate hook manifests structurally (matcher + pre_tool_guard command)
        hook_expectations = {
            ROOT / "hooks.json": ("agent-offload-guards", "PreToolUse", "run_command"),
            ROOT / "hooks" / "antigravity.json": ("agent-offload-guards", "PreToolUse", "run_command"),
            ROOT / "hooks" / "claude-code.json": ("hooks", "PreToolUse", "Bash"),
            ROOT / "hooks" / "cursor.json": ("hooks", "preToolUse", "Shell"),
        }
        for path, (top_key, event_key, expected_shell_tool) in hook_expectations.items():
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn(top_key, data, f"{path.name} missing top key {top_key}")
            entries = data[top_key].get(event_key)
            self.assertIsInstance(entries, list, f"{path.name} {event_key} must be a list")
            matched_shell = False
            invokes_guard = False
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                matcher_parts = [p.strip() for p in str(entry.get("matcher") or "").split("|") if p.strip()]
                if expected_shell_tool in matcher_parts:
                    matched_shell = True
                if "pre_tool_guard.py" in str(entry.get("command") or ""):
                    invokes_guard = True
                for sub in entry.get("hooks") or []:
                    if isinstance(sub, dict) and "pre_tool_guard.py" in str(sub.get("command") or ""):
                        invokes_guard = True
            self.assertTrue(matched_shell, f"{path.name} {event_key} matcher must cover {expected_shell_tool}")
            self.assertTrue(invokes_guard, f"{path.name} {event_key} must invoke pre_tool_guard.py")


if __name__ == "__main__":
    unittest.main()
