#!/usr/bin/env python3
"""Unified multi-host PreToolUse guard for agent-offload.

Supports Antigravity (`toolCall` camelCase), Claude Code (`tool_name`/`tool_input` snake_case),
Codex (`Bash`/`shell`/`apply_patch`), and Cursor (`preToolUse`/`subagentStart`/`subagentStop`)
in one zero-dependency script.

Balanced Mode (default):
- Blocks accidental inherit-model subagent calls (`invoke_subagent` / Claude Code `Agent`/`Task`).
- Soft-nudges (1-time, bucketed with burst-ack) on unsliced or wide-sliced (>120 lines / unbounded)
  large files, rapid multi-file reads, or multi-file edits — with separate prose (`.md/.markdown/.mdx/.rst`)
  and code/log (`.py`/`.txt`) budgets so high-density primary prose reads do not falsely trip code context-rot limits.
- Respects standalone user-owned `guard_policy.json` (`offload.py policy`) and
  `AGENT_OFFLOAD_GUARD_PROFILE` without ever weakening subagent, credential, or strict blocks.
- Auto-relaxes for 10m after recent offload read/write failures so Brain can take over cleanly.

Strict Lead Mode (opt-in via AGENT_OFFLOAD_STRICT=1 or strict flag):
- Hard-blocks direct edits/writes and mutating shell commands (blocks shell metacharacter bypasses).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pathlib
import re
import shlex
import sys
import time
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit  # noqa: E402
import guard_policy  # noqa: E402
import platform_io  # noqa: E402

_DEFAULT_ROOT = platform_io.default_state_root()
STATE_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_STATE_DIR", str(_DEFAULT_ROOT / "state")))
LOG_DIR_STR = str(pathlib.Path(os.environ.get("AGENT_OFFLOAD_LOG_DIR", str(_DEFAULT_ROOT / "logs"))))
LARGE_FILE_BYTES = 40_000
LARGE_PROSE_BYTES = 80_000
PROSE_PROFILE_LARGE_BYTES = 160_000
SMALL_TRACKED_BYTES = 4_000
SLICED_EXEMPT_LINES = 120
SLICE_EXACT_SCAN_MAX_BYTES = 262_144
SLICE_SAMPLE_BYTES = 8_192
SLICE_DEFAULT_BYTES_PER_LINE = 64
BURST_TOTAL_BYTES = 25_000
BURST_WINDOW_SEC = 90
BURST_THRESHOLD = 4
PROSE_BURST_TOTAL_BYTES = 120_000
PROSE_BURST_THRESHOLD = 10
EDIT_BURST_WINDOW_SEC = 120
EDIT_BURST_DISTINCT_FILES = 3
PROSE_EDIT_BURST_DISTINCT_FILES = 6
SHELL_BURST_WINDOW_SEC = 600
SHELL_EXPLORE_THRESHOLD = 4
SHELL_TEST_THRESHOLD = 3
L0_DRIFT_WINDOW_SEC = 900
L0_DRIFT_DISTINCT_FILES = 4
L0_DRIFT_CUMULATIVE_LINES = 40
FAILURE_COOLDOWN_SEC = 600

EXEMPT_BASENAMES = {"SKILL.md", "AGENTS.md", "GEMINI.md", "CLAUDE.md", "plugin.json", "hooks.json", "mcp_config.json"}
EXEMPT_PATH_FRAGMENTS = ("/.gemini/", "/.agents/", "/.pi/", "/agent-offload/logs/", LOG_DIR_STR.replace("\\", "/"))
# Structured prose documents only in default balanced mode; `.txt` and content sidecar
# formats (`.json`/`.jsonl`/`.yaml`/`.html`...) join the prose bucket only under `prose` profile,
# while executable scripts (`.py`/`.ts`/`.js`/`.mjs`/`.sh`...) always stay in the code bucket.
PROSE_SUFFIXES = {".md", ".markdown", ".mdx", ".rst"}
PROSE_PROFILE_EXTRA_SUFFIXES = {".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".html", ".css"}
_NON_PROSE_LOCKFILES = {"package-lock.json", "pnpm-lock.yaml", "composer.lock", "npm-shrinkwrap.json"}
MEDIA_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic", ".tiff",
    ".pdf", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".mp4", ".mov", ".webm", ".mkv",
}

STRICT_SAFE_CMD_RE = re.compile(
    r"^\s*(?:"
    r"git\s+(?:status|diff|log|branch|show)\b|"
    r"ls\b|pwd\b|wc\b|head\b|tail\b|cat\b|rg\b|grep\b|find\b|"
    r"dir\b|where\b|findstr\b|type\b|Get-ChildItem\b|Get-Location\b|Select-String\b"
    r")",
    re.IGNORECASE,
)
_STRICT_FLAG_NAME_RE = re.compile(r"^strict_[A-Za-z0-9_-]+\.flag$")
STRICT_FORBIDDEN_CMD_RE = re.compile(r"[\n\r|&;><`]|\$\(")
STRICT_FORBIDDEN_FIND_RE = re.compile(r"\bfind\b.*\s(?:-(?:delete|exec|execdir|ok|okdir|fprint0?|fprintf|fls))\b")
STRICT_FORBIDDEN_GIT_BRANCH_RE = re.compile(
    r"\bgit\b(?:\s+[^\s]+)*\s+branch\b[^\n;&|]*\s(?:-[a-zA-Z]*[dDmMcCfu][a-zA-Z]*\b|--(?:delete|move|copy|force|set-upstream-to|unset-upstream|edit-description)\b)",
    re.IGNORECASE,
)
STRICT_FORBIDDEN_ARG_RE = re.compile(
    r"(?:^|\s)(?:--pre(?:-glob)?(?:=|\s|$)|--output(?:=|\s|$)|--ext-diff\b|-o(?:\s|$))"
)
_REAL_OFFLOAD_SCRIPT = pathlib.Path(__file__).resolve().with_name("offload.py")
_PYTHON_BIN_NAME_RE = re.compile(r"^(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?$", re.IGNORECASE)
_PY_LAUNCHER_VER_RE = re.compile(r"^-3(?:\.\d+)?$")
PATCH_FILE_RE = re.compile(r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s*(.+?)\s*$", re.MULTILINE)
CLAUDE_CODE_TOOLS = {"Read", "Edit", "MultiEdit", "Write", "Bash", "Agent", "Task"}
CODEX_TOOLS = {"apply_patch", "shell", "exec_command", "shell_command", "spawn_agent", "subagent"}
ALLOWED_SUBAGENT_MODELS = set(guard_policy.ALLOWED_SUBAGENT_MODELS)
EXPLORE_SUBAGENT_TYPES = {"research", "explore", "search", "explorer"}
_EXPLORE_SUBAGENT_RE = re.compile(r"\b(?:research|researcher|explore|explorer|search)\b", re.IGNORECASE)
CURSOR_TOOLS = {"Shell", "StrReplace"}
CURSOR_EVENTS = {"preToolUse", "subagentStart", "subagentStop", "beforeReadFile", "beforeShellExecution", "postToolUse", "afterFileEdit"}
SUBAGENT_START_EVENTS = {"subagentStart", "SubagentStart"}
SUBAGENT_STOP_EVENTS = {"subagentStop", "SubagentStop"}
POST_TOOL_EVENTS = {"PostToolUse", "postToolUse", "afterFileEdit"}
SUBAGENT_LEASE_TTL_SEC = 1800
EXEC_PENDING_TTL_SEC = 60.0
NATIVE_REVIEW_MAX_ROUNDS = 2
NATIVE_ROUNDS_WINDOW_SEC = 7200

_EXEC_SCOPE_HEADER_RE = re.compile(
    r"^\s*(?:[-*]\s*|\#{1,3}\s*)?(?:\*\*)?(?:owned|allowed|target|scope)\s+files(?:\*\*)?\s*[:：]\s*(.*)$",
    re.IGNORECASE,
)
_EXEC_SECTION_STOP_RE = re.compile(
    r"^\s*(?:\#{1,3}\s+|\*\*)?(?:goal|constraints?|rules?|verify|verification|acceptance|notes?|context|instructions?)\b.*[:：]",
    re.IGNORECASE,
)
_EXEC_DANGEROUS_SHELL_RE = re.compile(
    r"(?:<<|\$\(|`|\r|\n|<\(|>\(|"
    r"(?:^|[\s;|&])(?:rm|mv|cp|chmod|chown|ln|dd|truncate|install|tee|curl|wget|brew)\b|"
    r"(?:^|[\s;|&])(?:sed|perl)\s+[^\n]*-i\b|"
    r"(?:^|[\s;|&])git\s+(?:-[A-Za-z]\s+\S+\s+)*(?:push|commit|reset|checkout|clean|apply|rebase|merge|cherry-pick|revert|am|add|rm|mv)\b|"
    r"(?:^|[\s;|&])(?:npm|pnpm|yarn)\s+(?:publish|install|add|remove|uninstall)\b|"
    r"(?:^|[\s;|&])gh\s+pr\s+merge\b|"
    r"(?:^|[\s;|&])(?:pip|pip3|uv\s+pip)\s+(?:install|uninstall)\b|"
    r"(?:^|[\s;|&])(?:node|deno|bun)\s+[^\n]*(?:-e|--eval)\b)",
    re.IGNORECASE,
)
_EXEC_REDIRECT_RE = re.compile(
    r"(?:&>>?|1>>?|(?<![12&])>>?)(?!&\s*[12]\b)(?!\s*/dev/null\b)"
)
_EXEC_SENSITIVE_PARTS = frozenset({
    ".git",
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
    ".docker",
})
_EXEC_SENSITIVE_BASENAMES = frozenset({
    ".env",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "credentials.json",
})
_EXEC_FORBIDDEN_VERIFY_FLAGS = frozenset({
    "-c",
    "-e",
    "--eval",
    "--fix",
    "--fix-only",
    "--unsafe-fixes",
    "--write",
    "-i",
    "--in-place",
    "-o",
    "--output",
    "--output-file",
    "--junitxml",
    "--html",
    "--cache-file",
})
_EXEC_SHELL_WRAPPERS = frozenset({"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"})
_EXEC_DANGEROUS_ENV_VARS = frozenset({
    "ld_preload",
    "ld_library_path",
    "dyld_insert_libraries",
    "node_options",
    "pythonstartup",
    "pythonpath",
    "bash_env",
    "env",
    "rubyopt",
    "perl5opt",
    "git_ssh_command",
    "git_editor",
    "git_pager",
    "core_editor",
})

# Cheap & flagship model regexes delegated to unified single-source `guard_policy.py` (#173).
_CHEAP_MODEL_TOKEN_RE = guard_policy._CHEAP_SUBAGENT_TOKEN_RE
_FLAGSHIP_MODEL_TOKEN_RE = guard_policy._HARD_FLAGSHIP_RE


def _extract_patch_paths(patch_text: str) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for match in PATCH_FILE_RE.finditer(patch_text or ""):
        p = match.group(1).strip()
        if p and p not in seen:
            seen.add(p)
            paths.append(p)
    return paths


def _extract_declared_files_list(raw_input: dict[str, Any], payload: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for container in (raw_input, payload):
        if not isinstance(container, dict):
            continue
        for key in ("files", "allowed_files", "owned_files"):
            val = container.get(key)
            if isinstance(val, list):
                for item in val:
                    s = str(item or "").strip()
                    if s and s not in out:
                        out.append(s)
            elif isinstance(val, str) and val.strip():
                for part in re.split(r"[,;\n]+", val):
                    s = part.strip().strip("`\"'")
                    if s and s not in out:
                        out.append(s)
    return out


def _extract_multiedit_paths(raw_input: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for top_key in ("file_path", "path", "target_file", "TargetFile", "Path"):
        top_val = str(raw_input.get(top_key) or "").strip()
        if top_val and top_val not in seen:
            seen.add(top_val)
            paths.append(top_val)
    edits = raw_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if not isinstance(item, dict):
                continue
            for k in ("file_path", "path", "target_file", "TargetFile", "Path"):
                v = str(item.get(k) or "").strip()
                if v and v not in seen:
                    seen.add(v)
                    paths.append(v)
                    break
    return paths


def _stringify_command(cmd: Any) -> str:
    if isinstance(cmd, list):
        return " ".join(str(x) for x in cmd)
    return str(cmd or "")


def _parse_positive_int(val: Any) -> int | None:
    """Parse a positive integer (>= 1); reject bools, floats, negatives, and non-numeric strings."""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val >= 1 else None
    if isinstance(val, str):
        s = val.strip()
        if s.isascii() and s.isdigit():
            parsed = int(s)
            return parsed if parsed >= 1 else None
    return None


def _parse_offset_start(val: Any) -> int | None:
    """Parse a 1-based line offset (normalizing 0 -> 1); reject invalid values."""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        if val == 0:
            return 1
        return val if val >= 1 else None
    if isinstance(val, str):
        s = val.strip()
        if s.isascii() and s.isdigit():
            parsed = int(s)
            return 1 if parsed == 0 else parsed
    return None


def _apply_slice_fields(canon: dict[str, Any], raw_input: dict[str, Any], *, prefer_end_line: bool) -> None:
    """Normalize StartLine/EndLine or offset/limit into canonical inclusive 1-based StartLine/EndLine."""
    use_start_line = prefer_end_line and raw_input.get("StartLine") is not None
    raw_start = raw_input.get("StartLine") if use_start_line else raw_input.get("offset")
    start_line = _parse_positive_int(raw_start) if use_start_line else _parse_offset_start(raw_start)
    invalid_start = raw_start is not None and start_line is None
    if start_line is not None:
        canon["StartLine"] = start_line
    elif invalid_start:
        canon["StartLine"] = raw_start

    if prefer_end_line and raw_input.get("EndLine") is not None:
        end_line = _parse_positive_int(raw_input.get("EndLine"))
        canon["EndLine"] = end_line if end_line is not None else raw_input.get("EndLine")
    elif raw_input.get("limit") is not None and not invalid_start:
        limit = _parse_positive_int(raw_input.get("limit"))
        if limit is not None:
            canon["EndLine"] = (start_line or 1) + limit - 1
        else:
            canon["EndLine"] = raw_input.get("limit")


def _attach_cwd(args: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    raw_cwd = payload.get("cwd") or payload.get("workspace") or ""
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        out = dict(args)
        out["_cwd"] = raw_cwd.strip()
        return out
    return args


def normalize_payload(payload: dict[str, Any]) -> tuple[str, str, dict[str, Any], str]:
    """Normalize Antigravity, Claude Code, and Codex hook payloads into canonical form.

    Returns ``(host, canonical_tool, canonical_args, session_key)``.
    """
    if not isinstance(payload, dict):
        return "antigravity", "", {}, "default"

    # 1. Antigravity native camelCase shape: {"toolCall": {"name": ..., "args": ...}, "conversationId": ...}
    if isinstance(payload.get("toolCall"), dict):
        tc = payload["toolCall"]
        name = str(tc.get("name") or "")
        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        conv_id = str(payload.get("conversationId") or "default")
        return "antigravity", name, _attach_cwd(args, payload), conv_id

    # 2. Claude Code / Codex / Cursor snake_case or tool/input shapes
    raw_name = str(payload.get("tool_name") or payload.get("tool") or payload.get("name") or "")
    raw_input = payload.get("tool_input")
    if not isinstance(raw_input, dict):
        raw_input = payload.get("input")
    if not isinstance(raw_input, dict):
        raw_input = payload.get("arguments")
    if isinstance(raw_input, str):
        try:
            parsed_args = json.loads(raw_input)
            raw_input = parsed_args if isinstance(parsed_args, dict) else {"patch": raw_input}
        except Exception:
            raw_input = {"patch": raw_input}
    if not isinstance(raw_input, dict):
        raw_input = {}

    hook_event = str(payload.get("hook_event_name") or "")
    raw_host = str(payload.get("host") or "").strip().lower()
    if raw_host in ("cursor", "codex", "claude-code", "antigravity"):
        host = raw_host
    else:
        is_codex_hint = (
            raw_name in CODEX_TOOLS
            or (
                not payload.get("hook_event_name")
                and bool(payload.get("thread_id") or payload.get("turn_id"))
            )
        )
        is_cursor = (
            "cursor_version" in payload
            or hook_event in CURSOR_EVENTS
            or raw_name in CURSOR_TOOLS
            or (
                "conversation_id" in payload
                and not payload.get("session_id")
                and not is_codex_hint
            )
        )
        if is_cursor:
            host = "cursor"
        elif is_codex_hint:
            host = "codex"
        else:
            host = "claude-code"
    session_key = str(
        payload.get("session_id")
        or payload.get("conversation_id")
        or payload.get("conversationId")
        or payload.get("thread_id")
        or payload.get("generation_id")
        or "default"
    )

    # Cursor lifecycle / pre-event hooks (cleanly canonicalized before tool-name mapping)
    if hook_event == "beforeReadFile":
        canon: dict[str, Any] = {
            "Path": str(
                raw_input.get("file_path")
                or raw_input.get("path")
                or raw_input.get("target_file")
                or payload.get("file_path")
                or payload.get("path")
                or payload.get("target_file")
                or ""
            )
        }
        _apply_slice_fields(canon, raw_input, prefer_end_line=False)
        return host, "read_file", _attach_cwd(canon, payload), session_key

    if hook_event == "beforeShellExecution":
        cmd = _stringify_command(raw_input.get("command") or raw_input.get("cmd") or payload.get("command"))
        return host, "run_command", _attach_cwd({"CommandLine": cmd}, payload), session_key

    if hook_event in SUBAGENT_START_EVENTS:
        agent_id_raw = (
            payload.get("agent_id")
            or payload.get("subagent_id")
            or raw_input.get("agent_id")
            or raw_input.get("subagent_id")
        )
        canon = {
            "_agent_id": str(agent_id_raw or ""),
            "Model": str(raw_input.get("model") or raw_input.get("Model") or payload.get("model") or payload.get("Model") or ""),
            "Prompt": str(
                raw_input.get("prompt")
                or raw_input.get("Prompt")
                or raw_input.get("message")
                or raw_input.get("task")
                or raw_input.get("description")
                or payload.get("prompt")
                or payload.get("message")
                or payload.get("task")
                or payload.get("description")
                or ""
            ),
            "SubagentType": str(
                raw_input.get("subagent_type")
                or raw_input.get("agent_type")
                or raw_input.get("TypeName")
                or raw_input.get("type")
                or payload.get("subagent_type")
                or payload.get("agent_type")
                or payload.get("TypeName")
                or payload.get("type")
                or ""
            ),
            "Role": str(raw_input.get("role") or raw_input.get("Role") or payload.get("role") or payload.get("Role") or ""),
            "_declared_files": _extract_declared_files_list(raw_input, payload),
        }
        return host, "_subagent_start", _attach_cwd(canon, payload), session_key

    if hook_event in SUBAGENT_STOP_EVENTS:
        agent_id_raw = (
            payload.get("agent_id")
            or payload.get("subagent_id")
            or raw_input.get("agent_id")
            or raw_input.get("subagent_id")
        )
        return host, "_subagent_stop", _attach_cwd({"_agent_id": str(agent_id_raw or "")}, payload), session_key

    if hook_event in POST_TOOL_EVENTS:
        agent_id_raw = (
            payload.get("agent_id")
            or payload.get("subagent_id")
            or raw_input.get("agent_id")
            or raw_input.get("subagent_id")
        )
        post_paths = _extract_multiedit_paths(raw_input)
        if not post_paths:
            for k in ("file_path", "path", "target_file"):
                v = str(payload.get(k) or "").strip()
                if v:
                    post_paths.append(v)
                    break
        if raw_name == "apply_patch":
            patch_text = str(raw_input.get("patch") or raw_input.get("input") or raw_input.get("content") or "")
            for p in _extract_patch_paths(patch_text):
                if p not in post_paths:
                    post_paths.append(p)
        canon_post = {
            "_agent_id": str(agent_id_raw or ""),
            "_tool_name": str(raw_name or ""),
            "Path": post_paths[0] if post_paths else "",
            "_paths": post_paths,
        }
        return host, "_post_tool_audit", _attach_cwd(canon_post, payload), session_key

    if raw_name == "Read":
        canon = {"Path": str(raw_input.get("file_path") or raw_input.get("path") or raw_input.get("target_file") or "")}
        _apply_slice_fields(canon, raw_input, prefer_end_line=False)
        return host, "read_file", _attach_cwd(canon, payload), session_key

    if raw_name in ("Edit", "MultiEdit", "StrReplace"):
        edit_paths = _extract_multiedit_paths(raw_input)
        canon = {
            "Path": edit_paths[0] if edit_paths else "",
            "_paths": edit_paths,
            "_changed_lines": _estimate_edit_changed_lines(raw_input),
        }
        return host, "edit_file", _attach_cwd(canon, payload), session_key

    if raw_name == "Write":
        canon = {"Path": str(raw_input.get("file_path") or raw_input.get("path") or raw_input.get("target_file") or "")}
        canon["_changed_lines"] = _estimate_edit_changed_lines(raw_input)
        return host, "write_file", _attach_cwd(canon, payload), session_key

    if raw_name in ("Bash", "Shell", "shell", "exec_command", "shell_command"):
        raw_cmd = raw_input.get("command") or raw_input.get("cmd") or raw_input.get("CommandLine")
        cmd = _stringify_command(raw_cmd)
        canon_cmd: dict[str, Any] = {"CommandLine": cmd}
        if isinstance(raw_cmd, list):
            canon_cmd["_raw_argv"] = list(raw_cmd)
        return host, "run_command", _attach_cwd(canon_cmd, payload), session_key

    if raw_name in ("Agent", "Task", "spawn_agent", "subagent"):
        canon = {
            "Model": str(raw_input.get("model") or raw_input.get("Model") or ""),
            "Prompt": str(
                raw_input.get("prompt")
                or raw_input.get("Prompt")
                or raw_input.get("message")
                or raw_input.get("task")
                or raw_input.get("description")
                or ""
            ),
            "SubagentType": str(
                raw_input.get("subagent_type")
                or raw_input.get("agent_type")
                or raw_input.get("TypeName")
                or raw_input.get("type")
                or ""
            ),
            "Role": str(raw_input.get("role") or raw_input.get("Role") or raw_input.get("description") or ""),
            "_declared_files": _extract_declared_files_list(raw_input, payload),
        }
        return host, "invoke_subagent", _attach_cwd(canon, payload), session_key

    if raw_name == "apply_patch":
        patch_text = str(raw_input.get("patch") or raw_input.get("input") or raw_input.get("content") or "")
        paths = _extract_patch_paths(patch_text)
        explicit_path = str(raw_input.get("file_path") or raw_input.get("path") or "")
        if explicit_path and explicit_path not in paths:
            paths.insert(0, explicit_path)
        canon = {"Path": paths[0] if paths else "", "_paths": paths, "_changed_lines": _count_patch_changed_lines(patch_text)}
        patch_host = host if host in ("cursor", "claude-code", "codex") else "codex"
        return patch_host, "edit_file", _attach_cwd(canon, payload), session_key

    if raw_name == "read_file":
        canon = {
            "Path": str(raw_input.get("Path") or raw_input.get("file_path") or raw_input.get("path") or ""),
        }
        _apply_slice_fields(canon, raw_input, prefer_end_line=True)
        return host, "read_file", _attach_cwd(canon, payload), session_key

    return host, raw_name, _attach_cwd(raw_input, payload), session_key


def format_response(host: str, decision: str, reason: str = "", *, event_name: str = "PreToolUse") -> dict[str, Any]:
    """Render host-appropriate hook JSON output (PreToolUse, SubagentStop, PostToolUse)."""
    allow = decision == "allow"
    if host == "cursor":
        if allow:
            return {"permission": "allow"}
        return {"permission": "deny", "agent_message": reason, "user_message": reason}
    if host == "claude-code":
        if event_name in ("SubagentStop", "PostToolUse"):
            if allow:
                return {"decision": "approve"} if event_name == "SubagentStop" else {"continue": True}
            return {"decision": "block", "reason": reason}
        inner: dict[str, Any] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if allow else "deny",
        }
        if not allow and reason:
            inner["permissionDecisionReason"] = reason
        return {"hookSpecificOutput": inner}
    if allow:
        return {"decision": "allow"}
    return {"decision": "deny", "reason": reason}


def _line_count(text: Any) -> int:
    if not isinstance(text, str) or not text:
        return 0
    return len(text.splitlines())


def _count_patch_changed_lines(patch_text: str) -> int:
    if not patch_text:
        return 0
    count = 0
    for line in patch_text.splitlines():
        if line.startswith(("+++", "---", "@@", "***")):
            continue
        if line.startswith(("+", "-")):
            count += 1
    return count


def _estimate_edit_changed_lines(raw_input: dict[str, Any]) -> int:
    if not isinstance(raw_input, dict):
        return 0
    edits = raw_input.get("Edits") or raw_input.get("edits")
    if isinstance(edits, list) and edits:
        total = 0
        for item in edits:
            if isinstance(item, dict):
                old_s = item.get("Target") or item.get("old_string") or item.get("old_str") or ""
                new_s = item.get("Replacement") or item.get("new_string") or item.get("new_str") or ""
                total += max(_line_count(old_s), _line_count(new_s))
        if total > 0:
            return total
    old_s = raw_input.get("old_string") or raw_input.get("old_str") or raw_input.get("Target") or ""
    new_s = raw_input.get("new_string") or raw_input.get("new_str") or raw_input.get("Replacement") or ""
    if old_s or new_s:
        return max(_line_count(old_s), _line_count(new_s))
    content = raw_input.get("content") or raw_input.get("Content") or ""
    if isinstance(content, str) and content:
        return _line_count(content)
    return 1


_SHELL_EXPLORE_EXES: frozenset[str] = frozenset({
    "rg", "grep", "egrep", "fgrep", "find", "fd", "cat", "sed", "head", "tail", "awk", "wc",
    "get-content", "gc", "select-string", "sls",
    "type", "findstr", "more",
})
_SHELL_STATUS_EXES: frozenset[str] = frozenset({"ls", "pwd", "dir", "where", "which", "get-location"})
_SHELL_TEST_EXES: frozenset[str] = frozenset({"pytest", "vitest", "jest", "mocha", "nosetests"})
_SHELL_MUTATING_EXES: frozenset[str] = frozenset({"rm", "mv", "cp", "chmod", "chown", "mkdir", "rmdir", "touch", "tee", "del", "erase"})
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_PY_EXPLORE_READ_RE = re.compile(
    r"(?:\.read_text\s*\(|\.read_bytes\s*\(|\bopen\s*\(|\bglob\s*\(|\brglob\s*\(|\bwalk\s*\(|\bscandir\s*\(|\blistdir\s*\(|\bsplitlines\s*\()",
)
_PY_EXPLORE_MUTATE_RE = re.compile(
    r"(?:\.write_text\s*\(|\.write_bytes\s*\(|\bunlink\s*\(|\bmkdir\s*\(|\brmdir\s*\(|\btouch\s*\("
    r"|(?<!stdout)(?<!stderr)\.write(?:lines)?\s*\("
    r"|\bos\.(?:remove|unlink|rename|replace|makedirs|mkdir|rmdir|truncate|chmod|chown|system)\s*\("
    r"|\bshutil\.(?:rmtree|move|copy|copy2|copyfile|copytree)\s*\("
    r"|\bPath\([^)]*\)\.(?:replace|rename)\s*\("
    r"|\bopen\s*\([^,)]+,\s*['\"][rbtUxwa+]*[wax+][rbtUxwa+]*['\"]"
    r"|\bopen\s*\([^)]*,\s*mode\s*=\s*['\"][rbtUxwa+]*[wax+][rbtUxwa+]*['\"]"
    r"|\.open\s*\(\s*(?:mode\s*=\s*)?['\"][rbtUxwa+]*[wax+][rbtUxwa+]*['\"])",
)
_PY_SHORT_FLAGS_BEFORE_C = frozenset("BbdEhiIJOqRsSuv")


def _classify_python_inline_code(code: str) -> str:
    """Classify inline `python -c` / heredoc code as explore, mutating, or unknown."""
    body = str(code or "").strip()
    if not body:
        return "unknown"
    if _PY_EXPLORE_MUTATE_RE.search(body):
        return "mutating"
    if _PY_EXPLORE_READ_RE.search(body):
        return "explore"
    return "unknown"


def _extract_python_heredoc(cmd: str) -> tuple[str, str, str] | None:
    """Extract (header_line, heredoc_body, trailing_lines) for a multiline heredoc, or None."""
    norm = cmd.replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in norm:
        return None
    first_line, rest = norm.split("\n", 1)
    m = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", first_line)
    if not m:
        return None
    delim = m.group(1)
    lines = rest.split("\n")
    body_lines: list[str] = []
    trailing_lines: list[str] = []
    found_delim = False
    for idx, ln in enumerate(lines):
        if ln.strip() == delim:
            found_delim = True
            trailing_lines = lines[idx + 1 :]
            break
        body_lines.append(ln)
    body = "\n".join(body_lines)
    trailing = "\n".join(trailing_lines).strip() if found_delim else ""
    return first_line, body, trailing


def _extract_shell_wrapper_inner(toks: list[str]) -> str | None:
    """If `toks` is a shell wrapper (`bash -lc`, `env bash -ec`, `pwsh -Command`, `cmd /c`), return inner command string."""
    cur = list(toks)
    for _ in range(3):
        while cur and _ENV_ASSIGN_RE.match(cur[0]):
            cur = cur[1:]
        if not cur:
            return None
        base = cur[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if base == "env":
            rest = cur[1:]
            while rest and (rest[0].startswith("-") or _ENV_ASSIGN_RE.match(rest[0])):
                if rest[0] in ("-u", "--unset") and len(rest) >= 2:
                    rest = rest[2:]
                else:
                    rest = rest[1:]
            cur = rest
            continue
        if base == "time":
            rest = cur[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            cur = rest
            continue
        if base == "uv" and len(cur) >= 3 and cur[1].lower() == "run":
            rest = cur[2:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            cur = rest
            continue
        break

    if len(cur) < 3:
        return None
    base = cur[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    if base in ("bash", "sh", "zsh", "dash"):
        for idx in range(1, len(cur) - 1):
            flag = cur[idx]
            if flag == "--":
                break
            if flag.startswith("-") and not flag.startswith("--") and "c" in flag[1:]:
                return " ".join(cur[idx + 1 :])
    elif base in ("pwsh", "powershell"):
        for idx in range(1, len(cur) - 1):
            if cur[idx].lower() in ("-c", "-command"):
                return " ".join(cur[idx + 1 :])
    elif base == "cmd":
        for idx in range(1, len(cur) - 1):
            if cur[idx].lower() in ("/c", "/k"):
                return " ".join(cur[idx + 1 :])
    return None


def _split_shell_segments(cmd: str) -> list[str]:
    """Split a shell command string on unquoted &&, ||, ;, | operators."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if ch == "\\" and not in_single and i + 1 < n and not (platform_io.is_windows() or re.search(r"[A-Za-z]:\\", cmd)):
            buf.append(ch)
            buf.append(cmd[i + 1])
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if cmd[i : i + 2] in ("&&", "||"):
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 2
                continue
            if ch in (";", "|"):
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _unwrap_shell_tokens(tokens: list[str], *, depth: int = 0) -> list[str]:
    """Unwrap shell/env wrappers (bash -lc, sh -c, pwsh -Command, cmd /c, env, time, uv run) up to depth 2."""
    if not tokens or depth >= 2:
        return tokens
    toks = list(tokens)
    while toks and _ENV_ASSIGN_RE.match(toks[0]):
        toks = toks[1:]
    if not toks:
        return []
    exe = toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if exe.endswith(".exe"):
        exe_base = exe[:-4]
    else:
        exe_base = exe

    if exe_base == "env":
        rest = toks[1:]
        while rest and (rest[0].startswith("-") or _ENV_ASSIGN_RE.match(rest[0])):
            if rest[0] in ("-u", "--unset") and len(rest) >= 2:
                rest = rest[2:]
            else:
                rest = rest[1:]
        return _unwrap_shell_tokens(rest, depth=depth + 1)

    if exe_base == "time":
        rest = toks[1:]
        while rest and rest[0].startswith("-"):
            rest = rest[1:]
        return _unwrap_shell_tokens(rest, depth=depth + 1)

    if exe_base == "uv" and len(toks) >= 3 and toks[1].lower() == "run":
        rest = toks[2:]
        while rest and rest[0].startswith("-"):
            rest = rest[1:]
        return _unwrap_shell_tokens(rest, depth=depth + 1)

    if exe_base in ("bash", "sh", "zsh", "dash"):
        for idx in range(1, len(toks) - 1):
            flag = toks[idx]
            if flag.startswith("-") and not flag.startswith("--") and "c" in flag[1:]:
                inner = toks[idx + 1]
                try:
                    inner_toks = _split_guard_command(inner)
                except ValueError:
                    inner_toks = inner.split()
                return _unwrap_shell_tokens(inner_toks, depth=depth + 1)

    if exe_base in ("pwsh", "powershell"):
        for idx in range(1, len(toks) - 1):
            if toks[idx].lower() in ("-c", "-command"):
                inner = " ".join(toks[idx + 1 :])
                try:
                    inner_toks = _split_guard_command(inner)
                except ValueError:
                    inner_toks = inner.split()
                return _unwrap_shell_tokens(inner_toks, depth=depth + 1)

    if exe_base == "cmd":
        for idx in range(1, len(toks) - 1):
            if toks[idx].lower() in ("/c", "/k"):
                inner = " ".join(toks[idx + 1 :])
                try:
                    inner_toks = _split_guard_command(inner)
                except ValueError:
                    inner_toks = inner.split()
                return _unwrap_shell_tokens(inner_toks, depth=depth + 1)

    return toks


