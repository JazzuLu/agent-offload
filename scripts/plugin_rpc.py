#!/usr/bin/env python3
"""Leaf Tier-2 out-of-process stdio JSON-RPC 2.0 runtime for agent-offload (M3-2 / #214).

Strict leaf module (`LEAF_MODULES`): imports ONLY stdlib + `platform_io`.
ZERO `handoff.py`, `plugin_registry.py`, `runner.py`, `jobs.py`, or `offload.py` imports.
Caller owns outbound exfiltration scanning and inbound `handoff_capsule` wrapping.

Normative contract (`docs/specs/plugins/01-plugin-protocol-and-isolation.md` §§2.2, 3, 5):
- Ephemeral per-turn child `Popen` spawned with `platform_io.subprocess_group_kwargs()`
  and pumped via `platform_io.PipeStreamPump` (native Windows + POSIX pipe parity).
- Empty-env allowlist (`env={}`): NEVER inherits ambient `os.environ` secrets
  (`SSH_AUTH_SOCK`, `NODE_OPTIONS`, `LD_PRELOAD`, API keys).
- Verify-on-exec deterministic `tree_sha256` check before every spawn (rejects
  post-install edits, symlinks, and POSIX hardlinks).
- Strict newline-delimited UTF-8 JSON-RPC 2.0 on `stdout` ONLY (`stderr` -> trace),
  max frame 4 MiB, fail-closed on non-JSON stdout bytes before handshake.
- Explicit turn completion rule: completes strictly on matching response `id`,
  closes stdin, expects clean exit within 1s, else terminates process tree.
- Per-plugin circuit breaker: 3 consecutive handshake/protocol crashes trip cooldown.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import queue
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

import platform_io

PROTOCOL_VERSION = "2.0"
SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2.0", "2.1"})
MAX_LINE_BYTES = 4 * 1024 * 1024  # 4 MiB per Spec 01 §3.1
DEFAULT_HANDSHAKE_TIMEOUT_SEC = 3.0
DEFAULT_IDLE_TIMEOUT_SEC = 60.0
DEFAULT_TOTAL_TIMEOUT_SEC = 180.0
CANCEL_GRACE_SEC = 1.5
EXIT_GRACE_SEC = 1.0
BREAKER_CRASH_THRESHOLD = 3
BREAKER_COOLDOWN_SEC = 300.0

SAFE_ENV_PASSTHROUGH_POSIX = ("PATH", "LANG", "LC_ALL")
SAFE_ENV_PASSTHROUGH_WINDOWS = ("PATH", "SystemRoot", "PATHEXT", "COMSPEC", "TEMP", "TMP")
DEFAULT_APPROVED_RUNTIMES = frozenset({"python", "python3", "node", "nodejs"})
PROXY_ENV_KEYS = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"})

# Canonical JSON-RPC error code taxonomy (Spec 01 §3.3)
TYPED_ERROR_CODES: dict[int, tuple[str, str]] = {
    -32010: ("AUTH_EXPIRED", "needs_input"),
    -32011: ("CAPTCHA_REQUIRED", "needs_input"),
    -32020: ("QUOTA_EXHAUSTED", "availability"),
    -32021: ("RATE_LIMITED", "availability"),
    -32030: ("NETWORK_PROXY_ERROR", "availability"),
    -32040: ("SESSION_EXPIRED", "session"),
    -32099: ("PROTOCOL_ERROR", "crash"),
}

_SAFE_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SKIP_HASH_ENTRIES = frozenset({".git", "__pycache__", ".DS_Store"})


class PluginRpcError(RuntimeError):
    """Typed Tier-2 JSON-RPC transport, integrity, or protocol error."""

    def __init__(
        self,
        message: str,
        *,
        ao_code: str = "PROTOCOL_ERROR",
        rpc_code: int = -32099,
        category: str = "crash",
        retry_after_sec: float | None = None,
        reset_at: str | None = None,
        action_url: str | None = None,
        stderr_tail: str = "",
    ) -> None:
        super().__init__(message)
        self.ao_code = ao_code
        self.rpc_code = rpc_code
        self.category = category
        self.retry_after_sec = retry_after_sec
        self.reset_at = reset_at
        self.action_url = action_url
        self.stderr_tail = stderr_tail


@dataclass
class RpcCallOutcome:
    """Structured result of a completed Tier-2 JSON-RPC call."""

    method: str
    result: dict[str, Any]
    progress_events: list[dict[str, Any]] = field(default_factory=list)
    stderr_text: str = ""
    env_warnings: list[str] = field(default_factory=list)
    duration_ms: int = 0


# ---------------------------------------------------------------------------
# Verify-on-Exec Tree SHA-256 & Executable Containment (Pure Stdlib)
# ---------------------------------------------------------------------------

def compute_tree_sha256(root_dir: str | pathlib.Path) -> str:
    """Deterministic full-tree SHA-256 matching ``plugin_registry.compute_tree_sha256``.

    Rejects symlinks, non-regular entries (FIFOs/sockets/devices), and POSIX
    hardlinks (``st_nlink > 1``) fail-closed with ``PluginRpcError(ao_code='UNTRUSTED_PLUGIN_MODIFIED')``.
    """
    base = pathlib.Path(root_dir)
    try:
        root_lstat = os.lstat(base)
    except OSError as exc:
        raise PluginRpcError(
            f"[UNTRUSTED_PLUGIN_MODIFIED] Cannot inspect plugin directory {base}: {exc}",
            ao_code="UNTRUSTED_PLUGIN_MODIFIED",
            category="integrity",
        ) from exc
    if stat.S_ISLNK(root_lstat.st_mode) or not stat.S_ISDIR(root_lstat.st_mode):
        raise PluginRpcError(
            f"[UNTRUSTED_PLUGIN_MODIFIED] Plugin root must be a real directory (not symlink): {base}",
            ao_code="UNTRUSTED_PLUGIN_MODIFIED",
            category="integrity",
        )
    resolved_base = base.resolve()
    files: list[tuple[str, pathlib.Path, int]] = []
    check_hardlinks = not platform_io.is_windows()

    def _walk(cur_dir: pathlib.Path, rel_prefix: str) -> None:
        with os.scandir(cur_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if entry.name in _SKIP_HASH_ENTRIES:
                continue
            full_path = cur_dir / entry.name
            try:
                st = os.lstat(full_path)
            except OSError as exc:
                raise PluginRpcError(
                    f"[UNTRUSTED_PLUGIN_MODIFIED] Failed lstat on {full_path}: {exc}",
                    ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                    category="integrity",
                ) from exc
            if stat.S_ISLNK(st.st_mode):
                raise PluginRpcError(
                    f"[UNTRUSTED_PLUGIN_MODIFIED] Symlink forbidden inside plugin tree: {entry.name}",
                    ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                    category="integrity",
                )
            rel_posix = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            if stat.S_ISDIR(st.st_mode):
                _walk(full_path, rel_posix)
            elif stat.S_ISREG(st.st_mode):
                if check_hardlinks and st.st_nlink > 1:
                    raise PluginRpcError(
                        f"[UNTRUSTED_PLUGIN_MODIFIED] Hardlinked file forbidden (nlink={st.st_nlink}): {rel_posix}",
                        ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                        category="integrity",
                    )
                try:
                    full_path.resolve().relative_to(resolved_base)
                except ValueError as exc:
                    raise PluginRpcError(
                        f"[UNTRUSTED_PLUGIN_MODIFIED] Path escapes plugin root: {rel_posix}",
                        ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                        category="integrity",
                    ) from exc
                files.append((rel_posix, full_path, st.st_size))
            else:
                raise PluginRpcError(
                    f"[UNTRUSTED_PLUGIN_MODIFIED] Unsupported non-regular file in plugin tree: {rel_posix}",
                    ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                    category="integrity",
                )

    _walk(base, "")
    files.sort(key=lambda item: item[0])
    hasher = hashlib.sha256()
    for rel_posix, full_path, size in files:
        hasher.update(f"F\0{rel_posix}\0{size}\0".encode("utf-8"))
        with open(full_path, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
    return hasher.hexdigest()


def verify_plugin_tree(plugin_root: str | pathlib.Path, expected_tree_sha256: str) -> str:
    """Recompute and verify ``tree_sha256`` immediately before spawning a Tier-2 child."""
    expected = str(expected_tree_sha256 or "").strip().lower()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise PluginRpcError(
            "[UNTRUSTED_PLUGIN_MODIFIED] Missing or malformed expected tree_sha256 pin.",
            ao_code="UNTRUSTED_PLUGIN_MODIFIED",
            category="integrity",
        )
    actual = compute_tree_sha256(plugin_root)
    if actual != expected:
        raise PluginRpcError(
            f"[UNTRUSTED_PLUGIN_MODIFIED] Plugin tree hash mismatch (expected {expected[:12]}, got {actual[:12]}).",
            ao_code="UNTRUSTED_PLUGIN_MODIFIED",
            category="integrity",
        )
    return actual


_SAFE_PRE_ENTRY_INTERPRETER_FLAGS = frozenset({"-u", "-b", "-s"})
_FORBIDDEN_INTERPRETER_FLAG_PREFIXES = ("-c", "-m", "-e", "-p", "-r", "--eval", "--print", "--require", "--import")


def _is_interpreter_name(name: str) -> bool:
    low = name.lower().removesuffix(".exe")
    return low in DEFAULT_APPROVED_RUNTIMES or low.startswith(("python", "node"))


def resolve_plugin_command(
    command: list[str],
    plugin_root: str | pathlib.Path,
    *,
    approved_runtimes: frozenset[str] | set[str] | None = None,
) -> list[str]:
    """Validate and resolve ``transport.command`` against verified plugin root or approved runtimes."""
    if not isinstance(command, list) or not command or not all(isinstance(x, str) and x.strip() for x in command):
        raise PluginRpcError(
            "[CONFIG_ERROR] Plugin transport.command must be a non-empty list of strings.",
            ao_code="CONFIG_ERROR",
            category="config",
        )
    root_resolved = pathlib.Path(plugin_root).resolve()
    allowed_rt = set(DEFAULT_APPROVED_RUNTIMES)
    if approved_runtimes:
        allowed_rt.update(str(r).strip().lower() for r in approved_runtimes if str(r).strip())
    sys_exe = pathlib.Path(sys.executable).resolve()

    exe = command[0].strip()
    exe_path = pathlib.Path(exe)
    resolved_exe: str
    is_interpreter = False
    if exe_path.is_absolute():
        cand = exe_path.resolve()
        pre_base = exe_path.name.lower().removesuffix(".exe")
        base_name = cand.name.lower().removesuffix(".exe")
        which_match: pathlib.Path | None = None
        for probe in (pre_base, base_name):
            if probe in allowed_rt:
                found = shutil.which(probe)
                if found:
                    which_match = pathlib.Path(found).resolve()
                    break
        if cand == sys_exe:
            resolved_exe = str(cand)
            is_interpreter = True
        elif which_match is not None and cand == which_match:
            resolved_exe = str(cand)
            is_interpreter = _is_interpreter_name(pre_base) or _is_interpreter_name(base_name)
        else:
            try:
                cand.relative_to(root_resolved)
            except ValueError as exc:
                raise PluginRpcError(
                    f"[UNTRUSTED_PLUGIN_MODIFIED] Executable {exe!r} escapes verified plugin root.",
                    ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                    category="integrity",
                ) from exc
            if not cand.is_file() or cand.is_symlink():
                raise PluginRpcError(
                    f"[UNTRUSTED_PLUGIN_MODIFIED] Plugin executable missing or symlink: {cand}",
                    ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                    category="integrity",
                )
            resolved_exe = str(cand)
    elif "/" in exe or "\\" in exe or exe.startswith("."):
        cand = (root_resolved / exe).resolve()
        try:
            cand.relative_to(root_resolved)
        except ValueError as exc:
            raise PluginRpcError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Relative executable {exe!r} escapes plugin root.",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            ) from exc
        if not cand.is_file() or cand.is_symlink():
            raise PluginRpcError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Plugin executable missing or symlink: {cand}",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            )
        resolved_exe = str(cand)
    else:
        base_name = exe.lower().removesuffix(".exe")
        if base_name not in allowed_rt:
            raise PluginRpcError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Unapproved runtime executable {exe!r}.",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            )
        is_interpreter = _is_interpreter_name(base_name)
        if base_name in ("python", "python3"):
            resolved_exe = sys.executable
        else:
            found = shutil.which(exe)
            if not found:
                raise PluginRpcError(
                    f"[CONFIG_ERROR] Runtime executable {exe!r} not found on PATH.",
                    ao_code="RUNTIME_MISSING",
                    category="config",
                )
            resolved_exe = found

    tail_args = list(command[1:])
    if is_interpreter:
        if not tail_args:
            raise PluginRpcError(
                "[UNTRUSTED_PLUGIN_MODIFIED] Interpreter command must specify an entrypoint script inside plugin root.",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            )
        entry_idx: int | None = None
        for idx, arg in enumerate(tail_args):
            if arg.startswith("-"):
                low_arg = arg.strip().lower()
                if any(low_arg.startswith(pfx) for pfx in _FORBIDDEN_INTERPRETER_FLAG_PREFIXES) or low_arg not in _SAFE_PRE_ENTRY_INTERPRETER_FLAGS:
                    raise PluginRpcError(
                        f"[UNTRUSTED_PLUGIN_MODIFIED] Disallowed interpreter flag before entrypoint: {arg!r}.",
                        ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                        category="integrity",
                    )
                continue
            entry_idx = idx
            break
        if entry_idx is None:
            raise PluginRpcError(
                "[UNTRUSTED_PLUGIN_MODIFIED] Interpreter command is missing a script entrypoint inside plugin root.",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            )
        entry_raw = pathlib.Path(tail_args[entry_idx])
        entry_cand = entry_raw if entry_raw.is_absolute() else (root_resolved / entry_raw)
        if entry_cand.is_symlink():
            raise PluginRpcError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Entrypoint script is a symlink: {tail_args[entry_idx]!r}",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            )
        entry_resolved = entry_cand.resolve()
        try:
            entry_resolved.relative_to(root_resolved)
        except ValueError as exc:
            raise PluginRpcError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Entrypoint script {tail_args[entry_idx]!r} escapes plugin root.",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            ) from exc
        if not entry_resolved.is_file():
            raise PluginRpcError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Entrypoint script missing: {entry_resolved}",
                ao_code="UNTRUSTED_PLUGIN_MODIFIED",
                category="integrity",
            )
        tail_args[entry_idx] = str(entry_resolved)

    return [resolved_exe, *tail_args]


# ---------------------------------------------------------------------------
# Empty-Env Allowlist Builder (Spec 01 §5.2)
# ---------------------------------------------------------------------------

def build_plugin_env(
    *,
    plugin_data_dir: str | pathlib.Path,
    allowed_env_keys: list[str] | tuple[str, ...] | None = None,
    source_env: dict[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Build a strict empty-base ``env={}`` allowlist for Tier-2 child processes.

    NEVER copies ambient ``os.environ`` (eliminating ``SSH_AUTH_SOCK``,
    ``NODE_OPTIONS``, ``LD_PRELOAD``, and API-key leakage). Copies ONLY minimal
    OS runtime vars, ``AO_PLUGIN_DATA_DIR``, and explicitly approved keys.
    Returns ``(clean_env, warnings)``.
    """
    src = os.environ if source_env is None else source_env
    clean: dict[str, str] = {}
    warnings: list[str] = []

    base_keys = SAFE_ENV_PASSTHROUGH_WINDOWS if os.name == "nt" else SAFE_ENV_PASSTHROUGH_POSIX
    for key in base_keys:
        val = src.get(key)
        if val is not None:
            clean[key] = str(val)
    if "PATH" not in clean:
        clean["PATH"] = os.defpath

    clean["AO_PLUGIN_DATA_DIR"] = str(pathlib.Path(plugin_data_dir))
    clean["PYTHONUTF8"] = "1"
    clean["PYTHONIOENCODING"] = "utf-8"

    for raw_key in allowed_env_keys or ():
        key = str(raw_key or "").strip()
        if not key or not _SAFE_KEY_RE.match(key):
            continue
        val = src.get(key)
        if val is None:
            continue
        clean[key] = str(val)
        if key in PROXY_ENV_KEYS:
            try:
                parsed = urlparse(str(val))
                if parsed.username or parsed.password:
                    warnings.append(
                        f"Approved proxy env {key} contains embedded credentials; prefer credential-free proxy URLs."
                    )
            except ValueError:
                pass

    return clean, warnings


