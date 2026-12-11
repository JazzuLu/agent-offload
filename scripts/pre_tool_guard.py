#!/usr/bin/env python3
"""Unified multi-host PreToolUse guard for agent-offload (v1.4).

Supports Antigravity (`toolCall` camelCase), Claude Code (`tool_name`/`tool_input` snake_case),
and Codex (`Bash`/`shell`/`apply_patch`) in one zero-dependency script.

Balanced Mode (default):
- Blocks accidental inherit-model subagent calls (`invoke_subagent` / Claude Code `Agent`/`Task`).
- Soft-nudges (1-time) on unsliced large files, rapid multi-file reads, or multi-file edits.
- Auto-relaxes for 10m after recent offload read/write failures so Brain can take over cleanly.

Strict Lead Mode (opt-in via AGENT_OFFLOAD_STRICT=1 or strict flag):
- Hard-blocks direct edits/writes and mutating shell commands (blocks shell metacharacter bypasses).
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import shlex
import sys
import time
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backends import default_state_root  # noqa: E402

_DEFAULT_ROOT = default_state_root()
STATE_DIR = pathlib.Path(os.environ.get("AGENT_OFFLOAD_STATE_DIR", str(_DEFAULT_ROOT / "state")))
LOG_DIR_STR = str(pathlib.Path(os.environ.get("AGENT_OFFLOAD_LOG_DIR", str(_DEFAULT_ROOT / "logs"))))
LARGE_FILE_BYTES = 40_000
LARGE_PROSE_BYTES = 60_000
SMALL_TRACKED_BYTES = 4_000
BURST_TOTAL_BYTES = 25_000
BURST_WINDOW_SEC = 90
BURST_THRESHOLD = 4
EDIT_BURST_WINDOW_SEC = 120
EDIT_BURST_DISTINCT_FILES = 3
FAILURE_COOLDOWN_SEC = 600

EXEMPT_BASENAMES = {"SKILL.md", "AGENTS.md", "GEMINI.md", "CLAUDE.md", "plugin.json", "hooks.json", "mcp_config.json"}
EXEMPT_PATH_FRAGMENTS = ("/.gemini/", "/.agents/", "/.pi/", "/agent-offload/logs/", LOG_DIR_STR)
PROSE_SUFFIXES = {".md", ".markdown", ".txt"}
MEDIA_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic", ".tiff",
    ".pdf", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".mp4", ".mov", ".webm", ".mkv",
}

STRICT_SAFE_CMD_RE = re.compile(
    r"^\s*(?:"
    r"git\s+(?:status|diff|log|branch|show)\b|"
    r"ls\b|pwd\b|wc\b|head\b|tail\b|cat\b|rg\b|grep\b|find\b"
    r")"
)
_STRICT_FLAG_NAME_RE = re.compile(r"^strict_[A-Za-z0-9_-]+\.flag$")
STRICT_FORBIDDEN_CMD_RE = re.compile(r"[\n\r|&;><`]|\$\(")
STRICT_FORBIDDEN_FIND_RE = re.compile(r"\bfind\b.*\s(?:-(?:delete|exec|execdir|ok|okdir|fprint0?|fprintf|fls))\b")
STRICT_FORBIDDEN_ARG_RE = re.compile(
    r"(?:^|\s)(?:--pre(?:-glob)?(?:=|\s|$)|--output(?:=|\s|$)|--ext-diff\b|-o(?:\s|$))"
)
_REAL_OFFLOAD_SCRIPT = pathlib.Path(__file__).resolve().with_name("offload.py")
_OFFLOAD_CMD_RE = re.compile(r"^\s*python3\s+(\S*offload\.py)(?:\s|$)")
PATCH_FILE_RE = re.compile(r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s*(.+?)\s*$", re.MULTILINE)
CLAUDE_CODE_TOOLS = {"Read", "Edit", "MultiEdit", "Write", "Bash", "Agent", "Task"}
CODEX_TOOLS = {"apply_patch", "shell", "exec_command", "shell_command"}
ALLOWED_SUBAGENT_MODELS = {"flash", "flash_lite", "haiku", "claude-haiku", "claude-3-5-haiku", "claude-haiku-4-5"}


def _extract_patch_paths(patch_text: str) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for match in PATCH_FILE_RE.finditer(patch_text or ""):
        p = match.group(1).strip()
        if p and p not in seen:
            seen.add(p)
            paths.append(p)
    return paths


def _stringify_command(cmd: Any) -> str:
    if isinstance(cmd, list):
        return " ".join(str(x) for x in cmd)
    return str(cmd or "")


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
        return "antigravity", name, args, conv_id

    # 2. Claude Code / Codex snake_case or tool/input shapes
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

    is_codex_hint = (
        raw_name in CODEX_TOOLS
        or str(payload.get("host") or "").strip().lower() == "codex"
        or (
            not payload.get("hook_event_name")
            and bool(payload.get("thread_id") or payload.get("turn_id"))
        )
    )
    host = "codex" if is_codex_hint else "claude-code"
    session_key = str(
        payload.get("session_id")
        or payload.get("thread_id")
        or payload.get("conversationId")
        or "default"
    )

    if raw_name == "Read":
        canon: dict[str, Any] = {"Path": str(raw_input.get("file_path") or raw_input.get("path") or "")}
        if raw_input.get("offset") is not None:
            canon["StartLine"] = raw_input.get("offset")
        if raw_input.get("limit") is not None:
            canon["EndLine"] = raw_input.get("limit")
        return host, "read_file", canon, session_key

    if raw_name in ("Edit", "MultiEdit"):
        canon = {"Path": str(raw_input.get("file_path") or raw_input.get("path") or "")}
        return host, "edit_file", canon, session_key

    if raw_name == "Write":
        canon = {"Path": str(raw_input.get("file_path") or raw_input.get("path") or "")}
        return host, "write_file", canon, session_key

    if raw_name in ("Bash", "shell", "exec_command", "shell_command"):
        cmd = _stringify_command(raw_input.get("command") or raw_input.get("cmd") or raw_input.get("CommandLine"))
        return host, "run_command", {"CommandLine": cmd}, session_key

    if raw_name in ("Agent", "Task"):
        canon = {
            "Model": str(raw_input.get("model") or raw_input.get("Model") or ""),
            "Prompt": str(raw_input.get("prompt") or raw_input.get("Prompt") or raw_input.get("description") or ""),
        }
        return host, "invoke_subagent", canon, session_key

    if raw_name == "apply_patch":
        patch_text = str(raw_input.get("patch") or raw_input.get("input") or raw_input.get("content") or "")
        paths = _extract_patch_paths(patch_text)
        explicit_path = str(raw_input.get("file_path") or raw_input.get("path") or "")
        if explicit_path and explicit_path not in paths:
            paths.insert(0, explicit_path)
        canon = {"Path": paths[0] if paths else "", "_paths": paths}
        return "codex", "edit_file", canon, session_key

    if raw_name == "read_file":
        canon = {
            "Path": str(raw_input.get("Path") or raw_input.get("file_path") or raw_input.get("path") or ""),
        }
        if raw_input.get("StartLine") is not None or raw_input.get("offset") is not None:
            canon["StartLine"] = raw_input.get("StartLine", raw_input.get("offset"))
        if raw_input.get("EndLine") is not None or raw_input.get("limit") is not None:
            canon["EndLine"] = raw_input.get("EndLine", raw_input.get("limit"))
        return host, "read_file", canon, session_key

    return host, raw_name, raw_input, session_key


def format_response(host: str, decision: str, reason: str = "") -> dict[str, Any]:
    """Render host-appropriate PreToolUse JSON output."""
    allow = decision == "allow"
    if host == "claude-code":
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


def _is_safe_offload_invocation(cmd: str) -> bool:
    m = _OFFLOAD_CMD_RE.match(cmd)
    if not m:
        return False
    target = m.group(1).strip().strip('"').strip("'")
    try:
        return pathlib.Path(target).expanduser().resolve() == _REAL_OFFLOAD_SCRIPT
    except OSError:
        return False


def _is_safe_strict_flag_cmd(cmd: str) -> bool:
    """Allow ONLY `touch <STATE_DIR>/strict_*.flag` or `rm -f <STATE_DIR>/strict_*.flag`."""
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False
    if len(tokens) == 2 and tokens[0] == "touch":
        raw_target = tokens[1]
    elif len(tokens) == 3 and tokens[0] == "rm" and tokens[1] == "-f":
        raw_target = tokens[2]
    else:
        return False
    if any(ch in raw_target for ch in ("*", "?", "[")):
        return False
    try:
        state_root = STATE_DIR.expanduser().resolve()
        target = pathlib.Path(raw_target).expanduser().resolve()
    except OSError:
        return False
    return target.parent == state_root and bool(_STRICT_FLAG_NAME_RE.match(target.name))


def _is_strict_safe_command(cmd: str) -> bool:
    if not cmd or STRICT_FORBIDDEN_CMD_RE.search(cmd) or STRICT_FORBIDDEN_FIND_RE.search(cmd):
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
    fh = None
    try:
        fh = lock_file.open("a+", encoding="utf-8")
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    except Exception:
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass
            fh = None
    try:
        yield
    finally:
        if fh is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass


def _out(payload: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _is_strict_mode(conv_id: str) -> bool:
    if os.environ.get("AGENT_OFFLOAD_STRICT", "").strip().lower() in ("1", "true", "on", "yes"):
        return True
    return (STATE_DIR / "strict_global.flag").exists() or bool(conv_id and (STATE_DIR / f"strict_{_safe_conv(conv_id)}.flag").exists())


def _is_exempt_path(path_str: str) -> bool:
    return pathlib.Path(path_str).name in EXEMPT_BASENAMES or any(frag in path_str for frag in EXEMPT_PATH_FRAGMENTS)


def _save_atomic(sf: pathlib.Path, st: dict[str, Any]) -> None:
    tmp = sf.with_name(f"{sf.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    os.replace(tmp, sf)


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


def _handle_invoke_subagent(args: dict[str, Any]) -> dict[str, Any]:
    model = str(args.get("Model") or "").strip().lower()
    prompt = str(args.get("Prompt") or "")
    if (
        model in ALLOWED_SUBAGENT_MODELS
        or "haiku" in model
        or "flash" in model
        or "[ALLOW_FRONTIER_SUBAGENT]" in prompt
    ):
        return {"decision": "allow"}
    return {
        "decision": "deny",
        "reason": (
            "agent-offload guard: subagent call without an explicit cheap Model defaults to `inherit` "
            "(burns frontier quota twice). Use `offload_run`/`offload_batch` on cheap workers instead, "
            "or pass `Model='flash'`/`'haiku'` or `[ALLOW_FRONTIER_SUBAGENT]` explicitly."
        ),
    }


def _handle_balanced_edit_burst(args: dict[str, Any], conv_id: str) -> dict[str, Any]:
    raw_paths = args.get("_paths")
    paths: list[str] = [str(p) for p in raw_paths if p] if isinstance(raw_paths, list) else []
    primary = str(args.get("Path") or "")
    if primary and primary not in paths:
        paths.insert(0, primary)
    paths = [p for p in paths if p and not _is_exempt_path(p)]
    if not paths:
        return {"decision": "allow"}
    path_str = paths[0]
    now = time.time()
    if _has_recent_failure("last_exec_failure_at", now):
        return {"decision": "allow"}

    sf = _state_file(conv_id)
    with _guard_lock(conv_id):
        try:
            st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
        except Exception:
            st = {}
        recent = [e for e in st.get("recent_edits", []) if isinstance(e, dict) and now - float(e.get("t", 0)) <= EDIT_BURST_WINDOW_SEC]
        nudged = {k: float(v) for k, v in st.get("edit_nudged", {}).items() if now - float(v) <= EDIT_BURST_WINDOW_SEC}
        acked = float(st.get("edit_burst_acked_at") or 0)
        if now - acked > EDIT_BURST_WINDOW_SEC:
            acked = 0.0

        if acked > 0 or all(p in nudged for p in paths):
            for p in paths:
                recent.append({"t": now, "p": p})
            st["recent_edits"] = recent[-30:]
            st["edit_nudged"] = nudged
            st["edit_burst_acked_at"] = acked or now
            _save_atomic(sf, st)
            return {"decision": "allow"}

        distinct = {str(e.get("p", "")) for e in recent if e.get("p")}
        distinct.update(paths)
        if len(distinct) >= EDIT_BURST_DISTINCT_FILES:
            for p in paths:
                nudged[p] = now
            st["recent_edits"] = recent[-30:]
            st["edit_nudged"] = nudged
            _save_atomic(sf, st)
            return {
                "decision": "deny",
                "reason": (
                    f"agent-offload multi-file edit guard (1-time soft nudge): editing {len(distinct)} distinct files "
                    f"within {EDIT_BURST_WINDOW_SEC}s (`{pathlib.Path(path_str).name}`). Prefer `offload_run(scene='exec')` "
                    "for scoped multi-file edits + tests. Retry once to edit directly."
                ),
            }

        for p in paths:
            recent.append({"t": now, "p": p})
        st["recent_edits"] = recent[-30:]
        st["edit_nudged"] = nudged
        _save_atomic(sf, st)
        return {"decision": "allow"}


def _handle_mutating(tool_name: str, args: dict[str, Any], conv_id: str) -> dict[str, Any]:
    if not _is_strict_mode(conv_id):
        return _handle_balanced_edit_burst(args, conv_id) if tool_name in ("edit_file", "write_file") else {"decision": "allow"}
    flag_hint = f"{STATE_DIR}/strict_{_safe_conv(conv_id)}.flag (disable via `rm -f {STATE_DIR}/strict_*.flag` or unset AGENT_OFFLOAD_STRICT)"
    if tool_name == "run_command":
        if _is_strict_safe_command(str(args.get("CommandLine") or "")):
            return {"decision": "allow"}
        return {
            "decision": "deny",
            "reason": (
                "agent-offload STRICT LEAD MODE: direct mutating/chained shell command blocked. "
                f"Offload via `offload_run(scene='exec')`, or disable strict mode: {flag_hint}."
            ),
        }
    return {
        "decision": "deny",
        "reason": (
            f"agent-offload STRICT LEAD MODE: direct `{tool_name}` blocked. "
            f"Offload via `offload_run(scene='exec')`, or disable strict mode: {flag_hint}."
        ),
    }


def _handle_read_file(args: dict[str, Any], conv_id: str) -> dict[str, Any]:
    path_str = str(args.get("Path") or "")
    if not path_str or args.get("StartLine") is not None or args.get("EndLine") is not None:
        return {"decision": "allow"}
    p = pathlib.Path(path_str)
    if _is_exempt_path(path_str) or p.suffix.lower() in MEDIA_SUFFIXES or not p.exists() or not p.is_file():
        return {"decision": "allow"}
    size = p.stat().st_size
    if size < SMALL_TRACKED_BYTES:
        return {"decision": "allow"}
    now = time.time()
    if _has_recent_failure("last_research_failure_at", now):
        return {"decision": "allow"}

    sf = _state_file(conv_id)
    with _guard_lock(conv_id):
        try:
            st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
        except Exception:
            st = {}
        recent: list[dict[str, Any]] = []
        for item in st.get("recent_reads", []):
            if isinstance(item, dict) and now - float(item.get("t", 0)) <= BURST_WINDOW_SEC:
                recent.append({"t": float(item.get("t", 0)), "b": int(item.get("b", 0))})
            elif isinstance(item, (int, float)) and now - float(item) <= BURST_WINDOW_SEC:
                recent.append({"t": float(item), "b": SMALL_TRACKED_BYTES})
        nudged = {k: float(v) for k, v in st.get("nudged", {}).items() if now - float(v) <= 120}
        if path_str in nudged:
            recent.append({"t": now, "b": size})
            st["recent_reads"] = recent[-20:]
            st["nudged"] = nudged
            _save_atomic(sf, st)
            return {"decision": "allow"}

        large_cap = LARGE_PROSE_BYTES if p.suffix.lower() in PROSE_SUFFIXES else LARGE_FILE_BYTES
        cum = sum(item["b"] for item in recent) + size
        if size >= large_cap or len(recent) >= BURST_THRESHOLD or (len(recent) >= 1 and cum >= BURST_TOTAL_BYTES):
            if size >= large_cap:
                why = f"single file {size // 1024}KB >= {large_cap // 1024}KB limit"
            elif len(recent) >= BURST_THRESHOLD:
                why = f"{len(recent) + 1} unsliced files read within {BURST_WINDOW_SEC}s"
            else:
                why = f"{len(recent) + 1} unsliced files totaling {cum // 1024}KB within {BURST_WINDOW_SEC}s"
            nudged[path_str] = now
            st["recent_reads"] = recent[-20:]
            st["nudged"] = nudged
            _save_atomic(sf, st)
            return {
                "decision": "deny",
                "reason": (
                    f"agent-offload context-rot guard (1-time soft nudge): {why} (`{p.name}`). "
                    "Prefer `offload_run(scene='research')` to inspect large/multiple files and return a compact brief. "
                    "Pass StartLine/EndLine or retry once to proceed."
                ),
            }

        recent.append({"t": now, "b": size})
        st["recent_reads"] = recent[-20:]
        st["nudged"] = nudged
        _save_atomic(sf, st)
        return {"decision": "allow"}


def evaluate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a normalized hook payload and return host-formatted response dict."""
    host, name, args, conv_id = normalize_payload(payload)
    if name == "invoke_subagent":
        res = _handle_invoke_subagent(args)
    elif name == "read_file":
        res = _handle_read_file(args, conv_id)
    elif name in ("edit_file", "write_file", "run_command"):
        res = _handle_mutating(name, args, conv_id)
    else:
        res = {"decision": "allow"}
    return format_response(host, str(res.get("decision") or "allow"), str(res.get("reason") or ""))


def main() -> int:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return _out({"decision": "allow"})
        payload = json.loads(raw)
        return _out(evaluate_payload(payload))
    except Exception:
        return _out({"decision": "allow"})


if __name__ == "__main__":
    raise SystemExit(main())