def _classify_single_segment(seg: str, raw_argv: list[str] | None = None) -> str:
    if raw_argv is not None:
        toks = [str(x) for x in raw_argv if str(x).strip()]
    else:
        try:
            toks = _split_guard_command(seg)
        except ValueError:
            toks = seg.split()
    toks = _unwrap_shell_tokens(toks, depth=0)
    if not toks:
        return "unknown"

    exe = toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    exe_base = exe[:-4] if exe.endswith(".exe") else exe

    # Safe offload invocation segment check
    if _PYTHON_BIN_NAME_RE.match(exe):
        for tok in toks[1:4]:
            if tok.startswith("-"):
                continue
            if tok.replace("\\", "/").endswith("offload.py"):
                return "offload"
            break
        # python -m pytest / python -m unittest
        for idx in range(1, len(toks) - 1):
            if toks[idx] == "-m" and toks[idx + 1].lower() in ("pytest", "unittest"):
                return "test"
        # python -c "<inline code>" (including -uc and attached -c'code') exploratory check (#161)
        idx = 1
        while idx < len(toks):
            flag = toks[idx]
            if flag in ("--", "-", "-m") or not flag.startswith("-"):
                break
            if flag in ("-W", "-X", "-Q") and idx + 1 < len(toks):
                idx += 2
                continue
            if flag.startswith("--") or len(flag) < 2:
                idx += 1
                continue
            body_flags = flag[1:]
            c_pos = body_flags.find("c")
            if c_pos != -1 and all(ch in _PY_SHORT_FLAGS_BEFORE_C for ch in body_flags[:c_pos]):
                if c_pos == len(body_flags) - 1:
                    if idx + 1 < len(toks):
                        return _classify_python_inline_code(toks[idx + 1])
                    break
                return _classify_python_inline_code(body_flags[c_pos + 1 :])
            idx += 1
        return "unknown"

    if exe_base == "git":
        sub = ""
        rest: list[str] = []
        idx = 1
        while idx < len(toks):
            t_cur = toks[idx]
            if t_cur in ("-C", "-c", "--git-dir", "--work-tree") and idx + 1 < len(toks):
                idx += 2
                continue
            if t_cur.startswith("-"):
                idx += 1
                continue
            sub = t_cur.lower()
            rest = [r.lower() for r in toks[idx + 1 :]]
            break
        if sub == "branch":
            mutating_long_flags = {
                "--delete", "--move", "--copy", "--force",
                "--set-upstream-to", "--unset-upstream", "--edit-description",
            }
            for r in rest:
                if r in mutating_long_flags or r.startswith("--set-upstream-to="):
                    return "mutating"
                if r.startswith("-") and not r.startswith("--") and any(ch in r[1:] for ch in "dmcfu"):
                    return "mutating"
            return "status"
        if sub in ("status", "rev-parse"):
            return "status"
        if sub == "diff":
            if "--stat" in rest or "--name-only" in rest or "--name-status" in rest:
                return "status"
            return "explore"
        if sub in ("log", "show", "grep", "blame"):
            return "explore"
        if sub in ("add", "commit", "push", "checkout", "reset", "rebase", "merge", "rm"):
            return "mutating"
        return "unknown"

    if exe_base in _SHELL_TEST_EXES:
        return "test"
    if exe_base in ("npm", "pnpm", "yarn", "bun") and len(toks) >= 2 and toks[1].lower() in ("test", "t"):
        return "test"
    if exe_base == "npx" and len(toks) >= 2 and toks[1].lower() in ("vitest", "jest", "mocha", "pytest"):
        return "test"
    if exe_base in ("go", "cargo", "make") and len(toks) >= 2 and toks[1].lower() == "test":
        return "test"

    if exe_base in ("get-childitem", "gci"):
        if any(t.lower() in ("-recurse", "-r") for t in toks[1:]):
            return "explore"
        return "status"
    if exe_base in _SHELL_EXPLORE_EXES:
        if exe_base == "sed" and any(t == "-i" or t.startswith("-i") for t in toks[1:]):
            return "mutating"
        return "explore"
    if exe_base in _SHELL_STATUS_EXES:
        return "status"
    if exe_base in _SHELL_MUTATING_EXES:
        return "mutating"
    return "unknown"