# ---------------------------------------------------------------------------
# Per-Plugin Circuit Breaker (3 consecutive handshake/protocol crashes)
# ---------------------------------------------------------------------------

def _breaker_file(state_dir: str | pathlib.Path) -> pathlib.Path:
    return pathlib.Path(state_dir) / "plugin_rpc_breaker.json"


def _load_breaker_map(path: pathlib.Path) -> dict[str, Any]:
    if not path.is_file():
        return {"plugins": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("plugins"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"plugins": {}}


def _save_breaker_map(path: pathlib.Path, data: dict[str, Any]) -> None:
    platform_io.ensure_private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    platform_io.atomic_replace(tmp, path)


def check_plugin_circuit_breaker(
    plugin_id: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Return ``{open, consecutive_crashes, cooldown_remaining_sec}`` for ``plugin_id``."""
    if state_dir is None:
        return {"open": False, "consecutive_crashes": 0, "cooldown_remaining_sec": 0.0}
    path = _breaker_file(state_dir)
    now_ts = time.time() if now is None else float(now)
    with platform_io.file_lock(path.with_suffix(".lock")):
        data = _load_breaker_map(path)
        rec = data["plugins"].get(plugin_id)
        if not isinstance(rec, dict):
            return {"open": False, "consecutive_crashes": 0, "cooldown_remaining_sec": 0.0}
        until = float(rec.get("cooldown_until") or 0.0)
        rem = max(0.0, until - now_ts)
        return {
            "open": rem > 0.0,
            "consecutive_crashes": int(rec.get("consecutive_crashes") or 0),
            "cooldown_remaining_sec": round(rem, 2),
            "last_error": rec.get("last_error"),
        }


def record_plugin_breaker_result(
    plugin_id: str,
    *,
    crashed: bool,
    error: str | None = None,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
    threshold: int = BREAKER_CRASH_THRESHOLD,
    cooldown_sec: float = BREAKER_COOLDOWN_SEC,
) -> dict[str, Any]:
    """Update per-plugin consecutive crash counter; trips cooldown at ``threshold`` crashes."""
    if state_dir is None:
        return {"open": False, "consecutive_crashes": 1 if crashed else 0, "cooldown_remaining_sec": 0.0}
    path = _breaker_file(state_dir)
    now_ts = time.time() if now is None else float(now)
    with platform_io.file_lock(path.with_suffix(".lock")):
        data = _load_breaker_map(path)
        plugins = data["plugins"]
        if not crashed:
            plugins.pop(plugin_id, None)
            _save_breaker_map(path, data)
            return {"open": False, "consecutive_crashes": 0, "cooldown_remaining_sec": 0.0}
        rec = plugins.get(plugin_id) if isinstance(plugins.get(plugin_id), dict) else {}
        count = int(rec.get("consecutive_crashes") or 0) + 1
        cooldown_until = float(rec.get("cooldown_until") or 0.0)
        if count >= max(1, int(threshold)):
            cooldown_until = now_ts + float(cooldown_sec)
        plugins[plugin_id] = {
            "consecutive_crashes": count,
            "cooldown_until": cooldown_until,
            "last_crash_ts": now_ts,
            "last_error": (error or "")[:240],
        }
        _save_breaker_map(path, data)
        rem = max(0.0, cooldown_until - now_ts)
        return {
            "open": rem > 0.0,
            "consecutive_crashes": count,
            "cooldown_remaining_sec": round(rem, 2),
        }


# ---------------------------------------------------------------------------
# Ephemeral Stdio JSON-RPC 2.0 Session (PipeStreamPump)
# ---------------------------------------------------------------------------

def _map_jsonrpc_error(err_obj: dict[str, Any], *, stderr_tail: str = "") -> PluginRpcError:
    raw_code = err_obj.get("code")
    rpc_code = int(raw_code) if isinstance(raw_code, int) else -32099
    msg = str(err_obj.get("message") or "Plugin JSON-RPC error").strip()
    data = err_obj.get("data") if isinstance(err_obj.get("data"), dict) else {}
    default_ao, category = TYPED_ERROR_CODES.get(rpc_code, ("PROTOCOL_ERROR", "crash"))
    ao_code = str(data.get("ao_code") or default_ao).strip() or default_ao
    retry_after = data.get("retry_after_sec")
    retry_val = float(retry_after) if isinstance(retry_after, (int, float)) else None
    reset_at = str(data.get("reset_at")) if data.get("reset_at") else None
    action_url = str(data.get("action_url")) if data.get("action_url") else None
    return PluginRpcError(
        f"[{ao_code}] {msg}",
        ao_code=ao_code,
        rpc_code=rpc_code,
        category=category,
        retry_after_sec=retry_val,
        reset_at=reset_at,
        action_url=action_url,
        stderr_tail=stderr_tail,
    )


class _LineAccumulator:
    """Thread-safe newline framer for PipeStreamPump chunks enforcing MAX_LINE_BYTES."""

    def __init__(self, max_line_bytes: int = MAX_LINE_BYTES) -> None:
        self.max_line_bytes = max_line_bytes
        self.lines: queue.Queue[tuple[str, str | None]] = queue.Queue()
        self._buf = ""
        self._lock = threading.Lock()
        self._overflowed = False

    def feed(self, chunk: str) -> None:
        with self._lock:
            if self._overflowed:
                return
            self._buf += chunk
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                if len(line.encode("utf-8", errors="replace")) > self.max_line_bytes:
                    self._overflowed = True
                    self.lines.put(("overflow", None))
                    return
                self.lines.put(("line", line))
            if len(self._buf.encode("utf-8", errors="replace")) > self.max_line_bytes:
                self._overflowed = True
                self.lines.put(("overflow", None))

    def finish(self) -> None:
        with self._lock:
            if not self._overflowed and self._buf:
                self.lines.put(("line", self._buf))
                self._buf = ""
            self.lines.put(("eof", None))


def _shutdown_child(proc: subprocess.Popen[bytes], *, grace_sec: float = EXIT_GRACE_SEC) -> None:
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=max(0.1, grace_sec))
    except subprocess.TimeoutExpired:
        try:
            platform_io.terminate_process_tree(
                proc.pid,
                pgid=None if platform_io.is_windows() else proc.pid,
                proc=proc,
                grace=CANCEL_GRACE_SEC,
            )
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass


def _send_request(proc: subprocess.Popen[bytes], req_id: int, method: str, params: dict[str, Any]) -> None:
    frame = json.dumps(
        {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
        ensure_ascii=False,
        separators=(",", ":"),
    ) + "\n"
    payload = frame.encode("utf-8")
    if len(payload) > MAX_LINE_BYTES:
        raise PluginRpcError(
            "[PLUGIN_PROTOCOL_ERROR] Outgoing JSON-RPC frame exceeds 4 MiB limit.",
            ao_code="PROTOCOL_ERROR",
            category="crash",
        )
    assert proc.stdin is not None
    try:
        proc.stdin.write(payload)
        proc.stdin.flush()
    except OSError as exc:
        raise PluginRpcError(
            f"[PLUGIN_PROTOCOL_ERROR] Failed writing {method} to plugin stdin: {exc}",
            ao_code="PROTOCOL_ERROR",
            category="crash",
        ) from exc


def _read_rpc_response(
    acc: _LineAccumulator,
    *,
    expected_id: int,
    method: str,
    idle_timeout_sec: float,
    total_timeout_sec: float,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    proc: subprocess.Popen[bytes] | None = None,
    stderr_getter: Callable[[], str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    t0 = time.monotonic()
    last_activity = t0
    progress_events: list[dict[str, Any]] = []

    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise PluginRpcError(
                f"[PLUGIN_CANCELLED] Cancelled {method} request.",
                ao_code="CANCELLED",
                category="cancelled",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )
        now = time.monotonic()
        rem_total = total_timeout_sec - (now - t0)
        rem_idle = idle_timeout_sec - (now - last_activity)
        if rem_total <= 0:
            raise PluginRpcError(
                f"[PLUGIN_TIMEOUT] {method} exceeded total timeout ({total_timeout_sec:.1f}s).",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )
        if rem_idle <= 0:
            raise PluginRpcError(
                f"[PLUGIN_TIMEOUT] {method} exceeded idle timeout ({idle_timeout_sec:.1f}s).",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )
        wait_slice = min(0.1, rem_total, rem_idle)
        try:
            kind, raw_line = acc.lines.get(timeout=wait_slice)
        except queue.Empty:
            if proc is not None and proc.poll() is not None and acc.lines.empty():
                # Drain brief window for PipeStreamPump consumer thread
                time.sleep(0.05)
                if acc.lines.empty():
                    raise PluginRpcError(
                        f"[PLUGIN_PROTOCOL_ERROR] Plugin exited (rc={proc.returncode}) before replying to {method}.",
                        ao_code="PROTOCOL_ERROR",
                        category="crash",
                        stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
                    )
            continue

        if kind == "overflow":
            raise PluginRpcError(
                "[PLUGIN_PROTOCOL_ERROR] Plugin stdout frame exceeded 4 MiB limit.",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )
        if kind == "eof":
            raise PluginRpcError(
                f"[PLUGIN_PROTOCOL_ERROR] Plugin closed stdout before replying to {method}.",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )

        line = (raw_line or "").rstrip("\r")
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            raise PluginRpcError(
                f"[PLUGIN_PROTOCOL_ERROR] Non-JSON stdout frame before/during {method}: {line[:120]!r}",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            ) from exc

        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            raise PluginRpcError(
                f"[PLUGIN_PROTOCOL_ERROR] Invalid JSON-RPC 2.0 envelope during {method}.",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )

        # Notification (no id)
        if "id" not in msg:
            if msg.get("method") == "plugin/progress" and isinstance(msg.get("params"), dict):
                last_activity = time.monotonic()
                evt = dict(msg["params"])
                progress_events.append(evt)
                if on_progress is not None:
                    try:
                        on_progress(evt)
                    except Exception:
                        pass
            continue

        if msg.get("id") != expected_id:
            continue

        if "error" in msg and msg["error"] is not None:
            err_obj = msg["error"] if isinstance(msg["error"], dict) else {"message": str(msg["error"])}
            raise _map_jsonrpc_error(err_obj, stderr_tail=(stderr_getter() if stderr_getter else "")[-800:])

        res = msg.get("result")
        if not isinstance(res, dict):
            raise PluginRpcError(
                f"[PLUGIN_PROTOCOL_ERROR] {method} result must be a JSON object.",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=(stderr_getter() if stderr_getter else "")[-800:],
            )
        return res, progress_events


def invoke_plugin_rpc(
    *,
    plugin_id: str,
    plugin_root: str | pathlib.Path,
    expected_tree_sha256: str,
    command: list[str],
    plugin_data_dir: str | pathlib.Path,
    method: str,
    params: dict[str, Any] | None = None,
    ao_version: str = "2.1.0",
    protocol_version: str | None = None,
    allowed_env_keys: list[str] | tuple[str, ...] | None = None,
    approved_runtimes: frozenset[str] | set[str] | None = None,
    state_dir: str | pathlib.Path | None = None,
    cwd: str | pathlib.Path | None = None,
    handshake_timeout_sec: float = DEFAULT_HANDSHAKE_TIMEOUT_SEC,
    idle_timeout_sec: float = DEFAULT_IDLE_TIMEOUT_SEC,
    total_timeout_sec: float = DEFAULT_TOTAL_TIMEOUT_SEC,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    source_env: dict[str, str] | None = None,
    record_breaker: bool = True,
) -> RpcCallOutcome:
    """Spawn an ephemeral Tier-2 stdio-rpc plugin, handshake, invoke ``method``, and tear down.

    Supported ``method`` values: ``plugin/handshake``, ``plugin/discover``,
    ``plugin/dispatch``, ``plugin/resume``, ``plugin/cancel``.
    """
    valid_methods = (
        "plugin/handshake",
        "plugin/discover",
        "plugin/dispatch",
        "plugin/resume",
        "plugin/cancel",
        "plugin/configure_auth",
        "plugin/probe_plan",
        "plugin/score_probe",
    )
    if method not in valid_methods:
        raise PluginRpcError(
            f"[CONFIG_ERROR] Unsupported plugin RPC method {method!r}.",
            ao_code="CONFIG_ERROR",
            category="config",
        )
    req_proto = str(protocol_version or PROTOCOL_VERSION)
    if req_proto not in SUPPORTED_PROTOCOL_VERSIONS:
        raise PluginRpcError(
            f"[CONFIG_ERROR] Unsupported plugin protocol_version {req_proto!r}.",
            ao_code="CONFIG_ERROR",
            category="config",
        )

    # 1. Check per-plugin circuit breaker before spawning
    cb = check_plugin_circuit_breaker(plugin_id, state_dir=state_dir)
    if cb["open"]:
        raise PluginRpcError(
            f"[PLUGIN_CIRCUIT_OPEN] Plugin {plugin_id!r} is in crash cooldown "
            f"({cb['cooldown_remaining_sec']}s remaining after {cb['consecutive_crashes']} crashes).",
            ao_code="PLUGIN_CIRCUIT_OPEN",
            category="breaker",
        )

    # 2. Verify-on-exec tree SHA-256 + executable containment
    verify_plugin_tree(plugin_root, expected_tree_sha256)
    argv = resolve_plugin_command(command, plugin_root, approved_runtimes=approved_runtimes)

    # 3. Build empty-base allowlist env + ensure private plugin data dir
    data_dir = pathlib.Path(plugin_data_dir)
    platform_io.ensure_private_dir(data_dir)
    clean_env, env_warnings = build_plugin_env(
        plugin_data_dir=data_dir,
        allowed_env_keys=allowed_env_keys,
        source_env=source_env,
    )

    t0 = time.monotonic()
    run_cwd = str(pathlib.Path(cwd).resolve()) if cwd else str(pathlib.Path(plugin_root).resolve())
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=run_cwd,
            env=clean_env,
            **platform_io.subprocess_group_kwargs(),
        )
    except OSError as exc:
        if record_breaker:
            record_plugin_breaker_result(plugin_id, crashed=True, error=str(exc), state_dir=state_dir)
        raise PluginRpcError(
            f"[PLUGIN_PROTOCOL_ERROR] Failed to spawn plugin {plugin_id!r}: {exc}",
            ao_code="PROTOCOL_ERROR",
            category="crash",
        ) from exc

    acc = _LineAccumulator()
    out_pump = platform_io.PipeStreamPump(proc.stdout, name="ao-rpc-out", on_chunk=acc.feed)
    err_pump = platform_io.PipeStreamPump(proc.stderr, name="ao-rpc-err")

    def _get_stderr() -> str:
        return err_pump.snapshot()

    # Watch stdout EOF in a tiny waiter thread so acc sees clean EOF
    def _watch_eof() -> None:
        out_pump.join(timeout=total_timeout_sec + handshake_timeout_sec + 2.0)
        acc.finish()

    eof_thread = threading.Thread(target=_watch_eof, daemon=True, name="ao-rpc-eof")
    eof_thread.start()

    crashed = False
    try:
        # Always perform handshake first
        _send_request(
            proc,
            1,
            "plugin/handshake",
            {"ao_version": ao_version, "protocol_version": req_proto},
        )
        hs_res, hs_prog = _read_rpc_response(
            acc,
            expected_id=1,
            method="plugin/handshake",
            idle_timeout_sec=handshake_timeout_sec,
            total_timeout_sec=handshake_timeout_sec,
            on_progress=on_progress,
            cancel_event=cancel_event,
            proc=proc,
            stderr_getter=_get_stderr,
        )
        resp_proto = str(hs_res.get("protocol_version") or "")
        if resp_proto not in SUPPORTED_PROTOCOL_VERSIONS or resp_proto != req_proto:
            raise PluginRpcError(
                f"[PLUGIN_PROTOCOL_ERROR] Plugin {plugin_id!r} protocol_version="
                f"{hs_res.get('protocol_version')!r} != {req_proto!r}.",
                ao_code="PROTOCOL_ERROR",
                category="crash",
                stderr_tail=_get_stderr()[-800:],
            )

        if method == "plugin/handshake":
            final_res = hs_res
            progress_events = hs_prog
        else:
            _send_request(proc, 2, method, dict(params or {}))
            final_res, call_prog = _read_rpc_response(
                acc,
                expected_id=2,
                method=method,
                idle_timeout_sec=idle_timeout_sec,
                total_timeout_sec=total_timeout_sec,
                on_progress=on_progress,
                cancel_event=cancel_event,
                proc=proc,
                stderr_getter=_get_stderr,
            )
            progress_events = hs_prog + call_prog

        if record_breaker:
            record_plugin_breaker_result(plugin_id, crashed=False, state_dir=state_dir)
        duration_ms = int((time.monotonic() - t0) * 1000)
        return RpcCallOutcome(
            method=method,
            result=final_res,
            progress_events=progress_events,
            stderr_text=_get_stderr(),
            env_warnings=env_warnings,
            duration_ms=duration_ms,
        )
    except PluginRpcError as exc:
        if exc.category == "crash":
            crashed = True
            if record_breaker:
                record_plugin_breaker_result(plugin_id, crashed=True, error=str(exc), state_dir=state_dir)
        raise
    finally:
        _shutdown_child(proc, grace_sec=EXIT_GRACE_SEC if not crashed else CANCEL_GRACE_SEC)
        out_pump.stop()
        err_pump.stop()
        out_pump.join(timeout=0.5)
        err_pump.join(timeout=0.5)
        out_pump.close_stream()
        err_pump.close_stream()
