#!/usr/bin/env python3
"""PreToolUse guard for agent-offload (v1.2).

Balanced Mode (default):
- Blocks accidental inherit-model `invoke_subagent` calls (burns frontier quota twice).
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
    r"ls\b|pwd\b|wc\b|head\b|tail\b|cat\b|rg\b|grep\b|find\b|"
    r"python3\s+\S*offload\.py\b|"
    r"(?:touch|rm\s+-f)\s+\S*strict_\S*\.flag\b"
    r")"
)
STRICT_FORBIDDEN_CMD_RE = re.compile(r"[\n\r|&;><`]|\$\(")
STRICT_FORBIDDEN_FIND_RE = re.compile(r"\bfind\b.*\s(?:-(?:delete|exec|execdir|ok|okdir))\b")


def _is_strict_safe_command(cmd: str) -> bool:
    if not cmd or STRICT_FORBIDDEN_CMD_RE.search(cmd) or STRICT_FORBIDDEN_FIND_RE.search(cmd):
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
    if model in ("flash", "flash_lite", "pro") or "[ALLOW_FRONTIER_SUBAGENT]" in prompt:
        return {"decision": "allow"}
    return {
        "decision": "deny",
        "reason": (
            "agent-offload guard: `invoke_subagent` without an explicit Model defaults to `inherit` "
            "(burns frontier quota twice). Use `offload_run`/`offload_batch` on cheap workers instead, "
            "or pass `Model='flash'` / `[ALLOW_FRONTIER_SUBAGENT]` explicitly."
        ),
    }


def _handle_balanced_edit_burst(args: dict[str, Any], conv_id: str) -> dict[str, Any]:
    path_str = str(args.get("Path") or "")
    if not path_str or _is_exempt_path(path_str):
        return {"decision": "allow"}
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

        if acked > 0 or path_str in nudged:
            recent.append({"t": now, "p": path_str})
            st["recent_edits"] = recent[-30:]
            st["edit_nudged"] = nudged
            st["edit_burst_acked_at"] = acked or now
            _save_atomic(sf, st)
            return {"decision": "allow"}

        distinct = {str(e.get("p", "")) for e in recent if e.get("p")}
        distinct.add(path_str)
        if len(distinct) >= EDIT_BURST_DISTINCT_FILES:
            nudged[path_str] = now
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

        recent.append({"t": now, "p": path_str})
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


def main() -> int:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return _out({"decision": "allow"})
        payload = json.loads(raw)
        tc = payload.get("toolCall") or {}
        name = str(tc.get("name") or "")
        args = tc.get("args") or {}
        conv_id = str(payload.get("conversationId") or "default")
        if name == "invoke_subagent":
            return _out(_handle_invoke_subagent(args))
        if name == "read_file":
            return _out(_handle_read_file(args, conv_id))
        if name in ("edit_file", "write_file", "run_command"):
            return _out(_handle_mutating(name, args, conv_id))
        return _out({"decision": "allow"})
    except Exception:
        return _out({"decision": "allow"})


if __name__ == "__main__":
    raise SystemExit(main())