def classify_shell(cmd: str | list[str]) -> str:
    """Table-driven cross-platform shell classifier (`status|explore|test|offload|mutating|unknown`)."""
    if isinstance(cmd, list):
        toks = [str(x) for x in cmd if str(x).strip()]
        if not toks:
            return "unknown"
        inner = _extract_shell_wrapper_inner(toks)
        if inner is not None:
            return classify_shell(inner)
        unwrapped = _unwrap_shell_tokens(toks, depth=0)
        return _classify_single_segment("", raw_argv=unwrapped)

    text = str(cmd or "").strip()
    if not text:
        return "unknown"

    # Handle multiline `python ... <<EOF` heredoc without dropping chained/trailing commands (#161)
    heredoc = _extract_python_heredoc(text)
    if heredoc is not None:
        header_line, heredoc_body, trailing = heredoc
        redir_re = re.compile(r"<<-?\s*['\"]?[A-Za-z_][A-Za-z0-9_]*['\"]?")
        hdr_segs = _split_shell_segments(header_line)
        py_seg_idx: int | None = None
        for seg_idx, seg in enumerate(hdr_segs):
            if not redir_re.search(seg):
                continue
            seg_clean = redir_re.sub("", seg, count=1).strip()
            try:
                seg_toks = _unwrap_shell_tokens(_split_guard_command(seg_clean), depth=0)
            except ValueError:
                seg_toks = _unwrap_shell_tokens(seg_clean.split(), depth=0)
            if seg_toks:
                seg_exe = seg_toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
                if _PYTHON_BIN_NAME_RE.match(seg_exe):
                    py_seg_idx = seg_idx
            break
        if py_seg_idx is not None:
            non_trivial_hd: list[str] = []
            for seg_idx, seg in enumerate(hdr_segs):
                if seg_idx == py_seg_idx:
                    non_trivial_hd.append(_classify_python_inline_code(heredoc_body))
                    continue
                try:
                    ptoks = _split_guard_command(seg)
                except ValueError:
                    ptoks = seg.split()
                ptoks_unw = _unwrap_shell_tokens(ptoks, depth=0)
                if ptoks_unw and ptoks_unw[0].lower() in ("cd", "pushd", "popd", "set-location", "sl"):
                    continue
                non_trivial_hd.append(_classify_single_segment(seg))
            if trailing:
                for tline in trailing.splitlines():
                    tline_s = tline.strip()
                    if tline_s and not tline_s.startswith("#"):
                        non_trivial_hd.append(classify_shell(tline_s))
            if "mutating" in non_trivial_hd:
                return "mutating"
            if "test" in non_trivial_hd:
                return "test"
            if "explore" in non_trivial_hd:
                return "explore"
            if all(c == "status" for c in non_trivial_hd):
                return "status"
            return "unknown"

    # Fast-path single wrapper string like `bash -lc "rg foo | head"` or `bash -ec "..."`
    try:
        top_toks = _split_guard_command(text)
    except ValueError:
        top_toks = []
    inner_top = _extract_shell_wrapper_inner(top_toks)
    if inner_top is not None:
        return classify_shell(inner_top)

    segments = _split_shell_segments(text)
    if not segments:
        return "unknown"

    non_trivial: list[tuple[str, str]] = []
    for seg in segments:
        try:
            stoks = _split_guard_command(seg)
        except ValueError:
            stoks = seg.split()
        stoks_unw = _unwrap_shell_tokens(stoks, depth=0)
        if stoks_unw and stoks_unw[0].lower() in ("cd", "pushd", "popd", "set-location", "sl"):
            continue
        non_trivial.append((seg, _classify_single_segment(seg)))

    if not non_trivial:
        return "status"

    # Strict offload exemption: ONLY when offload.py is the single non-trivial segment.
    if len(non_trivial) == 1 and non_trivial[0][1] == "offload":
        return "offload"

    cats = [c for _, c in non_trivial]
    if "mutating" in cats:
        return "mutating"
    if "test" in cats:
        return "test"
    if "explore" in cats:
        return "explore"
    if all(c == "status" for c in cats):
        return "status"
    return "unknown"


def _last_offload_sig_for_cwd(cwd: str | None) -> str:
    """Read unique per-repo offload reset signature (immune to Windows 15.6ms mtime granularity)."""
    try:
        marker = platform_io.last_offload_marker_path(cwd, state_dir=STATE_DIR)
        if marker.is_file():
            tok = marker.read_text(encoding="utf-8", errors="replace").strip()
            if tok:
                return tok
            return str(marker.stat().st_mtime_ns)
    except OSError:
        pass
    return ""


def _apply_offload_marker_reset(st: dict[str, Any], offload_sig: str) -> None:
    if offload_sig and offload_sig != str(st.get("last_seen_offload_sig") or ""):
        st["recent_shell"] = []
        st["shell_burst_acked_at"] = {}
        st["l0_edits"] = []
        st["l0_drift_acked_at"] = 0
        st["last_seen_offload_sig"] = offload_sig


def _append_rework_event_lockless(
    cwd: str | None, path_str: str, changed_lines: int, now: float
) -> None:
    """Lockless O_APPEND rework candidate into ``routing_events.jsonl`` (never takes scores lock)."""
    try:
        repo_root = platform_io.resolve_repo_root_key(cwd)
        resolved = _resolve_target_path(path_str, cwd)
        try:
            rel = str(resolved.relative_to(pathlib.Path(repo_root))).replace("\\", "/")
        except ValueError:
            rel = resolved.name
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ev_path = STATE_DIR / "routing_events.jsonl"
        line = (
            json.dumps(
                {"ts": now, "repo_root": repo_root, "file": rel, "changed_lines": max(1, int(changed_lines))},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        fd = os.open(str(ev_path), flags, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError:
        pass


def _record_direct_tool_call(cwd: str | None) -> None:
    """Increment per-repo hook-observed direct tool-call counter (best-effort, fail-open)."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        repo_key = platform_io.resolve_repo_root_key(cwd)
        stats_path = STATE_DIR / "direct_tool_stats.json"
        lock_path = STATE_DIR / "direct_tool_stats.lock"
        with platform_io.file_lock(lock_path, fail_open=True):
            try:
                data = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.is_file() else {}
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            repos = data.get("repos")
            if not isinstance(repos, dict):
                repos = {}
            rec = repos.get(repo_key)
            if not isinstance(rec, dict):
                rec = {"direct_tool_calls": 0}
            rec["direct_tool_calls"] = int(rec.get("direct_tool_calls") or 0) + 1
            rec["updated_at"] = time.time()
            repos[repo_key] = rec
            data["repos"] = repos
            _save_atomic(stats_path, data)
    except Exception:
        pass


def _handle_shell_burst(
    args: dict[str, Any], conv_id: str, *, strict: bool = False, host: str = "antigravity"
) -> dict[str, Any]:
    raw_argv = args.get("_raw_argv")
    cmd_str = str(args.get("CommandLine") or "")
    cat = classify_shell(raw_argv if isinstance(raw_argv, list) else cmd_str)
    cwd = args.get("_cwd") if isinstance(args.get("_cwd"), str) else None
    now = time.time()

    if cat == "offload":
        # Reset shell burst counters on explicit CLI offload.
        sf = _state_file(conv_id)
        with _guard_lock(conv_id):
            try:
                st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
            except Exception:
                st = {}
            st["recent_shell"] = []
            st["shell_burst_acked_at"] = {}
            st["l0_edits"] = []
            st["l0_drift_acked_at"] = 0
            _save_atomic(sf, st)
        return {"decision": "allow"}

    _record_direct_tool_call(cwd)

    if cat not in ("explore", "test"):
        return {"decision": "allow"}

    # Check if guard policy bypasses shell burst in balanced mode.
    if not strict:
        pol = guard_policy.resolve_effective_policy(cwd=cwd)
        if str(pol.get("profile") or "balanced") == "bypass":
            return {"decision": "allow"}
        if _has_recent_failure("last_read_failure_at", now):
            return {"decision": "allow"}

    offload_sig = _last_offload_sig_for_cwd(cwd)
    threshold = SHELL_TEST_THRESHOLD if cat == "test" else SHELL_EXPLORE_THRESHOLD
    sf = _state_file(conv_id)
    with _guard_lock(conv_id):
        try:
            st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
        except Exception:
            st = {}
        _apply_offload_marker_reset(st, offload_sig)
        recent = [
            e
            for e in st.get("recent_shell", [])
            if isinstance(e, dict)
            and now - float(e.get("t", 0)) <= SHELL_BURST_WINDOW_SEC
        ]
        acked_raw = st.get("shell_burst_acked_at")
        acked: dict[str, float] = {}
        if isinstance(acked_raw, dict):
            for bk, ts in acked_raw.items():
                if now - float(ts or 0) <= SHELL_BURST_WINDOW_SEC:
                    acked[str(bk)] = float(ts)

        same_cat_count = sum(1 for e in recent if e.get("c") == cat) + 1
        if same_cat_count >= threshold:
            if strict:
                st["recent_shell"] = (recent + [{"t": now, "c": cat}])[-30:]
                _save_atomic(sf, st)
                reason = (
                    f"agent-offload STRICT LEAD MODE (`shell_explore_burst`): {same_cat_count} repeated "
                    f"`{cat}` shell commands within {SHELL_BURST_WINDOW_SEC}s without offloading. "
                    "Offload via `offload.py run -s research` (or `exec`), or unset AGENT_OFFLOAD_STRICT."
                )
                _record_guard_telemetry(
                    audit.build_guardrail_event(
                        reason="shell_explore_burst",
                        scene="research",
                        backend=f"native:{host}",
                        message=reason,
                        cwd=cwd,
                    )
                )
                return {"decision": "deny", "reason": reason}
            if cat not in acked:
                acked[cat] = now
                st["recent_shell"] = (recent + [{"t": now, "c": cat}])[-30:]
                st["shell_burst_acked_at"] = acked
                _save_atomic(sf, st)
                reason = (
                    f"agent-offload shell exploration guard (1-time soft nudge): {same_cat_count} `{cat}` "
                    f"commands within {SHELL_BURST_WINDOW_SEC}s without offloading. "
                    "Prefer `offload.py run -s research` / `offload(scene='research')` to protect Brain context. "
                    "Retry once to continue directly."
                )
                _record_guard_telemetry(
                    audit.build_guardrail_event(
                        reason="shell_explore_burst",
                        scene="research",
                        backend=f"native:{host}",
                        message=reason,
                        cwd=cwd,
                    )
                )
                return {"decision": "deny", "reason": reason}

        recent.append({"t": now, "c": cat})
        st["recent_shell"] = recent[-30:]
        st["shell_burst_acked_at"] = acked
        _save_atomic(sf, st)
        return {"decision": "allow"}


def _split_guard_command(cmd: str) -> list[str]:
    """Split a shell command while preserving Windows backslashes in drive/UNC paths."""
    if platform_io.is_windows() or re.search(r"[A-Za-z]:\\", cmd):
        raw_tokens = shlex.split(cmd, posix=False)
        cleaned: list[str] = []
        for tok in raw_tokens:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
                cleaned.append(tok[1:-1])
            else:
                cleaned.append(tok)
        return cleaned
    return platform_io.split_cli_command(cmd)


def _is_safe_offload_invocation(cmd: str) -> bool:
    try:
        tokens = _split_guard_command(cmd)
    except ValueError:
        return False
    if len(tokens) < 2:
        return False
    exe_name = tokens[0].replace("\\", "/").rsplit("/", 1)[-1]
    if not _PYTHON_BIN_NAME_RE.match(exe_name):
        return False
    script_idx = 1
    if exe_name.lower() in ("py", "py.exe") and len(tokens) >= 3 and _PY_LAUNCHER_VER_RE.match(tokens[1]):
        script_idx = 2
    target = tokens[script_idx]
    if not target.replace("\\", "/").endswith("offload.py"):
        return False
    try:
        return pathlib.Path(target).expanduser().resolve() == _REAL_OFFLOAD_SCRIPT
    except OSError:
        return False


def _is_safe_strict_flag_cmd(cmd: str) -> bool:
    """Allow ONLY safe strict_*.flag creation/removal under STATE_DIR (POSIX + Windows)."""
    try:
        tokens = _split_guard_command(cmd)
    except ValueError:
        return False
    if not tokens:
        return False
    verb = tokens[0].lower()
    raw_target = ""
    if len(tokens) == 2 and tokens[0] == "touch":
        raw_target = tokens[1]
    elif len(tokens) == 3 and tokens[0] == "rm" and tokens[1] == "-f":
        raw_target = tokens[2]
    elif verb == "del":
        flags = [t.lower() for t in tokens[1:-1]]
        if len(tokens) >= 2 and all(f in ("/f", "/q") for f in flags):
            raw_target = tokens[-1]
        else:
            return False
    elif verb == "remove-item":
        rest = [t for t in tokens[1:] if t.lower() != "-force"]
        if len(rest) == 1 and len(tokens) - len(rest) <= 2:
            raw_target = rest[0]
        else:
            return False
    else:
        return False
    if not raw_target or any(ch in raw_target for ch in ("*", "?", "[")):
        return False
    try:
        state_root = STATE_DIR.expanduser().resolve()
        target = pathlib.Path(raw_target).expanduser().resolve()
    except OSError:
        return False
    return target.parent == state_root and bool(_STRICT_FLAG_NAME_RE.match(target.name))


def _is_strict_safe_command(cmd: str) -> bool:
    if (
        not cmd
        or STRICT_FORBIDDEN_CMD_RE.search(cmd)
        or STRICT_FORBIDDEN_FIND_RE.search(cmd)
        or STRICT_FORBIDDEN_GIT_BRANCH_RE.search(cmd)
    ):
        return False
    if _is_safe_offload_invocation(cmd):
        return True
    if _is_safe_strict_flag_cmd(cmd):
        return True
    if STRICT_FORBIDDEN_ARG_RE.search(cmd):
        return False
    return bool(STRICT_SAFE_CMD_RE.search(cmd))


def _safe_conv(conv_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in (conv_id or "default"))[:64]


@contextlib.contextmanager
def _guard_lock(conv_id: str):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(STATE_DIR, 0o700)
    except OSError:
        pass
    lock_file = STATE_DIR / f"guard_{_safe_conv(conv_id)}.lock"
    with platform_io.file_lock(lock_file, fail_open=True):
        yield


def _out(payload: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _is_strict_mode(conv_id: str) -> bool:
    if os.environ.get("AGENT_OFFLOAD_STRICT", "").strip().lower() in ("1", "true", "on", "yes"):
        return True
    return (STATE_DIR / "strict_global.flag").exists() or bool(conv_id and (STATE_DIR / f"strict_{_safe_conv(conv_id)}.flag").exists())


def _is_exempt_path(path_str: str) -> bool:
    norm = str(path_str or "").replace("\\", "/")
    name = norm.rsplit("/", 1)[-1] if norm else ""
    return name in EXEMPT_BASENAMES or any(frag in norm for frag in EXEMPT_PATH_FRAGMENTS if frag)


def _resolve_target_path(path_str: str, cwd: str | None = None) -> pathlib.Path:
    p = pathlib.Path(path_str).expanduser()
    if not p.is_absolute() and cwd:
        p = pathlib.Path(cwd).expanduser() / p
    return p


def _is_prose_file(p: pathlib.Path, profile: str) -> bool:
    if p.name.lower() in _NON_PROSE_LOCKFILES:
        return False
    suf = p.suffix.lower()
    if suf in PROSE_SUFFIXES:
        return True
    return profile == "prose" and suf in PROSE_PROFILE_EXTRA_SUFFIXES


def _save_atomic(sf: pathlib.Path, st: dict[str, Any]) -> None:
    tmp = sf.with_name(f"{sf.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    platform_io.atomic_replace(tmp, sf)


def _has_recent_failure(key: str, now: float) -> bool:
    bf = STATE_DIR / "breaker.json"
    if not bf.exists():
        return False
    try:
        val = float(json.loads(bf.read_text(encoding="utf-8")).get(key) or 0)
        return val > 0 and now - val <= FAILURE_COOLDOWN_SEC
    except Exception:
        return False


def _state_file(conv_id: str) -> pathlib.Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / f"guard_{_safe_conv(conv_id)}.json"


def _is_cheap_subagent_model(model: str, extra_allowed: set[str] | None = None) -> bool:
    """Return True only for explicit cheap models via unified `guard_policy` 2-tier gate (#173)."""
    return guard_policy.is_cheap_subagent_model(
        model,
        extra_allowed=extra_allowed,
        allowed_models=ALLOWED_SUBAGENT_MODELS,
    )


def _guard_audit_path() -> pathlib.Path:
    if os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip():
        return STATE_DIR / "audit.jsonl"
    return audit.resolve_audit_path(STATE_DIR)


def _record_guard_telemetry(event: dict[str, Any]) -> None:
    audit.record_native_telemetry(event, audit_path=_guard_audit_path())


def _native_read_hint(host: str) -> str:
    if host == "cursor":
        return "`@ao-research` (Cursor read-only cheap subagent)"
    if host == "claude-code":
        return "`Agent(subagent_type='ao-research')` (Claude Code read-only cheap subagent)"
    if host == "codex":
        return "`spawn_agent(agent_type='ao-research')` (Codex read-only cheap subagent)"
    if host == "antigravity":
        return "`invoke_subagent(TypeName='research', Model='flash')`"
    return "your verified host-native cheap read-only subagent (`ao-research`)"


def _check_and_increment_native_review_round(
    host: str,
    conv_id: str,
    agent_name: str,
    *,
    max_rounds: int = NATIVE_REVIEW_MAX_ROUNDS,
    source: str = "pre_tool",
) -> tuple[bool, int]:
    """Fail-closed round counter for native `ao-review-diff` invocations (aligned with rounds.json).

    Tracks ``pending_starts`` so paired ``preToolUse(Task)`` + ``subagentStart`` events never
    double-count, while standalone ``subagentStart`` events (e.g. direct ``@ao-review-diff``)
    are still enforced strictly against ``max_rounds``.
    """
    key = f"review-diff|{host}|{_safe_conv(conv_id)}|{agent_name}"
    lock_path = STATE_DIR / "native_rounds.lock"
    rounds_path = STATE_DIR / "native_rounds.json"
    now = time.time()
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with platform_io.file_lock(lock_path, fail_open=False):
            data: dict[str, Any] = {}
            if rounds_path.exists():
                raw = json.loads(rounds_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    return False, max_rounds + 1
                data = raw
            # Prune stale entries older than NATIVE_ROUNDS_WINDOW_SEC
            cleaned: dict[str, Any] = {}
            for k, v in data.items():
                if isinstance(v, dict):
                    ts = float(v.get("ts") or 0)
                    if now - ts < NATIVE_ROUNDS_WINDOW_SEC:
                        cleaned[k] = v
            cur = cleaned.get(key)
            prev_count = int(cur.get("count") or 0) if isinstance(cur, dict) else 0
            prev_ts = float(cur.get("ts") or 0) if isinstance(cur, dict) else 0.0
            pending_starts = int(cur.get("pending_starts") or 0) if isinstance(cur, dict) else 0
            if now - prev_ts >= 30:
                pending_starts = 0

            if source == "subagent_start" and pending_starts > 0:
                cleaned[key] = {
                    "count": prev_count,
                    "ts": now,
                    "pending_starts": pending_starts - 1,
                }
                _save_atomic(rounds_path, cleaned)
                try:
                    os.chmod(rounds_path, 0o600)
                except OSError:
                    pass
                return True, prev_count

            next_count = prev_count + 1
            if next_count > max_rounds:
                return False, next_count
            next_pending = pending_starts + 1 if source == "pre_tool" else pending_starts
            cleaned[key] = {"count": next_count, "ts": now, "pending_starts": next_pending}
            _save_atomic(rounds_path, cleaned)
            try:
                os.chmod(rounds_path, 0o600)
            except OSError:
                pass
            return True, next_count
    except Exception:
        # Fail-closed per Spec §2.3: never silently permit Round 3+ on lock/store errors.
        return False, max_rounds + 1


def _sanitize_agent_id(raw: Any) -> str:
    """Sanitize a host-injected subagent identifier; returns '' if no safe characters remain."""
    if raw is None or isinstance(raw, (dict, list, bool)):
        return ""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(raw).strip())[:64]
    return cleaned


def _extract_subagent_id(payload: dict[str, Any]) -> str:
    """Read ONLY top-level host-injected agent identifiers (never prompt/tool_input text)."""
    for key in ("agent_id", "subagent_id"):
        cleaned = _sanitize_agent_id(payload.get(key))
        if cleaned:
            return cleaned
    return ""


def _lease_file(agent_id: str, host: str, conv_id: str) -> pathlib.Path:
    safe_id = _sanitize_agent_id(agent_id)
    scope_digest = hashlib.sha256(f"{host}\0{conv_id}\0{safe_id}".encode("utf-8")).hexdigest()[:24]
    return STATE_DIR / f"subagent_lease_{scope_digest}.json"


def _write_subagent_lease(
    agent_id: str,
    host: str,
    conv_id: str,
    *,
    extra: dict[str, Any] | None = None,
) -> None:
    """Persist a host+session+agent_id scoped subagent lease (Tier-2 recursion isolation) atomically."""
    safe_id = _sanitize_agent_id(agent_id)
    if not safe_id:
        return
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        target = _lease_file(safe_id, host, conv_id)
        payload: dict[str, Any] = {"agent_id": safe_id, "host": host, "conv_id": conv_id, "ts": time.time()}
        if isinstance(extra, dict):
            payload.update(extra)
        _save_atomic(target, payload)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def _load_subagent_lease(agent_id: str, host: str, conv_id: str, now: float) -> dict[str, Any] | None:
    safe_id = _sanitize_agent_id(agent_id)
    if not safe_id:
        return None
    lf = _lease_file(safe_id, host, conv_id)
    try:
        data = json.loads(lf.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if (
            data.get("agent_id") != safe_id
            or data.get("host") != host
            or data.get("conv_id") != conv_id
        ):
            return None
        ts = float(data.get("ts") or 0)
        age = now - ts
        if -60.0 <= age < SUBAGENT_LEASE_TTL_SEC:
            return data
        try:
            lf.unlink()
        except (FileNotFoundError, OSError):
            pass
    except (FileNotFoundError, OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def _clear_subagent_lease(agent_id: str, host: str, conv_id: str) -> None:
    safe_id = _sanitize_agent_id(agent_id)
    if not safe_id:
        return
    try:
        _lease_file(safe_id, host, conv_id).unlink()
    except (FileNotFoundError, OSError):
        pass


def _has_active_subagent_lease(agent_id: str, host: str, conv_id: str, now: float) -> bool:
    return _load_subagent_lease(agent_id, host, conv_id, now) is not None


# ---------------------------------------------------------------------------
# Opt-In Native `ao-exec` Scoped-Write Enforcement (#80)
# ---------------------------------------------------------------------------


def _safe_realpath(raw_path: str | pathlib.Path, cwd: str | pathlib.Path) -> pathlib.Path:
    """Resolve ``raw_path`` walking up existing ancestors via ``os.path.realpath`` (symlink-escape safe)."""
    base_dir = pathlib.Path(os.path.realpath(str(pathlib.Path(cwd).expanduser())))
    p = pathlib.Path(str(raw_path)).expanduser()
    if not p.is_absolute():
        p = base_dir / p
    cur = p
    tail: list[str] = []
    while True:
        try:
            exists_or_link = cur.exists() or cur.is_symlink()
        except OSError:
            exists_or_link = False
        if exists_or_link:
            break
        parent = cur.parent
        if parent == cur:
            break
        tail.append(cur.name)
        cur = parent
    resolved = pathlib.Path(os.path.realpath(str(cur)))
    for seg in reversed(tail):
        if seg in ("", "."):
            continue
        if seg == "..":
            resolved = resolved.parent
        else:
            resolved = resolved / seg
    return resolved


def _norm_scope_key(path: pathlib.Path | str) -> str:
    s = str(path)
    if platform_io.is_windows():
        return os.path.normcase(os.path.normpath(s))
    return os.path.normpath(s)


def _is_within_root(target: pathlib.Path, root: pathlib.Path) -> bool:
    t_key = _norm_scope_key(target)
    r_key = _norm_scope_key(root)
    if t_key == r_key:
        return True
    sep = os.sep
    prefix = r_key if r_key.endswith(sep) else (r_key + sep)
    return t_key.startswith(prefix)


def _is_sensitive_exec_path(resolved: pathlib.Path, cwd_resolved: pathlib.Path) -> bool:
    low_name = resolved.name.lower()
    if low_name in _EXEC_SENSITIVE_BASENAMES or low_name.startswith(".env."):
        return True
    for part in resolved.parts:
        if part.lower() in _EXEC_SENSITIVE_PARTS:
            return True
    try:
        home = pathlib.Path(os.path.realpath(str(pathlib.Path.home())))
        for protected_rel in (
            (".config", "agent-offload"),
            (".cursor",),
            (".claude",),
            (".codex",),
            (".gemini",),
        ):
            prot = home.joinpath(*protected_rel)
            if _is_within_root(resolved, prot) and not _is_within_root(cwd_resolved, prot):
                return True
    except OSError:
        pass
    return False


def _extract_exec_declared_files(args: dict[str, Any]) -> list[str]:
    """Extract declared file allowlist from structured args or `Owned files:` prompt section."""
    found: list[str] = []
    seen: set[str] = set()

    def _add_token(tok: str) -> None:
        cleaned = tok.strip().strip("`\"'()[]")
        cleaned = cleaned.rstrip(".;:,")
        if not cleaned or cleaned in seen:
            return
        seen.add(cleaned)
        found.append(cleaned)

    raw_struct = args.get("_declared_files")
    if isinstance(raw_struct, list):
        for item in raw_struct:
            _add_token(str(item or ""))

    prompt = str(args.get("Prompt") or "")
    lines = prompt.splitlines()
    idx = 0
    while idx < len(lines):
        m = _EXEC_SCOPE_HEADER_RE.match(lines[idx])
        if not m:
            idx += 1
            continue
        inline = (m.group(1) or "").strip()
        if inline:
            for part in re.split(r"[,;]+", inline):
                part_s = part.strip()
                if part_s:
                    _add_token(part_s)
        idx += 1
        while idx < len(lines):
            ln = lines[idx]
            if not ln.strip() or _EXEC_SECTION_STOP_RE.match(ln):
                break
            bm = re.match(r"^\s*[-*]\s+(.+)$", ln)
            if not bm:
                break
            item_text = bm.group(1).strip()
            # Take first path token before explanatory separator (` - `, ` — `, ` (`)
            item_path = re.split(r"\s+(?:—|--|-)\s+|\s+\(", item_text, maxsplit=1)[0].strip()
            if item_path:
                _add_token(item_path)
            idx += 1
    return found


def _validate_exec_scope(raw_files: list[str], cwd: str) -> tuple[bool, str, list[str]]:
    """Validate and resolve declared `ao-exec` file allowlist (fail-closed)."""
    if not raw_files:
        return (
            False,
            "[SCOPED_WRITE_REQUIRED] Native `ao-exec` requires an explicit `Owned files:` allowlist "
            "in the dispatch prompt (e.g. `Owned files: scripts/foo.py, tests/test_foo.py`).",
            [],
        )
    cwd_real = _safe_realpath(".", cwd)
    allowed: list[str] = []
    seen: set[str] = set()
    for raw in raw_files:
        s = str(raw or "").strip()
        if not s or s in (".", "./", "/", "\\") or any(ch in s for ch in ("*", "?", "[", "]", "\x00")):
            return (
                False,
                f"[SCOPED_WRITE_REQUIRED] Invalid or wildcard path {raw!r} in native `ao-exec` scope; "
                "declare explicit workspace file paths.",
                [],
            )
        resolved = _safe_realpath(s, cwd_real)
        if resolved == cwd_real or not _is_within_root(resolved, cwd_real):
            return (
                False,
                f"[SCOPED_WRITE_VIOLATION] Declared `ao-exec` path {raw!r} escapes workspace root ({cwd_real}).",
                [],
            )
        if _is_sensitive_exec_path(resolved, cwd_real):
            return (
                False,
                f"[SCOPED_WRITE_VIOLATION] Declared `ao-exec` path {raw!r} targets protected/sensitive path.",
                [],
            )
        norm_str = str(resolved)
        key = _norm_scope_key(resolved)
        if key not in seen:
            seen.add(key)
            allowed.append(norm_str)
    if not allowed:
        return (
            False,
            "[SCOPED_WRITE_REQUIRED] Native `ao-exec` requires at least one valid workspace file in `Owned files:`.",
            [],
        )
    return True, "", allowed


def _paths_overlap(paths_a: list[str], paths_b: list[str]) -> list[str]:
    overlaps: list[str] = []
    for pa in paths_a:
        p_a = pathlib.Path(pa)
        for pb in paths_b:
            p_b = pathlib.Path(pb)
            if _is_within_root(p_a, p_b) or _is_within_root(p_b, p_a):
                if pa not in overlaps:
                    overlaps.append(pa)
    return overlaps


def _exec_scopes_lock():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return platform_io.file_lock(STATE_DIR / "exec_scopes.lock", fail_open=False)


def _exec_pending_file(host: str, conv_id: str) -> pathlib.Path:
    digest = hashlib.sha256(f"{host}\0{conv_id}".encode("utf-8")).hexdigest()[:24]
    return STATE_DIR / f"exec_pending_{digest}.json"


def _load_active_exec_leases(now: float, *, exclude_agent_id: str = "", host: str = "", conv_id: str = "") -> list[dict[str, Any]]:
    active: list[dict[str, Any]] = []
    if not STATE_DIR.is_dir():
        return active
    for lf in STATE_DIR.glob("subagent_lease_*.json"):
        try:
            data = json.loads(lf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or data.get("scoped_write") is not True:
            continue
        try:
            age = now - float(data.get("ts") or 0.0)
        except (TypeError, ValueError):
            continue
        if not (-60.0 <= age < SUBAGENT_LEASE_TTL_SEC):
            continue
        if (
            exclude_agent_id
            and data.get("agent_id") == exclude_agent_id
            and data.get("host") == host
            and data.get("conv_id") == conv_id
        ):
            continue
        active.append(data)
    return active


def _register_native_exec_scope(
    *,
    host: str,
    conv_id: str,
    cwd: str,
    allowed_paths: list[str],
    source: str,
    agent_id: str = "",
    now: float | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Validate non-overlap, capture Layer-3 pre-run snapshot, and enqueue or bind scoped-write lease."""
    ts = float(now if now is not None else time.time())
    cwd_real = str(_safe_realpath(".", cwd))
    norm_new = sorted(_norm_scope_key(p) for p in allowed_paths)
    pfile = _exec_pending_file(host, conv_id)

    try:
        with _exec_scopes_lock():
            pending_list: list[dict[str, Any]] = []
            if pfile.is_file():
                try:
                    raw = json.loads(pfile.read_text(encoding="utf-8"))
                    if isinstance(raw, list):
                        pending_list = [
                            item
                            for item in raw
                            if isinstance(item, dict) and (ts - float(item.get("ts") or 0.0)) <= EXEC_PENDING_TTL_SEC
                        ]
                except Exception:
                    pending_list = []

            # Paired preToolUse(Task) -> subagentStart with identical scope: pop pending & reuse before_snapshot
            if source == "subagent_start" and pending_list:
                for idx, item in enumerate(pending_list):
                    item_norm = sorted(_norm_scope_key(p) for p in (item.get("allowed_paths") or []))
                    if item_norm == norm_new and item.get("cwd") == cwd_real:
                        claimed = pending_list.pop(idx)
                        _save_atomic(pfile, pending_list)
                        if agent_id:
                            _write_subagent_lease(
                                agent_id,
                                host,
                                conv_id,
                                extra={
                                    "agent_name": "ao-exec",
                                    "scoped_write": True,
                                    "cwd": cwd_real,
                                    "allowed_paths": list(claimed.get("allowed_paths") or allowed_paths),
                                    "before_snapshot": claimed.get("before_snapshot") or {},
                                    "started_at": ts,
                                },
                            )
                        return True, "", claimed

            # Enforce zero overlap with all active ao-exec leases AND other pending scopes
            for lease in _load_active_exec_leases(ts, exclude_agent_id=agent_id, host=host, conv_id=conv_id):
                ov = _paths_overlap(allowed_paths, list(lease.get("allowed_paths") or []))
                if ov:
                    return (
                        False,
                        f"[PARALLEL_WRITE_OVERLAP] Native `ao-exec` scope overlaps active subagent write scope: {', '.join(ov[:4])}.",
                        None,
                    )
            for item in pending_list:
                ov = _paths_overlap(allowed_paths, list(item.get("allowed_paths") or []))
                if ov:
                    return (
                        False,
                        f"[PARALLEL_WRITE_OVERLAP] Native `ao-exec` scope overlaps pending subagent write scope: {', '.join(ov[:4])}.",
                        None,
                    )

            # Lazy-import snapshot ONLY when ao-exec actually runs (zero startup penalty on hot path)
            import snapshot as _snapshot

            before_snap = _snapshot.snapshot_workspace(cwd_real)
            record: dict[str, Any] = {
                "host": host,
                "conv_id": conv_id,
                "agent_name": "ao-exec",
                "scoped_write": True,
                "cwd": cwd_real,
                "allowed_paths": list(allowed_paths),
                "before_snapshot": before_snap,
                "ts": ts,
            }
            if source == "subagent_start" and agent_id:
                _write_subagent_lease(agent_id, host, conv_id, extra=record)
            else:
                pending_list.append(record)
                _save_atomic(pfile, pending_list[-16:])
            return True, "", record
    except Exception as exc:
        return (
            False,
            f"[SCOPED_WRITE_REQUIRED] Unable to acquire scoped-write lock for native `ao-exec`: {type(exc).__name__}.",
            None,
        )


def _claim_pending_exec_scope(agent_id: str, host: str, conv_id: str, now: float) -> dict[str, Any] | None:
    """Bind the oldest fresh pending `ao-exec` scope to ``agent_id`` (for bare SubagentStart or PreToolUse-only hosts)."""
    pfile = _exec_pending_file(host, conv_id)
    if not pfile.is_file():
        return None
    try:
        with _exec_scopes_lock():
            raw = json.loads(pfile.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return None
            fresh = [
                item
                for item in raw
                if isinstance(item, dict) and (now - float(item.get("ts") or 0.0)) <= EXEC_PENDING_TTL_SEC
            ]
            if not fresh:
                _save_atomic(pfile, [])
                return None
            claimed = fresh.pop(0)
            _save_atomic(pfile, fresh)
            if agent_id:
                _write_subagent_lease(
                    agent_id,
                    host,
                    conv_id,
                    extra={
                        "agent_name": "ao-exec",
                        "scoped_write": True,
                        "cwd": str(claimed.get("cwd") or ""),
                        "allowed_paths": list(claimed.get("allowed_paths") or []),
                        "before_snapshot": claimed.get("before_snapshot") or {},
                        "started_at": now,
                    },
                )
            return claimed
    except Exception:
        return None


def _get_active_exec_lease(payload: dict[str, Any], host: str, conv_id: str, now: float) -> dict[str, Any] | None:
    """Return active scoped-write lease for this subagent call, claiming a pending Codex/bare scope if present."""
    agent_id = _extract_subagent_id(payload)
    if agent_id:
        lease = _load_subagent_lease(agent_id, host, conv_id, now)
        if isinstance(lease, dict):
            return lease if lease.get("scoped_write") is True else None
        # Only claim a pending ao-exec scope if no read-only lease exists for this agent_id
        claimed = _claim_pending_exec_scope(agent_id, host, conv_id, now)
        if isinstance(claimed, dict) and claimed.get("scoped_write") is True:
            return claimed
        return None
    # If host marked subagent context without an agent_id, still fail-closed against active ao-exec leases in this session
    if _is_subagent_context(payload, host, conv_id):
        matches = [
            le
            for le in _load_active_exec_leases(now)
            if le.get("host") == host and le.get("conv_id") == conv_id
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return {
                "scoped_write": True,
                "ambiguous_parallel_leases": True,
                "cwd": str(matches[0].get("cwd") or ""),
                "allowed_paths": [],
            }
    return None


def _is_safe_exec_verify_segment(seg: str) -> bool:
    """Allow ONLY read-only inspection or explicit targeted test/lint verification commands inside `ao-exec`."""
    s = seg.strip()
    if not s:
        return False
    if _EXEC_REDIRECT_RE.search(s) or _EXEC_DANGEROUS_SHELL_RE.search(s):
        return False
    if (
        STRICT_FORBIDDEN_CMD_RE.search(s)
        or STRICT_FORBIDDEN_FIND_RE.search(s)
        or STRICT_FORBIDDEN_GIT_BRANCH_RE.search(s)
    ):
        return False
    # Never allow nested `offload.py` or strict flag tampering inside a delegated `ao-exec` worker
    if _is_safe_offload_invocation(s) or _is_safe_strict_flag_cmd(s):
        return False
    if not STRICT_FORBIDDEN_ARG_RE.search(s) and STRICT_SAFE_CMD_RE.search(s):
        return True
    try:
        toks = _split_guard_command(s)
    except ValueError:
        return False
    if not toks:
        return False
    # Reject dangerous environment variable overrides (LD_PRELOAD, PYTHONPATH, NODE_OPTIONS, etc.)
    for raw_tok in toks:
        if _ENV_ASSIGN_RE.match(raw_tok):
            env_name = raw_tok.split("=", 1)[0].strip().lower()
            if env_name in _EXEC_DANGEROUS_ENV_VARS:
                return False
    # Never allow shell wrappers (`bash -c`, `sh -c`, `pwsh -c`, `cmd /c`) inside ao-exec verification:
    # quoted inner pipelines would evade segment-level verification.
    raw_exe = toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    raw_exe_base = raw_exe[:-4] if raw_exe.endswith(".exe") else raw_exe
    if raw_exe_base in _EXEC_SHELL_WRAPPERS:
        return False
    # Only allow safe non-shell prefix wrappers (`env`, `time`, `uv run`) with no shell meta chars in args.
    toks = _unwrap_shell_tokens(toks, depth=0)
    if not toks:
        return False
    low_toks = [t.lower() for t in toks]
    exe = low_toks[0].replace("\\", "/").rsplit("/", 1)[-1]
    exe_base = exe[:-4] if exe.endswith(".exe") else exe
    if exe_base in _EXEC_SHELL_WRAPPERS:
        return False
    for tok in low_toks[1:]:
        if any(ch in tok for ch in (";", "&", "|", ">", "<", "`", "$")):
            return False
        if tok in _EXEC_FORBIDDEN_VERIFY_FLAGS or tok.startswith(
            ("--fix=", "--output=", "--output-file=", "--junitxml=", "--html=", "--cache-file=", "-o")
        ):
            return False
        if _PYTHON_BIN_NAME_RE.match(exe) and tok.startswith("-c"):
            return False

    if _PYTHON_BIN_NAME_RE.match(exe):
        idx = 1
        if exe_base == "py" and idx < len(low_toks) and _PY_LAUNCHER_VER_RE.match(low_toks[idx]):
            idx += 1
        if idx + 1 < len(low_toks) and low_toks[idx] == "-m":
            mod = low_toks[idx + 1]
            if mod in ("unittest", "pytest", "py_compile", "compileall", "mypy", "flake8"):
                return True
            if mod == "ruff" and idx + 2 < len(low_toks) and low_toks[idx + 2] == "check":
                return True
        return False

    if exe_base in ("pytest", "mypy", "flake8"):
        return True
    if exe_base == "ruff" and len(low_toks) >= 2 and low_toks[1] == "check":
        return True
    if exe_base == "cargo" and len(low_toks) >= 2 and low_toks[1] in ("test", "check", "clippy"):
        return True
    if exe_base == "go" and len(low_toks) >= 2 and low_toks[1] in ("test", "vet"):
        return True
    if exe_base in ("npm", "pnpm", "yarn"):
        if len(low_toks) >= 2 and low_toks[1] == "test":
            return True
        if len(low_toks) >= 3 and low_toks[1] == "run" and low_toks[2] in ("test", "lint", "typecheck", "check"):
            return True
        return False
    if exe_base == "npx" and len(low_toks) >= 2:
        tool = low_toks[1]
        if tool == "tsc" and "--noemit" in low_toks[2:]:
            return True
        if tool in ("vitest", "jest", "eslint"):
            return True
        return False
    return False


def _is_safe_exec_shell_command(cmd: str) -> bool:
    if not cmd or not cmd.strip():
        return False
    if _EXEC_REDIRECT_RE.search(cmd) or _EXEC_DANGEROUS_SHELL_RE.search(cmd):
        return False
    segments = _split_shell_segments(cmd)
    if not segments:
        return False
    return all(_is_safe_exec_verify_segment(seg) for seg in segments)


def _extract_target_paths(args: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    raw_list = args.get("_paths")
    if isinstance(raw_list, list):
        for item in raw_list:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                paths.append(s)
    for k in ("Path", "TargetFile", "file_path", "path", "target_file"):
        v = str(args.get(k) or "").strip()
        if v and v not in seen:
            seen.add(v)
            paths.append(v)
    return paths


def _enforce_native_exec_mutating(
    tool_name: str,
    args: dict[str, Any],
    lease: dict[str, Any],
    *,
    host: str,
    conv_id: str,
) -> dict[str, Any]:
    """Mechanically enforce declared `allowed_paths` & verification-only shell inside native `ao-exec`."""
    lease_cwd = str(lease.get("cwd") or args.get("_cwd") or os.getcwd())
    if lease.get("ambiguous_parallel_leases"):
        reason = (
            "[SCOPED_WRITE_VIOLATION] Multiple parallel native `ao-exec` scopes are active in this session "
            "without a host-injected `agent_id`; denying fail-closed to prevent cross-scope writes."
        )
        _record_guard_telemetry(
            audit.build_guardrail_event(
                reason="scoped_write_violation",
                scene="exec",
                backend=f"native:{host}",
                message=reason,
                cwd=lease_cwd,
            )
        )
        return {"decision": "deny", "reason": reason}
    cwd_real = _safe_realpath(".", lease_cwd)
    allowed_list = [str(p) for p in (lease.get("allowed_paths") or []) if str(p).strip()]
    allowed_keys = {_norm_scope_key(p) for p in allowed_list}

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        if _is_safe_exec_shell_command(cmd):
            return {"decision": "allow"}
        reason = (
            "[SCOPED_WRITE_VIOLATION] Native `ao-exec` blocked mutating/unsafe shell command. "
            "Shell inside `ao-exec` is restricted to read-only inspection and targeted test/lint verification; "
            "use file-edit tools strictly for declared `Owned files:`."
        )
        _record_guard_telemetry(
            audit.build_guardrail_event(
                reason="scoped_write_violation",
                scene="exec",
                backend=f"native:{host}",
                message=reason,
                cwd=lease_cwd,
            )
        )
        return {"decision": "deny", "reason": reason}

    raw_paths = _extract_target_paths(args)
    if not raw_paths:
        reason = (
            "[SCOPED_WRITE_VIOLATION] Native `ao-exec` blocked edit with unresolvable/missing target path."
        )
        _record_guard_telemetry(
            audit.build_guardrail_event(
                reason="scoped_write_violation",
                scene="exec",
                backend=f"native:{host}",
                message=reason,
                cwd=lease_cwd,
            )
        )
        return {"decision": "deny", "reason": reason}

    out_of_scope: list[str] = []
    for raw in raw_paths:
        resolved = _safe_realpath(raw, cwd_real)
        if _is_sensitive_exec_path(resolved, cwd_real) or _norm_scope_key(resolved) not in allowed_keys:
            try:
                rel = str(resolved.relative_to(cwd_real))
            except ValueError:
                rel = str(resolved)
            out_of_scope.append(rel)

    if out_of_scope:
        scope_preview = ", ".join(
            str(pathlib.Path(p).relative_to(cwd_real)) if _is_within_root(pathlib.Path(p), cwd_real) else p
            for p in allowed_list[:6]
        )
        reason = (
            f"[SCOPED_WRITE_VIOLATION] Native `ao-exec` blocked out-of-scope write to "
            f"{', '.join(out_of_scope[:6])}. Declared `Owned files:` scope: [{scope_preview}]."
        )
        _record_guard_telemetry(
            audit.build_guardrail_event(
                reason="scoped_write_violation",
                scene="exec",
                backend=f"native:{host}",
                message=reason,
                cwd=lease_cwd,
            )
        )
        return {"decision": "deny", "reason": reason}

    return {"decision": "allow"}


def _audit_native_exec_stop(lease: dict[str, Any], *, host: str) -> tuple[bool, str]:
    """Layer-3 SubagentStop snapshot diff audit for native `ao-exec`."""
    before_snap = lease.get("before_snapshot")
    lease_cwd = str(lease.get("cwd") or "")
    allowed_list = [str(p) for p in (lease.get("allowed_paths") or []) if str(p).strip()]
    if not isinstance(before_snap, dict) or not lease_cwd or not allowed_list:
        return True, ""

    import snapshot as _snapshot

    cwd_real = _safe_realpath(".", lease_cwd)
    after_snap = _snapshot.snapshot_workspace(str(cwd_real))
    changed = _snapshot.diff_workspace_snapshots(before_snap, after_snap)
    if not changed:
        return True, ""

    snap_base = cwd_real
    if after_snap.get("kind") == "git" and after_snap.get("repo_root"):
        snap_base = _safe_realpath(".", str(after_snap["repo_root"]))
    elif before_snap.get("kind") == "git" and before_snap.get("repo_root"):
        snap_base = _safe_realpath(".", str(before_snap["repo_root"]))

    allowed_keys = {_norm_scope_key(p) for p in allowed_list}
    out_of_scope: list[str] = []
    for rel in changed:
        resolved = _safe_realpath(rel, snap_base)
        if _norm_scope_key(resolved) not in allowed_keys:
            out_of_scope.append(rel)

    if out_of_scope:
        reason = (
            f"[SCOPED_WRITE_VIOLATION] Post-run Layer-3 snapshot detected out-of-scope modification(s) "
            f"by native `ao-exec`: {', '.join(out_of_scope[:8])}. Review and revert unintended changes."
        )
        _record_guard_telemetry(
            audit.build_guardrail_event(
                reason="scoped_write_violation",
                scene="exec",
                backend=f"native:{host}",
                message=reason,
                cwd=str(cwd_real),
            )
        )
        return False, reason
    return True, ""


def _is_subagent_context(payload: dict[str, Any], host: str = "", conv_id: str = "") -> bool:
    """Detect whether this call originates inside a subagent (Tier-0 env, Tier-1 markers, Tier-2 lease)."""
    # Tier-0: delegated worker depth exported by runner.py (`AGENT_OFFLOAD_DEPTH=1`).
    try:
        if int(os.environ.get("AGENT_OFFLOAD_DEPTH", "0") or 0) >= 1:
            return True
    except (ValueError, TypeError):
        pass
    # Tier-0b: Antigravity subagent env (`ANTIGRAVITY_CONVERSATION_ID != ANTIGRAVITY_ROOT_CONVERSATION_ID`).
    # Scoped to Antigravity and matching conv_id (when present) so ambient env never leaks across hosts/tests.
    if host == "antigravity":
        env_conv = str(os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
        env_root = str(os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID") or "").strip()
        if (
            env_conv
            and env_root
            and env_conv != env_root
            and (not conv_id or conv_id == "default" or env_conv == conv_id)
        ):
            return True
    # Tier-1: explicit host-injected markers (snake_case and Antigravity protojson camelCase).
    if payload.get("is_subagent") is True or payload.get("isSubagent") is True:
        return True
    for parent_key in (
        "parent_session_id",
        "parentSessionId",
        "parent_conversation_id",
        "parentConversationId",
    ):
        raw_parent = payload.get(parent_key)
        if isinstance(raw_parent, str) and raw_parent.strip():
            return True
    # Antigravity HookArgsCommon populates rootConversationId; a child/subagent has rootConversationId != conversationId.
    effective_conv = str(
        payload.get("conversationId")
        or payload.get("conversation_id")
        or conv_id
        or ""
    ).strip()
    for root_key in ("rootConversationId", "root_conversation_id"):
        raw_root = payload.get(root_key)
        if (
            isinstance(raw_root, str)
            and raw_root.strip()
            and effective_conv
            and effective_conv != "default"
            and raw_root.strip() != effective_conv
        ):
            return True
    if bool(payload.get("agent_id")) and bool(payload.get("agent_type")):
        return True
    if bool(payload.get("subagent_id")):
        return True
    # Tier-2: active per-(host, conv_id, agent_id) lease written by subagentStart lifecycle hook.
    agent_id = _extract_subagent_id(payload)
    if agent_id and _has_active_subagent_lease(agent_id, host, conv_id, time.time()):
        return True
    return False


def _handle_invoke_subagent(
    args: dict[str, Any],
    host: str = "antigravity",
    conv_id: str = "default",
    *,
    round_source: str = "pre_tool",
) -> dict[str, Any]:
    model = str(args.get("Model") or "").strip().lower()
    prompt = str(args.get("Prompt") or "")
    role = str(args.get("Role") or "")
    sub_type = str(
        args.get("SubagentType")
        or args.get("TypeName")
        or args.get("subagent_type")
        or args.get("agent_type")
        or ""
    ).strip().lower()
    cwd = args.get("_cwd") if isinstance(args.get("_cwd"), str) else None
    effective_cwd = cwd or os.getcwd()
    pol = guard_policy.resolve_effective_policy(cwd=effective_cwd)
    extra_cheap = set(pol.get("allowed_cheap_subagent_models") or [])

    # MANDATORY EVALUATION ORDER (Spec §2.3):
    # Any `ao-*` compiled native subagent MUST pass zero-trust verification (manifest +
    # no project-level shadowing + SHA-256 hash match) AT THE VERY TOP — before
    # `[ALLOW_FRONTIER_SUBAGENT]`, `_EXPLORE_SUBAGENT_RE`, or `allow_frontier_subagent`.
    ao_candidate = sub_type if sub_type.startswith("ao-") else (
        role.strip().lower() if role.strip().lower().startswith("ao-") else ""
    )
    if ao_candidate:
        import host_compiler

        ok, reason, rec = host_compiler.verify_native_agent(host, ao_candidate, cwd=effective_cwd)
        if not ok:
            _record_guard_telemetry(
                audit.build_guardrail_event(
                    reason="untrusted_native_agent",
                    scene=ao_candidate,
                    backend=f"native:{host}",
                    model=model,
                    message=reason,
                    cwd=effective_cwd,
                )
            )
            return {"decision": "deny", "reason": reason}
        if model and not _is_cheap_subagent_model(model, extra_cheap):
            bad_reason = (
                f"[UNTRUSTED_NATIVE_AGENT] Refusing flagship/inherit model override {model!r} "
                f"for compiled cheap subagent `{ao_candidate}`."
            )
            _record_guard_telemetry(
                audit.build_guardrail_event(
                    reason="untrusted_native_agent",
                    scene=ao_candidate,
                    backend=f"native:{host}",
                    model=model,
                    message=bad_reason,
                    cwd=effective_cwd,
                )
            )
            return {"decision": "deny", "reason": bad_reason}
        rec_scene = str((rec or {}).get("scene") or ao_candidate.removeprefix("ao-"))
        rec_model = model or str((rec or {}).get("model") or "cheap")
        if rec_scene == "exec" or ao_candidate == "ao-exec":
            raw_files = _extract_exec_declared_files(args)
            if not raw_files and round_source == "subagent_start":
                # Paired PreToolUse(Agent/Task) -> SubagentStart where host sends agent_id + agent_type="ao-exec"
                # without repeating the original prompt text: claim the validated pending scope atomically.
                claimed_pending = _claim_pending_exec_scope(
                    str(args.get("_agent_id") or ""),
                    host,
                    conv_id,
                    time.time(),
                )
                if claimed_pending is not None:
                    return {"decision": "allow", "_exec_lease_bound": True}
            ok_scope, scope_err, allowed_paths = _validate_exec_scope(raw_files, effective_cwd)
            if not ok_scope:
                _record_guard_telemetry(
                    audit.build_guardrail_event(
                        reason="scoped_write_required",
                        scene="exec",
                        backend=f"native:{host}",
                        model=rec_model,
                        message=scope_err,
                        cwd=effective_cwd,
                    )
                )
                return {"decision": "deny", "reason": scope_err}
            ok_reg, reg_err, _reg_rec = _register_native_exec_scope(
                host=host,
                conv_id=conv_id,
                cwd=effective_cwd,
                allowed_paths=allowed_paths,
                source=round_source,
                agent_id=str(args.get("_agent_id") or ""),
            )
            if not ok_reg:
                _record_guard_telemetry(
                    audit.build_guardrail_event(
                        reason="parallel_write_overlap" if "PARALLEL_WRITE_OVERLAP" in reg_err else "scoped_write_required",
                        scene="exec",
                        backend=f"native:{host}",
                        model=rec_model,
                        message=reg_err,
                        cwd=effective_cwd,
                    )
                )
                return {"decision": "deny", "reason": reg_err}
            _record_guard_telemetry(
                audit.build_native_dispatch_event(
                    host=host,
                    scene="exec",
                    agent_name=ao_candidate,
                    model=rec_model,
                    cwd=effective_cwd,
                )
            )
            return {"decision": "allow", "_exec_lease_bound": round_source == "subagent_start"}
        if rec_scene == "review-diff" or ao_candidate == "ao-review-diff":
            allowed_round, round_num = _check_and_increment_native_review_round(
                host,
                conv_id,
                ao_candidate,
                max_rounds=NATIVE_REVIEW_MAX_ROUNDS,
                source=round_source,
            )
            if not allowed_round:
                cap_reason = (
                    f"[MAX_ROUNDS_EXCEEDED] Native `{ao_candidate}` reached the hard cap "
                    f"({NATIVE_REVIEW_MAX_ROUNDS} rounds per session; attempted round {round_num}). "
                    "Escalate remaining adjudication directly to Brain."
                )
                _record_guard_telemetry(
                    audit.build_guardrail_event(
                        reason="max_rounds_exceeded",
                        scene=rec_scene,
                        backend=f"native:{host}",
                        model=rec_model,
                        message=cap_reason,
                        cwd=effective_cwd,
                    )
                )
                return {"decision": "deny", "reason": cap_reason}
        _record_guard_telemetry(
            audit.build_native_dispatch_event(
                host=host,
                scene=rec_scene,
                agent_name=ao_candidate,
                model=rec_model,
                cwd=effective_cwd,
            )
        )
        return {"decision": "allow"}

    explicit_allow = "[ALLOW_FRONTIER_SUBAGENT]" in prompt or "[ALLOW_FRONTIER_SUBAGENT]" in role
    if explicit_allow:
        return {"decision": "allow"}
    if _is_cheap_subagent_model(model, extra_cheap):
        _record_guard_telemetry(
            audit.build_native_dispatch_event(
                host=host,
                scene=sub_type or "subagent",
                agent_name=sub_type,
                model=model,
                cwd=effective_cwd,
            )
        )
        return {"decision": "allow"}

    read_is_native = pol.get("read_target") == "native"
    # Explore/search subagents without a cheap model are always blocked unless explicitly tagged.
    if sub_type in EXPLORE_SUBAGENT_TYPES or bool(_EXPLORE_SUBAGENT_RE.search(sub_type)):
        if read_is_native:
            reason = (
                f"agent-offload guard: explore/research subagent (`{sub_type}`) without an explicit cheap Model "
                f"defaults to `inherit` (burns frontier quota twice). Use {_native_read_hint(host)}, "
                "or pass an explicit cheap Model (`fast`/`flash`/`haiku`/`mini`) or `[ALLOW_FRONTIER_SUBAGENT]`."
            )
        else:
            reason = (
                f"agent-offload guard: explore/research subagent (`{sub_type}`) without an explicit cheap Model "
                "defaults to `inherit` (burns frontier quota twice). Use `offload.py run -s research` / "
                "`offload(scene='research')`, or pass `Model='flash'`/`'haiku'` or `[ALLOW_FRONTIER_SUBAGENT]`."
            )
        _record_guard_telemetry(
            audit.build_guardrail_event(
                reason="inherit_subagent_blocked",
                scene=sub_type or "research",
                backend=f"native:{host}",
                model=model or "inherit",
                message=reason,
                cwd=effective_cwd,
            )
        )
        return {"decision": "deny", "reason": reason}

    # Non-explore clean-context frontier isolation (e.g., `self` / `general-purpose` / Codex `spawn_agent`):
    # allowed when the workspace's standalone guard policy opts in (`allow_frontier_subagent=True`,
    # default on for `prose`/`bypass`), otherwise blocked with clear guidance.
    if bool(pol.get("allow_frontier_subagent")):
        return {"decision": "allow"}

    if read_is_native:
        reason = (
            "agent-offload guard: subagent call without an explicit cheap Model defaults to `inherit` "
            f"(burns frontier quota twice). Use {_native_read_hint(host)} for routine read-only scans; "
            "for intentional clean-context flagship isolation, add `[ALLOW_FRONTIER_SUBAGENT]` to the prompt/role "
            "or enable `offload.py policy set <repo> --profile prose` / `--allow-frontier-subagent`."
        )
    else:
        reason = (
            "agent-offload guard: subagent call without an explicit cheap Model defaults to `inherit` "
            "(burns frontier quota twice). Use `offload.py run` / `offload` (`offload_batch`) for routine work; "
            "for intentional clean-context flagship isolation, add `[ALLOW_FRONTIER_SUBAGENT]` to the prompt/role "
            "or enable `offload.py policy set <repo> --profile prose` / `--allow-frontier-subagent`."
        )
    _record_guard_telemetry(
        audit.build_guardrail_event(
            reason="inherit_subagent_blocked",
            scene=sub_type or "subagent",
            backend=f"native:{host}",
            model=model or "inherit",
            message=reason,
            cwd=effective_cwd,
        )
    )
    return {"decision": "deny", "reason": reason}


def _handle_balanced_edit_burst(
    args: dict[str, Any], conv_id: str, *, host: str = "antigravity"
) -> dict[str, Any]:
    raw_paths = args.get("_paths")
    cwd = args.get("_cwd") if isinstance(args.get("_cwd"), str) else None
    paths: list[str] = [str(p) for p in raw_paths if p] if isinstance(raw_paths, list) else []
    primary = str(args.get("Path") or "")
    if primary and primary not in paths:
        paths.insert(0, primary)

    loaded_policy = guard_policy.load_guard_policy()
    tracked: list[tuple[str, str]] = []  # (path_str, bucket: "prose" | "code")
    for p_str in paths:
        if not p_str or _is_exempt_path(p_str):
            continue
        resolved = _resolve_target_path(p_str, cwd)
        pol = guard_policy.resolve_effective_policy(resolved, cwd=cwd, policy=loaded_policy)
        profile = str(pol.get("profile") or "balanced")
        if profile == "bypass":
            continue
        rel_or_name = str(pol.get("relative_path") or resolved.name)
        if guard_policy.matches_any_glob(rel_or_name, pol.get("exempt_edit_globs") or []):
            continue
        is_prose = _is_prose_file(resolved, profile)
        if profile == "prose" and is_prose:
            continue
        tracked.append((p_str, "prose" if is_prose else "code"))

    if not tracked:
        return {"decision": "allow"}

    path_str = tracked[0][0]
    now = time.time()
    if _has_recent_failure("last_exec_failure_at", now):
        return {"decision": "allow"}

    # Check code bucket strictly whenever any code file is edited; only use prose bucket when all tracked files are prose.
    target_bucket = "code" if any(k == "code" for _, k in tracked) else "prose"
    threshold = PROSE_EDIT_BURST_DISTINCT_FILES if target_bucket == "prose" else EDIT_BURST_DISTINCT_FILES
    tracked_paths = [p for p, _ in tracked]

    sf = _state_file(conv_id)
    with _guard_lock(conv_id):
        try:
            st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
        except Exception:
            st = {}
        recent: list[dict[str, Any]] = []
        for e in st.get("recent_edits", []):
            if isinstance(e, dict) and now - float(e.get("t", 0)) <= EDIT_BURST_WINDOW_SEC:
                kind = str(e.get("k") or "code")
                recent.append({"t": float(e.get("t", 0)), "p": str(e.get("p") or ""), "k": kind})
        nudged = {k: float(v) for k, v in st.get("edit_nudged", {}).items() if now - float(v) <= EDIT_BURST_WINDOW_SEC}
        raw_acked = st.get("edit_burst_acked_at")
        acked_map: dict[str, float] = {}
        if isinstance(raw_acked, dict):
            for bk, ts in raw_acked.items():
                if now - float(ts or 0) <= EDIT_BURST_WINDOW_SEC:
                    acked_map[str(bk)] = float(ts)
        elif isinstance(raw_acked, (int, float)) and raw_acked > 0 and now - float(raw_acked) <= EDIT_BURST_WINDOW_SEC:
            acked_map["code"] = float(raw_acked)
            acked_map["prose"] = float(raw_acked)

        if target_bucket in acked_map or all(p in nudged for p in tracked_paths):
            for p, k in tracked:
                recent.append({"t": now, "p": p, "k": k})
            st["recent_edits"] = recent[-30:]
            st["edit_nudged"] = nudged
            acked_map[target_bucket] = acked_map.get(target_bucket) or now
            st["edit_burst_acked_at"] = acked_map
            _save_atomic(sf, st)
            return {"decision": "allow"}

        distinct = {str(e.get("p", "")) for e in recent if e.get("p") and e.get("k") == target_bucket}
        distinct.update(p for p, k in tracked if k == target_bucket)
        changed_lines = max(1, int(args.get("_changed_lines") or 1))
        _apply_offload_marker_reset(st, _last_offload_sig_for_cwd(cwd))
        l0_recent = [
            e
            for e in st.get("l0_edits", [])
            if isinstance(e, dict)
            and now - float(e.get("t", 0)) <= L0_DRIFT_WINDOW_SEC
        ]
        l0_acked_at = float(st.get("l0_drift_acked_at") or 0)
        l0_acked = now - l0_acked_at <= L0_DRIFT_WINDOW_SEC

        if len(distinct) >= threshold:
            for p in tracked_paths:
                nudged[p] = now
            for p, k in tracked:
                l0_recent.append({"t": now, "p": p, "k": k, "l": changed_lines})
            acked_map[target_bucket] = now
            st["recent_edits"] = recent[-30:]
            st["edit_nudged"] = nudged
            st["edit_burst_acked_at"] = acked_map
            st["l0_edits"] = l0_recent[-40:]
            # Suppress l0_drift in the same window since edit_burst already fired.
            st["l0_drift_acked_at"] = now
            _save_atomic(sf, st)
            reason = (
                f"agent-offload multi-file edit guard (1-time soft nudge): editing {len(distinct)} distinct files "
                f"({target_bucket}) within {EDIT_BURST_WINDOW_SEC}s (`{pathlib.Path(path_str).name}`). "
                "Prefer `offload.py run -s exec` / `offload(scene='exec')` for scoped multi-file edits + tests. "
                "Retry once to edit directly."
            )
            _record_guard_telemetry(
                audit.build_guardrail_event(
                    reason="edit_burst",
                    scene="exec",
                    backend=f"native:{host}",
                    message=reason,
                    cwd=cwd,
                )
            )
            return {"decision": "deny", "reason": reason}

        # Cumulative edit-only L0 -> L1/L2 drift check (code bucket only, 15-min window).
        if target_bucket == "code" and not l0_acked:
            code_l0_files = {str(e.get("p", "")) for e in l0_recent if e.get("p") and e.get("k") == "code"}
            code_l0_files.update(p for p, k in tracked if k == "code")
            code_l0_lines = sum(int(e.get("l") or 0) for e in l0_recent if e.get("k") == "code") + changed_lines
            if len(code_l0_files) >= L0_DRIFT_DISTINCT_FILES or code_l0_lines >= L0_DRIFT_CUMULATIVE_LINES:
                for p, k in tracked:
                    l0_recent.append({"t": now, "p": p, "k": k, "l": changed_lines})
                st["recent_edits"] = recent[-30:]
                st["edit_nudged"] = nudged
                st["l0_edits"] = l0_recent[-40:]
                st["l0_drift_acked_at"] = now
                _save_atomic(sf, st)
                reason = (
                    f"agent-offload cumulative L0 edit drift guard (1-time soft nudge): touched "
                    f"{len(code_l0_files)} code files / ~{code_l0_lines} changed lines within "
                    f"{L0_DRIFT_WINDOW_SEC // 60}m without offloading. "
                    "Prefer `offload.py run -s exec` / `offload(scene='exec')` for scoped edits. "
                    "Retry once to edit directly."
                )
                _record_guard_telemetry(
                    audit.build_guardrail_event(
                        reason="l0_drift",
                        scene="exec",
                        backend=f"native:{host}",
                        message=reason,
                        cwd=cwd,
                    )
                )
                return {"decision": "deny", "reason": reason}

        for p, k in tracked:
            recent.append({"t": now, "p": p, "k": k})
            l0_recent.append({"t": now, "p": p, "k": k, "l": changed_lines})
            if k == "code":
                _append_rework_event_lockless(cwd, p, changed_lines, now)
        st["recent_edits"] = recent[-30:]
        st["edit_nudged"] = nudged
        st["l0_edits"] = l0_recent[-40:]
        _save_atomic(sf, st)
        return {"decision": "allow"}


def _handle_mutating(tool_name: str, args: dict[str, Any], conv_id: str, *, host: str = "antigravity") -> dict[str, Any]:
    if not _is_strict_mode(conv_id):
        if tool_name in ("edit_file", "write_file"):
            _record_direct_tool_call(args.get("_cwd") if isinstance(args.get("_cwd"), str) else None)
            return _handle_balanced_edit_burst(args, conv_id, host=host)
        if tool_name == "run_command":
            return _handle_shell_burst(args, conv_id, strict=False, host=host)
        return {"decision": "allow"}
    if platform_io.is_windows():
        flag_hint = (
            f"{STATE_DIR}\\strict_{_safe_conv(conv_id)}.flag "
            f"(disable via `Remove-Item {STATE_DIR}\\strict_{_safe_conv(conv_id)}.flag` "
            "or `Remove-Item Env:AGENT_OFFLOAD_STRICT`)"
        )
    else:
        flag_hint = f"{STATE_DIR}/strict_{_safe_conv(conv_id)}.flag (disable via `rm -f {STATE_DIR}/strict_*.flag` or unset AGENT_OFFLOAD_STRICT)"
    if tool_name == "run_command":
        if _is_strict_safe_command(str(args.get("CommandLine") or "")):
            return _handle_shell_burst(args, conv_id, strict=True, host=host)
        return {
            "decision": "deny",
            "reason": (
                "agent-offload STRICT LEAD MODE: direct mutating/chained shell command blocked. "
                f"Offload via `offload.py run -s exec` / `offload(scene='exec')`, or disable strict mode: {flag_hint}."
            ),
        }
    return {
        "decision": "deny",
        "reason": (
            f"agent-offload STRICT LEAD MODE: direct `{tool_name}` blocked. "
            f"Offload via `offload.py run -s exec` / `offload(scene='exec')`, or disable strict mode: {flag_hint}."
        ),
    }


def _parse_nudged_entry(val: Any) -> tuple[float, str]:
    if isinstance(val, dict):
        return float(val.get("t", 0)), str(val.get("r") or "burst")
    return float(val or 0), "burst"


def _resolve_slice_bounds(args: dict[str, Any]) -> tuple[bool, bool, int | None, int | None]:
    """Return (is_sliced, is_small_exempt, start_line, end_line).

    Only explicit bounded slices of ``1..SLICED_EXEMPT_LINES`` lines are exempt.
    Wider slices, unbounded slices (StartLine/offset without EndLine/limit), and
    malformed or inverted ranges stay subject to context-rot tracking.
    """
    raw_start = args.get("StartLine")
    raw_end = args.get("EndLine")
    if raw_start is None and raw_end is None:
        return False, False, None, None

    start = _parse_positive_int(raw_start) if raw_start is not None else None
    end = _parse_positive_int(raw_end) if raw_end is not None else None
    if (raw_start is not None and start is None) or (raw_end is not None and end is None):
        return True, False, None, None

    eff_start = start if start is not None else 1
    if end is not None:
        if end < eff_start:
            return True, False, None, None
        span = end - eff_start + 1
        if span <= SLICED_EXEMPT_LINES:
            return True, True, eff_start, end
        return True, False, eff_start, end

    return True, False, eff_start, None


def _estimate_slice_bytes(p: pathlib.Path, file_size: int, start_line: int | None, end_line: int | None) -> int:
    """Estimate bytes read by a non-exempt slice (exact for <=256 KiB files, O(1) sampled above)."""
    if start_line is None and end_line is None:
        return file_size

    eff_start = start_line if start_line is not None else 1
    if file_size <= SLICE_EXACT_SCAN_MAX_BYTES:
        total = 0
        try:
            with p.open("rb") as fh:
                for lineno, raw_line in enumerate(fh, 1):
                    if lineno < eff_start:
                        continue
                    if end_line is not None and lineno > end_line:
                        break
                    total += len(raw_line)
        except OSError:
            return file_size
        return min(file_size, total)

    if end_line is None:
        return file_size
    span = max(0, end_line - eff_start + 1)
    if span == 0:
        return 0
    avg_bpl = SLICE_DEFAULT_BYTES_PER_LINE
    try:
        with p.open("rb") as fh:
            sample = fh.read(SLICE_SAMPLE_BYTES)
        if sample:
            nl = sample.count(b"\n")
            if nl > 0:
                avg_bpl = max(32, min(512, int(round(len(sample) / nl))))
            else:
                avg_bpl = 512
    except OSError:
        avg_bpl = SLICE_DEFAULT_BYTES_PER_LINE
    return min(file_size, span * avg_bpl)


def _handle_read_file(args: dict[str, Any], conv_id: str, host: str = "antigravity") -> dict[str, Any]:
    path_str = str(args.get("Path") or "")
    if not path_str:
        return {"decision": "allow"}
    is_sliced, is_small_exempt, start_line, end_line = _resolve_slice_bounds(args)
    if is_small_exempt:
        return {"decision": "allow"}
    cwd = args.get("_cwd") if isinstance(args.get("_cwd"), str) else None
    p = _resolve_target_path(path_str, cwd)
    if _is_exempt_path(path_str) or _is_exempt_path(str(p)) or p.suffix.lower() in MEDIA_SUFFIXES or not p.exists() or not p.is_file():
        return {"decision": "allow"}

    pol = guard_policy.resolve_effective_policy(p, cwd=cwd)
    profile = str(pol.get("profile") or "balanced")
    if profile in ("bypass", "permissive-read"):
        return {"decision": "allow"}
    rel_or_name = str(pol.get("relative_path") or p.name)
    if guard_policy.matches_any_glob(rel_or_name, pol.get("exempt_read_globs") or []):
        return {"decision": "allow"}

    file_size = p.stat().st_size
    if file_size < SMALL_TRACKED_BYTES:
        return {"decision": "allow"}
    size = _estimate_slice_bytes(p, file_size, start_line, end_line) if is_sliced else file_size
    if size < SMALL_TRACKED_BYTES:
        return {"decision": "allow"}
    now = time.time()
    if _has_recent_failure("last_research_failure_at", now):
        return {"decision": "allow"}

    kind = "prose" if _is_prose_file(p, profile) else "code"
    try:
        path_key = str(p.resolve())
    except OSError:
        path_key = path_str

    if kind == "prose":
        default_large = PROSE_PROFILE_LARGE_BYTES if profile == "prose" else LARGE_PROSE_BYTES
        large_cap = int(pol.get("large_prose_bytes") or default_large)
        burst_bytes = int(pol.get("prose_burst_bytes") or PROSE_BURST_TOTAL_BYTES)
        burst_count = int(pol.get("prose_burst_files") or PROSE_BURST_THRESHOLD)
        skip_burst = profile == "prose"
    else:
        large_cap = LARGE_FILE_BYTES
        burst_bytes = BURST_TOTAL_BYTES
        burst_count = BURST_THRESHOLD
        skip_burst = False

    sf = _state_file(conv_id)
    with _guard_lock(conv_id):
        try:
            st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
        except Exception:
            st = {}
        recent: list[dict[str, Any]] = []
        for item in st.get("recent_reads", []):
            if isinstance(item, dict) and now - float(item.get("t", 0)) <= BURST_WINDOW_SEC:
                recent.append({
                    "t": float(item.get("t", 0)),
                    "b": int(item.get("b", 0)),
                    "k": str(item.get("k") or "code"),
                })
            elif isinstance(item, (int, float)) and now - float(item) <= BURST_WINDOW_SEC:
                recent.append({"t": float(item), "b": SMALL_TRACKED_BYTES, "k": "code"})

        nudged: dict[str, dict[str, Any]] = {}
        for k, raw_v in (st.get("nudged") or {}).items():
            ts, reason_kind = _parse_nudged_entry(raw_v)
            if now - ts <= 120:
                nudged[k] = {"t": ts, "r": reason_kind}

        raw_acked = st.get("read_burst_acked_at")
        acked_map: dict[str, float] = {}
        if isinstance(raw_acked, dict):
            for bk, ts in raw_acked.items():
                if now - float(ts or 0) <= BURST_WINDOW_SEC:
                    acked_map[str(bk)] = float(ts)

        # Retry of a previously nudged path: allow, and if it was a burst nudge, ack that bucket for the window.
        if path_key in nudged or path_str in nudged:
            hit = nudged.get(path_key) or nudged.get(path_str) or {"r": "burst"}
            if hit.get("r") == "burst":
                acked_map[kind] = now
            _record_direct_tool_call(args.get("_cwd") if isinstance(args.get("_cwd"), str) else None)
            recent.append({"t": now, "b": size, "k": kind})
            st["recent_reads"] = recent[-30:]
            st["nudged"] = nudged
            st["read_burst_acked_at"] = acked_map
            _save_atomic(sf, st)
            return {"decision": "allow"}

        is_large = size >= large_cap
        bucket_recent = [item for item in recent if item["k"] == kind]
        bucket_cum = sum(item["b"] for item in bucket_recent) + size
        burst_acked = kind in acked_map
        is_burst = (
            not skip_burst
            and not burst_acked
            and (len(bucket_recent) >= burst_count or (len(bucket_recent) >= 1 and bucket_cum >= burst_bytes))
        )

        if is_large or is_burst:
            read_label = "wide-slice/unsliced" if is_sliced else "unsliced"
            if is_large:
                target_label = "slice" if is_sliced else "file"
                why = f"single {kind} {target_label} {size // 1024}KB >= {large_cap // 1024}KB limit"
                nudge_kind = "large"
            elif len(bucket_recent) >= burst_count:
                why = f"{len(bucket_recent) + 1} {read_label} {kind} files read within {BURST_WINDOW_SEC}s"
                nudge_kind = "burst"
            else:
                why = f"{len(bucket_recent) + 1} {read_label} {kind} files totaling {bucket_cum // 1024}KB within {BURST_WINDOW_SEC}s"
                nudge_kind = "burst"
            nudged[path_key] = {"t": now, "r": nudge_kind}
            if nudge_kind == "burst":
                acked_map[kind] = now
            st["recent_reads"] = recent[-30:]
            st["nudged"] = nudged
            st["read_burst_acked_at"] = acked_map
            _save_atomic(sf, st)
            if pol.get("read_target") == "native":
                route_hint = f"Prefer {_native_read_hint(host)} for low-SNR scans;"
            else:
                route_hint = "Prefer `offload.py run -s research` / `offload(scene='research')` for low-SNR scans;"
            reason = (
                f"agent-offload context-rot guard (1-time soft nudge): {why} (`{p.name}`). "
                f"{route_hint} "
                f"pass a targeted slice (<= {SLICED_EXEMPT_LINES} lines) or retry once to read directly "
                "(e.g., high-density primary prose/specs)."
            )
            _record_guard_telemetry(
                audit.build_guardrail_event(
                    reason="context_rot_nudge",
                    scene="research",
                    backend=f"native:{host}",
                    message=reason,
                    cwd=cwd,
                )
            )
            return {"decision": "deny", "reason": reason}

        _record_direct_tool_call(args.get("_cwd") if isinstance(args.get("_cwd"), str) else None)
        recent.append({"t": now, "b": size, "k": kind})
        st["recent_reads"] = recent[-30:]
        st["nudged"] = nudged
        st["read_burst_acked_at"] = acked_map
        _save_atomic(sf, st)
        return {"decision": "allow"}


def evaluate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a normalized hook payload and return host-formatted response dict."""
    host, name, args, conv_id = normalize_payload(payload)
    now = time.time()
    if name == "_subagent_stop":
        agent_id = str(args.get("_agent_id") or "")
        if agent_id:
            lease = _load_subagent_lease(agent_id, host, conv_id, now)
            _clear_subagent_lease(agent_id, host, conv_id)
            if isinstance(lease, dict) and lease.get("scoped_write") is True:
                ok_stop, stop_reason = _audit_native_exec_stop(lease, host=host)
                if not ok_stop:
                    return format_response(host, "deny", stop_reason, event_name="SubagentStop")
        return format_response(host, "allow", event_name="SubagentStop")
    if name == "_post_tool_audit":
        exec_lease = _get_active_exec_lease(payload, host, conv_id, now)
        if exec_lease is not None and _extract_target_paths(args):
            res_post = _enforce_native_exec_mutating("edit_file", args, exec_lease, host=host, conv_id=conv_id)
            if res_post.get("decision") == "deny":
                return format_response(host, "deny", str(res_post.get("reason") or ""), event_name="PostToolUse")
        return format_response(host, "allow", event_name="PostToolUse")
    if name == "_subagent_start":
        has_gate_fields = any(
            str(args.get(k) or "").strip() for k in ("Model", "Prompt", "SubagentType", "Role")
        )
        exec_lease_bound = False
        if has_gate_fields:
            # Paired preToolUse(Task) + subagentStart deduplicates via pending_starts,
            # while standalone subagentStart (e.g. direct @ao-review-diff / @ao-exec) is still capped.
            res = _handle_invoke_subagent(args, host=host, conv_id=conv_id, round_source="subagent_start")
            if res.get("decision") == "deny":
                if args.get("_agent_id"):
                    _clear_subagent_lease(str(args["_agent_id"]), host, conv_id)
                return format_response(host, "deny", str(res.get("reason") or ""))
            exec_lease_bound = bool(res.get("_exec_lease_bound"))
        if args.get("_agent_id") and not exec_lease_bound:
            # ONLY claim a pending ao-exec scope on a genuinely bare SubagentStart (no SubagentType/Role/Prompt);
            # never let a parallel read-only subagent (e.g. ao-research) steal ao-exec's pending scope!
            claimed = None if has_gate_fields else _claim_pending_exec_scope(str(args["_agent_id"]), host, conv_id, now)
            if claimed is None:
                _write_subagent_lease(str(args["_agent_id"]), host, conv_id)
        return format_response(host, "allow")
    if name == "invoke_subagent":
        # NEVER exempt invoke_subagent via _is_subagent_context: nested subagent spawns
        # inside an isolated subagent context must still be gated on cheap models.
        res = _handle_invoke_subagent(args, host=host, conv_id=conv_id, round_source="pre_tool")
    elif name == "read_file":
        if _is_subagent_context(payload, host, conv_id):
            return format_response(host, "allow")
        res = _handle_read_file(args, conv_id, host=host)
    elif name in ("edit_file", "write_file", "run_command"):
        # Opt-in native `ao-exec` scoped-write enforcement (#80) runs BEFORE any subagent exemption!
        exec_lease = _get_active_exec_lease(payload, host, conv_id, now)
        if exec_lease is not None:
            res = _enforce_native_exec_mutating(name, args, exec_lease, host=host, conv_id=conv_id)
        elif not _is_strict_mode(conv_id) and _is_subagent_context(payload, host, conv_id):
            # Exempt read-only subagent contexts from Balanced Brain burst nudges ONLY;
            # NEVER bypass STRICT LEAD MODE hard blocks on writes/edits/mutating shell.
            return format_response(host, "allow")
        else:
            res = _handle_mutating(name, args, conv_id, host=host)
    else:
        res = {"decision": "allow"}
    return format_response(host, str(res.get("decision") or "allow"), str(res.get("reason") or ""))


def main() -> int:
    platform_io.configure_utf8_stdio()
    raw = ""
    payload: Any = None
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return _out({"decision": "allow"})
        payload = json.loads(raw)
        return _out(evaluate_payload(payload))
    except Exception:
        # Fail-open with the correct host shape: Cursor expects `permission`, others `decision`.
        try:
            if isinstance(payload, dict):
                raw_host = str(payload.get("host") or "").strip().lower()
                if raw_host in ("cursor", "codex", "claude-code", "antigravity"):
                    looks_cursor = raw_host == "cursor"
                else:
                    looks_cursor = (
                        "cursor_version" in payload
                        or str(payload.get("hook_event_name") or "") in CURSOR_EVENTS
                        or str(payload.get("tool_name") or payload.get("tool") or payload.get("name") or "") in CURSOR_TOOLS
                        or ("conversation_id" in payload and not payload.get("session_id"))
                    )
            else:
                looks_cursor = any(tok in raw for tok in ('"cursor_version"', '"preToolUse"', '"subagentStart"'))
        except Exception:
            looks_cursor = False
        return _out({"permission": "allow"}) if looks_cursor else _out({"decision": "allow"})


if __name__ == "__main__":
    raise SystemExit(main())
